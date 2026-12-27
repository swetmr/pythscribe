"""#493b Mb1a review r2 (codex, 2026-10-30; `specs/23-09-26-lib-493b-array-numeric-repr/review/2026-10-30-codex-mb1a-r2.md`):
the SPOTs of every finding and of the siblings of its class, through the SHIPPED `@wasm` server path
(compile-on-first-call -> wasmtime -> `ServerKernel.call`), with CPython + NumPy >= 2 as the oracle (the kernel's own
body on copies of the arguments). Every SPOT was RED on the reviewed tip (f4786f24; `evidence/mb1a-r2-witnesses.md`
quotes the probe lines) and is GREEN after the root fix; the paired `cfg(test)` compiler mutants live in
`numrepr_np_controls.rs` (`r2_*`).

The class: a value's NumPy representation is decided per binding, and any path that bound or carried a value without
going through that decision silently lost (or kept) the tag. The root fix is ONE binding authority
(`WasmEmitter::for_each_local_binding`: the parameter's entry value, every assignment form, `for` targets, tuple-unpack
targets, the opaque binders) joined by `collect_np_reprs`; tagged temporaries (`Tagged`, the chain capture slots); and a
worklist to the module's least fixpoint for the return reprs (`compute_np_body_reprs`, ⊥ = pending).

  B1  a parameter's entry value and a `for` target join into the local's repr: `n: int` with `n = a[0]` (uint8) under a
      false `if` is `Int ⊔ Np(uint8)` -> refused naming the join (CPython 300; the pre-r2 kernel returned 44); the int64
      twin is the agreement join and stays on the server lane with CPython's value.
  B2  a chain capture carries its repr: `0 < a[0] == 0.1` on float32 0.1 is True (the pre-r2 slot compared in binary64).
  B3  (module route, `test_493b_v4_nep50_pbt.py` / the cargo controls): the return-repr worklist converges on an 8-deep
      helper chain and on recursion. On the per-function `@wasm` path a helper call is a D.29 refusal already, so the
      SPOT here is the single-module compile through `pythscribe.build.build_kernel` + `ServerKernel`.
  S1  a Python float axis of a 2-D tuple index is refused (CPython IndexError; the pre-r2 kernel read / wrote [0, 0]).
"""
from __future__ import annotations

import math

import pytest

from _dev_tree import dev_only
from conftest import gate
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from pythscribe.build import BuildError, build_kernel, find_pyths
import pythscribe.runtime as rt
from pythscribe.runtime import ServerKernel, wasmtime_available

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
    m = import_source(HEAD + src, f"r2_{tag}")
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
    return a.copy() if isinstance(a, np.ndarray) else a


def _py(fn, b, *args):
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
    """`lane="server"`: the kernel ran (server +1) and equals the oracle in type, value, exception class and every
    written-back array. `lane="python"`: the refusal's OD1(a) fallback ran the CPython body (python +1)."""
    fn, b = _bind(import_source, src, tag, admitted=(lane == "server"))
    want = _py(fn, b, *args)
    got, counts = _server(fn, b, *args)
    if lane == "server":
        assert counts == (0, 1), f"{tag}: the kernel must run on the server lane: {counts}"
    else:
        assert counts == (1, 0), f"{tag}: the fallback must run the CPython body: {counts}"
    if want[0] == "ok":
        assert got[0] == "ok", f"{tag}: oracle {want[1]!r}, shipped raised {got}"
        assert _same(got[1], want[1]), f"{tag}: shipped {got[1]!r} ({type(got[1]).__name__}) != CPython+NumPy {want[1]!r}"
    else:
        assert got[0] == "exc" and got[1] is want[1], f"{tag}: oracle raises {want[1].__name__}, shipped {got}"
    for i in writes:
        assert args[i].tobytes() == want[2][i].tobytes(), f"{tag}: write-back {i} bits differ"
    return got, b


F32 = lambda *v: np.array(v, dtype=np.float32)  # noqa: E731
I32 = lambda *v: np.array(v, dtype=np.int32)  # noqa: E731
I64 = lambda *v: np.array(v, dtype=np.int64)  # noqa: E731
F64 = lambda *v: np.array(v, dtype=np.float64)  # noqa: E731
U8 = lambda *v: np.array(v, dtype=np.uint8)  # noqa: E731


