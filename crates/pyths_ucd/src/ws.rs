//! §3.3 whitespace scanners over UTF-8: `strip`/`lstrip`/`rstrip` with no argument, `split()` with no separator
//! (the PROPS `space` bit, `isspace`), and `splitlines` (the PROPS `linebreak` bit, `\r\n` one boundary). They return
//! BYTE RANGES of the input (no new bytes), after validating the whole input.
use crate::{flag, utf8, Error, Ucd};

impl<'u> Ucd<'u> {
    /// `[start, end)` of `s.strip()`.
    pub fn strip_bounds(&self, s: &[u8]) -> Result<(usize, usize), Error> {
        utf8::validate(s)?;
        let a = self.lead_space(s);
        Ok((a, self.trail_space(s, a)))
    }

    /// `[start, len)` of `s.lstrip()`.
    pub fn lstrip_bounds(&self, s: &[u8]) -> Result<(usize, usize), Error> {
        utf8::validate(s)?;
        Ok((self.lead_space(s), s.len()))
    }

    /// `[0, end)` of `s.rstrip()`.
    pub fn rstrip_bounds(&self, s: &[u8]) -> Result<(usize, usize), Error> {
        utf8::validate(s)?;
        Ok((0, self.trail_space(s, 0)))
    }

    /// The first byte after the leading whitespace (on validated input).
    fn lead_space(&self, s: &[u8]) -> usize {
        let mut i = 0;
        while let Some((cp, n)) = utf8::decode_at(s, i) {
            if !self.has(cp, flag::SPACE) {
                break;
            }
            i += n;
        }
        i
    }

    /// The end of `s` without its trailing whitespace, never before `floor` (on validated input).
    fn trail_space(&self, s: &[u8], floor: usize) -> usize {
        let mut j = s.len();
        while j > floor {
            match utf8::decode_before(s, j) {
                Some((cp, start)) if self.has(cp, flag::SPACE) => j = start,
                _ => break,
            }
        }
        j
    }

    /// `s.split()`: the byte ranges of the maximal non-whitespace runs.
    pub fn split_whitespace<'s>(&self, s: &'s [u8]) -> Result<SplitWhitespace<'s, 'u>, Error> {
        utf8::validate(s)?;
        Ok(SplitWhitespace {
            ucd: *self,
            s,
            i: 0,
        })
    }

    /// `s.splitlines()`: `(start, end, end_with_eol)` per line (`keepends` takes `start..end_with_eol`).
    pub fn splitlines<'s>(&self, s: &'s [u8]) -> Result<Lines<'s, 'u>, Error> {
        utf8::validate(s)?;
        Ok(Lines {
            ucd: *self,
            s,
            i: 0,
        })
    }
}

/// The iterator of [`Ucd::split_whitespace`].
#[derive(Debug, Clone)]
pub struct SplitWhitespace<'s, 'u> {
    ucd: Ucd<'u>,
    s: &'s [u8],
    i: usize,
}

impl Iterator for SplitWhitespace<'_, '_> {
    type Item = (usize, usize);

    fn next(&mut self) -> Option<(usize, usize)> {
        let s = self.s;
        // skip whitespace
        while let Some((cp, n)) = utf8::decode_at(s, self.i) {
            if !self.ucd.has(cp, flag::SPACE) {
                break;
            }
            self.i += n;
        }
        if self.i >= s.len() {
            return None;
        }
        let start = self.i;
        while let Some((cp, n)) = utf8::decode_at(s, self.i) {
            if self.ucd.has(cp, flag::SPACE) {
                break;
            }
            self.i += n;
        }
        Some((start, self.i))
    }
}

/// The iterator of [`Ucd::splitlines`].
#[derive(Debug, Clone)]
pub struct Lines<'s, 'u> {
    ucd: Ucd<'u>,
    s: &'s [u8],
    i: usize,
}

impl Iterator for Lines<'_, '_> {
    type Item = (usize, usize, usize);

    fn next(&mut self) -> Option<(usize, usize, usize)> {
        let s = self.s;
        if self.i >= s.len() {
            return None;
        }
        let start = self.i;
        while let Some((cp, n)) = utf8::decode_at(s, self.i) {
            if self.ucd.has(cp, flag::LINEBREAK) {
                let end = self.i;
                let mut eol = self.i + n;
                if cp == 0x0D && s.get(eol) == Some(&0x0A) {
                    eol += 1;
                }
                self.i = eol;
                return Some((start, end, eol));
            }
            self.i += n;
        }
        self.i = s.len();
        Some((start, s.len(), s.len()))
    }
}
