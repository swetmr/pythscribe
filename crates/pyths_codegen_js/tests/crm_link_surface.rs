//! #534 C6 review r2 -- the LINK-SURFACE boundary (requirements §4.10 2b): over the whole corpus, no emitted
//! reference to a CORE-MATH routine is left unlinked.
//!
//! The emitted JS declares, through its import declarations, what the EMITTER resolved each Python import
//! to (`import * as m from "pyths-runtime/stdlib/math"`, `import { exp as $pyimp_f_0 } from ".../math"`,
//! `let pyths = {}; pyths.math = ns`). From THAT (not from the Python AST the collector reads) this test
//! re-derives the routines the module can reach and asserts the link prologue (`import
//! "pyths-runtime/crm/<f>";`) covers them. An import form the emitter accepts but the collector does not
//! see (the codex r2 B2 class) therefore goes RED here before any program raises `crm-unlinked`. The
//! derivation is an over-approximation keyed on tokens (a `.log` member read on ANY receiver while a
//! `math` namespace is bound counts), so the corpus pass also proves it raises no false alarm.
//!
//! Corpus: every `.ps` under `examples/` and `tests/differential/`, every row of the differential corpora
//! (`cpython_corpus.json` + `corpus.d/*.json`, as `<_setup>print(<expr>)`), and the import-form SPOT table.
//! Paired controls: each SPOT emission with its prologue stripped (what a dropped form emits) is RED; a
//! math-free program that merely NAMES `exp` / `log` is GREEN (the checker is not vacuously RED).

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

const CRM: &[&str] = pyths_codegen_js::crm_deps::CRM_ROUTINES;
const RANDOM: &[&str] = pyths_codegen_js::crm_deps::RANDOM_ROUTINES;
const POW_DUNDERS: &[&str] = pyths_codegen_js::crm_deps::POW_DUNDERS;
const STDLIB: &str = "\"pyths-runtime/stdlib/";

fn links_of(js: &str) -> BTreeSet<&'static str> {
    js.lines()
        .filter_map(|l| {
            l.strip_prefix("import \"pyths-runtime/crm/")
                .and_then(|r| r.strip_suffix("\";"))
        })
        .filter_map(|f| CRM.iter().copied().find(|r| *r == f))
        .collect()
}

/// `(module, bindings)` of every `import ... from "pyths-runtime/stdlib/<module>"` declaration:
/// bindings = `Some(names)` for a named import (`{ exp as $f, log }` -> ["exp", "log"]), `None` for a
/// namespace import (`* as m`).
fn stdlib_imports(js: &str) -> Vec<(String, Option<Vec<String>>)> {
    let mut out = Vec::new();
    for l in js.lines() {
        let Some(from) = l.find(STDLIB) else { continue };
        let Some(rest) = l.get(from + STDLIB.len()..) else {
            continue;
        };
        let module = rest.split('"').next().unwrap_or("").to_string();
        let head = &l[..from];
        if head.contains('{') {
            let inner = head
                .split('{')
                .nth(1)
                .unwrap_or("")
                .split('}')
                .next()
                .unwrap_or("");
            let names = inner
                .split(',')
                .map(|s| s.split_whitespace().next().unwrap_or("").to_string())
                .filter(|s| !s.is_empty())
                .collect();
            out.push((module, Some(names)));
        } else {
            out.push((module, None));
        }
    }
    out
}

