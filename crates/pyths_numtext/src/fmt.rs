//! `format(x, spec)` / `str(x)` / `repr(x)` of `int` (i64), `bool`, `float`, `None` and `str`, equal to CPython.
//!
//! The digits of a float come ONLY from Rust core's `flt2dec` (decision Q2; vendored, `crate::flt2dec`): the shortest
//! round-trip digits (Grisu, Dragon4 fallback) for `repr`, and the correctly rounded digits at a precision
//! (round-half-even on the exact binary value) for `f` / `e` / `g` / `%`. The digits are then laid out exactly as
//! CPython does (`Python/pystrtod.c` `format_float_short`, `Python/formatter_unicode.c` `calc_number_widths` /
//! `fill_number`, `Objects/unicodeobject.c` `_PyUnicode_InsertThousandsGrouping`), streamed into the sink.

use crate::sink::Sink;
use crate::spec::Spec;

/// A value to format.
#[derive(Debug, Clone, Copy)]
pub enum Value<'a> {
    Int(i64),
    Float(f64),
    Bool(bool),
    /// UTF-8 bytes of a `str` (valid UTF-8: the view invariant R-A4-1)
    Str(&'a [u8]),
    NoneV,
}

/// The test-only mutants of V-A4-10's paired negative controls. They are READ only in a `cfg(test)` build or a
/// mutant blob build (`--cfg pyths_numtext_mutant="<name>"`); a product build ignores them entirely.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Faults {
    /// ties at a `f` / `%` precision rounded away from zero
    pub half_away: bool,
    /// `repr(float)` with 17 significant digits instead of the shortest round trip
    pub seventeen_digit_repr: bool,
    /// `repr(float)` switches to the exponent form at 1e21 (JS) instead of 1e16
    pub exp_threshold_1e21: bool,
    /// a `str` width / precision counted in UTF-8 bytes
    pub byte_width: bool,
}

impl Faults {
    pub const NONE: Faults = Faults {
        half_away: false,
        seventeen_digit_repr: false,
        exp_threshold_1e21: false,
        byte_width: false,
    };
}

// (a `--cfg pyths_numtext_mutant="<name>"` sets the key-value pair only, never the bare name: every value is listed)
#[cfg(any(
    test,
    pyths_numtext_mutant = "half_away",
    pyths_numtext_mutant = "seventeen_digit_repr",
    pyths_numtext_mutant = "exp_threshold_1e21",
    pyths_numtext_mutant = "byte_width"
))]
#[inline(always)]
fn on(x: bool) -> bool {
    x
}
#[cfg(not(any(
    test,
    pyths_numtext_mutant = "half_away",
    pyths_numtext_mutant = "seventeen_digit_repr",
    pyths_numtext_mutant = "exp_threshold_1e21",
    pyths_numtext_mutant = "byte_width"
)))]
#[inline(always)]
fn on(_: bool) -> bool {
    false
}

/// `format(v, spec)`; with `conv`, `format(str(v), spec)` (an f-string `!s` / `!r` of an int / float / bool / None:
/// their `str` and `repr` are the same text).
pub fn format_value(v: Value<'_>, conv: bool, spec: &Spec, faults: Faults, out: &mut Sink<'_>) {
    if conv {
        // the str of an int / float / bool / None is at most 24 bytes (a 32-byte buffer, never truncated)
        let mut b = [0u8; 32];
        let mut w = Sink::write(&mut b);
        format_plain(v, &Spec::default(), faults, &mut w);
        let n = w.n.min(32);
        format_str(&b[..n], spec, faults, out);
        return;
    }
    format_plain(v, spec, faults, out);
}

