"""`int(s)` / `int(s, base)` / `float(s)` on the engine path (`e9_parse_sweep.py`, its `--tiny` slice) vs CPython
3.14.7: no DIFF row, no over-refusal, and every refusal one of the contract's loud channel-O classes. The model is
non-vacuous: the slice holds a refused row of each class. Paired controls (test-faults compiler): the parse status
read as success (`engine_parse_status_ignored`) and the out-of-int64 refusal raised as a catchable ValueError
(`engine_parse_ovf_as_valueerror`) each turn rows DIFF."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import gate_import
from m3_common import compiler_fault, engine_env, faults_pyths  # noqa: F401 -- fixtures

gate_import("pandas")
gate_import("polars")
HERE = Path(__file__).resolve().parent


def sweep(tmp_path, env_extra):
    out = tmp_path / "sweep.json"
    env = os.environ | dict(**env_extra)
    env["PYTHONPATH"] = str(HERE.parents[2]) + os.pathsep + env.get("PYTHONPATH", "")
    code = "import sys, e9_parse_sweep as S; sys.exit(S.main(sys.argv))"
    r = subprocess.run([sys.executable, "-c", code, str(out), "--tiny"], cwd=HERE, env=env, capture_output=True,
                       text=True, timeout=3000)
    rows = json.loads(out.read_text()) if out.exists() else []
    return r, rows


def test_e9_parse_sweep_tiny_has_no_diff(engine_env, tmp_path):
    r, rows = sweep(tmp_path, {})
    assert r.returncode == 0, r.stderr[-2000:]
    bad = [x for x in rows if x["verdict"] in ("DIFF", "REFUSED_OVER")]
    assert not bad, bad[:5]
    assert sum(x["verdict"] == "EQUAL" for x in rows) > 500
    assert sum(x["verdict"] == "EQUAL_RAISE" for x in rows) > 500
    import e9_parse_sweep as S

    # the compile-refused shapes (a list whose length the loop grows) are keyed compile refusals; every other
    # refusal is the row's channel-O `output-int64-overflow`
    comp = [x for x in rows if x["verdict"] == "REFUSED" and x["shape"] in S.REFUSED_SHAPES]
    assert comp and all(x["engine"]["reason"] == "kernel-not-compilable" for x in comp)
    # each refused shape names its own key (sweep18b A20): a refusal for another reason is not this contract
    keyed = [x for x in comp if x["shape"] in S.REFUSED_KEYS]
    assert {x["shape"] for x in keyed} == set(S.REFUSED_KEYS), sorted({x["shape"] for x in keyed})
    assert all(f"[{S.REFUSED_KEYS[x['shape']]}]" in x["engine"]["msg"] for x in keyed), keyed[:2]
    refused = [x for x in rows if x["verdict"] == "REFUSED" and x["shape"] not in S.REFUSED_SHAPES]
    assert refused and all(x["engine"]["reason"] == "output-int64-overflow" for x in refused)

    got = {x["input"] for x in refused}
    # one refused row per channel-O class: outside int64, the 640-character rule, a divergent code point
    assert "9223372036854775808" in got
    assert "1" * 641 in got
    assert any(any(ord(ch) in S.DIVERGENT for ch in i) for i in got)


def test_e9_parse_sweep_control_status_ignored_is_red(compiler_fault, tmp_path):
    tf = faults_pyths()
    _, rows = sweep(tmp_path, {"PYTHSCRIBE_PYTHS": str(tf), "PYTHSCRIBE_TEST_COMPILER_FAULT": "engine_parse_status_ignored"})
    assert any(x["verdict"] == "DIFF" for x in rows), rows[:5]


def test_e9_parse_sweep_control_ovf_as_valueerror_is_red(compiler_fault, tmp_path):
    tf = faults_pyths()
    _, rows = sweep(tmp_path, {"PYTHSCRIBE_PYTHS": str(tf),
                               "PYTHSCRIBE_TEST_COMPILER_FAULT": "engine_parse_ovf_as_valueerror"})
    # a caught shape returns its sentinel where the contract requires the loud refusal
    assert any(x["verdict"] == "DIFF" and x["shape"] == "int_caught" for x in rows), rows[:5]
