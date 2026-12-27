//! #jsrt -- THE one authority for the USER-identifier -> JS-identifier mapping of the JS backend
//! (`sanitize_ident`: the LOCAL binding name; `export_name`: the MODULE-INTERFACE name) and for the
//! set of RUNTIME-HELPER names the local mapping must keep away from.
//!
//! SCOPE (r2, SF-3): this module closes the RUNTIME-HELPER namespace -- the names the emitter
//! itself binds in the module scope the user's code shares (the runtime import surface and the
//! inline prelude's declarations). It does NOT cover the JS globals the emitted code references
//! verbatim (`Object.is`, `Number.isInteger`, `Array.from`, `String(...)`, `Math`, ...) nor the
//! React bindings PSX emits (`createElement`, `Fragment`, the hook imports): a user binding of one
//! of those still shadows it (backlog v0.2.11, "JS runtime-helper namespace", the JS-global arm).
//!
//! The JS identifier space of an emitted module is partitioned (see `js_temps.rs` for the
//! compiler-temporary partition `$<family>...`):
//!
//! * RUNTIME helpers: every runtime-helper name the emitter can reference in USER-scope code --
//!   the runtime import surface `EMITTABLE_RUNTIME_SYMBOLS` (`py*`, `__py*`, `Py*`, `__UNBOUND`,
//!   `__reqNum`, `need_runtime` is its SOLE write path) -- plus every top-level declaration of the
//!   inline runtime (`pyths run` / `bundle` embed the helpers in the SAME module scope as the
//!   user's code).
//! * USER names: a Python identifier `n` is emitted as `n` -- unless `n` spells a JS reserved word
//!   (`let`, `default`, ...) or a runtime helper, in which case it is emitted as `n$` EVERYWHERE it
//!   is a JS binding or reference (`$` is not a Python identifier character, so the escape can never
//!   collide with another user name; `sanitize_injective`, verification/PythExpandVerify.lean).
//!
//! The bug class this closes (found by the #jstmp audit): the runtime namespace was user-bindable
//! inside a function -- `def g(xs): pyLen = lambda x: 99; return len(xs)` returned 99 (CPython 2),
//! a function-local `pyPrint = ...` made `print` print nothing, `__pyF = lambda x: 100` made
//! `1.5 + 2.0` return 100 -- because the user's `let pyLen` shadowed the module-level import that
//! the emitted `pyLen(xs)` resolves to. At module level the same bindings were a loud redeclaration
//! SyntaxError (or, for a helper the module did not import, an exported JS name `pyLen` that a
//! compiled importer could not tell from the runtime's).
//!
//! ONE source of truth, nothing hand-copied: [`compiler_reserved_names`] is DERIVED, at first use,
//! from `EMITTABLE_RUNTIME_SYMBOLS` (the checked manifest `need_runtime` debug-asserts against, and
//! that `runtime_export_surface_covers_all_emittable_symbols` binds to BOTH package entry points) and
//! from the top-level declarations of the full inline runtime text (`emit_inline_runtime` over the
//! whole manifest), MINUS the Python builtins among them (the builtin exception classes: `ValueError`
//! is a Python name the user may legitimately shadow -- the #491 domain -- and the emitter imports it
//! under its Python spelling). A new emitter helper therefore becomes reserved the moment it is
//! added to the manifest (it cannot be emitted otherwise); a new inline helper the moment it is
//! declared. The committed mirror `verification/reserved-names.txt` (the Lean model's generated
//! table, `ReservedData.lean`) is drift-gated by `reserved_controls.rs`.
//!
//! Scope argument (why the SILENT class is closed by the manifest alone): the emitted user body is
//! IDENTICAL in the package and inline paths (`JsCodegen::new_inline` only swaps the prelude), so a
//! user-scope reference to a helper that is not imported would be a ReferenceError in the package
//! path -- every user-scope helper reference is `need_runtime`'d, i.e. in the manifest. A user
//! binding of an inline-ONLY helper (`__seqLt`, `__norm`, ...) inside a FUNCTION cannot shadow
//! anything (the helper bodies resolve their references in module scope); at MODULE level it was a
//! loud redeclaration. The inline names are reserved too, so that program compiles and runs.
//!
//! MODULE INTERFACE (r2, the B1/B2/B3/SF-1 root): the local escape is PRIVATE to the module. A
//! user binding's name on the module boundary -- what `export` publishes, what a compiled importer
//! requests, what `import m as H; H.n` / `getattr` read, what the bundler's namespace getters and
//! the `.d.ts` declare, what the WASM glue exports -- is [`export_name`]: the PYTHON name, escaped
//! `<name>$` only for a JS reserved word (the #439 contract, shared with the glue through
//! `pyths_syntax::js_reserved`). So `def pyLen` is emitted `function pyLen$` and published
//! `export { pyLen$ as pyLen }`; an importer always requests the verbatim Python name and binds it
//! locally, `import { pyLen as pyLen$ }`, whether the source is a compiled sibling or an external
//! package (so no sibling-vs-package guess). `default` keeps `default$` on BOTH sides: `export {
//! default$ as default }` would be the ESM default export, which `__default__ = X` already emits.
//! Every export / import / `.d.ts` / glue-import site goes through `JsCodegen::write_export`,
//! `JsCodegen::emit_renamed_exports` and `export_name` -- never a hand-spelled `export `.
//! Before r2 the branch exported the LOCAL image (`export function pyLen$`), so a sibling's
//! `H.pyStr` read None, `hasattr` was False and `H.pyLen(...)` raised (silent wrong values), and the
//! glue link failed (`__pyx$pyMax$` requested, `__pyx$pyMax` exported).

