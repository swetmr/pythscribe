"""ONE reading authority: `read_column(source, name) -> NormalizedColumn` (spine requirements R-A2-2).

pandas is NEVER read through `DataFrame/Series.__arrow_c_stream__` for numpy-backed or masked columns
(C-1: it needs pyarrow; C-2: it turns float64 NaN into null). Each storage is read through its own
public API:
  * numpy dtypes        -> the buffer protocol (format / itemsize / contiguity checked);
  * masked dtypes       -> `to_numpy(dtype=..., na_value=<placeholder>)` + `isna()` (never `_data`/`_mask`);
  * python-backed `str` -> its object ndarray, UTF-8 encoded per element (an O(n) Python loop);
  * `category`          -> `.cat.codes` + `.cat.categories`;
  * datetime            -> int64 + unit + tz (the wire carries it; a kernel READING it is refused, D-5);
  * pyarrow-backed `str`/`string` -> `Series.__arrow_c_stream__` (pyarrow is present by definition;
                           we never `import pyarrow`); on pandas 2.2, which has no Series capsule, the array's
                           own `__arrow_array__()` ChunkedArray (the same chunks; `arrow_source`);
  * `object`            -> D-8.
Any other PyCapsule producer (polars, DuckDB, a pyarrow array) goes through `_cdata.read_arrow`.
Admission (R-A2-3) and the R-A2-3a scan run first, in `admission.admit_series`.
"""
from __future__ import annotations

import math
import struct
from contextlib import contextmanager
from typing import Any, Iterator

from .._exc_text import exc_str as _exc_str
from . import _cdata, admission as A, layout as L
from ._normalize import (DictIndexOutOfRange, InvalidUtf8, LayoutError, LayoutTooLarge, NormalizedColumn,
                         _utf8_buffer, encode_str_objects, mask_to_validity, null_count_of)

_NP_TAG = {"int8": L.INT8, "int16": L.INT16, "int32": L.INT32, "int64": L.INT64, "uint8": L.UINT8,
           "uint16": L.UINT16, "uint32": L.UINT32, "uint64": L.UINT64, "float32": L.FLOAT32, "float64": L.FLOAT64}
_MASKED_NP = {"Int8": "int8", "Int16": "int16", "Int32": "int32", "Int64": "int64", "UInt8": "uint8",
              "UInt16": "uint16", "UInt32": "uint32", "UInt64": "uint64", "Float32": "float32", "Float64": "float64"}
_QNAN = struct.pack("<d", math.nan)  # 0x7ff8000000000000, the canonical quiet NaN (R-A2-5)


def _buffer(arr: Any, column: Any) -> memoryview:
    """The M2 `check_array_buffer` discipline: a C-contiguous buffer of the expected item size."""
    import numpy as np

    a = np.ascontiguousarray(arr)  # a non-contiguous view is re-laid (layout only)
    mv = memoryview(a)
    if not mv.c_contiguous or mv.itemsize != a.dtype.itemsize:
        raise LayoutError(f"column {column!r}: buffer is not a contiguous {a.dtype} buffer")
    return mv.cast("B")


def missing_kind_of(dtype: Any) -> int:
    """THE missing kind a pandas dtype hands a UDF: what its `na_value` IS, never what the dtype is NAMED (pandas 2.2's
    `string[pyarrow_numpy]` is named `string` and hands `nan`; pandas 3's `str` hands `nan`, `string` hands pd.NA; a
    masked dtype hands pd.NA). pd.NA -> AS_PD_NA, a float nan -> AS_NAN_FLOAT, anything else (None, no `na_value`)
    -> AS_NONE. The one authority of the reader's per-column kind (`_missing_kind`) and of the K2 row rule
    (`engine.field_lane`: under a non-object common row dtype `C`, every missing field is `C.na_value`)."""
    from ..runtime import status as _status

    na = getattr(dtype, "na_value", None)
    if type(na).__name__ == "NAType":  # pandas' pd.NA singleton (pandas is not imported here)
        kind = L.AS_PD_NA
    elif type(na) is float and na != na:
        kind = L.AS_NAN_FLOAT
    else:
        kind = L.AS_NONE
    if _status._fault() == "missing_kind_swapped" and kind in (L.AS_PD_NA, L.AS_NAN_FLOAT):
        return L.AS_NAN_FLOAT if kind == L.AS_PD_NA else L.AS_PD_NA  # mutant: the other missing kind
    return kind


def _missing_kind(k: str, s: Any, entry: str) -> int:
    if k in ("np-int", "np-float", "np-bool"):
        return L.NONE_POSSIBLE
    if k in ("str-python", "str-pyarrow"):
        return missing_kind_of(s.dtype)  # `str` / pyarrow_numpy: nan; `string`: pd.NA
    if k == "boolean":
        return L.AS_PD_NA
    if k in ("masked-int", "masked-float"):
        return L.AS_NAN_FLOAT if entry == A.SERIES_MAP else L.AS_PD_NA
    if k in ("category", "datetime"):
        return L.AS_NAN_FLOAT if k == "category" else L.AS_NONE
    return L.AS_NONE


@contextmanager
def _boundary(column: Any, parameter: str | None) -> Iterator[None]:
    """THE one place a read-time condition becomes a named refusal (fable review SF2). Every branch of
    `read_column` (numpy, masked, python `str`, pyarrow `str` through the C Data consumer, `object`,
    `category`, datetime) and `read_capsule` runs inside it, so no branch can let a raw layout
    exception escape without the column name. A plain `LayoutError` (a producer violating the C Data
    Interface) is not a refusal and propagates as is."""
    try:
        yield
    except _cdata.Unsupported as e:
        raise A.refuse(f"Arrow type {e.format} is not admitted", reason="dtype-not-admitted",
                       column=column, parameter=parameter) from None
    except InvalidUtf8 as e:
        raise A.refuse(f"{e}", reason="invalid-utf8", column=column, parameter=parameter, row=e.row) from None
    except LayoutTooLarge as e:
        raise A.refuse(f"{e}", reason="string-data-too-large", column=column,
                       parameter=parameter) from None
    except DictIndexOutOfRange as e:
        raise A.refuse(str(e), reason="dict-index-out-of-range", column=column, parameter=parameter) from None


