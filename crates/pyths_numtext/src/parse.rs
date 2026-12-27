//! F.3: the decimal->binary half of the ONE codec unit (D-A9), for MU3's `float(s)` / `int(s, base)` lowerings
//! (MU3 owns the lowering and the Unicode pre-pass `_PyUnicode_TransformDecimalAndSpaceToASCII`; this is the ASCII
//! grammar after it). The binary value comes from Rust `core`'s exact `str::parse::<f64>` (dec2flt: Eisel-Lemire
//! with the big-decimal fallback); the grammar is CPython's, checked here first.

/// CPython's whitespace of `float()` / `int()` on ASCII input: `Py_ISSPACE` (measured on 3.14.7: U+001C..U+001F,
/// which `str.isspace()` accepts, are NOT stripped: `float('\x1c1')` and `int('\x1c1')` raise).
pub fn is_space(b: u8) -> bool {
    matches!(b, b' ' | b'\t' | b'\n' | b'\r' | 0x0b | 0x0c)
}

/// PEP 515 underscores (`_Py_string_to_number_with_underscores`): an `_` only between two digits; copies the
/// digits-and-the-rest into `scratch` and returns its used prefix, or `None` (invalid / an embedded NUL / a scratch
/// shorter than the input). Without an underscore the input itself is returned.
fn strip_underscores<'a>(s: &'a [u8], scratch: &'a mut [u8]) -> Option<&'a [u8]> {
    if !s.contains(&b'_') {
        return Some(s);
    }
    if scratch.len() < s.len() {
        return None;
    }
    let mut n = 0usize;
    let mut prev = 0u8;
    for &c in s {
        if c == 0 {
            return None;
        }
        if c == b'_' {
            if !prev.is_ascii_digit() {
                return None;
            }
        } else {
            if prev == b'_' && !c.is_ascii_digit() {
                return None;
            }
            scratch[n] = c;
            n += 1;
        }
        prev = c;
    }
    if prev == b'_' {
        return None;
    }
    Some(&scratch[..n])
}

fn trim(s: &[u8]) -> &[u8] {
    let mut a = 0;
    let mut b = s.len();
    while a < b && is_space(s[a]) {
        a += 1;
    }
    while b > a && is_space(s[b - 1]) {
        b -= 1;
    }
    &s[a..b]
}

fn eq_ci(s: &[u8], w: &[u8]) -> bool {
    s.len() == w.len() && s.iter().zip(w).all(|(a, b)| a.to_ascii_lowercase() == *b)
}

/// `float(s)` on the ASCII grammar: `None` = CPython's `ValueError`. `scratch` must be at least `s.len()` bytes when
/// `s` holds an `_` (the PEP 515 copy).
pub fn parse_float(s: &[u8], scratch: &mut [u8]) -> Option<f64> {
    if !s.is_ascii() || s.contains(&0) {
        return None;
    }
    let t = trim(strip_underscores(s, scratch)?);
    if t.is_empty() {
        return None;
    }
    let (neg, body) = match t[0] {
        b'-' => (true, &t[1..]),
        b'+' => (false, &t[1..]),
        _ => (false, t),
    };
    if eq_ci(body, b"inf") || eq_ci(body, b"infinity") {
        return Some(if neg {
            f64::NEG_INFINITY
        } else {
            f64::INFINITY
        });
    }
    if eq_ci(body, b"nan") {
        // `_Py_parse_inf_or_nan`: negate ? -fabs(Py_NAN) : fabs(Py_NAN)
        let n = f64::from_bits(0x7ff8_0000_0000_0000);
        return Some(if neg { -n } else { n });
    }
    // the `_Py_dg_strtod` grammar: (D+ [. D*] | . D+) [(e|E) [+|-] D+]
    let mut i = 0usize;
    let d0 = i;
    while i < body.len() && body[i].is_ascii_digit() {
        i += 1;
    }
    let mut mant = i - d0;
    if i < body.len() && body[i] == b'.' {
        i += 1;
        let f0 = i;
        while i < body.len() && body[i].is_ascii_digit() {
            i += 1;
        }
        mant += i - f0;
    }
    if mant == 0 {
        return None;
    }
    if i < body.len() && (body[i] == b'e' || body[i] == b'E') {
        i += 1;
        if i < body.len() && (body[i] == b'+' || body[i] == b'-') {
            i += 1;
        }
        let e0 = i;
        while i < body.len() && body[i].is_ascii_digit() {
            i += 1;
        }
        if i == e0 {
            return None;
        }
    }
    if i != body.len() {
        return None;
    }
    let text = core::str::from_utf8(t).ok()?;
    text.parse::<f64>().ok()
}

