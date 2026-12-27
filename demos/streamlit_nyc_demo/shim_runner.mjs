// Run one compiled browser kernel through pythscribe's FFI shim (`pythscribe/ffi/list_buffer.mjs`, the module the
// page imports) under Node: the same call the browser tab makes. Used by `check_kernels.py`.
//
//   node shim_runner.mjs <shim.mjs> <kernel.wasm> <spec.json>
//
// spec = { fn, paramTypes, returnType, readBack: [i, ...], repeats, outDir,
//          args: [ {tripColumn: i, length?} | {f64: "<relative path>"} |
//                  {zeros: "float64"|"int64", n} | {float: x} | {int: "<decimal>"} ],
//          trips?: {file, n}, regression?: {mu, sd}, hashes?: [sha256, ...] }
// Each read-back argument is written to <outDir>/out_<i>.bin (little-endian float64 or int64).
// stdout: { ok, value, ms, outs: {i: file} } from the final call, or { ok: false, error }
import { readFileSync, writeFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { decodeTrips, fareArrays, trainingArrays } from "./trip_data.mjs";

const [, , shimPath, wasmPath, specPath] = process.argv;
const spec = JSON.parse(readFileSync(specPath, "utf8"));
const ffi = await import(pathToFileURL(shimPath).href);

function build(a, columns) {
  if ("tripColumn" in a) {
    const col = columns[a.tripColumn];
    return a.length === undefined ? col : col.subarray(0, a.length);
  }
  if ("f64" in a) {
    const b = readFileSync(a.f64);
    return new Float64Array(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength));
  }
  if ("zeros" in a) return a.zeros === "int64" ? new BigInt64Array(a.n) : new Float64Array(a.n);
  if ("float" in a) return a.float;
  if ("int" in a) return BigInt(a.int);
  throw new Error("bad arg " + JSON.stringify(a));
}

try {
  const wb = readFileSync(wasmPath);
  const kernel = await ffi.instantiate(wb.buffer.slice(wb.byteOffset, wb.byteOffset + wb.byteLength));
  let columns, decodeMs;
  if (spec.trips) {
    const t0 = performance.now();
    const compressed = new Blob([readFileSync(spec.trips.file)]);
    const data = await new Response(compressed.stream().pipeThrough(new DecompressionStream("gzip"))).arrayBuffer();
    const trips = decodeTrips(data, spec.trips.n);
    if (spec.regression) {
      const {x, y} = trainingArrays(trips, spec.regression.mu, spec.regression.sd);
      columns = [x, y];
    } else {
      columns = fareArrays(trips);
    }
    decodeMs = performance.now() - t0;
    for (const [i, hash] of (spec.hashes || []).entries()) {
      const actual = createHash("sha256").update(new Uint8Array(columns[i].buffer)).digest("hex");
      if (actual !== hash) throw new Error(`Decoded trip input ${i} differs bitwise from the server input`);
    }
  }
  const args = spec.args.map(a => build(a, columns));
  let r, ms;
  for (let k = 0; k < (spec.repeats || 1); k++) {
    const t0 = performance.now();
    r = ffi.call(kernel, spec.fn, spec.paramTypes, args, { readBack: spec.readBack, returnType: spec.returnType });
    ms = performance.now() - t0;
  }
  const outs = {};
  for (const i of spec.readBack) {
    const v = r.outs[i];
    const file = join(spec.outDir, `out_${i}.bin`);
    writeFileSync(file, Buffer.from(v.buffer, v.byteOffset, v.byteLength));
    outs[i] = { file, type: v.constructor.name };
  }
  const value = typeof r.value === "bigint" ? r.value.toString() : r.value;
  process.stdout.write(JSON.stringify({ ok: true, value, ms, outs, decodeMs }));
} catch (e) {
  process.stdout.write(JSON.stringify({ ok: false, error: String((e && e.stack) || e) }));
}
