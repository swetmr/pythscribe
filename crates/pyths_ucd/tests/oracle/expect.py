"""expect.py -- the expectation stream for `cargo test -p pyths_ucd` (plan MU2 2.2; validation V-U2's pyths_ucd leg).

    py -3.14 crates/pyths_ucd/tests/oracle/expect.py <phase>        (binary records on stdout)

Every operation's expected value per input, computed by the pure-Python reference `tools/ucd/ucd_ref.py` (itself
bound to CPython 3.14.7 over all 0x110000 cps by tests/pythscribe/unicode/test_ucd_ref_exhaustive.py), except the
"rdep" phase, which reads the LIVE interpreter (requirements R-U-G7 r7: `_sre.unicode_tolower`, the first cp of
`str.upper()`, `_sre.unicode_iscased`, `re._casefix._EXTRA_CASES`, the `str` predicates). It refuses any interpreter
but CPython 3.14 with unidata 16.0.0 (the pin).

Format (little-endian): b"PYUCDX1\\n", then records:
    b"C" u32 n, n x (u32 len, UTF-8 bytes)                  the corpus (domain 2)
    b"O" u16 len, name, u8 domain, u32 count, count x value  one operation; domain 0 = every cp 0..0x110000,
                                                             1 = every scalar value (no U+D800..U+DFFF), 2 = the corpus
    b"E" u32 number of O records                             the end (a truncated stream is RED on the Rust side)
value: b"b" u8 | b"i" i32 | b"s" u32 len + UTF-8 | b"x" (equal to the op's input) | b"l" u32 n + n x (u32 len + UTF-8)
       | b"c" u8 n + n x u32 | b"n" (none)
The input of every op is built by the SAME rule on both sides (the Rust table in tests/oracle.rs names it); a
disagreement in the rule is a mismatch, never a silent pass.
"""
from __future__ import annotations

import os
import struct
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(HERE))))
sys.path.insert(0, os.path.join(REPO, "tools", "ucd"))
import ucd_check  # noqa: E402
import ucd_ref  # noqa: E402

MAX_CP = 0x110000
SIGMA = "Σ"
CMP_ALPHABET = (0x41, 0x7F, 0x80, 0xD7FF, 0xE000, 0xFF5A, 0xFFFD, 0xFFFF, 0x10000, 0x1F600, 0x10FFFF)


def refuse():
    if sys.version_info[:2] != (3, 14) or unicodedata.unidata_version != "16.0.0":
        sys.stderr.write(f"expect.py refuses CPython {sys.version.split()[0]} / Unicode {unicodedata.unidata_version}: "
                         "the pinned oracle is CPython 3.14 with unidata 16.0.0\n")
        sys.exit(2)


class Out:
    def __init__(self):
        self.parts = [b"PYUCDX1\n"]
        self.nops = 0

    def corpus(self, strings):
        self.parts.append(b"C" + struct.pack("<I", len(strings)))
        for s in strings:
            b = s.encode("utf-8")
            self.parts.append(struct.pack("<I", len(b)) + b)

    def op(self, name, domain, inputs, values):
        """`inputs` is the per-element input string (or None where 'x' never applies)."""
        nb = name.encode("ascii")
        vals = list(values)
        self.parts.append(b"O" + struct.pack("<H", len(nb)) + nb + struct.pack("<BI", domain, len(vals)))
        self.parts.append(b"".join(enc(v, inputs[i] if inputs is not None else None) for i, v in enumerate(vals)))
        self.nops += 1

    def finish(self):
        self.parts.append(b"E" + struct.pack("<I", self.nops))
        sys.stdout.buffer.write(b"".join(self.parts))
        sys.stdout.buffer.flush()


def enc(v, inp):
    if isinstance(v, bool):
        return b"b" + bytes([v])
    if isinstance(v, int):
        return b"i" + struct.pack("<i", v)
    if isinstance(v, str):
        if inp is not None and v == inp:
            return b"x"
        b = v.encode("utf-8")
        return b"s" + struct.pack("<I", len(b)) + b
    if isinstance(v, list):
        return b"l" + struct.pack("<I", len(v)) + b"".join(struct.pack("<I", len(e.encode("utf-8"))) + e.encode("utf-8")
                                                          for e in v)
    if isinstance(v, tuple):
        return b"c" + bytes([len(v)]) + struct.pack(f"<{len(v)}I", *v)
    if v is None:
        return b"n"
    raise TypeError(type(v))


ALL = range(MAX_CP)
SCALAR = [cp for cp in ALL if not 0xD800 <= cp <= 0xDFFF]

