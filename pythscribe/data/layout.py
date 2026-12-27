"""`pyths-0.2.10-arrow-batch-v1`: the kernel ABI in linear memory (spine requirements R-A2-6) [1WD].

The host-side WRITER and the pure-Python REFERENCE READER of the batch layout, plus the 96-byte
OutRecord (r10, XU-2 S4). The layout is declared once in `crates/pyths_codegen_wasm/src/abi.rs`
(spine plan M3.2 adds it there); this module is its mirror, bound by the full-tuple drift gate
`layout_constants()` / `abi_rs_constants()` (tests/pythscribe/data_engine/test_layout_abi_drift.py).

All integers are little-endian. A "ptr" is a u32 offset into memory 0, and 0 means absent. Every
descriptor and every buffer starts 8-aligned.
"""
from __future__ import annotations

import re
import struct
from array import array
from dataclasses import dataclass
from typing import Any, Sequence

from ._normalize import NormalizedColumn, bit_is_set

ARROW_LAYOUT_VERSION = "pyths-0.2.10-arrow-batch-v1"
ALIGN = 8

# InBatch
IN_MAGIC = 0x31425850  # "PXB1"
IN_HEADER_SIZE = 16
IN_MAGIC_OFF, IN_N_ROWS, IN_N_COLS, IN_N_ARGS = 0, 4, 8, 12
MAX_ROWS = 2**31 - 1

# ColumnDesc (48 bytes)
COL_DESC_SIZE = 48
COL_TYPE_TAG, COL_MISSING_KIND, COL_LENGTH, COL_NULL_COUNT = 0, 4, 8, 12
COL_VALIDITY, COL_OFFSETS, COL_DATA, COL_DATA_LEN = 16, 20, 24, 28
COL_DICT, COL_AUX, COL_REPR_TAGS, COL_RESERVED = 32, 36, 40, 44

# ArgSlot (16 bytes: u32 type_tag, u32 pad, 8-byte value; a UTF8 arg's value is (ptr u32, len u32))
ARG_SLOT_SIZE = 16

# OutRecord (96 bytes, host-allocated; r10)
OUT_RECORD_SIZE = 96
OUT_STATUS, OUT_ROW, OUT_CODE, OUT_MSG, OUT_MSG_LEN, OUT_EXC_OBJ = 0, 4, 8, 12, 16, 20
OUT_RESULT = 24
OUT_KIND, OUT_CTX_STR, OUT_A, OUT_B = 72, 76, 80, 88

# status
ST_OK, ST_RAISED, ST_REFUSED_OUTPUT, ST_INTERNAL, ST_REFUSED_OP = 0, 1, 2, 3, 4

# missing kinds
NONE_POSSIBLE, AS_NONE, AS_NAN_FLOAT, AS_PD_NA = 0, 1, 2, 3

# type tags v1
BOOL, INT8, INT16, INT32, INT64, UINT8, UINT16, UINT32, UINT64 = 1, 2, 3, 4, 5, 6, 7, 8, 9
FLOAT32, FLOAT64, UTF8, DICT, TIMESTAMP = 10, 11, 12, 13, 14
FIXED_FMT = {INT8: "b", INT16: "h", INT32: "i", INT64: "q", UINT8: "B", UINT16: "H", UINT32: "I",
             UINT64: "Q", FLOAT32: "f", FLOAT64: "d", TIMESTAMP: "q"}
TYPE_TAGS = {"BOOL": BOOL, "INT8": INT8, "INT16": INT16, "INT32": INT32, "INT64": INT64, "UINT8": UINT8,
             "UINT16": UINT16, "UINT32": UINT32, "UINT64": UINT64, "FLOAT32": FLOAT32, "FLOAT64": FLOAT64,
             "UTF8": UTF8, "DICT": DICT, "TIMESTAMP": TIMESTAMP}

# OUT repr tags (u8)
REPR_NONE, REPR_BOOL, REPR_INT, REPR_FLOAT, REPR_STR = 1, 2, 3, 4, 5


def _align(n: int) -> int:
    return (n + ALIGN - 1) & ~(ALIGN - 1)


@dataclass(frozen=True)
class ArgSlot:
    type_tag: int
    value: Any  # int / float / bool, or bytes for UTF8


