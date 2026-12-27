// Own vs foreign TWINS (#645 round 4): for every buffer of the kernel's memory, a foreign buffer with IDENTICAL measured
// structure, each passed through the shipped `call` in the same position, observed for value and refusal key.
//
//   node n645d_twins_core.mjs <shim file URL> <plan.json> <out.jsonl>
//
// plan.json: { kernels: {t1, t2}: wasm paths, names: {call, instantiate} }.
//
// Axes (each derived from the WebAssembly JS API's memory-buffer states, not chosen per row):
//   memory kind      non-shared | shared (the module's memory section rewritten: flag 3, a maximum)
//   length class     zero (a 0-page memory: its buffer is empty) | module (an instance's memory as instantiated)
//                    | grown (the same grown by a page outside the shim before the shim first saw it)
//   integrity        none | preventExtensions | seal | freeze, applied by the caller to the buffer (a shared memory's
//                    buffers are frozen by the API itself: every level measures frozen)
//   growth timing    none (the current buffer) | through-shim (a call whose allocation grows the memory superseded it)
//                    | outside-seen (taken through this realm's getter, then the memory grown outside the shim)
//                    | outside-unseen (taken through ANOTHER realm's getter while current between two growths outside
//                    the shim: the contract's documented residual on a shared memory; detached on a non-shared one)
//                    | never-seen (taken before the shim ever saw the memory, then grown outside: the same residual;
//                    zero-length from a 0-page memory)
//                    | refreshed-by-another-growth (taken unseen after a growth outside the shim; then ANOTHER shared
//                    memory grows: V8 hands out a new buffer object for every shared memory, so this one stops being
//                    current: the residual on a shared memory; on a non-shared one the buffer stays current)
//   position         the 1-D argument of `t1` | row 1 of `t2`
// Twins, for each own buffer: another WebAssembly.Memory's buffer of the same kind and length, taken and grown the same
// way; and a constructed ArrayBuffer / SharedArrayBuffer of the same length, its integrity set (and detached by a
// transfer) to match. A twin is emitted only when its measured SIGNATURE (shared, byteLength, page multiple,
// extensible, sealed, frozen, detached, resizable / growable) equals the own buffer's; the signature is recorded.
// Provenance (as `n645c_rows_core.mjs`): computed from events, never typed per buffer.
import { readFileSync, writeFileSync } from "node:fs";
import vm from "node:vm";

const [, , shimUrl, planPath, outPath] = process.argv;
const RApply = Reflect.apply, RGOPD = Reflect.getOwnPropertyDescriptor, JSONs = JSON.stringify;
const AB = ArrayBuffer, SAB = SharedArrayBuffer, Mem = WebAssembly.Memory, F64 = Float64Array, U8 = Uint8Array;
const MEMGROW = Mem.prototype.grow, MEMBUF0 = RGOPD(Mem.prototype, "buffer").get;
const ABLEN = RGOPD(AB.prototype, "byteLength").get, SABLEN = RGOPD(SAB.prototype, "byteLength").get;
const ABDET = RGOPD(AB.prototype, "detached").get, ABRES = RGOPD(AB.prototype, "resizable").get, SABGRW = RGOPD(SAB.prototype, "growable").get;
const plan = JSON.parse(readFileSync(planPath, "utf8"));
const grow = (m, n) => RApply(MEMGROW, m, [n]);
const ctx = vm.createContext({});
const otherGet = vm.runInContext('Object.getOwnPropertyDescriptor(WebAssembly.Memory.prototype, "buffer").get', ctx);

// ---- provenance (see n645c_rows_core.mjs)
const SEEN = new WeakSet(), MEMOF = new WeakMap();
const took = (m, b) => { MEMOF.set(b, m); return b; };
const seen = (m) => { if (m) { const b = RApply(MEMBUF0, m, []); SEEN.add(b); took(m, b); } };
const provOf = (b, m) => (MEMOF.get(b) !== m ? "foreign" : SEEN.has(b) ? "own" : "residual");
const ogBuf = (m) => took(m, RApply(otherGet, m, [])); // another realm's getter: the shim records nothing

// ---- the measured structure of a buffer
function sig(b) {
  let shared = false, len;
  try { len = RApply(SABLEN, b, []); shared = true; } catch (e) { len = RApply(ABLEN, b, []); }
  return {
    shared, len, paged: len % 65536 === 0, ext: Object.isExtensible(b), sealed: Object.isSealed(b), frozen: Object.isFrozen(b),
    detached: shared ? false : RApply(ABDET, b, []), resizable: shared ? RApply(SABGRW, b, []) : RApply(ABRES, b, []),
  };
}
const sigKey = (s) => JSONs(s);
const INTEGRITY = { none: (b) => b, preventExtensions: (b) => Object.preventExtensions(b), seal: (b) => Object.seal(b), freeze: (b) => Object.freeze(b) };

