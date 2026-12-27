"""Spark Tier-1 (PREVIEW): the transport cells of `pythscribe.data.spark` on `pythscribe.data.remote`, each with a
paired control that goes RED when its defect is re-introduced (in the workers, through PYTHSCRIBE_TEST_FAULT).

B1 a kernel the DRIVER cannot bind (a closure) still reaches the worker's fallback: the plain values by default, the
   engine's refusal under fallback="raise"; a decorated by-value def compiles (control: `remote_decorator_refused`).
B2 the text compiled in a worker is bound to the callable THAT worker resolved: an importable module whose worker copy
   differs from the driver's gives the worker's values (control: `remote_driver_text_trusted`).
B3 every Spark SQL kind the engine does not read (Decimal, date, timestamp, binary, array, map, struct, null) is
   refused before any data is read and falls back to the plain values; raises under fallback="raise" (control:
   `spark_kind_unchecked`).
B4 nothing about the callable outlives its task: a stateful by-value callable restarts per task on a reused worker,
   and two UDFs of one name keep their own options (controls: `spark_ship_cached`, `remote_udf_reused`).
"""
from __future__ import annotations

import json
import linecache
import os
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

from m3_common import engine_env  # noqa: F401 -- the engine's compile environment (sx requires it)
from spark_common import (DATA_ENGINE, REPO, WorkerLog, collect_by_id, obs, outcome, require_spark, spark,  # noqa: F401
                          sx, worker_env)

require_spark()

import pandas as pd  # noqa: E402
import polars as pl  # noqa: E402
import pyarrow as pa  # noqa: E402
from pyspark.sql import functions as F  # noqa: E402
from pyspark.sql import types as T  # noqa: E402

import spark_kernels as K  # noqa: E402
from pythscribe.data import spark as PS  # noqa: E402

FORMS = ("pandas_udf", "map_in_arrow")
_PL = {"int": pl.Int64, "float": pl.Float64, "bool": pl.Boolean, "str": pl.String}


def ref_pandas_udf(fn, rtype):
    def run(s: pd.Series) -> pd.Series:
        return s.map(fn)

    return F.pandas_udf(run, rtype)


def ref_map_in_arrow(df, fn, rtype, lane):
    def batches(it):
        for b in it:
            s = pl.from_arrow(b.column("x")).alias("x")
            out = s.map_elements(fn, return_dtype=_PL[lane], skip_nulls=True).to_arrow()
            yield pa.RecordBatch.from_arrays([b.column("id"), out], names=["id", "r"])

    return df.select("id", "x").mapInArrow(batches, T.StructType([df.schema["id"], T.StructField("r", rtype, True)]))


def ours(form, df, fn, **kw):
    if form == "pandas_udf":
        return lambda: collect_by_id(df.select("id", PS.pandas_udf(fn, **kw)("x").alias("r")))
    return lambda: collect_by_id(PS.map_in_arrow(df, fn, "x", keep=["id"], **kw))


def ref(form, df, fn, rtype, lane):
    if form == "pandas_udf":
        return lambda: collect_by_id(df.select("id", ref_pandas_udf(fn, rtype)("x").alias("r")))
    return lambda: collect_by_id(ref_map_in_arrow(df, fn, rtype, lane))


def by_value(src: str, name: str, extra: dict | None = None):
    """`name` defined by VALUE from `src` (a notebook cell): not importable, so cloudpickle ships it by value."""
    fname = f"<cell-{name}-{uuid.uuid4().hex[:8]}>"
    linecache.cache[fname] = (len(src), None, src.splitlines(True), fname)
    ns = {"__name__": "__notebook_cell__", **(extra or {})}
    exec(compile(src, fname, "exec"), ns)  # noqa: S102 -- the test's own text
    return ns[name]


def events(log):
    return [json.loads(ln) for ln in log.new_lines()]


# ------------------------------------------------------------------------------------------------------ B1
def _offset_closure():
    offset = 7

    def plus(x: int) -> int:
        return x + offset

    return plus


@pytest.mark.parametrize("form", FORMS)
def test_spark2_b1_driver_refused_closure_falls_back_in_the_worker(sx, form, allow_fallback):
    log = WorkerLog(sx._pythscribe_worker_log)
    df = sx.createDataFrame([(0, 1), (1, -3)], "id long, x long").coalesce(1)
    fn = _offset_closure()
    mine = outcome(ours(form, df, fn))
    assert mine == outcome(ref(form, df, fn, T.LongType(), "int")) == ("ok", [obs(8), obs(4)]), mine
    ev = events(log)
    assert ev and {e["udf"] for e in ev} == {"plus"}, ev  # loud: the worker's warning reached the guard
    o = outcome(ours(form, df, fn, fallback="raise"))
    assert o[:2] == ("raise", "WasmEngineRefusal"), o


