"""Arrow data read and built through the Arrow C Data Interface (ctypes over the PyCapsule protocol).

`read(obj)` -> `(arrow.field node, arrow.array node)` for any producer of `__arrow_c_stream__` (a polars Series, a
pyarrow ChunkedArray). The field node IS the producer's `ArrowSchema` tree (format string, name,
flags, metadata, children, dictionary): the type's complete description by the Arrow specification, with nothing
selected by hand. The array node is read from the `ArrowArray` buffers by LAYOUT (`d1_schema.layout`, the one
format table), each leaf as the raw bytes of its own width, validity and offsets applied at every level; what
sits under a null slot is not data and is not read. No library decodes a value on the way, so a producer-specific
type (polars' 128-bit integers) is a fixed-width leaf like any other.

`build(field, array)` is the inverse: an object exposing `__arrow_c_array__` over buffers built from the node,
which pyarrow and polars import with their own importers.

A format, flag or layout outside the table raises `d1_schema.Unsupported` (the writer records `unobservable`).
Shares no code with the engine's own C Data reader (an observer must not share its subject's reader).
"""
from __future__ import annotations

import ctypes as C
import threading

import d1_schema as S


class ArrowSchema(C.Structure):
    pass


class ArrowArray(C.Structure):
    pass


class ArrowArrayStream(C.Structure):
    pass


_SCHEMA_RELEASE = C.CFUNCTYPE(None, C.POINTER(ArrowSchema))
_ARRAY_RELEASE = C.CFUNCTYPE(None, C.POINTER(ArrowArray))
ArrowSchema._fields_ = [("format", C.c_char_p), ("name", C.c_char_p), ("metadata", C.c_void_p),
                        ("flags", C.c_int64), ("n_children", C.c_int64),
                        ("children", C.POINTER(C.POINTER(ArrowSchema))), ("dictionary", C.POINTER(ArrowSchema)),
                        ("release", _SCHEMA_RELEASE), ("private_data", C.c_void_p)]
ArrowArray._fields_ = [("length", C.c_int64), ("null_count", C.c_int64), ("offset", C.c_int64),
                       ("n_buffers", C.c_int64), ("n_children", C.c_int64), ("buffers", C.POINTER(C.c_void_p)),
                       ("children", C.POINTER(C.POINTER(ArrowArray))), ("dictionary", C.POINTER(ArrowArray)),
                       ("release", _ARRAY_RELEASE), ("private_data", C.c_void_p)]
ArrowArrayStream._fields_ = [
    ("get_schema", C.CFUNCTYPE(C.c_int, C.POINTER(ArrowArrayStream), C.POINTER(ArrowSchema))),
    ("get_next", C.CFUNCTYPE(C.c_int, C.POINTER(ArrowArrayStream), C.POINTER(ArrowArray))),
    ("get_last_error", C.c_void_p), ("release", C.c_void_p), ("private_data", C.c_void_p)]

_api = C.pythonapi
_api.PyCapsule_GetPointer.restype = C.c_void_p
_api.PyCapsule_GetPointer.argtypes = [C.py_object, C.c_char_p]
_CAPSULE_DTOR = C.CFUNCTYPE(None, C.c_void_p)
_api.PyCapsule_New.restype = C.py_object
_api.PyCapsule_New.argtypes = [C.c_void_p, C.c_char_p, _CAPSULE_DTOR]
_capsule_ptr_raw = C.PYFUNCTYPE(C.c_void_p, C.c_void_p, C.c_char_p)(("PyCapsule_GetPointer", C.pythonapi))


# ------------------------------------------------------------------------------------------- reader
def _metadata(addr: int | None):
    """The schema's key/value metadata: int32 count, then (int32 length, bytes) twice per pair."""
    if not addr:
        return S.make("py.none")
    def i32(p):
        return int.from_bytes(C.string_at(p, 4), "little", signed=True)
    n, p, out = i32(addr), addr + 4, []
    for _ in range(n):
        pair = []
        for _ in range(2):
            ln = i32(p)
            pair.append(S.hexlp(C.string_at(p + 4, ln)))
            p += 4 + ln
        out.append(pair)
    return S.make("arrow.metadata", n=len(out), items=out)


def field_node(s: ArrowSchema) -> dict:
    try:
        fmt = (s.format or b"").decode("utf-8")
    except UnicodeDecodeError:
        raise S.Unsupported("an arrow format string that is not UTF-8") from None
    S.layout(fmt)
    if s.flags & ~7:
        raise S.Unsupported(f"arrow schema flags {s.flags}")
    return S.make("arrow.field", format=S.text(fmt), name=S.hexlp(s.name or b""), flags=int(s.flags),
                  metadata=_metadata(s.metadata), n_children=int(s.n_children),
                  children=[field_node(s.children[i].contents) for i in range(s.n_children)],
                  dictionary=field_node(s.dictionary.contents) if s.dictionary else S.make("py.none"))


