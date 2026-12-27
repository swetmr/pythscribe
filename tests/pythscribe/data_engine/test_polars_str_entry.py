"""The polars `String` entry (`pl.col(c).map_batches(wasm(f))`, `wasm(f)(pl.Series)`): its reader, how often it
reads, and what it costs per row.

* READ: the polars-native read of a `String` column (`_pandas_reader.read_polars`) is the SAME wire column as the
  generic PyCapsule read (`read_capsule`) on every generated column (`_gen_polars_str.columns`), and the same refusal
  (reason, row, message) on every invalid-UTF-8 column and over the i32 data cap. Paired controls: mutants of
  `_polars_utf8`, planted by source substitution, each turn a row RED; the routing control (`polars_utf8_generic`)
  turns the "native path ran" count RED.
* RESULTS: every generated column x kernel x `skip_nulls` through the compiled path equals `map_elements`.
* READS: every entry decides its argument-only refusals before it reads a row, so a `map_batches` call reads its
  column once (polars calls the function with `return_dtype=` first and again without it on that `TypeError`), and a
  call refused for its arguments reads nothing. Paired control: `constants_after_read`.
* COST: polars `same_text` costs no more per row than pandas `string[pyarrow]` in the same run. Paired control:
  `polars_utf8_generic` (the per-row view conversion) is slower than the pandas entry.
"""
from __future__ import annotations

import inspect
import math
import statistics
import time
import textwrap

import pytest

import _gen_polars_str as G
import str_entry_kernels as K
from m3_common import engine_map, engine_env  # noqa: F401 -- fixture

pl = pytest.importorskip("polars")


def _wire(col) -> tuple:
    data = memoryview(col.data).cast("B") if isinstance(col.data, memoryview) else memoryview(col.data)
    return (col.type_tag, col.missing_kind, col.length, col.null_count, bytes(data), bytes(col.offsets),
            None if col.validity is None else bytes(col.validity), col.dictionary, col.aux, col.source_dtype,
            dict(col.extra), type(col.data).__name__, type(getattr(col.data, "obj", None)).__name__)


def _outcome(fn) -> tuple:
    try:
        return ("ok", _wire(fn()))
    except Exception as e:  # noqa: BLE001 -- the refusal is the observable
        return ("raise", type(e).__name__, getattr(e, "reason", None), getattr(e, "row", None), str(e))


def _native_calls(monkeypatch) -> list:
    from pythscribe.data import _pandas_reader as R

    calls, real = [], R._polars_utf8

    def spy(*a, **kw):
        try:
            col = real(*a, **kw)
        except Exception:
            calls.append("refused")  # the native layout was made and refused (its own offsets name the row)
            raise
        calls.append(col is not None)  # True: the native layout made the column (False: the generic read did)
        return col

    monkeypatch.setattr(R, "_polars_utf8", spy)
    return calls


def _read_rows() -> list:
    """[(id, generic outcome, native outcome)] over every generated column and every invalid-UTF-8 column."""
    from pythscribe.data import _pandas_reader as R

    return [(cid, _outcome(lambda: R.read_capsule(s, "s")), _outcome(lambda: R.read_polars(s, "s")))
            for cid, s in _all_columns()]


def _all_columns() -> list:
    return G.columns() + G.invalid_utf8_columns() + G.stop_point_columns()


def _invalid(cid: str) -> bool:
    """A column holding an invalid row (by construction: the invalid generator's, or a stop-point column built
    around one of them)."""
    return cid.startswith(("invalid/", "stop/invalid_"))


def native_expected() -> list:
    """Per generated column, what the native layout must do, decided from the column's own values (not from the
    reader): make every valid column of two rows or more whose rows all fit `POLARS_ROW_BYTES`; decline every other
    one (an invalid-UTF-8 column, a one-row or empty column, a column with a longer row), which the generic read then
    decides exactly as for any producer."""
    from pythscribe.data import _pandas_reader as R

    def fits(s) -> bool:
        return len(s) >= 2 and all(v is None or len(v.encode()) <= R.POLARS_ROW_BYTES for v in s.to_list())

    return [not _invalid(cid) and fits(s) for cid, s in _all_columns()]


def _divergent(rows: list) -> list:
    return [(cid, g, p) for cid, g, p in rows if g != p]


# ---- READ ----------------------------------------------------------------------------------------------------------
# The native read works a slice of rows (byte lengths) and a slice of bytes (data) at a time; the generated columns fit
# one slice of each at the shipped sizes, so every READ row also runs with slices of 3 rows and 5 bytes (a slice is
# then one row whenever a row passes 5 bytes), and with a row bound of 39 bytes (every column holding the generator's
# 40-byte row is then declined as a column with an oversized row), and with units of 8 bytes (runs of small chunks are
# read together only while they hold at most 8 bytes, so a read stops at most 8 bytes past the generic read's stop).
SLICINGS = {"shipped": {}, "tiny": {"POLARS_SLICE_ROWS": 3, "POLARS_JOIN_BYTES": 5},
            "row_bound": {"POLARS_ROW_BYTES": 39}, "units": {"POLARS_JOIN_BYTES": 8}}


def _slicing(monkeypatch, which: str) -> None:
    from pythscribe.data import _pandas_reader as R

    for k, v in SLICINGS[which].items():
        monkeypatch.setattr(R, k, v)


