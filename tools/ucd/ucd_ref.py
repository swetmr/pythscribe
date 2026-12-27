"""ucd_ref -- the pure-Python REFERENCE decoder of the pinned Unicode tables (spec 25-09-26-lib-full-unicode-strings).

ONE transliteration of the table lookup (requirements R-U-G3, R-U-F1) and of every per-operation rule of
requirements section 3, written from CPython's implementation (Objects/unicodeobject.c, Objects/unicodectype.c,
Modules/unicodedata.c, Modules/_decimal, Lib/fractions.py), never from the Unicode Standard's wording where the
two differ. The generator (scripts/gen_ucd_tables.py) decodes its own output with this module before it writes a
byte; the tests bind it to live CPython 3.14.7 over all 0x110000 code points (validation V-U2, the ucd_ref leg);
gen_ucd_divergence.py reads the pinned 16.0 side through it. The JS emitter (MU1) and the Rust crate (MU2)
transliterate the SAME lookup.

It must import and run under CPython 3.10 (validation V-U18 3.10 import smoke): no `match`, no `except*`, no
3.11+ stdlib module, annotations as strings only.

Blob format (little-endian; every sub-table starts 4-byte aligned, padding is zero):

    header      8 bytes   b"PYUCD" + b"\\x00" + format version (1 byte, = 1) + b"\\x00"
    u32         n_sub
    directory   n_sub x { name: 8 ASCII bytes NUL-padded, u32 offset, u32 length }
    sub-tables  PROPS, CASE, CASEFIX, NORM (in that order)

    TRIE (a 3-level index over cp in 0..0x10FFFF; used by PROPS, CASE and twice inside NORM):
        u8 s1, u8 s2, u8 wt, u8 wm, u8 wl, 3 x u8 0, u32 nt, u32 nm, u32 nl
        top[nt] (wt bytes) pad4, mid[nm] (wm bytes) pad4, leaf[nl] (wl bytes) pad4
        value(cp) = leaf[(mid[(top[cp >> (s1+s2)] << s2) | ((cp >> s1) & (2**s2 - 1))] << s1) | (cp & (2**s1 - 1))]

    PROPS   TRIE (value = record index) ; u32 nrec ; nrec x u32 word
            word bits 0..13 = FLAGS (below); bits 14..17 = decimal value + 1 (0 = no decimal value)
    CASE    TRIE (value = record index; record 0 is the identity) ; u32 nrec ; nrec x 4 x u32 field
            (lower, upper, title, fold) ; u32 npool ; npool x u32
            field >> 30 == 0: one cp, cp + ((field & 0x3FFFFF) - 0x200000)
            field >> 30 == 1: pool[field & 0x3FFFFF] = n, then n cps
    CASEFIX u32 nrows ; nrows x { u32 cp, u32 n, n x u32 }   (re._casefix._EXTRA_CASES of the pinned interpreter)
    NORM    u32 off_ccc, off_dec, off_data, off_comp (relative to the NORM start)
            TRIE ccc (value = canonical combining class)
            TRIE dec (value = 0 or data offset + 1)
            u32 ndata ; ndata x u32   at offset o: (n << 1) | compat, then n cps
            u32 ncomp ; ncomp x { u32 a, u32 b, u32 c }   primary composites, sorted by (a, b)
            Hangul syllables are algorithmic (R-U-F2): never in dec or comp.
"""
from __future__ import annotations

import os
import struct

MAX_CP = 0x110000
MAGIC = b"PYUCD\x00\x01\x00"
FORMAT_VERSION = 1
SUBTABLES = ("PROPS", "CASE", "CASEFIX", "NORM")

# PROPS flag bits (bit i = FLAGS[i]). Each is the CPython single-code-point behaviour named in the generator.
FLAGS = ("alpha", "decimal", "digit", "numeric", "space", "lower", "upper", "title", "cased",
         "case_ignorable", "printable", "ident_start", "ident_continue", "linebreak")
