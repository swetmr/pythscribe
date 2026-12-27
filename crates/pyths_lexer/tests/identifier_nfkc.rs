//! An identifier token's value is the name CPython gives it: a non-ASCII identifier is
//! NFKC-normalised when the NAME is made (`Parser/pegen.c`, `_PyPegen_new_identifier`). Each row is
//! `unicodedata.normalize("NFKC", source)` from CPython 3.14.7 (Unicode 16.0.0).

use pyths_lexer::indent::lex;
use pyths_lexer::tokens::Token;

fn identifiers(src: &str) -> Vec<String> {
    lex(src)
        .unwrap_or_else(|e| panic!("{src:?} does not lex: {e:?}"))
        .into_iter()
        .filter_map(|t| match t.token {
            Token::Identifier(n) => Some(n),
            _ => None,
        })
        .collect()
}

#[test]
fn test_identifier_ascii_is_verbatim() {
    assert_eq!(identifiers("__x _A__x x1\n"), ["__x", "_A__x", "x1"]);
}

#[test]
fn test_identifier_non_ascii_is_nfkc_normalised() {
    for (src, want) in [
        ("\u{ff2b}", "K"),   // FULLWIDTH LATIN CAPITAL LETTER K
        ("_\u{ff3f}", "__"), // FULLWIDTH LOW LINE
        ("_\u{ff3f}Lead", "__Lead"),
        ("__\u{ff58}", "__x"),
        ("__x\u{ff3f}\u{ff3f}", "__x__"),
        ("\u{fb01}", "fi"),     // LATIN SMALL LIGATURE FI
        ("e\u{301}", "\u{e9}"), // decomposed -> composed
        ("\u{e9}", "\u{e9}"),   // already normal
        ("\u{212b}", "\u{c5}"), // ANGSTROM SIGN -> A WITH RING ABOVE
        ("\u{5909}\u{91cf}", "\u{5909}\u{91cf}"),
        ("\u{1d400}", "A"), // MATHEMATICAL BOLD CAPITAL A (non-BMP)
    ] {
        assert_eq!(identifiers(&format!("{src}\n")), [want], "{src:?}");
    }
}

#[test]
fn test_identifier_string_literal_is_not_normalised() {
    let toks = lex("s = \"\u{ff2b}\"\n").unwrap();
    assert!(toks
        .iter()
        .any(|t| matches!(&t.token, Token::String_(v) if v == "\u{ff2b}")));
}

/// A spelling whose normal form is a keyword is a NAME (CPython classifies keywords on the source
/// text, `Parser/pegen.c:_PyPegen_fill_token`, and never reclassifies the normal form); every
/// keyword but the three constants is an ordinary name after normalisation.
#[test]
fn test_identifier_normalising_to_a_keyword_is_a_name() {
    // every hard keyword of CPython 3.14.7's `keyword.kwlist` but the three constants
    const KWS: [&str; 32] = [
        "and", "as", "assert", "async", "await", "break", "class", "continue", "def", "del",
        "elif", "else", "except", "finally", "for", "from", "global", "if", "import", "in", "is",
        "lambda", "nonlocal", "not", "or", "pass", "raise", "return", "try", "while", "with",
        "yield",
    ];
    for kw in KWS {
        // the first letter fullwidth (U+FF41.. for a..z)
        let mut cs = kw.chars();
        let first = cs.next().unwrap();
        let fw = char::from_u32(first as u32 - 'a' as u32 + 0xff41).unwrap();
        let src = format!("{fw}{} = 1\n", cs.as_str());
        assert_eq!(identifiers(&src), [kw], "{src:?}");
    }
    // the ASCII keyword itself is still the keyword
    assert!(identifiers("if x:\n    pass\n") == ["x"]);
}

/// `None` / `True` / `False` spelled through normalisation are rejected, as
/// `Python/ast.c:validate_name` does (`identifier field can't represent 'None' constant`).
#[test]
fn test_identifier_normalising_to_a_constant_is_refused() {
    for src in ["\u{ff2e}one = 1\n", "x = \u{ff34}rue\n", "\u{ff26}alse\n"] {
        assert!(lex(src).is_err(), "{src:?}");
    }
}
