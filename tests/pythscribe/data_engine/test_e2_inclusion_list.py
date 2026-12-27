"""The engine's text-scope INCLUSION list (`engine_inclusion.rs`) through the SHIPPED compiler: every composition a
kernel that builds text may contain is admitted only where its result is established equal to pandas' on every edge
value (`e2_inclusion.py`: (A) the engine vs CPython on the Python scalars, re-run on every admitted Python key; (B)
CPython on the NumPy scalars vs the Python scalars, re-derived; every probe whose operands may be NumPy scalars that
the compiler admits has all its keys established).

Paired controls (test-faults compiler): `engine_inclusion_unchecked_entry` plants the `+` entries with an `np.bool_`
operand (NumPy's `logical_or`, where CPython's `bool + bool` is an int) -> the probes over comparison results are
admitted with unestablished keys; `engine_inclusion_open` reads no list -> admitted Python keys fail (A) (the int64
lane refuses where CPython grows); `engine_inclusion_restored_entry` restores the `%` and `math.atan2` entries
with a float operand -> each `%` entry fails (A) on Windows and holds on Linux (the UCRT's `fmod` keeps a signalling
NaN, returns the second of two NaNs and gives `+inf % y` the dividend's sign; glibc and the engine do not), while the
restored `math.atan2` float entry is established on every host (the UCRT's `atan2` quietens a signalling NaN and
returns the second of two NaNs, as glibc and the engine): a positive row, which also fails if the entry is not
restored. Every host is judged by its own CPython: measured on this host, recorded for the other
(`host_outcomes.py`)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from conftest import gate_import
from m3_common import compiler_fault, engine_env, faults_pyths  # noqa: F401 -- fixtures

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from conformance import spawn  # noqa: E402 -- THE capped spawner

gate_import("pandas")
HERE = Path(__file__).resolve().parent


def run_gate(tmp_path, env_extra):
    out = tmp_path / "incl.json"
    env = os.environ | dict(**env_extra)
    env["PYTHONPATH"] = str(HERE.parents[2]) + os.pathsep + env.get("PYTHONPATH", "")
    code = "import sys, e2_inclusion as S; sys.exit(S.main(sys.argv))"
    rc, so, err = spawn.run_capped([sys.executable, "-c", code, "gate", str(out)], cwd=str(HERE), env=env,
                                   timeout=3000)
    assert out.is_file(), err[-2000:]
    return rc, json.loads(out.read_text())


def test_e2_inclusion_list_every_admitted_entry_is_established(engine_env, tmp_path):
    rc, d = run_gate(tmp_path, {})
    assert d["violations"] == [], d["violations"][:10]
    assert rc == 0
    # anti-vacuity: the probes ran and the list admits the core (float arithmetic, comparisons, conversions)
    assert d["python_keys"] >= 180 and d["k2_probes"] >= 390 and d["b_variants"] >= 390
    assert 130 <= d["admitted_python_keys"] < d["python_keys"]
    # every key is judged on both hosts (`%` of a float is exact on Linux, not on Windows: not admitted)
    assert d["hosts"] == ["linux-x86_64", "windows-x86_64"]
    assert d["b_fail"] >= 100  # NumPy's `/ // % **`, int64 wrap, `np.bool_` arithmetic, `repr` are not established


def test_e2_inclusion_list_control_planted_entry_is_red(compiler_fault, tmp_path):
    tf = faults_pyths()
    rc, d = run_gate(tmp_path, {"PYTHSCRIBE_PYTHS": str(tf),
                                "PYTHSCRIBE_TEST_COMPILER_FAULT": "engine_inclusion_unchecked_entry"})
    assert rc == 1
    bad = [v for v in d["violations"] if v["op"] == "+" and any("np.bool_" in k for k in v.get("keys", []))]
    assert bad, d["violations"][:5]


def test_e2_inclusion_list_control_restored_entry_is_red(compiler_fault, tmp_path):
    tf = faults_pyths()
    rc, d = run_gate(tmp_path, {"PYTHSCRIBE_PYTHS": str(tf),
                                "PYTHSCRIBE_TEST_COMPILER_FAULT": "engine_inclusion_restored_entry"})
    assert rc == 1
    failing = {(v["op"], v["key"]): v for v in d["violations"] if v["kind"] == "admitted, (A) fails"}
    for key in [("%", "float,float"), ("%", "float,int"), ("%", "int,float")]:
        assert key in failing, (key, sorted(failing))
        assert failing[key]["by_host"] == {"linux-x86_64": "ok", "windows-x86_64": "fail"}, failing[key]
    # the restored `math.atan2` float entry is admitted (the fault restored it) and established on every host
    assert ("math.atan2", "float,float") not in failing, failing.get(("math.atan2", "float,float"))
    assert "math.atan2 float,float" in d["established_keys"], d["established_keys"]


def test_e2_inclusion_list_control_list_not_read_is_red(compiler_fault, tmp_path):
    tf = faults_pyths()
    rc, d = run_gate(tmp_path, {"PYTHSCRIBE_PYTHS": str(tf), "PYTHSCRIBE_TEST_COMPILER_FAULT": "engine_inclusion_open"})
    assert rc == 1
    kinds = {v["kind"] for v in d["violations"]}
    assert "admitted, (A) fails" in kinds and "K2 probe admitted with an unestablished key" in kinds, kinds
    failing = {(v["op"], v["key"]) for v in d["violations"] if v["kind"] == "admitted, (A) fails"}
    assert ("+", "int,int") in failing  # the review's `int(row['a']) + 2` class: the int64 lane refuses


def test_e2_inclusion_judge_is_bit_exact_control_round3_judge_is_red():
    """The derivation's judge is the shared bit-exact one (`engine_math_sweep.bits`): a NaN's sign and payload count
    on every cell except the documented two-NaN cells (`engine_host_divergences.json`, `test_e2_two_nan_rule.py`).
    The paired control plants the NaN-blind judge (any two NaNs equal): it accepts a ONE-NaN cell whose result has
    the other sign, the shipped judge does not. The NumPy-float `+` / `*` keys, whose NaN differs from CPython's on
    this host only when both operands are NaN, are established with those cells documented."""
    import math
    import struct

    import numpy as np

    import e2_inclusion as S
    from engine_math_sweep import bits, this_host

    nan = math.nan
    pay = S.PAYLOAD_NANS
    assert not S._same_value(nan, -nan) and not S._same_value(pay[0], nan) and not S._same_value(pay[1], -nan)
    assert S._same_value(pay[0], struct.unpack("<d", struct.pack("<d", pay[0]))[0])
    # the catalogue carries the payload NaNs; the sweeps' shared judge reads the same bits
    from engine_math_sweep import same_outcome

    assert all(any(bits(v) == bits(p) for v in S.FLOATS) for p in pay)
    assert not same_outcome(("ok", "float", nan), ("ok", "float", -nan))
    assert not same_outcome(("ok", "float", pay[0]), ("ok", "float", nan))
    assert same_outcome(("ok", "float", pay[1]), ("ok", "float", pay[1]))
    # a one-NaN cell with the other sign: RED under the shipped judge, accepted by the planted NaN-blind one
    host = this_host()
    cell = ("+", [nan, 1.0], [("cpython", ("ok", nan)), ("numpy", ("ok", np.float64(-nan)))])
    exact = lambda x, y: S._same_value(x[1], y[1])  # noqa: E731 -- (B)'s value judge
    assert S.judge_cell(*cell, host, exact=exact)[0] is False
    S._LEGACY_NAN_JUDGE[0] = True
    try:
        assert S.judge_cell(*cell, host, exact=exact)[0] is True
    finally:
        S._LEGACY_NAN_JUDGE[0] = False
    keys = [("+", "np.float64,np.float64", "float"), ("+", "float,np.float64", "float"),
            ("+", "np.float64,float", "float"), ("*", "np.float64,np.float64", "float")]
    # measured on this host: CPython's and NumPy's propagated NaN for each key's NaN pairs
    nans = [v for v in S.FLOATS if v != v]
    differs = {k: any(bits(S._apply(k[0], [a, b])) != bits(S._apply(k[0], [np.float64(a) if "np." in k[1].split(",")[0]
                                                                        else a,
                                                                        np.float64(b) if "np." in k[1].split(",")[1]
                                                                        else b]))
                      for a in nans for b in nans) for k in keys}
    for k in keys:
        for h in S.hosts():
            assert S.check_b(*k, h)[0], (k, h)
        if differs[k]:
            assert S.B_STATS[(k[0], k[1], host)]["documented"] == len(nans) ** 2, k
