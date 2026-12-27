//! THE format-spec grammar of the WASM formatting lowering (requirements R-A4-40 / R-A4-41 / R-A4-60).
//!
//! [`Spec::parse`] is CPython's `parse_internal_render_format_spec` (Python/formatter_unicode.c) restricted to the
//! grammar every supported minor (3.10-3.14) accepts identically:
//! `[[fill]align][sign]['#']['0'][width][grouping][.precision][type]`. The 3.11+ `z` option and the 3.14+
//! fraction grouping (`.3,f`) are not part of it, so they fail to parse (refused, D-A6). [`Spec::check`] is the
//! per-operand-type validation of `format_long_internal` / `format_float_internal` / `format_string_internal` /
//! `object.__format__`: a spec CPython would reject for the operand's static type is refused at compile time, so a
//! spec that reaches the codec is always valid for its operand. Both are called by the compiler (the hir typer and
//! the codegen) and the packed form ([`Spec::pack`] / [`Spec::unpack`]) is what the codec reads at run time: ONE
//! grammar, compile time and run time.

/// The static kind of a formatted operand.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum Kind {
    Int = 0,
    Float = 1,
    Bool = 2,
    Str = 3,
    NoneK = 4,
}

impl Kind {
    pub fn from_u8(k: u8) -> Option<Kind> {
        Some(match k {
            0 => Kind::Int,
            1 => Kind::Float,
            2 => Kind::Bool,
            3 => Kind::Str,
            4 => Kind::NoneK,
            _ => return None,
        })
    }
}

/// The largest width (and `str` precision) the lowering admits (R-A4-31: the output size is bounded loudly at compile
/// time; a larger literal is refused and runs on CPython).
pub const MAX_FIELD: u32 = 10_000;
/// The largest precision of a NUMBER presentation the lowering admits: the codec's digit buffer holds `309 +
/// MAX_PRECISION` digits (a larger literal is refused, `TooLarge`, and runs on CPython).
pub const MAX_PRECISION: u32 = 100;

/// A parsed format spec. `None` = not given.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Spec {
    /// the fill character, when given explicitly OR set by the `0` flag (CPython's `fill_char`)
    pub fill: Option<char>,
    /// `<` `>` `^` `=`, when given explicitly OR set to `=` by the `0` flag of a numeric operand
    pub align: Option<u8>,
    /// `+` `-` ` `
    pub sign: Option<u8>,
    /// `#`
    pub alt: bool,
    /// the `0` flag was present (CPython applies it only when no fill was given)
    pub zero: bool,
    pub width: Option<u32>,
    /// `,` or `_`
    pub grouping: Option<u8>,
    pub precision: Option<u32>,
    pub ty: Option<u8>,
}

/// Why a spec is refused (the compiler names it in its `str-form-not-admitted` reason).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Refusal {
    /// CPython rejects the spec text itself (`ValueError` at run time), or it uses a form outside the 3.10-3.14
    /// common grammar (`z`, fraction grouping, a non-ASCII width digit)
    Grammar,
    /// CPython rejects the spec for this operand type (`ValueError` / `TypeError` at run time)
    Type,
    /// a presentation outside the admitted subset (`n` is locale-dependent; `c`)
    Presentation,
    /// width or precision above [`MAX_FIELD`]
    TooLarge,
}

fn is_align(c: char) -> bool {
    matches!(c, '<' | '>' | '^' | '=')
}

