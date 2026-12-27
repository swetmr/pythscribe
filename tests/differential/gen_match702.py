"""Generate and judge the rows of a class pattern with keyword sub-patterns (`case Failed(error=msg):`, #702).

Axes (every combination is one program; each program calls its function on every SUBJECT):
  class        a @dataclass, a plain class with instance attributes, a class with `__match_args__`, a class with
               a property, a class attribute, a subclass, a builtin type (`int(real=...)`), a class that lacks
               the attribute;
  sub-pattern  a capture, a literal, the wildcard, a nested class pattern, an or-pattern, a sequence, a mapping,
               a value pattern (`Color.RED`), with `as`, with a guard;
  shape        keyword only, positional then keyword, several keywords, a trailing comma;
  subject      an instance, a subclass instance, an instance of another class, `None`, an `int`.
Observables: the branch taken, every binding, the exception type and message (each call is wrapped), and the
compile-time errors (CPython's SyntaxError text and line against PythScribe's diagnostic and line).

A row is EQUAL (head prints CPython's output, or both refuse at compile time with CPython's text on CPython's
line) or REFUSED (PythScribe refuses with a `match-form:` key on the line of the `case`); anything else is a
failure. Every row is run through the shipped path (`pyths run`) on head and, with --base, on the base binary.

Writes:
  tests/differential/corpus.d/match702.json   the runnable rows (run.mjs drives them on every run)
  --record FILE                                per-row records (oracle, head, base, verdict)

Usage (repo root):  python3.14 tests/differential/gen_match702.py --pyths BIN [--base BIN] [--record FILE]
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
CORPUS = ROOT / "tests" / "differential" / "corpus.d" / "match702.json"

PRELUDE = (
    "from dataclasses import dataclass\n"
    "class Color:\n"
    "    RED = 1\n"
    "    BLUE = 2\n"
    "@dataclass\n"
    "class Inner:\n"
    "    x: object\n"
    "class Other:\n"
    "    def __init__(self, a, b=0):\n"
    "        self.a = a\n"
    "        self.b = b\n"
)

# class kind -> (definition, constructor of an instance from the attribute value, pattern class name)
CLASSES = {
    "dataclass": ("@dataclass\nclass C:\n    a: object\n    b: object = 0\n", "C({})", "C"),
    "plain": ("class C:\n    def __init__(self, a, b=0):\n        self.a = a\n        self.b = b\n", "C({})", "C"),
    "match_args": (
        "class C:\n    __match_args__ = ('a', 'b')\n    def __init__(self, a, b=0):\n"
        "        self.a = a\n        self.b = b\n", "C({})", "C"),
    "property": (
        "class C:\n    def __init__(self, a, b=0):\n        self._a = a\n        self.b = b\n"
        "    @property\n    def a(self):\n        return self._a\n", "C({})", "C"),
    "class_attr": ("class C:\n    a = {}\n    def __init__(self, a, b=0):\n        self.b = b\n", "C({})", "C"),
    "subclass": (
        "class Base:\n    def __init__(self, a, b=0):\n        self.a = a\n        self.b = b\n"
        "class C(Base):\n    pass\n", "C({})", "C"),
    "builtin_int": ("", "{}", "int"),
    "lacks_attr": ("class C:\n    def __init__(self, a, b=0):\n        self.other = a\n        self.b = b\n",
                   "C({})", "C"),
}

# sub-pattern kind -> (sub-pattern text, the attribute value that matches it, the bindings it returns)
SUBS = {
    "capture": ("v", "3", "v"),
    "literal": ("1", "1", "'lit'"),
    "wildcard": ("_", "4", "'wild'"),
    "nested_class": ("Inner(x=v)", "Inner(5)", "v"),
    "or": ("1 | 2", "2", "'or'"),
    "sequence": ("[v, *rest]", "[1, 2, 3]", "(v, rest)"),
    "mapping": ("{'k': v}", "{'k': 6}", "v"),
    "value": ("Color.RED", "Color.RED", "'red'"),
    "as": ("[x, y] as w", "[7, 8]", "(x, y, w)"),
    "guard": ("v", "9", "v"),
}
# the builtin int's attribute is an int: the attribute value an int subject has
INT_SUBS = {"capture": "3", "literal": "1", "wildcard": "4", "or": "2", "guard": "9"}

SHAPES = ["keyword", "positional_keyword", "several", "trailing_comma"]


def program(cls: str, sub: str, shape: str) -> tuple[str, int]:
    """The row's program (setup; the expression is `out`) and the 1-based line of its first `case`."""
    cdef, ctor, cname = CLASSES[cls]
    pat, val, ret = SUBS[sub]
    attr = "real" if cls == "builtin_int" else "a"
    if cls == "class_attr":
        cdef = cdef.format(val)
    if cls == "builtin_int":
        if sub not in INT_SUBS:
            val = INT_SUBS["capture"]
        else:
            val = INT_SUBS[sub]
        inst = val
        sub_inst = f"MyInt({val})"
        other_inst = "7.5"
        extra = "class MyInt(int):\n    pass\n"
    else:
        inst = ctor.format(val)
        sub_inst = f"D({val})"
        other_inst = f"Other({val})"
        extra = f"class D({cname}):\n    pass\n"
    second = "imag" if cls == "builtin_int" else "b"
    if shape == "keyword":
        head = f"{cname}({attr}={pat})"
    elif shape == "positional_keyword":
        head = f"{cname}(p, {second}={pat})"
    elif shape == "several":
        head = f"{cname}({attr}={pat}, {second}=bb)"
        ret = f"({ret}, bb)"
    else:
        head = f"{cname}({attr}={pat},)"
    guard = " if v > 5" if sub == "guard" else ""
    lines = PRELUDE + cdef + extra
    lines += "def f(s):\n    match s:\n"
    case_line = lines.count("\n") + 1
    lines += f"        case {head}{guard}:\n            return ('hit', {ret})\n"
    lines += "        case _:\n            return 'miss'\n"
    lines += "out = []\n"
    for s in (inst, sub_inst, other_inst, "None", "5"):
        lines += (f"try:\n    out.append(f({s}))\nexcept Exception as e:\n"
                  f"    out.append((type(e).__name__, str(e)))\n")
    return lines, case_line


