"""#599: the differential's `_xfail` row mode (tests/differential/run.mjs) and its paired negative controls.

A known-RED corpus row used to be `_skip`: never executed, so a pinned divergence that started to MATCH CPython
(a fix, or a masking change) was invisible. An `_xfail` row RUNS and must still MISMATCH; a match is XPASS, RED.

Every check drives a SMALL but real copy of the shipped differential (run.mjs + its modules + the runtime the
compiled programs import), fed only the rows under test through BOTH loaders (the main corpus and a
manifest-pinned corpus.d arm), on the real `pyths` binary and the pinned CPython oracle:

  HELD     the committed xfail row mt_interop_find (the #301 declared JS-interop deviation) runs, still diverges,
           and the run is GREEN with `xfail: 1 of 1 pinned divergences still diverge`.
  XPASS    (the issue's paired control) an xfail row whose output now MATCHES CPython -> RED, naming XPASS. Two
           witnesses: a synthetic `1 + 1`, and red577_names_mid_raise as committed on main 7e7fc05a with its
           pin restored -- the exact row #599 found hidden (it matches CPython since #577's fix).
  ORACLE   CPython failing on an xfail row -> RED (nothing was compared, so the divergence is unobserved).
  RATCHET  (oracle-free, structural) an `_xfail` row absent from the manifest's `xfails`, a stale manifest xfail,
           a row carrying both `_skip` and `_xfail`, an id listed as both, and an empty reason -> each RED.
  TWINS    run.mjs mutants that (a) drop XPASS from the exit status, (b) score an xfail row as a skip (the pre-#599
           behaviour) -> the XPASS witness turns GREEN under each, so each twin is caught by the XPASS control.
  SKIP     g1r2 (Codex r1 B3): a `_skip` is self-checking. A skip CPython cannot run stays a skip, GREEN, re-verified
           (`skip: 1 of 1 skips re-verified unrunnable`). The paired control: a planted RUNNABLE skip -> RED,
           SKIP-RUNNABLE, naming the conversion (normal row when pythscribe matches -- the synthetic `1 + 1` and
           red577_names_mid_raise, the #599 row, pinned back as a skip; `_xfail` when it differs --
           mt_interop_find). Twins: (c) the pre-g1r2 skip (never executed) and (d) SKIP-RUNNABLE dropped from
           the exit status -> the planted runnable skip turns GREEN under each.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO, gate, gate_node

DIFF = REPO / "tests" / "differential"
sys.path.insert(0, str(REPO / "tests" / "conformance"))
import spawn  # noqa: E402  (THE oracle-command splitter)

ARM = "xfail_arm.json"
HELD_ROW = ("method_twin_matrix.json", "mt_interop_find")
# red577_names_mid_raise exactly as committed before G1 un-pinned it (its _setup/expr are unchanged; only the pin
# was dropped once the xfail run showed it XPASS).
HIDDEN_ROW = ("assign_order_584.json", "red577_names_mid_raise")


def _pyths() -> str:
    exe = "pyths.exe" if os.name == "nt" else "pyths"
    for cand in (os.environ.get("PYTHS_BIN"), os.environ.get("PYTHSCRIBE_PYTHS"),
                 str(REPO / "target" / "release" / exe)):
        if cand and Path(cand).is_file():
            return cand
    gate(False, f"no pyths binary (set PYTHS_BIN or build target/release/{exe})")
    raise AssertionError("unreachable")


def _oracle_ok() -> bool:
    try:
        return subprocess.run([*spawn.oracle_argv(), "-c", "print(1)"], capture_output=True).returncode == 0
    except OSError:
        return False


def _committed(corpus: str, rid: str) -> dict:
    rows = json.loads((DIFF / "corpus.d" / corpus).read_text(encoding="utf-8"))
    row = next((r for r in rows if r["id"] == rid), None)
    assert row is not None, f"{rid} is missing from corpus.d/{corpus} -- re-aim this control"
    return dict(row)


def _tree(tmp: Path, arm_rows: list[dict], *, xfails=None, skips=None, runtime=True,
          main_rows=None) -> Path:
    """A copy of the differential fed ONLY `arm_rows` (corpus.d arm) + a trivial main-corpus row."""
    d = tmp / "tests" / "differential"
    (d / "corpus.d").mkdir(parents=True, exist_ok=True)
    for p in DIFF.glob("*.mjs"):
        shutil.copy2(p, d / p.name)
    # run.mjs ends with the `decimal` port's own gate (`./decimal/gate.mjs`, main): it replays the decTest
    # files on the repo's shipped module and is not this file's subject (the xfail / skip arms are). The
    # scratch differential gets a neutral stand-in; the real gate runs in release.sh phase 3 (run.mjs).
    (d / "decimal").mkdir(exist_ok=True)
    (d / "decimal" / "gate.mjs").write_text(
        "export async function runDecimalGate() { return { ok: true, lines: [] }; }\n", encoding="utf-8")
    if runtime and not (tmp / "runtime").exists():
        shutil.copytree(REPO / "runtime", tmp / "runtime", ignore=shutil.ignore_patterns("node_modules"))
    main_rows = main_rows if main_rows is not None else [{"id": "xf_main_trivial", "expr": "2 * 3"}]
    (d / "cpython_corpus.json").write_text(json.dumps(main_rows), encoding="utf-8")
    (d / "corpus.d" / ARM).write_text(json.dumps(arm_rows), encoding="utf-8")
    pin = {"rows": len(arm_rows),
           "skips": skips if skips is not None else [r["id"] for r in arm_rows if "_skip" in r],
           "xfails": xfails if xfails is not None else [r["id"] for r in arm_rows if "_xfail" in r]}
    main_pin = {"rows": len(main_rows), "skips": [r["id"] for r in main_rows if "_skip" in r],   # #518: the main pin
                "xfails": [r["id"] for r in main_rows if "_xfail" in r]}
    (d / "corpus.d" / "MANIFEST.json").write_text(json.dumps({"main": main_pin, "corpora": {ARM: pin}}), encoding="utf-8")
    return d / "run.mjs"


def _run(run_mjs: Path, *, oracle: bool = True) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.pop("PYTHS_ORACLE_REQUIRED", None)
    if oracle:
        env.update(PYTHS_BIN=_pyths(), PYTHS_ORACLE_REQUIRED="1")
    else:
        env["PYTHS_ORACLE_PYTHON"] = "xfail-599-no-such-python"
    return subprocess.run([gate_node(), str(run_mjs)], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, cwd=str(run_mjs.parents[2]))


def _need_oracle() -> None:
    gate(_oracle_ok(), f"the CPython oracle ({' '.join(spawn.oracle_argv())}) is not runnable")


def _xfail(row: dict, reason: str = "G1 control: pinned divergence") -> dict:
    row = {k: v for k, v in row.items() if k not in ("_skip", "_xfail")}
    row["_xfail"] = reason
    return row


def _out(r: subprocess.CompletedProcess) -> str:
    return (r.stdout or "") + (r.stderr or "")


# ------------------------------------------------------------------------------------------ HELD
def test_xfail_row_that_still_diverges_is_green(tmp_path):
    _need_oracle()
    corpus, rid = HELD_ROW
    row = _committed(corpus, rid)
    assert "_xfail" in row, f"{rid} is no longer an xfail row in corpus.d/{corpus} -- re-aim this control"
    r = _run(_tree(tmp_path, [row]))
    out = _out(r)
    assert r.returncode == 0, out
    assert "[diff] corpus: 1 pass / 1 total" in out, out              # the trivial main row, scored
    assert "[diff] xfail: 1 of 1 pinned divergences still diverge" in out, out
    assert f"xfail (pinned RED, still diverging): {rid}: differs" in out, out
    assert "XPASS" not in out, out


# ------------------------------------------------------------------------------------------ XPASS (paired control)
def _xpass_rows() -> list[tuple[str, dict]]:
    return [("synthetic", {"id": "xf_synthetic_match", "expr": "1 + 1", "_xfail": "G1 control: matches"}),
            ("hidden-by-skip", _xfail(_committed(*HIDDEN_ROW), "#577 pin as committed on main 7e7fc05a"))]


@pytest.mark.parametrize("which", ["synthetic", "hidden-by-skip"])
def test_xfail_row_that_matches_is_xpass_red(tmp_path, which):
    _need_oracle()
    row = dict(_xpass_rows())[which]
    r = _run(_tree(tmp_path, [row]))
    out = _out(r)
    assert r.returncode == 1, out
    assert f"  - {row['id']}: XPASS: the pinned divergence now MATCHES CPython" in out, out
    assert "[diff] xfail: 0 of 1 pinned divergences still diverge, 1 XPASS (RED)" in out, out
    assert "HARNESS INTEGRITY" not in out and "corpus.d ratchet" not in out, out


def test_xfail_row_whose_oracle_fails_is_red(tmp_path):
    _need_oracle()
    row = {"id": "xf_oracle_raises", "expr": "1 // 0", "_xfail": "G1 control: CPython raises"}
    r = _run(_tree(tmp_path, [row]))
    out = _out(r)
    assert r.returncode == 1, out
    assert "  - xf_oracle_raises: xfail row: python: python failed" in out, out
    assert "1 oracle failure(s) (RED)" in out, out


# ------------------------------------------------------------------------------------------ RATCHET (no oracle)
_BASE = {"id": "xf_row", "expr": "1 + 1"}
RATCHET_CASES = {
    "unlisted": ([{**_BASE, "_xfail": "r"}], {"xfails": []},
                 "carries _xfail but is not in the manifest's xfail list"),
    "stale": ([dict(_BASE)], {"xfails": ["xf_row"]}, "manifest xfail xf_row is stale"),
    "both-on-row": ([{**_BASE, "_xfail": "r", "_skip": "r"}], {"xfails": ["xf_row"], "skips": []},
                    "carries both _skip and _xfail"),
    "both-in-manifest": ([{**_BASE, "_xfail": "r"}], {"xfails": ["xf_row"], "skips": ["xf_row"]},
                         "as BOTH a skip and an xfail"),
    "empty-reason": ([{**_BASE, "_xfail": "  "}], {"xfails": ["xf_row"]}, "_xfail must be a non-empty reason"),
}


def test_ratchet_listed_xfail_is_green_oracle_free(tmp_path):
    r = _run(_tree(tmp_path, [{**_BASE, "_xfail": "r"}], runtime=False), oracle=False)
    assert r.returncode == 0 and "ratchet validated (2 rows across 2 corpora)" in r.stdout, _out(r)


@pytest.mark.parametrize("case", sorted(RATCHET_CASES))
def test_ratchet_xfail_violations_are_red(tmp_path, case):
    rows, pin, msg = RATCHET_CASES[case]
    r = _run(_tree(tmp_path, rows, runtime=False, **pin), oracle=False)
    out = _out(r)
    assert r.returncode == 1 and "[diff] corpus.d ratchet:" in out and msg in out, out


# ------------------------------------------------------------------------------------------ TWINS
TWINS = {
    # (a) XPASS no longer reaches the exit status
    "xpass-not-in-exit": ("fail === 0 && xpass === 0 && xfailBroken === 0 && skipRunnable === 0 && decimalGate.ok ? 0 : 1",
                          "fail === 0 && xfailBroken === 0 && skipRunnable === 0 && decimalGate.ok ? 0 : 1 /*TWIN*/"),
    # (b) the pre-#599 behaviour: a pinned row is never executed
    "xfail-as-skip": ('    if ("_xfail" in entry) {\n',
                      '    if ("_xfail" in entry) { skipped++; stat.total--; continue; } if (false) { /*TWIN*/\n'),
}


@pytest.mark.parametrize("twin", sorted(TWINS))
def test_each_run_mjs_twin_is_caught_by_the_xpass_control(tmp_path, twin):
    _need_oracle()
    old, new = TWINS[twin]
    row = dict(_xpass_rows())["hidden-by-skip"]
    run_mjs = _tree(tmp_path, [row])
    s = run_mjs.read_text(encoding="utf-8")
    assert s.count(old) == 1, f"run.mjs no longer contains {old!r} -- re-aim the twin"
    run_mjs.write_text(s.replace(old, new), encoding="utf-8", newline="\n")
    r = _run(run_mjs)
    # under the twin the XPASS witness exits 0: the control (test_xfail_row_that_matches_is_xpass_red) is
    # what catches it
    assert r.returncode == 0, f"twin {twin} did not neutralise the XPASS arm:\n{_out(r)}"


# ------------------------------------------------------------------------------------------ SKIP (g1r2, Codex r1 B3)
def _skip(row: dict, reason: str = "g1r2 control: claimed unrunnable") -> dict:
    row = {k: v for k, v in row.items() if k not in ("_skip", "_xfail")}
    row["_skip"] = reason
    return row


def test_skip_row_cpython_cannot_run_is_green_and_reverified(tmp_path):
    _need_oracle()
    row = {"id": "sk_oracle_raises", "expr": "1 // 0", "_skip": "g1r2 control: CPython raises"}
    r = _run(_tree(tmp_path, [row]))
    out = _out(r)
    assert r.returncode == 0, out
    assert "[diff] skip: 1 of 1 skips re-verified unrunnable" in out, out
    assert "skip (documented): sk_oracle_raises: g1r2 control: CPython raises (re-verified: CPython cannot run it: " \
        "python failed" in out, out
    assert "SKIP-RUNNABLE" not in out, out


def _runnable_skips() -> dict[str, tuple[dict, str]]:
    return {"synthetic-match": ({"id": "sk_synthetic_match", "expr": "1 + 1", "_skip": "g1r2 control: runnable"},
                                "pythscribe MATCHES it: make it a normal row"),
            "hidden-599-row": (_skip(_committed(*HIDDEN_ROW), "#577 pin, as a skip, after its fix"),
                               "pythscribe MATCHES it: make it a normal row"),
            "diverging": (_skip(_committed(*HELD_ROW), "#301 deviation wrongly pinned as a skip"),
                          "make it an _xfail row")}


@pytest.mark.parametrize("which", sorted(_runnable_skips()))
def test_runnable_skip_row_is_red(tmp_path, which):
    """The paired control: a manifest-listed `_skip` CPython runs to completion is RED, never silently excluded."""
    _need_oracle()
    row, conversion = _runnable_skips()[which]
    r = _run(_tree(tmp_path, [row]))
    out = _out(r)
    assert r.returncode == 1, out
    assert f"  - {row['id']}: SKIP-RUNNABLE: a _skip row must be one that cannot run at all" in out, out
    assert conversion in out, out
    assert "[diff] skip: 0 of 1 skips re-verified unrunnable, 1 SKIP-RUNNABLE (RED)" in out, out
    assert "[diff] corpus: 1 pass / 1 total" in out, out  # still out of the denominator
    assert "HARNESS INTEGRITY" not in out and "corpus.d ratchet" not in out, out


SKIP_TWINS = {
    # (c) the pre-g1r2 behaviour: a skip row is never executed
    "skip-never-runs": ("        let pyOut = null, pyErr = null;\n        try { pyOut = observed(entry.id, \"py\", () => runPython(setup, expr)); }\n",
                        "        let pyOut = null, pyErr = \"TWIN\";\n        try { if (false) pyOut = observed(entry.id, \"py\", () => runPython(setup, expr)); }\n"),
    # (d) SKIP-RUNNABLE no longer reaches the exit status
    "skiprunnable-not-in-exit": ("fail === 0 && xpass === 0 && xfailBroken === 0 && skipRunnable === 0 && decimalGate.ok ? 0 : 1",
                                 "fail === 0 && xpass === 0 && xfailBroken === 0 && decimalGate.ok ? 0 : 1 /*TWIN*/"),
}


@pytest.mark.parametrize("twin", sorted(SKIP_TWINS))
def test_each_skip_twin_is_caught_by_the_runnable_skip_control(tmp_path, twin):
    _need_oracle()
    old, new = SKIP_TWINS[twin]
    row = _runnable_skips()["hidden-599-row"][0]
    run_mjs = _tree(tmp_path, [row])
    src = run_mjs.read_text(encoding="utf-8")
    assert src.count(old) == 1, f"run.mjs no longer contains {old!r} -- re-aim the twin"
    run_mjs.write_text(src.replace(old, new), encoding="utf-8", newline="\n")
    r = _run(run_mjs)
    # under the twin the runnable skip exits 0: test_runnable_skip_row_is_red is what catches it
    assert r.returncode == 0, f"twin {twin} did not neutralise the SKIP-RUNNABLE arm:\n{_out(r)}"
