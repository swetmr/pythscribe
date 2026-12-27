"""#493a A-M3b x #534 CORE-MATH C1-C3 integration SPOTs (the main merge bdc5b520).

The load-bearing obligation: every A3 math cell -- the builtin `pow` (D10, the `**` cell), float `**`,
`int ** float` (D5p), `math.pow` and the guarded D5b `math.*` -- takes its value from the ONE lowering
authority `math_call_instruction` (non-frozen: the spliced correctly rounded `crm:<f>` routine), never from
a host `math` import of its own.

* the placeholder module (`--emit-placeholders`, unspliced) imports exactly `pythscribe:crm.cr_<f>` and no
  `math.*`, and the A-M3b numrepr trace names each call's A3 cell (so the CRM call IS the cell's value source);
* the spliced module has ZERO imports and returns CPython's value bit-exactly (`same_repr`) through the
  SHIPPED pip runtime (`ServerKernel` on the CLI `.wasm`, and the `@wasm` decorator for `2.5 ** 2.5`), with
  the A3 raise rows still CPython's exception class;
* paired NEGATIVE control: the test-faults codegen fault `crm_host_import` (every non-frozen CRM call back on a
  `math` host import) makes the placeholder assertion RED.
"""
from __future__ import annotations

import pytest

from numrepr_lanes import compile_to, cpython, numrepr_trace, pyths, run_direct, run_pip, same_outcome, tf_pyths
from pythscribe.runtime import wasmtime_available
from conftest import gate

SRC = """import math

def bp(x: float, y: float) -> float:
    return pow(x, y)

def sp(x: float, y: float) -> float:
    return x ** y

def mp(x: float, y: float) -> float:
    return math.pow(x, y)

def ip(n: int, y: float) -> float:
    return pow(n, y)

def ex(x: float) -> float:
    return math.exp(x)

def lg(x: float) -> float:
    return math.log(x)
"""
CELLS = {"bp": "pow(Float,Float)", "sp": "pow(Float,Float)", "mp": "math.pow(Float,Float)",
         "ip": "pow(Int,Float)", "ex": "math.exp(Float)", "lg": "math.log(Float)"}
CRM_IMPORTS = {("pythscribe:crm", "cr_pow"), ("pythscribe:crm", "cr_exp"), ("pythscribe:crm", "cr_log")}
PT = {"ip": ["int", "float"], "ex": ["float"], "lg": ["float"]}
POW_ARGS = [(2.5, 2.5), (2.0, 0.5), (10.0, -3.0), (1.0000001, 1e7), (0.3, 7.7), (-2.0, 3.0), (1e10, 0.1)]
ROWS = ([(f, a) for f in ("bp", "sp", "mp") for a in POW_ARGS]
        + [("ip", (3, 2.5)), ("ip", (10, -0.5)), ("ip", (7, 0.1))]
        + [("ex", (x,)) for x in (0.7, 2.5, 10.0, -3.25)] + [("lg", (x,)) for x in (0.7, 2.5, 10.0, 1e-300)]
        # the A3 raise rows (channel E): `**`'s ZeroDivisionError, math.pow's ValueError, D5b's guards
        + [("bp", (0.0, -1.0)), ("sp", (0.0, -1.0)), ("mp", (0.0, -1.0)), ("ex", (1000.0,)), ("lg", (0.0,)),
           ("lg", (-1.0,))])


def _imports(wasm):
    import wasmtime

    m = wasmtime.Module(wasmtime.Engine(), wasm.read_bytes())
    return {(i.module, i.name) for i in m.imports}


def _req():
    pyths()
    gate(wasmtime_available(), "wasmtime-py is REQUIRED for the pip / direct lanes")


def assert_crm_placeholders(wasm) -> None:
    imp = _imports(wasm)
    assert not {i for i in imp if i[0] == "math"}, f"an A3 math cell lowered to a host `math` import: {sorted(imp)}"
    assert imp == CRM_IMPORTS, sorted(imp)


def test_a3_math_cells_lower_to_the_crm_placeholders_not_a_host_import(tmp_path):
    _req()
    p = pyths()
    assert {c["function"]: c["cell"] for c in numrepr_trace(p, SRC, tmp_path / "tr", "k")} == CELLS
    assert_crm_placeholders(compile_to(p, SRC, tmp_path / "ph", "k", "wasm", extra=["--emit-placeholders"]))


def test_the_crm_host_import_fault_is_red_paired_control(tmp_path):
    """NC (paired): with every non-frozen CRM call back on a host `math` import, the SAME assertion is RED."""
    _req()
    wasm = compile_to(tf_pyths(), SRC, tmp_path / "nc", "k", "wasm", fault="crm_host_import",
                      extra=["--emit-placeholders"])
    with pytest.raises(AssertionError, match="host `math` import"):
        assert_crm_placeholders(wasm)


@pytest.fixture(scope="module")
def spliced(tmp_path_factory):
    _req()
    w = compile_to(pyths(), SRC, tmp_path_factory.mktemp("crm") / "w", "k", "wasm")
    assert _imports(w) == set(), "W-C6: the spliced A3 module is host-neutral"
    return w


@pytest.mark.parametrize("row", ROWS, ids=[f"{r[0]}{r[1]}" for r in ROWS])
def test_a3_cells_on_crm_equal_cpython_bit_exactly(spliced, row):
    fn, args = row
    want, _ = cpython(SRC, fn, list(args))
    got, _ = run_direct(spliced, fn, PT.get(fn, ["float", "float"]), "float", list(args))
    assert same_outcome(got, want), f"direct {got} vs CPython {want}"
    if want[0] == "err":
        assert got[2] == "E", got


def test_builtin_pow_2_5_2_5_on_the_pip_decorator_lane(tmp_path):
    _req()
    want, _ = cpython(SRC, "bp", [2.5, 2.5])
    got, lane, _ = run_pip(SRC, "bp", [2.5, 2.5], tmp_path, "bp", pyths_bin=pyths())
    assert lane == "server", "the kernel itself ran (no CPython fallback)"
    assert same_outcome(got, want) and got[1].hex() == want[1].hex() == "0x1.3c3a4edfa9759p+3", (got, want)
