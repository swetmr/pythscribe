//! relfix2 (plans/RCA_relfix2.md, M1c; round 2: R2.2 F3/F4): every tree file a crate READS must survive the
//! public scrub.
//!
//! release.sh Phase 6 runs `cargo test --workspace` inside the scrubbed snapshot that
//! `scripts/make-public-snapshot.sh` builds. The scrub deletes internal trees (`specs/`, `plans/`,
//! `kg_consult/`, every `review/` dir, ...). A crate that `include_str!`s a file under one of them compiles on
//! the dev tree (Phase 3) and does not compile in the snapshot (Phase 6): the #493a D5p witness
//! `specs/.../witnesses/pow_specials.json`, read by `numrepr_controls_m3b.rs`, did exactly that.
//!
//! The strip list is read from the scrub script itself (the one authority: `populate()`'s `rm` lines, its
//! `find ... -type d -name X ... rm -rf` lines and its `find ... -name GLOB ... -delete` lines), never restated
//! here. Line endings are normalised first (a CRLF checkout parses the same).
//!
//! Read discovery is by TOKENS, not spellings (round 1 matched three exact byte strings, so a raw string, a space
//! before `!`, a `{}` delimiter or a chained `join` escaped it; Codex r1 F3). Every crate source is lexed (line
//! and nested block comments, char literals vs lifetimes, `b`/`c`/`r`/`br`/`cr` strings with any `#` count,
//! escapes, raw identifiers), then:
//! - **compile-time reads**: every `include` / `include_str` / `include_bytes` identifier followed by `!` and
//!   any delimiter (so `std::include_str! {..}` too), and every `#[path = ".."]`. The argument must be a form
//!   this scanner evaluates: one string literal, or `concat!` of string literals and `env!("CARGO_MANIFEST_DIR")`.
//!   ANY OTHER argument is reported as an unsupported read form and fails the test; it is never skipped.
//! - **run-time reads**, deny-by-default: every path-shaped string literal (no whitespace) is checked
//!   component-wise against the strip list:
//!   a stripped path matched as a contiguous run of components at ANY position (the base a literal is joined to is
//!   not known), the LAST component of a multi-component stripped path (a chain that joins it alone), a stripped
//!   directory name as any component, a stripped file-name glob on the last component. A literal that matches
//!   but is not a read is listed by exact (file, literal) in `NOT_A_READ` with its reason; each listed entry must
//!   still occur (the list cannot rot).
//!
//! Limits (stated): a path assembled at run time from fragments that are not themselves path components (string
//! slicing, `format!` of partial names) is not seen; the scrub's TEXT rewrites (its `sed` pass and basename
//! renames) are a different property and are not checked here.
//!
//! In the scrubbed snapshot itself the script is gone (the scrub deletes it), so there is nothing to parse;
//! the test then requires that it IS running in a scrubbed tree (`specs/` absent too), where a stripped
//! compile-time read would already have failed the build.

use std::path::{Component, Path, PathBuf};

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .expect("repo root")
}

/// What the scrub removes: repo-relative paths (`rm -rf "$dest/X"` / `rm -f "$dest/X"`), directory names it
/// removes wherever they sit, optionally only under one top-level dir (`find "$dest[/top]" -type d -name N ...
/// rm -rf`), and file-name globs it deletes wherever they sit (`find "$dest" -name 'G' ... -delete`).
#[derive(Debug, Default, PartialEq)]
struct Strip {
    paths: Vec<String>,
    dirs: Vec<(Option<String>, String)>,
    names: Vec<String>,
}

/// `*`-only glob match (the scrub's `-name` patterns use no other metacharacter; asserted in `parse_strip`).
fn glob(pat: &str, s: &str) -> bool {
    let parts: Vec<&str> = pat.split('*').collect();
    if parts.len() == 1 {
        return pat == s;
    }
    let (first, last) = (parts[0], parts[parts.len() - 1]);
    if !s.starts_with(first)
        || !s[first.len()..].ends_with(last)
        || s.len() < first.len() + last.len()
    {
        return false;
    }
    let mut rest = &s[first.len()..s.len() - last.len()];
    for mid in &parts[1..parts.len() - 1] {
        match rest.find(mid) {
            Some(k) => rest = &rest[k + mid.len()..],
            None => return false,
        }
    }
    true
}

