"""THE status authority of the pip `@wasm` server path (spec 23-09-26 R-A3-5..R-A3-7, #521).

One module owns everything about a call's STATUS RECORD -- the exported `__ovf` / `__err_code` /
`__err_msg` / `__refuse` globals a kernel sets instead of returning a value:

* the code -> exception table (`ERROR_NAMES`, pinned against `bridge.rs __ERROR_NAMES`, the
  `list_buffer.mjs` copies and `pyths_hir::wasm_analysis::exception_code` by
  `tests/pythscribe/test_server_err_code_508.py`);
* `reset_status` / `read_status` (presence-guarded: `__err_code`/`__err_msg` exist only when the
  module `needs_errors`, `__ovf` only when it has the i64-exactness flag);
* the channel-R refusal-reason table (`REFUSAL_REASONS`, #493a; pinned BY VALUE against
  `crates/pyths_codegen_wasm/src/abi.rs::REFUSAL_REASONS` and the `settle_call.js` copies by the
  same test, NC20);
* `settle(rec, marshal, call_fn, write_back, fallback=None)` -- the ONE settle ORDER, the Python twin
  of the JS `settleCall` body (`crates/pyths_codegen_wasm/src/settle_call.js`):

      (entry) presence-guarded clear of __ovf / __err_code / __err_msg / __refuse, unless the
              instance's record is known clean (`StatusRecord.clean`)
      (0) args = marshal()                  pip has no JS twin: a marshal refusal propagates
      (1) raw = call_fn(args)               the ONLY try/except: a genuine engine trap
      (2)   __refuse set (channel R, #493a) -> WasmRefused naming the reason, FIRST: never the
                                               fallback, never catchable in the kernel; the
                                               ladder clears __refuse/__err_code/__ovf (S9)
            wasmtime.Trap with a trap code  -> fallback() or the named refusal (WasmTrap /
                                               FuelExhausted), NOTHING written back
      (3) __ovf set                         -> fallback() or OverflowError, NOTHING written back
      (4) write_back(); THEN raise the mapped Python exception if __err_code is set

  Steps (3)-(4) sit outside every try/except, so a Python-level raise is recognised ONLY from the
  status record and the caller's lists carry CPython's partial mutation alongside it (#521).

No other pip module reads the status globals (the V-F4 single-reader lint).

`PYTHSCRIBE_TEST_FAULT` (tests only) patches one step -- the pip rows of the V-EH-M mutation
registry: `status_drop` (the adapter-bypass mutant: the status record is never read),
`raise_before_write_back`, `write_back_on_ovf`, `no_entry_reset`; and #493a NC19's channel-R
mutants: `refuse_skip` (the ladder skips the `__refuse` check, arm (a)) and `refuse_no_reset` (no
ladder or prologue clears `__refuse`, arm (c)). Spine 2.7a M-A: `manifest_lane_writer` makes
`pythscribe.build` plant a lane-truth key (`numrepr`) into the manifest -- the paired control of
`tests/pythscribe/test_manifest_key_allowlist.py`. Spine 2.7a M-C: `duplicate_section_collapsed` makes
the optimizer section rule (`pythscribe.build.optimizer._preserve_sections`) collapse same-named custom
sections into one (the pre-2.7a `dict(custom_sections())` bug) -- the paired control of the shared
verdict table in `tests/pythscribe/test_wheel_m3_optimizer.py` (RED on fixture c').
Spine 2.7a M-D (`plans/PLAN_spine_2_7a.md` §1.8/§5; the paired controls of
`tests/pythscribe/test_spine_2_7a_readers.py`): `skip_write_back` (the V-EH-2 / TO-5 mutant: the resolved
write-back set is emptied), `caller_declared_lanes` (mutant (b): the caller's `param_types` / `return_type` /
`read_back` trusted over the `exports` row), `table_less_batch` (mutant (e): a table-less module may export a
`__pyths_batch_*` entry point), `table_less_descriptors_trusted` (mutant (i): no `FuncType` cross-check on the
table-less arm), `valtype_map_unbound` (mutant (n): the descriptor->valtype map says `bool` -> i64),
`aliasing_guard_caller_set` (CG-1: the #494 aliasing authority fed the CALLER's set instead of W),
`readonly_writeback_post_invoke` (CG-5: a read-only out-buffer in W discovered only after the invoke),
(#493b Mb1a deleted the frozen-arm levers `frozen_bit_mismatch_ignored`, `frozen_row_caller_set` and
`frozen_writeback_changed` with the arm they mutated; the `frozen` column is a constant `false`, TO-B6.)
"""
from __future__ import annotations

import builtins
import os
import struct
import types as _types
import weakref as _weakref
from typing import Any, Callable

# Codes 1-9 are the fixed builtins (injective: F-EXC-2 split `Exception` 8 from `RuntimeError` 7;
# 9 = OverflowError); codes >= 100 are per-module CUSTOM exception classes, decoded from the rows the
# module itself carries (#585: `abi.exceptions_rows` -> `CustomExceptions`).
ERROR_NAMES = {
    1: "ValueError", 2: "TypeError", 3: "IndexError", 4: "KeyError",
    5: "ZeroDivisionError", 6: "AssertionError", 7: "RuntimeError",
    8: "Exception", 9: "OverflowError",
    # A.4 A4-E: 10 = AttributeError (a str method of a missing engine slot, R-A4-22; a str kernel's raise /
    # handler name only)
    10: "AttributeError",
}
# #565: the codes a compiler-GENERATED raise sets (32..99), each with CPython's class and args -- generated from the ONE
# table (scripts/gen_generated_raises.py); a user `raise X` keeps X's class code and its own (possibly empty) message.
from .generated_raises import GENERATED_RAISES  # noqa: E402

ERROR_TYPES: dict[str, type[BaseException]] = {
    "ValueError": ValueError, "TypeError": TypeError, "IndexError": IndexError, "KeyError": KeyError,
    "ZeroDivisionError": ZeroDivisionError, "AssertionError": AssertionError, "RuntimeError": RuntimeError,
    "Exception": Exception, "OverflowError": OverflowError, "AttributeError": AttributeError,
}

# #493a channel R (C.19/C.21/E.14): the reason a kernel refused to compute a value CPython returns
# (set in the exported `__refuse` i32 global right before `unreachable`). ONE append-only table:
# an id is never renumbered, reused or renamed. Pinned BY VALUE, four ways, against
# `crates/pyths_codegen_wasm/src/abi.rs::REFUSAL_REASONS` (the spine's `$pyrefuse` registry) and the
# `settle_call.js` source + its copies (tests/pythscribe/test_server_err_code_508.py, NC20).
REFUSAL_REASONS = {
    1: "complex-result",
    # spine M3 (plans/PLAN_spine_M3.md D-M3-5): the engine batch entry's OutRecord `code` of a REFUSED_OUTPUT /
    # REFUSED_OP row, and the channel-R ids of the engine helpers
    2: "output-int64-overflow",
    3: "output-unrepresentable",
    4: "uint64-out-of-range",
    5: "na-operation",
    6: "int-truediv-inexact",
    # #493b Mb1a (requirements §2 "Loud rows (element kinds)"): the channel-R refusals of the NumPy element
    # cells (OD5(a)); each is a loud kind of `loud_pred.py` (NC28's element half, NC34)
    7: "np-int-zero-div",
    8: "np64-wrap",
    9: "np-f64-zero-div",
    10: "f32-zero-div",
    11: "np64-pow-overflow",
    12: "np64-shift-wrap",
    13: "np-unsafe-store",
    14: "agree-refuse",
}

# G3 C8: the `__ovf` VALUE an out-of-range list-repeat count sets (an i64 overflow sets 1; every
# host tests `__ovf` by truthiness). Pinned by value against
# `crates/pyths_codegen_wasm/src/abi.rs::OVF_LIST_REPEAT` (tests/pythscribe/test_g3_m1_spots.py).
OVF_LIST_REPEAT = 2
# I4 / #520 (spec 15-10-26-lib-bigint-completion): the channel-O VALUE of an Int/Int `/` whose operands are
# not both exact doubles. Pinned by value against `crates/pyths_codegen_wasm/src/abi.rs::OVF_INT_TRUEDIV`
# (tests/pythscribe/test_bigint_truediv_ovf.py). pip has no exact arm: the call is REFUSED, naming the
# operation (I9: the result equals CPython or the call is refused; never another value).
OVF_INT_TRUEDIV = 3
# The channel-O VALUE of a heap allocation the kernel cannot hold (its 32-bit bump pointer would pass 2**32 - 8,
# or `memory.grow` was refused). Set immediately BEFORE a trap: the trap arm reads it first after channel R.
# CPython's outcome for an allocation that fails is `MemoryError()` (`PyErr_NoMemory`). Pinned by value against
# `crates/pyths_codegen_wasm/src/abi.rs::OVF_HEAP_EXHAUSTED` and `settle_call.js` `__OVF_CAUSES[4]`.
OVF_HEAP_EXHAUSTED = 4
# The highest end of any allocation in a module's linear memory (`abi.rs::HEAP_LIMIT`): a host never asks
# `__alloc` for a size whose end could pass it.
HEAP_LIMIT = (1 << 32) - 8

# #625: the three causes of a FAILED heap allocation, as `alloc_failure_cause` decides them.
ALLOC_FUEL = "fuel"  # the sandbox's execution bound stopped the call (wasmtime's OUT_OF_FUEL trap code)
ALLOC_MEMORY = "memory"  # the request cannot be held: CPython's `MemoryError` kind (`PyErr_NoMemory`)
ALLOC_TRAP = "trap"  # a genuine engine trap: not an allocation cause; each path keeps it as it is

