# pythscribe — `@wasm` for ordinary Python

**One decorator. Your function stays Python. It runs compiled — in the browser tab, in-process on the
server (sandboxed, GIL-free, bit-for-bit), or as plain Python when nothing is built — and you can always
tell which.**

```bash
pip install pythscribe               # everything: the @wasm decorator, the compiler, the wasm runtime, both adapters
pip install pythscribe[gradio]       # + Gradio (the custom component ships inside the wheel)
pip install pythscribe[streamlit]    # + Streamlit
pip install pythscribe[web-bundled]  # + a vendored Node for the `.ps` frontend tooling (uses system Node if present)
pip install pythscribe[pandas]       # + pandas 2.2.x or 3.0.x, the set `engine=wasm` runs compiled on (polars: [polars])
```

`@wasm` runs in-process (compiled to WebAssembly) out of the box — the wasm runtime ships in the base
install. Run `pyths doctor` to see what your machine can do (compiler, wasm runtime, Node, adapters).

```python
from pythscribe import wasm

@wasm
def dot(xs: list[float], ys: list[float]) -> float:
    acc = 0.0
    for i in range(len(xs)):
        acc = acc + xs[i] * ys[i]
    return acc
```

```bash
python -m pythscribe.build kernels.py   # compile each @wasm def with `pyths` -> __pythscribe__/<fn>/
```

Without the build step the function is still your function (plain Python). With it, the same call runs
the compiled kernel, and the decorator tells you which path ran:

```python
>>> from pythscribe import binding_of
>>> binding_of(dot).mode          # 'server' | 'browser' | 'fallback'
'server'
```

## The data engine: `engine=wasm` on pandas and polars

The per-row function you already pass to `Series.map` or `DataFrame.apply` is compiled to WebAssembly and run over
the whole column in one call. The function stays plain Python and the result equals `engine="python"` on every row.

It is part of the base install: `pip install pythscribe`, with the pandas (2.2.x or 3.0.x) or polars (1.20 or later)
you already have. On another pandas version the function runs as plain Python, with a warning. For text columns
also `pip install pyarrow`: without it a text function runs slower under the engine than as plain Python.

```python
import pandas as pd
from pythscribe import wasm

def tip_pct(row) -> float:                  # a row function
    fare = row["fare_amount"]
    if fare > 0.0:
        return row["tip_amount"] / fare * 100.0
    return 0.0

def fare_months(fare: float) -> float:      # an element function with a loop
    months = 0
    b = fare * 40.0
    while b > 0.0 and months < 120:
        b = b * 1.015 - 25.0
        months += 1
    return float(months)

df["tip_pct"] = df.apply(tip_pct, axis=1, engine=wasm)             # pandas 3.0
df["months"] = df["fare_amount"].map(fare_months, engine=wasm)     # pandas 3.0
df["months"] = wasm(fare_months)(df["fare_amount"])                # pandas 2.2 and 3.0
out = pl_df.select(pl.col("fare_amount").map_batches(wasm(fare_months), return_dtype=pl.Float64))   # polars
```

