"""#493b Mb1a review r3 (codex, 2026-10-30; `specs/23-09-26-lib-493b-array-numeric-repr/review/2026-10-30-codex-mb1a-r3.md`):
the SPOTs of every finding and of the siblings of its class, through the SHIPPED paths, with CPython + NumPy >= 2 as the
oracle (the kernel's own body on copies of the arguments; write-backs byte for byte on the value AND the exception
path). Every SPOT was RED on the reviewed tip (1e688a7f; `evidence/mb1a-r3-witnesses.md` quotes the probe lines) and is
GREEN after the root fix; the paired `cfg(test)` compiler mutants live in `numrepr_np_controls.rs` (`r3_*`).

  B1  (module route) BOTH operands of an element cell are evaluated before EITHER operand's conversion check
      (`emit_np_operand_pair`, the evaluation-order authority): `n + bump(a, out)` with `n = 300` against uint8 raises
      the NEP 50 OverflowError WITH `out = [7]` (the pre-r3 kernel raised first: `out = [0]`), on every arithmetic arm,
      `**`, builtin `pow` and a nested left; `n + a[5]` raises IndexError (the right operand first), never OverflowError.
  S2  (module route) the return-repr worklist keeps an EMPTY join pending: `f -> g -> f` with a base case in `g` is the
      element repr in BOTH definition orders (`k = f(a, 3) / 3` at 2^53 + 1 is the NumPy float64 division, never
      `agreeRefuse`; the uint8 twin wraps to 194 in both orders); a base-case-free cycle is refused module-wide.
  S3  `a[0] % -1` at i64Min is 0 (CPython and NumPy), the element, elem-elem and agreement forms; `//` stays R.
  S4  `a[0] << n` with a zero left operand and `n >= 64` is 0; `1 << 64`, `0 << -1` stay R; `>>` and int32 unchanged.
"""
from __future__ import annotations

import math

import pytest

from _dev_tree import dev_only
from conftest import gate
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from pythscribe.build import BuildError, build_kernel, find_pyths
import pythscribe.runtime as rt
from pythscribe.runtime import ServerKernel, WasmRefused, wasmtime_available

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


U8 = lambda *v: np.array(v, dtype=np.uint8)  # noqa: E731
I32 = lambda *v: np.array(v, dtype=np.int32)  # noqa: E731
I64 = lambda *v: np.array(v, dtype=np.int64)  # noqa: E731
F64 = lambda *v: np.array(v, dtype=np.float64)  # noqa: E731


def _copy(a):
    return a.copy() if isinstance(a, np.ndarray) else a


# ------------------------------------------------------------------------------------------- the single-module route
def _module(tmp_path, src: str, name: str):
    _req()
    module = "import math\n\n" + src
    d = tmp_path / name
    d.mkdir()
    ps = d / "p.ps"
    ps.write_text(module, encoding="utf-8")
    info = build_kernel(ps, "p", module, pyths=find_pyths(), force=True, quiet=True)
    return ServerKernel.from_wasm(info.dir / "p.wasm", name="p"), module


def _oracle(module: str, name: str, args):
    """CPython + NumPy on copies: ("ok", value, copies) | ("exc", class, copies)."""
    ns = {"math": math, "np": np}
    exec(compile("from __future__ import annotations\n" + module, "<r3>", "exec"), ns)
    copies = [_copy(a) for a in args]
    try:
        v = ns[name](*copies)
    except Exception as e:  # noqa: BLE001 -- the class is the oracle
        return ("exc", type(e), copies)
    return ("ok", v.item() if isinstance(v, np.generic) else v, copies)


def _kernel_call(kernel, name: str, args):
    got_args = [_copy(a) for a in args]
    try:
        res = kernel.call(name, None, got_args)
        return ("ok", res.value), got_args
    except WasmRefused as e:
        return ("R", str(e)), got_args
    except Exception as e:  # noqa: BLE001
        return ("exc", type(e)), got_args


