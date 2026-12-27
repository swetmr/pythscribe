// One process of the shim performance gate (gate.py runs many, interleaved): ONE shim, ONE workload.
//
//   node gate_worker.mjs <shim file URL> <__pythscribe__ dir> <workload> <samples> <calls per sample> [plant]
//
// The kernel is instantiated once and the input is built once; after a warm-up, each sample times a BATCH of calls on
// that input (ms per call). `plant` (e.g. 0.10): the planted-slowdown control. Every call is wrapped so that it takes
// that fraction longer (a timed busy-wait after the call), which is what a shim that much slower would cost.
// Prints { samples: [ms per call], checksum }.
import { performance } from "node:perf_hooks";
import { readFileSync } from "node:fs";

const [, , shimUrl, art, name, nSamples, nCalls, plantArg] = process.argv;
const plant = plantArg === undefined ? 0 : Number(plantArg);
// the committed example kernel (built by the v0.2.9 compiler, unchanged on both sides of the comparison)
const RMS_GAIN = new URL("../../examples/gradio-wasm/__pythscribe__/rms_gain/rms_gain.wasm", import.meta.url);
const mk = (n, f) => { const a = new Array(n); for (let i = 0; i < n; i++) a[i] = f(i); return a; };
const rows = (r, c) => mk(r, (i) => Float64Array.from(mk(c, (j) => i * c + j + 0.5)));
// distinct rows alternating between two foreign SharedArrayBuffers (no row views the kernel's memory; every row's buffer
// differs from the previous row's, so no per-call cache of the last buffer decides it)
const sabRows = (r, c) => {
  const a = new SharedArrayBuffer(8 * c * Math.ceil(r / 2)), b = new SharedArrayBuffer(8 * c * Math.ceil(r / 2));
  return mk(r, (i) => { const v = new Float64Array(i % 2 ? b : a, 8 * c * (i >> 1), c); for (let j = 0; j < c; j++) v[j] = i * c + j + 0.5; return v; });
};
// the kernel's memory made SHARED (its memory section rewritten: flag 3, a maximum), so the ownership decision of a
// SharedArrayBuffer row runs its shared-memory arm
function leb(n) { const out = []; do { let x = n & 0x7f; n >>>= 7; if (n) x |= 0x80; out.push(x); } while (n); return out; }
function readLeb(b, i) { let r = 0, s = 0, x; do { x = b[i++]; r |= (x & 0x7f) << s; s += 7; } while (x & 0x80); return [r >>> 0, i]; }
function sharedWasm(bytes) {
  const b = new Uint8Array(bytes), out = [...b.subarray(0, 8)];
  let i = 8;
  while (i < b.length) {
    const id = b[i]; const [size, j] = readLeb(b, i + 1); const body = b.subarray(j, j + size);
    if (id === 5) {
      let [, q] = readLeb(body, 0); const flag = body[q]; let min, max; [min, q] = readLeb(body, q + 1); if (flag & 1) [max] = readLeb(body, q); else max = min;
      const nb = [1, 3, ...leb(min), ...leb(Math.max(max, min + 64))];
      out.push(5, ...leb(nb.length), ...nb);
    } else out.push(...b.subarray(i, j + size));
    i = j + size;
  }
  return new Uint8Array(out);
}
const WORKLOADS = {
  "list[float] sum 200000": () => ({ fn: "flsum", types: ["list[float]", "int"], rt: "float", args: [mk(200000, (i) => i + 0.5), 0] }),
  "list[float] sum 1000": () => ({ fn: "flsum", types: ["list[float]", "int"], rt: "float", args: [mk(1000, (i) => i + 0.5), 0] }),
  "list[float] Float64Array sum 200000": () => ({ fn: "flsum", types: ["list[float]", "int"], rt: "float", args: [Float64Array.from(mk(200000, (i) => i + 0.5)), 0] }),
  "list[int] pick 200000": () => ({ fn: "ipick", types: ["list[int]", "int"], rt: "int", args: [mk(200000, (i) => i * 3), 199999] }),
  "list[bool] pick 200000": () => ({ fn: "bpick", types: ["list[bool]", "int"], rt: "bool", args: [mk(200000, (i) => i % 3 === 0), 199999] }),
  "Array[float64] 1-D pick 200000": () => ({ fn: "apick", types: ["Array[float64]", "int"], rt: "float", args: [Float64Array.from(mk(200000, (i) => i + 0.5)), 199999] }),
  "Array[float64, 2] sum 2000x100": () => ({ fn: "a2sum", types: ["Array[float64, 2]", "int"], rt: "float", args: [rows(2000, 100), 0] }),
  "Array[float64, 2] sum 200x1000": () => ({ fn: "a2sum", types: ["Array[float64, 2]", "int"], rt: "float", args: [rows(200, 1000), 0] }),
  "Array[float64, 2] pick 1x1": () => ({ fn: "a2pick", types: ["Array[float64, 2]", "int"], rt: "float", args: [rows(1, 1), 0] }),
  "Array[float64, 2] pick 2000x100": () => ({ fn: "a2pick", types: ["Array[float64, 2]", "int"], rt: "float", args: [rows(2000, 100), 0] }),
  "Array[float64, 2] pick 20000x10": () => ({ fn: "a2pick", types: ["Array[float64, 2]", "int"], rt: "float", args: [rows(20000, 10), 0] }),
  "Array[float64, 2] sum 20000x10": () => ({ fn: "a2sum", types: ["Array[float64, 2]", "int"], rt: "float", args: [rows(20000, 10), 0] }),
  "mixed list[float] 200000 + Array[float64, 2] 1x1 sum": () => ({ fn: "flm2sum", types: ["list[float]", "Array[float64, 2]"], rt: "float", args: [mk(200000, (i) => i + 0.5), rows(1, 1)] }),
  "mixed list[float] 200000 + Array[float64, 2] 16x16 sum": () => ({ fn: "flm2sum", types: ["list[float]", "Array[float64, 2]"], rt: "float", args: [mk(200000, (i) => i + 0.5), rows(16, 16)] }),
  "mixed list[float] 1000 + Array[float64, 2] 2000x100 sum": () => ({ fn: "flm2sum", types: ["list[float]", "Array[float64, 2]"], rt: "float", args: [mk(1000, (i) => i + 0.5), rows(2000, 100)] }),
  "mixed list[float] 1000 + Array[float64, 2] 20000x10 sum": () => ({ fn: "flm2sum", types: ["list[float]", "Array[float64, 2]"], rt: "float", args: [mk(1000, (i) => i + 0.5), rows(20000, 10)] }),
  // the short workloads (the r9 review's 3): the committed example kernel `rms_gain` (a list and a scalar), and a
  // short list with an int scalar; per-call cost dominates
  "short rms_gain list[float] 1024 + float": () => ({ fn: "rms_gain", wasm: RMS_GAIN, types: ["list[float]", "float"], rt: "float", args: [mk(1024, (i) => Math.sin(i) * 0.25), 0.5] }),
  "short rms_gain list[float] 64 + float": () => ({ fn: "rms_gain", wasm: RMS_GAIN, types: ["list[float]", "float"], rt: "float", args: [mk(64, (i) => Math.sin(i) * 0.25), 0.5] }),
  "short list[float] sum 64 + int": () => ({ fn: "flsum", types: ["list[float]", "int"], rt: "float", args: [mk(64, (i) => i + 0.5), 0] }),
  "Array[float64, 2] sum 20000x10 alternating foreign shared rows": () => ({ fn: "a2sum", types: ["Array[float64, 2]", "int"], rt: "float", args: [sabRows(20000, 10), 0] }),
  "Array[float64, 2] sum 20000x10 alternating foreign shared rows, shared memory": () => ({ fn: "a2sum", shared: true, types: ["Array[float64, 2]", "int"], rt: "float", args: [sabRows(20000, 10), 0] }),
  // every row its own (foreign) buffer, on a shared memory: each row is decided against the memory's current buffer
  "Array[float64, 2] sum 20000x10 frozen foreign shared rows, shared memory": () => ({ fn: "a2sum", shared: true, types: ["Array[float64, 2]", "int"], rt: "float",
    args: [mk(20000, (i) => { const v = new Float64Array(Object.freeze(new SharedArrayBuffer(80))); for (let j = 0; j < 10; j++) v[j] = i * 10 + j + 0.5; return v; }), 0] }),
  "Array[float64, 2] sum 20000x10, shared memory": () => ({ fn: "a2sum", shared: true, types: ["Array[float64, 2]", "int"], rt: "float", args: [rows(20000, 10), 0] }),
  "list[float] 8 + Array[float64, 2] sum 2000x100": () => ({ fn: "la2sum", types: ["list[float]", "Array[float64, 2]"], rt: "float", args: [[0.5, 1, 2, 3, 4, 5, 6, 7], rows(2000, 100)] }),
};
if (name === "--list") { console.log(JSON.stringify(Object.keys(WORKLOADS))); process.exit(0); }
const ffi = await import(shimUrl);
const w = WORKLOADS[name]();
const wasmBytes = readFileSync(w.wasm ?? `${art}/${w.fn}/${w.fn}.wasm`);
const kernel = await ffi.instantiate(w.shared ? sharedWasm(wasmBytes) : wasmBytes);
const opts = { returnType: w.rt, readBack: [] };
let sink = 0;
const one = plant > 0
  ? () => {
    const t0 = performance.now();
    const v = ffi.call(kernel, w.fn, w.types, w.args, opts).value;
    const until = t0 + (performance.now() - t0) * (1 + plant);
    while (performance.now() < until) { /* the planted slowdown */ }
    return v;
  }
  : () => ffi.call(kernel, w.fn, w.types, w.args, opts).value;
const S = Number(nSamples), B = Number(nCalls);
for (let i = 0; i < 3 * B; i++) sink += Number(one()); // warm-up: the shim's and the kernel's code reach their top tier
const samples = [];
for (let s = 0; s < S; s++) {
  const t0 = performance.now();
  for (let i = 0; i < B; i++) sink += Number(one());
  samples.push((performance.now() - t0) / B);
}
console.log(JSON.stringify({ samples, checksum: sink }));