TEST_FAULTS = frozenset({"status_reset_always", "heap_align_always", "clean_ignores_msg", "entry_keeps_clean",
                         "kernel_keeps_clean",  # #717: the clean flag a nested call set survives the kernel
                         "status_drop", "raise_before_write_back", "write_back_on_ovf", "no_entry_reset",
                         # #585: the custom-class decode's controls -- the module's table ignored (the pre-#585
                         # generic `Exception`), the stand-in without its builtin base, the module's own class
                         # never looked up
                         "exc_table_ignored", "exc_standin_plain_exception", "exc_namespace_ignored",
                         # #585 round 2: a lost binding answered by the stand-in; the section read without
                         # duplicate-key detection; a row's parent looked up by NAME (the round-1 readers)
                         "exc_lost_binding_standin", "abi_dup_keys_ignored", "abi_exc_parent_by_name",
                         # #585 round 4: the host note through the exception's own attribute protocol
                         "exc_note_dispatch",
                         # #585 round 5: the round-4 host metadata (written into the user's instance `__dict__`);
                         # the bound host's model check skipped (the kernel's model runs whatever the namespace
                         # holds); the model check reading the class by NAME only (no MRO identity, no
                         # `_PyType_Lookup`)
                         "exc_meta_in_dict", "exc_model_check_skipped", "exc_model_check_by_name",
                         # #585 round 6: an unbound host decodes a `live` row as its compile-time class (round 5's
                         # F1, the fabricated `E()`); the bound host checks every row before every call (round 5's
                         # registry-wide scan, the perf control)
                         "exc_live_row_decoded", "exc_model_check_every_call", "exc_scan_per_dispatch",
                         # #585 round 8: a call's notes left for a later call (the round-7 exits: an unbound call,
                         # a trap); every raise re-validating its class's whole ancestry (no cache); the relation
                         # between the classes one run read left unchecked
                         "exc_notes_carried", "exc_validation_uncached", "exc_relation_unchecked",
                         # #585 round 9: a class's name compared by the user's `__eq__`; a `str` subclass dict key
                         # used through its own hooks; the relation of a run's classes recomputed on every call
                         "exc_name_by_user_eq", "exc_key_by_user_hooks", "exc_relation_uncached",
                         # #585 round 10: a namespace probed whatever its keys (a stored key's `__eq__` runs); the
                         # unbound replay's names compared with `==`; the bound replay's two probes per namespace
                         "exc_lookup_by_user_hooks", "exc_replay_by_user_eq", "exc_peek_by_user_hooks",
                         # #625: the trap arms (scalar settle, batch) ignore the OVF_HEAP_EXHAUSTED cause
                         "heap_cause_ignored",
                         # #625: the failed-allocation classifier's controls -- every trap read as memory, the
                         # cause read without the trap code, the memory diagnostic built from the engine's trap
                         # text, and a heap-exhausted cause left set past the failing exit
                         "alloc_every_trap_memory", "alloc_cause_ignores_trap_code", "alloc_engine_text",
                         "heap_cause_not_consumed",
                         # the PyFlink entry (pythscribe/data/flink.py): its paired controls
                         "flink_kind_unchecked", "flink_never_compiled", "flink_null_to_kernel",
                         "flink_result_dtype", "flink_refusal_unasked", "flink_kernel_exception",
                         # the remote-worker transport (pythscribe/data/remote.py): its paired controls
                         "remote_driver_text_trusted", "remote_decorator_refused", "remote_shipped_text_ignored",
                         "remote_cache_unkeyed", "remote_refusal_recompiled", "remote_callable_rebuilt",
                         "remote_udf_reused", "remote_oracle_drops_args", "remote_record_pinned",
                         "remote_driver_bundle_pinned", "remote_fn_assignable", "remote_kind_dropped",
                         "remote_refusal_kept",  # (a binding refusal kept for good, whatever its text does)
                         # #638: one dict behind every options view; a cached strict view admitted by its
                         # worker link only
                         "remote_options_shared", "remote_view_link_only",
                         # the worker's unit carries the kernel's part only (its helpers compiled, not proven); a
                         # record's unit without parts proved on the kernel's namespaces instead of refused
                         "remote_helper_proof_dropped", "unit_parts_unchecked",
                         # the PySpark entry (pythscribe/data/spark.py): its paired controls
                         "spark_ship_cached", "spark_kind_unchecked", "engine_entry_kind_ignored",
                         "refuse_skip", "refuse_no_reset", "manifest_lane_writer", "no_alias_scan",
                         "duplicate_section_collapsed",
                         # #534 C3: the pip driver's CORE-MATH order controls (pythscribe/build) and the blob-digest key
                         "crm_splice_before_opt", "crm_no_splice", "crm_blob_key_off",
                         # spine 2.7a M-D (the pip readers of the `exports` row); see the module docstring
                         "skip_write_back", "caller_declared_lanes", "table_less_batch",
                         "table_less_descriptors_trusted", "valtype_map_unbound", "aliasing_guard_caller_set",
                         "readonly_writeback_post_invoke",
                         # #493a A-M3b NC49 (TO-A3): channel O returns the kernel's INEXACT value
                         # (the wrapped / double-rounded raw result) instead of the loud OverflowError
                         "channel_o_returns_value",
                         # spine M3 (plans/PLAN_spine_M3.md §5): the engine path's pip-side mutants
                         "batch_status_drop", "nan_to_null", "annotation_lanes", "skip_validity_only",
                         "always_fast_path", "generic_none", "per_row_engine", "pickle_drop_artifacts",
                         # spine M3 r1 (review B1 / S2): the 0-row default tag; the pickle hardening controls
                         "empty_result_int64_default", "pickle_source_unrestricted", "pickle_bytes_unbound",
                         "pickle_identity_trusted",
                         # spine M4 (plans/PLAN_spine_M4.md §5): the K2 path's pip-side mutants
                         "k2_mask_only", "per_column_kind", "k2_always_fast_path", "registry_open",
                         "k2_key_without_schema", "k2_row_unchecked", "k2_fallback_drops_constants",
                         "engine_artifact_ignored",
                         # the M4 review fold (r1 S1): the pre-fix kernel-kind reader (a lambda unclassified, an
                         # undeterminable kind swallowed into the K1 path)
                         "kind_default_open",
                         # e5rows M1 (OQ1 (a)): an int column under a float64 row -- the pre-OQ1 refusal re-armed /
                         # the column handed as ints (not the float64 row pandas builds)
                         "d1_int_under_float_refused", "d1_int_under_float_int_lane",
                         # e5rows M2 (helpers): left out of the observation / their text not bound to their code;
                         # M3 (#618): the bind tries the whole-file compilation unit only
                         "helper_obs_dropped", "helper_unbound", "bind_whole_unit_only",
                         # e5rows2 (review r1): the unit's obligations proved on the kernel's namespaces only (N1);
                         # a call edge matched by name, not by the observed binding (N2); the observation records
                         # function bindings only (N2: a rebinding to a non-function / an unbinding unseen)
                         "helper_proof_kernel_only", "helper_edge_unchecked", "helper_resolution_dropped",
                         # e5rows: NumPy's floating-point error state not checked at the K2 row boundary
                         "np_errstate_unchecked",
                         # the polars row entry: every Struct input refused again (the earlier entry); a
                         # `row.k` / an int key admitted as a field; an outer-null struct row computed from its
                         # children; the struct children read without the parent offset
                         "polars_rows_closed", "polars_rows_attr_admitted", "polars_rows_int_key_admitted",
                         "polars_rows_outer_null_ignored", "struct_child_offset_dropped",
                         # the polars row entry's result dtype decided by the annotation (round 1): its oracle
                         # given the annotation's `return_dtype`; an all-null compiled result typed by its lane;
                         # a polars schema name exported unchecked (a NUL aborts the process in polars' export)
                         "polars_rows_dtype_annotated", "polars_rows_result_lane_typed",
                         "polars_export_names_unchecked", "polars_rows_produced_none_raises",
                         # the binding proof reads `_symtable.TYPE_ANNOTATION` unconditionally (3.12+ only)
                         "symtable_annotation_required",
                         # the polars row reader's export failure raised (polars 1.20 cannot export a struct with a
                         # logical child) instead of the struct refusal
                         "polars_rows_export_error_raised", "polars_probe_warnings_leak",
                         # the polars str reader's derived Series exported under the user's name
                         "polars_internal_export_named",
                         # the struct read through the receiver's own `__arrow_c_stream__` (a subclass)
                         "polars_rows_subclass_export", "polars_rows_uint64_unchecked",
                         # the polars row entry admits a child the plain call cannot convert (only the read children
                         # checked; the UTF-8 arm skipped; polars' own conversion not run, or run on one value only;
                         # a container decided by its own class; an object / extension child admitted); the
                         # installed polars' str builder trusted on every version
                         "polars_row_values_unchecked", "polars_row_values_utf8_unchecked",
                         "polars_row_values_convert_skipped", "polars_row_values_first_value_only",
                         "polars_row_values_route_admitted",
                         # the one traversal of a polars dtype tree walks only three named container classes; a
                         # dtype parameter it cannot classify is exported anyway; the conversion pass
                         # per field (a hash pass and a struct per field), without the field bound, or never run
                         "polars_tree_listed_containers", "polars_tree_unknown_parameter_exported",
                         "polars_row_values_per_field", "polars_row_convert_unbounded", "polars_row_values_not_run",
                         # the polars row oracle called through a forwarding lambda (a Python frame per row)
                         "polars_rows_oracle_lambda",
                         # the K1 polars entry raises polars' own export failure instead of its refusal
                         "polars_export_error_raised",
                         "polars_str_result_unprobed",
                         # the compiled polars result returned as a plain pl.Series for a subclass receiver
                         "polars_result_class_dropped",
                         # the pip-suite JIT-cache MAX_PATH class: the `cache-path-too-long` diagnosis removed
                         # (`decorators._cache_path_overflow` reports nothing; the fallback stays unattributed)
                         "cache_path_diag_off",
                         # #493a A-M3b r3 S1: `WasmUdf.__reduce__` without the G-A1 gate (a module shadow is dropped
                         # silently at pickle time)
                         "pickle_shadow_ungated",
                         # #617 (`_binding_proof`): the G-A1 proof's paired controls -- the proof replaced by a
                         # comparison with the LIVE `builtins` / `math` namespaces; a module's type not read (the
                         # `__class__` route); the C module definition's name not compared (the alias route); an
                         # obligation bound nowhere admitted (the deleted-name routes); a `math` constant checked by
                         # its type only (the constant route)
                         "proof_live_reference", "proof_module_type_unchecked", "proof_def_unchecked",
                         "proof_absent_admitted", "proof_constant_shape_only",
                         # A.4 A4-R (spec 22-10-26-lib-a4-string-subset, V-A4-4 / V-A4-5): the str boundary's pip
                         # mutants (the result decoded leniently / BOM-sniffing, a null record read as '', the
                         # `str_layout` check skipped)
                         "str_lenient_decode", "str_bom_stripped", "str_zero_is_empty", "str_layout_skip",
                         # A.4 codex r1 B2: a return kind the decode has no arm for answered None again (the
                         # pre-fix `else: None` of the frozen and non-frozen decodes)
                         "return_decode_none_fallback",
                         # A.4 A4-E (plans/PLAN_a4e.md §4): the engine str lanes' pip-side mutants -- a str column's
                         # nan observed as None, a UTF8 chunk's rows written from the column's start, the polars str
                         # result built untyped, a G-A1 name dropped from the binding obligations (`_binding_proof.obligation`); and the V-A4-13 witness
                         # stats reader (the compiler fault of the same name writes them)
                         "str_nan_as_none", "utf8_offset_unrebased", "polars_str_untyped",
                         "utf8_slice_copied", "utf8_result_uncapped", "utf8_chunks_held",
                         "batch_trap_keeps_traceback",
                         "lowered_name_dropped_len", "lowered_name_dropped_ord", "lowered_name_dropped_format",
                         "lowered_name_dropped_str", "lowered_name_dropped_repr", "lowered_name_dropped_math", "engine_str_row_stats",
                         # E3 (plan §9, the default CPython fallback): the authority falls back on a DATA refusal too;
                         # the fallback runs without its warning
                         "fallback_on_data_refusal", "fallback_silent",
                         # E3 r2: every K1 / K2 compile refused (B3: the compile gates must go RED, never compare
                         # CPython with CPython); the scalar-annotation kind rule ignored (B2)
                         "compile_always_refuses", "kind_annotation_ignored",
                         # E3 r3: the replay re-enters the user-visible method (B1), a parameter is guessed when the
                         # user's call cannot be recovered (B2), the raw function replaces the user's callable (B3)
                         "fallback_replay_user_method", "fallback_inexact_guessed", "fallback_replay_raw_fn",
                         # spine ML L.2 (V-L2, the runtime twin of `perChunkInt64_stub_fails`): `Series.map` reads and
                         # classifies each chunk ALONE, so an Int64 chunk with no NA crosses as INT64
                         "per_chunk_null_count",
                         # RELPREP1: the version gate is not read (an unsupported pandas runs compiled); the version
                         # refusal is never routed (the pre-RELPREP1 raise from inside the entry)
                         "version_gate_ignored", "version_refusal_not_routed",
                         # E2.2b (rev. 4): the pre-E2 no-export arm (`udf.scalar` runs the Python body whenever the
                         # module has no scalar export); round 3's rejected rule (every no-export module an internal
                         # error, the legitimately batch-only ABI included)
                         "scalar_no_export_runs_python", "scalar_no_export_blanket",
                         # e2build2 M-F / M-G: the scalar str decode through the ndarray adapter; the unbound scalar
                         # call as a DATA refusal / as a silent Python run
                         "scalar_str_decode_numpy", "scalar_bind_data_refusal", "scalar_bind_runs_python",
                         # e2build3 M-J / M-K: the unbound int's decimal text in the diagnostic; the scalar route's
                         # value-domain refusal of the RESULT left a DATA refusal (in both modes)
                         "scalar_bind_int_decimal", "scalar_result_data_refusal",
                         # e2build9 M-S: the int diagnostic summarised above a fixed 128 bits (round 8's rule) instead
                         # of only where CPython's own conversion refuses (its digit limit)
                         "int_text_fixed_bits",
                         # floor2: the version gate's pyarrow row not read (a pyarrow < 16 runs the Arrow reader and
                         # fails inside it instead of being routed)
                         "pyarrow_gate_ignored",
                         # floor: the pandas 2.2 range dropped from the gate (the floor leg's compiled-path SPOT goes
                         # RED: every floor call routed to CPython); the Arrow str source read through the Series'
                         # own capsule only (pandas 2.2 has none); the D-8 pre-filter run over the column with skipna
                         # (pandas 2.2 infers [1.0, None] as mixed)
                         "pandas_floor_unsupported", "arrow_source_series_only", "object_prefilter_skipna",
                         # floor2: the missing kind of a dtype swapped (pd.NA <-> nan) at its one authority
                         # (`_pandas_reader.missing_kind_of`); a K2 str field's kind keyed on the common row dtype's
                         # NAME (the pre-floor2 rule: pandas 2.2's `pyarrow_numpy` is named `string` and hands nan)
                         "missing_kind_swapped", "missing_kind_by_dtype_name",
                         # the host's attribute-vs-column decision for the projection's reported `row.<name>`
                         # reads skipped (every reported read compiles as the column); the type lookup reading the
                         # class's own dict only, not its MRO (an inherited `NDFrame` attribute missed)
                         "row_attr_host_unchecked", "row_attr_class_only",
                         # nanprop (owner Q-nanprop-1 = B, 2026-11-06): `runtime._engine` with Cranelift NaN
                         # canonicalization back ON (the pre-fix engine); the generated propagation rows go RED
                         "nan_canonicalization_on",
                         # the polars `String` entry: the column read through the generic per-row view conversion
                         # instead of polars' own layout (the perf row goes RED); every entry reading its column
                         # BEFORE it decides the argument-only refusals (the read-count row goes RED)
                         "polars_utf8_generic", "constants_after_read",
                         # the bulk string steps (`_normalize.bulk_numpy`, `_rebase_bulk`, `_utf8_bulk_valid`,
                         # `_assemble._arrow_str_result`), each read inside the step it breaks: never permitted; never
                         # answering; a 256 KiB decode block; a lenient decode; no boundary test; a decreasing offset
                         # re-based; the start not subtracted; the source gate ignored; the result's bytes trusted;
                         # Arrow handed a copy; the validity dropped; a copy kept; the chunks reversed
                         "strbulk_per_row", "strbulk_always_decline", "strbulk_wide_block", "strbulk_lenient_decode",
                         "strbulk_no_boundary_check", "strbulk_offsets_unchecked", "strbulk_offsets_unbased",
                         "strbulk_any_source", "strbulk_result_unchecked", "strbulk_result_copied",
                         "strbulk_validity_dropped", "strbulk_result_retained", "strbulk_chunks_reversed",
                         # ... and the pair across two re-base windows not compared; any offsets trusted to cut the
                         # data; a column with skipped rows built in bulk
                         "strbulk_offsets_window_seam", "strbulk_partition_unchecked", "strbulk_skip_ignored",
                         # e3fallback (OQ6 (a)+(c), OQ2 (b)): a compile refusal never remembered; remembered without
                         # the compiler identity in its key; a fallback counted twice; the wrapper's oracle through a
                         # per-element lambda; the returned-missing refusal not routed to the fallback; a polars Struct
                         # left to the DATA read refusal; the process report never fed; the compiler-discovery memo never re-checked
                         "refusal_never_cached", "refusal_key_without_identity", "fallback_counted_twice",
                         "wrapper_oracle_lambda", "missing_returned_not_routed", "struct_refusal_data",
                         "fallback_report_unfed", "compiler_memo_stale",
                         # #636: discovery published with observations taken after `find()` only; the compiler's
                         # content never verified (the stat-only identity)
                         "discovery_unbracketed", "compiler_content_unchecked",
                         # #636: the content seal's and the verdict replays' controls
                         "compiler_seal_unavailable", "compiler_seal_ignored", "compiler_seal_fork_inherited",
                         "strict_offer_unverified", "verdict_replay_unmarked", "usable_identity_swallows", "remote_killed_cached",
                         # E3: the wrapper oracle handing pandas the user's object; a returned missing value routed
                         # whatever the row was given; the fork child keeping the parent's report and locks
                         "wrapper_oracle_direct", "missing_provenance_ignored", "fork_state_inherited",
                         # the kernel-validity authority (`_kernel_validity`): the observation keyed on
                         # the code object alone; a kept artefact used whatever the state; the record never replaced;
                         # the binding proof never re-checked; a decision outliving its compiler; the source re-read
                         # from the live function instead of the observation; the discovery signature without the
                         # mode / ctime; OQ2 (b) provenance from the row's input alone; a module looked up without
                         # its input signature (the lanes)
                         "validity_code_only", "validity_never_checked", "validity_token_ignored",
                         "validity_proof_reused", "validity_identity_ignored", "source_reread_live",
                         "discovery_sig_no_mode", "provenance_input_only", "kernel_key_without_lanes",
                         # the decorator's text located before its validity observation is taken (two reads of the
                         # code); the compiler identity reduced to version / size / mtime; a returned missing value
                         # proven given by the identity of the stored object (a shared NaN constant passes)
                         "decoration_observe_late", "compiler_identity_reduced", "provenance_stored_identity",
                         # the str result's array assembly (`_assemble._str_objects`): filled through the per-row
                         # iterator; the validity bitmap read again at every row (the assembly-cost rows go RED)
                         "utf8_row_dispatch", "utf8_validity_per_row",
                         # #618 (the source-location authority, `data.engine._locate`): main's bind (the whole text
                         # as one compile unit); the live code's `__future__` features not used; the bind removed
                         # (a stale text admitted); every reader of a record's text reading it again
                         "bind_whole_text_only", "bind_future_flags_ignored", "bind_skipped", "located_reread",
                         # a located refusal kept for the life of the observation; its lines re-read but never
                         # compared; an undetermined kind read from a refused text remembered
                         "located_refusal_kept", "located_refusal_unread", "kind_refusal_remembered",
                         # #618 round 3: a located text's snapshot kept as `linecache`'s own (mutable) list; a located
                         # success reused for good whatever its consumer refuses (a decorator)
                         "located_lines_by_reference", "located_consumer_refusal_kept",
                         # #634: the binding inventory record's digest not compared; a pickle without a compiler
                         # answer treated as nothing to prove (the pre-fix deferral)
                         "inventory_digest_unchecked", "pickle_inventory_deferred",
                         # #640: a module's record accepted without comparing it with the compiler's answer
                         "inventory_unauthenticated",
                         # #634 round 3: an unreadable compile unit treated as nothing to prove (the pre-fix `None`);
                         # the pickle re-reading the source instead of carrying the unit the gate proved
                         "unit_unavailable_deferred", "pickle_unit_reread",
                         # a remembered proof reused for another inventory than the one it proved
                         "validity_proof_any_inventory",
                         # spine M6 (E11), the paired controls of V-A2-7b / V-A2-9b / V-A2-12 / V-XU5-3: the whole
                         # batch charged against one row's fuel; the failing row not taken from the OutRecord
                         # cursor; the record's status read before the trap is classified; each chunk's result
                         # assembled (its dtype inferred) alone; the OutRecord placed over the caller-written
                         # InBatch; `_engine_probe` stuck False / True; `_engine_present` failing OPEN
                         "fuel_whole_batch", "fuel_no_cursor", "fuel_status_first", "per_chunk_inference",
                         "batch_out_aliases_input", "engine_probe_stuck_false", "engine_probe_stuck_true",
                         "engine_present_fail_open"})


