//! The structural check of the ONE object-literal key authority (`Generator::obj_key_as`).
//!
//! An object-literal key written from a source spelling must be rendered by `obj_key_as` (or its
//! wrappers `obj_key` / `construction_key_open`): the literal key `__proto__: v` (bare or quoted)
//! runs the inherited prototype setter instead of defining a property (ECMA-262
//! `PropertyDefinitionEvaluation`), so only the authority's computed `["__proto__"]` keeps the key.
//!
//! Two layers, each covering the other's blind spot.
//!
//! The SOURCE layer reads the emitter sources and finds every DYNAMIC segment in object-literal key
//! position, in two shapes:
//!   A. a `format!` / `write!` placeholder in a key followed, past whitespace, by `:` (not `::`):
//!      an IdentifierName key (a run of identifier text and placeholders) or a StringLiteral key
//!      (`"{k}": v` / `'{k}': v`, anything between the quotes), preceded, past whitespace, by `{`,
//!      `,` or the start of the literal, and whose fixed text could still spell `__proto__` (a
//!      fixed prefix that is a prefix of it and a fixed suffix that is a suffix of it: `{}_done:`
//!      cannot);
//!   B. a literal opening with `:` (or with the closing quote and `:`) passed to `write` /
//!      `writeln` / `push_str` / `write_str`, whose key is whatever the PREVIOUS statement wrote.
//! A shape-A site is routed when the argument that fills its placeholder (positional, named, or the
//! local it captures, through its `let`) calls the authority; a shape-B site when the previous
//! statement does. Every other site must be named in `EXEMPT` with its reason, and every `EXEMPT`
//! row must match exactly one site (a stale or ambiguous exemption is RED). The routed sites are
//! pinned EXACTLY in `PINNED` (file, enclosing fn, text): a pinned site that disappears from the
//! scan, or a routed site that is not pinned, is RED. The inventory is printed
//! (`cargo test -p pyths_codegen_js obj_key_sites -- --nocapture`).
//!
//! The EMITTED layer (below) compiles `CORPUS` through the shipped module path and walks every
//! object literal of the output with an ECMA-262 tokenizer, so a key is judged by the JavaScript
//! it becomes, whatever Rust text wrote it (concatenation, a helper, whitespace or a quote the
//! source layer does not model). Each `PINNED` row names the corpus program that reaches it, or
//! why none can.
//!
//! Not scanned: `dts.rs` writes TypeScript declaration text (type members are never evaluated as
//! an object literal); test modules and `*_tests.rs` / `*_controls.rs` files emit nothing that ships.
//! A shorthand property (`{x}`), a method definition and a computed key are not key sites (the
//! setter rule is only for the `__proto__: AssignmentExpression` form).
//!
//! The paired negative controls: `the_key_site_scan_rejects_each_planted_bypass` (one planted
//! bypass of each shape goes RED, the same snippets routed through the authority stay green, a
//! planted exemption that matches no site goes RED, a dropped or an unpinned site goes RED) and
//! `the_emitted_key_walk_rejects_each_planted_setter_key` (the authority reverted to the literal
//! key turns every reached corpus program RED; each JS key form is judged on planted snippets).

use std::path::{Path, PathBuf};

use crate::obj_key_sink::*;

fn repo_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("..")
}

/// The tree whose sources are scanned: this repository, or (`PYTHS_OBJ_KEY_SCAN_ROOT`) a copy of it
/// with a planted bypass -- the check's control on the real emitter (`plans/n623d_tools/key_sites.py`).
fn scan_root() -> PathBuf {
    std::env::var_os("PYTHS_OBJ_KEY_SCAN_ROOT").map_or_else(repo_root, PathBuf::from)
}

/// The emitter sources that write JS (every crate file that renders emitted code).
const SCANNED: &[&str] = &[
    "crates/pyths_codegen_js/src/emit.rs",
    "crates/pyths_codegen_js/src/react.rs",
    "crates/pyths_codegen_js/src/method_table.rs",
    "crates/pyths_codegen_js/src/method_lowering.rs",
    "crates/pyths_codegen_js/src/lowering_table.rs",
    "crates/pyths_codegen_js/src/builtins.rs",
    "crates/pyths_codegen_js/src/fast_entries.rs",
    "crates/pyths_codegen_js/src/captured_global_rename.rs",
    "crates/pyths_codegen_js/src/boundary.rs",
    "crates/pyths_codegen_js/src/lib.rs",
    "crates/pyths_cli/src/commands/bundle.rs",
];

/// The authority and its wrappers (`object_key` is its public face for the bundler).
const AUTHORITY: &[&str] = &[
    "obj_key_as(",
    "obj_key(",
    "construction_key_open(",
    "object_key(",
];

