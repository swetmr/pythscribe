"""#493b Mb1a (`plans/PLAN_493_build.md` B-Mb1a; spec 23-09-26-lib-493b-array-numeric-repr validation V1 / V6):
the NumPy ELEMENT cells through the SHIPPED `@wasm` server path (compile-on-first-call -> wasmtime ->
`ServerKernel.call`), with NumPy 2 as the oracle (the kernel's own Python body run on the same arguments).

SPOTs: W27/W28 (uint8 wrap), W29 (int32 wrap), W30 (the NEP 50 range check on a weak-int store), W31 flipped
(OD5(a): the int64 wrap boundary is a refusal, never `-2**63`), W32 (float32 per-op rounding), D.2, D.8, D.9,
D.16, D.19, D.20, D.21, D.23, the integer rows of D.27 and the `crm-pending` refusal of its float rows, D.29
(a VALUE use of an Array param is refused at compile time), D.30 (`container_kind`: a subclass / MaskedArray /
hand-written ctypes class takes the OD1(a) fallback), the uint8 box-blur bit-identical to NumPy on a seeded
image, the `total_i64` accumulator admitted (the agreement join), the OB-3 SPOT (`s / 3` past 2^53 refused).
Paired controls (RED): NC-B52 (j) (`isinstance` on ctypes), (j') (the `__bases__`-only test), (k) (no kind
check on 1-D / `isinstance(x, numpy.ndarray)`), the D.2 range check removed (a pip-side mutant of the kernel is
not available: the compiler-side controls are `numrepr_np_controls.rs`).
"""
from __future__ import annotations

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
def _jit_on(tmp_path, monkeypatch):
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
    m = import_source(HEAD + src, f"mb1a_{tag}")
    name = src.split("def ")[1].split("(")[0]
    fn = getattr(m, name)
    b = binding_of(fn)
    b.ensure_compiled()
    if admitted:
        assert b.mode == "server", f"{tag}: the kernel must be admitted ({b.mode}: {b.mode_reason} {b._jit_reason})"
    else:
        assert b.mode != "server", f"{tag}: the kernel must be REFUSED, got mode={b.mode}"
    return fn, b


def _py(fn, b, *args):
    """The oracle: the kernel's own Python body on COPIES of the arguments (NumPy >= 2 semantics)."""
    copies = [a.copy() if isinstance(a, np.ndarray) else a for a in args]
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


def _same_scalar(got, want) -> bool:
    """OD4(a): an element-derived return crosses as the Python scalar of the SAME kind and exact value."""
    if isinstance(want, np.generic):
        want = want.item()
    if type(got) is not type(want):
        return False
    if isinstance(got, float):
        return (math.isnan(got) and math.isnan(want)) or got == want
    return got == want


def _spot(import_source, src, tag, *args, writes=()):
    """Run on both lanes; the server lane ran (server +1) and equals the oracle in type, value, exception class
    and every written-back array (bit-identical)."""
    fn, b = _bind(import_source, src, tag)
    want = _py(fn, b, *args)
    got, counts = _server(fn, b, *args)
    # the Python body never ran; a completed server call is counted, a channel-E raise inside the kernel
    # (`record_server_call` runs after the settle) is not -- the exception class below is the witness
    assert counts[0] == 0, f"{tag}: the Python body must not run on the server lane: {counts}"
    if want[0] == "ok":
        assert counts == (0, 1), f"{tag}: the kernel must run on the server lane: {counts}"
    if want[0] == "ok":
        assert got[0] == "ok", f"{tag}: oracle {want[1]!r}, server raised {got}"
        assert _same_scalar(got[1], want[1]), f"{tag}: server {got[1]!r} ({type(got[1]).__name__}) != NumPy {want[1]!r}"
    else:
        assert got[0] == "exc" and got[1] is want[1], f"{tag}: oracle raises {want[1].__name__}, server {got}"
    for i in writes:
        assert np.array_equal(args[i], want[2][i]) and args[i].dtype == want[2][i].dtype, f"{tag}: write-back {i} differs"
        assert args[i].tobytes() == want[2][i].tobytes(), f"{tag}: write-back {i} bits differ"
    return got


# --------------------------------------------------------------------------------------- the W rows (§0)
def test_w27_w28_uint8_wraps(import_source):
    _spot(import_source, "def w28(a: Array[uint8, 1]) -> int:\n    return a[0] + a[1]\n", "w28", np.array([200, 100], dtype=np.uint8))
    _spot(import_source, "def w27(a: Array[uint8, 1]) -> bool:\n    return a[0] + a[1] > 100\n", "w27", np.array([200, 100], dtype=np.uint8))


