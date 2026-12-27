"""V-U4 strategies (spec 25-09-26-lib-full-unicode-strings, validation V-U4): all-plane strings and the grammars of
every str -> number / format / json / strptime / fromisoformat parser of requirements section 3.

The pools come from the PINNED tables (tools/ucd/ucd_ref.py over ucd/ucd-16.0.0.bin), so they are the same on every
interpreter. Hypothesis runs `derandomize=True` (`draw`), and the load-bearing witnesses are pinned `@example`s, so a
control never depends on the generator's luck.
"""
from __future__ import annotations

import functools

from hypothesis import HealthCheck, Phase, example, given, settings
from hypothesis import strategies as st

import _oracle

ucd_ref = _oracle.ucd_ref
MIN_EXAMPLES = 500


@functools.lru_cache(maxsize=None)
def pools() -> dict:
    u = ucd_ref.default()
    cased, ci, nd, spaces, comb, precomp, astral_alpha = [], [], [], [], [], [], []
    for cp in range(ucd_ref.MAX_CP):
        w = u.props(cp)
        if w & ucd_ref.BIT["cased"]:
            cased.append(cp)
        if w & ucd_ref.BIT["case_ignorable"]:
            ci.append(cp)
        if w & ucd_ref.BIT["decimal"]:
            nd.append(cp)
        if w & ucd_ref.BIT["space"]:
            spaces.append(cp)
        if u.ccc(cp):
            comb.append(cp)
        d = u.decomposition(cp)
        if d and not d[0]:
            precomp.append(cp)
        if cp >= 0x10000 and w & ucd_ref.BIT["alpha"]:
            astral_alpha.append(cp)
    return {
        "cased": cased, "case_ignorable": ci, "decimal": nd, "space": spaces, "combining": comb,
        "precomposed": precomp, "astral_alpha": astral_alpha,
        "sigma": [0x3A3, 0x3C3, 0x3C2],
        "one_to_many": [ord(c) for c in "ßẞﬁﬃŉΐᾀİև"],
        "titlecase": [0x1C4, 0x1C5, 0x1C6, 0x1C7, 0x1C8, 0x1C9, 0x1CA, 0x1CB, 0x1CC, 0x1F1, 0x1F2, 0x1F3],
        "space_near_miss": [0xFEFF, 0x200B, 0x180E],
        "hangul": [0x1100, 0x1112, 0x1161, 0x1175, 0x11A8, 0x11C2, 0xAC00, 0xAC01, 0xD7A3],
        "numeric_near_miss": [ord(c) for c in "²¹½①"],
        "surrogate": [0xD800, 0xDBFF, 0xDC00, 0xDFFF],
    }


def _no_pairing(cps):
    """D-S9 is out of table scope (requirements section 1 Out): never a high lone surrogate right before a low one."""
    return not any(0xD800 <= a <= 0xDBFF and 0xDC00 <= b <= 0xDFFF for a, b in zip(cps, cps[1:]))


def code_point(ascii_only=False, surrogates=True):
    if ascii_only:
        return st.integers(0x20, 0x7E)
    p = pools()
    names = ["cased", "case_ignorable", "sigma", "one_to_many", "titlecase", "decimal", "space", "space_near_miss",
             "combining", "precomposed", "hangul", "astral_alpha", "numeric_near_miss"]
    alts = [st.sampled_from(p[n]) for n in names]
    alts.append(st.integers(0, 0x10FFFF).filter(lambda c: surrogates or not 0xD800 <= c <= 0xDFFF))
    alts.append(st.integers(0x20, 0x7E))
    if surrogates:
        alts.append(st.sampled_from(p["surrogate"]))
    return st.one_of(*alts)


def unicode_text(ascii_only=False, surrogates=True, max_size=8):
    """V-U4 `unicode_text()`: the weighted pool mixture; lone surrogates on the JS path (`surrogates=True`)."""
    return (st.lists(code_point(ascii_only, surrogates), max_size=max_size)
            .filter(_no_pairing).map(lambda cps: "".join(map(chr, cps))))