impl Strip {
    /// A repo-relative path (a resolved compile-time read): deleted by the scrub?
    fn strips(&self, rel: &str) -> bool {
        if self
            .paths
            .iter()
            .any(|p| rel == p || rel.starts_with(&format!("{p}/")))
        {
            return true;
        }
        let comps: Vec<&str> = rel.split('/').collect();
        if self
            .names
            .iter()
            .any(|g| glob(g, comps.last().copied().unwrap_or("")))
        {
            return true;
        }
        self.dirs.iter().any(|(top, name)| {
            let in_top = top.as_deref().is_none_or(|t| comps.first() == Some(&t));
            // a directory component (not the file name itself)
            in_top && comps[..comps.len().saturating_sub(1)].contains(&name.as_str())
        })
    }

    /// A string literal whose base is unknown (a run-time read joined onto some root): deny-by-default. The
    /// reason it is flagged, or None.
    fn flags_literal(&self, lit: &str) -> Option<String> {
        let norm = lit.replace('\\', "/");
        let comps: Vec<&str> = norm
            .split('/')
            .filter(|c| !c.is_empty() && *c != "." && *c != "..")
            .collect();
        if comps.is_empty() {
            return None;
        }
        for p in &self.paths {
            let pc: Vec<&str> = p.split('/').collect();
            if comps.windows(pc.len()).any(|w| w == pc.as_slice()) {
                return Some(format!("contains the stripped path `{p}`"));
            }
            if pc.len() > 1 && comps.last() == pc.last() {
                return Some(format!(
                    "ends in `{}`, the last component of the stripped path `{p}`",
                    pc[pc.len() - 1]
                ));
            }
        }
        for (_, name) in &self.dirs {
            if comps.contains(&name.as_str()) {
                return Some(format!(
                    "has the stripped directory name `{name}` as a component"
                ));
            }
        }
        for g in &self.names {
            if glob(g, comps[comps.len() - 1]) {
                return Some(format!("its file name matches the stripped glob `{g}`"));
            }
        }
        None
    }
}

/// Parse `populate()` of the scrub script into its strip list. Line endings are normalised and continuation
/// lines joined first.
fn parse_strip(script: &str) -> Strip {
    let script = script.replace("\r\n", "\n");
    let body = script
        .split("populate() {")
        .nth(1)
        .expect("make-public-snapshot.sh has no populate()");
    let body = &body[..body.find("\n}\n").expect("populate() never closes")];
    let joined = body.replace("\\\n", " ");
    let mut s = Strip::default();
    for line in joined.lines().map(str::trim) {
        if line.starts_with("rm -rf ") || line.starts_with("rm -f ") {
            for tok in line.split_whitespace() {
                if let Some(p) = tok
                    .trim_matches('"')
                    .strip_prefix("$dest/")
                    .filter(|p| !p.is_empty())
                {
                    s.paths.push(p.trim_end_matches('/').to_string());
                }
            }
        } else if line.starts_with("find \"$dest")
            && line.contains("-type d -name ")
            && line.contains("rm -rf")
        {
            let root = line
                .split_whitespace()
                .nth(1)
                .unwrap()
                .trim_matches('"')
                .strip_prefix("$dest")
                .unwrap()
                .trim_start_matches('/')
                .to_string();
            let name = line
                .split("-type d -name ")
                .nth(1)
                .unwrap()
                .split_whitespace()
                .next()
                .unwrap()
                .trim_matches(|c| c == '\'' || c == '"')
                .to_string();
            s.dirs.push(((!root.is_empty()).then_some(root), name));
        } else if line.starts_with("find \"$dest\"")
            && !line.contains("-type ")
            && line.contains(" -name ")
            && line.contains("-delete")
        {
            let pat = line
                .split(" -name ")
                .nth(1)
                .unwrap()
                .split_whitespace()
                .next()
                .unwrap()
                .trim_matches(|c| c == '\'' || c == '"')
                .to_string();
            assert!(
                !pat.contains(['?', '[']),
                "the scrub deletes by a glob this parser does not evaluate: {pat}"
            );
            s.names.push(pat);
        }
    }
    s
}

fn rust_files(dir: &Path, out: &mut Vec<PathBuf>) {
    for e in std::fs::read_dir(dir).unwrap().flatten() {
        let p = e.path();
        let name = e.file_name().to_string_lossy().to_string();
        if p.is_dir() {
            if !matches!(name.as_str(), "target" | "node_modules" | ".git") {
                rust_files(&p, out);
            }
        } else if name.ends_with(".rs") {
            out.push(p);
        }
    }
}

/// Lexically normalise `a/b/../c` (no filesystem access: the target may not exist on this tree).
fn normalise(p: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for c in p.components() {
        match c {
            Component::ParentDir => {
                out.pop();
            }
            Component::CurDir => {}
            c => out.push(c),
        }
    }
    out
}

