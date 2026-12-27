"""Inputs with no rows, for every entry that can be given one: the call, and the same call with one row.

`python tests/pythscribe/checks/strict/strict_empty.py` prints one JSON line per row (the outcome, the body runs and the
records of the empty call and of its one-row twin), so that two builds can be compared."""
from __future__ import annotations

import json
import sys
import tempfile
from collections import namedtuple
from pathlib import Path

import strict_harness as H

# `call(fn, policy, rows)`: the entry on an input of `rows` rows (0 or 1); `plain(fn, rows)`: the same on CPython alone.
# `entry`: the record's entry (None: the host library answers without calling the package)
Row = namedtuple("Row", "shape entry rule compiles call plain")


def _engine(policy):
    from pythscribe import wasm

    return wasm(fallback=policy)


def _udf(fn, policy, **kw):
    from pythscribe import wasm

    return wasm(fn, fallback=policy, **kw)


def _cut(one, rows):
    return one[:rows]


# column dtype -> (a value of it, the rules a column of it can be given, the rules that refuse it whatever their text)
COLUMNS = {
    "int64": (2, ("int_rule", "dec_rule")), "uint8": (2, ("int_rule",)), "Int64": (2, ("int_rule", "dec_rule")),
    "float64": (1.5, ("float_rule", "dec_rule")), "float32": (1.5, ("float_rule",)), "Float64": (1.5, ("float_rule",)),
    "bool": (True, ("bool_rule",)), "boolean": (True, ("bool_rule",)),
    "str": ("a", ("text_rule", "dec_rule")), "string": ("a", ("text_rule",)),
    "category": (1.5, ("float_rule", "dec_rule")), "datetime64[ns]": (0, ("untyped",)), "Sparse[float]": (1.5, ("float_rule",)),
}
OBJECTS = {"int_rule": 2, "float_rule": 1.5, "bool_rule": True, "text_rule": "a", "dec_rule": 1.5, "untyped": "a"}
ROW_RULES = (("row_rule", 2, "x"), ("row_inverse", 1.5, "x"), ("row_bool", True, "x"), ("row_text", "a", "s"), ("dec_row", 1.5, "x"))
POLARS = {"Int64": (2, ("int_rule", "dec_rule")), "UInt8": (2, ("int_rule",)), "Float64": (1.5, ("float_rule", "dec_rule")),
          "Boolean": (True, ("bool_rule",)), "String": ("a", ("text_rule", "dec_rule")), "Date": (None, ("untyped",))}
_NO = {"dec_rule", "dec_row", "d_dec_rule", "column_rule"}


