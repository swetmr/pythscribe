// #576 paired NEGATIVE CONTROL for corpus.d/isqrt_576.json. The corpus rows run
// in run.mjs against CPython; this script proves those rows DISCRIMINATE: it
// drives every row through the shipped compiler + (a) the real runtime and
// (b) a scratch COPY of the runtime whose math.isqrt is replaced by the
// plausible wrong method (double sqrt, no __index__ guard, no ValueError).
// The control passes only when (a) equals CPython on every row AND (b)
// differs from CPython on the rows that pin exactness / the error contract.
// The repo tree is never touched.
//
//   PYTHS_BIN=<pyths> PYTHS_ORACLE_PYTHON="py -3.14" node tests/differential/isqrt_576_control.mjs
import { spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { spawnOracleProgram } from "./oracle_python.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..", "..");
const PYTHS = process.env.PYTHS_BIN || path.join(ROOT, "target", "release", process.platform === "win32" ? "pyths.exe" : "pyths");
const ROWS = JSON.parse(readFileSync(path.join(HERE, "corpus.d", "isqrt_576.json"), "utf8"));

const TEMPS = [];
const scratch = (p) => { const d = mkdtempSync(path.join(os.tmpdir(), p)); TEMPS.push(d); return d; };
process.on("exit", () => { for (const d of TEMPS) { try { rmSync(d, { recursive: true, force: true }); } catch { /* best effort */ } } });

// A harness error (compile/node/oracle failure) fails the whole control — it
// is never counted as "the row differs".
function harness(msg) { console.error(`[isqrt-control] HARNESS ERROR: ${msg}`); process.exit(2); }

function cpython(row) {
    const r = spawnOracleProgram(`${row._setup}\nimport sys\nsys.stdout.write(repr(${row.expr}))`,
        { encoding: "utf8", env: { ...process.env, PYTHONIOENCODING: "utf-8" } });
    if (r.status !== 0) harness(`oracle failed on ${row.id}: ${r.stderr}`);
    return r.stdout;
}

const OUT = scratch("isqrt576-");
const compiled = new Map();
for (const row of ROWS) {
    const ps = path.join(OUT, `${row.id}.ps`);
    writeFileSync(ps, `${row._setup}\nprint(repr(${row.expr}))\n`, "utf8");
    const c = spawnSync(PYTHS, ["compile", ps], { encoding: "utf8", env: { ...process.env, PYTHS_NO_CACHE: "1" } });
    if (c.status !== 0) harness(`compile failed on ${row.id}: ${c.stderr}`);
    compiled.set(row.id, readFileSync(ps.replace(/\.ps$/, ".js"), "utf8"));
}

function runAll(runtimeSrc) {
    const idx = pathToFileURL(path.join(runtimeSrc, "index.js")).href;
    const out = new Map();
    for (const row of ROWS) {
        const js = compiled.get(row.id)
            .replace(/from\s+["']pyths-runtime\/stdlib\/([a-zA-Z0-9_]+)["']/g,
                (_m, mod) => `from "${pathToFileURL(path.join(runtimeSrc, "stdlib", `${mod}.js`)).href}"`)
        // #534 C6: the link prologue and the never-inline runtime modules (crm/<f>, crm_link, refused)
        .replace(/(import\s+|from\s+)["']pyths-runtime\/(crm\/[a-z0-9_]+|crm_link|refused)["']/g, (_m, kw, sub) =>
            `${kw}"${pathToFileURL(path.join(runtimeSrc, `${sub}.js`)).href}"`)
            .replace(/from\s+["']pyths-runtime["']/g, `from "${idx}"`);
        const f = path.join(OUT, `${row.id}.${path.basename(runtimeSrc)}.mjs`);
        writeFileSync(f, js, "utf8");
        const n = spawnSync("node", [f], { encoding: "utf8" });
        if (n.status !== 0) harness(`node failed on ${row.id}: ${n.stderr}`);
        out.set(row.id, n.stdout.replace(/\r?\n$/, ""));
    }
    return out;
}

// The mutant: the plausible wrong method (double sqrt — inexact past 2**52,
// accepts floats/str via ToNumber, NaN instead of ValueError).
const REAL = path.join(ROOT, "runtime", "src");
const MUT = path.join(scratch("isqrt576rt-"), "mutant");
cpSync(REAL, MUT, { recursive: true, filter: (s) => !/\.test\.|\.map$/.test(s) });
const mathJs = path.join(MUT, "stdlib", "math.js");
const src = readFileSync(mathJs, "utf8");
const anchor = "export function isqrt(n) {";
if (!src.includes(anchor)) harness("math.isqrt anchor missing from runtime/src/stdlib/math.js");
writeFileSync(mathJs, src.replace(anchor, `${anchor}\n    return Math.floor(Math.sqrt(Number(n)));`), "utf8");

const want = new Map(ROWS.map((r) => [r.id, cpython(r)]));
const real = runAll(REAL);
const mut = runAll(MUT);

let ok = true;
for (const r of ROWS) {
    if (real.get(r.id) !== want.get(r.id)) {
        ok = false;
        console.log(`  REAL != CPython ${r.id}: cpython=${JSON.stringify(want.get(r.id))} pythscribe=${JSON.stringify(real.get(r.id))}`);
    }
}
// Rows that MUST catch the mutant (exactness past 2**53 + the error contract).
const MUST_CATCH = ["isq576_sq_big", "isq576_neg", "isq576_float", "isq576_str", "isq576_none", "isq576_index_obj"];
const caught = ROWS.filter((r) => mut.get(r.id) !== want.get(r.id)).map((r) => r.id);
for (const id of MUST_CATCH) {
    if (!caught.includes(id)) { ok = false; console.log(`  CONTROL GREEN (must be RED): ${id} mutant=${JSON.stringify(mut.get(id))}`); }
}
console.log(`[isqrt-control] real==CPython on ${ROWS.filter((r) => real.get(r.id) === want.get(r.id)).length}/${ROWS.length}; mutant caught on ${caught.length}/${ROWS.length}: ${caught.join(", ")}`);
console.log(ok ? "[isqrt-control] PASS" : "[isqrt-control] FAIL");
process.exit(ok ? 0 : 1);
