//! `pyths_numtext_wasm`: the wasm32 export surface of `pyths_numtext` (spec 22-10-26-lib-a4-string-subset, plan
//! A4-F F.1 / F.3, decision Q2).
//!
//! The ROOT of the `num` unit of the #534 blob (consumer `NUM`, the fourth range of the ONE layout map, XA4-2).
//! `scripts/crm/build_crm_blob.py` compiles `pyths_numtext` (an rlib) and this file (a `staticlib`, fat LTO) with the
//! pinned rustc and the recipe's `rustflags`, then links the archive with the SAME wasm-ld command as every other unit
//! (stack `[0, STACK_TOP)`, data at the NUM range's base, imported memory) into
//! `crates/pyths_codegen_wasm/src/crm/blob/num.wasm`. Every `num_*` function below is one entry of the unit in
//! `crm/layout.json`. This file is the only `unsafe` of the unit: it turns `(ptr, len)` pairs of linear memory into
//! slices and reads the request record, nothing else.
//!
//! ## The ABI (every parameter and result is an `i32`)
//!
//! * [`num_format`]`(req, out, cap) -> n`: the request record at `req` (32 bytes, `pyths_numtext::REQ_*`: the value,
//!   `kind | conv << 8`, the four packed spec words) is formatted; with `out == 0` nothing is written and `n` is the
//!   exact byte length (the MEASURE pass); otherwise the text is written to `[out, out + cap)` and `n` is its length
//!   (the codegen passes `cap = n` of the measure pass). A malformed record (an unknown kind, an unpackable spec, a
//!   `str` value that is not UTF-8) or `cap < n` is the loud `-1`: never a partial value. A `str` value is
//!   `u32 ptr` at `+0`, `u32 len` at `+4` (the bytes of a finished view, R-A4-1).
//! * [`num_parse_float`]`(p, n, scratch, out) -> 1 | 0`: `float(s)` of the ASCII text `[p, p + n)` (MU3's pre-pass
//!   first); `1` = the f64 is stored at `out` (8 bytes); `0` = CPython's `ValueError`. `scratch` is `n` writable
//!   bytes (the PEP 515 underscore copy; untouched without an underscore).
//! * [`num_parse_int`]`(p, n, base, out) -> 1 | 0 | -1 | -2`: `int(s, base)`; `1` = the i64 is stored at `out`;
//!   `0` = `ValueError` (invalid literal); `-1` = a valid literal outside i64 (the loud value-domain contract);
//!   `-2` = an invalid base.
//! * A pointer outside linear memory traps (loud). No export allocates, keeps state, or calls outside the unit.
//!
//! The V-A4-10 mutant blobs set `--cfg pyths_numtext_mutant="<name>"`; [`FAULTS`] is then that mutant, and in every
//! other build all-false (the library ignores it outside a mutant / test build).
#![no_std]
#![deny(warnings)]

use core::slice;

use pyths_numtext::fmt::{format_value, Faults, Value};
use pyths_numtext::parse::{parse_float, parse_int, IntError};
use pyths_numtext::sink::Sink;
use pyths_numtext::spec::{Kind, Spec};
use pyths_numtext::{REQ_KIND, REQ_SPEC, REQ_VALUE};

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    // every panic path in the unit (a bounds check the data never reaches) is a trap: loud, never a value
    core::arch::wasm32::unreachable()
}

const FAULTS: Faults = Faults {
    half_away: cfg!(pyths_numtext_mutant = "half_away"),
    seventeen_digit_repr: cfg!(pyths_numtext_mutant = "seventeen_digit_repr"),
    exp_threshold_1e21: cfg!(pyths_numtext_mutant = "exp_threshold_1e21"),
    byte_width: cfg!(pyths_numtext_mutant = "byte_width"),
};

unsafe fn rd32(p: u32) -> u32 {
    core::ptr::read_unaligned(p as usize as *const u32)
}

unsafe fn rd64(p: u32) -> u64 {
    core::ptr::read_unaligned(p as usize as *const u64)
}

