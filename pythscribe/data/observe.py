"""The observation model (spine requirements R-A2-5, D-1, D-3, D-9, D-11; plan 2.5).

`observe(column, entry, homogeneity)` returns, per row, the Python value the kernel must see. It is
the TEST ORACLE of M3/M4 and is checked here against the live `engine="python"` / `map_elements`
observation (tests/pythscribe/data_engine/test_observe_roundtrip.py, V-A2-2's exit).

The kernel follows Python-native semantics (D-1 (A)): where pandas hands the UDF a NumPy scalar (a
numeric common row dtype `C`), the kernel sees the Python value of the same class (`int`, `float`,
`bool`); that difference is message-only and reported by R-A2-5c, never a value. A missing row is the
CPython object of its kind (float `nan`, `None`, `pd.NA`); annotations never narrow it (D-11).
"""
from __future__ import annotations

import math
from typing import Any

from . import admission as A, layout as L


class _Skipped:
    """polars `skip_nulls=True` (D-9): the UDF is not called on this row; the row stays null."""

    def __repr__(self) -> str:
        return "SKIPPED"


SKIPPED = _Skipped()
_NA_C = {"Int64", "Float64", "string"}  # row dtypes whose na_value is pd.NA


def _pd_na() -> Any:
    import pandas as pd

    return pd.NA


def _missing(kind: int) -> Any:
    if kind == L.AS_NAN_FLOAT:
        return math.nan
    if kind == L.AS_NONE:
        return None
    if kind == L.AS_PD_NA:
        return _pd_na()
    raise ValueError("a NONE_POSSIBLE column has no missing row")


def observe(column: L.ReadColumn, entry: str, homogeneity: Any = None, *, skip_nulls: bool = True) -> list:
    """`column` is the reference reader's decode of one ColumnDesc. `homogeneity` is D-1's common row
    dtype text for `DataFrame.apply(axis=1)` (`str(df.iloc[0].dtype)`), else None."""
    if column.type_tag == L.TIMESTAMP:
        raise ValueError("a timestamp column is never observed by a kernel")
    if entry not in A.ENTRIES:
        raise ValueError(f"unknown entry point {entry!r}")
    C = None if homogeneity is None else str(homogeneity)
    if entry == A.FRAME_APPLY and C is None:
        raise ValueError("DataFrame.apply(axis=1) needs the common row dtype")
    out = []
    for v, ok in zip(column.values, column.valid):
        if not ok:
            if entry in (A.POLARS_ELEMENTS, A.POLARS_BATCHES):
                out.append(SKIPPED if skip_nulls else None)
            elif C is None or C == "object":
                out.append(_missing(column.missing_kind))
            else:  # C._from_sequence re-canonicalises every missing value to C's na_value (D-1)
                out.append(_pd_na() if C in _NA_C else math.nan)
            continue
        if column.type_tag == L.BOOL or type(v) is bool:
            out.append(bool(v))
        elif isinstance(v, float):
            out.append(_pd_na() if C in ("Int64", "Float64") and v != v else float(v))
        elif isinstance(v, int):
            out.append(float(v) if C == "float64" else int(v))
        else:
            out.append(v)
    return out
