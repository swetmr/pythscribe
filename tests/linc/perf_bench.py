#!/usr/bin/env python3
"""LINC: the measuring harness of the perf gate (plans/PLAN_LINC.md §7). It writes the SAMPLES document
`tests/differential/diffkit perf` judges (the class of a row is computed there, never here).

    python3.14 tests/linc/perf_bench.py --main-pyths <main binary> --main-repo <main tree> [--out SAMPLES.json]
                                        [--rounds 9] [--only <regex>]
    python3.14 tests/differential/diffkit perf SAMPLES.json

Each row is one compiled program exporting `bench(n)`; it is compiled by EACH build's compiler against that build's
runtime (the tree's `runtime/src`, the DIFFKIT `compile` lane's rewiring). A sample is one node process: the module is
imported, `bench(n)` is called WARM times, then timed once (process.hrtime). The rounds alternate main, head, main-again
(the A/A band, printed beside each row; it is not part of the SAMPLES document). The result of `bench(n)` must be the
same on both builds (a benchmark that computes something else measures nothing).

sweep18b A54: when the builds disagree, CPython (this interpreter, running the row's own source) is the tiebreaker.
Head wrong (or either build not deterministic) is RED. The base build wrong while head equals CPython is a bug the
release FIXED (v0.2.9's `hasattr([], "append")` was False): that row is printed as BASE-WRONG and left out of the
SAMPLES document (a wrong base times different work), never silently, and never more than half the rows. A base that RAISES where head
and CPython agree is the same case (v0.2.9's dict lookup with a user `__hash__`/`__eq__` raised KeyError); head raising
is always RED.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EXE = "pyths.exe" if sys.platform == "win32" else "pyths"
WARM = 3

# (id, n, source). The §7 rows: a module-attribute hit (static, and through getattr), a builtin method call, hasattr hit
# and miss, a getattr miss with a default, class creation, isinstance, and two real workloads (a Livermore-style
# kernel and the boxed-arithmetic loop, REVIEW B6).
ROWS = [
    ("module_attr_static", 2_000_000, """
import math
def bench(n):
    acc = 0.0
    i = 0
    while i < n:
        acc = acc + math.pi
        i = i + 1
    return acc
"""),
    ("module_call_static", 2_000_000, """
import math
def bench(n):
    acc = 0.0
    i = 0
    while i < n:
        acc = acc + math.sqrt(i)
        i = i + 1
    return acc
"""),
    # a module function the facade exports through the arity wrapper (`math.floor` has a refused bound)
    ("module_call_wrapped", 2_000_000, """
import math
def bench(n):
    acc = 0
    i = 0
    while i < n:
        acc = acc + math.floor(i * 0.5)
        i = i + 1
    return acc
"""),
    ("module_attr_getattr_hit", 300_000, """
import math
def bench(n):
    acc = 0.0
    i = 0
    m = [math][0]
    while i < n:
        acc = acc + getattr(m, "pi")
        i = i + 1
    return acc
"""),
    ("list_method_call", 2_000_000, """
def bench(n):
    xs = []
    i = 0
    while i < n:
        xs.append(i)
        i = i + 1
    return len(xs)
"""),
    ("list_method_untyped", 1_000_000, """
def push(xs, v):
    xs.append(v)
def bench(n):
    xs = []
    i = 0
    while i < n:
        push(xs, i)
        i = i + 1
    return len(xs)
"""),
    ("hasattr_hit", 300_000, """
def bench(n):
    xs = [1]
    c = 0
    i = 0
    while i < n:
        if hasattr(xs, "append"):
            c = c + 1
        i = i + 1
    return c
"""),
    ("hasattr_miss", 50_000, """
def bench(n):
    xs = [1]
    c = 0
    i = 0
    while i < n:
        if not hasattr(xs, "no_such_name"):
            c = c + 1
        i = i + 1
    return c
"""),
    ("getattr_miss_default", 50_000, """
def bench(n):
    xs = [1]
    c = 0
    i = 0
    while i < n:
        c = c + getattr(xs, "no_such_name", 1)
        i = i + 1
    return c
"""),
    ("user_attr_read", 2_000_000, """
class P:
    def __init__(self):
        self.x = 1
def bench(n):
    p = P()
    c = 0
    i = 0
    while i < n:
        c = c + p.x
        i = i + 1
    return c
