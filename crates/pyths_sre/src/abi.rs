//! The engine ABI (requirements 4.3): ONE `#[repr(C)]` [`InRec`], ONE flat `OutRec`, and every op `op(in_ptr) -> out_ptr`.
//! No handle, no table, no `release`, no `init`: nothing survives the return (4.0 O-2).
//!
//! `InRec` (64 bytes plus a trailing one-shot source, written by the ONE call function, read-only here):
//! `+0 code_ptr, +4 code_len` (words), `+8 subj_ptr, +12 subj_len` (code points), `+16 width` (1 or 4), `+20 pos,
//! +24 endpos, +28 start` (i32), `+32 must_advance, +36 mode, +40 count` (i64, the `Py_ssize_t` as bound, never clamped),
//! `+48 aux_ptr, +52 aux_len` (words; the template program of `sre_sub`, the one-shot source of `sre_compile` /
//! `sre_template` / `sre_escape` / `sre_dump`), `+56 flags, +60 inrec_size`. `+56` is `flags` for `sre_compile` and
//! `sre_dump`, and `Pattern.groups` for every op that runs a code array or expands a template (state table row 4 says
//! the engine sees `groups` through the `InRec`; the record has no other word for it).
//!
//! The record's shape is checked once, by [`check_record`], before any input is read: a word that would make the engine
//! read its own arena, or run from a state outside the subject, is `internal: a malformed engine input record`, never a
//! plausible answer. The rest is host-trusted by contract: an out-of-range `(ptr, len)` traps in wasm, and whether a
//! reused input overlaps the arena is `__sreCall`'s input-pointer check (the engine cannot tell where a kernel's inputs
//! live, requirements 4.3).
//!
//! `OutRec` (`i32` words in the arena, valid until the next reset; it holds NO address, so a host copies it with one
//! bounds-checked loop and the native and blob runs can be compared word for word):
//! `[0] status, [1] nwords` (the record's length in words, header included), then per status:
//! * `OK` from `sre_match` / `sre_fullmatch` / `sre_search` / `sre_step`: `[2] lastindex (-1 none), [3] start_out,
//!   [4] must_advance_out, [5..] regs` (`2 * (groups + 1)` words, `-1` unset);
//! * `NO_MATCH`: `[2] exhausted` (1 from `sre_step`, else 0);
//! * `OK` from `sre_findall` / `sre_split`: `[2] items, [3..] span program`; from `sre_sub`: `[2] n low, [3] n high,
//!   [4..] span program`;
//! * `OK` from `sre_compile`: `[2] groups, [3] flags, [4] code_len, [5] digest, [6] nnames`, the code words, then
//!   `nnames` entries `(gid, name_len, cp...)` in `groupindex` order, then `groups + 1` words of `indexgroup` (the
//!   ordinal of the group's name, `-1` none);
//! * `OK` from `sre_template`: `[2..]` the template program (`T_LIT len cp...`, `T_GROUP g`);
//! * `OK` from `sre_escape`: `[2..]` code points; from `sre_dump` / `sre_dis`: `[2] nbytes, [3..]` the UTF-8 packed
//!   little-endian;
//! * an error status: `[2] template id, [3] pos, [4] lineno, [5] colno` (`-1` none), `[6] nargs, [7..16]` three
//!   `(tag, a, b)` arguments (`tag` 0 span, 1 decimal span, 2 integer).
//!
//! The error record is reserved before any work, so reporting `memory-error` cannot itself allocate. `out_ptr == 0`
//! means even that failed: `memory-error`.
#[allow(unused_imports)] // `Alloc` is a trait object natively, a concrete type in the blob
use crate::alloc::SreAlloc as _;
use crate::alloc::{Alloc, SreVec};
use crate::error::{ErrKind, SreError, Template};
use crate::matcher::Ch;
use crate::ops::{self, Scan};
use crate::parser::{self, TemplateItem};
use crate::text::Text;
use crate::{compiler, constants};
use core::mem::{align_of, size_of};

type R<T> = Result<T, SreError>;

#[repr(C)]
#[derive(Clone, Copy, Debug, Default)]
pub struct InRec {
    pub code_ptr: u32,
    pub code_len: u32,
    pub subj_ptr: u32,
    pub subj_len: u32,
    pub width: u32,
    pub pos: i32,
    pub endpos: i32,
    pub start: i32,
    pub must_advance: u32,
    pub mode: u32,
    pub count: i64,
    pub aux_ptr: u32,
    pub aux_len: u32,
    pub flags: u32,
    pub inrec_size: u32,
}

