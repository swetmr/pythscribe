"""A.4 A4-E: the host-side memory bound of a `str` column (user rule 2026-10-30, no RAM spikes).

The sandbox bounds one chunk of linear memory; these tests bound what the HOST holds around it, on the shipped path:
one wire copy of the column, one image no bigger than the sandbox, and a named cap on an accumulated str result.
The fixtures stay small (a 16 MiB sandbox, a 96 MiB column), so the gate itself costs no spike.
"""
from __future__ import annotations

import ctypes
import tracemalloc

import pytest

import a4e_kernels as K
from m3_common import engine_map, engine_env  # noqa: F401 -- fixture

pd = pytest.importorskip("pandas")

MIB = 1 << 20
SANDBOX = 16 * MIB
ROW = "ab " * 341  # 1023 bytes
ROWS = 96 * 1024  # 96 MiB of data, six times the sandbox


def traced_peak(fn):
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        c0 = tracemalloc.get_traced_memory()[0]
        out = fn()
        return out, tracemalloc.get_traced_memory()[1] - c0
    finally:
        tracemalloc.stop()


@pytest.fixture
def small_sandbox(engine_env, monkeypatch):
    from pythscribe import runtime as R

    real = R.Sandbox
    monkeypatch.setattr(R, "Sandbox", lambda fuel=None: real(fuel=fuel, memory_bytes=SANDBOX))


def run_over_sandbox(monkeypatch):
    """The peak the host holds inside `run_batch` for a column six times the sandbox. `mem_len` is used by this file
    alone: `udf_for` caches one kernel per function, so a shared kernel would keep whichever sandbox it was built with."""
    from pythscribe import wasm
    from pythscribe.data import engine as E

    s = pd.Series([ROW] * ROWS, dtype=object)
    u = E.udf_for(K.mem_len)
    c0 = u.batch_crossings
    real = E.run_batch
    peaks = []

    def measured(*a, **k):
        out, peak = traced_peak(lambda: real(*a, **k))
        peaks.append(peak)
        return out

    monkeypatch.setattr(E, "run_batch", measured)
    got = engine_map(s, K.mem_len, engine=wasm)
    assert got.tolist() == [len(ROW)] * ROWS
    assert u.batch_crossings - c0 > 1, "the column must not fit one chunk, or the halving path is not exercised"
    return peaks[0]


def test_a_column_over_the_sandbox_is_not_copied_by_the_halving_retry(small_sandbox, monkeypatch):
    """R-A2-7: a chunk that does not fit is halved. Slicing it must not copy the bytes, or each retry costs the column."""
    peak = run_over_sandbox(monkeypatch)
    assert peak < SANDBOX + 8 * MIB, f"run_batch held {peak / MIB:.1f} MiB over a {SANDBOX // MIB} MiB sandbox"


def test_control_slice_copy_mutant_is_red(small_sandbox, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "utf8_slice_copied")
    peak = run_over_sandbox(monkeypatch)
    assert peak >= 40 * MIB, f"the mutant copies half the column on the first halving: measured {peak / MIB:.1f} MiB"


def test_encoding_a_column_holds_it_once():
    """(v) The column is sized first and written into one buffer, whose view is returned."""
    from pythscribe.data import _normalize as N

    objs = [ROW] * (32 * 1024)
    (offsets, data), peak = traced_peak(lambda: N.encode_str_objects(objs, [True] * len(objs)))
    assert data.nbytes == 1023 * len(objs) and data.readonly
    assert isinstance(data.obj, bytearray) and len(data.obj) == data.nbytes, "exactly one buffer, exactly sized"
    assert peak < 1.5 * data.nbytes


def test_control_the_instrument_sees_a_doubled_buffer():
    """An instrument check, not a mutant of the encoder: `traced_peak` reads a `bytes()` of the column as twice the
    column, so the bound above could not pass by not seeing an extra buffer."""
    from pythscribe.data import _normalize as N

    objs = [ROW] * (32 * 1024)

    def doubled():
        o, d = N.encode_str_objects(objs, [True] * len(objs))
        return o, bytes(d)

    _, peak = traced_peak(doubled)
    assert peak >= 1.9 * 1023 * len(objs)


@pytest.mark.parametrize("values,valid,want", [(["ab", "é", "𝔸"], [True, True, True], b"ab\xc3\xa9\xf0\x9d\x94\xb8"),
                                               (["ab", "zz", ""], [True, False, True], b"ab"), ([], [], b"")])
def test_encoded_bytes_and_offsets(values, valid, want):
    """The two-pass encoder's size agrees with what it writes, on non-ASCII and on a skipped row."""
    from array import array

    from pythscribe.data import _normalize as N

    offsets, data = N.encode_str_objects(values, valid)
    assert bytes(data) == want
    o = array("i")
    o.frombytes(offsets)
    assert o[-1] == len(want) and len(o) == len(values) + 1