def _same_value(got, want) -> bool:
    if type(got) is not type(want):
        return False
    if isinstance(got, float):
        return (math.isnan(got) and math.isnan(want)) or (got == want and math.copysign(1, got) == math.copysign(1, want))
    return got == want


def _module_spot(tmp_path, src, name, args, writes=(), tag=""):
    """The module route: the kernel equals the oracle in value / exception class, and every written-back array byte for
    byte -- on the exception path too."""
    kernel, module = _module(tmp_path, src, tag or name)
    assert name in kernel.exports, f"{tag}: exports {sorted(kernel.exports)}"
    want = _oracle(module, name, args)
    got, got_args = _kernel_call(kernel, name, args)
    if want[0] == "ok":
        assert got[0] == "ok" and _same_value(got[1], want[1]), f"{tag}: CPython {want[1]!r}, shipped {got}"
    else:
        assert got[0] == "exc" and got[1] is want[1], f"{tag}: CPython raises {want[1].__name__}, shipped {got}"
    for j in writes:
        assert got_args[j].tobytes() == want[2][j].tobytes(), f"{tag}: write-back {j}: CPython {want[2][j].tolist()}, shipped {got_args[j].tolist()}"
    return got


# ------------------------------------------------------------------- B1: both operands before either operand's check
BUMP = "def bump(a: Array[uint8, 1], out: Array[int64, 1]) -> int:\n    out[0] = 7\n    return a[0]\n\n"
ARMS = ["+", "-", "*", "//", "%", "&", "|", "^", "<<", ">>", "**"]


@pytest.mark.parametrize("op", ARMS)
def test_b1_mutating_helper_on_the_right_runs_before_the_left_operands_range_check(tmp_path, op):
    # the reviewer's witness (`+`) and every arithmetic arm: CPython OverflowError WITH out = [7]; the pre-r3 kernel
    # raised with out = [0] (the write-back is settled before the raise, so the lost store was a silent wrong value)
    src = BUMP + f"def f(a: Array[uint8, 1], out: Array[int64, 1], n: int) -> int:\n    return n {op} bump(a, out)\n"
    got = _module_spot(tmp_path, src, "f", [U8(5), I64(0), 300], writes=(1,), tag=f"b1_{ARMS.index(op)}")
    assert got == ("exc", OverflowError)
    # in range: the value and the store (the fast path is byte-identical when the left has no check: `5 + a[0]`)
    _module_spot(tmp_path, src, "f", [U8(5), I64(0), 5], writes=(1,), tag=f"b1k_{ARMS.index(op)}")


def test_b1_builtin_pow_nested_left_and_int32_take_the_same_authority(tmp_path):
    powb = BUMP + "def f(a: Array[uint8, 1], out: Array[int64, 1], n: int) -> int:\n    return pow(n, bump(a, out))\n"
    assert _module_spot(tmp_path, powb, "f", [U8(5), I64(0), 300], writes=(1,), tag="b1_powb") == ("exc", OverflowError)
    nested = BUMP + "def f(a: Array[uint8, 1], out: Array[int64, 1], n: int) -> int:\n    return (n - 1) + bump(a, out)\n"
    assert _module_spot(tmp_path, nested, "f", [U8(5), I64(0), 300], writes=(1,), tag="b1_nested") == ("exc", OverflowError)
    i32 = ("def bump32(a: Array[int32, 1], out: Array[int64, 1]) -> int:\n    out[0] = 7\n    return a[0]\n\n"
           "def f(a: Array[int32, 1], out: Array[int64, 1], n: int) -> int:\n    return n + bump32(a, out)\n")
    assert _module_spot(tmp_path, i32, "f", [I32(5), I64(0), 2**31], writes=(1,), tag="b1_i32") == ("exc", OverflowError)


