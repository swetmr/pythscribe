//! Port of `Lib/re/_parser.py` (CPython 3.14.7, `str` patterns only; requirements 4.2.1).
//!
//! Function map: `State`, `SubPattern` (+ `getwidth`, `dump`), `Tokenizer`, `_class_escape` -> `class_escape`,
//! `_escape` -> `escape`, `_uniq` -> `uniq`, `_parse_sub` -> `parse_sub`, `_parse` -> `parse_inner`, `_parse_flags`
//! -> `parse_flags`, `fix_flags`, `parse`, `parse_template`. The `bytes` arms and the `FutureWarning` sites
//! (`[[a]`, `[a&&b]`, `[a--b]`: "Possible nested set" / "Possible set difference|intersection|symmetric
//! difference|union") are not ported (requirements 1 OUT); the sites are marked `// FutureWarning site`.
//!
//! Positions are code-point indices into the pattern; messages are structured (`error::SreError`).
use crate::alloc::MemoryError;
use crate::alloc::{Alloc, SreVec};
use crate::constants::*;
use crate::error::{Arg, ErrKind, SreError, Template};
use crate::text::{w, Text};
use crate::ucd;
use core::cell::Cell;

type R<T> = Result<T, SreError>;

const SPECIAL_CHARS: &str = ".\\[{()*+?^$|";
const REPEAT_CHARS: &str = "*+?{";
const WHITESPACE: &str = " \t\n\r\x0B\x0C";

fn is_digit(c: u32) -> bool {
    (0x30..=0x39).contains(&c)
}
fn is_octdigit(c: u32) -> bool {
    (0x30..=0x37).contains(&c)
}
fn is_hexdigit(c: u32) -> bool {
    is_digit(c) || (0x61..=0x66).contains(&c) || (0x41..=0x46).contains(&c)
}
fn is_ascii_letter(c: u32) -> bool {
    (0x61..=0x7A).contains(&c) || (0x41..=0x5A).contains(&c)
}
fn in_str(c: u32, s: &str) -> bool {
    s.chars().any(|x| x as u32 == c)
}
fn is_repeat_code(op: u32) -> bool {
    op == MIN_REPEAT || op == MAX_REPEAT || op == POSSESSIVE_REPEAT
}
fn is_unit_code(op: u32) -> bool {
    op == ANY || op == RANGE || op == IN || op == LITERAL || op == NOT_LITERAL || op == CATEGORY
}

/// `int(digits)` saturating at 2^64 (a repeat bound or group number past MAXREPEAT / MAXGROUPS only needs to be
/// known as "too large"; the message keeps the full digits as a span).
fn parse_decimal(digits: &[u32]) -> u128 {
    let mut v: u128 = 0;
    for &d in digits {
        v = v.saturating_mul(10).saturating_add((d - 0x30) as u128);
        if v > (1u128 << 64) {
            v = 1u128 << 64;
        }
    }
    v
}

fn parse_radix(digits: &[u32], radix: u32) -> u64 {
    let mut v: u64 = 0;
    for &d in digits {
        let x = match d {
            0x30..=0x39 => d - 0x30,
            0x61..=0x66 => d - 0x61 + 10,
            0x41..=0x46 => d - 0x41 + 10,
            _ => 0,
        };
        v = v.saturating_mul(radix as u64).saturating_add(x as u64);
    }
    v
}

// ------------------------------------------------------------------------------------------------ the parse tree

/// One `(op, av)` entry of a `SubPattern`.
pub struct Node<'a> {
    pub op: u32,
    pub av: Av<'a>,
}

