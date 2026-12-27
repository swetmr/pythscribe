"""Spark Tier-1 (PREVIEW): both Spark forms call the kernel once per element, so every refusal in an executor falls
back to the element-wise call, whatever the engine can read from the function. This holds with no compiler
(`PYTHSCRIBE_NO_JIT=1` in the workers), for a function with no annotation, a lambda, a return annotation only, a closure, no
locatable text, or a body that reads an attribute of its argument.

Cells: form (`pandas_udf`, `map_in_arrow`) x callable shape x compiler in the workers (none, release) x fallback
(default: the plain form's values plus the worker's fallback event; `fallback="raise"`: `WasmEngineRefusal`, unless
the kernel compiles). Paired controls: `remote_kind_dropped` (the wire drops the entry's kind) and
`engine_entry_kind_ignored` (the engine does not read it); each turns the no-compiler default cells RED.
"""
from __future__ import annotations

import json

import pytest

from m3_common import engine_env  # noqa: F401 -- the engine's compile environment (sx requires it)
from spark_common import WorkerLog, collect_by_id, obs, outcome, require_spark, spark, sx, worker_env  # noqa: F401

require_spark()

import pandas as pd  # noqa: E402
import polars as pl  # noqa: E402
import pyarrow as pa  # noqa: E402
from pyspark.sql import functions as F  # noqa: E402
from pyspark.sql import types as T  # noqa: E402

import spark_kind_kernels as KK  # noqa: E402
from pythscribe.data import spark as PS  # noqa: E402

ROWS = [(0, 1), (1, -3), (2, 0), (3, 2**62)]
SHAPES = {  # name -> (factory, forms)
    "untyped": (lambda: KK.untyped, ("pandas_udf",)),  # map_in_arrow requires the return annotation
    "lambda": (lambda: KK.LAMBDA, ("pandas_udf",)),
    "ret_only": (lambda: KK.ret_only, ("pandas_udf", "map_in_arrow")),
    "field": (lambda: KK.field, ("pandas_udf", "map_in_arrow")),
    "closure": (lambda: KK.closure(), ("pandas_udf", "map_in_arrow")),
    "sourceless": (KK.sourceless, ("pandas_udf", "map_in_arrow")),
}
COMPILES = {"ret_only"}  # with the release compiler; every other shape is a compile refusal


def ours(form, df, fn, **kw):
    if form == "pandas_udf":
        return lambda: collect_by_id(df.select("id", PS.pandas_udf(fn, T.LongType(), **kw)("x").alias("r")))
    return lambda: collect_by_id(PS.map_in_arrow(df, fn, "x", keep=["id"], **kw))


def plain(form, df, fn):
    if form == "pandas_udf":
        def run(s: pd.Series) -> pd.Series:
            return s.map(fn)

        return lambda: collect_by_id(df.select("id", F.pandas_udf(run, T.LongType())("x").alias("r")))

    def batches(it):
        for b in it:
            out = pl.from_arrow(b.column("x")).alias("x").map_elements(fn, return_dtype=pl.Int64, skip_nulls=True)
            yield pa.RecordBatch.from_arrays([b.column("id"), out.to_arrow()], names=["id", "r"])

    schema = T.StructType([df.schema["id"], T.StructField("r", T.LongType(), True)])
    return lambda: collect_by_id(df.select("id", "x").mapInArrow(batches, schema))


def events(log):
    return [json.loads(ln) for ln in log.new_lines()]


def cells():
    for name, (_, forms) in SHAPES.items():
        for form in forms:
            for jit in ("none", "release"):
                for mode in (None, "raise"):
                    yield pytest.param(form, name, jit, mode, id=f"{form}-{name}-{jit}-{mode or 'default'}")


@pytest.mark.parametrize("form,name,jit,mode", list(cells()))
def test_spark3_every_executor_refusal_falls_back_exactly(sx, allow_fallback, form, name, jit, mode):
    log = WorkerLog(sx._pythscribe_worker_log)
    worker_env(sx, PYTHSCRIBE_NO_JIT="1" if jit == "none" else "0")
    df = sx.createDataFrame(ROWS, "id long, x long").coalesce(1)
    fn = SHAPES[name][0]()
    want = outcome(plain(form, df, fn))
    assert want == ("ok", [obs(fn(x)) for _, x in ROWS]), want
    log.mark()
    got = outcome(ours(form, df, fn, fallback=mode))
    ev = events(log)
    if jit == "release" and name in COMPILES:
        assert got == want and not ev, (got, ev)
    elif mode is None:
        assert got == want, got
        assert ev and {e["udf"] for e in ev} == {fn.__name__}, ev  # loud: the worker's fallback event
    else:
        assert got[:2] == ("raise", "WasmEngineRefusal"), got
        assert "kind is undetermined" not in got[2] and "row kernel" not in got[2], got


@pytest.mark.parametrize("fault", ["remote_kind_dropped", "engine_entry_kind_ignored"])
@pytest.mark.parametrize("form", ["pandas_udf", "map_in_arrow"])
def test_spark3_control_kind_not_carried_is_red(sx, monkeypatch, allow_fallback, fault, form):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)  # the driver pickles the shipment: its wire drops the kind
    worker_env(sx, PYTHSCRIBE_NO_JIT="1", PYTHSCRIBE_TEST_FAULT=fault)
    df = sx.createDataFrame(ROWS, "id long, x long").coalesce(1)
    got = outcome(ours(form, df, KK.closure()))
    assert got[:2] == ("raise", "WasmEngineRefusal") and "kind is undetermined" in got[2], got  # RED
