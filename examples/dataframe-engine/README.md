# The data-engine demos

Every demo of the data engine lives in this folder. They all import their functions from ONE module, `kernels.py`
(plain Python), and run them on ONE dataset, loaded by `data.py`; `spark_4_3.ipynb`, which measures the Spark entry on
generated numbers, takes its kernels from `spark_4_3_kernels.py`. The notebooks differ only in their environment and
Jupyter kernel; each is committed executed, top to bottom, with its outputs, and its run log (`<notebook>.run.log`)
names the host, the versions and the command.

## The dataset: NYC TLC Yellow Taxi trips, plus a SYNTHETIC phone column

`data.load_trips(n=10_000_000, *, cache_dir=None)` returns the first `n` rows of the NYC Taxi & Limousine Commission's
Yellow Taxi trip records ([TLC trip record data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page)): the
2023 months for 10M rows, 2021 to 2023 for 100M, in a fixed order (month by month, each file in its own row order).
The data is the TLC's, published under the City of New York's
[terms of use](https://www.nyc.gov/home/terms-of-use.page). It is never committed here: `load_trips` downloads each
monthly Parquet file it needs from the TLC's own source
(`https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_YYYY-MM.parquet`) into your cache directory
(`~/.cache/pythscribe-demos/tlc`, `%LOCALAPPDATA%\pythscribe-demos\tlc` on Windows, or `cache_dir`), checks it against
`data_manifest.json` (url, sha256, rows) before reading it, and refuses a file that does not match. The manifest's
checksums are written by `python data.py --pin` on a machine that reaches the source; `python data.py --check`
re-verifies the cached files.

- **`rider_phone` is SYNTHETIC.** The TLC records carry no rider data. `load_trips` adds a generated, seeded phone
  column of the same length: about ten messy formats of a North-American number (spaces, dashes, dots, parentheses,
  `+1` / `001` / `1` prefixes, an `x` extension, padding), about 2% `None` and about 1% invalid entries. The same seed
  gives the same column. It exists to demonstrate string cleaning; it describes no real person.
- **The synthetic substitute.** On a machine that cannot reach the TLC source, `load_trips(n, source="synthetic")`
  builds a seeded, schema-faithful synthetic trips table (the same columns, dtypes and missing-value pattern). It is
  never chosen silently: `load_trips` raises `TripsUnavailable` when the TLC files cannot be fetched or verified, and
  every notebook and app prints the source it used (`data.source_label(df)`) as its first output line. A run on the
  substitute says SYNTHETIC SUBSTITUTE there; its numbers describe generated values, not the city's taxi trips. The
  notebooks read the source from `DEMO_TRIPS_SOURCE` (default `tlc`: the cached, verified TLC files) and the size
  from `DEMO_TRIPS_N`. A section that needs months the manifest does not pin (`data.tlc_pinned(n)`) says so and is
  not run; nothing is substituted.
- **`trip_id`.** Every frame `load_trips` returns starts with `trip_id` (int64, 0 to n-1: the row's position in the
  load order). Every notebook and app carries it through each engine and shows results joined to their inputs BY
  `trip_id` (`align.py`), never by position: an engine does not promise input order (Spark returns rows in partition
  order). Each shown result is recomputed by CPython from the shown inputs, and the same results pasted by position
  are the check's paired control, which must fail.

| notebook / app | what it shows | environment | Jupyter kernel | also needs |
|---|---|---|---|---|
| `data_engine.ipynb` | the shared dataset at 10M rows on pandas and polars and 100M on polars (section 5b): the four kernels, `engine=wasm` vs `engine="python"` equal on every row, the regex twin falling back, one timing table from `records/`; plus the engine's contract on small frames: `Series.map` / `DataFrame.apply(axis=1)` / polars `map_batches`, parsing, missing values, the refusals and the fallback, timing with an A/A repeat | `envs/data_engine.txt`, Python 3.11 to 3.14 (run on 3.14.7) | `pythscribe-data-engine` | the pyths compiler (bundled in a wheel) |
| `spark_demo.ipynb` (PREVIEW, [`docs/spark.md`](../../docs/spark.md)) | `pythscribe.data.spark.pandas_udf` and `map_in_arrow` on a local Spark session, equal to the plain PySpark UDF; the row kernels `tip_pct` / `trip_minutes` through the pandas entry inside a plain `mapInArrow` (the Spark entry compiles one-column kernels); the regex twin falling back in the workers, one warning per worker process; timing with the JVM-to-Python crossing included | `envs/spark.txt`, Python 3.11 to 3.13 (run on 3.13) | `pythscribe-spark` | a JDK >= 17 on the PATH |
| `spark_4_3.ipynb` (PREVIEW, [`docs/spark.md`](../../docs/spark.md)) | the numbers on PySpark 4.3.0, `local[2]` on one machine: the versions it ran on; one rule (`rule16`) as `ps.pandas_udf`, the plain `pandas_udf`, the plain `udf` and a SQL expression at 100,000 and 2,000,000 rows (medians of 7 runs, the A/A figure beside every ratio, every arm's rows equal to CPython's); the engine UDF inside `LEFT ASOF JOIN`, `JSON_TABLE` and `UNNEST ... WITH ORDINALITY`, equal to the plain UDF in the same query, NULLs included; compiled once per worker; tables printed from `records/spark_4_3_*.jsonl` | `envs/spark.txt` (installs PySpark 4.3.0), Python 3.11 to 3.13 (run on 3.13); the `spark_demo.ipynb` install and kernel lines below | `pythscribe-spark` | a JDK >= 17 on the PATH |
| `flink_demo.ipynb` ([`docs/flink.md`](../../docs/flink.md)) | `pythscribe.data.flink.udf` with `func_type="pandas"` and `"general"` on a local table, equal to plain PyFlink; the row kernels through the pandas entry inside a plain vectorised UDF; the numeric-only boundary (`flink-kind-not-numeric`) with the regex twin's warning counted in the worker; timing | `envs/flink.txt`, Python 3.12 (PyFlink's floor) | `pythscribe-flink` | a JDK on the PATH |
| `jit_comparison.ipynb` | the same kernels through CPython (the oracle), `engine=wasm`, `numba.njit`, pandas `engine="numba"` and `bodo.jit(spawn=False)`: every kernel x engine cell recorded against CPython (match / refused / diverges / inconclusive, `records/jit_comparison/cells.jsonl`) and timed; AUTHORED kernels on a real dataset, not a mined corpus | `envs/jit.txt` (Numba 0.61.0, pandas 2.2), Python 3.11 to 3.13 (run on 3.13); the Bodo arm: `envs/jit_bodo.txt` in a second venv | `pythscribe-jit` | `JIT_BODO_PYTHON` |
| `streamlit_app/browser_app.py` | a slice of the trips (`DEMO_BROWSER_ROWS`, default 20000, shown on the page) filtered and computed **in the browser tab**: `tip_pct`, `trip_minutes`, `fare_months` and `clean_phone_s` compiled, fare / hour / payment controls, no Streamlit rerun, no network request, each row compared with CPython by `trip_id`; `clean_phone_re` shown refused for the browser and computed by the server's CPython fallback | the Streamlit app's line below | | |
| `streamlit_app/app.py`, `gradio_app/app.py` | **on the server**: the trips (`DEMO_TRIPS_N`, default 10M) filtered by fare range, pickup hour and payment type, then `tip_pct`, `trip_minutes`, `fare_months` and `clean_phone_s` with `engine=wasm` over every matching trip, the rows shown checked equal to `engine="python"`, and `clean_phone_re` shown falling back with its warning; plus the edited-table cleaner (the sections below) | the lines below | | |

