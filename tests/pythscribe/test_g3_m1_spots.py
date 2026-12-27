"""G3 M1 behavioural SPOTs on the SHIPPED pip and browser-shim paths (PLAN_wasm_gate_g3 §2 C8/C9).

C8 (list repeat) -- an out-of-range repeat count sets channel O with the list-repeat cause value
(`abi.rs::OVF_LIST_REPEAT`). pip has no exact arm for `__ovf`: it never reruns the CPython body, it
raises CPython's own outcome for the call, `MemoryError()` with CPython's empty message (W1 #596: the
same type and text as the browser shim and the twinless glue; the cause rides on `.detail` and a note),
never a wrapped length. A count past the 32-bit heap that CPython could still allocate (e.g. 2**31
floats, 16 GiB) is the same loud one-directional trap.

C9 (argument aliasing) -- two list params bound to ONE caller object:
  * pip: a NON-mutated alias takes OD1(a) -- `ReprMismatch` from `ServerKernel.call`, so the
    `@wasm` decorator answers with the CPython body (exact: `a == b` on one object is True by
    identity, two `[nan]` buffers compare False). The MUTATED alias stays #494's loud refusal.
    Spine 2.7a: the write-back set is the module's `exports` row; `a == b` is a `ListCompare` escape, so
    the tabled row is conservative (`mutates = [0, 1]`) and the aliased call is #494's refusal there. The
    C9 pip arm (a non-mutated pair) is exercised on the TABLE-LESS (v0.2.9) form of the same module, whose
    write-back set is the caller's `read_back=()`.
  * browser shim (`list_buffer.mjs`, all three shipped copies): the same list, or overlapping
    `Float64Array` views of one buffer, is a loud TypeError (no twin on that path).
Each arm ships its paired negative control: the no-scan mutant (pip: PYTHSCRIBE_TEST_FAULT
`no_alias_scan`; shim: the guard textually disabled) returns the silent wrong value.
"""
from __future__ import annotations

import importlib.util
import json
import math
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate, gate_import, gate_node

wasmtime = gate_import("wasmtime")

from pythscribe.build import find_pyths  # noqa: E402
from pythscribe.runtime import ReprMismatch, ServerKernel, wasmtime_available  # noqa: E402
from pythscribe.runtime import status as _status  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SHIM_COPIES = (
    "pythscribe/ffi/list_buffer.mjs",
    "pythscribe/gradio/wasm_function/frontend/list_buffer.mjs",
    "pythscribe/streamlit/wasm_component/list_buffer.mjs",
)
SHIM_GUARD = "if (__gAliased(xs)) throw new __pyTypeError(`pythscribe ffi: ${fn}: list arguments alias one object"  # #493b Mb1a: no frozen branch; n645b: xs built by __pyPush

KERNEL_SRC = """\
def alias_eq(a: list[float], b: list[float]) -> bool:
    return a == b

def wr(a: list[float], b: list[float]) -> float:
    a[0] = 1.0
    return b[0]

def rep1(n: int) -> int:
    xs = [1.5]
    return len(xs * n)
"""

LIST_REPEAT_MSG = "list repeat count out of range for the WASM fast path"


def _cpython(src: str, fn: str, *args):
    ns: dict = {}
    exec(src, ns)  # noqa: S102 -- the kernel source above, the CPython oracle
    return ns[fn](*args)


@pytest.fixture(scope="module")
def wasm_path(tmp_path_factory) -> Path:
    gate(find_pyths().is_file(), "pyths compiler is required")
    d = tmp_path_factory.mktemp("g3m1")
    src = d / "k.ps"
    src.write_text(KERNEL_SRC)
    wasm = d / "k.wasm"
    r = subprocess.run([str(find_pyths()), "compile", str(src), "--target", "wasm", "-o", str(wasm)],
                       capture_output=True, text=True)
    assert r.returncode == 0, f"pyths compile failed: {r.stderr}\n{r.stdout}"
    return wasm


@pytest.fixture(scope="module")
def tableless(wasm_path) -> ServerKernel:
    """The v0.2.9 (pre-2.7a, table-less) form of the module: the caller's `read_back` is the write-back set."""
    data = wasm_path.read_bytes()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _abi_helpers import rewrite_abi_section
    return ServerKernel(rewrite_abi_section(data, exports=None), name="k-v029")


@pytest.fixture(scope="module")
def kernel(wasm_path) -> ServerKernel:
    gate(wasmtime_available(), "wasmtime-py is required for the server path")
    k = ServerKernel.from_wasm(wasm_path, name="k")
    for fn in ("alias_eq", "wr", "rep1"):
        assert fn in k.exports, f"{fn} not WASM-admitted: {k.exports}"
    return k


# ---------------------------------------------------------------------------------------- C8