def _digit_char(ascii_share=True):
    p = pools()
    alts = [st.sampled_from([c for c in p["decimal"] if c >= 0x80]), st.sampled_from(p["numeric_near_miss"])]
    if ascii_share:
        alts.append(st.sampled_from("0123456789").map(ord))
    return st.one_of(*alts).map(chr)


def _ws():
    p = pools()
    return st.lists(st.one_of(st.sampled_from(p["space"]), st.sampled_from(p["space_near_miss"]),
                              st.sampled_from([0x1C, 0x1D, 0x1E, 0x1F])).map(chr), max_size=2).map("".join)


def _exp_digits():
    """An exponent: at most 2 digits (mixed-script), so no draw builds a number past the int-to-str digit limit."""
    return st.lists(st.one_of(_digit_char(), st.just("_")), min_size=1, max_size=2).map("".join)


def _digits(min_size=1):
    piece = st.one_of(_digit_char(), _digit_char(), st.just("_"))
    return st.lists(piece, min_size=min_size, max_size=6).map("".join)


@st.composite
def numeric_literal(draw, kind, base=None):
    """V-U4 `numeric_literal(kind, base)`: each grammar's OWN alphabet over mixed-script digits, `_` (single, double,
    leading, trailing), signs, `.`, exponents, specials, and whitespace from every isspace cp + U+FEFF/U+200B/\\x1c-\\x1f,
    placed at the ends, around `/`, inside parentheses and in the middle. Returns (text, base)."""
    sign = draw(st.sampled_from(["", "+", "-"]))
    lead, trail = draw(_ws()), draw(_ws())
    if kind == "int":
        b = base if base is not None else draw(st.sampled_from([0, 2, 8, 10, 16, 36, 1, 37]))
        prefix = ""
        if b in (0, 2, 8, 16) and draw(st.booleans()):
            letter = {0: draw(st.sampled_from("xXoObB")), 2: draw(st.sampled_from("bB")),
                      8: draw(st.sampled_from("oO")), 16: draw(st.sampled_from("xX"))}[b]
            zero = draw(st.sampled_from(["0", "٠", "０"]))
            prefix = zero + letter + draw(st.sampled_from(["", "_"]))
        body = draw(st.one_of(_digits(), st.text(alphabet="0123456789abcdefzZ_", min_size=1, max_size=5)))
        return lead + sign + prefix + body + trail, b
    if kind == "float":
        special = draw(st.sampled_from([None, None, None, "inf", "Infinity", "nan", "ｉｎｆ"]))
        if special:
            return lead + sign + special + trail, None
        mant = draw(_digits())
        if draw(st.booleans()):
            mant += "." + draw(_digits(min_size=0))
        if draw(st.booleans()):
            mant += draw(st.sampled_from("eE")) + draw(st.sampled_from(["", "+", "-"])) + draw(_exp_digits())
        mid = draw(st.sampled_from(["", "", "", "　", " "]))
        return lead + sign + mant[:2] + mid * (len(mant) > 4) + mant[2:] + trail, None
    if kind == "complex":
        real = draw(numeric_literal("float"))[0].strip(" ")
        imag = draw(_digits()) + draw(st.sampled_from(["j", "J"]))
        shape = draw(st.sampled_from(["real", "imag", "both", "paren", "inf"]))
        core = {"real": real, "imag": sign + imag, "both": real + draw(st.sampled_from(["+", "-"])) + imag,
                "paren": "(" + draw(_ws()) + real + "+" + imag + draw(_ws()) + ")", "inf": sign + "infj"}[shape]
        return lead + core + trail, None
    if kind == "Decimal":
        special = draw(st.sampled_from([None, None, "Inf", "infinity", "NaN", "nan" + "١", "sNaN12", "SNAN"]))
        if special:
            return lead + sign + special + trail, None
        s = draw(_digits())
        if draw(st.booleans()):
            s += "." + draw(_digits(min_size=0))
        if draw(st.booleans()):
            s += draw(st.sampled_from("eE")) + draw(st.sampled_from(["", "-"])) + draw(_exp_digits())
        return lead + sign + s + trail, None
    if kind == "Fraction":
        n = draw(_digits())
        shape = draw(st.sampled_from(["ratio", "decimal", "exp", "plain"]))
        if shape == "ratio":
            core = n + draw(_ws()) + "/" + draw(_ws()) + draw(_digits())
        elif shape == "decimal":
            core = draw(st.sampled_from(["", n])) + "." + draw(_digits(min_size=0))
        elif shape == "exp":
            core = n + draw(st.sampled_from("eE")) + draw(st.sampled_from(["", "-"])) + draw(_exp_digits())
        else:
            core = n
        return lead + sign + core + trail, None
    raise ValueError(kind)


