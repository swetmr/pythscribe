"""Spine M6 6.1 / V-M6: the control registry (specs/23-09-26-lib-data-engine-spine plan.md M6, validation.md V-M6).

Every V-row of the spine's `validation.md`, and every engine row of the A4 string-subset spec's `validation.md`, has
ONE entry here, in one of four states:

  * ``live``    -- its paired negative controls are named as pytest node ids. A control test PASSES iff its mutation
                   turned the property RED (the controls assert the mutant's wrong value / the vacuous run's failure).
                   The registry re-runs every live control in ONE capped pytest child, with
                   ``PYTHSCRIBE_REQUIRE_ORACLE=1`` (a missing prerequisite FAILS, never skips), and requires each named
                   node id to have run and passed (no skip, no xfail, no XPASS, no failure, no error, nothing
                   uncollected). The outcome is pytest's OWN per-phase report (``rep.outcome`` + ``wasxfail``, recorded
                   by a small plugin in the child), never the JUnit pass/fail, which serializes a non-strict XPASS as a
                   plain pass (r2, B3). A parametrized control's exact set of case ids is pinned in ``CASES``: a case
                   deselected, deleted, renamed or added is RED (r2, B1).
  * ``pending`` -- the row's milestone is not on main. The entry names the owner and a MARKER path that the owner's
                   merge creates (from plan.md); the marker's absence is asserted, so the day it lands the entry goes
                   RED until it is reclassified ``live``.
  * ``missing`` -- the row's milestone is on main but no paired control exists (a finding). Pinned as an exact RED
                   ratchet: adding a control without moving the row to ``live``, or a new row going ``missing``, is RED.
  * ``review``  -- the row's control is a review obligation by design (an independent statement review), so
                   there is nothing to execute; it carries its owner's marker like ``pending``. (V-L4 held this state
                   until its owner ML-B1 landed with D2; no row holds it now.)

``gaps`` on a live row names the spec's mutants that row still lacks (the row is live on the controls it has).

``leg`` on a live row names the gate leg that OWNS (executes) its controls (e11ctl3):

  * ``pip``  -- the default: run by ``test_every_registered_control_is_red_under_its_mutation`` below, inside the pip
                gate (``scripts/pip_suite_gate.sh``), which provisions no Lean. Its controls live under ``tests/pythscribe/``.
  * ``lean`` -- the controls observe Lean (V-L3, V-L4), so they run where Lean is provisioned, the leg that runs
                ``lake build``: ``tests/lean_leg/`` (outside the pip gate's collection), re-run there by
                ``tests/lean_leg/test_lean_leg_registry.py`` through the SAME ``run_controls`` / ``judge``. Mandatory
                there: a missing Lean is RED, never a skip.

The pip gate cannot silently drop a Lean-leg check: the static check (no Lean needed, run in the pip gate) pins each
leg's rows / controls, requires every control to live under its leg's root, the Lean leg's runner to exist, and
pins whether the frozen pipeline wires that runner (``LEAN_LEG_WIRING``); V-M6's
``test_control_a_lean_check_dropped_from_the_lean_leg_is_red`` plants each way of dropping one.

V-M6 is itself a row of the inventory (r2, B2: 79 rows = the spine's 73, V-M6 included, + 6 A4 engine rows), live on
the registry's own controls (``SELF_CONTROLS``, which every ``test_control_*`` of this module must be in): deleting V-M6
from validation.md, or deleting / unregistering one of those controls, is RED.

The registry's own controls (V-M6's paired negatives): ``check_registry`` over an empty registry, a registry with one row
dropped, one control dropped, a row moved live -> pending, a row with an empty control list, an unknown V-row, the row
set grown by one (a V-row with no entry), V-M6 deleted from validation.md, a self-control unregistered and a case pin
dropped, each reports an error; ``judge`` reports a control that failed, skipped, xfailed, XPASSed, errored, never ran,
or whose pinned case set shrank or grew; and the live runner itself, fed planted controls that stay GREEN under their
"mutant", are skipped, are a non-strict XPASS, or lose a parametrized case, reports each RED.

Wiring: ``scripts/pip_suite_gate.sh`` runs ``pytest tests/pythscribe`` (release.sh Phase 6 and ci.yml both call it), so
this module is collected there; it is the single invocation site. N/N is printed by
``test_every_registered_control_is_red_under_its_mutation``.
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "tests" / "conformance"))
import spawn  # noqa: E402  (the ONE capped spawner)

sys.path.append(str(REPO / "tests"))  # the Lean leg loads this module without the pip suite's conftest
from _dev_tree import dev_only  # noqa: E402

SPECS = ("specs/23-09-26-lib-data-engine-spine/validation.md", "specs/22-10-26-lib-a4-string-subset/validation.md")
SPINE_VALIDATION, A4_VALIDATION = (REPO / p for p in SPECS)
# The A4 string-subset rows that run on the data engine (they bind the engine lanes, `Series.map` / `apply(axis=1)`,
# or the engine's memory; A4-E, merged at f047fb9). The other V-A4 rows are scalar/JS rows of that spec's own gates.
A4_ENGINE_ROWS = ("V-A4-11", "V-A4-12", "V-A4-13", "V-A4-16", "V-A4-21", "V-A4-23")
SELF_ROW = "V-M6"  # this registry

LIVE, PENDING, MISSING, REVIEW = "live", "pending", "missing", "review"
STATES = (LIVE, PENDING, MISSING, REVIEW)

# Milestones not on main, each with the path its merge creates (plan.md M1b / M5 5.2 / M5b 5b.2; the A.5 exception
# fold binds to the M1b primitive, so it shares M1b's marker). ML L.1-L.2 (ML-B1 / ML-B2) landed with D2 (6286d5fa).
OWNERS = {
    "M1b": "crates/pyths_codegen_wasm/tests/wasm_eh_everywhere.rs",
    "A.5": "crates/pyths_codegen_wasm/tests/wasm_eh_everywhere.rs",
    "M5": "tests/pythscribe/data_engine/test_two_host.py",
    "M5b": "tests/pythscribe/data_engine/test_cross_host.py",
}


@dataclass(frozen=True)
class Row:
    state: str
    controls: tuple[str, ...] = ()
    owner: str = ""
    note: str = ""
    gaps: str = ""
    leg: str = "pip"


DE = "tests/pythscribe/data_engine/"
T = "tests/pythscribe/"
# V-M6's controls: the registry's own negative controls (every `test_control_*` defined in this module).
SELF_TESTS = (
    "test_control_a_shrunk_or_mutated_registry_is_red",
    "test_control_judge_flags_every_non_red_outcome",
    "test_control_the_runner_reports_a_planted_green_mutant_red",
    "test_control_v_m6_removed_or_its_controls_dropped_is_red",
    "test_control_a_lean_check_dropped_from_the_lean_leg_is_red",
)
SELF_CONTROLS = tuple(DE + "test_controls_registry.py::" + t for t in SELF_TESTS)


# The gate legs (e11ctl3): the leg that executes a live row's controls, and the root its controls must live under.
PIP, LEAN = "pip", "lean"
LEG_ROOT = {PIP: "tests/pythscribe/", LEAN: "tests/lean_leg/"}
LL = LEG_ROOT[LEAN]
# The Lean leg's registry runner: re-runs exactly the lean-leg controls (control_ids(REGISTRY, LEAN)).
LEAN_RUNNER = LL + "test_lean_leg_registry.py::test_every_lean_leg_control_is_red_under_its_mutation"
# Whether the frozen pipeline (the leg that runs `lake build`) invokes the Lean leg: the proposed lines are in
# plans/e11ctl3_evidence.md, awaiting the owner. Pinned EXACTLY: the day a line lands (or is removed) this is RED
# until the pin is flipped in the same change.
LEAN_LEG_WIRING = {"scripts/lean_gate.sh": False, ".github/workflows/ci.yml": False}


def live(*controls: str, gaps: str = "", note: str = "", leg: str = PIP) -> Row:
    return Row(LIVE, tuple(controls), gaps=gaps, note=note, leg=leg)


def pending(owner: str, note: str) -> Row:
    return Row(PENDING, owner=owner, note=note)


def missing(note: str) -> Row:
    return Row(MISSING, note=note)


REGISTRY: dict[str, Row] = {
    # ---- A0: the oracle pinned -------------------------------------------------------------------------------
    "V-A0-1": live(DE + "test_oracle_pins.py::test_perturbation_control",
                   DE + "test_m4_granularity.py::test_v_a0_2_a_dropped_frame_silences_the_warning",
                   note="V-A0-1's own control is V-A0-2's perturbation, plus the frame-table drop"),
    "V-A0-2": live(DE + "test_oracle_pins.py::test_perturbation_control",
                   DE + "test_oracle_pins.py::test_perturbation_control_catches_a_vacuous_verifier"),
    # ---- A1: the wasm object ---------------------------------------------------------------------------------
    "V-A1-1": live(DE + "test_m6_import_graph.py::test_control_a_planted_module_level_import_is_flagged",
                   DE + "test_m6_import_graph.py::test_control_a_loop_import_planted_in_the_real_package_is_flagged",
                   note="added by M6 (D1): the control was missing; r2 (B4) adds every module-scope block"),
    "V-A1-2": live(DE + "test_e11_controls.py::test_v_a1_2_control_a_wrong_kernel_fails_the_equality",
                   note="E11: `engine_wrong_kernel` (`+ 1` compiled as `+ 2`) fails the SPOT + PBT equality "
                        "(map and apply(axis=1), check_dtype=True)"),
    "V-A1-3": live(T + "test_static_check.py::test_u2_negative_control_non_static_decoration_is_rejected",
                   T + "test_static_check.py::test_u2_negative_control_exec_source_is_rejected",
                   T + "test_static_check.py::test_u2_negative_control_lambda_and_non_function_rejected",
                   gaps="the r16/r17 mutants (`alias-as-wrapper`, the bind_source-unbound text) are not built"),
    "V-A1-4": live(DE + "test_m4_aot.py::test_v_a1_4_artifact_ignored_control_is_red"),
    "V-A1-5": live(DE + "test_m4_spots.py::test_v_a1_5_key_without_schema_control_is_red"),
    "V-A1-6": live(DE + "test_m4_granularity.py::test_never_warning_control_is_red",
                   DE + "test_m4_granularity.py::test_constant_warning_control_is_red"),
    "V-A1-7": live(DE + "test_m4_spots.py::test_fallback_carries_the_constants_and_never_covers_a_data_refusal",
                   DE + "test_m4_spots.py::test_s1_kind_default_open_control_is_red",
                   DE + "test_e3_default_fallback.py::test_control_a_silent_fallback_is_red",
                   DE + "test_e3_default_fallback.py::test_control_falling_back_on_a_data_refusal_is_red",
                   gaps="the r16 `wrapper-fallback-whole-object` mutant is not built (E3 supplies `silent-fallback` "
                        "and the data-refusal-swallowing mutant)"),
    "V-A1-8": live(DE + "test_m3_spots.py::test_version_gates",
                   DE + "test_relprep1_version_route.py::test_control_the_route_spot_is_red_under_each_mutant",
                   DE + "test_relprep1_version_route.py::test_control_the_polars_route_spot_is_red_when_the_gate_is_ignored",
                   DE + "test_relprep1_version_route.py::test_control_a_drifted_extra_is_red",
                   DE + "test_relprep1_version_route.py::test_control_the_floor_spot_is_red_when_the_floor_range_is_dropped",
                   note="the installed pin must pass the same check (conditional gate); RELPREP1: outside the range "
                        "the call is ROUTED (default: engine=\"python\" + the warning; fallback=\"raise\": the error), "
                        "RED under `version_gate_ignored` / `version_refusal_not_routed` and a drifted extra; floor: "
                        "the supported set includes pandas 2.2.x (compiled), RED under `pandas_floor_unsupported`"),
    "V-A1-9": live(DE + "test_m4_spots.py::test_s1_lambdas_are_located_by_their_columns",
                   gaps="the free-variable-ignoring mutant and its stale-closure differential are not built"),
    # ---- A2: the Arrow boundary ------------------------------------------------------------------------------
    "V-A2-1": live(DE + "test_m2_cdata.py::test_ownership_mutants_red"),
    "V-A2-2": live(DE + "test_m2_layout.py::test_bitmap_mutants_red",
                   DE + "test_m2_layout.py::test_utf8_view_long_branch_mutant_red"),
    "V-A2-3": live(DE + "test_m2_admission.py::test_d8_isinstance_mutant_and_refusal_arm_mutants",
                   DE + "test_floor_pandas22.py::test_control_the_object_sweep_is_red_when_the_prefilter_reads_the_column",
                   note="floor: the D-8 pre-filter over the non-missing objects (pandas 2.2 infers [1.0, None] as mixed)"),
    "V-A2-4": live(DE + "test_m3_spots.py::test_3b_control_nan_to_null_diverges",
                   DE + "test_m2_observe.py::test_k1_mutants_red",
                   DE + "test_floor_pandas22.py::test_control_the_arrow_source_sweep_is_red_when_the_series_alone_is_read",
                   gaps="no dedicated capsule-routing reader mutant; the shared observable (NaN read as null on "
                        "V-A2-5's float64 cell) is the nan_to_null control"),
    "V-A2-5": live(DE + "test_m3_spots.py::test_3b_control_nan_to_null_diverges",
                   DE + "test_m4_spots.py::test_3b_nan_to_null_control_is_red",
                   DE + "test_m3_spots.py::test_slot_control_the_kind_dropped_mutant",
                   DE + "test_m2_observe.py::test_k1_mutants_red",
                   # the IC-5 pin as amended 2026-11-06 (nanprop): the pre-amendment engine and the bare sign opcodes
                   DE + "test_nanprop_sweep.py::test_control_canonicalization_on_turns_the_propagation_rows_red",
                   DE + "test_nanprop_sweep.py::test_control_bare_sign_opcodes_turn_the_composite_rows_red"),
    "V-A2-5b": live(DE + "test_a4e_cells.py::test_control_annotation_trust_is_red",
                    DE + "test_a4e_cells.py::test_control_missing_is_falsy_is_red"),
    "V-A2-5d": live(DE + "test_e11_controls.py::test_v_a2_5d_control_refusal_as_exception_is_caught",
                    note="E11: the str form of na_plus (pd.NA slot) is the shipped refusal SPOT (row 1); the numeric "
                         "na_plus is a compile refusal until M1b; `engine_refuse_as_exc` maps $pyrefuse onto "
                         "$pyexc and the user handler returns -1"),
    "V-A2-5e": live(DE + "test_m3_spots.py::test_skip_control_validity_only_calls_f_on_nan",
                    DE + "test_m3_spots.py::test_assembler_controls",
                    gaps="the `Int64`-observed-as-int skip mutant is not built"),
    "V-A2-6": live(DE + "test_m3_spots.py::test_uint64_control_the_sign_wrap_mutant",
                   DE + "test_m4_spots.py::test_d1_mask_only_control_is_red",
                   DE + "test_m4_spots.py::test_d1_per_column_kind_control_is_red",
                   gaps="the `bool-as-int loader`, `coerce-at-param` and `bool-admitted` mutants are not built"),
    "V-A2-6b": live(DE + "test_m3_abi.py::test_control_a_deleted_check_loads_the_forged_module",
                    DE + "test_m3_abi.py::test_control_a_deleted_row_rule_loads_the_forged_module",
                    DE + "test_m2_layout.py::test_layout_drift_gate_comparator"),
    "V-A2-6c": live(DE + "test_e11_controls.py::test_v_a2_6c_control_coerce_at_return_admits_the_witnesses",
                    note="E11: test_m3_spots.test_return_annotation_mismatch_is_refused re-run under "
                         "`engine_return_coerce` (int64 [1, 0] / float64 / bool where the oracle keeps the value)"),
    "V-A2-7": live(DE + "test_m3_spots.py::test_crossings_control_the_per_row_engine_counts_n",
                   DE + "test_m4_spots.py::test_one_crossing_per_batch_and_per_row_counts_n"),
    "V-A2-7b": live(DE + "test_e11_controls.py::test_v_a2_7b_control_whole_batch_fuel_fails_the_positive_spot",
                    DE + "test_e11_controls.py::test_v_a2_7b_control_no_cursor_cannot_name_the_row",
                    DE + "test_e11_controls.py::test_v_a2_7b_control_status_first_reports_the_trapped_call_ok",
                    note="E11: test_m3_spots.test_fuel_is_per_row re-run under each of the three pip mutants"),
    "V-A2-8": live(DE + "test_m3_spots.py::test_3a_control_the_ovf_ignore_mutant_wraps",
                   gaps="the `saturate` mutant and the PBT leg under the wrap mutant are not built"),
    "V-A2-9c": live(DE + "test_m3_conformance.py::test_b1_control_the_constant_int64_tag_is_red",
                    gaps="the `all-None-is-object` (0-row float64) and `Null`-typed-probe mutants are not built; the "
                         "registered control pins the 0-row result's dtype from the declared lane"),
    "V-A2-9b": live(DE + "test_e11_controls.py::test_v_a2_9b_control_per_chunk_inference",
                    DE + "test_e11_controls.py::test_v_a2_9b_control_per_chunk_null_count",
                    note="E11: the spec's witness ([0..3, -1, 5..7]) stays GREEN under per-chunk inference (pandas' "
                         "concat coerces int64 + float64); the SPOT adds a chunk wholly None and an str(x) probe"),
    "V-A2-9": live(DE + "test_m3_spots.py::test_assembler_controls",
                   DE + "test_m4_spots.py::test_optional_returns_and_the_assembler_control",
                   gaps="the `None-as-zero` and `tags-ignored` mutants are not built"),
    "V-A2-10": live(DE + "test_e11_controls.py::test_v_a2_10_control_none_validity_kept",
                    note="E11: pandas float64 [nan, 5.0] / object, polars Int64 [null, 5]; "
                         "`engine_none_validity_kept` gives int64 [0, 5]"),
    "V-A2-12": live(DE + "test_e11_controls.py::test_v_a2_12_control_out_parameter_aliasing_the_input",
                    note="E11: the batch export's pointer arguments instrumented (fresh, distinct, disjoint, in the "
                         "heap window, no read-back authority); `batch_out_aliases_input` trips it"),
    "V-A2-13": live(DE + "test_m3_no_pyarrow.py::test_control_a_broken_blocker_fails_the_leg_first",
                    DE + "test_m4_fresh_venv.py::test_control_a_broken_blocker_fails_the_leg_first",
                    DE + "test_a4e_no_pyarrow.py::test_control_a_broken_blocker_fails_the_leg_first",
                    DE + "test_m2_observe.py::test_arrow_without_pyarrow_blocker_control"),
    "V-N1": live(DE + "test_m3_no_pyarrow.py::test_control_node_on_path_fails_the_leg_first",
                 DE + "test_m4_fresh_venv.py::test_control_node_on_path_fails_the_leg_first",
                 DE + "test_a4e_no_pyarrow.py::test_control_node_on_path_fails_the_leg_first"),
    "V-N1b": pending("M1b", "binaryen-free raising/indexing kernels under route O2 (EH modules)"),
    # ---- A3: the host-neutral ABI ----------------------------------------------------------------------------
    "V-A3-1": live(DE + "test_two_host.py::test_two_host_control_import_rule_authority_off_fails_on_chicory",
                   DE + "test_two_host.py::test_two_host_control_dict_kernel_refused_at_admission",
                   DE + "test_two_host.py::test_two_host_control_host_import_fails_to_instantiate_on_chicory"),
    "V-A3-2": live(DE + "test_two_host.py::test_two_host_control_host_import_fails_to_instantiate_on_chicory",
                   DE + "test_two_host.py::test_two_host_control_shipped_crossing_faults_are_red",
                   DE + "test_two_host.py::test_two_host_control_mutated_kernel_is_red",
                   DE + "test_two_host.py::test_two_host_control_count_gate_and_scan_exclusions_are_red",
                   DE + "test_two_host.py::test_two_host_control_comparator_is_union_keyed",
                   DE + "test_two_host.py::test_two_host_control_missing_chicory_fails_under_require_oracle"),
    "V-A3-3": pending("M1b", "EH feature allowlist (exnref, legacy copy)"),
    "V-A3-3b": pending("M1b", "tag section id 13 in the runtime's section walk"),
    "V-A3-4": pending("M1b", "wasm-opt keeps each EH encoding"),
    "V-A3-5": live(DE + "test_m3_spots.py::test_closed_world_control_the_table_bypass",
                   gaps="the refusal-removed witness is `x ** x`, not the spec's `math.log(0.0)` -> `-inf`"),
    "V-A3-6": pending("M1b", "a raising callee propagates in the engine module (the err_code-lowering mutant)"),
    "V-A3-7": live(DE + "test_m3_engine_ops.py::test_guard_removed_mutant_is_red_at_its_witness",
                   DE + "test_m3_engine_ops.py::test_drift_control_one_flipped_field_is_red"),
    # ---- EH (M1b) --------------------------------------------------------------------------------------------
    "V-EH-1": pending("M1b", "#445 closed as a class"),
    "V-EH-2": pending("M1b", "#515 closed for scalar modules"),
    "V-EH-3": pending("M1b", "the export boundary is the only status writer"),
    "V-EH-P": pending("M1b", "the lifted interim guard"),
    "V-EH-4": pending("M1b", "every host runs EH modules"),
    "V-EH-5": pending("M1b", "the codegen test runner executes EH"),
    "V-EH-6": pending("M1b", "the exnref floor on the scalar shims"),
    "V-EH-7": pending("M1b", "the two EH encodings' equivalence"),
    "V-EH-M": pending("M1b", "the M1b mutation controls (this registry absorbs them when M1b lands)"),
    # ---- X / L -----------------------------------------------------------------------------------------------
    "V-X1": pending("M5b", "the cross-host same-semantics leg"),
    # V-L1..V-L4: ML L.1/L.2 landed with D2 (6286d5fa); reclassified by regfix on D2's shipped controls.
    "V-L1": live(DE + "test_engine_b1_binding.py::test_v_l1_control_ovf_ignore_false_world_is_red",
                 DE + "test_engine_b1_binding.py::test_v_l1_pin_reader_reads_every_pin_and_dropped_or_edited_pins_are_red",
                 DE + "test_engine_b1_binding.py::test_r2_b1_literal_only_intermediate_excursions_are_refused_by_the_reference",
                 DE + "test_engine_b1_binding.py::test_r2_b2_required_oracle_never_skips_the_false_world",
                 gaps="the Lean refuters `batchIntOut_wrapStore_fails` (W2), `_finalOnly_fails` (W3) and "
                      "`_lastRow_fails` (W4) are `lake build` obligations of the lean gate, not pytest nodes; the "
                      "registry runs the runtime false world `ovf_ignore` (RED at W2/W3/W5)"),
    "V-L2": live(DE + "test_engine_b2_binding.py::test_v_l2_b2_binding_green_and_both_false_worlds_red",
                 DE + "test_engine_b2_binding.py::test_v_l2_b2_binding_dropped_pin_is_red",
                 DE + "test_engine_b2_binding.py::test_v_l2_b2_binding_falsified_pin_is_red_on_both_legs",
                 DE + "test_engine_b2_binding.py::test_r2_b1_theorem_domain_equals_the_shipped_admission",
                 DE + "test_engine_b2_binding.py::test_r2_b2_a_fallback_never_satisfies_a_pin",
                 DE + "test_engine_b2_binding.py::test_r2_required_oracle_never_skips_the_false_worlds",
                 gaps="the Lean stubs (`nanToNull`, `naAsNone`, `naAsNanUnderApply`, `perChunkInt64`, `noneAsNan`, "
                      "`maskOnly`, `isnaOnObjectRows` `_stub_fails`) are `lake build` obligations, not pytest nodes; "
                      "the runtime false worlds are `nan_to_null` and `per_chunk_null_count` (the two the row names), "
                      "plus `compile_always_refuses`"),
    # e11ctl2: both rows decide from the ELABORATED Lean environment (the axiom-gate exe's verdict; the kernel terms of
    # the proved modules vs LEAN_B1_B2.md elaborated by Lean), each fault planted in a real declaration and compiled.
    # e11ctl3: both rows are owned by the Lean leg (they need `lake build`); every process they start goes through the
    # command authority tests/lean_leg/lean_commands.py.
    "V-L3": live(LL + "test_e11_lean.py::test_v_l3_control_a_sorry_in_the_b2_refuter_is_red",
                 LL + "test_e11_lean.py::test_v_l3_control_a_stray_axiom_in_a_b2_proof_is_red",
                 LL + "test_e11_lean.py::test_v_l3_control_a_sorry_in_the_b1_headline_is_red",
                 LL + "test_e11_lean.py::test_v_l3_control_a_bypassed_gate_authority_is_red", leg=LEAN,
                 gaps="the axiom gate is run on the B1/B2 host module sets, not on the whole tree (the whole-tree run "
                      "and its own N8a-N8c self-test stay `scripts/lean_gate.sh` obligations); a planted fault that "
                      "also keeps its `#guard_msgs` axiom pin is stopped by `lake build` before the gate (recorded by "
                      "test_v_l3_pin_alone_stops_lake_build, not a registered control)"),
    "V-L4": live(LL + "test_e11_lean.py::test_v_l4_control_a_weakened_real_declaration_is_red", leg=LEAN,
                 gaps="the F1-F10 lint and the reviewer's diff stay a Stage-5 review obligation; this control is its "
                      "executable half (LEAN_B1_B2.md elaborated by Lean equals the proved kernel terms; the "
                      "amendments e11_lean.AMENDED pins: observeRef, cellAdmitted, objHasFloat, flatRows, observeAt); "
                      "WAVE-2 `:= sorry` definitions (the shipped transliterations) are compared by type only, their "
                      "values being the shipped bindings' business (V-L1 / V-L2)"),
    "V-L5": pending("A.5", "exception-semantics Lean fold, bound to the M1b primitive"),
    # ---- F: the error-signalling contract (M1) ----------------------------------------------------------------
    "V-F1": live(T + "test_settle_call_m1.py::test_vf1_adapter_bypass_mutation_red_per_arm",
                 T + "test_settle_call_m1.py::test_vf1_vf3_chromium_mutants_red",
                 DE + "test_m3_conformance.py::test_control_an_adapter_bypassing_the_status_reader_is_red"),
    "V-F2": live(T + "test_settle_call_m1.py::test_vf2_pip_stale_reset",
                 T + "test_settle_call_m1.py::test_vf2_shim_throw_then_call",
                 T + "test_settle_call_m1.py::test_vf2_glue_throw_then_call"),
    "V-F3": live(T + "test_settle_call_m1.py::test_vf3_pip_mutants_red",
                 T + "test_settle_call_m1.py::test_vf3_shim_mutants_red",
                 T + "test_settle_call_m1.py::test_vf3_glue_mutants_red",
                 T + "test_settle_call_m1.py::test_vf3_marshal_throws_bounds_fixture"),
    "V-F4": live(T + "test_settle_call_m1.py::test_vf4_identity_controls_red",
                 T + "test_settle_call_m1.py::test_vf4_classifier_controls_red",
                 T + "test_settle_call_m1.py::test_vf4_structural_check_and_renamed_wrapper_control",
                 T + "test_settle_call_m1.py::test_vf4_single_reader_planted_reader_control",
                 T + "test_settle_call_m1.py::test_vf4_single_reader_token_rule_controls",
                 T + "test_settle_call_m1.py::test_vf4_receiver_agnostic_global_access_controls",
                 DE + "test_m3_single_authority.py::test_control_a_planted_second_invoker_and_reader_are_red"),
    # ---- XU2: the exception-kind channel (1b.8, rides M1b) ----------------------------------------------------
    "V-XU2-1": pending("M1b", "the M1b kinds (`kind_ignored`, `store-as-read`, ...)"),
    "V-XU2-2": live(DE + "test_m2_layout.py::test_out_record_96_and_signed_lanes",
                    DE + "test_m2_layout.py::test_layout_drift_gate_comparator"),
    "V-XU2-3": pending("M1b", "the four `__err_*` globals' reset (no `__err_kind` on main)"),
    "V-XU2-4": pending("M1b", "a no-match re-throw keeps the kind"),
    "V-XU2-5": live(DE + "test_m2_admission.py::test_xu2_5_every_refusal_carries_its_reason",
                    DE + "test_m2_admission.py::test_xu2_5_host_reasons_are_named_not_numbered"),
    # ---- XU5: Python-object-backed string columns ------------------------------------------------------------
    "V-XU5-1": live(DE + "test_m2_admission.py::test_xu5_1_mutants",
                    DE + "test_m2_admission.py::test_xu5_1_e_absent_key_unscanned_and_mark_before_scan"),
    "V-XU5-2": live(DE + "test_m2_admission.py::test_xu5_2_field_report_unit_leg",
                    DE + "test_m2_admission.py::test_table_absent_reports_every_field"),
    "V-XU5-3": live(DE + "test_e11_controls.py::test_v_xu5_3_control_probe_stuck_false_fails_every_end_to_end_run",
                    DE + "test_e11_controls.py::test_v_xu5_3_control_probe_stuck_true_in_the_blocked_child",
                    DE + "test_e11_controls.py::test_v_xu5_3_control_present_probe_failing_open",
                    gaps="the `_column_mark_probe` legs (row-numpy-unmarked, row-scan-skipped, engine-moved, "
                         "scalar-arm-unchecked, decorator-vectorized, return-lane-from-caller) cannot go RED on "
                         "main: the probe returns a constant False until plan 2.7 / 0.4 land (the conjunct test is "
                         "strict-xfail), so no binder mutant can move it"),
    # ---- GW: the one call boundary (plan 2.7a) ---------------------------------------------------------------
    "V-GW-1": live(DE + "test_m4_spots.py::test_registry_open_control_is_red",
                   gaps="the `scalar-arm-unchecked` mutant is not built"),
    "V-GW-2": live(DE + "test_m3_single_authority.py::test_control_a_planted_second_invoker_and_reader_are_red",
                   gaps="`test_one_invoke_lint.py` (L1-L4 over `_invoke_export` / `exports.get` / memory) is not "
                        "built; the registered control is the planted second batch invoker"),
    "V-GW-3": live(T + "test_spine_2_7a_readers.py::test_control_b_caller_declared_lanes_admits_what_the_row_refuses",
                   T + "test_spine_2_7a_readers.py::test_control_i_table_less_descriptors_trusted"),
    "V-GW-4": live(DE + "test_m4_granularity.py::test_l4_only_the_adapters_import_the_walker",
                   gaps="the frame-blind verdict mutant (frame accessors / `sys.path` patched to raise) is not built"),
    # ---- M6: this registry (r2, B2: V-M6 is in its own inventory) ------------------------------------------------
    SELF_ROW: live(*(DE + "test_controls_registry.py::" + t for t in SELF_TESTS),
                   note="the registry's own negative controls; every test_control_* of this module is one"),
    # ---- the A4 string-subset spec's engine rows (A4-E) ------------------------------------------------------
    "V-A4-11": live(DE + "test_a4e_cells.py::test_control_annotation_trust_is_red",
                    DE + "test_a4e_cells.py::test_control_missing_is_falsy_is_red",
                    DE + "test_a4e_cells.py::test_control_nan_as_none_is_red",
                    DE + "test_a4e_cells.py::test_control_operand_collapsed_is_red",
                    DE + "test_a4e_cells.py::test_control_over_refusal_is_red",
                    DE + "test_a4e_cells.py::test_control_cell_at_read_is_red",
                    DE + "test_a4e_cells.py::test_control_both_missing_raises_is_red"),
    "V-A4-12": live(DE + "test_a4e_result.py::test_control_always_fast_path_is_red_on_dtype",
                    DE + "test_a4e_result.py::test_control_generic_none_is_red_under_na_action_ignore",
                    DE + "test_a4e_result.py::test_control_offset_unrebased_is_red_at_chunk_2",
                    DE + "test_a4e_result.py::test_control_all_null_as_null_is_red",
                    DE + "test_a4e_result.py::test_control_a_wrong_first_row_answer_is_red"),
    "V-A4-13": live(DE + "test_a4e_result.py::test_v_a4_13_witness_validity",
                    DE + "test_a4e_result.py::test_control_row_reset_mutants_are_red",
                    DE + "test_a4e_memory.py::test_control_slice_copy_mutant_is_red",
                    DE + "test_a4e_memory.py::test_control_uncapped_result_mutant_is_red",
                    DE + "test_a4e_memory.py::test_control_chunks_held_mutant_is_red",
                    DE + "test_a4e_memory.py::test_control_trap_traceback_cycle_is_red"),
    "V-A4-16": live(DE + "test_a4e_result.py::test_control_name_dropped_is_red"),
    "V-A4-21": live(DE + "test_a4e_exit.py::test_s2_byte_index_mutant_diverges_on_the_non_ascii_rows",
                    DE + "test_a4e_exit.py::test_s2_control_ascii_corpus_shows_no_divergence"),
    "V-A4-23": pending("M5b", "V-X1 rows for string kernels (strict-xfail in test_a4e_result.py until M5b)"),
}

# The pins (V-M6: "the registry fails when its list is shrunk below the pinned count"). Exact, so every change of
# state is a deliberate edit here in the same change as its cause.
# regfix (D2 landed): V-L1, V-L2 pending -> live (live +2, pending -2; +4 / +6 non-parametrized controls: controls +10,
# refs +10, cases +10); V-L3 pending -> missing (pending -1, missing +1); V-L4 review -> missing (review -1, missing +1).
# RELPREP1 (item 1, the version route): V-A1-8 gains 3 controls (controls +3, refs +3; cases +2 +1 +4 = +7).
# relprep3 merge of main (nanprop: V-A2-5 +2 controls, refs, cases) on top of it.
# floor: +3 controls / refs (the floor SPOT, the Arrow source and the D-8 pre-filter controls), +5 cases (those three
# and the drifted extra's pandas_gap_dropped / pandas_floor_dropped)
# spine M5 (two-host gate): V-A3-1 / V-A3-2 pending -> live (live +2, pending -2; controls +8, refs +9, cases +10).
# E11 (S-M6CTL): the ten missing rows moved to live on 15 new non-parametrized controls (live +10, missing -10;
# controls +15, refs +15, cases +15).
# e11ctl2: V-L3's one source-text control replaced by four Lean-observing ones, V-L4's by one (controls +3, refs +3,
# cases +3).
# e11ctl3: V-L3 / V-L4 owned by the Lean leg (lean_rows 2, lean_controls 5); V-M6 gains one control (controls +1,
# refs +1, cases +1). Merged onto main's spine M5 49 / 128 / 137 / 177.
PINNED = {"rows": 79, LIVE: 59, PENDING: 20, MISSING: 0, REVIEW: 0, "controls": 147, "refs": 156, "cases": 196,
          "lean_rows": 2, "lean_controls": 5}

# r2 (B1): every parametrized control's EXACT collected case ids (the part inside `[...]`), from
# `pytest --collect-only -q` with the release + test-faults compilers and REQUIRE_ORACLE=1. A control absent here is
# not parametrized: exactly one case, its bare node id. A case deselected, deleted, renamed, skipped or added is RED.
CASES: dict[str, tuple[str, ...]] = {
    DE + 'test_two_host.py::test_two_host_control_missing_chicory_fails_under_require_oracle':
        ('no-jars-env', 'wrong-sha', 'no-javac'),
    T + 'test_static_check.py::test_u2_negative_control_non_static_decoration_is_rejected':
        ('aliased', 'aliased_import', 'async_def', 'conditional', 'deleted', 'duplicate_wasm_defs', 'method', 'nested_in_function', 'rebound_by_assignment', 'rebound_by_for', 'rebound_by_later_import', 'rebound_by_match', 'rebound_by_walrus', 'rebound_by_with', 'shadowed_by_later_def', 'shadowed_name', 'shim_attribute_form', 'stacked_decorators', 'stacked_decorators_outer', 'try_block', 'unadmitted_attribute_chain'),
    DE + 'test_m3_abi.py::test_control_a_deleted_row_rule_loads_the_forged_module':
        ('params-value0-not a K1 batch signature', 'params-value1-not a K1 batch signature', 'params-value2-not a K1 batch signature'),
    DE + 'test_m3_engine_ops.py::test_guard_removed_mutant_is_red_at_its_witness':
        ('div_zero_raise_off-0', 'mixed_cmp_naive-1', 'floordiv_naive-2', 'idiv_exact_weak-3', 'neg_shift_ovf-4', 'float_to_int_trunc_sat-5', 'div_zero_raise_off-6', 'div_zero_raise_off-7'),
    T + 'test_settle_call_m1.py::test_vf1_vf3_chromium_mutants_red':
        ('shim', 'chunk'),
    T + 'test_settle_call_m1.py::test_vf2_shim_throw_then_call':
        ('ffi', 'gradio', 'streamlit'),
    T + 'test_settle_call_m1.py::test_vf3_shim_mutants_red':
        ('ffi', 'gradio', 'streamlit'),
    DE + 'test_a4e_cells.py::test_control_operand_collapsed_is_red':
        ('u', 'u2'),
    DE + 'test_a4e_result.py::test_control_a_wrong_first_row_answer_is_red':
        ('map', 'apply'),
    DE + 'test_a4e_result.py::test_control_row_reset_mutants_are_red':
        ('engine_str_no_row_reset', 'engine_str_reset_over_result'),
    DE + 'test_a4e_result.py::test_control_name_dropped_is_red':
        ('format', 'len', 'ord', 'repr', 'str'),
    DE + 'test_relprep1_version_route.py::test_control_the_route_spot_is_red_under_each_mutant':
        ('version_gate_ignored', 'version_refusal_not_routed'),
    DE + 'test_relprep1_version_route.py::test_control_a_drifted_extra_is_red':
        ('pandas_cap_widened', 'pandas_cap_dropped', 'pandas_gap_dropped', 'pandas_floor_dropped', 'polars_floor_lowered',
         'polars_extra_deleted'),
}


# ---------------------------------------------------------------------------------------------- the row set
def spine_rows(text: str) -> list[str]:
    """Every V-row id a validation.md defines (a table row whose first cell is `**V-...**`)."""
    return re.findall(r"^\| \*\*(V-[A-Za-z0-9-]+)\*\*", text, flags=re.M)


def rows_from(spine_text: str, a4_text: str) -> tuple[list[str], list[str]]:
    """(the inventory, its errors): the spine's rows, V-M6 INCLUDED (r2, B2), plus the A4 engine rows."""
    errs = []
    spine = spine_rows(spine_text)
    a4 = set(spine_rows(a4_text))
    if SELF_ROW not in spine:
        errs.append(f"{SELF_ROW}: not defined in {SPINE_VALIDATION.name}: the registry's own row is gone")
    missing_a4 = [r for r in A4_ENGINE_ROWS if r not in a4]
    if missing_a4:
        errs.append(f"A4 engine rows not defined in {A4_VALIDATION.name}: {missing_a4}")
    rows = spine + [r for r in A4_ENGINE_ROWS if r in a4]
    if len(rows) != len(set(rows)):
        errs.append("a V-row id is defined twice")
    return rows, errs


