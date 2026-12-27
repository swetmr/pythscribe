"""v0.2.10 data-engine spine, M1 -- the cross-adapter error contract on the EXISTING scalar paths
(spec `specs/23-09-26-lib-data-engine-spine/`, plan §M1, R-A3-5..R-A3-9, validation V-F1..V-F4;
closes #521: write back THEN raise, on every host).

The ONE settle order lives in two bound places: `pythscribe.runtime.status.settle` (pip/wasmtime) and
the JS `settleCall` body, single-sourced in `crates/pyths_codegen_wasm/src/settle_call.js` and carried
by FIVE JS copies: the emitted npm glue (`include_str!`), the three `list_buffer.mjs` shims
(`scripts/sync_settle_call.py`) and the built Gradio chunk (a minify-free Vite rebuild).

Hosts ("arms") driven here, each through its SHIPPED code:
  pip     the direct `@wasm` server path (wasmtime; `runtime.status.settle`)
  glue    the npm `js+wasm` glue under node (has the exact JS twin: `fallback`)
  edge    the twin-less glue targets under node: `--target wasi`, Workers (`wasm-edge`), Deno
  shim:*  the three `list_buffer.mjs` copies under node -- `ffi` (the browser shim / direct runner),
          `streamlit` (the Streamlit callback's in-tab loader), `gradio` (the Gradio callback's source)
  chromium:shim / chromium:chunk   the browser shim and the BUILT Gradio chunk in Playwright Chromium
The Streamlit/Gradio "callbacks" run their kernel in the tab through exactly these shim copies (the
server only ships the wasm), so the copies ARE those adapters' settle paths.

Mutation controls (V-EH-M, the M1 rows): the JS body faults come from ONE authority, the
`test-faults` `pyths` (`--test-fault NAME`, never in a release binary): its emitted
`<settleCall:begin>..<settleCall:end>` region is served in place of the shipped one (glue, shim copy
or chunk). The pip faults are `PYTHSCRIBE_TEST_FAULT` in `runtime/status.py`.
"""
from __future__ import annotations

import functools
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from conftest import REPO, gate, gate_import, gate_node, import_module_from
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from pythscribe.build import BuildError, build_kernel, find_pyths

SETTLE_SRC = REPO / "crates" / "pyths_codegen_wasm" / "src" / "settle_call.js"
SHIMS = {
    "ffi": REPO / "pythscribe" / "ffi" / "list_buffer.mjs",
    "streamlit": REPO / "pythscribe" / "streamlit" / "wasm_component" / "list_buffer.mjs",
    "gradio": REPO / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs",
}
CHUNK_DIR = REPO / "pythscribe" / "gradio" / "wasm_function" / "backend" / "gradio_wasmfunction" / "templates" / "component"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "settle_call_m1"
BEGIN, END = "// <settleCall:begin>", "// <settleCall:end>"
I64 = 2**63

# EH-free-by-construction list kernels (no pooled string: the shims' list marshaller needs the
# 8-aligned heap a string pool would shift). `raise ValueError` (no message) flips `needs_errors`
# ON so `xs[10]` sets IndexError in the status record instead of trapping.
KERNEL_LIST = """
def f(out: list[int], xs: list[int]) -> int:
    out[0] = out[0] + 1
    if len(xs) > 1000:
        raise ValueError
    return xs[10]

def f1(out: list[int], xs: list[int]) -> int:
    out[0] = 1
    if len(xs) > 1000:
        raise ValueError
    return xs[10]

def tr(out: list[int], x: int) -> int:
    out[0] = 1
    return 10 // x

def ov(out: list[int], x: int) -> int:
    out[0] = 1
    return x * 4611686018427387904

def plist(xs: list[int]) -> int:
    return xs[0]

def plist_out(out: list[int], xs: list[int]) -> int:
    out[0] = 1
    return xs[0]

def probe(x: int) -> int:
    return x

def spin(out: list[int], n: int) -> int:
    out[0] = 1
    s = 0
    for i in range(n):
        s = s + i
    return s

def asum(a: Array[int64]) -> int:
    s = 0
    for i in range(len(a)):
        s = s + a[i]
    return s
"""
# the V-F1 raising kernel (a) -- a pooled message literal, scalar-only
KERNEL_RAISE = """
def g(x: int) -> int:
    if x > 0:
        raise ValueError("bad")
    return x

def h(out: list[int], __twin: int, __a: int, __r: int) -> int:
    out[0] = __twin
    return __twin + __a + __r
"""
# an EH-free module: no `needs_errors` -> no __err_code/__err_msg exports (the r9 SF2 entry guard)
KERNEL_EHFREE = """
def add(a: int, b: int) -> int:
    return a + b
"""


def _defs(src: str, *names: str) -> str:
    """The named top-level defs of `src`, byte-for-byte (no new kernel text: the spine 2.7a oracle corpus
    already carries each one)."""
    blocks = ("\n" + src).split("\ndef ")[1:]
    picked = ["def " + b.rstrip() + "\n" for b in blocks if b.split("(", 1)[0] in names]
    assert len(picked) == len(names), names
    return "\n" + "\n".join(picked)


# the V-F3 TRAP witness: a GENUINE wasm trap. `tr` (`10 // x`) used to be it, but spine M3 (bbce8ad7)
# made `int // 0` / `int % 0` raise CPython's ZeroDivisionError through the one raise primitive (never
# the i64 div trap), so `tr` is now a write-back-THEN-raise SPOT (ZDIV below, CPython [1, 0]). The trap
# row is `plist_out` UNMODIFIED, built ALONE: a module with no error infra (`needs_errors` off) lowers an
# out-of-bounds index to `unreachable` (emit_index_oob), a WebAssembly.RuntimeError on every host. The
# build fixture asserts that premise (no `__err_code` in m1t).
KERNEL_TRAP = _defs(KERNEL_LIST, "plist_out")


