"""Lone surrogates in str literals: escape forms x positions x literal kinds x observables, against CPython.

CPython's unicode-escape decoder (`Objects/unicodeobject.c:_PyUnicode_DecodeUnicodeEscapeInternal2`, the
`hexescape:` branch) accepts a `\\uXXXX` / `\\UXXXXXXXX` escape whose value is a surrogate (U+D800..U+DFFF) and stores
that code point. The compiled runtime's str is a UTF-16 JS string, which cannot hold a lone surrogate with Python's
code-point semantics (searching, splitting and joining work on code units), so a literal whose DECODED value holds
one is refused at compile time with the key `refusal:lone-surrogate-literal`. Every other literal compiles as before.

Every case id starts with its literal class:
- `S:` the program holds a literal whose decoded value has a lone surrogate (CPython runs it; the build refuses it,
  declared as a refusal pin with the exact message);
- `N:` no literal of the program decodes to a lone surrogate (raw and bytes bodies keep `\\u` as text, an escaped
  backslash, the scalar neighbours U+D7FF / U+E000, the plane-13 code points U+DD800.., astral escapes, the same
  spellings in a comment). These must behave exactly as before the refusal existed.

Axes:
- ESCAPES: each surrogate boundary (D800, DBFF, DC00, DFFF) and an interior value (DABC), in the `\\u` and the
  `\\U0000` spelling, lower and upper hex; the non-surrogate spellings listed above.
- POSITIONS: alone, first, middle, last, next to a non-BMP character, between NULs, before a combining mark, as the
  first half of two escapes spelling a pair, after a low surrogate.
- KINDS: '...', "...", '''...''', \"\"\"...\"\"\", f'...' (literal part before and after a field, a format-spec
  literal run), implicit concatenation (plain + plain, plain + f-string), r'...', b'...'.
- PATHS: module variable, function local, default argument, class attribute, instance attribute, list element, dict
  key and value, keyword argument, lambda, nested function, comprehension, match-case pattern, function docstring
  (non-surrogate only: CPython itself fails to compile a docstring holding a lone surrogate).
- OBSERVABLES: the value, type, len, every code point, s[0], s[-1], repr, ascii, f'{s!r}', == and hash against the
  value built at run time (chr), `in`, upper(), isprintable(), utf-8 encode (value or the exact error).
- ASTRAL SEARCH: four astral characters x both surrogate halves x (alone, inside text) x eleven search / split
  operations, with the needle written as a literal escape (S: refused) and built at run time with chr() (N).
- NESTING: the literal sits at the bottom of 1..3 nested f-string replacement fields, each level behind a wrapper
  (bare, tuple, list, call argument, format spec; at depth 1..2 also an unparenthesised tuple and a format-spec
  field with a conversion: every sequence of wrappers), as an f-string literal part, a
  format-spec literal run or a plain str literal, x the observables. The class (S / N) is decided by CPython's
  own parser (a str constant anywhere in the program holding a code point in D800..DFFF). The astral-search
  cases are repeated with the needle nested in each wrapper (and its chr()-built twin).

  python3.14 tests/differential/diffkit run   --gen tests/differential/generators/lone_surrogate_literals.py
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/lone_surrogate_literals.py \\
      --main-pyths <main pyths> --main-repo <main tree>
"""
import ast
import itertools
import sys
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

B = chr(92)  # the backslash, never typed inside an escape in this file
LANES = ("compile", "run")


def u4(cp, upper=False):
    return f"{B}u{format(cp, '04X' if upper else '04x')}"


def u8(cp, upper=False):
    return f"{B}U{format(cp, '08X' if upper else '08x')}"


# (name, escape text, the surrogate it decodes to or None)
SURROGATE_ESCAPES = []
for _cp in (0xD800, 0xDBFF, 0xDC00, 0xDFFF, 0xDABC):
    SURROGATE_ESCAPES += [(f"u{_cp:04x}", u4(_cp), _cp), (f"U{_cp:04X}", u4(_cp, True), _cp),
                          (f"L{_cp:04x}", u8(_cp), _cp), (f"LU{_cp:04X}", u8(_cp, True), _cp)]
SCALAR_ESCAPES = [
    ("u_d7ff", u4(0xD7FF)), ("L_d7ff", u8(0xD7FF)), ("u_e000", u4(0xE000)), ("LU_e000", u8(0xE000, True)),
    ("L_dd800", u8(0xDD800)), ("LU_dd800", u8(0xDD800, True)), ("L_ddfff", u8(0xDDFFF)), ("L_dd7ff", u8(0xDD7FF)),
    ("L_de000", u8(0xDE000)), ("L_dbc00", u8(0xDBC00)), ("L_10000", u8(0x10000)), ("L_1f600", u8(0x1F600)),
    ("L_10ffff", u8(0x10FFFF)), ("x_e9", f"{B}xe9"), ("oct_330", f"{B}330"),
    ("bs_ud800", B + u4(0xD800)), ("bs_Udc00", B + u8(0xDC00)), ("char_dd800", chr(0xDD800)),
    ("char_dbc00", chr(0xDBC00)), ("char_e000", chr(0xE000)),
]

