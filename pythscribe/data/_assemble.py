"""Spine M3 (R-A2-9 / R-A2-10): THE output assembler -- a wire result column -> the pandas / polars result that
`engine="python"` (`Series.map`) / `map_elements` would build.

pandas: the oracle runs `lib.map_infer` (or `map_infer_mask` under `na_action="ignore"`) over the UDF's results and
infers the dtype with `lib.maybe_convert_objects`, keeping the ORIGINAL object at every skipped position. The
assembler does exactly that over the kernel's results (`None` at an Optional `None`, the original object at a skipped
row), and takes a fast path (`np.frombuffer`) ONLY when no row is missing, where that inference provably gives the
lane's own dtype (int64 / float64 / bool). The table is gated by the V-A2-9 differential against the live oracle.

polars: always typed from the return annotation (`Int64` / `Float64` / `Boolean`, never `Null`, R-A2-10), built
through the M2 ctypes producer (`_cdata.ExportedArray`; no pyarrow).
"""
from __future__ import annotations

from typing import Any, Callable

from . import layout as L
from ._batch import ResultColumn


def _utf8_views(ch: Any) -> tuple:
    """A UTF8 result chunk's data (a `memoryview`: a row is sliced without a copy) and its `length + 1` offsets."""
    import array

    o = array.array("i")
    o.frombytes(ch.offsets)
    return memoryview(ch.data), o


def _utf8_fill(mv: memoryview, o: Any, valid: Any, row0: int, out: Any, base: int, rows: Any) -> None:
    """THE decoder of a UTF8 result chunk (A.4 A4-E R-A4-24), over the chunk's `_utf8_views`: for each `i` of `rows`
    (row indices of the chunk, whose first row is the column's row `row0`), `out[base + i]` becomes the row as a
    Python `str` -- decoded STRICTLY (`utf-8`, never `utf-8-sig`: every code point, a leading U+FEFF included,
    survives; CPython's `str(b, "utf-8")`, `unicodeobject.c:PyUnicode_DecodeUTF8Stateful` with strict errors; a decode
    failure is a kernel bug and raises `WasmInternalError`, never a replacement character, R-A4-11) -- or `None`
    where `valid[i]` is false (`valid` is None when every row of the chunk has a value). It is ONE loop with no call
    per row, and it needs nothing beyond the standard library: the two adapters below choose `valid`, `out` and
    `rows` once per chunk (`_str_objects`) or once per row asked for (`utf8_rows`)."""
    for i in rows:
        if valid is not None and not valid[i]:
            out[base + i] = None
            continue
        try:
            out[base + i] = str(mv[o[i]:o[i + 1]], "utf-8")
        except UnicodeDecodeError as e:
            from ..decorators import WasmInternalError

            raise WasmInternalError(f"a str result row {row0 + i} is not valid UTF-8 ({e}); refused (never "
                                    "replaced)") from None


class _LsbBits:
    """An Arrow validity bitmap (LSB-first) indexed by row, with the standard library alone."""
    __slots__ = ("bitmap",)

    def __init__(self, bitmap: bytes) -> None:
        self.bitmap = bitmap

    def __getitem__(self, i: int) -> int:
        return (self.bitmap[i >> 3] >> (i & 7)) & 1


def utf8_rows(res: ResultColumn) -> Any:
    """The rows of a UTF8 result column, one at a time and in row order, each through THE decoder (`_utf8_fill`): a
    `str`, or `None` at a null row. A row is decoded only when it is asked for, and nothing beyond the standard
    library is needed (NumPy is an optional dependency): the scalar route takes row 0 from it. A whole column goes
    through `_str_objects`, which runs the same decoder once per chunk."""
    cell = [None]
    pos = 0
    for ch in res.take_chunks():
        mv, o = _utf8_views(ch)
        valid = None if ch.validity is None else _LsbBits(ch.validity)
        for i in range(ch.length):
            _utf8_fill(mv, o, valid, pos, cell, -i, range(i, i + 1))
            yield cell[0]
        pos += ch.length


