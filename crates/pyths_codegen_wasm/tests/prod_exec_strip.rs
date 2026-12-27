//! WASM production gate G1 — the `prod-exec` instrumentation's in-crate controls
//! (spec 29-09-26 P3/P4/V7). Only compiled `--features prod-exec`.
//!
//! * every corpus module emitted WITH probes is valid WASM, exports `__pe<N>` globals
//!   and carries the probe map;
//! * `strip(with probes)` is BYTE-IDENTICAL to the emission with probes switched off
//!   (the same binary; the cross-BUILD half — stripped instrumented vs the SHIPPED
//!   `pyths` — is `tests/differential/wasm_net/prod_exec.py`);
//! * paired controls: a module with a foreign probe-shaped sequence is NOT stripped
//!   (only globals `>= base` are probes), and a tampered probe map is refused.
#![cfg(feature = "prod-exec")]

#[path = "support/a9.rs"]
mod a9;

use pyths_codegen_wasm::prod_exec::{self, is_probe_export, strip, SECTION_NAME};
use pyths_codegen_wasm::{cert::parse_wasm_func_exports, codegen_wasm};

fn exports_of(wasm: &[u8]) -> Vec<(String, wasmparser::ExternalKind)> {
    use wasmparser::{Parser, Payload};
    let mut out = Vec::new();
    for p in Parser::new(0).parse_all(wasm) {
        if let Payload::ExportSection(r) = p.unwrap() {
            for e in r {
                let e = e.unwrap();
                out.push((e.name.to_string(), e.kind));
            }
        }
    }
    out
}

fn has_section(wasm: &[u8], name: &str) -> bool {
    use wasmparser::{Parser, Payload};
    Parser::new(0)
        .parse_all(wasm)
        .any(|p| matches!(p, Ok(Payload::CustomSection(c)) if c.name() == name))
}

