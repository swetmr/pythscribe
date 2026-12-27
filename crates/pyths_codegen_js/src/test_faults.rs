//! #584: mutation controls for the JS emitter's assignment evaluation order. The registry is always
//! compiled (the CLI routes `--test-fault NAME` by membership), but a fault can only be ACTIVATED
//! under the `test-faults` cargo feature (the `pyths --test-fault` flag) or in this crate's own unit
//! tests (`set_thread`). A shipped `pyths` has no `--test-fault` flag, so `active()` is `None` there.

/// Every registered JS-emitter fault.
pub const FAULTS: &[&str] = &[
    // #737 (truthkind1) controls: the name-kind gate off (every read trusts the record of the binding the
    // emitter last walked past: base); the read resolved by the record's frame instead of the scope that
    // binds the name (no `global` / `nonlocal` / own-frame resolution); and one per binding form, that
    // form dropped from the class census (`tk1_dropped`). `js_tk1_trace` reports each gated read on stderr.
    "js_tk1_gate_off",
    "js_tk1_no_resolve",
    "js_tk1_trace",
    "js_tk1_drop_assign",
    "js_tk1_drop_augassign",
    "js_tk1_drop_annassign",
    "js_tk1_drop_for",
    "js_tk1_drop_with",
    "js_tk1_drop_except",
    "js_tk1_drop_walrus",
    "js_tk1_drop_comprehension",
    "js_tk1_drop_import",
    "js_tk1_drop_def",
    "js_tk1_drop_class",
    "js_tk1_drop_match",
    "js_tk1_drop_unpack",
    "js_tk1_drop_star",
    "js_tk1_drop_param",
    "js_tk1_drop_global",
    "js_tk1_drop_nonlocal",
    "js_tk1_seed_fallback",
    // #737 r2 controls: the five dispatching-when-known rows read through the gate
    // (`lowering_table::reads_ungated` off); a frame whose binding is only a JS block `let` holds a nested read.
    "js_tk1_ungated_off",
    "js_tk1_block_frame",
    "js_tk1_alias_reach",
    // #737 r3 control: a name's main record is its gated record (the record of `y = x` loses main's evidence
    // when the gate cannot prove `x`'s kinds, and an ungated row reads "unknown").
    "js_tk1_main_records_off",
    // #637 round 2 controls (`decimal_refusal.rs`): the compile-time decimal refusal pass off; an `as` alias of the
    // decimal module / class not resolved; the `getattr` / `hasattr` access path not seen; a name's kind taken from
    // its LAST binding instead of the join of all of them (flow-sensitive leak).
    "js_decimal_refusal_off",
    "js_decimal_no_alias",
    "js_decimal_no_getattr_path",
    "js_decimal_flow_insensitive",
    // #637 round 3 controls: the operation table reduced to round 2's spellings (the method names, `**` and a direct
    // `pow` / `format` / `getattr` call; no slot names, no `type(x)` / `__class__`, no `operator` / `builtins`, no
    // `str.format`); module and class bodies read as fast locals (the join of all bindings, no builtin / global fallback).
    "js_decimal_spelling_only",
    "js_decimal_namespace_fast_locals",
    // #637 round 4 control: a call is bound only when it is plain positional (round 3: any keyword, `*` or `**`
    // makes the callee arm skip the operation table).
    "js_decimal_call_shape_syntactic",
    // #637 round 5 controls (the argument-materialisation authority): a display holding a nested `*` / `**` is
    // unknown as a whole (one level only); a display's later or non-static entry does not replace an earlier one.
    "js_decimal_args_shallow",
    "js_decimal_args_no_overwrite",
    // builtin exception name control: `TypeError` lowered to the JS host global of the same
    // spelling again (no runtime import), in every position -- `builtin_exception_ref`.
    "js_exc_name_host_global",
    // the pre-#584 order: a store target's subexpressions (receiver / index / slice bounds) are
    // evaluated BEFORE the right-hand side (`pySetItem(recv, idx, rhs)` with no RHS temp).
    "js_assign_target_before_rhs",
    // the pre-#584 annotated-assignment drop: `t[i]: T` (no value) skips evaluating `t` and `i`.
    "js_ann_target_eval_drop",
    // #858 controls: `pyths run` / `pyths test` and a bundle's inner modules ask the host for `__name__` (each
    // command's own check refuses that output; `.._unchecked`: the check off too, so the rows judge it);
    // the module's name in a `const`; the host asked at every read; the compile cache key without the names; a
    // `__main__` source named `__main__` when it is imported (`.._main_stem`).
    "js_modname_starter_asks_host",
    "js_modname_main_stem",
    "js_modname_starter_unchecked",
    "js_modname_const",
    "js_modname_every_read",
    "js_modname_cache_no_names",
    // 609c V5 control (a): the `len(xs)` -> `xs.length` row un-keyed from the build fact.
    "js_609c_unkey_len_length",
    // 609c V5 control (b): the build fact computed per MODULE (the driver's build facts ignored).
    "js_609c_per_module_facts",
    // 609c V5x control (d): the I7' load-time registration line dropped.
    "js_609c_no_registration",
    // asyncframe1 controls: both forms off (every coroutine keeps its frame and object: the count test goes RED);
    // the suspension scan never fires (a suspending body runs one-segment); a direct send for any argument shape
    // (argument code that builds a marked coroutine consumes the awaiter's token).
    "js_af1_off",
    "js_af1_suspends_never",
    "js_af1_direct_any_args",
    // #725 control: a body-local `from asyncio import run as x` not counted by the suspension scan (the call
    // through `x` is awaited in a body that took the one-segment form).
    "js_af1_local_run_uncounted",
    // a call of a class whose name a `del` may have unbound reads the bare binding (`E is not a constructor`)
    "deleted_class_unguarded",
    // 609c V5x control (i): a JS host base counted as a builtin base (it sets every fact).
    "js_609c_host_base_is_builtin",
    // 609c V8 control (i'): the registration line emitted in every module.
    "js_609c_registration_always",
    // 609c V5x control (g): the incremental cache key without the build facts.
    "js_609c_cache_no_facts",
    // I3 (spec 15-10-26-lib-bigint-completion) V-B1 controls: a wide literal emitted through f64
    // (mutant b), and folded through wrapping i128 (mutant a).
    "js_bigint_literal_f64",
    "js_bigint_literal_i128_wrap",
    // 609b review r1 controls: B1 the awaitable-protocol evidence arm dropped (`types.coroutine` /
    // `__await__` no longer switch protocol mode); B2 the protocol-mode `async for` / `async with`
    // target hoist dropped; S2 the flow widening (unpack / for-display / attribute / returned
    // call / lambda) dropped.
    "js_609b_no_awaitable_evidence",
    "js_609b_no_async_for_hoist",
    "js_609b_no_flow_widening",
    // #jstmp control: every compiler-temporary family spelled back in the USER namespace
    // (`__<family><suffix>`, the pre-fix spelling) -- `js_temps::js_temp`.
    "js_temps_in_user_ns",
    // jsc1s5 controls of constant identity (`Generator::module_const`): every constant evaluated at its
    // occurrence (no shared object: the pre-fix emission); a constant's key without its type (`(True,)`
    // and `(1,)` one object); a constant nested in a constant evaluated inline (`((1,),)[0] is (1,)`).
    // jsc1s6: a constant's key as the JS text written for it (round 5's key: `2.0` and `+2.0`, `1j` and
    // `0+1j` two objects); a constant's key without the sign of a zero (`0.0` and `-0.0` one object).
    "js_const_per_eval",
    "js_const_key_untyped",
    "js_const_nested_inline",
    "js_const_key_text",
    "js_const_key_unsigned_zero",
    // jsc1s6 controls of the fold and of the value-built initializer: `real +/- imag` folded by the pre-3.14 rule
    // (`complex(a, 0) + z`: an imaginary -0.0 becomes 0.0); a unary minus of a float dropped; a zero's sign dropped
    // where the initializer is written (`__pyF(0)` for -0.0).
    "js_const_fold_pre314",
    "js_const_fold_no_neg",
    "js_const_js_zero_unsigned",
    // #jsrt control: the pre-fix `sanitize_ident` (JS reserved words only) -- the runtime-helper
    // namespace (`pyLen`, `__pyF`, `PyDict`, `__UNBOUND`, the inline helpers) user-bindable again
    // (`reserved::sanitize_ident`).
    "js_reserved_in_user_ns",
    // #730 control: the single-file emissions bind a program's module-level JS-global / runtime-declared
    // name in the runtime's own module scope again (`reserved::sanitize_ident`, the inline escape set off).
    "js_inline_globals_unescaped",
    // #730 r2 controls: the class epilogue's method docstring write keyed by the binding's rename again
    // (`sanitize_ident(m_name)`), and a property's docstring written through a prototype READ (the getter runs).
    "js_method_doc_renamed",
    "js_prop_doc_via_read",
    // #730 r3 control: the property docstring line reads the JS global `Object` by its bare name again.
    "js_prop_doc_global_object",
    // #730 r3 control: a module-level write target spelled like a builtin exception class keeps the runtime
    // class's spelling while its reads are escaped.
    "js_lhs_exc_name_unescaped",
    // #730 r4 controls: the output check of a single-file emission (`inline_name_sink`) -- a class pattern writes the
    // class's spelling again (bypassing `sanitize_ident`); the check's first committed site dropped; the check off;
    // and the census mode, which renames every module-level name so every spelling-writing site shows.
    "js_class_pattern_spelling",
    "js_inline_sites_drop",
    "js_inline_sink_off",
    "js_inline_escape_all",
    // jsc1 R3 (#545) round 2: an `except` body is emitted without its PUSH_EXC_INFO / POP_EXCEPT bracket
    // (no handled-exception stores and no __pyExcLeave: nothing below the handler sees it as handled)
    "js_exc_chain_off",
    // jsc1 R3 round 2: a `finally` entered by an exception runs without it pushed; `__exit__` runs without the
    // body's exception pushed; a `raise` statement skips _PyErr_SetObject (__pyRaiseValue only); `except <a
    // compiled class>` tests `instanceof` only (the JS chain = the FIRST base)
    "js_exc_finally_nopush",
    "js_exc_with_nopush",
    // the `with` exit bracket closes before the truth conversion of `__exit__`'s result
    "js_exc_with_bool_out",
    // the handler bracket opens after the `except` selectors are evaluated (around the matched body only)
    "js_exc_bracket_after_selector",
    // the bracket's restore writes None instead of the value its own entry saved
    "js_exc_restore_null",
    // a bare `raise` throws the lexically enclosing catch variable instead of reading the state
    "js_reraise_lexical",
    // no Python call is routed through a host-called coroutine function's deferred twin (`__pyExcHost`):
    // the engine function starts at its call with nothing handled (the first segment of a coroutine a factory
    // makes runs before its sender exists)
    "js_exc_host_eager",
    "js_raise_raw",
    "js_except_known_instanceof_only",
    // jsc1 R3 round 3: a native `async def` / async generator opens no exception frame (its handler entries
    // stay on the realm stack across a suspension: the round-2 lowering, D24)
    "js_exc_async_noframe",
    // jsc1 R3 rounds 4-5: a native coroutine function keeps the engine's `async function` form with a fresh frame
    // (no `__pyExcRun` body), so the Promise a call returns names no frame and an `await` of it links no sender
    // (the coroutine created before a handler and awaited inside it reads no handled exception after it resumes).
    "js_exc_async_nobind",
    // jsc1 R4 (#542): the `pyths run` inline arithmetic mirror (PY_ARITH_JS) loses its bytes `%` arm
    // (the pre-fix pyMod: a bytes-like left operand is the unsupported-operand TypeError)
    "js_inline_mod_no_bytes",
    // J1 #598 controls: a keyword-only default re-emitted as the `__pyKwPop` argument (evaluated per
    // call, the pre-fix channel), and a method's defaults left as bare JS default params (per call;
    // no def-time const in the post-class walk).
    "j1_kwonly_default_per_call",
    "j1_method_default_per_call",
    // J1 #598 control: the pre-fix hoist-map producers -- `emit_func_def` skips `self`/`cls`-named
    // params, and a lambda clones-and-extends the enclosing map (a lambda param resolves to an
    // enclosing def's const of the same name).
    "j1_hoist_map_prefix",
    // J1 #503 control: the classmethod receiver bound as the pre-fix `const <name> = this` alias,
    // outside the declared / hoisted / promotable-param set.
    "j1_cls_receiver_const",
    // J1 r2 controls (Codex r1). `j1_class_ns_static`: the round-1 class-namespace model -- every
    // method bound up front as `Cls.prototype.m` (whatever its position or decorator) and nested
    // classes created after the walk. `j1_class_ns_nested_leak`: the snapshot reaches nested scopes
    // (a lambda / comprehension body reads `Cls.z`). `j1_cls_receiver_bare_call`: a receiver that
    // may have been rebound is called bare (loses construction). `j1_alloc_literal_inline`: bytes /
    // complex / float literal defaults stay inline (a fresh object per call).
    "j1_class_ns_static",
    "j1_class_ns_nested_leak",
    "j1_cls_receiver_bare_call",
    "j1_alloc_literal_inline",
    // J1 r3 controls (Codex r2), each restoring one joint of the r2 split model:
    // `j1r3_decorators_after_walk`: the per-def install (metadata, forwarders, user decorators)
    // and the method / class decorator EXPRESSIONS run in a second loop after the class-body walk;
    // `j1r3_duplicate_def_final_slot`: no hidden literal keys -- a duplicated def name's slot holds
    // the LAST def from the start; `j1r3_walrus_module_store`: a class-scope walrus stores to the
    // enclosing scope; `j1r3_nonlocal_shadows_receiver`: a nested `nonlocal cls` shadows the
    // classmethod receiver (the syntactic scan); `j1r3_kw_order_positional_first`: a dynamic callee /
    // constructor expands `*a` before evaluating `**g()`.
    "j1r3_decorators_after_walk",
    "j1r3_duplicate_def_final_slot",
    "j1r3_walrus_module_store",
    "j1r3_nonlocal_shadows_receiver",
    "j1r3_kw_order_positional_first",
    // J1 r4 controls (Codex r3), each breaking one step of PLAN_J1_r4's model:
    // `j1r4_finalize_early`: `__pyClassClose` (THE finalization) runs right after the class
    // literal, before the first body statement; `j1r4_hoist_one_base`: the r3 base rule (only
    // non-reference bases hoisted, so a call base runs ahead of an earlier attribute / subscript
    // base); `j1r4_kw_first`: the lone-`*` + `**` call evaluates the keyword operands first.
    "j1r4_finalize_early",
    "j1r4_hoist_one_base",
    "j1r4_kw_first",
    // controls (class-private names). `n621_accessor_shares_slot`: a def of a multiply bound name that has an
    // accessor (`@property` / `.setter` / `.getter` / `.deleter`) among its defs gets no function
    // object of its own (the class literal keeps the last member of the key).
    // `n621_dotted_head_refused`: a dotted import whose head is already a local or a parameter is
    // refused instead of rebinding it.
    "n621_accessor_shares_slot",
    "n621_dotted_head_refused",
    // control `linc_lower_offtable`: the compile-tier decision ADMITS a complement
    // static read on axes A and T (`linc::decide`), so `sys.getsizeof` / `type.__prepare__` lower.
    "linc_lower_offtable",
    // control `linc_star_tableonly`: `from m import *` binds the table subset only (a
    // star name off the table is not recorded, so its read is not refused).
    "linc_star_tableonly",
    // controls: the compile-tier arity check answers "in range"
    // (`linc::arity_refusal`); no method name is host-only (`linc::host_only_refusal`).
    "linc_arity_off",
    "linc_host_only_off",
    // controls: the `*` call of an entry with run-time bounds is not counted (`linc::run_arity`); an
    // escaping dict view is emitted bare (`view_escape.rs` decision ignored at the emission).
    "linc_star_arity_off",
    "view_escape_off",
    // controls: a live dict-view call is emitted as the copy again; `x in d.keys()` is not decided on the dict
    // (`view_escape.rs` modes Live / In ignored at the emission).
    "view_live_off",
    "view_live_of_off",
    "view_in_off",
    // n623 control: the pre-fix binding order of a `class` / decorated `def` statement -- the user
    // name doubles as the construction temporary (bound before the body / `__build_class__` / the
    // decorators run; an exception leaves the half-built class or the undecorated function bound).
    "n623_bind_first",
    // n623b: the def / class cell census reverted to round 1 (no hoist for nested writes / reads)
    "n623b_no_cell",
    // n623b: the dominance elision applied to every read of a window-hoisted module name (no
    // statement-order or unbinding check)
    "n623b_elide_all",
    // n623c control: the object-literal key authority (`obj_key_as`) writes `__proto__` as an
    // ordinary literal key again (the prototype setter runs; a construction loses its `.name`)
    "n623c_proto_literal_key",
    // #631 controls: a `global` declaration with no store counted as a module binding again
    // (`boundary.rs::exception_group_builtin_reads`); an unbound global read of a builtin the
    // runtime does not provide lowered to NameError again (`emit.rs` `SentinelRead::Global` arm).
    "n631_global_decl_binds",
    "n631_refused_builtin_nameerror",
    // #663 control: the `pyths.<module>` spelling not resolved to the module key `<module>` before the
    // inclusion-table decisions (the import gate and the dotted namespace read).
    "n663_pyths_alias_unkeyed",
    // comp1 controls (#697, #698): one name (`summary`) dropped from the element list; a lower-case call
    // that is neither an element nor bound lowered as an element again (#306); a program's own binding of
    // an element name not checked; `asyncio.gather` dropped from the provided from-import names.
    "comp1_drop_element",
    "comp1_unknown_is_element",
    "comp1_collision_off",
    "comp1_drop_provided",
    // comp2 control: the erased-module (`typing`, `dataclasses`) check back at the import, before erasure.
    "comp2_check_at_import",
    // #588 control: a module's import bindings left off its ESM export surface again.
    "n588_no_import_reexport",
    // #592 control: main's class-body lowering again -- an assignment the post-class installer does
    // not claim (chained, subscript / attribute, nested pattern) emitted INSIDE the JS class (a
    // load-time SyntaxError), a store-target one refused, an aug-assign refused.
    "n592_class_body_in_class",
    // #592 control: a class-body attribute store through a receiver name the class body binds is
    // lowered again (the known-class store names the module-level object) instead of refused.
    "n592_attr_receiver_class_binding_routed",
    // #588 control: the uncertain-star read census counts every read of the name again, in any
    // block and at any position (a parameter, a local, a read after the module's own store).
    "n588_star_read_scope_blind",
    // #592 controls: the class-block walrus census visits values only again (not assignment /
    // annotated / augmented targets: the sink refuses the misses); the round-1 state, that census
    // with the class-block walrus sink open (a miss falls through to the plain module store).
    "n592_walrus_census_values_only",
    "n592_walrus_sink_open",
    // sweep2b control: a walrus in a lambda body writes the enclosing binding again (no lambda
    // local declared).
    "n592_lambda_walrus_leaks",
    // #631 control: the block-store census skips a whole lambda again (its defaults included).
    "n631_lambda_defaults_skipped",
    // #663 controls: the import gate decides on the spelling again (not on the resolved module
    // key); the resolved runtime specifier is not checked against the runtime's export map at the
    // resolver's exit; one
    // export-map entry dropped (`stdlib/math`); the resolver maps a new alias spelling
    // (`pyths.std.<m>`) to the stdlib facade (a positive control: it must be refused by key).
    "n663_gate_on_spelling",
    "n663_no_export_map_check",
    "n663_export_map_drop_math",
    "n663_resolver_new_alias",
    // #663 control: the `from <package> import <m>` arm recognises the `pyths` spelling only (not
    // every package the resolver maps, `pyths.stdlib` included).
    "n663_from_package_spelled",
    // sweep2c controls: an intervening class's `global` declaration is consulted before the class
    // is skipped again (`boundary.rs::eg_resolves_builtin`); a module-namespace binding of a refused
    // builtin name admitted again (no binding refusal), or one binding form left out of the census
    // (`for` targets); a dotted stdlib namespace receiver lowered through the generic attribute path
    // again (`emit.rs::module_ns_receiver` answers simple names only); an uncertain star name dropped
    // silently again (`relstar.rs`, no importer refusal).
    "n631_class_decl_visible",
    "n631_module_rebind_admitted",
    "n631_census_skips_for",
    "n663_dotted_ns_bound_method",
    "n588_uncertain_star_dropped",
    // sweep2c control: a capitalised callee bound by a local-module import is constructed with `new`
    // again (the spelling decides, not the value).
    "n588_imported_callee_new",
    // sweep2c control (R3.8): a match capture read outside its case keeps its case-block `let`
    // (the read after the match raises NameError again).
    "n631_capture_leak_unhoisted",
    // sweep2c control (#588): a star name a later top-level import re-binds, never referenced otherwise, is
    // still published by the expansion (the ES import-name collision, or the uncertain-name refusal, again).
    "n588_dead_star_name_kept",
    // sweep2d control (#588): the star-export deletion census re-enters def / class bodies again (a
    // function-local, class-body or `nonlocal` `del` unbinds the module's star name).
    "n588_del_census_nested",
    // sweep2d control (#631): a read that only a `global` declaration sends to an exception-group
    // builtin is refused at compile time again (the bare read is not the builtin).
    "n631_declared_read_compile_refused",
    // sweep2e control (#631): the module-namespace store census counts an annotation without a value
    // (`N: T`) as a store again (a module-level `id: int` refused as a binding of `id`).
    "n631_bare_annotation_binds",
    // narrow1 controls (`refused_forms.rs`): one row of the refused-forms table dropped each (its witness then
    // compiles).
    "narrow1_drop_684",
    // callarg1 controls: the positional-only kind not written into the metadata; the optional call left to the arms; the
    // element and host-constructor arms of a component without the test; the runtime's method passed whatever the plain
    // call does; the required keyword-only names not written into the metadata
    "callarg1_drop_pos_only",
    "callarg1_optional_arms",
    "callarg1_optional_element",
    "callarg1_optional_twin",
    "callarg1_kwonly_required",
    "narrow1_drop_680",
    "narrow1_drop_690",
    "narrow1_drop_691",
    "narrow1_drop_686",
    "narrow1_drop_683",
    "narrow1_drop_693",
    // refuse1 controls (`refused_forms.rs`): the `callable-arg:class` (#763) and `callable-arg:callable-instance`
    // (#771) rows dropped (their witnesses then compile).
    "refuse1_drop_763",
    "refuse1_drop_771",
    // refuse1 control: the callee-argument refusal widened to functions (`partial(f, 1)` with `f` a `def` refused).
    "refuse1_widen_functions",
    // match702 control: the attribute lookup of a class pattern's first keyword sub-pattern dropped (its slot is
    // read unassigned).
    "js_match702_drop_kw_lookup",
    // brand1 (#665) controls (`brand_names.rs`): `__pyfloat__` dropped from the list; the literal attribute name of
    // `setattr` / `delattr` / `getattr` / `hasattr` not checked.
    "brand1_drop_name",
    "brand1_no_literal_name",
    // dcrest1 controls (the generated dataclass `__init__`): each restores the base's result of one form --
    // the refusal of an `init=False` field with no default dropped; `init=False` read as a parameter; the
    // `kw_only` flags ignored; the constructor running the dataclass's own `__init__` whatever the
    // instance's class resolves; a factory name called as a JS function.
    "dcrest1_drop_init_false",
    "dcrest1_init_false_param",
    "dcrest1_ignore_kw_only",
    "dcrest1_no_init_dispatch",
    "dcrest1_factory_js_call",
    // field defaults not installed as class attributes
    "dcrest1_no_class_default",
    // hookname1 control (#712): a call of a React-hook spelling is lowered to the hook whatever the name
    // is bound to (the program's own `def use_state` is called as `useState` again).
    "hookname1_unconditional_hook",
    // hookname1 control r2: a module-level React import's callee is read from the emitter's import state
    // (filled when the import statement is emitted), so a function above the import calls the raw name.
    "hookname1_r1_emission_lookup",
    // hookname1 control r3: a program binding of a cleanup-effect spelling is a plain call (no `__pyEffectFor`)
    "hookname1_r2_program_plain",
    // hookname1 control r4: a class body that binds a hook spelling anywhere answers the program's binding
    "hookname1_r3_class_program",
    // refuse2 controls (#756): a dataclass body's `if` is dropped again (the inclusion list widened to let it
    // through); a plain attribute assignment in a dataclass body takes the class-body refusal (the refusal widened).
    "refuse2_dataclass_if_dropped",
    "refuse2_dataclass_assign_refused",
    // #778 control: the hoist census walks a case's capture names in a hash set's order again (the declaration
    // order of a hoisted capture changes between compiles).
    "js_778_capture_set_order",
];

