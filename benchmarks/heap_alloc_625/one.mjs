// One timed sample: import a rewired js+wasm glue, call `fn(...args)` `iters` times after a warm-up, print the ns.
import { pathToFileURL } from "node:url";
const [glue, fn, argsJson, iters] = process.argv.slice(2);
const g = await import(pathToFileURL(glue).href);
const f = g[fn];
const args = JSON.parse(argsJson);
let sink = 0;
for (let i = 0; i < Math.max(3, iters >> 2); i++) sink += Number(f(...args));
const t0 = process.hrtime.bigint();
for (let i = 0; i < +iters; i++) sink += Number(f(...args));
const t1 = process.hrtime.bigint();
console.log(String(t1 - t0), Number.isFinite(sink) ? "" : "nan");