ASTRAL = u8(0x1F600)
POSITIONS = {
    "alone": lambda e: e,
    "first": lambda e: e + "ab",
    "middle": lambda e: "a" + e + "b",
    "last": lambda e: "ab" + e,
    "astral_after": lambda e: e + ASTRAL,
    "astral_before": lambda e: ASTRAL + "x" + e,
    "nul": lambda e: f"{B}x00" + e + f"{B}x00",
    "combining": lambda e: e + u4(0x301),
    "pair_first": lambda e: e + u4(0xDE00),
    "after_low": lambda e: u4(0xDC00) + e,
}
DECODING_KINDS = ["sq", "dq", "tsq", "tdq", "f_before", "f_after", "f_spec", "f_spec_nested", "f_field", "concat",
                  "concat_f"]
VERBATIM_KINDS = ["raw", "bytes"]


def literal(kind, body):
    return {
        "sq": f"'{body}'", "dq": f'"{body}"', "tsq": f"'''{body}'''", "tdq": f'"""{body}"""',
        "f_before": f"f'{body}{{n}}'", "f_after": f"f'{{n}}{body}'", "f_spec": f"f'{{n:{body}>4}}'",
        "f_spec_nested": f"f'{{n:{{w}}{body}>4}}'",
        "f_field": f"f'{{\"{body}\"}}'",
        "concat": f"'{body}' 'z'", "concat_f": f"'{body}' f'{{n}}'", "raw": f"r'{body}'", "bytes": f"b'{body}'",
    }[kind]


def _eval(text):
    """CPython's value of a generated literal (its `\\u` in a bytes body warns; that is not an outcome here)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return eval(text, {"n": 7, "w": ""})  # noqa: S307 -- the generator's own literal text


def has_lone_surrogate(kind, body):
    """The class of a literal, decided by CPython itself: evaluate its decoded text (for a format spec, the spec's
    literal run as a str literal) and look for a code point in D800..DFFF."""
    v = _eval("'" + body + ">4'" if kind in ("f_spec", "f_spec_nested") else literal(kind, body))
    return isinstance(v, str) and any(0xD800 <= ord(c) <= 0xDFFF for c in v)


def built(lit):
    """The CPython value of `lit` as a run-time construction (never through the literal decoder), or None."""
    try:
        v = _eval(lit)
    except Exception:  # noqa: BLE001
        return None
    if isinstance(v, bytes):
        return f"bytes({list(v)!r})"
    return "''.join(map(chr, " + repr([ord(c) for c in v]) + "))"


OBSERVABLES = [
    ("value", "s"), ("type", "type(s).__name__"), ("len", "len(s)"), ("cps", "[ord(c) for c in s] if isinstance(s, str) else list(s)"),
    ("first", "s[0] if s else None"), ("last", "s[-1] if s else None"), ("repr", "repr(s)"), ("ascii", "ascii(s)"),
    ("fr", "f'{s!r}'"), ("eq", "s == R"), ("hash", "hash(s) == hash(R)"), ("in", "chr(0xd800) in s if isinstance(s, str) else None"),
    ("upper", "s.upper()"), ("printable", "s.isprintable() if isinstance(s, str) else None"),
    ("enc", "s.encode('utf-8') if isinstance(s, str) else s"),
]

REFUSAL = ("Error: Error: refusal:lone-surrogate-literal: the {what} holds the lone surrogate U+{cp:04X} (escape "
           "`{esc}` at index {idx} of its value); a str cannot hold a lone surrogate in compiled code, so this literal "
           "is refused")


def refusal_pins(lit, kind):
    """The declared refusal of a program holding `lit` (the first lone-surrogate escape the build meets)."""
    what = {"f_before": "f-string literal part", "f_after": "f-string literal part", "f_spec": "f-string format spec",
            "f_spec_nested": "f-string format spec"}.get(kind, "string literal")
    # the first escape of the first decoding body in the literal, and its code-point index in that body's value
    body = lit
    for pre in ("f'{n:{w}", "f'{n:", "f'{n}", "f'{\"", "f'", "'''", '"""', "'", '"'):
        if body.startswith(pre):
            body = body[len(pre):]
            break
    i, idx = 0, 0
    while i < len(body):
        if body[i] == B and body[i + 1] in "uU":
            w = 4 if body[i + 1] == "u" else 8
            cp = int(body[i + 2:i + 2 + w], 16)
            if 0xD800 <= cp <= 0xDFFF:
                msg = REFUSAL.format(what=what, cp=cp, esc=body[i:i + 2 + w], idx=idx)
                return {lane: {"reason": "a lone-surrogate literal is a keyed compile-time refusal",
                               "obs": {"kind": "<refused>", "stage": f"pyths {lane}", "message": msg}}
                        for lane in LANES}
            i, idx = i + 2 + w, idx + 1
        elif body[i] == B:
            # the other escapes of the bodies generated here are one code point each (\x00, \xe9, \330, \\)
            if body[i + 1] == "x":
                i += 4
            elif body[i + 1] in "01234567":
                j = i + 1
                while j < len(body) and j < i + 4 and body[j] in "01234567":
                    j += 1
                i = j
            else:
                i += 2
            idx += 1
        elif body[i] in "'\"{":
            break
        else:
            i, idx = i + 1, idx + 1
    raise AssertionError(f"no lone-surrogate escape found in {lit!r}")


