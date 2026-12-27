//! The engine's ONLY Unicode source (requirements 4.4, R-DEP-3): `pyths_ucd`'s regex exports, reached
//! * natively (`native` feature) as the crate's same-named functions, or
//! * in the wasm32 blob as `extern "C"` imports from the wasm import module `pyths_ucd` (the real export names of
//!   `crates/pyths_ucd/wasm/abi.rs`, `ucd_*`; `imports.txt` lists them; #534's splicer resolves them).
//!
//! `is_alpha` / `is_xid_start` / `is_xid_continue` / `is_printable` serve the parser's `str.isalpha()`,
//! `str.isidentifier()` and `dis`'s `repr()`: the same PROPS word, through `ucd_props`.

use crate::error::{ErrKind, SreError, Template};

/// The largest `re._casefix._EXTRA_CASES` set of the pinned table (TO-1: the casefix adapter's `cap`; 2 at 3.14.7,
/// checked against the blob's CASEFIX rows by `tests/pythscribe/regex/test_sre_engine.py`).
pub const CASEFIX_CAP: u32 = if cfg!(feature = "fault-casefix-cap1") {
    1
} else {
    2
};

/// `re._casefix._EXTRA_CASES[cp]` (empty for every other cp).
#[derive(Clone, Copy, Default)]
pub struct Fixes {
    buf: [u32; CASEFIX_CAP as usize],
    n: usize,
}

impl Fixes {
    #[inline]
    pub fn is_empty(&self) -> bool {
        self.n == 0
    }
    #[inline]
    pub fn as_slice(&self) -> &[u32] {
        &self.buf[..self.n]
    }
}

#[cfg(feature = "native")]
mod imp {
    pub fn lower_first(cp: u32) -> u32 {
        pyths_ucd::lower_first(cp)
    }
    pub fn upper_first(cp: u32) -> u32 {
        // C-43's planted wrong method: the SIMPLE uppercase mapping (no simple mapping for a special-cased cp)
        #[cfg(feature = "fault-c43-simple-upper")]
        if pyths_ucd::case_full(cp, pyths_ucd::CaseKind::Upper).len() > 1 {
            return cp;
        }
        pyths_ucd::upper_first(cp)
    }
    pub fn is_cased(cp: u32) -> bool {
        pyths_ucd::is_cased(cp)
    }
    /// The shape of `ucd_casefix(cp, out, cap)`: the count, or `-2` (`ERR_SPACE`, nothing written) when it does not fit.
    pub fn raw_casefix(cp: u32, out: &mut [u32]) -> i32 {
        let f = pyths_ucd::casefix(cp);
        if f.len() > out.len() {
            return -2;
        }
        for (i, slot) in out.iter_mut().enumerate().take(f.len()) {
            *slot = f.get(i).unwrap_or(0);
        }
        f.len() as i32
    }
    pub fn props(cp: u32) -> u32 {
        pyths_ucd::props(cp)
    }
    pub fn is_decimal(cp: u32) -> bool {
        pyths_ucd::is_decimal(cp)
    }
    pub fn is_alnum(cp: u32) -> bool {
        pyths_ucd::is_alnum(cp)
    }
    pub fn is_space(cp: u32) -> bool {
        pyths_ucd::is_space(cp)
    }
    pub fn is_linebreak(cp: u32) -> bool {
        pyths_ucd::is_linebreak(cp)
    }
    pub const ALPHA: u32 = pyths_ucd::flag::ALPHA;
    pub const PRINTABLE: u32 = pyths_ucd::flag::PRINTABLE;
    pub const IDENT_START: u32 = pyths_ucd::flag::IDENT_START;
    pub const IDENT_CONTINUE: u32 = pyths_ucd::flag::IDENT_CONTINUE;
}

