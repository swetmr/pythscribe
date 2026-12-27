//! Port of `Modules/_sre/sre_lib.h` (CPython 3.14.7; requirements 4.2.3): `SRE(at)`, `SRE(charset)`, `SRE(count)`,
//! `SRE(match)`, `SRE(search)`, generic over the subject's code unit exactly as `sre_lib.h` is instantiated per width:
//! one source, two monomorphisations ([`Ch`] = `u8` for an all-Latin-1 subject, `u32` otherwise).
//!
//! What differs from the C, and why it is not a semantic change:
//! * Pointers are `i32` indices into the subject: `beginning` is index 0, `NULL` is `-1` (never `0`, a valid position).
//! * The context stack is one `i32` [`SreVec`] (`data_stack`): a frame is `CTX_WORDS` words, marks are pushed as words,
//!   and it grows fallibly (exhaustion is `MatchError::Memory`, sre's `SRE_ERROR_MEMORY`).
//! * sre's `goto`s are the [`Phase`] loop below: each `DO_JUMP` saves `(pattern, ptr)`, pushes a frame and restarts at
//!   `Entrance`; `exit:` pops the frame and resumes at the jump's continuation. The labels keep sre's names.
//! * `SRE(count)`'s default arm (sre: a recursive `SRE(match)` over one unit item) is [`count_unit`], so the matcher has
//!   NO native recursion (requirements 4.2): the compiler only emits `REPEAT_ONE` over a unit item (`_simple`), and
//!   the only units `count` does not handle itself are `IN_IGNORE`, `IN_UNI_IGNORE`, `IN_LOC_IGNORE` and `CATEGORY`.
//!   Any other item is `SRE_ERROR_ILLEGAL`: loud, never a value.
//! * `sigcount`, tracing and the repeat pool's used list (leak protection) have no counterpart: a call owns its arena.
use crate::alloc::{Alloc, MemoryError, SreVec};
use crate::constants::*;
use crate::ucd;

/// A subject code unit (`SRE_CHAR`).
pub trait Ch: Copy {
    fn u(self) -> u32;
}
impl Ch for u8 {
    #[inline(always)]
    fn u(self) -> u32 {
        self as u32
    }
}
impl Ch for u32 {
    #[inline(always)]
    fn u(self) -> u32 {
        self
    }
}

/// The matcher's error returns (`SRE_ERROR_*`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MatchError {
    /// `SRE_ERROR_ILLEGAL`: an opcode the matcher does not execute (an engine invariant, never a value).
    Illegal,
    /// `SRE_ERROR_STATE`: `MAX_UNTIL` / `MIN_UNTIL` with no repeat context.
    State,
    /// `SRE_ERROR_MEMORY`.
    Memory,
}

impl From<MemoryError> for MatchError {
    fn from(_: MemoryError) -> Self {
        MatchError::Memory
    }
}

type M<T> = Result<T, MatchError>;

// `SRE_IS_*` of `sre.c`
#[inline]
fn is_digit(c: u32) -> bool {
    (0x30..=0x39).contains(&c)
}
#[inline]
fn is_space(c: u32) -> bool {
    // Py_ISSPACE: \t \n \v \f \r and ' '
    c == 0x20 || (0x09..=0x0D).contains(&c)
}
#[inline]
fn is_linebreak(c: u32) -> bool {
    c == 0x0A
}
#[inline]
fn is_alnum(c: u32) -> bool {
    is_digit(c) || (0x41..=0x5A).contains(&c) || (0x61..=0x7A).contains(&c)
}
#[inline]
fn is_word(c: u32) -> bool {
    c <= 0x7A && (is_alnum(c) || c == 0x5F)
}
#[inline]
fn lower_ascii(c: u32) -> u32 {
    if (0x41..=0x5A).contains(&c) {
        c + 32
    } else {
        c
    }
}
// `SRE_LOC_*`: unreachable from a `str` pattern; the C locale (the port has no setlocale), kept for the full opcode set
#[inline]
fn loc_is_word(c: u32) -> bool {
    c < 256 && (is_alnum(c) || c == 0x5F)
}
#[inline]
fn lower_locale(c: u32) -> u32 {
    lower_ascii(c)
}
#[inline]
fn upper_locale(c: u32) -> u32 {
    if (0x61..=0x7A).contains(&c) {
        c - 32
    } else {
        c
    }
}
#[inline]
fn char_loc_ignore(pattern: u32, ch: u32) -> bool {
    ch == pattern || lower_locale(ch) == pattern || upper_locale(ch) == pattern
}
#[inline]
fn uni_is_digit(c: u32) -> bool {
    if cfg!(feature = "fault-c1-digit-ascii") {
        return is_digit(c);
    }
    ucd::is_decimal(c)
}
#[inline]
fn uni_is_word(c: u32) -> bool {
    ucd::is_alnum(c) || c == 0x5F
}

/// `sre_category`.
fn category(cat: u32, c: u32) -> bool {
    match cat {
        CATEGORY_DIGIT => is_digit(c),
        CATEGORY_NOT_DIGIT => !is_digit(c),
        CATEGORY_SPACE => is_space(c),
        CATEGORY_NOT_SPACE => !is_space(c),
        CATEGORY_WORD => is_word(c),
        CATEGORY_NOT_WORD => !is_word(c),
        CATEGORY_LINEBREAK => is_linebreak(c),
        CATEGORY_NOT_LINEBREAK => !is_linebreak(c),
        CATEGORY_LOC_WORD => loc_is_word(c),
        CATEGORY_LOC_NOT_WORD => !loc_is_word(c),
        CATEGORY_UNI_DIGIT => uni_is_digit(c),
        CATEGORY_UNI_NOT_DIGIT => !uni_is_digit(c),
        CATEGORY_UNI_SPACE => ucd::is_space(c),
        CATEGORY_UNI_NOT_SPACE => !ucd::is_space(c),
        CATEGORY_UNI_WORD => uni_is_word(c),
        CATEGORY_UNI_NOT_WORD => !uni_is_word(c),
        CATEGORY_UNI_LINEBREAK => ucd::is_linebreak(c),
        CATEGORY_UNI_NOT_LINEBREAK => !ucd::is_linebreak(c),
        _ => false,
    }
}

