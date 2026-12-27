"""Host normalisation: LAYOUT only, never value (spine requirements R-A2-4, N-5).

Every step here is a pure function over buffers, with a round-trip property test
(tests/pythscribe/data_engine/test_layout_roundtrip.py, V-A2-2):

  (i)   a nonzero Arrow `offset` is re-based to 0 (bitmaps re-packed, data sliced);
  (ii)  `large_utf8` (i64 offsets) and `utf8_view` (16-byte views + variadic buffers) become UTF8
        with i32 offsets, offsets[0] = 0, offsets[n] = data length <= 2**31 - 1;
  (iii) pandas masks (byte per element, True = missing) become validity bitmaps (LSB-first, 1 = valid);
  (iv)  dictionary indices become i32 (an index >= 2**31 is refused);
  (v)   Python `str` objects are UTF-8 encoded (N-7: a lone surrogate is refused);
  (vi)  `null_count == -1` is recomputed from the bitmap before any rule keyed on it.

No module here imports numpy / pandas / pyarrow / polars (R-A2-13); a numpy array is accepted
duck-typed where it is the natural input (the pandas reader's masks).
"""
from __future__ import annotations

import struct
from array import array
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

I32_MAX = 2**31 - 1


class LayoutTooLarge(OverflowError):
    """A column's UTF-8 data exceeds the i32 offset range; the batch must be chunked (R-A2-7)."""


class LayoutError(ValueError):
    """A producer handed a buffer that violates the Arrow C Data Interface invariants."""


class DictIndexOutOfRange(LayoutError):
    """A dictionary index does not fit i32 (R-A2-4 (iv)); refused `dict-index-out-of-range`."""


@dataclass
class NormalizedColumn:
    """One column in wire form (spine requirements §A2.6 ColumnDesc), every offset re-based to 0."""

    name: Any
    type_tag: int
    missing_kind: int
    length: int
    null_count: int
    data: bytes | memoryview = b""
    validity: bytes | None = None       # None iff null_count == 0
    offsets: bytes | None = None        # UTF8: i32[length + 1]
    dictionary: "NormalizedColumn | None" = None
    aux: int = 0
    source_dtype: str = ""
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------------------------- bits
def bit_is_set(buf: bytes | memoryview, i: int) -> bool:
    return bool(buf[i >> 3] >> (i & 7) & 1)