def _str_objects(res: ResultColumn) -> Any:
    """A UTF8 result column as an object ndarray of Python `str` (`None` at every null row): each chunk's validity is
    unpacked once and THE decoder (`_utf8_fill`) writes the chunk's rows straight into the array. Each chunk is
    released as it is decoded, so the result is held once, not as bytes AND as strings (the peak of a str result)."""
    import numpy as np

    from ..runtime import status as _status

    fault = _status._fault()
    held = []
    out = np.empty(res.length, dtype=object)
    if fault == "utf8_row_dispatch":  # mutant (the assembly-cost rows): the array filled through the row iterator
        rows = utf8_rows(res)
        for i in range(res.length):
            out[i] = next(rows)
        return out
    pos = 0
    for ch in res.take_chunks():
        mv, o = _utf8_views(ch)
        # mutant (V-A4-12 offset-unrebased): a chunk's rows written from the column's start
        base = 0 if fault == "utf8_offset_unrebased" else pos
        valid = _bits(ch.validity, ch.length)
        if fault == "utf8_validity_per_row" and valid is not None:
            valid = _LsbBits(ch.validity)  # mutant (the assembly-cost rows): the bitmap read again at every row
        _utf8_fill(mv, o, valid, pos, out, base, range(ch.length))
        pos += ch.length
        if fault == "utf8_chunks_held":
            held.append(ch)  # mutant (the str-result memory row): the bytes kept while the strings are built
    return out


ARROW_STR_SOURCES = frozenset({"utf8", "large_utf8", "utf8_view"})  # the Arrow reader's `source_dtype` names


def arrow_source(cols: Any) -> bool:
    """THE scope of the bulk str result: True iff the call read at least one str column and every str column it read
    is Arrow-backed (read by the Arrow C Data reader). A str result of any other source (object, python-backed `str` /
    `string`) is built row by row (`_str_objects`)."""
    s = [c for c in cols if c.type_tag == L.UTF8]
    return bool(s) and all(c.source_dtype in ARROW_STR_SOURCES for c in s)


def _arrow_str_result(res: ResultColumn, src: bool, null_dtype: Any) -> Any:
    """The UTF8 result built from the result chunks' own buffers (`StringArray.from_buffers`, no copy, no Python `str`
    per row), as the pandas array the row-by-row assembler would build, or None (declined). Taken only when `src`
    (`arrow_source`), pyarrow and numpy are loaded, some row has a value, every chunk's offsets cut its data into rows
    and every row is valid UTF-8 (a kernel bug otherwise: the row-by-row decode names the row, R-A4-11), and the dtype
    the oracle's inference gives the result's TYPE SET is the pyarrow-backed `StringDtype`. That inference depends only
    on the set of types: {str} with no missing row (asked of THE all-str rule, `_all_str_dtype`), else {str, None}
    (asked of `null_dtype`, the caller's own inference, over one str and `None`). Each chunk is released as it is
    wrapped."""
    import sys

    from ..runtime import status as _status
    from ._normalize import _utf8_bulk_valid, bulk_numpy

    fault = _status._fault()
    np = bulk_numpy()
    pa = sys.modules.get("pyarrow")
    if not (src or fault == "strbulk_any_source"):  # mutant: the scope's source gate ignored
        return None
    if np is None or pa is None or not res.chunks or res.null_count >= res.length:
        return None
    first = None
    for ch in res.chunks:
        mv = memoryview(ch.data)
        if fault != "strbulk_result_unchecked" and not _utf8_bulk_valid(np, mv, ch.offsets, ch.length):
            return None  # mutant above: the kernel's bytes trusted
        if first is None:
            o = np.frombuffer(ch.offsets, dtype="<i4", count=ch.length + 1)
            valid = _bits(ch.validity, ch.length)
            rows = np.flatnonzero(valid) if valid is not None else range(min(ch.length, 1))
            if len(rows):
                i = int(rows[0])
                first = str(mv[int(o[i]):int(o[i + 1])], "utf-8")
    probe = np.array([first] if res.null_count == 0 else [first, None], dtype=object)
    dt = _all_str_dtype(probe) if res.null_count == 0 else null_dtype(probe)
    import pandas as pd

    if not (isinstance(dt, pd.StringDtype) and dt.storage == "pyarrow"):
        return None
    arrays = []
    for ch in res.take_chunks():
        data = bytearray(ch.data) if fault == "strbulk_result_copied" else ch.data  # mutant: Arrow handed a copy
        validity = None if ch.validity is None or fault == "strbulk_validity_dropped" else pa.py_buffer(ch.validity)
        arrays.append(pa.StringArray.from_buffers(ch.length, pa.py_buffer(ch.offsets), pa.py_buffer(data), validity))
        if fault == "strbulk_result_retained":
            _RETAINED.append(bytearray(ch.data))  # mutant: a second copy of each chunk kept with the result
    if fault == "strbulk_chunks_reversed":
        arrays.reverse()
    return pd.array(pa.chunked_array(arrays, type=pa.string()), dtype=dt)


