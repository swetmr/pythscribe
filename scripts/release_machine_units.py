#!/usr/bin/env python3
"""Run the tests that only the release machine can run.

    python scripts/release_machine_units.py [--python <venv python>]     exit 0 only if every one ran and passed
    python scripts/release_machine_units.py --list                       print their node ids

Some tests need a toolchain or an input that no public host has. The pip gate on Linux skips them, each by a row of
tests/pythscribe/skip_allowlist.json; the rows marked `"release_machine": true` are the one list of the tests that then
run here, and nowhere else. A skip in any phase (setup, call or teardown), a deselected test, an id that no longer exists, a test that is not on the list and a
nonzero exit are RED: a listed test without a result here has no result anywhere.

They run with the settings under which a missing toolchain or input is a failure and not a skip: PYTHS_CRM_GATE=1,
PYTHSCRIBE_REQUIRE_ORACLE=1 and the compiler at target/release (PYTHSCRIBE_PYTHS).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIST = "tests/pythscribe/skip_allowlist.json"
MARK = "release_machine"


def listed(tree: Path) -> list[str]:
    """The node ids of the marked rows; a marked row on any platform's list counts once."""
    plats = json.loads((tree / LIST).read_text(encoding="utf-8"))["platforms"]
    return sorted({e["nodeid"] for rows in plats.values() for e in rows if e.get(MARK) is True})


def problems(want: list[str], got: dict | None, rc: int | None) -> list[str]:
    """`got`: what the plugin of scripts/pip_shard_run.py wrote, {selected, outcomes}; None when the run wrote nothing."""
    if not want:
        return [f"{LIST} marks no row `{MARK}`: nothing would run"]
    if got is None:
        return [f"pytest wrote no result (exit {rc})"]
    selected, outcomes = set(got.get("selected") or []), got.get("outcomes") or {}
    out = [f"{u}: did not run (deselected, or no such test)" for u in want if u not in selected]
    out += [f"{u}: {outcomes.get(u, 'no outcome')}" for u in want if u in selected and outcomes.get(u) != "passed"]
    out += [f"{u}: ran, but is not on the list" for u in sorted(selected - set(want))]
    return out + ([f"pytest exited {rc}"] if rc != 0 else [])


def default_python(tree: Path) -> str:
    """The pip gate's own venv where it exists (scripts/pip_suite_gate.sh), else this interpreter."""
    venv = Path(os.environ.get("PIP_GATE_VENV") or tree.parent / f".pipgate-venv-{tree.name}")
    return next((str(p) for p in (venv / "Scripts/python.exe", venv / "bin/python") if p.is_file()), sys.executable)


def environment(tree: Path, out: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTEST_ADDOPTS", "PYTHSCRIBE_SKIP_ALLOWLIST", "PYTHSCRIBE_SKIP_RECORD") and not k.startswith("PIP_SHARD_")}
    env.setdefault("PYTHSCRIBE_PYTHS", str(tree / "target/release" / ("pyths.exe" if os.name == "nt" else "pyths")))
    env.update(PYTHS_CRM_GATE="1", PYTHSCRIBE_REQUIRE_ORACLE="1", PIP_SHARD_OUT=str(out),
               PYTHONPATH=os.pathsep.join([str(HERE)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])))
    return env


def run(tree: Path, python: str | None = None) -> list[str]:
    want = listed(tree)
    if not want:
        return problems(want, None, None)
    with tempfile.TemporaryDirectory(prefix="release-units-", ignore_cleanup_errors=True) as d:
        out = Path(d) / "result.json"
        rc = subprocess.run([python or default_python(tree), "-X", "utf8", "-m", "pytest", *want, "-v", "-ra",
                             "-p", "no:cacheprovider", "-p", "pip_shard_run", "--basetemp", str(Path(d) / "tmp")],
                            cwd=tree, env=environment(tree, out)).returncode
        got = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else None
    return problems(want, got, rc)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False, add_help=False)
    ap.add_argument("--tree", type=Path, default=HERE.parent)
    ap.add_argument("--python", help="the interpreter with the tests' packages (default: the pip gate's venv)")
    ap.add_argument("--list", action="store_true", help="print the node ids and run nothing")
    a = ap.parse_args(argv)
    tree = a.tree.resolve()
    want = listed(tree)
    if a.list:
        print("\n".join(want))
        return 0 if want else 1
    bad = run(tree, a.python)
    for b in bad:
        print(f"RELEASE-MACHINE-UNITS: RED {b}")
    print(f"RELEASE-MACHINE-UNITS: {'FAIL' if bad else 'PASS'} ({len(want)} listed)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