def arrow_source(s: Any) -> Any:
    """THE Arrow C stream producer of a pyarrow-backed pandas Series (the `str-pyarrow` class: `string[pyarrow]`,
    pandas 2.2's `string[pyarrow_numpy]`, pandas 3's `str`). pandas >= 3.0 exports the Series itself
    (`Series.__arrow_c_stream__` = `pa.array(series)`, i.e. the array's `__arrow_array__()` ChunkedArray, re-exported);
    pandas 2.2 defines no Series capsule, so the producer is that same ChunkedArray, taken from the array's own
    `__arrow_array__()` (pandas' pyarrow conversion protocol: the stored chunks, unchanged), whose
    `__arrow_c_stream__` the C Data reader consumes. Chosen by FEATURE, never by version string; pyarrow is not
    imported here (a pyarrow-backed column implies it)."""
    from ..runtime import status as _status

    if hasattr(s, "__arrow_c_stream__") or _status._fault() == "arrow_source_series_only":  # (mutant: the Series only)
        return s
    return s.array.__arrow_array__()


def read_column(s: Any, column: Any, *, entry: str, parameter: str | None = None, reads: bool = True) -> NormalizedColumn:
    """Admit (R-A2-3 + R-A2-3a) and read one pandas Series into wire form."""
    k = A.admit_series(s, column, entry=entry, parameter=parameter, reads=reads)
    with _boundary(column, parameter):
        return _read_admitted(s, column, k, entry, parameter)


def read_frame(df: Any, projected: list) -> tuple[Any, list[NormalizedColumn]]:
    """K2 (`DataFrame.apply(axis=1)`): N-4 + D-1 (`admission.admit_frame`), then each PROJECTED column
    admitted, scanned and read exactly once. An unread column never crosses and is never refused."""
    C = A.admit_frame(df, projected)
    return C, [read_column(df[k], k, entry=A.FRAME_APPLY) for k in projected]


def _read_admitted(s: Any, column: Any, k: str, entry: str, parameter: str | None) -> NormalizedColumn:
    mk = _missing_kind(k.split(":")[0], s, entry)
    n = len(s)
    dt = str(s.dtype)
    if k in ("np-int", "np-float"):
        return NormalizedColumn(column, _NP_TAG[dt], mk, n, 0, _buffer(s.to_numpy(), column), source_dtype=dt)
    if k == "np-bool":
        import numpy as np

        return NormalizedColumn(column, L.BOOL, mk, n, 0, np.packbits(s.to_numpy(), bitorder="little").tobytes(),
                                source_dtype=dt)
    if k in ("masked-int", "masked-float", "boolean"):
        import numpy as np

        miss = s.isna().to_numpy()
        validity = mask_to_validity(miss)
        nc = int(miss.sum())
        if k == "boolean":
            vals = s.to_numpy(dtype=bool, na_value=False)
            return NormalizedColumn(column, L.BOOL, mk, n, nc, np.packbits(vals, bitorder="little").tobytes(),
                                    validity, source_dtype=dt)
        if k == "masked-int" and entry == A.SERIES_MAP and nc:
            # R-A2-5: Int* under Series.map with a missing value -> EVERY row is observed as float
            # (numpy.astype(float64) rounding); a missing row is the canonical quiet NaN slot.
            vals = s.to_numpy(dtype="float64", na_value=np.nan)
            return NormalizedColumn(column, L.FLOAT64, mk, n, nc, _buffer(vals, column), validity, source_dtype=dt,
                                    extra={"int_as_float": True})
        npdt = _MASKED_NP[dt]
        vals = s.to_numpy(dtype=npdt, na_value=np.nan if npdt.startswith("float") else 0)
        return NormalizedColumn(column, _NP_TAG[npdt], mk, n, nc, _buffer(vals, column), validity, source_dtype=dt)
    if k == "str-python" or k.startswith("object:str"):
        objs = s.to_numpy(dtype=object).tolist()
        miss = s.isna().to_numpy().tolist()
        offsets, data = encode_str_objects(objs, [not m for m in miss])  # InvalidUtf8 -> `_boundary`
        if k.startswith("object:str"):
            mk = L.AS_NAN_FLOAT if k.endswith(":nan") else L.AS_NONE
        return NormalizedColumn(column, L.UTF8, mk, n, sum(miss), data, mask_to_validity(miss), offsets, source_dtype=dt)
    if k == "str-pyarrow":
        chunks = _cdata.read_arrow(arrow_source(s), column, _cdata.materialize, missing_kind=mk)
        return concat(chunks, column)
    if k.startswith("object:"):
        return _read_object(s, column, k.split(":")[1], dt)
    if k == "category":
        import numpy as np

        codes = s.cat.codes.to_numpy().astype(np.int32)
        miss = codes < 0
        ci = s.cat.categories
        # The categories' OWN dtype is kept: `Index.to_series` re-infers an object Index (pandas 3
        # turns object strings into `str`, and with pyarrow a lone surrogate there is a raw
        # UnicodeEncodeError), so the admitted class and the read class could disagree.
        cats = type(s)(ci.array, dtype=ci.dtype, index=range(len(ci)))
        dk = A.dtype_class(cats)  # the categories were admitted (and scanned ONCE) with the column
        if dk == "object":
            values = _read_object(cats, column, A._ELEM_OF[A._infer(cats)][5:-1], str(cats.dtype))
        else:
            values = _read_admitted(cats, column, dk, A.FRAME_APPLY, parameter)
        codes = np.where(miss, 0, codes).astype(np.int32)
        return NormalizedColumn(column, L.DICT, mk, n, int(miss.sum()), _buffer(codes, column), mask_to_validity(miss),
                                None, values, source_dtype=dt)
    if k == "datetime":
        import numpy as np

        unit = s.dtype.unit
        tz = getattr(s.dtype, "tz", None)
        naive = s.dt.tz_convert("UTC").dt.tz_localize(None) if tz is not None else s
        vals = naive.to_numpy(dtype=f"datetime64[{unit}]").view("int64")
        miss = s.isna().to_numpy()
        aux = {"s": 0, "ms": 1, "us": 2, "ns": 3}[unit] | (0x100 if tz is not None else 0)
        col = NormalizedColumn(column, L.TIMESTAMP, mk, n, int(miss.sum()), _buffer(vals, column), mask_to_validity(miss),
                               aux=aux, source_dtype=dt)
        col.extra["tz"] = str(tz) if tz is not None else None
        return col
    raise AssertionError(f"unhandled dtype class {k}")  # pragma: no cover


