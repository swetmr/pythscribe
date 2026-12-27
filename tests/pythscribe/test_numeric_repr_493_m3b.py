"""#493a A-M3b SPOTs (validation V1, V12) through the SHIPPED paths — pip `@wasm` (wasmtime), the
direct `ServerKernel` on the CLI's `.wasm`, and the js+wasm glue under node — against the CPython
running this test (`PYTHS_ORACLE_PYTHON` pins 3.14.7 in the gate venv):

* the A3 op table's #534-INDEPENDENT guards (each wraps the value source, since the main bdc5b520
  merge the correctly rounded CORE-MATH routines; their CR values: `test_numeric_repr_493_m3b_crm.py`):
  W21 + D5b (C.10), W35 (C.23, the non-tie rows), W21b / W21c (C.19 channel R `complex-result` and
  the `**` overflow sub-row), W38 (D10 / C.25 / C.25b builtin `pow`), C.11 (`0 ** -1`), C.21 (a
  refusal is never caught by `except Exception`), the `except OverflowError` handler (4.3, C.20),
  S9 reset (a stale `__refuse` never leaks into the next call);
* V12 TO-A2 (C.4 exactness past 2^53, NC48), TO-A3 (W16 / W20 loud on pip, NC49), TO-A5 (G-A1:
  the module shadow, NC51).

Expected per lane: a VALUE row is CPython's value (`same_repr`) on every lane; an E row is the same
exception class; an R row is `WasmRefused` (`.wasm_channel == "R"`, code 1) on pip / direct and
`PythscribeRefused` on the glue (CPython returns a complex); an O row is pip / direct
`OverflowError` with `.wasm_channel == "O"` and the glue's exact twin value (CPython's).
"""
from __future__ import annotations

import math

import pytest

from conftest import gate, gate_import
from numrepr_lanes import (compile_to, cpython, pyths, run_direct, run_glue_many, run_pip, same_outcome,
                           same_repr, tf_pyths)
from _jit_cache import new_jit_cache  # THE JIT cache root authority (PYTHSCRIBE_CACHE)
from pythscribe.runtime import wasmtime_available

INF, NAN = math.inf, math.nan

MATHK = "import math\n" + "".join(
    f"def {n}(x: float) -> float:\n    return math.{m}(x)\n\n"
    for n, m in [("sq", "sqrt"), ("lg", "log"), ("lg2", "log2"), ("lg10", "log10"), ("ex", "exp"), ("sn", "sin"),
                 ("cs", "cos"), ("tn", "tan"), ("asn", "asin"), ("acs", "acos"), ("atn", "atan"), ("fab", "fabs"),
                 ("fl", "floor"), ("ce", "ceil")]
).replace("def fl(x: float) -> float", "def fl(x: float) -> int").replace("def ce(x: float) -> float", "def ce(x: float) -> int")
MATHK += ("def at2(y: float, x: float) -> float:\n    return math.atan2(y, x)\n\n"
          "def mpow(x: float, y: float) -> float:\n    return math.pow(x, y)\n\n"
          "def opow(x: float, y: float) -> float:\n    return x ** y\n")
D5B_ROWS = [
    ("sq", (-1.0,)), ("sq", (-INF,)), ("sq", (-0.0,)), ("sq", (NAN,)), ("sq", (INF,)), ("sq", (2.0,)),
    ("lg", (0.0,)), ("lg", (-0.0,)), ("lg", (-1.0,)), ("lg", (-INF,)), ("lg", (NAN,)), ("lg", (INF,)),
    ("lg2", (0.0,)), ("lg2", (-3.0,)), ("lg10", (-2.0,)), ("lg10", (100.0,)),
    ("ex", (1000.0,)), ("ex", (710.0,)), ("ex", (709.0,)), ("ex", (INF,)), ("ex", (-INF,)), ("ex", (NAN,)),
    ("sn", (INF,)), ("sn", (-INF,)), ("cs", (-INF,)), ("tn", (INF,)), ("sn", (NAN,)), ("cs", (0.0,)),
    ("asn", (1.5,)), ("acs", (-1.5,)), ("asn", (INF,)), ("asn", (1.0,)), ("acs", (NAN,)),
    ("atn", (INF,)), ("atn", (NAN,)), ("fab", (-INF,)), ("fab", (-0.0,)),
    ("fl", (INF,)), ("fl", (NAN,)), ("ce", (-INF,)), ("fl", (2.5,)),
    ("at2", (NAN, 1.0)), ("at2", (0.0, -0.0)),
    ("mpow", (0.0, -1.0)), ("opow", (0.0, -1.0)), ("mpow", (-8.0, 0.5)), ("mpow", (2.0, 1025.0)),
]
# W35 (C.23): the seven review-r1 rows, True ** nan, and the D5p agreement rows (non-tie)
POWK = ("import math\n"
        "def powf(x: float, y: float) -> float:\n    return x ** y\n\n"
        "def powi(x: int, y: float) -> float:\n    return x ** y\n\n"
        "def powb(x: bool, y: float) -> float:\n    return x ** y\n\n"
        "def mpow(x: float, y: float) -> float:\n    return math.pow(x, y)\n\n"
        "def bpow(x: float, y: float) -> float:\n    return pow(x, y)\n\n"
        "def ipow(a: int, b: int) -> int:\n    return pow(a, b)\n\n"
        "def iop(a: int, b: int) -> int:\n    return a ** b\n")
