"""Spark Tier-1 control C3: the suite's no-silent-fallback guard reaches the Spark workers.

A generated test that runs a refused kernel through `pythscribe.data.spark` under the default fallback (the CPython
oracle runs inside a Spark Python worker, a grandchild of the test process whose environment is the JVM's) must FAIL
under the suite's real conftest, unless it opts in with `allow_fallback`. Its mutant (`no_forward`: the workers'
fallback lines are not forwarded into the test's guard log) lets the same test PASS: RED as required.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from conftest import gate_import
from m3_common import engine_env  # noqa: F401
from spark_common import require_spark

require_spark()
gate_import("pandas")

from test_e3_r3_findings import GEN_CONFTEST, GUARD_MSG  # noqa: E402 -- the suite's real-guard harness

DATA_ENGINE = Path(__file__).resolve().parent
SUITE = DATA_ENGINE.parent
REPO = SUITE.parents[1]

GEN_TESTS = r'''
import os
import spark_common
from spark_common import spark, sx  # noqa: F401
import spark_kernels as K
from pythscribe.data import spark as PS

# the control's mutant: the workers' lines never reach the guard
if os.environ.get("PYTHSCRIBE_SPARK_GUARD_MUTANT") == "no_forward":
    spark_common.forward = lambda lines: None


def _fall_back(sx):
    df = sx.createDataFrame([(0, "4111"), (1, "x")], "id long, x string")
    got = sorted(PS.map_in_arrow(df, K.uses_re, "x", keep=["id"]).collect(), key=lambda r: r["id"])
    assert [r["r"] for r in got] == [True, False]


def test_worker_falls_back(sx):
    _fall_back(sx)


def test_worker_falls_back_opted_in(sx, allow_fallback):
    _fall_back(sx)
'''


def _run(tmp_path, test_id, mutant=None):
    root = Path(tempfile.mkdtemp(prefix=f"sparkguard_{mutant or 'real'}_", dir=tmp_path))
    (root / "data_engine").mkdir(parents=True)
    (root / "data_engine" / "test_gen.py").write_text(GEN_TESTS, encoding="utf-8")
    (root / "conftest.py").write_text(GEN_CONFTEST.format(suite=str(SUITE), data_engine=str(DATA_ENGINE),
                                                          repo=str(REPO), mutant=None), encoding="utf-8")
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    env = os.environ.copy()
    for k in ("PYTHSCRIBE_TEST_FALLBACK_LOG", "PYTHSCRIBE_TEST_FAULT", "PYTHSCRIBE_TEST_FAULT_KEEP",
              "PYTHSCRIBE_SPARK_GUARD_MUTANT"):
        env.pop(k, None)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO), env.get("PYTHONPATH", "")])
    if mutant:
        env["PYTHSCRIBE_SPARK_GUARD_MUTANT"] = mutant
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-s", "-p", "no:cacheprovider", "-W",
                        "ignore::FutureWarning", "-c", str(root / "pytest.ini"), "--rootdir", str(root),
                        str(root / "data_engine" / "test_gen.py") + "::" + test_id],
                       capture_output=True, text=True, env=env, cwd=str(root), timeout=900)
    return r.returncode, r.stdout + r.stderr


def test_spark_guard_fails_a_test_whose_worker_falls_back(engine_env, tmp_path):
    rc, out = _run(tmp_path, "test_worker_falls_back")
    assert rc != 0 and GUARD_MSG in out and "uses_re" in out, out[-3000:]
    rc, out = _run(tmp_path, "test_worker_falls_back_opted_in")  # the opt-in passes: the guard is not over-firing
    assert rc == 0, out[-3000:]


def test_spark_guard_control_without_forwarding_is_red(engine_env, tmp_path):
    """RED as required: without the forwarding the worker's fallback is invisible and the test PASSES."""
    rc, out = _run(tmp_path, "test_worker_falls_back", mutant="no_forward")
    assert rc == 0 and GUARD_MSG not in out, out[-3000:]
