"""Results belong to their input rows by an explicit row id, never by position.

An engine does not promise to return rows in input order (Spark repartitions, Flink runs parallel tasks), so a result
column pasted beside `inputs.head(k)` can show one row's input next to another row's result. Every demo therefore
carries `trip_id` (`data.load_trips` adds it: the row's position in the fixed load order) through each computation and
joins by it:

    shown = align.attach(inputs, results)             # inputs + result columns, joined on trip_id
    ok, bad = align.belongs(shown, kernels.tip_pct, ["tip_amount", "fare_amount"], "tip_pct")

`belongs` recomputes the kernel on CPython for every displayed row and compares it with the result shown beside it
(floats by their bits, a missing value as missing). `permutation_control` is its paired control: the same results
permuted and attached BY POSITION must make `belongs` fail, while the attach by id still passes.
"""
from __future__ import annotations

import math
import struct
from typing import Any, Callable

import pandas as pd

ID = "trip_id"


class AlignmentError(ValueError):
    """The results do not hold exactly the input rows' ids (a missing, extra or repeated id)."""


def to_pandas(results: Any) -> pd.DataFrame:
    """A pandas DataFrame from a pandas / polars DataFrame or a pyarrow Table."""
    if isinstance(results, pd.DataFrame):
        return results
    if hasattr(results, "to_pandas"):
        try:
            return results.to_pandas(use_pyarrow_extension_array=False)  # polars
        except TypeError:
            return results.to_pandas()  # pyarrow
    raise TypeError(f"cannot read results of type {type(results).__name__}")


def attach(inputs: pd.DataFrame, results: Any, on: str = ID) -> pd.DataFrame:
    """`inputs` with the result columns of `results` beside each row, matched by the id column `on`."""
    res = to_pandas(results)
    if on not in inputs.columns or on not in res.columns:
        raise AlignmentError(f"both sides need the id column {on!r}")
    rid = res[on]
    if rid.duplicated().any():
        raise AlignmentError(f"{int(rid.duplicated().sum())} repeated {on} in the results")
    missing = set(inputs[on]) - set(rid)
    if missing:
        raise AlignmentError(f"{len(missing)} input rows have no result (e.g. {on}={sorted(missing)[0]})")
    cols = [c for c in res.columns if c != on]
    picked = res.set_index(on).loc[inputs[on].to_numpy(), cols]
    out = inputs.reset_index(drop=True).copy()
    for c in cols:
        out[c] = picked[c].to_numpy()
    return out


def positional(inputs: pd.DataFrame, results: Any, on: str = ID) -> pd.DataFrame:
    """The WRONG attach, for the control only: the first len(inputs) result rows pasted beside the inputs in order."""
    res = to_pandas(results).reset_index(drop=True).head(len(inputs))
    out = inputs.reset_index(drop=True).copy()
    for c in res.columns:
        if c != on:
            out[c] = res[c].to_numpy()
    return out


def _missing(v: Any) -> bool:
    return v is None or v is pd.NA or (isinstance(v, float) and math.isnan(v))


def same_cell(got: Any, want: Any) -> bool:
    """One displayed result against CPython's: floats by their bits (sign of zero, NaN sign), a None result as
    missing (pandas stores a `str` column's None as nan), anything else by type and value."""
    if want is None:
        return _missing(got)
    if isinstance(want, float):
        return isinstance(got, float) and struct.pack("<d", got) == struct.pack("<d", want)
    return type(got) is type(want) and got == want


def belongs(shown: pd.DataFrame, fn: Callable, in_cols: list[str], out_col: str) -> tuple[bool, list[int]]:
    """True when every row's `out_col` equals `fn` run by CPython on that row's own inputs (a row kernel receives a
    dict of `in_cols`, an element kernel the one value); the second item lists the rows that differ."""
    bad = []
    for i, rec in enumerate(shown[in_cols + [out_col]].to_dict("records")):
        arg = rec[in_cols[0]] if len(in_cols) == 1 else {c: rec[c] for c in in_cols}
        if len(in_cols) == 1 and _missing(arg):
            arg = None
        if not same_cell(rec[out_col], fn(arg)):
            bad.append(i)
    return not bad, bad


def permutation_control(inputs: pd.DataFrame, results: Any, fn: Callable, in_cols: list[str], out_col: str,
                        on: str = ID) -> dict:
    """The paired control of `belongs`: the results rotated by one row (no row keeps its place) and attached BY
    POSITION must fail `belongs`; attached by id they must pass. Returns the observations."""
    res = to_pandas(results).reset_index(drop=True)
    picked = attach(inputs, res, on)[[on] + [c for c in res.columns if c != on]]
    rotated = pd.concat([picked.iloc[1:], picked.iloc[:1]], ignore_index=True)
    by_pos, bad_pos = belongs(positional(inputs, rotated, on), fn, in_cols, out_col)
    by_id, bad_id = belongs(attach(inputs, rotated, on), fn, in_cols, out_col)
    return {"rows": len(inputs), "positional_holds": by_pos, "positional_rows_differ": len(bad_pos),
            "by_id_holds": by_id, "by_id_rows_differ": len(bad_id)}
