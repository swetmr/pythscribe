"""The derivation of the engine's text-scope INCLUSION list (`crates/pyths_codegen_wasm/src/engine_inclusion.rs`).

A composition of a kernel that builds text -- an operation x the scalar class of each operand as it can arise in a
row: the Python object (`int` / `float` / `bool`) or the NumPy scalar pandas hands a row kernel under a numeric row
dtype (`np.int64` / `np.float64` / `np.bool_`, including every value derived from one, e.g. a comparison's result)
-- is admitted only if its key is established here, by two generated checks over the edge catalogue:

  (A) the SHIPPED engine on Python scalars vs CPython 3.14.7: for the Python key, every edge row through
      `Series.map(engine=wasm(fallback="raise"))` (the element and the batch constant are Python scalars) gives
      CPython's value (type, value, sign of zero) or CPython's exception (class and message). A refusal where CPython
      returns a value FAILS the key: the engine's value domain (the int64 lane, the exact-double quotient, a complex
      result) is not CPython's.
  (B) CPython on each NumPy variant vs CPython on the Python scalars: the same value, the same exception class, and a
      result whose class is the one the compiler predicts (a Python object after `int()` / `float()` / `round()` /
      `math.*` / `not` / a truth test / text; the operand's NumPy class may pass through every other operation).

Both checks judge a value bit for bit (`engine_math_sweep.bits`: a NaN's sign, payload and quiet bit, a zero's sign)
over an edge catalogue whose NaN axis holds quiet AND signalling NaNs of both signs (`NAN_AXIS`), except a cell whose
two operands are BOTH NaN, of an operation the committed host-divergence list documents (`engine_host_divergences.json`,
entry `two-nan-propagation`: float `+ - * /` and `math.fmod`, exactly the owner's set): which NaN comes back there is
the CPU's, the C compiler's or the C library's choice. Such a cell is judged by `engine_math_sweep.two_nan_verdict`.
Every cell is judged on EVERY host the derivation knows: this host by its measured CPython / NumPy, another host, for
an operation whose result CPython takes from the C library, by that host's RECORD of CPython's outcomes
(`host_outcomes.py`, `engine_host_outcomes_<host>.json`, measured on that host; a cell missing from it stops the
derivation). A key is established only if it holds on every host.

A key with a NumPy class is established iff (A) holds for its Python projection and (B) for it. The candidate space
is every row of the engine operation table (`pythscribe.data.engine_ops`, the drift-bound mirror of
`engine_ops.rs`) x the Python / NumPy class of each operand, plus `and` / `or` over every class pair and the two
number-to-text forms (`format`: `str`, a field, a spec; `repr`: `repr` / `!r` / `ascii`).

    main([prog, "derive", OUT.json])   # (A) over every candidate needs PYTHSCRIBE_PYTHS = a test-faults compiler and
                                       # PYTHSCRIBE_TEST_COMPILER_FAULT=engine_inclusion_open (the list not read);
                                       # `--ops=+,-` narrows it; `--control-exact-two-nan` plants the exact judge
    main([prog, "rust", OUT.json])     # the Rust table of the established keys
    main([prog, "rust", OUT.json, "--within", TABLE.rs])  # ... only those already in TABLE.rs (the list never grows)
    main([prog, "gate", OUT.json])     # the shipped compiler's gate (`test_e2_inclusion_list.py`)
"""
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

NP = {"int": "np.int64", "float": "np.float64", "bool": "np.bool_"}
PY_OF = {v: k for k, v in NP.items()} | {k: k for k in NP}
# the catalogue (`cloud_rules.md`) plus the int -> double rounding neighbours: above 2**53 an int converts to the
# nearest double (ties to even), so `2**53 + 3` and `9007199254740996.0` compare differently exactly vs converted
INTS = [0, 1, -1, 2, 3, -3, 2 ** 53, 2 ** 53 + 1, 2 ** 53 + 2, 2 ** 53 + 3, -(2 ** 53 + 1), 2 ** 62, 2 ** 62 + 1,
        2 ** 63 - 1, -2 ** 63]
FLOATS = [0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 2.5, -1.5, 1e300, -1e300, 5e-324, 1e16, 9007199254740992.0,
          9007199254740994.0, 9007199254740996.0, -9007199254740992.0, 2.0 ** 62, 2.0 ** 63, -2.0 ** 63,
          math.inf, -math.inf]


