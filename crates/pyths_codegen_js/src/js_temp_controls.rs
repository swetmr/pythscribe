//! #jstmp -- the controls of the ONE compiler-temporary authority (`js_temps::js_temp`).
//!
//! 1. SPOTs: every case of `tests/differential/jstmp/cases.json` (one per registered family, the
//!    program binds the family's pre-fix spelling and reads it where the temporary is live; the
//!    stdout is pinned by `py -3.14`) compiled through the shipped inline lowering (`codegen_inline`,
//!    the `pyths run` path) and run under node must print CPython's output. The `compile`, `wasm`
//!    and `bundle` arms (and `pyths run` itself) are driven by `tests/differential/jstmp/
//!    jstmp_spots.py` against the release binary.
//! 2. Per-family paired control: the `cfg(test)` mutant `js_temps::TEMP_IN_USER_NS = family` spells
//!    that ONE family back as `__<family><suffix>` (the pre-fix spelling); every REACHABLE case must
//!    then diverge from CPython (a wrong value or a loud failure). A reachable case that stays green
//!    under its own mutant is a vacuous SPOT and fails here.
//! 3. The registry: unique, prefix-decodable, and every family has a case (a new family cannot land
//!    without a SPOT), every case names a registered family, and no family overlaps a foreign `$`
//!    namespace (`$pyths_`, the glue's `__twin$` / `__a$` / `__r$` / `__wasm$` / `settleCall$`,
//!    React Refresh's `$RefreshSig$` / `$RefreshReg$`; planted families go RED).
//! 4. The structural scan: no emitter source spells a temporary in the user namespace -- a string
//!    literal holding `__<family><digits>` for a registered family, a `format!("__<ident>{..}")`
//!    minted name, or JS binding syntax (`let` / `const` / `var` / `catch (` / arrow parameter /
//!    rest parameter / `function`) over a `__` name outside the runtime namespace. A planted snippet
//!    of each shape goes RED (the scan's own negative control). Family membership is NOT this scan's
//!    gate: `js_temp` checks it at the constructor in every build (#668); the scan only prints an
//!    advisory list of unregistered literal families and registered families with no literal call.

use crate::js_temps::{FREE_SUFFIX_FAMILIES, JS_TEMP_FAMILIES, TEMP_IN_USER_NS};
use std::path::{Path, PathBuf};
use std::process::Command;

const CASES_JSON: &str = include_str!("../../../tests/differential/jstmp/cases.json");

fn repo_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("..")
}

struct Case {
    family: String,
    src: String,
    expected: String,
    reachable: bool,
    run_arm: bool,
}

fn cases() -> Vec<Case> {
    let v: serde_json::Value = serde_json::from_str(CASES_JSON).expect("cases.json parses");
    v["cases"]
        .as_array()
        .expect("cases array")
        .iter()
        .map(|c| Case {
            family: c["family"].as_str().unwrap().to_string(),
            src: c["src"].as_str().unwrap().to_string(),
            expected: c["expected"].as_str().unwrap().replace("\r\n", "\n"),
            reachable: c["reachable"].as_bool().unwrap(),
            run_arm: c["arms"].as_array().unwrap().iter().any(|a| a == "run"),
        })
        .collect()
}

pub(crate) fn file_url(p: &Path) -> String {
    let abs = std::fs::canonicalize(p).expect("runtime path exists");
    let s = abs.to_string_lossy().replace('\\', "/");
    let s = s.strip_prefix("//?/").unwrap_or(&s).to_string();
    if s.starts_with('/') {
        format!("file://{s}")
    } else {
        format!("file:///{s}")
    }
}