# RELPREP2 R3 (release rehearsal R3): the pip twin of the Rust `test-faults` cargo feature. PYTHSCRIBE_TEST_FAULT is
# honoured ONLY by a TEST build, i.e. when this marker file sits in the package root (a source checkout and its
# editable install). A release wheel never ships it (MANIFEST.in, setup.py's wheel/sdist checks,
# scripts/verify_wheel_clean.py), so the shipped package has no production-reachable fault switch. Read ONCE per
# process; every fault reader in the package goes through `_fault_env` / `_fault` below. #634: the marker is read
# by `_binding_proof` with the C `stat` (never `os.path`, which a program can rebind before importing pythscribe and
# so turn a release install into one that honours a fault).
TEST_BUILD_MARKER = "_test_faults.marker"
from .. import _binding_proof as _bp  # noqa: E402 -- (imports only ctypes / sys)

_TEST_BUILD = _bp.TEST_BUILD


def test_faults_enabled() -> bool:
    """True only in a test build (the marker is present)."""
    return _TEST_BUILD


def _fault_env() -> str | None:
    """The raw fault name (no validation): a memo-key component, so a lane resolution cached under one
    fault is never reused under another (`ServerKernel.call`). None in a release build, whatever the env says."""
    if not _TEST_BUILD:
        return None
    return os.environ.get("PYTHSCRIBE_TEST_FAULT")


def _fault() -> str | None:
    f = _fault_env()
    if not f:
        return None
    if f not in TEST_FAULTS:
        raise RuntimeError(f"unknown PYTHSCRIBE_TEST_FAULT {f!r} (known: {sorted(TEST_FAULTS)})")
    return f


# #585 round 8 (R8-2): CPython's own invalidation of what a class lookup cached. `Objects/typeobject.c:
# type_modified_unlocked` (reached from `PyType_Modified`: every `type_setattro`, `__bases__` assignment and slot
# update) zeroes the version tag of the class and of every subclass, recursively, and calls the type watchers
# registered for each (`PyType_AddWatcher` / `PyType_Watch`, C API since 3.12). One process-wide watcher moves
# `_TYPE_EPOCH[0]`; a cached validation (`CustomExceptions._valid`) holds the epoch it was made at, so any change to
# any class of a validated chain invalidates it. A watcher fires only for a class whose tag is set, so every class
# of a chain is given one (`PyUnstable_Type_AssignVersionTag`) when it is validated. None: not tried yet; False:
# unavailable (Python < 3.12, no `ctypes.pythonapi`, watchers exhausted): no cache, every raise validates.
_TYPE_EPOCH = [0]
_TYPE_WATCH: Any = None


def _type_watch() -> Any:
    """(watch, assign_tag, watcher id), or False. Registered once; cleared at exit (a callback left registered past
    the interpreter's teardown would be called on a freed thunk)."""
    global _TYPE_WATCH
    if _TYPE_WATCH is not None:
        return _TYPE_WATCH
    _TYPE_WATCH = False
    try:
        import atexit
        import ctypes

        api = ctypes.pythonapi
        add, watch = api.PyType_AddWatcher, api.PyType_Watch
        tag, clear = api.PyUnstable_Type_AssignVersionTag, api.PyType_ClearWatcher
    except (ImportError, AttributeError):
        return False
    cb_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.py_object)

    def modified(_t: Any) -> int:
        _TYPE_EPOCH[0] += 1
        return 0
    cb = cb_type(modified)
    add.argtypes, add.restype = [cb_type], ctypes.c_int
    watch.argtypes, watch.restype = [ctypes.c_int, ctypes.py_object], ctypes.c_int
    tag.argtypes, tag.restype = [ctypes.py_object], ctypes.c_int
    clear.argtypes, clear.restype = [ctypes.c_int], ctypes.c_int
    try:
        wid = add(cb)
    except Exception:  # noqa: BLE001 -- every watcher slot taken: no cache
        return False
    atexit.register(_clear_type_watch, clear, wid, cb)  # (holds `cb`: the thunk outlives every registration)
    _TYPE_WATCH = (watch, tag, wid)
    return _TYPE_WATCH


def _clear_type_watch(clear: Any, wid: int, _cb: Any) -> None:
    global _TYPE_WATCH
    _TYPE_WATCH = False
    try:
        clear(wid)
    except Exception:  # pragma: no cover -- teardown
        pass


_TYPE_NAME = type.__dict__["__name__"]
_TYPE_MRO = type.__dict__["__mro__"]
_TYPE_DICT = type.__dict__["__dict__"]
_MISSING = object()
_UNREAD = object()  # a `fault` argument the caller did not read: the callee reads the environment itself


# ---- #585 round 10 (R10-1): THE validation authority -------------------------------------------------------------
# Every site that validates a cached class, a binding or a replay predicate reads Python state ONLY through these
# primitives. They observe identities, exact types and runtime-owned data, and never dispatch to a user type: no
# dict probe that could compare with a stored key (`Objects/dictobject.c:compare_generic` calls the STORED key's
# `__eq__`), no attribute read through a metaclass, no `==` on a user object. Where the answer needs user code they
# return UNDECIDED, and the site takes main's path for that call (the kernel's own answer; main's replay acceptance).
UNDECIDED = object()
_FN_GLOBALS = _types.FunctionType.__dict__["__globals__"]  # member descriptors (`funcobject.c:func_memberlist`)
_FN_BUILTINS = _types.FunctionType.__dict__["__builtins__"]
_FN_NAME = _types.FunctionType.__dict__["__name__"]  # getset (`func_get_name`): may hold a `str` subclass


def _keys_kind_reader() -> Any:
    """A reader of a dict's keys kind (`PyDictKeysObject.dk_kind`: 0 GENERAL, 1 UNICODE, 2 SPLIT), or None when the
    object layout it assumes is not the one this interpreter has. `Objects/dictobject.c:insertdict` makes the keys
    GENERAL when a key that is not an exact `str` is inserted, and only GENERAL keys are probed with
    `PyObject_RichCompare`; UNICODE / SPLIT keys hold exact `str` keys only (`unicodekeys_lookup_unicode`). Verified
    once against dicts whose kind is known, including one made GENERAL and then emptied of its non-`str` key."""
    try:
        import ctypes

        vp, u8 = ctypes.c_void_p, ctypes.c_uint8
        off = object.__basicsize__ + 16  # PyObject_HEAD, ma_used, _ma_watcher_tag -> ma_keys

        def kind(d: dict) -> int:
            return u8.from_address(vp.from_address(id(d) + off).value + 10).value  # dk_refcnt, log2s -> dk_kind

        mixed = {"a": 1, 1: 1}
        del mixed[1]
        probe = (kind({"a": 1}), kind({1: 1}), kind(mixed), kind({(1,): 1, "b": 2}), kind(builtins.__dict__))
        return kind if probe == (1, 0, 0, 0, 1) else None
    except Exception:  # noqa: BLE001 -- no ctypes / an unexpected layout: the scan decides instead
        return None


_KEYS_KIND = _keys_kind_reader()


def _str_keyed(ns: dict, fault: str | None) -> bool:
    """Every key of the exact dict `ns` is an exact `str`, so probing it with an exact `str` runs no user code. O(1)
    through the keys kind; where the layout is unverified, a scan of the keys (iteration runs no user code)."""
    if fault == "exc_lookup_by_user_hooks":
        return True  # control: round 9's probe, whatever the keys
    if _KEYS_KIND is not None:
        return _KEYS_KIND(ns) != 0
    return all(type(k) is str for k in ns)


def _fn_namespaces(fn: Any) -> tuple[dict, dict] | None:
    """The function's globals and builtins (`LOAD_GLOBAL`'s two namespaces), read through the member descriptors of
    an exact `FunctionType`, when both are exact dicts; None (UNDECIDED) otherwise (another callable's attributes, or a
    dict subclass's `__getitem__`, are user code)."""
    if type(fn) is not _types.FunctionType:
        return None
    g, b = _FN_GLOBALS.__get__(fn), _FN_BUILTINS.__get__(fn)
    if type(g) is not dict or type(b) is not dict:
        return None
    return g, b


def _global(g: dict, b: dict, name: str, fault: str | None) -> Any:
    """`LOAD_GLOBAL`'s answer for the exact `str` `name` without user code: the value, `_MISSING`, or UNDECIDED (a
    namespace it must probe holds a key that is not an exact `str`). The caller checked `g` (`_str_keyed`); the
    builtins are checked only when the name is not in the globals, as `_PyDict_LoadGlobal` reaches them."""
    v = g.get(name, _MISSING)
    if v is _MISSING:
        if not _str_keyed(b, fault):
            return UNDECIDED
        v = b.get(name, _MISSING)
    return v


_NO_BUILTINS: dict = {}  # (an empty namespace: `_global` over a module's globals only)


def _exact_name(cls: type) -> Any:
    """A class's `__name__` (`type_name`, the getset: no metaclass hook) when it is an exact `str`, else UNDECIDED
    (`type_set_name` stores any `str` instance; a subclass's own equality is user code)."""
    n = _TYPE_NAME.__get__(cls, type)
    return n if type(n) is str else UNDECIDED


def _mro_names(t: type) -> Any:
    """The names of `t.__mro__` (getsets), or UNDECIDED when one is not an exact `str`."""
    out = []
    for c in _TYPE_MRO.__get__(t, type):
        n = _TYPE_NAME.__get__(c, type)
        if type(n) is not str:
            return UNDECIDED
        out.append(n)
    return tuple(out)


