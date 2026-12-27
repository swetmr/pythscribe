"""The V-U3 SPOT table, S1-S21 (spec 25-09-26-lib-full-unicode-strings, validation V-U3), one row per expression.

Each row is a Python expression (plus optional setup lines) run TWICE: as plain Python under the live CPython 3.14.7
(the expected value -- never the table in validation.md, so a stale table is RED too) and compiled by the real
`pyths` against the shipped runtime on node, Bun and Deno.

Lone surrogates are written `chr(0xd800)`: the shipped compiler turns a `'\\ud800'` literal into the six-character
text `\\ud800` (a measured, pre-existing compiler bug, reported with MU0; outside this milestone), and the SPOT is about
the runtime's string semantics, not that literal.

XFAIL holds the strict-xfail rows: the shipped runtime's MEASURED value on this tree (main 141ef6b6, node 22.15,
Bun 1.3.14, Deno 2.9.5; re-measured after the main 64cbbb61 merge, where only S21-216 changed), quoted, with the
divergence ID it belongs to. A row the compiler refuses is the outcome ("compile", <first error line>). MU1 flips every one of them (and deletes the
entry in the same change); a row that starts passing before then is XPASS(strict) = RED.
"""
from __future__ import annotations

DT = ["from datetime import datetime, date"]
DEC = ["from decimal import Decimal"]
FR = ["from fractions import Fraction"]
UD = ["import unicodedata"]
JS = ["import json"]


def _r(sid, expr, setup=()):
    return {"sid": sid, "expr": expr, "setup": list(setup)}


def _strp(data, fmt):
    return _r("S19a", f"str(datetime.strptime({data!r}, {fmt!r}))", DT)