def test_b1_right_operand_raising_first_keeps_cpythons_class(tmp_path):
    # `a[5]` is an IndexError in CPython's order; the pre-r3 kernel raised the left's OverflowError
    src = "def f(a: Array[uint8, 1], n: int) -> int:\n    return n + a[5]\n"
    assert _module_spot(tmp_path, src, "f", [U8(5), 300], tag="b1_idx") == ("exc", IndexError)
    # a keep: the helper on the LEFT, the right's own range check after both are evaluated
    left = BUMP + "def f(a: Array[uint8, 1], out: Array[int64, 1], n: int) -> int:\n    return bump(a, out) + n\n"
    assert _module_spot(tmp_path, left, "f", [U8(5), I64(0), 300], writes=(1,), tag="b1_left") == ("exc", OverflowError)
    # a keep: a comparison has no range check (`u8(5) < 300` is a value), the store lands either way
    cmp = BUMP + "def f(a: Array[uint8, 1], out: Array[int64, 1], n: int) -> bool:\n    return n < bump(a, out)\n"
    assert _module_spot(tmp_path, cmp, "f", [U8(5), I64(0), 300], writes=(1,), tag="b1_cmp") == ("ok", False)


def test_b1_agreement_guard_on_the_left_waits_for_a_raising_right_operand(tmp_path):
    # the comparison (d) guard (an agreement int past 2^53 against a weak float): the float-returning helper raises
    # IndexError first; the pre-r3 kernel refused (agreeRefuse) before evaluating it
    src = ("def hf(b: Array[float64, 1], out: Array[int64, 1]) -> float:\n    out[0] = 7\n    return float(b[5])\n\n"
           "def f(a: Array[int64, 1], b: Array[float64, 1], out: Array[int64, 1], n: int, m: int) -> bool:\n"
           "    for i in range(m):\n        n = n + a[i]\n    return n < hf(b, out)\n")
    assert _module_spot(tmp_path, src, "f", [I64(3), F64(1.5), I64(0), 2**53 + 1, 0], writes=(2,), tag="b1_agree_cmp") == ("exc", IndexError)
    # the agreement `/` (c) guard stays a refusal when the right operand does not raise (R: no write-back; CPython
    # returns the value with out = [7]): LOUD, licensed by agreeRefuse (c)
    div = ("def hi(a: Array[int64, 1], out: Array[int64, 1]) -> int:\n    out[0] = 7\n    return int(a[0])\n\n"
           "def f(a: Array[int64, 1], out: Array[int64, 1], n: int, m: int) -> float:\n"
           "    for i in range(m):\n        n = n + a[i]\n    return n / hi(a, out)\n")
    kernel, _ = _module(tmp_path, div, "b1_agree_div")
    got, _ = _kernel_call(kernel, "f", [I64(3), I64(0), 2**53 + 1, 0])
    assert got[0] == "R" and "agree-refuse" in got[1], got


# ----------------------------------------------------------- S2: an empty return join stays pending in both orders
F_I64 = "def f(a: Array[int64, 1], n: int) -> int:\n    return g(a, n)\n\n"
G_I64 = "def g(a: Array[int64, 1], n: int) -> int:\n    if n == 0:\n        return a[0]\n    return f(a, n - 1)\n\n"
K_I64 = "def k(a: Array[int64, 1]) -> float:\n    return f(a, 3) / 3\n"
F_U8 = "def f(a: Array[uint8, 1], n: int) -> int:\n    return g(a, n)\n\n"
G_U8 = "def g(a: Array[uint8, 1], n: int) -> int:\n    if n == 0:\n        return a[0]\n    return f(a, n - 1)\n\n"
K_U8 = "def k(a: Array[uint8, 1]) -> int:\n    return f(a, 3) + 250\n"


