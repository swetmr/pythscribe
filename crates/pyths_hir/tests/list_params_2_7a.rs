//! Spine 2.7a M-A (plan `plans/PLAN_spine_2_7a.md` §1.2, §1.3, §1.10, §5 M-A): the SPOT corpus, the RS
//! SPOTs, the `rs_declaration.json` discipline, the `_READ_ONLY_BUILTINS` drift test, the
//! `MutatesRow::new` release-assert clauses, the `canonical_spelling` table, the `MutatesFaults`
//! constructor lint — and the paired negative control of EACH (faults (g)(h)(k)(l) on named SPOTs, a
//! planted lint hit), every one going RED for its own mechanism. The (G-a)/(G-b)/(G-c) differential over
//! the `py -3.14` oracle moved to `crates/pyths_codegen_wasm/tests/list_params_shipped_2_7a.rs` in M-B
//! (it reads the SHIPPED section; should-fix 8).

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

use pyths_hir::wasm_analysis::final_module_bindings;
use pyths_hir::wasm_analysis::list_params::analyse_list_params_with_faults;
use pyths_hir::{
    analyse_list_params, EscapeClass, ListParamAnalysis, MutatesFaults, MutatesRow,
    READ_ONLY_BUILTINS,
};
use pyths_syntax::ast::StmtKind;
use serde_json::Value;

fn root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn read(rel: &str) -> String {
    std::fs::read_to_string(root().join(rel)).unwrap_or_else(|e| panic!("read {rel}: {e}"))
}

/// Analyse the LAST top-level `def fn` of `src` (the name's final binding) with `faults`.
fn analyse(src: &str, f: &str, faults: MutatesFaults) -> Option<ListParamAnalysis> {
    let module = pyths_parser::parse(src).ok()?;
    let shadow = final_module_bindings(&module);
    let (params, body) = module.body.iter().rev().find_map(|s| match &s.kind {
        StmtKind::FuncDef {
            name, params, body, ..
        } if name == f => Some((params, body)),
        _ => None,
    })?;
    Some(if faults == MutatesFaults::default() {
        analyse_list_params(params, body, &shadow)
    } else {
        analyse_list_params_with_faults(params, body, &shadow, faults)
    })
}

/// Is `f` a WASM-eligible function of `src` (`analyze_module`, the admission authority)?
fn eligible(src: &str, f: &str) -> bool {
    pyths_parser::parse(src)
        .map(|m| pyths_hir::analyze_module(&m).eligible.contains_key(f))
        .unwrap_or(false)
}

fn row(src: &str, f: &str) -> (MutatesRow, ListParamAnalysis) {
    let a = analyse(src, f, MutatesFaults::default()).expect("parses");
    (MutatesRow::compose(&a), a)
}

// ---------------------------------------------------------------------------------------------------
// the oracle (committed JSON) and the declaration
// ---------------------------------------------------------------------------------------------------

struct Kernel {
    id: String,
    kind: String,
    tag: Option<String>,
    source: String,
    f: String,
    py: bool,
    py_set: BTreeSet<usize>,
}

fn oracle() -> Vec<Kernel> {
    let doc: Value =
        serde_json::from_str(&read("tests/fixtures/spine_2_7a/list_param_oracle.json")).unwrap();
    assert_eq!(
        doc["oracle"], "CPython 3.14",
        "the oracle is py -3.14 only (Q-4)"
    );
    doc["kernels"]
        .as_array()
        .unwrap()
        .iter()
        .map(|k| {
            let source = match k.get("source").and_then(Value::as_str) {
                Some(s) => s.to_string(),
                None => read(k["path"].as_str().unwrap()),
            };
            Kernel {
                id: k["id"].as_str().unwrap().into(),
                kind: k["kind"].as_str().unwrap().into(),
                tag: k.get("tag").and_then(Value::as_str).map(str::to_string),
                source,
                f: k["fn"].as_str().unwrap().into(),
                py: k["py"].as_bool().unwrap(),
                py_set: k["PY"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|v| v.as_u64().unwrap() as usize)
                    .collect(),
            }
        })
        .collect()
}

#[derive(Clone)]
struct DeclRow {
    key: String,
    rs: String,
    class: String,
    spot: String,
    rationale: String,
}

fn declaration_from(text: &str) -> Vec<DeclRow> {
    let doc: Value = serde_json::from_str(text).unwrap();
    assert!(
        doc["rs4_unanalysed"].as_array().unwrap().is_empty(),
        "RS-4 (Unanalysed) is declared EMPTY on the eligible domain"
    );
    doc["rows"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| DeclRow {
            key: r["key"].as_str().unwrap().into(),
            rs: r["rs"].as_str().unwrap().into(),
            class: r["class"].as_str().unwrap().into(),
            spot: r["spot"].as_str().unwrap().into(),
            rationale: r["rationale"].as_str().unwrap_or("").into(),
        })
        .collect()
}

