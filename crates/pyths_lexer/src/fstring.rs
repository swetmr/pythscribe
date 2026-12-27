//! The ONE reader of f-string replacement fields, shared by the lexer (the extent of an f-string
//! token) and the parser (a field's extent, expression, conversion and spec): CPython reads both
//! with one tokenizer, so the two must never disagree about where a field or a literal ends.

/// The character stream the reader consumes (`.clone()` gives a look-ahead).
pub type Chars<'a> = std::iter::Peekable<std::str::Chars<'a>>;

/// One replacement field's text, as CPython's tokenizer reads it.
pub struct FieldText {
    /// Everything between the field's braces, verbatim (comments included).
    pub raw: String,
    /// The expression part (before the top-level `:`) VERBATIM, comments included: the source the
    /// executable expression is parsed from (CPython's parser consumes the tokenizer's tokens of
    /// the original source, `Parser/lexer/lexer.c:tok_get_normal_mode`).
    pub src: String,
    /// [`FieldText::src`] with every comment blanked (each of its bytes a space, its line break
    /// kept), byte for byte the same length, so an offset into one is an offset into the other:
    /// the conversion (`!r`) and the `=` are found here, where a comment cannot look like syntax.
    pub code: String,
    /// The expression part as CPython's `=` debug text spells it: [`ftstring_expr_text`] of
    /// [`FieldText::src`] (`{a # c\n=}` gives `a \n=`). Used ONLY for the text of a `=` field
    /// (`Parser/action_helpers.c:_PyPegen_formatted_value` reads `last_expr_buffer` only for a
    /// debug field); never parsed.
    pub debug: String,
    /// The format spec after the top-level `:`, verbatim (its nested fields included).
    pub spec: Option<String>,
    /// The spec's own text, or the spec of a field nested in it, holds a BARE line break (one no
    /// backslash consumed): CPython's `tok_get_fstring_mode` tests every character it reads in a
    /// format spec, after the backslash branch has taken the escaped one, so a single-quoted
    /// f-string refuses this field ("newlines are not allowed in format specifiers").
    pub spec_line_break: bool,
}

/// Read ONE replacement field: `chars` is just after its opening `{`; consumes up to and including
/// the matching `}`, or returns `None` when the text ends first. This is the ONE place a field's
/// extent and parts are decided (the fields of an f-string, fields nested in a format spec, and
/// fields of f-strings nested in a field, at any depth), mirroring CPython's tokenizer
/// (`Parser/lexer/lexer.c:tok_get_normal_mode` inside `INSIDE_FSTRING_EXPR`, then
/// `tok_get_fstring_mode` for the spec and for a nested f-string's literal parts):
/// - the EXPRESSION part: a string literal is read whole by [`read_string_literal`] (its prefix,
///   triple quotes, and an f-string's own fields), a `#` comment runs to the end of its line (a
///   `}`, `:`, `{` or quote in it is comment text), brackets nest, and at bracket depth 0 a `:`
///   starts the format spec and a `}` ends the field;
/// - the FORMAT SPEC part: `{` opens a nested field (read by this function), `}` ends the field,
///   a backslash is read by [`read_backslash`] (`\N{...}` is one escape, not a field), anything
///   else (including `#`, the alternate-form flag) is spec text.
///
/// `raw_mode`: the enclosing f-string is raw, so its format spec is raw too (`\N{` is no escape there).
pub fn read_field(raw_mode: bool, chars: &mut Chars<'_>) -> Option<FieldText> {
    let mut raw = String::new();
    // the expression part's source, comments included, and the same with comments blanked
    let mut src = String::new();
    let mut code = String::new();
    let mut spec: Option<String> = None;
    let mut depth = 0usize;
    let mut spec_line_break = false;
    let done = |raw, src: String, code, spec, spec_line_break| {
        Some(FieldText {
            raw,
            debug: ftstring_expr_text(&src),
            src,
            code,
            spec,
            spec_line_break,
        })
    };
    while let Some(ch) = chars.next() {
        if let Some(sp) = spec.as_mut() {
            match ch {
                '}' => return done(raw, src, code, spec, spec_line_break),
                '{' => {
                    let inner = read_field(raw_mode, chars)?;
                    spec_line_break |= inner.spec_line_break;
                    for out in [&mut raw, sp] {
                        out.push('{');
                        out.push_str(&inner.raw);
                        out.push('}');
                    }
                }
                '\\' => {
                    let mut esc = String::from(ch);
                    read_backslash(raw_mode, None, chars, &mut esc)?;
                    raw.push_str(&esc);
                    sp.push_str(&esc);
                }
                _ => {
                    spec_line_break |= ch == '\n' || ch == '\r';
                    raw.push(ch);
                    sp.push(ch);
                }
            }
            continue;
        }
        match ch {
            '\'' | '"' => {
                let lit = read_string_literal(ch, string_prefix(&src), chars)?;
                raw.push_str(&lit);
                src.push_str(&lit);
                code.push_str(&lit);
            }
            '#' => {
                raw.push(ch);
                src.push(ch);
                code.push(' ');
                while let Some(&c2) = chars.peek() {
                    if c2 == '\n' {
                        break;
                    }
                    raw.push(c2);
                    src.push(c2);
                    code.extend(std::iter::repeat_n(' ', c2.len_utf8()));
                    chars.next();
                }
            }
            '}' if depth == 0 => return done(raw, src, code, spec, spec_line_break),
            ':' if depth == 0 => {
                raw.push(ch);
                spec = Some(String::new());
            }
            _ => {
                match ch {
                    '(' | '[' | '{' => depth += 1,
                    ')' | ']' | '}' => depth = depth.saturating_sub(1),
                    _ => {}
                }
                raw.push(ch);
                src.push(ch);
                code.push(ch);
            }
        }
    }
    None
}

