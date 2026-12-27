"""Shared helpers of the Spark Tier-1 tests: ONE local-mode SparkSession per module, the worker environment, the
worker-side fallback forwarding into the suite's no-silent-fallback guard, and the exact observer.

The workers' environment is the JVM's (fixed at launch) overlaid with `SparkContext.environment`, which PySpark
snapshots per UDF (each distinct environment is its own worker pool). So every test sets the engine's variables there
before it builds a UDF, and the workers write their admitted fallbacks to ONE module-level log; `sx` forwards the
lines a test produced into that test's own guard log (`PYTHSCRIBE_TEST_FALLBACK_LOG`), so a fallback inside a Spark
worker fails a test exactly as an in-process one does (`_engine_fallback_guard.py`).
"""
from __future__ import annotations

import math
import os
import re
import shutil
import struct
import sys
import tempfile
from pathlib import Path

import pytest

from conftest import gate, gate_import

DATA_ENGINE = Path(__file__).resolve().parent
REPO = DATA_ENGINE.parents[2]
LOG_ENV = "PYTHSCRIBE_TEST_FALLBACK_LOG"
FAULT_ENV = "PYTHSCRIBE_TEST_FAULT"
ROWS = 4000  # the 10-cell table's row count in the suite (100k in the committed evidence run)


def require_spark():
    """pyspark, pandas, pyarrow, polars and a JDK: prerequisites (a FAILURE under PYTHSCRIBE_REQUIRE_ORACLE=1)."""
    for m in ("pandas", "pyarrow", "polars", "pyspark"):
        gate_import(m)
    gate(shutil.which("java") is not None or bool(os.environ.get("JAVA_HOME")), "a JDK (java) is required for PySpark")


def start_session(worker_log: Path):
    """THE local-mode session: `local[2]`, Arrow on, 1 GB driver, no UI; the workers import this directory's kernels
    by reference and log their fallbacks to `worker_log`."""
    from pyspark.sql import SparkSession

    os.environ["PYSPARK_PYTHON"] = sys.executable
    os.environ["PYSPARK_DRIVER_PYTHON"] = sys.executable
    pypath = os.pathsep.join([str(REPO), str(DATA_ENGINE)])
    s = (SparkSession.builder.master("local[2]").appName("pythscribe-spark-tier1")
         .config("spark.sql.execution.arrow.pyspark.enabled", "true")
         .config("spark.sql.shuffle.partitions", "2")
         .config("spark.driver.memory", "1g")
         .config("spark.ui.enabled", "false")
         .config("spark.executorEnv.PYTHONPATH", pypath)
         .config("spark.executorEnv." + LOG_ENV, str(worker_log))
         .getOrCreate())
    s.sparkContext.setLogLevel("ERROR")
    return s


def worker_env(spark, **extra: str) -> None:
    """The engine's environment in the workers of every UDF built after this call (and nothing inherited from the
    JVM's launch: the suite's compile opt-out and any stray fault are overridden)."""
    env = spark.sparkContext.environment
    for k in ("PYTHSCRIBE_PYTHS", "PYTHSCRIBE_CACHE"):
        env[k] = os.environ.get(k, "")
    env["PYTHSCRIBE_NO_JIT"] = "0"
    env[FAULT_ENV] = ""
    env.update(extra)


class WorkerLog:
    """The workers' fallback lines, read from an offset (one file for the module's session)."""

    def __init__(self, path: Path):
        self.path = path
        self.mark()

    def mark(self) -> None:
        self.offset = self.path.stat().st_size if self.path.exists() else 0

    def new_lines(self) -> list[str]:
        if not self.path.exists():
            return []
        with open(self.path, encoding="utf-8") as fh:
            fh.seek(self.offset)
            return [ln for ln in fh.read().splitlines() if ln.strip()]


def forward(lines: list[str]) -> None:
    """Append the workers' lines to the running test's guard log (the suite authority reads it at teardown)."""
    path = os.environ.get(LOG_ENV)
    if not path or not lines:
        return
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("".join(ln + "\n" for ln in lines))


@pytest.fixture(scope="module")
def spark():
    require_spark()
    from m3_common import release_pyths

    gate(release_pyths() is not None, "a release `pyths` (target/release) is required for the engine tests")
    d = Path(tempfile.mkdtemp(prefix="sparkw-"))
    log = d / "workers.jsonl"
    s = start_session(log)
    s._pythscribe_worker_log = log
    try:
        yield s
    finally:
        s.stop()
        shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def sx(spark, engine_env):
    """The session for ONE test: the engine's worker environment set, the worker fallbacks forwarded to the guard."""
    log = WorkerLog(spark._pythscribe_worker_log)
    worker_env(spark)
    yield spark
    worker_env(spark)
    forward(log.new_lines())


# ------------------------------------------------------------------------------------------- exact observation
def obs(v):
    """A value as the judge compares it: floats by their IEEE bits (so -0.0 and the NaN sign count), the type kept."""
    if isinstance(v, float):
        return ("float", struct.pack("<d", v).hex())
    if v is None:
        return ("None",)
    return (type(v).__name__, v)


_EXC_LINE = re.compile(r"^([A-Za-z_][\w.]*): ?(.*)$")


def exc_obs(e: BaseException):
    """An exception as the judge compares it: for a Python worker's exception (PySpark `PythonException`) the
    worker's own final `Type: message` line; otherwise the driver-side type and first line."""
    name = type(e).__name__
    text = str(e)
    if name == "PythonException" or "Traceback (most recent call last)" in text:
        tb = text.split("Traceback (most recent call last):")[-1]
        last = [ln for ln in tb.splitlines() if ln.strip() and not ln.startswith((" ", "\t"))]
        for ln in reversed(last):
            m = _EXC_LINE.match(ln.strip())
            if m:
                return ("raise", m.group(1).rsplit(".", 1)[-1], m.group(2))
    return ("raise-driver", name, text.strip().splitlines()[0] if text.strip() else "")


def outcome(run):
    """("ok", [obs...]) or the exception's observation."""
    try:
        return ("ok", [obs(v) for v in run()])
    except Exception as e:  # noqa: BLE001 -- the outcome class IS the observation
        return exc_obs(e)


def collect_by_id(df, col="r"):
    return [r[col] for r in sorted(df.collect(), key=lambda r: r["id"])]


def isnan(v) -> bool:
    return isinstance(v, float) and math.isnan(v)