/// The run.mjs rewiring: bare `pyths-runtime[/stdlib/X]` specifiers -> the repo runtime.
pub(crate) fn rewire(js: &str) -> String {
    let rt = repo_root().join("runtime").join("src");
    let mut out = js.to_string();
    while let Some(i) = out.find("\"pyths-runtime/stdlib/") {
        let start = i + 1;
        let rest = &out[start + "pyths-runtime/stdlib/".len()..];
        let end = rest.find('"').expect("closing quote");
        let module = rest[..end].to_string();
        // the package's `./stdlib/<m>` export is the module facade
        let facade = rt.join("stdlib").join(format!("{module}.facade.js"));
        let url = if facade.exists() {
            file_url(&facade)
        } else {
            file_url(&rt.join("stdlib").join(format!("{module}.js")))
        };
        out.replace_range(start..start + "pyths-runtime/stdlib/".len() + end, &url);
    }
    // #534 C6: the link prologue's routine modules and the never-inline link table / refusal class
    while let Some(i) = out.find("\"pyths-runtime/crm/") {
        let start = i + 1;
        let rest = &out[start + "pyths-runtime/crm/".len()..];
        let end = rest.find('"').expect("closing quote");
        let url = file_url(&rt.join("crm").join(format!("{}.js", &rest[..end])));
        out.replace_range(start..start + "pyths-runtime/crm/".len() + end, &url);
    }
    for m in ["crm_link", "refused"] {
        let url = file_url(&rt.join(format!("{m}.js")));
        out = out.replace(&format!("\"pyths-runtime/{m}\""), &format!("\"{url}\""));
    }
    let index = file_url(&rt.join("index.js"));
    // `import asyncio` binds `pyths-runtime/asyncio` (run.mjs rewires it the same way)
    let asyncio = file_url(&repo_root().join("runtime").join("asyncio.js"));
    out.replace("\"pyths-runtime/asyncio\"", &format!("\"{asyncio}\""))
        .replace("\"pyths-runtime\"", &format!("\"{index}\""))
}

