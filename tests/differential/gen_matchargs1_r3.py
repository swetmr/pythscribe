"""Generate and judge the rows of two class-pattern contracts, against CPython 3.14.7 and main.

F1 (`ma3_dc_*`): whether a dataclass gets a generated `__match_args__`. `Lib/dataclasses.py::_process_class` stores
`tuple(f.name for f in std_init_fields)` through `_set_new_attribute`, which leaves the class alone when its own
namespace already holds the name, however the class body bound it. Axes:
  body     every way a class body can bind (or unbind) a name: none, plain, annotated, chained, tuple / list /
           starred unpacking, augmented, `for`, `with`, walrus, `except`, under `if True` / `if False` / `try`,
           `del` after binding, a nested `def` / `class`, an import;
  option   `@dataclass`, `match_args=True`, `match_args=False`, `kw_only=True`, an `init=False` field, inheriting
           from a dataclass, inheriting from a plain class that holds `__match_args__`;
  reader   `Point.__match_args__`, a positional class pattern `case Point(a)`, `'__match_args__' in vars(Point)`.

F2 (`ma3_<spelling>__*`): a class pattern `case NAME(...)` whose NAME is one of the eleven built-in type spellings
the class-pattern arm lowers specially, where the program binds NAME. Python/codegen.c `codegen_pattern_class` loads
the class by the ordinary name lookup, and Python/symtable.c makes every binding kind below a binding of the whole
function. Axes:
  spelling  bool bytearray bytes dict float frozenset int list set str tuple;
  binding   parameter, assignment (before, after, under `if`), annotated, augmented, unpacking, starred, `for`,
            `with`, walrus, `except` (after the handler), comprehension target, import, `def`, `class`, `global`,
            `nonlocal`, `del`, default parameter, class attribute, and every match capture form: bare, `_ as`, in a
            sequence / mapping / class / or-pattern, `*rest`, `**rest`;
  position  a later `match` in the binding function, a later `case` of the same `match` (captures: the binding
            case fails on its guard), a nested function defined after / before the binding, a call through a
            comprehension, module level;
  value     the built-in of that spelling, another built-in, a user class (forms that bind a fixed value: one);
  pattern   `NAME()` and `NAME(v)`;
  subject   an instance of the bound value, an instance of the built-in the spelling names, None.

Usage (repo root):  python3.14 tests/differential/gen_matchargs1_r3.py --pyths BIN [--base BIN] [--part f1|f2]
                    [--only TEXT] [--record FILE] [--control NAME] [--jobs N]
Exit status 1 when a row right on base changed (with --base) or, without --base, when a row differs from CPython;
with --control, 0 when some row differs from CPython (the mutant goes RED).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from gen_matchargs1 import run_cpython, run_pyths  # noqa: E402  (the shipped-path runners of round 1)
from gen_matchargs1_r2 import lines  # noqa: E402  (one line per row id, or the program's failure)

ROOT = pathlib.Path(__file__).resolve().parents[2]

# ---------------------------------------------------------------- F1: dataclass `__match_args__`
DC_BODIES = {
    "none": "",
    "plain": "__match_args__ = ('y',)\n",
    "annotated": "__match_args__: tuple = ('y',)\n",
    "chained": "other = __match_args__ = ('y',)\n",
    "tuple_unpack": "__match_args__, label = ('y',), 'point'\n",
    "list_unpack": "[__match_args__, label] = [('y',), 'point']\n",
    "starred": "[__match_args__, *rest] = [('y',), 1, 2]\n",
    "augmented": "__match_args__ = ('y',)\n__match_args__ += ()\n",
    "for": "for __match_args__ in [('y',)]:\n    pass\n",
    "with": "with CM(('y',)) as __match_args__:\n    pass\n",
    "walrus": "_w = (__match_args__ := ('y',))\n",
    "except": "try:\n    raise ValueError('e')\nexcept ValueError as __match_args__:\n    pass\n",
    "if_true": "if True:\n    __match_args__ = ('y',)\n",
    "if_false": "if False:\n    __match_args__ = ('y',)\n",
    "try": "try:\n    __match_args__ = ('y',)\nexcept Exception:\n    pass\n",
    "del": "__match_args__ = ('y',)\ndel __match_args__\n",
    "def": "def __match_args__(self):\n    return 1\n",
    "class": "class __match_args__:\n    pass\n",
    "import": "from math import pi as __match_args__\n",
}
DC_OPTIONS = {
    "default": ("@dataclass", "", "Point(x=1, y=2)"),
    "ma_true": ("@dataclass(match_args=True)", "", "Point(x=1, y=2)"),
    "ma_false": ("@dataclass(match_args=False)", "", "Point(x=1, y=2)"),
    "kw_only": ("@dataclass(kw_only=True)", "", "Point(x=1, y=2)"),
    "init_false": ("@dataclass", "", "Point(x=1)"),
    "inh_dc": ("@dataclass", "DB", "Point(x=1, y=2)"),
    "inh_plain": ("@dataclass", "PB", "Point(x=1, y=2)"),
}
DC_PRELUDE = '''from dataclasses import dataclass, field
_STR = str
class CM:
    def __init__(self, v):
        self.v = v
    def __enter__(self):
        return self.v
    def __exit__(self, *a):
        return False
@dataclass
class DB:
    b: int = 7
class PB:
    __match_args__ = ('b',)
    b = 9
def show_ma(c):
    m = getattr(c, '__match_args__', '<absent>')
    return repr(m) if isinstance(m, (tuple, _STR)) else type(m).__name__
out = []
'''


def dc_programs() -> list[tuple[str, str, list[str]]]:
    progs = []
    for bk, body in DC_BODIES.items():
        for ok, (deco, base, make) in DC_OPTIONS.items():
            pid = f"ma3_dc__{bk}__{ok}"
            fields = "    x: int\n" + ("    y: int = field(init=False, default=5)\n" if ok == "init_false"
                                       else "    y: int = 0\n")
            cls = f"{deco}\nclass Point{'(' + base + ')' if base else ''}:\n{fields}" + "".join(
                "    " + ln + "\n" for ln in body.splitlines())
            src = DC_PRELUDE + cls
            src += f"out.append('{pid}__attr ' + show_ma(Point))\n"
            src += (f"try:\n    match {make}:\n        case Point(a):\n            r = 'hit ' + repr(a)\n"
                    f"        case _:\n            r = 'no'\n"
                    f"except Exception as e:\n    r = 'exc ' + type(e).__name__ + ': ' + _STR(e)\n"
                    f"out.append('{pid}__pattern ' + r)\n")
            progs.append((pid, src, [f"{pid}__attr", f"{pid}__pattern"]))
            if ok == "default":
                vid = f"ma3_dc__{bk}__vars"
                vsrc = DC_PRELUDE + cls + f"out.append('{vid}__in ' + repr('__match_args__' in vars(Point)))\n"
                progs.append((vid, vsrc, [f"{vid}__in"]))
    return progs


# ---------------------------------------------------------------- F2: built-in spellings bound by the program
SPELLINGS = ["bool", "bytearray", "bytes", "dict", "float", "frozenset", "int", "list", "set", "str", "tuple"]
SAMPLE = {"bool": "True", "bytearray": "bytearray(b'ab')", "bytes": "b'ab'", "dict": "{'a': 1}", "float": "1.5",
          "frozenset": "frozenset({1})", "int": "7", "list": "[1, 2]", "set": "{1}", "str": "'ab'",
          "tuple": "(1, 2)"}
OTHER = {"bool": "str", "bytearray": "int", "bytes": "int", "dict": "list", "float": "int", "frozenset": "int",
         "int": "str", "list": "tuple", "set": "list", "str": "int", "tuple": "list"}
OTHER_SAMPLE = {"str": "'s'", "int": "3", "list": "[3]", "tuple": "(3,)"}

F2_PRELUDE = '''_B_SAME = {same}
_B_OTHER = {other}
_SAMPLE = {sample}
_OSAMPLE = {osample}
_SET, _FSET, _STR, _TYPE = set, frozenset, str, type
class User:
    __match_args__ = ('a',)
    def __init__(self, a=1):
        self.a = a
class K:
    __match_args__ = ('a',)
    def __init__(self, a):
        self.a = a
class CM:
    def __init__(self, v):
        self.v = v
    def __enter__(self):
        return self.v
    def __exit__(self, *a):
        return False
def show(v):
    if isinstance(v, User):
        return 'User(' + show(v.a) + ')'
    if isinstance(v, (_SET, _FSET)):
        return _TYPE(v).__name__ + _STR(sorted(v))
    return repr(v)
def exc(e):
    return 'exc ' + _TYPE(e).__name__ + ': ' + _STR(e)[:60]
out = []
'''
VALUES = {"same": "_B_SAME", "other": "_B_OTHER", "user": "User"}
BOUND_INSTANCE = {"same": "_SAMPLE", "other": "_OSAMPLE", "user": "User(1)"}

# binding forms: (lines binding N to V, the bound-instance expression or None for the value's, fixed value?)
# N: the spelling, V: the value expression. `None` instance: the value's instance (BOUND_INSTANCE).
FORMS = {
    "param": None,  # special: a parameter
    "default_param": None,  # special: a default parameter of the pattern's function
    "assign": ("@N = @V\n", None, False),
    "assign_after": ("pass\n", None, False),  # special: the assignment follows the pattern
    "assign_if": ("if True:\n    @N = @V\n", None, False),
    "annotated": ("@N: object = @V\n", None, False),
    "augmented": ("@N = 0\n@N += 1\n", "5", True),
    "unpack": ("@N, _u = @V, 0\n", None, False),
    "starred": ("*_u, @N = 0, @V\n", None, False),
    "for": ("for @N in [@V]:\n    pass\n", None, False),
    "with": ("with CM(@V) as @N:\n    pass\n", None, False),
    "walrus": ("_w = (@N := @V)\n", None, False),
    "except": ("try:\n    raise ValueError('e')\nexcept ValueError as @N:\n    pass\n", None, True),
    "comprehension": ("_c = [@N for @N in [@V]]\n", None, False),
    "import": ("from collections import OrderedDict as @N\n", "@N()", True),
    "def": ("def @N():\n    return 1\n", "5", True),
    "class": ("class @N:\n    __match_args__ = ('a',)\n    def __init__(self, a=1):\n        self.a = a\n", "@N(1)",
              True),
    "global": None,  # special
    "nonlocal": None,  # special
    "del": ("@N = @V\ndel @N\n", None, False),
    "class_attr": None,  # special
}
# capture forms: (subject wrapping @V, the pattern binding @N)
CAPTURES = {
    "cap_bare": ("@V", "@N"),
    "cap_as": ("@V", "_ as @N"),
    "cap_seq": ("[@V]", "[@N]"),
    "cap_map": ("{'k': @V}", "{'k': @N}"),
    "cap_class": ("K(@V)", "K(@N)"),
    "cap_or": ("[@V]", "[@N] | (@N, 0)"),
    "cap_star": ("[@V]", "[*@N]"),
    "cap_rest": ("{'k': @V}", "{**@N}"),
}
PATTERNS = {"none": "@N()", "pos": "@N(v)"}
POSITIONS = ["later", "samecase", "nested", "nested_before", "comp", "module"]


def match_block(indent: str, rid_expr: str, sp: str) -> str:
    """Both patterns against `s`, each appended to `out` as `<rid_expr><pattern> <result>`."""
    s = ""
    for pk, pat in PATTERNS.items():
        pat = pat.replace("@N", sp)
        res = "'hit'" if pk == "none" else "'hit ' + show(v)"
        s += (f"{indent}try:\n{indent}    match s:\n{indent}        case {pat}:\n{indent}            r = {res}\n"
              f"{indent}        case _:\n{indent}            r = 'no'\n"
              f"{indent}except Exception as e:\n{indent}    r = exc(e)\n"
              f"{indent}out.append({rid_expr} + '__{pk} ' + r)\n")
    return s


def samecase_block(indent: str, rid_expr: str, wrap: str, cap: str, sp: str) -> str:
    s = ""
    for pk, pat in PATTERNS.items():
        pat = pat.replace("@N", sp)
        res = "'hit'" if pk == "none" else "'hit ' + show(v)"
        s += (f"{indent}try:\n{indent}    match [{wrap}, s]:\n{indent}        case [{cap}, _] if False:\n"
              f"{indent}            r = 'guard'\n{indent}        case [_, {pat}]:\n{indent}            r = {res}\n"
              f"{indent}        case _:\n{indent}            r = 'no'\n"
              f"{indent}except Exception as e:\n{indent}    r = exc(e)\n"
              f"{indent}out.append({rid_expr} + '__{pk} ' + r)\n")
    return s


def indent(text: str, by: str) -> str:
    return "".join(by + ln + "\n" for ln in text.splitlines())


def subject_line(ind: str, inst: str) -> str:
    return (f"{ind}s = {inst} if k == 'bound' else (_SAMPLE if k == 'spelled' else None)\n")


def f2_program(sp: str, form: str, pos: str) -> tuple[str, list[str]] | None:
    is_cap = form in CAPTURES
    if pos == "samecase" and not is_cap:
        return None
    if pos == "module" and form in ("param", "default_param", "nonlocal", "class_attr", "global", "assign_after"):
        return None
    if pos in ("nested_before", "comp") and form not in ("for", "cap_bare", "cap_seq", "cap_map", "assign"):
        return None
    fixed = (not is_cap and FORMS.get(form) and FORMS[form][2])
    values = ["same"] if fixed else list(VALUES)
    src = F2_PRELUDE.format(same=sp, other=OTHER[sp], sample=SAMPLE[sp], osample=OTHER_SAMPLE[OTHER[sp]])
    pid = f"ma3_{sp}__{form}__{pos}"
    ids = []
    for vk in values:
        V = VALUES[vk]
        if is_cap:
            wrap, cap = CAPTURES[form]
            bind = f"match {wrap}:\n    case {cap}:\n        pass\n"
            inst = BOUND_INSTANCE[vk]
            wrap_v, cap_n = wrap.replace("@V", V), cap.replace("@N", sp)
        elif FORMS[form] is not None:
            bind, inst_f, _ = FORMS[form]
            inst = inst_f.replace("@N", sp) if inst_f else BOUND_INSTANCE[vk]
        else:
            bind, inst = "", BOUND_INSTANCE[vk]
        bind = bind.replace("@N", sp).replace("@V", V) if bind else bind
        rid = f"'{pid}__{vk}__' + k"
        for k in ("bound", "spelled", "none"):
            for pk in PATTERNS:
                ids.append(f"{pid}__{vk}__{k}__{pk}")
        fn = f"t_{vk}"
        def mb(ind, rid, sp=sp):
            return match_block(ind, rid, sp)
        if pos == "module":
            src += bind + "for k in ('bound', 'spelled', 'none'):\n" + subject_line("    ", inst) + mb("    ", rid)
            continue
        if form == "param":
            src += f"def {fn}(k, {sp}):\n" + subject_line("    ", inst) + mb("    ", rid)
            calls = f"{fn}(k, {V})"
        elif form == "default_param":
            src += f"def {fn}(k, {sp}={V}):\n" + subject_line("    ", inst) + mb("    ", rid)
            calls = f"{fn}(k)"
        elif form == "assign_after":
            src += f"def {fn}(k):\n" + subject_line("    ", inst) + mb("    ", rid) + f"    {sp} = {V}\n"
            calls = f"{fn}(k)"
        elif form == "global":
            src += f"def {fn}(k):\n    global {sp}\n    {sp} = {V}\n" + subject_line("    ", inst) + mb("    ", rid)
            calls = f"{fn}(k)"
        elif form == "nonlocal":
            src += (f"def {fn}(k):\n    {sp} = _B_SAME\n    def setv():\n        nonlocal {sp}\n        {sp} = {V}\n"
                    f"    setv()\n" + subject_line("    ", inst) + mb("    ", rid))
            calls = f"{fn}(k)"
        elif form == "class_attr":
            src += (f"class KA_{vk}:\n    {sp} = {V}\n    def m(self, k):\n" + subject_line("        ", inst)
                    + mb("        ", rid))
            calls = f"KA_{vk}().m(k)"
        elif pos == "later":
            src += f"def {fn}(k):\n" + indent(bind, "    ") + subject_line("    ", inst) + mb("    ", rid)
            calls = f"{fn}(k)"
        elif pos == "samecase":
            src += (f"def {fn}(k):\n" + subject_line("    ", inst)
                    + samecase_block("    ", rid, wrap_v, cap_n, sp))
            calls = f"{fn}(k)"
        elif pos == "nested":
            src += (f"def {fn}(k):\n" + indent(bind, "    ") + subject_line("    ", inst)
                    + "    def g(s):\n" + mb("        ", rid) + "    g(s)\n")
            calls = f"{fn}(k)"
        elif pos == "nested_before":
            src += (f"def {fn}(k):\n    def g(s):\n" + mb("        ", rid) + indent(bind, "    ")
                    + subject_line("    ", inst) + "    g(s)\n")
            calls = f"{fn}(k)"
        elif pos == "comp":
            src += (f"def {fn}(k):\n" + indent(bind, "    ") + subject_line("    ", inst)
                    + "    def g(s):\n" + mb("        ", rid) + "        return 0\n    _r = [g(x) for x in [s]]\n")
            calls = f"{fn}(k)"
        src += (f"for k in ('bound', 'spelled', 'none'):\n    try:\n        {calls}\n"
                f"    except Exception as e:\n        out.append('{pid}__{vk}__' + k + '__call ' + exc(e))\n")
    return src, ids


def f2_programs() -> list[tuple[str, str, list[str]]]:
    out = []
    for sp in SPELLINGS:
        for form in list(FORMS) + list(CAPTURES):
            for pos in POSITIONS:
                if pos != "later" and form in ("param", "default_param", "global", "nonlocal", "class_attr",
                                               "assign_after") and pos != "module":
                    continue
                p = f2_program(sp, form, pos)
                if p:
                    out.append((f"ma3_{sp}__{form}__{pos}", p[0], p[1]))
    return out


def lines_or_call(res: dict, ids: list[str]) -> dict[str, str]:
    """`lines`, with a row the program never reached shown by its call's exception (`__call` lines)."""
    got = lines(res, ids)
    err = res.get("stderr", "") + res.get("message", "")
    if res["kind"] != "ok" and "is not supported yet" in err:  # a keyed compile-time refusal
        return {i: "refused " + err.split("error: ", 1)[-1].split(" (class")[0][:80] for i in ids}
    if res["kind"] == "ok":
        import ast
        try:
            vals = ast.literal_eval(res["stdout"].strip().splitlines()[-1])
        except (ValueError, SyntaxError, IndexError):
            return got
        calls = {v.split(" ", 1)[0][: -len("__call")]: v.split(" ", 1)[1] for v in vals
                 if v.split(" ", 1)[0].endswith("__call")}
        for i in ids:
            if got[i] == "missing":
                pre = i.rsplit("__", 1)[0]
                if pre in calls:
                    got[i] = "call " + calls[pre]
    return got


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", default=os.environ.get("PYTHS_BIN", str(ROOT / "target" / "release" / "pyths")))
    ap.add_argument("--pyths-tree", default=str(ROOT), help="the checkout whose runtime/ compiled rows import")
    ap.add_argument("--base")
    ap.add_argument("--oracle", default=os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14"))
    ap.add_argument("--part", choices=["f1", "f2", "all"], default="all")
    ap.add_argument("--only")
    ap.add_argument("--record")
    ap.add_argument("--control")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--no-compiled", action="store_true", help="head through `pyths run` only")
    a = ap.parse_args()
    v = subprocess.run([a.oracle, "-c", "import sys; print(sys.version.split()[0])"], capture_output=True, text=True)
    if v.stdout.strip() != "3.14.7":
        print(f"oracle is CPython {v.stdout.strip()!r}, not 3.14.7", file=sys.stderr)
        return 2
    progs = (dc_programs() if a.part in ("f1", "all") else []) + (f2_programs() if a.part in ("f2", "all") else [])
    progs = [p for p in progs if not a.only or a.only in p[0]]

    def judge(p):
        pid, src, ids = p
        o = lines_or_call(run_cpython(a.oracle, src), ids)
        h = lines_or_call(run_pyths(a.pyths, src), ids)
        hc = h if a.no_compiled else lines_or_call(run_pyths(a.pyths, src, a.pyths_tree), ids)
        recs = []
        for i in ids:
            r = {"id": i, "pid": pid, "oracle": o[i], "head": h[i],
                 "verdict": "EQUAL" if o[i] == h[i] == hc[i] else "REFUSED" if h[i].startswith("refused ")
                 else "DIFFERENT"}
            if hc[i] != h[i]:
                r["head_compiled"] = hc[i]
            recs.append(r)
        if a.base:
            b = lines_or_call(run_pyths(a.base, src), ids)
            for r in recs:
                r["base"] = b[r["id"]]
                r["base_verdict"] = "EQUAL" if o[r["id"]] == b[r["id"]] else "DIFFERENT"
        return recs

    with concurrent.futures.ThreadPoolExecutor(max_workers=a.jobs) as ex:
        results = list(ex.map(judge, progs))
    records = [r for recs in results for r in recs]
    tag = f"[matchargs1 r3{' control ' + a.control if a.control else ''}]"
    for part, pre in (("f1", "ma3_dc__"), ("f2", "ma3_")):
        rs = [r for r in records if r["id"].startswith(pre) and (part == "f2") != r["id"].startswith("ma3_dc__")]
        if not rs:
            continue
        eq = sum(r["verdict"] == "EQUAL" for r in rs)
        line = f"{tag} {part}: programs {len({r['pid'] for r in rs})}, rows {len(rs)}: equal to CPython {eq}"
        refused = [r for r in rs if r["verdict"] == "REFUSED"]
        line += f", refused {len(refused)}"
        if a.base:
            same = sum(r["head"] == r["base"] for r in rs)
            beq = sum(r["base_verdict"] == "EQUAL" for r in rs)
            changed = [r for r in rs if r["base_verdict"] == "EQUAL" and r["verdict"] == "DIFFERENT"]
            fixed = sum(r["base_verdict"] != "EQUAL" and r["verdict"] == "EQUAL" for r in rs)
            new_ref = [r for r in refused if not r["base"].startswith("refused ")]
            line += (f" (new refusals {len(new_ref)}, of them right on main {sum(r['base_verdict'] == 'EQUAL' for r in new_ref)})"
                     f", as main {same}; main equal {beq}; fixed {fixed}; rows right on main that changed "
                     f"{len(changed)}")
        print(line)
    bad = [r for r in records if r["verdict"] != "EQUAL"]
    changed = [r for r in records if a.base and r["base_verdict"] == "EQUAL" and r["verdict"] == "DIFFERENT"]
    for r in records:
        if a.base and r["verdict"] == "REFUSED" and not r["base"].startswith("refused "):
            print(f"{tag} NEW REFUSAL {r['id']}: {r['head'][:100]!r} (main {r['base'][:40]!r})")
    for r in (changed if a.base else bad)[:200]:
        print(f"{tag} {'CHANGED' if a.base else 'DIFFERENT'} {r['id']}: oracle={r['oracle'][:110]!r} "
              f"head={r['head'][:110]!r}" + (f" base={r['base'][:90]!r}" if a.base else ""))
    if a.record:
        pathlib.Path(a.record).write_text(json.dumps(records, indent=1) + "\n", encoding="utf-8")
    if a.control:
        print(f"{tag} {'RED' if bad else 'GREEN (vacuous control)'} ({len(bad)} rows differ)")
        return 0 if bad else 1
    return 1 if changed or (bad and not a.base) else 0


if __name__ == "__main__":
    sys.exit(main())