// ---------------------------------------------------------------------------------------------------------
// The Rust lexer (enough of the Rust token grammar to find every string literal and macro invocation exactly).

#[derive(Debug, Clone, PartialEq)]
enum Tok {
    Ident(String),
    Punct(char),
    Str(String),
    Other,
}

fn lex(src: &str) -> Vec<(Tok, usize)> {
    let c: Vec<char> = src.chars().collect();
    let n = c.len();
    let mut i = 0;
    let mut line = 1;
    let mut out = Vec::new();
    let is_id_start = |ch: char| ch == '_' || ch.is_alphabetic();
    let is_id = |ch: char| ch == '_' || ch.is_alphanumeric();
    while i < n {
        let ch = c[i];
        if ch == '\n' {
            line += 1;
            i += 1;
        } else if ch.is_whitespace() {
            i += 1;
        } else if ch == '/' && c.get(i + 1) == Some(&'/') {
            while i < n && c[i] != '\n' {
                i += 1;
            }
        } else if ch == '/' && c.get(i + 1) == Some(&'*') {
            let mut depth = 0;
            while i < n {
                if c[i] == '/' && c.get(i + 1) == Some(&'*') {
                    depth += 1;
                    i += 2;
                } else if c[i] == '*' && c.get(i + 1) == Some(&'/') {
                    depth -= 1;
                    i += 2;
                    if depth == 0 {
                        break;
                    }
                } else {
                    if c[i] == '\n' {
                        line += 1;
                    }
                    i += 1;
                }
            }
        } else if is_id_start(ch) {
            let start = i;
            while i < n && is_id(c[i]) {
                i += 1;
            }
            let word: String = c[start..i].iter().collect();
            let at = line;
            let next = c.get(i).copied();
            if matches!(word.as_str(), "r" | "br" | "cr") && matches!(next, Some('"') | Some('#')) {
                // a raw string, or (`r#ident`) a raw identifier
                let mut hashes = 0;
                while c.get(i + hashes) == Some(&'#') {
                    hashes += 1;
                }
                if c.get(i + hashes) == Some(&'"') {
                    i += hashes + 1;
                    let body_start = i;
                    loop {
                        if i >= n {
                            break;
                        }
                        if c[i] == '"' && (0..hashes).all(|k| c.get(i + 1 + k) == Some(&'#')) {
                            break;
                        }
                        if c[i] == '\n' {
                            line += 1;
                        }
                        i += 1;
                    }
                    let body: String = c[body_start..i.min(n)].iter().collect();
                    i = (i + 1 + hashes).min(n);
                    out.push((Tok::Str(body), at));
                } else if word == "r"
                    && hashes == 1
                    && c.get(i + 1).is_some_and(|&x| is_id_start(x))
                {
                    i += 1;
                    let s2 = i;
                    while i < n && is_id(c[i]) {
                        i += 1;
                    }
                    out.push((Tok::Ident(c[s2..i].iter().collect()), at));
                } else {
                    out.push((Tok::Ident(word), at));
                }
            } else if matches!(word.as_str(), "b" | "c") && next == Some('"') {
                i += 1;
                let (s, ni, nl) = cooked_string(&c, i);
                i = ni;
                line += nl;
                out.push((Tok::Str(s), at));
            } else if word == "b" && next == Some('\'') {
                i = char_literal_end(&c, i);
                out.push((Tok::Other, at));
            } else {
                out.push((Tok::Ident(word), at));
            }
        } else if ch == '"' {
            let at = line;
            let (s, ni, nl) = cooked_string(&c, i + 1);
            i = ni;
            line += nl;
            out.push((Tok::Str(s), at));
        } else if ch == '\'' {
            // a char literal ('x', '\n', '\u{..}') or a lifetime / label ('a)
            if c.get(i + 1) == Some(&'\\') || c.get(i + 2) == Some(&'\'') {
                i = char_literal_end(&c, i);
                out.push((Tok::Other, line));
            } else {
                out.push((Tok::Punct('\''), line));
                i += 1;
            }
        } else if ch.is_ascii_digit() {
            while i < n
                && (is_id(c[i])
                    || (c[i] == '.' && c.get(i + 1).is_some_and(|x| x.is_ascii_digit())))
            {
                i += 1;
            }
            out.push((Tok::Other, line));
        } else {
            out.push((Tok::Punct(ch), line));
            i += 1;
        }
    }
    out
}

