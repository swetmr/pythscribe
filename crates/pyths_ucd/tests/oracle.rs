//! V-U2, the `pyths_ucd` native leg (plan MU2 2.2): every function of the crate against `tools/ucd/ucd_ref.py`,
//! EXHAUSTIVELY for single code points (every cp for the lookups, every scalar value for the string operations, since
//! UTF-8 cannot carry a lone surrogate) and on the contextual corpus; the R-DEP-3 exports against the LIVE CPython
//! 3.14.7 oracle; the comparator against CPython's own `str` order; and the shipped JS runtime tables (MU1's
//! `runtime/src/ucd.js` + `ucd_norm.js`) against the crate, on every code point.
//!
//! Every length-changing operation is also checked for EXACT sizing on every input: the measuring pass equals the
//! bytes written, a buffer of the measured length is filled, and a buffer one byte shorter is `OutOfSpace`.
//!
//! Paired controls (each RED on its mutant, through the SAME checker): V-U2's Rust-upper-simple (first failing cp
//! U+00DF), ASCII-only (>= 136,000 `isalpha` cps, all 750 non-ASCII decimals), flag-bit-swap (`'A'.islower()`) and
//! decimal-offset (`int('١٢٣')` → 234).
mod support;
// MU2 2.3: the wasm leg of V-U2 (the committed blob under wasmtime and node), sharing this binary's expectation cache.
#[path = "oracle/wasm_leg.rs"]
mod wasm_leg;

use pyths_ucd::sink::{Measure, Sink, Write};
use pyths_ucd::{flag, CaseKind, CaseOp, Error, Form, Trie, Ucd, UCD};
use std::collections::BTreeMap;
use support::{domain_cps, input_for, phase, Expect, Stream, Val};

// ------------------------------------------------------------------------------------------------ the implementation
/// The R-DEP-3 exports, as function pointers so a control can swap ONE of them for a mutant.
#[derive(Clone, Copy)]
struct Rdep {
    lower_first: fn(u32) -> u32,
    upper_first: fn(u32) -> u32,
    is_cased: fn(u32) -> bool,
    casefix: fn(u32) -> Vec<u32>,
    is_decimal: fn(u32) -> bool,
    is_alnum: fn(u32) -> bool,
    is_space: fn(u32) -> bool,
    is_linebreak: fn(u32) -> bool,
}

fn casefix_sorted(cp: u32) -> Vec<u32> {
    let mut v: Vec<u32> = pyths_ucd::casefix(cp).iter().collect();
    v.sort_unstable();
    v
}

const EXPORTED: Rdep = Rdep {
    lower_first: pyths_ucd::lower_first,
    upper_first: pyths_ucd::upper_first,
    is_cased: pyths_ucd::is_cased,
    casefix: casefix_sorted,
    is_decimal: pyths_ucd::is_decimal,
    is_alnum: pyths_ucd::is_alnum,
    is_space: pyths_ucd::is_space,
    is_linebreak: pyths_ucd::is_linebreak,
};

struct Impl<'a> {
    u: Ucd<'a>,
    rdep: Rdep,
}

fn real() -> Impl<'static> {
    Impl {
        u: UCD,
        rdep: EXPORTED,
    }
}

/// Run a sink-generic op twice and check exact sizing; returns the bytes.
fn sized(what: &str, f: &dyn Fn(&mut dyn Sink) -> Result<(), Error>) -> Vec<u8> {
    let mut m = Measure::default();
    f(&mut m).unwrap_or_else(|e| panic!("{what}: measuring pass failed: {e:?}"));
    let mut buf = vec![0u8; m.bytes];
    let mut w = Write::new(&mut buf);
    f(&mut w).unwrap_or_else(|e| panic!("{what}: writing pass failed: {e:?}"));
    assert_eq!(
        w.len(),
        m.bytes,
        "{what}: measured {} bytes, wrote {}",
        m.bytes,
        w.len()
    );
    if m.bytes > 0 {
        let mut short = vec![0u8; m.bytes - 1];
        assert_eq!(
            f(&mut Write::new(&mut short)),
            Err(Error::OutOfSpace),
            "{what}: a short buffer must be OutOfSpace"
        );
    }
    buf
}