def _read_object(s: Any, column: Any, elem: str, dt: str) -> NormalizedColumn:
    import numpy as np

    vals = s.to_numpy(dtype=object).tolist()
    miss = s.isna().to_numpy().tolist()
    n = len(vals)
    if elem.startswith("str"):
        offsets, data = encode_str_objects(vals, [not m for m in miss])
        mk = L.AS_NAN_FLOAT if elem.endswith(":nan") else L.AS_NONE
        return NormalizedColumn(column, L.UTF8, mk, n, sum(miss), data, mask_to_validity(miss), offsets, source_dtype=dt)
    if elem == "float":
        # a float nan in a float object column is a VALUE (D-8; r2 SF5): only `None` is missing
        none = [v is None for v in vals]
        arr = np.array([math.nan if v is None else v for v in vals], dtype="float64")
        return NormalizedColumn(column, L.FLOAT64, L.AS_NONE, n, sum(none), _buffer(arr, column), mask_to_validity(none),
                                source_dtype=dt)
    if elem == "int":
        arr = np.array([0 if m else v for v, m in zip(vals, miss)], dtype="int64")
        return NormalizedColumn(column, L.INT64, L.AS_NONE, n, sum(miss), _buffer(arr, column), mask_to_validity(miss),
                                source_dtype=dt)
    arr = np.array([False if m else v for v, m in zip(vals, miss)], dtype=bool)
    return NormalizedColumn(column, L.BOOL, L.AS_NONE, n, sum(miss), np.packbits(arr, bitorder="little").tobytes(),
                            mask_to_validity(miss), source_dtype=dt)


# --------------------------------------------------------------------------------- PyCapsule sources
_POLARS_OK = {L.BOOL, L.INT8, L.INT16, L.INT32, L.INT64, L.UINT8, L.UINT16, L.UINT32, L.UINT64, L.FLOAT32,
              L.FLOAT64, L.UTF8, L.DICT}


def read_capsule(obj: Any, column: Any, *, parameter: str | None = None, missing_kind: int = L.AS_NONE,
                 reads: bool = True) -> NormalizedColumn:
    """Any PyCapsule producer (polars `pl.Series`, a pyarrow array, ...). Types outside R-A2-3 are
    refused naming the column; polars nulls follow D-9 (the caller's `skip_nulls` decides what the
    kernel sees, the wire carries the validity). `reads` is `read_column`'s leg of the same name:
    a timestamp (polars `Datetime`) crosses the wire, and a kernel READING it is refused
    `timestamp-read` (D-5) -- the same reason the pandas path gives (fable review SF3)."""
    with _boundary(column, parameter):
        chunks = _cdata.read_arrow(obj, column, _cdata.materialize, missing_kind=missing_kind)
        col = concat(chunks, column)
    if col.type_tag == L.TIMESTAMP:
        if reads:
            raise A.refuse(f"Arrow type {col.source_dtype}: reading a timestamp in a kernel is refused "
                           f"(timestamps are not supported in a kernel yet)", reason="timestamp-read", column=column, parameter=parameter)
        return col
    if col.type_tag not in _POLARS_OK:
        raise A.refuse(f"Arrow type {col.source_dtype} is not admitted", reason="dtype-not-admitted",
                       column=column, parameter=parameter)
    return col


class UnrepresentableName(Exception):
    """A name polars' Arrow export would write that the Arrow C data interface cannot carry (`_dtype_tree`):
    `where` says which (the Series name, or the path of a nested field), `name` is the name itself."""

    def __init__(self, where: str, name: Any):
        super().__init__(f"{where} {name!r}")
        self.where, self.name = where, name


class UnvalidatedExport(Exception):
    """A part of a polars dtype tree whose Arrow export `_dtype_tree` cannot validate (a dtype parameter of a type
    it does not know): `where` names the node, `why` the parameter. Nothing of such a Series is exported."""

    def __init__(self, where: str, why: str):
        super().__init__(f"{where}: {why}")
        self.where, self.why = where, why


class UnconvertibleChild(Exception):
    """A child of a polars row the row entry does not compile beside (`polars_row_plan`: its dtype routes) or the
    PLAIN call cannot hand the UDF as a Python value (`polars_row_values`): `where` names it (the path of the
    field), `why` says which; `routed` is True for the dtype-level answer (no value was looked at)."""

    def __init__(self, where: str, why: str, routed: bool = False):
        super().__init__(f"{where}: {why}")
        self.where, self.why, self.routed = where, why, routed


# How the row entry decides a top-level field, by its dtype tree (`_dtype_tree`).
_PRIMITIVE, _UTF8, _CONVERT, _ROUTE = "primitive", "utf8", "convert", "route"
ROW_CONVERT_FIELDS = 4  # at most this many `_CONVERT` fields are converted (one pass); a wider struct routes
_CONVERT_SLICE = 512  # the rows of one conversion slice (the Python objects of one slice are alive at once)


class DtypeTree:
    """The ONE answer about a polars dtype tree (`_dtype_tree`), from one visit of every node:

    * `bad_name`: None, or (where, name) of the first name (in schema order: a field, then the names under it, then
      the next field) the Arrow C data interface cannot carry;
    * `unvalidated`: None, or (where, why) of the first node with a parameter the traversal cannot classify;
    * `kind`: the admission kind of the whole tree, and `fields`: for a `Struct` root, [(name, dtype, kind)] of its
      top-level fields (schema order), each kind computed from the same visit of that field's subtree;
    * `strings`: where every `String` leaf is (the value check's whole instruction).

    The export of the Series is validated exactly when `bad_name` and `unvalidated` are both None."""

    __slots__ = ("bad_name", "unvalidated", "kind", "fields", "why", "strings")

    def __init__(self) -> None:
        self.bad_name: tuple | None = None
        self.unvalidated: tuple | None = None
        self.kind = _PRIMITIVE
        self.fields: list = []
        self.why: dict = {}  # path -> why that node routes (the first reason per top-level field is reported)
        # every `String` leaf of the tree, as the steps from the root to it (("field", name) / ("list",) /
        # ("array",)) and its path: the value check follows these, it walks no dtype of its own
        self.strings: list = []


def _c_string(v: Any) -> bool:
    """Can `v` be written as a NUL-terminated UTF-8 C string (an Arrow schema name / format part)?"""
    if type(v) is not str or "\0" in v:
        return False
    try:
        v.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _where(path: tuple) -> str:
    return "the field " + " -> ".join(repr(p) for p in path) if path else "the struct"


