"""Spine M2 (plan 2.1, R-A2-1): the ctypes C Data Interface consumer moves the capsule and releases every
ArrowArray / ArrowSchema / ArrowArrayStream EXACTLY ONCE on every path; the producer's exports are
released exactly once by any consumer -- V-A2-1.

The counting producer below is a test fixture written directly against the C ABI (it shares only the
struct definitions with the module under test). Controls: skip-release-on-error (count n-1),
double-release (count 2, the fixture records it), no-move (the capsule destructor releases again).
"""
from __future__ import annotations

import ctypes as C
import gc
import struct
import sys
from contextlib import contextmanager

import pytest

from pythscribe.data import _cdata as cd
from pythscribe.data import layout as L


class CountingStream:
    """`__arrow_c_stream__` over int64 chunks, counting every release callback."""

    def __init__(self, chunks, fmt=b"l", n_buffers=2):
        self.chunks = [struct.pack(f"<{len(c)}q", *c) for c in chunks]
        self.lengths = [len(c) for c in chunks]
        self.count = {"schema": 0, "stream": 0, **{f"array{i}": 0 for i in range(len(chunks))}}
        self.next = 0
        self.keep = []
        self.fmt = C.create_string_buffer(fmt)
        self.n_buffers = n_buffers

        @cd.SCHEMA_RELEASE
        def rel_schema(p):
            self.count["schema"] += 1
            p.contents.release = cd.SCHEMA_RELEASE()

        @cd.STREAM_GET_SCHEMA
        def get_schema(_s, out):
            sch = out.contents
            sch.format = C.cast(self.fmt, C.c_char_p)
            sch.flags, sch.n_children = 2, 0
            sch.release = rel_schema
            return 0

        @cd.STREAM_GET_NEXT
        def get_next(_s, out):
            a = out.contents
            if self.next >= len(self.chunks):
                a.release = cd.ARRAY_RELEASE()  # (iii) end of stream
                return 0
            i = self.next
            self.next += 1
            data = C.create_string_buffer(self.chunks[i], len(self.chunks[i]))
            ptrs = (C.c_void_p * 2)(None, C.addressof(data))
            self.keep += [data, ptrs]

            @cd.ARRAY_RELEASE
            def rel_array(p, i=i):
                self.count[f"array{i}"] += 1
                p.contents.release = cd.ARRAY_RELEASE()
            self.keep.append(rel_array)
            a.length, a.null_count, a.offset, a.n_buffers, a.n_children = self.lengths[i], 0, 0, self.n_buffers, 0
            a.buffers = C.cast(ptrs, C.POINTER(C.c_void_p))
            a.release = rel_array
            return 0

        @cd.STREAM_RELEASE
        def rel_stream(p):
            self.count["stream"] += 1
            p.contents.release = cd.STREAM_RELEASE()

        @cd.STREAM_GET_LAST_ERROR
        def last_error(_s):
            return None

        self.keep += [rel_schema, get_schema, get_next, rel_stream, last_error]
        self.stream = cd.ArrowArrayStream()
        self.stream.get_schema, self.stream.get_next = get_schema, get_next
        self.stream.get_last_error, self.stream.release = last_error, rel_stream

        @cd.CAPSULE_DESTRUCTOR
        def dtor(cap):
            ptr = cd._capsule_ptr_raw(cap, b"arrow_array_stream")
            s = cd.ArrowArrayStream.from_address(ptr)
            if s.release:
                s.release(C.byref(s))
        self.keep.append(dtor)
        self.dtor = dtor

    def __arrow_c_stream__(self, requested_schema=None):
        return cd._api.PyCapsule_New(C.addressof(self.stream), b"arrow_array_stream", self.dtor)


def read_all(p, sink=cd.materialize):
    out = cd.read_arrow(p, "x", sink)
    gc.collect()
    return out


def test_full_read_releases_everything_exactly_once():
    p = CountingStream([[1, 2], [3], [4, 5, 6]])
    cols = read_all(p)
    assert [bytes(c.data) for c in cols] == [struct.pack("<2q", 1, 2), struct.pack("<q", 3), struct.pack("<3q", 4, 5, 6)]
    assert p.count == {"schema": 1, "stream": 1, "array0": 1, "array1": 1, "array2": 1}
    assert not p.stream.release, "the capsule's struct was moved (its release is NULL)"


RAISED = {"flag": False}


def _raising_sink(col):
    if col.length == 1:
        RAISED["flag"] = True
        raise RuntimeError("refused column in chunk 2")
    return cd.materialize(col)


def test_raise_mid_stream_still_releases_exactly_once():
    p = CountingStream([[1, 2], [3], [4, 5, 6]])
    with pytest.raises(RuntimeError, match="chunk 2"):
        read_all(p, _raising_sink)
    gc.collect()
    assert p.count == {"schema": 1, "stream": 1, "array0": 1, "array1": 1, "array2": 0}


