#!/usr/bin/env python3
"""#pypow-specials: PBT of the float power authority vs CPython, on the shipped JS lanes.

    PYTHS_ORACLE_PYTHON="py -3.14" python tests/differential/pow_specials_pbt.py
        [--n 600] [--mutant prelude|mathjs] [--json out.json]

The contract (runtime/src/operators.js __pyFloatPow = CPython Objects/floatobject.c float_pow, whose
special-value table Modules/mathmodule.c math_pow shares): x ** 0 is 1.0 for every x, nan ** y is nan,
1 ** y is 1.0 for every y (nan and +-inf included), (-1) ** +-inf is 1.0, |x| < 1 / > 1 against +-inf,
+-inf and +-0.0 bases keep their sign only for an odd integer exponent, zero to a negative power raises
(ZeroDivisionError; math.pow: ValueError "math domain error"), a finite overflow raises (OverflowError
"(34, 'Result too large')"; math.pow: "math range error"), an underflow is a zero.

Generator (Hypothesis, derandomized, no database): pairs (x, y) where each side is drawn from the
special values (+-0.0, +-1.0, +-inf, nan, +-0.5, +-2.0, -3.0, 5e-324, +-1e300, 2**53 - 1, 2**53) or an
arbitrary double (allow_nan / allow_infinity) or an integer-valued double (both parities, any sign);
a negative finite base with a finite non-integer exponent is complex in CPython and LOUD here, so such
pairs are routed to the `neg_frac_loud` block: each is `OverflowError: complex exponentiation` where
CPython's own complex power overflows, else the channel-R refusal (#534 C6, requirements §4.10).

Each pair runs five arms, every one through the shipped path, on `pyths run` (js: the inline
runtime, its float arm extracted from runtime/src) and `pyths compile --target js` + node (pkg):
  D   an unannotated `a ** b`                 (the helper, no float-context flag)
  B   `def B(a: float, b: float): a ** b`     (annotated params; annotations do NOT drive the static
      float lowering, so this compiles to pyPow like D -- the bare static arm is covered by the
      pp_bare_* corpus rows and test_float_pair_pow_routes_through_authority; review S1)
  M   math.pow(a, b)
  P   pow(a, b)                               (the builtin)
  I   `a **= b`                               (the in-place operator)
Cells compare EXACTLY (repr, or the exception type + message) except a finite nonzero result of a
finite positive base other than 1 to a finite nonzero exponent (the fast path is the platform pow,
V8 vs CPython's libm, not correctly rounded on either side): those compare within 4 ulp.

Paired negative controls (--mutant, pkg lane on a patched runtime copy; each must go RED):
  prelude  the special-value prelude reverted to main's logic (JS `**` + the zero / overflow guards)
  jsonly   the whole authority is plain JS exponentiation (no error arms)
  mathjs   math.pow is Math.pow again
  loud     a complex power that overflows is refused instead of raising OverflowError (neg_frac_loud)
"""
from __future__ import annotations

import argparse
import json
import math
import struct
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "bigint"))
import lanes as L  # noqa: E402

SEED = 20261022
SCRATCH = L.REPO / "target" / "pow_specials_pbt"
SPECIALS = [0.0, -0.0, 1.0, -1.0, math.inf, -math.inf, math.nan, 0.5, -0.5, 2.0, -2.0, -3.0, 5e-324,
            1e300, -1e300, float(2**53 - 1), float(2**53)]
# neg_frac_loud rows pinned on BOTH arms, whatever the generator draws
LOUD_SPOTS = [(-2.0, 0.5), (-8.0, 1.0 / 3.0), (-1e300, 1.5), (-1e308, 2.5)]


def gen(n):
    from hypothesis import HealthCheck, given, settings, strategies as st
    side = st.one_of(st.sampled_from(SPECIALS),
                     st.floats(allow_nan=True, allow_infinity=True),
                     st.integers(-2**60, 2**60).map(float),
                     st.integers(-64, 64).map(float))
    out = []

    @settings(max_examples=n, derandomize=True, database=None, deadline=None,
              suppress_health_check=list(HealthCheck))
    @given(side, side)
    def collect(x, y):
        out.append((x, y))

    collect()
    for x in SPECIALS:  # the full special grid, always
        for y in SPECIALS:
            out.append((x, y))
    return out


