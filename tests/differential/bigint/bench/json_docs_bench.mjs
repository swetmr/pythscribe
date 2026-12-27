// Runtime-level B1 check (spec 15-10-26-lib-bigint-completion, review r1 B1): json.loads of the
// review documents against TWO runtime trees, interleaved, best of R rounds x N loads.
//
//   node tests/differential/bigint/bench/json_docs_bench.mjs <main runtime/src> <cand runtime/src> <docs dir>
//
// The documents come from json_docs.py (the same definitions the gated V-B10 cells use). Prints
// one row per document: main ms, cand ms, ratio, and whether the two parses print the same repr.
// GATE: every document marked correct-on-main (_correct_on_main.txt) must be within 1.2x of main,
// else exit 1. Paired control: the pre-fix runtime (e9cf4425's runtime/src) as <cand> must exit 1.
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const [mainSrc, candSrc, docsDir] = process.argv.slice(2);
const load = async (src) => ({
    json: await import(pathToFileURL(path.resolve(src, "stdlib/json.js")).href),
    rt: await import(pathToFileURL(path.resolve(src, "index.js")).href),
});
const M = await load(mainSrc);
const C = await load(candSrc);
const R = Number(process.env.ROUNDS || 9), N = Number(process.env.LOADS || 30);
const time = (f, text) => {
    const t0 = performance.now();
    for (let i = 0; i < N; i++) f(text);
    return (performance.now() - t0) / N;
};
const okOnMain = new Map(fs.readFileSync(path.join(docsDir, "_correct_on_main.txt"), "utf8").trim().split(/\r?\n/)
    .map((l) => l.trim().split(" ")).map(([n, ok]) => [n, ok === "1"]));
let red = 0;
for (const file of fs.readdirSync(docsDir).filter((f) => f.endsWith(".json")).sort()) {
    const text = fs.readFileSync(path.join(docsDir, file), "utf8");
    let bm = Infinity, bc = Infinity;
    for (let r = 0; r < R; r++) {
        if (r % 2) { bc = Math.min(bc, time(C.json.loads, text)); bm = Math.min(bm, time(M.json.loads, text)); }
        else { bm = Math.min(bm, time(M.json.loads, text)); bc = Math.min(bc, time(C.json.loads, text)); }
    }
    const same = M.rt.pyRepr(M.json.loads(text)) === C.rt.pyRepr(C.json.loads(text));
    const name = file.replace(/\.json$/, "");
    const gated = okOnMain.get(name) === true;
    const isRed = gated && bc / bm > 1.2;
    if (isRed) red++;
    console.log(`${name.padEnd(22)} ${String(text.length).padStart(7)} main ${bm.toFixed(3)} cand ${bc.toFixed(3)} ratio ${(bc / bm).toFixed(2)} sameRepr ${same}${gated ? "" : " (wrong on main: reported)"}${isRed ? " RED" : ""}`);
}
console.log(red ? `GATE RED (${red} correct-on-main document(s) over 1.2x)` : "GATE GREEN");
process.exit(red ? 1 : 0);