@pytest.mark.parametrize("tag,src,args,want", [
    ("fgk_i64", F_I64 + G_I64 + K_I64, [I64(2**53 + 1)], 9007199254740992.0 / 3),  # the reviewer's order: pre-r3 agreeRefuse
    ("gfk_i64", G_I64 + F_I64 + K_I64, [I64(2**53 + 1)], 9007199254740992.0 / 3),
    ("fgk_u8", F_U8 + G_U8 + K_U8, [U8(200)], 194),  # pre-r3: no kernel compiled at all in this order
    ("gfk_u8", G_U8 + F_U8 + K_U8, [U8(200)], 194),
])
def test_s2_definition_order_does_not_change_the_answer(tmp_path, tag, src, args, want):
    got = _module_spot(tmp_path, src, "k", args, tag=f"s2_{tag}")
    assert got == ("ok", want), got


def test_s2_base_case_free_cycle_is_refused_module_wide(tmp_path):
    # f -> g -> f with no `return` of a value: every kernel of the cycle and its caller are refused by name, so the
    # whole module is a loud build error (CPython: RecursionError through the fallback); the pre-r3 analysis compiled
    # the cycle (a stack-overflow trap)
    cycle = ("def f(a: Array[uint8, 1], n: int) -> int:\n    return g(a, n)\n\n"
             "def g(a: Array[uint8, 1], n: int) -> int:\n    return f(a, n)\n\n"
             "def k(a: Array[uint8, 1]) -> int:\n    return f(a, 3) + 250\n")
    with pytest.raises(BuildError):
        _module(tmp_path, cycle, "s2_cycle")


# --------------------------------------------------------------------------------- S3 / S4: the int64 edge rows
def _spot(import_source, src: str, tag: str, *args, loud: str | None = None):
    """The per-function `@wasm` path: the kernel runs on the server lane and equals the oracle (value / class), or,
    with `loud`, is the channel-R refusal naming that reason."""
    from pythscribe import binding_of

    _req()
    head = "from __future__ import annotations\nimport math\nfrom pythscribe import wasm\n\n@wasm\n"
    m = import_source(head + src, f"r3_{tag}")
    name = src.split("def ")[1].split("(")[0]
    fn = getattr(m, name)
    b = binding_of(fn)
    b.ensure_compiled()
    assert b.mode == "server", f"{tag}: the kernel must be admitted ({b.mode}: {b.mode_reason} {b._jit_reason})"
    want = b.run_python(*[_copy(a) for a in args])
    want = want.item() if isinstance(want, np.generic) else want
    sv0 = b.server_calls
    if loud:
        with pytest.raises(rt.WasmRefused) as ei:
            fn(*[_copy(a) for a in args])
        assert loud in str(ei.value), f"{tag}: {ei.value}"
        return None
    got = fn(*[_copy(a) for a in args])
    assert b.server_calls == sv0 + 1, f"{tag}: the kernel must run on the server lane"
    assert _same_value(got, want), f"{tag}: CPython {want!r}, shipped {got!r}"
    return got


MODW = "def s3w(a: Array[int64, 1]) -> int:\n    return a[0] % -1\n"
MODE = "def s3e(a: Array[int64, 1], b: Array[int64, 1]) -> int:\n    return a[0] % b[0]\n"
DIVW = "def s3d(a: Array[int64, 1]) -> int:\n    return a[0] // -1\n"
MODA = "def s3a(a: Array[int64, 1], n: int, m: int) -> int:\n    for i in range(m):\n        n = n + a[i]\n    return n % -1\n"


def test_s3_modulo_at_i64min_by_minus_one_is_zero(import_source):
    # the reviewer's witness: CPython / NumPy 0, the pre-r3 kernel refused (np64-wrap, `//`'s guard)
    assert _spot(import_source, MODW, "s3w", I64(-(2**63))) == 0
    assert _spot(import_source, MODE, "s3e", I64(-(2**63)), I64(-1)) == 0
    assert _spot(import_source, MODE, "s3e_keep", I64(-(2**63)), I64(7)) == 6
    assert _spot(import_source, MODA, "s3a", I64(0), -(2**63), 0) == 0  # the agreement `%`: both views 0
    # `//` wraps in NumPy: stays channel R (np64Wrap)
    _spot(import_source, DIVW, "s3d", I64(-(2**63)), loud="np64-wrap")


