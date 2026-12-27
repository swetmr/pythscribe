//! The ops layer: the part of `Modules/_sre/sre.c` that is semantics, not object glue (requirements 4.2.4). Pure
//! functions of their inputs (4.0 O-2): nothing here outlives a call.
//!
//! * [`Scan`] = `state_init` + `state_reset`, with [`Scan::scan_step`], THE ONE scan step (`scanner_match` /
//!   `scanner_search`'s body), used by the engine's own loops and, one call per step, by the host's;
//! * the span programs of `findall` / `split` / `sub`: tagged `i32` words the consumer materialises (it never decides
//!   which spans appear);
//! * template expansion, `escape`, and the regs construction of `pattern_new_match`.
use crate::alloc::{Alloc, SreVec};
use crate::error::{Arg, ErrKind, SreError, Template};
use crate::matcher::{sre_match, sre_search, Ch, MatchError, SreState};

type R<T> = Result<T, SreError>;

/// `InRec.mode` of `sre_step`.
pub const MODE_MATCH: u32 = 0;
pub const MODE_SEARCH: u32 = 1;
pub const MODE_FULLMATCH: u32 = 2;

// the span program's tags (requirements 4.3 "a span program (tagged i32 sequence)")
/// `SPAN s e`: `subject[s:e]`.
pub const P_SPAN: i32 = 1;
/// `NONE`: Python's `None` (`split`, a non-participating group).
pub const P_NONE: i32 = 2;
/// `LIT off len`: `len` code points at word `off` of the template program.
pub const P_LIT: i32 = 3;
/// `TUPLE n`: the next `n` items are one tuple (`findall` with >= 2 groups).
pub const P_TUPLE: i32 = 4;

// the template program's tags
/// `T_LIT len cp...`.
pub const T_LIT: u32 = 0;
/// `T_GROUP g`.
pub const T_GROUP: u32 = 1;

pub fn refused(t: Template, pos: i64) -> SreError {
    let mut e = SreError::new(ErrKind::NotImplementedError, t);
    e.pos = Some(pos);
    e
}

fn match_error(e: MatchError, pos: i32) -> SreError {
    match e {
        MatchError::Illegal => refused(Template::InternalIllegalOpcode, pos as i64),
        MatchError::State => refused(Template::InternalIllegalState, pos as i64),
        MatchError::Memory => SreError::new(ErrKind::MemoryError, Template::MemoryExhausted),
    }
}

/// `state_init`'s boundary adjustment.
fn clamp(v: i32, len: usize) -> i32 {
    (v as i64).clamp(0, len as i64) as i32
}

/// One scan over one subject (`SRE_STATE` plus the code it runs).
pub struct Scan<'a, 's, 'c, C: Ch> {
    pub st: SreState<'a, 's, C>,
    pub code: &'c [u32],
    pub groups: usize,
    pos: i32,
}

impl<'a, 's, 'c, C: Ch> Scan<'a, 's, 'c, C> {
    /// `state_init`: `pos` / `endpos` clamped to the subject, `beginning` staying at its start.
    pub fn new(
        alloc: Alloc<'a>,
        subject: &'s [C],
        code: &'c [u32],
        groups: usize,
        pos: i32,
        endpos: i32,
    ) -> R<Self> {
        let (start, end) = (clamp(pos, subject.len()), clamp(endpos, subject.len()));
        Ok(Scan {
            st: SreState::new(alloc, subject, groups, start, end)?,
            code,
            groups,
            pos: start,
        })
    }

    pub fn pos(&self) -> i32 {
        self.pos
    }

    fn run(&mut self, mode: u32) -> R<bool> {
        let at = self.st.ptr;
        let r = match mode {
            MODE_SEARCH => sre_search(&mut self.st, self.code),
            MODE_FULLMATCH => {
                self.st.match_all = true;
                sre_match(&mut self.st, self.code, 0, true)
            }
            _ if cfg!(feature = "fault-c10-match-as-search") => sre_search(&mut self.st, self.code),
            _ => sre_match(&mut self.st, self.code, 0, true),
        };
        r.map_err(|e| match_error(e, at))
    }

    /// `pattern.match` / `fullmatch` / `search` from `pos`: one attempt from the state `state_init` left.
    pub fn once(&mut self, mode: u32) -> R<bool> {
        self.st.ptr = self.st.start;
        self.run(mode)
    }