fn case_op(name: &str) -> Option<CaseOp> {
    Some(match name {
        "lower" | "ci_probe_A" | "ci_probe_0" | "sigma_right" => CaseOp::Lower,
        "upper" => CaseOp::Upper,
        "casefold" => CaseOp::Casefold,
        "title" | "cased_probe" => CaseOp::Title,
        "capitalize" => CaseOp::Capitalize,
        "swapcase" => CaseOp::Swapcase,
        _ => return None,
    })
}

fn form(name: &str) -> Option<Form> {
    Some(match name {
        "NFC" | "is_nfc" => Form::Nfc,
        "NFD" | "is_nfd" => Form::Nfd,
        "NFKC" | "is_nfkc" => Form::Nfkc,
        "NFKD" | "is_nfkd" => Form::Nfkd,
        _ => return None,
    })
}

impl Impl<'_> {
    /// A per-cp lookup (domain 0).
    fn lookup(&self, op: &str, cp: u32) -> Option<Val> {
        let u = &self.u;
        let r = &self.rdep;
        let kind = |k| Val::C(u.case_full(cp, k).as_slice().to_vec());
        Some(match op {
            "props_word" => Val::I(u.props(cp) as i32),
            "decimal" => Val::I(u.decimal(cp)),
            "ccc" => Val::I(u.ccc(cp) as i32),
            "decomp" => match u.decomposition(cp) {
                None => Val::N,
                Some((compat, cps)) => {
                    let mut v = vec![compat as u32];
                    v.extend(
                        cps.chunks(4)
                            .map(|b| u32::from_le_bytes(b.try_into().unwrap())),
                    );
                    Val::C(v)
                }
            },
            "case_lower" => kind(CaseKind::Lower),
            "case_upper" => kind(CaseKind::Upper),
            "case_title" => kind(CaseKind::Title),
            "case_fold" => kind(CaseKind::Fold),
            "lower_first" => Val::I((r.lower_first)(cp) as i32),
            "upper_first" => Val::I((r.upper_first)(cp) as i32),
            "is_cased" => Val::B((r.is_cased)(cp)),
            "casefix" => Val::C((r.casefix)(cp)),
            "is_decimal" => Val::B((r.is_decimal)(cp)),
            "is_alnum" => Val::B((r.is_alnum)(cp)),
            "is_space" => Val::B((r.is_space)(cp)),
            "is_linebreak" => Val::B((r.is_linebreak)(cp)),
            _ => return None,
        })
    }

    /// A string op on a UTF-8 input (domains 1 and 2).
    fn string(&self, op: &str, s: &[u8]) -> Option<Val> {
        let u = &self.u;
        let b = |r: Result<bool, Error>| Val::B(r.unwrap_or_else(|e| panic!("{op}: {e:?}")));
        if let Some(c) = case_op(op) {
            return Some(Val::S(sized(op, &|out| u.case_op(c, s, out))));
        }
        if let Some(f) = form(op) {
            let n = u.nf_scratch_len(f, s).unwrap();
            let mut scratch = vec![0u32; n];
            let k = u.normalize_cps(f, s, &mut scratch).unwrap();
            if n > 0 {
                let mut short = vec![0u32; n - 1];
                assert_eq!(
                    u.normalize_cps(f, s, &mut short),
                    Err(Error::OutOfSpace),
                    "{op}: short scratch"
                );
            }
            if op.starts_with("is_") {
                let mut sc = vec![0u32; n];
                return Some(b(u.is_normalized(f, s, &mut sc)));
            }
            let cps = &scratch[..k];
            let bytes = sized(op, &|out| Ucd::put_cps(cps, out));
            assert_eq!(
                bytes.len(),
                Ucd::cps_len_utf8(cps).unwrap(),
                "{op}: cps_len_utf8"
            );
            return Some(Val::S(bytes));
        }
        let sl = |(a, z): (usize, usize)| Val::S(s[a..z].to_vec());
        Some(match op {
            "isalpha" => b(u.isalpha(s)),
            "isdecimal" => b(u.isdecimal(s)),
            "isdigit" => b(u.isdigit(s)),
            "isnumeric" => b(u.isnumeric(s)),
            "isalnum" => b(u.isalnum(s)),
            "isspace" => b(u.isspace(s)),
            "isupper" | "upper_ctx" => b(u.isupper(s)),
            "islower" | "lower_ctx" => b(u.islower(s)),
            "istitle" | "title_ctx" => b(u.istitle(s)),
            "isprintable" => b(u.isprintable(s)),
            "isidentifier" | "ident_continue" => b(u.isidentifier(s)),
            "isascii" => b(u.isascii(s)),
            "strip" => sl(u.strip_bounds(s).unwrap()),
            "lstrip" => sl(u.lstrip_bounds(s).unwrap()),
            "rstrip" => sl(u.rstrip_bounds(s).unwrap()),
            "split" => Val::L(
                u.split_whitespace(s)
                    .unwrap()
                    .map(|(a, z)| s[a..z].to_vec())
                    .collect(),
            ),
            "splitlines" => Val::L(
                u.splitlines(s)
                    .unwrap()
                    .map(|(a, z, _)| s[a..z].to_vec())
                    .collect(),
            ),
            "splitlines_keep" => Val::L(
                u.splitlines(s)
                    .unwrap()
                    .map(|(a, _, e)| s[a..e].to_vec())
                    .collect(),
            ),
            "tnum" | "tnum_ws" => Val::S(sized(op, &|out| u.transform_numeric(s, out))),
            _ => return None,
        })
    }
}

