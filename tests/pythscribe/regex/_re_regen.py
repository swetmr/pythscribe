"""V-E1 / V-E2's generator (spec 25-09-26-lib-regex, validation 2.1): a Hypothesis AST grammar over EVERY construct of
requirements 3.3 -- literals (incl. the casefix characters), `.`, classes with BMP / beyond-BMP ranges and categories,
`\\d \\w \\s \\b \\B` and negations, anchors incl. `\\z`, every group kind (capturing, named, non-capturing, atomic,
scoped flags), alternation incl. empty branches, greedy / lazy / possessive quantifiers over nullable bodies,
lookaround of both polarities, back-references (numbered, named, non-participating, forward), conditionals, inline
and scoped flags, VERBOSE whitespace and comments -- AND the invalid forms (bad escapes, bad ranges, open / forward
group references, variable-width lookbehind, misplaced global flags, bad names, unbalanced parentheses, over-deep
nesting), times the flags (incl. VERBOSE, ASCII, DEBUG). `derandomize=True` (the gate budget is fixed); the pinned
corpus (`PINNED`) is run first.
"""
from __future__ import annotations

from hypothesis import HealthCheck, Phase, example, given, settings
from hypothesis import strategies as st

MAXREPEAT = 4294967295
MAXGROUPS = 1073741823

# code points that discriminate the Unicode paths: casefix members, special-cased letters, astral, line terminators
STRESS_CPS = [0x61, 0x62, 0x6B, 0x73, 0x69, 0x49, 0x4B, 0x53, 0xB5, 0xDF, 0xE9, 0xC9, 0x130, 0x131, 0x149, 0x17F,
              0x1C5, 0x212A, 0x2126, 0x1E9E, 0x390, 0x3B9, 0x345, 0x1FBE, 0x3C2, 0x3C3, 0x3D0, 0x3F5, 0x1FB2,
              0x1FBA, 0x1FD3, 0x1E61, 0x1E9B, 0xFB05, 0xFB06, 0x2BC, 0x663, 0xFF11, 0x1D7D9, 0x1D49C, 0x1F600,
              0x10000, 0x10400, 0x10428, 0x10FFFF, 0x2028, 0x2029, 0x85, 0xA0, 0x1C, 0xFEFF, 0x5F, 0x2D, 0x5D, 0x5E,
              0x30, 0x39, 0x0A, 0x0D, 0x09, 0x20, 0x23, 0x7C, 0x29, 0x28, 0x7B, 0x7D, 0x5C, 0x2E, 0x2A, 0x3F, 0x2B]
# how a code point is spelled in the pattern (literal, or an escape form)
def spell(cp: int, in_class: bool) -> st.SearchStrategy[str]:
    ch = chr(cp)
    forms = []
    specials = ".\\[{()*+?^$|" if not in_class else "\\]^-"
    if ch not in specials:
        forms.append(ch)
    else:
        forms.append("\\" + ch)
    if cp < 0x100:
        forms.append(f"\\x{cp:02x}")
        forms.append(f"\\{cp:o}" if cp >= 0o100 else f"\\0{cp:o}")
    if cp < 0x10000:
        forms.append(f"\\u{cp:04x}")
    forms.append(f"\\U{cp:08x}")
    return st.sampled_from(forms)


cp_strategy = st.sampled_from(STRESS_CPS) | st.integers(0, 0x10FFFF)
literal = cp_strategy.flatmap(lambda cp: spell(cp, False))
simple_escape = st.sampled_from([r"\a", r"\f", r"\n", r"\r", r"\t", r"\v", r"\\", r"\e", r"\q", r"\p{L}", r"\8",
                                 r"\9", r"\0", r"\00", r"\07", r"\08", r"\377", r"\400", r"\777", r"\x4", r"\xzz",
                                 r"\u12", r"\U0001F60", r"\U00110000", r"\N{EM DASH}", r"\N", r"\c", r"\G", r"\h",
                                 r"\k<n>", r"\/", r"\-", r"\]", r"\ "])
category = st.sampled_from([r"\d", r"\D", r"\s", r"\S", r"\w", r"\W"])
anchor = st.sampled_from([r"^", r"$", r"\A", r"\Z", r"\z", r"\b", r"\B"])


@st.composite
def class_member(draw):
    kind = draw(st.sampled_from(["lit", "lit", "range", "range", "cat", "esc", "badrange"]))
    if kind == "lit":
        return draw(cp_strategy.flatmap(lambda cp: spell(cp, True)))
    if kind == "range":
        a = draw(cp_strategy)
        b = draw(cp_strategy)
        lo, hi = min(a, b), max(a, b)
        return draw(spell(lo, True)) + "-" + draw(spell(hi, True))
    if kind == "badrange":
        return draw(st.sampled_from([r"b-a", r"\d-z", r"a-\d", r"z-a", r"\w-a", r"a-\w", r"\x41-\x40"]))
    if kind == "cat":
        return draw(category)
    return draw(st.sampled_from([r"\b", r"\n", r"\\", r"\]", r"\-", r"\^", r"\x41", r"\u00e9", r"\U0001F600", r"\A",
                                 r"\8", r"\e", r"\N{EM DASH}"]))


