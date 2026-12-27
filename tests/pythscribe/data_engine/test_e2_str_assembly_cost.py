"""The str result's array assembly (`_assemble._str_objects`, under `pandas_series` and `pandas_rows`): its values,
and its COST SHAPE.

(1) Values. Over generated UTF8 result columns (the edge strings x null patterns x chunk sizes below), the array
adapter, the row iterator (`utf8_rows`, the scalar route's standard-library decoder) and both pandas assemblers give
the rows CPython's strict decoder gives (`bytes.decode("utf-8")`), `None` at a null row; and the assembled Series
equal what pandas itself builds from those objects (`Series.map`'s result, `Series(dict)` for the row path).

(2) Cost shape. Assembling a column runs the decoder once per CHUNK: the number of Python-level calls and generator
resumptions made inside the assembler does not depend on the row count. It is counted with `sys.setprofile`, so the
gate is exact and cannot flake as a timing would. Paired controls: `utf8_row_dispatch` (the array filled through the
per-row iterator) and `utf8_validity_per_row` (the validity bitmap read again at every row) each make the count grow
with the rows.
"""
from __future__ import annotations

import array
import random
import sys

import pytest

from conftest import gate_import

np = gate_import("numpy")
pd = gate_import("pandas")

# every string edge of the catalogue that UTF-8 can carry: empty, ASCII, a leading U+FEFF (never stripped), NUL,
# combining marks, 2-, 3- and 4-byte code points, the last code point, a long row
EDGE = ["", "a", "\ufeffbom", "\x00", "a\x00b", "\u00e9", "e\u0301", "\u00df", "\u20ac", "\U0001d11e", "\U0010ffff", "customer-17",
        " padded ", "x" * 300, "\u6f22\u5b57" * 40]
NULLS = {"none": lambda i, n: False, "all": lambda i, n: True, "third": lambda i, n: i % 3 == 0,
         "first": lambda i, n: i == 0, "last": lambda i, n: i == n - 1, "byte_seam": lambda i, n: i % 8 in (0, 7)}
SIZES = [0, 1, 2, 7, 8, 9, 16, 17, 64, 65]
CHUNKS = [1, 2, 3, 8, 9, 64, 1000]