    /// THE ONE scan step (requirements 4.3): `state_reset`, `ptr = start`, the attempt under `must_advance`, and the
    /// state out `(ptr_end, ptr_end == match_start)`, or `None` (sre's `state->start = NULL`, the host's `exhausted`).
    /// Guard (E): the state strictly increases in the lexicographic order of `(start, must_advance)`; a violation is
    /// the refusal `internal: scan did not advance`, so a hang is never the failure mode.
    pub fn scan_step(
        &mut self,
        start: i32,
        must_advance: bool,
        mode: u32,
    ) -> R<Option<(i32, bool)>> {
        self.st.reset();
        self.st.start = start;
        self.st.ptr = start;
        self.st.must_advance = must_advance;
        if !self.run(mode)? {
            return Ok(None);
        }
        let (mut end, mut ma) = (self.st.ptr, self.st.ptr == self.st.start);
        if cfg!(feature = "fault-c34-no-must-advance") {
            ma = false;
        }
        if cfg!(feature = "fault-c6-advance-one") && ma {
            // C-6's planted wrong method: after an empty match, advance one code point (the r1 shim model)
            end += 1;
            ma = false;
        }
        if !(end > start || (end == start && ma && !must_advance)) {
            return Err(refused(Template::InternalNoProgress, start as i64));
        }
        Ok(Some((end, ma)))
    }

    /// `state_getslice`'s group lookup: `None` for a non-participating group (a mark above `lastmark`, even when a
    /// stale value is still in the array, or `NULL`).
    fn group_span(&self, g: usize) -> R<Option<(i32, i32)>> {
        let index = (g as i64 - 1) * 2;
        if index >= self.st.lastmark as i64 {
            return Ok(None);
        }
        let (i, j) = (
            self.st.mark[index as usize],
            self.st.mark[index as usize + 1],
        );
        if i < 0 || j < 0 {
            return Ok(None);
        }
        if i > j {
            return Err(refused(Template::InternalWrongSpan, i as i64));
        }
        Ok(Some((i, j)))
    }

    /// The regs of `pattern_new_match`: `2 * (groups + 1)` words, `-1` for a non-participating group.
    pub fn write_regs(&self, out: &mut SreVec<'_, i32>) -> R<()> {
        out.reserve(2 * (self.groups + 1))?;
        out.push(self.st.start)?;
        out.push(self.st.ptr)?;
        for g in 1..=self.groups {
            let (a, b) = self.group_span(g)?.unwrap_or((-1, -1));
            out.push(a)?;
            out.push(b)?;
        }
        Ok(())
    }

    fn start_scan(&self) -> (i32, bool) {
        (self.st.start, false)
    }

    /// `pattern_findall`, as a span program: returns the number of items.
    pub fn findall(&mut self, out: &mut SreVec<'_, i32>) -> R<i32> {
        let (mut start, mut ma) = self.start_scan();
        let mut n = 0;
        while start <= self.st.end {
            let Some(next) = self.scan_step(start, ma, MODE_SEARCH)? else {
                break;
            };
            // don't bother to build a match object
            match self.groups {
                0 => {
                    for w in [P_SPAN, self.st.start, self.st.ptr] {
                        out.push(w)?;
                    }
                }
                1 => self.push_group(1, true, out)?,
                g => {
                    out.push(P_TUPLE)?;
                    out.push(g as i32)?;
                    for i in 1..=g {
                        self.push_group(i, true, out)?;
                    }
                }
            }
            n += 1;
            (start, ma) = next;
        }
        Ok(n)
    }

    /// One group as an item; `empty`: a non-participating group is `''` (`findall`), else `None` (`split`).
    fn push_group(&self, g: usize, empty: bool, out: &mut SreVec<'_, i32>) -> R<()> {
        match self.group_span(g)? {
            Some((i, j)) => {
                for w in [P_SPAN, i, j] {
                    out.push(w)?;
                }
            }
            None if empty => {
                for w in [P_SPAN, 0, 0] {
                    out.push(w)?;
                }
            }
            None => out.push(P_NONE)?,
        }
        Ok(())
    }