fn declaration() -> Vec<DeclRow> {
    declaration_from(&read("tests/fixtures/rs_declaration.json"))
}

// ---------------------------------------------------------------------------------------------------
// The CONTRACT gate — (G-a)/(G-b)/(G-c) on the row read from the SHIPPED `pyths.abi` section, with its
// fault controls — lives in `crates/pyths_codegen_wasm/tests/list_params_shipped_2_7a.rs` from M-B on
// (should-fix 8). What stays here is the WALK regression net (review r1 SF7): the same implications over the
// FULL oracle through the pure API — including the ~358 kernels the compiler does not admit today (most of
// the 400 PBT bodies, the S3-class SPOTs) — so the walk keeps a net exactly where admission will widen next.
// It is NOT the contract gate (no row exists for an unadmitted kernel); its one control is below.
// ---------------------------------------------------------------------------------------------------

/// The walk net's violations over `kernels` under `faults`: (G-a) `¬py ⇒ Err` and `mutates ⊇ PY` on EVERY
/// kernel; (G-b) `py ∧ Ok ⇒ mutates == PY`, and `py ∧ Err` only on a DECLARED key with its declared class.
fn walk_net(kernels: &[Kernel], faults: MutatesFaults) -> (Vec<String>, usize) {
    let decl: std::collections::HashMap<String, String> = declaration()
        .into_iter()
        .map(|d| (d.key, d.class))
        .collect();
    let mut bad = Vec::new();
    let mut tracked = 0;
    for k in kernels {
        let Some(a) = analyse(&k.source, &k.f, faults) else {
            continue;
        };
        if !a.all_idx.is_empty() {
            tracked += 1;
        }
        let r = MutatesRow::compose(&a);
        let m: BTreeSet<usize> = r.mutates.iter().copied().collect();
        if !k.py && a.verdict.is_ok() {
            bad.push(format!("{}: (G-a) ¬py ∧ Ok", k.id));
        }
        if !m.is_superset(&k.py_set) {
            bad.push(format!(
                "{}: (G-a) mutates {:?} ⊉ PY {:?}",
                k.id, r.mutates, k.py_set
            ));
        }
        // (G-b) domain, as M-A stated it: SPOT + PBT kernels, and the corpus kernels analyze_module ADMITS
        // (an inadmissible corpus helper is outside the Python check's domain: (G-a) only)
        if k.kind == "corpus" && !eligible(&k.source, &k.f) {
            continue;
        }
        let key = match (&k.kind[..], &k.tag) {
            ("pbt", Some(t)) => format!("tag:{t}"),
            ("pbt", None) => format!("tag:<none>#{}", k.id),
            _ => k.id.clone(),
        };
        match (&a.verdict, k.py) {
            (Ok(()), true) if m != k.py_set => bad.push(format!(
                "{}: (G-b) py ∧ Ok, mutates {:?} != PY {:?}",
                k.id, r.mutates, k.py_set
            )),
            (Err(e), true) if decl.get(&key).map(String::as_str) != Some(e.class.as_str()) => bad
                .push(format!(
                    "{}: (G-b) py ∧ Err({}) not declared as {key}",
                    k.id,
                    e.class.as_str()
                )),
            _ => {}
        }
    }
    (bad, tracked)
}

#[test]
fn walk_net_holds_on_the_full_oracle() {
    let ks = oracle();
    let (bad, tracked) = walk_net(&ks, MutatesFaults::default());
    assert!(
        bad.is_empty(),
        "the walk regression net:\n{}",
        bad.join("\n")
    );
    // anti-shrink: the net runs over the FULL population (incl. every PBT body), not the admitted subset
    assert!(tracked >= 600, "only {tracked} tracked kernels analysed");
    assert!(ks.iter().filter(|k| k.kind == "pbt").count() >= 400);
}

/// The walk net's control: a narrowing-trusting walk (fault (k), passed as data) turns it RED.
#[test]
fn control_walk_net_is_red_under_a_trusted_narrowing() {
    let (bad, _) = walk_net(
        &oracle(),
        MutatesFaults {
            narrow_trusted: true,
            ..Default::default()
        },
    );
    eprintln!(
        "[walk net under narrow_trusted] {} violation(s); first: {:?}",
        bad.len(),
        bad.first()
    );
    assert!(
        bad.iter().any(|b| b.contains("(G-a) ¬py ∧ Ok")),
        "{:?}",
        bad.first()
    );
}

