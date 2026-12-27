"""PySpark adapters for `engine=wasm` (PREVIEW): the SAME engine kernel and the SAME fallback contract inside Spark's
Python worker.

Two forms, both element-wise over one column:

* `pandas_udf(fn)` -> a scalar PySpark `pandas_udf`. Each Arrow batch arrives as a pandas Series and goes through
  `wasm(fn)(series)`; its result is exactly the plain `pandas_udf` whose body is `series.map(fn)`.
* `map_in_arrow(df, fn, column)` -> `df.mapInArrow(...)`. Each `pyarrow.RecordBatch`'s column goes through polars
  (`wasm(fn)(pl.Series)`, polars' `map_elements` semantics, nulls skipped by default); the `keep` columns pass
  through as the batch's own Arrow arrays.

Spark decides what each element is before the kernel sees it (a null `double` reaches a `pandas_udf` as `nan`, a
null `long` turns its column into `float64`), for these forms exactly as for the plain ones.

The kernel travels to the workers as ONE `remote.Shipment` inside the Spark UDF closure (PySpark's cloudpickle
pickles the user's function exactly as for the plain form). Each worker binds the kernel text to the function IT
resolved before compiling (a by-reference function resolves to the worker's own module), and every refusal there --
a text that is not that function's, a closure, a kernel the compiler refuses, an input kind the engine does not read
(Decimal, date, timestamp, binary, nested, an all-null column) -- runs the user's own function on CPython with a
`WasmEngineFallbackWarning` in the worker by default; `fallback="raise"` fails the Spark job with the refusal instead.
Nothing about the function is cached across tasks: Spark deserialises the closure per task, so each task has its own
callable, options, warnings and counters; only compile outcomes keyed by the bound text are shared in a worker.

The return type is the kernel's `-> int | float | bool | str` annotation (`LongType`, `DoubleType`, `BooleanType`,
`StringType`); an explicit `returnType` must agree with it (`pandas_udf` also takes `returnType` alone, for a kernel
with no annotation: Spark converts its result, as for the plain form; `map_in_arrow` requires the annotation).
pyspark, pandas, pyarrow and (for `map_in_arrow`) polars
are imported lazily.
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Iterator

# the engine's return lane -> the Spark SQL type of the result column
_LANES = {"int": "LongType", "float": "DoubleType", "bool": "BooleanType", "str": "StringType"}

PANDAS_ENTRY = "spark.pandas"
ARROW_ENTRY = "spark.arrow"
KIND_REASON = "spark-kind-unsupported"


def host_record() -> dict:
    """The PySpark this adapter runs on: `{"host": "pyspark", "version", "tested", "tested_versions", "note"}`, with
    `note` "version not in the tested list" on a version the adapter is not tested on (it runs as on a tested one)."""
    import pyspark

    from . import _hosts

    return _hosts.record("pyspark", pyspark.__version__)


def _return_lane(fn: Callable, returnType: Any) -> str:
    """The result lane: the annotation's, and an explicit `returnType` must name the same Spark type."""
    ann = _annotation_lane(fn)
    given = None
    if returnType is not None:
        tname = type(returnType).__name__ if not isinstance(returnType, str) else None
        given = next((lane for lane, sname in _LANES.items() if sname == tname), None)
        if given is None:
            raise ValueError(f"pythscribe.data.spark: returnType {returnType!r} is not one of LongType, DoubleType, "
                             "BooleanType, StringType (the engine's result lanes; preview)")
    if ann is not None and given is not None and ann != given:
        raise ValueError(f"pythscribe.data.spark: `{getattr(fn, '__name__', fn)}` is annotated `-> {ann}` but "
                         f"returnType is {type(returnType).__name__}; they must agree")
    lane = ann or given
    if lane is None:
        raise ValueError(f"pythscribe.data.spark: `{getattr(fn, '__name__', fn)}` needs a `-> int | float | bool | "
                         "str` return annotation (or returnType=) to type its result column")
    return lane


def _annotation_lane(fn: Callable) -> str | None:
    """The `-> T` annotation's lane, read exactly as the engine's polars entry reads it (`engine._pl_dtype_of`, which
    needs polars; this form needs none). The two readers are pinned equal by a test."""
    ann = getattr(fn, "__annotations__", {}).get("return")
    name = getattr(ann, "__name__", None) or str(ann)
    lane = name.split("|")[0].strip()
    return lane if lane in _LANES else None


