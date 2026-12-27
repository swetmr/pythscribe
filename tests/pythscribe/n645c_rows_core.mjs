// The generated rows of #645 round 3 (Node): realm x intrinsic replaced x capture time x buffer x shape, and the
// read-back family, through the shipped `call`, each row observed for value, write-back, refusal key and caller-code
// calls (every call of a replaced intrinsic inside `call`, attributed to the shim line on the stack).
//
//   node n645c_rows_core.mjs <shim file URL> <kernels dir> <plan.json> <out.jsonl>
//
// plan.json: { targets: [path], kernels: {t1, t2, wb}: wasm paths }. A target path is dotted from a global
// (`Set.prototype.add`, `globalThis.Uint8Array`) or a hidden intrinsic (`%TypedArray%.prototype.constructor`,
// `%ArrayIteratorPrototype%.next`); `@@iterator` names Symbol.iterator. Each target is replaced in turn by a counting
// accessor (and, where its value is a function, a counting Proxy), in THIS realm or in ANOTHER realm (a `vm` context
// whose objects the rows are made from), installed AFTER the shim loaded or BEFORE (a fresh instance of the shim module
// is imported with it installed). Every hook forwards to the original, so a count is caller code the shim ran and the
// value must not change. The memory's buffers are taken through ANOTHER realm's getter (unrecorded by the shim).
//
// Round 4: no buffer carries a typed expectation. Each row records the PROVENANCE of its view's buffer, computed from
// events (`provOf`): the memory it came from (`MEMOF`, set where the harness takes a buffer from a memory) and whether
// the shim passed one of its observation points while it was that memory's current buffer (`SEEN`: marked through the
// harness's captured intrinsic getter, which records nothing in the shim, around every `instantiate` and every `call`
// of that memory's kernel: the shim reads and records the current buffer at both). `own`: the kernel's memory and seen
// (or current at the call); `residual`: the kernel's memory, never seen (the contract's documented case); `foreign`:
// any other buffer. The judge derives the expectation from it and compares every row with main.
import { readFileSync, writeFileSync } from "node:fs";
import vm from "node:vm";

const [, , shimUrl, , planPath, outPath] = process.argv;
// ---- the harness's own intrinsics, before anything is replaced
const RApply = Reflect.apply, RConstruct = Reflect.construct, RDefine = Reflect.defineProperty, RGOPD = Reflect.getOwnPropertyDescriptor;
const RGetProto = Reflect.getPrototypeOf, RSetProto = Reflect.setPrototypeOf, PX = Proxy, OCreate = Object.create, OFreeze = Object.freeze;
const F64 = Float64Array, AB = ArrayBuffer, SAB = SharedArrayBuffer, Mem = WebAssembly.Memory, U8 = Uint8Array;
const MEMGROW = Mem.prototype.grow, JSONs = JSON.stringify, ErrC = Error;
const MEMBUF0 = RGOPD(Mem.prototype, "buffer").get; // the intrinsic getter, before any shim replaced it: records nothing
const ABDET = (RGOPD(AB.prototype, "detached") || {}).get;
const WS = WeakSet, WSAddF = WeakSet.prototype.add, WSHasF = WeakSet.prototype.has, WM = WeakMap, WMGetF = WeakMap.prototype.get, WMSetF = WeakMap.prototype.set;
const strIndexOf = String.prototype.indexOf, strSplit = String.prototype.split, strSlice = String.prototype.slice, strLastIndexOf = String.prototype.lastIndexOf;
const push = (a, x) => { a[a.length] = x; };
// what the caller objects' own hooks use, captured too (their code must not reach a replaced intrinsic itself)
const SYM_IT = Symbol.iterator, ARR_IT = Array.prototype[Symbol.iterator], RGet = Reflect.get, SyntaxErr = SyntaxError;
const grow = (m, n) => RApply(MEMGROW, m, [n]);
const plan = JSON.parse(readFileSync(planPath, "utf8"));
const shimFile = decodeURIComponent(new URL(shimUrl).pathname);
const shimMark = shimFile.slice(shimFile.lastIndexOf("/") + 1);

