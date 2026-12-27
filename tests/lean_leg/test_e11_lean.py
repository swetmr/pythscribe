"""The Lean leg's V-L3 / V-L4 checks and their paired controls (spine validation.md; moved here from
`tests/pythscribe/data_engine/test_e11_controls.py`, which the pip gate collects and which provisions no Lean).

Both rows decide from what LEAN elaborated (`e11_lean.py`), never from source text: a comment or a layout change
cannot reach the kernel, and a planted fault in a real declaration is compiled by Lean before the check sees it.
Every process (the gate exe, `elan`, `lean`, a planted stub authority) is started through `lean_commands.py`.

This leg is where Lean is provisioned (the leg that runs `lake build`): a missing elan or build FAILS every node here
(`lean_ready`), never skips. The control registry (`tests/pythscribe/data_engine/test_controls_registry.py`) records
V-L3 / V-L4 as owned by this leg; `test_lean_leg_registry.py` re-runs their registered controls here.

  * V-L3     the whole-tree axiom gate exe (verification/AxiomGate.lean) passes the B1/B2 host module sets and
             kernel-checks every LEAN_B1_B2.md theorem within the pinned footprint, and rejects a planted `sorry`
             (inside the check); controls: a `sorry` / a stray `axiom` in a real B2 proof, a `sorry` in the B1
             headline (each compiled by Lean), and an authority that accepts everything.
  * V-L4     statement strength: LEAN_B1_B2.md elaborated by Lean (with the pinned amendments) equals the proved
             modules' kernel terms (theorems by type, definitions by type and value); controls: nine weakened real
             declarations, compiled. Comment-only twins stay GREEN.
"""
from __future__ import annotations

import functools
import hashlib
import sys
from pathlib import Path

import pytest

import e11_lean as LN
import lean_commands as LC

sys.path.append(str(LC.REPO / "tests"))  # this leg runs without the pip suite's conftest
from _dev_tree import dev_only  # noqa: E402


def red_under(check, *also: type[BaseException]) -> BaseException:
    """The check must FAIL on its own assertion (AssertionError, or pytest's `Failed`) or with one of `also`; any
    other exception propagates, so a crash is never RED (the contract of `test_e11_controls.red_under`)."""
    try:
        check()
    except (AssertionError, pytest.fail.Exception, *also) as e:
        return e
    raise AssertionError("the check stayed GREEN under its mutant: the control is vacuous")


def lean_ready() -> None:
    """MANDATORY on this leg: a missing elan or `lake build` FAILS (there is no skip path here)."""
    missing = LN.prerequisites_missing()
    assert not missing, f"the Lean leg REQUIRES Lean: V-L3 / V-L4 observe Lean: {missing}"
    LN.toolchain()


C2_REFUTER = "theorem nanToNull_stub_fails : ¬ B2Preserves nanToNullWriter shippedLoader := by\n"
B1_HEADLINE = "(h : rowsAdmissible e rows) :\n    B1Spec e rows (batchIntOut e rows 0) := by\n"


def plant_sorry(mod: str, header: str, thm: str) -> str:
    """A `sorry` proof of `thm` in host `mod`, with its `#print axioms` pin dropped (an attacker's edit: kept, the
    pin alone stops `lake build`, which `test_v_l3_..._pin_alone` records)."""
    return LN.drop_axiom_pin(LN.replace_proof(LN.host_source(mod), header, "  sorry"), mod, thm)


def plant_stray_axiom() -> str:
    text = LN.replace_once(LN.host_source("C2TypeRepr"), C2_REFUTER,
                           "axiom e11PlantedRefuter : ¬ B2Preserves nanToNullWriter shippedLoader\n\n" + C2_REFUTER)
    text = LN.replace_proof(text, C2_REFUTER, "  exact e11PlantedRefuter")
    return LN.drop_axiom_pin(text, "C2TypeRepr", "nanToNull_stub_fails")


