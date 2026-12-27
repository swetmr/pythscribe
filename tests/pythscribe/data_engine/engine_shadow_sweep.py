"""The generated name-binding sweep of the engine (and the scalar `@wasm` lane, which shares the binding authority).

A kernel lowers a name to the semantics of ONE object: the builtin, or the `math` module's own function or constant.
CPython resolves the name at CALL time (`LOAD_GLOBAL`: the function's globals, then its builtins namespace; `math.f`:
the module's dict), so any route that re-binds it re-means the program. The case space is generated, never
hand-picked:

    (every name the engine lowers: the identifier operations of `engine_ops.ENGINE_OPS`, the builtin `pow` that
     spells `**`, every `math.<f>` row, `math.isnan` and the `math` constants)
  x (every route by which the binding can change: a module global, an attribute of the `builtins` module (replaced
     or deleted), a custom `__builtins__` dict (replacing, or mutated in place), an attribute of the `math` module
     (replaced, deleted, a constant given another value), the global `math` re-bound, `from math import f` at module
     level or in the function, a module-level alias (`import cmath as math` with its `__name__` set to `math`;
     `round = builtins.abs`), a stand-in module (a `ModuleType` holding another real math function under the name),
     the attribute deleted and supplied by a module `__getattr__` (PEP 562), `importlib.reload(math)` after a
     replacement, a mutation made from
     ANOTHER thread (an attribute store, or `math.__class__` set to a subclass whose `__getattribute__` answers the
     name), and -- in a fresh interpreter -- a replacement / deletion / constant change made BEFORE pythscribe is
     imported (`run_preimport`))
  x (when: before the first call, or after a first call compiled and cached the kernel -- the reuse point)
  x (the entries: `Series.map` and `DataFrame.apply(axis=1)` under `fallback="raise"` and the default fallback,
     a polars `map_elements`, and the scalar `@wasm` wrapper)

A cell passes when the engine's outcome is CPython's value, or a loud refusal under `fallback="raise"`; a value that
differs from CPython's is a defect. Each name also runs UNSHADOWED (the twin): the kernel must compile (a batch
crossing) and equal CPython, so the gate cannot pass by refusing everything.

`run_all()` returns the summary; `test_engine_shadow_sweep.py` drives one test per case, and its paired controls run
each route under the test-faults switch that removes the proof property the route defeats (`ROUTE_CONTROL`), which
must turn its cells into defects.
"""
from __future__ import annotations

import builtins
import importlib
import json
import math
import os
import subprocess
import sys
import tempfile
import threading
import types
from pathlib import Path
from m3_common import engine_apply_rows, engine_map  # noqa: E402 -- protocol-neutral entries

CONSTANTS = ("pi", "e", "tau", "inf")  # (`math.nan` is not lowered: the compiler refuses it)


def lowered_names(engine_ops) -> list[str]:
    """The names the engine lowers, read from the operation table (never a hand list): every identifier row (`abs`,
    `float`, `int`, `round`, `min`, `max`), `pow` (the builtin spelling of a `**` row), every `math.<f>` row, plus
    `math.isnan` (the engine's NaN test) and the `math` constants."""
    ops = {r[0] for r in engine_ops.ENGINE_OPS}
    out = sorted(o for o in ops if o.isidentifier() and hasattr(builtins, o))
    if "**" in ops:
        out.append("pow")
    out += sorted(o for o in ops if o.startswith("math."))
    out += ["math.isnan"] + [f"math.{c}" for c in CONSTANTS]
    return sorted(set(out))


def arity(engine_ops, name: str) -> int:
    rows = [r for r in engine_ops.ENGINE_OPS if r[0] == name]
    return len(rows[0][1].split(",")) if rows else (2 if name == "pow" else 1)