W35_ROWS = [
    ("powf", (1.0, NAN)), ("powf", (1.0, INF)), ("powf", (-1.0, INF)), ("powf", (-1.0, -INF)),
    ("powi", (1, NAN)), ("mpow", (1.0, NAN)), ("mpow", (-1.0, INF)), ("powb", (True, NAN)),
    ("powf", (0.0, -INF)), ("mpow", (0.0, -INF)), ("powf", (-INF, 0.5)), ("mpow", (-INF, 0.5)),
    ("powf", (NAN, 0.0)), ("powf", (0.0, NAN)), ("powf", (-0.5, INF)), ("powf", (0.5, -INF)),
    ("powf", (-INF, -3.0)), ("powf", (-0.0, -1.0)), ("powf", (0.5, 1074.0)), ("powf", (0.5, 1076.0)),
    ("powf", (-8.0, INF)),  # the control row: inf
    # W21c: the `**` overflow sub-row (channel E), never a refusal
    ("powf", (-1e308, 1.5)), ("powf", (-5e-324, -1.5)), ("powf", (2.0, 1025.0)),
    # W38 (D10): builtin `pow` is the `**` cell, with the `**` error classes
    ("bpow", (0.0, -1.0)), ("bpow", (2.0, 0.5)), ("ipow", (2, 3)), ("ipow", (0, -1)), ("iop", (0, -1)),
    ("iop", (-2, 3)), ("ipow", (7, 0)), ("iop", (-2, 63)),
]
# rows whose CPython outcome is a complex: channel R on every WASM lane (`complexResult`)
R_ROWS = [("powf", (-8.0, 1.0 / 3.0)), ("powf", (-5e-324, -0.5)), ("bpow", (-8.0, 1.0 / 3.0)),
          ("powf", (-1.0, 0.5))]
# rows whose CPython outcome is an exact int / float the kernel leaves to channel O
# (`3 ** -6` is NOT here: its glue-twin VALUE is host `Math.pow`'s, the C.24b / #534 R-TWIN row that
# A-M3c owns (SPOT W37); the wasmtime lanes' loud channel O for it is asserted below.)
O_ROWS = [("ipow", (2, -1)), ("iop", (2, -2)), ("iop", (3, 40)), ("iop", (-2, 64)), ("iop", (-3, 41))]

PTYPES = {"powf": (["float", "float"], "float"), "powi": (["int", "float"], "float"),
          "powb": (["bool", "float"], "float"), "mpow": (["float", "float"], "float"),
          "bpow": (["float", "float"], "float"), "ipow": (["int", "int"], "int"), "iop": (["int", "int"], "int"),
          "opow": (["float", "float"], "float"), "at2": (["float", "float"], "float"),
          "fl": (["float"], "int"), "ce": (["float"], "int")}


def _types(fn):
    return PTYPES.get(fn, (["float"], "float"))


def _req():
    pyths()
    gate(wasmtime_available(), "wasmtime-py is REQUIRED for the pip / direct lanes")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    _req()
    d = tmp_path_factory.mktemp("m3b")
    p = pyths()
    out = {}
    for stem, src in (("mathk", MATHK), ("powk", POWK)):
        out[stem] = (src, compile_to(p, src, d / "wasm", stem, "wasm"), compile_to(p, src, d / "glue", stem, "js+wasm"))
    out["_dir"] = d
    return out


def _glue_js(js):
    return js.with_name(js.stem + ".glue.js")


def _lanes(built, stem, fn, args):
    src, wasm, js = built[stem]
    pt, rt = _types(fn)
    want, _ = cpython(src, fn, list(args))
    direct, _ = run_direct(wasm, fn, pt, rt, list(args))
    glue = run_glue_many(_glue_js(js), fn, rt, [list(args)])[0]
    return want, direct, glue


@pytest.mark.parametrize("row", D5B_ROWS + W35_ROWS, ids=[f"{r[0]}{r[1]}" for r in D5B_ROWS + W35_ROWS])
def test_value_and_e_rows_equal_cpython_on_direct_and_glue(built, row):
    fn, args = row
    stem = "mathk" if (fn, args) in D5B_ROWS else "powk"
    want, direct, glue = _lanes(built, stem, fn, args)
    assert want[0] in ("ok", "err") and want[1] != "complex", want
    assert same_outcome(direct, want), f"direct {direct} vs CPython {want}"
    assert same_outcome(glue, want), f"glue {glue} vs CPython {want}"
    if want[0] == "err":
        assert direct[2] == "E", f"a CPython raise is channel E on the kernel: {direct}"


@pytest.mark.parametrize("row", R_ROWS, ids=[f"{r[0]}{r[1]}" for r in R_ROWS])
def test_complex_result_rows_refuse_through_channel_r(built, row):
    fn, args = row
    want, direct, glue = _lanes(built, "powk", fn, args)
    assert want[0] == "ok" and isinstance(want[1], complex), want
    assert direct[:3] == ("err", "WasmRefused", "R"), direct
    assert glue[:2] == ("err", "PythscribeRefused"), f"the glue never returns nan / reroutes: {glue}"


@pytest.mark.parametrize("row", O_ROWS, ids=[f"{r[0]}{r[1]}" for r in O_ROWS])
def test_channel_o_rows_loud_on_wasmtime_exact_on_the_glue_twin(built, row):
    fn, args = row
    want, direct, glue = _lanes(built, "powk", fn, args)
    assert want[0] == "ok", want
    assert direct[:3] == ("err", "OverflowError", "O"), direct
    assert same_outcome(glue, want), f"the glue twin is exact: {glue} vs {want}"


