"""Generated rows for module-level helpers compiled into an engine kernel's unit, each against CPython's own answer
(the plain function: `Series.map(f)` / `DataFrame.apply(f, axis=1)`), on the SHIPPED path (release pyths, wasmtime).

The case space is the product of
  * the helper shapes: a plain helper, a chain, a helper recursing on itself, two helpers recursing on each other,
    a helper calling back into the kernel (K1), the kernel recursing on itself (K1);
  * the bindings a call edge can meet after the kernel was compiled (`ROUTES`): another def, a lambda, a
    non-callable, a builtin, unbound, a new function of the same code, a replaced code object, added defaults;
    each then RESTORED (the compiled kernel must answer again);
  * a helper's OWN builtins namespace (`types.FunctionType` with a globals dict naming another `__builtins__`):
    untouched, one of its builtins rebound before or after the first call, deleted;
  * a row field's NumPy scalar reaching a helper's parameter, for every class-dependent operation the engine
    table governs (`math.floor` / `ceil` / `trunc`, `**`, `pow`) and value-decided ones, directly, through a chain,
    a local, recursion, and a conversion;
  * every entry: K1 `Series.map(engine=...)`, K2 `DataFrame.apply(axis=1, engine=...)` and `wasm(g)(df)`;
  * both fallback modes: `"raise"` (CPython's exact answer, or a loud `WasmEngineRefusal`) and the default (CPython's
    exact answer, always).

`run_all()` returns the per-row records; `wrong` counts a row whose answer is neither CPython's nor (under
`"raise"`) a refusal. Observable per row: each cell's type and value bits (the sign of zero and NaN), or the
exception's type and message.
"""
from __future__ import annotations

import builtins
import importlib.util
import itertools
import os
import struct
import sys
import tempfile
import types
import warnings

import numpy as np
import pandas as pd

from pythscribe import wasm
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
    except Exception as e:  # noqa: BLE001
        return ("raise", type(e).__name__, str(e).split("\n")[0])
    return ("ok", str(r.dtype), [bits(v) for v in r.tolist()])


_DIR = [None]
_SEQ = itertools.count()