@st.composite
def char_class(draw):
    neg = draw(st.booleans())
    members = draw(st.lists(class_member(), min_size=0, max_size=4))
    first = draw(st.sampled_from(["", "]", "-", "^"])) if draw(st.booleans()) else ""
    tail = draw(st.sampled_from(["", "-", "[", "&&"])) if draw(st.booleans()) else ""
    close = "]" if draw(st.integers(0, 19)) else ""      # 1 in 20 unterminated
    return "[" + ("^" if neg else "") + first + "".join(members) + tail + close


quantifier = st.one_of(
    st.sampled_from(["*", "+", "?", "*?", "+?", "??", "*+", "++", "?+", "{2}", "{1,2}", "{,3}", "{2,}", "{,}", "{0}",
                     "{0,0}", "{2,1}", "{1,2}?", "{1,2}+", "{", "{1", "{1,", "{}", "{a}", "**", "*{2}", "+?+",
                     "{4294967294}", "{4294967295}", "{1,4294967295}", "{4294967296}", "{4294967295,}",
                     "{,4294967295}", "{99999999999999999999}"]),
)

inline_flags = st.sampled_from(["(?i)", "(?m)", "(?s)", "(?x)", "(?a)", "(?u)", "(?L)", "(?im)", "(?aiLmsux)", "(?au)",
                                "(?i-m)", "(?q)", "(?-", "(?i-", "(?x", "(?i-x", "(?ix-", "(?-i)"])
scoped_flags_open = st.sampled_from(["(?i:", "(?m:", "(?s:", "(?x:", "(?a:", "(?u:", "(?-i:", "(?i-m:", "(?-a:", "(?a-i:",
                                     "(?i-i:", "(?L:", "(?-:", "(?i:"])
group_open = st.sampled_from(["(", "(", "(?:", "(?>", "(?=", "(?!", "(?<=", "(?<!", "(?P<n>", "(?P<m>", "(?P<n>",
                              "(?P<1a>", "(?P<\u00e9>", "(?P<a b>", "(?P<>", "(?P<n", "(?P=n)", "(?P=zz)", "(?P=n",
                              "(?Px", "(?P>", "(?<x", "(?<", "(?#c)", "(?#", "(?", "(?z", "(?(1)", "(?(2)", "(?(n)",
                              "(?(zz)", "(?(0)", "(?(", "(?(1", "(?(1)a|b|", "(?(4294967296)", "(?P<n>"])
backref = st.sampled_from([r"\1", r"\2", r"\3", r"\10", r"\99", r"(?P=n)", r"(?P=m)", r"(?P=zz)", r"\1" + r"\1"])


@st.composite
def atom(draw, depth):
    k = draw(st.sampled_from(["lit", "lit", "lit", "class", "cat", "anchor", "dot", "group", "group", "backref", "esc",
                              "flags", "scoped", "verbose_ws", "bar"]))
    if k == "lit":
        return draw(literal)
    if k == "class":
        return draw(char_class())
    if k == "cat":
        return draw(category)
    if k == "anchor":
        return draw(anchor)
    if k == "dot":
        return "."
    if k == "backref":
        return draw(backref)
    if k == "esc":
        return draw(simple_escape)
    if k == "flags":
        return draw(inline_flags)
    if k == "verbose_ws":
        return draw(st.sampled_from([" ", "\n", "\t", "# comment\n", "#c", " # c\n", "\x0c"]))
    if k == "bar":
        return "|"
    if depth <= 0:
        return draw(literal)
    opener = draw(scoped_flags_open) if k == "scoped" else draw(group_open)
    if opener.endswith(")") or not opener.startswith("("):
        return opener
    body = draw(pattern(depth - 1))
    closer = ")" if draw(st.integers(0, 24)) else ""
    return opener + body + closer


@st.composite
def pattern(draw, depth=3):
    n = draw(st.integers(0, 4))
    parts = []
    for _ in range(n):
        a = draw(atom(depth))
        if draw(st.integers(0, 2)) == 0:
            a += draw(quantifier)
        parts.append(a)
    if draw(st.integers(0, 4)) == 0:
        parts.append("|" + draw(atom(depth)))
    return "".join(parts)


FLAGS = st.sampled_from([0, 0, 0, 2, 8, 16, 64, 256, 128, 2 | 8, 2 | 256, 2 | 64, 64 | 8, 2 | 8 | 16 | 64, 4, 2 | 32,
                         256 | 32, 2 | 128])

template = st.lists(st.sampled_from(list("ab\\g<>n0123456789 xq$-\u00e9") + ["\\g<n>", "\\g<0>", "\\g<zz>",
                                                    "\\1", "\\2", "\\10", "\\g<1>", "\\n", "\\t", "\\0", "\\07", "\\101",
                                                    "\\400", "\\x41", "\\g<", "\\g", "\\", "\\\\", "\\q"]),
                    max_size=6).map("".join)