/// Read what follows a backslash in an f-string's literal part or format spec (`chars` is just
/// after the `\`; the backslash itself is already in `out`), as `Parser/lexer/lexer.c:
/// tok_get_fstring_mode` does: `\N{...}` (not raw) is ONE escape through its first `}`, whatever
/// the braces hold (an unknown name fails when the text is decoded), except that a `{` inside it
/// still opens a replacement field (the tokenizer's `{` test is not guarded by `unicode_escape`;
/// only `}` is), so `\N{A{x}` is the malformed escape `\N{A` and then a field; a brace after
/// the backslash is still a field delimiter (nothing is consumed); any other character is kept
/// with the backslash. `None`: the text ends right after the backslash. `close`: the enclosing
/// f-string's delimiter (its quote, and whether it is tripled) when the caller reads the f-string's
/// own body: the tokenizer tests for the closing quote before anything else, so it also ends an
/// unclosed `\N{` (`f'\N{A'` is the malformed escape `\N{A`), as does a line break in a
/// single-quoted f-string; `None` when the text read is already the body without its delimiter.
pub fn read_backslash(
    raw: bool,
    close: Option<(char, bool)>,
    chars: &mut Chars<'_>,
    out: &mut String,
) -> Option<()> {
    match chars.peek() {
        Some('N') if !raw => {
            out.push('N');
            chars.next();
            if chars.peek() == Some(&'{') {
                out.push('{');
                chars.next();
                while let Some(&c2) = chars.peek() {
                    if c2 == '{' {
                        break; // left for the caller: it opens a field
                    }
                    if let Some((q, triple)) = close {
                        let ends = if triple {
                            let mut la = chars.clone();
                            la.next() == Some(q) && la.next() == Some(q) && la.next() == Some(q)
                        } else {
                            c2 == q || c2 == '\n'
                        };
                        if ends {
                            break; // left for the caller: the f-string (or its line) ends here
                        }
                    }
                    out.push(c2);
                    chars.next();
                    if c2 == '}' {
                        break;
                    }
                }
            }
        }
        Some('{') | Some('}') => {}
        // the escaped character, raw or not; `\` CR LF is one escaped line break (CPython reads
        // one more character after a `\r`)
        Some('\r') => {
            out.push(chars.next()?);
            if chars.peek() == Some(&'\n') {
                out.push(chars.next()?);
            }
        }
        Some(_) => out.push(chars.next()?),
        None => return None,
    }
    Some(())
}

