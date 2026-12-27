#!/usr/bin/env python3
"""#730 round 4: every construct in which the emitter writes a class, function or variable name other than a plain
read or call, for a module-level binding of each derived name. One row per
  name      -- the 1308 names derived from a bundle (gen_rows.py's derivation, never a hand list);
  construct -- CONSTRUCTS below: the places the emitter formats a binding's name into its output (class patterns,
               dataclass field annotations, bases, decorators, `except`, isinstance/issubclass tuples, annotations,
               `super()`, defaults, f-strings, `del`, `global` / `nonlocal`, augmented assignment, imports from
               another module of the program, `__all__`, type aliases, enum / exception bases, ...);
  host      -- run, bundle, compile (gen_rows.py's runners);
judged against CPython (PYTHS_ORACLE_PYTHON) by the row's own output line (`<i> <construct> <repr>`). A row is
`equal`, `refused:<key>` (the compile failed with that key; `JSNAME` is the output check of `inline_name_sink`) or
`differ` (it loaded and printed something else, or did not print its line). One program per (construct, host) holds
a batch of names; a batch whose first label differs anywhere, or a `compile` batch whose second label failed as a whole, is
bisected down to one name per program where it still does.

A construct whose template spells a name itself (`dataclass`, `Optional`, `super`, ...) is not generated for that
name (the binding would replace what the construct uses), nor is a construct that names the binding inside a class
body for a private name (`__x`: CPython mangles it there). PSX tags are not generated: CPython has no PSX.

Usage: gen_rows_r4.py --bin LABEL=PATH[@FAULT] ... --out DIR [--batch N] [--jobs N] [--only a,b] [--limit N]
  [--constructs a,b] [--hosts h,k]
"""
import argparse
import concurrent.futures as cf
import json
import keyword
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gen_rows as g  # noqa: E402

PRELUDE = (
    "_P730 = print\n_R730 = repr\n_T730 = type\n_E730 = Exception\n"
    "from dataclasses import dataclass, field\nfrom typing import Optional\n"
)

CLS = "class N:\n    def __init__(self, v=0):\n        self.v = v\n    __match_args__ = ('v',)\n"
EXC = "class N(Exception):\n    pass\n"