Each notebook in its own venv, from the repository root (`<venv>` is that venv's directory), then run it from
`examples/dataframe-engine/` with its kernel:

```
pip install -e . -r examples/dataframe-engine/envs/data_engine.txt
python -m ipykernel install --user --name pythscribe-data-engine

pip install -e . -r examples/dataframe-engine/envs/spark.txt
python -m ipykernel install --user --name pythscribe-spark

pip install -e . -r examples/dataframe-engine/envs/flink.txt
python -m ipykernel install --user --name pythscribe-flink

pip install -e . -r examples/dataframe-engine/envs/jit.txt
python -m ipykernel install --user --name pythscribe-jit
```

`jit_comparison.ipynb`'s Bodo arm runs in a second venv: install the packages of `envs/jit_bodo.txt` into it (Bodo
2026.8 requires numba >= 0.62, so it cannot share `envs/jit.txt`'s Numba 0.61.0), and set `JIT_BODO_PYTHON` to that
venv's Python before starting Jupyter. Without it the notebook records every Bodo cell as `inconclusive`.

The in-tab app compiles `clean_phone_s`, `fare_months`, `tip_pct` and `trip_minutes` once per server process and
sends the modules with the page, with a slice of the trips (`DEMO_BROWSER_ROWS` rows, default 20000; the page shows
the size). The controls (fare range, pickup hour, payment type, how many rows) then run the kernels over the rows
inside the tab, through the same FFI shim the Gradio and Streamlit adapters use. The tab calls a kernel with scalar
arguments, so a row kernel is compiled from its own source with `row["<field>"]` replaced by one parameter per field
(the page shows the compiled text). `clean_phone_re` cannot be compiled for the browser (`re`, `.lower()`): the page
shows the compiler's refusal, and that column is computed on the server through `engine=wasm`, which runs it on
CPython with one `WasmEngineFallbackWarning`. Every app reads `DEMO_TRIPS_SOURCE` (`tlc` or `synthetic`) and
`DEMO_TRIPS_N` (the server apps' rows, default 10M) and shows the data source and the SYNTHETIC phone label:

```
streamlit run examples/dataframe-engine/streamlit_app/browser_app.py
```

## On every platform, and what each notebook records

The notebooks run on Windows, Linux and macOS. Memory readings go through `machine.py`, which reads each platform's
own source (`resource` and `os.sysconf` on Linux and macOS; `GetProcessMemoryInfo` and `GlobalMemoryStatusEx` on
Windows) and prints "unavailable" with the reason where a platform does not provide one, instead of failing.

Every engine entry a notebook or app shows (`s.map(f, engine=wasm)`, `df.apply(f, axis=1, engine=wasm)`, polars
`map_batches(wasm(f))` on a column and on a struct, `wasm(f)(s)` / `wasm(f)(df)`, Spark's `ps.pandas_udf` and
`ps.map_in_arrow`, Flink's two `flink.udf` forms, the row kernels inside Spark / Flink UDFs, the apps' trips filter and
the in-tab app) is checked for four facts, each observed on a run of THAT entry (`props.EntryMatrix`, one record per
entry and fact in `records/<notebook>_entries.jsonl`, `records/jit_comparison/entries.jsonl` for the JIT notebook):

* the compiled kernel ran (`clean_phone_s`, `fare_months` or `tip_pct` with `fallback="raise"`: the engine's own
  counters moved, nothing fell back);
* the twin the engine does not compile (`clean_phone_re`; `tip_pct_fsum` for the row kernels) ran on CPython under the
  default fallback: counted for that entry by `fallback_report()`, with exactly one `WasmEngineFallbackWarning` naming
  the kernel, the entry and the reason in each process or worker task that ran it;
* under `fallback="raise"` the twin is refused (`WasmEngineRefusal`);
* both results equal the plain Python function's.

Each fact's paired control is the entry with the engine bypassed (the plain function in its place, observed the same
way): nothing compiles, falls back or refuses, so the check must fail; the equality's control is one result cell
changed. In Spark and Flink the facts are observed in the workers; the pandas and polars entries run each call in a
new process, since the engine warns once per kernel and reason in a process. `rows_aligned` (control: the results
pasted by position) is recorded per notebook in `records/<notebook>_properties.jsonl`. A record whose fact does not
hold, or whose control does not fail, stops the notebook. The engine's messages are printed through `props.shown`,
which replaces the project's internal reference labels in them with plain wording and keeps every refusal key.

The older WebAssembly demo notebooks (`examples/wasm-use-cases/`, `demos/`) stay where they are, for reference.

## Clean an edited table on the server with `engine=wasm` (Gradio and Streamlit)

Two small apps, one handler (`pipeline.py`). You edit a messy customer table in the browser (`gr.Dataframe` /
`st.data_editor`) and press **Clean**; the server runs, on the table as you edited it:

| step | call | kernel |
|---|---|---|
| clean the phone column (pandas) | `df["phone"].map(clean_phone_s, engine=wasm(fallback="python"))` | `clean_phone_s(raw: str) -> str \| None` |
| a row total (pandas) | `df.apply(order_total, axis=1, engine=wasm(fallback="python"))` | `order_total(row) -> float` |
| clean the phone column (polars) | `pl.col("phone").map_batches(wasm(clean_phone_s, fallback="python"), return_dtype=pl.String)` | the same `clean_phone_s` |

The kernels are plain Python (`kernels.py`); `engine=wasm` compiles each from its own source and runs it over the
whole column in one batch call per step: on the initial table, `clean_phone_s` makes 2 batch crossings (the pandas
step and the polars step) of 10 rows each and `order_total` makes 1 crossing of 10 rows. The app shows these counters
in its status line and in the stats JSON under the result.

```
pip install -e .[gradio,streamlit] -r examples/dataframe-engine/requirements.txt
python examples/dataframe-engine/gradio_app/app.py
streamlit run examples/dataframe-engine/streamlit_app/app.py
```

One framework only: `pip install -e .[gradio] -r examples/dataframe-engine/requirements.txt` (the Gradio app) or
`pip install -e .[streamlit] -r examples/dataframe-engine/requirements.txt` (the Streamlit app); the handler alone,
without a framework: `pip install -e . -r examples/dataframe-engine/requirements.txt`, then `import pipeline` from
`examples/dataframe-engine`. Each app's dependencies are declared once, in `demo_deps.py`: its framework (installed
by the extra) plus pandas, polars and pyarrow (`requirements.txt`). The handler converts between pandas and polars,
polars needs pyarrow for that, and neither Gradio nor polars requires it. If any of these is missing, the app refuses
at start with one message naming it and that app's install line above, instead of failing inside the Clean handler.
The Gradio app exits; the Streamlit page shows only that error (or, if streamlit itself is missing, the script exits
with it); and `import pipeline` raises `DemoDependencyMissing`. `tests/pythscribe/test_e2r7_deps.py` checks these
install lines, `requirements.txt`, the extras and the apps' imports against `demo_deps.py`, and runs each app with
each of its packages missing.

