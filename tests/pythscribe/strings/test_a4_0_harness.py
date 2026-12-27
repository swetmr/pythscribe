"""V-A4-0 -- the A.4 string differential harness can fail, exercises both arms, and every pairing's witness reaches its
mutant (spec 22-10-26-lib-a4-string-subset, plan A4-0 task 0.1 and the exit criterion).

GREEN: the harness over the shipped JS path and CPython 3.14.7, with both WASM legs asserting "refused" for every A.4
row under today's admission (each leg's positive control admitted). RED controls: each mutant below must turn the
verdict RED with ITS reason (never "RED for an unrelated reason": the reason text is pinned).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _a4gen as G  # noqa: E402
import _a4legs as L  # noqa: E402
import _a4reach as R  # noqa: E402
import a4_harness as H  # noqa: E402
from conftest import gate  # noqa: E402


def _prereqs():
    cmd, why = L.oracle_command()
    gate(cmd is not None, f"A.4 harness oracle: {why}")
    gate(L.pyths_bin() is not None, "A.4 harness: the `pyths` compiler (PYTHSCRIBE_PYTHS / target/release/pyths)")
    gate(L.node_bin() is not None, "A.4 harness: node on PATH (the JS twin and the glue leg)")
    try:
        import wasmtime  # noqa: F401
    except ImportError:
        gate(False, "A.4 harness: wasmtime in the test interpreter (the pip WASM leg)")


@pytest.fixture(scope="module")
def cache():
    return {}


@pytest.fixture(scope="module")
def green(cache, tmp_path_factory):
    _prereqs()
    return H.run(work=tmp_path_factory.mktemp("a4h"), cache=cache)


def test_v_a4_0_harness_is_green_on_the_shipped_js_path_and_cpython(green):
    v = green
    print("[a4-harness]", v.stats)
    assert v.green, v.problems[:20] + v.pending
    s = v.stats
    # rows loaded == rows compared, both arms exercised, the whole pinned corpus ran
    assert s["rows_compared"] == s["rows"] == H.load_pins()["rows"]
    assert s["ascii_rows"] > 0 and s["non_ascii_rows"] > 0
    assert s["boundary_share"] >= 0.3
    # the JS twin equals CPython on EVERY row (no known-divergence class is pinned today)
    assert H.KNOWN_JS_DIVERGENCES == {}
    assert s["js_known"] == {} and s["js_equal"] == s["rows"]


# the admitted-row pin: A4-R 65 + A4-O 999 (929 + review r1's 7 kernels x 10 rows) + A4-F 149 + A4-E 8 (the flagship
# `clean_phone_s` rows: try / except AttributeError is admitted in a str kernel, E-3b / E-3c)
ADMITTED_ROWS_PIN = 1221


def test_v_a4_r_wasm_legs_admit_exactly_the_a4_r_kernels(green):
    """A4-R (plan R.7, explicit requests only): both WASM legs admit EXACTLY the rows of the A4-R kernels (every
    one equal to CPython, judged in `compare`) and refuse every other A.4 row with the admission's own reason."""
    s = green.stats
    rows = G.build().rows
    assert sum(1 for r in rows if r.kid in H.ADMITTED_KERNELS_A4R and r.admitted) == 65
    # A4-F (plan F.2): the convert family and the V-A4-10 SPOTs
    assert sum(1 for r in rows if r.kid in H.ADMITTED_KERNELS_A4F and r.admitted) == 149
    # A4-E (plan E-3b): the eight `clean_phone_s` rows of validation section S, and nothing else
    assert sum(1 for r in rows if r.kid in H.ADMITTED_KERNELS_A4E and r.admitted) == 8
    # A4-O (plan O.1-O.3): the structural rows join (929 + review r1's 7 second-holder / `is None` kernels); the pin
    # moves with the milestone's admitted set
    want = sum(1 for r in rows if r.kid in H.ADMITTED_KERNELS and r.admitted)
    assert want == ADMITTED_ROWS_PIN, want
    assert s["wasm_admitted"] == {"wasmtime": want, "glue": want}, s
    assert s["wasm_refused"] == {"wasmtime": s["rows"] - want, "glue": s["rows"] - want}, s


def test_v_a4_r_lost_admission_is_red(green, cache):
    """PAIRED CONTROL: an A4-R kernel's row reported refused (a regressed admission) is RED, named."""
    assert green.green
    v = H.run(mutant="lost-admission", cache=cache)
    assert not v.green and any("refused, but its family is admitted" in p for p in v.problems), v.problems[:5]


@pytest.mark.parametrize("mutant,reason", [
    ("ascii-only-generator", "branch-count: 0 non-ASCII rows"),
    ("shrunk-corpus", "shrunk-corpus: family `compare` has 0 rows"),
])
def test_v_a4_0_generator_mutants_are_red(mutant, reason):
    v = H.run(mutant=mutant)
    assert not v.green and any(reason in p for p in v.problems), v.problems


def test_v_a4_0_ascii_only_generator_loses_every_utf8_width():
    v = H.run(mutant="ascii-only-generator")
    for w in (1, 2, 3, 4):
        assert any(f"UTF-8 width {w} is absent" in p for p in v.problems), v.problems


def test_v_a4_0_every_validation_pairing_reaches_its_mutant():
    assert R.check() == []
    assert len(R.PAIRINGS) >= 60


