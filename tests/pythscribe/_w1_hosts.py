"""W1 (plans/PLAN_W1.md): the shared host legs of the W1 boundary test and the #580 edge sweep.

Every leg runs the SHIPPED artifact: the compiler's own `.wasm` / glue output, the committed `list_buffer.mjs`
shim copies (under node and inside headless Chromium), and the pip server (`ServerKernel.call`). The JS legs go
through ONE driver, `_w1_runner_js.RUNNER_JS` (its header documents the value encodings).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from conftest import REPO, gate

from _w1_runner_js import NODE_V8_FLAGS, read_results, runner_path, spec_module
SHIM_COPIES = {
    "ffi": REPO / "pythscribe" / "ffi" / "list_buffer.mjs",
    "gradio": REPO / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs",
    "streamlit": REPO / "pythscribe" / "streamlit" / "wasm_component" / "list_buffer.mjs",
}
RUNTIME_INDEX = REPO / "runtime" / "src" / "index.js"
CHUNK_DIR = REPO / "pythscribe" / "gradio" / "wasm_function" / "backend" / "gradio_wasmfunction" / "templates" / "component"


def gradio_chunk() -> tuple[Path, dict]:
    """The BUILT Gradio list_buffer chunk and its {call, instantiate} export aliases."""
    cs = sorted(CHUNK_DIR.glob("list_buffer-*.js"))
    assert len(cs) == 1, f"expected exactly one built list_buffer chunk, found {cs}"
    text = cs[0].read_text(encoding="utf-8")
    m = re.search(r"export \{([^}]*)\};?\s*$", text.strip())
    assert m, "the chunk has no export clause"
    alias = {}
    for part in m.group(1).split(","):
        local, _, a = part.strip().partition(" as ")
        alias[local.strip()] = (a or local).strip()
    return cs[0], {"call": alias["call"], "instantiate": alias["instantiate"]}


def pyths() -> Path:
    from pythscribe.build import BuildError, find_pyths
    try:
        p = find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
        raise
    gate(shutil.which("node") is not None, "node is required for the JS host legs")
    return p


def tf_pyths() -> Path:
    cand = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or str(
        REPO / "target" / "test-faults" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    gate(Path(cand).is_file(), f"the test-faults pyths is a REQUIRED oracle for the RED controls: {cand}")
    return Path(cand)


def compile_ps(src: Path, out: Path, target: str, binary: Path | None = None, fault: str | None = None) -> None:
    cmd = [str(binary or pyths())]
    if fault:
        cmd += ["--test-fault", fault]
    cmd += ["compile", str(src), "--target", target, "-o", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, f"{' '.join(cmd)} failed:\n{r.stderr}\n{r.stdout}"


def rewire(path: Path) -> None:
    """Point a js+wasm glue's `pyths-runtime` imports at this tree's runtime (the test_numeric_repr_493_m2_glue
    rewrite)."""
    js = path.read_text(encoding="utf-8")
    js = re.sub(r'from\s+["\']pyths-runtime["\']', f'from "{RUNTIME_INDEX.as_uri()}"', js)
    js = re.sub(r'^import "pyths-runtime/', 'import {} from "pyths-runtime/', js, flags=re.M)
    js = re.sub(r'from\s+["\']pyths-runtime/([\w/.-]+)["\']',
                lambda m: f'from "{(RUNTIME_INDEX.parent / (m.group(1) + ".js")).as_uri()}"', js)
    # the twin module of a source that imports the `@wasm` decorator: an identity decorator on the JS side
    js = js.replace('import { wasm } from "pythscribe";', "const wasm = (f) => f;")
    path.write_text(js, encoding="utf-8", newline="\n")  # LF, byte-exact on Windows too (as _w1_sweep.rewire)


def run_js(spec: dict, workdir: Path, timeout: int = 600) -> list:
    """Run one W1 runner spec; return its per-call results."""
    f = workdir / f"spec_{abs(hash(json.dumps(spec, sort_keys=True))) % 10**12}.json"
    f = spec_module(spec, f)
    r = subprocess.run(["node", *NODE_V8_FLAGS, str(runner_path()), str(f)], capture_output=True, text=True, timeout=timeout)
    assert r.returncode == 0, f"w1 runner failed ({spec['mode']}):\n{r.stderr[-4000:]}"
    out = read_results(r.stdout)
    assert len(out) == len(spec["calls"]), (len(out), len(spec["calls"]))
    return out


def browser_available() -> bool:
    r = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True, text=True,
                       cwd=str(runner_path().parent))
    return r.returncode == 0


def heap_base(wasm: Path) -> int | None:
    """The emitted module's initial `__heap_ptr` (None when it exports no heap)."""
    import wasmtime as wt
    engine = wt.Engine()
    store = wt.Store(engine)
    module = wt.Module(engine, wasm.read_bytes())
    imports = []
    for imp in module.imports:
        assert imp.module == "math", f"unexpected import {imp.module}.{imp.name}"
        ft = imp.type
        import math
        fn = getattr(math, imp.name, None) or {"fabs": abs, "pow": pow}[imp.name]
        imports.append(wt.Func(store, ft, (lambda f: (lambda *a: f(*a)))(fn)))
    inst = wt.Instance(store, module, imports)
    g = inst.exports(store).get("__heap_ptr")
    return None if g is None else int(g.value(store))