/// The `av` shapes `_parser.py` produces (plus `Words`, the compiler's CHARSET / BIGCHARSET payload).
pub enum Av<'a> {
    /// ANY, NEGATE.
    None,
    /// LITERAL, NOT_LITERAL, AT, CATEGORY, GROUPREF, MARK...
    Int(u32),
    /// RANGE, RANGE_UNI_IGNORE.
    Range(u32, u32),
    /// IN: the member list.
    Set(SreVec<'a, Node<'a>>),
    /// ATOMIC_GROUP.
    Sub(SubPattern<'a>),
    /// BRANCH `(None, items)`.
    Branch(SreVec<'a, SubPattern<'a>>),
    /// MIN_REPEAT / MAX_REPEAT / POSSESSIVE_REPEAT `(min, max, item)`.
    Repeat {
        min: u32,
        max: u32,
        item: SubPattern<'a>,
    },
    /// SUBPATTERN `(group, add_flags, del_flags, p)`.
    Group {
        group: Option<u32>,
        add: u32,
        del: u32,
        p: SubPattern<'a>,
    },
    /// ASSERT / ASSERT_NOT `(dir, p)`.
    Assert { dir: i32, p: SubPattern<'a> },
    /// GROUPREF_EXISTS `(condgroup, item_yes, item_no)`.
    Cond {
        group: u32,
        yes: SubPattern<'a>,
        no: Option<SubPattern<'a>>,
    },
    /// FAILURE `()`.
    Empty,
    /// CHARSET / BIGCHARSET code words (compiler only).
    Words(SreVec<'a, u32>),
}

/// CPython compares `(op, av)` tuples by value; a `SubPattern` has no `__eq__`, so any `av` holding one compares by
/// identity (never equal across two parses). Sets compare element-wise.
impl<'a> PartialEq for Av<'a> {
    fn eq(&self, o: &Self) -> bool {
        match (self, o) {
            (Av::None, Av::None) | (Av::Empty, Av::Empty) => true,
            (Av::Int(a), Av::Int(b)) => a == b,
            (Av::Range(a, b), Av::Range(c, d)) => a == c && b == d,
            (Av::Set(a), Av::Set(b)) => a.as_slice() == b.as_slice(),
            (Av::Words(a), Av::Words(b)) => a.as_slice() == b.as_slice(),
            _ => false,
        }
    }
}

impl<'a> PartialEq for Node<'a> {
    fn eq(&self, o: &Self) -> bool {
        self.op == o.op && self.av == o.av
    }
}

impl<'a> Node<'a> {
    pub fn int(op: u32, v: u32) -> Self {
        Node { op, av: Av::Int(v) }
    }
}

/// `_parser.SubPattern`: a list of nodes plus the cached width.
pub struct SubPattern<'a> {
    pub data: SreVec<'a, Node<'a>>,
    width: Cell<Option<(u128, u128)>>,
}

impl<'a> SubPattern<'a> {
    pub fn new(alloc: Alloc<'a>) -> Self {
        SubPattern {
            data: SreVec::new(alloc),
            width: Cell::new(None),
        }
    }

    pub fn len(&self) -> usize {
        self.data.len()
    }

    pub fn is_empty(&self) -> bool {
        self.data.is_empty()
    }

    /// `getwidth()`: the (min, max) width, clamped to MAXWIDTH, cached.
    pub fn getwidth(&self, state: &State<'a>) -> (u128, u128) {
        if let Some(w) = self.width.get() {
            return w;
        }
        let mut lo: u128 = 0;
        let mut hi: u128 = 0;
        for n in self.data.as_slice() {
            match (&n.op, &n.av) {
                (&BRANCH, Av::Branch(items)) => {
                    let mut i = MAXWIDTH;
                    let mut j: u128 = 0;
                    for it in items.as_slice() {
                        let (l, h) = it.getwidth(state);
                        i = i.min(l);
                        j = j.max(h);
                    }
                    lo += i;
                    hi += j;
                }
                (&ATOMIC_GROUP, Av::Sub(p)) => {
                    let (i, j) = p.getwidth(state);
                    lo += i;
                    hi += j;
                }
                (&SUBPATTERN, Av::Group { p, .. }) => {
                    let (i, j) = p.getwidth(state);
                    lo += i;
                    hi += j;
                }
                (op, Av::Repeat { min, max, item }) if is_repeat_code(*op) => {
                    let (i, j) = item.getwidth(state);
                    lo += i * (*min as u128);
                    if *max == MAXREPEAT && j != 0 {
                        hi = MAXWIDTH;
                    } else {
                        hi += j * (*max as u128);
                    }
                }
                (op, _) if is_unit_code(*op) => {
                    lo += 1;
                    hi += 1;
                }
                (&GROUPREF, Av::Int(g)) => {
                    let (i, j) = state.width_of(*g).unwrap_or((0, 0));
                    lo += i;
                    hi += j;
                }
                (&GROUPREF_EXISTS, Av::Cond { yes, no, .. }) => {
                    let (mut i, mut j) = yes.getwidth(state);
                    if let Some(no) = no {
                        let (l, h) = no.getwidth(state);
                        i = i.min(l);
                        j = j.max(h);
                    } else {
                        i = 0;
                    }
                    lo += i;
                    hi += j;
                }
                (&SUCCESS, _) => break,
                _ => {}
            }
            // Python ints are unbounded; the clamp below is what the caller sees. Keep the sums bounded meanwhile.
            lo = lo.min(MAXWIDTH * 4);
            hi = hi.min(MAXWIDTH * 4);
        }
        let w = (lo.min(MAXWIDTH), hi.min(MAXWIDTH));
        self.width.set(Some(w));
        w
    }

    /// `SubPattern.dump(level)`, byte for byte, into `out`.
    pub fn dump(&self, level: usize, out: &mut Text<'a>) -> Result<(), MemoryError> {
        fn indent(out: &mut Text<'_>, level: usize) -> Result<(), MemoryError> {
            for _ in 0..level {
                out.s("  ")?;
            }
            Ok(())
        }
        fn num(out: &mut Text<'_>, v: u32) -> Result<(), MemoryError> {
            if v == MAXREPEAT {
                out.s("MAXREPEAT")
            } else {
                out.put(v)
            }
        }
        for n in self.data.as_slice() {
            indent(out, level)?;
            out.s(opcode_name(n.op))?;
            match &n.av {
                Av::Set(members) if n.op == IN => {
                    out.s("\n")?;
                    for m in members.as_slice() {
                        indent(out, level + 1)?;
                        out.s(opcode_name(m.op))?;
                        match &m.av {
                            Av::Int(v) if m.op == CATEGORY => w!(out, " ", ch_name(*v), "\n")?,
                            Av::Int(v) => w!(out, " ", *v, "\n")?,
                            Av::Range(a, b) => w!(out, " (", *a, ", ", *b, ")\n")?,
                            Av::None => out.s(" None\n")?,
                            _ => out.s(" ?\n")?,
                        }
                    }
                }
                Av::Branch(items) if n.op == BRANCH => {
                    out.s("\n")?;
                    for (i, a) in items.as_slice().iter().enumerate() {
                        if i != 0 {
                            indent(out, level)?;
                            out.s("OR\n")?;
                        }
                        a.dump(level + 1, out)?;
                    }
                }
                Av::Cond { group, yes, no } => {
                    w!(out, " ", *group, "\n")?;
                    yes.dump(level + 1, out)?;
                    if let Some(no) = no {
                        if !no.is_empty() {
                            indent(out, level)?;
                            out.s("ELSE\n")?;
                            no.dump(level + 1, out)?;
                        }
                    }
                }
                Av::Sub(p) => {
                    out.s("\n")?;
                    p.dump(level + 1, out)?;
                }
                Av::Repeat { min, max, item } => {
                    out.s(" ")?;
                    num(out, *min)?;
                    out.s(" ")?;
                    num(out, *max)?;
                    out.s("\n")?;
                    item.dump(level + 1, out)?;
                }
                Av::Group { group, add, del, p } => {
                    match group {
                        Some(g) => w!(out, " ", *g)?,
                        None => out.s(" None")?,
                    }
                    w!(out, " ", *add, " ", *del, "\n")?;
                    p.dump(level + 1, out)?;
                }
                Av::Assert { dir, p } => {
                    w!(out, " ", *dir, "\n")?;
                    p.dump(level + 1, out)?;
                }
                Av::Empty => out.s("\n")?,
                Av::Int(v) if n.op == AT => w!(out, " ", at_name(*v), "\n")?,
                Av::Int(v) if n.op == CATEGORY => w!(out, " ", ch_name(*v), "\n")?,
                Av::Int(v) => w!(out, " ", *v, "\n")?,
                Av::None => out.s(" None\n")?,
                Av::Range(a, b) => w!(out, " (", *a, ", ", *b, ")\n")?,
                Av::Set(_) | Av::Branch(_) | Av::Words(_) => out.s(" ?\n")?,
            }
        }
        Ok(())
    }
}

/// `_parser.State`: the group bookkeeping of one parse.
pub struct State<'a> {
    pub alloc: Alloc<'a>,
    pub flags: u32,
    /// `groupdict`: (name start, name end, gid), in insertion order.
    pub groupdict: SreVec<'a, (u32, u32, u32)>,
    /// `groupwidths` (index 0 = group 0; `None` = open), for the groups above `preset`.
    pub groupwidths: SreVec<'a, Option<(u128, u128)>>,
    /// V-E1's MAXGROUPS boundary entry: this many already-closed groups (width (0, 0)) precede `groupwidths`'
    /// entries in the numbering, without being materialised (CPython's test twin is an offset list).
    pub preset: u32,
    pub lookbehindgroups: Option<u32>,
    /// `grouprefpos`: (group, position), insertion order.
    pub grouprefpos: SreVec<'a, (u32, i64)>,
}

impl<'a> State<'a> {
    pub fn new(alloc: Alloc<'a>) -> R<Self> {
        let mut groupwidths = SreVec::new(alloc);
        groupwidths.push(None)?;
        Ok(State {
            alloc,
            flags: 0,
            groupdict: SreVec::new(alloc),
            groupwidths,
            preset: 0,
            lookbehindgroups: None,
            grouprefpos: SreVec::new(alloc),
        })
    }

    pub fn groups(&self) -> u32 {
        self.groupwidths.len() as u32 + self.preset
    }

    /// `groupwidths[gid]` over the preset offset (a preset group is closed with width (0, 0)).
    fn width_of(&self, gid: u32) -> Option<(u128, u128)> {
        if gid == 0 {
            return self.groupwidths[0];
        }
        if gid <= self.preset {
            return Some((0, 0));
        }
        self.groupwidths[(gid - self.preset) as usize]
    }

    fn set_width(&mut self, gid: u32, w: (u128, u128)) {
        if gid > self.preset {
            self.groupwidths[(gid - self.preset) as usize] = Some(w);
        }
    }

    pub fn group_by_name(&self, pattern: &[u32], name: &[u32]) -> Option<u32> {
        self.groupdict
            .as_slice()
            .iter()
            .find(|(s, e, _)| &pattern[*s as usize..*e as usize] == name)
            .map(|&(_, _, g)| g)
    }

    /// `opengroup(name)`: errors are returned WITHOUT a position (the caller re-raises them at its own).
    fn opengroup(&mut self, pattern: &[u32], name: Option<(u32, u32)>) -> R<u32> {
        let gid = self.groups();
        self.groupwidths.push(None)?;
        if (self.groups() as u64) > MAXGROUPS {
            return Err(SreError::new(
                ErrKind::PatternError,
                Template::TooManyGroups,
            ));
        }
        if let Some((s, e)) = name {
            if let Some(ogid) = self.group_by_name(pattern, &pattern[s as usize..e as usize]) {
                return Err(SreError::new(
                    ErrKind::PatternError,
                    Template::RedefinitionOfGroupName,
                )
                .arg(Arg::Span(s, e))
                .arg(Arg::Int(gid as u64))
                .arg(Arg::Int(ogid as u64)));
            }
            self.groupdict.push((s, e, gid))?;
        }
        Ok(gid)
    }

    fn closegroup(&mut self, gid: u32, p: &SubPattern<'a>) {
        let w = p.getwidth(self);
        self.set_width(gid, w);
    }

    fn checkgroup(&self, gid: u32) -> bool {
        gid < self.groups() && self.width_of(gid).is_some()
    }

    fn checklookbehindgroup(&self, gid: u32, source: &Tokenizer) -> R<()> {
        if let Some(lb) = self.lookbehindgroups {
            if !self.checkgroup(gid) {
                return Err(source.error(Template::CannotReferToOpenGroup, 0));
            }
            if gid >= lb {
                return Err(source.error(Template::CannotReferToLookbehindGroup, 0));
            }
        }
        Ok(())
    }
}

// ------------------------------------------------------------------------------------------------ the tokenizer