## Without a compiler

`fallback="python"` is `engine=wasm`'s default (spelled out above). When no compiler is available (`PYTHSCRIBE_NO_JIT=1`,
or the `pyths` compiler is missing or the wrong version) the app still answers: each of the three steps runs on
CPython and returns exactly `engine="python"`'s result (dtypes included), the engine raises a
`WasmEngineFallbackWarning` naming the kernel, the entry and the reason (`compiler-unavailable`), and the app's status
line says so in place of the crossing counts:
`WARNING: engine=wasm fell back to CPython for clean_phone_s x2 (compiler-unavailable), order_total x1
(compiler-unavailable); the result is engine="python"'s.`, followed by the warnings' text. The stats show 0 batch
crossings and the number of CPython calls (`fallbacks`). The warning is raised once per kernel and reason in a server
process, so a later click shows the counters and the reason but no new warning text.

## Scope, stated exactly

- Everything runs **on the server**. Running `engine=wasm` over a DataFrame inside the browser tab is not in this
  release.
- `clean_phone_s` is built only from what the engine compiles (`strip` with explicit characters, `in` over a str,
  `join` over a generator, `find`, `startswith`, slicing). Its rule, in order: (1) of the text, only the ASCII
  digits `0`-`9` count and every other character is discarded (a tab, a `/`, a letter, a digit of another script
  such as the full-width `５`); when exactly ten remain the row is `+1-AAA-EEE-LLLL`; (2) otherwise an extension from
  the first `x` or `X` on is cut, and a `1` prefix of eleven digits or a `001` prefix of thirteen is dropped; (3)
  anything else is `None`. Step 1 is the earlier release's whole rule, so every phone it cleaned is cleaned to the
  same value. Unicode-digit cleaning (reading `５` as 5) is not claimed. `clean_phone_re` is the same cleaning written
  with `re` and `.lower()`; the engine runs it on CPython (the fallback warning). CPython and the engine agree on
  each of these:

  | `raw` | `clean_phone_s(raw)` |
  |---|---|
  | `"(555) 123-4567"` | `"+1-555-123-4567"` |
  | `"\t555-246-8100\t"` | `"+1-555-246-8100"` |
  | `"555/246/8100"` | `"+1-555-246-8100"` |
  | `"５555-246-8100"` | `"+1-555-246-8100"` |
  | `"Tél ☎ ５ 555-246-8100 é"` | `"+1-555-246-8100"` |
  | `"+1 555 246 8100"` | `"+1-555-246-8100"` |
  | `"001 555 246 8100"` | `"+1-555-246-8100"` |
  | `"555-246-8100 x12"` | `"+1-555-246-8100"` |
  | `"５55-246-8100"` | `None` |
  | `"５５５１２３４５６７"` | `None` |
  | `"٥٥٥١٢٣٤٥٦٧"` | `None` |
  | `"555-246-81000"` | `None` |

