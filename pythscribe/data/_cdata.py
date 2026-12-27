"""The Arrow C Data Interface, in pure-Python `ctypes` (spine requirements R-A2-1, decision D-4 (a)).

CONSUMER (`read_arrow`): reads any PyCapsule producer (`__arrow_c_stream__` first, then
`__arrow_c_array__`: polars, DuckDB, a pyarrow array the user already holds, pandas' pyarrow-backed
string columns) WITHOUT importing pyarrow. Ownership rules, all mandatory (R-A2-1):
  (i)   the consumer MOVES the struct out of the capsule (copies it, sets the capsule's `release`
        to NULL), so the capsule destructor cannot double-release;
  (ii)  every ArrowArray from `get_next` and every ArrowSchema is released EXACTLY ONCE on every
        path, exceptions included (`try/finally`);
  (iii) a released array (`release == NULL`) from `get_next` ends the stream;
  (iv)  fixed-width buffers are handed on as zero-copy `memoryview`s over the producer's memory,
        valid only inside the `sink` call: the one copy is the sink's write into linear memory.

PRODUCER (`ExportedArray`): the `__arrow_c_array__` side, for polars results (R-A2-9): polars
reads it through its PyCapsule constructor, so no pyarrow is needed on that path either.
"""
from __future__ import annotations

import ctypes as C
import struct
from typing import Any, Callable

from . import layout as L
from ._normalize import (LayoutError, NormalizedColumn, check_utf8, dict_indices_to_i32, null_count_of,
                         rebase_bitmap, rebase_offsets, views_to_utf8)


# ------------------------------------------------------------------- the ABI types and the producer's callback code
# Who owns them. An exported struct and a capsule hold the C ADDRESS of a ctypes callback, a reference CPython cannot
# see, and either can outlive this module: a consumer keeps a moved struct, the module is reloaded or removed from
# `sys.modules`, or interpreter teardown frees the capsule after this module's namespace (and after `sys`'s,
# `Python/pylifecycle.c:finalize_modules`). So the callbacks are this module's C code in all but name, and they get
# the lifetime CPython gives an extension module's code: ONE copy per interpreter, never freed. The ABI types go with
# them (ctypes keeps every `CFUNCTYPE` prototype in a process-wide cache keyed by its argument types, so per-execution
# struct types would be kept by ctypes itself). `_producer` builds all of it once, by calling `_abi_code` with fresh
# globals (its functions read no module global, so module teardown cannot pull anything from under them), and every
# later execution of this module finds the same copy under `_PRODUCER_KEY` in `sys`. Nothing an export holds reaches
# a module execution: a reload or an unload leaves the retired namespace to the collector, while exports made before
# it are released by the same code and counted in the same registries. The same holds for every other C pointer an
# export holds into Python-owned memory: the capsule's name (below), its struct (`structs`), the struct's strings and
# buffers (`live`).
_PRODUCER_KEY = "_pythscribe_cdata_producer_v1"  # bump when anything `_abi_code` returns changes meaning
_SCHEMA_NAME, _ARRAY_NAME, _STREAM_NAME = b"arrow_schema", b"arrow_array", b"arrow_array_stream"


