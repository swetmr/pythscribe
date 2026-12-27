"""E2 generated COMPOSITION sweep: number-to-text kernels whose formatted value is an arithmetic / comparison
composition, through the shipped engine path vs CPython 3.14.7 (pandas `engine="python"` / `Series.map`).

Axes (generated, crossed):
  * the operator: every binary operator the engine table knows (`+ - * / // % ** << >> & | ^`), every comparison
    (`< <= == != > >=`), the unary `-` / `+` / `abs`;
  * operand provenance, each side: a row FIELD (`row['a']`: the NumPy scalar pandas hands a row kernel under a
    numeric row dtype), a second field, a LOCAL bound from a field, a CONVERTED field (`float(row['a'])` /
    `int(row['a'])`: a Python scalar), a LITERAL (zero, signed zero, small, 2**53 + 1, a fraction), the K1 element
    PARAMETER (`Series.map`: a Python scalar), and the augmented-assignment form;
  * the frame: float64, int64 and a mixed int64 / float64 frame (K2), or the K1 Series;
  * the text form: `f"{E}"`, `str(E)` through a local, and a NUMERIC signature that builds the text
    (`len(str(E))`), plus the numeric twin (`-> T: return E`, no text: E2's scope ends there);
  * the edge values of the data: zero, signed zero, +-1, a fraction, 1e300, inf, nan, 2**53, 2**53 + 1, the int64
    limits.
  * the operand's SCALAR CLASS as it arises in the row (the inclusion list's key): a comparison of fields (an
    `np.bool_` under a numeric row dtype) and `not` of a field (a Python `bool`) as operands of every operator
    (`path == "row_bool"`), and an `object`-dtype frame (int, float and bool columns: the fields are the Python
    objects, `path == "row_obj"`).
Observables per row, under EACH policy: the value and its type, the exception class AND message; under
`fallback="raise"` also the REPLAY route of a raise (`wasm_err_code`: the kernel raised and the host replayed
CPython's own exception for the row) and the refusal's reason / phase; under the default policy the result and the
`WasmEngineFallbackWarning` count.

Verdicts: the strict label EQUAL / EQUAL_RAISE (replayed) / REFUSED (compile, keyed) / REFUSED_DATA / DIFF, plus the
per-policy judgement: `default_ok` (CPython's value or exception, through ANY route) and `strict_ok` (CPython's value
or exception, or a keyed refusal; a `WasmInternalError` is never ok). The numeric twins (`path == "row_numeric"`) are
outside E2's scope and are reported, not judged (their merge-base outcome is the comparison)."""
from __future__ import annotations

import importlib.util
import itertools
import json
import math
import struct
import sys
import tempfile
import warnings
from pathlib import Path

BIN = ["+", "-", "*", "/", "//", "%", "**", "<<", ">>", "&", "|", "^"]
CMP = ["<", "<=", "==", "!=", ">", ">="]
UNARY = ["-", "+", "abs"]
# a literal operand, per class: zero, signed zero, small, the first int not exact in a double, a fraction
LIT = {"float": ["0.0", "-0.0", "2.0", "0.5", "9007199254740992.0"], "int": ["0", "2", "-3", "9007199254740993"]}
# e2build4 M-N: the NaNs by sign and payload (the judge is bit-exact: `engine_math_sweep.same_outcome`)
_PAYLOAD_NAN = struct.unpack("<d", struct.pack("<Q", 0xFFF80000DEADBEEF))[0]
DATA = {"float": [0.0, -0.0, 1.0, -1.5, 0.5, 1e300, math.inf, math.nan, -math.nan, _PAYLOAD_NAN, 9007199254740992.0],
        "int": [0, 1, -1, 3, 2 ** 53 + 1, 2 ** 63 - 1, -2 ** 63]}
FRAMES = {"f64": ("float", "float"), "i64": ("int", "int"), "mix": ("int", "float")}  # (a, b) column classes
# the object frame (a bool column makes the common row dtype `object`: every field is the Python object)
OBJ = ("int", "float")
# the boolean operands of `row_bool`: a comparison of a field (NumPy's `np.bool_` under a numeric row dtype), `not`
# of a field and a literal (Python `bool`s)
BOOLS = {"f64": ["(row['a'] > 0.0)", "(row['b'] > 1.0)", "(not row['a'])", "True"],
         "i64": ["(row['a'] > 0)", "(row['b'] > 1)", "(not row['a'])", "True"]}
FORMS = ["fstr", "local_str", "len_str"]
# `**` / `<<` grow a Python int with the right operand: an exponent / shift count is never an edge value beyond 64
# (CPython would build an int of up to 2**63 digits); every other operand keeps the whole catalogue
GROWS = ("**", "<<")
BIG_LIT = ("9007199254740993", "9007199254740992.0")
SMALL = 64