@st.composite
def format_spec(draw):
    """V-U4 `format_spec()`: [[fill]align][sign][z][#][0][width][grouping][.precision[grouping]][type]; fill is any cp,
    width/precision are decimal runs from the pools (and the near-misses `² ½`), a Unicode zero in the flag slot.
    Returns (value, spec)."""
    fill = draw(st.one_of(st.just(""), code_point(surrogates=False).map(chr)))
    align = draw(st.sampled_from(["", "<", ">", "=", "^"])) if fill == "" else draw(st.sampled_from("<>=^"))
    width = draw(st.one_of(st.just(""), st.lists(_digit_char(), min_size=1, max_size=3).map("".join)))
    zero = draw(st.sampled_from(["", "", "0", "٠"]))
    prec = draw(st.one_of(st.just(""), st.lists(_digit_char(), min_size=1, max_size=2).map(lambda d: "." + "".join(d))))
    spec = (fill + align + draw(st.sampled_from(["", "+", "-", " "])) + draw(st.sampled_from(["", "#"])) + zero
            + width + draw(st.sampled_from(["", ",", "_"])) + prec)
    value = draw(st.sampled_from([5, 1234567, 3.14159, -2.5, "ab"]))
    typ = {"ab": ["", "s"], 3.14159: ["", "f", "e", "g", "%"], -2.5: ["", "f", "e"]}.get(value, ["", "d", "x", "b", "n"])
    return value, spec + draw(st.sampled_from(typ))


@st.composite
def field_name(draw):
    """`{N}`, `{0[N]}`, `{0[key]}` with decimal and non-decimal N (D-S12). Returns (template, args)."""
    n = draw(st.lists(_digit_char(), min_size=1, max_size=2).map("".join))
    shape = draw(st.sampled_from(["pos", "index", "key"]))
    if shape == "pos":
        return "{" + n + "}", ("a", "b", "c")
    if shape == "index":
        return "{0[" + n + "]}", ([10, 20, 30],)
    return "{0[" + n + "]}", ({n: 3, "1": 4},)


def json_value():
    """V-U4 `json_value()`: nested dicts/lists of unicode_text keys and values, with both flags."""
    leaf = st.one_of(unicode_text(), st.integers(-5, 5), st.booleans(), st.none())
    tree = st.recursive(leaf, lambda c: st.one_of(st.lists(c, max_size=3),
                                                   st.dictionaries(unicode_text(max_size=4), c, max_size=3)),
                        max_leaves=6)
    return st.tuples(tree, st.booleans(), st.booleans())


DIRECTIVES = ("%d", "%m", "%y", "%Y", "%H", "%M", "%S", "%f", "%j")
_ASCII_FIELD = {"%d": ["05", "12", "31", "1", "7"], "%m": ["01", "12", "3"], "%y": ["99", "20", "05"],
                "%Y": ["2020", "1999", "0001"], "%H": ["00", "12", "23", "1"], "%M": ["00", "30", "59"],
                "%S": ["00", "45", "61"], "%f": ["5", "123456", "0"], "%j": ["001", "032", "060", "366"]}
_LITERALS = ["k", "K", "K", "s", "S", "ſ", "i", "I", "İ", "ı", "ß", "ẞ", "σ",
             "ς", "Σ", "µ", "μ"]


