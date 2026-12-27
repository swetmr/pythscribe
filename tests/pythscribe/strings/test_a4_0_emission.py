"""V-A4-15 -- identical emission for modules with no string (spec 22-10-26-lib-a4-string-subset, plan A4-0 task 0.3;
R-A4-55): the numeric corpus compiled by head yields the SAME complete per-module emission record (compile status,
every emitted file -- `.js` / `.wasm` / `.glue.js` -- and the admitted functions) as the base compiler's, over a corpus
whose membership the golden pins before any compilation (codex r1 B1-B3)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _a4legs as L  # noqa: E402
import a4_identical_emission as E  # noqa: E402
from conftest import gate  # noqa: E402


def _prereq():
    gate(L.pyths_bin() is not None, "V-A4-15: the `pyths` compiler (PYTHSCRIBE_PYTHS / target/release/pyths)")


@pytest.fixture(scope="module")
def cache():
    return {}


@pytest.fixture(scope="module")
def green(cache, tmp_path_factory):
    _prereq()
    return E.run(work=tmp_path_factory.mktemp("a4e"), cache=cache)


def test_v_a4_15_numeric_corpus_emission_is_identical_to_base(green):
    problems, pending, stats = green
    print("[a4-emission]", stats)
    assert not pending and not problems, (pending, problems[:20])
    assert stats["modules_compared"] == stats["modules_identical"] == stats["modules_base"] \
        == stats["modules_pinned"] == stats["modules_compiled_head"] >= 150
    assert stats["modules_with_wasm"] >= 100


def test_v_a4_15_golden_is_one_complete_record_per_module():
    """Every pinned module carries the compile status and the hash of every emitted file; a WASM module's record
    names its `.js` body as well as the `.wasm` and the `.glue.js` (B2), and no record is a `failed` one (B1)."""
    g = E.load_golden()
    assert E.golden_problems(g) == []
    mods = g["modules"]
    assert all(r["outcome"] in ("compiled", "refused") for r in mods.values())
    assert all(".js" in r["files"] for r in mods.values() if r["outcome"] == "compiled")
    assert all({".js", ".wasm", ".glue.js"} <= set(r["files"]) for r in mods.values() if r["admitted"])
    assert g["excluded"] and not set(g["excluded"]) & set(mods)


def test_v_a4_15_always_emit_str_mutant_is_red(green, cache, tmp_path):
    assert not green[0]
    problems, _, stats = E.run(mutant="always-emit-str", work=tmp_path, cache=cache)
    # A4-R: the codegen's `always_emit_str` fault (the test-faults pyths) adds `__strFinish` to every module; the
    # glue of a WASM module takes the strict codec too. Every module that HAS a .wasm goes RED on `files[.wasm]`
    # (the plant reaches each), and nothing else does
    gate(L.tf_pyths_bin() is not None, "V-A4-15: the test-faults pyths (PYTHSCRIBE_PYTHS_TEST_FAULTS)")
    reds = [p for p in problems if "emission differs from base in [" in p and "'files[.wasm]'" in p]
    assert len(reds) == stats["modules_with_wasm"] == len(problems), problems[:5]


def test_v_a4_15_perturbed_js_body_is_red(green, cache, tmp_path):
    """B2: a `.js` body that changed while its `.wasm` and `.glue.js` did not is RED, on that module alone."""
    assert not green[0]
    problems, _, _ = E.run(mutant="perturb-js", work=tmp_path, cache=cache)
    mid = E.plant_target(E.load_golden()["modules"], wasm=True)
    assert problems == [f"{mid}: emission differs from base in ['files[.js]'] (R-A4-55: identical emission)"], problems


def test_v_a4_15_crashed_compile_is_red(green, cache, tmp_path):
    """B1: a compile that exits non-zero having emitted nothing is RED on its compile status -- on the module whose
    old golden held `-` for both sidecars (no WASM), where the hash comparison alone could not tell."""
    assert not green[0]
    problems, _, _ = E.run(mutant="crash-module", work=tmp_path, cache=cache)
    mid = E.plant_target(E.load_golden()["modules"], wasm=False)
    assert any(p.startswith(f"{mid}: compile status on head: rc=101, outcome failed") for p in problems), problems
    assert all(p.startswith(f"{mid}: ") for p in problems), problems


def test_v_a4_15_status_is_red_even_when_both_sides_crash():
    """B1 in live-base mode: the same crash on base and head compares equal, and is still RED on each side."""
    pinned = {"m": {"outcome": "compiled"}}
    crash = {"m": E.record_of("x", {"rc": 101, "log": "panicked", "files": {}})}
    probs = []
    E.compare(crash, crash, probs, {})
    assert not [p for p in probs if "differs" in p]
    assert len(E.status_problems(crash, pinned, "base")) == len(E.status_problems(crash, pinned, "head")) == 1


@pytest.mark.parametrize("live", [False, True], ids=["golden-mode", "live-base-mode"])
@pytest.mark.parametrize("mutant,reason", [
    ("drop-pinned", f"MEMBERSHIP: pinned module {E.DROP_ID} is absent from the corpus"),
])
def test_v_a4_15_membership_is_enforced_before_any_compilation(monkeypatch, tmp_path, live, mutant, reason):
    """B3: the golden's pinned module set is enforced in BOTH modes, before either compiler runs."""
    _prereq()
    monkeypatch.delenv("PYTHSCRIBE_A4_BASE_PYTHS", raising=False)
    problems, _, stats = E.run(mutant=mutant, base_pyths=L.pyths_bin() if live else None, work=tmp_path)
    assert stats["mode"].startswith("live base" if live else "base golden"), stats
    assert any(reason in p for p in problems), problems
    assert stats["modules_compiled_base"] == stats["modules_compiled_head"] == 0, stats


