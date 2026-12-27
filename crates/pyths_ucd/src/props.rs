//! §3.1 predicates over UTF-8 (`ucd_ref.UCD.is*`, i.e. CPython's `unicode_is*_impl`). Each one walks the WHOLE
//! buffer, so ill-formed input is always [`Error::Utf8`] (never an early `False` that hides it).
use crate::{flag, utf8, Error, Ucd};

impl Ucd<'_> {
    /// Every cp has one of `bits`; the empty string gives `empty`.
    fn all_bits(&self, s: &[u8], bits: u32, empty: bool) -> Result<bool, Error> {
        let mut ok = true;
        let mut n = 0usize;
        utf8::each_cp(s, |_, cp| {
            n += 1;
            if ok && self.props(cp) & bits == 0 {
                ok = false;
            }
            Ok(())
        })?;
        Ok(if n == 0 { empty } else { ok })
    }

    pub fn isalpha(&self, s: &[u8]) -> Result<bool, Error> {
        self.all_bits(s, flag::ALPHA, false)
    }

    pub fn isdecimal(&self, s: &[u8]) -> Result<bool, Error> {
        self.all_bits(s, flag::DECIMAL, false)
    }

    pub fn isdigit(&self, s: &[u8]) -> Result<bool, Error> {
        self.all_bits(s, flag::DIGIT, false)
    }

    pub fn isnumeric(&self, s: &[u8]) -> Result<bool, Error> {
        self.all_bits(s, flag::NUMERIC, false)
    }

    /// `Py_UNICODE_ISALNUM` per cp: alpha, decimal, digit or numeric.
    pub fn isalnum(&self, s: &[u8]) -> Result<bool, Error> {
        self.all_bits(s, flag::ALNUM, false)
    }

    pub fn isspace(&self, s: &[u8]) -> Result<bool, Error> {
        self.all_bits(s, flag::SPACE, false)
    }

    /// The empty string is printable.
    pub fn isprintable(&self, s: &[u8]) -> Result<bool, Error> {
        self.all_bits(s, flag::PRINTABLE, true)
    }

    /// Table-free; still validates.
    pub fn isascii(&self, s: &[u8]) -> Result<bool, Error> {
        utf8::validate(s)?;
        Ok(utf8::ascii_flag(s) == 1)
    }

    /// `upper` selects `isupper` (else `islower`): one cp answers its own bit; otherwise >= 1 cased cp of the kind
    /// and none of the opposite kind or titlecase.
    fn is_case(&self, s: &[u8], want: u32, against: u32) -> Result<bool, Error> {
        let mut n = 0usize;
        let mut first = 0u32;
        let (mut cased, mut bad) = (false, false);
        utf8::each_cp(s, |_, cp| {
            n += 1;
            let w = self.props(cp);
            if n == 1 {
                first = w;
            }
            if w & against != 0 {
                bad = true;
            } else if w & want != 0 {
                cased = true;
            }
            Ok(())
        })?;
        Ok(match n {
            0 => false,
            1 => first & want != 0,
            _ => !bad && cased,
        })
    }

    pub fn isupper(&self, s: &[u8]) -> Result<bool, Error> {
        self.is_case(s, flag::UPPER, flag::LOWER | flag::TITLE)
    }

    pub fn islower(&self, s: &[u8]) -> Result<bool, Error> {
        self.is_case(s, flag::LOWER, flag::UPPER | flag::TITLE)
    }

    /// `unicode_istitle_impl`.
    pub fn istitle(&self, s: &[u8]) -> Result<bool, Error> {
        let mut n = 0usize;
        let mut first = 0u32;
        let (mut cased, mut prev, mut bad) = (false, false, false);
        utf8::each_cp(s, |_, cp| {
            n += 1;
            let w = self.props(cp);
            if n == 1 {
                first = w;
            }
            if bad {
                return Ok(());
            }
            if w & (flag::UPPER | flag::TITLE) != 0 {
                if prev {
                    bad = true;
                }
                prev = true;
                cased = true;
            } else if w & flag::LOWER != 0 {
                if !prev {
                    bad = true;
                }
                prev = true;
                cased = true;
            } else {
                prev = false;
            }
            Ok(())
        })?;
        Ok(match n {
            0 => false,
            1 => first & (flag::TITLE | flag::UPPER) != 0,
            _ => !bad && cased,
        })
    }

    /// `PyUnicode_IsIdentifier`: XID_Start (or `_`) then XID_Continue; no NFKC (requirements §3.1).
    pub fn isidentifier(&self, s: &[u8]) -> Result<bool, Error> {
        let mut n = 0usize;
        let mut ok = true;
        utf8::each_cp(s, |_, cp| {
            let bit = if n == 0 {
                flag::IDENT_START
            } else {
                flag::IDENT_CONTINUE
            };
            n += 1;
            if ok && self.props(cp) & bit == 0 {
                ok = false;
            }
            Ok(())
        })?;
        Ok(n > 0 && ok)
    }
}
