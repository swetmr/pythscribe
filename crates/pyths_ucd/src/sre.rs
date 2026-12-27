//! The regex engine's exports (requirements R-U-G7 r7, the regex spec's R-DEP-3): exactly what CPython's `_sre`
//! reads, from the SAME records as the rest of this crate (no second table, no new bytes).
//!
//! | export | CPython | JS twin (`runtime/src/ucd.js`) |
//! |---|---|---|
//! | [`lower_first`] | `_sre.unicode_tolower` = `_PyUnicode_ToLowercase` = the FIRST cp of the full lowercase mapping | `__ucdSimpleLower` |
//! | [`upper_first`] | `ord(chr(cp).upper()[0])`: the first cp of the full uppercase mapping (never UnicodeData's simple field: `ß` → `S`) | `__ucdSimpleUpper` |
//! | [`is_cased`] | `_sre.unicode_iscased`: `lower1(cp) != cp or upper1(cp) != cp` (NOT the PROPS Cased bit) | `__ucdIsCased` |
//! | [`casefix`] | `re._casefix._EXTRA_CASES[cp]` (the `CASEFIX` sub-table, inside `UCD_PIN.sha256`) | `__ucdCasefix` |
//! | [`is_decimal`] | `CATEGORY_UNI_DIGIT` = `Py_UNICODE_ISDECIMAL` = `str.isdecimal` | `__ucdIsdecimal` |
//! | [`is_alnum`] | `Py_UNICODE_ISALNUM` = `str.isalnum` (the engine adds `_` for `\w`) | `__ucdIsalnum` |
//! | [`is_space`] | `CATEGORY_UNI_SPACE` = `Py_UNICODE_ISSPACE` = `str.isspace` | `__ucdIsspace` |
//! | [`is_linebreak`] | `CATEGORY_UNI_LINEBREAK` = `Py_UNICODE_ISLINEBREAK` (the `splitlines` boundaries) | `__ucdIsLinebreakUnit` |
//!
//! No helper here calls a function outside `pyths_ucd` (#534 A2: SRE → UCD is the one admitted cross-consumer edge,
//! INTO this crate).
use crate::{flag, CaseKind, Casefix, UCD};

#[inline]
pub fn lower_first(cp: u32) -> u32 {
    UCD.case_full(cp, CaseKind::Lower).first()
}

#[inline]
pub fn upper_first(cp: u32) -> u32 {
    UCD.case_full(cp, CaseKind::Upper).first()
}

#[inline]
pub fn is_cased(cp: u32) -> bool {
    lower_first(cp) != cp || upper_first(cp) != cp
}

#[inline]
pub fn casefix(cp: u32) -> Casefix<'static> {
    UCD.casefix(cp)
}

#[inline]
pub fn is_decimal(cp: u32) -> bool {
    UCD.has(cp, flag::DECIMAL)
}

#[inline]
pub fn is_alnum(cp: u32) -> bool {
    UCD.has(cp, flag::ALNUM)
}

#[inline]
pub fn is_space(cp: u32) -> bool {
    UCD.has(cp, flag::SPACE)
}

#[inline]
pub fn is_linebreak(cp: u32) -> bool {
    UCD.has(cp, flag::LINEBREAK)
}
