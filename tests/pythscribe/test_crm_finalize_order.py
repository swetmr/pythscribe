"""#534 C3 gate `crm-finalize-order` on the PIP driver (validation; requirements §4.2 "one finalize order,
both drivers"), the JIT-cache / freshness blob-digest key, and the shipped pip `@wasm` path's host
neutrality (W-C6 on pip) and values.

The order is: `pyths compile --emit-placeholders` -> the pip optimizer -> `pyths splice` -> `pyths splice
--check` -> the ABI check -> hashing. The control is the map-guided mutating `wasm-opt` wrapper: with the
correct order it sees only placeholders (side file 0); with `build_kernel` mutated back to the r2 order
(`PYTHSCRIBE_TEST_FAULT=crm_splice_before_opt`) it reaches `cr_exp` (side file 1) and the publish gate is
RED naming `cr_exp`'s body."""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO, gate

PYTHS = Path(os.environ.get("PYTHSCRIBE_PYTHS") or REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
WRAPPER = REPO / "tests" / "pythscribe" / "fixtures" / "crm" / "mutating_wasm_opt.py"
KERNEL = '''import math
from pythscribe import wasm


@wasm
def kx(x: float, y: float) -> float:
    return math.exp(x) + math.sin(y) + x ** y
'''


def real_wasm_opt() -> str | None:
    p = os.environ.get("PYTHS_WASM_OPT")
    if p and Path(p).is_file():
        return p
    home = Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or "")
    c = home / "tools" / "binaryen-version_123" / "bin" / ("wasm-opt.exe" if os.name == "nt" else "wasm-opt")
    return str(c) if c.is_file() else shutil.which("wasm-opt")


def make_wrapper(tmp: Path, side: Path) -> Path:
    real = real_wasm_opt()
    gate(real is not None, "binaryen wasm-opt is required for the crm-finalize-order control")
    if os.name == "nt":
        w = tmp / "wasm-opt.cmd"
        w.write_text(f'@"{sys.executable}" "{WRAPPER}" "{real}" "{side}" %*\r\n', encoding="utf-8")
    else:
        w = tmp / "wasm-opt"
        w.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{WRAPPER}" "{real}" "{side}" "$@"\n', encoding="utf-8")
        w.chmod(0o755)
    return w


def build(tmp: Path, env_extra: dict) -> subprocess.CompletedProcess:
    src = tmp / "kern.py"
    src.write_text(KERNEL, encoding="utf-8")
    code = ("import sys; sys.path.insert(0, %r)\n"
            "from pythscribe.build import build_module\n"
            "i = build_module(%r, force=True)[0]\n"
            "print(i.wasm)\n") % (str(REPO), str(src))
    env = os.environ | {"PYTHSCRIBE_PYTHS": str(PYTHS), **env_extra}
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=str(tmp))


@pytest.fixture(scope="module", autouse=True)
def _compiler():
    gate(PYTHS.is_file(), f"the release pyths binary is required at {PYTHS}")


def test_clean_order_publishes_a_verified_host_neutral_module(tmp_path):
    side = tmp_path / "side.txt"
    w = make_wrapper(tmp_path, side)
    r = build(tmp_path, {"PYTHS_WASM_OPT": str(w)})
    assert r.returncode == 0, r.stderr
    wasm = Path(r.stdout.strip().splitlines()[-1])
    assert side.read_text() == "0", "with the r4 order the optimizer must see only placeholders"
    man = json.loads((wasm.parent / "manifest.json").read_text())
    assert man["optimizer"]["applied"] is True, man["optimizer"]
    assert len(man["compiler"]["crm_blob"]) == 64
    chk = subprocess.run([str(PYTHS), "splice", "--check", str(wasm)], capture_output=True, text=True)
    assert chk.returncode == 0, chk.stderr
    import wasmtime

    eng = wasmtime.Engine()
    mod = wasmtime.Module(eng, wasm.read_bytes())
    assert [(i.module, i.name) for i in mod.imports] == [], "W-C6 (pip): zero imports"
    store = wasmtime.Store(eng)
    inst = wasmtime.Instance(store, mod, [])
    for a, b in ((0.5, 0.25), (1.7, 3.3), (2.0, 0.5)):
        assert inst.exports(store)["kx"](store, a, b) == math.exp(a) + math.sin(b) + a ** b


