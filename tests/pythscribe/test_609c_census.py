"""609c D2 / V3 — the kind-test CENSUS gate (spec 15-10-26-lib-builtin-subclass).

Every match of the committed kind-test pattern set (scripts/subclass_census.py PATTERNS) in the
runtime (runtime/src, runtime/src/stdlib) and in the codegen's emitted JS (the inline mirror's raw
strings and the inline kind tests in format strings) carries a class (a)/(b)/(c)/(d) in
tests/subclass_census/census.json; a NEW match is RED until it is classified.

Paired negative controls (`selftest`): in a scratch copy of the scanned tree, (i) an unclassified
`typeof v === "string"` and (ii) a site using a NEW mark spelling (`v?.__pyfoo__`) must each turn
the hard gate RED, after the unmutated copy is GREEN.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "subclass_census.py"


def _run(*args):
    return subprocess.run([sys.executable, str(TOOL), *args], cwd=str(REPO), capture_output=True,
                          text=True, timeout=300)


def test_census_hard_gate_green():
    r = _run("check", "--mode", "hard", "--family", "all")
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "census gate: GREEN" in r.stdout


def test_census_paired_controls_go_red():
    r = _run("selftest")
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "SELFTEST (i) unclassified typeof: RED as required" in r.stdout
    assert "SELFTEST (ii) new mark spelling: RED as required" in r.stdout