"""),
    ("user_getattr_hit", 300_000, """
class P:
    def __init__(self):
        self.x = 1
def bench(n):
    p = P()
    c = 0
    i = 0
    while i < n:
        c = c + getattr(p, "x")
        i = i + 1
    return c
"""),
    ("class_creation", 20_000, """
def bench(n):
    c = 0
    i = 0
    while i < n:
        class C:
            def f(self):
                return 1
        c = c + C().f()
        i = i + 1
    return c
"""),
    ("isinstance", 2_000_000, """
def bench(n):
    xs = [1, "a", 2.5]
    c = 0
    i = 0
    while i < n:
        if isinstance(xs[i % 3], int):
            c = c + 1
        i = i + 1
    return c
"""),
    ("type_and_repr_of_values", 300_000, """
def bench(n):
    xs = [1, "a", 2.5, [1], (1, 2), {"a": 1}]
    c = 0
    i = 0
    while i < n:
        v = xs[i % 6]
        c = c + len(repr(v)) + len(type(v).__name__)
        i = i + 1
    return c
"""),
    ("str_and_bytes_ctor", 500_000, """
def bench(n):
    c = 0
    i = 0
    while i < n:
        c = c + len(str(i)) + len(bytes(3))
        i = i + 1
    return c
"""),
    ("generator_next", 1_000_000, """
def gen(n):
    i = 0
    while i < n:
        yield i
        i = i + 1
def bench(n):
    c = 0
    for v in gen(n):
        c = c + v
    return c
"""),
    ("any_all", 200_000, """
def bench(n):
    xs = [1, 2, 3, 4, 5, 6, 7, 8]
    c = 0
    i = 0
    while i < n:
        if all(xs) and any(xs):
            c = c + 1
        i = i + 1
    return c
"""),
    ("workload_livermore_k1", 200, """
def bench(loops):
    n = 1001
    x = [0.0] * n
    y = [0.01 * i for i in range(n)]
    z = [0.02 * i for i in range(n + 11)]
    q = 0.5
    r = 0.25
    t = 0.125
    l = 0
    while l < loops:
        k = 0
        while k < n - 1:
            x[k] = q + y[k] * (r * z[k + 10] + t * z[k + 11])
            k = k + 1
        l = l + 1
    return x[500]
"""),
    ("workload_boxed_arith", 3_000_000, """
def bench(n):
    acc = 0.0
    i = 0
    while i < n:
        acc = acc + 1.0
        i = i + 1
    return acc
"""),
    # linc5 (#543): every lowering the live dict view changes, on a plain-object dict (small / 1000 keys) and on a
    # Map-backed one, plus the dict write authorities that now report to a live iterator, and min / max (one pass)
    ("view_items_loop_small", 400_000, """
def bench(n):
    d = {'a': 1, 'b': 2, 'c': 3, 'd': 4, 'e': 5, 'f': 6, 'g': 7, 'h': 8}
    acc = 0
    i = 0
    while i < n:
        for k, v in d.items():
            acc = acc + v
        i = i + 1
    return acc
"""),
    ("view_items_loop_1000", 2_000, """
def bench(n):
    d = {}
    j = 0
    while j < 1000:
        d['k' + str(j)] = j
        j = j + 1
    acc = 0
    i = 0
    while i < n:
        for k, v in d.items():
            acc = acc + v
        i = i + 1
    return acc
"""),
    ("view_items_loop_map", 2_000, """
def bench(n):
    d = {}
    j = 0
    while j < 1000:
        d[j] = j
        j = j + 1
    acc = 0
    i = 0
    while i < n:
        for k, v in d.items():
            acc = acc + v
        i = i + 1
    return acc
"""),
    ("view_keys_loop_update", 2_000, """
def bench(n):
    d = {}
    j = 0
    while j < 1000:
        d['k' + str(j)] = j
        j = j + 1
    i = 0
    while i < n:
        for k in d.keys():
            d[k] = d[k] + 1
        i = i + 1
    return d['k7']
"""),
    # linc8: the ported dict / set core on protocol keys (a table: insert, lookup, delete, setdefault, merge) and a loop
    # over an itertools object (the loop authority's standard-library check on every loop; main closes a held one at a
    # `break`, so the row loops to the end: the result is the same on both builds)
    ("proto_dict_ops", 20_000, """