def _leaf_kind(pl: Any, dt: Any, depth: int) -> tuple[str, str]:
    """(kind, why) of a dtype node WITHOUT child dtypes, by polars' own classification of it (`depth` 1 is a
    top-level field of the row):

    * `_PRIMITIVE`: an integer, a float, `Boolean`, `Null`, `Binary`: `any_value_into_py_object` builds the value
      with a primitive constructor (an int, a float, `None`, a bool, `bytes`), which depends on nothing outside the
      value and cannot fail;
    * `_UTF8`: `String` (CPython's strict UTF-8 decoder: polars' own strict validation decides it);
    * `_CONVERT`: a temporal or decimal dtype that is itself a top-level field: one fixed-size Python object per
      row, built by a conversion that can fail and can depend on the interpreter (decided by RUNNING it);
    * `_ROUTE`: everything else. A temporal / decimal leaf inside a container (a row holds any number of them),
      `Categorical` / `Enum` (a `str` of any size per row), `Object` / an extension type / `Unknown` (the plain
      call's own path differs: `map_elements` calls `to_storage()` first; an object is the stored object), and a
      class no arm above names (a later polars')."""
    if dt.is_integer() or dt.is_float() or dt in (pl.Boolean, pl.Null, pl.Binary):
        return _PRIMITIVE, ""
    if dt == pl.String:
        return _UTF8, ""
    if dt.is_temporal() or dt == pl.Decimal:
        if depth == 1:
            return _CONVERT, ""
        return _ROUTE, f"a {dt} value inside a container is converted per element (a row holds any number of them)"
    return _ROUTE, f"its dtype {dt} is not one the row entry compiles beside"


def _dtype_tree(pl: Any, top_name: Any, root: Any, fault: str | None = None) -> DtypeTree:
    """THE traversal of a polars dtype tree: ONE visit of every node decides BOTH whether polars' Arrow export of a
    Series of this dtype can be validated and how the row entry admits each field. Every reader calls it before
    anything is exported (`polars_export_names`, `polars_row_plan` are views of its result).

    A node's children are DERIVED, not listed per class: every parameter of the dtype INSTANCE (`vars(dtype)`:
    `List.inner`, `Array.inner`, `Struct.fields`, `Map.key` / `Map.value`, `Datetime.time_zone`, an extension's
    storage, a parameter a later polars adds) is visited by its Python type:

    * a dtype (instance or class) is a child node; a `Field` is a name and a child node; a list / tuple is visited
      element by element;
    * a `str` and a field name must be a NUL-free `str` that encodes as UTF-8: polars-arrow writes the schema's
      names and formats as C strings inside its `extern "C"` `get_schema` callback (`ffi/schema.rs::ArrowSchema::new`,
      `CString::new(..).unwrap()`), where a NUL panics, and the panic cannot unwind out of the callback, so the
      PROCESS aborts (no handler can catch it);
    * `None`, a `bool`, an `int` are inert; the categories of `Categorical` / `Enum` are the column's dictionary
      (data, exported as an array, never as a schema string);
    * anything else is a parameter this traversal cannot validate (`unvalidated`).

    The admission kind of a node comes from the same visit: a node without child dtypes by `_leaf_kind`; `List` /
    `Array` / `Struct` (the containers the value checks descend into) the join of their children's kinds; any other
    node with child dtypes (`Map`, an extension over a storage, a later polars' container) routes."""
    out = DtypeTree()
    if not _c_string(top_name) and fault != "polars_export_names_unchecked":  # (mutant: names exported unchecked)
        out.bad_name = ("the Series name", top_name)

    def is_dt(v: Any) -> bool:
        return isinstance(v, pl.DataType) or (isinstance(v, type) and issubclass(v, pl.DataType))

    data_params = {(c, "categories") for c in (getattr(pl, "Categorical", None), getattr(pl, "Enum", None)) if c}

    def visit(dt: Any, path: tuple, depth: int, steps: tuple) -> str:
        kinds: list = []  # the kinds of the child dtypes, each visited where the schema has it (pre-order)
        try:
            params = {} if isinstance(dt, type) else vars(dt)
        except TypeError:  # (an instance without a `__dict__`: its parameters cannot be read)
            params = {"<parameters>": NotImplemented}
        if fault == "polars_tree_listed_containers":  # mutant: only the children of three named classes
            params = {k: v for k, v in params.items() if isinstance(dt, (pl.Struct, pl.List, pl.Array))
                      and k in ("fields", "inner")}
        todo = [(k, v) for k, v in params.items()]
        while todo:
            key, v = todo.pop(0)
            if is_dt(v):
                step = "list" if isinstance(dt, pl.List) else "array" if isinstance(dt, pl.Array) else "opaque"
                kinds.append(visit(v, path, depth + 1, steps + ((step,),)))
            elif isinstance(v, pl.Field):
                here = path + (v.name,)
                if (not _c_string(v.name) and out.bad_name is None
                        and fault != "polars_export_names_unchecked"):
                    out.bad_name = ("the field " + " -> ".join(repr(p) for p in here), v.name)
                kinds.append(visit(v.dtype, here, depth + 1, steps + (("field", v.name),)))
            elif isinstance(v, (list, tuple)):
                todo[0:0] = [(key, e) for e in v]
            elif type(v) is str:
                if not _c_string(v) and out.bad_name is None and fault != "polars_export_names_unchecked":
                    out.bad_name = (f"the {key} of {_where(path)}", v)
            elif v is None or type(v) in (bool, int):
                pass
            elif (type(dt), key) in data_params:
                pass
            elif out.unvalidated is None and fault != "polars_tree_unknown_parameter_exported":  # (mutant)
                out.unvalidated = (_where(path), f"the dtype {type(dt).__name__} has a parameter {key!r} of type "
                                   f"{type(v).__name__}, which this reader cannot validate for the Arrow export")
        if isinstance(dt, (pl.List, pl.Array, pl.Struct)) and not isinstance(dt, getattr(pl, "BaseExtension", ())):
            kind, why = _join(*kinds), ""  # (a `Struct` without fields: nothing to convert)
        elif not kinds:
            kind, why = _leaf_kind(pl, dt, depth)
            if kind == _UTF8:
                out.strings.append((steps, path))
        else:
            kind, why = _ROUTE, f"its dtype {dt} is not one the row entry compiles beside"
        if kind == _ROUTE and why:
            out.why.setdefault(path[:1], why)
        if depth == 1 and isinstance(root, pl.Struct):
            out.fields.append((path[-1] if path else None, dt, kind))
        return kind

    out.kind = visit(root, (), 0, ())
    return out


def _join(*kinds: str) -> str:
    """The kind of a container from its children's: route over convert over utf8 over primitive."""
    for k in (_ROUTE, _CONVERT, _UTF8):
        if k in kinds:
            return k
    return _PRIMITIVE


def _tree_of(s: Any) -> DtypeTree | None:
    """`_dtype_tree` of the polars Series `s` (read with polars' own `Series.name` / `Series.dtype`, never a subclass
    override), or None when `s` is not a polars Series (a generic producer's own export, read as any producer; the
    engine routes no such object)."""
    import polars as pl

    from ..runtime import status as _status

    if not isinstance(s, pl.Series):
        return None
    return _dtype_tree(pl, pl.Series.name.fget(s), pl.Series.dtype.fget(s), _status._fault())