def literal_cases():
    escapes = [(n, e, True) for n, e, _cp in SURROGATE_ESCAPES] + [(n, e, False) for n, e in SCALAR_ESCAPES]
    for ename, esc, _ in escapes:
        for kind in DECODING_KINDS + VERBATIM_KINDS:
            if kind == "bytes" and not esc.isascii():
                continue  # CPython: "bytes can only contain ASCII literal characters" (a SyntaxError, no row)
            for pname, pos in POSITIONS.items():
                lit = literal(kind, pos(esc))
                sur = has_lone_surrogate(kind, pos(esc))
                ref = built(lit) or "None"
                setup = f"n = 7\nw = ''\nR = {ref}\n"
                if kind in ("f_spec", "f_spec_nested"):
                    setup += f"def _s():\n    return {lit}\n"
                    expr_s = "_s()"
                else:
                    setup += f"s = {lit}\n"
                    expr_s = None
                cls = "S" if sur else "N"
                gid = f"{cls}:lit.{ename}.{kind}.{pname}" if sur else f"{cls}:lit.{ename}.{kind}"
                pins = refusal_pins(lit, kind) if sur else None
                for oname, o in OBSERVABLES:
                    expr = o if expr_s is None else ("_s()" if oname == "value" else f"(lambda s: {o})(_s())")
                    yield diffkit.case(f"{gid}.{pname}.{oname}" if not sur else f"{gid}.{oname}", expr,
                                       setup=setup, lanes=LANES,
                                       group=gid if sur else f"{gid}.{pname}", pins=pins,
                                       label=f"{lit} [{oname}]")


def path_setups(lit):
    return [
        ("module", f"s = {lit}\n", "s"),
        ("local", f"def g():\n    w = {lit}\n    return w\n", "g()"),
        ("default", f"def g(w={lit}):\n    return w\n", "g()"),
        ("class_attr", f"class K:\n    a = {lit}\n", "K.a"),
        ("inst_attr", f"class K:\n    def __init__(self):\n        self.a = {lit}\n", "K().a"),
        ("list_elem", f"xs = ['p', {lit}]\n", "xs[1]"),
        ("dict_key", f"d = {{{lit}: 1}}\n", "list(d)[0]"),
        ("dict_value", f"d = {{'k': {lit}}}\n", "d['k']"),
        ("kw_arg", "def g(**kw):\n    return kw['a']\n", f"g(a={lit})"),
        ("lambda", f"g = lambda: {lit}\n", "g()"),
        ("nested", f"def g():\n    def h():\n        return {lit}\n    return h()\n", "g()"),
        ("comp", f"def g():\n    return [c for c in {lit}]\n", "g()"),
        ("match", f"def g(x):\n    match x:\n        case {lit}:\n            return 'hit'\n        case _:\n"
                  f"            return 'miss'\n", None),
    ]


def path_cases():
    picks = [("u_d800", u4(0xD800), True), ("LU_dfff", u8(0xDFFF, True), True), ("u_dabc", u4(0xDABC), True),
             ("L_dd800", u8(0xDD800), False), ("u_e000", u4(0xE000), False), ("bs_ud800", B + u4(0xD800), False),
             ("char_dd800", chr(0xDD800), False)]
    for (ename, esc, sur), (form, lit) in [(p, f) for p in picks
                                          for f in (("sq", f"'a{p[1]}'"), ("fstr", f"f'a{p[1]}{{0}}'"))]:
        ref = built(lit)
        kind = "sq" if form == "sq" else "f_before"
        for pname, setup, e in path_setups(lit):
            if form == "fstr" and pname == "match":
                continue  # an f-string is not a match pattern (CPython: SyntaxError)
            cls = "S" if sur else "N"
            gid = f"{cls}:path.{ename}.{form}.{pname}"
            exprs = [("value", e), ("len", f"len({e})"), ("eq", f"{e} == {ref}")] if e else \
                [("hit", f"g({ref})"), ("miss", "g('a')")]
            for oname, x in exprs:
                yield diffkit.case(f"{gid}.{oname}", x, setup=setup, lanes=LANES, group=gid,
                                   pins=refusal_pins(lit, kind) if sur else None, label=f"{lit} via {pname} [{oname}]")
    # a docstring without a lone surrogate (one holding one fails CPython's own compilation: not a row)
    for ename, esc in [("L_dd800", u8(0xDD800)), ("u_e000", u4(0xE000)), ("bs_ud800", B + u4(0xD800))]:
        for kind in ("sq", "tdq"):
            lit = literal(kind, "d" + esc)
            setup = f"def g():\n    {lit}\n    return 1\nclass K:\n    {lit}\n"
            gid = f"N:doc.{ename}.{kind}"
            for oname, x in [("func", "g.__doc__"), ("cls", "K.__doc__"), ("len", "len(g.__doc__)")]:
                yield diffkit.case(f"{gid}.{oname}", x, setup=setup, lanes=LANES, group=gid, label=f"doc {lit} [{oname}]")


