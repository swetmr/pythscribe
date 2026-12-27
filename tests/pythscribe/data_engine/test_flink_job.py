"""The PyFlink entry in a LOCAL Flink job (PyFlink `TableEnvironment`, batch mode, parallelism 1, a JVM).

The job runs in a CHILD interpreter that has PyFlink (`PYTHSCRIBE_FLINK_PYTHON`, default this interpreter; PyFlink
2.3 installs on CPython <= 3.12 only), under the capped spawner, driven by `flink_job.py`. Each run is a fresh child:
the JVM gateway hands its environment to the Python workers, so the fallback log, the engine cache and a test fault
reach every worker.

* every generated cell (`flink_job.cells`) of the engine UDF equals the plain PyFlink UDF row by row (type, repr, the
  sign of zero and NaN, None vs NaN), with `fallback="raise"` (a fallback fails the job) and no fallback logged;
* the WORKERS compiled the engine modules (the worker cache holds them: a run that never compiles is RED);
* the refused kinds (string, decimal, timestamp, two columns into the vectorised form) are equal to the plain UDF
  and each is refused loudly with its reason (read from the cross-process fallback log);
* a raising row fails the engine job with the plain job's own exception (class and message).

The tests are skipped without PyFlink + a JDK, unless `PYTHSCRIBE_REQUIRE_FLINK=1`: then a missing leg FAILS (the
Flink leg cannot pass by skipping)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from m3_common import REPO, engine_child_env, engine_env, release_pyths  # noqa: F401

HERE = Path(__file__).resolve().parent
DRIVER = HERE / "flink_job.py"
REQUIRE_ENV = "PYTHSCRIBE_REQUIRE_FLINK"
PYTHON_ENV = "PYTHSCRIBE_FLINK_PYTHON"
MEM = 6 << 30  # per process (RLIMIT_DATA): the JVM's heap and the Python worker


def flink_python() -> str | None:
    """The interpreter of the Flink leg, or None when it cannot run a Flink job (no PyFlink, or no JDK)."""
    exe = os.environ.get(PYTHON_ENV) or sys.executable
    if shutil.which("java") is None and not os.environ.get("JAVA_HOME"):
        return None
    try:
        rc = subprocess.run([exe, "-c", "import pyflink.table, pandas, pyarrow"], capture_output=True, timeout=120).returncode
    except (OSError, subprocess.TimeoutExpired):
        return None
    return exe if rc == 0 else None


def require_flink() -> str:
    exe = flink_python()
    if exe is None:
        why = f"no PyFlink + JDK leg ({PYTHON_ENV}={os.environ.get(PYTHON_ENV)!r}, java={shutil.which('java')!r})"
        if os.environ.get(REQUIRE_ENV, "").strip() not in ("", "0"):
            pytest.fail(f"{REQUIRE_ENV}=1 but {why}", pytrace=False)
        pytest.skip(why)
    return exe


def run_job(mode: str, tmp_path: Path, *extra: str, fault: str | None = None, timeout: int = 900) -> dict:
    sys.path.insert(0, str(REPO / "tests" / "conformance"))
    import spawn

    exe = require_flink()
    worker_cache = tmp_path / "worker_cache"
    kw = {"PYTHSCRIBE_PYTHS": str(release_pyths()), "FLINK_WORKER_CACHE": str(worker_cache)}
    if fault:
        kw["PYTHSCRIBE_TEST_FAULT"] = fault
    env = engine_child_env(base=os.environ.copy(), **kw)
    rc, out, err = spawn.run_capped([exe, str(DRIVER), mode, *extra], cwd=str(HERE), env=env, timeout=timeout,
                                    limit=MEM)
    lines = [ln for ln in out.splitlines() if ln.startswith("FLINK_JOB_RESULT ")]
    assert rc == 0 and lines, f"flink job `{mode}` failed (rc {rc}):\n{out[-3000:]}\n{err[-6000:]}"
    res = json.loads(lines[-1][len("FLINK_JOB_RESULT "):])
    res["worker_modules"] = sorted(p.name for p in worker_cache.rglob("*.wasm")) if worker_cache.exists() else []
    return res


def _fallback_lines() -> list:
    path = os.environ.get("PYTHSCRIBE_TEST_FALLBACK_LOG")
    if not path or not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(ln) for ln in fh if ln.strip()]


def test_flink_job_cells_equal_plain_udf(engine_env, tmp_path):
    res = run_job("equal", tmp_path)
    cells = res["cells"]
    assert len(cells) >= 40, f"too few generated cells: {len(cells)} (not kept: {len(res['not_kept'])})"
    bad = [c for c in cells if not c["equal"]]
    assert not bad, f"{len(bad)} of {len(cells)} cells differ from the plain PyFlink UDF: {bad[:5]}"
    forms = {c["form"] for c in cells}
    cols = {c["col"] for c in cells}
    assert forms == {"general", "pandas"} and {"i64", "i64n", "f64", "f64n", "i32", "bool"} <= cols
    assert {c["form"] for c in cells if c["kernel"] == "main_poly"} == {"general", "pandas"}  # the __main__ axis
    # every kept cell compiled in a WORKER (the module cache the workers used holds the modules)
    kernels = {c["kernel"] for c in cells}
    assert len(res["worker_modules"]) >= len(kernels), (
        f"the Flink workers compiled {len(res['worker_modules'])} engine modules for {len(kernels)} kernels")
    assert _fallback_lines() == []  # fallback="raise" + the guard: no cell fell back


def test_flink_job_never_compiled_control_is_red(engine_env, tmp_path):
    """Paired control: under `flink_never_compiled` the adapters run CPython; the cells still compare equal, so the
    worker-module check is what must fail (the cell generator's in-process precheck refuses first)."""
    try:
        res = run_job("equal", tmp_path, fault="flink_never_compiled")
    except AssertionError:
        return  # the driver itself failed: RED
    kernels = {c["kernel"] for c in res["cells"]}
    assert not res["cells"] or len(res["worker_modules"]) < len(kernels)


def test_flink_job_shipped_text_ignored_control_is_red(engine_env, tmp_path):
    """Paired control: a worker that ignores the text the driver bound (and verified there against the worker's own
    code object) cannot read the source of the driver's `__main__` kernel (PyFlink pickled it by value, its file is
    gone): with `fallback="raise"` its cells fail the job (RED); with the text verified and admitted, they are EQUAL
    (the test above)."""
    with pytest.raises(AssertionError, match="main_poly|flink job"):
        res = run_job("equal", tmp_path, fault="remote_shipped_text_ignored")
        bad = [c for c in res["cells"] if c["kernel"] == "main_poly" and c["equal"]]
        assert not bad, "the __main__ kernel stayed EQUAL without the shipped text"


def test_flink_job_transport_cells_equal_plain_udf(engine_env, allow_fallback, tmp_path):
    """The public decorator syntax (both forms, `fallback="raise"`: compiled in the workers or the job fails), the
    narrow numeric types (TINYINT / SMALLINT / FLOAT / nullable TINYINT x the generated kernels x both forms, strict) and
    the generated multi-column cells (scalar: compiled, `fallback="raise"`; vectorised: refused loudly, every column
    reaching the function) equal the plain PyFlink UDF."""
    res = run_job("transport", tmp_path)
    cells = res["cells"]
    deco = [c for c in cells if c["kind"] == "decorated"]
    multi = [c for c in cells if c["kind"] == "multi-column"]
    bad = [c for c in cells if not c["equal"]]
    assert not bad, f"{len(bad)} of {len(cells)} transport cells differ: {bad[:5]}"
    narrow = [c for c in cells if c["kind"] == "narrow"]
    assert len(deco) == 4 and {c["form"] for c in deco} == {"general", "pandas"}
    assert {c["cols"][0] for c in narrow} == {"i8", "i16", "f32", "i8n"} and len(narrow) >= 40
    assert {c["form"] for c in narrow} == {"general", "pandas"}
    assert len([c for c in multi if c["form"] == "general"]) >= 10 and len([c for c in multi if c["form"] == "pandas"]) >= 10
    # the decorated defs compiled in the workers: one module per decorated kernel and lane at least
    assert len(res["worker_modules"]) >= 4, res["worker_modules"]
    reasons = {(ln["entry"], ln["reason"]) for ln in _fallback_lines()}
    assert reasons == {("flink.pandas", "flink-multi-column")}, reasons  # nothing else fell back


def test_flink_job_decorator_refused_control_is_red(engine_env, tmp_path):
    """Paired control: with every decorated def refused, the decorated UDFs' strict mode
    fails the job (RED)."""
    with pytest.raises(AssertionError, match="flink job|payoff|bump"):
        res = run_job("transport", tmp_path, fault="remote_decorator_refused")
        assert all(c["equal"] for c in res["cells"] if c["kind"] == "decorated"), "stayed green"


def test_flink_job_refused_kinds_loud_and_equal(engine_env, allow_fallback, tmp_path):
    res = run_job("refused", tmp_path)
    rows = res["refused"]
    assert {(r["kind"], r["form"]) for r in rows} >= {("str", "general"), ("str", "pandas"), ("dec", "general"),
                                                         ("dec", "pandas"), ("ts", "general"), ("ts", "pandas"),
                                                         ("two-columns", "pandas")}
    assert all(r["equal"] for r in rows), rows
    reasons = {(ln["entry"], ln["reason"]) for ln in _fallback_lines()}
    assert ("flink.scalar", "flink-kind-not-numeric") in reasons
    assert ("flink.pandas", "flink-kind-not-numeric") in reasons
    assert ("flink.pandas", "flink-multi-column") in reasons


def test_flink_job_raising_row_same_exception(engine_env, tmp_path):
    res = run_job("raises", tmp_path)
    assert len(res["raises"]) == 8 and all(r["equal"] for r in res["raises"]), res["raises"]


def test_flink_leg_cannot_pass_by_skipping(monkeypatch):
    """Paired control of the skip guard: an interpreter without PyFlink is a SKIP only when the leg is not required;
    with `PYTHSCRIBE_REQUIRE_FLINK=1` it is a FAILURE."""
    monkeypatch.setenv(PYTHON_ENV, shutil.which("false") or "/bin/false")
    monkeypatch.delenv(REQUIRE_ENV, raising=False)
    with pytest.raises(pytest.skip.Exception):
        require_flink()
    monkeypatch.setenv(REQUIRE_ENV, "1")
    with pytest.raises(pytest.fail.Exception, match=REQUIRE_ENV):
        require_flink()