def test_int_negative_power_is_channel_o_on_wasmtime(built):
    """`3 ** -6` (`oIntNegPow`): loud channel O on the wasmtime lanes (its float VALUE is an M-CRM
    value; the glue twin's CR value is #534 R-TWIN / A-M3c W37)."""
    _, wasm, _ = built["powk"]
    assert run_direct(wasm, "iop", ["int", "int"], "int", [3, -6])[0] == ("err", "OverflowError", "O")


# --------------------------------------------------------------------------------------------- pip
PIP_ROWS = [
    ("sq", MATHK, (-1.0,)), ("lg", MATHK, (0.0,)), ("ex", MATHK, (1000.0,)), ("sn", MATHK, (INF,)),
    ("asn", MATHK, (1.5,)), ("mpow", MATHK, (0.0, -1.0)), ("opow", MATHK, (0.0, -1.0)), ("sq", MATHK, (2.0,)),
    ("powf", POWK, (1.0, NAN)), ("powi", POWK, (1, NAN)), ("powb", POWK, (True, INF)), ("mpow", POWK, (-1.0, INF)),
    ("powf", POWK, (0.0, -INF)), ("powf", POWK, (-INF, 0.5)), ("powf", POWK, (-1e308, 1.5)),
    ("bpow", POWK, (0.0, -1.0)), ("ipow", POWK, (2, 3)), ("ipow", POWK, (0, -1)), ("powf", POWK, (-8.0, 2.0)),
]


@pytest.mark.parametrize("row", PIP_ROWS, ids=[f"pip-{r[0]}{r[2]}" for r in PIP_ROWS])
def test_pip_server_lane_equals_cpython(row, tmp_path):
    _req()
    fn, src, args = row
    want, _ = cpython(src, fn, list(args))
    got, lane, _ = run_pip(src, fn, list(args), tmp_path, fn)
    assert lane == "server", f"{fn}{args}: must run the WASM kernel"
    assert same_outcome(got, want), f"pip {got} vs CPython {want}"


def test_w21b_pip_refuses_complex_and_s9_reset(tmp_path):
    """W21b + S9: `(-8.0) ** (1/3)` is refused through R on pip (never nan), the NEXT call on the
    same instance returns normally, and the reason is never stale."""
    _req()
    src = "def f(x: float, y: float) -> float:\n    return x ** y\n"
    from conftest import import_module_from
    from pythscribe import binding_of
    from pythscribe.runtime import WasmRefused

    p = tmp_path / "w21b.py"
    p.write_text("from pythscribe import wasm\n@wasm\n" + src, encoding="utf-8")
    import os
    os.environ.pop("PYTHSCRIBE_NO_JIT", None)
    os.environ["PYTHSCRIBE_CACHE"] = str(new_jit_cache("njc"))
    m = import_module_from(p, "m3b_w21b")
    b = binding_of(m.f)
    b.ensure_compiled()
    assert b.mode == "server", b.mode_reason
    with pytest.raises(WasmRefused) as ei:
        m.f(-8.0, 1.0 / 3.0)
    assert ei.value.wasm_channel == "R" and ei.value.wasm_refuse_code == 1, vars(ei.value)
    assert same_repr(m.f(-8.0, 2.0), 64.0)
    assert same_repr(m.f(2.0, 0.5), 2.0 ** 0.5)
    with pytest.raises(WasmRefused):
        m.f(-8.0, 1.0 / 3.0)
    assert same_repr(m.f(4.0, 0.5), 2.0)


HANDLERS = [
    # 4.3 / C.20: `except OverflowError` is admitted; the handler runs (channel E code 9)
    ("ovf-handler-int", "def f(x: float) -> int:\n    try:\n        r = int(x)\n    except OverflowError:\n        r = -1\n    return r\n", (INF,)),
    ("ovf-handler-int-ok", "def f(x: float) -> int:\n    try:\n        r = int(x)\n    except OverflowError:\n        r = -1\n    return r\n", (2.5,)),
    ("ovf-handler-pow", "def f(x: float, y: float) -> float:\n    try:\n        r = x ** y\n    except OverflowError:\n        r = -1.0\n    return r\n", (-1e308, 1.5)),
    ("ovf-handler-exp", "import math\ndef f(x: float) -> float:\n    try:\n        r = math.exp(x)\n    except OverflowError:\n        r = -1.0\n    return r\n", (1000.0,)),
    # S5 shift: the ValueError handler runs
    ("valueerror-shift", "def f(a: int, b: int) -> int:\n    try:\n        r = a << b\n    except ValueError:\n        r = -1\n    return r\n", (1, -1)),
]


@pytest.mark.parametrize("spot", HANDLERS, ids=[s[0] for s in HANDLERS])
def test_handlers_run_on_the_server_lane(spot, tmp_path):
    _req()
    sid, src, args = spot
    want, _ = cpython(src, "f", list(args))
    got, lane, _ = run_pip(src, "f", list(args), tmp_path, sid.replace("-", "_"))
    assert same_outcome(got, want), f"{sid}: pip {got} vs CPython {want}"
    assert lane == "server", f"{sid}: the handler is admitted (A-M3b 4.3)"


def test_c21_a_refusal_is_never_caught_by_except_exception(tmp_path):
    """C.21: `try: y = x ** 0.5 except Exception: y = 0.0` with x = -8.0 never returns 0.0 (CPython
    returns a complex): the function is refused at compile time (the #496 rule) or the kernel
    refuses through R (uncatchable); either way the outcome is CPython's or loud."""
    _req()
    for exc in ("Exception", ""):
        h = f"except {exc}:" if exc else "except:"
        src = f"def f(x: float) -> float:\n    try:\n        y = x ** 0.5\n    {h}\n        y = 0.0\n    return y\n"
        want, _ = cpython(src, "f", [-8.0])
        got, lane, _ = run_pip(src, "f", [-8.0], tmp_path, f"c21_{bool(exc)}")
        assert not (got[0] == "ok" and got[1] == 0.0), f"C.21 swallowed a refusal: {got}"
        assert same_outcome(got, want) or got[:3] == ("err", "WasmRefused", "R"), (got, want, lane)


