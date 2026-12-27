"""Generate and judge the rows of a class pattern whose class NAME is a built-in spelling the program binds.

A class pattern `case NAME(...)` tests the object NAME is bound to where the pattern runs (Python/codegen.c
`codegen_pattern_class` loads the class as an ordinary name; Python/ceval.c `_PyEval_MatchClass` decides the
one-positional rule of the built-in types from the class object). Axes:
  spelling     every built-in type spelling the emitter lowers specially in a class pattern (bool bytearray bytes
               dict float frozenset int list set str tuple), and a built-in exception spelling (ValueError);
  binding      unbound (the built-in itself), a parameter, a local assignment, a local class, a module class, a
               module assignment read in a function and at module level, an import under that name (a stdlib
               class, a stdlib class with fields, a non-class), a `global`
               assigned in another function, a loop target, an enclosing function's variable;
  value        what the binding holds: the built-in of that spelling, another built-in, a user class with
               `__match_args__`, a dataclass, a non-class (an int);
  shape        no sub-pattern, one positional, a keyword, nested in a sequence pattern, nested in a mapping
               pattern, in an or-pattern;
  subject      an instance of the bound class, an instance of the built-in the spelling names, neither (None).
Each (spelling, binding, value) is one program; every (shape, subject) is one row of it, printed as one line.
Method rows (`ma2_meth_*`): `__match_args__` naming a method, classmethod, staticmethod, inherited method and a
property; observables: the call's result, `==` against `getattr`, `__name__`, `type(a) is type(getattr(...))`.

Usage (repo root):  python3.14 tests/differential/gen_matchargs1_r2.py --pyths BIN [--base BIN --base-tree DIR]
                    [--record FILE] [--control NAME] [--only TEXT]
Exit status 1 when a row is DIFFERENT and was not already different on base (or, with --base, a row right on base
changed); with --control, 0 when some row differs from CPython (the mutant goes RED).
"""
from __future__ import annotations

import argparse
import ast
import concurrent.futures
import json
import os
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from gen_matchargs1 import run_cpython, run_pyths  # noqa: E402  (the shipped-path runners of round 1)

ROOT = pathlib.Path(__file__).resolve().parents[2]
CORPUS = ROOT / "tests" / "differential" / "corpus.d" / "matchargs1_r2.json"

SPELLINGS = ["bool", "bytearray", "bytes", "dict", "float", "frozenset", "int", "list", "set", "str", "tuple",
             "ValueError"]
# a value of each spelling's built-in (the "instance of the built-in the spelling names" subject)
SAMPLE = {"bool": "True", "bytearray": "bytearray(b'ab')", "bytes": "b'ab'", "dict": "{'a': 1}", "float": "1.5",
          "frozenset": "frozenset({1})", "int": "7", "list": "[1, 2]", "set": "{1}", "str": "'ab'",
          "tuple": "(1, 2)", "ValueError": "ValueError('v')"}
# (made once, as `_SAMPLE`, in the prelude: the program rebinds the spelling after it)
OTHER = {"bool": "str", "bytearray": "int", "bytes": "int", "dict": "list", "float": "int", "frozenset": "int",
         "int": "str", "list": "tuple", "set": "list", "str": "int", "tuple": "list", "ValueError": "KeyError"}
BINDINGS = ["unbound", "param", "local", "local_class", "module_class", "module_assign", "module_top", "import_as",
            "global", "loop", "enclosing"]
VALUES = ["same", "other", "user", "dataclass", "nonclass"]
SHAPES = {
    "none": "X()",
    "pos": "X(v)",
    "kw": "X(a=v)",
    "seq": "[X(v)]",
    "map": "{'k': X(v)}",
    "or": "X(v) | {'or': v}",
}

PRELUDE = '''from dataclasses import dataclass
from collections import OrderedDict
from fractions import Fraction
_B_SAME = {same}
_SAMPLE = {sample}
_SET, _FSET, _STR = set, frozenset, str
_B_OTHER = {other}
class P:
    __match_args__ = ('a',)
    def __init__(self, a):
        self.a = a
@dataclass
class DC:
    a: int
def show(v):
    if isinstance(v, P):
        return 'P(' + show(v.a) + ')'
    if isinstance(v, DC):
        return 'DC(' + show(v.a) + ')'
    if isinstance(v, (_SET, _FSET)):
        return type(v).__name__ + str(sorted(v))
    if isinstance(v, BaseException):
        return type(v).__name__ + repr(v.args)
    return repr(v)
out = []
'''

# the value a binding holds, as an expression (prelude names; `X` is never read before it is bound)
VALUE_EXPR = {"same": "_B_SAME", "other": "_B_OTHER", "user": "P", "dataclass": "DC", "nonclass": "42"}