// ---------------------------------------------------------------------------------------------------
// the SPOT corpus (plan §5 M-A EXIT): expected rows, through the pure API
// ---------------------------------------------------------------------------------------------------

/// `(spot id, expected mutates, expected escape class or None)`.
const SPOT_EXPECT: &[(&str, &[usize], Option<EscapeClass>)] = &[
    ("reverse_list", &[1], None),
    ("edit_distance", &[], None),
    ("bump", &[0], None),
    ("bump_aug", &[0], None),
    ("tuple_target", &[0, 1], None),
    ("ann_only", &[0], None),
    ("threshold_2d", &[1], None),
    ("downscale_nn", &[4], None),
    ("dot2", &[], None),
    ("member_ok", &[], None),
    ("iter_ok", &[], None),
    ("alias_w", &[0], Some(EscapeClass::Alias)),
    ("box_w", &[0], Some(EscapeClass::ContainerStore)),
    ("call_w", &[0], Some(EscapeClass::CallArg)),
    ("dot", &[0, 1], Some(EscapeClass::CallArg)),
    ("call_w_raise", &[0, 1], Some(EscapeClass::CallArg)),
    ("list_compare", &[0, 1], Some(EscapeClass::ListCompare)),
    ("slice_read", &[0], Some(EscapeClass::Slice)),
    ("append_w", &[0], Some(EscapeClass::Attribute)),
    ("rebind_w", &[0], Some(EscapeClass::Rebind)),
    ("aug_whole", &[0], Some(EscapeClass::Rebind)),
    ("iter_alias", &[0], Some(EscapeClass::IterAlias)),
    ("boxed_target", &[0], Some(EscapeClass::BoxedTarget)),
    ("alias_List_int", &[0], Some(EscapeClass::Alias)),
    ("alias_bare_list", &[0], Some(EscapeClass::Alias)),
    ("shadow_len", &[0], Some(EscapeClass::Shadowed)),
    ("shadow_len_append", &[0], Some(EscapeClass::Shadowed)),
    ("shadow_len_local", &[0], Some(EscapeClass::Shadowed)),
    ("capture_g", &[0], Some(EscapeClass::Capture)),
    ("capture_lambda", &[0], Some(EscapeClass::Capture)),
];

/// The failing SPOT ids under `faults` (empty == every SPOT holds).
fn spot_failures(faults: MutatesFaults) -> Vec<String> {
    let ks = oracle();
    let mut bad = Vec::new();
    for (id, want, class) in SPOT_EXPECT {
        let k = ks
            .iter()
            .find(|k| k.id == format!("spot:{id}"))
            .unwrap_or_else(|| panic!("spot {id} missing from the oracle"));
        let a = analyse(&k.source, &k.f, faults).expect("spot parses");
        let r = MutatesRow::compose(&a);
        let got_class = a.verdict.as_ref().err().map(|e| e.class);
        if r.mutates != *want
            || got_class != *class
            || r.mutates_reason.is_some() != class.is_some()
        {
            bad.push(format!("{id}: got {:?} {:?}", r.mutates, got_class));
        }
    }
    bad
}

#[test]
fn spot_corpus_rows() {
    let bad = spot_failures(MutatesFaults::default());
    assert!(bad.is_empty(), "SPOT rows wrong:\n{}", bad.join("\n"));
}

#[test]
fn control_each_compiler_fault_turns_a_named_spot_red() {
    let cases: [(MutatesFaults, &[&str]); 4] = [
        (
            MutatesFaults {
                every_list_param: true,
                ..Default::default()
            },
            &["reverse_list", "bump"],
        ),
        (
            MutatesFaults {
                misses_augassign: true,
                ..Default::default()
            },
            &["bump_aug"],
        ),
        (
            MutatesFaults {
                narrow_trusted: true,
                ..Default::default()
            },
            &["alias_w", "box_w", "call_w"],
        ),
        (
            MutatesFaults {
                immediate_base: true,
                ..Default::default()
            },
            &["threshold_2d", "downscale_nn"],
        ),
    ];
    for (faults, must_fail) in cases {
        let bad = spot_failures(faults);
        for id in must_fail {
            assert!(
                bad.iter().any(|b| b.starts_with(&format!("{id}:"))),
                "{faults:?} must turn SPOT `{id}` RED; failures: {bad:?}"
            );
        }
    }
}

// ---- RS SPOTs (G-c individually; each named by its rs_declaration.json row) ----

