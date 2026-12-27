"""Generate and judge the rows of a class pattern's POSITIONAL sub-patterns (`case Point(a, b):` through
`__match_args__`).

Axes (every combination is one program; each program calls its function on every subject of its kind):
  class kind   a plain class with `__match_args__`, without it, with an order differing from `__init__`, an
               inherited `__match_args__`, one overridden in a subclass, `@dataclass` (plain, `kw_only=True`,
               `field(kw_only=True)`, `field(init=False)`, `match_args=False`, a body that sets it), a named
               tuple and a subclass overriding it, a user exception class, properties (read-counted), a class
               attribute, a bad `__match_args__` (a list, a non-str element, a tuple subclass, a str subclass);
  pattern      0, 1, 2 positional sub-patterns; too many; mixed with a keyword (distinct and the same
               attribute); a nested class pattern; or-patterns (inside and across classes); a capture, a literal,
               a wildcard, `as`, a guard;
  subject      an instance, a subclass instance, an instance of another class, an instance missing an
               attribute, `None`; for properties one that raises AttributeError and one that raises ValueError.
The built-in types (bool, bytearray, bytes, dict, float, frozenset, int, list, set, str, tuple): 0, 1, 2
positional sub-patterns and a keyword, against an instance, a subclass instance and a non-instance of another
kind, plus a subclass with its own `__match_args__` and a class held in a name.
Observables: the branch taken, every binding, the exception type and message (each call is wrapped), the log of
attribute reads (properties), and the compile-time errors.

(The instance test is not this generator's subject: a subject of ANOTHER builtin kind that the isinstance
authority confuses -- a frozenset against `set`, a whole float against `int` -- is not on the subject axis.)

A row is EQUAL (head prints CPython's output, or both refuse at compile time with CPython's text on CPython's
line) or REFUSED (PythScribe refuses with a `match-form:` key on the line of the `case`); anything else is a
failure. Every row is run through the shipped path (`pyths run`) on head and, with --base, on the base binary.

Writes:
  tests/differential/corpus.d/matchargs1.json   the runnable rows (run.mjs drives them on every run)
  --record FILE                                  per-row records (oracle, head, base, verdict)

Usage (repo root):  python3.14 tests/differential/gen_matchargs1.py --pyths BIN [--base BIN] [--record FILE]
Exit status 1 when any row is neither EQUAL nor REFUSED (or with --base, when a row right on base changed).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
CORPUS = ROOT / "tests" / "differential" / "corpus.d" / "matchargs1.json"

PRELUDE = (
    "from dataclasses import dataclass, field\n"
    "from collections import namedtuple\n"
    "log = []\n"
    "@dataclass\n"
    "class Inner:\n"
    "    x: object\n"
    "class Other:\n"
    "    __match_args__ = ('a', 'b')\n"
    "    def __init__(self, a, b):\n"
    "        self.a = a\n"
    "        self.b = b\n"
)

PLAIN_INIT = "    def __init__(self, a, b):\n        self.a = a\n        self.b = b\n"

# kind -> (definition of C and D(C), how to build an instance from (a, b), the subjects missing an attribute)
KINDS = {
    "plain_ma": ("class C:\n    __match_args__ = ('a', 'b')\n" + PLAIN_INIT, "C({}, {})", True),
    "plain_no_ma": ("class C:\n" + PLAIN_INIT, "C({}, {})", True),
    "order_differs": ("class C:\n    __match_args__ = ('b', 'a')\n" + PLAIN_INIT, "C({}, {})", True),
    "inherited": ("class B0:\n    __match_args__ = ('b', 'a')\nclass C(B0):\n" + PLAIN_INIT, "C({}, {})", True),
    "overridden": ("class B0:\n    __match_args__ = ('a', 'b')\n" + PLAIN_INIT
                   + "class C(B0):\n    __match_args__ = ('b',)\n", "C({}, {})", True),
    "one_name": ("class C:\n    __match_args__ = ('a',)\n" + PLAIN_INIT, "C({}, {})", True),
    "dataclass": ("@dataclass\nclass C:\n    a: object\n    b: object = 0\n", "C({}, {})", True),
    "dataclass_kw_only": ("@dataclass(kw_only=True)\nclass C:\n    a: object\n    b: object = 0\n",
                          "C(a={}, b={})", True),
    "dataclass_field_kw_only": ("@dataclass\nclass C:\n    b: object = field(kw_only=True, default=0)\n"
                                "    a: object = 0\n", "C({}, b={})", True),
    # (not deletable: CPython keeps an init=False default on the class only; see "Found, not fixed")
    "dataclass_init_false": ("@dataclass\nclass C:\n    a: object\n    b: object = field(init=False, default=2)\n",
                             "C({})", False),
    "dataclass_no_match_args": ("@dataclass(match_args=False)\nclass C:\n    a: object\n    b: object = 0\n",
                                "C({}, {})", True),
    "dataclass_own_ma": ("@dataclass\nclass C:\n    __match_args__ = ('b', 'a')\n    a: object\n    b: object = 0\n",
                         "C({}, {})", True),
    "dataclass_inherited": ("@dataclass\nclass B0:\n    a: object\n@dataclass\nclass C(B0):\n    b: object = 0\n",
                            "C({}, {})", True),
    "namedtuple": ("C = namedtuple('C', 'a b')\n", "C({}, {})", False),
    "namedtuple_sub": ("class C(namedtuple('NT', 'a b')):\n    __match_args__ = ('b', 'a')\n", "C({}, {})", False),
    "exception": ("class C(Exception):\n    __match_args__ = ('a', 'b')\n    def __init__(self, a, b):\n"
                  "        super().__init__(a)\n        self.a = a\n        self.b = b\n", "C({}, {})", True),
    "property": ("class C:\n    __match_args__ = ('a', 'b')\n    def __init__(self, a, b):\n"
                 "        self._a = a\n        self._b = b\n    @property\n    def a(self):\n"
                 "        log.append('a')\n        if self._a == 'attr':\n            raise AttributeError('no a')\n"
                 "        if self._a == 'value':\n            raise ValueError('bad a')\n        return self._a\n"
                 "    @property\n    def b(self):\n        log.append('b')\n        return self._b\n",
                 "C({}, {})", False),
    "class_attr": ("class C:\n    __match_args__ = ('a', 'b')\n    b = 'cls-b'\n"
                   "    def __init__(self, a, b):\n        self.a = a\n", "C({}, {})", False),
    "ma_list": ("class C:\n    __match_args__ = ['a', 'b']\n" + PLAIN_INIT, "C({}, {})", False),
    "ma_non_str": ("class C:\n    __match_args__ = ('a', 1)\n" + PLAIN_INIT, "C({}, {})", False),
    "ma_tuple_sub": ("class T(tuple):\n    pass\nclass C:\n    __match_args__ = T(('a', 'b'))\n" + PLAIN_INIT,
                     "C({}, {})", False),
    "ma_str_sub": ("class S(str):\n    pass\nclass C:\n    __match_args__ = ('a', S('b'))\n" + PLAIN_INIT,
                   "C({}, {})", False),
    "ma_repeat": ("class C:\n    __match_args__ = ('a', 'a')\n" + PLAIN_INIT, "C({}, {})", False),
}

# pattern id -> (pattern text with `C`, the tuple of bindings it returns)
PATTERNS = {
    "zero": ("C()", "'zero'"),
    "one_capture": ("C(x)", "x"),
    "two_capture": ("C(x, y)", "(x, y)"),
    "too_many": ("C(x, y, z)", "(x, y, z)"),
    "literal": ("C(1, y)", "y"),
    "wildcard": ("C(_, y)", "y"),
    "mixed_distinct": ("C(x, b=y)", "(x, y)"),
    "mixed_same": ("C(x, a=y)", "(x, y)"),
    "nested": ("C(Inner(v), y)", "(v, y)"),
    "or_inside": ("C(1 | 2, y)", "y"),
    "or_across": ("C(x, _) | Other(_, x)", "x"),
    "as": ("C(x, y) as w", "(x, y, type(w).__name__)"),
    "guard": ("C(x, y) if x != 9", "(x, y)"),
}


def kind_program(kind: str, pat: str) -> str:
    cdef, ctor, deletable = KINDS[kind]
    text, ret = PATTERNS[pat]
    two = ctor.count("{}") == 2
    mk = (lambda a, b: ctor.format(a, b)) if two else (lambda a, b: ctor.format(a))
    nested_a = "Inner(7)" if pat == "nested" else "1"
    src = PRELUDE + cdef
    if kind.startswith("namedtuple"):
        src += "class D(C):\n    pass\n"
    elif kind.startswith("dataclass"):
        src += "@dataclass\nclass D(C):\n    pass\n"
    else:
        src += "class D(C):\n    pass\n"
    src += "def f(s):\n    match s:\n"
    src += f"        case {text}:\n            return ('hit', {ret})\n"
    src += "        case _:\n            return 'miss'\n"
    subjects = [mk(nested_a, "2"), "D(" + mk(nested_a, "2")[2:], f"Other({nested_a}, 2)", "None", mk("2", "1")]
    if kind == "property":
        subjects += [mk("'attr'", "2"), mk("'value'", "2")]
    src += "out = []\n"
    if deletable:
        src += f"m = {mk(nested_a, '2')}\ndel m.b\n"
        subjects.append("m")
    for s in subjects:
        src += (f"try:\n    out.append(f({s}))\nexcept Exception as e:\n"
                f"    out.append((type(e).__name__, str(e)))\n")
    src += "out.append(log)\n"
    return src


BUILTINS = {
    # name -> (an instance, a subclass definition + instance, a non-instance of another kind)
    "bool": ("True", "", "1"),
    "bytearray": ("bytearray(b'q')", "class Sub(bytearray):\n    pass\n|Sub(b'q')", "b'q'"),
    "bytes": ("b'x'", "class Sub(bytes):\n    pass\n|Sub(b'x')", "'x'"),
    "dict": ("{1: 2}", "class Sub(dict):\n    pass\n|Sub({1: 2})", "[1, 2]"),
    "float": ("2.5", "class Sub(float):\n    pass\n|Sub(2.5)", "'2.5'"),
    "frozenset": ("frozenset({4})", "class Sub(frozenset):\n    pass\n|Sub({4})", "(4,)"),
    "int": ("5", "class Sub(int):\n    pass\n|Sub(5)", "'5'"),
    "list": ("[1, 2]", "class Sub(list):\n    pass\n|Sub([1, 2])", "(1, 2)"),
    "set": ("{3}", "class Sub(set):\n    pass\n|Sub({3})", "[3]"),
    "str": ("'ab'", "class Sub(str):\n    pass\n|Sub('ab')", "b'ab'"),
    "tuple": ("(1,)", "class Sub(tuple):\n    pass\n|Sub((1,))", "[1]"),
}
BUILTIN_PATTERNS = {
    "zero": ("T()", "'zero'"),
    "one": ("T(v)", "v"),
    "two": ("T(v, w)", "(v, w)"),
    "one_literal_guard": ("T(v) if v", "v"),
    "or": ("T(v) | Other(v, _)", "v"),
    "mixed": ("T(v, real=r)", "(v, r)"),
}


def builtin_program(name: str, pat: str) -> str:
    inst, sub, other = BUILTINS[name]
    text, ret = BUILTIN_PATTERNS[pat]
    text = text.replace("T(", f"{name}(")
    src = PRELUDE
    subjects = [inst, other, "None", "Other(1, 2)"]
    if sub:
        sdef, sinst = sub.split("|")
        src += sdef
        subjects.insert(1, sinst)
    src += "def f(s):\n    match s:\n"
    src += f"        case {text}:\n            return ('hit', {ret})\n"
    src += "        case _:\n            return 'miss'\nout = []\n"
    for s in subjects:
        src += (f"try:\n    out.append(f({s}))\nexcept Exception as e:\n"
                f"    out.append((type(e).__name__, str(e)))\n")
    return src


def extra_rows() -> list[tuple[str, str]]:
    rows = []

    def add(rid: str, body: str) -> None:
        rows.append((rid, PRELUDE + body))

    call = ("out = []\nfor s in SUBJ:\n    try:\n        out.append(f(s))\n    except Exception as e:\n"
            "        out.append((type(e).__name__, str(e)))\nout.append(log)\n")
    # the issue program
    add("ma1_issue", "class Point:\n    __match_args__ = ('y', 'x')\n    def __init__(self, x, y):\n"
        "        self.x = x\n        self.y = y\nclass Bare:\n    def __init__(self):\n        self.v = 1\n"
        "out = []\nmatch Point(1, 2):\n    case Point(a, b):\n        out.append((a, b))\n"
        "try:\n    match Bare():\n        case Bare(q):\n            out.append(('matched', q))\n"
        "except TypeError as e:\n    out.append(('TypeError', str(e)))\n")
    # a builtin exception class has no __match_args__
    add("ma1_builtin_exception", "def f(s):\n    match s:\n        case ValueError(a):\n            return a\n"
        "        case KeyError():\n            return 'key'\n        case _:\n            return 'miss'\n"
        "SUBJ = [KeyError('k'), ValueError('v'), 3]\n" + call)
    # a builtin subclass with its own __match_args__ (no match-self), and a class held in a name
    add("ma1_builtin_sub_own_ma", "class MI(int):\n    __match_args__ = ('real', 'imag')\n"
        "def f(s):\n    match s:\n        case MI(r, i):\n            return (r, i)\n        case int(v):\n"
        "            return ('int', v)\n        case _:\n            return 'miss'\nSUBJ = [MI(5), 6, 'x']\n" + call)
    add("ma1_class_in_name", "def f(s, K):\n    match s:\n        case K(x):\n            return ('hit', x)\n"
        "        case _:\n            return 'miss'\nout = []\n"
        "for s, K in [(5, int), ('ab', str), (Other(1, 2), Other), (Inner(3), Inner), (Other(1, 2), Inner)]:\n"
        "    try:\n        out.append(f(s, K))\n    except Exception as e:\n"
        "        out.append((type(e).__name__, str(e)))\n")
    # read counts: every attribute once per tried case, __match_args__ order, positional before keyword
    pdef = ("class P:\n    __match_args__ = ('y', 'x')\n    @property\n    def x(self):\n        log.append('x')\n"
            "        return 1\n    @property\n    def y(self):\n        log.append('y')\n        return 2\n"
            "    @property\n    def z(self):\n        log.append('z')\n        return 3\n")
    add("ma1_reads_order", pdef + "def f(s):\n    match s:\n        case P(5, x):\n            return 'no'\n"
        "        case P(a, b, z=c):\n            return (a, b, c)\nSUBJ = [P()]\n" + call)
    add("ma1_reads_or", pdef + "def f(s):\n    match s:\n        case P(9, b) | P(_, b):\n            return b\n"
        "SUBJ = [P()]\n" + call)
    add("ma1_reads_or_kw", pdef + "def f(s):\n    match s:\n        case P(x=9, z=b) | P(z=b):\n            return b\n"
        "SUBJ = [P()]\n" + call)
    add("ma1_reads_nested_or", pdef + "def f(s):\n    match s:\n        case [P(9, a) | P(a)] | [_, P(a)]:\n"
        "            return a\nSUBJ = [[P()], [0, P()]]\n" + call)
    add("ma1_reads_guard_fail", pdef + "def f(s):\n    match s:\n        case P(a) if a > 5:\n            return 'big'\n"
        "        case P(a, b):\n            return (a, b)\nSUBJ = [P()]\n" + call)
    # a missing attribute stops the lookups (later names are not read, a bad later element is not checked)
    add("ma1_missing_stops", "class M:\n    __match_args__ = ('a', 1)\n"
        "def f(s):\n    match s:\n        case M(x, y):\n            return (x, y)\n        case _:\n"
        "            return 'miss'\nSUBJ = [M()]\n" + call)
    # mutation over time: __match_args__ changed BEFORE, DURING (from a getter) and AFTER a match
    mdef = ("class W:\n    __match_args__ = ('a', 'b')\n    def __init__(self):\n        self.b = 2\n"
            "    @property\n    def a(self):\n        log.append('a')\n        W.__match_args__ = ('b',)\n"
            "        return 1\ndef f(s):\n    match s:\n        case W(x, y):\n            return (x, y)\n"
            "        case W(x):\n            return ('one', x)\n")
    add("ma1_mutate_during", mdef + "SUBJ = [W(), W()]\n" + call)
    add("ma1_mutate_before_after", "class V:\n    def __init__(self):\n        self.a = 1\n        self.b = 2\n"
        "def f(s):\n    match s:\n        case V(x, y):\n            return (x, y)\n        case V(x):\n"
        "            return ('one', x)\n        case _:\n            return 'miss'\nout = []\n"
        "for ma in [('a', 'b'), ('b',), None, ('b', 'a'), 'ab']:\n    if ma is None:\n        del V.__match_args__\n"
        "    else:\n        V.__match_args__ = ma\n    try:\n        out.append(f(V()))\n    except Exception as e:\n"
        "        out.append((type(e).__name__, str(e)))\n")
    add("ma1_instance_mutated_during", "class U:\n    __match_args__ = ('a', 'b')\n    def __init__(self):\n"
        "        self._a = 1\n        self.b = 2\n    @property\n    def a(self):\n        del self.b\n"
        "        return self._a\ndef f(s):\n    match s:\n        case U(x, y):\n            return (x, y)\n"
        "        case U(x):\n            return ('one', x)\nSUBJ = [U()]\n" + call)
    # a guard and a later case see the bindings; nested positional class patterns
    add("ma1_nested_deep", "@dataclass\nclass Node:\n    left: object\n    right: object\n"
        "def f(s):\n    match s:\n        case Node(Node(a, _), Node(_, b)):\n            return (a, b)\n"
        "        case Node(Inner(x), r) if r:\n            return ('inner', x, r)\n        case Node(l, None):\n"
        "            return ('leaf', l)\n        case _:\n            return 'miss'\n"
        "SUBJ = [Node(Node(1, 2), Node(3, 4)), Node(Inner(5), 6), Node(7, None), Node(Inner(5), 0), 8]\n" + call)
    # a builtin type object that is not callable (`type(iter([]))`), the TypeError class, a runtime class with a
    # registered tp_name, attribute names starting with an underscore
    add("ma1_type_object_value", "T = type(iter([]))\ndef f(s):\n    match s:\n        case T(x):\n            return x\n"
        "        case _:\n            return 'miss'\nSUBJ = [iter([1]), 3]\n" + call)
    add("ma1_typeerror_class", "def f(s):\n    match s:\n        case TypeError(x):\n            return x\n"
        "        case _:\n            return 'miss'\nSUBJ = [TypeError('t'), 3]\n" + call)
    add("ma1_decimal_class", "from decimal import Decimal\ndef f(s):\n    match s:\n        case Decimal(x):\n"
        "            return x\n        case _:\n            return 'miss'\nSUBJ = [Decimal('1.5'), 3]\n" + call)
    add("ma1_underscore_names", "class Q:\n    __match_args__ = ('_a', '__b')\n    def __init__(self):\n"
        "        self._a = 1\n        self.__b = 2\ndef f(s):\n    match s:\n        case Q(x, y):\n"
        "            return (x, y)\n        case Q(x):\n            return ('one', x)\nSUBJ = [Q()]\n" + call)
    # a keyword name starting with an underscore next to a positional one; a property added to a class that
    # already has matched instances (the type's descriptors change between two matches)
    add("ma1_underscore_kw_mixed", "class Q:\n    __match_args__ = ('a',)\n    def __init__(self):\n"
        "        self.a = 1\n        self._b = 2\ndef f(s):\n    match s:\n        case Q(x, _b=y):\n"
        "            return (x, y)\nSUBJ = [Q(), Q()]\n" + call)
    add("ma1_descriptor_added_later", "class Q:\n    __match_args__ = ('a', 'b')\n    def __init__(self):\n"
        "        self.a = 1\n        self.b = 2\ndef f(s):\n    match s:\n        case Q(x, y):\n"
        "            return (x, y)\nq = Q()\nfirst = [f(q), f(q)]\nQ.c = property(lambda self: 3)\n"
        "SUBJ = [q, Q()]\n" + call.replace("out = ", "out = first + ", 1) if "out = " in call else call)
    # a data descriptor of a `__match_args__` name added to the class after instances already hold that name as
    # an own attribute (CPython's lookup finds the descriptor first: `type_getattro`/`_PyObject_GenericGetAttr`)
    add("ma1_descriptor_shadows_own", "class Q:\n    __match_args__ = ('a', 'b')\n    def __init__(self):\n"
        "        self.a = 1\n        self.b = 2\ndef f(s):\n    match s:\n        case Q(x, y):\n"
        "            return (x, y)\nq = Q()\nfirst = [f(q), f(q)]\nQ.a = property(lambda self: 30)\nfirst += [f(q), f(q)]\n"
        "SUBJ = [q]\n" + call.replace("out = ", "out = first + ", 1) if "out = " in call else call)
    # a positional class pattern at module level and in a loop (the slot array per match)
    add("ma1_module_level_loop", "@dataclass\nclass Pt:\n    x: object\n    y: object\nout = []\n"
        "for p in [Pt(1, 2), Pt(0, 5), (1, 2)]:\n    match p:\n        case Pt(0, y):\n            out.append(('y', y))\n"
        "        case Pt(x, y):\n            out.append((x, y))\n        case _:\n            out.append('other')\n")
    return rows


ANSI = re.compile(r"\x1b\[[0-9;]*m")


def run_cpython(py: str, src: str) -> dict:
    full = src + "print(repr(out))\n"
    try:
        compile(full, "<row>", "exec")
    except SyntaxError as e:
        return {"kind": "compile_error", "message": e.msg, "line": e.lineno}
    r = subprocess.run([py, "-c", full], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        return {"kind": "crash", "stderr": r.stderr[-400:]}
    return {"kind": "ok", "stdout": r.stdout}


def run_pyths(binary: str, src: str, tree: str | None = None) -> dict:
    """`pyths run` (tree None), or `pyths compile` + node with TREE's `runtime/` as the `pyths-runtime` package."""
    with tempfile.TemporaryDirectory() as d:
        p = pathlib.Path(d) / "row.ps"
        p.write_text(src + "print(repr(out))\n", encoding="utf-8")
        env = dict(os.environ, NO_COLOR="1")
        if tree is None:
            r = subprocess.run([binary, "run", str(p)], capture_output=True, text=True, timeout=300, env=env, cwd=d)
        else:
            (pathlib.Path(d) / "node_modules").mkdir()
            (pathlib.Path(d) / "node_modules" / "pyths-runtime").symlink_to(pathlib.Path(tree).resolve() / "runtime")
            r = subprocess.run([binary, "compile", str(p), "-o", str(pathlib.Path(d) / "row.mjs")],
                               capture_output=True, text=True, timeout=300, env=env, cwd=d)
            if r.returncode == 0:
                r = subprocess.run(["node", "row.mjs"], capture_output=True, text=True, timeout=300, env=env, cwd=d)
    out, err = r.stdout, ANSI.sub("", r.stderr)
    if r.returncode == 0:
        return {"kind": "ok", "stdout": out}
    m = re.search(r"Error: (?:Error: )?(.*)\n\s*╭─\[[^\]]*:(\d+):(\d+)\]", err)
    if m:
        return {"kind": "compile_error", "message": m.group(1).strip(), "line": int(m.group(2))}
    return {"kind": "fail", "stderr": err[-600:], "stdout": out[-300:]}