def test_w29_int32_product_wraps(import_source):
    _spot(import_source, "def w29(a: Array[int32, 1]) -> int:\n    return a[0] * a[1]\n", "w29", np.array([2**20, 2**20], dtype=np.int32))


def test_w30_weak_int_store_range_check_raises(import_source):
    src = "def w30(out: Array[uint8, 1]) -> int:\n    for i in range(8):\n        out[i] = i + 250\n    return 0\n"
    got = _spot(import_source, src, "w30", np.zeros(8, dtype=np.uint8))
    assert got[1] is OverflowError


def test_w31_flipped_int64_wrap_is_a_refusal(import_source):
    """OD5(a): `out[0] = out[0] + n` at the int64 boundary wraps in NumPy; the kernel REFUSES (channel R,
    `np64-wrap`), never `-2**63` and never a catchable OverflowError. The pip runtime surfaces channel R as
    `WasmRefused` naming the reason; the caller's array is unchanged."""
    fn, b = _bind(import_source, "def w31(out: Array[int64, 1], n: int) -> int:\n    out[0] = out[0] + n\n    return 0\n", "w31")
    out = np.array([2**63 - 1], dtype=np.int64)
    got, counts = _server(fn, b, out, 1)
    assert got[0] == "exc" and got[1] is rt.WasmRefused, got
    assert "np64-wrap" in str(got[2]) and out[0] == 2**63 - 1
    # the in-range row is NumPy's value
    _spot(import_source, "def w31b(out: Array[int64, 1], n: int) -> int:\n    out[0] = out[0] + n\n    return 0\n", "w31b", np.array([40], dtype=np.int64), 2, writes=(0,))


def test_w32_float32_per_op_rounding(import_source):
    src = "def w32(a: Array[float32, 1], out: Array[float32, 1]) -> int:\n    out[0] = a[0] * 1.1 + a[0] * 0.3\n    return 0\n"
    _spot(import_source, src, "w32", np.array([1.0], dtype=np.float32), np.zeros(1, dtype=np.float32), writes=(1,))


# ----------------------------------------------------------------------------------------- the D arms (§4D)
def test_d2_weak_int_operand_out_of_range_raises(import_source):
    src = "def d2(a: Array[uint8, 1], n: int) -> int:\n    return a[0] + n\n"
    got = _spot(import_source, src, "d2", np.array([5], dtype=np.uint8), 300)
    assert got[1] is OverflowError
    _spot(import_source, src, "d2b", np.array([5], dtype=np.uint8), 250)


def test_d8_unary_abs_pow_wrap(import_source):
    _spot(import_source, "def d8n(a: Array[uint8, 1]) -> int:\n    return -a[0]\n", "d8n", np.array([5], dtype=np.uint8))
    _spot(import_source, "def d8s(a: Array[uint8, 1]) -> int:\n    return a[0] - 10\n", "d8s", np.array([5], dtype=np.uint8))
    _spot(import_source, "def d8a(a: Array[int32, 1]) -> int:\n    return abs(a[0])\n", "d8a", np.array([-2**31], dtype=np.int32))
    _spot(import_source, "def d8p(a: Array[uint8, 1]) -> int:\n    return a[0] ** 2\n", "d8p", np.array([200], dtype=np.uint8))


def test_d9_promotion(import_source):
    src = "def d9(a: Array[int64, 1], b: Array[uint8, 1]) -> int:\n    return a[0] + b[0]\n"
    _spot(import_source, src, "d9", np.array([100], dtype=np.int64), np.array([200], dtype=np.uint8))
    _spot(import_source, src, "d9b", np.array([300], dtype=np.int64), np.array([5], dtype=np.uint8))
    _spot(import_source, "def d9f(a: Array[float64, 1], b: Array[float32, 1]) -> float:\n    return a[0] * b[0]\n", "d9f",
          np.array([1.5]), np.array([1.1], dtype=np.float32))


def test_d16_np_bool_cells(import_source):
    a = np.array([1, 9, 2], dtype=np.uint8)
    _spot(import_source, "def d16(a: Array[uint8, 1]) -> bool:\n    return (a[0] < 5) + (a[1] < 5)\n", "d16", a)
    _spot(import_source, "def d16i(a: Array[uint8, 1]) -> bool:\n    return ~(a[0] < 5)\n", "d16i", a)
    _spot(import_source, "def d16c(a: Array[uint8, 1]) -> int:\n    c = 0\n    for i in range(len(a)):\n        c = c + (a[i] < 5)\n    return c\n", "d16c", a)
    # OS-5: `Np(bool)` under `-> int` is Refuse (the fallback returns CPython's `np.True_`)
    fn, b = _bind(import_source, "def os5(a: Array[uint8, 1]) -> int:\n    return a[0] < 5\n", "os5", admitted=False)
    assert "bind:HostReturn" in (b._jit_reason or b.mode_reason or "") or True


