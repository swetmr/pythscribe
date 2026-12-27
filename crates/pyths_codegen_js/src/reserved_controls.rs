//! #jsrt -- the controls of the compiler-reserved user-identifier mapping (`reserved::sanitize_ident`).
//!
//! 1. SPOTs: every case of `tests/differential/jsrt/cases.json` (generated + CPython-pinned by
//!    gen_jsrt_spots.py: the three witnesses, one representative per reserved-name family, one per
//!    user-name emission site, the property-position GREEN pin, and the inline-helper module-level
//!    binding) compiled through the shipped inline lowering (`codegen_inline`, the `pyths run` path)
//!    and run under node prints CPython's output. The `compile` / `wasm` / `bundle` arms (and
//!    `pyths run` itself) are driven by `tests/differential/jsrt/jsrt_spots.py` against the release
//!    binary.
//! 2. Paired control: the mutant `js_reserved_in_user_ns` (the pre-fix `sanitize_ident`: JS reserved
//!    words only) must make every REACHABLE case diverge from CPython (a wrong value or a loud
//!    failure); a reachable case that stays green under the mutant is a vacuous SPOT and fails here.
//! 3. Derivation: the reserved set is EXACTLY the manifest + the inline prelude's top-level
//!    declarations minus the Python builtins -- checked against the manifest (XOR with the builtin
//!    exception set), against the inline text, and against CPython itself (`dir(builtins)`: a reserved
//!    name is never a CPython builtin; a manifest name that CPython lists as a builtin is never
//!    reserved).
//! 4. Drift gate: the committed `verification/reserved-names.txt` (the Lean model's table source)
//!    equals the derived set (`PYTHS_REGEN_RESERVED_NAMES=1` rewrites); the comparison is RED on a
//!    planted dropped / added / reordered name.
//! 5. The inline scanner: the column-0 scanner agrees with an independent brace-depth scanner of the
//!    same text, node confirms every scanned name is a module binding, and a planted declaration /
//!    a nested declaration are classified correctly.
//! 6. Property positions (`obj.pyLen`, `"pyLen"` keys, method names) are NOT mangled; the `.d.ts`
//!    declares exports and `extends` references under the sanitized JS name, method names verbatim.
//! 7. Every inline-only helper: a module binding ALL of them at module level runs exactly with the
//!    FULL inline prelude present (the shipped body with the prelude that defines every helper), and
//!    the same program under the mutant is a loud redeclaration.

use crate::js_temp_controls::{rewire, run_inline};
use crate::reserved::*;
use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::process::Command;

const CASES_JSON: &str = include_str!("../../../tests/differential/jsrt/cases.json");
const TABLE_REL: &str = "verification/reserved-names.txt";

fn repo_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("..")
}

struct Case {
    id: String,
    names: Vec<String>,
    src: String,
    expected: String,
    reachable: bool,
    run_arm: bool,
}

fn cases() -> Vec<Case> {
    let v: serde_json::Value = serde_json::from_str(CASES_JSON).expect("cases.json parses");
    let out: Vec<Case> = v["cases"]
        .as_array()
        .expect("cases array")
        .iter()
        .map(|c| Case {
            id: c["id"].as_str().unwrap().to_string(),
            names: c["names"]
                .as_array()
                .unwrap()
                .iter()
                .map(|n| n.as_str().unwrap().to_string())
                .collect(),
            src: c["src"].as_str().unwrap().to_string(),
            expected: c["expected"].as_str().unwrap().replace("\r\n", "\n"),
            reachable: c["reachable"].as_bool().unwrap(),
            run_arm: c["arms"].as_array().unwrap().iter().any(|a| a == "run"),
        })
        .collect();
    assert!(
        out.len() >= 30,
        "cases.json holds {} cases -- the generated corpus is missing (run gen_jsrt_spots.py)",
        out.len()
    );
    out
}

/// The mutant's module is judged by node (the redeclaration it is about must be LOUD at run time), so the crm
/// judge of the final-module sink is off for it: under the mutant a user function `__crm` keeps its name and the
/// sink would refuse the module first, at compile time (`the_sink_refuses_a_user_crm_binding_under_the_mutant`).
fn with_mutant<T>(f: impl FnOnce() -> T) -> T {
    crate::test_faults::set_thread(Some(FAULT_RESERVED_IN_USER_NS));
    crate::module_sink::CRM_OFF.with(|c| c.set(true));
    let r = f();
    crate::module_sink::CRM_OFF.with(|c| c.set(false));
    crate::test_faults::set_thread(None);
    r
}

/// Under the pre-fix mapping a user `def __crm(a, b)` is emitted as the module's own `__crm(1, 2)`: the sink's crm
/// judge refuses that shape at compile time (a second, earlier RED for the same mutant); the fixed mapping
/// (`__crm$`) compiles.
#[test]
fn the_sink_refuses_a_user_crm_binding_under_the_mutant() {
    let src = "def __crm(a, b):\n    return 'u'\nprint(__crm(1, 2))\n";
    let module = pyths_parser::parse(src).unwrap();
    let _ = crate::codegen(&module);
    crate::test_faults::set_thread(Some(FAULT_RESERVED_IN_USER_NS));
    let msg = crate::codegen_certified(&module, &Default::default())
        .errors
        .join("\n");
    crate::test_faults::set_thread(None);
    assert!(
        msg.contains("calls `__crm` with a name that is not a string literal"),
        "{msg}"
    );
}

// ───────────────────────────── 1 + 2: SPOTs and the mutant ─────────────────────────────

#[test]
fn every_reserved_spot_is_cpython_exact_through_the_inline_path() {
    let mut red = Vec::new();
    let mut families: BTreeSet<String> = BTreeSet::new();
    for c in cases().iter().filter(|c| c.run_arm) {
        for n in &c.names {
            families.insert(family_of(n).to_string());
            assert!(
                is_compiler_reserved(n),
                "case {}: `{n}` is not in the reserved set -- the SPOT binds a non-helper",
                c.id
            );
        }
        match run_inline(&c.src, &format!("jsrt_{}", c.id)) {
            Ok(out) if out == c.expected => {}
            Ok(out) => red.push(format!(
                "{}: expected {:?}, got {:?}",
                c.id, c.expected, out
            )),
            Err(e) => red.push(format!("{}: {e}", c.id)),
        }
    }
    assert!(red.is_empty(), "SPOTs RED:\n  {}", red.join("\n  "));
    // every family of the reserved set has a SPOT that binds one of its names
    let want: BTreeSet<String> = compiler_reserved_names()
        .iter()
        .map(|n| family_of(n).to_string())
        .collect();
    let missing: Vec<_> = want.difference(&families).collect();
    assert!(
        missing.is_empty(),
        "reserved-name families without a SPOT: {missing:?}"
    );
}

