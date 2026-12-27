#!/usr/bin/env python3
"""#730 r5: every JS-global spelling the inline runtime reads (inline_runtime_globals.txt, generated from the bundle)
as a module-level FUNCTION, beside one feature program per standard-library module the compiler admits
(linc_table.rs M, M_EXTRA, M_FROM_ONLY) and per language feature with its own emitted helper or template.

One program per (feature, name): `def <name>(*a): return 'fn'`, the feature's lines, `print(<name>())`. Each runs
under CPython (PYTHS_ORACLE_PYTHON) and under `pyths run` and `pyths bundle` + node for every --bin; a row is
`equal` (stdout, last exception line and exit code as CPython's), `refused:<key>` (the compile failed with that key)
or `differ`.
usage: gen_sweep_r5.py --bin LABEL=PATH ... --out DIR [--jobs N] [--names a,b] [--features a,b]
"""
import argparse
import concurrent.futures as cf
import json
import os
import pathlib
import re
import subprocess

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
NAMES = [l for l in (REPO / "crates/pyths_codegen_js/src/inline_runtime_globals.txt").read_text().split("\n")
         if l and not l.startswith("#")]
F = {
    # standard-library modules (linc_table M / M_EXTRA / M_FROM_ONLY)
    "bisect": "import bisect\nprint(bisect.bisect([1, 3, 5], 4))\n",
    "cmath": "import cmath\nprint(cmath.sqrt(-4))\n",
    "collections": "from collections import Counter, deque, OrderedDict, defaultdict\nprint(Counter('abca').most_common(1), list(deque([1, 2], maxlen=1)))\nd = defaultdict(list); d['a'].append(1); print(dict(d), OrderedDict(a=1))\n",
    "copy": "import copy\nx = [[1], 2]\ny = copy.deepcopy(x); y[0].append(3); print(x, y)\n",
    "datetime": "import datetime\nprint(datetime.date(2024, 1, 31) + datetime.timedelta(days=1))\n",
    "decimal": "from decimal import Decimal\nprint(Decimal('1.10') + Decimal('2.205'))\n",
    "fractions": "from fractions import Fraction\nprint(Fraction(1, 3) + Fraction(1, 6))\n",
    "functools": "import functools\nprint(functools.reduce(lambda a, b: a * b, [1, 2, 3, 4]))\n@functools.lru_cache\ndef fib(n):\n    return n if n < 2 else fib(n - 1) + fib(n - 2)\nprint(fib(20))\n",
    "heapq": "import heapq\nh = [5, 1, 3]\nheapq.heapify(h)\nprint(heapq.heappop(h), h)\n",
    "itertools": "import itertools\nprint(list(itertools.permutations('ab')), list(itertools.accumulate([1, 2, 3])))\n",
    "json": "import json\nprint(json.dumps({'a': [1, 2.5, None]}), json.loads('[1, {\"b\": 2}]'))\n",
    "math": "import math\nprint(math.floor(2.5), math.inf, -math.inf, math.isnan(math.nan))\n",
    "operator": "import operator\nprint(operator.itemgetter(1)([1, 2]), operator.add(1, 2))\n",
    "random": "import random\nrandom.seed(1)\nprint(random.randint(1, 100))\n",
    "re": "import re\nprint(re.findall(r'\\d+', 'a1b22c333'), re.sub('a', 'b', 'aaa'))\n",
    "string": "import string\nprint(string.ascii_lowercase[:3], string.Template('$x').substitute(x=1))\n",
    "sys": "import sys\nprint(sys.maxsize > 0)\n",
    "types": "import types\nprint(types.SimpleNamespace(a=1))\n",
    "unicodedata": "import unicodedata\nprint(unicodedata.name('a'))\n",
    "asyncio": "import asyncio\nasync def g():\n    await asyncio.sleep(0)\n    return 3\nprint(asyncio.run(g()))\n",
    "importlib": "from importlib import import_module\ndef later(n):\n    return import_module(n)\nprint('ok')\n",
    "importlib_call": "from importlib import import_module\nm = import_module('math')\nprint(m.floor(1.5))\n",
    "future": "from __future__ import annotations\ndef f(x: int) -> int:\n    return x\nprint(f(1))\n",
    "dataclasses": "from dataclasses import dataclass, field\n@dataclass\nclass P:\n    x: int\n    y: list = field(default_factory=list)\nprint(P(1))\n",
    "typing": "from typing import Optional, List\ndef f(x: Optional[List[int]] = None) -> int:\n    return len(x or [])\nprint(f([1]))\n",
    # language features with their own helper or template
    "generators": "def gen():\n    yield 1\n    yield from [2, 3]\nprint(list(gen()))\n",
    "async_gen": "import asyncio\nasync def ag():\n    yield 1\n    yield 2\nasync def main():\n    print([x async for x in ag()])\nasyncio.run(main())\n",
    "async_with": "import asyncio\nclass C:\n    async def __aenter__(self):\n        return 1\n    async def __aexit__(self, *a):\n        return False\nasync def main():\n    async with C() as c:\n        print(c)\nasyncio.run(main())\n",
    "exceptions": "try:\n    {}['k']\nexcept KeyError as e:\n    print('KeyError', e)\ntry:\n    raise ValueError('v') from None\nexcept ValueError as e:\n    print(e)\nfinally:\n    print('fin')\n",
    "except_star": "try:\n    raise ExceptionGroup('g', [ValueError(1), TypeError(2)])\nexcept* ValueError as e:\n    print('V', len(e.exceptions))\nexcept* TypeError as e:\n    print('T', len(e.exceptions))\n",
    "classes": "class A:\n    '''doc'''\n    k = 1\n    def __init__(self, v):\n        self.v = v\n    @property\n    def p(self):\n        '''pd'''\n        return self.v\n    @staticmethod\n    def s():\n        return 2\n    @classmethod\n    def c(cls):\n        return cls.k\n    def __repr__(self):\n        return f'A({self.v})'\nclass B(A):\n    def __init__(self):\n        super().__init__(5)\nprint(B(), B().p, A.s(), A.c(), A.p.__doc__, isinstance(B(), A))\n",
    "match": "class Pt:\n    __match_args__ = ('x',)\n    def __init__(self, x):\n        self.x = x\nfor v in [Pt(1), [1, 2], {'k': 3}, 'z']:\n    match v:\n        case Pt(x=1):\n            print('pt')\n        case [a, *rest]:\n            print('seq', a, rest)\n        case {'k': k}:\n            print('map', k)\n        case _:\n            print('other')\n",
    "strings": "s = 'Hello'\nprint(s.upper(), s[::-1], s.split('l'), f'{3.14159:.2f}|{42:>5}|{s!r}', '%s-%d' % ('a', 1), s.encode())\n",
    "bytes": "b = b'abc'\nprint(b[0], b.hex(), bytearray(b'x') + b'y', bytes(range(3)))\n",
    "containers": "d = {'b': 2, 'a': 1}\nprint(sorted(d), {1, 2} | {3}, tuple(reversed([1, 2])), [x * x for x in range(4) if x % 2], {k: v for k, v in d.items()})\n",
    "numbers": "print(7 // 2, -7 % 3, 2 ** 100, divmod(7, 2), round(2.675, 2), str(1.5), 1e999, -1e999, 10 / 4, complex(1, 2) * 2, int('12'), float('nan') != float('nan'))\n",
    "closures": "def outer():\n    n = 0\n    def inc():\n        nonlocal n\n        n += 1\n        return n\n    return inc\ni = outer(); i(); print(i())\nG = 1\ndef setg():\n    global G\n    G = 2\nsetg(); print(G)\n",
    "with": "class Cm:\n    def __enter__(self):\n        return 'in'\n    def __exit__(self, *a):\n        print('out')\n        return False\nwith Cm() as c:\n    print(c)\n",
    "assert": "try:\n    assert 1 == 2, 'msg'\nexcept AssertionError as e:\n    print('AE', e)\n",
    "args": "def f(a, /, b, *args, c=3, **kw):\n    return (a, b, args, c, kw)\nprint(f(1, 2, 3, c=4, d=5), f(*[1, 2], **{'c': 0}))\n",
    "slices": "x = list(range(10))\nx[2:5] = ['a']\ndel x[::3]\nprint(x, x[-2:], 'abcdef'[1:5:2])\n",
    "walrus_comp": "print([y for x in range(5) if (y := x * 2) > 4], any(v > 3 for v in [1, 5]))\n",
    "lambda_sort": "people = [('b', 2), ('a', 2), ('c', 1)]\nprint(sorted(people, key=lambda p: (p[1], p[0])), max([3, 1, 2]), min('bca'))\n",
    "enum_like": "class Color:\n    RED = 1\n    GREEN = 2\nprint([k for k in vars(Color) if not k.startswith('_')], getattr(Color, 'RED'), hasattr(Color, 'BLUE'))\n",
    "dunder": "class V:\n    def __init__(self, x):\n        self.x = x\n    def __add__(self, o):\n        return V(self.x + o.x)\n    def __eq__(self, o):\n        return self.x == o.x\n    def __hash__(self):\n        return hash(self.x)\n    def __len__(self):\n        return self.x\n    def __iter__(self):\n        return iter(range(self.x))\nprint((V(1) + V(2)).x, V(1) == V(1), len(V(3)), list(V(2)), len({V(1), V(1)}))\n",
    "inf_const": "x = (1e999, -1e999, 2.0)\nprint(x, float('inf') in x)\n",
}