def extra_rows() -> list[tuple[str, str, int]]:
    """Rows outside the cross product: compile-time errors, attribute lookup errors, a @component."""
    rows = []
    def add(rid, body):
        src = PRELUDE + body
        line = next(i + 1 for i, l in enumerate(src.split("\n")) if l.strip().startswith("case "))
        rows.append((rid, src, line))
    tail = ("        case _:\n            return 'miss'\n"
            "out = []\nfor s in (P(1, 2), None):\n    try:\n        out.append(f(s))\n"
            "    except Exception as e:\n        out.append((type(e).__name__, str(e)))\n")
    pdef = "@dataclass\nclass P:\n    x: object\n    y: object\n"
    add("m702_err_repeated_name", pdef + "def f(s):\n    match s:\n        case P(x=a, x=b):\n"
        "            return (a, b)\n" + tail)
    add("m702_err_positional_after_keyword", pdef + "def f(s):\n    match s:\n        case P(x=a, b):\n"
        "            return (a, b)\n" + tail)
    add("m702_err_multiple_subpatterns", pdef + "def f(s):\n    match s:\n        case P(1, x=a):\n"
        "            return a\n" + tail)
    add("m702_err_positional_keyword_distinct", pdef + "def f(s):\n    match s:\n        case P(1, y=a):\n"
        "            return a\n" + tail)
    add("m702_dotted_class", pdef + "class NS:\n    P = P\ndef f(s):\n    match s:\n        case NS.P(x=a):\n"
        "            return a\n" + tail)
    add("m702_dotted_class_positional", pdef + "class NS:\n    P = P\ndef f(s):\n    match s:\n"
        "        case NS.P(a):\n            return a\n" + tail)
    # a property that raises: AttributeError is "no attribute" (no match), any other exception propagates
    rdef = ("class R:\n    def __init__(self, kind):\n        self.kind = kind\n    @property\n    def x(self):\n"
            "        if self.kind == 'attr':\n            raise AttributeError('no x here')\n"
            "        raise ValueError('bad x')\n")
    add("m702_property_raises", rdef + "def f(s):\n    match s:\n        case R(x=a):\n            return a\n"
        "        case _:\n            return 'miss'\nout = []\nfor s in (R('attr'), R('value')):\n    try:\n"
        "        out.append(f(s))\n    except Exception as e:\n        out.append((type(e).__name__, str(e)))\n")
    # the attribute is read once per tried case, every attribute before any sub-pattern is matched
    cdef = ("log = []\nclass G:\n    @property\n    def x(self):\n        log.append('x')\n        return 1\n"
            "    @property\n    def y(self):\n        log.append('y')\n        return 2\n")
    add("m702_lookup_order", cdef + "def f(s):\n    match s:\n        case G(x=2, y=b):\n            return b\n"
        "        case G(x=a, y=b):\n            return (a, b)\nout = [f(G()), log]\n")
    # a builtin type's METHOD read by a keyword sub-pattern (the attribute authority's method twin)
    add("m702_builtin_method_attr", "def f(s):\n    match s:\n        case str(upper=u):\n"
        "            return ('str', u())\n        case list(append=a):\n            a(9)\n            return ('list', s)\n"
        "        case int(bit_length=b):\n            return ('int', b())\n        case dict(get=g):\n"
        "            return ('dict', g('k'))\n    return 'miss'\n"
        "out = [f('ab'), f([1]), f(255), f({'k': 2}), f(None)]\n")
    # an exception class (the class test is the except-clause authority; the attribute read is the same)
    add("m702_exception_class", "def f(e):\n    match e:\n        case KeyError(args=(k,)):\n            return ('key', k)\n"
        "        case ValueError(args=a):\n            return ('val', a)\n        case OSError(errno=n):\n"
        "            return ('os', n)\n        case Exception(nope=x):\n            return ('nope', x)\n"
        "        case Exception():\n            return 'exc'\n    return 'miss'\n"
        "out = [f(KeyError('a')), f(ValueError(1, 2)), f(OSError(2, 'x')), f(RuntimeError('r')), f(3)]\n")
    # the issue witness
    add("m702_issue", "@dataclass\nclass Failed:\n    error: str\n\ndef view(st):\n    match st:\n"
        "        case Failed(error=msg):\n            return f'error: {msg}'\n    return 'other'\n\n"
        "out = [view(Failed('boom')), view(1)]\n")
    # inside a @component (the oracle gets an identity `component` decorator)
    add("m702_component", "@dataclass\nclass Loading:\n    pass\n@dataclass\nclass Loaded:\n    data: object\n"
        "@dataclass\nclass Failed:\n    error: str\n@component\ndef Status(st):\n    match st:\n"
        "        case Loaded(data=[first, *_]) as done:\n            return f'first {first} of {len(done.data)}'\n"
        "        case Failed(error=msg) if msg:\n            return f'error: {msg}'\n"
        "        case Loading():\n            return 'loading'\n    return 'unknown'\n"
        "out = [Status(st=Loaded([4, 5])), Status(st=Failed('boom')), Status(st=Failed('')),"
        " Status(st=Loading())]\n")
    return rows