const _: () = assert!(size_of::<InRec>() == 64 && align_of::<InRec>() == 8);

// the ops, one per export of requirements 4.3
pub const OP_COMPILE: u32 = 0;
pub const OP_TEMPLATE: u32 = 1;
pub const OP_MATCH: u32 = 2;
pub const OP_FULLMATCH: u32 = 3;
pub const OP_SEARCH: u32 = 4;
pub const OP_STEP: u32 = 5;
pub const OP_FINDALL: u32 = 6;
pub const OP_SPLIT: u32 = 7;
pub const OP_SUB: u32 = 8;
pub const OP_ESCAPE: u32 = 9;
pub const OP_DUMP: u32 = 10;
pub const OP_DIS: u32 = 11;

pub const STATUS_OK: i32 = 0;
pub const STATUS_NO_MATCH: i32 = 1;
pub const STATUS_PATTERN_ERROR: i32 = 2;
pub const STATUS_INDEX_ERROR: i32 = 3;
pub const STATUS_TYPE_ERROR: i32 = 4;
pub const STATUS_OVERFLOW_ERROR: i32 = 5;
pub const STATUS_RECURSION_ERROR: i32 = 6;
pub const STATUS_MEMORY_ERROR: i32 = 7;
pub const STATUS_REFUSED: i32 = 8;
pub const STATUS_VALUE_ERROR: i32 = 9;

/// The words of an error record.
pub const ERR_WORDS: usize = 16;

fn status_of(k: ErrKind) -> i32 {
    match k {
        ErrKind::PatternError => STATUS_PATTERN_ERROR,
        ErrKind::OverflowError => STATUS_OVERFLOW_ERROR,
        ErrKind::RecursionError => STATUS_RECURSION_ERROR,
        ErrKind::IndexError => STATUS_INDEX_ERROR,
        ErrKind::ValueError => STATUS_VALUE_ERROR,
        ErrKind::MemoryError => STATUS_MEMORY_ERROR,
        ErrKind::NotImplementedError => STATUS_REFUSED,
    }
}

fn bad_input() -> SreError {
    ops::refused(Template::InternalBadInput, -1)
}

/// Is `size` a legal `inrec_size` for a record at `in_off`: the 64 bytes at least, rounded to 8, with an end that does not
/// wrap (the sum is where the arena starts)?
fn inrec_size_ok(in_off: u32, size: u32) -> bool {
    size >= 64 && size.is_multiple_of(8) && in_off.checked_add(size).is_some()
}

/// Where the call's arena starts (requirements 4.3): just after the record and its one-shot source. A malformed size
/// starts it just after the 64 bytes, never at a wrapped or lower address, so the error record [`check_record`]'s refusal
/// needs cannot land on the `InRec` or on the module's data.
///
/// # Safety
/// As [`call`], in the blob (`base` is 0).
pub unsafe fn arena_start(in_off: u32) -> u32 {
    // SAFETY: the function's contract.
    let size = unsafe { (*(in_off as usize as *const InRec)).inrec_size };
    in_off
        + if inrec_size_ok(in_off, size) {
            size
        } else {
            64
        }
}

/// THE check of a record's shape (the module doc), in the ONE function every op passes through. `sre_sub`'s template and
/// the code array are reused inputs, resident outside the record, so only a one-shot source is held to it. `start` is the
/// one scan word that reaches the matcher unclamped, because `sre_step` runs from the host's state.
fn check_record(op: u32, rec: &InRec, in_off: u32) -> R<()> {
    let record = in_off as u64;
    let source = matches!(op, OP_COMPILE | OP_TEMPLATE | OP_ESCAPE | OP_DUMP) && rec.aux_len != 0;
    let source_ok = !source
        || (rec.aux_ptr as u64 >= record + 64
            && rec.aux_ptr as u64 + 4 * rec.aux_len as u64 <= record + rec.inrec_size as u64);
    let state_ok = op != OP_STEP
        || (rec.start >= 0 && rec.start as u32 <= rec.subj_len && rec.mode <= ops::MODE_FULLMATCH);
    if inrec_size_ok(in_off, rec.inrec_size) && source_ok && state_ok {
        Ok(())
    } else {
        Err(bad_input())
    }
}

