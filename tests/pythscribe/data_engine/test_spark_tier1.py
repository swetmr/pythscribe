"""Spark Tier-1 (PREVIEW): `pythscribe.data.spark` in PySpark local mode.

1. The ten cells: {payoff (a float loop), luhn (str index + int)} x {pickled UDF, Arrow UDF, plain `pandas_udf`
   (`s.map(f)`), `spark.pandas_udf(f)`, `spark.map_in_arrow(df, f, col)`}, each collected and compared with CPython on
   the driver, row by row by id. The two pythscribe arms run `fallback="raise"`: their result is the COMPILED kernel's
   (an engine-vs-oracle row that fell back would compare CPython with CPython).
2. The adapter-conformance rows (R-A3-11 / V-F1): the M3 matrix's {value, raise, int64 overflow} through both Spark
   forms give the M3 outcome class; a None slot and a 0-row frame give exactly the plain reference arm's result.
3. The fallback contract: a kernel with no compilable form gives the reference values by default (counted by the
   guard through the workers) and fails the job with the engine's refusal under `fallback="raise"`.
4. A kernel defined by VALUE (no importable module, a notebook cell's case) compiles in the workers.
5. The return type: the annotation's lane; a disagreeing or missing type is refused before Spark runs.
Paired controls: C1 `compile_always_refuses` in the workers (the engine is on the worker path), C2
`batch_status_drop` in the workers (the Spark path reads the one status reader), C3 the guard reaches the workers
(`test_spark_tier1_guard.py`).
"""
from __future__ import annotations

import json
import linecache
import random
import statistics
import time

import pytest

from conftest import soft_perf
from m3_common import engine_env  # noqa: F401 -- the engine's compile environment (sx requires it)
from spark_common import ROWS, collect_by_id, exc_obs, obs, outcome, require_spark, spark, sx, worker_env  # noqa: F401

require_spark()

import pandas as pd  # noqa: E402
import polars as pl  # noqa: E402
import pyarrow as pa  # noqa: E402
from pyspark.sql import functions as F  # noqa: E402
from pyspark.sql import types as T  # noqa: E402

import spark_kernels as K  # noqa: E402
from pythscribe.data import spark as PS  # noqa: E402

_SPARK_T = {"int": T.LongType(), "float": T.DoubleType(), "bool": T.BooleanType(), "str": T.StringType()}
_PL_T = {"int": pl.Int64, "float": pl.Float64, "bool": pl.Boolean, "str": pl.String}


# ------------------------------------------------------------------------------------- the reference arms
def ref_pandas_udf(fn, rtype):
    """What a user writes without pythscribe: `F.pandas_udf` whose body is `s.map(fn)`."""
    def run(s: pd.Series) -> pd.Series:
        return s.map(fn)

    return F.pandas_udf(run, rtype)


def ref_map_in_arrow(df, fn, column, rtype, *, keep=("id",), alias="r", skip_nulls=True):
    """The same `mapInArrow` with polars' `map_elements(fn)` in place of `wasm(fn)`."""
    keep = list(keep)
    lane = next(k for k, v in _SPARK_T.items() if type(v) is type(rtype))
    target = {"int": pa.int64(), "float": pa.float64(), "bool": pa.bool_(), "str": pa.string()}[lane]

    def batches(it):
        for b in it:
            s = pl.from_arrow(b.column(column)).alias(column)
            out = s.map_elements(fn, return_dtype=_PL_T[lane], skip_nulls=skip_nulls).to_arrow()
            if out.type != target:
                out = out.cast(target, safe=True)
            yield pa.RecordBatch.from_arrays([b.column(k) for k in keep] + [out], names=keep + [alias])

    fields = [df.schema[k] for k in keep] + [T.StructField(alias, rtype, True)]
    return df.select(*keep, column).mapInArrow(batches, T.StructType(fields))


def frame(sx, n=ROWS, seed=7):
    rng = random.Random(seed)
    rows = [(i, float(rng.uniform(0, 60)), "".join(str(rng.randint(0, 9)) for _ in range(16))) for i in range(n)]
    return rows, sx.createDataFrame(rows, "id long, x double, card string").repartition(2).cache()


def ten_arms(df, kind):
    k = K.payoff if kind == "payoff" else K.luhn
    col, rt = ("x", T.DoubleType()) if kind == "payoff" else ("card", T.BooleanType())
    pickled = F.udf(k, rt, useArrow=False)
    arrow = F.udf(k, rt, useArrow=True)
    plain = ref_pandas_udf(k, rt)
    ours = PS.pandas_udf(k, fallback="raise")
    return {
        "pickled_udf": lambda: df.select("id", pickled(col).alias("r")),
        "arrow_udf": lambda: df.select("id", arrow(col).alias("r")),
        "pandas_udf": lambda: df.select("id", plain(col).alias("r")),
        "spark.pandas_udf": lambda: df.select("id", ours(col).alias("r")),
        "spark.map_in_arrow": lambda: PS.map_in_arrow(df, k, col, keep=["id"], fallback="raise"),
    }