use std::borrow::Cow;
use std::collections::{BTreeSet, HashSet};
use std::sync::OnceLock;

/// JS reserved / contextual words that are legal Python identifiers and would be invalid (or
/// semantically different) JS binding names. THE list is `pyths_syntax::js_reserved` (shared with
/// the WASM glue so the two emitters cannot drift); this is its codegen_js name.
pub fn is_js_reserved_word(s: &str) -> bool {
    pyths_syntax::js_reserved::is_js_reserved_word(s)
}

/// The MODULE-INTERFACE name of a user binding `name`: the Python name, escaped `<name>$` only for
/// a JS reserved word (`pyths_syntax::js_reserved::escape_js_reserved`, the #439 contract the
/// WASM glue's `sanitize_js_param` applies to ITS exports -- so `__pyx$<export_name(n)>` is the
/// glue entry a compiled module imports, by construction). Used for: the `export { local as
/// public }` list (`JsCodegen::emit_renamed_exports`), the name a compiled importer requests
/// (`from m import n` -> `import { n as n$ }`), the `.d.ts` declarations, and the glue import.
/// Runtime-helper names are NOT escaped here: `export { pyLen$ as pyLen }` publishes the Python
/// name, so `import m as H; H.pyLen`, `getattr(H, "pyLen")`, the bundler's namespace getters and
/// a hand-written JS consumer all see `pyLen`.
pub fn export_name(name: &str) -> Cow<'_, str> {
    pyths_syntax::js_reserved::escape_js_reserved(name)
}

/// A Python builtin name (function / type / value / exception class). These are NEVER reserved:
/// the emitter imports the exception classes under their Python spelling precisely so that a user
/// shadow (`ValueError = ...`, `class ValueError(Exception)`) is ordinary Python builtin shadowing.
fn is_python_builtin(name: &str) -> bool {
    crate::emit::is_python_builtin_name(name)
        || crate::emit::builtin_exception_names()
            .iter()
            .any(|e| e == name)
}

/// The lexer's identifier shape `[A-Za-z_][A-Za-z0-9_]*` -- the only names a user can spell.
pub fn is_python_identifier(s: &str) -> bool {
    let mut chars = s.chars();
    match chars.next() {
        Some(c) if c.is_ascii_alphabetic() || c == '_' => {}
        _ => return false,
    }
    chars.all(|c| c.is_ascii_alphanumeric() || c == '_')
}