class CustomExceptions:
    """#585: THE decode of a module's user exception classes (codes >= 100) on the pip lanes, from the rows the
    module itself carries (`abi.exceptions_rows`: `{code: (name, mro_names)}`), one per `ServerKernel`.

    The answer is decided by the BINDING state, in three disjoint states (round 2):
    - never bound (a bare `ServerKernel(bytes)`): a stand-in built from the row (a custom base's own stand-in, ending
      in the REAL builtin class, so `except IndexError` catches it), created once per kernel;
    - bound and alive: CPython's own raise, ported as a unit -- `Python/bytecodes.c:LOAD_GLOBAL` (the function's
      `__globals__`, then its `__builtins__`; a miss is `NameError`), for `raise E("m")` the CALL of whatever was
      loaded, then `Python/ceval.c:do_raise` on the result (`_do_raise`). No MRO comparison: CPython makes none;
    - bound but lost (the weakly-held function was collected): loud (`WasmInternalError`), never a stand-in.
    A row's parent is identified by structure, never by name: the OTHER row whose MRO is this row's `mro[1:]`, else
    the builtin whose `__mro__` names are `mro[1:]` (`abi.exceptions_rows` refuses the one ambiguous shape)."""

    __slots__ = ("rows", "live", "uses", "by_slot", "_fn", "_bound", "module_name", "_standins", "_parent", "_chain",
                 "_valid", "_sets")

    def __init__(self, rows: dict[int, tuple[str, tuple[str, ...]]], module_name: str = "<wasm>",
                 live: frozenset[int] = frozenset(), uses: dict[str, tuple[int, ...]] | None = None):
        self.rows = rows
        # #585 round 7 (R7-1): export -> the codes a run of it can read (`abi.exception_uses`): the exports whose run
        # can note a class in the module's note region
        self.uses = uses or {}
        # #585 round 7 (R7-1): THE slot table, built once: a note's slot (`code - 100`, `emit.rs::emit_exc_note`) ->
        # its row's code (None: no row has that code). A logged slot indexes it directly; nothing scans the rows
        top = max(rows) if rows else 99
        self.by_slot: tuple[int | None, ...] = tuple(c if c in rows else None for c in range(100, top + 1))
        # #585 round 5: the rows the compiler's closed census could not fix from the module text (`"live": true`):
        # the class a use of the name reaches is decided by the module's Python state at run time
        self.live = live
        self._fn: Callable[[], Any] | None = None  # a weakref to the decorated function: its `__globals__`
        self._bound = False  # a namespace was bound once (then a dead weakref is a LOST binding: loud)
        self.module_name = module_name
        self._standins: dict[int, type] = {}
        by_mro = {mro: code for code, (_n, mro) in rows.items()}
        # the parent row's code (identity by structure: the row whose whole MRO is this row's tail), None = builtin
        self._parent: dict[int, int | None] = {code: by_mro.get(mro[1:]) for code, (_n, mro) in rows.items()}
        # #585 round 8 (R8-2): per row, its user ancestry as row codes in MRO order (`(code, parent, grandparent, ...)`),
        # built once and iteratively: position p of the tuple is position p of the live class's `__mro__`
        self._chain: dict[int, tuple[int, ...]] = {}
        for code in rows:
            chain = [code]
            while (pc := self._parent[chain[-1]]) is not None:
                chain.append(pc)
            self._chain[code] = tuple(chain)
        # #585 round 8 (R8-2): code -> (class, its `__mro__` tuple, `_TYPE_EPOCH` when validated): a class validated
        # once per (binding, type state); emptied when a namespace is bound
        self._valid: dict[int, tuple[type, tuple, int]] = {}
        # #585 round 9 (R9-2): the codes one run noted (in note order) -> (`_TYPE_EPOCH` when every class of them was a
        # cached validation and `_relations_hold` held for them, ((name, class, its `__name__` object), ...)). A
        # relation is a function of the classes' `__mro__` tuples alone; CPython recomputes a `tp_mro` only through
        # `Objects/typeobject.c:mro_internal` (from `type_set_bases` -> `mro_hierarchy`, for the class and every
        # subclass), which calls `PyType_Modified` and so moves the epoch. Emptied when a namespace is bound
        self._sets: dict[tuple, tuple[int, tuple]] = {}

    def bind_function(self, fn: Any) -> None:
        """Bind the decorated Python function whose module's globals name the classes. Held WEAKLY (a dropped
        `@wasm` function's binding and kernel stay collectable without a cycle through its module dict); a
        function that cannot be weakly referenced is held strongly (it can then never be lost)."""
        import weakref

        try:
            self._fn = weakref.ref(fn)
        except TypeError:
            self._fn = lambda: fn
        self._bound = True  # (the stand-ins' `module_name` stays the load-time name: a bound table never builds one)
        self._valid = {}  # (a validation is of one namespace's classes)
        self._sets = {}  # (and so is a relation between them)

    def _standin(self, code: int) -> type:
        cls = self._standins.get(code)
        if cls is not None:
            return cls
        # round 8 (R8-2): built root-first along the row's chain, in one loop (a deep chain never recurses)
        chain = self._chain[code]
        for at in range(len(chain) - 1, -1, -1):
            c = chain[at]
            if c in self._standins:
                continue
            name, mro = self.rows[c]
            pcode = self._parent[c]
            parent = self._standins[pcode] if pcode is not None else ERROR_TYPES[mro[1]]
            if _fault() == "exc_standin_plain_exception":
                parent = Exception  # mutant: the stand-in loses the builtin base (`except IndexError` misses)
            ns = {"__module__": self.module_name, "__qualname__": name}
            if c in self.live:
                ns["__pyths_live__"] = True  # round 5: the JS hosts' `.pyLive` (the row's class is the module state's)
            cls = type(name, (parent,), ns)
            if tuple(k.__name__ for k in cls.__mro__) != mro:  # the row was validated at load: never expected
                raise AssertionError(f"stand-in `{name}` has MRO {cls.__mro__}, the module says {mro}")
            self._standins[c] = cls
            _HOST_CLASSES.add(cls)
        return self._standins[code]

    def builtin_base(self, code: int) -> type[BaseException]:
        """The REAL builtin class every instance of row `code` subclasses (the end of its parent chain)."""
        while self._parent[code] is not None:
            code = self._parent[code]  # type: ignore[assignment]
        return ERROR_TYPES[self.rows[code][1][1]]

    def raise_time(self, fn_label: str, code: int, msg: str | None,
                   fault: Any = _UNREAD) -> tuple[BaseException, bool] | None:
        """The exception CPython raises for the kernel's `raise E` (msg None) / `raise E(msg)` of row `code`, and
        whether it is a FRESH object of the decode's own making (a host note may be added to it). None: the module
        carries no row `code` (the caller's generic `Exception`). `fault`: the test-fault name the caller read."""
        if fault is _UNREAD:
            fault = _fault()
        row = self.rows.get(code)
        if row is None or fault == "exc_table_ignored":
            return None
        name = row[0]
        if not self._bound or fault == "exc_namespace_ignored":
            if code in self.live and fault != "exc_live_row_decoded":
                # round 6 (R6-3): a host with no namespace cannot run the class's construction, and the module text
                # does not fix it (a `live` row): it claims no class -- main's own generic diagnostic (the caller's
                # no-row arm), never a fabricated instance
                return None
            cls = self._standin(code)
            return (cls(msg) if msg is not None else cls()), True
        fn = self._fn() if self._fn is not None else None
        if fn is None and fault == "exc_lost_binding_standin":
            cls = self._standin(code)  # mutant: the round-1 silent fallback
            return (cls(msg) if msg is not None else cls()), True
        if fn is None:
            return self._lost(fn_label, code, name), True
        try:
            obj = _load_global(fn, name)
            return _do_raise(obj(msg) if msg is not None else obj)
        except BaseException as e:  # noqa: BLE001 -- the raise itself raised (NameError, a constructor's own)
            return e, True

    def _lost(self, fn_label: str, code: int, name: str) -> BaseException:
        from ..decorators import WasmInternalError

        return WasmInternalError(
            f"{fn_label}: the kernel raised `{name}` (WASM error code {code}), but the Python function whose "
            f"module defines it was collected: the class it names at raise time is unknown; refused (never a "
            f"stand-in)")

    def bound_function(self) -> Any:
        """The bound Python function (None: never bound, or lost)."""
        return self._fn() if self._fn is not None else None

    def holds(self, codes, fault: str | None = None) -> bool:
        """#585 round 6 (R6-4), 7 (R7-1), 8 (R8-2): whether the classes one run read (its note log: each raised class,
        each class a handler it reached names) are, in the bound module's state now, what the kernel's compiled model
        assumed. Ported from what CPython's run reads for them, and nothing else:
        - each class: `LOAD_GLOBAL` of its name (`_PyDict_LoadGlobal`, exact dicts), and the class it finds valid as a
          row (`_checked`: one O(1) check against a validation cached until `PyType_Modified` touches its chain);
        - between them: `PyErr_GivenExceptionMatches` -> `PyType_IsSubtype` gives the kernel's answer for every pair
          the rows relate or do not relate (`_relations_hold`).
        The cost is O(1) per class read (O(depth) once per type state), never the registry's size nor the export's.
        Round 9 (R9-2): several classes read by one run are checked as one cached set (`_sets`), so their relation is
        computed once per (binding, type state, `__mro__` identities), not per call.
        `fault` is the test-fault name the caller already read (no second environment read per call)."""
        fn = self.bound_function()
        if fn is None:
            return True  # never bound or lost: the decode's own refusal decides (`raise_time`)
        # round 10 (R10-1): every read through the validation authority. A namespace that is not an exact dict, or a
        # globals dict holding a key that is not an exact `str`, cannot be probed without user code: UNDECIDED, so
        # main's path (the kernel's own answer, nothing cached)
        nss = _fn_namespaces(fn)
        if nss is None:
            return True
        g, b = nss
        if not _str_keyed(g, fault):
            return True
        # round 9 (R9-2): a run that noted several classes (a raise and the classes a tuple handler names) is checked as
        # ONE set; a single class keeps round 8's O(1) `_checked` (no relation to cache)
        key = (codes if type(codes) is tuple else tuple(codes)) if len(codes) > 1 else None
        ent = self._sets.get(key) if key is not None else None
        if ent is not None and ent[0] == _TYPE_EPOCH[0] and fault != "exc_relation_uncached":
            # what can change without moving the epoch, for the whole set in one loop: the binding and the `__name__`
            # object (`type_set_name` does not call `PyType_Modified`), each by identity. A `__bases__` assignment
            # does (`type_set_bases` -> `mro_hierarchy` -> `PyType_Modified`, for the class and every subclass), so the
            # `__mro__` tuples the relation was computed from are current while the epoch is; the metaclass cannot
            # change (`__class__` assignment on an instance of the immutable `type`: `object_set_class` refuses it)
            for name, v, n in ent[1]:
                if _global(g, b, name, fault) is not v or _TYPE_NAME.__get__(v, type) is not n:
                    break
            else:
                return True
        got: dict[int, tuple[type, tuple]] = {}
        undecided = False
        for code in codes:
            if code in self.rows:
                c = self._checked(code, g, b, fault)
                if c is None:
                    return False  # decided stale: CPython's own run of the function decides
                if c is UNDECIDED:
                    undecided = True
                    continue
                got[code] = c
        if undecided:
            return True  # main's path for this call: the kernel's answer; no relation computed, nothing cached
        if len(got) > 1 and fault != "exc_relation_unchecked" and not self._relations_hold(got):
            return False
        # round 9 (R9-2): cached only when every class is a validation cached at the epoch now (the type watcher is
        # live), so the set is checked again, and its relation recomputed, only after a binding or type state change
        epoch = _TYPE_EPOCH[0]
        valid = self._valid
        if key is not None and all((e := valid.get(c)) is not None and e[0] is v and e[2] == epoch
                                   for c, (v, _m) in got.items()):
            if len(self._sets) >= 256:  # bounded: a module whose runs note ever-new code sets never grows it
                self._sets.clear()
            self._sets[key] = (epoch, tuple((self.rows[c][0], v, _TYPE_NAME.__get__(v, type))
                                            for c, (v, _m) in got.items()))
        return True

    def _checked(self, code: int, g: dict, b: dict, fault: str | None) -> Any:
        """(the class row `code`'s name is bound to, its `__mro__`) when it is the row's model, else None. O(1) when a
        validation of the same class is cached and no class of its chain was modified since (`_TYPE_EPOCH`): what can
        change without `PyType_Modified` is re-read here -- the binding, the metaclass, `__name__` (`type_set_name`
        does not invalidate) and the identity of `__mro__` (a `__bases__` assignment builds a new tuple).
        Round 9 (R9-1): every read is of an identity or of the string DATA (`str.__eq__`, the C slot):
        `type_set_name` accepts a `str` subclass, whose own `__eq__` is user code CPython's run never calls.
        Round 10 (R10-1): the binding is read through the authority (`_global`: no probe of a namespace holding a
        non-`str` key) and the name must be an exact `str` (`_exact_name`); either undecidable gives UNDECIDED."""
        name = self.rows[code][0]
        v = _global(g, b, name, fault)
        if v is UNDECIDED:
            return UNDECIDED
        ent = self._valid.get(code)
        if ent is not None and ent[0] is v and ent[2] == _TYPE_EPOCH[0] and type(v) is type:
            n = _TYPE_NAME.__get__(v, type) if fault == "exc_name_by_user_eq" else _exact_name(v)
            if n is UNDECIDED:
                return UNDECIDED
            if _name_eq(fault)(n, name) and _TYPE_MRO.__get__(v, type) is ent[1]:
                return ent[0], ent[1]
        return self._validate(code, v, fault)

    def _validate(self, code: int, v: Any, fault: str | None) -> Any:
        """#585 round 5, round 8 (R8-2): the full check of class `v` against row `code`, in ONE loop over its user
        ancestry (`_chain`), never recursive; cached on success when CPython can tell us it changed (`_type_watch`).
        Runs NO user code (no `__getitem__`, `__eq__`, `__hash__`, metaclass hook, descriptor): round 9 (R9-1) reads
        `__name__` and the dict keys as string data (`str.__eq__`, `str.__str__`: C slots), never looks a key up in a
        user class's dict (a colliding key's `__eq__` would run), and tests types by identity. Ported from CPython:
        - `Objects/typeobject.c:type_call`: `v` is a class whose metaclass is exactly `type` (no metaclass `__call__`),
          and its `tp_new` / `tp_init` / `tp_finalize` (`__new__`, `__init__`, `__del__` found by `_PyType_Lookup` /
          `find_name_in_mro` over `__mro__`) are a builtin's: constructing it runs no user code;
        - `Objects/typeobject.c:mro_implementation` / `PyType_IsSubtype` (what `except E` tests): `__mro__` has the
          row's length, its user part one class per row of the chain, and its tail IS the row's builtin's `__mro__`
          (identity, element by element);
        - `Objects/typeobject.c:type_new_impl` -> `type_new_set_attrs`: each user class of the chain holds in its own
          `__dict__` only what `type_new` puts there for a body of plain statements (`__module__`, `__qualname__`,
          `__doc__`, `__firstlineno__`, `__static_attributes__`, the `__dict__` / `__weakref__` getsets) -- plus, on a
          CLOSED row, plain immutable non-dunder data: no member a handler, a `str()` or an attribute read could
          reach. A user class owning `__new__` / `__init__` / `__del__` is the owner `find_name_in_mro` finds first
          (the user classes precede the builtin tail), so the construction slots are decided in the same key loop;
          the tail is the builtin's own `__mro__` (identity), whose slots are the builtins'. An ancestor's NAME
          BINDING is not read (CPython's run reads it only when a handler names it, and that handler's class is then
          noted and checked itself, `_relations_hold`)."""
        if v is _MISSING or type(v) is not type:
            return None  # `raise E` would be NameError / not this class: CPython's run decides
        name, mro = self.rows[code]
        if fault == "exc_model_check_by_name":  # mutant: the class checked by its name only
            return (v, _TYPE_MRO.__get__(v, type)) if _TYPE_NAME.__get__(v, type) == name else None
        chain = self._chain[code]
        vmro = _TYPE_MRO.__get__(v, type)
        k = len(chain)
        if len(vmro) != len(mro):
            return None
        # round 10 (R10-1): the name through the authority; a `str` subclass is UNDECIDED (main's path)
        n = _TYPE_NAME.__get__(v, type) if fault == "exc_name_by_user_eq" else _exact_name(v)
        if n is UNDECIDED:
            return UNDECIDED
        if not _name_eq(fault)(n, name):
            return None
        tw = _type_watch() if fault != "exc_validation_uncached" else False
        if tw:
            # tag and watch every user class of the chain BEFORE reading its state: a change from here on fires
            # the watcher and moves the epoch read below, so the cached entry is never newer than what was read
            watch, tag, wid = tw
            cache = all(tag(c) == 1 and watch(wid, c) == 0 for c in vmro[:k])
        else:
            cache = False
        epoch = _TYPE_EPOCH[0]
        if _TYPE_MRO.__get__(v, type) is not vmro:
            return None  # (re-based while being tagged: CPython's run decides)
        base = _TYPE_MRO.__get__(ERROR_TYPES[self.rows[chain[-1]][1][1]], type)
        if len(base) != len(vmro) - k or any(x is not y for x, y in zip(vmro[k:], base)):
            return None
        undecided = False
        for i in range(k):
            strict = chain[i] in self.live
            for key, val in _TYPE_DICT.__get__(vmro[i], type).items():
                if type(key) is not str and fault != "exc_key_by_user_hooks":
                    # round 10 (R10-1): a key that is not an exact `str` (a `str` subclass from a class namespace, or
                    # a non-string key CPython only warns about) is read by nothing here: UNDECIDED, unless another
                    # key DECIDES the class is not the model (a decided answer runs CPython's own function)
                    undecided = True
                    continue
                if key in _CONSTRUCTION_SLOTS:
                    return None  # a user class of the chain owns a construction slot: constructing runs user code
                if key in _TYPE_NEW_KEYS:
                    continue
                # a CLOSED row's body may bind plain immutable data (the census's MODELED tier: the module never
                # writes the class after its statement); a LIVE row's class must carry nothing `type_new` did not put
                if strict or key.startswith("__") or id(type(val)) not in _PLAIN_DATA_IDS:
                    return None
        if undecided:
            return UNDECIDED  # (never cached)
        if cache:
            self._valid[code] = (v, vmro, epoch)
        return v, vmro

    def _relations_hold(self, got: dict[int, tuple[type, tuple]]) -> bool:
        """`Python/errors.c:PyErr_GivenExceptionMatches` -> `Objects/typeobject.c:PyType_IsSubtype` for the classes one
        run read: the kernel's match chain decides by the ROWS (`codes_caught_by`), CPython by the live classes'
        `__mro__`. Every class here was validated as a single-inheritance chain of its row's length, so class `b` is
        in `a.__mro__` only at position `len(a) - len(b)`, which holds the class of `a`'s ancestor row at that depth.
        Both directions are checked: a row the kernel treats as an ancestor must be that very class, and a class
        read under another row must not sit in that position (a redefined class of the same shape)."""
        owner = {id(c[0]): code for code, c in got.items()}
        for code, (_v, vmro) in got.items():
            chain = self._chain[code]
            if len(got) <= 8:  # O(pairs): each pair by position
                la = len(vmro)
                for other, (ov, omro) in got.items():
                    d = la - len(omro)
                    if 0 < d < len(chain) and (vmro[d] is ov) != (chain[d] == other):
                        return False
            else:  # O(depth) per class: one walk of its user ancestry
                for p in range(1, len(chain)):
                    at = owner.get(id(vmro[p]))
                    if (at is not None and at != chain[p]) or (chain[p] in got and got[chain[p]][0] is not vmro[p]):
                        return False
        return True

    def model_holds(self, fault: str | None = None) -> bool:
        """#585 round 5: whether the kernel's compiled model of every row is what CPython's run would do with the bound
        module's state NOW: `holds` over every row (the checks are `_validate`'s, the relations `_relations_hold`'s).
        A CLOSED row is checked too: a write from OUTSIDE the module (another module's `mod.E = X`) is no statement of
        the module the census reads. The bound host does not call it per call (R6-4); only the
        `exc_model_check_every_call` and `exc_scan_per_dispatch` controls do."""
        return self.holds(self.rows, fault)

    def fallback_function(self, export: str) -> Any:
        """#585 round 5: the Python function a bound kernel's export runs instead when `model_holds()` is False: the
        bound function itself when the export is its name, else a plain function of that name in its globals
        (exact dict); None when neither (the caller refuses loudly)."""
        fn = self.bound_function()
        if fn is None:
            return None
        # round 10 (R10-1): through the authority: the function's own name only as an exact `str` (`func_set_name`
        # accepts a subclass), its globals probed only when every key is an exact `str` (one probe)
        if type(fn) is _types.FunctionType and type(n := _FN_NAME.__get__(fn)) is str and n == export:
            return fn
        nss = _fn_namespaces(fn)
        if nss is None or not _str_keyed(nss[0], None):
            return None
        v = _global(nss[0], _NO_BUILTINS, export, None)  # (the globals only: a function of the module)
        return v if type(v) is _types.FunctionType else None

    def rerun_expect(self, fn_label: str, code: int, msg: str | None) -> "RerunExpect | BaseException | None":
        """#585 round 3: on a path that RERUNS the row in CPython (the batch lane's message authority), the rerun is
        the ONLY executor of the raise; this PREDICTS what it may raise without running any user code (a constructor,
        a factory, `__new__` run here too would run the raise twice: Codex r2 #1). Returns a `RerunExpect` (the type
        the rerun filters on, the predicate its exception must meet, the namespace-held instance if `raise E` names
        one), the lost-binding refusal (an exception to raise), or None (the module carries no row `code`).

        `Python/ceval.c:do_raise`'s decision table, in its order, minus its calls: after `LOAD_GLOBAL` (exact dicts
        only: `_PyDict_LoadGlobal` runs no user code; a mapping namespace would, so its prediction is "any
        exception"), a missing name is `NameError`; `raise E` of an instance is that very object; an exception class
        whose construction is BaseException's own gives an instance of exactly that class; `raise E` of anything else
        is `TypeError`, `raise E(msg)` of a non-callable is `TypeError`; a value whose construction runs user code (a
        factory, a class with its own `__new__` / `__init__` or a metaclass) may raise anything: only the rerun,
        which ran it once, decides."""
        row = self.rows.get(code)
        if row is None or _fault() == "exc_table_ignored":
            return None
        name = row[0]
        rfault = _fault()
        if rfault == "exc_namespace_ignored" or not self._bound:
            base, mro = self.rerun_match(code)  # type: ignore[misc]
            if rfault == "exc_replay_by_user_eq":  # control: round 3's predicate (attribute reads, tuple `==`)
                return RerunExpect(base, lambda e: tuple(c.__name__ for c in type(e).__mro__) == mro)
            return RerunExpect(base, lambda e: _replay_names_match(e, mro))
        fn = self._fn() if self._fn is not None else None
        if fn is None:
            return self._lost(fn_label, code, name)
        # round 10 (R10-1): the prediction reads through the authority; UNDECIDED is main's path (`rerun(row,
        # Exception)`, whatever the rerun raised is accepted)
        if rfault == "exc_peek_by_user_hooks":  # control: round 3's two probes per namespace
            found, value = _peek_global(fn, name)
        else:
            nss = _fn_namespaces(fn)
            value = _global(nss[0], nss[1], name, rfault) if nss is not None and _str_keyed(nss[0], rfault) else UNDECIDED
            found = None if value is UNDECIDED else value is not _MISSING
        if found is None:
            return RerunExpect(Exception, _any_exception)  # main's path
        if not found:
            return RerunExpect(NameError, lambda e: type(e) is NameError)
        plain = _plain_exception_class(value)
        if plain is UNDECIDED:
            return RerunExpect(Exception, _any_exception)  # main's path
        if plain:
            return RerunExpect(value, lambda e: type(e) is value)
        if msg is None:
            if issubclass(type(value), type) and issubclass(value, BaseException):
                return RerunExpect(BaseException, _any_exception)  # its construction is user code
            if issubclass(type(value), BaseException):
                return RerunExpect(type(value), lambda e: e is value, held=value)
            return RerunExpect(TypeError, lambda e: type(e) is TypeError)
        if not callable(value):
            return RerunExpect(TypeError, lambda e: type(e) is TypeError)
        return RerunExpect(BaseException, _any_exception)  # `E(msg)` runs user code: the rerun's outcome decides

    def rerun_match(self, code: int) -> tuple[type[BaseException], tuple[str, ...]] | None:
        """For a CPython rerun of the failing row (the batch lane's message authority) of an UNBOUND decode: the
        REAL builtin class every `code` instance subclasses and the MRO names the rerun's exception must have. A
        stand-in is never the user's class, so the rerun is matched on these, not on the stand-in. None: no row."""
        row = self.rows.get(code)
        if row is None or _fault() == "exc_table_ignored":
            return None
        return self.builtin_base(code), row[1]


