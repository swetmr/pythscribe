"""E2 round 3: the Codex round-2 witnesses on the DataFrame apps (examples/dataframe-engine), without a browser.
The browser e2e (test_e2e_dataframe_apps.py) applies the same checks (`_e2_frames.py`) to the apps themselves.

B1  `pandas.testing.assert_frame_equal(check_exact=True)` treats `None` and `nan` in an object column as equal: the
    handler's output with `phone_clean_pl` row 2 set to `nan` (the reference holds `None`) passed. Now the shared
    checker `assert_same_result` also compares, per cell, the KIND of every value (`cell_kind`: None / float nan /
    numpy nan / pd.NA / pd.NaT) against the REFERENCE, for pandas and for polars (before and after `to_pandas()`).
    Witness: `PYTHSCRIBE_E2_CONTROL=nakind` on the real handler, RED; the kind cases one by one, RED; identical
    frames, GREEN.
B2  the README promised a `str` column with `nan` whatever the table; with every phone "bad", pandas gives an
    `object` column of `None` (it infers `Series.map`'s result dtype from the values), on CPython and on the engine.
    The README now states each case (a table), checked here against a run of the handler ON THE ENGINE with the
    all-invalid table, the all-missing table and the initial table, each against engine="python" exactly. Control:
    a handler that forces `phone_clean` to `str` (`PYTHSCRIBE_E2_CONTROL=mask`) masks the difference: RED. And a
    README carrying r2's claim: RED.
r4 (Fable r3): the EMPTY table is a fourth case (pandas keeps `str`: README row "no rows", `F.expected_dtypes`); the
    positive B1 test asserts the batch crossings itself. The generated edge sweep is test_e2r4_sweep.py.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

import _e2_frames as F
from conftest import gate, gate_import

PYTHS = os.environ.get("PYTHSCRIBE_PYTHS") or str(F.REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
README = F.EXAMPLE / "README.md"


@pytest.fixture(autouse=True, scope="module")
def _need_stack():
    for m in ("pandas", "polars"):
        gate_import(m)


@pytest.fixture
def engine_env(tmp_path):
    gate(Path(PYTHS).is_file(), "a release `pyths` (target/release) is required: the engine compiles the kernels")
    return {"PYTHSCRIBE_PYTHS": PYTHS, "PYTHSCRIBE_NO_JIT": "", "PYTHSCRIBE_CACHE": str(tmp_path / "cache")}


# the tables: "initial" (some phones cleaned), "all_bad" (Codex r2 B2: every phone "bad"), "all_missing"
# r4 (Fable r3 SHOULD-FIX): "empty" (0 rows) keeps `str` -- it is not "none cleaned"
TABLES = {"initial": None, "all_bad": "bad", "all_missing": None, "empty": None}

HANDLE = """
import pipeline, pickle, os, json
df = pipeline.initial_table()
if {table!r} == "all_bad":
    df["phone"] = "bad"
elif {table!r} == "all_missing":
    df["phone"] = None
elif {table!r} == "empty":
    df = df.iloc[0:0].copy()
out, status, canon = pipeline.handle(df)
dumped = pickle.load(open(os.environ["PYTHSCRIBE_E2_DUMP"], "rb"))
ref, ref_pl, _ = pipeline.clean_table(dumped["received"], "python")
result = {{"dumped": dumped, "ref": ref, "ref_pl": ref_pl, "status": status, "shown": json.loads(canon),
           "ref_canon": pipeline.canon(ref)}}
"""


def _handle(env: dict, tmp_path: Path, table: str = "initial", **extra) -> dict:
    return F.run_example(HANDLE.format(table=table), {**env, "PYTHSCRIBE_E2_DUMP": str(tmp_path / "dump.pkl"), **extra})


# ------------------------------------------------------------------------------------------------- B1
def test_b1_witness_none_stored_as_nan_passes_the_frame_equality_but_not_the_check(engine_env, tmp_path):
    """Codex r2 B1, on the real handler (engine path): `phone_clean_pl` row 2 is `nan`, the reference's is `None`."""
    import pandas.testing as pdt

    r = _handle(engine_env, tmp_path, PYTHSCRIBE_E2_CONTROL="nakind")
    out, ref = r["dumped"]["output"], r["ref"]
    got, want = out["phone_clean_pl"].tolist()[2], ref["phone_clean_pl"].tolist()[2]
    print(f"[r3 B1 witness] phone_clean_pl[2] out={got!r} ref={want!r} dtype={out['phone_clean_pl'].dtype}")
    assert want is None and isinstance(got, float) and got != got
    pdt.assert_frame_equal(out, ref, check_exact=True)  # the witness: GREEN on the frame equality alone
    with pytest.raises(AssertionError, match=r"pandas column 'phone_clean_pl': cell kinds differ .*\(2, "):
        F.assert_same_result(out, r["dumped"]["output_pl"], ref, r["ref_pl"])
    assert r["shown"]["output"] != r["ref_canon"]  # what the page shows differs from the reference too


