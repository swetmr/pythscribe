"""#jstmp -- the JS backend's compiler-temporary namespace, through the SHIPPED binary.

Every compiler-generated JS binding name (loop counters / bounds / break flags, unpack / match /
with / except / aug-assign / comparison / optional-chain scratch, import renames, the WASM-cell
alias, the bundler namespaces) is minted by ONE constructor, `js_temps::js_temp`, as
`$<family><suffix>`: `$` is not a Python identifier character, so no user binding can spell one.
Pre-fix, `__ri_0 = 100; for i in range(3): t += __ri_0` printed 3 (CPython 300).

tests/differential/jstmp/jstmp_spots.py drives one CPython-pinned SPOT per registered family
(tests/differential/jstmp/cases.json) through `pyths run`, `pyths compile` + node, `--target
js+wasm` and `pyths bundle`. The in-crate half (the codegen_inline arm, the per-family `cfg(test)`
mutant, the registry and the structural scan) is crates/pyths_codegen_js/src/js_temp_controls.rs.

Paired negative control: the test-faults build's `--test-fault js_temps_in_user_ns` spells every
family back in the user namespace -- every reachable SPOT must then diverge (the harness is RED on
a SPOT that stays green, and on a "mutant" binary that cannot run a non-colliding program).
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

from conftest import REPO, gate
from pythscribe.build import BuildError, find_pyths

HARNESS = REPO / "tests" / "differential" / "jstmp" / "jstmp_spots.py"


def _harness():
    spec = importlib.util.spec_from_file_location("jstmp_spots", HARNESS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _release() -> Path:
    try:
        return find_pyths()
    except BuildError as e:
        gate(False, str(e))
        raise


def _tf_pyths() -> Path:
    cand = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or str(
        REPO / "target" / "test-faults" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    gate(Path(cand).is_file(), f"the test-faults pyths (cargo build --release --bin pyths --features "
                               f"pyths_cli/test-faults --target-dir target/test-faults) is a REQUIRED oracle: {cand}")
    return Path(cand)


def test_jstmp_every_family_spot_is_exact_and_the_user_namespace_mutant_turns_it_red():
    # GREEN here means: every SPOT is CPython-exact on every shipped arm AND, with every family
    # spelled back as `__<family><suffix>`, every reachable SPOT diverged (RED otherwise)
    assert _harness().main(["--pyths", str(_release()), "--mutant", str(_tf_pyths())]) == 0


def test_jstmp_a_mutant_that_cannot_run_is_not_a_control():
    # the release binary has no `--test-fault`: used as the "mutant" it fails every arm, which must
    # NOT count as divergence -- the harness's own probe turns this RED
    assert _harness().main(["--pyths", str(_release()), "--mutant", str(_release())]) == 1


def _report_lines(monkeypatch, capsys, fake):
    h = _harness()
    monkeypatch.setattr(h, "run_arm", fake)
    rc = h.main(["--pyths", "fake-pyths", "--mutant", "fake-mutant", "--report"])
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[jstmp] ")]
    cases = h.json.loads((h.HERE / "cases.json").read_text(encoding="utf-8"))["cases"]
    return rc, set(lines), cases


def test_jstmp_report_names_every_arm_by_its_own_outcome(monkeypatch, capsys):
    # sweep14g (Codex r6 B6/B7): the evidence reads each SPOT and each mutant arm by NAME from
    # `--report`; each named line must carry that arm's own outcome, both ways (runners faked, no binary)
    def all_wrong(pyths, arm, case, work, fault, fault_name="js_temps_in_user_ns"):
        if case["family"] == "probe":
            return (False, "no --test-fault")
        return (True, case["expected"]) if fault else (True, "wrong\n")

    rc, lines, cases = _report_lines(monkeypatch, capsys, all_wrong)
    assert rc == 1
    assert "[jstmp] mutant probe: RED" in lines
    for c in cases:
        for arm in c["arms"]:
            assert f"[jstmp] case {c['family']}[{arm}]: RED" in lines
            if c["reachable"]:
                assert f"[jstmp] mutant {c['family']}[{arm}]: stays green" in lines
    assert "[jstmp] RED" in lines

    def all_right(pyths, arm, case, work, fault, fault_name="js_temps_in_user_ns"):
        if case["family"] == "probe":
            return (True, "3\n")
        return (True, "diverged\n") if fault else (True, case["expected"])

    rc, lines, cases = _report_lines(monkeypatch, capsys, all_right)
    assert rc == 0, lines
    assert "[jstmp] mutant probe: ok" in lines
    for c in cases:
        for arm in c["arms"]:
            assert f"[jstmp] case {c['family']}[{arm}]: ok" in lines
            if c["reachable"]:
                assert f"[jstmp] mutant {c['family']}[{arm}]: diverges" in lines
            else:
                assert f"[jstmp] mutant {c['family']}[{arm}]: diverges" not in lines
    assert "[jstmp] GREEN" in lines