/// `SRE(charset)`: is `ch` a member of the set at `set`?
fn charset(code: &[u32], mut set: usize, ch: u32) -> bool {
    let mut ok = true;
    loop {
        let op = code[set];
        set += 1;
        match op {
            FAILURE => return !ok,
            LITERAL => {
                if ch == code[set] {
                    return ok;
                }
                set += 1;
            }
            CATEGORY => {
                if category(code[set], ch) {
                    return ok;
                }
                set += 1;
            }
            CHARSET => {
                if ch < 256 && code[set + (ch / 32) as usize] & (1u32 << (ch & 31)) != 0 {
                    return ok;
                }
                set += 8;
            }
            RANGE => {
                if code[set] <= ch && ch <= code[set + 1] {
                    return ok;
                }
                set += 2;
            }
            RANGE_UNI_IGNORE => {
                // ch is already lower cased
                if code[set] <= ch && ch <= code[set + 1] {
                    return ok;
                }
                let uch = ucd::upper_first(ch);
                if code[set] <= uch && uch <= code[set + 1] {
                    return ok;
                }
                set += 2;
            }
            NEGATE => ok = !ok,
            BIGCHARSET => {
                // <BIGCHARSET> <blockcount> <256 blockindices> <blocks>
                let count = code[set] as usize;
                set += 1;
                let block: i64 = if ch < 0x10000 {
                    let b = (ch >> 8) as usize;
                    ((code[set + b / 4] >> (8 * (b & 3))) & 255) as i64
                } else {
                    -1
                };
                set += 64;
                if block >= 0
                    && code[set + ((block as usize) * 256 + (ch & 255) as usize) / 32]
                        & (1u32 << (ch & 31))
                        != 0
                {
                    return ok;
                }
                set += count * 8;
            }
            // internal error -- there's not much we can do about it here, so let's just pretend it didn't match...
            _ => return false,
        }
    }
}

/// `SRE(charset_loc_ignore)`.
fn charset_loc_ignore(code: &[u32], set: usize, ch: u32) -> bool {
    let lo = lower_locale(ch);
    if charset(code, set, lo) {
        return true;
    }
    let up = upper_locale(ch);
    up != lo && charset(code, set, up)
}

/// `SRE_REPEAT`: pool indices stand for its pointers (`-1` = `NULL`).
#[derive(Clone, Copy)]
struct Rep {
    count: i32,
    /// `pattern`, a code index (`-1` for a possessive repeat)
    pattern: i32,
    /// `prev` (also the free-list link of an unused entry)
    prev: i32,
    last_ptr: i32,
}

/// `SRE_STATE`, as far as the matcher reads it (requirements 4.0 row 14: one step's state, arena-only).
pub struct SreState<'a, 's, C: Ch> {
    /// the WHOLE subject: `beginning` is index 0, so lookbehind and `^` see before `pos`
    s: &'s [C],
    /// `end` (the clamped `endpos`)
    pub end: i32,
    pub start: i32,
    pub ptr: i32,
    pub match_all: bool,
    pub must_advance: bool,
    pub lastmark: i32,
    pub lastindex: i32,
    pub mark: SreVec<'a, i32>,
    repeat: i32,
    stack: SreVec<'a, i32>,
    reps: SreVec<'a, Rep>,
    rep_free: i32,
}

impl<'a, 's, C: Ch> SreState<'a, 's, C> {
    /// `state_init` (the matcher's part): `groups * 2` marks; the caller clamps `start` / `end`.
    pub fn new(
        alloc: Alloc<'a>,
        s: &'s [C],
        groups: usize,
        start: i32,
        end: i32,
    ) -> Result<Self, MemoryError> {
        Ok(SreState {
            s,
            end,
            start,
            ptr: start,
            match_all: false,
            must_advance: false,
            lastmark: -1,
            lastindex: -1,
            mark: SreVec::filled(alloc, -1, groups * 2)?,
            repeat: -1,
            stack: SreVec::new(alloc),
            reps: SreVec::new(alloc),
            rep_free: -1,
        })
    }

    /// `state_reset`.
    pub fn reset(&mut self) {
        self.lastmark = -1;
        self.lastindex = -1;
        self.repeat = -1;
        self.stack.set_len_down(0);
        self.reps.set_len_down(0);
        self.rep_free = -1;
    }

    #[inline(always)]
    fn at(&self, i: i32) -> u32 {
        self.s[i as usize].u()
    }

    /// `repeat_pool_malloc`.
    fn rep_alloc(&mut self) -> Result<i32, MemoryError> {
        if self.rep_free >= 0 {
            let r = self.rep_free;
            self.rep_free = self.reps[r as usize].prev;
            Ok(r)
        } else {
            let r = self.reps.len() as i32;
            self.reps.push(Rep {
                count: 0,
                pattern: 0,
                prev: -1,
                last_ptr: -1,
            })?;
            Ok(r)
        }
    }

    /// `repeat_pool_free`.
    fn rep_release(&mut self, r: i32) {
        self.reps[r as usize].prev = self.rep_free;
        self.rep_free = r;
    }

    /// `SRE(at)`.
    fn at_code(&self, ptr: i32, at: u32) -> bool {
        // the character just before / at `ptr`, when `SRE(at)` may read it (`Option`, so a boundary test is one line)
        let before = if ptr > 0 {
            Some(self.at(ptr - 1))
        } else {
            None
        };
        let here = if ptr < self.end {
            Some(self.at(ptr))
        } else {
            None
        };
        match at {
            AT_BEGINNING | AT_BEGINNING_STRING => ptr == 0,
            AT_BEGINNING_LINE => ptr == 0 || is_linebreak(self.at(ptr - 1)),
            AT_END => {
                if cfg!(feature = "fault-c2-at-end") {
                    return ptr == self.end;
                }
                (self.end - ptr == 1 && is_linebreak(self.at(ptr))) || ptr == self.end
            }
            // `ptr` can lie past `end` (pos > endpos); sre then reads `ptr[0]`, the subject or its terminating NUL
            AT_END_LINE => {
                ptr == self.end || is_linebreak(self.s.get(ptr as usize).map_or(0, |c| c.u()))
            }
            AT_END_STRING => ptr == self.end,
            AT_BOUNDARY => here.is_some_and(is_word) != before.is_some_and(is_word),
            AT_NON_BOUNDARY => here.is_some_and(is_word) == before.is_some_and(is_word),
            AT_LOC_BOUNDARY => here.is_some_and(loc_is_word) != before.is_some_and(loc_is_word),
            AT_LOC_NON_BOUNDARY => here.is_some_and(loc_is_word) == before.is_some_and(loc_is_word),
            AT_UNI_BOUNDARY => here.is_some_and(uni_is_word) != before.is_some_and(uni_is_word),
            AT_UNI_NON_BOUNDARY => here.is_some_and(uni_is_word) == before.is_some_and(uni_is_word),
            _ => false,
        }
    }

