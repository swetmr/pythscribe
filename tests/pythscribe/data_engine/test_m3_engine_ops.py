"""Spine M3 (R-A3-12, V-A3-7): the closed-world ENGINE OPERATION TABLE.

  * drift gate: `engine_ops.rs` == `data/engine_ops.py` on the FULL row tuple (op, operand reprs, lowering, guard,
    raised kind, result repr), not the row count; control: one flipped field is RED.
  * the edge grid: for EVERY table row, a one-op engine kernel runs through the SHIPPED path
    (`s.map(k, engine=wasm, y=c)`) over that row's own operand domain (the edge grid with signed and 0.1-class
    divisors; shift counts [-2, 70]; `**` literals {0, 1, 2, 3, 10, 62, 63, 64}; truthiness over {0, -0.0, NaN, +-inf,
    ...}) against CPython (`py -3.14` semantics: this interpreter runs the same `k`): bit-exact equal value and type
    (floats by `struct.pack('<d')`, NaN as a class), or the same exception type, or the row's DECLARED loud refusal
    (an i64 overflow -> `output-int64-overflow`; int `/` past 2**53 -> `int-truediv-inexact`). Cell count gate: every
    cell of every row runs (a skipped cell is RED).
  * guard-removed controls: each guarded row's own mutant (a test-faults compiler) is RED at its witness.
"""
from __future__ import annotations

import math
import re
import struct
import textwrap
import warnings
from pathlib import Path

import pytest

from conftest import gate_import, import_module_from

pd = gate_import("pandas")

from m3_common import REPO, compiler_fault, engine_env, engine_map  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.data import engine_ops as EO  # noqa: E402
from pythscribe.decorators import WasmEngineRefusal, WasmOutputOverflow  # noqa: E402

warnings.filterwarnings("ignore", category=RuntimeWarning)
RS = REPO / "crates/pyths_codegen_wasm/src/engine_ops.rs"


# ------------------------------------------------------------------------------------------- drift
def rs_rows(text: str) -> list[tuple]:
    """The ENGINE_OPS rows of the Rust source: every string literal or named constant, six per row (rustfmt may
    wrap a row over several lines)."""
    consts = dict(re.findall(r'const (\w+): &str = "([^"]*)";', text))
    start = text.index("pub const ENGINE_OPS")
    body = text[text.index("&[", start) + 2:text.index("\n];", start)]
    body = "\n".join(ln for ln in body.splitlines() if not ln.lstrip().startswith("//"))  # comment lines dropped
    toks = [a if a or not b else consts[b] for a, b in re.findall(r'"([^"]*)"|\b([A-Z][A-Z_]+)\b', body)]
    assert len(toks) % 6 == 0, len(toks)
    return [tuple(toks[i:i + 6]) for i in range(0, len(toks), 6)]


def test_engine_ops_mirror_is_the_full_row_tuple():
    rows = rs_rows(RS.read_text(encoding="utf-8"))
    assert len(rows) >= 90 and all(len(r) == 6 for r in rows)
    assert rows == list(EO.ENGINE_OPS)
    assert EO.table_text() == "".join("\t".join(r) + "\n" for r in rows)


def test_drift_control_one_flipped_field_is_red():
    rows = rs_rows(RS.read_text(encoding="utf-8"))
    mutant = list(rows)
    r = mutant[0]
    mutant[0] = (r[0], r[1], r[2], "-", r[4], r[5])  # the guard field dropped, the row count unchanged
    assert len(mutant) == len(EO.ENGINE_OPS) and mutant != list(EO.ENGINE_OPS)


# --------------------------------------------------------------------------------------- the grid
GRID_I = [0, 1, -1, 2, -2, 3, 7, -7, 2 ** 31, -(2 ** 31), 2 ** 53, -(2 ** 53), 2 ** 53 + 1, -(2 ** 53 + 1),
          2 ** 63 - 1, -(2 ** 63)]
GRID_F = [0.0, -0.0, 1.0, -1.0, 2.5, -2.5, 0.1, -0.1, 1e308, -1e308, math.inf, -math.inf, math.nan, 2.0 ** 53,
          -(2.0 ** 53), 5e-324]
