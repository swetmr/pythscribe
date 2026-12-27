#!/usr/bin/env python3
"""V-B1: I3 literal fidelity, PBT vs CPython through the shipped path (spec 15-10-26-lib-bigint-completion).

    PYTHS_ORACLE_PYTHON="py -3.14" python tests/differential/bigint/pbt_literals.py [--n 400] [--mutant NAME]

Generator (Hypothesis, derandomized; seed + counts in the report): ints of 1..2000 bits (Hypothesis
`integers` over random widths, plus 2**127 / 2**128 +- 1, the i128 store's edges), each written as a
LITERAL in one of the lexical forms -- decimal, decimal with `_` grouping, hex / octal / binary (prefix
case varied, `_` grouping) -- inside generated expressions: `print(L)`, `L + 1`, `-L`, `L // 7`, a list,
a dict (key and value), a tuple, a default argument, an f-string, a comparison, and a `match` literal
pattern. Legs, each compared with CPython's stdout:
  run     `pyths run` (inline runtime) and `pyths compile` + node (the npm package path);
  fmt     `pyths fmt` on a copy (the canonical printer), then `pyths run` on the result;
  expand  `pyths expand` (the .psc expander's printer leg), then `pyths run` on the result.

Paired negative controls (each must go RED):
  f64        `pyths --test-fault js_bigint_literal_f64` (a test-faults build): the literal via a double (b)
  i128wrap   `--test-fault js_bigint_literal_i128_wrap`: the literal folded through wrapping i128 (a)
  printer    the fmt leg's printed file with every literal truncated to 38 digits (a printer that drops
             the digits above 128 bits) -> the round-trip leg RED (c)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lanes as L  # noqa: E402

sys.set_int_max_str_digits(0)
SEED = 20261018
SCRATCH = L.REPO / "target" / "bigint_pbt_literals"
FAULT_BIN = Path(os.environ.get("PYTHS_FAULTS_BIN") or (L.REPO / "target" / "test-faults" / "release" / L.EXE))


def gen_values(n):
    from hypothesis import given, settings, strategies as st, HealthCheck
    vals = []

    @settings(max_examples=n, derandomize=True, database=None, deadline=None,
              suppress_health_check=list(HealthCheck))
    @given(st.integers(1, 2000).flatmap(lambda b: st.integers(2 ** (b - 1), 2 ** b)), st.integers(0, 9))
    def collect(v, form):
        vals.append((v, form))

    collect()
    for v in (2 ** 127, 2 ** 127 - 1, 2 ** 128, 2 ** 128 + 1, 10 ** 39, 2 ** 140, 2 ** 2000 - 1):
        vals.append((v, len(vals) % 10))
    return vals


def group(s, k):
    head = len(s) % k or k
    return "_".join([s[:head]] + [s[i:i + k] for i in range(head, len(s), k)])


def literal(v, form):
    if form in (0, 1):
        return str(v)
    if form == 2:
        return group(str(v), 3)
    if form in (3, 4):
        return ("0x" if form == 3 else "0X") + format(v, "x")
    if form == 5:
        return "0x_" + group(format(v, "x"), 4)
    if form == 6:
        return "0o" + format(v, "o")
    if form == 7:
        return "0O" + group(format(v, "o"), 3)
    if form == 8:
        return "0b" + format(v, "b")
    return "0B_" + group(format(v, "b"), 8)


def program(vals):
    out = []
    for i, (v, form) in enumerate(vals):
        lit = literal(v, form)
        ctx = i % 11
        if ctx == 0:
            out.append(f"print({lit})")
        elif ctx == 1:
            out.append(f"print({lit} + 1)")
        elif ctx == 2:
            out.append(f"print(-{lit})")
        elif ctx == 3:
            out.append(f"print({lit} // 7, {lit} % 7)")
        elif ctx == 4:
            out.append(f"print([{lit}, 2])")
        elif ctx == 5:
            out.append(f"print({{{lit}: {lit}}})")
        elif ctx == 6:
            out.append(f"print(({lit},))")
        elif ctx == 7:
            out.append(f"def f{i}(a={lit}):\n    return a\nprint(f{i}())")
        elif ctx == 8:
            out.append(f"print(f\"{{{lit}}}\")")
        elif ctx == 9:
            out.append(f"print({lit} > {lit} - 1, {lit} == {v})")
        else:
            out.append(f"x{i} = {v}\nmatch x{i}:\n    case {lit}:\n        print('case', {i})\n    case _:\n        print('miss', {i})")
    return "\n".join(out) + "\n"


def fmt_leg(prog, work, mutant):
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    p = work / "fmt_prog.ps"
    p.write_text(prog, encoding="utf-8", newline="\n")
    rc, so, se = L.spawn.run_capped([str(L.PYTHS), "fmt", str(p)], cwd=str(work), timeout=60)
    text = p.read_text(encoding="utf-8")
    if mutant == "printer":  # a printer that drops the digits above 128 bits
        text = re.sub(r"\d{39,}", lambda m: m.group(0)[:38], text)
    return L.lane_js(text, work / "run")[0], rc


def expand_leg(prog, work):
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    p = work / "exp_prog.psc"
    p.write_text(prog, encoding="utf-8", newline="\n")
    out = work / "expanded.ps"
    rc, so, se = L.spawn.run_capped([str(L.PYTHS), "expand", str(p), "-o", str(out)], cwd=str(work), timeout=60)
    if rc != 0 or not out.exists():
        return f"<expand rc={rc}> {se[-200:]}\n", rc
    return L.lane_js(out.read_text(encoding="utf-8"), work / "run")[0], rc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--mutant", choices=["f64", "i128wrap", "printer"])
    ap.add_argument("--json")
    a = ap.parse_args()
    t0 = time.time()
    vals = gen_values(a.n)
    prog = program(vals)
    w = SCRATCH / (a.mutant or "base")
    want = L.oracle(prog, w / "oracle")
    legs = {}
    if a.mutant in ("f64", "i128wrap"):
        fault = {"f64": "js_bigint_literal_f64", "i128wrap": "js_bigint_literal_i128_wrap"}[a.mutant]
        if not FAULT_BIN.exists():
            print(f"no test-faults binary at {FAULT_BIN}")
            return 2
        p = (w / "fault").resolve()
        p.mkdir(parents=True, exist_ok=True)
        (p / "prog.ps").write_text(prog, encoding="utf-8", newline="\n")
        rc, out, err = L.spawn.run_capped([str(FAULT_BIN), "--test-fault", fault, "run", str(p / "prog.ps")],
                                          cwd=str(p), timeout=60, out_limit=L.OUT_LIMIT)
        legs["fault-run"] = out.replace("\r\n", "\n") if out else f"<rc={rc}> {err[-300:]}\n"
    elif a.mutant == "printer":
        legs["fmt"] = fmt_leg(prog, w / "fmt", "printer")[0]
    else:
        legs["run"] = L.lane_js(prog, w / "js")[0]
        legs["pkg"] = L.lane_pkg(prog, w / "pkg")[0]
        legs["fmt"] = fmt_leg(prog, w / "fmt", None)[0]
        legs["expand"] = expand_leg(prog, w / "expand")[0]
    bad = 0
    report = {"seed": SEED, "literals": len(vals), "mutant": a.mutant, "legs": {}}
    for leg, got in legs.items():
        n, shown = L.compare_lines(want, got)
        report["legs"][leg] = {"mismatches": n, "first": shown}
        bad += n
        if n:
            print(f"RED {leg}: {n} lines differ")
            for s in shown:
                print("    " + s[:240])
    report["oracle_lines"] = len(want.splitlines())
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"V-B1: seed {SEED}, {len(vals)} literals (1..2000 bits, 10 lexical forms, 11 contexts), legs "
          f"{list(legs)}, mutant {a.mutant}: {report['oracle_lines']} oracle lines, {bad} mismatches -> "
          f"{'GREEN' if bad == 0 else 'RED'} ({round(time.time() - t0, 1)}s)")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
