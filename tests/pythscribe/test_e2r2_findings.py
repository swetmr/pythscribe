"""E2 round 2: the Codex round-1 witnesses on the DataFrame apps (examples/dataframe-engine), without a browser.
The browser e2e (test_e2e_dataframe_apps.py) applies the same checks (`_e2_frames.py`) to the apps themselves.

B1  the equality erased dtypes: `total` as object vs float64 gave the same canonical JSON. Now the check is
    `assert_same_result` (pandas/polars `assert_frame_equal(check_exact=True)` + the explicit dtype list) on the
    handler's REAL output frames, which the handler's test hook now dumps.
B2  the "cleared price" edit cleared a price that was already NaN (Søren, row 4): a dropped edit passed. Now every
    edit changes its cell and the received frame must carry each one.
B3  under PYTHSCRIBE_NO_JIT=1 (no compiler) the app answers with engine="python"'s exact result, counts the
    fallbacks, and its status line carries the fallback warning; the normal run crosses with 0 fallbacks.
B4  the README said a row with full-width digits gives None; `"５555-246-8100"` gives "+1-555-246-8100". The README
    now carries an example table, run here on CPython and on the engine.
Each fix class has a paired control that goes RED on its mutant (the `_control_` tests).
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

import _e2_frames as F
from conftest import gate, gate_import

PYTHS = os.environ.get("PYTHSCRIBE_PYTHS") or str(F.REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))


@pytest.fixture(autouse=True, scope="module")
def _need_stack():
    for m in ("pandas", "polars"):
        gate_import(m)


@pytest.fixture
def engine_env(tmp_path):
    gate(Path(PYTHS).is_file(), "a release `pyths` (target/release) is required: the engine compiles the kernels")
    return {"PYTHSCRIBE_PYTHS": PYTHS, "PYTHSCRIBE_NO_JIT": "", "PYTHSCRIBE_CACHE": str(tmp_path / "cache")}


HANDLE = """
import pipeline
df = pipeline.initial_table()
out, status, canon = pipeline.handle(df)
import pickle, os
dumped = pickle.load(open(os.environ["PYTHSCRIBE_E2_DUMP"], "rb"))
ref, ref_pl, _ = pipeline.clean_table(dumped["received"], "python")
import json
result = {"dumped": dumped, "ref": ref, "ref_pl": ref_pl, "status": status, "shown": json.loads(canon),
          "initial": pipeline.initial_table()}
"""


def _handle(env: dict, tmp_path: Path, **extra) -> dict:
    return F.run_example(HANDLE, {**env, "PYTHSCRIBE_E2_DUMP": str(tmp_path / "dump.pkl"), **extra})


# ------------------------------------------------------------------------------------------------- B1
def test_b1_the_handler_output_equals_engine_python_dtypes_included(engine_env, tmp_path):
    r = _handle(engine_env, tmp_path)
    d = r["dumped"]
    F.assert_same_result(d["output"], d["output_pl"], r["ref"], r["ref_pl"])
    assert r["shown"]["output"]["dtypes"] == F.EXPECTED_DTYPES  # what the UI shows is the real output's dtypes


def test_b1_witness_a_dtype_only_change_passes_the_canonical_json_but_not_the_check(engine_env, tmp_path):
    """Codex B1: `total` as object (same values) vs float64. The old check (canonical cells) cannot see it."""
    r = _handle(engine_env, tmp_path, PYTHSCRIBE_E2_CONTROL="dtype")
    d = r["dumped"]
    assert str(d["output"]["total"].dtype) == "object" and str(r["ref"]["total"].dtype) == "float64"
    # the old equality, reproduced (r1 pipeline.canon): per cell [type name, repr] of `tolist()`
    def old_canon(df):
        return {c: [[type(v).__name__, repr(v)] if not (isinstance(v, float) and v != v) else ["float", "nan"]
                     for v in df[c].tolist()] for c in df.columns}
    assert old_canon(d["output"]) == old_canon(r["ref"])  # the witness: the old check is GREEN on a dtype change
    with pytest.raises(AssertionError):
        F.assert_same_result(d["output"], d["output_pl"], r["ref"], r["ref_pl"])


# ------------------------------------------------------------------------------------------------- B2
def test_b2_every_edit_changes_its_cell():
    import pandas as pd

    initial = pd.DataFrame(_initial_rows(), columns=["name", "phone", "qty", "unit_price", "discount"])
    for r, c, new in F.EDITS:
        F.assert_edit_changes_cell(initial, r, c, new)


def test_b2_witness_clearing_sorens_price_proves_nothing():
    """Codex B2: Søren's (row 4) unit_price is already NaN: clearing it cannot show the edit landed."""
    import pandas as pd

    initial = pd.DataFrame(_initial_rows(), columns=["name", "phone", "qty", "unit_price", "discount"])
    with pytest.raises(AssertionError, match="does not change the cell"):
        F.assert_edit_changes_cell(initial, 4, "unit_price", F.CLEARED)


@pytest.mark.parametrize("dropped", ["all", "phone", "unit_price"])
def test_b2_control_a_dropped_edit_fails(dropped):
    import pandas as pd

    initial = pd.DataFrame(_initial_rows(), columns=["name", "phone", "qty", "unit_price", "discount"])
    received = initial.copy()
    for r, c, new in F.EDITS:
        if dropped not in ("all", c):
            received.loc[r, c] = new if new is not None else float("nan")
    with pytest.raises(AssertionError, match="did not reach the handler"):
        F.assert_edits_landed(initial, received)
    full = initial.copy()  # and with no edit dropped it holds
    full["unit_price"] = full["unit_price"].astype("float64")
    for r, c, new in F.EDITS:
        full.loc[r, c] = new if new is not None else float("nan")
    F.assert_edits_landed(initial, full)