def expected_rows() -> list[str]:
    rows, errs = rows_from(SPINE_VALIDATION.read_text(encoding="utf-8"), A4_VALIDATION.read_text(encoding="utf-8"))
    assert errs == [], errs
    return rows


def control_ids(registry: dict[str, Row], leg: str | None = None) -> list[str]:
    """The distinct node ids the live rows name (one test may serve two rows; it runs once); `leg`: only the rows
    that leg owns."""
    seen: dict[str, None] = {}
    for row in registry.values():
        if row.state == LIVE and (leg is None or row.leg == leg):
            for c in row.controls:
                seen.setdefault(c, None)
    return list(seen)


def expected_cases(control: str, cases: dict[str, tuple[str, ...]]) -> set[str]:
    ids = cases.get(control)
    return {control} if ids is None else {f"{control}[{i}]" for i in ids}


def self_tests(path: Path = Path(__file__)) -> set[str]:
    """Every `test_control_*` this module defines: each is one of V-M6's negative controls."""
    return {t for t in defined_tests(path) if t.startswith("test_control_")}


def lean_leg_wiring(repo: Path = REPO) -> dict[str, bool]:
    """Whether each frozen-pipeline file invokes the Lean leg (names `tests/lean_leg`)."""
    return {f: (repo / f).is_file() and LL.rstrip("/") in (repo / f).read_text(encoding="utf-8")
            for f in LEAN_LEG_WIRING}


