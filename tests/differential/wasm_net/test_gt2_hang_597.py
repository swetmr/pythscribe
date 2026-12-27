"""#597 (GT2): wasm_net arm attribution from ONE report; load-induced hangs cannot flip SILENT -> LOUD unnoticed.

Proven on a FIXTURE: synthetic arm outcomes driven through the REAL wasm_net.evaluate / wasm_net.ratchet /
g3_classes.gate / g3_classes.write_md / wasm_net.rerun_hangs. wasm_net itself is never run here.

  S-D  a row whose only SILENT-VALUE call is forced to HANG (same arm status RED, same mismatch count) is RED twice:
       REGRESSION `hang 0 -> 1` (the per-arm hang count is pinned) and G3 DRIFT `severity SILENT-VALUE -> LOUD`.
       Paired twin: the pre-#597 ratchet (no `hang` count, no drift check) is GREEN on the same run -- the hole.
       A pinned hang that goes away is STALE (two-sided).
  S-C  G3_SILENT.md written from the fixture report agrees with the baseline's g3; a md from ANOTHER report (the hung
       run), a dropped row, a changed exec, an empty table, a missing file -> each RED (`G3 MD`).
  re-run  every hung call is re-run ONCE, alone, at HANG_RERUN_FACTOR x the budget: a fake arm that completes only
       under the larger budget is scored on its real outcome (`rerun: completed`); one that always hangs stays a hang
       (`rerun: hang`); an arm with no hang is never re-run. Mutants: factor 1 (the re-run budget equals the first),
       the re-run skipped -> the load-induced hang survives.
"""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import g3_classes  # noqa: E402
import wasm_net  # noqa: E402

ARMS = ("js", "glue", "exact", "direct", "pip")
CALLS = [["1", "2"], ["3", "4"], ["5", "6"]]
MOD = wasm_net.Module("dom", "dom_fx", "", [wasm_net.Fn("f", ["int", "int"], "int", CALLS)])
RID = "dom_fx::f"


def _ok(v: str) -> dict:
    return {"kind": "ok", "value": v, "lists": {}}


PY = {"f": [_ok("3"), _ok("7"), _ok("11")]}


def _arms(js_second: dict) -> dict:
    """Every arm agrees with CPython except the js arm's call #1 (`js_second`)."""
    good = {"f": [_ok("3"), _ok("7"), _ok("11")]}
    out = {a: copy.deepcopy(good) for a in ARMS}
    out["js"]["f"][1] = js_second
    return out


SILENT = _ok("8")                                           # value 7 != 8: SILENT-VALUE
HANG = {"kind": "hang", "exc": "no return within 4000ms"}


def _rows(arms: dict) -> list:
    return wasm_net.evaluate(MOD, PY, arms["js"], arms["glue"], arms["direct"], {}, {}, None, arms["pip"],
                             exact=arms["exact"], admitted={"f"})


def _baseline(rows) -> dict:
    """What --update-baseline writes from THIS run (state + tags + g3 from the same rows)."""
    tags = {r.id: "FX" for r in rows if r.red}
    return {"rows": len(rows), "calls": len(CALLS), "tags": tags, "state": {r.id: {"arms": r.state} for r in rows},
            "g3": g3_classes.g3_rows(rows, tags), "quarantine": {}}


def _md(rows, tags, tmp: Path) -> str:
    p = tmp / "G3_SILENT.md"
    g3_classes.write_md({"git": "fixture", "pyths": "fixture", "rows": [r.__dict__ for r in rows]}, tags, p)
    return p.read_text(encoding="utf-8")


def _problems(rows, base, md_text) -> list[str]:
    return wasm_net.ratchet(rows, len(CALLS), base) + g3_classes.gate(rows, base, md_text)