# the shared judge (`engine_math_sweep`) imports the suite's helpers (`m3_common` -> `tests/pythscribe/_jit_cache`)
for _p in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[1]):
    if str(_p) not in sys.path:
        sys.path.append(str(_p))



def _sides(frame: str):
    """(left, right, the literal's class) operand templates of a K2 cell."""
    a, b = FRAMES[frame]
    conv = {"float": "float(row['a'])", "int": "int(row['a'])"}[a]
    out = [("row['a']", "row['b']", None)]
    for cls in ("float", "int"):
        for lit in LIT[cls]:
            out += [("row['a']", lit, cls), (lit, "row['a']", cls), ("y", lit, cls), (conv, lit, cls)]
    out += [(conv, "row['b']", None)]
    return out


def _bin_ok(op: str, l: str, r: str) -> bool:
    """CPython defines the operator for the operand classes (floats have no shifts / bit operators)."""
    return not (op in ("<<", ">>", "&", "|", "^") and "float" in (l, r))


def _cls(side: str, frame: str, lit_cls: str | None) -> str:
    a, b = FRAMES[frame]
    if side.startswith(("row['a']", "y")):
        return a
    if side == "row['b']":
        return b
    if side.startswith("float("):
        return "float"
    if side.startswith("int("):
        return "int"
    return lit_cls or "int"


def _body(form: str, expr: str, pre: str = "") -> tuple[str, str]:
    if form == "fstr":
        return "str", f"{pre}    return f\"{{{expr}}}\"\n"
    if form == "local_str":
        return "str", f"{pre}    z = {expr}\n    return str(z)\n"
    if form == "len_str":
        return "int", f"{pre}    return len(str({expr}))\n"
    raise ValueError(form)


def build_cells(limit: int | None = None) -> list[dict]:
    cells = []

    def add(path, frame, op, expr, form, src_sig, pre=""):
        ret, body = _body(form, expr, pre) if form != "numeric" else ("T", f"{pre}    return {expr}\n")
        cells.append({"path": path, "frame": frame, "op": op, "expr": expr, "form": form,
                      "sig": src_sig, "ret": ret, "body": body})

    for frame in FRAMES:
        for op in BIN + CMP:
            for l, r, lc in _sides(frame):
                cl, cr = _cls(l, frame, lc), _cls(r, frame, lc)
                if not _bin_ok(op, cl, cr) or (op in GROWS and r in BIG_LIT):
                    continue
                pre = "    y = row['a']\n" if "y" in (l, r) else ""
                expr = f"{l} {op} {r}"
                for form in (FORMS if frame != "mix" else ["fstr"]):
                    add("row", frame, op, expr, form, "row", pre)
                if op in BIN and l == "row['a']" and lc is not None:  # the augmented form of the same operation
                    add("row_aug", frame, op + "=", f"y {op}= {r}", "fstr", "row")
            add("row_numeric", frame, op, f"row['a'] {op} row['b']", "numeric", "row") if _bin_ok(
                op, *FRAMES[frame]) else None
        for op in UNARY:
            expr = f"abs(row['a'])" if op == "abs" else f"{op}row['a']"
            for form in FORMS:
                add("row", frame, op, expr, form, "row")
    # the operand classes the inclusion list keys on: comparison-produced booleans (and their Python twins)
    for frame in ("f64", "i64"):
        for op in BIN + CMP:
            for l, r in itertools.product(BOOLS[frame], repeat=2):
                if l == r == "True":
                    continue
                e = f"{l} {op} {r}"
                wrap = e if op in CMP else (f"float({e})" if op == "/" else f"int({e})")
                if op in ("**", "<<") and r != "True":
                    continue  # (a bool exponent / count is 0 or 1: covered by the `True` operand)
                add("row_bool", frame, op, wrap, "fstr", "row")
        for op in UNARY:
            for b in BOOLS[frame][:2]:
                e = f"abs({b})" if op == "abs" else f"{op}{b}"
                add("row_bool", frame, op, f"int({e})", "fstr", "row")
    # the object frame: the fields are Python scalars (an int field, a float field)
    for op in BIN + CMP:
        for l, r, lc in [("row['a']", "row['b']", None), ("row['a']", "2", "int"), ("row['a']", "0", "int"),
                         ("row['b']", "row['a']", None), ("row['b']", "0.0", "float"), ("row['a']", "row['a']", None)]:
            cl = "float" if l == "row['b']" else "int"
            cr = "float" if r in ("row['b']", "0.0") else "int"
            if not _bin_ok(op, cl, cr):
                continue
            add("row_obj", "obj", op, f"{l} {op} {r}", "fstr", "row")
    for op in UNARY:
        for f in ("row['a']", "row['b']"):
            add("row_obj", "obj", op, f"abs({f})" if op == "abs" else f"{op}{f}", "fstr", "row")
    for cls in ("float", "int"):  # K1: the element is a Python scalar (pandas `Series.map` hands `.astype(object)`)
        for op in BIN + CMP:
            for lit in LIT[cls] + LIT["float" if cls == "int" else "int"]:
                lc = "float" if "." in lit else "int"
                if not _bin_ok(op, cls, lc):
                    continue
                exprs = [f"v {op} {lit}", f"{lit} {op} v"]
                if op in GROWS and lit in BIG_LIT:
                    exprs = exprs[1:]  # never the big literal as the exponent / shift count
                for expr in exprs:
                    add("map", cls, op, expr, "fstr", f"v: {cls}")
        for op in UNARY:
            add("map", cls, op, "abs(v)" if op == "abs" else f"{op}v", "fstr", f"v: {cls}")
    # the augmented cells use `y` as their result
    for c in cells:
        if c["path"] == "row_aug":
            c["body"] = f"    y = row['a']\n    {c['expr']}\n    return f\"{{y}}\"\n"
    for i, c in enumerate(cells):
        c["name"] = f"c{i}"
        # a possible NumPy operand: a row field read directly or through the local `y` (never a converted one)
        c["np"] = c["path"] in ("row", "row_aug", "row_numeric", "row_bool") and any(
            t in c["expr"].replace("float(row['a'])", "").replace("int(row['a'])", "") for t in ("row[", "y"))
    return cells[:limit] if limit else cells


