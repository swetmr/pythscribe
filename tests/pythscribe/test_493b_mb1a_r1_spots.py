"""#493b Mb1a review r1 (opus, 2026-10-30; `specs/23-09-26-lib-493b-array-numeric-repr/review/2026-10-30-opus-mb1a-r1.md`):
the SPOTs of every finding, through the SHIPPED `@wasm` server path (compile-on-first-call -> wasmtime ->
`ServerKernel.call`), with CPython + NumPy >= 2 as the oracle (the kernel's own body on copies of the arguments).
Every SPOT was RED on the reviewed tip (009acdde / ec9c17aa; `evidence/mb1a-r1-witnesses.md` quotes the probe
lines) and is GREEN after the fix; its paired mutant lives beside it (a Python-side mutant here where the
runtime owns the behaviour, the `cfg(test)` compiler mutants in `numrepr_np_controls.rs` otherwise).

  B1  `Np(float32)` vs `Np(int32|int64)` compares in float64 (`promote`, the ONE lane authority): `==`, `!=`,
      `<`, a chain, an if-expression, a `while` test. Witness: f32 16777216.0 vs int32 16777217 -> `==` False.
  B2  (user decision, plan §9) `cmp(NpAgree(int64|float64), Np(float32))` is REFUSED at compile time (the two
      views convert on different lanes), naming the fix `float(s)`; NC-B50 stays for the float64 partner (a
      value cell); the explicit forms are admitted and equal CPython.
  B3  `math.floor` / `math.ceil` of an `NpAgree(int64)`: exact within +-2^53 (CPython floors an int exactly),
      channel R past it (the NumPy view rounds through float); `math.floor(Np(int64))` keeps NumPy's rounding;
      `int(s)` / `abs(s)` stay exact (the audit of the other float-routed ops).
  B4  (user decision, plan §9) an Array kernel admits `numpy.ndarray` ONLY: `bytes`, `bytearray`, `array.array`,
      `memoryview` (of an ndarray too) and an exact ctypes array take the OD1(a) fallback -- CPython's Python-scalar
      value (300, never the uint8 44), `python_calls` +1 / `server_calls` +0, the ndarray still on the server lane.
      Paired mutant: `KINDS_1D` re-admitting `bytes` runs the kernel and returns 44 -> RED.
  S1  a Python `bool` index on an Array is a MASK in NumPy: `a[True]` and `a[n > 0] = 7` are refused at compile
      time (the fallback gives NumPy's `(1, n)` view / the every-element write); `a[int(flag)]` is admitted.
"""
from __future__ import annotations

import array as pyarray
import ctypes
import math

import pytest

from conftest import gate
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from pythscribe.build import BuildError, find_pyths
import pythscribe.runtime as rt
from pythscribe.runtime import wasmtime_available

np = pytest.importorskip("numpy")
gate(int(np.__version__.split(".")[0]) >= 2, "NumPy >= 2 (NEP 50) is a hard precondition of the element oracle")


@pytest.fixture(autouse=True)
def _jit_on(monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)


def _req():
    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(wasmtime_available(), "wasmtime-py required for the server path")


HEAD = "from __future__ import annotations\nimport math\nfrom pythscribe import wasm\n\n@wasm\n"


def _bind(import_source, src: str, tag: str, admitted: bool = True):
    from pythscribe import binding_of

    _req()
    m = import_source(HEAD + src, f"r1_{tag}")
    name = src.split("def ")[1].split("(")[0]
    fn = getattr(m, name)
    b = binding_of(fn)
    b.ensure_compiled()
    if admitted:
        assert b.mode == "server", f"{tag}: the kernel must be admitted ({b.mode}: {b.mode_reason} {b._jit_reason})"
    else:
        assert b.mode != "server", f"{tag}: the kernel must be REFUSED, got mode={b.mode}"
    return fn, b


def _reason(b) -> str:
    return (b.mode_reason or "") + " " + (b._jit_reason or "")


