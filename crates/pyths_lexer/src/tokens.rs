use logos::Logos;

/// #95: decode Python string-literal escape sequences.
///
/// The lexer previously stored string bodies VERBATIM (source `"a\nb"`
/// kept the two chars `\` + `n`), so documented escapes never became
/// their characters at runtime (`len("a\tb")` was 4). Decoding happens
/// here, once, at the lexer boundary; the canonical printer re-escapes
/// on output (see pyths_print), and the JS emitter re-escapes for JS.
///
/// Handled (CPython 3.12 semantics): `\n \t \r \\ \' \" \a \b \f \v`,
/// `\0`..`\7` octal (up to 3 digits), `\xNN`, `\uNNNN`, `\UNNNNNNNN`,
/// and backslash-newline line continuation (removed). Any other escape
/// stays literal — backslash + char — matching the VALUE CPython
/// produces for unknown escapes (its deprecation warning has no output
/// effect).
/// I3: the exact DECIMAL digits of an over-range integer literal (`123_456...`, `0x1f...`,
/// `0o17...`, `0b10...`), or `None` when the text is not a valid integer literal (then the lexer
/// keeps its range diagnostic). Arbitrary width: schoolbook base conversion over base-10^9 limbs.
pub fn wide_int_literal_decimal(slice: &str) -> Option<String> {
    let (radix, body) = match slice.get(..2) {
        Some("0x") | Some("0X") => (16u32, &slice[2..]),
        Some("0o") | Some("0O") => (8, &slice[2..]),
        Some("0b") | Some("0B") => (2, &slice[2..]),
        _ => (10, slice),
    };
    // CPython's grammar: one optional `_` right after a base prefix, else `_` only between digits.
    let body = if radix != 10 {
        body.strip_prefix('_').unwrap_or(body)
    } else {
        body
    };
    if body.is_empty() || body.starts_with('_') || body.ends_with('_') || body.contains("__") {
        return None;
    }
    let digits: Vec<u32> = body
        .chars()
        .filter(|c| *c != '_')
        .map(|c| c.to_digit(radix))
        .collect::<Option<Vec<u32>>>()?;
    if radix == 10 && digits.len() > 1 && digits[0] == 0 {
        return None; // a decimal literal with a leading zero is a SyntaxError (unless all zeros)
    }
    // limbs: little-endian base 10^9
    const BASE: u64 = 1_000_000_000;
    let mut limbs: Vec<u64> = vec![0];
    for d in digits {
        let mut carry = d as u64;
        for limb in limbs.iter_mut() {
            let v = *limb * radix as u64 + carry;
            *limb = v % BASE;
            carry = v / BASE;
        }
        while carry > 0 {
            limbs.push(carry % BASE);
            carry /= BASE;
        }
    }
    let mut out = limbs.last().copied().unwrap_or(0).to_string();
    for limb in limbs.iter().rev().skip(1) {
        out.push_str(&format!("{limb:09}"));
    }
    Some(out)
}

/// A str-literal escape (`\uXXXX` / `\UXXXXXXXX`) whose value is a lone surrogate code point
/// (U+D800..U+DFFF). CPython accepts it and stores the code point
/// (`Objects/unicodeobject.c:_PyUnicode_DecodeUnicodeEscapeInternal2`); the runtime's str (a UTF-16
/// JS string) cannot hold it with Python's code-point semantics, so the literal is refused at
/// compile time (key `refusal:lone-surrogate-literal`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LoneSurrogate {
    /// The surrogate code point the escape spells.
    pub code_point: u32,
    /// Its index (in code points) in the literal's decoded value.
    pub index: usize,
    /// The escape as written (`\ud800`, `\U0000DC00`).
    pub escape: String,
}

/// The key every lone-surrogate refusal message starts with.
pub const LONE_SURROGATE_KEY: &str = "refusal:lone-surrogate-literal";

/// The one refusal message for a lone-surrogate literal. `what` names the literal kind
/// (`string literal`, `f-string literal part`, `f-string format spec`); the caller's span gives
/// the line and column.
pub fn lone_surrogate_refusal_message(what: &str, ls: &LoneSurrogate) -> String {
    format!(
        "{LONE_SURROGATE_KEY}: the {what} holds the lone surrogate U+{:04X} \
         (escape `{}` at index {} of its value); a str cannot hold a lone surrogate in compiled \
         code, so this literal is refused",
        ls.code_point, ls.escape, ls.index
    )
}

/// Why a str literal body cannot be decoded: CPython's unicode-escape decoder
/// (`Objects/unicodeobject.c:_PyUnicode_DecodeUnicodeEscapeInternal2`) stores a lone surrogate
/// (which compiled code cannot hold: a keyed refusal) or fails on a `\N` escape (a SyntaxError in
/// CPython: a compile-time error here, worded as CPython words it).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DecodeFault {
    LoneSurrogate(LoneSurrogate),
    NamedEscape(NamedEscapeFault),
}