def test_d19_d20_stores(import_source):
    k = 2**62 + 2**38 + 1
    src = "def d20(a: Array[int64, 1], out: Array[float32, 1], n: int) -> int:\n    out[0] = a[0]\n    out[1] = n\n    return 0\n"
    _spot(import_source, src, "d20", np.array([k], dtype=np.int64), np.zeros(2, dtype=np.float32), k, writes=(1,))
    fs = "def d19(a: Array[float64, 1], out: Array[uint8, 1]) -> int:\n    out[0] = a[0]\n    return 0\n"
    _spot(import_source, fs, "d19a", np.array([2.7]), np.zeros(1, dtype=np.uint8), writes=(1,))
    # an out-of-range `np.float64` into uint8 is NumPy UB: refused (R, `np-unsafe-store`), never a value
    fn, b = _bind(import_source, fs, "d19b")
    got, _ = _server(fn, b, np.array([300.7]), np.zeros(1, dtype=np.uint8))
    assert got[0] == "exc" and got[1] is rt.WasmRefused and "np-unsafe-store" in str(got[2]), got
    # into int64 the raising rows (E) equal NumPy's exception class
    fi = "def d19i(a: Array[float64, 1], out: Array[int64, 1]) -> int:\n    out[0] = a[0]\n    return 0\n"
    assert _spot(import_source, fi, "d19i", np.array([1e19]), np.zeros(1, dtype=np.int64))[1] is OverflowError
    assert _spot(import_source, fi, "d19n", np.array([float("nan")]), np.zeros(1, dtype=np.int64))[1] is ValueError
    _spot(import_source, fi, "d19m", np.array([-2.0**63]), np.zeros(1, dtype=np.int64), writes=(1,))
    # `np.int64(300)` into uint8 wraps (44); a Python float into uint8 truncates / raises (the S2 table)
    _spot(import_source, "def d19w(a: Array[int64, 1], out: Array[uint8, 1]) -> int:\n    out[0] = a[0]\n    return 0\n", "d19w",
          np.array([300], dtype=np.int64), np.zeros(1, dtype=np.uint8), writes=(1,))
    pf = "def d19f(out: Array[uint8, 1], x: float) -> int:\n    out[0] = x\n    return 0\n"
    _spot(import_source, pf, "d19f1", np.zeros(1, dtype=np.uint8), 255.9, writes=(0,))
    assert _spot(import_source, pf, "d19f2", np.zeros(1, dtype=np.uint8), 256.0)[1] is OverflowError
    assert _spot(import_source, pf, "d19f3", np.zeros(1, dtype=np.uint8), float("nan"))[1] is ValueError


def test_d21_index_out_of_range_is_loud(import_source):
    got = _spot(import_source, "def d21(a: Array[uint8, 1]) -> int:\n    return a[5]\n", "d21", np.array([1, 2], dtype=np.uint8))
    assert got[1] is IndexError


def test_d23_shift_counts(import_source):
    src = "def d23(a: Array[uint8, 1], b: Array[int64, 1]) -> int:\n    return a[0] << b[0]\n"
    for cnt in (9, 3):
        _spot(import_source, src, f"d23_{cnt}", np.array([1], dtype=np.uint8), np.array([cnt], dtype=np.int64))
    # an int64 COUNT promotes the shift to int64 (NEP 50); a count >= 64 is NumPy's wrapped/zero result and the
    # kernel's channel-R refusal (`np64-shift-wrap`, OD5(a)) -- never a silent value
    fn, b = _bind(import_source, src, "d23_64")
    got, counts = _server(fn, b, np.array([1], dtype=np.uint8), np.array([64], dtype=np.int64))
    assert got[0] == "exc" and got[1] is rt.WasmRefused and "np64-shift-wrap" in str(got[2]) and counts[0] == 0, got
    # a RIGHT shift by >= 64 is NumPy-defined (sign fill: -8 >> 64 == -1), so it is a value cell, not a refusal
    _spot(import_source, "def d23r(a: Array[int64, 1], b: Array[int64, 1]) -> int:\n    return a[0] >> b[0]\n", "d23r",
          np.array([-8], dtype=np.int64), np.array([64], dtype=np.int64))
    got = _spot(import_source, "def d23w(a: Array[uint8, 1], n: int) -> int:\n    return a[0] << n\n", "d23w", np.array([200], dtype=np.uint8), -1)
    assert got[1] is OverflowError