def pack_bits(flags: Iterable[bool], length: int | None = None) -> bytes:
    """LSB-first bit packing; bits past `length` are zero."""
    flags = list(flags)
    n = len(flags) if length is None else length
    out = bytearray((n + 7) // 8)
    for i in range(n):
        if flags[i]:
            out[i >> 3] |= 1 << (i & 7)
    return bytes(out)


def rebase_bitmap(buf: bytes | memoryview, offset: int, length: int) -> bytes:
    """(i) the `length` bits starting at bit `offset`, re-packed from bit 0; padding bits zero."""
    nbytes = (length + 7) // 8
    if length == 0:
        return b""
    first, last = offset >> 3, (offset + length + 7) >> 3
    if last > len(buf):
        raise LayoutError(f"bitmap of {len(buf)} bytes is too short for offset {offset} + length {length}")
    word = int.from_bytes(bytes(buf[first:last]), "little") >> (offset & 7)
    word &= (1 << length) - 1
    return word.to_bytes(nbytes, "little")


def count_valid(validity: bytes | memoryview | None, length: int) -> int:
    if validity is None:
        return length
    return bin(int.from_bytes(bytes(validity[: (length + 7) // 8]), "little") & ((1 << length) - 1)).count("1")


def null_count_of(validity: bytes | memoryview | None, length: int, declared: int = -1) -> int:
    """(vi) the C Data Interface allows `null_count == -1` ("not computed"); recompute it. An
    absent bitmap means 0 nulls."""
    if validity is None:
        return 0
    if declared >= 0:
        return declared
    return length - count_valid(validity, length)


def mask_to_validity(mask: Any) -> bytes | None:
    """(iii) a pandas mask (True = missing) -> an LSB-first validity bitmap (1 = valid), or None
    when nothing is missing."""
    if hasattr(mask, "dtype") and hasattr(mask, "tobytes"):  # numpy bool array, duck-typed
        import numpy as np  # the caller already holds a numpy array, so numpy is importable

        m = np.asarray(mask, dtype=bool)
        if not m.any():
            return None
        return np.packbits(~m, bitorder="little").tobytes()
    m = [bool(x) for x in mask]
    if not any(m):
        return None
    return pack_bits([not x for x in m])


# ------------------------------------------------------------------------------------------- offsets
# ---------------------------------------------------------------------------------------------- bulk
# The column-at-once forms of the Arrow string readers' per-row steps (the offsets re-base, the N-7 UTF-8 check).
# Each one either gives the per-row step's exact result or DECLINES, and a decline runs the per-row step, which decides
# every refusal and names its row. Every bulk step holds at most a constant beside what the per-row step holds:
# one strict decode call over `BULK_UTF8_BLOCK` bytes allocates about 6x the block (the decoder widens its buffer up
# to 4 bytes a character and then builds the result string), and the vector steps work on `BULK_ROWS` rows at a time.
BULK_UTF8_BLOCK = 1 << 14
BULK_ROWS = 1 << 12
BULK_STEP_BYTES = 1 << 18  # the bound on any one bulk step's temporaries (both constants above stay well below it)


def bulk_numpy() -> Any:
    """THE path authority: numpy when a bulk step may be ATTEMPTED, else None (the per-row steps run). numpy is used
    only if the process already imported it (an Arrow or pandas source has); this module never imports it (R-A2-13).
    Whether a column is ELIGIBLE is decided by each bulk step from the data alone, by declining."""
    import sys

    from ..runtime import status as _status

    if _status._fault() == "strbulk_per_row":  # mutant: the bulk steps never permitted (the per-row cost returns)
        return None
    return sys.modules.get("numpy")


def _offsets_partition(np: Any, o: Any, n: int) -> bool:
    """`o` (i32 offsets, `length + 1` of them) cuts `n` data bytes into consecutive row slices: o[0] = 0,
    o[-1] = n, never decreasing. Checked `BULK_ROWS` at a time."""
    from ..runtime import status as _status

    if _status._fault() == "strbulk_partition_unchecked":  # mutant: any offsets trusted to cut the data
        return True
    if int(o[0]) != 0 or int(o[-1]) != n:
        return False
    for a in range(0, len(o) - 1, BULK_ROWS):
        w = o[a:a + BULK_ROWS + 1]
        if (w[1:] < w[:-1]).any():
            return False
    return True


def _rebase_bulk(np: Any, raw: bytes | memoryview, width: int, offset: int, length: int) -> tuple | None:
    """`rebase_offsets`' result computed `BULK_ROWS` at a time into ONE preallocated i32 array, or None (declined: any
    short buffer, out-of-order end, oversize span or decreasing pair, which the per-row step refuses in its order)."""
    from ..runtime import status as _status

    mv = raw.cast("B") if isinstance(raw, memoryview) else memoryview(raw)
    seg = mv[offset * width:(offset + length + 1) * width]
    if seg.nbytes != (length + 1) * width:
        return None
    v = np.frombuffer(seg, dtype="<i4" if width == 4 else "<i8")
    start, end = int(v[0]), int(v[-1])
    if start < 0 or end < start or end - start > I32_MAX:
        return None
    fault = _status._fault()
    out = np.empty(length + 1, dtype="<i4")
    for a in range(0, length + 1, BULK_ROWS):
        w = v[max(a - (fault != "strbulk_offsets_window_seam"), 0):a + BULK_ROWS]  # and the last offset before it
        # (mutant above: the pair across two windows never compared)
        if (w[1:] < w[:-1]).any() and fault != "strbulk_offsets_unchecked":  # mutant: a decreasing pair re-based
            return None
        np.subtract(v[a:a + BULK_ROWS], 0 if fault == "strbulk_offsets_unbased" else start, out=out[a:a + BULK_ROWS],
                    casting="unsafe")  # mutant above: the start not subtracted
    return out.tobytes(), start, end


def _utf8_bulk_valid(np: Any, mv: memoryview, offsets: bytes | memoryview, length: int) -> bool:
    """True only when EVERY row slice of `mv` cut by `offsets` is valid UTF-8 (strict: no surrogate code point),
    decided for the column at once: the offsets partition the data, the data decodes strictly as one stream, and every
    interior row boundary is a lead byte (never a continuation byte `10xxxxxx`). UTF-8 is self-synchronising: a valid
    stream cut only before lead bytes gives valid pieces. False means "not proved here" (a bad byte, even in a null
    row, or a cut inside a character), never "invalid": the per-row check then decides and names the row."""
    import codecs

    from ..runtime import status as _status

    fault = _status._fault()
    if fault == "strbulk_always_decline":  # mutant: the bulk test never answers (the completeness rows go RED)
        return False
    n = mv.nbytes
    if memoryview(offsets).nbytes < 4 * (length + 1):
        return False
    o = np.frombuffer(offsets, dtype="<i4", count=length + 1)
    if not _offsets_partition(np, o, n):
        return False
    block = 1 << 18 if fault == "strbulk_wide_block" else BULK_UTF8_BLOCK  # mutant: a 256 KiB block (6x it held)
    dec = codecs.getincrementaldecoder("utf-8")("surrogatepass" if fault == "strbulk_lenient_decode" else "strict")
    try:
        for a in range(0, n, block):
            dec.decode(mv[a:a + block], a + block >= n)
    except UnicodeDecodeError:
        return False
    if fault == "strbulk_no_boundary_check":  # mutant: a cut inside a character accepted
        return True
    b = np.frombuffer(mv, dtype=np.uint8)
    for a in range(1, length, BULK_ROWS):  # the interior boundaries o[1] .. o[length - 1]
        cut = o[a:min(a + BULK_ROWS, length)]
        cut = cut[cut < n]  # a boundary at the end of the data cuts nothing
        if ((b[cut] & 0xC0) == 0x80).any():
            return False
    return True


def rebase_offsets(raw: bytes | memoryview, width: int, offset: int, length: int) -> tuple[bytes, int, int]:
    """(i)+(ii) Arrow offsets (i32 `width=4` or i64 `width=8`) for rows [offset, offset+length) ->
    (i32 offsets bytes starting at 0, data_start, data_end) in the source data buffer."""
    np = bulk_numpy()
    got = _rebase_bulk(np, raw, width, offset, length) if np is not None else None
    if got is not None:
        return got
    return _rebase_rows(raw, width, offset, length)


def _rebase_rows(raw: bytes | memoryview, width: int, offset: int, length: int) -> tuple[bytes, int, int]:
    """`rebase_offsets` one row at a time: decides and names every refusal."""
    code = "i" if width == 4 else "q"
    a = array(code)
    a.frombytes(bytes(raw[offset * width:(offset + length + 1) * width]))
    if len(a) != length + 1:
        raise LayoutError(f"offsets buffer too short: {len(a)} < {length + 1}")
    start, end = a[0], a[-1]
    if start < 0 or end < start:
        raise LayoutError(f"offsets out of order: [{start}, {end}]")
    if end - start > I32_MAX:
        raise LayoutTooLarge(f"{end - start} bytes of string data exceed the i32 offset range")
    prev = start
    out = array("i", bytes(4 * (length + 1)))
    for i, v in enumerate(a):
        if v < prev:
            raise LayoutError(f"offsets decrease at {i}")
        out[i] = v - start
        prev = v
    return out.tobytes(), start, end


def _utf8_buffer(size: int) -> bytearray:
    """THE allocation of a column's string data, and THE i32 cap on it: a too-large column is refused before any byte
    of it is allocated."""
    if size > I32_MAX:
        raise LayoutTooLarge(f"{size} bytes of string data exceed the i32 offset range")
    return bytearray(size)


def views_to_utf8(views: bytes | memoryview, variadic: Sequence[bytes | memoryview], offset: int, length: int,
                  validity: bytes | None) -> tuple[bytes, memoryview]:
    """(ii) `utf8_view` (16-byte views: i32 len; len <= 12 -> inline bytes at +4; else a 4-byte
    prefix, i32 buffer index, i32 offset) -> (i32 offsets, data). A null row is an empty string.
    Sized first, like `encode_str_objects`."""
    total = 0
    for i in range(offset, min(offset + length, len(views) // 16)):
        if validity is None or bit_is_set(validity, i - offset):
            total += max(struct.unpack_from("<i", views, 16 * i)[0], 0)
    data = _utf8_buffer(total)
    offs = array("i", [0])
    p = 0
    for i in range(offset, offset + length):
        v = bytes(views[16 * i:16 * i + 16])
        if len(v) != 16:
            raise LayoutError("utf8_view buffer too short")
        valid = validity is None or bit_is_set(validity, i - offset)
        n = struct.unpack_from("<i", v, 0)[0]
        if valid and n:
            if n <= 12:
                b = v[4:4 + n]
            else:
                bi, bo = struct.unpack_from("<ii", v, 8)
                if not 0 <= bi < len(variadic) or bo < 0 or bo + n > len(variadic[bi]):
                    raise LayoutError(f"utf8_view row {i - offset}: buffer {bi} offset {bo} len {n} out of range")
                b = variadic[bi][bo:bo + n]
            data[p:p + len(b)] = b
            p += len(b)
        offs.append(p)
    del data[p:]
    return offs.tobytes(), memoryview(data).toreadonly()


# ---------------------------------------------------------------------------------------- dictionary
def dict_indices_to_i32(raw: bytes | memoryview, fmt: str, offset: int, length: int) -> bytes:
    """(iv) dictionary indices of any integer width -> i32. An index that does not fit i32 (a
    uint32/uint64 index >= 2**31, or a negative one) is a `DictIndexOutOfRange` the reader's one
    boundary (`_pandas_reader._boundary`) turns into the named refusal `dict-index-out-of-range`."""
    width = struct.calcsize("<" + fmt)
    a = array({1: "b", 2: "h", 4: "i", 8: "q"}[width] if fmt.islower() else {1: "B", 2: "H", 4: "I", 8: "Q"}[width])
    a.frombytes(bytes(raw[offset * width:(offset + length) * width]))
    if a and (max(a) > I32_MAX or min(a) < 0):
        raise DictIndexOutOfRange(f"dictionary index {max(a) if max(a) > I32_MAX else min(a)} does not fit i32")
    return array("i", a).tobytes()


# --------------------------------------------------------------------------------------- py strings
class InvalidUtf8(ValueError):
    def __init__(self, row: int, why: str):
        super().__init__(why)
        self.row = row


def encode_str_objects(objs: Sequence[Any], valid: Sequence[bool]) -> tuple[bytes, memoryview]:
    """(v) Python `str` objects -> (i32 offsets, UTF-8 data). A missing row contributes no bytes.
    A lone surrogate is refused (N-7), naming the row. The column is sized first and written into ONE buffer, returned
    as a read-only view: growing it by appending holds the old and new blocks at each realloc, and a `bytes()` of it
    holds the column twice, so either costs about 2x the column at the peak."""
    total = 0
    for s, ok in zip(objs, valid):
        if ok:
            total += len(s) if s.isascii() else len(s.encode("utf-8", "surrogatepass"))
    data = _utf8_buffer(total)
    offs = array("i", [0])
    p = 0
    for i, (s, ok) in enumerate(zip(objs, valid)):
        if ok:
            try:
                b = s.encode("utf-8")
            except UnicodeEncodeError as e:
                raise InvalidUtf8(i, f"row {i} is not valid UTF-8 ({e.reason} at {e.start})") from None
            data[p:p + len(b)] = b
            p += len(b)
        offs.append(p)
    return offs.tobytes(), memoryview(data).toreadonly()


def check_utf8(data: bytes | memoryview, offsets: bytes, length: int, validity: bytes | None) -> None:
    """N-7: an Arrow producer's UTF-8 must be valid; refuse the first bad row. The column is first tested at once
    (`_utf8_bulk_valid`); unless that proves every row valid, each valid row is decoded and the first bad one named."""
    mv = data.cast("B") if isinstance(data, memoryview) else memoryview(data)  # a view: never a second copy of the column
    np = bulk_numpy()
    if np is not None and _utf8_bulk_valid(np, mv, offsets, length):
        return
    _check_utf8_rows(mv, offsets, length, validity)


def _check_utf8_rows(mv: memoryview, offsets: bytes | memoryview, length: int, validity: bytes | None) -> None:
    """`check_utf8` one valid row at a time: names the first bad row."""
    o = array("i")
    o.frombytes(offsets)
    for i in range(length):
        if validity is not None and not bit_is_set(validity, i):
            continue
        try:
            str(mv[o[i]:o[i + 1]], "utf-8")
        except UnicodeDecodeError as e:
            raise InvalidUtf8(i, f"row {i} is not valid UTF-8 ({e.reason})") from None
