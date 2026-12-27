"""#493a paired negative controls on the host side (validation V5): channel R (NC19 skeleton, arms (a)
and (c); the S9-reset SPOT; E.14/E.15) on the pip server path, the npm js+wasm glue and the browser
shims, driven through a test-only PROBE kernel (plan §2.2: no #493a cell uses channel R before C.19 at
M3). The probe exports the status globals the compiler emits (`__refuse`, `__err_code`, `__ovf`) and
one function `probe(x: i64) -> i64`:

    x < 0   -> __refuse = 1 (`complex-result`), then `unreachable`   (a channel-R refusal)
    x == 0  -> `unreachable`                                          (a plain trap, e.g. an OOB)
    x == 1  -> __err_code = 1 (ValueError), return 0                  (a channel-E raise, W26's shape)
    else    -> x

Every control is PAIRED: the clean ladder is GREEN on the SPOT, and the named mutant turns it RED.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate
from pythscribe.runtime import ServerKernel, WasmRefused, WasmTrap, abi, status, wasmtime_available

REPO = Path(__file__).resolve().parents[2]
SETTLE_SRC = REPO / "crates" / "pyths_codegen_wasm" / "src" / "settle_call.js"
SHIMS = {
    "ffi": REPO / "pythscribe" / "ffi" / "list_buffer.mjs",
    "streamlit": REPO / "pythscribe" / "streamlit" / "wasm_component" / "list_buffer.mjs",
    "gradio-frontend": REPO / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs",
}
BEGIN, END = "// <settleCall:begin>", "// <settleCall:end>"

PROBE_WAT = """(module
  (global $refuse (export "__refuse") (mut i32) (i32.const 0))
  (global $err (export "__err_code") (mut i32) (i32.const 0))
  (global $ovf (export "__ovf") (mut i32) (i32.const 0))
  (func (export "probe") (param $x i64) (result i64)
    (if (i64.lt_s (local.get $x) (i64.const 0))
      (then (global.set $refuse (i32.const 1)) (unreachable)))
    (if (i64.eqz (local.get $x)) (then (unreachable)))
    (if (i64.eq (local.get $x) (i64.const 1))
      (then (global.set $err (i32.const 1)) (return (i64.const 0))))
    (local.get $x)))"""


def _probe_bytes() -> bytes:
    gate(wasmtime_available(), "wasmtime-py required")
    from _abi_helpers import stamped_probe_from_wat

    return stamped_probe_from_wat(PROBE_WAT)


# ------------------------------------------------------------------------------------------ pip


def _pip_calls(monkeypatch, fault: str | None) -> list[tuple[str, object]]:
    """The S9 sequence on ONE instance: refusal, normal, trap, raise, normal."""
    if fault:
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    else:
        monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    k = ServerKernel(_probe_bytes(), name="probe")
    out = []
    for x in (-1, 5, 0, 1, 7):
        try:
            out.append(("ok", k.call("probe", ["int"], [x], return_type="int").value))
        except WasmRefused as e:
            out.append(("refused", (e.wasm_refuse_code, e.wasm_refuse_reason, e.wasm_channel)))
        except WasmTrap as e:
            out.append(("trap", type(e).__name__))
        except ValueError as e:
            out.append(("raise", getattr(e, "wasm_err_code", None)))
    return out


PIP_CLEAN = [
    ("refused", (1, "complex-result", "R")),  # channel R: named, never a WasmTrap
    ("ok", 5),  # the ladder reset __refuse: a normal call returns
    ("trap", "WasmTrap"),  # S9: the plain trap is NOT reported as a refusal (the stale flag was cleared)
    ("raise", 1),  # channel E still raises its class (W26's shape)
    ("ok", 7),
]


def test_nc19_pip_channel_r_ladder_and_s9_reset(monkeypatch):
    assert _pip_calls(monkeypatch, None) == PIP_CLEAN


def test_nc19a_pip_ladder_skipping_refuse_goes_red(monkeypatch):
    """NC19 (a): a ladder that skips the `__refuse` check reports the refusal as a plain WasmTrap."""
    got = _pip_calls(monkeypatch, "refuse_skip")
    assert got != PIP_CLEAN and got[0] == ("trap", "WasmTrap"), got


def test_nc19c_pip_ladder_without_reset_goes_red(monkeypatch):
    """NC19 (c): with no ladder/prologue reset of `__refuse`, the S9 SPOT's plain trap is reported as a
    refusal (the stale flag from the first call)."""
    got = _pip_calls(monkeypatch, "refuse_no_reset")
    assert got != PIP_CLEAN and got[2][0] == "refused", got


def test_e15_abi_accepts_the_refuse_global():
    """E.15: the runtime's ABI gate accepts a module exporting the mutable `__refuse` global."""
    b = _probe_bytes()
    assert abi.check_abi_global_export(b) == abi.SUPPORTED_ABI_MAJOR
    assert "__refuse" in ServerKernel(b, name="probe").exports