/// The byte range `[p, p + n)`, or `None` when it wraps or is a null pointer with a non-zero length.
unsafe fn bytes<'a>(p: u32, n: u32) -> Option<&'a [u8]> {
    if n == 0 {
        return Some(&[]);
    }
    if p == 0 || p.checked_add(n).is_none() {
        return None;
    }
    Some(slice::from_raw_parts(p as usize as *const u8, n as usize))
}

unsafe fn bytes_mut<'a>(p: u32, n: u32) -> Option<&'a mut [u8]> {
    if n == 0 {
        return Some(&mut []);
    }
    if p == 0 || p.checked_add(n).is_none() {
        return None;
    }
    Some(slice::from_raw_parts_mut(p as usize as *mut u8, n as usize))
}

/// # Safety
/// `req` addresses a 32-byte request record in linear memory; `out` is 0 or `cap` writable bytes.
#[no_mangle]
pub unsafe extern "C" fn num_format(req: u32, out: u32, cap: u32) -> i32 {
    let kc = rd32(req.wrapping_add(REQ_KIND));
    let Some(kind) = Kind::from_u8((kc & 0xFF) as u8) else {
        return -1;
    };
    let conv = (kc >> 8) & 0xFF == 1;
    let w = [
        rd32(req.wrapping_add(REQ_SPEC)),
        rd32(req.wrapping_add(REQ_SPEC + 4)),
        rd32(req.wrapping_add(REQ_SPEC + 8)),
        rd32(req.wrapping_add(REQ_SPEC + 12)),
    ];
    let Some(spec) = Spec::unpack(w) else {
        return -1;
    };
    let raw = rd64(req.wrapping_add(REQ_VALUE));
    let v = match kind {
        Kind::Int => Value::Int(raw as i64),
        Kind::Float => Value::Float(f64::from_bits(raw)),
        Kind::Bool => Value::Bool(raw & 1 == 1),
        Kind::NoneK => Value::NoneV,
        Kind::Str => {
            let (p, n) = (raw as u32, (raw >> 32) as u32);
            match bytes(p, n) {
                Some(b) if core::str::from_utf8(b).is_ok() => Value::Str(b),
                _ => return -1,
            }
        }
    };
    if out == 0 {
        let mut m = Sink::measure();
        format_value(v, conv, &spec, FAULTS, &mut m);
        return i32::try_from(m.n).unwrap_or(-1);
    }
    let Some(buf) = bytes_mut(out, cap) else {
        return -1;
    };
    let mut wr = Sink::write(buf);
    format_value(v, conv, &spec, FAULTS, &mut wr);
    if wr.overflowed() {
        return -1;
    }
    i32::try_from(wr.n).unwrap_or(-1)
}

/// # Safety
/// `[p, p + n)` and `[scratch, scratch + n)` are linear memory; `out` addresses 8 writable bytes.
#[no_mangle]
pub unsafe extern "C" fn num_parse_float(p: u32, n: u32, scratch: u32, out: u32) -> i32 {
    let (Some(s), Some(sc)) = (bytes(p, n), bytes_mut(scratch, n)) else {
        return 0;
    };
    match parse_float(s, sc) {
        Some(x) => {
            core::ptr::write_unaligned(out as usize as *mut u64, x.to_bits());
            1
        }
        None => 0,
    }
}

/// # Safety
/// `[p, p + n)` is linear memory; `out` addresses 8 writable bytes.
#[no_mangle]
pub unsafe extern "C" fn num_parse_int(p: u32, n: u32, base: u32, out: u32) -> i32 {
    let Some(s) = bytes(p, n) else {
        return 0;
    };
    match parse_int(s, base) {
        Ok(v) => {
            core::ptr::write_unaligned(out as usize as *mut i64, v);
            1
        }
        Err(IntError::Invalid) => 0,
        Err(IntError::Overflow) => -1,
        Err(IntError::Base) => -2,
    }
}