def check_legs(registry: dict[str, Row], pins: dict, repo: Path = REPO, runner: str = LEAN_RUNNER,
               wiring: dict[str, bool] | None = None) -> list[str]:
    """The leg bookkeeping (e11ctl3): each live row on a known leg, each control under its leg's root and owned by
    one leg, the Lean leg's rows / controls pinned, its runner defined, its pipeline wiring as pinned."""
    errs = []
    owner: dict[str, str] = {}
    for r, row in registry.items():
        if row.leg not in LEG_ROOT:
            errs.append(f"{r}: unknown leg {row.leg!r}")
            continue
        if row.state != LIVE:
            if row.leg != PIP:
                errs.append(f"{r}: {row.state} on the {row.leg} leg (only a live row is owned by a leg)")
            continue
        for c in row.controls:
            for leg, root in LEG_ROOT.items():
                if c.startswith(root) and leg != row.leg:
                    errs.append(f"{r}: {c} lives under the {leg} leg's root {root}, but the row is owned by the "
                                f"{row.leg} leg (it would run where its prerequisites are not provisioned)")
            if not c.startswith(LEG_ROOT[row.leg]):
                errs.append(f"{r}: {c} is not under the {row.leg} leg's root {LEG_ROOT[row.leg]}")
            if owner.setdefault(c, row.leg) != row.leg:
                errs.append(f"{c}: named by rows on two legs ({owner[c]}, {row.leg})")
    counts = {"lean_rows": sum(1 for x in registry.values() if x.state == LIVE and x.leg == LEAN),
              "lean_controls": len(control_ids(registry, LEAN))}
    for k in ("lean_rows", "lean_controls"):
        if pins.get(k) != counts[k]:
            errs.append(f"pin {k}: registry has {counts[k]}, pinned {pins.get(k)} (a Lean-leg check added or dropped)")
    f, _, name = runner.partition("::")
    if not (repo / f).is_file() or name not in defined_tests(repo / f):
        errs.append(f"the Lean leg's registry runner {runner} is not defined: its controls would run nowhere")
    wiring = lean_leg_wiring(repo) if wiring is None else wiring
    if wiring != LEAN_LEG_WIRING:
        errs.append(f"the Lean leg's pipeline wiring changed: {wiring} != pinned {LEAN_LEG_WIRING} (flip the pin in "
                    "the same change that wires or unwires it)")
    return errs


