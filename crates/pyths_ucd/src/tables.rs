//! The blob format (format version 1; `tools/ucd/ucd_ref.py`'s module docstring is the authority) and the 3-level
//! lookup, transliterated from `ucd_ref.Trie` / `ucd_ref.UCD`. [`Ucd::parse`] is a `const fn`: on the pinned blob it
//! runs at compile time, so every structural property it asserts (magic, directory, trie shapes, every trie index in
//! bounds, every record index in bounds, every multi-cp case mapping of length 1..=3) is a build-time guarantee.
use crate::flag;

pub(crate) const MAGIC: [u8; 8] = *b"PYUCD\x00\x01\x00";
const NAMES: [&[u8]; 4] = [b"PROPS", b"CASE", b"CASEFIX", b"NORM"];
pub(crate) const CASE_BIAS: u32 = 0x200000;
pub(crate) const CASE_MASK: u32 = 0x3FFFFF;
/// The longest full case mapping (CPython: 3 code points).
pub const MAX_MAPPING: usize = 3;

pub(crate) const fn u32_at(b: &[u8], o: usize) -> u32 {
    u32::from_le_bytes([b[o], b[o + 1], b[o + 2], b[o + 3]])
}

const fn sub(b: &[u8], o: usize, n: usize) -> &[u8] {
    b.split_at(o).1.split_at(n).0
}

const fn pad4(n: usize) -> usize {
    (n + 3) & !3
}

const fn rd(t: &[u8], w: u8, i: usize) -> u32 {
    match w {
        1 => t[i] as u32,
        2 => u16::from_le_bytes([t[2 * i], t[2 * i + 1]]) as u32,
        _ => u32_at(t, 4 * i),
    }
}

/// One 3-level index over cp in 0..0x110000:
/// `value(cp) = leaf[(mid[(top[cp >> (s1+s2)] << s2) | ((cp >> s1) & (2^s2 - 1))] << s1) | (cp & (2^s1 - 1))]`.
#[derive(Debug, Clone, Copy)]
pub struct Trie<'a> {
    s1: u32,
    s2: u32,
    wt: u8,
    wm: u8,
    wl: u8,
    top: &'a [u8],
    mid: &'a [u8],
    leaf: &'a [u8],
    nl: usize,
    nbytes: usize,
}

impl<'a> Trie<'a> {
    /// Parse the trie at `off` and check that EVERY index is in bounds (so [`Trie::get`] never panics on a cp
    /// < 0x110000). Panics (a compile error in a const context) on a malformed trie.
    pub const fn parse(b: &'a [u8], off: usize) -> Trie<'a> {
        let s1 = b[off] as u32;
        let s2 = b[off + 1] as u32;
        let (wt, wm, wl) = (b[off + 2], b[off + 3], b[off + 4]);
        assert!(
            matches!(wt, 1 | 2 | 4) && matches!(wm, 1 | 2 | 4) && matches!(wl, 1 | 2 | 4),
            "trie: bad widths"
        );
        assert!(s1 >= 1 && s2 >= 1 && s1 + s2 < 21, "trie: bad shifts");
        let nt = u32_at(b, off + 8) as usize;
        let nm = u32_at(b, off + 12) as usize;
        let nl = u32_at(b, off + 16) as usize;
        assert!(
            nt == (0x110000usize >> (s1 + s2)),
            "trie: top size != 0x110000 >> (s1+s2)"
        );
        assert!(
            nm.is_multiple_of(1 << s2) && nl.is_multiple_of(1 << s1),
            "trie: mid/leaf not whole blocks"
        );
        let mut p = off + 20;
        let top = sub(b, p, nt * wt as usize);
        p = pad4(p + nt * wt as usize);
        let mid = sub(b, p, nm * wm as usize);
        p = pad4(p + nm * wm as usize);
        let leaf = sub(b, p, nl * wl as usize);
        p = pad4(p + nl * wl as usize);
        // every index in bounds: top -> mid block, mid -> leaf block
        let mut i = 0;
        while i < nt {
            assert!(
                ((rd(top, wt, i) as usize + 1) << s2) <= nm,
                "trie: top index out of range"
            );
            i += 1;
        }
        i = 0;
        while i < nm {
            assert!(
                ((rd(mid, wm, i) as usize + 1) << s1) <= nl,
                "trie: mid index out of range"
            );
            i += 1;
        }
        Trie {
            s1,
            s2,
            wt,
            wm,
            wl,
            top,
            mid,
            leaf,
            nl,
            nbytes: p - off,
        }
    }

    /// The value of `cp`. A cp above U+10FFFF reads as U+10FFFF (a noncharacter: Cn, no casing, ccc 0); no
    /// well-formed UTF-8 or Python `str` can hold one, so only the raw `u32` API can see that arm.
    #[inline]
    pub const fn get(&self, cp: u32) -> u32 {
        let c = (if cp > crate::MAX_CP {
            crate::MAX_CP
        } else {
            cp
        }) as usize;
        let t = rd(self.top, self.wt, c >> (self.s1 + self.s2)) as usize;
        let m = rd(
            self.mid,
            self.wm,
            (t << self.s2) | ((c >> self.s1) & ((1 << self.s2) - 1)),
        ) as usize;
        rd(
            self.leaf,
            self.wl,
            (m << self.s1) | (c & ((1 << self.s1) - 1)),
        )
    }

    /// The largest leaf value (checked against the record count by the caller).
    const fn max_leaf(&self) -> u32 {
        let mut i = 0;
        let mut m = 0;
        while i < self.nl {
            let v = rd(self.leaf, self.wl, i);
            if v > m {
                m = v;
            }
            i += 1;
        }
        m
    }
}

/// The four full case mappings (the CASE record fields, in order).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CaseKind {
    Lower = 0,
    Upper = 1,
    Title = 2,
    Fold = 3,
}

