//! §3.7 `unicodedata.normalize` / `is_normalized` (`ucd_ref.UCD.normalize`; CPython's `nfd_nfkd` + `nfc_nfkc`):
//! full recursive decomposition (Hangul algorithmic, R-U-F2), canonical ordering (CPython's own in-place insertion,
//! stable by ccc), and for NFC/NFKC canonical composition with the exclusions (the table holds primary composites
//! only) plus the Hangul LV/LVT algorithm. The work area is a caller `u32` scratch of [`Ucd::nf_scratch_len`] code
//! points (no allocation here); composition runs in place on it (it only shrinks).
use crate::sink::{CountCps, CpSink, CpWrite, Sink};
use crate::tables::u32_at;
use crate::{utf8, Error, Ucd};

const S_BASE: u32 = 0xAC00;
const L_BASE: u32 = 0x1100;
const V_BASE: u32 = 0x1161;
const T_BASE: u32 = 0x11A7;
const L_COUNT: u32 = 19;
const V_COUNT: u32 = 21;
const T_COUNT: u32 = 28;
const N_COUNT: u32 = V_COUNT * T_COUNT;
const S_COUNT: u32 = L_COUNT * N_COUNT;

/// The four normal forms.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Form {
    Nfc,
    Nfd,
    Nfkc,
    Nfkd,
}

impl Form {
    /// `unicodedata.normalize`'s exact form strings (anything else is CPython's `ValueError`, raised by the caller).
    pub fn from_name(name: &[u8]) -> Option<Form> {
        match name {
            b"NFC" => Some(Form::Nfc),
            b"NFD" => Some(Form::Nfd),
            b"NFKC" => Some(Form::Nfkc),
            b"NFKD" => Some(Form::Nfkd),
            _ => None,
        }
    }

    #[inline]
    fn compat(self) -> bool {
        matches!(self, Form::Nfkc | Form::Nfkd)
    }

    #[inline]
    fn composes(self) -> bool {
        matches!(self, Form::Nfc | Form::Nfkc)
    }
}

/// The deepest nesting of decomposition mappings [`Ucd::decompose`] walks: a mapping whose element has its own
/// mapping, and so on. The pinned 16.0.0 data nests at most [`MAX_DECOMP_DEPTH`] levels; `tests/oracle.rs`
/// (`decomposition_nesting_fits_the_walk`) measures it over every code point, under both the canonical and the
/// compatibility mappings, so a deeper blob fails the native test before it can reach the walk.
pub const MAX_DECOMP_DEPTH: usize = 8;