def _f(q: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", q))[0]


# THE NaN axis (shared: the helper sweep reads it too). A propagated NaN is judged by its bits: sign, payload AND the
# quiet bit. Quiet NaNs: the canonical one of each sign and two payloads. Signalling NaNs (quiet bit
# clear): both signs, the lowest payload, a high payload and a mixed one, so a lowering or a C library
# that quietens (or keeps) one is seen in either operand position (the edge product covers both).
PAYLOAD_NANS = [_f(q) for q in (0x7FF8000000000001, 0xFFF80000DEADBEEF)]
SIGNALLING_NANS = [_f(q) for q in (0x7FF0000000000001, 0xFFF0000000000001, 0x7FF4000000000000, 0xFFF00000DEADBEEF)]
NAN_AXIS = [math.nan, -math.nan] + PAYLOAD_NANS + SIGNALLING_NANS
FLOATS += NAN_AXIS
BOOLS = [True, False]
EDGE = {"int": INTS, "float": FLOATS, "bool": BOOLS}
# an exponent / shift count is never an edge value beyond 64 (CPython would build an int of up to 2**63 digits)
SMALL_INTS = [0, 1, -1, 2, 3, -3, 62, 63, 64]
GROWS = ("**", "<<", "math.pow")
BINOPS = {"+", "-", "*", "/", "//", "%", "**", "<<", ">>", "&", "|", "^", "<", "<=", "==", "!=", ">", ">="}
UNARY = {"neg": "-", "pos": "+", "invert": "~", "not": "not "}
# operations whose result is a Python object whatever the operand (`may_be_numpy` in `engine_check.rs`)
PYTHON_RESULT = {"int", "float", "round", "not", "truth", "format", "repr"}
SKIP = {"len"}  # a str kernel's `len` (an int of a str), not a numeric composition

# the shared judge (`engine_math_sweep`) imports the suite's helpers (`m3_common` -> `tests/pythscribe/_jit_cache`)
for _p in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[1]):
    if str(_p) not in sys.path:
        sys.path.append(str(_p))



def candidates() -> list[tuple[str, str, str]]:
    """(op, key, result class) for every table row x the Python / NumPy class of each operand."""
    from pythscribe.data.engine_ops import ENGINE_OPS

    rows = {(r[0], r[1]): r[5] for r in ENGINE_OPS if r[0] not in SKIP}
    for op in ("and", "or"):
        for a, b in itertools.product(NP, repeat=2):
            rows.setdefault((op, f"{a},{b}"), a if a == b else "?")
    for c in NP:
        rows[("format", c)] = "str"
        rows[("repr", c)] = "str"
    out = []
    for (op, key), res in sorted(rows.items()):
        classes = key.split(",")
        for variant in itertools.product(*[(c, NP[c]) for c in classes]):
            out.append((op, ",".join(variant), res))
    return out


# ------------------------------------------------------------------------------------------------ evaluation
def _apply(op: str, args: list):
    a = args[0]
    b = args[1] if len(args) > 1 else None
    if op in BINOPS:
        return {"+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b, "/": lambda: a / b,
                "//": lambda: a // b, "%": lambda: a % b, "**": lambda: a ** b, "<<": lambda: a << b,
                ">>": lambda: a >> b, "&": lambda: a & b, "|": lambda: a | b, "^": lambda: a ^ b,
                "<": lambda: a < b, "<=": lambda: a <= b, "==": lambda: a == b, "!=": lambda: a != b,
                ">": lambda: a > b, ">=": lambda: a >= b}[op]()
    if op == "and":
        return a and b
    if op == "or":
        return a or b
    if op == "neg":
        return -a
    if op == "pos":
        return +a
    if op == "invert":
        return ~a
    if op == "not":
        return not a
    if op == "truth":
        return bool(a)
    if op in ("abs", "int", "float", "round", "min", "max"):
        return {"abs": abs, "int": int, "float": float, "round": round, "min": min, "max": max}[op](*args)
    if op.startswith("math."):
        return getattr(math, op[5:])(*args)
    raise ValueError(op)


SPECS = ["", "d", "x", "b", "o", "n", "c", ".2f", "e", "g", "%", ",", "_", "+", ">8", "08.3f", ".3", "E", "G",
         "#x", ".0f", " "]


def _text(op: str, v):
    """The number-to-text form's observables: every conversion / spec (an exception is its class)."""
    out = []
    fs = [str, format] if op == "format" else [repr, ascii]
    for f in fs:
        out.append(_obs(lambda: f(v)))
    if op == "format":
        for s in SPECS:
            out.append(_obs(lambda: format(v, s)))
    return out


def _obs(thunk):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            r = thunk()
    except Exception as e:  # noqa: BLE001 -- the exception class is the observable
        return ("raise", type(e).__name__)
    return ("ok", r)