def test_a_lone_surrogate_is_still_refused_naming_the_row():
    from pythscribe.data import _normalize as N

    with pytest.raises(N.InvalidUtf8) as e:
        N.encode_str_objects(["ok", "é", "\udc80"], [True, True, True])
    assert e.value.row == 2


def test_the_i32_cap_refuses_before_allocating(monkeypatch):
    from pythscribe.data import _normalize as N

    monkeypatch.setattr(N, "I32_MAX", 4)
    assert bytes(N.encode_str_objects(["ab", "cd"], [True, True])[1]) == b"abcd"  # at the limit: fine
    allocated = []
    real = bytearray
    monkeypatch.setattr(N, "bytearray", lambda n: allocated.append(n) or real(n), raising=False)
    with pytest.raises(N.LayoutTooLarge):
        N.encode_str_objects(["ab", "cde"], [True, True])
    assert allocated == [], "the refusal comes before the buffer"


def _own(col_data):
    from pythscribe.data import _cdata
    from pythscribe.data._normalize import NormalizedColumn

    return _cdata.materialize(NormalizedColumn("v", 0, 0, 0, 0, col_data, None))


def test_materialize_keeps_a_buffer_the_reader_built():
    own = memoryview(bytearray(b"abc")).toreadonly()
    assert _own(own).data is own


def test_materialize_still_copies_producer_memory():
    """The safety arm of the same line: the producer frees this memory when the chunk is released, so a kept view reads
    freed memory. Overwriting the source after the sink is the release."""
    buf = ctypes.create_string_buffer(b"abcd", 4)
    view = memoryview((ctypes.c_char * 4).from_address(ctypes.addressof(buf))).cast("B")
    col = _own(view)
    buf[0] = b"z"
    assert col.data == b"abcd" and isinstance(col.data, bytes)


def test_concat_of_utf8_chunks_rebases_into_one_buffer():
    from array import array

    from pythscribe.data import _pandas_reader as R
    from pythscribe.data import layout as L
    from pythscribe.data._normalize import NormalizedColumn

    def chunk(vals):
        o, d = R.encode_str_objects(vals, [True] * len(vals))
        return NormalizedColumn("v", L.UTF8, L.AS_NONE, len(vals), 0, d, None, o)

    col = R.concat([chunk(["ab", "é"]), chunk(["cd"])], "v")
    o = array("i")
    o.frombytes(col.offsets)
    assert bytes(col.data) == "abécd".encode() and list(o) == [0, 2, 4, 6]


# ---- the accumulated str result: the sandbox bounds a chunk, this bounds their sum ------------------------------
def test_an_accumulated_str_result_is_capped_loudly(engine_env, monkeypatch):
    from pythscribe import wasm
    from pythscribe.data import _batch
    from pythscribe.decorators import WasmEngineRefusal

    s = pd.Series(["ab", "cd", "ef", "gh"], dtype=object)
    monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", "1")
    want = s.map(K.tag2, sep="-").tolist()
    assert engine_map(s, K.tag2, engine=wasm, sep="-").tolist() == want  # positive twin: under the cap
    monkeypatch.setattr(_batch, "MAX_UTF8_RESULT_BYTES", sum(len(x.encode()) for x in want[:2]))
    with pytest.raises(WasmEngineRefusal) as e:
        engine_map(s, K.tag2, engine=wasm, sep="-")
    assert e.value.reason == "output-unrepresentable" and e.value.row == 2


def test_the_cap_refusal_names_the_row_that_crossed_inside_a_chunk(engine_env, monkeypatch):
    """One chunk holds every row, so the chunk's start row is not the row that crossed: the limit falls after the third
    row's bytes, and the fourth is the one that passes it. A result exactly at the limit is no refusal."""
    from pythscribe import wasm
    from pythscribe.data import _batch
    from pythscribe.decorators import WasmEngineRefusal

    s = pd.Series(["ab", "cd", "ef", "gh", "ij"], dtype=object)
    want = s.map(K.tag2, sep="-").tolist()
    sizes = [len(x.encode()) for x in want]
    monkeypatch.setattr(_batch, "MAX_UTF8_RESULT_BYTES", sum(sizes[:3]))
    with pytest.raises(WasmEngineRefusal) as e:
        engine_map(s, K.tag2, engine=wasm, sep="-")
    assert e.value.reason == "output-unrepresentable" and e.value.row == 3
    assert "row 3:" in str(e.value) and "a bound on the result's bytes" in str(e.value)
    assert "memory bound" not in str(e.value)
    monkeypatch.setattr(_batch, "MAX_UTF8_RESULT_BYTES", sum(sizes))
    assert engine_map(s, K.tag2, engine=wasm, sep="-").tolist() == want


