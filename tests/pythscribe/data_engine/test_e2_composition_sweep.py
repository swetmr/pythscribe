"""E2 generated composition sweep (`e2_composition_sweep.py`) through the shipped engine path vs CPython 3.14.7: a
number-to-text kernel formatting an arithmetic / comparison composition is EQUAL (a raise replayed from the kernel)
or a keyed refusal that the default policy ROUTES to CPython's exact result, warned once; never a DIFF, never a
`WasmInternalError`; judged per policy (`default_ok`: CPython's outcome through any route; `strict_ok`: CPython's
outcome or a keyed refusal). Paired control: with the text scope's inclusion list not read
(`engine_inclusion_open`, the pre-fix admission) the row cells of the zero divisor are DIFF again (`f"{row['a'] /
0.0}"` -> `WasmInternalError` where pandas returns `"inf"`), and a comparison-produced `np.bool_` sum is a wrong
value (`'2'` where pandas returns `'1'`)."""
from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from pathlib import Path

from conftest import gate_import
from m3_common import compiler_fault, engine_env, faults_pyths  # noqa: F401 -- fixtures

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from conformance import spawn  # noqa: E402 -- THE capped spawner (anything that grows with input runs capped)

gate_import("pandas")
HERE = Path(__file__).resolve().parent


def sweep(tmp_path, env_extra, args):
    out = tmp_path / "comp.json"
    env = os.environ | dict(**env_extra)
    env["PYTHONPATH"] = str(HERE.parents[2]) + os.pathsep + env.get("PYTHONPATH", "")
    code = "import sys, e2_composition_sweep as S; sys.exit(S.main(sys.argv))"
    rc, _, err = spawn.run_capped([sys.executable, "-c", code, str(out), *args], cwd=str(HERE), env=env,
                                  timeout=3000)
    assert rc == 0, err[-2000:]
    return json.loads(out.read_text())


def test_e2_composition_sweep_has_no_diff_and_every_refusal_is_routed(engine_env, allow_fallback, tmp_path):
    """(`allow_fallback`: the routed cells' default-policy run IS the subject.)"""
    rows = sweep(tmp_path, {}, ["--ops=/,//,%,**,+,*,<,==,-,abs", "--limit=400"])
    judged = [r for r in rows if r["path"] != "row_numeric"]
    diff = [r for r in judged if r["verdict"] == "DIFF"]
    assert not diff, diff[:10]
    # per policy: strict is CPython's outcome or a keyed refusal on every row; the default is CPython's outcome on every
    # row but the D-1 mixed-frame DATA refusal (`row-conversion-not-exact`: the frame's common row dtype, as on main)
    assert all(r["strict_ok"] for r in judged), [r for r in judged if not r["strict_ok"]][:5]
    bad = [r for r in judged if not r["default_ok"] and r.get("reason") != "row-conversion-not-exact"]
    assert not bad, bad[:5]
    assert {r["path"] for r in judged} >= {"row", "row_bool", "row_obj", "map"}
    refused = [r for r in judged if r["verdict"] == "REFUSED"]
    assert refused and all(r["routed"] for r in refused)
    # the fallback warning: exactly once per routed kernel (the first value), never silent
    per = defaultdict(int)
    for r in refused:
        per[(r["path"], r["frame"], r["expr"], r["form"])] += r["warned"]
    assert per and all(n == 1 for n in per.values()), [k for k, n in per.items() if n != 1][:5]
    raises = [r for r in judged if r["verdict"] == "EQUAL_RAISE"]
    assert raises and all(r["replay"] == "engine" for r in raises)
    # the review's witness class is in the sample and refused (routed), on both operand sides
    zero = [r for r in refused if r["path"] == "row" and r["op"] == "/" and ("0.0" in r["expr"] or " 0" in r["expr"])]
    assert zero, "no zero-divisor row cell in the sample"
    assert sum(r["verdict"] == "EQUAL" for r in judged) > 100


def test_e2_composition_sweep_control_np_text_arith_admitted_is_red(compiler_fault, allow_fallback, tmp_path):
    tf = faults_pyths()
    rows = sweep(tmp_path, {"PYTHSCRIBE_PYTHS": str(tf),
                            "PYTHSCRIBE_TEST_COMPILER_FAULT": "engine_inclusion_open"},
                 ["--ops=/,+", "--paths=row,row_bool", "--limit=120"])
    # NumPy's IEEE division admitted: the kernel's outcome is Python's (a replayed `ZeroDivisionError`, or a
    # `WasmInternalError` before E3's replay), not pandas' `inf` / `nan`
    bad = [r for r in rows if r["path"] == "row" and r["verdict"] == "DIFF" and not r["default_ok"]]
    assert bad, rows[:20]
    wrong = [r for r in rows if r["path"] == "row_bool" and r["verdict"] == "DIFF" and not r["default_ok"]]
    assert wrong, [r for r in rows if r["path"] == "row_bool"][:10]
