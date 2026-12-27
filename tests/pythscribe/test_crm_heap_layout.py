"""#493b plan §4 (the #493c R-d interface; validation V1 W-B2 / V6 NC-B43): an array allocation never overlaps
the CRM data region, on every host.

The layout and the segments are read from the EMITTED module and the ONE layout map (`crm/layout.json`), never
from a literal. In Mb1a no element `**` is admitted (`crm-pending`), so the routine reaches an Array kernel
through a scalar `x ** y`, which splices `cr_pow` and its tables. The float32 half (`cr_powf`, W-B1, W-B3)
and the spine batch marshaller (TO-B11) are B-Mb1b's.

SPOT W-B2: a full element write, then the routine's data segments are byte-equal to the module's and the `**`
result carries the correctly rounded bits. Lanes: the js+wasm glue and the pip server. The direct harness is
covered by arm (c).

NC-B43 (a): the allocation base moved onto the CRM data. Arm (b) (the `__heap_ptr` emit) and W-B2s are
`numrepr_np_controls.rs::w_b2s_heap_starts_above_the_spliced_region`. Arm (c): each marshaller copy reads its base
from the module; a literal in one copy goes RED, naming the copy.
"""
from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import REPO, gate
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from pythscribe.build import BuildError, find_pyths
from pythscribe.runtime import wasmtime_available

np = pytest.importorskip("numpy")

LAYOUT = json.loads((REPO / "crates" / "pyths_codegen_wasm" / "src" / "crm" / "layout.json").read_text(encoding="utf-8"))
RUNTIME_INDEX = REPO / "runtime" / "src" / "index.js"

KERNEL = """def fill_then_pow(buf: Array[uint8, 1], o: Array[float64, 1], x: float, y: float, n: int) -> int:
    for i in range(n):
        buf[i] = buf[i] + 1
    o[0] = x ** y
    return n
"""

X, Y = 3.0, 34.0
CR_BITS = float(3**34)  # the D5p tie row: 3**34 is exactly half-way, CR is half-even


def _leb(b: bytes, i: int) -> tuple[int, int]:
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 0x7F) << s
        s += 7
        if not c & 0x80:
            return r, i


def data_segments(wasm: bytes) -> list[tuple[int, bytes]]:
    """The active data segments of a module (a minimal section reader: `i32.const` offsets only)."""
    assert wasm[:4] == b"\0asm"
    i, out = 8, []
    while i < len(wasm):
        sid = wasm[i]
        size, j = _leb(wasm, i + 1)
        if sid == 11:
            count, p = _leb(wasm, j)
            for _ in range(count):
                assert wasm[p] == 0 and wasm[p + 1] == 0x41, "an active segment with an i32.const offset"
                off, p = _leb(wasm, p + 2)
                assert wasm[p] == 0x0B
                n, p = _leb(wasm, p + 1)
                out.append((off, wasm[p:p + n]))
                p += n
        i = j + size
    return out