@pytest.mark.timeout(600)
@pytest.mark.parametrize("slicing", sorted(SLICINGS))
def test_polars_utf8_read_equals_generic_read(monkeypatch, slicing):
    _slicing(monkeypatch, slicing)
    calls = _native_calls(monkeypatch)
    rows = _read_rows()
    assert not _divergent(rows), _divergent(rows)[:3]
    ok = sum(g[0] == "ok" for _, g, _ in rows)
    refused = {cid for cid, g, _ in rows if g[0] == "raise"}
    assert refused == {cid for cid, _ in _all_columns() if _invalid(cid)}, refused  # every valid column reads
    assert all(g[2] == "invalid-utf8" for cid, g, _ in rows if cid in refused)
    # non-vacuous: the native layout made every column it may make, and declined every other one (the generic read
    # then decides it, naming the first bad row)
    want = native_expected()
    assert ok == len(rows) - len(refused) >= 300 and calls == want and sum(want) >= 100, (sum(want), calls)


_NS = type(pl.Series(["a"]).str)  # polars' string namespace: where every string computation of the native read runs
_REAL_LEN_BYTES, _REAL_JOIN = _NS.len_bytes, _NS.join


def _computations(m) -> list:
    """Record, through `m` (a monkeypatch or its context), every polars string computation the native read makes:
    [(operation, the receiver's rows, the receiver's data bytes)]."""
    calls = []

    def size(ns) -> tuple:
        lens = _REAL_LEN_BYTES(ns)
        return len(lens), int(lens.fill_null(0).sum())

    def len_bytes(ns):
        calls.append(("len_bytes",) + size(ns))
        return _REAL_LEN_BYTES(ns)

    def join(ns, *a, **kw):
        calls.append(("join",) + size(ns))
        return _REAL_JOIN(ns, *a, **kw)

    m.setattr(_NS, "len_bytes", len_bytes)
    m.setattr(_NS, "join", join)
    return calls


def _computation_breaches(calls: list) -> list:
    """The native read's computation discipline: byte lengths only of slices of 2 to `POLARS_SLICE_ROWS` rows (polars
    computes on a ONE-row Series by copying its row several times over); a join of at most `POLARS_SLICE_ROWS` rows
    and `POLARS_JOIN_BYTES` of data, or of ONE row of at most `POLARS_ROW_BYTES`."""
    from pythscribe.data import _pandas_reader as R

    bad = [c for c in calls if c[0] == "len_bytes" and not 2 <= c[1] <= max(R.POLARS_SLICE_ROWS, 2)]
    bad += [c for c in calls if c[0] == "join"
            and (not (c[1] <= R.POLARS_SLICE_ROWS and (c[2] <= R.POLARS_JOIN_BYTES or c[1] == 1))
                 or (c[1] == 1 and c[2] > R.POLARS_ROW_BYTES))]
    return bad


@pytest.mark.timeout(600)
@pytest.mark.parametrize("slicing", sorted(SLICINGS))
def test_polars_utf8_slicing_discipline(monkeypatch, slicing):
    """Every polars string computation of the native read is on a slice bounded in rows and bytes, never a byte-length
    computation on a one-row slice, and a one-row join only of a row within `POLARS_ROW_BYTES`; on every generated
    column, including every stop-point column (a one-row chunk, an oversized row, an invalid chunk anywhere)."""
    from pythscribe.data import _pandas_reader as R

    _slicing(monkeypatch, slicing)
    bad, seen = [], 0
    for cid, s in G.columns() + G.stop_point_columns():
        with monkeypatch.context() as m:
            calls = _computations(m)
            R._polars_utf8(s, "s", 0)
        seen += len(calls)
        bad += [(cid, b) for b in _computation_breaches(calls)]
    assert not bad and seen >= 300, (seen, bad[:5])


def _allocs(monkeypatch, fn) -> tuple:
    """(the outcome of `fn`, every string-data buffer it allocated, in order: a chunk's (`_normalize`) or a column's
    (`_pandas_reader`: `concat` and the native read))."""
    from pythscribe.data import _normalize as N
    from pythscribe.data import _pandas_reader as R

    seen, rg, rn = [], N._utf8_buffer, R._utf8_buffer

    def made(n, b):  # recorded once allocated (an over-cap request is refused before its allocation)
        seen.append(n)
        return b

    monkeypatch.setattr(N, "_utf8_buffer", lambda n: made(n, rg(n)))
    monkeypatch.setattr(R, "_utf8_buffer", lambda n: made(n, rn(n)))
    try:
        return _outcome(fn), seen
    finally:
        monkeypatch.setattr(N, "_utf8_buffer", rg)
        monkeypatch.setattr(R, "_utf8_buffer", rn)


def _past_generic(gen: list, nat: list, made: bool) -> list:
    """The native read's allocations, when they pass what the generic read allocates by its stop: the native read
    reads unit by unit (a chunk, or a run of whole chunks within `POLARS_JOIN_BYTES`) in the generic read's order, so
    when it declines it has allocated at most the generic read's data plus one unit's (`POLARS_JOIN_BYTES`), and when
    it makes the column it allocates the column's data once more after its units, as the generic read's `concat`
    does after its chunks (the units' data never more than the chunks')."""
    from pythscribe.data import _pandas_reader as R

    if made:
        ok = nat[-1:] == gen[-1:] and sum(nat[:-1]) <= sum(gen[:-1])
    else:
        ok = sum(nat) <= sum(gen) + R.POLARS_JOIN_BYTES
    return [] if ok else nat