/// A full case mapping: 1..=3 code points.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Mapping {
    cps: [u32; MAX_MAPPING],
    len: u8,
}

impl Mapping {
    #[inline]
    pub fn as_slice(&self) -> &[u32] {
        &self.cps[..self.len as usize]
    }

    /// The first code point (CPython's "simple" `_PyUnicode_To*case`).
    #[inline]
    pub fn first(&self) -> u32 {
        self.cps[0]
    }

    #[inline]
    #[allow(clippy::len_without_is_empty)] // never empty
    pub fn len(&self) -> usize {
        self.len as usize
    }
}

/// `re._casefix._EXTRA_CASES[cp]` (empty for every other cp): the row's code points, read from the blob.
#[derive(Debug, Clone, Copy)]
pub struct Casefix<'a> {
    row: &'a [u8],
}

impl<'a> Casefix<'a> {
    pub const EMPTY: Casefix<'static> = Casefix { row: &[] };

    #[inline]
    pub fn len(&self) -> usize {
        self.row.len() / 4
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.row.is_empty()
    }

    #[inline]
    pub fn get(&self, i: usize) -> Option<u32> {
        if i < self.len() {
            Some(u32_at(self.row, 4 * i))
        } else {
            None
        }
    }

    pub fn iter(&self) -> impl Iterator<Item = u32> + 'a {
        let row = self.row;
        (0..row.len() / 4).map(move |i| u32_at(row, 4 * i))
    }
}

/// The decoded tables.
#[derive(Debug, Clone, Copy)]
pub struct Ucd<'a> {
    blob: &'a [u8],
    dir: [(usize, usize); 4],
    props_trie: Trie<'a>,
    props_words: &'a [u8],
    nprops: usize,
    case_trie: Trie<'a>,
    case_fields: &'a [u8],
    case_pool: &'a [u8],
    casefix: &'a [u8],
    ncasefix: usize,
    ccc_trie: Trie<'a>,
    dec_trie: Trie<'a>,
    dec_data: &'a [u8],
    comp: &'a [u8],
    ncomp: usize,
}