def check_registry(registry: dict[str, Row], rows: list[str], pins: dict, repo: Path = REPO,
                   cases: dict[str, tuple[str, ...]] | None = None, own_tests: set[str] | None = None) -> list[str]:
    """Static checks: coverage, states, owners, V-M6's own controls, case pins, pins, legs. Returns the errors (empty =
    green)."""
    cases = CASES if cases is None else cases
    own_tests = self_tests() if own_tests is None else own_tests
    errs = check_legs(registry, pins, repo)
    for r in rows:
        if r not in registry:
            errs.append(f"{r}: a V-row with no registry entry")
    for r in registry:
        if r not in rows:
            errs.append(f"{r}: a registry entry for no V-row")
    for r, row in registry.items():
        if row.state not in STATES:
            errs.append(f"{r}: unknown state {row.state!r}")
        if row.state == LIVE and not row.controls:
            errs.append(f"{r}: live with no control")
        if row.state != LIVE and row.controls:
            errs.append(f"{r}: {row.state} but names controls")
        if row.state in (PENDING, REVIEW):
            marker = OWNERS.get(row.owner)
            if marker is None:
                errs.append(f"{r}: owner {row.owner!r} is not a milestone off main")
            elif (repo / marker).exists():
                errs.append(f"{r}: owner {row.owner} has landed ({marker} exists): reclassify the row")
        if row.state in (PENDING, MISSING, REVIEW) and not row.note:
            errs.append(f"{r}: {row.state} with no reason")
    # V-M6 (r2, B2): live on exactly SELF_CONTROLS, and every test_control_* of this module is one of them
    me = registry.get(SELF_ROW)
    if me is None or me.state != LIVE or tuple(me.controls) != SELF_CONTROLS:
        errs.append(f"{SELF_ROW}: must be live on exactly its own controls {SELF_TESTS}")
    for t in sorted(own_tests - set(SELF_TESTS)):
        errs.append(f"{SELF_ROW}: {t} is a control of this module not registered under {SELF_ROW}")
    for t in sorted(set(SELF_TESTS) - own_tests):
        errs.append(f"{SELF_ROW}: its control {t} is not defined in this module")
    live_ids = control_ids(registry)
    for c in cases:
        if c not in live_ids:
            errs.append(f"{c}: a case pin for no live control")
    counts = {s: sum(1 for x in registry.values() if x.state == s) for s in STATES}
    counts["rows"] = len(registry)
    counts["controls"] = len(live_ids)
    counts["refs"] = sum(len(x.controls) for x in registry.values() if x.state == LIVE)
    counts["cases"] = sum(len(expected_cases(c, cases)) for c in live_ids)
    for k, v in pins.items():
        if k in ("lean_rows", "lean_controls"):
            continue  # check_legs
        if counts.get(k) != v:
            errs.append(f"pin {k}: registry has {counts.get(k)}, pinned {v}")
    return errs