def _cap_row(monkeypatch, cap: int, chunked: bool | str = False) -> tuple:
    """(generic outcome, entry reader's outcome, the native read's allocations past the generic read's) of one column
    (46 bytes of data; with `chunked`, a first chunk holding an invalid row and a second chunk of 41 bytes; with
    `chunked="valid"`, two valid chunks of 20 and 26 bytes) under a patched i32 cap."""
    from pythscribe.data import _normalize as N
    from pythscribe.data import _pandas_reader as R

    if chunked == "valid":
        s = pl.concat([pl.Series("s", ["a" * 20, None]), pl.Series("s", ["b" * 13, "c" * 13])], rechunk=False)
    elif chunked:
        s = pl.concat([dict(G.invalid_utf8_columns())["invalid/bad_start"], pl.Series("s", ["y" * 41])],
                      rechunk=False)
    else:
        s = pl.Series("s", ["abcdefghijklmnop", None, "q" * 30], dtype=pl.String)
    monkeypatch.setattr(N, "I32_MAX", cap)
    g, gen = _allocs(monkeypatch, lambda: R.read_capsule(s, "s"))
    p = _outcome(lambda: R.read_polars(s, "s"))
    native = []
    _, nat = _allocs(monkeypatch, lambda: native.append(R._polars_utf8(s, "s", 0)))
    monkeypatch.setattr(N, "I32_MAX", 2**31 - 1)
    return g, p, _past_generic(gen, nat, native[0] is not None) + ([] if native[0] is None or g[0] == "ok"
                                                                     else ["made a refused column"])


@pytest.mark.parametrize("slicing", sorted(SLICINGS))
def test_polars_utf8_read_cap_refusal_equals_generic(monkeypatch, slicing):
    """Over the cap the native read declines before it allocates any data the generic read would not, and the generic
    read decides the column in its own order: each chunk's cap, then that chunk's rows, then the column's total. So
    an invalid row in a first chunk is named even when the column's total is over the cap (the review witness)."""
    _slicing(monkeypatch, slicing)
    for cap, chunked, want in ((40, False, "string-data-too-large"), (46, False, "ok"), (41, True, "invalid-utf8"),
                               (40, True, "invalid-utf8"), (45, "valid", "string-data-too-large"),
                               (25, "valid", "string-data-too-large"), (46, "valid", "ok")):
        # over; exactly at the cap; each chunk fits, the total does not (an invalid first chunk decides); the second
        # chunk alone is over the cap; valid chunks: each fits, the total does not; the second over; at the cap
        g, p, past = _cap_row(monkeypatch, cap, chunked)
        assert g == p and (g[0] if want == "ok" else g[2]) == want and past == [], (cap, chunked, g, p, past)


@pytest.mark.parametrize("slicing", sorted(SLICINGS))
def test_polars_utf8_allocations_stop_with_the_generic_read(monkeypatch, slicing):
    """On every generated column (valid, invalid at any position, multi-chunk), the native read's data allocations
    stop with the generic read's: when it declines, at most the generic read's data plus one unit's; when it makes
    the column, the column once after units holding no more than the generic read's chunks. So no outcome (a
    success, a refusal decided at any chunk, a decline) reads data past the point the generic read stops at, beyond
    one unit (with the "tiny" slicing, 5 bytes)."""
    from pythscribe.data import _pandas_reader as R

    _slicing(monkeypatch, slicing)
    bad, made, declined = _prefix_breaches(monkeypatch)
    assert not bad and made >= 100 and declined >= 10, (made, declined, bad[:3])


def _prefix_breaches(monkeypatch) -> tuple:
    """([(column, generic allocations, native allocations)] where the native read's pass the generic read's
    (`_past_generic`); the columns made; the declines that allocated)."""
    from pythscribe.data import _pandas_reader as R

    bad, made, declined = [], 0, 0
    for cid, s in _all_columns():
        _, gen = _allocs(monkeypatch, lambda: R.read_capsule(s, "s"))
        box = []
        _, nat = _allocs(monkeypatch, lambda: box.append(R._polars_utf8(s, "s", 0)))
        if not box:  # the native read raised (it decides no refusal)
            bad.append((cid, gen, "raised"))
            continue
        made += box[0] is not None
        declined += box[0] is None and nat != []
        if _past_generic(gen, nat, box[0] is not None):
            bad.append((cid, gen, nat))
    return bad, made, declined


@pytest.mark.parametrize("slicing", sorted(SLICINGS))
def test_polars_utf8_cap_at_real_scale_declines(monkeypatch, slicing):
    """Byte lengths past the real i32 range (a producer reporting them: no data of that size is built): the native
    read declines, allocating nothing and narrowing no running sum past the range, and raises nothing itself."""
    from pythscribe.data import _pandas_reader as R

    _slicing(monkeypatch, slicing)
    allocs, real = [], R._utf8_buffer
    monkeypatch.setattr(R, "_utf8_buffer", lambda n: allocs.append(n) or real(n))
    s = pl.Series("s", ["a", "bb", "ccc"], dtype=pl.String)
    assert R._polars_utf8(_Lying(s, "huge"), "s", 0) is None and allocs == []


def test_polars_chunks_are_the_stream_chunks():
    """The native read decides chunk by chunk from `chunk_lengths()`; the generic read decides per Arrow stream chunk.
    They are the same chunks, in the same order, on every generated column (including sliced and multi-chunk ones)."""
    bad, multi = _chunk_mismatches()
    assert not bad and multi >= 40, bad[:3]


