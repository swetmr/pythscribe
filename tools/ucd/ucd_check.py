"""ucd_check -- bind `ucd_ref` to the LIVE interpreter: the ONE comparison used by the generator's self-check
(requirements R-U-G3) and by validation V-U2's ucd_ref leg (tests/pythscribe/unicode/test_ucd_ref_exhaustive.py).

Every single-code-point operation of requirements section 3 is listed once in SINGLE_CP_OPS as a pair
(CPython side, reference side). An outcome is ("ok", value) or ("err", exception type name, message), so a
difference in exception KIND or MESSAGE is a mismatch, exactly as in the PBT property (V-U4).

The contextual corpus (`ctx_corpus`) is the committed evidence generator `gen_ctx.py`, promoted: the same seed,
the same pools, plus the named Final_Sigma / title / normalization witnesses of requirements 3.2 and 3.7.
"""
from __future__ import annotations

import random
import unicodedata

from ucd_ref import MAX_CP, UCD

try:                                   # absent on non-CPython interpreters; the generator refuses those anyway
    import _sre
except ImportError:                    # pragma: no cover
    _sre = None


def outcome(fn, *args):
    try:
        v = fn(*args)
    except Exception as e:             # noqa: BLE001 - the exception kind and text ARE the observable
        return ("err", type(e).__name__, str(e))
    try:
        if isinstance(v, (float, complex)):        # repr: NaN, -0.0 and the complex parts compare exactly
            return ("ok", type(v).__name__, repr(v))
        if type(v).__name__ in ("Decimal", "Fraction"):
            return ("ok", type(v).__name__, str(v))
    except ValueError as e:                        # e.g. a Fraction past the int-to-str digit limit: compare the refusal
        return ("ok", type(v).__name__, f"<str() raised ValueError: {e}>")
    return ("ok", v)


def _casefix_live():
    import re._casefix as cf      # 3.11+; the pinned oracle is 3.14.7
    return cf._EXTRA_CASES


def _dec(s):
    import decimal
    return decimal.Decimal(s)


def _frac(s):
    import fractions
    return fractions.Fraction(s)


SIGMA = "Σ"

