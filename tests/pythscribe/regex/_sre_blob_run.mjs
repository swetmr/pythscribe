// V-E6's runner (spec 25-09-26-lib-regex, validation 2.1): the pinned wasm32 blob under node, answering the SAME request
// file as `sre_diff --file`, in the same text, so `_re_sre_exec.py` compares the two answers byte for byte.
//
//   node _sre_blob_run.mjs <sre.wasm> <ucd.wasm> <sre_debug.wasm> <requests file>
//
// Line 1 of the output is `SHA\t<sha256 of the bytes actually instantiated>` (C-31: a runner that fed native results to
// both sides has no such line), then `\tDEBUG\t<sha256>` when a request loaded the second module.
//
// The JS module (requirements 5, user decision 2026-10-30) has no `u8` matcher and no `dump` / `dis`. So this runner plays
// the two host duties R3's engine.js takes over: `widen` (a width-1 request reaches the module as width 4, the bytes the
// host's `SubjectRec` holds), and `debugModule` (the second module is read and instantiated on the first `dump` / `dis`, and
// any failure there is an uncaught, named error). `narrow` requests skip the widening, to show the module refuses them.
//
// The linker of R2d does not exist yet, so this harness stands in for it, in the one way that cannot alias: the UCD blob
// runs as a SEPARATE instance with its OWN memory. The SRE blob's `pyths_ucd.*` imports call into it (no shared stack:
// each blob's `__stack_pointer` starts at the same STACK_TOP, so sharing a memory here would overlap their frames), and
// `ucd_casefix`'s output buffer is copied across. `sre_host.*` is the arena allocator of the standalone module's shape.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const [blobPath, ucdPath, debugPath, reqPath] = process.argv.slice(2);
const PAGE = 65536;
const MAX_PAGES = 8192 + 256; // the native run's 512 MiB arena, above INPUT_BASE
const INPUT_BASE = 16 << 20; // above STACK_TOP and the blob's data
const blob = readFileSync(blobPath);
const shaOf = (bytes) => createHash("sha256").update(bytes).digest("hex");
const sha = shaOf(blob);

const ucdMem = new WebAssembly.Memory({ initial: 256 });
const ucd = new WebAssembly.Instance(new WebAssembly.Module(readFileSync(ucdPath)), { env: { memory: ucdMem } }).exports;
const SCRATCH = 256 * PAGE - 1024;

// One instance of a module of the engine: its own memory, its own arena (requirements 4.7.7 L7).
function instantiate(bytes) {
  const mem = new WebAssembly.Memory({ initial: 1024, maximum: MAX_PAGES });
  let bump = 0;
  function ensure(end) {
    const have = mem.buffer.byteLength;
    if (end <= have) return true;
    const pages = Math.ceil((end - have) / PAGE);
    if (have / PAGE + pages > MAX_PAGES) return false;
    mem.grow(pages);
    return true;
  }
  function alloc(size, align) {
    const at = (bump + align - 1) & ~(align - 1);
    if (!ensure(at + size)) return 0;
    bump = at + size;
    return at;
  }
  const imports = {
    env: { memory: mem },
    pyths_ucd: {
      ucd_lower_first: (c) => ucd.ucd_lower_first(c),
      ucd_upper_first: (c) => ucd.ucd_upper_first(c),
      ucd_is_cased: (c) => ucd.ucd_is_cased(c),
      ucd_props: (c) => ucd.ucd_props(c),
      ucd_is_decimal: (c) => ucd.ucd_is_decimal(c),
      ucd_is_alnum: (c) => ucd.ucd_is_alnum(c),
      ucd_is_space: (c) => ucd.ucd_is_space(c),
      ucd_is_linebreak: (c) => ucd.ucd_is_linebreak(c),
      ucd_casefix: (c, o, cap) => {
        const n = ucd.ucd_casefix(c, SCRATCH, cap);
        if (n > 0) {
          new Uint32Array(mem.buffer, o, n).set(new Uint32Array(ucdMem.buffer, SCRATCH, n));
        }
        return n;
      },
    },
    sre_host: {
      sre_arena_begin: (p) => { bump = p >>> 0; },
      sre_alloc: alloc,
      sre_grow: (p, old, nw, align) => {
        p >>>= 0;
        if (p + old === bump) {
          if (!ensure(p + nw)) return 0;
          bump = p + nw;
          return p;
        }
        const q = alloc(nw, align);
        if (q !== 0) new Uint8Array(mem.buffer).copyWithin(q, p, p + old);
        return q;
      },
      sre_free: () => {},
    },
  };
  return { exports: new WebAssembly.Instance(new WebAssembly.Module(bytes), imports).exports, mem, ensure };
}