def _same_value(x, y) -> bool:
    """e2build4 M-N: THE shared bit-exact judge (`engine_math_sweep.bits`): the class and the exact value (a float's
    IEEE bits: a NaN's sign and payload, a zero's sign). Round 3's rule (any two NaNs equal) is the paired control's
    planted judge (`test_e2_inclusion_list.py`)."""
    from engine_math_sweep import bits

    if _LEGACY_NAN_JUDGE[0] and isinstance(x, float) and isinstance(y, float) and x != x and y != y:
        return True  # the planted control: round 3's judge (a NaN equals every NaN)
    return bits(x) == bits(y)


# the paired control of the judge (`test_e2_inclusion_list.py`): True plants round 3's rule
_LEGACY_NAN_JUDGE = [False]
# the paired control of the two-NaN rule: True plants the exact judge (a two-NaN cell must equal ONE host's NaN)
_EXACT_TWO_NAN = [False]
# the paired controls of the rule's two edges: a function (operands, engine outcome) -> the planted engine outcome
_PLANT_ENGINE: list = [None]
# the paired control of the host model: True plants the earlier one (another host's oracle = this host's
# result on every cell the divergence list does not document)
_NO_HOST_MODEL = [False]


def hosts() -> list[str]:
    """The hosts the derivation judges: every host of the committed divergence list (this one measured, each other
    one by its record of CPython's outcomes, host_outcomes.py)."""
    from engine_math_sweep import _divergence_list, this_host

    return sorted(set(_divergence_list()["hosts"]) | {this_host()})


def judge_cell(op: str, vals, sides: list, host: str, exact=None, np_vals=None) -> tuple[bool, str]:
    """One cell on `host`: (ok, kind) with kind "exact" | "documented" | the failure. `sides` is
    `[(role, outcome), (role, outcome)]`, the reference first, outcomes `("ok", value)` / `("raise", ...)` /
    `("refused", ...)`; a role is "engine", "cpython" or "numpy" (`np_vals`: the NumPy operands of a "numpy" side;
    `vals` are the Python ones). An oracle side's outcome on this host is the one measured; on another host it is that
    host's (`engine_math_sweep.host_oracle_outcomes`: its RECORDED outcome for an operation CPython takes from the C
    library, raised or returned; for a documented two-NaN cell, each operand NaN its row of
    `engine_host_divergences.json` allows). A cell whose two operands are both NaN, of an operation the divergence list
    documents (float `+ - * /`, `math.fmod`: the owner's set), is judged by `engine_math_sweep.two_nan_verdict`; every
    other cell exactly (`exact`, default `_same`) against EVERY outcome the host can give."""
    from engine_math_sweep import allowed_choices, host_oracle_outcomes, nan_of, this_host, two_nan_cell, \
        two_nan_verdict

    exact = exact or _same
    (ra, a), (rb, b) = sides
    documented = two_nan_cell(op, vals) and a[0] == "ok"

    # (B) with ONE implementation on both sides (a `math.*` call: CPython converts the NumPy scalar to the same C
    # double): whatever that host's library returns, it returns it on both sides, so the cell is this host's pair
    same_impl = ra == rb != "engine"

    def outcomes(role, o):
        if role == "engine" or host == this_host() or same_impl:
            return [o]
        if documented and o[0] == "ok":
            return [("ok", nan_of(c, vals)) for c in allowed_choices(op, role, host)]
        if _NO_HOST_MODEL[0]:  # the paired control: no host model (this host's result on every host)
            return [o]
        return host_oracle_outcomes(op, role, np_vals if role == "numpy" and np_vals is not None else vals, o, host)

    for x in outcomes(ra, a):
        for y in outcomes(rb, b):
            if not documented or _EXACT_TWO_NAN[0]:
                if not exact(x, y):
                    return False, "differs (two NaN operands, exact judge)" if documented else "differs"
                continue
            if x[0] == "ok" and y[0] == "ok" and _class_of(x[1])[0] != _class_of(y[1])[0]:
                return False, "result class"
            v = two_nan_verdict(op, vals, [(ra, x[0], x[1] if x[0] == "ok" else None),
                                           (rb, y[0], y[1] if y[0] == "ok" else None)], host)
            if v != "documented":
                return False, v
    return True, "documented" if documented and not _EXACT_TWO_NAN[0] else "exact"


def _nan_count(vals) -> int:
    return sum(isinstance(v, float) and v != v for v in vals)


def _has_signalling(vals) -> bool:
    from engine_math_sweep import _float_bits, is_signalling

    return any(isinstance(v, float) and v != v and is_signalling(_float_bits(v)) for v in vals)


def _class_of(r):
    import numpy as np

    for py, npt in ((bool, np.bool_), (int, np.integer), (float, np.floating)):
        if type(r) is py:
            return {bool: "bool", int: "int", float: "float"}[py], False
        if isinstance(r, npt):
            return {bool: "bool", int: "int", float: "float"}[py], True
    return type(r).__name__, None


