"""V-E3 / V-E4's generator (spec 25-09-26-lib-regex, validation 2.1): patterns over every construct, biased to VALID ones
(the R1 grammar in `_re_regen.py` is biased to errors), times subjects over a stress alphabet, times every op.
`derandomize=True` through `_re_regen.draw`; subjects are short, so a backtracking blow-up cannot reach the child timeout.
"""
from __future__ import annotations

from hypothesis import strategies as st

import _re_regen as G

# the 29 isspace cps (a sample), Nd digits of several scripts, `_`, No/Nl numerals, the casefix characters, line ends,
# astral letters, digits and emoji (validation V-E4)
ALPHABET = list("aabbcAB01_ \n\r\t") + ["\x1c", "\x85", "\xa0", " ", " ", "﻿", "٣", "１",
                                        "\U0001d7d9", "²", "Ⅷ", "ſ", "S", "s", "ı", "I", "i",
                                        "İ", "µ", "Μ", "μ", "K", "k", "ͅ", "ι",
                                        "ι", "ß", "ẞ", "ŉ", "\U00010400", "\U00010428",
                                        "\U0001f600"]
literal = st.sampled_from(["a", "b", "c", "A", "0", "_", " ", r"\n", "k", "s", "S", "ſ", "ı", "µ",
                           "K", "ͅ", "\U00010400", "\U0001f600", r"\.", "i", "I"])
klass = st.sampled_from([r"\d", r"\D", r"\w", r"\W", r"\s", r"\S", ".", "[ab]", "[^ab]", "[a-c]", r"[\d_]", "[Ā-ı]",
                         "[℀-ℯ]", "[a-z\U00010000-\U0001ffff]", "[ʼ-\U00010000]", r"[^\W\d]"])
anchor = st.sampled_from(["^", "$", r"\A", r"\Z", r"\z", r"\b", r"\B"])
quant = st.sampled_from(["*", "+", "?", "*?", "+?", "??", "*+", "++", "?+", "{2}", "{1,2}", "{,2}", "{1,}", "{0,1}?",
                         "{1,2}+", "{0}"])
backref = st.sampled_from([r"\1", r"\2", "(?P=n)", "(?(1)a|b)", "(?(2)a)", "(?(n)b|c)"])
inline = st.sampled_from(["(?i:", "(?s:", "(?m:", "(?a:", "(?x:", "(?-i:", "(?i-s:", "(?a-i:"])


@st.composite
def atom(draw, depth):
    k = draw(st.sampled_from(["lit", "lit", "class", "anchor", "ref", "group", "group", "group"]))
    if k == "lit":
        return draw(literal)
    if k == "class":
        return draw(klass)
    if k == "anchor":
        return draw(anchor)
    if k == "ref":
        return draw(backref)
    if depth <= 0:
        return draw(literal)
    kind = draw(st.sampled_from(["cap", "cap", "name", "non", "atomic", "ahead", "nahead", "behind", "nbehind", "scoped"]))
    if kind in ("behind", "nbehind"):
        # a fixed-width body, with atomic / possessive parts under both polarities (r1 B3)
        body = draw(st.sampled_from(["a", "ab", "(?>ab)", "a{2}+", "(?>a|b)", "(a)", "a|b", r"\d", "(?:a|c)b"]))
        return ("(?<=" if kind == "behind" else "(?<!") + body + ")"
    body = draw(seq(depth - 1))
    return {"cap": "(", "name": "(?P<n>", "non": "(?:", "atomic": "(?>", "ahead": "(?=", "nahead": "(?!",
            "scoped": draw(inline)}[kind] + body + ")"


@st.composite
def seq(draw, depth):
    parts = []
    for _ in range(draw(st.integers(0, 3))):
        a = draw(atom(depth))
        if draw(st.integers(0, 2)) == 0:
            a += draw(quant)
        parts.append(a)
    s = "".join(parts)
    if draw(st.integers(0, 3)) == 0:
        s += "|" + "".join(draw(st.lists(atom(depth), max_size=2)))
    return s


FLAGS = st.sampled_from([0, 0, 0, 2, 8, 16, 2 | 8, 2 | 16, 256, 2 | 256, 64, 8 | 16])
subject = st.lists(st.sampled_from(ALPHABET), max_size=10).map("".join)
COUNTS = [-2**63, -2, -1, 0, 1, 2, 3, 2**63 - 1]
TEMPLATES = ["x", "", r"\1", r"[\g<0>]", r"\g<n>", r"\1\2", r"a\nb", r"\g<1>-\g<1>", r"\2", r"\q", "é\U0001f600"]


@st.composite
def case(draw):
    # a prefix of groups, so a back-reference usually has a group to refer to (and non-participating ones are drawn)
    head = draw(st.sampled_from(["", "", "(a)?", "(a)|", "(a|)(b)?", "(?P<n>a)?", "(a)?(?P<n>b)?", "(?:(a)|b)*(?P<n>c)?"]))
    c = {"pattern": head + draw(seq(3)), "flags": draw(FLAGS), "subject": draw(subject),
         "op": draw(st.sampled_from(["match", "fullmatch", "search", "findall", "finditer", "scanmatch", "split", "sub"]))}
    if c["op"] in ("split", "sub"):
        c["count"] = draw(st.sampled_from(COUNTS))
    else:
        if draw(st.booleans()):
            c["pos"] = draw(st.integers(-2, 12))
        if draw(st.booleans()):
            c["endpos"] = draw(st.integers(-2, 12))
    if c["op"] == "sub":
        c["tpl"] = draw(st.sampled_from(TEMPLATES))
    return c


def cases(n: int) -> list[dict]:
    return G.draw(case(), n)
