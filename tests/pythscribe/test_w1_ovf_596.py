"""W1 #596 (plans/PLAN_W1.md): a twinless JS host keys its channel-O (`__ovf`) refusal on the cause code, from
ONE table (`__OVF_CAUSES` in crates/pyths_codegen_wasm/src/settle_call.js: the glue embeds it, the three
`list_buffer.mjs` shims and the Gradio chunk carry it verbatim).

Before: every `__ovf` value said "integer result exceeds the i64 range ... compile with --target js", including a
list-repeat bound (`OVF_LIST_REPEAT` = 2), where CPython raises MemoryError: the wrong cause and the wrong remedy.

SPOTs: every code in the table through the shipped paths (the shim under node and inside Chromium, the BUILT
Gradio chunk inside Chromium, the twinless wasm-edge glue), each against CPython 3.14.7 on the same source:
  1  `big(2**62)` (i64 overflow)        CPython returns 2**64       -> OverflowError, the i64 text (a refusal)
  2  `rep1(2**62 + 1)` (list repeat)    CPython raises MemoryError() -> MemoryError, CPython's (empty) text
  3  `tdiv(2**53 + 1, 3)` (int `/`)     CPython returns the quotient -> OverflowError naming the true division
The twin-bearing js+wasm glue still re-runs the twin on any value (`big(2**62)` -> 2**64, CPython's value).
W1 r2 (Codex r1 SHOULD-FIX, #596 on EVERY host): the pip server's channel O (`status.channel_o_exception`) gives
code 2 the same outcome, `MemoryError` with CPython's empty message (`.detail` + a note carry the cause), through
`ServerKernel.call` and through the public `@wasm` decorator; codes 1 and 3 stay its loud OverflowError refusals.
`test_code2_is_one_outcome_on_every_host` pins (type, message) == CPython's across all of them.
Paired controls: the cause lookup cut (the shim text mutant; the glue `--test-fault ovf_cause_table_off`; pip's
cause value unrecognised) turns codes 2 and 3 back into the i64 text / an OverflowError -> RED.
"""
from __future__ import annotations

import re

import pytest

from conftest import REPO, gate
import _w1_hosts as H

SETTLE = REPO / "crates" / "pyths_codegen_wasm" / "src" / "settle_call.js"
KERNELS = """\
def big(a: int) -> int:
    return a * 4

def rep1(n: int) -> int:
    xs = [1.5]
    return len(xs * n)

def tdiv(a: int, b: int) -> float:
    return a / b
"""
# (fn, python args, the cause code the kernel sets)
SPOTS = [("big", (2**62,), 1), ("rep1", (2**62 + 1,), 2), ("tdiv", (2**53 + 1, 3), 3)]
TYPES = {"big": ["int"], "rep1": ["int"], "tdiv": ["int", "int"]}
CUT = ("    throw __pyOvfError(ovf);\n", "    throw __pyOvfError(1);\n")
I64_TEXT = "integer result exceeds the i64 range of the WASM fast path"


def _cpython(fn, args):
    ns: dict = {}
    exec(KERNELS, ns)  # noqa: S102 -- the SPOT kernels, the oracle
    try:
        return ("value", ns[fn](*args))
    except Exception as e:  # noqa: BLE001
        return ("raise", type(e).__name__, str(e))


def _enc(v: int) -> dict:
    return {"n": str(v)} if abs(v) <= 2**53 - 1 else {"big": str(v)}


def _expect(code: int, got: dict, fn: str, args) -> None:
    oracle = _cpython(fn, args)
    if code == 1:
        assert oracle == ("value", 2**64)
        assert got.get("err") == "OverflowError" and I64_TEXT in got["msg"] and got.get("ovf") == 1, got
    elif code == 2:
        assert oracle == ("raise", "MemoryError", ""), oracle
        assert got.get("err") == "MemoryError" and got["msg"] == "" and got.get("ovf") == 2, got
        assert "list repeat count out of range" in got.get("detail", "") and "i64" not in got["detail"], got
    else:
        assert oracle[0] == "value" and isinstance(oracle[1], float), oracle
        assert got.get("err") == "OverflowError" and "true division" in got["msg"] and got.get("ovf") == 3, got
        assert I64_TEXT not in got["msg"], got


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    d = tmp_path_factory.mktemp("w1ovf")
    (d / "k.ps").write_text(KERNELS, encoding="utf-8")
    H.compile_ps(d / "k.ps", d / "k.wasm", "wasm")
    H.compile_ps(d / "k.ps", d / "k.js", "js+wasm")
    H.rewire(d / "k.glue.js")
    (d / "edge").mkdir()
    H.compile_ps(d / "k.ps", d / "edge" / "k.js", "wasm-edge")
    return d