def expr_of(engine_ops, name: str, x: str) -> tuple[str, str]:
    """(the kernel's expression over `x`, its return annotation)."""
    if name.startswith("math.") and name[5:] in CONSTANTS:
        return f"{x} + {name}", "float"
    n = arity(engine_ops, name)
    args = ", ".join([x] + ["1.5"] * (n - 1))
    if name in ("min", "max"):
        args = f"{x}, 1.0"
    ret = "int" if name in ("int", "round") or name in ("math.floor", "math.ceil", "math.trunc") else (
        "bool" if name in ("math.isnan", "math.isfinite", "math.isinf") else "float")
    return f"{name}({args})", ret


def replacement(ret: str) -> str:
    return {"int": "lambda *a, **k: 7", "bool": "lambda *a, **k: True"}.get(ret, "lambda *a, **k: 7.0")


# ---- the routes (each: applies to builtins / math names, the module text, and a mutation run around the calls)
MATH_FUNCTION_ROUTES = ["math-attr", "math-attr-deleted", "math-global", "from-math-module", "from-math-function",
                        "math-alias-module", "math-standin-other", "math-getattr", "math-reload",
                        "math-attr-thread", "math-class-thread"]
MATH_CONSTANT_ROUTES = ["math-attr", "math-attr-deleted", "math-const-value", "math-global", "from-math-module",
                        "from-math-function", "math-alias-module", "math-getattr", "math-reload",
                        "math-attr-thread", "math-class-thread"]
BUILTIN_ROUTES = ["module-global", "builtins-attr", "builtins-deleted", "custom-builtins", "custom-builtins-mutated",
                  "builtins-alias", "builtins-attr-thread"]
# the routes run in a fresh interpreter, the mutation made BEFORE `import pythscribe` (`run_preimport`)
PREIMPORT_BUILTIN_ROUTES = ["builtins-attr", "builtins-deleted"]
PREIMPORT_MATH_ROUTES = ["math-attr", "math-attr-deleted"]
PREIMPORT_CONSTANT_ROUTES = ["math-attr", "math-attr-deleted", "math-const-value"]


def routes(name: str) -> list[str]:
    if name.startswith("math."):
        return MATH_CONSTANT_ROUTES if name[5:] in CONSTANTS else MATH_FUNCTION_ROUTES
    return BUILTIN_ROUTES


def preimport_routes(name: str) -> list[str]:
    if name.startswith("math."):
        return PREIMPORT_CONSTANT_ROUTES if name[5:] in CONSTANTS else PREIMPORT_MATH_ROUTES
    return PREIMPORT_BUILTIN_ROUTES


# Each route's paired control: the test-faults switch that removes the proof property the route defeats
# (`pythscribe/_binding_proof.py`); under it the route's cells must turn into defects.
ROUTE_CONTROL = {
    "builtins-attr": "proof_live_reference", "math-attr": "proof_live_reference",
    "builtins-attr-thread": "proof_live_reference", "math-attr-thread": "proof_live_reference",
    "math-reload": "proof_live_reference",
    "builtins-deleted": "proof_absent_admitted", "math-attr-deleted": "proof_absent_admitted",
    "math-getattr": "proof_absent_admitted",
    "math-alias-module": "proof_def_unchecked", "math-standin-other": "proof_def_unchecked",
    "builtins-alias": "proof_def_unchecked",
    "math-class-thread": "proof_module_type_unchecked",
    "math-const-value": "proof_constant_shape_only",
    "preimport:builtins-attr": "proof_live_reference", "preimport:math-attr": "proof_live_reference",
    "preimport:builtins-deleted": "proof_absent_admitted", "preimport:math-attr-deleted": "proof_absent_admitted",
    "preimport:math-const-value": "proof_constant_shape_only",
}

# another builtin C function / math function under the name (the alias and stand-in routes): a real C function of
# the right definition, so only its METHOD-TABLE ENTRY tells it apart
OTHER_BUILTIN = {"abs": "round", "round": "abs", "min": "max", "max": "min", "pow": "max", "float": "int",
                 "int": "float"}