/// Compile through the shipped inline lowering and run under node: `Ok(stdout)` / `Err(why)`.
pub(crate) fn run_inline(src: &str, tag: &str) -> Result<String, String> {
    let module = pyths_parser::parse(src).map_err(|e| format!("parse: {e:?}"))?;
    let out = crate::codegen_inline_checked(&module);
    if !out.errors.is_empty() {
        return Err(format!("codegen: {:?}", out.errors));
    }
    let dir = std::env::temp_dir().join(format!("pyths_jstmp_{}_{tag}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("m.mjs");
    std::fs::write(&path, rewire(&out.js)).unwrap();
    let r = Command::new("node")
        .arg(&path)
        .output()
        .expect("node must be on PATH");
    let _ = std::fs::remove_dir_all(&dir);
    if !r.status.success() {
        let err = String::from_utf8_lossy(&r.stderr);
        return Err(format!(
            "node: {}",
            err.lines().take(6).collect::<Vec<_>>().join(" | ")
        ));
    }
    Ok(String::from_utf8_lossy(&r.stdout).replace("\r\n", "\n"))
}

fn with_family_in_user_ns<T>(fam: &'static str, f: impl FnOnce() -> T) -> T {
    TEMP_IN_USER_NS.with(|c| c.set(Some(fam)));
    let r = f();
    TEMP_IN_USER_NS.with(|c| c.set(None));
    r
}

fn static_family(name: &str) -> &'static str {
    JS_TEMP_FAMILIES
        .iter()
        .copied()
        .find(|f| *f == name)
        .unwrap_or_else(|| panic!("case family `{name}` is not registered in JS_TEMP_FAMILIES"))
}

#[test]
fn every_family_spot_is_cpython_exact_through_the_inline_path() {
    let mut red = Vec::new();
    let mut ran = 0;
    for c in cases().iter().filter(|c| c.run_arm) {
        ran += 1;
        match run_inline(&c.src, &c.family) {
            Ok(out) if out == c.expected => {}
            Ok(out) => red.push(format!(
                "{}: expected {:?}, got {:?}",
                c.family, c.expected, out
            )),
            Err(e) => red.push(format!(
                "{}: expected {:?}, got ERROR {e}",
                c.family, c.expected
            )),
        }
    }
    assert!(
        ran >= 45,
        "the inline arm must cover the run-arm cases (ran {ran})"
    );
    assert!(
        red.is_empty(),
        "SPOTs diverge from CPython 3.14:\n{}",
        red.join("\n")
    );
}

#[test]
fn each_family_mutant_turns_its_reachable_spot_red() {
    let mut vacuous = Vec::new();
    let mut red_count = 0;
    for c in cases().iter().filter(|c| c.run_arm && c.reachable) {
        let fam = static_family(&c.family);
        let tag = format!("{}_mut", c.family);
        match with_family_in_user_ns(fam, || run_inline(&c.src, &tag)) {
            Ok(out) if out == c.expected => vacuous.push(c.family.clone()),
            _ => red_count += 1,
        }
    }
    assert!(
        vacuous.is_empty(),
        "these families' SPOTs stay CPython-exact with the family spelled back in the user \
         namespace -- the SPOT does not reach the temporary (vacuous): {vacuous:?}"
    );
    assert!(
        red_count >= 35,
        "too few reachable SPOTs went RED under their mutant ({red_count})"
    );
}

#[test]
fn the_registry_is_complete_unique_and_prefix_decodable() {
    let mut seen = std::collections::HashSet::new();
    for f in JS_TEMP_FAMILIES {
        assert!(seen.insert(*f), "family `{f}` registered twice");
        assert!(
            !f.is_empty() && f.chars().all(|c| c.is_ascii_alphanumeric() || c == '_'),
            "family `{f}` must be a plain identifier stem"
        );
        assert!(!f.starts_with(|c: char| c.is_ascii_digit()));
    }
    for f in FREE_SUFFIX_FAMILIES {
        assert!(
            JS_TEMP_FAMILIES.contains(f),
            "free-suffix family `{f}` is not registered"
        );
    }
    // A minted `$<family><suffix>` must decode to ONE family: when family A is a proper prefix of
    // family B, A's suffixes are counters (A is not free-suffix) and B continues A with a non-digit.
    for a in JS_TEMP_FAMILIES {
        for b in JS_TEMP_FAMILIES {
            if a != b && b.starts_with(a) {
                assert!(
                    !FREE_SUFFIX_FAMILIES.contains(a) && !FREE_SUFFIX_FAMILIES.contains(b),
                    "free-suffix family `{a}` / `{b}` overlaps another family's spelling"
                );
                let next = b[a.len()..].chars().next().unwrap();
                assert!(
                    !next.is_ascii_digit(),
                    "`${b}..` is ambiguous with `${a}<digits>`"
                );
            }
        }
    }
    let have: std::collections::HashSet<String> = cases().into_iter().map(|c| c.family).collect();
    for f in JS_TEMP_FAMILIES {
        assert!(
            have.contains(*f),
            "family `{f}` has no SPOT in tests/differential/jstmp/cases.json"
        );
    }
    for f in &have {
        assert!(
            JS_TEMP_FAMILIES.contains(&f.as_str()),
            "case family `{f}` is not registered"
        );
    }
    // The `$`-bearing names other authorities own are reserved stems: no family may overlap one.
    let clashes: Vec<String> = JS_TEMP_FAMILIES
        .iter()
        .filter_map(|f| foreign_namespace_clash(f).map(|ns| format!("`{f}` vs `{ns}`")))
        .collect();
    assert!(
        clashes.is_empty(),
        "temporary families overlap a foreign `$` namespace: {clashes:?}"
    );
}

/// The `$`-bearing names minted by OTHER authorities, in the same emitted module as the `$`
/// temporaries. Each one's stem (the spelling without its `$` / `_` decoration) is reserved.
const FOREIGN_DOLLAR_NAMESPACES: &[&str] = &[
    // the engine namespace for synthesised AST names (`engine::ENGINE_NS` on main, K2NS d3d0d288;
    // take the constant itself once this branch is rebased onto it)
    "$pyths_",
    // the WASM glue's own `$`-suffixed parameters (`codegen_wasm/src/bridge.rs::sanitize_glue_param`)
    "__twin$",
    "__a$",
    "__r$",
    "__wasm$",
    "settleCall$",
    // the React Refresh globals the build plugin installs (`--react-refresh`)
    "$RefreshSig$",
    "$RefreshReg$",
];

/// The foreign namespace a family overlaps, if any. A `$`-LEADING foreign name shares our sigil,
/// so a family whose stem is a prefix of the foreign stem (or extends it) could mint, or be read
/// as, that name: `pyths` / `pyths_x` / `Refresh` are refused. A `$`-SUFFIXED foreign name
/// (`__wasm$`) lives in the `__` namespace that our test-fault spelling `__<family><suffix>`
/// uses, so the family may not BE its stem (`wasm` is refused; `wasm_` mints `$wasm_<name>`).
fn foreign_namespace_clash(family: &str) -> Option<&'static str> {
    let core = family.trim_end_matches('_');
    FOREIGN_DOLLAR_NAMESPACES.iter().copied().find(|ns| {
        let stem = ns.trim_matches(|c| c == '$' || c == '_');
        if ns.starts_with('$') {
            core.starts_with(stem) || stem.starts_with(core)
        } else {
            family == stem
        }
    })
}

