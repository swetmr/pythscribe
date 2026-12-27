//! The output check of a single-file emission (`pyths run` / `bundle` / `test`): a program binding the emission
//! renamed is never referenced by its original spelling.
//!
//! In a single-file emission the inline runtime and the program share one module scope, so a program's module-level
//! binding of a JS global or of a runtime declaration is written under another identifier (`Error` -> `Error$`,
//! [`crate::reserved::sanitize_ident`], the one function that turns a Python binding into its JS identifier). An
//! emitter site that formats the binding's spelling into the text instead would read the host's global (or the
//! runtime's declaration) where the program means its own binding. `JsCodegen::finish_layout` calls [`check`] on
//! the program part of the finished module (everything after the inline runtime), whichever Rust code wrote it.
//!
//! The text is tokenized with the final-module sink's ECMA-262 tokenizer. An IdentifierReference (or a binding
//! identifier) whose StringValue is a renamed spelling is refused, unless its site is one the emitter writes to
//! mean the JS global on purpose: [`INLINE_GLOBAL_SITES`], a committed list. Not references: a member name after
//! `.` / `?.`, an object-literal key (`{ k: v }`), a method or accessor name (`k() {}`, `get k() {}`), and the
//! foreign name of an import / export specifier (`import { k as l }`, `export { l as k }`).

use crate::obj_key_sink::{js_tokenize, JsTok};
use std::collections::HashSet;

/// The emitter sites that mean the JS global on purpose: one per line, `Name.member`, `instanceof Name`,
/// `new Name`, `typeof Name`, `Name(` (a call) or a bare `Name` (the identifier with the token that fixes its
/// meaning).
pub const INLINE_GLOBAL_SITES_TABLE: &str = include_str!("inline_global_sites.txt");

/// The control that drops one entry of the list (`--test-fault js_inline_sites_drop`): its first entry.
pub const FAULT_SITES_DROP: &str = "js_inline_sites_drop";

/// The parsed [`INLINE_GLOBAL_SITES_TABLE`].
pub fn inline_global_sites() -> HashSet<&'static str> {
    let mut lines = INLINE_GLOBAL_SITES_TABLE
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty() && !l.starts_with('#'));
    if crate::test_faults::is_active(FAULT_SITES_DROP) {
        lines.next();
    }
    lines.collect()
}

fn punct(t: Option<&(JsTok, usize)>, p: &str) -> bool {
    matches!(t, Some((JsTok::Punct(x), _)) if *x == p)
}

fn word(t: Option<&(JsTok, usize)>, w: &str) -> bool {
    matches!(t, Some((JsTok::Ident(x), _)) if x == w)
}

/// The site of the reference at `i`: its identifier with the token that fixes its meaning.
fn site(toks: &[(JsTok, usize)], i: usize, name: &str) -> String {
    if punct(toks.get(i + 1), ".") {
        if let Some((JsTok::Ident(m), _)) = toks.get(i + 2) {
            return format!("{name}.{m}");
        }
    }
    if i > 0 {
        for w in ["instanceof", "new", "typeof"] {
            if word(toks.get(i - 1), w) {
                return format!("{w} {name}");
            }
        }
    }
    if punct(toks.get(i + 1), "(") {
        return format!("{name}(");
    }
    name.to_string()
}

/// One refused reference: the renamed spelling, its site, and its char offset in the checked text.
#[derive(Debug, Clone, PartialEq)]
pub struct Hit {
    pub name: String,
    pub site: String,
    pub pos: usize,
}

/// Every reference in `js` to a spelling in `renamed` whose site is not in `sites`.
pub fn hits(
    js: &str,
    renamed: &HashSet<String>,
    sites: &HashSet<&str>,
) -> Result<Vec<Hit>, String> {
    let toks = js_tokenize(js)?;
    let mut out = Vec::new();
    // the specifier list of an `import { .. }` (Some(true)) or `export { .. }` (Some(false)) being read
    let mut clause: Option<bool> = None;
    for i in 0..toks.len() {
        let (tok, pos) = &toks[i];
        let prev = if i > 0 { toks.get(i - 1) } else { None };
        if punct(Some(&toks[i]), "{")
            && (word(prev, "import") || word(prev, "export"))
            && !punct(i.checked_sub(2).and_then(|k| toks.get(k)), ".")
        {
            clause = Some(word(prev, "import"));
            continue;
        }
        if clause.is_some() && punct(Some(&toks[i]), "}") {
            clause = None;
            continue;
        }
        let JsTok::Ident(name) = tok else { continue };
        if !renamed.contains(name) {
            continue;
        }
        let next = toks.get(i + 1);
        // a member name
        if punct(prev, ".") || punct(prev, "?.") {
            continue;
        }
        // an import specifier's foreign name / an export specifier's exported name
        match clause {
            Some(true) if word(next, "as") => continue,
            Some(false) if word(prev, "as") => continue,
            _ => {}
        }
        // an object-literal key
        if punct(next, ":") && (punct(prev, "{") || punct(prev, ",")) {
            continue;
        }
        // a method or accessor name: `k(..) {`, not a `function k(..) {` declaration
        if punct(next, "(") {
            let declared = word(prev, "function")
                || (punct(prev, "*")
                    && word(i.checked_sub(2).and_then(|k| toks.get(k)), "function"));
            let mut depth = 0usize;
            let mut close = None;
            for (k, (t, _)) in toks.iter().enumerate().skip(i + 1) {
                match t {
                    JsTok::Punct("(") => depth += 1,
                    JsTok::Punct(")") => {
                        depth -= 1;
                        if depth == 0 {
                            close = Some(k);
                            break;
                        }
                    }
                    _ => {}
                }
            }
            if !declared && close.is_some_and(|k| punct(toks.get(k + 1), "{")) {
                continue;
            }
        }
        let s = site(&toks, i, name);
        if sites.contains(s.as_str()) {
            continue;
        }
        out.push(Hit {
            name: name.clone(),
            site: s,
            pos: *pos,
        });
    }
    Ok(out)
}