/// The routines the emitted module can reach, from the emitter's own import resolution.
fn required_links(js: &str) -> BTreeSet<&'static str> {
    let mut req = BTreeSet::new();
    let body: String = js
        .lines()
        .filter(|l| !l.starts_with("import \"pyths-runtime/crm/"))
        .collect::<Vec<_>>()
        .join("\n");
    let mut math_namespace = false;
    for (module, names) in stdlib_imports(&body) {
        match module.as_str() {
            "random" => req.extend(RANDOM.iter().copied()),
            "math" => match names {
                Some(ns) => {
                    for n in ns {
                        if let Some(r) = CRM.iter().copied().find(|r| *r == n) {
                            req.insert(r);
                        }
                    }
                }
                None => math_namespace = true,
            },
            "operator" => match names {
                Some(ns) => {
                    if ns
                        .iter()
                        .any(|n| matches!(n.as_str(), "pow" | "ipow" | "__pow__" | "__ipow__"))
                    {
                        req.insert("pow");
                    }
                }
                None => {
                    if [".pow", ".ipow", ".__pow__", ".__ipow__"]
                        .iter()
                        .any(|t| body.contains(t))
                    {
                        req.insert("pow");
                    }
                }
            },
            _ => {}
        }
    }
    if math_namespace {
        for r in CRM {
            if has_member_token(&body, r) || body.contains(&format!("\"{r}\"")) {
                req.insert(r);
            }
        }
    }
    // the power authority: every emitted power helper is a `pow` reference, except `pyPow(<int>, <int>)`
    // (the runtime's exact int arm never reaches `__crm`; the collector's `<int literal> ** <int literal>`
    // exemption is THAT contract)
    if ["pyIPow(", "pyPowBuiltin(", "__crmPow(", "__pyFloatPow"]
        .iter()
        .any(|t| body.contains(t))
        || has_non_literal_pypow(&body)
    {
        req.insert("pow");
    }
    // review r3 (codex B1): a quoted power dunder in the emitted module (`pyGetattr(__pyTypeFloat,
    // "__pow__")`) reaches the power authority through the type's dunder; the collector's literal rule is
    // THAT contract. A computed name (`pyAdd("__", "pow__")`) carries no such token: not required, loud.
    if POW_DUNDERS
        .iter()
        .any(|d| body.contains(&format!("\"{d}\"")))
    {
        req.insert("pow");
    }
    req
}

/// `.{name}` as a whole member token (`.log` must not match `.log10`).
fn has_member_token(body: &str, name: &str) -> bool {
    let needle = format!(".{name}");
    let mut from = 0;
    while let Some(i) = body[from..].find(&needle) {
        let end = from + i + needle.len();
        let next = body[end..].chars().next();
        if !next.is_some_and(|c| c.is_alphanumeric() || c == '_' || c == '$') {
            return true;
        }
        from = end;
    }
    false
}

/// A `pyPow(a, b)` call whose two arguments are not both integer literals (`2`, `(-6)`, `10n`).
fn has_non_literal_pypow(body: &str) -> bool {
    let is_int = |s: &str| {
        let s = s.trim();
        let s = s
            .strip_prefix('(')
            .and_then(|x| x.strip_suffix(')'))
            .unwrap_or(s)
            .trim();
        let s = s.strip_prefix('-').unwrap_or(s);
        let s = s.strip_suffix('n').unwrap_or(s);
        !s.is_empty() && s.chars().all(|c| c.is_ascii_digit())
    };
    let mut from = 0;
    while let Some(i) = body[from..].find("pyPow(") {
        let start = from + i + "pyPow(".len();
        let (mut depth, mut args, mut cur) = (0i32, Vec::new(), String::new());
        let mut end = start;
        for (k, c) in body[start..].char_indices() {
            match c {
                '(' | '[' | '{' => {
                    depth += 1;
                    cur.push(c);
                }
                ')' | ']' | '}' if depth > 0 => {
                    depth -= 1;
                    cur.push(c);
                }
                ')' => {
                    args.push(cur.clone());
                    end = start + k + 1;
                    break;
                }
                ',' if depth == 0 => {
                    args.push(std::mem::take(&mut cur));
                }
                _ => cur.push(c),
            }
        }
        if !(args.len() == 2 && args.iter().all(|a| is_int(a))) {
            return true;
        }
        from = end.max(start);
    }
    false
}

fn gaps(js: &str) -> Vec<&'static str> {
    let links = links_of(js);
    required_links(js)
        .into_iter()
        .filter(|r| !links.contains(r))
        .collect()
}

fn ps_files(dir: &Path, out: &mut Vec<PathBuf>) {
    let Ok(rd) = std::fs::read_dir(dir) else {
        return;
    };
    for e in rd {
        let p = e.unwrap().path();
        if p.is_dir() {
            ps_files(&p, out);
        } else if p.extension().is_some_and(|x| x == "ps") {
            out.push(p);
        }
    }
}

fn corpus_rows(root: &Path) -> Vec<(String, String)> {
    let mut rows = Vec::new();
    let mut files = vec![root.join("tests/differential/cpython_corpus.json")];
    if let Ok(rd) = std::fs::read_dir(root.join("tests/differential/corpus.d")) {
        for e in rd {
            let p = e.unwrap().path();
            if p.extension().is_some_and(|x| x == "json") && !p.ends_with("MANIFEST.json") {
                files.push(p);
            }
        }
    }
    for f in files {
        let text = std::fs::read_to_string(&f).unwrap();
        let v: serde_json::Value = serde_json::from_str(&text).unwrap();
        for row in v.as_array().into_iter().flatten() {
            let Some(expr) = row.get("expr").and_then(|x| x.as_str()) else {
                continue;
            };
            let setup = row.get("_setup").and_then(|x| x.as_str()).unwrap_or("");
            let id = row.get("id").and_then(|x| x.as_str()).unwrap_or("?");
            rows.push((
                format!("{}::{id}", f.display()),
                format!("{setup}\nprint({expr})\n"),
            ));
        }
    }
    rows
}