/// Sites in key position that are not object-literal keys: (file, the site line's trimmed text, reason).
const EXEMPT: &[(&str, &str, &str)] = &[
    (
        "crates/pyths_codegen_js/src/emit.rs",
        "self.writeln(&format!(\"{}: {{\", label));",
        "a guarded match's LABEL (`<subject temp>_done: {`), a labeled statement, not an object key; \
         the label is compiler-built (`format!(\"{}_done\", subj)`) and cannot spell `__proto__`",
    ),
    (
    "crates/pyths_codegen_js/src/emit.rs",
    "self.write(\": \");",
    "the pipeline `x |> f(k=v)` keyword: CALL-ARGUMENT position (`f(x, k: v)`), not an object literal; \
     a JS SyntaxError on main as well (backlog: lower pipeline keywords through the kwargs call path)",
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        r#""{}: `{stmt}`: standard-library module '{module}' is not supported yet \"#,
        "a compile-time DIAGNOSTIC (the LINC refusal text, its table key first: `LINC:<axis>:<owner>.<name>: ...`), passed to the error sink, never written as JavaScript; not an object key",
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        r#""{}: `from {spelled} import {}`: PythScribe's `{module}` module has no \"#,
        "a compile-time DIAGNOSTIC (the LINC refusal text, its table key first: `LINC:<axis>:<owner>.<name>: ...`), passed to the error sink, never written as JavaScript; not an object key",
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        r#""{}: `{ns}.{attr}`: PythScribe's `{module}` module has no \"#,
        "a compile-time DIAGNOSTIC (the LINC refusal text, its table key first: `LINC:<axis>:<owner>.<name>: ...`), passed to the error sink, never written as JavaScript; not an object key",
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        r#""{}: a class with the standard-library base `{owner}` is not supported by \"#,
        "a compile-time DIAGNOSTIC (the LINC refusal text, its table key first: `LINC:<axis>:<owner>.<name>: ...`), passed to the error sink, never written as JavaScript; not an object key",
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        r#""{}: `{name}` (bound by `from {module} import *`) is not supported by \"#,
        "a compile-time DIAGNOSTIC (the LINC refusal text, its table key first: `LINC:<axis>:<owner>.<name>: ...`), passed to the error sink, never written as JavaScript; not an object key",
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        r#""{key}: `.{attr}()` is not a method of any Python type (it is a member of the JavaScript \"#,
        "a compile-time DIAGNOSTIC (the LINC refusal text, its table key first: `LINC:<axis>:<owner>.<name>: ...`), passed to the error sink, never written as JavaScript; not an object key",
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        r#""{}: `{module}` resolves to `{spec}`, which the PythScribe runtime package does \"#,
        "a compile-time DIAGNOSTIC (the LINC refusal text, its table key first: `LINC:<axis>:<owner>.<name>: ...`), passed to the error sink, never written as JavaScript; not an object key",
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        r#"key.push_str(": ");"#,
        "the LINC key prefix of a compile-time DIAGNOSTIC (`from <package> import <name>` naming an unlisted runtime module: `LINC:M:-.<key>: ...`), passed to the error sink, never written as JavaScript; not an object key",
    ),
    (
        "crates/pyths_codegen_js/src/boundary.rs",
        r#""{}: the builtin exception-group class `{n}`","#,
        "a compile-time DIAGNOSTIC (the LINC refusal text, its table key first: `LINC:<axis>:<owner>.<name>: ...`), passed to the error sink, never written as JavaScript; not an object key",
    ),
    (
        "crates/pyths_codegen_js/src/boundary.rs",
        r#"let message = format!("{key}: {}", refusal_message(class, construct));"#,
        "a compile-time DIAGNOSTIC (the LINC refusal text, its table key first: `LINC:<axis>:<owner>.<name>: ...`), passed to the error sink, never written as JavaScript; not an object key",
    ),
    (
        "crates/pyths_codegen_js/src/boundary.rs",
        r#""{}: a binding of the builtin name `{n}` in the module namespace (CPython's reads of \"#,
        "a compile-time DIAGNOSTIC (sweep2c #631: the module-namespace binding refusal, its table key first: `LINC:B:builtins.<name>: ...`), passed to the error sink, never written as JavaScript; not an object key",
    ),
];

#[derive(Debug, Clone, PartialEq)]
enum Status {
    Authority,
    Exempt(&'static str),
    Bypass,
}

#[derive(Debug, Clone)]
struct Site {
    line: usize,
    /// The enclosing `fn` (the pin's identity of a site, with its file and text).
    func: String,
    text: String,
    shape: char,
    status: Status,
}

/// The name of the nearest `fn <name>` before byte `at` in code (not in a literal or comment).
fn enclosing_fn(src: &str, code: &[bool], at: usize) -> String {
    let b = src.as_bytes();
    let mut k = at;
    while k >= 3 {
        k -= 1;
        if code[k]
            && &b[k - 2..=k] == b"fn "
            && (k < 3 || !(b[k - 3].is_ascii_alphanumeric() || b[k - 3] == b'_'))
        {
            return src[k + 1..]
                .chars()
                .take_while(|c| c.is_ascii_alphanumeric() || *c == '_')
                .collect();
        }
    }
    String::new()
}

/// A string literal of the source: byte span of the whole token, the body as written, line, format flag.
struct Lit {
    start: usize,
    end: usize,
    body: String,
    line: usize,
    fmt: bool,
}

/// String literals (comments and char literals skipped) and a mask of the bytes that are code.
fn lex(src: &str) -> (Vec<Lit>, Vec<bool>) {
    let b = src.as_bytes();
    let mut code = vec![true; b.len()];
    let mut out = Vec::new();
    let (mut i, mut line) = (0, 1);
    while i < b.len() {
        let c = b[i];
        if c == b'\n' {
            line += 1;
            i += 1;
            continue;
        }
        if c == b'/' && b.get(i + 1) == Some(&b'/') {
            while i < b.len() && b[i] != b'\n' {
                code[i] = false;
                i += 1;
            }
            continue;
        }
        if c == b'/' && b.get(i + 1) == Some(&b'*') {
            let s = i;
            i += 2;
            while i + 1 < b.len() && !(b[i] == b'*' && b[i + 1] == b'/') {
                if b[i] == b'\n' {
                    line += 1;
                }
                i += 1;
            }
            i = (i + 2).min(b.len());
            code[s..i].iter_mut().for_each(|x| *x = false);
            continue;
        }
        if c == b'\'' {
            let s = i;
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
                continue; // a lifetime
            }
            code[s..i.min(b.len())].iter_mut().for_each(|x| *x = false);
            continue;
        }
        let ident_before = i > 0 && (b[i - 1].is_ascii_alphanumeric() || b[i - 1] == b'_');
        if c == b'r' && !ident_before && matches!(b.get(i + 1), Some(b'#') | Some(b'"')) {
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
                    .map_or(b.len(), |k| body_start + k);
                let body = src[body_start..end].to_string();
                let tok_end = (end + close.len()).min(b.len());
                out.push(Lit {
                    start: i,
                    end: tok_end,
                    fmt: is_fmt(src, i),
                    line,
                    body: body.clone(),
                });
                line += body.matches('\n').count();
                code[i..tok_end].iter_mut().for_each(|x| *x = false);
                i = tok_end;
                continue;
            }
        }
        if c == b'"' {
            let s = i;
            let mut j = i + 1;
            let start_line = line;
            while j < b.len() && b[j] != b'"' {
                if b[j] == b'\\' {
                    j += 1;
                }
                if j < b.len() && b[j] == b'\n' {
                    line += 1;
                }
                j += 1;
            }
            let end = (j + 1).min(b.len());
            out.push(Lit {
                start: s,
                end,
                fmt: is_fmt(src, s),
                line: start_line,
                body: src[s + 1..j.min(b.len())].to_string(),
            });
            code[s..end].iter_mut().for_each(|x| *x = false);
            i = end;
            continue;
        }
        i += 1;
    }
    (out, code)
}

/// Whether the literal at `start` is the format string of a formatting macro.
fn is_fmt(src: &str, start: usize) -> bool {
    let before = src[..start].trim_end();
    let before = before.strip_suffix('(').unwrap_or(before);
    ["format!", "write!", "writeln!", "format_args!"]
        .iter()
        .any(|m| before.ends_with(m))
        || (before.ends_with(',')
            && ["write!(", "writeln!("]
                .iter()
                .any(|m| before.rfind(m).is_some_and(|k| !before[k..].contains('\n'))))
}

