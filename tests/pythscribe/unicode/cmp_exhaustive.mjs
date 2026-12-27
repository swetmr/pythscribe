// V-U9 exhaustive leg (A.4-U validation V-U9, requirements 3.5): the SHIPPED string order -- pyLt (whose two-string
// arm is __ucdCmp), pySorted and the `.sort(__pyStrKeyCmp)` key comparator -- over every ordered pair of the
// boundary string set, against CPython's sorted order and its direct `<` samples.
// Run: node cmp_exhaustive.mjs <runtime src dir> <oracle json> [full]; prints one JSON line (`full` also checks
// pyGt / pyLe / pyGe on every pair).
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import path from "node:path";

const [dir, oraclePath, mode] = process.argv.slice(2);
const full = mode === "full";
const mod = (f) => import(pathToFileURL(path.join(dir, f)).href);
const { pyLt, pyGt, pyLe, pyGe } = await mod("operators.js");
const { pySorted } = await mod("runtime.js");
const { __pyStrKeyCmp } = await mod("ucd.js");
const D = JSON.parse(readFileSync(oraclePath, "utf8"));
const S = D.order;
const n = S.length;
const t0 = Date.now();
let pairsBad = 0, otherOpsBad = 0;
const ex = [];
for (let i = 0; i < n; i++) {
    const a = S[i];
    for (let j = 0; j < n; j++) {
        const b = S[j];
        const lt = pyLt(a, b);
        if (lt !== (i < j)) {
            pairsBad++;
            if (ex.length < 3) ex.push([a, b].map((s) => [...Array(s.length).keys()].map((k) => s.charCodeAt(k).toString(16)).join(" ")));
        }
        if (full && (pyGt(a, b) !== (i > j) || pyLe(a, b) !== (i <= j) || pyGe(a, b) !== (i >= j))) otherOpsBad++;
    }
}
let samplesBad = 0;
for (const [a, b, want] of D.samples) if (pyLt(a, b) !== want) samplesBad++;
// a deterministic shuffle, then the two sorting authorities
const sh = S.slice();
let seed = 12345;
for (let k = sh.length - 1; k > 0; k--) {
    seed = (seed * 1103515245 + 12345) >>> 0;
    const r = seed % (k + 1);
    [sh[k], sh[r]] = [sh[r], sh[k]];
}
const sortedOk = pySorted(sh).every((s, k) => s === S[k]);
const keyCmpOk = sh.slice().sort(__pyStrKeyCmp).every((s, k) => s === S[k]);
console.log(JSON.stringify({ n, pairs: n * n, pairsBad, otherOpsBad, samples: D.samples.length, samplesBad, sortedOk,
    keyCmpOk, ex, ms: Date.now() - t0 }));
