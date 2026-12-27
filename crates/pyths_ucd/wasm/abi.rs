//! `pyths_ucd_wasm`: the wasm32 export surface of `pyths_ucd` (spec 25-09-26-lib-full-unicode-strings, plan MU2 2.3).
//!
//! The ROOT of the `ucd` unit of the #534 blob. `scripts/crm/build_crm_blob.py` compiles `pyths_ucd` (an rlib) and
//! this file (a `staticlib`, fat LTO) with the pinned rustc and the recipe's `rustflags`, then links the archive with
//! the SAME wasm-ld command as every CORE-MATH unit (stack `[0, STACK_TOP)`, data at the UCD range's base, imported
//! memory) into `crates/pyths_codegen_wasm/src/crm/blob/ucd.wasm`. Every `ucd_*` function below is one entry of the
//! unit in `crm/layout.json`; this file is the only `unsafe` in the unit (the library itself is
//! `forbid(unsafe_code)`): it turns `(ptr, len)` pairs of linear memory into slices and nothing else.
//!
//! ## The ABI (every parameter and result is an `i32`)
//!
//! * A string is `(ptr, len)`: `len` bytes of UTF-8 at `ptr`. A code-point buffer is `(ptr, n)`: `n` little-endian
//!   `u32` at a 4-aligned `ptr`. An output buffer is `(ptr, cap)` in the same units; it never overlaps an input.
//!   ONE exception: [`ucd_strip`]`(mode, p, n, o)` takes no `cap`; its output is always exactly 2 code-point slots
//!   (8 bytes) at `o`.
//! * The per-code-point lookups (`ucd_props`, `ucd_decimal`, `ucd_ccc`, `ucd_lower_first`, `ucd_upper_first`,
//!   `ucd_is_cased`, `ucd_is_decimal`, `ucd_is_alnum`, `ucd_is_space`, `ucd_is_linebreak`) take `cp` in
//!   `0..=0x10FFFF` (the caller's precondition: Python's `chr` range) and NEVER fail: every result is a value.
//! * Every other export returns a non-negative value (a 0/1 boolean, a length, a count) or a negative LOUD failure,
//!   never a value.
//!   EXCEPTION, by value: [`ucd_decimal`] returns `-1` as the VALUE "no decimal digit" (CPython's
//!   `Py_UNICODE_TODECIMAL`), NOT [`ERR_UTF8`]. A lowering of `ucd_decimal` must never apply the generic
//!   `r < 0 -> error` rule to it. The failure codes of the other exports:
//!   [`ERR_UTF8`] the input is not well-formed UTF-8; [`ERR_SPACE`] an output buffer is shorter than the result (run
//!   the measuring export first); [`ERR_TOO_LONG`] a length does not fit in `i32`; [`ERR_ARG`] a bad selector (case
//!   op, normal form, case kind, strip mode), a misaligned code-point buffer, an output overlapping an input, or a
//!   null pointer with a non-zero length.
//! * Every length-changing operation is a measuring export (`*_len`, `*_count`, `nf_scratch_len`, `cps_len_utf8`)
//!   and a writing export (`*_into`, `nf_cps`, `put_cps`) over the SAME `pyths_ucd` function (R-U-W6).
//! * Selectors: case op `0` lower, `1` upper, `2` casefold, `3` title, `4` capitalize, `5` swapcase; normal form
//!   `0` NFC, `1` NFD, `2` NFKC, `3` NFKD; case kind `0` lower, `1` upper, `2` title, `3` fold; strip mode `0`
//!   `strip`, `1` `lstrip`, `2` `rstrip`.
//! * A pointer outside linear memory traps (loud). No export allocates, keeps state, or calls outside the unit.
#![no_std]
#![deny(warnings)]

use core::slice;

use pyths_ucd::{CaseKind, CaseOp, Error, Form, UCD};

pub const ERR_UTF8: i32 = -1;
pub const ERR_SPACE: i32 = -2;
pub const ERR_TOO_LONG: i32 = -3;
pub const ERR_ARG: i32 = -4;

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    // every panic path in the unit (a bounds check the data never reaches) is a trap: loud, never a value
    core::arch::wasm32::unreachable()
}

// ------------------------------------------------------------------------------------------------ the marshalling

fn err(e: Error) -> i32 {
    match e {
        Error::Utf8 { .. } => ERR_UTF8,
        Error::OutOfSpace => ERR_SPACE,
        Error::TooLong => ERR_TOO_LONG,
    }
}