def test_v_a4_0_unreachable_witness_selftest_is_red():
    """r1's pairing M4 x `'abx'.find('x')`: the fast arm ran, the walk arm M4 is planted in did not."""
    v = H.run(mutant="unreachable-witness")
    assert not v.green
    hits = [p for p in v.problems if R.WITNESS_DOES_NOT_REACH in p and "M4 x 'abx'" in p]
    assert hits and "walk" in hits[0], v.problems


def test_v_a4_0_cross_lowering_witness_selftest_is_red():
    """section T item 25: a witness reaching the walk of `find` does not satisfy a pairing on `index`."""
    v = H.run(mutant="cross-lowering-witness")
    assert any(R.WITNESS_DOES_NOT_REACH in p and "runs `find`" in p and "`index`" in p for p in v.problems), v.problems


def test_v_a4_0_reachability_rule_rejects_each_malformed_pairing():
    walk_no_twin = R._p("t", "m", "find", "walk", red=["'éx'.find('x')"])
    shared_one_arm = R._p("t", "m", "center", "shared", red=["'ab'.center(5)"])
    probe_unnamed = R._p("t", "m", "replace", "probe", red=["'éb'.replace('b', 'x')"])
    output_ascii = R._p("t", "m", "replace", "output", red=[R._w("'a'.replace('a', 'b')", "replace", "a", "b")])
    structural_bare = R._p("t", "m", "*", "structural")
    assert any("ASCII twin" in p for p in R.pairing_problems(walk_no_twin))
    assert any("walk arm too" in p for p in R.pairing_problems(shared_one_arm))
    assert any("probe" in p for p in R.pairing_problems(probe_unnamed))
    assert any(R.WITNESS_DOES_NOT_REACH in p for p in R.pairing_problems(output_ascii))
    assert any("reason" in p for p in R.pairing_problems(structural_bare))


@pytest.mark.parametrize("mutant,reason", [
    ("js-perturb", "JS twin != CPython"),
    ("drop-row", "INTEGRITY: 1392 rows loaded, 1391 run on the js leg"),
    ("blind-wasm-leg", "the positive control `pc_add` was not admitted"),
    ("stale-pin", "JS twin XPASS"),
    ("old-empty-needle-clamp", "JS twin != CPython"),
    ("wrong-refusal-reason", "refused for a reason that is not the admission's"),
])
def test_v_a4_0_comparator_mutants_are_red(green, cache, mutant, reason):
    assert green.green  # the SAME executed outcomes are re-judged under the mutant
    v = H.run(mutant=mutant, cache=cache)
    assert not v.green and any(reason in p for p in v.problems), (mutant, v.problems[:5])


def test_v_a4_0_fixed_empty_needle_class_is_ordinary_and_the_ratchet_stays_strict(green, cache):
    """fix/js-strfind-empty-needle: the formerly pinned class (`'abc'.find('', 4)` answered 3) is now ordinary
    JS == CPython rows. Re-pinning it is an XPASS on EVERY one of its rows (the strict ratchet still bites), and the old
    runtime's answer on those rows is a JS != CPython mismatch on every one (they are compared, never filtered)."""
    corpus = G.build()
    claimed = [r for r in corpus.rows if H._empty_needle_past_len(r)]
    # pinned: the seeded generator yields exactly these 14 class rows (a4_pinned_counts.json pins the corpus shape)
    assert len(claimed) == 14 and all(r.lowering in ("find", "rfind", "index", "rindex") for r in claimed)
    # its neighbours (count / startswith / endswith with the same bounds) were never in the class
    assert not any(H._empty_needle_past_len(r) for r in corpus.rows if r.lowering in ("count", "startswith"))
    assert green.stats["js_known"] == {}
    stale = H.run(mutant="stale-pin", cache=cache)
    xpass = [p for p in stale.problems if "JS twin XPASS" in p and "empty-needle-start-past-len" in p]
    assert len(xpass) == len(claimed) == stale.stats["js_known"]["empty-needle-start-past-len"], stale.problems[:5]
    old = H.run(mutant="old-empty-needle-clamp", cache=cache)
    mism = [p for p in old.problems if "JS twin != CPython" in p]
    assert len(mism) == len(claimed) and {r.rid for r in claimed} == {p.split(" on ")[1].split(" ")[0] for p in mism}


def test_v_a4_0_spot_expectations_bind_validation_md(green):
    assert green.stats["spot_expect_checked"] >= 100


def test_v_a4_0_stated_none_spots_are_checked(green):
    """codex r1 S1: a SPOT whose stated value is None is CHECKED (the _NA sentinel means "not stated"); every SPOT
    with a stated value or exception is counted, the section-S None SPOTs among them. (Codex counted six; checking
    them showed sS_clean_6's None was a transcription error -- CPython and validation.md give a phone string.)"""
    spots = G.spots()
    stated = [sp for sp in spots if sp.expect is not G._NA or sp.expect_exc]
    nones = sorted(sp.sid for sp in spots if sp.expect is None and not sp.expect_exc)
    assert nones == ["sS_clean_2", "sS_clean_3", "sS_clean_4", "sS_clean_7", "sS_mask_7"], nones
    assert green.stats["spot_expect_checked"] == len(stated)


def test_v_a4_0_wrong_none_spot_mutant_is_red(green, cache):
    """S1's paired control: validation.md stating None where CPython gives a value is RED, with that SPOT named."""
    assert green.green
    v = H.run(mutant="wrong-none-spot", cache=cache)
    assert v.problems and all(p.startswith(f"SPOT {H.WRONG_NONE_SPOT} ") for p in v.problems), v.problems[:5]
    assert "validation.md states None" in v.problems[0]
