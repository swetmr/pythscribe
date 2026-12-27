"""The data engine's floor leg: what it runs, what it must prove, and THE verdict, shared by the in-suite runner
(`test_floor_leg.py`) and by the gate's own check after the pip suite (`scripts/pip_suite_gate.sh`).

The floor is CPython 3.12 + pandas 2.2.3 + pyarrow 20.0.0 + numpy 2.1.3 (`floor_requirements.txt`), the venv the gate
builds (`$VENV/floor`, exported as PYTHSCRIBE_FLOOR_PYTHON). The leg runs EVERY test module of this directory minus
`NOT_ON_THE_FLOOR` (each with its reason) in a child pytest on that interpreter.

Three roles, one verdict (`judge`):

* a pytest plugin (`-p floor_leg`, loaded by the child): writes what the child collected and each node's outcome to
  the file PYTHSCRIBE_FLOOR_CHILD_RESULTS names -- the completion evidence, written by the child itself;
* `check(python, results)`: re-probes the interpreter's versions and re-collects the expected node set ITSELF (a
  `--collect-only` child with the same module list), then judges the results file against them. RED unless the file
  exists, the expected set is non-empty and holds every SPOT, every expected node ran and passed (or is a pinned
  xfail), the child collected exactly the expected set and exited 0, and every pin holds;
* `session_guard(session)`: run at the END of the pip suite's session by `tests/pythscribe/conftest.py`
  (`pytest_sessionfinish`), outside the runner test: when the gate's FULL run requires the leg
  (PYTHSCRIBE_FLOOR_REQUIRED=1, set by `scripts/pip_suite_gate.sh`) in a session whose arguments cover this directory
  (`covers_the_leg`), or the session collected the runner with a results path set, it applies `check` to the gate's results file and turns the session's exit status RED. A runner
  that was skipped, emptied, or ran zero (or fewer) tests leaves no complete results: the pip gate's pytest body is RED
  whatever that test reported (and so release.sh Phase 6 and CI).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
FLOOR_ENV = "PYTHSCRIBE_FLOOR_PYTHON"
RESULTS_ENV = "PYTHSCRIBE_FLOOR_RESULTS"  # set by the gate: where the leg's child writes its results
REQUIRED_ENV = "PYTHSCRIBE_FLOOR_REQUIRED"  # set to 1 by the gate's FULL run: the session must end with a GREEN floor
RUNNER = "tests/pythscribe/data_engine/test_floor_leg.py::test_the_data_engine_suite_on_the_floor"
CHILD_RESULTS_ENV = "PYTHSCRIBE_FLOOR_CHILD_RESULTS"  # read by the plugin in the child
# what the suite's per-test fixtures set for the CALLING test (conftest `_no_jit_by_default`, `_engine_fallback_guard`). The
# child session sets both itself for each of its tests; inherited, they reach its module fixtures, which run first
CALLER_TEST_ENV = ("PYTHSCRIBE_NO_JIT", "PYTHSCRIBE_TEST_FALLBACK_LOG")
REQUIREMENTS = HERE / "floor_requirements.txt"
FLOOR_MINOR = "3.12"

# Why a module or a test does not run on the floor. Each reason names the pandas 3 (or 3.14-oracle) feature the test
# exercises BY DESIGN; the engine behaviour behind it is covered on the floor by test_floor_pandas22.py's sweeps.
PROTOCOL = ("calls pandas 3's execution-engine protocol (`Series.map(..., engine=)` with `na_action=` or keyword "
            "pass-through, `DataFrame.apply(..., engine=)` with raw / args / axis=0, `pandas.api.executors`), which "
            "pandas 2.2 does not have: its `map` rejects `engine=`, its `apply` reads any engine as numba")
KWARGS = "the oracle passes keywords through `Series.map(f, **kwargs)`, a pandas 3 API (pandas 2.2's map has none)"
STR3 = ("builds its column with pandas 3's `str` dtype (missing as nan, Arrow storage by default); the same data on "
        "pandas 2.2 is an all-missing `object` column, refused by name (D-8) and swept by test_floor_pandas22.py M3")
BULK = ("the bulk Arrow `str` result, which exists only where pandas infers a pyarrow `StringDtype` for a `str` "
        "result (pandas 3); pandas 2.2's `map` builds `object`, the row-by-row path")
KIND = ("the wrapper entry derives the kernel's kind (D-14) where the protocol is handed an element kernel; on "
        "pandas 2.2 only the wrapper exists")
CHILD = "its child process runs pandas 3's `engine=` protocol (the entry the module checks end to end)"

# mv0210b: the modules E3 and #617 added run on the floor through the protocol-neutral entries (m3_common
# `engine_map` / `engine_apply_rows` / `python_map`); these PARAMETRIZATIONS (exact node ids) are the ones whose subject
# the floor cannot run or cannot see, each with the floor node that covers the same property (or why none can).
ROW_KIND = ("the row is pandas 3's `DataFrame.apply(f, axis=1, engine=)` entry, where pandas fixes the kernel's kind "
            "(a row); the wrapper `wasm(f)(df)` that stands for it on pandas 2.2 derives the kind from the compiler's"
            " projection (D-M4-8: a refused projection reads as an element kernel, `entry-unregistered`; a refusing "
            "or absent compiler, `role-undetermined`), a loud refusal of another entry. Covered on the floor by the "
            "same tests' Series / polars / scalar rows and the frame wrapper's own floor rows "
            "(test_relprep1_version_route `wrapper_frame`, test_floor_row_attrs)")
DECORATES = ("on pandas 2.2 the call decorates the function (`@wasm`: `_static.locate`), which refuses, loudly "
             "(`StaticDecorationError`), a function whose source no longer reads as its top-level `def` (a re-coded "
             "`__code__`, another decorator's `functools.wraps` inner, a non-function callable); pandas 3's `engine=`"
             " entry builds the UDF undecorated (`udf_for`), which is the subject. Covered on the floor by the rows "
             "that decorate before the change (test_e3_verdicts `code-udf.series-admitted` / "
             "`code-udf.polars-admitted` and their `validity_token_ignored` controls)")
PROTOCOL_COUNTS = ("counts what pandas 3's `Series.map(f, engine=)` entry does (its compiler spawns, its entry name "
                   "in the report); the wrapper that stands for it on pandas 2.2 also asks the compiler for the "
                   "kernel's kind (D-M4-8) and reports `udf.series`. Covered on the floor by "
                   "test_e3fb_refusal_remembered_on_every_entry[udf.series] / [udf.polars] / [udf.scalar]")
ORACLE_312 = ("the oracle is the leg's own interpreter, and CPython 3.12 differs here from the pinned 3.14.7 the "
              "engine ports: `math.atan2` of a NaN operand returns the canonical NaN on 3.12, the operand's NaN (sign"
              " and payload) on 3.14 (`Modules/mathmodule.c` `m_atan2`); 3.14's `math.log` domain message names the "
              "operand; 3.14's deferred annotations change an annotation's symbol table. No floor node can judge it "
              "(the floor's CPython is not the oracle): covered by the same nodes on the current leg")
SPARK = ("PySpark local mode, the Spark preview's supported range: PySpark 4.x on pandas 3.0.x (docs/spark.md), which "
         "the floor's pandas 2.2 is outside of, with pyspark and a JVM session the floor does not provision. Spark's "
         "own leg is the current one; the remote transport its executors run is covered on the floor by "
         "test_remote_transport.py, test_remote_validity.py, test_remote_one_callable.py and "
         "test_remote_entry_kind.py (the same Shipment / WorkerUdf / entry-kind paths)")
PYFLINK = ("needs PyFlink and a JVM: it runs on Flink's own floor leg, the PyFlink leg (`PYTHSCRIBE_FLINK_PYTHON`: "
           "CPython 3.12 + apache-flink 2.3.0, pandas 2.2.3, pyarrow 16.1; required under PYTHSCRIBE_REQUIRE_FLINK=1), "
           "whose pins (apache-beam: pyarrow < 17) this floor venv cannot hold beside pyarrow 20. The PyFlink "
           "entry's adapters and transport run on this floor in test_flink_entry.py and test_remote_transport.py")
TWO_HOST = ("the two-host engine gate (wasmtime and both Chicory legs), driven through pandas 3's `Series.map(f, "
            "engine=)` entry and judged by scripts/pip_suite_gate.sh's marker check in the gate's own session. Its "
            "property is the compiled module's bytes and values on two wasm hosts, which the floor's pandas cannot "
            "change. Covered: the gate itself on the current leg (FULL mode); the engine's pandas 2.2 entries on the "
            "floor by test_floor_pandas22.py")
NOT_ON_THE_FLOOR: dict[str, str] = {
    "test_floor_leg.py": "the leg itself (it runs in the parent)",
    "test_e3_default_fallback.py": "the default fallback REPLAYS the user's own pandas 3 `engine=` call (the subject)",
    "test_e3_r2_findings.py": "the fallback replay of pandas 3's `__pandas_udf__` protocol calls (the subject)",
    "test_e3_r3_findings.py": "the fallback replay of pandas 3's `__pandas_udf__` protocol calls (the subject)",
    "test_oracle_pins.py": "pins the pandas 3.0.x oracle itself (`pandas.api.executors`, the protocol's signature)",
    "test_controls_registry.py": "re-runs every registered control, several of them pandas 3 protocol controls; the "
                                 "floor's own controls are in this leg",
    "test_den_notebook.py": "the notebook's cells call pandas 3's `engine=` protocol",
    "test_nanprop_sweep.py": "pins CPython 3.14.7's observations (the per-arch pin file, incl. the 3.14 `math` domain "
                             "messages) and runs its own oracle: a 3.14 artifact by design",
    "test_relprep3_route_sweep.py": "its diffkit programs run on the pinned 3.14.7 oracle, not on the leg's interpreter",
    "test_m2_admission.py": "its V-XU5-1 legs are keyed on pandas 3's default `str` storage at import time "
                            "(`pd.Series(['a']).dtype.storage`); pandas 2.2's default is `object` (M3 sweep)",
    "test_engine_b1_binding.py": "the Lean B1 binding is pinned to the CPython 3.14.7 oracle by design",
    "test_engine_b2_binding.py": "the Lean B2 binding is pinned to live pandas 3.0.x by design",
    "test_strbulk_result.py": BULK,
    "test_strbulk_sweep.py": BULK + " (it sweeps pandas 3's Arrow storages)",
    "test_m4_aot.py": PROTOCOL + " (" + CHILD + ")",
    "test_str_kernel_ops.py": PROTOCOL + " (every value, fuel, speed and control cell is a `Series.map(f, engine=wasm)` "
                              "call; the string lanes it compiles run on the floor through test_a4e_* and the floor "
                              "sweeps)",
    "test_a4e_cells.py::test_spot_selected_operand_through_intermediates": STR3,
    "test_a4e_cells.py::test_control_nan_as_none_is_red": STR3,
    "test_a4e_cells.py::test_control_operand_collapsed_is_red": STR3,
    "test_a4e_exit.py::test_series_map_engine_equals_python": PROTOCOL,
    "test_a4e_memory.py::test_an_accumulated_str_result_is_capped_loudly": KWARGS,
    "test_a4e_memory.py::test_the_cap_refusal_names_the_row_that_crossed_inside_a_chunk": KWARGS,
    "test_a4e_memory.py::test_control_uncapped_result_mutant_is_red": KWARGS,
    "test_a4e_no_pyarrow.py::test_a4e_exit_without_pyarrow_and_without_node": CHILD,
    "test_a4e_result.py::test_v_a4_12_pbt_series_map_and_apply": KWARGS,
    "test_a4e_result.py::test_control_always_fast_path_is_red_on_dtype": BULK,
    "test_a4e_result.py::test_control_generic_none_is_red_under_na_action_ignore": PROTOCOL,
    "test_a4e_result.py::test_control_offset_unrebased_is_red_at_chunk_2": KWARGS,
    "test_a4e_result.py::test_the_all_str_rule_on_series_map_every_dtype_and_na_action": PROTOCOL,
    "test_a4e_result.py::test_control_a_wrong_first_row_answer_is_red": BULK,
    "test_a4e_result.py::test_a_kernel_that_reads_like_a_row_names_its_compile_refusal": KIND,
    "test_a4e_result.py::test_numeric_engine_modules_are_byte_identical_and_the_control_is_red":
        "compares a compiler's output with pins made on the release machine; no floor package takes part",
    "test_m2_observe.py::test_k1_series_map_observation_equals_engine_python": STR3,
    "test_m3_exit_pbt.py::test_v_a2_5_series_map_engine_equals_the_oracle": PROTOCOL,
    "test_m3_exit_pbt.py::test_v_a2_5_count_gate": PROTOCOL + " (the count gate of the PBT above)",
    "test_m3_no_pyarrow.py::test_engine_end_to_end_without_pyarrow_and_without_node": CHILD,
    "test_m3_spots.py::test_skip_na_keeps_the_original_missing_object": PROTOCOL,
    "test_m3_spots.py::test_skip_control_validity_only_calls_f_on_nan": PROTOCOL,
    "test_m3_spots.py::test_assembler_controls": PROTOCOL,
    "test_m3_spots.py::test_constants_cross_and_a_raise_is_cpythons": KWARGS,
    "test_m4_fresh_venv.py::test_m4_exit_without_pyarrow_and_without_node": CHILD,
    "test_m4_ga1_engine_lane.py::test_the_k2_aot_artifact_is_gated_too": CHILD,
    "test_m4_spots.py::test_constants_bind_as_batch_constants": PROTOCOL,
    "test_m4_spots.py::test_n4_non_projection_reads_are_refused_at_compile_time": PROTOCOL,
    "test_m4_spots.py::test_n4_a_dynamic_key_is_refused": PROTOCOL,
    "test_m4_spots.py::test_fallback_covers_compile_and_admission_on_the_engine_entry": PROTOCOL,
    "test_m4_spots.py::test_fallback_carries_the_constants_and_never_covers_a_data_refusal": PROTOCOL,
    "test_m4_spots.py::test_s1_a_lambda_row_kernel_gets_the_wrapper_fallback_like_its_def_twin": PROTOCOL,
    "test_m4_spots.py::test_s1_an_unreadable_kernel_kind_is_refused_never_defaulted": PROTOCOL,
    "test_m4_spots.py::test_s2_an_alias_in_an_unprojected_form_is_refused_by_the_projection": PROTOCOL,
    "test_polars_str_entry.py::test_perf_polars_str_entry_not_above_pandas_arrow": STR3,
    "test_polars_str_entry.py::test_control_perf_per_row_view_conversion_is_red": STR3,
    "test_strbulk_memory.py::test_an_oversized_row_is_held_once": BULK,
    "test_e3_validity.py::test_control_kv_fork_token_ignored_is_red": DECORATES,
    "test_e3_validity.py::test_kv_a_wraps_decorated_function_falls_back": DECORATES,
    "test_e3_validity.py::test_kv_fork_child_reuses_records_and_sees_its_own_changes": DECORATES,
    "test_e3_validity.py::test_kv_one_observation_from_gate_to_module": DECORATES,
    "test_e3_verdicts.py::test_control_e3v_validity_token_ignored_binding_is_red": DECORATES,
    "test_e3_verdicts.py::test_e3v_the_engine_compiles_the_called_function": DECORATES,
    "test_engine_math_witnesses.py::test_the_row_replay_control": ORACLE_312,
    "test_engine_shadow_sweep.py::test_the_inventory_is_cpythons_symbol_table": ORACLE_312,
    "test_e3_fallback_contract.py::test_e3fb_a_killed_compiler_gives_no_verdict": PROTOCOL_COUNTS,
    "test_e3_fallback_contract.py::test_e3fb_fallback_report": PROTOCOL_COUNTS,
    "test_e3_fallback_contract.py::test_e3fb_strict_mode_raises_the_remembered_refusal": PROTOCOL_COUNTS,
    "test_e3_fallback_contract.py::test_e3fb_a_remembered_refusal_is_a_fresh_exception": ROW_KIND,
    "test_e3_fallback_contract.py::test_e3fb_the_compiler_fault_is_in_the_key": STR3,
    "test_e3_verdicts.py::test_e3v_oq2_only_the_given_missing_value_falls_back": STR3,
    # The Spark preview's own leg is the current one: it is tested in PySpark local mode within its documented range
    # (pandas 3.0.x, docs/spark.md "Requirements"), which the floor's pandas 2.2 is outside of. The transport its
    # executors run (`pythscribe.data.remote`: Shipment, WorkerUdf, the entry's kind) runs ON the floor in
    # test_remote_transport.py, test_remote_validity.py, test_remote_one_callable.py and test_remote_entry_kind.py.
    "test_spark_blockers.py": SPARK,
    "test_spark_kind.py": SPARK,
    "test_spark_sweep.py": SPARK,
    "test_spark_tier1.py": SPARK,
    "test_spark_tier1_guard.py": SPARK,
    # sweep18b A35: three modules the floor child could not even collect (identical on main 6d8fff4a3)
    "test_spark_helper_proof.py": SPARK + " (it imports pyspark at module level)",
    "test_n618_cell_source.py": "its rows run in a REAL Jupyter kernel (nbclient + ipykernel), which the floor venv "
                                "does not provision; the source-location authority it checks is interpreter-side "
                                "code covered by the same module on the current leg",
    "test_e11_controls.py": "its controls re-run test_m2_admission's shipped SPOTs, and importing that module reads "
                            "pandas 3's default `str` storage at import time (see test_m2_admission.py above)",
    "test_two_host.py": TWO_HOST,
    "test_flink_job.py": PYFLINK + " (every node is a local Flink job)",
    "test_remote_transport.py::test_decorated_public_syntax_with_pyflink": PYFLINK + " (it imports pyflink for "
                                                                          "the public decorator's `DataTypes`)",
}


def _cells(test: str, reason: str, ids: tuple) -> dict[str, str]:
    """`NOT_ON_THE_FLOOR` rows for exact parametrizations of `test` (`module::function`), each with `reason`."""
    return {f"{test}[{i}]": reason for i in ids}


NOT_ON_THE_FLOOR.update(_cells(
    "test_e3_verdicts.py::test_control_e3v_fault_turns_the_sweep_red", DECORATES, (
        "validity_token_ignored-code-admitted-Series.map",
        "validity_token_ignored-code-admitted-engine.apply.rows",
)))
NOT_ON_THE_FLOOR.update(_cells(
    "test_e3_verdicts.py::test_e3v_cached_verdict_matches_a_fresh_engine", DECORATES, (
        "code-Series.map-admitted",
        "code-engine.apply.rows-admitted",
)))
NOT_ON_THE_FLOOR.update(_cells(
    "test_engine_math_sweep.py::test_control_each_lowering_mutant_is_red_at_its_witness", ORACLE_312, (
        "engine_libm_nan_dropped-20",
)))
NOT_ON_THE_FLOOR.update(_cells(
    "test_engine_math_sweep.py::test_every_cell_equals_cpython", ORACLE_312, (
        "r68_cond_k1_2:math.atan2(float,float)",
        "r68_cond_k2_2:math.atan2(float,float)",
        "r68_ifexp_arg_k1_2:math.atan2(float,float)",
        "r68_ifexp_arg_k2_2:math.atan2(float,float)",
        "r68_local_k1_2:math.atan2(float,float)",
        "r68_local_k2_2:math.atan2(float,float)",
        "r68_loop_k1_2:math.atan2(float,float)",
        "r68_loop_k2_2:math.atan2(float,float)",
        "r68_param_k1_2:math.atan2(float,float)",
        "r68_param_k1_2_Float64:math.atan2(float,float)",
        "r68_param_k1_2_float32:math.atan2(float,float)",
        "r68_param_k1_2_object:math.atan2(float,float)",
        "r68_param_k2_2:math.atan2(float,float)",
        "r68_param_k2_2_float32:math.atan2(float,float)",
        "r68_param_k2_2_object:math.atan2(float,float)",
        "r69_cond_k1_2:math.atan2(int,float)",
        "r69_cond_k2_2:math.atan2(int,float)",
        "r69_ifexp_arg_k1_2:math.atan2(int,float)",
        "r69_ifexp_arg_k2_2:math.atan2(int,float)",
        "r69_local_k1_2:math.atan2(int,float)",
        "r69_local_k2_2:math.atan2(int,float)",
        "r69_loop_k1_2:math.atan2(int,float)",
        "r69_loop_k2_2:math.atan2(int,float)",
        "r69_param_k1_2:math.atan2(int,float)",
        "r69_param_k1_2_Int64:math.atan2(int,float)",
        "r69_param_k1_2_int32:math.atan2(int,float)",
        "r69_param_k1_2_object:math.atan2(int,float)",
        "r69_param_k2_2:math.atan2(int,float)",
        "r70_cond_k1_2:math.atan2(float,int)",
        "r70_cond_k2_2:math.atan2(float,int)",
        "r70_ifexp_arg_k1_2:math.atan2(float,int)",
        "r70_ifexp_arg_k2_2:math.atan2(float,int)",
        "r70_local_k1_2:math.atan2(float,int)",
        "r70_local_k2_2:math.atan2(float,int)",
        "r70_loop_k1_2:math.atan2(float,int)",
        "r70_loop_k2_2:math.atan2(float,int)",
        "r70_param_k1_2:math.atan2(float,int)",
        "r70_param_k1_2_float32:math.atan2(float,int)",
        "r70_param_k1_2_object:math.atan2(float,int)",
        "r70_param_k2_2:math.atan2(float,int)",
)))
NOT_ON_THE_FLOOR.update(_cells(
    "test_engine_math_sweep.py::test_every_composition_equals_cpython", ORACLE_312, (
        "c80_k1:math.atan2(math.sin(x), math.cos(y))",
        "c80_k2:math.atan2(math.sin(x), math.cos(y))",
)))
NOT_ON_THE_FLOOR.update(_cells(
    "test_e3_fallback_contract.py::test_control_fallback_counted_twice_is_red", ROW_KIND, (
        "engine.apply.rows projection",
)))
NOT_ON_THE_FLOOR.update(_cells(
    "test_e3_fallback_contract.py::test_control_refusal_never_cached_is_red", ROW_KIND, (
        "engine.apply.rows projection",
)))
NOT_ON_THE_FLOOR.update(_cells(
    "test_e3_fallback_contract.py::test_e3fb_refusal_remembered_on_every_entry", ROW_KIND, (
        "engine.apply.rows projection",
)))
NOT_ON_THE_FLOOR.update(_cells(
    "test_e3_identity.py::test_control_kv_compiler_identity_reduced_is_red", ROW_KIND, (
        "chmod_in_use-projection_refusal",
        "in_place-projection_refusal",
        "new_inode-projection_refusal",
        "perm_earlier-projection_refusal",
        "perm_revoked-projection_refusal",
)))
NOT_ON_THE_FLOOR.update(_cells(
    "test_e3_identity.py::test_kv_compiler_identity_distinguishes_replacements", ROW_KIND, (
        "chmod_in_use-projection_refusal",
        "in_place-projection_refusal",
        "new_inode-projection_refusal",
        "perm_earlier-projection_refusal",
        "perm_revoked-projection_refusal",
)))
# (#636's identity rows: the same projection_refusal entry; on pandas 2.2 the WARM call is already the wrapper's
# `role-undetermined` refusal, so no replacement is observable through it. Covered on the floor by the same tests'
# compile_refusal / admission / pickled_bytes / new_request cells)
NOT_ON_THE_FLOOR.update(_cells(
    "test_636_compiler_identity.py::test_636_identity_never_stale", ROW_KIND, (
        "race_prespawn-projection_refusal-python",
        "race_prespawn-projection_refusal-raise",
        "race_spawn-projection_refusal-python",
        "race_spawn-projection_refusal-raise",
        "win_in_place-projection_refusal-python",
        "win_in_place-projection_refusal-raise",
)))
NOT_ON_THE_FLOOR.update(_cells(
    "test_636_compiler_identity.py::test_control_636_discovery_unbracketed_is_red", ROW_KIND, (
        "race_perm_earlier-projection_refusal",
        "race_persistent-projection_refusal",
)))
NOT_ON_THE_FLOOR.update(_cells(
    "test_e3_verdicts.py::test_control_e3v_fault_turns_the_sweep_red", ROW_KIND, (
        "refusal_key_without_identity-compiler_inplace-refused-engine.apply.rows",
)))
NOT_ON_THE_FLOOR.update(_cells(
    "test_e3_verdicts.py::test_e3v_cached_verdict_matches_a_fresh_engine", ROW_KIND, (
        "compiler_inplace-engine.apply.rows-refused",
        "compiler_link-engine.apply.rows-refused",
        "compiler_path-engine.apply.rows-refused",
        "compiler_removed-engine.apply.rows-admitted",
        "compiler_removed-engine.apply.rows-refused",
        "nojit-engine.apply.rows-admitted",
        "nojit-engine.apply.rows-refused",
)))
NOT_ON_THE_FLOOR.update(_cells(
    "test_e3_validity.py::test_kv_provenance_generated", STR3, (
        "map-str nan-s_none",
        "rows-str nan-rs_none",
)))

DE = "tests/pythscribe/data_engine/"
FLOOR_SPOTS = (
    [DE + f"test_relprep1_version_route.py::test_the_floor_pandas_runs_compiled[{r}]"
     for r in ("wrapper_series", "pipe", "wrapper_frame")]
    + [DE + "test_relprep1_version_route.py::test_control_the_floor_spot_is_red_when_the_floor_range_is_dropped",
       DE + "test_floor_pandas22.py::test_floor_arrow_strings_equal_the_oracle",
       DE + "test_floor_pandas22.py::test_floor_object_columns_equal_the_oracle",
       DE + "test_floor_missing_kind.py::test_missing_kind_equals_engine_python_on_every_storage_and_entry",
       DE + "test_floor_row_attrs.py::test_every_name_decides_as_the_installed_pandas_on_the_jit_entries"])


# sweep18b A41: the nodes the floor child could first RUN once A35 let it collect (identical on main 6d8fff4a3, where
# the child stopped at collection); each reviewed row by row (records/sweep18b/a41_floor_review.tsv): pandas 3's
# `engine=` protocol (on pandas 2.2 `Series.map` rejects `engine=`, `DataFrame.apply` reads it as numba), pandas 3's
# `Series.map(f, **kwargs)`, and CPython 3.14's float-division message the floor's 3.12 does not print
NOT_ON_THE_FLOOR.update({
    "test_a4e_result.py::test_text_of_a_non_str_value_is_engine_text_equal_to_cpython": KWARGS,
    "test_e29d_engine_growth.py::test_engine_rows_equal_cpython_across_chunks_and_pages": PROTOCOL,
    "test_e2_composition_sweep.py::test_e2_composition_sweep_has_no_diff_and_every_refusal_is_routed": PROTOCOL,
    "test_e2_format_sweep.py::test_e2_format_sweep_reduced_has_no_diff": PROTOCOL,
    "test_e2_format_sweep.py::test_e2_format_sweep_control_partial_scan_body_is_red": PROTOCOL,
    "test_e2_helper_variants.py::test_e2_helper_variants_give_pandas_outcome": PROTOCOL,
    "test_e2_helper_variants.py::test_e2_helper_variants_control_boundary_dropped_is_red": PROTOCOL,
    "test_e2_inclusion_list.py::test_e2_inclusion_list_every_admitted_entry_is_established": PROTOCOL,
    "test_e2_inclusion_list.py::test_e2_inclusion_list_control_restored_entry_is_red": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_series_map_equal[percent_fmt-v-float64]": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_series_map_equal[str_of_int-v-int64]": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_series_map_equal[dfmap_len_str-v-float64]": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_series_map_equal[fstr_spec-v-float64]": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_series_map_equal[fstr_int_spec-v-int64]": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_series_map_equal[len_fstr-v-float64]": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_series_map_equal[str_eq-v-int64]": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_series_map_equal[fstr_lt-v-float64]": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_series_map_equal[fold_opt-v-float64]": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_row_kernels_equal_on_the_numpy_scalar": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_row_repr_is_the_keyed_refusal": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_control_b_numpy_repr_admitted_is_red": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_slot_format_field_is_the_keyed_refusal": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_control_c_slot_rule_dropped_is_red": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_ordered_fields_and_the_raising_field": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_text_int_floordiv_is_routed": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_scalar_raise_is_replayed_once[raise]": ORACLE_312,
    "test_e2_numeric_text.py::test_e2_scalar_raise_is_replayed_once[None]": ORACLE_312,
    "test_e2_numeric_text.py::test_e2_control_e_lane_only_rule_refuses": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_control_a_codec_unlinked_refuses": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_bounded_memory_numeric_signature": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_pip_helper_call_is_the_keyed_refusal": PROTOCOL,
    "test_e2_numeric_text.py::test_e2_numeric_helper_builds_text": PROTOCOL,
    "test_e2_scalar_boundary.py::test_e2_big_int_refusals_carry_the_bounded_diagnostic[python]": PROTOCOL,
    "test_e2_scalar_boundary.py::test_e2_big_int_refusals_carry_the_bounded_diagnostic[raise]": PROTOCOL,
})


# sweep18b A41, second pass: the nodes of the 13 modules whose first full child run was cut by a full disk, re-run on a
# clean disk and then one node at a time with the release and test-faults binaries (records/sweep18b/
# a41_floor_review2.tsv). Every one is pandas 3's `engine=` protocol (on pandas 2.2 `Series.map` rejects `engine=`,
# `DataFrame.apply` reads it as numba), but one, which runs a real Jupyter kernel. A function key means every collected
# parametrization of it is such a node; the three exact cells are the only failing parametrizations of theirs.
JUPYTER = "runs a REAL Jupyter kernel (nbformat + nbclient + ipykernel), which the floor venv does not provision"
NOT_ON_THE_FLOOR.update({
    "test_e2_two_nan_rule.py::test_the_signalling_axis_carries_the_windows_remainder_finding": PROTOCOL,
    "test_e2_two_nan_rule.py::test_control_exact_judge_fails_the_witness_kernel_on_the_windows_facts": PROTOCOL,
    "test_e2_two_nan_rule.py::test_control_planted_engine_fails_the_witness_kernel_on_every_host": PROTOCOL,
    "test_e2_two_nan_rule.py::test_the_remainder_kernel_is_exact_here_and_not_established_on_windows": PROTOCOL,
    "test_e2_two_nan_rule.py::test_the_witness_kernel_is_established_on_every_host_with_its_two_nan_cells_documented": PROTOCOL,
    "test_e5_rows_source.py::test_a_builtin_shadowing_def_stays_the_g_a1_refusal": PROTOCOL,
    "test_e5_rows_source.py::test_a_cell_edited_after_it_ran_stays_refused": PROTOCOL,
    "test_e5_rows_source.py::test_a_cell_kernel_with_an_import_compiles": PROTOCOL,
    "test_e5_rows_source.py::test_a_float_range_bound_raises_cpythons_typeerror": PROTOCOL,
    "test_e5_rows_source.py::test_a_helper_read_only_in_nested_code_is_observed": PROTOCOL,
    "test_e5_rows_source.py::test_a_helper_that_cannot_be_source_checked_is_refused_loudly": PROTOCOL,
    "test_e5_rows_source.py::test_a_kernel_whose_globals_are_not_a_dict_compiles_no_helper": PROTOCOL,
    "test_e5_rows_source.py::test_a_kernel_with_helpers_compiles_and_equals": PROTOCOL,
    "test_e5_rows_source.py::test_a_numpy_error_state_is_cpythons_answer": PROTOCOL,
    "test_e5_rows_source.py::test_a_one_statement_cell_edited_after_it_ran_stays_refused": PROTOCOL,
    "test_e5_rows_source.py::test_a_stale_helper_file_is_refused_and_its_control_is_red": PROTOCOL,
    "test_e5_rows_source.py::test_an_int_range_bound_is_unchanged": PROTOCOL,
    "test_e5_rows_source.py::test_another_modules_helper_never_compiles_with_this_modules_names": PROTOCOL,
    "test_e5_rows_source.py::test_every_rebinding_route_is_cpythons_answer": PROTOCOL,
    "test_e5_rows_source.py::test_int_under_float64_controls_are_red[d1_int_under_float_refused-refuse]": PROTOCOL,
    "test_e5_rows_source.py::test_int_under_float64_one_row_at_a_time": PROTOCOL,
    "test_e5_rows_source.py::test_int_under_float64_pins_pandas_rounding": PROTOCOL,
    "test_e5_rows_source.py::test_int_under_float64_rows_equal_engine_python": PROTOCOL,
    "test_e5_rows_source.py::test_masked_int_under_masked_float_stays_refused": PROTOCOL,
    "test_e5_rows_source.py::test_numpy_float_power_is_refused_and_the_fallback_is_cpythons": PROTOCOL,
    "test_e5_rows_source.py::test_numpy_int_power_stays_refused_or_equal": PROTOCOL,
    "test_e5_rows_source.py::test_the_cell_bind_control_is_red": PROTOCOL,
    "test_e5_rows_source.py::test_the_float_range_controls_are_red": PROTOCOL,
    "test_e5_rows_source.py::test_the_helper_observation_control_is_red": PROTOCOL,
    "test_e5_rows_source.py::test_the_issue_cell_through_a_jupyter_kernel": JUPYTER,
    "test_e5_rows_source.py::test_the_numpy_error_state_control_is_red": PROTOCOL,
    "test_e9_parse_sweep.py::test_e9_parse_sweep_tiny_has_no_diff": PROTOCOL,
    "test_helper_unit_rows.py::test_a_helper_calling_a_rebound_kernel_name_is_cpythons": PROTOCOL,
    "test_helper_unit_rows.py::test_a_helpers_private_builtin_rebound_after_warming_is_cpythons": PROTOCOL,
    "test_helper_unit_rows.py::test_a_numpy_int_reaching_a_helpers_floor_is_refused_with_its_key": PROTOCOL,
    "test_helper_unit_rows.py::test_a_numpy_power_reaching_a_helper_is_refused_with_its_key": PROTOCOL,
    "test_helper_unit_rows.py::test_a_same_code_copy_of_the_kernel_under_its_name_is_refused_loudly": PROTOCOL,
    "test_helper_unit_rows.py::test_a_value_decided_helper_still_compiles_with_numpy_fields": PROTOCOL,
    "test_helper_unit_rows.py::test_generated_helper_rows_are_cpythons_answer": PROTOCOL,
    "test_inventory_authenticity_640.py::test_a_resealed_cached_module_is_refused": PROTOCOL,
    "test_inventory_authenticity_640.py::test_an_unauthenticated_record_falls_back_under_auto_and_raises_when_explicit": PROTOCOL,
    "test_inventory_integrity_634.py::test_a_marker_that_is_not_a_regular_file_is_no_test_build": PROTOCOL,
    "test_inventory_integrity_634.py::test_a_release_install_honours_no_fault_whatever_the_program_rebinds": PROTOCOL,
    "test_inventory_integrity_634.py::test_a_tampered_cached_module_is_refused": PROTOCOL,
    "test_inventory_integrity_634.py::test_a_test_build_still_honours_its_fault": PROTOCOL,
    "test_inventory_integrity_634.py::test_control_the_os_path_marker_read_admits_the_replaced_binding": PROTOCOL,
    "test_inventory_source_634.py::test_a_module_loaded_while_the_gate_had_no_inventory_is_gated_by_its_own_record": PROTOCOL,
    "test_inventory_source_634.py::test_a_module_whose_record_differs_from_the_gates_is_refused": PROTOCOL,
    "test_inventory_source_634.py::test_a_shadow_is_refused_before_the_compilers_refusal": PROTOCOL,
    "test_inventory_source_634.py::test_control_the_in_process_inventory_admits_the_replaced_binding": PROTOCOL,
    "test_inventory_source_634.py::test_every_python_writable_inventory_input_leaves_the_kernel_refused": PROTOCOL,
    "test_n618_transitions.py::test_n618_refusal_lifecycle_transitions": PROTOCOL,
    "test_remote_helper_rows.py::test_closure_rows": PROTOCOL,
    "test_remote_helper_rows.py::test_control_helper_proof_dropped_is_red": PROTOCOL,
    "test_remote_helper_rows.py::test_generated_rows_are_cpythons_answer_and_the_local_twins": PROTOCOL,
    "test_remote_helper_rows.py::test_wasm_decorated_kernel_rows": PROTOCOL,
    "test_str_kind_rejection.py::test_control_a_wrong_kind_rejection_turns_value_cells_red": PROTOCOL,
    "test_str_kind_rejection.py::test_control_the_class_recomputed_per_search_exceeds_the_fuel_ceiling": PROTOCOL,
    "test_str_kind_rejection.py::test_control_the_dropped_kind_rejection_exceeds_the_fuel_ceiling": PROTOCOL,
    "test_str_kind_rejection.py::test_str_kind_issue_witness_is_linear": PROTOCOL,
    "test_str_kind_rejection.py::test_str_kind_kernels_equal_cpython_on_the_generated_catalogue[pandas str]": PROTOCOL,
    "test_str_kind_rejection.py::test_str_kind_kernels_equal_cpython_on_the_generated_catalogue[pandas string[pyarrow]]": PROTOCOL,
    "test_str_kind_rejection.py::test_str_kind_repeated_search_stays_linear": PROTOCOL,
    "test_str_kind_rejection.py::test_str_kind_wider_needle_rejected_before_searching": PROTOCOL,
})

# sweep18b A41, third pass (pip8's full child, the first with no disk fault): the leg judges a skip RED, and this cell
# skips by design on every interpreter (test_cdata_release_sweep.py: the injected native arm hides the probe by itself,
# so only the provided-stub variant of that arm is a control; the current leg's skip is on tests/pythscribe/
# skip_allowlist.json)
NOT_ON_THE_FLOOR["test_cdata_release_sweep.py::test_cdata_release_sweep_platform_gate_vacuity_goes_red"
                 "[native_injected-simulation_blocks_nothing]"] = (
    "skips by design on every interpreter (the injected native arm makes the probe absent by itself)")

# The per-host record of CPython's outcomes was written by CPython 3.14.7 with numpy 2.5 and is compared, row for row,
# with the interpreter that runs the test. The floor's 3.12.14 with numpy 2.1.3 answers 568 of the 28,360 rows otherwise
# on Windows (560 `math.atan2` rows with a NaN; 8 `float ** np.int64` rows, a signalling NaN to the power 0), where the
# pinned 3.14.7 answers all of them as recorded: the version decides these bits, not the host.
RECORD_314 = ("compares CPython 3.14.7's recorded outcomes with the leg's own interpreter; 3.12 answers `math.atan2` of a "
              "NaN, and numpy 2.1.3 a signalling NaN `** np.int64(0)`, with other bits. Covered by the same nodes on "
              "the current leg, on the interpreter the record was made with")
NOT_ON_THE_FLOOR.update({
    "test_host_outcomes.py::test_this_hosts_record_is_what_cpython_and_numpy_return_here": RECORD_314,
    "test_host_outcomes.py::test_control_a_planted_row_with_the_other_hosts_bits_is_red": RECORD_314,
    "test_host_outcomes.py::test_control_a_stale_record_is_red": RECORD_314,
    "test_e2_two_nan_rule.py::test_control_one_nan_cell_with_a_flipped_result_bit_is_red[math.atan2-linux-x86_64]": ORACLE_312,
    "test_e2_two_nan_rule.py::test_control_one_nan_cell_with_a_flipped_result_bit_is_red[math.atan2-windows-x86_64]": ORACLE_312,
})


def pins(path: Path = REQUIREMENTS) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            name, _, ver = line.partition("==")
            assert ver, f"{path.name}: {line!r} is not an exact pin"
            out[name.strip().lower()] = ver.strip()
    return out


def floor_modules() -> list[str]:
    """Every test module of this directory but the whole modules NOT_ON_THE_FLOOR names."""
    mods = sorted(p.name for p in HERE.glob("test_*.py"))
    unknown = sorted({k.split("::")[0] for k in NOT_ON_THE_FLOOR} - set(mods))
    assert not unknown, f"NOT_ON_THE_FLOOR names modules that do not exist: {unknown}"
    return [DE + m for m in mods if m not in NOT_ON_THE_FLOOR]


def excluded(nodeid: str) -> bool:
    """Does NOT_ON_THE_FLOOR name the node `nodeid`: its whole module, its test function (every parametrization of
    exactly that function), or exactly that parametrization? Exact, never a prefix: pytest's `--deselect` matches node
    id PREFIXES, under which `module::test_f` would also drop a sibling `module::test_f_more` it does not name."""
    if not nodeid.startswith(DE):
        return False
    key = nodeid[len(DE):]
    return key in NOT_ON_THE_FLOOR or key.split("::")[0] in NOT_ON_THE_FLOOR or key.split("[")[0] in NOT_ON_THE_FLOOR


def stale_cells(collected: list[str]) -> list[str]:
    """The parametrized keys (`module::test[id]`) of NOT_ON_THE_FLOOR that name no node of `collected` (stale)."""
    have = set(collected)
    return sorted(k for k in NOT_ON_THE_FLOOR if "[" in k and DE + k not in have)


VERSIONS_PROBE = ("import json, platform\nfrom importlib.metadata import version\n"
                  "print(json.dumps({'python': platform.python_version(), "
                  "'dists': {n: version(n) for n in __import__('sys').argv[1:]}}))")


def _spawn():
    sys.path.insert(0, str(REPO / "tests"))
    try:
        from conformance import spawn  # the ONE capped spawner
    finally:
        sys.path.pop(0)
    return spawn


def probe(py: str, names: list[str]) -> dict:
    rc, out, err = _spawn().run_capped([py, "-I", "-c", VERSIONS_PROBE, *names], timeout=120)
    assert rc == 0, err[-2000:]
    return json.loads(out.strip().splitlines()[-1])


def child_env(results: Path) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTEST_ADDOPTS", "PYTHONPATH", FLOOR_ENV, RESULTS_ENV, REQUIRED_ENV, *CALLER_TEST_ENV)}
    env.update(PYTHONPATH=os.pathsep.join([str(REPO), str(HERE)]), PYTHSCRIBE_REQUIRE_ORACLE="1")
    env[CHILD_RESULTS_ENV] = str(results)
    return env


def child_cmd(py: str, *extra: str) -> list[str]:
    """The child pytest over the floor set, with this module as its results plugin."""
    mods = floor_modules()
    assert mods, "the floor leg selects no module"  # (pytest with no path would collect the whole repository)
    return [py, "-m", "pytest", *mods, "-p", "floor_leg", "-q",
            "-p", "no:cacheprovider", "-o", "tmp_path_retention_policy=failed", *extra]


def run_child(py: str, results: Path, *extra: str, timeout: int = 5400) -> tuple[int, str]:
    rc, out, err = _spawn().run_capped(child_cmd(py, *extra), cwd=str(REPO), env=child_env(results),
                                       timeout=timeout, limit=6 << 30, out_limit=64 << 20)
    return rc, out + err


def expected_nodes(py: str, scratch: Path) -> list[str]:
    """The floor set as the floor interpreter collects it, computed here, independently of any run."""
    f = scratch / "floor-expected.json"
    f.unlink(missing_ok=True)
    rc, out = run_child(py, f, "--collect-only", timeout=600)
    data = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    assert rc == 0 and data.get("collected") is not None, f"the floor set could not be collected (rc {rc}):\n{out[-3000:]}"
    return data["collected"]


def judge(versions: dict, want: dict[str, str], rc: int, report: dict[str, str], expected: list[str],
          collected: list[str] | None = None) -> list[str]:
    """THE verdict of the floor leg (empty = GREEN). `report` is {node: outcome} from the child that ran, `expected` the
    floor set collected independently of that run, `collected` what the child itself collected."""
    bad = []
    if ".".join(str(versions.get("python", "")).split(".")[:2]) != FLOOR_MINOR:
        bad.append(f"the leg's interpreter is CPython {versions.get('python')}, not {FLOOR_MINOR}")
    got = {k.lower(): v for k, v in versions.get("dists", {}).items()}
    for name, ver in want.items():
        if got.get(name) != ver:
            bad.append(f"{name} {got.get(name)} is installed where the floor pins {ver}")
    if rc != 0:
        bad.append(f"the floor suite exited {rc}")
    if not expected:
        bad.append("the floor set is empty (zero tests expected)")
    if not report:
        bad.append("the floor suite reported no test")
    if collected is not None and sorted(collected) != sorted(expected):
        bad.append(f"the child collected {len(collected)} nodes where the floor set has {len(expected)} "
                   f"(missing {sorted(set(expected) - set(collected))[:5]}, extra {sorted(set(collected) - set(expected))[:5]})")
    for node in FLOOR_SPOTS:
        if node not in expected:
            bad.append(f"floor SPOT {node} is not in the floor set")
    for node in expected:
        if report.get(node) not in ("passed", "xfailed"):
            bad.append(f"{report.get(node, 'not run')}: {node}")
    for node, kind in sorted(report.items()):
        if node not in expected and kind not in ("passed", "xfailed"):
            bad.append(f"{kind}: {node} (outside the floor set)")
    for node in FLOOR_SPOTS:
        if report.get(node) != "passed":
            bad.append(f"floor SPOT {node} did not pass ({report.get(node, 'not run')})")
    return bad


def check(py: str | None, results: Path, scratch: Path | None = None) -> list[str]:
    """The gate's verdict on a finished floor run: the results file the child wrote, against versions and an expected
    set this function computes itself."""
    if not py or not Path(py).is_file():
        return [f"the floor interpreter {py!r} is not in place ({FLOOR_ENV})"]
    if not results.is_file():
        return [f"no floor results at {results}: the floor leg did not run (skipped, emptied, or never reached its child)"]
    try:
        data = json.loads(results.read_text(encoding="utf-8"))
    except ValueError as e:
        return [f"the floor results at {results} are unreadable: {e}"]
    want = pins()
    versions = probe(py, sorted(want))
    expected = expected_nodes(py, scratch or results.parent)
    return judge(versions, want, data.get("exitstatus", -1), data.get("results") or {}, expected, data.get("collected"))


# ------------------------------------------------------------------------------- the child's results plugin
_STATE: dict = {"collected": None, "phases": {}}


def pytest_collection_modifyitems(config, items):
    """The child drops exactly the nodes NOT_ON_THE_FLOOR names (`excluded`), reported as deselected."""
    drop = [it for it in items if excluded(it.nodeid)]
    if drop:
        keep = [it for it in items if not excluded(it.nodeid)]
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


def pytest_collection_finish(session):
    _STATE["collected"] = [item.nodeid for item in session.items]


def pytest_runtest_logreport(report):
    _STATE["phases"].setdefault(report.nodeid, []).append(
        (report.when, report.outcome, hasattr(report, "wasxfail")))


def outcome_of(phases: list) -> str:
    """One node's outcome from its (when, outcome, wasxfail) phase reports: failed (its call failed), error (its setup
    or teardown failed), xfailed (a pinned expected failure), skipped, or passed."""
    if any(o == "failed" for w, o, _ in phases):
        return "failed" if any(w == "call" and o == "failed" for w, o, _ in phases) else "error"
    for w, o, x in phases:
        if o == "skipped":
            return "xfailed" if x else "skipped"
    return "passed" if any(w == "call" and o == "passed" for w, o, _ in phases) else "error"


def pytest_sessionfinish(session, exitstatus):
    path = os.environ.get(CHILD_RESULTS_ENV)
    if path:
        results = {node: outcome_of(ph) for node, ph in _STATE["phases"].items()}
        Path(path).write_text(json.dumps({"exitstatus": int(exitstatus), "collected": _STATE["collected"],
                                          "results": results}, indent=0), encoding="utf-8")


# ------------------------------------------------------------------------- the pip suite's session guard
def covers_the_leg(config) -> bool:
    """True when the session's arguments cover the whole directory of the leg's runner (this directory, or an ancestor:
    the pip gate's `tests/pythscribe`): the gate's own session. A node id or a single file narrows a run on purpose (a
    test's own pytest child, run with the gate's environment, never owes the leg); `-k` / `--deselect` do not narrow
    the scope, so a FULL session that deselects the runner still owes it."""
    sys.path.insert(0, str(HERE.parent))
    try:
        from _collection_guard import _arg_path, _norm
    finally:
        sys.path.pop(0)
    target = [_norm(HERE)] + [_norm(a) for a in HERE.parents]
    return any((q := _arg_path(config, str(a))) is not None and _norm(q) in target for a in config.args)


def session_verdict(session) -> list[str] | None:
    """None when the session does not owe a floor run; else `check`'s verdict on the gate's results file."""
    required = os.environ.get(REQUIRED_ENV, "").strip() == "1" and covers_the_leg(session.config)
    results = os.environ.get(RESULTS_ENV)
    collected = any(it.nodeid == RUNNER for it in getattr(session, "items", ()))
    if not (required or (results and collected)):
        return None
    if not results:
        return [f"{REQUIRED_ENV}=1 but no {RESULTS_ENV}: the gate named no results file"]
    return check(os.environ.get(FLOOR_ENV), Path(results), Path(results).parent)


def session_guard(session) -> None:
    import pytest

    bad = session_verdict(session)
    if bad is None:
        return
    tr = session.config.pluginmanager.get_plugin("terminalreporter")
    write = (lambda s, **kw: tr.write_line(s, **kw)) if tr is not None else (lambda s, **kw: print(s))
    if bad:
        write("FLOOR-LEG: RED (tests/pythscribe/data_engine/floor_leg.py, checked at session end)\n  "
              + "\n  ".join(bad[:60]), red=True)
        if session.exitstatus == 0:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
    else:
        write("FLOOR-LEG: GREEN (every node of the independently collected floor set ran and passed)", green=True)