/// The prefix family of a reserved name (the sampling key of the SPOT corpus).
fn family_of(n: &str) -> &'static str {
    if n == "__UNBOUND" {
        "__UNBOUND"
    } else if n == "__reqNum" {
        "__reqNum"
    } else if n.starts_with("__py") {
        "__py"
    } else if n.starts_with("py") {
        "py"
    } else if n.starts_with("Py") {
        "Py"
    } else {
        "inline"
    }
}

#[test]
fn the_pre_fix_mapping_mutant_turns_each_reachable_spot_red() {
    let mut vacuous = Vec::new();
    let mut n = 0;
    for c in cases().iter().filter(|c| c.run_arm && c.reachable) {
        n += 1;
        let r = with_mutant(|| run_inline(&c.src, &format!("jsrt_m_{}", c.id)));
        if matches!(&r, Ok(out) if *out == c.expected) {
            vacuous.push(c.id.clone());
        }
    }
    assert!(n >= 20, "only {n} reachable run-arm cases");
    assert!(
        vacuous.is_empty(),
        "reachable SPOTs that stay GREEN under the pre-fix mapping (vacuous): {vacuous:?}"
    );
    // and the mutant is the OLD mapping, nothing else: a non-colliding program is unchanged
    let r = with_mutant(|| {
        run_inline(
            "def g(xs):\n    return len(xs)\nprint(g([1, 2]))\n",
            "jsrt_m_probe",
        )
    });
    assert_eq!(r.as_deref(), Ok("2\n"));
    with_mutant(|| {
        assert_eq!(sanitize_ident("pyLen"), "pyLen");
        assert_eq!(sanitize_ident("default"), "default$");
    });
    assert_eq!(sanitize_ident("pyLen"), "pyLen$");
}

// ───────────────────────────── 3: derivation ─────────────────────────────

fn python_builtin(n: &str) -> bool {
    crate::emit::is_python_builtin_name(n)
        || crate::emit::builtin_exception_names()
            .iter()
            .any(|e| e == n)
}

#[test]
fn the_reserved_set_is_the_manifest_plus_the_inline_prelude_minus_python_builtins() {
    for n in crate::emit::EMITTABLE_RUNTIME_SYMBOLS {
        assert!(
            is_compiler_reserved(n) != python_builtin(n),
            "manifest symbol `{n}`: reserved={} python_builtin={} (exactly one must hold)",
            is_compiler_reserved(n),
            python_builtin(n)
        );
    }
    for n in inline_runtime_top_level_names() {
        assert!(
            is_compiler_reserved(n) || python_builtin(n) || !is_python_identifier(n),
            "inline top-level `{n}` is neither reserved nor a Python builtin"
        );
    }
    for n in compiler_reserved_names() {
        assert!(
            is_python_identifier(n),
            "reserved `{n}` is not user-spellable"
        );
        assert!(!n.contains('$'));
        assert!(
            !is_js_reserved_word(n),
            "`{n}` is both JS-reserved and a helper"
        );
        assert!(
            crate::emit::EMITTABLE_RUNTIME_SYMBOLS.contains(n)
                || inline_runtime_top_level_names().iter().any(|i| i == n),
            "reserved `{n}` comes from neither source"
        );
    }
    for n in [
        "pyLen",
        "pyPrint",
        "__pyF",
        "PyDict",
        "PySet",
        "PyObject",
        "__UNBOUND",
        "__reqNum",
    ] {
        assert!(is_compiler_reserved(n), "`{n}` must be reserved");
        assert_eq!(sanitize_ident(n), format!("{n}$"));
    }
    for n in [
        "ValueError",
        "Exception",
        "BaseException",
        "KeyError",
        "len",
        "print",
        "foo",
        "abs$l0",
        "default$",
    ] {
        assert!(!is_compiler_reserved(n), "`{n}` must NOT be reserved");
    }
    assert_eq!(sanitize_ident("default"), "default$");
    assert_eq!(sanitize_ident("foo"), "foo");
    assert_eq!(sanitize_ident("ValueError"), "ValueError");
    // the inline-only arm is non-empty (the inline prelude declares helpers the manifest does not)
    let inline_only: Vec<&&str> = compiler_reserved_names()
        .iter()
        .filter(|n| !crate::emit::EMITTABLE_RUNTIME_SYMBOLS.contains(n))
        .collect();
    assert!(
        inline_only.len() >= 10,
        "inline-only helpers: {inline_only:?}"
    );
    assert!(
        inline_only.iter().any(|n| **n == "__seqLt"),
        "{inline_only:?}"
    );
}

/// Resolve a CPython oracle (PYTHS_ORACLE_PYTHON, then `py -3.14` / python3 / python). Missing
/// oracle = FAIL: the CPython leg is the point of this control.
fn oracle() -> (String, Vec<String>) {
    let runs = |bin: &str, args: &[String]| {
        Command::new(bin)
            .args(args)
            .arg("-c")
            .arg("import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 10) else 1)")
            .output()
            .map(|o| o.status.success())
            .unwrap_or(false)
    };
    if let Ok(spec) = std::env::var("PYTHS_ORACLE_PYTHON") {
        let mut parts = spec.split_whitespace().map(String::from);
        let bin = parts.next().expect("PYTHS_ORACLE_PYTHON set but empty");
        let args: Vec<String> = parts.collect();
        assert!(
            runs(&bin, &args),
            "PYTHS_ORACLE_PYTHON={spec:?} does not run"
        );
        return (bin, args);
    }
    let candidates: [(&str, &[&str]); 3] = [("py", &["-3.14"]), ("python3", &[]), ("python", &[])];
    for (bin, pre) in candidates {
        let args: Vec<String> = pre.iter().map(|s| s.to_string()).collect();
        if runs(bin, &args) {
            return (bin.to_string(), args);
        }
    }
    panic!("no CPython oracle (PYTHS_ORACLE_PYTHON / py -3.14 / python3 / python); a skipped oracle is not a pass");
}