def kernel_source(c: dict) -> str:
    ret = c["ret"]
    if ret == "T":
        ret = "bool" if c["op"] in CMP else ("float" if "f64" in c["frame"] or "mix" in c["frame"] else "int")
        if c["op"] == "/":
            ret = "float"
    return f"def {c['name']}({c['sig']}) -> {ret}:\n{c['body']}"


def write_kernels(cells: list[dict], d: Path):
    p = d / "e2comp_kernels.py"
    p.write_text("from __future__ import annotations\n\n\n" + "\n\n".join(kernel_source(c) for c in cells),
                 encoding="utf-8")
    spec = importlib.util.spec_from_file_location("e2comp_kernels", p)
    m = importlib.util.module_from_spec(spec)
    sys.modules["e2comp_kernels"] = m
    spec.loader.exec_module(m)
    return m


def _obs(thunk, quiet: bool = True):
    try:
        with warnings.catch_warnings():
            if quiet:
                warnings.simplefilter("ignore")
            r = thunk()
        return ("ok", type(r).__name__, r)
    except Exception as e:  # noqa: BLE001 -- the exception is the observable
        return ("raise", type(e).__name__, str(e))


def _same(a, b) -> bool:
    """The shared bit-exact judge (`engine_math_sweep.same_outcome`): a NaN's sign and payload count."""
    from engine_math_sweep import same_outcome

    return same_outcome(a, b)


def _frame(c, v):
    import numpy as np
    import pandas as pd

    if c["frame"] == "obj":
        if not isinstance(v, int):
            return None
        return pd.DataFrame({"a": np.array([v], dtype="int64"), "b": np.array([2.5]), "p": np.array([True])})
    ca, cb = FRAMES[c["frame"]]
    if ca == "int" and not isinstance(v, int):
        return None
    if ca == "float":
        v = float(v)
    b = 2 if cb == "int" else 2.0
    return pd.DataFrame({"a": np.array([v], dtype="int64" if ca == "int" else "float64"),
                         "b": np.array([b], dtype="int64" if cb == "int" else "float64")})


def _data_on_right(c) -> bool:
    """The data value is the exponent / shift count (the right operand reads the element or the field)."""
    e = c["expr"]
    op = c["op"].rstrip("=")
    if f" {op}= " in e:
        return False  # `y op= lit`: the field is the left operand
    if f" {op} " not in e:
        return False
    right = e.split(f" {op} ", 1)[1]
    return "row[" in right or right.strip() in ("v", "y") or "(v)" in right