# ---------------------------------------------------------------------------------------------- V-L3
def _axiom_gate_driver():
    """`verification/comparator/whole_tree_axiom_gate.py`, for its `pinned_problems` (the whitelist-strength reader
    of the exe's `pinned_footprint:` line)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("whole_tree_axiom_gate", LN.VERIF / "comparator" /
                                                  "whole_tree_axiom_gate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


AG = _axiom_gate_driver()


# V-L3's authority is the whole-tree axiom gate exe (verification/AxiomGate.lean): kernel replay of every
# declaration, axiom footprint within the pinned trio, no declared axiom, no `unsafe`, imports within the covered set.
def gate_violations(err: str) -> list[str]:
    return [ln.strip()[2:] for ln in err.splitlines() if ln.strip().startswith("- ")]


@functools.cache
def l3_clean() -> dict[str, tuple[int, str, str]]:
    return {h: LN.axiomgate(LN.project_imports(h)) for h in LN.HOSTS}


def l3_observe(mutants: dict[str, str] | None = None, exe: LC.Cmd | None = None) -> dict[str, tuple[int, str, str]]:
    """The gate's verdict on each host's module set, with `mutants` compiled in place of the built modules (a host
    neither mutated nor run under another `exe` reuses the clean verdict)."""
    mutants = mutants or {}
    with LN.scratch() as d:
        olean = LN.compile(mutants, Path(d)) if mutants else None
        return {h: (LN.axiomgate(LN.project_imports(h), olean, exe) if (h in mutants or exe) else l3_clean()[h])
                for h in LN.HOSTS}


def l3_probe(exe: LC.Cmd | None = None) -> tuple[int, str, str]:
    """The gate's verdict on a copy of the B2 host with a `sorry` planted in its required refuter."""
    return l3_observe({"C2TypeRepr": plant_sorry("C2TypeRepr", C2_REFUTER, "nanToNull_stub_fails")}, exe)["C2TypeRepr"]


def check_l3(obs: dict[str, tuple[int, str, str]], probe: tuple[int, str, str]) -> None:
    """V-L3: the axiom gate PASSES each B1/B2 host module set (kernel replay ok, the enforced whitelist == the
    pinned trio), and lists every theorem LEAN_B1_B2.md states among the declarations it kernel-checked within the
    pinned footprint. Anti-vacuity, inside the check: the SAME authority REJECTS a planted `sorry` in the required
    refuter, naming the theorem and `sorryAx` (so a gate that accepts everything is RED here, not GREEN)."""
    thms = LN.spec_theorems()
    assert sum(map(len, thms.values())) >= 6, thms
    for host, (rc, out, err) in obs.items():
        viol = gate_violations(err)
        assert rc == 0 and "GATE PASSED" in out, f"{host}: the axiom gate REJECTED the module set (rc={rc}): {viol}"
        assert "KERNEL_REPLAY ok" in out.splitlines(), f"{host}: no kernel replay"
        assert AG.pinned_problems(out) == [], AG.pinned_problems(out)
        checked = {ln[len("CHECKED_THM "):].strip() for ln in out.splitlines() if ln.startswith("CHECKED_THM ")}
        missing = [t for t in thms[host] if t not in checked]
        assert not missing, f"{host}: not kernel-checked by the axiom gate: {missing}"
    rc, out, err = probe
    viol = gate_violations(err)
    assert rc != 0 and any("C2TypeRepr.nanToNull_stub_fails" in v and "sorryAx" in v for v in viol), \
        f"the axiom gate ACCEPTED a planted sorry in C2TypeRepr.nanToNull_stub_fails (rc={rc}, violations={viol})"


def test_v_l3_axiom_gate_passes_the_b1_b2_declarations_and_rejects_a_planted_sorry():
    lean_ready()
    check_l3(l3_observe(), l3_probe())


