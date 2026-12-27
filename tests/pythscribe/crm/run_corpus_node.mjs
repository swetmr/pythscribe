// #534 W-C1 (validation): the raw corpus through the canonicalizing raw entries `__crm_<f>` of a module
// spliced by the SHIPPED `pyths splice --crm-export-raw all`, on node (raw WebAssembly.instantiate, the
// `direct` lane). Bits are read through a DataView; NaN results must be the canonical pattern.
//   node run_corpus_node.mjs <raw.wasm> <corpus dir> -> one JSON line per routine {f, rows, diffs, first}
import { readFileSync, readdirSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { join } from "node:path";

const [wasmPath, corpusDir] = process.argv.slice(2);
const { instance } = await WebAssembly.instantiate(readFileSync(wasmPath), {});
const ex = instance.exports;
const dv = new DataView(new ArrayBuffer(8));

function readCorpus(p) {
  const raw = gunzipSync(readFileSync(p));
  const nl1 = raw.indexOf(10);
  const nl2 = raw.indexOf(10, nl1 + 1);
  const hdr = JSON.parse(raw.subarray(nl1 + 1, nl2).toString());
  const sz = hdr.w === 64 ? 8 : 4;
  let pos = nl2 + 1;
  const rows = [];
  const rd = (b, i) => (sz === 8 ? b.readBigUInt64LE(i) : BigInt(b.readUInt32LE(i)));
  for (const [, n] of hdr.tiers) {
    pos += n; // flags
    const cols = [];
    for (let a = 0; a <= hdr.arity; a++) {
      const c = [];
      for (let i = 0; i < n; i++) c.push(rd(raw, pos + i * sz));
      cols.push(c);
      pos += n * sz;
    }
    for (let i = 0; i < n; i++) rows.push([cols.slice(0, hdr.arity).map((c) => c[i]), cols[hdr.arity][i]]);
  }
  return { hdr, rows };
}

const toF = (b) => { dv.setBigUint64(0, b, true); return dv.getFloat64(0, true); };
const toB = (x) => { dv.setFloat64(0, x, true); return dv.getBigUint64(0, true); };

for (const file of readdirSync(corpusDir).filter((n) => n.endsWith(".crmc.gz")).sort()) {
  const { hdr, rows } = readCorpus(join(corpusDir, file));
  if (hdr.w !== 64) continue; // powf is the C5 f32 lane
  const fn = ex["__crm_" + hdr.f];
  let diffs = 0, first = null;
  for (const [args, want] of rows) {
    const got = toB(fn(...args.map(toF)));
    if (got !== want) { diffs++; if (!first) first = { args: args.map((a) => a.toString(16)), got: got.toString(16), want: want.toString(16) }; }
  }
  console.log(JSON.stringify({ f: hdr.f, rows: rows.length, diffs, first }));
}
