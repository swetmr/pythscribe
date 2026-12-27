"""No gate-run Python file launches CPython through the Windows `py` launcher unconditionally.

`verification/exc_propagation_edge_sweep.py` spawned its oracle as `["py", "-3.14", ...]` (three places): on Linux
there is no `py`, so the release gate's binding leg died with `FileNotFoundError: 'py'`. The oracle is now the
interpreter the gate runs the file with (`sys.executable`). This test covers the class: in `scripts/`, `verification/`
and `tests/`, a list starting with `"py", "-3.<n>"` passed straight to a call (`run([...`, `sh([...`) is a finding
unless the same line chooses it by platform (`win32` / `os.name`). A test that looks the launcher up on PATH is a finding
too, unless it is one of the files that use it as one more interpreter when it is there: `gate(shutil.which("py"))` asks a
Linux host for a Windows program. A required oracle comes from `conftest.oracle_314`. Paired controls: a planted launcher
and a planted lookup are found; the platform-conditional twin and a value compared in an assertion are not.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from conftest import REPO

LAUNCH = re.compile(r"\(\s*\[\s*[\"']py[\"']\s*,\s*[\"']-3\.\d+[\"']")
CONDITIONAL = re.compile(r"win32|os\.name")
LOOKUP = re.compile(r"which\(\s*[\"']py[\"']\s*\)")
OPTIONAL = {  # these run without the launcher: it only adds an interpreter to the ones they try
    "tests/pythscribe/data_engine/test_a4e_no_pyarrow.py", "tests/pythscribe/data_engine/test_m3_no_pyarrow.py",
    "tests/pythscribe/data_engine/test_m4_fresh_venv.py", "tests/pythscribe/strings/_a4legs.py",
    "tests/pythscribe/unicode/_oracle.py",
}
ROOTS = ("scripts", "verification", "tests")


def findings(files: list[Path], root: Path = REPO) -> list[str]:
    out = []
    for f in files:
        rel = f.relative_to(root).as_posix()
        for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            code = line.split("#", 1)[0]
            if not CONDITIONAL.search(code) and (LAUNCH.search(code) or (LOOKUP.search(code) and rel not in OPTIONAL)):
                out.append(f"{rel}:{n}: {line.strip()[:120]}")
    return out


def tracked_python() -> list[Path]:
    r = subprocess.run(["git", "ls-files", "--", *(f"{d}/*.py" for d in ROOTS)], cwd=REPO, capture_output=True,
                       text=True, encoding="utf-8", check=True)
    return [REPO / p for p in r.stdout.split() if Path(p).name != Path(__file__).name]


def test_no_gate_run_file_launches_py_unconditionally():
    files = tracked_python()
    assert any(f.name == "exc_propagation_edge_sweep.py" for f in files)  # the file this came from is scanned
    bad = findings(files)
    assert bad == [], "launch CPython through the interpreter the gate names (sys.executable, conftest.oracle_314), not `py`:\n" + "\n".join(bad)


def test_control_a_planted_launcher_is_found_and_its_conditional_twin_is_not(tmp_path):
    f = tmp_path / "planted.py"
    f.write_text('r = sh(["py", "-3.14", "-I", "x.py"])\n'
                 'cmd = (["py", "-3.14"] if sys.platform == "win32" else ["python"])\n'
                 'assert gr._oracle() == ["py", "-3.14"]\n'
                 'py = shutil.which("py")\n', encoding="utf-8")
    assert findings([f], tmp_path) == ['planted.py:1: r = sh(["py", "-3.14", "-I", "x.py"])',
                                       'planted.py:4: py = shutil.which("py")']


def test_the_optional_users_are_real():
    """A listed file that no longer looks the launcher up is a stale exemption."""
    assert [f for f in sorted(OPTIONAL) if not LOOKUP.search((REPO / f).read_text(encoding="utf-8"))] == []