# --------------------------------------------------------------------------------- V12 TO-A2 / A3
IDIV = "def f(a: int, b: int) -> float:\n    return a / b\n"


def test_to_a2_c4_exactness_past_2p53_and_nc48(built):
    """TO-A2 SPOTs: `(2**60) / (2**3)` is the exact quotient on pip, glue and direct (both operands
    convert to f64 exactly although |a| > 2^53); `(2**53+1) / 3` is channel O (pip/direct loud
    OverflowError `.wasm_channel == "O"`; the glue twin's CPython value). NC48 (the exactness test
    dropped, a `test-faults` build): `(2**53+1) / 3` returns a NON-CPython value → RED."""
    d = built["_dir"] / "toa2"
    p = pyths()
    wasm = compile_to(p, IDIV, d, "idiv", "wasm")
    js = compile_to(p, IDIV, d, "idivg", "js+wasm")
    for args in ((2**60, 2**3), (3 * 2**58, 2**5), (7, 2), (2**53, 3)):
        want, _ = cpython(IDIV, "f", list(args))
        assert same_outcome(run_direct(wasm, "f", ["int", "int"], "float", list(args))[0], want), args
        assert same_outcome(run_glue_many(_glue_js(js), "f", "float", [list(args)])[0], want), args
    assert cpython(IDIV, "f", [2**60, 2**3])[0] == ("ok", 1.4411518807585587e+17)
    big = (2**53 + 1, 3)
    want = cpython(IDIV, "f", list(big))[0]
    assert run_direct(wasm, "f", ["int", "int"], "float", list(big))[0] == ("err", "OverflowError", "O")
    assert same_outcome(run_glue_many(_glue_js(js), "f", "float", [list(big)])[0], want)
    # NC48: the shipped path through the test-faults compiler
    tf = tf_pyths()
    mw = compile_to(tf, IDIV, d, "idiv_nc48", "wasm", fault="nc48_idiv_no_exact_test")
    got = run_direct(mw, "f", ["int", "int"], "float", list(big))[0]
    assert got[0] == "ok" and not same_repr(got[1], want[1]), f"NC48 must give a non-CPython value: {got} vs {want}"


def test_to_a3_w16_w20_loud_on_pip_and_nc49(tmp_path):
    """TO-A3: C.15 governs — W16 `(2**53+1)/3` and W20 `int(1e19)` are LOUD channel-O
    `OverflowError`s on pip (twin-less), never the inexact value. NC49 (`channel_o_returns_value`,
    the pip runtime routing channel O to the raw f64/i64 result) → the loud assertion is RED."""
    _req()
    intf = "def f(x: float) -> int:\n    return int(x)\n"
    import os
    for src, args in ((IDIV, (2**53 + 1, 3)), (intf, (1e19,)), (intf, (9.3e18,)), (intf, (-1e19,))):
        got, lane, _ = run_pip(src, "f", list(args), tmp_path, f"toa3_{abs(hash((src, args))) % 10**8}")
        assert lane == "server" and got[:3] == ("err", "OverflowError", "O"), (src, args, got, lane)
    os.environ["PYTHSCRIBE_TEST_FAULT"] = "channel_o_returns_value"
    try:
        got, _, _ = run_pip(IDIV, "f", [2**53 + 1, 3], tmp_path, "toa3_nc49")
        assert got[0] == "ok", f"NC49: the mutant returns the raw value: {got}"
        assert not same_repr(got[1], 3002399751580331.0), "NC49: the raw value is the double-rounded one"
    finally:
        os.environ.pop("PYTHSCRIBE_TEST_FAULT", None)


# ----------------------------------------------------------------------------- V12 TO-A5 (G-A1)
SHADOW = [
    # module-level `def abs`: CPython -995, the own-source kernel would return the builtin's 5
    ("use_abs", "def abs(x):\n    return x - 1000\n\ndef use_abs(x: int) -> int:\n    return abs(x)\n", (5,)),
    # module-level `def len` (`len(int)` is no WASM cell either way): CPython 1005
    ("use_len", "def len(x):\n    return x + 1000\n\ndef use_len(x: int) -> int:\n    return len(x)\n", (5,)),
    # `Array = list`: the annotation head is the list (CPython 13, an int); kept broad (review m3b r1 S2)
    ("af", "Array = list\n\ndef af(a: Array[float64, 1]) -> float:\n    return a[0] + a[1]\n", ([6, 7],)),
    # `from math import pow` + builtin-looking `pow`: CPython ValueError (math.pow)
    ("mp", "from math import pow\n\ndef mp(x: float, y: float) -> float:\n    return pow(x, y)\n", (0.0, -1.0)),
    # a kernel naming `math` in a module that never imports it: CPython NameError
    ("nm", "def nm(x: float) -> float:\n    return math.sqrt(x)\n", (4.0,)),
]