def _abi_code(C, count, module, schema_name, array_name):
    """The Arrow C Data Interface types, the producer's registries and its four callbacks. Run with fresh globals
    holding only `__builtins__` (`_producer`): every name below is a parameter or a local."""
    meta = C.Structure.__class__

    def struct_type(name):
        return meta(name, (C.Structure,), {"__module__": module, "__qualname__": name})
    ArrowSchema, ArrowArray, ArrowArrayStream = (struct_type("ArrowSchema"), struct_type("ArrowArray"),
                                                 struct_type("ArrowArrayStream"))
    P, fn = C.POINTER, C.CFUNCTYPE
    abi = {"ArrowSchema": ArrowSchema, "ArrowArray": ArrowArray, "ArrowArrayStream": ArrowArrayStream,
           "SCHEMA_RELEASE": fn(None, P(ArrowSchema)), "ARRAY_RELEASE": fn(None, P(ArrowArray)),
           "STREAM_GET_SCHEMA": fn(C.c_int, P(ArrowArrayStream), P(ArrowSchema)),
           "STREAM_GET_NEXT": fn(C.c_int, P(ArrowArrayStream), P(ArrowArray)),
           "STREAM_GET_LAST_ERROR": fn(C.c_char_p, P(ArrowArrayStream)),
           "STREAM_RELEASE": fn(None, P(ArrowArrayStream)), "CAPSULE_DESTRUCTOR": fn(None, C.c_void_p)}
    ArrowSchema._fields_ = [("format", C.c_char_p), ("name", C.c_char_p), ("metadata", C.c_char_p),
                            ("flags", C.c_int64), ("n_children", C.c_int64),
                            ("children", P(P(ArrowSchema))), ("dictionary", P(ArrowSchema)),
                            ("release", abi["SCHEMA_RELEASE"]), ("private_data", C.c_void_p)]
    ArrowArray._fields_ = [("length", C.c_int64), ("null_count", C.c_int64), ("offset", C.c_int64),
                           ("n_buffers", C.c_int64), ("n_children", C.c_int64), ("buffers", P(C.c_void_p)),
                           ("children", P(P(ArrowArray))), ("dictionary", P(ArrowArray)),
                           ("release", abi["ARRAY_RELEASE"]), ("private_data", C.c_void_p)]
    ArrowArrayStream._fields_ = [("get_schema", abi["STREAM_GET_SCHEMA"]), ("get_next", abi["STREAM_GET_NEXT"]),
                                 ("get_last_error", abi["STREAM_GET_LAST_ERROR"]),
                                 ("release", abi["STREAM_RELEASE"]), ("private_data", C.c_void_p)]

    live = {}  # private_data id -> the ctypes objects one exported struct keeps alive (its buffers, its strings)
    structs = {}  # struct address -> the struct a live capsule points to (its destructor reads it)

    def release_callback(proto, drop=live.pop):
        """The producer side of rule (ii) for one struct kind: mark the struct released FIRST (a repeated or
        re-entrant call finds `release == NULL`), then drop what it kept alive. One `dict.pop`: no lock."""
        null = proto()

        @proto
        def release(p):
            s = p.contents
            k = s.private_data or 0
            s.release = null
            drop(k, None)
        return release

    ptr_of = C.PYFUNCTYPE(C.c_void_p, C.c_void_p, C.c_char_p)(("PyCapsule_GetPointer", C.pythonapi))

    def capsule_destructor(name, cls, byref=C.byref, drop=structs.pop):
        @abi["CAPSULE_DESTRUCTOR"]
        def dtor(cap):
            # only ever attached to a capsule of this name, so the pointer is valid (a NULL would come with an error
            # set, which the PYFUNCTYPE prototype raises)
            ptr = ptr_of(cap, name)
            s = cls.from_address(ptr)
            if s.release:  # never consumed (or the consumer did not move it): release it here
                s.release(byref(s))
            drop(ptr, None)
        return dtor

    abi["live"], abi["structs"], abi["next_id"] = live, structs, count(1).__next__  # ids thread-safe without a lock
    # a capsule keeps its NAME as a bare `char *` (`PyCapsule_New`: "the string must outlive the capsule"), so the
    # names every capsule is made with are this copy's too, not a module execution's constants
    abi["schema_name"], abi["array_name"] = schema_name, array_name
    abi["schema_release"] = release_callback(abi["SCHEMA_RELEASE"])
    abi["array_release"] = release_callback(abi["ARRAY_RELEASE"])
    abi["schema_capsule_dtor"] = capsule_destructor(schema_name, ArrowSchema)
    abi["array_capsule_dtor"] = capsule_destructor(array_name, ArrowArray)
    return abi


def _producer() -> dict:
    """This interpreter's one copy of `_abi_code`'s result (built by the first execution of this module, found by
    every later one)."""
    import builtins
    import itertools
    import sys
    import types

    found = sys.__dict__.get(_PRODUCER_KEY)
    if found is not None:
        return found
    # a fresh globals dict holding only the interpreter's builtins (process-wide already): no module namespace
    build = types.FunctionType(_abi_code.__code__, {"__builtins__": builtins.__dict__}, "_abi_code")
    made = build(C, itertools.count, __name__, _SCHEMA_NAME, _ARRAY_NAME)
    won = sys.__dict__.setdefault(_PRODUCER_KEY, made)  # one atomic step: concurrent first imports agree on one copy
    if won is made:
        # one extra reference, once per interpreter: the copy outlives `sys`'s own reference, which teardown clears
        # before its last collection (and that collection can still free a capsule)
        C.PYFUNCTYPE(None, C.py_object)(("Py_IncRef", C.pythonapi))(made)
    return won


