"""The local Flink job driver of the PyFlink entry tests (run in a CHILD process by test_flink_job.py, which reads the
JSON it prints; also the benchmark). A child per run: PyFlink starts a JVM gateway that later Python workers inherit
their environment from, so each run gets its own environment (fallback log, cache, test fault).

    python flink_job.py equal | refused | raises | bench [rows]

Batch mode; `FLINK_JOB_STREAMING=1` runs every job in streaming mode instead (the rows must not change), and
`FLINK_JOB_MODE_LOG=<file>` appends the runtime mode Flink reports for each environment made. (Neither is a `PYTHSCRIBE_*`
name: the suite removes an unlisted one from the environment, and the switch would be lost.)

* equal: the CELLS, generated (never hand-picked): every kernel of `flink_kernels.EQUAL_KERNELS` x every column of
  `COLUMNS` x both forms (scalar `func_type="general"`, vectorised `func_type="pandas"`). A cell is kept when the plain
  function returns one kind (int / float / bool, None allowed) on every row its form hands it, and the engine compiles
  it (in-process, `fallback="raise"`); every other combination is listed with the reason it was not kept. Per column,
  ONE Flink job selects every kept cell's engine UDF (`flink.udf(..., fallback="raise")`) beside the plain PyFlink UDF
  (`pyflink udf(f)` / `pyflink udf(s.map(f), func_type="pandas")`); the collected rows are compared value by value
  (type, repr, the sign of zero and NaN, None vs NaN).
* refused: string / decimal / timestamp columns and a two-column vectorised UDF through the entry with its default
  fallback: the result must equal the plain UDF's, and the test reads the refusal reasons from the fallback log.
* raises: a kernel raising on a row (`10 // 0`): the engine job and the plain job must fail with the same exception
  class and message, from the worker's own CPython.
* transport: the remote-worker transport's cells: the PUBLIC decorator syntax (`flink_deco_kernels`, both forms,
  `fallback="raise"`), and GENERATED multi-column cells (every two- / three-argument kernel of `remote_kernels` x every
  assignment of numeric columns to its parameters x both forms): the scalar form compiles them (kept when the
  in-process precheck compiles every row), the vectorised form refuses them loudly (`flink-multi-column`) and runs the
  function over every column; each against the plain PyFlink UDF.
* bench [n_vec] [n_scalar]: `SUM(udf(x))` for the engine and the plain UDF in both forms (see `run_bench`).
"""
from __future__ import annotations

import datetime
import decimal
import functools
import json
import math
import os
import statistics
import sys
import tempfile
import time
import warnings

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import flink_kernels as K  # noqa: E402
import remote_kernels as RK  # noqa: E402

NAN, INF = float("nan"), float("inf")
FLOAT_EDGE = [0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 2.5, -2.5, 1e300, -1e300, 5e-324, INF, -INF, NAN, -NAN,
              9007199254740993.0, 123.456, 7.0, -7.0, 101.0]
INT_EDGE = [0, 1, -1, 7, -7, 3, -3, 101, 2 ** 31, -(2 ** 31) - 1, 2 ** 53, 2 ** 53 + 1, 3037000499, -3037000499,
            2 ** 62, -(2 ** 62), 2 ** 63 - 1, -(2 ** 63)]
# name: (Flink type, values)
COLUMNS = {
    "i64": ("BIGINT", INT_EDGE),
    "i64n": ("BIGINT", [1, None, -3, 2 ** 53 + 1, None, 0, 7, 2 ** 63 - 1]),
    "f64": ("DOUBLE", FLOAT_EDGE),
    "f64n": ("DOUBLE", [1.5, None, -0.0, NAN, None, -2.5, INF]),
    "i32": ("INT", [0, 5, -5, 2 ** 31 - 1, -(2 ** 31), 101]),
    "bool": ("BOOLEAN", [True, False, True]),
}
# the narrow numeric Flink types (the `transport` mode's cells; `equal` keeps COLUMNS)
NARROW = {
    "i8": ("TINYINT", [0, 1, -1, 127, -128, 7]),
    "i16": ("SMALLINT", [0, 300, -300, 32767, -32768]),
    "f32": ("FLOAT", [0.0, -0.0, 1.5, -2.25, INF, -INF, NAN, 2.0 ** 100, 2.0 ** -126]),
    "i8n": ("TINYINT", [3, None, -5, None]),
}
FORMS = ("general", "pandas")
RESULT = {int: "BIGINT", float: "DOUBLE", bool: "BOOLEAN"}