fn assert_rs(spot: &str, class: EscapeClass) {
    let k = oracle()
        .into_iter()
        .find(|k| k.id == format!("spot:{spot}"))
        .unwrap();
    assert!(
        k.py,
        "{spot}: the Python copy must call it escape-free (the RS premise)"
    );
    let (r, a) = row(&k.source, &k.f);
    assert_eq!(
        a.verdict.as_ref().err().map(|e| e.class),
        Some(class),
        "{spot}: Rust must refuse with {class:?} (RED if Rust is weakened to Python's level)"
    );
    assert_eq!(
        r.mutates,
        a.all_idx.iter().copied().collect::<Vec<_>>(),
        "{spot}: an RS row writes back every list param"
    );
    assert!(r.mutates_reason.is_some());
}

#[test]
#[allow(non_snake_case)]
fn rs1_alias_List_int() {
    assert_rs("alias_List_int", EscapeClass::Alias);
}
#[test]
fn rs1_alias_bare_list() {
    assert_rs("alias_bare_list", EscapeClass::Alias);
}
#[test]
fn rs2_shadow_len() {
    assert_rs("shadow_len", EscapeClass::Shadowed);
}
#[test]
fn rs2_shadow_len_append() {
    assert_rs("shadow_len_append", EscapeClass::Shadowed);
}
#[test]
fn rs2_shadow_len_local() {
    assert_rs("shadow_len_local", EscapeClass::Shadowed);
}
#[test]
fn rs3_capture_g() {
    assert_rs("capture_g", EscapeClass::Capture);
}
#[test]
fn rs3_capture_lambda() {
    assert_rs("capture_lambda", EscapeClass::Capture);
}

// ---- rs_declaration.json discipline (r3 build obligation) ----

/// Every row has a rationale, names a hand-written SPOT test in THIS file whose body pins the
/// declared class, and the declared class is a real `EscapeClass`.
fn declaration_discipline(decl: &[DeclRow], test_src: &str) -> Vec<String> {
    let mut bad = Vec::new();
    for r in decl {
        if r.rationale.trim().len() < 20 {
            bad.push(format!("{}: no rationale", r.key));
        }
        if !["RS-1", "RS-2", "RS-3"].contains(&r.rs.as_str()) {
            bad.push(format!("{}: unknown RS class {}", r.key, r.rs));
        }
        let head = format!("fn {}() {{", r.spot);
        match test_src.find(&head) {
            None => bad.push(format!("{}: names no SPOT test `{}`", r.key, r.spot)),
            Some(at) => {
                let body = &test_src[at..at + test_src[at..].find("\n}").unwrap_or(0)];
                if !body.contains(&format!("EscapeClass::{}", r.class)) {
                    bad.push(format!(
                        "{}: SPOT `{}` does not pin class {}",
                        r.key, r.spot, r.class
                    ));
                }
            }
        }
    }
    bad
}

#[test]
fn rs_declaration_rows_are_disciplined() {
    let src = read("crates/pyths_hir/tests/list_params_2_7a.rs");
    let bad = declaration_discipline(&declaration(), &src);
    assert!(bad.is_empty(), "{}", bad.join("\n"));
    // paired control: a row with no rationale and a row naming a missing SPOT are both RED
    let mut planted = declaration();
    planted[0].rationale = String::new();
    planted.push(DeclRow {
        key: "spot:x".into(),
        rs: "RS-1".into(),
        class: "Alias".into(),
        spot: "no_such_spot".into(),
        rationale: "a long enough planted rationale".into(),
    });
    let bad = declaration_discipline(&planted, &src);
    assert!(bad.iter().any(|b| b.contains("no rationale")));
    assert!(bad.iter().any(|b| b.contains("no_such_spot")));
}

/// No committed code WRITES the declaration (it is authored by hand, never derived from a verdict).
///
/// Matches real writer TOKENS on a line naming the file, never a bare `write` substring (which caught this lint's own
/// panic message, "code writes rs_declaration.json").
const WRITER_TOKENS: &[&str] = &[
    "write_text(",
    "write_bytes(",
    ".write(",
    "write_all(",
    "writelines(",
    "dump(",
    "File::create",
    "fs::write",
    "OpenOptions",
    "copyfile(",
    "copy2(",
    "writeFileSync",
    "writeFile(",
    "Set-Content",
    "Out-File",
];

fn is_open_for_write(line: &str) -> bool {
    // `open(..., "w")` / `open(..., 'a')` / `"x"` / `"r+"`, and shell redirection into the file
    line.contains("open(")
        && [
            "\"w", "'w", "\"a", "'a", "\"x", "'x", "\"r+", "'r+", "mode=\"w", "mode='w",
        ]
        .iter()
        .any(|m| line.contains(m))
}

fn is_shell_redirect_into(line: &str, file: &str) -> bool {
    [">", ">>", "tee "].iter().any(|r| {
        line.match_indices(r).any(|(i, _)| {
            line[i + r.len()..]
                .trim_start_matches('>')
                .split_whitespace()
                .next()
                .is_some_and(|t| t.trim_matches(|c| c == '"' || c == '\'').ends_with(file))
        })
    })
}