// ------------------------------------------------------------------------------------------------ the checker
#[derive(Debug, Default)]
struct OpResult {
    checked: usize,
    mismatches: usize,
    first_cp: Option<u32>,
    witnesses: Vec<String>,
    mismatch_index: Vec<usize>,
}

fn show(v: &Val) -> String {
    match v {
        Val::S(b) => format!("{:?}", String::from_utf8_lossy(b)),
        Val::L(l) => format!(
            "{:?}",
            l.iter()
                .map(|b| String::from_utf8_lossy(b).into_owned())
                .collect::<Vec<_>>()
        ),
        Val::C(c) => format!("{:x?}", c),
        v => format!("{v:?}"),
    }
}

/// Check every op record of `phase_name` against `imp`; the record set must be exactly `ops` (a producer that drops
/// or renames an op is RED, never a silent skip), and each record must hold the whole domain.
fn check_phase(phase_name: &str, imp: &Impl, ops: &[&str]) -> BTreeMap<String, OpResult> {
    let bytes = phase(phase_name);
    let st = Stream::parse(&bytes);
    let names: Vec<&str> = st.ops.iter().map(|o| o.name.as_str()).collect();
    assert_eq!(
        names, ops,
        "{phase_name}: the producer's op list != the checker's"
    );
    let mut out = BTreeMap::new();
    for rec in &st.ops {
        let mut r = OpResult::default();
        fn note(r: &mut OpResult, i: usize, label: String, want: &Val, got: &Val, cp: Option<u32>) {
            r.mismatches += 1;
            r.mismatch_index.push(i);
            if r.first_cp.is_none() {
                r.first_cp = cp;
            }
            if r.witnesses.len() < 8 {
                r.witnesses.push(format!(
                    "{label}: expected {} got {}",
                    show(want),
                    show(got)
                ));
            }
        }
        match rec.domain {
            0 | 1 => {
                let cps = domain_cps(rec.domain);
                assert_eq!(
                    rec.count,
                    cps.len(),
                    "{phase_name}/{}: {} values for a domain of {}",
                    rec.name,
                    rec.count,
                    cps.len()
                );
                for (i, (cp, want)) in cps.iter().zip(rec.values()).enumerate() {
                    let (got, inp) = if rec.domain == 0 {
                        (
                            imp.lookup(&rec.name, *cp)
                                .unwrap_or_else(|| panic!("no lookup op {}", rec.name)),
                            None,
                        )
                    } else {
                        let c = char::from_u32(*cp).unwrap().to_string();
                        let inp = input_for(&rec.name, &c);
                        (
                            imp.string(&rec.name, inp.as_bytes())
                                .unwrap_or_else(|| panic!("no string op {}", rec.name)),
                            Some(inp),
                        )
                    };
                    let want = match want {
                        Expect::V(v) => v,
                        Expect::Same => {
                            Val::S(inp.clone().expect("'x' only on string inputs").into_bytes())
                        }
                    };
                    if got != want {
                        note(
                            &mut r,
                            i,
                            format!("U+{cp:04X} input {inp:?}"),
                            &want,
                            &got,
                            Some(*cp),
                        );
                    }
                    r.checked += 1;
                }
            }
            2 => {
                assert_eq!(
                    rec.count,
                    st.corpus.len(),
                    "{phase_name}/{}: corpus size",
                    rec.name
                );
                for (i, (s, want)) in st.corpus.iter().zip(rec.values()).enumerate() {
                    let got = imp
                        .string(&rec.name, s)
                        .unwrap_or_else(|| panic!("no string op {}", rec.name));
                    let want = match want {
                        Expect::V(v) => v,
                        Expect::Same => Val::S(s.to_vec()),
                    };
                    if got != want {
                        note(
                            &mut r,
                            i,
                            format!("{:?}", String::from_utf8_lossy(s)),
                            &want,
                            &got,
                            None,
                        );
                    }
                    r.checked += 1;
                }
            }
            d => panic!("bad domain {d}"),
        }
        out.insert(rec.name.clone(), r);
    }
    out
}