/// The identifier declared by a TOP-LEVEL (column-0) JS declaration line of the inline runtime:
/// `function f(`, `async function f(`, `function* f(`, `class C`, `const x`, `let x`, `var x`.
/// Helper bodies are indented, so a column-0 declaration is a module-scope binding; the inline
/// prelude is assembled from column-0 hand blocks and from whole top-level slices of the package
/// runtime (`#170` extractor), both of which keep that shape. `reserved_controls.rs` checks this
/// scanner against an independent brace-depth scanner of the same text and against node.
pub fn top_level_declared_name(line: &str) -> Option<&str> {
    let rest = if let Some(r) = line.strip_prefix("async function") {
        r
    } else if let Some(r) = line.strip_prefix("function") {
        r
    } else if let Some(r) = line.strip_prefix("class ") {
        return Some(ident_prefix(r)).filter(|s| !s.is_empty());
    } else if let Some(r) = line
        .strip_prefix("const ")
        .or_else(|| line.strip_prefix("let "))
        .or_else(|| line.strip_prefix("var "))
    {
        return Some(ident_prefix(r)).filter(|s| !s.is_empty());
    } else {
        return None;
    };
    // `function` / `async function` / `function*`: an optional `*`, then whitespace, then the name.
    let rest = rest.strip_prefix('*').unwrap_or(rest);
    if !rest.starts_with(char::is_whitespace) {
        return None;
    }
    Some(ident_prefix(rest.trim_start())).filter(|s| !s.is_empty())
}

/// #661 r8 / #667: EVERY name a top-level (column-0) declaration statement of a JS text binds --
/// `function` / `async function` / `function*` / `class` (one name), and EVERY declarator of a
/// `const` / `let` / `var` statement, which may be grouped (`const A = 1, B = 2;`), span lines, and
/// destructure (`const { a, b: c, ...d } = o, [e, , f = 1] = xs;`). The first-declarator-only
/// reading ([`top_level_declared_name`]) missed `B`: a user binding `B = 1` then redeclared it in the
/// inline module (`SyntaxError: Identifier 'B' has already been declared`). Initializers are
/// skipped with bracket depth, strings, template literals (with `${...}` nesting), comments and
/// regex literals; a statement ends at a depth-0 `;`, or at a depth-0 line break whose next line
/// starts at column 0 (ASI). `reserved_controls.rs` checks the result against node's own view of
/// the module scope.
pub fn top_level_declared_names(text: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut off = 0usize;
    for line in text.split_inclusive('\n') {
        let kw = ["const ", "let ", "var "]
            .iter()
            .find(|k| line.starts_with(*k))
            .map(|k| k.len());
        if let Some(k) = kw {
            // a declarator list, possibly a destructuring pattern (`var { a } = o`)
            let mut names = Vec::new();
            let _ = js_scan::declarators(text.as_bytes(), off + k, &mut names);
            if names.is_empty() {
                names.extend(top_level_declared_name(line).map(str::to_string));
            }
            out.extend(names);
        } else if let Some(first) = top_level_declared_name(line) {
            out.push(first.to_string());
        }
        off += line.len();
    }
    out
}

/// A small JS lexer for [`top_level_declared_names`]: declarator lists, binding patterns, and
/// expression skipping (brackets, strings, templates, comments, regex literals).
mod js_scan {
    fn is_id(c: u8) -> bool {
        c.is_ascii_alphanumeric() || c == b'_' || c == b'$'
    }

    /// Skip whitespace and comments.
    pub fn ws(b: &[u8], mut i: usize) -> usize {
        loop {
            while i < b.len() && b[i].is_ascii_whitespace() {
                i += 1;
            }
            if b[i..].starts_with(b"//") {
                while i < b.len() && b[i] != b'\n' {
                    i += 1;
                }
            } else if b[i..].starts_with(b"/*") {
                i += 2;
                while i < b.len() && !b[i..].starts_with(b"*/") {
                    i += 1;
                }
                i = (i + 2).min(b.len());
            } else {
                return i;
            }
        }
    }

    fn ident(b: &[u8], i: usize) -> (usize, &str) {
        let mut j = i;
        while j < b.len() && is_id(b[j]) {
            j += 1;
        }
        (j, std::str::from_utf8(&b[i..j]).unwrap_or(""))
    }

    /// Skip a quoted string starting at `b[i]` (the quote).
    fn string(b: &[u8], mut i: usize) -> usize {
        let q = b[i];
        i += 1;
        while i < b.len() && b[i] != q {
            if b[i] == b'\\' {
                i += 1;
            }
            i += 1;
        }
        (i + 1).min(b.len())
    }

