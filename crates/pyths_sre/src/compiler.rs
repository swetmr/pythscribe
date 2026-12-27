//! Port of `Lib/re/_compiler.py` (CPython 3.14.7; requirements 4.2.2): the code array, word for word
//! (`_code`), with `_optimize_charset`'s every decision (the 256 / 65536 charmap, runs, CHARSET, BIGCHARSET chunking,
//! the IGNORECASE opcode choice), `_compile_info`'s prefix / charset info block, and `dis` for `re.DEBUG`.
//!
//! Function map: `_combine_flags` -> `combine_flags`, `_compile` -> `compile_sub`, `_compile_charset` ->
//! `compile_charset`, `_optimize_charset` -> `optimize_charset`, `_mk_bitmap` -> `mk_bitmap`, `_bytes_to_codes` (inline),
//! `_simple` -> `simple`, `_generate_overlap_table` -> `overlap_table`, `_get_iscased` -> `Case::of`,
//! `_get_literal_prefix` -> `literal_prefix`, `_get_charset_prefix` -> `charset_prefix`, `_compile_info` ->
//! `compile_info`, `_code` -> `code`, `dis`, `compile`. The LOCALE arms are kept (unreachable from a `str` pattern).
use crate::alloc::{Alloc, MemoryError, SreVec};
use crate::constants::*;
use crate::error::{ErrKind, SreError, Template};
use crate::parser::{Av, Node, Parsed, State, SubPattern};
use crate::text::{w, Bin, Hex, Text};
use crate::ucd;

type R<T> = Result<T, SreError>;
type Mr = Result<(), MemoryError>;

/// `_get_iscased(flags)` / the `iscased` / `tolower` / `fixes` triple of `_compile`.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Case {
    Off,
    Ascii,
    Unicode,
}

impl Case {
    /// `_compile`'s triple: IGNORECASE and not LOCALE; UNICODE -> the Unicode functions + the casefix table.
    fn of(flags: u32) -> Case {
        if flags & SRE_FLAG_IGNORECASE != 0 && flags & SRE_FLAG_LOCALE == 0 {
            if flags & SRE_FLAG_UNICODE != 0 {
                Case::Unicode
            } else {
                Case::Ascii
            }
        } else {
            Case::Off
        }
    }
    /// `_get_iscased(flags)`: `None` without IGNORECASE; else unicode or ascii (LOCALE -> ascii).
    fn iscased_of(flags: u32) -> Case {
        if flags & SRE_FLAG_IGNORECASE == 0 {
            Case::Off
        } else if flags & SRE_FLAG_UNICODE != 0 {
            Case::Unicode
        } else {
            Case::Ascii
        }
    }
    fn iscased(self, c: u32) -> bool {
        match self {
            Case::Off => false,
            Case::Ascii => ucd::ascii_is_cased(c),
            Case::Unicode => ucd::is_cased(c),
        }
    }
    fn tolower(self, c: u32) -> u32 {
        match self {
            Case::Off => c,
            Case::Ascii => ucd::ascii_lower(c),
            Case::Unicode => ucd::lower_first(c),
        }
    }
    /// `fixes` is truthy only for the Unicode triple.
    fn has_fixes(self) -> bool {
        self == Case::Unicode
    }
    fn fixes(self, c: u32) -> R<ucd::Fixes> {
        match self {
            Case::Unicode => ucd::casefix(c),
            _ => Ok(ucd::Fixes::default()),
        }
    }
}

fn combine_flags(flags: u32, add_flags: u32, del_flags: u32) -> u32 {
    let mut flags = flags;
    if add_flags & TYPE_FLAGS != 0 {
        flags &= !TYPE_FLAGS;
    }
    (flags | add_flags) & !del_flags
}

fn depth_check(depth: u32) -> R<()> {
    if depth > SRE_MAX_DEPTH || !crate::alloc::stack_ok() {
        return Err(SreError::new(
            ErrKind::RecursionError,
            Template::MaximumRecursionDepth,
        ));
    }
    Ok(())
}

/// A flat copy of a charset member (`Int` / `Range` / `None` / `Words` only; the parser never puts a sub-pattern in
/// a set).
fn flat_clone<'a>(n: &Node<'a>) -> R<Node<'a>> {
    Ok(Node {
        op: n.op,
        av: match &n.av {
            Av::None => Av::None,
            Av::Int(v) => Av::Int(*v),
            Av::Range(a, b) => Av::Range(*a, *b),
            Av::Words(w) => {
                let mut c = SreVec::new(w.alloc());
                c.extend_from_slice(w.as_slice())?;
                Av::Words(c)
            }
            _ => Av::None,
        },
    })
}

fn is_charset_all(cs: &[Node]) -> bool {
    cs.len() == 1 && cs[0].op == NEGATE
}