impl<'a> Ucd<'a> {
    /// Parse and check a format-1 blob. Panics (a compile error in a const context) on any structural defect.
    pub const fn parse(blob: &'a [u8]) -> Ucd<'a> {
        assert!(blob.len() >= 12, "ucd blob: truncated header");
        let mut k = 0;
        while k < 8 {
            assert!(blob[k] == MAGIC[k], "ucd blob: bad magic / format version");
            k += 1;
        }
        assert!(u32_at(blob, 8) == 4, "ucd blob: expected 4 sub-tables");
        let mut dir = [(0usize, 0usize); 4];
        let mut i = 0;
        while i < 4 {
            let e = 12 + 16 * i;
            let name = NAMES[i];
            let mut j = 0;
            while j < 8 {
                let want = if j < name.len() { name[j] } else { 0 };
                assert!(
                    blob[e + j] == want,
                    "ucd blob: sub-tables are not PROPS, CASE, CASEFIX, NORM in order"
                );
                j += 1;
            }
            let (o, n) = (u32_at(blob, e + 8) as usize, u32_at(blob, e + 12) as usize);
            assert!(
                o % 4 == 0 && o + n <= blob.len(),
                "ucd blob: sub-table outside the blob or misaligned"
            );
            dir[i] = (o, n);
            i += 1;
        }
        // PROPS: trie ; u32 nrec ; nrec x u32
        let (po, pn) = dir[0];
        let props_trie = Trie::parse(blob, po);
        let p = po + props_trie.nbytes;
        let nprops = u32_at(blob, p) as usize;
        let props_words = sub(blob, p + 4, 4 * nprops);
        assert!(
            p + 4 + 4 * nprops <= po + pn,
            "PROPS: words overrun the sub-table"
        );
        assert!(
            (props_trie.max_leaf() as usize) < nprops,
            "PROPS: a record index is out of range"
        );
        // CASE: trie ; u32 nrec ; nrec x 4 x u32 ; u32 npool ; npool x u32
        let (co, cn) = dir[1];
        let case_trie = Trie::parse(blob, co);
        let p = co + case_trie.nbytes;
        let ncase = u32_at(blob, p) as usize;
        let case_fields = sub(blob, p + 4, 16 * ncase);
        let pp = p + 4 + 16 * ncase;
        let npool = u32_at(blob, pp) as usize;
        let case_pool = sub(blob, pp + 4, 4 * npool);
        assert!(
            pp + 4 + 4 * npool <= co + cn,
            "CASE: pool overruns the sub-table"
        );
        assert!(
            (case_trie.max_leaf() as usize) < ncase,
            "CASE: a record index is out of range"
        );
        // every multi-cp field points at a pool entry n in 1..=3 followed by n cps inside the pool
        let mut f = 0;
        while f < 4 * ncase {
            let v = u32_at(case_fields, 4 * f);
            assert!(v >> 30 <= 1, "CASE: bad field tag");
            if v >> 30 == 1 {
                let off = (v & CASE_MASK) as usize;
                assert!(off < npool, "CASE: pool offset out of range");
                let n = u32_at(case_pool, 4 * off) as usize;
                assert!(
                    n >= 1 && n <= MAX_MAPPING && off + n < npool,
                    "CASE: a mapping is not 1..=3 cps"
                );
            }
            f += 1;
        }
        // CASEFIX: u32 nrows ; nrows x { u32 cp, u32 n, n x u32 }, sorted by cp
        let (fo, fln) = dir[2];
        let ncasefix = u32_at(blob, fo) as usize;
        let casefix = sub(blob, fo + 4, fln - 4);
        let mut q = 0;
        let mut r = 0;
        let mut last: i64 = -1;
        while r < ncasefix {
            let cp = u32_at(casefix, q) as i64;
            let n = u32_at(casefix, q + 4) as usize;
            assert!(cp > last && n >= 1, "CASEFIX: rows not sorted / empty row");
            last = cp;
            q += 8 + 4 * n;
            assert!(q <= casefix.len(), "CASEFIX: row overruns the sub-table");
            r += 1;
        }
        // NORM: 4 x u32 offsets ; ccc trie ; dec trie ; data ; comp
        let (no, _nn) = dir[3];
        let norm = sub(blob, no, dir[3].1);
        let ccc_trie = Trie::parse(norm, u32_at(norm, 0) as usize);
        let dec_trie = Trie::parse(norm, u32_at(norm, 4) as usize);
        let oda = u32_at(norm, 8) as usize;
        let nd = u32_at(norm, oda) as usize;
        let dec_data = sub(norm, oda + 4, 4 * nd);
        assert!(
            (dec_trie.max_leaf() as usize) <= nd,
            "NORM: a decomposition offset is out of range"
        );
        let mut li = 0;
        while li < dec_trie.nl {
            let v = rd(dec_trie.leaf, dec_trie.wl, li) as usize;
            if v > 0 {
                let n = (u32_at(dec_data, 4 * (v - 1)) >> 1) as usize;
                assert!(
                    n >= 1 && v + n <= nd,
                    "NORM: a decomposition overruns the data"
                );
            }
            li += 1;
        }
        let ocm = u32_at(norm, 12) as usize;
        let ncomp = u32_at(norm, ocm) as usize;
        let comp = sub(norm, ocm + 4, 12 * ncomp);
        Ucd {
            blob,
            dir,
            props_trie,
            props_words,
            nprops,
            case_trie,
            case_fields,
            case_pool,
            casefix,
            ncasefix,
            ccc_trie,
            dec_trie,
            dec_data,
            comp,
            ncomp,
        }
    }

    /// The (offset, length) of sub-table `i` (PROPS, CASE, CASEFIX, NORM).
    pub const fn directory(&self, i: usize) -> (usize, usize) {
        self.dir[i]
    }

    /// The blob these tables were parsed from.
    pub fn blob(&self) -> &'a [u8] {
        self.blob
    }

