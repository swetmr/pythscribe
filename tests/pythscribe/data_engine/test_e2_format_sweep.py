"""E2 generated edge sweep (`e2_format_sweep.py`), reduced spec set, through the shipped engine path vs CPython 3.14.7:
no DIFF cell, every `%` cell the keyed refusal `str-form-not-admitted` (a numeric signature's body: the merge base's
own refusal). Paired control: with the NumPy repr rule
dropped (`engine_np_repr_admitted`) the row-path `repr` cells are DIFF (the generated rows see the property)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate_import
from m3_common import compiler_fault, engine_env, faults_pyths  # noqa: F401 -- fixtures

gate_import("pandas")
HERE = Path(__file__).resolve().parent


def sweep(tmp_path, env_extra, args):
    out = tmp_path / "sweep.json"
    env = os.environ | dict(**env_extra)
    env["PYTHONPATH"] = str(HERE.parents[2]) + os.pathsep + env.get("PYTHONPATH", "")
    code = "import sys, e2_format_sweep as S; sys.exit(S.main(sys.argv))"
    r = subprocess.run([sys.executable, "-c", code, str(out), *args], cwd=HERE, env=env, capture_output=True,
                       text=True, timeout=3000)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(out.read_text())


def test_e2_format_sweep_reduced_has_no_diff(engine_env, tmp_path):
    rows = sweep(tmp_path, {}, ["--max-specs=40", "--paths=map,row,scalar,body,twice"])
    diff = [r for r in rows if r["verdict"] == "DIFF"]
    assert not diff, diff[:10]
    pct = [r for r in rows if r["form"].startswith("percent:")]
    # (a bool-dtype frame is refused by the row reader before any compile: `row-dtype-not-admitted`, D-1; a numeric
    # signature whose body formats with `%` is not a text kernel E2 admits, so it keeps the merge base's refusal, the
    # numeric admission's first refused form: its string literal)
    main_refusal = "cannot be compiled to an engine kernel: string literals are not supported on the WASM fast path"
    ok = lambda r: r["verdict"] == "REFUSED" and (  # noqa: E731
        (r["reason"] == "kernel-not-compilable" and main_refusal in r["detail"]) if r["path"] == "body" else
        r["reason"] == "str-form-not-admitted" or (
            r["path"] == "row" and r["lane"] == "bool" and r["reason"] == "row-dtype-not-admitted"))
    assert pct and all(ok(r) for r in pct), [r for r in pct if not ok(r)][:5]
    assert sum(r["verdict"] in ("EQUAL", "EQUAL_RAISE") for r in rows) > 1000


def test_e2_format_sweep_control_np_repr_admitted_is_red(compiler_fault, tmp_path):
    tf = faults_pyths()
    rows = sweep(tmp_path, {"PYTHSCRIBE_PYTHS": str(tf), "PYTHSCRIBE_TEST_COMPILER_FAULT": "engine_np_repr_admitted"},
                 ["--max-specs=1", "--paths=row"])
    assert any(r["verdict"] == "DIFF" and r["form"] in ("repr", "fstr_r") for r in rows), rows[:20]


def test_e2_format_sweep_control_partial_scan_body_is_red(compiler_fault, tmp_path):
    """The `body` cells' paired control: with the text classification read from a typing that stopped
    (`engine_str_body_partial_scan`), a numeric signature whose body formats with `%` is sent to the typed str
    admission, and its `%` cells name that admission's refusal instead of the merge base's."""
    tf = faults_pyths()
    rows = sweep(tmp_path, {"PYTHSCRIBE_PYTHS": str(tf), "PYTHSCRIBE_TEST_COMPILER_FAULT": "engine_str_body_partial_scan"},
                 ["--max-specs=1", "--paths=body"])
    pct = [r for r in rows if r["form"].startswith("percent:")]
    assert pct and any(r["reason"] == "str-form-not-admitted" for r in pct), pct[:5]