@dev_only(*SPECS)
def test_registry_covers_every_v_row_and_matches_the_pins():
    rows = expected_rows()
    errs = check_registry(REGISTRY, rows, PINNED)
    assert errs == [], "\n".join(errs)
    n = PINNED[LIVE] + PINNED[MISSING]
    print(f"[M6 registry] rows={len(rows)} in-scope={n} live={PINNED[LIVE]} missing={PINNED[MISSING]} "
          f"pending={PINNED[PENDING]} review={PINNED[REVIEW]} controls={PINNED['controls']} cases={PINNED['cases']}")
    by_leg = {leg: [r for r, x in REGISTRY.items() if x.state == LIVE and x.leg == leg] for leg in LEG_ROOT}
    print(f"[M6 registry] legs: pip rows={len(by_leg[PIP])} controls={len(control_ids(REGISTRY, PIP))}; "
          f"lean rows={len(by_leg[LEAN])} ({', '.join(by_leg[LEAN])}) controls={len(control_ids(REGISTRY, LEAN))}; "
          f"lean leg wired: {LEAN_LEG_WIRING}")


def defined_tests(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def test_every_registered_control_names_a_defined_test():
    errs = []
    cache: dict[str, set[str]] = {}
    for c in control_ids(REGISTRY):
        f, _, name = c.partition("::")
        p = REPO / f
        if not p.is_file():
            errs.append(f"{c}: no such file")
            continue
        if name not in cache.setdefault(f, defined_tests(p)):
            errs.append(f"{c}: no such test function")
    assert errs == [], "\n".join(errs)


# ---------------------------------------------------------------------------------------------- the live run
@dataclass(frozen=True)
class Outcome:
    nodeid: str
    status: str  # passed | failed | error | skipped | xfailed | xpassed


# r2 (B3): pytest's own per-phase outcome, recorded in the child by this plugin (one JSON line per report, flushed, so
# a child killed by the cap still leaves what ran). `wasxfail` is set on an xfail (skipped) AND on a non-strict XPASS
# (passed); a strict XPASS is reported `failed` by pytest itself.
OUTCOME_PLUGIN = '''\
import json, os
_PATH = os.environ["PYTHSCRIBE_M6_OUTCOMES"]
def pytest_runtest_logreport(report):
    with open(_PATH, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"nodeid": report.nodeid, "when": report.when, "outcome": report.outcome,
                             "wasxfail": hasattr(report, "wasxfail")}) + "\\n")
'''


def fold_reports(lines: list[dict]) -> list[Outcome]:
    """One status per node id from its setup / call / teardown reports (the worst wins)."""
    by: dict[str, list[dict]] = {}
    for d in lines:
        by.setdefault(d["nodeid"], []).append(d)
    out = []
    for nodeid, reps in by.items():
        st = None
        for d in reps:
            if d["outcome"] == "failed":
                st = "failed" if d["when"] == "call" else "error"
                break
        if st is None:
            sk = [d for d in reps if d["outcome"] == "skipped"]
            call = [d for d in reps if d["when"] == "call"]
            if sk:
                st = "xfailed" if sk[0]["wasxfail"] else "skipped"
            elif not call:
                st = "error"  # set up, never called
            else:
                st = "xpassed" if call[0]["wasxfail"] else "passed"
        out.append(Outcome(nodeid, st))
    return out


def judge(controls: list[str], outcomes: list[Outcome], cases: dict[str, tuple[str, ...]] | None = None) -> list[str]:
    """Each registered node id must have run EXACTLY its pinned cases (r2, B1), and every one of them passed."""
    cases = CASES if cases is None else cases
    errs = []
    for c in controls:
        mine = {o.nodeid: o for o in outcomes if o.nodeid == c or o.nodeid.startswith(c + "[")}
        if not mine:
            errs.append(f"{c}: never ran (uncollected or deselected): the control is not live")
            continue
        want = expected_cases(c, cases)
        for n in sorted(want - set(mine)):
            errs.append(f"{n}: a pinned case never ran (deselected, deleted or renamed): the control shrank")
        for n in sorted(set(mine) - want):
            errs.append(f"{n}: a case not in the pin (re-pin CASES deliberately)")
        for n, o in sorted(mine.items()):
            if o.status != "passed":
                errs.append(f"{n}: {o.status}: the control did not go RED under its mutation")
    return errs


def run_controls(controls: list[str], workdir: Path, cwd: Path = REPO, timeout: int = 3600) -> tuple[int, str, list]:
    """ONE capped pytest child over the named controls, oracle required, outcomes from the plugin above."""
    plug = workdir / "m6plugin"
    plug.mkdir(parents=True, exist_ok=True)
    (plug / "m6_outcomes.py").write_text(OUTCOME_PLUGIN, encoding="utf-8")
    log_path = workdir / "outcomes.jsonl"
    log_path.unlink(missing_ok=True)
    env = os.environ | {"PYTHSCRIBE_REQUIRE_ORACLE": "1", "PYTHSCRIBE_M6_OUTCOMES": str(log_path),
           "PYTHONPATH": os.pathsep.join([str(plug)] + [p for p in [os.environ.get("PYTHONPATH")] if p])}
    env.pop("PYTEST_ADDOPTS", None)
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "tmp_path_retention_policy=failed",
           "-p", "m6_outcomes", "--rootdir", str(cwd), *controls]
    rc, out, err = spawn.run_capped(cmd, cwd=str(cwd), env=env, timeout=timeout, limit=4 << 30,
                                    out_limit=16 << 20)
    lines = []
    if log_path.is_file():
        lines = [json.loads(x) for x in log_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    return rc, out + err, fold_reports(lines)


def test_every_registered_control_is_red_under_its_mutation(tmp_path):
    """The pip leg: every control the pip leg owns. The Lean leg's (V-L3 / V-L4) are re-run by LEAN_RUNNER where
    Lean is provisioned; `check_legs` keeps them from being dropped from both."""
    controls = control_ids(REGISTRY, PIP)
    assert len(controls) == PINNED["controls"] - PINNED["lean_controls"]
    assert set(controls) | set(control_ids(REGISTRY, LEAN)) == set(control_ids(REGISTRY))
    # this module's own controls that read the specs are not in a published tree (dev_only)
    gone = {c for c, t in zip(SELF_CONTROLS, SELF_TESTS) if globals()[t] is None}
    controls = [c for c in controls if c not in gone]
    rc, log, outcomes = run_controls(controls, tmp_path)
    errs = judge(controls, outcomes)
    red = [c for c in controls if not judge([c], outcomes)]
    rows_live = [r for r, x in REGISTRY.items() if x.state == LIVE and x.leg == PIP]
    rows_red = [r for r in rows_live if not judge(list(REGISTRY[r].controls), outcomes)]
    n = PINNED[LIVE] + PINNED[MISSING]
    print(f"[M6 registry] in-scope V-rows {n}: pip leg {len(rows_live)}, lean leg {PINNED['lean_rows']}")
    print(f"[M6 registry] controls red-under-mutation: {len(red)}/{len(controls)} "
          f"({len(outcomes)} cases, {PINNED['cases']} pinned); live V-rows with every control red: "
          f"{len(rows_red)}/{len(rows_live)} (pip leg; the lean leg's {PINNED['lean_rows']} rows / "
          f"{PINNED['lean_controls']} controls run in {LEAN_RUNNER.partition('::')[0]}) "
          f"(missing {PINNED[MISSING]}, pending {PINNED[PENDING]}, review {PINNED[REVIEW]})")
    assert errs == [], "\n".join(errs) + "\n--- child log tail ---\n" + log[-4000:]
    assert rc == 0, log[-4000:]


# ---------------------------------------------------------------------------------------------- V-M6's controls
@dev_only(*SPECS)
def test_control_a_shrunk_or_mutated_registry_is_red(monkeypatch):
    rows = expected_rows()
    assert check_registry(REGISTRY, rows, PINNED) == []  # the premise: the shipped registry is green
    some_live = next(r for r, x in REGISTRY.items() if x.state == LIVE and len(x.controls) > 1 and r != SELF_ROW)
    one_live = next(r for r, x in REGISTRY.items() if x.state == LIVE and r != SELF_ROW)
    dropped = dict(REGISTRY)
    dropped.pop(one_live)
    mutants = {
        "empty registry": ({}, rows),
        "one row dropped": (dropped, rows),
        "one control dropped": ({**REGISTRY, some_live: replace(REGISTRY[some_live],
                                                                  controls=REGISTRY[some_live].controls[1:])}, rows),
        "a live row moved to pending": ({**REGISTRY, one_live: pending("M1b", "moved to dodge the run")}, rows),
        "a live row moved to missing": ({**REGISTRY, one_live: missing("moved to dodge the run")}, rows),
        "a live row with no control": ({**REGISTRY, one_live: Row(LIVE, ())}, rows),
        "an entry for no V-row": ({**REGISTRY, "V-ZZ-9": live(DE + "test_oracle_pins.py::test_perturbation_control")},
                                  rows),
        "a V-row added to validation.md with no entry": (REGISTRY, rows + ["V-NEW-1"]),
    }
    for name, (reg, rs) in mutants.items():
        assert check_registry(reg, rs, PINNED), f"the registry check stayed GREEN on: {name}"
    # r2 (B1): a case pin dropped / shrunk / pointing at no live control
    some_param = next(iter(CASES))
    for name, cs in {"a case pin dropped": {k: v for k, v in CASES.items() if k != some_param},
                     "a case pin shrunk": {**CASES, some_param: CASES[some_param][1:]},
                     "a case pin for no control": {**CASES, DE + "test_x.py::test_gone": ("a",)}}.items():
        assert check_registry(REGISTRY, rows, PINNED, cases=cs), f"the registry check stayed GREEN on: {name}"
    # a pending row whose owner has landed (its marker path exists) must be reclassified
    monkeypatch.setitem(OWNERS, "M5b", "tests/pythscribe/data_engine/test_controls_registry.py")  # an owner with pending rows
    assert any("has landed" in e for e in check_registry(REGISTRY, rows, PINNED)), "a landed owner stayed GREEN"


@dev_only(*SPECS)
def test_control_v_m6_removed_or_its_controls_dropped_is_red():
    """r2 (B2): V-M6 is in its own inventory. Deleting its row from validation.md, moving it off live, dropping one of
    its controls from the registry, deleting one of its control functions, or adding an unregistered test_control_* to
    this module: each is RED."""
    spine = SPINE_VALIDATION.read_text(encoding="utf-8")
    a4 = A4_VALIDATION.read_text(encoding="utf-8")
    rows, errs = rows_from(spine, a4)
    assert errs == [] and SELF_ROW in rows and len(rows) == PINNED["rows"]  # the premise
    no_m6 = "\n".join(x for x in spine.splitlines() if not x.startswith(f"| **{SELF_ROW}**"))
    rows2, errs2 = rows_from(no_m6, a4)
    assert SELF_ROW not in rows2 and any("own row is gone" in e for e in errs2), errs2
    assert any(e.startswith(f"{SELF_ROW}: a registry entry for no V-row") for e in check_registry(REGISTRY, rows2,
                                                                                                  PINNED))
    me = REGISTRY[SELF_ROW]
    for name, reg, own in [
        ("V-M6 dropped from the registry", {k: v for k, v in REGISTRY.items() if k != SELF_ROW}, None),
        ("V-M6 moved to missing", {**REGISTRY, SELF_ROW: missing("dodge")}, None),
        ("a V-M6 control unregistered", {**REGISTRY, SELF_ROW: replace(me, controls=me.controls[1:])}, None),
        ("a V-M6 control function deleted", REGISTRY, set(SELF_TESTS[1:])),
        ("an unregistered test_control_* added", REGISTRY, set(SELF_TESTS) | {"test_control_new"}),
    ]:
        assert any(e.startswith(SELF_ROW) for e in check_registry(reg, rows, PINNED, own_tests=own)), name
    assert self_tests() == set(SELF_TESTS)


def test_control_judge_flags_every_non_red_outcome():
    c = DE + "test_x.py::test_control"
    p = DE + "test_x.py::test_param"
    cs = {p: ("a", "b", "c")}
    assert judge([c], [Outcome(c, "passed")], cs) == []
    assert judge([p], [Outcome(p + f"[{i}]", "passed") for i in "abc"], cs) == []
    for bad in ("failed", "error", "skipped", "xfailed", "xpassed"):
        assert judge([c], [Outcome(c, bad)], cs), f"judge called a {bad} control RED-under-mutation"
    assert judge([p], [Outcome(p + "[a]", "passed"), Outcome(p + "[b]", "passed"), Outcome(p + "[c]", "skipped")], cs)
    assert judge([c], [], cs), "judge accepted a control that never ran"
    assert judge([c], [Outcome(c + "_other", "passed")], cs), "judge matched a different test by prefix"
    # r2 (B1): a parametrized control that shrank to ONE passing case (the Codex witness), or grew, is RED
    errs = judge([p], [Outcome(p + "[a]", "passed")], cs)
    assert sorted(errs) == [f"{p}[b]: a pinned case never ran (deselected, deleted or renamed): the control shrank",
                            f"{p}[c]: a pinned case never ran (deselected, deleted or renamed): the control shrank"]
    assert judge([p], [Outcome(p + f"[{i}]", "passed") for i in "abcd"], cs)
    assert judge([c], [Outcome(c + "[a]", "passed")], cs), "an unpinned parametrization of a bare control"
    # r2 (B3): the fold reads pytest's outcome and wasxfail, so a non-strict XPASS is xpassed, not passed
    rep = lambda w, o, x=False: {"nodeid": c, "when": w, "outcome": o, "wasxfail": x}  # noqa: E731
    fold = lambda *r: fold_reports(list(r))[0].status  # noqa: E731
    assert fold(rep("setup", "passed"), rep("call", "passed"), rep("teardown", "passed")) == "passed"
    assert fold(rep("setup", "passed"), rep("call", "passed", True), rep("teardown", "passed")) == "xpassed"
    assert fold(rep("setup", "passed"), rep("call", "skipped", True), rep("teardown", "passed")) == "xfailed"
    assert fold(rep("setup", "skipped"), rep("teardown", "passed")) == "skipped"
    assert fold(rep("setup", "failed"), rep("teardown", "passed")) == "error"
    assert fold(rep("setup", "passed"), rep("call", "passed"), rep("teardown", "failed")) == "error"
    assert fold(rep("setup", "passed"), rep("call", "failed"), rep("teardown", "passed")) == "failed"


def test_control_the_runner_reports_a_planted_green_mutant_red(tmp_path):
    """End to end through the SAME runner and judge: a planted control whose 'mutant' leaves the property green (the
    vacuous control the registry exists to catch) fails, and so the registry reports it; a skipped one, a non-strict
    XPASS (r2, B3: the JUnit reading called it passed) and a parametrized one with a case skipped and one deleted from
    the pin's set (r2, B1) are each reported; its honest twins pass."""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "test_planted.py").write_text(
        "import pytest\n\n"
        "def prop(f):\n    return f(2) == 4\n\n"
        "def test_control_vacuous():\n    mutant = lambda x: x * 2  # equals the property at the witness\n"
        "    assert not prop(mutant)\n\n"
        "def test_control_honest():\n    mutant = lambda x: x + 3\n    assert not prop(mutant)\n\n"
        "@pytest.mark.skip(reason='planted')\ndef test_control_skipped():\n    pass\n\n"
        "@pytest.mark.xfail(strict=False, reason='planted')\ndef test_control_xpass():\n"
        "    assert not prop(lambda x: x + 3)\n\n"
        "@pytest.mark.parametrize('k', [3, pytest.param(4, marks=pytest.mark.skip(reason='planted'))])\n"
        "def test_control_param(k):\n    assert not prop(lambda x: x + k)\n\n"
        "@pytest.mark.parametrize('k', [3, 5])\n"
        "def test_control_param_honest(k):\n    assert not prop(lambda x: x + k)\n",
        encoding="utf-8")
    ids = ["test_planted.py::test_control_vacuous", "test_planted.py::test_control_honest",
           "test_planted.py::test_control_skipped", "test_planted.py::test_control_xpass",
           "test_planted.py::test_control_param", "test_planted.py::test_control_param_honest",
           "test_planted.py::test_control_absent"]
    cases = {"test_planted.py::test_control_param": ("3", "4", "5"),  # `5` was deleted from the parametrization
             "test_planted.py::test_control_param_honest": ("3", "5")}
    _, log, outcomes = run_controls(ids[:6], tmp_path, cwd=proj, timeout=300)
    errs = judge(ids, outcomes, cases)
    want = ["test_planted.py::test_control_vacuous: failed",
            "test_planted.py::test_control_skipped: skipped",
            "test_planted.py::test_control_xpass: xpassed",
            "test_planted.py::test_control_param[4]: skipped",
            "test_planted.py::test_control_param[5]: a pinned case never ran",
            "test_planted.py::test_control_absent: never ran"]
    for w in want:
        assert any(e.startswith(w) for e in errs), (w, errs, log[-2000:])
    assert not any("honest" in e for e in errs), errs
    assert len(errs) == len(want), errs