class P:
    def __init__(self, n):
        self.n = n
    def __hash__(self):
        return self.n % 7
    def __eq__(self, o):
        return isinstance(o, P) and o.n == self.n
def bench(n):
    keys = [P(j) for j in range(16)]
    acc = 0
    i = 0
    while i < n:
        d = {}
        for k in keys:
            d[k] = k.n
        for k in keys:
            acc = acc + d[k]
        d.setdefault(keys[3], 0)
        del d[keys[5]]
        e = dict(d)
        acc = acc + len(e)
        i = i + 1
    return acc
"""),
    ("proto_set_ops", 20_000, """
class P:
    def __init__(self, n):
        self.n = n
    def __hash__(self):
        return self.n % 7
    def __eq__(self, o):
        return isinstance(o, P) and o.n == self.n
def bench(n):
    keys = [P(j) for j in range(16)]
    acc = 0
    i = 0
    while i < n:
        s = set()
        for k in keys:
            s.add(k)
        for k in keys:
            if k in s:
                acc = acc + 1
        s.discard(keys[2])
        t = frozenset(s)
        s |= t
        acc = acc + len(s)
        i = i + 1
    return acc
"""),
    # equal-but-distinct keys through the probe path: insert N custom keys (hash = i % M, equality by value), retrieve
    # each through a NEW equal key, delete every third, insert N/4 more (every lookup compares along a collision chain)
    ("probe_400_distinct", 8, """
class K:
    def __init__(self, i):
        self.i = i
    def __hash__(self):
        return self.i % 23
    def __eq__(self, o):
        return self.i == o.i
