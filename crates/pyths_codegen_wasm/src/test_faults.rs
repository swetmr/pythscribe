//! Mutation controls for the ONE `settleCall` body (spec 23-09-26, validation V-F2/V-F3/V-F4 and the
//! V-EH-M registry). Compiled ONLY under the `test-faults` cargo feature: a shipped `pyths` has no
//! `--test-fault` flag (clap rejects it), so a faulted body can never ship or count as V-F4 drift.
//!
//! Each fault patches exactly one step of `settle_call.js` by an exact-substring edit; an anchor that
//! is missing (the body drifted) or an unknown fault name PANICS -- a control that silently does
//! nothing would be a vacuous control. The pip-runtime twin of these controls is
//! `PYTHSCRIBE_TEST_FAULT` in `pythscribe/runtime/status.py`; the shim/chunk controls are served by
//! the test harness from the glue this module produces (one mutation authority for every JS copy).

use std::cell::RefCell;
use std::sync::OnceLock;

/// Every registered body fault (V-EH-M's glue/shim rows that live in the settle body).
pub const FAULTS: &[&str] = &[
    // step (0): the #358/#364 boundary reroute removed (r8 B1) -> plist([2**63+7]) RangeError
    "glue_no_boundary_reroute",
    // step (0) predicate widened back to `instanceof RangeError` (r9 SF4)
    "broad_marshal_predicate",
    // step (0) swallows: `return fallback && fallback()` (r9 NIT8)
    "step0_swallow",
    // a try/catch around write-back + raise that re-runs the twin (r7 B1) -> [2, 0]
    "fault_classifier_widened",
    // step (2) never re-runs the twin on a trap (r7 SF2)
    "glue_no_twin_on_trap",
    // step (3) refuses on __ovf instead of re-running the twin
    "glue_no_twin_on_ovf",
    // W1 (#596): the twinless refusal ignores the cause code (every value -> the i64 text, the pre-W1 body)
    "ovf_cause_table_off",
    // step (4) raises BEFORE writing back (today's pip/shim order) -> [0, 0]
    "glue_raise_before_write_back",
    // the write-back runs before the __ovf check (surfaces a wrapped buffer)
    "write_back_on_ovf",
    // (entry) the stale-status clear dropped (V-F2 no-reset / entry-clear-dropped)
    "no_entry_reset",
    // (entry) the clear without its presence guards (r9 SF2) -> TypeError on an EH-free kernel
    "unguarded_entry_clear",
    // step (4) never raises: the adapter-bypass mutant (V-F1), the status record is not read
    "status_drop",
    // #625: step (2) ignores the OVF_HEAP_EXHAUSTED cause (a refused allocation is a bare WasmTrap again)
    "glue_heap_cause_ignored",
];

/// Codegen (not settle-body) faults, read by the emitter itself: #515 `no_post_call_check` drops
/// the pending-error check after a user call (`emit::post_call_check_off`), so the shipped-path
/// SPOTs (`tests/pythscribe/test_err_propagation_515.py`) can show the v0.2.9 store-after-raise
/// through pip / glue / direct.
/// #515 r1: `assign_target_before_rhs` / `aug_double_eval` / `ann_subscript_drop` restore the
/// pre-fix assignment evaluation order (`emit::emit_assign` / `emit_aug_subscript`), so the
/// shipped-path order SPOTs in the same test module go RED.
pub const CODEGEN_FAULTS: &[&str] = &[
    // #585 round 2: every raise argument form admitted again (the `[raise-args]` refusal skipped: the round-1 set)
    "raise_args_admitted",
    // the command line says nothing about a function refused for an exception class of its module
    "own_exc_message_off",
    // the command line takes every `[exc-shadow]` refusal for one of a class of the module (a warning for an explicit
    // `@wasm` under js+wasm, a default line elsewhere), also where the module has no such class
    "own_exc_downgrade_wide",
    // the glue decodes a raise's message with JavaScript's default decoder, which drops a leading U+FEFF
    "kernel_text_bom",
    // #585 round 2: the glue's repeated-key scan of the `pyths.abi` text skipped (the round-1 lossy `JSON.parse`)
    "glue_dup_keys_ignored",
    // #565 round 2 (sweep5b B1): plants the error-channel sink check must refuse at the codegen output
    "err_ledger_6_for_39",
    "err_ledger_off_table",
    "err_ledger_user_wrong_class",
    "err_ledger_table_row_dropped",
    "err_ledger_mislabel",
    // ... and the publish half: the splice adds one error-channel write
    "err_ledger_splice_adds_write",
    // W1 (#509/#504, plans/PLAN_W1.md C-A1): the heap base emitted 4 past its 8-aligned value
    "heap_base_unaligned",
    // #625 (plans/RCA_625.md): the pre-fix wrapping `__alloc`; a refused grow trusted; the HEAP_LIMIT test
    // dropped; the call sites' size products unguarded
    "alloc_wrap",
    "alloc_grow_ignored",
    "alloc_no_limit",
    "alloc_size_unguarded",
    "no_post_call_check",
    "assign_target_before_rhs",
    "aug_double_eval",
    "ann_subscript_drop",
    // #515 r4: the operator table skipped at admission / at the emitter's operator entry points,
    // and `abs`'s i32 fallback evaluating its argument three times again.
    "op_table_admission_off",
    "op_table_emit_off",
    "abs_triple_eval",
    // #611: the nested 2-D subscript `a[i][j]` back on the tuple form's order (both axes, then one check).
    "nested_2d_eager_axes",
    // nanprop (owner Q-nanprop-1 = B): `emit::emit_f64_neg` / `emit_f64_abs` emit the bare `f64.neg` / `f64.abs`
    // again, which binaryen `-Os` and Cranelift rewrite around (`(-a) + b` -> `b - a`, `(-a) * (-b)` -> `a * b`,
    // `abs(x / y)` -> `abs(x) / abs(y)`): the NaN-sign sweep's composite PROPAGATION rows go RED
    // (tests/pythscribe/data_engine/test_nanprop_sweep.py)
    "f64_sign_opcodes",
    // #493a A-M3b paired controls (numrepr_cells.rs / numrepr_table.rs / emit.rs): the D5p
    // sequence mutants (NC36 a/b/c), the C.4 exactness test dropped (NC48), the runtime table
    // override (NC28), the D5b guards dropped, `0 ** -k` back on channel O, the expected-cell
    // flips (NC35), and the typed-phase backstop disabled (NC50; and its live half).
    "nc36a_pow_nan_step_dropped",
    "nc36b_pow_zero_base_early",
    "nc36c_pow_neg_overflow_dropped",
    "nc48_idiv_no_exact_test",
    "nc28_table_override",
    "math_guards_off",
    "int_pow_zero_base_ovf",
    "nc35_table_override",
    "nc50_backstop_off",
    "err_propagation_off",
    // #717: a handler takes `__err_code` out but leaves the caught raise's `__err_msg` pending
    "handler_keeps_msg",
    // #534 NC39 (a): every non-frozen CORE-MATH call lowered to a `math` HOST import again.
    "crm_host_import",
];