# ------------------------------------------------------------------------------------------ S-D
def test_forced_hang_on_the_silent_call_is_red(tmp_path):
    silent = _rows(_arms(SILENT))
    base = _baseline(silent)
    md = _md(silent, base["tags"], tmp_path)
    assert base["g3"][RID]["severity"] == "SILENT-VALUE"
    assert _problems(silent, base, md) == []                              # green-before
    hung = _rows(_arms(HANG))
    row = next(r for r in hung if r.id == RID)
    assert row.state["js"]["status"] == "RED" and row.state["js"]["mism"] == 1, row.state   # status/mism UNCHANGED
    assert row.state["js"]["hang"] == 1
    probs = _problems(hung, base, md)
    assert any(p.startswith("REGRESSION") and f"{RID}[js] hang 0 -> 1" in p for p in probs), probs
    assert any(p.startswith("G3 DRIFT") and "severity SILENT-VALUE -> LOUD" in p for p in probs), probs


def test_pre_597_ratchet_misses_the_forced_hang(tmp_path, monkeypatch):
    """The paired twin: without the hang count and the drift check the same run is GREEN (the hole #597 closes)."""
    silent = _rows(_arms(SILENT))
    base = _baseline(silent)
    hung = _rows(_arms(HANG))
    monkeypatch.setattr(wasm_net, "RATCHET_COUNTS", ("ovf", "gaps", "mism", "bnd"))
    pre = (wasm_net.ratchet(hung, len(CALLS), base) + g3_classes.attribution_check(hung)
           + g3_classes.severity_drill(hung) + g3_classes.v8_check(hung, {}, g3_classes.g3_rows(hung, base["tags"])))
    assert pre == [], pre


def test_a_pinned_hang_that_goes_away_is_stale(tmp_path):
    hung = _rows(_arms(HANG))
    base = _baseline(hung)
    md = _md(hung, base["tags"], tmp_path)
    assert _problems(hung, base, md) == []
    silent = _rows(_arms(SILENT))
    probs = _problems(silent, base, md)
    assert any(p.startswith("STALE") and f"{RID}[js] hang 1 -> 0" in p for p in probs), probs


# ------------------------------------------------------------------------------------------ S-C
def test_md_and_baseline_from_one_report(tmp_path):
    silent = _rows(_arms(SILENT))
    base = _baseline(silent)
    md = _md(silent, base["tags"], tmp_path)
    assert g3_classes.md_table(md) and g3_classes.md_drift(base, md) == []
    (tmp_path / "other").mkdir()
    other = _md(_rows(_arms(HANG)), base["tags"], tmp_path / "other")    # the md of ANOTHER run
    line = next(ln for ln in md.splitlines() if ln.startswith(f"| `{RID}`"))
    mutants = {
        "other-report": other,
        "row-dropped": md.replace(line + "\n", ""),
        "exec-changed": md.replace(line, line.replace("js:plain-js", "js:watchdog")),
        "empty-table": md.split("## RED rows", 1)[0],
    }
    survivors = {k: v for k, v in mutants.items() if not g3_classes.md_drift(base, v)}
    assert not survivors, sorted(survivors)
    assert g3_classes.md_drift(base, None), "a missing G3_SILENT.md must be RED"
    assert all(d.startswith("G3 MD") for k, v in mutants.items() for d in g3_classes.md_drift(base, v))


# ------------------------------------------------------------------------------------------ the one serial re-run
FAKE_ARM = r'''
import json, os, sys
spec = json.load(open(sys.argv[1], encoding="utf-8"))
budget = int(os.environ.get("WASM_NET_CALL_TIMEOUT_MS") or 4000)
log = os.environ["GT2_FAKE_LOG"]
with open(log, "a", encoding="utf-8") as f:
    f.write(f"{budget} {sum(len(v['calls']) for v in spec['functions'].values())}\n")
need = int(os.environ["GT2_FAKE_NEEDS_MS"])   # the call "completes" only under at least this budget
out = {fn: [({"kind": "ok", "value": str(sum(int(a) for a in c)), "lists": {}} if budget >= need
             else {"kind": "hang", "exc": f"no return within {budget}ms"}) for c in v["calls"]]
       for fn, v in spec["functions"].items()}
print(json.dumps(out))
'''


