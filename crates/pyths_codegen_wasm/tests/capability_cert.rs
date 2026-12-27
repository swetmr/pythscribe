//! v0.2.10 §A.3 capability certificate (review A9) — point 4 of the ONE
//! WASM-admission certificate checker (`cert::check_certificate`): every
//! emitted module's IMPORT section is empty or lists only entries on the
//! published pure-helper allowlist (`cert::KERNEL_IMPORT_ALLOWLIST`).
//!
//! (1) every corpus kernel certifies; (2) the same kernels re-encoded with a
//! host import are RED (plus near-miss import shapes); (3) dropping any one
//! allowlist entry turns exactly the kernels that use it RED; plus the binding
//! of the allowlist to the codegen's math table. The T13 before/after witness
//! is `capability_cert_t13.rs` (pre-existing API only).

#[path = "support/a9.rs"]
mod a9;

use std::collections::{BTreeMap, BTreeSet};

use pyths_codegen_wasm::cert::{
    build_certificate, certify_kernel_imports, check_certificate, check_import_section_against,
    parse_wasm_imports, AllowedImport, Certificate, KERNEL_IMPORT_ALLOWLIST,
};
use pyths_codegen_wasm::codegen_wasm;

struct Compiled {
    label: String,
    module: pyths_syntax::ast::Module,
    wasm: Vec<u8>,
    kernels: Vec<String>,
    /// #562: the certificate of THIS compilation (the settled admitted set).
    cert: Certificate,
}

/// Corpus labels that do NOT parse: counted as INAPPLICABLE (T7), never silently dropped.
fn unparsable_corpus_labels() -> Vec<String> {
    a9::corpus()
        .into_iter()
        .filter(|(_, src)| pyths_parser::parse(src).is_err())
        .map(|(label, _)| label)
        .collect()
}

/// Every corpus module that parses, compiled by the shipped codegen.
fn compiled_corpus() -> Vec<Compiled> {
    let mut out = Vec::new();
    for (label, src) in a9::corpus() {
        let Ok(module) = pyths_parser::parse(&src) else {
            // Negative fixtures / compressed syntax: the examples gate skips them
            // too. The A9-named corpora must all parse (asserted below).
            assert!(
                label.starts_with("examples:"),
                "A9 corpus module does not parse: {label}"
            );
            continue;
        };
        let o = codegen_wasm(&module);
        out.push(Compiled {
            label,
            module,
            kernels: o.compiled_functions.clone(),
            wasm: o.wasm,
            cert: o.certificate,
        });
    }
    out
}

/// #534 / #493b Mb1a: NO compiled kernel imports `math` any more (the transcendentals are spliced
/// CORE-MATH routines, the rest native instructions; the frozen array arm that kept the host
/// import is deleted). The allowlist controls therefore run on INJECTED modules: one real scalar
/// kernel re-encoded with each allowlist entry's import, in the entry's own shape.
fn injected_allowlist_modules() -> Vec<(AllowedImport, Compiled)> {
    let src = "def k(x: float) -> float:\n    return x + 1.0\n";
    let module = pyths_parser::parse(src).unwrap();
    let o = codegen_wasm(&module);
    assert_eq!(o.compiled_functions, vec!["k".to_string()]);
    KERNEL_IMPORT_ALLOWLIST
        .iter()
        .map(|a| {
            let shape = if a.arity == 2 {
                a9::Injected::FuncF64Binary
            } else {
                a9::Injected::FuncF64Unary
            };
            let wasm = a9::inject(&o.wasm, a.module, a.name, shape);
            assert!(
                a9::is_valid(&wasm),
                "{}.{}: injected module is not valid",
                a.module,
                a.name
            );
            (
                *a,
                Compiled {
                    label: format!("allowlist:{}.{}", a.module, a.name),
                    module: module.clone(),
                    kernels: o.compiled_functions.clone(),
                    wasm,
                    cert: o.certificate.clone(),
                },
            )
        })
        .collect()
}

fn imports_of(c: &Compiled) -> BTreeSet<String> {
    parse_wasm_imports(&c.wasm)
        .unwrap_or_else(|e| panic!("{}: {e}", c.label))
        .into_iter()
        // #534: a CORE-MATH placeholder is pipeline-internal (spliced away), never a host import
        .filter(|i| !pyths_codegen_wasm::cert::is_crm_placeholder(i))
        .map(|i| format!("{}.{}", i.module, i.name))
        .collect()
}

/// Prefix of every point-4 (capability) violation.
const CAP: &str = "capability certificate:";

// #562 ROOT FIX: the 40-module `PRE_EXISTING_EXPORT_RED` pin that lived here is GONE. The
// certificate is now built from the SETTLED (post-drain) admitted set — the one authority
// `codegen_wasm_from` ships — so points 0-3 are green on the whole corpus with no
// exceptions (asserted below), and the pre-drain certificate is the paired RED control
// in `cert_post_drain_562.rs`.

