//! V-B11 (spec 15-10-26-lib-bigint-completion, requirements D2 / I6): the HARD decimal-conversion
//! census. Every site in the runtime sources (runtime/src/**/*.js, non-test; the pip copy is a byte
//! mirror refreshed at release) and in the codegen inline mirror (the `r#"..."#` raw strings of
//! src/emit.rs) that may turn an int into decimal text or decimal text into an int either calls the
//! I6 authority pair (`__pyIntToDec` / `__pyIntFromDec` / `__pyIntTextLimit`) on the same line, or is
//! listed in tests/differential/bigint/conversion_census_allow.json with a registered reason. A new
//! site, or an edited allowlisted line, is RED until classified; a stale allowlist entry is RED too.
//!
//! The pattern set and the site keys are the SAME as tests/differential/bigint/conversion_census.py
//! (its REPORT mode lists them): `tostring` (radix-less / radix-10 `.toString()`), `string`
//! (`String(`), `parseint` (`parseInt(`), `bigint` (`BigInt(` of a non-literal), `numtext` (`Number(`
//! of a text-named operand). Template interpolation is not statically typable; V-B5 covers it
//! behaviourally.
//!
//! Paired control (in-test): the matcher must flag the json encoder's pre-I6 shape
//! (`BigInt(v).toString()`) as an unclassified site.

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

const AUTHORITY: [&str; 3] = ["__pyIntToDec", "__pyIntFromDec", "__pyIntTextLimit"];
const TEXT_NAMES: [&str; 7] = ["s", "str", "text", "tok", "token", "digits", "src"];

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn is_ident(c: char) -> bool {
    c.is_ascii_alphanumeric() || c == '_' || c == '$'
}

/// The census.py `_strip_comment`: a comment line is empty; a trailing ` // ` comment is dropped.
fn strip_comment(line: &str) -> String {
    let t = line.trim();
    if t.starts_with("//") || t.starts_with('*') || t.starts_with("/*") {
        return String::new();
    }
    let b: Vec<char> = line.chars().collect();
    for i in 1..b.len().saturating_sub(2) {
        if b[i] == '/' && b[i + 1] == '/' && b[i - 1].is_whitespace() && b[i + 2].is_whitespace() {
            return b[..i - 1].iter().collect();
        }
    }
    line.to_string()
}

fn prev_char(s: &str, at: usize) -> Option<char> {
    s[..at].chars().next_back()
}

/// All (pattern, count) hits of one (comment-stripped) line.
fn hits(line: &str) -> Vec<&'static str> {
    let mut out = Vec::new();
    let mut find = |needle: &str, f: &mut dyn FnMut(usize) -> bool, name: &'static str| {
        let mut from = 0;
        while let Some(p) = line[from..].find(needle) {
            let at = from + p;
            if f(at) {
                out.push(name);
            }
            from = at + needle.len();
        }
    };
    find(
        ".toString(",
        &mut |at| {
            let rest = line[at + ".toString(".len()..].trim_start();
            rest.starts_with(')')
                || (rest.starts_with("10") && rest[2..].trim_start().starts_with(')'))
        },
        "tostring",
    );
    // the same conversion invoked through the trusted call primitive: `__pyFnCall(__pyExcHost(x.toString), x)` (no
    // radix) or `..., x, 10)`; the first argument after the method is the receiver
    find(
        ".toString), ",
        &mut |at| {
            let routed = line[..at]
                .rfind("__pyExcHost(")
                .is_some_and(|h| !line[h + "__pyExcHost(".len()..at].contains(['(', ')', ',']));
            if !routed {
                return false;
            }
            let rest = &line[at + ".toString), ".len()..];
            let args = rest.split(')').next().unwrap_or("");
            match args.split_once(',') {
                None => true,
                Some((_, radix)) => radix.trim() == "10",
            }
        },
        "tostring",
    );
    find(
        "String(",
        &mut |at| !matches!(prev_char(line, at), Some(c) if is_ident(c) || c == '.'),
        "string",
    );
    find(
        "parseInt(",
        &mut |at| !matches!(prev_char(line, at), Some(c) if is_ident(c)),
        "parseint",
    );
    find(
        "BigInt(",
        &mut |at| {
            if matches!(prev_char(line, at), Some(c) if is_ident(c) || c == '.') {
                return false;
            }
            let rest = line[at + "BigInt(".len()..].trim_start();
            let digits: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
            digits.is_empty() || !rest[digits.len()..].trim_start().starts_with(')')
        },
        "bigint",
    );
    find(
        "Number(",
        &mut |at| {
            if matches!(prev_char(line, at), Some(c) if is_ident(c) || c == '.') {
                return false;
            }
            let rest = line[at + "Number(".len()..].trim_start();
            TEXT_NAMES.iter().any(|n| {
                rest.starts_with(n) && {
                    let r = rest[n.len()..].trim_start();
                    r.starts_with(',') || r.starts_with(')')
                }
            })
        },
        "numtext",
    );
    out
}