def edge_tuples(op: str, classes: list[str]):
    vals = []
    for i, c in enumerate(classes):
        v = EDGE[c]
        if i == 1 and op in GROWS and c == "int":
            v = SMALL_INTS
        vals.append(v)
    return list(itertools.product(*vals))


def check_b(op: str, key: str, res: str, host: str | None = None) -> tuple[bool, object]:
    """(B): CPython on the NumPy variant vs CPython on the Python scalars, over the edge catalogue, judged on `host`
    (this one by default; `judge_cell`). Returns (True, rows) or (False, witness); `B_STATS[(op, key, host)]` records
    the documented two-NaN cells and the one-NaN cells (judged exactly)."""
    import numpy as np

    from engine_math_sweep import oracle_side, this_host
    from host_outcomes import RECORDED

    host = host or this_host()
    classes = key.split(",")
    py_classes = [PY_OF[c] for c in classes]
    if not any(c.startswith("np.") for c in classes):
        return True, None
    mk = {"np.int64": np.int64, "np.float64": np.float64, "np.bool_": np.bool_}
    n, documented, single, nan_exact, sig = 0, 0, 0, 0, 0
    for vals in edge_tuples(op, py_classes):
        nvals = [mk[c](v) if c in mk else v for c, v in zip(classes, vals)]
        if op in ("format", "repr"):
            if _text(op, vals[0]) != _text(op, nvals[0]):
                return False, (vals, "text differs")
            n += 1
            continue
        p, q = _obs(lambda: _apply(op, list(vals))), _obs(lambda: _apply(op, nvals))
        n += 1
        # this host's pair decides the cell, unless another host is judged on an operation CPython and NumPy take
        # from the C library: then both sides are that host's records, raised or returned
        mine = host == this_host() or op not in RECORDED or oracle_side(nvals, op) == "cpython"
        if mine and p[0] != q[0]:
            return False, (vals, p, repr(q))
        if mine and p[0] == "raise":
            if p[1] != q[1]:
                return False, (vals, p, q)
            continue
        ok, kind = judge_cell(op, list(vals), [("cpython", p), (oracle_side(nvals, op), q)], host,
                              exact=lambda x, y: _same_value(x[1], y[1]), np_vals=nvals)
        if not ok:
            return False, (vals, p, repr(q), kind)
        if p[0] == "raise" or q[0] == "raise":
            continue  # another host's recorded pair, equal: no value class to check here
        documented += kind == "documented"
        single += _nan_count(vals) == 1 and len(vals) == 2
        nan_exact += kind == "exact" and _nan_count(vals) > 0
        sig += kind == "exact" and _has_signalling(vals)
        pc, pnp = _class_of(p[1])
        qc, qnp = _class_of(q[1])
        if qc != pc or qnp is None:
            return False, (vals, "result class", pc, qc)
        if qnp and op in PYTHON_RESULT:
            return False, (vals, "a NumPy result where the compiler predicts a Python object", repr(q[1]))
    B_STATS[(op, key, host)] = {"documented": documented, "single_nan_exact": single, "nan_exact": nan_exact,
                                "signalling_exact": sig}
    return True, n


B_STATS: dict = {}


# ---------------------------------------------------------------------------------------- (A): the engine
_DT = {"int": "int64", "float": "float64", "bool": "bool"}


def _expr(op: str, n: int) -> str:
    a, b = "v", "y"
    if op in BINOPS:
        return f"{a} {op} {b}"
    if op in ("and", "or"):
        return f"{a} {op} {b}"
    if op in UNARY:
        return f"{UNARY[op]}{a}"
    if op == "truth":
        return f"1 if {a} else 0"
    if op in ("format",):
        return f"f\"{{{a}}}\""
    if op == "repr":
        return f"repr({a})"
    args = ", ".join([a, b][:n])
    return f"{op}({args})"


def _ret(op: str, res: str) -> str:
    r = {"truth": "int", "format": "str", "repr": "str"}.get(op, res)
    return "float" if r == "?" else r  # (`and` / `or` of two classes: a union no annotation spells; refused)


def kernel_source(i: int, op: str, key: str, res: str) -> str:
    """A text-scope kernel (the body builds text: `str(v)`) whose result is the raw value of the composition."""
    classes = key.split(",")
    params = ", ".join(f"{p}: {c}" for p, c in zip(["v", "y"], classes))
    return (f"def a{i}({params}) -> {_ret(op, res)}:\n"
            f"    t = str(v)\n"
            f"    return {_expr(op, len(classes))}\n")


