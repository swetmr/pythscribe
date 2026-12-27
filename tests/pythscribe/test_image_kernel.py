"""M1 kernel gates (no browser needed): the compiled `downscale_box`, run through the SAME
list-buffer FFI shim the component uses (under Node), must equal (K1) an independent NumPy
box reference EXACTLY, (K2) Pillow's rounded box filter within +-1, and (K3) the plain-Python
kernel (the shipped fallback) exactly -- on the committed SPOT images and on a Hypothesis
sweep of random images/factors. Paired negative controls, each provably RED:
  K4 a seeded off-by-one in the kernel (compiled from mutated source) is REFUSED by K1;
  K5 a poisoned JS twin in the glue changes NOTHING on the shim path (the twin is not on
     that path) while the same poison IS observable on the glue path (so the control is
     not vacuous): resolution, not behaviour-only;
  K6 a corrupt .wasm makes the shim THROW (never a silent fallback);
  K7 the glue's list marshallers keep the layout the shim pins (invariants over every DataView
     access; RED under seeded layout mutations), and K7b the shipped glue module and the shim
     write byte-identical list memory (RED when one element byte differs);
  K8 the component's shim copy is byte-identical to the canonical one.
"""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from conftest import REPO, gate, gate_node, import_module_from
from pythscribe import binding_of
from pythscribe.build import build_module
from pythscribe.ffi import SHIM, FfiError, run_kernel, signature_of

IMG_DIR = REPO / "examples" / "gradio-image-preprocess"
TEST_IMAGES = sorted((IMG_DIR / "test_images").glob("*.jpg"))
sys.path.insert(0, str(IMG_DIR))
import reference as R  # noqa: E402

MAX_DIM = 512


@pytest.fixture(autouse=True, scope="module")
def _need_node():
    gate_node()


@pytest.fixture(scope="module")
def kernels():
    return import_module_from(IMG_DIR / "kernels.py", "kernels_image_for_tests")


@pytest.fixture(scope="module")
def down(kernels):
    b = binding_of(kernels.downscale_box)
    gate(b.artifact is not None, f"downscale_box artifact not usable ({b.artifact_status}); run `python -m pythscribe.build examples/gradio-image-preprocess/kernels.py`")
    return b


@pytest.fixture(scope="module")
def scale_b(kernels):
    b = binding_of(kernels.box_scale)
    gate(b.artifact is not None, f"box_scale artifact not usable ({b.artifact_status})")
    return b


def shim_downscale(wasm: Path, rgb: np.ndarray, scale: int, *, param_types=None) -> tuple[int, np.ndarray, dict]:
    """Run the kernel through the shim on `rgb`; returns (returned count, HxWx3 uint8, raw)."""
    h, w = rgb.shape[:2]
    ow, oh = w // scale, h // scale
    d = Path(tempfile.mkdtemp(prefix="m1shim_"))
    try:
        inp, outp = d / "in.i32", d / "out.i32"
        R.pack(rgb).astype("<i4").tofile(inp)
        [r] = run_kernel(
            wasm, "downscale_box", param_types or ["list[int]", "int", "int", "int", "list[int]"],
            [{"args": [{"i32_file": str(inp)}, w, h, scale, {"zeros": ow * oh}], "read_back": [4], "out_files": {"4": str(outp)}}],
        )
        if not r["ok"]:
            raise FfiError(r["error"])
        out = np.fromfile(outp, dtype="<i4")
        return int(r["value"]), R.unpack(out, ow, oh), r
    finally:
        shutil.rmtree(d, ignore_errors=True)


def shim_scale(wasm: Path, w: int, h: int, max_dim: int) -> int:
    [r] = run_kernel(wasm, "box_scale", ["int", "int", "int"], [{"args": [w, h, max_dim]}])
    assert r["ok"], r
    return int(r["value"])