/// `_compile(code, pattern, flags)`.
fn compile_sub<'a>(
    code: &mut SreVec<'a, u32>,
    pattern: &SubPattern<'a>,
    flags: u32,
    state: &State<'a>,
    depth: u32,
) -> R<()> {
    depth_check(depth)?;
    let case = Case::of(flags);
    for n in pattern.data.as_slice() {
        let op = n.op;
        match (&op, &n.av) {
            (&LITERAL, Av::Int(av)) | (&NOT_LITERAL, Av::Int(av)) => {
                let av = *av;
                if flags & SRE_FLAG_IGNORECASE == 0 {
                    code.push(op)?;
                    code.push(av)?;
                } else if flags & SRE_FLAG_LOCALE != 0 {
                    code.push(op_locale_ignore(op))?;
                    code.push(av)?;
                } else if !case.iscased(av) {
                    code.push(op)?;
                    code.push(av)?;
                } else {
                    let lo = case.tolower(av);
                    if !case.has_fixes() {
                        // ascii
                        code.push(op_ignore(op))?;
                        code.push(lo)?;
                    } else {
                        let fixes = case.fixes(lo)?;
                        if fixes.is_empty() {
                            code.push(op_unicode_ignore(op))?;
                            code.push(lo)?;
                        } else {
                            // C-3's planted wrong method: the r1 rule, the fixes tested on the raw character
                            code.push(if cfg!(feature = "fault-c3-literal-rule") {
                                IN
                            } else {
                                IN_UNI_IGNORE
                            })?;
                            let skip = code.len();
                            code.push(0)?;
                            if op == NOT_LITERAL {
                                code.push(NEGATE)?;
                            }
                            code.push(LITERAL)?;
                            code.push(lo)?;
                            for &k in fixes.as_slice() {
                                code.push(LITERAL)?;
                                code.push(k)?;
                            }
                            code.push(FAILURE)?;
                            code[skip] = (code.len() - skip) as u32;
                        }
                    }
                }
            }
            (&IN, Av::Set(av)) => {
                let (charset, hascased) =
                    optimize_charset(code.alloc(), av.as_slice(), case, case != Case::Off)?;
                if charset.is_empty() {
                    code.push(FAILURE)?;
                } else if is_charset_all(&charset) {
                    code.push(ANY_ALL)?;
                } else {
                    if flags & SRE_FLAG_IGNORECASE != 0 && flags & SRE_FLAG_LOCALE != 0 {
                        code.push(IN_LOC_IGNORE)?;
                    } else if !hascased {
                        code.push(IN)?;
                    } else if !case.has_fixes() {
                        code.push(IN_IGNORE)?;
                    } else {
                        code.push(IN_UNI_IGNORE)?;
                    }
                    let skip = code.len();
                    code.push(0)?;
                    compile_charset(&charset, flags, code)?;
                    code[skip] = (code.len() - skip) as u32;
                }
            }
            (&ANY, _) => {
                if flags & SRE_FLAG_DOTALL != 0 {
                    code.push(ANY_ALL)?;
                } else {
                    code.push(ANY)?;
                }
            }
            (_, Av::Repeat { min, max, item })
                if op == MIN_REPEAT || op == MAX_REPEAT || op == POSSESSIVE_REPEAT =>
            {
                // _REPEATING_CODES[op] = (REPEAT-form, UNTIL-form, ONE-form)
                let (rep, until, one) = match op {
                    MIN_REPEAT => (REPEAT, MIN_UNTIL, MIN_REPEAT_ONE),
                    MAX_REPEAT => (REPEAT, MAX_UNTIL, REPEAT_ONE),
                    _ => (POSSESSIVE_REPEAT, SUCCESS, POSSESSIVE_REPEAT_ONE),
                };
                if simple(item) {
                    code.push(one)?;
                    let skip = code.len();
                    code.push(0)?;
                    code.push(*min)?;
                    code.push(*max)?;
                    compile_sub(code, item, flags, state, depth + 1)?;
                    code.push(SUCCESS)?;
                    code[skip] = (code.len() - skip) as u32;
                } else {
                    code.push(rep)?;
                    let skip = code.len();
                    code.push(0)?;
                    code.push(*min)?;
                    code.push(*max)?;
                    compile_sub(code, item, flags, state, depth + 1)?;
                    code[skip] = (code.len() - skip) as u32;
                    code.push(until)?;
                }
            }
            (&SUBPATTERN, Av::Group { group, add, del, p }) => {
                if let Some(g) = group {
                    code.push(MARK)?;
                    code.push((g - 1) * 2)?;
                }
                compile_sub(code, p, combine_flags(flags, *add, *del), state, depth + 1)?;
                if let Some(g) = group {
                    code.push(MARK)?;
                    code.push((g - 1) * 2 + 1)?;
                }
            }
            (&ATOMIC_GROUP, Av::Sub(p)) => {
                code.push(ATOMIC_GROUP)?;
                let skip = code.len();
                code.push(0)?;
                compile_sub(code, p, flags, state, depth + 1)?;
                code.push(SUCCESS)?;
                code[skip] = (code.len() - skip) as u32;
            }
            (&SUCCESS, _) | (&FAILURE, _) => {
                code.push(op)?;
            }
            (_, Av::Assert { dir, p }) if op == ASSERT || op == ASSERT_NOT => {
                code.push(op)?;
                let skip = code.len();
                code.push(0)?;
                if *dir >= 0 {
                    code.push(0)?; // look ahead
                } else {
                    let (lo, hi) = p.getwidth(state);
                    if lo > MAXCODE as u128 {
                        return Err(SreError::new(
                            ErrKind::PatternError,
                            Template::LooksTooMuchBehind,
                        ));
                    }
                    if lo != hi {
                        return Err(SreError::new(
                            ErrKind::PatternError,
                            Template::LookBehindFixedWidth,
                        ));
                    }
                    code.push(lo as u32)?; // look behind
                }
                compile_sub(code, p, flags, state, depth + 1)?;
                code.push(SUCCESS)?;
                code[skip] = (code.len() - skip) as u32;
            }
            (&AT, Av::Int(av)) => {
                code.push(AT)?;
                let mut av = *av;
                if flags & SRE_FLAG_MULTILINE != 0 {
                    av = at_multiline(av);
                }
                if flags & SRE_FLAG_LOCALE != 0 {
                    av = at_locale(av);
                } else if flags & SRE_FLAG_UNICODE != 0 {
                    av = at_unicode(av);
                }
                code.push(av)?;
            }
            (&BRANCH, Av::Branch(items)) => {
                code.push(BRANCH)?;
                let mut tail: SreVec<'a, usize> = SreVec::new(code.alloc());
                for it in items.as_slice() {
                    let skip = code.len();
                    code.push(0)?;
                    compile_sub(code, it, flags, state, depth + 1)?;
                    code.push(JUMP)?;
                    tail.push(code.len())?;
                    code.push(0)?;
                    code[skip] = (code.len() - skip) as u32;
                }
                code.push(FAILURE)?; // end of branch
                for &t in tail.as_slice() {
                    code[t] = (code.len() - t) as u32;
                }
            }
            (&CATEGORY, Av::Int(av)) => {
                code.push(CATEGORY)?;
                let mut av = *av;
                if flags & SRE_FLAG_LOCALE != 0 {
                    av = ch_locale(av);
                } else if flags & SRE_FLAG_UNICODE != 0 {
                    av = ch_unicode(av);
                }
                code.push(av)?;
            }
            (&GROUPREF, Av::Int(av)) => {
                if flags & SRE_FLAG_IGNORECASE == 0 {
                    code.push(GROUPREF)?;
                } else if flags & SRE_FLAG_LOCALE != 0 {
                    code.push(GROUPREF_LOC_IGNORE)?;
                } else if !case.has_fixes() {
                    code.push(GROUPREF_IGNORE)?;
                } else {
                    code.push(GROUPREF_UNI_IGNORE)?;
                }
                code.push(av - 1)?;
            }
            (&GROUPREF_EXISTS, Av::Cond { group, yes, no }) => {
                code.push(GROUPREF_EXISTS)?;
                code.push(group - 1)?;
                let skipyes = code.len();
                code.push(0)?;
                compile_sub(code, yes, flags, state, depth + 1)?;
                if let Some(no) = no.as_ref().filter(|p| !p.is_empty()) {
                    code.push(JUMP)?;
                    let skipno = code.len();
                    code.push(0)?;
                    code[skipyes] = (code.len() - skipyes + 1) as u32;
                    compile_sub(code, no, flags, state, depth + 1)?;
                    code[skipno] = (code.len() - skipno) as u32;
                } else {
                    code[skipyes] = (code.len() - skipyes + 1) as u32;
                }
            }
            _ => {
                // `raise PatternError(f"internal: unsupported operand type {op!r}")` -- unreachable from the parser
                return Err(SreError::new(
                    ErrKind::PatternError,
                    Template::UnbalancedParenthesis,
                ));
            }
        }
    }
    Ok(())
}