/// The expression text of a field as CPython 3.14 records it for the `=` debug text, ported from
/// `Parser/lexer/lexer.c:_PyLexer_update_ftstring_expr`: if a `#` occurs outside a quote (its
/// detection loop skips a backslashed character), every comment outside a quote is removed up to
/// its line break, which is kept. Its quote tracking is CPython's own: a quote opens, the same
/// quote closes, so a lone quote inside a triple-quoted literal leaves it "inside a string" and a
/// later comment is KEPT (`{[s, '''it's'''][  # c\n1]=}` keeps `# c`): ported as is, since the
/// debug text is an observable value. The expression parsed from the text is the same either way
/// (the lexer skips a comment).
pub fn ftstring_expr_text(src: &str) -> String {
    let b: Vec<char> = src.chars().collect();
    let (mut in_string, mut quote) = (false, '\0');
    let mut hash = false;
    let mut i = 0;
    while i < b.len() {
        let ch = b[i];
        if ch == '\\' {
            i += 2;
            continue;
        }
        if ch == '"' || ch == '\'' {
            if !in_string {
                in_string = true;
                quote = ch;
            } else if ch == quote {
                in_string = false;
            }
        } else if ch == '#' && !in_string {
            hash = true;
            break;
        }
        i += 1;
    }
    if !hash {
        return src.to_string();
    }
    let mut out = String::with_capacity(src.len());
    let (mut in_string, mut quote) = (false, '\0');
    let mut i = 0;
    while i < b.len() {
        let ch = b[i];
        if ch == '"' || ch == '\'' {
            if !in_string {
                in_string = true;
                quote = ch;
            } else if ch == quote {
                in_string = false;
            }
            out.push(ch);
        } else if ch == '#' && !in_string {
            while i < b.len() && b[i] != '\n' {
                i += 1;
            }
            if i < b.len() {
                out.push('\n');
            }
        } else {
            out.push(ch);
        }
        i += 1;
    }
    out
}

/// The prefix flags of the string literal whose opening quote follows `code`: the identifier-like run
/// that ends `code`, decided by THE prefix scan ([`crate::tokens::scan_string_prefix`], CPython's
/// loop). A run the scan rejects is no prefix here (the field's text is re-lexed later, where the
/// same scan reports it).
fn string_prefix(code: &str) -> crate::tokens::PrefixFlags {
    let run = code.len()
        - code
            .chars()
            .rev()
            .take_while(|c| c.is_alphanumeric() || *c == '_')
            .map(char::len_utf8)
            .sum::<usize>();
    crate::tokens::scan_string_prefix(&code[run..]).unwrap_or_default()
}

/// Read one string literal inside a field: `chars` is just after its opening quote `q`; returns
/// the literal's text from that quote through its closing quote(s), or `None` when the text ends
/// first. Triple quotes are one delimiter (a lone quote inside does not end it); a backslash keeps
/// the next character in the literal (in a raw literal too: `r'\''` is one literal); an f- or
/// t-string's body is read by [`read_fstring_body`], so its fields are read as code.
fn read_string_literal(
    q: char,
    prefix: crate::tokens::PrefixFlags,
    chars: &mut Chars<'_>,
) -> Option<String> {
    let is_f = prefix.f || prefix.t;
    let is_raw = prefix.r;
    let mut out = String::from(q);
    let triple = {
        let mut la = chars.clone();
        la.next() == Some(q) && la.next() == Some(q)
    };
    if triple {
        chars.next();
        chars.next();
        out.push(q);
        out.push(q);
    }
    let close = if triple { 3 } else { 1 };
    if is_f {
        out.push_str(&read_fstring_body(q, triple, is_raw, chars)?);
        out.extend(std::iter::repeat_n(q, close));
        return Some(out);
    }
    loop {
        let c = chars.next()?;
        out.push(c);
        if c == '\\' {
            out.push(chars.next()?);
        } else if c == q && (!triple || at_triple_close(q, chars)) {
            for _ in 1..close {
                out.push(chars.next()?);
            }
            return Some(out);
        }
    }
}

/// After one `q` was read: are the next two characters `q` too (a triple delimiter)?
fn at_triple_close(q: char, chars: &Chars<'_>) -> bool {
    let mut la = chars.clone();
    la.next() == Some(q) && la.next() == Some(q)
}