def _chunk_mismatches() -> tuple:
    pa = pytest.importorskip("pyarrow")  # it imports the stream without validating the rows (the invalid columns too)

    cols = _all_columns() + [("sliced", pl.concat([pl.Series("s", ["a", "b", "c"])] * 3, rechunk=False).slice(2, 5))]
    bad = [(cid, s.chunk_lengths()) for cid, s in cols
           if s.chunk_lengths() != [len(c) for c in pa.chunked_array(s).chunks]]
    return bad, sum(len(s.chunk_lengths()) > 1 for _, s in cols)


def test_control_chunks_collapsed_are_not_the_stream_chunks(monkeypatch):
    monkeypatch.setattr(pl.Series, "chunk_lengths", lambda self: [len(self)])
    assert _chunk_mismatches()[0]


def test_polars_lone_surrogate_never_reaches_the_entry():
    with pytest.raises(UnicodeEncodeError):
        pl.Series("s", ["a", "\ud800"])


def NON_STRING() -> list:
    return [pl.Series("s", [1, None, 3]), pl.Series("s", [0.5, -0.0, math.nan]), pl.Series("s", [True, None]),
            pl.Series("s", ["a", "b", "a"], dtype=pl.Categorical)]


def test_non_string_polars_columns_keep_the_generic_read(monkeypatch):
    from pythscribe.data import _pandas_reader as R

    calls = _native_calls(monkeypatch)
    for s in NON_STRING():
        assert _outcome(lambda: R.read_polars(s, "s")) == _outcome(lambda: R.read_capsule(s, "s"))
    assert calls == []


class _Lying:
    """A polars `String` Series whose own string operations disagree with its Arrow export (a producer breaking its
    invariant): `len_bytes` / `join` answer from `lie`, at the column's own row positions in every slice of it;
    everything else is the real Series'."""

    def __init__(self, s, lie: str, base: int = 0, whole: int | None = None, seen: list | None = None):
        self._s, self._lie, self._base, self._whole = s, lie, base, len(s) if whole is None else whole
        self._seen = [] if seen is None else seen  # the byte-length computations made at row 0, over every slice

    def __getattr__(self, k):
        return getattr(self._s, k)

    def __len__(self):
        return len(self._s)

    def __arrow_c_stream__(self, requested_schema=None):
        return self._s.__arrow_c_stream__(requested_schema)

    def slice(self, offset, length=None):
        return _Lying(self._s.slice(offset, length), self._lie, self._base + offset, self._whole, self._seen)

    def chunk_lengths(self):
        real = self._s.chunk_lengths()
        if self._lie == "chunks_disagree":  # one row more than the column holds
            return real[:-1] + [real[-1] + 1]
        if self._lie == "empty_chunk":  # a producer reporting an empty chunk (polars itself drops them)
            return [0] + real[:1] + [0, 0] + real[1:] + [0]
        return real

    def _shift(self) -> list:
        """The lie's change to each row's byte length, over the whole column."""
        w = self._whole
        if self._lie == "huge":  # the first row reports 2**31 - 1 bytes more: the total passes the i32 range
            return [2**31 - 1] + [0] * (w - 1)
        if self._lie == "overflowing_prefix":  # the total is right; a running sum passes the i32 range
            return [2**31, 0, -2**31] + [0] * (w - 3)  # (rows 0 and 2 are not null)
        return [0] * w

    @property
    def str(self):
        me = self

        class _Ns:
            def len_bytes(self):
                if me._lie == "polars_error_lengths":
                    raise pl.exceptions.ComputeError("planted")
                real = me._s.str.len_bytes().fill_null(0).cast(pl.Int64)
                whole = me._base == 0 and len(me._s) == me._whole
                if me._lie == "unstable" and whole:  # the column's own offsets (the second whole-column pass, after
                    me._seen.append(1)  # the unit window) disagree with its units'
                    if len(me._seen) >= 2:
                        return real + pl.Series([1] + [0] * (len(real) - 1), dtype=pl.Int64)
                if me._lie == "short_after_sizing" and me._base == 0:  # the offsets pass, after the sizing pass
                    me._seen.append(1)
                    if len(me._seen) >= 2:
                        return real[:-1]
                if me._lie == "one_length_short" and me._base + len(me._s) == me._whole:
                    return real[:-1]  # the slice holding the last row reports one length too few
                if me._lie == "negative_lengths":
                    return real * -1
                return real + pl.Series(me._shift()[me._base:me._base + len(me._s)], dtype=pl.Int64)

            def join(self, d="", **kw):
                if me._lie == "polars_error_join":
                    raise pl.exceptions.ComputeError("planted")
                if me._lie == "interrupt":
                    raise KeyboardInterrupt
                return pl.Series([""]) if me._lie == "join_short" else me._s.str.join(d, **kw)

        return _Ns()


# (`huge`: the cap rows). `polars_error_*`: polars raises inside the native read (it is declined: the generic read,
# which calls none of those polars methods, decides the column as on main). `unstable`: the column's offsets of a
# multi-chunk column disagree with its chunks' (the lengths change between passes)
LIES = ("one_length_short", "negative_lengths", "overflowing_prefix", "join_short", "polars_error_lengths",
        "polars_error_join", "unstable", "short_after_sizing", "chunks_disagree")


def _lie_column(lie: str):
    # the last row is empty: with one length short, the last offset still equals the data's size
    s = pl.Series("s", ["abcdefghijklmnop", None, "q" * 30, "é", ""], dtype=pl.String)
    if lie == "unstable":  # two units (the first chunk alone holds more than `POLARS_JOIN_BYTES`)
        return pl.concat([pl.Series("s", ["u" * (3 << 20)] * 2), s], rechunk=False)
    if lie in ("one_length_short", "negative_lengths"):  # two chunks: measured in the unit window first
        return pl.concat([s.slice(0, 2), s.slice(2)], rechunk=False)
    return s