# ------------------------------------------------------------------------- B1: the parameter's entry value, the `for` target
PARAM_U8 = "def b1p(a: Array[uint8, 1], n: int, flag: bool) -> int:\n    if flag:\n        n = a[0]\n    return n + 100\n"
PARAM_F32 = "def b1f(a: Array[float32, 1], x: float, flag: bool) -> float:\n    if flag:\n        x = a[0]\n    return x + 0.1\n"
PARAM_AUG = "def b1g(a: Array[uint8, 1], n: int) -> int:\n    n += a[0]\n    return n + 100\n"
LOOP_RANGE = "def b1r(a: Array[uint8, 1]) -> int:\n    i = a[0]\n    for i in range(200, 201):\n        pass\n    return i + 100\n"
LOOP_LIST = "def b1l(a: Array[uint8, 1], xs: list[int]) -> int:\n    i = a[0]\n    for i in xs:\n        pass\n    return i + 100\n"


@pytest.mark.parametrize("tag,src,args", [
    ("param_u8_untaken", PARAM_U8, (U8(1), 200, False)),  # the reviewer's witness: CPython 300, pre-r2 44
    ("param_u8_taken", PARAM_U8, (U8(200), 7, True)),
    ("param_f32", PARAM_F32, (F32(0.2), 0.2, False)),  # CPython 0.30000000000000004, pre-r2 the f32-rounded 0.30000001192092896
    ("param_aug", PARAM_AUG, (U8(1), 200)),
    ("loop_range", LOOP_RANGE, (U8(1),)),  # CPython 300, pre-r2 44
    ("loop_list", LOOP_LIST, (U8(1), [200])),
])
def test_b1_entry_value_and_for_target_mixing_an_element_is_refused_naming_the_join(import_source, tag, src, args):
    got, b = _spot(import_source, src, f"b1_{tag}", *args, lane="python")
    why = _reason(b)
    assert "[#493b join]" in why and "int(a[i])" in why, f"{tag}: the refusal names the join and the fix: {why}"


def test_b1_agreement_twins_stay_on_the_server_lane(import_source):
    # int64: the entry value, the `for` target and the element are the agreement join (`NpAgree(int64)`)
    keep = "def b1k(a: Array[int64, 1], n: int, flag: bool) -> int:\n    if flag:\n        n = a[0]\n    return n + 100\n"
    _spot(import_source, keep, "b1k_untaken", I64(5), 200, False)
    _spot(import_source, keep, "b1k_taken", I64(5), 200, True)
    keep_loop = "def b1kl(a: Array[int64, 1]) -> int:\n    i = a[0]\n    for i in range(200, 201):\n        pass\n    return i + 100\n"
    _spot(import_source, keep_loop, "b1kl", I64(1))
    # the accumulator through the parameter itself (V4's `s = n` masked the missing entry join)
    acc = "def b1acc(a: Array[int64, 1], n: int, m: int) -> int:\n    for i in range(m):\n        n = n + a[i]\n    return n\n"
    _spot(import_source, acc, "b1acc_0", I64(3, 4), 10, 0)
    _spot(import_source, acc, "b1acc_2", I64(3, 4), 10, 2)
    accf = "def b1accf(a: Array[float64, 1], x: float, m: int) -> float:\n    for i in range(m):\n        x = x + a[i]\n    return x\n"
    _spot(import_source, accf, "b1accf", F64(0.5, 0.25), 0.1, 2)


def test_b1_explicit_conversion_is_the_admitted_form(import_source):
    # the fix the message names: `int(a[0])` keeps `n` a Python int on both paths
    src = "def b1x(a: Array[uint8, 1], n: int, flag: bool) -> int:\n    if flag:\n        n = int(a[0])\n    return n + 100\n"
    _spot(import_source, src, "b1x_untaken", U8(1), 200, False)
    _spot(import_source, src, "b1x_taken", U8(200), 7, True)