/// A `\N` escape CPython's decoder rejects (`case 'N':` of
/// `_PyUnicode_DecodeUnicodeEscapeInternal2`): no `{`, an empty or unclosed name ("malformed"), or
/// a name `Modules/unicodedata.c:_getcode` does not know ("unknown").
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NamedEscapeFault {
    /// `true`: "unknown Unicode character name"; `false`: "malformed \N character escape".
    pub unknown: bool,
    /// The UTF-8 byte range CPython reports (`position <start>-<end>`, both inclusive).
    pub start: usize,
    pub end: usize,
}

/// The one message for a body the decoder rejects. `what` names the literal kind for a lone
/// surrogate (see [`lone_surrogate_refusal_message`]); a `\N` fault is CPython's own SyntaxError
/// text.
pub fn decode_fault_message(what: &str, fault: &DecodeFault) -> String {
    match fault {
        DecodeFault::LoneSurrogate(ls) => lone_surrogate_refusal_message(what, ls),
        DecodeFault::NamedEscape(f) => format!(
            "(unicode error) 'unicodeescape' codec can't decode bytes in position {}-{}: {}",
            f.start,
            f.end,
            if f.unknown {
                "unknown Unicode character name"
            } else {
                "malformed \\N character escape"
            }
        ),
    }
}

/// Why a token callback failed. `Other` is every pre-existing failure (reported by the recovery
/// loop in `indent.rs` as before); `Decode` is a str literal the decoder rejects
/// ([`decode_fault_message`]).
#[derive(Debug, Clone, PartialEq, Default)]
pub enum LexFault {
    #[default]
    Other,
    Decode(DecodeFault),
    /// a letter run before a quote that is no string prefix ([`scan_string_prefix`])
    Prefix(PrefixFault),
    /// a `t` (template string) prefix: refused ([`TEMPLATE_STRING_KEY`])
    TemplateString,
}

/// The message of a prefix the scan rejects, or of a refused template string.
pub fn prefix_fault_message(fault: &LexFault) -> Option<String> {
    match fault {
        LexFault::Prefix(PrefixFault::Incompatible(a, b)) => {
            Some(format!("'{a}' and '{b}' prefixes are incompatible"))
        }
        LexFault::Prefix(PrefixFault::NotAPrefix) => {
            Some("invalid syntax: this letter run before a quote is not a string prefix".into())
        }
        LexFault::TemplateString => Some(format!(
            "{TEMPLATE_STRING_KEY}: a template string (`t` prefix, Python 3.14) has no compiled form; \
             use an f-string"
        )),
        _ => None,
    }
}

/// Decode a str literal body (the port of CPython's unicode-escape decoding). `Err`: the first
/// escape whose value is a lone surrogate, or a `\N` escape CPython rejects.
pub fn decode_py_escapes(s: &str) -> Result<String, DecodeFault> {
    decode_py_escapes_impl(s, false)
}

/// A.11 C14 (#608): the BYTES-literal escape decoder. CPython's bytes
/// literals recognise the same escapes as str EXCEPT the three Unicode ones —
/// `\u`, `\U` and `\N{...}` are NOT escapes inside `b'…'` and stay verbatim
/// (`b'ሴ'` is the six bytes `\ u 1 2 3 4`; CPython only warns). The
/// shared decoder previously mapped them to a code point, so `b'ሴ'`
/// became one char and printed as `b'4'` — silent. One flag at the one
/// decoder; the parser's code-point→byte narrowing is unchanged.
pub fn decode_py_bytes_escapes(s: &str) -> String {
    // A bytes body has no `\u` / `\U` / `\N` escape (they stay verbatim), and `\x` / octal stay
    // at or below U+01FF, so no surrogate is ever decoded and no name looked up here.
    match decode_py_escapes_impl(s, true) {
        Ok(v) => v,
        Err(f) => unreachable!("bytes literal decode fault: {f:?}"),
    }
}