/// Spine 2.7a (plan §5 B2): the write-back analysis mutants (g)(h)(k)(l). `pyths_hir` cannot read this
/// registry, so `mutates_faults()` (below) is the ONE adapter that turns the active fault into the
/// plain-data `pyths_hir::MutatesFaults` passed DOWN into `analyse_list_params_with_faults`. M-B's
/// `rows_of` calls it; the shipped binary (no `test-faults` feature) never compiles this module, so it
/// calls the default-only `analyse_list_params`.
pub const MUTATES_FAULTS: &[&str] = &[
    "mutates_every_list_param",
    "mutates_misses_augassign",
    "mutates_narrow_trusted",
    "mutates_immediate_base",
];

/// Spine 2.7a M-B/M-C (plan §5): the section-writer and optimizer mutants. `abi_rows_dropped` makes
/// the ONE section site write the rows-less contract form (`abi::module_section_json`);
/// `constant_section_reappend` makes `optimize::preserve_sections` re-append the CONSTANT
/// `abi::abi_section_bytes()` instead of the input's own section (the pre-2.7a bug, §1.7).
/// #585: `abi_exceptions_dropped` makes the section site omit the module's `exceptions` rows (every host
/// then falls back to a generic `Exception` for a user class: the paired RED control of the table).
/// #585 round 5: `exc_rows_all_closed` marks every row closed (no `live` flag: a host without the module's namespace
/// decodes the compile-time class for every escaping raise, the round-1..4 view; the paired RED control of the
/// closed-row census).
/// #585 round 6/7: `exc_uses_dropped` omits the section's `exception_uses` (and so the note region): the bound host
/// never checks a class a run read; `exc_note_dropped` keeps both but emits no note; `exc_handler_note_dropped` notes
/// raises only (a handler's class is never reported). The paired RED controls of the error-path model check.
pub const ABI_FAULTS: &[&str] = &[
    "abi_rows_dropped",
    "constant_section_reappend",
    "abi_exceptions_dropped",
    "exc_rows_all_closed",
    "exc_uses_dropped",
    "exc_note_dropped",
    "exc_handler_note_dropped",
];
/// #634: the binding-inventory pass (`bindings.rs`), one decision of its `Python/symtable.c` port each.
pub const BINDINGS_FAULTS: &[&str] = &[
    "bindings_class_encloses",
    "bindings_comp_first_iter_inner",
    "bindings_walrus_binds_in_comprehension",
    "bindings_walrus_global_ignored",
    "bindings_global_decl_ignored",
    "bindings_class_local_dropped",
    "bindings_defaults_inner",
    "bindings_decorators_inner",
    "bindings_math_attr_dropped",
    "bindings_import_binds_dotted",
    "bindings_annotation_read",
    "bindings_enclosing_global_ignored",
    "bindings_augassign_no_read",
    // the module's `pyths.bindings` lists no global while the `--engine-bindings` query does
    "bindings_section_drops_globals",
    "bindings_runtime_ref_recorded",
];