/// A piece of a literal body: text, or a format placeholder (its argument spec, before any `:`).
#[derive(Debug, Clone, PartialEq)]
enum Piece {
    Ch(char),
    Ph(String),
}

fn pieces(body: &str, fmt: bool) -> Vec<Piece> {
    let cs: Vec<char> = body.chars().collect();
    let mut out = Vec::new();
    let mut i = 0;
    while i < cs.len() {
        let c = cs[i];
        // `\n` / `\t` / `\"` escapes as written in a normal literal
        if c == '\\' && i + 1 < cs.len() {
            out.push(Piece::Ch(match cs[i + 1] {
                'n' | 't' | 'r' => ' ',
                x => x,
            }));
            i += 2;
            continue;
        }
        if fmt && c == '{' {
            if cs.get(i + 1) == Some(&'{') {
                out.push(Piece::Ch('{'));
                i += 2;
                continue;
            }
            let close = (i + 1..cs.len())
                .find(|&k| cs[k] == '}')
                .unwrap_or(cs.len());
            let spec: String = cs[i + 1..close].iter().collect();
            let arg = spec.split(':').next().unwrap_or("").trim().to_string();
            out.push(Piece::Ph(arg));
            i = close + 1;
            continue;
        }
        if fmt && c == '}' && cs.get(i + 1) == Some(&'}') {
            out.push(Piece::Ch('}'));
            i += 2;
            continue;
        }
        out.push(Piece::Ch(c));
        i += 1;
    }
    out
}

fn is_ident(c: char) -> bool {
    c.is_alphanumeric() || c == '_' || c == '$'
}

/// Shape A: the placeholders in key position, as the argument spec each one names ("" = the next
/// positional, "0" an index, "k" a name), with the implicit positional index resolved.
fn key_placeholders(ps: &[Piece]) -> Vec<String> {
    // implicit positional numbering
    let mut next_pos = 0;
    let resolved: Vec<Piece> = ps
        .iter()
        .map(|p| match p {
            Piece::Ph(a) if a.is_empty() => {
                next_pos += 1;
                Piece::Ph((next_pos - 1).to_string())
            }
            x => x.clone(),
        })
        .collect();
    let mut out = Vec::new();
    for (k, p) in resolved.iter().enumerate() {
        if *p != Piece::Ch(':') {
            continue;
        }
        if resolved.get(k + 1) == Some(&Piece::Ch(':'))
            || (k > 0 && resolved[k - 1] == Piece::Ch(':'))
        {
            continue;
        }
        // the key before the colon, past any whitespace (`{k} : v` is the same JS key position)
        let mut e = k;
        while e > 0 && matches!(resolved[e - 1], Piece::Ch(c) if c.is_whitespace()) {
            e -= 1;
        }
        // a StringLiteral key (`"{k}": v` / `'{k}': v`): everything back to the opening quote;
        // else an IdentifierName key: the run of identifier text and placeholders
        let quote = match resolved[..e].last() {
            Some(Piece::Ch(q @ ('"' | '\''))) => Some(*q),
            _ => None,
        };
        let (s, run_end, open) = if let Some(q) = quote {
            let Some(o) = (0..e - 1).rev().find(|&x| resolved[x] == Piece::Ch(q)) else {
                continue;
            };
            (o + 1, e - 1, o)
        } else {
            let mut s = e;
            while s > 0
                && (matches!(&resolved[s - 1], Piece::Ph(_))
                    || matches!(&resolved[s - 1], Piece::Ch(c) if is_ident(*c)))
            {
                s -= 1;
            }
            (s, e, s)
        };
        let run = &resolved[s..run_end];
        let phs: Vec<&String> = run
            .iter()
            .filter_map(|p| if let Piece::Ph(a) = p { Some(a) } else { None })
            .collect();
        if phs.is_empty() {
            continue;
        }
        // the boundary before the key: `{`, `,` or the literal start, past whitespace
        let mut j = open;
        while j > 0 && matches!(resolved[j - 1], Piece::Ch(c) if c.is_whitespace()) {
            j -= 1;
        }
        if j > 0 && !matches!(resolved[j - 1], Piece::Ch('{') | Piece::Ch(',')) {
            continue;
        }
        // fixed text that cannot spell `__proto__`
        let prefix: String = run
            .iter()
            .take_while(|p| matches!(p, Piece::Ch(_)))
            .map(|p| if let Piece::Ch(c) = p { *c } else { ' ' })
            .collect();
        let suffix: String = run
            .iter()
            .rev()
            .take_while(|p| matches!(p, Piece::Ch(_)))
            .map(|p| if let Piece::Ch(c) = p { *c } else { ' ' })
            .collect::<Vec<char>>()
            .into_iter()
            .rev()
            .collect();
        if !"__proto__".starts_with(&prefix) || !"__proto__".ends_with(&suffix) {
            continue;
        }
        out.extend(phs.into_iter().cloned());
    }
    out
}

/// The macro arguments after the format literal ending at `lit_end`: split at depth-0 commas up to
/// the macro's closing paren (string literals skipped through the code mask).
fn macro_args(src: &str, code: &[bool], lit_end: usize) -> Vec<String> {
    let b = src.as_bytes();
    let mut depth = 0i32;
    let mut args = Vec::new();
    let mut cur = String::new();
    let mut i = lit_end;
    while i < b.len() {
        if !code[i] {
            cur.push(b[i] as char);
            i += 1;
            continue;
        }
        let c = b[i] as char;
        match c {
            '(' | '[' | '{' => depth += 1,
            ')' | ']' | '}' => {
                if depth == 0 {
                    break;
                }
                depth -= 1;
            }
            ',' if depth == 0 => {
                args.push(std::mem::take(&mut cur));
                i += 1;
                continue;
            }
            _ => {}
        }
        cur.push(c);
        i += 1;
    }
    args.push(cur);
    args.into_iter()
        .map(|a| a.trim().to_string())
        .filter(|a| !a.is_empty())
        .collect()
}

/// The start of the statement holding byte `at`: just past the previous code `;`, `{` or `}`.
fn stmt_start(src: &str, code: &[bool], at: usize) -> usize {
    let b = src.as_bytes();
    let mut k = at;
    while k > 0 {
        k -= 1;
        if code[k] && matches!(b[k], b';' | b'{' | b'}') {
            return k + 1;
        }
    }
    0
}

/// The end of the statement holding byte `at`: its code `;` (inclusive), or the end.
fn stmt_end(src: &str, code: &[bool], at: usize) -> usize {
    let b = src.as_bytes();
    (at..b.len())
        .find(|&k| code[k] && b[k] == b';')
        .map_or(b.len(), |k| k + 1)
}