ASTRALS = [0x10000, 0x1F600, 0x10FFFF, 0x20000]
SEARCH_OPS = [
    ("in", "n in s"), ("startswith", "s.startswith(n)"), ("endswith", "s.endswith(n)"),
    ("replace", "ascii(s.replace(n, 'X'))"), ("split", "ascii(s.split(n))"), ("partition", "ascii(s.partition(n))"),
    ("rpartition", "ascii(s.rpartition(n))"), ("removeprefix", "ascii(s.removeprefix(n))"),
    ("removesuffix", "ascii(s.removesuffix(n))"), ("find", "s.find(n)"), ("count", "s.count(n)"),
]


def astral_cases():
    for a in ASTRALS:
        hi, lo = 0xD800 + ((a - 0x10000) >> 10), 0xDC00 + ((a - 0x10000) & 0x3FF)
        for half, cp in (("high", hi), ("low", lo)):
            for ctx, hay in (("alone", f"'{u8(a)}'"), ("text", f"'a{u8(a)}b'")):
                for needle_kind, needle in (("literal", f"'{u4(cp)}'"), ("chr", f"chr({cp:#x})")):
                    sur = needle_kind == "literal"
                    cls = "S" if sur else "N"
                    gid = f"{cls}:astral.{a:x}.{half}.{ctx}.{needle_kind}"
                    setup = f"s = {hay}\nn = {needle}\n"
                    for oname, x in SEARCH_OPS:
                        yield diffkit.case(f"{gid}.{oname}", x, setup=setup, lanes=LANES, group=gid,
                                           pins=refusal_pins(needle, "sq") if sur else None,
                                           label=f"s={hay} n={needle} [{oname}]")


def witness_cases():
    """The issue's witness and the plane-13 witnesses (a scalar of U+DD800.. by escape, by character, in a comment)."""
    w = f"'{u4(0xD800)}'"
    for oname, x in [("len", "len(s)"), ("ascii", "ascii(s)")]:
        yield diffkit.case(f"S:witness.issue.{oname}", x, setup=f"s = {w}\n", lanes=LANES, group="S:witness.issue",
                           pins=refusal_pins(w, "sq"), label=f"issue witness {w} [{oname}]")
    # a lone surrogate in an f-string nested in a replacement field, and its neighbours: the needle behind a tuple,
    # at depth 2, in a format-spec field; each is refused by key
    fp = f"f'{u4(0xD800)}'"
    for name, needle in [("field", f"f'{{{fp}}}'"), ("tuple", f"f'{{({fp},)[0]}}'"),
                         ("depth2", f"f'{{f'{{{fp}}}'}}'"), ("spec", f"f'{{'':{{{fp}}}<1}}'")]:
        setup = f"n = {needle}\ns = '{u8(0x10000)}'\n"
        for oname, x in [("in", "n in s"), ("startswith", "s.startswith(n)"), ("len", "len(n)")]:
            yield diffkit.case(f"S:witness.nested.{name}.{oname}", x, setup=setup, lanes=LANES,
                               group=f"S:witness.nested.{name}",
                               pins=nested_refusal_pins("f-string literal part", u4(0xD800), 0),
                               label=f"nested witness {needle} [{oname}]")
    for name, setup in [
        ("escape", f"s = '{u8(0xDD800)}'\n"),
        ("char", f"s = '{chr(0xDD800)}'\n"),
        ("comment", f"s = 'q'  # {chr(0xDD800)} {u4(0xD800)}\n"),
        ("comment_only", f"# {chr(0xDDFFF)}\ns = 'q'\n"),
        ("raw", f"s = r'{u8(0xDD800)}{u4(0xD800)}'\n"),
    ]:
        for oname, x in [("len", "len(s)"), ("cps", "[ord(c) for c in s]")]:
            yield diffkit.case(f"N:witness.dd800.{name}.{oname}", x, setup=setup, lanes=LANES,
                               group=f"N:witness.dd800.{name}", label=f"U+DD800 witness {name} [{oname}]")