_DECORATED = "@PS.pandas_udf\ndef tripled(x: float) -> float:\n    return x * 3.0\n"


def _decorated_run(sx):
    udf = by_value(_DECORATED.replace("@PS.pandas_udf", "@PS_raise"), "tripled",
                   {"PS_raise": lambda f: PS.pandas_udf(f, fallback="raise")})
    df = sx.createDataFrame([(0, 1.5), (1, -0.0)], "id long, x double").coalesce(1)
    return outcome(lambda: collect_by_id(df.select("id", udf("x").alias("r"))))


def test_spark2_b1_decorated_by_value_def_compiles_in_the_worker(sx):
    assert _decorated_run(sx) == ("ok", [obs(4.5), obs(-0.0)])


def test_spark2_b1_control_decorator_refused_is_red(sx, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "remote_decorator_refused")  # the driver binds no text either
    worker_env(sx, PYTHSCRIBE_TEST_FAULT="remote_decorator_refused")
    o = _decorated_run(sx)
    assert o[:2] == ("raise", "WasmEngineRefusal"), o


# ------------------------------------------------------------------------------------------------------ B2
def _split_module():
    """An importable module whose DRIVER copy returns x + 1 and whose WORKER copy returns x + 2."""
    name = f"spark2_mod_{uuid.uuid4().hex[:8]}"
    root = Path(tempfile.mkdtemp(prefix="spark2-"))
    for side, k in (("drv", 1), ("wrk", 2)):
        (root / side).mkdir()
        (root / side / f"{name}.py").write_text(f"def bump(x: int) -> int:\n    return x + {k}\n", encoding="utf-8")
    sys.path.insert(0, str(root / "drv"))
    mod = __import__(name)
    path = os.pathsep.join([str(root / "wrk"), str(REPO), str(DATA_ENGINE)])
    return mod.bump, path


def _b2(sx, fault=""):
    fn, path = _split_module()
    worker_env(sx, PYTHONPATH=path, PYTHSCRIBE_TEST_FAULT=fault)
    df = sx.createDataFrame([(0, 1), (1, 40)], "id long, x long").coalesce(1)
    return {form: (outcome(ours(form, df, fn, fallback="raise")), outcome(ref(form, df, fn, T.LongType(), "int")))
            for form in FORMS}


def test_spark2_b2_worker_binds_its_own_callable(sx):
    for form, (mine, plain) in _b2(sx).items():
        assert mine == plain == ("ok", [obs(3), obs(42)]), (form, mine, plain)  # the worker's module: x + 2


def test_spark2_b2_control_driver_text_trusted_is_red(sx):
    for form, (mine, plain) in _b2(sx, "remote_driver_text_trusted").items():
        assert plain == ("ok", [obs(3), obs(42)]) and mine == ("ok", [obs(2), obs(41)]), (form, mine, plain)


# ------------------------------------------------------------------------------------------------------ B3
_KINDS = [  # (Spark SQL type, values, forms)
    ("decimal(10,2)", "CAST(x AS DECIMAL(10,2))", ["1.25", "-0.5", None], FORMS),
    ("date", "CAST(x AS DATE)", ["2026-11-19", "1970-01-01", None], FORMS),
    ("timestamp", "CAST(x AS TIMESTAMP)", ["2026-11-19 03:00:00", "1970-01-01 00:00:01", None], FORMS),
    ("binary", "CAST(x AS BINARY)", ["ab", "", None], FORMS),
    ("array", "split(x, ',')", ["1,2", "", None], FORMS),
    ("map", "map(x, 1)", ["k", "j"], FORMS),
    ("struct", "named_struct('a', x)", ["k", None], ("map_in_arrow",)),
    ("null", "CAST(NULL AS VOID)", ["k", "j"], FORMS),
]


def _kind_df(sx, expr, vals):
    df = sx.createDataFrame([(i, v) for i, v in enumerate(vals)], "id long, x string").coalesce(1)
    return df.selectExpr("id", f"{expr} AS x")


@pytest.mark.parametrize("kind,expr,vals,forms", _KINDS, ids=[k[0] for k in _KINDS])
def test_spark2_b3_unsupported_kinds_fall_back_exactly(sx, kind, expr, vals, forms, allow_fallback):
    log = WorkerLog(sx._pythscribe_worker_log)
    df = _kind_df(sx, expr, vals)
    for form in forms:
        log.mark()
        mine = outcome(ours(form, df, K.show))
        plain = outcome(ref(form, df, K.show, T.StringType(), "str"))
        assert mine == plain and mine[0] == "ok", (kind, form, mine, plain)
        ev = events(log)
        assert ev and all(e.get("reason") == PS.KIND_REASON for e in ev), (kind, form, ev)
        o = outcome(ours(form, df, K.show, fallback="raise"))
        assert o[:2] == ("raise", "WasmEngineRefusal") and PS.KIND_REASON in o[2], (kind, form, o)


