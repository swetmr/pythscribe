//! #jsrt r2 -- THE one JS-reserved-word rule shared by the two JS-emitting backends.
//!
//! A Python identifier that spells a JS reserved / contextual / strict-mode word (`default`,
//! `let`, `new`, `delete`, ...) cannot be a JS binding, and `export function default` is a
//! SyntaxError, so BOTH emitters escape it as `<name>$` (#439):
//!
//! * `pyths_codegen_js::reserved::export_name` -- the MODULE-INTERFACE name of a user binding
//!   (`export { pyLen$ as pyLen }`, `export function default$`, the `.d.ts` declaration, the name a
//!   compiled importer requests);
//! * `pyths_codegen_wasm::bridge::sanitize_js_param` -- the glue's export name (`export function
//!   default$`, its `__pyx$default$` exact twin) and its wrapper parameter bindings.
//!
//! The JS module's `import { __pyx$<n> as ... } from "./m.glue.js"` and the glue's `export {
//! <n> as __pyx$<n> }` therefore agree BY CONSTRUCTION: both `<n>` are this function of the Python
//! name. Before r2 the glue kept a hand-mirrored copy of the list and codegen_js requested
//! `sanitize_ident(name)` (`__pyx$pyMax$`) while the glue exported `__pyx$pyMax` -- the B2 link
//! error. `pyths_syntax` is the one crate both backends already depend on, which is why the rule
//! lives here (next to `ast::runtime_ref`, the other cross-backend naming marker).
//!
//! The ECMA-262 reserved words that are also Python hard keywords (`break`, `class`, `continue`,
//! `else`, `for`, `if`, `return`, `try`, `while`, `with`) are listed too: such a keyword never lexes
//! as a NAME in ASCII, but a non-ASCII spelling whose NFKC form is the keyword (`ｉｆ`) is the NAME
//! `if` (CPython classifies keywords on the source text, `Parser/pegen.c:_PyPegen_fill_token`).
//! The list therefore covers ECMA-262 entirely (`ecma_in_reserved_list`,
//! verification/PythExpandVerify.lean). Mirrored verbatim by `jsReservedWords` there (52 words;
//! `#guard jsReservedWords.length = 52`).

use std::borrow::Cow;

/// True iff `s` is one of the 52 JS reserved / contextual words that can be a Python NAME (the last
/// ten are Python keywords, reachable as a NAME through NFKC: `ｉｆ` is the name `if`).
pub fn is_js_reserved_word(s: &str) -> bool {
    matches!(
        s,
        "let"
            | "const"
            | "var"
            | "new"
            | "function"
            | "this"
            | "typeof"
            | "delete"
            | "void"
            | "switch"
            | "case"
            | "default"
            | "catch"
            | "do"
            | "enum"
            | "export"
            | "extends"
            | "instanceof"
            | "throw"
            | "static"
            | "debugger"
            | "null"
            | "true"
            | "false"
            | "undefined"
            | "NaN"
            | "Infinity"
            | "arguments"
            | "eval"
            | "await"
            | "yield"
            | "super"
            | "implements"
            | "interface"
            | "package"
            | "private"
            | "protected"
            | "public"
            | "finally"
            | "in"
            | "of"
            | "import"
            | "break"
            | "class"
            | "continue"
            | "else"
            | "for"
            | "if"
            | "return"
            | "try"
            | "while"
            | "with"
    )
}

/// The #439 escape: `<name>$` iff `name` is a JS reserved word, else `name` verbatim. A pure
/// function of the name, so every emitter that calls it spells the same identifier.
pub fn escape_js_reserved(name: &str) -> Cow<'_, str> {
    if is_js_reserved_word(name) {
        Cow::Owned(format!("{}$", name))
    } else {
        Cow::Borrowed(name)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_list_has_52_words_and_escapes_only_them() {
        const WORDS: [&str; 52] = [
            "let",
            "const",
            "var",
            "new",
            "function",
            "this",
            "typeof",
            "delete",
            "void",
            "switch",
            "case",
            "default",
            "catch",
            "do",
            "enum",
            "export",
            "extends",
            "instanceof",
            "throw",
            "static",
            "debugger",
            "null",
            "true",
            "false",
            "undefined",
            "NaN",
            "Infinity",
            "arguments",
            "eval",
            "await",
            "yield",
            "super",
            "implements",
            "interface",
            "package",
            "private",
            "protected",
            "public",
            "finally",
            "in",
            "of",
            "import",
            "break",
            "class",
            "continue",
            "else",
            "for",
            "if",
            "return",
            "try",
            "while",
            "with",
        ];
        for w in WORDS {
            assert!(is_js_reserved_word(w), "{w}");
            assert_eq!(escape_js_reserved(w), format!("{w}$"));
        }
        for w in ["pyLen", "PyDict", "Class", "foo", "default$", "Object"] {
            assert!(!is_js_reserved_word(w), "{w}");
            assert_eq!(escape_js_reserved(w), w);
        }
    }
}