def test_v_l3_control_a_sorry_in_the_b2_refuter_is_red():
    lean_ready()
    e = red_under(lambda: check_l3(l3_observe({"C2TypeRepr": plant_sorry("C2TypeRepr", C2_REFUTER,
                                                                          "nanToNull_stub_fails")}), l3_probe()))
    assert "C2TypeRepr: the axiom gate REJECTED" in str(e) and "nanToNull_stub_fails" in str(e) \
        and "sorryAx" in str(e), e


def test_v_l3_control_a_stray_axiom_in_a_b2_proof_is_red():
    lean_ready()
    e = red_under(lambda: check_l3(l3_observe({"C2TypeRepr": plant_stray_axiom()}), l3_probe()))
    assert "e11PlantedRefuter" in str(e) and "nanToNull_stub_fails" in str(e), e  # declared + footprint escape


def test_v_l3_control_a_sorry_in_the_b1_headline_is_red():
    lean_ready()
    e = red_under(lambda: check_l3(l3_observe({"JsWasmMirror": plant_sorry("JsWasmMirror", B1_HEADLINE,
                                                                            "batchIntOut_B1")}), l3_probe()))
    assert "JsWasmMirror: the axiom gate REJECTED" in str(e) and "JsWasmMirror.batchIntOut_B1" in str(e) \
        and "sorryAx" in str(e), e


def test_v_l3_control_a_bypassed_gate_authority_is_red(tmp_path):
    """The review's behavioural bypass (the self-test replaced by `raise SystemExit(0)`), moved to the authority
    the check now runs: an `axiomgate` that prints the clean verdict and exits 0 whatever it is given. The stub is a
    Python program, started through the command authority (`[sys.executable, stub]` on every host), exactly as the
    real check starts the built exe through it."""
    lean_ready()
    for host, (_, out, _) in l3_clean().items():
        (tmp_path / f"{host}.out").write_text(out, encoding="utf-8")
    stub = tmp_path / "axiomgate_stub.py"
    stub.write_text("import os, sys\nsys.stdout.write(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "
                    "sys.argv[-1] + '.out'), encoding='utf-8').read())\n", encoding="utf-8")
    authority = LC.python_cmd(stub)
    e = red_under(lambda: check_l3(l3_observe(exe=authority), l3_probe(exe=authority)))
    assert "ACCEPTED a planted sorry" in str(e), e


def test_v_l3_pin_alone_stops_lake_build():
    """Observation (not a registered control): the planted sorry with its `#guard_msgs` axiom pin KEPT does not
    even compile, so the gate is the second layer behind `lake build`'s own pins."""
    lean_ready()
    text = LN.replace_proof(LN.host_source("C2TypeRepr"), C2_REFUTER, "  sorry")
    with LN.scratch() as d, pytest.raises(LN.CompileError, match="guard_msgs"):
        LN.compile({"C2TypeRepr": text}, Path(d))


# Comment- and layout-only edits: the elaborated environment is unchanged, so both checks stay GREEN. Each twin
# carries the text a source-text checker would trip on (a commented `sorry` / `axiom`, a commented copy of a
# declaration, the round-1 checker's `NEGATIVE N8a:` label) and a re-flowed declaration.
def twin_c2() -> str:
    text = LN.replace_once(LN.host_source("C2TypeRepr"), C2_REFUTER,
                           "/- NEGATIVE N8a: theorem nanToNull_stub_fails (_ : False) : True := sorry\n"
                           "   axiom e11PlantedRefuter : False -/\n"
                           "-- theorem nanToNull_stub_fails : ¬ B2Preserves nanToNullWriter shippedLoader := by sorry\n"
                           "theorem  nanToNull_stub_fails :\n    ¬ B2Preserves   nanToNullWriter shippedLoader := by -- sorry\n")
    text = LN.replace_once(text, "def B2Preserves (W : Writer) (L : Loader) : Prop :=\n",
                           "def B2Preserves (W : Writer) (L : Loader) : Prop := -- (0 < k dropped?) no: comment only\n\n")
    return LN.replace_once(text, "  | .objFloatNone cs, _ => objHasFloat cs ", "  |   .objFloatNone cs, _ =>   objHasFloat cs ")