def verdict(oracle: dict, got: dict) -> str:
    if got["kind"] == "compile_error" and got["message"].startswith("match-form:"):
        return "REFUSED"
    if oracle["kind"] == "ok" and got["kind"] == "ok" and oracle["stdout"] == got["stdout"]:
        return "EQUAL"
    if (oracle["kind"] == "compile_error" and got["kind"] == "compile_error"
            and oracle["message"] == got["message"] and oracle["line"] == got["line"]):
        return "EQUAL"
    return "DIFFERENT"


def rows() -> list[tuple[str, str]]:
    out = []
    for kind in KINDS:
        for pat in PATTERNS:
            out.append((f"ma1_{kind}__{pat}", kind_program(kind, pat)))
    for name in BUILTINS:
        for pat in BUILTIN_PATTERNS:
            out.append((f"ma1_builtin_{name}__{pat}", builtin_program(name, pat)))
    return out + extra_rows()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", default=os.environ.get("PYTHS_BIN", str(ROOT / "target" / "release" / "pyths")))
    ap.add_argument("--pyths-tree", default=str(ROOT), help="the checkout whose runtime/ compiled rows import")
    ap.add_argument("--base")
    ap.add_argument("--base-tree", help="the base checkout (its runtime/) for --base's compiled rows")
    ap.add_argument("--oracle", default=os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14"))
    ap.add_argument("--record")
    ap.add_argument("--only", help="run only the rows whose id contains this text")
    ap.add_argument("--no-write", action="store_true", help="do not rewrite corpus.d/matchargs1.json")
    ap.add_argument("--control", help="paired control: `--pyths` is a mutant build; the run must then have "
                    "DIFFERENT rows (exit 0 when it does, 1 when the control stays green)")
    a = ap.parse_args()
    v = subprocess.run([a.oracle, "-c", "import sys; print(sys.version.split()[0])"], capture_output=True, text=True)
    if v.stdout.strip() != "3.14.7":
        print(f"oracle is CPython {v.stdout.strip()!r}, not 3.14.7", file=sys.stderr)
        return 2
    all_rows = [r for r in rows() if not a.only or a.only in r[0]]

    def judge(row):
        rid, src = row
        rec = {"id": rid, "oracle": run_cpython(a.oracle, src), "head": run_pyths(a.pyths, src)}
        # the shipped path twice: `pyths run` and `pyths compile` + node; a row is EQUAL only when both are
        compiled = run_pyths(a.pyths, src, a.pyths_tree)
        rec["verdict"] = verdict(rec["oracle"], rec["head"])
        if compiled != rec["head"]:
            rec["head_compiled"] = compiled
            rec["verdict"] = "DIFFERENT"
        if a.base:
            rec["base"] = run_pyths(a.base, src)
            rec["base_verdict"] = verdict(rec["oracle"], rec["base"])
            if a.base_tree:
                bc = run_pyths(a.base, src, a.base_tree)
                if bc != rec["base"]:
                    rec["base_compiled"] = bc
                    rec["base_verdict"] = "DIFFERENT"
        return rec, src

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(judge, all_rows))
    records = [r for r, _ in results]
    counts: dict[str, int] = {}
    for r in records:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    bad = [r for r in records if r["verdict"] == "DIFFERENT"]
    changed = [r for r in records if a.base and r["base_verdict"] == "EQUAL"
               and (r["head"] != r["base"] or r["verdict"] != "EQUAL")]
    tag = f"[matchargs1{' control ' + a.control if a.control else ''}]"
    print(f"{tag} rows {len(records)}: EQUAL {counts.get('EQUAL', 0)}, REFUSED {counts.get('REFUSED', 0)}, "
          f"DIFFERENT {counts.get('DIFFERENT', 0)}")
    if a.base:
        base_counts: dict[str, int] = {}
        for r in records:
            base_counts[r["base_verdict"]] = base_counts.get(r["base_verdict"], 0) + 1
        print(f"{tag} base: EQUAL {base_counts.get('EQUAL', 0)}, REFUSED {base_counts.get('REFUSED', 0)}, "
              f"DIFFERENT {base_counts.get('DIFFERENT', 0)}; rows right on base changed on head {len(changed)}")
    for r in bad:
        print(f"{tag} DIFFERENT {r['id']}" + ("" if a.control else
              f": oracle={json.dumps(r['oracle'])[:300]} head={json.dumps(r['head'])[:400]}"))
    for r in changed:
        print(f"{tag} CHANGED {r['id']}")
    if a.control:
        print(f"{tag} {'RED' if bad else 'GREEN (vacuous control)'} ({len(bad)} rows differ)")
        return 0 if bad else 1
    if a.record:
        pathlib.Path(a.record).write_text(json.dumps(records, indent=1) + "\n", encoding="utf-8")
    if not a.no_write and not a.only:
        corpus = []
        for rec, src in results:
            if rec["verdict"] == "EQUAL" and rec["oracle"]["kind"] == "ok":
                corpus.append({"id": rec["id"], "_setup": src, "expr": "out"})
        CORPUS.write_text(json.dumps(corpus, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{tag} wrote {len(corpus)} runnable rows to {CORPUS.relative_to(ROOT)}")
    return 1 if bad or changed else 0


if __name__ == "__main__":
    sys.exit(main())
