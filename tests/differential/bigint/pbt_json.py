#!/usr/bin/env python3
"""V-B4: I5 JSON integer parse equals `int(token)`, PBT vs CPython through the shipped path.

    PYTHS_ORACLE_PYTHON="py -3.14" python tests/differential/bigint/pbt_json.py [--docs 300]
        [--lanes js,pkg] [--mutant NAME] [--json out.json]

Generator (Hypothesis, derandomized, no database; seed + counts in the report, T8): JSON documents
(nested arrays / objects with string keys, depth <= 4) whose leaves are integers of 1..4301 digits
(biased to the 15/16/17-digit, 2**53, i64 and 4300/4301-digit edges), both signs, floats, ASCII
strings, null and bools; serialised by CPython in three layouts (default, indent=2, compact). Each
document runs four times: under the default limit, after `sys.set_int_max_str_digits(5000)`, `(0)`
and `(640)`. Per document the program prints `repr(json.loads(d))` and `json.dumps(json.loads(d))`
(value or `ValueError` + message), compared line by line with CPython. Plus the pinned rows: a
top-level int, exactly 4300 / 4301 digits, an object value, and `parse_int=float` on a 30-digit token
(CPython's value or the loud named refusal).

Paired negative controls (--mutant, pkg lane on a patched runtime copy; each must go RED):
  native     loads skips the number-token rule (the native number parse)   -> rows above 2**53 and the
             integer-valued float tokens RED (a)
  nolimit    the JSON token skips the digit limit                          -> the 4301-digit rows RED (b)
  owncell    JSON reads its own limit constant, not the sys cell           -> the set_int rows RED (c)
"""
from __future__ import annotations

import argparse
import json as pyjson
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lanes as L  # noqa: E402

SEED = 20261018
SCRATCH = L.REPO / "target" / "bigint_pbt_json"
EDGE_LENGTHS = [1, 2, 15, 16, 17, 18, 19, 20, 21, 30, 100, 639, 640, 641, 4299, 4300, 4301, 4500]


