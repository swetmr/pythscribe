//! spine M1 (spec 23-09-26, R-A3-7 / #521): the emitted glue settles every call through the ONE
//! `settleCall` body, `include_str!`-ed from `src/settle_call.js`, and the marshalling-table fault
//! rows are derived from that body (the r9 SF3 triple). The behavioural witnesses (node, every host)
//! live in `tests/pythscribe/test_settle_call_m1.py`; these are the in-crate structural halves.

use pyths_codegen_wasm::bridge::generate_bridge;
use pyths_codegen_wasm::types::WasmType;
use pyths_codegen_wasm::WasmExportInfo;
use std::collections::{BTreeMap, BTreeSet};

const SRC: &str = include_str!("../src/settle_call.js");

fn glue(twins: bool, needs_errors: bool) -> String {
    let exports = vec![
        WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "probe".to_string(),
            params: vec![("x".to_string(), WasmType::I64)],
            return_type: Some(WasmType::I64),
        },
        WasmExportInfo {
            mutates: Vec::new(),
            pos_only: 0,
            array_kernel: false,
            name: "fill".to_string(),
            params: vec![
                (
                    "out".to_string(),
                    WasmType::PtrList(Box::new(WasmType::I64)),
                ),
                ("xs".to_string(), WasmType::PtrList(Box::new(WasmType::I64))),
            ],
            return_type: Some(WasmType::I64),
        },
    ];
    let t = "export function probe(x) { return x; }\nexport function fill(out, xs) { return 0; }";
    generate_bridge(
        "m.wasm",
        &exports,
        &BTreeSet::new(),
        true,
        needs_errors,
        &BTreeMap::new(),
        &std::collections::BTreeSet::new(),
        false,
        true,
        if twins { Some(t) } else { None },
    )
}

/// Release delivery: the body IS the single source, verbatim, and every glue embeds it once.
#[cfg(not(feature = "test-faults"))]
#[test]
fn glue_embeds_the_single_source_settle_body_verbatim() {
    use pyths_codegen_wasm::bridge::settle_call_body;
    assert_eq!(settle_call_body(), SRC);
    for (tw, ne) in [(true, true), (false, true), (true, false), (false, false)] {
        let g = glue(tw, ne);
        assert_eq!(
            g.matches(SRC).count(),
            1,
            "the glue must embed settle_call.js verbatim, once:\n{g}"
        );
        assert!(
            !g.contains("__isWasmFault"),
            "the __isWasmFault ladder is deleted:\n{g}"
        );
    }
}

/// The wrapper emits ONE settleCall call and no straight-line `ovf_check -> wb -> __check_err`
/// order of its own; no try/catch encloses the call site (the only enclosing `try` is the arena
/// try/finally, which has no catch clause) -- V-F4's structural check, not by name (r8 NIT8).
#[test]
fn wrapper_owns_no_settle_order_of_its_own() {
    for (tw, ne) in [(true, true), (false, true)] {
        let g = glue(tw, ne);
        let wrappers: Vec<&str> = g.split("export function ").skip(1).collect();
        assert_eq!(wrappers.len(), 2);
        for w in wrappers {
            let w = w.split("\n}\n").next().unwrap();
            assert_eq!(
                w.matches("settleCall(__wasm,").count(),
                1,
                "one settleCall per wrapper:\n{w}"
            );
            assert!(
                !w.contains("catch"),
                "no try/catch may enclose the settleCall call site:\n{w}"
            );
            assert!(
                !w.contains("__ovf") && !w.contains("__err_code") && !w.contains("__check_err"),
                "the wrapper must not read the status record itself:\n{w}"
            );
            if w.contains("try {") {
                assert!(
                    w.contains("} finally {"),
                    "the only enclosing try is the arena try/finally:\n{w}"
                );
            }
        }
    }
}

/// The fallback argument is passed iff the module has a twin (`has_twins`), and the twin-less
/// glue carries no `__jsfb` at all (the `notwins` rows: throw-range / throw-overflow / trap refusal).
#[test]
fn fallback_argument_present_iff_twins() {
    let tw = glue(true, true);
    assert!(tw.contains("() => { __twin = true; return __jsfb.probe(x); }"));
    assert!(tw.contains("() => { __twin = true; return __jsfb.fill(out, xs); }"));
    let nt = glue(false, true);
    assert!(!nt.contains("__jsfb"), "{nt}");
}

