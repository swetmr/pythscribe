"""#534 C3 exit W-C1 (validation): the raw corpus (W sample, T, R, S) through the canonicalizing raw entries
`__crm_<f>` of a module spliced by the SHIPPED `pyths splice --crm-export-raw all`, bit-identical to
`cr_ref` (the committed expectations) on wasmtime (the pip engine) and node (the direct lane); the
payload-NaN row `0x7ff800000000dead` into `__crm_sin` is the canonical NaN. Paired: NC39 (b)'s form
(a poisoned blob through the real splicer, `--crm-blob`) makes the lane RED on >= 1 row."""
from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO, gate

PYTHS = Path(os.environ.get("PYTHSCRIBE_PYTHS") or REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
FIX = REPO / "tests" / "pythscribe" / "fixtures" / "crm"
CORPUS = REPO / "tests" / "pythscribe" / "crm" / "corpus"
sys.path.insert(0, str(REPO / "tests" / "pythscribe" / "crm"))
import corpus_io  # noqa: E402

NAN = 0x7FF8000000000000


def pyths(*args) -> subprocess.CompletedProcess:
    return subprocess.run([str(PYTHS), *map(str, args)], capture_output=True, text=True)


@pytest.fixture(scope="module")
def raw_module(tmp_path_factory) -> Path:
    gate(PYTHS.is_file(), f"the release pyths binary is required at {PYTHS}")
    d = tmp_path_factory.mktemp("raw")
    p = pyths("compile", FIX / "all12.ps", "--target", "wasm", "--emit-placeholders", "-o", d / "p.wasm")
    assert p.returncode == 0, p.stderr
    r = pyths("splice", d / "p.wasm", "--crm-export-raw", "all", "-o", d / "raw.wasm")
    assert r.returncode == 0, r.stderr
    assert pyths("splice", "--check", d / "raw.wasm").returncode == 0
    return d / "raw.wasm"


def _f(b: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", b))[0]


def _b(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def wasmtime_lane(wasm: Path) -> dict[str, tuple[int, int]]:
    import wasmtime

    eng = wasmtime.Engine()
    store = wasmtime.Store(eng)
    inst = wasmtime.Instance(store, wasmtime.Module(eng, wasm.read_bytes()), [])
    ex = inst.exports(store)
    out = {}
    for p in sorted(CORPUS.glob("*.crmc.gz")):
        c = corpus_io.read(p)
        if c["w"] != 64:
            continue
        fn = ex["__crm_" + c["f"]]
        rows = [r for t in c["tiers"].values() for r in t]
        d = sum(1 for _, a, e in rows if _b(fn(store, *map(_f, a))) != e)
        out[c["f"]] = (len(rows), d)
    return out


def test_w_c1_raw_corpus_on_wasmtime_is_bit_identical(raw_module):
    res = wasmtime_lane(raw_module)
    assert len(res) == 12
    assert {f: d for f, (_, d) in res.items() if d} == {}, res
    assert sum(n for n, _ in res.values()) > 1_000_000


def test_w_c1_raw_corpus_on_node_is_bit_identical(raw_module):
    node = shutil.which("node")
    gate(node is not None, "node is required for the direct lane")
    r = subprocess.run([node, str(REPO / "tests/pythscribe/crm/run_corpus_node.mjs"), str(raw_module), str(CORPUS)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    rows = [json.loads(ln) for ln in r.stdout.splitlines() if ln.strip()]
    assert len(rows) == 12
    assert [x for x in rows if x["diffs"]] == []


def test_w_c1_payload_nan_row_is_canonical(raw_module):
    import wasmtime

    eng = wasmtime.Engine()
    store = wasmtime.Store(eng)
    inst = wasmtime.Instance(store, wasmtime.Module(eng, raw_module.read_bytes()), [])
    assert _b(inst.exports(store)["__crm_sin"](store, _f(0x7FF800000000DEAD))) == NAN


def test_nc39_b_poisoned_blob_through_the_real_splicer_is_red(raw_module, tmp_path):
    """A blob directory whose `exp` table carries one flipped byte (the data of the unit, shipped through
    the REAL splicer by `--crm-blob`): the corpus lane is RED on >= 1 exp row -- the value provably comes
    from the in-module routine, not from the host."""
    blob = REPO / "crates/pyths_codegen_wasm/src/crm/blob"
    pdir = tmp_path / "poison"
    shutil.copytree(blob, pdir)
    w = bytearray((pdir / "exp.wasm").read_bytes())
    sys.path.insert(0, str(REPO / "scripts" / "crm"))
    import wasmscan

    sys.path.insert(0, str(REPO / "tests" / "pythscribe"))
    from _crm_support import UnitRunner

    seg = wasmscan.parse(bytes(w)).data[0]
    k = bytes(w).index(seg.data)
    probe = [((_b(-3.0 + j * 0.0153),), None) for j in range(300)]
    clean = [UnitRunner(bytes(w)).call_bits("exp", list(a)) for a, _ in probe]
    for off in range(6, len(seg.data), 8):  # the high bytes of each table double, until one is exercised
        cand = bytearray(w)
        cand[k + off] ^= 0x10
        r = UnitRunner(bytes(cand))
        if any(r.call_bits("exp", list(a)) != c for (a, _), c in zip(probe, clean)):
            w = cand
            break
    else:
        pytest.fail("no exercised exp table byte found: the control would be vacuous")
    (pdir / "exp.wasm").write_bytes(bytes(w))
    p = pyths("compile", FIX / "all12.ps", "--target", "wasm", "--emit-placeholders", "-o", tmp_path / "p.wasm")
    assert p.returncode == 0
    r = pyths("splice", tmp_path / "p.wasm", "--crm-export-raw", "exp", "--crm-blob", pdir, "-o", tmp_path / "bad.wasm")
    assert r.returncode == 0, r.stderr
    import wasmtime

    eng = wasmtime.Engine()
    store = wasmtime.Store(eng)
    inst = wasmtime.Instance(store, wasmtime.Module(eng, (tmp_path / "bad.wasm").read_bytes()), [])
    fn = inst.exports(store)["__crm_exp"]
    c = corpus_io.read(CORPUS / "exp.crmc.gz")
    rows = [r for t in c["tiers"].values() for r in t]
    bad = sum(1 for _, a, e in rows if _b(fn(store, *map(_f, a))) != e)
    assert bad >= 1, "the poisoned blob changed no corpus row: NC39 (b) would be vacuous"
    # ... and the embedded-blob publish gate refuses the poisoned module (its data is not the blob's)
    assert pyths("splice", "--check", tmp_path / "bad.wasm").returncode != 0