# E.12 (M1 review should-fix): every SHIPPED optimizer command line, not a hand-built `-O2` one. The pip
# build runs `optimizer.wasm_opt_argv` (`-Os`); the Rust CLI runs `optimize.rs::wasm_opt_argv(level, ..)`,
# whose contract (`<level> <in> -o <out> <WASM_OPT_FEATURE_FLAGS>`, pinned by the Rust test
# `wasm_opt_argv_is_positional_contract_then_feature_flags` and the F10 mirror gate) is reproduced here for
# every `OptLevel` (`-Os` is what `pyths compile` ships; `-O2`/`-O3` are the other levels of the builder).
RUST_OPT_LEVELS = ("-Os", "-O2", "-O3")


def _shipped_argvs(prog, src, dst):
    from pythscribe.build import optimizer

    pip = optimizer.wasm_opt_argv(prog, src, dst)
    assert pip[1] == "-Os" and pip[2:5] == [str(src), "-o", str(dst)], pip  # the pip builder's shipped level
    out = {"pip-shipped": pip}
    for lvl in RUST_OPT_LEVELS:
        out[f"rust{lvl}"] = [str(prog), lvl, str(src), "-o", str(dst), *optimizer.WASM_OPT_FEATURE_FLAGS]
    return out


@pytest.mark.parametrize("builder", ["pip-shipped", *(f"rust{l}" for l in RUST_OPT_LEVELS)])
def test_e12_optimized_probe_keeps_the_refuse_global(builder, tmp_path):
    """E.12: wasm-opt (the pinned binaryen) run with each SHIPPED command line keeps the exported
    mutable `__refuse` / `__err_code` globals, so an optimized artifact still refuses and still raises."""
    from pythscribe.build import optimizer

    opt = optimizer.resolve_wasm_opt()
    gate(opt.available, f"wasm-opt (binaryen) required ({opt.error})")
    src, dst = tmp_path / "p.wasm", tmp_path / "p.opt.wasm"
    src.write_bytes(_probe_bytes())
    argv = _shipped_argvs(opt.path, src, dst)[builder]
    r = subprocess.run(argv, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    k = ServerKernel(dst.read_bytes(), name="probe-opt")
    assert {"__refuse", "__err_code"} <= set(k.exports)
    with pytest.raises(WasmRefused) as ei:
        k.call("probe", ["int"], [-2], return_type="int")
    assert ei.value.wasm_refuse_code == 1
    with pytest.raises(ValueError):
        k.call("probe", ["int"], [1], return_type="int")


# ----------------------------------------------------------------------------------- node (glue/shim)

NODE_HARNESS = r"""
import fs from "node:fs";
const [regionFile, wasmFile, twin] = process.argv.slice(2);
const region = fs.readFileSync(regionFile, "utf8");
const settle = new Function("__check_err", region + "\nreturn settleCall;")(
  (ex) => { const c = ex.__err_code.value; ex.__err_code.value = 0; const e = new Error("raised " + c); e.name = "ValueError"; throw e; });
const inst = new WebAssembly.Instance(new WebAssembly.Module(fs.readFileSync(wasmFile)), {});
const ex = inst.exports;
const fallback = twin === "1" ? () => "TWIN" : undefined;
const out = [];
for (const x of [-1n, 5n, 0n, 1n, 7n]) {
  try {
    const v = settle(ex, () => [x], (a) => ex.probe(...a), () => {}, fallback);
    out.push(["ok", String(v)]);
  } catch (e) {
    out.push([e.name, e.refuseCode ?? null, e.refuseReason ?? null]);
  }
}
console.log(JSON.stringify(out));
"""

# glue (a twin exists): the refusal is NEVER rerouted; the plain trap reroutes to the twin (S9: no
# refusal reason). shim (twin-less): the plain trap is a WasmTrap.
NODE_CLEAN = {
    "1": [["PythscribeRefused", 1, "complex-result"], ["ok", "5"], ["ok", "TWIN"], ["ValueError", None, None], ["ok", "7"]],
    "0": [["PythscribeRefused", 1, "complex-result"], ["ok", "5"], ["WasmTrap", None, None], ["ValueError", None, None], ["ok", "7"]],
}


def _region(text: str) -> str:
    text = text.replace("\r\n", "\n")
    return text[text.index(BEGIN): text.index(END) + len(END)]


def _node(region: str, twin: bool, tmp_path: Path) -> list:
    gate(subprocess.run(["node", "--version"], capture_output=True).returncode == 0, "node required")
    (tmp_path / "h.mjs").write_text(NODE_HARNESS, encoding="utf-8")
    (tmp_path / "region.js").write_text(region, encoding="utf-8")
    (tmp_path / "p.wasm").write_bytes(_probe_bytes())
    r = subprocess.run(["node", str(tmp_path / "h.mjs"), str(tmp_path / "region.js"), str(tmp_path / "p.wasm"), "1" if twin else "0"],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _glue_region(tmp_path: Path) -> str:
    """The settle region the SHIPPED compiler embeds in an emitted js+wasm glue."""
    from pythscribe.build import BuildError, find_pyths

    try:
        pyths = find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    (tmp_path / "g.py").write_text("def f(a: int) -> int:\n    return a + 1\n\nprint(f(1))\n", encoding="utf-8")
    r = subprocess.run([str(pyths), "compile", str(tmp_path / "g.py"), "--target", "js+wasm", "-o", str(tmp_path / "g.js")],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    glue = tmp_path / "g.glue.js"
    return _region(glue.read_text(encoding="utf-8"))


def _copies(tmp_path: Path) -> dict[str, str]:
    out = {"source": _region(SETTLE_SRC.read_text(encoding="utf-8"))}
    out.update({k: _region(p.read_text(encoding="utf-8")) for k, p in SHIMS.items()})
    out["glue"] = _glue_region(tmp_path)
    return out


@pytest.mark.parametrize("twin", [True, False], ids=["glue-with-twin", "shim-twinless"])
def test_nc19_js_channel_r_ladder_every_copy(tmp_path, twin):
    """The channel-R ladder of the ONE settleCall body, in every JS copy (source, the three synced shims,
    the emitted glue): a refusal throws PythscribeRefused naming the reason and is NEVER rerouted to the
    twin; the stale flag is cleared (S9), so the later plain trap reroutes (glue) / traps (shim)."""
    for name, region in _copies(tmp_path).items():
        assert _node(region, twin, tmp_path) == NODE_CLEAN["1" if twin else "0"], name


REFUSE_CHECK = "      if (ex.__refuse && ex.__refuse.value) {\n"


def test_nc19a_js_ladder_skipping_refuse_goes_red(tmp_path):
    """NC19 (a): a patched glue copy whose trap ladder skips the `__refuse` check returns the twin's
    value for the refusing call (the silent reroute channel R exists to forbid)."""
    region = _region(SETTLE_SRC.read_text(encoding="utf-8"))
    mutant = region.replace(REFUSE_CHECK, "      if (false) {\n")
    assert mutant != region, "mutation anchor missing (control vacuous)"
    got = _node(mutant, True, tmp_path)
    assert got != NODE_CLEAN["1"] and got[0] == ["ok", "TWIN"], got


def test_nc19c_js_ladder_without_reset_goes_red(tmp_path):
    """NC19 (c): a ladder (and prologue) that never clears `__refuse` reports the S9 SPOT's plain trap
    as a refusal."""
    region = _region(SETTLE_SRC.read_text(encoding="utf-8"))
    mutant = region.replace("  if (ex.__refuse) ex.__refuse.value = 0;\n", "").replace("        ex.__refuse.value = 0;\n", "")
    assert mutant.count("__refuse.value = 0") == 0 and mutant != region, "mutation anchors missing"
    got = _node(mutant, True, tmp_path)
    assert got != NODE_CLEAN["1"] and got[2][0] == "PythscribeRefused", got


# ------------------------------------------------------------------ NC20: the reason table, BY VALUE

_RS_PAIR = re.compile(r'\((\d+),\s*"([a-z0-9-]+)"\)')
_JS_TABLE = re.compile(r"__REFUSAL_REASONS\s*=\s*\{([^}]*)\}")
_JS_PAIR = re.compile(r'(\d+)\s*:\s*"([a-z0-9-]+)"')


def _rust_table() -> dict[int, str]:
    text = (REPO / "crates" / "pyths_codegen_wasm" / "src" / "abi.rs").read_text(encoding="utf-8")
    m = re.search(r"pub const REFUSAL_REASONS: &\[\(u32, &str\)\] = &\[(.*?)\];", text, re.S)
    assert m, "abi.rs REFUSAL_REASONS not found"
    return {int(a): b for a, b in _RS_PAIR.findall(m.group(1))}


def _js_table(text: str) -> dict[int, str]:
    m = _JS_TABLE.search(text)
    assert m, "no __REFUSAL_REASONS table"
    return {int(a): b for a, b in _JS_PAIR.findall(m.group(1))}


def _chunk() -> Path:
    cs = sorted((REPO / "pythscribe" / "gradio" / "wasm_function" / "backend" / "gradio_wasmfunction" / "templates" / "component").glob("list_buffer-*.js"))
    assert len(cs) == 1, cs
    return cs[0]


def _all_js_tables() -> dict[str, dict[int, str]]:
    out = {"settle_call.js": _js_table(SETTLE_SRC.read_text(encoding="utf-8"))}
    out.update({k: _js_table(p.read_text(encoding="utf-8")) for k, p in SHIMS.items()})
    out["gradio-chunk"] = _js_table(_chunk().read_text(encoding="utf-8"))
    return out


def test_nc20_refusal_reason_table_pinned_by_value():
    rust = _rust_table()
    assert rust and rust[1] == "complex-result", f"non-vacuity anchor: {rust}"
    assert status.REFUSAL_REASONS == rust, f"pip drifted: {status.REFUSAL_REASONS} vs {rust}"
    for name, t in _all_js_tables().items():
        assert t == rust, f"{name} drifted: {t} vs {rust}"


def _renumber(text: str, name: str, new_code: int) -> str:
    """The NC20 mutant, anchored STRUCTURALLY (RELPREP2 A7): the `__REFUSAL_REASONS` table is located by the same
    parser the pin reads (`_JS_TABLE`), and the pair naming `name` is renumbered inside that table, however the
    bundler lays it out (one line or one entry per line). An anchor miss -- no table, or not exactly one pair with
    that name -- FAILS, never skips."""
    m = _JS_TABLE.search(text)
    assert m, "mutation anchor missing: no __REFUSAL_REASONS table (control vacuous)"
    body = m.group(1)
    hits = [p for p in _JS_PAIR.finditer(body) if p.group(2) == name]
    assert len(hits) == 1, f"mutation anchor missing: {len(hits)} pairs named {name!r} in the table (control vacuous)"
    h = hits[0]
    body = body[:h.start(1)] + str(new_code) + body[h.end(1):]
    return text[:m.start(1)] + body + text[m.end(1):]


def test_nc20_one_sided_renumbering_goes_red():
    """NC20 control: a one-sided edit that RENUMBERS a reason but keeps its name (and the analogous
    renumbering of #508's `RuntimeError` 7 / `Exception` 8 in ONE copy) is caught by value."""
    rust = _rust_table()
    text = _chunk().read_text(encoding="utf-8")
    mutant = _renumber(text, "complex-result", 7)
    assert mutant != text, "mutation anchor missing (control vacuous)"
    assert _js_table(mutant) != rust
    from test_server_err_code_508 import _table_in
    from test_gradio_callback_shim_err import _hir_exception_codes

    hir = {v: k for k, v in _hir_exception_codes().items()}
    shim = SHIMS["ffi"].read_text(encoding="utf-8")
    swapped = shim.replace('7: "RuntimeError"', '7: "@@"').replace('8: "Exception"', '7: "Exception"').replace('7: "@@"', '8: "RuntimeError"')
    assert swapped != shim and _table_in(swapped) != hir, "the #508 table pin must catch a renumbering that keeps the names"