/// The check: the keyed diagnostics of every refused reference of `program` (the module text after the inline
/// runtime; `line0` = the module lines before it), one per (name, site).
pub fn check(program: &str, line0: usize, renamed: &HashSet<String>) -> Vec<String> {
    if renamed.is_empty() || crate::test_faults::is_active("js_inline_sink_off") {
        return Vec::new();
    }
    let found = match hits(program, renamed, &inline_global_sites()) {
        Ok(h) => h,
        Err(why) => {
            return vec![format!(
                "JSNAME: the emitted module cannot be checked for its renamed names ({why}); it is refused"
            )]
        }
    };
    let chars: Vec<char> = program.chars().collect();
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for h in found {
        if !seen.insert((h.name.clone(), h.site.clone())) {
            continue;
        }
        let line = chars[..h.pos.min(chars.len())]
            .iter()
            .filter(|c| **c == '\n')
            .count()
            + 1;
        let text: String = program
            .lines()
            .nth(line - 1)
            .unwrap_or("")
            .trim()
            .chars()
            .take(160)
            .collect();
        out.push(format!(
            "JSNAME:{n}: the program binds `{n}` at module level, which this single-file output names `{n}$`, but \
             the emitted JavaScript reads `{n}` itself at line {l} (site `{s}`: {text}); that would read the \
             host's own `{n}`, so the module is refused",
            n = h.name,
            l = line0 + line,
            s = h.site,
        ));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn names(js: &str, renamed: &[&str]) -> Vec<String> {
        let r: HashSet<String> = renamed.iter().map(|s| s.to_string()).collect();
        let sites: HashSet<&str> = ["Map.prototype", "instanceof Map"].into_iter().collect();
        hits(js, &r, &sites)
            .unwrap()
            .into_iter()
            .map(|h| h.site)
            .collect()
    }

    #[test]
    fn references_are_found_and_other_namespaces_are_not() {
        let js = "class K { URL() { return 1; } get URL() {} static URL(a) {} }\n\
                  const o = { URL: 1, a: 2, URL };\n\
                  o.URL; o?.URL; x instanceof Map; Map.prototype.get;\n\
                  import { URL as URL$ } from \"./m.js\";\nexport { URL$ as URL };\n\
                  const s = \"URL\"; const t = `URL ${URL}`; // URL\n\
                  __pyIsInstance(v, URL); new URL(); function URL() {}\n";
        assert_eq!(
            names(js, &["URL", "Map"]),
            ["URL", "URL", "URL", "new URL", "URL("],
            "the shorthand, the template substitution, the call argument, `new`, the declaration"
        );
    }

    #[test]
    fn the_committed_sites_are_sorted_distinct_js_globals() {
        let lines: Vec<&str> = INLINE_GLOBAL_SITES_TABLE
            .lines()
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
            .collect();
        let mut sorted = lines.clone();
        sorted.sort();
        sorted.dedup();
        assert_eq!(
            lines, sorted,
            "inline_global_sites.txt: one site per line, sorted, no repeats"
        );
        for l in lines {
            let name = l
                .rsplit(' ')
                .next()
                .unwrap()
                .split(['.', '('])
                .next()
                .unwrap();
            assert!(
                crate::reserved::inline_runtime_globals().contains(name)
                    || crate::reserved::inline_runtime_top_level_names()
                        .iter()
                        .any(|n| n == name),
                "`{l}`: `{name}` is neither a JS global of the inline runtime (inline_runtime_globals.txt) nor a \
                 declaration of the inline runtime"
            );
        }
    }

    #[test]
    fn an_unlisted_site_of_a_listed_name_is_refused() {
        assert_eq!(
            names("new Map(); Map.prototype; Map.from(x);", &["Map"]),
            ["new Map", "Map.from"]
        );
    }
}
