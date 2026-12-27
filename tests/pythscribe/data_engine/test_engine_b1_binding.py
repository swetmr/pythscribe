"""Spine ML L.1 (validation V-L1): `verification/engine_b1_shipped_binding.py` -- the Lean B1 fold
(`JsWasmMirror.batchIntOut_B1`) bound to the SHIPPED data engine -- runs here, inside the pip suite, so
`scripts/pip_suite_gate.sh` (the ONE authority `release.sh` Phase 6 and ci.yml share) gates it through its
`pip-suite-pytest` row; its paired negative controls are the tests below it.

* the gate: every `#guard batchIntOut` pin of `verification/JsWasmMirror.lean` (count pinned) and the seeded
  V-A2-8 batches give model == the real `pyths` engine kernel (Series.map / DataFrame.apply(axis=1), engine=wasm)
  == CPython, each call crossing the batch entry exactly once; run as a subprocess under the ONE capped spawner;
* false world: the `engine_ovf_ignore` compiler fault (the batch entry skips its row-boundary `__ovf` read;
  test-faults `pyths`) turns every refused pin RED -- W2/W3/W5 by name -- with exactly the wrapped values;
* pin-dropped / pin-edited: a copy of the Lean source with one pin removed is RED on the count, and one with a
  pin's outcome edited is RED on the model check (the reader is not vacuous).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE.parent.parent))
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from conftest import gate  # noqa: E402 -- under PYTHSCRIBE_REQUIRE_ORACLE=1 a missing prerequisite FAILS
from conformance import spawn  # noqa: E402

BINDING = ROOT / "verification" / "engine_b1_shipped_binding.py"


def _binding():
    spec = importlib.util.spec_from_file_location("_engine_b1_binding", BINDING)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_v_l1_engine_b1_shipped_binding_is_green(allow_fallback):
    """(`allow_fallback`: the text reach rows routed at admission fall back by design: their default result is the
    subject.)"""
    B = _binding()
    gate(not B.prerequisites(), f"engine B1 binding prerequisites: {B.prerequisites()}")
    gate(B.faults_pyths() is not None, "the test-faults pyths (PYTHSCRIBE_PYTHS_TEST_FAULTS) is absent")
    rc, out, err = spawn.run_capped([sys.executable, str(BINDING)], cwd=str(ROOT), timeout=600)
    assert rc == 0, f"rc={rc}\n--- stdout\n{out}\n--- stderr\n{err}"
    last = out.strip().splitlines()[-1]
    assert last.startswith("ENGINE-B1-BINDING: GREEN") and "every control RED" in last, out


def test_v_l1_control_ovf_ignore_false_world_is_red():
    B = _binding()
    gate(not B.prerequisites(), f"engine B1 binding prerequisites: {B.prerequisites()}")
    tf = B.faults_pyths()
    gate(tf is not None, "the test-faults pyths (PYTHSCRIBE_PYTHS_TEST_FAULTS) is absent")
    pins, probs = B.pin_problems(B.LEAN.read_text(encoding="utf-8"))
    assert probs == [], probs
    refused = [dict(p) for p in pins if p["want"][0] == "refused"]
    assert {p["name"] for p in refused} >= set(B.FALSE_WORLD_REQUIRED)
    work = new_jit_cache("b1")
    res = B.run_world(refused, work, "ovf_ignore", str(tf), "engine_ovf_ignore")
    for r in res:  # every refused pin comes back as the wrap-on-store column: the gate above goes RED under it
        assert r["ship"] != r["want"], r["text"]
        assert r["ship"] == ("ok", [B.wrap_i64(B.eval_py(r["e"], env)) for env in r["rows"]]), (r["text"], r["ship"])
    assert B.selftests(pins, tf, work / "s") == []  # the in-run controls (false world, pin-dropped, trace) all RED


def test_v_l1_pin_reader_reads_every_pin_and_dropped_or_edited_pins_are_red():
    B = _binding()
    src = B.LEAN.read_text(encoding="utf-8")
    pins, probs = B.pin_problems(src)
    assert len(pins) == B.EXPECTED_PINS and probs == [], probs
    assert {p["name"] for p in pins} >= {"W1", "W2", "W3", "W4", "W5", "W6", "W7"}
    lines = src.splitlines()
    k = next(i for i, ln in enumerate(lines) if B._PIN.match(ln))
    _, probs = B.pin_problems("\n".join(lines[:k] + lines[k + 1:]))
    assert any(p.startswith("pin count") for p in probs), probs
    w2 = next(i for i, ln in enumerate(lines) if B._PIN.match(ln) and ln.endswith("= .refused 1"))
    edited = lines[:w2] + [lines[w2].replace("= .refused 1", "= .refused 0")] + lines[w2 + 1:]
    _, probs = B.pin_problems("\n".join(edited))
    assert any("the transliterated model gives" in p for p in probs), probs


# ------------------------------------------------------------------------------- round 2 (Codex D2a r1)
def test_r2_b1_literal_only_intermediate_excursions_are_refused_by_the_reference():
    """Codex D2a r1 B1: `((9223372036854775807+1)-9223372036854775807)+x` at x=0 must be `refused 0`; each
    literal-only sibling (sub, mul, neg) too. The reference evaluates the kernel's OWN source with every constant
    and intermediate checked. Paired controls: the round-1 operand-only oracle and a final-value-only oracle both
    call these pins `ok` (RED against the Lean literal)."""
    B = _binding()
    gate(not B.prerequisites(), f"engine B1 binding prerequisites: {B.prerequisites()}")
    pins, probs = B.pin_problems(B.LEAN.read_text(encoding="utf-8"))
    assert probs == [], probs
    lit = [dict(p) for p in pins if p["name"].startswith("L") and p["want"] == ("refused", 0)]
    assert len(lit) >= B.LITERAL_REQUIRED and {p["litOps"] for p in lit} >= {"add+sub", "mul+sub", "add+neg"}
    codex = ("add", ("sub", ("add", ("lit", B.I64_MAX), ("lit", 1)), ("lit", B.I64_MAX)), ("var", "x"))
    assert any(p["e"] == codex for p in lit), "the Codex witness is not a Lean pin"
    mod = B.kernel_module(lit, new_jit_cache("b1lit"), "lit")
    for c in lit:
        fn = getattr(mod, c["fn"])
        assert B.cpython_leg(c, fn) == ("refused", 0), c["text"]
        assert B.cpython_leg(c, fn, "operand-only")[0] == "ok", c["text"]  # the round-1 oracle: RED on the pin
        assert B.cpython_leg(c, fn, "final-only")[0] == "ok", c["text"]


def test_r2_b2_required_oracle_never_skips_the_false_world(monkeypatch, capsys, allow_fallback):
    """Codex D2a r1 B2: under PYTHSCRIBE_REQUIRE_ORACLE=1, `--no-selftest` or a missing test-faults compiler makes
    the binding RED (exit 1), never GREEN."""
    B = _binding()
    gate(not B.prerequisites(), f"engine B1 binding prerequisites: {B.prerequisites()}")
    monkeypatch.setenv("PYTHSCRIBE_REQUIRE_ORACLE", "1")
    monkeypatch.setattr(B, "faults_pyths", lambda: None)
    assert B.main([]) == 1
    out = capsys.readouterr().out
    assert "ENGINE-B1-BINDING: RED" in out and "the false-world self-test is mandatory" in out, out
    monkeypatch.setattr(B, "run_world", lambda cases, *a, **k: [{**c, "ship": c["want"], "py": c["want"]} for c in cases])
    monkeypatch.setattr(B, "faults_pyths", lambda: Path(__file__))  # present: only --no-selftest is under test
    assert B.main(["--no-selftest"]) == 1
    out = capsys.readouterr().out
    assert "ENGINE-B1-BINDING: RED" in out and "--no-selftest under PYTHSCRIBE_REQUIRE_ORACLE=1" in out, out
    monkeypatch.delenv("PYTHSCRIBE_REQUIRE_ORACLE")
    assert B.main(["--no-selftest"]) == 0  # the debug run outside the required gate stays available