/// `_compile_charset(charset, flags, code)`.
fn compile_charset<'a>(charset: &[Node<'a>], flags: u32, code: &mut SreVec<'a, u32>) -> R<()> {
    for n in charset {
        code.push(n.op)?;
        match (&n.op, &n.av) {
            (&NEGATE, _) => {}
            (&LITERAL, Av::Int(v)) => code.push(*v)?,
            (_, Av::Range(a, b)) if n.op == RANGE || n.op == RANGE_UNI_IGNORE => {
                code.push(*a)?;
                code.push(*b)?;
            }
            (_, Av::Words(w)) if n.op == CHARSET || n.op == BIGCHARSET => {
                code.extend_from_slice(w.as_slice())?;
            }
            (&CATEGORY, Av::Int(v)) => {
                let mut av = *v;
                if flags & SRE_FLAG_LOCALE != 0 {
                    av = ch_locale(av);
                } else if flags & SRE_FLAG_UNICODE != 0 {
                    av = ch_unicode(av);
                }
                code.push(av)?;
            }
            _ => {
                // `raise PatternError(f"internal: unsupported set operator {op!r}")`
                return Err(SreError::new(
                    ErrKind::PatternError,
                    Template::UnbalancedParenthesis,
                ));
            }
        }
    }
    code.push(FAILURE)?;
    Ok(())
}

enum IndexError {
    /// CPython's `charmap[i]` out of range
    OutOfRange,
    /// the casefix adapter's refusal (TO-11)
    Refused(SreError),
}

impl From<SreError> for IndexError {
    fn from(e: SreError) -> Self {
        IndexError::Refused(e)
    }
}

/// One attempt of `_optimize_charset`'s `try:` body for a LITERAL / RANGE member; `Err(IndexError)` is CPython's
/// `charmap[i]` out of range (the caller extends the map to 65536 once, then takes the non-BMP path).
fn fill_charmap(
    op: u32,
    av_lit: &mut u32,
    range: (u32, u32),
    charmap: &mut [u8],
    case: Case,
    fixup: bool,
    hascased: &mut bool,
) -> Result<(), IndexError> {
    let n = charmap.len() as u32;
    let set = |charmap: &mut [u8], i: u32| -> Result<(), IndexError> {
        if i < n {
            charmap[i as usize] = 1;
            Ok(())
        } else {
            Err(IndexError::OutOfRange)
        }
    };
    if op == LITERAL {
        if fixup {
            // IGNORECASE and not LOCALE
            *av_lit = case.tolower(*av_lit);
            set(charmap, *av_lit)?;
            if case.has_fixes() {
                for &k in case.fixes(*av_lit)?.as_slice() {
                    set(charmap, k)?;
                }
            }
            if !*hascased && case.iscased(*av_lit) {
                *hascased = true;
            }
        } else {
            set(charmap, *av_lit)?;
        }
    } else {
        // RANGE
        let (lo, hi) = range;
        if fixup {
            if case.has_fixes() {
                for i in lo..=hi {
                    let i = case.tolower(i);
                    set(charmap, i)?;
                    for &k in case.fixes(i)?.as_slice() {
                        set(charmap, k)?;
                    }
                }
            } else {
                for i in lo..=hi {
                    set(charmap, case.tolower(i))?;
                }
            }
            if !*hascased {
                *hascased = (lo..=hi).any(|i| case.iscased(i));
            }
        } else {
            for i in lo..=hi {
                set(charmap, i)?;
            }
        }
    }
    Ok(())
}

