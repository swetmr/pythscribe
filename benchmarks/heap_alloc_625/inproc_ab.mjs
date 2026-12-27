// In-process paired A/B sampler: one node process imports build A's and build B's rewired js+wasm glue (each its
// own module instance, also when A and B are the same file: the A/A control), warms both up, then takes `blocks`
// samples of each, interleaved and order-alternating per block. A sample is the wall time (ns) of `iters` calls.
// Prints one JSON line {a_ns: [...], b_ns: [...]}.
//   node inproc_ab.mjs <glueA> <glueB> <fn> <argsA-json> <argsB-json> <blocks> <iters>
// argsB differs from argsA only in the paired negative control (a real, larger workload on side B).
import { pathToFileURL } from "node:url";
const [ga, gb, fn, aj, bj, blocks, iters] = process.argv.slice(2);
const A = (await import(pathToFileURL(ga).href + "?side=a"))[fn];
const B = (await import(pathToFileURL(gb).href + "?side=b"))[fn];
const argsA = JSON.parse(aj), argsB = JSON.parse(bj);
const n = +iters;
let sink = 0;
for (let i = 0; i < Math.max(200, 4 * n); i++) { sink += Number(A(...argsA)); sink += Number(B(...argsB)); }
const a_ns = [], b_ns = [];
const one = (f, args, out) => {
  const t0 = process.hrtime.bigint();
  for (let i = 0; i < n; i++) sink += Number(f(...args));
  out.push(Number(process.hrtime.bigint() - t0));
};
for (let k = 0; k < +blocks; k++) {
  if (k % 2 === 0) { one(A, argsA, a_ns); one(B, argsB, b_ns); } else { one(B, argsB, b_ns); one(A, argsA, a_ns); }
}
if (!Number.isFinite(sink)) { console.error("non-finite sink"); process.exit(2); }
console.log(JSON.stringify({ a_ns, b_ns }));