/// A cooked ("...") string body starting at `i` (just after the opening quote): (value, index after the closing
/// quote, newlines consumed).
fn cooked_string(c: &[char], mut i: usize) -> (String, usize, usize) {
    let mut s = String::new();
    let mut nl = 0;
    while i < c.len() && c[i] != '"' {
        if c[i] == '\\' && i + 1 < c.len() {
            let e = c[i + 1];
            i += 2;
            match e {
                'n' => s.push('\n'),
                't' => s.push('\t'),
                'r' => s.push('\r'),
                '0' => s.push('\0'),
                '\\' | '"' | '\'' => s.push(e),
                'x' => {
                    let h: String = c[i..(i + 2).min(c.len())].iter().collect();
                    s.push(
                        u8::from_str_radix(&h, 16)
                            .map(char::from)
                            .unwrap_or('\u{fffd}'),
                    );
                    i += 2;
                }
                'u' => {
                    let close = (i..c.len()).find(|&k| c[k] == '}').unwrap_or(c.len() - 1);
                    let h: String = c[i + 1..close].iter().collect();
                    s.push(
                        u32::from_str_radix(&h, 16)
                            .ok()
                            .and_then(char::from_u32)
                            .unwrap_or('\u{fffd}'),
                    );
                    i = close + 1;
                }
                '\n' | '\r' => {
                    // a line continuation: the newline and the next line's leading whitespace are dropped
                    if e == '\n' {
                        nl += 1;
                    }
                    while i < c.len() && c[i].is_whitespace() {
                        if c[i] == '\n' {
                            nl += 1;
                        }
                        i += 1;
                    }
                }
                other => {
                    s.push('\\');
                    s.push(other);
                }
            }
        } else {
            if c[i] == '\n' {
                nl += 1;
            }
            s.push(c[i]);
            i += 1;
        }
    }
    (s, (i + 1).min(c.len()), nl)
}

/// The index just after a char literal that opens at `i` (`'`).
fn char_literal_end(c: &[char], mut i: usize) -> usize {
    i += 1;
    while i < c.len() && c[i] != '\'' && c[i] != '\n' {
        if c[i] == '\\' {
            i += 1;
        }
        i += 1;
    }
    (i + 1).min(c.len())
}

// ---------------------------------------------------------------------------------------------------------
// Read discovery.

#[derive(Debug, Clone, PartialEq)]
enum Read {
    /// a compile-time read resolved to a repo-relative path
    Compile(String),
    /// a path-shaped string literal: a possible run-time read, base unknown
    Literal(String),
    /// a compile-time read whose argument this scanner does not evaluate
    Unsupported(String),
}

/// The index of the token that closes the group opened at `open` (a `(`, `[` or `{` Punct).
fn group_end(toks: &[(Tok, usize)], open: usize) -> usize {
    let mut depth = 0i32;
    for (k, (t, _)) in toks.iter().enumerate().skip(open) {
        match t {
            Tok::Punct('(' | '[' | '{') => depth += 1,
            Tok::Punct(')' | ']' | '}') => {
                depth -= 1;
                if depth == 0 {
                    return k;
                }
            }
            _ => {}
        }
    }
    toks.len()
}

/// Evaluate an include argument: `Some((value, rooted_at_manifest_dir))` for the supported forms.
fn eval_include_arg(args: &[(Tok, usize)]) -> Option<(String, bool)> {
    let toks: Vec<&Tok> = args.iter().map(|(t, _)| t).collect();
    let toks: &[&Tok] = match toks.last() {
        Some(Tok::Punct(',')) => &toks[..toks.len() - 1],
        _ => &toks,
    };
    match toks {
        [Tok::Str(s)] => Some((s.clone(), false)),
        [Tok::Ident(m), Tok::Punct('!'), Tok::Punct('(' | '[' | '{'), inner @ .., Tok::Punct(')' | ']' | '}')]
            if m == "concat" =>
        {
            let mut val = String::new();
            let mut rooted = false;
            let mut k = 0;
            while k < inner.len() {
                match &inner[k..] {
                    [Tok::Str(s), ..] => {
                        val.push_str(s);
                        k += 1;
                    }
                    [Tok::Ident(e), Tok::Punct('!'), Tok::Punct('('), Tok::Str(v), Tok::Punct(')'), ..]
                        if e == "env" && v == "CARGO_MANIFEST_DIR" && k == 0 =>
                    {
                        rooted = true;
                        k += 5;
                    }
                    _ => return None,
                }
                match inner.get(k) {
                    None => {}
                    Some(Tok::Punct(',')) => k += 1,
                    Some(_) => return None,
                }
            }
            Some((val, rooted))
        }
        _ => None,
    }
}