# name -> (input builder from the 1-cp string c, reference(u, input)); the Rust table mirrors the builders
STR_OPS = {
    # predicates
    "isalpha": (lambda c: c, lambda u, s: u.isalpha(s)),
    "isdecimal": (lambda c: c, lambda u, s: u.isdecimal(s)),
    "isdigit": (lambda c: c, lambda u, s: u.isdigit(s)),
    "isnumeric": (lambda c: c, lambda u, s: u.isnumeric(s)),
    "isalnum": (lambda c: c, lambda u, s: u.isalnum(s)),
    "isspace": (lambda c: c, lambda u, s: u.isspace(s)),
    "isupper": (lambda c: c, lambda u, s: u.isupper(s)),
    "islower": (lambda c: c, lambda u, s: u.islower(s)),
    "istitle": (lambda c: c, lambda u, s: u.istitle(s)),
    "isprintable": (lambda c: c, lambda u, s: u.isprintable(s)),
    "isidentifier": (lambda c: c, lambda u, s: u.isidentifier(s)),
    "isascii": (lambda c: c, lambda u, s: u.isascii(s)),
    "ident_continue": (lambda c: "a" + c, lambda u, s: u.isidentifier(s)),
    "upper_ctx": (lambda c: "A" + c, lambda u, s: u.isupper(s)),
    "lower_ctx": (lambda c: "a" + c, lambda u, s: u.islower(s)),
    "title_ctx": (lambda c: "A" + c, lambda u, s: u.istitle(s)),
    # whitespace
    "strip": (lambda c: c + "x" + c, lambda u, s: u.strip(s)),
    "lstrip": (lambda c: c + "x" + c, lambda u, s: u.lstrip(s)),
    "rstrip": (lambda c: c + "x" + c, lambda u, s: u.rstrip(s)),
    "split": (lambda c: "a" + c + "b", lambda u, s: u.split(s)),
    "splitlines": (lambda c: "a" + c + "b", lambda u, s: u.splitlines(s)),
    "splitlines_keep": (lambda c: "a" + c + "b", lambda u, s: u.splitlines(s, True)),
    # casing
    "lower": (lambda c: c, lambda u, s: u.lower(s)),
    "upper": (lambda c: c, lambda u, s: u.upper(s)),
    "casefold": (lambda c: c, lambda u, s: u.casefold(s)),
    "title": (lambda c: c, lambda u, s: u.title(s)),
    "capitalize": (lambda c: c, lambda u, s: u.capitalize(s)),
    "swapcase": (lambda c: c, lambda u, s: u.swapcase(s)),
    "cased_probe": (lambda c: c + "a", lambda u, s: u.title(s)),
    "ci_probe_A": (lambda c: "A" + c + SIGMA, lambda u, s: u.lower(s)),
    "ci_probe_0": (lambda c: "0" + c + SIGMA, lambda u, s: u.lower(s)),
    "sigma_right": (lambda c: "A" + SIGMA + c, lambda u, s: u.lower(s)),
    # normalization
    "NFC": (lambda c: c, lambda u, s: u.normalize("NFC", s)),
    "NFD": (lambda c: c, lambda u, s: u.normalize("NFD", s)),
    "NFKC": (lambda c: c, lambda u, s: u.normalize("NFKC", s)),
    "NFKD": (lambda c: c, lambda u, s: u.normalize("NFKD", s)),
    # numeric text
    "tnum": (lambda c: c, lambda u, s: u.transform_numeric(s)),
    "tnum_ws": (lambda c: c + "5" + c, lambda u, s: u.transform_numeric(s)),
}

PHASES = {   # each phase stays well under the 60 s child cap (measured 5-25 s on the dev machine)
    "predA": ("isalpha", "isdecimal", "isdigit", "isnumeric", "isalnum"),
    "predB": ("isspace", "isupper", "islower", "istitle"),
    "predC": ("isprintable", "isidentifier", "isascii"),
    "predD": ("ident_continue", "upper_ctx", "lower_ctx", "title_ctx"),
    "wsA": ("strip", "lstrip", "rstrip"),
    "wsB": ("split", "splitlines", "splitlines_keep"),
    "caseA": ("lower", "upper", "casefold", "title", "capitalize", "swapcase"),
    "caseB": ("cased_probe", "ci_probe_A"),
    "caseC": ("ci_probe_0", "sigma_right"),
    "norm": ("NFC", "NFD", "NFKC", "NFKD"),
    "num": ("tnum", "tnum_ws"),
}