fn len_i32(n: usize) -> i32 {
    i32::try_from(n).unwrap_or(ERR_TOO_LONG)
}

fn bool_i32(r: Result<bool, Error>) -> i32 {
    match r {
        Ok(b) => b as i32,
        Err(e) => err(e),
    }
}

fn usize_i32(r: Result<usize, Error>) -> i32 {
    match r {
        Ok(n) => len_i32(n),
        Err(e) => err(e),
    }
}

/// The byte range `[p, p + n)`, or `None` when it wraps or is a null pointer with a non-zero length.
fn span(p: u32, n: u32) -> Option<(u32, u32)> {
    if p == 0 && n != 0 {
        return None;
    }
    Some((p, p.checked_add(n)?))
}

fn disjoint(a: (u32, u32), b: (u32, u32)) -> bool {
    a.0 == a.1 || b.0 == b.1 || a.1 <= b.0 || b.1 <= a.0
}

/// # Safety
/// `[p, p + n)` lies in linear memory (an access outside it traps).
unsafe fn bytes<'a>(p: u32, n: u32) -> &'a [u8] {
    if n == 0 {
        &[]
    } else {
        slice::from_raw_parts(p as usize as *const u8, n as usize)
    }
}

/// # Safety
/// As [`bytes`]; no other live slice overlaps the range (the exports check it against their inputs).
unsafe fn bytes_mut<'a>(p: u32, n: u32) -> &'a mut [u8] {
    if n == 0 {
        &mut []
    } else {
        slice::from_raw_parts_mut(p as usize as *mut u8, n as usize)
    }
}

/// # Safety
/// As [`bytes`], for `n` code points at a 4-aligned `p`.
unsafe fn cps<'a>(p: u32, n: u32) -> &'a [u32] {
    if n == 0 {
        &[]
    } else {
        slice::from_raw_parts(p as usize as *const u32, n as usize)
    }
}

/// # Safety
/// As [`bytes_mut`], for `n` code points at a 4-aligned `p`.
unsafe fn cps_mut<'a>(p: u32, n: u32) -> &'a mut [u32] {
    if n == 0 {
        &mut []
    } else {
        slice::from_raw_parts_mut(p as usize as *mut u32, n as usize)
    }
}

/// A string input.
fn s_in(p: u32, n: u32) -> Option<(u32, u32)> {
    span(p, n)
}

/// A code-point buffer of `n` slots: 4-aligned, its byte range not wrapping.
fn cp_buf(p: u32, n: u32) -> Option<(u32, u32)> {
    if !p.is_multiple_of(4) {
        return None;
    }
    span(p, n.checked_mul(4)?)
}

fn case_op(op: u32) -> Option<CaseOp> {
    Some(match op {
        0 => CaseOp::Lower,
        1 => CaseOp::Upper,
        2 => CaseOp::Casefold,
        3 => CaseOp::Title,
        4 => CaseOp::Capitalize,
        5 => CaseOp::Swapcase,
        _ => return None,
    })
}

fn form(f: u32) -> Option<Form> {
    Some(match f {
        0 => Form::Nfc,
        1 => Form::Nfd,
        2 => Form::Nfkc,
        3 => Form::Nfkd,
        _ => return None,
    })
}

fn case_kind(k: u32) -> Option<CaseKind> {
    Some(match k {
        0 => CaseKind::Lower,
        1 => CaseKind::Upper,
        2 => CaseKind::Title,
        3 => CaseKind::Fold,
        _ => return None,
    })
}

/// Write `vals` into the code-point buffer `(o, cap)`: the count, or [`ERR_SPACE`] (nothing written).
///
/// # Safety
/// As [`cps_mut`].
unsafe fn put_u32s(vals: impl Iterator<Item = u32> + Clone, o: u32, cap: u32) -> i32 {
    let n = vals.clone().count();
    let Some(_) = cp_buf(o, cap) else {
        return ERR_ARG;
    };
    if n > cap as usize {
        return ERR_SPACE;
    }
    let out = cps_mut(o, n as u32);
    for (slot, v) in out.iter_mut().zip(vals) {
        *slot = v;
    }
    len_i32(n)
}

// ------------------------------------------------------------------------------------------------ per code point

#[no_mangle]
pub extern "C" fn ucd_props(cp: u32) -> u32 {
    pyths_ucd::props(cp)
}