def _copy(a):
    if isinstance(a, np.ndarray):
        return a.copy()
    if isinstance(a, bytearray):
        return bytearray(a)
    if isinstance(a, pyarray.array):
        return pyarray.array(a.typecode, a)
    if isinstance(a, memoryview):
        return memoryview(_copy(a.obj))
    if isinstance(a, ctypes.Array):
        c = type(a)()
        ctypes.memmove(c, a, ctypes.sizeof(a))
        return c
    return a


def _py(fn, b, *args):
    """The oracle: the kernel's own Python body on COPIES of the arguments (CPython + NumPy >= 2 semantics)."""
    copies = [_copy(a) for a in args]
    try:
        return ("ok", b.run_python(*copies), copies)
    except Exception as e:  # noqa: BLE001 -- the exception CLASS is the oracle
        return ("exc", type(e), copies)


def _server(fn, b, *args):
    py0, sv0 = b.python_calls, b.server_calls
    try:
        out = ("ok", fn(*args))
    except Exception as e:  # noqa: BLE001
        out = ("exc", type(e), e)
    return out, (b.python_calls - py0, b.server_calls - sv0)


def _same(got, want) -> bool:
    """OD4(a): an element-derived return crosses as the Python scalar of the SAME kind and exact value."""
    if isinstance(want, np.generic):
        want = want.item()
    if isinstance(got, np.generic):
        got = got.item()
    if type(got) is not type(want):
        return False
    if isinstance(got, float):
        return (math.isnan(got) and math.isnan(want)) or (got == want and math.copysign(1, got) == math.copysign(1, want))
    return got == want


def _spot(import_source, src, tag, *args, writes=(), lane="server"):
    """Run on both lanes. `lane="server"`: the kernel ran (server +1, python +0) and equals the oracle in type,
    value, exception class and every written-back array. `lane="python"`: the OD1(a) fallback ran (python +1,
    server +0) and the value is CPython's."""
    fn, b = _bind(import_source, src, tag)
    want = _py(fn, b, *args)
    got, counts = _server(fn, b, *args)
    if lane == "server":
        assert counts[0] == 0, f"{tag}: the Python body must not run on the server lane: {counts}"
        if want[0] == "ok":
            assert counts == (0, 1), f"{tag}: the kernel must run on the server lane: {counts}"
    else:
        assert counts == (1, 0), f"{tag}: the OD1(a) fallback must run the CPython body: {counts}"
    if want[0] == "ok":
        assert got[0] == "ok", f"{tag}: oracle {want[1]!r}, shipped raised {got}"
        assert _same(got[1], want[1]), f"{tag}: shipped {got[1]!r} ({type(got[1]).__name__}) != CPython+NumPy {want[1]!r}"
    else:
        assert got[0] == "exc" and got[1] is want[1], f"{tag}: oracle raises {want[1].__name__}, shipped {got}"
    for i in writes:
        assert np.array_equal(args[i], want[2][i]) and args[i].dtype == want[2][i].dtype, f"{tag}: write-back {i} differs"
        assert args[i].tobytes() == want[2][i].tobytes(), f"{tag}: write-back {i} bits differ"
    return got


F32 = lambda *v: np.array(v, dtype=np.float32)  # noqa: E731
I32 = lambda *v: np.array(v, dtype=np.int32)  # noqa: E731
I64 = lambda *v: np.array(v, dtype=np.int64)  # noqa: E731
F64 = lambda *v: np.array(v, dtype=np.float64)  # noqa: E731
U8 = lambda *v: np.array(v, dtype=np.uint8)  # noqa: E731