CTX_OPS = ("lower", "upper", "casefold", "title", "capitalize", "swapcase", "isalpha", "isalnum", "isdigit",
           "isdecimal", "isnumeric", "isspace", "isupper", "islower", "istitle", "isprintable", "isidentifier",
           "isascii", "strip", "lstrip", "rstrip", "split", "splitlines", "splitlines_keep", "NFC", "NFD", "NFKC",
           "NFKD", "is_nfc", "is_nfd", "is_nfkc", "is_nfkd", "tnum")
CTX_REF = {
    **{k: v[1] for k, v in STR_OPS.items()},
    "is_nfc": lambda u, s: u.is_normalized("NFC", s),
    "is_nfd": lambda u, s: u.is_normalized("NFD", s),
    "is_nfkc": lambda u, s: u.is_normalized("NFKC", s),
    "is_nfkd": lambda u, s: u.is_normalized("NFKD", s),
}


def ctx_corpus():
    """ucd_check's contextual corpus (Final_Sigma, title/capitalize/swapcase, composition runs, numeric text), minus
    the strings holding a surrogate (UTF-8 cannot carry one; a WASM kernel never holds one, R-U-W5), plus the empty
    string and whitespace/line-break mixes for the scanners."""
    base = [s for s in ucd_check.ctx_corpus() if not any(0xD800 <= ord(ch) <= 0xDFFF for ch in s)]
    extra = ["", " ", "　a　", "a\r\nb\rc\nd\x85e f ", "\x1c\x1d\x1e\x1f", " \t x  y ",
             "\r\n\r\n", "a\n", "\n", "﻿x﻿", "١٢٣", " -١_٢ ", "１.５e٣"]
    seen, out = set(), []
    for s in extra + base:
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def cmp_corpus():
    """Every string of length 0..3 over the non-surrogate boundary alphabet of requirements 3.5, in CPython order."""
    out = [""]
    layer = [""]
    for _ in range(3):
        layer = [p + chr(c) for p in layer for c in CMP_ALPHABET]
        out += layer
    return out


def main():
    refuse()
    phase = sys.argv[1]
    o = Out()
    u = ucd_ref.default()
    if phase == "lookupA":
        o.op("props_word", 0, None, (u.props(cp) for cp in ALL))
        o.op("decimal", 0, None, (u.decimal(cp) for cp in ALL))
        o.op("ccc", 0, None, (u.ccc(cp) for cp in ALL))

        def dec(cp):
            d = u.decomposition(cp)
            return None if d is None else (int(d[0]),) + d[1]
        o.op("decomp", 0, None, (dec(cp) for cp in ALL))
    elif phase == "lookupB":
        for k in ucd_ref.CASE_KINDS:
            o.op(f"case_{k}", 0, None, (u.case_full(cp, k) for cp in ALL))
    elif phase == "rdep":
        import _sre
        import re._casefix as cf
        extra = cf._EXTRA_CASES
        chars = [chr(cp) for cp in ALL]
        o.op("lower_first", 0, None, (_sre.unicode_tolower(cp) for cp in ALL))
        o.op("upper_first", 0, None, (ord(c.upper()[0]) for c in chars))
        o.op("is_cased", 0, None, (bool(_sre.unicode_iscased(cp)) for cp in ALL))
        o.op("casefix", 0, None, (tuple(sorted(extra.get(cp, ()))) for cp in ALL))
        o.op("is_decimal", 0, None, (c.isdecimal() for c in chars))
        o.op("is_alnum", 0, None, (c.isalnum() for c in chars))
        o.op("is_space", 0, None, (c.isspace() for c in chars))
        o.op("is_linebreak", 0, None, ((("a" + c + "b").splitlines() == ["a", "b"]) for c in chars))
    elif phase in PHASES:
        chars = [chr(cp) for cp in SCALAR]
        for name in PHASES[phase]:
            build, ref = STR_OPS[name]
            inputs = [build(c) for c in chars]
            o.op(name, 1, inputs, [ref(u, s) for s in inputs])
    elif phase == "ctx":
        corpus = ctx_corpus()
        o.corpus(corpus)
        for name in CTX_OPS:
            ref = CTX_REF[name]
            o.op(name, 2, corpus, [ref(u, s) for s in corpus])
    elif phase == "cmp":
        corpus = cmp_corpus()
        order = sorted(range(len(corpus)), key=lambda i: corpus[i])   # CPython's own str order
        rank = [0] * len(corpus)
        for r, i in enumerate(order):
            rank[i] = r
        o.corpus(corpus)
        o.op("rank", 2, None, rank)
    else:
        sys.stderr.write(f"unknown phase {phase!r}\n")
        sys.exit(2)
    o.finish()


if __name__ == "__main__":
    main()