def subjects(spelling: str, value: str) -> list[tuple[str, str]]:
    bound = {"same": "_SAMPLE", "other": {"str": "'s'", "int": "3", "list": "[3]", "tuple": "(3,)",
                                                   "KeyError": "KeyError('k')"}[OTHER[spelling]],
             "user": "P(1)", "dataclass": "DC(2)", "nonclass": "5"}[value]
    return [("bound", bound), ("spelled", "_SAMPLE"), ("neither", "None")]


def match_fn(name: str, shape: str, indent: str) -> str:
    """`def NAME(s)` matching SHAPE (the class spelled `X`, substituted later) and returning a str."""
    pat = SHAPES[shape]
    subj = {"seq": "[s]", "map": "{'k': s}"}.get(shape, "s")
    return (f"{indent}def {name}(s):\n"
            f"{indent}    match {subj}:\n"
            f"{indent}        case {pat}:\n"
            f"{indent}            return 'case ' + ({'show(v)' if shape != 'none' else repr('')})\n"
            f"{indent}        case _:\n"
            f"{indent}            return 'no'\n")


def cells(prefix: str, spelling: str, value: str) -> list[tuple[str, str, str]]:
    """(row id, shape, subject expression) for every cell of one program."""
    return [(f"{prefix}__{shape}__{sk}", shape, sv) for shape in SHAPES for sk, sv in subjects(spelling, value)]


def call_lines(fn_of_shape, rows, indent="") -> str:
    s = ""
    for rid, shape, sv in rows:
        s += (f"{indent}try:\n{indent}    r = {fn_of_shape(shape)}({sv})\n"
              f"{indent}except Exception as e:\n{indent}    r = 'exc ' + type(e).__name__ + ': ' + _STR(e)\n"
              f"{indent}out.append({rid!r} + ' ' + r)\n")
    return s


def program(spelling: str, binding: str, value: str) -> tuple[str, list[str]]:
    prefix = f"ma2_{spelling}__{binding}__{value}"
    rows = cells(prefix, spelling, value)
    src = PRELUDE.format(same=spelling, other=OTHER[spelling], sample=SAMPLE[spelling])
    ve = VALUE_EXPR[value]
    fns = "".join(match_fn(f"m_{sh}", sh, "    ") for sh in SHAPES)
    if binding == "unbound":
        src += "".join(match_fn(f"m_{sh}", sh, "") for sh in SHAPES)
        src += call_lines(lambda sh: f"m_{sh}", rows)
    elif binding == "param":
        src += "def make(X):\n" + fns + "    return {" + ", ".join(f"{sh!r}: m_{sh}" for sh in SHAPES) + "}\n"
        src += f"F = make({ve})\n" + call_lines(lambda sh: f"F[{sh!r}]", rows)
    elif binding == "local":
        src += f"def make():\n    X = {ve}\n" + fns
        src += "    return {" + ", ".join(f"{sh!r}: m_{sh}" for sh in SHAPES) + "}\n"
        src += "F = make()\n" + call_lines(lambda sh: f"F[{sh!r}]", rows)
    elif binding == "local_class":
        # the binding is a class statement: of that name, holding a user class (`value` ignored)
        src += "def make():\n    class X:\n        __match_args__ = ('a',)\n        def __init__(self, a):\n" \
               "            self.a = a\n" + fns
        src += "    return X, {" + ", ".join(f"{sh!r}: m_{sh}" for sh in SHAPES) + "}\n"
        rows = [(rid, sh, "XC(1)" if rid.endswith("__bound") else sv) for rid, sh, sv in rows]
        src += "XC, F = make()\n" + call_lines(lambda sh: f"F[{sh!r}]", rows)
    elif binding == "module_class":
        src += "class X:\n    __match_args__ = ('a',)\n    def __init__(self, a):\n        self.a = a\n"
        src += "".join(match_fn(f"m_{sh}", sh, "") for sh in SHAPES)
        rows = [(rid, sh, "X(1)" if rid.endswith("__bound") else sv) for rid, sh, sv in rows]
        src += call_lines(lambda sh: f"m_{sh}", rows)
    elif binding == "module_assign":
        src += f"X = {ve}\n" + "".join(match_fn(f"m_{sh}", sh, "") for sh in SHAPES)
        src += call_lines(lambda sh: f"m_{sh}", rows)
    elif binding == "module_top":
        # the match statement itself at module level
        src += f"X = {ve}\n"
        for rid, shape, sv in rows:
            pat = SHAPES[shape]
            subj = {"seq": f"[{sv}]", "map": f"{{'k': {sv}}}"}.get(shape, sv)
            res = "'case ' + show(v)" if shape != "none" else "'case '"
            src += (f"try:\n    match {subj}:\n        case {pat}:\n            r = {res}\n"
                    f"        case _:\n            r = 'no'\n"
                    f"except Exception as e:\n    r = 'exc ' + type(e).__name__ + ': ' + _STR(e)\n"
                    f"out.append({rid!r} + ' ' + r)\n")
    elif binding == "import_as":
        mod = {"user": "from collections import OrderedDict as X\n", "dataclass": "from fractions import Fraction as X\n",
               "nonclass": "from math import pi as X\n"}[value]
        src += mod + "".join(match_fn(f"m_{sh}", sh, "") for sh in SHAPES)
        if value == "user":
            rows = [(rid, sh, "OrderedDict(a=1)" if rid.endswith("__bound") else sv) for rid, sh, sv in rows]
        elif value == "dataclass":
            rows = [(rid, sh, "Fraction(1, 2)" if rid.endswith("__bound") else sv) for rid, sh, sv in rows]
        src += call_lines(lambda sh: f"m_{sh}", rows)
    elif binding == "global":
        src += f"def setup():\n    global X\n    X = {ve}\nsetup()\n"
        src += "".join(match_fn(f"m_{sh}", sh, "") for sh in SHAPES)
        src += call_lines(lambda sh: f"m_{sh}", rows)
    elif binding == "loop":
        src += "def make():\n    F = {}\n" + f"    for X in [{ve}]:\n" + "".join(
            match_fn(f"m_{sh}", sh, "        ") for sh in SHAPES)
        src += "        F = {" + ", ".join(f"{sh!r}: m_{sh}" for sh in SHAPES) + "}\n    return F\n"
        src += "F = make()\n" + call_lines(lambda sh: f"F[{sh!r}]", rows)
    elif binding == "enclosing":
        src += f"def outer():\n    X = {ve}\n    def make():\n" + "".join(
            match_fn(f"m_{sh}", sh, "        ") for sh in SHAPES)
        src += "        return {" + ", ".join(f"{sh!r}: m_{sh}" for sh in SHAPES) + "}\n    return make()\n"
        src += "F = outer()\n" + call_lines(lambda sh: f"F[{sh!r}]", rows)
    src = src.replace("case X(", f"case {spelling}(").replace("[X(", f"[{spelling}(").replace(
        "{'k': X(", f"{{'k': {spelling}(")
    src = src.replace("def make(X)", f"def make({spelling})").replace("    X = ", f"    {spelling} = ")
    src = src.replace("\nX = ", f"\n{spelling} = ").replace("    global X\n", f"    global {spelling}\n")
    src = src.replace("for X in", f"for {spelling} in").replace("class X:", f"class {spelling}:")
    src = src.replace(" as X\n", f" as {spelling}\n").replace("X(1)", f"{spelling}(1)").replace(
        "return X, {", f"return {spelling}, {{")
    return src, [rid for rid, _, _ in rows]


