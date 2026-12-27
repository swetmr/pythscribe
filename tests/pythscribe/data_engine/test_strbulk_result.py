"""The bulk str RESULT (`_assemble._arrow_str_result`: the `Series.map` / `DataFrame.apply(axis=1)` str result of an
Arrow-backed source built from the result chunks' own buffers) equals what `engine="python"` builds, and is taken only
where the scope allows it.

  * G-5 (the type-set claim): result type sets {str}, {str, None}, {None} x lengths 1 / 2 / 50 (and 2 / 50 with
    missing rows skipped by `na_action="ignore"`) x one or several
    result chunks x `na_action` None / "ignore" x the pandas options `future.infer_string` and `mode.string_storage`
    x Arrow and Python sources x both entries, against the live oracle: dtype, the pyarrow type, every value with its
    missing kind, index, name. Witness: every case the bulk result may take is taken (zero-copy (Z)), and every other
    case is built row by row (spy). Controls: the validity dropped; the chunks reversed; the source gate ignored.
  * G-6 (strict result, R-A4-11): result chunks with a valid first row and an invalid LATER row (same chunk, a later
    chunk), and decreasing offsets, handed to the assemblers: the bulk result declines (spy) and the row-by-row build
    decides, exactly as with the bulk result off. Control: the result's bytes trusted.
  * G-7 (alignment): every buffer of a bulk-built result is 8-aligned.
  * G-8 (memory): a bulk-built 16 MiB result in 4 chunks holds less than the row-by-row build, with no second copy of
    the payload. Controls: a copy of each chunk kept (Z holds, the peak rises by a payload); Arrow handed a copy (Z
    fails).
"""
from __future__ import annotations

import contextlib
import math
import os
import struct

import pytest

import strbulk_kernels as K
from m3_common import engine_apply_rows, engine_map, engine_env  # noqa: F401 -- fixture
from strbulk_common import fault, peak, spy

pd = pytest.importorskip("pandas")
pa = pytest.importorskip("pyarrow")


def _observe(r) -> tuple:
    pa_arr = getattr(getattr(r, "array", None), "_pa_array", None)
    return (str(r.dtype), None if pa_arr is None else str(pa_arr.type),
            [(type(v).__name__, repr(v)) for v in r.tolist()], list(r.index), r.name)


@contextlib.contextmanager
def _chunk_rows(k):
    old = os.environ.get("PYTHSCRIBE_ENGINE_CHUNK_ROWS")
    if k is not None:
        os.environ["PYTHSCRIBE_ENGINE_CHUNK_ROWS"] = str(k)
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("PYTHSCRIBE_ENGINE_CHUNK_ROWS", None)
        else:
            os.environ["PYTHSCRIBE_ENGINE_CHUNK_ROWS"] = old


SOURCES = ("str", "string[pyarrow]", "string[python]", "object")
OPTIONS = (("future.infer_string", True, "mode.string_storage", "pyarrow"),
           ("future.infer_string", True, "mode.string_storage", "python"),
           ("future.infer_string", False, "mode.string_storage", "pyarrow"))
TYPESETS = {"str": (K.same_text, K.row_text), "str|None": (K.empty_none, K.row_empty_none),
            "None": (K.always_none, None)}


def _data(n) -> list:
    """`n` rows; "<n>m": rows 1 and the last missing (run only under `na_action="ignore"`, which skips them)."""
    missing = isinstance(n, str)
    n = int(str(n).rstrip("m"))
    base = ["", "a", "é", "𝔸", "﻿x", "a\x00b", "日本語"]
    vals = [base[i % len(base)] if i % 3 else "" for i in range(n)] if n > 1 else ["x"]
    if missing:
        vals[1] = vals[-1] = None
    return vals


def g5_cases():
    for src in SOURCES:
        for opts in OPTIONS:
            for ts, (kern, rkern) in TYPESETS.items():
                for n in (1, 2, 50):
                    for chunks in (None, 2):
                        for na in (None, "ignore"):
                            yield ("map", src, opts, ts, n, chunks, na, kern)
                        if n > 1:
                            yield ("map", src, opts, ts, f"{n}m", chunks, "ignore", kern)
                        if rkern is not None:
                            yield ("apply", src, opts, ts, n, chunks, None, rkern)