MAIN_DIR = os.environ.get("FLINK_MAIN_DIR") or tempfile.mkdtemp(prefix="flink-main-")
MAIN_SRC = "def main_poly(x: float) -> float:\n    return x * x - 0.5 * x\n"


def _main_kernel():
    """A kernel defined in `__main__` from a file the WORKERS cannot read (as on a cluster: the driver's script is not
    on the task managers): `run_equal` deletes the file once the UDFs are pickled. PyFlink pickles a `__main__` function
    BY VALUE, so only the engine's own pickle carries its source; a worker that drops that pickle cannot compile it."""
    os.makedirs(MAIN_DIR, exist_ok=True)
    path = os.path.join(MAIN_DIR, "flink_main_kernel.py")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(MAIN_SRC)
    ns = {"__name__": "__main__"}
    exec(compile(MAIN_SRC, path, "exec"), ns)
    return ns["main_poly"], path


main_poly, MAIN_PATH = _main_kernel()
KERNELS = K.EQUAL_KERNELS + [main_poly]
BY_NAME = {k.__name__: k for k in KERNELS}


def _dtype(name: str):
    from pyflink.table import DataTypes

    return {"BIGINT": DataTypes.BIGINT(), "DOUBLE": DataTypes.DOUBLE(), "INT": DataTypes.INT(),
            "TINYINT": DataTypes.TINYINT(), "SMALLINT": DataTypes.SMALLINT(), "FLOAT": DataTypes.FLOAT(),
            "BOOLEAN": DataTypes.BOOLEAN(), "STRING": DataTypes.STRING(), "DECIMAL": DataTypes.DECIMAL(10, 2),
            "TIMESTAMP": DataTypes.TIMESTAMP(3)}[name]


def seen(col: str, form: str):
    """What the UDF of `form` receives for column `col`: the Python values (scalar), or the Series PyFlink's Arrow ->
    pandas conversion builds (a nullable BIGINT becomes float64 / NaN)."""
    ftype, vals = {**COLUMNS, **NARROW}[col]
    if form == "general":
        return vals
    import pyarrow as pa

    at = {"BIGINT": pa.int64(), "DOUBLE": pa.float64(), "INT": pa.int32(), "BOOLEAN": pa.bool_(), "TINYINT": pa.int8(),
          "SMALLINT": pa.int16(), "FLOAT": pa.float32()}[ftype]
    return pa.array(vals, type=at, from_pandas=False).to_pandas()


def _series_map(f, s):
    return s.map(f)


def _plain_udf(f, form: str, rtype: str):
    from pyflink.table.udf import udf

    if form == "general":
        return udf(f, result_type=_dtype(rtype))
    return udf(functools.partial(_series_map, f), result_type=_dtype(rtype), func_type="pandas")


def _plain_results(f, form: str, col: str) -> list:
    s = seen(col, form)
    if form == "general":
        return [f(v) for v in s]
    return list(s.map(f))


def cells(columns=None) -> tuple[list, list]:
    """(kept cells, not-kept combinations with the reason)."""
    from pythscribe.data import flink

    kept, other = [], []
    for k in KERNELS:
        for col in (columns or COLUMNS):
            for form in FORMS:
                cell = {"kernel": k.__name__, "col": col, "form": form}
                try:
                    res = _plain_results(k, form, col)
                except Exception as e:  # noqa: BLE001
                    other.append({**cell, "why": f"plain raises {type(e).__name__}"})
                    continue
                kinds = {type(v) for v in res if v is not None}
                if len(kinds) != 1 or next(iter(kinds)) not in RESULT:
                    other.append({**cell, "why": f"plain result kinds {sorted(t.__name__ for t in kinds)}"})
                    continue
                a = (flink.scalar_adapter if form == "general" else flink.vectorized_adapter)(k, fallback="raise")
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("error")
                        if form == "general":
                            [a(v) for v in seen(col, form)]
                        else:
                            a(seen(col, form))
                except Exception as e:  # noqa: BLE001
                    other.append({**cell, "why": f"engine: {type(e).__name__}: {getattr(e, 'reason', '') or str(e)[:80]}"})
                    continue
                if a.stats.compiled_rows == 0:
                    other.append({**cell, "why": "engine ran no row compiled"})
                    continue
                kept.append({**cell, "rtype": RESULT[next(iter(kinds))]})
    return kept, other


