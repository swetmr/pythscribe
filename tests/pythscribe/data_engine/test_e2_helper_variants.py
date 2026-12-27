"""The helper-variant sweep (`e2_helpers.py`) through the SHIPPED compiler: every candidate composition of the text
scope's inclusion list for a set of operations, reached inline and through a helper's parameter, local, result, a nested
helper, a defaulted parameter and a keyword argument, gives pandas' outcome bit-exactly under the default policy
and pandas' outcome or a keyed refusal under `fallback="raise"`. The helpers are plain module-level defs (the only
helper the engine compiles into a kernel's unit); the one decorated helper is refused (`kernel-not-compilable`).

Paired control (test-faults compiler): `engine_provenance_call_boundary_dropped` stops the row module's provenance at
every call (round 3's helpers, seen with Python scalars) -> helper variants of unestablished NumPy keys compile and
differ from pandas."""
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
LIST = "committed"  # the candidates, established as the committed `engine_inclusion.rs` lists them
# the review's class (`np.bool_` arithmetic), E5's (`math.floor`, `**`), a comparison, the text forms
OPS = "+,-,**,math.floor,<,format"


def run_sweep(tmp_path, env_extra):
    out = tmp_path / "helpers.json"
    env = os.environ | dict(**env_extra)
    env["PYTHONPATH"] = str(HERE.parents[2]) + os.pathsep + env.get("PYTHONPATH", "")
    code = "import sys, e2_helpers as S; sys.exit(S.main(sys.argv))"
    rc, so, err = spawn.run_capped([sys.executable, "-c", code, "sweep", str(out), f"--list={LIST}", f"--ops={OPS}"],
                                   cwd=str(HERE), env=env, timeout=3000)
    assert out.is_file(), err[-2000:]
    return rc, json.loads(out.read_text())


def test_e2_helper_variants_give_pandas_outcome(engine_env, allow_fallback, tmp_path):
    rc, units = run_sweep(tmp_path, {})
    bad = [u for u in units if u["default_differ"] or u["strict_differ"]]
    assert not bad, [(u["op"], u["key"], u["variant"], u["witness"]) for u in bad[:5]]
    assert rc == 0
    # anti-vacuity: every variant ran, helper variants compiled for established keys and refused unestablished NumPy ones
    variants = {u["variant"] for u in units}
    assert variants == {"inline", "param", "local", "return", "nested", "default", "keyword", "decorated"}
    # a decorated helper is never compiled into the unit (a decorator can change what the name means): every row of
    # the one decorated unit is the keyed refusal under "raise", and pandas' outcome by default
    deco = [u for u in units if u["variant"] == "decorated"]
    assert len(deco) == 1 and deco[0]["rows"] > 0, deco
    assert [s for s in deco[0]["strict"] if not s.startswith("refused")] == [], deco[0]
    assert deco[0]["reason"] == "kernel-not-compilable", deco[0]
    compiled = [u for u in units if u["variant"] in ("param", "return", "nested") and "value" in u["strict"]]
    assert compiled and all(u["established"] for u in compiled if "np." in u["key"])
    refused_np = [u for u in units if u["variant"] == "param" and not u["established"] and "np." in u["key"]
                  and u["strict"] == ["refused-compile"]]
    assert len(refused_np) >= 10


def test_e2_helper_variants_control_boundary_dropped_is_red(compiler_fault, allow_fallback, tmp_path):
    tf = faults_pyths()
    rc, units = run_sweep(tmp_path, {"PYTHSCRIBE_PYTHS": str(tf),
                                     "PYTHSCRIBE_TEST_COMPILER_FAULT": "engine_provenance_call_boundary_dropped"})
    assert rc == 1
    bad = {(u["op"], u["key"], u["variant"]) for u in units if u["default_differ"] or u["strict_differ"]}
    # the review's witness class through a helper parameter: `np.bool_ + np.bool_` computed as Python ints
    assert ("+", "np.bool_,np.bool_", "param") in bad, sorted(bad)[:10]
    assert all(v != "inline" for _, _, v in bad), "the control only drops the call boundary"