/// `format(v, spec)` without a conversion.
#[inline(never)]
fn format_plain(v: Value<'_>, spec: &Spec, faults: Faults, out: &mut Sink<'_>) {
    match v {
        Value::Int(i) => format_int(i, spec, faults, out),
        Value::Float(x) => format_float(x, spec, faults, out),
        Value::Bool(b) => {
            if *spec == Spec::default() {
                out.put_slice(if b { b"True" } else { b"False" });
            } else {
                // bool inherits int.__format__: a non-empty spec formats the int
                format_int(i64::from(b), spec, faults, out);
            }
        }
        Value::Str(s) => format_str(s, spec, faults, out),
        Value::NoneV => out.put_slice(b"None"),
    }
}

// ------------------------------------------------------------------------------------------------ str

/// `format(s, spec)` (`format_string_internal`): precision truncates, width pads, both in CODE POINTS.
pub fn format_str(s: &[u8], spec: &Spec, faults: Faults, out: &mut Sink<'_>) {
    let byte_width = on(faults.byte_width);
    let units = |b: &[u8]| -> usize {
        if byte_width {
            b.len()
        } else {
            b.iter().filter(|&&x| x & 0xC0 != 0x80).count()
        }
    };
    let mut body = s;
    if let Some(p) = spec.precision {
        let p = p as usize;
        if byte_width {
            body = &s[..p.min(s.len())];
        } else {
            // the byte offset of code point p
            let mut cps = 0usize;
            let mut cut = s.len();
            for (i, &b) in s.iter().enumerate() {
                if b & 0xC0 != 0x80 {
                    if cps == p {
                        cut = i;
                        break;
                    }
                    cps += 1;
                }
            }
            body = &s[..cut];
        }
    }
    let len = units(body);
    let width = spec.width.map_or(0, |w| w as usize);
    let total = width.max(len);
    let pad = total - len;
    let (l, r) = match spec.align.unwrap_or(b'<') {
        b'>' => (pad, 0),
        b'^' => (pad / 2, pad - pad / 2),
        _ => (0, pad),
    };
    let fill = spec.fill.unwrap_or(' ');
    out.put_n(fill, l);
    out.put_slice(body);
    out.put_n(fill, r);
}

// ------------------------------------------------------------------------------------------------ the number layout

/// The body of a number: its integer digits and its remainder (fraction digits, exponent, `%`), each streamed.
/// STATIC dispatch only (generics, never `dyn`): an indirect call would put a function table in the unit, which the
/// #534 splice mechanism refuses (S4).
trait Body {
    fn int_digits<F: FnMut(u8)>(&self, f: &mut F);
    fn remainder<F: FnMut(u8)>(&self, f: &mut F);
}

/// One number, laid out as CPython's `calc_number_widths` + `fill_number`:
/// `<lpadding> <sign> <prefix> <spadding> <grouped digits> <decimal> <remainder> <rpadding>`.
#[allow(clippy::too_many_arguments)]
fn emit_number(
    spec: &Spec,
    neg: bool,
    prefix: &[u8],
    n_digits: usize,
    has_decimal: bool,
    n_remainder: usize,
    group: Option<(u8, usize)>,
    body: &impl Body,
    out: &mut Sink<'_>,
) {
    let sign: Option<u8> = match spec.sign {
        Some(b'+') => Some(if neg { b'-' } else { b'+' }),
        Some(b' ') => Some(if neg { b'-' } else { b' ' }),
        _ => neg.then_some(b'-'),
    };
    let n_sign = usize::from(sign.is_some());
    let non_digit = n_sign + prefix.len() + usize::from(has_decimal) + n_remainder;
    let width = spec.width.map(|w| w as i64).unwrap_or(-1);
    let fill = spec.fill.unwrap_or(' ');
    let align = spec.align.unwrap_or(b'>');
    let min_width = if fill == '0' && align == b'=' {
        width - non_digit as i64
    } else {
        0
    };
    // _PyUnicode_InsertThousandsGrouping (count only): the virtual digit string = zeros + digits
    let (zeros, grouped) = if n_digits == 0 {
        (0usize, 0usize)
    } else {
        grouping_count(n_digits as i64, min_width, group.map(|g| g.1 as i64))
    };
    let mut lpad = 0usize;
    let mut spad = 0usize;
    let mut rpad = 0usize;
    let n_padding = width - (non_digit + grouped) as i64;
    if n_padding > 0 {
        let n = n_padding as usize;
        match align {
            b'<' => rpad = n,
            b'^' => {
                lpad = n / 2;
                rpad = n - lpad;
            }
            b'=' => spad = n,
            _ => lpad = n,
        }
    }
    out.put_n(fill, lpad);
    if let Some(s) = sign {
        out.put(s);
    }
    out.put_slice(prefix);
    out.put_n(fill, spad);
    // the grouped digits: V = zeros + n_digits chars, a separator before char i (i > 0) when (V - i) % g == 0
    let v = zeros + n_digits;
    let mut i = 0usize;
    {
        let mut put = |c: u8| {
            if let Some((sep, g)) = group {
                if i > 0 && (v - i).is_multiple_of(g) {
                    out.put(sep);
                }
            }
            out.put(c);
            i += 1;
        };
        for _ in 0..zeros {
            put(b'0');
        }
        body.int_digits(&mut put);
    }
    if has_decimal {
        out.put(b'.');
    }
    body.remainder(&mut |b| out.put(b));
    out.put_n(fill, rpad);
}