ORACLE_SHIM = "def component(f):\n    return f\n"
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def run_cpython(py: str, src: str) -> dict:
    full = (ORACLE_SHIM if "@component" in src else "") + src + "print(repr(out))\n"
    try:
        code = compile(full, "<row>", "exec")
    except SyntaxError as e:
        line = e.lineno - (2 if "@component" in src else 0)
        return {"kind": "compile_error", "message": e.msg, "line": line}
    del code
    r = subprocess.run([py, "-c", full], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        return {"kind": "crash", "stderr": r.stderr[-400:]}
    return {"kind": "ok", "stdout": r.stdout}


def run_pyths(binary: str, src: str, fault: str | None = None) -> dict:
    with tempfile.TemporaryDirectory() as d:
        p = pathlib.Path(d) / "row.ps"
        p.write_text(src + "print(repr(out))\n", encoding="utf-8")
        env = dict(os.environ, NO_COLOR="1")
        cmd = [binary] + (["--test-fault", fault] if fault else []) + ["run", str(p)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=env, cwd=d)
    out, err = r.stdout, ANSI.sub("", r.stderr)
    if r.returncode == 0:
        return {"kind": "ok", "stdout": out}
    m = re.search(r"Error: (?:Error: )?(.*)\n\s*╭─\[[^\]]*:(\d+):(\d+)\]", err)
    if m:
        return {"kind": "compile_error", "message": m.group(1).strip(), "line": int(m.group(2))}
    return {"kind": "fail", "stderr": err[-600:], "stdout": out[-300:]}


def verdict(oracle: dict, got: dict, case_line: int) -> str:
    if got["kind"] == "compile_error" and got["message"].startswith("match-form:") and got["line"] == case_line:
        return "REFUSED"
    if oracle["kind"] == "ok" and got["kind"] == "ok" and oracle["stdout"] == got["stdout"]:
        return "EQUAL"
    if (oracle["kind"] == "compile_error" and got["kind"] == "compile_error"
            and oracle["message"] == got["message"] and oracle["line"] == got["line"]):
        return "EQUAL"
    return "DIFFERENT"


def rows() -> list[tuple[str, str, int]]:
    out = []
    for cls in CLASSES:
        for sub in SUBS:
            if cls == "builtin_int" and sub not in INT_SUBS:
                continue
            for shape in SHAPES:
                src, line = program(cls, sub, shape)
                out.append((f"m702_{cls}__{sub}__{shape}", src, line))
    return out + extra_rows()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", default=os.environ.get("PYTHS_BIN", str(ROOT / "target" / "release" / "pyths")))
    ap.add_argument("--base")
    ap.add_argument("--oracle", default=os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14"))
    ap.add_argument("--record")
    ap.add_argument("--only", help="run only the rows whose id contains this text")
    ap.add_argument("--no-write", action="store_true", help="do not rewrite corpus.d/match702.json")
    ap.add_argument("--fault", help="paired control: run head as `--pyths` (a test-faults build) under this fault;"
                    " the run must then have DIFFERENT rows (exit 0 when it does, 1 when the control stays green)")
    a = ap.parse_args()
    v = subprocess.run([a.oracle, "-c", "import sys; print(sys.version.split()[0])"], capture_output=True, text=True)
    if v.stdout.strip() != "3.14.7":
        print(f"oracle is CPython {v.stdout.strip()!r}, not 3.14.7", file=sys.stderr)
        return 2
    all_rows = [r for r in rows() if not a.only or a.only in r[0]]

    def judge(row):
        rid, src, line = row
        rec = {"id": rid, "case_line": line, "oracle": run_cpython(a.oracle, src), "head": run_pyths(a.pyths, src, a.fault)}
        rec["verdict"] = verdict(rec["oracle"], rec["head"], line)
        if a.base:
            rec["base"] = run_pyths(a.base, src)
            rec["base_verdict"] = verdict(rec["oracle"], rec["base"], line)
        return rec, src

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(judge, all_rows))
    records = [r for r, _ in results]
    counts = {}
    for r in records:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    bad = [r for r in records if r["verdict"] == "DIFFERENT"]
    changed = [r for r in records if a.base and r["base_verdict"] == "EQUAL" and r["head"] != r["base"]]
    base_right = sum(1 for r in records if a.base and r["base_verdict"] == "EQUAL")
    print(f"[match702] rows {len(records)}: EQUAL {counts.get('EQUAL', 0)}, REFUSED {counts.get('REFUSED', 0)}, "
          f"DIFFERENT {counts.get('DIFFERENT', 0)}")
    if a.base:
        print(f"[match702] rows right on the base {base_right}; of them changed on head {len(changed)}")
    for r in bad:
        print(f"[match702] DIFFERENT {r['id']}: oracle={json.dumps(r['oracle'])[:300]} "
              f"head={json.dumps(r['head'])[:400]}")
    for r in changed:
        print(f"[match702] CHANGED {r['id']}")
    if a.fault:
        print(f"[match702] control {a.fault}: {'RED' if bad else 'GREEN (vacuous control)'} ({len(bad)} rows differ)")
        return 0 if bad else 1
    if a.record:
        pathlib.Path(a.record).write_text(json.dumps(records, indent=1) + "\n", encoding="utf-8")
    if not a.no_write and not a.only:
        corpus = []
        for rec, src in results:
            if rec["verdict"] == "EQUAL" and rec["oracle"]["kind"] == "ok" and "@component" not in src:
                corpus.append({"id": rec["id"], "_setup": src, "expr": "out"})
        CORPUS.write_text(json.dumps(corpus, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[match702] wrote {len(corpus)} runnable rows to {CORPUS.relative_to(ROOT)}")
    return 1 if bad or changed else 0


if __name__ == "__main__":
    sys.exit(main())