    /// `SRE(count)`: how many times the unit item at `pc` matches from `state.ptr`, at most `maxcount`.
    fn count(&mut self, code: &[u32], pc: usize, maxcount: u32) -> M<i32> {
        let base = self.ptr;
        let mut ptr = base;
        let mut end = self.end;
        // adjust end
        if (maxcount as i64) < (end as i64 - ptr as i64) && maxcount != MAXREPEAT {
            end = ptr + maxcount as i32;
        }
        match code[pc] {
            IN => {
                while ptr < end && charset(code, pc + 2, self.at(ptr)) {
                    ptr += 1;
                }
            }
            ANY => {
                while ptr < end && !is_linebreak(self.at(ptr)) {
                    ptr += 1;
                }
            }
            ANY_ALL => ptr = end,
            LITERAL => {
                let chr = code[pc + 1];
                while ptr < end && self.at(ptr) == chr {
                    ptr += 1;
                }
            }
            LITERAL_IGNORE => {
                let chr = code[pc + 1];
                while ptr < end && lower_ascii(self.at(ptr)) == chr {
                    ptr += 1;
                }
            }
            LITERAL_UNI_IGNORE => {
                let chr = code[pc + 1];
                while ptr < end && ucd::lower_first(self.at(ptr)) == chr {
                    ptr += 1;
                }
            }
            LITERAL_LOC_IGNORE => {
                let chr = code[pc + 1];
                while ptr < end && char_loc_ignore(chr, self.at(ptr)) {
                    ptr += 1;
                }
            }
            NOT_LITERAL => {
                let chr = code[pc + 1];
                while ptr < end && self.at(ptr) != chr {
                    ptr += 1;
                }
            }
            NOT_LITERAL_IGNORE => {
                let chr = code[pc + 1];
                while ptr < end && lower_ascii(self.at(ptr)) != chr {
                    ptr += 1;
                }
            }
            NOT_LITERAL_UNI_IGNORE => {
                let chr = code[pc + 1];
                while ptr < end && ucd::lower_first(self.at(ptr)) != chr {
                    ptr += 1;
                }
            }
            NOT_LITERAL_LOC_IGNORE => {
                let chr = code[pc + 1];
                while ptr < end && !char_loc_ignore(chr, self.at(ptr)) {
                    ptr += 1;
                }
            }
            _ => return self.count_unit(code, pc, end),
        }
        Ok(ptr - base)
    }

    /// `SRE(count)`'s default arm over the only unit items it reaches, with no native recursion (module comment).
    fn count_unit(&mut self, code: &[u32], pc: usize, end: i32) -> M<i32> {
        let base = self.ptr;
        let mut ptr = base;
        let (op, next) = match code[pc] {
            IN_IGNORE | IN_UNI_IGNORE | IN_LOC_IGNORE => (code[pc], pc + 1 + code[pc + 1] as usize),
            CATEGORY => (CATEGORY, pc + 2),
            _ => return Err(MatchError::Illegal),
        };
        if code[next] != SUCCESS {
            return Err(MatchError::Illegal);
        }
        while ptr < end {
            let c = self.at(ptr);
            let ok = match op {
                IN_IGNORE => charset(code, pc + 2, lower_ascii(c)),
                IN_UNI_IGNORE => charset(code, pc + 2, ucd::lower_first(c)),
                IN_LOC_IGNORE => charset_loc_ignore(code, pc + 2, c),
                _ => category(code[pc + 1], c),
            };
            if !ok {
                break;
            }
            ptr += 1;
        }
        self.ptr = ptr;
        Ok(ptr - base)
    }

    // the context stack: `MARK_*`, `DATA_*`
    #[inline]
    fn mark_push(&mut self, lastmark: i32) -> Result<(), MemoryError> {
        if lastmark >= 0 {
            let n = lastmark as usize + 1;
            self.stack.extend_from_slice(&self.mark.as_slice()[..n])?;
        }
        Ok(())
    }
    #[inline]
    fn mark_pop_keep(&mut self, lastmark: i32) {
        if lastmark >= 0 {
            let n = lastmark as usize + 1;
            let top = self.stack.len();
            self.mark.as_mut_slice()[..n].copy_from_slice(&self.stack.as_slice()[top - n..top]);
        }
    }
    #[inline]
    fn mark_pop_discard(&mut self, lastmark: i32) {
        if lastmark >= 0 {
            let top = self.stack.len();
            self.stack.set_len_down(top - (lastmark as usize + 1));
        }
    }
    #[inline]
    fn mark_pop(&mut self, lastmark: i32) {
        self.mark_pop_keep(lastmark);
        self.mark_pop_discard(lastmark);
    }
}

// the frame of one `SRE(match_context)`
const F_COUNT: usize = 0;
const F_U: usize = 1; // `u.chr` / `u.rep`
const F_LASTMARK: usize = 2;
const F_LASTINDEX: usize = 3;
const F_PATTERN: usize = 4;
const F_PTR: usize = 5;
const F_TOPLEVEL: usize = 6;
const F_JUMP: usize = 7;
const F_LAST_CTX: usize = 8;
const CTX_WORDS: usize = 9;

const JUMP_NONE: i32 = 0;
const JUMP_MAX_UNTIL_1: i32 = 1;
const JUMP_MAX_UNTIL_2: i32 = 2;
const JUMP_MAX_UNTIL_3: i32 = 3;
const JUMP_MIN_UNTIL_1: i32 = 4;
const JUMP_MIN_UNTIL_2: i32 = 5;
const JUMP_MIN_UNTIL_3: i32 = 6;
const JUMP_REPEAT: i32 = 7;
const JUMP_REPEAT_ONE_1: i32 = 8;
const JUMP_REPEAT_ONE_2: i32 = 9;
const JUMP_MIN_REPEAT_ONE: i32 = 10;
const JUMP_BRANCH: i32 = 11;
const JUMP_ASSERT: i32 = 12;
const JUMP_ASSERT_NOT: i32 = 13;
const JUMP_POSS_REPEAT_1: i32 = 14;
const JUMP_POSS_REPEAT_2: i32 = 15;
const JUMP_ATOMIC_GROUP: i32 = 16;

/// sre's labels.
#[derive(Clone, Copy)]
enum Phase {
    Entrance,
    Dispatch,
    Exit,
    BranchLoop,
    RepeatOne1Loop,
    RepeatOne2Loop,
    MinRepeatOneLoop,
    Poss1Loop,
    Poss2Loop,
    PossDone,
}