/// `(leading zeros, grouped char count)` of `n_digits` digits padded to `min_width` (separators counted), in groups
/// of `g` (`None`: no grouping) -- `_PyUnicode_InsertThousandsGrouping`'s counting loop.
fn grouping_count(n_digits: i64, mut min_width: i64, g: Option<i64>) -> (usize, usize) {
    let Some(g) = g else {
        let l = n_digits.max(min_width).max(1);
        return ((l - n_digits).max(0) as usize, l as usize);
    };
    let mut remaining = n_digits;
    let mut count = 0i64;
    let mut zeros = 0i64;
    let mut use_sep = false;
    loop {
        let l = g.min(remaining.max(min_width).max(1));
        let nz = (l - remaining).max(0);
        let nc = remaining.min(l).max(0);
        count += i64::from(use_sep) + nz + nc;
        zeros += nz;
        use_sep = true;
        remaining -= nc;
        min_width -= l;
        if remaining <= 0 && min_width <= 0 {
            break;
        }
        min_width -= 1;
    }
    (zeros as usize, count as usize)
}

// ------------------------------------------------------------------------------------------------ int

struct IntBody {
    digits: [u8; 64],
    n: usize,
}

impl Body for IntBody {
    fn int_digits<F: FnMut(u8)>(&self, f: &mut F) {
        for &d in &self.digits[64 - self.n..] {
            f(d);
        }
    }
    fn remainder<F: FnMut(u8)>(&self, _: &mut F) {}
}

/// `format(i, spec)` (`format_long_internal`; a float presentation goes through `float(i)`).
pub fn format_int(i: i64, spec: &Spec, faults: Faults, out: &mut Sink<'_>) {
    let ty = spec.ty;
    if matches!(ty, Some(b'e' | b'E' | b'f' | b'F' | b'g' | b'G' | b'%')) {
        // int.__format__ with a float presentation: float(i), round-to-nearest-even (= CPython for an i64)
        return format_float(i as f64, spec, faults, out);
    }
    let (radix, upper, prefix): (u64, bool, &[u8]) = match ty {
        Some(b'b') => (2, false, b"0b"),
        Some(b'o') => (8, false, b"0o"),
        Some(b'x') => (16, false, b"0x"),
        Some(b'X') => (16, true, b"0X"),
        _ => (10, false, b""),
    };
    let mut m = i.unsigned_abs();
    let mut body = IntBody {
        digits: [0; 64],
        n: 0,
    };
    loop {
        let d = (m % radix) as u8;
        let c = if d < 10 {
            b'0' + d
        } else if upper {
            b'A' + d - 10
        } else {
            b'a' + d - 10
        };
        body.n += 1;
        body.digits[64 - body.n] = c;
        m /= radix;
        if m == 0 {
            break;
        }
    }
    let group = spec.grouping.map(|g| (g, if radix == 10 { 3 } else { 4 }));
    let prefix = if spec.alt { prefix } else { b"" };
    emit_number(spec, i < 0, prefix, body.n, false, 0, group, &body, out);
}

