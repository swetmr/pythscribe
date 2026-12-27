"""The bulk string reader's memory on the two shapes that grow with the input: one oversized row, and a refused column
with a long unread tail, on the pandas Arrow entry (`read_column` of an Arrow-backed `str` / `string` column).

  * one 64 MiB row (ASCII, a 4-byte character at its end): the read holds the column's copy (main holds it too) and no
    decoded copy of the row, which the row-by-row check holds; the check step on that row
    holds at most `BULK_STEP_BYTES`.
  * a column whose FIRST chunk holds an invalid row, followed by 8 or 64 chunks of 1 MiB: refused `invalid-utf8` naming
    row 1, as the row-by-row reader refuses it, with a peak that does not grow with the tail (the stream is read one
    chunk at a time and stops at the refusal).
Paired controls: a 256 KiB decode block (`strbulk_wide_block`) breaks the oversized row's bound; a check that
accepts every chunk makes the reader consume the tail, and the peak row sees it.
"""
from __future__ import annotations

import struct

import pytest

from strbulk_common import fault, outcome, peak, tripwire

pd = pytest.importorskip("pandas")
pa = pytest.importorskip("pyarrow")

ROW = 64 << 20


def _one_row(dt: str):
    return pd.Series(["a" * (ROW - 4) + "\U0001d538"], dtype=dt)


def _read(s):
    from pythscribe.data import _pandas_reader as R
    from pythscribe.data import admission as A

    return R.read_column(s, "v", entry=A.SERIES_MAP)


def _check_excess() -> int:
    """The N-7 check of the oversized row (the step every Arrow reader runs on the producer's buffer, before the
    column is copied) minus `BULK_STEP_BYTES`."""
    from array import array

    from pythscribe.data import _normalize as N

    data = ("a" * (ROW - 4) + "\U0001d538").encode()
    offs = array("i", [0, len(data)]).tobytes()
    with tripwire("utf8"):
        return peak(lambda: N.check_utf8(data, offs, 1, None)) - N.BULK_STEP_BYTES


@pytest.mark.parametrize("dt", ["str", "string[pyarrow]"])
def test_an_oversized_row_is_held_once(dt):
    """The read holds the column's copy (main's too) and no decoded copy of the row; the row-by-row reader also
    decodes the whole row; and the check step alone holds at most `BULK_STEP_BYTES`."""
    s = _one_row(dt)
    with tripwire("utf8", "rebase"):
        bulk = peak(lambda: _read(s))
    with fault("strbulk_per_row"):
        rows = peak(lambda: _read(s))
    assert bulk < 1.05 * ROW and rows >= 2 * ROW and _check_excess() <= 0, (bulk, rows, _check_excess())


def test_control_wide_decode_block_breaks_the_oversized_bound():
    with fault("strbulk_wide_block"):
        assert _check_excess() > 0


def _bad_first(tail_chunks: int):
    bad = pa.StringArray.from_buffers(2, pa.py_buffer(struct.pack("<3i", 0, 2, 3)), pa.py_buffer(b"ok\xff"))
    tail = pa.array(["x" * 1023] * 1024, type=pa.string())
    return pd.Series(pd.arrays.ArrowStringArray(pa.chunked_array([bad] + [tail] * tail_chunks)))


def test_a_refused_column_stops_at_its_first_chunk():
    got, peaks = {}, {}
    for k in (8, 64):
        s = _bad_first(k)
        with fault("strbulk_per_row"):
            want = outcome(lambda: _read(s))
        got[k] = outcome(lambda: _read(s))
        peaks[k] = peak(lambda: outcome(lambda: _read(s)))
        assert got[k] == want and got[k][0] == "raise" and got[k][3] == 1, (got[k], want)
    assert peaks[64] < peaks[8] + (1 << 20), peaks  # the 56 MiB more tail is never read


def test_control_reading_the_tail_is_red(monkeypatch):
    """The peak row sees a reader that consumes the tail: with the check accepting every chunk, the 64-chunk column's
    peak exceeds the 8-chunk column's by about the extra tail."""
    from pythscribe.data import _cdata

    monkeypatch.setattr(_cdata, "check_utf8", lambda *a, **k: None)
    peaks = {k: peak(lambda: outcome(lambda: _read(_bad_first(k)))) for k in (8, 64)}
    assert peaks[64] >= peaks[8] + (32 << 20), peaks