impl Ucd<'_> {
    /// The full decomposition of one cp, in the order of the recursive definition (each mapping element is
    /// decomposed in turn), walked with an explicit stack of pending mapping tails instead of recursion: the wasm32
    /// build measures each helper's shadow-stack need as a constant (a call cycle is an unbounded need, #534 H6),
    /// so the walk must not recurse. A nesting deeper than [`MAX_DECOMP_DEPTH`] would index past `pending`, which
    /// is a loud panic (a trap in WASM), never a truncated value.
    fn decompose<C: CpSink + ?Sized>(
        &self,
        cp: u32,
        compat: bool,
        out: &mut C,
    ) -> Result<(), Error> {
        let mut pending: [&[u8]; MAX_DECOMP_DEPTH] = [&[]; MAX_DECOMP_DEPTH];
        let mut depth = 0usize;
        let mut cur = cp;
        loop {
            if (S_BASE..S_BASE + S_COUNT).contains(&cur) {
                let si = cur - S_BASE;
                out.push(L_BASE + si / N_COUNT)?;
                out.push(V_BASE + (si % N_COUNT) / T_COUNT)?;
                let t = si % T_COUNT;
                if t != 0 {
                    out.push(T_BASE + t)?;
                }
            } else {
                match self.decomposition(cur) {
                    Some((is_compat, cps)) if compat || !is_compat => {
                        if !cps.is_empty() {
                            // descend into the first element; the rest of the mapping waits on the stack
                            pending[depth] = &cps[4..];
                            depth += 1;
                            cur = u32_at(cps, 0);
                            continue;
                        }
                    }
                    _ => out.push(cur)?,
                }
            }
            // the next pending element, innermost mapping first
            loop {
                if depth == 0 {
                    return Ok(());
                }
                let top = pending[depth - 1];
                if top.is_empty() {
                    depth -= 1;
                } else {
                    cur = u32_at(top, 0);
                    pending[depth - 1] = &top[4..];
                    break;
                }
            }
        }
    }

    /// The measuring pass for the scratch area: the number of code points after full decomposition under `form`.
    pub fn nf_scratch_len(&self, form: Form, s: &[u8]) -> Result<usize, Error> {
        let mut c = CountCps::default();
        utf8::each_cp(s, |_, cp| self.decompose(cp, form.compat(), &mut c))?;
        Ok(c.n)
    }

    /// Normalize `s` into `scratch` (at least [`Ucd::nf_scratch_len`] slots); returns the code-point count.
    pub fn normalize_cps(&self, form: Form, s: &[u8], scratch: &mut [u32]) -> Result<usize, Error> {
        let mut w = CpWrite { buf: scratch, n: 0 };
        utf8::each_cp(s, |_, cp| self.decompose(cp, form.compat(), &mut w))?;
        let n = w.n;
        let cps = &mut scratch[..n];
        self.canonical_order(cps);
        Ok(if form.composes() {
            self.compose(cps)
        } else {
            n
        })
    }

    /// CPython's `nfd_nfkd` "Sort canonically": an in-place insertion that moves a non-starter left past every
    /// non-starter with a larger ccc (stable; quadratic only on a long run of reordered combining marks, as CPython).
    fn canonical_order(&self, cps: &mut [u32]) {
        if cps.is_empty() {
            return;
        }
        let mut prev = self.ccc(cps[0]);
        for i in 1..cps.len() {
            let cur = self.ccc(cps[i]);
            if prev == 0 || cur == 0 || prev <= cur {
                prev = cur;
                continue;
            }
            let mut o = i - 1;
            loop {
                cps.swap(o, o + 1);
                if o == 0 {
                    break;
                }
                o -= 1;
                let p = self.ccc(cps[o]);
                if p == 0 || p <= cur {
                    break;
                }
            }
            prev = self.ccc(cps[i]);
        }
    }

    fn compose_pair(&self, a: u32, b: u32) -> Option<u32> {
        if (L_BASE..L_BASE + L_COUNT).contains(&a) && (V_BASE..V_BASE + V_COUNT).contains(&b) {
            return Some(S_BASE + ((a - L_BASE) * V_COUNT + (b - V_BASE)) * T_COUNT);
        }
        if (S_BASE..S_BASE + S_COUNT).contains(&a)
            && (a - S_BASE).is_multiple_of(T_COUNT)
            && T_BASE < b
            && b < T_BASE + T_COUNT
        {
            return Some(a + (b - T_BASE));
        }
        self.composite(a, b)
    }

    /// Canonical composition in place (`ucd_ref.UCD._compose`); returns the new length.
    fn compose(&self, cps: &mut [u32]) -> usize {
        let mut n = 0usize; // output length (out = cps[..n], always <= the read index)
        let mut si: Option<usize> = None;
        let mut last_cc = 0u32;
        for r in 0..cps.len() {
            let c = cps[r];
            let cc = self.ccc(c);
            if let Some(st) = si {
                if n - 1 == st || (last_cc != 0 && last_cc < cc) {
                    if let Some(comp) = self.compose_pair(cps[st], c) {
                        cps[st] = comp;
                        continue;
                    }
                }
            }
            if cc == 0 {
                si = Some(n);
            }
            last_cc = cc;
            cps[n] = c;
            n += 1;
        }
        n
    }

    /// The exact UTF-8 length of code points.
    pub fn cps_len_utf8(cps: &[u32]) -> Result<usize, Error> {
        let mut t = 0usize;
        for &c in cps {
            t = t.checked_add(utf8::len_utf8(c)).ok_or(Error::TooLong)?;
        }
        Ok(t)
    }

    /// Write code points as UTF-8 into a sink.
    pub fn put_cps<S: Sink + ?Sized>(cps: &[u32], out: &mut S) -> Result<(), Error> {
        for &c in cps {
            out.put(c)?;
        }
        Ok(())
    }

    /// `unicodedata.is_normalized(form, s)` (U-5): `normalize(form, s) == s`, compared on code points.
    pub fn is_normalized(&self, form: Form, s: &[u8], scratch: &mut [u32]) -> Result<bool, Error> {
        let n = self.normalize_cps(form, s, scratch)?;
        let mut i = 0usize;
        let mut same = true;
        utf8::each_cp(s, |_, cp| {
            if i >= n || scratch[i] != cp {
                same = false;
            }
            i += 1;
            Ok(())
        })?;
        Ok(same && i == n)
    }
}