# ------------------------------------------------------------------------------------ provisioning
def _tf_pyths() -> Path:
    cand = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or str(
        REPO / "target" / "test-faults" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    gate(Path(cand).is_file(), f"the test-faults pyths (cargo build --release --bin pyths --features "
                               f"pyths_cli/test-faults --target-dir target/test-faults) is a REQUIRED oracle: {cand}")
    return Path(cand)


def _release_pyths() -> Path:
    try:
        return find_pyths()
    except BuildError as e:
        gate(False, str(e))
        raise


def _region(text: str) -> str:
    text = text.replace("\r\n", "\n")
    assert text.count(BEGIN) == 1 and text.count(END) == 1, "exactly one settleCall region"
    return text[text.index(BEGIN): text.index(END) + len(END)]


@pytest.fixture(scope="module")
def build(tmp_path_factory):
    gate_node()
    pyths = _release_pyths()
    root = tmp_path_factory.mktemp("m1")
    arts = {}
    for name, src in (("m1l", KERNEL_LIST), ("m1r", KERNEL_RAISE), ("m1e", KERNEL_EHFREE), ("m1t", KERNEL_TRAP)):
        p = root / f"{name}.ps"
        p.write_text(src, encoding="utf-8")
        arts[name] = build_kernel(p, name, src, pyths=pyths, force=True, quiet=True)
    # the TRAP witness's premise (else the row would silently test a Python-level raise instead)
    has_err = {n: b"__err_code" in next(arts[n].dir.glob("*.wasm")).read_bytes() for n in ("m1l", "m1t")}
    assert has_err == {"m1l": True, "m1t": False}, f"m1t must be EH-free (and m1l not): {has_err}"
    edges = {}
    for tgt in ("wasi", "wasm-edge", "deno"):
        for name in ("m1l", "m1t"):
            d = root / f"edge-{tgt}-{name}"
            d.mkdir()
            r = subprocess.run([str(pyths), "compile", str(root / f"{name}.ps"), "--target", tgt, "-o", str(d / f"{name}.js")],
                               capture_output=True, text=True)
            assert r.returncode == 0, r.stderr
            edges[tgt if name == "m1l" else f"{tgt}:{name}"] = d / f"{name}.js"
    return {"root": root, "arts": arts, "edges": edges, "pyths": pyths}


@functools.lru_cache(maxsize=None)
def fault_region(fault: str) -> str:
    """The settleCall region the test-faults `pyths` emits under `--test-fault <fault>` (the ONE
    mutation authority for every JS copy)."""
    tf = _tf_pyths()
    d = Path(os.environ.get("TMP", "/tmp")) / f"pyths_m1_fault_{os.getpid()}_{fault}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "t.ps").write_text("def t(x: int) -> int:\n    return x\n", encoding="utf-8")
    r = subprocess.run([str(tf), "--test-fault", fault, "compile", str(d / "t.ps"), "--target", "js+wasm", "-o", str(d / "t.js")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    reg = _region((d / "t.glue.js").read_text(encoding="utf-8"))
    shutil.rmtree(d, ignore_errors=True)
    assert reg != _region(SETTLE_SRC.read_text(encoding="utf-8")), f"fault {fault} emitted the shipped body"
    return reg


def serve_with_fault(text: str, fault: str | None) -> str:
    """A JS copy (glue / shim) with its settleCall region replaced by the faulted one."""
    if fault is None:
        return text
    return text.replace("\r\n", "\n").replace(_region(text), fault_region(fault), 1)


# ------------------------------------------------------------------------------------- JS runners
# ONE call protocol for node and Chromium. Args: plain JSON, or {"big": "<dec>"} (BigInt), {"nan": 1},
# {"list": [...]} (a JS array), {"f64arr": [...]}, {"i64arr": [...]}. Each result carries the
# caller's args AFTER the call (the aliasing witness) and the harness counters (__kc = kernel-export
# calls, __tc = twin calls; instrumented into the served glue).
RUN_CORE = r"""
const dec = (a) => {
  if (a === null || typeof a !== "object") return a;
  if ("big" in a) return BigInt(a.big);
  if ("nan" in a) return NaN;
  if ("list" in a) return a.list.map(dec);
  if ("f64arr" in a) return Float64Array.from(a.f64arr);
  if ("i64arr" in a) return BigInt64Array.from(a.i64arr.map((x) => BigInt(x)));
  throw new Error("bad arg " + JSON.stringify(a));
};
const enc = (v) => typeof v === "bigint" ? { big: v.toString() }
  : (typeof v === "number" && Number.isNaN(v)) ? { nan: 1 }
  : v === undefined ? { undef: 1 }
  : (Array.isArray(v) || ArrayBuffer.isView(v)) ? Array.from(v, enc) : v;
function runCalls(api, calls) {
  const res = [];
  for (const c of calls) {
    const args = c.args.map(dec);
    globalThis.__kc = 0; globalThis.__tc = 0;
    let r;
    try { r = { ok: true, value: enc(api(c, args)) }; }
    catch (e) { r = { ok: false, name: e && e.name, message: e && e.message, ctor: e && e.constructor && e.constructor.name, isRange: e instanceof RangeError }; }
    r.args = args.map(enc); r.kc = globalThis.__kc; r.tc = globalThis.__tc;
    res.push(r);
  }
  return res;
}
"""

NODE_RUNNER = RUN_CORE + r"""
import { readFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
const spec = JSON.parse(await readFile(process.argv[2], "utf8"));
if (spec.deno) globalThis.Deno = { readFile: async (u) => new Uint8Array(await readFile(u)) };
const mod = await import(pathToFileURL(spec.module).href);
let api;
if (spec.mode === "shim") {
  const k = await mod.instantiate(spec.wasm);
  const escape = spec.escape_after || null;
  if (escape) {  // V-F2: the call runs (sets its status), then a non-status throw escapes callFn
    const real = k.exports;
    const fake = Object.create(null);
    for (const n of Object.keys(real)) fake[n] = real[n];
    let armed = true;
    fake[escape] = (...a) => { const v = real[escape](...a); if (armed) { armed = false; throw new InternalHarnessError("escaped after the call"); } return v; };
    k.exports = fake;
  }
  api = (c, args) => mod.call(k, c.fn, c.param_types, args, { readBack: c.read_back || [], returnType: c.return_type || "int" }).value;
} else {
  api = (c, args) => mod[c.fn](...args);
}
class InternalHarnessError extends Error {}
process.stdout.write(JSON.stringify(runCalls(api, spec.calls)));
"""


def instrument_glue(js: str) -> str:
    """Harness counters (the wasm-path-taken marker, r9 SF4): __kc counts kernel-export calls made
    through settleCall's callFn, __tc counts twin (fallback) calls."""
    js2 = re.sub(r"\(__a\) => __wasm\.(\w+)\(([^()]*)\), \(\) =>",
                 r"(__a) => (globalThis.__kc = (globalThis.__kc || 0) + 1, __wasm.\1(\2)), () =>", js)
    js2 = js2.replace("() => { __twin = true; return __jsfb.", "() => { __twin = true; globalThis.__tc = (globalThis.__tc || 0) + 1; return __jsfb.")
    assert js2 != js
    return js2


def run_node(tmp: Path, spec: dict) -> list[dict]:
    tmp.mkdir(parents=True, exist_ok=True)
    runner = tmp / "_m1_runner.mjs"
    runner.write_text(NODE_RUNNER, encoding="utf-8")
    sp = tmp / "spec.json"
    sp.write_text(json.dumps(spec), encoding="utf-8")
    r = subprocess.run([shutil.which("node"), "--no-warnings", str(runner), str(sp)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, f"node runner failed: {r.stderr[-2000:]}"
    return json.loads(r.stdout)


def glue_copy(build, tmp: Path, name: str, fault: str | None = None, patch=None) -> Path:
    """A copy of the built js+wasm artifact, its glue instrumented (+ optionally faulted/patched)."""
    src = build["arts"][name].dir
    dst = tmp / f"glue_{name}_{fault or 'shipped'}_{abs(hash(patch)) if patch else 0}"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    g = dst / f"{name}.glue.js"
    js = serve_with_fault(g.read_text(encoding="utf-8"), fault)
    js = instrument_glue(js)
    if patch:
        js = patch(js)
    g.write_text(js, encoding="utf-8")
    return g


def run_glue(build, tmp, name, calls, fault=None, patch=None):
    g = glue_copy(build, tmp, name, fault, patch)
    return run_node(tmp / "run", {"mode": "glue", "module": str(g), "calls": calls})


def run_shim(build, tmp, copy: str, name: str, calls, fault=None, escape_after=None):
    d = tmp / f"shim_{copy}_{fault or 'shipped'}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "list_buffer.mjs").write_text(serve_with_fault(SHIMS[copy].read_text(encoding="utf-8"), fault), encoding="utf-8")
    wasm = next(build["arts"][name].dir.glob("*.wasm"))
    return run_node(d, {"mode": "shim", "module": str(d / "list_buffer.mjs"), "wasm": str(wasm), "calls": calls,
                        "escape_after": escape_after})


def run_edge(build, tmp, tgt, calls, name="m1l"):
    key = tgt if name == "m1l" else f"{tgt}:{name}"
    return run_node(tmp / f"edge_{tgt}_{name}", {"mode": "glue", "module": str(build["edges"][key]), "calls": calls,
                                                  "deno": tgt == "deno"})


# ---------------------------------------------------------------------------------- the call specs
def c_list(fn, out, xs, pt=("list[int]", "list[int]")):
    return {"fn": fn, "args": [{"list": out}, {"list": xs}], "param_types": list(pt), "read_back": [0]}


def c_scalar_list(fn, out, x):
    return {"fn": fn, "args": [{"list": out}, x], "param_types": ["list[int]", "int"], "read_back": [0]}


NONIDEM = c_list("f", [0, 0], [1, 2])          # out[0] = out[0] + 1; return xs[10]  -> CPython [1, 0]
PRESTORE = c_list("f1", [0, 0], [1, 2])        # out[0] = 1; return xs[10]           -> CPython [1, 0]
ZDIV = c_scalar_list("tr", [0, 0], 0)          # out[0] = 1; return 10 // x          -> CPython ZeroDivisionError, [1, 0]
TRAP = c_list("plist_out", [0, 0], [])         # module m1t (EH-free): out[0] = 1; xs[0] traps -> CPython IndexError, [1, 0]
OVF = c_scalar_list("ov", [0, 0], 2)           # out[0] = 1; return x * 2**62         -> 2**63
PLIST = {"fn": "plist", "args": [{"list": [{"big": str(I64 + 7)}]}], "param_types": ["list[int]"]}
PLIST_OUT = {"fn": "plist_out", "args": [{"list": [0, 0]}, {"list": [{"big": str(I64 + 7)}]}],
             "param_types": ["list[int]", "list[int]"], "read_back": [0]}
PROBE_IN = {"fn": "probe", "args": [5], "param_types": ["int"]}


# --------------------------------------------------------------------------------- the CPython oracle
def cpython(fn, *args):
    ns: dict = {"Array": None}
    exec(compile(KERNEL_LIST + KERNEL_RAISE, "<m1>", "exec"), ns)
    try:
        return ("ok", ns[fn](*args))
    except Exception as e:  # noqa: BLE001
        return (type(e).__name__, None)


# ======================================================================================== pip arm
@pytest.fixture(scope="module")
def pipmod(tmp_path_factory, build):
    """The kernels as a real `@wasm` module bound to the server path (compile-on-first-call)."""
    gate_import("wasmtime")
    d = tmp_path_factory.mktemp("m1pip")
    src = "from __future__ import annotations\nfrom pythscribe import wasm\n"
    for block in (KERNEL_LIST + KERNEL_RAISE).split("\ndef ")[1:]:
        src += "\n@wasm\ndef " + block.rstrip() + "\n"
    (d / "m1pip.py").write_text(src.replace("Array[int64]", "list[int]"), encoding="utf-8")
    old = {k: os.environ.get(k) for k in ("PYTHSCRIBE_NO_JIT", "PYTHSCRIBE_CACHE", "PYTHSCRIBE_PYTHS")}
    os.environ.pop("PYTHSCRIBE_NO_JIT", None)
    os.environ["PYTHSCRIBE_CACHE"] = str(new_jit_cache())
    os.environ["PYTHSCRIBE_PYTHS"] = str(build["pyths"])
    try:
        mod = import_module_from(d / "m1pip.py")
        from pythscribe import binding_of
        # compile-on-first-call binds each function on ITS first call: warm every one with safe args
        mod.f([0, 0], list(range(11)))
        mod.f1([0, 0], list(range(11)))
        mod.tr([0, 0], 1)
        mod.ov([0, 0], 1)
        mod.plist([1])
        mod.plist_out([0, 0], [1])
        mod.probe(1)
        mod.g(-1)
        for fn in ("f", "f1", "tr", "ov", "plist", "plist_out", "probe", "g"):
            b = binding_of(getattr(mod, fn))
            assert b.mode == "server", f"{fn}: {b.mode_reason}"
        yield mod
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def pip_call(mod, fn, *args, fault=None):
    """-> (outcome, value, args-after): outcome is the exception class name or "ok"."""
    from pythscribe import binding_of

    b = binding_of(getattr(mod, fn))
    assert b.mode == "server", f"{fn}: {b.mode_reason}"
    old = os.environ.get("PYTHSCRIBE_TEST_FAULT")
    if fault:
        os.environ["PYTHSCRIBE_TEST_FAULT"] = fault
    try:
        return ("ok", getattr(mod, fn)(*args), args)
    except Exception as e:  # noqa: BLE001
        return (type(e).__name__, str(e), args)
    finally:
        if fault:
            if old is None:
                os.environ.pop("PYTHSCRIBE_TEST_FAULT", None)
            else:
                os.environ["PYTHSCRIBE_TEST_FAULT"] = old


# ============================================================ V-F3: #521 on every host (pip + node)
def test_vf3_pip_writes_back_then_raises(pipmod):
    for fn in ("f", "f1"):
        out = [0, 0]
        got = pip_call(pipmod, fn, out, [1, 2])
        ref = [0, 0]
        assert got[0] == cpython(fn, ref, [1, 2])[0] == "IndexError"
        assert out == ref == [1, 0], (fn, out)


def test_vf3_pip_trap_and_ovf_refuse_with_nothing_written_back(pipmod):
    # the pip kernel source is per function: `plist_out` alone is EH-free, so `xs[0]` on [] TRAPS
    out = [0, 0]
    assert pip_call(pipmod, "plist_out", out, [])[0] == "WasmTrap" and out == [0, 0]
    out = [0, 0]
    assert pip_call(pipmod, "ov", out, 2)[0] == "OverflowError" and out == [0, 0]


def test_vf3_pip_int_div_by_zero_writes_back_then_raises(pipmod):
    """ZDIV (bbce8ad7): `10 // 0` is CPython's ZeroDivisionError, raised AFTER `out[0] = 1` landed."""
    out, ref = [0, 0], [0, 0]
    assert pip_call(pipmod, "tr", out, 0)[0] == cpython("tr", ref, 0)[0] == "ZeroDivisionError"
    assert out == ref == [1, 0]


def test_vf3_pip_mutants_red(pipmod):
    out = [0, 0]
    assert pip_call(pipmod, "f", out, [1, 2], fault="raise_before_write_back")[0] == "IndexError"
    assert out == [0, 0], "write-back-skipped mutant must leave the caller's list pre-call (RED vs CPython [1, 0])"
    out = [0, 0]
    assert pip_call(pipmod, "ov", out, 2, fault="write_back_on_ovf")[0] == "OverflowError"
    assert out == [1, 0], "write-back-on-ovf mutant surfaces the wrapped buffer (RED vs the pinned [0, 0])"


@pytest.mark.parametrize("copy", sorted(SHIMS))
def test_vf3_shim_copies(build, tmp_path, copy):
    res = run_shim(build, tmp_path, copy, "m1l", [NONIDEM, PRESTORE, ZDIV, OVF, PLIST, PLIST_OUT, PROBE_IN])
    nonidem, prestore, zdiv, ovf, plist, plist_out, probe = res
    for r in (nonidem, prestore):
        assert not r["ok"] and r["name"] == "IndexError" and r["args"][0] == [1, 0], r
    assert not zdiv["ok"] and zdiv["name"] == "ZeroDivisionError" and zdiv["args"][0] == [1, 0], zdiv
    trap = run_shim(build, tmp_path, copy, "m1t", [TRAP])[0]
    assert not trap["ok"] and trap["name"] == "WasmTrap" and trap["args"][0] == [0, 0], trap
    assert not ovf["ok"] and ovf["name"] == "OverflowError" and ovf["args"][0] == [0, 0], ovf
    # r9 NIT8: no fallback on a shim -> step (0) RE-THROWS the PythsBoundaryFault (a RangeError)
    assert not plist["ok"] and plist["isRange"] and plist["name"] == "RangeError" and plist["ctor"] == "PythsBoundaryFault", plist
    assert not plist_out["ok"] and plist_out["isRange"] and plist_out["args"][0] == [0, 0], plist_out
    assert probe["ok"] and probe["value"] == 5


@pytest.mark.parametrize("copy", sorted(SHIMS))
def test_vf3_shim_mutants_red(build, tmp_path, copy):
    wb = run_shim(build, tmp_path, copy, "m1l", [NONIDEM], fault="glue_raise_before_write_back")[0]
    assert wb["name"] == "IndexError" and wb["args"][0] == [0, 0], wb  # RED vs CPython [1, 0]
    ov = run_shim(build, tmp_path, copy, "m1l", [OVF], fault="write_back_on_ovf")[0]
    assert ov["name"] == "OverflowError" and ov["args"][0] == [1, 0], ov  # RED vs the pinned [0, 0]
    sw = run_shim(build, tmp_path, copy, "m1l", [PLIST], fault="step0_swallow")[0]
    assert sw["ok"] and sw["value"] == {"undef": 1}, sw  # RED: returns undefined where RangeError is pinned


def test_vf3_glue(build, tmp_path):
    res = run_glue(build, tmp_path, "m1l", [NONIDEM, PRESTORE, ZDIV, OVF, PLIST, PROBE_IN,
                                             {"fn": "probe", "args": [{"big": str(I64 + 7)}]},
                                             {"fn": "probe", "args": [{"nan": 1}]},
                                             {"fn": "asum", "args": [{"f64arr": [1.5, 2.5]}]},
                                             {"fn": "asum", "args": [{"i64arr": [1, 2]}]}])
    nonidem, prestore, zdiv, ovf, plist, probe, probe_big, probe_nan, asum_f64, asum_ok = res
    for r in (nonidem, prestore):  # a Python-level raise: write back THEN raise, never the twin
        assert not r["ok"] and r["name"] == "IndexError" and r["args"][0] == [1, 0] and r["tc"] == 0, r
    # ZDIV (bbce8ad7): `int // 0` is a Python-level raise now -- write back THEN raise, never the twin
    assert cpython("tr", [0, 0], 0)[0] == "ZeroDivisionError"
    assert not zdiv["ok"] and zdiv["name"] == "ZeroDivisionError" and zdiv["args"][0] == [1, 0] and zdiv["tc"] == 0, zdiv
    # the trap row (has_twins): the kernel ran and trapped (kc 1); the twin's CPython-exact IndexError + mutation
    assert cpython("plist_out", [0, 0], [])[0] == "IndexError"
    trap = run_glue(build, tmp_path, "m1t", [TRAP])[0]
    assert not trap["ok"] and trap["name"] == "IndexError" and trap["args"][0] == [1, 0], trap
    assert trap["kc"] == 1 and trap["tc"] == 1, trap
    # the __ovf SPOT: CPython's exact value + mutation via the twin
    assert ovf["ok"] and ovf["value"] == {"big": str(2 * 2**62)} and ovf["args"][0] == [1, 0] and ovf["tc"] == 1, ovf
    # the boundary reroute (r8 B1): nothing ran (kc 0), the twin answered
    assert plist["ok"] and plist["value"] == {"big": "9223372036854775815"} and plist["kc"] == 0 and plist["tc"] == 1, plist
    assert probe_big["ok"] and probe_big["value"] == {"big": str(I64 + 7)} and probe_big["tc"] == 1, probe_big
    assert probe_nan["tc"] == 1 and probe_nan["kc"] == 0, probe_nan          # the twin's outcome
    # #493b Mb1a (requirements §2 "Channel O and array kernels"): `asum` is an ARRAY kernel, and an array
    # kernel's glue NEVER reroutes to the JS twin -- the total check's dtype refusal (a Float64Array for
    # `Array[int64]`) is the loud RangeError, nothing ran (kc 0), the twin did not run (tc 0)
    assert not asum_f64["ok"] and asum_f64["isRange"] and asum_f64["kc"] == 0 and asum_f64["tc"] == 0, asum_f64
    # wasm-path-taken marker on in-range positive rows (r9 SF4)
    for r in (probe, asum_ok):
        assert r["ok"] and r["kc"] == 1 and r["tc"] == 0, r
    assert probe["value"] == 5 and asum_ok["value"] == 3


def test_vf3_glue_mutants_red(build, tmp_path):
    def one(call, fault):
        return run_glue(build, tmp_path, "m1l", [call], fault=fault)[0]

    r = one(NONIDEM, "glue_raise_before_write_back")
    assert r["name"] == "IndexError" and r["args"][0] == [0, 0], r            # RED vs [1, 0]
    r = one(NONIDEM, "fault_classifier_widened")
    assert r["args"][0] == [2, 0] and r["tc"] == 1, r                         # RED: re-ran over written-back lists
    r = run_glue(build, tmp_path, "m1t", [TRAP], fault="glue_no_twin_on_trap")[0]
    assert r["name"] == "WasmTrap", r                                         # RED vs the twin's IndexError
    r = one(OVF, "glue_no_twin_on_ovf")
    assert r["name"] == "OverflowError", r                                    # RED vs 2**63
    r = one(PLIST, "glue_no_boundary_reroute")
    assert not r["ok"] and r["isRange"], r                                    # RED vs 9223372036854775815


def test_vf3_marshal_throws_bounds_fixture(build, tmp_path):
    """r9 SF4: a NATIVE bounds RangeError planted in `marshal()` of an in-range call propagates loudly
    on the shipped predicate; under `broad_marshal_predicate` it silently reroutes to the twin with a
    CPython-exact value -- the wasm-path-taken marker (tc 1, kc 0) is what goes RED."""
    def plant(js):
        # #493a M2: on the NON-frozen arm the int param's first marshal statement after the range arm
        # is the exact-repr guard (`__i64NaN` is the frozen arm's pre-check only)
        a = "if (!__gIsInt(x)) throw __gReprFault(\"TypeError: argument `x` of probe()"
        assert js.count(a) == 1
        return js.replace(a, "new DataView(new ArrayBuffer(1)).getInt32(4, true);\n      " + a, 1)

    shipped = run_glue(build, tmp_path, "m1l", [PROBE_IN], patch=plant)[0]
    assert not shipped["ok"] and shipped["isRange"] and shipped["ctor"] == "RangeError" and shipped["tc"] == 0, shipped
    broad = run_glue(build, tmp_path, "m1l", [PROBE_IN], fault="broad_marshal_predicate", patch=plant)[0]
    assert broad["ok"] and broad["value"] == 5 and broad["tc"] == 1 and broad["kc"] == 0, broad  # the RED marker


@pytest.mark.parametrize("tgt", ["wasi", "wasm-edge", "deno"])
def test_vf3_twinless_targets_refuse(build, tmp_path, tgt):
    """--target wasi / Workers / Deno have no twin: the trap row and the boundary rows are the declared
    refusals with nothing written back; the row RUNS on each target (a per-target ran-marker)."""
    js = build["edges"][tgt].read_text(encoding="utf-8")
    assert "__jsfb" not in js and "settleCall(__wasm," in js, "a twin-less target passes no fallback"
    plist, probe = run_edge(build, tmp_path, tgt, [PLIST, PROBE_IN])
    js_t = build["edges"][f"{tgt}:m1t"].read_text(encoding="utf-8")
    assert "__jsfb" not in js_t and "settleCall(__wasm," in js_t, "a twin-less target passes no fallback"
    trap = run_edge(build, tmp_path, tgt, [TRAP], name="m1t")[0]
    assert not trap["ok"] and trap["name"] == "WasmTrap" and trap["args"][0] == [0, 0], trap
    assert not plist["ok"] and plist["isRange"], plist                         # throw-range
    assert probe["ok"] and probe["value"] == 5, f"{tgt} ran-marker"


# ================================================================ V-F2: stale reset + throw-then-call
def test_vf2_pip_stale_reset(pipmod):
    assert pip_call(pipmod, "g", 5)[0] == "ValueError"
    assert pip_call(pipmod, "g", -3) == ("ok", -3, (-3,))
    # throw-then-call: a sticky __ovf left by a call whose flag was never read (poisoned directly on
    # this thread's instance) must not refuse the next clean call ...
    from pythscribe import binding_of

    b = binding_of(pipmod.probe)
    inst = b.server._instance()

    def poison():  # the state such a call leaves: the flag set, and the record not proven clean (status.settle)
        inst.ovf.set_value(inst.store, 1)
        inst.status.clean = False

    poison()
    assert pip_call(pipmod, "probe", 7)[:2] == ("ok", 7)
    # ... and under the no-reset mutant the stale flag refuses it (RED)
    poison()
    assert pip_call(pipmod, "probe", 7, fault="no_entry_reset")[0] == "OverflowError"
    inst.ovf.set_value(inst.store, 0)
    inst.status.clean = False


@pytest.mark.parametrize("copy", sorted(SHIMS))
def test_vf2_shim_throw_then_call(build, tmp_path, copy):
    calls = [OVF, PROBE_IN]  # ov sets __ovf, then a non-status throw escapes callFn; probe must be clean
    ok = run_shim(build, tmp_path, copy, "m1l", calls, escape_after="ov")
    assert not ok[0]["ok"] and ok[0]["message"] == "escaped after the call", ok[0]
    assert ok[1]["ok"] and ok[1]["value"] == 5, ok[1]
    red = run_shim(build, tmp_path, copy, "m1l", calls, fault="no_entry_reset", escape_after="ov")
    assert not red[1]["ok"] and red[1]["name"] == "OverflowError", red[1]    # RED: the stale flag refused it


def test_vf2_glue_throw_then_call(build, tmp_path):
    def escape(js):  # ov's call runs (sets __ovf), then a non-status throw escapes callFn -- once
        a = "(__a) => (globalThis.__kc = (globalThis.__kc || 0) + 1, __wasm.ov(__a.a0, __a.a1))"
        assert js.count(a) == 1
        return js.replace(a, "(__a) => { const v = __wasm.ov(__a.a0, __a.a1); if (!globalThis.__esc) { globalThis.__esc = 1; throw new Error(\"escaped after the call\"); } return v; }", 1)

    ok = run_glue(build, tmp_path, "m1l", [OVF, PROBE_IN], patch=escape)
    assert ok[0]["message"] == "escaped after the call" and ok[0]["tc"] == 0, ok[0]
    assert ok[1]["ok"] and ok[1]["value"] == 5 and ok[1]["kc"] == 1 and ok[1]["tc"] == 0, ok[1]
    red = run_glue(build, tmp_path, "m1l", [OVF, PROBE_IN], fault="no_entry_reset", patch=escape)
    assert red[1]["tc"] == 1, red[1]  # RED: the stale __ovf re-ran a clean call on the twin


def test_vf2_raising_then_clean_js(build, tmp_path):
    for res in (run_glue(build, tmp_path, "m1r", [{"fn": "g", "args": [5]}, {"fn": "g", "args": [-3]}]),
                run_shim(build, tmp_path, "ffi", "m1r", [{"fn": "g", "args": [5], "param_types": ["int"]},
                                                         {"fn": "g", "args": [-3], "param_types": ["int"]}])):
        assert not res[0]["ok"] and res[0]["name"] == "ValueError", res[0]
        assert res[1]["ok"] and res[1]["value"] == -3, res[1]


# ================================================= V-EH-6 (r9 SF2): the presence-guarded entry clear
def test_ehfree_kernel_is_called_through_settle_on_every_js_loader(build, tmp_path):
    wasm_js = (build["arts"]["m1e"].dir / "m1e.glue.js").read_text(encoding="utf-8")
    assert "__err_code" not in wasm_js.split(BEGIN)[0], "an EH-free module exports no __err_code"
    call = {"fn": "add", "args": [2, 3], "param_types": ["int", "int"]}
    assert run_glue(build, tmp_path, "m1e", [call])[0]["value"] == 5
    for copy in SHIMS:
        assert run_shim(build, tmp_path, copy, "m1e", [call])[0]["value"] == 5
    # the unguarded-entry-clear fixture throws TypeError at entry on the EH-free kernel (RED)
    r = run_glue(build, tmp_path, "m1e", [call], fault="unguarded_entry_clear")[0]
    assert not r["ok"] and r["name"] == "TypeError", r
    r = run_shim(build, tmp_path, "ffi", "m1e", [call], fault="unguarded_entry_clear")[0]
    assert not r["ok"] and r["name"] == "TypeError", r


# ================================================================ V-F1: one kernel, every adapter
def _norm(name, message):
    """(type name, the kernel's message literal) -- the cross-host comparison key."""
    msg = message or ""
    return name, msg[len(name) + 2:] if msg.startswith(name + ": ") else msg


def test_vf1_same_raise_on_every_node_and_pip_arm(build, tmp_path, pipmod):
    want = ("ValueError", "bad")
    got = {}
    p = pip_call(pipmod, "g", 5)
    got["pip"] = (p[0], p[1])
    assert pip_call(pipmod, "g", -3)[:2] == ("ok", -3)  # clean next call
    gl = run_glue(build, tmp_path, "m1r", [{"fn": "g", "args": [5]}, {"fn": "g", "args": [-3]}])
    got["glue"] = _norm(gl[0]["name"], gl[0]["message"])
    assert gl[1]["value"] == -3 and gl[0]["tc"] == 0
    for copy in SHIMS:
        sh = run_shim(build, tmp_path, copy, "m1r", [{"fn": "g", "args": [5], "param_types": ["int"]},
                                                      {"fn": "g", "args": [-3], "param_types": ["int"]}])
        got[f"shim:{copy}"] = _norm(sh[0]["name"], sh[0]["message"])
        assert sh[1]["value"] == -3
    assert all(v == want for v in got.values()), got


def test_vf1_adapter_bypass_mutation_red_per_arm(build, tmp_path, pipmod):
    """N arms, N mutants, N REDs: each arm with its status read bypassed RETURNS the sentinel."""
    assert pip_call(pipmod, "g", 5, fault="status_drop")[0] == "ok"
    assert run_glue(build, tmp_path, "m1r", [{"fn": "g", "args": [5]}], fault="status_drop")[0]["ok"]
    for copy in SHIMS:
        assert run_shim(build, tmp_path, copy, "m1r", [{"fn": "g", "args": [5], "param_types": ["int"]}],
                        fault="status_drop")[0]["ok"], copy


# ============================================== Chromium: the browser shim and the BUILT Gradio chunk
def _chunk() -> Path:
    cs = sorted(CHUNK_DIR.glob("list_buffer-*.js"))
    assert len(cs) == 1, f"expected exactly one built list_buffer chunk, found {cs}"
    return cs[0]


def _chunk_exports(text: str) -> dict:
    m = re.search(r"export \{([^}]*)\};?\s*$", text.strip())
    assert m, "the chunk has no export clause"
    out = {}
    for part in m.group(1).split(","):
        local, _, alias = part.strip().partition(" as ")
        out[local.strip()] = (alias or local).strip()
    return out


class _Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      ".js": "text/javascript", ".mjs": "text/javascript", ".wasm": "application/wasm"}

    def log_message(self, *a):  # quiet
        pass


@pytest.fixture(scope="module")
def chromium():
    pw = gate_import("playwright.sync_api")
    with pw.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:  # noqa: BLE001
            gate(False, f"Playwright chromium not installed ({e})")
        yield browser
        browser.close()


def _serve(root: Path):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Handler, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def run_chromium(browser, root: Path, module_rel: str, names: dict, wasm_rel: str, calls):
    (root / "index.html").write_text("<!doctype html><title>m1</title>", encoding="utf-8")
    srv = _serve(root)
    try:
        page = browser.new_page()
        page.goto(f"http://127.0.0.1:{srv.server_address[1]}/index.html")
        js = RUN_CORE + f"""
        return (async () => {{
          const mod = await import("./{module_rel}");
          const call = mod[{json.dumps(names['call'])}], instantiate = mod[{json.dumps(names['instantiate'])}];
          const k = await instantiate("./{wasm_rel}");
          const api = (c, args) => call(k, c.fn, c.param_types, args, {{ readBack: c.read_back || [], returnType: c.return_type || "int" }}).value;
          return runCalls(api, {json.dumps(calls)});
        }})();"""
        return page.evaluate(f"() => {{ {js} }}")
    finally:
        srv.shutdown()


def _chromium_tree(tmp: Path, build, which: str, fault: str | None = None) -> tuple[Path, str, dict]:
    root = tmp / f"chromium_{which}_{fault or 'shipped'}"
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    for n in ("m1l", "m1r", "m1t"):
        shutil.copy(next(build["arts"][n].dir.glob("*.wasm")), root / f"{n}.wasm")
    if which == "shim":
        (root / "list_buffer.mjs").write_text(serve_with_fault(SHIMS["ffi"].read_text(encoding="utf-8"), fault), encoding="utf-8")
        return root, "list_buffer.mjs", {"call": "call", "instantiate": "instantiate"}
    for f in CHUNK_DIR.iterdir():
        shutil.copy(f, root / f.name)
    ch = root / _chunk().name
    text = ch.read_text(encoding="utf-8")
    if fault:
        text = _replace_chunk_settle(text, fault_region(fault))
        ch.write_text(text, encoding="utf-8")
    ex = _chunk_exports(text)
    return root, ch.name, {"call": ex["call"], "instantiate": ex["instantiate"]}


def _replace_chunk_settle(chunk: str, region: str) -> str:
    """Serve a faulted body in the built chunk: its `function settleCall` replaced by the faulted one."""
    return chunk.replace(_span(chunk, "function settleCall("), _span(region, "function settleCall("), 1)


@pytest.mark.parametrize("which", ["shim", "chunk"])
def test_vf1_vf3_chromium(build, tmp_path, chromium, which):
    root, mod, names = _chromium_tree(tmp_path, build, which)
    res = run_chromium(chromium, root, mod, names, "m1l.wasm", [NONIDEM, PRESTORE, ZDIV, OVF, PLIST, PLIST_OUT, PROBE_IN])
    nonidem, prestore, zdiv, ovf, plist, plist_out, probe = res
    for r in (nonidem, prestore):
        assert not r["ok"] and r["name"] == "IndexError" and r["args"][0] == [1, 0], (which, r)
    assert zdiv["name"] == "ZeroDivisionError" and zdiv["args"][0] == [1, 0], (which, zdiv)
    trap = run_chromium(chromium, root, mod, names, "m1t.wasm", [TRAP])[0]
    assert trap["name"] == "WasmTrap" and trap["args"][0] == [0, 0], trap
    assert ovf["name"] == "OverflowError" and ovf["args"][0] == [0, 0], ovf
    assert plist["isRange"] and plist["name"] == "RangeError" and plist_out["args"][0] == [0, 0], (plist, plist_out)
    assert probe["value"] == 5
    raise_res = run_chromium(chromium, root, mod, names, "m1r.wasm",
                             [{"fn": "g", "args": [5], "param_types": ["int"]}, {"fn": "g", "args": [-3], "param_types": ["int"]}])
    assert _norm(raise_res[0]["name"], raise_res[0]["message"]) == ("ValueError", "bad"), raise_res[0]
    assert raise_res[1]["value"] == -3


@pytest.mark.parametrize("which", ["shim", "chunk"])
def test_vf1_vf3_chromium_mutants_red(build, tmp_path, chromium, which):
    root, mod, names = _chromium_tree(tmp_path, build, which, fault="glue_raise_before_write_back")
    r = run_chromium(chromium, root, mod, names, "m1l.wasm", [NONIDEM])[0]
    assert r["name"] == "IndexError" and r["args"][0] == [0, 0], r         # RED vs CPython [1, 0]
    root, mod, names = _chromium_tree(tmp_path, build, which, fault="status_drop")
    r = run_chromium(chromium, root, mod, names, "m1r.wasm", [{"fn": "g", "args": [5], "param_types": ["int"]}])[0]
    assert r["ok"], r                                                        # adapter bypass: the sentinel escapes


def test_stale_pre_m1_chunk_is_red_in_chromium(build, tmp_path, chromium):
    """The pre-M1 chunk (git main's minified list_buffer-DyZZv95R.js) RUN, not grep'd: the #521
    witness leaves the caller's list at [0, 0] there (it raised before reading back)."""
    stale = FIXTURES / "list_buffer_pre_m1_chunk.js"
    root = tmp_path / "stale"
    root.mkdir()
    for n in ("m1l",):
        shutil.copy(next(build["arts"][n].dir.glob("*.wasm")), root / f"{n}.wasm")
    for f in CHUNK_DIR.iterdir():
        shutil.copy(f, root / f.name)
    text = stale.read_text(encoding="utf-8")
    # the stale chunk imported the pre-M1 index-client; resolve its one helper import against today's
    text = re.sub(r'import \{ ft as (\w+) \} from "\./index-client-[^"]+";', lambda m: "", text)
    (root / "stale_chunk.js").write_text(text, encoding="utf-8")
    ex = json.loads((FIXTURES / "list_buffer_pre_m1_chunk.exports.json").read_text(encoding="utf-8"))
    r = run_chromium(chromium, root, "stale_chunk.js", {"call": ex["call"], "instantiate": ex["instantiate"]}, "m1l.wasm", [NONIDEM])[0]
    # (the stale chunk also predates the generated-raise codes, so it cannot name `list_index`'s IndexError)
    codes = json.loads((REPO / "verification" / "message-table.json").read_text(encoding="utf-8"))["generated_raises"]
    code = next(e["code"] for e in codes if e["id"] == "list_index")
    assert r["name"] == "Exception" and f"code {code})" in r["message"] and r["args"][0] == [0, 0], r


# ============================================================ V-F4: single reader + identity + classifier
JS_KEYWORDS = frozenset("""break case catch class const continue debugger default delete do else export extends
finally for function if import in instanceof let new return super switch this throw try typeof var void while
with yield async await of null true false undefined NaN Infinity""".split())
_TOK = re.compile(r"""
    (?P<ws>\s+) | (?P<lc>//[^\n]*) | (?P<bc>/\*.*?\*/)
  | (?P<str>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)
  | (?P<num>\d[\w.]*n?)
  | (?P<id>[A-Za-z_$][\w$]*)
  | (?P<op>===|!==|=>|&&|\|\||\?\?|\.\.\.|[-+*/%<>=!]=?|[{}()\[\];,.?:~&|^])
""", re.S | re.X)


def tokens(src: str) -> list[str]:
    out = []
    i = 0
    while i < len(src):
        m = _TOK.match(src, i)
        assert m, f"untokenizable at {src[i:i + 40]!r}"
        i = m.end()
        if m.lastgroup in ("ws", "lc", "bc"):
            continue
        out.append(m.group())
    return out


def alpha(toks: list[str]) -> list[str]:
    """Rename every identifier (not a keyword, not a property after `.`) by first-binding order."""
    names: dict[str, str] = {}
    out = []
    prev = None
    for t in toks:
        if re.fullmatch(r"[A-Za-z_$][\w$]*", t) and t not in JS_KEYWORDS and prev != ".":
            t = names.setdefault(t, f"$v{len(names)}")
        out.append(t)
        prev = t
    return out


def _span(src: str, start_pat: str) -> str:
    a = src.index(start_pat)
    o = src.index("{", a)
    depth = 0
    i = o
    while True:
        c = src[i]
        if src.startswith("//", i):  # a comment may hold an apostrophe / brace (fable r1 NIT-4)
            i = src.index(chr(10), i)
            continue
        if src.startswith("/*", i):
            i = src.index("*/", i) + 2
            continue
        if c in "\"'`":
            j = i + 1
            while src[j] != c:
                j += 2 if src[j] == "\\" else 1
            i = j
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return src[a: i + 1]
        i += 1


def settle_parts(src: str) -> tuple[list[str], list[str]]:
    """(the PythsBoundaryFault class body from `extends`, the whole `function settleCall`) as tokens."""
    cls = _span(src, "extends RangeError")
    fn = _span(src, "function settleCall(")
    return tokens(cls), tokens(fn)


def identical_modulo_renaming(ref: str, other: str) -> bool:
    rc, rf = settle_parts(ref)
    oc, of = settle_parts(other)
    return alpha(rc) == alpha(oc) and alpha(rf) == alpha(of)


def _fresh_glue(build) -> str:
    return (build["arts"]["m1l"].dir / "m1l.glue.js").read_text(encoding="utf-8")


def test_vf4_identity_exact_in_the_four_verbatim_copies(build):
    body = _region(SETTLE_SRC.read_text(encoding="utf-8"))
    for name, p in SHIMS.items():
        assert _region(p.read_text(encoding="utf-8")) == body, f"{name} copy drifted: run scripts/sync_settle_call.py"
    assert _region(_fresh_glue(build)) == body, "the emitted glue does not embed settle_call.js verbatim"
    r = subprocess.run([sys.executable, str(REPO / "scripts" / "sync_settle_call.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_vf4_identity_chunk_modulo_renaming_passes_on_the_rebuild():
    """r9 SF1: the minify-free rebuild is rename-only for the settle body, so the lint PASSES with NO
    reference transform (asserted, so it is never loosened into vacuity). Records the toolchain."""
    lock = json.loads((REPO / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "package-lock.json").read_text(encoding="utf-8"))
    pk = lock["packages"]
    tool = {k: pk.get(f"node_modules/{k}", {}).get("version") for k in ("vite", "rolldown", "@gradio/preview")}
    assert tool["vite"] and tool["rolldown"] and tool["@gradio/preview"], tool
    chunk = _chunk().read_text(encoding="utf-8")
    assert identical_modulo_renaming(SETTLE_SRC.read_text(encoding="utf-8"), chunk), f"built chunk drifted ({tool})"


def test_vf4_identity_controls_red():
    src = SETTLE_SRC.read_text(encoding="utf-8")
    # (a) the pre-M1 chunk and a minified rebuild are RED (the comparison is not vacuous)
    for fx in ("list_buffer_pre_m1_chunk.js", "list_buffer_minified_rebuild.js"):
        t = (FIXTURES / fx).read_text(encoding="utf-8")
        try:
            same = identical_modulo_renaming(src, t)
        except ValueError:  # no settleCall at all
            same = False
        assert not same, f"{fx} must be RED"
    # (b) a drifted copy: write-back and raise swapped (survives renaming) is RED
    drift = src.replace("  writeBack();\n  if (status !== 0) __check_err(ex);\n", "  if (status !== 0) __check_err(ex);\n  writeBack();\n")
    assert drift != src and not identical_modulo_renaming(src, drift)


def _classifier_ok(src: str) -> tuple[bool, str]:
    """r7 B1 / r8 B1 / r9 SF4: settleCall has EXACTLY two try/catch -- the first encloses
    `args = marshal();` alone with predicate exactly `instanceof PythsBoundaryFault`, the second
    `raw = callFn(args);` alone with `instanceof WebAssembly.RuntimeError`; writeBack, the status
    read and the raise all sit after the second catch."""
    t = tokens(_span(src, "function settleCall("))
    tries = [i for i, x in enumerate(t) if x == "try"]
    if len(tries) != 2:
        return False, f"{len(tries)} try blocks"
    catches = [i for i, x in enumerate(t) if x == "catch"]
    if len(catches) != 2:
        return False, f"{len(catches)} catch clauses"
    body1 = t[tries[0] + 1: catches[0]]
    body2 = t[tries[1] + 1: catches[1]]
    if [x for x in body1 if x not in "{}"] != ["args", "=", "marshal", "(", ")", ";"]:
        return False, f"marshal-phase try encloses {body1}"
    if [x for x in body2 if x not in "{}"] != ["raw", "=", "callFn", "(", "args", ")", ";"]:
        return False, f"call-phase try encloses {body2}"
    pred1 = t[catches[0]: tries[1]]
    j = pred1.index("instanceof")
    if pred1[j + 1] != "PythsBoundaryFault" or "RangeError" in pred1:
        return False, "the marshal-phase predicate is not exactly instanceof PythsBoundaryFault"
    after2 = t[catches[1]:]
    k = after2.index("instanceof")
    if after2[k + 1: k + 4] != ["WebAssembly", ".", "RuntimeError"] or after2[k + 4] != ")":
        return False, "the call-phase predicate is not exactly instanceof WebAssembly.RuntimeError"
    if "||" in after2[k: k + 8]:
        return False, "widened call-phase predicate"
    wb = [i for i, x in enumerate(t) if x == "writeBack" and t[i + 1] == "("]  # the CALL, not the parameter
    if not wb or min(wb) < catches[1]:
        return False, "writeBack sits before/inside a catch"
    closing = after2.index("}")  # end of the call-phase catch's first block is irrelevant: check nesting
    depth = 0
    for i, x in enumerate(t):
        if x == "{":
            depth += 1
        elif x == "}":
            depth -= 1
        if x in ("writeBack", "__check_err", "status") and i > catches[1] and depth != 1:
            return False, f"`{x}` is nested inside a block of the call phase (depth {depth})"
    del closing
    return True, "ok"


def test_vf4_classifier_lint_all_five_copies(build):
    copies = {"source": SETTLE_SRC.read_text(encoding="utf-8"), "glue": _fresh_glue(build), "chunk": _chunk().read_text(encoding="utf-8")}
    copies.update({k: p.read_text(encoding="utf-8") for k, p in SHIMS.items()})
    for name, src in copies.items():
        ok, why = _classifier_ok(src)
        assert ok, f"{name}: {why}"
    # no bare RangeError is thrown by the marshallers any more (glue prelude + toI64)
    glue = _fresh_glue(build)
    assert "throw new RangeError(" not in glue.split("function __list_from_wasm")[0]
    for p in SHIMS.values():
        body = p.read_text(encoding="utf-8")
        assert "throw new RangeError(" not in body[body.index("function toI64("): body.index("function fromI64(")]


def test_vf4_classifier_controls_red():
    base = SETTLE_SRC.read_text(encoding="utf-8")
    for fault in ("fault_classifier_widened", "broad_marshal_predicate", "glue_no_boundary_reroute"):
        ok, why = _classifier_ok(fault_region(fault))
        assert not ok, f"the classifier lint missed {fault}"
    widened = base.replace("if (e instanceof WebAssembly.RuntimeError) {", "if (e instanceof WebAssembly.RuntimeError || e instanceof RangeError) {")
    assert widened != base and not _classifier_ok(widened)[0]
    enclosing = base.replace("    args = marshal();\n  } catch (e0) {\n",
                             "    args = marshal();\n    var raw0 = callFn(args);\n  } catch (e0) {\n")
    assert enclosing != base and not _classifier_ok(enclosing)[0]


def _wrapper_structure_ok(glue: str) -> bool:
    """r8 NIT8 (structural, not by name): no try/catch encloses a settleCall call site; the only
    enclosing `try` is the arena try/finally (no catch clause)."""
    # B1: a float-classifying export's body is `function __pyk$<name>(__isF, ...)`; its two entries
    # (`export function <name>` / `__pyx$<name>`) are one-line delegations to it, not wrappers.
    for w in re.split(r"export function |\nfunction (?=__pyk\$)", glue)[1:]:
        w = w.split("\n}\n")[0]
        if re.match(r"[\w$]+\([^)]*\) \{ return __pyk\$[\w$]+\(__gIsFloatX?[,)]", w):
            continue
        if "settleCall(__wasm," not in w or "catch" in w:
            return False
    return True


def test_vf4_structural_check_and_renamed_wrapper_control(build):
    glue = _fresh_glue(build)
    assert _wrapper_structure_ok(glue)
    renamed = glue.replace("    const __r = settleCall(__wasm,", "    try { var __q = 0; } catch (e) { if (isFault(e)) return __jsfb.probe(x); }\n    const __r = settleCall(__wasm,", 1)
    assert renamed != glue and not _wrapper_structure_ok(renamed)


STATUS = re.compile(r"__(?:err_code|err_msg|ovf|refuse)\b")  # #493a M1: + the channel-R global
STATUS_NAME = re.compile(r"__(?:err_code|err_msg|ovf|refuse)")


def _py_status_access_lines(text: str) -> list[tuple[int, str]] | None:
    """The lines of a Python source that can REACH a status global, by TOKEN, not by line text: a status
    name used as CODE (a NAME token: `ex.__ovf`, `__err_code = ...`), or a string literal whose WHOLE value
    is a status export name (the by-name lookup `exports.get("__ovf")` / `exports["__err_code"]`). A
    comment, a docstring or a metadata string that merely MENTIONS a status name inside longer text
    (`data/engine_ops.py`'s guard column `'__ovf -> output-int64-overflow'`) cannot read the record, so it
    is not a site. None when the source does not tokenize (the caller then fails closed)."""
    import ast
    import io
    import tokenize

    def whole_name(lit: str) -> bool:
        try:
            v = ast.literal_eval(lit)
        except (ValueError, SyntaxError):
            return bool(STATUS.search(lit))  # an f-string / undecodable literal: conservatively a site
        return isinstance(v, (str, bytes)) and bool(STATUS_NAME.fullmatch(v if isinstance(v, str) else v.decode("latin-1")))

    out = []
    try:
        for t in tokenize.generate_tokens(io.StringIO(text).readline):
            if t.type == tokenize.NAME and STATUS.search(t.string):
                out.append((t.start[0], t.line))
            elif t.type == tokenize.STRING and whole_name(t.string):
                out.append((t.start[0], t.line))
            elif t.type not in (tokenize.STRING, tokenize.COMMENT, tokenize.NAME) and STATUS.search(t.string):
                out.append((t.start[0], t.line))  # an f-string part (3.12+ FSTRING_MIDDLE) or any other token
        tree = ast.parse(text)
    except (tokenize.TokenError, SyntaxError, IndentationError, ValueError):
        return None
    # A whole name SPELLED IN PIECES: the token rule sees `"__" "ovf"` (implicit concatenation),
    # `"__" + "ovf"` and `f"__{'ovf'}"` as fragments, none of them a whole name. Fold every
    # constant string expression and test the folded value.
    lines = text.splitlines()
    for node in ast.walk(tree):
        v = _fold_str(node)
        if isinstance(v, (str, bytes)) and STATUS_NAME.fullmatch(v if isinstance(v, str) else v.decode("latin-1")):
            ln = node.lineno
            out.append((ln, lines[ln - 1] + "\n" if ln - 1 < len(lines) else ""))
    return out


def _fold_str(node):
    """The value of a CONSTANT string expression (a literal, an implicit/explicit `+` concatenation, an
    f-string whose every hole is itself constant), else None. A hole on a variable (`f"__{kind}"`)
    cannot be folded; reading the global it names needs `.value(` / `.set_value(`, which
    `_py_global_access_violations` catches on any receiver."""
    import ast

    if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            elif isinstance(v, ast.FormattedValue) and v.conversion == -1 and v.format_spec is None:
                inner = _fold_str(v.value)
                if not isinstance(inner, str):
                    return None
                parts.append(inner)
            else:
                return None
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _fold_str(node.left), _fold_str(node.right)
        if isinstance(a, str) and isinstance(b, str):
            return a + b
    return None


_GLOBAL_OK_RECEIVER = "heap_ptr"  # the one non-status wasmtime Global the runtime touches (bump allocator)


def _py_global_access_violations(text: str) -> list[str] | None:
    """RECEIVER-AGNOSTIC: a wasmtime `Global` is read or written only by calling `.value(` / `.set_value(`
    on it. Outside `runtime/status.py` the one legitimate receiver is `heap_ptr`
    (`self.heap_ptr.value(store)` / `.set_value(store, sp)`), so EVERY other such call is a site,
    whatever the receiver: an alias (`g.set_value`), a `getattr(self, h)` result, a handle fetched by a
    computed name (`exports.get(f"__{kind}")`). Keyed on tokens (`.` NAME `(`), so a mention in a comment
    or string, or a plain `.value` attribute read, is not a site. None when the source does not tokenize."""
    import io
    import tokenize

    try:
        toks = [t for t in tokenize.generate_tokens(io.StringIO(text).readline)
                if t.type not in (tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT)]
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return None
    out = []
    for r, d, m, p in zip(toks, toks[1:], toks[2:], toks[3:]):
        if (d.string == "." and m.type == tokenize.NAME and m.string in ("value", "set_value") and p.string == "("
                and not (r.type == tokenize.NAME and r.string == _GLOBAL_OK_RECEIVER)):
            out.append(m.line)
    return out


_HANDLE = ("ovf", "err_code", "err_msg", "refuse")


def _py_handle_leaks(text: str) -> list[str] | None:
    """The instance's status HANDLES (`self.ovf` / `self.err_code` / `self.err_msg` / `self.refuse`, bound by
    name in `_Instance.__init__`) may flow only into the authority: the by-name lookup that binds them, or a
    `StatusRecord(...)` construction. Any other code use (`for g in (self.ovf, ...): g.set_value(...)`,
    `self.refuse.value(store)`) reads or writes the record past the authority -- the alias a `.value(` regex
    cannot see. Keyed on tokens (`self` `.` handle), so prose and an unrelated `A.refuse(...)` are not sites."""
    import io
    import tokenize

    try:
        toks = [t for t in tokenize.generate_tokens(io.StringIO(text).readline)
                if t.type not in (tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT)]
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return None
    out = []
    for a, b, c in zip(toks, toks[1:], toks[2:]):
        if a.string == "self" and b.string == "." and c.type == tokenize.NAME and c.string in _HANDLE:
            line = c.line
            if re.search(rf'self\.{c.string}\s*=\s*exports\.get\("__{c.string}"\)', line) or "StatusRecord(" in line:
                continue
            out.append(line)
    return out


def _single_reader_violations(tree: Path, chunk_dir: Path | None, glue: str | None) -> list[str]:
    """R-A3-9: only the authority reads the status record. Python: `runtime/status.py` alone reads
    or writes a status global's VALUE (`.value(` / `.set_value(`); `runtime/__init__.py` may only
    LOOK UP the exports by name. A Python site is a status name in a CODE token or a whole-name string
    literal, folded constant expressions included (`_py_status_access_lines`); prose and metadata strings
    are not sites. Receiver-agnostic backstop (`_py_global_access_violations`): every `.value(` /
    `.set_value(` call outside status.py must be on `heap_ptr`. JS: in the shim copies,
    the chunk and a fresh glue, every status token lies inside the settleCall body or the bound
    `__check_err` decoder; the direct runner's documented `poison_ovf` test hook is the one allowlisted
    write."""
    bad = []
    for p in sorted(tree.rglob("*.py")):
        rel = p.relative_to(tree).as_posix()
        text = p.read_text(encoding="utf-8", errors="replace")
        if rel.endswith("runtime/status.py"):
            continue
        for m in re.finditer(r"\b(?:ovf|err_code|err_msg|refuse)\.(?:value|set_value)\(", text):
            bad.append(f"{rel}: {m.group()}")
        sites = _py_status_access_lines(text)
        if sites is None:  # fail closed: every line carrying a status token is a site
            sites = [(i + 1, ln) for i, ln in enumerate(text.splitlines()) if STATUS.search(ln)]
        for _, line in dict.fromkeys(sites):
            if rel.endswith("runtime/__init__.py") and re.search(r'exports\.get\("__(?:ovf|err_code|err_msg|refuse)"\)', line):
                continue
            bad.append(f"{rel}: {line.strip()}")
        leaks = _py_handle_leaks(text)
        if leaks is None:  # fail closed
            leaks = [ln for ln in text.splitlines() if re.search(r"\bself\.(?:ovf|err_code|err_msg|refuse)\b", ln)]
        for line in dict.fromkeys(leaks):
            bad.append(f"{rel}: status handle outside the authority: {line.strip()}")
        gacc = _py_global_access_violations(text)
        if gacc is None:  # fail closed: every `.value(` / `.set_value(` not on heap_ptr
            gacc = [ln for ln in text.splitlines() if re.search(rf"(?<!\b{_GLOBAL_OK_RECEIVER})\.(?:value|set_value)\(", ln)]
        for line in dict.fromkeys(gacc):
            bad.append(f"{rel}: Global access outside the authority: {line.strip()}")
    js_files = [p for p in sorted(tree.rglob("*")) if p.suffix in (".mjs", ".js", ".html", ".tsx", ".ts", ".svelte")
                and "node_modules" not in p.parts and "templates" not in p.parts]
    if chunk_dir is not None:
        js_files += sorted(chunk_dir.glob("*.js"))
    sources = [(p.as_posix(), p.read_text(encoding="utf-8", errors="replace")) for p in js_files]
    if glue is not None:
        sources.append(("<fresh glue>", glue))
    for name, text in sources:
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)       # comments are prose, not readers
        text = re.sub(r"(?m)(^|\s)//.*$", r"\1", text)
        allowed = []
        if "function settleCall(" in text:
            allowed.append(_span(text, "function settleCall("))
        if "function __check_err(" in text:
            allowed.append(_span(text, "function __check_err("))
        rest = text
        for a in allowed:
            rest = rest.replace(a, "")
        for m in STATUS.finditer(rest):
            line = rest[rest.rfind("\n", 0, m.start()) + 1: rest.find("\n", m.start())].strip()
            if line.startswith(("//", "*", "/*")):
                continue
            if name.endswith("_node_runner.mjs") and "poison_ovf" in line:
                continue  # the documented stale-flag test hook (a write, not a status read)
            bad.append(f"{name}: {line}")
    return bad


def test_vf4_single_reader_lint(build):
    assert _single_reader_violations(REPO / "pythscribe", CHUNK_DIR, _fresh_glue(build)) == []


def test_vf4_single_reader_planted_reader_control(tmp_path, build):
    tree = tmp_path / "tree"
    shutil.copytree(REPO / "pythscribe", tree, ignore=shutil.ignore_patterns("node_modules", "templates", "__pycache__", "review"))
    (tree / "planted_adapter.py").write_text("def read(inst, store):\n    return inst.err_code.value(store)\n", encoding="utf-8")
    (tree / "planted_adapter.mjs").write_text("export const leak = (ex) => ex.__err_code.value;\n", encoding="utf-8")
    bad = _single_reader_violations(tree, None, None)
    assert any("planted_adapter.py" in b for b in bad) and any("planted_adapter.mjs" in b for b in bad), bad


def test_vf4_single_reader_token_rule_controls(tmp_path):
    """The Python arm keys on TOKENS (spine M3's `data/engine_ops.py` guard column mentions `__ovf` in
    metadata strings). Both directions: a by-name lookup (`exports.get("__err_code")`, a subscript, a
    single-quoted key), a code access (`ex.__refuse`) and an untokenizable file are RED; a metadata
    tuple, a docstring and a comment that MENTION a status name are not sites."""
    (tmp_path / "lookup_get.py").write_text('def r(exports):\n    return exports.get("__err_code")\n', encoding="utf-8")
    (tmp_path / "lookup_sub.py").write_text("def r(exports):\n    return exports['__ovf']\n", encoding="utf-8")
    (tmp_path / "attr.py").write_text("def r(ex):\n    return ex.__refuse\n", encoding="utf-8")
    (tmp_path / "broken.py").write_text('x = ("__err_msg"\n', encoding="utf-8")
    (tmp_path / "meta.py").write_text(
        '"""Mentions `__ovf` in prose."""\n# __err_code in a comment\n'
        "OPS = (('+', 'int,int', 'i64 checked', '__ovf -> output-int64-overflow', '-', 'int'),)\n", encoding="utf-8")
    (tmp_path / "alias_reset.py").write_text(
        "class I:\n    def call(self, store):\n        for g in (self.ovf, self.refuse):\n            g.set_value(store, 0)\n",
        encoding="utf-8")
    (tmp_path / "direct_read.py").write_text(
        "class I:\n    def call(self, store):\n        return int(self.refuse.value(store) or 0)\n", encoding="utf-8")
    (tmp_path / "runtime").mkdir()
    (tmp_path / "runtime" / "__init__.py").write_text(
        "class I:\n    def __init__(self, exports):\n        self.ovf = exports.get(\"__ovf\")\n"
        "    def call(self, store, S):\n        rec = S.StatusRecord(store, self.ovf, None, None, None, 'f', None)\n"
        "        raise A.refuse('not a status handle')\n", encoding="utf-8")
    bad = _single_reader_violations(tmp_path, None, None)
    for f in ("lookup_get.py", "lookup_sub.py", "attr.py", "broken.py", "alias_reset.py", "direct_read.py"):
        assert any(b.startswith(f + ":") for b in bad), (f, bad)
    assert not any(b.startswith(("meta.py:", "runtime/__init__.py:")) for b in bad), bad
    # pin of the by-name arm: a whole-name string literal is a site (treating every literal as prose would drop it)
    assert (1, 'exports.get("__err_code")\n') in _py_status_access_lines('exports.get("__err_code")\n')


def test_vf4_receiver_agnostic_global_access_controls(tmp_path, monkeypatch):
    """Shapes the token and handle rules cannot see, each RED. The DRY `getattr(self, h)` rewrite of the
    batch reset loop that was removed from `call_batch`, a handle fetched by a computed name
    (`f"__{kind}"`) and then read, an implicit `"__" "ovf"` concatenation, an explicit `+`, and a constant
    f-string `f"__{'ovf'}"`. The last three are lookups with no read, so the constant-fold rule must flag them
    by itself. GREEN: the five legitimate `heap_ptr` accesses, a `.value` attribute (not a call), and a mention
    in a string or comment. The existing negatives (metadata tuple, docstring, comment, authority path) are
    pinned GREEN in `test_vf4_single_reader_token_rule_controls`."""
    (tmp_path / "dry_reset.py").write_text(
        "class I:\n    def call(self, store):\n"
        "        for h in ('ovf', 'err_code', 'err_msg', 'refuse'):\n            getattr(self, h).set_value(store, 0)\n"
        "        return int(getattr(self, 'refuse').value(store) or 0)\n", encoding="utf-8")
    (tmp_path / "fstring_lookup.py").write_text(
        "def read(exports, store, kind):\n    g = exports.get(f'__{kind}')\n    return g.value(store)\n", encoding="utf-8")
    (tmp_path / "concat_lookup.py").write_text("def h(exports):\n    return exports.get('__' 'ovf')\n", encoding="utf-8")
    (tmp_path / "plus_lookup.py").write_text("def h(exports):\n    return exports.get('__err_' + 'code')\n", encoding="utf-8")
    (tmp_path / "const_fstring.py").write_text("def h(ex):\n    return getattr(ex, f\"__{'ovf'}\")\n", encoding="utf-8")
    (tmp_path / "heap_ok.py").write_text(
        "class I:\n    def call(self, store, r):\n        sp = self.heap_ptr.value(store) if self.heap_ptr is not None else 0\n"
        "        self.heap_ptr.set_value(store, (sp + 7) & ~7)\n        x = r.value\n"
        "        # g.set_value(store, 0) in a comment\n        return 'g.value(store)', x\n", encoding="utf-8")
    bad = _single_reader_violations(tmp_path, None, None)
    by = {f: [b for b in bad if b.startswith(f + ":")] for f in
          ("dry_reset.py", "fstring_lookup.py", "concat_lookup.py", "plus_lookup.py", "const_fstring.py", "heap_ok.py")}
    print("\n".join(bad))
    assert len([b for b in by["dry_reset.py"] if "Global access outside the authority" in b]) == 2, by
    assert any("Global access outside the authority: return g.value(store)" in b for b in by["fstring_lookup.py"]), by
    for f in ("concat_lookup.py", "plus_lookup.py", "const_fstring.py"):
        assert by[f], (f, bad)
    assert by["heap_ok.py"] == [], by
    # the paired mutant (the pre-SF1 lint): without the receiver-agnostic rule and the constant fold, the
    # token + handle rules see NONE of these shapes -- so the two new rules are what make them RED
    mod = sys.modules[__name__]
    monkeypatch.setattr(mod, "_py_global_access_violations", lambda text: [])
    monkeypatch.setattr(mod, "_fold_str", lambda node: None)
    old = _single_reader_violations(tmp_path, None, None)
    assert not any(b.startswith(f + ":") for b in old for f in by), old


# ======================================================================== the test-faults delivery
def test_release_pyths_rejects_test_fault(build, tmp_path):
    p = tmp_path / "t.ps"
    p.write_text("def t(x: int) -> int:\n    return x\n", encoding="utf-8")
    r = subprocess.run([str(build["pyths"]), "--test-fault", "status_drop", "compile", str(p), "--target", "js+wasm", "-o", str(tmp_path / "t.js")],
                       capture_output=True, text=True)
    assert r.returncode != 0 and "--test-fault" in (r.stderr + r.stdout), "a RELEASE pyths must not accept --test-fault"


def test_test_fault_registry(tmp_path):
    tf = _tf_pyths()
    p = tmp_path / "t.ps"
    p.write_text("def t(x: int) -> int:\n    return x\n", encoding="utf-8")
    r = subprocess.run([str(tf), "--test-fault", "no_such_fault", "compile", str(p), "-o", str(tmp_path / "t.js")], capture_output=True, text=True)
    assert r.returncode != 0 and "unknown --test-fault" in r.stderr
    faults = re.search(r"pub const FAULTS: &\[&str\] = &\[(.*?)\];", (REPO / "crates" / "pyths_codegen_wasm" / "src" / "test_faults.rs").read_text(encoding="utf-8"), re.S)
    names = re.findall(r'"(\w+)"', faults.group(1))
    assert len(names) == 13, names  # the pinned M1 registry size (+ W1 #596 `ovf_cause_table_off`, + #625 `glue_heap_cause_ignored`): a dropped control is RED
    for n in names:
        fault_region(n)  # each one applies and changes the body


# ============================================ V-F1 pip-only extra row: fuel exhaustion (a genuine trap)
def test_vf1_pip_fuel_exhaustion_is_the_trap_arm(build):
    """wasmtime's out-of-fuel trap is step (2): FuelExhausted, nothing written back, and the next call
    on the same instance (with budget) succeeds -- the entry clear leaves no stale status behind."""
    gate_import("wasmtime")
    from pythscribe.runtime import FuelExhausted, Sandbox, ServerKernel

    wasm = next(build["arts"]["m1l"].dir.glob("*.wasm"))
    k = ServerKernel.from_wasm(wasm, name="m1l", sandbox=Sandbox(fuel=2_000_000))
    out = [0, 0]
    with pytest.raises(FuelExhausted):
        k.call("spin", ["list[int]", "int"], [out, 10_000_000], read_back=[0], fuel=5_000)
    assert out == [0, 0], "a trap writes nothing back"
    r = k.call("spin", ["list[int]", "int"], [out, 4], read_back=[0], return_type="int")
    assert r.value == 6 and out == [1, 0]


# ============================== fable r1 BLOCKER-1: a param named like a glue binding is never shadowed
def test_glue_reserved_param_names_match_cpython(build, tmp_path):
    """`def h(out, __twin, __a, __r)` in a module WITH an arena (pooled strings): CPython gives
    `h([0, 0], 5, 1, 2) == 8` and `out == [5, 0]`. The PAIRED CONTROL serves the glue with the
    `$`-suffix undone: the wrapper's own `let __twin = false` shadows the parameter and the kernel
    silently computes with `__twin = 0` (RED); un-suffixing `__r` instead is the loud TDZ variant."""
    call = {"fn": "h", "args": [{"list": [0, 0]}, 5, 1, 2]}
    ref = [0, 0]
    ns: dict = {}
    exec(compile(KERNEL_RAISE, "<m1r>", "exec"), ns)
    want = ns["h"](ref, 5, 1, 2)
    r = run_glue(build, tmp_path, "m1r", [call])[0]
    assert r["ok"] and r["value"] == want == 8 and r["args"][0] == ref == [5, 0] and r["kc"] == 1, r
    # the SILENT arm (fable r2 NIT-A): un-suffix only `__twin$` -> the wrapper's `let __twin = false`
    # shadows it and the kernel computes with 0: 0 + 1 + 2 == 3, out == [0, 0], no error
    silent = run_glue(build, tmp_path, "m1r", [call], patch=lambda js: js.replace("__twin$", "__twin"))[0]
    # (#493a M2: the shadowing `false` is now a repr mismatch for the int param, so the call reroutes
    # to the twin with the wrapper's `__twin = true`: True + 1 + 2 == 4, out == [True, 0] -- still the
    # SILENT wrong value the control exists to show)
    assert silent["ok"] and silent["value"] in (3, 4) and silent["value"] != want and silent["args"][0] != ref, silent
    # (un-suffixing `__r$` too is the LOUD variant: a TDZ ReferenceError on `const __r`)
    loud = run_glue(build, tmp_path, "m1r", [call], patch=lambda js: js.replace("__r$", "__r"))[0]
    assert not loud["ok"] and loud["name"] == "ReferenceError", loud