/// Print the per-op counts (the exit-criterion evidence) and fail on any mismatch.
fn assert_green(label: &str, res: &BTreeMap<String, OpResult>) {
    let mut bad = Vec::new();
    for (op, r) in res {
        println!(
            "[{label}] {op}: {} checked, {} mismatches",
            r.checked, r.mismatches
        );
        assert!(r.checked > 0, "{label}/{op}: nothing checked (vacuous)");
        if r.mismatches > 0 {
            bad.push(format!(
                "{op}: {} mismatches\n    {}",
                r.mismatches,
                r.witnesses.join("\n    ")
            ));
        }
    }
    assert!(
        bad.is_empty(),
        "{label}: pyths_ucd != the expectation:\n  {}",
        bad.join("\n  ")
    );
}

fn green(phase_name: &str, ops: &[&str]) {
    let res = check_phase(phase_name, &real(), ops);
    assert_green(phase_name, &res);
}

// ------------------------------------------------------------------------------------------------ the legs (GREEN)
const PRED_A: &[&str] = &["isalpha", "isdecimal", "isdigit", "isnumeric", "isalnum"];
const PRED_B: &[&str] = &["isspace", "isupper", "islower", "istitle"];
const PRED_C: &[&str] = &["isprintable", "isidentifier", "isascii"];
const PRED_D: &[&str] = &["ident_continue", "upper_ctx", "lower_ctx", "title_ctx"];
const CASE_A: &[&str] = &[
    "lower",
    "upper",
    "casefold",
    "title",
    "capitalize",
    "swapcase",
];
const RDEP: &[&str] = &[
    "lower_first",
    "upper_first",
    "is_cased",
    "casefix",
    "is_decimal",
    "is_alnum",
    "is_space",
    "is_linebreak",
];
const CTX: &[&str] = &[
    "lower",
    "upper",
    "casefold",
    "title",
    "capitalize",
    "swapcase",
    "isalpha",
    "isalnum",
    "isdigit",
    "isdecimal",
    "isnumeric",
    "isspace",
    "isupper",
    "islower",
    "istitle",
    "isprintable",
    "isidentifier",
    "isascii",
    "strip",
    "lstrip",
    "rstrip",
    "split",
    "splitlines",
    "splitlines_keep",
    "NFC",
    "NFD",
    "NFKC",
    "NFKD",
    "is_nfc",
    "is_nfd",
    "is_nfkc",
    "is_nfkd",
    "tnum",
];

#[test]
fn lookups_every_cp_vs_ucd_ref() {
    green("lookupA", &["props_word", "decimal", "ccc", "decomp"]);
    green(
        "lookupB",
        &["case_lower", "case_upper", "case_title", "case_fold"],
    );
}

#[test]
fn rdep_exports_every_cp_vs_live_cpython() {
    green("rdep", RDEP);
}