    /// Skip a template literal starting at `b[i]` (the backtick), `${...}` substitutions included.
    fn template(b: &[u8], mut i: usize) -> usize {
        i += 1;
        while i < b.len() && b[i] != b'`' {
            if b[i] == b'\\' {
                i += 2;
                continue;
            }
            if b[i..].starts_with(b"${") {
                i = expr(b, i + 2, b"}", false);
                i += 1; // the closing `}`
                continue;
            }
            i += 1;
        }
        (i + 1).min(b.len())
    }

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

    /// Skip an expression from `i` until a depth-0 byte in `stop` (returned position points AT it),
    /// or -- when `stmt` -- a depth-0 line break followed by a column-0 non-space byte (ASI between
    /// top-level statements), or the end of the text.
    pub fn expr(b: &[u8], mut i: usize, stop: &[u8], stmt: bool) -> usize {
        let mut depth = 0i32;
        let mut last: u8 = b'='; // the last significant byte (`x` = a word): regex vs division
        let mut last_word = String::new();
        while i < b.len() {
            let c = b[i];
            if depth == 0 && stop.contains(&c) {
                return i;
            }
            if c == b'\n' && depth == 0 && stmt {
                if let Some(&n) = b.get(i + 1) {
                    if !n.is_ascii_whitespace() && !matches!(n, b')' | b']' | b'}' | b'.' | b',') {
                        return i;
                    }
                }
            }
            if b[i..].starts_with(b"//") || b[i..].starts_with(b"/*") {
                i = ws(b, i);
                continue;
            }
            match c {
                b'"' | b'\'' => {
                    i = string(b, i);
                    last = b'x';
                    last_word.clear();
                    continue;
                }
                b'`' => {
                    i = template(b, i);
                    last = b'x';
                    last_word.clear();
                    continue;
                }
                b'/' => {
                    let regex = !(last == b'x' || last == b')' || last == b']')
                        || (last == b'x' && EXPR_KEYWORDS.contains(&last_word.as_str()));
                    if regex {
                        i += 1;
                        let mut class = false;
                        while i < b.len() && (b[i] != b'/' || class) && b[i] != b'\n' {
                            if b[i] == b'\\' {
                                i += 1;
                            } else if b[i] == b'[' {
                                class = true;
                            } else if b[i] == b']' {
                                class = false;
                            }
                            i += 1;
                        }
                        i += 1;
                        while i < b.len() && is_id(b[i]) {
                            i += 1; // flags
                        }
                        last = b'x';
                        last_word.clear();
                        continue;
                    }
                }
                _ => {}
            }
            if is_id(c) {
                let (j, w) = ident(b, i);
                last_word = w.to_string();
                last = b'x';
                i = j;
                continue;
            }
            match c {
                b'(' | b'[' | b'{' => depth += 1,
                b')' | b']' | b'}' => {
                    if depth == 0 {
                        return i; // the enclosing construct's closer
                    }
                    depth -= 1;
                }
                _ => {}
            }
            if !c.is_ascii_whitespace() {
                last = c;
                last_word.clear();
            }
            i += 1;
        }
        i
    }