def _crm_segments(wasm: bytes) -> list[tuple[int, bytes]]:
    """The module's data inside the layout map's CRM range, each cross-checked against a map unit."""
    crm = LAYOUT["ranges"]["CRM"]
    units = {(u["start"], u["end"]): u["unit"] for u in crm["segments"]}
    segs = [(o, d) for o, d in data_segments(wasm) if crm["start"] <= o < crm["end"]]
    named = sorted(units[(o, o + len(d))] for o, d in segs)
    assert named == ["pow"], f"`cr_pow`'s tables, at the map's addresses: {named}"
    assert all(any(c != 1 for c in d) for _, d in segs), "each segment has a byte != 0x01 (the (a) pre-assertion)"
    return segs


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    try:
        pyths = find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(shutil.which("node") is not None, "node required for the glue lane")
    d = tmp_path_factory.mktemp("crmheap")
    (d / "k.ps").write_text(KERNEL, encoding="utf-8")
    r = subprocess.run([str(pyths), "compile", str(d / "k.ps"), "--target", "js+wasm", "-o", str(d / "k.js")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    glue = d / "k.glue.js"
    js = glue.read_text(encoding="utf-8")
    # both import forms the glue emits: `... from "pyths-runtime[/x]"` and #534 C6's side-effect
    # `import "pyths-runtime/crm/<f>";` (the routine module linked first; it has no `from`)
    js = re.sub(r'(from|import)\s+["\']pyths-runtime["\']', lambda m: f'{m.group(1)} "{RUNTIME_INDEX.as_uri()}"', js)
    js = re.sub(r'(from|import)\s+["\']pyths-runtime/([\w/.-]+)["\']',
                lambda m: f'{m.group(1)} "{(RUNTIME_INDEX.parent / (m.group(2) + ".js")).as_uri()}"', js)
    assert not re.search(r'(?:from|import)\s+["\']pyths-runtime', js), "an unrewritten pyths-runtime import is left"
    glue.write_text(js + "\nexport const __test_exports = () => __wasm;\n", encoding="utf-8")
    return {"glue": glue, "wasm": (d / "k.wasm").read_bytes()}


def _run_glue(glue: Path, n: int, segs: list[tuple[int, bytes]]) -> dict:
    ranges = json.dumps([[o, len(d)] for o, d in segs])
    code = f"""const m = await import({json.dumps(glue.as_uri())});
const buf = new Uint8Array({n}), o = new Float64Array(1);
let ret, threw = null;
try {{ ret = m.fill_then_pow(buf, o, {X}, {Y}, {n}); }} catch (e) {{ threw = String(e.name) + ": " + String(e.message); }}
const ex = m.__test_exports();
const segs = {ranges}.map(([p, len]) => Buffer.from(new Uint8Array(ex.memory.buffer, p, len)).toString("base64"));
console.log(JSON.stringify({{ ret: ret === undefined ? null : Number(ret), threw, o: o[0], segs, buf0: buf[0], bufN: buf[{n} - 1] }}));
"""
    r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _same(segs: list[tuple[int, bytes]], read: list[bytes]) -> bool:
    return all(d == got for (_, d), got in zip(segs, read))


def test_w_b2_glue_a_full_heap_write_leaves_the_crm_data_intact(built):
    segs = _crm_segments(built["wasm"])
    n = max(o + len(d) for o, d in segs) - min(o for o, _ in segs) + 4096
    R = _run_glue(built["glue"], n, segs)
    assert R["threw"] is None and R["ret"] == n, R["threw"]
    assert R["buf0"] == 1 and R["bufN"] == 1, "the kernel wrote every element"
    assert _same(segs, [base64.b64decode(s) for s in R["segs"]]), "O1: a CRM segment changed"
    assert R["o"] == CR_BITS, f"O2: {R['o']!r} != the CR bits {CR_BITS!r}"


def test_nc_b43a_glue_base_on_the_crm_data_is_red(built):
    """NC-B43 (a) on the glue: the FIRST allocation (`buf`, whose elements start 16 bytes past the base) is moved
    onto the lowest CRM segment, read from the module."""
    segs = _crm_segments(built["wasm"])
    seg_lo = min(o for o, _ in segs)
    seg_hi = max(o + len(d) for o, d in segs)
    n = seg_hi - seg_lo
    # W1 (#509/#504): `__array_to_wasm` allocates through THE aligned-allocation rule `__pyAlloc8` (was `raw` + align)
    anchor = "const ptr = __pyAlloc8(__wasm, 16 + n * d.esize);"
    js = built["glue"].read_text(encoding="utf-8")
    assert anchor in js, "the control's anchor is missing from the shipped glue"
    mutated = js.replace(anchor, f"const ptr = (globalThis.__FIRST ??= [{seg_lo - 16}]).length ? globalThis.__FIRST.pop() : __pyAlloc8(__wasm, 16 + n * d.esize);", 1)
    glue = built["glue"].with_name("k_nc43a.glue.js")
    glue.write_text(mutated, encoding="utf-8")
    R = _run_glue(glue, n, segs)
    # (i) containment holds by construction: elements at `seg_lo`, `n` bytes, up to `seg_hi`
    read = [base64.b64decode(s) for s in R["segs"]]
    assert all(set(got) == {1} for got in read), "the kernel left every byte of each segment 0x01"
    assert not _same(segs, read), "NC-B43 (a): O1 is RED on the mutant"
    assert R["threw"] is not None or R["o"] != CR_BITS, "O2 non-discriminating: the corrupted tables gave the CR bits"


def _server_kernel(import_source):
    from pythscribe import binding_of

    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(wasmtime_available(), "wasmtime-py required for the server path")
    m = import_source("from __future__ import annotations\nfrom pythscribe import wasm\n\n@wasm\n" + KERNEL, "crmheap")
    b = binding_of(m.fill_then_pow)
    b.ensure_compiled()
    assert b.mode == "server", f"the kernel must be admitted ({b.mode}: {b.mode_reason} {b._jit_reason})"
    return m.fill_then_pow, b


@pytest.fixture
def _jit_on(monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)


def test_w_b2_pip_a_full_heap_write_leaves_the_crm_data_intact(built, import_source, _jit_on):
    fn, b = _server_kernel(import_source)
    segs = _crm_segments(built["wasm"])
    n = max(o + len(d) for o, d in segs) - min(o for o, _ in segs) + 4096
    buf, o = np.zeros(n, dtype=np.uint8), np.zeros(1)
    assert fn(buf, o, X, Y, n) == n
    assert b.server_calls == 1 and b.python_calls == 0, "the kernel itself ran"
    inst = b.server._instance()
    assert _same(segs, [bytes(inst.memory.read(inst.store, p, p + len(d))) for p, d in segs]), "O1"
    assert o[0] == CR_BITS and buf.min() == 1 and buf.max() == 1


def test_nc_b43a_pip_base_on_the_crm_data_is_red(built, import_source, _jit_on):
    """NC-B43 (a) on pip: a test-only monkeypatch of the instance's allocator (never a shipped flag)."""
    fn, b = _server_kernel(import_source)
    segs = _crm_segments(built["wasm"])
    seg_lo = min(o for o, _ in segs)
    n = max(o + len(d) for o, d in segs) - seg_lo
    inst = b.server._instance()
    real, seen = inst.alloc, []

    def mutant(store, size):
        if seen:
            return real(store, size)
        seen.append(seg_lo - 16)
        return seen[0]

    inst.alloc = mutant
    buf, o = np.zeros(n, dtype=np.uint8), np.zeros(1)
    try:
        outcome = fn(buf, o, X, Y, n)
    except Exception as e:  # noqa: BLE001 -- a trap in the corrupted routine is one of the RED outcomes
        outcome = e
    assert seen == [seg_lo - 16], "the first allocation took the mutated base"
    read = [bytes(inst.memory.read(inst.store, p, p + len(d))) for p, d in segs]
    assert all(set(got) == {1} for got in read), "the kernel left every byte of each segment 0x01"
    assert not _same(segs, read), "NC-B43 (a): O1 is RED on the mutant"
    assert isinstance(outcome, Exception) or o[0] != CR_BITS, "O2 non-discriminating"


# -------------------------------------------------------------- (c) every marshaller copy, structural
ALLOC = r"(?:\bex|\bw|__wasm)\.__alloc\(|\bself\.alloc\(store,"
HEAP = r"(?:\bex|\bw|__wasm)\.__heap_ptr\b[^\n]*\.value\b|\bself\.heap_ptr\.value\(store\)"
GRADIO = REPO / "pythscribe" / "gradio" / "wasm_function"
COPIES = {
    "pip runtime": REPO / "pythscribe" / "runtime" / "__init__.py",
    "ffi shim": REPO / "pythscribe" / "ffi" / "list_buffer.mjs",
    "gradio frontend": GRADIO / "frontend" / "list_buffer.mjs",
    "gradio built chunk": next((GRADIO / "backend" / "gradio_wasmfunction" / "templates" / "component").glob("list_buffer-*.js")),
    "streamlit": REPO / "pythscribe" / "streamlit" / "wasm_component" / "list_buffer.mjs",
    "glue (bridge.rs)": REPO / "crates" / "pyths_codegen_wasm" / "src" / "bridge.rs",
    "direct harness": REPO / "tests" / "differential" / "wasm_net" / "run_wasm_direct.mjs",
}


def base_problems(texts: dict[str, str]) -> list[str]:
    """A copy is RED unless it allocates through the module's `__alloc` and saves the module's `__heap_ptr`."""
    out = []
    for name, text in texts.items():
        if not re.search(ALLOC, text):
            out.append(f"{name}: no allocation through the module's `__alloc`")
        if not re.search(HEAP, text):
            out.append(f"{name}: no read of the module's `__heap_ptr` export")
    return out


def _texts() -> dict[str, str]:
    return {k: p.read_text(encoding="utf-8") for k, p in COPIES.items()}


def test_every_marshaller_copy_takes_its_base_from_the_module():
    assert base_problems(_texts()) == []


@pytest.mark.parametrize("copy", list(COPIES))
@pytest.mark.parametrize("arm", ["alloc", "heap"])
def test_nc_b43c_a_literal_base_in_one_copy_is_red(copy, arm):
    texts = _texts()
    texts[copy], n = re.subn(ALLOC if arm == "alloc" else HEAP, "1024", texts[copy])
    assert n, "the mutant changed nothing"
    problems = base_problems(texts)
    assert len(problems) == 1 and problems[0].startswith(f"{copy}: "), problems