const engine = instantiate(blob);
const sre = engine.exports;
const OPS = { compile: "sre_compile", template: "sre_template", match: "sre_match", fullmatch: "sre_fullmatch",
  search: "sre_search", step: "sre_step", steps: "sre_step", findall: "sre_findall", split: "sre_split", sub: "sre_sub",
  escape: "sre_escape", dump: "sre_dump", dis: "sre_dis" };
const DEBUG_OPS = new Set(["dump", "dis"]);

// The second module: loaded on the first DEBUG request, never before. A failure is loud (it escapes as a named error, the
// process exits non-zero): nothing here falls back to the engine or answers for it.
let debugInstance = null;
let debugSha = null;
function debugModule() {
  if (debugInstance !== null) return debugInstance;
  try {
    const bytes = readFileSync(debugPath);
    const inst = instantiate(bytes);
    for (const name of ["sre_dump", "sre_dis"]) {
      if (typeof inst.exports[name] !== "function") throw new Error(`no export ${name}`);
    }
    debugSha = shaOf(bytes);
    debugInstance = inst;
    return inst;
  } catch (e) {
    throw new Error(`sre-unavailable: sre_debug: ${e.message}`);
  }
}

// The host's encoding of a Latin-1 subject for the JS module: each code point, zero-extended to a u32 word.
const widen = (c) => c;

const fileCache = new Map();
const wordsOf = (f) => (f === "" ? [] : f.split(",").map(Number));
function subjectOf(f) {
  if (f.startsWith("R:")) {
    const [lo, hi] = f.slice(2).split(":").map((x) => parseInt(x, 16));
    const a = new Array(hi - lo);
    for (let i = 0; i < a.length; i++) a[i] = lo + i;
    return a;
  }
  if (f.startsWith("F:")) {
    if (!fileCache.has(f)) fileCache.set(f, subjectOf(readFileSync(f.slice(2), "utf8").trim()));
    return fileCache.get(f);
  }
  return f === "" ? [] : f.split(" ").filter(Boolean).map((x) => parseInt(x, 16));
}
function hex(w) {
  const out = new Array(w.length);
  for (let i = 0; i < w.length; i++) out[i] = w[i].toString(16);
  return out.join(" ");
}
// `forced` (the `inrec` request only) overrides the record's size word and where its aux words live: `tail` after the
// record (the one-shot source's place), `resident` below it (a template program's place), `inside` at `+8` of the record.
function exec(f, narrow, forced = null) {
  const name = f[1];
  const inst = DEBUG_OPS.has(name) ? debugModule() : engine;
  const { mem, ensure, exports: ops } = inst;
  const code = wordsOf(f[2]);
  let subj = subjectOf(f[3]);
  const [asked, pos, endpos, start, ma, mode] = f.slice(4, 10).map(Number);
  let width = asked;
  if (width === 1 && !narrow) {
    subj = subj.map(widen);
    width = 4;
  }
  const count = BigInt(f[10]);
  const aux = wordsOf(f[11]);
  const flags = Number(f[12]);
  const need = INPUT_BASE + 64 + 4 * (code.length + subj.length + aux.length) + 128;
  if (!ensure(need)) return "BAD\tmemory";
  const codePtr = INPUT_BASE + 16;
  new Uint32Array(mem.buffer, codePtr, code.length).set(code);
  let at = (codePtr + 4 * code.length + 15) & ~15;
  const subjPtr = at;
  if (width === 1) {
    new Uint8Array(mem.buffer, at, subj.length).set(subj);
    at += subj.length;
  } else {
    new Uint32Array(mem.buffer, at, subj.length).set(subj);
    at += 4 * subj.length;
  }
  const place = forced === null ? "tail" : forced.aux;
  let residentPtr = 0;
  if (place === "resident") {
    residentPtr = (at + 3) & ~3;
    new Uint32Array(mem.buffer, residentPtr, aux.length).set(aux);
    at = residentPtr + 4 * aux.length;
  }
  const inOff = (at + 15) & ~15;
  if (place !== "resident") new Uint32Array(mem.buffer, inOff + 64, aux.length).set(aux);
  const auxPtr = { tail: inOff + 64, resident: residentPtr, inside: inOff + 8 }[place];
  const inrecSize = forced === null ? (64 + 4 * aux.length + 7) & ~7 : forced.size;
  const write = (st, adv) => {
    const v = new DataView(mem.buffer);
    const u = (o, x) => v.setUint32(inOff + o, x >>> 0, true);
    u(0, codePtr); u(4, code.length); u(8, subjPtr); u(12, subj.length); u(16, width);
    u(20, pos); u(24, endpos); u(28, st); u(32, adv); u(36, mode);
    v.setBigInt64(inOff + 40, count, true);
    u(48, auxPtr); u(52, aux.length); u(56, flags); u(60, inrecSize);
  };
  let outOff = 0;
  const call = () => {
    const out = ops[OPS[name]](inOff) >>> 0;
    if (out === 0) throw new Error("no room for an error record");
    outOff = out;
    const v = new DataView(mem.buffer);
    const n = v.getUint32(out + 4, true);
    const w = new Array(n);
    for (let i = 0; i < n; i++) w[i] = v.getUint32(out + 4 * i, true);
    return w;
  };
  write(start, ma);
  if (name !== "steps") {
    const line = "OK\t" + hex(call());
    return forced === null ? line : `${line}\t${outOff - inOff}`;
  }
  const parts = [];
  const limit = 2 * subj.length + 3;
  for (let i = 0; i < limit; i++) {
    const w = call();
    parts.push(hex(w));
    if (w[0] !== 0) return "OK\t" + parts.join(";");
    write(w[3], w[4]);
  }
  return "BAD\tthe step loop did not end";
}

