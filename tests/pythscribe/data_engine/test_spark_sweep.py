"""The Spark Tier-1 generated edge sweep (`_gen_spark_sweep.py`): every cell against the plain reference arm; the gate
is SILENT == 0, and `fallback="raise"` compiles cells on both forms (so the sweep is not CPython vs CPython).
The suite runs the own-type cells; `PYTHSCRIBE_SPARK_SWEEP_FULL=1` adds every kernel on every other column type (the
evidence run), and `PYTHSCRIBE_SPARK_SWEEP_OUT=<file>` writes the per-cell report."""
from __future__ import annotations

import json
import os

from m3_common import engine_env  # noqa: F401
from spark_common import require_spark, spark, sx  # noqa: F401

require_spark()

import _gen_spark_sweep as G  # noqa: E402
from test_spark_tier1 import ref_map_in_arrow, ref_pandas_udf  # noqa: E402


def _df_of(sx):
    def df_of(vals, stype, parts):
        return (sx.createDataFrame([(i, v, f"t{i}") for i, v in enumerate(vals)], f"id long, x {stype}, tag string")
                .repartition(parts, "id"))
    return df_of


def test_spark_generated_edge_sweep_has_no_silent_cell(sx, allow_fallback):
    full = os.environ.get("PYTHSCRIBE_SPARK_SWEEP_FULL", "").strip() == "1"
    report = G.run(sx, ref_pandas_udf, ref_map_in_arrow, _df_of(sx), [], full=full)
    out = os.environ.get("PYTHSCRIBE_SPARK_SWEEP_OUT")
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump({"summary": G.summary(report), "cells": report}, fh, indent=1)
    silent = [r for r in report if r["class"] in ("SILENT", "NOT_ENGINE", "SHIPPING_DIFF", "DRIVER_WRONG")]
    assert not silent, silent[:10]
    assert sum(r["class"] == "ENGINE" for r in report) == 2 * len(G.cells(False)), "the engine-on-path rows ran"
    unknown = [r for r in report if r["class"] == "REFUSED_DATA" and not G.known_data_refusal(r)]
    assert not unknown, unknown[:10]
    for form in ("pandas_udf", "map_in_arrow"):
        compiled = [r for r in report if r["form"] == form and r["mode"] == "raise" and r["class"] == "EQUAL"]
        assert len(compiled) >= 50, (form, len(compiled))
    assert len(report) >= (1500 if full else 400), len(report)


def test_known_data_refusal_int64_overflow_and_its_controls():
    """The int64 output refusal is a known mechanism only where CPython's own result is outside int64; the controls
    (the same refusal text on a value whose CPython result fits, and an unlisted refusal) stay unknown (RED)."""
    ovf = ("('raise', 'WasmOutputOverflow', '__pyths_batch_i_inc: row 0: int result does not fit int64; "
           "engine=\"python\" would produce a uint64/object column; refused rather than wrapped')")
    row = {"kernel": "i_inc", "stype": "long", "value": str(2 ** 63 - 1), "ours": ovf}
    assert G.known_data_refusal(row)
    assert not G.known_data_refusal(dict(row, value="7"))  # control: CPython's 8 fits int64
    assert not G.known_data_refusal(dict(row, ours="('raise', 'WasmEngineRefusal', 'something else')"))  # control