# name -> (CPython(ch), reference(ucd, ch)). The reference side never calls the interpreter's Unicode data.
SINGLE_CP_OPS = {
    # 3.1 predicates (single code point)
    "isalpha": (str.isalpha, lambda u, c: u.isalpha(c)),
    "isdecimal": (str.isdecimal, lambda u, c: u.isdecimal(c)),
    "isdigit": (str.isdigit, lambda u, c: u.isdigit(c)),
    "isnumeric": (str.isnumeric, lambda u, c: u.isnumeric(c)),
    "isalnum": (str.isalnum, lambda u, c: u.isalnum(c)),
    "isspace": (str.isspace, lambda u, c: u.isspace(c)),
    "isupper": (str.isupper, lambda u, c: u.isupper(c)),
    "islower": (str.islower, lambda u, c: u.islower(c)),
    "istitle": (str.istitle, lambda u, c: u.istitle(c)),
    "isprintable": (str.isprintable, lambda u, c: u.isprintable(c)),
    "isidentifier": (str.isidentifier, lambda u, c: u.isidentifier(c)),
    "ident_continue": (lambda c: ("a" + c).isidentifier(), lambda u, c: u.isidentifier("a" + c)),
    "upper_ctx": (lambda c: ("A" + c).isupper(), lambda u, c: u.isupper("A" + c)),
    "lower_ctx": (lambda c: ("a" + c).islower(), lambda u, c: u.islower("a" + c)),
    "title_ctx": (lambda c: ("A" + c).istitle(), lambda u, c: u.istitle("A" + c)),
    # 3.3 whitespace + line breaks
    "splitlines": (lambda c: ("a" + c + "b").splitlines(), lambda u, c: u.splitlines("a" + c + "b")),
    "splitlines_keep": (lambda c: ("a" + c + "b").splitlines(True), lambda u, c: u.splitlines("a" + c + "b", True)),
    "strip": (lambda c: (c + "x" + c).strip(), lambda u, c: u.strip(c + "x" + c)),
    "split": (lambda c: ("a" + c + "b").split(), lambda u, c: u.split("a" + c + "b")),
    # 3.2 casing
    "lower": (str.lower, lambda u, c: u.lower(c)),
    "upper": (str.upper, lambda u, c: u.upper(c)),
    "casefold": (str.casefold, lambda u, c: u.casefold(c)),
    "title": (str.title, lambda u, c: u.title(c)),
    "capitalize": (str.capitalize, lambda u, c: u.capitalize(c)),
    "swapcase": (str.swapcase, lambda u, c: u.swapcase(c)),
    # the Cased / Case_Ignorable behavioural probes (R-U-G2) through the reference's own Final_Sigma / title
    "cased_probe": (lambda c: (c + "a").title(), lambda u, c: u.title(c + "a")),
    "ci_probe_A": (lambda c: ("A" + c + SIGMA).lower(), lambda u, c: u.lower("A" + c + SIGMA)),
    "ci_probe_0": (lambda c: ("0" + c + SIGMA).lower(), lambda u, c: u.lower("0" + c + SIGMA)),
    "sigma_right": (lambda c: ("A" + SIGMA + c).lower(), lambda u, c: u.lower("A" + SIGMA + c)),
    # 3.7 unicodedata
    "NFC": (lambda c: unicodedata.normalize("NFC", c), lambda u, c: u.normalize("NFC", c)),
    "NFD": (lambda c: unicodedata.normalize("NFD", c), lambda u, c: u.normalize("NFD", c)),
    "NFKC": (lambda c: unicodedata.normalize("NFKC", c), lambda u, c: u.normalize("NFKC", c)),
    "NFKD": (lambda c: unicodedata.normalize("NFKD", c), lambda u, c: u.normalize("NFKD", c)),
    "combining": (unicodedata.combining, lambda u, c: u.ccc(ord(c))),
    "decimal_value": (lambda c: unicodedata.decimal(c, -1), lambda u, c: u.decimal(ord(c))),
    # 3.6 repr
    "repr": (repr, lambda u, c: u.repr_str(c)),
    # 3.4-3.4c, 3.9 the parsers on one cp (V-U2's list)
    "int1": (int, lambda u, c: u.int_(c)),
    "float1": (float, lambda u, c: u.float_(c)),
    "intws": (lambda c: int(c + "5" + c), lambda u, c: u.int_(c + "5" + c)),
    "floatws": (lambda c: float(c + "1.5" + c), lambda u, c: u.float_(c + "1.5" + c)),
    "complex1": (complex, lambda u, c: u.complex_(c)),
    "decimalws": (lambda c: _dec(c + "1" + c), lambda u, c: u.decimal_(c + "1" + c)),
    "fractionws": (lambda c: _frac(c + "1" + c), lambda u, c: u.fraction_(c + "1" + c)),
    "format1": (lambda c: format(5, c), lambda u, c: u.format_int_1(5, c)),
    # R-DEP-1 / R-DEP-2 (the regex spec's exports under the same pin)
    "sre_tolower": (lambda c: _sre.unicode_tolower(ord(c)), lambda u, c: u.simple_lower(ord(c))),
    "sre_iscased": (lambda c: bool(_sre.unicode_iscased(ord(c))), lambda u, c: u.sre_iscased(ord(c))),
    "upper_first": (lambda c: ord(c.upper()[0]), lambda u, c: u.simple_upper(ord(c))),
    "title_first": (lambda c: ord(c.title()[0]), lambda u, c: u.simple_title(ord(c))),
    "casefix": (lambda c: tuple(sorted(_casefix_live().get(ord(c), ()))), lambda u, c: tuple(sorted(u.casefix(ord(c))))),
}

OP_FAMILIES = {
    "predicates": ("isalpha", "isdecimal", "isdigit", "isnumeric", "isalnum", "isspace", "isupper", "islower",
                   "istitle", "isprintable", "isidentifier", "ident_continue", "upper_ctx", "lower_ctx", "title_ctx"),
    "whitespace": ("splitlines", "splitlines_keep", "strip", "split"),
    "casing": ("lower", "upper", "casefold", "title", "capitalize", "swapcase", "cased_probe", "ci_probe_A",
               "ci_probe_0", "sigma_right"),
    "unicodedata": ("NFC", "NFD", "NFKC", "NFKD", "combining", "decimal_value"),
    "repr": ("repr",),
    "numeric": ("int1", "float1", "intws", "floatws", "complex1", "decimalws", "fractionws", "format1"),
    "rdep": ("sre_tolower", "sre_iscased", "upper_first", "title_first", "casefix"),
}
assert sorted(o for f in OP_FAMILIES.values() for o in f) == sorted(SINGLE_CP_OPS), "every op in exactly one family"


def sweep(ucd: UCD, ops, cps=range(MAX_CP), limit=8):
    """{op: [(cp, cpython outcome, reference outcome), ...]} (at most `limit` witnesses per op) and the per-op
    mismatch COUNTS, over `cps`. One process, sequential (the validation process caps)."""
    witnesses, counts = {}, {}
    chars = [chr(cp) for cp in cps]
    for op in ops:
        py_fn, ref_fn = SINGLE_CP_OPS[op]
        try:
            # fast path for ops that never raise: compare the raw values (and their types: True == 1, 0.0 == -0.0)
            suspects = [ch for ch in chars if (a := py_fn(ch)) != (b := ref_fn(ucd, ch)) or type(a) is not type(b)
                        or (type(a) is float and repr(a) != repr(b))]
        except Exception:              # noqa: BLE001 - an op that raises on some cp: compare full outcomes
            suspects = chars
        bad, n = [], 0
        for ch in suspects:
            a, b = outcome(py_fn, ch), outcome(ref_fn, ucd, ch)
            if a != b:
                n += 1
                if len(bad) < limit:
                    bad.append((ord(ch), a, b))
        counts[op] = n
        if n:
            witnesses[op] = bad
    return witnesses, counts