_ABI = _producer()
_SCHEMA_NAME, _ARRAY_NAME = _ABI["schema_name"], _ABI["array_name"]
ArrowSchema, ArrowArray, ArrowArrayStream = _ABI["ArrowSchema"], _ABI["ArrowArray"], _ABI["ArrowArrayStream"]
SCHEMA_RELEASE, ARRAY_RELEASE, STREAM_RELEASE = _ABI["SCHEMA_RELEASE"], _ABI["ARRAY_RELEASE"], _ABI["STREAM_RELEASE"]
STREAM_GET_SCHEMA, STREAM_GET_NEXT = _ABI["STREAM_GET_SCHEMA"], _ABI["STREAM_GET_NEXT"]
STREAM_GET_LAST_ERROR, CAPSULE_DESTRUCTOR = _ABI["STREAM_GET_LAST_ERROR"], _ABI["CAPSULE_DESTRUCTOR"]

ARROW_FLAG_NULLABLE = 2

_api = C.pythonapi
_api.PyCapsule_GetPointer.restype = C.c_void_p
_api.PyCapsule_GetPointer.argtypes = [C.py_object, C.c_char_p]
_api.PyCapsule_IsValid.restype = C.c_int
_api.PyCapsule_IsValid.argtypes = [C.py_object, C.c_char_p]
_api.PyCapsule_New.restype = C.py_object
_api.PyCapsule_New.argtypes = [C.c_void_p, C.c_char_p, CAPSULE_DESTRUCTOR]
_capsule_ptr_raw = C.PYFUNCTYPE(C.c_void_p, C.c_void_p, C.c_char_p)(("PyCapsule_GetPointer", C.pythonapi))


class ArrowImportError(LayoutError):
    pass


def _move_out(capsule: Any, name: bytes, cls: type) -> Any:
    """(i) copy the struct out of the capsule and set the capsule's `release` to NULL."""
    if not _api.PyCapsule_IsValid(capsule, name):
        raise ArrowImportError(f"not a {name.decode()!r} PyCapsule")
    ptr = _api.PyCapsule_GetPointer(capsule, name)
    src = cls.from_address(ptr)
    if not src.release:
        raise ArrowImportError(f"the {name.decode()} in the capsule is already released")
    dst = cls()
    C.memmove(C.addressof(dst), ptr, C.sizeof(cls))
    C.c_void_p.from_address(ptr + cls.release.offset).value = None  # the capsule's copy: release = NULL
    return dst


def _release(s: Any) -> None:
    """(ii) release a moved struct once; a released struct (release == NULL) is left alone."""
    if s.release:
        s.release(C.byref(s))


# ------------------------------------------------------------------------------------------ format
_FIXED = {b"c": L.INT8, b"s": L.INT16, b"i": L.INT32, b"l": L.INT64, b"C": L.UINT8, b"S": L.UINT16,
          b"I": L.UINT32, b"L": L.UINT64, b"f": L.FLOAT32, b"g": L.FLOAT64}
_WIDTH = {L.INT8: 1, L.INT16: 2, L.INT32: 4, L.INT64: 8, L.UINT8: 1, L.UINT16: 2, L.UINT32: 4, L.UINT64: 8,
          L.FLOAT32: 4, L.FLOAT64: 8, L.TIMESTAMP: 8}
_TS_UNIT = {b"tss": 0, b"tsm": 1, b"tsu": 2, b"tsn": 3}
_STRING_FORMATS = (b"u", b"U", b"vu")


class Unsupported(Exception):
    """The Arrow type is outside R-A2-3's admission table; the caller refuses it naming the column."""

    def __init__(self, fmt: str):
        super().__init__(fmt)
        self.format = fmt