fn js_files(dir: &Path, out: &mut Vec<PathBuf>) {
    for e in std::fs::read_dir(dir).expect("read_dir") {
        let p = e.expect("entry").path();
        if p.is_dir() {
            if p.file_name().is_some_and(|n| n == "fixtures") {
                continue;
            }
            js_files(&p, out);
        } else if p.extension().is_some_and(|x| x == "js")
            && !p
                .file_name()
                .unwrap()
                .to_string_lossy()
                .ends_with(".test.js")
        {
            out.push(p);
        }
    }
}

/// (key, authority?) for every site; key = `file::pattern::<the stripped raw line, 240 chars>`.
fn census() -> Vec<(String, bool)> {
    let root = repo();
    let mut files = Vec::new();
    js_files(&root.join("runtime/src"), &mut files);
    files.sort();
    let mut sources: Vec<(String, Vec<String>)> = files
        .iter()
        .map(|p| {
            let rel = p
                .strip_prefix(&root)
                .unwrap()
                .to_string_lossy()
                .replace('\\', "/");
            let rel = rel.trim_start_matches("./").to_string();
            let text = std::fs::read_to_string(p).expect("read js");
            (rel, text.lines().map(str::to_string).collect())
        })
        .collect();
    let emit =
        std::fs::read_to_string(root.join("crates/pyths_codegen_js/src/emit.rs")).expect("emit.rs");
    let mut inline = Vec::new();
    let mut rest = emit.as_str();
    while let Some(s) = rest.find("r#\"") {
        let body = &rest[s + 3..];
        let Some(e) = body.find("\"#") else { break };
        inline.extend(body[..e].lines().map(str::to_string));
        rest = &body[e + 2..];
    }
    sources.push((
        "crates/pyths_codegen_js/src/emit.rs#inline".to_string(),
        inline,
    ));
    let mut sites = Vec::new();
    for (rel, lines) in &sources {
        for raw in lines {
            let line = strip_comment(raw);
            if line.is_empty() {
                continue;
            }
            let auth = AUTHORITY.iter().any(|a| line.contains(a));
            let text: String = raw.trim().chars().take(240).collect();
            for pat in hits(&line) {
                sites.push((format!("{rel}::{pat}::{text}"), auth));
            }
        }
    }
    sites
}

fn allowlist() -> (BTreeMap<String, String>, BTreeSet<String>) {
    let p = repo().join("tests/differential/bigint/conversion_census_allow.json");
    let v: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(p).expect("allowlist")).expect("json");
    let sites = v["sites"]
        .as_object()
        .expect("sites")
        .iter()
        .map(|(k, r)| (k.clone(), r.as_str().expect("reason code").to_string()))
        .collect();
    let reasons = v["reasons"]
        .as_object()
        .expect("reasons")
        .keys()
        .cloned()
        .collect();
    (sites, reasons)
}

#[test]
fn every_decimal_conversion_site_is_the_authority_or_classified() {
    let sites = census();
    assert!(
        sites.len() > 50,
        "census looks wrong: only {} sites",
        sites.len()
    );
    let (allow, reasons) = allowlist();
    let mut seen = BTreeSet::new();
    let mut red = Vec::new();
    for (key, auth) in &sites {
        if *auth {
            continue;
        }
        match allow.get(key) {
            Some(r) => {
                seen.insert(key.clone());
                if !reasons.contains(r) {
                    red.push(format!("allowlist reason {r:?} is not registered: {key}"));
                }
            }
            None => red.push(format!("unclassified decimal-conversion site: {key}")),
        }
    }
    for k in allow.keys() {
        if !seen.contains(k) {
            red.push(format!(
                "stale allowlist entry (line gone or now through the authority): {k}"
            ));
        }
    }
    assert!(
        red.is_empty(),
        "V-B11 census RED ({}):\n{}\nRoute the conversion through the I6 authority pair \
         (__pyIntToDec / __pyIntFromDec / __pyIntTextLimit) or classify it in \
         tests/differential/bigint/conversion_census_allow.json with a reason.",
        red.len(),
        red.join("\n")
    );
}

#[test]
fn census_control_flags_the_pre_i6_encoder_shape() {
    // the json.js encoder's shape before I6: an int converted with a direct toString()
    let bad = "    if (typeof v === \"bigint\") return BigInt(v).toString();";
    let h = hits(&strip_comment(bad));
    assert!(
        h.contains(&"tostring") && h.contains(&"bigint"),
        "matcher missed the pre-I6 shape: {h:?}"
    );
    let key = format!("runtime/src/stdlib/json.js::tostring::{}", bad.trim());
    let (allow, _) = allowlist();
    assert!(
        !allow.contains_key(&key),
        "the pre-I6 shape must never be allowlisted"
    );
    // and a line through the authority is not a site to classify
    let good = "    if (typeof v === \"bigint\") return __pyIntToDec(v);";
    assert!(AUTHORITY.iter().any(|a| good.contains(a)));
}