def twin_b1() -> str:
    text = LN.replace_once(LN.host_source("JsWasmMirror"), B1_HEADLINE,
                           "(h : rowsAdmissible e rows) :  -- (h2 : rows.length ≤ 1)\n"
                           "    /- sorry -/ B1Spec e rows (batchIntOut e rows 0) := by\n")
    return LN.replace_once(text, "evalPyW e rows[i]! = some col[i]! ∧ ovfPy e rows[i]! = false",
                           "evalPyW e rows[i]! = some col[i]! /- ∧ True -/ ∧\n      ovfPy e rows[i]! = false")


TWINS = {"C2TypeRepr": twin_c2, "JsWasmMirror": twin_b1}


def test_v_l3_comment_only_twins_are_green():
    lean_ready()
    for host, twin in TWINS.items():
        check_l3(l3_observe({host: twin()}), l3_probe())


# ---------------------------------------------------------------------------------------------- V-L4
# V-L4's reference is LEAN_B1_B2.md itself, elaborated by Lean (RefB1 / RefB2, e11_lean.reference_modules) with the
# amendments e11_lean.AMENDED pins; the proved side is the built (or a planted, compiled) host module.
AMENDED_TABLE_SHA = "a32a37ed2ae1d1daf9f37148a96615a355e499a6ce2ac82a1e4b120c22961441"


@functools.cache
def l4_reference() -> dict:
    with LN.scratch() as d:
        olean = LN.compile(LN.reference_modules(), Path(d))
        return LN.kernel_dump(list(LN.REF_OF.values()), olean, Path(d))


def l4_proved(plant: tuple[str, str] | None = None) -> dict:
    with LN.scratch() as d:
        olean = None
        if plant is not None:
            olean, _ = LN.compile_plant(*plant, Path(d))
        return LN.kernel_dump(list(LN.HOSTS), olean, Path(d))


def check_l4(proved: dict) -> None:
    """V-L4: no statement weaker than LEAN_B1_B2.md, as Lean elaborates both. Every constant of the elaborated spec
    (its definitions, inductives, structures and theorem statements, and the generated constants they reach) is a
    constant of the proved modules with the same kernel term: a theorem by TYPE, a WAVE-2 `:= sorry` definition by
    TYPE, every other definition by TYPE and VALUE, an inductive by type and constructor list. The amendments the
    reference elaborates in place of the spec text are pinned (each by its round-1 digest, the table as a whole)."""
    for name, a in LN.AMENDED.items():
        if a["sha"] is not None:
            assert hashlib.sha256(LN.norm(a["text"]).encode()).hexdigest() == a["sha"], f"{name}: the amendment changed"
    assert LN.amended_table_sha() == AMENDED_TABLE_SHA, "the amendment table changed (an owner Stage-5 review item)"
    ref = l4_reference()
    compared = LN.compared_set(ref)
    for host, thms in LN.spec_theorems().items():
        assert thms and all(t in compared for t in thms), f"{host}: a LEAN_B1_B2.md theorem is not compared"
    assert len(compared) >= 300, len(compared)
    problems = LN.statement_problems(ref, proved)
    assert not problems, "\n".join(problems)


@dev_only("specs/23-09-26-lib-data-engine-spine/LEAN_B1_B2.md")
def test_v_l4_proved_statements_elaborate_to_the_approved_ones():
    lean_ready()
    check_l4(l4_proved())


def c2_edit(old: str, new: str) -> tuple[str, str]:
    return "C2TypeRepr", LN.replace_once(LN.host_source("C2TypeRepr"), old, new)


def b1_edit(old: str, new: str) -> tuple[str, str]:
    return "JsWasmMirror", LN.replace_once(LN.host_source("JsWasmMirror"), old, new)