# ------------------------------------------------------------------------------------- B2: chain captures carry the repr
@pytest.mark.parametrize("tag,src,args", [
    ("lit", "def b2(a: Array[float32, 1]) -> bool:\n    return 0 < a[0] == 0.1\n", (F32(0.1),)),  # CPython True, pre-r2 False
    ("weak_param", "def b2w(a: Array[float32, 1], x: float) -> bool:\n    return 0 < a[0] == x\n", (F32(0.1), 0.1)),
    ("three_links", "def b2t(a: Array[float32, 1], b: Array[float32, 1]) -> bool:\n    return 0 < a[0] == 0.1 <= b[0] + 0.0\n", (F32(0.1), F32(0.1))),
    ("lit_false", "def b2n(a: Array[float32, 1]) -> bool:\n    return 0 < a[0] == 0.1\n", (F32(0.2),)),
    ("u8_middle", "def b2u(a: Array[uint8, 1], n: int) -> bool:\n    return 0 < a[0] + a[1] < n\n", (U8(200, 100), 50)),
    ("int_keep", "def b2i(a: Array[int64, 1]) -> bool:\n    return 0 < a[0] + 1 < 10\n", (I64(5),)),
    ("f32_int_chain", "def b2c(a: Array[float32, 1], b: Array[int32, 1]) -> bool:\n    return 0 < a[0] + 0.0 < b[0]\n", (F32(16777216.0), I32(16777217))),
])
def test_b2_chain_captures_carry_the_element_repr(import_source, tag, src, args):
    _spot(import_source, src, f"b2_{tag}", *args)


# ------------------------------------------------------------- B3: the return-repr worklist (the single-module route)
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
    ns = {"math": math, "np": np}
    exec(compile("from __future__ import annotations\n" + module, "<r2>", "exec"), ns)
    v = ns[name](*[_copy(a) for a in args])
    return v.item() if isinstance(v, np.generic) else v


def _chain(n: int, rev: bool = False) -> str:
    nm = (lambda i: f"z{i}") if rev else (lambda i: f"f{i}")
    out = []
    for i in range(n + 1):
        body = f"return {nm(1)}(a) + 250" if i == 0 else ("return a[0]" if i == n else f"return {nm(i + 1)}(a)")
        out.append(f"def {nm(i)}(a: Array[uint8, 1]) -> int:\n    {body}\n")
    return "\n".join(out)


def test_b3_eight_deep_helper_chain_carries_the_element_repr(tmp_path):
    # the reviewer's witness: CPython 194 (`np.uint8(200) + 250` wraps), the six-sweep analysis gave 450
    kernel, module = _module(tmp_path, _chain(7), "chain8")
    assert "f0" in kernel.exports
    assert kernel.call("f0", None, [U8(200)]).value == _oracle(module, "f0", [U8(200)]) == 194
    # the callee sorting AFTER its caller by name (the ascending-name sweeps' worst case)
    kernel, module = _module(tmp_path, _chain(7, rev=True), "chain8rev")
    assert kernel.call("z0", None, [U8(200)]).value == _oracle(module, "z0", [U8(200)]) == 194


def test_b3_recursion_and_mutual_recursion_converge(tmp_path):
    rec = ("def rc(a: Array[uint8, 1], n: int) -> int:\n    if n == 0:\n        return a[0]\n    return rc(a, n - 1)\n\n"
           "def k(a: Array[uint8, 1]) -> int:\n    return rc(a, 3) + 250\n")
    kernel, module = _module(tmp_path, rec, "rec")
    assert kernel.call("k", None, [U8(200)]).value == _oracle(module, "k", [U8(200)]) == 194
    mutual = ("def ga(a: Array[uint8, 1], n: int) -> int:\n    if n == 0:\n        return a[0]\n    return hb(a, n - 1)\n\n"
              "def hb(a: Array[uint8, 1], n: int) -> int:\n    if n == 0:\n        return a[1]\n    return ga(a, n - 1)\n\n"
              "def k(a: Array[uint8, 1]) -> int:\n    return ga(a, 3) + 250\n")
    kernel, module = _module(tmp_path, mutual, "mutual")
    assert kernel.call("k", None, [U8(200, 100)]).value == _oracle(module, "k", [U8(200, 100)]) == 94