def run_ten(sx, n=ROWS, repeats=3):
    rows, df = frame(sx, n)
    ref = {"payoff": [K.payoff(x) for _, x, _ in rows], "luhn": [K.luhn(c) for _, _, c in rows]}
    out = {}
    for kind in ("payoff", "luhn"):
        for name, mk in ten_arms(df, kind).items():
            got = collect_by_id(mk())  # also the warm-up (each worker compiles once)
            ts = []
            for _ in range(repeats):
                t0 = time.perf_counter()
                mk().write.format("noop").mode("overwrite").save()
                ts.append(time.perf_counter() - t0)
            out[f"{kind}/{name}"] = {"equal": [obs(v) for v in got] == [obs(v) for v in ref[kind]],
                                     "median_s": statistics.median(ts), "runs_s": ts}
    df.unpersist()
    return out


def test_spark_tier1_ten_cells_equal_cpython(sx):
    cells = run_ten(sx)
    assert len(cells) == 10
    bad = {k: v for k, v in cells.items() if not v["equal"]}
    assert not bad, bad
    for kind in ("payoff", "luhn"):  # timing never gates (soft_perf), the values above do
        soft_perf(cells[f"{kind}/spark.pandas_udf"]["median_s"] <= cells[f"{kind}/pandas_udf"]["median_s"] * 1.5,
                  f"{kind}: spark.pandas_udf {cells[f'{kind}/spark.pandas_udf']} vs "
                  f"pandas_udf {cells[f'{kind}/pandas_udf']}")


# ------------------------------------------------------------------- the adapter-conformance rows (R-A3-11)
# case: (kernel, values, Spark type, the M3 matrix's outcome class)
CASES = {
    "value": (K.dbl, [1.5, 2.0], "double", ("ok", [obs(3.0), obs(4.0)])),
    "raise": (K.zdiv, [1, 0], "long", ("raise", "ZeroDivisionError")),
    "overflow": (K.sq, [3, 3_037_000_500], "long", ("raise", "WasmOutputOverflow")),
}
FORMS = ("pandas_udf", "map_in_arrow")


def _df(sx, vals, stype):
    return sx.createDataFrame([(i, v) for i, v in enumerate(vals)], f"id long, x {stype}").coalesce(1)


def _ours(form, df, fn, **kw):
    if form == "pandas_udf":
        return lambda: collect_by_id(df.select("id", PS.pandas_udf(fn, **kw)("x").alias("r")))
    return lambda: collect_by_id(PS.map_in_arrow(df, fn, "x", keep=["id"], **kw))


def _ref(form, df, fn, rtype, **kw):
    if form == "pandas_udf":
        return lambda: collect_by_id(df.select("id", ref_pandas_udf(fn, rtype)("x").alias("r")))
    return lambda: collect_by_id(ref_map_in_arrow(df, fn, "x", rtype, **kw))


def conformance(sx, fallback="raise"):
    got = {}
    for c, (fn, vals, stype, _) in CASES.items():
        df = _df(sx, vals, stype)
        for form in FORMS:
            o = outcome(_ours(form, df, fn, fallback=fallback))
            got[(form, c)] = o[:2] if o[0] != "ok" else o
    return got


def test_spark_conformance_rows_match_the_m3_matrix(sx):
    got = conformance(sx)
    for (form, c), o in got.items():
        assert o == CASES[c][3], (form, c, o)


@pytest.mark.parametrize("form", FORMS)
def test_spark_none_slot_and_empty_frame_equal_the_reference(sx, form):
    # a null long: the pandas form sees a float64 column (nan), the arrow form a polars null (skipped by default);
    # `kind` is untyped, so it compiles for both lanes
    for vals, stype, fn, rtype in (([1, None], "long", K.kind, T.LongType()), ([], "double", K.dbl, T.DoubleType()),
                                   ([None, 2.5, None], "double", K.dbl, T.DoubleType())):
        df = _df(sx, vals, stype)
        mine = outcome(_ours(form, df, fn, fallback="raise"))
        ref = outcome(_ref(form, df, fn, rtype))
        assert mine == ref, (form, vals, mine, ref)
        assert mine[0] == "ok", mine


def test_spark_map_in_arrow_skip_nulls_false_sees_none(sx):
    df = _df(sx, [1, None], "long")
    mine = outcome(_ours("map_in_arrow", df, K.kind, fallback="raise", skip_nulls=False))
    ref = outcome(_ref("map_in_arrow", df, K.kind, T.LongType(), skip_nulls=False))
    assert mine == ref == ("ok", [obs(0), obs(2)]), (mine, ref)


