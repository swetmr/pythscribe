"""A.4 A4-R codex r1 B1 + B2 -- the shipped-path SPOTs (spec 22-10-26-lib-a4-string-subset; review
`specs/22-10-26-lib-a4-string-subset/review/a4-r-codex-r1.md`).

B1 (compiler temporaries shared the user's namespace). The emitter keyed its own locals `__<family><suffix>` in the
SAME table as the user's names, so a parameter or local spelled like one was rebound to the temporary:
`f(__lit0="a")` returned "xx" (CPython "ax"), `g("ab", __sl0_0=1)` returned "a" (CPython "b"), and the numeric
temporaries that predate A4-R did the same (`w(__subl0=41)` returned 1, CPython 42). The root fix is ONE namespace
for temporaries, `emit.rs::tmp_name` (`$<family><suffix>`; `$` is not a Python identifier character). Each witness
below is a parameter / local spelled like one family, driven through the SHIPPED compiler on the pip wasmtime host
and the npm glue (node), against `py -3.14`. The per-family mutant (`emit::TEMP_IN_USER_NS`) and the structural
guard are the in-crate controls (`crates/pyths_codegen_wasm/src/str_view_controls_b1.rs`).

B2 (an array kernel's str return decoded as None on pip). A4-R's subset is the SCALAR str boundary; an array
kernel is #493a's frozen arm (the v0.2.9 boundary, no str). So a str value in an array kernel is REFUSED at the one
admission every lane reads (`[A.4 str-form-not-admitted]`), and the class -- a return decode with no arm for a kind
answering None -- is closed on every host: pip's one return decode raises (`_undecodable_return`; #493b removed the frozen arm, the
`return_decode_none_fallback` fault restores the old None), and the browser shim refuses an unknown `returnType`
before the invoke (a shim copy with the old `else value = undefined` is the RED control).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _a4legs as L  # noqa: E402
import _a4r as R  # noqa: E402
from conftest import gate  # noqa: E402

TAG = "[A.4 str-form-not-admitted]"

# ------------------------------------------------------------------------------------------------- B1 witnesses
# (fn, source, param types, return type, args): one function per temporary family an admitted function reaches.
_LOOP = "    acc = 0\n    for k in range(n):\n        acc += 1\n"
_LIST = "    ys = [9]\n    xs = [1, 2, 3]\n    acc = ys[0] - 9\n    for v in xs:\n        acc += v\n"
B1 = [
    ("w_lit", "def w_lit(__lit0: str) -> str:\n    return __lit0 + \"x\"\n", ["str"], "str", ["a"]),
    ("w_lit_loc", "def w_lit_loc(word: str) -> str:\n    __lit0 = word\n    return __lit0 + \"x\"\n", ["str"], "str", ["a"]),
    ("w_sl", "def w_sl(word: str, __sl0_0: int) -> str:\n    return word[__sl0_0]\n", ["str", "int"], "str", ["ab", 1]),
    ("w_st", "def w_st(word: str, __st0_0: int) -> int:\n    return __st0_0 + len(word)\n", ["str", "int"], "int", ["ab", 5]),
    ("w_t", "def w_t(word: str, __t0: int) -> int:\n    return __t0 + len(word)\n", ["str", "int"], "int", ["ab", 5]),
    ("w_sv", "def w_sv(word: str, __sv0: int) -> int:\n    return __sv0 + len(word)\n", ["str", "int"], "int", ["ab", 5]),
] + [
    (f"w_{p.strip('_')}", f"def w_{p.strip('_')}({p}: int) -> int:\n    return {p} + 1\n", ["int"], "int", [41])
    for p in ("__subl0", "__subi0", "__subn0", "__subL7", "__ck0", "__pw2", "__ckf0", "__lg_i64", "__chl_i64",
              "__chr_i64", "__lca_i64", "__lcb_i64")
] + [
    ("w_lc", "def w_lc(__lc_pa: bool) -> int:\n    return 7 if __lc_pa else 3\n", ["bool"], "int", [True]),
    ("w_asv", "def w_asv(__asv_i64: int) -> int:\n    m = n = 3\n    return m + n + __asv_i64\n", ["int"], "int", [5]),
    ("w_augc", "def w_augc(__augc_i32: bool) -> int:\n    m = n = 3\n    return m + n + (10 if __augc_i32 else 0)\n",
     ["bool"], "int", [True]),
    ("w_augi", "def w_augi(__augi_i64: int) -> int:\n    m = n = 3\n    return m + n + __augi_i64\n", ["int"], "int", [5]),
    ("w_augj", "def w_augj(__augj_i64: int) -> int:\n    m = n = 3\n    return m + n + __augj_i64\n", ["int"], "int", [5]),
    ("w_stop", f"def w_stop(n: int, __stop_k: int) -> int:\n{_LOOP}    return acc + __stop_k\n", ["int", "int"], "int", [3, 100]),
    ("w_step", f"def w_step(n: int, __step_k: int) -> int:\n{_LOOP}    return acc + __step_k\n", ["int", "int"], "int", [3, 100]),
    ("w_forc", f"def w_forc(n: int, __for_c_k: int) -> int:\n{_LOOP}    return acc + __for_c_k\n", ["int", "int"], "int", [3, 100]),
    ("w_fortc", "def w_fortc(n: int, __for_tc_k: int) -> int:\n    acc = 0\n    for k in range(0, n, 2):\n        acc += 1\n"
     "    return acc + __for_tc_k\n", ["int", "int"], "int", [5, 100]),
    ("w_fori", f"def w_fori(__for_i_v: bool) -> int:\n{_LIST}    return acc + (100 if __for_i_v else 0)\n", ["bool"], "int", [False]),
    ("w_forn", f"def w_forn(__for_n_v: bool) -> int:\n{_LIST}    return acc + (100 if __for_n_v else 0)\n", ["bool"], "int", [False]),
    ("w_forp", f"def w_forp(__for_p_v: bool) -> int:\n{_LIST}    return acc + (100 if __for_p_v else 0)\n", ["bool"], "int", [False]),
]
B1_MODULE = "\n".join("@wasm\n" + src for _, src, _, _, _ in B1)

# the 2-D element-access scratch: 2-D array kernels only (a numeric module: no str in it)
A2_PARAMS = ("__a2arr0", "__a2i0", "__a2j0", "__a2oob0", "__a2n00", "__a2l00", "__a2n10", "__a2l10")
A2_MODULE = "\n".join(f"@wasm\ndef w_{p.strip('_')}(m: Array[int64, 2], {p}: int) -> int:\n    return m[1][0] + {p}\n"
                      for p in A2_PARAMS)


def _prereq():
    gate(L.pyths_bin() is not None, "A4-R: the `pyths` compiler (PYTHSCRIBE_PYTHS / target/release/pyths)")
    gate(L.node_bin() is not None, "A4-R: node on PATH")
    gate(L.oracle_command()[0] is not None, "A4-R: CPython 3.14.7 (PYTHS_ORACLE_PYTHON)")


@pytest.fixture(scope="module")
def b1_built(tmp_path_factory):
    _prereq()
    work = tmp_path_factory.mktemp("a4r_b1")
    rc, log, _ = R.compile_module(B1_MODULE, work)
    assert rc == 0 and (work / "k.wasm").is_file(), log
    return work


@pytest.fixture(scope="module")
def b1_oracle(b1_built):
    rows = R.cpython(B1_MODULE, [(f, a) for f, _, _, _, a in B1], b1_built)
    # the oracle itself: every witness answers its CPython value (never an error)
    assert all(r[0] == "ok" for r in rows), rows
    return rows


def test_b1_pip_wasmtime_equals_cpython(b1_built, b1_oracle):
    """SPOT: every witness equals CPython on the pip wasmtime host (RED on HEAD 57cc8c9b and on main for the numeric
    families: the parameter read its temporary's slot)."""
    got = R.pip_kernel(b1_built, [(f, t, r, a) for f, _, t, r, a in B1])
    bad = [(w[0], o, g) for w, o, g in zip(B1, b1_oracle, got) if o != g]
    assert not bad, f"pip != CPython: {bad}"


def test_b1_node_glue_equals_cpython(b1_built, b1_oracle):
    """SPOT: the same witnesses through the npm glue on node (its settleCall + strict codec)."""
    got = R.node_glue(b1_built, [(f, a) for f, _, _, _, a in B1])
    bad = [(w[0], o, g) for w, o, g in zip(B1, b1_oracle, got) if o != g]
    assert not bad, f"glue != CPython: {bad}"


def test_b1_codex_witnesses_through_the_pip_decorator(import_source, monkeypatch):
    """SPOT: codex's two witnesses verbatim through the pip `@wasm` decorator (compile-on-first-call), on WASM."""
    _prereq()
    from _jit_cache import new_jit_cache
    from pythscribe import binding_of

    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
    mod = import_source("from pythscribe import wasm\n\n@wasm\ndef f(__lit0: str) -> str:\n    return __lit0 + \"x\"\n\n"
                        "@wasm\ndef g(word: str, __sl0_0: int) -> str:\n    return word[__sl0_0]\n", "a4r_b1_dec")
    assert mod.f("a") == "ax", mod.f("a")
    assert mod.g("ab", 1) == "b", mod.g("ab", 1)
    for fn in (mod.f, mod.g):
        b = binding_of(fn)
        assert b.mode == "server" and b.server_calls >= 1, (fn.__name__, b.mode, b._jit_reason)


def _oracle_lists(src: str, calls: list, work: Path) -> list:
    """`py -3.14` on `src` with each Array argument passed as a list of lists (the same `m[i][j]` value)."""
    cmd, why = L.oracle_command()
    assert cmd is not None, why
    body = "\n".join(ln for ln in src.splitlines() if ln.strip() != "@wasm")
    prog = "from __future__ import annotations\nimport json, sys\n" + body + (
        "\nout = [globals()[f](*a) for f, a in json.loads(sys.argv[1])]\nprint('A4R:' + json.dumps(out))\n")
    py = work / "a2_oracle.py"
    py.write_text(prog, encoding="utf-8", newline="\n")
    rc, out, err = L.run([*cmd, "-I", str(py), json.dumps(calls)], cwd=work, env=L.oracle_env(), oracle=True)
    for ln in reversed(out.splitlines()):
        if ln.startswith("A4R:"):
            return json.loads(ln[4:])
    raise AssertionError(f"oracle rc={rc}: {(err or out)[-800:]}")


def test_b1_2d_array_scratch_pip_equals_cpython(tmp_path):
    """SPOT: the 2-D element-access scratch families (`a2*`, allocated only in a 2-D array kernel) through the pip
    wasmtime host with numpy arguments, against `py -3.14` (RED on main: the parameter read its scratch slot)."""
    _prereq()
    np = pytest.importorskip("numpy")
    from pythscribe.runtime import ServerKernel

    rc, log, _ = R.compile_module(A2_MODULE, tmp_path)
    assert rc == 0, log
    m = [[1, 2], [3, 4]]
    names = [f"w_{p.strip('_')}" for p in A2_PARAMS]
    want = _oracle_lists(A2_MODULE, [[f, [m, 100]] for f in names], tmp_path)
    k = ServerKernel.from_wasm(str(tmp_path / "k.wasm"))
    got = [k.call(f, ["Array[int64, 2]", "int"], [np.array(m, dtype=np.int64), 100], return_type="int").value
           for f in names]
    assert got == want == [103] * len(names), (got, want)


# ------------------------------------------------------------------------------------------------- B2
B2 = {
    "fa": "def fa(xs: Array[int64]) -> str:\n    return \"x\"\n",
    "fb": "def fb(xs: Array[int64], word: str) -> int:\n    return len(word)\n",
    "fc": "def fc(xs: Array[int64]) -> str | None:\n    return None if len(xs) > 0 else \"x\"\n",
    "fd": "def fd(xs: Array[int64]) -> int:\n    return len(\"abc\")\n",
}
B2_ARGS = {"fa": [], "fb": ["héllo"], "fc": [], "fd": []}


@pytest.mark.parametrize("fn", sorted(B2))
def test_b2_every_compile_lane_refuses_a_str_in_an_array_kernel(tmp_path, fn):
    """Every lane's artifact (the npm glue, the browser shims, the edge loaders) starts from this compile: an explicit
    `@wasm` array kernel with a str value is REFUSED, loudly, with the closed R-A4-80 tag."""
    _prereq()
    rc, log, _ = R.compile_module("@wasm\n" + B2[fn], tmp_path)
    assert rc != 0 and TAG in log and "array kernel" in log, (rc, log[-800:])


def test_b2_pip_decorator_falls_back_to_cpython(import_source, monkeypatch, tmp_path):
    """SPOT: the pip `@wasm` decorator over each twin (str return, str param, `str | None` return, a str local) with a
    numpy array: the value is CPython's (the refusal's loud `not-compilable` fallback), never None."""
    _prereq()
    np = pytest.importorskip("numpy")
    from _jit_cache import new_jit_cache
    from pythscribe import binding_of

    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
    src = "".join("@wasm\n" + B2[f] + "\n" for f in sorted(B2))
    want = _oracle_lists(src, [[f, [[1, 2, 3], *B2_ARGS[f]]] for f in sorted(B2)], tmp_path)
    assert want == ["x", 5, None, 3], want
    mod = import_source("from __future__ import annotations\nfrom pythscribe import wasm\n\n" + src, "a4r_b2_dec")
    arr = np.array([1, 2, 3], dtype=np.int64)
    got = [getattr(mod, f)(arr, *B2_ARGS[f]) for f in sorted(B2)]
    assert got == want, (got, want)
    for f in sorted(B2):
        b = binding_of(getattr(mod, f))
        assert b.mode == "fallback" and b.server_calls == 0, (f, b.mode)
        assert b.fallback_reason == "not-compilable" and TAG in (b._jit_reason or ""), (f, b.fallback_reason, b._jit_reason)


# RELPREP2 A2: `test_b2_frozen_decode_never_answers_none` and `test_b2_admission_mutant_meets_the_loud_decode` are
# DELETED. Both exercised the frozen arm's return decode, which #493b removed (2aab1d58: no frozen arm; a
# `frozen: true` exports row is refused by `runtime.frozen_bit_problem`). With the `frozen_str_admitted` admission
# mutant the array kernel now runs on the one (non-frozen) arm and returns CPython's "x", so there is no decode left
# that could answer None. What remains: the admission refusal on every lane (above) and the ONE decode
# authority's loud arm (below).


@pytest.mark.parametrize("fault", [None, "return_decode_none_fallback"])
def test_b2_non_frozen_decode_never_answers_none(monkeypatch, fault):
    """The ONE return decode (`runtime._decode_result`; #493b removed the frozen arm's `_fm.decode_return`, so it is
    the only one left): a kind with no arm raises; `None` stays None. The fault restores the old None (RED)."""
    import pythscribe.runtime as rt

    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    assert rt._decode_result("None", 7) is None
    if fault:
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
        assert rt._decode_result("list[int]", 0) is None
    else:
        with pytest.raises(rt.ServerFfiError, match="has no arm"):
            rt._decode_result("list[int]", 0)


# the shim twin: an unknown `returnType` was decoded as `undefined`
# sweep18b A46: n645b (58a47271c) spelled the set lookup through a captured intrinsic (`__pySetHas`) and made the
# refusal a block; the check itself is unchanged
_SHIM_CHECK = "if (!__pySetHas(SCALAR_RETURNS, rt)) {"
_SHIM_PROLOGUE = '  const rt = opts.returnType ?? "int";\n  ' + _SHIM_CHECK + '\n'
_SHIM_DECODE = ('    else if (rt === "None") value = undefined;\n'
                '    else throw new Error(`pythscribe ffi: ${fn}: the return decode has no arm for ${rt}; refused`);\n')


def _pre_fix_shim() -> str:
    s = R.SHIM.read_text(encoding="utf-8").replace("\r\n", "\n")
    i = s.index("  // A.4 codex r1 B2: the return kind is checked BEFORE the invoke")
    j = s.index("\n  }\n", s.index(_SHIM_PROLOGUE)) + len("\n  }\n")  # the whole refusal block
    s = s[:i] + s[j:]
    m = re.findall(r"    const raw = settleCall\(.*\);\n    let value;\n", s)
    assert len(m) == 1, m
    anchor = m[0]
    s = s.replace(anchor, anchor.replace("    let value;\n", '    const rt = opts.returnType ?? "int";\n    let value;\n'))
    assert s.count(_SHIM_DECODE) == 1
    return s.replace(_SHIM_DECODE, "    else value = undefined;\n")


@pytest.mark.parametrize("mutant", [False, True])
def test_b2_shim_refuses_an_unknown_return_type(b1_built, mutant):
    """SPOT (browser shim on node): an unknown `returnType` is refused before the invoke, never `undefined`.
    PAIRED CONTROL: the pre-fix shim (no prologue check, `else value = undefined`) answers undefined: RED."""
    # `list[str]`: a return kind the shim has no arm for (E1, owner 2026-11-03, made `list[int]` -- this
    # SPOT's earlier example -- an admitted return decoded from the list record)
    calls = [("w_lit", ["str"], "list[str]", ["a"]), ("w_lit", ["str"], "str", ["a"])]
    got = R.node_shim(b1_built, calls, shim_text=_pre_fix_shim() if mutant else None)
    assert got[1] == ("ok", "ax"), got
    if mutant:
        assert got[0] == ("ok", None), got
    else:
        assert got[0][0] == "err" and "unsupported return type list[str]" in got[0][2], got


def test_b2_every_shim_copy_carries_the_check():
    """The three `list_buffer.mjs` copies are identical, and the built Gradio chunk carries the same check."""
    texts = {k: p.read_text(encoding="utf-8").replace("\r\n", "\n") for k, p in R.SHIM_COPIES.items()}
    assert len(set(texts.values())) == 1, sorted(texts)
    assert _SHIM_PROLOGUE in texts["ffi"] and _SHIM_DECODE in texts["ffi"]
    chunk = R.chunk().read_text(encoding="utf-8")
    assert _SHIM_CHECK in chunk and 'else if (rt === "None") value = void 0;' in chunk
    assert "var SCALAR_RETURNS" in chunk