def _same_strings(pa, t, f: dict) -> bool:
    """`f` (read through the C strings) holds the producer's own names and zone at every depth: each child's name
    is the native field's name (`num_fields` / `field(i)`, every nested type), a dictionary's values are compared
    as its dictionary field, an extension type as its storage, and a timestamp's format carries the native zone
    (the only free text a format string of the C Data Interface carries)."""
    mro = type(t).__mro__
    if pa.BaseExtensionType in mro:
        t = t.storage_type
        mro = type(t).__mro__
    if pa.DictionaryType in mro:
        return f["dictionary"]["k"] == "arrow.field" and _same_strings(pa, t.value_type, f["dictionary"])
    if pa.TimestampType in mro and S.untext(f["format"])[4:] != (t.tz or ""):
        return False
    n = t.num_fields
    if n != len(f["children"]):
        return False
    for i in range(n):
        c = t.field(i)
        if S.unhexlp(f["children"][i]["name"]) != c.name.encode("utf-8") or not _same_strings(pa, c.type, f["children"][i]):
            return False
    return True


def _polars_strings(pl, v, out: list) -> None:
    """Every str a polars dtype parameter holds, recursively (struct field names, a zone, a time unit, an inner
    dtype's own, a Categories name / namespace): a superset of the strings polars' exporter writes as C strings.
    An Enum's categories are data (a buffer with offsets), not names. A parameter of any other kind is refused:
    it could hold a name the walk does not see."""
    t = type(v)
    if t is str:
        out.append(v)
    elif v is None or t in (int, bool, float) or t is type(pl.DataType) or t is pl.Series:
        return
    elif t in (list, tuple):
        for x in v:
            _polars_strings(pl, x, out)
    elif t is pl.Field:
        _polars_strings(pl, v.name, out)
        _polars_strings(pl, v.dtype, out)
    elif t is pl.Categories:
        _polars_strings(pl, v.name(), out)
        _polars_strings(pl, v.namespace(), out)
    elif pl.DataType in t.__mro__:
        for x in vars(v).values():
            _polars_strings(pl, x, out)
    else:
        raise S.Unsupported(f"a polars dtype parameter of type {t.__qualname__} (its names cannot be enumerated)")


def _exportable(obj) -> None:
    """Called BEFORE a producer's `__arrow_c_stream__` (`read`; `read_schema` is asked of pyarrow types only, and a
    polars Series has no `__arrow_c_schema__`). polars' exporter makes every name
    a C string with `CString::new(..).unwrap()` inside an `extern "C"` callback (polars-arrow `ffi/schema.rs`,
    `ffi/stream.rs:get_schema`): a NUL in a name panics there, and a panic cannot unwind out of `extern "C"`, so the
    process ABORTS (no Python exception exists to catch). A polars Series whose name or dtype holds a NUL is
    therefore refused here, before the native export is entered."""
    import sys

    pl = sys.modules.get("polars")
    if pl is None or type(obj) is not pl.Series:
        return
    names = []
    _polars_strings(pl, obj.name, names)
    _polars_strings(pl, obj.dtype, names)
    if any("\x00" in n for n in names):
        raise S.Unsupported("a polars column whose name or dtype holds a NUL (its exporter aborts on it)")


def _check_strings(obj, field: dict) -> None:
    """The schema's C strings (`format`, `name`) end at their first NUL (the C Data Interface gives no length for
    them), so a name or zone holding a NUL arrives cut. The field node is accepted only when its strings are the
    producer's own:
    - a pyarrow producer (a DataType, a ChunkedArray): compared with its own type tree (`_same_strings`);
    - a polars Series: a NUL in any of its names was refused before the export (`_exportable`);
    - any other producer has no description to compare with: refused."""
    import sys

    pa = sys.modules.get("pyarrow")
    pl = sys.modules.get("polars")
    t = type(obj)
    if pl is not None and t is pl.Series:
        return
    if pa is None or not (pa.DataType in t.__mro__ or t is pa.ChunkedArray):
        raise S.Unsupported("an arrow producer whose own schema cannot be compared")
    if not _same_strings(pa, obj if pa.DataType in t.__mro__ else obj.type, field):
        raise S.Unsupported("an arrow schema whose C strings are not the type's own (a NUL in a name or zone)")