/// The foreign-namespace assertion's paired negative control: planted families go RED.
#[test]
fn the_foreign_namespace_check_rejects_a_planted_family() {
    for (planted, ns) in [
        ("pyths", "$pyths_"),
        ("pyths_", "$pyths_"),
        ("pyths_tmp", "$pyths_"),
        ("Refresh", "$RefreshSig$"),
        ("RefreshReg", "$RefreshReg$"),
        ("twin", "__twin$"),
        ("wasm", "__wasm$"),
        ("settleCall", "settleCall$"),
    ] {
        assert_eq!(
            foreign_namespace_clash(planted),
            Some(ns),
            "the foreign-namespace check missed the planted family `{planted}`"
        );
    }
    for clean in [
        "pyStar", "pyimp_", "pyModG_", "pykwrest", "wasm_", "r_stop_", "ai", "recv",
    ] {
        assert_eq!(
            foreign_namespace_clash(clean),
            None,
            "false positive on `{clean}`"
        );
    }
}

#[test]
fn js_temp_spells_every_family_in_the_dollar_namespace() {
    for f in JS_TEMP_FAMILIES {
        let n = crate::js_temps::js_temp(f, 3);
        assert_eq!(n, format!("${f}3"));
        // `$` is not a Python identifier character: no user binding or read can spell it
        assert!(n.starts_with('$') && !n[1..].contains('$'), "{n}");
    }
    // the mutant restores the pre-fix spelling for exactly the flipped family
    let n = with_family_in_user_ns("ri_", || {
        (
            crate::js_temps::js_temp("ri_", 0),
            crate::js_temps::js_temp("r_stop_", 0),
        )
    });
    assert_eq!(n, ("__ri_0".to_string(), "$r_stop_0".to_string()));
}

// ---- 4. the structural scan ------------------------------------------------------------------

/// The emitter sources the scan covers (every file that writes JS binding names).
const SCANNED: &[&str] = &[
    "crates/pyths_codegen_js/src/emit.rs",
    "crates/pyths_codegen_js/src/react.rs",
    "crates/pyths_codegen_js/src/method_table.rs",
    "crates/pyths_codegen_js/src/method_lowering.rs",
    "crates/pyths_codegen_js/src/lowering_table.rs",
    "crates/pyths_codegen_js/src/builtins.rs",
    "crates/pyths_codegen_js/src/fast_entries.rs",
    "crates/pyths_codegen_js/src/captured_global_rename.rs",
    "crates/pyths_codegen_js/src/dts.rs",
    "crates/pyths_codegen_js/src/lib.rs",
    "crates/pyths_codegen_js/src/module_sink.rs",
    "crates/pyths_cli/src/commands/bundle.rs",
];

/// The `__` names a normal (non-raw) emitter literal may BIND: the runtime / inline-runtime
/// namespace (module-level helpers, imported or inlined -- not temporaries; see
/// kg_consult/KG_CONSULT_jstmp.md, family "runtime namespace"), and the locals of the
/// compiler-authored helper bodies (no user code runs in them).
const BINDING_ALLOW: &[&str] = &[
    // inline-runtime helpers (module-level; `function __x` / `const __x` in the inline prelude)
    "__reqNum",
    "__boolNum",
    "__arithNumOk",
    "__isFloat",
    "__fixedHalfEven",
    "__seqLt",
    "__complexFmtPart",
    "__complexRepr",
    "__toComplex",
    "__reqBitInt",
    "__roundBigNeg",
    "__ucdPrintable",
    "__binOpTypeError",
    "__zde",
    "__numeric",
    "__f",
    "__intTrueDiv",
    "__toBig",
    "__fits32",
    "__asBig",
    "__bigNorm",
    "__bitIntOk",
    "__plainD",
    "__MAX_SAFE",
    "__norm",
    "__mulRepCount",
    "__reqArithNum",
    "__arithTypeErr",
    "__ofe",
    "__intBin",
    // helper-body locals
    "__r",
    "__m",
    "__t",
];

#[derive(Debug, Clone, Copy, PartialEq)]
enum Lit {
    Normal,
    Raw,
}