def key(v):
    """The observable of one collected value: its type, repr, and the sign of a float (zero and NaN)."""
    if v is None:
        return ("None",)
    if isinstance(v, float):
        return ("float", repr(v), math.copysign(1.0, v))
    return (type(v).__name__, repr(v))


def make_env():
    """A local Flink (MiniCluster) table environment whose Python workers are SEPARATE processes, as on a cluster:
    PyFlink's local default ("loopback") runs them inside this driver process, where they would share its imports,
    its line cache and its engine UDF registry. The workers inherit this environment (PYTHONPATH: the checkout and
    this directory, for `flink_kernels`)."""
    os.environ.setdefault("_python_worker_execution_mode", "process")
    paths = [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]
    os.environ["PYTHONPATH"] = os.pathsep.join(paths + [HERE] if HERE not in paths else paths)
    from pyflink.table import EnvironmentSettings, TableEnvironment

    streaming = os.environ.get("FLINK_JOB_STREAMING", "").strip() == "1"  # the same job in streaming mode
    env = TableEnvironment.create(EnvironmentSettings.in_streaming_mode() if streaming
                                  else EnvironmentSettings.in_batch_mode())
    conf = env.get_config()
    if os.environ.get("FLINK_JOB_MODE_LOG"):
        with open(os.environ["FLINK_JOB_MODE_LOG"], "a", encoding="utf-8") as fh:
            fh.write(conf.get("execution.runtime-mode", "not reported") + "\n")
    conf.set("parallelism.default", "1")
    conf.set("python.executable", sys.executable)
    conf.set("python.client.executable", sys.executable)
    return env


def table(env, col: str):
    from pyflink.table import DataTypes

    ftype, vals = {**COLUMNS, **NARROW}[col]
    schema = DataTypes.ROW([DataTypes.FIELD("x", _dtype(ftype)), DataTypes.FIELD("rid", DataTypes.INT())])
    return env.from_elements([(v, i) for i, v in enumerate(vals)], schema)


def collect(t) -> list:
    with t.execute().collect() as it:
        return [tuple(r) for r in it]


def run_equal() -> dict:
    from pyflink.table.expressions import col as C

    from pythscribe.data import flink

    kept, other = cells()
    if os.environ.get("FLINK_WORKER_CACHE"):  # the workers compile into their own cache (the test reads it)
        os.environ["PYTHSCRIBE_CACHE"] = os.environ["FLINK_WORKER_CACHE"]
    from pythscribe.data import engine as E

    with E._UDFS_LOCK:  # fresh UDFs: a precheck-compiled module would travel in the pickle (no worker compile)
        E._UDFS.clear()
    env = make_env()
    out = []
    for name in COLUMNS:
        mine = [c for c in kept if c["col"] == name]
        if not mine:
            continue
        t = table(env, name)
        exprs = [C("rid")]
        for c in mine:
            f = BY_NAME[c["kernel"]]
            exprs.append(flink.udf(f, result_type=_dtype(c["rtype"]), func_type=c["form"], fallback="raise")(C("x")))
            exprs.append(_plain_udf(f, c["form"], c["rtype"])(C("x")))
        sel = t.select(*exprs)  # the UDFs are pickled here
        if os.path.exists(MAIN_PATH):
            os.remove(MAIN_PATH)  # from now on no process can read the `__main__` kernel's file
        rows = sorted(collect(sel), key=lambda r: r[0])
        for j, c in enumerate(mine):
            eng = [key(r[1 + 2 * j]) for r in rows]
            plain = [key(r[2 + 2 * j]) for r in rows]
            diffs = [(i, e, p) for i, (e, p) in enumerate(zip(eng, plain)) if e != p]
            out.append({**c, "rows": len(rows), "equal": not diffs and len(rows) == len(COLUMNS[name][1]),
                        "diffs": [list(map(str, d)) for d in diffs[:5]]})
    return {"cells": out, "not_kept": other}