_RETAINED: list = []  # the `strbulk_result_retained` mutant's store (test builds only)


def _all_str_dtype(objs: Any) -> Any:
    """The dtype the inference gives a column whose every row is a str, asked of its first row: over the whole column
    it first allocates scratch arrays of 42 bytes a row (`lib.maybe_convert_objects`), more than the column's pointers."""
    import pandas as pd

    return pd.Series(objs[:1].tolist()).dtype


def _np_values(res: ResultColumn) -> Any:
    import numpy as np

    n = res.length
    if res.type_tag == L.INT64:
        return np.frombuffer(res.data, dtype="<i8", count=n).copy()
    if res.type_tag == L.FLOAT64:
        return np.frombuffer(res.data, dtype="<f8", count=n).copy()
    if res.type_tag == L.BOOL:
        return np.unpackbits(np.frombuffer(res.data, dtype=np.uint8), bitorder="little", count=n).astype(bool)
    raise ValueError(f"unexpected result type tag {res.type_tag}")


def _bits(validity: bytes | None, n: int) -> Any:
    import numpy as np

    if validity is None:
        return None
    return np.unpackbits(np.frombuffer(validity, dtype=np.uint8), bitorder="little", count=n).astype(bool)


def _np_valid(res: ResultColumn) -> Any:
    return _bits(res.validity, res.length)


def pandas_series(res: ResultColumn, index: Any, name: Any, *, skipped: Any = None, fill: Any = None,
                  src: bool = False) -> Any:
    """The `Series.map` result. `skipped` (bool ndarray) marks the rows the UDF was not called on
    (`na_action="ignore"`); `fill` holds the oracle's array the map ran over (each skipped slot keeps its own
    object). `src`: `arrow_source` of the column the map read."""
    import numpy as np
    import pandas as pd
    from pandas._libs import lib

    from ..runtime import status as _status

    fault = _status._fault()
    any_skip = skipped is not None and bool(skipped.any())
    if res.type_tag == L.UTF8:
        if not any_skip or fault == "strbulk_skip_ignored":  # a skipped row keeps its ORIGINAL object, which only
            # the row-by-row build carries (mutant: a column with skipped rows built in bulk)
            arr = _arrow_str_result(res, src, lambda o: pd.Series(lib.maybe_convert_objects(o)).dtype)
            if arr is not None:
                return pd.Series(arr, index=index, name=name)
        # A.4 A4-E: no hand-written dtype rule -- the result objects (`None` at a `None` result, the ORIGINAL object
        # at each skipped row) go through the inference `Series.map` itself runs (`lib.map_infer` ->
        # `maybe_convert_objects`, then the Series constructor's own str inference)
        objs = _str_objects(res)
        if fault == "always_fast_path":
            # mutant (V-A4-12 always-fast-path): the `str` dtype taken whatever the results are
            return pd.Series(objs, index=index, name=name, dtype="str")
        if any_skip:
            objs[skipped] = None if fault == "generic_none" else fill[skipped]
        if res.null_count == 0 and not any_skip and res.length:
            return pd.Series(objs, index=index, name=name, dtype=_all_str_dtype(objs))
        return pd.Series(lib.maybe_convert_objects(objs), index=index, name=name)
    vals = _np_values(res)
    valid = _np_valid(res)
    if (valid is None and not any_skip) or fault == "always_fast_path":
        return pd.Series(vals, index=index, name=name)
    objs = vals.astype(object)
    if valid is not None:
        objs[~valid] = None
    if any_skip:
        objs[skipped] = None if fault == "generic_none" else fill[skipped]
    return pd.Series(lib.maybe_convert_objects(objs), index=index, name=name)


def per_chunk_series(res: ResultColumn, index: Any, name: Any, k: int) -> Any:
    """Test fault `per_chunk_inference` only (V-A2-9b's paired control): the numeric result assembled one chunk of
    `k` rows at a time -- each chunk's validity, and so its dtype, decided alone -- and the pieces concatenated."""
    import pandas as pd
    from pandas._libs import lib

    vals, valid = _np_values(res), _np_valid(res)
    parts = []
    for a in range(0, res.length, k):
        pv = vals[a:a + k]
        pvalid = None if valid is None else valid[a:a + k]
        if pvalid is None or pvalid.all():
            parts.append(pd.Series(pv, index=index[a:a + k], name=name))
        else:
            objs = pv.astype(object)
            objs[~pvalid] = None
            parts.append(pd.Series(lib.maybe_convert_objects(objs), index=index[a:a + k], name=name))
    return pd.concat(parts)