@dev_only(*SPECS)
def test_control_a_lean_check_dropped_from_the_lean_leg_is_red(tmp_path):
    """e11ctl3: the pip gate cannot silently drop a Lean-leg check. Each way of losing one (the row moved to the pip
    leg, a control dropped, a control moved under the pip root, the Lean pins shrunk, a pip row moved to the Lean
    leg, the Lean leg's runner gone, the pipeline wiring changed without the pin) is RED in the static check the pip
    gate runs; the honest selection splits the live controls exactly between the two legs."""
    rows = expected_rows()
    assert check_registry(REGISTRY, rows, PINNED) == []  # the premise
    lean = sorted(control_ids(REGISTRY, LEAN))
    assert lean and all(c.startswith(LEG_ROOT[LEAN]) for c in lean)
    assert set(lean).isdisjoint(control_ids(REGISTRY, PIP))
    assert sorted(set(control_ids(REGISTRY, PIP)) | set(lean)) == sorted(control_ids(REGISTRY))
    l3, l4 = REGISTRY["V-L3"], REGISTRY["V-L4"]
    some_pip = next(r for r, x in REGISTRY.items() if x.state == LIVE and x.leg == PIP and r != SELF_ROW)
    moved = l3.controls[0].replace(LEG_ROOT[LEAN], DE)
    mutants = {
        "V-L3 moved to the pip leg": ({**REGISTRY, "V-L3": replace(l3, leg=PIP)}, PINNED),
        "V-L4 moved to the pip leg, pins edited to match": ({**REGISTRY, "V-L4": replace(l4, leg=PIP)},
                                                            {**PINNED, "lean_rows": 1, "lean_controls": 4}),
        "a lean control dropped": ({**REGISTRY, "V-L3": replace(l3, controls=l3.controls[1:])}, PINNED),
        "a lean control moved under the pip root": ({**REGISTRY, "V-L3": replace(l3, controls=(moved,) +
                                                                              l3.controls[1:])}, PINNED),
        "the lean pins shrunk": (REGISTRY, {**PINNED, "lean_controls": 0}),
        "a pip row moved to the lean leg": ({**REGISTRY, some_pip: replace(REGISTRY[some_pip], leg=LEAN)}, PINNED),
        "an unknown leg": ({**REGISTRY, "V-L4": replace(l4, leg="ci")}, PINNED),
    }
    for name, (reg, pins) in mutants.items():
        assert check_legs(reg, pins), f"the leg check stayed GREEN on: {name}"
    assert check_legs(REGISTRY, PINNED, runner=LL + "test_lean_leg_registry.py::test_gone"), "runner gone"
    assert check_legs(REGISTRY, PINNED, runner=LL + "no_such_file.py::" + LEAN_RUNNER.partition("::")[2])
    flipped = {k: not v for k, v in LEAN_LEG_WIRING.items()}
    assert check_legs(REGISTRY, PINNED, wiring=flipped), "the wiring changed without the pin"
    # the wiring reader itself: a planted pipeline file that names the Lean leg reads as wired
    for f in LEAN_LEG_WIRING:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("python -m pytest tests/lean_leg\n", encoding="utf-8")
    assert all(lean_leg_wiring(tmp_path).values()) and not any(lean_leg_wiring(tmp_path / "none").values())