# --------------------------------------------------------------------------------------------- writer
class _Image:
    def __init__(self, base: int):
        if base <= 0 or base % ALIGN:
            raise ValueError(f"in_ptr must be a nonzero multiple of {ALIGN}, not {base}")
        self.base = base
        self.buf = bytearray()

    def reserve(self, size: int) -> int:
        """Reserve `size` bytes 8-aligned; returns the absolute ptr."""
        self.buf += bytes(_align(len(self.buf)) - len(self.buf))
        ptr = self.base + len(self.buf)
        self.buf += bytes(size)
        return ptr

    def put(self, data: bytes | memoryview) -> int:
        """Copy one buffer once; an empty buffer is absent (ptr 0)."""
        n = len(data) if not isinstance(data, memoryview) else data.nbytes
        if n == 0:
            return 0
        ptr = self.reserve(0)
        self.buf += data if not isinstance(data, memoryview) else data.cast("B")  # appended, never zero-filled first
        return ptr

    def pack(self, ptr: int, fmt: str, *vals: Any) -> None:
        struct.pack_into("<" + fmt, self.buf, ptr - self.base, *vals)


def _write_desc(img: _Image, desc_ptr: int, col: NormalizedColumn) -> None:
    if col.null_count and col.validity is None:
        raise ValueError(f"column {col.name!r}: null_count {col.null_count} with no validity bitmap")
    validity = img.put(col.validity) if col.null_count else 0
    offsets = img.put(col.offsets) if col.offsets is not None else 0
    data = img.put(col.data)
    data_len = len(col.data) if not isinstance(col.data, memoryview) else col.data.nbytes
    dict_ptr = 0
    if col.dictionary is not None:
        dict_ptr = img.reserve(COL_DESC_SIZE)
        _write_desc(img, dict_ptr, col.dictionary)
    img.pack(desc_ptr, "IIIIIIIIIIII", col.type_tag, col.missing_kind, col.length, col.null_count, validity,
             offsets, data, data_len, dict_ptr, col.aux, 0, 0)


def write_batch(columns: Sequence[NormalizedColumn], args: Sequence[ArgSlot] = (), *, base: int = ALIGN,
                n_rows: int | None = None) -> bytearray:
    """The InBatch image laid out at address `base` (the in_ptr): header, ColumnDesc[n_cols],
    ArgSlot[n_args], then every buffer once, 8-aligned. Returns the bytes to copy to `base`. `n_rows` is the
    columns' length (default); a batch with NO column (a K2 row kernel reading no field, spine M4) states it."""
    if n_rows is None:
        n_rows = columns[0].length if columns else 0
    if any(c.length != n_rows for c in columns):
        raise ValueError("every column of one batch has the same length")
    if n_rows > MAX_ROWS:
        raise ValueError(f"{n_rows} rows exceed the batch row limit")
    img = _Image(base)
    head = img.reserve(IN_HEADER_SIZE + COL_DESC_SIZE * len(columns) + ARG_SLOT_SIZE * len(args))
    img.pack(head, "IIII", IN_MAGIC, n_rows, len(columns), len(args))
    for i, col in enumerate(columns):
        _write_desc(img, head + IN_HEADER_SIZE + COL_DESC_SIZE * i, col)
    slot0 = head + IN_HEADER_SIZE + COL_DESC_SIZE * len(columns)
    for i, a in enumerate(args):
        p = slot0 + ARG_SLOT_SIZE * i
        if a.type_tag == UTF8:
            sp = img.put(a.value)
            img.pack(p, "IIII", UTF8, 0, sp, len(a.value))
        elif a.type_tag == FLOAT64:
            img.pack(p, "IId", FLOAT64, 0, float(a.value))
        elif a.type_tag in (BOOL, INT64):
            img.pack(p, "IIq", a.type_tag, 0, int(a.value))
        else:
            raise ValueError(f"batch-constant arg type tag {a.type_tag} is not admitted")
    return img.buf  # the image itself: a `bytes()` of it would hold a sandbox-sized chunk twice


def _nbytes(b: Any) -> int:
    return b.nbytes if isinstance(b, memoryview) else len(b)


