// #534 C6 W-C15 (validation): the frozen raw corpus (W sample, T, R, S) through the JS RUNTIME's routine
// modules `crm_<f>` (runtime/src/crm/<f>.js: the standalone CR modules, lazily loaded by crm/_load.js), on
// whichever host runs this file (node, bun, deno). Bits are compared through a DataView; NaN results must be
// the canonical pattern (the raw entry canonicalizes).
//   <host> run_corpus_js.mjs <runtime src dir> <corpus dir> [routine ...] -> one JSON line per routine
import { readFileSync, readdirSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [srcDir, corpusDir, ...only] = process.argv.slice(2);
const dv = new DataView(new ArrayBuffer(8));
const toF = (b) => { dv.setBigUint64(0, b, true); return dv.getFloat64(0, true); };
const toB = (x) => { dv.setFloat64(0, x, true); return dv.getBigUint64(0, true); };

function readCorpus(p) {
  const raw = gunzipSync(readFileSync(p));
  const nl1 = raw.indexOf(10);
  const nl2 = raw.indexOf(10, nl1 + 1);
  const hdr = JSON.parse(new TextDecoder().decode(raw.subarray(nl1 + 1, nl2)));
  const view = new DataView(raw.buffer, raw.byteOffset, raw.byteLength);
  let pos = nl2 + 1;
  const rows = [];
  for (const [, n] of hdr.tiers) {
    pos += n; // flags
    const cols = [];
    for (let a = 0; a <= hdr.arity; a++) {
      const c = [];
      for (let i = 0; i < n; i++) c.push(hdr.w === 64 ? view.getBigUint64(pos + i * 8, true) : 0n);
      cols.push(c);
      pos += n * (hdr.w === 64 ? 8 : 4);
    }
    for (let i = 0; i < n; i++) rows.push([cols.slice(0, hdr.arity).map((c) => c[i]), cols[hdr.arity][i]]);
  }
  return { hdr, rows };
}

for (const file of readdirSync(corpusDir).filter((n) => n.endsWith(".crmc.gz")).sort()) {
  const { hdr, rows } = readCorpus(join(corpusDir, file));
  if (hdr.w !== 64) continue; // powf: no JS consumer
  if (only.length && !only.includes(hdr.f)) continue;
  const mod = await import(pathToFileURL(resolve(srcDir, "crm", hdr.f + ".js")).href);
  const fn = mod["crm_" + hdr.f];
  let diffs = 0, first = null;
  for (const [args, want] of rows) {
    const got = toB(fn(...args.map(toF)));
    if (got !== want) {
      diffs++;
      if (!first) first = { args: args.map((a) => a.toString(16)), got: got.toString(16), want: want.toString(16) };
    }
  }
  console.log(JSON.stringify({ f: hdr.f, rows: rows.length, diffs, first }));
}
