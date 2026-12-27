// O10: the cost of a `__name__` read on compiler output, against regular JavaScript (`const name = "app"`), with A/A.
//     node benchmarks/858_module_name/run.mjs <pyths head> <runtime head> <pyths main> <runtime main> <node>[,<node>..]
import { spawnSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
const [HEAD, RH, MAIN, RM, NODES] = process.argv.slice(2);
const W = mkdtempSync(path.join(tmpdir(), "bn_"));
const N = 200; // modules of the many-modules row
const run = (c, a, cwd) => { const r = spawnSync(c, a, { encoding: "utf8", cwd, env: { ...process.env, PYTHS_NO_CACHE: "1" } }); if (r.status) throw new Error(r.stdout + r.stderr); return r.stdout; };
const tree = (name, pyths, runtime) => {
    const D = path.join(W, name); mkdirSync(D);
    writeFileSync(path.join(D, "package.json"), '{"type":"module"}');
    cpSync(runtime, path.join(D, "node_modules/pyths-runtime"), { recursive: true, filter: (p) => !/[\\/](node_modules|scripts)([\\/]|$)/.test(path.relative(runtime, p)) });
    writeFileSync(path.join(D, "m.ps"), "def name_of():\n    return __name__\n");
    run(pyths, ["compile", "m.ps", "-o", "m.js", "--no-dts", "--quiet"], D);
    const js = readFileSync(path.join(D, "m.js"), "utf8");
    const expr = /return (.*__pyModName\(.*);/.exec(js)[1]; // the emitted read, as the compiler wrote it
    // one read loop, in a file whose own name is the module's; `S.name` keeps the loop from being folded away
    const loop = (id, e) => `const run_${id} = (n) => { let c = 0; for (let i = 0; i < n; i++) if ((${e}) === S.name) c++; return c; };\n`;
    writeFileSync(path.join(D, "read.js"), `import { __pyModName } from "pyths-runtime";\nvar $modname;\nconst regular = import.meta.url.length ? ["__main__", "m"][+(globalThis.imported ?? 0)] : "";\nexport const S = { name: regular };\n`
        + loop("a", "regular") + loop("b", "regular") + loop("c", expr.replaceAll('"m", "m"', '"m", "read"')) + loop("d", expr.replaceAll('"m", "m"', '"m", "read"'))
        + `const R = { a: [], b: [], c: [], d: [] }, F = { a: run_a, b: run_b, c: run_c, d: run_d }, K = ${name === "main" ? 20000 : 3000000};\n`
        + `for (let r = 0; r < 25; r++) for (const k of (r % 2 ? "abcd" : "dcba")) { const t = process.hrtime.bigint(); const c = F[k](K); const e = Number(process.hrtime.bigint() - t) / K; if (c !== K) throw new Error(k + " " + c); if (r > 4) R[k].push(e); }\n`
        + `const med = (x) => x.sort((p, q) => p - q)[x.length >> 1]; console.log(JSON.stringify(Object.fromEntries(Object.entries(R).map(([k, v]) => [k, { med: med(v), min: Math.min(...v) }]))));\n`);
    writeFileSync(path.join(D, "imports.js"), 'globalThis.imported = 1;\nawait import("./read.js");\n');
    for (let i = 0; i < N; i++) writeFileSync(path.join(D, `m${i}.js`), js.replaceAll('"m", "m"', `"m${i}", "m${i}"`));
    writeFileSync(path.join(D, "many.js"), Array.from({ length: N }, (_, i) => `import { name_of as f${i} } from "./m${i}.js";\n`).join("")
        + `const F = [${Array.from({ length: N }, (_, i) => `f${i}`)}];\nconst go = () => { const t = process.hrtime.bigint(); for (const f of F) f(); return Number(process.hrtime.bigint() - t) / 1e6; };\nconst t0 = process.hrtime.bigint(); F[0](); const one = Number(process.hrtime.bigint() - t0) / 1e6;\nconsole.log(JSON.stringify([one, go(), go()]));\n`);
    return D;
};
const H = tree("head", HEAD, path.resolve(RH)), M = tree("main", MAIN, path.resolve(RM));
const f = (x) => x.toFixed(2);
const med = (x) => x.sort((a, b) => a - b)[x.length >> 1];
for (const stat of ["min", "med"]) {
    console.log(`one read, ns, ${stat === "min" ? "the fastest of 20 loops" : "\nthe median of 20 loops"}; A/A = the same code measured twice\nNode | module | regular JavaScript | A/A | emitted | A/A | emitted / regular | emitted - regular | main`);
    for (const n of NODES.split(",")) for (const [kind, file] of [["started", "read.js"], ["imported", "imports.js"]]) {
        const h = JSON.parse(run(n, [file], H)), v = (k) => h[k][stat];
        let m; try { m = f(JSON.parse(run(n, [file], M)).c[stat]); } catch { m = "wrong name"; }
        console.log(`${run(n, ["--version"]).trim()} | ${kind} | ${f(v("a"))} | ${f(v("b") / v("a"))}x | ${f(v("c"))} | ${f(v("d") / v("c"))}x | ${f(v("c") / v("a"))}x | ${f(v("c") - v("a"))} | ${m}`);
    }
}
console.log(`\n${N} imported modules that each read it once, ms (medians of 9 processes)\nNode | tree | the first module | all ${N}, first read | all ${N}, second read`);
for (const n of NODES.split(",")) for (const [t, D] of [["head", H], ["head (A/A)", H], ["main", M]]) {
    const r = Array.from({ length: 9 }, () => JSON.parse(run(n, ["many.js"], D)));
    console.log(`${run(n, ["--version"]).trim()} | ${t} | ${[0, 1, 2].map((i) => med(r.map((x) => x[i])).toFixed(3)).join(" | ")}`);
}
rmSync(W, { recursive: true, force: true });