fn decode_py_escapes_impl(s: &str, bytes: bool) -> Result<String, DecodeFault> {
    if !s.contains('\\') {
        return Ok(s.to_string());
    }
    let chars: Vec<char> = s.chars().collect();
    let mut out = String::with_capacity(s.len());
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        if c != '\\' || i + 1 >= chars.len() {
            out.push(c);
            i += 1;
            continue;
        }
        let esc = chars[i + 1];
        match esc {
            'n' => {
                out.push('\n');
                i += 2;
            }
            't' => {
                out.push('\t');
                i += 2;
            }
            'r' => {
                out.push('\r');
                i += 2;
            }
            '\\' => {
                out.push('\\');
                i += 2;
            }
            '\'' => {
                out.push('\'');
                i += 2;
            }
            '"' => {
                out.push('"');
                i += 2;
            }
            'a' => {
                out.push('\u{07}');
                i += 2;
            }
            'b' => {
                out.push('\u{08}');
                i += 2;
            }
            'f' => {
                out.push('\u{0c}');
                i += 2;
            }
            'v' => {
                out.push('\u{0b}');
                i += 2;
            }
            '\n' => {
                i += 2;
            } // line continuation — removed
            '0'..='7' => {
                // Octal: up to 3 digits.
                let mut val: u32 = 0;
                let mut n = 0;
                while n < 3 && i + 1 + n < chars.len() {
                    let d = chars[i + 1 + n];
                    if !('0'..='7').contains(&d) {
                        break;
                    }
                    val = val * 8 + d.to_digit(8).unwrap();
                    n += 1;
                }
                out.push(char::from_u32(val).unwrap_or('\u{fffd}'));
                i += 1 + n;
            }
            // C14: `\u`/`\U` are str-only escapes; in a bytes literal they
            // fall to the unknown-escape arm below (literal backslash + char).
            'u' | 'U' if bytes => {
                out.push('\\');
                out.push(esc);
                i += 2;
            }
            'x' | 'u' | 'U' => {
                let want = match esc {
                    'x' => 2,
                    'u' => 4,
                    _ => 8,
                };
                let digits: String = chars[i + 2..].iter().take(want).collect();
                if digits.len() == want && digits.chars().all(|d| d.is_ascii_hexdigit()) {
                    let value = u32::from_str_radix(&digits, 16).ok();
                    // `_PyUnicode_DecodeUnicodeEscapeInternal2` (`hexescape:`) accepts a
                    // surrogate value (only `ch > MAX_UNICODE` is an error) and stores the
                    // code point; that value cannot be compiled (see `LoneSurrogate`).
                    if let Some(v @ 0xD800..=0xDFFF) = value {
                        return Err(DecodeFault::LoneSurrogate(LoneSurrogate {
                            code_point: v,
                            index: out.chars().count(),
                            escape: chars[i..i + 2 + want].iter().collect(),
                        }));
                    }
                    if let Some(ch) = value.and_then(char::from_u32) {
                        out.push(ch);
                        i += 2 + want;
                        continue;
                    }
                }
                // Malformed — keep literal (CPython raises SyntaxError;
                // keeping the source text is the lenient fallback).
                out.push('\\');
                out.push(esc);
                i += 2;
            }
            // `case 'N':` of `_PyUnicode_DecodeUnicodeEscapeInternal2` (str only: a bytes literal
            // has no `\N` escape and keeps it verbatim, below): `{`, the name up to the FIRST `}`,
            // looked up by `Modules/unicodedata.c:_getcode` ([`crate::named_escape::lookup`]).
            'N' if !bytes => {
                // CPython reports byte positions in the text it decodes, where every non-ASCII
                // character was first rewritten as the 10-byte `\U%08x`
                // (`Parser/string_parser.c:decode_unicode_with_escapes`)
                let at = |k: usize| {
                    chars[..k]
                        .iter()
                        .map(|c| if c.is_ascii() { 1 } else { 10 })
                        .sum::<usize>()
                };
                let fault = |unknown, end_char: usize| {
                    DecodeFault::NamedEscape(NamedEscapeFault {
                        unknown,
                        start: at(i),
                        end: at(end_char) - 1,
                    })
                };
                if chars.get(i + 2) != Some(&'{') {
                    // `\N` at the end, or not followed by `{`: CPython's `s` is just after the `N`
                    return Err(fault(false, i + 2));
                }
                let Some(close) = chars[i + 3..].iter().position(|&c| c == '}') else {
                    return Err(fault(false, chars.len())); // `incomplete`: up to the end
                };
                let close = i + 3 + close;
                if close == i + 3 {
                    return Err(fault(false, close)); // `\N{}`: `s` stops at the `}`
                }
                let name: String = chars[i + 3..close].iter().collect();
                match crate::named_escape::lookup(&name) {
                    Some(ch) => out.push(ch),
                    None => return Err(fault(true, close + 1)),
                }
                i = close + 1;
            }
            other => {
                // Unknown escape: literal backslash + char (CPython value
                // semantics for e.g. `\d` in a non-raw string).
                out.push('\\');
                out.push(other);
                i += 2;
            }
        }
    }
    Ok(out)
}

/// #283: parse an imaginary literal (`2j`, `3.5j`, `1e3j`, `.5j`, `1.j`) into
/// the f64 magnitude of its imaginary part. Strips the trailing `j`/`J` and
/// any `_` digit separators, then reuses Rust's f64 parser (massaging a bare
/// trailing `.` — e.g. `1.j` -> `1.0` — the same way the Float rule does).
fn parse_imag(lex: &mut logos::Lexer<Token>) -> Option<f64> {
    let s = lex.slice();
    let s = &s[..s.len() - 1]; // drop the `j`/`J`
    let s = s.replace('_', "");
    // Massage `1.` / `1.e5` (trailing/interior bare dot) into a parseable form.
    let s = if let Some(rest) = s.strip_suffix('.') {
        format!("{}.0", rest)
    } else if let Some(idx) = s.find(".e").or_else(|| s.find(".E")) {
        format!("{}.0{}", &s[..idx], &s[idx + 1..])
    } else {
        s
    };
    s.parse::<f64>().ok()
}