#[test]
fn cpython_builtins_are_never_reserved_and_manifest_builtins_are_excluded() {
    let (bin, args) = oracle();
    let out = Command::new(&bin)
        .args(&args)
        .arg("-c")
        .arg("import builtins, keyword; print(' '.join(sorted(set(dir(builtins)) | set(keyword.kwlist))))")
        .output()
        .expect("oracle runs");
    assert!(out.status.success());
    let builtins: BTreeSet<String> = String::from_utf8_lossy(&out.stdout)
        .split_whitespace()
        .map(String::from)
        .collect();
    assert!(builtins.contains("ValueError") && builtins.contains("len"));
    let clash: Vec<&&str> = compiler_reserved_names()
        .iter()
        .filter(|n| builtins.contains(**n))
        .collect();
    assert!(
        clash.is_empty(),
        "reserved names that are CPython builtins: {clash:?}"
    );
    for n in crate::emit::EMITTABLE_RUNTIME_SYMBOLS {
        if builtins.contains(*n) {
            assert!(
                !is_compiler_reserved(n),
                "`{n}` is a CPython builtin yet reserved"
            );
        } else {
            assert!(
                is_compiler_reserved(n),
                "`{n}` is not a CPython builtin yet unreserved"
            );
        }
    }
}

// ───────────────────────────── 4: the committed table ─────────────────────────────

/// The lines that differ between the committed table and the derived one (set + order).
fn table_diff(committed: &str, derived: &str) -> Vec<String> {
    let strip = |s: &str| -> Vec<String> {
        s.lines()
            .map(|l| l.trim_end_matches('\r'))
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
            .map(String::from)
            .collect()
    };
    let (c, d) = (strip(committed), strip(derived));
    let mut out = Vec::new();
    let cs: BTreeSet<&String> = c.iter().collect();
    let ds: BTreeSet<&String> = d.iter().collect();
    for n in ds.difference(&cs) {
        out.push(format!("+ {n} (derived, not committed)"));
    }
    for n in cs.difference(&ds) {
        out.push(format!("- {n} (committed, no longer derived)"));
    }
    if out.is_empty() && c != d {
        out.push("order differs (the table is sorted)".to_string());
    }
    out
}

#[test]
fn reserved_names_table_is_in_sync() {
    let path = repo_root().join(TABLE_REL);
    let derived = reserved_names_table();
    if std::env::var("PYTHS_REGEN_RESERVED_NAMES")
        .map(|v| v == "1")
        .unwrap_or(false)
    {
        std::fs::write(&path, &derived).expect("write the table");
        eprintln!("regenerated {}", path.display());
    }
    let committed = std::fs::read_to_string(&path).unwrap_or_else(|e| {
        panic!(
            "{} unreadable ({e}); PYTHS_REGEN_RESERVED_NAMES=1 writes it",
            path.display()
        )
    });
    let diff = table_diff(&committed, &derived);
    assert!(
        diff.is_empty(),
        "{TABLE_REL} is out of sync with reserved::compiler_reserved_names (PYTHS_REGEN_RESERVED_NAMES=1 \
         cargo test -p pyths_codegen_js reserved_names_table_is_in_sync -- then regenerate \
         ReservedData.lean with verification/gen-reserved-data.py):\n  {}",
        diff.join("\n  ")
    );
    assert!(derived.lines().filter(|l| !l.starts_with('#')).count() >= 300);
}

#[test]
fn the_table_comparison_is_red_on_a_dropped_added_or_reordered_name() {
    let derived = reserved_names_table();
    assert!(table_diff(&derived, &derived).is_empty());
    let dropped = derived.replacen("pyLen\n", "", 1);
    assert_eq!(
        table_diff(&dropped, &derived),
        vec!["+ pyLen (derived, not committed)".to_string()]
    );
    let added = format!("{derived}pyZzz\n");
    assert_eq!(
        table_diff(&added, &derived),
        vec!["- pyZzz (committed, no longer derived)".to_string()]
    );
    let mut lines: Vec<&str> = derived.lines().collect();
    let k = lines.len() - 1;
    lines.swap(k, k - 1);
    let reordered = lines.join("\n") + "\n";
    assert_eq!(
        table_diff(&reordered, &derived),
        vec!["order differs (the table is sorted)".to_string()]
    );
}

/// relfix2 (M1b): the committed SPOT corpus is DERIVED data. Its `inline` case binds every inline-only helper
/// (the reserved set minus the runtime-import manifest, as gen_jsrt_spots.py derives it from the table), so a
/// reserved name added to the inline prelude without a re-run of the generator silently drops out of the SPOT
/// sweep (W1 r11: 11 names). This binds the case to the compiler in every `cargo test`, oracle-free; the full
/// byte comparison (every `expected` from CPython) is `gen_jsrt_spots.py --check`.
fn inline_case_drift(case_names: &[String], derived: &[&str]) -> Vec<String> {
    let have: BTreeSet<&str> = case_names.iter().map(String::as_str).collect();
    let want: BTreeSet<&str> = derived.iter().copied().collect();
    let mut out: Vec<String> = want
        .difference(&have)
        .map(|n| format!("+ {n} (derived, not in cases.json)"))
        .collect();
    out.extend(
        have.difference(&want)
            .map(|n| format!("- {n} (in cases.json, no longer derived)")),
    );
    if out.is_empty()
        && case_names
            .iter()
            .map(String::as_str)
            .ne(derived.iter().copied())
    {
        out.push("order differs (the generator writes the table order)".to_string());
    }
    out
}

fn inline_only_derived() -> Vec<&'static str> {
    compiler_reserved_names()
        .iter()
        .copied()
        .filter(|n| !crate::emit::EMITTABLE_RUNTIME_SYMBOLS.contains(n))
        .collect()
}

#[test]
fn the_committed_inline_spot_binds_every_inline_only_helper() {
    let inline: Vec<Case> = cases()
        .into_iter()
        .filter(|c| c.id.starts_with("inline_"))
        .collect();
    assert_eq!(
        inline.len(),
        1,
        "cases.json must hold exactly one `inline` case"
    );
    let drift = inline_case_drift(&inline[0].names, &inline_only_derived());
    assert!(
        drift.is_empty(),
        "tests/differential/jsrt/cases.json is stale against the reserved set (re-run \
         `py -3.14 tests/differential/jsrt/gen_jsrt_spots.py`):\n  {}",
        drift.join("\n  ")
    );
}

