"""#826: every custom section a LOADER reads is one the optimizer carries across (`PRESERVED_SECTIONS`).

The optimizer keeps a hand list of sections (`pythscribe/build/optimizer.py::PRESERVED_SECTIONS`, mirrored by
`optimize.rs::PRESERVED_SECTIONS`); the loaders read sections elsewhere. #634 added `pyths.bindings`, read by the pip
loader (`_binding_proof.py`), and no list changed, so a stripping optimizer silently turned every function back into
its Python body. This is the check at the sink: a kernel is built, loaded and called through each lane while every
section NAME a loader reads is recorded AT THE READ, and the recorded set must be within the list:

- pip lane: `_binding_proof.custom_sections` and `runtime.abi.find_custom_sections` wrapped (build, import, call);
- the JS hosts: `WebAssembly.Module.customSections` wrapped in a node run of each `list_buffer.mjs` shim
  (`instantiate` + `call`) and of the `js+wasm` glue (`__checkPythsAbi`).

A section a loader starts to read later fails here until it is listed. Paired controls: the entry dropped from the list
(RED naming `pyths.bindings`) and a planted loader read of a section that is not listed (RED naming it).
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from conftest import REPO, gate_node

import pythscribe._binding_proof as _bp
import pythscribe.build.optimizer as optmod
import pythscribe.runtime.abi as _abi

SHIMS = {
    "ffi": REPO / "pythscribe" / "ffi" / "list_buffer.mjs",
    "streamlit": REPO / "pythscribe" / "streamlit" / "wasm_component" / "list_buffer.mjs",
    "gradio-frontend": REPO / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs",
}
KERNEL_PS = "def hello(x: float) -> float:\n    return x + 2.0\n"
SHIM_READ = "const secs = WebAssembly.Module.customSections(module, ABI_SECTION_NAME);"
PLANTED = "pyths.extra"

# preloaded with `node --import`: records the NAME of every `customSections` read to $SINK_RECORD, one per line
RECORDER_JS = r'''import { appendFileSync } from "node:fs";
const orig = WebAssembly.Module.customSections;
WebAssembly.Module.customSections = function (module, name) {
  appendFileSync(process.env.SINK_RECORD, String(name) + "\n");
  return orig.call(this, module, name);
};
'''
SHIM_RUN_JS = r'''import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const [, , shim, wasm] = process.argv;
const ns = await import(pathToFileURL(shim).href);
const src = readFileSync(shim, "utf-8");
const m = /export\s*\{([^}]*)\}\s*;?\s*$/.exec(src);
const names = { call: "call", instantiate: "instantiate" };
if (m) for (const [, a, b] of m[1].matchAll(/([\w$]+)\s+as\s+([\w$]+)/g)) if (a in names) names[a] = b;
const k = await ns[names.instantiate](await WebAssembly.compile(readFileSync(wasm)));
console.log(JSON.stringify(Number(ns[names.call](k, "hello", ["float"], [1.0], { returnType: "float" }).value)));
'''
GLUE_RUN_JS = r'''import { pathToFileURL } from "node:url";
const ns = await import(pathToFileURL(process.argv[2]).href);
console.log(JSON.stringify(ns.hello(1.0)));
'''


def unlisted(recorded: set[str], listed=None) -> list[str]:
    """The recorded section names the optimizer list does not carry (the check's one equality)."""
    listed = optmod.PRESERVED_SECTIONS if listed is None else listed
    return sorted(set(recorded) - set(listed))


def _pyths() -> str:
    from pythscribe.build import find_pyths
    return str(find_pyths())


def _compile(d: Path, target: str, out: str) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    (d / "k.ps").write_text(KERNEL_PS, encoding="utf-8")
    p = subprocess.run([_pyths(), "compile", str(d / "k.ps"), "--target", target, "-o", str(d / out)],
                       capture_output=True, text=True, encoding="utf-8", timeout=300,
                       env=os.environ | {"PYTHS_NO_CACHE": "1"})
    assert p.returncode == 0, p.stderr[-3000:]
    return d / out


def _node_recorded(tmp: Path, argv: list[str]) -> tuple[set[str], str]:
    rec, pre = tmp / "record.txt", tmp / "recorder.mjs"
    rec.write_text("", encoding="utf-8")
    pre.write_text(RECORDER_JS, encoding="utf-8")
    p = subprocess.run([gate_node(), "--import", pre.as_uri(), *argv], capture_output=True, text=True,
                       encoding="utf-8", timeout=300, env=os.environ | {"SINK_RECORD": str(rec)})
    assert p.returncode == 0, p.stderr[-3000:]
    return set(rec.read_text(encoding="utf-8").split()), p.stdout.strip()


def shim_lane(tmp: Path, shim: Path, plant: str | None = None) -> set[str]:
    wasm = _compile(tmp / "wasm", "wasm", "k.wasm")
    if plant is not None:  # a loader that reads one more section (the control's planted read)
        text = shim.read_text(encoding="utf-8")
        assert text.count(SHIM_READ) == 1
        shim = tmp / "planted_list_buffer.mjs"
        shim.write_text(text.replace(SHIM_READ, f"WebAssembly.Module.customSections(module, {json.dumps(plant)}); "
                                                + SHIM_READ), encoding="utf-8")
    run = tmp / "run_shim.mjs"
    run.write_text(SHIM_RUN_JS, encoding="utf-8")
    names, out = _node_recorded(tmp, [str(run), str(shim), str(wasm)])
    assert json.loads(out) == 3.0, out
    return names


def glue_lane(tmp: Path) -> set[str]:
    entry = _compile(tmp / "jw", "js+wasm", "k.js")
    nm = tmp / "node_modules"
    nm.mkdir(exist_ok=True)
    os.symlink(REPO / "runtime", nm / "pyths-runtime", target_is_directory=True)
    run = tmp / "run_glue.mjs"
    run.write_text(GLUE_RUN_JS, encoding="utf-8")
    names, out = _node_recorded(tmp, [str(run), str(entry)])
    assert json.loads(out) == 3.0, out
    return names


def pip_lane(tmp: Path, monkeypatch, plant: str | None = None) -> set[str]:
    from test_wheel_m3_optimizer import _build, _env_no_optimizer, _run_hello, _write_kernel
    names: set[str] = set()
    bp_read, abi_read, abi_section = _bp.custom_sections, _abi.find_custom_sections, _abi.read_abi_section

    def bp_rec(data, name):
        names.add(name.decode() if isinstance(name, bytes) else str(name))
        return bp_read(data, name)

    def abi_rec(data, name):
        names.add(name.decode() if isinstance(name, bytes) else str(name))
        return abi_read(data, name)

    def abi_planted(data, *a, **kw):  # the loader reads one more section (the control's planted read)
        _abi.find_custom_sections(data, plant)
        return abi_section(data, *a, **kw)

    with monkeypatch.context() as m:
        m.setattr(_bp, "custom_sections", bp_rec)
        m.setattr(_abi, "find_custom_sections", abi_rec)
        if plant is not None:
            m.setattr(_abi, "read_abi_section", abi_planted)
        _env_no_optimizer(m, tmp)
        src = _write_kernel(tmp / "pip")
        _build(src)
        out, mode = _run_hello(src)
    assert (out, mode) == (3.0, "server")
    return names


@pytest.fixture(scope="module")
def recorded(tmp_path_factory) -> dict[str, set[str]]:
    mp = pytest.MonkeyPatch()
    try:
        lanes = {"pip": pip_lane(tmp_path_factory.mktemp("pip"), mp)}
    finally:
        mp.undo()
    for name, shim in SHIMS.items():
        lanes[f"shim:{name}"] = shim_lane(tmp_path_factory.mktemp(f"shim-{name}"), shim)
    lanes["glue:js+wasm"] = glue_lane(tmp_path_factory.mktemp("glue"))
    print("SINK-RECORDED:", json.dumps({k: sorted(v) for k, v in lanes.items()}))
    return lanes


def test_every_section_a_loader_reads_is_preserved(recorded):
    every = set().union(*recorded.values())
    assert all(recorded.values()), {k: sorted(v) for k, v in recorded.items()}  # each lane read a section
    assert {"pyths.abi", "pyths.bindings"} <= every, sorted(every)  # not vacuous: both loader sections were seen
    assert unlisted(every) == [], f"sections the loaders read that PRESERVED_SECTIONS does not carry: {unlisted(every)}"


def test_rust_and_python_lists_are_one_list():
    """`optimize.rs::PRESERVED_SECTIONS` names the same sections in the same order (constants resolved)."""
    import re
    rs = (REPO / "crates" / "pyths_codegen_wasm" / "src" / "optimize.rs").read_text(encoding="utf-8")
    body = re.search(r"pub const PRESERVED_SECTIONS: \[&str; \d+\] = \[(.*?)\];", rs, re.S).group(1)
    consts = {
        "GENERATED_SECTION_NAME": ("optimize.rs", "GENERATED_SECTION_NAME"),
        "crate::abi::ABI_SECTION_NAME": ("abi.rs", "ABI_SECTION_NAME"),
        "crate::bindings::BINDINGS_SECTION_NAME": ("bindings.rs", "BINDINGS_SECTION_NAME"),
    }
    names = []
    for tok in [t.strip() for t in body.split(",") if t.strip()]:
        f, c = consts[tok]
        src = (REPO / "crates" / "pyths_codegen_wasm" / "src" / f).read_text(encoding="utf-8")
        names.append(re.search(rf'pub const {c}: &str = "([^"]+)";', src).group(1))
    assert tuple(names) == optmod.PRESERVED_SECTIONS


def test_control_entry_dropped_names_the_section(recorded):
    """PAIRED CONTROL: the list without `pyths.bindings` (the pre-#826 list) is RED, naming it."""
    every = set().union(*recorded.values())
    dropped = tuple(n for n in optmod.PRESERVED_SECTIONS if n != "pyths.bindings")
    assert unlisted(every, dropped) == ["pyths.bindings"]


def test_control_planted_read_names_the_new_section(tmp_path, monkeypatch):
    """PAIRED CONTROL: a loader that starts to read a section the list does not carry is RED, naming it -- in the
    pip loader and in a JS host."""
    assert PLANTED not in optmod.PRESERVED_SECTIONS
    assert unlisted(pip_lane(tmp_path / "pip", monkeypatch, plant=PLANTED)) == [PLANTED]
    assert unlisted(shim_lane(tmp_path / "shim", SHIMS["ffi"], plant=PLANTED)) == [PLANTED]
