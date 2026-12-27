"""W1 (plans/PLAN_W1.md): the ONE node driver of the W1 JS host legs, as text (written to a temp file at run time,
so it is a child of the pytest modules that use it, never a standalone test-drill entrypoint). Its header comment
documents the spec and the value encodings."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

RUNNER_JS = r'''// W1 (plans/PLAN_W1.md): ONE driver for the JS hosts of the W1 boundary tests and the #580 edge sweep.
//
//   node w1_runner.mjs <spec.mjs>        -> prints one line: the results (the recorder's text; `read_results`)
//
// spec = { mode: "shim" | "browser" | "glue", shim?: <abs path of a list_buffer.mjs copy>, calls: [...] }
//   shim/browser call: { wasm: <abs path>, fn, types: [...], args: [<enc>...], opts?: { returnType } }
//   spec.names (browser): { call, instantiate } export aliases of a BUILT chunk (e.g. the Gradio list_buffer chunk)
//   glue call:         { glue: <abs path of a glue/edge .js>, fn, args: [<enc>...] }
// "browser" runs the SAME shim calls inside headless Chromium (the pre-installed Playwright), serving the
// filesystem over a loopback HTTP server so the shim is imported as a real ES module by the browser.
//
// The argument encoding <enc> (a Python value's JS-host form; the Python side builds it):
//   {n: "<Number literal>"}  Number(...) ("NaN", "-0", "Infinity", "1e300", ...)
//   {nanbits: "<16 hex>"}    a NaN with exactly these bits (the sign of NaN)
//   {big: "<digits>"}        BigInt          {bool: b}   {str: s}   {nul: 1}   {undef: 1}
//   {box: "<Number literal>"} a float box (Number subclass with `__pyfloat__ === true`, the glue's brand)
//   {obj: "<Number literal>"} a plain object whose valueOf() returns the number (an `__float__` analogue)
//   {nobj: "<Number literal>"} `new Number(v)` (a Number wrapper object, no brand)
//   {arr: [...], store: "double" | "object"}  a plain Array of Numbers whose engine storage is raw doubles, or objects
//   {arr: [<enc>...]}        a plain Array    {f64: ["<lit>"...]} Float64Array   {i32: [..]} Int32Array
//   {ta: "<TypedArray ctor>", v: ["<lit>"...]}  any TypedArray (BigInt64Array elements are BigInt literals;
//                            "bits:<16 hex>" is a float element with exactly those f64 bits: the sign of NaN)
//   {rows: [<enc>...]}       an Array of rows (a 2-D Array[dtype, 2] argument)
//   {getter: [<enc A>, <enc B>]}  a 1-element Array whose index 0 is an ACCESSOR: the first read yields A, every
//                            later read B (W1 r2: a host that reads an element twice is caught)
//   inside an {arr: [...]} only (W1 r4, Codex r3 B2/B3: effects at the fast path's block boundaries):
//   {getat: [<enc A>, <enc B>]}  this slot is an ACCESSOR: the first read yields A, every later read B
//   {mut: {how, val, set?, to?, push?}}  this slot has a side effect when the host reads / converts it:
//                            how "get": an accessor returning <val> (an <enc>); how "valueOf": a float box of
//                            <val> (a {box: ..} enc) whose valueOf() runs the effect; the effect writes slot `set`
//                            with <to>, appends <push> and/or truncates to length <trunc>, on the SAME Array
//                            (every time it runs)
//   {opaque: 1}              a plain object with no numeric protocol
// W1 r7 (orchestrator option (b): the element kinds the slow path `__pyF64ListSlow` branches on), each of an <enc>:
//   {bx: <enc>}   a float box (the branded Number subclass) of that value     {nx: <enc>}  `new Number(<enc>)` (no brand)
//   {pbox: <enc>} a transparent Proxy of a float box (its methods bound to the target, so `Number(p)` converts)
//   {fobj: <enc>} a branded plain object (`__pyfloat__: true`) whose valueOf() returns the value
//   {fprim: <enc>} a branded plain object whose [Symbol.toPrimitive]() returns the value (no valueOf of its own)
//   {prim: <enc>} the same without the brand          {pobj: <enc>} a Proxy of an unbranded valueOf object
//   inside an {arr: [...]} only: {thr: "get"}  an accessor slot whose read THROWS RangeError("w1: the host read raised");
//                                {thr: "conv"} a float box whose valueOf() THROWS RangeError("w1: the host conversion raised")
//   a {mut: ...} with `on: <i>` applies its effect to ARGUMENT i's list instead of its own (W1 r7: a read of one list
//   that resizes a later list between its allocation and its write)
// W1 r9 (Codex r8 B1, the coverage policy: the ADMIT / REFUSE axis). Inside an {arr: [...]}, slot i may hold
//   {adm: {k: <kind>, v: <enc>}}  an element of kind k (tests/pythscribe/_w1_sweep.py ADM_KINDS) over the Number v. Every
//     hook a kind carries is a function or accessor that COUNTS its calls (`i:<name>.call`, `i:<name>.get`), and every
//     Proxy counts EVERY trap (`i:trap.<trap>:<key>`; functions bound to the target). The boundary must call none.
//   {parr: [...]}  as {arr}, the Array wrapped in a Proxy whose `get` trap counts each INDEX read (`i:arr.get`)
//   {set: [<enc>...]} a Set    {gen: [<enc>...]} a generator object    {dict: {k: <enc>}} a plain object (B2's axis)
//   {getat: ..} and {thr: ..} slots count their reads (`i:slot.get`).
// A call with `hooks: true` reports `hooks`: the counters of THIS call (reset after the arguments are built, read
// before anything else observes them), {"<slot>:<hook>": n}.
// W1 r8 (Codex r7 B2, the host-ABI axis): a spec with `abi: true` hooks `WebAssembly.instantiate` before any module is
// loaded: every instance's exports are re-exposed through a plain object whose functions consult the per-call FAULT
// (`c.fault`, null otherwise: transparent). The SAME hook serves the shims and the glue (whose instance is private):
//   {fn, how: "trap"}           the export throws WebAssembly.RuntimeError("w1: unreachable") (a trap, no __refuse)
//   {fn, how: "refuse", code}   the export sets `__refuse` to code, then traps (channel R)
//   {fn, how: "jserr"}          the export throws TypeError("w1: the export threw a JS error") (not a trap)
//   {fn, how: "ovf", code}      the export runs, then sets `__ovf` to code (channel O)
//   {fn, how: "trap-ovf", code} the export sets `__ovf` to code, then traps (an allocation inside the kernel: #625)
//   {fn, how: "num"}            the export's i64 result is returned as a Number (an int return that is no BigInt)
//   {fn, how: "hdr", arg}       the export runs, then bumps the length in list argument `arg`'s header (an escape)
//   {fn, how: "listret", vals, esize, big?}  the export runs, then returns a fresh list record of `vals`
//   {alloc: "skew"}             `__alloc` answers offset 4 (an allocator that does not align)
//   {alloc: "guard"}            `__alloc` leaves a 64-byte guard before every block (aligned, never the assumed offset)
// A shim call may also carry `kwrap: {omit: [export names], rows?: null}` (the kernel object `call` receives, its
// exports without those names, its `rows` replaced) and `tableAdd: <kind>` (added to the shim's exported
// SCALAR_RETURNS for the call: a return kind the table admits and no decode arm handles).
// A shim call with `fresh: true` (W1 r6) first poisons the linear memory above `__heap_ptr` (`__w1poison`).
//   {sameas: <i>}            the SAME object as argument i of this call (an alias observation)
// The marshal axis (`_w1_sweep.marshal_cases`): the states the read phase and the commit branch on. A call with
// `own: true` gets its own instance (a growth or a caller's allocation never reaches another row).
//   {sparse: <n>}            an Array of length n with no element (a length at the module's heap limit)
//   {ta, v, spoof: <ctor>}   a view whose OWN `constructor` / `BYTES_PER_ELEMENT` claim to be <ctor>'s
//   {ta, v, detach: 1}       a view whose buffer was transferred away
//   {ta, v, win: [off, n]}   the view of n elements at element off of a buffer holding v
//   {viewof: <i>, ta, off, count}  a view of count elements at element off of argument i's buffer
//   {ta, len: <n>, at: {<k>: "<lit>"}}  a view of n zeros but those elements
//   {kmem: "view"|"dataview"|"buffer"|"memory", ta}  an object over the kernel's OWN linear memory
//   a {mut: ...} may also `grow` the kernel's memory by that many pages (at its first read), or `alloc` that many bytes from it (filled with
//   0x5a, and `held` reports whether they still are after the call); `settable` gives the slot a setter (a data
//   property from then on), so the write-back lands in it
// A call with `observe: true` also reports `same` (Object.is(result, the argument named by `ident`: "arg0",
// "arg0[0]" or "arg0[arg1]" (W1 r5: the element at the index argument); omitted when `ident` is absent), `v8` (THE shared judge's raw V8 record of the result,
// tests/sweep_judge/v8_observe.mjs `observe`, injected verbatim below), `wire` (shim modes: the shim's OWN
// `encodeReturn(returnType, result)`, the wire the Gradio/Streamlit adapters send back), `after` (for each list
// argument index in `lists`: its elements' V8 records and, shim modes, its `encodeReturn` wire: mutation) and
// `setis` (with `setis: true`: Object.is(args[0][0], args[1]) after the call).
// The result encoding: {ok: <shown>} | {err: <name>, msg: <message>, detail?: <.detail>, ovf?: <.wasmOvf>}
//   shown: {num: String(v), negzero: Object.is(v, -0), bits: <16 hex of the f64>} | {big: ".."} |
//          {box: <shown of valueOf()>} | {bool: b} | {str: s} | {nul: 1} | {undef: 1} | {arr: [...]} |
//          {ta: <TypedArray ctor name>, arr: [...]}
import { readFileSync } from "node:fs";
import http from "node:http";
import { pathToFileURL, fileURLToPath } from "node:url";
import { createRequire } from "node:module";
// The Chromium leg's ONE mapping pair between a file's path and the URL the loopback server serves it at, both ways
// through the URL standard's file mapping: out, the path's `file:` URL path (`/C:/...` for a Windows drive path,
// `/home/...` on POSIX, percent-encoded); back, the file path of that URL path. A path pasted onto the base URL is no
// URL on Windows (`http://127.0.0.1:PORTC:\...`). `o`: `pathToFileURL` / `fileURLToPath` options ({windows: bool};
// the host's rule when omitted), so the controls (test_w1_runner_url_map.py) run both hosts' rules on any host.
// <w1-url-map>
const __w1served = (p, o) => pathToFileURL(p, o).pathname;
const __w1local = (u, o) => fileURLToPath(new URL(u, "file://"), o);
// </w1-url-map>

export const CODEC = String.raw`
/*V8_OBSERVE*/
/*W1_BOX_REGISTRY*/
function __w1bits(v) { const dv = new DataView(new ArrayBuffer(8)); dv.setFloat64(0, v); return dv.getBigUint64(0).toString(16).padStart(16, "0"); }
let __w1CUR = [];
let __w1H = null;
let __w1FAULT = null;
let __w1K = null;      // the kernel object the current shim call receives
let __w1HELD = null;   // [offset, bytes] a mut slot allocated from it
function __w1fault(f, ex, v, a) {
  const how = f.how;
  if (how === "trap") throw new WebAssembly.RuntimeError("w1: unreachable");
  if (how === "refuse") { ex.__refuse.value = f.code; throw new WebAssembly.RuntimeError("w1: unreachable"); }
  if (how === "trap-ovf") { ex.__ovf.value = f.code; throw new WebAssembly.RuntimeError("w1: unreachable"); }
  if (how === "jserr") throw new TypeError("w1: the export threw a JS error");
  const r = v(...a);
  if (how === "ovf") { ex.__ovf.value = f.code; return r; }
  if (how === "num") return Number(r);
  if (how === "hdr") { const dv = new DataView(ex.memory.buffer); dv.setInt32(a[f.arg], dv.getInt32(a[f.arg], true) + 1, true); return r; }
  if (how === "listret") {
    const w = f.esize, p = ex.__alloc(8 + f.vals.length * w), dv = new DataView(ex.memory.buffer);
    dv.setInt32(p, f.vals.length, true); dv.setInt32(p + 4, f.vals.length, true);
    f.vals.forEach((x, i) => { if (w === 4) dv.setInt32(p + 8 + 4 * i, x ? 1 : 0, true); else if (f.big) dv.setBigInt64(p + 8 + 8 * i, BigInt(x), true); else dv.setFloat64(p + 8 + 8 * i, __w1dec(x), true); });
    return p;
  }
  throw new Error("w1 runner: unknown fault " + how);
}
function __w1wrapExports(ex) {
  const w = {};
  for (const k of Object.keys(ex)) {
    const v = ex[k];
    if (typeof v !== "function") w[k] = v;
    else if (k === "__alloc") w[k] = function (n) {
      if (__w1FAULT && __w1FAULT.alloc === "skew") return 4;
      return __w1FAULT && __w1FAULT.alloc === "guard" ? v(n + 64) + 64 : v(n);
    };
    else w[k] = function (...a) { const f = __w1FAULT; return f && f.fn === k ? __w1fault(f, w, v, a) : v(...a); };
  }
  return w;
}
function __w1hookInstantiate() {
  if (globalThis.__w1hooked) return;
  globalThis.__w1hooked = true;
  const orig = WebAssembly.instantiate.bind(WebAssembly);
  WebAssembly.instantiate = async function (src, imports) {
    const r = await orig(src, imports);
    if (r instanceof WebAssembly.Instance) return { exports: __w1wrapExports(r.exports) };
    return { module: r.module, instance: { exports: __w1wrapExports(r.instance.exports) } };
  };
}
function __w1hit(slot, k) { if (__w1H) { const key = slot + ":" + k; __w1H[key] = (__w1H[key] || 0) + 1; } }
class __W1NSub extends Number {}
class __W1BoxSub extends __W1Box {}
// W1 r11: a class whose checker has the EXACT accepted shape but that does not extend Number (registered once, so the
// shared registry attests its brand: the shim must still refuse it, it has no [[NumberData]]), and a LOOK-ALIKE checker
// ("(o) => true", counting) offered once: the registry ignores it (were it accepted, every object would be admitted
// and every admission would count "reg:lookalike.call")
class __W1Forged { #w1Brand; static __pyIsBox(o) { return #w1Brand in o; } constructor(f) { this.f = f; } valueOf() { return this.f(); } }
__pyFloatBoxRegistry(__W1Forged.__pyIsBox);
__pyFloatBoxRegistry((o) => { __w1hit("reg", "lookalike.call"); return true; });
// ... a checker of the right form that tests ANOTHER binding than its parameter (ignored), and the forged class's
// checker offered a second time (kept once; never the box's: a producer that stops registering must stay unregistered)
let __w1Other = null;
class __W1Mismatch { #w1m; static __pyIsBox(o) { return #w1m in __w1Other; } }
__pyFloatBoxRegistry(__W1Mismatch.__pyIsBox);
__pyFloatBoxRegistry(__W1Forged.__pyIsBox);
function __w1key(k) { return typeof k === "symbol" ? "@@" + String(k.description).replace(/^Symbol\./, "") : String(k); }
const __W1TRAPS = ["get", "set", "has", "getOwnPropertyDescriptor", "getPrototypeOf", "setPrototypeOf", "ownKeys",
  "defineProperty", "deleteProperty", "isExtensible", "preventExtensions", "apply", "construct"];
function __w1proxy(t, slot, thr) {
  const h = {};
  for (const n of __W1TRAPS) h[n] = function (o, ...r) {
    __w1hit(slot, "trap." + n + (r.length && (typeof r[0] === "string" || typeof r[0] === "symbol") ? ":" + __w1key(r[0]) : ""));
    if (thr) throw new Error("USER HOOK RAN");
    const v = Reflect[n](o, ...r);
    return n === "get" && typeof v === "function" ? v.bind(o) : v;
  };
  return new Proxy(t, h);
}
function __w1cnt(slot, name, v) { return function () { __w1hit(slot, name + ".call"); return v; }; }
function __w1cget(o, prop, slot, name, v) {
  Object.defineProperty(o, prop, { get() { __w1hit(slot, name + ".get"); return v; }, configurable: true });
}
function __w1admCls(k, slot) {
  // a fresh class per element (its prototype hooks count for THIS slot)
  if (k === "box-sub-valueOf") return class extends __W1Box { valueOf() { __w1hit(slot, "valueOf.call"); return 2; } };
  if (k === "box-sub-toString") return class extends __W1Box { toString() { __w1hit(slot, "toString.call"); return "2"; } };
  if (k === "box-sub-toPrimitive-getter") return class extends __W1Box { get [Symbol.toPrimitive]() { __w1hit(slot, "@@toPrimitive.get"); return () => 2; } };
  if (k === "numsub-data-brand") { const C = class extends Number {}; Object.defineProperty(C.prototype, "__pyfloat__", { value: true }); return C; }
  throw new Error("w1 runner: no class for " + k);
}
function __w1adm(a, slot) {
  const k = a.k, v = __w1dec(a.v, slot);
  const box = () => new __W1Box(v);
  let o;
  switch (k) {
    case "box": return box();
    case "box-sub": return new __W1BoxSub(v);
    case "proto-proxy-box": return Object.setPrototypeOf(new Number(v), __w1proxy(__W1Box.prototype, slot));
    case "proto-proxy-box-throw": return Object.setPrototypeOf(new Number(v), __w1proxy(__W1Box.prototype, slot, true));
    case "proto-proxy-chain": return Object.setPrototypeOf(new Number(v), Object.create(__w1proxy(__W1Box.prototype, slot)));
    case "setproto-number-box": return Object.setPrototypeOf(new Number(v), __W1Box.prototype);
    case "setproto-plain-box": return Object.setPrototypeOf({ valueOf: __w1cnt(slot, "valueOf", v) }, __W1Box.prototype);
    case "create-box-proto": return Object.create(__W1Box.prototype);
    case "base-proto-number": return Object.setPrototypeOf(new Number(v), Object.getPrototypeOf(__W1Box.prototype));
    case "box-proto-proxy": return Object.setPrototypeOf(box(), __w1proxy(__W1Box.prototype, slot));
    case "box-proto-proxy-throw": return Object.setPrototypeOf(box(), __w1proxy(__W1Box.prototype, slot, true));
    case "box-proto-null": return Object.setPrototypeOf(box(), null);
    case "box-frozen": return Object.freeze(box());
    case "numsub-brand": return new (class extends Number { get __pyfloat__() { __w1hit(slot, "__pyfloat__.get"); return true; } })(v);
    case "proxy-box-throw": return __w1proxy(box(), slot, true);
    case "proxy-plain-throw": return __w1proxy({ valueOf: __w1cnt(slot, "valueOf", v) }, slot, true);
    case "box-own-valueOf": o = box(); o.valueOf = __w1cnt(slot, "valueOf", 2); return o;
    case "box-own-toString": o = box(); o.toString = __w1cnt(slot, "toString", "2"); return o;
    case "box-own-toPrimitive": o = box(); o[Symbol.toPrimitive] = __w1cnt(slot, "@@toPrimitive", 2); return o;
    case "box-own-toPrimitive-null": o = box(); o[Symbol.toPrimitive] = null; return o;
    case "box-own-brand": o = box(); __w1cget(o, "__pyfloat__", slot, "__pyfloat__", true); return o;
    case "box-own-getters":
      o = box();
      __w1cget(o, "__pyfloat__", slot, "__pyfloat__", true);
      __w1cget(o, Symbol.toPrimitive, slot, "@@toPrimitive", undefined);
      __w1cget(o, "valueOf", slot, "valueOf", __w1cnt(slot, "valueOf", 2));
      __w1cget(o, "toString", slot, "toString", __w1cnt(slot, "toString", "2"));
      return o;
    case "box-sub-valueOf": case "box-sub-toString": case "box-sub-toPrimitive-getter": case "numsub-data-brand":
      return new (__w1admCls(k, slot))(v);
    case "new-Number": return new Number(v);
    case "numsub": return new __W1NSub(v);
    case "number-null-proto": return Object.setPrototypeOf(new Number(v), null);
    case "proxy-box": return __w1proxy(box(), slot);
    case "proxy-plain": return __w1proxy({ valueOf: __w1cnt(slot, "valueOf", v) }, slot);
    case "plain-valueOf": return { valueOf: __w1cnt(slot, "valueOf", v) };
    case "plain-brand-valueOf": o = { valueOf: __w1cnt(slot, "valueOf", v) }; __w1cget(o, "__pyfloat__", slot, "__pyfloat__", true); return o;
    case "plain-toPrimitive": return { [Symbol.toPrimitive]: __w1cnt(slot, "@@toPrimitive", v) };
    case "plain-brand-toPrimitive-null": return { __pyfloat__: true, [Symbol.toPrimitive]: null, valueOf: __w1cnt(slot, "valueOf", v) };
    case "function": o = function () { __w1hit(slot, "function.call"); return v; }; o.valueOf = __w1cnt(slot, "valueOf", v); return o;
    case "symbol": return Symbol("w1");
    case "forged-brand": return new __W1Forged(__w1cnt(slot, "valueOf", v));
  }
  throw new Error("w1 runner: unknown adm kind " + k);
}
function __w1dec(e, slot) {
  if ("adm" in e) return __w1adm(e.adm, slot);
  if ("n" in e) return Number(e.n);
  if ("bx" in e) return new __W1Box(__w1dec(e.bx));
  if ("nx" in e) return new Number(__w1dec(e.nx));
  if ("pbox" in e) {
    const t = new __W1Box(__w1dec(e.pbox));
    return new Proxy(t, { get(o, k) { const v = Reflect.get(o, k); return typeof v === "function" ? v.bind(o) : v; } });
  }
  if ("fobj" in e) { const v = __w1dec(e.fobj); return { __pyfloat__: true, valueOf() { return v; } }; }
  if ("fprim" in e) { const v = __w1dec(e.fprim); return { __pyfloat__: true, [Symbol.toPrimitive]() { return v; } }; }
  if ("prim" in e) { const v = __w1dec(e.prim); return { [Symbol.toPrimitive]() { return v; } }; }
  if ("pobj" in e) { const v = __w1dec(e.pobj); return new Proxy({ valueOf() { return v; } }, {}); }
  if ("thr" in e && e.thr === "conv") {
    const b = new __W1Box(0.25);
    b.valueOf = function () { __w1hit(slot, "valueOf.call"); throw new RangeError("w1: the host conversion raised"); };
    return b;
  }
  if ("nanbits" in e) { const dv = new DataView(new ArrayBuffer(8)); dv.setBigUint64(0, BigInt("0x" + e.nanbits)); return dv.getFloat64(0); }
  if ("big" in e) return BigInt(e.big);
  if ("bool" in e) return e.bool;
  if ("str" in e) return e.str;
  if ("nul" in e) return null;
  if ("undef" in e) return undefined;
  if ("box" in e) return new __W1Box(Number(e.box));
  if ("obj" in e) { const v = Number(e.obj); return { valueOf() { return v; } }; }
  if ("nobj" in e) return new Number(Number(e.nobj));
  if ("parr" in e) {
    const a = __w1dec({ arr: e.parr }, slot);
    return new Proxy(a, { get(o, k, r) { if (typeof k === "string" && /^[0-9]+$/.test(k)) __w1hit(Number(k), "arr.get"); return Reflect.get(o, k, r); } });
  }
  if ("set" in e) return new Set(e.set.map((x) => __w1dec(x)));
  if ("gen" in e) { const xs = e.gen.map((x) => __w1dec(x)); return (function* () { yield* xs; })(); }
  if ("dict" in e) { const o = {}; for (const [k, x] of Object.entries(e.dict)) o[k] = __w1dec(x); return o; }
  if ("store" in e) {
    const vs = e.arr.map((x, i) => __w1dec(x, i));  // a map to Numbers fills an array of raw doubles
    if (e.store === "double") return vs;
    const a = vs.map(() => null);  // an array that once held a non-number keeps objects
    e.arr.forEach((x, i) => { a[i] = __w1dec(x, i); });
    return a;
  }
  if ("arr" in e) {
    const a = e.arr.map((x, i) => ("getat" in x || "mut" in x || x.thr === "get") ? undefined : __w1dec(x, i));
    e.arr.forEach((x, i) => {
      if (x.thr === "get") {
        Object.defineProperty(a, i, { get() { __w1hit(i, "slot.get"); throw new RangeError("w1: the host read raised"); }, enumerable: true, configurable: true });
      } else if ("getat" in x) {
        let reads = 0;
        Object.defineProperty(a, i, { get() { __w1hit(i, "slot.get"); return __w1dec(x.getat[reads++ === 0 ? 0 : 1], i); }, enumerable: true, configurable: true });
      } else if ("mut" in x) {
        const m = x.mut;
        let grown = false;  // once: a shim that reads the slot again after a growth must end, and be seen
        const effect = () => { const o = "on" in m ? __w1CUR[m.on] : a; if ("set" in m) o[m.set] = __w1dec(m.to); if ("push" in m) o.push(__w1dec(m.push)); if ("trunc" in m) o.length = m.trunc; if ("grow" in m && !grown) { grown = true; __w1K.exports.memory.grow(m.grow); } if ("alloc" in m) __w1take(m.alloc); };
        if (m.how === "get") {
          const set = m.settable ? function (w) { Object.defineProperty(a, i, { value: w, writable: true, enumerable: true, configurable: true }); } : undefined;
          Object.defineProperty(a, i, { get() { effect(); return __w1dec(m.val); }, set, enumerable: true, configurable: true });
        } else {
          const b = __w1dec(m.val);
          b.valueOf = function () { effect(); return Number.prototype.valueOf.call(this); };
          a[i] = b;
        }
      }
    });
    return a;
  }
  if ("f64" in e) return new Float64Array(e.f64.map(Number));
  if ("i32" in e) return new Int32Array(e.i32.map(Number));
  if ("sparse" in e) { const a = []; a.length = e.sparse; return a; }
  if ("viewof" in e) return new globalThis[e.ta](__w1CUR[e.viewof].buffer, e.off * globalThis[e.ta].BYTES_PER_ELEMENT, e.count);
  if ("kmem" in e) {
    const mem = __w1K.exports.memory;
    if (e.kmem === "view") return new globalThis[e.ta](mem.buffer, 1024, 2);
    if (e.kmem === "dataview") return new DataView(mem.buffer, 1024, 16);
    return e.kmem === "buffer" ? mem.buffer : mem;
  }
  if ("ta" in e && "len" in e) {
    const C = globalThis[e.ta], a = new C(e.len);
    for (const [k, x] of Object.entries(e.at)) a[k] = C === BigInt64Array ? BigInt(x) : Number(x);
    return a;
  }
  if ("ta" in e) {
    const C = globalThis[e.ta];
    const conv = (x) => typeof x === "string" && x.startsWith("bits:") ? __w1dec({ nanbits: x.slice(5) }) : (C === BigInt64Array ? BigInt(x) : Number(x));
    const a = new C(e.v.map(conv));
    if ("win" in e) return new C(a.buffer, e.win[0] * C.BYTES_PER_ELEMENT, e.win[1]);
    if ("spoof" in e) {
      const S = globalThis[e.spoof];
      Object.defineProperty(a, "constructor", { value: S });
      Object.defineProperty(a, "BYTES_PER_ELEMENT", { value: S.BYTES_PER_ELEMENT });
    }
    if ("detach" in e) structuredClone(a.buffer, { transfer: [a.buffer] });
    return a;
  }
  if ("rows" in e) return e.rows.map(__w1dec);
  if ("getter" in e) {
    const a = [undefined];
    let reads = 0;
    Object.defineProperty(a, 0, { get() { return __w1dec(e.getter[reads++ === 0 ? 0 : 1]); }, enumerable: true, configurable: true });
    return a;
  }
  if ("opaque" in e) return {};
  throw new Error("w1 runner: unknown arg encoding " + writeValue(e));
}
function __w1show(v) {
  if (ArrayBuffer.isView(v)) return { ta: v.constructor.name, arr: Array.from(v, __w1show) };
  if (Array.isArray(v)) return { arr: Array.from(v, __w1show) };
  if (v != null && typeof v === "object" && v.__pyfloat__ === true) return { box: __w1show(Number(v.valueOf())) };
  if (typeof v === "number") return { num: String(v), negzero: Object.is(v, -0), bits: __w1bits(v) };
  if (typeof v === "bigint") return { big: v.toString() };
  if (typeof v === "boolean") return { bool: v };
  if (typeof v === "string") return { str: v };
  if (v === null) return { nul: 1 };
  if (v === undefined) return { undef: 1 };
  return { other: String(v) };
}
function __w1err(e) {
  const r = { err: e && e.name ? e.name : typeof e, msg: e && e.message !== undefined ? String(e.message) : String(e) };
  if (e && e.detail !== undefined) r.detail = String(e.detail);
  if (e && e.wasmOvf !== undefined) r.ovf = e.wasmOvf;
  if (e && typeof e.__pyArgsRepr === "string") r.args = e.__pyArgsRepr;
  return r;
}
function __w1args(c) {
  const args = [];
  __w1CUR = args; // r7: a mut slot with "on" reaches a later argument (built below, before the call runs)
  for (const e of c.args) args.push(e && typeof e === "object" && "sameas" in e ? args[e.sameas] : __w1dec(e));
  return args;
}
function __w1wire(m, t, v) {
  try { return { wire: m.encodeReturn(t, v) }; } catch (e) { return { wireErr: String(e && e.message !== undefined ? e.message : e) }; }
}
function __w1observe(c, v, args, m) {
  const o = { ok: __w1show(v), v8: observe(v) };
  const enc = m && typeof m.encodeReturn === "function";
  if (enc) Object.assign(o, __w1wire(m, (c.opts && c.opts.returnType) || "int", v));
  if (c.lists) {
    o.after = c.lists.map((i) => {
      const a = Array.from(args[i]);
      const r = { v8: a.map(observe) };
      return enc ? Object.assign(r, __w1wire(m, c.types[i], a)) : r;
    });
  }
  if (c.ident === "arg0") o.same = Object.is(v, args[0]);
  else if (c.ident === "arg0[0]") o.same = Object.is(v, args[0][0]);
  else if (c.ident === "arg0[arg1]") o.same = Object.is(v, args[0][Number(args[1])]);
  if (c.setis) o.setis = args[0].length > 0 && Object.is(args[0][0], args[1]);
  return o;
}
// W1 r6 (Opus r5 B1): a FRESH buffer per call. The shim lays a list at the bump pointer, the same address call after
// call, so a SKIPPED store read back the previous call's value there. Every byte of linear memory above __heap_ptr
// (up to __W1_POISON_BYTES) is set to 0xA5 first: a skipped store then reads the f64 0xa5a5a5a5a5a5a5a5 (about -2.5e-127),
// no catalogue or filler value.
const __W1_POISON_BYTES = 1 << 20;
function __w1poison(k) {
  const ex = k.exports;
  if (!ex.memory || !ex.__heap_ptr) throw new Error("w1 runner: a fresh call needs the module's memory and __heap_ptr");
  const hp = ex.__heap_ptr.value;
  const end = Math.min(ex.memory.buffer.byteLength, hp + __W1_POISON_BYTES);
  if (end > hp) new Uint8Array(ex.memory.buffer, hp, end - hp).fill(0xa5);
}
// a caller's own allocation from the kernel's heap, made while the shim reads an argument: its bytes stay the caller's
function __w1take(n) {
  const p = __w1K.exports.__alloc(n) >>> 0;
  new Uint8Array(__w1K.exports.memory.buffer, p, n).fill(0x5a);
  __w1HELD = [p, n];
}
async function __w1runShim(m, calls, load) {
  const kernels = new Map();
  const out = [];
  for (const c of calls) {
    let hk = null;
    try {
      if (!kernels.has(c.wasm)) kernels.set(c.wasm, await m.instantiate(await load(c.wasm)));
      let kern = c.own ? await m.instantiate(await load(c.wasm)) : kernels.get(c.wasm);
      __w1K = kern;
      __w1HELD = null;
      const args = __w1args(c);
      if (c.fresh) __w1poison(kern);
      if (c.kwrap) {  // r8: the kernel object call() receives, with exports omitted / rows replaced
        const ex = Object.assign({}, kern.exports);
        for (const n of c.kwrap.omit || []) delete ex[n];
        kern = Object.assign({}, kern, { exports: ex });
        if ("rows" in c.kwrap) kern.rows = c.kwrap.rows;
      }
      if (c.tableAdd) m.SCALAR_RETURNS.add(c.tableAdd);
      __w1H = c.hooks ? {} : null;  // r8: count only the shim's own steps (the arguments are built, nothing observed yet)
      __w1FAULT = c.fault || null;
      let r;
      try { r = m.call(kern, c.fn, c.types, args, c.opts || {}); } finally {
        hk = __w1H; __w1H = null; __w1FAULT = null;
        if (c.tableAdd) m.SCALAR_RETURNS.delete(c.tableAdd);
      }
      // read before the arguments are observed: observing a list runs its getter again, which takes (and fills) a new block
      const held = __w1HELD && new Uint8Array(__w1K.exports.memory.buffer, ...__w1HELD).every((b) => b === 0x5a);
      const o = c.observe ? __w1observe(c, r.value, args, m) : { ok: __w1show(r.value) };
      if (hk) o.hooks = hk;
      if (held !== null) o.held = held;
      out.push(o);
    } catch (e) { const o = __w1err(e); if (hk) o.hooks = hk; out.push(o); }
  }
  return out;
}
`;

// R4-3: the spec is an ES module (`export default <literal>`, `spec_module`), the output the recorder's own text: this
// runner never references the JSON global (a program's `toJSON` / patched `JSON` cannot reach a record)
const spec = (await import(pathToFileURL(process.argv[2]).href)).default;
// W1 r10 (the registry-state axis, _w1_sweep.registry_rows): the state of the shared box-registry slot on globalThis
// BEFORE any module (this runner's CODEC included) loads, and which module loads first. Every hook a hostile slot
// carries counts into `globalThis.__w1slot` (reported per call as `slot`; expected 0).
globalThis.__w1slot = 0;
if (spec.registry) {
  const key = Symbol.for("pythscribe.float-box-checkers/2");
  const hit = () => { globalThis.__w1slot++; };
  if (spec.registry === "accessor") {
    Object.defineProperty(globalThis, key, { get() { hit(); throw new Error("USER HOOK RAN"); }, set(v) { hit(); } });
  } else if (spec.registry === "not-a-registry") {
    // W1 r11: a data slot holding a counting CALLABLE Proxy (of a function that admits everything), not a registry
    // function with source text: recognised by Function.prototype.toString (no trap), never called, never read
    Object.defineProperty(globalThis, key, { value: new Proxy(function reg(x) { hit(); return true; },
      Object.fromEntries(["get", "has", "getOwnPropertyDescriptor", "getPrototypeOf", "ownKeys", "apply", "construct"].map((n) => [n, (...a) => { hit(); return Reflect[n](...a); }]))) });
  } else if (spec.registry === "not-a-function") {
    // a data slot holding a counting Proxy OBJECT: rejected by its typeof alone (no trap)
    Object.defineProperty(globalThis, key, { value: new Proxy({},
      Object.fromEntries(["get", "has", "getOwnPropertyDescriptor", "getPrototypeOf", "ownKeys", "isExtensible"].map((n) => [n, (...a) => { hit(); return Reflect[n](...a); }]))) });
  }
  if (spec.registry === "non-extensible") Object.preventExtensions(globalThis);
  if (spec.registry === "module-first" || spec.registry === "non-extensible") {
    // the module under test (and what it imports) loads BEFORE the runner's own registry helper
    for (const u of new Set(spec.mode === "glue" ? spec.calls.map((c) => c.glue) : [spec.shim])) await import(pathToFileURL(u).href);
  }
}

const ev = new Function(CODEC + "\nreturn { __w1dec, __w1show, __w1err, __w1runShim, __w1observe, __w1args, __w1hookInstantiate, writeValue, emit, setFault: (f) => { __w1FAULT = f; }, __pyFloatBoxHas };");
const { __w1dec, __w1show, __w1err, __w1runShim, __w1observe, __w1args, __w1hookInstantiate, writeValue: __w1write, emit: __w1emit, setFault, __pyFloatBoxHas } = ev();
const __W1_CHUNK = 2000;
let results;
// W1 r10 + DIFFKIT R4-3: every hook a hostile registry slot ran is stamped on each record (`slot`) BEFORE the recorder
// writes it (the node legs write after their last call, so the count is final); a browser page writes its records in
// its own realm, where the node slot is not observable, so a registry state there is refused
const __w1slotted = (rs) => spec.registry ? rs.map((o) => Object.assign({}, o, { slot: globalThis.__w1slot })) : rs;
if (spec.registry && spec.mode === "browser") throw new Error("w1 runner: a registry state runs on the node legs only");
if (spec.abi) __w1hookInstantiate();  // r8: before any module is instantiated (the glue's instance is created at import)
if (spec.mode === "shim") {
  const m = await import(pathToFileURL(spec.shim).href);
  results = [__w1write(__w1slotted(await __w1runShim(m, spec.calls, async (p) => readFileSync(p))))];
} else if (spec.mode === "glue") {
  const rs = [];
  const mods = new Map();
  for (const c of spec.calls) {
    try {
      if (!mods.has(c.glue)) mods.set(c.glue, await import(pathToFileURL(c.glue).href));
      const args = __w1args(c);
      setFault(c.fault || null);
      let v;
      try { v = mods.get(c.glue)[c.fn](...args); } finally { setFault(null); }
      const o = c.observe ? __w1observe(c, v, args) : { ok: __w1show(v) };
      // W1 r11: every float box a compiled glue returns must be attested by the shared registry (its class registered its
      // checker); observed wherever the runner and the glue share one registry (a private-registry state cannot attest)
      // (only an object carrying the glue's own brand: an argument returned by identity, e.g. a caller's `new Number`, is
      // the caller's object, not a box the glue made)
      if ((!spec.registry || spec.registry === "module-first") && v !== null && typeof v === "object") {
        let isBox = false;
        try { Number.prototype.valueOf.call(v); isBox = v.__pyfloat__ === true; } catch (e) { isBox = false; }
        if (isBox) o.reg = __pyFloatBoxHas(v);
      }
      rs.push(o);
    } catch (e) { rs.push(__w1err(e)); }
  }
  results = [__w1write(__w1slotted(rs))];
} else if (spec.mode === "browser") {
  // CJS resolution (NODE_PATH / a global install), as `require("playwright")` resolves it
  const { chromium } = createRequire(import.meta.url)("playwright");
  const server = http.createServer((req, res) => {
    const u = new URL(req.url, "http://x").pathname;
    if (u === "/__w1") { res.writeHead(200, { "content-type": "text/html" }); res.end("<!doctype html><title>w1</title>"); return; }
    try {
      const p = __w1local(u);
      const body = readFileSync(p);
      const type = p.endsWith(".mjs") || p.endsWith(".js") ? "text/javascript" : p.endsWith(".wasm") ? "application/wasm" : "application/octet-stream";
      res.writeHead(200, { "content-type": type });
      res.end(body);
    } catch (e) { res.writeHead(404); res.end(); }
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const base = `http://127.0.0.1:${server.address().port}`;
  // nanprop r10 (RCA R10 M10-4): these keep time out of a cell's outcome as far as the flags reach; a loaded machine still
  // moves a few signalling-NaN cells (the quiet bit alone: `_w1_sweep.outcomes`). Compilation runs on
  // the main thread (with concurrent compilation the D17 signalling-NaN cells flipped between exact and quieted from
  // run to run, 2-8 cells per run, measured); a major collection runs when the program's allocations call for it,
  // never as a task the browser schedules (incremental marking finished "via task" dropped a function's type feedback
  // at another call in each run, and four cells per leg flipped with it). Chromium stops reading `--js-flags` at the
  // first name its V8 does not know, and says nothing: that name and every one after it is unset (tested: all known)
  const browser = await chromium.launch({ args: ["--js-flags=--single-threaded --no-incremental-marking --no-memory-reducer --predictable-gc-schedule"] });
  try {
    const page = await browser.newPage();
    await page.goto(base + "/__w1");
    await page.addScriptTag({ content: CODEC + "\nwindow.__w1runShim = __w1runShim;" });
    // W1 r7: the calls cross the page boundary in chunks (one evaluate of every call held every argument and result
    // in the driver's heap at once: the r7 axis took it past node's default 2 GB heap)
    results = [];
    for (let i = 0; i < spec.calls.length; i += __W1_CHUNK) {
      const calls = spec.calls.slice(i, i + __W1_CHUNK);
      // every file the page loads is named by its served URL (`__w1served`), never by its filesystem path
      const served = Object.fromEntries(calls.filter((c) => typeof c.wasm === "string").map((c) => [c.wasm, __w1served(c.wasm)]));
      const part = await page.evaluate(async ({ shimUrl, calls, base, names, served }) => {
        const raw = await import(shimUrl);
        // a BUILT chunk exports minified aliases (`call as n`): `names` maps the shim's names to them
        const m = names ? { instantiate: raw[names.instantiate], call: raw[names.call], encodeReturn: raw[names.encodeReturn] } : raw;
        // R4-3: the page's results are written by the recorder IN the page (the realm the kernels ran in)
        return writeValue(await window.__w1runShim(m, calls, async (p) => new Uint8Array(await (await fetch(base + served[p])).arrayBuffer())));
      }, { shimUrl: base + __w1served(spec.shim), calls, base, names: spec.names || null, served });
      results.push(part);
    }
  } finally {
    await browser.close();
    server.close();
  }
} else {
  throw new Error("w1 runner: unknown mode " + spec.mode);
}
// one line: the array of the chunks' texts, each written by the recorder (`read_results` decodes it)
__w1emit(results);
'''

def url_map_text(runner: str | None = None) -> str:
    """The Chromium leg's path <-> served-URL mapping pair, as the runner text holds it (between its
    `<w1-url-map>` marker lines): the one source the runner runs and the controls test."""
    m = re.search(r"^// <w1-url-map>\n(.*?)^// </w1-url-map>\n", RUNNER_JS if runner is None else runner, re.M | re.S)
    if not m:
        raise RuntimeError("the W1 runner holds no <w1-url-map> block")
    return m.group(1)


_PATH: Path | None = None
V8_OBSERVE = Path(__file__).resolve().parents[1] / "sweep_judge" / "v8_observe.mjs"


def v8_observe_text() -> str:
    """THE shared judge's V8 recorder (`tests/sweep_judge/v8_observe.mjs`), as plain script text: its `export`
    keywords and full-line comments dropped, its `globalThis` hook kept, so the SAME code runs in node and inside
    Chromium (the CODEC is injected as a script tag there). One source; a drift there is a drift here."""
    js = V8_OBSERVE.read_text(encoding="utf-8")
    js = re.sub(r"^export ", "", js, flags=re.M)
    js = "\n".join(ln for ln in js.splitlines() if not ln.lstrip().startswith("//"))  # its comments quote with backticks
    if "function observe(v)" not in js:
        raise RuntimeError("tests/sweep_judge/v8_observe.mjs has no `observe(v)`")
    if "`" in js or "${" in js:
        raise RuntimeError("v8_observe.mjs code holds a backtick: it cannot be embedded in the String.raw CODEC")
    return js


REPO = Path(__file__).resolve().parents[2]
BOX_REGISTRY = REPO / "crates" / "pyths_codegen_wasm" / "src" / "float_box_registry.js"
# W1 r11: `W1_MUTANT_BRIDGE` plants a mutated emitter text for the runner's box class (the "drop the brand from one
# producer" mutant, test_w1_edge_sweep_580.py); never set outside that test
BRIDGE = Path(os.environ.get("W1_MUTANT_BRIDGE") or REPO / "crates" / "pyths_codegen_wasm" / "src" / "bridge.rs")


def box_registry_text() -> str:
    """W1 r10/r11 (plans/RCA_W1.md sections 9, 10): the runner's float box is made by THE producer text: the registry
    helper (`float_box_registry.js`, the single source every site carries; its comment lines dropped: they quote with
    backticks) and the box class `bridge.rs` emits for `__PyFloatW` (`FLOAT_BOX_CLASS_JS`: the class with its private
    brand, then its one checker registration), verbatim, renamed `__W1Box`. A drift in
    either is a drift here (never a look-alike class: r9's runner class was not registered)."""
    js = "\n".join(ln for ln in BOX_REGISTRY.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("//"))
    # r11: the emitted class text is taken WHOLE (whatever it registers): a producer that stops registering, or loses
    # its brand, makes unregistered boxes here too, and the generated rows go RED (the "drop the brand" mutant)
    m = re.search(r'pub const FLOAT_BOX_CLASS_JS: &str = "(class __PyFloatW extends Number \{.*?)";\n',
                  BRIDGE.read_text(encoding="utf-8"))
    if not m:
        raise RuntimeError("bridge.rs no longer emits the __PyFloatW class (FLOAT_BOX_CLASS_JS)")
    js += "\n" + m.group(1).replace("\\n", "\n").replace("__PyFloatW", "__W1Box")
    if "`" in js or "${" in js:
        raise RuntimeError("the box registry holds a backtick: it cannot be embedded in the String.raw CODEC")
    return js


# nanprop r10 (RCA R10 M10-4): the node legs tier up synchronously too (node 22's Maglev follows
# `--concurrent-recompilation`), for the same reason as the Chromium legs' `--js-flags` in RUNNER_JS
NODE_V8_FLAGS = ("--no-concurrent-recompilation", "--no-concurrent-sparkplug")


def spec_module(spec: dict, path: Path) -> Path:
    """R4-3: write a runner spec as the ES module the runner imports (`export default <literal>`): a JSON text is a
    JS expression, and no key of a spec is `__proto__` (checked), so the module's value is the spec. `path` gets the
    `.mjs` suffix."""
    def keys(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "__proto__":
                    raise ValueError("a runner spec key `__proto__` changes an object literal's prototype")
                keys(v)
        elif isinstance(x, list):
            for v in x:
                keys(v)
    keys(spec)
    p = path.with_suffix(".mjs")
    p.write_text("export default " + json.dumps(spec) + ";\n", encoding="utf-8")
    return p


def read_results(stdout: str) -> list:
    """The runner's last stdout line (R4-3): a JSON array of chunk TEXTS, each the recorder's `writeValue` of a list
    of per-call results -> the per-call results, in call order."""
    out = []
    for text in json.loads(stdout.strip().splitlines()[-1]):
        if not isinstance(text, str):
            raise ValueError("w1 runner: a chunk that is not the recorder's text")
        out.extend(json.loads(text))
    return out


def runner_path() -> Path:
    """The runner written once per process to a private temp dir."""
    global _PATH
    if _PATH is None or not _PATH.is_file():
        d = Path(tempfile.mkdtemp(prefix="w1runner"))
        _PATH = d / "w1_runner.mjs"
        _PATH.write_text(RUNNER_JS.replace("/*V8_OBSERVE*/", v8_observe_text()).replace("/*W1_BOX_REGISTRY*/", box_registry_text()),
                          encoding="utf-8", newline="\n")
    return _PATH