/// Spine M3 (`plans/PLAN_spine_M3.md` §5): the engine-module mutants (paired controls of the M3 exit):
/// the batch entry skips the `__ovf` read (3a wrap), forces the slot kind 0 (Optional dropped), drops the
/// UINT64 >= 2^63 load refusal, and the engine operation table is bypassed at admission.
pub const ENGINE_FAULTS: &[&str] = &[
    "engine_ovf_ignore",
    // spine M5 (V-A3-1): an import SOURCE on the engine path -- engine admission lets `math.<f>` through and the
    // NC39 lowering emits it as a host `math` import -- which the import rule's ONE compile-time authority
    // (`engine::check_engine_module`) must refuse; and the same with that authority planted OFF, so the admitted
    // module imports `math.<f>` and fails to instantiate on a host-function-free JVM host (the two-host gate)
    "engine_math_host_import",
    "engine_math_host_import+engine_import_rule_off",
    "engine_optional_kind_dropped",
    "engine_uint64_sign_wrap",
    "engine_table_bypass",
    // review r1 S4: the `and` / `or` rows removed (their consultation is not vacuous)
    "engine_and_or_rows_dropped",
    // the engine-only calls (`engine_check.rs`): their table rows removed (the calls are refused: the rows are
    // consulted), and one mutant per lowering -- `round` without round-half-to-even, `math.copysign` without the
    // sign of `y`, `min` / `max` swapped
    "engine_math_rows_dropped",
    "engine_round_nearest_dropped",
    "engine_copysign_sign_dropped",
    "engine_min_max_swapped",
    // the correctly rounded routines of an engine kernel: the link step skipped (the module keeps its placeholder
    // import and the import rule refuses it), and the typed `pow` decision off (a float `**` has no routine)
    "engine_link_skipped",
    // E2.1 (one publish authority): the publish gate skipped inside `crm::publish`; the engine publish keyed on
    // `crm_routines` again (a NUM-only module keeps its placeholder); a valid custom section appended to the engine
    // module AFTER the publish (`run_engine`)
    "publish_skips_verify",
    "engine_publish_keyed_on_crm",
    "engine_mutate_after_publish",
    // E2.2 (number to text on the engine path): the codec not collected for engine modules; `str_body` forced true /
    // ignored (E1's lane-only rule) / decided on the pre-projection body (rev. 2's predicate); the `is None` fold
    // read from the lane fact alone; the scalar export dropped for every string-machinery plan; the engine UCD
    // refusal removed (compound with `ucd_arms_live`)
    "engine_codec_unlinked",
    "engine_str_body_always",
    "engine_str_body_ignored",
    "engine_str_body_pre_projection",
    "engine_str_body_counts_docstring",
    "engine_str_body_counts_containers",
    "engine_fold_lane_only",
    "engine_str_body_drops_scalar_export",
    "engine_np_repr_admitted",
    // e2build3 M-I: the text scope's inclusion list not read (every composition admitted: the pre-fix admission, and
    // the derivation's build of the candidates); the `+` entries with an `np.bool_` operand, which the derivation does
    // not establish, planted on the list
    "engine_inclusion_open",
    "engine_inclusion_unchecked_entry",
    // the `%` and `math.atan2` entries with a float operand restored to the text scope's list (not exact on Windows,
    // whose C library keeps a signalling NaN in `fmod` and whose `atan2` NaN is not recorded)
    "engine_inclusion_restored_entry",
    // e2build4 M-M: the row module's provenance stops at every call boundary (no argument reaches a parameter, no
    // result reaches its call: round 3's helpers seen with Python scalars)
    "engine_provenance_call_boundary_dropped",
    // e2build8 (the merge base's refusals kept): `str_body` read from a typer walk that stopped (the partial scan);
    // the boundary's re-derivation of a refused body-text kernel dropped (the str route's own refusal is returned);
    // every such refusal taken for one of E2's own rules (the probing compile not consulted); and the OBSERVER of
    // the probing compile: E2's own rules lifted for the whole compile, so "this kernel compiles once E2's rules are
    // lifted" is visible from outside (the evidence's classification of a changed refusal)
    "engine_str_body_partial_scan",
    "engine_refusal_rederivation_dropped",
    "engine_refusal_always_e2_rule",
    "engine_e2_rules_lifted",
    "engine_slot_format_admitted",
    "engine_pow_probe_off",
    // the maths admission's checks: a `None` slot's check before a later argument that can raise; a NaN operand of a correctly rounded routine / of `**` left to the routines'
    // canonical NaN; a possible NumPy scalar of a row kernel passed to a type-protocol operation
    "engine_slot_order_check_dropped",
    "engine_libm_nan_dropped",
    "engine_np_protocol_unchecked",
    // e5rows2 N3: NumPy provenance stops at a call (each user function seeded alone)
    "engine_np_call_provenance_dropped",
    // e5rows: a float `range` bound refused again / its loop skipped instead of raising TypeError
    "engine_range_float_refused",
    "engine_range_float_no_raise",
    // the K2 projection stops reporting the keys read as `row.<attr>` (a polars row is a dict, so the
    // polars row entry must refuse them; with the report gone `row.k` would compile as the field `k`)
    "engine_project_attr_unreported",
    // spine M4 (`plans/PLAN_spine_M4.md` §5): the K2 projection's pandas.Series attribute list skipped (`row.name`
    // compiles as the column), the DICT reader ignoring a null dictionary value (TO-SF4), and the two-slot `==`
    // guarding only its left kind
    "engine_row_attr_unchecked",
    // the static attribute table restored to the UNION over the supported pandas minors (pandas 3's
    // valid `row.first` refused again): the paired control of the per-version attribute decision
    "engine_row_attrs_union",
    "engine_dict_null_value_ignored",
    "engine_two_slot_left_only",
    // the M4 review fold (r1 S2 / S1+N-2): the projection's closing walk skips the ALIAS names (an alias left in an
    // unwalked form is unbound), and a CALLED attribute of the first parameter is read as a row field again
    "engine_alias_unchecked",
    "engine_row_call_as_field",
    // K2NS (codex r2 on A4-R; r1 SF-2 split it per class): ONE class of engine-synthesised identifier spelled back
    // in the user namespace (`__pyths_<base>`, the pre-fix spelling), so a user binding shadows it again -- the
    // field variables, the kind parameters, the helpers (`engine::NameClass::fault`)
    "engine_field_names_in_user_ns",
    "engine_kind_names_in_user_ns",
    "engine_helper_names_in_user_ns",
    // the V-A3-7 grid's guard-removed mutants: the shipped scalar cells' own `cfg(test)` mutants, reachable on the
    // shipped path of a test-faults build under the same names (zero-divisor raise, the exact int/float compare,
    // CPython float `//`, the exact-double int `/`, the negative-shift ValueError, the guarded int(float))
    "div_zero_raise_off",
    "mixed_cmp_naive",
    "floordiv_naive",
    "idiv_exact_weak",
    "neg_shift_ovf",
    "float_to_int_trunc_sat",
    // A.4 A4-E (`plans/PLAN_a4e.md` §4): the str lanes' compiler mutants -- V-A4-11 missing-is-falsy (a nan slot
    // reads falsy), operand-collapsed (`and` / `or` read a missing operand as ''), over-refusal (every str slot lane
    // refused), annotation-trust (a str slot typed from the annotation: plain `str`, missing rows loaded as '');
    // V-A4-13 no-row-reset / reset-over-result and the witness-validity stats (OutRecord A / B)
    "engine_str_missing_falsy",
    "engine_str_operand_collapsed",
    "engine_str_slot_refused",
    "engine_str_missing_empty",
    "engine_str_no_row_reset",
    "engine_str_reset_over_result",
    "engine_str_row_stats",
    // a4e r1 B1 / B2: the (nan, nan) row of `+` / an ordering raises; a cell raises when its operand is read
    "engine_str_both_missing_raises",
    "engine_str_cell_at_read",
    // E9 (`int(s)` / `float(s)` on the engine path, `str_ucd.rs`): the parse entries not collected; the parse
    // status read as success; an out-of-int64 literal raised as `ValueError` (catchable) instead of channel O; the
    // 640-character digit-limit rule dropped; the Unicode transform not cut after its `'?'`; a code point whose
    // answer differs between supported interpreters answered from the 16.0 table instead of refused
    "engine_parse_unlinked",
    "engine_parse_status_ignored",
    "engine_parse_ovf_as_valueerror",
    "engine_parse_no_digit_limit",
    "engine_tnum_no_cut",
    "engine_tnum_divergent_admitted",
    // E9: the `try` / `except` / `else` desugar skipped (the WASM backend's refusal of `else` comes back)
    "engine_try_else_dropped",
    // E9 (more mutants of the changed lines): the base used unclamped; the transform run before the base check; a
    // transformed digit off by one; a Unicode space transformed as `'?'`; the `try` / `else` flag set at the body's
    // start; the `else` block placed inside the protected body
    "engine_parse_base_unclamped",
    "engine_parse_transform_before_base",
    "engine_tnum_digit_off_by_one",
    "engine_tnum_space_dropped",
    "engine_try_else_flag_first",
    "engine_try_else_inside",
    // E9: the `reversed` / `enumerate` str-iteration rewrite skipped; the rewrite's index read from the front for
    // `reversed`
    "engine_str_iter_dropped",
    "engine_str_iter_forward",
    "engine_str_iter_counter_off",
    // spine M6 (E11, the paired controls of four V-rows): V-A1-2 a deliberately wrong kernel (the UDF's `+ 1`
    // compiled as `+ 2` in every `return` of the specialised body); V-A2-5d channel R mapped onto channel E (the
    // refusal stub sets `__err_code` to TypeError and returns instead of trapping, so a user handler runs);
    // V-A2-6c the coerce-at-return mutant (`numrepr::bind` answers a numeric HostReturn pair with a conversion
    // again, the deleted `emit_return_coerce`); V-A2-10 an Optional return's `None` stored as a value (the
    // validity bit left 1)
    "engine_wrong_kernel",
    "engine_refuse_as_exc",
    "engine_return_coerce",
    "engine_none_validity_kept",
];