def program(feature, name):
    return f"def {name}(*a):\n    return 'fn'\n\n{F[feature]}print({name}())\n"


ANSI = re.compile(r"\x1b\[[0-9;]*m")


def norm(out, rc):
    out = ANSI.sub("", out)
    lines = [l for l in out.splitlines() if not l.startswith("  ") and not l.startswith("Traceback")]
    return "\n".join(lines) + f"\nrc={rc}"


def run(cmd, cwd):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=120,
                           env={**os.environ, "PYTHS_NO_CACHE": "1"})
        return p
    except subprocess.TimeoutExpired:
        return None


def one(args, d, feature, name, bins):
    w = d / f"{feature}__{name}"
    w.mkdir(parents=True, exist_ok=True)
    (w / "p.py").write_text(program(feature, name), "utf-8")
    nm = w / "node_modules"
    if not nm.exists():
        nm.mkdir()
        (nm / "pyths-runtime").symlink_to(REPO / "runtime")
    py = run([os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14"), "p.py"], w)
    want = norm(py.stdout + py.stderr, py.returncode) if py else "TIMEOUT"
    res = {"feature": feature, "name": name}
    for label, b in bins:
        for host in ("run", "bundle"):
            if host == "run":
                p = run([b, "run", "p.py"], w)
            else:
                (w / "b.mjs").unlink(missing_ok=True)
                c = run([b, "bundle", "p.py", "-o", "b.mjs"], w)
                p = c if (c is None or c.returncode != 0) else run(["node", "b.mjs"], w)
            if p is None:
                v = "differ:TIMEOUT"
            else:
                key = re.search(r"\b([A-Z][A-Z0-9_]*(?::[A-Za-z0-9_./$-]+)+)", p.stderr or "")
                got = norm(p.stdout, p.returncode)
                err_last = [ANSI.sub("", l) for l in (p.stderr or "").splitlines() if l.strip()]
                if got.split("\nrc=")[0] == want.split("\nrc=")[0] and p.returncode == (py.returncode if py else -1):
                    v = "equal"
                elif p.returncode != 0 and key and "error: " in (p.stderr or "") and not p.stdout:
                    v = "refused:" + key.group(1)
                else:
                    v = "differ:" + (got.replace("\n", "|")[-80:] + "|" + (err_last[-1][:80] if err_last else ""))
            res[f"{label}/{host}"] = v
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", action="append", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--names", default="")
    ap.add_argument("--features", default="")
    a = ap.parse_args()
    bins = [tuple(b.split("=", 1)) for b in a.bin]
    names = a.names.split(",") if a.names else NAMES
    feats = a.features.split(",") if a.features else list(F)
    d = pathlib.Path(a.out)
    d.mkdir(parents=True, exist_ok=True)
    print(f"names {len(names)} (inline_runtime_globals.txt) x features {len(feats)} = {len(names) * len(feats)} programs",
          flush=True)
    with open(d / "rows.jsonl", "w") as out, cf.ThreadPoolExecutor(a.jobs) as ex:
        futs = [ex.submit(one, a, d, f, n, bins) for f in feats for n in names]
        for k, fu in enumerate(cf.as_completed(futs)):
            out.write(json.dumps(fu.result()) + "\n")
            if k % 200 == 0:
                print(f"{k}/{len(futs)}", flush=True)


if __name__ == "__main__":
    main()