#[test]
fn predicates_every_scalar_vs_ucd_ref() {
    green("predA", PRED_A);
    green("predB", PRED_B);
    green("predC", PRED_C);
    green("predD", PRED_D);
}

#[test]
fn whitespace_every_scalar_vs_ucd_ref() {
    green("wsA", &["strip", "lstrip", "rstrip"]);
    green("wsB", &["split", "splitlines", "splitlines_keep"]);
}

#[test]
fn casing_every_scalar_vs_ucd_ref() {
    green("caseA", CASE_A);
    green("caseB", &["cased_probe", "ci_probe_A"]);
    green("caseC", &["ci_probe_0", "sigma_right"]);
}

#[test]
fn normalization_every_scalar_vs_ucd_ref() {
    green("norm", &["NFC", "NFD", "NFKC", "NFKD"]);
}

/// MU2 2.3: the decomposition walk is iterative (a constant shadow-stack need on wasm32) with a fixed stack of
/// `MAX_DECOMP_DEPTH` pending mapping tails. Measure the deepest mapping nesting of the pinned data over EVERY cp,
/// under the compatibility mappings (a superset of the canonical ones), and require it to fit. Hangul syllables are
/// decomposed algorithmically (no nesting) and are never a mapping element's own mapping.
#[test]
fn decomposition_nesting_fits_the_walk() {
    fn nesting(cp: u32, memo: &mut std::collections::HashMap<u32, usize>) -> usize {
        if let Some(&d) = memo.get(&cp) {
            return d;
        }
        let d = match UCD.decomposition(cp) {
            Some((_, cps)) if !cps.is_empty() => {
                1 + cps
                    .chunks(4)
                    .map(|b| nesting(u32::from_le_bytes(b.try_into().unwrap()), memo))
                    .max()
                    .unwrap()
            }
            _ => 0,
        };
        memo.insert(cp, d);
        d
    }
    let mut memo = std::collections::HashMap::new();
    let (deepest, at) = (0..0x110000u32)
        .map(|cp| (nesting(cp, &mut memo), cp))
        .max()
        .unwrap();
    println!(
        "[decomp] deepest nesting {deepest} at U+{at:04X}; the walk holds {}",
        pyths_ucd::MAX_DECOMP_DEPTH
    );
    assert!(
        deepest >= 2,
        "the measurement is vacuous: no nested mapping found"
    );
    assert!(
        deepest <= pyths_ucd::MAX_DECOMP_DEPTH,
        "U+{at:04X} nests {deepest} mappings deep > MAX_DECOMP_DEPTH {}",
        pyths_ucd::MAX_DECOMP_DEPTH
    );
}

#[test]
fn numeric_transform_every_scalar_vs_ucd_ref() {
    green("num", &["tnum", "tnum_ws"]);
}

#[test]
fn contextual_corpus_vs_ucd_ref() {
    green("ctx", CTX);
}

/// Requirements 3.5 / L-U1c: byte order on UTF-8 is code-point order; every ordered pair of the boundary set (all
/// strings of length 0..3 over the non-surrogate alphabet) against CPython's sorted order.
#[test]
fn comparator_every_boundary_pair_vs_cpython_order() {
    let bytes = phase("cmp");
    let st = Stream::parse(&bytes);
    assert_eq!(st.ops.len(), 1);
    let rank: Vec<i32> = st.ops[0]
        .values()
        .map(|v| match v {
            Expect::V(Val::I(r)) => r,
            v => panic!("rank: {v:?}"),
        })
        .collect();
    let n = st.corpus.len();
    assert_eq!(n, 1 + 11 + 121 + 1331, "the boundary set");
    let mut bad = 0usize;
    for i in 0..n {
        for j in 0..n {
            if pyths_ucd::cmp(st.corpus[i], st.corpus[j]) != rank[i].cmp(&rank[j]) {
                bad += 1;
            }
        }
    }
    println!("[cmp] {} ordered pairs checked, {bad} mismatches", n * n);
    assert_eq!(bad, 0);
}