def gen_docs(n_docs):
    from hypothesis import given, settings, strategies as st, HealthCheck

    def mk_int(length, r, neg):
        body = str(r % 9 + 1) + (str(r) * (length // max(1, len(str(r))) + 2))[: length - 1]
        v = int(body)
        return -v if neg else v

    big = st.builds(mk_int, st.one_of(st.sampled_from(EDGE_LENGTHS), st.integers(1, 4301)),
                    st.integers(0, 2**64), st.booleans())
    edges = st.sampled_from([2**53, 2**53 + 1, -(2**53) - 1, 2**63 - 1, 2**63, -(2**63) - 1, 2**64,
                             10**15, 10**16 - 1, 0, -1, 9007199254740993])
    ints = st.one_of(st.integers(-(10**20), 10**20), big, edges)
    floats = st.floats(allow_nan=False, allow_infinity=False, width=64)
    text = st.text(alphabet="abcxyz 019_-", max_size=8)
    leaf = st.one_of(ints, ints, floats, text, st.none(), st.booleans())
    doc = st.recursive(leaf, lambda ch: st.one_of(st.lists(ch, max_size=5),
                                                  st.dictionaries(text, ch, max_size=4)), max_leaves=12)
    docs = []

    @settings(max_examples=n_docs, derandomize=True, database=None, deadline=None,
              suppress_health_check=list(HealthCheck))
    @given(doc, st.integers(0, 2))
    def collect(d, layout):
        sys.set_int_max_str_digits(0)
        if layout == 0:
            docs.append(pyjson.dumps(d))
        elif layout == 1:
            docs.append(pyjson.dumps(d, indent=2))
        else:
            docs.append(pyjson.dumps(d, separators=(",", ":")))

    collect()
    sys.set_int_max_str_digits(4300)
    pinned = ["9007199254740993", "-9223372036854775809", '{"a": 123456789012345678901234567890}',
              "[" + "1" * 4300 + "]", "[" + "1" * 4301 + "]", "-" + "7" * 4301,
              '[1.5, 9007199254740993, "x", null, true, [18446744073709551616]]',
              "10000000000000000", "1e400", "-0", "[0.1, 1e16, 12345678901234567.0]"]
    return pinned + docs


def program(docs, setup):
    lits = ",\n".join(repr(d) for d in docs)
    return f'''import json
import sys
{setup}
def show(f):
    try:
        return f()
    except ValueError as e:
        return "ValueError: " + str(e)
DOCS = [
{lits}
]
for d in DOCS:
    print(show(lambda: repr(json.loads(d))))
    print(show(lambda: json.dumps(json.loads(d))))
'''


PARSE_INT = '''import json
try:
    print(repr(json.loads("111111111111111111111111111111", parse_int=float)))
except Exception as e:
    print("REFUSED " + type(e).__name__ + ": " + str(e))
'''

SETUPS = {
    "default": "",
    "limit5000": "sys.set_int_max_str_digits(5000)",
    "unlimited": "sys.set_int_max_str_digits(0)",
    "limit640": "sys.set_int_max_str_digits(640)",
}

MUTANTS = {
    "native": [("stdlib/json.js", "    const scan = __jsonNumScan(v);\n", "    const scan = 0;\n")],
    "nolimit": [("stdlib/json.js",
                 "    if (__JSON_INT_TOKEN.test(tok)) return tok.length > 15 ? __pyIntFromDec(tok) : Number(tok);",
                 "    if (__JSON_INT_TOKEN.test(tok)) return tok.length > 15 ? __norm(BigInt(tok)) : Number(tok);"),
                ("stdlib/json.js", 'import { pyFormatFloat, __pyIntFromDec, __pyIntToDec, __pyF } from "../operators.js";',
                 'import { pyFormatFloat, __pyIntFromDec, __pyIntToDec, __pyF, __norm } from "../operators.js";')],
    "owncell": [("stdlib/json.js",
                 "    if (__JSON_INT_TOKEN.test(tok)) return tok.length > 15 ? __pyIntFromDec(tok) : Number(tok);",
                 "    if (__JSON_INT_TOKEN.test(tok)) { if (tok.length <= 15) return Number(tok); "
                 "const nd = tok.length - (tok[0] === '-' ? 1 : 0); "
                 "if (nd > 4300) throw new ValueError(`Exceeds the limit (4300 digits) for integer string conversion: "
                 "value has ${nd} digits; use sys.set_int_max_str_digits() to increase the limit`); "
                 "return __norm(BigInt(tok)); }"),
                ("stdlib/json.js", 'import { pyFormatFloat, __pyIntFromDec, __pyIntToDec, __pyF } from "../operators.js";',
                 'import { pyFormatFloat, __pyIntFromDec, __pyIntToDec, __pyF, __norm } from "../operators.js";')],
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--docs", type=int, default=300)
    ap.add_argument("--lanes", default="js,pkg")
    ap.add_argument("--mutant", choices=sorted(MUTANTS))
    ap.add_argument("--json")
    a = ap.parse_args()
    t0 = time.time()
    docs = gen_docs(a.docs)
    lanes = a.lanes.split(",")
    rt = L.RUNTIME_DIR
    if a.mutant:
        rt = L.mutant_runtime(SCRATCH / f"mut_{a.mutant}", MUTANTS[a.mutant])
        lanes = ["pkg"]
    report = {"seed": SEED, "docs": len(docs), "mutant": a.mutant, "jobs": {}}
    bad_total = 0
    lines = 0
    jobs = [(name, program(docs, setup)) for name, setup in SETUPS.items()] + [("parse_int", PARSE_INT)]
    for name, prog in jobs:
        w = SCRATCH / (a.mutant or "base") / name
        want = L.oracle(prog, w / "oracle")
        lines += len(want.splitlines())
        res = {}
        for lane in lanes:
            if lane == "js":
                got, _ = L.lane_js(prog, w / "js")
            else:
                got, _ = L.lane_pkg(prog, w / "pkg", runtime_dir=rt)
            if name == "parse_int":
                ok = got == want or (got.startswith("REFUSED NotImplementedError: keyword arguments to json.loads()"))
                bad, shown = (0, []) if ok else (1, [f"CPython {want!r} vs pyths {got!r}"])
            else:
                bad, shown = L.compare_lines(want, got)
            res[lane] = {"mismatches": bad, "first": shown}
            bad_total += bad
            if bad:
                print(f"RED {name} [{lane}]: {bad} lines differ")
                for s in shown:
                    print("    " + s[:400])
        report["jobs"][name] = res
    report["oracle_lines"] = lines
    report["mismatches"] = bad_total
    report["seconds"] = round(time.time() - t0, 1)
    if a.json:
        Path(a.json).write_text(pyjson.dumps(report, indent=1), encoding="utf-8")
    print(f"V-B4: seed {SEED}, {len(docs)} documents x {len(SETUPS)} limit settings + parse_int, lanes {lanes}, "
          f"mutant {a.mutant}: {lines} oracle lines, {bad_total} mismatches -> "
          f"{'GREEN' if bad_total == 0 else 'RED'} ({report['seconds']}s)")
    return 0 if bad_total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
