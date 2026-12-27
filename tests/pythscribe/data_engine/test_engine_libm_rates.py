"""The documented platform divergence of the C-library-valued maths functions in an engine kernel.

  * a fresh seeded sample through the shipped engine path: the engine is the correctly rounded value (MPFR) on
    EVERY row, so every row that differs from this host's CPython is the host's C library, never the engine;
  * the controls: a result one double off is counted as not correctly rounded, and an empty sample fails;
  * the table in `docs/known-limitations.md` is the committed measurement, number for number.
"""
from __future__ import annotations

import json
import math
import re
import warnings
from pathlib import Path

import pytest

from conftest import gate_import

pd = gate_import("pandas")
gate_import("gmpy2")

import engine_libm_rates as R  # noqa: E402
from m3_common import engine_env  # noqa: E402,F401

warnings.filterwarnings("ignore", category=RuntimeWarning)
REPO = Path(__file__).resolve().parents[3]
GOLDEN = Path(__file__).resolve().parent / "golden" / "engine_libm_rates_linux_x86_64_glibc_2_39.json"
SAMPLE = 4000


@pytest.mark.parametrize("name", sorted(R.DOMAINS))
def test_the_engine_is_correctly_rounded_on_every_sampled_row(engine_env, name):
    row = R.measure(SAMPLE, seed=20261112, only={name})[name]
    assert row["rows"] == SAMPLE > 0
    assert row["engine_not_correctly_rounded_all_rows"] == 0, row
    # so a row that differs from CPython is CPython's C library: the engine is the reference there
    assert row["engine_correctly_rounded_on_differing_rows"] == row["differ"], row
    assert row["differ"] == row["cpython_not_correctly_rounded_all_rows"], row


def test_control_a_result_one_double_off_is_counted(engine_env, monkeypatch):
    """The comparison is not vacuous: an engine result moved by one double is counted on every row, and an empty
    sample is an error."""
    real = R.engine_map  # the measurement's engine entry (pandas 3: `Series.map(fn, engine=...)` itself)

    def off_by_one(s, fn, *a, **kw):
        return real(s, fn, *a, **kw).map(lambda v: math.nextafter(v, math.inf))

    monkeypatch.setattr(R, "engine_map", off_by_one)
    row = R.measure(200, seed=1, only={"math.exp"})["math.exp"]
    assert row["engine_not_correctly_rounded_all_rows"] == 200
    with pytest.raises(AssertionError):
        R.measure(0, only={"math.exp"})


def test_the_committed_measurement_is_complete_and_the_engine_is_the_reference_in_it():
    g = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert set(g["functions"]) == set(R.DOMAINS) and g["rows_per_function"] >= 100_000
    for name, row in g["functions"].items():
        assert row["rows"] == g["rows_per_function"], name
        assert row["engine_not_correctly_rounded_all_rows"] == 0, name
        assert row["differ"] == row["cpython_not_correctly_rounded_all_rows"] > 0, name
        assert math.isclose(row["rate_percent"], 100.0 * row["differ"] / row["rows"]), name


def test_the_documented_table_is_the_committed_measurement():
    g = json.loads(GOLDEN.read_text(encoding="utf-8"))
    text = (REPO / "docs" / "known-limitations.md").read_text(encoding="utf-8")
    block = text.split("<!-- engine-libm-rates:begin -->")[1].split("<!-- engine-libm-rates:end -->")[0]
    rows = re.findall(r"^\| `([^`]+)` \| ([\d,]+) \| ([\d.]+)% \| (\d+) \|$", block, flags=re.M)
    assert [r[0] for r in rows] == list(g["functions"])  # every function, in the measurement's order
    for name, differ, share, ulp in rows:
        m = g["functions"][name]
        assert int(differ.replace(",", "")) == m["differ"], name
        assert share == f"{m['rate_percent']:.3f}", name
        assert int(ulp) == m["max_ulp"], name
    host = g["host"]
    assert f"glibc {host['libc'].split()[-1]}" in text and f"CPython {host['python']}" in text
    assert f"{g['rows_per_function']:,} random arguments per function" in text
    assert f"{g['rows_per_function'] * len(g['functions']):,} rows" in text
