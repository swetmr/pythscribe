"""The data engine's floor leg: the engine suite on the PyFlink / Databricks floor (CPython 3.12 + pandas 2.2.3 +
pyarrow 20.0.0 + numpy 2.1.3), run from the main pip suite in the venv `scripts/pip_suite_gate.sh` builds
(`$VENV/floor`, exported as PYTHSCRIBE_FLOOR_PYTHON; REQUIRED under PYTHSCRIBE_REQUIRE_ORACLE).

What the leg runs and THE verdict are `floor_leg.py`'s (shared with the gate): every test module of this directory
minus `NOT_ON_THE_FLOOR`, in a child pytest on the floor interpreter that writes its own results file; the verdict
re-probes every pin and re-collects the floor set independently, and requires every node of that set to have run and
passed (or be a pinned xfail), every SPOT among them, and the child to have collected exactly that set.

The runner below is not the only judge: the pip suite's session ends with the same check
(`tests/pythscribe/conftest.py` -> `floor_leg.session_guard`), REQUIRED in the gate's FULL run, so a runner that was
skipped, emptied, deselected, or ran zero or fewer tests turns the pip gate's pytest body RED whatever it reported.

Paired controls: `judge` over planted reports (wrong pins, a wrong interpreter, a nonzero exit, a failed / skipped /
missing SPOT, a failure elsewhere, only the SPOTs run, an empty floor set, a child that collected another set) is RED
on each; the pip gate's pytest body, executed with the real runner skipped / emptied / running zero tests / leaving
every non-SPOT node out, or not collected at all, is RED, and GREEN on a complete run's results; release.sh's real
Phase 6 line around it is RED on the same plants and GREEN on the complete one. The SPOT's own mutant (`pandas_floor_unsupported`) is the in-child control
`test_control_the_floor_spot_is_red_when_the_floor_range_is_dropped`.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _dev_tree import dev_only
from conftest import gate

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import floor_leg as F  # noqa: E402  (THE floor leg authority)

REPO = F.REPO
RUNNER = "test_the_data_engine_suite_on_the_floor"


def _floor_python() -> str:
    py = os.environ.get(F.FLOOR_ENV)
    gate(bool(py) and Path(py).is_file(), f"{F.FLOOR_ENV} (the floor leg venv scripts/pip_suite_gate.sh builds) is "
                                          "required for the floor leg")
    return py


def test_the_data_engine_suite_on_the_floor(tmp_path):
    py = _floor_python()
    want = F.pins()
    versions = F.probe(py, sorted(want))
    pre = [b for b in F.judge(versions, want, 0, {n: "passed" for n in F.FLOOR_SPOTS}, F.FLOOR_SPOTS)]
    assert pre == [], pre  # the pins first: never run the leg on an interpreter that is not the floor
    results = Path(os.environ.get(F.RESULTS_ENV) or tmp_path / "floor-results.json")
    results.unlink(missing_ok=True)
    rc, out = F.run_child(py, results)
    verdict = F.check(py, results, tmp_path)
    data = json.loads(results.read_text(encoding="utf-8")) if results.is_file() else {"results": {}}
    print(f"[floor leg] CPython {versions['python']}, " + ", ".join(f"{k} {v}" for k, v in sorted(versions["dists"].items()))
          + f": {sum(k == 'passed' for k in data['results'].values())}/{len(data['results'])} passed")
    assert verdict == [], "\n".join(verdict[:60]) + "\n" + "\n".join(out.splitlines()[-40:])


# --------------------------------------------------------------------------------------------- paired controls
@pytest.mark.parametrize("name", ["PYTHSCRIBE_NO_JIT", "PYTHSCRIBE_TEST_FALLBACK_LOG"])
def test_the_child_does_not_inherit_the_callers_per_test_environment(tmp_path, monkeypatch, name):
    """Both are set for THIS test by the suite's own fixtures. In the child they would reach its module fixtures: the
    handler probe would run with the compiler off, and allowed fallbacks would be charged to the caller. The names are
    written out here, not read from floor_leg, so one that leaves its list is RED."""
    assert os.environ.get(name)
    assert name not in F.child_env(tmp_path / "r.json")
    monkeypatch.setattr(F, "CALLER_TEST_ENV", tuple(n for n in F.CALLER_TEST_ENV if n != name))      # CONTROL
    assert name in F.child_env(tmp_path / "r.json")


GOOD_VERSIONS = {"python": "3.12.14", "dists": dict(F.pins())}
OTHER = F.DE + "test_m2_cdata.py::test_x"
GOOD_EXPECTED = [*F.FLOOR_SPOTS, OTHER]
GOOD_REPORT = {n: "passed" for n in GOOD_EXPECTED}


def _planted():
    spot = F.FLOOR_SPOTS[0]
    E = GOOD_EXPECTED
    return {
        "pandas_3": ({**GOOD_VERSIONS, "dists": {**GOOD_VERSIONS["dists"], "pandas": "3.0.6"}}, 0, GOOD_REPORT, E, None),
        "pyarrow_26": ({**GOOD_VERSIONS, "dists": {**GOOD_VERSIONS["dists"], "pyarrow": "26.0.1"}}, 0, GOOD_REPORT, E,
                       None),
        "numpy_missing": ({**GOOD_VERSIONS, "dists": {k: v for k, v in GOOD_VERSIONS["dists"].items() if k != "numpy"}},
                          0, GOOD_REPORT, E, None),
        "python_3_14": ({**GOOD_VERSIONS, "python": "3.14.7"}, 0, GOOD_REPORT, E, None),
        "exit_nonzero": (GOOD_VERSIONS, 1, GOOD_REPORT, E, None),
        "spot_failed": (GOOD_VERSIONS, 0, {**GOOD_REPORT, spot: "failed"}, E, None),
        "spot_skipped": (GOOD_VERSIONS, 0, {**GOOD_REPORT, spot: "skipped"}, E, None),
        "spot_missing": (GOOD_VERSIONS, 0, {k: v for k, v in GOOD_REPORT.items() if k != spot}, E, None),
        "other_failed": (GOOD_VERSIONS, 0, {**GOOD_REPORT, OTHER: "failed"}, E, None),
        "other_skipped": (GOOD_VERSIONS, 0, {**GOOD_REPORT, OTHER: "skipped"}, E, None),
        "spot_xfailed": (GOOD_VERSIONS, 0, {**GOOD_REPORT, spot: "xfailed"}, E, None),
        "empty_report": (GOOD_VERSIONS, 0, {}, E, None),
        # the shrink bypass: only the SPOTs ran, every other floor test is absent
        "only_the_spots_ran": (GOOD_VERSIONS, 0, {n: "passed" for n in F.FLOOR_SPOTS}, E, None),
        "expected_set_empty": (GOOD_VERSIONS, 0, GOOD_REPORT, [], None),
        "spot_not_in_the_floor_set": (GOOD_VERSIONS, 0, GOOD_REPORT, [OTHER], None),
        "child_collected_another_set": (GOOD_VERSIONS, 0, GOOD_REPORT, E, list(F.FLOOR_SPOTS)),
    }


def test_floor_leg_judge_is_green_on_a_clean_report():
    assert F.judge(GOOD_VERSIONS, F.pins(), 0, GOOD_REPORT, GOOD_EXPECTED, GOOD_EXPECTED) == []
    # a pinned xfail elsewhere is the suite's own ratchet row, never a SPOT
    assert F.judge(GOOD_VERSIONS, F.pins(), 0, {**GOOD_REPORT, OTHER: "xfailed"}, GOOD_EXPECTED) == []


@pytest.mark.parametrize("fault", sorted(_planted()))
def test_control_the_floor_leg_judge_is_red_on_each_planted_fault(fault):
    versions, rc, report, expected, collected = _planted()[fault]
    assert F.judge(versions, F.pins(), rc, report, expected, collected) != []


def test_the_results_plugin_reads_each_outcome():
    ph = lambda *p: list(p)  # noqa: E731
    assert F.outcome_of(ph(("setup", "passed", False), ("call", "passed", False), ("teardown", "passed", False))) == "passed"
    assert F.outcome_of(ph(("setup", "passed", False), ("call", "failed", False))) == "failed"
    assert F.outcome_of(ph(("setup", "failed", False))) == "error"
    assert F.outcome_of(ph(("setup", "passed", False), ("call", "passed", False), ("teardown", "failed", False))) == "error"
    assert F.outcome_of(ph(("setup", "skipped", False))) == "skipped"
    assert F.outcome_of(ph(("setup", "passed", False), ("call", "skipped", False))) == "skipped"
    assert F.outcome_of(ph(("setup", "passed", False), ("call", "skipped", True))) == "xfailed"
    assert F.outcome_of(ph(("setup", "passed", False))) == "error"  # a node that never reached its call did not pass


def test_floor_leg_runs_every_module_but_the_named_ones():
    mods = F.floor_modules()
    assert all(F.DE + m in mods for m in ("test_floor_pandas22.py", "test_relprep1_version_route.py",
                                          "test_floor_missing_kind.py"))
    assert all(reason.strip() for reason in F.NOT_ON_THE_FLOOR.values())
    for key in F.NOT_ON_THE_FLOOR:  # a node exclusion names a test its module defines, in a module the leg runs
        if "::" in key:
            mod, test = key.split("::", 1)
            assert F.DE + mod in mods, f"{key}: its module is excluded whole already"
            assert test.split("[")[0] in defined_tests(mod), f"{key}: no such test in {mod} (a stale exclusion)"
    # a parametrization exclusion names a node its module collects (here: the ids do not depend on the pandas version)
    cells = sorted({k.split("::")[0] for k in F.NOT_ON_THE_FLOOR if "[" in k})
    assert F.stale_cells(collected_nodes(cells)) == []
    # the floor sweeps and the version route are never excluded, whole or in part
    assert not [k for k in F.NOT_ON_THE_FLOOR
                if k.startswith(("test_floor_pandas22.py", "test_relprep1_version_route", "test_floor_missing_kind"))]
    assert all(s.split("::")[0] in mods for s in F.FLOOR_SPOTS)
    assert set(F.pins()) >= {"pandas", "pyarrow", "numpy"} and F.pins()["pandas"].startswith("2.2.")


def defined_tests(module: str) -> set[str]:
    import ast

    tree = ast.parse((HERE / module).read_text(encoding="utf-8"))
    return {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def collected_nodes(modules: list[str]) -> list[str]:
    """The node ids pytest collects from `modules` (of this directory) on this interpreter, nothing deselected."""
    assert modules
    env = {k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"}
    env["PYTHONPATH"] = os.pathsep.join([str(REPO), str(HERE)])
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
                        *[F.DE + m for m in modules]], cwd=str(REPO), env=env, capture_output=True, text=True,
                       timeout=600)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    return [ln.strip() for ln in r.stdout.splitlines() if ln.startswith(F.DE) and "::" in ln]


def test_the_leg_excludes_exactly_the_named_nodes():
    """`excluded` is exact (pytest's own `--deselect` is a prefix match): a function key drops that function's nodes
    and every parametrization of it, never a sibling whose name it starts; a parametrization key drops that one node."""
    fn = "test_e3_fallback_contract.py::test_e3fb_fallback_report"
    cell = "test_e3_identity.py::test_kv_compiler_identity_distinguishes_replacements[in_place-projection_refusal]"
    assert fn in F.NOT_ON_THE_FLOOR and cell in F.NOT_ON_THE_FLOOR
    assert F.excluded(F.DE + fn)
    assert not F.excluded(F.DE + fn + "_imports_nothing")  # the sibling a prefix would drop
    assert F.excluded(F.DE + cell)
    assert not F.excluded(F.DE + cell.replace("in_place-projection_refusal", "in_place-module"))
    assert F.excluded(F.DE + "test_floor_leg.py::test_floor_leg_runs_every_module_but_the_named_ones")  # whole module
    assert not F.excluded(F.DE + "test_floor_pandas22.py::test_floor_arrow_strings_equal_the_oracle")


def test_control_a_stale_parametrization_key_is_red():
    """The paired control of the stale-key check: a key naming no collected node is reported, a real one is not."""
    real = "test_e3_identity.py::test_kv_compiler_identity_distinguishes_replacements[in_place-projection_refusal]"
    collected = [F.DE + real]
    stale = "test_e3_identity.py::test_kv_compiler_identity_distinguishes_replacements[no_such-cell]"
    saved = dict(F.NOT_ON_THE_FLOOR)
    try:
        F.NOT_ON_THE_FLOOR.clear()
        F.NOT_ON_THE_FLOOR.update({real: "r", stale: "r"})
        assert F.stale_cells(collected) == [stale]
    finally:
        F.NOT_ON_THE_FLOOR.clear()
        F.NOT_ON_THE_FLOOR.update(saved)


def test_the_gate_builds_the_leg_from_the_pinned_interpreter():
    """pip_suite_gate.sh spells the pinned 3.12's path literally (the registry resolves a command by its name): it must
    be exactly `provision_oracles.cpython_exe`'s layout on POSIX and on Windows, and the leg installs this file."""
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import provision_oracles as P
    finally:
        sys.path.pop(0)
    text = (REPO / "scripts" / "pip_suite_gate.sh").read_text(encoding="utf-8")
    root = Path("$VENV/oracles")
    for key in ("linux-x86_64", "windows-x86_64"):
        assert f'"{P.cpython_exe(root, F.FLOOR_MINOR, key).as_posix()}"' in text, key
    assert "tests/pythscribe/data_engine/floor_requirements.txt" in text and F.FLOOR_ENV in text
    assert P.CPYTHON_PINS[F.FLOOR_MINOR].startswith(F.FLOOR_MINOR + ".")


# --------------------------------- the session guard, executed on the real runner's sabotage (pip gate + release)
def _trailer() -> str:
    text = (REPO / "scripts/pip_suite_gate.sh").read_text(encoding="utf-8")
    assert "export PYTHSCRIBE_FLOOR_REQUIRED=1" in text and "export PYTHSCRIBE_FLOOR_RESULTS=" in text
    return text[text.index("# PIP-GATE-TRAILER-BEGIN"):text.index("# PIP-GATE-TRAILER-END")]


# Each plant is the reviewer's: the runner's body replaced (by a plugin that swaps the collected function object, the
# same as editing its source) with a `pytest.skip`, with nothing, with a child that runs no test, or with one that
# leaves results missing every non-SPOT node; `complete` (a complete run's results) is the pair's GREEN half.
PLANTS = {
    "skipped": "def body(tmp_path):\n    pytest.skip('floor leg disabled')\n",
    "emptied": "def body(tmp_path):\n    return\n",
    "zero_tests": ("def body(tmp_path):\n    import os\n    from pathlib import Path\n    import floor_leg as F\n"
                   "    F.run_child(os.environ[F.FLOOR_ENV], Path(os.environ[F.RESULTS_ENV]), '-k', 'no_such_floor_test')\n"),
    "shrunk": ("def body(tmp_path):\n    import os, shutil\n"
               "    shutil.copy(os.environ['FLOOR_PLANT_SOURCE'], os.environ['PYTHSCRIBE_FLOOR_RESULTS'])\n"),
    "complete": ("def body(tmp_path):\n    import os, shutil\n"
                 "    shutil.copy(os.environ['FLOOR_PLANT_SOURCE'], os.environ['PYTHSCRIBE_FLOOR_RESULTS'])\n"),
}
RED_PLANTS = ("skipped", "emptied", "zero_tests", "shrunk")


def _complete_results(py: str, tmp: Path, drop_non_spots: bool = False) -> Path:
    """A results file exactly as a complete floor run writes it (every node of the independently collected set passed),
    or with every non-SPOT node absent (the shrink plant)."""
    expected = F.expected_nodes(py, tmp)
    report = {n: "passed" for n in expected if not drop_non_spots or n in F.FLOOR_SPOTS}
    f = tmp / ("shrunk-src.json" if drop_non_spots else "complete-src.json")
    f.write_text(json.dumps({"exitstatus": 0, "collected": expected, "results": report}), encoding="utf-8")
    return f


def _plant_env(plant: str, py: str, results: Path, tmp: Path, args: list | None = None) -> tuple[list, dict]:
    """The pip gate's pytest body (FULL: PYTHSCRIBE_FLOOR_REQUIRED=1) over the runner with the plant applied."""
    plug = tmp / f"plant_{plant}"
    plug.mkdir(exist_ok=True)
    (plug / "floor_plant.py").write_text(
        "import pytest\n" + PLANTS[plant] + "\n\ndef pytest_collection_modifyitems(items):\n"
        "    for it in items:\n"
        f"        if it.name == {RUNNER!r}:\n            it.obj = body\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_ADDOPTS",)}
    env.update({F.FLOOR_ENV: py, F.RESULTS_ENV: str(results), F.REQUIRED_ENV: "1",
                "PYTHONPATH": os.pathsep.join([str(plug), str(HERE), str(REPO)])})
    if plant in ("shrunk", "complete"):
        env["FLOOR_PLANT_SOURCE"] = str(_complete_results(py, tmp, drop_non_spots=plant == "shrunk"))
    cmd = [sys.executable, "-m", "pytest", "-q", "-ra", "-p", "no:cacheprovider", "-p", "floor_plant",
           *(args or [f"{F.DE}test_floor_leg.py::{RUNNER}"])]
    return cmd, env


