//! The validating UTF-8 decoder (the shipped walker that Lean L-U1 models, requirements §8).
//!
//! * [`walk`] is ONE fused pass with a state machine: the expected continuation count, the accumulator, and the
//!   lower/upper bound for the next byte. It calls `f(start, cp)` as soon as a code point completes; in the start
//!   state a byte `< 0x80` is emitted directly without entering the state machine (the ASCII branch). It never builds
//!   a code-point list. Its rejection is Unicode Table 3-7 exactly: the second-byte bounds `E0 → A0..BF`,
//!   `ED → 80..9F` (no encoded surrogate), `F0 → 90..BF`, `F4 → 80..8F` (nothing above U+10FFFF), no `C0`/`C1`/`F5..FF`
//!   lead, no stray continuation, no truncated sequence. The first ill-formed sequence stops the walk with
//!   [`Error::Utf8`] (its start offset); the caller discards whatever `f` saw (the model's `none`).
//! * [`fast_or_walk`] is L-U1b's `fastOrWalk`: when the per-buffer ASCII flag is set, every byte is a code point and
//!   is emitted directly; otherwise [`walk`]. Every string operation of this crate calls it with the flag computed
//!   from the buffer it reads ([`ascii_flag`]), never a flag a caller supplies.
//! * [`decode_at`] / [`decode_before`] are the single-code-point steps the contextual scans (Final_Sigma) use; both
//!   run the same [`Decoder`] as [`walk`], so there is one decoding rule.
use crate::Error;

/// `1` iff every byte is `< 0x80` (R-U-W4 (b): `1` = KNOWN_ASCII, every other value walks).
#[inline]
pub fn ascii_flag(bs: &[u8]) -> u32 {
    let mut m = 0u8;
    for &b in bs {
        m |= b;
    }
    (m < 0x80) as u32
}

/// The walker's state between bytes.
#[derive(Debug, Clone, Copy)]
pub struct Decoder {
    need: u8,
    acc: u32,
    lo: u8,
    hi: u8,
}

/// One step of the state machine.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Step {
    /// A code point completed with this byte.
    Emit(u32),
    /// More continuation bytes are expected.
    More,
    /// This byte cannot continue (or start) a well-formed sequence.
    Invalid,
}

impl Decoder {
    pub const START: Decoder = Decoder {
        need: 0,
        acc: 0,
        lo: 0x80,
        hi: 0xBF,
    };

    /// Is the decoder between code points?
    #[inline]
    pub fn at_start(&self) -> bool {
        self.need == 0
    }

    /// Feed one byte (Table 3-7).
    #[inline]
    pub fn push(&mut self, b: u8) -> Step {
        if self.need == 0 {
            if b < 0x80 {
                return Step::Emit(b as u32);
            }
            let (need, acc, lo, hi) = match b {
                0xC2..=0xDF => (1, (b & 0x1F) as u32, 0x80, 0xBF),
                0xE0 => (2, 0, 0xA0, 0xBF),
                0xE1..=0xEC | 0xEE..=0xEF => (2, (b & 0x0F) as u32, 0x80, 0xBF),
                0xED => (2, 0x0D, 0x80, 0x9F),
                0xF0 => (3, 0, 0x90, 0xBF),
                0xF1..=0xF3 => (3, (b & 0x07) as u32, 0x80, 0xBF),
                0xF4 => (3, 0x04, 0x80, 0x8F),
                _ => return Step::Invalid,
            };
            *self = Decoder { need, acc, lo, hi };
            return Step::More;
        }
        if b < self.lo || b > self.hi {
            return Step::Invalid;
        }
        self.acc = (self.acc << 6) | (b & 0x3F) as u32;
        self.need -= 1;
        self.lo = 0x80;
        self.hi = 0xBF;
        if self.need == 0 {
            Step::Emit(self.acc)
        } else {
            Step::More
        }
    }
}