@pytest.mark.parametrize("spot", SHADOW, ids=[s[0] for s in SHADOW])
def test_to_a5_module_shadow_runs_cpython_and_nc51(spot, tmp_path, monkeypatch):
    """TO-A5 (G-A1): each module-level rebinding of a name the WASM lowering fixes is honoured: the
    call runs the CPython body (`python_calls` +1) and returns CPython's outcome. NC51: with the
    module-binding check removed, `use_abs(5)` returns the builtin's 5 → RED (the per-call and per-lane
    rows are the r1 B1/B2 tests below)."""
    _req()
    fn, src, args = spot
    want, _ = cpython(src, fn, list(args))
    got, lane, _ = run_pip(src, fn, list(args), tmp_path, f"shadow_{fn}")
    assert same_outcome(got, want), f"{fn}: pip {got} vs CPython {want}"
    assert lane == "python", f"{fn}: the shadow must keep the WASM lane off"
    if fn == "use_abs":
        import pythscribe.decorators as dec
        monkeypatch.setattr(dec, "module_shadow_problem", lambda *a, **k: None)
        # a SHORT work dir: the #534 JIT cache key (`<ver>/crm-<16>/<opt>/<sha256>`) under pytest's deep
        # tmp path put the artifact's longest file at exactly MAX_PATH (260) on Windows -> the publish
        # failed verification and the call fell back to Python (backlog: the cache-path length)
        got, lane, _ = run_pip(src, fn, list(args), tmp_path / "n", "n51")
        assert lane == "server" and not same_outcome(got, want), f"NC51 must go RED: {got} (lane {lane})"


def test_to_a5_no_false_shadow_on_ordinary_kernels(tmp_path):
    """The G-A1 check refuses only a real rebinding: `import math` + `math.sqrt`, an `int(x)`
    conversion, and `range` loops stay on the WASM lane."""
    _req()
    src = ("import math\n\ndef g(x: float, n: int) -> float:\n    s = 0.0\n    for i in range(n):\n"
           "        s = s + math.sqrt(x) + float(int(x))\n    return s\n")
    got, lane, _ = run_pip(src, "g", [4.0, 3], tmp_path, "noshadow")
    assert lane == "server" and same_outcome(got, cpython(src, "g", [4.0, 3])[0]), (got, lane)


# ------------------------------------------------- V12 TO-A5 (G-A1): review m3b r1 B1 / B2 / S2
# B1: the check keys on the LANE that would run the lowered bytes (the server lane, every adapter lane
# that ships them to a tab), never on the requested-mode spelling: `auto` runs the CPython body, an
# EXPLICIT mode raises ModeError; the shadow-blind kernel never runs. B2: CPython resolves a global at
# CALL time, so the check is per call (an `is` snapshot of each lowered name's module binding).
ABS_I = "def abs(v):\n    return v - 1000\n\n"
ABS_F = "def abs(v):\n    return v - 1000.0\n\n"
K_I = "def k(x: int) -> int:\n    return abs(x)\n"
K_F = "def kf(x: float) -> float:\n    return abs(x)\n"


def _wasm_identity(fn=None, **_kw):
    return fn if fn is not None else (lambda f: f)


def _oracle_module(src):
    """The CPython oracle of a decorated module: the same source, `@wasm` the identity."""
    import types
    m = types.ModuleType("ga1_oracle")
    m.wasm = _wasm_identity
    exec(compile(src, "<ga1-oracle>", "exec"), m.__dict__)  # noqa: S102 -- the oracle runs the same source
    return m


def _outcome(f, *a):
    try:
        return ("ok", f(*a))
    except Exception as e:  # noqa: BLE001 -- the exception CLASS is the datum
        return ("err", type(e).__name__)


def _ga1_module(tmp_path, src, stem, monkeypatch, *, prebuild=True, env_mode=None, head=""):
    """`src` (with its own `@wasm` decorators) as a real module file. `prebuild`: the explicit build
    (`python -m pythscribe.build`'s `build_module`), so the kernel binds a PRE-BUILT artifact; else the
    compile-on-first-call JIT is switched on. `env_mode`: PYTHSCRIBE_MODE at decoration."""
    from conftest import import_module_from
    from pythscribe.build import build_module
    d = tmp_path / stem
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{stem}.py"
    p.write_text(head + "from pythscribe import wasm\n" + src, encoding="utf-8")
    if prebuild:
        build_module(p, quiet=True)
    else:
        monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
        monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache("njc")))
    if env_mode is not None:
        monkeypatch.setenv("PYTHSCRIBE_MODE", env_mode)
    else:
        monkeypatch.delenv("PYTHSCRIBE_MODE", raising=False)
    return import_module_from(p, f"ga1_{stem}")


# (row id, decorator, prebuild, env PYTHSCRIBE_MODE, how the lane is driven, expected: "cpython" | "ModeError")
B1_SERVER_ROWS = [
    ("auto-prebuilt", "@wasm", True, None, "call", "cpython"),
    ("auto-jit", "@wasm", False, None, "call", "cpython"),
    ("server-decorator", "@wasm(mode=\"server\")", True, None, "call", "ModeError"),
    ("server-env", "@wasm", True, "server", "call", "ModeError"),
    ("browser-decorator-direct", "@wasm(mode=\"browser\")", True, None, "call", "cpython"),
    ("browser-env-direct", "@wasm", True, "browser", "call", "cpython"),
    ("fallback-decorator", "@wasm(mode=\"fallback\")", True, None, "call", "cpython"),
    ("run_server-auto", "@wasm", True, None, "run_server", "ModeError"),
]