/// A token: one code point, or a two-code-point escape (`\` + c).
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Tok {
    pub a: u32,
    pub b: Option<u32>,
}

impl Tok {
    fn len(&self) -> usize {
        if self.b.is_some() {
            2
        } else {
            1
        }
    }
    fn is(&self, c: char) -> bool {
        self.b.is_none() && self.a == c as u32
    }
    fn is_escape(&self) -> bool {
        self.b.is_some()
    }
    fn in_str(&self, s: &str) -> bool {
        self.b.is_none() && in_str(self.a, s)
    }
}

/// `_parser.Tokenizer` over code points.
pub struct Tokenizer<'p> {
    pub s: &'p [u32],
    index: usize,
    pub next: Option<Tok>,
}

impl<'p> Tokenizer<'p> {
    pub fn new(s: &'p [u32]) -> R<Self> {
        let mut t = Tokenizer {
            s,
            index: 0,
            next: None,
        };
        t.advance()?;
        Ok(t)
    }

    fn advance(&mut self) -> R<()> {
        let mut index = self.index;
        let Some(&c) = self.s.get(index) else {
            self.next = None;
            return Ok(());
        };
        let mut tok = Tok { a: c, b: None };
        if c == '\\' as u32 {
            index += 1;
            match self.s.get(index) {
                Some(&d) => tok.b = Some(d),
                None => {
                    return Err(SreError::new(
                        ErrKind::PatternError,
                        Template::BadEscapeEndOfPattern,
                    )
                    .at(self.s, self.s.len() as i64 - 1))
                }
            }
        }
        self.index = index + 1;
        self.next = Some(tok);
        Ok(())
    }

    fn match_(&mut self, c: char) -> R<bool> {
        if self.next.is_some_and(|t| t.is(c)) {
            self.advance()?;
            return Ok(true);
        }
        Ok(false)
    }

    fn get(&mut self) -> R<Option<Tok>> {
        let this = self.next;
        self.advance()?;
        Ok(this)
    }

    /// `getwhile(n, charset)`: consume up to `n` single-cp tokens satisfying `pred`; returns how many. Generic, never a
    /// `fn` pointer: a pointer that survives inlining (opt-level z) is a `call_indirect` and a table, which S4 refuses.
    fn getwhile(&mut self, n: usize, pred: impl Fn(u32) -> bool) -> R<usize> {
        let mut got = 0;
        for _ in 0..n {
            match self.next {
                Some(t) if t.b.is_none() && pred(t.a) => {
                    got += 1;
                    self.advance()?;
                }
                _ => break,
            }
        }
        Ok(got)
    }

    /// `getuntil(terminator, name)`: the span (start, end) of the collected text.
    fn getuntil(
        &mut self,
        terminator: char,
        missing: Template,
        unterminated: Template,
    ) -> R<(u32, u32)> {
        let start = self.tell();
        loop {
            let c = self.next;
            self.advance()?;
            match c {
                None => {
                    let len = self.tell() - start;
                    if len == 0 {
                        return Err(self.error(missing, 0));
                    }
                    return Err(self.error(unterminated, len));
                }
                Some(t) if t.is(terminator) => {
                    let end = self.tell() - 1;
                    if end == start {
                        return Err(self.error(missing, 1));
                    }
                    return Ok((start as u32, end as u32));
                }
                Some(_) => {}
            }
        }
    }

    pub fn tell(&self) -> usize {
        self.index - self.next.map_or(0, |t| t.len())
    }

    fn seek(&mut self, index: usize) -> R<()> {
        self.index = index;
        self.advance()
    }

    pub fn error(&self, t: Template, offset: usize) -> SreError {
        SreError::new(ErrKind::PatternError, t).at(self.s, self.tell() as i64 - offset as i64)
    }

    /// `checkgroupname(name, offset)` (str patterns: `isidentifier`).
    fn checkgroupname(&self, span: (u32, u32), offset: usize) -> R<()> {
        let name = &self.s[span.0 as usize..span.1 as usize];
        if !ucd::is_identifier(name) {
            return Err(self
                .error(Template::BadCharacterInGroupName, name.len() + offset)
                .arg(Arg::Span(span.0, span.1)));
        }
        Ok(())
    }
}

fn is_decimal_ascii(s: &[u32]) -> bool {
    !s.is_empty() && s.iter().all(|&c| is_digit(c))
}

// ------------------------------------------------------------------------------------------------ escapes

/// `_class_escape(source, escape)`: `start` = the index of the backslash (the escape text is `s[start..tell()]`).
fn class_escape<'a>(
    alloc: Alloc<'a>,
    source: &mut Tokenizer,
    tok: Tok,
    start: usize,
) -> R<Node<'a>> {
    let c = tok.b.unwrap_or(0);
    // ESCAPES first (so `\b` is a backspace inside a class)
    if let Some(v) = simple_escape(c) {
        return Ok(Node::int(LITERAL, v));
    }
    // CATEGORIES whose code is IN
    if let Some(cat) = category_code(c) {
        return category_node(alloc, cat);
    }
    let bad = |source: &Tokenizer| {
        let len = source.tell() - start;
        source
            .error(Template::BadEscape, len)
            .arg(Arg::Span(start as u32, (start + len) as u32))
    };
    match c {
        0x78 => {
            // \x: exactly two hex digits
            source.getwhile(2, is_hexdigit)?;
            let len = source.tell() - start;
            if len != 4 {
                return Err(source
                    .error(Template::IncompleteEscape, len)
                    .arg(Arg::Span(start as u32, (start + len) as u32)));
            }
            Ok(Node::int(
                LITERAL,
                parse_radix(&source.s[start + 2..start + 4], 16) as u32,
            ))
        }
        0x75 => {
            source.getwhile(4, is_hexdigit)?;
            let len = source.tell() - start;
            if len != 6 {
                return Err(source
                    .error(Template::IncompleteEscape, len)
                    .arg(Arg::Span(start as u32, (start + len) as u32)));
            }
            Ok(Node::int(
                LITERAL,
                parse_radix(&source.s[start + 2..start + 6], 16) as u32,
            ))
        }
        0x55 => {
            source.getwhile(8, is_hexdigit)?;
            let len = source.tell() - start;
            if len != 10 {
                return Err(source
                    .error(Template::IncompleteEscape, len)
                    .arg(Arg::Span(start as u32, (start + len) as u32)));
            }
            let v = parse_radix(&source.s[start + 2..start + 10], 16);
            if v > 0x10FFFF {
                return Err(bad(source)); // chr(c) -> ValueError -> "bad escape"
            }
            Ok(Node::int(LITERAL, v as u32))
        }
        0x4E => Err(refused_named_escape(source, start)),
        _ if is_octdigit(c) => {
            source.getwhile(2, is_octdigit)?;
            let len = source.tell() - start;
            let v = parse_radix(&source.s[start + 1..start + len], 8);
            if v > 0o377 {
                return Err(source
                    .error(Template::OctalEscapeOutOfRange, len)
                    .arg(Arg::Span(start as u32, (start + len) as u32)));
            }
            Ok(Node::int(LITERAL, v as u32))
        }
        _ if is_digit(c) => Err(bad(source)),
        _ if is_ascii_letter(c) => Err(bad(source)),
        _ => Ok(Node::int(LITERAL, c)),
    }
}

fn refused_named_escape(source: &Tokenizer, start: usize) -> SreError {
    SreError::new(ErrKind::NotImplementedError, Template::RefusedNamedEscape)
        .at(source.s, start as i64)
}

/// `ESCAPES`: `\a \b \f \n \r \t \v \\`.
fn simple_escape(c: u32) -> Option<u32> {
    Some(match c {
        0x61 => 7,
        0x62 => 8,
        0x66 => 12,
        0x6E => 10,
        0x72 => 13,
        0x74 => 9,
        0x76 => 11,
        0x5C => 0x5C,
        _ => return None,
    })
}

/// `CATEGORIES` whose code is `(IN, [(CATEGORY, x)])`.
fn category_code(c: u32) -> Option<u32> {
    Some(match c {
        0x64 => CATEGORY_DIGIT,
        0x44 => CATEGORY_NOT_DIGIT,
        0x73 => CATEGORY_SPACE,
        0x53 => CATEGORY_NOT_SPACE,
        0x77 => CATEGORY_WORD,
        0x57 => CATEGORY_NOT_WORD,
        _ => return None,
    })
}