/// Linear-memory offset -> pointer. Integer arithmetic, then a cast (exposed provenance), NEVER `ptr::add` on `base`: in
/// the blob `base` is 0, a pointer derived from null has no provenance, and LLVM deletes everything behind such a read
/// as unreachable (it reduced the whole engine to 583 bytes; `min_code_bytes` in the recipe now refuses that build).
#[inline(always)]
fn at(base: *mut u8, off: u32) -> usize {
    base as usize + off as usize
}

/// `(ptr, n)` as a read-only slice of linear memory (`base` is 0 in the blob).
///
/// # Safety
/// The host wrote `(ptr, n)` for `n` elements of `T` inside memory that stays readable for the call.
unsafe fn input<'x, T>(base: *mut u8, ptr: u32, n: u32) -> R<&'x [T]> {
    if n == 0 {
        return Ok(&[]);
    }
    if !(ptr as usize).is_multiple_of(align_of::<T>()) {
        return Err(bad_input());
    }
    // SAFETY: the caller's contract; alignment checked.
    Ok(unsafe { core::slice::from_raw_parts(at(base, ptr) as *const T, n as usize) })
}

fn header<'a>(alloc: Alloc<'a>, status: i32) -> R<SreVec<'a, i32>> {
    let mut out = SreVec::new(alloc);
    out.push(status)?;
    out.push(0)?;
    Ok(out)
}

fn packed_text<'a>(mut out: SreVec<'a, i32>, bytes: &[u8]) -> R<SreVec<'a, i32>> {
    out.push(bytes.len() as i32)?;
    out.reserve(bytes.len() / 4 + 1)?;
    for c in bytes.chunks(4) {
        let mut b = [0u8; 4];
        b[..c.len()].copy_from_slice(c);
        out.push(i32::from_le_bytes(b))?;
    }
    Ok(out)
}

fn op_compile<'a>(alloc: Alloc<'a>, pattern: &[u32], flags: u32) -> R<SreVec<'a, i32>> {
    let c = compiler::compile(alloc, pattern, flags)?;
    let mut out = header(alloc, STATUS_OK)?;
    let names = c.groupindex.as_slice();
    for w in [
        c.groups as i32,
        c.flags as i32,
        c.code.len() as i32,
        ops::code_digest(c.code.as_slice()) as i32,
        names.len() as i32,
    ] {
        out.push(w)?;
    }
    out.reserve(c.code.len())?;
    for &w in c.code.as_slice() {
        out.push(w as i32)?;
    }
    for &(s, e, g) in names {
        out.push(g as i32)?;
        out.push((e - s) as i32)?;
        for &cp in &pattern[s as usize..e as usize] {
            out.push(cp as i32)?;
        }
    }
    for g in 0..=c.groups {
        let i = names.iter().position(|n| n.2 == g);
        out.push(i.map_or(-1, |x| x as i32))?;
    }
    Ok(out)
}

/// `sre_template`: `aux = [tpl_len, cp..., nnames, (name_len, gid, cp...)...]`, `flags = groups`.
fn op_template<'a>(alloc: Alloc<'a>, aux: &[u32], groups: u32) -> R<SreVec<'a, i32>> {
    let word = |i: usize| aux.get(i).copied().ok_or_else(bad_input);
    let tlen = word(0)? as usize;
    let tpl = aux.get(1..1 + tlen).ok_or_else(bad_input)?;
    let mut at = 1 + tlen;
    let nnames = word(at)? as usize;
    at += 1;
    let mut names: SreVec<'a, (&[u32], u32)> = SreVec::with_capacity(alloc, nnames)?;
    for _ in 0..nnames {
        let (n, g) = (word(at)? as usize, word(at + 1)?);
        let name = aux.get(at + 2..at + 2 + n).ok_or_else(bad_input)?;
        names.push((name, g))?;
        at += 2 + n;
    }
    let items = parser::parse_template(alloc, tpl, groups, names.as_slice())?;
    let mut out = header(alloc, STATUS_OK)?;
    for it in items.as_slice() {
        match it {
            TemplateItem::Literal(cps) => {
                out.push(ops::T_LIT as i32)?;
                out.push(cps.len() as i32)?;
                for &c in cps.as_slice() {
                    out.push(c as i32)?;
                }
            }
            TemplateItem::Group(g) => {
                out.push(ops::T_GROUP as i32)?;
                out.push(*g as i32)?;
            }
        }
    }
    Ok(out)
}