/// The crate directory of a source file (its nearest ancestor holding a Cargo.toml).
fn crate_dir(f: &Path) -> PathBuf {
    let mut d = f.parent().unwrap().to_path_buf();
    while !d.join("Cargo.toml").is_file() {
        if !d.pop() {
            return f.parent().unwrap().to_path_buf();
        }
    }
    d
}

/// Every read one source makes, by token: (line, read).
fn reads_of(text: &str, file: &Path, root: &Path) -> Vec<(usize, Read)> {
    let toks = lex(text);
    let mut out = Vec::new();
    let mut consumed = vec![false; toks.len()];
    let resolve = |base: &Path, lit: &str| -> Read {
        match normalise(&base.join(lit)).strip_prefix(root) {
            Ok(r) => Read::Compile(r.to_string_lossy().replace('\\', "/")),
            Err(_) => Read::Compile(format!("<outside the repo>/{lit}")),
        }
    };
    let mut i = 0;
    while i < toks.len() {
        match (
            &toks[i].0,
            toks.get(i + 1).map(|t| &t.0),
            toks.get(i + 2).map(|t| &t.0),
        ) {
            (Tok::Ident(m), Some(Tok::Punct('!')), Some(Tok::Punct('(' | '[' | '{')))
                if matches!(m.as_str(), "include" | "include_str" | "include_bytes") =>
            {
                let line = toks[i].1;
                let end = group_end(&toks, i + 2);
                let args = &toks[i + 3..end.min(toks.len())];
                let read = match eval_include_arg(args) {
                    Some((v, true)) => resolve(&crate_dir(file), v.trim_start_matches('/')),
                    Some((v, false)) => resolve(file.parent().unwrap(), &v),
                    None => Read::Unsupported(format!(
                        "{m}! with an argument this scanner does not evaluate: {:?}",
                        args.iter().map(|(t, _)| t).collect::<Vec<_>>()
                    )),
                };
                out.push((line, read));
                for c in consumed.iter_mut().take(end.min(toks.len())).skip(i) {
                    *c = true;
                }
                i = end;
                continue;
            }
            (Tok::Punct('#'), Some(Tok::Punct('[')), Some(Tok::Ident(a))) if a == "path" => {
                if let (Some(Tok::Punct('=')), Some(Tok::Str(p))) =
                    (toks.get(i + 3).map(|t| &t.0), toks.get(i + 4).map(|t| &t.0))
                {
                    out.push((toks[i].1, resolve(file.parent().unwrap(), p)));
                    consumed[i + 4] = true;
                }
            }
            _ => {}
        }
        i += 1;
    }
    for (k, (t, line)) in toks.iter().enumerate() {
        if let Tok::Str(s) = t {
            if !consumed[k] && !s.is_empty() && !s.chars().any(char::is_whitespace) {
                out.push((*line, Read::Literal(s.clone())));
            }
        }
    }
    out
}

/// Every read under `crates/`: (reader, line, read).
fn reads(root: &Path) -> Vec<(String, usize, Read)> {
    let mut files = Vec::new();
    rust_files(&root.join("crates"), &mut files);
    let mut out = Vec::new();
    for f in files {
        let rel_reader = f
            .strip_prefix(root)
            .unwrap()
            .to_string_lossy()
            .replace('\\', "/");
        // this file reads the scrub script by design (presence-checked) and spells stripped paths in its
        // controls; it is not a crate read of shipped data
        if rel_reader == "crates/pyths_cli/tests/scrub_survival.rs" {
            continue;
        }
        let text = std::fs::read_to_string(&f).unwrap();
        for (line, r) in reads_of(&text, &f, root) {
            out.push((rel_reader.clone(), line, r));
        }
    }
    out
}

/// The violations among `reads`: stripped compile-time reads, flagged literals not in `allow`, unsupported forms.
/// Returns (violations, the `allow` entries that matched).
fn violations(
    strip: &Strip,
    reads: &[(String, usize, Read)],
    allow: &[(&str, &str, &str)],
) -> (Vec<String>, Vec<usize>) {
    let mut bad = Vec::new();
    let mut used = Vec::new();
    for (f, l, r) in reads {
        match r {
            Read::Compile(p) if strip.strips(p) => {
                bad.push(format!("{f}:{l} reads {p} at compile time"))
            }
            Read::Compile(_) => {}
            Read::Unsupported(why) => bad.push(format!("{f}:{l} unsupported read form: {why}")),
            Read::Literal(s) => {
                if let Some(why) = strip.flags_literal(s) {
                    match allow.iter().position(|(af, al, _)| af == f && al == s) {
                        Some(k) => used.push(k),
                        None => bad.push(format!("{f}:{l} literal {s:?} {why}")),
                    }
                }
            }
        }
    }
    (bad, used)
}