def test_spark_map_in_arrow_output_columns_must_be_distinct(sx):
    df = _df(sx, [1.0], "double")
    for keep, alias in ((["id"], "id"), (["id", "id"], "r")):
        with pytest.raises(ValueError, match="must be distinct"):
            PS.map_in_arrow(df, K.dbl, "x", keep=keep, alias=alias)


def test_spark_keep_columns_pass_through_unchanged(sx):
    rows = [(i, float(i) / 3.0, f"s{i}", i % 2 == 0) for i in range(50)]
    df = sx.createDataFrame(rows, "id long, x double, s string, b boolean").repartition(3)
    got = PS.map_in_arrow(df, K.dbl, "x", keep=["b", "id", "s"], alias="y", fallback="raise")
    assert got.columns == ["b", "id", "s", "y"]
    assert [f.dataType for f in got.schema.fields] == [T.BooleanType(), T.LongType(), T.StringType(), T.DoubleType()]
    out = sorted(got.collect(), key=lambda r: r["id"])
    assert [(r["id"], r["b"], r["s"], obs(r["y"])) for r in out] == [(i, b, s, obs(x * 2.0)) for i, x, s, b in rows]


# --------------------------------------------------------------------------------- the fallback contract
def _cards(sx):
    vals = ["4111111111111111", "x12", "", "9"]
    return vals, _df(sx, vals, "string")


@pytest.mark.parametrize("form", FORMS)
def test_spark_refused_kernel_falls_back_by_default(sx, form, allow_fallback):
    log = __import__("spark_common").WorkerLog(sx._pythscribe_worker_log)
    vals, df = _cards(sx)
    mine = outcome(_ours(form, df, K.uses_re))
    ref = outcome(_ref(form, df, K.uses_re, T.BooleanType()))
    assert mine == ref == ("ok", [obs(K.uses_re(v)) for v in vals]), (mine, ref)
    events = [json.loads(ln) for ln in log.new_lines()]
    assert events and {e["udf"] for e in events} == {"uses_re"}, events  # the workers' fallbacks were seen


@pytest.mark.parametrize("form", FORMS)
def test_spark_refused_kernel_raises_under_fallback_raise(sx, form):
    vals, df = _cards(sx)
    o = outcome(_ours(form, df, K.uses_re, fallback="raise"))
    assert o[:2] == ("raise", "WasmEngineRefusal"), o


def test_spark_fallback_option_validated_on_the_driver(sx):
    with pytest.raises(ValueError):
        PS.pandas_udf(K.dbl, fallback="sometimes")
    with pytest.raises(ValueError):
        PS.map_in_arrow(_df(sx, [1.0], "double"), K.dbl, "x", fallback="sometimes")


# ---------------------------------------------------------------- a kernel defined by value (a notebook cell)
def _cell_kernel(name="cell_scale"):
    src = f"def {name}(x: float) -> float:\n    return x * 3.0 - 0.25\n"
    fname = f"<notebook-cell-{name}>"
    linecache.cache[fname] = (len(src), None, src.splitlines(True), fname)
    ns = {"__name__": "__notebook_cell__"}
    exec(compile(src, fname, "exec"), ns)
    fn = ns[name]
    fn.__module__ = "__notebook_cell__"  # not importable: cloudpickle ships it by value
    return fn


@pytest.mark.parametrize("form", FORMS)
def test_spark_kernel_by_value_compiles_in_the_workers(sx, form):
    fn = _cell_kernel()
    vals = [0.0, -0.0, 1.5, float("inf"), float("nan"), 1e300]
    df = _df(sx, vals, "double")
    mine = outcome(_ours(form, df, fn, fallback="raise"))
    ref = outcome(_ref(form, df, fn, T.DoubleType()))
    assert mine == ref, (mine, ref)
    # CPython's values, except that Spark writes a pandas UDF's returned nan as a SQL null (its pandas -> Arrow
    # conversion, the plain pandas_udf's too); the Arrow form keeps the nan
    want = [obs(None) if form == "pandas_udf" and fn(v) != fn(v) else obs(fn(v)) for v in vals]
    assert mine == ("ok", want), mine


