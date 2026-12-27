"""#534 C3 on the RUST driver (`pyths compile`, requirements §4.2): the splice runs AFTER `wasm-opt` (the
map-guided mutating wrapper sees placeholders only: side file 0), every published module passes the
publish gate, `--emit-placeholders` is refused for an edge target, the Workers embed is the VERIFIED final
module (W-C14 (a) in the shipped representation, base64), a CRM-free module is spliced to itself (+0),
and a release binary has no `--crm-mutant` flag (the mutants are test-faults-only)."""
from __future__ import annotations

import base64
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO, gate
from test_crm_finalize_order import PYTHS, make_wrapper


def pyths(*args, env=None, cwd=None) -> subprocess.CompletedProcess:
    return subprocess.run([str(PYTHS), *map(str, args)], capture_output=True, text=True, env=env, cwd=cwd)


@pytest.fixture(autouse=True)
def _compiler():
    gate(PYTHS.is_file(), f"the release pyths binary is required at {PYTHS}")


EXP = "import math\n\ndef k(x: float) -> float:\n    return math.exp(x) + math.sqrt(x)\n"


def test_the_rust_driver_splices_after_wasm_opt(tmp_path):
    side = tmp_path / "side.txt"
    w = make_wrapper(tmp_path, side)
    (tmp_path / "k.ps").write_text(EXP)
    r = pyths("compile", tmp_path / "k.ps", "--target", "wasm", "-o", tmp_path / "k.wasm", env=os.environ | {"PYTHS_WASM_OPT": str(w)})
    assert r.returncode == 0, r.stderr
    assert side.read_text() == "0", "the Rust driver's wasm-opt must see only placeholders (the splice is AFTER it)"
    chk = pyths("splice", "--check", tmp_path / "k.wasm")
    assert chk.returncode == 0, chk.stderr
    b = (tmp_path / "k.wasm").read_bytes()
    assert b"pythscribe:crm" not in b and b"pythscribe.notices" in b


def test_emit_placeholders_is_refused_for_an_edge_target(tmp_path):
    (tmp_path / "k.ps").write_text(EXP)
    r = pyths("compile", tmp_path / "k.ps", "--target", "wasm-edge", "--emit-placeholders", "-o", tmp_path / "worker.js")
    assert r.returncode != 0 and "edge target" in (r.stderr + r.stdout)


def test_w_c14_a_the_workers_embed_is_the_verified_final_module(tmp_path):
    (tmp_path / "k.ps").write_text(EXP)
    r = pyths("compile", tmp_path / "k.ps", "--target", "wasm-edge", "-o", tmp_path / "worker.js")
    assert r.returncode == 0, r.stderr
    js = (tmp_path / "worker.js").read_text()
    m = re.search(r'const __WASM_BYTES_B64 = "([A-Za-z0-9+/=]+)";', js)
    assert m, "the shipped wasm-edge loader embeds base64 (R = b64 as shipped; C0 measured R = module-binding)"
    embedded = base64.b64decode(m.group(1))
    sibling = (tmp_path / "worker.wasm").read_bytes()
    assert embedded == sibling, "the embed must be the FinalModule bytes (= the sibling .wasm)"
    (tmp_path / "embedded.wasm").write_bytes(embedded)
    assert pyths("splice", "--check", tmp_path / "embedded.wasm").returncode == 0
    assert b"pythscribe:crm" not in embedded


def test_a_crm_free_module_is_spliced_to_itself(tmp_path):
    (tmp_path / "z.ps").write_text("import math\n\ndef z(x: float) -> float:\n    return math.floor(x) + math.sqrt(x) * 2.0\n")
    r = pyths("compile", tmp_path / "z.ps", "--target", "wasm", "--emit-placeholders", "-o", tmp_path / "z.wasm")
    assert r.returncode == 0, r.stderr
    before = (tmp_path / "z.wasm").read_bytes()
    assert pyths("splice", tmp_path / "z.wasm").returncode == 0
    assert (tmp_path / "z.wasm").read_bytes() == before
    assert b"pythscribe.crm" not in before and b"pythscribe.notices" not in before


def test_blob_digest_and_no_mutant_flag_in_a_release_binary():
    d = pyths("splice", "--blob-digest")
    assert d.returncode == 0 and re.fullmatch(r"[0-9a-f]{64}", d.stdout.strip())
    bi = pyths("build-info")
    if "test-faults" not in bi.stdout:
        for sub in (("compile", "x.ps", "--crm-mutant", "omit-notices"), ("splice", "x.wasm", "--crm-mutant", "omit-notices")):
            r = pyths(*sub)
            assert r.returncode != 0 and "--crm-mutant" in r.stderr, "a release binary must not accept --crm-mutant"