SHL = "def s4l(a: Array[int64, 1], n: int) -> int:\n    return a[0] << n\n"
SHLE = "def s4e(a: Array[int64, 1], b: Array[int64, 1]) -> int:\n    return a[0] << b[0]\n"
SHR = "def s4r(a: Array[int64, 1], n: int) -> int:\n    return a[0] >> n\n"
SHL32 = "def s4i(a: Array[int32, 1], n: int) -> int:\n    return a[0] << n\n"


def test_s4_zero_shifted_left_by_an_oversized_count_is_zero(import_source):
    # the reviewer's witness: CPython / NumPy 0 (the exact `0 * 2^64`), the pre-r3 kernel refused (np64-shift-wrap)
    assert _spot(import_source, SHL, "s4l_64", I64(0), 64) == 0
    assert _spot(import_source, SHL, "s4l_70", I64(0), 70) == 0
    assert _spot(import_source, SHLE, "s4e_64", I64(0), I64(64)) == 0
    assert _spot(import_source, SHL, "s4l_63", I64(0), 63) == 0
    assert _spot(import_source, SHL, "s4l_m1_63", I64(-1), 63) == -(2**63)  # exact
    # the loud rows stay: a non-zero left operand past the width, a negative count (np64ShiftWrap)
    _spot(import_source, SHL, "s4l_1_64", I64(1), 64, loud="np64-shift-wrap")
    _spot(import_source, SHL, "s4l_0_m1", I64(0), -1, loud="np64-shift-wrap")
    _spot(import_source, SHL, "s4l_1_63", I64(1), 63, loud="np64-shift-wrap")
    # `>>` and the sub-64 dtype are unchanged
    assert _spot(import_source, SHR, "s4r_64", I64(-8), 64) == -1
    _spot(import_source, SHR, "s4r_m1", I64(8), -1, loud="np64-shift-wrap")
    assert _spot(import_source, SHL32, "s4i_0", I32(0), 64) == 0
    assert _spot(import_source, SHL32, "s4i_1", I32(1), 64) == 0


# ----------------------------------------------------- codex r4 BLOCKER (pre-existing on main), FIXED by #611: the nested
# 2-D subscript `a[i][j]` is two subscriptions in CPython: `a[i]` raises IndexError BEFORE `j` is evaluated, so a side
# effect in `j` never happens. `array_2d_index` (crates/pyths_codegen_wasm/src/emit.rs) used to lower it like the tuple
# form `a[i, j]` (both axes evaluated, then one combined bounds check), so the helper's store landed before the raise
# (out=[7]; visible since r3 S5 writes buffers back on the exception path). #611: `array_2d_index` returns the source
# form and the nested form checks axis 0 before the axis-1 expression is emitted (the load, the store and the augmented
# store); the tuple form is unchanged. The paired compiler mutant `NESTED_2D_EAGER_AXES` (in-crate,
# `err_propagation_controls.rs::spot_611_*`) restores the old order and turns the same witnesses RED.
BUMP2 = "def bump2(out: Array[int64, 1]) -> int:\n    out[0] = 7\n    return 0\n\n"
NESTED2 = BUMP2 + "def nest2(a: Array[int64, 2], out: Array[int64, 1]) -> int:\n    return a[5][bump2(out)]\n"
TUPLE2 = BUMP2 + "def tup2(a: Array[int64, 2], out: Array[int64, 1]) -> int:\n    return a[5, bump2(out)]\n"


def test_r4_nested_2d_subscript_first_index_raises_before_the_second_is_evaluated(tmp_path):
    # the reviewer's witness: a = int64[[11]], out = int64[0]; CPython raises IndexError at `a[5]`, out stays [0]
    # (RED before #611: shipped IndexError with out=[7])
    got = _module_spot(tmp_path, NESTED2, "nest2", [I64(11).reshape(1, 1), I64(0)], writes=(1,), tag="r4_nested")
    assert got == ("exc", IndexError)