fn kernel_refs(c: &Compiled) -> Vec<&str> {
    c.kernels.iter().map(String::as_str).collect()
}

// ---- (1) positive: every corpus kernel passes the certificate ---------------

#[test]
fn every_corpus_kernel_passes_the_capability_certificate() {
    let corpus = compiled_corpus();
    let mut per_corpus: BTreeMap<&str, (usize, usize)> = BTreeMap::new();
    let mut imported: BTreeMap<String, usize> = BTreeMap::new();
    let mut other_red: BTreeMap<String, String> = BTreeMap::new();
    for c in &corpus {
        let cert = &c.cert;
        let v = check_certificate(cert, &c.wasm, &c.module);
        let (cap, other): (Vec<&String>, Vec<&String>) = v.iter().partition(|m| m.starts_with(CAP));
        assert!(
            cap.is_empty(),
            "capability certificate REJECTED for {}:\n{cap:?}",
            c.label
        );
        if let Some(first) = other.first() {
            other_red.insert(c.label.replace('\\', "/"), (*first).clone());
        }
        let cap = certify_kernel_imports(&c.wasm, &kernel_refs(c))
            .unwrap_or_else(|e| panic!("{}: {e}", c.label));
        let group = c.label.split([':', '/']).next().unwrap();
        let e = per_corpus.entry(group).or_default();
        e.0 += 1;
        if !c.wasm.is_empty() {
            e.1 += 1;
        }
        for i in &cap.imports {
            *imported
                .entry(format!("{}.{}", i.module, i.name))
                .or_default() += 1;
        }
    }
    // #562: the OTHER certificate points (0-3) are green on EVERY corpus module — the
    // certificate describes the settled compilation, so no pin is needed or allowed.
    assert!(
        other_red.is_empty(),
        "non-capability certificate violations (the #562 class: certificate vs settled \
         admission drift): {other_red:#?}"
    );
    // The convenience `build_certificate(module)` is the SAME authority (it runs the
    // shipped driver), so its admitted set equals the compilation's on every module.
    for c in &corpus {
        assert_eq!(
            build_certificate(&c.module).admitted_names(),
            c.cert.admitted_names(),
            "{}: build_certificate diverges from the compilation's certificate",
            c.label
        );
    }
    println!("A9 capability certificate: per corpus (modules, emitting WASM): {per_corpus:?}");
    println!("A9 imports observed (module count): {imported:?}");
    // The named corpora are really exercised (not silently empty / all-JS).
    for (group, min_wasm) in [
        ("livermore", 24),
        ("wasm_net", 29),
        ("demo", 9),
        ("witness", 16),
    ] {
        let (_, w) = per_corpus.get(group).copied().unwrap_or_default();
        assert!(w >= min_wasm, "{group}: only {w} modules emitted WASM");
    }
    // #493b Mb1a: NO compiled corpus kernel imports anything (the host-math arm is gone with the
    // frozen arm; `no-host-math-import` (i) is the release gate of the same fact).
    assert!(
        imported.is_empty(),
        "a compiled kernel still imports a host function: {imported:?}"
    );
    // Every allowlist entry is exercised by an injected module (its own shape) and certifies GREEN.
    for (a, c) in injected_allowlist_modules() {
        let v = check_import_section_against(&c.wasm, &kernel_refs(&c), KERNEL_IMPORT_ALLOWLIST);
        assert!(
            v.is_empty(),
            "allowlist entry {}.{} is refused by its own allowlist: {v:?}",
            a.module,
            a.name
        );
    }
}

// ---- (2) negative: a host import is RED -------------------------------------

#[test]
fn a_host_import_injected_into_every_corpus_kernel_is_red() {
    let corpus = compiled_corpus();
    let mut n = 0usize;
    for c in corpus.iter().filter(|c| !c.wasm.is_empty()) {
        let bad = a9::inject_host_import(&c.wasm, "wasi_snapshot_preview1", "fd_write");
        assert!(
            a9::is_valid(&bad),
            "{}: injected module is not valid wasm",
            c.label
        );
        let cert = &c.cert;
        let v = check_certificate(cert, &bad, &c.module);
        let hits: Vec<&String> = v
            .iter()
            .filter(|m| m.contains("`wasi_snapshot_preview1.fd_write`"))
            .collect();
        assert_eq!(
            hits.len(),
            1,
            "{}: expected ONE import violation, got {v:?}",
            c.label
        );
        // ... and the injection adds ONLY that violation (points 0-3 say exactly
        // what they said on the honest module), so the RED is the capability
        // certificate's, not a malformed-module side effect.
        let honest = check_certificate(cert, &c.wasm, &c.module);
        assert_eq!(
            v.len(),
            honest.len() + 1,
            "{}: unexpected extra violations {v:?}",
            c.label
        );
        // Names the kernel(s) in the module.
        for k in &c.kernels {
            assert!(
                hits[0].contains(&format!("`{k}`")),
                "{}: kernel not named: {}",
                c.label,
                hits[0]
            );
        }
        // The compile path's entry point refuses it too (the CLI's RED).
        let err = certify_kernel_imports(&bad, &kernel_refs(c)).unwrap_err();
        assert!(err.contains("fd_write"), "{err}");
        n += 1;
    }
    assert!(n >= 70, "too few WASM kernels injected: {n}");
}