/// The ops that run a code array, for one subject width (`sre_lib.h` instantiated per `SRE_CHAR`).
fn scan_op<'a, C: Ch>(
    op: u32,
    rec: &InRec,
    subject: &[C],
    code: &[u32],
    aux: &[u32],
    alloc: Alloc<'a>,
) -> R<SreVec<'a, i32>> {
    let groups = rec.flags as usize;
    let mut sc = Scan::new(alloc, subject, code, groups, rec.pos, rec.endpos)?;
    let mut out = header(alloc, STATUS_OK)?;
    match op {
        OP_MATCH | OP_FULLMATCH | OP_SEARCH => {
            let mode = match op {
                OP_MATCH => ops::MODE_MATCH,
                OP_FULLMATCH => ops::MODE_FULLMATCH,
                _ => ops::MODE_SEARCH,
            };
            if !sc.once(mode)? {
                out[0] = STATUS_NO_MATCH;
                out.push(0)?;
                return Ok(out);
            }
            out.push(sc.st.lastindex)?;
            out.push(0)?;
            out.push(0)?;
            sc.write_regs(&mut out)?;
        }
        OP_STEP => {
            let step = sc.scan_step(rec.start, rec.must_advance != 0, rec.mode)?;
            let Some((start_out, ma)) = step else {
                out[0] = STATUS_NO_MATCH;
                out.push(1)?;
                return Ok(out);
            };
            out.push(sc.st.lastindex)?;
            out.push(start_out)?;
            out.push(ma as i32)?;
            sc.write_regs(&mut out)?;
        }
        OP_FINDALL => {
            out.push(0)?;
            let n = sc.findall(&mut out)?;
            out[2] = n;
        }
        OP_SPLIT => {
            out.push(0)?;
            let n = sc.split(rec.count, &mut out)?;
            out[2] = n;
        }
        OP_SUB => {
            out.push(0)?;
            out.push(0)?;
            let n = sc.sub(aux, rec.count, &mut out)?;
            out[2] = n as i32;
            out[3] = (n >> 32) as i32;
        }
        _ => return Err(bad_input()),
    }
    Ok(out)
}

/// Every op but `dump` / `dis`. `NARROW` keeps the `u8` monomorphisation: the native harness and a kernel linkage (an
/// ASCII-flagged `str` view is read directly as `u8`, requirements 4.7.2) pass `true`; the JS module passes `false`,
/// because its `SubjectRec` is always width 4 (the host widens once per string), and a width-1 record there is refused,
/// never misread.
///
/// # Safety
/// `rec` and every `(ptr, len)` it names are inside readable memory for the call.
unsafe fn run<'a, const NARROW: bool>(
    op: u32,
    base: *mut u8,
    rec: &InRec,
    alloc: Alloc<'a>,
) -> R<SreVec<'a, i32>> {
    // SAFETY (all three): the function's contract.
    let code: &[u32] = unsafe { input(base, rec.code_ptr, rec.code_len) }?;
    let aux: &[u32] = unsafe { input(base, rec.aux_ptr, rec.aux_len) }?;
    match op {
        OP_COMPILE => op_compile(alloc, aux, rec.flags),
        OP_TEMPLATE => op_template(alloc, aux, rec.flags),
        OP_ESCAPE => {
            let mut out = header(alloc, STATUS_OK)?;
            ops::escape(aux, &mut out)?;
            Ok(out)
        }
        _ => match rec.width {
            1 if NARROW => {
                // SAFETY: the function's contract.
                let s: &[u8] = unsafe { input(base, rec.subj_ptr, rec.subj_len) }?;
                scan_op(op, rec, s, code, aux, alloc)
            }
            4 => {
                // SAFETY: the function's contract.
                let s: &[u32] = unsafe { input(base, rec.subj_ptr, rec.subj_len) }?;
                scan_op(op, rec, s, code, aux, alloc)
            }
            _ => Err(bad_input()),
        },
    }
}