def batch_size(columns: Sequence[NormalizedColumn], args: Sequence[ArgSlot] = ()) -> int:
    """The byte length `write_batch` produces for these columns / args (base-independent: every buffer is
    8-aligned RELATIVE to the 8-aligned base), so a host can allocate before it writes (spine M3)."""
    n = IN_HEADER_SIZE + COL_DESC_SIZE * len(columns) + ARG_SLOT_SIZE * len(args)

    def put(size: int) -> None:
        nonlocal n
        if size:
            n = _align(n) + size

    def desc(col: NormalizedColumn) -> None:
        nonlocal n
        if col.null_count:
            put(_nbytes(col.validity))
        if col.offsets is not None:
            put(_nbytes(col.offsets))
        put(_nbytes(col.data))
        if col.dictionary is not None:
            n = _align(n) + COL_DESC_SIZE
            desc(col.dictionary)

    for c in columns:
        desc(c)
    for a in args:
        if a.type_tag == UTF8:
            put(len(a.value))
    return n


# ------------------------------------------------------------------------------------ reference reader
class _Mem:
    def __init__(self, mem: bytes | bytearray | memoryview, base: int):
        self.mem, self.base = memoryview(mem), base

    def u32(self, ptr: int) -> int:
        return struct.unpack_from("<I", self.mem, ptr - self.base)[0]

    def take(self, ptr: int, n: int) -> bytes:
        if n == 0:
            return b""
        if ptr == 0 or ptr % ALIGN:
            raise ValueError(f"buffer ptr {ptr} is absent or not {ALIGN}-aligned")
        off = ptr - self.base
        if off < 0 or off + n > len(self.mem):
            raise ValueError(f"buffer [{ptr}, {ptr + n}) outside the image")
        return bytes(self.mem[off:off + n])


@dataclass
class ReadColumn:
    type_tag: int
    missing_kind: int
    values: list  # Python values per row; None where the row is missing
    valid: list   # bool per row: False where the row is OBSERVED missing
    aux: int
    # The OBSERVED missing count, `valid.count(False)` (fable review SF4). For DICT it includes a row
    # whose valid index reaches a null dictionary value (r2 NIT16), so it can exceed the wire
    # descriptor's `null_count`, which counts the index bitmap only (and is checked against it).
    null_count: int


