//! The one text sink of `dump()` and `dis()`: UTF-8 into an [`SreVec`], fallible, with no `core::fmt` (its `Arguments`
//! carry function pointers, which are `call_indirect` in wasm, and the #534 splice refuses tables, S4).
use crate::alloc::{Alloc, MemoryError, SreVec};

type Mr = Result<(), MemoryError>;

pub struct Text<'a> {
    pub buf: SreVec<'a, u8>,
}

/// `{x:0w$x}` (lower-case hex, at least `w` digits).
pub struct Hex(pub u32, pub u32);
/// `{x:b}`.
pub struct Bin(pub u32);

pub trait Piece {
    fn put_to(self, t: &mut Text<'_>) -> Mr;
}

impl Piece for &str {
    fn put_to(self, t: &mut Text<'_>) -> Mr {
        t.s(self)
    }
}
impl Piece for u32 {
    fn put_to(self, t: &mut Text<'_>) -> Mr {
        t.dec(self as u64)
    }
}
impl Piece for usize {
    fn put_to(self, t: &mut Text<'_>) -> Mr {
        t.dec(self as u64)
    }
}
impl Piece for i32 {
    fn put_to(self, t: &mut Text<'_>) -> Mr {
        if self < 0 {
            t.s("-")?;
        }
        t.dec(self.unsigned_abs() as u64)
    }
}
impl Piece for Hex {
    fn put_to(self, t: &mut Text<'_>) -> Mr {
        let mut n = 1;
        while n < 8 && (self.0 >> (4 * n)) != 0 {
            n += 1;
        }
        let n = n.max(self.1);
        for i in (0..n).rev() {
            let d = if i >= 8 { 0 } else { (self.0 >> (4 * i)) & 15 } as u8;
            t.buf.push(if d < 10 { b'0' + d } else { b'a' + d - 10 })?;
        }
        Ok(())
    }
}
impl Piece for Bin {
    fn put_to(self, t: &mut Text<'_>) -> Mr {
        let n = (32 - self.0.leading_zeros()).max(1);
        for i in (0..n).rev() {
            t.buf.push(b'0' + ((self.0 >> i) & 1) as u8)?;
        }
        Ok(())
    }
}

/// `w!(out, piece, piece, ...)`: the `write!` of this crate.
macro_rules! w {
    ($out:expr, $($p:expr),+ $(,)?) => {{
        let mut r = Ok(());
        $(if r.is_ok() { r = $out.put($p); })+
        r
    }};
}
pub(crate) use w;

impl<'a> Text<'a> {
    pub fn new(alloc: Alloc<'a>) -> Self {
        Text {
            buf: SreVec::new(alloc),
        }
    }

    #[inline]
    pub fn put(&mut self, p: impl Piece) -> Mr {
        p.put_to(self)
    }

    pub fn s(&mut self, t: &str) -> Mr {
        self.buf.extend_from_slice(t.as_bytes())
    }

    /// One code point as (WTF-8) bytes: a lone surrogate keeps its three bytes (the consumer decodes it as Python's
    /// `surrogatepass` would); `repr` escapes those before they get here (not printable).
    pub fn cp(&mut self, c: u32) -> Mr {
        let mut b = [0u8; 4];
        let n = if c < 0x80 {
            b[0] = c as u8;
            1
        } else if c < 0x800 {
            b[0] = 0xC0 | (c >> 6) as u8;
            b[1] = 0x80 | (c & 63) as u8;
            2
        } else if c < 0x10000 {
            b[0] = 0xE0 | (c >> 12) as u8;
            b[1] = 0x80 | ((c >> 6) & 63) as u8;
            b[2] = 0x80 | (c & 63) as u8;
            3
        } else {
            b[0] = 0xF0 | (c >> 18) as u8;
            b[1] = 0x80 | ((c >> 12) & 63) as u8;
            b[2] = 0x80 | ((c >> 6) & 63) as u8;
            b[3] = 0x80 | (c & 63) as u8;
            4
        };
        self.buf.extend_from_slice(&b[..n])
    }

    fn digits(v: u64, b: &mut [u8; 20]) -> usize {
        let mut i = b.len();
        let mut v = v;
        loop {
            i -= 1;
            b[i] = b'0' + (v % 10) as u8;
            v /= 10;
            if v == 0 {
                return i;
            }
        }
    }

    pub fn dec(&mut self, v: u64) -> Mr {
        let mut b = [0u8; 20];
        let i = Self::digits(v, &mut b);
        self.buf.extend_from_slice(&b[i..])
    }

    /// `{v:>w$}`.
    pub fn right(&mut self, v: u64, w: usize) -> Mr {
        let mut b = [0u8; 20];
        let i = Self::digits(v, &mut b);
        for _ in (b.len() - i)..w {
            self.buf.push(b' ')?;
        }
        self.buf.extend_from_slice(&b[i..])
    }

    pub fn as_bytes(&self) -> &[u8] {
        self.buf.as_slice()
    }
}
