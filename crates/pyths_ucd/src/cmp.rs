//! §3.5 on the WASM path: `str` order is code-point order, and on well-formed UTF-8 lexicographic BYTE order is
//! code-point order (Lean L-U1c), so the comparator compares bytes. A WASM kernel never holds a lone surrogate
//! (R-U-W5), which is the only case where UTF-8 cannot carry a CPython string.
use core::cmp::Ordering;

/// Code-point order of two well-formed UTF-8 strings (lexicographic on bytes).
#[inline]
pub fn cmp(a: &[u8], b: &[u8]) -> Ordering {
    a.cmp(b)
}
