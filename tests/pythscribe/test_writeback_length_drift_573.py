"""Issue #573 -- the `list[...]` write-back must re-read the WASM list header length.

The write-back (pip `_Instance.call`, both arms, and the `list_buffer.mjs` shim, all three copies)
unpacked `len(caller_list)` elements and never re-read the header the module wrote. A kernel whose
escape changes the list's length (the WASM `append` lowering bumps the header in place) therefore
returned the caller's list at its OLD length: a silent wrong value.

ONE rule, both hosts: a header length that differs from the caller's length is REFUSED with the
named finding `writeback-length-drift` (pip `WritebackLengthDrift`, shim `Error.finding`), checked
for every read-back list BEFORE any caller list is mutated. Not resized: the caller packs
`capacity == length`, and `append` has no resize, so the appended element is stored PAST the
caller's buffer -- memory the caller does not own (`test_573_appended_element_lands_outside_the_
callers_buffer` pins that it can overwrite a sibling buffer's header).

Witness: RS-2 `shadow_len_append` (`def len(xs): xs.append(9); return 0`, the kernel returns
`len(p)`). The shipped auto-router keeps `list.append` off the WASM whitelist, so the module is
built from WAT whose body is the shipped `append` lowering verbatim (pyths_codegen_wasm emit.rs,
"append": store at `p + 8 + len*8`, then `len += 1`) and stamped with this runtime's ABI contract.
That is exactly the raw-API exposure the issue names (`ServerKernel.call(read_back=[0])`, and the
shim's `call(..., {readBack: [0]})`).

Paired negative controls (validation d'): with the ONE check disabled (pip: `_check_writeback_length`
monkeypatched to a no-op; shim: the check block cut out of the served copy) the SAME call returns
silently with 8 elements where CPython has 9 -- RED; and a length-PRESERVING out-param write is
still written back (the check is not an over-broad refusal).
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import REPO, gate_import, gate_node
from _abi_helpers import stamped_probe_from_wat

SHIMS = {
    "ffi": REPO / "pythscribe" / "ffi" / "list_buffer.mjs",
    "streamlit": REPO / "pythscribe" / "streamlit" / "wasm_component" / "list_buffer.mjs",
    "gradio": REPO / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs",
}

# the shipped `list.append` lowering, verbatim in shape (emit.rs "append"), as a 1-list kernel, a
# frozen-arm (Array + list) kernel, a two-list kernel, and a length-preserving out-param write
WAT = r"""
(module
  (memory (export "memory") 1)
  (global $hp (export "__heap_ptr") (mut i32) (i32.const 1024))
  (func (export "__alloc") (param $n i32) (result i32) (local $p i32)
    global.get $hp local.set $p
    global.get $hp local.get $n i32.add global.set $hp
    local.get $p)
  (func $append9 (param $p i32)
    local.get $p i32.const 8 i32.add
    local.get $p i32.load i32.const 8 i32.mul i32.add
    i64.const 9 i64.store
    local.get $p local.get $p i32.load i32.const 1 i32.add i32.store)
  (func (export "shadow_len_append") (param $p i32) (result i64)
    local.get $p call $append9
    i64.const 0)
  (func (export "append_frozen") (param $a i32) (param $p i32) (result i64)
    local.get $p call $append9
    i64.const 0)
  (func (export "append_first_of_two") (param $p i32) (param $q i32) (result i64)
    local.get $p call $append9
    local.get $q i32.load i64.extend_i32_s)
  (func (export "touch") (param $p i32) (result i64)
    local.get $p i32.const 8 i32.add i64.const 7 i64.store
    i64.const 0)
)
"""

PY_SRC = """
def len(xs):
    xs.append(9)
    return 0

def shadow_len_append(p):
    return len(p)