def _shim_spec(mode, shim, d):
    return {"mode": mode, "shim": str(shim), "calls": [
        {"wasm": str(d / "k.wasm"), "fn": fn, "types": TYPES[fn], "args": [_enc(a) for a in args],
         "opts": {"returnType": "float" if fn == "tdiv" else "int"}} for fn, args, _c in SPOTS]}


def _glue_spec(glue):
    return {"mode": "glue", "calls": [{"glue": str(glue), "fn": fn, "args": [_enc(a) for a in args]}
                                      for fn, args, _c in SPOTS]}


def test_table_is_pinned_by_value_to_abi_rs_and_status_py():
    from pythscribe.runtime import status
    js = SETTLE.read_text(encoding="utf-8")
    table = dict(re.findall(r'^\s+(\d+): \{ name: "(\w+)"', js[js.index("const __OVF_CAUSES"):], re.M)[:3])
    abi = (REPO / "crates" / "pyths_codegen_wasm" / "src" / "abi.rs").read_text(encoding="utf-8")
    rep = int(re.search(r"pub const OVF_LIST_REPEAT: i32 = (\d+);", abi).group(1))
    tdv = int(re.search(r"pub const OVF_INT_TRUEDIV: i32 = (\d+);", abi).group(1))
    assert (rep, tdv) == (status.OVF_LIST_REPEAT, status.OVF_INT_TRUEDIV) == (2, 3)
    assert table == {"1": "OverflowError", str(rep): "MemoryError", str(tdv): "OverflowError"}, table
    # every shim copy carries the one table verbatim (the settle block is synced; byte identity of the copies)
    texts = {k: p.read_text(encoding="utf-8") for k, p in H.SHIM_COPIES.items()}
    assert len(set(texts.values())) == 1
    block = js[js.index("// <settleCall:begin>"): js.index("// <settleCall:end>")]
    assert all(block in t for t in texts.values())


@pytest.mark.parametrize("copy", sorted(H.SHIM_COPIES))
def test_every_code_through_the_shim_node(built, copy, tmp_path):
    for (fn, args, code), got in zip(SPOTS, H.run_js(_shim_spec("shim", H.SHIM_COPIES[copy], built), tmp_path)):
        _expect(code, got, fn, args)


def test_every_code_through_the_shim_in_chromium(built, tmp_path):
    gate(H.browser_available(), "playwright (node) + Chromium are required for the browser leg")
    for (fn, args, code), got in zip(SPOTS, H.run_js(_shim_spec("browser", H.SHIM_COPIES["gradio"], built), tmp_path)):
        _expect(code, got, fn, args)


def test_every_code_through_the_built_gradio_chunk_in_chromium(built, tmp_path):
    gate(H.browser_available(), "playwright (node) + Chromium are required for the browser leg")
    chunk, names = H.gradio_chunk()
    spec = {**_shim_spec("browser", chunk, built), "names": names}
    for (fn, args, code), got in zip(SPOTS, H.run_js(spec, tmp_path)):
        _expect(code, got, fn, args)


def test_every_code_through_the_twinless_glue(built, tmp_path):
    for (fn, args, code), got in zip(SPOTS, H.run_js(_glue_spec(built / "edge" / "k.js"), tmp_path)):
        _expect(code, got, fn, args)


def test_the_twin_still_reruns_on_any_code(built, tmp_path):
    [r] = H.run_js({"mode": "glue", "calls": [{"glue": str(built / "k.glue.js"), "fn": "big",
                                               "args": [{"big": str(2**62)}]}]}, tmp_path)
    assert r == {"ok": {"big": str(2**64)}}, r


def test_control_shim_cause_lookup_cut_goes_red(built, tmp_path):
    text = H.SHIM_COPIES["ffi"].read_text(encoding="utf-8")
    assert text.count(CUT[0]) == 1, "the control's anchor drifted"
    mutant = tmp_path / "list_buffer.mjs"
    mutant.write_text(text.replace(*CUT), encoding="utf-8")
    res = H.run_js(_shim_spec("shim", mutant, built), tmp_path)
    assert [r.get("err") for r in res] == ["OverflowError"] * 3 and all(I64_TEXT in r["msg"] for r in res), res
    with pytest.raises(AssertionError):
        _expect(2, res[1], "rep1", SPOTS[1][1])
    with pytest.raises(AssertionError):
        _expect(3, res[2], "tdiv", SPOTS[2][1])


def test_control_glue_cause_lookup_cut_goes_red(built, tmp_path):
    tf = H.tf_pyths()
    (tmp_path / "edge").mkdir()
    H.compile_ps(built / "k.ps", tmp_path / "edge" / "k.js", "wasm-edge", tf, "ovf_cause_table_off")
    res = H.run_js(_glue_spec(tmp_path / "edge" / "k.js"), tmp_path)
    assert all(r.get("err") == "OverflowError" and I64_TEXT in r["msg"] for r in res), res