/// `_optimize_charset(charset, iscased, fixup, fixes)`: `(out, hascased)`.
fn optimize_charset<'a>(
    alloc: Alloc<'a>,
    charset: &[Node<'a>],
    case: Case,
    fixup: bool,
) -> R<(SreVec<'a, Node<'a>>, bool)> {
    let mut out: SreVec<'a, Node<'a>> = SreVec::new(alloc);
    let mut tail: SreVec<'a, Node<'a>> = SreVec::new(alloc);
    let mut charmap: SreVec<'a, u8> = SreVec::filled(alloc, 0u8, 256)?;
    let mut hascased = false;
    for n in charset {
        let mut op = n.op;
        let (mut av_lit, range) = match &n.av {
            Av::Int(v) => (*v, (0, 0)),
            Av::Range(a, b) => (0, (*a, *b)),
            _ => (0, (0, 0)),
        };
        loop {
            if op == LITERAL || op == RANGE {
                // CONTROL C-4 (validation 3.1): BMP ranges under IGNORECASE compiled as RANGE_UNI_IGNORE without the
                // charmap fixup over the range members (the r1 range rule).
                #[cfg(feature = "fault-c4-range-uni-ignore")]
                if op == RANGE && fixup && case.has_fixes() {
                    hascased = true;
                    tail.push(Node {
                        op: RANGE_UNI_IGNORE,
                        av: Av::Range(range.0, range.1),
                    })?;
                    break;
                }
                match fill_charmap(
                    op,
                    &mut av_lit,
                    range,
                    &mut charmap,
                    case,
                    fixup,
                    &mut hascased,
                ) {
                    Ok(()) => break,
                    Err(IndexError::Refused(e)) => return Err(e),
                    Err(IndexError::OutOfRange) => {
                        if charmap.len() == 256 {
                            // character set contains non-UCS1 character codes
                            let mut big: SreVec<'a, u8> = SreVec::filled(alloc, 0u8, 65536)?;
                            big.as_mut_slice()[..256].copy_from_slice(charmap.as_slice());
                            charmap = big;
                            continue;
                        }
                        // Character set contains non-BMP character codes. For range, all BMP characters in the
                        // range are already proceeded.
                        if fixup {
                            // IGNORECASE and not LOCALE
                            if op == RANGE {
                                if case.has_fixes() {
                                    // not ASCII
                                    op = RANGE_UNI_IGNORE;
                                }
                                hascased = true;
                            } else {
                                // assert op is LITERAL
                                if !hascased && case.iscased(av_lit) {
                                    hascased = true;
                                }
                            }
                        }
                        tail.push(Node {
                            op,
                            av: if op == LITERAL {
                                Av::Int(av_lit)
                            } else {
                                Av::Range(range.0, range.1)
                            },
                        })?;
                        break;
                    }
                }
            } else if op == NEGATE {
                out.push(Node { op, av: Av::None })?;
                break;
            } else if op == CATEGORY
                && !tail.is_empty()
                && tail.as_slice().iter().any(|t| {
                    t.op == CATEGORY && matches!(t.av, Av::Int(x) if x == ch_negate(av_lit))
                })
            {
                // Optimize [\s\S] etc.
                let mut res: SreVec<'a, Node<'a>> = SreVec::new(alloc);
                if out.is_empty() {
                    res.push(Node {
                        op: NEGATE,
                        av: Av::None,
                    })?;
                }
                return Ok((res, false));
            } else {
                tail.push(flat_clone(n)?)?;
                break;
            }
        }
    }

    // compress character map
    let cm = charmap.as_slice();
    let mut runs: [(usize, usize); 2] = [(0, 0); 2];
    let mut nruns = 0usize;
    let mut runs_ok = true;
    let mut q = 0usize;
    loop {
        let Some(p) = cm[q..].iter().position(|&b| b == 1).map(|k| k + q) else {
            break;
        };
        if nruns >= 2 {
            runs_ok = false;
            break;
        }
        match cm[p..].iter().position(|&b| b == 0).map(|k| k + p) {
            None => {
                runs[nruns] = (p, cm.len());
                nruns += 1;
                break;
            }
            Some(qq) => {
                runs[nruns] = (p, qq);
                nruns += 1;
                q = qq;
            }
        }
    }
    if runs_ok {
        // use literal/range
        for &(p, qq) in &runs[..nruns] {
            if qq - p == 1 {
                out.push(Node::int(LITERAL, p as u32))?;
            } else {
                out.push(Node {
                    op: RANGE,
                    av: Av::Range(p as u32, (qq - 1) as u32),
                })?;
            }
        }
        while !tail.is_empty() {
            out.push(tail.remove(0))?;
        }
        // if the case was changed or new representation is more compact
        if hascased || out.len() < charset.len() {
            return Ok((out, hascased));
        }
        // else original character set is good enough
        let mut orig: SreVec<'a, Node<'a>> = SreVec::new(alloc);
        for n in charset {
            orig.push(flat_clone(n)?)?;
        }
        return Ok((orig, hascased));
    }

    // use bitmap
    if cm.len() == 256 {
        let data = mk_bitmap(alloc, cm)?;
        out.push(Node {
            op: CHARSET,
            av: Av::Words(data),
        })?;
        while !tail.is_empty() {
            out.push(tail.remove(0))?;
        }
        return Ok((out, hascased));
    }

    // To represent a big charset, first a bitmap of all characters in the set is constructed. Then, this bitmap is
    // sliced into chunks of 256 characters, duplicate chunks are eliminated, and each chunk is given a number. In
    // the compiled expression, the charset is represented by a 32-bit word sequence, consisting of one word for
    // the number of different chunks, a sequence of 256 bytes (64 words) of chunk numbers indexed by their original
    // chunk position, and a sequence of 256-bit chunks (8 words each).
    let mut mapping = [0u8; 256];
    let mut blocks: SreVec<'a, usize> = SreVec::new(alloc); // start offsets of the distinct chunks, in order
    let mut data: SreVec<'a, u8> = SreVec::new(alloc);
    for i in 0..256usize {
        let chunk = &cm[i * 256..(i + 1) * 256];
        let found = blocks
            .as_slice()
            .iter()
            .position(|&b| &cm[b..b + 256] == chunk);
        match found {
            Some(b) => mapping[i] = b as u8,
            None => {
                mapping[i] = blocks.len() as u8;
                blocks.push(i * 256)?;
                data.extend_from_slice(chunk)?;
            }
        }
    }
    let bits = mk_bitmap(alloc, data.as_slice())?;
    let mut words: SreVec<'a, u32> = SreVec::with_capacity(alloc, 1 + 64 + bits.len())?;
    words.push(blocks.len() as u32)?;
    // _bytes_to_codes(mapping): the 256 block indices as 64 little-endian u32 words
    for w in mapping.chunks(4) {
        words.push(u32::from_le_bytes([w[0], w[1], w[2], w[3]]))?;
    }
    words.extend_from_slice(bits.as_slice())?;
    out.push(Node {
        op: BIGCHARSET,
        av: Av::Words(words),
    })?;
    while !tail.is_empty() {
        out.push(tail.remove(0))?;
    }
    Ok((out, hascased))
}