class RerunExpect:
    """#585 round 3: what a CPython rerun of a custom-class raise may raise (`CustomExceptions.rerun_expect`)."""

    __slots__ = ("etype", "ok", "held")

    def __init__(self, etype: type, ok: Callable[[BaseException], bool], held: BaseException | None = None):
        self.etype, self.ok, self.held = etype, ok, held


def _any_exception(e: BaseException) -> bool:
    return True


def _replay_names_match(e: BaseException, mro: tuple[str, ...]) -> bool:
    """#585 round 10 (R10-1): the unbound replay's predicate through the authority: the rerun's exception class's
    `__mro__` names (getsets) equal the row's; a name that is not an exact `str` is UNDECIDED, and main's path accepts
    (main's `read_batch_status` keeps whatever the rerun raised once its `etype` filter passed)."""
    names = _mro_names(type(e))
    return True if names is UNDECIDED else names == mro


def _peek_global(fn: Any, name: str) -> tuple[bool | None, Any]:
    """The `exc_peek_by_user_hooks` control only (round 3's prediction lookup: two probes per namespace, which run a
    stored key's `__eq__` twice). (True, value) / (False, None) on exact dicts; (None, None) otherwise."""
    for ns in (fn.__globals__, getattr(fn, "__builtins__", None)):
        if ns is None:
            continue
        if type(ns) is not dict:
            return None, None
        if name in ns:
            return True, ns[name]
    return False, None


_BUILTIN_EXC_CLASSES = frozenset(c for c in vars(builtins).values() if isinstance(c, type) and issubclass(c, BaseException))
_BUILTIN_EXC_IDS = frozenset(id(c) for c in _BUILTIN_EXC_CLASSES) | {id(object)}


def _plain_exception_class(value: Any) -> Any:
    """An exception class whose instances are BaseException's own construction (`Objects/typeobject.c:type_call` ->
    the inherited `tp_new` / `tp_init`): metaclass `type`, and no `__new__` / `__init__` in a non-builtin MRO entry.
    Calling it runs no user code, so the rerun's exception is exactly an instance of it. Round 10 (R10-1): read
    through the authority -- `__mro__` and each class dict through the `type` getsets, the dict's keys by iteration
    (no probe: a colliding key's `__eq__` would run); a key that is not an exact `str` is UNDECIDED unless another
    key decides."""
    if type(value) is not type or not issubclass(value, BaseException):
        return False
    undecided = False
    for c in _TYPE_MRO.__get__(value, type):
        if id(c) in _BUILTIN_EXC_IDS:
            continue
        for key in _TYPE_DICT.__get__(c, type):
            if type(key) is not str:
                undecided = True
            elif key == "__new__" or key == "__init__":
                return False
    return UNDECIDED if undecided else True