def run(n, m):
    d = {}
    for i in range(n):
        d[K(i)] = i
    tot = 0
    for i in range(n):
        tot += d[K(i)]
    for i in range(0, n, 3):
        del d[K(i)]
    for i in range(n, n + n // 4):
        d[K(i)] = i
    return tot + len(d)
def bench(n):
    acc = 0
    i = 0
    while i < n:
        acc = acc + run(400, 23)
        i = i + 1
    return acc
"""),
    ("probe_4000_distinct", 2, """
class K:
    def __init__(self, i):
        self.i = i
    def __hash__(self):
        return self.i % 97
    def __eq__(self, o):
        return self.i == o.i
def run(n):
    d = {}
    for i in range(n):
        d[K(i)] = i
    tot = 0
    for i in range(n):
        tot += d[K(i)]
    for i in range(0, n, 3):
        del d[K(i)]
    for i in range(n, n + n // 4):
        d[K(i)] = i
    return tot + len(d)
def bench(n):
    acc = 0
    i = 0
    while i < n:
        acc = acc + run(4000)
        i = i + 1
    return acc
"""),
    ("probe_set_400_distinct", 8, """
class K:
    def __init__(self, i):
        self.i = i
    def __hash__(self):
        return self.i % 23
    def __eq__(self, o):
        return self.i == o.i
def run(n):
    s = set()
    for i in range(n):
        s.add(K(i))
    tot = 0
    for i in range(n):
        if K(i) in s:
            tot += i
    for i in range(0, n, 3):
        s.discard(K(i))
    for i in range(n, n + n // 4):
        s.add(K(i))
    return tot + len(s)
def bench(n):
    acc = 0
    i = 0
    while i < n:
        acc = acc + run(400)
        i = i + 1
    return acc
"""),
    ("itertools_held_loop", 100_000, """
import itertools
def bench(n):
    acc = 0
    i = 0
    while i < n:
        it = itertools.chain([1, 2, 3], [4, 5])
        for x in it:
            acc = acc + x
        i = i + 1
    return acc
"""),
    ("view_values_sum", 200_000, """
def bench(n):
    d = {'a': 1, 'b': 2, 'c': 3, 'd': 4, 'e': 5, 'f': 6, 'g': 7, 'h': 8}
    acc = 0
    i = 0
    while i < n:
        acc = acc + sum(d.values())
        i = i + 1
    return acc
"""),
    ("view_values_comp", 200_000, """
def bench(n):
    d = {'a': 1, 'b': 2, 'c': 3, 'd': 4, 'e': 5, 'f': 6, 'g': 7, 'h': 8}
    acc = 0
    i = 0
    while i < n:
        acc = acc + len([v for v in d.values() if v > 3])
        i = i + 1
    return acc
"""),
    ("view_keys_in", 1_000_000, """
def bench(n):
    d = {'a': 1, 'b': 2, 'c': 3, 'd': 4, 'e': 5, 'f': 6, 'g': 7, 'h': 8}
    acc = 0
    i = 0
    while i < n:
        if 'g' in d.keys():
            acc = acc + 1
        i = i + 1
    return acc
"""),
    ("view_list_sorted", 200_000, """
def bench(n):
    d = {'a': 1, 'b': 2, 'c': 3, 'd': 4, 'e': 5, 'f': 6, 'g': 7, 'h': 8}
    acc = 0
    i = 0
    while i < n:
        acc = acc + len(list(d.keys())) + len(sorted(d.values()))
        i = i + 1
    return acc
"""),
    ("dict_write_delete", 300_000, """
def bench(n):
    d = {'a': 1}
    i = 0
    while i < n:
        d['x'] = i
        d['y'] = i
        del d['x']
        d.pop('y')
        i = i + 1
    return len(d)
"""),
    ("dict_write_in_loop", 100_000, """
def bench(n):
    d = {'a': 1, 'b': 2, 'c': 3, 'd': 4}
    out = {}
    i = 0
    while i < n:
        for k, v in d.items():
            out[k + str(i % 50)] = v
        i = i + 1
    return len(out)
"""),
    ("minmax_list", 100_000, """
def bench(n):
    xs = [5, 3, 9, 1, 7, 2, 8, 6, 4, 0, 15, 13, 19, 11, 17, 12, 18, 16, 14, 10]
    acc = 0
    i = 0
    while i < n:
        acc = acc + max(xs) - min(xs) + max(xs, key=lambda v: -v)
        i = i + 1
    return acc
"""),
]

DRIVER = """
import { pathToFileURL } from "node:url";
const [mod, n, warm] = process.argv.slice(2);
const m = await import(pathToFileURL(mod).href);
let r;
for (let i = 0; i < Number(warm); i++) r = m.bench(Number(n));
const t0 = process.hrtime.bigint();
r = m.bench(Number(n));
const t1 = process.hrtime.bigint();
process.stdout.write(JSON.stringify({ ns: Number(t1 - t0), result: String(r) }));
"""


def build(td: Path, tag: str, pyths: Path, repo: Path, rid: str, src: str) -> Path:
    d = td / tag / rid
    d.mkdir(parents=True)
    (d / "bench.ps").write_text(src.lstrip("\n"), encoding="utf-8")
    p = subprocess.run([str(pyths), "compile", str(d / "bench.ps")], capture_output=True, text=True, cwd=d)
    if p.returncode != 0:
        raise SystemExit(f"[linc-perf] RED: {rid} does not compile on {tag}: {(p.stderr + p.stdout).strip()[:300]}")
    out = d / "bench.run.mjs"
    p = subprocess.run(["node", str(REPO / "tests" / "differential" / "rewire.mjs"), str(d / "bench.js"), str(out),
                        str(repo)], capture_output=True, text=True, cwd=d)
    if p.returncode != 0:
        raise SystemExit(f"[linc-perf] RED: rewire failed for {rid} on {tag}: {p.stderr.strip()[:300]}")
    return out


RAISED = "<raised>"  # sweep18b A54: a build whose bench(n) throws; CPython then decides which build is wrong


def sample(driver: Path, mod: Path, n: int, errors: dict | None = None) -> tuple[float, str]:
    p = subprocess.run(["node", str(driver), str(mod), str(n), str(WARM)], capture_output=True, text=True)
    if p.returncode != 0:
        if errors is None:
            raise SystemExit(f"[linc-perf] RED: {mod} failed: {p.stderr.strip()[-400:]}")
        errors.setdefault(str(mod), p.stderr.strip()[-400:])
        return float("nan"), RAISED
    doc = json.loads(p.stdout)
    return float(doc["ns"]), doc["result"]


def cpython_result(src: str, n: int) -> str:
    """bench(n) under CPython, in the driver's `String(r)` spelling (JS prints booleans lower-case)."""
    ns: dict = {"__name__": "linc_perf_row"}
    exec(compile(src, "<linc-perf row>", "exec"), ns)
    r = ns["bench"](n)
    if isinstance(r, bool):
        return "true" if r else "false"
    return str(r)


def same_value(js: str, py: str) -> bool:
    if js == py:
        return True
    try:
        return float(js) == float(py)
    except ValueError:
        return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--main-pyths", required=True)
    ap.add_argument("--main-repo", required=True)
    ap.add_argument("--pyths", default=str(REPO / "target" / "release" / EXE))
    ap.add_argument("--repo", default=str(REPO))
    ap.add_argument("--out", default="linc_perf_samples.json")
    ap.add_argument("--aa-out", help="also write the A/A samples (main against main-again), as a SAMPLES document "
                                     "of the same schema: `diffkit perf` judges the noise band the same way")
    ap.add_argument("--rounds", type=int, default=9)
    ap.add_argument("--only", default=".")
    a = ap.parse_args(argv)
    if a.rounds < 9:
        raise SystemExit("[linc-perf] RED: fewer than 9 rounds proves nothing")
    rows = [r for r in ROWS if re.search(a.only, r[0])]
    if not rows:
        raise SystemExit("[linc-perf] RED: zero rows selected")
    doc = {"rows": []}
    aa = {"rows": []}
    base_wrong: list[str] = []
    with tempfile.TemporaryDirectory(prefix="linc-perf-") as td:
        td = Path(td)
        driver = td / "driver.mjs"
        driver.write_text(DRIVER, encoding="utf-8")
        for rid, n, src in rows:
            m = build(td, "main", Path(a.main_pyths), Path(a.main_repo), rid, src)
            h = build(td, "head", Path(a.pyths), Path(a.repo), rid, src)
            main_ns, head_ns, main2_ns = [], [], []
            results = {"main": set(), "head": set()}
            errors: dict = {}
            for i in range(a.rounds):
                order = [("main", m, main_ns), ("head", h, head_ns), ("main2", m, main2_ns)]
                order = order[i % 3:] + order[:i % 3]  # rotated: no arm always runs first
                for tag, mod, acc in order:
                    ns, res = sample(driver, mod, n, errors)
                    acc.append(ns)
                    results["head" if tag == "head" else "main"].add(res)
            if len(results["main"]) != 1 or len(results["head"]) != 1:
                raise SystemExit(f"[linc-perf] RED: {rid} is not deterministic within a build: "
                                 f"main {sorted(results['main'])}, head {sorted(results['head'])}")
            (base_res,), (head_res,) = results["main"], results["head"]
            if base_res == head_res == RAISED:
                raise SystemExit(f"[linc-perf] RED: {rid} raises on both builds:"
                                 + "".join(f"\n  {m}: {e}" for m, e in errors.items()))
            if base_res != head_res:
                ref = cpython_result(src, n)
                if head_res == RAISED or not same_value(head_res, ref):
                    raise SystemExit(f"[linc-perf] RED: {rid} computes different results across builds: "
                                     f"base {base_res!r}, head {head_res!r}, CPython {ref!r}"
                                     + "".join(f"\n  {m}: {e}" for m, e in errors.items()))
                err = next(iter(errors.values()), "")
                line = next((x for x in err.splitlines() if "Error" in x), err[:160])
                why = f"raises ({line.strip()[:160]})" if base_res == RAISED else f"computes {base_res!r}"
                print(f"[linc-perf] BASE-WRONG: {rid}: the base build {why}; head and CPython compute "
                      f"{ref!r}; not timed (a wrong base times different work)")
                base_wrong.append(rid)
                continue
            med = statistics.median
            print(f"[linc-perf] {rid}: main {med(main_ns) / n:.1f} ns/op, head/main {med(head_ns) / med(main_ns):.4f}, "
                  f"A/A (main2/main) {med(main2_ns) / med(main_ns):.4f}")
            doc["rows"].append({"id": rid, "ops": n, "main_ns": main_ns, "head_ns": head_ns})
            aa["rows"].append({"id": rid, "ops": n, "main_ns": main_ns, "head_ns": main2_ns})
    if 2 * len(base_wrong) > len(rows):
        raise SystemExit(f"[linc-perf] RED: {len(base_wrong)}/{len(rows)} rows have a wrong base; the gate would "
                         f"time too little: {base_wrong}")
    Path(a.out).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    if a.aa_out:
        Path(a.aa_out).write_text(json.dumps(aa, indent=1) + "\n", encoding="utf-8")
    print(f"[linc-perf] wrote {a.out}: {len(doc['rows'])} rows x {a.rounds} rounds; judge it with `diffkit perf {a.out}`")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