@pytest.mark.parametrize("row", B1_SERVER_ROWS, ids=[r[0] for r in B1_SERVER_ROWS])
def test_to_a5_b1_every_mode_on_the_server_lane(row, tmp_path, monkeypatch):
    """B1 SPOT (the reviewer's repro): module `def abs`, `k(5)`: CPython -995. On every (requested mode,
    artifact source, entry) the call returns CPython's -995 or raises ModeError naming `abs`; the
    shadow-blind kernel (5) never runs (`server_runs` stays 0)."""
    _req()
    rid, deco, prebuild, env_mode, how, want_kind = row
    src = ABS_I + deco + "\n" + K_I
    m = _ga1_module(tmp_path, src, rid.replace("-", "_"), monkeypatch, prebuild=prebuild, env_mode=env_mode)
    from pythscribe import ModeError, binding_of
    b = binding_of(m.k)
    want = _outcome(_oracle_module(src).k, 5)
    assert want == ("ok", -995)
    call = m.k if how == "call" else b.run_server
    if want_kind == "ModeError":
        with pytest.raises(ModeError, match=r"rebinds `abs`.*binding-check"):
            call(5)
    else:
        assert _outcome(call, 5) == want, f"{rid}: pip vs CPython {want}"
    assert b.server_runs() == 0, f"{rid}: the shadow-blind kernel ran"


def test_to_a5_b1_mutant_auto_only_gate_goes_red(tmp_path, monkeypatch):
    """B1 paired control: restore the r0 `requested_mode == "auto"` gate (an explicit mode skips the
    check) -> `@wasm(mode="server")` returns the builtin's 5 on the server lane: RED."""
    _req()
    import pythscribe.decorators as dec
    orig = dec.WasmBinding._shadow_python

    def auto_only(self, stale, st):
        if self.requested_mode != "auto":
            if stale:
                self._refresh_shadow()
            return False
        return orig(self, stale, st)

    monkeypatch.setattr(dec.WasmBinding, "_shadow_python", auto_only)
    src = ABS_I + "@wasm(mode=\"server\")\n" + K_I
    m = _ga1_module(tmp_path, src, "b1_mutant", monkeypatch)
    assert _outcome(m.k, 5) == ("ok", 5) and dec.binding_of(m.k).server_runs() == 1, "B1 mutant must go RED"


# the adapter lanes that ship the lowered bytes to a tab (float kernel: the M0 crossing contract)
B1_ADAPTER_ROWS = [
    ("gradio-dispatch-auto", "@wasm", None),
    ("gradio-image-wasm_url-auto", "@wasm", None),
    ("streamlit-inline-auto", "@wasm", None),
    ("scalar-client-auto", "@wasm", None),
    ("client-callback-auto", "@wasm", None),
    ("gradio-dispatch-browser-explicit", "@wasm(mode=\"browser\")", None),
    ("gradio-dispatch-server-explicit", "@wasm(mode=\"server\")", None),
    ("streamlit-inline-server-env", "@wasm", "server"),
]


def _adapter(rid, fn):
    from pythscribe.gradio import dispatch, float_from_bits
    from pythscribe.gradio.browser import scalar_kernel_spec
    from pythscribe.gradio.callback import client_callback
    from pythscribe.gradio.image import wasm_url
    from pythscribe.streamlit import _wasm_b64
    if rid.startswith("gradio-dispatch"):
        p = dispatch(fn, 5.0)
        return ("bundle", p["bundle"], float_from_bits((p["result"] or {}).get("bits")))
    if rid.startswith("gradio-image"):
        return ("url", wasm_url(fn), None)
    if rid.startswith("streamlit-inline"):
        b64, _, why = _wasm_b64(fn)
        return ("b64", b64, why)
    if rid.startswith("scalar-client"):
        return ("spec", scalar_kernel_spec(fn), None)
    return ("spec", client_callback(fn, "node"), None)


@pytest.mark.parametrize("row", B1_ADAPTER_ROWS, ids=[r[0] for r in B1_ADAPTER_ROWS])
def test_to_a5_b1_every_adapter_lane(row, tmp_path, monkeypatch):
    """B1 on the browser lanes: with module `def abs` no adapter ships the shadow-blind bytes. `auto`: a
    fallback-capable adapter runs the Python body (CPython's -995.0), a no-fallback client refuses
    loudly naming G-A1; an explicit mode raises ModeError. Paired positive: the same kernel WITHOUT
    the shadow ships its bytes (`test_to_a5_b1_adapter_clean_twin_ships`)."""
    _req()
    gate_import("gradio")
    rid, deco, env_mode = row
    src = ABS_F + deco + "\n" + K_F
    m = _ga1_module(tmp_path, src, rid.replace("-", "_"), monkeypatch, env_mode=env_mode)
    from pythscribe import ModeError
    if "explicit" in rid or env_mode is not None:
        with pytest.raises(ModeError, match=r"rebinds `abs`.*binding-check"):
            _adapter(rid, m.kf)
        return
    if rid.startswith(("scalar-client", "client-callback")):
        with pytest.raises(RuntimeError, match="binding-check"):
            _adapter(rid, m.kf)
        return
    kind, shipped, extra = _adapter(rid, m.kf)
    assert shipped is None, f"{rid}: the shadow-blind bytes were shipped ({kind})"
    if kind == "bundle":
        assert same_repr(extra, _oracle_module(src).kf(5.0)), f"{rid}: the Python fallback value {extra}"
    if kind == "b64":
        assert "binding-check" in (extra or ""), extra


def test_to_a5_b1_adapter_clean_twin_ships_and_mutant_goes_red(tmp_path, monkeypatch):
    """Paired controls of the adapter gate: (a) the unshadowed kernel ships its bundle / `.wasm` (the
    gate is not a blanket refusal); (b) the MUTANT gate (`lowered_artifact` ignores the shadow) ships
    the shadow-blind bundle: RED."""
    _req()
    gate_import("gradio")
    from pythscribe.gradio import dispatch
    from pythscribe.gradio.image import wasm_url
    clean = _ga1_module(tmp_path, "@wasm\n" + K_F, "adapter_clean", monkeypatch)
    assert dispatch(clean.kf, 5.0)["bundle"] is not None and wasm_url(clean.kf) is not None
    import pythscribe.decorators as dec
    monkeypatch.setattr(dec.WasmBinding, "lowered_artifact", lambda self: self.artifact)
    m = _ga1_module(tmp_path, ABS_F + "@wasm\n" + K_F, "adapter_mutant", monkeypatch)
    assert dispatch(m.kf, 5.0)["bundle"] is not None, "the adapter mutant must ship the shadow-blind bundle (RED)"