def _closure():
    k = 3.0

    def scaled(x: float) -> float:
        return x * k

    return scaled


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("which", ["lambda", "closure"])
def test_spark_sourceless_kernels_fall_back_or_refuse(sx, form, which, allow_fallback):
    """A lambda / a closure has no compile unit (the engine's `bound_source` refuses it on the driver): it runs on
    CPython by default, with the plain form's values, and is the engine's refusal under fallback="raise". A lambda
    carries no return annotation, so `map_in_arrow` refuses it on the driver (its column is typed by the annotation)."""
    fn = (lambda x: x * 3.0) if which == "lambda" else _closure()
    if which == "lambda" and form == "map_in_arrow":
        with pytest.raises(ValueError, match="return annotation"):
            PS.map_in_arrow(_df(sx, [1.5], "double"), fn, "x", keep=["id"], returnType=T.DoubleType())
        return
    vals = [1.5, -0.0, 2.0]
    df = _df(sx, vals, "double")
    kw = {"returnType": T.DoubleType()} if which == "lambda" else {}
    mine = outcome(_ours(form, df, fn, **kw))
    assert mine == outcome(_ref(form, df, fn, T.DoubleType())) == ("ok", [obs(v * 3.0) for v in vals]), mine
    o = outcome(_ours(form, df, fn, fallback="raise", **kw))
    assert o[:2] == ("raise", "WasmEngineRefusal"), o


@pytest.mark.parametrize("rtype", [T.DoubleType(), T.LongType(), T.StringType(), T.BooleanType()])
def test_spark_unannotated_kernel_with_return_type(sx, rtype, allow_fallback):
    """An unannotated kernel typed by `returnType` alone. `pandas_udf` hands its CPython result to
    Spark's own conversion, exactly as the plain form (equal, whatever Spark makes of it); `map_in_arrow` refuses it on
    the driver, because a requested type the engine's result does not have would have to be CONVERTED (int 2 to
    '2' / 2.0, where the reference raises)."""
    df = _df(sx, [1, 2, -3], "long")
    mine = outcome(_ours("pandas_udf", df, K.twice, returnType=rtype))
    assert mine == outcome(_ref("pandas_udf", df, K.twice, rtype)), mine
    with pytest.raises(ValueError, match="return annotation"):
        PS.map_in_arrow(df, K.twice, "x", keep=["id"], returnType=rtype)


# ------------------------------------------------------------------------------------------ the return type
def test_spark_return_type_from_the_annotation_and_refusals():
    from pythscribe.data import spark as S

    assert S._spark_type(S._return_lane(K.dbl, None)) == T.DoubleType()
    assert S._spark_type(S._return_lane(K.luhn, T.BooleanType())) == T.BooleanType()
    with pytest.raises(ValueError, match="must agree"):
        S._return_lane(K.dbl, T.LongType())
    with pytest.raises(ValueError, match="return annotation"):
        S._return_lane(K.kind.__wrapped__ if hasattr(K.kind, "__wrapped__") else (lambda x: x), None)
    with pytest.raises(ValueError, match="not one of"):
        S._return_lane(K.dbl, T.FloatType())


def _annotated(ret):
    def f(x):
        return x

    f.__annotations__ = {"return": ret} if ret is not ... else {}
    return f


def test_spark_return_lane_reader_equals_the_engine_reader():
    """The adapter's annotation reader (no polars needed) and the engine's polars entry reader (`_pl_dtype_of`) are
    ONE reading: pinned equal over every annotation shape they parse."""
    import typing

    from pythscribe.data import engine as E
    from pythscribe.data import spark as S

    pl_lane = {pl.Int64: "int", pl.Float64: "float", pl.Boolean: "bool", pl.String: "str"}
    shapes = [int, float, bool, str, "int", "float", "bool", "str", "float | None", "str|None", int | None,
              float | None, typing.Optional[float], None, list, "list[int]", "complex", ..., typing.Any, bytes]
    for ret in shapes:
        f = _annotated(ret)
        assert S._annotation_lane(f) == pl_lane.get(E._pl_dtype_of(E.WasmUdf(f))), ret


# --------------------------------------------------------------------------------------- paired controls
def test_spark_control_c1_compile_always_refuses_in_the_workers(sx, allow_fallback):
    """C1: with every compile refused in the workers, the pythscribe cells FAIL under fallback="raise" and the
    default runs are seen falling back: the engine IS on the worker path (an adapter that bypassed it stays green)."""
    log = __import__("spark_common").WorkerLog(sx._pythscribe_worker_log)
    worker_env(sx, PYTHSCRIBE_TEST_FAULT="compile_always_refuses")
    df = _df(sx, [1.5, 2.0], "double")
    for form in FORMS:
        o = outcome(_ours(form, df, K.dbl, fallback="raise"))
        assert o[:2] == ("raise", "WasmEngineRefusal"), (form, o)
        log.mark()
        assert outcome(_ours(form, df, K.dbl)) == ("ok", [obs(3.0), obs(4.0)])
        assert log.new_lines(), form


def test_spark_control_c2_batch_status_drop_in_the_workers(sx):
    """C2: an engine that never reads the OutRecord turns the raise / overflow rows into values (RED): the Spark
    path's status goes through the one reader."""
    worker_env(sx, PYTHSCRIBE_TEST_FAULT="batch_status_drop")
    got = conformance(sx)
    for (form, c), o in got.items():
        if CASES[c][3][0] == "raise":
            assert o != CASES[c][3], (form, c, o)