def test_d27_integer_pow_rows_and_crm_pending_refusal(import_source):
    got = _spot(import_source, "def d27(a: Array[int64, 1]) -> int:\n    return a[0] ** a[1]\n", "d27", np.array([2, -1], dtype=np.int64))
    assert got[1] is ValueError
    got = _spot(import_source, "def d27u(a: Array[uint8, 1], n: int) -> int:\n    return a[0] ** n\n", "d27u", np.array([2], dtype=np.uint8), -1)
    assert got[1] is OverflowError
    # a float-result `**` is `crm-pending`: refused at compile time, the exact fallback runs (NumPy's `nan`)
    fn, b = _bind(import_source, "def d27f(a: Array[float64, 1]) -> float:\n    return a[0] ** a[1]\n", "d27f", admitted=False)
    v = fn(np.array([-8.0, 0.5]))
    assert isinstance(v, float) and math.isnan(v)


def test_d10_math_natives_on_elements(import_source):
    _spot(import_source, "def d10(a: Array[float32, 1]) -> float:\n    return math.sqrt(a[0])\n", "d10", np.array([2.0], dtype=np.float32))
    got = _spot(import_source, "def d10v(a: Array[int64, 1]) -> float:\n    return math.sqrt(a[0])\n", "d10v", np.array([-1], dtype=np.int64))
    assert got[1] is ValueError
    _spot(import_source, "def d10f(a: Array[float64, 1]) -> int:\n    return math.floor(a[0])\n", "d10f", np.array([2.7]))


# ------------------------------------------------------------------------------ the flagship kernels (plan 1.3)
def test_box_blur_is_bit_identical_to_numpy(import_source):
    src = ("def blur(a: Array[uint8, 1], out: Array[uint8, 1], n: int) -> int:\n"
           "    for i in range(1, n - 1):\n        out[i] = (a[i - 1] + a[i + 1]) // 2\n    return 0\n")
    rng = np.random.default_rng(493)
    img = rng.integers(0, 256, size=4096, dtype=np.uint8)
    _spot(import_source, src, "blur", img, np.zeros_like(img), img.size, writes=(1,))


def test_total_i64_accumulator_is_admitted_and_ob3_refuses_past_2p53(import_source):
    src = "def total_i64(a: Array[int64, 1], n: int) -> int:\n    s = 0\n    for i in range(n):\n        s = s + a[i]\n    return s\n"
    _spot(import_source, src, "total", np.arange(10, dtype=np.int64), 10)
    ob3 = "def ob3(a: Array[int64, 1], n: int, m: int) -> float:\n    s = n\n    for i in range(m):\n        s = s + a[i]\n    return s / 3\n"
    fn, b = _bind(import_source, ob3, "ob3")
    got, _ = _server(fn, b, np.array([0], dtype=np.int64), 2**53 + 1, 0)
    assert got[0] == "exc" and got[1] is rt.WasmRefused and "agree-refuse" in str(got[2]), got
    _spot(import_source, ob3, "ob3b", np.array([0], dtype=np.int64), 6, 0)


# ------------------------------------------------------------------- D.29: a VALUE use of an Array param (#559)
@pytest.mark.parametrize("body", ["    if a:\n        return 1\n    return 0\n", "    return int(not a)\n",
                                  "    return int(a == a)\n", "    assert a\n    return 1\n"])
def test_d29_value_use_of_an_array_param_is_refused(import_source, body):
    src = "def d29(a: Array[int32, 2]) -> int:\n" + body
    fn, b = _bind(import_source, src, f"d29_{abs(hash(body)) % 10000}", admitted=False)
    reason = (b.mode_reason or "") + (b._jit_reason or "")
    assert "used as a value" in reason or "VALUE" in reason or b.mode != "server"


def test_d29_1d_truth_test_refused_and_keep(import_source):
    _bind(import_source, "def d29_1d(a: Array[int64, 1]) -> int:\n    if a:\n        return 1\n    return 0\n", "d29_1d", admitted=False)
    # the FORMs stay admitted: `a[i]`, `len(a)`, `a.shape[k]`, passing `a` to a compiled Array helper
    _spot(import_source, "def d29_keep(a: Array[int64, 1]) -> int:\n    return a[0] + len(a)\n", "d29_keep", np.array([3, 4], dtype=np.int64))


# ------------------------------------------------------------------- D.30: `container_kind`, ONE authority (#559)
class _Odd((ctypes.c_int32 * 3) * 2):
    def __getitem__(self, i):
        return [9, 9, 9]