def _spark_type(lane: str) -> Any:
    from pyspark.sql import types as T

    return getattr(T, _LANES[lane])()


def _fault() -> str | None:
    from ..runtime import status as _status

    return _status._fault()


def _ship(fn: Callable, fallback: str | None, skip_nulls: bool, fuel: int | None) -> Any:
    """The kernel as it travels to the workers (`remote.Shipment`: never raises for a kernel the engine cannot compile;
    the options are validated by the engine's one validator here, on the driver). Both forms call `fn` once per
    element (`run`: one Series, `s.map(fn)` its plain body; `batches`: one column, polars' `map_elements`), never with
    a row, so the shipment states the kind `K1`: every refusal in a worker falls back to that element-wise call,
    whatever the engine can read from `fn`'s text (no text, a closure, no compiler, no annotation)."""
    from . import remote as R

    return R.Shipment(fn, fallback=fallback, fuel=fuel, skip_nulls=skip_nulls, decorated=True, kind="K1")


def _task(ship: Any) -> Any:
    """The shipment this task runs. Spark deserialises the UDF closure per task, so `ship` already IS this task's;
    the `spark_ship_cached` mutant instead keeps the first task's for the whole worker process (the e7spark cache)."""
    if _fault() == "spark_ship_cached":
        return _CACHED.setdefault(ship.name, ship)
    return ship


_CACHED: dict = {}  # only the `spark_ship_cached` mutant writes it


def _refusal(message: str) -> BaseException:
    from . import engine as E

    return E._refuse(f"engine=wasm (Spark): {message} [{KIND_REASON}]", KIND_REASON)


def _answer(E: Any, ship: Any, host: Callable, *args: Any, **kwargs: Any) -> Any:
    """The Python body answers a batch the authority routed to it: `host` is the library method that calls it."""
    return E._errors().run_body(E._WorkerRun(ship.udf.fallback == "raise", KIND_REASON), host, args, kwargs)


_PD_NUMERIC = frozenset({"int8", "int16", "int32", "int64", "float32", "float64", "bool"})
_OBJ_ELEMS = frozenset({str, bool, float, type(None)})  # a string column, a nullable boolean / string column


def pandas_kind_refused(s: Any) -> str | None:
    """Why the batch `s` holds a kind the engine's pandas reader does not read (a phrase), or None to admit it.
    Spark hands a scalar pandas UDF: a numpy int8..int64 / float32 / float64 / bool Series for the integral,
    fractional and boolean types (a nullable integral column as float64), an object (or string) Series of `str` /
    None for StringType, of True / False / None for a nullable BooleanType; every other SQL type is a Decimal, date,
    datetime64, bytes, ndarray, list, dict or Row element, or a DataFrame (StructType)."""
    import numpy as np
    import pandas as pd

    if _fault() == "spark_kind_unchecked":
        return None  # mutant: every kind reaches the engine's reader (the e7spark build)
    if not isinstance(s, pd.Series):
        return f"a {type(s).__name__} batch (a StructType column)"
    dt = s.dtype
    if isinstance(dt, np.dtype) and dt.name in _PD_NUMERIC:
        return None
    if isinstance(dt, np.dtype) and dt.kind != "O":
        return f"a Series of dtype {dt}"
    if isinstance(dt, pd.StringDtype):  # holds `str` or its missing value only: no element is another kind
        return "a column with no value (NullType or all null)" if len(s) and s.isna().all() else None
    if not isinstance(dt, np.dtype):
        return f"a Series of dtype {dt}"
    kinds = set(map(type, s.to_numpy()))
    odd = kinds - _OBJ_ELEMS
    if odd:
        t = sorted(odd, key=lambda t: t.__qualname__)[0]
        return f"a {t.__module__ + '.' if t.__module__ != 'builtins' else ''}{t.__qualname__} element"
    if len(s) and not (kinds & {str, bool}):
        return "a column with no value (NullType or all null)"
    return None


def arrow_kind_refused(arr: Any) -> str | None:
    """Why the Arrow column `arr` is a kind the engine's polars reader does not read here, or None to admit it:
    integers, floating point, boolean and (large) strings are admitted; decimal, date, time, timestamp, duration,
    binary, nested (list / struct / map), dictionary and null columns are refused."""
    import pyarrow as pa

    if _fault() == "spark_kind_unchecked":
        return None
    t = arr.type
    if pa.types.is_integer(t) or pa.types.is_floating(t) or pa.types.is_boolean(t) or pa.types.is_string(t) \
            or pa.types.is_large_string(t):
        return None
    return f"an Arrow column of type {t}"