BIT = {name: 1 << i for i, name in enumerate(FLAGS)}
DEC_SHIFT = 14
CASE_KINDS = ("lower", "upper", "title", "fold")
CASE_SINGLE, CASE_MULTI = 0, 1
CASE_BIAS = 0x200000
CASE_MASK = 0x3FFFFF

# Hangul (Unicode 3.12; algorithmic, as CPython's unicodedata.c).
S_BASE, L_BASE, V_BASE, T_BASE = 0xAC00, 0x1100, 0x1161, 0x11A7
L_COUNT, V_COUNT, T_COUNT = 19, 21, 28
N_COUNT = V_COUNT * T_COUNT
S_COUNT = L_COUNT * N_COUNT

SIGMA, SMALL_SIGMA, FINAL_SIGMA = 0x3A3, 0x3C3, 0x3C2

DEFAULT_BLOB = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                            "ucd", "ucd-16.0.0.bin")


class UCDFormatError(ValueError):
    """The blob is not a well-formed format-1 table blob."""


def _u32(buf, off):
    return struct.unpack_from("<I", buf, off)[0]


def _pad4(n):
    return (n + 3) & ~3


_FMT = {1: "B", 2: "H", 4: "I"}


class Trie:
    """The 3-level index (see the module docstring). `get(cp)` IS the lookup every backend transliterates."""

    __slots__ = ("s1", "s2", "m1", "m2", "top", "mid", "leaf", "nbytes", "get")

    def __init__(self, buf, off):
        s1, s2, wt, wm, wl = struct.unpack_from("<5B", buf, off)
        nt, nm, nl = struct.unpack_from("<3I", buf, off + 8)
        if wt not in _FMT or wm not in _FMT or wl not in _FMT:
            raise UCDFormatError(f"trie at {off}: bad widths {wt}/{wm}/{wl}")
        if nt != MAX_CP >> (s1 + s2):
            raise UCDFormatError(f"trie at {off}: top size {nt} != 0x110000 >> {s1 + s2}")
        p = off + 20
        mv = memoryview(buf)
        self.top = mv[p:p + nt * wt].cast(_FMT[wt])
        p = _pad4(p + nt * wt)
        self.mid = mv[p:p + nm * wm].cast(_FMT[wm])
        p = _pad4(p + nm * wm)
        self.leaf = mv[p:p + nl * wl].cast(_FMT[wl])
        p = _pad4(p + nl * wl)
        self.s1, self.s2 = s1, s2
        self.m1, self.m2 = (1 << s1) - 1, (1 << s2) - 1
        self.nbytes = p - off
        self.get = self._getter()

    def _getter(self):
        """value(cp): the lookup (bound to locals once; the same three steps as the docstring)."""
        top, mid, leaf = self.top, self.mid, self.leaf
        s1, s2, s12, m1, m2 = self.s1, self.s2, self.s1 + self.s2, self.m1, self.m2

        def get(cp):
            return leaf[(mid[(top[cp >> s12] << s2) | ((cp >> s1) & m2)] << s1) | (cp & m1)]
        return get


