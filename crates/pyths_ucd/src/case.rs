//! §3.2 casing over UTF-8 (`ucd_ref.UCD.lower/upper/casefold/title/capitalize/swapcase`): full, locale-independent
//! mappings, with CPython's Final_Sigma (`handle_capital_sigma`) as two code-point scans over the UTF-8 bytes: a
//! BACKWARD scan from the Σ (over bytes the walk has already validated) and a FORWARD scan after it. Each operation
//! is written once against a [`Sink`]: [`Measure`] gives the exact output length, [`Write`] fills a buffer of it.
use crate::sink::{Measure, Sink, Write};
use crate::{flag, utf8, CaseKind, Error, Ucd};

const SIGMA: u32 = 0x3A3;
const SMALL_SIGMA: u32 = 0x3C3;
const FINAL_SIGMA: u32 = 0x3C2;

/// The six length-changing casing operations.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CaseOp {
    Lower,
    Upper,
    Casefold,
    Title,
    Capitalize,
    Swapcase,
}

impl Ucd<'_> {
    /// `handle_capital_sigma` for the Σ whose UTF-8 starts at byte `at` (it is 2 bytes long).
    pub fn final_sigma(&self, s: &[u8], at: usize) -> u32 {
        // left: skip Case_Ignorable; the first other cp must exist and be Cased
        let mut j = at;
        let mut fin = false;
        while let Some((c, start)) = utf8::decode_before(s, j) {
            if !self.has(c, flag::CASE_IGNORABLE) {
                fin = self.has(c, flag::CASED);
                break;
            }
            j = start;
        }
        if fin {
            // right: skip Case_Ignorable; reach the end or a non-Cased cp
            let mut k = at + 2;
            loop {
                if k >= s.len() {
                    break;
                }
                match utf8::decode_at(s, k) {
                    Some((c, n)) if self.has(c, flag::CASE_IGNORABLE) => k += n,
                    Some((c, _)) => {
                        fin = !self.has(c, flag::CASED);
                        break;
                    }
                    // ill-formed ahead: the walk reports it; the value is discarded
                    None => break,
                }
            }
        }
        if fin {
            FINAL_SIGMA
        } else {
            SMALL_SIGMA
        }
    }

    #[inline]
    fn put_map<S: Sink + ?Sized>(&self, cp: u32, kind: CaseKind, out: &mut S) -> Result<(), Error> {
        for &c in self.case_full(cp, kind).as_slice() {
            out.put(c)?;
        }
        Ok(())
    }

    /// `lower_ucs4`: the full lowercase mapping, with Final_Sigma in the whole-string context.
    #[inline]
    fn put_lower<S: Sink + ?Sized>(
        &self,
        s: &[u8],
        at: usize,
        cp: u32,
        out: &mut S,
    ) -> Result<(), Error> {
        if cp == SIGMA {
            out.put(self.final_sigma(s, at))
        } else {
            self.put_map(cp, CaseKind::Lower, out)
        }
    }

    /// Run casing operation `op` over `s` into `out` (the ONE implementation of both passes).
    pub fn case_op<S: Sink + ?Sized>(
        &self,
        op: CaseOp,
        s: &[u8],
        out: &mut S,
    ) -> Result<(), Error> {
        let mut prev_cased = false;
        let mut first = true;
        utf8::each_cp(s, |at, cp| {
            match op {
                CaseOp::Lower => self.put_lower(s, at, cp, out)?,
                CaseOp::Upper => self.put_map(cp, CaseKind::Upper, out)?,
                CaseOp::Casefold => self.put_map(cp, CaseKind::Fold, out)?,
                CaseOp::Title => {
                    if prev_cased {
                        self.put_lower(s, at, cp, out)?;
                    } else {
                        self.put_map(cp, CaseKind::Title, out)?;
                    }
                    prev_cased = self.has(cp, flag::CASED);
                }
                CaseOp::Capitalize => {
                    if first {
                        self.put_map(cp, CaseKind::Title, out)?;
                    } else {
                        self.put_lower(s, at, cp, out)?;
                    }
                }
                CaseOp::Swapcase => {
                    let w = self.props(cp);
                    if w & flag::UPPER != 0 {
                        self.put_lower(s, at, cp, out)?;
                    } else if w & flag::LOWER != 0 {
                        self.put_map(cp, CaseKind::Upper, out)?;
                    } else {
                        out.put(cp)?;
                    }
                }
            }
            first = false;
            Ok(())
        })
    }

    /// The measuring pass: the exact UTF-8 length of `op(s)`.
    pub fn case_len(&self, op: CaseOp, s: &[u8]) -> Result<usize, Error> {
        let mut m = Measure::default();
        self.case_op(op, s, &mut m)?;
        Ok(m.bytes)
    }

    /// The writing pass into `out` (at least [`Ucd::case_len`] bytes); returns the length written.
    pub fn case_into(&self, op: CaseOp, s: &[u8], out: &mut [u8]) -> Result<usize, Error> {
        let mut w = Write::new(out);
        self.case_op(op, s, &mut w)?;
        Ok(w.len())
    }
}
