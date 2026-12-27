"""Generate the f-string grid corpus (`corpus.d/fstr1_grid.json`).

Axes: prefix (f, F, rf, fr and the other spellings) x quoting (', ", ''', \"\"\", the same quote reused inside a
field) x lines (one, several, a field spanning lines, a backslash continuation) x number of fields (0, 1, 2, 5, 12,
adjacent) x field expression x conversion x format spec x value kind x where the literal sits. Each family below
crosses the axes it names and takes the remaining ones round-robin, so every value of every axis appears in rows
with every value of the axes it is crossed with.

Every row's value is `_t(lambda: <f-string>)`: the string, or the name of the exception it raises, so a run-time
error row compares the exception type.

    python tests/differential/gen_fstr1_grid.py            # writes corpus.d/fstr1_grid.json
    python tests/differential/gen_fstr1_grid.py --check    # fails if the committed file differs
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "corpus.d", "fstr1_grid.json")

SETUP = '''from dataclasses import dataclass
def _t(f):
    try:
        return f()
    except BaseException as e:
        return type(e).__name__
@dataclass
class Pt:
    x: int
    y: float
class WithStr:
    def __str__(self):
        return "S!"
class WithRepr:
    def __repr__(self):
        return "R!"
class WithFmt:
    def __format__(self, spec):
        return "<" + spec + ">"
    def __repr__(self):
        return "WF"
class Obj:
    a = "attr"
def g(*args):
    return "-".join(args)
x = 42
y = -7
s = "héllo 😀"
d = {"k": "v", 'q': 3}
o = Obj()
c = True
w = 12
p = 3
n0 = 0
'''

# (name, python expression) -- the value catalogue
VALUES = [
    ("int", "42"), ("neg_int", "-1234"), ("big_int", "2**70"), ("bool", "True"),
    ("negzero", "-0.0"), ("inf", "float('inf')"), ("nan", "float('nan')"), ("f1e16", "1e16"),
    ("f1em7", "1e-7"), ("float", "-1234.5678"), ("str", "s"), ("none", "None"), ("list", "[1, 'a', 2.5]"),
    ("dict", "{'k': 1}"), ("tuple", "(1, 'b')"), ("set", "{3}"), ("dataclass", "Pt(1, 2.5)"),
    ("withstr", "WithStr()"), ("withrepr", "WithRepr()"), ("withfmt", "WithFmt()"), ("complex", "(1+2j)"),
]
NUMERIC = {"int", "neg_int", "big_int", "bool", "negzero", "inf", "nan", "f1e16", "f1em7", "float"}
INTEGRAL = {"int", "neg_int", "big_int", "bool"}

SPECS_ANY = ["", ">12", "*^11", "<8", "^9"]
SPECS_NUM = ["d", "b", "o", "x", "X", "#x", "c", "e", "E", "f", "F", "g", "G", "%", "n", ",", "_", "+", " ", "08.3f",
             "=+12,", "=10,.1f", "0=12", "z.1f", ".3", "=10", "*=10,", "<010,", "_.2f", ".2,f", "+.3e"]
SPECS_STR = [".3", "^10", ">12s", "s", "=5", "+"]
SPECS_NESTED = ["{w}", ">{w}.{p}f", "{'>'}{w}", "^{w},"]

CONVERSIONS = ["", "!r", "!s", "!a"]

def row(rid, fexpr, setup=SETUP):
    return {"id": rid, "_setup": setup, "expr": f"_t(lambda: {fexpr})"}


def gen():
    rows = []

    # 1. value kind x spec x conversion (each value with every generic spec and every conversion; numeric specs
    #    over the numeric values; str specs over every value; nested-spec fields over numerics)
    for vname, v in VALUES:
        specs = list(SPECS_ANY) + SPECS_STR + SPECS_NESTED[:1]
        if vname in NUMERIC or vname == "complex":
            specs += SPECS_NUM + SPECS_NESTED
        for i, spec in enumerate(specs):
            conv = CONVERSIONS[i % len(CONVERSIONS)] if vname not in ("withstr",) else ""
            if vname == "withstr" and conv == "!r":
                conv = ""
            body = "{ " + v + conv + (":" + spec if spec else "") + "}"
            rows.append(row(f"val_{vname}_{i:02d}", 'f"' + body.replace('"', "'") + '"'))
        for conv in CONVERSIONS:
            if vname == "withstr" and conv in ("!r", "!a"):
                continue
            rows.append(row(f"conv_{vname}_{conv[1:] or 'none'}", 'f"[{ ' + v.replace('"', "'") + conv + '}]"'))

    # 2. the `=` form: with and without spaces, with a conversion and a spec
    for i, (vname, v) in enumerate(VALUES[:12]):
        for j, form in enumerate(["{X=}", "{X = }", "{X=!s}", "{X=:>10}", "{ X =!r:^20}", "{X=:,}"]):
            if j == 5 and vname not in NUMERIC:
                continue
            rows.append(row(f"eq_{vname}_{j}", 'f"' + form.replace("X", v.replace('"', "'")) + '"'))

    # 3. field expression x conversion x quoting (the same quote reused inside the field)
    exprs = [
        ("name", "x"), ("attr", "o.a"), ("sub_dq", 'd["k"]'), ("sub_sq", "d['q']"), ("call", 'g("a", \'b\')'),
        ("cond", "x if c else y"), ("comp", "[i * 2 for i in range(3)]"), ("lambda", "(lambda q: q + 1)(2)"),
        ("walrus", "(n := 5)"), ("nested", "f'{f\"{x}\"}'"), ("dict", " {'a': 1} "), ("set", " {1, 2} "),
        ("nested_same", 'f"{x:>{w}}"'), ("arith", "x * 2 - y"), ("method", "s.upper()"), ("slice", "s[1:3]"),
    ]
    for qi, (qname, q) in enumerate([("dq", '"'), ("sq", "'"), ("tdq", '"""'), ("tsq", "'''")]):
        for ei, (ename, e) in enumerate(exprs):
            for ci, conv in enumerate(CONVERSIONS):
                spec = ["", ":>14", ":^16", ""][(ei + ci) % 4]
                rows.append(row(f"expr_{qname}_{ename}_{conv[1:] or 'none'}", f"f{q}<{{{e}{conv}{spec}}}>{q}"))

    # 4. prefix x quote kind x lines x number of fields (raw literal text with escapes and doubled braces)
    prefixes = ["f", "F", "rf", "fr", "Rf", "fR", "RF", "rF", "Fr", "FR"]
    quotes = [("dq", '"'), ("sq", "'"), ("tdq", '"""'), ("tsq", "'''")]
    counts = [0, 1, 2, 5, 12, "adj"]
    for pi, pfx in enumerate(prefixes):
        for qname, q in quotes:
            triple = len(q) == 3
            for li, lines in enumerate(["one", "several", "span", "cont"]):
                if lines == "several" and not triple:
                    continue
                for nc in counts:
                    if nc == "adj":
                        fields = "{x}{y}{s!r}"
                    else:
                        fields = " ".join("{" + ["x", "y", "s", "o.a", "x+1", "d['k']"][k % 6] + "}" for k in range(nc))
                    text = r"a\tb \d+ {{lit}} " + fields + r" C:\Temp\n"
                    if lines == "several":
                        text = text.replace(" ", "\n  ", 2)
                    elif lines == "span":
                        text += " {x\n + 1}"
                    elif lines == "cont":
                        text = "head \\\n" + text
                    rows.append(row(f"pfx_{pfx}_{qname}_{lines}_{nc}", f"{pfx}{q}{text}{q}"))

    # 5. every legal non-f prefix x quote kind (the prefix table) and implicit concatenation across lines
    for pfx in ["", "r", "R", "u", "U", "b", "B", "br", "Br", "bR", "BR", "rb", "rB", "Rb", "RB"]:
        for qname, q in quotes:
            body = r"a\d\n{x}" + ("\nline2" if len(q) == 3 else "")
            rows.append(row(f"lit_{pfx or 'none'}_{qname}", f"{pfx}{q}{body}{q}"))
    rows.append(row("concat_mixed", '(f"{x}" r"\\d" \'plain\\t\'\n rf"{y}\\w" F"{s!r}" "\\n")'))
    rows.append(row("concat_lines", '("a{x}" f"{x}"\n  fr\'\\b{y}\'\n  """t\n{s}""")'))

    # 6. where the literal sits
    places = {
        "argument": ("", 'g(f"{x}", rf"\\d{y}")'),
        "default": ('def fd(v=rf"\\b{x}"):\n    return v\n', "fd()"),
        "dict_key": ("", '{f"k{x}": 1, rf"r{y}": 2}'),
        "comprehension": ("", '[fr"{i}\\{i}" for i in range(3)]'),
        "lambda": ("", '(lambda z: F"<{z!r:^8}>")("q")'),
        "class_body": ('class CB:\n    t = rf"\\n{x}"\n    u = f"""{t}\n{x}"""\n', "(CB.t, CB.u)"),
        "match_guard": ('def mg(v):\n    match v:\n        case int() if f"{v:03d}" == "042":\n'
                        '            return rf"hit\\{v}"\n        case _:\n            return "miss"\n', "(mg(42), mg(7))"),
        "statement": ('st = fR"{x:>{w}}\\x"\nst += F\'{y=}\'\n', "st"),
        "multiline_call": ("", 'g(\n    f"""a\n{x}""",\n    rf\'\'\'b\\{y}\n\'\'\',\n)'),
    }
    for name, (extra, expr) in places.items():
        rows.append(row(f"where_{name}", expr, SETUP + extra))

    # 7. run-time errors in a field: their exception type
    for name, e in [("zerodiv", 'f"{1/n0}"'), ("keyerror", 'f"{d[\'zz\']}"'), ("badspec", 'f"{x:q}"'),
                    ("badspec_str", 'f"{s:d}"'), ("dynbad", 'f"{x:{\'zz\'}}"'), ("attr", 'f"{o.zz}"'),
                    ("complex_zero", 'f"{(1+2j):05}"'), ("complex_eq", 'f"{(1+2j):=9}"'),
                    ("complex_code", 'f"{(1+2j):d}"'), ("obj_spec", 'f"{[1]:>5}"')]:
        rows.append(row(f"err_{name}", e))

    # 8. a backslash followed by a line break inside an f-string: the escaped character is taken with the backslash
    #    (a literal part, a format spec, a nested spec: decoded away unless raw), and between a field's tokens it is
    #    a line continuation (the expression, before a conversion, around the `=`, a nested spec field); prefix
    #    (plain and raw) x quote kind x position
    bsnl = "\\\n"
    positions = [
        ("text", "a" + bsnl + "b{x}"), ("text_end", "{x}a" + bsnl), ("expr_start", "{" + bsnl + "x}"),
        ("expr_mid", "{x +" + bsnl + " 1}"), ("expr_end", "{x" + bsnl + "}"), ("before_conv", "{x" + bsnl + "!r}"),
        ("after_conv", "{x!r" + bsnl + "}"), ("before_eq", "{x" + bsnl + "=}"), ("after_eq", "{x=" + bsnl + "}"),
        ("eq_spec", "{x=:>" + bsnl + "6}"), ("spec_start", "{x:" + bsnl + ">6}"), ("spec_mid", "{x:>" + bsnl + "6}"),
        ("spec_end", "{x:>6" + bsnl + "}"), ("spec_conv", "{x!r:" + bsnl + "^7}"),
        ("nested_expr_end", "{x:>{w" + bsnl + "}}"), ("nested_expr_start", "{x:>{" + bsnl + "w}}"),
        ("nested_after", "{x:>{w}" + bsnl + "}"), ("nested_spec", "{x:>{w:" + bsnl + "}}"),
        ("float_spec", "{y:+" + bsnl + ".2f}"), ("two_fields", "{x" + bsnl + "}" + bsnl + "{y:" + bsnl + "05}"),
    ]
    for pfx in ["f", "rf", "F", "fR"]:
        for qname, q in quotes:
            for pname, body in positions:
                # CPython 3.14.7 raises MemoryError for `{x=:>\` NL `6}` in a triple-quoted f-string inside a
                # function or lambda (an oracle defect, not generated)
                if pname == "eq_spec" and len(q) == 3:
                    continue
                rows.append(row(f"bsnl_{pfx}_{qname}_{pname}", f"{pfx}{q}{body}{q}"))
    # ... and in a string literal of every other prefix (the continuation is decoded away unless raw)
    for pfx in ["", "r", "u", "U", "b", "br", "Rb"]:
        for qname, q in quotes:
            rows.append(row(f"bsnl_lit_{pfx or 'none'}_{qname}", f"{pfx}{q}a{bsnl}b{q}"))

    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)), "duplicate ids"
    return rows


def main():
    text = json.dumps(gen(), indent=1, ensure_ascii=False) + "\n"
    if "--check" in sys.argv:
        with open(OUT, encoding="utf-8") as fh:
            committed = fh.read()
            if committed != text:
                want = {r["id"]: r for r in gen()}
                try:
                    have = {r["id"]: r for r in json.loads(committed)}
                except ValueError:
                    have = {}
                diff = sorted(i for i in want.keys() | have.keys() if want.get(i) != have.get(i))
                print(f"fstr1_grid.json is stale: regenerate it ({len(diff)} rows differ)")
                for i in diff:
                    print(f"  row {i}: committed {json.dumps(have.get(i, {}).get('expr'), ensure_ascii=False)}, "
                          f"generated {json.dumps(want.get(i, {}).get('expr'), ensure_ascii=False)}")
                sys.exit(1)
        print("fstr1_grid.json up to date")
        return
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    print(f"wrote {len(gen())} rows to {OUT}")


if __name__ == "__main__":
    main()