def run_cell(m, c) -> list[dict]:
    """Every value of the cell under BOTH policies (the strict label, `default_ok`, `strict_ok`)."""
    import pandas as pd

    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineFallbackWarning, WasmEngineRefusal, WasmOutputOverflow

    fn = getattr(m, c["name"])
    strict = wasm(fallback="raise")
    rows = []
    ints = (c["path"] == "map" and c["frame"] == "int") or c["frame"] == "obj" or \
        FRAMES.get(c["frame"], ("",))[0] == "int"
    vals = DATA["int" if ints else "float"]

    def oracle(v):
        if c["path"] == "map":
            return _obs(lambda: pd.Series([v], dtype=object).map(fn).tolist()[0])
        return _obs(lambda: _frame(c, v).apply(fn, axis=1).tolist()[0])

    def engine(v, eng):
        if c["path"] == "map":
            dt = "int64" if c["frame"] == "int" else "float64"
            return pd.Series([v], dtype=dt).map(fn, engine=eng).tolist()[0]
        return _frame(c, v).apply(fn, axis=1, engine=eng).tolist()[0]

    if c["op"].rstrip("=") in GROWS and _data_on_right(c):
        vals = [v for v in vals if not (abs(v) > SMALL)]  # (nan / inf compare False: kept)
    for v in vals:
        want = oracle(v)
        row = {"value": repr(v)}
        # strict: the engine's own outcome
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                g = engine(v, strict)
            got = ("ok", type(g).__name__, g)
            row["strict"] = "value"
        except (WasmEngineRefusal, WasmOutputOverflow) as e:
            got = None
            row["reason"] = getattr(e, "reason", None)
            row["strict"] = "refused-compile" if "cannot be compiled" in str(e) else "refused-data"
            row["detail"] = str(e)[:240]
        except Exception as e:  # noqa: BLE001
            got = ("raise", type(e).__name__, str(e))
            row["strict"] = "raise"
            row["replay"] = "engine" if getattr(e, "wasm_err_code", None) is not None else None
        # default: CPython's value through any route (warned when routed)
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            d = _obs(lambda: engine(v, wasm), quiet=False)
        row["warned"] = sum(isinstance(x.message, WasmEngineFallbackWarning) for x in w)
        row["default_ok"] = _same(d, want)
        internal = got is not None and got[0] == "raise" and got[1] == "WasmInternalError"
        row["strict_ok"] = (got is None or _same(got, want)) and not internal
        if not row["default_ok"]:
            row["default_got"] = repr(d)[:240]
        if got is None:
            row["verdict"] = "REFUSED" if row["strict"] == "refused-compile" else "REFUSED_DATA"
            row["routed"] = row["default_ok"]
        elif _same(got, want):
            row["verdict"] = "EQUAL" if want[0] == "ok" else "EQUAL_RAISE"
            if want[0] == "raise" and row.get("replay") != "engine":
                row["verdict"] = "DIFF"  # a raise that did not come from the kernel's replay is not the route
                row["strict_ok"] = False
        else:
            row["verdict"] = "DIFF"
            row["got"] = repr(got)[:240]
        if row["verdict"] == "DIFF" or not row["default_ok"]:
            row["want"] = repr(want)[:240]
        rows.append(row)
    return rows


def main(argv):
    """`main([prog, OUT.json, --paths=a,b, --ops=/,%, --limit=N])`: run the cells (filtered), write the rows."""
    out = argv[1]
    opt = dict(a.split("=", 1) for a in argv[2:] if a.startswith("--") and "=" in a)
    cells = build_cells()
    if "--paths" in opt:
        keep = set(opt["--paths"].split(","))
        cells = [c for c in cells if c["path"] in keep]
    if "--ops" in opt:
        keep = set(opt["--ops"].split(","))
        cells = [c for c in cells if c["op"] in keep or c["op"].rstrip("=") in keep]
    if "--limit" in opt:
        cells = cells[::max(1, len(cells) // int(opt["--limit"]))]
    d = Path(tempfile.mkdtemp(prefix="e2comp"))
    sys.path.insert(0, str(d))
    m = write_kernels(cells, d)
    import gc

    from pythscribe.data import engine as E

    res = []
    for c in cells:
        for r in run_cell(m, c):
            res.append({k: c[k] for k in ("path", "frame", "op", "expr", "form")} | r)
        with E._UDFS_LOCK:  # each cell's compiled modules and instances are released (bounded memory)
            E._UDFS.clear()
        gc.collect()
    Path(out).write_text(json.dumps(res, indent=0), encoding="utf-8")
    from collections import Counter

    judged = [r for r in res if r["path"] != "row_numeric"]
    cnt = Counter(r["verdict"] for r in judged)
    twin = Counter(r["verdict"] for r in res if r["path"] == "row_numeric")
    print(f"cells {len(cells)} rows {len(judged)} {dict(sorted(cnt.items()))} numeric-twins {dict(sorted(twin.items()))}")
    print(f"default policy: CPython's outcome {sum(r['default_ok'] for r in judged)}, not {sum(not r['default_ok'] for r in judged)}; "
          f"strict: CPython's outcome or a keyed refusal {sum(r['strict_ok'] for r in judged)}, "
          f"differing from CPython {sum(not r['strict_ok'] for r in judged)}")
    return 0