def test_r4_tuple_2d_subscript_evaluates_both_axes_before_the_raise(tmp_path):
    # the paired GREEN row: in the tuple form CPython builds `(5, bump2(out))` first, so the store DOES land before the
    # IndexError (out=[7]); the shipped kernel agrees. The row above differs from this one only in the nesting.
    got = _module_spot(tmp_path, TUPLE2, "tup2", [I64(11).reshape(1, 1), I64(0)], writes=(1,), tag="r4_tuple")
    assert got == ("exc", IndexError)


# ----------------------------------------------------------------------- #611: the siblings of the nested-form order
# CPython 3.14.7 + NumPy 2.5.2, traced (`a`, `i`, `j`, `v` record their evaluation):
#   load   a[5][j]        -> IndexError, order a i        | a[5, j]       -> IndexError, order a i j
#   store  a[5][j] = v    -> IndexError, order v a i      | a[5, j] = v   -> IndexError, order v a i j
#   aug    a[5][j] += v   -> IndexError, order a i        | a[5, j] += v  -> IndexError, order a i j
#   aug    a[0][9] += v   -> IndexError, order a i j (the load raises before `v`)
#   load   a[5][1 // 0]   -> IndexError                   | a[5, 1 // 0]  -> ZeroDivisionError
BUMP_V = "def bumpv(out: Array[int64, 1]) -> int:\n    out[1] = 9\n    return 3\n\n"
BUMP_J9 = "def bumpj9(out: Array[int64, 1]) -> int:\n    out[0] = 7\n    return 9\n\n"
ZDIV = "def zdiv(n: int) -> int:\n    return 1 // n\n\n"
BINC = "def binc(out: Array[int64, 1]) -> int:\n    out[0] = out[0] + 1\n    return 0\n\n"
A11 = lambda: I64(11).reshape(1, 1)  # noqa: E731
A2x3 = lambda: I64(1, 2, 3, 4, 5, 6).reshape(2, 3)  # noqa: E731

