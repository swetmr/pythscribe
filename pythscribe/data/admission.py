"""The admission table (spine requirements R-A2-3, D-1, D-3, D-5, D-8, N-4), the bind-time exact-element
scan (R-A2-3a) and the lane-exactness report (R-A2-5c).

Every refusal is raised through the ONE factory `pythscribe.decorators._refusal` and names the column
(and the parameter when one is bound). Nothing here imports pandas / numpy at import time: the
callers hand pandas objects in, and pandas is reached lazily through them (R-A2-13).

Entry-point names (the lane table's keys): `Series.map`, `DataFrame.apply(axis=1)`,
`polars.map_elements`, `polars.map_batches`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..decorators import WasmEngineRefusal, _refusal

SERIES_MAP = "Series.map"
FRAME_APPLY = "DataFrame.apply(axis=1)"
POLARS_ELEMENTS = "polars.map_elements"
POLARS_BATCHES = "polars.map_batches"
K1_ENTRIES = frozenset({SERIES_MAP, POLARS_ELEMENTS, POLARS_BATCHES})
ENTRIES = K1_ENTRIES | {FRAME_APPLY}

TABLE_PATH = Path(__file__).with_name("lane_exactness.json")


def refuse(message: str, *, reason: str, column: Any, parameter: str | None = None, row: int | None = None,
           index_label: Any = None) -> WasmEngineRefusal:
    who = f"column {column!r}" + (f" (parameter {parameter!r})" if parameter else "")
    return _refusal(WasmEngineRefusal, f"engine=wasm: {who}: {message}", reason=reason, column=column,
                    parameter=parameter, row=row, index_label=index_label)


def qn(x: Any) -> str:
    t = type(x)
    return f"{t.__module__}.{t.__qualname__}"


def int_text(v: int) -> str:
    """THE diagnostic text of an int a refusal names: `f"{v}"`, CPython's own decimal conversion under the
    interpreter's CURRENT int-to-str digit limit (`sys.set_int_max_str_digits`; `PyObject_Format` ->
    `Objects/longobject.c:long_to_decimal_string_internal`, which rejects an over-limit int by its size before
    converting). Only an exact int that conversion refuses (its `ValueError`: the digit limit) is summarised by its
    sign and bit length (`int.bit_length` never converts to decimal), so the refusal still reaches the fallback
    authority, whatever the size; any other error propagates."""
    from ..runtime import status as _status

    n = int.bit_length(v)
    if _status._fault() == "int_text_fixed_bits":  # mutant: a fixed 128-bit bound instead of CPython's limit
        return int.__repr__(v) if n <= 128 else f"{'-' if v < 0 else ''}<an int of {n} bits>"
    try:
        return f"{v}"
    except ValueError:
        if type(v) is not int:
            raise
    return f"{'-' if v < 0 else ''}<an int of {n} bits>"


# --------------------------------------------------------------------------------------- the keys
def _storage(dtype: Any) -> str | None:
    return getattr(dtype, "storage", None) if type(dtype).__name__ == "StringDtype" else None


def column_key(s: Any) -> str:
    """The ONE column key (called by the binder and by scripts/gen_lane_exactness.py): the dtype name,
    plus the storage for strings and the category value dtype. Ported verbatim from the r12
    generator prototype (specs/.../evidence/lane_exactness/gen_lane_exactness.py)."""
    d = s.dtype
    if type(d).__name__ == "CategoricalDtype":
        cd = d.categories.dtype
        st = _storage(cd)
        return f"category<{cd}{'/' + st if st else ''}>"
    st = _storage(d)
    if st is not None:
        return f"{d}/{st}"
    if str(d) == "object":
        kinds = {qn(v) for v in s.dropna()}
        return "object<str>" if kinds <= {"builtins.str"} else "object<int>" if kinds <= {"builtins.int"} else "object<mixed>"
    return str(d)


def row_dtype_key(C: Any) -> str:
    """The row-dtype twin of `column_key` (r13, B-r12-2): `C` keyed WITH its storage, so python- and
    pyarrow-backed `str` / `string` row dtypes never alias into one cell."""
    if C is None:
        return "-"
    st = _storage(C)
    return f"{C}/{st}" if st is not None else str(C)


def holds_python_objects(s: Any) -> bool:
    """The ONE storage predicate of R-A2-3a (r13): True for a python-storage `StringDtype` (pandas 3's
    default `str` without pyarrow included), an `object` column, and a categorical whose categories
    are `object`- or python-string-backed. The scan trigger is THIS, unconditionally."""
    d = s.dtype
    if type(d).__name__ == "CategoricalDtype":
        cd = d.categories.dtype
        return str(cd) == "object" or _storage(cd) == "python"
    return str(d) == "object" or _storage(d) == "python"


# ---------------------------------------------------------------------------------- the lane table
@dataclass(frozen=True)
class FieldReport:
    verdict: str          # exact | scan | marked | absent
    report: bool          # verdict not in {exact, scan}
    note: str


def load_table(path: Path | None = None) -> dict:
    """The generated table (`pythscribe/data/lane_exactness.json`, spine plan 0.4). A missing file, an
    unreadable one, or one generated on another pandas minor gives NO cells: every field is reported
    (marked by default)."""
    try:
        t = json.loads((path or TABLE_PATH).read_text(encoding="utf-8"))
        import pandas as pd

        minor = ".".join(pd.__version__.split(".")[:2])
        if ".".join(str(t.get("meta", {}).get("pandas", "")).split(".")[:2]) != minor:
            return {"cells": {}, "meta": t.get("meta", {})}
        return t
    except Exception:
        return {"cells": {}, "meta": {}}


def field_report(entry: str, C: Any, key: str, missing: bool, table: dict | None = None) -> FieldReport:
    """R-A2-5c: decides ONLY the report bit. `C` is `row_dtype_key(...)` text or `-` (K1)."""
    cells = (load_table() if table is None else table).get("cells", {})
    cell = cells.get(f"{entry}|{C if C else '-'}|{key}|{'missing' if missing else 'none'}")
    if cell is None:
        return FieldReport("absent", True, f"row field is not measured under {entry}")
    v = cell.get("verdict")
    if v in ("exact", "scan"):
        return FieldReport(v, False, "")
    return FieldReport("marked", True, f"field is {cell.get('plain')} under {entry}; the message is the pinned 3.14.7 text")


# ------------------------------------------------------------------------------ the bind-time scan
def stored_objects(s: Any) -> list:
    """The column's NON-MISSING stored objects as a plain `list`, through the public API
    (`to_numpy()` + `isna()`; for a categorical, its categories)."""
    if type(s.dtype).__name__ == "CategoricalDtype":
        return list(s.cat.categories)
    vals = s.to_numpy(dtype=object)
    miss = s.isna().to_numpy()
    return [v for v, m in zip(vals.tolist(), miss.tolist()) if not m]


_ELEM_OF = {"string": "list[str]", "integer": "list[int]", "floating": "list[float]", "boolean": "list[bool]"}


def scan_column(s: Any, column: Any, parameter: str | None = None, elem: str = "list[str]") -> None:
    """R-A2-3a: `_non_exact(elem, <the non-missing stored objects>)` over a Python-object-backed column
    (over the categories of a categorical). A non-exact element is refused `column-element-not-exact`,
    naming the parameter, the column and the first non-exact class."""
    from ..runtime import _non_exact, EXACT_ELEM

    objs = stored_objects(s)
    if _non_exact(elem, objs):
        bad = next((o for o in objs if type(o) is not EXACT_ELEM[elem]), objs)
        cls = type(bad).__qualname__ if type(bad).__module__ == "__main__" else qn(bad)
        raise refuse(f"holds a {cls} element ({bad!r}) where engine=\"python\" passes that object and the "
                     f"kernel would see a plain {EXACT_ELEM[elem].__name__}; {cls} is not exactly "
                     f"{EXACT_ELEM[elem].__name__}",
                     reason="column-element-not-exact", column=column, parameter=parameter)


# ----------------------------------------------------------------------------- the dtype classes
_NP_INT = {"int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64"}
_NP_FLOAT = {"float32", "float64"}
_MASKED_INT = {"Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32", "UInt64"}
_MASKED_FLOAT = {"Float32", "Float64"}


def dtype_class(s: Any) -> str:
    """One of: np-int, np-float, np-bool, masked-int, masked-float, boolean, str-python, str-pyarrow,
    category, datetime, object, arrow-other, multi, other. Never raises."""
    d = s.dtype
    name = str(d)
    tn = type(d).__name__
    if tn == "CategoricalDtype":
        return "category"
    if tn == "StringDtype":
        return "str-python" if d.storage == "python" else "str-pyarrow"
    if tn == "ArrowDtype":
        return "arrow-other"
    if tn == "DatetimeTZDtype" or name.startswith("datetime64"):
        return "datetime"
    if name in _NP_INT:
        return "np-int"
    if name in _NP_FLOAT:
        return "np-float"
    if name == "bool":
        return "np-bool"
    if name in _MASKED_INT:
        return "masked-int"
    if name in _MASKED_FLOAT:
        return "masked-float"
    if name == "boolean":
        return "boolean"
    if name == "object":
        return "object"
    return "other"


def admit_series(s: Any, column: Any, *, entry: str, parameter: str | None = None, reads: bool = True) -> str:
    """R-A2-3 for one column under one entry point: the dtype class, or a named refusal. Then, for
    every Python-object-backed column, the R-A2-3a scan (storage-triggered, unconditional; the
    table only decides the report bit). Returns the dtype class (for `object`: `object:<elem>`)."""
    if entry not in ENTRIES:
        raise ValueError(f"unknown entry point {entry!r}")
    k = dtype_class(s)
    dt = str(s.dtype)
    if k == "other":
        raise refuse(f"dtype {dt} is not admitted under engine=wasm", reason="dtype-not-admitted",
                     column=column, parameter=parameter)
    if k == "arrow-other":
        raise refuse(f"pyarrow-backed dtype {dt} is not admitted (its observation is not pinned)",
                     reason="arrow-dtype-not-admitted", column=column, parameter=parameter)
    if k == "category":
        if entry == SERIES_MAP:
            raise refuse("a category column is not admitted under Series.map (Categorical.map calls the UDF once "
                         "per category and may return a category dtype)", reason="category-under-map",
                         column=column, parameter=parameter)
        cd = s.dtype.categories.dtype
        cdc = "str" if (_storage(cd) is not None or str(cd) == "str") else str(cd)
        if cdc not in ("str", "int64", "float64", "object"):
            raise refuse(f"category<{cd}> is not admitted (categories must be str/int/float)",
                         reason="dtype-not-admitted", column=column, parameter=parameter)
    if k == "datetime" and reads:
        raise refuse(f"dtype {dt}: reading a timestamp in a kernel is refused (timestamps are not supported in a kernel yet)",
                     reason="timestamp-read", column=column, parameter=parameter)
    if k == "object":
        return "object:" + _admit_object(s, column, parameter)
    if holds_python_objects(s):
        elem = "list[str]"
        if k == "category" and str(s.dtype.categories.dtype) == "object":
            elem = _ELEM_OF.get(_infer(s.cat.categories), "")
            if not elem:
                raise refuse("object categories of mixed or unsupported type are not admitted",
                             reason="object-mixed", column=column, parameter=parameter)
        scan_column(s, column, parameter, elem)
    return k


def _infer(values: Any) -> str:
    import pandas as pd

    return pd.api.types.infer_dtype(values, skipna=True)


def prefilter_objects(s: Any) -> list:
    """What D-8's `infer_dtype` pre-filter reads: the column's objects without its `None` markers. pandas 2.2's
    `infer_dtype(skipna=True)` does not skip `None` in a float column ([1.0, None] -> "mixed-integer-float"; pandas 3
    says "floating"); every other marker (a float nan, NaT, pd.NA, ...) is left to `infer_dtype`'s own skipna exactly as
    before, so on pandas 3 the class is the same as `infer_dtype(s, skipna=True)`'s for every column."""
    return [v for v in s.to_numpy(dtype=object).tolist() if v is not None]


