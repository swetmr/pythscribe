"""The HELPER-VARIANT sweep of the engine's text-scope inclusion list: every composition class of the list (an
operation x the scalar class of each operand: `int` / `float` / `bool` or the NumPy scalar pandas hands a row kernel,
`np.int64` / `np.float64` / `np.bool_`) reached through a USER HELPER of the row module, in every way a value
crosses a call:

  * `inline`   -- the composition in the kernel itself (the reference form);
  * `param`    -- the operands are a helper's PARAMETERS (`h(A, B)` computes `x op y`);
  * `local`    -- the operands are a helper's LOCALS bound from its parameters (`u = x`, then `u op v`);
  * `return`   -- the operands are helpers' RESULTS (`g0(A) op g1(B)`, each `gi` returns its parameter);
  * `nested`   -- a helper calls a helper that computes it (`h(A, B)` -> `h1(x, y)`);
  * `default`  -- the last operand is a DEFAULTED parameter (left to its default when it is a Python class, passed
                  over the default otherwise);
  * `keyword`  -- the operands are passed by KEYWORD (`h(x=A, y=B)`);
  * `decorated` -- ONE unit only: the `param` helper under a decorator (`@wasm`, the identity in the row module).

Every helper is a plain, undecorated module-level def: the only helper the engine compiles into a kernel's unit (a
decorator can change what the name means, so a decorated helper is refused, `kernel-not-compilable`). The one
`decorated` unit pins that refusal: under `fallback="raise"` every row is that keyed refusal, and by default pandas'
outcome.

Each unit runs through the SHIPPED pip path (`DataFrame.apply(axis=1, engine=wasm)`), whose compile unit is the one the
engine assembles from the row module (the kernel and the helpers it calls; the binding gate is bypassed here: the
COMPILER's admission is under test), under BOTH policies, against pandas' own `apply` (`engine="python"`) on the
same frame, judged bit-exactly (`engine_math_sweep.same_outcome`): default -- pandas' outcome through any route;
strict -- pandas' outcome or a keyed refusal. The kernel returns the RAW value (a `str(row[...])` line puts it in
the text scope), so a NaN's sign and payload are observed.

    main([prog, "sweep", OUT.json, "--list=<inclusion_derived.json>", "--limit=N", "--ops=+,-"])
"""
from __future__ import annotations

import contextlib
import importlib.util
import itertools
import json
import sys
import tempfile
import warnings
from pathlib import Path

NP = {"int": "np.int64", "float": "np.float64", "bool": "np.bool_"}
PY_OF = {v: k for k, v in NP.items()} | {k: k for k in NP}
VARIANTS = ("inline", "param", "local", "return", "nested", "default", "keyword", "decorated")
BINOPS = {"+", "-", "*", "/", "//", "%", "**", "<<", ">>", "&", "|", "^", "<", "<=", "==", "!=", ">", ">="}
UNARY = {"neg": "-", "pos": "+", "invert": "~", "not": "not "}
LIT = {"int": "3", "float": "2.5", "bool": "True"}


# the shared judge (`engine_math_sweep`) imports the suite's helpers (`m3_common` -> `tests/pythscribe/_jit_cache`)
for _p in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[1]):
    if str(_p) not in sys.path:
        sys.path.append(str(_p))

from e2_inclusion import NAN_AXIS  # noqa: E402 -- THE NaN axis (quiet and signalling), shared with the derivation

VALUES = {
    "int": [0, 1, -1, 3, -3, 2 ** 53 + 1, 2 ** 62, 2 ** 63 - 1, -2 ** 63],
    "float": [0.0, -0.0, 0.5, -1.5, 2.5, 1e300, -1e300, 5e-324, float("inf"), float("-inf")] + NAN_AXIS,
}