#[test]
fn near_miss_imports_are_red() {
    let src = "import math\n\ndef k(x: float) -> float:\n    return math.sqrt(x)\n";
    let module = pyths_parser::parse(src).unwrap();
    let o = codegen_wasm(&module);
    let cert = &o.certificate;
    assert!(check_certificate(cert, &o.wasm, &module).is_empty());
    let cases: [(&str, &str, a9::Injected, &str); 4] = [
        // an allowlisted NAME with the wrong signature
        ("math", "sin", a9::Injected::FuncI32, "func(i32)->(i32)"),
        // the right namespace, an impure name, f64-returning (a clock / RNG shape)
        (
            "math",
            "random",
            a9::Injected::FuncF64Nullary,
            "func()->(f64)",
        ),
        ("env", "now", a9::Injected::FuncF64Nullary, "func()->(f64)"),
        // a non-function import
        ("env", "secret", a9::Injected::GlobalI32, "global"),
    ];
    for (m, n, shape, ty) in cases {
        let bad = a9::inject(&o.wasm, m, n, shape);
        assert!(a9::is_valid(&bad), "{m}.{n}: not valid");
        let v = check_certificate(cert, &bad, &module);
        assert!(
            v.len() == 1 && v[0].contains(&format!("`{m}.{n}` ({ty})")) && v[0].contains("`k`"),
            "{m}.{n}: {v:?}"
        );
    }
    // Unreadable bytes fail closed.
    let v = check_import_section_against(
        b"\0asm\x01\x00\x00\x00\x02\x05\x01",
        &["k"],
        KERNEL_IMPORT_ALLOWLIST,
    );
    assert!(
        v.len() == 1 && v[0].contains("could not read the import section"),
        "{v:?}"
    );
}

// ---- (3) the allowlist is load-bearing --------------------------------------

#[test]
fn removing_any_allowlist_entry_turns_exactly_its_users_red() {
    // #493b Mb1a: the users are the injected modules (one per entry); the compiled corpus (import-free)
    // is included as the never-RED half of every reduction.
    let mut corpus: Vec<Compiled> = compiled_corpus()
        .into_iter()
        .filter(|c| !c.wasm.is_empty())
        .collect();
    corpus.extend(injected_allowlist_modules().into_iter().map(|(_, c)| c));
    for (idx, entry) in KERNEL_IMPORT_ALLOWLIST.iter().enumerate() {
        let reduced: Vec<AllowedImport> = KERNEL_IMPORT_ALLOWLIST
            .iter()
            .enumerate()
            .filter(|(i, _)| *i != idx)
            .map(|(_, a)| *a)
            .collect();
        let key = format!("{}.{}", entry.module, entry.name);
        let mut users = 0usize;
        for c in &corpus {
            let uses = imports_of(c).contains(&key);
            let v = check_import_section_against(&c.wasm, &kernel_refs(c), &reduced);
            if uses {
                users += 1;
                assert!(
                    v.iter().any(|m| m.contains(&format!("`{key}`"))),
                    "{}: uses {key} but stayed green without it",
                    c.label
                );
            } else {
                assert!(
                    v.is_empty(),
                    "{}: does not use {key} but went RED: {v:?}",
                    c.label
                );
            }
        }
        assert!(
            users >= 1,
            "{key}: no kernel uses it (the control would be vacuous)"
        );
    }
    // The empty allowlist turns every importing kernel RED and no import-free one.
    let mut importing = 0usize;
    for c in &corpus {
        let v = check_import_section_against(&c.wasm, &kernel_refs(c), &[]);
        assert_eq!(v.is_empty(), imports_of(c).is_empty(), "{}: {v:?}", c.label);
        importing += usize::from(!v.is_empty());
    }
    assert_eq!(
        importing,
        KERNEL_IMPORT_ALLOWLIST.len(),
        "exactly the injected modules import (one per allowlist entry): {importing}"
    );
}

// ---- binding: the published allowlist vs the codegen's math table ----------