def run_pip_body(plant: str, py: str, tmp: Path, args: list | None = None) -> subprocess.CompletedProcess:
    results = tmp / f"{plant}-{len(args or [])}.json"
    results.unlink(missing_ok=True)
    cmd, env = _plant_env(plant, py, results, tmp, args)
    return subprocess.run(cmd, cwd=str(REPO), env=env, capture_output=True, text=True, timeout=900)


@dev_only("scripts/release.sh")
def run_release_phase6(plant: str, py: str, tmp: Path) -> subprocess.CompletedProcess:
    """release.sh's REAL Phase 6 pip-suite line around a pip_suite_gate.sh that runs the planted pytest body and the
    real trailer (`gate` runs its command; `die` exits 1 as release.sh's does)."""
    bash = shutil.which("bash")
    gate(bool(bash), "bash is required to execute release.sh's Phase 6 line")
    rel = (REPO / "scripts/release.sh").read_text(encoding="utf-8")
    lines = [ln.strip() for ln in rel.splitlines() if "scripts/pip_suite_gate.sh" in ln and ln.strip().startswith("gate ")]
    assert lines == ["gate pip-suite bash scripts/pip_suite_gate.sh || exit 1"], lines
    results = tmp / f"release-{plant}.json"
    results.unlink(missing_ok=True)
    cmd, env = _plant_env(plant, py, results, tmp)
    stub = tmp / f"stub-{plant}"
    (stub / "scripts").mkdir(parents=True, exist_ok=True)
    log = tmp / f"pip-{plant}.log"
    q = lambda a: "'" + str(a).replace("'", "'\\''") + "'"  # noqa: E731
    (stub / "scripts/pip_suite_gate.sh").write_text(
        f'set -euo pipefail\ncd {q(REPO)}\nPIP_GATE_MODE=FULL\nPIP_GATE_LOG={q(log)}\nset +e\n'
        + " ".join(q(c) for c in cmd) + f' 2>&1 | tee {q(log)}\nPYTEST_RC=${{PIPESTATUS[0]}}\nset -e\n'
        + _trailer() + 'exit "$PYTEST_RC"\n', encoding="utf-8")
    script = ('gate() { shift; "$@"; }\ndie() { echo "RELEASE-DIE: $*" >&2; exit 1; }\n'
              f'cd {q(stub)}\n(\n  {lines[0]}\n) || die "Phase 6"\necho RELEASE-PHASE6-OK\n')
    return subprocess.run([bash, "-c", script], env=env, capture_output=True, text=True, timeout=900)