/// `unicodedata.decimal(chr(cp), -1)` / `Py_UNICODE_TODECIMAL(cp)`: the digit `0..=9`, or `-1` for a cp with no
/// decimal value.
///
/// The `-1` is a VALUE, not an error: it equals [`ERR_UTF8`] numerically but means "no decimal digit". This is the
/// one export whose negative result is not a failure (the ABI header's exception); a per-cp lookup never fails.
#[no_mangle]
pub extern "C" fn ucd_decimal(cp: u32) -> i32 {
    pyths_ucd::decimal(cp)
}

#[no_mangle]
pub extern "C" fn ucd_ccc(cp: u32) -> u32 {
    pyths_ucd::ccc(cp)
}

/// The full case mapping of `cp` under case kind `kind` into `(o, cap)` code points: its length (1..=3).
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_case_full(cp: u32, kind: u32, o: u32, cap: u32) -> i32 {
    let Some(k) = case_kind(kind) else {
        return ERR_ARG;
    };
    let m = pyths_ucd::case_full(cp, k);
    put_u32s(m.as_slice().iter().copied(), o, cap)
}

/// The raw decomposition mapping of `cp` into `(o, cap)` code points: `0` when `cp` has none, else `1 + n` with
/// `o[0]` = 1 for a compatibility mapping (0 canonical) and `o[1..=n]` the mapping (not recursively decomposed).
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_decomp(cp: u32, o: u32, cap: u32) -> i32 {
    match UCD.decomposition(cp) {
        None => {
            if cp_buf(o, cap).is_none() {
                ERR_ARG
            } else {
                0
            }
        }
        Some((compat, m)) => {
            let it = core::iter::once(compat as u32).chain(
                m.chunks_exact(4)
                    .map(|b| u32::from_le_bytes([b[0], b[1], b[2], b[3]])),
            );
            put_u32s(it, o, cap)
        }
    }
}

// R-DEP-3 (requirements R-U-G7 r7): the regex engine's exports, by their Rust names

#[no_mangle]
pub extern "C" fn ucd_lower_first(cp: u32) -> u32 {
    pyths_ucd::lower_first(cp)
}

#[no_mangle]
pub extern "C" fn ucd_upper_first(cp: u32) -> u32 {
    pyths_ucd::upper_first(cp)
}

#[no_mangle]
pub extern "C" fn ucd_is_cased(cp: u32) -> i32 {
    pyths_ucd::is_cased(cp) as i32
}

/// `re._casefix._EXTRA_CASES[cp]` (in blob order) into `(o, cap)` code points: its length (0 for most cps).
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_casefix(cp: u32, o: u32, cap: u32) -> i32 {
    let f = pyths_ucd::casefix(cp);
    put_u32s((0..f.len()).filter_map(move |i| f.get(i)), o, cap)
}

#[no_mangle]
pub extern "C" fn ucd_is_decimal(cp: u32) -> i32 {
    pyths_ucd::is_decimal(cp) as i32
}

#[no_mangle]
pub extern "C" fn ucd_is_alnum(cp: u32) -> i32 {
    pyths_ucd::is_alnum(cp) as i32
}

#[no_mangle]
pub extern "C" fn ucd_is_space(cp: u32) -> i32 {
    pyths_ucd::is_space(cp) as i32
}

#[no_mangle]
pub extern "C" fn ucd_is_linebreak(cp: u32) -> i32 {
    pyths_ucd::is_linebreak(cp) as i32
}

// ------------------------------------------------------------------------------------------------ string predicates

macro_rules! predicate {
    ($($export:ident => $method:ident),* $(,)?) => {$(
        /// `str.` + the method of the same name, on the UTF-8 string `(p, n)`: 0/1.
        ///
        /// # Safety
        /// The ABI's buffer rules.
        #[no_mangle]
        pub unsafe extern "C" fn $export(p: u32, n: u32) -> i32 {
            if s_in(p, n).is_none() {
                return ERR_ARG;
            }
            bool_i32(UCD.$method(bytes(p, n)))
        }
    )*};
}

predicate! {
    ucd_isalpha => isalpha,
    ucd_isdecimal => isdecimal,
    ucd_isdigit => isdigit,
    ucd_isnumeric => isnumeric,
    ucd_isalnum => isalnum,
    ucd_isspace => isspace,
    ucd_isupper => isupper,
    ucd_islower => islower,
    ucd_istitle => istitle,
    ucd_isprintable => isprintable,
    ucd_isidentifier => isidentifier,
    ucd_isascii => isascii,
}

/// The pinned view-flag encoding (R-U-W4 (c)): `1` iff every byte is < 0x80, else `0`.
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_ascii_flag(p: u32, n: u32) -> i32 {
    if s_in(p, n).is_none() {
        return ERR_ARG;
    }
    pyths_ucd::ascii_flag(bytes(p, n)) as i32
}