REFUSED = {
    "str": ("STRING", ["a", "", "ßx", "𝔘"], K.strlen, "BIGINT"),
    "dec": ("DECIMAL", [decimal.Decimal("1.25"), decimal.Decimal("-3.50")], K.dec_float, "DOUBLE"),
    "ts": ("TIMESTAMP", [datetime.datetime(2024, 1, 5, 3, 4, 5), datetime.datetime(1999, 12, 31)], K.ts_year, "BIGINT"),
}


def run_refused() -> dict:
    from pyflink.table import DataTypes
    from pyflink.table.expressions import col as C
    from pyflink.table.udf import udf

    from pythscribe.data import flink

    env = make_env()
    out = []
    for name, (ftype, vals, f, rtype) in REFUSED.items():
        schema = DataTypes.ROW([DataTypes.FIELD("x", _dtype(ftype)), DataTypes.FIELD("rid", DataTypes.INT())])
        t = env.from_elements([(v, i) for i, v in enumerate(vals)], schema)
        exprs = [C("rid")]
        for form in FORMS:
            # the decorator form, with PyFlink's own options passed through
            deco = flink.udf(result_type=_dtype(rtype), func_type=form, input_types=[_dtype(ftype)], deterministic=True)
            exprs.append(deco(f)(C("x")))
            exprs.append(_plain_udf(f, form, rtype)(C("x")))
        rows = sorted(collect(t.select(*exprs)), key=lambda r: r[0])
        for j, form in enumerate(FORMS):
            eng = [key(r[1 + 2 * j]) for r in rows]
            plain = [key(r[2 + 2 * j]) for r in rows]
            out.append({"kind": name, "form": form, "rows": len(rows), "equal": eng == plain and len(rows) == len(vals)})
    # two columns into the vectorised form: refused flink-multi-column (the plain UDF maps f over the zipped rows)
    schema = DataTypes.ROW([DataTypes.FIELD("x", DataTypes.DOUBLE()), DataTypes.FIELD("y", DataTypes.DOUBLE()),
                            DataTypes.FIELD("rid", DataTypes.INT())])
    t = env.from_elements([(1.5, -2.0, 0), (0.0, 4.0, 1), (-0.0, -0.0, 2)], schema)
    eng = flink.udf(K.add2, result_type=DataTypes.DOUBLE(), func_type="pandas")
    plain = udf(functools.partial(_zip_map, K.add2), result_type=DataTypes.DOUBLE(), func_type="pandas")
    rows = sorted(collect(t.select(C("rid"), eng(C("x"), C("y")), plain(C("x"), C("y")))), key=lambda r: r[0])
    out.append({"kind": "two-columns", "form": "pandas", "rows": len(rows),
                "equal": [key(r[1]) for r in rows] == [key(r[2]) for r in rows] and len(rows) == 3})
    return {"refused": out}


MULTI_KERNELS = [RK.add_xy, RK.wsum3, RK.mix_iy, RK.need2, RK.cmp2, K.add2]
MULTI_COLS = {"f64": ("DOUBLE", [1.5, -0.0, NAN, 1e300, -2.5, 0.5]), "f64n": ("DOUBLE", [None, 2.0, -0.0, None, 7.0, 1.0]),
              "i64": ("BIGINT", [1, -7, 0, 2 ** 53 + 1, 3, 2 ** 62]), "i64n": ("BIGINT", [4, None, -2, 9, None, 1])}


def multi_cells() -> tuple[list, list]:
    """(kept, not kept): kernel x column assignment (arity-many columns from MULTI_COLS) x form."""
    import itertools

    from pythscribe.data import flink

    kept, other = [], []
    for f in MULTI_KERNELS:
        for cols in itertools.product(MULTI_COLS, repeat=f.__code__.co_argcount):
            for form in FORMS:
                cell = {"kernel": f.__name__, "cols": list(cols), "form": form}
                rows = list(zip(*[MULTI_COLS[c][1] for c in cols]))
                if form == "pandas":
                    import pyarrow as pa

                    series = [pa.array(MULTI_COLS[c][1], type=pa.float64() if MULTI_COLS[c][0] == "DOUBLE"
                                       else pa.int64()).to_pandas() for c in cols]
                    rows = list(zip(*[s.tolist() for s in series]))
                try:
                    res = [f(*r) for r in rows]
                except Exception as e:  # noqa: BLE001
                    other.append({**cell, "why": f"plain raises {type(e).__name__}"})
                    continue
                kinds = {type(v) for v in res if v is not None}
                if len(kinds) != 1 or next(iter(kinds)) not in RESULT:
                    other.append({**cell, "why": f"plain result kinds {sorted(t.__name__ for t in kinds)}"})
                    continue
                if kinds == {int} and any(v is not None and not -(2 ** 63) <= v < 2 ** 63 for v in res):
                    other.append({**cell, "why": "plain result outside BIGINT (the plain job fails in Flink's serializer)"})
                    continue
                if form == "general":
                    a = flink.scalar_adapter(f, fallback="raise")
                    try:
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore")
                            [a(*r) for r in rows]
                    except Exception as e:  # noqa: BLE001
                        other.append({**cell, "why": f"engine: {getattr(e, 'reason', '') or type(e).__name__}"})
                        continue
                    if a.stats.compiled_rows == 0:
                        other.append({**cell, "why": "engine ran no row compiled"})
                        continue
                kept.append({**cell, "rtype": RESULT[next(iter(kinds))]})
    return kept, other


