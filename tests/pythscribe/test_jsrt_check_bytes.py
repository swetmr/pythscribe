"""relfix2 r2 (Codex r1 F5): `gen_jsrt_spots.py --check` judges BYTES, not a newline-normalised text.

`tests/differential/jsrt/cases.json` is derived (the reserved table + the pinned CPython oracle) and committed with
LF endings; `--check` re-renders it and must be RED on ANY byte drift, including a CRLF conversion (round 1 compared
`read_text()`, whose universal-newline layer folds `\\r\\n` into `\\n`, so a CRLF copy was reported in sync).
GREEN arm: the committed file. Paired RED arms, on scratch copies (never the committed file): CRLF endings, one
trailing extra newline, one case dropped.
"""
from __future__ import annotations

import json
import subprocess
import sys

from conftest import REPO, gate

GEN = REPO / "tests" / "differential" / "jsrt" / "gen_jsrt_spots.py"
CASES = REPO / "tests" / "differential" / "jsrt" / "cases.json"


def _check(path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(GEN), "--check", "--path", str(path)],
                          capture_output=True, text=True, timeout=600)


def test_jsrt_check_is_green_on_the_committed_bytes_and_red_on_newline_or_content_drift(tmp_path):
    gate(sys.version_info[:2] == (3, 14), f"the jsrt generator needs the pinned oracle (py -3.14), not {sys.version}")
    raw = CASES.read_bytes()
    assert b"\r\n" not in raw, "the committed cases.json must be LF (the generator writes newline='\\n')"
    ok = _check(CASES)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "in sync" in ok.stdout
    data = json.loads(raw)
    dropped = dict(data, cases=data["cases"][1:])
    mutants = {
        "crlf": raw.replace(b"\n", b"\r\n"),
        "extra_newline": raw + b"\n",
        "dropped_case": (json.dumps(dropped, indent=1) + "\n").encode("utf-8"),
    }
    for tag, body in mutants.items():
        p = tmp_path / f"cases_{tag}.json"
        p.write_bytes(body)
        assert p.read_bytes() != raw, f"the {tag} mutant did not change the bytes (harness error)"
        r = _check(p)
        assert r.returncode == 1, f"--check stayed GREEN on the {tag} mutant: {r.stdout}{r.stderr}"
        assert "STALE" in r.stderr, r.stderr