/// The name an identifier token denotes: CPython's `_PyPegen_new_identifier` (`Parser/pegen.c`).
/// An ASCII identifier is itself; any other is replaced by its NFKC form (Unicode 16.0.0, the
/// tables CPython 3.14.7's `unicodedata` uses, through `pyths_ucd`). Keywords are recognised on
/// the token's SOURCE text, before this (`_PyPegen_fill_token` -> `_get_keyword_or_name_type`),
/// and the token is never reclassified: a non-ASCII spelling whose normal form is a keyword
/// (`ｐａｓｓ`, `ｉｆ`) is the NAME `pass` / `if`. Its emitted spelling is the naming authority's
/// (`sanitize_ident` escapes a JS reserved word). The three names that denote constants are
/// rejected afterwards, as `Python/ast.c:validate_name` does (`None`: a lex error). NFKC maps
/// XID_Continue into XID_Continue (UAX #31 closure), so the normal form is one identifier.
fn nfkc_identifier(src: &str) -> Option<String> {
    if src.is_ascii() {
        return Some(src.to_string());
    }
    let ucd = &pyths_ucd::UCD;
    let form = pyths_ucd::Form::Nfkc;
    let n = ucd.nf_scratch_len(form, src.as_bytes()).ok()?;
    let mut scratch = vec![0u32; n];
    let n = ucd.normalize_cps(form, src.as_bytes(), &mut scratch).ok()?;
    let id: String = scratch[..n]
        .iter()
        .map(|&cp| char::from_u32(cp))
        .collect::<Option<String>>()?;
    match id.as_str() {
        "None" | "True" | "False" => None,
        _ => Some(id),
    }
}

/// Universal-newline normalization for multi-line string-literal BODIES.
///
/// CPython reads source files in universal-newlines mode, so by the time the
/// tokenizer sees a triple-quoted literal (raw included), every physical
/// `\r\n` / lone `\r` line ending inside it is already `\n`. Our lexer works
/// on the raw file bytes, so a Windows (CRLF) checkout used to silently embed
/// `\r` into every multi-line string value. Normalizing here — at the single
/// point where the token VALUE is built — fixes the whole class without
/// disturbing byte spans (the bump lengths still cover the raw source).
fn normalize_universal_newlines(s: &str) -> String {
    if !s.contains('\r') {
        return s.to_string();
    }
    s.replace("\r\n", "\n").replace('\r', "\n")
}

/// The byte offset of the triple delimiter that closes a triple-quoted literal body (raw too), as
/// CPython's tokenizer finds it (`Parser/lexer/lexer.c:tok_get_normal_mode`, the string loop: a
/// backslash takes the next character with it, `if (c == '\\') { c = tok_nextc(tok); }`), so an
/// escaped quote never starts the closing delimiter.
fn find_triple_close(body: &str, q: char) -> Option<usize> {
    let b = body.as_bytes();
    let q = q as u8;
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'\\' {
            i += 2;
        } else if b[i] == q && b.get(i + 1) == Some(&q) && b.get(i + 2) == Some(&q) {
            return Some(i);
        } else {
            i += 1;
        }
    }
    None
}

/// The prefix flags of a string literal, as CPython's tokenizer records them
/// (`Parser/lexer/lexer.c:tok_get_normal_mode`: `saw_b`, `saw_r`, `saw_u`, `saw_f`, `saw_t`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct PrefixFlags {
    pub b: bool,
    pub r: bool,
    pub u: bool,
    pub f: bool,
    pub t: bool,
}

/// Why a letter run before a quote is not a string prefix.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PrefixFault {
    /// a letter outside `bBrRuUfFtT`, or one seen twice: CPython's loop breaks and reads the run as an
    /// identifier (followed by a string: invalid syntax)
    NotAPrefix,
    /// `maybe_raise_syntax_error_for_string_prefixes`: two letters CPython rejects together
    Incompatible(&'static str, &'static str),
}

/// THE prefix scan: the port of the loop in `Parser/lexer/lexer.c:tok_get_normal_mode` ("Process the
/// various legal combinations of b"", r"", u"", and f"""), then
/// `maybe_raise_syntax_error_for_string_prefixes` (its seven tests, in its order). `letters` is the
/// whole run before the quote. Every reader of a literal's prefix (the token pattern below, and a
/// literal inside an f-string replacement field, `fstring.rs`) decides through here.
pub fn scan_string_prefix(letters: &str) -> Result<PrefixFlags, PrefixFault> {
    let mut s = PrefixFlags::default();
    for c in letters.chars() {
        if !s.b && (c == 'b' || c == 'B') {
            s.b = true;
        } else if !s.u && (c == 'u' || c == 'U') {
            s.u = true;
        } else if !s.r && (c == 'r' || c == 'R') {
            s.r = true;
        } else if !s.f && (c == 'f' || c == 'F') {
            s.f = true;
        } else if !s.t && (c == 't' || c == 'T') {
            s.t = true;
        } else {
            return Err(PrefixFault::NotAPrefix);
        }
    }
    let pairs = [
        (s.u && s.b, "u", "b"),
        (s.u && s.r, "u", "r"),
        (s.u && s.f, "u", "f"),
        (s.u && s.t, "u", "t"),
        (s.b && s.f, "b", "f"),
        (s.b && s.t, "b", "t"),
        (s.f && s.t, "f", "t"),
    ];
    for (hit, a, b) in pairs {
        if hit {
            return Err(PrefixFault::Incompatible(a, b));
        }
    }
    Ok(s)
}