def neg_frac(x, y):
    return x < 0 and math.isfinite(x) and math.isfinite(y) and y != math.floor(y)


def lit(v):
    if v != v:
        return "nan"
    if math.isinf(v):
        return "inf" if v > 0 else "-inf"
    return repr(v)  # shortest round-trip repr: the same double on both sides


PRELUDE = '''import math
nan = float("nan")
inf = float("inf")
def t(f):
    try:
        return repr(f())
    except Exception as e:
        return type(e).__name__ + ": " + str(e)
def D(a, b):
    return a ** b
def B(a: float, b: float) -> float:
    return a ** b
def I(a, b):
    a **= b
    return a
'''


def program(pairs):
    lines = [PRELUDE, "X = ["]
    lines += [f"    ({lit(x)}, {lit(y)})," for x, y in pairs if not neg_frac(x, y)]
    lines += ["]", "for a, b in X:",
              "    print(t(lambda: D(a, b)), t(lambda: B(a, b)), t(lambda: math.pow(a, b)), "
              "t(lambda: pow(a, b)), t(lambda: I(a, b)), sep=' | ')",
              "Q = ["]
    lines += [f"    ({lit(x)}, {lit(y)})," for x, y in pairs if neg_frac(x, y)]
    lines += ["]", "for a, b in Q:", "    print(t(lambda: math.pow(a, b)))"]
    return "\n".join(lines) + "\n"


def loud_pairs(pairs):
    return [p for p in pairs if neg_frac(*p)] + LOUD_SPOTS


def loud_want(x, y):
    """CPython decides the overflow arm; the value arm is complex there, so it is the documented refusal."""
    try:
        x ** y
    except OverflowError as e:
        return f"OverflowError: {e}"
    return REFUSED


def loud_program(pairs):
    """neg_frac_loud: the runtime's documented LOUD arm, one row per `loud_pairs` entry."""
    lines = [PRELUDE, "Q = ["]
    lines += [f"    ({lit(x)}, {lit(y)})," for x, y in pairs]
    lines += ["]", "for a, b in Q:", "    print(t(lambda: D(a, b)), t(lambda: B(a, b)), sep=' | ')"]
    return "\n".join(lines) + "\n"


def ulps(a, b):
    ia = struct.unpack("<q", struct.pack("<d", a))[0]
    ib = struct.unpack("<q", struct.pack("<d", b))[0]
    return abs(ia - ib)


def fast_path(x, y):
    return x > 0 and x != 1 and math.isfinite(x) and math.isfinite(y) and y != 0


def cell_ok(want, got, x, y):
    if want == got:
        return True
    if not fast_path(abs(x) if x < 0 and math.isfinite(y) and y == math.floor(y) else x, y):
        return False
    try:
        a, b = float(want), float(got)
    except ValueError:
        return False
    return math.isfinite(a) and math.isfinite(b) and a != 0 and (a > 0) == (b > 0) and ulps(a, b) <= 4


def compare(pairs, want, got):
    kept = [(x, y) for x, y in pairs if not neg_frac(x, y)]
    w, g = want.splitlines(), got.splitlines()
    bad, shown = 0, []
    if len(w) != len(g):
        return 1, [f"line count CPython {len(w)} vs pyths {len(g)}: {g[-1][:200] if g else ''}"]
    for i, (wl, gl) in enumerate(zip(w, g)):
        if i < len(kept):
            x, y = kept[i]
            wc, gc = wl.split(" | "), gl.split(" | ")
            ok = len(wc) == len(gc) and all(cell_ok(a, b, x, y) for a, b in zip(wc, gc))
            TOL[0] += sum(1 for a, b in zip(wc, gc) if a != b)  # cells that needed the ulp tolerance
        else:
            ok = wl == gl
        if not ok:
            bad += 1
            if len(shown) < 6:
                shown.append(f"line {i + 1} {kept[i] if i < len(kept) else 'math-negfrac'}: "
                             f"CPython {wl[:200]!r} vs pyths {gl[:200]!r}")
    return bad, shown