def _run(case, engine):
    entry, src, opts, ts, n, chunks, na, kern = case
    vals = _data(n)
    with pd.option_context(*opts):
        s = pd.Series(vals, dtype=src, name="v", index=range(10, 10 + len(vals)))
        with _chunk_rows(chunks):
            if entry == "map":
                return s.map(kern, na_action=na, engine=engine)
            df = pd.DataFrame({"s": s})
            return engine_apply_rows(df, kern, engine=engine)


def _bulk_eligible(case, want) -> bool:
    entry, src, opts, ts, n, chunks, na, kern = case
    return (src in ("str", "string[pyarrow]") and ts != "None" and isinstance(want.dtype, pd.StringDtype)
            and want.dtype.storage == "pyarrow" and not str(n).endswith("m"))  # a skipped row: built row by row


def _g5(control: str | None = None) -> tuple:
    from pythscribe import wasm
    from pythscribe.data import _assemble as A

    bad, taken, rows = [], 0, 0
    for case in g5_cases():
        want = _observe(_run(case, None))
        with spy(A, "_arrow_str_result") as bulk, spy(A, "_str_objects") as per_row, fault(control):
            got = _observe(_run(case, wasm))
        expected_bulk = _bulk_eligible(case, _run(case, None))
        took = any(r is not None for r in bulk)
        taken += took
        rows += bool(per_row)
        if got != want or (control is None and took != expected_bulk) or (control is None and not took and not per_row):
            bad.append((case[:7], got, want, took, expected_bulk))
    return bad, taken, rows


def test_g5_bulk_result_equals_the_oracle_and_is_taken_exactly_where_eligible(engine_env):
    bad, taken, rows = _g5()
    assert not bad and taken >= 60 and rows >= 100, (len(bad), bad[:3], taken, rows)


@pytest.mark.parametrize("mutant", ["strbulk_validity_dropped", "strbulk_chunks_reversed"])
def test_control_g5_result_mutant_is_red(engine_env, mutant):
    bad, taken, _ = _g5(mutant)
    assert bad and taken, (mutant, taken)


def test_control_g5_source_gate_ignored_is_red(engine_env):
    """The scope: a Python-backed source's str result is built row by row; the mutant builds it in bulk."""
    from pythscribe import wasm
    from pythscribe.data import _assemble as A

    for src in ("string[python]", "object"):
        s = pd.Series(["a", "é"] * 3, dtype=src)
        with spy(A, "_arrow_str_result") as bulk:
            engine_map(s, K.same_text, engine=wasm)
        assert bulk and all(r is None for r in bulk)
        with spy(A, "_arrow_str_result") as bulk, fault("strbulk_any_source"):
            engine_map(s, K.same_text, engine=wasm)
        assert any(r is not None for r in bulk), src