def run_transport() -> dict:
    from pyflink.table import DataTypes
    from pyflink.table.expressions import col as C

    import flink_deco_kernels as D
    from pythscribe.data import flink

    if os.environ.get("FLINK_WORKER_CACHE"):  # the workers compile into their own cache (the test reads it)
        os.environ["PYTHSCRIBE_CACHE"] = os.environ["FLINK_WORKER_CACHE"]
    env = make_env()
    out = []
    # the public decorator syntax
    for col in sorted({c[3] for c in D.CELLS}):
        mine = [c for c in D.CELLS if c[3] == col]
        t = table(env, col)
        exprs = [C("rid")]
        for name, deco, plain_f, _, form, rtype in mine:
            exprs += [deco(C("x")), _plain_udf(plain_f, form, rtype)(C("x"))]
        rows = sorted(collect(t.select(*exprs)), key=lambda r: r[0])
        for j, (name, _, _, _, form, _) in enumerate(mine):
            eng = [key(r[1 + 2 * j]) for r in rows]
            plain = [key(r[2 + 2 * j]) for r in rows]
            out.append({"kernel": name, "cols": [col], "form": form, "kind": "decorated", "rows": len(rows),
                        "equal": eng == plain and len(rows) == len(COLUMNS[col][1])})
    # the narrow numeric types: the same generated kernels x forms as `equal`, strict mode
    nkept, nother = cells(NARROW)
    for name in NARROW:
        mine = [c for c in nkept if c["col"] == name]
        if not mine:
            continue
        t = table(env, name)
        exprs = [C("rid")]
        for c in mine:
            f = BY_NAME[c["kernel"]]
            exprs.append(flink.udf(f, result_type=_dtype(c["rtype"]), func_type=c["form"], fallback="raise")(C("x")))
            exprs.append(_plain_udf(f, c["form"], c["rtype"])(C("x")))
        rows = sorted(collect(t.select(*exprs)), key=lambda r: r[0])
        for j, c in enumerate(mine):
            eng = [key(r[1 + 2 * j]) for r in rows]
            plain = [key(r[2 + 2 * j]) for r in rows]
            out.append({**c, "cols": [name], "kind": "narrow", "rows": len(rows),
                        "equal": eng == plain and len(rows) == len(NARROW[name][1]),
                        "diffs": [list(map(str, d)) for d in zip(eng, plain) if d[0] != d[1]][:3]})
    # the generated multi-column cells: one job per column assignment
    kept, other = multi_cells()
    other = other + nother
    groups: dict = {}
    for c in kept:
        groups.setdefault(tuple(c["cols"]), []).append(c)
    for cols, mine in groups.items():
        names = [f"c{i}" for i in range(len(cols))]
        schema = DataTypes.ROW([DataTypes.FIELD(n, _dtype(MULTI_COLS[c][0])) for n, c in zip(names, cols)]
                               + [DataTypes.FIELD("rid", DataTypes.INT())])
        vals = [MULTI_COLS[c][1] for c in cols]
        t = env.from_elements([(*r, i) for i, r in enumerate(zip(*vals))], schema)
        exprs = [C("rid")]
        for c in mine:
            f = next(k for k in MULTI_KERNELS if k.__name__ == c["kernel"])
            args = [C(n) for n in names]
            fb = "raise" if c["form"] == "general" else None  # the vectorised form refuses (loudly) by design
            exprs.append(flink.udf(f, result_type=_dtype(c["rtype"]), func_type=c["form"], fallback=fb)(*args))
            if c["form"] == "general":
                exprs.append(_plain_udf(f, "general", c["rtype"])(*args))
            else:
                from pyflink.table.udf import udf

                exprs.append(udf(functools.partial(_zip_map, f), result_type=_dtype(c["rtype"]),
                                 func_type="pandas")(*args))
        rows = sorted(collect(t.select(*exprs)), key=lambda r: r[0])
        for j, c in enumerate(mine):
            eng = [key(r[1 + 2 * j]) for r in rows]
            plain = [key(r[2 + 2 * j]) for r in rows]
            out.append({**c, "kind": "multi-column", "rows": len(rows),
                        "equal": eng == plain and len(rows) == len(vals[0]),
                        "diffs": [list(map(str, d)) for d in zip(eng, plain) if d[0] != d[1]][:3]})
    return {"cells": out, "not_kept": other}


