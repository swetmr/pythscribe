# PyFlink UDFs with `engine=wasm`

`pythscribe.data.flink` runs the body of a numeric PyFlink Python UDF as a compiled WebAssembly kernel inside the
Flink Python worker. Every result equals what the same function computes without the engine; anything the engine
does not compile runs on CPython, with a warning.

```python
from pyflink.table import DataTypes
from pythscribe.data import flink

@flink.udf(result_type=DataTypes.DOUBLE(), func_type="pandas")   # recommended: one kernel call per Arrow batch
def payoff(x: float) -> float:
    t = x
    for i in range(64):
        t = t * 0.5 - i if t > 100.0 else t * 1.01 + 0.25
    return t

table.select(payoff(col("price")))
```

`flink.udf(f, result_type=..., func_type="general" | "pandas", input_types=..., name=..., deterministic=...,
fallback=None | "raise", fuel=None)` is a drop-in for `pyflink.table.udf.udf`. Use it as a decorator (above) or as a
call (`flink.udf(f, result_type=...)`).

## What runs compiled

* **Numeric columns only**: `TINYINT` / `SMALLINT` / `INT` / `BIGINT`, `FLOAT` / `DOUBLE`, `BOOLEAN`, with or without
  `NULL`. Strings, decimals, temporal and nested values are refused with a named reason
  (`flink-kind-not-numeric`) and run on CPython.
* **`func_type="pandas"`** (vectorised): write the body **element-wise** (`x: float -> float`). The UDF computes
  exactly `s.map(f)` over the Series PyFlink hands it, crossing into the kernel once per batch. A body that takes
  several columns runs on CPython over every column, row by row (`flink-multi-column`).
* **`func_type="general"`** (scalar): `f(*row)` per row. A row holding `NULL` runs on CPython, as PyFlink calls it.
  Multi-argument bodies compile.
* A result the vectorised form does not assemble (a non-numeric value, or `None` for some row) runs on CPython
  (`flink-result-missing`).

## How the UDF reaches the workers

The UDF travels to each Python worker the way PyFlink ships any UDF: your function itself, pickled by PyFlink (by
reference when the workers can import it, by value otherwise). Next to it travels the function's source text, read
on the client. **Each worker checks that text against the function it actually loaded** before compiling anything:
it reads its own copy of the source when it can; otherwise it compiles the shipped text and requires it to produce
exactly the bytecode of the loaded function. If a worker's module differs from the client's, the worker compiles its
own version or refuses (`source-stale`). It never compiles text that does not match the function it runs.

Whenever a worker refuses (no source, a closure or lambda, a kind it does not read, a compile refusal, a module that
rebinds a name the kernel relies on), the row or batch runs **your shipped function** on CPython. The result is the
same as plain PyFlink's, including the function's globals and closure. You get one `WasmEngineFallbackWarning` per
UDF and reason. With `fallback="raise"`, the refusal raises instead, and the Flink job fails with its reason.
Errors in the data (a row that raises, an int64 overflow) never fall back: they fail the job like the plain UDF's
exception would.

A decorated function (`@flink.udf(...)` over `def`) compiles. A decorated function that calls itself by name is
refused, because inside its body the name refers to the PyFlink UDF object, not to the function.

The objects that carry the UDF to the workers (`Shipment`, and the worker-side `WorkerUdf` built from it) are
internal. Their state is fixed when they are built, from what you passed to `flink.udf(...)`: the internal
objects and their classes refuse every write, and only deeper patching of the library itself is outside the contract
(see [known limitations](known-limitations.md)).

Each worker process caches compile results by (compiler, source text, column types), so a kernel compiles once per
worker process however many bundles or tasks reuse it. Nothing else is shared between deserialised UDFs: options,
counters and warnings belong to each one.

Every decision the engine remembers about your function (the source text bound to it, its compiled kernels, a
refusal) is used only while the function is in the state it was made for. If the function's code, defaults or
closure change, or a name the kernel uses (`abs`, `math`) is rebound in its module, the next call decides again:
it rebinds and recompiles, or falls back to CPython. The same holds on the driver: the text sent to the workers is
bound to the function as it is when the job is submitted, not when the UDF was created.

## When it pays off (measured)

