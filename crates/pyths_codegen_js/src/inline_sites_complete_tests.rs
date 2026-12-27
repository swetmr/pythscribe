//! #730 r5: the output check's allow-list (`inline_global_sites.txt`) is complete for EVERY text the compiler can
//! write into the program part of a single-file module, shown by the build, not by the programs a corpus contains.
//!
//! The check (`inline_name_sink::check`) refuses a reference to a renamed binding's spelling unless its site is on
//! the list. A compiler text that reads a JS global the program can bind (`Promise.reject` in the #448 import
//! helper, `Infinity` in a float constant) must be listed, or the check refuses a program for text the compiler
//! wrote. This test enumerates the texts where they are defined:
//! * the whole helpers written into the program part (`finish_layout`'s preamble pieces), called here by name;
//! * every string literal of this crate's non-test source: the templates every emitter site formats, with each
//!   `{..}` format hole read as a neutral identifier and `{{` / `}}` unescaped (and the literal as written, too).
//!
//! It runs the check's own judge ([`inline_name_sink::hits`]) over each with EVERY spelling an inline emission can
//! rename treated as renamed ([`reserved::enter_inline_emission`] over every JS global and every prelude name).
//! A hit whose site is not on the list fails the test with the text's name. A literal that is never written into
//! a module's program part (a Rust match pattern or table key, a diagnostic, the inline runtime's own text, a
//! `.d.ts` type) is on `inline_literal_review.txt` with its reason, so a NEW literal with a hit fails until a
//! reviewer lists its site or records why it is not emitted.

use crate::inline_name_sink::{hits, inline_global_sites};
use crate::reserved;
use std::collections::{BTreeSet, HashSet};

const REVIEW: &str = include_str!("inline_literal_review.txt");

/// Every spelling an inline emission can rename: what `enter_inline_emission` escapes when a program binds every
/// JS global of the inline runtime and every identifier of the prelude sources at module level.
fn renamable() -> HashSet<String> {
    let mut cands: BTreeSet<String> = reserved::inline_runtime_globals()
        .iter()
        .map(|s| s.to_string())
        .collect();
    cands.extend(reserved::inline_runtime_top_level_names().iter().cloned());
    for src in crate::emit::JsCodegen::inline_prelude_sources() {
        cands.extend(
            src.split(|c: char| !(c.is_alphanumeric() || c == '_' || c == '$'))
                .filter(|w| !w.is_empty())
                .map(str::to_string),
        );
    }
    let _g = reserved::enter_inline_emission(cands.iter());
    reserved::inline_escaped_names()
}

/// The string literals of Rust source `src` (normal, byte and raw), each with its 1-based line and its value,
/// leaving out those inside a `#[cfg(test)] mod .. { .. }` block.
fn rust_string_literals(src: &str) -> Vec<(usize, String)> {
    let (lits, masked) = rust_string_literals_masked(src);
    // the `#[cfg(test)] mod` blocks, found in the source with every literal and comment blanked
    let m: Vec<char> = masked.chars().collect();
    let mut test_lines: Vec<(usize, usize)> = Vec::new();
    let text: String = m.iter().collect();
    for (b, _) in text.match_indices("#[cfg(test)]") {
        let at = text[..b].chars().count();
        let rest: String = m[at + 12..].iter().take(4000).collect();
        let mut t = rest.trim_start();
        // further attributes of the item (`#[allow(..)]`)
        while let Some(a) = t.strip_prefix("#[") {
            t = a.split_once(']').map_or("", |(_, r)| r).trim_start();
        }
        let Some(after) = ["mod ", "pub mod ", "pub(crate) mod "]
            .iter()
            .find_map(|p| t.strip_prefix(p))
        else {
            continue;
        };
        // a `mod name { .. }` block (not a `mod name;` declaration)
        if after.chars().find(|c| *c == '{' || *c == ';') == Some('{') {
            let open = (at..m.len()).find(|&k| m[k] == '{').unwrap();
            let mut depth = 0usize;
            let mut close = m.len();
            for (k, c) in m.iter().enumerate().skip(open) {
                match c {
                    '{' => depth += 1,
                    '}' => {
                        depth -= 1;
                        if depth == 0 {
                            close = k;
                            break;
                        }
                    }
                    _ => {}
                }
            }
            let line_of = |k: usize| m[..k].iter().filter(|c| **c == '\n').count() + 1;
            test_lines.push((line_of(at), line_of(close)));
        }
    }
    lits.into_iter()
        .filter(|(l, _)| !test_lines.iter().any(|&(a, b)| a <= *l && *l <= b))
        .collect()
}