// ------------------------------------------------------------------------------------------------ float

/// The digit buffer: `k + p <= 309 + MAX_PRECISION` digits of a `f` presentation, `p + 1 <= MAX_PRECISION + 1` of an
/// `e` / `g` one (the compile-time caps of `spec::MAX_PRECISION` keep every request inside it).
const DIG_BUF: usize = 309 + crate::spec::MAX_PRECISION as usize + 8;

/// `0.d1 d2 ... dn * 10^k` (CPython's `decpt` is `k`), the digits borrowed from the caller's buffer; `n == 0` =
/// the value rounded to zero at the requested position.
#[derive(Clone, Copy)]
struct Digits<'a> {
    d: &'a [u8],
    k: i32,
}

impl Digits<'_> {
    fn at(&self, i: i64) -> u8 {
        if i >= 0 && (i as usize) < self.d.len() {
            self.d[i as usize]
        } else {
            b'0'
        }
    }
}

type Buf = [core::mem::MaybeUninit<u8>; DIG_BUF];

const ZEROS: [u8; DIG_BUF] = [b'0'; DIG_BUF];

/// The shortest round-trip digits (CPython `'r'` mode / dtoa mode 0); zero is `"0"` at `k = 1` (dtoa's).
fn shortest_digits(a: f64, buf: &mut Buf) -> Digits<'_> {
    if a == 0.0 {
        return Digits { d: b"0", k: 1 };
    }
    let (d, k) = crate::flt2dec::shortest(a, &mut buf[..crate::flt2dec::MAX_SIG_DIGITS]);
    Digits { d, k: i32::from(k) }
}

/// `n >= 1` correctly rounded significant digits (dtoa mode 2); zero is `n` zeros at `k = 1`.
fn sig_digits(a: f64, n: usize, buf: &mut Buf) -> Digits<'_> {
    let n = n.clamp(1, DIG_BUF);
    if a == 0.0 {
        return Digits {
            d: &ZEROS[..n],
            k: 1,
        };
    }
    let (d, k) = crate::flt2dec::exact(a, &mut buf[..n], i16::MIN);
    Digits { d, k: i32::from(k) }
}

/// The correctly rounded digits down to `10^-p` (dtoa mode 3).
fn fixed_digits(a: f64, p: usize, buf: &mut Buf) -> Digits<'_> {
    if a == 0.0 {
        return Digits { d: b"", k: 1 };
    }
    let limit = -(p.min(0x7fff) as i16);
    let (d, k) = crate::flt2dec::exact(a, &mut buf[..], limit);
    if i32::from(k) <= i32::from(limit) {
        Digits { d: b"", k: 1 }
    } else {
        Digits { d, k: i32::from(k) }
    }
}

/// One float body: the digits laid out in fixed (`exp == None`) or exponent form.
struct FloatBody<'a> {
    d: Digits<'a>,
    /// fixed form: the integer part is the digits before the decimal point (at least one `0`); exponent form: one
    /// mantissa digit
    exp: Option<i32>,
    /// the number of fraction digits written (after the `g`-mode trailing-zero strip)
    frac_keep: usize,
    /// a synthetic `0` fraction digit (`Py_DTSF_ADD_DOT_0`)
    dot0: bool,
    upper: bool,
    pct: bool,
}