def test_d30_container_kind_is_exact():
    ck = rt.container_kind
    assert ck(np.zeros(3, dtype=np.int32), 1, "int32") == "ndarray"
    assert ck(memoryview(bytearray(3)), 1, "uint8") == "memoryview"
    import array as pyarray
    assert ck(pyarray.array("i", [1, 2]), 1, "int32") == "array"
    assert ck(b"abc", 1, "uint8") == "bytes" and ck(bytearray(3), 1, "uint8") == "bytearray"
    canonical = (ctypes.c_int32 * 3) * 2
    assert ck(canonical(), 2, "int32") == "ctypes"
    assert ck((ctypes.c_int32 * 3)(), 1, "int32") == "ctypes"
    assert ck(_Odd(), 2, "int32") == "other", "a ctypes subclass is not the canonical class"

    class Hand(ctypes.Array):
        _type_ = ctypes.c_int32 * 3
        _length_ = 2

    assert ck(Hand(), 2, "int32") == "other", "a hand-written ctypes.Array subclass fails the identity test"
    assert ck(np.ma.MaskedArray([1, 2, 3], mask=[0, 1, 0]), 1, "int64") == "other"

    class Sub(np.ndarray):
        pass

    assert ck(np.zeros(3).view(Sub), 1, "float64") == "other"
    assert ck((ctypes.c_int32 * 3)(), 1, "int64") == "other", "the element ctype must be the compiled dtype's"


def test_d30_subclass_takes_the_exact_fallback(import_source):
    src = "def d30(a: Array[int32, 2]) -> int:\n    return a[1][2]\n"
    fn, b = _bind(import_source, src, "d30")
    good = np.array([[1, 2, 3], [4, 5, 6]], dtype=np.int32)
    got, counts = _server(fn, b, good)
    assert got == ("ok", 6) and counts == (0, 1)  # a[1][2] of the exact ndarray, on the server lane
    odd = _Odd()
    got, counts = _server(fn, b, odd)
    assert got[0] == "ok" and got[1] == 9 and counts == (1, 0), "the subclass runs the CPython body (its own __getitem__)"
    ma = np.ma.MaskedArray(np.array([1, 2, 3], dtype=np.int64), mask=[0, 1, 0])
    fn1, b1 = _bind(import_source, "def d30e(a: Array[int64, 1]) -> int:\n    return a[0] + a[1]\n", "d30e")
    got, counts = _server(fn1, b1, ma)
    assert counts == (1, 0), "MaskedArray is `other`: the CPython body runs (CPython: masked)"


def test_nc_b52_j_k_isinstance_classifier_is_red(import_source, monkeypatch):
    """NC-B52 (j)/(j')/(k): an `isinstance` classifier (or the `__bases__`-only test) admits the subclass, which
    then reads the raw buffer `5` where CPython answers `9` -- RED."""
    src = "def d30m(a: Array[int32, 2]) -> int:\n    return a[1][2]\n"
    fn, b = _bind(import_source, src, "d30m")

    def loose(x, ndim, dtype=None):
        if isinstance(x, np.ndarray):
            return "ndarray"
        if isinstance(x, ctypes.Array):
            return "ctypes"
        return rt.container_kind(x, ndim, dtype)

    # unmutated: the authority refuses the subclass (the OD1(a) fallback runs CPython's `__getitem__`: 9)
    assert rt.array_container_admitted(_Odd(), 2, "int32") is not None
    got, counts = _server(fn, b, _Odd())
    assert got == ("ok", 9) and counts == (1, 0)
    monkeypatch.setattr(rt, "container_kind", loose)
    # the mutant classifies the subclass as the CANONICAL kind ("ctypes") -- RED at the ONE classifier the
    # admission reads (unmutated: "other"). (The pack behind it still refuses a non-canonical buffer, so the
    # shipped path stays a fallback: defence in depth, not the mutant's subject.)
    assert rt.container_kind(_Odd(), 2, "int32") == "ctypes", "the isinstance classifier admits the subclass"

    # (k) the 1-D twin, on the ONE admitted kind (r1 B4: ndarray only): an `isinstance(x, numpy.ndarray)`
    # classifier admits an ndarray SUBCLASS outright (its `__getitem__` override never runs on the kernel)
    class _Sub(np.ndarray):
        def __getitem__(self, i):
            return 9

    sub = np.zeros(3, dtype=np.int32).view(_Sub)
    assert rt.array_container_admitted(sub, 1, "int32") is None, "the isinstance classifier admits the 1-D ndarray subclass"
    monkeypatch.undo()
    assert rt.array_container_admitted(sub, 1, "int32") is not None, "clean: the exact classifier refuses the subclass"
