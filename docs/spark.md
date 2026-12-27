# Spark: `engine=wasm` inside PySpark UDFs (PREVIEW)

> **PREVIEW.** `pythscribe.data.spark` is a preview in v0.2.10. Its API may change, and it is tested in Spark
> **local mode** only, on PySpark 4.0.5 and 4.3.0. Spark's Python worker is still present: the kernel runs
> compiled to WebAssembly inside the worker, but every batch still crosses from the JVM to the Python worker and back.

`pythscribe.data.spark` runs a data-engine kernel (the `def f(x: float) -> float` functions that
`s.map(f, engine=wasm)` accepts) inside a PySpark job. It adds no new semantics: it is the same kernel and the same
fallback contract as `engine=wasm` on a pandas or polars Series.

## Requirements

- PySpark 4.0.5 or 4.3.0 (the tested releases), Python 3.13 or 3.14 (tested), a JDK >= 17 (tested on 21). Another
  PySpark 4 release runs the same way, untested: `pythscribe.data.spark.host_record()` names the installed version
  and says "version not in the tested list" for it;
- pandas 3.0.x (the engine's pandas range) and pyarrow; polars for `map_in_arrow`;
- `pythscribe` installed on every executor (each Python worker compiles the kernel once, on first use).

PySpark 4 prints a `FutureWarning` that it "does not yet fully support pandas >= 3.0.0"; the forms below are tested
with pandas 3.0.

## The two forms

```python
from pythscribe.data import spark as ps

def payoff(balance: float) -> float:
    months = 0
    b = balance * 100.0 + 1000.0
    while b > 0.0 and months < 600:
        b = b * 1.01 - 50.0
        months += 1
    return float(months)

# 1. a scalar pandas UDF
df.select("id", ps.pandas_udf(payoff)("x").alias("months"))

# 2. mapInArrow: the `keep` columns pass through unchanged, the result is `alias`
ps.map_in_arrow(df, payoff, "x", keep=["id"], alias="months")
```

| | `pandas_udf(fn, returnType=None, *, fallback=None, fuel=None)` | `map_in_arrow(df, fn, column, *, alias="r", keep=(), returnType=None, fallback=None, skip_nulls=True, fuel=None)` |
|---|---|---|
| returns | a PySpark scalar `pandas_udf` | a DataFrame: `df.select(*keep, column).mapInArrow(...)` |
| what each batch goes through | the pandas Series entry (`wasm(fn)(series)`) | the polars Series entry (`wasm(fn)(pl.Series)`) |
| the result equals | `F.pandas_udf(lambda s: s.map(fn), returnType)` | the same `mapInArrow` with polars' `map_elements(fn, skip_nulls=...)` |
| nulls | Spark's own conversion to pandas: a null `double` arrives as `nan`, a `long` column with a null arrives as `float64`, a null `string` as `nan` (pandas 3 builds a string column as its `str` dtype, whose missing value is `nan`), a null `boolean` as `None` | skipped by default (polars' rule); `skip_nulls=False` passes `None` to the kernel |