class UCD:
    """The decoded tables plus every requirements-section-3 operation over them."""

    def __init__(self, blob: bytes):
        if blob[:8] != MAGIC:
            raise UCDFormatError("bad magic / format version")
        n = _u32(blob, 8)
        self.blob = blob
        self.directory = {}
        for i in range(n):
            e = 12 + 16 * i
            name = blob[e:e + 8].rstrip(b"\x00").decode("ascii")
            self.directory[name] = (_u32(blob, e + 8), _u32(blob, e + 12))
        if tuple(self.directory) != SUBTABLES:
            raise UCDFormatError(f"sub-tables {tuple(self.directory)} != {SUBTABLES}")
        for name, (o, ln) in self.directory.items():
            if o % 4 or o + ln > len(blob):
                raise UCDFormatError(f"sub-table {name} [{o}, {o + ln}) outside the blob or misaligned")
        # PROPS
        o, _ = self.directory["PROPS"]
        self.props_trie = Trie(blob, o)
        p = o + self.props_trie.nbytes
        nrec = _u32(blob, p)
        self.props_words = struct.unpack_from(f"<{nrec}I", blob, p + 4)
        # CASE
        o, _ = self.directory["CASE"]
        self.case_trie = Trie(blob, o)
        p = o + self.case_trie.nbytes
        nrec = _u32(blob, p)
        self.case_fields = struct.unpack_from(f"<{nrec * 4}I", blob, p + 4)
        p += 4 + nrec * 16
        npool = _u32(blob, p)
        self.case_pool = struct.unpack_from(f"<{npool}I", blob, p + 4)
        # CASEFIX
        o, _ = self.directory["CASEFIX"]
        nrows = _u32(blob, o)
        p = o + 4
        self.casefix_rows = {}
        for _ in range(nrows):
            cp, k = struct.unpack_from("<2I", blob, p)
            self.casefix_rows[cp] = tuple(struct.unpack_from(f"<{k}I", blob, p + 8))
            p += 8 + 4 * k
        # NORM
        o, _ = self.directory["NORM"]
        oc, od, oda, ocm = struct.unpack_from("<4I", blob, o)
        self.ccc_trie = Trie(blob, o + oc)
        self.dec_trie = Trie(blob, o + od)
        nd = _u32(blob, o + oda)
        self.dec_data = struct.unpack_from(f"<{nd}I", blob, o + oda + 4)
        nc = _u32(blob, o + ocm)
        triples = struct.unpack_from(f"<{nc * 3}I", blob, o + ocm + 4)
        self.comp = {(triples[i], triples[i + 1]): triples[i + 2] for i in range(0, len(triples), 3)}

    @classmethod
    def load(cls, path: str | None = None) -> "UCD":
        with open(path or DEFAULT_BLOB, "rb") as f:
            return cls(f.read())

    # ------------------------------------------------------------------ the per-cp lookups
    def props(self, cp):
        return self.props_words[self.props_trie.get(cp)]

    def has(self, cp, flag):
        return bool(self.props_words[self.props_trie.get(cp)] & BIT[flag])

    def decimal(self, cp):
        """unicodedata.decimal / Py_UNICODE_TODECIMAL: the decimal value, or -1."""
        return ((self.props_words[self.props_trie.get(cp)] >> DEC_SHIFT) & 0xF) - 1

    def case_full(self, cp, kind):
        """The full mapping (`kind` in CASE_KINDS) of one cp, as a tuple of cps."""
        f = self.case_fields[self.case_trie.get(cp) * 4 + CASE_KINDS.index(kind)]
        if f >> 30 == CASE_SINGLE:
            return (cp + (f & CASE_MASK) - CASE_BIAS,)
        off = f & CASE_MASK
        n = self.case_pool[off]
        return tuple(self.case_pool[off + 1:off + 1 + n])

    # R-DEP-1: CPython's simple functions are the FIRST cp of the full mapping (never UnicodeData's simple field).
    def simple_lower(self, cp):
        return self.case_full(cp, "lower")[0]

    def simple_upper(self, cp):
        return self.case_full(cp, "upper")[0]

    def simple_title(self, cp):
        return self.case_full(cp, "title")[0]

    def sre_iscased(self, cp):
        """sre's unicode_iscased (NOT the PROPS Cased bit): lower1(cp) != cp or upper1(cp) != cp."""
        return self.simple_lower(cp) != cp or self.simple_upper(cp) != cp

    # R-DEP-2
    def casefix(self, cp):
        return self.casefix_rows.get(cp, ())

    def sre_literal_matches(self, c, d):
        """Does the format/pattern literal `c` match the data cp `d` under re.IGNORECASE (requirements 3.4e rule 4)?
        An uncased literal compiles to a plain LITERAL; a cased one matches every d whose lower1 is lower1(c) or one
        of its _EXTRA_CASES equivalents."""
        if not self.sre_iscased(c):
            return d == c
        lo = self.simple_lower(c)
        dl = self.simple_lower(d)
        return dl == lo or dl in self.casefix(lo)

    def ccc(self, cp):
        return self.ccc_trie.get(cp)

    def decomposition(self, cp):
        """(compat, cps) or None (Hangul syllables are algorithmic and return None here)."""
        v = self.dec_trie.get(cp)
        if not v:
            return None
        h = self.dec_data[v - 1]
        n = h >> 1
        return bool(h & 1), tuple(self.dec_data[v:v + n])

    # ------------------------------------------------------------------ 3.1 predicates
    def _all(self, s, bit, empty=False):
        if not s:
            return empty
        words, get = self.props_words, self.props_trie.get
        for ch in s:
            if not words[get(ord(ch))] & bit:
                return False
        return True

    def isalpha(self, s):
        return self._all(s, BIT["alpha"])

    def isdecimal(self, s):
        return self._all(s, BIT["decimal"])

    def isdigit(self, s):
        return self._all(s, BIT["digit"])

    def isnumeric(self, s):
        return self._all(s, BIT["numeric"])

    def isalnum(self, s):
        """Py_UNICODE_ISALNUM per cp: alpha OR decimal OR digit OR numeric (any of the four bits)."""
        any4 = BIT["alpha"] | BIT["decimal"] | BIT["digit"] | BIT["numeric"]
        return bool(s) and all(self.props(ord(ch)) & any4 for ch in s)

    def isspace(self, s):
        return self._all(s, BIT["space"])

    def isprintable(self, s):
        return self._all(s, BIT["printable"], empty=True)

    def isascii(self, s):
        return all(ord(ch) < 0x80 for ch in s)

    def isupper(self, s):
        if len(s) == 1:
            return self.has(ord(s), "upper")
        cased = False
        for ch in s:
            w = self.props(ord(ch))
            if w & (BIT["lower"] | BIT["title"]):
                return False
            if w & BIT["upper"]:
                cased = True
        return cased

    def islower(self, s):
        if len(s) == 1:
            return self.has(ord(s), "lower")
        cased = False
        for ch in s:
            w = self.props(ord(ch))
            if w & (BIT["upper"] | BIT["title"]):
                return False
            if w & BIT["lower"]:
                cased = True
        return cased

    def istitle(self, s):
        if len(s) == 1:
            w = self.props(ord(s))
            return bool(w & (BIT["title"] | BIT["upper"]))
        cased = prev = False
        for ch in s:
            w = self.props(ord(ch))
            if w & (BIT["upper"] | BIT["title"]):
                if prev:
                    return False
                prev = cased = True
            elif w & BIT["lower"]:
                if not prev:
                    return False
                prev = cased = True
            else:
                prev = False
        return cased

    def isidentifier(self, s):
        if not s:
            return False
        if not self.has(ord(s[0]), "ident_start"):
            return False
        return all(self.has(ord(ch), "ident_continue") for ch in s[1:])

    # ------------------------------------------------------------------ 3.2 casing
    def _final_sigma(self, cps, i):
        """handle_capital_sigma: the left scan skips Case_Ignorable cps and must stop at a Cased cp; the right scan
        skips Case_Ignorable cps and must reach the end or a non-Cased cp."""
        j = i - 1
        while j >= 0 and self.has(cps[j], "case_ignorable"):
            j -= 1
        final = j >= 0 and self.has(cps[j], "cased")
        if final and i + 1 < len(cps):
            j = i + 1
            while j < len(cps) and self.has(cps[j], "case_ignorable"):
                j += 1
            final = j == len(cps) or not self.has(cps[j], "cased")
        return FINAL_SIGMA if final else SMALL_SIGMA

    def _lower_ucs4(self, cps, i, out):
        c = cps[i]
        if c == SIGMA:
            out.append(self._final_sigma(cps, i))
        else:
            out.extend(self.case_full(c, "lower"))

    def lower(self, s):
        cps = [ord(ch) for ch in s]
        out = []
        for i in range(len(cps)):
            self._lower_ucs4(cps, i, out)
        return "".join(map(chr, out))

    def _map(self, s, kind):
        out = []
        for ch in s:
            out.extend(self.case_full(ord(ch), kind))
        return "".join(map(chr, out))

    def upper(self, s):
        return self._map(s, "upper")

    def casefold(self, s):
        return self._map(s, "fold")

    def title(self, s):
        cps = [ord(ch) for ch in s]
        out = []
        prev_cased = False
        for i, c in enumerate(cps):
            if prev_cased:
                self._lower_ucs4(cps, i, out)
            else:
                out.extend(self.case_full(c, "title"))
            prev_cased = self.has(c, "cased")
        return "".join(map(chr, out))

    def capitalize(self, s):
        cps = [ord(ch) for ch in s]
        if not cps:
            return ""
        out = list(self.case_full(cps[0], "title"))
        for i in range(1, len(cps)):
            self._lower_ucs4(cps, i, out)
        return "".join(map(chr, out))

    def swapcase(self, s):
        cps = [ord(ch) for ch in s]
        out = []
        for i, c in enumerate(cps):
            w = self.props(c)
            if w & BIT["upper"]:
                self._lower_ucs4(cps, i, out)
            elif w & BIT["lower"]:
                out.extend(self.case_full(c, "upper"))
            else:
                out.append(c)
        return "".join(map(chr, out))

    # ------------------------------------------------------------------ 3.3 whitespace
    def strip(self, s):
        return self.rstrip(self.lstrip(s))

    def lstrip(self, s):
        i = 0
        while i < len(s) and self.has(ord(s[i]), "space"):
            i += 1
        return s[i:]

    def rstrip(self, s):
        j = len(s)
        while j > 0 and self.has(ord(s[j - 1]), "space"):
            j -= 1
        return s[:j]

    def split(self, s):
        out, cur, inword = [], [], False
        for ch in s:
            if self.has(ord(ch), "space"):
                if inword:
                    out.append("".join(cur))
                    cur, inword = [], False
            else:
                cur.append(ch)
                inword = True
        if inword:
            out.append("".join(cur))
        return out

    def splitlines(self, s, keepends=False):
        out, i, start, n = [], 0, 0, len(s)
        while i < n:
            if self.has(ord(s[i]), "linebreak"):
                eol = i + 1
                if s[i] == "\r" and i + 1 < n and s[i + 1] == "\n":
                    eol = i + 2
                out.append(s[start:eol] if keepends else s[start:i])
                start = i = eol
            else:
                i += 1
        if start < n:
            out.append(s[start:])
        return out

    # ------------------------------------------------------------------ 3.4 the numeric parsers
    def transform_numeric(self, s):
        """T-NUM (_PyUnicode_TransformDecimalAndSpaceToASCII): cp < 127 kept; isspace -> ' '; a decimal -> its ASCII
        digit; any other cp -> '?' and the output is CUT right after it."""
        out = []
        for ch in s:
            c = ord(ch)
            if c < 127:
                out.append(ch)
                continue
            w = self.props(c)
            if w & BIT["space"]:
                out.append(" ")
                continue
            d = ((w >> DEC_SHIFT) & 0xF) - 1
            if d < 0:
                out.append("?")
                break
            out.append(chr(0x30 + d))
        return "".join(out)

    def repr_str(self, s):
        """unicode_repr: the quote choice, the C escapes, and the printable bit for every cp >= 0x7f."""
        quote = '"' if ("'" in s and '"' not in s) else "'"
        out = [quote]
        words, get, printable = self.props_words, self.props_trie.get, BIT["printable"]
        for ch in s:
            c = ord(ch)
            if ch == quote or ch == "\\":
                out.append("\\" + ch)
            elif ch == "\t":
                out.append("\\t")
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\r":
                out.append("\\r")
            elif c < 0x20 or c == 0x7F:
                out.append("\\x%02x" % c)
            elif c < 0x7F:
                out.append(ch)
            elif words[get(c)] & printable:
                out.append(ch)
            elif c <= 0xFF:
                out.append("\\x%02x" % c)
            elif c <= 0xFFFF:
                out.append("\\u%04x" % c)
            else:
                out.append("\\U%08x" % c)
        out.append(quote)
        return "".join(out)

    def int_(self, s, base=10):
        """int(s, base): T-NUM, then the ASCII parser (CPython's own, on an ASCII string), the message quoting the
        ORIGINAL repr cut to 200 code points (%.200R)."""
        if base != 0 and not 2 <= base <= 36:
            raise ValueError("int() base must be >= 2 and <= 36, or 0")
        t = self.transform_numeric(s)
        if t.endswith("?") and len(t) <= 600:      # a cut '?' never parses (and is far below the digit limit)
            raise ValueError(f"invalid literal for int() with base {base}: {self.repr_str(s)[:200]}")
        try:
            return int(t, base)
        except ValueError as e:
            if str(e).startswith("invalid literal for int()"):
                raise ValueError(f"invalid literal for int() with base {base}: {self.repr_str(s)[:200]}") from None
            raise

    def float_(self, s):
        t = self.transform_numeric(s)
        if t.endswith("?"):                          # the float grammar has no '?'
            raise ValueError(f"could not convert string to float: {self.repr_str(s)}")
        try:
            return float(t)
        except ValueError:
            raise ValueError(f"could not convert string to float: {self.repr_str(s)}") from None

    def complex_(self, s):
        t = self.transform_numeric(s)
        if t.endswith("?") and "_" not in t:        # no underscore to validate first; '?' is never a number
            raise ValueError("complex() arg is a malformed string")
        try:
            return complex(t)
        except ValueError as e:
            if str(e).startswith("could not convert string to complex"):
                raise ValueError(f"could not convert string to complex: {self.repr_str(s)}") from None
            raise

    def decimal_ascii(self, s):
        """_decimal's numeric_as_ascii(u, strip_ws=1, ignore_underscores=1), or None for the empty-result failure."""
        cps = [ord(ch) for ch in s]
        j, k = 0, len(cps)
        while j < k and self.has(cps[j], "space"):
            j += 1
        while j < k and self.has(cps[k - 1], "space"):
            k -= 1
        out = []
        for c in cps[j:k]:
            if c == 0x5F:
                continue
            if 0 < c <= 127:
                out.append(chr(c))
                continue
            if self.has(c, "space"):
                out.append(" ")
                continue
            d = self.decimal(c)
            if d < 0:
                return ""
            out.append(chr(0x30 + d))
        return "".join(out)

    def decimal_(self, s):
        import decimal
        return decimal.Decimal(self.decimal_ascii(s))

    def fraction_ascii(self, s):
        """Map each cp to an ASCII cp that Lib/fractions.py's _RATIONAL_FORMAT (\\s = isspace, \\d = isdecimal under
        re.IGNORECASE) classifies the same way; a cp no class of the grammar matches maps to NUL."""
        out = []
        for ch in s:
            c = ord(ch)
            if c < 0x80:
                out.append(ch)
            elif self.has(c, "space"):
                out.append(" ")
            elif self.decimal(c) >= 0:
                out.append(chr(0x30 + self.decimal(c)))
            else:
                out.append("\x00")
        return "".join(out)

    def fraction_(self, s):
        import fractions
        t = self.fraction_ascii(s)
        if "\x00" in t:                             # no class of the grammar matches NUL
            raise ValueError(f"Invalid literal for Fraction: {self.repr_str(s)}")
        try:
            return fractions.Fraction(t)
        except ValueError:
            raise ValueError(f"Invalid literal for Fraction: {self.repr_str(s)}") from None

    def format_int_1(self, v, ch):
        """format(v, ch) for a ONE-code-point spec: a non-ASCII decimal is a width (get_integer reads Unicode
        decimals); an ASCII spec is CPython's own; anything else is an invalid specifier."""
        c = ord(ch)
        if c < 0x80:
            return format(v, ch)
        d = self.decimal(c)
        if d >= 0:
            return format(v, str(d)) if d else format(v, "")
        # unknown_presentation_type: a one-cp spec is a presentation type; cp >= 128 prints as backslash-x-hex
        raise ValueError("Unknown format code '\\x%x' for object of type '%s'" % (c, type(v).__name__))

    # ------------------------------------------------------------------ 3.7 normalization
    def _decompose(self, cp, compat, out):
        if S_BASE <= cp < S_BASE + S_COUNT:
            si = cp - S_BASE
            out.append(L_BASE + si // N_COUNT)
            out.append(V_BASE + (si % N_COUNT) // T_COUNT)
            t = si % T_COUNT
            if t:
                out.append(T_BASE + t)
            return
        d = self.decomposition(cp)
        if d is None or (d[0] and not compat):
            out.append(cp)
            return
        for x in d[1]:
            self._decompose(x, compat, out)

    def _nfd(self, s, compat):
        out = []
        for ch in s:
            self._decompose(ord(ch), compat, out)
        # canonical ordering: a stable sort of every run of non-starters by ccc
        i, n = 0, len(out)
        while i < n:
            if self.ccc(out[i]) == 0:
                i += 1
                continue
            j = i
            while j < n and self.ccc(out[j]) != 0:
                j += 1
            if j - i > 1:
                out[i:j] = sorted(out[i:j], key=self.ccc)
            i = j
        return out

    def _compose_pair(self, a, b):
        if L_BASE <= a < L_BASE + L_COUNT and V_BASE <= b < V_BASE + V_COUNT:
            return S_BASE + ((a - L_BASE) * V_COUNT + (b - V_BASE)) * T_COUNT
        if S_BASE <= a < S_BASE + S_COUNT and (a - S_BASE) % T_COUNT == 0 and T_BASE < b < T_BASE + T_COUNT:
            return a + (b - T_BASE)
        return self.comp.get((a, b))

    def _compose(self, cps):
        out = []
        si = -1
        last_cc = 0
        for c in cps:
            cc = self.ccc(c)
            if si >= 0 and (len(out) - 1 == si or (last_cc != 0 and last_cc < cc)):
                comp = self._compose_pair(out[si], c)
                if comp is not None:
                    out[si] = comp
                    continue
            if cc == 0:
                si = len(out)
            last_cc = cc
            out.append(c)
        return out

    def normalize(self, form, s):
        if form not in ("NFC", "NFD", "NFKC", "NFKD"):
            raise ValueError("invalid normalization form")
        compat = form in ("NFKC", "NFKD")
        cps = self._nfd(s, compat)
        if form in ("NFC", "NFKC"):
            cps = self._compose(cps)
        return "".join(map(chr, cps))

    def is_normalized(self, form, s):
        return self.normalize(form, s) == s

    # ------------------------------------------------------------------ 3.5 comparison
    @staticmethod
    def cp_cmp(a, b):
        """Code-point order (requirements 3.5): -1, 0 or 1."""
        x, y = [ord(ch) for ch in a], [ord(ch) for ch in b]
        return (x > y) - (x < y)


_DEFAULT = None


def default():
    """The committed blob, decoded once."""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = UCD.load()
    return _DEFAULT


def verify_manifest(blob: bytes, manifest: dict, pin: dict | None = None) -> list:
    """Every exported table lies INSIDE the hashed blob and matches its sha256 (validation V-U1): the manifest names
    exactly SUBTABLES, each [offset, offset + length) is the directory's and lies inside the blob, each per-sub-table
    sha256 is the sha256 of those bytes, and the blob sha256 equals the manifest's and (if given) UCD_PIN's.
    Returns the problems (empty = consistent)."""
    import hashlib
    probs = []
    sha = hashlib.sha256(blob).hexdigest()
    if manifest.get("blob", {}).get("sha256") != sha or manifest.get("blob", {}).get("length") != len(blob):
        probs.append(f"blob sha256/length {sha}/{len(blob)} != the manifest's {manifest.get('blob')}")
    if pin is not None and pin.get("sha256") != sha:
        probs.append(f"UCD_PIN.sha256 {pin.get('sha256')} != the blob's {sha}")
    if pin is not None and manifest.get("pin") != pin:
        probs.append(f"the manifest pin {manifest.get('pin')} != UCD_PIN {pin}")
    subs = manifest.get("subtables", {})
    if set(subs) != set(SUBTABLES):
        probs.append(f"manifest sub-tables {sorted(subs)} != {sorted(SUBTABLES)} (an exported table outside the blob)")
    try:
        directory = read_directory(blob)
    except UCDFormatError as e:
        return probs + [f"blob header does not decode: {e}"]
    for name, ent in subs.items():
        o, ln = ent.get("offset", -1), ent.get("length", -1)
        if directory.get(name) != (o, ln):
            probs.append(f"{name}: manifest [{o}, +{ln}) != the blob directory {directory.get(name)}")
            continue
        if not (0 <= o and o + ln <= len(blob)):
            probs.append(f"{name}: [{o}, +{ln}) lies outside the blob")
            continue
        if hashlib.sha256(blob[o:o + ln]).hexdigest() != ent.get("sha256"):
            probs.append(f"{name}: sha256 of its bytes != the manifest's")
    try:
        UCD(blob)
    except (UCDFormatError, struct.error, IndexError, ValueError) as e:
        probs.append(f"blob does not decode: {e}")
    return probs


def read_directory(blob: bytes) -> dict:
    """{name: (offset, length)} from the header alone (no sub-table is decoded)."""
    if blob[:8] != MAGIC or len(blob) < 12:
        raise UCDFormatError("bad magic / format version")
    n = _u32(blob, 8)
    if len(blob) < 12 + 16 * n:
        raise UCDFormatError("truncated directory")
    out = {}
    for i in range(n):
        e = 12 + 16 * i
        out[blob[e:e + 8].rstrip(b"\x00").decode("ascii", "replace")] = (_u32(blob, e + 8), _u32(blob, e + 12))
    return out


def mutant(blob: bytes, kind: str) -> "UCD":
    """A DATA-level mutant of the decoded tables (validation V-U2's paired controls; the lookups are untouched):
    `ascii-only`  every PROPS entry >= 0x80 read as the all-zero word and every CASE entry >= 0x80 as the identity;
    `flag-swap`   the `lower` and `upper` bits exchanged in every PROPS word;
    `decimal-offset` every decimal value + 1."""
    u = UCD(blob)
    if kind == "ascii-only":
        zero = u.props_words.index(0)
        pget, cget = u.props_trie.get, u.case_trie.get
        u.props_trie.get = lambda cp: pget(cp) if cp < 0x80 else zero
        u.case_trie.get = lambda cp: cget(cp) if cp < 0x80 else 0
    elif kind == "flag-swap":
        lo, up = BIT["lower"], BIT["upper"]
        u.props_words = tuple((w & ~(lo | up)) | (up if w & lo else 0) | (lo if w & up else 0) for w in u.props_words)
    elif kind == "decimal-offset":
        m = 0xF << DEC_SHIFT
        u.props_words = tuple((w & ~m) | ((((w >> DEC_SHIFT) & 0xF) + 1) << DEC_SHIFT) if (w >> DEC_SHIFT) & 0xF else w
                              for w in u.props_words)
    else:
        raise ValueError(kind)
    return u
