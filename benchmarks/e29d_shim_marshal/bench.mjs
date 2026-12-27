// The list-marshalling cost of the `list_buffer.mjs` shim `call` (the pip node lane, the Streamlit and Gradio hosts):
// paired, interleaved variants of the shim over the same compiled kernels.
//
//   node --expose-gc bench.mjs <config.json>
//
// config: { art: <__pythscribe__ dir>, rounds, variants: [{ label, shim: <file URL> }, ...] }
// One sample = one `call` on a fresh copy of the case's input (the copy and a gc() are outside the timed region), on
// an instance created once per variant. Each round times every variant once per case, in an order rotated per round.
// Results feed a printed checksum. Reported per case: each variant's median ms, and the median of the PAIRED per-round
// ratios against the first variant with the min / max round ratio.
import { performance } from "node:perf_hooks";
import { readFileSync } from "node:fs";

const cfg = JSON.parse(readFileSync(process.argv[2], "utf-8"));
const V = [];
for (const v of cfg.variants) {
  const ffi = await import(v.shim);
  const k = {};
  for (const fn of ["fpick", "ipick", "bpick", "fscale", "apick", "a2pick", "ascale", "a2sum", "la2sum", "flasum", "flsum"]) k[fn] = await ffi.instantiate(readFileSync(`${cfg.art}/${fn}/${fn}.wasm`));
  V.push({ label: v.label, ffi, k });
}
const mk = (n, f) => { const a = new Array(n); for (let i = 0; i < n; i++) a[i] = f(i); return a; };
const CASES = [];
for (const n of [8, 1000, 200000]) {
  CASES.push({ name: `list[float] plain Array n=${n}`, fn: "fpick", types: ["list[float]", "int"], rt: "float", input: mk(n, (i) => i + 0.5) });
  CASES.push({ name: `list[float] Float64Array n=${n}`, fn: "fpick", types: ["list[float]", "int"], rt: "float", input: Float64Array.from(mk(n, (i) => i + 0.5)) });
  CASES.push({ name: `list[int] plain Array n=${n}`, fn: "ipick", types: ["list[int]", "int"], rt: "int", input: mk(n, (i) => i * 3) });
  CASES.push({ name: `list[bool] plain Array n=${n}`, fn: "bpick", types: ["list[bool]", "int"], rt: "bool", input: mk(n, (i) => i % 3 === 0) });
}
// Array[float64]: 1-D (a genuine buffer: the source rule's one check), 2-D (each row copied into the stage at its read),
// and a 1-D out-parameter written back (the intrinsic set)
for (const n of [8, 1000, 200000]) {
  CASES.push({ name: `Array[float64] 1-D n=${n}`, fn: "apick", types: ["Array[float64]", "int"], rt: "float", input: Float64Array.from(mk(n, (i) => i + 0.5)), args: (a) => [a, a.length - 1] });
  const cols = n >= 1000 ? 100 : 2;
  CASES.push({ name: `Array[float64, 2] ${n / cols}x${cols}`, fn: "a2pick", types: ["Array[float64, 2]", "int"], rt: "float", input: mk(n / cols, (r) => Float64Array.from(mk(cols, (j) => r * cols + j + 0.5))), args: (a) => [a, a.length - 1] });
}
CASES.push({ name: "Array[float64, 2] 2000x100, kernel reads every element", fn: "a2sum", types: ["Array[float64, 2]", "int"], rt: "float", input: mk(2000, (r) => Float64Array.from(mk(100, (j) => r * 100 + j + 0.5))), args: (a) => [a, 0] });
// round 3: the 2-D real workloads (a kernel that reads every element; 2000x100, 200x1000, 20000x10 rows), a 2-D
// argument after a list (the one ordered pass), and a list + 1-D Array full sum
for (const [r, c] of [[200, 1000], [20000, 10]]) {
  CASES.push({ name: `Array[float64, 2] ${r}x${c}, kernel reads every element`, fn: "a2sum", types: ["Array[float64, 2]", "int"], rt: "float", input: mk(r, (i) => Float64Array.from(mk(c, (j) => i * c + j + 0.5))), args: (a) => [a, 0] });
}
CASES.push({ name: "list[float] n=8 + Array[float64, 2] 2000x100, kernel reads every element", fn: "la2sum", types: ["list[float]", "Array[float64, 2]"], rt: "float", input: mk(2000, (r) => Float64Array.from(mk(100, (j) => r * 100 + j + 0.5))), args: (a) => [[0.5, 1, 2, 3, 4, 5, 6, 7], a] });
CASES.push({ name: "list[float] plain n=100000 + Array[float64] n=100000, kernel sums both", fn: "flasum", types: ["list[float]", "Array[float64]"], rt: "float", input: Float64Array.from(mk(100000, (i) => i + 0.5)), args: (a) => [Array.from(a), a] });
// round 4 (review r3 blocker 2): a plain-Array list[float] summed in full by the kernel, the 1-D real workload
for (const n of [1000, 200000]) {
  CASES.push({ name: `list[float] plain Array n=${n}, kernel sums every element`, fn: "flsum", types: ["list[float]", "int"], rt: "float", input: mk(n, (i) => i + 0.5), args: (a) => [a, 0] });
}
CASES.push({ name: "Array[float64] 1-D n=200000 written back", fn: "ascale", types: ["Array[float64]"], rt: "None", input: Float64Array.from(mk(200000, (i) => i + 0.5)), args: (a) => [a], rb: [0] });
CASES.push({ name: "list[float] plain Array n=200000, kernel writes every element", fn: "fscale", types: ["list[float]", "float"], rt: "None", input: mk(200000, (i) => i + 0.5), wb: true });
let sink = 0;
const reps = (n) => (n >= 200000 ? 1 : n >= 1000 ? 50 : 500); // calls per sample: a sample of a small list is many calls
// one sample: R calls, each on its own fresh copy (the copies and one gc() are outside the timed region); ms per call
const sample = (v, c, R) => {
  const xs = []; for (let r = 0; r < R; r++) xs.push(c.input.slice());
  globalThis.gc();
  const t0 = performance.now();
  for (let r = 0; r < R; r++) {
    const a = xs[r];
    const res = v.ffi.call(v.k[c.fn], c.fn, c.types, c.args ? c.args(a) : [a, c.wb ? 1.5 : a.length - 1], { returnType: c.rt, readBack: c.rb || (c.wb ? [0] : []) });
    sink += Number(res.value === undefined ? 0 : res.value);
  }
  const t = (performance.now() - t0) / R;
  const last = xs[0][xs[0].length - 1];
  sink += Number(ArrayBuffer.isView(last) ? last[0] : last);
  return t;
};
const med = (a) => { const s = [...a].sort((x, y) => x - y); const m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };
const out = [];
const only = process.env.E29D_BENCH_ONLY; // a substring: run only the matching cases
for (const c of CASES) {
  if (only && !c.name.includes(only)) continue;
  const R = reps(c.input.length);
  for (let w = 0; w < 3; w++) for (const v of V) sample(v, c, R); // warm-up
  const t = V.map(() => []);
  for (let round = 0; round < cfg.rounds; round++) {
    for (let j = 0; j < V.length; j++) {
      const i = (j + round) % V.length;
      t[i].push(sample(V[i], c, R));
    }
  }
  const row = { case: c.name, ms: V.map((v, i) => [v.label, med(t[i])]), raw: V.map((v, i) => [v.label, t[i]]) };
  row.ratio = V.slice(1).map((v, i) => {
    const q = t[i + 1].map((x, r) => x / t[0][r]);
    return [v.label, med(q), Math.min(...q), Math.max(...q)];
  });
  out.push(row);
}
console.log(JSON.stringify({ rounds: cfg.rounds, rows: out, checksum: sink }));