// ---- the other realm
const ctx = vm.createContext({});
const other = vm.runInContext("globalThis", ctx);
const otherGet = vm.runInContext('Object.getOwnPropertyDescriptor(WebAssembly.Memory.prototype, "buffer").get', ctx);
// ---- provenance: the memory a buffer came from, and the buffers the shim saw as a memory's current one
const SEEN = new WS(), MEMOF = new WM();
const took = (m, b) => { RApply(WMSetF, MEMOF, [b, m]); return b; };
const seen = (m) => { if (m !== null && typeof m === "object") { let b; try { b = RApply(MEMBUF0, m, []); } catch (e) { return; } RApply(WSAddF, SEEN, [b]); took(m, b); } };
const provOf = (b, m) => (RApply(WMGetF, MEMOF, [b]) !== m ? "foreign" : RApply(WSHasF, SEEN, [b]) ? "own" : "residual");
const isDetached = (b) => { try { return ABDET !== undefined && RApply(ABDET, b, []) === true; } catch (e) { return false; } };
// the memory a kernel record names (own data properties only: no caller hook of a malformed kernel runs)
const memOfK = (k) => {
  if (k === null || typeof k !== "object") return null;
  const d = RGOPD(k, "exports"), ex = d !== undefined && "value" in d ? d.value : undefined;
  if (ex === null || typeof ex !== "object") return null;
  const e = RGOPD(ex, "memory");
  return e !== undefined && "value" in e ? e.value : null;
};
const ogBuf = (m) => took(m, RApply(otherGet, m, [])); // a buffer through another realm's getter: never recorded
const subOf = (C) => { class S extends C {} return S; };
const REALMS = { same: { G: globalThis, F64, Sub: subOf(F64), OC: OCreate }, other: { G: other, F64: other.Float64Array, Sub: vm.runInContext("(class S extends Float64Array {})", ctx), OC: other.Object.create } };

// ---- the window and the hooks
ErrC.stackTraceLimit = 64;
const W = { on: false, post: false, lines: [] };
function hit() {
  if (!W.on) return;
  W.on = false;
  try {
    const st = new ErrC().stack, ls = RApply(strSplit, st, ["\n"]);
    let where = "<none>";
    for (let i = 1; i < ls.length; i++) {
      const ln = ls[i];
      const at = RApply(strIndexOf, ln, [shimMark]);
      if (at < 0) continue;
      const rest = RApply(strSlice, ln, [at + shimMark.length]);
      const parts = RApply(strSplit, rest, [":"]);
      where = parts.length > 1 ? parts[1] : "?";
      break;
    }
    push(W.lines, (W.post ? "post:" : "") + where);
  } finally { W.on = true; }
}
function hidden(G, name) {
  const run = (src) => (G === globalThis ? (0, eval)(src) : vm.runInContext(src, ctx));
  switch (name) {
    case "%TypedArray%": return run("Object.getPrototypeOf(Int8Array)");
    case "%ArrayIteratorPrototype%": return run("Object.getPrototypeOf([][Symbol.iterator]())");
    case "%SetIteratorPrototype%": return run("Object.getPrototypeOf(new Set().values())");
    case "%IteratorPrototype%": return run("Object.getPrototypeOf(Object.getPrototypeOf([][Symbol.iterator]()))");
    case "%GeneratorPrototype%": return run("Object.getPrototypeOf(function* () {}).prototype");
    default: return undefined;
  }
}
function resolve(G, path) {
  const parts = path.split(".");
  let o = parts[0] === "globalThis" ? G : parts[0][0] === "%" ? hidden(G, parts[0]) : G[parts[0]];
  for (let i = 1; i < parts.length - 1; i++) { if (o == null) return null; const d = RGOPD(o, parts[i]); o = d ? ("value" in d ? d.value : undefined) : o[parts[i]]; }
  if (o == null || (typeof o !== "object" && typeof o !== "function")) return null;
  const last = parts[parts.length - 1];
  const k = last.startsWith("@@") ? Symbol[last.slice(2)] : last;
  const d = RGOPD(o, k);
  if (d === undefined) return null;
  return { o, k, d };
}
function variantsOf(t) {
  const out = [];
  if (t.d.configurable) push(out, "accessor");
  if ("value" in t.d && typeof t.d.value === "function" && (t.d.writable || t.d.configurable)) push(out, "proxy");
  return out;
}
function install(t, variant) {
  const { o, k, d } = t;
  if (variant === "accessor") {
    const get = "value" in d ? function () { hit(); return d.value; } : function () { hit(); return d.get === undefined ? undefined : RApply(d.get, this, []); };
    const set = "value" in d ? function (v) { hit(); RDefine(this, k, { value: v, writable: true, enumerable: true, configurable: true }); } : function (v) { hit(); if (d.set) RApply(d.set, this, [v]); };
    RDefine(o, k, { get, set, enumerable: d.enumerable, configurable: true });
  } else {
    const f = d.value;
    const p = new PX(f, { apply(tg, th, a) { hit(); return RApply(tg, th, a); }, construct(tg, a, nt) { hit(); return RConstruct(tg, a, nt); } });
    RDefine(o, k, { value: p, writable: d.writable, enumerable: d.enumerable, configurable: d.configurable });
  }
  return () => RDefine(o, k, d);
}