fn calls_authority(text: &str) -> bool {
    AUTHORITY.iter().any(|a| {
        text.match_indices(a).any(|(k, _)| {
            // `obj_key(` must not be the tail of another identifier
            k == 0 || !text[..k].ends_with(|c: char| c.is_ascii_alphanumeric() || c == '_')
        })
    })
}

/// The initializer of the nearest `let <name> =` before `at` (within 80 lines), if any.
fn local_init<'a>(src: &'a str, code: &[bool], name: &str, at: usize) -> Option<&'a str> {
    let window_start = src[..at]
        .char_indices()
        .rev()
        .filter(|(_, c)| *c == '\n')
        .nth(80)
        .map_or(0, |(k, _)| k);
    let hay = &src[window_start..at];
    let pat = format!("let {name} =");
    let pat_mut = format!("let mut {name} =");
    let k = hay.rfind(&pat).or_else(|| hay.rfind(&pat_mut))?;
    let s = window_start + k;
    Some(&src[s..stmt_end(src, code, s)])
}

/// The scan of ONE source text: every key-position site with its status.
fn scan(rel: &str, src: &str) -> Vec<Site> {
    let src = src.replace("\r\n", "\n");
    let cut = src.find("\n#[cfg(test)]\nmod ").unwrap_or(src.len());
    let src = &src[..cut];
    let (lits, code) = lex(src);
    let line_text = |line: usize| src.lines().nth(line - 1).unwrap_or("").trim().to_string();
    let mut sites = Vec::new();
    for lit in &lits {
        let ps = pieces(&lit.body, lit.fmt);
        // shape A
        if lit.fmt {
            let keys = key_placeholders(&ps);
            if !keys.is_empty() {
                let args = macro_args(src, &code, lit.end);
                let positional: Vec<&String> = args.iter().filter(|a| !is_named_arg(a)).collect();
                let routed = keys.iter().all(|spec| {
                    if let Ok(n) = spec.parse::<usize>() {
                        positional.get(n).is_some_and(|a| calls_authority(a))
                    } else if let Some(a) = args.iter().find(|a| named_arg_name(a) == Some(spec)) {
                        calls_authority(a)
                    } else {
                        local_init(src, &code, spec, lit.start).is_some_and(calls_authority)
                    }
                });
                sites.push(Site {
                    line: lit.line,
                    func: enclosing_fn(src, &code, lit.start),
                    text: line_text(lit.line),
                    shape: 'A',
                    status: if routed {
                        Status::Authority
                    } else {
                        Status::Bypass
                    },
                });
            }
        }
        // shape B (also the closing quote of a StringLiteral key the previous statement opened:
        // `"\": "`; a literal opening with whitespace before `:` is the emitter's ternary
        // separator `" : "`, which the source cannot tell from a key -- the emitted-program
        // layer below judges that form)
        let q = usize::from(matches!(ps.first(), Some(Piece::Ch('"' | '\''))));
        let opens_colon =
            ps.get(q) == Some(&Piece::Ch(':')) && ps.get(q + 1) != Some(&Piece::Ch(':'));
        let before = src[..lit.start].trim_end();
        let written = ["write(", "writeln(", "push_str(", "write_str("]
            .iter()
            .any(|w| before.ends_with(w) || before.ends_with(&format!("{w}&")));
        if opens_colon && written {
            let s = stmt_start(src, &code, lit.start);
            let prev_s = stmt_start(src, &code, s.saturating_sub(1));
            let prev = &src[prev_s..s];
            sites.push(Site {
                line: lit.line,
                func: enclosing_fn(src, &code, lit.start),
                text: line_text(lit.line),
                shape: 'B',
                status: if calls_authority(prev) {
                    Status::Authority
                } else {
                    Status::Bypass
                },
            });
        }
    }
    // exemptions (matched by the site line's trimmed text)
    for site in sites.iter_mut() {
        if site.status == Status::Bypass {
            if let Some((_, _, why)) = EXEMPT.iter().find(|(f, t, _)| *f == rel && *t == site.text)
            {
                site.status = Status::Exempt(why);
            }
        }
    }
    sites
}

fn is_named_arg(a: &str) -> bool {
    named_arg_name(a).is_some()
}

/// `name = expr` -> `name` (not `==`).
fn named_arg_name(a: &str) -> Option<&str> {
    let (l, r) = a.split_once('=')?;
    if r.starts_with('=') {
        return None;
    }
    let l = l.trim();
    (!l.is_empty() && l.chars().all(|c| c.is_ascii_alphanumeric() || c == '_')).then_some(l)
}

fn scan_all(sources: &[(&str, String)]) -> (Vec<(String, Site)>, Vec<String>) {
    let mut all = Vec::new();
    for (rel, text) in sources {
        for s in scan(rel, text) {
            all.push((rel.to_string(), s));
        }
    }
    let mut bad: Vec<String> = all
        .iter()
        .filter(|(_, s)| s.status == Status::Bypass)
        .map(|(f, s)| {
            format!(
                "{f}:{}: key site outside obj_key_as (shape {}): {}",
                s.line, s.shape, s.text
            )
        })
        .collect();
    // every exemption names exactly one site among the scanned sources
    for (f, t, _) in EXEMPT {
        let n = all
            .iter()
            .filter(|(rf, s)| rf == f && s.text == *t && matches!(s.status, Status::Exempt(_)))
            .count();
        if sources.iter().any(|(rel, _)| rel == f) && n != 1 {
            bad.push(format!(
                "{f}: exemption `{t}` matches {n} sites (want exactly 1)"
            ));
        }
    }
    (all, bad)
}

