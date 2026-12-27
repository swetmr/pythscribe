"""Spine M3 (plans/PLAN_spine_M3.md §1.4, D-M3-2): THE host-neutral kernel call.

`run_batch(kernel, export, columns, constants, ...)` takes the wire columns (`NormalizedColumn`s, the M2 reader's
output: ONE for a K1 element kernel, one per projected field for a K2 row kernel, spine M4) and the batch constants
(`layout.ArgSlot`s) and returns the result column in wire form. Nothing in its
interface is a pandas or polars type: a future Spark (`mapInArrow` / `pandas_udf`) or Flink (vectorised UDF)
adapter is a thin reader + assembler around this same call (user decision 2026-10-19). Every crossing goes through
`runtime.ServerKernel.call_batch` -> `_Instance.call_batch` (the ONE invoker) and `status.read_batch_status` (the
ONE OutRecord status reader).

Chunking (R-A2-7): exactly ONE export call per chunk; chunks run in order and the first non-OK chunk stops the call
(so "the first failing row" is global); a chunk whose result buffers do not fit the sandbox is retried at half
size, down to one row. Every classification of the column happened BEFORE chunking (the reader and the lane are
computed over the whole column), so the result is chunk-size invariant.
"""
from __future__ import annotations

import os
import struct
from bisect import bisect_right
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from . import layout as L
from ._normalize import NormalizedColumn, bit_is_set, rebase_bitmap

DEFAULT_CHUNK_ROWS = 1 << 20  # 1 Mi rows: ~16 MiB in + out for an 8-byte lane, far inside the 256 MiB sandbox
# THE cap on a str result held by the host, a bound on the result's BYTES: a kernel can amplify, so without it the
# accumulated chunks grow with rows x output size however small the input is (the sandbox bounds one chunk, not the sum).
# It is NOT a bound on memory: each row also costs a Python str, on every storage, and nothing here bounds that. At this
# cap 16-byte rows reach 6.1 GiB of peak commit without pyarrow (measured), and 1- and 2-byte rows extrapolate to about
# 45 GiB; `engine="python"` costs more on those columns, and less when a kernel returns its input (`A4-E_evidence.md`,
# "The per-row cost"). The value is the point where `pa.array` steps up on pandas' pyarrow path (5.1 to 6.6 GiB of peak
# commit between 1.0 and 1.13 GiB of 48-byte rows).
MAX_UTF8_RESULT_BYTES = 1 << 30


@dataclass
class BatchStats:
    """Observability of one `run_batch` (the per-batch boundary timing prices a Tier-2 host; R-A2-7 counters)."""
    crossings: int = 0
    rows: int = 0
    write_ns: int = 0
    invoke_ns: int = 0
    read_ns: int = 0
    meta: list = field(default_factory=list)  # per chunk: (type_tag, missing_kind) read back from the WRITTEN desc
    # test-only (A.4 A4-E V-A4-13): per chunk, the kernel's per-row working (high, low) water (None in a release run)
    row_stats: list = field(default_factory=list)
    # plan §9 (E3): a call that ran the CPython oracle instead (a COMPILE refusal, the default fallback) -- no crossing
    fallbacks: int = 0
    fallback_reason: str | None = None


@dataclass
class Utf8Chunk:
    """One crossing's UTF8 result: `length + 1` little-endian i32 `offsets` into its own `data`, `validity` LSB-first
    (None when every row of the chunk has a value)."""
    length: int
    data: bytes
    validity: bytes | None
    offsets: bytes


@dataclass
class ResultColumn:
    """The whole result column in wire form: `data` (every chunk concatenated, BOOL bit-packed LSB-first) and `validity`
    (LSB-first, 1 = a value; None when every row has a value).

    A.4 A4-E: a UTF8 column stays in `chunks` (one Arrow-shaped batch per crossing; `data` and `validity` are None, so
    a reader that assumes one buffer fails loudly). Joining them would hold the result twice, and its assembler turns it
    into a third form, so a host consumes the chunks one by one and drops each (`take_chunks`): a str result, unlike a
    fixed-width one, is amplified by the kernel, and its peak is the rule's concern (2026-10-30)."""
    type_tag: int
    length: int
    data: bytes | None
    validity: bytes | None
    null_count: int
    chunks: list | None = None

    def take_chunks(self) -> Any:
        """Yield the UTF8 chunks in row order, each released from this column first (the column is consumed once)."""
        chunks, self.chunks = self.chunks, None
        chunks.reverse()
        while chunks:
            yield chunks.pop()