def _export_validated(tree: DtypeTree) -> None:
    """Raise the traversal's export answer: `UnrepresentableName` (the first offender in schema order), else
    `UnvalidatedExport`."""
    if tree.bad_name is not None:
        raise UnrepresentableName(*tree.bad_name)
    if tree.unvalidated is not None:
        raise UnvalidatedExport(*tree.unvalidated)


def polars_export_names(s: Any) -> None:
    """THE check every polars reader makes before it exports `s` through the Arrow C data interface: the export
    half of `_dtype_tree` (every name and string of the whole dtype tree, through every container, read or not).
    Raises `UnrepresentableName` / `UnvalidatedExport`; the entry turns it into its refusal (by default the exact
    fallback)."""
    tree = _tree_of(s)
    if tree is not None:
        _export_validated(tree)


class RowPlan:
    """What `polars_row_plan` decided for one polars struct Series: the Series (polars' own view of it), its
    validated tree, and the top-level fields the value pass must check (`utf8`, `convert`: field names)."""

    __slots__ = ("series", "tree", "utf8", "convert", "checked")

    def __init__(self, series: Any, tree: DtypeTree, utf8: list, convert: list):
        self.series, self.tree, self.utf8, self.convert = series, tree, utf8, convert
        self.checked: set = set()  # the `utf8` fields validated so far (a field the kernel reads: before its read)


def polars_row_plan(s: Any) -> RowPlan:
    """THE dtype-level decision of the polars ROW entry, from the one traversal (`_dtype_tree`), before anything is
    exported, converted or compiled: the export is validated (`UnrepresentableName` / `UnvalidatedExport`), the
    field names are unique, and every top-level field -- read by the kernel or not -- has a kind the entry admits:
    `primitive` (nothing to check), `utf8` and `convert` (checked by `polars_row_values`), never `route`; at most
    `ROW_CONVERT_FIELDS` fields are `convert` (the plain call converts the row once whatever its width; a wider
    conversion pass has nothing to win over it). `UnconvertibleChild(routed=True)` names the first offender in
    schema order. No value is read."""
    import polars as pl

    from ..runtime import status as _status

    fault = _status._fault()
    c = pl.Series("", s)  # polars' own Series over the same data: no subclass method is called on it
    tree = _dtype_tree(pl, pl.Series.name.fget(s), pl.Series.dtype.fget(c), fault)
    _export_validated(tree)
    plan = RowPlan(c, tree, [], [])
    if not isinstance(pl.Series.dtype.fget(c), pl.Struct):
        return plan  # (not a struct: the reader's shape answer refuses it)
    names = [n for n, _dt, _k in tree.fields]
    if len(set(names)) != len(names):
        raise UnconvertibleChild("the struct", "its field names are not unique", routed=True)
    for name, dt, kind in tree.fields:
        if kind == _ROUTE and fault != "polars_row_values_route_admitted":  # (mutant: a routed child admitted)
            raise UnconvertibleChild(_where((name,)), tree.why.get((name,)) or
                                     f"its dtype {dt} is not one the row entry compiles beside", routed=True)
        if kind == _UTF8:
            plan.utf8.append(name)
        elif kind == _CONVERT:
            plan.convert.append(name)
    if len(plan.convert) > ROW_CONVERT_FIELDS and fault not in ("polars_row_convert_unbounded",
                                                                "polars_row_values_per_field"):  # (mutants)
        raise UnconvertibleChild("the struct", f"{len(plan.convert)} of its fields ({', '.join(map(repr, plan.convert[:3]))}"
                                 f", ...) are dates, times or decimals, which polars converts to Python objects for "
                                 f"every row; the row entry converts at most {ROW_CONVERT_FIELDS} such fields",
                                 routed=True)
    return plan


def _struct_child(c: Any, name: str) -> Any:
    """The field `name` of the polars struct Series `c`, by its EXACT name (`Series.struct.field(name)` goes through
    polars' expression expansion, which reads a name such as `*` or `^a+$` as a pattern), under the empty name: a
    Series-namespace method (`.list.explode()`) selects its own Series by name through the same expansion."""
    return c.struct.unnest().get_column(name).alias("")


def _check_utf8(pl: Any, c: Any, steps: tuple, path: tuple, fault: str | None) -> None:
    """The `String` leaf of the polars struct Series `c` at `steps` (the traversal's: a struct field, the values of
    a `List` / an `Array`) is valid UTF-8, by polars' own strict validation (`Binary` -> `String`), else
    `UnconvertibleChild`."""
    for step in steps:
        if step[0] == "field":
            c = _struct_child(c, step[1])
        elif step[0] == "list":
            c = c.list.explode()
        elif step[0] == "array":
            c = c.arr.explode()
        else:  # pragma: no cover - a `String` under any other container is routed by the plan
            raise UnconvertibleChild(_where(path), "a String inside a container the row entry does not read")
    if fault == "polars_row_values_utf8_unchecked":
        return  # mutant: the UTF-8 arm skipped
    try:
        c.cast(pl.Binary).cast(pl.String)
    except BaseException as e:  # noqa: BLE001 -- polars refused the bytes (ComputeError, or a panic)
        if not isinstance(e, Exception) and type(e).__name__ != "PanicException":
            raise
        raise UnconvertibleChild(_where(path), "a value is not UTF-8 (CPython's str cannot hold it)") from None