def arrow_type_name(fmt: bytes) -> str:
    return {b"u": "utf8", b"U": "large_utf8", b"vu": "utf8_view", b"b": "bool", b"e": "float16",
            b"n": "null"}.get(fmt, fmt.decode(errors="replace"))


def _is_timestamp(fmt: bytes) -> bool:
    return fmt[:3] in _TS_UNIT and fmt[3:4] == b":"


def _admitted_format(fmt: bytes) -> bool:
    """The non-dictionary formats `_column` reads. The format is dispatched on FIRST: a format outside
    this set (e.g. `n`, Arrow `null`, which has 0 buffers) is `Unsupported`, never a buffer-level
    LayoutError raised before the type was looked at (fable review SF1)."""
    return fmt in _FIXED or fmt == b"b" or fmt in _STRING_FORMATS or _is_timestamp(fmt)


def _buf(arr: ArrowArray, i: int) -> int:
    if i >= arr.n_buffers:
        raise LayoutError(f"array has {arr.n_buffers} buffers, wanted #{i}")
    return arr.buffers[i] or 0


def _view(addr: int, n: int) -> memoryview:
    if n == 0:
        return memoryview(b"")
    if not addr:
        raise LayoutError("a non-empty buffer is NULL")
    return memoryview((C.c_char * n).from_address(addr)).cast("B")