/// fable r1 BLOCKER-1: a parameter named like a glue binding (`__twin`, `__a`, `__r`, `__wasm`,
/// `settleCall`) is `$`-suffixed at every wrapper binding, so it can never be shadowed by the
/// wrapper's own `let __twin = false` (which read a user `__twin` as `0`, silently).
#[test]
fn glue_reserved_param_names_are_suffixed() {
    let exports = vec![WasmExportInfo {
        mutates: Vec::new(),
        pos_only: 0,
        array_kernel: false,
        name: "h".to_string(),
        params: vec![
            (
                "out".to_string(),
                WasmType::PtrList(Box::new(WasmType::I64)),
            ),
            ("__twin".to_string(), WasmType::I64),
            ("__a".to_string(), WasmType::I64),
            ("__r".to_string(), WasmType::I64),
            ("__wasm".to_string(), WasmType::I64),
            ("settleCall".to_string(), WasmType::I64),
            ("Math".to_string(), WasmType::I64),
            ("BigInt".to_string(), WasmType::I64),
        ],
        return_type: Some(WasmType::I64),
    }];
    let g = generate_bridge(
        "m.wasm",
        &exports,
        &BTreeSet::new(),
        true,
        true,
        &BTreeMap::new(),
        &std::collections::BTreeSet::new(),
        false,
        true,
        Some("export function h(out, a, b, c, d, e, f, g) { return 0; }"),
    );
    assert!(
        g.contains(
            "export function h(out, __twin$, __a$, __r$, __wasm$, settleCall$, Math$, BigInt$) {"
        ),
        "{g}"
    );
    assert!(
        g.contains(
            "return __jsfb.h(out, __twin$, __a$, __r$, __wasm$, settleCall$, Math$, BigInt$);"
        ),
        "{g}"
    );
    assert!(
        g.contains(
            "__PY_STAMP_glue.own(h).__pyparams__ = [\"out\", \"__twin\", \"__a\", \"__r\", \"__wasm\", \"settleCall\", \"Math\", \"BigInt\"];"
        ),
        "{g}"
    );
}

/// An int param given NaN/Infinity is a PythsBoundaryFault (r9 SF4), never a native BigInt RangeError.
#[test]
fn non_finite_int_arg_is_a_boundary_fault() {
    let g = glue(true, true);
    // #493a M2 (A4): on the NON-frozen arm (every export here) a non-finite / non-numeric int
    // argument is a repr mismatch (`__gIsInt`), thrown as a PythsBoundaryFault on a twin-bearing
    // module (the twin runs it) -- still never a native BigInt RangeError. `__i64NaN` is the
    // FROZEN arm's pre-check only.
    assert!(g.contains("if (!__gIsInt(x)) throw __gReprFault("));
    assert!(g.contains("if (!__gIsInt(e)) throw __gReprFault("));
    assert!(g.contains("const __gReprFault = (m) => new PythsBoundaryFault(m);"));
    assert!(!g.contains("if (__i64NaN(x))"));
    // the scalar/list/array marshallers raise no bare RangeError of their own any more
    let marshallers = g.split("function __list_from_wasm").next().unwrap();
    assert!(
        !marshallers.contains("throw new RangeError("),
        "{marshallers}"
    );
}

#[cfg(feature = "test-faults")]
mod faults {
    use super::*;
    use pyths_codegen_wasm::bridge::marshalling_table;
    use pyths_codegen_wasm::test_faults::{apply, set_thread, FAULTS};

    /// Every registered fault patches the body (its anchor exists exactly once) and changes it.
    #[test]
    fn every_fault_applies_and_changes_the_body() {
        for f in FAULTS {
            let m = apply(SRC, f);
            assert_ne!(m, SRC, "fault {f} is a no-op");
        }
    }

    /// The binding's own paired negative (r9 SF3), distinct from V-F3's behavioural RED: with step
    /// (0) gone, the in-crate derivation panics on the i64-arg-oob / list-elem-i64-oob rows, so
    /// `marshalling_table_matches_committed_fixture` would be RED.
    #[test]
    fn boundary_reroute_dropped_turns_the_fixture_binding_red() {
        set_thread(Some("glue_no_boundary_reroute"));
        let r = std::panic::catch_unwind(marshalling_table);
        set_thread(None);
        let msg = match r {
            Ok(_) => {
                panic!("marshalling_table() derived the table from a body with NO step-0 reroute")
            }
            Err(e) => e
                .downcast_ref::<String>()
                .cloned()
                .or_else(|| e.downcast_ref::<&str>().map(|s| s.to_string()))
                .unwrap_or_default(),
        };
        assert!(
            msg.contains("i64-arg-oob"),
            "the panic must name the first re-keyed row: {msg}"
        );
        // and the release body (no fault) still derives the committed fixture
        let fixture = include_str!("../../../verification/marshalling-table.txt");
        assert_eq!(fixture.replace("\r\n", "\n"), marshalling_table());
    }

    /// The other body mutants the table keys on are RED too (a widened call-phase classifier keeps
    /// step 2 verbatim, so it is caught behaviourally by V-F3, not here -- asserted as such).
    #[test]
    fn step_mutants_break_the_derivation() {
        for f in [
            "glue_no_twin_on_trap",
            "glue_no_twin_on_ovf",
            "glue_raise_before_write_back",
        ] {
            set_thread(Some(f));
            let r = std::panic::catch_unwind(marshalling_table);
            set_thread(None);
            assert!(
                r.is_err(),
                "fault {f} left the marshalling-table derivation green"
            );
        }
    }
}
