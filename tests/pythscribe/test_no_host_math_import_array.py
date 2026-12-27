"""#493b NC-B47 (validation V6, r9 S4): no module of the ARRAY corpus imports from `math`.

This is half (i) of the `no-host-math-import` gate over the array corpus. The gate itself is not in
`scripts/pretag_gate.py` yet, and adding it is an H5 edit, so this test holds the check and its negative control
until the dispatch is wired (`evidence/control-map.md`, NC-B47). Half (ii) (no `_jsmath.py`, `HOST_MATH`,
`math_import_js`) stays RED until B-Mb1b deletes those files.

The clean check compiles every admitted kernel of `array_net.corpus` with the shipped compiler and reads each
module's import section. The controls plant one `math.exp` import on ONE corpus kernel: the registered corpus list
is RED and names it, and the same plant with the array corpus removed is GREEN, which shows the corpus entry is
what catches it.
"""
from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

import pytest

from conftest import REPO, gate
from pythscribe.build import BuildError, find_pyths

pytest.importorskip("numpy")
sys.path.insert(0, str(REPO / "tests" / "differential" / "wasm_net"))
array_net = pytest.importorskip("array_net")


def _leb(b: bytes, i: int) -> tuple[int, int]:
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 0x7F) << s
        s += 7
        if not c & 0x80:
            return r, i


def wasm_imports(wasm: bytes) -> list[tuple[str, str]]:
    assert wasm[:4] == b"\0asm"
    i, out = 8, []
    while i < len(wasm):
        sid = wasm[i]
        size, j = _leb(wasm, i + 1)
        if sid == 2:
            count, p = _leb(wasm, j)
            for _ in range(count):
                n, p = _leb(wasm, p)
                mod = wasm[p:p + n].decode()
                p += n
                n, p = _leb(wasm, p)
                name = wasm[p:p + n].decode()
                p += n
                assert wasm[p] == 0, "a function import"
                _, p = _leb(wasm, p + 1)
                out.append((mod, name))
        i = j + size
    return out


def _sec(sid: int, body: bytes) -> bytes:
    assert len(body) < 128
    return bytes([sid, len(body)]) + body


def module_importing(mod: str, name: str) -> bytes:
    """A minimal valid module whose one import is `mod.name` (the plant)."""
    a, b = mod.encode(), name.encode()
    types = _sec(1, bytes([1, 0x60, 1, 0x7C, 1, 0x7C]))
    imports = _sec(2, bytes([1, len(a)]) + a + bytes([len(b)]) + b + bytes([0, 0]))
    return b"\0asm\x01\0\0\0" + types + imports


def host_math_red(modules: Iterable[tuple[str, bytes]]) -> list[str]:
    """Half (i): one RED line per module that imports from `math`."""
    return [f"{tag}: imports math.{n}" for tag, wasm in modules for m, n in wasm_imports(wasm) if m == "math"]


def corpus_lists() -> dict[str, Callable]:
    """The corpus list of half (i). The registered entry is the array corpus."""
    return {"array": array_net.corpus}


@pytest.fixture(scope="module")
def compiled(tmp_path_factory) -> list[tuple[str, bytes]]:
    try:
        pyths = find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    d = tmp_path_factory.mktemp("hostmath")
    out = []
    for mod in array_net.corpus(None):
        src = d / f"{mod.name}.ps"
        src.write_text(mod.source, encoding="utf-8")
        wasm = d / f"{mod.name}.wasm"
        r = subprocess.run([str(pyths), "compile", str(src), "--target", "wasm", "-o", str(wasm)],
                           capture_output=True, text=True)
        if wasm.is_file():  # a module whose every kernel is refused emits none
            out.append((mod.name, wasm.read_bytes()))
        else:
            assert "not compiled to WASM" in r.stderr or r.returncode == 0, f"{mod.name}: {r.stderr}"
    assert len(out) >= 10, f"the array corpus shrank: {len(out)} modules"
    return out


def test_the_reader_sees_a_planted_import():
    assert wasm_imports(module_importing("math", "exp")) == [("math", "exp")]


def test_no_array_corpus_module_imports_from_math(compiled):
    assert host_math_red(compiled) == []


def test_nc_b47_a_planted_math_import_is_red_and_the_corpus_entry_is_what_catches_it(compiled):
    tag = compiled[0][0]
    plant = {tag: module_importing("math", "exp")}
    planted = [(t, plant.get(t, w)) for t, w in compiled]
    assert host_math_red(planted) == [f"{tag}: imports math.exp"]

    registered = {m.name for m in corpus_lists()["array"](None)}
    assert tag in registered, "the planted kernel is in the registered array corpus"
    without_array = [(t, w) for t, w in planted if t not in registered]
    assert host_math_red(without_array) == [], "with the array corpus removed the plant is GREEN"


def test_other_import_modules_are_not_math():
    """The check keys on the module name: the `pythscribe:crm` placeholders are not a host `math` import."""
    assert host_math_red([("k", module_importing("pythscribe:crm", "cr_exp"))]) == []