fn declaration_writers(files: &[(String, String)]) -> Vec<String> {
    let file = "rs_declaration.json";
    let mut hits = Vec::new();
    for (path, text) in files {
        for line in text.lines() {
            if line.contains(file)
                && (WRITER_TOKENS.iter().any(|w| line.contains(w))
                    || is_open_for_write(line)
                    || is_shell_redirect_into(line, file))
            {
                hits.push(format!("{path}: {}", line.trim()));
            }
        }
    }
    hits
}

fn tracked_text_files() -> Vec<(String, String)> {
    let out = std::process::Command::new("git")
        .args(["ls-files", "*.py", "*.rs", "*.mjs", "*.js", "*.sh", "*.ps1"])
        .current_dir(root())
        .output()
        .expect("git ls-files");
    String::from_utf8_lossy(&out.stdout)
        .lines()
        .filter(|p| !p.contains("/review/"))
        .filter_map(|p| {
            std::fs::read_to_string(root().join(p))
                .ok()
                .map(|t| (p.to_string(), t))
        })
        .collect()
}

#[test]
fn rs_declaration_is_never_written_by_code() {
    let files = tracked_text_files();
    let hits = declaration_writers(&files);
    assert!(
        hits.is_empty(),
        "code writes rs_declaration.json:\n{}",
        hits.join("\n")
    );
    // paired control: a planted writer is caught
    let name = "rs_declaration.json";
    let planted = vec![(
        "planted.py".to_string(),
        format!("Path('tests/fixtures/{name}').write_text(json.dumps(rows))"),
    )];
    assert_eq!(declaration_writers(&planted).len(), 1);
    // every writer form is caught (one line each)
    for w in [
        format!("open('tests/fixtures/{name}', 'w').write(s)"),
        format!("with open(\"tests/fixtures/{name}\", mode=\"w\") as f:"),
        format!("json.dump(rows, Path('{name}').open('w'))"),
        format!("std::fs::write(\"tests/fixtures/{name}\", s)"),
        format!("let f = File::create(root.join(\"{name}\"));"),
        format!("fs.writeFileSync('tests/fixtures/{name}', s)"),
        format!("echo '[]' > tests/fixtures/{name}"),
    ] {
        assert_eq!(
            declaration_writers(&[("w".into(), w.clone())]).len(),
            1,
            "missed writer: {w}"
        );
    }
    // and readers / prose naming the file are NOT writers (this lint's own panic message was the B1 false positive)
    for r in [
        format!("\"code writes {name}:\\n{{}}\","),
        format!("let d = read(\"tests/fixtures/{name}\");"),
        format!("json.loads(Path('tests/fixtures/{name}').read_text())"),
        format!("with open('tests/fixtures/{name}') as f:"),
        format!("# a PR that rewrites {name} needs a CODEOWNERS review"),
    ] {
        assert!(
            declaration_writers(&[("r".into(), r.clone())]).is_empty(),
            "reader flagged as writer: {r}"
        );
    }
}

#[test]
fn rs_declaration_has_a_codeowners_rule() {
    let co = read(".github/CODEOWNERS");
    assert!(
        co.lines().any(|l| l
            .trim_start()
            .starts_with("/tests/fixtures/rs_declaration.json")),
        "the declaration needs a CODEOWNERS / PR-rule line"
    );
}

// ---- the Python `_READ_ONLY_BUILTINS` drift test ----

fn python_read_only_builtins(src: &str) -> BTreeSet<String> {
    let at = src
        .find("_READ_ONLY_BUILTINS = {")
        .expect("_READ_ONLY_BUILTINS in runtime/__init__.py");
    let end = at + src[at..].find('}').unwrap();
    src[at..end]
        .split('{')
        .nth(1)
        .unwrap()
        .split(',')
        .map(|t| t.trim().trim_matches('"').to_string())
        .filter(|t| !t.is_empty())
        .collect()
}

#[test]
fn read_only_builtins_equal_the_python_set() {
    let py = python_read_only_builtins(&read("pythscribe/runtime/__init__.py"));
    let rs: BTreeSet<String> = READ_ONLY_BUILTINS.iter().map(|s| s.to_string()).collect();
    assert_eq!(
        rs, py,
        "READ_ONLY_BUILTINS drifted from the Python `_READ_ONLY_BUILTINS`"
    );
    // paired control: a one-sided edit of the Python set is seen by the parser
    let edited = read("pythscribe/runtime/__init__.py").replacen(
        "_READ_ONLY_BUILTINS = {\"len\",",
        "_READ_ONLY_BUILTINS = {\"len\", \"open\",",
        1,
    );
    assert_ne!(python_read_only_builtins(&edited), rs);
}