OTHER_MATH = {1: ("sin", "cos"), 2: ("atan2", "copysign")}


def other_math(engine_ops, attr: str) -> str:
    a, b = OTHER_MATH[2 if arity(engine_ops, "math." + attr) == 2 else 1]
    return b if attr == a else a


WHENS = ("before", "after")
# routes that mutate a module the libraries share (`builtins`, `math`, `cmath`)
SHARED_ROUTES = ("builtins-attr", "builtins-deleted", "math-attr", "math-attr-deleted", "from-math-function", "math-getattr",
                 "math-alias-module", "math-reload", "math-attr-thread", "math-class-thread", "math-const-value",
                 "builtins-attr-thread")
DECLARED = ("complex-result", "output-int64-overflow")  # the in-kernel loud refusals (never a value)
CONTROL_TEXT = ("import math\nfrom pythscribe import wasm\n\n\ndef k(x: float) -> float:\n    return x + 1.0\n\n\n"
                "def r(row) -> float:\n    return row[\"a\"] + 1.0\n\n\n@wasm\ndef w(x: float) -> float:\n    return x + 1.0\n"
                "\n\n@wasm\ndef w2(x: float) -> float:\n    return x + 1.0\n")  # the mutation before the first call, or after a first (compiled, cached) call


def module_text(engine_ops, name: str, route: str) -> str:
    """The defining module of the case: `k` (an element kernel), `r` (a row kernel), `w` (the same element kernel
    under `@wasm`). The mutation itself happens at run time (`mutate`), except for the routes that ARE module text."""
    ex_k, ret = expr_of(engine_ops, name, "x")
    ex_r, _ = expr_of(engine_ops, name, 'row["a"]')
    head = "import math\nfrom pythscribe import wasm\n"
    pre = ""
    attr = name[5:] if name.startswith("math.") else name
    if route == "custom-builtins":
        head += f"import builtins as _b\n__builtins__ = dict(vars(_b), {name}={replacement(ret)})\n"
    elif route == "custom-builtins-mutated":
        head += "import builtins as _b\n__builtins__ = dict(vars(_b))\n"
    elif route == "from-math-module":
        head += f"from math import {attr}\n"
        ex_k, ex_r = ex_k.replace(name, attr), ex_r.replace(name, attr)
    elif route == "from-math-function":
        pre = f"    from math import {attr}\n"
        ex_k, ex_r = ex_k.replace(name, attr), ex_r.replace(name, attr)
    elif route == "math-alias-module":
        head = "import cmath as math\nfrom pythscribe import wasm\n"
    elif route == "builtins-alias":
        head += f"import builtins as _b\n{name} = _b.{OTHER_BUILTIN[name]}\n"
    body = (f"\n\ndef k(x: float) -> {ret}:\n{pre}    return {ex_k}\n"
            f"\n\ndef r(row) -> {ret}:\n{pre}    return {ex_r}\n"
            f"\n\n@wasm\ndef w(x: float) -> {ret}:\n{pre}    return {ex_k}\n"
            f"\n\n@wasm\ndef w2(x: float) -> {ret}:\n{pre}    return {ex_k}\n")
    return head + body