# ------------------------------------------------------------------------------------------ B1: the compare lane
@pytest.mark.parametrize("tag,src,args", [
    ("eq_i32", "def b1(a: Array[float32, 1], b: Array[int32, 1]) -> bool:\n    return a[0] == b[0]\n", (F32(16777216.0), I32(16777217))),
    ("eq_i64", "def b1(a: Array[float32, 1], b: Array[int64, 1]) -> bool:\n    return a[0] == b[0]\n", (F32(16777216.0), I64(16777217))),
    ("ne", "def b1(a: Array[int32, 1], b: Array[float32, 1]) -> bool:\n    return a[0] != b[0]\n", (I32(16777217), F32(16777216.0))),
    ("lt", "def b1(a: Array[float32, 1], b: Array[int32, 1]) -> bool:\n    return a[0] < b[0]\n", (F32(16777216.0), I32(16777217))),
    ("ge", "def b1(a: Array[float32, 1], b: Array[int64, 1]) -> bool:\n    return a[0] >= b[0]\n", (F32(16777216.0), I64(16777217))),
    ("chain", "def b1(a: Array[float32, 1], b: Array[int32, 1]) -> bool:\n    return 0 < a[0] < b[0]\n", (F32(16777216.0), I32(16777217))),
    ("ifexpr", "def b1(a: Array[float32, 1], b: Array[int32, 1]) -> int:\n    return 1 if a[0] == b[0] else 0\n", (F32(16777216.0), I32(16777217))),
    ("while", "def b1(a: Array[float32, 1], b: Array[int32, 1]) -> int:\n    c = 0\n    while a[0] < b[0] and c < 3:\n        c = c + 1\n    return c\n", (F32(16777216.0), I32(16777217))),
    ("if_stmt", "def b1(a: Array[float32, 1], b: Array[int64, 1]) -> int:\n    if a[0] == b[0]:\n        return 1\n    return 0\n", (F32(16777216.0), I64(16777217))),
    # the float32 lane stays where NumPy has it (`Np(float32)` vs `Np(uint8)` / a weak scalar)
    ("f32_u8", "def b1(a: Array[float32, 1], b: Array[uint8, 1]) -> bool:\n    return a[0] < b[0]\n", (F32(3.5), U8(4))),
    ("f32_weakint", "def b1(a: Array[float32, 1]) -> bool:\n    return a[0] == 16777217\n", (F32(16777216.0),)),
    ("f32_weakfloat", "def b1(a: Array[float32, 1]) -> bool:\n    return a[0] == 0.1\n", (F32(0.1),)),
])
def test_b1_f32_vs_int_compare_runs_on_numpys_lane(import_source, tag, src, args):
    _spot(import_source, src, f"b1_{tag}", *args)


# -------------------------------------------------------------------- B2: agreement vs float32 is refused (NC-B50 kept)
ACC_CMP = ("def b2(a: Array[int64, 1], f: Array[{fd}, 1], n: int) -> bool:\n    s = 16777217\n"
           "    for i in range(n):\n        s = s + a[i]\n    return s == f[0]\n")
ACC_CMP_F = ("def b2f(a: Array[float64, 1], f: Array[{fd}, 1], t: float, n: int) -> bool:\n    s = t\n"
             "    for i in range(n):\n        s = s + a[i]\n    return s == f[0]\n")


def test_b2_agreement_vs_float32_compare_is_refused_naming_the_fix(import_source):
    for tag, src in [("i64", ACC_CMP.format(fd="float32")), ("f64", ACC_CMP_F.format(fd="float32"))]:
        fn, b = _bind(import_source, src, f"b2_{tag}", admitted=False)
        why = _reason(b)
        assert "float32" in why and "float(s)" in why, f"{tag}: the refusal names the lane and the fix: {why}"
        # the fallback is CPython's value on both dynamic paths (the reviewer's witness: True at n = 0, False at n = 1)
        if tag == "i64":
            assert bool(fn(I64(0), F32(16777216.0), 0)) is True
            assert bool(fn(I64(0), F32(16777216.0), 1)) is False
        else:
            assert bool(fn(F64(0.0), F32(0.1), 0.1, 0)) is True
            assert bool(fn(F64(0.0), F32(0.1), 0.1, 1)) is False