// ---- MutatesRow::new: the release `assert!` clauses, one #[should_panic] each ----

fn s(v: &[usize]) -> BTreeSet<usize> {
    v.iter().copied().collect()
}

#[test]
#[should_panic(expected = "must write back EVERY list/Array param")]
fn row_reason_with_narrowed_mutates_panics() {
    MutatesRow::new(&s(&[0, 1]), &s(&[]), vec![0], Some("Alias".into()));
}

#[test]
#[should_panic(expected = "⊄ mutates")]
fn row_written_not_in_mutates_panics() {
    MutatesRow::new(&s(&[0, 1]), &s(&[1]), vec![0], None);
}

#[test]
#[should_panic(expected = "must equal written")]
fn row_narrowed_not_written_panics() {
    MutatesRow::new(&s(&[0, 1]), &s(&[0]), vec![0, 1], None);
}

#[test]
#[should_panic(expected = "⊄ the list/Array params")]
fn row_mutates_outside_all_idx_panics() {
    MutatesRow::new(&s(&[0]), &s(&[]), vec![0, 3], Some("x".into()));
}

#[test]
#[should_panic(expected = "sorted and unique")]
fn row_unsorted_mutates_panics() {
    MutatesRow::new(&s(&[0, 1]), &s(&[0, 1]), vec![1, 0], None);
}

#[test]
#[should_panic(expected = "no list/Array param has")]
fn row_reason_without_list_params_panics() {
    MutatesRow::new(&s(&[]), &s(&[]), vec![], Some("x".into()));
}

#[test]
fn faulted_rows_are_assert_consistent() {
    // §1.3 r2 note: the faults act BEFORE composition, so a faulted row never trips the asserts
    for k in oracle() {
        for faults in [
            MutatesFaults {
                every_list_param: true,
                ..Default::default()
            },
            MutatesFaults {
                narrow_trusted: true,
                ..Default::default()
            },
            MutatesFaults {
                immediate_base: true,
                misses_augassign: true,
                ..Default::default()
            },
        ] {
            if let Some(a) = analyse(&k.source, &k.f, faults) {
                MutatesRow::compose(&a);
            }
        }
    }
}

// ---- canonical_spelling: the committed table shared with the pip descriptor parser ----

#[test]
fn canonical_spelling_matches_the_committed_table() {
    let doc: Value =
        serde_json::from_str(&read("tests/fixtures/spine_2_7a/canonical_spellings.json")).unwrap();
    let mut n = 0;
    for row in doc["rows"].as_array().unwrap() {
        let ann = row["annotation"].as_str().unwrap();
        let want = row["canonical"].as_str().unwrap();
        let src = format!("def f(x: {ann}) -> {ann}:\n    pass\n");
        let module = pyths_parser::parse(&src).unwrap();
        let StmtKind::FuncDef {
            params,
            return_type,
            ..
        } = &module.body[0].kind
        else {
            unreachable!()
        };
        let p = pyths_types::types::resolve_type(params[0].annotation.as_ref().unwrap());
        let r = pyths_types::types::resolve_type(return_type.as_ref().unwrap());
        assert_eq!(p.canonical_spelling(), want, "param `{ann}`");
        assert_eq!(r.canonical_spelling(), want, "return `{ann}`");
        n += 1;
    }
    assert_eq!(
        pyths_types::types::Type::Void.canonical_spelling(),
        "None",
        "Void spells None"
    );
    assert!(n >= 10);
}

// ---- the MutatesFaults constructor lint (§1.3) ----

/// Non-test sites that construct a non-default `MutatesFaults` or call the `_with_faults` variant.
fn mutates_faults_sites(files: &[(String, String)]) -> Vec<String> {
    let mut hits = Vec::new();
    for (path, text) in files {
        if !path.ends_with(".rs") || path.contains("/tests/") {
            continue;
        }
        // drop the in-file `#[cfg(test)]` module(s): everything after the first `#[cfg(test)]\nmod `
        let prod = match text.find("#[cfg(test)]\nmod ") {
            Some(at) => &text[..at],
            None => text,
        };
        for (i, line) in prod.lines().enumerate() {
            let l = line.trim_start();
            if l.starts_with("//") {
                continue;
            }
            if (l.contains("MutatesFaults {") && !l.contains("struct MutatesFaults"))
                || (l.contains("analyse_list_params_with_faults(")
                    && !l.contains("pub fn analyse_list_params_with_faults"))
            {
                hits.push(format!("{path}:{}", i + 1));
            }
        }
    }
    hits
}

