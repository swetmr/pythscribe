//! The object-literal `__proto__` key, checked at the sink: the emitted module body.
//!
//! A literal `__proto__: v` key in an object literal runs the inherited prototype setter instead of defining a
//! property (ECMA-262 `PropertyDefinitionEvaluation`, `isProtoSetter`); CPython stores every dict-display key as
//! data (`Python/bytecodes.c` `BUILD_MAP` -> `Objects/dictobject.c:insertdict`). The emitter's one key authority
//! (`obj_key_as`) renders it as the computed `["__proto__"]`. `JsCodegen::finish_layout` walks the COMPLETE
//! module text it produces with the ECMA-262 tokenizer below ([`check_module_keys`], called by
//! `module_sink::check_final_module`) and refuses a literal `__proto__` key, whichever Rust file or layout
//! piece (inline runtime, module constants, body) wrote it.

// ───────────────────────── the emitted-program layer ─────────────────────────
//
// The source scan above reads the emitter's Rust spelling of a key; this layer reads the
// JavaScript the emitter writes. A corpus in which every user name that can become an object key
// is spelled `__proto__` is compiled through the shipped module path (`crate::codegen`), the output
// is tokenized (ECMA-262 lexical grammar: both string quotes with escapes decoded to their
// StringValue, template literals with nested substitutions, regex vs division by the previous
// token, comments) and every `{` is classified as an object literal, a block or a class body.
// Each PropertyDefinition of an object literal is then judged by the `__proto__` rule
// (PropertyDefinitionEvaluation, `isProtoSetter`): a `PropertyName : value` whose PropertyName is
// not computed and whose StringValue is `__proto__` sets [[Prototype]] instead of defining the
// key, and is RED whatever Rust text produced it. A shorthand (`{__proto__}`), a method
// (`__proto__() {}`, `get __proto__() {}`) and a computed key (`["__proto__"]: v`) are ordinary.
// An object PATTERN cannot be told from a literal at its `{`; a literal `__proto__` key there is
// reported too (the emitter routes pattern keys through the same authority).