def utf8_col(rows: list, chunk: int):
    """A UTF8 result column in wire form: `rows` (`str` or None) cut into chunks of at most `chunk` rows, each with
    its own offsets and data, and a validity bitmap only where the chunk has a null row (as the engine builds it)."""
    from pythscribe.data import _batch as B, layout as L

    chunks = []
    for s in range(0, len(rows), chunk):
        part = rows[s:s + chunk]
        offs, data, valid = array.array("i", [0]), bytearray(), 0
        for i, r in enumerate(part):
            if r is not None:
                data += r.encode("utf-8")
                valid |= 1 << i
            offs.append(len(data))
        vbytes = valid.to_bytes((len(part) + 7) // 8, "little") if any(r is None for r in part) else None
        chunks.append(B.Utf8Chunk(length=len(part), data=bytes(data), validity=vbytes, offsets=offs.tobytes()))
    return B.ResultColumn(type_tag=L.UTF8, length=len(rows), data=None, validity=None,
                          null_count=sum(r is None for r in rows), chunks=chunks)


def generated_columns():
    rng = random.Random(20261124)
    for n in SIZES:
        for name, null in NULLS.items():
            vals = [None if null(i, n) else rng.choice(EDGE) for i in range(n)]
            for chunk in CHUNKS:
                if chunk <= max(n, 1):
                    yield f"n{n}-{name}-c{chunk}", vals, chunk


COLUMNS = list(generated_columns())


def same_objects(got: list, want: list) -> bool:
    """Value AND kind at every row: a `str` equals a `str`, None is None, nan is nan (never one for the other)."""
    if len(got) != len(want):
        return False
    for g, w in zip(got, want):
        if type(g) is not type(w) or not (g == w or (g != g and w != w)):
            return False
    return True


def same_series(got, want) -> bool:
    return (got.dtype == want.dtype and got.index.equals(want.index) and got.name == want.name
            and same_objects(got.astype(object).tolist(), want.astype(object).tolist()))


def test_e2_str_assembly_generated_case_space_is_not_reduced():
    assert len(COLUMNS) == 228 and len({c[0] for c in COLUMNS}) == len(COLUMNS)
    assert {type(v) for _, vals, _ in COLUMNS for v in vals} == {str, type(None)}


@pytest.mark.parametrize("vals,chunk", [c[1:] for c in COLUMNS], ids=[c[0] for c in COLUMNS])
def test_e2_str_assembly_rows_equal_cpythons_strict_decode(vals, chunk):
    from pythscribe.data import _assemble as A

    want = [None if v is None else v.encode("utf-8").decode("utf-8") for v in vals]
    arr = A._str_objects(utf8_col(vals, chunk))
    assert arr.dtype == object and same_objects(arr.tolist(), want)
    assert same_objects(list(A.utf8_rows(utf8_col(vals, chunk))), want)
    if vals:
        assert same_objects([next(A.utf8_rows(utf8_col(vals, chunk)))], want[:1])  # the scalar route's row 0


@pytest.mark.parametrize("where", ["first", "middle", "last", "only"])
@pytest.mark.parametrize("bitmap", [None, b""], ids=["no_bitmap", "empty_bitmap"])
def test_e2_str_assembly_a_chunk_of_no_rows_is_skipped_by_both_adapters(where, bitmap):
    """A chunk of zero rows (one offset, no data) anywhere in the column adds no row and shifts none."""
    from pythscribe.data import _assemble as A, _batch as B

    vals = [] if where == "only" else ["a", None, "\u00e9", "b", None]

    def col():
        c = utf8_col(vals, 2)
        at = {"first": 0, "middle": 1, "last": len(c.chunks), "only": 0}[where]
        c.chunks.insert(at, B.Utf8Chunk(length=0, data=b"", validity=bitmap, offsets=array.array("i", [0]).tobytes()))
        return c

    assert same_objects(A._str_objects(col()).tolist(), vals)
    assert same_objects(list(A.utf8_rows(col())), vals)


@pytest.mark.parametrize("vals,chunk", [c[1:] for c in COLUMNS], ids=[c[0] for c in COLUMNS])
def test_e2_str_assembly_series_equal_what_pandas_builds(vals, chunk):
    from pythscribe.data import _assemble as A

    index = pd.RangeIndex(10, 10 + len(vals))
    # `Series.map`'s own result over the same per-row objects (the UDF's results are `vals`, row by row)
    want = pd.Series(range(len(vals)), index=index, name="col", dtype="int64").map(lambda i: vals[i])
    if len(vals):  # (an empty map never calls the UDF: pandas keeps the SOURCE dtype, a rule outside the assembler)
        assert same_series(A.pandas_series(utf8_col(vals, chunk), index, "col"), want)
    # the row path's oracle: `Series({position: result})` with the frame's index set (`FrameApply.wrap_results`)
    want = pd.Series(dict(enumerate(vals))) if vals else pd.Series(vals)
    want.index = index
    got = A.pandas_rows(utf8_col(vals, chunk), index)
    if len(vals):
        assert same_series(got, want)
    else:
        assert len(got) == 0 and got.index.equals(index)


def _assembler_calls(fn) -> int:
    """How many Python-level frames were entered inside `_assemble.py` while `fn` ran: calls and generator
    resumptions alike (`sys.setprofile` reports both as "call")."""
    from pythscribe.data import _assemble as A

    target = A.__file__
    count = 0

    def prof(frame, event, arg):
        nonlocal count
        if event == "call" and frame.f_code.co_filename == target:
            count += 1

    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return count


def _cost(caller: str, rows: int, chunks: int, nulls: bool) -> int:
    from pythscribe.data import _assemble as A

    size = rows // chunks
    vals = [None if nulls and i % 3 == 0 else f"customer-{i % 23000}" for i in range(size * chunks)]
    col = utf8_col(vals, size)
    assert len(col.chunks) == chunks
    index = pd.RangeIndex(len(vals))
    run = (lambda: A.pandas_series(col, index, "x")) if caller == "pandas_series" else (lambda: A.pandas_rows(col, index))
    return _assembler_calls(run)


CALLERS = ["pandas_series", "pandas_rows"]
PER_CHUNK_CALLS = 3  # `_utf8_views`, `_bits`, `_utf8_fill`


@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("nulls", [True, False], ids=["nullable", "all_valid"])
def test_e2_str_assembly_calls_do_not_grow_with_the_rows(caller, nulls):
    small, large = _cost(caller, 700, 7, nulls), _cost(caller, 70000, 7, nulls)
    assert small == large, (small, large)  # 100 times the rows, the same chunks: the same calls
    fewer = _cost(caller, 700, 1, nulls)
    assert small - fewer == 6 * PER_CHUNK_CALLS, (small, fewer)  # each further chunk costs exactly the three calls


@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("fault,nulls,per_row", [("utf8_row_dispatch", True, 2), ("utf8_row_dispatch", False, 2),
                                                 ("utf8_validity_per_row", True, 1)])
def test_e2_str_assembly_control_per_row_work_is_red(caller, fault, nulls, per_row, monkeypatch):
    """The paired control: under each planted fault the call count grows by at least `per_row` calls a row (the
    iterator's resumption and its one-row decode; one bitmap read), so the gate above is RED."""
    green = _cost(caller, 700, 7, nulls), _cost(caller, 7000, 7, nulls)
    assert green[0] == green[1]
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    small, large = _cost(caller, 700, 7, nulls), _cost(caller, 7000, 7, nulls)
    assert large - small >= per_row * (7000 - 700), (small, large)


def test_e2_str_assembly_control_validity_fault_needs_a_bitmap(monkeypatch):
    """The second fault's scope, stated: a column with no null row has no bitmap, so it cannot be RED there (the
    timing gate reads this rule too)."""
    green = _cost("pandas_series", 700, 7, False)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "utf8_validity_per_row")
    assert _cost("pandas_series", 7000, 7, False) == green
