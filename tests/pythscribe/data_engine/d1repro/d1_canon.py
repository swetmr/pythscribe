"""The canonical, type-exact, lossless writer of the reproducibility record, and its inverse.

Policy `exact-storage/v6`. Every node is built with `d1_schema.make` (the ONE grammar, which is also the
validator); this module only decides WHERE each part of a value is read from:

- a value is admitted by `type()` IDENTITY (never `isinstance`: `np.float64` subclasses `float`, `bool`
  subclasses `int`, `pd.Timestamp` subclasses `datetime`) and read without calling a method its class could
  override; a type outside the dispatch is an `unobservable` node (counted; the comparator refuses the cell);
- floats are raw bit patterns of their OWN width; numpy data (arrays, scalars, masked and datetime-like pandas
  arrays) is the raw bytes of each element under numpy's own complete dtype description (`dtype.__reduce__`);
- Arrow-backed data (every polars Series, pandas Arrow arrays) is read through the Arrow C Data Interface
  (d1_cdata): the schema tree is the dtype, the buffers are the values, at every depth;
- a dtype's description is the library's own: the named members of numpy's reduce state, a pandas dtype's
  `_metadata` attributes, a polars dtype's instance attributes. A dtype is ADMITTED only when that description
  satisfies the grammar (its class is a row of `d1_schema.CLASSES`, its parameters have that row's shape) and
  rebuilds to an equal object that describes itself identically (`_admit`); otherwise it is unobservable;
- stdlib value types (`datetime`, `date`, `time`, `timedelta`, `timezone`, `Decimal`, `ZoneInfo`) are the
  arguments of their own reduce protocol;
- an exception is a GRAPH: nodes numbered in discovery order by object identity (a worklist: no recursion, no
  depth limit), `__cause__` / `__context__` and any exception held in `args`, attributes or fields as node
  numbers. The message comes from the builtin `tp_str` slot the type resolves to, and only when no argument or
  field would run user code;
- a `set` / `frozenset` is written with its elements ordered by their own canonical bytes.

NOT observed, by decision: `__traceback__` (host frames), numpy array flags and strides, Arrow chunking, the bytes
under a null slot (and the dictionary entries of a polars Categorical that only such slots use), polars' sortedness
statistics, and object identity between the members of a value container
(`[x, x]` and two equal copies of `x` are one record; identity is recorded inside an exception graph only). Fail-closed (unobservable): pandas `attrs` / non-default flags,
a datetime-like array carrying a `freq`, MultiIndex, structured / sub-array / extended-precision numpy dtypes,
Arrow unions / list-views / run-end encoding, containers that contain themselves.

`rebuild` inverts `observe` with the libraries' own constructors (Arrow data through `d1_cdata.build`).
"""
from __future__ import annotations

import datetime as _dt
import decimal
import inspect
import struct
import zoneinfo
from typing import Any

import numpy as np
import pandas as pd
import polars as pl

import d1_cdata as X
import d1_schema as S

POLICY = "exact-storage/v6"
dump = S.dump
json_str = S.json_str
_QUALNAME = type.__dict__["__qualname__"].__get__
_MODULE = type.__dict__["__module__"].__get__
_MRO = type.__dict__["__mro__"].__get__
_TYPE_DICT = type.__dict__["__dict__"].__get__
_UNOBS: list[str] = []  # the unobservable nodes written since the last `take_unobservable()`
mk = S.make
_CACHE: dict = {}


def type_name(t: type) -> str:
    return f"{_MODULE(t)}.{_QUALNAME(t)}"


def take_unobservable() -> list[str]:
    out = list(_UNOBS)
    _UNOBS.clear()
    return out


class _Unobs(Exception):
    """Raised inside the writer: the enclosing value position becomes an `unobservable` node."""


class _W:
    """One observation's state: the string scrubber (exceptions only), the exception graph being numbered, and the
    containers being written (a container that contains itself is unobservable)."""

    def __init__(self, scrub=None):
        self.scrub = scrub
        self.graph: list | None = None
        self.ids: dict[int, int] = {}
        self.active: set[int] = set()
        self.refs = 0

    def ref(self, e) -> int:
        i = self.ids.get(id(e))
        if i is None:
            i = self.ids[id(e)] = len(self.graph)
            self.graph.append(e)  # (keeps `e` alive, so its id stays its own)
        self.refs += 1
        return i


def _any(v, W: _W) -> dict:
    """The node of a value position: the value's node, or `unobservable` (whatever it wrote below is dropped)."""
    mark = len(_UNOBS)
    try:
        return _enc(v, W)
    except _Unobs as u:
        del _UNOBS[mark:]
        _UNOBS.append(str(u))
        return mk("unobservable", type=S.text(str(u)))


def f64_bits(v: float) -> str:
    return struct.pack(">d", v).hex()  # PyFloat_Pack8, IEEE path: the bytes as stored


def _seq(v, it, W: _W) -> list:
    if id(v) in W.active:
        raise _Unobs(type_name(type(v)) + " (contains itself)")
    W.active.add(id(v))
    try:
        return [_any(x, W) for x in it]
    finally:
        W.active.discard(id(v))


_REDUCE = {  # type -> its state by its own reduce protocol (CPython's pickling contract for that type)
    _dt.datetime: lambda v: _reduce_args(_dt.datetime, v),
    _dt.date: lambda v: _reduce_args(_dt.date, v),
    _dt.time: lambda v: _reduce_args(_dt.time, v),
    _dt.timedelta: lambda v: _reduce_args(_dt.timedelta, v),
    decimal.Decimal: lambda v: _reduce_args(decimal.Decimal, v),
    _dt.timezone: lambda v: _dt.timezone.__getinitargs__(v),
    zoneinfo.ZoneInfo: lambda v: _zone_key(v),
}


def _reduce_args(t: type, v) -> tuple:
    r = t.__reduce_ex__(v, 4)
    if type(r) is not tuple or len(r) < 2 or r[0] is not t or type(r[1]) is not tuple or any(x is not None for x in r[2:]):
        raise _Unobs(type_name(t) + " (unexpected reduce form)")
    return r[1]