/// The key every template-string refusal starts with.
pub const TEMPLATE_STRING_KEY: &str = "refusal:template-string";

/// An f-string token's body (verbatim, between its delimiters) and whether its prefix holds `r`
/// (CPython keeps the prefix on the token: `Parser/action_helpers.c:_PyPegen_decode_fstring_part`
/// reads `is_raw` from it).
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct FStr {
    pub body: String,
    pub raw: bool,
}

impl From<&str> for FStr {
    fn from(body: &str) -> Self {
        FStr {
            body: body.to_string(),
            raw: false,
        }
    }
}

/// The body of a plain (not f-/t-) string literal, `chars` just after its opening delimiter:
/// CPython's `letter_quote:` loop (`Parser/lexer/lexer.c`): a backslash takes the next character with
/// it (and one more after a `\r`, so `\` CR LF is one escaped line break), the closing delimiter ends
/// it (three quotes for a triple-quoted literal). `None`: the text ends first, or a bare line break
/// ends a single-quoted literal (CPython: "unterminated string literal", for every prefix).
fn read_plain_body(rem: &str, q: char, triple: bool) -> Option<&str> {
    if triple {
        return find_triple_close(rem, q).map(|end| &rem[..end]);
    }
    let b = rem.as_bytes();
    let q = q as u8;
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'\\' {
            i += if b.get(i + 1) == Some(&b'\r') && b.get(i + 2) == Some(&b'\n') {
                3
            } else {
                2
            };
        } else if b[i] == q {
            return Some(&rem[..i]);
        } else if b[i] == b'\n' || b[i] == b'\r' {
            return None;
        } else {
            i += 1;
        }
    }
    None
}

/// Lex one string literal of any prefix and quote kind: the slice is the letter run and the opening
/// quote. The prefix is decided by [`scan_string_prefix`]; `f` goes to the f-string body reader (the
/// one the parser uses, [`crate::fstring::read_fstring_body`]: a field may reuse the quotes, hold a
/// nested f-string, comments and line breaks), anything else to the plain loop
/// ([`read_plain_body`]); the value is decoded per `_PyPegen_parse_string` (bytes / str escapes,
/// verbatim when raw), after universal-newline normalisation (CPython reads source that way).
fn lex_string_literal(lex: &mut logos::Lexer<Token>) -> Result<Token, LexFault> {
    let slice = lex.slice();
    let q = slice.chars().last().expect("the pattern ends in a quote");
    let letters = &slice[..slice.len() - 1];
    let flags = scan_string_prefix(letters).map_err(LexFault::Prefix)?;
    let rem = lex.remainder();
    let triple =
        rem.as_bytes().first() == Some(&(q as u8)) && rem.as_bytes().get(1) == Some(&(q as u8));
    let open = if triple { 2 } else { 0 };
    let close = if triple { 3 } else { 1 };
    if flags.f || flags.t {
        let mut chars = rem[open..].chars().peekable();
        let body = crate::fstring::read_fstring_body(q, triple, flags.r, &mut chars)
            .ok_or(LexFault::Other)?;
        lex.bump(open + body.len() + close);
        if flags.t {
            return Err(LexFault::TemplateString);
        }
        let body = if triple || body.contains('\r') {
            normalize_universal_newlines(&body)
        } else {
            body
        };
        return Ok(Token::FString(FStr { body, raw: flags.r }));
    }
    let body = read_plain_body(&rem[open..], q, triple).ok_or(LexFault::Other)?;
    lex.bump(open + body.len() + close);
    let body = normalize_universal_newlines(body);
    Ok(match (flags.b, flags.r) {
        (true, true) => Token::BytesString(body),
        (true, false) => Token::BytesString(decode_py_bytes_escapes(&body)),
        (false, true) => Token::String_(body),
        (false, false) => Token::String_(decode_py_escapes(&body).map_err(LexFault::Decode)?),
    })
}