def _sep():
    return st.one_of(st.sampled_from(["-", ":", "/", ".", ",", " ", "'"]), _ws().filter(bool),
                     st.sampled_from(["﻿", "​"]), st.sampled_from(_LITERALS))


def _field_data(draw, d):
    s = draw(st.sampled_from(_ASCII_FIELD[d]))
    if draw(st.booleans()):
        i = draw(st.integers(0, len(s) - 1))
        s = s[:i] + draw(st.one_of(_digit_char(ascii_share=False), st.sampled_from(["²", "¹", "½"]))) + s[i + 1:]
    return s


@st.composite
def strptime_input(draw):
    """V-U4 `strptime_input()` with its REQUIRED branches (r4/r5): >= 1 in 8 formats holds both %Y and %y; %j with
    %m/%d around it; a repeated directive (the PatternError arm); %j before the year with j >= 60 and a leap year; a
    year at the bound. Returns (data, format)."""
    branch = draw(st.integers(0, 7))
    if branch == 0:
        ds = list(draw(st.permutations(["%Y", "%y"])))
    elif branch == 1:
        ds = draw(st.permutations(["%j", draw(st.sampled_from(["%m", "%d"])), draw(st.sampled_from(["%Y", "%y"]))]))
    elif branch == 2:
        d = draw(st.sampled_from(DIRECTIVES))
        ds = [d, d]
    elif branch == 3:                         # %j before the year, j >= 60, a leap final year
        return f"{draw(st.integers(60, 366)):03d} {draw(st.sampled_from(['2020', '2024', '2000']))}", "%j %Y"
    elif branch == 4:
        return draw(st.sampled_from([("9999 366", "%Y %j"), ("0000 001", "%Y %j"), ("9999 365", "%Y %j")]))
    else:
        ds = draw(st.lists(st.sampled_from(DIRECTIVES), min_size=1, max_size=3))
    seps = [draw(_sep()) for _ in ds[1:]]
    fmt, data = ds[0], _field_data(draw, ds[0])
    for sep, d in zip(seps, ds[1:]):
        fmt += sep + d
        data += draw(st.sampled_from([sep, sep, " ", sep.upper()])) + _field_data(draw, d)
    return data, fmt


@st.composite
def iso_input(draw):
    """V-U4 `iso_input()`: an ASCII ISO date/datetime in the EXTENDED format (never basic / basic-week: the S19d
    artefact is outside the domain by construction) with one position replaced by a non-ASCII cp, at the separator
    index or elsewhere. Returns (function name, text)."""
    fn = draw(st.sampled_from(["date", "datetime"]))
    s = draw(st.sampled_from(["2020-01-01", "1999-12-31", "2024-02-29"]))
    if fn == "datetime":
        s += "T" + draw(st.sampled_from(["12:00", "23:59:59", "00:00:00.5", "12"]))
    cp = draw(st.one_of(code_point(surrogates=False), st.sampled_from([0xE9, 0x3000, 0x1F600, 0x662])))
    i = 10 if (fn == "datetime" and draw(st.booleans())) else draw(st.integers(0, len(s) - 1))
    return fn, s[:i] + chr(cp) + s[i + 1:]


def is_basic_date(s: str) -> bool:
    """The strategy self-test's predicate: a basic (YYYYMMDD) or basic-week (YYYYWww[d]) date head."""
    return len(s) >= 7 and s[:4].isdigit() and (s[4:8].isdigit() or s[4] in "Ww")


def draw(strategy, n=MIN_EXAMPLES, examples=()):
    """`n` derandomized draws of `strategy` (plus the pinned `examples`, run first as @example)."""
    out = []

    @settings(derandomize=True, max_examples=n, database=None, deadline=None,
              suppress_health_check=list(HealthCheck), phases=[Phase.explicit, Phase.generate])
    @given(strategy)
    def collect(x):
        out.append(x)

    for e in reversed(list(examples)):
        collect = example(e)(collect)
    collect()
    return out