// ---- kernels with a shared memory (as n645c_rows_core.mjs)
function leb(n) { const out = []; do { let b = n & 0x7f; n >>>= 7; if (n) b |= 0x80; out.push(b); } while (n); return out; }
function readLeb(b, i) { let r = 0, s = 0, x; do { x = b[i++]; r |= (x & 0x7f) << s; s += 7; } while (x & 0x80); return [r >>> 0, i]; }
function sharedWasm(bytes) {
  const b = new U8(bytes), out = [...b.subarray(0, 8)];
  let i = 8, done = false;
  while (i < b.length) {
    const id = b[i]; let [size, j] = readLeb(b, i + 1); const body = b.subarray(j, j + size);
    if (id === 5) {
      let [cnt, q] = readLeb(body, 0); if (cnt !== 1) throw new Error("one memory expected");
      const flag = body[q]; let min, max; [min, q] = readLeb(body, q + 1); if (flag & 1) [max, q] = readLeb(body, q); else max = min + 64;
      const nb = [1, 3, ...leb(min), ...leb(Math.max(max, min + 256))];
      out.push(5, ...leb(nb.length), ...nb); done = true;
    } else out.push(...b.subarray(i, j + size));
    i = j + size;
  }
  if (!done) throw new Error("no memory section");
  return new U8(out);
}

const mod = await import(shimUrl);
const NAMES = plan.names || { call: "call", instantiate: "instantiate" };
const call0 = mod[NAMES.call], inst0 = mod[NAMES.instantiate];
const call = (k, f, p, a, o) => { const m = k.exports.memory; seen(m); try { return call0(k, f, p, a, o); } finally { seen(m); } };
const instantiate = async (b) => { const k = await inst0(b); seen(k.exports.memory); return k; };
const bytes = { t1: readFileSync(plan.kernels.t1), t2: readFileSync(plan.kernels.t2) };
const hex = (x) => { const d = new DataView(new AB(8)); d.setFloat64(0, x); return d.getBigUint64(0).toString(16); };
function observe(f) {
  try { const r = f(); return { ok: true, value: hex(r.value) }; }
  catch (e) { return { ok: false, name: e && e.name, key: (e && e.key) ?? null, msg: String(e && e.message).slice(0, 160) }; }
}

// a kernel record whose exports name memory `m` (the shim reads the memory from the exports; used for a 0-page memory,
// which no instance of these modules has: its rows read no element)
const FAKE = new WeakSet();
const onMemory = (k, m) => { const r = Object.assign({}, k, { exports: Object.assign({}, k.exports, { memory: m }) }); FAKE.add(r); return r; };
// one group's kernel: `zero` a 0-page memory of the kind; `module` a fresh instance's own memory as instantiated;
// `grown` the same grown by a page outside the shim before the shim first sees it
async function kernelFor(shared, fn, lenClass) {
  const k = await instantiate(shared ? sharedWasm(bytes[fn]) : bytes[fn]);
  if (lenClass !== "zero") { if (lenClass === "grown") grow(k.exports.memory, 1); return k; }
  return onMemory(k, new Mem(shared ? { initial: 0, maximum: 64, shared: true } : { initial: 0, maximum: 64 }));
}
// the shim sees the memory (a call of the group's kernel whose argument is a fresh foreign buffer)
// (on a 0-page memory record the kernel runs on its own memory: the call may fail after the shim read the memory)
const see = (k, fn) => {
  try {
    if (fn === "t1") call(k, "t1", ["Array[float64]"], [new F64(1)], { returnType: "float" });
    else call(k, "t2", ["Array[float64, 2]"], [[new F64(1)]], { returnType: "float" });
  } catch (e) { if (!FAKE.has(k)) throw e; }
};
// a caller's view of a buffer, made when the buffer is taken (before any growth detaches it): 2 elements, or 0 of a
// buffer shorter than that
const VIEWS = new WeakMap();
const viewed = (b) => { VIEWS.set(b, new F64(b, 0, b.byteLength >= 16 ? 2 : 0)); return b; };
// the buffer of `k`'s memory in the given growth timing
function memBuffer(k, fn, timing) {
  const mem = k.exports.memory;
  if (timing === "never-seen") { const b = viewed(ogBuf(mem)); grow(mem, 1); see(k, fn); return b; } // the shim never saw it current
  see(k, fn);
  if (timing === "none") return viewed(ogBuf(mem));
  if (timing === "through-shim") {
    const b = viewed(ogBuf(mem));
    // a call whose argument needs more than the memory has: the shim's allocation grows it during the call
    const need = (RApply(MEMBUF0, mem, []).byteLength / 8 | 0) + 65536;
    if (fn === "t1") call(k, "t1", ["Array[float64]"], [new F64(need)], { returnType: "float" });
    else call(k, "t2", ["Array[float64, 2]"], [[new F64(need)]], { returnType: "float" });
    return b;
  }
  if (timing === "refreshed-by-another-growth") {
    // taken unseen, then ANOTHER shared memory grows: V8 then hands out a new SharedArrayBuffer object for this shared
    // memory too (same length, same block; beyond the JS API's "refresh when the length changed"), so the buffer is no
    // longer the current one and was never seen: the residual. A non-shared memory's buffer is not refreshed: current.
    grow(mem, 1);
    const b = viewed(ogBuf(mem));
    grow(BYSTANDER, 1);
    return b;
  }
  grow(mem, 1);
  // taken through THIS realm's getter (the shim's observation point O2: it records what it hands out), or another's
  const b = viewed(timing === "outside-seen" ? mem.buffer : ogBuf(mem));
  if (timing === "outside-seen") { SEEN.add(b); took(mem, b); }
  grow(mem, 1);
  return b;
}