def test_r2_order_mutant_reaches_cr_exp_and_the_publish_gate_is_red(tmp_path):
    side = tmp_path / "side.txt"
    w = make_wrapper(tmp_path, side)
    r = build(tmp_path, {"PYTHS_WASM_OPT": str(w), "PYTHSCRIBE_TEST_FAULT": "crm_splice_before_opt"})
    reached = side.read_text() if side.is_file() else "0"
    assert reached == "1", f"the mutation reached no target (side file {reached!r}): the arm would be vacuous; {r.stderr}"
    assert r.returncode != 0, "the r2 order must not publish"
    assert "(b) `cr_exp` body differs from the blob" in r.stderr, r.stderr


def test_build_kernel_without_the_splice_raises_build_error(tmp_path):
    r = build(tmp_path, {"PYTHSCRIBE_TEST_FAULT": "crm_no_splice", "PYTHS_WASM_OPT": str(tmp_path / ".no-wasm-opt")})
    assert r.returncode != 0
    # r1 S3: the splice / gate failure is its own BuildError subclass (the named pip fallback keys on it)
    assert "CrmPublishGateError" in r.stderr and "(a) a surviving placeholder import `pythscribe:crm" in r.stderr, r.stderr


def test_a_post_splice_notices_edit_is_red_at_check(tmp_path):
    r = build(tmp_path, {"PYTHS_WASM_OPT": str(tmp_path / ".no-wasm-opt")})
    assert r.returncode == 0, r.stderr
    wasm = Path(r.stdout.strip().splitlines()[-1])
    b = bytearray(wasm.read_bytes())
    k = bytes(b).index(b"Permission is hereby granted")
    b[k] = ord("p")
    bad = tmp_path / "bad.wasm"
    bad.write_bytes(bytes(b))
    chk = subprocess.run([str(PYTHS), "splice", "--check", str(bad)], capture_output=True, text=True)
    assert chk.returncode != 0 and "(c)" in chk.stderr, chk.stderr


def test_jit_cache_and_freshness_key_on_the_blob_digest(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(PYTHS))
    sys.path.insert(0, str(REPO))
    import pythscribe.build as pb
    from pythscribe.decorators import jit_cache_key_dir

    d1 = pb.crm_blob_digest()
    assert len(d1) == 64
    k1 = jit_cache_key_dir("abc", "wasm-opt/123")
    assert f"crm-{d1[:16]}" in k1.parts
    man = {"compiler": {"version": pb.COMPILER_VERSION, "crm_blob": d1}, "optimizer": {"id": "none"}}
    opt = pb.Optimizer("none")
    assert pb.artifact_is_fresh(man, opt)
    # a different blob (a dev rebuild / pin bump inside one COMPILER_VERSION): another key, not fresh
    monkeypatch.setitem(pb._BLOB_DIGESTS, str(pb.find_pyths()), "f" * 64)
    assert jit_cache_key_dir("abc", "wasm-opt/123") != k1
    assert not pb.artifact_is_fresh(man, opt), "a manifest of another blob must not be adopted"
    # the mutant: the blob segment removed from the key -> the stale kernel would be adopted (RED)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "crm_blob_key_off")
    assert pb.artifact_is_fresh(man, opt), "the mutant adopts the stale kernel (the control is observable)"
    k_mut = jit_cache_key_dir("abc", "wasm-opt/123")
    monkeypatch.setitem(pb._BLOB_DIGESTS, str(pb.find_pyths()), d1)
    assert jit_cache_key_dir("abc", "wasm-opt/123") == k_mut, "without the segment the key ignores the blob"