// `sweep <opcode> <file of 0x110000 LE u32>`: one match per code point of a hand-built code array whose operand is the
// expected value (V-E5 / TO-1, the adapters exhaustively on the blob); answers the count of misses and the first one.
function sweep(f) {
  const op = Number(f[1]);
  const b = readFileSync(f[2]);
  const want = new Uint32Array(b.buffer, b.byteOffset, b.length / 4);
  const code = op === 42 ? [39, 5, 42, 0, 0, 0, 1] : [op, 0, 1];
  const slots = op === 42 ? [3, 4] : [1];
  const { mem, ensure } = engine;
  ensure(INPUT_BASE + 4096);
  const codePtr = INPUT_BASE + 16;
  const subjPtr = INPUT_BASE + 256;
  const inOff = INPUT_BASE + 512;
  new Uint32Array(mem.buffer, codePtr, code.length).set(code);
  const v = new DataView(mem.buffer);
  const u = (o, x) => v.setUint32(inOff + o, x >>> 0, true);
  u(0, codePtr); u(4, code.length); u(8, subjPtr); u(12, 1); u(16, 4); u(20, 0); u(24, 1); u(28, 0); u(32, 0); u(36, 0);
  v.setBigInt64(inOff + 40, 0n, true);
  u(48, 0); u(52, 0); u(56, 0); u(60, 64);
  let miss = 0, first = -1;
  for (let cp = 0; cp < want.length; cp++) {
    for (const s of slots) v.setUint32(codePtr + 4 * s, want[cp], true);
    v.setUint32(subjPtr, cp, true);
    const out = sre.sre_match(inOff) >>> 0;
    if (new DataView(mem.buffer).getInt32(out, true) !== 0) {
      miss++;
      if (first < 0) first = cp;
    }
  }
  return `OK\t${miss}\t${first}`;
}

// `stack <module sre|debug> <stack_top> <x request>`: the bytes of `[0, stack_top)` the request wrote, read from the
// memory itself (the region is filled first, and the shadow stack grows down from `stack_top`), so the deepest frame of
// the optimized module is measured by running it, not by reading it.
function stack(f) {
  const inst = f[1] === "debug" ? debugModule() : engine;
  const top = Number(f[2]);
  const FILL = 0xa5;
  const bytes = new Uint8Array(inst.mem.buffer, 0, top);
  bytes.fill(FILL);
  const answer = exec(f.slice(3));
  const after = new Uint8Array(inst.mem.buffer, 0, top);
  let low = 0;
  while (low < top && after[low] === FILL) low++;
  return `OK\t${top - low}\t${answer.split("\t")[1].split(" ")[0]}`;
}

const out = [];
for (const line of readFileSync(reqPath, "utf8").split("\n")) {
  if (line === "") continue;
  const f = line.split("\t");
  if (f[0] === "x") out.push(exec(f, false));
  else if (f[0] === "narrow") out.push(exec(f, true));
  else if (f[0] === "sweep") out.push(sweep(f));
  else if (f[0] === "stack") out.push(stack(f));
  else if (f[0] === "inrec") out.push(exec(f.slice(3), false, { size: Number(f[1]), aux: f[2] }));
  else out.push("BAD\tunknown request");
}
const head = debugSha === null ? `SHA\t${sha}` : `SHA\t${sha}\tDEBUG\t${debugSha}`;
process.stdout.write([head, ...out].join("\n") + "\n");
