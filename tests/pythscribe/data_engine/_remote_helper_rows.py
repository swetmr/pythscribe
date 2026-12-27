"""Generated local / worker rows for a kernel whose compile unit carries module-level helpers: the binding proof of
EVERY compiled function, in that function's own namespaces, on the local engine UDF and on every remote-worker
entry, each row against CPython's own answer.

The case space is the product of
  * the helper depth: `k -> h`, `k -> g -> h`, `k -> g2 -> g -> h` (the builtin is read by the leaf `h`, by the
    kernel `k`, or by both);
  * the builtin the proof governs (`OPS`: int `abs`, float `abs`, `round` to int, `min`, `float`);
  * the namespace that is changed (`TARGETS`): the leaf's own builtins, a middle helper's own builtins, the
    kernel's own builtins, the leaf's and the kernel's, the module globals (a module-level shadow of the builtin),
    a helper's global name rebound to another def, or nothing (the compiled path must answer);
  * when it changes (`TIMINGS`): before the first call, after a compiled call, changed and restored, deleted
    after a compiled call;
  * a closure: a helper that closes over a cell, a kernel that closes over a cell (both outside a unit);
  * a `@wasm` kernel (its unit is the binding's `kernel_source`), alone or calling a helper, its own builtins
    untouched or replaced;
  * a worker without the module's file (`run_nofile`);
  * the entry (`ENTRIES`): the local `Series.map(engine=...)`; the PyFlink general (per row) and pandas adapters and
    the PySpark `pandas_udf` / `map_in_arrow` worker bodies, each across a cloudpickle round trip as the host
    ships it; the pickled engine UDF (`pickle` round trip of `WasmUdf`);
  * both fallback modes: `"raise"` (CPython's exact answer, or a loud `WasmEngineRefusal`) and the default
    (CPython's exact answer, always).

A row's verdict is `equal` / `equal_raise` (CPython's answer), `refused` (a loud refusal under "raise"; for the
pickled UDF also the pickle gate's refusal, which holds in both modes), `loud` (a documented overflow), `UNCOMPILED`
(a refusal where every namespace is the interpreter's own -- nothing changed, or the change restored -- so the
compiled kernel must answer) or `WRONG`. `differs` marks a worker row whose verdict is not its local twin's (same
case, same mode). The `nofile` family (a kernel without helpers whose module file is gone after the driver bound it:
the worker admits the driver's text, contract item 2(b); the local UDF has no text to bind) is judged against CPython
only.

Observable per row: each value's type and bits (the sign of zero and NaN), or the exception's type and message.
"""
from __future__ import annotations

import builtins
import importlib.util
import itertools
import os
import pickle
import struct
import sys
import tempfile
import types
import warnings

import cloudpickle
import pandas as pd
import polars as pl

from pythscribe import wasm
from pythscribe.data import engine as E
from pythscribe.data import flink
from pythscribe.data import remote as R
from pythscribe.data import spark
from pythscribe.decorators import WasmEngineRefusal, WasmInternalError

MODES = ("raise", "python")


def bits(v):
    if isinstance(v, float):
        return (type(v).__name__, struct.pack("<d", v).hex())
    return (type(v).__name__, repr(v))


def observe(call):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            r = call()
    except WasmEngineRefusal as e:
        return ("refuse", e.reason)
    except WasmInternalError as e:
        return ("internal", str(e).split("\n")[0][:160])
    except Exception as e:  # noqa: BLE001 -- the exception IS the observable
        return ("raise", type(e).__name__, str(e).split("\n")[0])
    if isinstance(r, pd.Series):
        r = r.tolist()
    elif isinstance(r, pl.Series):
        r = r.to_list()
    return ("ok", [bits(v) for v in r])


_DIR = [None]
_SEQ = itertools.count()


