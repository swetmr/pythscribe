"""E2 r2 (Codex r1 B1/B2/B4): the checks the DataFrame-app tests share (test_e2e_dataframe_apps.py, test_e2r2_findings.py).

* `assert_same_result` (B1): the handler's REAL output frames against `clean_table(<received>, "python")`'s, with
  `pandas.testing.assert_frame_equal(check_exact=True)` (values, dtypes, index, column order, NA kind) and
  `polars.testing.assert_frame_equal(check_exact=True)`, plus the explicit dtype list `EXPECTED_DTYPES` /
  `EXPECTED_PL_SCHEMA` -- never a canonical JSON, which erases dtype (`float64` vs `object` give the same cells).
  r3 (Codex r2 B1): `assert_frame_equal` treats `None` and `nan` in an object column as equal, so it is followed
  by `assert_same_kinds`, which compares, per cell, the kind of every value (`cell_kind`: None / float nan /
  pd.NA / pd.NaT / ...) of the output against the REFERENCE, for pandas and for polars (before and after
  `to_pandas()`). r3 B2: `EXPECTED_DTYPES_NONE_CLEANED` is the dtype list when no phone is cleaned.
  r4 (Fable r3): it also compares the SIGN of every float zero and NaN (`cell_sign`, `math.copysign`); an empty
  table keeps `str` (`EXPECTED_DTYPES_EMPTY`, `expected_dtypes`).
* `EDITS` / `assert_edits_landed` (B2): every browser edit CHANGES its cell (`assert_edit_changes_cell`: a clear is of
  a value that is not already missing), and the frame the handler received differs from the initial table at
  exactly those cells, with the new values: a dropped edit fails.
* `readme_examples` / `check_readme_examples` (B4): the README's `clean_phone_s` example table, run.
The example's own modules (`kernels`, `pipeline`) run in a CHILD (`run_example`): no clash with other tests' modules.
"""
from __future__ import annotations

import math
import os
import pickle
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = REPO / "examples" / "dataframe-engine"

# the handler's output, column by column (B1's explicit dtype list); the polars frame's schema
EXPECTED_DTYPES = {"name": "str", "phone": "str", "qty": "float64", "unit_price": "float64", "discount": "float64",
                   "phone_clean": "str", "total": "float64", "phone_clean_pl": "object"}
EXPECTED_PL_SCHEMA = {"phone": "String"}
# E2 r3 (Codex r2 B2): pandas infers `Series.map`'s result dtype from the values returned. When NO phone is cleaned
# (every row invalid or missing: every call returns None), `phone_clean` is `object` holding `None`, not `str`.
EXPECTED_DTYPES_NONE_CLEANED = {**EXPECTED_DTYPES, "phone_clean": "object"}
# E2 r4 (Fable r3 SHOULD-FIX README.md:62): an EMPTY table is not "none cleaned": pandas calls no function and keeps
# the input's `str` dtype for `Series.map`'s result (CPython 3.14.7, pandas 3.0.5), as for a table with a cleaned row.
EXPECTED_DTYPES_EMPTY = dict(EXPECTED_DTYPES)


def expected_dtypes(n_rows: int, n_cleaned: int) -> dict:
    """The handler's dtype list for a table of `n_rows` rows of which `n_cleaned` phones are cleaned."""
    if n_rows == 0:
        return EXPECTED_DTYPES_EMPTY
    return EXPECTED_DTYPES if n_cleaned else EXPECTED_DTYPES_NONE_CLEANED

NEW_PHONE = "Tél ☎ ５ 555-246-8100 é"  # ten ASCII digits among non-ASCII text (the full-width 5 is not one)
EXPECT_NEW = "+1-555-246-8100"
CLEARED = None  # an edit that clears the cell
# (row, column, new value) -- B2: each changes its cell. Row 1 is José (phone " 555.987.6543 " -> +1-555-987-6543,
# so a dropped edit shows in `phone_clean` too); row 0 is Ada (unit_price 9.5, total 17.1 -> a cleared price: nan).
EDITS = [(1, "phone", NEW_PHONE), (0, "unit_price", CLEARED)]


def _missing(v) -> bool:
    return v is None or v == "" or (isinstance(v, float) and math.isnan(v))


def _same(a, b) -> bool:
    return (_missing(a) and _missing(b)) or (not _missing(a) and not _missing(b) and a == b)


