"""scripts/release_machine_units.py: the tests no public host can run have one list and one run that is RED unless each passed."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts/release_machine_units.py"
sys.path.insert(0, str(REPO / "scripts"))
import release_machine_units as M  # noqa: E402

ONE, TWO = "tests/pythscribe/test_u.py::test_one", "tests/pythscribe/test_u.py::test_two[x]"
MODULE = """import os, pytest
def test_one():
    assert os.environ["PYTHS_CRM_GATE"] == os.environ["PYTHSCRIBE_REQUIRE_ORACLE"] == "1"
@pytest.mark.parametrize("p", ["x"])
def test_two(p): pass
def test_not_marked(): pass
"""


def _tree(root: Path, module: str = MODULE, marked=(ONE, TWO), conftest: str = "") -> Path:
    d = root / "tests/pythscribe"
    d.mkdir(parents=True)
    (d / "test_u.py").write_text(module, encoding="utf-8")
    (d / "conftest.py").write_text(conftest, encoding="utf-8")
    rows = [{"nodeid": n, "when": "call", "reason": "no toolchain", M.MARK: True} for n in marked]
    rows += [{"nodeid": "tests/pythscribe/test_u.py::test_not_marked", "when": "call", "reason": "no display"}]
    (root / M.LIST).write_text(json.dumps({"platforms": {"linux": rows}}), encoding="utf-8")
    return root


def _run(tree: Path) -> tuple[int, str]:
    r = subprocess.run([sys.executable, str(SCRIPT), "--tree", str(tree), "--python", sys.executable], capture_output=True,
                       text=True, encoding="utf-8")
    return r.returncode, r.stdout + r.stderr


def test_green_every_marked_test_runs_and_passes_and_no_other(tmp_path):
    rc, out = _run(_tree(tmp_path))
    assert rc == 0 and "RELEASE-MACHINE-UNITS: PASS (2 listed)" in out and "test_not_marked" not in out, out


@pytest.mark.parametrize("change, says", [
    pytest.param({"module": MODULE.replace("def test_two(p): pass", "def test_two(p): pytest.skip('no toolchain')")},
                 f"{TWO}: skipped", id="one skipped"),
    *(pytest.param({"module": MODULE.replace("def test_two(p): pass", f"""def test_two(p, held): pass
@pytest.fixture
def held():
    {"pytest.skip('no toolchain')" if phase == "setup" else "pass"}
    yield
    {"pytest.skip('no toolchain')" if phase == "teardown" else "pass"}
""")}, f"{TWO}: skipped", id=f"one skipped in its {phase}") for phase in ("setup", "teardown")),
    pytest.param({"module": MODULE.replace("def test_two(p): pass", "def test_two(p): assert False")}, f"{TWO}: failed",
                 id="one failed"),
    pytest.param({"module": MODULE.replace("def test_two(p): pass", "@pytest.mark.xfail\ndef test_two(p): assert False")},
                 f"{TWO}: xfailed", id="one expected to fail"),
    pytest.param({"conftest": "def pytest_collection_modifyitems(items):\n    del items[1:]\n"}, f"{TWO}: did not run",
                 id="one dropped from the run"),
    pytest.param({"marked": (ONE, TWO, "tests/pythscribe/test_u.py::test_gone")}, "test_u.py::test_gone: did not run",
                 id="a row added with no such test"),
    pytest.param({"marked": ()}, "marks no row", id="no row marked")])
def test_control_a_marked_test_without_a_pass_is_red(tmp_path, change, says):
    rc, out = _run(_tree(tmp_path, **change))
    assert rc == 1 and "RELEASE-MACHINE-UNITS: RED" in out and says in out, out


def test_control_a_row_added_to_the_list_after_the_run_is_red():
    got = {"selected": [ONE, TWO], "outcomes": {ONE: "passed", TWO: "passed"}}
    assert M.problems([ONE, TWO], got, 0) == []
    assert M.problems([ONE, TWO, "t.py::test_new"], got, 0) == ["t.py::test_new: did not run (deselected, or no such test)"]
    assert M.problems([ONE], got, 0) == [f"{TWO}: ran, but is not on the list"]
    assert M.problems([ONE, TWO], got, 1) == ["pytest exited 1"] and M.problems([ONE], None, 2)


SAYS_RELEASE_MACHINE = re.compile(r"release machine")


def unmarked(rows: list[dict]) -> list[str]:
    """Rows whose skip reason sends the reader to the release machine, and that its run would not know."""
    return [e["nodeid"] for e in rows if SAYS_RELEASE_MACHINE.search(e["reason"]) and e.get(M.MARK) is not True]


def test_the_list_is_the_marked_rows_and_every_row_that_names_the_release_machine_is_marked():
    rows = json.loads((REPO / M.LIST).read_text(encoding="utf-8"))["platforms"]["linux"]
    assert unmarked(rows) == []
    r = subprocess.run([sys.executable, str(SCRIPT), "--list"], capture_output=True, text=True, check=True)
    assert r.stdout.split() == M.listed(REPO) == sorted(e["nodeid"] for e in rows if M.MARK in e) and len(M.listed(REPO)) >= 19
    one = next(e for e in rows if M.MARK in e and "release machine" in e["reason"])
    assert unmarked([{k: v for k, v in one.items() if k != M.MARK}]) == [one["nodeid"]]