SIB_611 = [
    # (tag, src, fn, args, writes, want)
    # the nested STORE: `v` first (its own store lands), then `a[5]` raises before `j` (bump2 never runs)
    ("st_nested", BUMP2 + BUMP_V + "def f(a: Array[int64, 2], out: Array[int64, 1]) -> int:\n"
     "    a[5][bump2(out)] = bumpv(out)\n    return 0\n", "f", lambda: [A11(), I64(0, 0)], (0, 1), ("exc", IndexError)),
    ("st_tuple", BUMP2 + BUMP_V + "def f(a: Array[int64, 2], out: Array[int64, 1]) -> int:\n"
     "    a[5, bump2(out)] = bumpv(out)\n    return 0\n", "f", lambda: [A11(), I64(0, 0)], (0, 1), ("exc", IndexError)),
    ("st_nested_keep", BUMP2 + BUMP_V + "def f(a: Array[int64, 2], out: Array[int64, 1]) -> int:\n"
     "    a[1][bump2(out)] = bumpv(out)\n    return 0\n", "f", lambda: [A2x3(), I64(0, 0)], (0, 1), ("ok", 0)),
    # the nested AUGMENTED store: `a[5]` raises before `j` (and before `v`)
    ("aug_nested", BUMP2 + BUMP_V + "def f(a: Array[int64, 2], out: Array[int64, 1]) -> int:\n"
     "    a[5][bump2(out)] += bumpv(out)\n    return 0\n", "f", lambda: [A11(), I64(0, 0)], (0, 1), ("exc", IndexError)),
    ("aug_tuple", BUMP2 + BUMP_V + "def f(a: Array[int64, 2], out: Array[int64, 1]) -> int:\n"
     "    a[5, bump2(out)] += bumpv(out)\n    return 0\n", "f", lambda: [A11(), I64(0, 0)], (0, 1), ("exc", IndexError)),
    # axis 1 out of range in the augmented form: `j` runs (out[0] = 7), the load raises before `v` (out[1] stays 0)
    ("aug_nested_j_oob", BUMP_J9 + BUMP_V + "def f(a: Array[int64, 2], out: Array[int64, 1]) -> int:\n"
     "    a[0][bumpj9(out)] += bumpv(out)\n    return 0\n", "f", lambda: [A11(), I64(0, 0)], (0, 1), ("exc", IndexError)),
    ("aug_nested_keep", BUMP2 + BUMP_V + "def f(a: Array[int64, 2], out: Array[int64, 1], i: int) -> int:\n"
     "    a[i][bump2(out)] += bumpv(out)\n    return 0\n", "f", lambda: [A2x3(), I64(0, 0), -1], (0, 1), ("ok", 0)),
    # a negative first index (a runtime value: the literal `a[-k]` is refused at admission) is normalised against shape0
    # BEFORE `j` is evaluated: -2 on one row raises, -1 is the last row
    ("ld_nested_neg", BUMP2 + "def f(a: Array[int64, 2], out: Array[int64, 1], i: int) -> int:\n"
     "    return a[i][bump2(out)]\n", "f", lambda: [A11(), I64(0), -2], (1,), ("exc", IndexError)),
    ("ld_nested_neg_keep", BUMP2 + "def f(a: Array[int64, 2], out: Array[int64, 1], i: int) -> int:\n"
     "    return a[i][bump2(out)]\n", "f", lambda: [A2x3(), I64(0), -1], (1,), ("ok", 4)),
    ("aug_nested_neg", BUMP2 + BUMP_V + "def f(a: Array[int64, 2], out: Array[int64, 1], i: int) -> int:\n"
     "    a[i][bump2(out)] += bumpv(out)\n    return 0\n", "f", lambda: [A11(), I64(0, 0), -2], (0, 1), ("exc", IndexError)),
    # the CLASS witness: a raising axis-1 expression -- the nested form raises IndexError (a[5] first), the tuple form
    # ZeroDivisionError (the tuple is built first)
    ("ld_nested_zdiv", ZDIV + "def f(a: Array[int64, 2], n: int) -> int:\n    return a[5][zdiv(n)]\n",
     "f", lambda: [A11(), 0], (), ("exc", IndexError)),
    ("ld_tuple_zdiv", ZDIV + "def f(a: Array[int64, 2], n: int) -> int:\n    return a[5, zdiv(n)]\n",
     "f", lambda: [A11(), 0], (), ("exc", ZeroDivisionError)),
    # an operand position (an element cell's left operand) and a loop: the same lowering, inside a larger expression
    # (`binc` counts its calls: CPython out=[2] at m=3 -- the third row raises before `binc` runs; pre-#611 out=[3])
    ("ld_nested_in_binop", BINC + "def f(a: Array[int64, 2], out: Array[int64, 1], m: int) -> int:\n"
     "    s = 0\n    for r in range(m):\n        s = s + a[r][binc(out)]\n    return s\n",
     "f", lambda: [A2x3(), I64(0), 3], (1,), ("exc", IndexError)),
    ("ld_nested_in_binop_keep", BINC + "def f(a: Array[int64, 2], out: Array[int64, 1], m: int) -> int:\n"
     "    s = 0\n    for r in range(m):\n        s = s + a[r][binc(out)]\n    return s\n",
     "f", lambda: [A2x3(), I64(0), 2], (1,), ("ok", 5)),
]


