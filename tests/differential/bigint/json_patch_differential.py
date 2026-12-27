#!/usr/bin/env python3
"""B1 (review r1): json.loads's patch path and its two exact checks, differential vs CPython.

    PYTHS_ORACLE_PYTHON="py -3.14" python tests/differential/bigint/json_patch_differential.py
        [--docs 4000] [--mutant NAME] [--json out.json]

The generator (seeded `random`, derandomized; seed + count in the report) writes JSON TEXT directly,
so it controls every token spelling: integral float tokens in every form (`36.0`, `36.00`, `1e5`,
`1E5`, `1.5e3`, `1e+16`, `-0.0`, `1e400`), non-integral floats, ints near and past 2**53 (to 300
digits), `true`/`false`/`null`, strings holding `"`, `\\`, `\\u0022`, digits and number-shaped text,
keys that are duplicates, array indexes (`"0"`, `"10"`), escaped (`"a\\u0062"`), `__proto__`,
`constructor` or empty, and random whitespace. Each document's `repr(json.loads(d))` from live
CPython is compared with `pyRepr(loads(d))` from runtime/src/stdlib/json.js in node, so dict ORDER,
the int/float type of every number and every exact value are checked. Runtime level (the module
the shipped lanes import); the shipped-path rows are V-B4 (pbt_json.py) and the B-S SPOTs.

Arm checks (each must be GREEN: every exact check is exact on its own):
  tokenonly  every scan=1 document takes the string-skipping token scan (the density test forced true)
  scanonly   every scan=1 document takes the candidate regex scan (forced false)
  walkonly   every scan=1 document goes straight to the patch walk (no check; it patches nothing when
             no token needs the rule)
Paired negative controls (each must go RED):
  nodup      the walk ignores a member past the parsed keys (a duplicate key)  -> dup rows RED
  nocand     the candidate scan always answers "none"                       -> integral float rows RED
  notok      the string-dense token scan always answers "none"              -> string-dense integral float rows RED
"""
from __future__ import annotations

import argparse
import json as pyjson
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lanes as L  # noqa: E402

SEED = 20261018
SCRATCH = L.REPO / "target" / "bigint_json_patch"
J = "stdlib/json.js"
MUTANTS = {
    "tokenonly": [(J, "const dense = text.length > 128 * __jsonMembers;", "const dense = true;")],
    "scanonly": [(J, "const dense = text.length > 128 * __jsonMembers;", "const dense = false;")],
    "walkonly": [(J, "    if (scan === 1) {\n        const dense", "    if (false) {\n        const dense")],
    "nodup": [(J, "if (more) ok = false; // more members than keys: a duplicate key", "")],
    "nocand": [(J, "    if (!__JSON_CANDIDATE_ANY.test(text)) return false;", "    return false;")],
    "notok": [(J, "function __jsonTokenScan(text) {\n", "function __jsonTokenScan(text) {\n    return false;\n")],
}
EXPECT_RED = {"nodup", "nocand", "notok"}

INTEGRAL_FLOATS = ["36.0", "36.00", "0.0", "-0.0", "1e5", "1E5", "1.5e3", "1e+16", "-2.0E+2", "12.0e-1",
                   "1e400", "-1e400", "100.000e0", "5e0", "7.0"]
FLOATS = ["2.5", "-0.25", "1e-5", "3.141592653589793", "1.0012857142857143", "6.02e23", "1.25e1", "0.1"]
STR_BODIES = ["x", "", "12.0", "1e5", "a\\\"b", "\\\\", "\\\\\\\"", "\\u0022", "\\u0031.0", "v1.0 e+5",
              "true", "line\\nbreak", "\\\\\\\\\\\"1.0\\\"", "é中", "x.e"]
KEYS = ["a", "b", "id", "score", "0", "1", "10", "a\\u0062", "ab", "__proto__", "constructor", "", "e", "1.0"]


def ws(r):
    return r.choice(["", "", "", " ", "\n", "\t ", "  \r\n"])


def number(r):
    k = r.random()
    if k < 0.3:
        return r.choice(INTEGRAL_FLOATS)
    if k < 0.5:
        return r.choice(FLOATS)
    if k < 0.65:
        return str(r.choice([2**53 - 1, 2**53, 2**53 + 1, -(2**53) - 3, 2**63, 10**20 + 7, -(10**30)]))
    if k < 0.7:
        return str(r.randrange(10**80, 10**300))
    return str(r.randrange(-1000, 100000))


def scalar(r):
    k = r.random()
    if k < 0.55:
        return number(r)
    if k < 0.8:
        return '"' + r.choice(STR_BODIES) + '"'
    return r.choice(["true", "false", "null"])


