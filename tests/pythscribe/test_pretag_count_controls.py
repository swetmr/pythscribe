"""#518 sweep17: the paired controls of the pretag `layout` (L1) and `smoke` (L5) gates.

Both gates run a pytest file set; before sweep17 their verdict was `rc == 0` alone, so a module whose every test
skipped, or a narrowed collection, read GREEN. scripts/pretag_gate.py::pytest_count_verdict now requires rc 0, at
least the pinned number of PASSED tests, and no skipped / xfailed / xpassed / deselected / errored test.

The controls run REAL pytest over planted probe modules and judge the real output with the shipped verdict:
an all-skip module, a module one test short of the floor, an xfail, a collection error and an empty collection are
each RED for their own reason; the same probe with every test passing is GREEN (the green-before).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import pretag_gate  # noqa: E402

PASSING = "def test_a():\n    assert True\n\ndef test_b():\n    assert True\n\ndef test_c():\n    assert True\n"
PLANTS = {
    # name -> (module text, the reason text the verdict must print)
    "all-skip": ("import pytest\npytestmark = pytest.mark.skip(reason='planted')\n" + PASSING, "'skipped': 3"),
    "one-short": (PASSING.replace("def test_c():\n    assert True\n", ""), "2 passed < the pinned floor 3"),
    "one-skipped": (PASSING + "\ndef test_d():\n    import pytest\n    pytest.skip('planted')\n", "'skipped': 1"),
    "xfail": (PASSING + "\nimport pytest\n@pytest.mark.xfail(reason='planted', strict=False)\n"
              "def test_x():\n    assert False\n", "'xfailed': 1"),
    "empty": ("", "no tests ran"),   # pytest exits 5 -> RED on the exit code
}


def _pytest(tmp: Path, text: str) -> subprocess.CompletedProcess:
    probe = tmp / "test_pretag_probe.py"
    probe.write_text(text, encoding="utf-8")
    return subprocess.run([sys.executable, "-m", "pytest", str(probe), "-q", "-p", "no:cacheprovider",
                           "--rootdir", str(tmp), "-c", str(tmp / "pytest.ini")],
                          capture_output=True, text=True, cwd=str(tmp), timeout=300)


def test_pretag_count_verdict_green_before_and_each_planted_narrowing_is_red(tmp_path):
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    green = _pytest(tmp_path, PASSING)
    assert green.returncode == 0, green.stdout + green.stderr
    assert pretag_gate.pytest_count_verdict(green, "probe", 3) == [], green.stdout
    for name, (text, reason) in PLANTS.items():
        r = _pytest(tmp_path, text)
        red = pretag_gate.pytest_count_verdict(r, "probe", 3)
        assert red, f"{name}: the verdict read GREEN on a narrowed run:\n{r.stdout}"
        assert any(reason in x for x in red), (name, red)


def test_pretag_count_verdict_red_on_nonzero_exit_and_warnings_do_not_count():
    def cp(rc, out):
        return subprocess.CompletedProcess([], rc, out, "")
    assert pretag_gate.pytest_count_verdict(cp(1, "1 failed, 30 passed in 1.0s"), "probe", 31)[0].startswith("probe RED")
    assert pretag_gate.pytest_count_verdict(cp(0, "31 passed, 2 warnings in 1.47s"), "probe", 31) == []
    assert pretag_gate.pytest_count_verdict(cp(0, "31 passed, 1 deselected in 1.0s"), "probe", 31)
    assert "no pytest summary line" in pretag_gate.pytest_count_verdict(cp(0, "(output lost)"), "probe", 31)[0]


def test_pretag_layout_and_smoke_are_wired_through_the_count_verdict():
    """A mutant that reverts either gate to `rc == 0` alone (or drops its floor) is RED here."""
    import inspect
    for fn, floor in ((pretag_gate.gate_layout, "LAYOUT_MIN_PASSED"), (pretag_gate.gate_smoke, "SMOKE_MIN_PASSED")):
        src = inspect.getsource(fn)
        assert "pytest_count_verdict(" in src and floor in src, fn.__name__
        assert "returncode == 0 else" not in src, fn.__name__
    assert pretag_gate.LAYOUT_MIN_PASSED >= 31 and pretag_gate.SMOKE_MIN_PASSED >= 5