#[cfg(any(test, feature = "test-faults"))]
mod imp {
    use std::cell::RefCell;
    use std::sync::OnceLock;

    static GLOBAL: OnceLock<String> = OnceLock::new();
    thread_local! {
        static LOCAL: RefCell<Option<String>> = const { RefCell::new(None) };
    }

    /// Set the process-wide fault (the `pyths --test-fault NAME` flag). Unknown names are refused.
    pub fn set_global(name: &str) -> Result<(), String> {
        super::check(name)?;
        GLOBAL
            .set(name.to_string())
            .map_err(|_| "a JS test fault is already set for this process".to_string())
    }

    /// Set (or clear) a fault for the current thread only -- in-crate tests, which run in parallel.
    pub fn set_thread(name: Option<&str>) {
        if let Some(n) = name {
            super::check(n).expect("unknown JS test fault");
        }
        LOCAL.with(|l| *l.borrow_mut() = name.map(str::to_string));
    }

    pub fn active() -> Option<String> {
        LOCAL
            .with(|l| l.borrow().clone())
            .or_else(|| GLOBAL.get().cloned())
    }
}

#[cfg(any(test, feature = "test-faults"))]
pub use imp::{set_global, set_thread};

/// True iff `name` is the active JS-emitter fault (always false in a shipped build).
#[inline]
pub fn is_active(name: &str) -> bool {
    #[cfg(any(test, feature = "test-faults"))]
    {
        imp::active().as_deref() == Some(name)
    }
    #[cfg(not(any(test, feature = "test-faults")))]
    {
        let _ = name;
        false
    }
}

/// #737: is `form` the binding form the active `js_tk1_drop_<form>` fault drops (always false in a
/// shipped build)?
#[inline]
pub fn tk1_dropped(form: &str) -> bool {
    #[cfg(any(test, feature = "test-faults"))]
    {
        imp::active()
            .as_deref()
            .and_then(|a| a.strip_prefix("js_tk1_drop_"))
            == Some(form)
    }
    #[cfg(not(any(test, feature = "test-faults")))]
    {
        let _ = form;
        false
    }
}

#[cfg(any(test, feature = "test-faults"))]
fn check(name: &str) -> Result<(), String> {
    if FAULTS.contains(&name) {
        Ok(())
    } else {
        Err(format!(
            "unknown JS --test-fault `{}` (known: {})",
            name,
            FAULTS.join(", ")
        ))
    }
}