def test_spark2_b3_control_kind_unchecked_is_red(sx, allow_fallback):
    """With the admission step off, the Decimal column reaches the engine's reader: a DATA refusal, never a fallback,
    fails the job the plain form completes (the e7spark build)."""
    worker_env(sx, PYTHSCRIBE_TEST_FAULT="spark_kind_unchecked")
    df = _kind_df(sx, "CAST(x AS DECIMAL(10,2))", ["1.25", "-0.5"])
    for form in FORMS:
        mine = outcome(ours(form, df, K.show))
        plain = outcome(ref(form, df, K.show, T.StringType(), "str"))
        assert plain == ("ok", [obs("1.25"), obs("-0.50")]) and mine != plain, (form, mine, plain)


def test_spark2_b3_admitted_kinds_are_not_refused():
    """The admission step admits exactly the kinds the engine reads (numpy numeric, str / bool / None objects)."""
    import numpy as np
    from decimal import Decimal

    for s in (pd.Series([1, 2], dtype="int64"), pd.Series([1.5], dtype="float32"), pd.Series([True]),
              pd.Series(["a", None], dtype=object), pd.Series([True, None], dtype=object)):
        assert PS.pandas_kind_refused(s) is None, s
    for s in (pd.Series([Decimal("1")], dtype=object), pd.Series([b"a"], dtype=object),
              pd.Series([np.datetime64("2026-01-01", "us")]), pd.Series([None, None], dtype=object),
              pd.Series([[1]], dtype=object), pd.DataFrame({"a": [1]})):
        assert PS.pandas_kind_refused(s) is not None, s
    for a in (pa.array([1]), pa.array([1.5]), pa.array([True]), pa.array(["a"]), pa.array(["a"], pa.large_string())):
        assert PS.arrow_kind_refused(a) is None, a
    for a in (pa.array([1], pa.decimal128(5, 2)), pa.array([b"a"]), pa.array([[1]]), pa.array([None]),
              pa.array([{"a": 1}]), pa.array([0], pa.timestamp("us")), pa.array([0], pa.date32())):
        assert PS.arrow_kind_refused(a) is not None, a


# ------------------------------------------------------------------------------------------------------ B4
_COUNTER = ("def make():\n    n = [0]\n\n    def bump(x: float) -> float:\n        n[0] += 1\n"
            "        return x * 0.0 + n[0]\n\n    return bump\n")
_PARTS = 6


def _counter():
    return by_value(_COUNTER, "make")()


def _parts_df(sx):
    rows = [(i, float(i)) for i in range(2 * _PARTS)]
    return sx.sparkContext.parallelize(rows, _PARTS).toDF("id long, x double")


def _b4(sx, fault=""):
    worker_env(sx, PYTHSCRIBE_TEST_FAULT=fault)
    df = _parts_df(sx)
    pids = F.pandas_udf(lambda s: pd.Series([os.getpid()] * len(s)), T.LongType())
    reused = len({r["p"] for r in df.select(pids("x").alias("p")).collect()}) < _PARTS
    got = {}
    for form in FORMS:
        fn = _counter()
        got[form] = (outcome(ours(form, df, fn)), outcome(ref(form, df, _counter(), T.DoubleType(), "float")))
        # two UDFs of ONE name: the second's fallback="raise" is its own
        got[form + "/raise"] = outcome(ours(form, df, _counter(), fallback="raise"))
    return reused, got


def test_spark2_b4_callable_state_and_options_are_per_task(sx, allow_fallback):
    reused, got = _b4(sx)
    assert reused, "the Python workers were not reused across tasks (the cell would be vacuous)"
    for form in FORMS:
        mine, plain = got[form]
        assert mine == plain == ("ok", [obs(1.0), obs(2.0)] * _PARTS), (form, mine, plain)
        assert got[form + "/raise"][:2] == ("raise", "WasmEngineRefusal"), got[form + "/raise"]


@pytest.mark.parametrize("fault", ["spark_ship_cached", "remote_udf_reused"])
def test_spark2_b4_control_cached_callable_is_red(sx, fault, allow_fallback):
    reused, got = _b4(sx, fault)
    assert reused
    red = [form for form in FORMS if got[form][0] != got[form][1] or got[form + "/raise"][0] != "raise"]
    assert red == list(FORMS), (fault, got)