/// Read the body of an f- or t-string: `chars` is just after its opening delimiter; consumes
/// through the closing delimiter and returns the body without it (verbatim), or `None` when the
/// text ends first or a line break ends a single-quoted literal part. A `{` opens a field read by
/// [`read_field`] (so a field may reuse the string's own quotes and, as in CPython 3.12+, hold
/// line breaks even in a single-quoted f-string: the field is inside brackets); `{{` / `}}` are
/// literal braces; a backslash is read by [`read_backslash`] (`\N{...}` is one escape)
/// (`Parser/lexer/lexer.c:tok_get_fstring_mode`).
pub fn read_fstring_body(
    q: char,
    triple: bool,
    raw: bool,
    chars: &mut Chars<'_>,
) -> Option<String> {
    let mut out = String::new();
    loop {
        let c = chars.next()?;
        if c == q && (!triple || at_triple_close(q, chars)) {
            if triple {
                chars.next();
                chars.next();
            }
            return Some(out);
        }
        if c == '\n' && !triple {
            return None;
        }
        out.push(c);
        match c {
            '\\' => read_backslash(raw, Some((q, triple)), chars, &mut out)?,
            '{' => {
                if chars.peek() == Some(&'{') {
                    out.push(chars.next()?);
                } else {
                    let field = read_field(raw, chars)?;
                    // `tok_get_fstring_mode`: "newlines are not allowed in format specifiers for
                    // single quoted f-strings" (a bare line break in a spec's text, at any nesting
                    // depth; a nested field's expression is bracketed code and may hold one)
                    if !triple && field.spec_line_break {
                        return None;
                    }
                    out.push_str(&field.raw);
                    out.push('}');
                }
            }
            '}' if chars.peek() == Some(&'}') => out.push(chars.next()?),
            // `tok_get_normal_mode`: "f-string: single '}' is not allowed" (a `}` of the literal
            // part that is not doubled)
            '}' => return None,
            _ => {}
        }
    }
}

#[cfg(test)]
mod tests {
    use crate::{lex, Token};

    fn fstrings(src: &str) -> Vec<String> {
        lex(src)
            .unwrap_or_else(|e| panic!("{src:?}: {e}"))
            .into_iter()
            .filter_map(|t| match t.token {
                Token::FString(s) => Some(s.body),
                _ => None,
            })
            .collect()
    }

    /// A triple-quoted str literal (raw too) closes at a delimiter no backslash escapes (CPython's
    /// string loop takes the character after a backslash with it).
    #[test]
    fn test_triple_quoted_literal_skips_escaped_quotes() {
        let strings = |src: &str| -> Vec<String> {
            lex(src)
                .unwrap_or_else(|e| panic!("{src:?}: {e}"))
                .into_iter()
                .filter_map(|t| match t.token {
                    Token::String_(s) => Some(s),
                    _ => None,
                })
                .collect()
        };
        for (src, value) in [
            ("s = '''it\\'''s#ok'''\n", "it'''s#ok"),
            ("s = \"\"\"a\\\"\"\"b\"\"\"\n", "a\"\"\"b"),
            ("s = r'''x\\'''y'''\n", "x\\'''y"),
            ("s = '''a\\\\'''\n", "a\\"),
        ] {
            assert_eq!(strings(src), vec![value.to_string()], "{src:?}");
        }
    }