/// `dump` / `dis` (DEBUG only): the second, lazily loaded module's whole surface (requirements 5, remedy (a)).
///
/// # Safety
/// As [`run`].
unsafe fn run_debug<'a>(
    op: u32,
    base: *mut u8,
    rec: &InRec,
    alloc: Alloc<'a>,
) -> R<SreVec<'a, i32>> {
    // SAFETY (both): the function's contract.
    let code: &[u32] = unsafe { input(base, rec.code_ptr, rec.code_len) }?;
    let aux: &[u32] = unsafe { input(base, rec.aux_ptr, rec.aux_len) }?;
    match op {
        OP_DUMP => {
            let parsed = parser::parse(alloc, aux, rec.flags)?;
            let mut t = Text::new(alloc);
            parsed.p.dump(0, &mut t)?;
            packed_text(header(alloc, STATUS_OK)?, t.as_bytes())
        }
        OP_DIS => {
            let mut t = Text::new(alloc);
            compiler::dis(alloc, code, &mut t)?;
            packed_text(header(alloc, STATUS_OK)?, t.as_bytes())
        }
        _ => Err(bad_input()),
    }
}

/// One engine call: `in_off` is the `InRec`'s offset from `base` (`base` = 0 in the blob, the buffer natively); returns
/// the `OutRec`'s offset, `0` when not even the error record could be reserved.
///
/// # Safety
/// `base + in_off` is an 8-aligned `InRec` whose `(ptr, len)` pairs are inside readable memory for the call.
pub unsafe fn call<const NARROW: bool>(
    op: u32,
    base: *mut u8,
    in_off: u32,
    alloc: Alloc<'_>,
) -> u32 {
    // SAFETY: the function's contract.
    unsafe {
        frame(op, base, in_off, alloc, |rec| {
            run::<NARROW>(op, base, rec, alloc)
        })
    }
}

/// [`call`] for `dump` / `dis`.
///
/// # Safety
/// As [`call`].
pub unsafe fn call_debug(op: u32, base: *mut u8, in_off: u32, alloc: Alloc<'_>) -> u32 {
    // SAFETY: the function's contract.
    unsafe {
        frame(op, base, in_off, alloc, |rec| {
            run_debug(op, base, rec, alloc)
        })
    }
}

/// The record handling of every call: the error record first, then [`check_record`], the `OutRec` or the error words last.
///
/// # Safety
/// As [`call`].
#[inline(always)]
unsafe fn frame<'a>(
    op: u32,
    base: *mut u8,
    in_off: u32,
    alloc: Alloc<'a>,
    body: impl FnOnce(&InRec) -> R<SreVec<'a, i32>>,
) -> u32 {
    // SAFETY: the function's contract.
    let rec = unsafe { &*(at(base, in_off) as *const InRec) };
    let Some(err) = alloc.try_alloc(ERR_WORDS * 4, 4) else {
        return 0;
    };
    match check_record(op, rec, in_off).and_then(|()| body(rec)) {
        Ok(mut out) => {
            let n = out.len() as i32;
            out[1] = n;
            let at = out.as_slice().as_ptr() as usize - base as usize;
            core::mem::forget(out); // the arena owns it until the call function's next reset
            at as u32
        }
        Err(e) => {
            let mut w = [-1i32; ERR_WORDS];
            w[0] = status_of(e.kind);
            w[1] = ERR_WORDS as i32;
            w[2] = e.template.id() as i32;
            w[3] = e.pos.map_or(-1, |x| x as i32);
            w[4] = e.lineno.map_or(-1, |x| x as i32);
            w[5] = e.colno.map_or(-1, |x| x as i32);
            w[6] = e.nargs as i32;
            for (k, a) in e.args().iter().enumerate() {
                w[7 + 3 * k..10 + 3 * k].copy_from_slice(&ops::arg_words(a));
            }
            let p = err.as_ptr() as *mut i32;
            // SAFETY: `err` is ERR_WORDS * 4 bytes, 4-aligned, and nothing else holds it.
            unsafe { core::ptr::copy_nonoverlapping(w.as_ptr(), p, ERR_WORDS) };
            (p as usize - base as usize) as u32
        }
    }
}

/// The depth bound the blob's stack is sized for (a re-export for the build's reserve formula).
pub const SRE_MAX_DEPTH: u32 = constants::SRE_MAX_DEPTH;