# what `Objects/typeobject.c:type_new_impl` itself puts in the `__dict__` of a class whose body only evaluates
# expressions (`__module__`, `__qualname__`, `__doc__`; 3.13+ `__firstlineno__`, `__static_attributes__`; the
# `__dict__` / `__weakref__` getsets `type_new_descriptors` adds)
# `tp_new` / `tp_init` / `tp_finalize`: what constructing (and finalizing) an instance calls (`type_call`,
# `subtype_dealloc`); each must resolve, by `_PyType_Lookup`, in a builtin class
_CONSTRUCTION_SLOTS = ("__new__", "__init__", "__del__")
_TYPE_NEW_KEYS = frozenset({"__module__", "__qualname__", "__doc__", "__firstlineno__", "__static_attributes__",
                            "__dict__", "__weakref__"})


_PLAIN_DATA = frozenset({int, float, complex, str, bytes, bool, type(None)})
# round 9 (R9-1): membership by identity (hashing `type(val)` would run its metaclass's `__hash__` / `__eq__`)
_PLAIN_DATA_IDS = frozenset(id(t) for t in _PLAIN_DATA)
# `Objects/unicodeobject.c`: `unicode_richcompare` (equality of the string data) and `unicode_str` (an exact copy of a
# `str` subclass's data), the C slots: neither runs a subclass's own `__eq__` / `__hash__` / `__str__`
_str_eq = str.__eq__


def _user_eq(a: Any, b: Any) -> bool:
    return a == b  # the `exc_name_by_user_eq` control: round 8's comparison, which runs the subclass's `__eq__`


def _name_eq(fault: str | None) -> Any:
    return _str_eq if fault != "exc_name_by_user_eq" else _user_eq


def _load_global(fn: Any, name: str) -> Any:
    """`Python/bytecodes.c:LOAD_GLOBAL` for a function's code: its `__globals__`, then its `__builtins__`
    (`_PyDict_LoadGlobal` on exact dicts; a mapping lookup otherwise); a miss raises `NameError` with CPython's
    `NAME_ERROR_MSG` and the `name` attribute `_PyEval_FormatExcCheckArg` sets."""
    for ns in (fn.__globals__, getattr(fn, "__builtins__", None)):
        if ns is None:
            continue
        if type(ns) is dict:
            # round 10 (R10-1, E1): ONE probe per namespace, as `_PyDict_LoadGlobal` (a stored key's `__eq__` is called
            # as many times as CPython calls it)
            v = ns.get(name, _MISSING)
            if v is not _MISSING:
                return v
            continue
        try:
            return ns[name]
        except KeyError:
            continue
    raise NameError(f"name '{name}' is not defined", name=name)


def _do_raise(value: Any) -> tuple[BaseException, bool]:
    """`Python/ceval.c:do_raise` (no cause): what `raise value` raises. A class (`PyExceptionClass_Check`) is
    called with no args and its result must be an instance (`PyExceptionInstance_Check`), then normalized to the
    class by `Python/errors.c:_PyErr_SetObject`; an instance is raised as is; anything else is CPython's
    `TypeError`. Returns (exception, fresh): an instance the namespace already
    held is not fresh (no host note is added to the user's own object)."""
    if issubclass(type(value), type) and issubclass(value, BaseException):
        inst = value()
        if not issubclass(type(inst), BaseException):
            return TypeError(f"calling {value!r} should have returned an instance of BaseException, not "
                             f"{type(inst)!r}"), True
        if not issubclass(type(inst), value):
            # round 3: `Python/errors.c:_PyErr_SetObject` NORMALIZES an instance that is not of the raised class
            # (a `__new__` returning another type): `_PyErr_CreateException(type, value)` calls the class AGAIN with
            # the instance as its one argument; a failure carries `get_normalization_failure_note`
            try:
                fixed = value(inst)
                if not issubclass(type(fixed), BaseException):
                    raise TypeError(f"calling {value!r} should have returned an instance of BaseException, not "
                                    f"{type(fixed).__name__}")
            except BaseException as e:  # noqa: BLE001 -- the normalization's own exception is raised
                tp_name = type.__dict__["__name__"].__get__(value, type)
                try:
                    args = repr(inst)
                except BaseException:  # noqa: BLE001 -- `PyObject_Repr` failed: CPython clears it, `<unknown>`
                    args = "<unknown>"
                note = f"Normalization failed: type={tp_name} args={args}"
                # `_PyException_AddNote` calls the C `BaseException_add_note` directly (never an `add_note` the
                # exception's class defines) and ignores its failure ("ignore errors in _PyException_AddNote")
                try:
                    BaseException.add_note(e, note)
                except BaseException:  # noqa: BLE001 -- CPython ignores it too
                    pass
                return e, True
            return fixed, True
        return inst, True
    if issubclass(type(value), BaseException):
        return value, False
    return TypeError("exceptions must derive from BaseException"), True


_EXC_DICT = BaseException.__dict__["__dict__"]  # the C getset of every exception's instance dict

# #585 round 5: the host's metadata of an exception whose class is not one the host itself fixes, kept OUTSIDE the
# object: `id(exc) -> (weakref to exc, code)`, the entry dropped by the weakref's callback when the object dies (a
# `WeakKeyDictionary` would hash / compare the user's object: user code). `weakref.ref` runs no user code.
_HOST_META: dict[int, tuple[Any, int]] = {}
# the classes the host itself builds (`CustomExceptions._standin`: metaclass `type`, no member): host-owned
_HOST_CLASSES: "_weakref.WeakSet[type]" = _weakref.WeakSet()


_WASM_INTERNAL: list = []  # the package's `WasmInternalError`, imported once (this module is imported by it)


def _host_owned(exc: BaseException) -> bool:
    """The exception's class is one whose attribute protocol and instance dict the host fixes: a builtin exception
    class (or the package's own `WasmInternalError`) with metaclass `type`, and an EXACT-dict instance `__dict__`
    (read through BaseException's C getset). Writing an attribute or a note on it runs no user code."""
    t = type(exc)
    if type(t) is not type:  # (a metaclass's `__hash__` / `__eq__` would run on the set lookup below)
        return False
    if t not in _BUILTIN_EXC_CLASSES and t not in _HOST_CLASSES:
        if not _WASM_INTERNAL:
            from ..decorators import WasmInternalError

            _WASM_INTERNAL.append(WasmInternalError)
        if t is not _WASM_INTERNAL[0]:
            return False
    return type(_EXC_DICT.__get__(exc)) is dict


def host_annotate(exc: BaseException, code: int, note: str, fault: Any = _UNREAD) -> None:
    """#585 round 5: the host's annotation of a decoded exception. CPython adds none, so on an exception of a USER
    class nothing is written to or read from the object (round 4 wrote into its instance `__dict__`, whose dict
    subclass hooks then ran: Codex r4 #2): the code is kept in the host registry by identity (`err_code_of`), and no
    note is added. On an exception of a class the host fixes (`_host_owned`: a builtin class, an exact-dict
    instance dict) `.wasm_err_code` and the note are set as before (CPython's own C `BaseException_add_note`).
    `fault`: the test-fault name the caller read."""
    f = _fault() if fault is _UNREAD else fault
    if f == "exc_note_dispatch":  # mutant: the round-3 attribute protocol
        exc.wasm_err_code = code  # type: ignore[attr-defined]
        exc.add_note(note)
        return
    if f == "exc_meta_in_dict":  # mutant: the round-4 write into the instance dict (its hooks dispatch)
        d = _EXC_DICT.__get__(exc)
        d["wasm_err_code"] = code
        notes = d.get("__notes__")
        if notes is None and "__notes__" not in d:
            d["__notes__"] = [note]
        return
    if _host_owned(exc):
        d = _EXC_DICT.__get__(exc)
        dict.__setitem__(d, "wasm_err_code", code)
        notes = dict.get(d, "__notes__")
        if notes is None and "__notes__" not in d:
            dict.__setitem__(d, "__notes__", [note])
        elif type(notes) is list:  # the shape `BaseException_add_note` appends to; any other is left alone
            list.append(notes, note)
        return
    k = id(exc)
    try:
        r = _weakref.ref(exc, lambda _r, k=k: _HOST_META.pop(k, None))
    except TypeError:
        return  # not weakly referenceable (a `__slots__` class without `__weakref__`): no metadata, CPython's object
    _HOST_META[k] = (r, code)


def err_code_of(exc: BaseException) -> int | None:
    """#585 round 5: the WASM error code the host recorded for `exc` (None: not a kernel-decoded exception). Runs no
    user code: the registry by identity, or an exact-dict instance dict of a host-owned class."""
    m = _HOST_META.get(id(exc))
    if m is not None and m[0]() is exc:
        return m[1]
    if _host_owned(exc):
        v = dict.get(_EXC_DICT.__get__(exc), "wasm_err_code")
        return v if type(v) is int else None
    return None


NO_CUSTOM_EXCEPTIONS = CustomExceptions({})


class StatusRecord:
    """The status globals of ONE instance, bound to its store (every access presence-guarded)."""

    __slots__ = ("store", "ovf", "err_code", "err_msg", "memory", "fn", "refuse", "exceptions", "notes", "clean")

    def __init__(self, store, ovf, err_code, err_msg, memory, fn: str, refuse=None,
                 exceptions: CustomExceptions = NO_CUSTOM_EXCEPTIONS, notes=None):
        self.store, self.ovf, self.err_code, self.err_msg, self.memory, self.fn = store, ovf, err_code, err_msg, memory, fn
        self.refuse = refuse  # #493a channel R: the exported `__refuse` i32 global, if the module has one
        # every status global the module has is known to be 0: set by `reset_status` and by `settle`'s proven-clean
        # exit, cleared before any WebAssembly runs on the instance (a global access costs microseconds in wasmtime-py)
        self.clean = False
        self.exceptions = exceptions  # #585: the module's own custom-class rows
        # #585 round 7 / 8: None (the export cannot note), or the note region's bytes (a memoryview over the pinned
        # linear memory, `_Instance.exc_note_at`)
        self.notes = notes


class ModelStale(Exception):
    """#585 round 6 (R6-4), round 7: a bound kernel's run read a class whose live state is not its compiled model; nothing was
    written back, and `ServerKernel.call` runs the export's Python function instead (CPython decides)."""


def take_notes(rec: StatusRecord) -> tuple[int, ...]:
    """#585 round 7 (R7-1), round 8 (R8-1): the user classes THIS call's run read, from the module's note region
    (`__exc_notes`, `emit.rs::emit_exc_note`), and the region cleared, so the next call starts empty. Called only when
    `settle` read the `pending` byte set (through a memoryview over the pinned linear memory, built once per instance:
    `_Instance`). The `n` logged slots, each mapped by `CustomExceptions.by_slot` (built once at load); a log the
    module could not have written (a count past its rows, a slot with no row) is loud (`WasmInternalError`), never
    skipped -- the region is discarded first, so the refusal does not outlive this call either."""
    m = rec.notes  # the region's bytes: [pending u8, pad][n u32][log u32 x R][seen u8 x R]
    table = rec.exceptions.by_slot
    rows = len(table)
    n = int.from_bytes(m[4:8], "little")
    if n > rows:
        discard_notes(rec)
        from ..decorators import WasmInternalError

        raise WasmInternalError(f"{rec.fn}: the kernel's note log holds {n} entries for {rows} exception rows")
    seen = 8 + 4 * rows
    codes = []
    # round 9 (R9-2): the log's `n` little-endian u32 slots in one C call (a tuple handler notes every class it names)
    for slot in _log_struct(n).unpack_from(m, 8):
        code = table[slot] if slot < rows else None
        if code is None:
            discard_notes(rec)
            from ..decorators import WasmInternalError

            raise WasmInternalError(f"{rec.fn}: the kernel noted exception slot {slot}, which no row carries")
        m[seen + slot] = 0
        codes.append(code)
    m[4:8] = _ZERO4
    m[0] = 0
    return tuple(codes)


_ZERO4 = bytes(4)
_LOG_STRUCTS: dict[int, Any] = {}


def _log_struct(n: int) -> Any:
    """`struct.Struct("<{n}I")`, built once per log length (at most the module's row count)."""
    s = _LOG_STRUCTS.get(n)
    if s is None:
        import struct

        s = _LOG_STRUCTS[n] = struct.Struct(f"<{n}I")
    return s


def discard_notes(rec: StatusRecord) -> None:
    """#585 round 8 (R8-1): the exit of a call whose run did not return to `settle`'s success path (an engine trap,
    fuel exhaustion, a refusal, a heap exhaustion, any exception out of the engine): the whole region is cleared --
    `pending`, the count and EVERY `seen` byte -- so nothing an interrupted run wrote, even halfway through a note,
    is read by a later call or keeps a later run's note of the same class out of the log. CPython's counterpart: the
    reads were the unwound frame's (`_PyEval_EvalFrameDefault`); no later call sees them."""
    m = rec.notes
    m[:] = bytes(len(m))


def _notes_stale(rec: StatusRecord, fault: str | None) -> bool:
    """#585 round 7 (R7-1), round 8 (R8-1): after a call of an export whose run can read a user class
    (`exception_uses`) whose `pending` byte is set: the log is THIS call's and is consumed here, bound or not. Does
    any class it read fail its model? The raised object's own class and the handler types it reached are what CPython
    reads (`Python/ceval.c:do_raise`, `Python/codegen.c:codegen_try_except`); the host checks exactly those rows, each
    indexed by its slot. A kernel never bound has nothing to check: the region is DISCARDED with the call, never
    parsed -- the unbound host's answer is main's (a log it cannot interpret, e.g. a section whose rows do not carry a
    noted slot, is not its refusal to make; the sweep's `code-shift` plant, R8-5 item 5)."""
    exc = rec.exceptions
    if exc._fn is None:
        if fault != "exc_notes_carried":  # (control: round 7's unbound exit, the log left for the first bound call)
            discard_notes(rec)
        return False
    codes = take_notes(rec)
    if fault == "exc_model_check_skipped":
        return False
    if fault == "exc_scan_per_dispatch":  # control: the registry-wide scan on every note (round 5 / 6 shape)
        return not exc.model_holds(fault)
    return not exc.holds(codes, fault)  # (bound but lost: `holds` is True, the decode's own arms decide)