/// Token type produced by the lexer.
/// The logos-derived tokens handle raw tokenization; the indentation
/// preprocessor adds Indent/Dedent/Newline tokens.
#[derive(Logos, Debug, Clone, PartialEq)]
#[logos(error = LexFault)]
#[logos(skip r"[ \t]+")] // Skip spaces/tabs (handled by indent preprocessor for line starts)
pub enum Token {
    // ── Keywords ──────────────────────────────────────────
    #[token("False")]
    False,
    #[token("None")]
    None_,
    #[token("True")]
    True_,
    #[token("and")]
    And,
    #[token("as")]
    As,
    #[token("assert")]
    Assert,
    #[token("async")]
    Async,
    #[token("await")]
    Await,
    #[token("break")]
    Break,
    #[token("class")]
    Class,
    #[token("continue")]
    Continue,
    #[token("def")]
    Def,
    #[token("del")]
    Del,
    #[token("elif")]
    Elif,
    #[token("else")]
    Else,
    #[token("except")]
    Except,
    #[token("finally")]
    Finally,
    #[token("for")]
    For,
    #[token("from")]
    From,
    #[token("global")]
    Global,
    #[token("if")]
    If,
    #[token("import")]
    Import,
    #[token("in")]
    In,
    #[token("is")]
    Is,
    #[token("lambda")]
    Lambda,
    #[token("nonlocal")]
    Nonlocal,
    #[token("not")]
    Not,
    #[token("or")]
    Or,
    #[token("pass")]
    Pass,
    #[token("raise")]
    Raise,
    #[token("return")]
    Return,
    #[token("try")]
    Try,
    #[token("while")]
    While,
    #[token("with")]
    With,
    #[token("yield")]
    Yield,
    // NOTE: `match` is deliberately NOT a `#[token]` — like `case` below it is
    // a CPython SOFT keyword: it introduces a match statement only as the
    // leading word of `match SUBJECT:`, and is an ordinary identifier
    // everywhere else (`match = re.search(...)`, `def match(...)`,
    // `for match in ...`). #231-follow-up: it used to be a hard keyword, which
    // made all of those a parse error. The variant is retained for the parser's
    // contextual dispatch; the lexer emits `Identifier("match")`.
    Match,
    // NOTE: `case` is deliberately NOT a token. CPython treats it as a
    // SOFT keyword — reserved only as the leading word of a case clause
    // inside a `match` suite; `case = 1`, `def case(): ...` etc. are legal
    // everywhere else (#79). It lexes as an ordinary Identifier and the
    // parser recognizes it contextually in parse_match_stmt.

    // ── Literals ──────────────────────────────────────────
    // #255: hold values as i128 so literals up to 39 digits (past i64's ~19)
    // lex; codegen emits a BigInt for anything beyond 2**53. Hex/oct/bin bases
    // too (`0xFF`, `0o17`, `0b101`). Truly-unbounded (>i128) is a documented
    // residual. Base prefixes are matched before the decimal rule so `0x…`
    // isn't split as Integer(0) + identifier.
    // The optional `_` right after the base prefix follows CPython's grammar
    // (`"0" ("x"|"X") (["_"] hexdigit)+`): `0x_ff_ff_ff` / `0b_1010` / `0o_17`
    // are legal (autotester `dashed_numbers`).
    #[regex(r"0[xX]_?[0-9a-fA-F][0-9a-fA-F_]*", |lex| i128::from_str_radix(&lex.slice()[2..].replace('_', ""), 16).ok())]
    #[regex(r"0[oO]_?[0-7][0-7_]*", |lex| i128::from_str_radix(&lex.slice()[2..].replace('_', ""), 8).ok())]
    #[regex(r"0[bB]_?[01][01_]*", |lex| i128::from_str_radix(&lex.slice()[2..].replace('_', ""), 2).ok())]
    #[regex(r"[0-9][0-9_]*", |lex| lex.slice().replace('_', "").parse::<i128>().ok())]
    Integer(i128),
    /// I3 (spec 15-10-26-lib-bigint-completion): an integer literal wider than the i128 store,
    /// carried EXACTLY as its decimal digits (no sign, no leading zero, `_` removed, any base
    /// converted). Never produced by a logos pattern: the raw-token pass turns the over-range
    /// `Integer` match into it (`wide_int_literal_decimal`).
    BigInteger(String),

