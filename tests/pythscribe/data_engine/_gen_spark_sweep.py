"""The Spark Tier-1 edge sweep's GENERATOR: (kernel x Spark column type x edge value x form x fallback mode), every
cell differential against the plain reference arm (`F.pandas_udf(lambda s: s.map(f))` / `mapInArrow` with polars'
`map_elements(f)`), observed exactly (`spark_common.obs`: float bits, type, None vs nan; `exc_obs`: the exception's
type and message).

Axes:
* the kernels: every kernel of `spark_kernels` whose first parameter is annotated, grouped by that annotation's
  Spark column type (introspected, never a hand list), plus each kernel crossed onto every OTHER column type (the
  lane-mismatch arm: pandas / polars hand the kernel a value of another type);
* the edge values per Spark type (`VALUES`; the cloud_rules catalogue as Spark can carry it: a lone surrogate has no
  UTF-8 form, so no Spark string holds one), each type also with a null cell ([v, None]);
* the partition shapes: the full value list hash-partitioned into len + 3 partitions (empty and 1-row partitions);
* the forms (`pandas_udf`, `map_in_arrow`) and the modes (`MODES`): the default fallback, `fallback="raise"`,
  `skip_nulls=False` (the `map_in_arrow` null cells), and the kernel shipped BY VALUE (its source readable on the driver
  only: the notebook case);
* the pass-through columns: `map_in_arrow` keeps two (`tag`, `id`), and every arm checks the output's column order
  and that each row's `tag` is its own;
* the engine on the path: every own-type cell once more under `fallback="raise"` with every compile refused in the
  workers (`compile_always_refuses`), which must be the engine's refusal (ENGINE; anything else NOT_ENGINE);
* the return type on the driver: every function of the kernel module (annotated, unannotated, a union annotation) x
  {no returnType, each result Spark type} x form, judged by the ENGINE's reader of the annotation (DRIVER_OK /
  DRIVER_WRONG);
* shipping: a by-value row must equal the same kernel's by-reference `fallback="raise"` row (SHIPPING_DIFF).

A column whose three jobs raise the SAME exception is one column-level cell; where the arms differ and a job
raised, every value is re-run as its own job (its own cell). Classes:
EQUAL / EQUAL_RAISE (the same value / the same exception), LOUD (both raise, ours with the engine's documented loud
class), REFUSED (ours refuses under `fallback="raise"`, where the reference returns), REFUSED_DATA (the engine's DATA
refusal under the default, where the reference returns: loud, and each must match a KNOWN_DATA_REFUSALS mechanism),
SILENT (anything else: a different value, a value where the reference raises, or a non-engine exception where the
reference returns). The gate: SILENT, NOT_ENGINE, SHIPPING_DIFF and DRIVER_WRONG are 0, every REFUSED_DATA is a known
mechanism, and the raise mode compiles cells on both forms.
"""
from __future__ import annotations

import inspect
import math

import spark_kernels as K
from spark_common import outcome

LOUD_CLASSES = {"WasmOutputOverflow", "WasmEngineRefusal"}
# the engine's DATA refusals the sweep reaches under the default fallback (both reproduce on the engine's own pandas /
# polars entries with no Spark): an all-missing object column has no type to read (a Spark `boolean` null reaches a
# pandas UDF as an object column); an all-null polars column of a non-`str` dtype handed to a `str` kernel
KNOWN_DATA_REFUSALS = ("holds no non-missing value to type", "was given a polars.Series; a row kernel (K2)")
_INT64_OVERFLOW = "int result does not fit int64"


def known_data_refusal(row: dict) -> bool:
    """A REFUSED_DATA row's mechanism is known: one of KNOWN_DATA_REFUSALS, or the engine's int64 output refusal on a
    `long` value whose CPython result (the kernel called on the value, Python's unbounded int) is outside int64. The
    plain pandas UDF cannot hold that result either: PySpark 4.0.5 casts it to `long` unsafely and returns a wrapped
    value (`spark.sql.execution.pandas.convertToArrowArraySafely` is false there), PySpark 4.3.0 raises (true there)."""
    if any(m in row["ours"] for m in KNOWN_DATA_REFUSALS):
        return True
    if _INT64_OVERFLOW in row["ours"] and row["stype"] == "long":
        want = getattr(K, row["kernel"])(int(row["value"]))
        return isinstance(want, int) and not -2 ** 63 <= want < 2 ** 63
    return False