/// The byte offset of the first ill-formed UTF-8 sequence of `(p, n)`, or `n` when the whole string is well formed.
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_utf8_valid_up_to(p: u32, n: u32) -> i32 {
    if s_in(p, n).is_none() {
        return ERR_ARG;
    }
    match pyths_ucd::utf8::validate(bytes(p, n)) {
        Ok(()) => len_i32(n as usize),
        Err(Error::Utf8 { valid_up_to }) => len_i32(valid_up_to),
        Err(e) => err(e),
    }
}

// ------------------------------------------------------------------------------------------------ length-changing

/// The exact UTF-8 length of case op `op` over `(p, n)` (the measuring pass).
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_case_len(op: u32, p: u32, n: u32) -> i32 {
    let (Some(op), Some(_)) = (case_op(op), s_in(p, n)) else {
        return ERR_ARG;
    };
    usize_i32(UCD.case_len(op, bytes(p, n)))
}

/// Case op `op` over `(p, n)` into `(o, cap)` bytes: the length written.
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_case_into(op: u32, p: u32, n: u32, o: u32, cap: u32) -> i32 {
    let (Some(op), Some(i), Some(w)) = (case_op(op), s_in(p, n), span(o, cap)) else {
        return ERR_ARG;
    };
    if !disjoint(i, w) {
        return ERR_ARG;
    }
    usize_i32(UCD.case_into(op, bytes(p, n), bytes_mut(o, cap)))
}

/// The exact length of the §3.4 digit/space transform of `(p, n)` (the measuring pass).
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_tnum_len(p: u32, n: u32) -> i32 {
    if s_in(p, n).is_none() {
        return ERR_ARG;
    }
    usize_i32(UCD.transform_numeric_len(bytes(p, n)))
}

/// The §3.4 digit/space transform of `(p, n)` into `(o, cap)` bytes: the length written.
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_tnum_into(p: u32, n: u32, o: u32, cap: u32) -> i32 {
    let (Some(i), Some(w)) = (s_in(p, n), span(o, cap)) else {
        return ERR_ARG;
    };
    if !disjoint(i, w) {
        return ERR_ARG;
    }
    usize_i32(UCD.transform_numeric_into(bytes(p, n), bytes_mut(o, cap)))
}

// ------------------------------------------------------------------------------------------------ whitespace

/// `strip()` (mode 0), `lstrip()` (1) or `rstrip()` (2) of `(p, n)`: writes the byte range `[start, end)` as two
/// code-point slots at `o` (4-aligned); `0`.
///
/// The output has no `cap` (the ABI header's one exception to `(ptr, cap)`): `o` must hold exactly 2 slots (8 bytes).
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_strip(mode: u32, p: u32, n: u32, o: u32) -> i32 {
    let (Some(i), Some(w)) = (s_in(p, n), cp_buf(o, 2)) else {
        return ERR_ARG;
    };
    if !disjoint(i, w) {
        return ERR_ARG;
    }
    let s = bytes(p, n);
    let r = match mode {
        0 => UCD.strip_bounds(s),
        1 => UCD.lstrip_bounds(s),
        2 => UCD.rstrip_bounds(s),
        _ => return ERR_ARG,
    };
    match r {
        Ok((a, z)) => {
            let out = cps_mut(o, 2);
            out[0] = a as u32;
            out[1] = z as u32;
            0
        }
        Err(e) => err(e),
    }
}

/// The number of fields of `(p, n).split()` (the measuring pass).
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_split_count(p: u32, n: u32) -> i32 {
    if s_in(p, n).is_none() {
        return ERR_ARG;
    }
    match UCD.split_whitespace(bytes(p, n)) {
        Ok(it) => len_i32(it.count()),
        Err(e) => err(e),
    }
}

/// The fields of `(p, n).split()` as `[start, end)` byte ranges, two slots each, into `(o, cap)` slots: the count.
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_split_into(p: u32, n: u32, o: u32, cap: u32) -> i32 {
    let (Some(i), Some(w)) = (s_in(p, n), cp_buf(o, cap)) else {
        return ERR_ARG;
    };
    if !disjoint(i, w) {
        return ERR_ARG;
    }
    match UCD.split_whitespace(bytes(p, n)) {
        Ok(it) => {
            let r = put_u32s(it.flat_map(|(a, z)| [a as u32, z as u32]), o, cap);
            if r < 0 {
                r
            } else {
                r / 2
            }
        }
        Err(e) => err(e),
    }
}