def _zone_key(v) -> tuple:
    key = zoneinfo.ZoneInfo.key.__get__(v)
    if type(key) is not str:
        raise _Unobs("zoneinfo.ZoneInfo (no key)")
    return (key,)


def _is_exc(t: type) -> bool:
    return BaseException in _MRO(t)


def _enc(v: Any, W: _W) -> dict:
    """The node of one value; raises `_Unobs` for a type (or a part) the grammar cannot represent exactly."""
    t = type(v)
    if v is None:
        return mk("py.none")
    if t is bool:
        return mk("py.bool", v=v)
    if t is int:
        return mk("py.int", v=v)
    if t is float:
        return mk("py.float", bits=f64_bits(v))
    if t is str:
        return mk("py.str", s=S.text(W.scrub(v) if W.scrub else v))
    if t is bytes:
        return mk("py.bytes", h=S.hexlp(v))
    if t is bytearray:
        return mk("py.bytearray", h=S.hexlp(bytes(v)))
    if t is complex:
        return mk("py.complex", re=f64_bits(complex.__dict__["real"].__get__(v)),
                  im=f64_bits(complex.__dict__["imag"].__get__(v)))
    if t is tuple or t is list:
        items = _seq(v, t.__iter__(v), W)
        return mk("py.tuple" if t is tuple else "py.list", n=len(items), items=items)
    if t is dict:
        flat = _seq(v, [x for kv in dict.items(v) for x in kv], W)
        return mk("py.dict", n=len(flat) // 2, items=[flat[i:i + 2] for i in range(0, len(flat), 2)])
    if t is set or t is frozenset:
        items = sorted(_seq(v, t.__iter__(v), W), key=dump)
        return mk("py.set" if t is set else "py.frozenset", n=len(items), items=items)
    if t in _REDUCE:
        args = _REDUCE[t](v)
        return mk("py.reduced", type=S.text(type_name(t)), args=_enc(args, W))
    if v is pd.NA:
        return mk("pd.NA")
    if v is pd.NaT:
        return mk("pd.NaT")
    if t is pd.Timestamp:
        d64 = v.to_datetime64()  # the stored value in the Timestamp's own unit (UTC-based when tz-aware)
        return mk("pd.timestamp", unit=np.datetime_data(d64.dtype)[0], value=int(np.array(d64).view(np.int64)),
                  tz=_any(v.tzinfo, W), fold=int(v.fold))
    if t is pd.Timedelta:
        t64 = v.to_timedelta64()
        return mk("pd.timedelta", unit=np.datetime_data(t64.dtype)[0], value=int(np.array(t64).view(np.int64)))
    if t is np.ndarray:
        return _ndarray(v, W)
    if np.generic in _MRO(t):
        a = np.asarray(v)
        if a.dtype.type is not t or a.dtype.kind == "O":
            raise _Unobs(type_name(t))
        return mk("np.scalar", dtype=_np_dtype(a.dtype, W), data=a.tobytes().hex())
    if t is pd.Series:
        return _pd_series(v, W)
    if t is pd.DataFrame:
        return _pd_frame(v, W)
    if t is pl.Series:
        return _pl_series(v, W)
    if t is pl.DataFrame:
        cols = [_pl_series(c, W) for c in v.get_columns()]
        return mk("pl.frame", n=len(cols), columns=cols)
    if pd.Index in _MRO(t):
        return _pd_index(v, W)
    if np.dtype in _MRO(t):
        return _np_dtype(v, W)
    if t in _pd_dtype_classes():
        return _pd_dtype(v, W)
    if t is pl.Field:
        return mk("pl.field", name=S.text(_str(v.name)), dtype=_pl_dtype(v.dtype, W))
    if t is pl.Categories:
        return mk("pl.categories", name=_any(v.name(), W), namespace=_any(v.namespace(), W),
                  physical=_pl_dtype(v.physical(), W))
    if _pl_dtype_classes().get(_QUALNAME(t)) is t:
        return _pl_dtype(v, W)
    if t is type(pl.DataType) and _pl_dtype_classes().get(_QUALNAME(v)) is v:
        return _pl_dtype(v(), W)  # polars also spells a parameterless dtype as its class
    if _MODULE(t) == "pyarrow.lib":
        import pyarrow as pa

        if pa.DataType in _MRO(t):
            return _arrow_schema(v)
    if _is_exc(t):
        if W.graph is not None:
            return mk("exc.ref", i=W.ref(v))
        return _exc_graph(v, W)
    raise _Unobs(type_name(t))


def _str(s) -> str:
    if type(s) is not str:
        raise _Unobs(type_name(type(s)) + " (not a str name)")
    return s


# ------------------------------------------------------------------------------------------- admission
def _admit(node: dict, kind: str, what: str, rebuilt_equal, W: _W) -> dict:
    """A dtype description is admitted only when (1) it holds nothing unobservable and satisfies the grammar,
    (2) it rebuilds to an object the library calls equal, of the same type, and (3) the rebuilt object describes
    itself identically. Anything else is unobservable."""
    probs, unobs = S.value_problems(node)
    if probs or unobs:
        raise _Unobs(what)
    mark = len(_UNOBS)
    try:
        back = rebuild(node)
        ok = rebuilt_equal(back) and dump(_describe[kind](back, W)) == dump(node)
    except Exception:
        ok = False
    del _UNOBS[mark:]
    if not ok:
        raise _Unobs(what)
    return node


# ------------------------------------------------------------------------------------------- numpy
def _np_reduce(dt) -> tuple:
    """numpy's own description of a dtype; a dtype numpy itself cannot describe (a new-style DType without a
    pickle form) is refused."""
    try:
        return np.dtype.__reduce__(dt)
    except Exception as e:
        raise _Unobs(f"{type_name(type(dt))} (numpy cannot describe it: {type_name(type(e))})") from None


def _np_dtype_raw(dt, W: _W) -> dict:
    """numpy's reduce state as the `np.dtype` node's named members (descriptor.c `arraydescr_reduce`):
    `(version, byteorder, subdtype, names, fields, elsize, alignment, flags[, metadata])`. A structured or
    sub-array dtype (members 2-4 set) has no node. The metadata member is the user's dict, or for a datetime /
    timedelta dtype `(user dict or None, (unit, num, den, events))`."""
    r = _np_reduce(dt)
    if type(r) is not tuple or len(r) != 3 or r[0] is not np.dtype or type(r[1]) is not tuple or len(r[1]) != 3 \
            or type(r[1][0]) is not str or r[1][1:] != (False, True) or type(r[2]) is not tuple \
            or len(r[2]) not in (8, 9):
        raise _Unobs(type_name(type(dt)) + " (not numpy's legacy reduce form)")
    st = r[2]
    if any(x is not None for x in st[2:5]):
        raise _Unobs(type_name(type(dt)) + " (a structured or sub-array dtype)")
    meta = st[8] if len(st) == 9 else None
    if r[1][0][:1] in ("m", "M"):
        if type(meta) is not tuple or len(meta) != 2 or type(meta[1]) is not tuple or len(meta[1]) != 4 \
                or type(meta[1][0]) is not bytes or not (meta[0] is None or type(meta[0]) is dict):
            raise _Unobs(type_name(type(dt)) + " (not numpy's datetime metadata form)")
        unit, num, den, events = meta[1]
        node = mk("np.dtmeta", user=_enc(meta[0], W), unit=S.text(unit.decode("ascii", "replace")), num=num,
                  den=den, events=events)
    elif meta is None or type(meta) is dict:
        node = _enc(meta, W)
    else:
        raise _Unobs(type_name(type(dt)) + " (metadata that is not a dict)")
    return mk("np.dtype", typestr=S.text(r[1][0]), byteorder=st[1], elsize=st[5], alignment=st[6], flags=st[7],
              metadata=node, version=st[0])


def _np_dtype(dt, W: _W) -> dict:
    what = f"{type_name(type(dt))}[{np.dtype.__dict__['str'].__get__(dt)}]"
    # The cache key is the canonical bytes of the raw description: built by the type-exact writer (no method of a
    # metadata object is called, NaN payloads stay apart), and it holds the metadata `==` ignores. A description
    # with an unobservable part raises here, before any lookup.
    raw = _np_dtype_raw(dt, W)
    try:
        key = ("np", type(dt), dump(raw))
    except TypeError:  # a member of another type than the grammar's (the validator would refuse it)
        raise _Unobs(what) from None
    if key not in _CACHE:
        try:
            # numpy's own equality: its C-type aliases of one sized type (`q` and `l` on Linux, `i` and `l` on
            # Windows) are ONE dtype for `==`, `str`, `hash` and numpy's pickle, and the sized type's spelling
            # differs per platform: one record
            _CACHE[key] = _admit(raw, "np.dtype", what, lambda b: b == dt, W)
        except _Unobs:
            _CACHE[key] = None
    if _CACHE[key] is None:
        raise _Unobs(what)
    return _CACHE[key]


def _ndarray(a: np.ndarray, W: _W) -> dict:
    dt = _np_dtype(a.dtype, W)
    flat = a.reshape(-1)
    if S.np_layout(dt)[0] == "object":
        data = _seq(a, flat.tolist(), W)  # an object array's `tolist` hands back the stored objects
    else:
        raw, w = flat.tobytes(), a.dtype.itemsize
        data = [raw[i * w:(i + 1) * w].hex() for i in range(flat.size)]
    return mk("np.ndarray", dtype=dt, ndim=int(a.ndim), shape=[int(x) for x in a.shape], data=data)


def _masked(data: np.ndarray, mask: np.ndarray, W: _W) -> dict:
    if type(data) is not np.ndarray or type(mask) is not np.ndarray or data.ndim != 1 or mask.shape != data.shape \
            or mask.dtype != np.bool_:
        raise _Unobs("pandas masked array (unexpected storage)")
    dt = _np_dtype(data.dtype, W)
    if S.np_layout(dt)[0] != "raw":
        raise _Unobs("pandas masked array (object data)")
    raw, w, masked = data.tobytes(), data.dtype.itemsize, mask.tolist()
    return mk("np.masked", dtype=dt, n=int(data.size), valid="".join("0" if m else "1" for m in masked),
              data=[raw[i * w:(i + 1) * w].hex() for i, m in enumerate(masked) if not m])


# ------------------------------------------------------------------------------------------- Arrow
def _arrow_store(obj) -> dict:
    try:
        field, array = X.read(obj)
    except S.Unsupported as e:
        raise _Unobs(f"{type_name(type(obj))} ({e})") from None
    return mk("store.arrow", field=field, array=array)


def _arrow_schema(t) -> dict:
    try:
        return X.read_schema(t)
    except S.Unsupported as e:
        raise _Unobs(f"{type_name(type(t))} ({e})") from None


# ------------------------------------------------------------------------------------------- pandas
def _subclasses(c: type) -> list[type]:
    out = []
    for s in type.__subclasses__(c):
        out.append(s)
        out += _subclasses(s)
    return out



def _of(lib: str, c: type) -> bool:
    return _MODULE(c) == lib or _MODULE(c).startswith(lib + ".")


def _pd_dtype_classes() -> dict:
    """pandas' own extension dtype classes (identity), by type name."""
    if "pd_dtype" not in _CACHE:
        _CACHE["pd_dtype"] = {c: type_name(c) for c in _subclasses(pd.api.extensions.ExtensionDtype)
                              if _of("pandas", c)}
    return _CACHE["pd_dtype"]


def _pd_array_classes() -> dict:
    if "pd_array" not in _CACHE:
        _CACHE["pd_array"] = {type_name(c): c for c in _subclasses(pd.api.extensions.ExtensionArray)
                              if _of("pandas", c)}
    return _CACHE["pd_array"]


def _pd_index_classes() -> dict:
    if "pd_index" not in _CACHE:
        _CACHE["pd_index"] = {type_name(c): c for c in [pd.Index] + _subclasses(pd.Index)
                              if _of("pandas", c)}
    return _CACHE["pd_index"]


def _pd_dtype_raw(dt, W: _W) -> dict:
    t = type(dt)
    params = [[S.text(m), _any(getattr(dt, m), W)] for m in t._metadata]
    return mk("pd.dtype", cls=S.text(_pd_dtype_classes()[t]), n=len(params), params=params)


def _pd_dtype(dt, W: _W) -> dict:
    t = type(dt)
    if t not in _pd_dtype_classes():
        raise _Unobs(type_name(t))
    return _admit(_pd_dtype_raw(dt, W), "pd.dtype", type_name(t), lambda b: type(b) is t and b == dt, W)


def _dtype_node(dt, W: _W) -> dict:
    return _np_dtype(dt, W) if np.dtype in _MRO(type(dt)) else _pd_dtype(dt, W)


def _pd_array(arr, W: _W) -> dict:
    t = type(arr)
    name = type_name(t)
    if _pd_array_classes().get(name) is not t:
        raise _Unobs(name)
    A, mro = pd.arrays, _MRO(t)
    if getattr(arr, "_freq", None) is not None:
        raise _Unobs(name + " (carries a freq)")
    dt = _dtype_node(arr.dtype, W)
    if A.ArrowExtensionArray in mro:
        store = _arrow_store(arr._pa_array)
    elif pd.core.arrays.masked.BaseMaskedArray in mro:
        store = _masked(arr._data, arr._mask, W)
    elif pd.core.arrays._mixins.NDArrayBackedExtensionArray in mro:
        nd = arr._ndarray
        if type(nd) is not np.ndarray or nd.ndim != 1:
            raise _Unobs(name + " (unexpected storage)")
        store = _ndarray(nd, W)
    else:
        raise _Unobs(name)
    if name not in S.PD_ARRAYS:
        raise _Unobs(name + " (an array class the grammar has no row for)")
    return mk("pd.array", cls=S.text(name), dtype=dt, store=store)


def _pd_index(ix, W: _W) -> dict:
    t = type(ix)
    if t is pd.RangeIndex:
        return mk("pd.rangeindex", start=int(ix.start), stop=int(ix.stop), step=int(ix.step), name=_any(ix.name, W))
    name = type_name(t)
    if t is pd.MultiIndex or _pd_index_classes().get(name) is not t:
        raise _Unobs(name)
    array = _pd_array(ix.array, W)
    if S.PD_ARRAYS[S.untext(array["cls"])][2] != name:
        raise _Unobs(name + " (not the Index class pandas builds over its array)")
    return mk("pd.index", cls=S.text(name), name=_any(ix.name, W), array=array)


def _pd_plain(obj) -> None:
    if dict.__len__(obj.attrs) or not obj.flags.allows_duplicate_labels:
        raise _Unobs(type_name(type(obj)) + " (attrs or flags set)")


def _pd_series(s, W: _W) -> dict:
    _pd_plain(s)
    return mk("pd.series", name=_any(s.name, W), index=_pd_index(s.index, W), array=_pd_array(s.array, W))


def _pd_frame(df, W: _W) -> dict:
    _pd_plain(df)
    return mk("pd.frame", index=_pd_index(df.index, W), columns=_pd_index(df.columns, W),
              data=[_pd_array(df.iloc[:, i].array, W) for i in range(df.shape[1])])


# ------------------------------------------------------------------------------------------- polars
def _pl_dtype_classes() -> dict:
    if "pl_dtype" not in _CACHE:
        _CACHE["pl_dtype"] = {_QUALNAME(c): c for c in _subclasses(pl.DataType)
                              if _of("polars", c)}
    return _CACHE["pl_dtype"]


def _pl_dtype_raw(dt, W: _W) -> dict:
    params = [[S.text(k), _any(v, W)] for k, v in sorted(vars(dt).items())]
    return mk("pl.dtype", cls=S.text(_QUALNAME(type(dt))), n=len(params), params=params)


def _pl_dtype(dt, W: _W) -> dict:
    if type(dt) is type(pl.DataType):
        dt = dt()
    t = type(dt)
    if _pl_dtype_classes().get(_QUALNAME(t)) is not t:
        raise _Unobs(type_name(t))
    return _admit(_pl_dtype_raw(dt, W), "pl.dtype", type_name(t), lambda b: type(b) is t and b == dt, W)


def _pl_categorical(dt: dict, field: dict, arr: dict) -> dict:
    """The array of a polars column with every Categorical dictionary in its canonical form: the values the
    VISIBLE slots use, in the order of their first use, and the indices renumbered to match. polars exports that
    form itself for a whole column; under a null parent slot (which is not data, and is not read) a nested column
    still lists the values only the hidden slots use. The category SET is state of the process-wide `Categories`
    object, not of the column: the record holds the column's values."""
    cls = S.untext(dt["cls"])
    p = {S.untext(k): v for k, v in dt["params"]}
    if cls == "Categorical":
        fmt = S.untext(field["format"])
        d = arr["dictionary"]
        if fmt not in S.INDEX_FORMATS or d["k"] != "arrow.array" or "0" in d["valid"]:
            raise _Unobs("polars.Series (a Categorical column that is not a dictionary of strings)")
        w, order = S.layout(fmt)[1], {}
        data = []
        for h in arr["data"]:
            i = int.from_bytes(bytes.fromhex(h), "little", signed=fmt.islower())
            if not 0 <= i < d["n"]:
                raise _Unobs("polars.Series (a Categorical index outside its dictionary)")
            data.append(order.setdefault(i, len(order)).to_bytes(w, "little").hex())
        used = mk("arrow.array", n=len(order), valid="1" * len(order), data=[d["data"][i] for i in order],
                  children=[], dictionary=mk("py.none"))
        return mk("arrow.array", n=arr["n"], valid=arr["valid"], data=data, children=[], dictionary=used)
    if cls in ("List", "Array") and len(arr["children"]) == 1:
        kids = [_pl_categorical(p["inner"], field["children"][0], arr["children"][0])]
    elif cls == "Struct" and len(arr["children"]) == p["fields"]["n"]:
        kids = [_pl_categorical(f["dtype"], cf, c) for f, cf, c in zip(p["fields"]["items"], field["children"], arr["children"])]
    else:
        return arr
    return mk("arrow.array", n=arr["n"], valid=arr["valid"], data=arr["data"], children=kids, dictionary=arr["dictionary"])


def _pl_series(s, W: _W) -> dict:
    dt = _pl_dtype(s.dtype, W)
    if type(s.dtype) is pl.Object:
        items = _seq(s, s.to_list(), W)  # an Object column holds Python objects: read as stored
        store = mk("pl.objects", n=len(items), items=items)
    elif '"cls":"6:Object"' in dump(dt):
        raise _Unobs("polars.Series (a nested Object column)")
    else:
        store = _arrow_store(s)
        store = mk("store.arrow", field=store["field"], array=_pl_categorical(dt, store["field"], store["array"]))
    return mk("pl.series", name=S.text(_str(s.name)), dtype=dt, store=store)


_describe = {"np.dtype": _np_dtype_raw, "pd.dtype": _pd_dtype_raw, "pl.dtype": _pl_dtype_raw}


# ------------------------------------------------------------------------------------------- exceptions
def _builtin_cls(c: type) -> bool:
    """`c` is the builtins module's own class of that name (identity, never a name match)."""
    import builtins

    return builtins.__dict__.get(type.__dict__["__name__"].__get__(c)) is c


# the BaseException fields the node records in entries of their own (Objects/exceptions.c BaseException_members /
# BaseException_getset); every OTHER member or getset of a builtin class is a field
_BASE_FIELDS = frozenset({"args", "__dict__", "__traceback__", "__cause__", "__context__", "__suppress_context__",
                          "__weakref__"})  # (a weak-reference slot is identity, not data)
_DESCRIPTORS = (type(OSError.__dict__["errno"]), type(BaseException.__dict__["args"]))  # member, getset
_TYPE_MADE = frozenset({"__dict__", "__weakref__"})  # getsets `type_new` adds (typeobject.c subtype_getsets_full)


def _lib_exc_type(e):
    """Library exception types whose content is NOT in `args` (it lives behind the library's own read-only
    properties): admitted by type IDENTITY and read through those properties."""
    try:
        import wasmtime
    except ImportError:
        return None
    return "wasmtime.Trap" if type(e) is wasmtime.Trap else None


def _trap_fields(e, W: _W) -> dict:
    code = e.trap_code
    return _any({"message": e.message, "trap_code": None if code is None else [code.name, code.value],
                 "frames": [[f.func_name, f.func_index, f.func_offset, f.module_offset] for f in e.frames]}, W)


LIB_EXC_FIELDS = {"wasmtime.Trap": _trap_fields}
HANDLE_ATTRS = {"wasmtime.Trap": ("_Managed__ptr",)}  # process-local pointers: recorded as handles, never as values


def _exc_message(e: BaseException, W: _W):
    """(message, reader): the message by the `__str__` the exception's type resolves to (the first class on its MRO
    whose own `__dict__` defines `__str__`), called only when that class is a builtin (its C `tp_str`:
    `BaseException_str`, `OSError_str`, `KeyError_str`, `SyntaxError_str`, `ImportError_str`, the Unicode errors',
    `BaseExceptionGroup_str`). A `__str__` defined in Python is never called (the observer runs no user code):
    the message is then None and the node's `str` is unobservable (fail closed)."""
    for c in _MRO(type(e)):
        f = _TYPE_DICT(c).get("__str__")
        if f is None:
            continue
        if not _builtin_cls(c) or c is object:
            return None, type_name(c)
        try:
            s = f(e)
            return (W.scrub(s) if W.scrub else s), type_name(c)
        except BaseException as e2:  # a field whose repr raises: the message is not observable
            return None, f"{type_name(c)} raised {type_name(type(e2))}"
    return None, "none"


_OBJCLASS = lambda d: d.__objclass__  # noqa: E731 -- the descriptor's defining class (`d_common.d_type`, read-only)
_PTR = struct.calcsize("P")
_HEAPTYPE = 1 << 9  # Py_TPFLAGS_HEAPTYPE
_BASE = type.__dict__["__base__"].__get__
_BASICSIZE = type.__dict__["__basicsize__"].__get__
_FLAGS = type.__dict__["__flags__"].__get__


def _slot_storage(c: type) -> int:
    """The number of member slots a heap exception class's own layout adds (`typeobject.c:type_new_descriptors`:
    the base's `tp_basicsize` plus one `PyObject *` per slot). An exception never adds a dict pointer (BaseException
    has its own, `BaseException_new`) and, on CPython 3.12+, its weak-reference slot is managed (outside
    `tp_basicsize`, `Py_TPFLAGS_MANAGED_WEAKREF`); an interpreter that laid one out inline would count one slot more
    than descriptors are found: the record is then unobservable (fail closed), never a merged one."""
    return (_BASICSIZE(c) - _BASICSIZE(_BASE(c))) // _PTR


def _exc_fields(e: BaseException, W: _W) -> list:
    """Every structured field stored outside `args` / `__dict__`: the member and getset descriptors in the own
    `__dict__` of EVERY class on the MRO, read through the descriptor (C code: no user code runs). For the builtin
    classes these are CPython's tables (OSError_members / OSError_getset, SyntaxError_members, ImportError_members,
    UnicodeError_members, AttributeError_members, NameError_members, StopIteration_members, SystemExit_members,
    BaseExceptionGroup_members); for a class defined in Python they are its `__slots__` (state that is in neither
    `args` nor `__dict__`). A getter that raises (an unset `characters_written`, an unassigned slot) is an
    `exc.unset` node; OSError's `winerror` (MS_WINDOWS only) is omitted when None, so the same error observes alike
    on Linux and Windows.

    A field's KEY is its storage identity, never a spelling (#642): `[<MRO position of the descriptor's
    __objclass__>, <the descriptor's own __name__>]` (CPython reads a member at its own `PyMemberDef` offset,
    `structmember.c:PyMember_GetOne`, and a getset through its own `PyGetSetDef`, `descrobject.c:getset_get`; the
    class-dict key it is found under plays no part; one member per slot name per defining class,
    `type_new_descriptors`). Each descriptor is recorded once (an alias under a second key is the same storage); one
    whose `__objclass__` is not on the MRO is not this instance's storage (`descr_check` refuses it); the
    `__dict__` / `__weakref__` getsets the type itself makes are skipped by the descriptor (its own name and kind),
    not by the key. A heap class whose layout holds more member slots than the descriptors found for it (one deleted
    or overwritten: its value is no longer reachable by name) makes the node unobservable (fail closed)."""
    mro = _MRO(type(e))
    pos = {id(c): i for i, c in enumerate(mro)}
    seen: set = set()
    found: dict = {}
    out: dict = {}
    for c in mro:
        if c is BaseException or c is object:
            continue
        for desc in _TYPE_DICT(c).values():
            if type(desc) not in _DESCRIPTORS or id(desc) in seen:
                continue
            seen.add(id(desc))
            oc = _OBJCLASS(desc)
            name = desc.__name__
            if id(oc) not in pos or oc is BaseException or oc is object:
                continue
            if type(desc) is _DESCRIPTORS[1] and name in _TYPE_MADE:  # (heap types: type_new / PyType_FromSpec)
                continue
            found[id(oc)] = found.get(id(oc), 0) + 1
            key = (pos[id(oc)], name)
            if key in out:  # (two descriptors of one storage identity: never made by CPython)
                _UNOBS.append(f"{type_name(type(e))} (two descriptors named {name!r} on {type_name(oc)})")
                continue
            try:
                v = desc.__get__(e)
            except BaseException as e2:
                out[key] = mk("exc.unset", type=S.text(type_name(type(e2))))
                continue
            if oc is OSError and name == "winerror" and v is None:
                continue
            out[key] = _any(v, W)
    for c in mro:
        if _FLAGS(c) & _HEAPTYPE and c is not BaseException and c is not object:
            want = _slot_storage(c)
            if found.get(id(c), 0) != want:
                _UNOBS.append(f"{type_name(type(e))} ({type_name(c)} stores {want} slot(s), "
                              f"{found.get(id(c), 0)} reachable through a descriptor)")
    return [[[k[0], S.text(k[1])], out[k]] for k in sorted(out)]


def _exc_node(e: BaseException, W: _W) -> dict:
    d = BaseException.__dict__["__dict__"].__get__(e)  # (BaseException's own slot: always a dict)
    lib = _lib_exc_type(e)
    handles = HANDLE_ATTRS.get(lib, ())
    # args and fields first: the message slots repr them (KeyError_str, OSError_str, ...), so the slot is called
    # only when every one of them is an admitted non-exception value (no user `__repr__` / `__str__` ever runs)
    mark, refs = len(_UNOBS), W.refs
    fields = _exc_fields(e, W)
    args = _enc(BaseException.__dict__["args"].__get__(e), W)
    if len(_UNOBS) > mark:
        _UNOBS.append(type_name(type(e)) + " (message not read: an argument or field is unobservable)")
        msg = mk("unobservable", type=S.text(_UNOBS[-1]))
    elif W.refs > refs:
        msg = mk("exc.nostr", why="an argument or field is an exception")
    else:
        text, reader = _exc_message(e, W)
        if text is None and lib is None:
            _UNOBS.append(f"{type_name(type(e))} (no builtin message slot: {reader})")
            msg = mk("unobservable", type=S.text(_UNOBS[-1]))
        else:
            msg = mk("exc.str", by=S.text(reader), text=S.text("" if text is None else text))
    flat = []
    for k, v in dict.items(d):
        flat += [_any(k, W), mk("handle", type=S.text(type_name(type(v)))) if type(k) is str and k in handles
                 else _any(v, W)]
    attrs = mk("py.dict", n=len(flat) // 2, items=[flat[i:i + 2] for i in range(0, len(flat), 2)])
    cause = BaseException.__dict__["__cause__"].__get__(e)
    ctx = BaseException.__dict__["__context__"].__get__(e)
    return mk("exc.node", type=S.text(type_name(type(e))), str=msg, args=args, n_fields=len(fields), fields=fields,
              attrs=attrs, library=LIB_EXC_FIELDS[lib](e, W) if lib else mk("py.none"),
              cause=mk("py.none") if cause is None else mk("exc.ref", i=W.ref(cause)),
              context=mk("py.none") if ctx is None else mk("exc.ref", i=W.ref(ctx)),
              suppress_context=bool(BaseException.__dict__["__suppress_context__"].__get__(e)))


def _exc_graph(e: BaseException, W: _W) -> dict:
    """The graph reachable from `e`: a worklist in discovery order (Lib/traceback.py's `_seen` set of ids and its
    queue, without its recursion); every link is a node number, so depth and cycles cost nothing."""
    outer = (W.graph, W.ids)
    W.graph, W.ids = [], {}
    try:
        W.ref(e)
        nodes = []
        while len(nodes) < len(W.graph):
            nodes.append(_exc_node(W.graph[len(nodes)], W))
        return mk("exc.graph", n=len(nodes), nodes=nodes)
    finally:
        W.graph, W.ids = outer


# ------------------------------------------------------------------------------------------- entry points
def observe(v: Any, scrub=None) -> dict:
    """The node of a value (a container, a scalar, an exception): the whole observation."""
    try:
        return _any(v, _W(scrub))
    except RecursionError:
        _UNOBS.append(type_name(type(v)) + " (nested too deeply)")
        return mk("unobservable", type=S.text(_UNOBS[-1]))


def exc_obs(e: BaseException, scrub=None) -> dict:
    """The `exc.graph` node of an exception (strings pass through `scrub`: the run's host roots)."""
    return _exc_graph(e, _W(scrub))


# ------------------------------------------------------------------------------------------- the inverse
def _kw(cls: type, params: dict) -> dict:
    """The constructor arguments among a description's parameters (a leading underscore is the attribute's
    spelling of the argument)."""
    sig = inspect.signature(cls.__init__).parameters
    return {k.lstrip("_"): v for k, v in params.items() if k.lstrip("_") in sig}


def _raw_array(dt: np.dtype, hexes: list, shape) -> np.ndarray:
    return np.frombuffer(bytes.fromhex("".join(hexes)), dtype=dt, count=len(hexes)).reshape(shape).copy()


def _rebuild_pd_array(o: dict):
    cls = _pd_array_classes()[S.untext(o["cls"])]
    dt, st = rebuild(o["dtype"]), o["store"]
    if st["k"] == "store.arrow":
        import pyarrow as pa

        ca = pa.chunked_array([pa.array(X.build(st["field"], st["array"]))])
        return cls(ca) if cls is pd.arrays.ArrowExtensionArray else cls(ca, dtype=dt)
    if st["k"] == "np.masked":
        ndt = rebuild(st["dtype"])
        mask = np.array([c == "0" for c in st["valid"]], dtype=bool)
        it, zero = iter(st["data"]), "00" * ndt.itemsize
        return cls(_raw_array(ndt, [zero if m else next(it) for m in mask], (st["n"],)), mask)
    nd = rebuild(st)
    if cls is pd.arrays.NumpyExtensionArray:
        return cls(nd)
    return cls._simple_new(nd, dtype=dt)


# A class whose constructor arguments are not its attributes (the admission self-check refuses the generic call):
# polars' Array holds the INNER dtype of its first dimension and that dimension's size, and is built from them.
_CTOR = {pl.Array: lambda p: pl.Array(p["inner"], p["size"])}


def _plain(arr):
    """What a pandas constructor is handed: the ndarray itself for a numpy-backed array."""
    return arr.to_numpy() if type(arr) is pd.arrays.NumpyExtensionArray and arr.dtype.numpy_dtype.kind != "V" \
        else arr._ndarray if type(arr) is pd.arrays.NumpyExtensionArray else arr


def _plain_dtype(arr):
    """The dtype a pandas constructor is told (so it infers nothing): the numpy dtype of a numpy-backed array."""
    dt = arr.dtype
    if type(arr) is not pd.arrays.NumpyExtensionArray:
        return dt
    return None if dt.numpy_dtype.kind == "V" else dt.numpy_dtype  # (pandas refuses a void dtype as an ARGUMENT)


def rebuild(o: dict):
    """The object a VALID node describes (the round trip's inverse), via the libraries' own constructors."""
    k = o["k"]
    if k == "py.none":
        return None
    if k in ("py.bool", "py.int"):
        return o["v"]
    if k == "py.float":
        return struct.unpack(">d", bytes.fromhex(o["bits"]))[0]
    if k == "py.complex":
        return complex(struct.unpack(">d", bytes.fromhex(o["re"]))[0], struct.unpack(">d", bytes.fromhex(o["im"]))[0])
    if k == "py.str":
        return S.untext(o["s"])
    if k == "py.bytes":
        return S.unhexlp(o["h"])
    if k == "py.bytearray":
        return bytearray(S.unhexlp(o["h"]))
    if k == "py.tuple":
        return tuple(rebuild(x) for x in o["items"])
    if k == "py.list":
        return [rebuild(x) for x in o["items"]]
    if k == "py.dict":
        return {rebuild(a): rebuild(b) for a, b in o["items"]}
    if k == "py.set":
        return {rebuild(x) for x in o["items"]}
    if k == "py.frozenset":
        return frozenset(rebuild(x) for x in o["items"])
    if k == "py.reduced":
        t = {type_name(c): c for c in _REDUCE}[S.untext(o["type"])]
        return t(*rebuild(o["args"]))
    if k == "pd.NA":
        return pd.NA
    if k == "pd.NaT":
        return pd.NaT
    if k == "pd.timestamp":
        ts = pd.Timestamp(np.array([o["value"]], dtype=np.int64).view(f"M8[{o['unit']}]")[0])
        tz = rebuild(o["tz"])
        if tz is not None:
            return ts.tz_localize("UTC").tz_convert(tz)
        return ts.replace(fold=1) if o["fold"] else ts
    if k == "pd.timedelta":
        return pd.Timedelta(np.array([o["value"]], dtype=np.int64).view(f"m8[{o['unit']}]")[0])
    if k == "np.dtype":
        d = np.dtype(S.untext(o["typestr"]), False, True)
        state, meta = (o["version"], o["byteorder"], None, None, None, o["elsize"], o["alignment"], o["flags"]), o["metadata"]
        if meta["k"] == "np.dtmeta":
            state += ((rebuild(meta["user"]), (S.untext(meta["unit"]).encode("ascii"), meta["num"], meta["den"],
                                               meta["events"])),)
        elif meta["k"] != "py.none":
            state += (rebuild(meta),)
        d.__setstate__(state)
        return d
    if k == "np.scalar":
        return _raw_array(rebuild(o["dtype"]), [o["data"]], (1,))[0]
    if k == "np.ndarray":
        dt = rebuild(o["dtype"])
        if dt.kind == "O":
            a = np.empty(len(o["data"]), dtype=object)
            for i, x in enumerate(o["data"]):
                a[i] = rebuild(x)
            return a.reshape(o["shape"])
        return _raw_array(dt, o["data"], o["shape"])
    if k == "arrow.field":
        import pyarrow as pa

        return pa.field(X.build_schema(o)).type
    if k == "pd.dtype":
        cls = {v: c for c, v in _pd_dtype_classes().items()}[S.untext(o["cls"])]
        return cls(**_kw(cls, {S.untext(n): rebuild(v) for n, v in o["params"]}))
    if k == "pd.array":
        return _rebuild_pd_array(o)
    if k == "pd.rangeindex":
        return pd.RangeIndex(o["start"], o["stop"], o["step"], name=rebuild(o["name"]))
    if k == "pd.index":
        cls = _pd_index_classes()[S.untext(o["cls"])]
        arr = _rebuild_pd_array(o["array"])
        ix = pd.Index(_plain(arr), dtype=_plain_dtype(arr), name=rebuild(o["name"]), copy=False)
        if type(ix) is not cls:
            raise ValueError(f"rebuild: the index rebuilt as {type_name(type(ix))}, not {S.untext(o['cls'])}")
        return ix
    if k == "pd.series":
        arr = _rebuild_pd_array(o["array"])
        return pd.Series(_plain(arr), index=rebuild(o["index"]), name=rebuild(o["name"]), dtype=_plain_dtype(arr),
                         copy=False)
    if k == "pd.frame":
        ix = rebuild(o["index"])
        arrs = [_rebuild_pd_array(c) for c in o["data"]]
        cols = [pd.Series(_plain(a), index=ix, dtype=_plain_dtype(a), copy=False) for a in arrs]
        df = pd.concat(cols, axis=1) if cols else pd.DataFrame(index=ix)
        df.columns = rebuild(o["columns"])
        return df
    if k == "pl.dtype":
        cls = _pl_dtype_classes()[S.untext(o["cls"])]
        params = {S.untext(n): rebuild(v) for n, v in o["params"]}
        return _CTOR[cls](params) if cls in _CTOR else cls(**_kw(cls, params))
    if k == "pl.field":
        return pl.Field(S.untext(o["name"]), rebuild(o["dtype"]))
    if k == "pl.categories":
        return pl.Categories(rebuild(o["name"]), rebuild(o["namespace"]), rebuild(o["physical"]))
    if k == "pl.series":
        name, dt, st = S.untext(o["name"]), rebuild(o["dtype"]), o["store"]
        if st["k"] == "pl.objects":
            return pl.Series(name, [rebuild(x) for x in st["items"]], dtype=dt)
        s = pl.Series(X.build(st["field"], st["array"]))
        return (s if s.dtype == dt else s.cast(dt)).alias(name)
    if k == "pl.frame":
        return pl.DataFrame([rebuild(c) for c in o["columns"]])
    raise ValueError(f"d1_canon.rebuild: no inverse for a {k} node")


_NO_INVERSE = ("exc.", "cell.", "handle", "unobservable", "pin", "manifest")


def _has_no_inverse(o) -> bool:
    if type(o) is dict:
        return str(o.get("k", "")).startswith(_NO_INVERSE) or any(_has_no_inverse(x) for x in o.values())
    return type(o) is list and any(_has_no_inverse(x) for x in o)


def rebuild_parts(o) -> int:
    """Rebuild every part of a VALID record that has an inverse; returns how many objects were built. A value node
    is rebuilt whole; a record with no inverse of its own (an exception graph, a cell, a pin) is searched for the
    value nodes it holds (arguments, attributes, a cell's result). Raises what `rebuild` raises: the record
    describes a state no object has."""
    if type(o) is list:
        return sum(rebuild_parts(x) for x in o)
    if type(o) is not dict:
        return 0
    if "k" in o and not _has_no_inverse(o):
        rebuild(o)
        return 1
    return sum(rebuild_parts(x) for x in o.values())


class Renormalized(Exception):
    """The inverse built an object, and that object's own record is another one."""


def roundtrip_parts(o) -> int:
    """`rebuild_parts`, and every rebuilt object must describe itself as the node it was built from (else
    `Renormalized`): the record is then a state an object HAS, not only one a constructor tolerates."""
    if type(o) is list:
        return sum(roundtrip_parts(x) for x in o)
    if type(o) is not dict:
        return 0
    if "k" in o and not _has_no_inverse(o):
        back = rebuild(o)
        mark = len(_UNOBS)
        again = observe(back)
        del _UNOBS[mark:]
        if dump(again) != dump(o):
            raise Renormalized(f"a {o['k']} node rebuilds to an object whose record differs")
        return 1
    return sum(roundtrip_parts(x) for x in o.values())


def selfcheck() -> dict:
    """The float policy's round-trip check over the NaN payloads (f64 and f32), the zero signs and subnormals."""
    from d1_data import NAN_PAYLOAD_BITS

    take_unobservable()  # (its own observations only)
    pats = NAN_PAYLOAD_BITS + [0x0000000000000000, 0x8000000000000000, 0x0000000000000001]
    arr = np.array(pats, dtype=np.uint64).view(np.float64)
    # (the stored bytes are little-endian: `runtime.byteorder` is an equal pin)
    ok = observe(arr)["data"] == [p.to_bytes(8, "little").hex() for p in pats]
    ok = ok and [observe(float(x))["bits"] for x in arr] == ["%016x" % p for p in pats]
    p32 = [0x7F800001, 0x7FC00001, 0xFFC00000, 0x80000000, 0x00000001]
    a32 = np.array(p32, dtype=np.uint32).view(np.float32)
    ok = ok and observe(a32)["data"] == [p.to_bytes(4, "little").hex() for p in p32]
    ok = ok and [observe(x)["data"] for x in a32] == [p.to_bytes(4, "little").hex() for p in p32]
    ok = ok and rebuild(observe(a32)).view(np.uint32).tolist() == p32
    ok = ok and take_unobservable() == []
    return {"policy": POLICY, "patterns": len(pats) + len(p32), "roundtrip_exact": bool(ok)}