def test_v_a4_15_the_codegen_fault_emits_the_str_machinery_in_a_numeric_module(tmp_path):
    """A4-R: the plant is the codegen's own `always_emit_str` fault, so it must really emit what R-A4-55 forbids in a
    numeric module (the str messages pooled with `__strFinish`, the strict codec in the glue); the same numeric
    module compiled without the fault carries neither (the comparison discriminates)."""
    _prereq()
    gate(L.tf_pyths_bin() is not None, "V-A4-15: the test-faults pyths (PYTHSCRIBE_PYTHS_TEST_FAULTS)")
    src = {"wasm_net/a4_fault_probe": "def a4p(x: int) -> int:\n    return x + 1\n"}
    plain = E.compile_raw(L.pyths_bin(), src, tmp_path / "plain")["wasm_net/a4_fault_probe"]["files"]
    tf = E.compile_raw(L.tf_pyths_bin(), src, tmp_path / "tf", fault="always_emit_str")["wasm_net/a4_fault_probe"]["files"]
    assert b"string index out of range" in tf[".wasm"] and b"<pyths-str-codec:begin>" in tf[".glue.js"]
    assert b"string index out of range" not in plain[".wasm"] and b"<pyths-str-codec:begin>" not in plain[".glue.js"]


def test_v_a4_15_new_unpinned_module_is_reported_not_red():
    """An added corpus module cannot change a pinned module's emission, so it is not RED (otherwise every branch that
    adds a corpus program would have to re-record the golden). It must be REPORTED, never silently compared or lost;
    a dropped pinned module stays RED (the control right above)."""
    golden = E.load_golden()
    cands = E.corpus()
    cands[E.EXTRA_ID] = E.EXTRA_SRC
    assert E.membership_problems(golden, cands) == []
    # relative to the corpus as it stands: exactly the added module joins the reported set (a corpus module
    # added on main before its golden re-record is reported too, and must not make this control RED)
    already = set(E.unpinned_new(golden, E.corpus()))
    assert set(E.unpinned_new(golden, cands)) == already | {E.EXTRA_ID}
    assert E.EXTRA_ID not in already
    del cands[E.DROP_ID]
    assert any(E.DROP_ID in p for p in E.membership_problems(golden, cands))
