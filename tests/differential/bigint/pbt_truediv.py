#!/usr/bin/env python3
"""V-B3: I4 correctly rounded int true division, PBT over band PAIRS vs CPython, on every lane.

    PYTHS_ORACLE_PYTHON="py -3.14" python tests/differential/bigint/pbt_truediv.py
        [--n 100000] [--bands 53,54,...] [--lanes js,pkg] [--mutant NAME] [--json out.json]

Generator (Hypothesis, derandomized, no database; seed + counts recorded in the report, T8):
  * per band k in BANDS a POOL of 96 magnitudes in [1, 2**k] (Hypothesis `integers`, plus the
    boundary values 2**k, 2**k - 1, 2**(k-1) + 1, 2**53 +- 1), embedded as hex;
  * EDGE pairs: exact round-half ties (m * b, 2 * b) with m odd 54-bit, the near-ties (+-1),
    the overflow edge (quotients at and around 2**1024), the underflow / subnormal edge (1 / 2**1074,
    1 / 2**1075, ...), and the zero divisor;
  * per band PAIR (k1, k2) the program itself draws N pairs from the two pools with a seeded
    Park-Miller stream (identical under CPython and pyths): shifts, xor noise, both signs, and a bool
    operand on either side (r2 obligation), so the inputs are the same on both sides by construction.
Each pair prints repr(a / b) (or the exception type + message); every 50th pair (non-bool) also
prints float(Fraction(a, b)) and operator.truediv(a, b) (the sibling sinks). A boundary program
pins the rows that are NOT I4 sinks (int ** negative int, mixed int/float `/`).

Lanes: js (`pyths run`, the inline mirror) and pkg (`pyths compile` + node on runtime/src). The npm
js+wasm twin lane and the pip engine lane are the `twin` leg (--lanes twin,pip): i64 pairs in
(2**53, 2**63) through `def f(a: int, b: int) -> float: return a / b`, auto-routed to WASM.

Paired negative controls (--mutant, each must go RED; the pkg lane runs on a patched runtime copy,
the twin lane on a patched glue):
  naive      the authority computes Number(a) / Number(b)          -> the band rows RED (a)
  twinnaive  the npm twin divides converted operands                -> the twin rows RED (b)
  powauth    `int ** negative int` routed through the authority     -> the boundary rows RED (e)
  floatauth  the authority applied to a float operand               -> the r2 mixed rows RED
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lanes as L  # noqa: E402

BANDS = [53, 54, 63, 64, 120, 1024, 1100, 4000]
SEED = 20261018
SCRATCH = L.REPO / "target" / "bigint_pbt_truediv"


def gen_pools_and_edges():
    from hypothesis import given, settings, strategies as st, HealthCheck

    pools = {}
    for k in BANDS:
        got = []

        @settings(max_examples=88, derandomize=True, database=None, deadline=None,
                  suppress_health_check=list(HealthCheck))
        @given(st.integers(min_value=1, max_value=2**k))
        def collect(v):
            got.append(v)

        collect()
        fixed = [2**k, 2**k - 1, 2**(k - 1) + 1, 2**53 + 1, 2**53 - 1, 2**53, 3, 1]
        vals = list(dict.fromkeys(fixed + got))[:96]
        pools[k] = vals
    edges = []

    @settings(max_examples=300, derandomize=True, database=None, deadline=None,
              suppress_health_check=list(HealthCheck))
    @given(st.integers(min_value=2**53, max_value=2**54 - 1), st.integers(min_value=1, max_value=2**200),
           st.integers(min_value=0, max_value=64))
    def ties(m, b, e):
        m |= 1  # odd 54-bit significand: m / 2 is exactly halfway between two doubles
        b2 = b << e
        edges.append((m * b2, 2 * b2))
        edges.append((m * b2 + 1, 2 * b2))
        edges.append((m * b2 - 1, 2 * b2))

    ties()
    top = 2**1024
    for b in (1, 3, 2**60 + 1, 10**30):
        for a in (top - 2**970, top - 2**971, top - 2**971 - 1, top - 2**970 - 1, top, top + 1):
            edges.append((a * b, b))
    for d in (2**1074, 2**1075, 2**1075 - 1, 2**1075 + 1, 2**1076, 3 * 2**1073, 2**1100, 10**400):
        edges.append((1, d))
        edges.append((-1, d))
        edges.append((2**60 + 7, d * 2**60))
    # the authority's normal/subnormal path switch (an estimated bit-length difference near -1018)
    for k in range(1015, 1026):
        edges.append((1, 2**k))
        edges.append((1, 2**k - 1))
        edges.append((2**60 + 7, 2**(k + 60) + 3))
        edges.append((3, 2**k + 1))
    edges.append((10**400, 0))
    edges.append((0, -(2**60)))
    edges.append((0, 2**60))
    return pools, edges


PRELUDE = '''import operator
from fractions import Fraction
def show(f):
    try:
        return repr(f())
    except (OverflowError, ZeroDivisionError) as e:
        return type(e).__name__ + ": " + str(e)
seed = {seed}
def rnd():
    global seed
    seed = (seed * 48271) % 2147483647
    return seed
'''


def band_program(k1, k2, pools, n, seed):
    pa = ", ".join(f'"{v:x}"' for v in pools[k1])
    pb = ", ".join(f'"{v:x}"' for v in pools[k2])
    return PRELUDE.format(seed=seed) + f'''PA = [int(h, 16) for h in [{pa}]]
PB = [int(h, 16) for h in [{pb}]]
for i in range({n}):
    a = (PA[rnd() % {len(pools[k1])}] >> (rnd() % 8)) ^ (rnd() % 1024)
    b = (PB[rnd() % {len(pools[k2])}] >> (rnd() % 8)) ^ (rnd() % 1024)
    # `0 - x`, not `-x`: a JS `-0` int is the separate #569 class (pinned under #569, not I4)
    if rnd() % 2 == 1:
        a = 0 - a
    if rnd() % 2 == 1:
        b = 0 - b
    if b == 0:
        b = 1
    kind = rnd() % 64
    if kind == 0:
        a = True
    elif kind == 1:
        b = True
    line = show(lambda: a / b)
    if i % 50 == 0 and kind > 1:
        line = line + " | " + show(lambda: float(Fraction(a, b))) + " | " + show(lambda: operator.truediv(a, b))
    print(line)
'''


def edge_program(edges):
    rows = ", ".join(f'("{a:x}", "{b:x}")' for a, b in edges)
    return PRELUDE.format(seed=1) + f'''E = [(int(x, 16), int(y, 16)) for (x, y) in [{rows}]]
for (a, b) in E:
    for (sa, sb) in [(1, 1), (-1, 1), (1, -1)]:
        x = a * sa
        y = b * sb
        line = show(lambda: x / y)
        if y != 0:
            line = line + " | " + show(lambda: float(Fraction(x, y))) + " | " + show(lambda: operator.truediv(x, y))
        print(line)
'''


# Rows that are NOT I4 sinks (requirements §2.1, validation r2 obligations): they keep CPython's
# convert-to-float-first behaviour, which matches on main.
BOUNDARY = PRELUDE.format(seed=1) + '''print(show(lambda: (10**400) ** -1))
print(show(lambda: (2**53 + 1) ** -1))
print(show(lambda: (2**53 + 1) ** -2))
print(show(lambda: Fraction(1, 3) / 0.5))
print(show(lambda: (2**53 + 1) / 1.0))
print(show(lambda: (2**53 + 1) / 2.0))
print(show(lambda: 10**400 / 2.5))
print(show(lambda: 1.0 / 10**400))
print(show(lambda: (2**53 + 1) / 3.0))
print(show(lambda: 2.5 / (2**53 + 1)))
print(show(lambda: 10**400 / 0))
print(show(lambda: 0 / -(2**60)))
print(show(lambda: True / (2**53 + 1)))
print(show(lambda: (2**53 + 1) / True))
print(show(lambda: (10**400) + 1.0))
x = 2**60 + 1
x /= 3
print(repr(x))
print(show(lambda: (2**53 + 1) > 2.0**53))
'''

TWIN = '''def f(a: int, b: int) -> float:
    return a / b

seed = {seed}
def rnd():
    global seed
    seed = (seed * 48271) % 2147483647
    return seed
for i in range({n}):
    a = (rnd() * 4294967296 + rnd()) % 9223372036854775807
    b = (rnd() % 4096) + 1
    if i % 3 == 0:
        a = a % 9007199254740992
        b = (rnd() * 4294967296 + rnd()) % 9223372036854775807 + 1
    if rnd() % 2 == 1:
        a = 0 - a
    print(repr(f(a, b)))
print(repr(f(9007199254740993, 3)))
print(repr(f(7, 2)))
'''

PIP = '''from pythscribe import wasm
@wasm
def f(a: int, b: int) -> float:
    return a / b
PAIRS = {pairs}
for (a, b) in PAIRS:
    try:
        print(repr(f(a, b)))
    except OverflowError as e:
        print("REFUSED: " + str(e))
'''

MUTANTS = {
    "naive": [("operators.js", "    __INT_TRUEDIV_COUNT.n++;\n",
               "    __INT_TRUEDIV_COUNT.n++;\n    if (true) return Number(a) / Number(b);\n")],
    "powauth": [("operators.js",
                 "            const an = __reqNum(a), bn = __reqNum(b);\n            // CPython: zero (int or float",
                 "            if (!__isFloat(a) && !__isFloat(b) && !fctx && (typeof b === \"bigint\" ? b < 0n : b < 0)) "
                 "return __pyF(__intTrueDiv(1, __intBin(a, -b, (x, y) => x ** y, (x, y) => x ** y)));\n"
                 "            const an = __reqNum(a), bn = __reqNum(b);\n            // CPython: zero (int or float")],
    "floatauth": [("operators.js",
                   '    if ((typeof a === "bigint" || typeof b === "bigint") && !__isFloat(a) && !__isFloat(b)) {',
                   '    if (typeof a === "bigint" || typeof b === "bigint") {')],
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=100000)
    ap.add_argument("--bands")
    ap.add_argument("--lanes", default="js,pkg,twin,pip")
    ap.add_argument("--mutant", choices=sorted(list(MUTANTS) + ["twinnaive"]))
    ap.add_argument("--json")
    a = ap.parse_args()
    bands = [int(x) for x in a.bands.split(",")] if a.bands else BANDS
    lanes = a.lanes.split(",")
    t0 = time.time()
    pools, edges = gen_pools_and_edges()
    rt = L.RUNTIME_DIR
    if a.mutant in MUTANTS:
        rt = L.mutant_runtime(SCRATCH / f"mut_{a.mutant}", MUTANTS[a.mutant])
        lanes = [x for x in lanes if x in ("pkg",)] or ["pkg"]
    patch_glue = None
    if a.mutant == "twinnaive":
        lanes = ["twin"]

        def patch_glue(g):
            n = g.count("pyDiv(a, b)")
            if n == 0:
                raise SystemExit("twinnaive: the glue twin has no pyDiv(a, b) call to mutate")
            return g.replace("pyDiv(a, b)", "(Number(a) / Number(b))")
    jobs = []  # (name, program, n_expected_lines)
    seed = SEED
    for k1 in bands:
        for k2 in bands:
            seed += 1
            jobs.append((f"band_{k1}_{k2}", band_program(k1, k2, pools, a.n, seed)))
    jobs.append(("edges", edge_program(edges)))
    jobs.append(("boundary", BOUNDARY))
    report = {"seed": SEED, "n_per_band_pair": a.n, "band_pairs": len(bands) ** 2,
              "edge_pairs": len(edges), "pool_sizes": {k: len(v) for k, v in pools.items()},
              "mutant": a.mutant, "lanes": {}, "jobs": {}}
    bad_total = 0

    def run_job(job):
        name, prog = job
        w = SCRATCH / (a.mutant or "base") / name
        want = L.oracle(prog, w / "oracle")
        res = {"lines": len(want.splitlines()), "lanes": {}}
        for lane in lanes:
            if lane == "js":
                got, _ = L.lane_js(prog, w / "js")
            elif lane == "pkg":
                got, _ = L.lane_pkg(prog, w / "pkg", runtime_dir=rt)
            else:
                continue
            bad, shown = L.compare_lines(want, got)
            res["lanes"][lane] = {"mismatches": bad, "first": shown}
        return name, res

    if any(x in lanes for x in ("js", "pkg")):
        with ThreadPoolExecutor(max_workers=2) as ex:
            for name, res in ex.map(run_job, jobs):
                report["jobs"][name] = res
                for lane, lr in res["lanes"].items():
                    bad_total += lr["mismatches"]
                    if lr["mismatches"]:
                        print(f"RED {name} [{lane}]: {lr['mismatches']}/{res['lines']} lines differ")
                        for s in lr["first"]:
                            print("    " + s)
    if "twin" in lanes:
        prog = TWIN.format(seed=SEED, n=min(a.n, 20000))
        w = SCRATCH / (a.mutant or "base") / "twin"
        want = L.oracle(prog, w / "oracle")
        got, admitted = L.lane_jswasm(prog, w / "jswasm", patch_glue=patch_glue)
        bad, shown = L.compare_lines(want, got)
        if "f" not in admitted:
            bad += 1
            shown.append("f was NOT admitted to WASM (the twin leg would be vacuous)")
        report["jobs"]["twin"] = {"lines": len(want.splitlines()), "admitted": admitted,
                                  "lanes": {"jswasm": {"mismatches": bad, "first": shown}}}
        bad_total += bad
        if bad:
            print(f"RED twin [jswasm]: {bad} lines differ")
            for s in shown:
                print("    " + s)
    if "pip" in lanes and not a.mutant:
        pairs = [(9007199254740993, 3), (7, 2), (1, -(2**53) - 1), (2**62 + 1, 7), (-(2**63) + 1, 3),
                 (2**53, 2**52), (2**62, -(2**60)), (5, 0)]
        prog = PIP.format(pairs=repr(pairs[:-1]))
        oprog = f"PAIRS = {pairs[:-1]!r}\nfor (a, b) in PAIRS:\n    print(repr(a / b))\n"
        w = SCRATCH / "base" / "pip"
        want = L.oracle(oprog, w / "oracle").splitlines()
        got = L.lane_pip(prog, w / "pip")[0].splitlines()
        bad = 0
        shown = []
        for i, wl in enumerate(want):
            gl = got[i] if i < len(got) else "<missing>"
            if gl == wl:
                continue
            if gl.startswith("REFUSED:") and "true division" in gl:
                continue
            bad += 1
            shown.append(f"pair {pairs[i]}: CPython {wl!r} vs pip {gl!r}")
        report["jobs"]["pip"] = {"lines": len(want), "got": got, "mismatches": bad}
        bad_total += bad
        if bad:
            print(f"RED pip: {bad} rows are neither CPython's value nor a refusal naming the operation")
            for s in shown:
                print("    " + s)
    lines = sum(j["lines"] for j in report["jobs"].values())
    report["total_lines"] = lines
    report["mismatches"] = bad_total
    report["seconds"] = round(time.time() - t0, 1)
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    print(f"V-B3: seed {SEED}, {len(bands)**2} band pairs x {a.n} generated pairs, {len(edges)} edge pairs "
          f"(x3 signs), lanes {lanes}, mutant {a.mutant}: {lines} oracle lines, {bad_total} mismatches "
          f"-> {'GREEN' if bad_total == 0 else 'RED'} ({report['seconds']}s)")
    return 0 if bad_total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