    /// The f-string TOKEN ends where CPython's tokenizer ends it: a field may reuse the f-string's
    /// own quotes (also a triple delimiter, at any depth), hold a comment with a quote or a brace,
    /// and hold a line break even in a single-quoted f-string; a line break in a single-quoted
    /// LITERAL part still ends nothing (an error), and `{{` is a literal brace.
    #[test]
    fn test_fstring_token_extent_follows_fields() {
        for (src, body) in [
            ("s = f'''{'''a'''}'''\n", "{'''a'''}"),
            ("s = f'''{f'''{x}'''}'''\n", "{f'''{x}'''}"),
            (
                "s = f\"\"\"{f'''{s0\nor '''it's'''}'''}\"\"\"\n",
                "{f'''{s0\nor '''it's'''}'''}",
            ),
            ("s = f'{a\n}'\n", "{a\n}"),
            (
                "s = f\"\"\"{a # it's } \"\"\"\n}\"\"\"\n",
                "{a # it's } \"\"\"\n}",
            ),
            ("s = f'{{'\n", "{{"),
            // a lone quote in a triple-quoted f-string's literal part does not end it
            ("s = f\"\"\"a\"b{x}\"\"\"\n", "a\"b{x}"),
            ("s = f'''it's {x}'''\n", "it's {x}"),
            ("s = f'\\N{BULLET}'\n", "\\N{BULLET}"),
            // CPython's tokenizer reads `\N{...}` as one escape whatever the braces hold (an
            // unknown name fails later, when the literal is decoded): a `#` there is no comment
            ("s = f'\\N{A#B}{x}' + 'y'\n", "\\N{A#B}{x}"),
            // ... but a `{` in it opens a field, and the f-string's closing quote ends it (CPython
            // then refuses the malformed escape when it decodes the literal part)
            ("s = f'\\N{A' + 'y'\n", "\\N{A"),
            ("s = f'''\\N{A'B}'''\n", "\\N{A'B}"),
        ] {
            assert_eq!(fstrings(src), vec![body.to_string()], "{src:?}");
        }
        for src in [
            "s = f'a\nb'\n",
            "s = f'{a'\n",
            "s = f'''{'''a'''\n",
            // a single `}` of a literal part (CPython: "f-string: single '}' is not allowed")
            "s = f'a}b'\n",
            "s = rf'ab}'\n",
            "s = 'x' f'}'\n",
            // `\N{A` is malformed, `{x}` a field, then a single `}` (CPython reports that `}`)
            "s = f'\\N{A{x}}'\n",
            // a line break in the spec text of a single-quoted f-string
            "s = f'{x:>10\n}'\n",
            "s = f\"{x:\n}\"\n",
            // ... in a NESTED field's spec too (CPython tests every spec character of the f-string)
            "s = f'{x:{y:\n}}'\n",
            "s = rf'{x:>{y:\r\n}}'\n",
        ] {
            assert!(lex(src).is_err(), "{src:?}");
        }
    }

    /// `Parser/lexer/lexer.c:tok_get_fstring_mode`: the backslash branch takes the escaped character
    /// (a line break, or CR LF) before the line-break test, raw or not, in a literal part and in a
    /// format spec at any depth; a triple-quoted f-string keeps a bare line break in its spec.
    #[test]
    fn test_fstring_backslash_line_break_is_inside_the_literal() {
        for (src, body) in [
            ("s = f'{12:>\\\n5}'\n", "{12:>\\\n5}"),
            ("s = rf'{12:>\\\n5}'\n", "{12:>\\\n5}"),
            ("s = f'{12:>{w:\\\n}}'\n", "{12:>{w:\\\n}}"),
            ("s = f'{x=:>\\\n4}'\n", "{x=:>\\\n4}"),
            ("s = f'a\\\nb'\n", "a\\\nb"),
            ("s = fr'a\\\r\nb'\n", "a\\\nb"),
            ("s = f'{12:>\\\r\n5}'\n", "{12:>\\\n5}"),
            ("s = f'''{x:>5\n}'''\n", "{x:>5\n}"),
            ("s = f'''{x:{y:\n}}'''\n", "{x:{y:\n}}"),
        ] {
            assert_eq!(fstrings(src), vec![body.to_string()], "{src:?}");
        }
    }

    /// `Parser/lexer/lexer.c` `letter_quote:`: a bare line break ends a single-quoted literal with
    /// "unterminated string literal" for EVERY prefix; a backslash takes the line break (and CR LF)
    /// with it; a triple-quoted literal keeps it.
    #[test]
    fn test_plain_literal_line_breaks_follow_letter_quote() {
        for pfx in ["", "r", "R", "u", "U", "b", "B", "br", "rB", "Rb", "BR"] {
            for q in ["'", "\""] {
                for brk in ["\n", "\r\n", "\r"] {
                    let src = format!("s = {pfx}{q}a{brk}b{q}\n");
                    assert!(lex(&src).is_err(), "{src:?}");
                }
                for brk in ["\\\n", "\\\r\n"] {
                    let src = format!("s = {pfx}{q}a{brk}b{q}\n");
                    assert!(lex(&src).is_ok(), "{src:?}");
                }
            }
            for q in ["'''", "\"\"\""] {
                let src = format!("s = {pfx}{q}a\nb{q}\n");
                assert!(lex(&src).is_ok(), "{src:?}");
            }
        }
    }
}
