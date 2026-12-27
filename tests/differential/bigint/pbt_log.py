#!/usr/bin/env python3
"""V-B6: I7 int-argument logarithms, PBT vs CPython (spec 15-10-26-lib-bigint-completion).

    PYTHS_ORACLE_PYTHON="py -3.14" python tests/differential/bigint/pbt_log.py [--n 400] [--mutant via_float]

Generator (Hypothesis, derandomized): ints of 1000..5000 bits (and the float-range edges 2**1023 +- 1,
2**1024 +- 1, 2**1100, 2**1100 + 1, 10**400), each through `math.log(n)`, `math.log2(n)`, `math.log10(n)`,
`math.log(n, b)` with a big int base, an int base and a float base, and `math.log(b, n)`; plus the domain
rows (0, negative ints and floats, -0.0, +-inf, nan, a zero / one base, a str). Each prints repr or the
exception type + message, on `pyths run` and the package path, vs CPython.

Paired negative control (--mutant via_float, pkg lane on a patched runtime copy): the int path takes the log
of float(n) (OverflowError past the double range) -> RED.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lanes as L  # noqa: E402

sys.set_int_max_str_digits(0)
SEED = 20261018
SCRATCH = L.REPO / "target" / "bigint_pbt_log"


def gen(n):
    from hypothesis import given, settings, strategies as st, HealthCheck
    out = []

    @settings(max_examples=n, derandomize=True, database=None, deadline=None,
              suppress_health_check=list(HealthCheck))
    @given(st.integers(1000, 5000).flatmap(lambda b: st.integers(2 ** (b - 1), 2 ** b)),
           st.integers(1000, 3000).flatmap(lambda b: st.integers(2 ** (b - 1), 2 ** b)))
    def collect(a, b):
        out.append((a, b))

    collect()
    for v in (2 ** 1023 - 1, 2 ** 1023 + 1, 2 ** 1024 - 1, 2 ** 1024, 2 ** 1024 + 1, 2 ** 1100, 2 ** 1100 + 1,
              10 ** 400, 10 ** 308, 3 ** 2000):
        out.append((v, 2 ** 1050 + 7))
    return out


PRELUDE = '''import math
def t(f):
    try:
        return repr(f())
    except Exception as e:
        return type(e).__name__ + ": " + str(e)
'''
DOMAIN = '''for e in [lambda: math.log(0), lambda: math.log(-(2**1100)), lambda: math.log(-5), lambda: math.log(0.0),
          lambda: math.log(-0.0), lambda: math.log(-1.5), lambda: math.log(float("inf")),
          lambda: math.log(float("-inf")), lambda: math.log(float("nan")), lambda: math.log2(0),
          lambda: math.log10(-1), lambda: math.log(10, 1), lambda: math.log(10, 0), lambda: math.log(2**1100, 1.0),
          lambda: math.log(1, 10), lambda: math.log(True), lambda: math.log(8, 2), lambda: math.log("x"),
          lambda: math.log(5, -2), lambda: math.log2(2**1100), lambda: math.log10(10**400)]:
    print(t(e))
'''


def program(pairs):
    lines = [PRELUDE]
    for i, (a, b) in enumerate(pairs):
        lines.append(f"a = int('{a:x}', 16)\nb = int('{b:x}', 16)")
        lines.append("print(t(lambda: math.log(a)), t(lambda: math.log2(a)), t(lambda: math.log10(a)))")
        lines.append("print(t(lambda: math.log(a, b)), t(lambda: math.log(a, 7)), t(lambda: math.log(a, 0.5)), "
                     "t(lambda: math.log(b, a)))")
    lines.append(DOMAIN)
    return "\n".join(lines) + "\n"


MUTANTS = {"via_float": [("stdlib/math.js", "        const d = typeof x === \"bigint\" ? Number(x) : x;\n        if (d !== Infinity) return fn(d);",
                          "        return fn(__n(x));")]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--mutant", choices=sorted(MUTANTS))
    ap.add_argument("--json")
    a = ap.parse_args()
    t0 = time.time()
    prog = program(gen(a.n))
    w = SCRATCH / (a.mutant or "base")
    want = L.oracle(prog, w / "oracle")
    legs = {}
    if a.mutant:
        rt = L.mutant_runtime(SCRATCH / f"mut_{a.mutant}", MUTANTS[a.mutant])
        legs["pkg"] = L.lane_pkg(prog, w / "pkg", runtime_dir=rt)[0]
    else:
        legs["js"] = L.lane_js(prog, w / "js")[0]
        legs["pkg"] = L.lane_pkg(prog, w / "pkg")[0]
    bad = 0
    report = {"seed": SEED, "pairs": a.n, "mutant": a.mutant, "legs": {}}
    for leg, got in legs.items():
        n, shown = L.compare_lines(want, got)
        report["legs"][leg] = {"mismatches": n, "first": shown}
        bad += n
        if n:
            print(f"RED {leg}: {n} lines differ")
            for s in shown:
                print("    " + s[:300])
    report["oracle_lines"] = len(want.splitlines())
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"V-B6: seed {SEED}, {a.n}+10 int pairs x 7 log forms + 21 domain rows, legs {list(legs)}, mutant "
          f"{a.mutant}: {report['oracle_lines']} oracle lines, {bad} mismatches -> "
          f"{'GREEN' if bad == 0 else 'RED'} ({round(time.time() - t0, 1)}s)")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