#[derive(Debug, Clone, PartialEq)]
pub(crate) enum JsTok {
    /// An IdentifierName (keywords and `#private` names included), as its StringValue.
    Ident(String),
    /// A StringLiteral, as its StringValue.
    Str(String),
    Num,
    Regex,
    /// A whole template without substitutions.
    TplFull,
    /// `` `...${ ``: opens the first substitution.
    TplHead,
    /// `}...${`: closes a substitution and opens the next.
    TplMid,
    /// `` }...` ``: closes the last substitution.
    TplTail,
    Punct(&'static str),
}

pub(crate) const JS_PUNCTS: &[&str] = &[
    ">>>=", "...", "===", "!==", "**=", "<<=", ">>=", ">>>", "&&=", "||=", "??=", "=>", "==", "!=",
    "<=", ">=", "&&", "||", "??", "?.", "++", "--", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=",
    "**", "<<", ">>", "{", "}", "(", ")", "[", "]", ";", ",", "<", ">", "+", "-", "*", "/", "%",
    "&", "|", "^", "!", "~", "?", ":", "=", ".", "@",
];

/// Keywords after which a `/` starts a regex and a `{` starts an object literal (an expression
/// follows them).
pub(crate) const JS_EXPR_KEYWORDS: &[&str] = &[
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
    "yield",
    "await",
    "extends",
];

pub(crate) fn hex_value(cs: &[char], i: &mut usize, n: usize) -> Option<char> {
    let s: String = cs.get(*i..*i + n)?.iter().collect();
    let v = u32::from_str_radix(&s, 16).ok()?;
    *i += n;
    char::from_u32(v).or(Some('\u{fffd}'))
}

/// A `\u` escape (`\uXXXX` or `\u{X...}`) starting just after the `u`.
pub(crate) fn unicode_escape(cs: &[char], i: &mut usize) -> char {
    if cs.get(*i) == Some(&'{') {
        let close = (*i..cs.len()).find(|&k| cs[k] == '}').unwrap_or(cs.len());
        let s: String = cs[*i + 1..close].iter().collect();
        *i = close + 1;
        return u32::from_str_radix(&s, 16)
            .ok()
            .and_then(char::from_u32)
            .unwrap_or('\u{fffd}');
    }
    hex_value(cs, i, 4).unwrap_or('\u{fffd}')
}

pub(crate) fn js_ident_start(c: char) -> bool {
    c.is_alphabetic() || c == '_' || c == '$'
}

pub(crate) fn js_ident_part(c: char) -> bool {
    c.is_alphanumeric() || c == '_' || c == '$' || c == '\u{200c}' || c == '\u{200d}'
}

/// The statement keywords whose `(` opens a head: after the head's `)` a Statement follows, so a `/` there starts a
/// regular expression (ECMA-262 `IfStatement`, `IterationStatement`, `WithStatement`).
const JS_HEAD_KEYWORDS: &[&str] = &["if", "while", "for", "with"];

/// Whether a `/` after the last token of `out` starts a regular expression (ECMA-262 §12, the InputElementRegExp
/// goal) or is division, decided from the lexical context; `Err` where that context does not decide it without a
/// parser (the caller fails closed).
///
/// * `)`: a regex after the `)` of a statement head (`if (..)`, `while (..)`, `for (..)`, `for await (..)`,
///   `with (..)`), division after any other `)` (a call, a grouping, an arrow's parameters never precede `/`);
/// * `}` (not a template continuation): a block or declaration body ends a statement (regex), an object literal or a
///   function / class expression ends an expression (division): undecidable;
/// * an IdentifierName: a property name (after `.` / `?.`) is division; `of` directly inside a `for` head is the
///   for-of keyword or a variable (`for (y = of / 2;;)`): undecidable; a keyword after which an expression starts
///   is a regex; any other name is division;
/// * `]`, a literal, postfix `++` / `--`: division.
fn slash_starts_regex(
    out: &[(JsTok, usize)],
    last_close_was_head: bool,
    in_for_head: bool,
) -> Result<bool, &'static str> {
    let prev_is_dot =
        |k: usize| k > 0 && matches!(out.get(k - 1), Some((JsTok::Punct("." | "?."), _)));
    let n = out.len();
    Ok(match out.last().map(|(t, _)| t) {
        None => true,
        Some(JsTok::Punct(")")) => last_close_was_head,
        Some(JsTok::Punct("}")) => return Err("a `/` after `}`"),
        Some(JsTok::Punct(p)) => !matches!(*p, "]" | "++" | "--"),
        Some(JsTok::Ident(_)) if prev_is_dot(n - 1) => false,
        Some(JsTok::Ident(w)) if w == "of" && in_for_head => {
            return Err("a `/` after `of` in a `for` head")
        }
        Some(JsTok::Ident(w)) => {
            w != "of"
                && (JS_EXPR_KEYWORDS.contains(&w.as_str()) || matches!(w.as_str(), "else" | "do"))
        }
        Some(JsTok::TplHead | JsTok::TplMid) => true,
        Some(_) => false,
    })
}