/// The string literals of a Rust source (comments skipped), each with its kind, its line, and
/// whether it is the format string of a `format!` / `write!` / `writeln!` / `format_args!` call.
fn literals(src: &str) -> Vec<(Lit, usize, bool, String)> {
    let b = src.as_bytes();
    let mut out = Vec::new();
    let mut i = 0;
    let mut line = 1;
    while i < b.len() {
        let c = b[i];
        if c == b'\n' {
            line += 1;
            i += 1;
            continue;
        }
        if c == b'/' && b.get(i + 1) == Some(&b'/') {
            while i < b.len() && b[i] != b'\n' {
                i += 1;
            }
            continue;
        }
        if c == b'/' && b.get(i + 1) == Some(&b'*') {
            i += 2;
            while i + 1 < b.len() && !(b[i] == b'*' && b[i + 1] == b'/') {
                if b[i] == b'\n' {
                    line += 1;
                }
                i += 1;
            }
            i += 2;
            continue;
        }
        if c == b'\'' {
            // a char literal (`'"'`, `'\''`, `'\u{0}'`) or a lifetime
            if b.get(i + 1) == Some(&b'\\') {
                let mut j = i + 2;
                while j < b.len() && b[j] != b'\'' {
                    j += 1;
                }
                i = j + 1;
            } else if b.get(i + 2) == Some(&b'\'') {
                i += 3;
            } else {
                i += 1;
            }
            continue;
        }
        let is_fmt = |start: usize| {
            let before = src[..start].trim_end();
            let before = before.strip_suffix('(').unwrap_or(before);
            ["format!", "write!", "writeln!", "format_args!"]
                .iter()
                .any(|m| before.ends_with(m))
                || (before.ends_with(',')
                    && ["write!(", "writeln!("]
                        .iter()
                        .any(|m| before.rfind(m).is_some_and(|k| !before[k..].contains('\n'))))
        };
        if c == b'r'
            && (b.get(i + 1) == Some(&b'#') || b.get(i + 1) == Some(&b'"'))
            && (i == 0 || !(b[i - 1].is_ascii_alphanumeric() || b[i - 1] == b'_'))
        {
            let mut j = i + 1;
            let mut hashes = 0;
            while b.get(j) == Some(&b'#') {
                hashes += 1;
                j += 1;
            }
            if b.get(j) == Some(&b'"') {
                let close: String = std::iter::once('"')
                    .chain(std::iter::repeat_n('#', hashes))
                    .collect();
                let body_start = j + 1;
                let end = src[body_start..]
                    .find(&close)
                    .map(|k| body_start + k)
                    .unwrap_or(b.len());
                let body = &src[body_start..end];
                out.push((Lit::Raw, line, is_fmt(i), body.to_string()));
                line += body.matches('\n').count();
                i = end + close.len();
                continue;
            }
        }
        if c == b'"' {
            let start = i;
            let mut j = i + 1;
            let mut s = String::new();
            while j < b.len() && b[j] != b'"' {
                if b[j] == b'\\' {
                    s.push(b[j] as char);
                    j += 1;
                }
                if b[j] == b'\n' {
                    line += 1;
                }
                s.push(b[j] as char);
                j += 1;
            }
            out.push((Lit::Normal, line, is_fmt(start), s));
            i = j + 1;
            continue;
        }
        i += 1;
    }
    out
}

fn ident_at(s: &str, k: usize) -> &str {
    let rest = &s[k..];
    let n = rest
        .char_indices()
        .find(|(_, c)| !(c.is_ascii_alphanumeric() || *c == '_'))
        .map(|(i, _)| i)
        .unwrap_or(rest.len());
    &rest[..n]
}

/// Each `__<ident>` token of a literal (not preceded by an identifier character or `$`), with its
/// byte offset.
fn dunder_tokens(s: &str) -> Vec<(usize, String)> {
    let mut out = Vec::new();
    let bytes = s.as_bytes();
    let mut k = 0;
    while let Some(off) = s[k..].find("__") {
        let at = k + off;
        let prev_ok = at == 0 || {
            let p = bytes[at - 1];
            !(p.is_ascii_alphanumeric() || p == b'_' || p == b'$')
        };
        let id = ident_at(s, at);
        if prev_ok && id.len() > 2 && id.as_bytes()[2].is_ascii_alphabetic() {
            out.push((at, id.to_string()));
            k = at + id.len();
        } else {
            k = at + 2;
        }
    }
    out
}

fn is_dunder(id: &str) -> bool {
    id.len() > 4 && id.ends_with("__")
}