def _initial_rows():
    r = F.run_example("import pipeline\nresult = {'rows': pipeline.CUSTOMERS}")
    return r["rows"]


# ------------------------------------------------------------------------------------------------- B3
def test_b3_normal_run_crosses_every_step_with_no_fallback(engine_env, tmp_path):
    r = _handle(engine_env, tmp_path)
    st = r["shown"]["stats"]
    assert st["clean_phone_s"]["batch_crossings"] == 2 and st["order_total"]["batch_crossings"] == 1, st
    assert st["clean_phone_s"]["fallbacks"] == 0 and st["order_total"]["fallbacks"] == 0 and st["warnings"] == [], st
    assert r["status"].startswith("engine=wasm ran every step") and "no CPython fallback" in r["status"], r["status"]


@pytest.mark.parametrize("how", ["no_jit", "no_compiler"])
def test_b3_without_a_compiler_the_app_answers_and_says_so(how, engine_env, tmp_path, allow_fallback):
    extra = {"PYTHSCRIBE_NO_JIT": "1"} if how == "no_jit" else {"PYTHSCRIBE_PYTHS": str(tmp_path / "no-such-pyths")}
    r = _handle(engine_env, tmp_path, **extra)
    d = r["dumped"]
    F.assert_same_result(d["output"], d["output_pl"], r["ref"], r["ref_pl"])  # engine="python"'s exact result
    st = r["shown"]["stats"]
    assert st["clean_phone_s"]["batch_crossings"] == 0 and st["order_total"]["batch_crossings"] == 0, st
    assert st["clean_phone_s"]["fallbacks"] == 2 and st["order_total"]["fallbacks"] == 1, st
    assert st["clean_phone_s"]["fallback_reason"] == st["order_total"]["fallback_reason"] == "compiler-unavailable"
    assert len(st["warnings"]) == 2 and all("compiler-unavailable" in w
                                            for w in st["warnings"]), st["warnings"]
    s = r["status"]
    assert s.startswith("WARNING: engine=wasm fell back to CPython") and "clean_phone_s x2 (compiler-unavailable)" in s \
        and "order_total x1 (compiler-unavailable)" in s and "ran on the CPython oracle" in s, s


# ------------------------------------------------------------------------------------------------- B4
README = F.EXAMPLE / "README.md"


def _check_readme(text: str, env: dict) -> list:
    rows = F.readme_examples(text)
    assert len(rows) >= 4, rows
    assert any(isinstance(a, str) and any(not ch.isascii() and ch.isdigit() for ch in a) and w is not None
               for a, w in rows), "the table must show a non-ASCII-digit input that is still cleaned"
    assert any(isinstance(a, str) and any(not ch.isascii() and ch.isdigit() for ch in a) and w is None
               for a, w in rows), "the table must show a row rejected for its ASCII-digit count"
    assert any(isinstance(a, str) and any(not (ch.isascii() and (ch.isdigit() or ch in " -.()+")) for ch in a)
               and w is not None for a, w in rows), "the table must show a cleaned row with a separator outside ` -.()+`"
    assert any(isinstance(a, str) and a.lstrip().startswith(("+1", "001", "1")) and w is not None
               for a, w in rows), "the table must show a row whose country prefix is dropped"
    assert any(isinstance(a, str) and "x" in a and w is not None
               for a, w in rows), "the table must show a row whose extension is cut"
    # CPython: the kernel itself, against the table. The engine: `s.map(f, engine=wasm)` against pandas' own
    # `s.map(f)` (engine="python"), exactly (pandas stores a returned None as nan in the `str` result column).
    code = ("import pandas as pd, pandas.testing as pdt\nfrom kernels import clean_phone_s\nfrom pythscribe import wasm\n"
            f"args = {[a for a, _ in rows]!r}\n"
            "s = pd.Series(args, dtype=object)\n"
            "eng, ref = s.map(clean_phone_s, engine=wasm(fallback='raise')), s.map(clean_phone_s)\n"
            "pdt.assert_series_equal(eng, ref, check_exact=True)\n"
            "result = {'cpython': [clean_phone_s(a) for a in args]}\n")
    got = F.run_example(code, env)
    return [(a, w, c) for (a, w), c in zip(rows, got["cpython"]) if c != w]


def test_b4_readme_examples_hold_on_cpython_and_on_the_engine(engine_env):
    text = README.read_text(encoding="utf-8")
    assert _check_readme(text, engine_env) == []
    assert "such a row gives `None`" not in text  # the r1 over-claim


@pytest.mark.parametrize("row,wrong", [('| `"５555-246-8100"` | `"+1-555-246-8100"` |', '| `"５555-246-8100"` | `None` |'),
                                       ('| `"５55-246-8100"` | `None` |', '| `"５55-246-8100"` | `"+1-555-246-8100"` |')])
def test_b4_control_a_wrong_readme_example_is_red(engine_env, row, wrong):
    text = README.read_text(encoding="utf-8").replace(row, wrong)
    assert text != README.read_text(encoding="utf-8")
    with pytest.raises(AssertionError):
        assert _check_readme(text, engine_env) == []