# B2: (row id, decorator, module extras, the kernel, steps). A step is ("call", args) or ("do", fn(module)).
_K1 = "def k(x: int) -> int:\n    return abs(x) + 1\n"
_SET = ("do", lambda mod: setattr(mod, "abs", lambda v: v - 1000))
_DEL = ("do", lambda mod: delattr(mod, "abs"))
B2_ROWS = [
    ("setattr-after-first", "@wasm", "", _K1, "k", [("call", (-5,)), _SET, ("call", (-5,))]),
    ("globals-after-first", "@wasm", "def shadow():\n    globals()[\"abs\"] = lambda v: v - 1000\n\n", _K1, "k",
     [("call", (-5,)), ("do", lambda mod: mod.shadow()), ("call", (-5,))]),
    # a shadow introduced after the first call, then `del`: the value follows the CURRENT binding each
    # call (documented: the WASM lane resumes once the binding is back to the builtin)
    ("del-restores", "@wasm", "", _K1, "k", [("call", (-5,)), _SET, ("call", (-5,)), _DEL, ("call", (-5,))]),
    ("from-math-pow-at-runtime", "@wasm", "def late():\n    global pow\n    from math import pow\n\n",
     "def kp(x: float, y: float) -> float:\n    return pow(x, y)\n", "kp",
     [("call", (2.0, 3.0)), ("call", (0.0, -1.0)), ("do", lambda mod: mod.late()), ("call", (0.0, -1.0))]),
    ("explicit-server-setattr", "@wasm(mode=\"server\")", "", _K1, "k",
     [("call", (-5,)), _SET, ("call", (-5,)), _DEL, ("call", (-5,))]),
]


def _drive(mod, fn, steps):
    """Each call's outcome and its lane: `wasm` (the kernel ran it: no Python body), `python` (the
    CPython body ran: `python_calls` +1) or `refused` (ModeError, nothing ran)."""
    from pythscribe import ModeError, binding_of
    f = getattr(mod, fn)
    b = binding_of(f) if hasattr(f, "__pythscribe__") else None
    out = []
    for kind, x in steps:
        if kind == "do":
            x(mod)
            continue
        p0 = b.calls() if b else 0
        try:
            o = ("ok", getattr(mod, fn)(*x))
        except ModeError as e:
            o = ("ModeError", str(e))
        except Exception as e:  # noqa: BLE001
            o = ("err", type(e).__name__)
        lane = "refused" if o[0] == "ModeError" else ("python" if (b is None or b.calls() - p0) else "wasm")
        out.append((o, lane))
    return out


@pytest.mark.parametrize("row", B2_ROWS, ids=[r[0] for r in B2_ROWS])
def test_to_a5_b2_rebinding_after_the_first_call(row, tmp_path, monkeypatch):
    """B2 SPOT (the reviewer's repro + its sibling forms): every call equals CPython's outcome AT THAT
    CALL (the module's CURRENT bindings), or -- on an explicit mode -- raises ModeError while the shadow
    exists; a shadowed call never runs the WASM kernel; an unshadowed call runs on WASM (after a `del`
    the binding is the builtin again and the WASM lane resumes: the documented re-promotion)."""
    _req()
    rid, deco, extras, kern, fn, steps = row
    src = extras + deco + "\n" + kern
    m = _ga1_module(tmp_path, src, rid.replace("-", "_"), monkeypatch)
    got = _drive(m, fn, steps)
    want = _drive(_oracle_module(src), fn, steps)
    shadowed, calls = False, iter(zip(got, want))
    for kind, x in steps:
        if kind == "do":
            shadowed = x is not _DEL[1]
            continue
        (o, lane), (w, _) = next(calls)
        if shadowed and deco != "@wasm":
            assert o[0] == "ModeError" and "binding-check" in o[1], f"{rid}: {o}"
        else:
            assert o[0] == w[0] and (same_repr(o[1], w[1]) if o[0] == "ok" else o[1] == w[1]), f"{rid}: pip {o} vs CPython {w}"
        if shadowed:
            assert lane != "wasm", f"{rid}: a shadowed call ran the WASM kernel ({o})"
        else:
            assert lane == "wasm", f"{rid}: an unshadowed call left the WASM lane ({o}, {lane})"


def test_to_a5_b2_mutant_one_shot_check_goes_red(tmp_path, monkeypatch):
    """B2 paired control: make the check one-shot again (the snapshot never sees a rebinding) -> the
    rebinding after the first call keeps the WASM lane and `k(-5)` stays 6 (CPython -1004): RED."""
    _req()
    import pythscribe.decorators as dec
    orig = dec.WasmBinding._refresh_shadow

    def one_shot(self):
        r = orig(self)
        self._shadow_state = (({}, {}, (), (), (), r), r)  # the snapshot never sees a later rebinding
        return r

    monkeypatch.setattr(dec.WasmBinding, "_refresh_shadow", one_shot)
    m = _ga1_module(tmp_path, "@wasm\n" + _K1, "b2_mutant", monkeypatch)
    got = _drive(m, "k", B2_ROWS[0][5])
    assert got[1] == (("ok", 6), "wasm"), f"B2 mutant must go RED (stale WASM value): {got}"