/// A.4 A4-R (spec 22-10-26-lib-a4-string-subset, validation V-A4-1..V-A4-3, V-A4-14, V-A4-15,
/// V-A4-17): the string-representation mutants read by `str_view::str_fault` (the codegen) and by
/// `admission_faults` (the admission arms). Each names its V-row control.
pub const STR_FAULTS: &[&str] = &[
    // V-A4-1: `__strFinish` writes flag 1 always / cplen = len / flag 3 for a walk view (the probe)
    "str_lying_flag",
    "str_lying_cplen",
    "str_walk_flag_probe",
    // V-A4-1 loose-flag-test: the consumer tests `flag != 0` / `flag & 1` / `flag > 0`
    "str_flag_ne0",
    "str_flag_and1",
    "str_flag_gt0",
    // V-A4-1 missing-finish: the `+` lowering forges a header (valid ptr/len/cplen, NO flag write)
    "str_missing_finish",
    // V-A4-1 finish-before-fill: the `+` lowering finishes its OutBuf before the copies
    "str_finish_before_fill",
    // V-A4-1 propagated-flag: `+` copies its LEFT operand's flag; and the exact AND plant (GREEN)
    "str_propagated_flag",
    "str_and_flag",
    // V-A4-2 forge-behind-local / -call / -merge: a token not traced to its sources; unnarrowed-use
    "str_forge_local",
    "str_forge_call",
    "str_forge_merge",
    "str_unnarrowed_len",
    // V-A4-3: `emit_call` targets the export WRAPPER; a literal finished once per module into a global
    "str_call_the_wrapper",
    "str_literal_in_global",
    // V-A4-15: `__strFinish` + the codec emitted in every module (A4-0's harness plant, moved here)
    "always_emit_str",
    // V-A4-17: the str method arm restored to `_ => I32Const(0)` (with `admit_str_unlowered` admission)
    "str_method_arm_restored",
    // the reachability rule's arm counters (validation preamble): `__a4_arm_ascii` / `__a4_arm_walk`
    "a4_arm_counters",
    // V-A4-4 / V-A4-5 (the glue): the codec without its well-formedness check (a bare TextEncoder:
    // U+FFFD), a non-fatal decoder, the BOM-sniffing decoder; the glue skipping the `str_layout` field
    "str_codec_lenient",
    "str_codec_nonfatal",
    "str_codec_bom",
    "glue_str_layout_skip",
    // S-1: the emitter reads the raw module (a docstring is pooled / lowered again)
    "noop_str_stmt_emitted",
    // the COMBINED plants (`a+b`, read by `str_view::str_fault`): the loose-flag tests under the
    // walk-flag probe (§4.1), the AND plant under the probe (T-27), the probe with the arm counters
    // A.4 A4-E S-2 (V-A4-21): byte semantics -- flag 1 AND cplen = len: byte `len`, byte indices and slices
    "str_lying_flag+str_lying_cplen",
    "str_flag_ne0+str_walk_flag_probe",
    "str_flag_and1+str_walk_flag_probe",
    "str_flag_gt0+str_walk_flag_probe",
    "str_and_flag+str_walk_flag_probe",
    "a4_arm_counters+str_walk_flag_probe",
    // A.4 A4-O (validation V-A4-6 / V-A4-7 / V-A4-8 / V-A4-22): `s[i]` reads byte i; `find` returns the byte offset
    // (V-A4-6 no-convert = V-A4-7 M1) / the UTF-16 offset; the conversion counts continuation bytes (V-A4-7 M4);
    // the ordering by UTF-16 units; `center` without CPython's odd-padding term; `split` ignores maxsplit; the
    // binder's lowering ignores keywords; `append` never grows; a list element / a loop variable forged (S4 shape)
    "str_byte_index",
    "str_find_no_convert",
    "str_find_utf16",
    "str_m4_cont_count",
    "str_cmp_utf16",
    "str_naive_center",
    "str_maxsplit_dropped",
    "str_kw_dropped",
    "str_list_no_grow",
    "str_list_forge",
    "str_loopvar_forge",
    // A.4 A4-O V-A4-20: every string helper emitted in every string module
    "str_emit_all_helpers",
    // in-kernel str speed: the pre-port shapes (perf-row controls: `x in s` through the general `__s_find`;
    // an iterated character copied by `memory.copy` with no one-character cache); and the wrong-value controls of
    // the ported shapes (the literal set's halves swapped; the cache's finished set keyed on `byte % 64`; the copy
    // helper without its last overlapping word)
    "str_contains_via_find",
    "str_iter_fresh_copy",
    "str_contains_set_wrong_half",
    "str_iter_cache_lo_only",
    "str_copy_no_tail",
    // the code-point-length rejection (`len1 < len2`) dropped at every searching site (contains, split, partition,
    // replace): the mixed-width witnesses' fuel ceilings go RED
    "str_cplen_guard_dropped",
    // #633: the kind rejection (`kind1 < kind2`; `replace`'s `maxchar < maxchar_str1`) dropped at every searching site;
    // the class recomputed from the bytes at every operation (the per-search shape); the value controls: a
    // non-monotone class (kind 4 classed as kind 1; kind 1 classed as kind 4), the compare flipped, count's
    // rejection answering -1
    "str_kind_guard_dropped",
    "str_kind_per_search",
    "str_kind_ucs4_as_ucs1",
    "str_kind_ucs1_as_ucs4",
    "str_kind_compare_flipped",
    "str_kind_count_minus1",
    // replace's `maxchar < maxchar_str1` degraded to the kind test (a Latin-1 `old` searched in an ASCII string)
    "str_maxchar_as_kind",
    // A.4 A4-O review r1 B2: `__s_bound` keeps only the post-multiply test (the wrapping `i64.mul` bound:
    // `'abcd' * 2**62` passes as 0 instead of trapping)
    "str_wrapping_bound",
    // A.4 A4-O review r1 B1 (the pre-fix shapes): `__l_append` relocates the whole list on growth and returns
    // the new address (an alias goes stale); the str `for` over a list caches `len` before the loop
    "str_list_relocating_append",
    "str_for_cached_len",
    // MU3 (validation V-U11 / V-U12): the fast path's wrong entry for 'I'; the `translate` output sized as its input;
    // `upper` routed through the byte loop (the resurrected `emit_string_case`); a pooled literal's flag hard-coded
    "ucd_wrong_ascii_entry",
    "ucd_translate_fixed_width",
    "ucd_byte_case",
    "str_literal_flag",
    // the same, on a build whose U-4 arms are admitted (`ucd_arms_live`, read by `admission_faults`)
    "ucd_arms_live+ucd_wrong_ascii_entry",
    "ucd_arms_live+ucd_translate_fixed_width",
    "ucd_arms_live+ucd_byte_case",
    "ucd_arms_live+str_literal_flag",
    "ucd_arms_live+str_lying_flag",
    "ucd_arms_live+str_propagated_flag",
    // E2.2 control (i): the engine UCD refusal removed on a build whose arms are admitted
    "ucd_arms_live+engine_ucd_refusal_dropped",
];