/// The lexer of [`rust_string_literals`]: the literals, and the source with every literal and comment blanked
/// (newlines kept).
fn rust_string_literals_masked(src: &str) -> (Vec<(usize, String)>, String) {
    let cs: Vec<char> = src.chars().collect();
    let n = cs.len();
    let mut out = Vec::new();
    let mut blank: Vec<(usize, usize)> = Vec::new();
    let mut line = 1usize;
    let mut i = 0usize;
    let bump = |line: &mut usize, c: char| {
        if c == '\n' {
            *line += 1
        }
    };
    while i < n {
        let c = cs[i];
        // comments
        if c == '/' && i + 1 < n && cs[i + 1] == '/' {
            let a = i;
            while i < n && cs[i] != '\n' {
                i += 1;
            }
            blank.push((a, i));
            continue;
        }
        if c == '/' && i + 1 < n && cs[i + 1] == '*' {
            let a = i;
            let mut depth = 0usize;
            while i < n {
                if cs[i] == '/' && i + 1 < n && cs[i + 1] == '*' {
                    depth += 1;
                    i += 2;
                } else if cs[i] == '*' && i + 1 < n && cs[i + 1] == '/' {
                    depth -= 1;
                    i += 2;
                    if depth == 0 {
                        break;
                    }
                } else {
                    bump(&mut line, cs[i]);
                    i += 1;
                }
            }
            blank.push((a, i));
            continue;
        }
        let ident_before = i > 0 && (cs[i - 1].is_alphanumeric() || cs[i - 1] == '_');
        // raw strings: r"..", r#".."#, br".."
        if !ident_before && (c == 'r' || (c == 'b' && i + 1 < n && cs[i + 1] == 'r')) {
            let mut k = if c == 'b' { i + 2 } else { i + 1 };
            let mut hashes = 0usize;
            while k < n && cs[k] == '#' {
                hashes += 1;
                k += 1;
            }
            if k < n && cs[k] == '"' {
                let start_line = line;
                let mut j = k + 1;
                let mut val = String::new();
                loop {
                    if cs[j] == '"' && (0..hashes).all(|h| j + 1 + h < n && cs[j + 1 + h] == '#') {
                        break;
                    }
                    bump(&mut line, cs[j]);
                    val.push(cs[j]);
                    j += 1;
                }
                out.push((start_line, val));
                blank.push((i, j + 1 + hashes));
                i = j + 1 + hashes;
                continue;
            }
        }
        // char literals and lifetimes
        if c == '\'' {
            if i + 1 < n && cs[i + 1] == '\\' {
                let mut j = i + 2;
                while j < n && cs[j] != '\'' {
                    j += 1;
                }
                i = j + 1;
            } else if i + 2 < n && cs[i + 2] == '\'' {
                bump(&mut line, cs[i + 1]);
                i += 3;
            } else {
                i += 1;
            }
            continue;
        }
        if c == '"' {
            let start_line = line;
            let mut j = i + 1;
            let mut val = String::new();
            while cs[j] != '"' {
                if cs[j] == '\\' {
                    let e = cs[j + 1];
                    match e {
                        'n' => val.push('\n'),
                        't' => val.push('\t'),
                        'r' => val.push('\r'),
                        '0' => val.push('\0'),
                        '\n' => {
                            line += 1;
                            j += 2;
                            while j < n && cs[j].is_whitespace() {
                                bump(&mut line, cs[j]);
                                j += 1;
                            }
                            continue;
                        }
                        'x' => {
                            let h: String = cs[j + 2..j + 4].iter().collect();
                            val.push(char::from(u8::from_str_radix(&h, 16).unwrap()));
                            j += 4;
                            continue;
                        }
                        'u' => {
                            let close = (j..n).find(|&k| cs[k] == '}').unwrap();
                            let h: String = cs[j + 3..close].iter().collect();
                            val.push(char::from_u32(u32::from_str_radix(&h, 16).unwrap()).unwrap());
                            j = close + 1;
                            continue;
                        }
                        other => val.push(other),
                    }
                    j += 2;
                    continue;
                }
                bump(&mut line, cs[j]);
                val.push(cs[j]);
                j += 1;
            }
            out.push((start_line, val));
            blank.push((i, j + 1));
            i = j + 1;
            continue;
        }
        bump(&mut line, c);
        i += 1;
    }
    let mut masked = cs.clone();
    for (a, b) in blank {
        for c in masked.iter_mut().take(b.min(n)).skip(a) {
            if *c != '\n' {
                *c = ' ';
            }
        }
    }
    (out, masked.into_iter().collect())
}