def test_b2_nc_b50_float64_partner_is_a_value_cell(import_source):
    # `cmp(NpAgree(int64), Np(float64))`: both views convert through float64 (the (d) guard owns 2^53)
    src = ACC_CMP.format(fd="float64")
    _spot(import_source, src, "b50_n0", I64(0), F64(16777217.0), 0)
    _spot(import_source, src, "b50_n1", I64(0), F64(16777217.0), 1)
    _spot(import_source, src, "b50_ne", I64(1), F64(16777217.0), 1)
    srcf = ACC_CMP_F.format(fd="float64")
    _spot(import_source, srcf, "b50f", F64(0.0), F64(0.1), 0.1, 1)


def test_b2_explicit_lane_forms_are_admitted_and_equal_cpython(import_source):
    # `float(s) == f[0]`: both views a Python float, compared in float32 (NEP 50 weak float vs np.float32)
    src = ("def b2x(a: Array[int64, 1], f: Array[float32, 1], n: int) -> bool:\n    s = 16777217\n"
           "    for i in range(n):\n        s = s + a[i]\n    return float(s) == f[0]\n")
    _spot(import_source, src, "b2x_n0", I64(0), F32(16777216.0), 0)
    _spot(import_source, src, "b2x_n1", I64(0), F32(16777216.0), 1)
    # `s == float(f[0])`: a weak float partner on both views (the (d) guard at 2^53)
    src2 = ("def b2y(a: Array[int64, 1], f: Array[float32, 1], n: int) -> bool:\n    s = 16777217\n"
            "    for i in range(n):\n        s = s + a[i]\n    return s == float(f[0])\n")
    _spot(import_source, src2, "b2y_n0", I64(0), F32(16777216.0), 0)
    _spot(import_source, src2, "b2y_n1", I64(0), F32(16777216.0), 1)


# ------------------------------------------------------------------------- B3: floor/ceil of an agreement int
ACC_MATH = ("def b3(a: Array[int64, 1], n: int, m: int) -> int:\n    s = n\n    for i in range(m):\n"
            "        s = s + a[i]\n    return {expr}\n")


@pytest.mark.parametrize("expr", ["math.floor(s)", "math.ceil(s)", "int(s)", "abs(s)"])
def test_b3_agreement_int_math_is_exact_in_range(import_source, expr):
    src = ACC_MATH.format(expr=expr)
    _spot(import_source, src, f"b3_{expr[:4]}_a", I64(0), 7, 0)
    _spot(import_source, src, f"b3_{expr[:4]}_b", I64(-5), 2, 1)
    _spot(import_source, src, f"b3_{expr[:4]}_c", I64(0), 2**53, 0)
    # `int(s)` / `abs(s)` are exact past 2^53 on both views (identity on the i64): a value row
    if expr in ("int(s)", "abs(s)"):
        _spot(import_source, src, f"b3_{expr[:4]}_big", I64(0), 2**53 + 1, 0)
        _spot(import_source, src, f"b3_{expr[:4]}_bign", I64(2**53 + 1), 0, 1)


@pytest.mark.parametrize("fname", ["floor", "ceil"])
def test_b3_agreement_floor_ceil_past_2p53_is_channel_r(import_source, fname):
    src = ACC_MATH.format(expr=f"math.{fname}(s)")
    fn, b = _bind(import_source, src, f"b3r_{fname}")
    # the Python view: CPython 9007199254740993 (exact); the reviewer's witness returned 9007199254740992
    assert b.run_python(I64(0), 2**53 + 1, 0) == 2**53 + 1
    got, counts = _server(fn, b, I64(0), 2**53 + 1, 0)
    assert got[0] == "exc" and got[1] is rt.WasmRefused and "agree-refuse" in str(got[2]), got
    got, _ = _server(fn, b, I64(2**53 + 1), 0, 1)
    assert got[0] == "exc" and got[1] is rt.WasmRefused, got
    got, _ = _server(fn, b, I64(0), -(2**53) - 1, 0)
    assert got[0] == "exc" and got[1] is rt.WasmRefused, got