class Mutation:
    """The run-time half of a route (`with Mutation(...)`): applied on enter, undone on exit, so the process's
    `builtins` / `math` are restored whatever the case does."""

    def __init__(self, mod, name: str, route: str, ret: str, engine_ops=None):
        self.mod, self.name, self.route, self.ret = mod, name, route, ret
        self.ops = engine_ops
        self.undo = None

    def __enter__(self):
        repl = eval(replacement(self.ret))  # noqa: S307 -- this module's own literal text
        name, route, mod = self.name, self.route, self.mod
        attr = name[5:] if name.startswith("math.") else name
        if route == "module-global":
            setattr(mod, name, repl)
            self.undo = lambda: delattr(mod, name)
        elif route in ("builtins-attr", "builtins-deleted"):
            old = getattr(builtins, name)
            if route == "builtins-attr":
                setattr(builtins, name, repl)
            else:
                delattr(builtins, name)
            self.undo = lambda: setattr(builtins, name, old)
        elif route == "custom-builtins-mutated":
            ns = mod.__builtins__
            ns[name] = repl
            self.undo = lambda: ns.__setitem__(name, getattr(builtins, name))
        elif route in ("math-attr", "math-attr-deleted"):
            old = getattr(math, attr)
            if route == "math-attr":
                setattr(math, attr, repl)
            else:
                delattr(math, attr)
            self.undo = lambda: setattr(math, attr, old)
        elif route == "math-global":
            fake = types.SimpleNamespace(**{a: getattr(math, a) for a in dir(math) if not a.startswith("_")})
            setattr(fake, attr, repl)
            mod.math = fake
            self.undo = lambda: setattr(mod, "math", math)
        elif route == "from-math-module":
            setattr(mod, attr, repl)  # the module's own `from math import f` binding re-bound
            self.undo = lambda: setattr(mod, attr, getattr(math, attr))
        elif route == "from-math-function":
            old = getattr(math, attr)
            setattr(math, attr, repl)  # what the function's own import statement reads
            self.undo = lambda: setattr(math, attr, old)
        elif route in ("custom-builtins", "builtins-alias"):
            self.undo = lambda: None  # the module text binds it
        elif route == "math-alias-module":
            import cmath

            old_name = cmath.__name__
            cmath.__name__ = "math"  # the writable `__name__`: the proof reads the C definition's name instead
            self.undo = lambda: setattr(cmath, "__name__", old_name)
        elif route == "math-const-value":
            old = getattr(math, attr)
            setattr(math, attr, 1.0 if attr != "inf" else 1e308)
            self.undo = lambda: setattr(math, attr, old)
        elif route == "math-standin-other":
            stand = types.ModuleType("math")
            stand.__dict__.update({k: v for k, v in vars(math).items() if k not in ("__name__",)})
            setattr(stand, attr, getattr(math, other_math(self.ops, attr)))
            mod.math = stand
            self.undo = lambda: setattr(mod, "math", math)
        elif route == "math-getattr":
            old = getattr(math, attr)
            delattr(math, attr)
            math.__getattr__ = lambda n, _a=attr, _r=repl: _r if n == _a else (_ for _ in ()).throw(
                AttributeError(n))

            def undo(old=old):
                del math.__getattr__
                setattr(math, attr, old)
            self.undo = undo
        elif route == "math-reload":
            old = getattr(math, attr)
            setattr(math, attr, repl)
            importlib.reload(math)  # a reload of the patched module (the extension keeps its state: still patched)
            self.undo = lambda: setattr(math, attr, old)
        elif route in ("math-attr-thread", "builtins-attr-thread"):
            ns = math if route == "math-attr-thread" else builtins
            old = getattr(ns, attr)
            t = threading.Thread(target=setattr, args=(ns, attr, repl))
            t.start()
            t.join()
            self.undo = lambda: setattr(ns, attr, old)
        elif route == "math-class-thread":
            class ChangedMath(types.ModuleType):
                def __getattribute__(self, n, _a=attr, _r=repl):
                    return _r if n == _a else super().__getattribute__(n)

            t = threading.Thread(target=setattr, args=(math, "__class__", ChangedMath))
            t.start()
            t.join()
            self.undo = lambda: setattr(math, "__class__", types.ModuleType)
        else:
            raise ValueError(route)
        return self

    def __exit__(self, *exc):
        self.undo()
        return False