fn category_node<'a>(alloc: Alloc<'a>, cat: u32) -> R<Node<'a>> {
    let mut set = SreVec::new(alloc);
    set.push(Node::int(CATEGORY, cat))?;
    Ok(Node {
        op: IN,
        av: Av::Set(set),
    })
}

/// `CATEGORIES` whose code is `(AT, x)`: `\A \b \B \z \Z`.
fn at_code(c: u32) -> Option<u32> {
    Some(match c {
        0x41 => AT_BEGINNING_STRING,
        0x62 => AT_BOUNDARY,
        0x42 => AT_NON_BOUNDARY,
        0x7A => AT_END_STRING,
        // CONTROL C-27 (validation 3.1): the shim's D-R5 model read `\Z` as the letter Z.
        #[cfg(not(feature = "fault-c27-z-literal"))]
        0x5A => AT_END_STRING,
        _ => return None,
    })
}

/// `_escape(source, escape, state)`.
fn escape<'a>(source: &mut Tokenizer, state: &State<'a>, tok: Tok, start: usize) -> R<Node<'a>> {
    let alloc = state.alloc;
    let c = tok.b.unwrap_or(0);
    // CATEGORIES first (so `\b` is a word boundary)
    if let Some(at) = at_code(c) {
        return Ok(Node::int(AT, at));
    }
    // CONTROL C-27 (validation 3.1): the shim's D-R5 model, `\Z` read as the letter Z (`LITERAL 90`).
    #[cfg(feature = "fault-c27-z-literal")]
    if c == 0x5A {
        return Ok(Node::int(LITERAL, 0x5A));
    }
    if let Some(cat) = category_code(c) {
        return category_node(alloc, cat);
    }
    if let Some(v) = simple_escape(c) {
        return Ok(Node::int(LITERAL, v));
    }
    let bad = |source: &Tokenizer| {
        let len = source.tell() - start;
        source
            .error(Template::BadEscape, len)
            .arg(Arg::Span(start as u32, (start + len) as u32))
    };
    match c {
        0x78 | 0x75 | 0x55 | 0x4E => {
            // the same arms as in a class (a reborrow through class_escape, bar the ESCAPES/CATEGORIES order,
            // which the two early returns above already decided)
            class_escape(alloc, source, tok, start)
        }
        0x30 => {
            // octal escape
            source.getwhile(2, is_octdigit)?;
            let len = source.tell() - start;
            Ok(Node::int(
                LITERAL,
                parse_radix(&source.s[start + 1..start + len], 8) as u32,
            ))
        }
        _ if is_digit(c) => {
            // octal escape *or* decimal group reference (sigh)
            if source.next.is_some_and(|t| t.b.is_none() && is_digit(t.a)) {
                source.get()?;
                let d1 = source.s[start + 1];
                let d2 = source.s[start + 2];
                if is_octdigit(d1)
                    && is_octdigit(d2)
                    && source
                        .next
                        .is_some_and(|t| t.b.is_none() && is_octdigit(t.a))
                {
                    // got three octal digits; this is an octal escape
                    source.get()?;
                    let len = source.tell() - start;
                    let v = parse_radix(&source.s[start + 1..start + len], 8);
                    if v > 0o377 {
                        return Err(source
                            .error(Template::OctalEscapeOutOfRange, len)
                            .arg(Arg::Span(start as u32, (start + len) as u32)));
                    }
                    return Ok(Node::int(LITERAL, v as u32));
                }
            }
            // not an octal escape, so this is a group reference
            let len = source.tell() - start;
            let group = parse_decimal(&source.s[start + 1..start + len]);
            if group < state.groups() as u128 {
                let group = group as u32;
                if !state.checkgroup(group) {
                    return Err(source.error(Template::CannotReferToOpenGroup, len));
                }
                state.checklookbehindgroup(group, source)?;
                return Ok(Node::int(GROUPREF, group));
            }
            Err(source
                .error(Template::InvalidGroupReference, len - 1)
                .arg(Arg::Decimal((start + 1) as u32, (start + len) as u32)))
        }
        _ if is_ascii_letter(c) => Err(bad(source)),
        _ => Ok(Node::int(LITERAL, c)),
    }
}

/// `_uniq(items)`: order-preserving dedupe (CPython: `list(dict.fromkeys(items))`).
fn uniq<'a>(mut items: SreVec<'a, Node<'a>>) -> R<SreVec<'a, Node<'a>>> {
    let mut out: SreVec<'a, Node<'a>> = SreVec::new(items.alloc());
    while !items.is_empty() {
        let n = items.remove(0);
        if !out.as_slice().contains(&n) {
            out.push(n)?;
        }
    }
    Ok(out)
}

// ------------------------------------------------------------------------------------------------ the parser

fn depth_check(depth: u32) -> R<()> {
    if depth > SRE_MAX_DEPTH || !crate::alloc::stack_ok() {
        return Err(SreError::new(
            ErrKind::RecursionError,
            Template::MaximumRecursionDepth,
        ));
    }
    Ok(())
}

/// `_parse_sub(source, state, verbose, nested)`: an alternation `a|b|c`. `depth` is the port's one depth counter.
///
/// `parse_sub` and `parse_inner` are the ONLY parser functions on the recursion cycle, so their frames are what the stack
/// reserve multiplies by `SRE_MAX_DEPTH` (requirements 4.2.5). They hold the recursion edges and nothing else; every
/// non-recursive step is an `#[inline(never)]` helper, whose frame is on the stack once, not once per level.
fn parse_sub<'a>(
    source: &mut Tokenizer,
    state: &mut State<'a>,
    mut verbose: bool,
    nested: u32,
    depth: u32,
) -> R<SubPattern<'a>> {
    depth_check(depth)?;
    let alloc = state.alloc;
    let mut items: SreVec<'a, SubPattern<'a>> = SreVec::new(alloc);
    loop {
        let first = nested == 0 && items.is_empty();
        let item = parse_inner(source, state, verbose, nested + 1, first, depth)?;
        items.push(item)?;
        if !source.match_('|')? {
            break;
        }
        if nested == 0 {
            verbose = state.flags & SRE_FLAG_VERBOSE != 0;
        }
    }
    if items.len() == 1 {
        return Ok(items.pop().unwrap());
    }
    alternation(alloc, items)
}

/// The tail of `_parse_sub`: the items of a real alternation -> their common prefix, then a set or a branch.
#[inline(never)]
fn alternation<'a>(alloc: Alloc<'a>, mut items: SreVec<'a, SubPattern<'a>>) -> R<SubPattern<'a>> {
    let mut subpattern = SubPattern::new(alloc);

    // check if all items share a common prefix
    loop {
        let all_same = {
            let its = items.as_slice();
            if its.iter().any(|it| it.is_empty()) {
                false
            } else {
                let prefix = &its[0].data[0];
                its.iter().all(|it| it.data[0] == *prefix)
            }
        };
        if !all_same {
            break;
        }
        // all subitems start with a common "prefix": move it out of the branch
        let prefix = items[0].data.remove(0);
        for it in items.as_mut_slice().iter_mut().skip(1) {
            drop(it.data.remove(0));
        }
        subpattern.data.push(prefix)?;
    }

    // check if the branch can be replaced by a character set
    let as_set = items.as_slice().iter().all(|it| {
        it.len() == 1 && {
            let n = &it.data[0];
            n.op == LITERAL
                || (n.op == IN
                    && !matches!(&n.av, Av::Set(s) if s.first().is_some_and(|m| m.op == NEGATE)))
        }
    });
    if as_set {
        let mut set: SreVec<'a, Node<'a>> = SreVec::new(alloc);
        for it in items.as_mut_slice().iter_mut() {
            let n = it.data.remove(0);
            match n.av {
                Av::Set(mut members) if n.op == IN => {
                    while !members.is_empty() {
                        set.push(members.remove(0))?;
                    }
                }
                av => set.push(Node { op: n.op, av })?,
            }
        }
        // we can store this as a character set instead of a branch (the compiler may optimize this even more)
        subpattern.data.push(Node {
            op: IN,
            av: Av::Set(uniq(set)?),
        })?;
        return Ok(subpattern);
    }

    subpattern.data.push(Node {
        op: BRANCH,
        av: Av::Branch(items),
    })?;
    Ok(subpattern)
}