/// `_mk_bitmap(bits)`: word k has bit j set iff `bits[32k + j] != 0`.
fn mk_bitmap<'a>(alloc: Alloc<'a>, bits: &[u8]) -> R<SreVec<'a, u32>> {
    let mut out = SreVec::with_capacity(alloc, bits.len() / 32)?;
    for chunk in bits.chunks(32) {
        let mut w = 0u32;
        for (j, &b) in chunk.iter().enumerate() {
            if b != 0 {
                w |= 1 << j;
            }
        }
        out.push(w)?;
    }
    Ok(out)
}

/// `_simple(p)`.
fn simple(p: &SubPattern<'_>) -> bool {
    if p.len() != 1 {
        return false;
    }
    let n = &p.data[0];
    if n.op == SUBPATTERN {
        if let Av::Group { group, p, .. } = &n.av {
            return group.is_none() && simple(p);
        }
        return false;
    }
    matches!(n.op, ANY | RANGE | IN | LITERAL | NOT_LITERAL | CATEGORY)
}

/// `_generate_overlap_table(prefix)`.
fn overlap_table<'a>(alloc: Alloc<'a>, prefix: &[u32]) -> R<SreVec<'a, u32>> {
    let mut table = SreVec::filled(alloc, 0u32, prefix.len())?;
    for i in 1..prefix.len() {
        let mut idx = table[i - 1] as usize;
        loop {
            if prefix[i] == prefix[idx] {
                table[i] = idx as u32 + 1;
                break;
            }
            if idx == 0 {
                table[i] = 0;
                break;
            }
            idx = table[idx - 1] as usize;
        }
    }
    Ok(table)
}

/// `_get_literal_prefix(pattern, flags)` -> `(prefix, prefix_skip, got_all)`.
fn literal_prefix<'a>(
    alloc: Alloc<'a>,
    pattern: &SubPattern<'a>,
    flags: u32,
    depth: u32,
) -> R<(SreVec<'a, u32>, Option<usize>, bool)> {
    depth_check(depth)?;
    let mut prefix: SreVec<'a, u32> = SreVec::new(alloc);
    let mut prefix_skip: Option<usize> = None;
    let iscased = Case::iscased_of(flags);
    for n in pattern.data.as_slice() {
        match (&n.op, &n.av) {
            (&LITERAL, Av::Int(av)) => {
                if iscased != Case::Off && iscased.iscased(*av) {
                    return Ok((prefix, prefix_skip, false));
                }
                prefix.push(*av)?;
            }
            (&SUBPATTERN, Av::Group { group, add, del, p }) => {
                let flags1 = combine_flags(flags, *add, *del);
                if flags1 & SRE_FLAG_IGNORECASE != 0 && flags1 & SRE_FLAG_LOCALE != 0 {
                    return Ok((prefix, prefix_skip, false));
                }
                let (prefix1, prefix_skip1, got_all) = literal_prefix(alloc, p, flags1, depth + 1)?;
                if prefix_skip.is_none() {
                    if group.is_some() {
                        prefix_skip = Some(prefix.len());
                    } else if let Some(s1) = prefix_skip1 {
                        prefix_skip = Some(prefix.len() + s1);
                    }
                }
                prefix.extend_from_slice(prefix1.as_slice())?;
                if !got_all {
                    return Ok((prefix, prefix_skip, false));
                }
            }
            _ => return Ok((prefix, prefix_skip, false)),
        }
    }
    Ok((prefix, prefix_skip, true))
}

/// `_get_charset_prefix(pattern, flags)`.
fn charset_prefix<'a>(
    alloc: Alloc<'a>,
    pattern: &SubPattern<'a>,
    flags: u32,
) -> R<Option<SreVec<'a, Node<'a>>>> {
    let mut pattern = pattern;
    let mut flags = flags;
    let n = loop {
        let Some(n) = pattern.data.first() else {
            return Ok(None);
        };
        if n.op != SUBPATTERN {
            break n;
        }
        let Av::Group { add, del, p, .. } = &n.av else {
            return Ok(None);
        };
        pattern = p;
        flags = combine_flags(flags, *add, *del);
        if flags & SRE_FLAG_IGNORECASE != 0 && flags & SRE_FLAG_LOCALE != 0 {
            return Ok(None);
        }
    };
    let iscased = Case::iscased_of(flags);
    let cased = |c: u32| iscased != Case::Off && iscased.iscased(c);
    match (&n.op, &n.av) {
        (&LITERAL, Av::Int(av)) => {
            if cased(*av) {
                return Ok(None);
            }
            let mut cs = SreVec::new(alloc);
            cs.push(Node::int(LITERAL, *av))?;
            Ok(Some(cs))
        }
        (&BRANCH, Av::Branch(items)) => {
            let mut cs = SreVec::new(alloc);
            for p in items.as_slice() {
                let Some(m) = p.data.first() else {
                    return Ok(None);
                };
                match (&m.op, &m.av) {
                    (&LITERAL, Av::Int(av)) if !cased(*av) => cs.push(Node::int(LITERAL, *av))?,
                    _ => return Ok(None),
                }
            }
            Ok(Some(cs))
        }
        (&IN, Av::Set(members)) => {
            if iscased != Case::Off {
                for m in members.as_slice() {
                    match (&m.op, &m.av) {
                        (&LITERAL, Av::Int(av)) => {
                            if iscased.iscased(*av) {
                                return Ok(None);
                            }
                        }
                        (&RANGE, Av::Range(a, b)) => {
                            if *b > 0xffff {
                                return Ok(None);
                            }
                            if (*a..=*b).any(|c| iscased.iscased(c)) {
                                return Ok(None);
                            }
                        }
                        _ => {}
                    }
                }
            }
            let mut cs = SreVec::new(alloc);
            for m in members.as_slice() {
                cs.push(flat_clone(m)?)?;
            }
            Ok(Some(cs))
        }
        _ => Ok(None),
    }
}