# One level of nesting: the text of the expression `x` placed in a replacement field behind the wrapper.
NEST_WRAPPERS = {
    "bare": lambda x: f"f'{{{x}}}'",
    "tuple": lambda x: f"f'{{({x},)}}'",
    "list": lambda x: f"f'{{[{x}]}}'",
    "call": lambda x: f"f'{{str({x})}}'",
    "spec": lambda x: f"f'{{'':{{{x}}}<3}}'",  # the value is the fill of a format spec nested in a field
    # depth 1..2 only (below): a field's unparenthesised star_expressions, and a spec field with a conversion
    "tuple_bare": lambda x: f"f'{{{x}, 1}}'",
    "spec_conv": lambda x: f"f'{{'':{{{x}!s}}<3}}'",
}
DEEP_WRAPPERS = ("bare", "tuple", "list", "call", "spec")  # depth 3: every sequence of these
# The innermost literal holding the body: an f-string literal part, a format-spec literal run, a plain str literal.
NEST_LEAVES = {
    "fpart": (lambda b: f"f'{b}'", "f-string literal part"),
    "fspec": (lambda b: f"f'{{'':{b}<2}}'", "f-string format spec"),
    "str": (lambda b: f"'{b}'", "string literal"),
}
NEST_BODIES = [("u_d800", u4(0xD800)), ("LU_dfff", u8(0xDFFF, True)), ("mid_dc00", "a" + u4(0xDC00) + "b"),
               ("u_e000", u4(0xE000)), ("L_dd800", u8(0xDD800)), ("bs_ud800", B + u4(0xD800))]
NEST_OBSERVABLES = [("value", "s"), ("type", "type(s).__name__"), ("len", "len(s)"),
                    ("cps", "[ord(c) for c in s]"), ("repr", "repr(s)"), ("ascii", "ascii(s)"), ("eq", "s == R"),
                    ("hash", "hash(s) == hash(R)"), ("in", "chr(0xd800) in s"), ("enc", "s.encode('utf-8')")]