impl Spec {
    /// Parse `text` (the literal text after `:`). `numeric` = the operand is a number (CPython's
    /// `default_align == '>'`, which decides whether the `0` flag also sets `=` alignment, 3.10+ rule).
    pub fn parse(text: &str, numeric: bool) -> Result<Spec, Refusal> {
        let mut sp = Spec::default();
        let collected = ArrayChars::new(text);
        let n = collected.len();
        let at = |i: usize| collected.get(i);
        let mut pos = 0usize;
        // [[fill]align]
        if n - pos >= 2 && at(pos + 1).is_some_and(is_align) {
            sp.fill = at(pos);
            sp.align = at(pos + 1).map(|c| c as u8);
            pos += 2;
        } else if n - pos >= 1 && at(pos).is_some_and(is_align) {
            sp.align = at(pos).map(|c| c as u8);
            pos += 1;
        }
        let fill_specified = sp.fill.is_some();
        let align_specified = sp.align.is_some();
        // [sign]
        if let Some(c @ ('+' | '-' | ' ')) = at(pos) {
            sp.sign = Some(c as u8);
            pos += 1;
        }
        // ['#']
        if at(pos) == Some('#') {
            sp.alt = true;
            pos += 1;
        }
        // ['0'] (backwards-compatible zero padding)
        if !fill_specified && at(pos) == Some('0') {
            sp.zero = true;
            sp.fill = Some('0');
            if !align_specified && numeric {
                sp.align = Some(b'=');
            }
            pos += 1;
        }
        // [width]
        let (w, used) = integer(&collected, pos)?;
        if used > 0 {
            sp.width = Some(w);
            pos += used;
        }
        // [grouping]
        if at(pos) == Some(',') {
            sp.grouping = Some(b',');
            pos += 1;
        }
        if at(pos) == Some('_') {
            if sp.grouping.is_some() {
                return Err(Refusal::Grammar); // "Cannot specify both ',' and '_'."
            }
            sp.grouping = Some(b'_');
            pos += 1;
        }
        if at(pos) == Some(',') && sp.grouping == Some(b'_') {
            return Err(Refusal::Grammar);
        }
        // [.precision]
        if at(pos) == Some('.') {
            pos += 1;
            let (p, used) = integer(&collected, pos)?;
            if used == 0 {
                return Err(Refusal::Grammar); // "Format specifier missing precision"
            }
            sp.precision = Some(p);
            pos += used;
        }
        // [type]: at most one character remains
        match n - pos {
            0 => {}
            1 => {
                let c = at(pos).unwrap_or('\0');
                if !c.is_ascii() || c == 'z' {
                    // a non-ASCII type is "Unknown format code" for every operand; a lone `z` is the 3.11+
                    // negative-zero option (3.10 rejects it), outside the common grammar
                    return Err(Refusal::Grammar);
                }
                sp.ty = Some(c as u8);
            }
            _ => return Err(Refusal::Grammar), // "Invalid format specifier"
        }
        // the type-independent grouping validation (PEP 378 / PEP 515)
        if let Some(g) = sp.grouping {
            match sp.ty {
                None | Some(b'd' | b'e' | b'f' | b'g' | b'E' | b'G' | b'%' | b'F') => {}
                Some(b'b' | b'o' | b'x' | b'X') if g == b'_' => {}
                _ => return Err(Refusal::Grammar), // "Cannot specify ',' with 'x'."
            }
        }
        if sp.width.is_some_and(|w| w > MAX_FIELD) || sp.precision.is_some_and(|p| p > MAX_FIELD) {
            return Err(Refusal::TooLarge);
        }
        Ok(sp)
    }

    /// Is the spec valid for an operand of `kind` (CPython's per-type validation), and in the admitted subset?
    pub fn check(&self, kind: Kind) -> Result<(), Refusal> {
        match kind {
            Kind::NoneK => {
                // object.__format__: a non-empty spec is a TypeError
                if *self != Spec::default() {
                    return Err(Refusal::Type);
                }
            }
            Kind::Str => {
                if self.sign.is_some()
                    || self.alt
                    || self.align == Some(b'=')
                    || self.grouping.is_some()
                {
                    return Err(Refusal::Type);
                }
                match self.ty {
                    None | Some(b's') => {}
                    _ => return Err(Refusal::Type),
                }
            }
            Kind::Int | Kind::Bool => match self.ty {
                None | Some(b'd' | b'b' | b'o' | b'x' | b'X') => {
                    if self.precision.is_some() {
                        return Err(Refusal::Type); // "Precision not allowed in integer format specifier"
                    }
                }
                Some(b'e' | b'E' | b'f' | b'F' | b'g' | b'G' | b'%') => {}
                Some(b'n' | b'c') => return Err(Refusal::Presentation),
                _ => return Err(Refusal::Type),
            },
            Kind::Float => match self.ty {
                None | Some(b'e' | b'E' | b'f' | b'F' | b'g' | b'G' | b'%') => {}
                Some(b'n') => return Err(Refusal::Presentation),
                _ => return Err(Refusal::Type),
            },
        }
        if !matches!(kind, Kind::Str) && self.precision.is_some_and(|p| p > MAX_PRECISION) {
            return Err(Refusal::TooLarge);
        }
        Ok(())
    }