def _admit_object(s: Any, column: Any, parameter: str | None) -> str:
    """D-8 (a): a homogeneous object column whose every non-missing element has the EXACT builtin type
    of one of bool/int/float/str (`infer_dtype` is only a pre-filter; the exact pass is THE R-A2-3a
    `_non_exact` call), every missing marker exactly `None` or (float, str) a float `nan`, ints in i64."""
    from ..runtime import status as _status

    inferred = _infer(s if _status._fault() == "object_prefilter_skipna" else prefilter_objects(s))  # (mutant: skipna)
    elem = _ELEM_OF.get(inferred)
    if elem is None:
        why = "it holds no non-missing value to type" if inferred == "empty" else f"infer_dtype is {inferred!r}"
        raise refuse(f"object column is not admitted ({why}; a column must hold one exact builtin type)",
                     reason="object-mixed" if inferred != "empty" else "object-dtype", column=column, parameter=parameter)
    scan_column(s, column, parameter, elem)  # the exact-type pass IS the R-A2-3a call (r12 S7)
    vals = s.to_numpy(dtype=object).tolist()
    miss = s.isna().to_numpy().tolist()
    kinds = set()
    for i, (v, m) in enumerate(zip(vals, miss)):
        if not m:
            continue
        if v is None:
            kinds.add("none")
        elif type(v) is float and v != v:
            kinds.add("nan")
        else:
            raise refuse(f"row {i}: missing marker {v!r} ({qn(v)}) is neither None nor a float nan",
                         reason="object-missing-mixed", column=column, parameter=parameter, row=i)
    if "nan" in kinds and elem in ("list[int]", "list[bool]"):
        raise refuse("an object int/bool column whose missing marker is a float nan is not admitted",
                     reason="object-missing-mixed", column=column, parameter=parameter)
    if kinds == {"none", "nan"} and elem == "list[str]":
        raise refuse("an object str column mixing None and nan missing markers is not admitted",
                     reason="object-missing-mixed", column=column, parameter=parameter)
    if elem == "list[int]":
        for i, (v, m) in enumerate(zip(vals, miss)):
            if not m and not -2**63 <= v < 2**63:
                raise refuse(f"row {i}: int {int_text(v)} does not fit int64 (an int beyond int64 is not supported yet)", reason="object-int-out-of-range",
                             column=column, parameter=parameter, row=i)
    return elem[5:-1] + (":nan" if kinds == {"nan"} and elem == "list[str]" else "")