# Not generated (refused at parse time on base and head alike, so no binding is judged): a dotted class pattern
# `case m.N():` (`match-form:class-pattern-dotted-class`) and a `type A = N` statement; nor an enum base (the
# `enum` module is the keyed refusal `LINC:M:-.enum`).
# Two constructs import N from another module of the program (`mod730.py`): they run under `bundle` and `compile`
# (that module compiled beside the program), not `run`, which compiles one file.
# (tag, definition of N, body that sets `_r`, the body names N inside a class body)
CONSTRUCTS = [
    ("pat_class", CLS, "match N(1):\n    case N():\n        _r = 1\n    case _:\n        _r = 0\n", False),
    ("pat_kw", CLS, "match N(7):\n    case N(v=7):\n        _r = 'seven'\n    case _:\n        _r = 'other'\n", False),
    ("pat_pos", CLS, "match N(7):\n    case N(7):\n        _r = 'p7'\n    case _:\n        _r = 'other'\n", False),
    ("pat_nested", CLS, "match [N(1), (2, N(3))]:\n    case [N(), (_, N(v=3))]:\n        _r = 'nest'\n"
     "    case _:\n        _r = 'other'\n", False),
    ("pat_or", CLS, "match N(2):\n    case [] | N(v=2):\n        _r = 'or'\n    case _:\n        _r = 'other'\n", False),
    ("pat_as", CLS, "match N(4):\n    case N(v=x) as w:\n        _r = (x, _T730(w) is N)\n    case _:\n"
     "        _r = 'other'\n", False),
    ("pat_func", CLS, "def _f~(s):\n    match s:\n        case N():\n            return True\n    return False\n"
     "_r = (_f~(N()), _f~(5))\n", False),
    ("dc_plain", CLS, "@dataclass\nclass _B~:\n    item: N\n_r = (_T730(_B~(N(3)).item) is N, _B~(N(3)).item.v)\n", True),
    ("dc_optional", CLS, "@dataclass\nclass _B~:\n    item: Optional[N] = None\n_r = (_B~(N(1)).item.v, _B~().item)\n", True),
    ("dc_union", CLS, "@dataclass\nclass _B~:\n    item: N | None = None\n_r = (_B~(N(1)).item.v, _B~().item)\n", True),
    ("dc_list", CLS, "@dataclass\nclass _B~:\n    items: list[N]\n_r = _B~([N(1), N(2)]).items[1].v\n", True),
    ("dc_string", CLS, "@dataclass\nclass _B~:\n    item: 'N'\n_r = _B~(N(4)).item.v\n", True),
    ("dc_nested", "@dataclass\nclass N:\n    v: int = 0\n",
     "@dataclass\nclass _B~:\n    inner: N\n_r = (_B~(N(5)).inner.v, _R730(_B~(N(5))).split('(', 1)[1], N(2) == N(2))\n", True),
    ("dc_factory", CLS, "@dataclass\nclass _B~:\n    item: N = field(default_factory=N)\n_r = (_T730(_B~().item) is N, _B~().item.v)\n", True),
    ("base", CLS, "class _D~(N):\n    pass\n_r = (isinstance(_D~(), N), issubclass(_D~, N), _D~.__mro__[1] is N)\n", False),
    ("super", CLS, "class _D~(N):\n    def __init__(self):\n        super().__init__(9)\n_r = _D~().v\n", False),
    ("method_self_ref", CLS + "    def clone(self):\n        return N(self.v + 1)\n", "_r = (N(1).clone().v, _T730(N(1).clone()) is N)\n", True),
    ("classmethod_cls", CLS + "    @classmethod\n    def make(c):\n        return c(8)\n", "_r = (_T730(N.make()) is N, N.make().v)\n", False),
    ("class_attr_ref", CLS, "class _C~:\n    k = N\n_r = _C~.k is N\n", True),
    ("decorator_fn", "def N(f):\n    f.tag = 'd'\n    return f\n", "@N\ndef _g~():\n    return 1\n_r = (_g~.tag, _g~())\n", False),
    ("decorator_cls", "class N:\n    def __init__(self, f):\n        self.f = f\n    def __call__(self, *a):\n"
     "        return ('w', self.f(*a))\n", "@N\ndef _g~(x):\n    return x\n_r = (_g~(3), _T730(_g~) is N)\n", False),
    ("class_decorator", "def N(c):\n    c.tag = 'cd'\n    return c\n", "@N\nclass _C~:\n    pass\n_r = _C~.tag\n", False),
    ("except", EXC, "try:\n    raise N('m')\nexcept N as e:\n    _r = (e.args, _T730(e).__name__)\n", False),
    ("except_tuple", EXC, "try:\n    raise N('t')\nexcept (ValueError, N) as e:\n    _r = (e.args, _T730(e) is N)\n", False),
    ("exc_base", EXC, "class _X~(N):\n    pass\ntry:\n    raise _X~('q')\nexcept N as e:\n    _r = (_T730(e).__name__, e.args, isinstance(e, N))\n", False),
    ("isinstance_tuple", CLS, "_r = (isinstance(N(), (int, N)), issubclass(N, (str, N)), isinstance(3, (N, str)))\n", False),
    ("type_is", CLS, "_r = (_T730(N()) is N, N().__class__ is N, _T730(N()).__name__)\n", False),
    ("annotation", CLS, "def _g~(x: N, y: 'N' = None) -> N:\n    return y or x\n_v~: N = N(4)\n"
     "_r = (_T730(_g~(N(1))) is N, _g~(N(2), N(3)).v, _v~.v)\n", False),
    ("default_arg", CLS, "def _g~(x=N):\n    return x is N\n_r = _g~()\n", False),
    ("lambda_default", CLS, "_r = (lambda x=N: x is N)()\n", False),
    ("fstring", CLS, "_r = f'{N.__name__}|{N.__qualname__}|{N(3).v!r}|{N.__name__!r:>6}'\n", False),
    ("repr", CLS, "_r = (_R730(N).split('.')[-1], N.__name__, N.__qualname__)\n", False),
    ("call_kw", CLS, "_r = (N(v=5).v, N(*[6]).v, N(**{'v': 7}).v)\n", False),
    ("comprehension", CLS, "_r = ([_T730(o) is N for o in [N(1)]], {k.__name__: k is N for k in [N]})\n", False),
    ("walrus", CLS, "_r = ((y := N) is N, y.__name__)\n", False),
    ("del", CLS, "_r = N.__name__\ndel N\ntry:\n    N\nexcept _E730 as e:\n    _r = (_r, _T730(e).__name__)\n", False),
    ("global", "N = None\n", "def _g~():\n    global N\n    N = ('g', 1)\n_g~()\n_r = N\n", False),
    ("nonlocal", CLS, "def _g~():\n    N = 1\n    def h():\n        nonlocal N\n        N += 1\n    h()\n    return N\n"
     "_r = (_g~(), _T730(N()) is N)\n", False),
    ("augassign", "N = 3\n", "N += 2\nN *= 3\nN -= 1\n_r = N\n", False),
    ("augassign_global", "N = 3\n", "def _g~():\n    global N\n    N += 4\n_g~()\n_r = N\n", False),
    ("import_from", "from mod730 import N\n", "_r = (_T730(N()) is N, N.__name__, N(2).v)\n", False),
    ("import_star", "from mod730 import *\n", "_r = (_T730(N()) is N, N.__name__)\n", False),
    ("forward_ref", "", "def _g~():\n    return (N(4).v, type(N(1)) is N)\nclass N:\n    def __init__(self, v=0):\n"
     "        self.v = v\n_r = _g~()\n", False),
]
TAGS = [c[0] for c in CONSTRUCTS]
MULTI = {"import_from", "import_star"}
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def applicable(con, name):
    tag, d, body, cbody = con
    words = set(WORD.findall(PRELUDE)) | set(WORD.findall(d + body))
    words.discard("N")
    if name in words:
        return False
    if cbody and name.startswith("__") and not name.endswith("__"):
        return False
    return True