# ------------------------------------------------------------------ the contextual corpus (gen_ctx.py, promoted)
CTX_POOL = (
    list("aAzZ09 _-.'") + ["Σ", "σ", "ς", "Α", "α", "ͅ", "ʰ", "·",
    "̇", "́", "İ", "ı", "ß", "ẞ", "ﬁ", "ǅ", "Ǆ", "ǆ",
    "ᾈ", "ŉ", "ΐ", "Ⅰ", "Ⓐ", "ª", "º", "’", "­", "‍",
    "٠", "١", "٥", "۳", "１", "０", "²", "½", "三", "　",
    " ", "\u0085", "\x1c", "\x1f", " ", "﻿", "᠎", "​", "\U0001d7d9", "\U00010400",
    "\U00010428", "\U0001e922", "\U0001f600", "ͅ", "ᾀ", "Ⴀ", "ⴀ", "Ꟁ", "և",
    "\U00016e40", "\U0001e900", "\udc00", "\ud800", "Å", "Å", "Ḋ", "̣", "ﬃ",
    # (MU0 additions) Hangul jamo + syllables and more combining runs for the composition paths
    "ᄀ", "ᅡ", "ᆨ", "가", "각", "ཱ", "ི", "̈́", "̕", "̛"]
)
CTX_OPS = ("lower", "upper", "casefold", "title", "capitalize", "swapcase", "isalpha", "isalnum", "isdigit",
           "isdecimal", "isnumeric", "isspace", "isupper", "islower", "istitle", "isprintable", "isidentifier",
           "strip", "split", "splitlines", "NFC", "NFD", "NFKC", "NFKD", "int", "float", "complex", "Decimal",
           "Fraction", "repr")
CTX_WITNESSES = (
    "ΟΔΟΣ", "ΣΑ", "ʰΣʰ", "AΣʰ", "AΣʰb",
    "ΑΣ", "aΣ", "ΣΣ", "ΑΣ Α", "it's", "ǆab", "ᾀx",
    "각", "각", "ẹ́", "ẹ́", "Å", "Ḍ̇",
    "ཱི", "à֮̀̕b", "ΐ́", "Ǻ", "힣",
)


def ctx_corpus(n_ctx=6000, n_num=4000, seed=20260925):
    """The seeded multi-cp corpus (evidence/differential/gen_ctx.py, same seed and pools, plus witnesses)."""
    rnd = random.Random(seed)
    out = list(CTX_WITNESSES)
    for _ in range(n_ctx):
        n = rnd.randint(1, 6)
        out.append("".join(rnd.choice(CTX_POOL) for _ in range(n)))
    dig = ["0", "1", "5", "9", "١", "٥", "１", "５", "\U0001d7d9", "۵", "๓"]
    ws = [" ", "\t", "　", " ", "\u0085", "\x1c", "﻿", " ", ""]
    for _ in range(n_num):
        body = "".join(rnd.choice(dig + ["_"]) for _ in range(rnd.randint(1, 5)))
        if rnd.random() < 0.5:
            body += "." + "".join(rnd.choice(dig) for _ in range(rnd.randint(0, 3)))
        if rnd.random() < 0.2:
            body += rnd.choice(["e", "E"]) + rnd.choice(["", "+", "-"]) + rnd.choice(dig)
        out.append(rnd.choice(ws) + rnd.choice(["", "+", "-"]) + body + rnd.choice(ws))
    return out


def _ctx_fns(op):
    if op in ("NFC", "NFD", "NFKC", "NFKD"):
        return (lambda s: unicodedata.normalize(op, s)), (lambda u, s: u.normalize(op, s))
    if op == "int":
        return int, (lambda u, s: u.int_(s))
    if op == "float":
        return float, (lambda u, s: u.float_(s))
    if op == "complex":
        return complex, (lambda u, s: u.complex_(s))
    if op == "Decimal":
        return _dec, (lambda u, s: u.decimal_(s))
    if op == "Fraction":
        return _frac, (lambda u, s: u.fraction_(s))
    if op == "repr":
        return repr, (lambda u, s: u.repr_str(s))
    return getattr(str, op), (lambda u, s: getattr(u, op)(s))


def ctx_check(ucd: UCD, corpus=None, limit=8):
    """{op: [(s, cpython, reference), ...]} over the contextual corpus; empty = the reference agrees."""
    corpus = ctx_corpus() if corpus is None else corpus
    bad = {}
    for op in CTX_OPS:
        py_fn, ref_fn = _ctx_fns(op)
        for s in corpus:
            a, b = outcome(py_fn, s), outcome(ref_fn, ucd, s)
            if a != b:
                bad.setdefault(op, [])
                if len(bad[op]) < limit:
                    bad[op].append((s, a, b))
    return bad