# ------------------------------------------------------------------------- W1 r2: the pip server (#596 everywhere)
def _server_outcome(thunk) -> dict:
    try:
        return {"ok": thunk()}
    except Exception as e:  # noqa: BLE001 -- the exception IS the observable
        r = {"err": type(e).__name__, "msg": str(e)}
        if getattr(e, "detail", None) is not None:
            r["detail"] = e.detail
        if getattr(e, "wasm_ovf", None) is not None:
            r["ovf"] = e.wasm_ovf
        return r


def _expect_server(code: int, got: dict, fn: str, args) -> None:
    oracle = _cpython(fn, args)
    if code == 2:
        _expect(2, got, fn, args)  # the JS hosts' predicate, verbatim: MemoryError, CPython's '' text
        return
    assert got.get("err") == "OverflowError" and got.get("ovf") == code and oracle[0] == "value", (got, oracle)
    assert ("i64 overflow" if code == 1 else "true division") in got["msg"], got


@pytest.fixture(scope="module")
def server(built):
    from pythscribe.runtime import ServerKernel, wasmtime_available
    gate(wasmtime_available(), "wasmtime-py is required for the server path")
    return ServerKernel.from_wasm(built / "k.wasm", name="w1ovf")


def _server_rows(server):
    return [_server_outcome(lambda fn=fn, args=args: server.call(fn, TYPES[fn], list(args),
                                                                 return_type="float" if fn == "tdiv" else "int").value)
            for fn, args, _c in SPOTS]


def test_every_code_through_the_server(server):
    for (fn, args, code), got in zip(SPOTS, _server_rows(server)):
        _expect_server(code, got, fn, args)


def test_code2_through_the_wasm_decorator(built, tmp_path, jit_cache, monkeypatch):
    """The public `@wasm` decorator (compile-on-first-call, server path): the list-repeat bound reaches the caller as
    CPython's `MemoryError()` from the WASM kernel, never rerouted to a value and never an OverflowError. The
    compiled path is PROVED (REVIEW.md, E3): the binding is on the server path, the Python body never ran, and the
    exception is channel O's (`.wasm_ovf == 2`, which no CPython re-run can carry)."""
    import importlib.util
    import sys
    from pythscribe.build import find_pyths
    gate(find_pyths().is_file(), "pyths compiler is required for compile-on-first-call")
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)   # the suite defaults compile-on-first-call OFF
    p = tmp_path / "w1ovfdeco.py"
    p.write_text("from __future__ import annotations\nfrom pythscribe import wasm\n\n@wasm\n"
                 + KERNELS[KERNELS.index("def rep1"):KERNELS.index("def tdiv")], encoding="utf-8")
    spec = importlib.util.spec_from_file_location("w1ovfdeco", p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["w1ovfdeco"] = mod
    spec.loader.exec_module(mod)
    from pythscribe import binding_of
    assert _server_outcome(lambda: mod.rep1(3)) == {"ok": 3}  # the first call compiles and binds the server path
    b = binding_of(mod.rep1)
    assert b.mode == "server" and b.server_calls == 1 and b.python_calls == 0, (b.mode, b.mode_reason, b.fallback_reason)
    got = _server_outcome(lambda: mod.rep1(2**62 + 1))
    _expect(2, got, "rep1", SPOTS[1][1])
    assert b.python_calls == 0, b.python_calls


def test_code2_is_one_outcome_on_every_host(built, server, tmp_path):
    """#596 resolved on every host: the list-repeat bound is (MemoryError, '') == CPython's on the shim (node), the
    twinless glue and the pip server."""
    want = _cpython("rep1", SPOTS[1][1])
    hosts = {
        "shim-node": H.run_js(_shim_spec("shim", H.SHIM_COPIES["ffi"], built), tmp_path)[1],
        "glue-edge": H.run_js(_glue_spec(built / "edge" / "k.js"), tmp_path)[1],
        "server": _server_rows(server)[1],
    }
    assert {h: ("raise", g.get("err"), g.get("msg")) for h, g in hosts.items()} == {h: want for h in hosts}, hosts


def test_control_server_cause_unrecognised_goes_red(server, monkeypatch):
    # paired control: pip with the list-repeat cause value unrecognised falls back to the generic i64 OverflowError;
    # the code-2 predicate must reject it
    from pythscribe.runtime import status
    monkeypatch.setattr(status, "OVF_LIST_REPEAT", 99)
    got = _server_rows(server)[1]
    assert got.get("err") == "OverflowError", got
    with pytest.raises(AssertionError):
        _expect_server(2, got, "rep1", SPOTS[1][1])