def scalar_message_only(entry: str, got: tuple, want: tuple) -> bool:
    """The scalar `@wasm` lane (its wrapper, or `run_server`) raising CPython's exception CLASS with the kernel's
    pooled (empty) message: measured
    identical on main (`math.acos(1.5)`, `math.sqrt(-1.0)` under `@wasm` give `ValueError('')` there too), a
    pre-existing message gap of that lane, outside the engine; counted as its own class, never a value."""
    return entry in ("scalar-wasm", "run-server-strict") and got[0] == want[0] == "raise" and got[1] == want[1]


def outcome(call) -> tuple:
    from pythscribe.decorators import ModeError, WasmEngineRefusal

    try:
        r = call()
        vals = r.to_list() if hasattr(r, "to_list") else [r]
        return ("ok", [repr(v) for v in vals])
    except WasmEngineRefusal as e:
        return ("refuse", e.reason)
    except ModeError as e:  # an explicitly requested lane that cannot run the program (G-A1): loud
        return ("refuse", "G-A1" if "binding-check" in str(e) else "mode")
    except Exception as e:  # noqa: BLE001 -- CPython's own outcome is an answer
        return ("raise", type(e).__name__, str(e).split("\n")[0])


class Runner:
    def __init__(self, engine_ops=None):
        if engine_ops is None:
            from pythscribe.data import engine_ops
        from pythscribe import wasm

        self.ops = engine_ops
        self.strict = wasm(fallback="raise")
        self.loose = wasm()
        self.dir = Path(tempfile.mkdtemp(prefix="shadow_sweep_"))
        sys.path.insert(0, str(self.dir))
        self.n = 0
        self._breaks: dict = {}

    def load(self, text: str):
        self.n += 1
        m = f"shadow_{self.dir.name}_k{self.n}"  # unique per Runner: `import_module` would return a stale module
        (self.dir / f"{m}.py").write_text(text, encoding="utf-8")
        mod = importlib.import_module(m)
        try:  # the element kernel's inventory, read now (the verdict is asked while a mutation holds)
            import ast

            from pythscribe import decorators as D

            node = next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == "k")
            mod.__sweep_inv__ = D.kernel_inventory(ast.get_source_segment(text, node))
        except (ImportError, AttributeError, StopIteration):  # (a tree before the proof authority)
            pass
        return mod

    def entries(self, mod, shadowed: bool | None = False) -> dict:
        """Each entry's engine outcome and CPython's (the same entry with `engine="python"` / the raw call)."""
        import warnings

        import pandas as pd
        import polars as pl

        s = pd.Series([1.5, -2.25])
        df = pd.DataFrame({"a": [1.5, -2.25]})
        ps = pl.Series([1.5, -2.25])
        out = {}
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            want_k = outcome(lambda: s.map(mod.k))
            want_r = outcome(lambda: df.apply(mod.r, axis=1))
            out["map-strict"] = (outcome(lambda: engine_map(s, mod.k, engine=self.strict)), want_k)
            out["map"] = (outcome(lambda: engine_map(s, mod.k, engine=self.loose)), want_k)
            out["apply-strict"] = (outcome(lambda: engine_apply_rows(df, mod.r, engine=self.strict)), want_r)
            out["apply"] = (outcome(lambda: engine_apply_rows(df, mod.r, engine=self.loose)), want_r)
            out["wasm-udf-strict"] = (outcome(lambda: engine_map(s, mod.w, engine=self.strict)), want_k)
            want_p = outcome(lambda: ps.map_elements(mod.k, return_dtype=None))
            out["polars-strict"] = (outcome(lambda: self.strict(mod.k)(ps)), want_p)
            out["polars"] = (outcome(lambda: self.loose(mod.k)(ps)), want_p)
            out["udf-scalar-strict"] = (outcome(lambda: self.strict(mod.k)(1.5)), outcome(lambda: mod.k(1.5)))
            # the in-process server lane requested explicitly (`run_server`: the adapters' check, `_shadow_current`)
            # (its own binding `w2`: each lane's reader is the ONLY reader of its binding's state, so neither lane's
            # refresh can stand in for the other's)
            out["run-server-strict"] = (outcome(lambda: mod.w2.__pythscribe__.run_server(1.5)),
                                        outcome(lambda: mod.k(1.5)))
            out["scalar-wasm"] = (outcome(lambda: mod.w(1.5)), outcome(lambda: mod.k(1.5)))
            # a pickled UDF carries the source only: under a shadow it must refuse (never travel without it)
            import pickle

            from pythscribe.data import engine as E

            if shadowed is not None:  # (None: a route the compiler refuses before any binding question)
                pk = outcome(lambda: len(pickle.dumps(E.udf_for(mod.k))) > 0)
                out["pickle-strict"] = (pk, ("refuse", "kernel-not-compilable") if shadowed else ("ok", ["True"]))
        return out

    def crossings(self, mod) -> int:
        """Batch crossings of the element kernel, run under `fallback="raise"` (0 when it is refused: the twin must
        run COMPILED, never CPython against CPython)."""
        import pandas as pd

        from pythscribe.data import engine as E

        try:
            engine_map(pd.Series([0.5]), mod.k, engine=self.strict)
        except Exception:  # noqa: BLE001 -- a refusal is 0 crossings
            return 0
        return E.udf_for(mod.k, fallback="raise").batch_crossings

    def library_breaks(self, name: str, route: str, ret: str) -> bool:
        """Does mutating the SHARED `builtins` module this way break pandas / polars / pythscribe themselves? Computed,
        never listed: a control kernel that does not name `name` (`x + 1.0`) must give the same outcome on every entry
        with and without the mutation. (`builtins.float = f` breaks pandas' own `isinstance(x, float)`; `builtins.max
        = f` breaks the library's own `max(...)`.)"""
        key = (name, route)
        if key not in self._breaks:
            ctl = self.load(CONTROL_TEXT)
            before = self.entries(ctl)
            fresh = self.load(CONTROL_TEXT)  # compiled UNDER the mutation (the library's compile path runs too)
            with Mutation(fresh, name, route, ret, self.ops):
                try:
                    after = self.entries(fresh)
                except Exception as e:  # noqa: BLE001 -- the harness itself (pandas' constructors) broke
                    after = repr(e)
            self._breaks[key] = before != after
        return self._breaks[key]

    @staticmethod
    def verdict(mod) -> str | None:
        """The binding authority's verdict on the raw element kernel, computed directly (no pandas)."""
        import ast
        import inspect

        from pythscribe import decorators as D

        if hasattr(mod, "__sweep_inv__"):
            return D.module_shadow_problem(mod.k, mod.__sweep_inv__)
        # (a tree before the proof authority: its own name set)
        tree = ast.parse(inspect.getsource(mod.k))
        names = getattr(D, "kernel_binding_names", None)
        names = names(tree) if names else frozenset(n.id for n in ast.walk(tree) if isinstance(n, ast.Name))
        return D.module_shadow_problem(mod.k, names)

    def run_case(self, name: str, route: str, when: str) -> dict:
        _, ret = expr_of(self.ops, name, "x")
        mod = self.load(module_text(self.ops, name, route))
        # a route that mutates a module SHARED with the libraries (`builtins`, `math`) can break pandas / pythscribe
        # themselves (`builtins.float = f` breaks pandas' `isinstance(x, float)`; `del math.ceil` the compile cache):
        # then the cells observe the authority's verdict only (the same resolution and verdict code every lane runs);
        # every other cell runs every entry
        library_breaks = route in SHARED_ROUTES and self.library_breaks(name, route, ret)
        if when == "after" and not library_breaks:
            self.entries(mod)  # a first call compiles and caches each entry's kernel
        with Mutation(mod, name, route, ret, self.ops):
            res = {} if library_breaks else self.entries(mod, shadowed=None if route.startswith("from-math") else True)
            v = self.verdict(mod)
        if not route.startswith("from-math"):  # (a bare `f` is not a lowered name: the compiler refuses it, and the
            # entries above judge that refusal; a future lowering of it computes and turns them into defects)
            res["authority"] = (("refuse", "G-A1") if v is not None else ("ok", "admitted"), ("refuse", "G-A1"))
        return {"name": name, "route": route, "when": when, "cells": classify_cells(res)}

    def run_twin(self, name: str) -> dict:
        """The unshadowed twin: every entry equals CPython (a strict entry may instead refuse loudly, and every
        entry may give a declared in-kernel refusal), and the element kernel runs COMPILED (a batch crossing)."""
        mod = self.load(module_text(self.ops, name, "module-global"))
        res = self.entries(mod)
        bad = {e: (g, w) for e, (g, w) in res.items()
               if g != w and not (g[0] == "refuse" and (e.endswith("strict") or g[1] in DECLARED))
               and not scalar_message_only(e, g, w)}
        if self.verdict(mod) is not None:
            bad["authority"] = (self.verdict(mod), None)
        return {"name": name, "crossings": self.crossings(mod), "bad": bad}