def assert_edit_changes_cell(initial, row: int, col: str, new) -> None:
    """B2: an edit whose new value equals the cell's initial value (a clear of an already-missing cell) cannot prove
    it reached the handler."""
    old = initial[col].tolist()[row]
    assert not _same(old, new), f"edit ({row}, {col!r}) -> {new!r} does not change the cell (it is already {old!r})"


def assert_edits_landed(initial, received, edits=EDITS) -> None:
    """B2: `received` (the frame the handler saw) equals `initial` except at exactly the edited cells, which hold the
    new values. A dropped edit (the cell still holds its initial value) fails."""
    for r, c, new in edits:
        assert_edit_changes_cell(initial, r, c, new)
    assert list(received.columns[: len(initial.columns)]) == list(initial.columns), list(received.columns)
    assert len(received) == len(initial), (len(received), len(initial))
    want = {(r, c): new for r, c, new in edits}
    for c in initial.columns:
        for r, (a, b) in enumerate(zip(initial[c].tolist(), received[c].tolist())):
            if (r, c) in want:
                assert _same(b, want[(r, c)]), f"edit ({r}, {c!r}) did not reach the handler: got {b!r}, " \
                                               f"want {want[(r, c)]!r} (initial {a!r})"
            else:  # the UI may send an untouched number back as int or float: compare numbers as numbers
                assert _same(a, b) or _num_eq(a, b), f"cell ({r}, {c!r}) changed without an edit: {a!r} -> {b!r}"


def _num_eq(a, b) -> bool:
    try:
        return not isinstance(a, str) and not isinstance(b, str) and float(a) == float(b)
    except (TypeError, ValueError):
        return False


def cell_kind(v) -> str:
    """E2 r3 (Codex r2 B1): the KIND of one cell -- its exact type, and for a float whether it is nan. `None`,
    `float('nan')`, `numpy.float64('nan')`, `pd.NA` and `pd.NaT` are five different kinds."""
    t = type(v)
    k = f"{t.__module__}.{t.__qualname__}"
    if isinstance(v, float) and math.isnan(v):
        k += ":nan"
    return k


def cell_kinds(columns: dict) -> dict:
    """{column: [cell_kind(cell) per row]} of {column: list of cells}."""
    return {c: [cell_kind(v) for v in vals] for c, vals in columns.items()}


def cell_sign(v) -> float | None:
    """E2 r4 (Fable r3 BLOCKER): the SIGN of a float zero or NaN, `math.copysign(1.0, v)` (-1.0 or 1.0), the one
    observable `cell_kind`, `repr` (`nan`) and `assert_frame_equal` (-0.0 == 0.0, nan == nan) all erase; None for any
    other cell. A float subclass (numpy.float64) counts as a float."""
    if isinstance(v, float) and (v == 0 or math.isnan(v)):
        return math.copysign(1.0, v)
    return None


def cell_signs(columns: dict) -> dict:
    """{column: [cell_sign(cell) per row]} of {column: list of cells}."""
    return {c: [cell_sign(v) for v in vals] for c, vals in columns.items()}


def cell_obs(v) -> tuple:
    """E2 r4: every per-cell observable at once -- (kind, sign of zero / NaN, repr)."""
    return (cell_kind(v), cell_sign(v), repr(v))


