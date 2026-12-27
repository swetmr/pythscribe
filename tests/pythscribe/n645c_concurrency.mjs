// Concurrent reader / writer workloads on a SHARED linear memory (#645 round 3): the ownership decision must write
// nothing another thread can see, and must not be raced by another thread's writes.
//
//   node n645c_concurrency.mjs <shim file URL> <t2.wasm> <mode> <calls> [call export] [instantiate export]
//
// The kernel `t2` (Array[float64, 2] sum) is instantiated with its memory made shared (the memory section rewritten).
//   reader: a worker reads bytes 0..63 of the memory (round 2's probe wrote byte 0). The kernel's arena starts at
//           address 0, so it is moved to 4096 first (`__heap_ptr`; each call's arena reset restores it): nothing the call
//           allocates, and nothing the kernel stores, is below it (Atomics.load) in a loop while this thread makes <calls> calls whose
//           rows view two foreign SharedArrayBuffers (alternating; no aliasing): counts reads and reads that differ
//           from its value before the run; every call's sum is checked.
//   writer: a worker stores 0 at byte 0 in a loop while this thread makes <calls> calls whose row 1 views a SUPERSEDED
//           buffer of the memory that no getter of this realm handed out (the memory grown, its new buffer seen by
//           a call of the kernel, then taken through another realm's getter, the memory grown again: provably the
//           memory's, from the shim's own record of that call, never from the memory's bytes): counts calls accepted
//           (a silent value) and calls refused by key; then <calls> non-aliasing calls, each sum checked.
// Prints one JSON line.
import { readFileSync } from "node:fs";
import { Worker } from "node:worker_threads";
import vm from "node:vm";

const [, , shimUrl, wasmPath, mode, nCalls, callName = "call", instName = "instantiate"] = process.argv;
const N = Number(nCalls);
const mod = await import(shimUrl);
const call = mod[callName], instantiate = mod[instName];

function leb(n) { const out = []; do { let b = n & 0x7f; n >>>= 7; if (n) b |= 0x80; out.push(b); } while (n); return out; }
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
const k = await instantiate(sharedWasm(readFileSync(wasmPath)));
const mem = k.exports.memory;
k.exports.__heap_ptr.value = 4096;
const ctx = vm.createContext({});
const otherGet = vm.runInContext('Object.getOwnPropertyDescriptor(WebAssembly.Memory.prototype, "buffer").get', ctx);
const stop = new Int32Array(new SharedArrayBuffer(8));
const types = ["Array[float64, 2]"], opts = { returnType: "float" };

const WORKER = `
const { workerData, parentPort } = require("node:worker_threads");
const { mem, stop, mode } = workerData;
const u8 = new Uint8Array(mem.buffer, 0, 64);
const before = Array.from(u8);
let reads = 0, differ = 0, stores = 0;
parentPort.postMessage("ready");
while (Atomics.load(stop, 0) === 0) {
  if (mode === "reader") {
    for (let i = 0; i < 64; i++) { reads++; if (Atomics.load(u8, i) !== before[i]) differ++; }
  } else { Atomics.store(u8, 0, 0); stores++; }
}
parentPort.postMessage({ reads, differ, stores, before });
`;
const w = new Worker(WORKER, { eval: true, workerData: { mem, stop, mode } });
await new Promise((res) => w.once("message", res));
const result = { mode, calls: N };
if (mode === "reader") {
  const fa = new SharedArrayBuffer(64), fb = new SharedArrayBuffer(65536);
  const rows = [];
  for (let r = 0; r < 10; r++) { const v = new Float64Array(r % 2 ? fa : fb, 8 * (r % 4), 2); v[0] = r; v[1] = 0.5; rows.push(v); }
  // the rows' sum (rows sharing storage hold the last written values)
  let want = 0; for (const v of rows) want += v[0] + v[1];
  let bad = 0;
  for (let i = 0; i < N; i++) { const s = call(k, "t2", types, [rows], opts).value; if (s !== want) bad++; }
  result.wrongSums = bad;
} else {
  mem.grow(1);
  call(k, "t2", types, [[new Float64Array([1, 2])]], opts); // the shim sees the memory's current buffer (and records it)
  const sup = Reflect.apply(otherGet, mem, []);
  mem.grow(1);
  const alias = new Float64Array(sup, 64, 2);
  let accepted = 0, keyed = 0, other = 0;
  for (let i = 0; i < N; i++) {
    try { call(k, "t2", types, [[new Float64Array([1, 2]), alias]], opts); accepted++; }
    catch (e) { if (e && e.key === "arg-aliases-linear-memory") keyed++; else other++; }
  }
  const f = new Float64Array(new SharedArrayBuffer(16)); f[0] = 3; f[1] = 4;
  let bad = 0;
  for (let i = 0; i < N; i++) { const s = call(k, "t2", types, [[new Float64Array([1, 2]), f]], opts).value; if (s !== 10) bad++; }
  Object.assign(result, { accepted, keyed, otherErrors: other, wrongSums: bad });
}
Atomics.store(stop, 0, 1);
const wr = await new Promise((res) => w.once("message", res));
await w.terminate();
Object.assign(result, { workerReads: wr.reads, workerDiffer: wr.differ, workerStores: wr.stores, bytesBefore: wr.before });
console.log(JSON.stringify(result));