# -------------------------------------------------------------------------------------------------------- G-6
def _chunk(rows: list, valid: list | None = None):
    from pythscribe.data._batch import Utf8Chunk

    offs = [0]
    for r in rows:
        offs.append(offs[-1] + len(r))
    v = None
    if valid is not None and not all(valid):
        b = bytearray((len(rows) + 7) // 8)
        for i, ok in enumerate(valid):
            if ok:
                b[i >> 3] |= 1 << (i & 7)
        v = bytes(b)
    return Utf8Chunk(len(rows), b"".join(rows), v, struct.pack(f"<{len(offs)}i", *offs))


def _result(chunks: list):
    from pythscribe import data  # noqa: F401
    from pythscribe.data import layout as L
    from pythscribe.data._batch import ResultColumn

    n = sum(c.length for c in chunks)
    nulls = sum(c.length - (bin(int.from_bytes(c.validity, "little") & ((1 << c.length) - 1)).count("1")
                            if c.validity else c.length) for c in chunks)
    return ResultColumn(L.UTF8, n, None, None, nulls, list(chunks))


G6_CASES = {
    "invalid-later-row-same-chunk": lambda: [_chunk([b"ok", b"fine", b"\xff"])],
    "invalid-row-later-chunk": lambda: [_chunk([b"ok", b"x"]), _chunk([b"y", b"\xc3"])],
    "encoded-surrogate-later": lambda: [_chunk([b"ok", b"\xed\xa0\x80"])],
    "invalid-bytes-in-a-null-row": lambda: [_chunk([b"ok", b"\xff", b"z"], [True, False, True])],
    "decreasing-offsets": lambda: [_decreasing()],
    "leading-null-chunk": lambda: [_chunk([b"", b""], [False, False]), _chunk([b"", b"\xc3\xa9"], [False, True])],
}


def _decreasing():
    from pythscribe.data._batch import Utf8Chunk

    return Utf8Chunk(3, b"abcdef", None, struct.pack("<4i", 0, 4, 2, 6))


def _assemble_outcome(which: str, chunks, src: bool):
    from pythscribe.data import _assemble as A

    from strbulk_common import outcome

    res = _result(chunks)
    if which == "series":
        return outcome(lambda: _observe(A.pandas_series(res, pd.RangeIndex(res.length), "v", src=src)))
    return outcome(lambda: _observe(A.pandas_rows(res, pd.RangeIndex(res.length), src=src)))


def _g6_breaches() -> list:
    from pythscribe.data import _normalize as N

    bad = []
    for label, mk in G6_CASES.items():
        for which in ("series", "rows"):
            want = _assemble_outcome(which, mk(), False)
            with spy(N, "_utf8_bulk_valid") as checked:
                got = _assemble_outcome(which, mk(), True)
            if got != want or not checked:
                bad.append((label, which, got, want))
    return bad


def test_g6_a_bad_result_is_decided_by_the_row_by_row_build():
    assert not _g6_breaches()
    want = _assemble_outcome("series", G6_CASES["invalid-row-later-chunk"](), False)
    assert want[0] == "raise" and want[1] == "WasmInternalError" and "row 3" in want[2], want


def test_control_g6_trusted_result_bytes_is_red():
    with fault("strbulk_result_unchecked"):
        bad = _g6_breaches()
    assert {b[0] for b in bad} >= {"invalid-later-row-same-chunk", "invalid-row-later-chunk"}, bad


# ------------------------------------------------------------------------------------------------- G-7, G-8
def _big_result(chunk_bytes: int = 4 << 20, n_chunks: int = 4, row: int = 64):
    rows = [(b"x" * (row - 2) + "é".encode())] * (chunk_bytes // row)
    return [_chunk(rows) for _ in range(n_chunks)]


def _buffers(series) -> list:
    return [b for c in series.array._pa_array.chunks for b in c.buffers() if b is not None]


def test_g7_bulk_result_buffers_are_8_aligned():
    from pythscribe.data import _assemble as A

    chunks = _big_result(1 << 16, 3) + [_chunk([b"a", b"", b"\xc3\xa9"], [True, False, True])]
    s = A.pandas_series(_result(chunks), pd.RangeIndex(sum(c.length for c in chunks)), "v", src=True)
    assert all(b.address % 8 == 0 for b in _buffers(s))


def _zero_copy(chunks, series) -> bool:
    datas = {pa.py_buffer(c.data).address for c in chunks}
    got = {c.buffers()[2].address for c in series.array._pa_array.chunks}
    return got == datas


def _g8(control: str | None) -> tuple:
    from pythscribe.data import _assemble as A

    chunks = _big_result()
    n = sum(c.length for c in chunks)
    payload = sum(len(c.data) for c in chunks)
    out = {}

    def run():
        out["s"] = A.pandas_series(_result(list(chunks)), pd.RangeIndex(n), "v", src=control != "row_by_row")

    with fault(None if control == "row_by_row" else control):
        p = peak(run)
    A._RETAINED.clear()
    return p, payload, _zero_copy(chunks, out["s"])


def test_g8_bulk_result_holds_no_second_payload():
    p_bulk, payload, z = _g8(None)
    p_rows, _, _ = _g8("row_by_row")
    assert z and p_bulk < 0.25 * payload and p_bulk < p_rows, (p_bulk, p_rows, payload)


def test_control_g8_retained_copy_is_red():
    p, payload, z = _g8("strbulk_result_retained")
    assert z and p >= 0.9 * payload, (p, payload)


def test_control_g8_copied_result_is_red():
    p, payload, z = _g8("strbulk_result_copied")
    assert not z and p >= 0.9 * payload, (p, payload)
