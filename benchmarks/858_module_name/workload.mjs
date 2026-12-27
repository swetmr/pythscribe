// The workload row: one loop that reads `__name__` until the total is at millisecond scale, against the same loop in
// regular JavaScript, with A/A.
//     node benchmarks/858_module_name/workload.mjs <pyths> <runtime> <node>[,<node>..]
import { spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
const [PYTHS, RT, NODES] = process.argv.slice(2);
const D = mkdtempSync(path.join(tmpdir(), "wl_")), runtime = path.resolve(RT);
const run = (c, a) => { const r = spawnSync(c, a, { encoding: "utf8", cwd: D, env: { ...process.env, PYTHS_NO_CACHE: "1" } }); if (r.status) throw new Error(r.stdout + r.stderr); return r.stdout; };
writeFileSync(path.join(D, "package.json"), '{"type":"module"}');
cpSync(runtime, path.join(D, "node_modules/pyths-runtime"), { recursive: true, filter: (p) => !/[\\/](node_modules|scripts)([\\/]|$)/.test(path.relative(runtime, p)) });
const loop = (f, name) => `def ${f}(n: int) -> int:\n    c = 0\n    for i in range(n):\n        if ${name} == "__main__":\n            c += 1\n    return c\n\n`;
writeFileSync(path.join(D, "w.ps"), 'WORD = "__main__"\n\n' + loop("reads", "__name__") + loop("constant", "WORD"));
run(PYTHS, ["compile", "w.ps", "-o", "w.js", "--no-dts", "--quiet"]);
const js = readFileSync(path.join(D, "w.js"), "utf8");
const read = /\(\$modname \?\?= __pyModName\([^()]*\)\)/.exec(js)[0]; // the emitted read, as the compiler wrote it
const regular = (id, e) => `const ${id} = (n) => { let c = 0; for (let i = 0; i < n; i++) if (${e} === S.name) c += 1; return c; };\n`;
// S.name keeps the regular loop from being folded away; the file is started, so its name is "__main__"
writeFileSync(path.join(D, "w.js"), js + '\nconst S = { name: "__main__" }, NAME = import.meta.url.length ? "__main__" : "";\n'
    + regular("a", "NAME") + regular("b", "NAME") + regular("c", read) + regular("d", read)
    + `const F = { a, b, c, d, e: reads, f: reads2, g: constant }, K = 1000000, R = {};\n`
    + `for (let r = 0; r < 30; r++) for (const k of r % 2 ? "abcdefg" : "gfedcba") { const t = process.hrtime.bigint(); const n = F[k](K); const ms = Number(process.hrtime.bigint() - t) / 1e6; if (n !== K) throw new Error(k + n); if (r > 9) (R[k] ??= []).push(ms); }\n`
    + `console.log(JSON.stringify(Object.fromEntries(Object.entries(R).map(([k, v]) => [k, v.sort((p, q) => p - q)[v.length >> 1]]))));\n`
    + /export function reads\(n\) \{[\s\S]*?\n\}\n/.exec(js)[0].replace("export function reads", "function reads2"));
const f = (x) => x.toFixed(2), med = (x) => x.sort((p, q) => p - q)[x.length >> 1];
console.log("1,000,000 reads in one loop, ms per loop (median of 20 loops, then of 7 processes)\nNode | regular | A/A | regular loop with the emitted read | A/A | / regular | compiled loop | A/A | / regular | compiled loop, a module constant in place of __name__ | compiled loop / that");
for (const n of NODES.split(",")) {
    const rows = Array.from({ length: 7 }, () => JSON.parse(run(n, ["w.js"]))), v = (k) => med(rows.map((r) => r[k]));
    console.log([run(n, ["--version"]).trim(), f(v("a")), f(v("b") / v("a")) + "x", f(v("c")), f(v("d") / v("c")) + "x", f(v("c") / v("a")) + "x", f(v("e")), f(v("f") / v("e")) + "x", f(v("e") / v("a")) + "x", f(v("g")), f(v("e") / v("g")) + "x"].join(" | "));
}
rmSync(D, { recursive: true, force: true });