def notes_global(store, g) -> tuple[Any, Any]:
    """#585: the note region's export (`__exc_notes`), read ONCE when an instance is created: its global type and its
    value, the region's address. It is here, not in `runtime/__init__.py`, so that this module stays the only reader
    of a kernel global's value (`test_vf4_single_reader_lint`)."""
    return g.type(store), g.value(store)

def reset_status(rec: StatusRecord) -> None:
    """R-A3-6: clear every status global the module HAS (a stale flag from a call that threw out of
    the kernel before it was read must never refuse or raise on the next call)."""
    if rec.ovf is not None:
        rec.ovf.set_value(rec.store, 0)
    if rec.err_code is not None:
        rec.err_code.set_value(rec.store, 0)
    if rec.err_msg is not None:
        rec.err_msg.set_value(rec.store, 0)
    if rec.refuse is not None and _fault() != "refuse_no_reset":
        rec.refuse.set_value(rec.store, 0)
    rec.clean = True


def _err_message(rec: StatusRecord) -> str | None:
    """The kernel's `raise X("msg")` literal, if it pooled one: `__err_msg` points at a
    `[len:i32][utf-8 bytes]` string in linear memory (bridge.rs `__str_from_wasm`). Bounded by the
    memory size; any inconsistency -> None (the type is still raised)."""
    if rec.err_msg is None or rec.memory is None:
        return None
    mp = rec.err_msg.value(rec.store)
    if not isinstance(mp, int) or mp <= 0:
        return None
    size = rec.memory.data_len(rec.store)
    if mp + 4 > size:
        return None
    (n,) = struct.unpack("<i", bytes(rec.memory.read(rec.store, mp, mp + 4)))
    if n < 0 or mp + 4 + n > size:
        return None
    return bytes(rec.memory.read(rec.store, mp + 4, mp + 4 + n)).decode("utf-8", errors="replace")


def read_status(rec: StatusRecord) -> tuple[int, int]:
    """(overflow value, error code) -- the raw status record, `__ovf` first (R-A2-8). The overflow
    value is truthy on overflow (1: an i64 overflow; `OVF_LIST_REPEAT`: a list-repeat bound;
    `OVF_INT_TRUEDIV`: an inexact Int/Int true division)."""
    ovf = int(rec.ovf.value(rec.store) or 0) if rec.ovf is not None else 0
    code = rec.err_code.value(rec.store) if rec.err_code is not None else 0
    return ovf, int(code or 0)


def alloc_failure_cause(exc: BaseException | None, ovf: int) -> str:
    """#625: THE classification of a failed heap allocation, host-side or kernel-side, from the engine's own
    signals only (never from message text). `exc` is what the allocation raised (None: `__alloc` returned a
    pointer whose request does not fit the memory, the shape of a module that predates the checked allocator);
    `ovf` is the `__ovf` value read right after it. Returns `ALLOC_FUEL`, `ALLOC_MEMORY` or `ALLOC_TRAP`:
    - a wasmtime trap with code OUT_OF_FUEL is fuel, whatever global was set before it (the sandbox stopped it);
    - a wasmtime trap with code UNREACHABLE while `__ovf == OVF_HEAP_EXHAUSTED` is memory: the only writer of
      that value is the emitter's failure tail (`emit.rs::emit_heap_exhausted`), which traps on `unreachable`
      right after it;
    - the host's own refusal of a request past the 32-bit heap (`HeapRequestRefused`, before the i32 crossing)
      and a returned pointer past the memory are memory;
    - anything else is a genuine trap.
    CPython's counterpart: `MemoryError` is raised by the allocation site that got NULL (`_PyErr_NoMemory`,
    `Python/errors.c`), never inferred afterwards."""
    from . import HeapRequestRefused

    if exc is None or isinstance(exc, HeapRequestRefused):
        return ALLOC_MEMORY
    import wasmtime as wt

    fault = _fault()
    code = exc.trap_code if isinstance(exc, wt.Trap) else None
    if fault == "alloc_every_trap_memory":
        return ALLOC_MEMORY  # mutant: a fuel bound or a genuine trap reported as a memory refusal
    if code == wt.TrapCode.OUT_OF_FUEL and fault != "alloc_cause_ignores_trap_code":
        return ALLOC_FUEL
    if ovf == OVF_HEAP_EXHAUSTED and fault != "heap_cause_ignored" and (
            code == wt.TrapCode.UNREACHABLE or fault == "alloc_cause_ignores_trap_code"):
        return ALLOC_MEMORY
    return ALLOC_TRAP


def take_heap_cause(rec: StatusRecord) -> int:
    """#625: read `__ovf` after a failed allocation and CONSUME a heap-exhausted cause (the whole record is reset,
    R-A3-6), so it never survives the failing exit for the next reader. Returns the value read."""
    ovf = read_status(rec)[0]
    if ovf == OVF_HEAP_EXHAUSTED and _fault() != "heap_cause_not_consumed":
        reset_status(rec)
    return ovf


def code_class(code: int) -> str | None:
    """THE code -> CPython class name decode of every pip lane: a generated raise's entry (#565), else the class code's
    `ERROR_NAMES` row, else None (a custom class, code >= 100)."""
    gen = GENERATED_RAISES.get(code)
    return gen[0] if gen is not None else ERROR_NAMES.get(code)


def code_exception(code: int, msg: str | None) -> BaseException | None:
    """The exception CPython raises for status code `code`: a generated raise's class with CPython's args (#565; a
    value-dependent entry takes the kernel's pooled message, if any), a class code with the kernel's pooled message
    (a user `raise X("msg")`) or no args (a bare `raise X`); None for a custom class (code >= 100)."""
    gen = GENERATED_RAISES.get(code)
    if gen is not None and gen[1] is not None:
        args = gen[1]
        if len(args) == 2 and isinstance(args[0], int):
            # an errno entry: `PyErr_SetFromErrno` builds `(errno, strerror(errno))` from the HOST's C library
            # (glibc: 'Numerical result out of range'; Windows / macOS: 'Result too large'), as CPython here would
            args = (args[0], os.strerror(args[0]))
        return ERROR_TYPES[gen[0]](*args)
    name = code_class(code)
    if name is None:
        return None
    return ERROR_TYPES[name](msg) if msg is not None else ERROR_TYPES[name]()


def status_exception(rec: StatusRecord, code: int, fault: Any = _UNREAD) -> BaseException:
    """#508: the mapped Python exception for a non-zero `__err_code` (and reset the record).
    Codes 1-10 raise the builtin type (so `except ValueError` works) with the kernel's pooled
    message literal as its argument when there is one, else no argument; codes >= 100 (a user
    exception class) raise what the module's `raise E` raises (#585, `CustomExceptions.raise_time`); a code
    the module does not carry raises a generic `Exception` naming it. `.wasm_err_code` carries the
    code; on 3.11+ a note says where it came from without changing `str(exc)`."""
    fn = rec.fn
    msg = _err_message(rec)
    reset_status(rec)
    # #565: a generated code (32..99) -> its class with CPython's args; a class code (1..10) -> the class with the
    # pooled literal, if any. #585: a user class (code >= 100) from the module's own table; `Python/ceval.c:do_raise`
    # -- a bare `raise E` instantiates with no args, `raise E("m")` carries the literal
    mapped = code_exception(code, msg)
    fresh = True
    if mapped is None:
        # #585 round 2: the module's class as CPython's raise resolves it at raise time (`CustomExceptions`)
        got = rec.exceptions.raise_time(fn, code, msg, fault)
        if got is not None:
            mapped, fresh = got
    if mapped is not None:
        exc: BaseException = mapped
    else:
        detail = f": {msg}" if msg is not None else ""
        exc = Exception(f"{fn}: custom exception (WASM error code {code}) raised inside the @wasm kernel{detail}")
    if fresh:  # never annotate an instance the user's namespace already held (`raise E` with E an instance)
        host_annotate(exc, code, f"raised inside the @wasm kernel `{fn}` (server path, WASM error code {code})",
                      fault)
    return exc


def read_refuse(rec: StatusRecord) -> int:
    """#493a channel R: the `__refuse` reason code (0 = none; a module without the global has none)."""
    if rec.refuse is None:
        return 0
    return int(rec.refuse.value(rec.store) or 0)


def refused_exception(rec: StatusRecord, code: int) -> BaseException:
    """The channel-R refusal: `WasmRefused` (a `ServerFfiError`) naming the reason, carrying
    `.wasm_refuse_code` (mirroring `.wasm_err_code`, r2 N4) and `.wasm_channel == "R"`. Reads the
    code, then the ladder clears `__refuse` / `__err_code` / `__ovf` BEFORE raising (S9 reset), so a
    stale flag never misclassifies the next call on the instance."""
    from . import WasmRefused  # the package's exception hierarchy (lazy: this module is imported by it)

    reason = REFUSAL_REASONS.get(code, f"unknown-reason-{code}")
    reset_status(rec)
    exc = WasmRefused(
        f"{rec.fn}: the @wasm kernel refused to compute this value ({reason}, refusal code {code}): CPython "
        "returns a value the WASM lowering cannot represent exactly; refused, never rerouted or caught "
        "inside the kernel"
    )
    exc.wasm_refuse_code = code  # type: ignore[attr-defined]
    exc.wasm_refuse_reason = reason  # type: ignore[attr-defined]
    exc.wasm_channel = "R"  # type: ignore[attr-defined]
    return exc


def channel_o_exception(rec: StatusRecord, ovf: int) -> OverflowError | MemoryError:
    """The pip channel-O outcome (#493a requirements §2: a Python-scalar result is exact in CPython
    but outside what the kernel computes exactly, and pip has no exact twin): a LOUD exception
    carrying `.wasm_channel == "O"` and `.wasm_ovf` (the `__ovf` value, which names the operation), so
    the V2.4 harness tells channel O from a channel-E exception (which carries `.wasm_err_code`).
    An i64 overflow and an inexact Int/Int `/` are an `OverflowError` (CPython returns a value: the
    documented loud refusal). A list-repeat count past the kernel's 32-bit heap is CPython's own outcome,
    `MemoryError` with CPython's empty message (W1 #596: the same type and text as the browser shim and the
    twinless glue, `__OVF_CAUSES[2]` in crates/pyths_codegen_wasm/src/settle_call.js); the cause and the
    remedy ride on `.detail` (the JS hosts' field) and an exception note, never in the message."""
    if ovf == OVF_LIST_REPEAT:
        # G3 C8 + W1 #596: CPython raises `MemoryError()` for `[x] * n` it cannot allocate; never a wrapped
        # length and never a CPython re-run on this path
        exc = MemoryError()
        exc.detail = (f"{rec.fn}: list repeat count out of range for the WASM fast path (the repeated list "  # type: ignore[attr-defined]
                      "cannot be held in the kernel's 32-bit heap; refused, no re-run on this path)")
        if hasattr(exc, "add_note"):  # 3.11+ (requires-python >= 3.10): the traceback shows the cause
            exc.add_note(exc.detail)  # type: ignore[attr-defined]
    elif ovf == OVF_HEAP_EXHAUSTED:
        # #625: a heap allocation the kernel's 32-bit linear memory cannot hold (or a refused memory.grow):
        # CPython's `PyErr_NoMemory()` -> `MemoryError()` with an empty message; nothing was written
        exc = MemoryError()
        exc.detail = (f"{rec.fn}: a heap allocation of the WASM fast path cannot be held in the kernel's 32-bit "  # type: ignore[attr-defined]
                      "linear memory (or memory.grow was refused by the sandbox cap); refused before anything was "
                      "written, no re-run on this path")
        if hasattr(exc, "add_note"):
            exc.add_note(exc.detail)  # type: ignore[attr-defined]
    elif ovf == OVF_INT_TRUEDIV:
        exc = OverflowError(f"{rec.fn}: int true division `a / b` with an operand that is not an exact double "
                            "(|x| > 2**53) needs the arbitrary-precision quotient (refused on the WASM fast path, no "
                            "re-run on this path; CPython returns the correctly rounded quotient)")
    else:
        exc = OverflowError(f"{rec.fn}: i64 overflow inside the WASM kernel (refused; no arbitrary-precision re-run on this path)")
    exc.wasm_channel = "O"  # type: ignore[attr-defined]
    exc.wasm_ovf = ovf  # type: ignore[attr-defined]
    return exc