def test_ovf_list_repeat_value_is_pinned_to_abi_rs():
    text = (REPO / "crates/pyths_codegen_wasm/src/abi.rs").read_text(encoding="utf-8")
    m = re.search(r"pub const OVF_LIST_REPEAT: i32 = (\d+);", text)
    assert m, "abi.rs lost OVF_LIST_REPEAT"
    assert int(m.group(1)) == _status.OVF_LIST_REPEAT
    assert _status.OVF_LIST_REPEAT not in (0, 1), "must differ from 'no overflow' and an i64 overflow"


def _rep1_outcome(kernel, n):
    try:
        return ("value", kernel.call("rep1", ["int"], [n], return_type="int").value)
    except (OverflowError, MemoryError) as e:
        assert getattr(e, "wasm_channel", None) == "O", vars(e)
        return (type(e).__name__, str(e), getattr(e, "detail", None))


@pytest.mark.parametrize("n", [2**53 + 1, 2**62 + 1])
def test_pip_c8_out_of_range_repeat_is_cpythons_memoryerror(kernel, n):
    # CPython: `MemoryError()` (empty message); W1 #596: pip raises the same type AND message
    with pytest.raises(MemoryError) as ei:
        _cpython(KERNEL_SRC, "rep1", n)
    kind, msg, detail = _rep1_outcome(kernel, n)
    assert (kind, msg) == ("MemoryError", str(ei.value)) == ("MemoryError", ""), (n, kind, msg)
    assert LIST_REPEAT_MSG in detail and "i64 overflow" not in detail, detail


def test_pip_c8_past_the_heap_is_loud_never_wrapped(kernel):
    # 2**31 floats: CPython allocates 16 GiB (not run here); the 32-bit heap cannot -> loud, and
    # never the v0.2.9 wrapped length (i32.wrap_i64(2**31) is negative -> 0)
    kind, msg, detail = _rep1_outcome(kernel, 2**31)
    assert (kind, msg) == ("MemoryError", "") and LIST_REPEAT_MSG in detail, (kind, msg, detail)


@pytest.mark.parametrize("n", [0, 1, 3, -2, -(2**63)])
def test_pip_c8_in_range_repeat_equals_cpython(kernel, n):
    assert _rep1_outcome(kernel, n) == ("value", _cpython(KERNEL_SRC, "rep1", n))


def test_pip_c8_control_message_discrimination_goes_red(kernel, monkeypatch):
    # paired control: with the cause value unrecognised, pip falls back to the generic i64
    # message -- the SPOT predicate above must reject it
    monkeypatch.setattr(_status, "OVF_LIST_REPEAT", 99)
    kind, msg, detail = _rep1_outcome(kernel, 2**62 + 1)
    assert kind == "OverflowError" and detail is None  # the C8 predicate (MemoryError, '') rejects it
    assert LIST_REPEAT_MSG not in msg and "i64 overflow" in msg, msg


# ---------------------------------------------------------------------------------------- C9 pip

def test_pip_c9_nonmutated_alias_takes_od1a(tableless):
    x = [math.nan]
    assert _cpython(KERNEL_SRC, "alias_eq", x, x) is True     # one object: identity
    # two DISTINCT nan objects (`[math.nan] == [math.nan]` is True: the element identity shortcut)
    assert _cpython(KERNEL_SRC, "alias_eq", [float("nan")], [float("nan")]) is False
    with pytest.raises(ReprMismatch):
        tableless.call("alias_eq", ["list[float]", "list[float]"], [x, x], return_type="bool")
    # distinct objects still cross and compute
    r = tableless.call("alias_eq", ["list[float]", "list[float]"], [[float("nan")], [float("nan")]], return_type="bool")
    assert r.value is False


def test_pip_c9_tabled_escaping_row_makes_the_alias_a_494_refusal(kernel):
    from pythscribe.runtime import PythscribeAliasingError
    assert kernel.exports_table["alias_eq"]["mutates"] == [0, 1]  # ListCompare: conservative
    x = [math.nan]
    with pytest.raises(PythscribeAliasingError):
        kernel.call("alias_eq", None, [x, x])
    assert kernel.call("alias_eq", None, [[float("nan")], [float("nan")]]).value is False


def test_pip_c9_control_no_scan_goes_red(tableless, monkeypatch):
    # paired control: without the scan the aliased pair is marshalled apart -> a silent False
    # where CPython answers True
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "no_alias_scan")
    x = [math.nan]
    r = tableless.call("alias_eq", ["list[float]", "list[float]"], [x, x], return_type="bool")
    assert r.value is False and _cpython(KERNEL_SRC, "alias_eq", x, x) is True


DECO_SRC = """def first2(a: list[float], b: list[float]) -> float:
    return a[0] + b[0]
"""


