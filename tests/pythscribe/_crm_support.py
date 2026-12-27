"""#534 shared test support: the blob build, the blob runner and the C0 smoke corpus.

Every build-defined negative control is a SANDWICH (validation "rules", r3): in ONE run it builds the
clean tree (GREEN), the mutant (RED) and asserts the RED names the expected cause. A build NC test
ERRORS (never skips, never passes) when the pinned toolchain is absent: `build()` raises.
"""
from __future__ import annotations

import io
import json
import struct
import sys
import tarfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CRM_SCRIPTS = REPO / "scripts" / "crm"
sys.path.insert(0, str(CRM_SCRIPTS))
import build_crm_blob as bcb  # noqa: E402
import wasmscan  # noqa: E402

BLOB_DIR = bcb.BLOB_DIR
LAYOUT = json.loads(bcb.LAYOUT_PATH.read_text(encoding="utf-8"))
SMOKE_TGZ = REPO / "specs" / "24-09-26-lib-cr-wasm-math" / "evidence" / "raw" / "smoke_corpus.tgz"
# the CORE-MATH units only: the map also holds the UCD unit (MU2 2.3), whose entries are not math routines
CRM_UNITS = {name: u for name, u in LAYOUT["units"].items() if u["consumer"] == "CRM"}
ENTRY_UNIT = {e: name for name, u in CRM_UNITS.items() for e in u["entries"]}
ROUTINES = list(ENTRY_UNIT)  # the 12 binary64 routines + powf
RELEASE_MACHINE = "on the release machine (PYTHS_CRM_GATE=1)"


def need_toolchain(where: str = "in the pretag crm-* gates") -> None:
    """The build-defined controls need the pinned wasi-sdk-34. Under the pretag CRM gates
    (`PYTHS_CRM_GATE=1`, set by scripts/pretag_gate.py) a missing toolchain ERRORS (R-e: the gate is RED,
    never skipped). Elsewhere (the pip suite on a host without the toolchain) the test is skipped and
    says where its gate is (`where`: the pretag gates, or RELEASE_MACHINE for a test no pretag gate names).
    Only the toolchain check decides: with the toolchain in place this returns and the test runs."""
    import os

    import pytest

    try:
        bcb.check_toolchain(bcb.load_recipe())
    except SystemExit as e:
        if os.environ.get("PYTHS_CRM_GATE"):
            raise
        pytest.skip(f"pinned toolchain absent ({e}); this control runs {where}, where it is RED")


def build(out: Path, *, units: list[str] | None = None, **knobs) -> dict:
    """Build the blob (or a subset at the COMMITTED layout's bases) into `out` with mutation knobs."""
    import argparse

    need_toolchain()

    ns = argparse.Namespace(**knobs)
    return bcb.build(out, knobs=bcb.Knobs(ns), only_units=units,
                     layout_from=bcb.LAYOUT_PATH if units else None)


def unit_bytes(d: Path, unit: str) -> bytes:
    return (Path(d) / "blob" / f"{unit}.wasm").read_bytes()


def smoke_corpus() -> dict[str, list[tuple[list[int], str]]]:
    """The C0 smoke corpus (26,000 rows: per routine the first 200 `.wc` rows, the H8 rows, seeded
    random rows) with its C0 `cr_ref` results: {routine: [(input bit patterns, ref hex | 'nan')]}."""
    out: dict[str, list[tuple[list[int], str]]] = {}
    with tarfile.open(SMOKE_TGZ) as t:
        files = {Path(m.name).name: t.extractfile(m).read().decode() for m in t.getmembers() if m.isfile()}
    for f in ROUTINES:
        ins = files[f"{f}.in"].split()
        refs = [ln.split("\t")[0] for ln in files[f"{f}.ref"].strip().split("\n")]
        out[f] = [([int(h, 16) for h in row.split(",")], ref) for row, ref in zip(ins, refs) if ref != "UNDECIDED"]
    return out


def c2_corpus() -> dict[str, list[tuple[list[int], str]]]:
    """The C2 frozen corpus (every tier, every committed row): {routine: [(input bits, expected hex | 'nan')]}."""
    sys.path.insert(0, str(REPO / "tests" / "pythscribe" / "crm"))
    import corpus_io

    out = {}
    for f in ROUTINES:
        c = corpus_io.read(REPO / "tests/pythscribe/crm/corpus" / f"{f}.crmc.gz")
        w = c["w"]
        nan = 0x7FF8000000000000 if w == 64 else 0x7FC00000
        fmt = "%016x" if w == 64 else "%08x"
        out[f] = [(list(a), "nan" if e == nan else fmt % e) for rows in c["tiers"].values() for _, a, e in rows]
    return out


class UnitRunner:
    """Instantiate one blob unit under wasmtime (the pip path's engine) with an imported memory."""

    def __init__(self, wasm: bytes):
        import wasmtime

        self.wt = wasmtime
        self.engine = wasmtime.Engine()
        self.module = wasmtime.Module(self.engine, wasm)
        pages = (LAYOUT["SPLICE_END"] + 65535) // 65536 + 1
        self.store = wasmtime.Store(self.engine)
        mem = wasmtime.Memory(self.store, wasmtime.MemoryType(wasmtime.Limits(pages, None)))
        self.inst = wasmtime.Instance(self.store, self.module, [mem])

    def call_bits(self, entry: str, args: list[int]) -> str:
        """The result's raw bits as lowercase hex ('nan' for any NaN), or 'TRAP'."""
        fn = self.inst.exports(self.store)["cr_" + entry]
        f32 = entry == "powf"
        vals = [struct.unpack("<f", struct.pack("<I", a))[0] if f32 else struct.unpack("<d", struct.pack("<Q", a))[0]
                for a in args]
        try:
            r = fn(self.store, *vals)
        except self.wt.Trap:
            return "TRAP"
        if r != r:
            return "nan"
        return "%08x" % struct.unpack("<I", struct.pack("<f", r))[0] if f32 else "%016x" % struct.unpack("<Q", struct.pack("<d", r))[0]


def run_rows(wasm: bytes, entry: str, rows) -> list[str]:
    r = UnitRunner(wasm)
    return [r.call_bits(entry, args) for args, _ in rows]


def diff_rows(out_a: list[str], out_b: list[str]) -> list[int]:
    return [i for i, (a, b) in enumerate(zip(out_a, out_b)) if a != b]


def tgz_bytes(files: dict[str, bytes]) -> bytes:
    bio = io.BytesIO()
    with tarfile.open(fileobj=bio, mode="w:gz") as t:
        for n, b in files.items():
            ti = tarfile.TarInfo(n)
            ti.size = len(b)
            t.addfile(ti, io.BytesIO(b))
    return bio.getvalue()