def pandas_udf(fn: Callable, returnType: Any = None, *, fallback: str | None = None, fuel: int | None = None) -> Any:
    """A scalar PySpark `pandas_udf` running `fn` element-wise through `engine=wasm` (PREVIEW).

    `df.select(pandas_udf(f)("x"))` gives exactly what `F.pandas_udf(lambda s: s.map(f), T)` gives, the kernel compiled.
    """
    from pyspark.sql import functions as F

    lane = _return_lane(fn, returnType)
    ship = _ship(fn, fallback, False, fuel)

    def run(s):  # one Arrow batch, as Spark hands it to a scalar pandas UDF
        from . import engine as E

        t = _task(ship)
        why = pandas_kind_refused(s)
        if why is None:
            return t.udf(s)  # the engine's own Series route (`udf.series`): every refusal there falls back too
        t.refuse(_refusal(f"`{t.name}` reads {why}; the Spark entry admits integral, fractional, boolean and "
                          "string columns"), entry=PANDAS_ENTRY)
        with E._fallback_scope():
            return _answer(E, t, s.map, t.python_fn)  # exactly the plain `pandas_udf` body

    run.__name__ = run.__qualname__ = str(ship.name or "pythscribe_udf")
    import pandas as pd

    run.__annotations__ = {"s": pd.Series, "return": pd.Series}  # Spark reads the UDF kind from these hints
    return F.pandas_udf(run, _spark_type(lane))


def map_in_arrow(df: Any, fn: Callable, column: str, *, alias: str = "r", keep: Iterable[str] = (),
                 returnType: Any = None, fallback: str | None = None, skip_nulls: bool = True,
                 fuel: int | None = None) -> Any:
    """`df.select(*keep, column).mapInArrow(...)` with `fn` applied to `column` through `engine=wasm` (PREVIEW): the
    result has the `keep` columns (unchanged) and `alias`, exactly as `wasm` replaced by polars'
    `map_elements(fn, return_dtype=<the annotation's dtype>)`.

    `fn` must carry its `-> int | float | bool | str` annotation: the result column's type is then the engine's own
    on both of its paths (the compiled kernel and the CPython fallback), and is never converted here."""
    from pyspark.sql import types as T

    keep = list(keep)
    if alias in keep or len(set(keep)) != len(keep):
        raise ValueError(f"pythscribe.data.spark.map_in_arrow: the output columns {keep + [alias]} must be distinct")
    if _annotation_lane(fn) is None:
        raise ValueError(f"pythscribe.data.spark.map_in_arrow: `{getattr(fn, '__name__', fn)}` needs its `-> int | "
                         "float | bool | str` return annotation (the result column is typed by it, never converted)")
    lane = _return_lane(fn, returnType)
    ship = _ship(fn, fallback, skip_nulls, fuel)
    fields = [df.schema[k] for k in keep] + [T.StructField(alias, _spark_type(lane), True)]

    def batches(it: Iterator[Any]) -> Iterator[Any]:
        import polars as pl
        import pyarrow as pa

        from . import engine as E

        t = _task(ship)
        for b in it:
            arr = b.column(column)
            s = pl.from_arrow(arr).alias(column)
            why = arrow_kind_refused(arr)
            if why is None:
                out = t.udf(s)
            else:
                t.refuse(_refusal(f"`{t.name}` reads {why}; the Spark entry admits integral, fractional, boolean "
                                  "and string columns"), entry=ARROW_ENTRY)
                with E._fallback_scope():
                    out = _answer(E, t, pl.Series.map_elements, s, t.python_fn, skip_nulls=t.options["skip_nulls"],
                                  return_dtype=E._pl_dtype_of(t.udf))
            yield pa.RecordBatch.from_arrays([b.column(k) for k in keep] + [out.to_arrow()], names=keep + [alias])

    return df.select(*keep, column).mapInArrow(batches, T.StructType(fields))


__all__ = ["pandas_udf", "map_in_arrow", "pandas_kind_refused", "arrow_kind_refused", "host_record"]
