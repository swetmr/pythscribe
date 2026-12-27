"""The generated value set of the writer's round-trip test, and an exactness judge independent of the writer.

`generate()` crosses the edge-value catalogue (zeros of both signs, NaN payloads in every float
width incl. signalling, 2**53 +- 1, 2**63 bounds, bigints, lone surrogates, NUL, non-BMP, combining marks, the
missing kinds None / NaN / pd.NA / pd.NaT, polars null) with every value kind the writer whitelists, every
container (empty, one element, nested), every pandas dtype family (numpy, masked, string storages and NA kinds,
categorical with order / unused categories, tz-aware datetime, timedelta), polars dtypes (with parameters) and
frames, plus seeded random bit patterns. `roundtrip(v)` runs `observe -> dump -> json -> rebuild -> observe` and
judges with `exact_same` (bits, type identity, dtype structure), which shares no code with the writer.
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import random
import zoneinfo

import numpy as np
import pandas as pd
import polars as pl

import d1_canon as C
from d1_data import FLOAT_EDGE, INT_EDGE, NAN_PAYLOAD_BITS, STR_EDGE

F32_BITS = [0x7F800001, 0x7FC00001, 0x7FBFFFFF, 0xFFC00000, 0xFF800001, 0x80000000, 0x00000000, 0x00000001,
            0x7F800000, 0xFF800000, 0x3F800000]
F16_BITS = [0x7C01, 0x7E00, 0xFE00, 0x8000, 0x0001, 0x7C00]
STRS = STR_EDGE + ["\ud800", "\udfff", "a\ud800b", '"', "\\", "\\u{41}", "é", "\U0010ffff", "\x7f", "\t\n"]


def _f64(bits):
    return np.array(bits, dtype=np.uint64).view(np.float64)


def _f32(bits):
    return np.array(bits, dtype=np.uint32).view(np.float32)


def scalars(rng: random.Random) -> list:
    out: list = []
    f64 = [float(x) for x in _f64(NAN_PAYLOAD_BITS)] + list(FLOAT_EDGE)
    f64 += [float(x) for x in _f64([rng.getrandbits(64) for _ in range(64)])]
    out += f64
    out += list(_f64(NAN_PAYLOAD_BITS + [0x8000000000000000, rng.getrandbits(64)]))  # np.float64 scalars
    out += list(_f32(F32_BITS + [rng.getrandbits(32) for _ in range(16)]))
    out += list(np.array(F16_BITS, dtype=np.uint16).view(np.float16))
    out += INT_EDGE + [2 ** 53 - 1, 2 ** 64, -(2 ** 64), 2 ** 200 + 1, -(2 ** 1000), 10 ** 400]
    for t in (np.int8, np.int16, np.int32, np.int64, np.uint8, np.uint16, np.uint32, np.uint64):
        info = np.iinfo(t)
        out += [t(info.min), t(info.max), t(0)]
    out += [True, False, np.bool_(True), np.bool_(False)]
    out += STRS + [np.str_("ab"), np.str_("")]
    out += [b"", b"\x00\xff", bytes(rng.getrandbits(8) for _ in range(9)), bytearray(b"\x01"), np.bytes_(b"z")]
    out += [None, pd.NA, pd.NaT]
    out += [complex(-0.0, float(_f64([0x7FF8000000000001])[0])), complex(1.5, -0.0),
            np.complex128(complex(2.0, -3.0)), _f32([0x7F800001, 0x80000000]).view(np.complex64)[0]]
    for unit in ("ns", "us", "ms", "s", "D"):
        out += [np.datetime64(1700000000, unit), np.datetime64("NaT", unit), np.timedelta64(-5, unit),
                np.timedelta64("NaT", unit)]
    out += [np.datetime64(3, "10ms")]
    for unit in ("ns", "us", "ms", "s"):
        base = pd.Timestamp("2024-03-10 01:30:00.123456").as_unit(unit)
        out += [base, base.tz_localize("UTC"), base.tz_localize(zoneinfo.ZoneInfo("Europe/Paris")),
                base.tz_localize(dt.timezone(dt.timedelta(hours=-5, minutes=-30), "X")),
                pd.Timedelta(-7, unit=unit).as_unit(unit)]
    out += [pd.Timestamp(-1, unit="ns"), pd.Timedelta(1, unit="ns")]
    # a naive Timestamp's fold: equal for `==`, and absent from pandas' own pickle
    out += [pd.Timestamp(year=2024, month=11, day=3, hour=1, fold=0), pd.Timestamp(year=2024, month=11, day=3, hour=1, fold=1)]
    out += [dt.datetime(2024, 11, 3, 1, 30, fold=1, tzinfo=zoneinfo.ZoneInfo("America/New_York")),
            dt.datetime(1, 1, 1), dt.datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=dt.timezone.utc),
            dt.date(2000, 2, 29), dt.time(23, 59, 59, 1, fold=1), dt.time(0, 0, tzinfo=dt.timezone.utc),
            dt.timedelta(days=-1, microseconds=1)]
    out += [decimal.Decimal(s) for s in ("0", "-0", "1E+3", "0.000", "NaN123", "-sNaN7", "Infinity", "-1.50")]
    return out


def containers(sc: list) -> list:
    hashable = [x for x in sc if _hashable(x)]
    out = [(), [], {}, set(), frozenset(), (sc[0],), [sc[1]], {"k": sc[2]}, {sc[3]} if _hashable(sc[3]) else {1}]
    out += [tuple(sc[:40]), list(sc[40:90]), {i: v for i, v in enumerate(sc[90:130])},
            {"a": [1, (2.5, {"b": -0.0})], (1, "x"): {"n": None}, -0.0: [pd.NA, pd.NaT]},
            set(hashable[:30]), frozenset(hashable[30:60]), [[[]], [(), {}], [{"x": frozenset({1, 2})}]]]
    return out


def _hashable(x) -> bool:
    try:
        hash(x)
    except TypeError:
        return False
    return x is not pd.NA


def series() -> list:
    nanpay = _f64(NAN_PAYLOAD_BITS + [0x8000000000000000, 0])
    out = [
        pd.Series(nanpay), pd.Series(_f32(F32_BITS)), pd.Series(np.array(F16_BITS, dtype=np.uint16).view(np.float16)),
        pd.Series(FLOAT_EDGE, name="f"), pd.Series(np.array([], dtype=np.float64)),
        pd.Series([True, False]), pd.Series(np.array([1 + 2j, complex(-0.0, 1)])),
        pd.Series([1.0, None, "x", pd.NA, -0.0], dtype=object),
        pd.Series(pd.array([1, None, -(2 ** 63)], dtype="Int64")),
        pd.Series(pd.array([1.0, None, -0.0], dtype="Float64")),
        pd.Series(pd.array(list(_f32(F32_BITS[:4])) + [None], dtype="Float32")),
        pd.Series(pd.array([True, None], dtype="boolean")),
        pd.Series(["a", None, "\ud800"], dtype=pd.StringDtype("python", na_value=np.nan)),
        pd.Series(["a", None, "b"], dtype=pd.StringDtype("python", na_value=pd.NA)),
        pd.Series(pd.Categorical(["a", "b"], categories=["a", "b"])),
        pd.Series(pd.Categorical(["a", "b"], categories=["b", "a", "z"], ordered=True)),
        pd.Series(pd.Categorical(["a", None, "b"])),
        pd.Series(pd.Categorical([2, 1], categories=[1, 2, 3])),
        pd.Series(pd.Categorical([], categories=[])),
        pd.Series(pd.to_datetime(["2024-01-01", None]).as_unit("ns")),
        pd.Series(pd.to_datetime(["2024-01-01", None]).as_unit("us")),
        pd.Series(pd.to_datetime(["2024-01-01", None]).as_unit("s").tz_localize("UTC")),
        pd.Series(pd.to_datetime(["2024-10-27 02:30"]).tz_localize(zoneinfo.ZoneInfo("Europe/Paris"), ambiguous=[True])),
        pd.Series(pd.to_timedelta([1, None], unit="ms")),
        pd.Series([1.0, 2.0], index=pd.RangeIndex(5, -3, -4, name="r")),
        pd.Series([1, 2], index=pd.Index(_f64([0x8000000000000000, 0x7FF8000000000001]), name=-0.0)),
        pd.Series([1, 2], index=pd.Index(["x", "\ud800"], dtype=object)),
    ]
    for t in (np.int8, np.int16, np.int32, np.int64, np.uint8, np.uint16, np.uint32, np.uint64):
        i = np.iinfo(t)
        out.append(pd.Series(np.array([i.min, i.max, 0], dtype=t)))
    try:
        import pyarrow  # noqa: F401
        out += [pd.Series(["a", None, "\U0001d518"], dtype=pd.StringDtype("pyarrow", na_value=np.nan)),
                pd.Series(["a", None], dtype=pd.StringDtype("pyarrow", na_value=pd.NA))]
    except ImportError:
        pass
    return out


def polars_series() -> list:
    nanpay = _f64(NAN_PAYLOAD_BITS + [0x8000000000000000])
    out = [pl.Series("x", nanpay), pl.Series("y", _f32(F32_BITS)),
           pl.Series("n", [1.0, None, -0.0], dtype=pl.Float64),
           pl.Series("n32", [1.0, None], dtype=pl.Float32),
           pl.Series("b", [True, None, False]), pl.Series("s", ["a", None, "ß", ""]),
           pl.Series("d", [dt.date(2024, 1, 1), None]),
           pl.Series("t", [dt.datetime(2024, 1, 1, 0, 0, 0, 1), None], dtype=pl.Datetime("us", "UTC")),
           pl.Series("tn", [dt.datetime(2024, 1, 1)], dtype=pl.Datetime("ns")),
           pl.Series("du", [dt.timedelta(microseconds=-1)], dtype=pl.Duration("ms")),
           pl.Series("l", [[1.0, -0.0], None, []], dtype=pl.List(pl.Float64)),
           pl.Series("st", [{"a": 1, "b": "x"}, None], dtype=pl.Struct({"a": pl.Int64, "b": pl.String})),
           pl.Series("e", ["lo", "hi", None], dtype=pl.Enum(["hi", "lo"])),
           pl.Series("dec", [decimal.Decimal("1.50"), None], dtype=pl.Decimal(10, 2)),
           pl.Series("nul", [None, None], dtype=pl.Null),
           pl.Series("", [], dtype=pl.Float64)]
    for t in (pl.Int8, pl.Int16, pl.Int32, pl.Int64, pl.UInt8, pl.UInt16, pl.UInt32, pl.UInt64):
        out.append(pl.Series("i", [0, None, 1], dtype=t))
    return out


def dtype_objects() -> list:
    """dtype objects as VALUES (a kernel may return one; they are also what a dtype's parameters hold)."""
    return [np.dtype("f8"), np.dtype(">i2"), np.dtype("M8[ns]"), pd.Int64Dtype(), pd.CategoricalDtype(["a", "b"], ordered=True),
            pd.StringDtype("python"), pl.Int8, pl.List(pl.Int8), pl.Datetime("us", "UTC"), pl.Struct({"a": pl.Float32})]


def frames() -> list:
    return [pd.DataFrame({"a": [1.0, -0.0], "b": pd.array([1, None], dtype="Int64")}),
            pd.DataFrame([[1, 2]], columns=["x", "x"]),
            pd.DataFrame(index=pd.RangeIndex(3)),
            pl.DataFrame({"a": [1.0, None], "b": ["x", "y"]}),
            np.array([[1.5, -0.0], [float("nan"), 2.0]]), np.array([], dtype=np.int32)]


def generate(seed: int = 20261119) -> list:
    rng = random.Random(seed)
    sc = scalars(rng)
    return sc + containers(sc) + series() + polars_series() + frames() + dtype_objects()


# ------------------------------------------------------------------------------------------- the judge
def _bits(x) -> bytes:
    return np.array([x]).tobytes()


def _np_dtype_same(a, b) -> bool:
    """numpy's `==` ignores a dtype's metadata and (for structured dtypes) says nothing of titles: all of it."""
    return (a == b and a.str == b.str and a.byteorder == b.byteorder and a.metadata == b.metadata
            and a.descr == b.descr and a.shape == b.shape and a.names == b.names)


def pa_same(x, y) -> bool:
    """Exact identity of two pyarrow arrays through pyarrow's own API (the writer reads raw buffers instead):
    type with field names, nullability and metadata; validity per level; floats and temporals as the integers of
    their own width (`view`); lists by their lengths and flattened values; structs field by field; dictionaries by
    indices and dictionary. (`flatten` applies offsets and drops what sits under a null slot.)"""
    import pyarrow as pa

    T = pa.types
    if not x.type.equals(y.type, check_metadata=True) or len(x) != len(y):
        return False
    t = x.type
    if T.is_null(t):
        return True
    if T.is_dictionary(t):  # (first: pyarrow's `is_null` kernel crashes on a dictionary of nulls)
        return x.indices.to_pylist() == y.indices.to_pylist() and pa_same(x.dictionary, y.dictionary)
    nx, ny = x.is_null().to_pylist(), y.is_null().to_pylist()
    if nx != ny:
        return False
    if isinstance(t, pa.BaseExtensionType):
        return pa_same(x.storage, y.storage)
    if (T.is_floating(t) or T.is_temporal(t)) and t.bit_width in (16, 32, 64):
        u = {16: pa.uint16(), 32: pa.uint32(), 64: pa.uint64()}[t.bit_width]
        return x.view(u).to_pylist() == y.view(u).to_pylist()
    if T.is_list(t) or T.is_large_list(t) or T.is_map(t):
        ox, oy = x.offsets.to_pylist(), y.offsets.to_pylist()  # (they index the unsliced children)
        kids = [(x.keys, y.keys), (x.items, y.items)] if T.is_map(t) else [(x.values, y.values)]
        for i, null in enumerate(nx):  # slot by slot: a slice of the child, never what a null slot spans
            if null:
                continue
            if ox[i + 1] - ox[i] != oy[i + 1] - oy[i]:
                return False
            if not all(pa_same(cx.slice(ox[i], ox[i + 1] - ox[i]), cy.slice(oy[i], oy[i + 1] - oy[i])) for cx, cy in kids):
                return False
        return True
    if T.is_fixed_size_list(t):
        return pa_same(x.flatten(), y.flatten())
    if T.is_struct(t):
        return all(pa_same(a, b) for a, b in zip(x.flatten(), y.flatten()))
    if T.is_decimal(t):
        return [None if v is None else str(v) for v in x.to_pylist()] == [None if v is None else str(v) for v in y.to_pylist()]
    return x.to_pylist() == y.to_pylist()


def exact_same(a, b) -> bool:
    ta = type(a)
    if isinstance(a, np.dtype) or isinstance(a, pd.api.extensions.ExtensionDtype):  # a dtype object as a value
        return type(b) is ta and _dtype_same(a, b)
    if isinstance(a, pl.DataType) or (isinstance(a, type) and issubclass(a, pl.DataType)):
        return a == b and repr(a) == repr(b)
    if isinstance(a, np.generic) and isinstance(b, np.generic):
        # (numpy's C-type aliases of one sized type, `np.longlong` and `np.int64` on Linux, are one dtype)
        return _np_dtype_same(a.dtype, b.dtype) and np.array(a).tobytes() == np.array(b).tobytes()
    if ta is not type(b):
        return False
    if a is None or a is pd.NA or a is pd.NaT:
        return a is b
    if ta is float:
        return _bits(a) == _bits(b)
    if ta is complex:
        return _bits(a.real) == _bits(b.real) and _bits(a.imag) == _bits(b.imag)
    if isinstance(a, np.generic):
        return _np_dtype_same(a.dtype, b.dtype) and np.array(a).tobytes() == np.array(b).tobytes()
    if ta in (int, bool, str, bytes, bytearray):
        return a == b
    if ta is decimal.Decimal:
        return str(a) == str(b)
    if ta in (pd.Timestamp, pd.Timedelta):
        same_tz = ta is pd.Timedelta or (type(a.tzinfo) is type(b.tzinfo) and str(a.tzinfo) == str(b.tzinfo))
        return a.unit == b.unit and a == b and same_tz and (ta is pd.Timedelta or a.fold == b.fold)
    if ta in (dt.datetime, dt.time):
        return a == b and a.fold == b.fold and type(a.tzinfo) is type(b.tzinfo) and repr(a) == repr(b)
    if ta in (dt.date, dt.timedelta):
        return a == b
    if ta in (tuple, list):
        return len(a) == len(b) and all(exact_same(x, y) for x, y in zip(a, b))
    if ta is dict:
        ka, kb = list(a), list(b)
        return len(ka) == len(kb) and all(exact_same(x, y) and exact_same(a[x], b[y]) for x, y in zip(ka, kb))
    if ta in (set, frozenset):
        key = lambda x: (type(x).__name__, repr(x), np.array([x]).tobytes() if type(x) is float else b"")  # noqa
        return len(a) == len(b) and all(exact_same(x, y) for x, y in zip(sorted(a, key=key), sorted(b, key=key)))
    if ta is np.ndarray:
        return _np_dtype_same(a.dtype, b.dtype) and a.shape == b.shape and (
            a.tobytes() == b.tobytes() if a.dtype.kind != "O" else all(exact_same(x, y) for x, y in zip(a.ravel(), b.ravel())))
    if ta is pd.Series:
        return _series_same(a, b)
    if ta is pd.DataFrame:
        return (a.shape == b.shape and _index_same(a.index, b.index) and _index_same(a.columns, b.columns)
                and all(_series_same(a.iloc[:, i], b.iloc[:, i]) for i in range(a.shape[1])))
    if ta is pl.Series:
        return (a.name == b.name and a.dtype == b.dtype and repr(a.dtype) == repr(b.dtype)
                and a.is_null().to_list() == b.is_null().to_list() and _pl_values_same(a, b))
    if ta is pl.DataFrame:
        return a.columns == b.columns and all(exact_same(x, y) for x, y in zip(a.get_columns(), b.get_columns()))
    raise TypeError(f"exact_same: no judge for {ta}")


def _pl_leaf_bytes(s) -> bytes:
    """The stored bytes of a non-null float column at its own width (polars compute + `to_numpy`, no Python
    float on the way: the writer reads Arrow buffers instead)."""
    x = s.drop_nulls().to_numpy()
    assert x.dtype.kind == "f" and x.dtype.itemsize == {"Float16": 2, "Float32": 4, "Float64": 8}[
        type(s.dtype).__name__], (s.dtype, x.dtype)
    return x.tobytes()


def _pl_values_same(a, b) -> bool:
    """Value identity of two polars Series of the same dtype, recursively, sharing no reader with the writer:
    validity per level, list lengths, struct fields, float leaves as raw bytes, temporals as physical ints."""
    if a.dtype != b.dtype or len(a) != len(b) or a.is_null().to_list() != b.is_null().to_list():
        return False
    name = type(a.dtype).__name__
    a, b = a.drop_nulls(), b.drop_nulls()  # what sits under a null slot is not data
    if name in ("Float16", "Float32", "Float64"):
        return _pl_leaf_bytes(a) == _pl_leaf_bytes(b)
    if name == "List":
        if a.list.len().to_list() != b.list.len().to_list():
            return False
        return _pl_values_same(a.explode(empty_as_null=False), b.explode(empty_as_null=False))
    if name == "Array":
        return _pl_values_same(a.arr.explode(), b.arr.explode())
    if name == "Struct":
        return all(_pl_values_same(a.struct.field(f.name), b.struct.field(f.name)) for f in a.dtype.fields)
    if name in ("Datetime", "Duration", "Date", "Time"):
        return a.to_physical().to_list() == b.to_physical().to_list()
    if name in ("Categorical", "Enum"):
        return a.cast(pl.String).to_list() == b.cast(pl.String).to_list()
    return exact_same(a.to_list(), b.to_list())


def _dtype_same(a, b) -> bool:
    if isinstance(a, np.dtype) and isinstance(b, np.dtype):
        return _np_dtype_same(a, b)
    if type(a) is not type(b) or str(a) != str(b):
        return False
    if type(a) is pd.ArrowDtype:
        return a.pyarrow_dtype.equals(b.pyarrow_dtype, check_metadata=True)
    if type(a) is pd.CategoricalDtype:
        return a.ordered == b.ordered and _index_same(a.categories, b.categories)
    if type(a) is pd.StringDtype:
        return a.storage == b.storage and (a.na_value is b.na_value or (a.na_value != a.na_value
                                                                         and b.na_value != b.na_value))
    if type(a) is pd.DatetimeTZDtype:
        return a.unit == b.unit and type(a.tz) is type(b.tz) and str(a.tz) == str(b.tz)
    return a == b


def _index_same(a, b) -> bool:
    if type(a) is not type(b) or not exact_same(a.name, b.name):
        return False
    if type(a) is pd.RangeIndex:
        return (a.start, a.stop, a.step) == (b.start, b.stop, b.step)
    return _dtype_same(a.dtype, b.dtype) and _array_same(a.array, b.array)


def _array_same(a, b) -> bool:
    if type(a) is not type(b) or len(a) != len(b):
        return False
    if isinstance(a, pd.Categorical):
        return np.array_equal(a.codes, b.codes)
    if isinstance(a, pd.arrays.ArrowExtensionArray):  # Arrow storage: judged through pyarrow's API
        return _dtype_same(a.dtype, b.dtype) and pa_same(a._pa_array.combine_chunks(), b._pa_array.combine_chunks())
    if hasattr(a, "_data") and hasattr(a, "_mask"):  # masked: the values under the mask are not data
        na_a, na_b = np.asarray(pd.isna(a)), np.asarray(pd.isna(b))
        return (na_a == na_b).all() and a._data[~na_a].tobytes() == b._data[~na_b].tobytes()
    if hasattr(a, "asi8"):
        return a.asi8.tobytes() == b.asi8.tobytes()
    xa, xb = np.asarray(a), np.asarray(b)
    if xa.dtype.kind == "O":
        return all(exact_same(x, y) for x, y in zip(list(a), list(b)))
    return _np_dtype_same(xa.dtype, xb.dtype) and xa.tobytes() == xb.tobytes()


def _series_same(a, b) -> bool:
    return (exact_same(a.name, b.name) and _dtype_same(a.dtype, b.dtype) and _index_same(a.index, b.index)
            and _array_same(a.array, b.array))


def roundtrip(v) -> tuple[bool, str]:
    C.take_unobservable()
    obs = C.observe(v)
    unobs = C.take_unobservable()
    if unobs:
        return False, f"unobservable {unobs}"
    import d1_schema as S

    probs = S.value_problems(obs)[0]
    if probs:
        return False, f"the record is not valid: {probs[:2]}"
    line = C.dump(obs)
    back = C.rebuild(json.loads(line))
    if not exact_same(v, back):
        return False, f"rebuilt value differs: {line[:200]}"
    again = C.dump(C.observe(back))
    if again != line:
        return False, f"re-observation differs: {line[:120]} vs {again[:120]}"
    return True, ""