_NAN_NEG = math.copysign(math.nan, -1.0)

VALUES = {
    "double": [0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 2.0 ** 53, 2.0 ** 53 + 2, 1e300, -1e300, 5e-324, -5e-324,
               math.inf, -math.inf, math.nan, _NAN_NEG, 1.7976931348623157e308],
    "long": [0, 1, -1, 7, -7, 2 ** 53, 2 ** 53 + 1, 2 ** 63 - 1, -2 ** 63],
    "string": ["", "a", "abc", "\U0001F600", "\x00", "a\x00b", "é", "١٢", "ß"],
    "boolean": [True, False],
}
_ANN_TYPE = {float: "double", int: "long", str: "string", bool: "boolean"}
_RET = {"float": "DoubleType", "int": "LongType", "bool": "BooleanType", "str": "StringType"}


def kernels():
    """(kernel, its own column type) for every annotated kernel in spark_kernels (introspected)."""
    out = []
    for name, fn in sorted(vars(K).items()):
        if not inspect.isfunction(fn) or fn.__module__ != K.__name__ or name in ("payoff", "luhn", "uses_re"):
            continue
        params = list(inspect.signature(fn).parameters.values())
        if params and params[0].annotation in _ANN_TYPE:
            out.append((fn, _ANN_TYPE[params[0].annotation]))
    return out


def cells(full: bool = True):
    """(kernel, column type, own-type?) for the sweep: every kernel on its own type and, when `full`, on each other
    type (the lane-mismatch arm; its raising cells each cost a fresh Spark worker, so the suite runs the own-type
    cells and the evidence run the full cross product)."""
    out = []
    for fn, own in kernels():
        for stype in VALUES:
            if full or stype == own:
                out.append((fn, stype, stype == own))
    return out


def _rtype(fn):
    from pyspark.sql import types as T

    ret = fn.__annotations__["return"]
    return getattr(T, _RET[ret.__name__])()


def classify(mine, ref, mode):
    if mine == ref:
        return "EQUAL" if mine[0] == "ok" else "EQUAL_RAISE"
    if mine[0] != "ok" and ref[0] != "ok" and mine[1] in LOUD_CLASSES:
        return "LOUD"
    if mine[0] != "ok" and ref[0] == "ok" and mine[1] in LOUD_CLASSES:
        # a loud engine refusal where the reference returns: under fallback="raise" the requested refusal; under the
        # default a DATA refusal (the fallback covers compile refusals only), pinned to its known mechanisms
        return "REFUSED" if mode == "raise" else "REFUSED_DATA"
    return "SILENT"


def _split(o, n):
    """A whole-column outcome as per-row outcomes."""
    return [("ok", [v]) for v in o[1]] if o[0] == "ok" else [o] * n


KEEP = ["tag", "id"]  # the map_in_arrow form's pass-through columns (two, so their order is observable)


def _rows(df, cols):
    """The result column by id, after checking the pass-through columns: the output's column order is `cols` and each
    row's `tag` is its own (`t<id>`); a violation raises (observed as the arm's outcome)."""
    if df.columns != cols:
        raise AssertionError(f"output columns {df.columns} != {cols}")
    rows = sorted(df.collect(), key=lambda r: r["id"])
    bad = [r for r in rows if r["tag"] != f"t{r['id']}"]
    if bad:
        raise AssertionError(f"pass-through columns not the row's own: {bad[:3]}")
    return [r["r"] for r in rows]