#[cfg(not(feature = "native"))]
mod imp {
    #[link(wasm_import_module = "pyths_ucd")]
    extern "C" {
        fn ucd_lower_first(cp: u32) -> u32;
        fn ucd_upper_first(cp: u32) -> u32;
        fn ucd_is_cased(cp: u32) -> i32;
        fn ucd_casefix(cp: u32, o: u32, cap: u32) -> i32;
        fn ucd_props(cp: u32) -> u32;
        fn ucd_is_decimal(cp: u32) -> i32;
        fn ucd_is_alnum(cp: u32) -> i32;
        fn ucd_is_space(cp: u32) -> i32;
        fn ucd_is_linebreak(cp: u32) -> i32;
    }
    pub fn lower_first(cp: u32) -> u32 {
        // SAFETY: a pure import of the spliced UCD blob.
        unsafe { ucd_lower_first(cp) }
    }
    pub fn upper_first(cp: u32) -> u32 {
        // SAFETY: as above.
        unsafe { ucd_upper_first(cp) }
    }
    pub fn is_cased(cp: u32) -> bool {
        // SAFETY: as above.
        unsafe { ucd_is_cased(cp) != 0 }
    }
    /// `ucd_casefix(cp, out, cap)` (TO-1): the count, or `ERR_SPACE` (`-2`, nothing written) when it does not fit.
    pub fn raw_casefix(cp: u32, out: &mut [u32]) -> i32 {
        // SAFETY: `out` is `out.len()` u32 slots of this module's linear memory; the export writes at most `cap`.
        unsafe { ucd_casefix(cp, out.as_mut_ptr() as usize as u32, out.len() as u32) }
    }
    pub fn props(cp: u32) -> u32 {
        // SAFETY: as above.
        unsafe { ucd_props(cp) }
    }
    pub fn is_decimal(cp: u32) -> bool {
        // SAFETY: as above.
        unsafe { ucd_is_decimal(cp) != 0 }
    }
    pub fn is_alnum(cp: u32) -> bool {
        // SAFETY: as above.
        unsafe { ucd_is_alnum(cp) != 0 }
    }
    pub fn is_space(cp: u32) -> bool {
        // SAFETY: as above.
        unsafe { ucd_is_space(cp) != 0 }
    }
    pub fn is_linebreak(cp: u32) -> bool {
        // SAFETY: as above.
        unsafe { ucd_is_linebreak(cp) != 0 }
    }
    // pyths_ucd::flag (the PROPS bit layout of the pinned blob; checked against the crate by the native build).
    pub const ALPHA: u32 = 1 << 0;
    pub const PRINTABLE: u32 = 1 << 10;
    pub const IDENT_START: u32 = 1 << 11;
    pub const IDENT_CONTINUE: u32 = 1 << 12;
}

pub use imp::{is_alnum, is_cased, is_decimal, is_linebreak, is_space, lower_first, upper_first};

/// The casefix adapter (TO-1, TO-11): `ucd_casefix`'s output-buffer ABI behind the value the compiler reads. A negative
/// return (`ERR_SPACE`: the set does not fit `cap`) or a count above `cap` is a LOUD refusal, never a truncation.
pub fn casefix(cp: u32) -> Result<Fixes, SreError> {
    let mut f = Fixes::default();
    let n = imp::raw_casefix(cp, &mut f.buf);
    if n < 0 && cfg!(feature = "fault-casefix-ignore-neg") {
        return Ok(f);
    }
    if n < 0 || n as u32 > CASEFIX_CAP {
        return Err(SreError::new(
            ErrKind::NotImplementedError,
            Template::InternalCasefix,
        ));
    }
    f.n = n as usize;
    Ok(f)
}

/// `str.isalpha()` of one code point.
pub fn is_alpha(cp: u32) -> bool {
    imp::props(cp) & imp::ALPHA != 0
}
/// `str.isprintable()` of one code point (for `dis`'s `repr`).
pub fn is_printable(cp: u32) -> bool {
    imp::props(cp) & imp::PRINTABLE != 0
}
/// `PyUnicode_IsIdentifier` over code points: XID_Start (or `_`) then XID_Continue; no NFKC.
pub fn is_identifier(name: &[u32]) -> bool {
    if name.is_empty() {
        return false;
    }
    let mut first = true;
    for &cp in name {
        let bit = if first {
            imp::IDENT_START
        } else {
            imp::IDENT_CONTINUE
        };
        first = false;
        if imp::props(cp) & bit == 0 {
            return false;
        }
    }
    true
}

/// `_sre.ascii_iscased`.
pub fn ascii_is_cased(cp: u32) -> bool {
    cp < 128 && (cp as u8).is_ascii_alphabetic()
}
/// `_sre.ascii_tolower`.
pub fn ascii_lower(cp: u32) -> u32 {
    if cp < 128 {
        (cp as u8).to_ascii_lowercase() as u32
    } else {
        cp
    }
}