def test_b3_mixed_return_callee_and_expression_recursion_are_refused(tmp_path):
    # a callee returning an element on one path and a Python scalar on another: its internal caller's value use is
    # refused (D1: `gx(a, n) + 250` is 194 at n = 0 and 250 + n otherwise); `gx` itself stays exported
    mixed = ("def gx(a: Array[uint8, 1], n: int) -> int:\n    if n == 0:\n        return a[0]\n    return n\n\n"
             "def k(a: Array[uint8, 1], n: int) -> int:\n    return gx(a, n) + 250\n")
    kernel, _ = _module(tmp_path, mixed, "mixed")
    assert "gx" in kernel.exports and "k" not in kernel.exports, sorted(kernel.exports)
    # a recursion through an expression: no kernel is compiled (the whole module is a loud build error)
    nested = ("def rc(a: Array[uint8, 1], n: int) -> int:\n    if n == 0:\n        return a[0]\n    return rc(a, n - 1) + 1\n\n"
              "def k(a: Array[uint8, 1]) -> int:\n    return rc(a, 3) + 250\n")
    with pytest.raises(BuildError):
        _module(tmp_path, nested, "nested")


# --------------------------------------------------------------------- S1: a Python float axis of a 2-D tuple index
def test_s1_float_axis_of_a_2d_index_is_refused_both_forms(import_source):
    a = I32(11, 22, 33, 44).reshape(2, 2)
    got, b = _spot(import_source, "def s1(a: Array[int32, 2]) -> int:\n    return a[0.5, 0]\n", "s1_load", a, lane="python")
    assert "[#493b index lane]" in _reason(b) and "float" in _reason(b), _reason(b)
    assert got[0] == "exc" and got[1] is IndexError
    got, b = _spot(import_source, "def s1s(a: Array[int32, 2]) -> int:\n    a[0.5, 0] = 99\n    return 0\n", "s1_store", a.copy(), lane="python")
    assert "[#493b index lane]" in _reason(b), _reason(b)
    assert got[0] == "exc" and got[1] is IndexError
    # the exact axes stay on the server lane, incl. a negative one; an int64 element as an axis too
    _spot(import_source, "def s1k(a: Array[int32, 2]) -> int:\n    return a[1, 0]\n", "s1_keep", a.copy())
    _spot(import_source, "def s1n(a: Array[int32, 2]) -> int:\n    return a[-1, -1]\n", "s1_neg", a.copy())
    _spot(import_source, "def s1w(a: Array[int32, 2]) -> int:\n    a[1, 1] = 99\n    return a[1, 1]\n", "s1_write", a.copy(), writes=(0,))


# ------------------------------------------------------------------ the B1 sibling: a one-element list literal
def test_b1_sibling_one_element_list_literal_is_refused(import_source):
    got, b = _spot(import_source, "def lb(a: Array[uint8, 1]) -> int:\n    xs = [a[0]]\n    return xs[0] + 100\n", "lit1", U8(200), lane="python")
    assert "[A2 bind:ListLit]" in _reason(b), _reason(b)
    assert got == ("ok", 44)  # CPython: the uint8 in the list wraps; the pre-r2 kernel returned 300
    _spot(import_source, "def lbx(a: Array[uint8, 1]) -> int:\n    xs = [int(a[0])]\n    return xs[0] + 100\n", "lit1x", U8(200))


@dev_only("specs/23-09-26-lib-493b-array-numeric-repr/evidence/control-map.md")
def test_r2_control_ids_are_mapped():
    """The r2 controls (NC-B65..NC-B69) are rows of the control map, so `test_493b_control_map.py` resolves them."""
    from pathlib import Path

    spec = Path(rt.__file__).resolve().parents[2] / "specs" / "23-09-26-lib-493b-array-numeric-repr"
    text = (spec / "evidence" / "control-map.md").read_text(encoding="utf-8")
    for cid in ("NC-B65", "NC-B66", "NC-B67", "NC-B68", "NC-B69"):
        assert f"| {cid} " in text, cid