    /// `pattern_split` (`while (!maxsplit || n < maxsplit)` over the unclamped `Py_ssize_t`): returns the item count.
    pub fn split(&mut self, maxsplit: i64, out: &mut SreVec<'_, i32>) -> R<i32> {
        let (mut start, mut ma) = self.start_scan();
        let (mut n, mut items) = (0i64, 0);
        let mut last = start;
        while maxsplit == 0 || n < maxsplit {
            let Some(next) = self.scan_step(start, ma, MODE_SEARCH)? else {
                break;
            };
            // get segment before this match
            for w in [P_SPAN, last, self.st.start] {
                out.push(w)?;
            }
            items += 1;
            // add groups (if any)
            if !cfg!(feature = "fault-c7-split-drops-groups") {
                for g in 1..=self.groups {
                    self.push_group(g, false, out)?;
                    items += 1;
                }
            }
            n += 1;
            (start, ma) = next;
            last = start;
        }
        // get segment following last match (even if empty)
        for w in [P_SPAN, last, self.st.end] {
            out.push(w)?;
        }
        Ok(items + 1)
    }

    /// `expand_template` of the current match into span-program items.
    fn expand(&self, tpl: &[u32], out: &mut SreVec<'_, i32>) -> R<()> {
        let mut i = 0;
        while i < tpl.len() {
            let tag = tpl[i];
            i += 1;
            if tag == T_LIT {
                let n = tpl[i] as usize;
                i += 1;
                if n != 0 {
                    for w in [P_LIT, i as i32, n as i32] {
                        out.push(w)?;
                    }
                }
                i += n;
            } else {
                let g = tpl[i] as usize;
                i += 1;
                if g > self.groups {
                    return Err(SreError::new(ErrKind::IndexError, Template::NoSuchGroup));
                }
                let span = if g == 0 {
                    Some((self.st.start, self.st.ptr))
                } else {
                    self.group_span(g)?
                };
                if let Some((a, b)) = span {
                    for w in [P_SPAN, a, b] {
                        out.push(w)?;
                    }
                }
            }
        }
        Ok(())
    }

    /// `pattern_subx` with a compiled template (`while (!count || n < count)` over the unclamped `Py_ssize_t`): the
    /// segments and the expansions as a span program; returns the number of substitutions.
    pub fn sub(&mut self, tpl: &[u32], count: i64, out: &mut SreVec<'_, i32>) -> R<i64> {
        let (mut start, mut ma) = self.start_scan();
        let (mut n, mut i) = (0i64, 0i32);
        while count == 0 || n < count {
            let Some(next) = self.scan_step(start, ma, MODE_SEARCH)? else {
                break;
            };
            let (b, e) = (self.st.start, self.st.ptr);
            if i < b {
                // get segment before this match
                for w in [P_SPAN, i, b] {
                    out.push(w)?;
                }
            }
            self.expand(tpl, out)?;
            i = e;
            n += 1;
            (start, ma) = next;
        }
        // get segment following last match
        if i < self.st.end {
            for w in [P_SPAN, i, self.st.end] {
                out.push(w)?;
            }
        }
        Ok(n)
    }
}

/// `re.escape`: the `_special_chars_map` of `Lib/re/__init__.py`.
pub fn escape(s: &[u32], out: &mut SreVec<'_, i32>) -> R<()> {
    const SPECIAL: &[u8] = b"()[]{}?*+-|^$\\.&~# \t\n\r\x0b\x0c";
    out.reserve(s.len())?;
    for &c in s {
        if c < 128 && SPECIAL.contains(&(c as u8)) {
            out.push(0x5C)?;
        }
        out.push(c as i32)?;
    }
    Ok(())
}

/// The digest of the `Pattern` identity (requirements 4.2.4): FNV-1a over the code words.
pub fn code_digest(code: &[u32]) -> u32 {
    let mut h = 0x811C_9DC5u32;
    for &w in code {
        for b in w.to_le_bytes() {
            h = (h ^ b as u32).wrapping_mul(0x0100_0193);
        }
    }
    h
}

/// An argument for a harness or a host that wants `Arg`s as words.
pub fn arg_words(a: &Arg) -> [i32; 3] {
    match *a {
        Arg::Span(s, e) => [0, s as i32, e as i32],
        Arg::Decimal(s, e) => [1, s as i32, e as i32],
        Arg::Int(v) => [2, v as u32 as i32, (v >> 32) as u32 as i32],
    }
}