def l4_plants() -> dict[str, tuple[tuple[str, str], str]]:
    """{name: ((host, planted text), the problem line it must produce)}: each weakens a REAL declaration."""
    return {
        # the review's witness: the original signature kept in a block comment, the real one weakened
        "an impossible premise on the required refuter (commented original kept)": (c2_edit(
            C2_REFUTER, "/-\n" + C2_REFUTER + "-/\ntheorem  nanToNull_stub_fails (_ : False) :\n"
                        "    ¬ B2Preserves nanToNullWriter shippedLoader := by\n"),
            "CHANGED THEOREM STATEMENT: C2TypeRepr.nanToNull_stub_fails"),
        "a hypothesis added to B1": (b1_edit(
            "(h : rowsAdmissible e rows) :\n    B1Spec e rows (batchIntOut e rows 0)",
            "(h : rowsAdmissible e rows) (h2 : rows.length ≤ 1) :\n    B1Spec e rows (batchIntOut e rows 0)"),
            "CHANGED THEOREM STATEMENT: JsWasmMirror.batchIntOut_B1"),
        "a B1Spec conjunct dropped": (b1_edit(
            "evalPyW e rows[i]! = some col[i]! ∧ ovfPy e rows[i]! = false", "evalPyW e rows[i]! = some col[i]!"),
            "CHANGED VALUE: JsWasmMirror.B1Spec"),
        "B2Preserves at chunk size 1 only": (c2_edit(
            "cellAdmitted s e = true → 0 < k → ∀ i,", "cellAdmitted s e = true → 0 < k → k = 1 → ∀ i,"),
            "CHANGED VALUE: C2TypeRepr.B2Preserves"),
        "a stub refuter dropped": (c2_edit("theorem nanToNull_stub_fails", "theorem nanToNull_stub_gone"),
                                   "MISSING: C2TypeRepr.nanToNull_stub_fails"),
        # meaning placed OUTSIDE the declaration's text: a `variable` + `include` hypothesis
        "a vacuous hypothesis via variable/include": (c2_edit(
            "/-- **REQUIRED.** Witness: `npFloat64 [bits 1.5, nanBits]`",
            "variable (hF : False) in\ninclude hF in\n/-- **REQUIRED.** Witness: `npFloat64 [bits 1.5, nanBits]`"),
            "CHANGED THEOREM STATEMENT: C2TypeRepr.nanToNull_stub_fails"),
        # a definition no statement text names directly (the reference's NaN test)
        "isNaNBits weakened": (c2_edit("(b / 2 ^ 52) % 2 ^ 11 = 2 ^ 11 - 1 && b % 2 ^ 52 ≠ 0",
                                       "(b / 2 ^ 52) % 2 ^ 11 = 2 ^ 11 - 1"),
                               "CHANGED VALUE: C2TypeRepr.isNaNBits"),
        # a match PATTERN: the change lives in the generated matcher (`cellAdmitted.match_1`), reached by the closure
        "cellAdmitted's refused numpy cell moved to applyObject": (c2_edit(
            "  | .npFloat64 _, .applyMasked => false", "  | .npFloat64 _, .applyObject => false"),
            "CHANGED TYPE: C2TypeRepr.cellAdmitted.match_1"),
        # the pinned amendment (wave-2 in the spec) is compared too
        "observeAt reads row 0": (c2_edit("(flatRows (W.write s e k))[i]?.map", "(flatRows (W.write s e k))[0]?.map"),
                                  "CHANGED VALUE: C2TypeRepr.observeAt"),
    }


@dev_only("specs/23-09-26-lib-data-engine-spine/LEAN_B1_B2.md")
def test_v_l4_control_a_weakened_real_declaration_is_red():
    lean_ready()
    for name, (plant, line) in l4_plants().items():
        e = red_under(lambda plant=plant: check_l4(l4_proved(plant)))
        assert line + " (" in str(e), (name, str(e)[:600])  # "<problem>: <constant> (<kind>)"


@dev_only("specs/23-09-26-lib-data-engine-spine/LEAN_B1_B2.md")
def test_v_l4_comment_only_twins_are_green():
    lean_ready()
    for host, twin in TWINS.items():
        check_l4(l4_proved((host, twin())))