# ------------------------------------------------------------------------------ K2 (D-1, N-4)
ROW_C_ADMITTED = {"object", "str", "string", "int64", "float64", "Int64", "Float64"}
_NP_INT_CLASSES = {f"np-int:{t}" for t in ("int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64")}
# The column classes D-1 admits under each common row dtype C: the ones whose row value the engine reproduces exactly
# as pandas builds it. Under C = float64 that includes every NumPy integer column (OQ1 (a), owner 2026-11-19): pandas'
# row is one float64 array (`FrameColumnApply.series_generator` -> `BlockManager._interleave`, NumPy's int -> float64
# assignment cast), so the UDF receives `np.float64` -- rounded past 2**53, as pandas rounds it; `engine.field_lane`
# hands the kernel that same cast.
_D1_EXACT = {
    "str": {"str-python", "str-pyarrow", "category:str"},
    "string": {"str-python", "str-pyarrow", "category:str"},
    "int64": {"np-int:int8", "np-int:int16", "np-int:int32", "np-int:int64", "np-int:uint8", "np-int:uint16",
              "np-int:uint32"},
    "float64": {"np-float:float32", "np-float:float64"} | _NP_INT_CLASSES,
    "Int64": {f"masked-int:{t}" for t in ("Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32")},
    "Float64": {"masked-float:Float32", "masked-float:Float64"},
}


