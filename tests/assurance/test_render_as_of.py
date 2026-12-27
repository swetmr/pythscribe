"""The render CLI's evaluation date (codex evbuild r10 blocker): an explicit ``--as-of`` is checked by ONE authority
(``render.require_as_of``) for every schema before anything is rendered or checked, and the date a rendering is made
for is the date it states, on --update and on --check alike. Run on the shipped copy of the real (v2, post-cutover)
ledger, in a subprocess, across rendering x operation x date class; two date-dropping mutants are RED."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable

DRIVER = r"""
import json, sys
sys.path.insert(0, '.')
from tools.evidence import render
mutant = sys.argv[1]
if mutant == 'drop-check':          # the merge-base-of-the-bug shape: the explicit date is never validated
    render.require_as_of = lambda as_of, records: None
elif mutant == 'drop-render':       # the rendered view ignores the date it was asked for
    _v = render.view_v2
    render.view_v2 = lambda name, records, reg, ck, as_of=None: _v(name, records, reg, ck)
rows = []
for argv in json.loads(sys.argv[2]):
    try:
        rc = render.main(argv)
    except SystemExit as e:
        rc = e.code
    rows.append(rc)
print(json.dumps(rows))
"""


def _copy(tmp):
    for rel in ("assurance", "tools/evidence", "tests/assurance/fixtures"):
        shutil.copytree(ROOT / rel, tmp / rel, ignore=shutil.ignore_patterns("__pycache__"))
    for rel in ("docs/python-oracle-policy.md", "scripts/evidence_gate.sh", "TRUST.md", ".gitattributes", "Cargo.toml"):
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, tmp / rel)
    return tmp


def _run(tree, mutant, argvs):
    r = subprocess.run([PY, "-c", DRIVER, mutant, json.dumps(argvs)], cwd=tree, capture_output=True, text=True,
                       timeout=900)
    assert r.stdout.strip(), r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1]), r.stderr


def _stated(tree, rel):
    return re.findall(r"^Evaluated as of: (\S+)$", (tree / rel).read_text(encoding="utf-8"), re.M)


FILES = ("assurance/REPORT.md", "TRUST.md")
BAD = ("not-a-date", "2026-13-01", "2020-01-01")     # malformed, impossible, before the newest record
FUTURE = "2030-01-01"


def _newest(tree):
    sys.path.insert(0, str(tree))
    try:
        from tools.evidence import render
        records, _, _, _ = render.v2_state(tree)
        return render.default_as_of(records)
    finally:
        sys.path.remove(str(tree))


def _matrix(tree, mutant):
    """Every row's observed (rc, stated dates); the expected outcome is beside it."""
    newest = _newest(tree)
    plan = []
    for rel in FILES:
        for op in ("--check", "--update"):
            for d in BAD:
                plan.append(((op, rel, d), [op, rel, "--as-of", d], 1, None))
    for rel in FILES:
        plan.append((("--update", rel, "newest"), ["--update", rel, "--as-of", newest], 0, newest))
        plan.append((("--check", rel, "newest"), ["--check", rel, "--as-of", newest], 0, newest))
        plan.append((("--update", rel, FUTURE), ["--update", rel, "--as-of", FUTURE], 0, FUTURE))
        plan.append((("--check", rel, "stated"), ["--check", rel], 0, FUTURE))     # the file's own date is used
    got = []
    for key, argv, want_rc, want_date in plan:
        (rc,), _ = _run(tree, mutant, [argv])
        stated = sorted(set(_stated(tree, key[1])))
        got.append((key, rc, stated, want_rc, want_date))
    return got


def _failures(rows):
    return [r for r in rows if r[1] != r[3] or (r[4] is not None and r[2] != [r[4]])]


def _record(name, rows):
    """EVB11_ROWS=<dir>: write every observed row (and whether it is wrong) as the evidence's per-row record."""
    d = os.environ.get("EVB11_ROWS")
    if d:
        bad = _failures(rows)
        Path(d).mkdir(parents=True, exist_ok=True)
        (Path(d) / f"{name}.json").write_text(json.dumps(
            [{"row": list(r[0]), "rc": r[1], "stated": r[2], "want_rc": r[3], "want_date": r[4], "wrong": r in bad}
             for r in rows], indent=1) + "\n", encoding="utf-8")


def test_as_of_rows_match_the_contract(tmp_path):
    rows = _matrix(_copy(tmp_path / "head"), "none")
    _record(os.environ.get("EVB11_NAME", "rows"), rows)
    assert len(rows) == 2 * 2 * len(BAD) + 2 * 4
    assert _failures(rows) == [], _failures(rows)


def test_date_dropping_mutants_are_red(tmp_path):
    for m in ("drop-check", "drop-render"):
        rows = _matrix(_copy(tmp_path / m), m)
        _record(f"mutant_{m}", rows)
        assert _failures(rows), f"mutant {m} stayed GREEN"