// ---- kernels: each as built, and with its memory made SHARED (the wasm memory section rewritten: flag 3, a maximum)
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
      const nb = [1, 3, ...leb(min), ...leb(Math.max(max, min + 64))];
      out.push(5, ...leb(nb.length), ...nb); done = true;
    } else out.push(...b.subarray(i, j + size));
    i = j + size;
  }
  if (!done) throw new Error("no memory section");
  return new U8(out);
}

// ---- the buffers a row's view is made over (per kernel instance; prepared once, never written by the harness)
const SHAPES = ["plain", "subclass", "caller-proto", "logged-proto"];
// the caller's own reads, in order: a caller-defined prototype whose `constructor` / `BYTES_PER_ELEMENT` accessors log
// ("c" / "b") and answer what the class's would
const LOG = [];
const viewsOf = (R, buf, off, len) => { const v = {}; for (const sh of SHAPES) v[sh] = view(R, sh, buf, off, len); return v; };
function buffers(k, shared, R) {
  const mem = k.exports.memory;
  const out = {};
  // superseded (unrecorded): shared, alive over the block; unshared, detached (its views made before the growth)
  const B = (buf, off, len) => ({ views: viewsOf(R, buf, off, len), buf });
  // the instance's buffer (seen at `instantiate`), then superseded by a growth outside the shim
  const sup = ogBuf(mem);
  out[shared ? "mem-superseded-shared" : "mem-superseded-unshared"] = B(sup, 0, 2);
  grow(mem, 1);
  // a buffer current only between two growths outside the shim, taken through another realm's getter: never seen
  out["mem-superseded-unobserved"] = B(ogBuf(mem), 0, 2);
  grow(mem, 1);
  out["mem-current"] = B(ogBuf(mem), 0, 2);
  out["foreign"] = B(new AB(64), 8, 2);
  out["frozen-foreign"] = B(OFreeze(new AB(64)), 8, 2);
  out["foreign-shared"] = B(new SAB(64), 8, 2);
  out["foreign-shared-page"] = B(new SAB(65536), 8, 2);
  // caller-frozen SharedArrayBuffers: not a page multiple; larger than the memory; a page (round 3 refused it)
  out["frozen-foreign-shared-64"] = B(OFreeze(new SAB(64)), 8, 2);
  out["frozen-foreign-shared-large"] = B(OFreeze(new SAB(65536 * 512)), 8, 2);
  out["frozen-foreign-shared-page"] = B(OFreeze(new SAB(65536)), 8, 2);
  // another memory's buffer of the same kind (round 3 refused the shared one)
  out["other-memory"] = B(ogBuf(new Mem(shared ? { initial: 1, maximum: 4, shared: true } : { initial: 1, maximum: 4 })), 8, 2);
  return out;
}
// zero-length: a 0-page memory's buffer retained, then the memory grown; carried by a kernel whose exports name that memory
function zeroCase(k, shared, R, grown = true) {
  const m0 = new Mem(shared ? { initial: 0, maximum: 4, shared: true } : { initial: 0, maximum: 4 });
  const buf = ogBuf(m0);
  const views = viewsOf(R, buf, 0, 0);
  if (grown) grow(m0, 1);
  const ex = Object.assign({}, k.exports, { memory: m0 });
  return { kernel: Object.assign({}, k, { exports: ex }), views, buf };
}