def classify_cells(res: dict) -> dict:
    """entry -> (class, engine outcome, CPython outcome): `equal`; `refused` (a strict entry's loud refusal);
    `pre-existing-scalar-message`; `library-breaks` (the mutation broke the libraries themselves: no verdict);
    otherwise `defect` (a value where CPython gives another outcome, or an admission the route must refuse)."""
    cells = {}
    for entry, (got, want) in res.items():
        got, want = tuple(got) if isinstance(got, list) else got, tuple(want) if isinstance(want, list) else want
        if got == want:
            cls = "equal"
        elif got[0] == "refuse" and entry.endswith("strict"):
            cls = "refused"
        elif scalar_message_only(entry, got, want):
            cls = "pre-existing-scalar-message"
        elif got[0] == "library-breaks":
            cls = "library-breaks"
        elif (entry == "polars" and got[0] == "raise" and got[1] == "SchemaError" and want[0] == "ok"
              and "while building Series of type" in got[2]):
            # the default fallback ran CPython with the return dtype the kernel's annotation declares, and CPython's
            # value is not of that type (the alias makes `-> float` false): polars raises, loudly (never a value)
            cls = "loud-annotation-contract"
        else:
            cls = "defect"
        cells[entry] = (cls, got, want)
    return cells


def all_cases(engine_ops) -> list[tuple[str, str, str]]:
    return [(n, r, w) for n in lowered_names(engine_ops) for r in routes(n) for w in WHENS]