def rows() -> list[Row]:
    import numpy as np
    import pandas as pd
    import polars as pl

    out = []

    def add(shape, entry, rule, call, plain):
        out.append(Row(shape, entry, rule, rule not in _NO, call, plain))

    def columns():
        for dtype, (value, rules) in COLUMNS.items():
            for rule in rules:
                yield dtype, rule, pd.Series([value], dtype=dtype, name="c")
        for rule, value in OBJECTS.items():
            yield "object", rule, pd.Series([value], dtype=object, name="c")

    for dtype, rule, one in columns():
        for na in (None, "ignore"):
            add(f"empty column, {dtype}, na_action={na}", "Series.map", rule,
                lambda f, p, n, one=one, na=na: _cut(one, n).map(f, engine=_engine(p), na_action=na),
                lambda f, n, one=one, na=na: _cut(one, n).map(f, na_action=na))
        add(f"empty column, {dtype}", "udf.series", rule, lambda f, p, n, one=one: _udf(f, p)(_cut(one, n)),
            lambda f, n, one=one: _cut(one, n).map(f))

    # a group with no rows: the day in the middle of three has none
    def group(frame, n):
        """The group with `n` rows (0 or 1), as pandas makes it."""
        days = frame.loc[[0, 0]].set_axis(pd.to_datetime(["2026-01-01", "2026-01-03"]))
        return next(part for _, part in days.resample("D") if len(part) == n)

    for rule, value in (("int_rule", 2), ("float_rule", 1.5), ("dec_rule", 1.5)):
        add("empty group of a column", "udf.series", rule,
            lambda f, p, n, v=value: _udf(f, p)(group(pd.DataFrame({"x": [v]}), n)["x"]),
            lambda f, n, v=value: group(pd.DataFrame({"x": [v]}), n)["x"].map(f))
    for rule, value, field in ROW_RULES:
        for dtype in (None, object):
            one = pd.DataFrame({field: pd.Series([value], dtype=dtype), "other": pd.Series([None], dtype=object)})
            add(f"empty table, {dtype or 'typed'}", "engine.apply.rows", rule, lambda f, p, n, one=one: _udf(f, p)(_cut(one, n)),
                lambda f, n, one=one: _cut(one, n).apply(f, axis=1))
        one = pd.DataFrame({field: [value]})
        add("empty group of a table", "engine.apply.rows", rule, lambda f, p, n, one=one: _udf(f, p)(group(one, n)),
            lambda f, n, one=one: group(one, n).apply(f, axis=1))
        s = pl.DataFrame({field: [value]}).to_struct("s")
        add("empty polars struct column", "udf.polars.rows", rule, lambda f, p, n, s=s: _udf(f, p)(s[:n]),
            lambda f, n, s=s: s[:n].map_elements(f))
    for dtype, (value, rules) in POLARS.items():
        one = pl.Series("s", [value], dtype=getattr(pl, dtype))
        for rule in rules:
            for skip in (True, False):
                add(f"empty polars column, {dtype}, skip_nulls={skip}", "udf.polars", rule,
                    lambda f, p, n, one=one, skip=skip: _udf(f, p, skip_nulls=skip)(one[:n]),
                    lambda f, n, one=one, skip=skip: one[:n].map_elements(
                        f, skip_nulls=skip, return_dtype={"int": pl.Int64, "float": pl.Float64, "str": pl.String}.get(
                            f.__annotations__.get("return"))))
    # rows, but every one of them missing, under the null rule that never calls the function (`rows` 1: one is present)
    for rule, value in (("float_rule", 1.5), ("dec_rule", 1.5)):
        add("all-null column, na_action=ignore", "Series.map", rule,
            lambda f, p, n, v=value: pd.Series([None, v][:n + 1] * 2, dtype=float).map(f, engine=_engine(p), na_action="ignore"),
            lambda f, n, v=value: pd.Series([None, v][:n + 1] * 2, dtype=float).map(f, na_action="ignore"))
        add("all-null polars column, skip_nulls", "udf.polars", rule,
            lambda f, p, n, v=value: _udf(f, p)(pl.Series("s", [None, v][:n + 1] * 2, dtype=pl.Float64)),
            lambda f, n, v=value: pl.Series("s", [None, v][:n + 1] * 2, dtype=pl.Float64).map_elements(f, return_dtype=pl.Float64))
    # arrays of length zero: the engine has no entry for an array
    add("zero-length array", "numpy.ndarray", "int_rule", lambda f, p, n: _udf(f, p)(np.zeros(n, dtype="int64")), None)
    add("zero-length array", "numpy.ndarray", "dec_rule", lambda f, p, n: _udf(f, p)(np.zeros(n)), None)
    # pandas answers an empty axis itself: the package is never called
    for rule, axis in (("row_rule", 1), ("dec_row", 1), ("column_rule", 0)):
        one = pd.DataFrame({"x": [2]})
        add(f"empty table, engine=, axis={axis}", None, rule,
            lambda f, p, n, one=one, axis=axis: _cut(one, n).apply(f, axis=axis, engine=_engine(p)),
            lambda f, n, one=one, axis=axis: _cut(one, n).apply(f, axis=axis))
    return out


def text(out) -> str:
    """An outcome as text: the value with its class, dtype and name, or the exception."""
    if out[0] == "raise":
        return repr(out)
    v = out[1]
    values = v.to_list() if hasattr(v, "to_list") else v
    return f"{type(v).__name__} {getattr(v, 'dtype', '')} {getattr(v, 'name', '')} {values!r}"


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        mod = H.load_rules(Path(tmp))
        for r in rows():
            fn = getattr(mod, r.rule)
            for policy in ("raise", "python"):
                seen = {}
                for n in (0, 1):
                    s = H.observe(fn, lambda: r.call(fn, policy, n))
                    seen[n] = {"out": text(s.out), "body": s.body, "crossings": s.crossings, "warned": s.warned,
                               "records": [list(x) for x in H.rows_of(s.records)]}
                print(json.dumps({"row": [r.shape, r.entry, r.rule, policy], "compiles": r.compiles, "empty": seen[0], "one": seen[1]}))


if __name__ == "__main__":
    sys.exit(main())