// ------------------------------------------------------------------------------------------------ the JS tables
/// MU2 rule: the crate agrees with the SHIPPED JS runtime tables (MU1's `ucd.js` / `ucd_norm.js`) on every code
/// point (lookups and R-DEP exports on every cp incl. surrogates; string ops on every scalar value) and on the
/// contextual corpus. A disagreement is attributed: the Rust side is checked against ucd_ref/CPython by the legs
/// above, so a JS-only difference names `ucd.js`.
#[test]
fn js_runtime_tables_agree_with_the_crate() {
    let legs: &[(&str, &[&str])] = &[
        (
            "js-lookup",
            &[
                "props_word",
                "decimal",
                "ccc",
                "decomp",
                "lower_first",
                "upper_first",
                "is_cased",
                "casefix",
                "is_space",
                "is_linebreak",
                "is_decimal",
                "is_alnum",
            ],
        ),
        (
            "js-predA",
            &[
                "isalpha",
                "isdecimal",
                "isdigit",
                "isnumeric",
                "isalnum",
                "isspace",
            ],
        ),
        (
            "js-predB",
            &[
                "isupper",
                "islower",
                "istitle",
                "isprintable",
                "isidentifier",
            ],
        ),
        (
            "js-predC",
            &["ident_continue", "upper_ctx", "lower_ctx", "title_ctx"],
        ),
        ("js-caseA", CASE_A),
        (
            "js-caseB",
            &["cased_probe", "ci_probe_A", "ci_probe_0", "sigma_right"],
        ),
        ("js-norm", &["NFC", "NFD", "NFKC", "NFKD"]),
        ("js-num", &["tnum", "tnum_ws", "strip", "lstrip", "rstrip"]),
        (
            "js-ctx",
            &[
                "lower",
                "upper",
                "casefold",
                "title",
                "capitalize",
                "swapcase",
                "isalpha",
                "isalnum",
                "isdigit",
                "isdecimal",
                "isnumeric",
                "isspace",
                "isupper",
                "islower",
                "istitle",
                "isprintable",
                "isidentifier",
                "strip",
                "lstrip",
                "rstrip",
                "NFC",
                "NFD",
                "NFKC",
                "NFKD",
                "is_nfc",
                "is_nfd",
                "is_nfkc",
                "is_nfkd",
                "tnum",
            ],
        ),
    ];
    let mut bad = Vec::new();
    for (ph, ops) in legs {
        let res = check_phase(ph, &real(), ops);
        for (op, r) in &res {
            println!(
                "[{ph}] {op}: {} checked, {} Rust/JS disagreements",
                r.checked, r.mismatches
            );
            assert!(r.checked > 0, "{ph}/{op}: vacuous");
            if r.mismatches > 0 {
                bad.push(format!(
                    "{ph}/{op}: {} disagreements (the crate is bound to ucd_ref/CPython by the other legs, so the \
                     defect is in runtime/src/ucd.js or ucd_norm.js unless that leg is also RED)\n    {}",
                    r.mismatches,
                    r.witnesses.join("\n    ")
                ));
            }
        }
    }
    assert!(
        bad.is_empty(),
        "pyths_ucd != the shipped JS tables:\n  {}",
        bad.join("\n  ")
    );
}

