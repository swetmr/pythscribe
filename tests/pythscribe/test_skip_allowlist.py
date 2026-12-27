"""#518: the pip suite's SKIP allow-list (tools/skip_allowlist.py) and its paired controls.

A probe suite holds one skip of each form pytest has -- plain `pytest.skip()` in the test body, a fixture-level skip
(the SETUP phase), `skipif`, `importorskip` at module level, a module-level `pytest.skip(allow_module_level=True)`
(the COLLECT phase) -- plus an xfail (not a skip) and a passing test. It runs through the plugin exactly as
scripts/pip_suite_gate.sh loads it:
  * RECORD sees every one of the five skips, and no xfail;
  * the recorded list as the allow-list -> GREEN (exit 0, `SKIP-ALLOWLIST: OK`);
  * generated plants, each RED (exit 1) naming exactly the planted item: every entry dropped in turn (an unlisted
    skip), a stale entry added, each entry's reason altered, the platform's list removed;
  * the committed list is well-formed and keyed by platform (the real suite's verdict is the FULL pip gate's).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import REPO

PROBE = {
    "test_forms.py": '''
import pytest

@pytest.fixture
def needs_thing():
    pytest.skip("fixture-level: thing unavailable")

def test_plain():
    pytest.skip("plain: body skip")

def test_fixture(needs_thing):
    pass

@pytest.mark.skipif(True, reason="skipif: condition true")
def test_skipif():
    pass

@pytest.mark.xfail(reason="an xfail is not a skip")
def test_xfail():
    assert False

def test_passes():
    assert True
''',
    "test_modskip.py": '''
import pytest
pytest.skip("module-level: whole module skipped", allow_module_level=True)

def test_never():
    pass
''',
    "test_importskip.py": '''
import pytest
pytest.importorskip("no_such_module_for_the_518_probe")

def test_never():
    pass
''',
}
FORMS = {"plain: body skip", "fixture-level: thing unavailable", "skipif: condition true",
         "module-level: whole module skipped", "could not import 'no_such_module_for_the_518_probe': No module named 'no_such_module_for_the_518_probe'"}
PLAT = {"win32": "windows", "linux": "linux", "darwin": "macos"}.get(sys.platform, sys.platform)


def _run(d: Path, *, allow: dict | None, record: Path | None) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHSCRIBE_SKIP_ALLOWLIST", "PYTHSCRIBE_SKIP_RECORD",
                                                            "PYTEST_ADDOPTS")}
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    if allow is not None:
        (d / "allow.json").write_text(json.dumps(allow), encoding="utf-8")
        env["PYTHSCRIBE_SKIP_ALLOWLIST"] = str(d / "allow.json")
    if record is not None:
        env["PYTHSCRIBE_SKIP_RECORD"] = str(record)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "tools.skip_allowlist",
                        "probe"], cwd=str(d), env=env, capture_output=True, text=True, timeout=600)
    return r.returncode, r.stdout + r.stderr


def _probe(tmp_path: Path) -> Path:
    p = tmp_path / "probe"
    p.mkdir()
    for n, src in PROBE.items():
        (p / n).write_text(src, encoding="utf-8")
    return tmp_path


def test_skip_allowlist_records_every_skip_form_and_no_xfail(tmp_path):
    d = _probe(tmp_path)
    rc, out = _run(d, allow=None, record=d / "rec.json")
    assert rc == 0, out
    rec = json.loads((d / "rec.json").read_text(encoding="utf-8"))
    reasons = {e["reason"] for e in rec["skips"]}
    assert len(rec["skips"]) == 5 and reasons == FORMS, rec
    whens = {e["reason"]: e["when"] for e in rec["skips"]}
    assert whens["fixture-level: thing unavailable"] == "setup"
    assert whens["module-level: whole module skipped"] == "collect"
    assert not any("xfail" in e["reason"] for e in rec["skips"])


def test_skip_allowlist_green_on_the_recorded_list_and_each_plant_is_red(tmp_path):
    d = _probe(tmp_path)
    _run(d, allow=None, record=d / "rec.json")
    skips = json.loads((d / "rec.json").read_text(encoding="utf-8"))["skips"]
    rc, out = _run(d, allow={"platforms": {PLAT: skips}}, record=None)
    assert rc == 0 and "SKIP-ALLOWLIST: OK (5 skip(s)" in out, out
    plants = []
    for i, e in enumerate(skips):                      # every entry dropped in turn -> that skip is unlisted
        plants.append((f"drop {e['reason']}", skips[:i] + skips[i + 1:], f"unlisted skip: {e['nodeid']} ({e['when']}): {e['reason']}"))
    for i, e in enumerate(skips):                      # every entry's reason altered -> unlisted AND stale
        alt = dict(e, reason=e["reason"] + " (planted)")
        plants.append((f"reason {e['reason']}", skips[:i] + [alt] + skips[i + 1:], f"stale entry (listed for {PLAT}, not skipped this run): {e['nodeid']}"))
    stale = {"nodeid": "probe/test_forms.py::test_passes", "when": "call", "reason": "planted stale"}
    plants.append(("stale entry", skips + [stale], "stale entry (listed for"))
    for name, lst, want in plants:
        rc, out = _run(d, allow={"platforms": {PLAT: lst}}, record=None)
        assert rc == 1 and want in out and "SKIP-ALLOWLIST: RED" in out, f"plant {name!r} not RED for its reason:\n{out[-1500:]}"
    other = "macos" if PLAT != "macos" else "linux"
    rc, out = _run(d, allow={"platforms": {other: skips}}, record=None)
    assert rc == 1 and f"no allow-list for platform {PLAT!r}" in out, out
    rc, out = _run(d, allow={"platforms": {PLAT: skips + skips[:1]}}, record=None)
    assert rc == 1 and "duplicate entries" in out, out


def test_skip_allowlist_committed_list_is_well_formed():
    j = json.loads((REPO / "tests" / "pythscribe" / "skip_allowlist.json").read_text(encoding="utf-8"))
    plats = j["platforms"]
    assert PLAT in plats, f"no committed skip list for {PLAT} (measure one FULL pip-gate run here)"
    for plat, lst in plats.items():
        assert plat in ("linux", "windows", "macos"), plat
        keys = [(e["nodeid"], e["when"], e["reason"]) for e in lst]
        assert len(keys) == len(set(keys)), f"duplicate entries for {plat}"
        assert all(e["nodeid"] and e["when"] in ("setup", "call", "teardown", "collect") for e in lst)