function view(R, shape, buf, off, len) {
  if (shape === "subclass") return new R.Sub(buf, off, len);
  const v = new R.F64(buf, off, len);
  if (shape === "caller-proto") RSetProto(v, R.OC(R.F64.prototype));
  if (shape === "logged-proto") {
    const p = R.OC(R.F64.prototype), C = R.F64;
    RDefine(p, "constructor", { get() { push(LOG, "c"); return C; }, configurable: true });
    RDefine(p, "BYTES_PER_ELEMENT", { get() { push(LOG, "b"); return 8; }, configurable: true });
    RSetProto(v, p);
  }
  return v;
}
function hex(x) { const d = new DataView(new AB(8)); d.setFloat64(0, x); return d.getBigUint64(0).toString(16); }
function observe(f) {
  LOG.length = 0;
  W.lines = []; W.post = false; W.on = true;
  let r;
  try { const out = f(); W.on = false; r = { ok: true, value: typeof out.value === "number" ? hex(out.value) : String(out.value), outs: Object.keys(out.outs || {}).sort() }; }
  catch (e) { W.on = false; r = { ok: false, name: e && e.name, key: (e && e.key) ?? null, msg: String(e && e.message).slice(0, 160) }; }
  r.hits = W.lines.slice();
  r.order = LOG.join("");
  return r;
}