- Missing values: the handler reads the text columns as pandas' `str` dtype, so a missing phone (`None` or `nan`)
  reaches the kernel as `nan`, and `raw.strip` raises `AttributeError`, which the kernel catches: `None`, as in
  CPython. What the result columns then hold depends on the table, because pandas infers the dtype of
  `Series.map`'s result from the values returned. The engine returns exactly what pandas' own `s.map(f)` returns and
  the handler does not convert it, so both paths give (CPython 3.14.7, pandas 3.0, polars):

  | phones in the table | `phone_clean` (pandas) | polars `phone` | `phone_clean_pl` (shown) |
  |---|---|---|---|
  | at least one cleaned | `str`, each `None` stored as `nan` | `String`, each `None` a null | `object`, each null `None` |
  | none cleaned (every phone invalid or missing) | `object`, each `None` kept as `None` | `String`, each `None` a null | `object`, each null `None` |
  | no rows (an empty table) | `str`, no cell | `String`, no cell | `object`, no cell |

  On an empty table pandas and polars call no function, and neither does the engine (0 batch crossings).

  A missing number makes the row total `nan` (`float64`), with CPython's sign: the engine keeps the sign of a NaN
  through the arithmetic, so a `-nan` typed into a number cell gives a `-nan` total, as in CPython, and a fresh NaN
  (`inf * 0.0`, for example `qty` = `inf` and `unit_price` = `0`) has the CPU's sign on both paths (`-nan` on x86,
  `+nan` on ARM). `tests/pythscribe/test_e2r4_sweep.py` checks the sign of every zero and NaN total, cell by cell;
  its two classes of pinned sign differences are empty.