/// Where the emitted-program layer reaches a pinned site with the spelling `__proto__`.
#[derive(Debug, Clone, Copy)]
enum Reach {
    /// The `CORPUS` program (by id) whose emission renders this site's key as `["__proto__"]`.
    Corpus(&'static str),
    /// No program can make this site's key `__proto__`, with the reason (the source layer alone
    /// judges it).
    Unreached(&'static str),
}

/// The recognised (authority-routed) key sites, pinned EXACTLY: (file, enclosing fn, the site
/// line's trimmed text, reach). A pinned site the scan no longer finds (deleted, renamed, or
/// rewritten into a form the scan cannot see) is RED, and so is a routed site that is not pinned:
/// the inventory changes only with this table.
const PINNED: &[(&str, &str, &str, Reach)] = &[
    (
        "crates/pyths_codegen_js/src/emit.rs",
        "emit_func_def_q",
        "self.write(&format!(\"{}: {}\", Self::obj_key_as(py, KeyStyle::AsIs), js));",
        Reach::Unreached(
            "a component prop's key form is written only for a renamed binding, and the \
             binding of `__proto__` is not renamed (it destructures as the shorthand)",
        ),
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        "emit_dataclass_body",
        "\"{k}: this.{f}?.toDict?.() ?? this.{f}\",",
        Reach::Corpus("todict_nested"),
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        "emit_dataclass_body",
        "\"{k}: this.{f}.map(x => x?.toDict?.() ?? x)\",",
        Reach::Corpus("todict_list_nested"),
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        "emit_dataclass_body",
        "\"{k}: this.{f}\",",
        Reach::Corpus("todict_list_int"),
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        "emit_dataclass_body",
        "\"{k}: this.{f}\",",
        Reach::Corpus("todict_plain"),
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        "construction_key_open",
        "format!(\"{{ {}: \", Self::obj_key_as(name, KeyStyle::Quoted))",
        Reach::Corpus("construction"),
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        "emit_kwargs_value",
        "self.write(&format!(\"{}: \", Self::obj_key(name)));",
        Reach::Corpus("kwargs"),
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        "emit_kwargs_value",
        "self.write(&format!(\"{}: \", Self::obj_key(name)));",
        Reach::Corpus("kwargs_spread"),
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        "emit_psx_element",
        "\"{}: \",",
        Reach::Corpus("psx_component_prop"),
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        "emit_style_dict",
        "\"{}: \",",
        Reach::Unreached(
            "a style key is camel-cased (`react::snake_to_camel`), which never yields `__proto__`",
        ),
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        "emit_plain_dict_chunk_unstamped",
        "self.write(&format!(\"{}: \", Self::obj_key_as(s, KeyStyle::Quoted)));",
        Reach::Corpus("dict_literal"),
    ),
    (
        "crates/pyths_codegen_js/src/emit.rs",
        "write_react_prop_key",
        "self.write(&format!(\"{}: \", Self::obj_key_as(js_key, KeyStyle::Quoted)));",
        Reach::Corpus("create_element_kwargs"),
    ),
    (
        "crates/pyths_cli/src/commands/bundle.rs",
        "transform_unit",
        "format!(\"{}: {}\", pyths_codegen_js::JsCodegen::object_key(e), l)",
        Reach::Unreached(
            "the bundler's import destructuring, emitted by `pyths_cli`, not by this crate",
        ),
    ),
];

/// The difference between the routed sites found and `PINNED` (as multisets of file, fn, text).
fn pin_drift(all: &[(String, Site)]) -> Vec<String> {
    let key = |f: &str, func: &str, t: &str| format!("{f} fn {func}: {t}");
    let mut found: Vec<(String, usize)> = all
        .iter()
        .filter(|(_, s)| s.status == Status::Authority)
        .map(|(f, s)| (key(f, &s.func, &s.text), s.line))
        .collect();
    let mut bad = Vec::new();
    for (f, func, t, _) in PINNED {
        let k = key(f, func, t);
        if let Some(i) = found.iter().position(|(x, _)| *x == k) {
            found.remove(i);
        } else {
            bad.push(format!("recognised key site missing from the scan: {k}"));
        }
    }
    for (k, line) in found {
        bad.push(format!("routed key site not in PINNED (line {line}): {k}"));
    }
    bad
}

fn scanned_sources() -> Vec<(&'static str, String)> {
    let root = scan_root();
    SCANNED
        .iter()
        .map(|rel| {
            let text =
                std::fs::read_to_string(root.join(rel)).unwrap_or_else(|e| panic!("{rel}: {e}"));
            (*rel, text)
        })
        .collect()
}

/// ADVISORY report (never the gate; no assertion depends on it): the source-spelling inventory of key sites
/// in the scanned emitter files. The gate is the final-module sink (`module_sink::check_final_module` ->
/// `obj_key_sink::check_module_keys`), which judges the complete emitted text whichever file wrote it.
#[test]
fn obj_key_sites_advisory_report() {
    let sources = scanned_sources();
    let (all, bad) = scan_all(&sources);
    let auth = all
        .iter()
        .filter(|(_, s)| s.status == Status::Authority)
        .count();
    let exempt = all
        .iter()
        .filter(|(_, s)| matches!(s.status, Status::Exempt(_)))
        .count();
    println!(
        "[obj-key sites] inventory ({} key-position sites in {} sources):",
        all.len(),
        SCANNED.len()
    );
    for (f, s) in &all {
        let st = match &s.status {
            Status::Authority => "authority".to_string(),
            Status::Exempt(why) => format!("EXEMPT ({})", why.split(':').next().unwrap_or(why)),
            Status::Bypass => "BYPASS".to_string(),
        };
        println!("  {f}:{} shape {} {st}: {}", s.line, s.shape, s.text);
    }
    println!(
        "[obj-key sites] through the authority {auth}, exempt {exempt}, bypass {}",
        all.len() - auth - exempt
    );
    for b in &bad {
        println!("[obj-key sites] advisory: a source spelling not rendered by obj_key_as: {b}");
    }
    // the recognised set against PINNED (advisory)
    for (f, func, _, reach) in PINNED {
        match reach {
            Reach::Corpus(id) => println!("[obj-key pin] {f} fn {func}: emitted by corpus `{id}`"),
            Reach::Unreached(why) => {
                println!("[obj-key pin] {f} fn {func}: source layer only ({why})")
            }
        }
    }
    for d in pin_drift(&all) {
        println!("[obj-key pin] advisory: the routed key sites differ from PINNED: {d}");
    }
}

/// The paired negative control: each planted bypass shape is RED, the routed twin is green, and a
/// stale exemption is RED.
#[test]
fn the_key_site_scan_rejects_each_planted_bypass() {
    let wrap = |body: &str| format!("fn f(&mut self, name: &str, field: &Field) {{\n{body}\n}}\n");
    let planted: &[(&str, &str, &str)] = &[
        (
            "A positional",
            "self.write(&format!(\"{}: \", name));",
            "self.write(&format!(\"{}: \", Self::obj_key(name)));",
        ),
        (
            "A named",
            "self.write(&format!(\"{f}: this.{f}\", f = field.name));",
            "self.write(&format!(\"{k}: this.{f}\", k = Self::obj_key_as(&field.name, KeyStyle::AsIs), f = field.name));",
        ),
        (
            "A captured local",
            "let k = field.name.clone();\nself.write(&format!(\"{k}: v\"));",
            "let k = Self::obj_key_as(&field.name, KeyStyle::Quoted);\nself.write(&format!(\"{k}: v\"));",
        ),
        (
            "A brace-opened",
            "self.write(&format!(\"{{ {}: \", name));",
            "self.write(&format!(\"{{ {}: \", Self::obj_key_as(name, KeyStyle::Quoted)));",
        ),
        (
            "A comma-continued",
            "self.write(&format!(\", {}: {}\", name, v));",
            "self.write(&format!(\", {}: {}\", Self::obj_key(name), v));",
        ),
        (
            "A authority beside, key bare",
            "self.write(&format!(\"{}: {}\", name, Self::obj_key(other)));",
            "self.write(&format!(\"{}: {}\", Self::obj_key(name), other));",
        ),
        (
            "A prefix that can spell it",
            "self.write(&format!(\"__{}: 1\", name));",
            "self.write(&format!(\"__{}: 1\", Self::obj_key(name)));",
        ),
        (
            "B write-then-colon",
            "self.write(name);\nself.write(\": \");",
            "self.write(&Self::obj_key(name));\nself.write(\": \");",
        ),
        (
            "A double-quoted key",
            "self.write(&format!(\"\\\"{f}\\\": this.{f}\", f = field.name));",
            "self.write(&format!(\"\\\"{k}\\\": this.{f}\", k = Self::obj_key(&field.name), f = field.name));",
        ),
        (
            "A single-quoted key",
            "self.write(&format!(\"'{f}': this.{f}\", f = field.name));",
            "self.write(&format!(\"'{k}': this.{f}\", k = Self::obj_key(&field.name), f = field.name));",
        ),
        (
            "A quoted key with fixed text",
            "self.write(&format!(\"{{ \\\"__{}\\\" : 1\", name));",
            "self.write(&format!(\"{{ \\\"__{}\\\" : 1\", Self::obj_key(name)));",
        ),
        (
            "A whitespace before the colon",
            "self.write(&format!(\"{f} : this.{f}\", f = field.name));",
            "self.write(&format!(\"{k} : this.{f}\", k = Self::obj_key(&field.name), f = field.name));",
        ),
        (
            "A comma-continued, spaced",
            "self.write(&format!(\", {}\\t:{}\", name, v));",
            "self.write(&format!(\", {}\\t:{}\", Self::obj_key(name), v));",
        ),
        (
            "B quote-closed after a write",
            "self.write(name);\nself.write(\"\\\": \");",
            "self.write(&Self::obj_key(name));\nself.write(\"\\\": \");",
        ),
    ];
    for (what, bad_src, good_src) in planted {
        let bad = scan("planted.rs", &wrap(bad_src));
        assert!(
            bad.iter().any(|s| s.status == Status::Bypass),
            "planted bypass `{what}` stayed green: {bad:?}"
        );
        let good = scan("planted.rs", &wrap(good_src));
        assert!(
            !good.is_empty() && good.iter().all(|s| s.status == Status::Authority),
            "routed twin of `{what}` is not green: {good:?}"
        );
    }
    // shapes that are NOT key sites stay out of the inventory
    for not_key in [
        "self.write(&format!(\"this.{f}: x\", f = n));",
        "self.write(&format!(\"a ? {}: b\", n));",
        "self.writeln(&format!(\"{}_done: {{\", label));",
        "self.write(&format!(\"\\\"{c}.{f}: expected int\\\"\", c = a, f = b));",
        "self.write(&format!(\"case {}: \", n));",
        "let x = a.split(\":\");",
        "self.write(&format!(\"a ? \\\"{}\\\" : b\", n));",
        "self.write(&format!(\"f(\\\"{}\\\": 1)\", n));",
        "self.write(&format!(\"\\\"{}_done\\\": 1\", n));",
    ] {
        let s = scan("planted.rs", &wrap(not_key));
        assert!(s.is_empty(), "`{not_key}` is not a key site: {s:?}");
    }
    // a stale exemption (its file scanned, its site gone) is RED
    let src = wrap("self.write(&format!(\"{}: \", Self::obj_key(name)));");
    let (_, bad) = scan_all(&[("crates/pyths_codegen_js/src/emit.rs", src)]);
    assert!(
        bad.iter().any(|b| b.contains("exemption")),
        "a stale exemption stayed green: {bad:?}"
    );
    // the pin is exact: one pinned site dropped from the tree's inventory is RED, and one routed
    // site added is RED
    let (all, _) = scan_all(&scanned_sources());
    let mut fewer = all.clone();
    let k = fewer
        .iter()
        .position(|(_, s)| s.status == Status::Authority)
        .expect("a routed site");
    fewer.remove(k);
    assert!(
        pin_drift(&fewer)
            .iter()
            .any(|d| d.starts_with("recognised key site missing")),
        "a dropped pinned site stayed green"
    );
    let mut more = all.clone();
    more.push(more[k].clone());
    assert!(
        pin_drift(&more)
            .iter()
            .any(|d| d.starts_with("routed key site not in PINNED")),
        "an unpinned routed site stayed green"
    );
}

// The ECMA-262 tokenizer and the object-key walk of the emitted-program layer live in the shipped
// `obj_key_sink` module: `finish_layout` runs the walk over every module body (the sink).
/// The corpus: (id, Python source, computed `["__proto__"]` keys, `__proto__` member stores),
/// pinned. Every user name that the emitter can turn into an object key is spelled `__proto__`;
/// each program names (in `PINNED`) the source site it reaches.
const CORPUS: &[(&str, &str, usize, usize)] = &[
    (
        "todict_plain",
        "from dataclasses import dataclass\n@dataclass\nclass A:\n    __proto__: int\n    v: int = 2\n",
        1,
        1,
    ),
    (
        "todict_list_int",
        "from dataclasses import dataclass\n@dataclass\nclass B:\n    __proto__: list[int]\n",
        1,
        1,
    ),
    (
        "todict_nested",
        "from dataclasses import dataclass\n@dataclass\nclass In:\n    a: int = 1\n@dataclass\nclass C:\n    __proto__: In\n",
        1,
        1,
    ),
    (
        "todict_list_nested",
        "from dataclasses import dataclass\n@dataclass\nclass In:\n    a: int = 1\n@dataclass\nclass D:\n    __proto__: list[In]\n",
        1,
        1,
    ),
    (
        "kwargs",
        "def kw(**k):\n    return k\nk = kw(__proto__=1, toString=2)\n",
        1,
        0,
    ),
    (
        "kwargs_spread",
        "def kw(**k):\n    return k\nb = {'a': 1}\nm = kw(__proto__=1, **b)\n",
        1,
        0,
    ),
    (
        "construction",
        "def keep(f):\n    return f\n@keep\ndef __proto__():\n    return 1\n@keep\nclass __proto__:\n    pass\n",
        2,
        0,
    ),
    (
        "dict_literal",
        "d = {'__proto__': 2, 'constructor': 3}\ne = {\"__proto__\": {'__proto__': 1}}\n",
        3,
        0,
    ),
    (
        "psx_component_prop",
        "@component\ndef Card(x):\n    return div(x=1)\n@psx\ndef Row():\n    return Card(__proto__=1)\n",
        1,
        0,
    ),
    (
        "create_element_kwargs",
        "from react import create_element as h\nx = h(\"div\", __proto__=1)\ny = h(\"div\", {\"__proto__\": 1})\n",
        2,
        0,
    ),
    (
        "attribute_store",
        "class K:\n    pass\nk = K()\nk.__proto__ = 7\nsetattr(k, '__proto__', 8)\n",
        0,
        0,
    ),
];

fn compile_module(src: &str) -> String {
    let module = pyths_parser::parse(src).unwrap_or_else(|e| panic!("corpus parse: {e:?}\n{src}"));
    crate::codegen(&module)
}

/// The findings of the emitted-program layer over the corpus (empty = GREEN).
fn emitted_key_findings() -> Vec<String> {
    let mut bad = Vec::new();
    for (id, src, want_computed, want_stores) in CORPUS {
        bad.extend(judge_emitted(
            id,
            &compile_module(src),
            *want_computed,
            *want_stores,
        ));
    }
    // every pinned site that a program can reach names a corpus program that renders a key
    for (f, func, _, reach) in PINNED {
        if let Reach::Corpus(id) = reach {
            match CORPUS.iter().find(|c| c.0 == *id) {
                Some(c) if c.2 > 0 => {}
                _ => bad.push(format!(
                    "{f} fn {func}: reached by corpus `{id}`, which renders no computed key"
                )),
            }
        }
    }
    bad
}

/// The findings for ONE emitted program against its pins.
fn judge_emitted(id: &str, js: &str, want_computed: usize, want_stores: usize) -> Vec<String> {
    let mut bad = Vec::new();
    let w = walk_object_keys(js);
    for (line, text) in &w.setter_keys {
        bad.push(format!(
            "corpus `{id}`: emitted line {line} defines a literal `__proto__` key (the prototype setter): {text}"
        ));
    }
    println!(
        "[obj-key emitted] `{id}`: computed __proto__ keys {}, literal __proto__ keys {}, __proto__ member stores {}",
        w.computed_proto,
        w.setter_keys.len(),
        w.proto_stores.len()
    );
    if w.computed_proto != want_computed {
        bad.push(format!(
            "corpus `{id}`: {} computed `[\"__proto__\"]` keys, pinned {want_computed} (a site stopped rendering, or a new one appeared)",
            w.computed_proto
        ));
    }
    // a `__proto__` member store (the dataclass constructor's field store) runs the setter through
    // property access: a separate defect of the store, pinned here so that a NEW store is seen
    if w.proto_stores.len() != want_stores {
        bad.push(format!(
            "corpus `{id}`: {} `__proto__` member stores, pinned {want_stores}: {:?}",
            w.proto_stores.len(),
            w.proto_stores
        ));
    }
    bad
}

#[test]
fn emitted_object_keys_never_spell_the_proto_setter() {
    let bad = emitted_key_findings();
    assert!(
        bad.is_empty(),
        "the emitted program defines an object key outside obj_key_as:\n{}",
        bad.join("\n")
    );
}

/// The paired control of the emitted-program layer: the key authority itself reverted to the
/// literal key (`n623c_proto_literal_key`) turns every reached corpus program RED; and the walker
/// judges each JS key form by the ECMA-262 rule (planted snippets).
#[test]
fn the_emitted_key_walk_rejects_each_planted_setter_key() {
    crate::test_faults::set_thread(Some("n623c_proto_literal_key"));
    SINK_OFF.with(|c| c.set(true));
    let reverted: Vec<(&str, usize)> = CORPUS
        .iter()
        .map(|(id, src, ..)| {
            (
                *id,
                walk_object_keys(&compile_module(src)).setter_keys.len(),
            )
        })
        .collect();
    SINK_OFF.with(|c| c.set(false));
    crate::test_faults::set_thread(None);
    for ((id, n), (_, _, want, _)) in reverted.iter().zip(CORPUS) {
        assert_eq!(
            *n, *want,
            "corpus `{id}` under the literal-key fault: {n} literal keys, want {want}"
        );
    }
    // RED: the prototype setter, in every spelling of the key position
    for setter in [
        "x = ({__proto__: 1});",
        "x = {\"__proto__\": 1};",
        "x = {'__proto__': 1};",
        "x = { __proto__ : 1 };",
        "x = {__proto__ /* c */ : 1};",
        "x = {\n  __proto__\n  :\n  1};",
        "x = {\"__pro\\x74o__\": 1};",
        "x = {'__pro\\u0074o__': 1};",
        "x = {__proto\\u005f_: 1};",
        "x = {\"__proto\\\n__\": 1};",
        "x = {a: 1, __proto__: 2};",
        "x = {a: c ? 1 : 2, __proto__: 3};",
        "x = {a: {b: [1, {__proto__: 2}]}};",
        "f({__proto__: 1});",
        "return {__proto__: 1};",
        "const g = () => ({__proto__: 1});",
        "x = c ? {__proto__: 1} : 0;",
        "x = `a${ {__proto__: 1} }b`;",
        "x = `a${`b${ {__proto__: 1} }`}`;",
        "x = /{/.test(s) && {__proto__: 1};",
        "x = {get a() { return 1; }, __proto__: 2};",
        "x = {m() { return {__proto__: 1}; }};",
        "x = {[k]: 1, __proto__: 2};",
        "x = {...o, __proto__: 2};",
        "x = {1: 1, __proto__: 2};",
        "x = {1e+5: 1, 0x1F: 2, .5: 3, __proto__: 4};",
        "x = {async: 1, get: 2, set: 3, __proto__: 4};",
    ] {
        let w = walk_object_keys(setter);
        assert_eq!(
            w.setter_keys.len(),
            1,
            "planted setter key not seen: {setter}"
        );
    }
    // GREEN: ordinary definitions, and `__proto__` outside a key position
    for (ok, computed) in [
        ("x = {[\"__proto__\"]: 1};", 1),
        ("x = {['__proto__']: 1, b: {[\"__proto__\"]: 2}};", 2),
        ("x = {__proto__};", 0),
        ("x = {__proto__, a: 1};", 0),
        ("({__proto__ = 1} = o);", 0),
        ("x = {__proto__() { return 1; }};", 0),
        ("x = {get __proto__() { return 1; }};", 0),
        ("x = {async __proto__() {}, *__proto__() {}};", 0),
        ("x = \"{__proto__: 1}\";", 0),
        ("// {__proto__: 1}\nx = 1;", 0),
        ("/* {__proto__: 1} */ x = 1;", 0),
        ("x = `{__proto__: 1}`;", 0),
        ("x = `${a}{__proto__: 1}${b}`;", 0),
        ("x = /{__proto__: 1}/;", 0),
        ("{ __proto__: 1 }", 0),
        ("const g = () => { __proto__: 1 };", 0),
        ("if (a) { __proto__: for (;;) break __proto__; }", 0),
        ("switch (x) { case __proto__: { y = 1; } }", 0),
        ("class K { __proto__ = 1; __proto__() {} }", 0),
        ("x = a ? __proto__ : b;", 0),
        ("x = {a: b ? __proto__ : c};", 0),
        ("label: { y = 1; }", 0),
        ("outer: { __proto__: 1 }", 0),
        ("switch (x) { case 1: { __proto__: 2 } }", 0),
    ] {
        let w = walk_object_keys(ok);
        assert!(
            w.setter_keys.is_empty(),
            "not a setter key: {ok}: {:?}",
            w.setter_keys
        );
        assert_eq!(w.computed_proto, computed, "computed keys of {ok}");
    }
    // member stores are counted apart from keys
    let w = walk_object_keys("this.__proto__ = v; o[\"__proto__\"] = 1; o.__proto__ === p;");
    assert_eq!((w.proto_stores.len(), w.setter_keys.len()), (2, 0));
    // the pins are exact: a computed key that disappears (or appears), and a member store that
    // appears, are each RED
    let routed = "x = {[\"__proto__\"]: 1};";
    assert!(judge_emitted("p", routed, 1, 0).is_empty());
    assert!(judge_emitted("p", "x = {a: 1};", 1, 0)
        .iter()
        .any(|b| b.contains("computed `[\"__proto__\"]` keys, pinned 1")));
    assert!(judge_emitted("p", routed, 0, 0)
        .iter()
        .any(|b| b.contains("computed `[\"__proto__\"]` keys, pinned 0")));
    assert!(judge_emitted("p", "o.__proto__ = 1;", 0, 0)
        .iter()
        .any(|b| b.contains("member stores, pinned 0")));
}

/// #671: the SINK (`module_sink::check_final_module`, run by `finish_layout` on the complete module) refuses the
/// literal key in the shipped compile itself: every reached corpus program compiled under the literal-key fault
/// (the authority reverted, whichever file wrote the key) is an internal compiler error; the same programs
/// compile clean without the fault; and a literal key planted in a body handed straight to the check is RED.
#[test]
fn the_sink_refuses_a_literal_proto_key_in_the_shipped_compile() {
    for (id, src, want, _) in CORPUS {
        let m = pyths_parser::parse(src).unwrap();
        assert!(
            std::panic::catch_unwind(|| crate::codegen(&m)).is_ok(),
            "`{id}` compiles clean"
        );
        if *want == 0 {
            continue;
        }
        crate::test_faults::set_thread(Some("n623c_proto_literal_key"));
        let r = std::panic::catch_unwind(|| crate::codegen(&m));
        crate::test_faults::set_thread(None);
        let msg = r
            .err()
            .and_then(|e| e.downcast_ref::<String>().cloned())
            .unwrap_or_else(|| panic!("`{id}`: the literal key must be refused at the sink"));
        assert!(
            msg.contains("literal `__proto__` object key"),
            "`{id}`: {msg}"
        );
    }
}

/// Codex r1 B2: the sink judges the COMPLETE module, not the body. A literal `__proto__` key planted straight
/// into each layout piece that precedes the body (a module constant's initializer, the preamble) or into the
/// body, with an empty program body, in package and inline mode, is RED; the computed and member forms are GREEN.
#[test]
fn the_sink_judges_every_layout_piece() {
    use crate::emit::Plant;
    use crate::package_imports::tests::compile_err;
    for inline in [false, true] {
        for prog in ["", "print(1)\n"] {
            for (piece, text) in [
                (Plant::Const, "({__proto__: {marker: 1}})"),
                (Plant::Preamble, "const __planted = {__proto__: null};\n"),
                (Plant::Body, "const __planted = {a: 1, __proto__: 2};\n"),
                (Plant::Body, "const __planted = {'__proto__': 2};\n"),
            ] {
                let e = compile_err(prog, inline, None, vec![(piece, text.to_string())])
                    .unwrap_or_else(|| {
                        panic!("{piece:?} {text:?} inline={inline} prog={prog:?}: not RED")
                    });
                assert!(e.contains("literal `__proto__` object key"), "{e}");
            }
            for (piece, text) in [
                (Plant::Const, "({[\"__proto__\"]: {marker: 1}})"),
                (
                    Plant::Body,
                    "const __planted = {__proto__() { return 1; }}; __planted.__proto__;\n",
                ),
            ] {
                assert_eq!(
                    compile_err(prog, inline, None, vec![(piece, text.to_string())]),
                    None,
                    "{text}"
                );
            }
        }
    }
}

/// The runtime's literal-key allow-list equals the literal `__proto__` keys of every runtime package source (the
/// text an inline helper carries into a module); and dropping its entry turns a module that inlines the helper RED.
#[test]
fn runtime_proto_key_lines_equal_the_runtime_sources() {
    let mut found: Vec<String> = Vec::new();
    for (p, text) in pyths_runtime::runtime_package_files() {
        if p.ends_with(".js") {
            found.extend(
                walk_object_keys(text)
                    .setter_keys
                    .into_iter()
                    .map(|(_, t)| t),
            );
        }
    }
    found.sort();
    found.dedup();
    let mut listed: Vec<String> = RUNTIME_PROTO_KEY_LINES
        .iter()
        .map(|s| s.to_string())
        .collect();
    listed.sort();
    assert_eq!(
        found, listed,
        "RUNTIME_PROTO_KEY_LINES drifted from the runtime sources"
    );
    // a module whose inline runtime carries the listed line: GREEN, and RED with the entry dropped
    use crate::package_imports::tests::compile_err;
    let line = RUNTIME_PROTO_KEY_LINES[0];
    let plant = vec![(
        crate::emit::Plant::Body,
        format!("function __h(O, len, skip, start) {{\n    {line}\n}}\n"),
    )];
    assert_eq!(compile_err("print(1)\n", true, None, plant.clone()), None);
    let e = compile_err("print(1)\n", true, Some(line), plant).expect("RED");
    assert!(e.contains("literal `__proto__` object key"), "{e}");
}