A local Flink job (batch mode, parallelism 1, Python workers as processes; Python 3.12, PyFlink 2.3, pandas 2.2) runs
`SUM(udf(x))` over 1 or 2 million rows, comparing the engine UDF with the plain PyFlink UDF of the same form. The
kernels are loops of `w` float iterations with a branch. "CPython body" is what the body costs per row on CPython
alone. Every job runs after a warm-up job, with both arms' sums equal. The table pools two measurement sessions (3 or
5 timed runs per arm at 1 million rows, 5 at 2 million); "each run" lists every measured median, and the last column
counts, over all pairs of one engine run and one plain run of the same level, how often the engine run was faster.

| `w` | CPython body, µs/row | median speed-up, end to end (each run) | engine run faster, of all run pairs |
|---:|---:|---:|---:|
| 0 | 0.11-0.14 | 0.91 / 1.00 | 15 of 34 |
| 1 | 0.17-0.20 | 1.09 / 1.00 | 15 of 34 |
| 2 | 0.21-0.29 | 0.97 / 1.03 | 18 of 34 |
| 4 | 0.23-0.29 | 1.01 / 1.02 | 25 of 34 |
| 8 | 0.31-0.37 | 0.98 / 1.00 | 16 of 34 |
| 16 | 0.51-0.80 | 0.97 / 1.03 / 1.00 / 1.02 | 51 of 84 |
| 24 | 0.67-0.77 | 1.05 / 1.09 | 46 of 50 |
| 32 | 0.88-1.03 | 1.05 / 1.08 / 1.08 / 1.13 | 84 of 84 |
| 48 | 1.38-1.91 | 1.28 / 1.34 | 49 of 50 |
| 64 | 1.49-2.03 | 1.27 / 1.36 | 34 of 34 |
| 128 | 2.78-2.93 | 1.55 / 1.50 | 34 of 34 |
| 256 | 5.41-6.64 | 2.49 / 1.94 | 34 of 34 |

In these measurements, below 0.77 µs/row of CPython body work the engine and plain runs overlap at 13 of 14 levels (median speed-ups 0.910x-1.093x); from 0.77 µs/row, every engine run is faster than every plain run at 12 of 14 levels; the exceptions are w=16 (2M rows: engine faster in 15 of 25 run pairs), w=48 (2M rows: engine faster in 24 of 25 run pairs); every engine run is SLOWER than every plain run at w=16 (1M rows); the best median speed-up is 2.49x (w=256, 5.41 µs/row).

PyFlink's own pandas-UDF transport costs about 4-5 µs per row in this setup. The engine can only remove the body's
cost, so:

* **Use `func_type="pandas"`** when the body does real per-row arithmetic, about **1 µs/row of CPython time or
  more** (dozens of loop iterations, a polynomial, a small simulation). The gain grows with the body's cost (about
  1.3x at 1.4-2 µs/row, 1.9-2.5x at 5-7 µs/row here). Below about 0.75 µs/row (a few arithmetic operations), expect
  no speed-up: the engine and plain runs overlap, and in one measured case the engine was slightly slower.
* **Do not use the engine with `func_type="general"`** unless the body is very heavy. The scalar form crosses into
  the kernel once per row, which costs about 110 µs per row here. It broke even only at about 100 µs/row of CPython
  body (`w` = 4096: 1.06x). At 5 µs/row it ran at 0.22x, more than four times slower than plain. The scalar form
  emits a `WasmGranularityWarning` that points at the batched form.
* The first job on a worker compiles the kernel (a fraction of a second per kernel and column type); later jobs reuse
  the on-disk module cache.

## Requirements

The entry is tested on apache-flink 2.3.1 (Python 3.12) and apache-flink 2.4.0 (Python 3.12 and 3.13), in batch and
streaming mode, with a JDK 21. PyFlink 2.3 installs on CPython 3.12 or older; PyFlink 2.4 also installs on 3.13 (with
pyarrow 18.1); neither installs on 3.14 (no wheel, and its pyarrow does not build from source there). PyFlink pins its
own pandas, pyarrow and numpy versions (pandas 2.2). The entry reads PyFlink's numpy-backed Series directly, so it
does not depend on the engine's pandas 3 readers. Another PyFlink release runs the same way, untested:
`pythscribe.data.flink.host_record()` names the installed version and says "version not in the tested list" for it.
Flink itself needs a JDK on the client and the workers. Nothing from PyFlink, pandas or numpy is imported until a UDF
is built or called.

PyFlink 2.4 adds a third scalar UDF kind, `func_type="arrow"` (pyarrow arrays in and out), and the `concurrency` and
`batch_size` arguments of `pyflink.table.udf.udf`. `flink.udf` does not offer them: it takes `func_type="general"` or
`"pandas"` (any other value is a `ValueError`) and the 2.3 arguments.