def thunks(ref_pandas_udf, ref_map_in_arrow):
    """(ours, ref): (form, df, fn, ...) -> a thunk returning the result column by id (pass-through columns checked)."""
    from pythscribe.data import spark as PS

    def ours(form, df, fn, **kw):
        if form == "pandas_udf":
            return lambda: _rows(df.select("id", "tag", PS.pandas_udf(fn, **kw)("x").alias("r")), ["id", "tag", "r"])
        return lambda: _rows(PS.map_in_arrow(df, fn, "x", keep=KEEP, **kw), KEEP + ["r"])

    def ref(form, df, fn, rtype, **kw):
        if form == "pandas_udf":
            return lambda: _rows(df.select("id", "tag", ref_pandas_udf(fn, rtype)("x").alias("r")), ["id", "tag", "r"])
        return lambda: _rows(ref_map_in_arrow(df, fn, "x", rtype, keep=KEEP, **kw), KEEP + ["r"])

    return ours, ref


def by_value(fn):
    """`fn` re-created from its own text under a name no worker can import (a notebook cell's case): cloudpickle ships
    it by value, and only the driver can read its source."""
    import linecache

    src = inspect.getsource(fn)
    fname = f"<by-value-{fn.__name__}>"
    linecache.cache[fname] = (len(src), None, src.splitlines(True), fname)
    ns = {"__name__": "__by_value_kernels__"}
    exec(compile(src, fname, "exec"), ns)
    g = ns[fn.__name__]
    g.__module__ = "__by_value_kernels__"
    return g


# the modes of one cell: (label, the judge's mode, ours' options, the reference's options, shape filter, own-type only)
MODES = [
    ("default", "default", {}, {}, None, False),
    ("raise", "raise", {"fallback": "raise"}, {}, None, False),
    ("raise,skip_nulls=False", "raise", {"fallback": "raise", "skip_nulls": False}, {"skip_nulls": False}, "null",
     False),
    ("raise,by-value", "raise", {"fallback": "raise"}, {}, "values", True),
]


def _mode_applies(form, shape, own, shape_only, own_only):
    if shape_only is not None and shape != shape_only:
        return False
    if own_only and not own:
        return False
    return True


def run(sx, ref_pandas_udf, ref_map_in_arrow, df_of, report, full=True):
    """Run every cell; append one record per (cell, value, form, mode) to `report`. `df_of(vals, stype, parts)` builds
    `id long, x <stype>, tag string` (`tag` = `t<id>`)."""
    from spark_common import worker_env

    ours, ref = thunks(ref_pandas_udf, ref_map_in_arrow)
    for fn, stype, own in cells(full):
        vals = VALUES[stype]
        shapes = {"values": vals, "null": [vals[0], None]}
        for shape, vs in shapes.items():
            df = df_of(vs, stype, len(vs) + 3)
            for form in ("pandas_udf", "map_in_arrow"):
                modes = [m for m in MODES if (form == "map_in_arrow" or "skip_nulls" not in m[2])
                         and _mode_applies(form, shape, own, m[4], m[5])]

                def arm(m, d):
                    label, judge, okw, rkw, _, _ = m
                    k = by_value(fn) if "by-value" in label else fn
                    return outcome(ours(form, d, k, **okw))

                def refs(d):
                    out = {}
                    for m in modes:
                        key = tuple(sorted(m[3].items()))
                        if key not in out:
                            out[key] = outcome(ref(form, d, fn, _rtype(fn), **(m[3] if form == "map_in_arrow" else {})))
                    return out

                rs = refs(df)
                ms = {m[0]: arm(m, df) for m in modes}
                rr_of = {m[0]: rs[tuple(sorted(m[3].items()))] for m in modes}
                if all(o[0] == "ok" for o in list(rs.values()) + list(ms.values())):
                    rows = [(v, {lab: (_split(rr_of[lab], len(vs))[i], _split(o, len(vs))[i]) for lab, o in ms.items()})
                            for i, v in enumerate(vs)]
                elif all(o[0] != "ok" for o in rs.values()) and all(ms[lab] == rr_of[lab] for lab in ms):
                    # the same exception on every arm: one column-level cell
                    rows = [("<column>", {lab: (rr_of[lab], o) for lab, o in ms.items()})]
                else:  # the arms differ and a job raised: every value is its own job (its own exception)
                    rows = []
                    for v in vs:
                        d1 = df_of([v], stype, 2)
                        r1 = refs(d1)
                        rows.append((v, {m[0]: (r1[tuple(sorted(m[3].items()))], arm(m, d1)) for m in modes}))
                for v, per in rows:
                    for lab, (rr, mo) in per.items():
                        judge = next(m[1] for m in MODES if m[0] == lab)
                        cls = classify(mo, rr, judge)
                        if "by-value" in lab and mo != per["raise"][1]:
                            # shipped by value, the kernel must do exactly what it does shipped by reference (the
                            # same compile, the same refusal): a by-value-only refusal is the source not travelling
                            cls = "SHIPPING_DIFF"
                        report.append({"kernel": fn.__name__, "stype": stype, "own": own, "shape": shape,
                                       "value": repr(v), "form": form, "mode": lab,
                                       "class": cls, "ours": repr(mo), "ref": repr(rr)})
    # the engine is on the path: with every compile refused in the workers, every own-type cell under
    # fallback="raise" must be the engine's refusal (a form that bypassed the engine, or lost `fallback`, returns)
    worker_env(sx, PYTHSCRIBE_TEST_FAULT="compile_always_refuses")
    try:
        for fn, stype, own in cells(False):
            df = df_of(VALUES[stype], stype, 2)
            for form in ("pandas_udf", "map_in_arrow"):
                o = outcome(ours(form, df, fn, fallback="raise"))
                report.append({"kernel": fn.__name__, "stype": stype, "own": True, "shape": "values",
                               "value": "<column>",
                               "form": form, "mode": "raise,compile-refused",
                               "class": "ENGINE" if o[:2] == ("raise", "WasmEngineRefusal") else "NOT_ENGINE",
                               "ours": repr(o), "ref": "('raise', 'WasmEngineRefusal')"})
    finally:
        worker_env(sx)
    driver_rows(df_of, report)
    return report