/// What a `(` turned out to open, once [`group_head`] has consumed its prefix.
enum Head {
    /// `(?#...)` or `(?P=name)`: already complete.
    Done,
    /// `(?flags)`: the global flags changed.
    GlobalFlags,
    /// `(?=`, `(?!`, `(?<=`, `(?<!`; `outermost` = this lookbehind opened `state.lookbehindgroups`.
    Assert {
        dir: i32,
        positive: bool,
        outermost: bool,
    },
    /// `(?(id)`.
    Cond { group: u32 },
    /// A capturing, non-capturing, atomic or scoped-flags group, already opened on `state`.
    Group {
        group: Option<u32>,
        atomic: bool,
        add: u32,
        del: u32,
    },
}

/// `_parse(source, state, verbose, nested, first)`: a simple pattern.
fn parse_inner<'a>(
    source: &mut Tokenizer,
    state: &mut State<'a>,
    mut verbose: bool,
    nested: u32,
    first: bool,
    depth: u32,
) -> R<SubPattern<'a>> {
    depth_check(depth)?;
    let mut subpattern = SubPattern::new(state.alloc);

    loop {
        let Some(this) = source.next else {
            break; // end of pattern
        };
        if this.in_str("|)") {
            break; // end of subpattern
        }
        let this_start = source.tell();
        source.get()?;

        if verbose && skip_verbose(source, this)? {
            continue;
        }
        if !this.is('(') {
            parse_atom(source, state, &mut subpattern, this, this_start)?;
            continue;
        }

        let start = source.tell() - 1;
        match group_head(source, state, &mut subpattern, first, start)? {
            Head::Done => {}
            Head::GlobalFlags => verbose = state.flags & SRE_FLAG_VERBOSE != 0,
            Head::Assert {
                dir,
                positive,
                outermost,
            } => {
                let p = parse_sub(source, state, verbose, nested + 1, depth + 1)?;
                if outermost {
                    state.lookbehindgroups = None;
                }
                close_paren(source, start)?;
                push_assert(&mut subpattern, dir, positive, p)?;
            }
            Head::Cond { group } => {
                let yes = parse_inner(source, state, verbose, nested + 1, false, depth + 1)?;
                push_cond(&mut subpattern, group, yes)?;
                if source.match_('|')? {
                    let no = parse_inner(source, state, verbose, nested + 1, false, depth + 1)?;
                    set_cond_no(&mut subpattern, no);
                    if source.next.is_some_and(|t| t.is('|')) {
                        return Err(
                            source.error(Template::ConditionalBackrefMoreThanTwoBranches, 0)
                        );
                    }
                }
                close_paren(source, start)?;
            }
            Head::Group {
                group,
                atomic,
                add,
                del,
            } => {
                let sub_verbose =
                    (verbose || add & SRE_FLAG_VERBOSE != 0) && del & SRE_FLAG_VERBOSE == 0;
                let p = parse_sub(source, state, sub_verbose, nested + 1, depth + 1)?;
                close_paren(source, start)?;
                if let Some(g) = group {
                    state.closegroup(g, &p);
                }
                push_group(&mut subpattern, group, atomic, add, del, p)?;
            }
        }
    }

    unpack_groups(&mut subpattern)?;
    Ok(subpattern)
}

/// Verbose mode: is `this` (already consumed) whitespace or a comment? A comment is skipped to its newline.
#[inline(never)]
fn skip_verbose(source: &mut Tokenizer, this: Tok) -> R<bool> {
    if this.in_str(WHITESPACE) {
        return Ok(true);
    }
    if this.is('#') {
        loop {
            match source.get()? {
                None => break,
                Some(t) if t.is('\n') => break,
                _ => {}
            }
        }
        return Ok(true);
    }
    Ok(false)
}

/// Every token of `_parse` but `(`.
#[inline(never)]
fn parse_atom<'a>(
    source: &mut Tokenizer,
    state: &State<'a>,
    subpattern: &mut SubPattern<'a>,
    this: Tok,
    this_start: usize,
) -> R<()> {
    if this.is_escape() {
        let code = escape(source, state, this, this_start)?;
        subpattern.data.push(code)?;
    } else if !in_str(this.a, SPECIAL_CHARS) {
        subpattern.data.push(Node::int(LITERAL, this.a))?;
    } else if this.is('[') {
        parse_set(source, state.alloc, subpattern)?;
    } else if this.in_str(REPEAT_CHARS) {
        parse_repeat(source, state.alloc, subpattern, this)?;
    } else if this.is('.') {
        subpattern.data.push(Node {
            op: ANY,
            av: Av::None,
        })?;
    } else if this.is('^') {
        subpattern.data.push(Node::int(AT, AT_BEGINNING))?;
    } else if this.is('$') {
        subpattern.data.push(Node::int(AT, AT_END))?;
    } else {
        // unreachable: every SPECIAL_CHARS member is handled above
        return Err(source.error(Template::UnexpectedEndOfPattern, 0));
    }
    Ok(())
}

/// `[...]`, with `[` consumed.
#[inline(never)]
fn parse_set<'a>(
    source: &mut Tokenizer,
    alloc: Alloc<'a>,
    subpattern: &mut SubPattern<'a>,
) -> R<()> {
    let here = source.tell() - 1;
    // character set
    let mut set: SreVec<'a, Node<'a>> = SreVec::new(alloc);
    // FutureWarning site: `source.next == '['` ("Possible nested set at position %d")
    let negate = source.match_('^')?;
    // check remaining characters
    loop {
        let t_start = source.tell();
        let Some(this) = source.get()? else {
            return Err(source.error(Template::UnterminatedCharacterSet, source.tell() - here));
        };
        if this.is(']') && !set.is_empty() {
            break;
        }
        let mut code1 = if this.is_escape() {
            class_escape(alloc, source, this, t_start)?
        } else {
            // FutureWarning site: `set and this in '-&~|' and source.next == this`
            Node::int(LITERAL, this.a)
        };
        if source.match_('-')? {
            // potential range
            let u_start = source.tell();
            let Some(that) = source.get()? else {
                return Err(source.error(Template::UnterminatedCharacterSet, source.tell() - here));
            };
            if that.is(']') {
                if code1.op == IN {
                    code1 = take_first_member(code1);
                }
                set.push(code1)?;
                set.push(Node::int(LITERAL, '-' as u32))?;
                break;
            }
            let code2 = if that.is_escape() {
                class_escape(alloc, source, that, u_start)?
            } else {
                // FutureWarning site: `that == '-'` ("Possible set difference")
                Node::int(LITERAL, that.a)
            };
            // `%s-%s` and the offset use the TOKENS `this` / `that` (1 or 2 cps), not the expanded escape
            let (t_end, u_end) = (t_start + this.len(), u_start + that.len());
            let range_error = |source: &Tokenizer| {
                // CONTROL C-28 (validation 3.1): the error position taken at the range's END character
                // instead of its start (the offset drops `this` and the dash).
                #[cfg(feature = "fault-c28-range-pos")]
                let offset = u_end - u_start;
                #[cfg(not(feature = "fault-c28-range-pos"))]
                let offset = (t_end - t_start) + 1 + (u_end - u_start);
                source
                    .error(Template::BadCharacterRange, offset)
                    .arg(Arg::Span(t_start as u32, t_end as u32))
                    .arg(Arg::Span(u_start as u32, u_end as u32))
            };
            let (Av::Int(lo), Av::Int(hi)) = (&code1.av, &code2.av) else {
                return Err(range_error(source));
            };
            if code1.op != LITERAL || code2.op != LITERAL {
                return Err(range_error(source));
            }
            let (lo, hi) = (*lo, *hi);
            if hi < lo {
                return Err(range_error(source));
            }
            set.push(Node {
                op: RANGE,
                av: Av::Range(lo, hi),
            })?;
        } else {
            if code1.op == IN {
                code1 = take_first_member(code1);
            }
            set.push(code1)?;
        }
    }

    let mut set = uniq(set)?;
    // XXX: <fl> should move set optimization to compiler!
    if set.len() == 1 && set[0].op == LITERAL {
        // optimization
        let n = set.pop().unwrap();
        if negate {
            subpattern.data.push(Node {
                op: NOT_LITERAL,
                av: n.av,
            })?;
        } else {
            subpattern.data.push(n)?;
        }
    } else {
        if negate {
            set.insert(
                0,
                Node {
                    op: NEGATE,
                    av: Av::None,
                },
            )?;
        }
        // charmap optimization can't be added here because global flags still are not known
        subpattern.data.push(Node {
            op: IN,
            av: Av::Set(set),
        })?;
    }
    Ok(())
}