def _convert_as_the_plain_call(pl: Any, c: Any, names: list, fault: str | None) -> None:
    """Run polars' OWN conversion of the fields `names` of the struct Series `c` to Python objects -- the conversion
    the plain call runs on every row -- and raise `UnconvertibleChild` where it fails. `pl.Series.to_list` of a
    struct builds each row with `conversion/mod.rs::struct_dict` -> `any_value_into_py_object`, as `map_elements`
    does for a struct row, each field independently of the others; so ONE pass over the struct of these fields
    alone converts exactly their values, row by row as the plain call does, in slices of `_CONVERT_SLICE` rows (the
    objects of a slice are dropped before the next). The conversion depends on the value, its dtype and this
    interpreter (its zone database, `tzdata`, decimal context)."""
    if fault == "polars_row_values_convert_skipped":
        return  # mutant: admitted on the dtype alone (round 3's model without its ranges)
    try:
        if fault == "polars_row_values_per_field":  # mutant: a hash pass and a struct per FIELD
            for nm in names:
                f = _struct_child(c, nm)
                try:
                    f = f.unique(maintain_order=True)
                except Exception:  # noqa: BLE001
                    pass
                one = pl.Series.to_frame(f, "v").to_struct("")
                for a in range(0, len(one), 1 << 16):
                    pl.Series.to_list(one.slice(a, 1 << 16))
            return
        frame = c.struct.unnest()  # (the fields by their exact names)
        sub = pl.DataFrame([frame.get_column(nm).alias(str(i)) for i, nm in enumerate(names)]).to_struct("")
        if fault == "polars_row_values_first_value_only":
            sub = sub.head(1)  # mutant: the first row only (a sample)
        for a in range(0, len(sub), _CONVERT_SLICE):
            pl.Series.to_list(sub.slice(a, _CONVERT_SLICE))
    except BaseException as e:  # noqa: BLE001 -- the conversion raised (a Python exception, or polars' panic)
        if not isinstance(e, Exception) and type(e).__name__ != "PanicException":
            raise
        raise UnconvertibleChild(_where(tuple(names[:1])) if len(names) == 1 else "the struct",
                                 f"polars cannot hand a value to Python in this interpreter "
                                 f"({type(e).__name__}: {_exc_str(e)})") from None


def polars_row_values(plan: RowPlan, only: list | None = None) -> None:
    """THE value-level check of the polars ROW entry: every value the PLAIN call converts is one it CAN convert, in
    this interpreter. polars hands the UDF a dict per row built by `polars-python` `conversion/mod.rs::struct_dict`,
    which converts EVERY field -- read by the kernel or not -- with `conversion/any_value.rs::
    any_value_into_py_object`. `polars_row_plan` has decided each field's kind from its dtype: a primitive field
    needs nothing; a `String` (also inside `List` / `Array` / `Struct`) is checked by polars' strict UTF-8
    validation; the `convert` fields are CONVERTED together by polars' own conversion, once
    (`_convert_as_the_plain_call`). `UnconvertibleChild` names the offender (the entry's refusal, by default the
    exact fallback, where polars raises its own exception).

    The entry calls it LAST, after every other refusal has been decided (the lanes, the K2 compile) and only for a
    struct without outer nulls (a row `skip_nulls` skips is a refusal of its own): the pass is work the plain call
    does not do twice. `only` (the fields the kernel reads) restricts the call to the UTF-8 validation of those
    fields: the reader runs it before it reads them, so that a `String` field the plain call cannot decode is this
    refusal (the plain call's own exception) and never the wire reader's."""
    import polars as pl

    from ..runtime import status as _status

    fault = _status._fault()
    if fault == "polars_row_values_unchecked" and only is None:
        return  # mutant: only the read children are checked (round 2's reader)
    c = plan.series
    for nm in plan.utf8:
        if nm not in plan.checked and (only is None or nm in only):
            for steps, path in plan.tree.strings:
                if steps[0] == ("field", nm):
                    _check_utf8(pl, c, steps, path, fault)
            plan.checked.add(nm)
    if plan.convert and only is None:
        _convert_as_the_plain_call(pl, c, plan.convert, fault)


def read_polars(s: Any, column: Any, *, parameter: str | None = None, missing_kind: int = L.AS_NONE) -> NormalizedColumn:
    """A polars Series (the polars entry's one reader). `read_capsule` decides every column and every refusal; an
    exact `pl.Series` of dtype `String` may instead be read in polars' own contiguous layout (`_polars_utf8`), which
    yields `read_capsule`'s column or declines. polars exports `String` only as `utf8_view`, whose conversion to
    offsets + data is a loop over the rows here, while polars builds the same offsets and data natively. A polars
    Series is exported by polars' OWN `__arrow_c_stream__` after `polars_export_names` (a subclass's override is user
    code: the oracle, `map_elements`, reads polars' data)."""
    import polars as pl

    from ..runtime import status as _status

    # exactly polars' own type: the native layout calls the receiver's methods, which a subclass may override,
    # while the generic read uses the producer's export (checked before any attribute of `s` is read)
    if type(s) is pl.Series and s.dtype == pl.String and _status._fault() != "polars_utf8_generic":
        # (under the empty name: polars' Series-namespace methods select their Series by its name through the
        # expression expansion, which reads a user's name such as `^a+$` as a pattern; the mutant keeps the name)
        named = _status._fault() == "polars_internal_export_named"
        col = _polars_utf8(s if named else s.alias(""), column, missing_kind)  # (fault: the per-row view conversion)
        if col is not None:
            return col
    polars_export_names(s)  # (before polars' export: an unrepresentable name aborts the process there)
    # a polars Series is exported by polars' OWN export (a subclass may override it; the oracle reads polars' data)
    src = _PolarsOwnExport(s) if isinstance(s, pl.Series) else s
    return read_capsule(src, column, parameter=parameter, missing_kind=missing_kind)


class _PolarsOwnExport:
    """`s` exported by polars' OWN `Series.__arrow_c_stream__` (B1: a subclass may override the export; the row
    entry's oracle, `pl.Series.map_elements`, reads the data through polars' own code, and `polars_export_names`
    checks polars' own schema of `s`)."""

    __slots__ = ("s",)

    def __init__(self, s: Any):
        self.s = s

    def __arrow_c_stream__(self, requested_schema: Any = None) -> Any:
        import polars as pl

        from ..runtime import status as _status

        if _status._fault() == "polars_rows_subclass_export":
            return self.s.__arrow_c_stream__(requested_schema)  # mutant: the receiver's own (overridable) export
        return pl.Series.__arrow_c_stream__(self.s, requested_schema)