def all_functions():
    """Every function of spark_kernels (annotated or not, any return annotation shape): the driver rows' kernels."""
    return [fn for name, fn in sorted(vars(K).items()) if inspect.isfunction(fn) and fn.__module__ == K.__name__]


def driver_rows(df_of, report):
    """The return type, on the driver (no Spark job): every function x {no returnType, each result Spark type} x form.
    The expectation comes from the ENGINE's return-lane reader (`engine._pl_dtype_of`, the polars entry's), never the
    adapter's: with a lane, exactly that type (or none) is admitted; without one, `pandas_udf` admits any of the four
    types (Spark converts the CPython result, as for the plain form) and nothing else, and `map_in_arrow` admits
    nothing (its column is typed by the annotation only)."""
    import polars as pl
    from pyspark.sql import types as T

    from pythscribe.data import engine as E
    from pythscribe.data import spark as PS

    lanes = {pl.Int64: "LongType", pl.Float64: "DoubleType", pl.Boolean: "BooleanType", pl.String: "StringType"}
    df = df_of([0.5], "double", 1)
    for fn in all_functions():
        lane = lanes.get(E._pl_dtype_of(E.WasmUdf(fn)))
        for tname in [None] + sorted(set(_RET.values())):
            t = getattr(T, tname)() if tname else None
            for form in ("pandas_udf", "map_in_arrow"):
                if lane is not None:
                    want = tname in (None, lane)
                else:
                    want = form == "pandas_udf" and tname is not None
                try:
                    if form == "pandas_udf":
                        PS.pandas_udf(fn, returnType=t)
                    else:
                        PS.map_in_arrow(df, fn, "x", returnType=t)
                    got = True
                except ValueError:
                    got = False
                report.append({"kernel": fn.__name__, "stype": "-", "own": True, "shape": "driver", "value": str(tname),
                               "form": form, "mode": "returnType",
                               "class": "DRIVER_OK" if got == want else "DRIVER_WRONG",
                               "ours": "admitted" if got else "refused", "ref": "admitted" if want else "refused"})


def summary(report):
    from collections import Counter

    by = Counter((r["form"], r["mode"], r["class"]) for r in report)
    return {f"{f}/{m}/{c}": n for (f, m, c), n in sorted(by.items())}