/// `*`, `+`, `?` or `{`: repeat the previous item.
#[inline(never)]
fn parse_repeat<'a>(
    source: &mut Tokenizer,
    alloc: Alloc<'a>,
    subpattern: &mut SubPattern<'a>,
    this: Tok,
) -> R<()> {
    let here = source.tell();
    let (min, max): (u32, u32);
    if this.is('?') {
        (min, max) = (0, 1);
    } else if this.is('*') {
        (min, max) = (0, MAXREPEAT);
    } else if this.is('+') {
        (min, max) = (1, MAXREPEAT);
    } else {
        // '{'
        if source.next.is_some_and(|t| t.is('}')) {
            subpattern.data.push(Node::int(LITERAL, this.a))?;
            return Ok(());
        }
        let lo_start = source.tell();
        while source.next.is_some_and(|t| t.b.is_none() && is_digit(t.a)) {
            source.get()?;
        }
        let lo_end = source.tell();
        let (hi_start, hi_end);
        if source.match_(',')? {
            hi_start = source.tell();
            while source.next.is_some_and(|t| t.b.is_none() && is_digit(t.a)) {
                source.get()?;
            }
            hi_end = source.tell();
        } else {
            (hi_start, hi_end) = (lo_start, lo_end);
        }
        if !source.match_('}')? {
            subpattern.data.push(Node::int(LITERAL, this.a))?;
            source.seek(here)?;
            return Ok(());
        }
        let mut mn: u32 = 0;
        let mut mx: u32 = MAXREPEAT;
        if lo_end > lo_start {
            let v = parse_decimal(&source.s[lo_start..lo_end]);
            if v >= MAXREPEAT as u128 {
                return Err(overflow_repeat(source));
            }
            mn = v as u32;
        }
        if hi_end > hi_start {
            let v = parse_decimal(&source.s[hi_start..hi_end]);
            if v >= MAXREPEAT as u128 {
                return Err(overflow_repeat(source));
            }
            mx = v as u32;
            if mx < mn {
                return Err(source.error(Template::MinRepeatGreaterThanMax, source.tell() - here));
            }
        }
        (min, max) = (mn, mx);
    }
    // figure out which item to repeat
    let last_op = subpattern.data.last().map(|n| n.op);
    let Some(last_op) = last_op else {
        return Err(source.error(Template::NothingToRepeat, source.tell() - here + this.len()));
    };
    if last_op == AT {
        return Err(source.error(Template::NothingToRepeat, source.tell() - here + this.len()));
    }
    if is_repeat_code(last_op) {
        return Err(source.error(Template::MultipleRepeat, source.tell() - here + this.len()));
    }
    let last = subpattern.data.pop().unwrap();
    let item = match last {
        Node {
            op: SUBPATTERN,
            av:
                Av::Group {
                    group: None,
                    add: 0,
                    del: 0,
                    p,
                },
        } => p,
        other => {
            let mut one = SubPattern::new(alloc);
            one.data.push(other)?;
            one
        }
    };
    let op = if source.match_('?')? {
        MIN_REPEAT // Non-Greedy Match
    } else if source.match_('+')? {
        POSSESSIVE_REPEAT // Possessive Match (Always Greedy)
    } else {
        MAX_REPEAT // Greedy Match
    };
    subpattern.data.push(Node {
        op,
        av: Av::Repeat { min, max, item },
    })?;
    Ok(())
}

/// Everything between `(` and the group's body: the `(?...` options, up to the point where `_parse` recurses.
#[inline(never)]
fn group_head<'a>(
    source: &mut Tokenizer,
    state: &mut State<'a>,
    subpattern: &mut SubPattern<'a>,
    first: bool,
    start: usize,
) -> R<Head> {
    let mut capture = true;
    let mut atomic = false;
    let mut name: Option<(u32, u32)> = None;
    let mut add_flags = 0u32;
    let mut del_flags = 0u32;
    if source.match_('?')? {
        // options
        let c_start = source.tell();
        let Some(ch) = source.get()? else {
            return Err(source.error(Template::UnexpectedEndOfPattern, 0));
        };
        let c_end = source.tell();
        if ch.is('P') {
            // python extensions
            if source.match_('<')? {
                // named group: skip forward to end of name
                let span = source.getuntil(
                    '>',
                    Template::MissingGroupName,
                    Template::MissingGtUnterminatedName,
                )?;
                source.checkgroupname(span, 1)?;
                name = Some(span);
            } else if source.match_('=')? {
                // named backreference
                let span = source.getuntil(
                    ')',
                    Template::MissingGroupName,
                    Template::MissingParenUnterminatedName,
                )?;
                source.checkgroupname(span, 1)?;
                let nlen = (span.1 - span.0) as usize;
                let Some(gid) =
                    state.group_by_name(source.s, &source.s[span.0 as usize..span.1 as usize])
                else {
                    return Err(source
                        .error(Template::UnknownGroupName, nlen + 1)
                        .arg(Arg::Span(span.0, span.1)));
                };
                if !state.checkgroup(gid) {
                    return Err(source.error(Template::CannotReferToOpenGroup, nlen + 1));
                }
                state.checklookbehindgroup(gid, source)?;
                subpattern.data.push(Node::int(GROUPREF, gid))?;
                return Ok(Head::Done);
            } else {
                let d_start = source.tell();
                let Some(ch) = source.get()? else {
                    return Err(source.error(Template::UnexpectedEndOfPattern, 0));
                };
                let d_end = source.tell();
                return Err(source
                    .error(Template::UnknownExtensionP, ch.len() + 2)
                    .arg(Arg::Span(d_start as u32, d_end as u32)));
            }
        } else if ch.is(':') {
            // non-capturing group
            capture = false;
        } else if ch.is('#') {
            // comment
            loop {
                if source.next.is_none() {
                    return Err(source.error(
                        Template::MissingParenUnterminatedComment,
                        source.tell() - start,
                    ));
                }
                if source.get()?.is_some_and(|t| t.is(')')) {
                    break;
                }
            }
            return Ok(Head::Done);
        } else if ch.in_str("=!<") {
            // lookahead assertions
            let mut dir = 1;
            let mut ch = ch;
            let mut outermost = false;
            if ch.is('<') {
                let e_start = source.tell();
                let Some(c2) = source.get()? else {
                    return Err(source.error(Template::UnexpectedEndOfPattern, 0));
                };
                let e_end = source.tell();
                if !c2.in_str("=!") {
                    return Err(source
                        .error(Template::UnknownExtensionLt, c2.len() + 2)
                        .arg(Arg::Span(e_start as u32, e_end as u32)));
                }
                ch = c2;
                dir = -1; // lookbehind
                if state.lookbehindgroups.is_none() {
                    outermost = true;
                    state.lookbehindgroups = Some(state.groups());
                }
            }
            return Ok(Head::Assert {
                dir,
                positive: ch.is('='),
                outermost,
            });
        } else if ch.is('(') {
            return cond_head(source, state);
        } else if ch.is('>') {
            // non-capturing, atomic group
            capture = false;
            atomic = true;
        } else if (ch.b.is_none() && inline_flag(ch.a).is_some()) || ch.is('-') {
            // flags
            match parse_flags(source, state, ch)? {
                None => {
                    // global flags
                    if !first || !subpattern.is_empty() {
                        return Err(
                            source.error(Template::GlobalFlagsNotAtStart, source.tell() - start)
                        );
                    }
                    return Ok(Head::GlobalFlags);
                }
                Some((a, d)) => {
                    add_flags = a;
                    del_flags = d;
                    capture = false;
                }
            }
        } else {
            return Err(source
                .error(Template::UnknownExtension, ch.len() + 1)
                .arg(Arg::Span(c_start as u32, c_end as u32)));
        }
    }

    // parse group contents
    let group = if capture {
        match state.opengroup(source.s, name) {
            Ok(g) => Some(g),
            Err(e) => {
                // `raise source.error(err.msg, len(name) + 1)` (CPython: `len(None)` is its own TypeError for
                // an unnamed group; the port uses offset 1 there)
                let nlen = name.map_or(0, |(s, e)| (e - s) as usize);
                let mut e2 = source.error(e.template, nlen + 1);
                e2.args = e.args;
                e2.nargs = e.nargs;
                return Err(e2);
            }
        }
    } else {
        None
    };
    Ok(Head::Group {
        group,
        atomic,
        add: add_flags,
        del: del_flags,
    })
}