@pytest.mark.parametrize("tag,src,fn,args,writes,want", SIB_611, ids=[r[0] for r in SIB_611])
def test_611_nested_2d_siblings_match_cpython_order(tmp_path, tag, src, fn, args, writes, want):
    # through the shipped pip ServerKernel path; CPython + NumPy on copies is the oracle; write-backs byte for byte
    got = _module_spot(tmp_path, src, fn, args(), writes=writes, tag=f"s611_{tag}")
    assert got[0] == want[0] and (got[1] is want[1] if want[0] == "exc" else got[1] == want[1]), (tag, got, want)


# the rows whose CPython order the pre-#611 lowering got wrong (each RED on the unfixed tree)
ORDER_ROWS_611 = {"st_nested", "aug_nested", "ld_nested_neg", "aug_nested_neg", "ld_nested_zdiv", "ld_nested_in_binop"}


def _tf_pyths_611():
    import os
    from pathlib import Path

    repo = Path(rt.__file__).resolve().parents[2]
    cand = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or str(
        repo / "target" / "test-faults" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    gate(Path(cand).is_file(), f"the test-faults pyths is a REQUIRED oracle for the #611 RED control: {cand}")
    return cand


def _faulted_outcome(tmp_path, pyths, fault, src, fn, args, writes, tag):
    """Compile with the test-faults `pyths` (optionally under `--test-fault`), run through ServerKernel, and report
    whether the outcome equals CPython's (value / class, and every written-back array byte for byte)."""
    import subprocess

    module = "import math\n\n" + src
    d = tmp_path / tag
    d.mkdir()
    (d / "p.ps").write_text(module, encoding="utf-8")
    cmd = [pyths] + (["--test-fault", fault] if fault else []) + ["compile", str(d / "p.ps"), "--target", "wasm",
                                                                  "-o", str(d / "p.wasm")]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, f"{tag}: {r.stderr[-800:]}"
    kernel = ServerKernel.from_wasm(d / "p.wasm", name="p")
    want = _oracle(module, fn, args)
    got, got_args = _kernel_call(kernel, fn, args)
    same = got[0] == want[0] and (_same_value(got[1], want[1]) if want[0] == "ok" else got[1] is want[1])
    return same and all(got_args[j].tobytes() == want[2][j].tobytes() for j in writes)


def test_611_paired_control_the_eager_axes_fault_turns_exactly_the_order_rows_red(tmp_path):
    # the anti-vacuity pair of the rows above: the codegen fault `nested_2d_eager_axes` restores the pre-#611 lowering
    # (both axes, then one combined check). On the SAME test-faults binary every order row is GREEN without the fault
    # and RED with it; every keep row stays GREEN either way (the fault moves only the nested order).
    _req()
    pyths = _tf_pyths_611()
    rows = [(r[0], NESTED2, "nest2", lambda: [A11(), I64(0)], (1,)) for r in [("r4_nested",)]]
    rows += [(t, s, f, a, w) for (t, s, f, a, w, _) in SIB_611]
    for tag, src, fn, args, writes in rows:
        assert _faulted_outcome(tmp_path, pyths, None, src, fn, args(), writes, f"tf_ok_{tag}"), f"{tag}: no fault"
        red = not _faulted_outcome(tmp_path, pyths, "nested_2d_eager_axes", src, fn, args(), writes, f"tf_red_{tag}")
        assert red == (tag in ORDER_ROWS_611 or tag == "r4_nested"), f"{tag}: fault RED={red}"


@dev_only("specs/23-09-26-lib-493b-array-numeric-repr/evidence/control-map.md")
def test_r3_control_ids_are_mapped():
    """The r3 controls (NC-B70..NC-B73) are rows of the control map, so `test_493b_control_map.py` resolves them."""
    from pathlib import Path

    spec = Path(rt.__file__).resolve().parents[2] / "specs" / "23-09-26-lib-493b-array-numeric-repr"
    text = (spec / "evidence" / "control-map.md").read_text(encoding="utf-8")
    for cid in ("NC-B70", "NC-B71", "NC-B72", "NC-B73"):
        assert f"| {cid} " in text, cid