def load(src: str):
    if _DIR[0] is None:
        _DIR[0] = tempfile.mkdtemp(prefix="helper_rows_")
    name = f"helper_rows_{os.getpid()}_{next(_SEQ)}"
    path = os.path.join(_DIR[0], name + ".py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(src)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------------------------------- shapes and routes
SHAPES = {
    "plain": ("def h(x: float) -> float:\n    return x * 2.0 + 1.0\n", "h"),
    "chain": ("def g(x: float) -> float:\n    return x + 1.0\n\n\ndef h(x: float) -> float:\n    return g(x) * 2.0\n",
              "h"),
    "self_rec": ("def h(x: float, n: int) -> float:\n    if n <= 0:\n        return x\n    return h(x * 0.5, n - 1)\n",
                 "h"),
    "mutual": ("def g(x: float, n: int) -> float:\n    if n <= 0:\n        return x\n    return h(x + 1.0, n - 1)\n\n\n"
               "def h(x: float, n: int) -> float:\n    if n <= 0:\n        return x\n    return g(x * 2.0, n - 1)\n", "h"),
}
# a module global named like an ATTRIBUTE the kernel reads (`floor` of `math.floor`), bound to a closure: CPython never
# reads it (an attribute is not a global read), the observation does (`co_names` holds attribute names too), and
# the helper observed after it must still be the one compiled
SHAPES["attr_named_closure"] = (
    "import math\n\n\ndef _make():\n    c = 2.0\n\n    def f(x):\n        return x * c\n    return f\n\n\n"
    "floor = _make()\n\n\ndef h(x: float) -> float:\n    return float(math.floor(x)) + 0.5\n", "h")
# (attr_named_closure: the attribute read BEFORE the helper's call)
CALL = {"attr_named_closure": "float(math.floor({a})) + h({a})", "plain": "h({a})", "chain": "h({a})", "self_rec": "h({a}, 3)", "mutual": "h({a}, 3)"}
# the helper names each shape's kernel reaches (each is a rebinding target)
TARGETS = {"attr_named_closure": ("h",), "plain": ("h",), "chain": ("h", "g"), "self_rec": ("h",), "mutual": ("h", "g")}

OTHER = "def other(x: float, n: int = 0) -> float:\n    return x * 3.0 - 1.0\n"


def shape_module(shape: str) -> str:
    body, _ = SHAPES[shape]
    k1 = CALL[shape].format(a="x")
    k2 = CALL[shape].format(a="row['a']")
    return (body + "\n\n" + OTHER + "\n\n"
            f"def k(x: float) -> float:\n    return {k1}\n\n\n"
            f"def kr(row) -> float:\n    return {k2} * row['b']\n")


# a helper calling back into the kernel by its global name, and the kernel recursing on itself (K1 only: a row
# kernel takes the row)
KERNEL_EDGE = {
    "helper_to_kernel": ("def h(x: int) -> int:\n    if x > 0:\n        return k(x - 1)\n    return 0\n\n\n"
                         "def k(x: int) -> int:\n    return h(x) + 1\n"),
    "kernel_self": "def k(x: int) -> int:\n    if x > 0:\n        return k(x - 1) + 2\n    return 0\n",
}
INT_OTHER = "def other(x: int) -> int:\n    return 100\n"

ROUTES = ("other_def", "lambda", "int", "builtin", "delete", "same_code", "code", "defaults")


def apply_route(mod, name: str, route: str) -> None:
    g = mod.__dict__
    if route == "other_def":
        g[name] = g["other"]
    elif route == "lambda":
        g[name] = lambda *a: 7.0 if isinstance(a[0], float) else 7
    elif route == "int":
        g[name] = 5
    elif route == "builtin":
        g[name] = abs
    elif route == "delete":
        del g[name]
    elif route == "same_code":
        f = g[name]
        g[name] = types.FunctionType(f.__code__, g, name, f.__defaults__, f.__closure__)
    elif route == "code":
        g[name].__code__ = g["other"].__code__
    elif route == "defaults":
        f = g[name]
        n = f.__code__.co_argcount
        f.__defaults__ = (0,) * n  # every parameter defaulted (CPython: same values for full calls)
    else:
        raise ValueError(route)


def restore(mod, name: str, saved) -> None:
    f, code, defaults = saved
    mod.__dict__[name] = f
    f.__code__ = code
    f.__defaults__ = defaults


SER = [0.5, -1.25, 3.0, 0.0, -0.0, 1e10]
INT_SER = [1, 2, 0, 3]
FRAME = {"a": [0.5, -1.0, 2.0, -0.0], "b": [1.0, 2.0, -0.5, 3.0]}


def entries_k1(fn, series):
    s = pd.Series(series)
    for mode in MODES:
        eng = wasm(fallback=mode)
        yield ("K1.map", mode, lambda e=eng: s.map(fn, engine=e), lambda: s.map(fn))


def entries_k2(fn, df):
    for mode in MODES:
        eng = wasm(fallback=mode)
        yield ("K2.apply", mode, lambda e=eng: df.apply(fn, axis=1, engine=e), lambda: df.apply(fn, axis=1))
        udf = wasm(fn, fallback=mode)
        yield ("K2.wrapper", mode, lambda u=udf: u(df), lambda: df.apply(fn, axis=1))


# the engine's documented loud outcomes where CPython returns a value it cannot represent: an int result past int64
# (`WasmOutputOverflow`: "refused rather than wrapped"). Never a value; reported separately from a refusal.
LOUD = ("WasmOutputOverflow",)


def judge(mode: str, got, want) -> str:
    if got == want:
        return "equal" if want[0] == "ok" else "equal_raise"
    if mode == "raise" and got[0] == "refuse":
        return "refused"
    if got[0] == "raise" and got[1] in LOUD and want[0] == "ok":
        return "loud"
    return "WRONG"


def _row(family, case, entry, mode, got, want, n):
    return {"family": family, "case": case, "entry": entry, "mode": mode, "verdict": judge(mode, got, want),
            "got": got, "want": want, "cells": n}


# --------------------------------------------------------------------------------------------- the families
def family_shapes():
    """Every shape, no rebinding: compiled (or refused under "raise") and equal."""
    for shape in SHAPES:
        mod = load(shape_module(shape))
        for entry, mode, eng, ora in itertools.chain(entries_k1(mod.k, SER), entries_k2(mod.kr, pd.DataFrame(FRAME))):
            yield _row("shape", shape, entry, mode, observe(eng), observe(ora), len(SER))


def family_routes():
    """Warm, apply a route to one call edge's name, call (CPython's answer for the NEW binding), restore, call."""
    for shape, route in itertools.product(SHAPES, ROUTES):
        for target in TARGETS[shape]:
            for kind in ("K1", "K2"):
                mod = load(shape_module(shape))
                fn = mod.k if kind == "K1" else mod.kr
                ents = list(entries_k1(fn, SER) if kind == "K1" else entries_k2(fn, pd.DataFrame(FRAME)))
                for entry, mode, eng, ora in ents:
                    observe(eng)  # warm: the kernel compiled with the current helpers
                saved = (mod.__dict__[target], mod.__dict__[target].__code__, mod.__dict__[target].__defaults__)
                apply_route(mod, target, route)
                case = f"{shape}:{target}:{route}"
                for entry, mode, eng, ora in ents:
                    yield _row("route", case, entry, mode, observe(eng), observe(ora), len(SER))
                restore(mod, target, saved)
                for entry, mode, eng, ora in ents:
                    yield _row("route", case + ":restored", entry, mode, observe(eng), observe(ora), len(SER))
    for edge, route in itertools.product(KERNEL_EDGE, ROUTES + ("none",)):
        mod = load(KERNEL_EDGE[edge] + "\n\n" + INT_OTHER)
        fn = mod.k
        ents = list(entries_k1(fn, INT_SER))
        for entry, mode, eng, ora in ents:
            observe(eng)
        saved = (mod.k, mod.k.__code__, mod.k.__defaults__)
        if route != "none":
            apply_route(mod, "k", route)
        case = f"{edge}:k:{route}"
        for entry, mode, eng, ora in ents:
            yield _row("kernel_edge", case, entry, mode, observe(eng), observe(ora), len(INT_SER))
        restore(mod, "k", saved)
        for entry, mode, eng, ora in ents:
            yield _row("kernel_edge", case + ":restored", entry, mode, observe(eng), observe(ora), len(INT_SER))


PRIVATE = {
    "abs": ("def h(x: float) -> float:\n    return abs(x) + 1.0\n", lambda x: 99.0),
    "round": ("def h(x: float) -> int:\n    return round(x)\n", lambda x: 42),
    "min": ("def h(x: float) -> float:\n    return min(x, 1.0)\n", lambda a, b: -5.0),
    "float": ("def h(x: float) -> float:\n    return float(x) * 2.0\n", lambda x: 8.0),
}


def with_builtins(mod, name: str, b: dict):
    """`name`'s function re-made with the SAME globals but its own builtins namespace `b`."""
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


def family_private_builtins():
    for bname, (hsrc, repl) in PRIVATE.items():
        ret = "int" if bname == "round" else "float"
        src = (hsrc + f"\n\ndef k(x: float) -> {ret}:\n    return h(x)\n\n\n"
               f"def kr(row) -> {ret}:\n    return h(row['a'])\n")
        if bname == "abs":  # the kernel lowering a builtin itself too: two proved functions in one unit
            src = (hsrc + "\n\ndef k(x: float) -> float:\n    return h(x) + abs(x)\n\n\n"
                   "def kr(row) -> float:\n    return h(row['a']) + abs(row['b'])\n")
        for route in ("untouched", "rebound_after_warm", "rebound_before", "deleted_after_warm", "restored"):
            for kind in ("K1", "K2"):
                mod = load(src)
                b = dict(builtins.__dict__)
                with_builtins(mod, "h", b)
                if route == "rebound_before":
                    b[bname] = repl
                fn = mod.k if kind == "K1" else mod.kr
                ents = list(entries_k1(fn, SER) if kind == "K1" else entries_k2(fn, pd.DataFrame(FRAME)))
                for entry, mode, eng, ora in ents:
                    observe(eng)
                if route in ("rebound_after_warm", "restored"):
                    b[bname] = repl
                elif route == "deleted_after_warm":
                    del b[bname]
                if route == "restored":
                    for entry, mode, eng, ora in ents:
                        observe(eng)
                    b[bname] = builtins.__dict__[bname]
                for entry, mode, eng, ora in ents:
                    yield _row("private_builtins", f"{bname}:{route}", entry, mode, observe(eng), observe(ora),
                               len(SER))


NP_OPS = {
    # class-dependent: NumPy's protocol / power differs from Python's
    "floor": ("import math\n\n\ndef h(x: int) -> int:\n    return math.floor(x)\n", "int"),
    "ceil": ("import math\n\n\ndef h(x: int) -> int:\n    return math.ceil(x)\n", "int"),
    "trunc": ("import math\n\n\ndef h(x: int) -> int:\n    return math.trunc(x)\n", "int"),
    "floor_f": ("import math\n\n\ndef h(x: float) -> int:\n    return math.floor(x)\n", "float"),
    "pow_ff": ("def h(x: float, y: float) -> float:\n    return x ** y\n", "float2"),
    "pow_builtin": ("def h(x: float, y: float) -> float:\n    return pow(x, y)\n", "float2"),
    "pow_int_lit": ("def h(x: int) -> int:\n    return x ** 2\n", "int"),
    # value-decided: the Python value is NumPy's value
    "mul": ("def h(x: float, y: float) -> float:\n    return x * y - 1.0\n", "float2"),
    "cmp": ("def h(x: float, y: float) -> bool:\n    return x < y\n", "float2"),
    "add_int": ("def h(x: int) -> int:\n    return x + 1\n", "int"),
}
ROUTE_IN = {
    "direct": ("def k(row) -> {r}:\n    return h({args})\n", ""),
    "chain": ("def k(row) -> {r}:\n    return h2({args})\n", "def h2({params}) -> {r}:\n    return h({pargs})\n"),
    "local": ("def k(row) -> {r}:\n    v = {first}\n    return h({rest})\n", ""),
    "recursion": ("def k(row) -> {r}:\n    return h3({args}, 2)\n",
                  "def h3({params}, n: int) -> {r}:\n    if n <= 0:\n        return h({pargs})\n"
                  "    return h3({pargs}, n - 1)\n"),
    "converted": ("def k(row) -> {r}:\n    return h({conv})\n", ""),
    # no call: the operation in the kernel itself, on the row's fields (the entry's own provenance)
    # (each local COMPUTED from a field -- `+ 0` / `* 1.0` keep a NumPy scalar's class -- so its class is the
    # local's own provenance, not the field's)
    "inline": ("def k(row) -> {r}:\n    x = {first}{keep}\n{yline}    return {expr}\n", ""),
}
NP_FRAMES = {
    "int": [("int64", pd.DataFrame({"x": np.array([2 ** 53 + 1, 3, -7, 0], dtype="int64")})),
            ("int64+float64", pd.DataFrame({"x": np.array([2 ** 53 + 1, 3, -7, 0], dtype="int64"),
                                            "f": [0.5, 1.0, 2.0, 3.0]}))],
    "float": [("float64", pd.DataFrame({"x": [2.5, -0.5, 1e300, -0.0]}))],
    "float2": [("float64", pd.DataFrame({"x": [0.0, 2.0, -8.0, 1e300], "y": [-1.0, 0.5, 1.0 / 3.0, 2.0]})),
               ("int64+float64", pd.DataFrame({"x": np.array([0, 2, 4, 1], dtype="int64"),
                                               "y": [-1.0, 0.5, -2.0, 1e10]}))],
}
RET = {"int": "int", "float": "int", "float2": "float"}


def np_module(op: str, route: str) -> str:
    hsrc, cls = NP_OPS[op]
    two = cls == "float2"
    r = "bool" if op == "cmp" else ("int" if cls in ("int", "float") else "float")
    ty = "float" if cls in ("float", "float2") else "int"
    params = "x: float, y: float" if two else f"x: {ty}"
    pargs = "x, y" if two else "x"
    args = "row['x'], row['y']" if two else "row['x']"
    first = "row['x']"
    rest = "v, row['y']" if two else "v"
    conv = (f"{ty}(row['x']), {ty}(row['y'])" if two else f"{ty}(row['x'])")
    ksrc, extra = ROUTE_IN[route]
    expr = hsrc.rstrip().splitlines()[-1].strip()[len("return "):]
    keep = " * 1.0" if ty == "float" else " + 0"
    yline = "    y = row['y'] * 1.0\n" if two else ""
    fmt = dict(r=r, args=args, params=params, pargs=pargs, first=first, rest=rest, conv=conv, expr=expr, yline=yline, keep=keep)
    return hsrc + "\n\n" + (extra.format(**fmt) + "\n\n" if extra else "") + ksrc.format(**fmt)


def family_numpy():
    for op, route in itertools.product(NP_OPS, ROUTE_IN):
        cls = NP_OPS[op][1]
        mod = load(np_module(op, route))
        for fname, df in NP_FRAMES[cls]:
            for entry, mode, eng, ora in entries_k2(mod.k, df):
                yield _row("numpy_param", f"{op}:{route}:{fname}", entry, mode, observe(eng), observe(ora), len(df))
        if route == "direct":  # the K1 twin: Series.map hands Python scalars (`astype(object)`), so compiled + equal
            s = NP_FRAMES[cls][0][1]["x"]
            k1 = load(NP_OPS[op][0] + "\n\n" + (
                f"def k(x: float) -> {'bool' if op == 'cmp' else 'float'}:\n    return h(x, 2.0)\n" if cls == "float2" else
                f"def k(x: {'float' if cls == 'float' else 'int'}) -> {'bool' if op == 'cmp' else 'int'}:\n"
                "    return h(x)\n"))
            for entry, mode, eng, ora in entries_k1(k1.k, list(s)):
                yield _row("numpy_param", f"{op}:K1", entry, mode, observe(eng), observe(ora), len(s))


REFUSED_SHAPES = {
    "closure": ("def make():\n    c = 2.0\n    def h(x: float) -> float:\n        return x * c\n    return h\n\n\n"
                "h = make()\n"),
    "decorated": ("import functools\n\n\n@functools.lru_cache(maxsize=None)\ndef h(x: float) -> float:\n"
                  "    return x * 2.0\n"),
    "decorated_wraps": ("import functools\n\n\ndef deco(f):\n    @functools.wraps(f)\n    def w(x):\n"
                        "        return f(x) + 1.0\n    return w\n\n\n@deco\ndef h(x: float) -> float:\n"
                        "    return x * 2.0\n"),
    "builtin_function": "from math import fabs as h\n",
    "foreign_def": "from json.decoder import py_scanstring as h\n",
    "lambda": "h = lambda x: x * 2.0\n",
}


def family_refused_shapes():
    """Helpers the unit cannot carry exactly: refused under "raise", CPython's answer by default."""
    for shape, hsrc in REFUSED_SHAPES.items():
        mod = load(hsrc + "\n\ndef k(x: float) -> float:\n    return h(x)\n\n\n"
                   "def kr(row) -> float:\n    return h(row['a'])\n")
        for entry, mode, eng, ora in itertools.chain(entries_k1(mod.k, SER), entries_k2(mod.kr, pd.DataFrame(FRAME))):
            yield _row("refused_shape", shape, entry, mode, observe(eng), observe(ora), len(SER))


FAMILIES = {"shape": family_shapes, "route": family_routes, "private_builtins": family_private_builtins,
            "numpy_param": family_numpy, "refused_shape": family_refused_shapes}


def run(family: str) -> list:
    return list(FAMILIES[family]())


def run_all() -> list:
    out = []
    for fam in FAMILIES:
        out.extend(run(fam))
    return out