    // ---------------------------------------------------------------------------------------- per-cp lookups
    /// The PROPS word of `cp`.
    #[inline]
    pub fn props(&self, cp: u32) -> u32 {
        u32_at(self.props_words, 4 * self.props_trie.get(cp) as usize)
    }

    #[inline]
    pub fn has(&self, cp: u32, bits: u32) -> bool {
        self.props(cp) & bits != 0
    }

    /// `Py_UNICODE_TODECIMAL`: the decimal value, or -1.
    #[inline]
    pub fn decimal(&self, cp: u32) -> i32 {
        ((self.props(cp) >> flag::DEC_SHIFT) & 0xF) as i32 - 1
    }

    /// The full mapping of one cp.
    #[inline]
    pub fn case_full(&self, cp: u32, kind: CaseKind) -> Mapping {
        let f = u32_at(
            self.case_fields,
            16 * self.case_trie.get(cp) as usize + 4 * kind as usize,
        );
        let mut m = Mapping {
            cps: [0; MAX_MAPPING],
            len: 1,
        };
        if f >> 30 == 0 {
            m.cps[0] = cp.wrapping_add(f & CASE_MASK).wrapping_sub(CASE_BIAS);
            return m;
        }
        let off = (f & CASE_MASK) as usize;
        let n = u32_at(self.case_pool, 4 * off) as usize;
        let mut i = 0;
        while i < n {
            m.cps[i] = u32_at(self.case_pool, 4 * (off + 1 + i));
            i += 1;
        }
        m.len = n as u8;
        m
    }

    /// `re._casefix._EXTRA_CASES[cp]` of the pinned interpreter (R-DEP-2; empty for the other cps).
    pub fn casefix(&self, cp: u32) -> Casefix<'a> {
        let mut q = 0;
        let mut r = 0;
        while r < self.ncasefix {
            let c = u32_at(self.casefix, q);
            let n = u32_at(self.casefix, q + 4) as usize;
            if c == cp {
                return Casefix {
                    row: &self.casefix[q + 8..q + 8 + 4 * n],
                };
            }
            if c > cp {
                break;
            }
            q += 8 + 4 * n;
            r += 1;
        }
        Casefix { row: &[] }
    }

    /// The canonical combining class.
    #[inline]
    pub fn ccc(&self, cp: u32) -> u32 {
        self.ccc_trie.get(cp)
    }

    /// `(compat, cps)` of the table decomposition (a Hangul syllable is algorithmic and gives `None` here).
    pub fn decomposition(&self, cp: u32) -> Option<(bool, &'a [u8])> {
        let v = self.dec_trie.get(cp) as usize;
        if v == 0 {
            return None;
        }
        let h = u32_at(self.dec_data, 4 * (v - 1));
        let n = (h >> 1) as usize;
        Some((h & 1 == 1, &self.dec_data[4 * v..4 * (v + n)]))
    }

    /// The primary composite of the pair `(a, b)` from the table (Hangul is algorithmic, see `norm`).
    pub fn composite(&self, a: u32, b: u32) -> Option<u32> {
        let (mut lo, mut hi) = (0usize, self.ncomp);
        while lo < hi {
            let mid = (lo + hi) / 2;
            let (x, y) = (u32_at(self.comp, 12 * mid), u32_at(self.comp, 12 * mid + 4));
            if (x, y) < (a, b) {
                lo = mid + 1;
            } else if (x, y) > (a, b) {
                hi = mid;
            } else {
                return Some(u32_at(self.comp, 12 * mid + 8));
            }
        }
        None
    }

    // ------------------------------------------------------------- test-only hooks for the DATA-level mutants (V-U2)
    /// (offset, count) of the PROPS words inside the blob (the flag-swap and decimal-offset mutants rewrite them).
    #[doc(hidden)]
    pub fn __props_words_span(&self) -> (usize, usize) {
        let base = self.props_words.as_ptr() as usize - self.blob.as_ptr() as usize;
        (base, self.nprops)
    }

    /// The same tables with the PROPS and CASE tries replaced (the ASCII-only mutant reads every cp >= 0x80 through a
    /// trie that maps it to the all-zero PROPS word and the identity CASE record).
    #[doc(hidden)]
    pub fn __with_tries(mut self, props: Trie<'a>, case: Trie<'a>) -> Ucd<'a> {
        self.props_trie = props;
        self.case_trie = case;
        self
    }

    /// The PROPS and CASE tries (a mutant copies the ASCII block of each).
    #[doc(hidden)]
    pub fn __tries(&self) -> (Trie<'a>, Trie<'a>) {
        (self.props_trie, self.case_trie)
    }

    /// The PROPS record count (a mutant trie must stay in range).
    #[doc(hidden)]
    pub fn __nprops(&self) -> usize {
        self.nprops
    }
}