def read_polars_struct(s: Any, keys: list, *, parameter: str | None = None,
                       plan: RowPlan | None = None) -> tuple[list[NormalizedColumn], int]:
    """The polars ROW entry's reader: the children `keys` of a polars `Struct` Series as wire columns (one per key, in
    key order, every one of the struct's length), and the struct's OUTER null count. Each child is read through the
    Arrow C data interface (`_cdata.read_struct`: the parent offset applied, chunks concatenated), inside the reader's
    `_boundary` naming the FIELD; a child null keeps missing kind `AS_NONE` (polars hands the UDF `None`). A schema
    answer (`_cdata.StructShape`: not a struct, an absent / duplicate / unread-type field) propagates for the entry
    to refuse; nothing here decides admission. `s` is a polars Series, exported through polars' OWN export, and only
    under a `RowPlan` (`polars_row_plan`: the one traversal validated the export and admitted every child's dtype;
    `UnrepresentableName` / `UnvalidatedExport` / `UnconvertibleChild` propagate for the entry to refuse).

    With `plan=None` the call is complete on its own: it makes the plan, reads, and runs the value pass
    (`polars_row_values`) before it returns columns of a struct without outer nulls. The entry passes its own plan
    and runs the value pass itself, as its last step before the kernel."""
    own = plan is None
    if own:
        plan = polars_row_plan(s)  # (before polars' export: an unrepresentable name aborts the process there)
    polars_row_values(plan, only=list(keys))  # (a read `String` field: decided as the plain call decodes it)
    src = _PolarsOwnExport(s)
    cols: list[NormalizedColumn] = []
    outer = 0
    for k in keys:
        with _boundary(k, parameter):
            chunks, nulls = _cdata.read_struct(src, [k], missing_kind=L.AS_NONE)
            parts = [c[0] for c in chunks]
            if not parts:
                raise LayoutError(f"field {k!r}: the producer exported no array")
            cols.append(concat(parts, k))
        outer = sum(nulls)
    if own and not outer:
        polars_row_values(plan)  # (the plain call converts every child, read or not)
    return cols, outer


POLARS_JOIN_BYTES = 1 << 22  # the data of one polars `str.join`: polars' builder holds about 6x it
POLARS_ROW_BYTES = POLARS_JOIN_BYTES  # a longer row is read by `read_capsule` (from the producer's own buffer)
POLARS_SLICE_ROWS = 1 << 18  # the rows of one slice (summed lengths, or one join)


def _polars_utf8(s: Any, column: Any, missing_kind: int) -> NormalizedColumn | None:
    """`read_capsule`'s wire column of an exact polars `String` Series, built from polars' own byte-level
    operations, or None. It decides no refusal: None hands the column to `read_capsule`, which decides it (and names
    the bad row, in its own order) exactly as for any other producer.

    It reads the column's chunks (one per Arrow stream chunk, in stream order) in `read_capsule`'s own stages, so it
    stops at most one unit past every point where `read_capsule` would stop, and holds no more than `read_capsule`
    holds there plus one unit's and one slice's temporaries; it never reads past a chunk `read_capsule` would refuse.
    A unit is one chunk, or a run of whole small chunks of at most `POLARS_SLICE_ROWS` rows and `POLARS_JOIN_BYTES`
    of data together (so a column of many small chunks costs a few polars calls per unit, not per chunk). Per unit:
    the byte lengths are summed a slice at a time (no buffer of the unit's size: `read_capsule` sizes a chunk before
    allocating it), and the unit is declined when the column's running total passes the i32 cap, or a row is longer
    than `POLARS_ROW_BYTES` (its join would hold several times the row); then the unit's offsets (the running sums,
    narrowed to i32 by polars a slice at a time) and its data (slices of at most `POLARS_SLICE_ROWS` rows and
    `POLARS_JOIN_BYTES` of data, joined by polars: `str.join("")` skips nulls) are built, and `check_utf8` runs on
    the unit (an invalid row declines: polars does not validate a PyCapsule import). A column of several units is
    then assembled into one buffer, each unit released as it is copied.

    Also None when the lengths or a joined slice disagree with the column, or polars raises (`PolarsError`)."""
    import polars as pl

    if len(s) < 2:  # polars computes on a ONE-row Series by copying its row several times over; nothing to gain here
        return None
    try:
        return _polars_utf8_chunks(s, column, missing_kind)
    except pl.exceptions.PolarsError:  # polars declined one of its own computations: the generic read decides
        return None


def _polars_utf8_chunks(s: Any, column: Any, missing_kind: int) -> NormalizedColumn | None:
    import polars as pl

    from ._normalize import I32_MAX

    n = len(s)
    sizes = s.chunk_lengths()  # the stream's chunks, in stream order
    if sum(sizes) != n:
        return None
    parts = []  # per unit: (its data, its offsets when it is the whole column, its validity or None, its null count)
    total = 0
    a = 0
    i = 0
    while a < n:
        nk, i = _polars_unit(s, sizes, i, a)
        if nk is None:
            return None
        tk = _polars_chunk_size(s, a, nk)  # the sizing pass: nothing of the unit's size is held
        if tk is None or total + tk > I32_MAX:  # the generic read refuses it, in its own order (the chunk's cap, or
            return None  # the column's after every chunk is read and checked): nothing past it is read here
        part = _polars_chunk(s, column, a, nk, tk, keep_offsets=nk == n)
        if part is None:  # an unconfirmed layout or an invalid row: the generic read decides the column
            return None
        parts.append(part)
        total += tk
        a += nk
    if len(parts) == 1:
        data, offs, validity, nc = parts.pop()
    else:
        nc = sum(p[3] for p in parts)
        offs = _polars_offsets(s, column, 0, n)  # the column's offsets (each chunk's were chunk-relative)
        data = _utf8_buffer(total)
        p = 0
        while parts:  # each chunk released as it is copied: the column is held at most once besides the chunks left
            d = parts.pop(0)[0]
            data[p:p + len(d)] = d
            p += len(d)
            d = None
        validity = bytes(_polars_fixed(s.is_not_null(), column).data) if nc else None
    if offs is None or offs.cast("i")[n] != total:
        return None
    return NormalizedColumn(column, L.UTF8, missing_kind, n, nc, memoryview(data).toreadonly(), validity, offs,
                            source_dtype="utf8_view")


def _polars_unit(s: Any, sizes: list, i: int, a: int) -> tuple:
    """(the rows of the unit starting at chunk `i`, row `a`; the next unit's first chunk), or (None, i) on an
    unconfirmed length. A unit is chunk `i` alone, or with the whole chunks after it while the run holds at most
    `POLARS_SLICE_ROWS` rows and `POLARS_JOIN_BYTES` of data (measured in one window of byte lengths)."""
    while not sizes[i]:  # an empty chunk holds nothing to read
        i += 1
    w = min(POLARS_SLICE_ROWS, len(s) - a)
    if sizes[i] >= w:  # the chunk fills a slice of rows on its own
        return sizes[i], i + 1
    lens = _polars_lens(s, a, w)
    if lens is None:
        return None, i
    ends = lens.cum_sum()
    rows, j = sizes[i], i + 1
    while j < len(sizes) and rows + sizes[j] <= w and ends[rows + sizes[j] - 1] <= POLARS_JOIN_BYTES:
        rows += sizes[j]
        j += 1
    return rows, j