![Speed-up over plain Python, by kind of function](https://raw.githubusercontent.com/swetmr/pythscribe/main/demos/assets/speedup_wasm.png)

*Speed-up over plain Python, log scale; the function is unchanged for PythScribe, while NumPy and Numba need it rewritten.
Measured with the published 0.2.10 package on one Google Compute Engine c3-highmem-8 VM (8 vCPUs), Python 3.12; † marks 1M NYC taxi trips. Documentation, notebooks and the
chart's code: [repository](https://github.com/swetmr/pythscribe#the-data-engine).*

A function the engine cannot compile runs on CPython and returns exactly `engine="python"`'s result, with one
`WasmEngineFallbackWarning`; `engine=wasm(fallback="raise")` refuses instead.

Measured on 10 million rows with the published 0.2.10 package (median of 5 runs, on the same VM and Python 3.12 as
the chart; pandas 3.0.6, polars 2.2.0, a seeded synthetic stand-in for the NYC taxi trips; records in
[`examples/dataframe-engine/records/published_0.2.10/`](https://github.com/swetmr/pythscribe/tree/main/examples/dataframe-engine/records/published_0.2.10)):

| function | what it does | pandas, plain Python | pandas, `engine=wasm` | polars, plain Python | polars, `engine=wasm` |
|---|---|---|---|---|---|
| `tip_pct` | arithmetic on two columns of a row | 40.7 s | 0.27 s | 3.2 s | 0.35 s |
| `trip_minutes` | arithmetic on two columns of a row | 57.1 s | 0.30 s | 3.8 s | 0.41 s |
| `fare_months` | a loop of up to 120 steps per value | 17.1 s | 1.35 s | 16.8 s | 1.40 s |
| `clean_phone_s` | text cleaning with `str` methods | 18.8 s | 9.1 s | 17.6 s | 9.5 s |

The same run on Python 3.14 is recorded beside it; its timings are within 12% of these. Where vectorised NumPy can
express a function, NumPy is faster, and on a small table of cheap functions the engine's fixed cost per call shows.

<details>
<summary><b>Spark (preview)</b></summary>

```python
from pythscribe.data import spark as ps

df.select("id", ps.pandas_udf(fare_months)("fare_amount").alias("months"))        # a scalar pandas UDF
ps.map_in_arrow(df, fare_months, "fare_amount", keep=["id"], alias="months")      # mapInArrow
```

Tested in Spark local mode on PySpark 4.0.5 and 4.3.0:
[`docs/spark.md`](https://github.com/swetmr/pythscribe/blob/main/docs/spark.md).

</details>

<details>
<summary><b>Flink</b></summary>

```python
from pyflink.table import DataTypes
from pyflink.table.expressions import col as column
from pythscribe.data import flink

@flink.udf(result_type=DataTypes.DOUBLE(), func_type="pandas")   # one kernel call per Arrow batch
def payoff(x: float) -> float:
    t = x
    for i in range(64):
        t = t * 0.5 - i if t > 100.0 else t * 1.01 + 0.25
    return t

table.select(payoff(column("price")))
```

A drop-in for `pyflink.table.udf.udf`:
[`docs/flink.md`](https://github.com/swetmr/pythscribe/blob/main/docs/flink.md).

</details>

The reference sections below give the exact rules. The demos and their measured timings are in
[`examples/dataframe-engine/`](https://github.com/swetmr/pythscribe/tree/main/examples/dataframe-engine); the
timing table is in the [project README](https://github.com/swetmr/pythscribe#the-data-engine).

## Documentation & demos

- **Installation, supported platforms, and the full guide** — see the
  [project README](https://github.com/swetmr/pythscribe#readme) (Installation section).
- **Runnable demos** (Gradio and Streamlit, browser + server) —
  [`demos/`](https://github.com/swetmr/pythscribe/tree/main/demos).
- **The data engine** on pandas, polars, Spark and Flink —
  [`examples/dataframe-engine/`](https://github.com/swetmr/pythscribe/tree/main/examples/dataframe-engine),
  [`docs/spark.md`](https://github.com/swetmr/pythscribe/blob/main/docs/spark.md),
  [`docs/flink.md`](https://github.com/swetmr/pythscribe/blob/main/docs/flink.md).
- **Worked examples** (`@wasm` kernels, image preprocessing, typed arrays) —
  [`examples/`](https://github.com/swetmr/pythscribe/tree/main/examples).

## Licence

The pip package is **MIT** (`pythscribe/LICENSE`). The wheel bundles the `pyths` compiler binary
(`pythscribe/_bin/`, FSL-1.1-ALv2), so the wheel's licence expression is
`MIT AND LicenseRef-FSL-1.1-ALv2`; its `.dist-info/licenses/` carries both texts, the vendored runtime's
notice, a per-installed-path map, and the third-party notices of the crates linked into the binary.
Compiled output of your own code is yours.

## Reference

The exact rules, one section each.

<details>
<summary><b><code>math</code> results in a <code>@wasm</code> kernel</b></summary>

`exp`, `log`, `log2`, `log10`, `sin`, `cos`, `tan`, `asin`, `acos`, `atan`, `atan2`, `math.pow` and float `**`
run as the correctly rounded CORE-MATH routines compiled into the module, so a kernel can differ from your
CPython in the last bit where the platform libm is not correctly rounded. The committed divergence list is exact
over the test corpus only; other inputs can differ the same way. **A NaN result is always the positive canonical
NaN `0x7ff8000000000000`:** CPython on Windows keeps a NaN input's sign and payload, so `math.copysign(1, r)` and
`struct.pack("<d", r)` on a NaN result are the one observable that differs by design (`==`, `repr` and
`math.isnan` agree). See TRUST.md, "The CORE-MATH value contract".

</details>

<details>
<summary><b>What the Gradio and Streamlit adapters return</b></summary>

`pythscribe.gradio.dispatch` / `result_of` / `deadline_result` and `pythscribe.streamlit.dispatch` / `result_of` /
`deadline_result` cross these return types. On every path (the kernel in the browser tab, or the Python fallback on
the server after a missing artifact, a browser error, a malformed result or the deadline)
`result_of(...)["value"]` equals what CPython returns, type included, for a body that returns its declared type
(otherwise the result is a reported `TypeError`, below):

| kernel returns | `value` | in the browser tab |
|---|---|---|
| `float` | the exact float (`-0.0`, `inf`, `nan` and its sign included) | yes, for finite arguments. A non-finite float ARGUMENT (`inf`, `nan`, `-nan`) never enters the tab: it runs the Python fallback, so a NaN passed in keeps its sign as in CPython. A NaN COMPUTED by arithmetic in the tab (`inf - inf` from a finite argument) has an engine-defined sign: V8 (Chrome, Edge, Node) keeps the CPU's default NaN (sign SET on x86-64, as CPython there); JavaScriptCore and SpiderMonkey canonicalise it to the positive NaN. Pinned for V8 on x86-64 (`FRESH_NAN_PINS`); a later negation flips whichever sign it has, as in CPython (a `math` routine's NaN: above) |
| `int` | the exact int at any size (also past 2\*\*53 and past the 4300-digit `str()` limit) | yes. Past the i64 range the Gradio tab computes it exactly (the glue's arbitrary-precision JS twin); the Streamlit tab refuses it and the Python fallback answers. Never rounded |
| `bool` | `True` / `False` (never `1` / `0`) | yes |
| `str`, `str \| None` (`Optional[str]`) | the exact str (lone surrogates, non-BMP, NUL included), or `None` | yes, for a str the compiler admits. A lone surrogate differs per adapter: in Gradio the tab computes it (the WASM boundary refuses the str and the kernel's glue runs its compiled JS twin in the same tab: `path="browser-wasm"`, `python_calls=0`; a lone-surrogate result leaves the tab as its code points); in Streamlit the WASM boundary refuses a lone-surrogate argument and the Python fallback answers (`path="python-fallback"`) |
| `None` | `None` | yes |
| `int \| None`, `float \| None`, `bool \| None` (`Optional[...]`) | the value, or `None` | no: the compiler does not lower these yet, so the Python fallback runs |
| `list[int]`, `list[float]`, `list[bool]` | a `list` of exact elements | no: the compiler does not lower list returns yet, so the Python fallback runs |

Any other return type is refused at `dispatch` with a `TypeError`, on the browser path and the fallback alike.
The Python body must return exactly the declared type: a `-> int` kernel whose body returns `1.5` is reported
as a `TypeError` in the result, never converted. Values cross the JSON hop as a typed wire, in BOTH directions
(the arguments in the payload's `args`, the result in `wire`): a float as its IEEE-754 bits, an int as a signed hex
string (`0x1f`, `-0x1f`; exact at any size), a bool as `true` / `false`, a str as itself or, when it holds a lone
surrogate, as the list of its code points. The server rebuilds the result for the declared type on EVERY result it
returns; a result it cannot decode is refused with a `RuntimeError`, never returned as `None`. `bits` is set for a
`float` return only. The payload's own `value` field is for display only (`None` for an int past 2\*\*53 or a
non-finite float, U+FFFD for a lone surrogate).

An argument goes to the tab only when the tab takes it exactly: it is exactly its parameter's declared type (an
`int` for `x: int`, never `True`; a `float` for `x: float`, never `2`; a `list` for `xs: list[int]`, never a
tuple), a finite float, an int within 2\*\*53-1. Any other argument of a crossable type (a non-finite float, a larger
int, an `int` for a `float` parameter, a `bool` for an `int` parameter, an `int` / `float` / `str` / `list` subclass
instance, a tuple, `None`) runs the Python fallback on the server (`browser_refused` in the payload says why): the
body runs as CPython runs it, and the declared return type still applies, so `k(x: int) -> int: return x` called with
`True` or an `int` subclass instance reports `TypeError: ... declares -> int but its body returned bool` where CPython
returns the argument. An argument of a type that cannot cross at all (`bytes`, `bytearray`, `dict`, an object that
only defines `__index__`) is refused at `dispatch` with a `TypeError` (`args[0]: bytes is not a crossable argument
type`), on both adapters. A str argument with a lone surrogate is sent to the tab: Gradio computes it there (the
glue's JS twin), Streamlit's WASM boundary refuses it and the fallback answers.

**`client_side` (the in-tab scalar client) has NO fallback, by design.** `pythscribe.gradio.client_side(k)` runs the
kernel only in the tab, from Gradio input values, and returns its value (with `client.last.wire`, the same typed
wire) to the page. A kernel without a usable artifact is refused when the app is built (`RuntimeError: no usable
artifact ... the in-tab scalar client has no fallback by design`); that includes every kernel returning `int | None`,
`float | None`, `bool | None` or `list[...]` (the compiler does not lower those returns). For the return types it
crosses (`float`, `int`, `bool`, `str`, `str | None`, `None`) the value equals CPython's for inputs the kernel takes in
the tab; an input the tab cannot take exactly (an `int` past 2\*\*53-1 given as a JS number, a BigInt outside the i64 range, a
non-number for a `float`, a lone surrogate str) and a result outside the i64 range are reported as an `error (in-tab @wasm, NO fallback): ...` string, never a
different value.

</details>

<details>
<summary><b>When <code>@wasm</code> falls back to plain Python (and how to make that fatal)</b></summary>

If a `@wasm` kernel cannot run as WebAssembly in this process (no usable artifact and no compiler, a kernel the
compiler refuses, unreadable source, a toolchain failure, wasmtime missing), the Python body runs and pythscribe logs
ONE `WARNING` per (kernel source, reason) per process, naming the kernel and its reason code, e.g.
`` `price` fell back to plain Python [reason=not-compilable] ``. A kernel the compiler built but whose CORE-MATH
splice or publish gate refused it (a compiler defect) has its own code, `crm-publish-gate-red`, and an extra
`WARNING` at the compile: its `math` then comes from the platform libm, not the correctly rounded routines. The explicit opt-outs (`PYTHSCRIBE_MODE=fallback`,
`PYTHSCRIBE_DISABLE_ARTIFACTS=1`, `PYTHSCRIBE_NO_JIT=1`) log at `INFO` only. **`@wasm(mode="server")` (or
`PYTHSCRIBE_MODE=server`) is the strict switch:** a kernel that cannot run compiled raises `ModeError` at decoration,
and a call whose argument is not exactly the declared type (`2` for `x: float`, an `int` subclass or a NumPy integer
for `x: int`) raises `WasmEngineRefusal` with `reason` `argument-not-exact`. No call of the kernel runs its Python
body, by position or by keyword; only `run_python()`, which asks for the body by name, does. In the default mode a call
with an inexact argument runs the Python body and returns CPython's value, with no warning; the run records below show it.

The `WARNING` is emitted at the kernel's **first call**, not at decoration (the fallback is decided then: a kernel
with no pre-built artifact first tries compile-on-first-call). So a decorated kernel that is never called never
warns. This includes a sourceless kernel (a `.pyc`-only module, reason `unreadable-source`): earlier releases
warned at decoration; it now logs `INFO` at decoration and the coded `WARNING` at its first call. One exception:
when wasmtime is missing, the once-per-process "wasmtime is not available" warning fires at decoration and is that
kernel's coded warning (`[reason=no-wasmtime]`); its first call adds no second one.

</details>

<details>
<summary><b>Which calls ran compiled: <code>run_records()</code></b></summary>

`pythscribe.data.run_records()` lists how every call of this process ended, for `@wasm` functions and `engine=wasm`
alike, one row per (`function`, `entry`, `ended`, `key`) with its number of `calls`:

| `ended` | What happened |
|---|---|
| `value` | the compiled code returned the result. For an input with no rows, by default, there was nothing to compute |
| `raised` | the compiled code raised the function's own exception |
| `fallback` | the Python body answered; `key` says why |
| `refused` | no answer; `key` says why. An argument the compiled code cannot take is refused before it runs |
| `stopped` | the call reached a limit of its sandbox: the `fuel` you set, or the memory |
| `engine error` | the compiled code itself failed. Please report it |

The count follows what ran, not the mode you asked for: a call whose answer came from the Python body is `fallback`,
never `value`, also when your warning filter turns the fallback's warning into an exception. `discarded_attempts` counts
compiled runs thrown away because CPython then answered the call. `diagnostic_runs` counts runs of the Python body whose
value is not the answer: they learn CPython's exception, where a missing value came from, or (by default only) the shape
pandas gives an empty table. A column is one call. `run_records(reset=True)` clears the list after reading it.

These calls leave no record:
- a call that never reaches the function, such as one with a missing argument or an invalid `fuel`;
- `df.apply(f, axis=1, engine=wasm(...))`, or `axis=0`, on a table with no rows or no columns: pandas answers it without
  calling the engine, and calls `f` itself, whatever `fallback=` says. `wasm(f, fallback="raise")(df)` does not;
- by default, a polars struct column with no rows, when polars raises its own `ComputeError` because it cannot name the
  type of the result;
- a call ended by an interrupt or by an exception of the host that says nothing about the function;
- work done inside Spark or Flink workers, or in a browser.

`examples/checks/strict_demo.py` shows one call of each kind.

</details>

<details>
<summary><b><code>engine=wasm</code>: compiled where admitted, otherwise on CPython with a warning</b></summary>

On the data engine (`s.map(f, engine=wasm)`, `wasm(f)(s)` / `s.pipe(wasm(f))`, `df.apply(g, engine=wasm)`,
`pl.col(c).map_batches(wasm(f))`, `wasm(f)(pl.Series)`), a kernel the engine cannot **compile** runs on CPython by
default: the call returns exactly `engine="python"`'s result and emits one `WasmEngineFallbackWarning` per
(kernel, reason), naming the function, the entry and the reason, e.g. a `str` method that reads the Unicode database
(`.upper()`), `df.apply(axis=0)` or `raw=True`. Every such call is counted (`udf.fallbacks`,
`udf.last_timing["fallbacks"]`). `wasm(fallback="raise")` (`engine=wasm(fallback="raise")`) refuses instead
(`WasmEngineRefusal`), on every entry that reaches the engine: a column, the rows of a table, and a direct call with
one value. The number of rows does not matter: a function refused for a column of one row is refused for an empty column,
with the same `reason`, and one that compiles answers an empty input without running the Python body, with the result
type of the compiled function. After the compiled code raised, the Python body still runs once more on that row to give
you CPython's own exception; no value ever comes from it. A direct call the compiled kernel cannot take exactly (an
`int` subclass, a NumPy scalar, a `str`, `None`, a keyword argument) is refused too; by default it runs the Python body,
with no warning. On pandas' engine entries the fallback replays YOUR call on `engine="python"`: pandas' own
`DataFrame.apply` / `Series.map` code (never a subclass's override a second time), the same callable you passed (a
`wasm(f)` object too), axis, `raw`, `by_row`, `na_action`, `args`, `kwargs` -- so pandas' own dispatch (a numpy
ufunc runs per column block, keeping int64) and result metadata (`attrs`) are pandas' own. A **data** refusal is
never a fallback: an int64 overflow naming the row, or a column the engine does not model, always raises. When the
exact `engine="python"` result cannot be guaranteed, the compile refusal stands, naming why ("fallback not provably
exact"): the engine protocol called directly rather than by pandas, `df.apply(..., raw=True, engine=wasm)` on a
frame carrying `attrs` / `flags` (pandas re-wraps a raw engine result without them), or a raw result that does not
carry the frame's own axes. And on the wrapper entries (`wasm(f)(s)`, `s.pipe`, `map_batches`) a
kernel that calls a method directly on an UNANNOTATED parameter (`def f(s): return s.upper()`) is refused, because
its element / row kind cannot be read -- annotate the parameter (`s: str`) to declare an element kernel, or use
`s.map(f, engine=wasm)`. Bound by `tests/pythscribe/data_engine/test_e3_default_fallback.py` and
`test_e3_r2_findings.py`.

**The compiler is fixed for the life of the process once it is discovered.** A refused compile is remembered for the
process, per function, argument types and compiler. The engine notices another `PYTHSCRIBE_PYTHS`, a `PATH` change or
a new compiler file, but not every replacement of the `pyths` binary while the process runs (on Windows, for example,
a file rewritten in place with its size and modification time kept): **a process that replaces the `pyths` binary
must restart.** A remembered refusal is always loud, never a wrong value -- by default the call returns CPython's
exact result with the warning, and `fallback="raise"` raises the refusal. See `docs/known-limitations.md`.

**PyFlink.** `pythscribe.data.flink.udf(...)` is a drop-in for PyFlink's `udf(...)` whose numeric body runs as a
compiled kernel inside the Flink Python workers, with the same fallback rule; see [`docs/flink.md`](../docs/flink.md),
including when it pays off end to end (the vectorised form, from about 1 us/row of CPython body work) and when not
to use it.

**Supported pandas / polars.** The engine runs compiled on **pandas 2.2.x and 3.0.x** and **polars >=1.20**,
the set the `pythscribe[pandas]` / `pythscribe[polars]` extras declare (pandas 2.2 is the PyFlink / Databricks floor; on
it the entries are `wasm(f)(s)`, `s.pipe(wasm(f))` and `wasm(g)(df)`, since `engine=` is pandas 3's protocol); a bare `pip install pandas` today resolves
pandas 3.1, which is not in the supported set. On any other version the call is **routed**, never refused from
inside: by default it returns exactly `engine="python"`'s result with one `WasmEngineFallbackWarning` (reason
`unsupported-pandas-version` / `unsupported-polars-version`, naming the installed version and the supported range,
e.g. `unsupported-pandas-version 3.1.1; supported >=2.2,<2.3 or >=3.0,<3.1`); with `fallback="raise"` it raises
`DataEngineVersionError` naming both. pyarrow is not a dependency, but where pandas has loaded it the engine reads a
pyarrow-backed column through `ChunkedArray.__arrow_c_stream__`, which pyarrow has from **16.0**: with pyarrow 14 or 15
installed every pandas entry is routed the same way (reason `unsupported-pyarrow-version`). Bound by
`tests/pythscribe/data_engine/test_relprep1_version_route.py`.

</details>

<details>
<summary><b>Module bindings the compiled kernel cannot see (the <code>binding-check</code> value-domain contract)</b></summary>

pip compiles a `@wasm` kernel from the function's **own source**, so the compiler cannot see a module-level
binding of a name whose meaning the lowering fixes (`def abs`, `from math import pow`, `math = numpy`,
`Array = list`). CPython resolves such a global at **call time**, so pythscribe re-checks the module's bindings
of those names on every call that would run the compiled bytes, and never runs them on a shadowed module:

| situation | `auto` | explicit `mode="server"` / `"browser"` (or `PYTHSCRIBE_MODE`) |
|---|---|---|
| the module binds a lowered name before the first call | the Python body runs (a binding-level fallback, `[reason=not-compilable]`, for good) | `ModeError` naming the binding |
| the module rebinds it after the first call | that call runs the Python body; the compiled kernel runs again once the binding is the builtin again | `ModeError` while the binding exists |
| a browser adapter (Gradio / Streamlit dispatch, the image loader) | the Python fallback runs server-side; no bytes are shipped | `ModeError` |
| an in-tab client with no fallback (`client_side`, `client_callback`) | refused at app-build time, naming `binding-check` | `ModeError` |
| any binding of `Array` (even annotation-only) | the Python body runs: `Array[...]` is a typed-buffer parameter contract; keep `Array` unbound (`from __future__ import annotations`) | `ModeError` |
| the data-engine lane (`s.map(f, engine=wasm)`, `wasm(f)(s)`, `df.apply(g, axis=1, engine=wasm)`, `map_batches(wasm(f))`, `udf.scalar`, the K2 AOT artifact), checked on every call | by default: the CPython oracle runs, with a `WasmEngineFallbackWarning` | `fallback="raise"`: a compile refusal, `WasmEngineRefusal` with reason `kernel-not-compilable`, naming `binding-check` |
| pickling a `wasm(f)` UDF (`pickle.dumps`, `copy.deepcopy`) | refused (`WasmEngineRefusal`, `kernel-not-compilable`, naming `binding-check`) in both `fallback` modes | the same |

A pickled UDF carries the function's **source only**: module bindings do not travel, and the unpickled UDF (its
kernel and its CPython oracle alike) runs in a fresh namespace. A shadow would therefore be dropped silently, so
pickling refuses while the module shadows a lowered name; remove the binding first, or pickle the raw function.
The engine-lane and pickle rows are bound by `tests/pythscribe/data_engine/test_m4_ga1_engine_lane.py` (SPOTs on
every engine entry, the late-bound shadow, the pickle refusal and the clean round trip, each with a RED mutant);
the wrapper and browser rows by `tests/pythscribe/test_numeric_repr_493_m3b.py` (`test_to_a5_*`).

What this check cannot honour (the contract, stated so nothing is silent by surprise):

- **What the check trusts.** Every lowered binding is PROVEN, at the call, to be the interpreter's own object
  (a builtin, `math` and its functions and constants, `functools.reduce`), from properties of the interpreter's C
  structures that Python code cannot set: a patched or deleted `builtins.<name>` or `math.<name>`, a stand-in or
  aliased module (`import cmath as math`), a changed `math.__class__` and a changed `math.pi` are refused, whenever
  they were made (before `import pythscribe` included). The proof reads those structures through `ctypes`; a
  program that replaces `ctypes` or the import machinery before importing pythscribe, or a C extension that forges
  a module definition, is outside the check. Where the structures cannot be read, every kernel is refused.
- **Where the inventory comes from.** The list of bindings a kernel must prove (the names it reads as globals, the
  `math` attributes it reads) is decided by the `pyths` compiler, by CPython's scope rules, and recorded in the
  compiled WASM module with the exact source it was compiled from; the runtime reads it back from the bytes it runs.
  The interpreter metadata a program can rebind (the private `_symtable` and `_ast` modules) no longer enters it.
  The record's SHA-256 digest guards against ACCIDENTS: a stale or partly written cache file, a record truncated or
  with a line lost, rows recorded for another source text, a module written by another compiler version (another
  record format), honest mistakes. A module without that record, with two, or with any of those defects is
  refused; so is a kernel that spells an identifier outside ASCII (CPython normalizes those, NFKC, and the
  compiler's record does not). The digest is not a signature, so the record is also
  checked against evidence the module does not carry: the pinned compiler's own inventory for the same source
  (one compiler run per source, remembered; free for a module this process compiled). A record whose rows were
  added, removed or changed after the module was written is refused loudly (a WARNING is logged), even with its
  digest recomputed. A record the compiler cannot confirm (no usable compiler, or one that fails, times out or
  answers unreadably) is refused as well: the kernel falls back under `auto`. Rewriting the module's code itself, or pythscribe's reader, stays outside the check.
- **An unavailable source or inventory is never permission.** When a kernel's source cannot be read (no source, a
  text edited since import) or its bindings cannot be listed (no compiled module and no usable compiler), pickling,
  `copy` and `deepcopy` refuse, whatever `fallback` is, and a call routes the refusal under its fallback (the
  CPython body with a warning, or a raise); every consumer carries or runs exactly the source whose bindings were
  proven, from one read of it.
- **An in-tab client built once.** `client_side` / `client_callback` resolve the bytes when the app is built; the
  tab then calls them with no server round-trip, so a module rebinding made AFTER the app was built cannot reach
  that tab.
- **The dispatch-to-run window of any shipped-bytes lane.** A per-dispatch adapter checks at dispatch; a rebinding
  that races one dispatch (between the check and the tab running the bytes) is seen by the next dispatch, not that
  one, exactly as a CPython call that already loaded the global does not see a later rebinding.

</details>