    /// A binding target at `i`: an identifier, or an object / array destructuring pattern; every
    /// bound identifier is pushed. Returns the position after it.
    pub fn pattern(b: &[u8], i: usize, out: &mut Vec<String>) -> usize {
        let i = ws(b, i);
        match b.get(i) {
            Some(b'{') => {
                let mut i = i + 1;
                loop {
                    i = ws(b, i);
                    match b.get(i) {
                        None => return i,
                        Some(b'}') => return i + 1,
                        Some(b',') => {
                            i += 1;
                            continue;
                        }
                        _ => {}
                    }
                    if b[i..].starts_with(b"...") {
                        i = pattern(b, i + 3, out);
                    } else {
                        // the property key: an identifier, a string, a number or `[computed]`
                        let (key_end, key) = match b[i] {
                            b'"' | b'\'' => (string(b, i), None),
                            b'[' => (expr(b, i + 1, b"]", false) + 1, None),
                            _ => {
                                let (j, w) = ident(b, i);
                                (j, Some(w.to_string()))
                            }
                        };
                        if key_end == i {
                            return i; // not a pattern we understand
                        }
                        i = ws(b, key_end);
                        if b.get(i) == Some(&b':') {
                            i = pattern(b, i + 1, out);
                        } else if let Some(k) = key {
                            out.push(k); // shorthand `{ a }` binds `a`
                        }
                    }
                    i = ws(b, i);
                    if b.get(i) == Some(&b'=') {
                        i = expr(b, i + 1, b",}", false);
                    }
                }
            }
            Some(b'[') => {
                let mut i = i + 1;
                loop {
                    i = ws(b, i);
                    match b.get(i) {
                        None => return i,
                        Some(b']') => return i + 1,
                        Some(b',') => {
                            i += 1; // a hole, or the separator
                            continue;
                        }
                        _ => {}
                    }
                    if b[i..].starts_with(b"...") {
                        i += 3;
                    }
                    let j = pattern(b, i, out);
                    if j == i {
                        return i;
                    }
                    i = ws(b, j);
                    if b.get(i) == Some(&b'=') {
                        i = expr(b, i + 1, b",]", false);
                    }
                }
            }
            Some(&c) if is_id(c) && !c.is_ascii_digit() => {
                let (j, w) = ident(b, i);
                out.push(w.to_string());
                j
            }
            _ => i,
        }
    }

    /// The declarator list of a `const` / `let` / `var` statement starting at `i` (after the
    /// keyword): `target [= init] (, target [= init])*`.
    pub fn declarators(b: &[u8], mut i: usize, out: &mut Vec<String>) -> usize {
        loop {
            let j = pattern(b, i, out);
            if j == i {
                return i;
            }
            i = ws(b, j);
            if b.get(i) == Some(&b'=') {
                i = expr(b, i + 1, b",;", true);
            }
            if b.get(i) == Some(&b',') {
                i += 1;
                continue;
            }
            return i;
        }
    }
}

fn ident_prefix(s: &str) -> &str {
    let end = s
        .char_indices()
        .find(|(_, c)| !(c.is_ascii_alphanumeric() || *c == '_' || *c == '$'))
        .map(|(i, _)| i)
        .unwrap_or(s.len());
    &s[..end]
}

/// Every top-level declaration of the FULL inline runtime (the prelude `pyths run` embeds when a
/// program needs every helper), sorted and deduplicated. Computed ONCE per process (relfix2 M2): the
/// render is a pure function of the manifest, and a caller that looks a name up per reserved name
/// (about 1100 renders) ran for hours in the debug profile `cargo test --workspace` uses.
pub fn inline_runtime_top_level_names() -> &'static [String] {
    static NAMES: OnceLock<Vec<String>> = OnceLock::new();
    NAMES.get_or_init(|| {
        let text = crate::emit::inline_runtime_for_test(crate::emit::EMITTABLE_RUNTIME_SYMBOLS);
        // #661 r8 / #667: every declarator of every top-level statement, not the first name of a line
        let names: BTreeSet<String> = top_level_declared_names(&text).into_iter().collect();
        names.into_iter().collect()
    })
}

/// The compiler-reserved set: every name the emitter can reference in user scope, or declares in
/// the module scope the user's code shares -- minus the Python builtins -- restricted to names a
/// user can spell. Sorted; computed once per process.
pub fn compiler_reserved_names() -> &'static [&'static str] {
    static NAMES: OnceLock<Vec<&'static str>> = OnceLock::new();
    NAMES.get_or_init(|| {
        let mut set: BTreeSet<String> = BTreeSet::new();
        for n in crate::emit::EMITTABLE_RUNTIME_SYMBOLS {
            set.insert((*n).to_string());
        }
        for n in inline_runtime_top_level_names() {
            set.insert(n.clone());
        }
        set.into_iter()
            .filter(|n| is_python_identifier(n) && !is_python_builtin(n))
            .map(|n| &*Box::leak(n.into_boxed_str()))
            .collect()
    })
}