def value(r, depth):
    k = r.random()
    if depth >= 4 or k < 0.4:
        return scalar(r)
    if k < 0.7:
        items = [value(r, depth + 1) for _ in range(r.randrange(0, 5))]
        return "[" + ws(r) + ("," + ws(r)).join(it + ws(r) for it in items) + "]"
    keys = [r.choice(KEYS) for _ in range(r.randrange(0, 5))]
    if keys and r.random() < 0.35:  # a duplicate key, often with a number-typed value on both sides
        keys.insert(r.randrange(len(keys) + 1), r.choice(keys))
    members = [ws(r) + '"' + key + '"' + ws(r) + ":" + ws(r) + value(r, depth + 1) + ws(r) for key in keys]
    return "{" + ",".join(members) + ("" if members else ws(r)) + "}"


def gen_docs(n):
    r = random.Random(SEED)
    docs = []
    while len(docs) < n:
        d = ws(r) + value(r, 0) + ws(r)
        try:
            pyjson.loads(d)
        except ValueError:
            continue
        docs.append(d)
    # pinned rows: the review's shapes, and the patch walk's own edges
    docs += [
        '[{"id": 1, "ok": true}, {"id": 2, "ok": false, "v": 36.0}]',
        '{"a": 1.0, "b": 2, "a": 1}', '{"a": "x", "b": 1.0, "a": 1}', '{"a": [1.0], "a": [2]}',
        '{"__proto__": 1.0, "x": 9007199254740993}', '{"constructor": 2.0}', '{"": 3.0, "a\\u0062": 4}',
        '{"b": 1, "0": 1.0, "c": 18446744073709551616}', '[1, "\\\\", 2.0]', '["\\\\\\"1.0", 3, 4.0]',
        '[' + ", ".join(str(i) for i in range(300)) + ', 1e2]', '{"k": "' + "lorem 12345.678 ipsum " * 50 + '", "n": 7}',
        '{"k": "' + "lorem 1.0 ipsum " * 50 + '", "n": 7.0}', '1.0', ' 1e5 ', '-0.0', '9007199254740993', '[]', '{}',
    ]
    return docs


NODE = """import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const src = process.argv[2];
const json = await import(pathToFileURL(src + "/stdlib/json.js").href);
const { pyRepr } = await import(pathToFileURL(src + "/operators.js").href);
const docs = JSON.parse(readFileSync(process.argv[3], "utf8"));
const out = [];
for (const d of docs) {
    try { out.push(pyRepr(json.loads(d))); } catch (e) { out.push("ERR " + (e.constructor.__name__ || e.constructor.name)); }
}
console.log(out.join("\\n"));
"""
ORACLE = """import json, sys
docs = json.load(open(sys.argv[1], encoding="utf-8"))
for d in docs:
    try:
        print(repr(json.loads(d)))
    except Exception as e:
        print("ERR " + type(e).__name__)
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--docs", type=int, default=4000)
    ap.add_argument("--mutant", choices=sorted(MUTANTS))
    ap.add_argument("--json")
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="backslashreplace")
    SCRATCH.mkdir(parents=True, exist_ok=True)
    docs = gen_docs(a.docs)
    df = SCRATCH / "docs.json"
    df.write_text(pyjson.dumps(docs), encoding="utf-8")
    (SCRATCH / "oracle.py").write_text(ORACLE, encoding="utf-8")
    (SCRATCH / "run.mjs").write_text(NODE, encoding="utf-8")
    rc, want, err = L.spawn.run_capped(L.spawn.oracle_argv() + ["-X", "utf8", str(SCRATCH / "oracle.py"), str(df)],
                                       cwd=str(SCRATCH), timeout=60, oracle=True, out_limit=L.OUT_LIMIT)
    if rc != 0:
        sys.exit(f"oracle failed: {err[:500]}")
    rt = L.RUNTIME_DIR
    if a.mutant:
        rt = L.mutant_runtime(SCRATCH / f"mut_{a.mutant}", MUTANTS[a.mutant])
    rc, got, err = L.spawn.run_capped(["node", str(SCRATCH / "run.mjs"), str(rt / "src"), str(df)],
                                      cwd=str(SCRATCH), timeout=60, out_limit=L.OUT_LIMIT)
    if rc != 0:
        sys.exit(f"node failed: {err[:500]}")
    bad, shown = L.compare_lines(want, got)
    print(f"seed {SEED}; {len(docs)} documents; mutant {a.mutant}; {bad} rows differ from CPython")
    for s in shown:
        print("  " + s)
    if a.json:
        Path(a.json).write_text(pyjson.dumps({"seed": SEED, "docs": len(docs), "mutant": a.mutant, "bad": bad,
                                              "shown": shown}, indent=1), encoding="utf-8")
    want_red = a.mutant in EXPECT_RED
    ok = (bad > 0) if want_red else (bad == 0)
    print(("GREEN" if ok else "FAILED") + (" (control RED as required)" if want_red and ok else ""))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