# ------------------------------------------------------------------------------------------------ generation
def frame_of(classes: list[str], op: str = "") -> str | None:
    """The column dtype the row must have for the operand classes (None: unreachable in one row -- pandas makes an
    int64 and a float64 field one float64 row, so `np.int64` and `np.float64` never meet)."""
    if "np.int64" in classes and "np.float64" in classes:
        return None
    if "np.int64" in classes:
        return "int"
    if "np.float64" in classes:
        return "float"
    # an int exponent / shift count reads an int64 field (a float field's `int()` would make `int(1e300)` one)
    grows = op in ("**", "<<", "math.pow") and len(classes) > 1 and PY_OF[classes[1]] == "int"
    return "int" if grows else "float"


def operand(cls: str, col: str, frame: str) -> str:
    """An expression of the class over field `col` of a `frame` row."""
    f = f"row['{col}']"
    return {
        "np.int64": f, "np.float64": f,
        "np.bool_": f"({f} > {'0' if frame == 'int' else '0.5'})",
        "int": f"int({f})", "float": f"float({f})", "bool": f"(not {f})",
    }[cls]


def compose(op: str, xs: list[str]) -> str:
    a = xs[0]
    b = xs[1] if len(xs) > 1 else None
    if op in BINOPS or op in ("and", "or"):
        return f"{a} {op} {b}"
    if op in UNARY:
        return f"{UNARY[op]}{a}"
    if op == "truth":
        return f"1 if {a} else 0"
    if op == "format":
        return f"f\"{{{a}}}\""
    if op == "repr":
        return f"repr({a})"
    return f"{op}({', '.join(xs)})"


def _ret(op: str, res: str) -> str:
    return {"truth": "int", "format": "str", "repr": "str"}.get(op, res)


def unit_source(op: str, key: str, res: str, variant: str) -> tuple[str, list[str]] | None:
    """(the compile unit's text, the operand classes) of one variant, or None when the variant does not apply."""
    classes = key.split(",")
    frame = frame_of(classes, op)
    if frame is None or res == "?":
        return None
    cols = ["a", "b"][:len(classes)]
    ops = [operand(c, col, frame) for c, col in zip(classes, cols)]
    py = [PY_OF[c] for c in classes]
    names = ["x", "y"][:len(classes)]
    sig = ", ".join(f"{n}: {c}" for n, c in zip(names, py))
    r = _ret(op, res)
    helpers = ""
    if variant == "inline":
        expr = compose(op, ops)
    elif variant in ("param", "keyword", "decorated"):
        deco = "@wasm\n" if variant == "decorated" else ""
        helpers = f"{deco}def h({sig}) -> {r}:\n    return {compose(op, names)}\n\n\n"
        args = ", ".join(f"{n}={o}" for n, o in zip(names, ops)) if variant == "keyword" else ", ".join(ops)
        expr = f"h({args})"
    elif variant == "local":
        locs = [f"u{i}" for i in range(len(names))]
        binds = "".join(f"    {lv} = {n}\n" for lv, n in zip(locs, names))
        helpers = f"def h({sig}) -> {r}:\n{binds}    return {compose(op, locs)}\n\n\n"
        expr = f"h({', '.join(ops)})"
    elif variant == "return":
        for i, (o, c) in enumerate(zip(ops, py)):
            helpers += f"def g{i}(x: {c}) -> {c}:\n    return x\n\n\n"
        expr = compose(op, [f"g{i}({o})" for i, o in enumerate(ops)])
    elif variant == "nested":
        helpers = (f"def h1({sig}) -> {r}:\n    return {compose(op, names)}\n\n\n"
                   f"def h({sig}) -> {r}:\n    return h1({', '.join(names)})\n\n\n")
        expr = f"h({', '.join(ops)})"
    elif variant == "default":
        last = py[-1]
        dsig = ", ".join(f"{n}: {c}" for n, c in zip(names[:-1], py[:-1]))
        dsig = (dsig + ", " if dsig else "") + f"{names[-1]}: {last} = {LIT[last]}"
        helpers = f"def h({dsig}) -> {r}:\n    return {compose(op, names)}\n\n\n"
        # a Python last operand is left to its default (a constant); a NumPy one is passed over the default
        args = ops[:-1] if not classes[-1].startswith("np.") else ops
        expr = f"h({', '.join(args)})"
    else:
        raise ValueError(variant)
    head = "import math\n\n\n" if "math." in op else ""
    src = (f"{head}{helpers}def k(row) -> {r}:\n    t = str(row['a'])\n    return {expr}\n")
    return src, classes


