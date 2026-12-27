"""Spine M2 (plan 2.4, R-A2-4, R-A2-6): layout normalisation is value-preserving and the batch writer /
reference reader round-trip -- V-A2-2 (the pure-Python legs; the pandas/polars frame legs are in
test_m2_observe.py), the committed golden batch, and V-XU2-2 (the 96-byte OutRecord).

Paired controls: offset-not-rebased, MSB-first bitmap (row 9, the second bitmap byte), the
utf8_view long-string branch reading the inline prefix only, out_record_72 and unsigned-lane. Each is
pinned by an explicit witness (Hypothesis `@example` or a SPOT), so a control never depends on the
search finding it.
"""
from __future__ import annotations

import json
import math
import re
import struct
from array import array
from contextlib import contextmanager
from pathlib import Path

import pytest
from hypothesis import example, given, settings, strategies as st

from pythscribe.data import _normalize as N
from pythscribe.data import layout as L

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = Path(__file__).with_name("golden")
SETTINGS = settings(max_examples=500, derandomize=True, deadline=None)


def assert_red(check, *mutants):
    check()
    for m in mutants:
        with m():
            try:
                check()
            except (Exception, pytest.fail.Exception):
                continue
            raise AssertionError(f"mutant {m.__name__} stayed GREEN")


@contextmanager
def patched(mod, name, fn):
    with pytest.MonkeyPatch.context() as m:
        m.setattr(mod, name, fn)
        yield


# ------------------------------------------------------------------------------------- bitmaps
bits = st.lists(st.booleans(), min_size=0, max_size=80)


def _check_rebase(flags, offset):
    buf = N.pack_bits(flags)
    n = len(flags) - offset
    out = N.rebase_bitmap(buf, offset, n)
    assert [N.bit_is_set(out, i) for i in range(n)] == flags[offset:]
    assert len(out) == (n + 7) // 8 and (n % 8 == 0 or out[-1] >> (n % 8) == 0)  # padding bits zero


@SETTINGS
@given(bits, st.integers(0, 20))
@example([True] * 9 + [False] + [True] * 6, 0)    # row 9 (second byte) null: the MSB-first witness
@example([False, True, True, False, True] * 4, 3)  # a nonzero offset: the offset-not-rebased witness
def test_rebase_bitmap_roundtrip(flags, offset):
    offset = min(offset, len(flags))
    _check_rebase(flags, offset)


