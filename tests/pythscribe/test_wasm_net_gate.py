"""#493a M0 (plan 1.2, validation V3/V5, NC17): the wasm_net is a REAL gate. This thin driver
runs, as subprocesses of the shipped compiler and runtime, under `PYTHSCRIBE_REQUIRE_ORACLE=1`
(a missing node / oracle / hypothesis is a FAIL, never a skip):

  1. `wasm_net.py`                              -> the two-sided type-exact ratchet is OK
     (every arm of every row as pinned; every RED row tagged; row and call counts pinned).
  2. `wasm_net.py --mutant collapse-return`     -> NC17, ORACLE-side: CPython's value is
     collapsed to the annotated type before comparison. The ratchet MUST exit non-zero (at M0
     the `#493a-M1` rows turn GREEN while still in the baseline = STALE; after M1 they turn
     RED = REGRESSION), and `RED(mutant) Δ RED(clean)` contains the W2/W3-shaped rows.
  3. `--legacy-norm` (the pre-M0 declared-type `norm`): clean and mutant have the SAME red set
     — under the old norm the mutant changes nothing — which is exactly why F1 is load-bearing.
  4. the row-count pin: dropping one corpus row (`WASM_NET_DROP_ROW`) fails the ratchet.
  5. `pbt_cluster_a.py` (Hypothesis, the raw `.wasm` export vs CPython) passes.
  6. `array_net.py --mutant no-marshalling` is caught (the second wiring mutant).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate, gate_node

REPO = Path(__file__).resolve().parents[2]
NET = REPO / "tests" / "differential" / "wasm_net"
ORACLE = os.environ.get("PYTHS_ORACLE_PYTHON", "py -3.14")


# Row ids are `<module>::<function>`; each repr_sinks shape is its own module (the family name is
# not part of the id). The earlier `repr_sinks::<fn>` spelling named no row, so NC17's subset
# assertion could never hold.
W2W3_ROWS = {"ret_int_as_float::ret_int_as_float", "ret_bool_as_int::ret_bool_as_int", "ret_bool_as_float::ret_bool_as_float"}


def _env(**extra: str) -> dict[str, str]:
    from pythscribe.build import find_pyths

    env = os.environ | {"PYTHS_BIN": str(find_pyths()), "PYTHS_ORACLE_PYTHON": ORACLE, **extra}
    return env


def _net(*args: str, report: Path, env_extra: dict | None = None) -> tuple[int, dict, str]:
    scratch = report.parent / (report.stem + "_scratch")
    r = subprocess.run(
        [sys.executable, str(NET / "wasm_net.py"), "--report", str(report), *args],
        cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3000,
        env={**_env(**(env_extra or {})), "WASM_NET_SCRATCH": str(scratch),
             # sweep18: an `--only` run is a deliberate non-verdict run (wasm_net.py refuses it otherwise)
             **({"WASM_NET_NO_VERDICT": "1"} if "--only" in args else {})},
    )
    rep = json.loads(report.read_text(encoding="utf-8")) if report.exists() else {}
    shutil.rmtree(scratch, ignore_errors=True)
    return r.returncode, rep, (r.stdout + r.stderr)[-4000:]



def _red_arms(rep: dict) -> set[tuple[str, str]]:
    """The (row, arm) pairs that are RED. NC17 is judged per ARM, not per row: under the
    collapse-return mutant a W2/W3 row's WASM arms turn GREEN while its (un-collapsing) js arm
    turns RED, so the ROW stays RED in both runs and a row-level delta can never show the flip."""
    return {(r["id"], arm) for r in rep.get("rows", []) for arm, s in r.get("arms", {}).items() if str(s).startswith("RED")}


@pytest.fixture(scope="module", autouse=True)
def _prereqs():
    gate_node()
    gate(shutil.which("node") is not None, "node is required for the js/glue/direct arms")
    probe = subprocess.run([*ORACLE.split(), "--version"], capture_output=True, text=True)
    gate(probe.returncode == 0, f"oracle {ORACLE!r} not runnable")
    try:
        import hypothesis  # noqa: F401
        import wasmtime  # noqa: F401
    except ImportError as e:  # pragma: no cover
        gate(False, f"{e} (hypothesis + wasmtime are [test] deps)")


def test_1_type_exact_ratchet_is_ok(tmp_path):
    rc, rep, tail = _net(report=tmp_path / "clean.json")
    assert rc == 0, f"ratchet not OK:\n{tail}"
    assert "ratchet OK" in tail
    assert rep["red_rows"], "the baseline pins known-RED rows at M0 (the class is live); an empty set means the net ran on nothing"


def test_2_collapse_return_mutant_is_caught(tmp_path):
    rc_c, clean, _ = _net(report=tmp_path / "clean.json")
    assert rc_c == 0
    rc_m, mut, tail = _net("--mutant", "collapse-return", report=tmp_path / "mutant.json")
    assert rc_m != 0, f"NC17: the oracle-side collapse must fail the ratchet (STALE at M0, REGRESSION after M1):\n{tail}"
    delta = {rid for rid, _ in _red_arms(clean) ^ _red_arms(mut)}
    assert W2W3_ROWS <= delta, f"NC17: the W2/W3-shaped rows must flip under the mutant; delta={sorted(delta)[:20]}"


def test_3_legacy_norm_cannot_see_the_class(tmp_path):
    # the harness lever: under the pre-M0 declared-type norm the mutant changes NOTHING
    _, clean, _ = _net("--legacy-norm", "--only", "repr_sinks", report=tmp_path / "legacy_clean.json")
    _, mut, _ = _net("--legacy-norm", "--only", "repr_sinks", "--mutant", "collapse-return", report=tmp_path / "legacy_mutant.json")
    # judged on the W2/W3 rows: the legacy norm DOES tag an int under `-> bool` (ret_int_as_bool
    # flips per arm), so a whole-report equality would be false; the claim is about this class
    legacy_delta = {rid for rid, _ in _red_arms(clean) ^ _red_arms(mut)}
    assert not (W2W3_ROWS & legacy_delta), f"the legacy norm must be blind to the collapse (that is why F1 is load-bearing): {sorted(W2W3_ROWS & legacy_delta)}"
    # and the type-exact norm is NOT blind on the same family
    _, tclean, _ = _net("--only", "repr_sinks", report=tmp_path / "te_clean.json")
    _, tmut, _ = _net("--only", "repr_sinks", "--mutant", "collapse-return", report=tmp_path / "te_mutant.json")
    assert _red_arms(tclean) != _red_arms(tmut)
    assert W2W3_ROWS <= {rid for rid, _ in _red_arms(tclean) ^ _red_arms(tmut)}


def test_4_row_count_pin(tmp_path):
    rc, _, tail = _net(report=tmp_path / "drop.json", env_extra={"WASM_NET_DROP_ROW": "binop_int_int::op_add"})
    assert rc != 0 and ("SHRINK" in tail or "ROW COUNT" in tail or "CALL COUNT" in tail), tail


def test_5_pbt_cluster_a_passes():
    r = subprocess.run([*ORACLE.split(), str(NET / "pbt_cluster_a.py")], cwd=str(REPO), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=2400, env={**_env(), "HYPOTHESIS_MAX": os.environ.get("HYPOTHESIS_MAX", "20")})
    assert r.returncode == 0, (r.stdout + r.stderr)[-4000:]


def test_6_array_net_no_marshalling_mutant_is_caught(tmp_path):
    try:
        import numpy  # noqa: F401
    except ImportError:
        gate(False, "numpy is required for array_net")
    r = subprocess.run([sys.executable, str(NET / "array_net.py"), "--mutant", "no-marshalling"], cwd=str(REPO),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2400,
                       env={**_env(), "WASM_NET_SCRATCH": str(tmp_path / "arr")})
    assert r.returncode == 0, "array_net must CATCH the no-marshalling mutant (exit 0 = caught):\n" + (r.stdout + r.stderr)[-3000:]
    assert "MUTANT no-marshalling" in r.stdout
