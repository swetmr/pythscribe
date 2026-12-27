"""V-A4-9 -- every admitted A.4 form is identical on CPython 3.10-3.14.7 (spec 22-10-26-lib-a4-string-subset, plan A4-0
task 0.2; R-A4-60 / D-A6).

The runner executes every admitted witness under each minor scripts/provision_oracles.py provisions. A minor that is
not provisioned is a NAMED pending entry: a failure under PYTHSCRIBE_REQUIRE_ORACLE=1 (the pip gate provisions all
five), a named skip in a partial developer environment -- never a silent pass.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _a4legs as L  # noqa: E402
import a4_version_runner as V  # noqa: E402
from conftest import gate  # noqa: E402


def test_v_a4_9_admitted_witnesses_are_identical_on_every_provisioned_minor(tmp_path):
    cmd, why = L.oracle_command()
    gate(cmd is not None, f"V-A4-9 reference oracle: {why}")
    v = V.run(work=tmp_path)
    print("[a4-version]", v.stats, v.pending)
    assert not v.problems, v.problems[:20]
    assert v.stats["witness_rows"] > 1000
    assert v.stats["minors"].get("3.14") == "reference"
    for m, got in v.stats["minors"].items():
        if m != "3.14":
            n = v.stats["witness_rows"]
            assert got == f"{n}/{n} identical", (m, got)
    gate(not v.pending, "V-A4-9 pending minors (provision them with scripts/provision_oracles.py): "
         + "; ".join(v.pending))


def test_v_a4_9_version_specific_admitted_mutant_is_red(tmp_path):
    """The binder admitting `replace(count=...)` (3.13+) and the `z` format option (3.11+) must go RED on an older
    minor. The pinned minors are used when provisioned; otherwise (selftest only) an installed interpreter of the
    same minor at another patch, labelled UNPINNED -- these forms differ by minor, not by patch."""
    cmd, why = L.oracle_command()
    gate(cmd is not None, f"V-A4-9 reference oracle: {why}")
    v = V.run(mutant="version-specific-admitted", allow_unpinned=True, work=tmp_path)
    older = [m for m in v.stats.get("minors", {}) if m != "3.14"]
    gate(bool(older), "V-A4-9 mutant: no CPython older than 3.14 is available (pinned or not) to discriminate it")
    print("[a4-version mutant]", v.stats, v.problems[:4])
    assert v.problems, "the version-specific forms passed on every available minor"
    reds = " ".join(v.problems)
    if any(m in older for m in ("3.10", "3.11", "3.12")):
        assert "vsa_replace_count_kw" in reds and "TypeError" in reds, v.problems
    if "3.10" in older:
        assert "vsa_format_z" in reds and "ValueError" in reds, v.problems
    # the unmutated witnesses stay identical on the same minors: the mutant's rows are the only RED ones
    assert all("vsa_" in p for p in v.problems if p.startswith("CPython")), v.problems