/// `SRE(match)`: returns whether the pattern at `pc` matched at `state.ptr`.
pub fn sre_match<C: Ch>(
    st: &mut SreState<'_, '_, C>,
    code: &[u32],
    pc: usize,
    toplevel: bool,
) -> M<bool> {
    let end = st.end;
    let mut pc = pc;
    let mut ret = false;
    let mut ptr: i32 = st.ptr;
    let mut ctx: usize = st.stack.len();
    st.stack.reserve(CTX_WORDS)?;
    for w in [0, 0, 0, 0, 0, 0, toplevel as i32, JUMP_NONE, -1] {
        st.stack.push(w)?;
    }
    let mut phase = Phase::Entrance;

    macro_rules! f {
        ($k:ident) => {
            st.stack[ctx + $k]
        };
    }
    macro_rules! lastmark_save {
        () => {
            f!(F_LASTMARK) = st.lastmark;
            f!(F_LASTINDEX) = st.lastindex;
        };
    }
    macro_rules! lastmark_restore {
        () => {
            st.lastmark = f!(F_LASTMARK);
            st.lastindex = f!(F_LASTINDEX);
        };
    }
    macro_rules! ret_failure {
        ($l:lifetime) => {{
            ret = false;
            phase = Phase::Exit;
            continue $l;
        }};
    }
    macro_rules! ret_success {
        ($l:lifetime) => {{
            ret = true;
            phase = Phase::Exit;
            continue $l;
        }};
    }
    // DO_JUMPX
    macro_rules! do_jump {
        ($l:lifetime, $jump:expr, $next:expr, $toplevel:expr) => {{
            let toplevel_ = $toplevel;
            let next_ = $next;
            f!(F_PATTERN) = pc as i32;
            f!(F_PTR) = ptr;
            let pos = st.stack.len();
            st.stack.reserve(CTX_WORDS)?;
            for w in [0, 0, 0, 0, 0, 0, toplevel_, $jump, ctx as i32] {
                st.stack.push(w)?;
            }
            ctx = pos;
            pc = next_;
            phase = Phase::Entrance;
            continue $l;
        }};
    }

    'main: loop {
        match phase {
            Phase::Entrance => {
                ptr = st.ptr;
                if code[pc] == INFO {
                    // <INFO> <1=skip> <2=flags> <3=min> ...
                    if code[pc + 3] != 0 && ((end as i64 - ptr as i64) as u64) < code[pc + 3] as u64
                    {
                        ret_failure!('main);
                    }
                    pc += code[pc + 1] as usize + 1;
                }
                phase = Phase::Dispatch;
            }
            Phase::Dispatch => loop {
                let op = code[pc];
                pc += 1;
                match op {
                    MARK => {
                        // <MARK> <gid>
                        let i = code[pc] as i32;
                        if i & 1 != 0 {
                            st.lastindex = i / 2 + 1;
                        }
                        if i > st.lastmark {
                            // the intervening marks must be set to NULL to signal that these marks have not been
                            // encountered
                            let mut j = st.lastmark + 1;
                            while j < i {
                                st.mark[j as usize] = -1;
                                j += 1;
                            }
                            st.lastmark = i;
                        }
                        st.mark[i as usize] = ptr;
                        pc += 1;
                    }
                    LITERAL => {
                        if ptr >= end || st.at(ptr) != code[pc] {
                            ret_failure!('main);
                        }
                        pc += 1;
                        ptr += 1;
                    }
                    NOT_LITERAL => {
                        if ptr >= end || st.at(ptr) == code[pc] {
                            ret_failure!('main);
                        }
                        pc += 1;
                        ptr += 1;
                    }
                    SUCCESS => {
                        if f!(F_TOPLEVEL) != 0
                            && ((st.match_all && ptr != st.end)
                                || (st.must_advance && ptr == st.start))
                        {
                            ret_failure!('main);
                        }
                        st.ptr = ptr;
                        ret_success!('main);
                    }
                    AT => {
                        if !st.at_code(ptr, code[pc]) {
                            ret_failure!('main);
                        }
                        pc += 1;
                    }
                    CATEGORY => {
                        if ptr >= end || !category(code[pc], st.at(ptr)) {
                            ret_failure!('main);
                        }
                        pc += 1;
                        ptr += 1;
                    }
                    ANY => {
                        if ptr >= end || is_linebreak(st.at(ptr)) {
                            ret_failure!('main);
                        }
                        ptr += 1;
                    }
                    ANY_ALL => {
                        if ptr >= end {
                            ret_failure!('main);
                        }
                        ptr += 1;
                    }
                    IN => {
                        if ptr >= end || !charset(code, pc + 1, st.at(ptr)) {
                            ret_failure!('main);
                        }
                        pc += code[pc] as usize;
                        ptr += 1;
                    }
                    LITERAL_IGNORE => {
                        if ptr >= end || lower_ascii(st.at(ptr)) != code[pc] {
                            ret_failure!('main);
                        }
                        pc += 1;
                        ptr += 1;
                    }
                    LITERAL_UNI_IGNORE => {
                        if ptr >= end || ucd::lower_first(st.at(ptr)) != code[pc] {
                            ret_failure!('main);
                        }
                        pc += 1;
                        ptr += 1;
                    }
                    LITERAL_LOC_IGNORE => {
                        if ptr >= end || !char_loc_ignore(code[pc], st.at(ptr)) {
                            ret_failure!('main);
                        }
                        pc += 1;
                        ptr += 1;
                    }
                    NOT_LITERAL_IGNORE => {
                        if ptr >= end || lower_ascii(st.at(ptr)) == code[pc] {
                            ret_failure!('main);
                        }
                        pc += 1;
                        ptr += 1;
                    }
                    NOT_LITERAL_UNI_IGNORE => {
                        if ptr >= end || ucd::lower_first(st.at(ptr)) == code[pc] {
                            ret_failure!('main);
                        }
                        pc += 1;
                        ptr += 1;
                    }
                    NOT_LITERAL_LOC_IGNORE => {
                        if ptr >= end || char_loc_ignore(code[pc], st.at(ptr)) {
                            ret_failure!('main);
                        }
                        pc += 1;
                        ptr += 1;
                    }
                    IN_IGNORE => {
                        if ptr >= end || !charset(code, pc + 1, lower_ascii(st.at(ptr))) {
                            ret_failure!('main);
                        }
                        pc += code[pc] as usize;
                        ptr += 1;
                    }
                    IN_UNI_IGNORE => {
                        if ptr >= end || !charset(code, pc + 1, ucd::lower_first(st.at(ptr))) {
                            ret_failure!('main);
                        }
                        pc += code[pc] as usize;
                        ptr += 1;
                    }
                    IN_LOC_IGNORE => {
                        if ptr >= end || !charset_loc_ignore(code, pc + 1, st.at(ptr)) {
                            ret_failure!('main);
                        }
                        pc += code[pc] as usize;
                        ptr += 1;
                    }
                    JUMP | INFO => {
                        pc += code[pc] as usize;
                    }
                    BRANCH => {
                        // <BRANCH> <0=skip> code <JUMP> ... <NULL>
                        lastmark_save!();
                        if st.repeat >= 0 {
                            st.mark_push(f!(F_LASTMARK))?;
                        }
                        phase = Phase::BranchLoop;
                        continue 'main;
                    }
                    REPEAT_ONE => {
                        // <REPEAT_ONE> <skip> <1=min> <2=max> item <SUCCESS> tail
                        if code[pc + 1] as i64 > end as i64 - ptr as i64 {
                            ret_failure!('main); // cannot match
                        }
                        st.ptr = ptr;
                        let n = st.count(code, pc + 3, code[pc + 2])?;
                        f!(F_COUNT) = n;
                        ptr += n;
                        // when we arrive here, count contains the number of matches, and ptr points to the tail of
                        // the target string. check if the rest of the pattern matches, and backtrack if not.
                        if (n as i64) < code[pc + 1] as i64 {
                            ret_failure!('main);
                        }
                        let tail = pc + code[pc] as usize;
                        if code[tail] == SUCCESS
                            && ptr == st.end
                            && !(f!(F_TOPLEVEL) != 0 && st.must_advance && ptr == st.start)
                        {
                            // tail is empty. we're finished
                            st.ptr = ptr;
                            ret_success!('main);
                        }
                        lastmark_save!();
                        if st.repeat >= 0 {
                            st.mark_push(f!(F_LASTMARK))?;
                        }
                        if code[tail] == LITERAL {
                            // tail starts with a literal. skip positions where the rest of the pattern cannot
                            // possibly match
                            f!(F_U) = code[tail + 1] as i32;
                            phase = Phase::RepeatOne1Loop;
                        } else {
                            phase = Phase::RepeatOne2Loop;
                        }
                        continue 'main;
                    }
                    MIN_REPEAT_ONE => {
                        // <MIN_REPEAT_ONE> <skip> <1=min> <2=max> item <SUCCESS> tail
                        if code[pc + 1] as i64 > end as i64 - ptr as i64 {
                            ret_failure!('main); // cannot match
                        }
                        st.ptr = ptr;
                        if code[pc + 1] == 0 {
                            f!(F_COUNT) = 0;
                        } else {
                            // count using pattern min as the maximum
                            let n = st.count(code, pc + 3, code[pc + 1])?;
                            if (n as i64) < code[pc + 1] as i64 {
                                ret_failure!('main); // didn't match minimum number of times
                            }
                            // advance past minimum matches of repeat
                            f!(F_COUNT) = n;
                            ptr += n;
                        }
                        let tail = pc + code[pc] as usize;
                        if code[tail] == SUCCESS
                            && !(f!(F_TOPLEVEL) != 0
                                && ((st.match_all && ptr != st.end)
                                    || (st.must_advance && ptr == st.start)))
                        {
                            // tail is empty. we're finished
                            st.ptr = ptr;
                            ret_success!('main);
                        }
                        // general case
                        lastmark_save!();
                        if st.repeat >= 0 {
                            st.mark_push(f!(F_LASTMARK))?;
                        }
                        phase = Phase::MinRepeatOneLoop;
                        continue 'main;
                    }
                    POSSESSIVE_REPEAT_ONE => {
                        // <POSSESSIVE_REPEAT_ONE> <skip> <1=min> <2=max> item <SUCCESS> tail
                        if ptr as i64 + code[pc + 1] as i64 > end as i64 {
                            ret_failure!('main); // cannot match
                        }
                        st.ptr = ptr;
                        let n = st.count(code, pc + 3, code[pc + 2])?;
                        f!(F_COUNT) = n;
                        ptr += n;
                        // Test for not enough repetitions in match
                        if (n as i64) < code[pc + 1] as i64 {
                            ret_failure!('main);
                        }
                        // Update the pattern to point to the next op code
                        pc += code[pc] as usize;
                        // Let the tail be evaluated separately and consider this match successful.
                        if code[pc] == SUCCESS
                            && ptr == st.end
                            && !(f!(F_TOPLEVEL) != 0 && st.must_advance && ptr == st.start)
                        {
                            // tail is empty. we're finished
                            st.ptr = ptr;
                            ret_success!('main);
                        }
                        // Attempt to match the rest of the string
                    }
                    REPEAT => {
                        // create repeat context. all the hard work is done by the UNTIL operator (MAX_UNTIL, MIN_UNTIL)
                        // <REPEAT> <skip> <1=min> <2=max> <3=repeat_index> item <UNTIL> tail
                        let r = st.rep_alloc()?;
                        f!(F_U) = r;
                        st.reps[r as usize] = Rep {
                            count: -1,
                            pattern: pc as i32,
                            prev: st.repeat,
                            last_ptr: -1,
                        };
                        st.repeat = r;
                        st.ptr = ptr;
                        do_jump!('main, JUMP_REPEAT, pc + code[pc] as usize, f!(F_TOPLEVEL));
                    }
                    MAX_UNTIL => {
                        // <REPEAT> <skip> <1=min> <2=max> item <MAX_UNTIL> tail
                        let r = st.repeat;
                        f!(F_U) = r;
                        if r < 0 {
                            return Err(MatchError::State);
                        }
                        st.ptr = ptr;
                        let rep = st.reps[r as usize];
                        let count = rep.count + 1;
                        f!(F_COUNT) = count;
                        let rp = rep.pattern as usize;
                        if (count as i64) < code[rp + 1] as i64 {
                            // not enough matches
                            st.reps[r as usize].count = count;
                            do_jump!('main, JUMP_MAX_UNTIL_1, rp + 3, f!(F_TOPLEVEL));
                        }
                        // C-5's planted wrong method: the ES RepeatMatcher rule (an empty iteration fails once `min` is
                        // reached), where sre goes on to the tail
                        if cfg!(feature = "fault-c5-es-empty-iteration")
                            && count > code[rp + 1] as i32
                            && st.ptr == rep.last_ptr
                        {
                            ret_failure!('main);
                        }
                        if ((count as i64) < code[rp + 2] as i64 || code[rp + 2] == MAXREPEAT)
                            && st.ptr != rep.last_ptr
                        {
                            // we may have enough matches, but if we can match another item, do so
                            st.reps[r as usize].count = count;
                            lastmark_save!();
                            st.mark_push(f!(F_LASTMARK))?;
                            // zero-width match protection
                            st.stack.push(rep.last_ptr)?;
                            st.reps[r as usize].last_ptr = st.ptr;
                            if cfg!(feature = "fault-c18-reset-marks") {
                                // C-18's planted wrong method: marks reset at every repeat iteration (the JS model)
                                st.lastmark = -1;
                                st.lastindex = -1;
                            }
                            do_jump!('main, JUMP_MAX_UNTIL_2, rp + 3, f!(F_TOPLEVEL));
                        }
                        // cannot match more repeated items here. make sure the tail matches
                        st.repeat = rep.prev;
                        do_jump!('main, JUMP_MAX_UNTIL_3, pc, f!(F_TOPLEVEL));
                    }
                    MIN_UNTIL => {
                        // <REPEAT> <skip> <1=min> <2=max> item <MIN_UNTIL> tail
                        let r = st.repeat;
                        f!(F_U) = r;
                        if r < 0 {
                            return Err(MatchError::State);
                        }
                        st.ptr = ptr;
                        let rep = st.reps[r as usize];
                        let count = rep.count + 1;
                        f!(F_COUNT) = count;
                        let rp = rep.pattern as usize;
                        if (count as i64) < code[rp + 1] as i64 {
                            // not enough matches
                            st.reps[r as usize].count = count;
                            do_jump!('main, JUMP_MIN_UNTIL_1, rp + 3, f!(F_TOPLEVEL));
                        }
                        // see if the tail matches
                        st.repeat = rep.prev;
                        lastmark_save!();
                        if st.repeat >= 0 {
                            st.mark_push(f!(F_LASTMARK))?;
                        }
                        do_jump!('main, JUMP_MIN_UNTIL_2, pc, f!(F_TOPLEVEL));
                    }
                    POSSESSIVE_REPEAT => {
                        // <POSSESSIVE_REPEAT> <skip> <1=min> <2=max> pattern <SUCCESS> tail
                        st.ptr = ptr;
                        let r = st.rep_alloc()?;
                        f!(F_U) = r;
                        st.reps[r as usize] = Rep {
                            count: -1,
                            pattern: -1,
                            prev: st.repeat,
                            last_ptr: -1,
                        };
                        st.repeat = r;
                        // Initialize Count to 0
                        f!(F_COUNT) = 0;
                        phase = Phase::Poss1Loop;
                        continue 'main;
                    }
                    ATOMIC_GROUP => {
                        // <ATOMIC_GROUP> <skip> pattern <SUCCESS> tail
                        st.ptr = ptr;
                        do_jump!('main, JUMP_ATOMIC_GROUP, pc + 1, 0);
                    }
                    GROUPREF | GROUPREF_IGNORE | GROUPREF_UNI_IGNORE | GROUPREF_LOC_IGNORE => {
                        let groupref = code[pc] as i32 * 2;
                        if groupref >= st.lastmark {
                            // C-17's planted wrong method: a reference to a non-participating group matches empty
                            if cfg!(feature = "fault-c17-groupref-empty") {
                                pc += 1;
                                continue;
                            }
                            ret_failure!('main);
                        }
                        let mut p = st.mark[groupref as usize];
                        let e = st.mark[groupref as usize + 1];
                        if p < 0 || e < 0 || e < p {
                            ret_failure!('main);
                        }
                        while p < e {
                            if ptr >= end {
                                ret_failure!('main);
                            }
                            let (a, b) = (st.at(ptr), st.at(p));
                            let same = match op {
                                GROUPREF => a == b,
                                GROUPREF_IGNORE => lower_ascii(a) == lower_ascii(b),
                                GROUPREF_UNI_IGNORE => ucd::lower_first(a) == ucd::lower_first(b),
                                _ => lower_locale(a) == lower_locale(b),
                            };
                            if !same {
                                ret_failure!('main);
                            }
                            p += 1;
                            ptr += 1;
                        }
                        pc += 1;
                    }
                    GROUPREF_EXISTS => {
                        // <GROUPREF_EXISTS> <group> <skip> codeyes <JUMP> codeno ...
                        let groupref = code[pc] as i32 * 2;
                        if groupref >= st.lastmark {
                            pc += code[pc + 1] as usize;
                            continue;
                        }
                        let p = st.mark[groupref as usize];
                        let e = st.mark[groupref as usize + 1];
                        if p < 0 || e < 0 || e < p {
                            pc += code[pc + 1] as usize;
                            continue;
                        }
                        pc += 2;
                    }
                    ASSERT => {
                        // <ASSERT> <skip> <back> <pattern>
                        if (ptr as u64) < code[pc + 1] as u64 {
                            ret_failure!('main);
                        }
                        st.ptr = if cfg!(feature = "fault-c19-assert-no-back") {
                            ptr
                        } else {
                            ptr - code[pc + 1] as i32
                        };
                        do_jump!('main, JUMP_ASSERT, pc + 2, 0);
                    }
                    ASSERT_NOT => {
                        // <ASSERT_NOT> <skip> <back> <pattern>
                        if (ptr as u64) >= code[pc + 1] as u64 {
                            st.ptr = ptr - code[pc + 1] as i32;
                            lastmark_save!();
                            if st.repeat >= 0 {
                                st.mark_push(f!(F_LASTMARK))?;
                            }
                            do_jump!('main, JUMP_ASSERT_NOT, pc + 2, 0);
                        }
                        pc += code[pc] as usize;
                    }
                    FAILURE => ret_failure!('main),
                    // any unused opcode
                    _ => return Err(MatchError::Illegal),
                }
            },
            Phase::BranchLoop => {
                while code[pc] != 0 {
                    if code[pc + 1] == LITERAL && (ptr >= end || st.at(ptr) != code[pc + 2]) {
                        pc += code[pc] as usize;
                        continue;
                    }
                    if code[pc + 1] == IN && (ptr >= end || !charset(code, pc + 3, st.at(ptr))) {
                        pc += code[pc] as usize;
                        continue;
                    }
                    st.ptr = ptr;
                    do_jump!('main, JUMP_BRANCH, pc + 1, f!(F_TOPLEVEL));
                }
                if st.repeat >= 0 {
                    st.mark_pop_discard(f!(F_LASTMARK));
                }
                ret_failure!('main);
            }
            Phase::RepeatOne1Loop => {
                let min = code[pc + 1] as i64;
                let chr = f!(F_U) as u32;
                while f!(F_COUNT) as i64 >= min && (ptr >= end || st.at(ptr) != chr) {
                    ptr -= 1;
                    f!(F_COUNT) -= 1;
                }
                if f!(F_COUNT) as i64 >= min {
                    st.ptr = ptr;
                    do_jump!('main, JUMP_REPEAT_ONE_1, pc + code[pc] as usize, f!(F_TOPLEVEL));
                }
                if st.repeat >= 0 {
                    st.mark_pop_discard(f!(F_LASTMARK));
                }
                ret_failure!('main);
            }
            Phase::RepeatOne2Loop => {
                if f!(F_COUNT) as i64 >= code[pc + 1] as i64 {
                    st.ptr = ptr;
                    do_jump!('main, JUMP_REPEAT_ONE_2, pc + code[pc] as usize, f!(F_TOPLEVEL));
                }
                if st.repeat >= 0 {
                    st.mark_pop_discard(f!(F_LASTMARK));
                }
                ret_failure!('main);
            }
            Phase::MinRepeatOneLoop => {
                if code[pc + 2] == MAXREPEAT || f!(F_COUNT) as i64 <= code[pc + 2] as i64 {
                    st.ptr = ptr;
                    do_jump!('main, JUMP_MIN_REPEAT_ONE, pc + code[pc] as usize, f!(F_TOPLEVEL));
                }
                if st.repeat >= 0 {
                    st.mark_pop_discard(f!(F_LASTMARK));
                }
                ret_failure!('main);
            }
            Phase::Poss1Loop => {
                // Check for minimum required matches.
                if (f!(F_COUNT) as i64) < code[pc + 1] as i64 {
                    // not enough matches
                    do_jump!('main, JUMP_POSS_REPEAT_1, pc + 3, 0);
                }
                // Clear the context's Input stream pointer so that it doesn't match the global state so that the
                // while loop can be entered.
                ptr = -1;
                phase = Phase::Poss2Loop;
            }
            Phase::Poss2Loop => {
                // Keep trying to parse the <pattern> sub-pattern until the end is reached, creating a new context
                // each time.
                if ((f!(F_COUNT) as i64) < code[pc + 2] as i64 || code[pc + 2] == MAXREPEAT)
                    && st.ptr != ptr
                {
                    // Save the Capture Group Marker state into the current Context and back up the current highest
                    // number Capture Group marker.
                    lastmark_save!();
                    st.mark_push(f!(F_LASTMARK))?;
                    // zero-width match protection
                    ptr = st.ptr;
                    // We have not reached the maximin matches, so try to match once more.
                    do_jump!('main, JUMP_POSS_REPEAT_2, pc + 3, 0);
                }
                phase = Phase::PossDone;
            }
            Phase::PossDone => {
                // Restore state->repeat
                let r = f!(F_U);
                st.repeat = st.reps[r as usize].prev;
                st.rep_release(r);
                // Evaluate Tail: jump to end of pattern indicated by skip, and then skip the SUCCESS op code that
                // follows it.
                pc += code[pc] as usize + 1;
                ptr = st.ptr;
                phase = Phase::Dispatch;
            }
            Phase::Exit => {
                let last = f!(F_LAST_CTX);
                let jump = f!(F_JUMP);
                let top = st.stack.len();
                st.stack.set_len_down(top - CTX_WORDS);
                if last == -1 {
                    return Ok(ret);
                }
                ctx = last as usize;
                pc = f!(F_PATTERN) as usize;
                ptr = f!(F_PTR);
                match jump {
                    JUMP_MAX_UNTIL_1 => {
                        if ret {
                            ret_success!('main);
                        }
                        let r = f!(F_U);
                        st.reps[r as usize].count = f!(F_COUNT) - 1;
                        st.ptr = ptr;
                        ret_failure!('main);
                    }
                    JUMP_MAX_UNTIL_2 => {
                        let r = f!(F_U);
                        // LAST_PTR_POP
                        let top = st.stack.len();
                        st.reps[r as usize].last_ptr = st.stack[top - 1];
                        st.stack.set_len_down(top - 1);
                        if ret {
                            st.mark_pop_discard(f!(F_LASTMARK));
                            ret_success!('main);
                        }
                        st.mark_pop(f!(F_LASTMARK));
                        lastmark_restore!();
                        st.reps[r as usize].count = f!(F_COUNT) - 1;
                        st.ptr = ptr;
                        // cannot match more repeated items here. make sure the tail matches
                        st.repeat = st.reps[r as usize].prev;
                        do_jump!('main, JUMP_MAX_UNTIL_3, pc, f!(F_TOPLEVEL));
                    }
                    JUMP_MAX_UNTIL_3 => {
                        st.repeat = f!(F_U); // restore repeat before return
                        if ret {
                            ret_success!('main);
                        }
                        st.ptr = ptr;
                        ret_failure!('main);
                    }
                    JUMP_MIN_UNTIL_1 => {
                        if ret {
                            ret_success!('main);
                        }
                        let r = f!(F_U);
                        st.reps[r as usize].count = f!(F_COUNT) - 1;
                        st.ptr = ptr;
                        ret_failure!('main);
                    }
                    JUMP_MIN_UNTIL_2 => {
                        let r = f!(F_U);
                        let repeat_of_tail = st.repeat;
                        st.repeat = r; // restore repeat before return
                        if ret {
                            if repeat_of_tail >= 0 {
                                st.mark_pop_discard(f!(F_LASTMARK));
                            }
                            ret_success!('main);
                        }
                        if repeat_of_tail >= 0 {
                            st.mark_pop(f!(F_LASTMARK));
                        }
                        lastmark_restore!();
                        st.ptr = ptr;
                        let rep = st.reps[r as usize];
                        let rp = rep.pattern as usize;
                        let count = f!(F_COUNT);
                        if ((count as i64) >= code[rp + 2] as i64 && code[rp + 2] != MAXREPEAT)
                            || st.ptr == rep.last_ptr
                        {
                            ret_failure!('main);
                        }
                        st.reps[r as usize].count = count;
                        // zero-width match protection
                        st.stack.push(rep.last_ptr)?;
                        st.reps[r as usize].last_ptr = st.ptr;
                        do_jump!('main, JUMP_MIN_UNTIL_3, rp + 3, f!(F_TOPLEVEL));
                    }
                    JUMP_MIN_UNTIL_3 => {
                        let r = f!(F_U);
                        // LAST_PTR_POP
                        let top = st.stack.len();
                        st.reps[r as usize].last_ptr = st.stack[top - 1];
                        st.stack.set_len_down(top - 1);
                        if ret {
                            ret_success!('main);
                        }
                        st.reps[r as usize].count = f!(F_COUNT) - 1;
                        st.ptr = ptr;
                        ret_failure!('main);
                    }
                    JUMP_REPEAT => {
                        let r = f!(F_U);
                        st.repeat = st.reps[r as usize].prev;
                        st.rep_release(r);
                        if ret {
                            ret_success!('main);
                        }
                        ret_failure!('main);
                    }
                    JUMP_BRANCH => {
                        if ret {
                            if st.repeat >= 0 {
                                st.mark_pop_discard(f!(F_LASTMARK));
                            }
                            ret_success!('main);
                        }
                        if st.repeat >= 0 {
                            st.mark_pop_keep(f!(F_LASTMARK));
                        }
                        lastmark_restore!();
                        pc += code[pc] as usize;
                        phase = Phase::BranchLoop;
                    }
                    JUMP_REPEAT_ONE_1 | JUMP_REPEAT_ONE_2 | JUMP_MIN_REPEAT_ONE => {
                        if ret {
                            if st.repeat >= 0 {
                                st.mark_pop_discard(f!(F_LASTMARK));
                            }
                            ret_success!('main);
                        }
                        if st.repeat >= 0 {
                            st.mark_pop_keep(f!(F_LASTMARK));
                        }
                        lastmark_restore!();
                        if jump == JUMP_MIN_REPEAT_ONE {
                            st.ptr = ptr;
                            let n = st.count(code, pc + 3, 1)?;
                            if n == 0 {
                                if st.repeat >= 0 {
                                    st.mark_pop_discard(f!(F_LASTMARK));
                                }
                                ret_failure!('main);
                            }
                            ptr += 1;
                            f!(F_COUNT) += 1;
                            phase = Phase::MinRepeatOneLoop;
                        } else {
                            ptr -= 1;
                            f!(F_COUNT) -= 1;
                            phase = if jump == JUMP_REPEAT_ONE_1 {
                                Phase::RepeatOne1Loop
                            } else {
                                Phase::RepeatOne2Loop
                            };
                        }
                    }
                    JUMP_ATOMIC_GROUP => {
                        if !ret {
                            // Atomic Group failed to Match.
                            st.ptr = ptr;
                            ret_failure!('main);
                        }
                        // Evaluate Tail: jump to end of pattern indicated by skip, and then skip the SUCCESS op code
                        // that follows it.
                        pc += code[pc] as usize;
                        ptr = st.ptr;
                        phase = Phase::Dispatch;
                    }
                    JUMP_POSS_REPEAT_1 => {
                        if ret {
                            f!(F_COUNT) += 1;
                            phase = Phase::Poss1Loop;
                        } else {
                            st.ptr = ptr;
                            // Restore state->repeat
                            let r = f!(F_U);
                            st.repeat = st.reps[r as usize].prev;
                            st.rep_release(r);
                            ret_failure!('main);
                        }
                    }
                    JUMP_POSS_REPEAT_2 => {
                        if ret {
                            // Drop the saved highest number Capture Group marker saved above and use the newly
                            // updated value.
                            st.mark_pop_discard(f!(F_LASTMARK));
                            // Success, increment the count.
                            f!(F_COUNT) += 1;
                            phase = Phase::Poss2Loop;
                        } else {
                            // Restore the previously saved highest number Capture Group marker since the last
                            // iteration did not match, then restore that to the global state.
                            st.mark_pop(f!(F_LASTMARK));
                            lastmark_restore!();
                            // Restore the global Input Stream pointer since it can change after jumps.
                            st.ptr = ptr;
                            // We have sufficient matches, so exit loop.
                            phase = Phase::PossDone;
                        }
                    }
                    JUMP_ASSERT => {
                        if !ret {
                            ret_failure!('main);
                        }
                        pc += code[pc] as usize;
                        phase = Phase::Dispatch;
                    }
                    JUMP_ASSERT_NOT => {
                        if ret {
                            if st.repeat >= 0 {
                                st.mark_pop_discard(f!(F_LASTMARK));
                            }
                            ret_failure!('main);
                        }
                        if st.repeat >= 0 {
                            st.mark_pop(f!(F_LASTMARK));
                        }
                        lastmark_restore!();
                        pc += code[pc] as usize;
                        phase = Phase::Dispatch;
                    }
                    // JUMP_NONE: should never get here
                    _ => return Ok(ret),
                }
            }
        }
    }
}

/// `RESET_CAPTURE_GROUP`.
#[inline]
fn reset_capture_group<C: Ch>(st: &mut SreState<'_, '_, C>) {
    st.lastmark = -1;
    st.lastindex = -1;
}

/// `SRE(search)`.
pub fn sre_search<C: Ch>(st: &mut SreState<'_, '_, C>, code: &[u32]) -> M<bool> {
    let mut ptr = st.start;
    let mut end = st.end;
    let mut pc = 0usize;
    let mut status;
    let (mut prefix_len, mut prefix_skip) = (0usize, 0usize);
    let mut prefix = 0usize;
    let mut charset_at: Option<usize> = None;
    let mut overlap = 0usize;
    let mut flags = 0u32;

    if ptr > end {
        return Ok(false);
    }

    if code[0] == INFO {
        // <INFO> <1=skip> <2=flags> <3=min> <4=max> <5=prefix info>
        flags = code[2];
        let min = code[3];
        if min != 0 && ((end as i64 - ptr as i64) as u64) < min as u64 {
            return Ok(false);
        }
        if min > 1 {
            // adjust end point (but make sure we leave at least one character in there, so literal search will work)
            let e = end as i64 - (min as i64 - 1);
            end = if e <= ptr as i64 { ptr } else { e as i32 };
        }
        if flags & SRE_INFO_PREFIX != 0 {
            // <length> <skip> <prefix data> <overlap data>
            prefix_len = code[5] as usize;
            prefix_skip = code[6] as usize;
            prefix = 7;
            overlap = prefix + prefix_len - 1;
        } else if flags & SRE_INFO_CHARSET != 0 {
            charset_at = Some(5);
        }
        pc = 1 + code[1] as usize;
    }

    if prefix_len == 1 {
        // pattern starts with a literal character
        let c = code[prefix];
        end = st.end;
        st.must_advance = false;
        while ptr < end {
            while st.at(ptr) != c {
                ptr += 1;
                if ptr >= end {
                    return Ok(false);
                }
            }
            st.start = ptr;
            st.ptr = ptr + prefix_skip as i32;
            if flags & SRE_INFO_LITERAL != 0 {
                return Ok(true); // we got all of it
            }
            status = sre_match(st, code, pc + 2 * prefix_skip, false)?;
            if status {
                return Ok(true);
            }
            ptr += 1;
            reset_capture_group(st);
        }
        return Ok(false);
    }

    if prefix_len > 1 {
        // pattern starts with a known prefix. use the overlap table to skip forward as fast as we possibly can
        end = st.end;
        if prefix_len as i64 > end as i64 - ptr as i64 {
            return Ok(false);
        }
        while ptr < end {
            let c = code[prefix];
            loop {
                let hit = st.at(ptr) == c;
                ptr += 1;
                if hit {
                    break;
                }
                if ptr >= end {
                    return Ok(false);
                }
            }
            if ptr >= end {
                return Ok(false);
            }
            let mut i = 1usize;
            st.must_advance = false;
            loop {
                if st.at(ptr) == code[prefix + i] {
                    i += 1;
                    if i != prefix_len {
                        ptr += 1;
                        if ptr >= end {
                            return Ok(false);
                        }
                        // sre's `continue` in a do-while tests `i != 0`, which holds here
                        continue;
                    }
                    // found a potential match
                    st.start = ptr - (prefix_len as i32 - 1);
                    st.ptr = ptr - (prefix_len as i32 - prefix_skip as i32 - 1);
                    if flags & SRE_INFO_LITERAL != 0 {
                        return Ok(true); // we got all of it
                    }
                    status = sre_match(st, code, pc + 2 * prefix_skip, false)?;
                    if status {
                        return Ok(true);
                    }
                    // close but no cigar -- try again
                    ptr += 1;
                    if ptr >= end {
                        return Ok(false);
                    }
                    reset_capture_group(st);
                }
                i = code[overlap + i] as usize;
                if i == 0 {
                    break;
                }
            }
        }
        return Ok(false);
    }

    if let Some(set) = charset_at {
        // pattern starts with a character from a known set
        end = st.end;
        st.must_advance = false;
        loop {
            while ptr < end && !charset(code, set, st.at(ptr)) {
                ptr += 1;
            }
            if ptr >= end {
                return Ok(false);
            }
            st.start = ptr;
            st.ptr = ptr;
            status = sre_match(st, code, pc, false)?;
            if status {
                break;
            }
            ptr += 1;
            reset_capture_group(st);
        }
    } else {
        // general case
        st.start = ptr;
        st.ptr = ptr;
        status = sre_match(st, code, pc, true)?;
        st.must_advance = false;
        if !status
            && code[pc] == AT
            && (code[pc + 1] == AT_BEGINNING || code[pc + 1] == AT_BEGINNING_STRING)
        {
            ptr = end;
            st.start = ptr;
            st.ptr = ptr;
            return Ok(false);
        }
        while !status && ptr < end {
            ptr += 1;
            reset_capture_group(st);
            st.start = ptr;
            st.ptr = ptr;
            status = sre_match(st, code, pc, false)?;
        }
    }

    Ok(status)
}
