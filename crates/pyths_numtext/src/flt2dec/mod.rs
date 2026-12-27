//! Rust core's float -> decimal digit generation (`core::num::flt2dec`: Grisu with the exact Dragon4 fallback),
//! VENDORED from the pinned toolchain's rust-src by `scripts/vendor_flt2dec.py` (see `PROVENANCE.md`; decision Q2:
//! the digits come from Rust core's exact algorithms). `core::fmt` itself cannot be used: it reaches these routines
//! through `&mut dyn fmt::Write`, an indirect call the #534 splice mechanism refuses (S4).
//!
//! This file is first-party glue: the f64 decoder (`flt2dec/decoder.rs` + `RawFloat::integer_decode`, transliterated
//! for `f64`) and the three entry points the formatter uses. Every digit comes from [`grisu`] / [`dragon`].
#![allow(unsafe_code, dead_code, clippy::all, unused_imports)]

// the vendored upstream files (scripts/vendor_flt2dec.py --check byte-compares them): never reformatted
#[rustfmt::skip]
pub mod bignum;
#[rustfmt::skip]
pub mod diy_float;
#[rustfmt::skip]
pub mod dragon;
#[rustfmt::skip]
pub mod estimator;
#[rustfmt::skip]
pub mod grisu;
#[rustfmt::skip]
mod round_up;

use core::mem::MaybeUninit;

pub use round_up::{round_up, MAX_SIG_DIGITS};

/// Decoded unsigned finite value (`core::num::flt2dec::decoder::Decoded`): the value is `mant * 2^exp`, and every
/// number in `(mant - minus) * 2^exp ..= (mant + plus) * 2^exp` (inclusive iff `inclusive`) rounds to it.
#[derive(Copy, Clone, Debug, PartialEq, Eq)]
pub struct Decoded {
    pub mant: u64,
    pub minus: u64,
    pub plus: u64,
    pub exp: i16,
    pub inclusive: bool,
}

/// `core::num::flt2dec::decoder::decode` for a FINITE NON-ZERO `f64` (the caller handles 0, inf and nan).
pub fn decode(v: f64) -> Decoded {
    // RawFloat::integer_decode for f64
    let bits = v.to_bits();
    let mut exp: i16 = ((bits >> 52) & 0x7ff) as i16;
    let mant = if exp == 0 {
        (bits & 0xf_ffff_ffff_ffff) << 1
    } else {
        (bits & 0xf_ffff_ffff_ffff) | 0x10_0000_0000_0000
    };
    let subnormal = exp == 0;
    exp -= 1023 + 52;
    let even = (mant & 1) == 0;
    if subnormal {
        Decoded {
            mant,
            minus: 1,
            plus: 1,
            exp,
            inclusive: even,
        }
    } else if mant == 0x10_0000_0000_0000 {
        // the minimum normal mantissa: the lower neighbour is closer
        Decoded {
            mant: mant << 2,
            minus: 1,
            plus: 2,
            exp: exp - 2,
            inclusive: even,
        }
    } else {
        Decoded {
            mant: mant << 1,
            minus: 1,
            plus: 1,
            exp: exp - 1,
            inclusive: even,
        }
    }
}

/// The shortest round-trip digits of a finite non-zero `a`: `(digits, k)` with `a ~ 0.d1d2... * 10^k`.
///
/// `inline(never)` (both entries): each keeps its own bignum frames, so the caller's frame and the deepest path stay
/// under the ONE layout map's `CRM_need` (2560 B): `STACK_TOP` -- and with it every CRM / UCD blob byte -- unchanged.
#[inline(never)]
pub fn shortest<'a>(a: f64, buf: &'a mut [MaybeUninit<u8>]) -> (&'a [u8], i16) {
    grisu::format_shortest(&decode(a), buf)
}

/// The correctly rounded (round-half-even on the exact value) digits of a finite non-zero `a`, down to the digit
/// position `limit` (exclusive: `limit = -p` keeps `p` fraction digits), at most `buf.len()` of them. `(digits, k)`;
/// `k <= limit` means the value rounds to zero at that position (no digit).
#[inline(never)]
pub fn exact<'a>(a: f64, buf: &'a mut [MaybeUninit<u8>], limit: i16) -> (&'a [u8], i16) {
    grisu::format_exact(&decode(a), buf, limit)
}