def _zip_map(f, *series):
    import pandas as pd

    return pd.Series([f(*row) for row in zip(*(s.tolist() for s in series))])


def run_raises() -> dict:
    from pyflink.table import DataTypes
    from pyflink.table.expressions import col as C

    from pythscribe.data import flink

    out = []
    env = make_env()
    for form in FORMS:
        got = {}
        for which in ("engine", "plain"):
            t = env.from_elements([(5,), (0,)], DataTypes.ROW([DataTypes.FIELD("x", DataTypes.BIGINT())]))
            u = (flink.udf(K.zdiv, result_type=DataTypes.BIGINT(), func_type=form) if which == "engine"
                 else _plain_udf(K.zdiv, form, "BIGINT"))
            try:
                collect(t.select(u(C("x"))))
                got[which] = "no error"
            except Exception as e:  # noqa: BLE001 -- the job's failure carries the worker's Python traceback
                text = str(e)
                lines = [ln.strip() for ln in text.splitlines() if "ZeroDivisionError" in ln]
                got[which] = lines[-1] if lines else text[-300:]
        out.append({"form": form, **got, "equal": got["engine"] == got["plain"] and "ZeroDivisionError" in got["plain"]})
    # a result outside the DECLARED narrower type (128 declared TINYINT, -129 declared TINYINT, 2**31 declared INT):
    # Flink's own result serializer decides, and the engine hands it the same values the plain UDF does
    import re

    for case, rtype, vals in (("tinyint-128", "TINYINT", [1, 0]), ("tinyint-neg129", "TINYINT", [-256, 0]),
                              ("int-2**31", "INT", [2 ** 31 - 127, 0])):
        for form in FORMS:
            got = {}
            for which in ("engine", "plain"):
                t = env.from_elements([(v,) for v in vals], DataTypes.ROW([DataTypes.FIELD("x", DataTypes.BIGINT())]))
                rt = _dtype(rtype)
                u = (flink.udf(RK.plus127, result_type=rt, func_type=form, fallback="raise") if which == "engine"
                     else _plain_udf(RK.plus127, form, rtype))
                try:
                    got[which] = ("rows", sorted(map(str, collect(t.select(u(C("x")))))))
                except Exception as e:  # noqa: BLE001 -- the serializer's failure, from the worker
                    errs = [ln.strip() for ln in str(e).splitlines() if re.match(r"\s*[A-Za-z_.]*(Error|Exception): ", ln)
                            and "Py4J" not in ln and "java." not in ln]
                    got[which] = ("raise", errs[-1] if errs else str(e)[-200:])
            out.append({"form": form, "case": case, "engine": str(got["engine"]), "plain": str(got["plain"]),
                        "equal": got["engine"] == got["plain"]})
    return {"raises": out}