def _validity(arr: ArrowArray, n: int, off: int) -> tuple[bytes | None, int]:
    addr = _buf(arr, 0)
    if not addr or n == 0:
        return None, 0
    bm = rebase_bitmap(_view(addr, (off + n + 7) // 8), off, n)
    nc = null_count_of(bm, n, -1 if arr.null_count < 0 or off else arr.null_count)
    return (bm if nc else None), nc


def _column(schema: ArrowSchema, arr: ArrowArray, name: Any, missing_kind: int, *,
            parent: tuple[int, int] | None = None) -> NormalizedColumn:
    """One Arrow array as a wire column. `parent` = (length, offset) of the STRUCT array this array is a child of:
    a struct's offset and length are its children's logical ones (Arrow columnar format, "Struct Layout": child
    slot `i` of row `r` is at `child.offset + parent.offset + r`), so a child is read over the parent's rows."""
    fmt = schema.format or b""
    n, off = int(arr.length), int(arr.offset)
    if parent is not None:
        pn, poff = parent
        if n < poff + pn:
            raise LayoutError(f"struct child of length {n} is shorter than its parent's offset {poff} + length {pn}")
        if _child_offset_dropped():
            poff = 0  # the paired control: the child read from its own offset only (a sliced Series misreads)
        n, off = pn, off + poff
    if schema.dictionary:
        idx_fmt = {b"c": "b", b"s": "h", b"i": "i", b"l": "q", b"C": "B", b"S": "H", b"I": "I", b"L": "Q"}.get(fmt)
        if idx_fmt is None or not arr.dictionary:
            raise Unsupported(f"dictionary<{arrow_type_name(fmt)}>")
        dfmt = schema.dictionary.contents.format or b""
        if dfmt not in _STRING_FORMATS and dfmt not in _FIXED and dfmt != b"b":
            raise Unsupported(f"dictionary<{arrow_type_name(dfmt)}>")
        width = struct.calcsize("<" + idx_fmt)
        validity, nc = _validity(arr, n, off)
        data = dict_indices_to_i32(_view(_buf(arr, 1), (off + n) * width), idx_fmt, off, n)
        values = _column(schema.dictionary.contents, arr.dictionary.contents, name, missing_kind)
        return NormalizedColumn(name, L.DICT, missing_kind, n, nc, data, validity, None, values,
                                source_dtype=f"dictionary<{arrow_type_name(dfmt)}>")
    if not _admitted_format(fmt):
        raise Unsupported(arrow_type_name(fmt))
    validity, nc = _validity(arr, n, off)
    if fmt in _FIXED:
        tag = _FIXED[fmt]
        w = _WIDTH[tag]
        data = _view(_buf(arr, 1), (off + n) * w)[off * w:(off + n) * w]
        return NormalizedColumn(name, tag, missing_kind, n, nc, data, validity, source_dtype=arrow_type_name(fmt))
    if fmt == b"b":
        data = rebase_bitmap(_view(_buf(arr, 1), (off + n + 7) // 8), off, n)
        return NormalizedColumn(name, L.BOOL, missing_kind, n, nc, data, validity, source_dtype="bool")
    if _is_timestamp(fmt):
        tz = fmt[4:]
        data = _view(_buf(arr, 1), (off + n) * 8)[off * 8:(off + n) * 8]
        aux = _TS_UNIT[fmt[:3]] | (0x100 if tz else 0)
        col = NormalizedColumn(name, L.TIMESTAMP, missing_kind, n, nc, data, validity, aux=aux,
                               source_dtype=f"timestamp[{fmt[2:3].decode()}{', ' + tz.decode() if tz else ''}]")
        col.extra["tz"] = tz.decode() if tz else None
        return col
    if fmt in (b"u", b"U"):
        w = 4 if fmt == b"u" else 8
        offsets, start, end = rebase_offsets(_view(_buf(arr, 1), (off + n + 1) * w), w, off, n)
        data = _view(_buf(arr, 2), end)[start:end]
        check_utf8(data, offsets, n, validity)
        return NormalizedColumn(name, L.UTF8, missing_kind, n, nc, data, validity, offsets, source_dtype=arrow_type_name(fmt))
    if fmt == b"vu":
        nvar = int(arr.n_buffers) - 3
        if nvar < 0:
            raise LayoutError("utf8_view array without its variadic-sizes buffer")
        sizes = struct.unpack(f"<{nvar}q", bytes(_view(_buf(arr, 2 + nvar), 8 * nvar))) if nvar else ()
        variadic = [_view(_buf(arr, 2 + k), sizes[k]) for k in range(nvar)]
        offsets, data = views_to_utf8(_view(_buf(arr, 1), (off + n) * 16), variadic, off, n, validity)
        check_utf8(data, offsets, n, validity)
        return NormalizedColumn(name, L.UTF8, missing_kind, n, nc, data, validity, offsets, source_dtype="utf8_view")
    raise AssertionError(f"_admitted_format admitted {fmt!r} but no branch reads it")  # pragma: no cover


# ---------------------------------------------------------------------------------------- consumer
def read_arrow(obj: Any, name: Any, sink: Callable[[NormalizedColumn], Any], *, missing_kind: int = L.AS_NONE) -> list:
    """Read every chunk of a PyCapsule producer; `sink(col)` is called per chunk while the chunk's
    buffers are alive (iv), and its results are returned in order. Every moved struct is released
    exactly once, whatever `sink` or the reader raises."""
    out: list = []
    _read_raw(obj, lambda schema, arr: out.append(sink(_column(schema, arr, name, missing_kind))))
    return out


def _child_offset_dropped() -> bool:
    from ..runtime import status as _status

    return _status._fault() == "struct_child_offset_dropped"


STRUCT_FORMAT = b"+s"


class StructShape(Exception):
    """A struct read's schema-level answer that is not a buffer fault: the array is not a struct (`kind`
    `not-struct`), a requested field is absent (`absent`), names more than one child (`duplicate`) or has an Arrow
    type `_column` does not read (`unsupported`, `detail` the type). The caller turns it into its refusal, naming
    `field`."""

    def __init__(self, kind: str, field: Any = None, detail: str = ""):
        super().__init__(f"{kind}: {field!r} {detail}".strip())
        self.kind, self.field, self.detail = kind, field, detail


def _child_index(schema: ArrowSchema) -> dict[str, list[int]]:
    """The struct's child positions by field name (the UTF-8 `name` of each child schema), in schema order."""
    out: dict[str, list[int]] = {}
    for i in range(int(schema.n_children)):
        raw = schema.children[i].contents.name
        nm = raw.decode("utf-8") if raw is not None else ""
        out.setdefault(nm, []).append(i)
    return out


def read_struct(obj: Any, keys: list, *, missing_kind: int = L.AS_NONE) -> tuple[list[list[NormalizedColumn]], list[int]]:
    """The children named `keys` of a PyCapsule producer's STRUCT array, chunk by chunk: per chunk, one materialised
    wire column per key (read by `_column` over the struct's own rows: the parent offset applied) and the chunk's
    OUTER null count (the struct's own validity). Only the named children are read. Raises `StructShape` for a
    non-struct array, an absent or a duplicate field, or a child type `_column` does not read (`unsupported`);
    every moved struct is released exactly once."""
    chunks: list[list[NormalizedColumn]] = []
    outer: list[int] = []

    def sink(schema: ArrowSchema, arr: ArrowArray) -> None:
        if (schema.format or b"") != STRUCT_FORMAT or schema.dictionary:
            raise StructShape("not-struct", None, arrow_type_name(schema.format or b""))
        if int(arr.n_children) != int(schema.n_children):
            raise LayoutError(f"struct array has {arr.n_children} children, its schema {schema.n_children}")
        index = _child_index(schema)
        n, off = int(arr.length), int(arr.offset)
        cols = []
        for k in keys:
            at = index.get(k, []) if type(k) is str else []
            if not at:
                raise StructShape("absent", k)
            if len(at) > 1:
                raise StructShape("duplicate", k, f"names {len(at)} children")
            i = at[0]
            try:
                col = _column(schema.children[i].contents, arr.children[i].contents, k, missing_kind, parent=(n, off))
            except Unsupported as e:
                raise StructShape("unsupported", k, e.format) from None
            cols.append(materialize(col))
        _, nc = _validity(arr, n, off)
        chunks.append(cols)
        outer.append(nc)

    _read_raw(obj, sink)
    return chunks, outer


def _read_raw(obj: Any, sink: Callable[[ArrowSchema, ArrowArray], Any]) -> None:
    """`read_arrow`'s stream / array walk with the raw (schema, array) pair handed to `sink` while it is alive."""
    if hasattr(obj, "__arrow_c_stream__"):
        stream = _move_out(obj.__arrow_c_stream__(), _STREAM_NAME, ArrowArrayStream)
        try:
            schema = ArrowSchema()
            rc = stream.get_schema(C.byref(stream), C.byref(schema))
            if rc != 0:
                raise ArrowImportError(f"get_schema failed ({rc}): {_last_error(stream)}")
            try:
                while True:
                    arr = ArrowArray()
                    rc = stream.get_next(C.byref(stream), C.byref(arr))
                    if rc != 0:
                        _release(arr)
                        raise ArrowImportError(f"get_next failed ({rc}): {_last_error(stream)}")
                    if not arr.release:  # (iii) end of stream
                        return
                    try:
                        sink(schema, arr)
                    finally:
                        _release(arr)
            finally:
                _release(schema)
        finally:
            _release(stream)
    if hasattr(obj, "__arrow_c_array__"):
        sc, ac = obj.__arrow_c_array__()
        schema = _move_out(sc, _SCHEMA_NAME, ArrowSchema)
        try:
            arr = _move_out(ac, _ARRAY_NAME, ArrowArray)
            try:
                sink(schema, arr)
                return
            finally:
                _release(arr)
        finally:
            _release(schema)
    raise ArrowImportError(f"{type(obj).__name__} implements neither __arrow_c_stream__ nor __arrow_c_array__")


def _last_error(stream: ArrowArrayStream) -> str:
    try:
        e = stream.get_last_error(C.byref(stream)) if stream.get_last_error else None
        return e.decode(errors="replace") if e else "(no message)"
    except Exception:
        return "(no message)"


def materialize(col: NormalizedColumn) -> NormalizedColumn:
    """A sink that copies every view of PRODUCER memory to `bytes` so the column outlives the producer's chunk. A view
    of a buffer this reader built (`views_to_utf8`) already outlives it, and copying it would hold the column twice."""
    if not (isinstance(col.data, memoryview) and isinstance(col.data.obj, bytearray)):
        col.data = bytes(col.data)
    if col.dictionary is not None:
        materialize(col.dictionary)
    return col


# ---------------------------------------------------------------------------------------- producer
# Every path that frees an exported struct reaches the two release callbacks below: a consumer's `release` call,
# the capsule destructor run by refcount, the same destructor run by the cyclic GC (which CPython starts at any
# eval-breaker check, on whichever thread, in the middle of whatever that thread was doing), the destructor run
# during interpreter teardown, and the clean-up of an export that failed part-way. So the producer holds NO lock and
# each state change is ONE atomic operation on a builtin (`dict.__setitem__`, `dict.pop`), the pattern CPython
# itself uses for state that the GC can touch asynchronously (`weakref`'s removal callback). A lock here would be
# taken again by a finaliser running inside its own critical section on the same thread. The registries, the id
# source and the callbacks are this interpreter's one copy (`_producer`, at the top of this module), shared by every
# execution of it.
_LIVE, _CAPSULE_STRUCTS, _next_id = _ABI["live"], _ABI["structs"], _ABI["next_id"]
_schema_release, _array_release = _ABI["schema_release"], _ABI["array_release"]
_schema_capsule_dtor, _array_capsule_dtor = _ABI["schema_capsule_dtor"], _ABI["array_capsule_dtor"]


_FORMAT_OF = {L.BOOL: b"b", L.INT64: b"l", L.FLOAT64: b"g", L.UTF8: b"u"}


class ExportedArray:
    """A result column exported through `__arrow_c_array__` (BOOL / INT64 / FLOAT64 / UTF8, with an
    optional validity bitmap). The buffers are copied once into ctypes memory the export owns."""

    def __init__(self, type_tag: int, length: int, data: bytes, validity: bytes | None = None,
                 offsets: bytes | None = None, name: str = ""):
        if type_tag not in _FORMAT_OF:
            raise ValueError(f"cannot export type tag {type_tag}")
        if (type_tag == L.UTF8) != (offsets is not None):
            raise ValueError("UTF8 needs offsets; other types must not have them")
        self.type_tag, self.length, self.data, self.validity, self.offsets, self.name = (
            type_tag, length, data, validity, offsets, name)

    def __arrow_c_array__(self, requested_schema: Any = None) -> tuple:
        # Build: every allocation that can fail happens here, before any shared state changes.
        fmt = C.create_string_buffer(_FORMAT_OF[self.type_tag])
        nm = C.create_string_buffer(self.name.encode())
        bufs = [self.validity, self.offsets, self.data] if self.offsets is not None else [self.validity, self.data]
        cbufs = [C.create_string_buffer(b, len(b)) if b else None for b in bufs]
        ptrs = (C.c_void_p * len(bufs))(*[C.addressof(c) if c is not None else None for c in cbufs])
        if self.offsets is not None and cbufs[2] is None:  # a zero-length data buffer is still non-NULL
            cbufs[2] = C.create_string_buffer(1)
            ptrs[2] = C.addressof(cbufs[2])
        schema = ArrowSchema()
        schema.format, schema.name = C.cast(fmt, C.c_char_p), C.cast(nm, C.c_char_p)
        schema.flags = ARROW_FLAG_NULLABLE
        arr = ArrowArray()
        arr.length = self.length
        arr.null_count = null_count_of(self.validity, self.length, -1)
        arr.offset, arr.n_buffers, arr.n_children = 0, len(bufs), 0
        arr.buffers = C.cast(ptrs, C.POINTER(C.c_void_p))
        schema.private_data, arr.private_data = _next_id(), _next_id()
        schema.release, arr.release = _schema_release, _array_release
        sa, aa = C.addressof(schema), C.addressof(arr)
        # Publish: from the first registration on, any failure (a refused capsule, an asynchronous exception) is
        # undone through the release callbacks themselves, so nothing stays registered for a struct never handed out.
        sc = ac = None
        try:
            _LIVE[schema.private_data] = (fmt, nm)
            _LIVE[arr.private_data] = (cbufs, ptrs)
            _CAPSULE_STRUCTS[sa] = schema
            _CAPSULE_STRUCTS[aa] = arr
            sc = _api.PyCapsule_New(sa, _SCHEMA_NAME, _schema_capsule_dtor)
            ac = _api.PyCapsule_New(aa, _ARRAY_NAME, _array_capsule_dtor)
        except BaseException:
            sc = ac = None  # a capsule already made releases its struct in its destructor, now
            _release(schema)  # a struct no capsule owns is released here (a released one is left alone)
            _release(arr)
            _CAPSULE_STRUCTS.pop(sa, None)
            _CAPSULE_STRUCTS.pop(aa, None)
            raise
        return sc, ac


def live_exports() -> int:
    """Test observability: exported structs not yet released (0 once every consumer released)."""
    return len(_LIVE)