def test_unadmitted_format_is_refused_before_any_buffer_is_touched():
    """fable review SF1 (SPOT, shipped path `read_capsule`): an Arrow `null` column (format `n`, 0
    buffers -- what `pa.array([None, None])` exports) is the named refusal `dtype-not-admitted` naming
    the column, never a raw `LayoutError: ... 0 buffers`, and every struct is still released once.
    Control `validity-before-format` (the pre-fix order: buffers read before the format is looked at)
    goes RED."""
    from pythscribe import decorators as D
    from pythscribe.data import _pandas_reader as R

    def check():
        p = CountingStream([[0, 0]], fmt=b"n", n_buffers=0)
        with pytest.raises(D.WasmEngineRefusal) as ei:
            R.read_capsule(p, "cn", parameter="x")
        e = ei.value
        assert (e.reason, e.column, e.parameter) == ("dtype-not-admitted", "cn", "x"), (e.reason, str(e))
        assert "'cn'" in str(e) and "null" in str(e)
        gc.collect()
        assert p.count == {"schema": 1, "stream": 1, "array0": 1}, p.count

    @contextmanager
    def validity_before_format():
        with pytest.MonkeyPatch.context() as m:
            m.setattr(cd, "_admitted_format", lambda fmt: True)
            yield

    check()
    with validity_before_format():
        with pytest.raises((AssertionError, cd.LayoutError, pytest.fail.Exception)):
            check()


def _counts_ok(p, expect):
    assert p.count == expect, p.count


def test_ownership_mutants_red(record_property):
    record_property("control_required", "RED")
    expect = {"schema": 1, "stream": 1, "array0": 1, "array1": 1, "array2": 0}

    def check():
        RAISED["flag"] = False
        p = CountingStream([[1, 2], [3], [4, 5, 6]])
        try:
            read_all(p, _raising_sink)
        except RuntimeError:
            pass
        gc.collect()
        _counts_ok(p, expect)

    real_release, real_move = cd._release, cd._move_out

    @contextmanager
    def skip_release_on_error():
        def rel(s):
            if RAISED["flag"] and isinstance(s, cd.ArrowArray):  # the release on the error path skipped
                return
            real_release(s)
        with pytest.MonkeyPatch.context() as m:
            m.setattr(cd, "_release", rel)
            yield

    @contextmanager
    def double_release():
        def rel(s):
            dup = type(s)()  # a field read aliases the struct, so keep a byte copy of the callback
            C.memmove(C.addressof(dup), C.addressof(s), C.sizeof(s))
            real_release(s)
            if dup.release:
                dup.release(C.byref(dup))
        with pytest.MonkeyPatch.context() as m:
            m.setattr(cd, "_release", rel)
            yield

    @contextmanager
    def no_move():
        def move(capsule, name, cls):
            ptr = cd._api.PyCapsule_GetPointer(capsule, name)
            dst = cls()
            C.memmove(C.addressof(dst), ptr, C.sizeof(cls))  # copied, but the capsule's release kept
            return dst
        with pytest.MonkeyPatch.context() as m:
            m.setattr(cd, "_move_out", move)
            yield

    check()
    killed = 0
    for mut in (skip_release_on_error, double_release, no_move):
        with mut():
            with pytest.raises(AssertionError):
                check()
            killed += 1
    record_property("control_observed", "RED" if killed == 3 else "GREEN")
    assert cd._release is real_release and cd._move_out is real_move


def test_producer_roundtrip_through_our_consumer_releases_once():
    gc.collect()
    before = cd.live_exports()
    e = cd.ExportedArray(L.INT64, 3, struct.pack("<3q", 7, 0, -9), bytes([0b101]))
    col = cd.read_arrow(e, "r", cd.materialize)[0]
    gc.collect()
    assert cd.live_exports() == before
    assert (col.length, col.null_count, bytes(col.data)) == (3, 1, struct.pack("<3q", 7, 0, -9))
    e.__arrow_c_array__()  # exported, never consumed: the capsule destructor releases it
    gc.collect()
    assert cd.live_exports() == before


def test_producer_to_polars_and_pyarrow():
    from conftest import gate_import

    pl = gate_import("polars")
    gc.collect()
    before = cd.live_exports()
    offs = struct.pack("<4i", 0, 1, 1, 4)
    for tag, n, data, validity, offsets, expect in (
            (L.INT64, 3, struct.pack("<3q", 1, 2, 3), bytes([0b011]), None, [1, 2, None]),
            (L.FLOAT64, 2, struct.pack("<2d", 1.5, float("nan")), None, None, [1.5, float("nan")]),
            (L.BOOL, 3, bytes([0b001]), bytes([0b110]), None, [None, False, False]),
            (L.UTF8, 3, "aé!".encode()[:4], bytes([0b101]), offs, ["a", None, "é!"])):
        s = pl.Series(cd.ExportedArray(tag, n, data, validity, offsets))
        got = s.to_list()
        assert [str(x) for x in got] == [str(x) for x in expect], (tag, got)
        del s
    gc.collect()
    assert cd.live_exports() == before