def test_control_the_pip_body_is_red_when_the_runner_is_skipped_emptied_shrunk_or_runs_zero_tests(tmp_path):
    py = _floor_python()
    r = run_pip_body("complete", py, tmp_path)
    assert r.returncode == 0 and "FLOOR-LEG: GREEN" in r.stdout, r.stdout[-3000:] + r.stderr[-2000:]  # GREEN half
    for plant in RED_PLANTS:
        r = run_pip_body(plant, py, tmp_path)
        assert r.returncode != 0 and "FLOOR-LEG: RED" in r.stdout, (plant, r.stdout[-3000:] + r.stderr[-2000:])
    # the runner not collected at all (deselected / deleted) in a FULL session over the directory: RED as well
    r = run_pip_body("complete", py, tmp_path, args=[F.DE, "-k", "test_floor_leg_judge_is_green_on_a_clean_report"])
    assert r.returncode != 0 and "no floor results" in r.stdout, r.stdout[-3000:]
    # a test's own pytest child over one file, with the gate's environment, does not owe the leg
    r = run_pip_body("complete", py, tmp_path, args=[F.DE + "test_floor_leg.py", "-k", "judge_is_green"])
    assert r.returncode == 0 and "FLOOR-LEG" not in r.stdout, r.stdout[-3000:]


@dev_only("scripts/release.sh")
def test_control_release_phase6_is_red_on_the_same_plants(tmp_path):
    py = _floor_python()
    r = run_release_phase6("complete", py, tmp_path)
    assert r.returncode == 0 and "RELEASE-PHASE6-OK" in r.stdout and "PIP-GATE: FULL PASS" in r.stdout, \
        r.stdout[-3000:] + r.stderr[-2000:]
    for plant in RED_PLANTS:
        r = run_release_phase6(plant, py, tmp_path)
        assert r.returncode == 1 and "RELEASE-DIE: Phase 6" in r.stderr and "RELEASE-PHASE6-OK" not in r.stdout \
            and "PIP-GATE: FULL FAIL" in r.stdout, (plant, r.stdout[-3000:] + r.stderr[-2000:])