/// Literals the deny-by-default rule flags that are NOT reads: (reader, exact literal, why). Each entry must
/// still occur (checked), so a stale entry cannot shelter a later real read.
const NOT_A_READ: &[(&str, &str, &str)] = &[(
    "crates/pyths_hir/tests/list_params_2_7a.rs",
    "/review/",
    "an EXCLUSION filter over `git ls-files` output (`!p.contains(\"/review/\")`): it skips review dirs, reads none",
)];

#[test]
fn every_file_a_crate_reads_survives_the_public_scrub() {
    let root = repo();
    let script = root.join("scripts/make-public-snapshot.sh");
    if !script.is_file() {
        // the scrubbed snapshot (release.sh Phase 6): the scrub removed its own script; nothing to parse
        assert!(
            !root.join("specs").exists() && !root.join("plans").exists(),
            "scripts/make-public-snapshot.sh is missing on a tree that still has specs/ or plans/: \
             the scrub's strip list cannot be read"
        );
        return;
    }
    let strip = parse_strip(&std::fs::read_to_string(&script).unwrap());
    // anti-vacuity: the parse must see the strips this test exists for
    for must in [
        "specs",
        "plans",
        "kg_consult",
        "traces",
        "tools/compiler_kg",
    ] {
        assert!(
            strip.paths.iter().any(|p| p == must),
            "parsed strip list lost `{must}`: {strip:?}"
        );
    }
    for must in ["review", "reviews", "evidence"] {
        assert!(
            strip.dirs.iter().any(|(_, n)| n == must),
            "parsed strip list lost the `{must}` dirs: {strip:?}"
        );
    }
    assert!(
        strip.names.iter().any(|g| g == "KG_CONSULT*.md"),
        "parsed strip list lost the KG_CONSULT*.md glob: {strip:?}"
    );
    let reads = reads(&root);
    let compile = reads
        .iter()
        .filter(|(_, _, r)| matches!(r, Read::Compile(_)))
        .count();
    let literal = reads
        .iter()
        .filter(|(_, _, r)| matches!(r, Read::Literal(_)))
        .count();
    assert!(
        compile > 100 && literal > 1000,
        "only {compile} compile-time reads / {literal} literals found: the scanner is broken"
    );
    let (bad, used) = violations(&strip, &reads, NOT_A_READ);
    assert!(
        bad.is_empty(),
        "these reads are deleted by scripts/make-public-snapshot.sh (or cannot be judged), so `cargo test \
         --workspace` may fail in the scrubbed snapshot (release.sh Phase 6); move the file out of the stripped \
         tree, or (a literal that is not a read) list it in NOT_A_READ with its reason:\n  {}",
        bad.join("\n  ")
    );
    for (k, (f, l, _)) in NOT_A_READ.iter().enumerate() {
        assert!(
            used.contains(&k),
            "NOT_A_READ entry ({f}, {l:?}) no longer occurs: remove it"
        );
    }
}