    #[regex(r"[0-9][0-9_]*\.[0-9][0-9_]*([eE][+-]?[0-9]+)?", |lex| lex.slice().replace('_', "").parse::<f64>().ok())]
    #[regex(r"[0-9][0-9_]*[eE][+-]?[0-9]+", |lex| lex.slice().replace('_', "").parse::<f64>().ok())]
    // #208: trailing-dot floats (`1.`, `1.e5`) — a `.` with no fractional
    // digit. Previously `1.` lexed as Integer(1) + Dot, so `1. / 3` and
    // `a, b = -1., 1.` failed with "Expected identifier, found ...". A digit
    // can't begin an identifier, so `5.` is unambiguously a float (CPython
    // treats `5.bit_length()` as a syntax error for the same reason). logos
    // longest-match keeps `1.5` on the fractional regex above. `.parse::<f64>`
    // rejects a bare `1.` so append "0" to the fraction before parsing.
    #[regex(r"[0-9][0-9_]*\.([eE][+-]?[0-9]+)?", |lex| {
        let s = lex.slice().replace('_', "");
        let s = if let Some(rest) = s.strip_suffix('.') {
            format!("{}.0", rest)
        } else {
            s.replacen('.', ".0", 1) // `1.e5` -> `1.0e5`
        };
        s.parse::<f64>().ok()
    })]
    // #208: leading-dot floats (`.5`, `.5e3`). A `.` followed by a digit is
    // never member access (identifiers can't start with a digit), so this is
    // unambiguous. `parse::<f64>` accepts `.5`, so no massaging needed.
    #[regex(r"\.[0-9][0-9_]*([eE][+-]?[0-9]+)?", |lex| lex.slice().replace('_', "").parse::<f64>().ok())]
    Float(f64),

    // #283: imaginary literals — a numeric literal with a trailing `j`/`J`
    // (`2j`, `3.5j`, `1e3j`, `.5j`, `1.j`). Logos longest-match prefers these
    // over Integer/Float since the `[jJ]` suffix extends the match by one char.
    // The stored f64 is the magnitude of the imaginary part; the codegen wraps
    // it in a runtime complex value. `cmath` remains out of scope (#283).
    #[regex(r"[0-9][0-9_]*\.[0-9][0-9_]*([eE][+-]?[0-9]+)?[jJ]", parse_imag)]
    #[regex(r"[0-9][0-9_]*[eE][+-]?[0-9]+[jJ]", parse_imag)]
    #[regex(r"[0-9][0-9_]*\.([eE][+-]?[0-9]+)?[jJ]", parse_imag)]
    #[regex(r"\.[0-9][0-9_]*([eE][+-]?[0-9]+)?[jJ]", parse_imag)]
    #[regex(r"[0-9][0-9_]*[jJ]", parse_imag)]
    Imaginary(f64),

    /// Every string literal, of every prefix and quote kind, starts here: the letter run CPython's
    /// prefix loop can accept (at most the five flags) and the opening quote. The callback
    /// ([`lex_string_literal`], THE prefix scan) returns the literal's own token -- `String_`,
    /// `BytesString` or `FString` -- so this variant itself is never produced. A longer letter run
    /// is an identifier, as in CPython.
    #[regex(r#"[bBrRuUfFtT]{0,5}["']"#, lex_string_literal)]
    StringStart,

    /// A str literal's value (any prefix without `b`, `f`, `t`), decoded unless raw.
    String_(String),

    /// A bytes literal's value as code points (`b` / `br` / `rb`, any case and quote kind), decoded
    /// with the bytes escapes (C14: `\u`/`\U` stay verbatim) unless raw; the parser narrows code
    /// points to bytes.
    BytesString(String),

    /// An f-string (`f`, `rf`, `fr`, any case and quote kind): its body verbatim and whether it is raw.
    FString(FStr),

    // ── Identifiers ──────────────────────────────────────
    // PEP 3131: identifiers are `XID_Start XID_Continue*` (plus a leading
    // `_`, which is XID_Continue but not XID_Start). ASCII letters/digits/`_`
    // are a subset of XID, so ordinary names still match; non-ASCII names
    // (`übervar`, `café`, `变量`) lex too. The token's VALUE is the identifier
    // as CPython names it: a non-ASCII identifier is NFKC-normalised
    // (`nfkc_identifier`), so `ﬁ` and `fi`, or a fullwidth and an ASCII
    // spelling, are one name in every later stage. The token's span is the
    // source text.
    #[regex(r"[_\p{XID_Start}][\p{XID_Continue}]*", |lex| nfkc_identifier(lex.slice()), priority = 1)]
    Identifier(String),

    // ── Operators ─────────────────────────────────────────
    #[token("+")]
    Plus,
    #[token("-")]
    Minus,
    #[token("*")]
    Star,
    #[token("**")]
    DoubleStar,
    #[token("/")]
    Slash,
    #[token("//")]
    DoubleSlash,
    #[token("%")]
    Percent,
    #[token("@")]
    At,
    #[token("@=")]
    AtEq,

    #[token("==")]
    EqEq,
    #[token("!=")]
    NotEq,
    #[token("<")]
    Lt,
    #[token("<=")]
    LtEq,
    #[token(">")]
    Gt,
    #[token(">=")]
    GtEq,

    #[token("=")]
    Eq,
    #[token("+=")]
    PlusEq,
    #[token("-=")]
    MinusEq,
    #[token("*=")]
    StarEq,
    #[token("/=")]
    SlashEq,
    #[token("//=")]
    DoubleSlashEq,
    #[token("%=")]
    PercentEq,
    #[token("**=")]
    DoubleStarEq,
    #[token("&=")]
    AmpEq,
    #[token("|=")]
    PipeEq,
    #[token("^=")]
    CaretEq,
    #[token("<<=")]
    ShiftLeftEq,
    #[token(">>=")]
    ShiftRightEq,

    #[token(":=")]
    ColonEq,

    #[token("&")]
    Amp,
    #[token("|")]
    Pipe,
    #[token("^")]
    Caret,
    #[token("~")]
    Tilde,
    #[token("<<")]
    ShiftLeft,
    #[token(">>")]
    ShiftRight,

    #[token("->")]
    Arrow,

    #[token("?.")]
    QuestionDot,
    #[token("??")]
    QuestionQuestion,
    #[token("|>")]
    PipeGt,

    // ── Delimiters ────────────────────────────────────────
    #[token("(")]
    LParen,
    #[token(")")]
    RParen,
    #[token("[")]
    LBracket,
    #[token("]")]
    RBracket,
    #[token("{")]
    LBrace,
    #[token("}")]
    RBrace,
    #[token(",")]
    Comma,
    #[token(":")]
    Colon,
    #[token(";")]
    Semicolon,
    #[token(".")]
    Dot,
    #[token("...")]
    Ellipsis,

    // ── Comments ──────────────────────────────────────────
    #[regex(r"#[^\n]*")]
    Comment,

    // ── Synthetic tokens (injected by indent preprocessor) ──
    Newline,
    Indent,
    Dedent,

    // End of file
    Eof,
}