#[test]
fn mutates_faults_constructor_lint() {
    let files: Vec<(String, String)> = tracked_text_files()
        .into_iter()
        .filter(|(p, _)| p.starts_with("crates/"))
        .collect();
    let hits = mutates_faults_sites(&files);
    let allowed = |h: &String| {
        h.starts_with("crates/pyths_codegen_wasm/src/test_faults.rs:")
            || h.starts_with("crates/pyths_hir/src/wasm_analysis/list_params.rs:")
    };
    let stray: Vec<&String> = hits.iter().filter(|h| !allowed(h)).collect();
    assert!(
        stray.is_empty(),
        "a non-default MutatesFaults / `_with_faults` call outside the feature-gated adapter: {stray:?}"
    );
    assert!(
        hits.iter()
            .any(|h| h.starts_with("crates/pyths_codegen_wasm/src/test_faults.rs:")),
        "the feature-gated adapter must exist (the ONE non-test constructor): {hits:?}"
    );
    // test_faults.rs is compiled ONLY under the `test-faults` feature (the gate on the adapter)
    let lib = read("crates/pyths_codegen_wasm/src/lib.rs");
    assert!(lib.contains("#[cfg(feature = \"test-faults\")]\npub mod test_faults;"));
    // paired control: a planted production constructor is RED
    let planted = vec![(
        "crates/pyths_codegen_wasm/src/emit.rs".to_string(),
        "let f = MutatesFaults { narrow_trusted: true, ..Default::default() };".to_string(),
    )];
    assert_eq!(mutates_faults_sites(&planted).len(), 1);
}

/// `for out[0] in range(n):` — CPython-legal, but `pyths_parser` does not parse a subscript `for`
/// target, so this SPOT builds the AST by surgery (the accept arm must fire on a `For` target too).
#[test]
fn spot_for_subscript_target_via_ast() {
    let src = "def for_target(out: list[int], n: int) -> int:
    for i in range(n):
        pass
    return 0
";
    let mut module = pyths_parser::parse(src).unwrap();
    let StmtKind::FuncDef { body, .. } = &mut module.body[0].kind else {
        unreachable!()
    };
    let StmtKind::For { target, .. } = &mut body[0].kind else {
        unreachable!()
    };
    let sp = target.span;
    *target = pyths_syntax::ast::Expr::new(
        pyths_syntax::ast::ExprKind::Subscript {
            value: Box::new(pyths_syntax::ast::Expr::name("out", sp)),
            index: Box::new(pyths_syntax::ast::Expr::int(0, sp)),
            optional: false,
        },
        sp,
    );
    let shadow = final_module_bindings(&module);
    let StmtKind::FuncDef { params, body, .. } = &module.body[0].kind else {
        unreachable!()
    };
    let a = analyse_list_params(params, body, &shadow);
    assert_eq!(a.verdict, Ok(()));
    assert_eq!(MutatesRow::compose(&a).mutates, vec![0]);
}

// ---- S2: a Slice at ANY link of a target's subscript chain is a `Slice` escape (plan §1.2 "every index") ----

fn target_class(body: &str) -> Option<EscapeClass> {
    let src = format!("def f(xs: list[int]) -> int:\n    {body}\n    return 0\n");
    analyse(&src, "f", MutatesFaults::default())
        .expect("parses")
        .verdict
        .err()
        .map(|e| e.class)
}

#[test]
fn slice_at_any_chain_link_of_a_target_is_a_slice_escape() {
    // the inner link: `xs[0:2]` is a COPY, so CPython leaves `xs` unchanged -- never an accepted write
    assert_eq!(target_class("xs[0:2][0] = 5"), Some(EscapeClass::Slice));
    assert_eq!(target_class("xs[0:2][0] += 5"), Some(EscapeClass::Slice));
    assert_eq!(target_class("xs[0][0:2][1] = 5"), Some(EscapeClass::Slice));
    // the outermost link (the pre-existing arm)
    assert_eq!(target_class("xs[0:2] = [5, 6]"), Some(EscapeClass::Slice));
    assert_eq!(target_class("xs[0][0:1] = [5]"), Some(EscapeClass::Slice));
    // paired control: the same chains with NO slice are the accept arm (Ok)
    assert_eq!(target_class("xs[0][1] = 5"), None);
    assert_eq!(target_class("xs[0] = 5"), None);
}

// ---- S3: drift guard on the ADMISSION refusals the R1/R2 read shapes rely on ----
//
// R1 (`p[i]` is an element read) and R2 (`for v in p:` binds an element) are sound ONLY because admission
// refuses every case where the "element" is itself a buffer the caller can see: a nested-list element, a bare
// 2-D array row, an array iterated directly. If admission ever widens to one of these, the guard goes RED and
// the walk's R1/R2 must be re-derived first.