impl FloatBody<'_> {
    /// the digit index of the first fraction digit
    fn frac_start(&self) -> i64 {
        match self.exp {
            Some(_) => 1,
            None => i64::from(self.d.k),
        }
    }
    fn int_len(&self) -> usize {
        match self.exp {
            Some(_) => 1,
            None => self.d.k.max(1) as usize,
        }
    }
    fn exp_len(&self) -> usize {
        self.exp
            .map_or(0, |x| 2 + digits10(x.unsigned_abs()).max(2))
    }
    fn remainder_len(&self) -> usize {
        self.frac_keep + usize::from(self.dot0) + self.exp_len() + usize::from(self.pct)
    }
    /// trailing zeros among the first `frac` fraction digits
    fn trailing_zeros(&self, frac: usize) -> usize {
        let s = self.frac_start();
        let mut z = 0;
        while z < frac && self.d.at(s + (frac - 1 - z) as i64) == b'0' {
            z += 1;
        }
        z
    }
}

fn digits10(mut v: u32) -> usize {
    let mut n = 1;
    while v >= 10 {
        v /= 10;
        n += 1;
    }
    n
}

impl Body for FloatBody<'_> {
    fn int_digits<F: FnMut(u8)>(&self, f: &mut F) {
        match self.exp {
            Some(_) => f(self.d.at(0)),
            None => {
                if self.d.k <= 0 {
                    f(b'0');
                } else {
                    for i in 0..self.d.k {
                        f(self.d.at(i64::from(i)));
                    }
                }
            }
        }
    }
    fn remainder<F: FnMut(u8)>(&self, f: &mut F) {
        let s = self.frac_start();
        for j in 0..self.frac_keep {
            f(self.d.at(s + j as i64));
        }
        if self.dot0 {
            f(b'0');
        }
        if let Some(x) = self.exp {
            f(if self.upper { b'E' } else { b'e' });
            f(if x < 0 { b'-' } else { b'+' });
            let m = x.unsigned_abs();
            if m < 10 {
                f(b'0');
            }
            let mut buf = [0u8; 10];
            let mut n = 0;
            let mut v = m;
            loop {
                buf[n] = b'0' + (v % 10) as u8;
                n += 1;
                v /= 10;
                if v == 0 {
                    break;
                }
            }
            for j in (0..n).rev() {
                f(buf[j]);
            }
        }
        if self.pct {
            f(b'%');
        }
    }
}