/// Why `int(s, base)` fails.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum IntError {
    /// CPython's `ValueError` (invalid literal)
    Invalid,
    /// CPython's `ValueError` for the base (`int() arg 2 must be >= 2 and <= 36`)
    Base,
    /// a valid literal whose value is outside i64 (CPython returns it; the WASM value domain is i64: a LOUD contract)
    Overflow,
}

fn digit_value(c: u8) -> u32 {
    match c {
        b'0'..=b'9' => u32::from(c - b'0'),
        b'a'..=b'z' => u32::from(c - b'a') + 10,
        b'A'..=b'Z' => u32::from(c - b'A') + 10,
        _ => 99,
    }
}

/// `int(s, base)` on the ASCII grammar (`PyLong_FromString`).
pub fn parse_int(s: &[u8], base: u32) -> Result<i64, IntError> {
    if (base != 0 && base < 2) || base > 36 {
        return Err(IntError::Base);
    }
    if !s.is_ascii() || s.contains(&0) {
        return Err(IntError::Invalid);
    }
    let mut p = 0usize;
    while p < s.len() && is_space(s[p]) {
        p += 1;
    }
    let mut neg = false;
    if p < s.len() && s[p] == b'+' {
        p += 1;
    } else if p < s.len() && s[p] == b'-' {
        p += 1;
        neg = true;
    }
    let at = |k: usize| s.get(k).copied().unwrap_or(0);
    let mut base = base;
    let mut error_if_nonzero = false;
    if base == 0 {
        if at(p) != b'0' {
            base = 10;
        } else {
            match at(p + 1) {
                b'x' | b'X' => base = 16,
                b'o' | b'O' => base = 8,
                b'b' | b'B' => base = 2,
                _ => {
                    error_if_nonzero = true;
                    base = 10;
                }
            }
        }
    }
    if at(p) == b'0'
        && ((base == 16 && matches!(at(p + 1), b'x' | b'X'))
            || (base == 8 && matches!(at(p + 1), b'o' | b'O'))
            || (base == 2 && matches!(at(p + 1), b'b' | b'B')))
    {
        p += 2;
        if at(p) == b'_' {
            p += 1; // one underscore allowed after the prefix
        }
    }
    // long_from_string_base: digits with single underscores between them
    let start = p;
    let mut prev = 0u8;
    let mut ndigits = 0usize;
    let mut mag: u64 = 0;
    let mut over = false;
    let mut nonzero = false;
    while p < s.len() && (digit_value(s[p]) < base || s[p] == b'_') {
        let c = s[p];
        if c == b'_' {
            if prev == b'_' || p == start {
                return Err(IntError::Invalid);
            }
        } else {
            ndigits += 1;
            let d = u64::from(digit_value(c));
            nonzero |= d != 0;
            match mag
                .checked_mul(u64::from(base))
                .and_then(|m| m.checked_add(d))
            {
                Some(m) => mag = m,
                None => over = true,
            }
        }
        prev = c;
        p += 1;
    }
    if prev == b'_' || ndigits == 0 {
        return Err(IntError::Invalid);
    }
    while p < s.len() && is_space(s[p]) {
        p += 1;
    }
    if p != s.len() {
        return Err(IntError::Invalid);
    }
    if error_if_nonzero && nonzero {
        return Err(IntError::Invalid);
    }
    let limit = if neg { 1u64 << 63 } else { (1u64 << 63) - 1 };
    if over || mag > limit {
        return Err(IntError::Overflow);
    }
    Ok(if neg {
        (mag as i64).wrapping_neg()
    } else {
        mag as i64
    })
}