/// `_compile_info(code, pattern, flags)`.
fn compile_info<'a>(
    code: &mut SreVec<'a, u32>,
    pattern: &SubPattern<'a>,
    flags: u32,
    state: &State<'a>,
) -> R<()> {
    let alloc = code.alloc();
    let (lo, mut hi) = pattern.getwidth(state);
    if hi > MAXCODE as u128 {
        hi = MAXCODE as u128;
    }
    if lo == 0 {
        code.extend_from_slice(&[INFO, 4, 0, 0, hi as u32])?;
        return Ok(());
    }
    // look for a literal prefix
    let mut prefix: SreVec<'a, u32> = SreVec::new(alloc);
    let mut prefix_skip: Option<usize> = Some(0);
    let mut got_all = false;
    let mut charset: Option<SreVec<'a, Node<'a>>> = None; // not used
    if !(flags & SRE_FLAG_IGNORECASE != 0 && flags & SRE_FLAG_LOCALE != 0) {
        // look for literal prefix
        let (p, s, g) = literal_prefix(alloc, pattern, flags, 0)?;
        prefix = p;
        prefix_skip = s;
        got_all = g;
        // if no prefix, look for charset prefix
        if prefix.is_empty() {
            if let Some(cs) = charset_prefix(alloc, pattern, flags)? {
                if !cs.is_empty() {
                    let (cs2, hascased) = optimize_charset(alloc, cs.as_slice(), Case::Off, false)?;
                    debug_assert!(!hascased);
                    if is_charset_all(&cs2) {
                        charset = None;
                    } else {
                        charset = Some(cs2);
                    }
                }
            }
        }
    }
    // add an info block
    code.push(INFO)?;
    let skip = code.len();
    code.push(0)?;
    // literal flag
    let mut mask = 0u32;
    let has_charset = charset.as_ref().is_some_and(|c| !c.is_empty());
    if !prefix.is_empty() {
        mask = SRE_INFO_PREFIX;
        if prefix_skip.is_none() && got_all {
            mask |= SRE_INFO_LITERAL;
        }
    } else if has_charset {
        mask |= SRE_INFO_CHARSET;
    }
    code.push(mask)?;
    // pattern length
    if lo < MAXCODE as u128 {
        code.push(lo as u32)?;
    } else {
        code.push(MAXCODE as u32)?;
        prefix.truncate(MAXCODE as usize);
    }
    code.push(hi as u32)?;
    // add literal prefix
    if !prefix.is_empty() {
        code.push(prefix.len() as u32)?; // length
        let ps = prefix_skip.unwrap_or(prefix.len());
        code.push(ps as u32)?; // skip
        code.extend_from_slice(prefix.as_slice())?;
        // generate overlap table
        let table = overlap_table(alloc, prefix.as_slice())?;
        code.extend_from_slice(table.as_slice())?;
    } else if has_charset {
        compile_charset(charset.as_ref().unwrap().as_slice(), flags, code)?;
    }
    code[skip] = (code.len() - skip) as u32;
    Ok(())
}

/// `_code(p, flags)`: the code array, word for word.
pub fn code<'a>(alloc: Alloc<'a>, parsed: &Parsed<'a>, flags: u32) -> R<SreVec<'a, u32>> {
    let flags = parsed.state.flags | flags;
    let mut code: SreVec<'a, u32> = SreVec::new(alloc);
    // CONTROL C-45 (validation 3.1): an infallible `Vec::push` in the code emitter (the plausible shortcut), compiled
    // only under the fault feature; V-S5 (1)'s lint and clippy name it.
    #[cfg(feature = "fault-c45-alloc")]
    {
        let mut shadow: fault_alloc::vec::Vec<u32> = fault_alloc::vec::Vec::new();
        shadow.push(INFO);
        let _ = shadow.len();
    }
    // compile info block
    compile_info(&mut code, &parsed.p, flags, &parsed.state)?;
    // compile the pattern
    compile_sub(&mut code, &parsed.p, flags, &parsed.state, 0)?;
    code.push(SUCCESS)?;
    Ok(code)
}

/// `_compiler.compile(p, flags)` minus the `_sre.compile` object: the code, the final flags, `groups` and
/// `groupindex` (name spans into the pattern -> group).
pub struct Compiled<'a> {
    pub code: SreVec<'a, u32>,
    pub flags: u32,
    pub groups: u32,
    pub groupindex: SreVec<'a, (u32, u32, u32)>,
}

pub fn compile<'a>(alloc: Alloc<'a>, pattern: &[u32], flags: u32) -> R<Compiled<'a>> {
    compile_presetting_groups(alloc, pattern, flags, 0)
}

/// `compile` over `parser::parse_presetting_groups` (the V-E1 MAXGROUPS boundary entry).
pub fn compile_presetting_groups<'a>(
    alloc: Alloc<'a>,
    pattern: &[u32],
    flags: u32,
    preset: u32,
) -> R<Compiled<'a>> {
    let parsed = crate::parser::parse_presetting_groups(alloc, pattern, flags, preset)?;
    let code = code(alloc, &parsed, flags)?;
    let mut groupindex = SreVec::new(alloc);
    groupindex.extend_from_slice(parsed.state.groupdict.as_slice())?;
    Ok(Compiled {
        code,
        flags: flags | parsed.state.flags,
        groups: parsed.state.groups() - 1,
        groupindex,
    })
}

// ------------------------------------------------------------------------------------------------ dis (re.DEBUG)