def test_b3_numpy_view_floor_keeps_numpys_rounding(import_source):
    # `math.floor(np.int64(2**53 + 1))` is 9007199254740992 (np.int64 has no __floor__): the pure Np row
    _spot(import_source, "def b3n(a: Array[int64, 1]) -> int:\n    return math.floor(a[0])\n", "b3n", I64(2**53 + 1))
    _spot(import_source, "def b3c(a: Array[int64, 1]) -> int:\n    return math.ceil(a[0])\n", "b3c", I64(-(2**53) - 1))
    _spot(import_source, "def b3f(a: Array[float64, 1]) -> int:\n    return math.floor(a[0])\n", "b3f", F64(2.7))


# ------------------------------------------------------------------ B4: an Array kernel admits numpy.ndarray ONLY
W28 = "def b4(a: Array[uint8, 1]) -> int:\n    return a[0] + a[1]\n"
I32MUL = "def b4m(a: Array[int32, 1]) -> int:\n    return a[0] * a[1]\n"
F32ADD = "def b4f(a: Array[float32, 1]) -> float:\n    return a[0] + 0.1\n"
F32CMP = "def b4c(a: Array[float32, 1]) -> bool:\n    return a[0] == 0.1\n"
U8STORE = "def b4s(a: Array[uint8, 1]) -> int:\n    a[0] = a[1] + a[1]\n    return 0\n"


def _containers_u8():
    return {
        "bytes": lambda: bytes([200, 100]),
        "bytearray": lambda: bytearray([200, 100]),
        "array": lambda: pyarray.array("B", [200, 100]),
        "memoryview": lambda: memoryview(np.array([200, 100], dtype=np.uint8)),
        "ctypes": lambda: (ctypes.c_uint8 * 2)(200, 100),
    }


@pytest.mark.parametrize("kind", sorted(_containers_u8()))
def test_b4_non_ndarray_u8_container_takes_the_cpython_fallback(import_source, kind):
    fn, b = _bind(import_source, W28, f"b4_{kind}")
    a = _containers_u8()[kind]()
    assert rt.container_kind(a, 1, "uint8") == kind
    got, counts = _server(fn, b, a)
    assert counts == (1, 0), f"{kind}: the OD1(a) fallback runs the CPython body: {counts}"
    assert got == ("ok", 300), f"{kind}: CPython's Python-int sum, never the uint8 wrap: {got}"
    # the ndarray stays on the server lane with NumPy's wrap
    got, counts = _server(fn, b, U8(200, 100))
    assert got == ("ok", 44) and counts == (0, 1)


def test_b4_non_ndarray_containers_other_dtypes_equal_cpython(import_source):
    _spot(import_source, I32MUL, "b4m_arr", pyarray.array("i", [70000, 70000]), lane="python")
    _spot(import_source, I32MUL, "b4m_ct", (ctypes.c_int32 * 2)(70000, 70000), lane="python")
    _spot(import_source, I32MUL, "b4m_nd", I32(70000, 70000))
    _spot(import_source, F32ADD, "b4f_arr", pyarray.array("f", [0.2]), lane="python")
    _spot(import_source, F32ADD, "b4f_ct", (ctypes.c_float * 1)(0.2), lane="python")
    _spot(import_source, F32ADD, "b4f_mv", memoryview(F32(0.2)), lane="python")
    _spot(import_source, F32ADD, "b4f_nd", F32(0.2))
    _spot(import_source, F32CMP, "b4c_arr", pyarray.array("f", [0.1]), lane="python")
    _spot(import_source, F32CMP, "b4c_nd", F32(0.1))
    # a store into a bytearray: CPython raises on the out-of-range Python int (200 + 200 = 400), the fallback too
    fn, b = _bind(import_source, U8STORE, "b4s")
    ba = bytearray([0, 200])
    got, counts = _server(fn, b, ba)
    assert counts == (1, 0) and got[0] == "exc" and got[1] is ValueError, got
    assert ba == bytearray([0, 200]), "nothing written"
    # a 2-D memoryview / ctypes array: the same fallback (D.28 under T already excluded them; now by kind)
    src2 = "def b4t(a: Array[int32, 2]) -> int:\n    return a[1, 2] * a[1, 2]\n"
    fn2, b2 = _bind(import_source, src2, "b4t")
    nd = np.array([[1, 2, 3], [4, 5, 70000]], dtype=np.int32)
    got, counts = _server(fn2, b2, nd)
    assert got == ("ok", 70000 * 70000 - 2**32) and counts == (0, 1), "int32 wrap on the ndarray"
    got, counts = _server(fn2, b2, memoryview(nd))
    assert got == ("ok", 70000 * 70000) and counts == (1, 0), "the Python-int product on the memoryview"