/// The number of lines of `(p, n).splitlines()` (the measuring pass).
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_lines_count(p: u32, n: u32) -> i32 {
    if s_in(p, n).is_none() {
        return ERR_ARG;
    }
    match UCD.splitlines(bytes(p, n)) {
        Ok(it) => len_i32(it.count()),
        Err(e) => err(e),
    }
}

/// The lines of `(p, n).splitlines()` as `(start, end, end_with_eol)`, three slots each (`keepends` takes `start..
/// end_with_eol`), into `(o, cap)` slots: the count.
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_lines_into(p: u32, n: u32, o: u32, cap: u32) -> i32 {
    let (Some(i), Some(w)) = (s_in(p, n), cp_buf(o, cap)) else {
        return ERR_ARG;
    };
    if !disjoint(i, w) {
        return ERR_ARG;
    }
    match UCD.splitlines(bytes(p, n)) {
        Ok(it) => {
            let r = put_u32s(
                it.flat_map(|(a, z, e)| [a as u32, z as u32, e as u32]),
                o,
                cap,
            );
            if r < 0 {
                r
            } else {
                r / 3
            }
        }
        Err(e) => err(e),
    }
}

// ------------------------------------------------------------------------------------------------ normalization

/// The scratch size (code points) of normal form `f` over `(p, n)`: the full decomposition's length.
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_nf_scratch_len(f: u32, p: u32, n: u32) -> i32 {
    let (Some(f), Some(_)) = (form(f), s_in(p, n)) else {
        return ERR_ARG;
    };
    usize_i32(UCD.nf_scratch_len(f, bytes(p, n)))
}

/// Normal form `f` of `(p, n)` as code points, computed in the scratch `(o, cap)` (at least `ucd_nf_scratch_len`
/// slots): the normalized length (its first slots hold the result).
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_nf_cps(f: u32, p: u32, n: u32, o: u32, cap: u32) -> i32 {
    let (Some(f), Some(i), Some(w)) = (form(f), s_in(p, n), cp_buf(o, cap)) else {
        return ERR_ARG;
    };
    if !disjoint(i, w) {
        return ERR_ARG;
    }
    usize_i32(UCD.normalize_cps(f, bytes(p, n), cps_mut(o, cap)))
}

/// The exact UTF-8 length of the code points `(c, k)` (the measuring pass of [`ucd_put_cps`]).
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_cps_len_utf8(c: u32, k: u32) -> i32 {
    if cp_buf(c, k).is_none() {
        return ERR_ARG;
    }
    usize_i32(pyths_ucd::Ucd::cps_len_utf8(cps(c, k)))
}

/// The code points `(c, k)` as UTF-8 into `(o, cap)` bytes: the length written.
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_put_cps(c: u32, k: u32, o: u32, cap: u32) -> i32 {
    let (Some(i), Some(w)) = (cp_buf(c, k), span(o, cap)) else {
        return ERR_ARG;
    };
    if !disjoint(i, w) {
        return ERR_ARG;
    }
    let mut out = pyths_ucd::sink::Write::new(bytes_mut(o, cap));
    match pyths_ucd::Ucd::put_cps(cps(c, k), &mut out) {
        Ok(()) => len_i32(out.len()),
        Err(e) => err(e),
    }
}

/// `unicodedata.is_normalized(f, (p, n))`, computed in the scratch `(o, cap)` (at least `ucd_nf_scratch_len`
/// slots): 0/1.
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_is_normalized(f: u32, p: u32, n: u32, o: u32, cap: u32) -> i32 {
    let (Some(f), Some(i), Some(w)) = (form(f), s_in(p, n), cp_buf(o, cap)) else {
        return ERR_ARG;
    };
    if !disjoint(i, w) {
        return ERR_ARG;
    }
    bool_i32(UCD.is_normalized(f, bytes(p, n), cps_mut(o, cap)))
}

// ------------------------------------------------------------------------------------------------ order

/// Code-point order of two well-formed UTF-8 strings (L-U1c: bytewise): `0` less, `1` equal, `2` greater (shifted by
/// one so that every negative result stays an error).
///
/// # Safety
/// The ABI's buffer rules.
#[no_mangle]
pub unsafe extern "C" fn ucd_cmp(a: u32, an: u32, b: u32, bn: u32) -> i32 {
    if s_in(a, an).is_none() || s_in(b, bn).is_none() {
        return ERR_ARG;
    }
    pyths_ucd::cmp(bytes(a, an), bytes(b, bn)) as i32 + 1
}