/// Python's `repr()` of a one-character string.
fn repr_char(c: u32, out: &mut Text<'_>) -> Mr {
    let quote = if c == '\'' as u32 { "\"" } else { "'" };
    out.s(quote)?;
    repr_cp(c, quote, out)?;
    out.s(quote)
}

fn repr_cp(c: u32, quote: &str, out: &mut Text<'_>) -> Mr {
    if c == quote.as_bytes()[0] as u32 || c == '\\' as u32 {
        out.s("\\")?;
        out.cp(c)
    } else if c == 0x09 {
        out.s("\\t")
    } else if c == 0x0A {
        out.s("\\n")
    } else if c == 0x0D {
        out.s("\\r")
    } else if c < 0x20 || c == 0x7F {
        w!(out, "\\x", Hex(c, 2))
    } else if c < 0x7F || ucd::is_printable(c) {
        out.cp(c)
    } else if c <= 0xFF {
        w!(out, "\\x", Hex(c, 2))
    } else if c <= 0xFFFF {
        w!(out, "\\u", Hex(c, 4))
    } else {
        w!(out, "\\U", Hex(c, 8))
    }
}

/// Python's `repr()` of a string given as code points.
fn repr_str(cps: &[u32], out: &mut Text<'_>) -> Mr {
    let has_sq = cps.contains(&('\'' as u32));
    let has_dq = cps.contains(&('"' as u32));
    let quote = if has_sq && !has_dq { "\"" } else { "'" };
    out.s(quote)?;
    for &c in cps {
        repr_cp(c, quote, out)?;
    }
    out.s(quote)
}

fn hex_code(code: &[u32], out: &mut Text<'_>) -> Mr {
    out.s("[")?;
    for (i, x) in code.iter().enumerate() {
        if i != 0 {
            out.s(", ")?;
        }
        w!(out, "0x", Hex(*x, 8))?;
    }
    out.s("]")
}

struct Dis<'a, 'w> {
    code: &'a [u32],
    out: &'w mut Text<'a>,
    labels: SreVec<'a, u32>,
    level: usize,
    offset_width: usize,
}

impl<'a, 'w> Dis<'a, 'w> {
    fn label(&mut self, to: usize) -> R<()> {
        self.labels.push(to as u32)?;
        Ok(())
    }

    /// `print_(*args, to=None)`'s head: `'%*d%s ' % (offset_width, start, ':' if start in labels else '.')` plus the
    /// level indent; the caller writes the args and the newline.
    fn head(&mut self, start: usize) -> Mr {
        let mark = if self.labels.as_slice().iter().any(|&l| l as usize == start) {
            ":"
        } else {
            "."
        };
        self.out.right(start as u64, self.offset_width)?;
        w!(self.out, mark, " ")?;
        for _ in 1..self.level {
            self.out.s("  ")?;
        }
        Ok(())
    }

    /// `print_2(*args)`'s head.
    fn head2(&mut self) -> Mr {
        for _ in 0..self.offset_width + 2 * self.level {
            self.out.s(" ")?;
        }
        Ok(())
    }