/// Paired control (round 2): plant a read of a stripped path through EACH reader form into a synthetic crate
/// tree, in LF and CRLF, and require each to be flagged; a comment-only mention, a prose message and a shipped
/// path must not be. Also: the strip list parses identically from a CRLF script, and the real tree's known
/// compile-time read (the D5p fixture, moved to shipped test data) is discovered and passes.
#[test]
fn the_scrub_survival_check_is_red_on_a_read_of_a_stripped_path() {
    let root = repo();
    let script = root.join("scripts/make-public-snapshot.sh");
    if !script.is_file() {
        assert!(
            !root.join("specs").exists(),
            "see every_file_a_crate_reads_survives_the_public_scrub"
        );
        return;
    }
    let text = std::fs::read_to_string(&script).unwrap();
    let strip = parse_strip(&text);
    // F4: CRLF parses to the same strip list (round 1 panicked: `populate() never closes`)
    assert_eq!(
        parse_strip(&text.replace("\r\n", "\n").replace('\n', "\r\n")),
        strip,
        "the CRLF form of the scrub script parses differently"
    );
    for planted in [
        "specs/23-09-26-lib-493a-scalar-numeric-repr/witnesses/pow_specials.json",
        "plans/x.md",
        "kg_consult/KG_CONSULT_x.md",
        "tools/compiler_kg/nodes.json",
        "verification/review/r1.md",
        "reviews/r1.md",
        "tests/differential/evidence/run.txt",
        "scripts/release.sh",
        "tests/KG_CONSULT_stray.md",
    ] {
        assert!(
            strip.strips(planted),
            "a read of `{planted}` was not flagged: {strip:?}"
        );
    }
    for shipped in [
        "tests/pythscribe/pow_specials.json",
        "runtime/src/operators.js",
        "verification/reserved-names.txt",
        "tools/prod_exec/regions.py",
        "tests/evidence_free.json",
    ] {
        assert!(
            !strip.strips(shipped),
            "a read of shipped `{shipped}` was flagged: {strip:?}"
        );
    }

    // the lexer yields exactly the string literals of a source (char literals, lifetimes, raw identifiers,
    // escapes, raw strings with `#`, byte strings, nested comments and line continuations decided right)
    let tricky = "fn f<'a>(x: &'a str) -> char { let _q = '\"'; let _e = '\\''; let _b = b'\"';\n\
                  /* \"no1\" /* \"no2\" */ \"no3\" */ // \"no4\"\n\
                  let r#type = r#\"one\"two\"#; let _s = \"esc\\\"aped\\n\"; let _c = \"cont\\\n   inued\";\n\
                  let _y = br\"bytes\"; let _z: &'static str = \"last\"; '\\u{41}' }";
    let strs: Vec<String> = lex(tricky)
        .into_iter()
        .filter_map(|(t, _)| match t {
            Tok::Str(s) => Some(s),
            _ => None,
        })
        .collect();
    assert_eq!(
        strs,
        ["one\"two", "esc\"aped\n", "continued", "bytes", "last"],
        "the lexer mis-tokenised: {tricky}"
    );
    assert_eq!(
        lex(&tricky.replace('\n', "\r\n"))
            .into_iter()
            .filter(|(t, _)| matches!(t, Tok::Str(_)))
            .count(),
        5,
        "the CRLF form lexes differently"
    );

    // every reader form, each in its own file of a synthetic crate (`crates/fake/src/<tag>.rs`)
    // (tag, source, the reason it must be RED for): "compile time" = a recognised compile-time read resolved to a
    // stripped path; "unsupported" = a compile-time read whose argument is not evaluated; "literal" = a run-time
    // literal. A form must be RED for ITS reason: a recognised include whose literal also trips the literal rule
    // must still be classified as the include it is (else an unrecognised form would hide an unsupported argument).
    let red: &[(&str, &str, &str)] = &[
        ("bytes_raw", "const A: &[u8] = include_bytes!(r\"../../../plans/RCA_relfix2.md\");", "at compile time"),
        ("str_raw_hash", "const A: &str = include_str!(r#\"../../../specs/x/y.json\"#);", "at compile time"),
        ("spaced", "const A: &str = include_str ! ( \"../../../specs/x.json\" );", "at compile time"),
        ("braces_path", "const A: &str = std::include_str!{\"../../../kg_consult/KG_CONSULT_9.md\"};", "at compile time"),
        ("brackets", "const A: &str = include_str![\"../../../tests/differential/evidence/a.txt\"];", "at compile time"),
        ("multiline", "const A: &str = include_str!(\n    \"../../../traces/t.json\",\n);", "at compile time"),
        ("concat_env", "const A: &str = include_str!(concat!(env!(\"CARGO_MANIFEST_DIR\"), \"/../../specs/z\"));", "at compile time"),
        ("concat_lits", "const A: &str = include_str!(concat!(\"../../../\", \"plans/c.md\"));", "at compile time"),
        ("include_rs", "include!(\"../../../plans/gen.rs\");", "at compile time"),
        ("relative_only", "const A: &str = include_str!(\"../../../RELEASING.md\");", "at compile time"),
        ("unsupported_macro", "const A: &str = include_str!(my_path!());", "unsupported read form"),
        ("unsupported_const", "const P: &str = \"x\"; const A: &str = include_str!(P);", "unsupported read form"),
        ("unsupported_braces", "const A: &[u8] = include_bytes!{ my_path!() };", "unsupported read form"),
        ("unsupported_include", "include!(concat!(env!(\"OUT_DIR\"), \"/gen.rs\"));", "unsupported read form"),
        ("path_attr", "#[path = \"../../../specs/m.rs\"]\nmod m;", "at compile time"),
        ("join_chain", "fn f(r: &std::path::Path) { let _ = r.join(\"tools\").join(\"compiler_kg\"); }", "literal"),
        ("join_specs", "fn f(r: &std::path::Path) { let _ = r.join(\"specs\").join(\"x.json\"); }", "literal"),
        ("runtime_raw", "fn f(r: &std::path::Path) { let _ = r.join(r\"../../plans/x.md\"); }", "literal"),
        ("const_path", "const P: &str = \"verification/review/r2.md\"; fn f() {}", "literal"),
        ("format_path", "fn f(r: &str) -> String { format!(\"{r}/kg_consult/x.md\") }", "literal"),
        ("byte_str", "const A: &[u8] = b\"specs/x.json\";", "literal"),
        ("glob_name", "fn f(r: &std::path::Path) { let _ = r.join(\"KG_CONSULT_77.md\"); }", "literal"),
        ("release_sh", "fn f(r: &std::path::Path) { let _ = r.join(\"scripts\").join(\"release.sh\"); }", "literal"),
        ("join_var_chain", "fn f(r: &std::path::Path, v: &str) { let _ = r.join(v).join(\"compiler_kg\"); }", "literal"),
        ("runtime_evidence", "fn f(r: &std::path::Path) { let _ = r.join(\"tests/differential/evidence/run.txt\"); }", "literal"),
        ("after_nested_comment", "/* a /* b */ c */ const A: &str = include_str!(\"../../../plans/n.md\");", "at compile time"),
    ];
    let green: &[(&str, &str, &str)] = &[
        (
            "comment_line",
            "// include_str!(\"../../../specs/x.json\")\nfn f() {}",
            "",
        ),
        (
            "comment_block",
            "/* outer /* inner */ include_bytes!(r\"../../../plans/x\") */ fn f() {}",
            "",
        ),
        (
            "doc_comment",
            "/// reads `specs/x.json` once\nfn f() {}",
            "",
        ),
        (
            "prose",
            "fn f() { panic!(\"see the specs/ tree for details\"); }",
            "",
        ),
        (
            "shipped",
            "const A: &str = include_str!(\"../../../tests/pythscribe/pow_specials.json\");",
            "",
        ),
        (
            "shipped_join",
            "fn f(r: &std::path::Path) { let _ = r.join(\"tools\").join(\"prod_exec\"); }",
            "",
        ),
        (
            "lifetime_then_str",
            "fn f<'a>(x: &'a str) -> &'a str { let _c = '\"'; x }",
            "",
        ),
        (
            "raw_ident",
            "fn r#match() -> &'static str { \"runtime/src/ops.js\" }",
            "",
        ),
    ];
    let dir = std::env::temp_dir().join(format!("pyths_scrub_ctl_{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    for crlf in [false, true] {
        for (tag, src, why) in red.iter().chain(green) {
            let src = if crlf {
                src.replace('\n', "\r\n")
            } else {
                src.to_string()
            };
            let f = dir.join("crates/fake/src").join(format!("{tag}.rs"));
            std::fs::create_dir_all(f.parent().unwrap()).unwrap();
            std::fs::write(dir.join("crates/fake/Cargo.toml"), "[package]\n").unwrap();
            std::fs::write(&f, &src).unwrap();
            let rs: Vec<(String, usize, Read)> = reads_of(&src, &f, &dir)
                .into_iter()
                .map(|(l, r)| (format!("crates/fake/src/{tag}.rs"), l, r))
                .collect();
            let (bad, _) = violations(&strip, &rs, &[]);
            if why.is_empty() {
                assert!(
                    bad.is_empty(),
                    "reader form `{tag}` (crlf={crlf}): want GREEN, got {bad:?}"
                );
            } else {
                assert!(
                    bad.iter().any(|b| b.contains(why)),
                    "reader form `{tag}` (crlf={crlf}): want RED for `{why}`, got {bad:?} from {rs:?}"
                );
            }
        }
    }
    let _ = std::fs::remove_dir_all(&dir);

    // the real tree: the known compile-time read is discovered as a compile-time read and is not stripped
    let reads = reads(&root);
    let d5p: Vec<_> = reads
        .iter()
        .filter(|(f, _, r)| {
            f.ends_with("numrepr_controls_m3b.rs")
                && matches!(r, Read::Compile(p) if p.ends_with("pow_specials.json"))
        })
        .collect();
    assert_eq!(
        d5p.len(),
        1,
        "the scanner lost the D5p witness read: {d5p:?}"
    );
    let Read::Compile(p) = &d5p[0].2 else {
        unreachable!()
    };
    assert_eq!(p, "tests/pythscribe/pow_specials.json");
    assert!(!strip.strips(p));
}