/// The ECMA-262 tokens of `js` with their char offsets; `Err` (naming the char offset) where a `/` cannot be
/// classified as a regular expression or division from its lexical context ([`slash_starts_regex`]): a guess there
/// could swallow the rest of the module into one token, hiding what the sink judges, so the tokenizer fails closed.
pub(crate) fn js_tokenize(js: &str) -> Result<Vec<(JsTok, usize)>, String> {
    let cs: Vec<char> = js.chars().collect();
    let mut out: Vec<(JsTok, usize)> = Vec::new();
    // one entry per open `{` (false) or `${` (true): a `}` closing a `${` resumes the template
    let mut braces: Vec<bool> = Vec::new();
    // one entry per open `(`: whether it opened a statement head, and whether a `for` head
    let mut parens: Vec<(bool, bool)> = Vec::new();
    // the indices (into `out`) of the `)` tokens that close a statement head
    let mut head_closes: std::collections::HashSet<usize> = std::collections::HashSet::new();
    let mut i = 0;
    let template = |i: &mut usize, cs: &[char], head: bool| -> JsTok {
        // `*i` is just past the opening `` ` `` or the closing `}`
        while *i < cs.len() {
            match cs[*i] {
                '\\' => *i += 2,
                '`' => {
                    *i += 1;
                    return if head { JsTok::TplFull } else { JsTok::TplTail };
                }
                '$' if cs.get(*i + 1) == Some(&'{') => {
                    *i += 2;
                    return if head { JsTok::TplHead } else { JsTok::TplMid };
                }
                _ => *i += 1,
            }
        }
        if head {
            JsTok::TplFull
        } else {
            JsTok::TplTail
        }
    };
    while i < cs.len() {
        let c = cs[i];
        let start = i;
        if c.is_whitespace() || c == '\u{feff}' {
            i += 1;
            continue;
        }
        if c == '/' && cs.get(i + 1) == Some(&'/')
            || (c == '#' && i == 0 && cs.get(1) == Some(&'!'))
        {
            while i < cs.len() && cs[i] != '\n' {
                i += 1;
            }
            continue;
        }
        if c == '/' && cs.get(i + 1) == Some(&'*') {
            i += 2;
            while i < cs.len() && !(cs[i] == '*' && cs.get(i + 1) == Some(&'/')) {
                i += 1;
            }
            i = (i + 2).min(cs.len());
            continue;
        }
        if c == '"' || c == '\'' {
            let mut v = String::new();
            i += 1;
            while i < cs.len() && cs[i] != c {
                if cs[i] == '\\' {
                    i += 1;
                    let Some(&e) = cs.get(i) else { break };
                    i += 1;
                    match e {
                        'n' => v.push('\n'),
                        't' => v.push('\t'),
                        'r' => v.push('\r'),
                        'b' => v.push('\u{8}'),
                        'f' => v.push('\u{c}'),
                        'v' => v.push('\u{b}'),
                        '0' if !cs.get(i).is_some_and(|d| d.is_ascii_digit()) => v.push('\0'),
                        'x' => v.push(hex_value(&cs, &mut i, 2).unwrap_or('\u{fffd}')),
                        'u' => v.push(unicode_escape(&cs, &mut i)),
                        // LineContinuation: contributes nothing
                        '\r' => {
                            if cs.get(i) == Some(&'\n') {
                                i += 1;
                            }
                        }
                        '\n' | '\u{2028}' | '\u{2029}' => {}
                        other => v.push(other),
                    }
                    continue;
                }
                v.push(cs[i]);
                i += 1;
            }
            i += 1;
            out.push((JsTok::Str(v), start));
            continue;
        }
        if c == '`' {
            i += 1;
            let t = template(&mut i, &cs, true);
            if t == JsTok::TplHead {
                braces.push(true);
            }
            out.push((t, start));
            continue;
        }
        if c == '}' && braces.last() == Some(&true) {
            braces.pop();
            i += 1;
            let t = template(&mut i, &cs, false);
            if t == JsTok::TplMid {
                braces.push(true);
            }
            out.push((t, start));
            continue;
        }
        if c.is_ascii_digit() || (c == '.' && cs.get(i + 1).is_some_and(|d| d.is_ascii_digit())) {
            let radix = c == '0' && cs.get(i + 1).is_some_and(|x| "xXoObB".contains(*x));
            while i < cs.len() {
                let d = cs[i];
                let exponent_sign =
                    (d == '+' || d == '-') && !radix && matches!(cs[i - 1], 'e' | 'E');
                if !(d.is_ascii_alphanumeric() || d == '_' || d == '.' || exponent_sign) {
                    break;
                }
                i += 1;
            }
            out.push((JsTok::Num, start));
            continue;
        }
        if js_ident_start(c) || c == '#' || (c == '\\' && cs.get(i + 1) == Some(&'u')) {
            let mut v = String::new();
            if c == '#' {
                v.push('#');
                i += 1;
            }
            while i < cs.len() {
                if cs[i] == '\\' && cs.get(i + 1) == Some(&'u') {
                    i += 2;
                    v.push(unicode_escape(&cs, &mut i));
                } else if js_ident_part(cs[i]) {
                    v.push(cs[i]);
                    i += 1;
                } else {
                    break;
                }
            }
            out.push((JsTok::Ident(v), start));
            continue;
        }
        if c == '/' {
            let in_for_head = parens.last().is_some_and(|&(_, f)| f);
            let after_head = !out.is_empty() && head_closes.contains(&(out.len() - 1));
            let regex = slash_starts_regex(&out, after_head, in_for_head).map_err(|why| {
                format!(
                    "cannot classify `/` as a regular expression or division ({why}), at char offset {start}"
                )
            })?;
            if !regex {
                i += if cs.get(i + 1) == Some(&'=') { 2 } else { 1 };
                out.push((JsTok::Punct(if i - start == 2 { "/=" } else { "/" }), start));
                continue;
            }
        }
        if c == '/' {
            i += 1;
            let mut class = false;
            while i < cs.len() && cs[i] != '\n' && (cs[i] != '/' || class) {
                match cs[i] {
                    '\\' => i += 1,
                    '[' => class = true,
                    ']' => class = false,
                    _ => {}
                }
                i += 1;
            }
            i += 1;
            while i < cs.len() && js_ident_part(cs[i]) {
                i += 1;
            }
            out.push((JsTok::Regex, start));
            continue;
        }
        let rest: String = cs[i..(i + 4).min(cs.len())].iter().collect();
        let p = JS_PUNCTS
            .iter()
            .find(|p| {
                rest.starts_with(**p)
                    // `?.5` is `?` then `.5`
                    && !(**p == "?." && cs.get(i + 2).is_some_and(|d| d.is_ascii_digit()))
            })
            .copied()
            .unwrap_or("?unknown");
        if p == "?unknown" {
            i += 1;
            continue;
        }
        match p {
            "{" => braces.push(false),
            "}" => {
                braces.pop();
            }
            "(" => {
                let n = out.len();
                let kw = |k: usize| match out.get(k) {
                    Some((JsTok::Ident(w), _)) => {
                        let after_dot =
                            k > 0 && matches!(out.get(k - 1), Some((JsTok::Punct("." | "?."), _)));
                        (!after_dot).then_some(w.as_str())
                    }
                    _ => None,
                };
                let prev = n.checked_sub(1).and_then(kw);
                let for_await = prev == Some("await") && n >= 2 && kw(n - 2) == Some("for");
                let head = prev.is_some_and(|w| JS_HEAD_KEYWORDS.contains(&w)) || for_await;
                parens.push((head, prev == Some("for") || for_await));
            }
            ")" => {
                if parens.pop().is_some_and(|(h, _)| h) {
                    head_closes.insert(out.len());
                }
            }
            _ => {}
        }
        i += p.chars().count();
        out.push((JsTok::Punct(p), start));
    }
    Ok(out)
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) enum FrameKind {
    Obj,
    Block,
    Class,
    Paren,
    Bracket,
    /// A `[` opening a ComputedPropertyName of the object literal below it.
    ComputedKey,
    Subst,
}