The result's type is the kernel's return annotation: `-> int` is `LongType`, `-> float` `DoubleType`, `-> bool`
`BooleanType`, `-> str` `StringType`. Pass `returnType=` only to state the same type; a different type, a missing
annotation with no `returnType`, or any other Spark type is refused with a `ValueError` before Spark runs.
`map_in_arrow` always needs the annotation (its result column is the engine's, never converted). `pandas_udf` also
accepts `returnType=` alone for an unannotated function (or a lambda). The engine compiles only annotated kernels, so
such a function runs on CPython: with the fallback warning under the default, failing the job under
`fallback="raise"`. Spark converts its result exactly as for the plain `pandas_udf`.

A `nan` returned by the kernel through `pandas_udf` is written by Spark as a SQL `NULL`, exactly as the plain
`pandas_udf` writes it (Spark's pandas-to-Arrow conversion); `map_in_arrow` keeps it a `nan`.

An `int` result outside the 64-bit range (Python's `int` has no bound) is refused with `WasmOutputOverflow`, never
wrapped. The plain `pandas_udf` differs by release: PySpark 4.3.0 raises too
(`spark.sql.execution.pandas.convertToArrowArraySafely` is on by default), while PySpark 4.0.5 has it off by default
and writes the wrapped value (2**63 becomes -2**63).

## Fallback

The same contract as `engine=wasm` everywhere:

- **default** (`fallback=None`, i.e. `"python"`): a kernel that cannot be compiled runs on CPython inside the
  worker, with a `WasmEngineFallbackWarning` in the executor's log, and gives the plain form's result;
- **`fallback="raise"`**: the Spark job fails with the engine's `WasmEngineRefusal`.

Both forms call the function once per element, never with a row, so the CPython run is always the plain form's
element-wise call (`s.map(fn)`, or polars' `map_elements`). That holds whatever the executor can or cannot read from
the function: no compiler on the executor (for example `PYTHSCRIBE_NO_JIT=1`), no annotations or only a return
annotation, a lambda or a closure, a function with no source file, or a body the engine refuses (for example one that
reads an attribute of its argument).

A data refusal (for example an `int` result outside int64, `WasmOutputOverflow`) always fails the job, in both modes,
and a Python exception raised by the kernel for a row fails it with CPython's exception for that row: the same as
the plain form raises.

### How the kernel reaches the executors

The function travels inside the Spark UDF exactly as for the plain form (PySpark's cloudpickle: by reference when its
module is importable, by value otherwise), beside the kernel text the driver read for it. Each executor binds the text
to the function **it** resolved before compiling: an importable function compiles from the executor's own copy of its
module (so a driver and an executor with different versions of the module give the executor's values, as the plain
form does), and the driver's text is used only when it compiles to exactly the executor's function. A function with
no compilable form there (a lambda, a closure, a text that is not the function's) runs on CPython under the default
fallback and fails the job under `fallback="raise"`. A function decorated with `@ps.pandas_udf` is supported.

The objects that carry the kernel to the executors (`Shipment`, and the executor-side `WorkerUdf` built from it)
are internal. Their state is fixed when they are built, from what you passed to the Spark entry: the internal
objects and their classes refuse every write, and only deeper patching of the library itself is outside the contract
(see [known limitations](known-limitations.md)).

Nothing about the function is kept across Spark tasks: Spark deserialises the UDF per task, so each task has its own
function object (and its state), options, warnings and counters, also on a reused Python worker. Only the compiled
module is reused within a worker, keyed by the compiler and the exact text bound in that worker.

### Column types

| Spark SQL type of the argument column | what happens |
|---|---|
| `ByteType`, `ShortType`, `IntegerType`, `LongType`, `FloatType`, `DoubleType`, `BooleanType`, `StringType` | compiled |
| `DecimalType`, `DateType`, `TimestampType`, `TimestampNTZType`, `BinaryType`, `ArrayType`, `MapType`, `StructType`, `NullType` (or a column with no value), any other type | refused before any data is read (`spark-kind-unsupported`): the batch runs on CPython with the plain form's result under the default fallback (with the warning); the job fails under `fallback="raise"` |

### Spark 4.3 query forms

On PySpark 4.3.0 both forms were run inside `LEFT ASOF JOIN`, a lateral `JSON_TABLE`, a multi-array
`UNNEST ... WITH ORDINALITY` (with `NULL` elements and a `NULL` array), a ZIP archive read and a plain scan, over
`int`, `float`, `bool` and `string` columns with nulls, with single-task execution off and on: every row equals the
plain `pandas_udf` / `mapInArrow`. An `int` column that holds a null reaches a `pandas_udf` as `float64`, so an `int`
kernel is refused there (`kernel-not-compilable`) and the batch runs on CPython under the default fallback. The kernel
is compiled once per Python worker. Single-task execution does not change a plan that holds a Python UDF: Spark keeps
the exchange for it.

## Not supported in this preview

- running the kernel inside the JVM with no Python worker (PyFlink has its own entry: [flink.md](flink.md));
- `mapInPandas`, grouped-map and aggregate (`GROUPED_AGG`) pandas UDFs, kernels over several columns;
- compiling struct, array, map, decimal, date, timestamp and binary columns (they run on CPython, above);
- Spark Connect, and any deployment other than local mode is untested;
- Python < 3.11 and pandas 2.x.