/// The admission mutants (`pyths_hir::AdmissionFaults`, passed DOWN as data like `MutatesFaults`).
/// `implicit_none_zero_default` skips the implicit-None exit refusal, so a `-> int` function that
/// can fall off its end is admitted again and returns the end-of-body zero sentinel (the pre-fix
/// silent wrong value; `tests/pythscribe/test_wasm_implicit_none.py` goes RED on it).
pub const ADMISSION_FAULTS: &[&str] = &[
    "implicit_none_zero_default",
    // E9: the typed `int(s)` / `float(s)` arm's mutants (see `pyths_hir::AdmissionFaults`)
    "parse_mode_unguarded",
    "parse_float_kind_int",
    "parse_entry_swapped",
    "str_iter_seq_any_kind",
    // A.4 V-A4-14: the request kind ignored (automatic routing admits strings)
    "auto_admits_str",
    // A.4 V-A4-17: `s.expandtabs()` admitted without a lowering (so it reaches the codegen's str method arm)
    "admit_str_unlowered",
    // A.4 V-A4-3: a lone-surrogate literal admitted (the `lone-surrogate` refusal skipped)
    "lone_surrogate_literal_admitted",
    // A.4 S-1: the admission reads the raw module (a docstring counts as a str value again)
    "noop_str_stmt_counted",
    // A.4 codex r1 B2: a str kernel that is also an array (frozen) kernel admitted again
    "frozen_str_admitted",
    // A.4 A4-O V-A4-8: the binder admits a dict display in a str slot / a keyword for a positional-only parameter
    "binder_dict_positional",
    "binder_posonly_kw",
    // A.4 A4-O V-A4-9: the binder admits `replace(..., count=...)` (a keyword only on 3.13+)
    "binder_version_specific",
    // MU3: the U-4 arms admitted before `str_binder::UCD_ARMS_LIVE` flips (the test builds' way to run them)
    "ucd_arms_live",
    // the handler admission by operator (every division-family operator refused, whatever its operands: correct
    // kernels refused) / unchecked (a handler raise admitted: its `__context__` is lost)
    "handler_raise_by_operator",
    "handler_raise_unchecked",
    // #585 round 2: a builtin exception name the module rebinds admitted as the builtin (the `[exc-shadow]`
    // refusal skipped)
    "exc_shadow_admitted",
    // #585 round 3: a raise / handler name that is LOCAL in the function admitted (the `[exc-scope]` refusal skipped:
    // the decoder's `LOAD_GLOBAL` then answers for a local)
    "exc_scope_admitted",
    // a function that raises or handles a class of its own module admitted again: the kernels main compiled before
    // that rule (the hosts still load them)
    "own_exc_unchecked",
];