fn compile(src: &str) -> Option<String> {
    let module = pyths_parser::parse(src).ok()?;
    Some(pyths_codegen_js::codegen(&module))
}

#[test]
fn no_emitted_routine_reference_is_unlinked_over_the_corpus() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let mut programs: Vec<(String, String)> = Vec::new();
    let mut files = Vec::new();
    ps_files(&root.join("examples"), &mut files);
    ps_files(&root.join("tests/differential"), &mut files);
    for f in &files {
        if let Ok(src) = std::fs::read_to_string(f) {
            programs.push((f.display().to_string(), src));
        }
    }
    programs.extend(corpus_rows(&root));
    for (name, src, _) in pyths_codegen_js::crm_deps::IMPORT_FORMS {
        programs.push((format!("IMPORT_FORMS::{name}"), src.to_string()));
    }
    assert!(
        programs.len() > 2000,
        "corpus unexpectedly small: {}",
        programs.len()
    );

    let mut compiled = 0usize;
    let mut with_links = 0usize;
    let mut with_stdlib = 0usize;
    let mut red = Vec::new();
    for (name, src) in &programs {
        let Some(js) = compile(src) else { continue };
        compiled += 1;
        if !links_of(&js).is_empty() {
            with_links += 1;
        }
        if !stdlib_imports(&js).is_empty() {
            with_stdlib += 1;
        }
        let g = gaps(&js);
        if !g.is_empty() {
            red.push(format!("{name}: unlinked {g:?}"));
        }
    }
    println!("link surface: {compiled} compiled, {with_links} link a routine, {with_stdlib} import a stdlib module");
    assert!(
        red.is_empty(),
        "link-surface gaps (the crm-unlinked class):\n{}",
        red.join("\n")
    );
    assert!(
        compiled > 2000 && with_links > 50 && with_stdlib > 50,
        "{compiled} {with_links} {with_stdlib}"
    );
}

/// Paired control: the emission of every linking SPOT with its prologue stripped (exactly what a form the
/// collector drops looks like) is RED, naming the routine.
#[test]
fn a_dropped_form_is_red() {
    let mut checked = 0;
    for (name, src, want) in pyths_codegen_js::crm_deps::IMPORT_FORMS {
        if want.is_empty() {
            continue;
        }
        let js = compile(src).unwrap();
        assert!(gaps(&js).is_empty(), "{name} GREEN precondition: {js}");
        let stripped: String = js
            .lines()
            .filter(|l| !l.starts_with("import \"pyths-runtime/crm/"))
            .map(|l| format!("{l}\n"))
            .collect();
        let g = gaps(&stripped);
        assert!(
            !g.is_empty(),
            "{name}: the stripped prologue was not detected:\n{stripped}"
        );
        for r in g {
            assert!(
                want.contains(&r),
                "{name}: the checker required `{r}` outside the form's set {want:?}"
            );
        }
        checked += 1;
    }
    assert!(checked >= 25, "{checked}");
}

/// The checker is not vacuously RED: a program that NAMES routines without binding a stdlib module, a
/// CR-free `import math`, a CR-free `getattr`, and a COMPUTED power-dunder name (review r3 B1: the
/// deliberate loud last resort, `crm-unlinked: pow` at the call) require nothing.
#[test]
fn a_math_free_program_requires_nothing() {
    for src in [
        "exp = [1]\nlog = 2\nclass C:\n    def sin(self): return 1\nprint(exp, log, C().sin())\n",
        "import math\nprint(2 * 3, math.floor(2.5), math.sqrt(2.0), 7 // 2, 2 ** 10)\n",
        "import json\nprint(json.dumps({'exp': 1}))\n",
        "print(getattr(float, 'is_integer')(2.0), getattr(str, 'upper')('ab'))\n",
        "print(getattr(float, '__' + 'pow__')(2.0, 0.5))\n",
    ] {
        let js = compile(src).unwrap();
        assert!(required_links(&js).is_empty(), "{src}\n{js}");
        assert!(links_of(&js).is_empty(), "{src}\n{js}");
    }
}
