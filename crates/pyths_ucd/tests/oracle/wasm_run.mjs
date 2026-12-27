// V-U2's wasm leg, the NODE host (plan MU2 2.3). The wasmtime host `wasm_run.py` is the same program.
//
//   node wasm_run.mjs <ucd.wasm> <driver.wasm> <op>:<domain> ...   (the corpus record on stdin when a domain is 2)
//
// Instantiates the committed blob and the in-module driver on ONE imported memory (the driver imports the blob's
// exports, so every value is a wasm-to-wasm call into the blob) and writes an expectation-format stream
// (`PYUCDX1\n`, the stdin `C` record if any, one `O` record per op from the driver, `E`) to stdout.
import { readFileSync } from "node:fs";

const PAGES = 2048; // 128 MiB: the blob [0, SPLICE_END), the driver at 8 MiB, then the work areas
const NAME = 0x00f0_0000, IN = 0x0100_0000, TMP = 0x0200_0000, OUT = 0x0300_0000, CAP = 0x0500_0000;

const [blobPath, driverPath, ...specs] = process.argv.slice(2);
const memory = new WebAssembly.Memory({ initial: PAGES });
const blob = await WebAssembly.instantiate(readFileSync(blobPath), { env: { memory } });
const drv = await WebAssembly.instantiate(readFileSync(driverPath), {
  env: { memory },
  ucd: blob.instance.exports,
});
const x = drv.instance.exports;

let stdin = Buffer.alloc(0);
if (specs.some((s) => s.endsWith(":2"))) stdin = readFileSync(0);
const parts = [Buffer.from("PYUCDX1\n")];
if (stdin.length) {
  if (stdin.subarray(0, 9).toString("latin1") !== "PYUCDX1\nC") throw new Error("stdin: no corpus record");
  const payload = stdin.subarray(9);
  new Uint8Array(memory.buffer, IN, payload.length).set(payload);
  parts.push(stdin.subarray(8));
}
for (const spec of specs) {
  const i = spec.lastIndexOf(":");
  const name = Buffer.from(spec.slice(0, i));
  new Uint8Array(memory.buffer, NAME, name.length).set(name);
  const n = x.run(NAME, name.length, Number(spec.slice(i + 1)), IN, TMP, OUT, CAP);
  if (n < 0) {
    const msg = Buffer.from(new Uint8Array(memory.buffer, x.err_ptr(), x.err_len())).toString("latin1");
    process.stderr.write(`wasm_run.mjs: driver error: ${msg}\n`);
    process.exit(3);
  }
  parts.push(Buffer.from(new Uint8Array(memory.buffer, OUT, n)));
}
const end = Buffer.alloc(5);
end.write("E", 0, "latin1");
end.writeUInt32LE(specs.length, 1);
parts.push(end);
process.stdout.write(Buffer.concat(parts));