# ----------------------------------------------------------------------------- positives
@pytest.mark.parametrize("image", TEST_IMAGES, ids=[p.name for p in TEST_IMAGES])
def test_k1_k2_spot_images_shim_equals_numpy_exactly_and_pillow_within_1(down, scale_b, image):
    rgb = R.load_rgb(image)
    h, w = rgb.shape[:2]
    scale = shim_scale(scale_b.artifact.wasm, w, h, MAX_DIM)
    assert scale == R.choose_scale(w, h, MAX_DIM) and max(w // scale, h // scale) <= MAX_DIM
    n, got, raw = shim_downscale(down.artifact.wasm, rgb, scale)
    ref = R.box_reference(rgb, scale)
    assert n == ref.shape[0] * ref.shape[1]
    assert got.shape == ref.shape
    assert np.array_equal(got, ref), f"{image.name}: max |diff| {int(np.abs(got.astype(int) - ref.astype(int)).max())}"
    pil = R.pillow_reduce(rgb, scale)
    assert int(np.abs(got.astype(int) - pil.astype(int)).max()) <= 1
    assert R.checksum_rgb(got) == R.checksum_rgb(ref)
    assert "downscale_box" in raw["exports"] and raw["how"] == "node-file"


@pytest.mark.parametrize("w,h,scale", [(5, 5, 2), (641, 481, 2), (13, 7, 3), (64, 48, 8)])
def test_k2b_pillow_oracle_on_the_kernels_domain_non_divisible(down, w, h, scale):
    """Non-divisible SPOTs (opus r2/NS-1): the kernel drops the trailing partial block, and so
    must the Pillow oracle (`Image.reduce` alone would average it into an extra row/column).
    Reverting the crop in `pillow_reduce` makes the shape assertion go RED here."""
    rgb = np.random.default_rng(w * 1000 + h).integers(0, 256, (h, w, 3), dtype=np.uint8)
    n, got, _ = shim_downscale(down.artifact.wasm, rgb, scale)
    ref = R.box_reference(rgb, scale)
    pil = R.pillow_reduce(rgb, scale)
    assert got.shape == ref.shape == pil.shape == (h // scale, w // scale, 3)
    assert n == (h // scale) * (w // scale)
    assert np.array_equal(got, ref)
    assert int(np.abs(got.astype(int) - pil.astype(int)).max()) <= 1
    # and the UNcropped Pillow reduce is indeed a different domain (the control is not vacuous)
    from PIL import Image

    raw = np.asarray(Image.fromarray(rgb, "RGB").reduce(scale))
    assert raw.shape != ref.shape or (w % scale == 0 and h % scale == 0)


def test_k3_python_fallback_equals_reference(kernels, down):
    """The plain-Python kernel (what runs server-side without an artifact) is the same spec."""
    rgb = R.load_rgb(TEST_IMAGES[0])
    h, w = rgb.shape[:2]
    scale = binding_of(kernels.box_scale).run_python(w, h, MAX_DIM)  # the Python body, explicitly (M1.5)
    ow, oh = w // scale, h // scale
    px = R.pack(rgb).ravel().tolist()
    out = [0] * (ow * oh)
    before = down.calls()
    n = down.run_python(px, w, h, scale, out)  # the PYTHON body explicitly (M1.5: a bare call takes the server path when wasmtime is installed)
    assert down.calls() == before + 1  # the binding counted the Python run (the path marker)
    assert n == ow * oh
    assert np.array_equal(R.unpack(np.asarray(out), ow, oh), R.box_reference(rgb, scale))


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    w=st.integers(1, 48), h=st.integers(1, 48), scale=st.integers(1, 9),
    seed=st.integers(0, 2**31 - 1),
)
def test_k1_sweep_shim_equals_numpy_and_python(down, kernels, w, h, scale, seed):
    """Random images x random box factors: shim (WASM) == NumPy == plain Python, exactly.
    Sizes not divisible by `scale` exercise the dropped-tail clause of the contract."""
    if w // scale == 0 or h // scale == 0:
        scale = 1
    rgb = np.random.default_rng(seed).integers(0, 256, (h, w, 3), dtype=np.uint8)
    n, got, _ = shim_downscale(down.artifact.wasm, rgb, scale)
    ref = R.box_reference(rgb, scale)
    assert n == ref.shape[0] * ref.shape[1]
    assert np.array_equal(got, ref)
    ow, oh = w // scale, h // scale
    out = [0] * (ow * oh)
    assert down.run_python(R.pack(rgb).ravel().tolist(), w, h, scale, out) == n  # the Python body, explicitly (M1.5)
    assert np.array_equal(R.unpack(np.asarray(out), ow, oh), ref)


@settings(max_examples=60, deadline=None)
@given(w=st.integers(1, 20000), h=st.integers(1, 20000), max_dim=st.integers(1, 4096))
def test_box_scale_sweep(scale_b, w, h, max_dim):
    s = shim_scale(scale_b.artifact.wasm, w, h, max_dim)
    assert s == R.choose_scale(w, h, max_dim)
    assert max(w // s, h // s) <= max_dim and s >= 1


# ----------------------------------------------------------------------------- negative controls
def _build_variant(tmp_path: Path, source: str, name: str = "downscale_box") -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    src = tmp_path / "kernels.py"
    src.write_text(source, encoding="utf-8")
    arts = build_module(src, quiet=True)
    [a] = [a for a in arts if a.function == name]
    return a.wasm


def test_k4_seeded_off_by_one_kernel_is_refused_by_the_differential(tmp_path):
    """Mutant: `area` is one too small in the kernel -> K1 must go RED on the SPOT image."""
    source = (IMG_DIR / "kernels.py").read_text(encoding="utf-8")
    mutated = source.replace("area = scale * scale\n", "area = scale * scale - 1\n")
    assert mutated != source
    wasm = _build_variant(tmp_path, mutated)
    rgb = R.load_rgb(TEST_IMAGES[0])
    h, w = rgb.shape[:2]
    scale = R.choose_scale(w, h, MAX_DIM)
    _, got, _ = shim_downscale(wasm, rgb, scale)
    ref = R.box_reference(rgb, scale)
    assert not np.array_equal(got, ref)  # the differential SEES the mutation
    assert R.checksum_rgb(got) != R.checksum_rgb(ref)


def test_k4b_index_off_by_one_is_refused(tmp_path):
    source = (IMG_DIR / "kernels.py").read_text(encoding="utf-8")
    mutated = source.replace("v = px[row + ox * scale + dx]", "v = px[row + ox * scale + dx + 1]")
    assert mutated != source
    wasm = _build_variant(tmp_path, mutated)
    rgb = np.random.default_rng(1).integers(0, 256, (16, 24, 3), dtype=np.uint8)
    try:
        _, got, _ = shim_downscale(wasm, rgb, 4)
    except FfiError as e:
        # an out-of-bounds read trapped INSIDE the kernel: refused loudly, also RED. The error
        # must come from the WASM run, not from a build/loader failure (opus r1 nit).
        assert "RuntimeError" in str(e) or "unreachable" in str(e) or "out of bounds" in str(e) or "IndexError" in str(e), str(e)
        return
    assert not np.array_equal(got, R.box_reference(rgb, 4))


def test_k5_poisoned_js_twin_is_not_on_the_shim_path(down, tmp_path):
    """RESOLUTION marker: the shim calls the WASM export directly, so poisoning the glue's JS
    twin cannot change its output. Positive half of the control: the same poison IS
    observable through the glue's wrapper (forced onto the twin by an out-of-i64-range arg),
    proving the twin is real and reachable -- the control cannot pass vacuously."""
    glue_src = (down.artifact.dir / "downscale_box.glue.js").read_text(encoding="utf-8")
    # poison: the twin returns -1 instead of ow*oh
    poisoned = re.sub(r"(function downscale_box\(px, w, h, scale, out\) \{)", r"\1\n    return -1;", glue_src, count=1)
    assert poisoned != glue_src
    adir = tmp_path / "poisoned"
    shutil.copytree(down.artifact.dir, adir)
    (adir / "downscale_box.glue.js").write_text(poisoned, encoding="utf-8", newline="\n")
    # positive half: via the glue wrapper, `scale = 2**40` makes `area = scale * scale`
    # overflow i64 inside WASM -> the glue sets __ovf and re-runs the call on the JS twin.
    # Unpoisoned glue answers 0 (ow*oh == 0); the poisoned twin answers -1.
    from pythscribe.build.runner import run_artifact

    call = [[[0, 0, 0, 0], 2, 2, 2**40, []]]
    [clean] = run_artifact(down.artifact.entry, "downscale_box", call)
    assert clean["ok"] and clean["value"] == 0, clean
    [r] = run_artifact(adir / "downscale_box.js", "downscale_box", call)
    assert r["ok"] and r["value"] == -1, r  # the twin IS reachable through the glue
    # negative half: the shim path on the SAME poisoned directory is unaffected
    rgb = np.random.default_rng(3).integers(0, 256, (12, 16, 3), dtype=np.uint8)
    n, got, _ = shim_downscale(adir / "downscale_box.wasm", rgb, 2)
    assert n == 6 * 8 and np.array_equal(got, R.box_reference(rgb, 2))


@pytest.mark.parametrize("how", ["bad-magic", "truncated-code", "flipped-code-byte"])
def test_k6_corrupt_wasm_throws_never_falls_back(down, tmp_path, how):
    """Deterministic corruptions (review r1/S1: a flipped byte in an unused section would
    not create the claimed world): a bad magic number, a truncated module, and a flipped
    byte INSIDE the code section (located via the section header) must all make the shim
    throw -- there is no JS twin to fall back on."""
    data = bytearray(down.artifact.wasm.read_bytes())
    if how == "bad-magic":
        data[0:4] = b"\x00asn"
    elif how == "truncated-code":
        data = data[: len(data) * 2 // 3]
    else:
        # walk the sections to find the code section (id 10) and flip a byte in its body
        i = 8
        while i < len(data):
            sid = data[i]
            i += 1
            size, shift = 0, 0
            while True:  # LEB128
                b = data[i]
                i += 1
                size |= (b & 0x7F) << shift
                shift += 7
                if not b & 0x80:
                    break
            if sid == 10:
                data[i + size // 2] ^= 0xFF
                break
            i += size
        else:  # pragma: no cover
            pytest.fail("no code section found")
    bad = tmp_path / "downscale_box.wasm"
    bad.write_bytes(bytes(data))
    rgb = np.random.default_rng(5).integers(0, 256, (8, 8, 3), dtype=np.uint8)
    try:
        _, got, _ = shim_downscale(bad, rgb, 2)
    except FfiError:
        return  # refused loudly (compile/validation/trap) -- RED as required
    # a flipped code byte that still validates must at least change the output; a silently
    # correct result would mean the corruption did not reach the kernel
    assert not np.array_equal(got, R.box_reference(rgb, 2)), how


def test_k6b_shim_refuses_wrong_arity_and_types(down):
    rgb = np.zeros((4, 4, 3), dtype=np.uint8)
    with pytest.raises(FfiError):
        shim_downscale(down.artifact.wasm, rgb, 2, param_types=["list[int]", "int", "int", "int"])  # arity
    [r] = run_kernel(down.artifact.wasm, "downscale_box", ["list[str]", "int", "int", "int", "list[int]"],
                     [{"args": [[1], 1, 1, 1, [0]]}])
    assert not r["ok"] and "unsupported param type" in r["error"]
    [r] = run_kernel(down.artifact.wasm, "nope", ["int"], [{"args": [1]}])
    assert not r["ok"] and "exports no function" in r["error"]


# K7 pins the list LAYOUT the shim writes/reads as INVARIANTS over the emitted marshallers --
# not as a hand-copied function body (a full-body text copy re-broke on every codegen refactor,
# e.g. the #493a M2 per-kind dispatch hoist, without the layout changing). Every DataView access
# the glue's list marshallers make on linear memory is classified: the two header words
# `[len:i32 LE][cap:i32 LE]` at ptr / ptr+4, and elements at `ptr+8+i*esize` with esize 8 for
# i64 (BigInt64 LE) / f64 (Float64 LE) and 4 for i32 (Int32 LE). Any access that fits none of
# those, a missing writer/reader, or a big-endian access is a violation.
_LIST_MARSHALLERS = ("__list_to_wasm", "__list_from_wasm", "__list_write_back")
_ELEM_WIDTH = {"BigInt64": 8, "Float64": 8, "Int32": 4}


def _js_function_body(src: str, name: str) -> str:
    """The text of `function name(...) {...}` in `src` (brace-matched; the marshallers contain
    no braces inside string literals that would unbalance it -- a mismatch fails loudly)."""
    start = src.index(f"function {name}(")
    i = src.index("{", start)
    depth = 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[start : j + 1]
    raise AssertionError(f"unbalanced body for {name}")


def _dataview_calls(body: str, op: str) -> list[tuple[str, list[str]]]:
    """Every `view.<op><Type>(args)` call in `body` -> (Type, top-level args, whitespace-normalised).
    Only the linear-memory DataView (`view`) is inspected; the write-back shadow (`sh`) is a
    private copy, not the layout."""
    out = []
    for m in re.finditer(rf"\bview\.{op}(Int32|BigInt64|Float64)\(", body):
        depth, args, cur = 1, [], ""
        for ch in body[m.end():]:
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
                if depth == 0:
                    break
            if ch == "," and depth == 1:
                args.append(cur)
                cur = ""
            else:
                cur += ch
        args.append(cur)
        out.append((m.group(1), [" ".join(x.split()) for x in args]))
    return out


def _is_elem_offset(expr: str, width: int, has_base: bool, has_esize: bool) -> bool:
    origin = r"(?:base|ptr \+ 8)" if has_base else r"ptr \+ 8"
    stride = rf"(?:{width}|esize)" if has_esize else str(width)
    return re.fullmatch(rf"{origin} \+ i \* {stride}", expr) is not None


def _list_layout_violations(glue: str) -> list[str]:
    """[] iff the emitted list marshallers keep the shim's layout (see the block comment)."""
    bad: list[str] = []
    for name in _LIST_MARSHALLERS:
        body = _js_function_body(glue, name)
        norm = " ".join(body.split())
        has_base = re.search(r"\bbase\b", body) is not None
        if has_base and "const base = ptr + 8;" not in norm:
            bad.append(f"{name}: element base is not ptr + 8")
        has_esize = re.search(r"\besize\b", body) is not None
        if has_esize and "const esize = kind === 'i32' ? 4 : 8;" not in norm:
            bad.append(f"{name}: esize is not (i32 -> 4, i64/f64 -> 8)")
        # The checker trusts the NAMES ptr/base/esize/n; a hidden rebase (`ptr = ptr + 8;`) would keep every
        # access textually "right" while the bytes move (fable delta review, T14). Any assignment to them
        # outside their single `const` declaration is a violation.
        for m in re.finditer(r"(?<![.\w])(ptr|base|esize|n)\s*(?:=(?!=)|\+=|-=|\+\+|--)", body):
            if not re.search(r"\bconst\s+$", body[max(0, m.start() - 16):m.start()]):
                bad.append(f"{name}: {m.group(1)} is reassigned ({body[m.start():m.end() + 12].strip()!r})")
        op = "set" if name == "__list_to_wasm" else "get"
        calls = _dataview_calls(body, op)
        seen = set()
        for ty, args in calls:
            le = args[-1] == "true"
            if not le:
                bad.append(f"{name}: {op}{ty}({', '.join(args)}) is not little-endian")
            off = args[0]
            if ty == "Int32" and off == "ptr":
                seen.add("len")
                if op == "set" and args[1] != "n":
                    bad.append(f"{name}: len header writes {args[1]!r}, not n")
                continue
            if ty == "Int32" and off == "ptr + 4" and op == "set":
                seen.add("cap")
                if args[1] != "n":
                    bad.append(f"{name}: cap header writes {args[1]!r}, not n")
                continue
            if _is_elem_offset(off, _ELEM_WIDTH[ty], has_base, has_esize):
                seen.add(ty)
            else:
                bad.append(f"{name}: {op}{ty} at {off!r} is neither a header word nor ptr+8+i*{_ELEM_WIDTH[ty]}")
        want = {"len", "cap", "BigInt64", "Float64", "Int32"} if op == "set" else {"len", "BigInt64", "Float64", "Int32"}
        if missing := want - seen:
            bad.append(f"{name}: missing {sorted(missing)} access(es)")
    # the list's block comes from the 8-aligned allocator (`__pyAlloc8(__wasm, size)`, main)
    if "__pyAlloc8(__wasm, 8 + n * esize)" not in glue:
        bad.append("__list_to_wasm: allocation is not 8 + n * esize")
    return bad


def test_k7_layout_binding_glue_matches_shim(down):
    """The declared binding: the compiler's list marshallers, as emitted into THIS artifact's
    glue, must keep the [len:i32 LE][cap:i32 LE][i64 LE | f64 LE | i32 LE elements at
    ptr+8+i*esize] layout the shim writes and reads -- pinned as layout INVARIANTS over every
    DataView access of __list_to_wasm/__list_from_wasm/__list_write_back (incl. the
    BigInt64/Float64 little-endian element writer/reader -- review r1/B7), not as a copied body
    (which broke on the #493a M2 dispatch hoist with the layout unchanged). A compiler-side
    layout change goes RED here (paired control: test_k7_control_layout_mutation_goes_red),
    not in a corrupted buffer."""
    glue = (down.artifact.dir / "downscale_box.glue.js").read_text(encoding="utf-8")
    violations = _list_layout_violations(glue)
    assert violations == [], f"the glue's list marshallers no longer keep the pinned layout: {violations}"
    assert '__list_to_wasm(px, "i64")' in glue and '__list_to_wasm(out, "i64")' in glue
    shim = SHIM.read_text(encoding="utf-8")
    assert "HEADER_BYTES = 8" in shim and '"list[int]": 8' in shim and '"list[float]": 8' in shim and '"list[bool]": 4' in shim
    # LAYOUT_VERSION is the LIST layout's compat IDENTITY -- it names the pin at which the list
    # layout LAST CHANGED (a compat key), NOT the current compiler version: arrays changed in 0.2.5
    # (-> "...-array-v2") but the list layout is unchanged since 0.2.4, so it stays "pyths-0.2.4-list-v1".
    # Auto-bumping it with the compiler pin would falsely declare an incompatible layout (a 0.2.5 runtime
    # would reject a byte-identical 0.2.4 artifact). The ONE authority is the compiler's abi.rs
    # LIST_LAYOUT_VERSION; the shim MUST mirror it exactly (the runtime refuses a mismatch at load), so
    # bind to that here -- a real layout change goes RED, a mere pin bump does not (opus r1/S2).
    _abi_rs = (REPO / "crates" / "pyths_codegen_wasm" / "src" / "abi.rs").read_text(encoding="utf-8")
    _list_layout = re.search(r'LIST_LAYOUT_VERSION: &str = "([^"]+)"', _abi_rs).group(1)
    assert f'LAYOUT_VERSION = "{_list_layout}"' in shim, \
        f"shim LAYOUT_VERSION must mirror the compiler's abi.rs LIST_LAYOUT_VERSION ({_list_layout!r})"
    # (n645b 58a47271c: the shim writes through captured intrinsics; the layout is unchanged)
    assert "__pyDVSetI32(dv, p, b.n, true)" in shim and "__pyDVSetI32(dv, p + 4, b.n, true)" in shim  # len, cap
    assert "readI64List(ex.memory.buffer, p + HEADER_BYTES, n)" in shim  # i64 elements after the 8-byte header
    assert "new BigInt64Array(buffer, byteOffset, n)" in shim  # ... platform (LE) order
    # #484 (SYMMETRIC marshalling): the glue now DOES copy mutable list params
    # back on return -- via `__list_write_back` (NOT `__list_from_wasm`, which is
    # the list-RETURN path #364 still refuses). The shim is kept belt-and-
    # suspenders for its DISTINCT guarantee the glue deliberately does NOT give:
    # it refuses on overflow/trap instead of masking with the JS twin (the
    # dual-track-masking guard, K5). So write-back is present, list-return is not.
    wrapper = glue.split("export function downscale_box")[1]
    assert "__list_from_wasm(" not in wrapper, "list-RETURN path must stay refused (#364)"
    assert 'const __wb_arg_4 = __list_to_wasm(out, "i64")' in wrapper
    assert '__list_write_back(out, __a.a4, "i64")' in wrapper, "out-param must be written back (#484)"
    assert "function __list_write_back(arr, ptr, kind)" in glue


# K7 paired negative control (H4): each mutation is a real layout change applied to a copy of
# the SHIPPED glue text; the invariant checker must go RED on every one (and the mutation must
# actually apply, so the control is not vacuous).
_K7_LAYOUT_MUTATIONS = {
    "cap-header-at-ptr+8": ("view.setInt32(ptr + 4, n, true);", "view.setInt32(ptr + 8, n, true);"),
    "len-header-writes-0": ("view.setInt32(ptr, n, true);", "view.setInt32(ptr, 0, true);"),
    "esize-4-for-i64": ("const esize = kind === 'i32' ? 4 : 8;", "const esize = kind === 'f64' ? 8 : 4;"),
    "i64-stride-4": ("view.setBigInt64(base + i * 8,", "view.setBigInt64(base + i * 4,"),
    "i64-writer-big-endian": ("BigInt(e), true);", "BigInt(e), false);"),
    "f64-reader-off-by-4": ("view.getFloat64(base + i * 8, true)", "view.getFloat64(base + 4 + i * 8, true)"),
    "element-base-ptr+4": ("const base = ptr + 8;", "const base = ptr + 4;"),
    "write-back-ptr-rebased": ("function __list_write_back(arr, ptr, kind) {\n",
                               "function __list_write_back(arr, ptr, kind) {\n  ptr = ptr + 8;\n"),
    "from-wasm-ptr-rebased": ("function __list_from_wasm(ptr, kind) {\n",
                              "function __list_from_wasm(ptr, kind) {\n  ptr += 8;\n"),
}


@pytest.mark.parametrize("mutation", sorted(_K7_LAYOUT_MUTATIONS))
def test_k7_control_layout_mutation_goes_red(down, mutation):
    glue = (down.artifact.dir / "downscale_box.glue.js").read_text(encoding="utf-8")
    old, new = _K7_LAYOUT_MUTATIONS[mutation]
    assert old in glue, f"control {mutation!r} no longer applies to the emitted glue (update the control)"
    assert _list_layout_violations(glue) == []
    violations = _list_layout_violations(glue.replace(old, new))
    assert violations, f"K7 stayed GREEN under the layout mutation {mutation!r}"


# K7b runs the glue's marshaller AS SHIPPED: the whole emitted glue module is imported (a copy of
# the artifact dir, with ONE appended export line so the module-private marshaller is reachable),
# so every helper __list_to_wasm references (__i64Oob, __gIsInt, __gIsFloat, PythsBoundaryFault,
# ...) is the emitted one -- never a hand-sliced partial body. The shim marshals the SAME values
# through its real call() path into its own instance; the shim's __alloc is observed (not
# assumed) to locate its buffers. Bytes [header + n*esize] must be identical per list.
_K7B_SCRIPT = """\
import {{ instantiate, call, HEADER_BYTES, ELEM_BYTES }} from {shim};
import * as G from {glue};
const K = await instantiate({wasm});
const ptrs = [];
const ex = Object.assign(Object.create(null), K.exports);
ex.__alloc = (n) => {{ const p = K.exports.__alloc(n); ptrs.push(p); return p; }};
const box = G.__f64Box ?? ((v) => {{ throw new Error("glue has no __f64Box"); }});
const types = {types};
const args = {args};
const kinds = {{ "list[int]": "i64", "list[float]": "f64", "list[bool]": "i32" }};
const bytes = (mem, p, t, n) => Array.from(new Uint8Array(mem.buffer, p, HEADER_BYTES + n * ELEM_BYTES[t]));
const sp = G.__glue_wasm.__heap_ptr.value;
const glue = [];
for (let i = 0; i < types.length; i++) if (types[i] in kinds) {{
  const p = G.__list_to_wasm(args[i], kinds[types[i]], G.__gIsFloat);  // B1: the public (host) entry's classifier
  glue.push(bytes(G.__glue_wasm.memory, p, types[i], args[i].length));
}}
G.__glue_wasm.__heap_ptr.value = sp;
call({{ ...K, exports: ex }}, {fn}, types, args, {{}});
const shim = [];
let j = 0;
for (let i = 0; i < types.length; i++) if (types[i] in kinds) {{ shim.push(bytes(K.exports.memory, ptrs[j++], types[i], args[i].length)); }}
console.log(JSON.stringify({{ glue, shim }}));
"""

_EXPORT_LINE = "\nexport { __list_to_wasm, __wasm as __glue_wasm };\n"

# M2's change is the boxed (integer-valued) float on the list[float] path: box(2) and box(-0)
# are the glue's own boxes, which the list[float] marshaller must write as the plain f64.
_K7B_PROBE_SRC = (
    "from pythscribe import wasm\n\n@wasm\n"
    "def probe(a: list[int], b: list[float], c: list[bool]) -> int:\n"
    "    return len(a) + len(b) + len(c)\n"
)
_K7B_I64 = "[0, 1, -1, 2147483647, -2147483648, 4294967296, -4294967297, 9007199254740991, -9007199254740991, 16711935, 9223372036854775807n, -9223372036854775808n]"
_K7B_F64 = "[0.5, -1.25, box(1e300), -5e-324, Infinity, -Infinity, NaN, box(2), box(-0), box(9007199254740992)]"
_K7B_BOOL = "[true, false, true]"  # odd length: the bool block ends at 4 mod 8


def _k7b_agree(art_dir: Path, fn: str, types: list[str], args_js: str, tmp_path: Path, *, mutate=None) -> tuple[list, list]:
    """Run the shipped glue module and the shim on the same lists; return (glue_bytes, shim_bytes)."""
    import json
    import subprocess

    copy = tmp_path / f"art_{fn}"
    shutil.copytree(art_dir, copy)
    gpath = copy / f"{fn}.glue.js"
    src = gpath.read_text(encoding="utf-8")
    if mutate is not None:
        src = mutate(src)
    exports = _EXPORT_LINE if "const __f64Box" not in src else _EXPORT_LINE.replace(" };", ", __f64Box };")
    if "const __gIsFloat = " in src:
        exports = exports.replace(" };", ", __gIsFloat };")
    gpath.write_text(src + exports, encoding="utf-8")
    script = tmp_path / f"agree_{fn}.mjs"
    script.write_text(
        _K7B_SCRIPT.format(
            shim=json.dumps(SHIM.resolve().as_uri()),
            glue=json.dumps(gpath.resolve().as_uri()),
            wasm=json.dumps((copy / f"{fn}.wasm").resolve().as_posix()),
            types=json.dumps(types),
            args=args_js,
            fn=json.dumps(fn),
        ),
        encoding="utf-8",
    )
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout.strip().splitlines()[-1])
    return res["glue"], res["shim"]


def _first_diff(g: list, s: list) -> str | None:
    for k, (x, y) in enumerate(zip(g, s)):
        if x != y:
            return f"list {k}: lengths {len(x)} vs {len(y)}" if len(x) != len(y) else \
                f"list {k} byte {next(i for i in range(len(x)) if x[i] != y[i])}"
    return None if len(g) == len(s) else f"list count {len(g)} vs {len(s)}"


@pytest.fixture(scope="module")
def k7b_probe(tmp_path_factory):
    return _build_variant(tmp_path_factory.mktemp("k7b_probe"), _K7B_PROBE_SRC, "probe").parent


def test_k7b_shim_and_glue_agree_on_the_bytes(down, k7b_probe, tmp_path):
    """Behavioural half of the binding (not just text): the SAME list written by the glue's
    marshaller (the whole emitted module, run as shipped) and by the shim must produce
    byte-identical linear memory -- on the shipped downscale_box artifact (i64) and on a probe
    kernel taking every list kind (i64 incl. the extremes, f64 incl. boxed integer-valued floats
    and -0.0/NaN/inf/subnormal, odd-length bool)."""
    g, s = _k7b_agree(down.artifact.dir, "downscale_box", ["list[int]", "int", "int", "int", "list[int]"],
                      f"[{_K7B_I64}, 1, 1, 1, new Int32Array(3)]", tmp_path)
    assert len(g) == 2 and len(g[0]) == 8 + 8 * 12
    assert _first_diff(g, s) is None, _first_diff(g, s)
    g, s = _k7b_agree(k7b_probe, "probe", ["list[int]", "list[float]", "list[bool]"],
                      f"[{_K7B_I64}, {_K7B_F64}, {_K7B_BOOL}]", tmp_path)
    assert [len(x) for x in g] == [8 + 8 * 12, 8 + 8 * 10, 8 + 4 * 3]
    assert _first_diff(g, s) is None, _first_diff(g, s)


def test_k7b_control_one_element_byte_differs_goes_red(k7b_probe, tmp_path):
    """Paired negative control (H4): the shipped glue with ONE element byte flipped after each
    list write (every kind) must make the agreement check RED -- the comparison reads the bytes
    the shipped marshaller wrote, not a copy of them."""
    flip = "  new Uint8Array(__wasm.memory.buffer)[ptr + 8] ^= 1;\n  return ptr;\n}\n\nfunction __list_from_wasm("

    def mutate(src: str) -> str:
        old = "  return ptr;\n}\n\nfunction __list_from_wasm("
        assert src.count(old) == 1, "control no longer applies to the emitted glue (update the control)"
        return src.replace(old, flip)

    g, s = _k7b_agree(k7b_probe, "probe", ["list[int]", "list[float]", "list[bool]"],
                      f"[{_K7B_I64}, {_K7B_F64}, {_K7B_BOOL}]", tmp_path, mutate=mutate)
    for k in range(3):
        assert g[k][:8] == s[k][:8] and g[k][8] != s[k][8] and g[k][9:] == s[k][9:], k
    assert _first_diff(g, s) is not None


def test_k9_i64_list_read_back_is_exact(tmp_path):
    """Review r1/B1: an `out` element beyond int32 must come back EXACTLY (not its low word).
    A probe kernel writes 2**32, -1, 2**40, -(2**40)-1 and 2**53-1 into `out`."""
    values = [4294967296, -1, 1099511627776, -1099511627777, 9007199254740991, 7,
              # the int32 fast-path transitions (codex r2): both sides of every boundary
              2**31 - 1, 2**31, -(2**31), -(2**31) - 1, 2**32 - 1, -(2**53) + 1, 2**63 - 1, -(2**63)]
    body = "\n".join(f"    out[{i}] = {v}" for i, v in enumerate(values))
    src = f"from pythscribe import wasm\n\n@wasm\ndef probe(out: list[int]) -> int:\n{body}\n    return {len(values)}\n"
    wasm = _build_variant(tmp_path, src, "probe")
    zeros = [0] * len(values)
    [r] = run_kernel(wasm, "probe", ["list[int]"], [{"args": [zeros], "read_back": [0]}])
    assert r["ok"], r
    assert r["value"] == len(values)
    assert r["outs"]["0"] == values  # exact, incl. the two i64 extremes (decoded from {bigint})
    # the int32 fast path (a typed array, written to out_file) is taken iff EVERYTHING fits int32
    small = "from pythscribe import wasm\n\n@wasm\ndef probe(out: list[int]) -> int:\n    out[0] = 2147483647\n    out[1] = -2147483648\n    return 2\n"
    wasm2 = _build_variant(tmp_path / "small", small, "probe")
    of = tmp_path / "o.i32"
    [r2] = run_kernel(wasm2, "probe", ["list[int]"], [{"args": [[0, 0]], "read_back": [0], "out_files": {"0": str(of)}}])
    assert r2["outs"]["0"] == {"i32_file": str(of)} and np.fromfile(of, dtype="<i4").tolist() == [2147483647, -2147483648]
    # beyond int32 with an int32 file requested: an EXPLICIT error, never a truncated file nor a
    # silently different return shape (codex r3)
    with pytest.raises(FfiError, match="out_files\\[0\\] not written"):
        run_kernel(wasm, "probe", ["list[int]"], [{"args": [zeros], "read_back": [0], "out_files": {"0": str(of)}}])


def test_k9b_out_files_label_names_the_element_type_written(tmp_path):
    """opus r3/NB-3: a list[float] read-back written to a file is labelled f64_file (and holds
    f64 bytes); reading it as the promised type reproduces the values exactly."""
    src = "from pythscribe import wasm\n\n@wasm\ndef fprobe(out: list[float]) -> float:\n    out[0] = 1.5\n    out[1] = 2.5\n    return 0.0\n"
    wasm = _build_variant(tmp_path, src, "fprobe")
    of = tmp_path / "o.bin"
    [r] = run_kernel(wasm, "fprobe", ["list[float]"], [{"args": [[0.0, 0.0]], "read_back": [0], "out_files": {"0": str(of)}}], return_type="float")
    assert r["ok"], r
    assert r["outs"]["0"] == {"f64_file": str(of)}
    assert np.fromfile(of, dtype="<f8").tolist() == [1.5, 2.5]
    assert of.stat().st_size == 16


def test_k12_odd_length_bool_lists_keep_the_next_list_aligned(tmp_path):
    """opus r3/NB-2: the compiler's bump allocator does not align; an odd-length list[bool]
    (4 B elements) used to leave the following i64 list at 4 mod 8 (a RangeError at b2ca56ab,
    a false refusal at 1071d36f). The shim now rounds every list allocation up to 8 bytes.
    Reverting the rounding makes this RED (the alignment assert fires)."""
    src = (
        "from pythscribe import wasm\n\n@wasm\ndef boolpair(a: list[bool], b: list[bool], out: list[int]) -> int:\n"
        "    n = 0\n    for x in a:\n        if x:\n            n = n + 1\n    for y in b:\n        if y:\n            n = n + 1\n    out[0] = n\n    return n\n"
    )
    wasm = _build_variant(tmp_path, src, "boolpair")
    for la in (1, 3, 4, 5, 7):
        a = [True] * la
        b = [True, False, True]
        [r] = run_kernel(wasm, "boolpair", ["list[bool]", "list[bool]", "list[int]"], [{"args": [a, b, [0]], "read_back": [2]}])
        assert r["ok"], (la, r)
        assert r["value"] == la + 2 and r["outs"]["2"] == [la + 2]


def test_k10_int_ingress_refuses_lossy_values(down):
    """Review r1/B2: ints that JSON or i64 cannot carry exactly are REFUSED, never rounded/wrapped."""
    rgb = np.zeros((2, 2, 3), dtype=np.uint8)
    with pytest.raises(FfiError, match="exceeds JS Number precision"):
        run_kernel(down.artifact.wasm, "downscale_box", ["list[int]", "int", "int", "int", "list[int]"],
                   [{"args": [[0, 0, 0, 0], 2**60 + 1, 2, 1, [0, 0, 0, 0]]}])
    with pytest.raises(FfiError, match="outside the i64 range"):
        run_kernel(down.artifact.wasm, "downscale_box", ["list[int]", "int", "int", "int", "list[int]"],
                   [{"args": [[0, 0, 0, 0], {"bigint": str(2**64 + 1)}, 2, 1, [0, 0, 0, 0]]}])
    # a list ELEMENT beyond 2**53 (inline) is refused too, before the JSON hop
    with pytest.raises(FfiError, match="exceeds JS Number precision"):
        run_kernel(down.artifact.wasm, "downscale_box", ["list[int]", "int", "int", "int", "list[int]"],
                   [{"args": [[2**60 + 1, 0, 0, 0], 2, 2, 1, [0, 0, 0, 0]]}])
    # the escape hatch itself must not leak: a NUMERIC bigint would be rounded by JSON (codex r2)
    with pytest.raises(FfiError, match="decimal STRING"):
        run_kernel(down.artifact.wasm, "downscale_box", ["list[int]", "int", "int", "int", "list[int]"],
                   [{"args": [[0, 0, 0, 0], {"bigint": 2**60 + 1}, 2, 1, [0, 0, 0, 0]]}])
    # the JS side refuses INDEPENDENTLY of the Python guard: feed the Node runner directly
    import json
    import subprocess

    from pythscribe.ffi import _RUNNER

    def raw(args):
        req = {"fn": "downscale_box", "param_types": ["list[int]", "int", "int", "int", "list[int]"], "return_type": "int", "calls": [{"args": args}]}
        p = subprocess.run(["node", str(_RUNNER), str(down.artifact.wasm)], input=json.dumps(req), capture_output=True, text=True, check=False)
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout)[0]

    r = raw([[0, 0, 0, 0], {"bigint": str(2**63)}, 2, 1, [0, 0, 0, 0]])
    assert not r["ok"] and "i64 range" in r["error"], r
    r = raw([[0, 0, 0, 0], 2**60, 2, 1, [0, 0, 0, 0]])  # a Number past 2**53 (already rounded by JSON) is not exact
    assert not r["ok"] and "not a safe integer" in r["error"], r
    r = raw([[2**60, 0, 0, 0], 2, 2, 1, [0, 0, 0, 0]])  # ...also as a list element
    assert not r["ok"] and "not a safe integer" in r["error"], r
    # the runner itself refuses a NUMERIC bigint descriptor (scalar and list-element forms) -- codex r3
    r = raw([[0, 0, 0, 0], {"bigint": 2**60 + 1}, 2, 1, [0, 0, 0, 0]])
    assert not r["ok"] and "decimal string" in r["error"], r
    r = raw([[{"bigint": 2**60 + 1}, 0, 0, 0], 2, 2, 1, [0, 0, 0, 0]])
    assert not r["ok"] and "decimal string" in r["error"], r
    # an exact BigInt within i64 is accepted (w = 2 as {"bigint": "2"})
    [r] = run_kernel(down.artifact.wasm, "downscale_box", ["list[int]", "int", "int", "int", "list[int]"],
                     [{"args": [[0, 0, 0, 0], {"bigint": "2"}, 2, 1, [0, 0, 0, 0]], "read_back": [4]}])
    assert r["ok"] and r["value"] == 4 and r["outs"]["4"] == [0, 0, 0, 0]


def test_k11_stale_overflow_flag_is_cleared_at_call_entry(down):
    """Review r1/S3: a stale __ovf (from an earlier overflow that then trapped) must not make
    the next valid call raise OverflowError."""
    rgb = np.random.default_rng(9).integers(0, 256, (4, 4, 3), dtype=np.uint8)
    h, w = rgb.shape[:2]
    [r] = run_kernel(down.artifact.wasm, "downscale_box", ["list[int]", "int", "int", "int", "list[int]"],
                     [{"args": [R.pack(rgb).ravel().tolist(), w, h, 2, [0, 0, 0, 0]], "read_back": [4], "poison_ovf": True}])
    assert r["ok"], r
    assert np.array_equal(R.unpack(np.asarray(r["outs"]["4"]), 2, 2), R.box_reference(rgb, 2))


def test_k8_component_shim_copy_is_byte_identical():
    copy = REPO / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs"
    assert copy.read_bytes() == SHIM.read_bytes(), "frontend/list_buffer.mjs drifted from pythscribe/ffi/list_buffer.mjs"


def test_signature_grammar_is_enforced(kernels, import_source):
    assert signature_of(kernels.downscale_box) == (["list[int]", "int", "int", "int", "list[int]"], "int")
    assert signature_of(kernels.box_scale) == (["int", "int", "int"], "int")
    mod = import_source("from pythscribe import wasm\n\n@wasm\ndef f(xs: list[str]) -> int:\n    return 1\n")
    with pytest.raises(FfiError, match="outside the list-buffer FFI grammar"):
        signature_of(mod.f)