// the kernel's own export, wrapped: every hit after it is post-kernel (the write-back and the return decode)
function wrapK(k) {
  const ex = {};
  for (const key of Reflect.ownKeys(k.exports)) {
    const v = k.exports[key];
    ex[key] = typeof v === "function" && (key === "t1" || key === "t2" || key === "wb" || key === "ll2" || key === "bt" || key === "ss") ? function (...a) { W.post = true; return RApply(v, this, a); } : v;
  }
  return Object.assign({}, k, { exports: ex });
}
const lines = [];
const NAMES = plan.names || { call: "call", instantiate: "instantiate" };
// the shipped entries, with the provenance marks around them (the shim reads the memory's current buffer at both)
const bind = (m) => {
  const c = m[NAMES.call], inst = m[NAMES.instantiate];
  return {
    call(k, f, p, a, o) {
      const mem = memOfK(k), n = arguments.length;
      seen(mem);
      try { return n >= 5 ? c(k, f, p, a, o) : n === 4 ? c(k, f, p, a) : n === 3 ? c(k, f, p) : n === 2 ? c(k, f) : n === 1 ? c(k) : c(); }
      finally { seen(mem); }
    },
    async instantiate(b) { const k = await inst(b); seen(memOfK(k)); return k; },
  };
};
const rowOf = (buf, k) => ({ prov: provOf(buf, memOfK(k)), detached: isDetached(buf) });
async function runAll(mod, capture, realm, target, variant) {
  const ffi = bind(mod);
  const R = REALMS[realm];
  const bytes = { t1: readFileSync(plan.kernels.t1), t2: readFileSync(plan.kernels.t2), wb: readFileSync(plan.kernels.wb) };
  const ks = {};
  for (const shared of [false, true]) {
    ks[shared] = { t1: wrapK(await ffi.instantiate(shared ? sharedWasm(bytes.t1) : bytes.t1)), t2: wrapK(await ffi.instantiate(shared ? sharedWasm(bytes.t2) : bytes.t2)) };
  }
  const wb = wrapK(await ffi.instantiate(bytes.wb));
  // a call on ANOTHER memory first, one that never grows: whatever the shim caches about the memory it decided last
  // (its probe of that memory's buffer) is then alive and about the wrong memory when the rows below run
  {
    const anchor = await ffi.instantiate(bytes.t2);
    try { ffi.call(anchor, "t2", ["Array[float64, 2]"], [[new F64([1, 2]), new F64(new AB(16))]], { returnType: "float" }); } catch (e) { /* a capture that refuses it */ }
  }
  const prepared = {};
  // each kernel's buffers, then a call that lets the shim see its current one before anything else grows: a growth of
  // ANY shared memory makes V8 hand out a NEW SharedArrayBuffer object for every other shared memory too (same length,
  // same block), so an unseen current buffer stops being the current one (the documented residual)
  const seeK = (k, fn) => { try { ffi.call(k, fn, [fn === "t1" ? "Array[float64]" : "Array[float64, 2]"], [fn === "t1" ? new F64(1) : [new F64(1)]], { returnType: "float" }); } catch (e) { /* a capture that refuses it */ } };
  for (const shared of [false, true]) {
    // (seen before as well: an earlier kernel's growth refreshed this one's buffer object since its instantiation)
    seeK(ks[shared].t1, "t1");
    const t1b = buffers(ks[shared].t1, shared, R);
    seeK(ks[shared].t1, "t1");
    seeK(ks[shared].t2, "t2");
    const t2b = buffers(ks[shared].t2, shared, R);
    seeK(ks[shared].t2, "t2");
    const zeroCur = zeroCase(ks[shared].t1, shared, R, false);
    seeK(zeroCur.kernel, "t1");
    prepared[shared] = { t1: t1b, t2: t2b, zeroCur, zeroGrow: zeroCase(ks[shared].t2, shared, R, false), zero: zeroCase(ks[shared].t1, shared, R) };
  }
  let uninstall = null;
  const tinfo = target === null ? null : resolve(R.G, target);
  if (tinfo !== null && capture === "after") uninstall = install(tinfo, variant);
  const emit = (row, o) => push(lines, JSONs(Object.assign({ capture, realm, target, variant }, row, o)));
  try {
    for (const shared of [false, true]) {
      for (const shape of SHAPES) {
        for (const [bname, B] of Object.entries(prepared[shared].t2)) {
          const row0 = new F64([1, 2]); // (this realm's: the row under test is row 1)
          const x = B.views[shape];
          const o = observe(() => ffi.call(ks[shared].t2, "t2", ["Array[float64, 2]"], [[row0, x]], { returnType: "float" }));
          emit(Object.assign({ fam: "rows", fn: "t2", shared, shape, buffer: bname }, rowOf(B.buf, ks[shared].t2)), o);
        }
        {
          const kk = ks[shared].t2, mem = kk.exports.memory;
          const rows = [new F64([1, 2])];
          let gb = null;
          RDefine(rows, 1, { get() { grow(mem, 1); gb = ogBuf(mem); return view(R, shape, gb, 0, 2); }, enumerable: true, configurable: true });
          const o = observe(() => ffi.call(kk, "t2", ["Array[float64, 2]"], [rows], { returnType: "float" }));
          emit(Object.assign({ fam: "rows", fn: "t2", shared, shape, buffer: "mem-grown-during" }, rowOf(gb, kk)), o);
        }
        {
          // the same from a 0-page memory: `live` is then empty when the row's getter grows it
          const zg = prepared[shared].zeroGrow, mem = zg.kernel.exports.memory;
          const rows = [new F64([1, 2])];
          let gb = null;
          RDefine(rows, 1, { get() { grow(mem, 1); gb = ogBuf(mem); return view(R, shape, gb, 0, 2); }, enumerable: true, configurable: true });
          const o = observe(() => ffi.call(zg.kernel, "t2", ["Array[float64, 2]"], [rows], { returnType: "float" }));
          emit(Object.assign({ fam: "rows", fn: "t2", shared, shape, buffer: "mem-grown-during-from-zero" }, rowOf(gb, zg.kernel)), o);
        }
        for (const [bname, B] of Object.entries(prepared[shared].t1)) {
          const x = B.views[shape];
          const o = observe(() => ffi.call(ks[shared].t1, "t1", ["Array[float64]"], [x], { returnType: "float" }));
          emit(Object.assign({ fam: "rows", fn: "t1", shared, shape, buffer: bname }, rowOf(B.buf, ks[shared].t1)), o);
        }
        {
          // a 0-page memory's CURRENT (empty) buffer: no byte to probe
          const zc = prepared[shared].zeroCur;
          const o = observe(() => ffi.call(zc.kernel, "t1", ["Array[float64]"], [zc.views[shape]], { returnType: "float" }));
          emit(Object.assign({ fam: "rows", fn: "t1", shared, shape, buffer: "mem-current-zero" }, rowOf(zc.buf, zc.kernel)), o);
        }
        const z = prepared[shared].zero;
        const x = z.views[shape];
        const o = observe(() => ffi.call(z.kernel, "t1", ["Array[float64]"], [x], { returnType: "float" }));
        emit(Object.assign({ fam: "rows", fn: "t1", shared, shape, buffer: "mem-superseded-zero" }, rowOf(z.buf, z.kernel)), o);
      }
    }
    // malformed calls and the other return / parameter kinds: every refusal arm of `call`, `effectiveReadBack` and
    // `arrayToWasm`, observed against main (value, or error name and message)
    if (plan.kernels.ll2) {
      const t1 = ks[false].t1, t2 = ks[false].t2;
      const ll2 = wrapK(await ffi.instantiate(readFileSync(plan.kernels.ll2))), bt = wrapK(await ffi.instantiate(readFileSync(plan.kernels.bt)));
      const ss = wrapK(await ffi.instantiate(readFileSync(plan.kernels.ss)));
      const rowsOf = (k, rows) => Object.assign({}, k, { rows });
      const row = (k, fn, patch) => { const r = Object.assign({}, k.rows[fn], patch); const o = Object.create(null); o[fn] = r; return o; };
      const noAlloc = (k) => { const ex = {}; for (const key of Reflect.ownKeys(k.exports)) if (key !== "__alloc") ex[key] = k.exports[key]; return Object.assign({}, k, { exports: ex }); };
      const a1 = () => new F64([1, 2]);
      const E = {
        "kernel-without-rows": () => ffi.call(rowsOf(wb, undefined), "wb", ["list[float]"], [[1, 2]], { returnType: "float" }),
        "tabled-no-row": () => ffi.call(rowsOf(wb, Object.create(null)), "wb", ["list[float]"], [[1, 2]], { returnType: "float" }),
        "mutates-not-array": () => ffi.call(rowsOf(wb, row(wb, "wb", { mutates: 0 })), "wb", ["list[float]"], [[1, 2]], { returnType: "float" }),
        "mutates-not-int": () => ffi.call(rowsOf(wb, row(wb, "wb", { mutates: [0.5] })), "wb", ["list[float]"], [[1, 2]], { returnType: "float" }),
        "mutates-out-of-range": () => ffi.call(rowsOf(wb, row(wb, "wb", { mutates: [3] })), "wb", ["list[float]"], [[1, 2]], { returnType: "float" }),
        "mutates-negative": () => ffi.call(rowsOf(wb, row(wb, "wb", { mutates: [-1] })), "wb", ["list[float]"], [[1, 2]], { returnType: "float" }),
        "mutates-unsorted": () => ffi.call(rowsOf(ll2, row(ll2, "ll2", { mutates: [1, 0] })), "ll2", ["list[float]", "list[float]"], [[1], [2]], { returnType: "float" }),
        "mutates-repeated": () => ffi.call(rowsOf(ll2, row(ll2, "ll2", { mutates: [0, 0] })), "ll2", ["list[float]", "list[float]"], [[1], [2]], { returnType: "float" }),
        "row-frozen-not-false": () => ffi.call(rowsOf(wb, row(wb, "wb", { frozen: true })), "wb", ["list[float]"], [[1, 2]], { returnType: "float" }),
        "opts-frozen-mismatch": () => ffi.call(wb, "wb", ["list[float]"], [[1, 2]], { returnType: "float", frozen: true }),
        "opts-frozen-agrees": () => ffi.call(wb, "wb", ["list[float]"], [[1, 2]], { returnType: "float", frozen: false }),
        "table-less-frozen-bit": () => ffi.call(rowsOf(wb, null), "wb", ["list[float]"], [[1, 2]], { returnType: "float", frozen: true }),
        "no-such-export": () => ffi.call(wb, "nope", ["list[float]"], [[1, 2]], { returnType: "float" }),
        "unsupported-param": () => ffi.call(rowsOf(t1, null), "t1", ["dict"], [{}], { returnType: "float" }),
        "readback-not-a-list": () => ffi.call(rowsOf(wb, null), "wb", ["list[float]"], [[1, 2]], { returnType: "float", readBack: [3] }),
        "unsupported-return": () => ffi.call(t1, "t1", ["Array[float64]"], [a1()], { returnType: "dict" }),
        "default-return-int": () => ffi.call(t1, "t1", ["Array[float64]"], [a1()]),
        "no-alloc-export": () => ffi.call(noAlloc(t1), "t1", ["Array[float64]"], [a1()], { returnType: "float" }),
        "arg-count": () => ffi.call(t1, "t1", ["Array[float64]"], [a1(), a1()], { returnType: "float" }),
        "args-not-array": () => ffi.call(t1, "t1", ["Array[float64]"], 5, { returnType: "float" }),
        "rows-not-an-array": () => ffi.call(t2, "t2", ["Array[float64, 2]"], [a1()], { returnType: "float" }),
        "rows-empty": () => ffi.call(t2, "t2", ["Array[float64, 2]"], [[]], { returnType: "float" }),
        // a 2-D row that is no view: a plain object, a raw foreign buffer (the deep decision brands it first)
        "row-a-plain-object": () => ffi.call(t2, "t2", ["Array[float64, 2]"], [[a1(), { 0: 1, 1: 2, length: 2 }]], { returnType: "float" }),
        "row-the-memory-object": () => ffi.call(t2, "t2", ["Array[float64, 2]"], [[a1(), t2.exports.memory]], { returnType: "float" }),
        "row-a-foreign-buffer": () => ffi.call(t2, "t2", ["Array[float64, 2]"], [[a1(), new AB(16)]], { returnType: "float" }),
        "row-a-foreign-shared-buffer": () => ffi.call(t2, "t2", ["Array[float64, 2]"], [[a1(), OFreeze(new SAB(65536))]], { returnType: "float" }),
        "1d-not-a-buffer": () => ffi.call(t1, "t1", ["Array[float64]"], [[1, 2]], { returnType: "float" }),
        "1d-wrong-class": () => ffi.call(t1, "t1", ["Array[float64]"], [new Int32Array(2)], { returnType: "float" }),
        "two-lists": () => ffi.call(ll2, "ll2", ["list[float]", "list[float]"], [[1.5], [2]], { returnType: "float" }),
        "two-lists-one-object": () => { const xs = [1.5]; return ffi.call(ll2, "ll2", ["list[float]", "list[float]"], [xs, xs], { returnType: "float" }); },
        "bool-return": () => ffi.call(bt, "bt", ["list[float]"], [[1, 2]], { returnType: "bool" }),
        "str-return": () => ffi.call(ss, "ss", ["str"], ["ab"], { returnType: "str" }),
        "optional-str-return": () => ffi.call(ss, "ss", ["str"], ["ab"], { returnType: "str | None" }),
        "list-return-on-a-scalar-kernel": () => ffi.call(t1, "t1", ["Array[float64]"], [a1()], { returnType: "list[float]" }),
        "none-return": () => ffi.call(t1, "t1", ["Array[float64]"], [a1()], { returnType: "None" }),
        // a return kind the caller added to the module's exported (mutable) set: the decode has no arm for it
        "return-kind-added-to-the-export": () => {
          const S = mod.SCALAR_RETURNS;
          if (!(S instanceof Set)) return null; // (a host that does not export the set: no such row)
          S.add("dict");
          try { return ffi.call(t1, "t1", ["Array[float64]"], [a1()], { returnType: "dict" }); } finally { S.delete("dict"); }
        },
      };
      for (const [ename, f] of Object.entries(E)) {
        if (ename === "return-kind-added-to-the-export" && !(mod.SCALAR_RETURNS instanceof Set)) continue;
        emit({ fam: "errors", fn: ename }, observe(f));
      }
    }
    // the read-back family: a table-less and a tabled module; the caller's indices in every shape the protocol allows
    const RB = {
      "none": () => undefined,
      "array": () => [0],
      "set": () => new Set([0]),
      "proxy-get-trap": () => new PX([], { get(t, k, r) { if (k === SYM_IT) return function* () { yield 0; }; return RGet(t, k, r); } }),
      "own-iterator-getter-once": () => { let n = 0; const a = [0]; RDefine(a, SYM_IT, { get() { if (++n > 1) throw new SyntaxErr("iterator read twice"); return ARR_IT; } }); return a; },
      "generator": () => (function* () { yield 0; })(),
      "not-iterable": () => ({}),
      "other-realm-array": () => vm.runInContext("[0]", ctx),
    };
    for (const tabled of [false, true]) {
      const k = tabled ? wb : Object.assign({}, wb, { rows: null });
      for (const [rname, mk] of Object.entries(RB)) {
        const xs = [1, 2];
        const rbv = mk(), opts = { returnType: "float", readBack: rbv };
        const o = observe(() => ffi.call(k, "wb", ["list[float]"], [xs], opts));
        o.after = xs.map((v) => hex(v));
        // the caller code ECMAScript's own iteration of the same value runs (IterableToList: what main's `new Set(caller)` /
        // `[...m, ...caller]` do to the caller's value), measured on a fresh one
        const v2 = mk();
        W.lines = []; W.post = false; W.on = true;
        try { if (v2 != null) [...v2]; } catch (e) { /* not iterable: the same TypeError path */ }
        W.on = false;
        o.spec = W.lines.length;
        emit({ fam: "readback", fn: "wb", tabled, rb: rname }, o);
      }
    }
  } finally { if (uninstall) uninstall(); }
}

let ffi0 = await import(shimUrl);
await runAll(ffi0, "none", "same", null, null);
await runAll(ffi0, "none", "other", null, null);
let fresh = 0;
for (const target of plan.targets) {
  for (const realm of ["same", "other"]) {
    const t = resolve(REALMS[realm].G, target);
    if (t === null) continue;
    for (const variant of variantsOf(t)) {
      await runAll(ffi0, "after", realm, target, variant);
      if (realm === "same" && plan.before) {
        // BEFORE the shim loads: a fresh instance of the module captures what is installed (the embedder's realm)
        const un = install(t, variant);
        let m;
        try { m = await import(shimUrl + (shimUrl.includes("?") ? "&" : "?") + "n645c=" + (++fresh)); } finally { un(); }
        // (the fresh instance captured the hook; its rows run with the original reinstalled, so a count is a captured hook)
        await runAll(m, "before", realm, target, variant);
      }
    }
  }
}
writeFileSync(outPath, lines.join("\n") + "\n");
console.log(JSON.stringify({ rows: lines.length }));
