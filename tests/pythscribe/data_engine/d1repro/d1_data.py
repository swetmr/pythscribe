"""Input datasets of the reproducibility corpus (keys of d1_corpus `data`), plus the edge vectors.

Every dataset is a zero-argument constructor, so each cell gets a fresh object. NaN payloads are built from raw
64-bit patterns (`np.uint64(...).view(np.float64)`), never from float arithmetic, so the input bits are exact.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import polars as pl

NAN, INF = float("nan"), float("inf")
NNAN = -abs(NAN)
FLOAT_EDGE = [0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 2.5, -2.5, 1e300, -1e300, 5e-324, INF, -INF, NAN, NNAN,
              9007199254740993.0, 123.456]
INT_EDGE = [0, 1, -1, 7, -7, 2 ** 53, 2 ** 53 + 1, 2 ** 62, -(2 ** 62), 2 ** 63 - 1, -(2 ** 63)]
STR_EDGE = ["", "a", " a b ", "ß", "ǅ", "İ", "ﬃ", "Σ", "ΑΣ", "́e", "𝔘", "\x00", "\x1c", "　x",
            "١٢٣", "１２３", "Hello World", "abc", "1e5", " 42 "]
# NaN payloads (bit patterns): the default quiet NaN, quiet NaNs with low / high payload bits, the negative
# quiet NaN, negative with a payload, and a signalling pattern (quiet bit clear, payload non-zero).
NAN_PAYLOAD_BITS = [0x7FF8000000000000, 0x7FF8000000000001, 0x7FFFFFFFFFFFFFFF, 0x7FF8DEADBEEF0001,
                    0xFFF8000000000000, 0xFFF800000000ABCD, 0x7FF0000000000001, 0xFFF4000000000000]


def S(v, dtype=None):
    return pd.Series(v, dtype=dtype)


def nan_payloads() -> pd.Series:
    bits = np.array(NAN_PAYLOAD_BITS + [0x3FF0000000000000, 0x8000000000000000], dtype=np.uint64)
    return pd.Series(bits.view(np.float64))


DATA = {
    "float": lambda: S([0.5, -1.25, 3.0, 0.0, -0.0, 1e10, 7.7]),
    "float_pos": lambda: S([0.5, 1.0, 2.25, 3.7, 10.0, 100.5]),
    "unit": lambda: S([0.0, 0.25, -0.5, 0.9]),
    "ge1": lambda: S([1.0, 1.5, 10.0]),
    "int": lambda: S([0, 1, -3, 42, 7, 100], "int64"),
    "int_small": lambda: S([0, 1, 2, 3, 5, 10], "int64"),
    "int_big": lambda: S([3037000500, 2, -5], "int64"),
    "int_na": lambda: S([1, None, 3], "Int64"),
    "str": lambda: S(["  Alice Smith ", "bob", "ab cd", "", "ÉCOLE straße", "x1y2z3", "a\tb", "𝔘nicode", "gold"],
                     "str"),
    "str_na": lambda: S(["a b", None, " 555-246-8100 ", "5552468100"], "str"),
    "digits": lambda: S(["4539578763621486", "1234567812345678", "79927398713"], "str"),
    "emails": lambda: S(["A.B@ex.com", "joe@site.org"], "str"),
    "prices": lambda: S(["$1,234.50", "12", "n/a"], "str"),
    "dates": lambda: S(["2024-01-05", "1999-12-31"], "str"),
    "tiers": lambda: S(["gold", "silver", "bronze", "gold"], "str"),
    "intstr": lambda: S(["12", " 7 ", "x", "-3", "٣"], "str"),
    "hexstr": lambda: S(["ff", "10", "7"], "str"),
    "floatstr": lambda: S(["1.5", " 2e3 ", "nan", "abc", "-0.0"], "str"),
    "float64_nan": lambda: S([1.0, NAN, -2.0]),
    "Float64_NA": lambda: S([1.0, None, -2.0], "Float64"),
    "object_None_float": lambda: S([1.0, None, 2.5], "object"),
    "Int64_NA": lambda: S([1, None, -2], "Int64"),
    "str_nan": lambda: S(["a", None, "b"], "str"),
    "stringpa_NA": lambda: S(["a", None, "b"], "string[pyarrow]"),
    "object_None_str": lambda: S(["a", None, "b"], "object"),
    "bool_NA": lambda: S([True, None, False], "boolean"),
    "datetime_NaT": lambda: pd.Series(pd.to_datetime(["2024-01-01", None])),
    "category_nan": lambda: pd.Series(pd.Categorical(["a", None, "b"])),
    "float_edge": lambda: S(FLOAT_EDGE),
    "int_edge": lambda: S(INT_EDGE, "int64"),
    "str_edge": lambda: S(STR_EDGE, "str"),
    "float_nanpay": nan_payloads,
    # rows
    "rows_abn": lambda: pd.DataFrame({"a": [0.0, 1.0], "b": [1.0, 3.0], "N": pd.Series([10, 20], dtype="int64")}),
    "rows_ab": lambda: pd.DataFrame({"A": [1.0, 2.5, -3.0], "B": [0.5, -1.0, 4.0]}),
    "rows_loan": lambda: pd.DataFrame({"principal": [1000.0, 2500.0], "rate": [0.05, 0.0],
                                       "months": pd.Series([12, 24], dtype="int64")}),
    "rows_ship": lambda: pd.DataFrame({"distance": [10.0, 2000.0, NAN], "weight": [5.0, 30.0, 1.0]}),
    "rows_tier": lambda: pd.DataFrame({"tier": S(["gold", "silver", "x"], "str"), "balance": [10.0, 20.0, 30.0]}),
    "rows_names": lambda: pd.DataFrame({"first": S([" Ann", "Bo "], "str"), "last": S(["Lee ", " Ng"], "str")}),
    "rows_int": lambda: pd.DataFrame({"x": S([1, 2, 3], "int64"), "y": S([4, 5, -6], "int64")}),
    "rows_mixed": lambda: pd.DataFrame({"x": S([1, 2, 3], "int64"), "f": [0.5, 1.5, -2.0]}),
    "rows_nullable": lambda: pd.DataFrame({"a": S([1.0, None, 3.0], "Float64")}),
    "rows_nan": lambda: pd.DataFrame({"A": [1.0, NAN, 3.0], "B": [1.0, 2.0, NAN]}),
    "rows_str_nan": lambda: pd.DataFrame({"tier": S(["gold", None, "x"], "str"), "balance": [10.0, 20.0, 30.0]}),
    "rows_obj_none": lambda: pd.DataFrame({"tier": S(["gold", None, "x"], "object"), "balance": [10.0, 20.0, 30.0]}),
    # polars
    "pl_int": lambda: pl.Series("x", [1, 2, -3], dtype=pl.Int64),
    "pl_float": lambda: pl.Series("x", [1.5, -2.0, 0.0], dtype=pl.Float64),
    "pl_float_pos": lambda: pl.Series("x", [1.5, 2.0, 9.0], dtype=pl.Float64),
    "pl_str": lambda: pl.Series("x", ["a b", " 555-246-8100 ", "", "ß"], dtype=pl.String),
    "pl_float_null": lambda: pl.Series("x", [1.0, None, -2.0, float("nan")], dtype=pl.Float64),
    "pl_int_null": lambda: pl.Series("x", [1, None, -2], dtype=pl.Int64),
    "pl_str_null": lambda: pl.Series("x", ["a", None, "b"], dtype=pl.String),
    "pl_rows": lambda: pl.DataFrame({"A": [1.0, 2.5], "B": [0.5, -1.0]}),
}
# the edge vectors an element kernel on these datasets also runs on (float kernels get the NaN payloads too)
EDGE_FOR = {"float": ("float_edge", "float_nanpay"), "float_pos": ("float_edge", "float_nanpay"),
            "unit": ("float_edge", "float_nanpay"), "ge1": ("float_edge", "float_nanpay"),
            "int": ("int_edge",), "int_small": ("int_edge",), "str": ("str_edge",)}