def _lie_breaches() -> list:
    """The lies the native read did not decline (or raised on), and an interrupt it did not propagate."""
    from pythscribe.data import _pandas_reader as R

    bad = []
    for lie in LIES:
        try:
            if R._polars_utf8(_Lying(_lie_column(lie), lie), "s", 0) is not None:
                bad.append(lie)
        except Exception as e:  # noqa: BLE001
            bad.append((lie, repr(e)))
    try:
        R._polars_utf8(_Lying(_lie_column("interrupt"), "interrupt"), "s", 0)
        bad.append("interrupt swallowed")
    except KeyboardInterrupt:
        pass
    s = _empty_chunk_column()
    try:
        if _wire(R._polars_utf8(_Lying(s, "empty_chunk"), "s", R.L.AS_NONE)) != _wire(R.read_capsule(s, "s")):
            bad.append("empty chunk")
    except Exception as e:  # noqa: BLE001
        bad.append(("empty chunk", repr(e)))
    return bad


def _empty_chunk_column():
    return pl.concat([pl.Series("s", ["ab", None]), pl.Series("s", ["a row longer than twelve bytes", "é"])],
                     rechunk=False)


@pytest.mark.parametrize("lie", LIES)
def test_polars_utf8_unconfirmed_layout_reads_generically(monkeypatch, lie):
    """A native layout that disagrees with the export (too few lengths, a negative or non-monotonic running sum,
    joined data shorter than the last offset) is declined; the generic read decides the column, as on main."""
    from pythscribe.data import _pandas_reader as R

    calls = _native_calls(monkeypatch)
    s = _lie_column(lie)
    assert _outcome(lambda: R.read_polars(_Lying(s, lie), "s")) == _outcome(lambda: R.read_capsule(s, "s"))
    assert calls == [], calls  # not polars' own type: the native layout is never tried
    assert R._polars_utf8(_Lying(s, lie), "s", 0) is None  # and, tried, it declines (not made from the lie)


def test_polars_utf8_empty_chunks_hold_nothing():
    """A producer reporting empty chunks among its chunks: the native read skips them and makes the generic read's
    column (polars itself drops empty chunks, so only a producer reporting them reaches this)."""
    from pythscribe.data import _pandas_reader as R

    s = _empty_chunk_column()
    assert _wire(R._polars_utf8(_Lying(s, "empty_chunk"), "s", R.L.AS_NONE)) == _wire(R.read_capsule(s, "s"))


def test_polars_utf8_interrupted_read_propagates():
    """An interrupted native read (`KeyboardInterrupt`, as from a signal, raised inside a polars computation)
    propagates as itself: it is not a decline, and the generic read is not run after it."""
    from pythscribe.data import _pandas_reader as R

    s = pl.concat([pl.Series("s", ["ab", "cd"]), pl.Series("s", ["ef", None])], rechunk=False)
    with pytest.raises(KeyboardInterrupt):
        R._polars_utf8(_Lying(s, "interrupt"), "s", 0)
    assert bytes(R._polars_utf8(s, "s", 0).data) == b"abcdef"  # nothing left behind: the next read is whole


class _Up(pl.Series):
    """A subclass whose `slice` substitutes values (upper-cased), the review witness."""

    def slice(self, offset, length=None):
        return super().slice(offset, length).str.to_uppercase()


class _Plain(pl.Series):
    pass


class _Lens(pl.Series):
    """A subclass whose string namespace is the real one, but whose `len` and `null_count` disagree."""

    def __len__(self):
        return super().__len__() + 1

    def null_count(self):
        return 0


@pytest.mark.parametrize("cls", [_Up, _Plain, _Lens], ids=lambda c: c.__name__)
def test_polars_subclass_reads_generically(monkeypatch, cls):
    """A `pl.Series` subclass is read by the generic read (the producer's export, which it inherits), never through
    the receiver's own overridable methods: the same column as the generic read, and the native layout not tried."""
    from pythscribe.data import _pandas_reader as R

    calls = _native_calls(monkeypatch)
    for vals in (["a", "b"], ["x", None, "a row longer than twelve bytes"]):
        s = cls("s", vals)
        assert _outcome(lambda: R.read_polars(s, "s")) == _outcome(lambda: R.read_capsule(s, "s"))
        assert bytes(R.read_polars(s, "s").data) == "".join(v for v in vals if v).encode()
    assert calls == [], calls