def program_has_lone_surrogate(src):
    """S or N, decided by CPython's parser: a str constant of the program holds a code point in D800..DFFF."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        tree = ast.parse(src)
    return any(isinstance(n, ast.Constant) and isinstance(n.value, str)
               and any(0xD800 <= ord(c) <= 0xDFFF for c in n.value) for n in ast.walk(tree))


def nested_refusal_pins(what, esc, idx):
    msg = REFUSAL.format(what=what, cp=int(esc[2:], 16), esc=esc, idx=idx)
    return {lane: {"reason": "a lone-surrogate literal is a keyed compile-time refusal, at any nesting depth",
                   "obs": {"kind": "<refused>", "stage": f"pyths {lane}", "message": msg}} for lane in LANES}


def nest(shape, leaf):
    for w in shape:
        leaf = NEST_WRAPPERS[w](leaf)
    return leaf


def nested_cases():
    shapes = ([s for d in (1, 2) for s in itertools.product(NEST_WRAPPERS, repeat=d)]
              + list(itertools.product(DEEP_WRAPPERS, repeat=3)))
    for shape in shapes:
        sname = "d" + str(len(shape)) + "." + "-".join(shape)
        for lname, (leaf_of, what) in NEST_LEAVES.items():
            for bname, body in NEST_BODIES:
                lit = nest(shape, leaf_of(body))
                setup = f"s = {lit}\n"
                try:
                    compile(setup, "<gen>", "exec")
                except SyntaxError:
                    continue  # not a Python program: no row
                sur = program_has_lone_surrogate(setup)
                # None when CPython raises building the value (a multi-character fill): the raise is the outcome
                setup = f"R = {built(lit) or 'None'}\n" + setup
                cls = "S" if sur else "N"
                gid = f"{cls}:nest.{sname}.{lname}.{bname}"
                pins = None
                if sur:
                    i = body.index(B + "u") if B + "u" in body else body.index(B + "U")
                    esc = body[i:i + (6 if body[i + 1] == "u" else 10)]
                    pins = nested_refusal_pins(what, esc, i)
                for oname, o in NEST_OBSERVABLES:
                    yield diffkit.case(f"{gid}.{oname}", o, setup=setup, lanes=LANES, group=gid, pins=pins,
                                       label=f"{lit} [{oname}]")


# A needle nested in each wrapper; `{n}` is the needle's own source (a literal escape, or chr()).
NESTED_NEEDLES = {
    "field": "f'{{{n}}}'",
    "fpart": None,  # the needle IS an f-string literal part in a field: f'{f'\udXXX'}'
    "depth2": "f'{{f'{{{n}}}'}}'",
    "tuple": "f'{{({n},)[0]}}'",
    "list": "f'{{[{n}][0]}}'",
    "call": "f'{{str({n})}}'",
    "spec": "f'{{'':{{{n}}}<1}}'",
}


def nested_astral_cases():
    for a in ASTRALS:
        hi, lo = 0xD800 + ((a - 0x10000) >> 10), 0xDC00 + ((a - 0x10000) & 0x3FF)
        for half, cp in (("high", hi), ("low", lo)):
            for ctx, hay in (("alone", f"'{u8(a)}'"), ("text", f"'a{u8(a)}b'")):
                for form, tmpl in NESTED_NEEDLES.items():
                    for needle_kind in ("literal", "chr"):
                        sur = needle_kind == "literal"
                        if form == "fpart":
                            needle = f"f'{{f'{u4(cp)}'}}'" if sur else f"f'{{f'{{chr({cp:#x})}}'}}'"
                            what = "f-string literal part"
                        else:
                            needle = tmpl.format(n=f"'{u4(cp)}'" if sur else f"chr({cp:#x})")
                            what = "string literal"
                        setup = f"s = {hay}\nn = {needle}\n"
                        assert program_has_lone_surrogate(setup) == sur, setup
                        cls = "S" if sur else "N"
                        gid = f"{cls}:astral_nested.{form}.{a:x}.{half}.{ctx}.{needle_kind}"
                        pins = nested_refusal_pins(what, u4(cp), 0) if sur else None
                        for oname, x in SEARCH_OPS:
                            yield diffkit.case(f"{gid}.{oname}", x, setup=setup, lanes=LANES, group=gid, pins=pins,
                                               label=f"s={hay} n={needle} [{oname}]")


# MULTILINE FIELDS (#603 round 4): a replacement field is inside the bracket its `{` opened, so a line break,
# a comment, a comment-only line, a deeper / shallower / tab-indented line, `\` continuation or CRLF inside it is
# not statement structure (CPython `Parser/lexer/lexer.c:tok_get_normal_mode`, `tok->level > 0`), and a comment
# runs to its line end whatever it holds (`}`, `:`, `!`, `=`, quotes, `{`). Expression forms with one break
# point `@` between two operands `P`, `Q`:
ML_FORMS = {
    "or": "P@or Q", "plus": "P@+ Q", "call": "max(P,@Q)", "cond": "P if P@else Q", "tuple": "P,@Q",
    "subscript": "[P, Q][@1]",
    # a `:` and a `{` inside brackets are not the field's spec / end
    "dict": " {0: P,@1: Q}[1]", "slice": "(P, Q)[@1:][0]",
}
# n0 = 0, n5 = 5, s0 = '', s1 = 'Ada'; `lit`: a triple-quoted literal holding a lone quote; `fstr`: an f-string
# holding an escape that decodes to a brace (not a field) and a field; `named`: an f-string holding a named escape
# (one escape, not a field) and a field; `esc_*`: a literal holding an escaped quote and a `#` (CPython's `=` debug
# text pairs quotes without skipping the backslash, the executable expression does not), first or second, bare or
# under len() (an int: also a valid width of a format-spec field).
ML_OPERANDS = {"int": ("n0", "n5"), "str": ("s0", "s1"), "lit": ("s0", "'\'\'it\'s\'\''"),
               "fstr": ("s0", "f'" + B + "x7b{n5}'"), "named": ("s0", "f'" + B + "N{BULLET}{n5}'"),
               "esc_first": ("'it" + B + "'s#ok'", "s0"), "esc_second": ("s0", '"say ' + B + '"#' + B + '" x"'),
               "esc_len": ("len('it" + B + "'s#ok')", "n5")}
# (text before the expression, the text at the break point, text after the expression)
ML_LAYOUTS = {
    "one_line": ("", " ", ""),  # the control: no line break at all
    "nl": ("", "\n", ""),
    "deeper": ("", "\n        ", ""),
    "tab": ("", "\n\t", ""),
    "open_close": ("\n    ", "\n    ", "\n"),
    "dedent": ("\n        ", "\n  ", "\n"),
    "blank": ("", "\n\n", ""),
    "comment_line": ("", "\n# only a comment\n", ""),
    "comment": ("", "  # note\n", ""),
    "backslash": ("", " " + B + "\n", ""),
    "crlf": ("", "\r\n", ""),
    "close_nl": ("", " ", "\n"),
}
# the text of a comment at the break point (layout `comment`), each a character CPython reads as comment text
ML_COMMENTS = {
    "rbrace": "a } b", "colon": "a : b", "bang": "x!r", "eq": "x=", "squote": "it's", "dquote": 'say "hi"',
    "lbrace": "{", "hash": "## x", "escape": B + "ud800", "spec": ":>8}",
}
ML_TAILS = {"none": "", "conv": "!r", "debug": "=", "spec": ":>8", "nested_spec": ":>{n5}"}
ML_KINDS = {
    # the field of the f-string; a field nested in a format spec (its value is the width)
    "field": lambda e: 'f"""{' + e + '}"""',
    "spec_field": lambda e: 'f"""{7:{' + e + '}}"""',
    # a literal part holding a lone quote before the field (it does not end the triple-quoted f-string)
    "field_quote": lambda e: 'f"""say "hi" {' + e + '}"""',
    # depth 2: the same fields inside an f-string that is itself in a field
    "field_d2": lambda e: 'f"""{f\'\'\'{' + e + '}\'\'\'}"""',
    "spec_field_d2": lambda e: 'f"""{f\'\'\'{7:{' + e + '}}\'\'\'}"""',
}
ML_SETUP = "n0 = 0\nn5 = 5\ns0 = ''\ns1 = 'Ada'\n"
ML_OBSERVABLES = [("value", "_f()"), ("len", "len(_f())"), ("ascii", "ascii(_f())")]