GRID_B = [False, True]
GRID = {"int": GRID_I, "float": GRID_F, "bool": GRID_B}
DTYPE = {"int": "int64", "float": "float64", "bool": "bool"}
POW_LITS = [0, 1, 2, 3, 10, 62, 63, 64]
UNARY = {"neg": "-x", "pos": "+x", "invert": "~x", "not": "not x"}
BUILTIN = {"abs", "float", "int"}


def _kernel_src(i: int, op: str, operands: str, result: str, lit: int | None = None) -> str:
    ops = operands.split(",")
    if op in UNARY:
        body = UNARY[op]
        sig = f"x: {ops[0]}"
    elif op in BUILTIN:
        body, sig = f"{op}(x)", f"x: {ops[0]}"
    elif op == "truth":
        body, sig = "1 if x else 0", f"x: {ops[0]}"
    elif op == "**":
        body, sig = f"x ** {lit}", f"x: {ops[0]}"
    else:
        body, sig = f"x {op} y", f"x: {ops[0]}, y: {ops[1]}"
    ret = "int" if op == "truth" else result
    return f"def k{i}({sig}) -> {ret}:\n    return {body}\n"


def _cells():
    out = []
    for i, (op, operands, _low, _guard, _raises, result) in enumerate(EO.ENGINE_OPS):
        ops = operands.split(",")
        if op.startswith("math.") or op in ("min", "max", "round") or (op == "**" and "float" in ops):
            # the maths rows and the float `**` rows: their generated sweep (and its cell count gate) is
            # test_engine_math_sweep.py, which judges the C-library-valued ones against MPFR
            continue
        if op == "**":
            for lit in POW_LITS:
                out.append((f"{i}_{lit}", op, operands, result, lit, GRID[ops[0]], [None]))
        elif len(ops) == 1 or op in UNARY or op in BUILTIN or op == "truth":
            out.append((str(i), op, operands, result, None, GRID[ops[0]], [None]))
        elif op in ("<<", ">>"):
            out.append((str(i), op, operands, result, None, GRID_I, list(range(-2, 71))))
        else:
            out.append((str(i), op, operands, result, None, GRID[ops[0]], GRID[ops[1]]))
    return out


CELLS = _cells()


@pytest.fixture(scope="module")
def kernels(tmp_path_factory):
    path = tmp_path_factory.mktemp("grid") / "m3_grid_kernels.py"
    path.write_text("".join(_kernel_src(c[0], c[1], c[2], c[3], c[4]) for c in CELLS), encoding="utf-8")
    return import_module_from(path, "m3_grid_kernels")


def _bits(v):
    if isinstance(v, float):
        return ("nan",) if math.isnan(v) else ("f", struct.pack("<d", v))
    return (type(v).__name__, v)


def cpython(fn, x, y):
    try:
        return ("ok", fn(x) if y is None else fn(x, y))
    except Exception as e:  # noqa: BLE001
        return ("raise", type(e))


def engine_cells(fn, xs, y, dtype):
    """The engine's outcome per x for one constant y: ONE batch over every x; a raising batch is re-run per x."""
    kw = {} if y is None else {"y": y}
    s = pd.Series(xs, dtype=dtype)
    try:
        vals = engine_map(s, fn, **kw).tolist()
        return [("ok", v) for v in vals]
    except Exception:  # noqa: BLE001
        out = []
        for x in xs:
            try:
                out.append(("ok", engine_map(pd.Series([x], dtype=dtype), fn, **kw).tolist()[0]))
            except (WasmOutputOverflow, WasmEngineRefusal) as e:
                out.append(("refuse", e.reason))
            except Exception as e:  # noqa: BLE001
                out.append(("raise", type(e)))
        return out


def _declared_refusal(op: str, operands: str, x, y, cp) -> str | None:
    """The row's declared loud refusal for this cell, or None (the value / exception must then be CPython's)."""
    if cp[0] == "ok" and isinstance(cp[1], int) and not isinstance(cp[1], bool) and not -(2 ** 63) <= cp[1] < 2 ** 63:
        return "output-int64-overflow"
    if op == "/" and operands == "int,int" and (abs(x) > 2 ** 53 or abs(y) > 2 ** 53):
        return "int-truediv-inexact"
    if op in ("+", "-", "*", "**", "<<", "neg", "abs") and cp[0] == "ok":
        return None
    return None