fn admission_reason(src: &str) -> Option<String> {
    let m = pyths_parser::parse(src).expect("parses");
    let a = pyths_hir::analyze_module(&m);
    if a.eligible.contains_key("f") {
        return None;
    }
    Some(
        a.rejected
            .iter()
            .find(|(n, _)| n == "f")
            .map(|(_, r)| r.clone())
            .unwrap_or_default(),
    )
}

#[test]
fn admission_refusals_r1_r2_rely_on_still_hold() {
    use pyths_hir::wasm_analysis::is_numeric_kernel_param;
    use pyths_types::types::Type;
    // (1) nested-list element types are not WASM kernel params (R1 `p[i]` / R2 `for v in p` never yield a list)
    let nested = Type::List(Box::new(Type::List(Box::new(Type::Int))));
    assert!(
        !is_numeric_kernel_param(&nested),
        "list[list[int]] admitted as a kernel param"
    );
    assert!(admission_reason(
        "def f(p: list[list[int]]) -> int:\n    for row in p:\n        row[0] = 1\n    return 0\n"
    )
    .is_some());
    assert!(admission_reason(
        "def f(p: list[list[int]]) -> int:\n    r = p[0]\n    r[0] = 1\n    return 0\n"
    )
    .is_some());
    // (2) G3: a bare 2-D row used as a value is refused
    let g3 =
        admission_reason("def f(a: Array[int32, 2]) -> int:\n    row = a[0]\n    return row[0]\n");
    assert!(
        g3.is_some(),
        "a bare 2-D row as a value was admitted (G3 widened)"
    );
    // (3) G1: iterating an array param directly is refused. #493b Mb1a (D.29): the value-use
    // classifier owns the refusal now -- the iterable position IS a value use of `a`, named as such
    // (the G1 arm behind it is the same class's defence in depth).
    let g1 = admission_reason(
        "def f(a: Array[float64, 1]) -> float:\n    s = 0.0\n    for v in a:\n        s += v\n    return s\n",
    );
    assert!(
        g1.as_deref().is_some_and(|r| {
            (r.contains("used as a value") && r.contains("an iterable"))
                || r.contains("iterating an array param `a` directly")
        }),
        "array iteration admitted or refused for another reason: {g1:?}"
    );
    // paired controls: the in-domain twins ARE admitted (the guard is not vacuously refusing everything)
    assert!(is_numeric_kernel_param(&Type::List(Box::new(Type::Int))));
    assert_eq!(
        admission_reason("def f(p: list[int]) -> int:\n    for v in p:\n        x = v\n    p[0] = 1\n    return 0\n"),
        None
    );
    assert_eq!(
        admission_reason("def f(a: Array[int32, 2]) -> int:\n    return a[0][1] + a[1, 0]\n"),
        None
    );
    assert_eq!(
        admission_reason(
            "def f(a: Array[float64, 1]) -> float:\n    s = 0.0\n    for i in range(len(a)):\n        s += a[i]\n    return s\n"
        ),
        None
    );
}

/// Review r1 SF2 — the LATENT R1 hole, pinned (issue filed; see the build notes). R1 admits `p[i]` as a VALUE
/// for any index, which is sound only while the element is a scalar: on `grid: list[list[int]]`,
/// `row = grid[i]; row[j] = v` is `Ok, written = {}` while CPython mutates `grid`. It is unreachable today
/// because admission refuses the kernel (no row ships); the shipped-row leg `row_contract_problems` pins the
/// scalar-element coupling. This pin goes RED the moment EITHER side moves: admission starts admitting the
/// kernel (the coupling must then be closed first), or the walk is fixed (then flip the expectation).
#[test]
fn pin_latent_r1_nested_element_hole() {
    // issue swetmr/pythscribe-dev#601
    let src = "def k(grid: list[list[int]], i: int, j: int, v: int) -> int:\n    row = grid[i]\n    row[j] = v\n    return 0\n";
    // closed: the element read hands out the row object, so the walk reports the alias and the
    // composed row writes `grid` back (the kernel stays sound if admission ever widens)
    let a = analyse(src, "k", MutatesFaults::default()).expect("parses");
    let r = a
        .verdict
        .clone()
        .expect_err("the R1 nested-element alias must escape");
    assert_eq!(
        (r.class, r.subject.as_str()),
        (EscapeClass::Alias, "grid"),
        "{a:?}"
    );
    assert_eq!(MutatesRow::compose(&a).mutates, vec![0]);
    assert!(
        !eligible(src, "k"),
        "admission now ADMITS a mutable-element list param: review the element-shape authority first"
    );
}