def read_schema(obj) -> dict:
    """The field node of a C schema producer (a pyarrow DataType exports itself as an unnamed nullable field)."""
    cap = obj.__arrow_c_schema__()
    field = field_node(ArrowSchema.from_address(_api.PyCapsule_GetPointer(cap, b"arrow_schema")))
    _check_strings(obj, field)
    return field


def _ints(addr: int, count: int, width: int) -> list[int]:
    raw = C.string_at(addr, count * width)
    return [int.from_bytes(raw[i * width:(i + 1) * width], "little", signed=True) for i in range(count)]


def _array(s: ArrowSchema, a: ArrowArray, sel) -> dict:
    """The array node of the slots `sel` (logical positions of `a`, in order)."""
    fmt = s.format.decode("utf-8")
    kind, w = S.layout(fmt)
    off, total = a.offset, a.offset + a.length
    sel = list(sel)
    if any(not 0 <= i < a.length for i in sel):
        raise S.Unsupported("an arrow child shorter than its parent's offsets")

    def buf(i):
        return a.buffers[i] if i < a.n_buffers else None

    if kind == "null":
        valid = [False] * len(sel)
    elif buf(0):
        bm = C.string_at(buf(0), (total + 7) // 8)
        valid = [bool(bm[(off + i) >> 3] >> ((off + i) & 7) & 1) for i in sel]
    else:
        valid = [True] * len(sel)
    live = [i for i, ok in zip(sel, valid) if ok]
    data: list = []
    children: list = []
    dictionary = S.make("py.none")
    if live and kind in ("fixed", "bool", "varbin", "view", "list") and not buf(1):
        raise S.Unsupported("an arrow array without its data buffer")
    if kind == "fixed":
        raw = C.string_at(buf(1), total * w) if live else b""
        data = [raw[(off + i) * w:(off + i + 1) * w].hex() for i in live]
        if s.dictionary:
            d = a.dictionary.contents
            dictionary = _array(s.dictionary.contents, d, range(d.length))
    elif kind == "bool":
        bm = C.string_at(buf(1), (total + 7) // 8) if live else b""
        data = [bool(bm[(off + i) >> 3] >> ((off + i) & 7) & 1) for i in live]
    elif kind == "varbin":
        offs = _ints(buf(1), total + 1, w) if live else []
        data = [S.hexlp(C.string_at(buf(2) + offs[off + i], offs[off + i + 1] - offs[off + i])
                        if offs[off + i + 1] > offs[off + i] else b"") for i in live]
    elif kind == "view":
        views = C.string_at(buf(1), total * 16) if live else b""
        for i in live:
            v = views[(off + i) * 16:(off + i + 1) * 16]
            ln = int.from_bytes(v[:4], "little", signed=True)
            if ln <= 12:
                data.append(S.hexlp(v[4:4 + ln]))
            else:
                bi, bo = int.from_bytes(v[8:12], "little"), int.from_bytes(v[12:16], "little")
                data.append(S.hexlp(C.string_at(buf(2 + bi) + bo, ln)))
    elif kind == "list":
        offs = _ints(buf(1), total + 1, w) if live else []
        data = [offs[off + i + 1] - offs[off + i] for i in live]
        child_sel = [j for i in live for j in range(offs[off + i], offs[off + i + 1])]
        children = [_array(s.children[0].contents, a.children[0].contents, child_sel)]
    elif kind == "fsl":
        child_sel = [j for i in live for j in range((off + i) * w, (off + i + 1) * w)]
        children = [_array(s.children[0].contents, a.children[0].contents, child_sel)]
    elif kind == "struct":
        children = [_array(s.children[k].contents, a.children[k].contents, [off + i for i in live])
                    for k in range(s.n_children)]
    return S.make("arrow.array", n=len(sel), valid="".join("1" if ok else "0" for ok in valid), data=data,
                  children=children, dictionary=dictionary)


def empty(field: dict) -> dict:
    kind, _ = S.layout(S.untext(field["format"]))
    kids = field["children"] if kind in ("list", "fsl", "struct") else []
    return S.make("arrow.array", n=0, valid="", data=[], children=[empty(c) for c in kids],
                  dictionary=empty(field["dictionary"]) if field["dictionary"]["k"] != "py.none" else S.make("py.none"))


def _concat(a: dict, b: dict) -> dict:
    if S.dump(a["dictionary"]) != S.dump(b["dictionary"]):
        raise S.Unsupported("arrow chunks with different dictionaries")
    return S.make("arrow.array", n=a["n"] + b["n"], valid=a["valid"] + b["valid"], data=a["data"] + b["data"],
                  children=[_concat(x, y) for x, y in zip(a["children"], b["children"])], dictionary=a["dictionary"])


def read(obj) -> tuple[dict, dict]:
    """(field node, array node) of a C Data stream producer (a polars Series, a pyarrow ChunkedArray); every
    chunk, concatenated."""
    if not hasattr(type(obj), "__arrow_c_stream__"):
        raise S.Unsupported("not an Arrow C Data producer")
    _exportable(obj)
    cap = obj.__arrow_c_stream__()
    st = ArrowArrayStream.from_address(_api.PyCapsule_GetPointer(cap, b"arrow_array_stream"))
    s = ArrowSchema()
    if st.get_schema(C.byref(st), C.byref(s)) != 0:
        raise S.Unsupported("the arrow stream gave no schema")
    try:
        field = field_node(s)
        _check_strings(obj, field)
        out = None
        while True:
            a = ArrowArray()
            if st.get_next(C.byref(st), C.byref(a)) != 0:
                raise S.Unsupported("the arrow stream failed")
            if not a.release:
                break
            try:
                chunk = _array(s, a, range(a.length))
            finally:
                a.release(C.byref(a))
            out = chunk if out is None else _concat(out, chunk)
        return field, out if out is not None else empty(field)
    finally:
        if s.release:
            s.release(C.byref(s))


# ------------------------------------------------------------------------------------------- builder
_LOCK = threading.RLock()
_LIVE: dict[int, object] = {}     # private_data key -> the Python objects a released struct no longer needs
_STRUCTS: dict[int, object] = {}  # struct address -> the struct a capsule points to (until the capsule dies)
_NEXT = [1]


def _keep(objs) -> int:
    with _LOCK:
        k = _NEXT[0]
        _NEXT[0] += 1
        _LIVE[k] = objs
        return k


@_SCHEMA_RELEASE
def _schema_release(p):
    s = p.contents
    with _LOCK:
        _LIVE.pop(s.private_data or 0, None)
    s.release = _SCHEMA_RELEASE()


@_ARRAY_RELEASE
def _array_release(p):
    a = p.contents
    with _LOCK:
        _LIVE.pop(a.private_data or 0, None)
    a.release = _ARRAY_RELEASE()


def _dtor(name: bytes, cls: type):
    @_CAPSULE_DTOR
    def dtor(cap):
        ptr = _capsule_ptr_raw(cap, name)
        if ptr:
            s = cls.from_address(ptr)
            if s.release:  # never imported: release it here
                s.release(C.byref(s))
            with _LOCK:
                _STRUCTS.pop(ptr, None)
    return dtor


_schema_dtor = _dtor(b"arrow_schema", ArrowSchema)
_array_dtor = _dtor(b"arrow_array", ArrowArray)


def _raw(b: bytes):
    """A ctypes buffer holding `b` (never zero-sized: a data buffer pointer is non-NULL)."""
    return (C.c_char * max(len(b), 8)).from_buffer_copy(bytes(b).ljust(8, b"\0"))


def _c_schema(f: dict, keep: list) -> ArrowSchema:
    s = ArrowSchema()
    fmt = C.create_string_buffer(S.untext(f["format"]).encode("utf-8"))
    name = C.create_string_buffer(S.unhexlp(f["name"]))
    keep += [fmt, name, s]
    s.format, s.name, s.flags = C.cast(fmt, C.c_char_p), C.cast(name, C.c_char_p), f["flags"]
    if f["metadata"]["k"] != "py.none":
        blob = f["metadata"]["n"].to_bytes(4, "little")
        for pair in f["metadata"]["items"]:
            for x in pair:
                b = S.unhexlp(x)
                blob += len(b).to_bytes(4, "little") + b
        md = _raw(blob)
        keep.append(md)
        s.metadata = C.addressof(md)
    kids = [_c_schema(c, keep) for c in f["children"]]
    if kids:
        ptrs = (C.POINTER(ArrowSchema) * len(kids))(*[C.pointer(k) for k in kids])
        keep.append(ptrs)
        s.children = ptrs
    s.n_children = len(kids)
    if f["dictionary"]["k"] != "py.none":
        d = _c_schema(f["dictionary"], keep)
        s.dictionary = C.pointer(d)
    s.release = _schema_release
    return s


def _bitmap(bits) -> bytes:
    out = bytearray((len(bits) + 7) // 8)
    for i, b in enumerate(bits):
        if b:
            out[i >> 3] |= 1 << (i & 7)
    return bytes(out)


def _inflate(node: dict, mask: list[bool]) -> dict:
    """`node` (the rows under valid parent slots) spread over every parent slot: a null filler row elsewhere."""
    it = iter(node["valid"])
    return S.make("arrow.array", n=len(mask), valid="".join(next(it) if m else "0" for m in mask), data=node["data"],
                  children=node["children"], dictionary=node["dictionary"])


def _c_array(f: dict, node: dict, keep: list) -> ArrowArray:
    kind, w = S.layout(S.untext(f["format"]))
    n, valid = node["n"], [c == "1" for c in node["valid"]]
    nulls = valid.count(False)
    data = iter(node["data"])
    bufs: list = [] if kind == "null" else [_bitmap(valid) if nulls else None]
    kids: list[ArrowArray] = []
    if kind == "fixed":
        b = bytearray(n * w)
        for i, ok in enumerate(valid):
            if ok:
                b[i * w:(i + 1) * w] = bytes.fromhex(next(data))
        bufs.append(bytes(b))
    elif kind == "bool":
        bufs.append(_bitmap([next(data) if ok else False for ok in valid]))
    elif kind == "varbin":
        offs, blob = [0], bytearray()
        for ok in valid:
            if ok:
                blob += S.unhexlp(next(data))
            offs.append(len(blob))
        bufs += [b"".join(o.to_bytes(w, "little") for o in offs), bytes(blob)]
    elif kind == "view":
        views, blob = bytearray(), bytearray()
        for ok in valid:
            b = S.unhexlp(next(data)) if ok else b""
            if len(b) <= 12:
                views += len(b).to_bytes(4, "little") + b.ljust(12, b"\0")
            else:
                views += len(b).to_bytes(4, "little") + b[:4] + (0).to_bytes(4, "little") + len(blob).to_bytes(4, "little")
                blob += b
        bufs += [bytes(views), bytes(blob), len(blob).to_bytes(8, "little")]
    elif kind == "list":
        offs = [0]
        for ok in valid:
            offs.append(offs[-1] + (next(data) if ok else 0))
        bufs.append(b"".join(o.to_bytes(w, "little") for o in offs))
        kids = [_c_array(f["children"][0], node["children"][0], keep)]
    elif kind == "fsl":
        kids = [_c_array(f["children"][0], _inflate(node["children"][0], [ok for ok in valid for _ in range(w)]), keep)]
    elif kind == "struct":
        kids = [_c_array(cf, _inflate(c, valid), keep) for cf, c in zip(f["children"], node["children"])]
    a = ArrowArray()
    keep.append(a)
    a.length, a.null_count, a.offset = n, n if kind == "null" else nulls, 0
    cbufs = [None if b is None else _raw(b) for b in bufs]
    ptrs = (C.c_void_p * max(len(cbufs), 1))(*[None if c is None else C.addressof(c) for c in cbufs])
    keep += [cbufs, ptrs]
    a.n_buffers, a.buffers = len(cbufs), C.cast(ptrs, C.POINTER(C.c_void_p))
    if kids:
        kp = (C.POINTER(ArrowArray) * len(kids))(*[C.pointer(k) for k in kids])
        keep.append(kp)
        a.children = kp
    a.n_children = len(kids)
    if f["dictionary"]["k"] != "py.none":
        d = _c_array(f["dictionary"], node["dictionary"], keep)
        a.dictionary = C.pointer(d)
    a.release = _array_release
    return a


class Built:
    """A C Data producer over the buffers a (field, array) node pair describes."""

    def __init__(self, field: dict, array: dict):
        self.field, self.array = field, array

    def __arrow_c_schema__(self):
        keep: list = []
        s = _c_schema(self.field, keep)
        s.private_data = _keep(keep)
        with _LOCK:
            _STRUCTS[C.addressof(s)] = s
        return _api.PyCapsule_New(C.addressof(s), b"arrow_schema", _schema_dtor)

    def __arrow_c_array__(self, requested_schema=None):
        keep: list = []
        a = _c_array(self.field, self.array, keep)
        a.private_data = _keep(keep)
        with _LOCK:
            _STRUCTS[C.addressof(a)] = a
        return self.__arrow_c_schema__(), _api.PyCapsule_New(C.addressof(a), b"arrow_array", _array_dtor)


def build(field: dict, array: dict) -> Built:
    return Built(field, array)


def build_schema(field: dict) -> Built:
    """A C schema producer (`__arrow_c_schema__` only is used) for a field node."""
    return Built(field, empty(field))


def live() -> int:
    """Built buffers not yet released by their importer (test observability)."""
    with _LOCK:
        return len(_LIVE)