def test_to_a5_r2_refresh_publishes_snapshot_and_verdict_as_one(tmp_path, monkeypatch):
    """B-r2-1 SPOT (review m3b r2; the concurrency arm's paired control, S-r2-4): a call concurrent with a
    refresh must never pair the NEW snapshot with the OLD verdict. The check is slowed (0.2 s, the same
    code path) after a rebinding; thread T1's call refreshes; the main thread calls 50 ms later, inside
    T1's refresh. Both must return CPython's -1004 and the WASM kernel must not run (r1 HEAD: main=6)."""
    _req()
    import threading
    import time

    import pythscribe.decorators as dec
    from pythscribe import binding_of
    m = _ga1_module(tmp_path, "@wasm\n" + _K1, "r2_race", monkeypatch)
    b = binding_of(m.k)
    assert m.k(-5) == 6 and b.server_runs() == 1  # the clean first call runs on WASM
    orig = dec.module_shadow_problem

    def slow(*a, **kw):
        r = orig(*a, **kw)
        time.sleep(0.2)
        return r

    monkeypatch.setattr(dec, "module_shadow_problem", slow)
    m.abs = lambda v: v - 1000
    out = {}
    t1 = threading.Thread(target=lambda: out.__setitem__("t1", m.k(-5)))
    s0 = b.server_runs()
    t1.start()
    time.sleep(0.05)
    out["main"] = m.k(-5)
    t1.join()
    assert out == {"t1": -1004, "main": -1004}, f"a torn (snapshot, verdict) read ran the shadow-blind kernel: {out}"
    assert b.server_runs() == s0


def test_to_a5_r2_adapter_first_check_demotes_like_the_wrapper(tmp_path, monkeypatch):
    """S-r2-1: a shadow found by an ADAPTER lane's first check (before any wrapper call) demotes the binding
    exactly as the wrapper's first check does (mode `fallback`, reason `not-compilable`), so "shadowed at
    its first check -> demoted for good" holds whichever lane checks first."""
    _req()
    gate_import("gradio")
    from pythscribe import binding_of
    from pythscribe.gradio.image import wasm_url
    m = _ga1_module(tmp_path, ABS_F + "@wasm\n" + K_F, "r2_adapter_first", monkeypatch)
    b = binding_of(m.kf)
    assert b.mode == "server"
    assert wasm_url(m.kf) is None
    assert b.mode == "fallback" and b.fallback_reason == "not-compilable", (b.mode, b.fallback_reason)
    assert same_repr(m.kf(5.0), -995.0) and b.server_runs() == 0
    del m.abs  # demoted for good: no re-promotion
    assert same_repr(m.kf(5.0), 5.0) and b.server_runs() == 0 and b.mode == "fallback"


def test_to_a5_s2_any_array_binding_is_refused_and_names_the_alternative(tmp_path, monkeypatch):
    """S2 (kept broad, documented in `module_shadow_problem`): a module binding of `Array` re-means the
    typed-buffer PARAMETER contract -- even an annotation-only `Array = list; float64 = float` -- so the
    kernel runs the CPython body (CPython's value on a buffer AND on a list) and the reason names the
    alternative. Paired control: an UNBOUND lazy `Array` (the documented form) stays on the WASM lane."""
    _req()
    from array import array

    from pythscribe import binding_of
    src = "Array = list\nfloat64 = float\n\n@wasm\ndef af(a: Array[float64, 1]) -> float:\n    return a[0] + a[1]\n"
    m = _ga1_module(tmp_path, src, "s2_bound", monkeypatch)
    b = binding_of(m.af)
    assert m.af(array("d", [6.0, 7.5])) == 13.5 and m.af([6, 7]) == 13 and b.server_runs() == 0
    assert "from __future__ import annotations" in b.mode_reason, b.mode_reason
    lazy = "\n@wasm\ndef af(a: Array[float64, 1]) -> float:\n    return a[0] + a[1]\n"
    m2 = _ga1_module(tmp_path, lazy, "s2_lazy", monkeypatch, head="from __future__ import annotations\n")
    # the WASM lane takes an ndarray only (Mb1a r1 B4, plan §9 2026-10-30): an `array.array` is the OD1(a)
    # fallback with CPython's value; the ndarray runs the kernel
    assert m2.af(array("d", [6.0, 7.5])) == 13.5 and binding_of(m2.af).server_runs() == 0, "array.array takes OD1(a)"
    np = pytest.importorskip("numpy")
    assert m2.af(np.array([6.0, 7.5])) == 13.5 and binding_of(m2.af).server_runs() == 1, "the unbound form runs on WASM"


# ------------------------------------------------------------------------------------- V12 TO-A7
def test_to_a7_e13_jit_cache_key_is_compiler_versioned(monkeypatch):
    """TO-A7 (E.13): the pip JIT cache address is keyed by `COMPILER_VERSION`, so a pre-#493a
    artifact can never be adopted by a post-#493a runtime; a different version is a different key
    (paired: the same version is the same key)."""
    import pythscribe.decorators as dec

    a = dec.jit_cache_key_dir("ab" * 32, "none")
    assert dec.COMPILER_VERSION in a.parts, a
    monkeypatch.setattr(dec, "COMPILER_VERSION", "0.2.9-pre-493a")
    b = dec.jit_cache_key_dir("ab" * 32, "none")
    assert a != b and "0.2.9-pre-493a" in b.parts
    monkeypatch.undo()
    assert dec.jit_cache_key_dir("ab" * 32, "none") == a
