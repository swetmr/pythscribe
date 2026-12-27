"""RELPREP1 item 11: TRUST.md's per-corpus table (and assurance/REPORT.md) is RE-DERIVED from assurance/evidence.jsonl by the
build's own renderer (`python -m tools.evidence.render`), never edited by hand.

* `render --check` over the committed TRUST.md and REPORT.md is GREEN (the committed text IS the rendering);
* the `external-corpora` view names, at the NEWEST conformance-harness build in the evidence, every registered subject x
  path (`assurance/producers.json` `subjects`) -- a row with counts or an explicit `no evidence` (N-8) -- so a corpus
  that stopped emitting is visible, never silently dropped;
* the committed `Evaluated as of:` date is the newest record's date (the renderer's default; never a back-dated view).

Paired controls (each RED): a hand-edited count in a copy of TRUST.md; a row deleted from the view; a back-dated
`Evaluated as of:` line; a registered subject removed from the newest build's rows (the coverage check itself).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BEGIN, END = "<!-- evidence:begin external-corpora -->", "<!-- evidence:end external-corpora -->"


def _check(*paths: Path) -> subprocess.CompletedProcess:
    args = [sys.executable, "-E", "-s", "-S", "-m", "tools.evidence.render"]
    for p in paths:
        args += ["--check", str(p)]
    return subprocess.run(args, cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", timeout=300)


def _view(text: str) -> str:
    return text[text.index(BEGIN):text.index(END)]


def _rows(view: str) -> list[list[str]]:
    out = []
    for ln in view.splitlines():
        if ln.startswith("| conformance-harness |"):
            out.append([c.strip() for c in ln.strip().strip("|").split("|")])
    return out


def _expected_subjects() -> set[tuple[str, str]]:
    prod = json.loads((REPO / "assurance" / "producers.json").read_text(encoding="utf-8"))
    for key in ("producers",):
        prod = prod.get(key, prod)
    subs = prod["conformance-harness"]["subjects"]
    return {(s["id"], p) for s in subs for p in s["paths"]}


def coverage_problems(view: str) -> list[str]:
    """Every registered subject x path appears at the newest build of the view (counts or `no evidence`)."""
    rows = _rows(view)
    if not rows:
        return ["the external-corpora view has no conformance-harness row"]
    newest = rows[0][1]  # the renderer orders builds newest first
    have = {(r[3], r[4]) for r in rows if r[1] == newest}
    return [f"{s}/{p}: no row at the newest build {newest}" for s, p in sorted(_expected_subjects() - have)]


def _newest_record_date() -> str:
    dates = []
    for ln in (REPO / "assurance" / "evidence.jsonl").read_text(encoding="utf-8").splitlines():
        if ln.strip():
            d = json.loads(ln).get("date")
            if d:
                dates.append(d[:10])
    return max(dates)


def test_trust_and_report_are_the_renderers_output():
    r = _check(REPO / "TRUST.md", REPO / "assurance" / "REPORT.md")
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_view_covers_every_registered_subject_at_the_newest_build():
    assert coverage_problems(_view((REPO / "TRUST.md").read_text(encoding="utf-8"))) == []


def test_the_view_is_evaluated_as_of_the_newest_record():
    view = _view((REPO / "TRUST.md").read_text(encoding="utf-8"))
    m = re.search(r"^Evaluated as of: (\d{4}-\d{2}-\d{2})$", view, re.M)
    assert m and m.group(1) == _newest_record_date(), (m and m.group(1), _newest_record_date())


# ------------------------------------------------------------------------------------------------- controls
def _planted(tmp_path: Path, edit) -> Path:
    p = tmp_path / "TRUST.md"
    shutil.copyfile(REPO / "TRUST.md", p)
    text = p.read_text(encoding="utf-8")
    new = edit(text)
    assert new != text, "the planted edit changed nothing"
    p.write_text(new, encoding="utf-8")
    return p


def _first_row(text: str) -> str:
    return next(ln for ln in _view(text).splitlines() if ln.startswith("| conformance-harness |") and "no evidence" not in ln)


def _bump_match(text: str) -> str:
    """A count hand-edited in the view: v1's `match` cell, or (schema v2, spec 19-11-26 R1) the `n` of the
    Observation cell."""
    row = _first_row(text)
    if "| n " in row:
        bumped = re.sub(r"\| n (\d+)", lambda m: f"| n {int(m.group(1)) + 1}", row, count=1)
        return text.replace(row, bumped, 1)
    cells = row.split("|")
    cells[8] = f" {int(cells[8]) + 1} "  # the `match` cell
    return text.replace(row, "|".join(cells), 1)


@pytest.mark.parametrize("edit,why", [
    (_bump_match, "differs from its rendering"),
    (lambda t: t.replace(_first_row(t) + "\n", "", 1), "differs from its rendering"),
    (lambda t: re.sub(r"Evaluated as of: \d{4}-\d{2}-\d{2}", "Evaluated as of: 2026-09-26", t, count=1),
     "a rendering cannot pre-date its evidence"),
], ids=["count_hand_edited", "row_deleted", "date_back_dated"])
def test_control_a_hand_edited_view_is_red(tmp_path, edit, why):
    r = _check(_planted(tmp_path, edit))
    assert r.returncode != 0 and why in (r.stdout + r.stderr), r.stdout + r.stderr


def test_control_a_subject_missing_from_the_newest_build_is_red():
    view = _view((REPO / "TRUST.md").read_text(encoding="utf-8"))
    newest = _rows(view)[0][1]
    dropped = "\n".join(ln for ln in view.splitlines() if not (ln.startswith(f"| conformance-harness | {newest} |")
                                                               and "| micropython | js |" in ln))
    probs = coverage_problems(dropped)
    assert probs == [f"micropython/js: no row at the newest build {newest}"], probs