/// The active fault as `AdmissionFaults` data (`Default` when no admission fault is active). The
/// ONLY non-test constructor of a non-default `AdmissionFaults`.
pub fn admission_faults() -> pyths_hir::AdmissionFaults {
    let a = active();
    let is = |n: &str| a.as_deref() == Some(n);
    pyths_hir::AdmissionFaults {
        implicit_none_exit_off: is("implicit_none_zero_default"),
        auto_admits_str: is("auto_admits_str"),
        admit_str_unlowered: is("admit_str_unlowered") || is("str_method_arm_restored"),
        lone_surrogate_literal_admitted: is("lone_surrogate_literal_admitted"),
        noop_str_stmt_counted: is("noop_str_stmt_counted"),
        frozen_str_admitted: is("frozen_str_admitted"),
        binder_dict_positional: is("binder_dict_positional"),
        binder_posonly_kw: is("binder_posonly_kw"),
        binder_version_specific: is("binder_version_specific"),
        ucd_arms_live: a
            .as_deref()
            .is_some_and(|x| x.split('+').any(|p| p == "ucd_arms_live")),
        parse_mode_unguarded: is("parse_mode_unguarded"),
        parse_float_kind_int: is("parse_float_kind_int"),
        parse_entry_swapped: is("parse_entry_swapped"),
        str_iter_seq_any_kind: is("str_iter_seq_any_kind"),
        handler_raise_by_operator: is("handler_raise_by_operator"),
        handler_raise_unchecked: is("handler_raise_unchecked"),
        exc_shadow_admitted: is("exc_shadow_admitted"),
        exc_scope_admitted: is("exc_scope_admitted"),
        // (a control of what a module says about its exception classes needs a kernel that reaches one)
        own_exc_unchecked: [
            "own_exc_unchecked",
            "abi_exceptions_dropped",
            "exc_rows_all_closed",
            "exc_uses_dropped",
            "exc_note_dropped",
            "exc_handler_note_dropped",
            "exc_shadow_admitted",
            "exc_scope_admitted",
            "glue_dup_keys_ignored",
            "err_ledger_user_wrong_class",
        ]
        .into_iter()
        .any(is),
    }
}

/// The §1.2 analysis with the active mutates fault passed DOWN as data: the ONE call of
/// `analyse_list_params_with_faults` outside `pyths_hir` (`abi::rows_of` reaches it only in a
/// `test-faults` build; `mutates_faults_constructor_lint` pins the site).
pub fn analyse_list_params(
    params: &[pyths_syntax::ast::Param],
    body: &[pyths_syntax::ast::Stmt],
    shadow: &std::collections::HashMap<String, (usize, pyths_hir::wasm_analysis::ShadowBinding)>,
) -> pyths_hir::ListParamAnalysis {
    pyths_hir::wasm_analysis::list_params::analyse_list_params_with_faults(
        params,
        body,
        shadow,
        mutates_faults(),
    )
}

/// The active fault as `MutatesFaults` data (`Default` when no mutates fault is active). The ONLY
/// non-test constructor of a non-default `MutatesFaults` (pinned by
/// `pyths_hir/tests/list_params_2_7a.rs::mutates_faults_constructor_lint`).
pub fn mutates_faults() -> pyths_hir::MutatesFaults {
    let active = active();
    let is = |n: &str| active.as_deref() == Some(n);
    pyths_hir::MutatesFaults {
        every_list_param: is("mutates_every_list_param"),
        misses_augassign: is("mutates_misses_augassign"),
        narrow_trusted: is("mutates_narrow_trusted"),
        immediate_base: is("mutates_immediate_base"),
        // the #601 element-shape plant is a `pyths_hir` test control only (no shipped fault name)
        element_reads_trusted: false,
    }
}

static GLOBAL: OnceLock<String> = OnceLock::new();
thread_local! {
    static LOCAL: RefCell<Option<String>> = const { RefCell::new(None) };
}

/// Set the process-wide fault (the `pyths --test-fault NAME` flag). Unknown names are refused.
pub fn set_global(name: &str) -> Result<(), String> {
    check(name)?;
    GLOBAL
        .set(name.to_string())
        .map_err(|_| "a test fault is already set for this process".to_string())
}