def _polars_lens(s: Any, r: int, k: int) -> Any:
    """The byte lengths (Int64; a null row 0) of rows [r, r + k) of `s` (k <= `POLARS_SLICE_ROWS`), or None when polars
    does not report one non-negative length per row. Never computed on a ONE-row slice: a single row is measured in a
    two-row window (`s` has at least two rows) and its own length taken from the window's lengths."""
    import polars as pl

    w0 = r if k > 1 or r + 2 <= len(s) else r - 1
    lens = s.slice(w0, max(k, 2)).str.len_bytes().fill_null(0).cast(pl.Int64)
    if k == 1:
        lens = lens.slice(r - w0, 1)
    if len(lens) != k or lens.min() < 0:
        return None
    return lens


def _polars_chunk_size(s: Any, a: int, nk: int) -> int | None:
    """The data bytes of the chunk [a, a + nk), summed a slice at a time; None on a row longer than
    `POLARS_ROW_BYTES` (the generic read copies it from the producer's buffer) or an unconfirmed length."""
    tk = 0
    for r in range(a, a + nk, POLARS_SLICE_ROWS):
        lens = _polars_lens(s, r, min(POLARS_SLICE_ROWS, a + nk - r))
        if lens is None or lens.max() > POLARS_ROW_BYTES:
            return None
        tk += int(lens.sum())
    return tk


def _polars_offsets(s: Any, column: Any, a: int, nk: int) -> memoryview | None:
    """The i32 offsets of rows [a, a + nk), from 0: the running sums of the byte lengths, a slice at a time, narrowed
    by polars into ONE preallocated buffer (held once, as a read-only view)."""
    import polars as pl

    offsets = bytearray(4 * (nk + 1))
    end = 0
    for r in range(a, a + nk, POLARS_SLICE_ROWS):
        k = min(POLARS_SLICE_ROWS, a + nk - r)
        lens = _polars_lens(s, r, k)
        if lens is None:
            return None
        ends = lens.cum_sum() + end
        end = ends[-1]
        offsets[4 * (r - a + 1):4 * (r - a + k + 1)] = _polars_fixed(ends.cast(pl.Int32), column).data  # polars narrows
    return memoryview(offsets).toreadonly()


def _polars_chunk(s: Any, column: Any, a: int, nk: int, tk: int, *, keep_offsets: bool) -> tuple | None:
    """The chunk [a, a + nk) of `tk` data bytes: (its data, its offsets if `keep_offsets` (else released), its
    validity or None, its null count), checked by `check_utf8` as the generic read checks the chunk; None on an
    invalid row or an unconfirmed layout."""
    import polars as pl
    from bisect import bisect_right

    from ._normalize import check_utf8

    offs = _polars_offsets(s, column, a, nk)
    if offs is None:
        return None
    o = offs.cast("i")
    data = _utf8_buffer(tk)
    r = 0
    while r < nk:
        r2 = min(r + POLARS_SLICE_ROWS, max(r + 1, bisect_right(o, o[r] + POLARS_JOIN_BYTES, r + 1, nk + 1) - 1))
        part = s.slice(a + r, r2 - r).str.join("").cast(pl.Binary)[0]
        if part is None or len(part) != o[r2] - o[r]:
            return None
        data[o[r]:o[r2]] = part
        part = None  # released before the next join and before `check_utf8`
        r = r2
    c = s.slice(a, nk)
    nc = c.null_count()
    validity = bytes(_polars_fixed(c.is_not_null(), column).data) if nc else None
    try:
        check_utf8(data, offs, nk, validity)
    except InvalidUtf8:
        return None
    return data, offs if keep_offsets else None, validity, nc


def _polars_fixed(s: Any, column: Any) -> NormalizedColumn:
    """A fixed-width / bool polars Series as ONE wire chunk (rechunked by polars, read by the C Data consumer).
    These are the reader's own derived Series (a null mask, byte lengths, offsets), which inherit the user's Series
    name: exported under the empty name, so no user name crosses polars' exporter here (`polars_export_names`)."""
    from ..runtime import status as _status

    out = s.rechunk()
    if _status._fault() != "polars_internal_export_named":  # (mutant: the derived Series keep the user's name)
        out = out.alias("")
    return _cdata.read_arrow(out, column, _cdata.materialize)[0]


def concat(chunks: list[NormalizedColumn], column: Any) -> NormalizedColumn:
    """Concatenate the chunks of one column (layout only). Dictionary chunks must share one
    dictionary (byte-equal); otherwise the read is a loud LayoutError, never a silent re-map."""
    if not chunks:
        raise LayoutError(f"column {column!r}: the stream had no chunk")
    if len(chunks) == 1:
        return chunks[0]
    c0 = chunks[0]
    if any(c.type_tag != c0.type_tag or c.aux != c0.aux for c in chunks):
        raise LayoutError(f"column {column!r}: chunks disagree on the type")
    n = sum(c.length for c in chunks)
    flags = []
    for c in chunks:
        flags += [c.validity is None or bool(c.validity[i >> 3] >> (i & 7) & 1) for i in range(c.length)]
    from ._normalize import pack_bits

    nc = n - sum(flags)
    validity = pack_bits(flags) if nc else None
    if c0.type_tag == L.BOOL:
        bits = []
        for c in chunks:
            bits += [bool(c.data[i >> 3] >> (i & 7) & 1) for i in range(c.length)]
        return NormalizedColumn(column, L.BOOL, c0.missing_kind, n, nc, pack_bits(bits), validity, source_dtype=c0.source_dtype)
    if c0.type_tag == L.UTF8:
        from array import array

        offs, base = array("i", [0]), 0
        data = _utf8_buffer(sum(memoryview(c.data).nbytes for c in chunks))
        for c in chunks:
            o = array("i")
            o.frombytes(bytes(c.offsets))
            offs.extend(base + x for x in o[1:])
            m = memoryview(c.data).cast("B")
            data[base:base + m.nbytes] = m
            base += m.nbytes
        return NormalizedColumn(column, L.UTF8, c0.missing_kind, n, nc, memoryview(data).toreadonly(), validity,
                                offs.tobytes(), source_dtype=c0.source_dtype)
    if c0.type_tag == L.DICT:
        d0 = c0.dictionary
        if any((c.dictionary.data, c.dictionary.offsets, c.dictionary.validity) != (d0.data, d0.offsets, d0.validity)
               for c in chunks):
            raise LayoutError(f"column {column!r}: dictionary chunks with different dictionaries")
    return NormalizedColumn(column, c0.type_tag, c0.missing_kind, n, nc, b"".join(bytes(c.data) for c in chunks),
                            validity, None, c0.dictionary, c0.aux, c0.source_dtype)


def null_count(col: NormalizedColumn) -> int:
    return null_count_of(col.validity, col.length, col.null_count)