#[test]
fn probes_are_valid_exported_and_strip_to_the_uninstrumented_bytes() {
    let mut modules = 0usize;
    let mut probes = 0usize;
    let mut arms = 0usize;
    let mut finalized = 0usize;
    let mut appended_after_probes = 0usize;
    for (label, src) in a9::corpus() {
        let Ok(module) = pyths_parser::parse(&src) else {
            continue;
        };
        prod_exec::set_enabled(true);
        let on = codegen_wasm(&module);
        prod_exec::set_enabled(false);
        let off = codegen_wasm(&module);
        prod_exec::set_enabled(true);
        assert_eq!(
            on.compiled_functions, off.compiled_functions,
            "{label}: probes changed admission"
        );
        if on.wasm.is_empty() {
            assert!(off.wasm.is_empty(), "{label}");
            continue;
        }
        modules += 1;
        assert!(
            wasmparser::Validator::new().validate_all(&on.wasm).is_ok(),
            "{label}: instrumented module is invalid"
        );
        let (base, n) = prod_exec::read_probe_map(&on.wasm)
            .unwrap()
            .unwrap_or_else(|| panic!("{label}: no probe map"));
        let pe: Vec<_> = exports_of(&on.wasm)
            .into_iter()
            .filter(|(nm, _)| is_probe_export(nm))
            .collect();
        assert_eq!(pe.len(), n, "{label}: probe exports vs map");
        assert!(
            n > 0,
            "{label}: a non-empty module emits at least one probe"
        );
        assert!(
            pe.iter()
                .all(|(_, k)| *k == wasmparser::ExternalKind::Global),
            "{label}"
        );
        assert!(base > 0, "{label}: probes follow the shipped globals");
        probes += n;
        let json = {
            use wasmparser::{Parser, Payload};
            let mut j = String::new();
            for p in Parser::new(0).parse_all(&on.wasm) {
                if let Payload::CustomSection(c) = p.unwrap() {
                    if c.name() == SECTION_NAME {
                        j = String::from_utf8(c.data().to_vec()).unwrap();
                    }
                }
            }
            j
        };
        arms += json.matches("\"then\"]").count()
            + json.matches("\"else\"]").count()
            + json.matches("\"body\"]").count()
            + json.matches("\"fallthrough\"]").count();
        // The shipped bytes carry none of the markers.
        assert!(!has_section(&off.wasm, SECTION_NAME), "{label}");
        assert!(
            exports_of(&off.wasm)
                .iter()
                .all(|(nm, _)| !is_probe_export(nm)),
            "{label}"
        );
        assert_eq!(
            parse_wasm_func_exports(&on.wasm),
            parse_wasm_func_exports(&off.wasm),
            "{label}: function exports differ"
        );
        // STRIP-EQUALITY: byte-identical to the uninstrumented emission.
        let stripped = strip(&on.wasm).unwrap();
        assert!(
            stripped == off.wasm,
            "{label}: strip(instrumented) != uninstrumented ({} vs {} bytes)",
            stripped.len(),
            off.wasm.len()
        );
        // Idempotent on an uninstrumented module.
        assert_eq!(strip(&off.wasm).unwrap(), off.wasm, "{label}");
        // #534 gates: the CLI splices the CORE-MATH routines AFTER emission (`crm::finalize`), and the
        // splicer appends `__crm_sp` after the LAST global -- after the probes in this build. The
        // stripped FINALIZED instrumented module must be the shipped FINALIZED module, byte for byte
        // (the cross-build shape `prod_exec.py` compares; before the probe-gap fix this was RED: the
        // stripper dropped `__crm_sp` with the probes and left its references dangling).
        if !off.crm_routines.is_empty() {
            let fin_on = pyths_codegen_wasm::crm::finalize(&on.wasm)
                .unwrap_or_else(|e| panic!("{label}: finalize(instrumented): {e}"));
            let fin_off = pyths_codegen_wasm::crm::finalize(&off.wasm)
                .unwrap_or_else(|e| panic!("{label}: finalize(shipped): {e}"));
            pyths_codegen_wasm::crm::verify_final(&fin_on)
                .unwrap_or_else(|p| panic!("{label}: verify_final(instrumented): {p:?}"));
            if global_count(&fin_on) > base as usize + n {
                appended_after_probes += 1;
            }
            let s = strip(&fin_on).unwrap_or_else(|e| panic!("{label}: strip(finalized): {e}"));
            assert!(
                s == fin_off,
                "{label}: strip(finalize(instrumented)) != finalize(uninstrumented) ({} vs {} bytes)",
                s.len(),
                fin_off.len()
            );
            finalized += 1;
        }
    }
    eprintln!(
        "[prod-exec] {modules} modules, {probes} probes ({arms} arm probes); {finalized} finalized \
         ({appended_after_probes} with a global appended after the probes)"
    );
    assert!(modules >= 70, "corpus too small: {modules}");
    assert!(arms > 0, "no emitted-arm probes at all");
    // the spliced shape is exercised, not vacuous: the math witnesses call every CORE-MATH routine
    assert!(
        finalized >= 10,
        "too few finalized (CORE-MATH) modules: {finalized}"
    );
    assert_eq!(
        appended_after_probes, finalized,
        "every finalized module carries `__crm_sp` after the probe range"
    );
}

fn global_count(wasm: &[u8]) -> usize {
    use wasmparser::{Parser, Payload};
    Parser::new(0)
        .parse_all(wasm)
        .find_map(|p| match p {
            Ok(Payload::GlobalSection(r)) => Some(r.count() as usize),
            _ => None,
        })
        .unwrap_or(0)
}

/// Control: a counter-bump on a global BELOW `base` is user code, not a probe, and the
/// stripper must leave it alone (only globals `>= base` are probes).
#[test]
fn strip_only_removes_globals_at_or_above_base() {
    let module = pyths_parser::parse("def f(a: int) -> int:\n    return a + 1\n").unwrap();
    prod_exec::set_enabled(true);
    let on = codegen_wasm(&module);
    let (base, _) = prod_exec::read_probe_map(&on.wasm).unwrap().unwrap();
    // Forge: rewrite the map's base to one past the real one — then the FIRST probe's
    // bumps look like user code and must survive, so the result is NOT the shipped bytes.
    let forged = {
        let s = String::from_utf8_lossy(&on.wasm).to_string();
        let needle = format!("{{\"base\":{base},");
        let repl = format!("{{\"base\":{},", base + 1);
        assert!(s.contains(&needle));
        let pos = on
            .wasm
            .windows(needle.len())
            .position(|w| w == needle.as_bytes())
            .unwrap();
        let mut b = on.wasm.clone();
        b.splice(pos..pos + needle.len(), repl.bytes());
        b
    };
    prod_exec::set_enabled(false);
    let off = codegen_wasm(&module);
    prod_exec::set_enabled(true);
    // the probe range is cross-checked against the `__pe<k>` exports (`__pe0` exports global
    // `base`, not `base + 1`): the forged map is REFUSED, never stripped as if it were honest
    let err = strip(&forged).expect_err("a forged probe base must be refused");
    assert!(err.contains("does not match"), "{err}");
    // ... while the honest map strips to the shipped bytes.
    assert_eq!(strip(&on.wasm).unwrap(), off.wasm);
}

