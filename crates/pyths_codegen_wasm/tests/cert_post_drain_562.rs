//! #562 — the WASM-admission certificate is built from the SETTLED (post-drain)
//! admitted set, and the paired control: a certificate built PRE-drain (from the
//! bare `analyze_module` result) is RED on every module codegen demotes.
//!
//! Root cause closed: `cert::build_certificate` used `analyze_module` BEFORE
//! codegen's typed-phase / #364 / settle-call demotions, so 40 corpus modules
//! certified functions the build then demoted (pinned as `PRE_EXISTING_EXPORT_RED`
//! until this fix). Now there is ONE constructor (`certificate_from_analysis`) and
//! ONE input authority (the analysis `codegen_wasm_from` emits the shipped module
//! from, `WasmCodegenOutput::certificate`).
//!
//! T7: the demoting-module set is COUNTED and pinned from below (the control
//! cannot be vacuous); a named witness (`binop_int_int.ps`, one of the 40) is
//! asserted to demote so the control stays bound to a concrete module.

#[path = "support/a9.rs"]
mod a9;

use std::collections::BTreeSet;

use pyths_codegen_wasm::cert::{certificate_from_analysis, check_certificate};
use pyths_codegen_wasm::codegen_wasm;
use pyths_hir::analyze_module;

struct Case {
    label: String,
    module: pyths_syntax::ast::Module,
    out: pyths_codegen_wasm::WasmCodegenOutput,
    /// Functions `analyze_module` admitted that codegen's drain demoted.
    demoted: BTreeSet<String>,
}

fn cases() -> Vec<Case> {
    let mut out = Vec::new();
    for (label, src) in a9::corpus() {
        let Ok(module) = pyths_parser::parse(&src) else {
            continue;
        };
        let pre: BTreeSet<String> = analyze_module(&module).eligible.keys().cloned().collect();
        let o = codegen_wasm(&module);
        let post: BTreeSet<String> = o.compiled_functions.iter().cloned().collect();
        assert!(
            post.is_subset(&pre),
            "{label}: codegen admitted a function the analysis did not: {:?}",
            post.difference(&pre).collect::<Vec<_>>()
        );
        let demoted = pre.difference(&post).cloned().collect();
        out.push(Case {
            label,
            module,
            out: o,
            demoted,
        });
    }
    out
}

/// The witness module from the issue's pinned list.
const WITNESS: &str = "wasm_net:tests/differential/wasm_net/corpus_dump/binop_int_int.ps";

#[test]
fn settled_certificate_is_green_on_every_corpus_module() {
    let cases = cases();
    let mut red = Vec::new();
    for c in &cases {
        // The certificate IS the settled admitted set, by construction.
        let admitted: BTreeSet<&str> = c.out.certificate.admitted_names().into_iter().collect();
        let compiled: BTreeSet<&str> = c
            .out
            .compiled_functions
            .iter()
            .map(String::as_str)
            .collect();
        assert_eq!(
            admitted, compiled,
            "{}: certificate != compiled set",
            c.label
        );
        // Every demoted function is recorded REJECTED (never silently dropped).
        for d in &c.demoted {
            assert!(
                c.out
                    .certificate
                    .funcs
                    .iter()
                    .any(|f| &f.name == d && !f.admitted),
                "{}: demoted `{d}` is not recorded as rejected",
                c.label
            );
        }
        let v = check_certificate(&c.out.certificate, &c.out.wasm, &c.module);
        if !v.is_empty() {
            red.push((c.label.replace('\\', "/"), v));
        }
    }
    assert!(red.is_empty(), "settled certificates RED: {red:#?}");
    assert!(cases.len() > 100, "corpus too small: {}", cases.len());
}

#[test]
fn pre_drain_certificate_is_red_on_every_demoting_module() {
    let cases = cases();
    let demoting: Vec<&Case> = cases.iter().filter(|c| !c.demoted.is_empty()).collect();
    let labels: Vec<String> = demoting
        .iter()
        .map(|c| c.label.replace('\\', "/"))
        .collect();
    eprintln!(
        "[#562] modules whose settled admission differs from the pre-drain analysis: {} -> {labels:?}",
        demoting.len()
    );
    // Not vacuous: the issue counted 40 such modules after #515; the class must still
    // be exercised by a substantial set, including the named witness.
    assert!(
        demoting.len() >= 30,
        "the pre-drain control would be vacuous: only {} demoting module(s)",
        demoting.len()
    );
    assert!(
        labels.iter().any(|l| l == WITNESS),
        "the named witness {WITNESS} no longer demotes a function: {labels:?}"
    );

    for c in demoting {
        // The MUTANT: certify the analysis BEFORE codegen settles it (the pre-#562 code).
        let pre_drain = certificate_from_analysis(&analyze_module(&c.module));
        for d in &c.demoted {
            assert!(
                pre_drain.admitted_names().contains(&d.as_str()),
                "{}: pre-drain certificate does not even claim `{d}`",
                c.label
            );
        }
        let v = check_certificate(&pre_drain, &c.out.wasm, &c.module);
        assert!(
            !v.is_empty(),
            "{}: a PRE-DRAIN certificate claiming {:?} was ACCEPTED against the settled build",
            c.label,
            c.demoted
        );
        // Every demoted function is named by the re-derivation arm (point 0) and, when a
        // module was emitted, by the artifact arm (point 3) too.
        for d in &c.demoted {
            assert!(
                v.iter()
                    .any(|m| m.contains(&format!("`{d}`")) && m.contains("does not admit it")),
                "{}: re-derivation did not name demoted `{d}`: {v:?}",
                c.label
            );
            if !c.out.wasm.is_empty() {
                assert!(
                    v.iter().any(|m| m.contains(&format!("`{d}`"))
                        && m.contains("absent from the emitted WASM exports")),
                    "{}: artifact arm did not name demoted `{d}`: {v:?}",
                    c.label
                );
            } else {
                assert!(
                    v.iter()
                        .any(|m| m.contains("but the emitted WASM is empty")),
                    "{}: empty-module arm silent: {v:?}",
                    c.label
                );
            }
        }
    }
}

/// A hand-forged "admitted" record for a function the settled build demoted is RED even
/// when the artifact arm is bypassed (an empty module): the re-derivation arm alone
/// catches the #562 class.
#[test]
fn rederivation_alone_catches_a_demoted_claim() {
    let cases = cases();
    let c = cases
        .iter()
        .find(|c| c.label.replace('\\', "/") == WITNESS)
        .expect("witness present");
    let d = c.demoted.iter().next().expect("witness demotes");
    let pre_drain = certificate_from_analysis(&analyze_module(&c.module));
    let v = check_certificate(&pre_drain, &[], &c.module);
    assert!(
        v.iter()
            .any(|m| m.contains(&format!("`{d}`")) && m.contains("does not admit it")),
        "{v:?}"
    );
}