def assert_same_kinds(out, out_pl, ref, ref_pl) -> None:
    """E2 r3 B1: per cell, the kind of every value (above all of every missing value) of the output equals the
    REFERENCE's: pandas (`Series.tolist()`, what a caller reads), polars (`to_list()`: a null is `None`, a float NaN is
    nan) and polars after conversion to pandas (`to_pandas()`: a String null becomes the column's NA). `assert_frame_
    equal(check_exact=True)` alone treats `None` and `nan` in an object column as equal (the Codex r2 witness)."""
    kinds = {
        "pandas": (cell_kinds({c: out[c].tolist() for c in out.columns}),
                   cell_kinds({c: ref[c].tolist() for c in ref.columns})),
        "polars": (cell_kinds({c: out_pl[c].to_list() for c in out_pl.columns}),
                   cell_kinds({c: ref_pl[c].to_list() for c in ref_pl.columns})),
        "polars->pandas": (cell_kinds({c: s.tolist() for c, s in out_pl.to_pandas().items()}),
                           cell_kinds({c: s.tolist() for c, s in ref_pl.to_pandas().items()})),
    }
    for where, (got, want) in kinds.items():
        assert got.keys() == want.keys(), (where, list(got), list(want))
        for c in want:
            bad = [(i, g, w) for i, (g, w) in enumerate(zip(got[c], want[c])) if g != w]
            assert len(got[c]) == len(want[c]) and not bad, \
                f"{where} column {c!r}: cell kinds differ from the reference at (row, got, want) {bad}"
    # r4: the sign of every float zero and NaN (`math.copysign`), which kinds, repr and the frame equality erase
    signs = {
        "pandas": (cell_signs({c: out[c].tolist() for c in out.columns}),
                   cell_signs({c: ref[c].tolist() for c in ref.columns})),
        "polars": (cell_signs({c: out_pl[c].to_list() for c in out_pl.columns}),
                   cell_signs({c: ref_pl[c].to_list() for c in ref_pl.columns})),
    }
    for where, (got, want) in signs.items():
        for c in want:
            bad = [(i, g, w) for i, (g, w) in enumerate(zip(got[c], want[c])) if g != w]
            assert not bad, f"{where} column {c!r}: cell signs differ from the reference at (row, got, want) {bad}"


def assert_same_result(out, out_pl, ref, ref_pl, dtypes: dict | None = None) -> None:
    """B1: the handler's real output (`out` pandas, `out_pl` polars) equals engine="python"'s (`ref`, `ref_pl`):
    values, dtypes, index, column order and (r3) the kind of every cell, exactly; and both carry the explicit dtype
    list (`dtypes`, default `EXPECTED_DTYPES`: the initial/edited table; `EXPECTED_DTYPES_NONE_CLEANED` when no phone
    is cleaned)."""
    import pandas.testing as pdt
    import polars.testing as plt

    want = EXPECTED_DTYPES if dtypes is None else dtypes
    assert {c: str(t) for c, t in ref.dtypes.items()} == want, dict(ref.dtypes)  # the reference itself, first
    assert {c: str(t) for c, t in out.dtypes.items()} == want, dict(out.dtypes)
    assert {c: str(t) for c, t in ref_pl.schema.items()} == EXPECTED_PL_SCHEMA, ref_pl.schema
    assert {c: str(t) for c, t in out_pl.schema.items()} == EXPECTED_PL_SCHEMA, out_pl.schema
    pdt.assert_frame_equal(out, ref, check_exact=True, check_dtype=True, check_index_type=True,
                           check_column_type=True, check_names=True)
    plt.assert_frame_equal(out_pl, ref_pl, check_exact=True, check_dtypes=True, check_column_order=True,
                           check_row_order=True)
    assert_same_kinds(out, out_pl, ref, ref_pl)


def run_example(code: str, env: dict | None = None, timeout: float = 300, cwd: Path = EXAMPLE) -> dict:
    """Run `code` in a child with the example's modules importable; it must leave its result (a picklable dict) in
    the variable `result`. Returns that dict. `cwd` is the example directory (the repo's, or a test's copy)."""
    with tempfile.TemporaryDirectory(prefix="e2r2-") as td:
        res = Path(td) / "result.pkl"
        full = (f"import pickle, sys\n{code}\n"
                f"pickle.dump(result, open({str(res)!r}, 'wb'))\n")
        e = os.environ | {"PYTHONPATH": os.pathsep.join([str(REPO), str(cwd)]), "PYTHONUTF8": "1",
             "PYTHSCRIBE_E2_CONTROL": "", **(env or {})}
        p = subprocess.run([sys.executable, "-c", full], cwd=str(cwd), env=e, capture_output=True, text=True,
                           encoding="utf-8", timeout=timeout)
        assert p.returncode == 0, p.stderr[-4000:]
        with open(res, "rb") as fh:
            return pickle.load(fh)


# ------------------------------------------------------------------------------------------------- B4
_ROW = re.compile(r'^\|\s*`(?P<arg>"[^`]*"|None)`\s*\|\s*`(?P<want>"[^`]*"|None)`\s*\|')


def readme_examples(text: str) -> list[tuple]:
    """The README's `clean_phone_s` example table: `| "<input>" | "<result>" or None |` rows, as Python values."""
    import ast

    rows = []
    for line in text.splitlines():
        m = _ROW.match(line.strip())
        if m:
            rows.append((ast.literal_eval(m["arg"]), ast.literal_eval(m["want"])))
    return rows