/// Set (or clear) a fault for the current thread only -- in-crate tests, which run in parallel.
pub fn set_thread(name: Option<&str>) {
    if let Some(n) = name {
        check(n).expect("unknown test fault");
    }
    LOCAL.with(|l| *l.borrow_mut() = name.map(str::to_string));
}

/// The active fault: the thread-local override first, then the process-wide flag.
pub fn active() -> Option<String> {
    LOCAL
        .with(|l| l.borrow().clone())
        .or_else(|| GLOBAL.get().cloned())
}

fn check(name: &str) -> Result<(), String> {
    if FAULTS.contains(&name)
        || CODEGEN_FAULTS.contains(&name)
        || MUTATES_FAULTS.contains(&name)
        || ABI_FAULTS.contains(&name)
        || BINDINGS_FAULTS.contains(&name)
        || ENGINE_FAULTS.contains(&name)
        || ADMISSION_FAULTS.contains(&name)
        || STR_FAULTS.contains(&name)
        // A.4: a COMBINED str plant `a+b` is valid iff every part is a registered str plant
        || (name.contains('+') && name.split('+').all(|p| STR_FAULTS.contains(&p)))
    {
        Ok(())
    } else {
        Err(format!(
            "unknown --test-fault `{}` (known: {})",
            name,
            [
                FAULTS,
                CODEGEN_FAULTS,
                MUTATES_FAULTS,
                ABI_FAULTS,
                BINDINGS_FAULTS,
                ENGINE_FAULTS,
                ADMISSION_FAULTS,
                STR_FAULTS
            ]
            .concat()
            .join(", ")
        ))
    }
}

fn patch(body: &str, old: &str, new: &str, fault: &str) -> String {
    assert!(
        body.matches(old).count() == 1,
        "test fault `{fault}`: its anchor is not exactly once in settle_call.js (the body drifted):\n{old}"
    );
    body.replacen(old, new, 1)
}

/// The settle body with `fault` applied.
pub fn apply(body: &str, fault: &str) -> String {
    const ENTRY: &str = "  if (ex.__ovf) ex.__ovf.value = 0;\n  if (ex.__err_code) ex.__err_code.value = 0;\n  if (ex.__err_msg) ex.__err_msg.value = 0;\n";
    const STEP0_CATCH: &str =
        "if (e instanceof PythsBoundaryFault && fallback) return fallback(); throw e;";
    match fault {
        "glue_no_boundary_reroute" => {
            let a = body
                .find("  // <step0:begin>\n")
                .expect("test fault glue_no_boundary_reroute: no <step0:begin> marker");
            let end_marker = "  // <step0:end>\n";
            let b = body
                .find(end_marker)
                .expect("test fault glue_no_boundary_reroute: no <step0:end> marker");
            format!(
                "{}  args = marshal();\n{}",
                &body[..a],
                &body[b + end_marker.len()..]
            )
        }
        "broad_marshal_predicate" => patch(
            body,
            STEP0_CATCH,
            "if (e instanceof RangeError && fallback) return fallback(); throw e;",
            fault,
        ),
        "step0_swallow" => patch(
            body,
            STEP0_CATCH,
            "if (e instanceof PythsBoundaryFault) return fallback && fallback(); throw e;",
            fault,
        ),
        "fault_classifier_widened" => {
            let start = "  if (ex.__ovf && ex.__ovf.value) {\n";
            let end = "  return raw;\n}\n";
            let a = body
                .find(start)
                .expect("fault_classifier_widened: no step-3 anchor");
            let b = body
                .find(end)
                .expect("fault_classifier_widened: no step-4 anchor");
            format!(
                "{}  try {{\n{}  return raw;\n  }} catch (e) {{ if (fallback) return fallback(); throw e; }}\n}}\n{}",
                &body[..a],
                &body[a..b],
                &body[b + end.len()..]
            )
        }
        "glue_no_twin_on_trap" => patch(
            body,
            // #493a M1: the channel-R refusal block sits first in the trap arm; the twin re-run
            // it removes is the line right after that block.
            "      if (heapExhausted) ex.__ovf.value = 0;\n      if (fallback) return fallback();\n",
            "      if (heapExhausted) ex.__ovf.value = 0;\n",
            fault,
        ),
        "glue_no_twin_on_ovf" => patch(
            body,
            "    ex.__ovf.value = 0;\n    if (fallback) return fallback();\n",
            "    ex.__ovf.value = 0;\n",
            fault,
        ),
        "ovf_cause_table_off" => patch(
            body,
            "    throw __pyOvfError(ovf);\n",
            "    throw __pyOvfError(1);\n",
            fault,
        ),
        "glue_raise_before_write_back" => patch(
            body,
            "  writeBack();\n  if (status !== 0) __check_err(ex);\n",
            "  if (status !== 0) __check_err(ex);\n  writeBack();\n",
            fault,
        ),
        "write_back_on_ovf" => patch(
            body,
            "  if (ex.__ovf && ex.__ovf.value) {\n",
            "  writeBack();\n  if (ex.__ovf && ex.__ovf.value) {\n",
            fault,
        ),
        "glue_heap_cause_ignored" => patch(
            body,
            "      const heapExhausted = ex.__ovf && ex.__ovf.value === 4;\n",
            "      const heapExhausted = false;\n",
            fault,
        ),
        "no_entry_reset" => patch(body, ENTRY, "", fault),
        "unguarded_entry_clear" => patch(
            body,
            ENTRY,
            "  ex.__ovf.value = 0;\n  ex.__err_code.value = 0;\n  ex.__err_msg.value = 0;\n",
            fault,
        ),
        "status_drop" => patch(
            body,
            "  if (status !== 0) __check_err(ex);
",
            "",
            fault,
        ),
        other => panic!("unknown test fault `{other}`"),
    }
}