MUTANTS = {
    # the special-value prelude reverted to main's logic (JS `**` + the zero / overflow guards)
    "prelude": [("operators.js", "    if (y === 0) return 1; // x ** 0 is 1, even for a nan or zero base\n",
                 "    if (x === 0 && y < 0) return fail(1);\n"
                 "    { const r0 = x ** y; if (!isFinite(r0) && isFinite(x) && isFinite(y)) return fail(3); return r0; }\n")],
    # the whole authority is plain JS exponentiation (no error arms either)
    "jsonly": [("operators.js", "export function __pyFloatPow(x, y, fail) {\n",
                "export function __pyFloatPow(x, y, fail) {\n    return x ** y;\n")],
    "mathjs": [("stdlib/math.js", "    return __pyF(__pyFloatPow(__n(x), __n(y), __mathPowFail));",
                "    return __pyF(Math.pow(__n(x), __n(y)));")],
    "loud": [("operators.js", '        if (__crm("pow")(ax, y) === Infinity) throw new OverflowError("complex exponentiation");\n', "")],
}
REFUSED = ("PythscribeRefused: complex-result: a negative float base to a non-integer power is complex in CPython; "
           "refused, never nan")
TOL = [0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=600)
    ap.add_argument("--mutant", choices=sorted(MUTANTS))
    ap.add_argument("--json")
    a = ap.parse_args()
    t0 = time.time()
    pairs = gen(a.n)
    prog = program(pairs)
    w = SCRATCH / (a.mutant or "base")
    want = L.oracle(prog, w / "oracle")
    legs = {}
    loud_lanes = (("js", L.lane_js), ("pkg", L.lane_pkg))
    if a.mutant:
        rt = L.mutant_runtime(SCRATCH / f"mut_{a.mutant}", MUTANTS[a.mutant])
        legs["pkg"] = L.lane_pkg(prog, w / "pkg", runtime_dir=rt)[0]
        loud_lanes = (("pkg", lambda p, d: L.lane_pkg(p, d, runtime_dir=rt)),)
    else:
        legs["js"] = L.lane_js(prog, w / "js")[0]
        legs["pkg"] = L.lane_pkg(prog, w / "pkg")[0]
    bad = 0
    report = {"seed": SEED, "n": a.n, "pairs": len(pairs), "mutant": a.mutant, "legs": {}}
    for leg, got in legs.items():
        n, shown = compare(pairs, want, got)
        report["legs"][leg] = {"mismatches": n, "first": shown}
        bad += n
        if n:
            print(f"RED {leg}: {n} lines differ")
            for s in shown:
                print("    " + s[:400])
    # the documented LOUD arm: every negative-base fractional pair raises, never a value
    lq = loud_pairs(pairs)
    lp = loud_program(lq)
    want_loud = [f"{loud_want(x, y)} | {loud_want(x, y)}" for x, y in lq]
    print(f"neg_frac_loud: {len(lq)} rows, {sum(1 for x, y in lq if loud_want(x, y) != REFUSED)} on the overflow arm")
    for leg, fn in loud_lanes:
        out = fn(lp, w / f"loud_{leg}")[0].splitlines()
        wrong = [g for g, e in zip(out, want_loud) if g != e]
        report["legs"][f"neg_frac_loud_{leg}"] = {"rows": len(out), "expected": len(lq), "wrong": wrong[:4]}
        if len(out) != len(lq) or wrong:
            bad += 1
            print(f"RED neg_frac_loud {leg}: {len(out)}/{len(lq)} rows, first wrong {[w_[:120] for w_ in wrong[:2]]}")
    report["oracle_lines"] = len(want.splitlines())
    report["ulp_tolerance_cells"] = TOL[0]  # fast-path cells (platform pow) equal only within 4 ulp
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"pow-specials PBT: seed {SEED}, {len(pairs)} pairs x 5 arms (+ math.pow / loud negative-base rows), "
          f"legs {list(legs)}, mutant {a.mutant}: {report['oracle_lines']} oracle lines, {bad} mismatches -> "
          f"{'GREEN' if bad == 0 else 'RED'} ({round(time.time() - t0, 1)}s)")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
