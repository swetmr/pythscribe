"""The V-U4 PBT families run against the SHIPPED runtime (plan MU0 0.4): each family draws its examples once
(derandomized), builds ONE program that applies every op of the family to every example, and runs it under the live
CPython 3.14.7 and, compiled by `pyths`, on each JS host. The property is op_host(x) == op_CPython(x), including the
exception type and message.
"""
from __future__ import annotations

import functools

import _oracle as O
import _strategies as T


def src(v) -> str:
    """Python source for a value, strings built from code points (`_u_s`), so no literal escape is involved."""
    if isinstance(v, str):
        return "_u_s([%s])" % ",".join(str(ord(c)) for c in v)
    if isinstance(v, (bool, int, float)) or v is None:
        return repr(v)
    if isinstance(v, tuple):
        return "(" + "".join(src(x) + ", " for x in v) + ")"
    if isinstance(v, list):
        return "[" + ", ".join(src(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{src(k)}: {src(x)}" for k, x in v.items()) + "}"
    raise TypeError(type(v))


# Witnesses pinned as @example (the D-S rows the shipped runtime is known to break, so each op's xfail is forced).
TEXT_EXAMPLES = ["ΑΣ", "aΣ", "ΣΣ", "ß", "İ", "͸", "\U000e0000", "࢏",
                 "Ᲊ", "é", "Å", "　abc　", "﻿x﻿", "a①", "\U0001f600ｚ"]

TEXT_OPS = [(m, f"x.{m}()") for m in (
    "lower", "upper", "casefold", "title", "capitalize", "swapcase", "isalpha", "isdecimal", "isdigit", "isnumeric",
    "isalnum", "isspace", "isupper", "islower", "istitle", "isprintable", "isidentifier", "isascii", "strip",
    "lstrip", "rstrip", "split", "splitlines")] + [
    (f, f"unicodedata.normalize({f!r}, x)") for f in ("NFC", "NFD", "NFKC", "NFKD")] + [("repr", "repr(x)")]

PAIR_OPS = [("lt", "x[0] < x[1]"), ("le", "x[0] <= x[1]"), ("gt", "x[0] > x[1]"), ("ge", "x[0] >= x[1]"),
            ("sorted", "sorted([x[0], x[1]])"), ("min", "min(x[0], x[1])"), ("max", "max(x[0], x[1])")]

NUM_OPS = {
    "int": ("int(x[0], x[1])", []),
    "float": ("float(x[0])", []),
    "complex": ("complex(x[0])", []),
    "Decimal": ("repr(Decimal(x[0]))", ["from decimal import Decimal"]),
    "Fraction": ("repr(Fraction(x[0]))", ["from fractions import Fraction"]),
}
NUM_EXAMPLES = {
    "int": [("١٢٣", 10), ("٠x1f", 0), ("\U00011de0", 10), ("\U0001f600" * 150, 10)],
    "float": [("﻿1.5", None), ("١٢٣.٥", None), ("\x851.5", None)],
    "complex": [("﻿1", None), ("(١+٢j)", None), ("1_0j", None)],
    "Decimal": [("﻿1", None), ("١٢.٥", None), ("_12", None)],
    "Fraction": [("﻿1", None), ("١/٢", None), ("1 / 2", None)],
}


@functools.lru_cache(maxsize=None)
def families() -> dict:
    """{family: (inputs, [(op, expr)], setup imports)} -- drawn once per session."""
    fam = {}
    fam["text"] = (T.draw(T.unicode_text(), T.MIN_EXAMPLES, TEXT_EXAMPLES), TEXT_OPS, ["import unicodedata"])
    pairs = T.draw(T.unicode_text().flatmap(lambda a: T.unicode_text().map(lambda b: (a, b))), T.MIN_EXAMPLES,
                   [("ｚ", "\U0001f600"), ("￿", "\U00010000"), ("\ud800", "")])
    fam["pairs"] = (pairs, PAIR_OPS, [])
    for kind, (expr, imports) in NUM_OPS.items():
        xs = T.draw(T.numeric_literal(kind), T.MIN_EXAMPLES, NUM_EXAMPLES[kind])
        fam[f"num_{kind}"] = (xs, [(kind, expr)], imports)
    specs = T.draw(T.format_spec(), T.MIN_EXAMPLES, [(5, "١٠"), (5, "٠٥"), (5, "١>5")])
    fam["format"] = (specs, [("format", "format(x[0], x[1])")], [])
    fields = T.draw(T.field_name(), T.MIN_EXAMPLES // 2, [("{٠}", ("a", "b", "c")),
                                                         ("{0[١]}", ([10, 20, 30],))])
    fam["fields"] = (fields, [("str.format", "x[0].format(*x[1])")], [])
    fam["json"] = (T.draw(T.json_value(), T.MIN_EXAMPLES, [({"\U0001f600": 1, "ｚ": 2}, True, True),
                                                           ("é", False, True), ("\ud800", False, False)]),
                   [("json.dumps", "json.dumps(x[0], sort_keys=x[1], ensure_ascii=x[2])")], ["import json"])
    fam["strptime"] = (T.draw(T.strptime_input(), T.MIN_EXAMPLES, [("1٢", "%d"), ("99", "%y"), ("60 2020", "%j %Y"),
                                                                   ("0102", "%m%m")]),
                       [("strptime", "str(datetime.strptime(x[0], x[1]))")], ["from datetime import datetime"])
    isos = T.draw(T.iso_input(), T.MIN_EXAMPLES, [("datetime", "2020-01-01é12:00"), ("date", "٢020-01-01")])
    fam["iso"] = (isos, [("fromisoformat", "str((date if x[0] == 'date' else datetime).fromisoformat(x[1]))")],
                  ["from datetime import date, datetime"])
    return fam


def family_program(inputs, ops, setup) -> str:
    lines = [O.PRELUDE, "".join(f"{line}\n" for line in setup)]
    lines.append("_U_IN = [\n" + "".join(f"    {src(x)},\n" for x in inputs) + "]\n")
    for i, (_name, expr) in enumerate(ops):
        lines.append(f"def _u_op_{i}(x):\n    return {expr}\n")
    lines.append("_U_OPS = [" + ", ".join(f"_u_op_{i}" for i in range(len(ops))) + "]\n")
    lines.append("for _x in _U_IN:\n    _u_rows.append([_u_run1(f, _x) for f in _U_OPS])\n")
    lines.append(O.EPILOGUE)
    return "".join(lines)