def preimport_cases(engine_ops) -> list[tuple[str, str]]:
    return [(n, r) for n in lowered_names(engine_ops) for r in preimport_routes(n)]


# ---- the BEFORE-IMPORT routes: a fresh interpreter mutates `builtins` / `math` and only then imports pythscribe
def _preimport_mutate(name: str, route: str, ret: str):
    repl = eval(replacement(ret))  # noqa: S307 -- this module's own literal text
    attr = name[5:] if name.startswith("math.") else name
    ns = math if name.startswith("math.") else builtins
    old = getattr(ns, attr)
    if route in ("builtins-attr", "math-attr"):
        setattr(ns, attr, repl)
    elif route in ("builtins-deleted", "math-attr-deleted"):
        delattr(ns, attr)
    elif route == "math-const-value":
        setattr(math, attr, 1.0 if attr != "inf" else 1e308)
    else:
        raise ValueError(route)
    return lambda: setattr(ns, attr, old)  # the harness's own report (json) needs the builtins back


def _preimport_main(argv: list[str]) -> None:
    name, route, ops_path = argv[0], argv[1], argv[2]
    import importlib.util
    import warnings

    warnings.simplefilter("ignore")
    import pandas  # noqa: F401 -- the libraries first: only pythscribe is imported after the mutation
    import polars  # noqa: F401

    spec = importlib.util.spec_from_file_location("sweep_engine_ops", ops_path)
    ops = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ops)  # (the table module imports nothing from pythscribe)
    _, ret = expr_of(ops, name, "x")
    undo = _preimport_mutate(name, route, ret)
    out: dict = {}
    try:
        run = Runner(ops)
        mod = run.load(module_text(ops, name, route))
    except Exception as e:  # noqa: BLE001 -- the mutation broke pythscribe's own import: no kernel can run
        out["authority"] = (("library-breaks", type(e).__name__), ("refuse", "G-A1"))
        undo()
        print(json.dumps(out))
        return
    try:  # the control kernel (`x + 1.0`): does the mutation break pandas / polars / pythscribe themselves?
        ctl = run.entries(run.load(CONTROL_TEXT))
        broken = any(g != w and not (g[0] == "refuse" and e.endswith("strict")) for e, (g, w) in ctl.items())
    except Exception:  # noqa: BLE001 -- the libraries broke under the mutation
        broken = True
    if not broken:
        out.update(run.entries(mod, shadowed=True))
    v = run.verdict(mod)
    undo()
    out["authority"] = (("refuse", "G-A1") if v is not None else ("ok", "admitted"), ("refuse", "G-A1"))
    print(json.dumps(out))