def ml_field(form, ops, layout, tail="", comment=None):
    pre, brk, post = ML_LAYOUTS[layout]
    if comment is not None:
        brk = f"  # {comment}\n"
    p, q = ops
    return pre + ML_FORMS[form].replace("P", p).replace("Q", q).replace("@", brk) + post + tail


def ml_program(kind, field):
    return ML_SETUP + "def _f():\n    return " + ML_KINDS[kind](field) + "\n"


def multiline_cases():
    seen = set()

    def emit(gid, setup, sur, pins):
        try:
            compile(setup, "<gen>", "exec")
        except SyntaxError:
            return  # not a Python program: no row (the genuine-error rows are `plans/n603d/error_rows.py`)
        assert program_has_lone_surrogate(setup) == sur, setup
        assert gid not in seen, gid
        seen.add(gid)
        for oname, o in ML_OBSERVABLES:
            yield diffkit.case(f"{gid}.{oname}", o, setup=setup, lanes=LANES, group=gid, pins=pins,
                               label=f"{setup.splitlines()[-1].strip()} [{oname}]")

    for kind in ML_KINDS:
        for form in ML_FORMS:
            for oname, ops in ML_OPERANDS.items():
                # every layout x every field tail (depth 2: no tail; the tails are the depth-1 axis)
                for layout in ML_LAYOUTS:
                    for tname, tail in (ML_TAILS.items() if not kind.endswith("_d2") else [("none", "")]):
                        yield from emit(f"N:ml.{kind}.{form}.{oname}.{layout}.{tname}",
                                        ml_program(kind, ml_field(form, ops, layout, tail)), False, None)
                # every comment text at the break point
                for cname, ctext in ML_COMMENTS.items():
                    yield from emit(f"N:ml.{kind}.{form}.{oname}.comment_{cname}.none",
                                    ml_program(kind, ml_field(form, ops, "comment", comment=ctext)), False, None)
            # a lone-surrogate literal as the second operand: the keyed refusal at every layout
            for layout in ML_LAYOUTS:
                field = ml_field(form, ("n0", "'" + u4(0xD800) + "'"), layout)
                yield from emit(f"S:ml.{kind}.{form}.{layout}", ml_program(kind, field), True,
                                nested_refusal_pins("string literal", u4(0xD800), 0))


# EXECUTABLE SOURCE vs DEBUG TEXT: a field's expression is parsed from its source; CPython's `=` debug text
# (`Parser/lexer/lexer.c:_PyLexer_update_ftstring_expr`) is a separate text that pairs quotes without skipping a
# backslash, so after an escaped quote it may cut code out of the TEXT, never out of the expression. Literals holding
# an escaped quote and a `#` x wrappers x comments after them x the field tails x both field kinds and depth 2.
XS_LITERALS = {
    "sq": "'it" + B + "'s#ok'", "dq": '"say ' + B + '"#' + B + '" x"', "bs_q": "'a" + B + B + "' + '#'",
    "tsq": "'''it" + B + "'''s#ok'''", "two": "'" + B + "'#' + '#" + B + "''",
}
XS_WRAPPERS = {
    "bare": "L", "len": "len(L)", "str": "str(L)", "tuple": "(L,)", "list": "[L][0]", "cond": "L if n5 else s0",
    "call": "max(L, s0)",
}
XS_COMMENTS = {"none": None, "plain": "comment", "quote": "it's", "hash": "a # b", "rbrace": "x } y", "dquote": 'a "b',
               # a comment ending in what would be a conversion / a debug marker right before the field's end
               "bang": "x!r", "eq": "y ="}
XS_TAILS = {"none": "", "conv": "!r", "debug": "=", "spec": ":>12", "debug_conv": "=!s"}
XS_KINDS = {
    "field": lambda e: 'f"""{' + e + '}"""',
    "spec_field": lambda e: 'f"""{7:{' + e + '}}"""',
    "field_d2": lambda e: 'f"""{f\'\'\'{' + e + '}\'\'\'}"""',
    "spec_field_d2": lambda e: 'f"""{f\'\'\'{7:{' + e + '}}\'\'\'}"""',
}