#[test]
fn the_inline_spot_binding_is_red_on_a_dropped_added_or_reordered_name() {
    let derived = inline_only_derived();
    let as_case = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<_>>();
    assert!(inline_case_drift(&as_case(&derived), &derived).is_empty());
    let dropped = as_case(&derived[1..]);
    assert_eq!(
        inline_case_drift(&dropped, &derived),
        vec![format!("+ {} (derived, not in cases.json)", derived[0])]
    );
    let mut added = as_case(&derived);
    added.push("__pyZzzRelfix2".to_string());
    assert_eq!(
        inline_case_drift(&added, &derived),
        vec!["- __pyZzzRelfix2 (in cases.json, no longer derived)".to_string()]
    );
    let mut reordered = as_case(&derived);
    reordered.swap(0, 1);
    assert_eq!(
        inline_case_drift(&reordered, &derived),
        vec!["order differs (the generator writes the table order)".to_string()]
    );
}

// ───────────────────────────── 5: the inline scanner ─────────────────────────────

/// An INDEPENDENT top-level declaration scanner: tracks brace depth outside strings / template
/// literals / comments / regex literals, and reports a declaration keyword at depth 0. A `/` opens a
/// regex literal after a punctuator or after a keyword that takes an expression (`return /re/`,
/// `typeof /re/`, `case /re/:` -- `last_word`); after an identifier, a number or `)` / `]` it divides.
fn brace_depth_top_level_names(text: &str) -> BTreeSet<String> {
    const EXPR_KEYWORDS: &[&str] = &[
        "return",
        "typeof",
        "case",
        "in",
        "of",
        "delete",
        "void",
        "throw",
        "new",
        "instanceof",
        "do",
        "else",
        "yield",
        "await",
    ];
    let b = text.as_bytes();
    let mut out = BTreeSet::new();
    let (mut i, mut depth) = (0usize, 0i32);
    let mut last_sig: u8 = b';'; // the last significant byte (regex-vs-division heuristic); `x` = a word
    let mut last_word = String::new();
    let mut at_stmt_start = true;
    // #661 r8: inside a depth-0 `const` / `let` / `var` statement, every depth-0 `,` starts the next
    // declarator (`const A = 1, B = 2;` binds `B` too); a depth-0 `;` ends the statement
    let mut in_decl = false;
    while i < b.len() {
        let c = b[i];
        if c == b'/' && i + 1 < b.len() && b[i + 1] == b'/' {
            while i < b.len() && b[i] != b'\n' {
                i += 1;
            }
            continue;
        }
        if c == b'/' && i + 1 < b.len() && b[i + 1] == b'*' {
            i += 2;
            while i + 1 < b.len() && !(b[i] == b'*' && b[i + 1] == b'/') {
                i += 1;
            }
            i += 2;
            continue;
        }
        if c == b'"' || c == b'\'' || c == b'`' {
            let q = c;
            i += 1;
            while i < b.len() && b[i] != q {
                if b[i] == b'\\' {
                    i += 1;
                }
                i += 1;
            }
            i += 1;
            last_sig = b'x';
            last_word.clear();
            at_stmt_start = false;
            continue;
        }
        let after_punct = matches!(
            last_sig,
            b'(' | b','
                | b'='
                | b':'
                | b'['
                | b'!'
                | b'&'
                | b'|'
                | b'?'
                | b'{'
                | b'}'
                | b';'
                | b'+'
                | b'-'
                | b'*'
                | b'%'
                | b'<'
                | b'>'
                | b'~'
                | b'^'
        );
        if c == b'/'
            && (after_punct || (last_sig == b'x' && EXPR_KEYWORDS.contains(&last_word.as_str())))
        {
            // a regex literal
            i += 1;
            let mut in_class = false;
            while i < b.len() && (b[i] != b'/' || in_class) && b[i] != b'\n' {
                if b[i] == b'\\' {
                    i += 1;
                } else if b[i] == b'[' {
                    in_class = true;
                } else if b[i] == b']' {
                    in_class = false;
                }
                i += 1;
            }
            i += 1;
            last_sig = b'x';
            last_word.clear();
            at_stmt_start = false;
            continue;
        }
        if c.is_ascii_alphabetic() || c == b'_' || c == b'$' {
            // a word, at any depth (the keyword-before-regex rule needs the last one)
            let start = i;
            while i < b.len() && (b[i].is_ascii_alphanumeric() || b[i] == b'_' || b[i] == b'$') {
                i += 1;
            }
            let word = &text[start..i];
            if depth == 0 && at_stmt_start {
                let rest = &text[i..];
                let decl = match word {
                    "async" => rest
                        .trim_start()
                        .strip_prefix("function")
                        .map(|r| r.trim_start_matches('*')),
                    "function" => Some(rest.trim_start_matches('*')),
                    "class" | "const" | "let" | "var" => Some(rest),
                    _ => None,
                };
                in_decl = matches!(word, "const" | "let" | "var");
                if let Some(r) = decl {
                    let r = r.trim_start();
                    let name: String = r
                        .chars()
                        .take_while(|c| c.is_ascii_alphanumeric() || *c == '_' || *c == '$')
                        .collect();
                    if !name.is_empty() {
                        out.insert(name);
                    }
                }
            }
            last_word = word.to_string();
            at_stmt_start = false;
            last_sig = b'x';
            continue;
        }
        if c == b'{' || c == b'(' || c == b'[' {
            depth += 1;
        } else if c == b'}' || c == b')' || c == b']' {
            depth -= 1;
        }
        if depth == 0 && c == b';' {
            in_decl = false;
        }
        if depth == 0 && c == b',' && in_decl {
            let r = text[i + 1..].trim_start();
            let name: String = r
                .chars()
                .take_while(|c| c.is_ascii_alphanumeric() || *c == '_' || *c == '$')
                .collect();
            if !name.is_empty() {
                out.insert(name);
            }
        }
        if !c.is_ascii_whitespace() {
            last_sig = c;
            last_word.clear();
            at_stmt_start = matches!(c, b';' | b'{' | b'}');
        } else if c == b'\n' && matches!(last_sig, b';' | b'{' | b'}') {
            at_stmt_start = true;
        }
        i += 1;
    }
    out
}