/// `(?(`: the conditional backreference's group, up to its `)`.
fn cond_head(source: &mut Tokenizer, state: &mut State) -> R<Head> {
    let span = source.getuntil(
        ')',
        Template::MissingGroupName,
        Template::MissingParenUnterminatedName,
    )?;
    let condname = &source.s[span.0 as usize..span.1 as usize];
    let nlen = condname.len();
    let condgroup: u32;
    if !is_decimal_ascii(condname) {
        source.checkgroupname(span, 1)?;
        let Some(g) = state.group_by_name(source.s, condname) else {
            return Err(source
                .error(Template::UnknownGroupName, nlen + 1)
                .arg(Arg::Span(span.0, span.1)));
        };
        condgroup = g;
    } else {
        let v = parse_decimal(condname);
        if v == 0 {
            return Err(source.error(Template::BadGroupNumber, nlen + 1));
        }
        if v >= MAXGROUPS as u128 {
            return Err(source
                .error(Template::InvalidGroupReference, nlen + 1)
                .arg(Arg::Decimal(span.0, span.1)));
        }
        condgroup = v as u32;
        if !state
            .grouprefpos
            .as_slice()
            .iter()
            .any(|(g, _)| *g == condgroup)
        {
            state
                .grouprefpos
                .push((condgroup, (source.tell() - nlen - 1) as i64))?;
        }
    }
    state.checklookbehindgroup(condgroup, source)?;
    Ok(Head::Cond { group: condgroup })
}

/// The group's closing `)`.
#[inline(never)]
fn close_paren(source: &mut Tokenizer, start: usize) -> R<()> {
    if !source.match_(')')? {
        return Err(source.error(
            Template::MissingParenUnterminatedSubpattern,
            source.tell() - start,
        ));
    }
    Ok(())
}

#[inline(never)]
fn push_assert<'a>(
    subpattern: &mut SubPattern<'a>,
    dir: i32,
    positive: bool,
    p: SubPattern<'a>,
) -> R<()> {
    if positive {
        subpattern.data.push(Node {
            op: ASSERT,
            av: Av::Assert { dir, p },
        })?;
    } else if !p.is_empty() {
        subpattern.data.push(Node {
            op: ASSERT_NOT,
            av: Av::Assert { dir, p },
        })?;
    } else {
        subpattern.data.push(Node {
            op: FAILURE,
            av: Av::Empty,
        })?;
    }
    Ok(())
}

/// The conditional's node, pushed as soon as `yes` is parsed, so `yes` does not stay in the recursive frame while `no` is
/// parsed. Nothing reads the node before the group closes; a later error drops it with `subpattern`.
#[inline(never)]
fn push_cond<'a>(subpattern: &mut SubPattern<'a>, group: u32, yes: SubPattern<'a>) -> R<()> {
    subpattern.data.push(Node {
        op: GROUPREF_EXISTS,
        av: Av::Cond {
            group,
            yes,
            no: None,
        },
    })?;
    Ok(())
}

#[inline(never)]
fn set_cond_no<'a>(subpattern: &mut SubPattern<'a>, item: SubPattern<'a>) {
    if let Some(Node {
        av: Av::Cond { no, .. },
        ..
    }) = subpattern.data.as_mut_slice().last_mut()
    {
        *no = Some(item);
    }
}

#[inline(never)]
fn push_group<'a>(
    subpattern: &mut SubPattern<'a>,
    group: Option<u32>,
    atomic: bool,
    add: u32,
    del: u32,
    p: SubPattern<'a>,
) -> R<()> {
    if atomic {
        subpattern.data.push(Node {
            op: ATOMIC_GROUP,
            av: Av::Sub(p),
        })?;
    } else {
        subpattern.data.push(Node {
            op: SUBPATTERN,
            av: Av::Group { group, add, del, p },
        })?;
    }
    Ok(())
}

/// The tail of `_parse`: unpack non-capturing groups.
#[inline(never)]
fn unpack_groups(subpattern: &mut SubPattern<'_>) -> R<()> {
    let mut i = subpattern.len();
    while i > 0 {
        i -= 1;
        let unpack = matches!(
            &subpattern.data[i],
            Node {
                op: SUBPATTERN,
                av: Av::Group {
                    group: None,
                    add: 0,
                    del: 0,
                    ..
                }
            }
        );
        if unpack {
            let n = subpattern.data.remove(i);
            let Av::Group { p, .. } = n.av else {
                unreachable!()
            };
            let mut p = p;
            let mut k = p.len();
            while k > 0 {
                k -= 1;
                let m = p.data.pop().unwrap();
                subpattern.data.insert(i, m)?;
            }
        }
    }
    Ok(())
}

/// `code1 = code1[1][0]`: a category node inside a class.
fn take_first_member(node: Node<'_>) -> Node<'_> {
    match node.av {
        Av::Set(mut s) if !s.is_empty() => s.remove(0),
        av => Node { op: node.op, av },
    }
}

fn overflow_repeat(source: &Tokenizer) -> SreError {
    // CONTROL C-39 (validation 3.1): the repeat-bound overflow raised as a PatternError (`source.error`) instead
    // of OverflowError.
    #[cfg(feature = "fault-c39-overflow-as-error")]
    {
        source.error(Template::RepetitionNumberTooLarge, 0)
    }
    #[cfg(not(feature = "fault-c39-overflow-as-error"))]
    {
        let _ = source;
        SreError::new(ErrKind::OverflowError, Template::RepetitionNumberTooLarge)
    }
}

/// `_parse_flags(source, state, char)`: `None` = global flags were applied to `state.flags`.
fn parse_flags(source: &mut Tokenizer, state: &mut State, ch: Tok) -> R<Option<(u32, u32)>> {
    let mut add_flags = 0u32;
    let mut del_flags = 0u32;
    let mut ch = ch;
    let flag_of = |t: Tok| {
        if t.b.is_none() {
            inline_flag(t.a)
        } else {
            None
        }
    };
    let is_alpha = |t: Tok| t.b.is_none() && ucd::is_alpha(t.a);
    if !ch.is('-') {
        loop {
            let flag = flag_of(ch).unwrap_or(0);
            if ch.is('L') {
                return Err(source.error(Template::BadInlineFlagsLWithStr, 0));
            }
            add_flags |= flag;
            if flag & TYPE_FLAGS != 0 && add_flags & TYPE_FLAGS != flag {
                return Err(source.error(Template::BadInlineFlagsIncompatible, 0));
            }
            let Some(c) = source.get()? else {
                return Err(source.error(Template::MissingDashColonOrParen, 0));
            };
            ch = c;
            if ch.in_str(")-:") {
                break;
            }
            if flag_of(ch).is_none() {
                let t = if is_alpha(ch) {
                    Template::UnknownFlag
                } else {
                    Template::MissingDashColonOrParen
                };
                return Err(source.error(t, ch.len()));
            }
        }
    }
    if ch.is(')') {
        state.flags |= add_flags;
        return Ok(None);
    }
    if add_flags & GLOBAL_FLAGS != 0 {
        return Err(source.error(Template::CannotTurnOnGlobalFlag, 1));
    }
    if ch.is('-') {
        let Some(c) = source.get()? else {
            return Err(source.error(Template::MissingFlag, 0));
        };
        ch = c;
        if flag_of(ch).is_none() {
            let t = if is_alpha(ch) {
                Template::UnknownFlag
            } else {
                Template::MissingFlag
            };
            return Err(source.error(t, ch.len()));
        }
        loop {
            let flag = flag_of(ch).unwrap_or(0);
            if flag & TYPE_FLAGS != 0 {
                return Err(source.error(Template::CannotTurnOffTypeFlags, 0));
            }
            del_flags |= flag;
            let Some(c) = source.get()? else {
                return Err(source.error(Template::MissingColon, 0));
            };
            ch = c;
            if ch.is(':') {
                break;
            }
            if flag_of(ch).is_none() {
                let t = if is_alpha(ch) {
                    Template::UnknownFlag
                } else {
                    Template::MissingColon
                };
                return Err(source.error(t, ch.len()));
            }
        }
    }
    debug_assert!(ch.is(':'));
    if del_flags & GLOBAL_FLAGS != 0 {
        return Err(source.error(Template::CannotTurnOffGlobalFlag, 1));
    }
    if add_flags & del_flags != 0 {
        return Err(source.error(Template::FlagTurnedOnAndOff, 1));
    }
    Ok(Some((add_flags, del_flags)))
}

/// `fix_flags(src, flags)` for a `str` pattern.
pub fn fix_flags(flags: u32) -> R<u32> {
    if flags & SRE_FLAG_LOCALE != 0 {
        return Err(SreError::new(
            ErrKind::ValueError,
            Template::LocaleWithStrPattern,
        ));
    }
    if flags & SRE_FLAG_ASCII == 0 {
        Ok(flags | SRE_FLAG_UNICODE)
    } else if flags & SRE_FLAG_UNICODE != 0 {
        Err(SreError::new(
            ErrKind::ValueError,
            Template::AsciiAndUnicodeIncompatible,
        ))
    } else {
        Ok(flags)
    }
}

/// The result of `parse`: the tree and its state (CPython's `p.state`).
pub struct Parsed<'a> {
    pub p: SubPattern<'a>,
    pub state: State<'a>,
}