def _int_under_float_refused() -> bool:
    from ..runtime import status as _status

    return _status._fault() == "d1_int_under_float_refused"


def row_dtype(df: Any) -> Any:
    """D-1: the common row dtype over ALL columns, from pandas itself (`df.iloc[0].dtype`), or None for
    an empty frame (the oracle calls nothing)."""
    return df.iloc[0].dtype if len(df) else None


def _cell_class(s: Any) -> str:
    k = dtype_class(s)
    if k == "category":
        cd = s.dtype.categories.dtype
        return "category:str" if (_storage(cd) is not None or str(cd) in ("str", "object")) else f"category:{cd}"
    if k in ("np-int", "np-float", "masked-int", "masked-float"):
        return f"{k}:{s.dtype}"
    return k


def admit_frame(df: Any, projected: list) -> Any:
    """K2 admission: N-4's label rules, then D-1's conversion rule over the projected columns. Returns
    `C` (or None for an empty frame). Every refusal names its column. The per-column R-A2-3 table and
    the R-A2-3a scan run once per column in `_pandas_reader.read_frame`."""
    cols = df.columns
    if type(cols).__name__ == "MultiIndex":
        raise refuse("MultiIndex columns are not admitted", reason="multiindex-columns", column=list(cols)[:1])
    for key in projected:
        hits = [c for c in cols if type(c) is type(key) and c == key]
        if not hits:
            raise refuse(f"row[{key!r}] is not a column label of this frame (pandas 3 has no positional fallback)",
                         reason="column-not-a-label", column=key)
        if len(hits) > 1:
            raise refuse("the frame has duplicate column labels; row[...] would be a Series",
                         reason="duplicate-column-label", column=key)
    C = row_dtype(df)
    if C is None:
        return None
    ck = str(C)
    if ck not in ROW_C_ADMITTED:
        raise refuse(f"the frame's common row dtype is {ck}, which is not admitted under apply(axis=1)",
                     reason="row-dtype-not-admitted", column=projected[0] if projected else None)
    for key in projected:  # (each column's own R-A2-3 admission + scan runs once, in read_frame)
        s = df[key]
        admitted = _D1_EXACT[ck] if ck != "object" else None
        if admitted is not None and ck == "float64" and _int_under_float_refused():
            admitted = admitted - _NP_INT_CLASSES  # the paired control: the pre-OQ1 refusal
        if admitted is not None and _cell_class(s) not in admitted:
            raise refuse(f"dtype {s.dtype} converted to the row dtype {ck} would change its value or type",
                         reason="row-conversion-not-exact", column=key)
    return C


# ------------------------------------------------------------------------------------ the probe
def _column_mark_probe() -> bool:
    """R-A2-5c: True iff the binder's report and scan are in place, including the call-boundary legs
    (R-A1-11 `_admission_verdict`); any exception gives False."""
    try:
        import enum

        import pandas as pd

        class Mode(enum.StrEnum):
            FAST = "fast"

        t = load_table()
        if not field_report(FRAME_APPLY, "int64", "int64", False, t).report:
            return False
        if field_report(SERIES_MAP, "-", "str/python", False, t).verdict != "scan":
            return False
        if field_report(FRAME_APPLY, "object", "int64", False, t).verdict != "exact":
            return False
        s = pd.Series([Mode.FAST], dtype=pd.StringDtype("python"))
        try:
            admit_series(s, "c", entry=SERIES_MAP)
            return False
        except WasmEngineRefusal as e:
            if e.reason != "column-element-not-exact":
                return False
        from ..runtime import _admission_verdict  # noqa: F401  (R-A1-11, plan 2.7)

        return False  # the remaining legs are pinned when the call boundary lands (plan 2.7)
    except Exception:
        return False