def units(entries: list[tuple[str, str, str]]) -> list[dict]:
    out = []
    for op, key, res in entries:
        for v in VARIANTS:
            if v == "decorated" and any(o["variant"] == v for o in out):
                continue  # (one decorated unit: the first entry it applies to)
            u = unit_source(op, key, res, v)
            if u is None:
                continue
            src, classes = u
            out.append({"op": op, "key": key, "result": res, "variant": v, "src": src,
                        "frame": frame_of(classes, op), "ncols": len(classes)})
    return out


# ------------------------------------------------------------------------------------------------ execution
class CodeRuns:
    """Counts the Python executions of `fn`'s OWN code object (a profile hook on every thread), the tripwire of the
    scalar route's tests: a WASM run never executes it, a Python run (the body, the fallback oracle) does. It replaces
    swapping `udf.python_fn` for a wrapper, which the E3 records observe as a different live function (a new record,
    compiled from the wrapper's own source)."""

    def __init__(self, fn):
        self.code = getattr(fn, "__code__", None)
        self.calls: list = []

    def _prof(self, frame, event, arg):
        if event == "call" and frame.f_code is self.code:
            self.calls.append(frame.f_code.co_name)

    def __enter__(self):
        import threading

        sys.setprofile(self._prof)
        threading.setprofile_all_threads(self._prof)
        return self

    def __exit__(self, *exc):
        import threading

        threading.setprofile_all_threads(None)
        sys.setprofile(None)
        return False



_SEQ = [0]