def run_bench(n_vec: int, n_scalar: int, reps: int = 3) -> dict:
    """`SUM(udf(x))` over a datagen sequence, x = (id % 1000) / 7.0, kernel `flink_kernels.loop`: the vectorised arms
    (engine / plain `s.map(f)`) over `n_vec` rows, the scalar arms (engine / plain `f`) over `n_scalar` rows (the
    compiled scalar form crosses once per row), each against an IDENTITY UDF of the same form and size (the same Python
    worker and Arrow transport, no function body); `reps` runs, the median. Per-row cost of the body =
    (job - identity job) / rows; the raw job times are reported too."""
    from pyflink.table import DataTypes

    from pythscribe.data import flink

    env = make_env()
    env.get_config().set("python.fn-execution.arrow.batch.size", "10000")
    f = K.loop
    arms = {
        "engine_pandas": (flink.udf(f, result_type=DataTypes.DOUBLE(), func_type="pandas", fallback="raise"), n_vec),
        "plain_pandas": (_plain_udf(f, "pandas", "DOUBLE"), n_vec),
        "engine_scalar": (flink.udf(f, result_type=DataTypes.DOUBLE(), func_type="general", fallback="raise"), n_scalar),
        "plain_scalar": (_plain_udf(f, "general", "DOUBLE"), n_scalar),
        "ident_pandas": (_plain_udf(_ident, "pandas", "DOUBLE"), n_vec),
        "ident_scalar": (_plain_udf(_ident, "general", "DOUBLE"), n_scalar),
    }
    base = {"engine_pandas": "ident_pandas", "plain_pandas": "ident_pandas", "engine_scalar": "ident_scalar",
            "plain_scalar": "ident_scalar"}
    for n in {n_vec, n_scalar}:
        # no rate limit: datagen's default `rows-per-second` (10000) would throttle every arm to 100 us/row
        env.execute_sql(f"CREATE TEMPORARY TABLE src{n} (id BIGINT) WITH ('connector' = 'datagen', "
                        f"'number-of-rows' = '{n}', 'rows-per-second' = '1000000000', "
                        f"'fields.id.kind' = 'sequence', 'fields.id.start' = '1', "
                        f"'fields.id.end' = '{n}')")
    for name, (u, _) in arms.items():
        env.create_temporary_function(name, u)
    times: dict = {}
    sums: dict = {}
    jobs = [(k, f"{k}(x)", n) for k, (_, n) in arms.items()]
    for rep in range(reps):
        for name, expr, n in jobs:
            q = f"SELECT SUM({expr}) FROM (SELECT CAST(MOD(id, 1000) AS DOUBLE) / 7.0 AS x FROM src{n})"
            t0 = time.perf_counter()
            with env.execute_sql(q).collect() as it:
                sums[name] = [tuple(r) for r in it][0][0]
            times.setdefault(name, []).append(time.perf_counter() - t0)
    med = {k: statistics.median(v) for k, v in times.items()}
    per_row_us = {k: (med[k] - med[b]) / arms[k][1] * 1e6 for k, b in base.items()}

    def ratio(a: str, b: str):
        return per_row_us[a] / per_row_us[b] if per_row_us[b] > 0 else None

    return {"rows": {"vectorised": n_vec, "scalar": n_scalar}, "median_s": med, "per_row_us": per_row_us,
            "sums": sums, "runs": times, "arrow_batch_size": 10000,
            "speedup_pandas_vs_plain_pandas": ratio("plain_pandas", "engine_pandas"),
            "speedup_engine_pandas_vs_plain_scalar": ratio("plain_scalar", "engine_pandas"),
            "speedup_scalar_vs_plain_scalar": ratio("plain_scalar", "engine_scalar"),
            "job_speedup_pandas": med["plain_pandas"] / med["engine_pandas"],
            "job_speedup_scalar": med["plain_scalar"] / med["engine_scalar"]}


def _ident(x):
    return x


def versions() -> dict:
    import numpy
    import pandas
    import pyarrow
    from importlib.metadata import version

    return {"python": sys.version.split()[0], "pandas": pandas.__version__, "pyarrow": pyarrow.__version__,
            "numpy": numpy.__version__, "apache-flink": version("apache-flink")}


def main(argv: list) -> int:
    mode = argv[1]
    if mode == "equal":
        res = run_equal()
    elif mode == "refused":
        res = run_refused()
    elif mode == "raises":
        res = run_raises()
    elif mode == "transport":
        res = run_transport()
    elif mode == "bench":
        res = run_bench(int(argv[2]) if len(argv) > 2 else 1_000_000, int(argv[3]) if len(argv) > 3 else 20_000)
    else:
        raise SystemExit(f"unknown mode {mode!r}")
    res["versions"] = versions()
    print("FLINK_JOB_RESULT " + json.dumps(res, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