/// A literal as the module text it formats: each `{..}` format hole a neutral identifier, `{{` / `}}` unescaped.
fn as_template(lit: &str) -> String {
    let cs: Vec<char> = lit.chars().collect();
    let mut out = String::new();
    let mut i = 0;
    while i < cs.len() {
        match cs[i] {
            '{' if cs.get(i + 1) == Some(&'{') => {
                out.push('{');
                i += 2;
            }
            '}' if cs.get(i + 1) == Some(&'}') => {
                out.push('}');
                i += 2;
            }
            '{' => {
                let close = (i + 1..cs.len().min(i + 48)).find(|&k| cs[k] == '}');
                let hole = close.map(|k| cs[i + 1..k].iter().collect::<String>());
                let is_hole = hole.as_deref().is_some_and(|h| {
                    let (arg, _spec) = h.split_once(':').unwrap_or((h, ""));
                    arg.chars()
                        .all(|c| c.is_alphanumeric() || c == '_' || c == '.')
                        && !h.contains(['{', ' ', ';', '\n'])
                });
                if is_hole {
                    out.push_str("__h");
                    i = close.unwrap() + 1;
                } else {
                    out.push('{');
                    i += 1;
                }
            }
            c => {
                out.push(c);
                i += 1;
            }
        }
    }
    out
}

/// The sites of `text` the check would refuse with every renamable spelling renamed (a fragment that does not
/// tokenize as written is read again with its quote and slash characters as spaces: more of it is judged as code).
fn refused_sites(text: &str, renamed: &HashSet<String>, sites: &HashSet<&str>) -> BTreeSet<String> {
    let found = hits(text, renamed, sites).or_else(|_| {
        let plain: String = text
            .chars()
            .map(|c| {
                if matches!(c, '"' | '\'' | '`' | '/') {
                    ' '
                } else {
                    c
                }
            })
            .collect();
        hits(&plain, renamed, sites)
    });
    match found {
        Ok(h) => h.into_iter().map(|h| h.site).collect(),
        Err(why) => panic!("a compiler text the check cannot tokenize ({why}):\n{text}"),
    }
}

/// The key of a literal on the review list: its first 48 characters, newlines and tabs written `\n` / `\t`.
fn head(lit: &str) -> String {
    lit.chars()
        .take(48)
        .collect::<String>()
        .replace('\n', "\\n")
        .replace('\t', "\\t")
}

/// The reviewed literals: (file, site, literal head) -> reason.
fn review() -> HashSet<(String, String, String)> {
    REVIEW
        .lines()
        .filter(|l| !l.trim().is_empty() && !l.starts_with('#'))
        .map(|l| {
            let f: Vec<&str> = l.split('\t').collect();
            assert!(
                f.len() == 4 && !f[3].trim().is_empty(),
                "inline_literal_review.txt: `file<TAB>site<TAB>literal head<TAB>reason`: {l}"
            );
            (f[0].to_string(), f[1].to_string(), f[2].to_string())
        })
        .collect()
}

/// Every refused site of every literal of the crate's non-test source: (file, line, site, literal).
/// One refused site of a literal: (file, line, site, literal).
type Finding = (String, usize, String, String);