struct TextBody(&'static [u8], bool);

impl Body for TextBody {
    fn int_digits<F: FnMut(u8)>(&self, _: &mut F) {}
    fn remainder<F: FnMut(u8)>(&self, f: &mut F) {
        for &b in self.0 {
            f(b);
        }
        if self.1 {
            f(b'%');
        }
    }
}

/// `format(x, spec)` (`format_float_internal` + `format_float_short`).
#[inline(never)]
pub fn format_float(x: f64, spec: &Spec, faults: Faults, out: &mut Sink<'_>) {
    let mut ty = spec.ty;
    let mut precision = spec.precision.map(|p| p as usize);
    let mut add_dot_0 = false;
    let mut val = x;
    let mut pct = false;
    if ty.is_none() {
        // the omitted type: repr(x) without a precision, else 'g' with at least one fraction digit
        add_dot_0 = true;
        ty = Some(if precision.is_none() { b'r' } else { b'g' });
    }
    if ty == Some(b'%') {
        val *= 100.0; // CPython: `val *= 100` BEFORE the 'f' formatting (an f64 multiply)
        ty = Some(b'f');
        pct = true;
    }
    let ty = ty.unwrap_or(b'r');
    let upper = matches!(ty, b'E' | b'F' | b'G');
    let low = ty.to_ascii_lowercase();
    if low != b'r' && precision.is_none() {
        precision = Some(6);
    }
    let group = spec.grouping.map(|g| (g, 3usize));
    if val.is_nan() || val.is_infinite() {
        // CPython ignores the sign of a nan
        let neg = val.is_infinite() && val < 0.0;
        let text: &'static [u8] = match (val.is_nan(), upper) {
            (true, false) => b"nan",
            (true, true) => b"NAN",
            (false, false) => b"inf",
            (false, true) => b"INF",
        };
        let body = TextBody(text, pct);
        return emit_number(
            spec,
            neg,
            b"",
            0,
            false,
            3 + usize::from(pct),
            group,
            &body,
            out,
        );
    }
    let neg = val.is_sign_negative();
    let mut a = val.abs();
    let alt = spec.alt;
    let mut buf: Buf = [core::mem::MaybeUninit::uninit(); DIG_BUF];
    let mut body = match low {
        b'f' => {
            let p = precision.unwrap_or(6);
            if on(faults.half_away) && p <= 22 {
                let s = pow10(p);
                let r = round_half_away(a * s) / s;
                if r.is_finite() {
                    a = r;
                }
            }
            FloatBody {
                d: fixed_digits(a, p, &mut buf),
                exp: None,
                frac_keep: p,
                dot0: false,
                upper,
                pct,
            }
        }
        b'e' => {
            let p = precision.unwrap_or(6);
            let d = sig_digits(a, p + 1, &mut buf);
            let k = d.k;
            FloatBody {
                d,
                exp: Some(k - 1),
                frac_keep: p,
                dot0: false,
                upper,
                pct,
            }
        }
        b'g' => {
            let p = precision.unwrap_or(6).max(1);
            let d = sig_digits(a, p, &mut buf);
            let decpt = d.k;
            let limit = if add_dot_0 { p as i32 - 1 } else { p as i32 };
            let use_exp = decpt <= -4 || decpt > limit;
            let k = d.k;
            let mut b = FloatBody {
                d,
                exp: use_exp.then_some(k - 1),
                frac_keep: 0,
                dot0: false,
                upper,
                pct,
            };
            // p significant digits: (p - 1) after the mantissa digit, or (p - decpt) after a fixed point
            let frac = if use_exp {
                p - 1
            } else {
                (p as i32 - decpt).max(0) as usize
            };
            b.frac_keep = if alt {
                frac
            } else {
                frac - b.trailing_zeros(frac)
            };
            b.dot0 = !use_exp && add_dot_0 && b.frac_keep == 0 && !alt;
            b
        }
        _ => repr_body(a, faults, &mut buf),
    };
    body.upper = upper;
    let has_decimal = body.frac_keep > 0 || body.dot0 || alt;
    let int_len = body.int_len();
    emit_number(
        spec,
        neg,
        b"",
        int_len,
        has_decimal,
        body.remainder_len(),
        group,
        &body,
        out,
    );
}

/// `repr(a)` of a non-negative finite `a` ('r' mode: shortest digits; the exponent form iff `decpt <= -4 or decpt >
/// 16`; `.0` on an integral fixed form).
fn repr_body(a: f64, faults: Faults, buf: &mut Buf) -> FloatBody<'_> {
    let (d, hi) = if on(faults.seventeen_digit_repr) {
        let mut d = sig_digits(a, 17, buf);
        while d.d.len() > 1 && d.d[d.d.len() - 1] == b'0' {
            d.d = &d.d[..d.d.len() - 1];
        }
        (d, 17)
    } else {
        (
            shortest_digits(a, buf),
            if on(faults.exp_threshold_1e21) {
                21
            } else {
                16
            },
        )
    };
    let decpt = d.k;
    let n = d.d.len() as i32;
    if decpt <= -4 || decpt > hi {
        FloatBody {
            frac_keep: (n - 1).max(0) as usize,
            exp: Some(decpt - 1),
            d,
            dot0: false,
            upper: false,
            pct: false,
        }
    } else {
        let frac = (n - decpt).max(0) as usize;
        FloatBody {
            frac_keep: frac,
            exp: None,
            d,
            dot0: frac == 0,
            upper: false,
            pct: false,
        }
    }
}

fn pow10(p: usize) -> f64 {
    let mut s = 1.0;
    for _ in 0..p {
        s *= 10.0;
    }
    s
}

/// round half away from zero (only the `half_away` mutant uses it)
fn round_half_away(v: f64) -> f64 {
    let t = v as i128 as f64; // trunc (|v| < 1e22 < 2^127)
    let d = v - t;
    if d >= 0.5 {
        t + 1.0
    } else if d <= -0.5 {
        t - 1.0
    } else {
        t
    }
}