def _fake(tmp: Path, needs_ms: int) -> tuple[list, Path, Path]:
    arm = tmp / "fake_arm.py"
    arm.write_text(FAKE_ARM, encoding="utf-8")
    spec = tmp / "m.spec.json"
    spec.write_text(json.dumps({"functions": {"f": {"params": ["int", "int"], "ret": "int", "calls": CALLS}}}),
                    encoding="utf-8")
    log = tmp / "calls.log"
    os.environ["GT2_FAKE_LOG"], os.environ["GT2_FAKE_NEEDS_MS"] = str(log), str(needs_ms)
    return [sys.executable, str(arm), str(spec)], spec, log


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("WASM_NET_CALL_TIMEOUT_MS", raising=False)
    yield
    for k in ("GT2_FAKE_LOG", "GT2_FAKE_NEEDS_MS"):
        os.environ.pop(k, None)


def _first(cmd, tmp):
    return wasm_net.arm_json(cmd, cwd=str(tmp))


def test_load_induced_hang_is_rerun_once_at_twice_the_budget(tmp_path):
    cmd, spec, log = _fake(tmp_path, 8000)               # completes only at >= 8000 ms: a "load-induced" hang
    res = _first(cmd, tmp_path)
    assert all(o["kind"] == "hang" for o in res["f"])
    out = wasm_net.rerun_hangs(cmd, spec, res, str(tmp_path))
    assert [o["kind"] for o in out["f"]] == ["ok", "ok", "ok"] and all(o["rerun"] == "completed" for o in out["f"]), out
    assert [o["value"] for o in out["f"]] == ["3", "7", "11"]
    assert log.read_text().splitlines() == ["4000 3", "8000 3"], "exactly ONE re-run, alone, at 2x the budget"


def test_a_real_hang_stays_a_hang_and_no_hang_means_no_rerun(tmp_path):
    cmd, spec, log = _fake(tmp_path, 10 ** 9)            # never completes
    res = _first(cmd, tmp_path)
    out = wasm_net.rerun_hangs(cmd, spec, res, str(tmp_path))
    assert all(o["kind"] == "hang" and o["rerun"] == "hang" for o in out["f"]), out
    (tmp_path / "nohang").mkdir()
    cmd, spec, log2 = _fake(tmp_path / "nohang", 0)      # never hangs
    res = _first(cmd, tmp_path)
    assert wasm_net.rerun_hangs(cmd, spec, res, str(tmp_path)) is res
    assert len(log2.read_text().splitlines()) == 1, "an arm without a hang must not be re-run"


@pytest.mark.parametrize("mutant", ["factor-1", "rerun-skipped"])
def test_rerun_mutants_let_the_load_induced_hang_survive(tmp_path, monkeypatch, mutant):
    cmd, spec, log = _fake(tmp_path, 8000)
    res = _first(cmd, tmp_path)
    if mutant == "factor-1":
        monkeypatch.setattr(wasm_net, "HANG_RERUN_FACTOR", 1)
        out = wasm_net.rerun_hangs(cmd, spec, res, str(tmp_path))
    else:
        out = res
    assert any(o["kind"] == "hang" for o in out["f"]), f"mutant {mutant} did not change the verdict"


def test_a_hang_beside_another_silent_call_is_an_exec_drift(tmp_path):
    """Two SILENT calls, one forced to hang: the severity stays SILENT-VALUE (the other value note remains), but the
    executing arm gains `watchdog` -- RED as G3 DRIFT on exec, and as the pinned hang count."""
    def arms(second):
        a = _arms(second)
        a["js"]["f"][2] = _ok("12")                          # a second SILENT-VALUE call (11 != 12)
        return a
    silent = _rows(arms(SILENT))
    base = _baseline(silent)
    md = _md(silent, base["tags"], tmp_path)
    assert _problems(silent, base, md) == []
    hung = _rows(arms(HANG))
    assert g3_classes.g3_rows(hung, base["tags"])[RID]["severity"] == "SILENT-VALUE"
    probs = _problems(hung, base, md)
    assert any(p.startswith("G3 DRIFT") and f"{RID}: exec" in p and "watchdog" in p for p in probs), probs
    assert any(p.startswith("REGRESSION") and f"{RID}[js] hang 0 -> 1" in p for p in probs), probs