/// A hand-built SPOT of the probe-gap renumbering, independent of the emitter and the splicer:
/// globals `[user, probe, appended]`; the appended global (a later pass's) is read and written by code
/// and exported. Stripped, it must be global 1 at every site -- byte-identical
/// to the same module built without the probe.
#[test]
fn strip_closes_the_probe_gap_for_a_global_appended_after_the_probes() {
    let with_probe = gap_module(true, false);
    let without = gap_module(false, false);
    assert!(wasmparser::Validator::new()
        .validate_all(&with_probe)
        .is_ok());
    assert!(wasmparser::Validator::new().validate_all(&without).is_ok());
    assert_eq!(strip(&with_probe).unwrap(), without);
}

/// Control: a probe global read OUTSIDE a probe sequence cannot be renumbered -- refused, not copied.
#[test]
fn strip_refuses_a_probe_global_referenced_outside_a_probe() {
    let bad = gap_module(true, true);
    assert!(wasmparser::Validator::new().validate_all(&bad).is_ok());
    let err = strip(&bad).expect_err("a stray probe-global read must be refused");
    assert!(err.contains("referenced outside a probe"), "{err}");
}

/// `[g0 user, (g1 probe), g_app appended]`; `f` bumps the probe (when present), reads g_app, and
/// (`stray`) also reads the probe global outside the probe sequence.
fn gap_module(probe: bool, stray: bool) -> Vec<u8> {
    use wasm_encoder::{
        CodeSection, ConstExpr, CustomSection, ExportKind, ExportSection, Function,
        FunctionSection, GlobalSection, GlobalType, Instruction as I, Module, TypeSection, ValType,
    };
    let gt = |mutable| GlobalType {
        val_type: ValType::I32,
        mutable,
        shared: false,
    };
    let app = if probe { 2 } else { 1 };
    let mut m = Module::new();
    let mut ty = TypeSection::new();
    ty.ty().function([], [ValType::I32]);
    m.section(&ty);
    let mut fs = FunctionSection::new();
    fs.function(0);
    m.section(&fs);
    let mut gs = GlobalSection::new();
    gs.global(gt(false), &ConstExpr::i32_const(7));
    if probe {
        gs.global(gt(true), &ConstExpr::i32_const(0));
    }
    gs.global(gt(true), &ConstExpr::i32_const(6656));
    m.section(&gs);
    let mut es = ExportSection::new();
    es.export("f", ExportKind::Func, 0);
    es.export("app", ExportKind::Global, app);
    if probe {
        es.export("__pe0", ExportKind::Global, 1);
    }
    m.section(&es);
    if probe {
        m.section(&CustomSection {
            name: SECTION_NAME.into(),
            data: b"{\"base\":1,\"probes\":[[\"crates/x.rs\",1,1,\"site\"]]}"
                .as_slice()
                .into(),
        });
    }
    let mut f = Function::new([]);
    if probe {
        f.instruction(&I::GlobalGet(1));
        f.instruction(&I::I32Const(1));
        f.instruction(&I::I32Add);
        f.instruction(&I::GlobalSet(1));
    }
    f.instruction(&I::GlobalGet(app));
    f.instruction(&I::I32Const(8));
    f.instruction(&I::I32Sub);
    f.instruction(&I::GlobalSet(app));
    f.instruction(&I::GlobalGet(app));
    if stray {
        f.instruction(&I::GlobalGet(1));
        f.instruction(&I::I32Add);
    }
    f.instruction(&I::End);
    let mut code = CodeSection::new();
    code.function(&f);
    m.section(&code);
    m.finish()
}

#[test]
fn malformed_probe_map_is_refused_not_ignored() {
    let module = pyths_parser::parse("def f(a: int) -> int:\n    return a + 1\n").unwrap();
    prod_exec::set_enabled(true);
    let on = codegen_wasm(&module);
    let needle = b"{\"base\":";
    let pos = on
        .wasm
        .windows(needle.len())
        .position(|w| w == needle)
        .unwrap();
    let mut bad = on.wasm.clone();
    bad[pos + needle.len()] = b'x';
    assert!(
        strip(&bad).is_err(),
        "a malformed probe map must be an error"
    );
}