def pandas_rows(res: ResultColumn, index: Any, *, src: bool = False) -> Any:
    """Spine M4 D-M4-5: the `DataFrame.apply(axis=1)` result. The oracle collects the UDF's scalar results in a dict
    `{row position: result}`, builds `Series(results)` and sets `index = df.index` (`FrameApply.wrap_results`,
    pandas 3.0.x); the assembler builds exactly that over the kernel's results (`None` at an Optional `None`). The
    fast path (`np.frombuffer` of the lane dtype) is taken ONLY when no row is missing, where that constructor
    provably gives the lane's own dtype (int64 / float64 / bool); gated by the K2 assembler PBT against the live
    constructor."""
    import pandas as pd

    from ..runtime import status as _status

    if res.type_tag == L.UTF8:
        arr = _arrow_str_result(res, src, lambda o: pd.Series(o.tolist()).dtype)  # `src`: `arrow_source` of the fields
        if arr is not None:
            out = pd.Series(arr)
            out.index = index
            return out
        # A.4 A4-E: the oracle's constructor over the result objects (`None` at a `None` result). `Series(dict)` is
        # `Series(list(values), index=keys)`; the values alone skip a throwaway dict of one entry per row
        objs = _str_objects(res)
        out = pd.Series(objs, dtype=_all_str_dtype(objs)) if res.null_count == 0 else pd.Series(objs.tolist())
        out.index = index
        return out
    vals = _np_values(res)
    valid = _np_valid(res)
    if valid is None or _status._fault() == "k2_always_fast_path":
        out = pd.Series(vals)
    else:
        objs = vals.astype(object)
        objs[~valid] = None
        out = pd.Series(dict(enumerate(objs.tolist())))
    out.index = index
    return out


_PL_DTYPE = {L.INT64: "Int64", L.FLOAT64: "Float64", L.BOOL: "Boolean", L.UTF8: "String"}


def polars_series(res: ResultColumn, name: str) -> Any:
    """The polars result: typed from the annotation even when every row is null (never `Null`, R-A2-10). A.4 A4-E:
    a UTF8 result exports its offsets too (polars `String`, through the M2 ctypes producer; no pyarrow)."""
    import polars as pl

    from ..runtime import status as _status
    from ._cdata import ExportedArray

    if res.type_tag == L.UTF8 and _status._fault() == "polars_str_untyped" and res.null_count == res.length:
        return pl.Series(name, [None] * res.length)  # mutant (V-A4-12 all-null-as-Null): untyped, `Null`
    if res.type_tag == L.UTF8:
        # one exported array per chunk, each released as it is imported; `append` keeps them as polars chunks (no join)
        s = None
        for ch in res.take_chunks():
            part = pl.Series(ExportedArray(L.UTF8, ch.length, ch.data, ch.validity, ch.offsets))
            s = part if s is None else s.append(part)
    else:
        s = pl.Series(ExportedArray(res.type_tag, res.length, res.data, res.validity))
    want = getattr(pl, _PL_DTYPE[res.type_tag])
    if s.dtype != want:  # pragma: no cover - the producer's format string fixes it
        s = s.cast(want)
    return s.alias(name)


def polars_series_inferred(res: ResultColumn, name: str, null_dtype: Callable[[], Any]) -> Any:
    """The polars result typed as polars infers the PLAIN call's (`map_elements` without `return_dtype`: polars-python
    `src/map/series.rs::call_and_collect_anyvalues` -> polars-core `Series::from_any_values(name, values, strict)`):
    the dtype of the first non-null value. A kernel lane returns one Python type (an int64 `int`, a `float`, a
    `bool`, a `str`), whose dtype is the lane's (`polars_series`). When EVERY value is null the installed polars
    decides (polars 2.x: `Null`; polars 1.x: the input's dtype under `skip_nulls`): `null_dtype()` asks it (the
    entry runs polars' own `map_elements` on one row). The annotation never decides it (the polars ROW entry)."""
    import polars as pl

    from ..runtime import status as _status

    if res.null_count == res.length and _status._fault() != "polars_rows_result_lane_typed":
        # (mutant `polars_rows_result_lane_typed`: an all-null result typed by the lane, as R-A2-10 types K1's)
        return pl.Series(name, [None] * res.length, dtype=null_dtype())
    return polars_series(res, name)