fn reserved_set() -> &'static HashSet<&'static str> {
    static SET: OnceLock<HashSet<&'static str>> = OnceLock::new();
    SET.get_or_init(|| compiler_reserved_names().iter().copied().collect())
}

/// True iff a user identifier spelled `name` would collide with a runtime helper.
pub fn is_compiler_reserved(name: &str) -> bool {
    reserved_set().contains(name)
}

/// The jsrt mutant: the pre-fix `sanitize_ident` (JS reserved words only; the runtime namespace
/// user-bindable). `pyths --test-fault js_reserved_in_user_ns` / `test_faults::set_thread`.
pub const FAULT_RESERVED_IN_USER_NS: &str = "js_reserved_in_user_ns";

/// Sanitize a Python identifier emitted into a JS *binding* or *reference* position (variable /
/// function / param / class name, import alias, export, `.d.ts` export, and every reference). A
/// pure function of the name: every occurrence of the same Python binding renames identically, so
/// no scope tracking is needed. Member access (`obj.pyLen`), dict / kwargs keys and other
/// property positions are emitted through other paths and stay verbatim (already-legal JS, and a
/// different namespace -- `obj.pyLen` must stay `obj.pyLen`).
pub fn sanitize_ident(name: &str) -> Cow<'_, str> {
    let reserved = is_js_reserved_word(name)
        || (!crate::test_faults::is_active(FAULT_RESERVED_IN_USER_NS)
            && is_compiler_reserved(name))
        || is_inline_escaped(name);
    if reserved {
        Cow::Owned(format!("{}$", name))
    } else {
        Cow::Borrowed(name)
    }
}

// ── #730: the single-file emissions (`pyths run` / `bundle` / `test`) ──────────────────────────────────
// There the inline runtime and the program share ONE module scope, so a program's MODULE-LEVEL binding of
// a JS global the runtime reads (`class Error`, `Map = ...`, `import math as Math`) or of a name the runtime
// declares at top level without reserving it (the builtin exception classes: `class ValueError`) would
// change what the runtime's own references mean (TDZ, a foreign value, a redeclaration). For the length of
// one inline emission such a name is escaped like a reserved one (`Error$`, every binding and reference of
// that program; the Python name stays on the module interface and in `__name__`). A package-path emission
// never enters the scope: its runtime is another module, and its output is unchanged.

/// The JS globals the full inline runtime references: every identifier token of its text that, at the end
/// of that module, resolves to `globalThis[n]` -- node's answer, written and drift-gated by
/// `reserved_controls::inline_runtime_globals_table_is_in_sync` (`PYTHS_REGEN_INLINE_GLOBALS=1` rewrites).
pub const INLINE_RUNTIME_GLOBALS_TABLE: &str = include_str!("inline_runtime_globals.txt");

/// The parsed [`INLINE_RUNTIME_GLOBALS_TABLE`].
pub fn inline_runtime_globals() -> &'static HashSet<&'static str> {
    static SET: OnceLock<HashSet<&'static str>> = OnceLock::new();
    SET.get_or_init(|| {
        INLINE_RUNTIME_GLOBALS_TABLE
            .lines()
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
            .collect()
    })
}

/// Every name a single-file prelude can declare at its top level: the full render's declarations
/// ([`inline_runtime_top_level_names`]) and every top-level declaration of the package sources the extractor
/// slices from. A slice is pulled by any mention of its name, so one program's prelude can hold a declaration
/// the full render does not (`class PyTuple`, `__PY_STAMP_types`).
fn inline_prelude_names() -> &'static HashSet<String> {
    static SET: OnceLock<HashSet<String>> = OnceLock::new();
    SET.get_or_init(|| {
        let mut set: HashSet<String> = inline_runtime_top_level_names().iter().cloned().collect();
        for src in crate::emit::JsCodegen::inline_prelude_sources() {
            let mut text = String::with_capacity(src.len());
            for line in src.lines() {
                text.push_str(line.strip_prefix("export ").unwrap_or(line));
                text.push('\n');
            }
            set.extend(top_level_declared_names(&text));
        }
        set
    })
}

/// The #730 mutant: the inline escape set off (the base behaviour).
pub const FAULT_INLINE_GLOBALS_UNESCAPED: &str = "js_inline_globals_unescaped";