def _concat_bits(parts: list, n: int) -> bytes | None:
    """Concatenate per-chunk LSB-first bitmaps (`None` = all ones) into one bitmap of `n` bits."""
    if all(b is None for b, _ in parts):
        return None
    acc, off = 0, 0
    for b, size in parts:
        v = (1 << size) - 1 if b is None else int.from_bytes(b, "little") & ((1 << size) - 1)
        acc |= v << off
        off += size
    return acc.to_bytes((n + 7) // 8, "little")


def _width(tag: int) -> int:
    return {L.INT8: 1, L.UINT8: 1, L.INT16: 2, L.UINT16: 2, L.INT32: 4, L.UINT32: 4, L.FLOAT32: 4,
            L.INT64: 8, L.UINT64: 8, L.FLOAT64: 8}[tag]


def _check_utf8_chunk(batch_export: str, size: int, data: bytes, offsets: bytes) -> None:
    first, last = struct.unpack_from("<i", offsets, 0)[0], struct.unpack_from("<i", offsets, 4 * size)[0]
    if first != 0 or last != len(data):
        from ..decorators import WasmInternalError

        raise WasmInternalError(f"{batch_export}: a UTF8 result chunk's offsets [{first} .. {last}] do not span its "
                                f"{len(data)} data bytes")


def slice_column(col: NormalizedColumn, start: int, n: int) -> NormalizedColumn:
    """Rows [start, start + n) of a fixed-width / BOOL wire column (layout only: bitmaps re-based)."""
    if start == 0 and n == col.length:
        return col
    validity = None
    nc = 0
    if col.validity is not None:
        v = rebase_bitmap(col.validity, start, n)
        nc = n - bin(int.from_bytes(v, "little")).count("1")
        validity = v if nc else None
    offsets = None
    if col.type_tag == L.BOOL:
        data = rebase_bitmap(col.data, start, n)
    elif col.type_tag == L.UTF8:
        # A.4 A4-E: rows [start, start + n) of a UTF8 column -- its offsets re-based to the slice's own data. The bytes
        # are a VIEW, never a copy: a row-count chunk has no byte bound, so a copy here is proportional to the column
        # and is made BEFORE `batch_size` decides the chunk does not fit (each halving would copy again). The one copy
        # is `write_batch`'s, after that check, so it is bounded by the sandbox.
        import array

        from ..runtime import status as _status

        o = memoryview(col.offsets).cast("B").cast("i")
        lo, hi = o[start], o[start + n]
        mv = col.data.cast("B") if isinstance(col.data, memoryview) else memoryview(col.data)
        data = bytes(mv[lo:hi]) if _status._fault() == "utf8_slice_copied" else mv[lo:hi]  # mutant (V-A4-13b)
        offsets = array.array("i", (x - lo for x in o[start:start + n + 1])).tobytes()
    else:
        w = _width(col.type_tag)
        mv = col.data.cast("B") if isinstance(col.data, memoryview) else memoryview(col.data)
        data = bytes(mv[start * w:(start + n) * w])
    return NormalizedColumn(col.name, col.type_tag, col.missing_kind, n, nc, data, validity, offsets, None, col.aux,
                            col.source_dtype, dict(col.extra))


def _chunk_rows() -> int:
    from ..runtime import status as _status

    if _status._fault() == "per_row_engine":
        return 1  # the paired control of V-A2-7: a per-row engine registers N crossings
    env = os.environ.get("PYTHSCRIBE_ENGINE_CHUNK_ROWS", "").strip()
    if env:
        return max(1, int(env, 10))
    return DEFAULT_CHUNK_ROWS


_RETURN_TAGS = {"int": L.INT64, "float": L.FLOAT64, "bool": L.BOOL, "str": L.UTF8}


def declared_result_tag(kernel: Any, batch_export: str) -> int:
    """The result column's type tag, derived from the batch export's `returns` lane in the module's own `exports`
    row (the ONE source; never a default): `int` -> INT64, `float` -> FLOAT64, `bool` -> BOOL, with or without a
    `None` slot (an Optional return keeps its value lane and marks absent rows in the validity bitmap). A 0-row call
    runs no chunk, so this is the only thing that types it (review r1 B1: a constant INT64 typed every empty result).
    A row that is missing or not a K1 return lane is an internal error, never a guess."""
    from ..runtime import abi as _abi
    from ..runtime import status as _status

    row = (getattr(kernel, "exports_table", None) or {}).get(batch_export)
    lane = _abi.parse_batch_lane(row["returns"]) if row is not None and row.get("kind") == "batch" else None
    if lane is None or lane[1] in ("NA", "nan"):
        from ..decorators import WasmInternalError

        raise WasmInternalError(f"{batch_export}: no K1 batch row with a return lane in this module's `exports` "
                                "table; the result column cannot be typed (refused, never defaulted)")
    if _status._fault() == "empty_result_int64_default":
        return L.INT64  # the paired control of B1: the pre-fix constant tag (RED on a `-> float` / `-> bool` kernel)
    return _RETURN_TAGS[lane[0]]


def given_missing(col: NormalizedColumn, i: int) -> bool:
    """Was row `i` of the wire column handed to the kernel as a MISSING value -- a 0 validity bit (None / pd.NA / a
    pandas `str` column's nan), or a float NaN (pandas' missing value of a float column; a category slot through its
    dictionary)? The missing branches of `engine.row_value`, the observation the oracle is handed."""
    if col.validity is not None and not bit_is_set(col.validity, i):
        return True
    tag = col.type_tag
    if tag == L.DICT and col.dictionary is not None:
        code = struct.unpack_from("<i", col.data, i * 4)[0]
        return given_missing(col.dictionary, code)
    if tag in (L.FLOAT32, L.FLOAT64):
        fmt = L.FIXED_FMT[tag]
        v = struct.unpack_from("<" + fmt, col.data, i * struct.calcsize("<" + fmt))[0]
        return v != v
    return False


def _mark_provenance(e: BaseException, columns: Sequence[NormalizedColumn],
                     given: Callable[[int], bool] | None) -> None:
    """OQ2 (b) (owner 2026-11-13), the producing boundary of a row's refusal: the kernel's return helper refused a
    missing value (`returned_unrepresentable`, set by `status.read_batch_status`), and `given(row)` -- CPython's own
    answer for that row, built by the entry beside `rerun` (`engine._returned_given`) -- says the kernel returned the
    missing value it was GIVEN (the same object). Only then `missing_returned`, the one DATA refusal
    `engine.offer_fallback` admits; a missing value the kernel produced, or a row whose provenance cannot be
    established (no `given` hook), keeps raising."""
    from ..runtime import status as _status

    row = getattr(e, "row", None)
    if type(row) is not int:
        return
    fault = _status._fault()
    if fault == "missing_provenance_ignored":  # control: every id-3 refusal routed
        e.missing_returned = True
        return
    if fault == "provenance_input_only":  # control: provenance from the row's input alone
        if any(0 <= row < c.length and given_missing(c, row) for c in columns):
            e.missing_returned = True
        return
    if given is not None and given(row):
        e.missing_returned = True


def run_batch(kernel: Any, batch_export: str, columns: Sequence[NormalizedColumn],
              constants: Sequence[L.ArgSlot] = (), *, n_rows: int | None = None,
              fuel_per_row: int | None = None, label_of: Callable[[int], Any] | None = None,
              rerun: Callable[[int, type], BaseException | None] | None = None,
              chunk_rows: int | None = None, stats: BatchStats | None = None,
              given: Callable[[int], bool] | None = None) -> ResultColumn:
    """Run `batch_export` of `kernel` (a `runtime.ServerKernel` holding an engine module) over the wire `columns`
    (K1: one column; K2: one per projected field, spine M4; every column the same length). `n_rows` is that
    length, required only when there is no column (a K2 kernel that reads no field)."""
    from ..runtime import status as _status

    columns = list(columns)
    if n_rows is None:
        if not columns:
            raise ValueError("run_batch: a batch with no column needs n_rows")
        n_rows = columns[0].length
    if any(c.length != n_rows for c in columns):
        raise ValueError("run_batch: every column of one batch has n_rows rows")
    n = n_rows
    chunk = chunk_rows or _chunk_rows()
    stats = stats if stats is not None else BatchStats()
    datas: list = []
    bools: list = []
    valids: list = []
    utf8: list = []
    nulls = 0
    utf8_bytes = 0
    tag = declared_result_tag(kernel, batch_export)
    start = 0
    while start < n:
        size = min(chunk, n - start)
        pieces = [slice_column(c, start, size) for c in columns]
        fuel = fuel_per_row * size if fuel_per_row is not None else None
        returned = None
        if fuel is not None and _status._fault() == "fuel_whole_batch":
            fuel = fuel_per_row  # (mutant V-A2-7b: the whole chunk charged against ONE row's budget)
        try:
            r = kernel.call_batch(batch_export, pieces, list(constants), fuel=fuel, row_base=start,
                                  label_of=label_of, rerun=rerun, n_rows=size)
        except BaseException as e:
            if getattr(e, "returned_unrepresentable", None) is True:
                returned = e  # (its provenance replay runs the user's function: AFTER the handler, below)
            elif not isinstance(e, _status.BatchOutOfMemory):
                raise
            if returned is None:
                if size == 1:
                    from ..decorators import WasmEngineRefusal, _refusal

                    raise _refusal(WasmEngineRefusal, f"engine=wasm: row {start}: a single row does not fit the "
                                   "sandbox memory", reason="output-unrepresentable", row=start) from None
                chunk = max(1, size // 2)
                continue
        if returned is not None:
            _mark_provenance(returned, columns, given)
            raise returned
        stats.crossings += 1
        stats.rows += size
        stats.write_ns += r.write_ns
        stats.invoke_ns += r.invoke_ns
        stats.read_ns += r.read_ns
        stats.meta.append((r.in_type_tag, r.in_missing_kind))
        stats.row_stats.append(getattr(r, "row_stats", None))
        if r.type_tag != tag:
            from ..decorators import WasmInternalError

            raise WasmInternalError(f"{batch_export}: the chunk at row {start} wrote result tag {r.type_tag}, but "
                                    f"the export's `returns` lane declares tag {tag}; refused")
        if r.type_tag == L.BOOL:
            bools.append((r.data, size))
        elif r.type_tag != L.UTF8:
            datas.append(r.data)
        if r.type_tag == L.UTF8:
            _check_utf8_chunk(batch_export, size, r.data, r.offsets)
            utf8.append(Utf8Chunk(size, r.data, r.validity, r.offsets))
            utf8_bytes += len(r.data)
            if utf8_bytes > MAX_UTF8_RESULT_BYTES and _status._fault() != "utf8_result_uncapped":
                from ..decorators import WasmEngineRefusal, _refusal

                # the offsets are cumulative, so the first one past what the limit left this chunk ends the crossing row
                room = MAX_UTF8_RESULT_BYTES - (utf8_bytes - len(r.data))
                row = start + bisect_right(memoryview(r.offsets).cast("B").cast("i"), room, 1, size + 1) - 1
                raise _refusal(WasmEngineRefusal, f"engine=wasm: row {row}: the str result passes "
                               f"{MAX_UTF8_RESULT_BYTES} bytes, the limit on a str result held by the host (a bound on "
                               "the result's bytes, not on the memory its rows take; engine=\"python\" has no such "
                               "limit, or map a shorter column)",
                               reason="output-unrepresentable", row=row)
        else:
            valids.append((r.validity, size))
        nulls += r.null_count
        start += size
    if tag == L.UTF8:
        # typed from the declared return lane, like every other length (a UTF8 column of 0 rows: offsets [0])
        return ResultColumn(tag, n, None, None, nulls, utf8 or [Utf8Chunk(0, b"", None, (0).to_bytes(4, "little"))])
    if n == 0:
        return ResultColumn(tag, 0, b"", None, 0)
    if tag == L.BOOL:
        data = bools[0][0] if len(bools) == 1 else (_concat_bits(bools, n) or b"")
    else:
        data = datas[0] if len(datas) == 1 else b"".join(datas)
    validity = valids[0][0] if len(valids) == 1 else _concat_bits(valids, n)
    return ResultColumn(tag, n, data, validity if nulls else None, nulls)