@pytest.fixture(scope="module")
def wasm_module(tmp_path_factory):
    """A read-only two-list kernel through the PUBLIC `@wasm` decorator (compile-on-first-call,
    server path). (`a == b` on list params never binds the server path: a list param may only be
    indexed / iterated there, so the identity-observable `==` shape is reachable via
    `ServerKernel.call` above; here the SPOT is WHICH arm ran the aliased call.)"""
    gate(wasmtime_available(), "wasmtime-py is required for the server path")
    gate(find_pyths().is_file(), "pyths compiler is required for compile-on-first-call")
    d = tmp_path_factory.mktemp("g3m1mod")
    mod_path = d / "kmodg3m1.py"
    mod_path.write_text("from __future__ import annotations\nfrom pythscribe import wasm\n\n@wasm\n" + DECO_SRC)
    spec = importlib.util.spec_from_file_location("kmodg3m1", mod_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["kmodg3m1"] = mod
    try:
        spec.loader.exec_module(mod)
        assert mod.first2([1.0], [2.0]) == 3.0  # warm the server binding with distinct args
        from pythscribe import binding_of
        b = binding_of(mod.first2)
        assert b.mode == "server", f"first2 must bind the server path (got {b.mode}: {b.mode_reason})"
        yield mod
    finally:
        sys.modules.pop("kmodg3m1", None)


def _arm_of(fn, *args):
    """(value, arm): the binding's (python_calls, server_calls) delta names the arm that ran."""
    from pythscribe import binding_of
    b = binding_of(fn)
    p0, s0 = b.counts()
    v = fn(*args)
    p1, s1 = b.counts()
    assert (p1 - p0) + (s1 - s0) == 1, ((p0, s0), (p1, s1))
    return v, ("cpython" if p1 > p0 else "wasm")


def test_pip_c9_decorator_aliased_call_runs_the_cpython_body(wasm_module):
    x = [1.5]
    assert _arm_of(wasm_module.first2, x, x) == (3.0, "cpython")          # OD1(a)
    assert _arm_of(wasm_module.first2, [1.5], [1.5]) == (3.0, "wasm")     # distinct: the fast path


def test_pip_c9_decorator_control_no_scan_goes_red(wasm_module, monkeypatch):
    # paired control: without the scan the aliased pair crosses the WASM boundary marshalled apart
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "no_alias_scan")
    x = [1.5]
    assert _arm_of(wasm_module.first2, x, x) == (3.0, "wasm")


# ---------------------------------------------------------------------------------------- C9 shim

RUNNER = r"""
import { readFileSync } from "node:fs";
const [shim, wasm] = process.argv.slice(2);
const m = await import(new URL("file:///" + shim.replace(/\\/g, "/")).href);
const k = await m.instantiate(readFileSync(wasm));
const out = {};
const run = (key, fn, types, args, opts) => {
  try { const r = m.call(k, fn, types, args, opts); out[key] = { value: r.value }; }
  catch (e) { out[key] = { raise: e.name, msg: String(e.message) }; }
};
const x = [NaN];
run("same_list", "alias_eq", ["list[float]", "list[float]"], [x, x], { returnType: "bool" });
run("distinct", "alias_eq", ["list[float]", "list[float]"], [[NaN], [NaN]], { returnType: "bool" });
const f = new Float64Array([0.0, 0.0]);
run("overlap_views", "wr", ["list[float]", "list[float]"], [f.subarray(0, 1), f.subarray(0, 2)],
    { readBack: [0], returnType: "float" });
const g = new Float64Array([0.0, 0.0]);
run("disjoint_views", "wr", ["list[float]", "list[float]"], [g.subarray(0, 1), g.subarray(1, 2)],
    { readBack: [0], returnType: "float" });
console.log(JSON.stringify(out));
"""


def _run_shim(node: str, shim: Path, wasm: Path, d: Path) -> dict:
    runner = d / "g3m1_shim_runner.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    r = subprocess.run([node, str(runner), str(shim), str(wasm)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("copy", SHIM_COPIES)
def test_shim_c9_alias_is_a_loud_typeerror(copy, wasm_path, tmp_path):
    node = gate_node()
    out = _run_shim(node, REPO / copy, wasm_path, tmp_path)
    for key in ("same_list", "overlap_views"):
        assert out[key].get("raise") == "TypeError" and "alias one object" in out[key]["msg"], (key, out)
    # over-refusal controls: distinct objects / disjoint views compute (CPython: False / 0.0)
    assert out["distinct"] == {"value": False}, out
    assert out["disjoint_views"] == {"value": 0.0}, out


def test_shim_c9_control_no_scan_goes_red(wasm_path, tmp_path):
    node = gate_node()
    text = (REPO / SHIM_COPIES[0]).read_text(encoding="utf-8")
    assert text.count(SHIM_GUARD) == 1, "the shim's alias guard moved; update the mutant"
    mutant = tmp_path / "list_buffer.mjs"
    mutant.write_text(text.replace(SHIM_GUARD, SHIM_GUARD.replace("if (", "if (false && ", 1)),
                      encoding="utf-8")
    out = _run_shim(node, mutant, wasm_path, tmp_path)
    # silent wrong values: CPython answers True (one object) and 1.0 (a[0] = 1.0 is b[0])
    assert out["same_list"] == {"value": False}, out
    assert out["overlap_views"] == {"value": 0.0}, out