METH_PRELUDE = '''_STR = str
class B:
    def inh(self):
        return 'inh'
class C(B):
    __match_args__ = ('m', 'cm', 'sm', 'inh', 'p', 'v')
    def __init__(self):
        self.v = 1
    def m(self, k=1):
        return 42 + k + self.v
    @classmethod
    def cm(cls):
        return cls.__name__
    @staticmethod
    def sm():
        return 's'
    @property
    def p(self):
        return 'prop'
out = []
'''
METH_OBS = {
    "call": "a() if callable(a) else a",
    "eq_getattr": "a == getattr(c, NAME)",
    "name": "getattr(a, '__name__', None)",
    "same_type": "type(a) is type(getattr(c, NAME))",
    "rebound_self": "(setattr(c, 'v', 10), a() if callable(a) else a)[1]",
}


def meth_programs() -> list[tuple[str, str, list[str]]]:
    out = []
    names = ["m", "cm", "sm", "inh", "p", "v"]
    for form in ("pos", "kw"):
        for i, n in enumerate(names):
            pid = f"ma2_meth__{form}__{n}"
            src = METH_PRELUDE
            ids = []
            for ob, expr in METH_OBS.items():
                rid = f"{pid}__{ob}"
                ids.append(rid)
                pat = ", ".join(["_"] * i + ["a"]) if form == "pos" else f"{n}=a"
                src += (f"c = C()\ntry:\n    match c:\n        case C({pat}):\n"
                        f"            r = repr({expr.replace('NAME', repr(n))})\n"
                        f"        case _:\n            r = 'no'\n"
                        f"except Exception as e:\n    r = 'exc ' + type(e).__name__ + ': ' + _STR(e)\n"
                        f"out.append({rid!r} + ' ' + r)\n")
            out.append((pid, src, ids))
    return out


def programs() -> list[tuple[str, str, list[str]]]:
    out = []
    for sp in SPELLINGS:
        for b in BINDINGS:
            vals = ["same"] if b in ("unbound", "local_class", "module_class") else VALUES
            if b == "import_as":  # (a stdlib class, a stdlib class with fields, a non-class: `builtins` is refused)
                vals = ["user", "dataclass", "nonclass"]
            for v in vals:
                src, ids = program(sp, b, v)
                out.append((f"ma2_{sp}__{b}__{v}", src, ids))
    return out + meth_programs()


