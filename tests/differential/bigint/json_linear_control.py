#!/usr/bin/env python3
"""Paired control of runtime/src/bigint_completion.test.mjs "I5 json.loads stays linear on a long digit run".

    python tests/differential/bigint/json_linear_control.py

Runs the SAME bounded check (a ~1 MB digit run inside a string literal in a token-dense document, with
'.'/'e' and 10**4 ints beside it: json.loads must finish in < 2 s) on (1) the shipped runtime -> must be GREEN, and (2) a runtime
copy whose float-token scan is the pre-fix regex over the raw text
(`/\\d+\\.\\d+(?:[eE][+-]?\\d+)?|\\d+[eE][+-]?\\d+/g`, which backtracks quadratically on a digit run) -> must
be RED (over the bound, or killed by the 60 s cap). Exit 0 iff both hold.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lanes as L  # noqa: E402

SCRATCH = L.REPO / "target" / "bigint_json_linear_control"
OLD_SCAN = r'''const __JSON_FLOAT_TOKEN = /\d+\.\d+(?:[eE][+-]?\d+)?|\d+[eE][+-]?\d+/g;
function __jsonHasIntegralFloatToken(text) {
    __JSON_FLOAT_TOKEN.lastIndex = 0;
    let m;
    while ((m = __JSON_FLOAT_TOKEN.exec(text)) !== null) {
        if (Number.isInteger(Number(m[0]))) return true;
    }
    return false;
}
function __jsonHasIntegralFloatToken_linear(text) {'''
CHECK = """import { pathToFileURL } from "node:url";
const json = await import(pathToFileURL(process.argv[2]).href);
const run = "1".repeat(1 << 20);
// token-dense (10**4 int members beside the run), so loads takes the candidate SCAN over the whole
// text (a string-dense text goes to the lockstep walk instead and would not exercise the scan)
const ints = Array.from({ length: 10000 }, (_, i) => String(i)).join(", ");
const doc = "[\\"" + run + "\\", " + ints + ", \\"x.e\\", 2.5, 1e5]";
const t0 = performance.now();
const v = json.loads(doc);
const ms = performance.now() - t0;
console.log(ms < 2000 && v[0].length === run.length ? "GREEN" : "RED", ms.toFixed(0) + " ms");
"""


def check(runtime_dir: Path) -> str:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    js = SCRATCH / "check.mjs"
    js.write_text(CHECK, encoding="utf-8")
    rc, out, err = L.spawn.run_capped(["node", str(js), str(runtime_dir / "src" / "stdlib" / "json.js")],
                                      cwd=str(SCRATCH), timeout=60)
    return out.strip() or f"RED (rc={rc}: killed or crashed)"


def main() -> int:
    shipped = check(L.RUNTIME_DIR)
    mut = L.mutant_runtime(SCRATCH / "mut_regex", [(
        "stdlib/json.js", "function __jsonHasIntegralFloatToken(text) {", OLD_SCAN)])
    mutant = check(mut)
    print(f"shipped runtime: {shipped}")
    print(f"pre-fix regex mutant: {mutant}")
    ok = shipped.startswith("GREEN") and mutant.startswith("RED")
    print("json linear-time control: " + ("GREEN (shipped bounded, mutant RED)" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