/// Also counts (files, literals, literals whose every renamable reference is at a listed site).
fn literal_findings(
    renamed: &HashSet<String>,
    sites: &HashSet<&str>,
) -> (Vec<Finding>, [usize; 3]) {
    let mut n = [0usize; 3];
    let none: HashSet<&str> = HashSet::new();
    let dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
    let mut files: Vec<_> = std::fs::read_dir(&dir)
        .unwrap()
        .map(|e| e.unwrap().path())
        .filter(|p| p.extension().is_some_and(|x| x == "rs"))
        .collect();
    files.sort();
    let mut out = Vec::new();
    for p in files {
        let name = p.file_name().unwrap().to_string_lossy().to_string();
        if name.ends_with("_tests.rs") || name.ends_with("_controls.rs") {
            continue;
        }
        let src = std::fs::read_to_string(&p).unwrap();
        n[0] += 1;
        for (line, lit) in rust_string_literals(&src) {
            n[1] += 1;
            let mut found = refused_sites(&lit, renamed, sites);
            let t = as_template(&lit);
            if t != lit {
                found.extend(refused_sites(&t, renamed, sites));
            }
            if found.is_empty() && !refused_sites(&t, renamed, &none).is_empty() {
                n[2] += 1;
            }
            for s in found {
                out.push((name.clone(), line, s, lit.clone()));
            }
        }
    }
    (out, n)
}

/// THE gate: every text the compiler can write into a single-file module's program part passes the output check
/// with every renamable spelling renamed, or its literal is reviewed as never written there.
#[test]
fn every_text_the_compiler_writes_passes_the_output_check() {
    let renamed = renamable();
    for g in reserved::inline_runtime_globals() {
        assert!(
            renamed.contains(*g) || reserved::is_compiler_reserved(g),
            "`{g}`: a JS global of the inline runtime is not in the renamable set"
        );
    }
    let sites = inline_global_sites();
    let mut fails = Vec::new();
    // the whole helpers of the program part, by name
    for (helper, text) in [(
        "module_sink::import_module_helper",
        crate::module_sink::import_module_helper(),
    )] {
        for s in refused_sites(&text, &renamed, &sites) {
            fails.push(format!(
                "helper `{helper}` reads `{s}`, not on inline_global_sites.txt"
            ));
        }
    }
    // every template, where it is defined
    let reviewed = review();
    let mut used = HashSet::new();
    let (findings, n) = literal_findings(&renamed, &sites);
    println!(
        "names730 r5: renamable spellings {}; helpers called 1; source files {}, string literals {}: reading a \
         renamable spelling only at listed sites {}, reviewed (file, site, literal) {}; list entries {}",
        renamed.len(),
        n[0],
        n[1],
        n[2],
        reviewed.len(),
        sites.len()
    );
    for (file, line, site, lit) in findings {
        let key = (file.clone(), site.clone(), head(&lit));
        if reviewed.contains(&key) {
            used.insert(key);
            continue;
        }
        fails.push(format!(
            "{file}:{line}: the literal reads `{site}`, not on inline_global_sites.txt nor reviewed in \
             inline_literal_review.txt:\n{file}\t{site}\t{}\t<reason>",
            head(&lit)
        ));
    }
    for key in reviewed.difference(&used) {
        fails.push(format!(
            "inline_literal_review.txt: a stale entry (no such literal reads that site): {}\t{}\t{}",
            key.0, key.1, key.2
        ));
    }
    assert!(
        fails.is_empty(),
        "{} finding(s):\n{}",
        fails.len(),
        fails.join("\n")
    );
}

#[test]
fn the_scan_reads_templates_as_the_module_text_they_format() {
    let lits = rust_string_literals(
        "let a = \"x {{ {name} }} Promise.reject(e)\"; // \"Map\"\nlet b = r#\"new \"Set\"(1)\"#; let c = '\"';\n\
         #[cfg(test)]\nmod tests {\n    fn f() { let d = \"Promise.all\"; }\n}\nlet e = 1;",
    );
    let vals: Vec<&str> = lits.iter().map(|(_, v)| v.as_str()).collect();
    assert_eq!(vals, ["x {{ {name} }} Promise.reject(e)", "new \"Set\"(1)"]);
    assert_eq!(as_template(vals[0]), "x { __h } Promise.reject(e)");
    let renamed: HashSet<String> = ["Promise", "Map"].iter().map(|s| s.to_string()).collect();
    let none: HashSet<&str> = HashSet::new();
    assert_eq!(
        refused_sites(&as_template(vals[0]), &renamed, &none)
            .into_iter()
            .collect::<Vec<_>>(),
        ["Promise.reject"]
    );
}