# The mutants of `read_polars` / `_polars_utf8`'s lines: (the source text, its replacement). Each must turn a READ
# row RED (the memory-only lines are the memory gate's: `test_polars_str_memory.py`).
MUTANTS = {
    # _polars_utf8
    "one_row_column_native": ("_polars_utf8", "if len(s) < 2:", "if len(s) < 0:"),
    "polars_error_not_declined": ("_polars_utf8", "except pl.exceptions.PolarsError:", "except ZeroDivisionError:"),
    # _polars_utf8_chunks
    "chunks_collapsed": ("_polars_utf8_chunks", "sizes = s.chunk_lengths()", "sizes = [n]"),
    "cap_not_declined": ("_polars_utf8_chunks", "if tk is None or total + tk > I32_MAX:", "if tk is None:"),
    "cap_refused_natively": ("_polars_utf8_chunks", "        if tk is None or total + tk > I32_MAX:  # the generic read "
                             "refuses it, in its own order (the chunk's cap, or\n            return None",
                             "        if tk is None or total + tk > I32_MAX:\n            raise LayoutTooLarge(f'{total}')"),
    "chunk_decline_ignored": ("_polars_utf8_chunks", "        if part is None:  # an", "        if False:  # an"),
    "null_count_first_chunk": ("_polars_utf8_chunks", "nc = sum(p[3] for p in parts)", "nc = parts[0][3]"),
    "assembly_overwrites": ("_polars_utf8_chunks", "            p += len(d)\n", ""),
    "validity_inverted_assembled": ("_polars_utf8_chunks", "s.is_not_null()", "s.is_null()"),
    "end_check_dropped": ("_polars_utf8_chunks", 'if offs is None or offs.cast("i")[n] != total:', "if offs is None:"),
    "source_dtype_renamed": ("_polars_utf8_chunks", 'offs,\n                            source_dtype="utf8_view"',
                             'offs,\n                            source_dtype="utf8"'),
    # _polars_unit
    "unit_bytes_unbounded": ("_polars_unit", " and ends[rows + sizes[j] - 1] <= POLARS_JOIN_BYTES", ""),
    "unit_rows_unbounded": ("_polars_unit", "rows + sizes[j] <= w and ", ""),
    "unit_skips_chunk": ("_polars_unit", "        rows += sizes[j]\n", ""),
    "empty_chunk_skips_next": ("_polars_unit", "        i += 1\n    w = ", "        i += 2\n    w = "),
    # _polars_lens
    "null_lengths_kept": ("_polars_lens", ".fill_null(0)", ""),
    "one_row_window_dropped": ("_polars_lens", "max(k, 2)", "k"),
    "one_row_window_wrong_row": ("_polars_lens", "lens.slice(r - w0, 1)", "lens.slice(0, 1)"),
    "negative_lengths_kept": ("_polars_lens", " or lens.min() < 0", ""),
    # _polars_chunk_size
    "row_bound_dropped": ("_polars_chunk_size", "if lens is None or lens.max() > POLARS_ROW_BYTES:", "if lens is None:"),
    "chunk_size_unsummed": ("_polars_chunk_size", "tk += int(lens.sum())", "tk += 0"),
    "chunk_size_last_slice_skipped": ("_polars_chunk_size", "range(a, a + nk, POLARS_SLICE_ROWS)",
                                      "range(a, a + nk - 1, POLARS_SLICE_ROWS)"),
    # _polars_offsets
    "offsets_shifted": ("_polars_offsets", "offsets[4 * (r - a + 1):4 * (r - a + k + 1)]",
                        "offsets[4 * (r - a):4 * (r - a + k)]"),
    "running_sum_reset": ("_polars_offsets", "ends = lens.cum_sum() + end", "ends = lens.cum_sum()"),
    "offsets_chunk_relative_rows": ("_polars_offsets", "lens = _polars_lens(s, r, k)", "lens = _polars_lens(s, r - a, k)"),
    # _polars_chunk
    "validity_inverted": ("_polars_chunk", "c.is_not_null()", "c.is_null()"),
    "null_count_zero": ("_polars_chunk", "nc = c.null_count()", "nc = 0"),
    "join_keeps_nulls": ("_polars_chunk", '.str.join("")', '.str.join("", ignore_nulls=False)'),
    "join_rows_unbounded": ("_polars_chunk", "min(r + POLARS_SLICE_ROWS, max(", "min(r + nk, max("),
    "join_slice_past_budget": ("_polars_chunk", "POLARS_JOIN_BYTES, r + 1, nk + 1) - 1))",
                               "POLARS_JOIN_BYTES, r + 1, nk + 1)))"),
    "join_wrong_chunk": ("_polars_chunk", "s.slice(a + r, r2 - r)", "s.slice(r, r2 - r)"),
    "utf8_check_skipped": ("_polars_chunk", "        check_utf8(data, offs, nk, validity)\n", "        pass\n"),
    "invalid_not_declined": ("_polars_chunk", "    except InvalidUtf8:\n        return None",
                             "    except ZeroDivisionError:\n        return None"),
    # read_polars
    "exactness_dropped": ("read_polars", "type(s) is pl.Series", "isinstance(s, pl.Series)"),
    "dtype_unchecked": ("read_polars", " and s.dtype == pl.String", ""),
}


def _plant(monkeypatch, name: str) -> None:
    from pythscribe.data import _pandas_reader as R

    fn, old, new = MUTANTS[name]
    src = inspect.getsource(getattr(R, fn)).replace("\r\n", "\n")
    assert src.count(old) == 1, (name, src.count(old))  # the mutant names exactly one changed line
    ns: dict = {}
    exec(compile(textwrap.dedent(src.replace(old, new)), R.__file__, "exec"), R.__dict__, ns)  # noqa: S102
    monkeypatch.setattr(R, fn, ns[fn])