"""
XS = [1, 2, 3, 4, 5, 6, 7, 8]


def cpython_witness() -> tuple[int, list[int]]:
    ns: dict = {}
    exec(compile(PY_SRC, "<rs2>", "exec"), ns)
    xs = list(XS)
    return ns["shadow_len_append"](xs), xs


@pytest.fixture(scope="module")
def wasm_bytes() -> bytes:
    gate_import("wasmtime")
    return stamped_probe_from_wat(WAT)


@pytest.fixture()
def kernel(wasm_bytes):
    from pythscribe.runtime import ServerKernel

    return ServerKernel.from_wasm(wasm_bytes, name="rs2")


def test_573_cpython_oracle_grows_the_list():
    value, xs = cpython_witness()
    assert value == 0 and xs == XS + [9]


# ------------------------------------------------------------------------------------------- pip
def test_573_pip_raw_read_back_refuses_length_drift(kernel):
    from pythscribe.runtime import ServerFfiError, WritebackLengthDrift

    xs = list(XS)
    with pytest.raises(WritebackLengthDrift) as ei:
        kernel.call("shadow_len_append", ["list[int]"], [xs], read_back=[0], return_type="int")
    assert ei.value.finding == "writeback-length-drift"
    assert "writeback-length-drift" in str(ei.value) and "8 element(s)" in str(ei.value) and "says 9" in str(ei.value)
    assert isinstance(ei.value, ServerFfiError)
    assert xs == XS, "a refusal writes NOTHING back (never a truncated or partial list)"
    # the instance is released cleanly: the next (length-preserving) call works and writes back
    ys = list(XS)
    r = kernel.call("touch", ["list[int]"], [ys], read_back=[0], return_type="int")
    assert r.value == 0 and ys == [7] + XS[1:]


def test_573_pip_frozen_arm_refuses_length_drift(kernel):
    """An ARRAY kernel (an Array param in the signature) reads lists back through the ONE
    guarded path (#493b Mb1a deleted the frozen arm); the ONE check runs before it too."""
    gate_import("numpy")
    import numpy as np

    from pythscribe.runtime import WritebackLengthDrift

    xs = list(XS)
    with pytest.raises(WritebackLengthDrift):
        kernel.call("append_frozen", ["Array[int64]", "list[int]"], [np.zeros(2, dtype=np.int64), xs],
                    read_back=[1], return_type="int")
    assert xs == XS


def test_573_pip_all_or_nothing_across_read_back_lists(kernel):
    """Two read-back lists, the FIRST drifts: the check runs for every list before any is mutated,
    so the second (unchanged-length) list is not written back either."""
    from pythscribe.runtime import WritebackLengthDrift

    xs, ys = list(XS), [5, 6]
    with pytest.raises(WritebackLengthDrift):
        kernel.call("append_first_of_two", ["list[int]", "list[int]"], [xs, ys], read_back=[0, 1], return_type="int")
    assert xs == XS and ys == [5, 6]


def test_573_appended_element_lands_outside_the_callers_buffer(kernel):
    """Why the rule is REFUSE, not resize: the caller's list is packed with capacity == length, so
    the appended element is stored past its buffer -- here onto the NEXT list param's header, which
    the kernel then reads back as that list's length (9, not 2). A resize would read memory the
    caller never owned."""
    xs, ys = list(XS), [5, 6]
    r = kernel.call("append_first_of_two", ["list[int]", "list[int]"], [xs, ys], read_back=[], return_type="int")
    assert r.value == 9, f"the appended element overwrote the sibling buffer's header (got {r.value})"


def test_573_negative_control_without_the_check_the_list_stays_short(kernel, monkeypatch):
    """With the ONE check disabled, the same raw call returns silently with the OLD length: RED vs
    CPython. Proves the witness is discriminating and the check is load-bearing."""
    import pythscribe.runtime as rt

    monkeypatch.setattr(rt, "_check_writeback_length", lambda *a: None)
    xs = list(XS)
    r = kernel.call("shadow_len_append", ["list[int]"], [xs], read_back=[0], return_type="int")
    _, want = cpython_witness()
    assert r.value == 0
    assert xs == XS and xs != want, "without the check the write-back is the pre-#573 silent wrong value"


# ------------------------------------------------------------------------------------------ shim
RUNNER = r"""
import { readFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
const spec = JSON.parse(await readFile(process.argv[2], "utf8"));
const mod = await import(pathToFileURL(spec.module).href);
const k = await mod.instantiate(spec.wasm);
const out = [];
for (const c of spec.calls) {
  const args = c.args.map((a) => (Array.isArray(a) ? a.slice() : a));
  try {
    const r = mod.call(k, c.fn, c.param_types, args, { readBack: c.read_back, returnType: "int" });
    out.push({ ok: true, value: r.value, args });
  } catch (e) {
    out.push({ ok: false, finding: e.finding ?? null, message: String(e.message), args });
  }
}
process.stdout.write(JSON.stringify(out));
"""

CHECK_BEGIN = "    // #573: the ONE list-header check"
CHECK_END = "    for (let q = 0; q < readBack.length; q++) {\n      const i = readBack[q];\n      const p = ptrs[i];"


def without_check(js: str) -> str:
    js = js.replace("\r\n", "\n")
    a = js.index(CHECK_BEGIN)
    b = js.index(CHECK_END)
    assert a < b
    return js[:a] + js[b:]


def run_shim(tmp: Path, copy: str, wasm: bytes, calls, mutate=None) -> list[dict]:
    node = gate_node()
    d = tmp / f"shim_{copy}_{'mut' if mutate else 'shipped'}"
    d.mkdir(parents=True, exist_ok=True)
    js = SHIMS[copy].read_text(encoding="utf-8")
    (d / "list_buffer.mjs").write_text(mutate(js) if mutate else js, encoding="utf-8")
    (d / "k.wasm").write_bytes(wasm)
    (d / "run.mjs").write_text(RUNNER, encoding="utf-8")
    (d / "spec.json").write_text(json.dumps({"module": str(d / "list_buffer.mjs"), "wasm": str(d / "k.wasm"), "calls": calls}), encoding="utf-8")
    r = subprocess.run([node or shutil.which("node"), "--no-warnings", str(d / "run.mjs"), str(d / "spec.json")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


CALLS = [
    {"fn": "shadow_len_append", "param_types": ["list[int]"], "args": [XS], "read_back": [0]},
    {"fn": "touch", "param_types": ["list[int]"], "args": [XS], "read_back": [0]},
    {"fn": "append_first_of_two", "param_types": ["list[int]", "list[int]"], "args": [XS, [5, 6]], "read_back": [0, 1]},
]


def test_573_shim_copies_are_identical():
    texts = {k: p.read_bytes() for k, p in SHIMS.items()}
    assert len(set(texts.values())) == 1, "the three list_buffer.mjs copies must stay byte-identical"


@pytest.mark.parametrize("copy", sorted(SHIMS))
def test_573_shim_refuses_length_drift(tmp_path, wasm_bytes, copy):
    drift, touch, two = run_shim(tmp_path, copy, wasm_bytes, CALLS)
    assert not drift["ok"] and drift["finding"] == "writeback-length-drift", drift
    assert "says 9" in drift["message"] and drift["args"][0] == XS, "nothing written back"
    assert touch["ok"] and touch["args"][0] == [7] + XS[1:], "a length-preserving write is still written back"
    assert not two["ok"] and two["finding"] == "writeback-length-drift"
    assert two["args"] == [XS, [5, 6]], "all-or-nothing: no read-back list is mutated"


@pytest.mark.parametrize("copy", sorted(SHIMS))
def test_573_shim_negative_control_without_the_check(tmp_path, wasm_bytes, copy):
    drift, touch, _ = run_shim(tmp_path, copy, wasm_bytes, CALLS, mutate=without_check)
    _, want = cpython_witness()
    assert drift["ok"] and drift["args"][0] == XS and drift["args"][0] != want, \
        "without the check the shim returns the pre-#573 silent wrong value (old length)"
    assert touch["ok"]