def _read_desc(m: _Mem, p: int) -> ReadColumn:
    tag, mk, n, nc, vptr, optr, dptr, dlen, xptr, aux, rptr, res = struct.unpack_from(
        "<IIIIIIIIIIII", m.mem, p - m.base)
    if rptr != 0 or res != 0:
        raise ValueError("repr_tags / reserved must be 0 on an input column (v1)")
    if (vptr == 0) != (nc == 0):
        raise ValueError("validity is absent iff null_count == 0")
    validity = m.take(vptr, (n + 7) // 8) if vptr else None
    valid = [validity is None or bit_is_set(validity, i) for i in range(n)]
    if validity is not None and n - sum(valid) != nc:
        raise ValueError(f"null_count {nc} disagrees with the bitmap ({n - sum(valid)})")
    data = m.take(dptr, dlen)
    if tag == BOOL:
        if dlen < (n + 7) // 8:
            raise ValueError("BOOL data too short")
        vals = [bit_is_set(data, i) for i in range(n)]
    elif tag in FIXED_FMT:
        a = array(FIXED_FMT[tag])
        a.frombytes(data)
        if len(a) != n:
            raise ValueError(f"fixed-width data has {len(a)} values, not {n}")
        vals = list(a)
    elif tag == UTF8:
        o = array("i")
        o.frombytes(m.take(optr, 4 * (n + 1)))
        if o[0] != 0 or o[n] != dlen or any(o[i] > o[i + 1] for i in range(n)):
            raise ValueError("UTF8 offsets must start at 0, end at data_len and not decrease")
        vals = [data[o[i]:o[i + 1]].decode("utf-8") for i in range(n)]
    elif tag == DICT:
        if not xptr:
            raise ValueError("DICT column without a dictionary")
        d = _read_desc(m, xptr)
        a = array("i")
        a.frombytes(data)
        vals = []
        for i, k in enumerate(a):
            if not valid[i]:
                vals.append(None)
                continue
            if not 0 <= k < len(d.values):
                raise ValueError(f"dictionary index {k} out of range")
            if not d.valid[k]:  # r2 NIT16: a null dictionary value through a valid index is missing
                valid[i] = False
                vals.append(None)
            else:
                vals.append(d.values[k])
    else:
        raise ValueError(f"unknown type tag {tag}")
    return ReadColumn(tag, mk, [v if ok else None for v, ok in zip(vals, valid)], valid, aux, valid.count(False))


def read_batch(mem: bytes | bytearray | memoryview, in_ptr: int, *, base: int | None = None) -> tuple[list[ReadColumn], list[Any]]:
    """Decode an InBatch at `in_ptr` (the image starts at address `base`, default `in_ptr`)."""
    m = _Mem(mem, in_ptr if base is None else base)
    magic, n_rows, n_cols, n_args = struct.unpack_from("<IIII", m.mem, in_ptr - m.base)
    if magic != IN_MAGIC:
        raise ValueError(f"bad InBatch magic {magic:#x}")
    cols = [_read_desc(m, in_ptr + IN_HEADER_SIZE + COL_DESC_SIZE * i) for i in range(n_cols)]
    if any(len(c.values) != n_rows for c in cols):
        raise ValueError("a column's length differs from n_rows")
    args = []
    slot0 = in_ptr + IN_HEADER_SIZE + COL_DESC_SIZE * n_cols
    for i in range(n_args):
        p = slot0 + ARG_SLOT_SIZE * i - m.base
        tag = struct.unpack_from("<I", m.mem, p)[0]
        if tag == UTF8:
            sp, sl = struct.unpack_from("<II", m.mem, p + 8)
            args.append(m.take(sp, sl).decode("utf-8"))
        elif tag == FLOAT64:
            args.append(struct.unpack_from("<d", m.mem, p + 8)[0])
        elif tag == BOOL:
            args.append(bool(struct.unpack_from("<q", m.mem, p + 8)[0]))
        else:
            args.append(struct.unpack_from("<q", m.mem, p + 8)[0])
    return cols, args


# ------------------------------------------------------------------------------------------ OutRecord
@dataclass
class OutRecord:
    status: int = ST_OK
    row: int = 0
    code: int = 0
    msg: int = 0
    msg_len: int = 0
    exc_obj: int = 0
    result: bytes = bytes(COL_DESC_SIZE)
    kind: int = 0
    ctx_str: int = 0
    a: int = 0  # SIGNED i64 lane (r12 S3); a float lane is the f64 reinterpret of these bits
    b: int = 0


def encode_out_record(r: OutRecord) -> bytes:
    if len(r.result) != COL_DESC_SIZE:
        raise ValueError("the result ColumnDesc is 48 bytes")
    buf = bytearray(OUT_RECORD_SIZE)
    struct.pack_into("<IIIIII", buf, 0, r.status, r.row, r.code, r.msg, r.msg_len, r.exc_obj)
    buf[OUT_RESULT:OUT_RESULT + COL_DESC_SIZE] = r.result
    m = 0xFFFFFFFFFFFFFFFF  # a lane is 64 BITS; the writer accepts a signed value or a u64 pattern
    struct.pack_into("<IIQQ", buf, OUT_KIND, r.kind, r.ctx_str, r.a & m, r.b & m)
    return bytes(buf)


def decode_out_record(mem: bytes | bytearray | memoryview, out_ptr: int = 0) -> OutRecord:
    """The batch reader of the OutRecord: lanes decode SIGNED (`'<q'`), never `'<Q'` (r12 S3)."""
    mv = memoryview(mem)
    if len(mv) - out_ptr < OUT_RECORD_SIZE:
        raise ValueError(f"an OutRecord is {OUT_RECORD_SIZE} bytes")
    st, row, code, msg, ml, exc = struct.unpack_from("<IIIIII", mv, out_ptr)
    kind, ctx, a, b = struct.unpack_from("<IIqq", mv, out_ptr + OUT_KIND)
    return OutRecord(st, row, code, msg, ml, exc, bytes(mv[out_ptr + OUT_RESULT:out_ptr + OUT_RESULT + COL_DESC_SIZE]),
                     kind, ctx, a, b)


def lane_as_float(bits: int) -> float:
    return struct.unpack("<d", struct.pack("<q", bits))[0]


def array_lane_halves(bits: int) -> tuple[int, int]:
    """An array kind's lane b: unsigned halves `(handle << 32) | axis length` (R-U-M2)."""
    u = bits & 0xFFFFFFFFFFFFFFFF
    return u >> 32, u & 0xFFFFFFFF


# ---------------------------------------------------------------------------------------- drift gate
_DRIFT_NAMES = ("ARROW_LAYOUT_VERSION", "IN_MAGIC", "IN_HEADER_SIZE", "IN_MAGIC_OFF", "IN_N_ROWS", "IN_N_COLS",
                "IN_N_ARGS", "COL_DESC_SIZE", "COL_TYPE_TAG", "COL_MISSING_KIND", "COL_LENGTH", "COL_NULL_COUNT",
                "COL_VALIDITY", "COL_OFFSETS", "COL_DATA", "COL_DATA_LEN", "COL_DICT", "COL_AUX", "COL_REPR_TAGS",
                "COL_RESERVED", "ARG_SLOT_SIZE", "OUT_RECORD_SIZE", "OUT_STATUS", "OUT_ROW", "OUT_CODE", "OUT_MSG",
                "OUT_MSG_LEN", "OUT_EXC_OBJ", "OUT_RESULT", "OUT_KIND", "OUT_CTX_STR", "OUT_A", "OUT_B", "ST_OK",
                "ST_RAISED", "ST_REFUSED_OUTPUT", "ST_INTERNAL", "ST_REFUSED_OP", "REPR_NONE", "REPR_BOOL", "REPR_INT",
                "REPR_FLOAT", "REPR_STR")
_MISSING_NAMES = {"MISSING_NONE_POSSIBLE": "NONE_POSSIBLE", "MISSING_AS_NONE": "AS_NONE",
                  "MISSING_AS_NAN_FLOAT": "AS_NAN_FLOAT", "MISSING_AS_PD_NA": "AS_PD_NA"}


def layout_constants() -> dict[str, Any]:
    """The full tuple the drift gate compares against `abi.rs` (plus every type tag)."""
    g = globals()
    out = {n: g[n] for n in _DRIFT_NAMES}
    out.update({k: g[v] for k, v in _MISSING_NAMES.items()})
    out.update({f"TAG_{k}": v for k, v in TYPE_TAGS.items()})
    return out


_RS_CONST = re.compile(r"pub const (ARROW_LAYOUT_VERSION|OUT_[A-Z0-9_]+|IN_[A-Z0-9_]+|COL_[A-Z0-9_]+|ARG_SLOT_SIZE|"
                       r"TAG_[A-Z0-9_]+|ST_[A-Z0-9_]+|MISSING_[A-Z0-9_]+|REPR_[A-Z0-9_]+)"
                       r"\s*:\s*[^=]+=\s*([^;]+);")


def abi_rs_constants(text: str) -> dict[str, Any]:
    """Parse the batch-layout constants out of `abi.rs` source text (the `pub const NAME: T = V;`
    form). `ARROW_LAYOUT_VERSION` is a string; the rest are integers (hex or decimal)."""
    out: dict[str, Any] = {}
    for name, val in _RS_CONST.findall(text):
        val = val.strip()
        out[name] = val.strip('"') if val.startswith('"') else int(val.replace("_", ""), 0)
    return out


def from_pylist(name: Any, type_tag: int, values: Sequence[Any], valid: Sequence[bool] | None = None,
                missing_kind: int = NONE_POSSIBLE, aux: int = 0) -> NormalizedColumn:
    """Build a wire column from Python values (tests and the golden batch). A row whose `valid` flag
    is False contributes a zero value slot (a NaN slot for FLOAT32/FLOAT64, R-A2-5)."""
    from ._normalize import encode_str_objects, pack_bits

    n = len(values)
    valid = [True] * n if valid is None else list(valid)
    nc = n - sum(valid)
    validity = pack_bits(valid) if nc else None
    if type_tag == BOOL:
        return NormalizedColumn(name, BOOL, missing_kind, n, nc, pack_bits([bool(v) and ok for v, ok in zip(values, valid)]),
                                validity)
    if type_tag == UTF8:
        offsets, data = encode_str_objects(list(values), valid)
        return NormalizedColumn(name, UTF8, missing_kind, n, nc, data, validity, offsets)
    if type_tag in FIXED_FMT:
        fill = float("nan") if type_tag in (FLOAT32, FLOAT64) else 0
        a = array(FIXED_FMT[type_tag], [v if ok else fill for v, ok in zip(values, valid)])
        return NormalizedColumn(name, type_tag, missing_kind, n, nc, a.tobytes(), validity, aux=aux)
    raise ValueError(f"from_pylist: type tag {type_tag} needs a dictionary")