/// The family whose pre-fix spelling `id` is (`__<family><digits>` / free-suffix `__<family>..`).
fn family_spelling(id: &str) -> Option<&'static str> {
    let x = id.strip_prefix("__")?;
    JS_TEMP_FAMILIES.iter().copied().find(|f| {
        x.strip_prefix(f).is_some_and(|rest| {
            rest.chars().all(|c| c.is_ascii_digit())
                || (FREE_SUFFIX_FAMILIES.contains(f) && !rest.is_empty())
        })
    })
}

fn binding_allowed(id: &str) -> bool {
    BINDING_ALLOW.contains(&id) || crate::emit::EMITTABLE_RUNTIME_SYMBOLS.contains(&id)
}

/// The scan of ONE source text: every violation as `line: why`.
fn scan(src: &str) -> Vec<String> {
    let src = src.replace("\r\n", "\n");
    // the in-file test module is out of scope (the first top-level `#[cfg(test)] mod`)
    let code = match src.find("\n#[cfg(test)]\nmod ") {
        Some(k) => &src[..k],
        None => &src[..],
    };
    let mut bad = Vec::new();
    for (kind, line, fmt, s) in literals(code) {
        for (at, id) in dunder_tokens(&s) {
            let (pre, after) = (&s[..at], &s[at + id.len()..]);
            // a property name (`x.__c`, `obj.__an`) is not a binding; a spread (`...__x`) is
            if pre.ends_with('.') && !pre.ends_with("...") {
                continue;
            }
            if is_dunder(&id) {
                continue;
            }
            // (a) a registered family spelled in the user namespace
            if let Some(f) = family_spelling(&id) {
                bad.push(format!(
                    "{line}: `{id}` spells temporary family `{f}` in the user namespace"
                ));
                continue;
            }
            // (b) a minted name: `format!("__<ident>{...}")`
            if fmt && after.starts_with('{') && !after.starts_with("{{") {
                bad.push(format!(
                    "{line}: `format!(\"{id}{{..}}\")` mints a name in the user namespace"
                ));
                continue;
            }
            // (c) JS binding syntax over a `__` name outside the runtime namespace
            if kind == Lit::Normal && !binding_allowed(&id) {
                let pre_t = pre.trim_end();
                let a = after.trim_start();
                let keyword = pre.ends_with(' ')
                    && ["let", "const", "var", "function", "function*"]
                        .iter()
                        .any(|kw| {
                            pre_t.ends_with(kw)
                                && !pre_t[..pre_t.len() - kw.len()]
                                    .ends_with(|c: char| c.is_ascii_alphanumeric() || c == '_')
                        });
                let catch = pre_t.ends_with("catch (") || pre_t.ends_with("catch(");
                let rest = pre.ends_with("...");
                let arrow = a.starts_with("=>")
                    || (pre_t.ends_with('(')
                        && a.starts_with(')')
                        && a[1..].trim_start().starts_with("=>"));
                let binds = keyword || catch || rest || arrow;
                if binds {
                    bad.push(format!(
                        "{line}: `{id}` is bound by emitted JS outside the `$` namespace"
                    ));
                }
            }
        }
    }
    bad
}

/// ADVISORY (not a gate): the `js_temp("<family>", ..)` literal calls of a source whose family is
/// not registered. The binding check is `js_temp`'s own release `assert!` at the constructor, which
/// also sees a computed family; this report only points at a likely call site early.
fn advisory_unregistered_families(src: &str) -> Vec<String> {
    js_temp_literal_families(&src.replace("\r\n", "\n"))
        .into_iter()
        .filter(|(_, fam)| !JS_TEMP_FAMILIES.contains(&fam.as_str()))
        .map(|(line, fam)| {
            format!("{line}: `js_temp(\"{fam}\", ..)` names a family not in JS_TEMP_FAMILIES")
        })
        .collect()
}

