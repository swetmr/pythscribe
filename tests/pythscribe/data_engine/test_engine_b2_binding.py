"""Spine ML L.2 / V-L2: the shipping binding of `C2TypeRepr.preservationB2` runs in the pip gate, and its controls.

`verification/engine_b2_shipped_binding.py` replays every `#guard observeRef` / `#guard shippedMeta` pin of
C2TypeRepr.lean through the SHIPPED `engine=wasm` (the release pyths) and live pandas 3.0.x `engine="python"`.
  * the gate: GREEN on the ship build, and BOTH false worlds RED at their witness pins in the same run
    (`nan_to_null` = `nanToNull_stub_fails`; `per_chunk_null_count` = `perChunkInt64_stub_fails`, via
    `last_batch_meta`);
  * control (pin count): a copy of the Lean file with one pin dropped is RED;
  * control (live comparison): a copy with one pin FALSIFIED (the numpy NaN observed as `onone`, the stub's own
    observation) is RED on both the engine leg and the pandas leg.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from conftest import gate, gate_import
from m3_common import release_pyths

pd = gate_import("pandas")

REPO = Path(__file__).resolve().parents[3]
HARNESS = REPO / "verification" / "engine_b2_shipped_binding.py"
LEAN = REPO / "verification" / "C2TypeRepr.lean"
NAN_PIN = ("#guard observeRef (.npFloat64 [0x3ff8000000000000, 0x7ff8000000000000]) .seriesMap 1 = "
           "some (.ofloat 0x7ff8000000000000)")


def _run(tmp_path, *args):
    p = release_pyths()
    gate(p is not None, "a release `pyths` (target/release) is required for the engine binding")
    gate(pd.__version__.startswith("3.0."), f"the B2 binding is pinned on pandas 3.0.x (have {pd.__version__})")
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHSCRIBE_TEST_FAULT", "PYTHSCRIBE_TEST_COMPILER_FAULT", "PYTHSCRIBE_NO_JIT")}
    env.update(PYTHSCRIBE_PYTHS=str(p), PYTHSCRIBE_CACHE=str(tmp_path / "cache"),
               PYTHONPATH=os.pathsep.join([str(REPO)] + [x for x in [env.get("PYTHONPATH")] if x]))
    r = subprocess.run([sys.executable, str(HARNESS), "--pyths", str(p), *args], cwd=REPO, env=env,
                       capture_output=True, text=True, timeout=1800)
    return r.returncode, r.stdout + r.stderr


def test_v_l2_b2_binding_green_and_both_false_worlds_red(tmp_path, allow_fallback):  # the compile_always_refuses world falls back by design
    rc, out = _run(tmp_path)
    assert rc == 0, out
    assert "shipped world: GREEN" in out, out
    assert "false world nan_to_null: RED as required" in out, out
    assert "false world per_chunk_null_count: RED as required" in out, out
    assert "false world compile_always_refuses: RED as required" in out, out
    assert "admission (theorem domain == shipped admission): GREEN" in out, out
    assert "21 observeRef pins, 6 shippedMeta pins" in out, out


def test_v_l2_b2_binding_dropped_pin_is_red(tmp_path):
    src = LEAN.read_text(encoding="utf-8")
    assert src.count(NAN_PIN) == 1
    lean = tmp_path / "C2TypeRepr.lean"
    lean.write_text(src.replace(NAN_PIN + "\n", ""), encoding="utf-8")
    rc, out = _run(tmp_path, "--lean", str(lean), "--no-false-worlds")
    assert rc == 1 and "RED pin count: 20" in out, out


def test_v_l2_b2_binding_falsified_pin_is_red_on_both_legs(tmp_path):
    src = LEAN.read_text(encoding="utf-8")
    lean = tmp_path / "C2TypeRepr.lean"
    lean.write_text(src.replace(NAN_PIN, NAN_PIN.replace("some (.ofloat 0x7ff8000000000000)", "some .onone")),
                    encoding="utf-8")
    rc, out = _run(tmp_path, "--lean", str(lean), "--no-false-worlds")
    assert rc == 1, out
    assert "RED[S] #guard observeRef (.npFloat64 [0x3ff8000000000000, 0x7ff8000000000000]) .seriesMap 1 = some .onone" in out, out
    assert "RED[P] #guard observeRef (.npFloat64 [0x3ff8000000000000, 0x7ff8000000000000]) .seriesMap 1 = some .onone" in out, out


# ------------------------------------------------------------------------------- round 2 (Codex D2b r1)
def _harness():
    import importlib.util

    spec = importlib.util.spec_from_file_location("_engine_b2_binding", HARNESS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _engine_env(monkeypatch, tmp_path):
    p = release_pyths()
    gate(p is not None, "a release `pyths` (target/release) is required for the engine binding")
    gate(pd.__version__.startswith("3.0."), f"the B2 binding is pinned on pandas 3.0.x (have {pd.__version__})")
    for k in ("PYTHSCRIBE_TEST_FAULT", "PYTHSCRIBE_TEST_COMPILER_FAULT", "PYTHSCRIBE_NO_JIT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(p))
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(tmp_path / "cache"))
    import numpy as np

    return _harness(), np


def test_r2_b1_theorem_domain_equals_the_shipped_admission(monkeypatch, tmp_path):
    """Codex D2b r1 B1: `.objFloatNone [none]` under Series.map is REFUSED by the pip reader (`object-dtype`), so it
    is outside `cellAdmitted`; every excluded reachable cell is refused with its pinned reason, and the sweep finds
    refused iff excluded. Paired control: the round-1 `cellAdmitted` (every object column admitted on map/apply)
    is RED on the pins AND the sweep."""
    B, np = _engine_env(monkeypatch, tmp_path)
    admits = []
    B.lean_pins(B.LEAN, admits)
    assert len(admits) == B.EXPECTED_ADMIT_PINS
    codex = next(a for a in admits if a["src"] == ("objFloatNone", (None,)) and a["entry"] == "seriesMap")
    assert not codex["admitted"] and codex["reason"] == "object-dtype"
    red, n = B.admission_world(pd, np, admits)
    assert red == [] and n > 100, red
    real = B.cell_admitted
    monkeypatch.setattr(B, "cell_admitted", lambda src, e: True if src[0] == "objFloatNone" and e in
                        ("seriesMap", "applyObject") else real(src, e))  # the round-1 domain
    red, _ = B.admission_world(pd, np, admits)
    assert any(codex["text"] in r for r in red) and any(r.startswith("RED[A] sweep objFloatNone") for r in red), red


def test_r2_b2_a_fallback_never_satisfies_a_pin(monkeypatch, tmp_path, allow_fallback):
    """Codex D2b r1 B2: under a forced compile refusal (E3 falls back to pandas) EVERY pin is RED on the did-not-run
    check -- the exception pins too, whose pandas fallback raises the expected TypeError."""
    B, np = _engine_env(monkeypatch, tmp_path)
    pins, metas = B.lean_pins()
    exc = [p for p in pins if B.expected(p["obs"], "kind")[0] == "exc"]
    assert len(exc) >= 5
    assert B.run_world(pd, np, pins, metas, None) == []
    reds = B.run_world(pd, np, pins, metas, "compile_always_refuses")
    for p in pins:
        assert any(p["text"] in r and "did not run" in r for r in reds), p["text"]


def test_r2_required_oracle_never_skips_the_false_worlds(tmp_path, monkeypatch):
    """Sibling of Codex D2a r1 B2 in this binding: under PYTHSCRIBE_REQUIRE_ORACLE=1, `--no-false-worlds` is RED
    and a missing release compiler is RED (exit 1), never a skip."""
    monkeypatch.setenv("PYTHSCRIBE_REQUIRE_ORACLE", "1")
    rc, out = _run(tmp_path, "--no-false-worlds")
    assert rc == 1 and "RED --no-false-worlds under PYTHSCRIBE_REQUIRE_ORACLE=1" in out, out
    B = _harness()
    assert B.main(["--pyths", str(tmp_path / "no-such-pyths")]) == 1