    /// The packed run-time form: 4 little-endian `u32` words (the codec request record, `wasm/abi.rs`):
    /// w0 = (fill code point + 1, 0 = none) in bits 0..24 | the type byte in bits 24..32;
    /// w1 = align | sign << 8 | flags << 16 (bit 0 `#`, bit 1 the `0` flag) | grouping << 24;
    /// w2 = width + 1 (0 = none); w3 = precision + 1 (0 = none).
    pub fn pack(&self) -> [u32; 4] {
        let fill = self.fill.map_or(0, |c| c as u32 + 1);
        let w0 = fill | (u32::from(self.ty.unwrap_or(0)) << 24);
        let flags = u32::from(self.alt) | (u32::from(self.zero) << 1);
        let w1 = u32::from(self.align.unwrap_or(0))
            | (u32::from(self.sign.unwrap_or(0)) << 8)
            | (flags << 16)
            | (u32::from(self.grouping.unwrap_or(0)) << 24);
        let w2 = self.width.map_or(0, |w| w + 1);
        let w3 = self.precision.map_or(0, |p| p + 1);
        [w0, w1, w2, w3]
    }

    pub fn unpack(w: [u32; 4]) -> Option<Spec> {
        let byte = |x: u32| if x == 0 { None } else { Some(x as u8) };
        let fill = match w[0] & 0x00FF_FFFF {
            0 => None,
            f => Some(char::from_u32(f - 1)?),
        };
        Some(Spec {
            fill,
            align: byte(w[1] & 0xFF),
            sign: byte((w[1] >> 8) & 0xFF),
            alt: (w[1] >> 16) & 1 == 1,
            zero: (w[1] >> 17) & 1 == 1,
            width: if w[2] == 0 { None } else { Some(w[2] - 1) },
            grouping: byte(w[1] >> 24),
            precision: if w[3] == 0 { None } else { Some(w[3] - 1) },
            ty: byte(w[0] >> 24),
        })
    }
}

/// CPython's `get_integer` restricted to ASCII digits (a non-ASCII decimal digit, which CPython accepts, is
/// refused: a documented narrowing, never a different value). Returns (value, chars consumed).
fn integer(cs: &ArrayChars<'_>, mut pos: usize) -> Result<(u32, usize), Refusal> {
    let start = pos;
    let mut v: u64 = 0;
    while let Some(c) = cs.get(pos) {
        if c.is_ascii_digit() {
            v = v * 10 + u64::from(c as u32 - '0' as u32);
            if v > u64::from(MAX_FIELD) * 10 {
                return Err(Refusal::TooLarge);
            }
            pos += 1;
        } else if c.is_numeric() && !c.is_ascii() {
            return Err(Refusal::Grammar);
        } else {
            break;
        }
    }
    Ok((v as u32, pos - start))
}

/// Random access to the chars of a spec (a spec is short; no allocation: re-walk from the start).
struct ArrayChars<'a> {
    s: &'a str,
    n: usize,
}

impl<'a> ArrayChars<'a> {
    fn new(s: &'a str) -> Self {
        ArrayChars {
            s,
            n: s.chars().count(),
        }
    }
    fn len(&self) -> usize {
        self.n
    }
    fn get(&self, i: usize) -> Option<char> {
        self.s.chars().nth(i)
    }
}