/// Where an object literal's walk stands inside one PropertyDefinition.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) enum PropAt {
    /// Expecting a property (after `{` or `,`).
    Key,
    /// After a literal PropertyName (`Some` = its StringValue; `None` = a NumericLiteral).
    Name,
    /// After a ComputedPropertyName.
    Computed,
    /// In the value (or a method's parameters and body, or a spread).
    Value,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) enum Colon {
    Key,
    Ternary,
    Label,
}

pub(crate) struct Frame {
    kind: FrameKind,
    /// Open `?` of conditional expressions at this level, awaiting their `:`.
    q: u32,
    prop: PropAt,
    name: Option<String>,
    method: bool,
    /// The token index of the `[` of a ComputedKey frame.
    start: usize,
}

impl Frame {
    fn new(kind: FrameKind, start: usize) -> Self {
        Frame {
            kind,
            q: 0,
            prop: PropAt::Key,
            name: None,
            method: false,
            start,
        }
    }
}

/// What the walk of one emitted program found.
#[derive(Debug, Default)]
pub(crate) struct KeyWalk {
    /// Literal (non-computed) `__proto__` PropertyName definitions: (line, the line's text).
    pub(crate) setter_keys: Vec<(usize, String)>,
    /// ComputedPropertyNames whose only content is the string `"__proto__"`.
    pub(crate) computed_proto: usize,
    /// Member assignments to `__proto__` (`o.__proto__ = v`, `o["__proto__"] = v`): the setter
    /// through property access, a different mechanism from the object-literal key.
    pub(crate) proto_stores: Vec<(usize, String)>,
}