/// The family literal of every `js_temp("<family>"` call in a source (comment lines skipped),
/// with its line.
fn js_temp_literal_families(code: &str) -> Vec<(usize, String)> {
    const CALL: &str = "js_temp(";
    let mut out = Vec::new();
    let mut k = 0;
    while let Some(off) = code[k..].find(CALL) {
        let at = k + off;
        k = at + CALL.len();
        let prev_ident = code[..at]
            .chars()
            .next_back()
            .is_some_and(|c| c.is_ascii_alphanumeric() || c == '_');
        let line_start = code[..at].rfind('\n').map_or(0, |i| i + 1);
        if prev_ident || code[line_start..at].trim_start().starts_with("//") {
            continue;
        }
        let args = code[k..].trim_start();
        let Some(lit) = args.strip_prefix('"') else {
            continue; // a non-literal family is checked by `js_temp`'s own assert
        };
        let fam: String = lit.chars().take_while(|c| *c != '"').collect();
        out.push((code[..at].matches('\n').count() + 1, fam));
    }
    out
}

#[test]
fn no_emitter_source_spells_a_temporary_in_the_user_namespace() {
    let root = repo_root();
    let mut bad = Vec::new();
    let mut called = std::collections::BTreeSet::new();
    let mut advisory = Vec::new();
    for rel in SCANNED {
        let text = std::fs::read_to_string(root.join(rel)).unwrap_or_else(|e| panic!("{rel}: {e}"));
        for v in scan(&text) {
            bad.push(format!("{rel}:{v}"));
        }
        advisory.extend(
            advisory_unregistered_families(&text)
                .into_iter()
                .map(|v| format!("{rel}:{v}")),
        );
        called.extend(js_temp_literal_families(&text).into_iter().map(|(_, f)| f));
    }
    // ADVISORY (#668: the list is checked at `js_temp` itself, in every build): unregistered literal
    // families, and registered families with no literal call site in the scanned sources.
    let unused: Vec<&str> = JS_TEMP_FAMILIES
        .iter()
        .copied()
        .filter(|f| !called.contains(*f))
        .collect();
    if !advisory.is_empty() || !unused.is_empty() {
        eprintln!("advisory: unregistered literal families {advisory:?}; registered families with no literal call site {unused:?}");
    }
    assert!(
        bad.is_empty(),
        "compiler temporaries must be minted by js_temps::js_temp (the `$` namespace):\n{}",
        bad.join("\n")
    );
}

/// The scan's paired negative control: one planted snippet per rule turns it RED; the same
/// snippets routed through the authority stay green.
#[test]
fn the_structural_scan_rejects_each_planted_shape() {
    let planted = [
        ("a: family spelling", "let ri = format!(\"__ri_{}\", k);"),
        ("a: literal family", "self.write(\"throw __exc;\");"),
        (
            "a: raw literal family",
            "self.write(r#\"let __for_broke_0 = false;\"#);",
        ),
        ("b: minted name", "let t = format!(\"__brandnew{}\", n);"),
        ("c: let binding", "self.write(\"let __scratch = 0;\");"),
        ("c: catch binding", "self.writeln(\"} catch (__err) {\");"),
        ("c: arrow param", "self.write(\".map(__y => __y + 1)\");"),
        ("c: paren arrow", "self.write(\"((__q) => __q)(\");"),
        ("c: rest param", "self.write(\"...__restp\");"),
    ];
    // the advisory report still finds an unregistered literal family (both call spellings)
    for snippet in [
        "let t = js_temp(\"bogus\", 0);",
        "let t = crate::js_temps::js_temp(\n        \"bogus\",\n        0,\n    );",
    ] {
        let src = format!("fn f() {{\n    {snippet}\n}}\n");
        assert_eq!(advisory_unregistered_families(&src).len(), 1, "{snippet}");
    }
    for (why, snippet) in planted {
        let src = format!("fn f() {{\n    {snippet}\n}}\n");
        assert!(
            !scan(&src).is_empty(),
            "the scan missed the planted shape `{why}`: {snippet}"
        );
    }
    let clean = [
        "let ri = crate::js_temps::js_temp(\"ri_\", k);",
        "self.write(&format!(\"throw {};\", crate::js_temps::js_temp(\"exc\", \"\")));",
        "self.need_runtime(\"__pyNormExc\"); self.write(\"__pyNormExc(\");",
        "self.write(\"x.__name__\");",
        "// a comment naming __ri_0 and `let __scratch` is not code",
        "// a comment naming js_temp(\"bogus\", 0) is not a call",
        "let t = my_js_temp(\"bogus\", 0);",
    ];
    for snippet in clean {
        let src = format!("fn f() {{\n    {snippet}\n}}\n");
        assert!(
            scan(&src).is_empty(),
            "false positive on `{snippet}`: {:?}",
            scan(&src)
        );
    }
}