def test_bitmap_mutants_red():
    def check():
        _check_rebase([True] * 9 + [False] + [True] * 6, 0)
        _check_rebase([False, True, True, False, True] * 4, 3)

    def msb_pack(flags, length=None):
        flags = list(flags)
        n = len(flags) if length is None else length
        out = bytearray((n + 7) // 8)
        for i in range(n):
            if flags[i]:
                out[i >> 3] |= 0x80 >> (i & 7)
        return bytes(out)

    def no_rebase(buf, offset, length):
        return bytes(buf[: (length + 7) // 8])

    assert_red(check, lambda: patched(N, "pack_bits", msb_pack), lambda: patched(N, "rebase_bitmap", no_rebase))


@SETTINGS
@given(st.lists(st.booleans(), max_size=70))
def test_mask_to_validity(mask):
    v = N.mask_to_validity(mask)
    if not any(mask):
        assert v is None
    else:
        assert [N.bit_is_set(v, i) for i in range(len(mask))] == [not m for m in mask]
        assert N.null_count_of(v, len(mask)) == sum(mask)  # (vi) null_count == -1 is recomputed


# ---------------------------------------------------------------------------------------- strings
texts = st.lists(st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=20), max_size=30)


def _arrow_offsets(strs, width):
    raw = b"".join(s.encode() for s in strs)
    offs, o = [], 0
    for s in strs:
        offs.append(o)
        o += len(s.encode())
    offs.append(o)
    return array("i" if width == 4 else "q", offs).tobytes(), raw


@SETTINGS
@given(texts, st.integers(0, 10), st.sampled_from([4, 8]))
@example(["héllo", "x", "😀😀", ""], 1, 8)
def test_rebase_offsets_and_large_utf8(strs, offset, width):
    offset = min(offset, len(strs))
    raw_offs, data = _arrow_offsets(strs, width)
    offs, start, end = N.rebase_offsets(raw_offs, width, offset, len(strs) - offset)
    o = array("i")
    o.frombytes(offs)
    assert o[0] == 0 and o[-1] == end - start
    got = [data[start:end][o[i]:o[i + 1]].decode() for i in range(len(strs) - offset)]
    assert got == strs[offset:]


def _views(strs):
    views, var = bytearray(), bytearray()
    for s in strs:
        b = s.encode()
        if len(b) <= 12:
            views += struct.pack("<i", len(b)) + b.ljust(12, b"\0")
        else:
            views += struct.pack("<i", len(b)) + b[:4] + struct.pack("<ii", 0, len(var))
            var += b
    return bytes(views), [bytes(var)]


def _check_views(strs, offset):
    views, var = _views(strs)
    n = len(strs) - offset
    offs, data = N.views_to_utf8(views, var, offset, n, None)
    o = array("i")
    o.frombytes(offs)
    assert [bytes(data[o[i]:o[i + 1]]).decode() for i in range(n)] == strs[offset:]


@SETTINGS
@given(texts, st.integers(0, 5))
@example(["short", "a string longer than twelve bytes", "é" * 7], 0)
def test_utf8_view_roundtrip(strs, offset):
    _check_views(strs, min(offset, len(strs)))


def test_utf8_view_long_branch_mutant_red():
    real = N.views_to_utf8

    def prefix_only(views, variadic, offset, length, validity):  # the long branch reads the 4-byte prefix
        offs, data = array("i", [0]), bytearray()
        for i in range(offset, offset + length):
            v = views[16 * i:16 * i + 16]
            k = struct.unpack_from("<i", v)[0]
            data += v[4:4 + min(k, 12)] if k <= 12 else v[4:8]
            offs.append(len(data))
        return offs.tobytes(), bytes(data)

    assert_red(lambda: _check_views(["short", "a string longer than twelve bytes"], 0),
               lambda: patched(N, "views_to_utf8", prefix_only))
    assert real is N.views_to_utf8


def test_dict_indices_and_lone_surrogates():
    out = array("i")
    out.frombytes(N.dict_indices_to_i32(array("I", [0, 3, 1]).tobytes(), "I", 1, 2))
    assert list(out) == [3, 1]
    with pytest.raises(N.LayoutError):
        N.dict_indices_to_i32(array("I", [2**31]).tobytes(), "I", 0, 1)  # (iv) refused, never wrapped
    with pytest.raises(N.InvalidUtf8) as ei:
        N.encode_str_objects(["ok", "\udc80"], [True, True])
    assert ei.value.row == 1
    with pytest.raises(N.InvalidUtf8):
        N.check_utf8(b"\xff", array("i", [0, 1]).tobytes(), 1, None)


# ------------------------------------------------------------------------ writer <-> reader PBT
FLOATS = st.floats(allow_nan=True, allow_infinity=True, width=64)
NAN_BITS = st.sampled_from([0x7FF8000000000000, 0xFFF8000000000000, 0x7FF0000000000001, 0xFFFFFFFFFFFFFFFF])
COLS = st.one_of(
    st.tuples(st.just(L.INT64), st.lists(st.integers(-2**63, 2**63 - 1), max_size=20)),
    st.tuples(st.just(L.INT8), st.lists(st.integers(-128, 127), max_size=20)),
    st.tuples(st.just(L.UINT32), st.lists(st.integers(0, 2**32 - 1), max_size=20)),
    st.tuples(st.just(L.FLOAT64), st.lists(st.one_of(FLOATS, NAN_BITS.map(lambda b: struct.unpack("<d", struct.pack("<Q", b))[0])), max_size=20)),
    st.tuples(st.just(L.BOOL), st.lists(st.booleans(), max_size=20)),
    st.tuples(st.just(L.UTF8), texts),
)


def _bits_of(v):
    return struct.pack("<d", v) if isinstance(v, float) else v


@SETTINGS
@given(st.lists(COLS, min_size=1, max_size=3), st.integers(1, 64), st.data())
def test_writer_reader_roundtrip(spec, k, data):
    base = 8 * k
    n = min(len(vals) for tag, vals in spec)
    cols, expect = [], []
    for j, (tag, vals) in enumerate(spec):
        vals = vals[:n]
        valid = data.draw(st.lists(st.booleans(), min_size=n, max_size=n))
        cols.append(L.from_pylist(f"c{j}", tag, vals, valid, L.AS_NONE))
        expect.append((vals, valid))
    img = L.write_batch(cols, [L.ArgSlot(L.INT64, -4)], base=base)
    got, args = L.read_batch(img, base)
    assert args == [-4]
    for c, (vals, valid) in zip(got, expect):
        assert c.valid == valid and c.null_count == valid.count(False)
        assert [_bits_of(v) for v, ok in zip(c.values, valid) if ok] == [_bits_of(v) for v, ok in zip(vals, valid) if ok]
    # every descriptor and buffer is 8-aligned
    for i in range(len(cols)):
        desc = struct.unpack_from("<12I", img, L.IN_HEADER_SIZE + L.COL_DESC_SIZE * i)
        assert all(p % 8 == 0 for p in (desc[4], desc[5], desc[6], desc[8]))


# ------------------------------------------------------- DICT: a null dictionary value is missing
def _dict_col(indices, index_valid, dict_values, dict_valid):
    vals = L.from_pylist("d.values", L.UTF8, dict_values, dict_valid, L.AS_NONE)
    nc = index_valid.count(False)
    return N.NormalizedColumn("d", L.DICT, L.AS_NONE, len(indices), nc, array("i", indices).tobytes(),
                              N.pack_bits(index_valid) if nc else None, None, vals)


@pytest.mark.parametrize("index_valid,expect_valid", [([True, True, True], [True, False, True]),
                                                      ([True, True, False], [True, False, False])])
def test_dict_null_value_through_valid_index_is_observed_missing(index_valid, expect_valid):
    """fable review SF4 (SPOT, the shipped writer -> the reference reader): a valid index reaching a
    NULL dictionary value is a MISSING row (requirements r2 NIT16), and `ReadColumn.null_count` is the
    OBSERVED missing count, `valid.count(False)` -- not the wire descriptor's index-bitmap count. The
    M3 kernel reader carries the same obligation (validation.md V-A2-2, test obligation TO-SF4).
    Discrimination: the pre-fix reader (null_count taken from the wire descriptor) fails the last
    assertion, and a reader that ignores the dictionary's validity fails the `valid` assertion."""
    col = _dict_col([0, 1, 0], index_valid, ["a", None], [True, False])
    img = L.write_batch([col])
    wire_nc = struct.unpack_from("<12I", img, L.IN_HEADER_SIZE)[3]
    assert wire_nc == index_valid.count(False)  # the wire keeps the index bitmap's own count
    rc = L.read_batch(img, L.ALIGN)[0][0]
    assert rc.valid == expect_valid
    assert rc.values == [v if ok else None for v, ok in zip(["a", None, "a"], expect_valid)]
    assert rc.null_count == expect_valid.count(False) > wire_nc


# ------------------------------------------------------------------------------------ golden batch
def golden_columns(desc):
    cols = []
    for c in desc["columns"]:
        cols.append(L.from_pylist(c["name"], L.TYPE_TAGS[c["type_tag"]], c["values"], c["valid"], c["missing_kind"]))
    args = [L.ArgSlot(L.TYPE_TAGS[a["type_tag"]], a["value"].encode() if a["type_tag"] == "UTF8" else a["value"])
            for a in desc["args"]]
    return cols, args


def test_golden_batch_byte_equal():
    desc = json.loads((GOLDEN / "batch_v1.json").read_text(encoding="utf-8"))
    assert desc["layout"] == L.ARROW_LAYOUT_VERSION
    cols, args = golden_columns(desc)
    img = L.write_batch(cols, args, base=desc["in_ptr"])
    assert img == (GOLDEN / "batch_v1.bin").read_bytes(), "the writer drifted from the committed golden batch"
    got, gargs = L.read_batch(img, desc["in_ptr"])
    assert gargs == [-4, 0.25, "x"]
    assert got[3].values == ["a", "é", None, "😀 long string past 12 bytes"]
    rec = L.OutRecord(**desc["out_record"])
    out = L.encode_out_record(rec)
    assert out == (GOLDEN / "out_record_v1.bin").read_bytes() and len(out) == L.OUT_RECORD_SIZE == 96


# --------------------------------------------------------------------------------------- V-XU2-2
def test_out_record_96_and_signed_lanes():
    def check(size=L.OUT_RECORD_SIZE):
        rec = L.OutRecord(status=L.ST_RAISED, row=7, code=5, kind=(1 << 17) | 3, ctx_str=4096, a=-4,
                          b=(2**31 + 5 << 32) | 9)
        buf = bytearray(L.encode_out_record(rec)) + b"\xca\xfe\xba\xbe"  # a canary after the record
        assert len(buf) == size + 4 and buf[-4:] == b"\xca\xfe\xba\xbe", "canary clobbered at out_ptr+96"
        r = L.decode_out_record(buf)
        assert r.a == -4, "the int lane decodes SIGNED and equals the scalar path's __err_a"
        assert L.array_lane_halves(r.b) == (2**31 + 5, 9)  # the array kind's lane b: unsigned halves
        assert (r.kind, r.ctx_str, r.row) == (rec.kind, 4096, 7)
        assert L.lane_as_float(struct.unpack("<q", struct.pack("<d", -2.5))[0]) == -2.5

    def unsigned_decode(mem, out_ptr=0):
        r = real(mem, out_ptr)
        r.a = r.a & 0xFFFFFFFFFFFFFFFF  # '<Q' / getBigUint64
        return r

    real = L.decode_out_record

    @contextmanager
    def out_record_72():
        with pytest.MonkeyPatch.context() as m:
            m.setattr(L, "OUT_RECORD_SIZE", 72)
            yield

    assert_red(check, lambda: patched(L, "decode_out_record", unsigned_decode), out_record_72)


ABI_RS = ROOT / "crates/pyths_codegen_wasm/src/abi.rs"


def _rs_for(consts: dict) -> str:
    return "\n".join(f'pub const {k}: &str = "{v}";' if isinstance(v, str) else f"pub const {k}: u32 = {v};"
                     for k, v in consts.items())


def test_layout_drift_gate_comparator():
    """The full-tuple drift gate: `layout.py` == the constants `abi.rs` declares. Exercised on a
    synthetic `abi.rs` text (the clean mirror, and the out_record_72 mutant)."""
    mine = L.layout_constants()
    assert L.abi_rs_constants(_rs_for(mine)) == mine
    mutant = dict(mine, OUT_RECORD_SIZE=72)
    assert L.abi_rs_constants(_rs_for(mutant)) != mine  # RED: layout.py 96 != abi.rs 72


def test_layout_matches_abi_rs():
    """Spine M3.2 (flipped from the M2 strict-xfail): `abi.rs` declares the batch layout, and the full tuple --
    every offset, size, status, missing kind, OUT repr tag and type tag -- equals `layout.py`'s."""
    rs = L.abi_rs_constants(ABI_RS.read_text(encoding="utf-8"))
    assert rs == L.layout_constants()


def test_no_committed_72_byte_record():
    """r10 S4: no committed file declares a 72-byte OutRecord under the `-v1` string."""
    hits = []
    for p in list((ROOT / "pythscribe").rglob("*.py")) + list((ROOT / "crates").rglob("*.rs")):
        t = p.read_text(encoding="utf-8", errors="replace")
        if re.search(r"OUT_RECORD_SIZE\s*[:=][^\n]*\b72\b", t):
            hits.append(p.name)
    assert hits == []