#[test]
fn the_column0_scanner_agrees_with_an_independent_brace_depth_scanner_and_with_node() {
    let text = crate::emit::inline_runtime_for_test(crate::emit::EMITTABLE_RUNTIME_SYMBOLS);
    let col0: BTreeSet<String> = inline_runtime_top_level_names().iter().cloned().collect();
    let deep = brace_depth_top_level_names(&text);
    let only_col0: Vec<_> = col0.difference(&deep).collect();
    let only_deep: Vec<_> = deep.difference(&col0).collect();
    if !(only_col0.is_empty() && only_deep.is_empty()) {
        let dump = repo_root()
            .join("target")
            .join("tmp")
            .join("jsrt_inline_prelude.js");
        let _ = std::fs::create_dir_all(dump.parent().unwrap());
        let _ = std::fs::write(&dump, &text);
        panic!(
            "scanner disagreement (prelude dumped to {}) -- column-0 only: {only_col0:?}; brace-depth only: {only_deep:?}",
            dump.display()
        );
    }
    assert!(col0.len() >= 200, "{}", col0.len());
    // node: every scanned name is a module binding of the prelude (no false positives). The probe's
    // direct `eval(n)` is a test-only check over OUR scanner's identifier output (`[A-Za-z0-9_$]+`,
    // asserted above) run on the compiler's own prelude text -- no external input reaches it.
    let names: Vec<String> = col0.iter().map(|n| format!("\"{n}\"")).collect();
    let probe = format!(
        "\nconst $jsrt_missing = [{}].filter((n) => {{ try {{ return typeof eval(n) === \"undefined\"; }} catch (e) {{ return true; }} }});\n\
         if ($jsrt_missing.length) {{ console.error(\"not module bindings: \" + $jsrt_missing.join(\" \")); process.exit(1); }}\nconsole.log(\"ok\");\n",
        names.join(",")
    );
    let dir = std::env::temp_dir().join(format!("pyths_jsrt_scan_{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let p = dir.join("m.mjs");
    std::fs::write(&p, rewire(&text) + &probe).unwrap();
    let r = Command::new("node")
        .arg(&p)
        .output()
        .expect("node must be on PATH");
    let _ = std::fs::remove_dir_all(&dir);
    assert!(
        r.status.success(),
        "node: {}\n{}",
        String::from_utf8_lossy(&r.stdout),
        String::from_utf8_lossy(&r.stderr)
    );
}

#[test]
fn the_scanner_finds_a_planted_declaration_and_ignores_a_nested_one() {
    let planted = "function __plantedTop(x) {\n    function __plantedNested(y) { return y; }\n    const __nestedConst = 1;\n    return x;\n}\nconst __plantedConst = (a) => a;\nclass __PlantedClass {}\nasync function __plantedAsync() {}\nfunction* __plantedGen() {}\n";
    let col0: BTreeSet<String> = planted
        .lines()
        .filter_map(|l| top_level_declared_name(l).map(String::from))
        .collect();
    let deep = brace_depth_top_level_names(planted);
    let want: BTreeSet<String> = [
        "__plantedTop",
        "__plantedConst",
        "__PlantedClass",
        "__plantedAsync",
        "__plantedGen",
    ]
    .iter()
    .map(|s| s.to_string())
    .collect();
    assert_eq!(col0, want);
    assert_eq!(deep, want);
    assert_eq!(top_level_declared_name("    function nested() {}"), None);
    assert_eq!(top_level_declared_name("functionX = 1;"), None);
    assert_eq!(top_level_declared_name("return x;"), None);
}

// ───────────────────────────── 6: property positions + .d.ts ─────────────────────────────

#[test]
fn property_positions_are_not_mangled_and_the_dts_declares_the_sanitized_export() {
    let src = "class C:\n    pyLen = 3\n    def PyDict(self):\n        return 7\nc = C()\nprint(c.PyDict(), c.pyLen, C.pyLen)\nd = {'pyLen': 1}\nprint(d['pyLen'])\ndef kw(**k):\n    return k['pyLen']\nprint(kw(pyLen=5))\nobj = C()\nobj.pyLen = 9\nprint(obj.pyLen)\n";
    let module = pyths_parser::parse(src).unwrap();
    let js = crate::codegen_inline(&module);
    let body = js.rsplit("class C").next().unwrap();
    assert!(
        body.contains(".PyDict(") || body.contains("\"PyDict\""),
        "{body}"
    );
    assert!(
        !body.contains("PyDict$"),
        "a property position was mangled: {body}"
    );
    assert!(
        body.contains(".pyLen") || body.contains("\"pyLen\""),
        "{body}"
    );
    assert!(
        !body.contains("pyLen$"),
        "a property position was mangled: {body}"
    );
    assert_eq!(
        run_inline(src, "jsrt_props").as_deref(),
        Ok("7 3 3\n1\n5\n9\n")
    );

    // .d.ts (r2): exports + `extends` references under the MODULE-INTERFACE name (`export_name`:
    // the Python name; a JS reserved word keeps `default$`); method names verbatim
    let dsrc = "def pyLen(x: int) -> int:\n    return x\nclass PyDict:\n    def pyLen(self) -> int:\n        return 1\nclass Sub(PyDict):\n    pass\ndef default(a: int) -> int:\n    return a\nPyObject: int = 3\n";
    let dmod = pyths_parser::parse(dsrc).unwrap();
    let dts = crate::dts::DtsGenerator::new().generate(&dmod);
    assert!(
        dts.contains("export declare function pyLen(x: number): number;"),
        "{dts}"
    );
    assert!(dts.contains("export declare class PyDict {"), "{dts}");
    assert!(
        dts.contains("export declare class Sub extends PyDict {"),
        "{dts}"
    );
    assert!(
        dts.contains("export declare function default$(a: number): number;"),
        "{dts}"
    );
    assert!(
        dts.contains("export declare const PyObject: number;"),
        "{dts}"
    );
    assert!(
        dts.contains("    pyLen(): number;"),
        "method name mangled: {dts}"
    );
    assert!(
        !dts.contains("pyLen$") && !dts.contains("PyDict$"),
        "the LOCAL image leaked into the .d.ts: {dts}"
    );
    // and the JS publishes the SAME interface: the declaration is local (`function pyLen$`, no
    // `export`), ONE `export { local as public }` list publishes the Python names, and a JS
    // reserved word is exported in place under its #439 spelling
    let js2 = crate::codegen(&dmod);
    assert!(js2.contains("\nfunction pyLen$(x)"), "{js2}");
    assert!(
        !js2.contains("export function pyLen$"),
        "the local image leaked onto the interface: {js2}"
    );
    // n623: a class is built under its construction identifier and stored once as a local `let`
    assert!(js2.contains("\nlet PyDict$ = $cls_"), "{js2}");
    assert!(js2.contains("export function default$(a)"), "{js2}");
    for pair in [
        "pyLen$ as pyLen",
        "PyDict$ as PyDict",
        "PyObject$ as PyObject",
    ] {
        assert!(
            js2.contains(pair),
            "missing `{pair}` in the export list: {js2}"
        );
    }
    assert_eq!(js2.matches("export {").count(), 1, "ONE export list: {js2}");
    // paired control: under the pre-fix mapping the interface rule has nothing to rename -- the
    // declarations are exported in place and no list is emitted (the two authorities move together)
    with_mutant(|| {
        let m = crate::codegen(&dmod);
        assert!(m.contains("export function pyLen(x)"), "{m}");
        assert!(!m.contains("export {"), "{m}");
    });

    // a compiled IMPORTER requests the VERBATIM Python name from EVERY source -- a bare sibling, a
    // relative sibling, an external package -- and binds it locally sanitized (`pyLen as pyLen$`);
    // `default` is the ESM default export on every side (#439)
    let imp = pyths_parser::parse(
        "from helper import pyLen, PyDict, default, plain\nfrom .helper2 import pyLen as L2, default as d2\nfrom at_acme.lib import pyLen as ext\nprint(pyLen(1), PyDict, default, plain, L2, d2, ext)\n",
    )
    .unwrap();
    let js3 = crate::codegen(&imp);
    assert!(
        js3.contains("import { pyLen as pyLen$, PyDict as PyDict$, default as default$, plain } from \"helper\""),
        "{js3}"
    );
    assert!(
        js3.contains("import { pyLen as L2, default as d2 } from \"./helper2\""),
        "{js3}"
    );
    assert!(
        js3.contains("import { pyLen as ext } from"),
        "external export verbatim: {js3}"
    );
    // no specifier REQUESTS a sanitized name (`{ pyLen$`, `pyLen$ as`, `default$ as`): the escape is
    // only ever the LOCAL half of a specifier
    // (#588: the module also PUBLISHES its import binders -- `export { pyLen$ as pyLen, ... }`, the
    // escape again only the local half -- so the request check reads the `import` lines alone)
    let requests: String = js3
        .lines()
        .filter(|l| l.starts_with("import "))
        .collect::<Vec<_>>()
        .join("\n");
    assert!(
        !requests.contains("{ pyLen$")
            && !requests.contains("pyLen$ as")
            && !requests.contains("default$ as"),
        "a sanitized name was REQUESTED: {js3}"
    );
    assert!(
        js3.contains("export { pyLen$ as pyLen, PyDict$ as PyDict"),
        "#588: the import binders are published under their Python names: {js3}"
    );

    // B3 (r2): @component props -- key = Python name, binding = sanitized, rest spread sanitized
    let comp = pyths_parser::parse(
        "@component\ndef C(pyLen, xs, **pyStr):\n    return pyLen + len(xs) + len(pyStr)\n",
    )
    .unwrap();
    let js4 = crate::codegen(&comp);
    assert!(
        js4.contains("function C({pyLen: pyLen$, xs, ...pyStr$} = {})"),
        "{js4}"
    );

    // B2 (r2): a helper-named WASM-routed def imports the glue's `__pyx$<export_name>` entry under
    // its local name and re-publishes it under the Python name through the same list form
    let wm = pyths_parser::parse(
        "def pyMax(n: int) -> int:\n    return n\nprint(pyMax(1), max(1, 2))\n",
    )
    .unwrap();
    let js5 = crate::codegen_with_wasm_bridge(
        &wm,
        &["pyMax".to_string()],
        "./m.glue.js",
        &std::collections::HashMap::new(),
    );
    assert!(
        js5.contains("import { __pyx$pyMax as pyMax$ } from \"./m.glue.js\""),
        "{js5}"
    );
    assert!(js5.contains("export { pyMax$ as pyMax };"), "{js5}");
    assert!(!js5.contains("__pyx$pyMax$"), "{js5}");
}

// ───────────────────────────── 7: every inline-only helper ─────────────────────────────

#[test]
fn a_module_binding_every_inline_only_helper_runs_exactly_with_the_full_prelude() {
    let full = crate::emit::inline_runtime_for_test(crate::emit::EMITTABLE_RUNTIME_SYMBOLS);
    let inline_only: Vec<&&str> = compiler_reserved_names()
        .iter()
        .filter(|n| !crate::emit::EMITTABLE_RUNTIME_SYMBOLS.contains(n))
        .collect();
    assert!(inline_only.len() >= 10);
    let mut src = String::new();
    let mut expected = String::new();
    for n in &inline_only {
        src.push_str(&format!("def {n}(a, b):\n    return 'u:{n}'\n"));
    }
    for n in &inline_only {
        src.push_str(&format!("print({n}(1, 2))\n"));
        expected.push_str(&format!("u:{n}\n"));
    }
    let module = pyths_parser::parse(&src).unwrap();
    // the shipped package body with the FULL prelude in place of its imports: every helper present
    let splice = |js: &str| -> String {
        let body: String = js
            .lines()
            .filter(|l| !(l.starts_with("import ") && l.contains("pyths-runtime")))
            .map(|l| format!("{l}\n"))
            .collect();
        format!("{full}\n{body}")
    };
    let run = |text: &str, tag: &str| -> Result<String, String> {
        let dir =
            std::env::temp_dir().join(format!("pyths_jsrt_full_{}_{tag}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let p = dir.join("m.mjs");
        std::fs::write(&p, rewire(text)).unwrap();
        let r = Command::new("node")
            .arg(&p)
            .output()
            .expect("node must be on PATH");
        let _ = std::fs::remove_dir_all(&dir);
        if r.status.success() {
            Ok(String::from_utf8_lossy(&r.stdout).replace("\r\n", "\n"))
        } else {
            Err(String::from_utf8_lossy(&r.stderr)
                .lines()
                .take(3)
                .collect::<Vec<_>>()
                .join(" | "))
        }
    };
    let js = crate::codegen(&module);
    assert_eq!(run(&splice(&js), "fixed").as_deref(), Ok(expected.as_str()));
    // the mutant: the user's `function __seqLt` redeclares the prelude's -- loud
    let js_m = with_mutant(|| crate::codegen(&module));
    let r = run(&splice(&js_m), "mutant");
    assert!(
        r.is_err(),
        "the pre-fix mapping must redeclare a prelude helper: {r:?}"
    );
}

// ───────────── 8 (#661 r8 / #667): the reserved set is COMPLETE, checked by node itself ─────────────

/// The user-spellable names in `bindings` that are not reserved: a Python identifier, not a JS
/// reserved word (always escaped), not a Python builtin (never reserved by design), and not in
/// `reserved`. The check both halves of the completeness guard share; a plant passes a set with
/// one name dropped.
fn unreserved_of(bindings: &BTreeSet<String>, reserved: &BTreeSet<String>) -> Vec<String> {
    bindings
        .iter()
        .filter(|n| is_python_identifier(n) && !is_js_reserved_word(n) && !python_builtin(n))
        .filter(|n| !reserved.contains(*n))
        .cloned()
        .collect()
}

/// node's own view of the module scope of the FULL inline prelude: every identifier token of the
/// text that resolves, at the end of the module, to a binding that is not the global of that name.
/// This is the JS engine's answer, independent of both scanners (a grouped `const A = 1, B = 2`
/// binds `B` whatever a scanner reads).
fn node_module_bindings(text: &str) -> BTreeSet<String> {
    let mut toks: BTreeSet<&str> = BTreeSet::new();
    let b = text.as_bytes();
    let mut i = 0;
    while i < b.len() {
        if b[i].is_ascii_alphabetic() || b[i] == b'_' || b[i] == b'$' {
            let s = i;
            while i < b.len() && (b[i].is_ascii_alphanumeric() || b[i] == b'_' || b[i] == b'$') {
                i += 1;
            }
            toks.insert(&text[s..i]);
        } else {
            i += 1;
        }
    }
    let list: Vec<String> = toks.iter().map(|t| format!("\"{t}\"")).collect();
    // the probe's own names (`$jsrt8...`) are not tokens of the prelude, so they are never candidates;
    // a direct `eval(n)` sees the module scope (test-only, over the compiler's own prelude text)
    let probe = format!(
        "\nconst $jsrt8c = [{}];\nconst $jsrt8o = [];\nfor (const $jsrt8n of $jsrt8c) {{ let $jsrt8v; try {{ $jsrt8v = eval($jsrt8n); }} catch (e) {{ continue; }} if (!($jsrt8n in globalThis) || !Object.is($jsrt8v, globalThis[$jsrt8n])) $jsrt8o.push($jsrt8n); }}\nconsole.log(JSON.stringify($jsrt8o));\n",
        list.join(",")
    );
    let dir = std::env::temp_dir().join(format!("pyths_jsrt8_{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let p = dir.join("m.mjs");
    std::fs::write(&p, rewire(text) + &probe).unwrap();
    let r = Command::new("node")
        .arg(&p)
        .output()
        .expect("node must be on PATH");
    let _ = std::fs::remove_dir_all(&dir);
    assert!(
        r.status.success(),
        "node: {}",
        String::from_utf8_lossy(&r.stderr)
    );
    let out = String::from_utf8_lossy(&r.stdout);
    let line = out.lines().last().unwrap_or("[]");
    line.trim_matches(|c| c == '[' || c == ']')
        .split(',')
        .map(|s| s.trim().trim_matches('"').to_string())
        .filter(|s| !s.is_empty())
        .collect()
}

#[test]
fn every_module_binding_of_the_inline_runtime_is_reserved() {
    let text = crate::emit::inline_runtime_for_test(crate::emit::EMITTABLE_RUNTIME_SYMBOLS);
    let bindings = node_module_bindings(&text);
    assert!(
        bindings.len() >= 500,
        "node saw only {} bindings",
        bindings.len()
    );
    let reserved: BTreeSet<String> = compiler_reserved_names()
        .iter()
        .map(|s| s.to_string())
        .collect();
    let missing = unreserved_of(&bindings, &reserved);
    assert!(
        missing.is_empty(),
        "module bindings of the inline runtime that a user can spell but are not reserved: {missing:?}"
    );
    // the grouped-declarator witnesses (Codex r7): the SECOND declarator of a `const A, B` is bound
    for n in [
        "__SUM_LONG_LIM",
        "__SUM_LONG_MAX_N",
        "__SUM_SSIZE_MAX",
        "__PY_DICT_MISS",
        "__cTwoM400",
    ] {
        assert!(bindings.contains(n), "node does not see `{n}`");
        assert!(is_compiler_reserved(n), "`{n}` is not reserved");
    }
    // PAIRED CONTROL: the same check over the reserved set with one grouped second declarator dropped
    let mut planted = reserved.clone();
    planted.remove("__SUM_LONG_LIM");
    assert_eq!(
        unreserved_of(&bindings, &planted),
        vec!["__SUM_LONG_LIM".to_string()],
        "control vacuous"
    );
}

// #661 r10: the emitter-import completeness guard is `emit::check_runtime_imports`, the allow-list check at the
// import set's one exit, in every build (r8's literal scan here, and r9's static census, are retired).

#[test]
fn the_declarator_scanner_reads_every_declarator_and_pattern() {
    let text = "const A = 1, B = (x) => { const inner = 2, other = 3; return x, inner; }, C = `t${\"}\"}`;\n\
let D = /,;/g, E = [1, 2,\n    3], F;\n\
var { g, h: H, i = 1, ...J } = o, [K, , L = 2, ...M] = xs;\n\
const N = a\n    ? b\n    : c\nfunction fun() { const nope = 1; }\nclass Klass {}\nconst Q = 'a,b', R = \"c;d\"; // , S = 1\n\
const T = 1 /* , U = 2 */, V = 2;\n";
    let got: BTreeSet<String> = top_level_declared_names(text).into_iter().collect();
    let want: BTreeSet<String> = [
        "A", "B", "C", "D", "E", "F", "g", "H", "i", "J", "K", "L", "M", "N", "fun", "Klass", "Q",
        "R", "T", "V",
    ]
    .iter()
    .map(|s| s.to_string())
    .collect();
    assert_eq!(got, want);
    // the first-declarator reading (the pre-fix scanner) misses the grouped ones: the control
    let first: BTreeSet<String> = text
        .lines()
        .filter_map(|l| top_level_declared_name(l).map(String::from))
        .collect();
    assert!(
        !first.contains("B") && !first.contains("V"),
        "control vacuous: {first:?}"
    );
}

// ───────────── 9 (#730): the JS globals the inline runtime reads, checked by node itself ─────────────

const INLINE_GLOBALS_REL: &str = "crates/pyths_codegen_js/src/inline_runtime_globals.txt";

/// node's own view: every identifier token of `text` (a byte scan, so a superset of its references) that a
/// user can spell and that, at the end of the module, resolves to `globalThis[n]`.
fn node_global_tokens(text: &str) -> BTreeSet<String> {
    let mut toks: BTreeSet<&str> = BTreeSet::new();
    let b = text.as_bytes();
    let mut i = 0;
    while i < b.len() {
        if b[i].is_ascii_alphabetic() || b[i] == b'_' || b[i] == b'$' {
            let s = i;
            while i < b.len() && (b[i].is_ascii_alphanumeric() || b[i] == b'_' || b[i] == b'$') {
                i += 1;
            }
            toks.insert(&text[s..i]);
        } else {
            i += 1;
        }
    }
    let list: Vec<String> = toks
        .iter()
        .filter(|t| is_python_identifier(t))
        .map(|t| format!("\"{t}\""))
        .collect();
    let probe = format!(
        "\nconst $g730c = [{}];\nconst $g730o = [];\nfor (const $g730n of $g730c) {{ let $g730v; try {{ $g730v = eval($g730n); }} catch (e) {{ continue; }} if ($g730n in globalThis && Object.is($g730v, globalThis[$g730n])) $g730o.push($g730n); }}\nconsole.log(JSON.stringify($g730o));\n",
        list.join(",")
    );
    let dir = std::env::temp_dir().join(format!("pyths_g730_{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let p = dir.join("m.mjs");
    std::fs::write(&p, rewire(text) + &probe).unwrap();
    let r = Command::new("node")
        .arg(&p)
        .output()
        .expect("node must be on PATH");
    let _ = std::fs::remove_dir_all(&dir);
    assert!(
        r.status.success(),
        "node: {}",
        String::from_utf8_lossy(&r.stderr)
    );
    let out = String::from_utf8_lossy(&r.stdout);
    let line = out.lines().last().unwrap_or("[]");
    line.trim_matches(|c| c == '[' || c == ']')
        .split(',')
        .map(|s| s.trim().trim_matches('"').to_string())
        .filter(|s| !s.is_empty())
        .collect()
}

fn inline_globals_table(names: &BTreeSet<String>) -> String {
    let mut s = INLINE_RUNTIME_GLOBALS_TABLE
        .lines()
        .next()
        .unwrap_or("#")
        .to_string();
    s.push('\n');
    for n in names {
        s.push_str(n);
        s.push('\n');
    }
    s
}

#[test]
fn inline_runtime_globals_table_is_in_sync() {
    let text = crate::emit::inline_runtime_for_test(crate::emit::EMITTABLE_RUNTIME_SYMBOLS);
    let derived = node_global_tokens(&text);
    for n in [
        "Error",
        "Map",
        "Math",
        "Object",
        "Symbol",
        "console",
        "globalThis",
    ] {
        assert!(
            derived.contains(n),
            "node does not resolve `{n}` to the global"
        );
    }
    let derived = inline_globals_table(&derived);
    let path = repo_root().join(INLINE_GLOBALS_REL);
    if std::env::var("PYTHS_REGEN_INLINE_GLOBALS")
        .map(|v| v == "1")
        .unwrap_or(false)
    {
        std::fs::write(&path, &derived).expect("write the table");
    }
    let committed = std::fs::read_to_string(&path).expect("the inline globals table");
    let diff = table_diff(&committed, &derived);
    assert!(
        diff.is_empty(),
        "{INLINE_GLOBALS_REL} is out of sync with the inline runtime (PYTHS_REGEN_INLINE_GLOBALS=1 cargo test \
         -p pyths_codegen_js inline_runtime_globals_table_is_in_sync):\n  {}",
        diff.join("\n  ")
    );
    // PAIRED CONTROL: the same comparison is RED on a dropped name
    let dropped = derived.replace("\nMap\n", "\n");
    assert_eq!(table_diff(&dropped, &derived).len(), 1, "control vacuous");
}

#[test]
fn inline_emission_escapes_a_module_level_global_and_nothing_else() {
    let js = |src: &str| crate::codegen_inline(&pyths_parser::parse(src).unwrap());
    let pkg = |src: &str| crate::codegen(&pyths_parser::parse(src).unwrap());
    let src = "class Error(Exception):\n    pass\nraise Error('x')\n";
    assert!(js(src).contains("let Error$ = "), "{}", js(src));
    assert!(js(src).contains("__name__ = \"Error\""));
    assert!(!pkg(src).contains("Error$"), "the package path changed");
    // a declaration only some preludes carry (pulled from a package source by a mention of its name)
    assert!(js("PyTuple = 1\nprint(PyTuple)\n").contains("let PyTuple$ = 1"));
    // a name bound only inside a function, and an unbound global read, are not escaped
    let local = "def f():\n    Map = 1\n    return Map\nprint(f())\n";
    assert!(!js(local).contains("Map$"));
    // the scope ends with the emission
    let _ = js(src);
    assert_eq!(sanitize_ident("Error"), "Error");
    // PAIRED CONTROL: the fault turns the escape off
    crate::test_faults::set_thread(Some(FAULT_INLINE_GLOBALS_UNESCAPED));
    let off = js(src);
    crate::test_faults::set_thread(None);
    assert!(!off.contains("Error$"), "control vacuous");
}