# the pinned corpus: the r3 numeric boundaries, every S-CL-B1 pattern, the evidence/r2 CODE rows, the 300/301 depth
PINNED = [
    ("a{4294967294}", 0), ("a{4294967295}", 0), ("a{1,4294967295}", 0), ("a{4294967296}", 0), ("a{,4294967294}", 0),
    ("a{4294967295,}", 0), ("\\g<4294967295>", 0), ("(?(4294967295)b)", 0), ("(?(4294967296)b)", 0),
    ("(?(99999999999999999999)b)", 0), ("(a)\\g<99999999999999999999>", 0),
    ("\u017f", 2), ("\u0131", 2), ("\u00b5", 2), ("[\u2100-\u216f]", 2), ("[\u0100-\u0131]", 2), ("k", 2), ("[k]", 2),
    ("a|b", 0), ("(a)(?P<n>b)?\\1", 0), ("[^a-z\\d]", 0), ("(?<=(?>ab))c", 0), ("a{2,5}?b+", 8), ("\\Z", 0), ("\\z", 0),
    ("[b-a]", 0), ("[\\d-z]", 0), ("(?P<a>x)(?P<a>y)", 0), ("(?P<1a>x)", 0), ("(?P<\u00e9>x)", 0), ("(", 0), ("[", 0),
    ("*", 0), ("a**", 0), ("\\", 0), ("\\e", 0), ("\\N{EM DASH}", 0), ("\\x4", 0), ("\\8", 0), ("a{1,2}{3}", 0),
    ("(?", 0), (")", 0), ("(?z)", 0), ("[a-\\d]", 0), ("\\k<n>", 0), ("[\\b]", 0), ("a{,}", 0), ("\\0", 0),
    ("\\777", 0), ("(?i)[\u02bc-\U00010000]", 0), ("(?i)[\u0399-\U00010000]", 0), ("(?i)[\u02bc-\uffff]", 0),
    ("(?i)[\U00010000-\U0010FFFF]", 0), ("(?i)\U00010400", 0), ("(?<=a+)b", 0), ("(?<=a|bc)d", 0), ("(?=a)*b", 0),
    ("(?<=a){2}b", 0), ("(?<=a{2}+)c", 0), ("(?<!(?>ab))c", 0), ("(a)?(?(1)b|c)", 0), ("(?P<x>a)?(?(x)b|c)", 0),
    ("(?(1)a|b|c)", 0), ("(?(0)a)", 0), ("(?:(a)|b)*", 0), ("(-?)?(\\d+)", 0), ("(\\d*)?x", 0), ("(?:|a)*.", 0),
    ("(?:a??)+", 0), ("(?:(?=a)|a)*", 0), ("(\\b\\b|\\s)*?", 0), ("x*", 0), ("", 0), ("a", 4), ("a", 2 | 256 | 32),
    ("(?a)\\w", 32), ("a\n(", 0), ("[\\s\\S]", 0), ("[^\\s\\S]", 0), ("(?x) a b # c\n d", 0), ("a b", 64),
    ("(?i)(a)\\1", 0), ("(?P<n>a)(?P=n)", 2 | 256), ("(?:" * 300 + "a" + ")" * 300, 0), ("(?:" * 301 + "a" + ")" * 301, 0),
    ("(?<=" * 300 + "a" + ")" * 300, 0), ("(?:" * 300 + "a" + ")*" * 300, 0),
]
PINNED_TEMPLATES = [
    ("(a)(?P<n>b)", "a\\1b\\g<n>\\n"), ("(a)", "\\2"), ("(a)", "\\g<x>"), ("(a)", "\\g<1"), ("(a)", "\\g<-1>"),
    ("(a)", "\\x41"), ("(a)", "\\0"), ("(a)", "\\00"), ("(a)", "\\000"), ("(a)", "\\777"), ("(a)", "\\400"),
    ("(a)", "\\101"), ("(a)", "\\10"), ("(a)", "$&"), ("(a)", "\\$"), ("(a)", "\\\\"), ("(a)", "\\q"), ("(a)", "\\"),
    ("(a)", "\\g<0>"), ("(a)", "\\g<4294967296>"), ("(a)", "\\g<99999999999999999999>"), ("(a)", "\\g<>"), ("(a)", "\\g"),
    ("(a)", "\\n\\t\\r\\f\\v\\a\\b"), ("(?P<\u00e9>a)", "\\g<\u00e9>"), ("(a)", "\\g<1\u00e9>"), ("", "\\1"), ("", "x"),
]


def draw(strategy, n: int, examples=()):
    """`n` derandomized draws (plus the pinned `examples`, run first as @example) -- the unicode tests' helper shape."""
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


def pattern_cases(n: int) -> list[tuple[str, int]]:
    return PINNED + [(p, f) for p, f in draw(st.tuples(pattern(), FLAGS), n)]


def template_cases(n: int) -> list[tuple[str, str]]:
    pats = st.sampled_from(["(a)(?P<n>b)", "(a)", "", "(?P<n>x)(?P<m>y)(z)", "(a)(b)(c)(d)(e)(f)(g)(h)(i)(j)(k)"])
    return PINNED_TEMPLATES + draw(st.tuples(pats, template), n)