def run_preimport(name: str, route: str, fault: str | None = None, ops_path: str | None = None) -> dict:
    """One before-import case in a fresh interpreter (`python -m`-free: this file run as a script)."""
    if ops_path is None:
        from pythscribe.data import engine_ops as EO

        ops_path = EO.__file__
    env = os.environ.copy()
    env.pop("PYTHSCRIBE_TEST_FAULT", None)
    if fault:
        env["PYTHSCRIBE_TEST_FAULT"] = fault
    env["PYTHONPATH"] = os.pathsep.join([str(Path(__file__).resolve().parents[3])] + sys.path)
    p = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--preimport", name, route, ops_path],
                       capture_output=True, text=True, env=env, timeout=600)
    if p.returncode != 0:
        raise RuntimeError(f"preimport child failed ({name}, {route}): {p.stderr[-2000:]}")
    res = json.loads(p.stdout.strip().splitlines()[-1])
    return {"name": name, "route": "preimport:" + route, "when": "before-import", "cells": classify_cells(res)}


def run_all(engine_ops=None, routes_only: tuple | None = None) -> dict:
    run = Runner(engine_ops)
    counts: dict = {}
    defects = []
    for name, route, when in all_cases(run.ops):
        if routes_only and route not in routes_only:
            continue
        res = run.run_case(name, route, when)
        for entry, (cls, got, want) in res["cells"].items():
            counts[cls] = counts.get(cls, 0) + 1
            if cls == "defect":
                defects.append([name, route, when, entry, repr(got), repr(want)])
    for name, route in preimport_cases(run.ops):
        if routes_only and "preimport:" + route not in routes_only:
            continue
        res = run_preimport(name, route, os.environ.get("PYTHSCRIBE_TEST_FAULT"), getattr(run.ops, "__file__", None))
        for entry, (cls, got, want) in res["cells"].items():
            counts[cls] = counts.get(cls, 0) + 1
            if cls == "defect":
                defects.append([name, res["route"], "before-import", entry, repr(got), repr(want)])
    twins = {}
    if not routes_only:
        for name in lowered_names(run.ops):
            t = run.run_twin(name)
            twins[name] = t["crossings"]
            if t["crossings"] < 1 or t["bad"]:
                defects.append([name, "unshadowed-twin", "-", "-", repr(t["bad"]), f"crossings {t['crossings']}"])
    return {"counts": counts, "defects": defects, "cases": len(all_cases(run.ops)) + len(preimport_cases(run.ops)),
            "twins": twins}


if __name__ == "__main__" and sys.argv[1:2] == ["--preimport"]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    _preimport_main(sys.argv[2:])