#[test]
fn allowlist_is_bound_to_the_codegen_math_table() {
    let allow: BTreeSet<(&str, &str, u32)> = KERNEL_IMPORT_ALLOWLIST
        .iter()
        .map(|a| (a.module, a.name, a.arity))
        .collect();
    let codegen: BTreeSet<(&str, &str, u32)> = pyths_codegen_wasm::emit::MATH_FUNCTIONS
        .iter()
        .map(|(n, a)| ("math", *n, *a))
        .collect();
    assert_eq!(
        allow, codegen,
        "the codegen's math import table and the published capability allowlist differ: a new \
         codegen import needs an explicit allowlist decision (with a purity justification), and \
         an allowlist entry the codegen cannot emit is dead policy"
    );
    assert_eq!(
        allow.len(),
        KERNEL_IMPORT_ALLOWLIST.len(),
        "duplicate allowlist entry"
    );
    for a in KERNEL_IMPORT_ALLOWLIST {
        assert!(
            a.why_pure.contains("no I/O"),
            "{}.{}: no purity justification",
            a.module,
            a.name
        );
    }
}

#[test]
fn capability_evidence_is_emitted_in_the_certificate_json() {
    // #534 / #493b Mb1a: no compiled kernel imports `math` (an array kernel's transcendental is a
    // `crm-pending` refusal, its `sqrt` native), so the evidence rows come from an INJECTED module
    // with the two allowlisted shapes; a compiled kernel certifies EMPTY below.
    let src = "def k(x: float) -> float:\n    return x + 1.0\n";
    let module = pyths_parser::parse(src).unwrap();
    let o = codegen_wasm(&module);
    // (import-section order = injection order: `pow` first, then `sqrt`, as the rows below)
    let injected = a9::inject(
        &a9::inject(&o.wasm, "math", "pow", a9::Injected::FuncF64Binary),
        "math",
        "sqrt",
        a9::Injected::FuncF64Unary,
    );
    let cap = certify_kernel_imports(&injected, &["k"]).unwrap();
    let json = o.certificate.to_json_with_capability(&cap);
    let v: serde_json::Value = serde_json::from_str(&json).expect("certificate JSON parses");
    assert_eq!(v["pass"], "wasm-admission");
    assert_eq!(v["capability"]["allowlist"], "pure-math-f64.v1");
    let names: Vec<String> = v["capability"]["imports"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| {
            format!(
                "{}.{}:{}",
                i["module"].as_str().unwrap(),
                i["name"].as_str().unwrap(),
                i["type"].as_str().unwrap()
            )
        })
        .collect();
    assert_eq!(
        names,
        [
            "math.pow:func(f64,f64)->(f64)",
            "math.sqrt:func(f64)->(f64)"
        ]
    );
    // An import-free kernel certifies as an EMPTY import section.
    let m2 = pyths_parser::parse("def a(x: int) -> int:\n    return x + 1\n").unwrap();
    let cap2 = certify_kernel_imports(&codegen_wasm(&m2).wasm, &["a"]).unwrap();
    assert!(cap2.imports.is_empty() && cap2.to_json().contains("import section empty"));
    // #534 (W-C6 at the certificate): a NON-frozen math kernel certifies EMPTY too -- its CORE-MATH
    // placeholders are not imports of the final module (and `verify_final` refuses a surviving one).
    let m3 = pyths_parser::parse(
        "import math\n\ndef k(x: float) -> float:\n    return math.pow(x, 2.0) + math.sqrt(x)\n",
    )
    .unwrap();
    let o3 = codegen_wasm(&m3);
    assert!(o3.crm_routines.contains("pow"));
    let cap3 = certify_kernel_imports(&o3.wasm, &["k"]).unwrap();
    assert!(cap3.imports.is_empty(), "{:?}", cap3.imports);
}

/// T7 (codex A9 review note 2): the corpus modules skipped because they do not parse are an
/// explicit, counted INAPPLICABLE bucket, pinned two-sided. A newly unparsable example (or a
/// fixed one) changes this list and goes RED, so a corpus module can never vanish from the
/// certificate's evidence silently.
#[test]
fn unparsable_corpus_modules_are_counted_not_dropped() {
    let skipped = unparsable_corpus_labels();
    eprintln!(
        "[A9] inapplicable (unparsable) corpus modules: {} -> {:?}",
        skipped.len(),
        skipped
    );
    assert!(
        skipped.iter().all(|l| l.starts_with("examples:")),
        "only examples may be unparsable: {skipped:?}"
    );
    assert_eq!(
        skipped,
        PINNED_UNPARSABLE
            .iter()
            .map(|s| s.to_string())
            .collect::<Vec<_>>(),
        "the inapplicable bucket changed: re-pin deliberately (and say why) or fix the example"
    );
}
const PINNED_UNPARSABLE: &[&str] = &[];