    fn dis(&mut self, start: usize, end: usize, depth: u32) -> R<()> {
        depth_check(depth)?;
        self.level += 1;
        let code = self.code;
        let mut i = start;
        while i < end {
            let start = i;
            let op = code[i];
            i += 1;
            let name = opcode_name(op);
            match op {
                SUCCESS | FAILURE | ANY | ANY_ALL | MAX_UNTIL | MIN_UNTIL | NEGATE => {
                    self.head(start)?;
                    w!(self.out, name, "\n")?;
                }
                LITERAL
                | NOT_LITERAL
                | LITERAL_IGNORE
                | NOT_LITERAL_IGNORE
                | LITERAL_UNI_IGNORE
                | NOT_LITERAL_UNI_IGNORE
                | LITERAL_LOC_IGNORE
                | NOT_LITERAL_LOC_IGNORE => {
                    let arg = code[i];
                    i += 1;
                    self.head(start)?;
                    w!(self.out, name, " 0x", Hex(arg, 1), " (")?;
                    repr_char(arg, self.out)?;
                    self.out.s(")\n")?;
                }
                AT => {
                    let arg = code[i];
                    i += 1;
                    self.head(start)?;
                    w!(self.out, name, " ", &at_name(arg)[3..], "\n")?;
                }
                CATEGORY => {
                    let arg = code[i];
                    i += 1;
                    self.head(start)?;
                    w!(self.out, name, " ", &ch_name(arg)[9..], "\n")?;
                }
                IN | IN_IGNORE | IN_UNI_IGNORE | IN_LOC_IGNORE => {
                    let skip = code[i] as usize;
                    self.label(i + skip)?;
                    self.head(start)?;
                    w!(self.out, name, " ", skip, " (to ", i + skip, ")\n")?;
                    self.dis(i + 1, i + skip, depth + 1)?;
                    i += skip;
                }
                RANGE | RANGE_UNI_IGNORE => {
                    let (lo, hi) = (code[i], code[i + 1]);
                    i += 2;
                    self.head(start)?;
                    w!(self.out, name, " 0x", Hex(lo, 1), " 0x", Hex(hi, 1), " (")?;
                    repr_char(lo, self.out)?;
                    self.out.s("-")?;
                    repr_char(hi, self.out)?;
                    self.out.s(")\n")?;
                }
                CHARSET => {
                    self.head(start)?;
                    w!(self.out, name, " ")?;
                    hex_code(&code[i..i + 8], self.out)?;
                    self.out.s("\n")?;
                    i += 8;
                }
                BIGCHARSET => {
                    let arg = code[i] as usize;
                    i += 1;
                    self.head(start)?;
                    w!(self.out, name, " ", arg, " [")?;
                    let mut first = true;
                    for w in &code[i..i + 64] {
                        for b in w.to_le_bytes() {
                            if !first {
                                self.out.s(", ")?;
                            }
                            first = false;
                            self.out.put(b as u32)?;
                        }
                    }
                    self.out.s("]\n")?;
                    i += 64;
                    self.level += 1;
                    for _ in 0..arg {
                        self.head2()?;
                        hex_code(&code[i..i + 8], self.out)?;
                        self.out.s("\n")?;
                        i += 8;
                    }
                    self.level -= 1;
                }
                MARK | GROUPREF | GROUPREF_IGNORE | GROUPREF_UNI_IGNORE | GROUPREF_LOC_IGNORE => {
                    let arg = code[i];
                    i += 1;
                    self.head(start)?;
                    w!(self.out, name, " ", arg, "\n")?;
                }
                JUMP => {
                    let skip = code[i] as usize;
                    self.label(i + skip)?;
                    self.head(start)?;
                    w!(self.out, name, " ", skip, " (to ", i + skip, ")\n")?;
                    i += 1;
                }
                BRANCH => {
                    let mut skip = code[i] as usize;
                    self.label(i + skip)?;
                    self.head(start)?;
                    w!(self.out, name, " ", skip, " (to ", i + skip, ")\n")?;
                    while skip != 0 {
                        self.dis(i + 1, i + skip, depth + 1)?;
                        i += skip;
                        let start = i;
                        skip = code[i] as usize;
                        if skip != 0 {
                            self.label(i + skip)?;
                            self.head(start)?;
                            w!(self.out, "branch ", skip, " (to ", i + skip, ")\n")?;
                        } else {
                            self.head(start)?;
                            self.out.s("FAILURE\n")?;
                        }
                    }
                    i += 1;
                }
                REPEAT
                | REPEAT_ONE
                | MIN_REPEAT_ONE
                | POSSESSIVE_REPEAT
                | POSSESSIVE_REPEAT_ONE => {
                    let (skip, min, max) = (code[i] as usize, code[i + 1], code[i + 2]);
                    self.label(i + skip)?;
                    self.head(start)?;
                    w!(self.out, name, " ", skip, " ", min, " ")?;
                    if max == MAXREPEAT {
                        self.out.s("MAXREPEAT")?;
                    } else {
                        self.out.put(max)?;
                    }
                    w!(self.out, " (to ", i + skip, ")\n")?;
                    self.dis(i + 3, i + skip, depth + 1)?;
                    i += skip;
                }
                GROUPREF_EXISTS => {
                    let (arg, skip) = (code[i], code[i + 1] as usize);
                    self.label(i + skip)?;
                    self.head(start)?;
                    w!(
                        self.out,
                        name,
                        " ",
                        arg,
                        " ",
                        skip,
                        " (to ",
                        i + skip,
                        ")\n"
                    )?;
                    i += 2;
                }
                ASSERT | ASSERT_NOT => {
                    let (skip, arg) = (code[i] as usize, code[i + 1]);
                    self.label(i + skip)?;
                    self.head(start)?;
                    w!(
                        self.out,
                        name,
                        " ",
                        skip,
                        " ",
                        arg,
                        " (to ",
                        i + skip,
                        ")\n"
                    )?;
                    self.dis(i + 2, i + skip, depth + 1)?;
                    i += skip;
                }
                ATOMIC_GROUP => {
                    let skip = code[i] as usize;
                    self.label(i + skip)?;
                    self.head(start)?;
                    w!(self.out, name, " ", skip, " (to ", i + skip, ")\n")?;
                    self.dis(i + 1, i + skip, depth + 1)?;
                    i += skip;
                }
                INFO => {
                    let (skip, flags, min, max) =
                        (code[i] as usize, code[i + 1], code[i + 2], code[i + 3]);
                    self.label(i + skip)?;
                    self.head(start)?;
                    w!(self.out, name, " ", skip, " 0b", Bin(flags), " ", min, " ")?;
                    if max == MAXREPEAT {
                        self.out.s("MAXREPEAT")?;
                    } else {
                        self.out.put(max)?;
                    }
                    w!(self.out, " (to ", i + skip, ")\n")?;
                    let mut s = i + 4;
                    if flags & SRE_INFO_PREFIX != 0 {
                        let (prefix_len, prefix_skip) = (code[i + 4] as usize, code[i + 5]);
                        self.head2()?;
                        w!(self.out, "  prefix_skip ", prefix_skip, "\n")?;
                        s = i + 6;
                        let prefix = &code[s..s + prefix_len];
                        self.head2()?;
                        self.out.s("  prefix [")?;
                        for (k, x) in prefix.iter().enumerate() {
                            if k != 0 {
                                self.out.s(", ")?;
                            }
                            w!(self.out, "0x", Hex(*x, 1))?;
                        }
                        self.out.s("] (")?;
                        repr_str(prefix, self.out)?;
                        self.out.s(")\n")?;
                        s += prefix_len;
                        self.head2()?;
                        self.out.s("  overlap [")?;
                        for (k, x) in code[s..s + prefix_len].iter().enumerate() {
                            if k != 0 {
                                self.out.s(", ")?;
                            }
                            self.out.put(*x)?;
                        }
                        self.out.s("]\n")?;
                        s += prefix_len;
                    }
                    if flags & SRE_INFO_CHARSET != 0 {
                        self.level += 1;
                        self.head2()?;
                        self.out.s("in\n")?;
                        self.dis(s, i + skip, depth + 1)?;
                        self.level -= 1;
                    }
                    i += skip;
                }
                _ => {
                    // `raise ValueError(op)`
                    return Err(SreError::new(
                        ErrKind::ValueError,
                        Template::UnbalancedParenthesis,
                    ));
                }
            }
        }
        self.level -= 1;
        Ok(())
    }
}

/// `_compiler.dis(code)`, byte for byte, into `out` (the `re.DEBUG` disassembly).
pub fn dis<'a>(alloc: Alloc<'a>, code: &'a [u32], out: &mut Text<'a>) -> R<()> {
    let mut width = 1usize;
    let mut n = code.len().saturating_sub(1);
    while n >= 10 {
        width += 1;
        n /= 10;
    }
    let mut d = Dis {
        code,
        out,
        labels: SreVec::new(alloc),
        level: 0,
        offset_width: width,
    };
    d.dis(0, code.len(), 0)
}