#[cfg(test)]
mod mutates_adapter_tests {
    use super::*;

    /// Each registered mutates fault maps to exactly its one field; no fault = `Default`; a
    /// non-mutates fault leaves the analysis untouched (the adapter is the ONE translation).
    #[test]
    fn each_mutates_fault_sets_exactly_its_field() {
        set_thread(None);
        assert_eq!(mutates_faults(), pyths_hir::MutatesFaults::default());
        let mut seen = std::collections::HashSet::new();
        for name in MUTATES_FAULTS {
            set_thread(Some(name));
            let f = mutates_faults();
            let on = [
                f.every_list_param,
                f.misses_augassign,
                f.narrow_trusted,
                f.immediate_base,
            ];
            assert_eq!(on.iter().filter(|b| **b).count(), 1, "{name}");
            assert!(seen.insert(on), "{name} aliases another fault");
        }
        set_thread(Some("status_drop"));
        assert_eq!(mutates_faults(), pyths_hir::MutatesFaults::default());
        set_thread(None);
        assert!(
            check("mutates_no_such_fault").is_err(),
            "an unknown name is refused, never a no-op"
        );
    }

    /// Spine 2.7a M-B/M-C: the two section faults are registered (a `--test-fault` keyed on them
    /// is accepted) and leave the analysis untouched; a misspelt one is refused loudly.
    #[test]
    fn abi_faults_are_registered_and_do_not_touch_the_analysis() {
        for name in ABI_FAULTS {
            assert!(check(name).is_ok(), "{name}");
            set_thread(Some(name));
            assert_eq!(mutates_faults(), pyths_hir::MutatesFaults::default());
        }
        set_thread(None);
        let e = check("abi_rows_droped").unwrap_err();
        assert!(
            e.contains("unknown --test-fault") && e.contains("abi_rows_dropped"),
            "{e}"
        );
    }
}

/// #565 round 2 (sweep5b B1): the planted error-channel writes (each must be refused by `err_ledger::check`):
/// `err_ledger_6_for_39` -- the negative-shift site writes the class code 6 (the round-1 witness: a module-wide
/// authorization let it through); `err_ledger_off_table` -- a generated site writes 99 (no table row);
/// `err_ledger_user_wrong_class` -- a user raise writes the next code (not its statement's class).
pub fn err_ledger_plant(code: i32, prov: &crate::err_ledger::RaiseProv) -> i32 {
    use crate::err_ledger::RaiseProv;
    match (active().as_deref(), prov) {
        (Some("err_ledger_6_for_39"), RaiseProv::Generated(pyths_hir::GenRaise::NegativeShift)) => {
            6
        }
        (Some("err_ledger_off_table"), RaiseProv::Generated(_)) => 99,
        (Some("err_ledger_user_wrong_class"), RaiseProv::User(_)) => code + 1,
        _ => code,
    }
}

/// The test fault `err_ledger_splice_adds_write` (a control of the publish half): the spliced bytes gain one
/// `i32.const 6; global.set __err_code` at the start of the first function body that writes the channel.
pub fn fault_splice_adds_write(bytes: Vec<u8>) -> Vec<u8> {
    if active().as_deref() != Some("err_ledger_splice_adds_write") {
        return bytes;
    }
    // re-encode: copy every section, and in the code section prefix the FIRST body that writes `__err_code`
    use wasm_encoder::reencode::{Reencode, RoundtripReencoder};
    use wasmparser::{Operator, Parser, Payload};
    let mut err_global = None;
    for p in Parser::new(0).parse_all(&bytes) {
        if let Ok(Payload::ExportSection(r)) = p {
            for ex in r.into_iter().flatten() {
                if ex.name == "__err_code" && ex.kind == wasmparser::ExternalKind::Global {
                    err_global = Some(ex.index);
                }
            }
        }
    }
    let Some(g) = err_global else { return bytes };
    let mut module = wasm_encoder::Module::new();
    let mut done = false;
    for p in Parser::new(0).parse_all(&bytes) {
        let p = p.expect("the spliced module parses");
        if let Payload::CodeSectionStart { range, .. } = &p {
            // the code section is rebuilt in one go when its start is seen (sections stay in order)
            let reader = wasmparser::CodeSectionReader::new(wasmparser::BinaryReader::new(
                &bytes[range.clone()],
                range.start,
            ))
            .expect("code section");
            let mut code = wasm_encoder::CodeSection::new();
            for body in reader {
                let body = body.expect("a body");
                let mut f = RoundtripReencoder
                    .new_function_with_parsed_locals(&body)
                    .expect("locals");
                let writes = body
                    .get_operators_reader()
                    .expect("ops")
                    .into_iter()
                    .flatten()
                    .any(|op| matches!(op, Operator::GlobalSet { global_index } if global_index == g));
                if writes && !done {
                    f.instruction(&wasm_encoder::Instruction::I32Const(6));
                    f.instruction(&wasm_encoder::Instruction::GlobalSet(g));
                    done = true;
                }
                let mut ops = body.get_operators_reader().expect("ops");
                while !ops.eof() {
                    let op = ops.read().expect("op");
                    f.instruction(&RoundtripReencoder.instruction(op).expect("an instruction"));
                }
                code.function(&f);
            }
            module.section(&code);
            continue;
        }
        match p {
            Payload::CodeSectionEntry(_) | Payload::End(_) | Payload::Version { .. } => {}
            other => {
                if let Some((id, range)) = other.as_section() {
                    module.section(&wasm_encoder::RawSection {
                        id,
                        data: &bytes[range],
                    });
                }
            }
        }
    }
    module.finish()
}