// ------------------------------------------------------------------------------------------------ paired controls
/// V-U2 Rust-upper-simple (requirements R-U-G7 r7; the regex spec's C-43): a test copy of the exports whose
/// `upper_first` reads UnicodeData's SIMPLE uppercase field (empty, i.e. identity, where the full mapping has more
/// than one cp) and whose `is_cased` is derived from it, as the crate's is. The SAME exhaustive check must go RED,
/// and its first failing cp must be U+00DF (`ß`: expected U+0053, mutant U+00DF); failing first elsewhere is a
/// harness error, not a pass.
#[test]
fn control_rust_upper_simple_is_red_at_u00df() {
    fn upper_simple(cp: u32) -> u32 {
        let m = UCD.case_full(cp, CaseKind::Upper);
        if m.len() == 1 {
            m.first()
        } else {
            cp
        }
    }
    fn is_cased_simple(cp: u32) -> bool {
        pyths_ucd::lower_first(cp) != cp || upper_simple(cp) != cp
    }
    let mutant = Impl {
        u: UCD,
        rdep: Rdep {
            upper_first: upper_simple,
            is_cased: is_cased_simple,
            ..EXPORTED
        },
    };
    let res = check_phase("rdep", &mutant, RDEP);
    let up = &res["upper_first"];
    println!(
        "[control rust-upper-simple] upper_first: {} mismatches, first at {:x?}: {:?}",
        up.mismatches,
        up.first_cp,
        up.witnesses.first()
    );
    assert!(
        up.mismatches > 0,
        "the Rust-upper-simple mutant stayed GREEN: the R-DEP-3 check is vacuous"
    );
    assert_eq!(
        up.first_cp,
        Some(0xDF),
        "the mutant must fail FIRST at U+00DF (C-43); got {:x?}",
        up.first_cp
    );
    assert!(
        up.witnesses[0].contains("expected I(83) got I(223)"),
        "{:?}",
        up.witnesses[0]
    );
    assert_eq!(
        res["is_cased"].first_cp,
        Some(0xDF),
        "is_cased derives from upper_first: RED at U+00DF too"
    );
    for op in [
        "lower_first",
        "casefix",
        "is_decimal",
        "is_alnum",
        "is_space",
        "is_linebreak",
    ] {
        assert_eq!(
            res[op].mismatches, 0,
            "{op} must be unaffected by the mutant"
        );
    }
}

/// A copy of the pinned blob with the PROPS words rewritten by `f` (a DATA-level mutant: the predicates read it).
fn props_mutant_blob(f: impl Fn(u32) -> u32) -> Vec<u8> {
    let mut b = pyths_ucd::BLOB.to_vec();
    let (off, n) = UCD.__props_words_span();
    for i in 0..n {
        let o = off + 4 * i;
        let w = u32::from_le_bytes(b[o..o + 4].try_into().unwrap());
        b[o..o + 4].copy_from_slice(&f(w).to_le_bytes());
    }
    b
}

/// V-U2 flag-bit-swap: the `lower` and `upper` bits exchanged in every PROPS word. RED on `'A'.islower()`.
#[test]
fn control_flag_swap_is_red() {
    let (lo, up) = (flag::LOWER, flag::UPPER);
    let blob = props_mutant_blob(|w| {
        let swapped = (if w & lo != 0 { up } else { 0 }) | (if w & up != 0 { lo } else { 0 });
        (w & !(lo | up)) | swapped
    });
    let mutant = Impl {
        u: Ucd::parse(&blob),
        rdep: EXPORTED,
    };
    assert!(
        mutant.u.islower(b"A").unwrap() && !UCD.islower(b"A").unwrap(),
        "the witness 'A'.islower()"
    );
    let res = check_phase("predB", &mutant, PRED_B);
    println!(
        "[control flag-swap] islower: {} mismatches, first {:x?}",
        res["islower"].mismatches, res["islower"].first_cp
    );
    assert_eq!(res["islower"].first_cp, Some(0x41), "RED first on 'A'");
    assert!(res["isupper"].mismatches > 0);
}

/// V-U2 decimal-offset: every decimal value + 1. RED on `int('١٢٣')` (T-NUM gives "234", CPython 123).
#[test]
fn control_decimal_offset_is_red() {
    let m = 0xF << flag::DEC_SHIFT;
    let blob = props_mutant_blob(|w| {
        let d = (w >> flag::DEC_SHIFT) & 0xF;
        if d != 0 {
            (w & !m) | ((d + 1) << flag::DEC_SHIFT)
        } else {
            w
        }
    });
    let mutant = Impl {
        u: Ucd::parse(&blob),
        rdep: EXPORTED,
    };
    let s = "\u{661}\u{662}\u{663}".as_bytes();
    let t = |u: &Ucd| String::from_utf8(sized("tnum", &|o| u.transform_numeric(s, o))).unwrap();
    assert_eq!(t(&UCD), "123");
    assert_eq!(t(&mutant.u), "234", "the witness int('١٢٣')");
    let res = check_phase("num", &mutant, &["tnum", "tnum_ws"]);
    println!(
        "[control decimal-offset] tnum: {} mismatches",
        res["tnum"].mismatches
    );
    assert!(res["tnum"].mismatches > 0 && res["tnum_ws"].mismatches > 0);
}

