// #493a M2 marshalling microbench -- the node half (driven by run.py; see README.md).
//
//   node --expose-gc bench.mjs <config.json>
//
// config: { runtime: <file URL of runtime/src/index.js>, n, rounds, warmup,
//           variants: [{ label, glue: <file URL of kernels.glue.js> }, ...] }
//
// Every sample is ONE call of a shipped js+wasm glue export on a FRESH copy of the case's input
// (the copy and a gc() are outside the timed region). The variants are INTERLEAVED: each round
// times every variant once per case, in an order rotated per round, so drift hits all arms alike.
// Results are CONSUMED: every return value and two read-back elements feed a checksum printed in
// the output, and an untimed validation pass compares the read-back lists of every variant.
import { performance } from "node:perf_hooks";
import { readFileSync } from "node:fs";

const cfg = JSON.parse(readFileSync(process.argv[2], "utf-8"));
const { __pyF } = await import(cfg.runtime);
const n = cfg.n;
const mods = [];
for (const v of cfg.variants) mods.push({ label: v.label, m: await import(v.glue) });

// the inputs: what compiled PythScribe code hands a kernel (an integer-valued float is the runtime's
// boxed PyFloat, `__pyF`; a non-integer float a plain Number; an int a Number; a bool a boolean)
const mk = (f) => { const a = new Array(n); for (let i = 0; i < n; i++) a[i] = f(i); return a; };
const CASES = [
  { name: "list[float] non-integer (read-only)", fn: "rf", input: mk((i) => i + 0.5) },
  { name: "list[float] integer-valued boxed (read-only)", fn: "rf", input: mk((i) => __pyF(i)) },
  { name: "list[int] (read-only)", fn: "ri", input: mk((i) => i) },
  { name: "list[bool] (read-only)", fn: "rb", input: mk((i) => i % 3 === 0) },
  { name: "list[float] non-integer (kernel writes every element)", fn: "wf", input: mk((i) => i + 0.5) },
  { name: "list[float] integer-valued boxed (kernel writes every element)", fn: "wf", input: mk((i) => __pyF(i)) },
];

const show = (v) => {
  if (v != null && v.__pyfloat__ === true) return "float(" + (Object.is(v.valueOf(), -0) ? "-0" : v.valueOf()) + ")";
  if (typeof v === "number") return (Number.isInteger(v) ? "int(" : "float(") + (Object.is(v, -0) ? "-0" : v) + ")";
  return typeof v + "(" + String(v) + ")";
};
const reprOf = (v) => (v != null && v.__pyfloat__ === true) ? "float" : typeof v === "number" ? (Number.isInteger(v) ? "int" : "float") : typeof v;

let sink = 0;
const consume = (r, xs) => {
  const a = xs[0], b = xs[n - 1];
  sink += (r == null ? 0 : Number(typeof r === "object" ? r.valueOf() : r)) + Number(typeof a === "object" ? a.valueOf() : a) + Number(typeof b === "object" ? b.valueOf() : b);
};

const one = (mod, c) => {
  const xs = c.input.slice();
  globalThis.gc();
  const t0 = performance.now();
  const r = mod.m[c.fn](xs);
  const t1 = performance.now();
  consume(r, xs);
  return t1 - t0;
};

// warm-up (untimed): every variant x case
for (let w = 0; w < cfg.warmup; w++) for (const c of CASES) for (const mod of mods) one(mod, c);

const samples = {}; // case -> label -> [ms]
for (const c of CASES) { samples[c.name] = {}; for (const mod of mods) samples[c.name][mod.label] = []; }
for (let r = 0; r < cfg.rounds; r++) {
  for (const c of CASES) {
    for (let k = 0; k < mods.length; k++) {
      const mod = mods[(k + r) % mods.length];
      samples[c.name][mod.label].push(one(mod, c));
    }
  }
}

// untimed validation: the read-back list (every element's repr + value) of each variant, per case
const validation = {};
for (const c of CASES) {
  validation[c.name] = {};
  for (const mod of mods) {
    const xs = c.input.slice();
    const r = mod.m[c.fn](xs);
    const reprs = {};
    for (const e of xs) reprs[reprOf(e)] = (reprs[reprOf(e)] || 0) + 1;
    let h = 0;
    for (let i = 0; i < n; i++) { const e = xs[i]; h = (h * 31 + (typeof e === "object" ? e.valueOf() : Number(e))) % 1e15; }
    validation[c.name][mod.label] = { ret: show(r), reprs, valueHash: h, first: show(xs[0]), last: show(xs[n - 1]) };
  }
}

console.log(JSON.stringify({ n, rounds: cfg.rounds, samples, validation, checksum: sink }));