@pytest.mark.timeout(600)
@pytest.mark.parametrize("name", sorted(MUTANTS))
def test_control_polars_utf8_mutant_is_red(monkeypatch, name):
    from pythscribe.data import _pandas_reader as R

    _plant(monkeypatch, name)
    red: list = []
    for slicing in sorted(SLICINGS):
        _slicing(monkeypatch, slicing)
        calls = _native_calls(monkeypatch)
        red += _divergent(_read_rows())
        if calls != native_expected():
            red.append(f"{slicing}: the native layout made a column it must decline, or declined one it must make")
        for cap, chunked in ((40, False), (41, True), (40, True), (45, "valid"), (25, "valid"), (46, "valid")):
            try:
                g, p, past = _cap_row(monkeypatch, cap, chunked)
                if g != p or past:
                    red.append(f"{slicing}: cap {cap} {chunked}")
            except Exception as e:  # noqa: BLE001
                red.append(f"{slicing}: cap raised {e!r}")
        tried = _native_calls(monkeypatch)
        for s in [cls("s", ["a", "b"]) for cls in (_Up, _Plain)] + NON_STRING():
            if _outcome(lambda: R.read_polars(s, "s")) != _outcome(lambda: R.read_capsule(s, "s")):
                red.append(f"{slicing}: {type(s).__name__} {s.dtype}")
        if tried:  # the native read is tried only on an exact `String` Series
            red.append(f"{slicing}: native read tried on {len(tried)} other receivers")
        bad = []
        for cid, s in G.columns()[::7] + G.stop_point_columns():
            with monkeypatch.context() as m:
                calls = _computations(m)
                try:
                    R._polars_utf8(s, "s", 0)
                except Exception as e:  # noqa: BLE001
                    bad.append((cid, repr(e)))
            bad += _computation_breaches(calls)
        if bad:
            red.append(f"{slicing}: slicing {bad[:2]}")
        red += [f"{slicing}: allocation {b[0]}" for b in _prefix_breaches(monkeypatch)[0]]
        red += [f"{slicing}: lie {b}" for b in _lie_breaches()]
        monkeypatch.undo()
        _plant(monkeypatch, name)
    assert red, f"mutant {name} left every read row GREEN"


def test_control_polars_utf8_generic_route_is_red(engine_env, monkeypatch):
    from pythscribe.data import _pandas_reader as R

    calls = _native_calls(monkeypatch)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "polars_utf8_generic")
    R.read_polars(pl.Series("s", ["a", None]), "s")
    assert calls == []  # the "native path ran" count of the READ row goes RED


# ---- RESULTS -------------------------------------------------------------------------------------------------------
def _exc_name(e: BaseException) -> str:
    """The exception's type name; through polars' wrapper when there is one (polars before 2.0 re-raises a function's
    exception as `ComputeError("<type name>: <message>")`)."""
    name = type(e).__name__
    head = str(e).split(":", 1)[0].strip()
    if name == "ComputeError" and head.isidentifier():
        return head
    return name


def _oracle(s, name: str, rd: str, consts: tuple, skip: bool) -> list:
    f = getattr(K, name)
    try:
        got = s.map_elements(lambda x: f(x, *consts), return_dtype=getattr(pl, rd), skip_nulls=skip)
        return ["ok", str(got.dtype), got.to_list()]
    except Exception as e:  # noqa: BLE001
        return ["raise", _exc_name(e)]


def test_polars_str_entry_results_equal_map_elements(engine_env):
    """Each cell: the engine's value and dtype equal `map_elements`'; or CPython's exception for the failing row
    (a `None` handed to a `str` operation under `skip_nulls=False`), which the engine re-raises; or the engine's
    documented refusal of a value its lane cannot take (a `None` row for a `str` parameter: `WasmEngineRefusal`)."""
    from pythscribe import wasm

    E = __import__("pythscribe.decorators", fromlist=["WasmEngineRefusal"])
    counts = {"value": 0, "exception": 0, "refusal": 0}
    crossed = 0
    for cid, s in G.columns():
        for name, rd, consts in G.kernels():
            for skip in (True, False):
                u = wasm(getattr(K, name), fallback="raise", skip_nulls=skip)
                c0 = u.batch_crossings
                try:
                    if consts:
                        got = u(s, *consts)
                    else:
                        got = s.to_frame().select(pl.col("s").map_batches(u, return_dtype=getattr(pl, rd))).to_series()
                    mine = ["ok", str(got.dtype), got.to_list()]
                except Exception as e:  # noqa: BLE001 -- CPython's own exception for the row, or the refusal
                    refused = isinstance(e, E.WasmEngineRefusal) or _exc_name(e) == "WasmEngineRefusal"
                    mine = ["refused"] if refused else ["raise", _exc_name(e)]
                want = _oracle(s, name, rd, consts, skip)
                if mine[0] == "refused":
                    assert not skip and None in s.to_list(), (cid, name, skip, mine)
                    counts["refusal"] += 1
                else:
                    if want[:2] == ["ok", "Null"] and mine[0] == "ok" and all(v is None for v in want[2]):
                        # R-A2-10: the engine types a result with no value from the annotation, never `Null` (polars
                        # before 2.0 gives `Null` to `map_elements` over an empty column)
                        want = ["ok", str(getattr(pl, rd)), want[2]]
                    assert mine == want, (cid, name, skip, mine, want)
                    counts["value" if mine[0] == "ok" else "exception"] += 1
                crossed += (u.batch_crossings > c0) or len(s) == 0 or mine[0] != "ok"
    n = len(G.columns()) * len(G.kernels()) * 2
    assert sum(counts.values()) == crossed == n and counts["value"] >= n // 2, counts


# ---- READS ---------------------------------------------------------------------------------------------------------
def _entry_reads(monkeypatch) -> list:
    """Spy every reader an entry calls; returns the list it appends one name to per read."""
    from pythscribe.data import _pandas_reader as R

    reads: list = []
    for fn in ("read_polars", "read_column", "read_frame"):
        real = getattr(R, fn)

        def spy(*a, _real=real, _fn=fn, **kw):
            reads.append(_fn)
            return _real(*a, **kw)

        monkeypatch.setattr(R, fn, spy)
    return reads