const out = [];
const emit = (r) => out.push(JSONs(r));
const TIMINGS = ["none", "through-shim", "outside-seen", "outside-unseen", "never-seen", "refreshed-by-another-growth"];
const BYSTANDER = new Mem({ initial: 1, maximum: 4096, shared: true }); // a shared memory no kernel uses
for (const shared of [false, true]) {
  for (const lenClass of ["zero", "module", "grown"]) {
    for (const integ of Object.keys(INTEGRITY)) {
      for (const timing of TIMINGS) {
        for (const fn of ["t1", "t2"]) {
          if (lenClass === "zero" && timing === "through-shim") continue; // (a 0-page memory is no instance's: nothing grows it)
          const k = await kernelFor(shared, fn, lenClass), ok = await kernelFor(shared, fn, lenClass);
          const mem = k.exports.memory;
          let own, twinMem;
          try { own = INTEGRITY[integ](memBuffer(k, fn, timing)); twinMem = INTEGRITY[integ](memBuffer(ok, fn, timing)); }
          catch (e) { e.message = `${JSONs({ shared, lenClass, integ, timing, fn })}: ${e.message}`; throw e; }
          const s = sig(own);
          // the constructed twin: same kind and length, the same integrity, detached by a transfer when the own one is
          let made = viewed(s.shared ? new SAB(s.len) : new AB(s.detached ? 16 : s.len));
          if (s.detached) made.transfer();
          made = INTEGRITY[integ](made);
          if (s.frozen) Object.freeze(made);
          const cands = { own, "twin-other-memory": twinMem, "twin-constructed": made };
          for (const [role, buf] of Object.entries(cands)) {
            const sg = sig(buf);
            const row = { fam: "twins", shared, len: lenClass, integ, timing, fn, role, sig: sg };
            if (role !== "own" && sigKey(sg) !== sigKey(s)) { emit(Object.assign(row, { skipped: "signature differs", ownSig: s })); continue; }
            const view = VIEWS.get(buf);
            const o = fn === "t1"
              ? observe(() => call(k, "t1", ["Array[float64]"], [view], { returnType: "float" }))
              : observe(() => call(k, "t2", ["Array[float64, 2]"], [[new F64([1, 2]), view]], { returnType: "float" }));
            emit(Object.assign(row, { prov: provOf(buf, mem), detached: sg.detached }, o));
          }
        }
      }
    }
  }
}
// the review's witness 1, verbatim: a row over ANOTHER shared memory; and foreign SharedArrayBuffer(65536) frozen /
// sealed / non-extensible
{
  const k = await instantiate(sharedWasm(bytes.t2));
  const foreign = new Mem({ initial: 1, maximum: 2, shared: true });
  const row = new F64(foreign.buffer, 0, 2);
  row.set([3, 4]);
  emit(Object.assign({ fam: "witness", case: "other-shared-memory" }, observe(() => call(k, "t2", ["Array[float64, 2]"], [[new F64([1, 2]), row]], { returnType: "float" }))));
  for (const lvl of ["preventExtensions", "seal", "freeze"]) {
    const b = INTEGRITY[lvl](new SAB(65536)), r = new F64(b, 0, 2);
    r.set([3, 4]);
    emit(Object.assign({ fam: "witness", case: `foreign-sab-${lvl}` }, observe(() => call(k, "t2", ["Array[float64, 2]"], [[new F64([1, 2]), r]], { returnType: "float" }))));
  }
}
writeFileSync(outPath, out.join("\n") + "\n");
console.log(JSONs({ rows: out.length }));