def load(src: str):
    """`src` as an importable module (a file on disk, registered in `sys.modules`): a worker resolves its
    functions by reference, as cloudpickle ships a module-level function."""
    if _DIR[0] is None:
        _DIR[0] = tempfile.mkdtemp(prefix="remote_helper_rows_")
    name = f"remote_helper_rows_{os.getpid()}_{next(_SEQ)}"
    path = os.path.join(_DIR[0], name + ".py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(src)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------------------------------- the case space
# op: (the expression of `x` reading the builtin, the lane, a replacement the private namespace binds, the values)
OPS = {
    "abs_int": ("abs(x)", "int", lambda x: 97, [-7, 3, 0, 2 ** 40]),
    "abs_float": ("abs(x)", "float", lambda x: 97.5, [-7.5, 2.5, -0.0, 0.5, 1e10]),
    "round": ("round(x)", "float->int", lambda x: 42, [-7.5, 2.5, -0.0, 0.5, 1e10]),
    "min": ("min(x, 1.0)", "float", lambda a, b: -5.0, [-7.5, 2.5, -0.0, 0.5, 1e10]),
    "float": ("float(x) * 2.0", "float", lambda x: 8.0, [-7.5, 2.5, -0.0, 0.5, 1e10]),
}
BUILTIN = {"abs_int": "abs", "abs_float": "abs", "round": "round", "min": "min", "float": "float"}
DEPTHS = (1, 2, 3)
READERS = ("leaf", "kernel", "both")  # which unit function reads the builtin
TARGETS = ("none", "leaf", "mid", "kernel", "leaf+kernel", "module", "rebind")
TIMINGS = ("before", "after_warm", "restored", "deleted")


def lanes(op: str) -> tuple[str, str]:
    lane = OPS[op][1]
    return ("float", "int") if lane == "float->int" else (lane, lane)


def unit_module(op: str, depth: int, reader: str) -> str:
    """The module: `h` (the leaf), `g` / `g2` (the chain), `k` (the kernel) and `other` (a rebinding target)."""
    expr = OPS[op][0]
    pt, rt = lanes(op)
    leaf = expr if reader in ("leaf", "both") else ("x" if pt == rt else "int(x)")
    out = [f"def h(x: {pt}) -> {rt}:\n    return {leaf}\n"]
    chain = ["h", "g", "g2"][:depth]
    for i in range(1, depth):
        out.append(f"def {chain[i]}(x: {pt}) -> {rt}:\n    return {chain[i - 1]}(x)\n")
    call = f"{chain[-1]}(x)"
    body = f"{call} + {expr}" if reader in ("kernel", "both") else call
    out.append(f"def other(x: {pt}) -> {rt}:\n    return {'x' if pt == rt else 'int(x)'}\n")
    out.append(f"def k(x: {pt}) -> {rt}:\n    return {body}\n")
    return "\n\n".join(out)


def with_builtins(mod, name: str, b: dict):
    """`name`'s function re-made under the SAME globals with its own builtins namespace `b`
    (`types.FunctionType` reads `__builtins__` from the globals when the function is made)."""
    g = mod.__dict__
    f = g[name]
    saved = g["__builtins__"]
    g["__builtins__"] = b
    try:
        nf = types.FunctionType(f.__code__, g, name, f.__defaults__, f.__closure__)
    finally:
        g["__builtins__"] = saved
    assert nf.__globals__ is g and nf.__builtins__ is b
    g[name] = nf
    return nf


def fns_of(target: str, depth: int) -> list:
    return {"none": [], "leaf": ["h"], "mid": ["g"] if depth >= 2 else [], "kernel": ["k"],
            "leaf+kernel": ["h", "k"], "module": [], "rebind": []}[target]


class Case:
    """One case: a fresh module, its private namespaces, and the change `apply` / `undo` make."""

    def __init__(self, op: str, depth: int, reader: str, target: str, timing: str):
        self.op, self.depth, self.reader, self.target, self.timing = op, depth, reader, target, timing
        self.name = f"{op}:d{depth}:{reader}:{target}:{timing}"
        self.mod = load(unit_module(op, depth, reader))
        self.private = {}
        for n in fns_of(target, depth):
            b = dict(builtins.__dict__)
            with_builtins(self.mod, n, b)
            self.private[n] = b
        self.bname = BUILTIN[op]
        self.saved_h = self.mod.h

    @property
    def k(self):
        return self.mod.k

    def apply(self) -> None:
        repl = OPS[self.op][2]
        if self.target == "module":
            self.mod.__dict__[self.bname] = repl
        elif self.target == "rebind":
            self.mod.__dict__["h"] = self.mod.other
        for b in self.private.values():
            b[self.bname] = repl

    def delete(self) -> None:
        if self.target == "module":
            self.mod.__dict__.pop(self.bname, None)  # (nothing to delete: the builtin stays)
        elif self.target == "rebind":
            del self.mod.__dict__["h"]
        for b in self.private.values():
            del b[self.bname]

    def undo(self) -> None:
        if self.target == "module":
            self.mod.__dict__.pop(self.bname, None)
        elif self.target == "rebind":
            self.mod.__dict__["h"] = self.saved_h
        for b in self.private.values():
            b[self.bname] = builtins.__dict__[self.bname]


def cases():
    for op, depth, reader, target, timing in itertools.product(OPS, DEPTHS, READERS, TARGETS, TIMINGS):
        if target == "mid" and depth < 2:
            continue
        if target == "none" and timing != "before":
            continue
        yield op, depth, reader, target, timing


CLOSURES = {
    "closure_helper": ("def _make():\n    c = 2\n\n    def h(x: int) -> int:\n        return abs(x) * c\n    return h\n\n\n"
                       "h = _make()\n\n\ndef k(x: int) -> int:\n    return h(x)\n"),
    "closure_kernel": ("def h(x: int) -> int:\n    return abs(x)\n\n\ndef _make():\n    c = 2\n\n"
                       "    def k(x: int) -> int:\n        return h(x) * c\n    return k\n\n\nk = _make()\n"),
}


# ------------------------------------------------------------------------------------------- the entries
def _rt(obj):
    """`obj` across the host's pickler (cloudpickle, as PyFlink and PySpark ship a UDF)."""
    return cloudpickle.loads(cloudpickle.dumps(obj))


class Entry:
    """One entry of one case: built once (a worker deserialises once per task), then called per batch."""

    worker = True

    def __init__(self, fn, mode, vals):
        self.fn, self.mode, self.vals = fn, mode, vals

    def oracle(self):
        return [self.fn(v) for v in self.vals]


class LocalMap(Entry):
    name, worker = "local.map", False

    def __init__(self, fn, mode, vals):
        super().__init__(fn, mode, vals)
        self.eng = wasm(fallback=mode)

    def call(self):
        return pd.Series(self.vals).map(self.fn, engine=self.eng)


class _Shipped(Entry):
    """A remote entry: the host object built on the DRIVER (`make`, which binds the driver's bundle), and the worker's
    copy of it across the host's pickler (`reship`: a new task deserialises it again)."""

    def __init__(self, fn, mode, vals):
        super().__init__(fn, mode, vals)
        self.driver = self.make(fn, mode)
        self.reship()

    def reship(self):
        self.w = _rt(self.driver)


class FlinkGeneral(_Shipped):
    name = "flink.general"

    def make(self, fn, mode):
        return flink.scalar_adapter(fn, fallback=mode)

    def call(self):
        return [self.w(v) for v in self.vals]


class FlinkPandas(_Shipped):
    name = "flink.pandas"

    def make(self, fn, mode):
        return flink.vectorized_adapter(fn, fallback=mode)

    def call(self):
        return self.w(pd.Series(self.vals))


class SparkPandas(_Shipped):
    """The body of `spark.pandas_udf`'s `run` on an admitted batch: the task's shipment's `udf` on the Series."""

    name = "spark.pandas_udf"

    def make(self, fn, mode):
        return spark._ship(fn, mode, False, None)

    def call(self):
        s = pd.Series(self.vals)
        assert spark.pandas_kind_refused(s) is None
        return self.w.udf(s)


class SparkArrow(_Shipped):
    """The body of `spark.map_in_arrow`'s `batches` on an admitted batch: the shipment's `udf` on the polars Series."""

    name = "spark.map_in_arrow"

    def make(self, fn, mode):
        return spark._ship(fn, mode, True, None)

    def call(self):
        s = pl.Series("x", self.vals)
        assert spark.arrow_kind_refused(s.to_arrow()) is None
        return self.w.udf(s)


class Pickled(Entry):
    """The engine UDF, called once where it was made (so its compiled modules travel with it), then pickled (its
    `__reduce__`: the pickle gate) and rebuilt, called on the Series."""

    name = "pickled"

    def __init__(self, fn, mode, vals):
        super().__init__(fn, mode, vals)
        self.u = E.WasmUdf(fn, fallback=mode)
        observe(lambda: self.u(pd.Series(vals)))

    def call(self):
        u = pickle.loads(pickle.dumps(self.u))
        return u(pd.Series(self.vals))


ENTRIES = (LocalMap, FlinkGeneral, FlinkPandas, SparkPandas, SparkArrow, Pickled)
WORKERS = tuple(e.name for e in ENTRIES if e.worker and e is not Pickled)

LOUD = ("WasmOutputOverflow",)


def judge(entry: str, mode: str, got, want) -> str:
    if got == want:
        return "equal" if want[0] == "ok" else "equal_raise"
    if got[0] == "refuse" and (mode == "raise" or entry == "pickled"):
        return "refused"  # (the pickle gate refuses whatever `fallback` is: the rebuilt UDF cannot see the binding)
    if got[0] == "raise" and got[1] in LOUD and want[0] == "ok":
        return "loud"
    return "WRONG"


def _rows_of(case_name, family, ents, step, must_compile=False):
    """One row per entry; `must_compile`: every namespace is the interpreter's own here, so a refusal under "raise"
    is `UNCOMPILED` (RED), never an accepted refusal."""
    out = []
    for e in ents:
        got = observe(e.call)
        want = observe(e.oracle)
        v = judge(e.name, e.mode, got, want)
        if v == "refused" and must_compile and e.mode == "raise":
            v = "UNCOMPILED"
        out.append({"family": family, "case": case_name, "step": step, "entry": e.name, "mode": e.mode,
                    "got": got, "want": want, "verdict": v, "cells": len(e.vals)})
    return out


def run_case(op, depth, reader, target, timing) -> list:
    c = Case(op, depth, reader, target, timing)
    vals = OPS[op][3]
    ents = [cls(c.k, mode, vals) for cls in ENTRIES for mode in MODES]
    if timing == "before":
        if target != "none":
            c.apply()
        return _rows_of(c.name, "unit", ents, "after", must_compile=target == "none")
    for e in ents:
        observe(e.call)  # warm: compiled (or refused) with the namespaces untouched
    if timing == "after_warm":
        c.apply()
        return _rows_of(c.name, "unit", ents, "after")
    if timing == "deleted":
        c.delete()
        return _rows_of(c.name, "unit", ents, "after")
    c.apply()  # restored
    rows = _rows_of(c.name, "unit", ents, "changed")
    c.undo()
    return rows + _rows_of(c.name, "unit", ents, "restored", must_compile=True)


def run_closures() -> list:
    out = []
    for name, src in CLOSURES.items():
        mod = load(src)
        ents = [cls(mod.k, mode, [-7, 3, 0]) for cls in ENTRIES for mode in MODES]
        out += _rows_of(name, "closure", ents, "after")
    return out


NOFILE = {  # (op, the unit, whose builtins replace the builtin, whether the DRIVER lacks the file too)
    **{f"{op}:single:{own}": (op, "single", own, False) for op in OPS for own in ("untouched", "own_builtins")},
    **{f"{op}:helper:untouched": (op, "helper", "untouched", False) for op in OPS},
    **{f"{op}:helper:driver_nofile": (op, "helper", "untouched", True) for op in OPS},
}


def _gone(mod) -> None:
    import linecache

    os.remove(mod.__file__)
    linecache.checkcache(mod.__file__)


def _back(mod, src: str) -> None:
    import linecache

    with open(mod.__file__, "w", encoding="utf-8") as f:
        f.write(src)
    linecache.checkcache(mod.__file__)


def run_nofile() -> list:
    """The module's file is gone (and `linecache` forgets it) on the worker, so the worker cannot locate its own text:
    * `single`: the driver bound the text while the file existed; the worker admits it (it compiles, alone, to the
      worker's code: contract item 2(b)), and the unit is that one function, proven in ITS namespaces (its own
      builtins replaced: refused under "raise");
    * `helper`: the driver's text is the unit (helper defs and the kernel), which is not one def compiling to the
      kernel's code, so it is refused (`source-stale`); the file then comes back and the kept refusal no longer
      holds: the worker binds its own unit and compiles it;
    * `driver_nofile`: the file is gone on the driver too (no text travels: the worker's own refusal), then comes
      back and the driver ships again: the driver binds again, and so does the worker."""
    out = []
    for name, (op, unit, own, driver_nofile) in NOFILE.items():
        expr, _, repl, vals = OPS[op]
        pt, rt = lanes(op)
        k = f"def k(x: {pt}) -> {rt}:\n    return {expr if unit == 'single' else 'h(x)'}\n"
        src = k if unit == "single" else f"def h(x: {pt}) -> {rt}:\n    return {expr}\n\n\n" + k
        mod = load(src)
        b = None
        if own == "own_builtins":
            b = dict(builtins.__dict__)
            with_builtins(mod, "k", b)
        if driver_nofile:
            _gone(mod)
        ents = [cls(mod.k, mode, vals) for cls in ENTRIES if cls.worker and cls is not Pickled for mode in MODES]
        if not driver_nofile:
            _gone(mod)
        if b is not None:
            b[BUILTIN[op]] = repl
        out += _rows_of(name, "nofile", ents, "after", must_compile=unit == "single" and own == "untouched")
        if unit == "helper":
            _back(mod, src)
            if driver_nofile:
                for e in ents:
                    e.reship()
            out += _rows_of(name, "nofile", ents, "file_back", must_compile=True)
    return out


def decorated_module(op: str, helper: bool, own: bool) -> str:
    """A `@wasm` kernel (its unit is the binding's own `kernel_source`), optionally calling a module-level helper;
    `own`: the function reading the builtin is made with its own builtins namespace, the builtin replaced."""
    expr, _, _, _ = OPS[op]
    pt, rt = lanes(op)
    repl = {"abs_int": "lambda x: 97", "abs_float": "lambda x: 97.5", "round": "lambda x: 42",
            "min": "lambda a, b: -5.0", "float": "lambda x: 8.0"}[op]
    swap = ("_g = globals()\n_saved = _g['__builtins__']\n_own = dict(_b.__dict__)\n"
            + (f"_own[{BUILTIN[op]!r}] = {repl}\n" if own else "") + "_g['__builtins__'] = _own\n\n\n")
    back = "\n\n_g['__builtins__'] = _saved\n"
    head = "from pythscribe import wasm\nimport builtins as _b\n\n\n"
    if helper:
        h = f"def h(x: {pt}) -> {rt}:\n    return {expr}\n"
        k = f"@wasm\ndef k(x: {pt}) -> {rt}:\n    return h(x)\n"
        return head + swap + h + back + "\n\n" + k
    return head + swap + f"@wasm\ndef k(x: {pt}) -> {rt}:\n    return {expr}\n" + back


def run_decorated() -> list:
    out = []
    for op, helper, own in itertools.product(OPS, (False, True), (False, True)):
        mod = load(decorated_module(op, helper, own))
        ents = [cls(mod.k, mode, OPS[op][3]) for cls in ENTRIES for mode in MODES]
        rows = _rows_of(f"{op}:{'helper' if helper else 'single'}:{'own_builtins' if own else 'untouched'}",
                        "decorated", ents, "after", must_compile=not own and not helper)
        for r in rows:
            if helper and r["entry"] == "pickled" and r["verdict"] == "WRONG" and r["got"][:2] == ("raise", "NameError"):
                r["verdict"] = PINNED  # (a pinned RED ratchet row: `PINNED`'s comment)
        out += rows
    return out


# The pickled UDF of a `@wasm` kernel calling a module-level helper carries the binding's `kernel_source` only (the
# `@wasm` unit has no helper parts), so the rebuilt kernel raises NameError where CPython returns, in both modes; the
# same rows on origin/main (pre-existing, loud). Pinned: a fix turns these rows into CPython's answer and the test
# that counts them RED, so the pin is lifted deliberately.
PINNED = "pinned_preexisting"


def mark_differs(rows: list) -> list:
    """`differs` on each worker row whose verdict is not the local twin's (same case, step, mode)."""
    local = {(r["case"], r["step"], r["mode"]): r["verdict"] for r in rows if r["entry"] == "local.map"}
    for r in rows:
        r["differs"] = (r["entry"] in WORKERS and r["family"] != "nofile"
                        and local.get((r["case"], r["step"], r["mode"])) != r["verdict"])
    return rows


def run(select=None) -> list:
    """Every case (or those `select(case_tuple)` keeps), then the closures; `differs` marked."""
    out = []
    for t in cases():
        if select is None or select(t):
            out += run_case(*t)
    if select is None:
        out += run_closures() + run_nofile() + run_decorated()
    return mark_differs(out)


def summary(rows: list) -> dict:
    import collections

    by = collections.Counter((r["entry"], r["verdict"]) for r in rows)
    return {"rows": len(rows), "worker_rows": sum(r["entry"] in WORKERS for r in rows),
            "local_rows": sum(r["entry"] == "local.map" for r in rows),
            "pickled_rows": sum(r["entry"] == "pickled" for r in rows),
            "wrong": sum(r["verdict"] == "WRONG" for r in rows), "pinned": sum(r["verdict"] == PINNED for r in rows),
            "uncompiled": sum(r["verdict"] == "UNCOMPILED" for r in rows), "differs": sum(r["differs"] for r in rows),
            "by_entry_verdict": {f"{e} {v}": n for (e, v), n in sorted(by.items())}}