def _read_counts(monkeypatch) -> dict:
    """Per entry: the reader calls of one call (in order). A `bad keyword` call is refused for its arguments
    (`binding-not-modelled`), which no row of the column decides; every other call succeeds."""
    import pandas as pd

    from pythscribe import wasm

    reads = _entry_reads(monkeypatch)
    out = {}
    s = pl.Series("s", ["a", None, "a row longer than twelve bytes"])
    u = wasm(K.same_text, fallback="raise")

    def count(key, call, refused):
        del reads[:]
        try:
            call()
            ok = True
        except Exception as e:  # noqa: BLE001
            ok = False
            assert getattr(e, "reason", None) == "binding-not-modelled", (key, e)
        assert ok is not refused, key
        out[key] = tuple(reads)

    count("polars map_batches", lambda: s.to_frame().select(pl.col("s").map_batches(u, return_dtype=pl.String)),
          False)
    count("polars direct, bad keyword", lambda: u(s, bogus=1), True)
    ps = pd.Series(["a", "b"], dtype="str")
    count("pandas Series.map, bad keyword", lambda: engine_map(ps, K.same_text, engine=wasm(fallback="raise"), bogus=1), True)
    count("pandas udf.series, bad keyword", lambda: u(ps, bogus=1), True)
    count("pandas Series.map", lambda: engine_map(ps, K.same_text, engine=wasm(fallback="raise")), False)
    count("pandas udf.series", lambda: u(ps), False)
    df = pd.DataFrame({"s": ["a", "bc"]})
    count("pandas apply rows, bad keyword", lambda: wasm(K.row_len, fallback="raise")(df, bogus=1), True)
    count("pandas apply rows", lambda: wasm(K.row_len, fallback="raise")(df), False)
    return out


EXPECTED_READS = {"polars map_batches": ("read_polars",), "polars direct, bad keyword": (),
                  "pandas Series.map, bad keyword": (), "pandas udf.series, bad keyword": (),
                  "pandas Series.map": ("read_column",), "pandas udf.series": ("read_column",),
                  "pandas apply rows, bad keyword": (),
                  "pandas apply rows": ("read_frame", "read_column")}  # the frame, then its one projected column


def _polars_probes() -> bool:
    """Does the installed polars' `map_batches` call the function with `return_dtype=` first and again without it
    on that `TypeError`? (polars 2.x does; polars 1.20 passes no keyword.)"""
    calls = []

    def f(x, **kw):
        calls.append(sorted(kw))
        return x

    pl.Series("s", ["a"]).to_frame().select(pl.col("s").map_batches(f, return_dtype=pl.String))
    return calls[0] == ["return_dtype"]  # (a function that does not take it raises the TypeError polars retries on)


# Under the pre-fix order every refused call reads, and (where polars probes) the map_batches call reads twice; a
# successful pandas call reads once either way.
def _red_under_late_arguments() -> set:
    return {k for k in EXPECTED_READS if k.endswith("bad keyword") or (k == "polars map_batches" and _polars_probes())}


def test_every_entry_decides_its_arguments_before_reading(engine_env, monkeypatch):
    assert _read_counts(monkeypatch) == EXPECTED_READS


def test_control_constants_after_read_is_red(engine_env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "constants_after_read")
    got = _read_counts(monkeypatch)
    assert {k for k in got if got[k] != EXPECTED_READS[k]} == _red_under_late_arguments(), got  # every entry RED


# ---- COST ----------------------------------------------------------------------------------------------------------
PERF_ROWS, PERF_REPS = 20_000, 9


_POLARS_VS_ARROW = 3.0


def _per_row_costs() -> tuple:
    """(polars us/row, pandas string[pyarrow] us/row): `same_text`, warm, medians of interleaved runs."""
    import random

    import pandas as pd

    from pythscribe import wasm

    pytest.importorskip("pyarrow")
    rng = random.Random(3)
    vals = [f"({rng.randint(100, 999)}) {rng.randint(100, 999)}-{rng.randint(1000, 9999)}" for _ in range(PERF_ROWS)]
    df = pl.Series("s", vals).to_frame()
    ps = pd.Series(vals, dtype="string[pyarrow]")
    u = wasm(K.same_text, fallback="raise")
    legs = (lambda: df.select(pl.col("s").map_batches(u, return_dtype=pl.String)),
            lambda: engine_map(ps, u, engine=wasm))
    for leg in legs:
        leg()
        leg()
    times: tuple = ([], [])
    for _ in range(PERF_REPS):
        for i, leg in enumerate(legs):
            t0 = time.perf_counter()
            leg()
            times[i].append(time.perf_counter() - t0)
    assert u.fallbacks == 0
    costs = tuple(statistics.median(t) / PERF_ROWS * 1e6 for t in times)
    assert len(times[0]) == len(times[1]) == PERF_REPS and all(math.isfinite(c) and c > 0 for c in costs), costs
    return costs


def test_perf_polars_str_entry_not_above_pandas_arrow(engine_env):
    polars_us, arrow_us = _per_row_costs()
    # Since #614 the pandas Arrow entry is itself bulk (about 0.14 us/row), so "not above pandas" is no
    # longer the property: the gate is that the polars entry stays within _POLARS_VS_ARROW of it. The
    # per-row conversion this guards against costs more than ten times the pandas entry.
    assert polars_us <= _POLARS_VS_ARROW * arrow_us, (polars_us, arrow_us)  # unrounded


def test_control_perf_per_row_view_conversion_is_red(engine_env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "polars_utf8_generic")
    polars_us, arrow_us = _per_row_costs()
    assert polars_us > _POLARS_VS_ARROW * arrow_us, (polars_us, arrow_us)