## What the e2e checks (`tests/pythscribe/test_e2e_dataframe_apps.py`)

For each app, Playwright makes two edits, each changing its cell: José's phone retyped as non-ASCII text around ten
ASCII digits (`" 555.987.6543 "` -> `"Tél ☎ ５ 555-246-8100 é"`), and Ada's unit price (`9.5`) cleared; then clicks
Clean. The test asserts:

- the frame the handler received equals the initial table except at exactly those two cells, which hold the new
  values (a dropped edit fails);
- the handler's real output frames equal `clean_table(<that frame>, "python")` (pandas `s.map(f)`,
  `df.apply(f, axis=1)`, polars `map_elements`) under `pandas.testing.assert_frame_equal(check_exact=True)` and
  `polars.testing.assert_frame_equal(check_exact=True)` (values, dtypes, index, column order), plus an explicit
  dtype list, plus, per cell, the kind of every value: `None`, `nan`, `pd.NA` and `pd.NaT` are told apart (the frame
  equality alone treats `None` and `nan` in an `object` column as equal), in pandas and in polars before and after
  `to_pandas()`; and the page shows the reference's dtypes and cells;
- the engine path was taken: the crossing counts above, 0 fallbacks, no warning.

Paired controls, each RED on the check it guards: `PYTHSCRIBE_NO_JIT=1` (the same values, the engine-path check
fails, and the page shows the fallback warning), a mutant kernel (the value check fails), a `total` column returned
as `object` with the same values (the dtype check fails), one `None` returned as `nan` (the cell-kind check
fails), and a dropped edit (the edit check fails). Without a browser, `tests/pythscribe/test_e2r3_findings.py` runs
the handler on the engine over a table where no phone is cleaned (every phone `"bad"`, and every phone missing) and
over an empty table, and checks the table above; a handler that forced `phone_clean` to `str` fails it.
`tests/pythscribe/test_e2r4_sweep.py` generates its cases: each edge cell of a catalogue (`None`, `nan`, `-nan`,
`pd.NA`, `pd.NaT`, a polars null, `''`, `-0.0`, `0.0`, `inf`, `-inf`, a big int, non-BMP, lone-surrogate and NUL
text, `True` / `False`) in each column, at three rows, in a pandas table and in a polars table converted with
`to_pandas()`, plus the empty tables. For each case it compares the engine with `engine="python"` cell by cell (value,
type, missing-value kind, `repr` and the sign of zero and NaN) on every output, and checks that the engine made batch
crossings with no fallback. A handler that flips the sign of a zero or NaN total, or shows a `None` as `nan`, turns it
RED. A lone surrogate in a text cell depends on pandas' string storage (`pd.options.mode.string_storage`; pandas
uses `pyarrow` when pyarrow is installed, `python` otherwise), and the test runs both: with `pyarrow`, `astype("str")`
raises `UnicodeEncodeError` on both paths; with `python`, a surrogate `name` passes through unchanged on both paths,
and a surrogate `phone` makes `pl.from_pandas` raise `UnicodeEncodeError` on both paths before any kernel runs. A
polars table cannot hold a lone surrogate (its constructor raises `UnicodeEncodeError`). Given a lone surrogate
directly (a `python`-storage `str` Series), `Series.map(clean_phone_s, engine=wasm)` raises `WasmEngineRefusal`
(not valid UTF-8, N-7) under both `fallback="python"` and `fallback="raise"`, where CPython returns
`"+1-555-123-4567"`.