def ind(text, k=1):
    return "".join(("    " * k + l) if l.strip() else l for l in text.splitlines(True))


def sub(text, n, i):
    # `N` the name (as a word), `~` the row index
    return re.sub(r"\bN\b", n, text).replace("~", str(i))


def block(con, n, i):
    tag, d, body, _ = con
    return (sub(d, n, i) + "try:\n" + ind(sub(body, n, i))
            + f"except _E730 as _e:\n    _r = ('EXC', _T730(_e).__name__)\n_P730({i}, '{tag}', _R730(_r))\n")


def mod_text(names):
    out = [f"__all__ = {[n for _, n in names]!r}\n"]
    for i, n in names:
        out.append(sub(CLS, n, i))
    return "".join(out)


def program(con, names):
    return PRELUDE + "".join(block(con, n, i) for i, n in names)


def line_of(out, i, tag):
    want = f"{i} {tag} "
    return [l for l in out.splitlines() if l.startswith(want)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", action="append", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--batch", type=int, default=100)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--only", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--names-from")
    ap.add_argument("--constructs", default=",".join(TAGS))
    ap.add_argument("--hosts", default=",".join(g.HOSTS))
    a = ap.parse_args()
    bins = {}
    for b in a.bin:
        lab, rest = b.split("=", 1)
        path, _, fault = rest.partition("@")
        bins[lab] = (path, fault or None)
    labels = list(bins)
    root = Path(a.out).resolve()
    root.mkdir(parents=True, exist_ok=True)

    if a.names_from:
        bundle = Path(a.names_from)
    else:
        d = g.case_dir(root, "names")
        (d / "p.py").write_text(g.program("variable", ["x"], "bundle"))
        rc, _, err = g.run([bins[labels[0]][0], "bundle", "p.py", "-o", "p.bundle.mjs"], d)
        assert rc == 0, err
        bundle = d / "p.bundle.mjs"
    r = subprocess.run(["node", "--expose-internals", str(HERE / "derive_names.cjs"), str(bundle)],
                       capture_output=True, text=True, check=True)
    derived = json.loads(r.stdout)

    def spellable(n):
        return n.isidentifier() and n.isascii() and not keyword.iskeyword(n)

    globals_ = [n for n in derived["globals"] if spellable(n)]
    top = [n for n in derived["toplevel"] if spellable(n) and n not in globals_]
    names = globals_ + sorted(top)
    print(f"names: {len(globals_)} + {len(top)} = {len(names)} (derived from the bundle)")
    if a.limit:
        names = names[: a.limit]
    if a.only:
        keep = set(a.only.split(","))
        names = [n for n in names if n in keep]
    indexed = list(enumerate(names))
    cons = [c for c in CONSTRUCTS if c[0] in a.constructs.split(",")]
    hosts = a.hosts.split(",")

    jobs = []
    for con in cons:
        ns = [(i, n) for i, n in indexed if applicable(con, n)]
        for h in hosts:
            if con[0] in MULTI and h == "run":
                continue
            for k in range(0, len(ns), a.batch):
                jobs.append((con, h, ns[k:k + a.batch], f"{con[0]}-{h}-{k}"))

    def judge(con, h, ns, tag):
        d = g.case_dir(root, tag)
        (d / "p.py").write_text(program(con, ns))
        (d / "mod730.py").write_text(mod_text(ns))
        ref = g.oracle(d)
        res = {}
        for lab, (path, f) in bins.items():
            if con[0] in MULTI and h == "compile":
                g.run([path, "compile", "--target", "js", "--no-dts", "mod730.py", "-o", "mod730.js"], d)
            res[lab] = g.run_host(path, f, h, d)
        rows = {}
        for i, n in ns:
            want = line_of(ref["out"], i, con[0])
            vs, got = {}, {}
            for lab in labels:
                o = res[lab]
                if "refused" in o:
                    vs[lab] = "refused:" + o["refused"]
                    got[lab] = o["refused"]
                else:
                    gl = line_of(o["out"], i, con[0])
                    vs[lab] = "equal" if (gl == want and len(want) == 1) else "differ"
                    got[lab] = gl or (o["exc"] or f"rc={o['rc']}")
            rows[(n, i, con[0], h)] = (vs, want, got)
        whole = {lab: all(res[lab].get(x) == ref.get(x) for x in ("rc", "exc")) for lab in labels}
        return rows, whole, d

    def do(job, depth=0):
        con, h, ns, tag = job
        rows, whole, d = judge(con, h, ns, tag)
        first_bad = (not whole[labels[0]]) or any(vs[labels[0]] != "equal" for vs, _, _ in rows.values())
        other_bad = h == "compile" and any(not whole[lab] for lab in labels[1:])
        if not (first_bad or other_bad) or len(ns) == 1:
            if all(v == "equal" for vs, _, _ in rows.values() for v in vs.values()):
                shutil.rmtree(d, ignore_errors=True)
            return rows
        shutil.rmtree(d, ignore_errors=True)
        # bisect: each half is judged on its own, down to one name per program where it still differs
        mid = len(ns) // 2
        out = do((con, h, ns[:mid], tag + "a"), depth + 1)
        out.update(do((con, h, ns[mid:], tag + "b"), depth + 1))
        return out

    rows = {}
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        for r in ex.map(do, jobs):
            rows.update(r)

    with open(root / "rows.jsonl", "w") as f:
        for key, (vs, want, got) in sorted(rows.items(), key=lambda kv: kv[0][1:]):
            f.write(json.dumps({"row": key, **vs, "cpython": want,
                                **{lab + "_got": got[lab] for lab in labels if vs[lab] != "equal"}}) + "\n")
    print(f"rows: {len(rows)} ({len(names)} names x {len(cons)} constructs x {len(hosts)} hosts, inapplicable cells "
          f"left out)")
    for lab in labels:
        tally = {}
        for vs, _, _ in rows.values():
            tally[vs[lab]] = tally.get(vs[lab], 0) + 1
        print(f"  {lab}: " + ", ".join(f"{k} {v}" for k, v in sorted(tally.items())))
    if len(labels) >= 2:
        a0, a1 = labels[0], labels[1]
        changed = sorted(k for k, (vs, _, _) in rows.items() if vs[a1] == "equal" and vs[a0] != "equal")
        fixed = [k for k, (vs, _, _) in rows.items() if vs[a1] != "equal" and vs[a0] == "equal"]
        print(f"  rows equal on {a1} that are not equal on {a0}: {len(changed)}")
        print(f"  rows not equal on {a1} that are equal on {a0}: {len(fixed)}")
        for k in changed[:40]:
            print("    changed:", k, rows[k][0])
    for lab in labels:
        by = {}
        for k, (vs, _, _) in rows.items():
            if vs[lab] != "equal":
                by.setdefault((k[2], k[3], vs[lab]), []).append(k[0])
        for key, ns in sorted(by.items()):
            print(f"  {lab} not equal {'/'.join(key)}: {len(ns)}: {' '.join(ns[:10])}{' ...' if len(ns) > 10 else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