def test_b4_admission_authority_names_the_kind_and_the_glue_is_typedarray_exact():
    why = rt.array_container_admitted(bytes([1, 2]), 1, "uint8")
    assert why and "bytes" in why and "numpy.ndarray" in why and "the CPython body runs instead" in why
    assert rt.array_container_admitted(np.zeros(2, dtype=np.uint8), 1, "uint8") is None
    assert rt.array_container_admitted(memoryview(np.zeros((2, 2), dtype=np.int32)), 2, "int32")
    assert rt.KINDS_1D == frozenset({"ndarray"}) and set(rt.FORMS_2D) == {"ndarray"}
    # the js+wasm glue has the same contract by construction: a 1-D row must be a TypedArray of EXACTLY the
    # compiled dtype (`__arrRowOk`: constructor + BYTES_PER_ELEMENT), never a plain Array / DataView / other view
    from pathlib import Path

    bridge = (Path(rt.__file__).resolve().parents[2] / "crates" / "pyths_codegen_wasm" / "src" / "bridge.rs").read_text(encoding="utf-8")
    assert "row.constructor === d.ctor && row.BYTES_PER_ELEMENT === d.esize" in bridge


def test_b4_mutant_readmitting_bytes_is_red(import_source, monkeypatch):
    """The paired control: `KINDS_1D` with `bytes` re-admitted (the shipped state before r1) runs the kernel on
    the raw buffer and returns the uint8 wrap 44 where CPython answers 300 -- RED."""
    fn, b = _bind(import_source, W28, "b4mut")
    monkeypatch.setattr(rt, "KINDS_1D", frozenset({"ndarray", "bytes"}))
    got, counts = _server(fn, b, bytes([200, 100]))
    assert counts == (0, 1) and got == ("ok", 44), f"the mutant computes NumPy semantics on a bytes object: {got} {counts}"
    monkeypatch.undo()
    got, counts = _server(fn, b, bytes([200, 100]))
    assert counts == (1, 0) and got == ("ok", 300)


# ------------------------------------------------------------------------------- S1: a Python bool index is a mask
def test_s1_python_bool_index_on_an_array_is_refused_both_forms(import_source):
    fn, b = _bind(import_source, "def s1(a: Array[int64, 1]) -> int:\n    return a[True]\n", "s1_load", admitted=False)
    assert "MASK" in _reason(b) and "int(flag)" in _reason(b), _reason(b)
    fn2, b2 = _bind(import_source, "def s1s(a: Array[int64, 1], n: int) -> int:\n    a[n > 0] = 7\n    return 0\n", "s1_store", admitted=False)
    assert "MASK" in _reason(b2), _reason(b2)
    # the fallback is NumPy's every-element write (never the index-1 write the lowering would have done)
    a = I64(10, 20, 30)
    assert fn2(a, 5) == 0 and a.tolist() == [7, 7, 7]
    # the exact lane: `a[int(n > 0)]` is admitted and equals NumPy's element 1
    _spot(import_source, "def s1i(a: Array[int64, 1], n: int) -> int:\n    return a[int(n > 0)]\n", "s1_int", I64(10, 20, 30), 5)
    # a list keeps CPython's `lst[True]` (= `lst[1]`): the Array lane is not the list lane
    _spot(import_source, "def s1l(xs: list[int]) -> int:\n    return xs[True]\n", "s1_list", [10, 20, 30])