/// The fused walker: `f(start_byte_offset, cp)` for every code point, in order; the first ill-formed sequence (or an
/// `Err` from `f`) stops it.
#[inline]
pub fn walk<F: FnMut(usize, u32) -> Result<(), Error>>(bs: &[u8], mut f: F) -> Result<(), Error> {
    let mut d = Decoder::START;
    let mut start = 0usize;
    for (i, &b) in bs.iter().enumerate() {
        if d.at_start() {
            if b < 0x80 {
                f(i, b as u32)?;
                continue;
            }
            start = i;
        }
        match d.push(b) {
            Step::Emit(cp) => f(start, cp)?,
            Step::More => {}
            Step::Invalid => return Err(Error::Utf8 { valid_up_to: start }),
        }
    }
    if d.at_start() {
        Ok(())
    } else {
        Err(Error::Utf8 { valid_up_to: start })
    }
}

/// L-U1b's `fastOrWalk`: with the flag set every byte is its own code point; otherwise [`walk`].
#[inline]
pub fn fast_or_walk<F: FnMut(usize, u32) -> Result<(), Error>>(
    ascii: bool,
    bs: &[u8],
    mut f: F,
) -> Result<(), Error> {
    if ascii {
        for (i, &b) in bs.iter().enumerate() {
            f(i, b as u32)?;
        }
        Ok(())
    } else {
        walk(bs, f)
    }
}

/// The per-buffer decision every operation makes: the flag computed from `bs` itself.
#[inline]
pub fn each_cp<F: FnMut(usize, u32) -> Result<(), Error>>(bs: &[u8], f: F) -> Result<(), Error> {
    fast_or_walk(ascii_flag(bs) == 1, bs, f)
}

/// Is `bs` well-formed UTF-8?
#[inline]
pub fn validate(bs: &[u8]) -> Result<(), Error> {
    each_cp(bs, |_, _| Ok(()))
}

/// The code point starting at byte `i` and its byte length, or `None` (ill-formed or `i` at the end).
#[inline]
pub fn decode_at(bs: &[u8], i: usize) -> Option<(u32, usize)> {
    let mut d = Decoder::START;
    let mut j = i;
    while j < bs.len() {
        match d.push(bs[j]) {
            Step::Emit(cp) => return Some((cp, j + 1 - i)),
            Step::More => j += 1,
            Step::Invalid => return None,
        }
    }
    None
}

/// The code point that ENDS at byte `i` (exclusive) and its start offset, or `None`. `bs[..i]` must be well-formed
/// (every caller has already walked it).
#[inline]
pub fn decode_before(bs: &[u8], i: usize) -> Option<(u32, usize)> {
    if i == 0 || i > bs.len() {
        return None;
    }
    let mut s = i - 1;
    let lowest = i.saturating_sub(4);
    while s > lowest && bs[s] & 0xC0 == 0x80 {
        s -= 1;
    }
    match decode_at(bs, s) {
        Some((cp, n)) if s + n == i => Some((cp, s)),
        _ => None,
    }
}

/// The UTF-8 length of a scalar value (1..=4).
#[inline]
pub const fn len_utf8(cp: u32) -> usize {
    if cp < 0x80 {
        1
    } else if cp < 0x800 {
        2
    } else if cp < 0x10000 {
        3
    } else {
        4
    }
}

/// Encode `cp` into `out` (which has room for [`len_utf8`] bytes); returns the length. A surrogate or a value above
/// U+10FFFF never reaches here (no table maps a scalar value to one; asserted by the exhaustive tests).
#[inline]
pub fn encode(cp: u32, out: &mut [u8]) -> usize {
    if cp < 0x80 {
        out[0] = cp as u8;
        1
    } else if cp < 0x800 {
        out[0] = 0xC0 | (cp >> 6) as u8;
        out[1] = 0x80 | (cp & 0x3F) as u8;
        2
    } else if cp < 0x10000 {
        out[0] = 0xE0 | (cp >> 12) as u8;
        out[1] = 0x80 | ((cp >> 6) & 0x3F) as u8;
        out[2] = 0x80 | (cp & 0x3F) as u8;
        3
    } else {
        out[0] = 0xF0 | (cp >> 18) as u8;
        out[1] = 0x80 | ((cp >> 12) & 0x3F) as u8;
        out[2] = 0x80 | ((cp >> 6) & 0x3F) as u8;
        out[3] = 0x80 | (cp & 0x3F) as u8;
        4
    }
}