def test_b1_the_real_handler_output_equals_the_reference_cell_kinds_included(engine_env, tmp_path):
    r = _handle(engine_env, tmp_path)
    d = r["dumped"]
    F.assert_same_result(d["output"], d["output_pl"], r["ref"], r["ref_pl"])
    assert r["shown"]["output"] == r["ref_canon"]  # the page's canonical JSON is the REFERENCE's
    st = r["shown"]["stats"]  # r4 NIT: the engine path, proved by this test itself (10 rows)
    assert (st["clean_phone_s"]["batch_crossings"], st["clean_phone_s"]["batch_rows"]) == (2, 20), st
    assert (st["order_total"]["batch_crossings"], st["order_total"]["batch_rows"]) == (1, 10), st
    assert st["clean_phone_s"]["fallbacks"] == 0 and st["order_total"]["fallbacks"] == 0 and st["warnings"] == [], st


def _missing_kinds():
    import numpy as np
    import pandas as pd

    return {"None": None, "nan": float("nan"), "np.nan64": np.float64("nan"), "pd.NA": pd.NA, "pd.NaT": pd.NaT}


@pytest.mark.parametrize("want", ["None", "nan", "np.nan64", "pd.NA", "pd.NaT"])
@pytest.mark.parametrize("got", ["None", "nan", "np.nan64", "pd.NA", "pd.NaT"])
def test_b1_every_missing_value_kind_is_told_apart_in_pandas(got, want):
    import pandas as pd
    import polars as pl

    k = _missing_kinds()
    out = pd.DataFrame({"a": pd.Series(["x", k[got]], dtype=object)})
    ref = pd.DataFrame({"a": pd.Series(["x", k[want]], dtype=object)})
    p = pl.DataFrame({"a": ["x", None]})
    if got == want:  # the paired GREEN: the same kind passes
        F.assert_same_kinds(out, p, ref, p)
    else:
        with pytest.raises(AssertionError, match="cell kinds differ"):
            F.assert_same_kinds(out, p, ref, p)


def test_b1_a_polars_null_and_nan_are_told_apart_though_to_pandas_merges_them():
    """polars keeps a null and a float NaN apart; `to_pandas()` turns both into `nan`. The kind check reads polars
    BEFORE the conversion too, so a null where the reference holds NaN is RED even though the converted frames match."""
    import pandas as pd
    import polars as pl

    a, b = pl.DataFrame({"x": [1.0, None]}), pl.DataFrame({"x": [1.0, float("nan")]})
    assert F.cell_kinds({"x": a.to_pandas()["x"].tolist()}) == F.cell_kinds({"x": b.to_pandas()["x"].tolist()})
    p = pd.DataFrame({"x": [1.0]})
    with pytest.raises(AssertionError, match=r"^polars column 'x': cell kinds differ"):
        F.assert_same_kinds(p, a, p, b)
    F.assert_same_kinds(p, a, p, a)
    # a polars String null converts to pandas `nan` (str dtype): checked after the conversion as well
    s = pl.DataFrame({"p": ["a", None]}, schema={"p": pl.String})
    assert F.cell_kinds({"p": s.to_pandas()["p"].tolist()})["p"][1] == "builtins.float:nan"


# ------------------------------------------------------------------------------------------------- B2
_README_ROW = re.compile(r"^\|\s*(?P<case>at least one cleaned|none cleaned[^|]*?)\s*\|\s*`(?P<pd>\w+)`, each `None` "
                         r"(?:stored as|kept as) `(?P<pdkind>None|nan)`\s*\|\s*`(?P<pl>\w+)`, each `None` a null\s*\|"
                         r"\s*`(?P<shown>\w+)`, each null `(?P<shownkind>None|nan)`\s*\|$")
# r4: the empty-table row: no cell, so no missing kind
_README_EMPTY = re.compile(r"^\|\s*no rows \(an empty table\)\s*\|\s*`(?P<pd>\w+)`, no cell\s*\|\s*`(?P<pl>\w+)`, no cell\s*\|"
                           r"\s*`(?P<shown>\w+)`, no cell\s*\|$")
KIND = {"None": "builtins.NoneType", "nan": "builtins.float:nan"}


def readme_missing_cases(text: str) -> dict:
    """The README's missing-value table: {"some": (pandas dtype, kind, polars dtype, shown dtype, kind), "none": ...}."""
    rows = {}
    for line in text.splitlines():
        m = _README_ROW.match(line.strip())
        if m:
            key = "some" if m["case"].startswith("at least") else "none"
            rows[key] = (m["pd"], KIND[m["pdkind"]], m["pl"], m["shown"], KIND[m["shownkind"]])
        m = _README_EMPTY.match(line.strip())
        if m:
            rows["empty"] = (m["pd"], None, m["pl"], m["shown"], None)
    return rows