def settle(
    rec: StatusRecord,
    marshal: Callable[[], Any],
    call_fn: Callable[[Any], Any],
    write_back: Callable[[], None],
    fallback: Callable[[], Any] | None = None,
    *,
    classify_trap: Callable[[BaseException], BaseException | None],
) -> Any:
    """The ONE settle order (module docstring). `classify_trap(e)` turns a GENUINE engine trap
    (wasmtime.Trap carrying a trap code) into its named refusal (WasmTrap / FuelExhausted) and
    returns None for anything else, which then propagates unchanged."""
    fault = _fault()
    # (entry) the record is cleared only when a WebAssembly run may have left it set (R-A3-6); from here the allocator
    # and the kernel run, so it is not known clean until the exit below proves it
    if fault != "no_entry_reset" and (not rec.clean or fault == "status_reset_always"):
        reset_status(rec)
    rec.clean = rec.clean and fault == "entry_keeps_clean"
    args = marshal()
    heap_exc: BaseException | None = None
    try:
        raw = call_fn(args)
    except Exception as e:  # noqa: BLE001 -- classified below; anything not a genuine trap re-raises
        # #585 round 8 (R8-1): the run did not return; whatever it noted is discarded with it (every arm below)
        if rec.notes is not None and fault != "exc_notes_carried":
            discard_notes(rec)
        # #493a channel R FIRST: a refusal is never the trap arm (no fallback re-run, no WasmTrap).
        code = read_refuse(rec) if fault != "refuse_skip" else 0
        if code:
            raise refused_exception(rec, code) from e
        refusal = classify_trap(e)
        if refusal is None:
            raise
        # #625: an allocation the kernel cannot hold sets `__ovf = OVF_HEAP_EXHAUSTED` just before its trap.
        # The cause is decided by THE classifier (trap code and `__ovf` together) and consumed here (never
        # left for the next call); memory is CPython's `MemoryError()` (the channel-O outcome of that cause)
        # where there is no twin, never a bare WasmTrap; fuel and a genuine trap keep `classify_trap`'s refusal
        if alloc_failure_cause(e, take_heap_cause(rec)) == ALLOC_MEMORY:
            heap_exc = channel_o_exception(rec, OVF_HEAP_EXHAUSTED)
            # the trap is not kept (MemoryError() carries no cause); its traceback runs through the engine's frame,
            # which holds the trap: dropped, so the cycle does not keep this call's frames alive
            e.with_traceback(None)
        if fallback is not None:
            return fallback()
        if heap_exc is None:
            raise refusal from e
    except BaseException:  # (KeyboardInterrupt / SystemExit out of the engine: the run's notes go with it)
        if rec.notes is not None and fault != "exc_notes_carried":
            discard_notes(rec)
        raise
    finally:
        # a call on this instance nested between the entry and this kernel (from `marshal`: a finalizer, a handler) may
        # have proven the record clean; this kernel ran after it, so only the exit below may prove it again
        rec.clean = rec.clean and fault in ("kernel_keeps_clean", "entry_keeps_clean")
    if heap_exc is not None:
        # raised OUTSIDE the handler: CPython's `MemoryError()` has no `__cause__` / `__context__` (the engine trap
        # is an implementation detail; its text rides on the exception's note). The local is dropped as it is
        # raised: kept, it is an exception -> traceback -> this frame -> exception cycle
        try:
            raise heap_exc
        finally:
            del heap_exc
    notes = rec.notes  # the success path: one byte of the region, no call (`take_notes` only if pending)
    if notes is not None and notes[0] and _notes_stale(rec, fault):  # (before any write-back: CPython's run)
        reset_status(rec)
        raise ModelStale(rec.fn)
    if fault == "status_drop":  # the adapter-bypass mutant: never read the status record
        write_back()
        return raw
    if fault == "write_back_on_ovf":
        write_back()
    ovf, code = read_status(rec)
    if ovf:
        reset_status(rec)
        if fallback is not None:
            return fallback()
        if fault == "channel_o_returns_value":  # NC49: the inexact raw value escapes channel O
            write_back()
            return raw
        raise channel_o_exception(rec, ovf)
    if code != 0 and fault == "raise_before_write_back":
        raise status_exception(rec, code, fault)
    if fault != "write_back_on_ovf":
        write_back()
    if code != 0:
        raise status_exception(rec, code, fault)
    # no trap, `__ovf` and `__err_code` read 0, `__refuse` 0 (its writers trap); a handled `raise X("msg")` leaves
    # `__err_msg` set, which the next entry clears
    rec.clean = rec.err_msg is None or fault == "clean_ignores_msg" or not rec.err_msg.value(rec.store)
    return raw


# ---------------------------------------------------------------------------------------------------------------
# Spine M3 (plans/PLAN_spine_M3.md §1.4; spec R-A2-6 / R-A2-11): THE batch arm of the status authority. Every
# `__pyths_batch_*` call's outcome is decided here and nowhere else (the single-reader lint,
# tests/pythscribe/data_engine/test_m3_single_authority.py): a host-level TRAP is classified FIRST, naming the
# OutRecord's row cursor (a trapped call is never success, even though its record still reads status 0); then
# the OutRecord status. The engine adapters (pandas / polars / the raw host-neutral `run_batch`) all reach it
# through `runtime._Instance.call_batch`.
# ---------------------------------------------------------------------------------------------------------------
ST_OK, ST_RAISED, ST_REFUSED_OUTPUT, ST_INTERNAL, ST_REFUSED_OP = 0, 1, 2, 3, 4
INTERNAL_OUT_OF_MEMORY = 1
INTERNAL_CODES = {1: "out-of-memory", 2: "bad-header", 3: "bad-type-tag", 4: "bad-missing-kind",
                  5: "bad-arg-slot", 6: "bad-reserved-field", 7: "bad-ovf-value"}
BATCH_TEST_FAULTS = frozenset({"batch_status_drop"})


class BatchOutOfMemory(Exception):
    """INTERNAL out-of-memory: the chunk's result buffers do not fit the sandbox; the caller retries at half size
    (R-A2-7), and a single row that still does not fit is refused naming it."""


def read_batch_status(fn: str, ret: Any, record: bytes, trap: BaseException | None, refuse_code: int, *,
                      row_base: int = 0, label_of: Callable[[int], Any] | None = None,
                      rerun: Callable[[int, type], BaseException | None] | None = None,
                      fuel: int | None = None, kernel_message: str | None = None, ovf: int = 0,
                      exceptions: CustomExceptions = NO_CUSTOM_EXCEPTIONS) -> None:
    """Return normally iff the batch call SUCCEEDED; otherwise raise the one exception its outcome maps to.

    `record` is the 96-byte OutRecord, `ret` the export's return value (None after a trap), `refuse_code` the
    `__refuse` global read after the call. Rows are batch-relative in the record; `row_base` makes them global
    (chunking) and `label_of(row)` gives the index label for the message. `rerun(row, exc_type)` returns CPython's
    own exception for the failing row (D-M3-3: the message authority on the pip lane) or None when CPython does
    not raise there (a divergence: `WasmInternalError`)."""
    from ..decorators import WasmEngineRefusal, WasmInternalError, WasmOutputOverflow, _refusal
    from . import FuelExhausted, WasmTrap

    status, row, code, msg, msg_len = struct.unpack_from("<IIIII", record, 0)
    fault = _fault()
    if fault == "fuel_no_cursor" and trap is not None:
        row = 0  # (mutant V-A2-7b no-cursor: the failing row is not read from the OutRecord cursor)
    grow = row_base + row
    label = label_of(grow) if label_of is not None else None
    where = f"row {grow}" + (f" (index {label!r})" if label is not None and label != grow else "")
    if fault == "fuel_status_first" and trap is not None and status == ST_OK:
        return  # (mutant V-A2-7b status-first: the record's status is read before the trap is classified)
    if trap is not None:
        import wasmtime as wt

        if refuse_code:
            reason = REFUSAL_REASONS.get(refuse_code, f"unknown-reason-{refuse_code}")
            if reason not in ("na-operation", "output-unrepresentable", "uint64-out-of-range", "int-truediv-inexact",
                              "output-int64-overflow", "complex-result"):
                raise WasmInternalError(f"{fn}: {where}: the kernel refused with an unknown reason id {refuse_code}")
            exc = _refusal(WasmEngineRefusal, _refusal_text(fn, where, reason), reason=reason, row=grow,
                           index_label=label)
            if reason == "output-unrepresentable":
                # the engine helpers' id 3 (`__pyths_ret_*` / `__pyths_retplain_*` / `__pyths_noneplain_*`): the kernel
                # RETURNED a missing value its output lane cannot hold. That is all the helper knows; whether the row
                # was GIVEN a missing value (OQ2 (b): only then may the default fallback run) is decided where the
                # row's inputs are, `data._batch.run_batch` (`missing_returned`). The size limits that share the reason
                # name carry neither mark and keep raising
                exc.returned_unrepresentable = True
            raise exc
        if isinstance(trap, wt.Trap) and trap.trap_code == wt.TrapCode.OUT_OF_FUEL:
            raise FuelExhausted(f"{fn}: {where}: fuel budget of {fuel} per row exhausted (execution bounded by the "
                                "sandbox)") from trap
        if alloc_failure_cause(trap, ovf) == ALLOC_MEMORY:
            # #625: the kernel's `__alloc` refused (the 32-bit heap or the sandbox cap): the chunk halves (R-A2-7)
            raise BatchOutOfMemory(f"{fn}: the chunk's working memory exceeds the sandbox memory") from trap
        if isinstance(trap, wt.Trap) and trap.trap_code == wt.TrapCode.MEMORY_OUT_OF_BOUNDS:
            raise BatchOutOfMemory(f"{fn}: {where}: out of bounds of linear memory") from trap
        raise WasmTrap(f"{fn}: {where}: wasm trap: {str(trap).splitlines()[0]}") from trap
    if _fault() == "batch_status_drop":
        return  # the adapter-bypass mutant: the record is never read (V-F1 / the conformance matrix's control)
    if ret != status:
        raise WasmInternalError(f"{fn}: the batch entry returned {ret!r} but its OutRecord says status {status}")
    if status == ST_OK:
        return
    if status == ST_RAISED:
        name = code_class(code)
        fresh = True
        if rerun is None:
            # #585: a user class (code >= 100) as the scalar lane resolves it: CPython's raise at raise time when a
            # namespace is bound, the stand-in when none ever was, loud when the binding was lost. No rerun: this is
            # the one executor of the raise
            custom = exceptions.raise_time(fn, code, kernel_message) if name is None else None
            if custom is not None and isinstance(custom[0], WasmInternalError):
                raise custom[0]  # a lost binding is loud
            mapped = code_exception(code, kernel_message)  # #565: a generated code carries CPython's args
            if mapped is None and custom is not None:
                mapped, fresh = custom
            etype = ERROR_TYPES[name] if name is not None else Exception
            exc = mapped if mapped is not None else (etype(kernel_message) if kernel_message is not None else etype())
        else:
            # #585 round 3: the rerun is the ONE executor of the raise (CPython's own run of the UDF against the same
            # namespace); the decode only predicts what it may raise (`rerun_expect` runs no user code), so a
            # constructor / factory runs exactly once, as in CPython
            expect = exceptions.rerun_expect(fn, code, kernel_message) if name is None else None
            if isinstance(expect, BaseException):
                raise expect  # a lost binding is loud on every arm, rerun or not
            if expect is not None:
                exc = rerun(grow, expect.etype)
                if exc is not None and not expect.ok(exc):
                    exc = None
                if exc is not None and expect.held is not None and exc is expect.held:
                    fresh = False  # the user's own object: raised untouched
            else:
                exc = rerun(grow, ERROR_TYPES[name] if name is not None else Exception)
        if exc is None:
            raise WasmInternalError(
                f"{fn}: {where}: the kernel raised {name or f'custom exception code {code}'} where CPython's own run of "
                "the UDF on the same observed value does not raise it -- a divergence, refused (never a value)")
        if fresh:
            host_annotate(exc, code, f"raised inside the engine kernel `{fn}` at {where} (pip lane: CPython's own message)")
        raise exc
    if status == ST_REFUSED_OUTPUT:
        reason = REFUSAL_REASONS.get(code, f"unknown-reason-{code}")
        if reason == "output-int64-overflow":
            raise _refusal(WasmOutputOverflow, f"{fn}: {where}: int result does not fit int64; engine=\"python\" would "
                           "produce a uint64/object column; refused rather than wrapped", reason=reason, row=grow,
                           index_label=label)
        if reason == "output-unrepresentable":
            raise _refusal(WasmEngineRefusal, _refusal_text(fn, where, reason), reason=reason, row=grow, index_label=label)
        raise WasmInternalError(f"{fn}: {where}: REFUSED_OUTPUT with an unknown code {code}")
    if status == ST_REFUSED_OP:
        reason = REFUSAL_REASONS.get(code)
        if reason not in ("uint64-out-of-range", "int-truediv-inexact", "na-operation"):
            raise WasmInternalError(f"{fn}: {where}: REFUSED_OP with an unknown code {code}")
        raise _refusal(WasmEngineRefusal, _refusal_text(fn, where, reason), reason=reason, row=grow, index_label=label)
    if status == ST_INTERNAL and code == INTERNAL_OUT_OF_MEMORY:
        raise BatchOutOfMemory(f"{fn}: the chunk's result buffers exceed the sandbox memory")
    if status == ST_INTERNAL:
        raise WasmInternalError(f"{fn}: the batch entry refused its input ({INTERNAL_CODES.get(code, code)}): a host "
                                "wrote a batch that is not the arrow-batch-v1 layout of this kernel's lanes")
    raise WasmInternalError(f"{fn}: unknown OutRecord status {status}")


_REFUSAL_TEXT = {
    "output-int64-overflow": "int result does not fit int64; refused rather than wrapped",
    "output-unrepresentable": "the kernel returned None (or pd.NA) where the output lane cannot hold it (the "
                              "return annotation is not `| None`, or a pd.NA slot was returned)",
    "uint64-out-of-range": "a uint64 value >= 2**63 does not fit the kernel's int (int64; a wider int is not supported yet)",
    "na-operation": "an operation on a pd.NA value that pandas would propagate as NA (a kernel models only "
                    "`is None`, truthiness, float() / int() and math.isnan); refused rather than guessed",
    "int-truediv-inexact": "int `/` with an operand |x| > 2**53 needs the exact quotient; refused",
    "complex-result": "a negative number to a fractional power is a complex number in CPython, which a float "
                      "column cannot hold; refused",
}


def _refusal_text(fn: str, where: str, reason: str) -> str:
    return f"engine=wasm: `{fn}` {where}: {_REFUSAL_TEXT[reason]} [{reason}]"