/// A trie (format of `ucd_ref.Trie`) that keeps `real`'s values for cps < 0x80 and maps every other cp to `other`.
fn ascii_only_trie(real: &Trie, other: u32) -> Vec<u8> {
    let (s1, s2) = (7u8, 4u8); // 128-cp leaf blocks, 16-entry mid blocks
    let nt = 0x110000usize >> (s1 + s2);
    let mut b = vec![s1, s2, 1, 1, 2, 0, 0, 0];
    for n in [nt, 32, 256] {
        b.extend_from_slice(&(n as u32).to_le_bytes());
    }
    b.push(0); // top[0] -> mid block 0
    b.extend(std::iter::repeat_n(1u8, nt - 1)); // every other top block -> mid block 1
    while !b.len().is_multiple_of(4) {
        b.push(0);
    }
    b.push(0); // mid block 0: [leaf 0, leaf 1 x 15]
    b.extend(std::iter::repeat_n(1u8, 31)); // ... and mid block 1: leaf 1 x 16
    for cp in 0..128u32 {
        b.extend_from_slice(&(real.get(cp) as u16).to_le_bytes());
    }
    for _ in 0..128 {
        b.extend_from_slice(&(other as u16).to_le_bytes());
    }
    b
}

/// V-U2 ASCII-only (D-W1 generalised): every cp >= 0x80 read as the all-zero PROPS word and the identity CASE record.
/// RED on >= 136,000 `isalpha` cps and on all 750 non-ASCII decimal digits.
#[test]
fn control_ascii_only_is_red() {
    let (pt, ct) = UCD.__tries();
    let (off, n) = UCD.__props_words_span();
    let blob = pyths_ucd::BLOB;
    let zero = (0..n)
        .find(|i| u32::from_le_bytes(blob[off + 4 * i..off + 4 * i + 4].try_into().unwrap()) == 0)
        .expect("an all-zero PROPS word") as u32;
    let pb = ascii_only_trie(&pt, zero);
    let cb = ascii_only_trie(&ct, 0); // CASE record 0 is the identity
    let mutant = Impl {
        u: UCD.__with_tries(Trie::parse(&pb, 0), Trie::parse(&cb, 0)),
        rdep: EXPORTED,
    };
    for cp in 0..0x80 {
        assert_eq!(mutant.u.props(cp), UCD.props(cp), "the mutant keeps ASCII");
    }
    let res = check_phase("predA", &mutant, PRED_A);
    let (a, d) = (&res["isalpha"], &res["isdecimal"]);
    println!(
        "[control ascii-only] isalpha: {} mismatches; isdecimal: {} mismatches",
        a.mismatches, d.mismatches
    );
    assert!(
        a.mismatches >= 136_000,
        "isalpha RED on >= 136,000 cps, got {}",
        a.mismatches
    );
    assert_eq!(
        d.mismatches, 750,
        "isdecimal RED on all 750 non-ASCII decimals"
    );
    assert_eq!(a.first_cp, Some(0xAA), "the first non-ASCII alpha (U+00AA)");
}

/// The JS cross-check is discriminating: the same comparison against the shipped `ucd.js` goes RED when the crate's
/// PROPS data is flag-swapped (so a GREEN cross-check means agreement, not a comparison that cannot fail).
#[test]
fn control_js_crosscheck_is_red_on_a_mutant_crate() {
    let (lo, up) = (flag::LOWER, flag::UPPER);
    let blob = props_mutant_blob(|w| {
        let swapped = (if w & lo != 0 { up } else { 0 }) | (if w & up != 0 { lo } else { 0 });
        (w & !(lo | up)) | swapped
    });
    let mutant = Impl {
        u: Ucd::parse(&blob),
        rdep: EXPORTED,
    };
    let res = check_phase(
        "js-predB",
        &mutant,
        &[
            "isupper",
            "islower",
            "istitle",
            "isprintable",
            "isidentifier",
        ],
    );
    println!(
        "[control js-crosscheck] islower: {} Rust/JS disagreements on the mutant",
        res["islower"].mismatches
    );
    assert_eq!(res["islower"].first_cp, Some(0x41));
    assert_eq!(
        res["isprintable"].mismatches, 0,
        "an untouched bit stays in agreement"
    );
}