#[cfg(test)]
pub(crate) fn walk_object_keys(js: &str) -> KeyWalk {
    walk_object_key_tokens(js, &js_tokenize(js).expect("the walked text tokenizes"))
}

/// [`walk_object_keys`] over an already tokenized `js` (the final-module sink tokenizes once for all its judges).
pub(crate) fn walk_object_key_tokens(js: &str, toks: &[(JsTok, usize)]) -> KeyWalk {
    let line_of = |pos: usize| js.chars().take(pos).filter(|c| *c == '\n').count() + 1;
    let line_text = |line: usize| {
        let t = js.lines().nth(line - 1).unwrap_or("").trim();
        t.chars().take(160).collect::<String>()
    };
    let mut w = KeyWalk::default();
    let mut frames = vec![Frame::new(FrameKind::Block, 0)];
    let mut last_colon = Colon::Label;
    let mut pending_class: Option<usize> = None;
    let is_p = |k: usize, p: &str| matches!(toks.get(k), Some((JsTok::Punct(x), _)) if *x == p);
    for i in 0..toks.len() {
        let (tok, pos) = &toks[i];
        let proto_ident = matches!(tok, JsTok::Ident(n) if n == "__proto__");
        let proto_str = matches!(tok, JsTok::Str(n) if n == "__proto__");
        // a member store to `__proto__`
        if (proto_ident && i > 0 && (is_p(i - 1, ".") || is_p(i - 1, "?.")) && is_p(i + 1, "="))
            || (proto_str && i > 0 && is_p(i - 1, "[") && is_p(i + 1, "]") && is_p(i + 2, "="))
        {
            let l = line_of(*pos);
            w.proto_stores.push((l, line_text(l)));
        }
        let top = frames.len() - 1;
        let mut consumed = false;
        if frames[top].kind == FrameKind::Obj {
            let f = &mut frames[top];
            match f.prop {
                PropAt::Key => match tok {
                    JsTok::Punct("...") => f.prop = PropAt::Value,
                    JsTok::Punct("*") => f.method = true,
                    JsTok::Ident(n)
                        if matches!(n.as_str(), "get" | "set" | "async")
                            && !matches!(
                                toks.get(i + 1),
                                Some((JsTok::Punct("(" | "," | ":" | "}" | "="), _))
                            ) =>
                    {
                        f.method = true
                    }
                    JsTok::Ident(n) | JsTok::Str(n) => {
                        f.name = Some(n.clone());
                        f.prop = PropAt::Name;
                    }
                    JsTok::Num => {
                        f.name = None;
                        f.prop = PropAt::Name;
                    }
                    _ => {}
                },
                PropAt::Name => match tok {
                    JsTok::Punct(":") => {
                        if f.name.as_deref() == Some("__proto__") && !f.method {
                            let l = line_of(*pos);
                            w.setter_keys.push((l, line_text(l)));
                        }
                        f.prop = PropAt::Value;
                        f.method = false;
                        last_colon = Colon::Key;
                        consumed = true;
                    }
                    JsTok::Punct(",") => {
                        f.prop = PropAt::Key;
                        f.method = false;
                        consumed = true;
                    }
                    JsTok::Punct("}") => {}
                    _ => f.prop = PropAt::Value,
                },
                PropAt::Computed => match tok {
                    JsTok::Punct(":") => {
                        f.prop = PropAt::Value;
                        f.method = false;
                        last_colon = Colon::Key;
                        consumed = true;
                    }
                    JsTok::Punct("}") => {}
                    _ => f.prop = PropAt::Value,
                },
                PropAt::Value => {
                    if *tok == JsTok::Punct(",") && f.q == 0 {
                        f.prop = PropAt::Key;
                        f.method = false;
                        consumed = true;
                    }
                }
            }
        }
        if consumed {
            continue;
        }
        let prev = if i > 0 { Some(&toks[i - 1].0) } else { None };
        match tok {
            JsTok::Punct("?") => frames[top].q += 1,
            JsTok::Punct(":") => {
                if frames[top].q > 0 {
                    frames[top].q -= 1;
                    last_colon = Colon::Ternary;
                } else {
                    last_colon = Colon::Label;
                }
            }
            // the `class` keyword (not a member name `o.class`, not a key `class: v`)
            JsTok::Ident(n)
                if n == "class"
                    && !matches!(prev, Some(JsTok::Punct("." | "?.")))
                    && !is_p(i + 1, ":") =>
            {
                pending_class = Some(frames.len())
            }
            JsTok::Punct("(") => frames.push(Frame::new(FrameKind::Paren, i)),
            JsTok::Punct("[") => {
                let computed =
                    frames[top].kind == FrameKind::Obj && frames[top].prop == PropAt::Key;
                if computed {
                    frames[top].prop = PropAt::Computed;
                }
                frames.push(Frame::new(
                    if computed {
                        FrameKind::ComputedKey
                    } else {
                        FrameKind::Bracket
                    },
                    i,
                ));
            }
            JsTok::Punct("{") => {
                let kind = if pending_class == Some(frames.len()) {
                    pending_class = None;
                    FrameKind::Class
                } else {
                    match prev {
                        None => FrameKind::Block,
                        Some(JsTok::Punct(p)) => match *p {
                            ")" | "=>" | ";" | "{" | "}" => FrameKind::Block,
                            ":" if last_colon == Colon::Label => FrameKind::Block,
                            _ => FrameKind::Obj,
                        },
                        Some(JsTok::Ident(n)) if JS_EXPR_KEYWORDS.contains(&n.as_str()) => {
                            FrameKind::Obj
                        }
                        Some(JsTok::TplHead | JsTok::TplMid) => FrameKind::Obj,
                        Some(_) => FrameKind::Block,
                    }
                };
                frames.push(Frame::new(kind, i));
            }
            JsTok::TplHead => frames.push(Frame::new(FrameKind::Subst, i)),
            JsTok::Punct(")" | "]" | "}") | JsTok::TplTail => {
                if frames.len() > 1 {
                    let f = frames.pop().expect("a frame above the root");
                    if f.kind == FrameKind::ComputedKey
                        && i == f.start + 2
                        && matches!(&toks[f.start + 1].0, JsTok::Str(s) if s == "__proto__")
                    {
                        w.computed_proto += 1;
                    }
                }
            }
            _ => {}
        }
    }
    w
}