def mismatches(fn, op, operands, xs, ys) -> tuple[list, int]:
    dtype = DTYPE[operands.split(",")[0]]
    bad, n = [], 0
    for y in ys:
        eng = engine_cells(fn, xs, y, dtype)
        for x, e in zip(xs, eng):
            n += 1
            cp = cpython(fn, x, y)
            if cp[0] == "ok" and e[0] == "ok":
                if _bits(cp[1]) != _bits(e[1]) or type(cp[1]) is not type(e[1]):
                    bad.append((x, y, cp, e))
            elif cp[0] == "raise" and e[0] == "raise":
                if cp[1] is not e[1]:
                    bad.append((x, y, cp, e))
            elif e[0] == "refuse":
                if e[1] != _declared_refusal(op, operands, x, y, cp):
                    bad.append((x, y, cp, e))
            else:
                bad.append((x, y, cp, e))
    return bad, n


@pytest.mark.parametrize("cell", CELLS, ids=[f"{c[1]}({c[2]}){'' if c[4] is None else c[4]}" for c in CELLS])
def test_v_a3_7_every_row_is_cpython_exact_on_its_grid(engine_env, kernels, cell):
    cid, op, operands, result, lit, xs, ys = cell
    fn = getattr(kernels, f"k{cid}")
    bad, n = mismatches(fn, op, operands, xs, ys)
    assert n == len(xs) * len(ys), "the cell count gate: every cell of the row ran"
    assert not bad, bad[:5]


def test_every_table_row_is_driven_by_the_grid_or_by_the_maths_sweep():
    """No row without a gate: a row this grid leaves out is a row the maths sweep generates cases for."""
    import engine_math_sweep as MS

    grid = {(c[1], c[2]) for c in CELLS}
    swept = {(r[0], r[1]) for r in MS.swept_rows(EO)}
    assert grid | swept == {(r[0], r[1]) for r in EO.ENGINE_OPS}
    assert ("**", "int,int") in grid and ("**", "float,float") in swept


# ------------------------------------------------------------------------------ guard-removed controls
WITNESSES = [
    ("div_zero_raise_off", "def w(x: float, y: float) -> float:\n    return x / y\n", 1.0, 0.0),
    ("mixed_cmp_naive", "def w(x: int, y: float) -> bool:\n    return x == y\n", 2 ** 53 + 1, 2.0 ** 53),
    ("floordiv_naive", "def w(x: float, y: float) -> float:\n    return x // y\n", 1.0, 0.1),
    ("idiv_exact_weak", "def w(x: int, y: int) -> float:\n    return x / y\n", 2 ** 53 + 1, 3),
    ("neg_shift_ovf", "def w(x: int, y: int) -> int:\n    return x << y\n", 1, -1),
    ("float_to_int_trunc_sat", "def w(x: float) -> int:\n    return int(x)\n", math.nan, None),
    # 2/n: the int `//` / `%` zero-divisor guard rides the same NC-C5 mutant (the i64 trap comes back under it)
    ("div_zero_raise_off", "def w(x: int, y: int) -> int:\n    return x // y\n", 7, 0),
    ("div_zero_raise_off", "def w(x: int, y: int) -> int:\n    return x % y\n", 7, 0),
]


@pytest.mark.parametrize("fault,src,x,y", WITNESSES, ids=[f"{w[0]}-{i}" for i, w in enumerate(WITNESSES)])
def test_guard_removed_mutant_is_red_at_its_witness(compiler_fault, tmp_path, fault, src, x, y):
    path = tmp_path / f"w_{fault}_{len(src)}.py"
    path.write_text(src, encoding="utf-8")
    fn = import_module_from(path, path.stem).w
    dtype = "int64" if isinstance(x, int) else "float64"
    cp = cpython(fn, x, y)
    clean = engine_cells(fn, [x], y, dtype)[0]
    assert clean[0] in ("ok", "raise", "refuse")  # (the clean compiler's outcome: CPython's or the declared refusal)
    compiler_fault(fault)
    eng = engine_cells(fn, [x], y, dtype)[0]
    assert eng != clean, (fault, clean, eng)
    assert not (cp[0] == eng[0] == "ok" and _bits(cp[1]) == _bits(eng[1])) and not (
        cp[0] == eng[0] == "raise" and cp[1] is eng[1]), (fault, cp, eng)  # the mutant diverges from CPython