def _module(srcs: list[str], d: Path):
    p = d / "e2incl_kernels.py"
    p.write_text("from __future__ import annotations\nimport math\n\n\n" + "\n\n".join(srcs), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("e2incl_kernels", p)
    m = importlib.util.module_from_spec(spec)
    sys.modules["e2incl_kernels"] = m
    spec.loader.exec_module(m)
    return m


def _same(a, b) -> bool:
    if a[0] != b[0]:
        return False
    if a[0] == "raise":
        return a[1:] == b[1:]
    x, y = a[1], b[1]
    if type(x) is not type(y):
        return False
    return _same_value(x, y) if isinstance(x, (int, float)) else x == y


def check_a(m, i: int, op: str, key: str, host_list: list[str] | None = None) -> tuple[str, object, int, dict]:
    """(A) for a Python key: ('ok' | 'fail' | 'refused', witness, rows, stats). One run of every edge row, judged on
    every host of `host_list` (`judge_cell`; default: `hosts()`): the verdict is 'ok' only if it holds on every host.
    `stats`: {"by_host": {host: verdict}, "documented": two-NaN cells documented, "single_nan_exact": one-NaN cells
    (judged exactly)}."""
    import pandas as pd

    from engine_math_sweep import this_host
    from host_outcomes import RECORDED
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal, WasmOutputOverflow

    host_list = host_list or hosts()
    fn = getattr(m, f"a{i}")
    strict = wasm(fallback="raise")
    classes = key.split(",")
    n, documented, single, nan_exact, sig = 0, 0, 0, 0, 0
    by_host: dict = {h: ("ok", None) for h in host_list}
    for vals in edge_tuples(op, classes):
        kw = {"y": vals[1]} if len(vals) > 1 else {}
        s = pd.Series([vals[0]], dtype=_DT[classes[0]])

        def run(eng=None):
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    r = s.map(fn, **kw) if eng is None else s.map(fn, engine=eng, **kw)
                return ("ok", r.tolist()[0])
            except (WasmEngineRefusal, WasmOutputOverflow) as e:
                return ("refused", getattr(e, "reason", None), str(e)[:200])
            except Exception as e:  # noqa: BLE001
                return ("raise", type(e).__name__, str(e))

        want, got = run(), run(strict)
        if _PLANT_ENGINE[0] is not None:  # the paired controls' planted engine result (`test_e2_two_nan_rule.py`)
            got = _PLANT_ENGINE[0](list(vals), got)
        n += 1
        if got[0] == "refused" and "cannot be compiled" in got[2]:
            return "refused", got[2], n, {"by_host": {h: "refused" for h in host_list}}
        for h in host_list:
            if by_host[h][0] != "ok":
                continue
            both_raise = want[0] == "raise" and got[0] == "raise"
            # another host's outcome of an operation CPython takes from the C library is its record (`judge_cell`)
            if both_raise and (h == this_host() or op not in RECORDED):
                if want[1:] != got[1:]:
                    by_host[h] = ("fail", (vals, want, got))
                continue
            ok, kind = judge_cell(op, list(vals), [("cpython", want), ("engine", got)], h)
            if not ok:
                by_host[h] = ("fail", (vals, want, got, kind))
            elif h == host_list[0] and not both_raise:
                documented += kind == "documented"
                single += _nan_count(vals) == 1 and len(vals) == 2
                nan_exact += kind == "exact" and _nan_count(vals) > 0
                sig += kind == "exact" and _has_signalling(vals)
        if all(v[0] != "ok" for v in by_host.values()):
            break
    stats = {"by_host": {h: v[0] for h, v in by_host.items()},
             "witness_by_host": {h: repr(v[1])[:300] if v[0] != "ok" else None for h, v in by_host.items()},
             "documented": documented,
             "single_nan_exact": single, "nan_exact": nan_exact, "signalling_exact": sig}
    bad = next((v for v in by_host.values() if v[0] != "ok"), None)
    if bad:
        return "fail", bad[1], n, stats
    return "ok", None, n, stats


def derive(out: str, ops: set[str] | None = None) -> int:
    import gc

    from pythscribe.data import engine as E

    cands = [c for c in candidates() if ops is None or c[0] in ops]
    py = sorted({(op, ",".join(PY_OF[c] for c in key.split(",")), res) for op, key, res in cands})
    d = Path(tempfile.mkdtemp(prefix="e2incl"))
    sys.path.insert(0, str(d))
    m = _module([kernel_source(i, op, key, res) for i, (op, key, res) in enumerate(py)], d)
    hl = hosts()
    a_res = {}
    for i, (op, key, res) in enumerate(py):
        verdict, wit, n, st = check_a(m, i, op, key, hl)
        a_res[(op, key)] = {"verdict": verdict, "rows": n, "witness": repr(wit)[:300] if wit else None, **st}
        with E._UDFS_LOCK:
            E._UDFS.clear()
        gc.collect()
    rows = []
    for op, key, res in cands:
        pk = ",".join(PY_OF[c] for c in key.split(","))
        b_by = {h: check_b(op, key, res, h) for h in hl}
        b_ok, b_wit = b_by[hl[0]] if all(v[0] for v in b_by.values()) else next(v for v in b_by.values() if not v[0])
        a = a_res[(op, pk)]
        by_host = {h: a["by_host"].get(h) == "ok" and b_by[h][0] for h in hl}
        bst = B_STATS.get((op, key, hl[0]), {})
        rows.append({"op": op, "key": key, "result": res, "a": a["verdict"], "a_rows": a["rows"],
                     "a_witness": a["witness"], "b": b_ok, "b_witness": None if b_ok else repr(b_wit)[:300],
                     "b_rows": b_wit if b_ok else None, "established_by_host": by_host,
                     "a_two_nan_documented": a.get("documented", 0), "a_single_nan_exact": a.get("single_nan_exact", 0),
                     "b_two_nan_documented": bst.get("documented", 0),
                     "b_single_nan_exact": bst.get("single_nan_exact", 0),
                     "a_nan_exact": a.get("nan_exact", 0), "a_signalling_exact": a.get("signalling_exact", 0),
                     "b_nan_exact": bst.get("nan_exact", 0), "b_signalling_exact": bst.get("signalling_exact", 0),
                     "b_by_host": {h: bool(b_by[h][0]) for h in hl},
                     "b_witness_by_host": {h: None if b_by[h][0] else repr(b_by[h][1])[:300] for h in hl},
                     "a_witness_by_host": a.get("witness_by_host"),
                     "established": all(by_host.values())})
    Path(out).write_text(json.dumps(rows, indent=0), encoding="utf-8")
    est = [r for r in rows if r["established"]]
    per_host = {h: sum(r["established_by_host"][h] for r in rows) for h in hl}
    same = all(len({r["established_by_host"][h] for h in hl}) == 1 for r in rows)
    is_py = [r for r in est if "np." not in r["key"]]  # (A) is counted once, on the Python key
    print(f"candidates {len(rows)} (python keys {len(py)}): (A) ok {sum(v['verdict'] == 'ok' for v in a_res.values())}"
          f" fail {sum(v['verdict'] == 'fail' for v in a_res.values())}"
          f" refused {sum(v['verdict'] == 'refused' for v in a_res.values())}; (B) fail {sum(not r['b'] for r in rows)};"
          f" established {len(est)} (on every host); by host {per_host}; hosts agree: {'yes' if same else 'no'};"
          f" two-NaN cells documented (A) {sum(r['a_two_nan_documented'] for r in is_py)}"
          f" (B) {sum(r['b_two_nan_documented'] for r in est)};"
          f" one-NaN cells exact (A) {sum(r['a_single_nan_exact'] for r in is_py)}"
          f" (B) {sum(r['b_single_nan_exact'] for r in est)};"
          f" NaN cells judged exactly (A) {sum(r['a_nan_exact'] for r in is_py)}"
          f" (B) {sum(r['b_nan_exact'] for r in est)}, with a signalling NaN (A)"
          f" {sum(r['a_signalling_exact'] for r in is_py)} (B) {sum(r['b_signalling_exact'] for r in est)}"
          f"{' [CONTROL: two-NaN cells judged exactly]' if _EXACT_TWO_NAN[0] else ''}"
          f"{' [CONTROL: no host model]' if _NO_HOST_MODEL[0] else ''}"
          f"{' [CONTROL: quiet NaN axis]' if not any(v in FLOATS for v in SIGNALLING_NANS) else ''}")
    return 0


# ---------------------------------------------------------------------------- the gate: the SHIPPED compiler
def _k2_operand(cls: str, field: str, np: bool) -> str:
    """A K2 operand of the class: the field itself (a possible NumPy scalar), or its Python twin."""
    if cls == "bool":
        return f"({field} > 0.5)" if np else f"(not {field})"
    if np:
        return field
    return f"{cls}({field})"


def _k2_probe(i: int, op: str, classes: list[str], nps: tuple) -> str:
    ops = [_k2_operand(c, f, n) for c, f, n in zip(classes, ["row['a']", "row['b']"], nps)]
    a, b = (ops + [None])[:2]
    if op in BINOPS or op in ("and", "or"):
        e = f"{a} {op} {b}"
    elif op in UNARY:
        e = f"{UNARY[op]}{a}"
    elif op == "truth":
        e = f"1 if {a} else 0"
    elif op in ("format", "repr"):
        e = a if op == "format" else f"repr({a})"
    else:
        e = f"{op}({', '.join(ops)})"
    # the typed str checker formats a decided type: an arithmetic result goes through its own class's conversion
    res = _K2_RES.get((op, ",".join(classes)))
    if res in ("int", "float") and op not in ("int", "float", "format", "repr", "truth"):
        e = f"{res}({e})"
    body = f"    return f\"{{{e}}}\"\n" if op != "repr" else f"    return {e}\n"
    return f"def q{i}(row) -> str:\n{body}"


_K2_RES: dict = {}


def _compile_verdict(thunk) -> str:
    """'admitted' (the compile passed: any later outcome), 'listed-out' (refused by the inclusion list) or
    'refused' (refused for another reason)."""
    from pythscribe.decorators import WasmEngineRefusal

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            thunk()
    except WasmEngineRefusal as e:
        if "cannot be compiled" in str(e):
            return "listed-out" if "inclusion list" in str(e) else "refused"
    except Exception:  # noqa: BLE001 -- the kernel ran (a raise is an outcome, not an admission verdict)
        pass
    return "admitted"


def gate(out: str) -> int:
    """Every entry the SHIPPED compiler admits is established, re-derived here: (1) the K1 probe of each Python key is
    admitted iff the key passes (A), and (A) is re-run on it through the shipped compiler; (2) (B) is re-derived for
    every NumPy variant; (3) every K2 probe (operands that may be NumPy scalars) the compiler admits has all its keys
    established. (A) and (B) are judged on every host of the divergence list (`judge_cell`: a two-NaN cell by the
    documented rule, every other cell exactly): a key is established only if it holds on each. Writes the violations;
    returns 1 on any."""
    import gc

    import numpy as np
    import pandas as pd

    from pythscribe import wasm
    from pythscribe.data import engine as E

    cands = candidates()
    _K2_RES.update({(op, key): res for op, key, res in cands})
    py = sorted({(op, ",".join(PY_OF[c] for c in key.split(",")), res) for op, key, res in cands})
    d = Path(tempfile.mkdtemp(prefix="e2inclg"))
    sys.path.insert(0, str(d))
    k2 = []
    for op, key, res in py:
        classes = key.split(",")
        for nps in itertools.product((True, False), repeat=len(classes)):
            if any(nps):
                k2.append((op, classes, nps))
    m = _module([kernel_source(i, op, key, res) for i, (op, key, res) in enumerate(py)]
                + [_k2_probe(i, op, c, n) for i, (op, c, n) in enumerate(k2)], d)
    strict = wasm(fallback="raise")
    viol, est, admitted_py, documented, single = [], set(), {}, 0, 0
    hl = hosts()
    for i, (op, key, res) in enumerate(py):
        classes = key.split(",")
        vals = edge_tuples(op, classes)[0]
        kw = {"y": vals[1]} if len(vals) > 1 else {}
        s = pd.Series([vals[0]], dtype=_DT[classes[0]])
        v = _compile_verdict(lambda: s.map(getattr(m, f"a{i}"), engine=strict, **kw))
        admitted_py[(op, key)] = v
        if v == "admitted":
            verdict, wit, n, st = check_a(m, i, op, key, hl)
            if verdict == "ok":
                est.add((op, key))
                documented += st["documented"]
                single += st["single_nan_exact"]
            else:
                viol.append({"kind": "admitted, (A) fails", "op": op, "key": key, "witness": repr(wit)[:300],
                             "by_host": st.get("by_host")})
        with E._UDFS_LOCK:
            E._UDFS.clear()
        gc.collect()
    b_ok = {}
    for op, key, res in cands:
        if "np." in key:
            pk = ",".join(PY_OF[c] for c in key.split(","))
            b_ok[(op, key)] = all(check_b(op, key, res, h)[0] for h in hl)
            if b_ok[(op, key)] and pk in {k for o, k in est if o == op}:
                est.add((op, key))
    for i, (op, classes, nps) in enumerate(k2):
        # one column per operand (an int column for an int operand, a float column otherwise: a bool operand is a
        # comparison of it); a mixed frame's later D-1 refusal is a DATA outcome, after the compile under test
        cols = {f: (np.array([1], dtype="int64") if c == "int" else np.array([1.0]))
                for c, f in zip(classes, ["a", "b"])}
        if len({str(x.dtype) for x in cols.values()}) > 1:
            # an int and a float field: the common row dtype would be float64, which D-1 refuses BEFORE the compile;
            # a bool column makes it `object`, so the compile under test runs (the fields stay possible NumPy scalars
            # to the compiler, which does not know the frame)
            cols["p"] = np.array([True])
        v = _compile_verdict(lambda: pd.DataFrame(cols).apply(getattr(m, f"q{i}"), axis=1, engine=strict))
        keys = [",".join(x) for x in itertools.product(*[(c, NP[c]) if n else (c,) for c, n in zip(classes, nps)])]
        missing = [k for k in keys if (op, k) not in est]
        if v == "admitted" and missing:
            viol.append({"kind": "K2 probe admitted with an unestablished key", "op": op, "keys": missing,
                         "probe": _k2_probe(i, op, classes, nps)})
        with E._UDFS_LOCK:
            E._UDFS.clear()
        gc.collect()
    summary = {"python_keys": len(py), "admitted_python_keys": sum(v == "admitted" for v in admitted_py.values()),
               "k2_probes": len(k2), "established": len(est), "b_variants": len(b_ok),
               "b_fail": sum(not x for x in b_ok.values()), "hosts": hl, "two_nan_documented_a": documented,
               "single_nan_exact_a": single, "established_keys": sorted(f"{o} {k}" for o, k in est),
               "violations": viol}
    Path(out).write_text(json.dumps(summary, indent=0), encoding="utf-8")
    print(f"E2-INCLUSION: python keys {len(py)} (admitted {summary['admitted_python_keys']}, each (A) re-run), "
          f"NumPy variants {len(b_ok)} ((B) re-derived, {summary['b_fail']} not established), K2 probes {len(k2)}, "
          f"established {len(est)}; hosts {hl}; two-NaN cells documented (A) {documented}, one-NaN cells exact (A) "
          f"{single}; violations {len(viol)}")
    return 1 if viol else 0


def established(path: str) -> list[tuple[str, str]]:
    return [(r["op"], r["key"]) for r in json.loads(Path(path).read_text()) if r["established"]]


def table_keys(rs: str) -> list[tuple[str, str]]:
    """The entries of a committed Rust table (`engine_inclusion.rs`), in its order."""
    import re

    return re.findall(r'^\s*\("([^"]+)", "([^"]+)"\),\s*$', Path(rs).read_text(encoding="utf-8"), re.M)


def rust(path: str, within: str | None = None) -> str:
    """The Rust table of the established keys; with `within` (a committed table), only those already in it, in the
    derivation's order: an established key the table does not hold stays out (the list does not grow)."""
    keys = established(path)
    if within is not None:
        held = set(table_keys(within))
        if not held:
            raise ValueError(f"{within} holds no entry")
        keys = [k for k in keys if k in held]
    body = "\n".join(f'    ("{op}", "{key}"),' for op, key in keys)
    return (
        "//! The text scope's INCLUSION list (`engine_check.rs::included`): the compositions a kernel that builds text\n"
        "//! may contain -- (operation, the scalar class of each operand: `int` / `float` / `bool` for the Python object,\n"
        "//! `np.int64` / `np.float64` / `np.bool_` for the NumPy scalar pandas hands a row kernel and every value derived\n"
        "//! from one). Every entry is established by a generated check over the edge catalogue (the shipped engine vs\n"
        "//! CPython on the Python scalars; CPython on the NumPy scalars vs the Python scalars), and nothing else is\n"
        "//! admitted. GENERATED by `tests/pythscribe/data_engine/e2_inclusion.py` (`rust`); a new entry needs that check\n"
        "//! (the gate `test_e2_inclusion_list.py` fails on an entry it does not establish).\n\n"
        f"/// {len(keys)} entries.\n"
        "pub const INCLUSION: &[(&str, &str)] = &[\n" + body + "\n];\n")


def main(argv):
    """`main([prog, "derive" | "rust" | "gate", OUT.json])` (see the module docstring)."""
    if argv[1] == "derive":
        ops = next((set(a[6:].split(",")) for a in argv[3:] if a.startswith("--ops=")), None)
        _EXACT_TWO_NAN[0] = "--control-exact-two-nan" in argv[3:]  # the paired control: the exact judge
        _NO_HOST_MODEL[0] = "--control-no-host-model" in argv[3:]  # the paired control: no host model
        if "--control-quiet-axis" in argv[3:]:  # the paired control: a quiet-only NaN axis
            FLOATS[:] = [v for v in FLOATS if not any(v is s for s in SIGNALLING_NANS)]
        return derive(argv[2], ops)
    if argv[1] == "gate":
        return gate(argv[2])
    if argv[1] == "rust":
        within = argv[argv.index("--within") + 1] if "--within" in argv[3:] else None
        sys.stdout.write(rust(argv[2], within))
        return 0
    raise SystemExit(__doc__)