def _load(src: str, d: Path):
    """The unit as a Python module (its `@wasm` is the identity there: pandas' own `apply` runs the Python functions)."""
    _SEQ[0] += 1
    name = f"e2h_unit_{_SEQ[0]}"
    p = d / f"{name}.py"
    p.write_text("from __future__ import annotations\n\n\ndef wasm(f):\n    return f\n\n\n" + src, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(name, p)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


@contextlib.contextmanager
def compile_unit(units_by_fn: dict):
    """The binding gate is not run (test harness). The compile unit is the engine's own (`engine.bound_unit`: the
    kernel and the plain module-level helpers it calls, read from the row module `_load` wrote, which holds
    `units_by_fn[fn]`)."""
    from pythscribe.data import engine as E

    orig_gate = E.WasmUdf._shadow_gate
    E.WasmUdf._shadow_gate = lambda self, *a, **k: None
    try:
        yield
    finally:
        E.WasmUdf._shadow_gate = orig_gate


def _frame(cols: dict):
    import numpy as np
    import pandas as pd

    return pd.DataFrame({c: np.array(v, dtype=dt) for c, (dt, v) in cols.items()})


def _obs(thunk, quiet: bool = True) -> tuple:
    try:
        with warnings.catch_warnings():
            if quiet:
                warnings.simplefilter("ignore")
            r = thunk()
        return ("ok", type(r).__name__, r)
    except Exception as e:  # noqa: BLE001 -- the exception is the observable
        return ("raise", type(e).__name__, str(e))


def _strict(thunk) -> tuple:
    """The strict policy's outcome: ("ok", type, value) | ("refused-compile" | "refused-data", reason, detail) |
    ("raise", class, message)."""
    from pythscribe.decorators import WasmEngineFallbackWarning, WasmEngineRefusal, WasmOutputOverflow

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", WasmEngineFallbackWarning)
            warnings.simplefilter("ignore", RuntimeWarning)
            g = thunk()
        return ("ok", type(g).__name__, g)
    except (WasmEngineRefusal, WasmOutputOverflow) as e:
        kind = "refused-compile" if "cannot be compiled" in str(e) else "refused-data"
        return (kind, getattr(e, "reason", None), str(e)[:200])
    except Exception as e:  # noqa: BLE001
        return ("raise", type(e).__name__, str(e))


def _default(thunk) -> tuple[tuple, int]:
    from pythscribe.decorators import WasmEngineFallbackWarning

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        r = _obs(thunk, quiet=False)
    return r, sum(isinstance(x.message, WasmEngineFallbackWarning) for x in w)


def _judge(want: tuple, got: tuple, dflt: tuple, warned: int, value: list, op: str | None = None,
           operands: list | None = None, side: str = "cpython") -> dict:
    """One row: bit-exact (`engine_math_sweep.same_outcome`), except a cell whose two operands are both NaN, of an
    operation the host-divergence list covers, which is judged by the documented rule (`two_nan_verdict`: pandas'
    result -- `side` computes it, CPython's float or NumPy -- and the engine's are each a NaN their row allows).
    `row["two_nan"]` marks such a row."""
    from engine_math_sweep import same_outcome, two_nan_cell, two_nan_verdict

    two = op is not None and operands is not None and two_nan_cell(op, operands) and want[0] == "ok"

    def same(g):
        if same_outcome(g, want):
            return True
        if not two or g[0] != "ok" or g[1] != want[1]:
            return False
        return two_nan_verdict(op, operands, [(side, "ok", want[-1]), ("engine", "ok", g[-1])]) == "documented"

    row = {"value": value, "want": repr(want)[:200], "warned": warned,
           "strict": "value" if got[0] == "ok" else got[0]}
    nan_ops = [v for v in (operands or []) if isinstance(v, float) and v != v]
    if two:
        row["two_nan"] = True
    elif operands is not None and len(operands) == 2 and len(nan_ops) == 1:
        row["single_nan"] = True  # exactly one NaN operand: judged bit for bit
    if nan_ops and not two:
        from engine_math_sweep import _float_bits, is_signalling

        row["nan"] = True  # a NaN operand, not a documented cell: judged bit for bit
        row["signalling"] = any(is_signalling(_float_bits(v)) for v in nan_ops)
    if got[0].startswith("refused"):
        row["reason"], row["detail"] = got[1], got[2]
    row["default_ok"] = same(dflt)
    internal = got[0] == "raise" and got[1] == "WasmInternalError"
    row["strict_ok"] = (got[0].startswith("refused") or same(got)) and not internal
    if not row["default_ok"]:
        row["default_got"] = repr(dflt)[:200]
    if not got[0].startswith("refused") and not same(got):
        row["strict_got"] = repr(got)[:200]
    return row


def run_unit(src: str, kname: str, cols: dict, d: Path | None = None, op: str | None = None,
             key: str | None = None) -> dict:
    """One unit on one frame (`cols`: name -> (dtype, values)) under both policies, judged per row: `default_ok`
    (pandas' outcome, bit-exact, through any route) and `strict_ok` (pandas' outcome or a keyed refusal). The whole
    frame runs first; when any of its runs raises (one row's exception stops the frame), every row runs alone."""
    from pythscribe import wasm
    from pythscribe.data import engine as E

    d = d or Path(tempfile.mkdtemp(prefix="e2h"))
    m = _load(src, d)
    fn = getattr(m, kname)
    df = _frame(cols)
    strict = wasm(fallback="raise")
    n = len(df)
    values = [[repr(v[1][i]) for v in cols.values()] for i in range(n)]
    raw = [[v[1][i] for v in cols.values()] for i in range(n)]
    side = "numpy" if key and "np." in key else "cpython"  # who computes the operation in pandas' own apply
    rows = []
    with compile_unit({fn: src}):
        want = _obs(lambda: df.apply(fn, axis=1).tolist())
        got = _strict(lambda: df.apply(fn, axis=1, engine=strict).tolist())
        dflt, warned = _default(lambda: df.apply(fn, axis=1, engine=wasm).tolist())
        whole = want[0] == "ok" and dflt[0] == "ok" and got[0] in ("ok", "refused-compile")
        if whole:
            for i in range(n):
                g = got if got[0] != "ok" else ("ok", type(got[2][i]).__name__, got[2][i])
                rows.append(_judge(("ok", type(want[2][i]).__name__, want[2][i]), g,
                                   ("ok", type(dflt[2][i]).__name__, dflt[2][i]), warned if i == 0 else 0, values[i],
                                   op, raw[i], side))
        else:
            for i in range(n):
                one = df.iloc[i:i + 1]
                w1 = _obs(lambda: one.apply(fn, axis=1).tolist()[0])
                g1 = _strict(lambda: one.apply(fn, axis=1, engine=strict).tolist()[0])
                d1, wn = _default(lambda: one.apply(fn, axis=1, engine=wasm).tolist()[0])
                rows.append(_judge(w1, g1, d1, wn, values[i], op, raw[i], side))
    with E._UDFS_LOCK:
        E._UDFS.clear()
    return {"rows": rows, "default_ok": all(r["default_ok"] for r in rows),
            "strict_ok": all(r["strict_ok"] for r in rows),
            "strict": sorted({r["strict"] for r in rows}), "want": rows[0]["want"] if rows else None,
            "strict_got": next((r.get("strict_got") for r in rows if r.get("strict_got")), None)
            or next((r.get("detail") for r in rows if r.get("detail")), None),
            "default_got": next((r.get("default_got") for r in rows if r.get("default_got")), None),
            "warned": sum(r["warned"] for r in rows)}


# `**` / `<<` grow a Python int with the right operand: an exponent / shift count is never an edge value beyond 64
# (CPython would build an int of up to 2**63 digits; the derivation's rule, `e2_inclusion.SMALL_INTS`)
GROWS = ("**", "<<", "math.pow")
SMALL_INTS = [0, 1, -1, 2, 3, -3, 62, 63, 64]


def columns_for(u: dict) -> dict:
    """The unit's frame: every pair of the catalogue (one column per operand, both of the frame's dtype)."""
    vals = VALUES[u["frame"]]
    dt = "int64" if u["frame"] == "int" else "float64"
    if u["ncols"] == 1:
        return {"a": (dt, vals)}
    right = SMALL_INTS if u["op"] in GROWS and u["frame"] == "int" else vals
    pairs = list(itertools.product(vals, right))
    return {"a": (dt, [p[0] for p in pairs]), "b": (dt, [p[1] for p in pairs])}


def committed_list() -> list[dict]:
    """Every candidate key of the derivation (`e2_inclusion.candidates`), `established` iff the COMMITTED table the
    shipped compiler reads (`crates/pyths_codegen_wasm/src/engine_inclusion.rs`) lists it."""
    import re

    from e2_inclusion import candidates

    table = Path(__file__).resolve().parents[3] / "crates" / "pyths_codegen_wasm" / "src" / "engine_inclusion.rs"
    listed = set(re.findall(r'\("([^"]*)", "([^"]*)"\)', table.read_text(encoding="utf-8")))
    return [{"op": op, "key": key, "result": res, "established": (op, key) in listed} for op, key, res in candidates()]


def sweep(out: str, list_path: str, limit: int | None = None, ops: set | None = None) -> int:
    import gc

    rows = committed_list() if list_path in ("", "committed") else json.loads(Path(list_path).read_text())
    # EVERY candidate key of the list's derivation (established or not): an established key must give pandas' outcome
    # through every boundary, an unestablished one must be refused through every boundary (a boundary that loses the
    # class admits it -- the paired control `engine_provenance_call_boundary_dropped`)
    entries = [(r["op"], r["key"], r["result"]) for r in rows if ops is None or r["op"] in ops]
    est = {(r["op"], r["key"]) for r in rows if r["established"]}
    us = units(entries)[:limit] if limit else units(entries)
    d = Path(tempfile.mkdtemp(prefix="e2hs"))
    sys.path.insert(0, str(d))
    res = []
    for i, u in enumerate(us):
        if i % 100 == 0:
            print(f"[{i}/{len(us)}]", flush=True)
        r = run_unit(u["src"], "k", columns_for(u), d, u["op"], u["key"])
        n_def = sum(not x["default_ok"] for x in r["rows"])
        n_str = sum(not x["strict_ok"] for x in r["rows"])
        res.append({k: u[k] for k in ("op", "key", "result", "variant", "frame")} | {
            "established": (u["op"], u["key"]) in est,
            "rows": len(r["rows"]), "default_differ": n_def, "strict_differ": n_str, "strict": r["strict"],
            "two_nan_rows": sum(1 for x in r["rows"] if x.get("two_nan")),
            "single_nan_rows": sum(1 for x in r["rows"] if x.get("single_nan")),
            "single_nan_differ": sum(1 for x in r["rows"] if x.get("single_nan")
                                     and not (x["default_ok"] and x["strict_ok"])),
            "nan_rows": sum(1 for x in r["rows"] if x.get("nan")),
            "nan_differ": sum(1 for x in r["rows"] if x.get("nan") and not (x["default_ok"] and x["strict_ok"])),
            "signalling_rows": sum(1 for x in r["rows"] if x.get("signalling")),
            "signalling_differ": sum(1 for x in r["rows"] if x.get("signalling")
                                     and not (x["default_ok"] and x["strict_ok"])),
            "reason": next((x.get("reason") for x in r["rows"] if x.get("reason")), None),
            "witness": next((x for x in r["rows"] if not (x["default_ok"] and x["strict_ok"])), None),
            "src": u["src"]})
        gc.collect()
    Path(out).write_text(json.dumps(res, indent=0), encoding="utf-8")
    n_rows = sum(x["rows"] for x in res)
    by_v = {v: sum(1 for x in res if x["variant"] == v) for v in VARIANTS}
    compiled = sum(1 for x in res if "value" in x["strict"] or "raise" in x["strict"])
    print(f"E2-HELPERS: candidate keys {len(entries)} (established {len(est & {(o, k) for o, k, _ in entries})}) units {len(res)} {by_v} rows {n_rows}; units compiled {compiled}, "
          f"refused {len(res) - compiled}; rows differing from pandas: default {sum(x['default_differ'] for x in res)}"
          f", strict {sum(x['strict_differ'] for x in res)}; two-NaN rows (judged by the documented rule) "
          f"{sum(x['two_nan_rows'] for x in res)}; one-NaN rows exact "
          f"{sum(x['single_nan_rows'] - x['single_nan_differ'] for x in res)}/{sum(x['single_nan_rows'] for x in res)}"
          f"; NaN rows (not documented) exact {sum(x['nan_rows'] - x['nan_differ'] for x in res)}/"
          f"{sum(x['nan_rows'] for x in res)}, with a signalling NaN "
          f"{sum(x['signalling_rows'] - x['signalling_differ'] for x in res)}/{sum(x['signalling_rows'] for x in res)}")
    return 1 if any(x["default_differ"] or x["strict_differ"] for x in res) else 0


def main(argv):
    if argv[1] == "sweep":
        opt = {a.split("=", 1)[0]: a.split("=", 1)[1] for a in argv[3:] if "=" in a}
        return sweep(argv[2], opt.get("--list", ""), int(opt["--limit"]) if "--limit" in opt else None,
                     set(opt["--ops"].split(",")) if "--ops" in opt else None)
    raise SystemExit(__doc__)