ROWS = [
    # S1
    *[_r("S1", f"'\u00df'.{m}()") for m in ("upper", "casefold", "title", "capitalize", "swapcase", "lower")],
    # S2
    _r("S2", "'\u0130'.lower()"), _r("S2", "len('\u0130'.lower())"), _r("S2", "'\u0130'.casefold()"),
    _r("S2", "'\u0131'.upper()"),
    # S3 final sigma
    *[_r("S3", f"{s!r}.lower()") for s in ("\u039f\u0394\u039f\u03a3", "\u03a3\u0391", "\u0391\u03a3 \u0391", "\u03a3",
                                          "A\u03a3\u02b0", "A\u03a3\u02b0b", "\u02b0\u03a3\u02b0")],
    # S4 D-S1/2/3
    _r("S4", "'\u0391\u03a3'.title()"), _r("S4", "'\u0391\u03a3'.capitalize()"), _r("S4", "'a\u03a3'.swapcase()"),
    _r("S4", "'\u03a3\u03a3'.title()"),
    # S5
    *[_r("S5", e) for e in ("int('\u0661\u0662\u0663')", "int('\u0661_\u0662')", "int('\u0661\u0662', 16)",
                            "int('\uff11\uff12')", "int('\\xa05\\u3000')", "int('\\U0001d7d9')",
                            "int('\u0660x1f', 0)", "int('0x\u0661f', 0)", "int('\u0660b\u0661', 0)",
                            "int('0x_\u0661f', 0)", "int('\u0660\u0660', 0)", "int('\u0661\u0662', 8)",
                            "int('\\U0001d7d9\u0662', 3)", "int('z', 36)")],
    # S6
    *[_r("S6", e) for e in ("int('\u00b2')", "int('\\ufeff5')", "int('\\x1c5')", "int('\\U00011de0')",
                            "int('\u0660\u0661', 0)", "int('0_x1f', 0)", "int('1', 1)", "int('1', 37)")],
    # S7 D-S4 / D-L1 / D-L2
    *[_r("S7", e) for e in ("float('\\ufeff1.5')", "float('\u0661\u0662\u0663.\u0665')", "float('\\x851.5')",
                            "float('\\u3000-1e\u0662\\u3000')", "float('\u0661_\u0662')", "float('\u0661__\u0662')",
                            "float('\uff49\uff4e\uff46')")],
    # S8
    *[_r("S8", e) for e in ("'\\u3000abc\\u3000'.strip()", "'\\u3000'.isspace()", "'a\\u3000b\\x1cc\\x85d\\xa0e'.split()",
                            "'\\ufeffx\\ufeff'.strip()", "'\\u200bx'.strip()", "'\\u180ex'.strip()")],
    # S9
    *[_r("S9", e) for e in ("'\u00b2'.isdigit()", "'\u00b2'.isdecimal()", "'\u00bd'.isnumeric()", "'\u00bd'.isdigit()",
                            "'\u4e09'.isnumeric()", "'\u0661'.isdecimal()")],
    # S10
    *[_r("S10", e, UD) for e in ("unicodedata.normalize('NFKC', '\ufb01')", "unicodedata.normalize('NFD', '\u00e9')",
                                 "unicodedata.normalize('NFC', 'e\\u0301')", "unicodedata.normalize('NFKD', '\u2460')",
                                 "unicodedata.normalize('NFC', '\\u212b')", "unicodedata.normalize('NFKC', '\uff21')",
                                 "unicodedata.is_normalized('NFC', '\u00e9')", "unicodedata.unidata_version")],
    # S11 D-S5 (+ r3 lone-surrogate rows; JS path only)
    *[_r("S11", e) for e in ("'\\uff5a' < '\\U0001f600'", "'\\uffff' < '\\U00010000'",
                             "sorted(['\\U0001f600', '\\uff5a'])", "min('\\U0001f600', '\\uff5a')",
                             "max('\\U0001f600', '\\uff5a')", "sorted([chr(0xd800), '\\ue000'])",
                             "chr(0xdbff) < '\\U00010000'", "'\\U0010ffff' < chr(0xdfff)",
                             "'\\U00010000' < chr(0xd800) + '\\ue000'", "'\\U0001f600' < chr(0xd83d) + '\\uffff'",
                             "sorted(['\\U00010000', chr(0xd800) + '\\ue000'])")],
    # S12 D-S6
    *[_r("S12", e) for e in ("repr('\\u0378')", "repr('\\U000e0000')", "repr('a\\u3000')", "str(['\\u0378'])")],
    # S13
    *[_r("S13", e) for e in ("'\u01c6'.title()", "'\ufb03'.upper()", "'\u0149'.upper()", "'\u1f80'.upper()",
                             "'\u1f80'.title()", "'\\U00010400'.lower()", "'\u2160'.isupper()", "'\u02b0'.islower()",
                             "'\u01c5'.istitle()", "'\u01c5'.isupper()", "'a\u2460'.isidentifier()",
                             "'\ufb01'.isidentifier()", "'\u2118'.isidentifier()")],
    # S14 D-S8 (host drift)
    *[_r("S14", e) for e in ("'\\u1c89'.lower()", "'\\ua7cb'.lower()", "'\\u088f'.isalpha()")],
    # S15 the flagship (the plain-Python body; the engine="python" binding is MU3's)
    *[_r("S15", f"clean_phone({s!r})", [
        "def clean_phone(s):",
        "    d = [c for c in s.strip() if c.isdigit()]",
        "    if len(d) != 10:",
        "        return None",
        "    return '+1-' + ''.join(d[0:3]) + '-' + ''.join(d[3:6]) + '-' + ''.join(d[6:])",
    ]) for s in (" \u0660\u0661\u0662\u3000\u0663\u0664\u0665-\u0666\u0667\u0668\u0669 ", "\xa0(555) 123-4567\xa0",
                 "(555)\u00b2123-4567")],
    # S16 format mini-language (D-L4, D-S12, D-L6)
    *[_r("S16", e) for e in (
        "format(5, '\u0661\u0660')", "format(5, '\u0661\u0660.\u0662f')", "'{:\u0661\u0660}'.format(5)",
        "'{0:{1}}'.format(5, '\u0661\u0660')", "f'{5:\u0661\u0660}'", "format(5, '\u0660\u0665')",
        "format(5, '\\U0001d7d9')", "format(5, '\u00b25')", "format(5, '\u0661>5')", "format(1234567, '\u0661\u0660,')",
        "format(3.14159, '.\u0661f')", "format(5, '\u0661' * 20)", "format(5, '\\U0001f600<\u0661\u0660')",
        "'{\u0660}'.format('a')", "'{\u0661}'.format('a', 'b')", "'{0[\u0661]}'.format([10, 20])",
        "'{0[\u0661]}'.format({'\u0661': 3})", "'{\u0660}{}'.format('a', 'b')", "'{}{\u0660}'.format('a', 'b')",
        "'%\u0661\u0660d' % 5", "'%\\x1ed' % 5", "'%\\x1fd' % 5", "'%\u01305d' % 5", "'%\u012dd' % 5")],
    # S17 complex / Decimal / Fraction (D-S4a-c, D-L3, D-L3g)
    *[_r("S17", f"complex({s!r})") for s in ("\ufeff1", "\u3000\u0661+\u0662j\u3000", "(\u0661+\u0662j)",
                                             "\u0661e\u0662j", "\x851", "\x1c1", "1_0j", "1__0j")],
    *[_r("S17", f"repr(Decimal({s!r}))", DEC) for s in ("\ufeff1", "\u0661\u0662.\u0665",
                                                         "\u3000-\uff11\uff12e\u0662\u3000", "\x1c12\x1c", "_12",
                                                         "1\u30002", "Inf", "NaN\u0661")],
    *[_r("S17", f"repr(Fraction({s!r}))", FR) for s in ("\ufeff1", "\u0661/\u0662", "\u0661.\u0665", "\x1c1/2\x1c",
                                                        "1 / 2", "1__0/3", "1/0")],
    # S18 every string-ordering site (D-S11)
    _r("S18", "json.dumps({'\\U0001f600': 1, '\\uff5a': 2}, sort_keys=True)", JS),
    _r("S18", "json.dumps(vars(o), sort_keys=True)",
       JS + ["class O:", "    pass", "o = O()", "setattr(o, '\\U0001f600', 1)", "setattr(o, '\\uff5a', 2)"]),
    _r("S18", "[n for n in dir(o) if not n.startswith('_')]",
       ["class O:", "    pass", "o = O()", "setattr(o, '\\U0001f600', 1)", "setattr(o, '\\uff5a', 2)"]),
    # S19a strptime (D-L5): accepting, then raising
    *[_strp(d, f) for d, f in (("1\u0662", "%d"), ("\u0662\u0660\u0662\u0660", "%Y"), ("\u0661", "%H"),
                               ("\u0662\u0660", "%y"), ("1\u0662:3\u0660", "%H:%M"), ("\u3000 5", " %d"),
                               ("5\u3000", "%d "), ("\x1c5", " %d"), ("\u02bc5", "'%d"), ("5\u212a", "%dk"),
                               ("5\u0130", "%di"), ("5\u0131", "%di"), ("5\u1e9e", "%d\u00df"),
                               ("\u0662", "%d"), ("\u0663\u0661", "%d"), ("\u0661", "%m"), ("\u0661\u0662", "%H"),
                               ("\u0661\u0662\u0663\u0664\u0665\u0666", "%f"), ("\u0661\u0662:\u0663\u0660", "%H:%M"),
                               ("\ufeff5", " %d"), ("5ss", "%d\u00df"))],
    # S19b the ASCII arm of the same rewrite (D-S15; rule 7)
    *[_r("S19b", f"str(datetime.strptime({d!r}, {f!r}))", DT) for d, f in (
        ("99", "%y"), ("1.5", "%S.%f"), ("2020 32", "%Y %j"), ("00", "%d"), ("32", "%d"), ("202099", "%Y%y"),
        ("992020", "%y%Y"), ("2020 \u0669\u0669", "%Y %y"), ("2020 32 03-15", "%Y %j %m-%d"),
        ("03-15 32 2020", "%m-%d %j %Y"), ("32 2020", "%j %Y"), ("32 2020 99", "%j %Y %y"), ("2021 366", "%Y %j"),
        ("2020-01 02", "%Y-%m %m"), ("60 2020", "%j %Y"))],
    # (the error KIND is captured by name: `re.error` itself is refused at compile time since main 64cbbb61, by
    # design -- naming it would turn the row into a compile refusal and stop measuring strptime)
    *[_r("S19b", "r", DT + ["r = 'ok'", "try:", f"    datetime.strptime({d!r}, {f!r})",
                             "except ValueError:", "    r = 'V'", "except Exception as e:",
                             "    r = 'E:' + type(e).__name__ + ':' + str(e)"])
      for d, f in (("0102", "%m%m"), ("9999 366", "%Y %j"), ("0000 001", "%Y %j"))],
    # S19c fromisoformat + json.loads (D-S13)
    *[_r("S19c", e, DT) for e in (
        "str(date.fromisoformat('\u0662\u0660\u0662\u0660-01-01'))", "str(date.fromisoformat('\uff12\uff10\uff12\uff10-01-01'))",
        "str(date.fromisoformat('2020-01-0x'))", "str(datetime.fromisoformat('2020-01-01\u00e912:00'))",
        "str(datetime.fromisoformat('2020-01-01\\u300012:00'))", "str(datetime.fromisoformat('2020-01-01\\U0001f60012'))",
        "str(datetime.fromisoformat('2020-01-01\u00e9\u00e912:00'))", "str(datetime.fromisoformat('2020-01-01T\u0661\u0662:00'))")],
    # kind only (validation V-U3 S19c: JSONDecodeError message parity is pre-existing and out of scope)
    *[dict(_r("S19c", f"type(json.loads({s!r})).__name__", JS), kind_only=True) for s in ("\u0661", "\u30001")],
    # S20 json.dumps escaping (D-S10)
    *[_r("S20", f"json.dumps({x}{kw})", JS) for x in ("'\u00e9'", "'\\x7f'", "'\\u2028'", "'\\U0001f600'", "chr(0xd800)")
      for kw in ("", ", ensure_ascii=False")],
    _r("S20", "json.dumps({'\u00e9': 'x'})", JS),
    # S21 messages / kinds (D-S14)
    _r("S21", "int('\\U0001f600' * 150)"),
    _r("S21", "r", DEC + ["r = 'none'", "try:", "    Decimal('x')", "except ValueError:", "    r = 'V'",
                          "except ArithmeticError:", "    r = 'A'"]),
    _r("S21", "issubclass(decimal.InvalidOperation, ValueError)", ["import decimal"]),
    # MU1 additions (appended so the earlier row ids keep their numbers).
    # S11b V-U9: the codegen arms (a typed str-str compare must route to pyLt, never the bare Num-Num operator; a
    # chained compare) and the inheriting sorting sites (heapq, bisect).
    _r("S11b", "a < b", ["a: str = '\\uff5a'", "b: str = '\\U0001f600'"]),
    _r("S11b", "'\\ue000' < '\\uff5a' < '\\U0001f600'"),
    _r("S11b", "heapq.nsmallest(2, ['\\U0001f600', '\\uff5a', 'a'])", ["import heapq"]),
    _r("S11b", "bisect.bisect(['a', '\\uff5a'], '\\U0001f600')", ["import bisect"]),
    # S16b D-L4 / D-L6 messages found while closing them (requirements 3.9): an astral %-conversion char (one cp,
    # code-point index), the unknown-presentation-type rule (cp outside 33..127 shown as \\x<hex>), the parse-time
    # grouping-vs-type check, and the field-name element lookup (Python __getitem__: IndexError / KeyError).
    *[_r("S16b", e) for e in ("'%\\U0001f600d' % 5", "'\\U0001f600%\\u0661d' % 5", "format(5, '\\u00b2')",
                              "format(5, '_q')", "format(1234567, '_\\u2460')", "format(5, ',\\U0001d7d9')",
                              "'{0[5]}'.format([1])", "'{0[x]}'.format({'y': 1})", "format(5, '.3,q')",
                              # the None presentation type's exponent rule (found by the format PBT family): decided
                              # before '#' adds its point
                              "format(-2.5, '#.1')", "format(2.0, '.3')", "format(25.0, '#.2')",
                              "format(-2.5, '\\u02e5= #\\u0660.1')")],
    # S8b str.split's whitespace in namedtuple field names (CPython: field_names.replace(',', ' ').split())
    *[_r("S8b", f"namedtuple('P', {f!r})._fields", ["from collections import namedtuple"])
      for f in ("a\x1cb", "a\x85b", "a,b　c")],
    # MU1 r1 (review B1): Decimal's unary ops and quantize go through _check_nans (a quiet NaN is returned unchanged,
    # sign and payload kept; a signaling NaN raises InvalidOperation), then _fix (28 digits; a zero is +0); bool.
    *[_r("S17b", e, DEC) for e in (
        "str(-Decimal('NaN'))", "str(-Decimal('-NaN'))", "str(-Decimal('-NaN5'))", "str(abs(Decimal('-NaN')))",
        "str(abs(Decimal('-NaN5')))", "str(+Decimal('-NaN5'))", "str(-Decimal('sNaN'))", "str(+Decimal('sNaN'))",
        "str(abs(Decimal('sNaN')))", "str(-Decimal('-sNaN7'))", "str(+Decimal('-sNaN7'))", "str(abs(Decimal('-sNaN7')))",
        "str(-Decimal('Infinity'))", "str(abs(Decimal('-Infinity')))", "str(+Decimal('-0'))", "str(abs(Decimal('-0')))",
        "str(-Decimal('-1.2345678901234567890123456789012'))", "str(+Decimal('1.2345678901234567890123456789012'))",
        "str(-Decimal('NaN' + '1' * 30))", "str(Decimal('Inf').quantize(Decimal(1)))",
        "str(Decimal('-Inf').quantize(Decimal('Inf')))", "str(Decimal('-NaN3').quantize(Decimal(1)))",
        "str(Decimal(1).quantize(Decimal('NaN4')))", "str(Decimal(1).quantize(Decimal('sNaN')))",
        "bool(Decimal('0'))", "bool(Decimal('-0.00'))", "bool(Decimal('NaN'))", "bool(Decimal('1E-30'))")],
    # MU1 r1 (review B2, S1-S3): fromisoformat's hour-24 rule and offset-range message; strptime's space-padded %d / %H
    # groups and its TypeError text.
    *[_r("S19e", f"repr(datetime.fromisoformat({s!r}))", DT) for s in (
        "2020-01-01T24:00:00", "2020-01-01T24:00", "2020-12-31T24:00:00", "2020-01-01T24:00:01", "2020-02-29T24:00",
        "2020-02-30T24:00", "9999-12-31T24:00", "2020-01-01T24", "2020-01-01T24:00:00.000001", "2020-01-01T24:00+01:00",
        "2020-01-01T24:60", "2020-01-01T00:00+24:00", "2020-01-01T00:00-24:00", "2020-01-01T00:00-25:30:01.5")],
    *[_r("S19e", f"repr(datetime.strptime({d!r}, {f!r}))", DT) for d, f in (
        ("2020-01- 7", "%Y-%m-%d"), ("2020 5:00", "%Y %H:%M"), ("2020  1", "%Y %d"), ("2020  0", "%Y %d"))],
    *[_r("S19e", f"datetime.strptime({a!r}, {b!r})", DT) for a, b in ((5, "%d"), ("5", 5), (None, "%d"), (b"5", "%d"))],
    # MU1 r1 (review B3a): str.format's field-name grammar (unicode_format.h) and its accessors (getattr / getitem)
    *[_r("S16c", f"{f!r}.format({a})", ["class O:", "    a = 1"]) for f, a in (
        ("{0.zz}", "O()"), ("{0.zz}", "3"), ("{0.zz}", "'x'"), ("{0.}", "O()"), ("{0..a}", "O()"), ("{0[]}", "[1]"),
        ("{0[a]b}", "{'a': 1}"), ("{0[1}", "[1, 2]"), ("{0[}]}", "{'}': 7}"), ("{0[:]}", "{':': 5}"), ("{.a}", "O()"),
        ("{0.a.real}", "O()"), ("{0[1]x}", "[1, 2]"), ("{0]}", "[1]"), ("{0!}", "7"), ("{0!rr}", "7"), ("{0!x}", "7"),
        ("{0:{1:{0}}}", "7, 3"), ("{0{}", "7"), ("{0!\x01}", "7"), ("{0[99999999999999999999]}", "[1]"),
        ("{0.imag}", "2j"))],
    # MU1 r1 (review B3b): the None presentation type in repr mode under '#' (Py_DTSF_ALT)
    *[_r("S16c", f"format({v}, {sp!r})") for v, sp in (
        ("1e20", "#"), ("1e16", "#"), ("1e-05", "#"), ("5e-324", "#10"), ("1e20", "+#"), ("1e20", "#010"), ("1.0", "#"),
        ("1e16", "#.0"), ("1e20", "#,"), ("float('inf')", "#"), ("5", "z.1"))],
]