def test_control_uncapped_result_mutant_is_red(engine_env, monkeypatch):
    from pythscribe import wasm
    from pythscribe.data import _batch

    s = pd.Series(["ab", "cd", "ef", "gh"], dtype=object)
    monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", "1")
    monkeypatch.setattr(_batch, "MAX_UTF8_RESULT_BYTES", 1)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "utf8_result_uncapped")
    assert engine_map(s, K.tag2, engine=wasm, sep="-").tolist() == s.map(K.tag2, sep="-").tolist()  # no refusal: the mutant


# ---- the str-result row (review a4e r1 B3): the result is held once ------------------------------------------------
TRIPLE_ROWS = 32 * 1024  # 32 MiB in, 96 MiB out: six times the sandbox, many chunks


def _triple_result(monkeypatch):
    """The peak from the entry of `run_batch` to the return of `pandas_series`, for a str result of 96 MiB over a 16 MiB
    sandbox. Returns (the tracemalloc peak, the result's bytes)."""
    from pythscribe import wasm
    from pythscribe.data import _assemble as A
    from pythscribe.data import engine as E

    s = pd.Series([ROW] * TRIPLE_ROWS, dtype=object)
    u = E.udf_for(K.mem_triple)
    c0 = u.batch_crossings
    real, real_assemble = E.run_batch, A.pandas_series
    start = []
    peaks = []

    def measured(*a, **k):
        tracemalloc.start()
        tracemalloc.reset_peak()
        start.append(tracemalloc.get_traced_memory()[0])
        return real(*a, **k)

    def assemble(*a, **k):
        out = real_assemble(*a, **k)
        peaks.append(tracemalloc.get_traced_memory()[1] - start[0])
        tracemalloc.stop()
        return out

    monkeypatch.setattr(E, "run_batch", measured)
    monkeypatch.setattr(A, "pandas_series", assemble)
    got = engine_map(s, K.mem_triple, engine=wasm)
    assert got.iloc[0] == ROW * 3 and got.iloc[-1] == ROW * 3 and len(got) == TRIPLE_ROWS
    assert u.batch_crossings - c0 > 3, "the result must span chunks"
    return peaks[0], 3 * TRIPLE_ROWS * len(ROW)


def test_a_str_result_is_held_once_across_the_assembler(small_sandbox, monkeypatch):
    """Each chunk is released as its strings are built: the peak is the result once, plus at most a chunk and the
    strings' own headers, never the bytes AND the strings."""
    peak, size = _triple_result(monkeypatch)
    assert peak < 1.35 * size, f"held {peak / MIB:.1f} MiB for a {size / MIB:.0f} MiB result"


def test_control_chunks_held_mutant_is_red(small_sandbox, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "utf8_chunks_held")
    peak, size = _triple_result(monkeypatch)
    assert peak >= 1.9 * size, f"the mutant keeps every chunk beside the strings: measured {peak / MIB:.1f} MiB"


def _run_batch_frames_alive():
    import gc
    import types

    return [f for f in gc.get_objects() if type(f) is types.FrameType and f.f_code.co_name == "run_batch"]


def _halved_batch_leaves(monkeypatch):
    """Run a column that halves with the cycle collector off, then count what a `run_batch` frame still pins."""
    import gc

    from pythscribe import wasm

    s = pd.Series([ROW] * (24 * 1024), dtype=object)
    gc.collect()
    gc.disable()
    try:
        engine_map(s, K.mem_triple, engine=wasm)
        return len(_run_batch_frames_alive())
    finally:
        gc.enable()
        gc.collect()


def test_a_batch_that_halved_keeps_no_frame_alive(small_sandbox, monkeypatch):
    """A caught `BatchOutOfMemory` must not leave a cycle holding `run_batch`'s frame, so every chunk, past its return."""
    assert _halved_batch_leaves(monkeypatch) == 0


def test_control_trap_traceback_cycle_is_red(small_sandbox, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "batch_trap_keeps_traceback")
    assert _halved_batch_leaves(monkeypatch) >= 1


def test_a_near_cap_small_operand_result_is_exact_and_one_byte_under_is_refused(engine_env, monkeypatch):
    """Small operands, so the Python strings outweigh the bytes: the result at the limit is exact, and the limit is the
    named refusal, through the shipped path."""
    from pythscribe import wasm
    from pythscribe.data import _batch
    from pythscribe.decorators import WasmEngineRefusal

    rows = 200_000
    s = pd.Series(["abcdefgh"] * rows, dtype=object)
    size = rows * 24
    monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", "65536")
    monkeypatch.setattr(_batch, "MAX_UTF8_RESULT_BYTES", size)
    got = engine_map(s, K.mem_triple, engine=wasm)
    assert (got == "abcdefgh" * 3).all() and len(got) == rows
    monkeypatch.setattr(_batch, "MAX_UTF8_RESULT_BYTES", size - 1)
    with pytest.raises(WasmEngineRefusal) as e:
        engine_map(s, K.mem_triple, engine=wasm)
    assert e.value.reason == "output-unrepresentable"