thread_local! {
    static INLINE_ESCAPES: std::cell::RefCell<Option<HashSet<String>>> =
        const { std::cell::RefCell::new(None) };
}

pub(crate) fn is_inline_escaped(name: &str) -> bool {
    INLINE_ESCAPES.with(|s| s.borrow().as_ref().is_some_and(|s| s.contains(name)))
}

/// The names the open inline emission renames (empty outside one): what the output check judges.
pub(crate) fn inline_escaped_names() -> HashSet<String> {
    INLINE_ESCAPES.with(|s| s.borrow().clone().unwrap_or_default())
}

thread_local! {
    /// The output checks' diagnostics of the last finished emission (`inline_name_sink::check` and
    /// `crm_reach::unlinked`, run by `JsCodegen::finish_layout`), taken by the entry points into its errors.
    static SINK_ERRORS: std::cell::RefCell<Vec<String>> = const { std::cell::RefCell::new(Vec::new()) };
}

pub(crate) fn put_sink_errors(errors: Vec<String>) {
    SINK_ERRORS.with(|e| e.borrow_mut().extend(errors));
}

/// Drain the output checks' diagnostics of the emission just finished.
pub fn take_sink_errors() -> Vec<String> {
    SINK_ERRORS.with(|e| std::mem::take(&mut *e.borrow_mut()))
}

/// The census control (`--test-fault js_inline_escape_all`): every module-level name of the program is renamed,
/// and the output check also judges every JS global of [`inline_runtime_globals`], so it reports every emitter
/// site that writes a binding's spelling and every site that writes a JS global on purpose.
pub const FAULT_INLINE_ESCAPE_ALL: &str = "js_inline_escape_all";

/// The scope of one inline emission; dropping it restores the enclosing state.
pub struct InlineEmission {
    prev: Option<HashSet<String>>,
}

impl Drop for InlineEmission {
    fn drop(&mut self) {
        let prev = self.prev.take();
        INLINE_ESCAPES.with(|s| *s.borrow_mut() = prev);
    }
}

/// Enter one inline emission of a program whose module-level bindings are `module_names`: the names among
/// them that are a JS global of [`inline_runtime_globals`] or a top-level declaration of the inline runtime
/// are escaped by [`sanitize_ident`] until the returned guard drops.
pub fn enter_inline_emission<'a>(
    module_names: impl IntoIterator<Item = &'a String>,
) -> InlineEmission {
    let escapes: HashSet<String> = if crate::test_faults::is_active(FAULT_INLINE_GLOBALS_UNESCAPED)
    {
        HashSet::new()
    } else if crate::test_faults::is_active(FAULT_INLINE_ESCAPE_ALL) {
        module_names
            .into_iter()
            .filter(|n| {
                is_python_identifier(n) && !is_compiler_reserved(n) && !is_js_reserved_word(n)
            })
            .cloned()
            .collect()
    } else {
        module_names
            .into_iter()
            .filter(|n| {
                // a reserved name is the reserved authority's (escaped in every path); this set adds the rest
                is_python_identifier(n)
                    && !is_compiler_reserved(n)
                    && (inline_runtime_globals().contains(n.as_str())
                        || inline_prelude_names().contains(n.as_str()))
            })
            .cloned()
            .collect()
    };
    let _ = take_sink_errors();
    let prev = INLINE_ESCAPES.with(|s| s.borrow_mut().replace(escapes));
    InlineEmission { prev }
}

/// The committed-table text (`verification/reserved-names.txt`): one name per line, sorted, with a
/// one-line header. The Lean model's `compilerReservedNames` is generated from it
/// (verification/gen-reserved-data.py), so the Lean `sanitizeIdent` is bound to THIS function's
/// derived set through a committed table, not through a hand transcription.
pub fn reserved_names_table() -> String {
    let mut s = String::from(
        "# GENERATED by pyths_codegen_js::reserved::compiler_reserved_names (cargo test \
         reserved_names_table_is_in_sync; PYTHS_REGEN_RESERVED_NAMES=1 rewrites). Do not edit.\n",
    );
    for n in compiler_reserved_names() {
        s.push_str(n);
        s.push('\n');
    }
    s
}