/// The runtime's own deliberate literal `__proto__` keys (the null-prototype idiom `{ __proto__: null, .. }`), as
/// the line text the key walk reports. An inline-runtime helper carries them into the module text; every other
/// literal key is refused. Bound to the runtime sources by `runtime_proto_key_lines_equal_the_runtime_sources`.
pub const RUNTIME_PROTO_KEY_LINES: &[&str] = &[
    "return Array.from({ __proto__: null, length: len - skip }, (_, i) => O[i < start ? i : i + skip]);",
];

/// The object-key judge of the final-module sink (`module_sink::check_final_module`, run by `finish_layout` on
/// the complete module text: directive, link prologue, runtime import or inline runtime, temps, `module_consts`
/// and body): no object literal anywhere in the module defines a literal `__proto__` key. A violation is an
/// internal compiler error naming the line, never emitted output.
pub(crate) fn check_module_keys(js: &str, toks: &[(JsTok, usize)]) {
    #[cfg(test)]
    if SINK_OFF.with(|c| c.get()) {
        return;
    }
    let w = walk_object_key_tokens(js, toks);
    #[cfg(test)]
    let drop = crate::package_imports::tests::DROP.with(|d| d.get());
    #[cfg(not(test))]
    let drop: Option<&str> = None;
    let listed = |text: &str| {
        RUNTIME_PROTO_KEY_LINES
            .iter()
            .any(|l| *l == text && Some(*l) != drop)
    };
    if let Some((line, text)) = w.setter_keys.iter().find(|(_, t)| !listed(t)) {
        panic!(
            "internal compiler error: the emitted module defines a literal `__proto__` object key (the \
             prototype setter) at module line {line}: {text}; every object-literal key goes through `obj_key_as`"
        );
    }
}

#[cfg(test)]
thread_local! {
    /// The emitted-program layer's own control compiles programs whose output it judges itself, including
    /// under the literal-key fault; it switches the sink off for that one compilation.
    pub(crate) static SINK_OFF: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}