def lines(res: dict, ids: list[str]) -> dict[str, str]:
    """Each row's line: `ok <text>` from the program's `out`, else the program's failure (every row of it)."""
    if res["kind"] == "ok":
        try:
            vals = ast.literal_eval(res["stdout"].strip().splitlines()[-1])
            got = {v.split(" ", 1)[0]: v.split(" ", 1)[1] for v in vals}
            return {i: "ok " + got[i] if i in got else "missing" for i in ids}
        except (ValueError, SyntaxError, IndexError):
            pass
    tag = res["kind"] + " " + json.dumps(res)[:200]
    return {i: tag for i in ids}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", default=os.environ.get("PYTHS_BIN", str(ROOT / "target" / "release" / "pyths")))
    ap.add_argument("--pyths-tree", default=str(ROOT), help="the checkout whose runtime/ compiled rows import")
    ap.add_argument("--base")
    ap.add_argument("--base-tree")
    ap.add_argument("--oracle", default=os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14"))
    ap.add_argument("--record")
    ap.add_argument("--only")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--control")
    a = ap.parse_args()
    v = subprocess.run([a.oracle, "-c", "import sys; print(sys.version.split()[0])"], capture_output=True, text=True)
    if v.stdout.strip() != "3.14.7":
        print(f"oracle is CPython {v.stdout.strip()!r}, not 3.14.7", file=sys.stderr)
        return 2
    progs = [p for p in programs() if not a.only or a.only in p[0]]

    def judge(p):
        pid, src, ids = p
        o = lines(run_cpython(a.oracle, src), ids)
        h = lines(run_pyths(a.pyths, src), ids)
        hc = lines(run_pyths(a.pyths, src, a.pyths_tree), ids)
        recs = []
        for i in ids:
            r = {"id": i, "oracle": o[i], "head": h[i], "verdict": "EQUAL" if o[i] == h[i] == hc[i] else "DIFFERENT"}
            if hc[i] != h[i]:
                r["head_compiled"] = hc[i]
            recs.append(r)
        if a.base:
            b = lines(run_pyths(a.base, src), ids)
            bc = lines(run_pyths(a.base, src, a.base_tree), ids) if a.base_tree else b
            for r in recs:
                r["base"] = b[r["id"]]
                r["base_verdict"] = "EQUAL" if o[r["id"]] == b[r["id"]] == bc[r["id"]] else "DIFFERENT"
        return recs, (pid, src, all(r["verdict"] == "EQUAL" for r in recs) and o[ids[0]].startswith("ok "))

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(judge, progs))
    records = [r for recs, _ in results for r in recs]
    tag = f"[matchargs1 r2{' control ' + a.control if a.control else ''}]"
    eq = sum(r["verdict"] == "EQUAL" for r in records)
    bad = [r for r in records if r["verdict"] != "EQUAL"]
    print(f"{tag} programs {len(results)}, rows {len(records)}: EQUAL {eq}, DIFFERENT {len(bad)}")
    changed = []
    if a.base:
        beq = sum(r["base_verdict"] == "EQUAL" for r in records)
        changed = [r for r in records if r["base_verdict"] == "EQUAL" and r["verdict"] != "EQUAL"]
        same = sum(r["head"] == r["base"] for r in records)
        fixed = sum(r["base_verdict"] != "EQUAL" and r["verdict"] == "EQUAL" for r in records)
        print(f"{tag} base EQUAL {beq}; head as base {same}; fixed {fixed}; rows right on base changed {len(changed)}")
    for r in bad:
        print(f"{tag} DIFFERENT {r['id']}" + ("" if a.control else f": oracle={r['oracle'][:160]!r} "
                                              f"head={r['head'][:160]!r}"
                                              + (f" base={r['base'][:120]!r}" if a.base else "")))
    for r in changed:
        print(f"{tag} CHANGED {r['id']}")
    if a.control:
        print(f"{tag} {'RED' if bad else 'GREEN (vacuous control)'} ({len(bad)} rows differ)")
        return 0 if bad else 1
    if a.record:
        pathlib.Path(a.record).write_text(json.dumps(records, indent=1) + "\n", encoding="utf-8")
    if not a.no_write and not a.only:
        corpus = [{"id": pid, "_setup": src, "expr": "out"} for _, (pid, src, ok) in results if ok]
        CORPUS.write_text(json.dumps(corpus, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{tag} wrote {len(corpus)} runnable programs to {CORPUS.relative_to(ROOT)}")
    return 1 if changed or (bad and not a.base) else 0


if __name__ == "__main__":
    sys.exit(main())
