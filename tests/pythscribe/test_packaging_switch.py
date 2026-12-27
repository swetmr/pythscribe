"""#518: the packaging switch has ONE reader (tests/pythscribe/_packaging_switch.py), and its paired controls.

  * the scan: the variable's name occurs in no other file under tests/ (except the gate-refusal tests); a planted
    reader in a copy is RED;
  * the authority's verdicts, through a real pytest run of a probe test: off when unset / "" / "0"; a SKIP when set
    (any other value, the release rule); a FAILURE under PYTHSCRIBE_REQUIRE_ORACLE=1.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from conftest import REPO

ENV = "PYTHSCRIBE_SKIP_PACKAGING"
# files allowed to spell the name: the authority, this test, and the pip-gate refusal tests (they set it to prove the
# FULL gate refuses it)
ALLOWED = {"tests/pythscribe/_packaging_switch.py", "tests/pythscribe/test_packaging_switch.py",
           "tests/pythscribe/test_gate_registry.py"}


def readers(root: Path) -> set[str]:
    out = set()
    for p in (root / "tests").rglob("*.py"):
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if ENV in text:
            out.add(p.relative_to(root).as_posix())
    return out


def test_packaging_switch_has_one_reader():
    extra = readers(REPO) - ALLOWED
    assert not extra, f"{ENV} is read outside its one authority (route it through _packaging_switch.py): {sorted(extra)}"
    assert "tests/pythscribe/_packaging_switch.py" in readers(REPO), "the authority itself is gone -- the scan is vacuous"


def test_packaging_switch_control_planted_reader_is_red(tmp_path):
    (tmp_path / "tests" / "pythscribe").mkdir(parents=True)
    shutil.copy2(REPO / "tests/pythscribe/_packaging_switch.py", tmp_path / "tests/pythscribe/_packaging_switch.py")
    assert readers(tmp_path) - ALLOWED == set()
    (tmp_path / "tests" / "pythscribe" / "test_planted.py").write_text(
        f"import os\nSKIP = os.environ.get({ENV!r}) == '1'\n", encoding="utf-8")
    assert readers(tmp_path) - ALLOWED == {"tests/pythscribe/test_planted.py"}


PROBE = '''
from _packaging_switch import skip_packaging_if_requested
def test_probe():
    skip_packaging_if_requested()
'''


def _probe(tmp_path: Path, env_over: dict) -> str:
    # the probe runs under the REAL tests/pythscribe conftest (an explicit file path; not test_*-named, so the suite
    # itself never collects it), and is removed afterwards
    probe = REPO / "tests" / "pythscribe" / f"_switch_probe_{os.getpid()}_{abs(hash(str(tmp_path))) % 10**8}.py"
    probe.write_text(PROBE, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in (ENV, "PYTHSCRIBE_REQUIRE_ORACLE", "PYTHSCRIBE_FLOOR_REQUIRED",
                                                            "PYTHSCRIBE_SKIP_ALLOWLIST", "PYTHSCRIBE_SKIP_RECORD",
                                                            "PYTEST_ADDOPTS")}
    env.update(env_over)
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rs", str(probe)],
                           cwd=str(REPO), env=env, capture_output=True, text=True, timeout=600)
    finally:
        probe.unlink(missing_ok=True)
    out = r.stdout + r.stderr
    if "1 passed" in out:
        return "passed"
    if "1 skipped" in out:
        return "skipped"
    if "1 failed" in out and "a required run cannot skip the packaging gates" in out:
        return "failed-required"
    return "other:\n" + out[-1500:]


def test_packaging_switch_verdicts_follow_the_release_rule(tmp_path):
    cells = [({}, "passed"), ({ENV: ""}, "passed"), ({ENV: "0"}, "passed"),
             ({ENV: "1"}, "skipped"), ({ENV: "yes"}, "skipped"),
             ({ENV: "1", "PYTHSCRIBE_REQUIRE_ORACLE": "1"}, "failed-required"),
             ({"PYTHSCRIBE_REQUIRE_ORACLE": "1"}, "passed")]
    got = [(env, _probe(tmp_path, env)) for env, _ in cells]
    bad = [(env, want, g) for (env, want), (_, g) in zip(cells, got) if g != want]
    assert not bad, f"packaging switch verdicts differ from the release rule: {bad}"