# S19d: a RECORDED LOUD divergence, not a parity row (validation V-U3 S19d): CPython returns the value (the C
# UTF-8-length artefact), the runtime must raise CPython's ValueError text. Asserted on both sides.
S19D = [
    ("str(date.fromisoformat('20200101\u00e9'))", ("ok", ("s", "2020-01-01")),
     "Invalid isoformat string: '20200101\u00e9'"),
    ("str(date.fromisoformat('2020W011\u00e9'))", ("ok", ("s", "2019-12-30")),
     "Invalid isoformat string: '2020W011\u00e9'"),
]

for i, r in enumerate(ROWS):
    r["id"] = f"{r['sid']}-{i:03d}"

# (row id, host) -> (the divergence it belongs to, the MEASURED shipped outcome, rendered by _oracle.show). A row in
# this table must FAIL with exactly that outcome: equal to CPython is XPASS(strict) = RED, and a DIFFERENT wrong value
# is a plain failure (the test raises a non-xfail error), so a drift between two wrong answers is never hidden.
# Measured on this tree (main 141ef6b6 runtime, unmodified), node v22.15.0 / Bun 1.3.14 / Deno 2.9.5.
XFAIL = {
}

# The poisoned leg (validation V-U5, plan 0.5): the rows whose shipped program used a poisoned host Unicode facility,
# with the MEASURED set of poisons that fired (one node process per row). Each is strict-xfail; MU1 empties it.
POISON_FIRED = {
}

# The poisoned PBT slice (validation V-U5's ">= 2,000-example slice of V-U4's PBT"): (family, op) -> the MEASURED set of
# poisons that fired over all the family's draws on the shipped runtime (one node process per op). Strict-xfail.
POISON_PBT_FIRED = {
}

# A row whose ONE-ROW program (the poisoned leg compiles each row alone) measures a different shipped value than the
# grouped program. Empty since the main 64cbbb61 merge: S21-216 (a bare `ValueError` bound only when another row names
# it in an `except`, measured on 141ef6b6) is now refused at compile time in both forms, which XFAIL pins.
POISON_ROW_VALUE: dict = {}