impl std::fmt::Display for Token {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Token::Integer(n) => write!(f, "{}", n),
            Token::BigInteger(d) => write!(f, "{}", d),
            Token::Float(n) => write!(f, "{}", n),
            Token::Imaginary(n) => write!(f, "{}j", n),
            Token::String_(s) => write!(f, "\"{}\"", s),
            Token::BytesString(s) => write!(f, "b\"{}\"", s),
            Token::FString(s) => write!(f, "{}f\"{}\"", if s.raw { "r" } else { "" }, s.body),
            Token::StringStart => write!(f, "string"),
            Token::Identifier(s) => write!(f, "{}", s),
            Token::True_ => write!(f, "True"),
            Token::False => write!(f, "False"),
            Token::None_ => write!(f, "None"),
            Token::And => write!(f, "and"),
            Token::Or => write!(f, "or"),
            Token::Not => write!(f, "not"),
            Token::If => write!(f, "if"),
            Token::Elif => write!(f, "elif"),
            Token::Else => write!(f, "else"),
            Token::While => write!(f, "while"),
            Token::For => write!(f, "for"),
            Token::In => write!(f, "in"),
            Token::Def => write!(f, "def"),
            Token::Return => write!(f, "return"),
            Token::Class => write!(f, "class"),
            Token::Pass => write!(f, "pass"),
            Token::Break => write!(f, "break"),
            Token::Continue => write!(f, "continue"),
            Token::Import => write!(f, "import"),
            Token::From => write!(f, "from"),
            Token::As => write!(f, "as"),
            Token::Try => write!(f, "try"),
            Token::Except => write!(f, "except"),
            Token::Finally => write!(f, "finally"),
            Token::Raise => write!(f, "raise"),
            Token::With => write!(f, "with"),
            Token::Assert => write!(f, "assert"),
            Token::Async => write!(f, "async"),
            Token::Await => write!(f, "await"),
            Token::Yield => write!(f, "yield"),
            Token::Global => write!(f, "global"),
            Token::Nonlocal => write!(f, "nonlocal"),
            Token::Del => write!(f, "del"),
            Token::Lambda => write!(f, "lambda"),
            Token::Is => write!(f, "is"),
            Token::Match => write!(f, "match"),
            Token::Plus => write!(f, "+"),
            Token::Minus => write!(f, "-"),
            Token::Star => write!(f, "*"),
            Token::DoubleStar => write!(f, "**"),
            Token::Slash => write!(f, "/"),
            Token::DoubleSlash => write!(f, "//"),
            Token::Percent => write!(f, "%"),
            Token::At => write!(f, "@"),
            Token::AtEq => write!(f, "@="),
            Token::EqEq => write!(f, "=="),
            Token::NotEq => write!(f, "!="),
            Token::Lt => write!(f, "<"),
            Token::LtEq => write!(f, "<="),
            Token::Gt => write!(f, ">"),
            Token::GtEq => write!(f, ">="),
            Token::Eq => write!(f, "="),
            Token::PlusEq => write!(f, "+="),
            Token::MinusEq => write!(f, "-="),
            Token::StarEq => write!(f, "*="),
            Token::SlashEq => write!(f, "/="),
            Token::DoubleSlashEq => write!(f, "//="),
            Token::PercentEq => write!(f, "%="),
            Token::DoubleStarEq => write!(f, "**="),
            Token::AmpEq => write!(f, "&="),
            Token::PipeEq => write!(f, "|="),
            Token::CaretEq => write!(f, "^="),
            Token::ShiftLeftEq => write!(f, "<<="),
            Token::ShiftRightEq => write!(f, ">>="),
            Token::ColonEq => write!(f, ":="),
            Token::Amp => write!(f, "&"),
            Token::Pipe => write!(f, "|"),
            Token::Caret => write!(f, "^"),
            Token::Tilde => write!(f, "~"),
            Token::ShiftLeft => write!(f, "<<"),
            Token::ShiftRight => write!(f, ">>"),
            Token::Arrow => write!(f, "->"),
            Token::QuestionDot => write!(f, "?."),
            Token::QuestionQuestion => write!(f, "??"),
            Token::PipeGt => write!(f, "|>"),
            Token::LParen => write!(f, "("),
            Token::RParen => write!(f, ")"),
            Token::LBracket => write!(f, "["),
            Token::RBracket => write!(f, "]"),
            Token::LBrace => write!(f, "{{"),
            Token::RBrace => write!(f, "}}"),
            Token::Comma => write!(f, ","),
            Token::Colon => write!(f, ":"),
            Token::Semicolon => write!(f, ";"),
            Token::Dot => write!(f, "."),
            Token::Ellipsis => write!(f, "..."),
            Token::Comment => write!(f, "#comment"),
            Token::Newline => write!(f, "NEWLINE"),
            Token::Indent => write!(f, "INDENT"),
            Token::Dedent => write!(f, "DEDENT"),
            Token::Eof => write!(f, "EOF"),
        }
    }
}