def _observed(r: dict) -> tuple:
    """(pandas dtype, the kind of its missing cells, polars dtype, shown dtype, the kind of its missing cells) of the
    handler's REAL output; the missing cells are the rows the kernel rejected (None in the polars column)."""
    out, out_pl = r["dumped"]["output"], r["dumped"]["output_pl"]
    if len(out) == 0:  # r4: the empty table -- dtypes only, no cell
        return (str(out["phone_clean"].dtype), None, str(out_pl.schema["phone"]), str(out["phone_clean_pl"].dtype), None)
    rows = [i for i, v in enumerate(out_pl["phone"].to_list()) if v is None]
    assert rows
    k_pd = {F.cell_kind(out["phone_clean"].tolist()[i]) for i in rows}
    k_sh = {F.cell_kind(out["phone_clean_pl"].tolist()[i]) for i in rows}
    assert len(k_pd) == 1 and len(k_sh) == 1, (k_pd, k_sh)
    return (str(out["phone_clean"].dtype), k_pd.pop(), str(out_pl.schema["phone"]), str(out["phone_clean_pl"].dtype),
            k_sh.pop())


@pytest.mark.parametrize("table", list(TABLES))
def test_b2_the_handler_on_the_engine_equals_engine_python_and_the_readme_table(table, engine_env, tmp_path):
    r = _handle(engine_env, tmp_path, table)
    d = r["dumped"]
    cleaned = [v for v in d["output_pl"]["phone"].to_list() if v is not None]
    n = len(d["output"])
    dtypes = F.expected_dtypes(n, len(cleaned))  # r4 (Fable r3): an empty table keeps `str`, it is not "none cleaned"
    F.assert_same_result(d["output"], d["output_pl"], r["ref"], r["ref_pl"], dtypes=dtypes)  # exact, kinds included
    assert r["shown"]["output"] == r["ref_canon"]
    st = r["shown"]["stats"]
    # the ENGINE path answered; on 0 rows pandas / polars call no function and the engine makes no crossing (V-A2-9c)
    assert st["clean_phone_s"]["batch_crossings"] == (2 if n else 0) and st["clean_phone_s"]["fallbacks"] == 0 \
        and st["order_total"]["batch_crossings"] == (1 if n else 0) and st["order_total"]["fallbacks"] == 0 \
        and st["warnings"] == [], st
    obs = _observed(r)
    case = "empty" if n == 0 else "some" if cleaned else "none"
    print(f"[r3 B2 {table}] cleaned={len(cleaned)} observed={obs} readme[{case}]={readme_missing_cases(README.read_text(encoding='utf-8')).get(case)}")
    assert (table in ("initial", "empty")) == (bool(cleaned) or n == 0)
    assert readme_missing_cases(README.read_text(encoding="utf-8"))[case] == obs


def test_b2_the_readme_states_both_cases():
    assert set(readme_missing_cases(README.read_text(encoding="utf-8"))) == {"some", "none", "empty"}


def test_b2_control_the_r3_readme_without_the_empty_row_is_red(engine_env, tmp_path):
    """r4 (Fable r3 SHOULD-FIX README.md:62): r3's README had no empty-table row, so an empty table fell under "none
    cleaned" (`object`); the run gives `str`."""
    r = _handle(engine_env, tmp_path, "empty")
    rows = readme_missing_cases(README.read_text(encoding="utf-8"))
    assert _observed(r) == rows["empty"] != (rows["none"][0], None, rows["none"][2], rows["none"][3], None)
    assert F.expected_dtypes(0, 0) != F.EXPECTED_DTYPES_NONE_CLEANED  # r3's selection (`if cleaned`) picked this


def test_b2_control_a_handler_that_forces_str_masks_the_dtype_and_is_red(engine_env, tmp_path):
    r = _handle(engine_env, tmp_path, "all_bad", PYTHSCRIBE_E2_CONTROL="mask")
    d = r["dumped"]
    print(f"[r3 B2 control mask] phone_clean dtype={d['output']['phone_clean'].dtype} ref={r['ref']['phone_clean'].dtype}")
    with pytest.raises(AssertionError):
        F.assert_same_result(d["output"], d["output_pl"], r["ref"], r["ref_pl"], dtypes=F.EXPECTED_DTYPES_NONE_CLEANED)
    assert _observed(r) != readme_missing_cases(README.read_text(encoding="utf-8"))["none"]


def test_b2_control_the_r2_readme_claim_is_red(engine_env, tmp_path):
    """r2's README said `str` / `nan` whatever the table: on the all-invalid table the run disagrees."""
    text = README.read_text(encoding="utf-8")
    old = "| none cleaned (every phone invalid or missing) | `object`, each `None` kept as `None` |"
    assert old in text
    wrong = text.replace(old, "| none cleaned (every phone invalid or missing) | `str`, each `None` stored as `nan` |")
    r = _handle(engine_env, tmp_path, "all_bad")
    assert readme_missing_cases(wrong)["none"] != _observed(r)