/// `parse(str, flags)`: the `re.DEBUG` dump is the caller's (`SubPattern::dump`), not performed here.
pub fn parse<'a>(alloc: Alloc<'a>, pattern: &[u32], flags: u32) -> R<Parsed<'a>> {
    parse_presetting_groups(alloc, pattern, flags, 0)
}

/// `parse` with `preset` already-closed groups on the state's counter (validation V-E1's MAXGROUPS boundary: "driven
/// through a test entry that presets the counter, not by building a 10^9-group pattern"). `preset = 0` is `parse`.
pub fn parse_presetting_groups<'a>(
    alloc: Alloc<'a>,
    pattern: &[u32],
    flags: u32,
    preset: u32,
) -> R<Parsed<'a>> {
    let mut source = Tokenizer::new(pattern)?;
    let mut state = State::new(alloc)?;
    state.preset = preset;
    state.flags = flags;
    let p = parse_sub(&mut source, &mut state, flags & SRE_FLAG_VERBOSE != 0, 0, 0)?;
    state.flags = fix_flags(state.flags)?;
    if source.next.is_some() {
        // assert source.next == ")"
        return Err(source.error(Template::UnbalancedParenthesis, 0));
    }
    for &(g, pos) in state.grouprefpos.as_slice() {
        if g >= state.groups() {
            return Err(
                SreError::new(ErrKind::PatternError, Template::InvalidGroupReference)
                    .arg(Arg::Int(g as u64))
                    .at(pattern, pos),
            );
        }
    }
    Ok(Parsed { p, state })
}

// ------------------------------------------------------------------------------------------------ templates

/// One item of `parse_template`'s result: a literal chunk (possibly empty) or a group index.
pub enum TemplateItem<'a> {
    Literal(SreVec<'a, u32>),
    Group(u32),
}

/// `parse_template(source, pattern)`: `groups` = `pattern.groups`, `groupindex` = (name, index) pairs.
pub fn parse_template<'a>(
    alloc: Alloc<'a>,
    template: &[u32],
    groups: u32,
    groupindex: &[(&[u32], u32)],
) -> R<SreVec<'a, TemplateItem<'a>>> {
    let mut s = Tokenizer::new(template)?;
    let mut result: SreVec<'a, TemplateItem<'a>> = SreVec::new(alloc);
    let mut literal: SreVec<'a, u32> = SreVec::new(alloc);
    fn addliteral<'a>(
        alloc: Alloc<'a>,
        result: &mut SreVec<'a, TemplateItem<'a>>,
        literal: &mut SreVec<'a, u32>,
    ) -> R<()> {
        let chunk = core::mem::replace(literal, SreVec::new(alloc));
        result.push(TemplateItem::Literal(chunk))?;
        Ok(())
    }
    let addgroup = |s: &Tokenizer,
                    result: &mut SreVec<'a, TemplateItem<'a>>,
                    literal: &mut SreVec<'a, u32>,
                    index: u128,
                    pos: usize,
                    digits: (u32, u32)|
     -> R<()> {
        if index > groups as u128 {
            return Err(s
                .error(Template::InvalidGroupReference, pos)
                .arg(Arg::Decimal(digits.0, digits.1)));
        }
        addliteral(alloc, result, literal)?;
        result.push(TemplateItem::Group(index as u32))?;
        Ok(())
    };
    loop {
        let this_start = s.tell();
        let Some(this) = s.get()? else {
            break; // end of replacement string
        };
        if this.is_escape() {
            // group
            let c = this.b.unwrap_or(0);
            if c == 'g' as u32 {
                if !s.match_('<')? {
                    return Err(s.error(Template::MissingLt, 0));
                }
                let span = s.getuntil(
                    '>',
                    Template::MissingGroupName,
                    Template::MissingGtUnterminatedName,
                )?;
                let name = &s.s[span.0 as usize..span.1 as usize];
                let nlen = name.len();
                let index: u128;
                if !is_decimal_ascii(name) {
                    s.checkgroupname(span, 1)?;
                    let Some(&(_, i)) = groupindex.iter().find(|(n, _)| *n == name) else {
                        return Err(
                            SreError::new(ErrKind::IndexError, Template::UnknownGroupName)
                                .arg(Arg::Span(span.0, span.1)),
                        );
                    };
                    index = i as u128;
                } else {
                    index = parse_decimal(name);
                    if index >= MAXGROUPS as u128 {
                        return Err(s
                            .error(Template::InvalidGroupReference, nlen + 1)
                            .arg(Arg::Decimal(span.0, span.1)));
                    }
                }
                addgroup(&s, &mut result, &mut literal, index, nlen + 1, span)?;
            } else if c == '0' as u32 {
                if s.next.is_some_and(|t| t.b.is_none() && is_octdigit(t.a)) {
                    s.get()?;
                    if s.next.is_some_and(|t| t.b.is_none() && is_octdigit(t.a)) {
                        s.get()?;
                    }
                }
                let end = s.tell();
                let v = parse_radix(&s.s[this_start + 1..end], 8);
                literal.push((v & 0xff) as u32)?;
            } else if is_digit(c) {
                let mut isoctal = false;
                if s.next.is_some_and(|t| t.b.is_none() && is_digit(t.a)) {
                    s.get()?;
                    let d2 = s.s[this_start + 2];
                    if is_octdigit(c)
                        && is_octdigit(d2)
                        && s.next.is_some_and(|t| t.b.is_none() && is_octdigit(t.a))
                    {
                        s.get()?;
                        isoctal = true;
                        let end = s.tell();
                        let v = parse_radix(&s.s[this_start + 1..end], 8);
                        if v > 0o377 {
                            return Err(s
                                .error(Template::OctalEscapeOutOfRange, end - this_start)
                                .arg(Arg::Span(this_start as u32, end as u32)));
                        }
                        literal.push(v as u32)?;
                    }
                }
                if !isoctal {
                    let end = s.tell();
                    let v = parse_decimal(&s.s[this_start + 1..end]);
                    addgroup(
                        &s,
                        &mut result,
                        &mut literal,
                        v,
                        end - this_start - 1,
                        ((this_start + 1) as u32, end as u32),
                    )?;
                }
            } else if let Some(v) = simple_escape(c) {
                literal.push(v)?;
            } else if is_ascii_letter(c) {
                let end = s.tell();
                return Err(s
                    .error(Template::BadEscape, end - this_start)
                    .arg(Arg::Span(this_start as u32, end as u32)));
            } else {
                literal.push(this.a)?;
                literal.push(c)?;
            }
        } else {
            literal.push(this.a)?;
        }
    }
    addliteral(alloc, &mut result, &mut literal)?;
    Ok(result)
}