def exec_source_cases():
    for kind, wrap_kind in XS_KINDS.items():
        for lname, lit in XS_LITERALS.items():
            for wname, w in XS_WRAPPERS.items():
                if kind.startswith("spec") and wname != "len":
                    continue  # a width is an int: only len() of the literal
                for cname, ctext in XS_COMMENTS.items():
                    for tname, tail in XS_TAILS.items():
                        if kind.startswith("spec") and tname != "none":
                            continue
                        expr = w.replace("L", lit) + ("" if ctext is None else f"  # {ctext}\n") + tail
                        setup = ML_SETUP + "def _f():\n    return " + wrap_kind(expr) + "\n"
                        try:
                            compile(setup, "<gen>", "exec")
                        except SyntaxError:
                            continue
                        assert not program_has_lone_surrogate(setup), setup
                        gid = f"N:xs.{kind}.{lname}.{wname}.{cname}.{tname}"
                        for oname, o in ML_OBSERVABLES:
                            yield diffkit.case(f"{gid}.{oname}", o, setup=setup, lanes=LANES, group=gid,
                                               label=f"{setup.splitlines()[-1].strip()} [{oname}]")


# NAMED ESCAPES: `\N{name}` is one escape (never a replacement field) in an f-string literal part and a format spec
# (`Parser/lexer/lexer.c:tok_get_fstring_mode`), decoded by the str decoder
# (`Objects/unicodeobject.c:_PyUnicode_DecodeUnicodeEscapeInternal2`, `case 'N'`; names by
# `Modules/unicodedata.c:_getcode`: case-insensitive, aliases, algorithmic families, Hangul syllables); a bytes
# literal keeps it verbatim and an escaped backslash makes `N{...}` text (in an f-string: a field).
NE_NAMES = {
    "bullet": "BULLET", "lower": "bullet", "alias": "BOM", "hangul": "HANGUL SYLLABLE GAG",
    "cjk": "CJK UNIFIED IDEOGRAPH-4E00", "cjk_lower": "cjk unified ideograph-9fff", "tangut": "TANGUT IDEOGRAPH-17000",
    "greek": "GREEK SMALL LETTER ALPHA", "control": "LINE FEED",
}
NE_CONTEXTS = {
    "str": lambda e: f"'a{e}b'", "tstr": lambda e: f"'''{e}'''", "fpart": lambda e: f"f'{e}{{n5}}'",
    "fpart_after": lambda e: f"f'{{n5}}{e}'", "fpart_only": lambda e: f"f'{e}'",
    "nested": lambda e: f"f'{{f'{e}{{n5}}'}}'", "nested_call": lambda e: f"f'{{len(f'{e}')}}'",
    "spec_fill": lambda e: f"f'{{n5:{e}>5}}'", "spec_fill_dyn": lambda e: f"f'{{n5:{e}<{{n5}}}}'",
    "spec_field": lambda e: f"f'{{7:{{len(f'{e}') + 2}}}}'", "concat": lambda e: f"'{e}' f'{{n5}}{e}'",
    "bytes": lambda e: f"b'{e}'", "escaped_bs": lambda e: f"'{B}{e}'", "escaped_bs_f": lambda e: f"f'{B}{e}'",
}
# the shape the review found (a field across lines whose tail holds the named escape), x alignments x widths x layouts
NE_FIELD_LAYOUTS = {"one_line": " ", "nl": "\n", "comment": "  # note\n", "comment_quote": "  # it's\n"}
NE_WIDTHS = {"3": "3", "n5": "{n5}", "8": "8"}


def named_escape_cases():
    def emit(gid, setup, label):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # `\N` in a bytes literal is an invalid escape (kept verbatim)
                compile(setup, "<gen>", "exec")
        except SyntaxError:
            return
        assert not program_has_lone_surrogate(setup), setup
        for oname, o in ML_OBSERVABLES:
            yield diffkit.case(f"{gid}.{oname}", o, setup=setup, lanes=LANES, group=gid, label=f"{label} [{oname}]")

    for nname, name in NE_NAMES.items():
        esc = B + "N{" + name + "}"
        for cname, ctx in NE_CONTEXTS.items():
            lit = ctx(esc)
            yield from emit(f"N:ne.{cname}.{nname}", ML_SETUP + f"def _f():\n    return {lit}\n", lit)
        for lname, brk in NE_FIELD_LAYOUTS.items():
            for aname, align in (("l", "<"), ("r", ">"), ("c", "^")):
                for wname, width in NE_WIDTHS.items():
                    for fname, first in (("s0", "s0"), ("and", "n0 and s0")):
                        field = "{" + first + brk + "or f'" + esc + "{n5}':" + align + width + "}"
                        yield from emit(f"N:ne.field.{nname}.{lname}.{aname}{wname}.{fname}",
                                        ML_SETUP + 'def _f():\n    return f"""' + field + '"""\n', field)


def cases():
    yield from witness_cases()
    yield from literal_cases()
    yield from path_cases()
    yield from astral_cases()
    yield from nested_cases()
    yield from nested_astral_cases()
    yield from multiline_cases()
    yield from exec_source_cases()
    yield from named_escape_cases()
