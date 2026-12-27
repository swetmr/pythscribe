// pythscribe list-buffer FFI shim (v0.2.5 M1).
//
// A `@wasm` kernel may only RETURN a scalar (M0 / compiler admission #364), and the compiler's
// generated glue copies `list` parameters INTO linear memory but never back out -- so a
// kernel that fills an `out: list[int]` in place (ordinary Python semantics, exactly what the
// CPython fallback does) hands nothing to JS through the glue. This shim is the honest
// channel: it instantiates the kernel's own `.wasm`, lays list parameters out in linear
// memory in the compiler's OWN list layout, calls the WASM export directly, and reads the
// `out` lists back from memory. Nothing is computed here; the resize is the WASM export.
//
// DECLARED BINDING (plan §7 -- three representations that must agree): the layout below
// mirrors `__list_to_wasm` / `__list_from_wasm` in the generated glue
//     ptr -> [len:i32][cap:i32][elements...]   i64 for list[int], f64 for list[float]
//     ints cross as i64 (BigInt), floats as f64, bools as i32
// `tests/pythscribe/test_image_kernel.py::test_layout_binding_glue_matches_shim` pins the
// glue's marshaller text so a compiler-side layout change goes RED here instead of
// silently corrupting buffers.
//
// There is NO JS twin on this path. The glue re-runs a call on an arbitrary-precision JS
// twin when the WASM path overflows or traps; this shim REFUSES instead (throws), so the
// caller always knows which path executed (the dual-track-masking guard).
//
// Integer boundary (plan §7 watch item, review r1/B1+B2): ints cross as EXACT i64 or not at
// all -- a JS Number must be a safe integer, a BigInt must fit i64, and an i64 list is read
// back exactly (Int32Array when every element fits int32, else Numbers/BigInts). Nothing here
// rounds or wraps silently.
//
// Write-back set (spine 2.7a §1.9): the MODULE is the authority. `instantiate` parses the
// `exports` table of the `pyths.abi` section it already reads into `kernel.rows`; `call` writes
// back W = rows[fn].mutates UNION opts.readBack on every row, and the caller's `readBack` on a table-less
// (v0.2.9) module. On a TABLED module a missing row or a malformed `mutates` THROWS before the invoke.
// HOST ASYMMETRY (by design; TRUST.md): this shim has no admission surface, so a caller `readBack`
// that DROPS a row index is UNIONED here, while the pip runtime REFUSES it (`read-back-mismatch`);
// both give W >= the row.

// THE intrinsics of `call`'s path up to the kernel's own call, captured when the shim loads and called only on their
// captured forms: a constructor or a static as a const, a method or an accessor uncurried (`Function.prototype.call`
// bound to it). A name resolved when the path runs (a global, a static, a prototype method or accessor) is a property
// caller code can replace after the shim loaded, so reaching it from the shim's OWN operations (on objects the shim
// made, or on an argument's internal slots) would run caller code between an argument's own read and its refusal or
// copy (CPython's boundary calls its helpers directly: a builtin rebound after import changes nothing it calls).
// A CALLER VALUE (an argument, its elements and rows, `opts`, `opts.readBack`) is read the other way: through the
// ordinary [[Get]] / iterator protocol, once, in main's order, exactly as main reads it (ECMA-262 [[Get]], GetIterator
// once, IterableToList), whatever its prototype chain holds; so a row's `constructor` reaches what the row's chain
// holds, as on main. The ownership decision (`__pyOwnsBuffer`) reads neither: only internal slots and the registry.
// `tests/pythscribe/n645c_marshal_scan.mjs` lists every operation of each kind and fails on one outside its class.
const __pyUncurry = (f) => Function.prototype.call.bind(f);
const __pyGOPD = Reflect.getOwnPropertyDescriptor;
const __pyOwnKeys = Reflect.ownKeys;
const __pyHasOwn = __pyUncurry(Object.prototype.hasOwnProperty);
const __pyArrIsArray = Array.isArray;
const __pyIsView = ArrayBuffer.isView;
const __pyNumIsInt = Number.isInteger;
const __pyNumIsSafe = Number.isSafeInteger;
const __pyNumber = Number;
const __pyString = String;
const __pyBigInt = BigInt;
const __pyParseInt = parseInt;
const __pyJSONText = JSON.stringify;
const __pyError = Error;
const __pyTypeError = TypeError;
const __pyAB = ArrayBuffer;
const __pyDV = DataView;
const __pyU8 = Uint8Array;
const __pyI32 = Int32Array;
const __pyF32 = Float32Array;
const __pyF64 = Float64Array;
const __pyBI64 = BigInt64Array;
const __pyReExec = __pyUncurry(RegExp.prototype.exec);
const __pySet = Set;
const __pySetHas = __pyUncurry(Set.prototype.has);
const __pySetAdd = __pyUncurry(Set.prototype.add);
const __pySetValues = __pyUncurry(Set.prototype.values);
const __pySetIterNext = __pyUncurry(Object.getPrototypeOf(new Set().values()).next);
const __pyWM = WeakMap;
const __pyWMGet = __pyUncurry(WeakMap.prototype.get);
const __pyWMSet = __pyUncurry(WeakMap.prototype.set);
const __pyWS = WeakSet;
const __pyWSHas = __pyUncurry(WeakSet.prototype.has);
const __pyWSAdd = __pyUncurry(WeakSet.prototype.add);
const __pyGlobalValue = Object.getOwnPropertyDescriptor(WebAssembly.Global.prototype, "value");
const __pyGGet = __pyUncurry(__pyGlobalValue.get);
const __pyGSet = __pyUncurry(__pyGlobalValue.set);
const __pyDVSetI32 = __pyUncurry(DataView.prototype.setInt32);
const __pyBind = __pyUncurry(Function.prototype.bind);
// [[Extensible]] of a genuine buffer (called only on one: no trap runs)
const __pyIsExtensible = Reflect.isExtensible;
// one element appended to a shim-made array: an index store, which reaches no existing property (`push` is a
// prototype method a caller can replace; an index ACCESSOR a caller adds to `Array.prototype` would be reached, as it
// is by every array store of the realm)
const __pyDefine = Reflect.defineProperty;
function __pyPush(a, x) {
  a[a.length] = x;
}
// A Set's values in its order, through the captured iterator (no caller-replaceable `next`)
function __pySetToArray(s) {
  const out = [];
  const it = __pySetValues(s);
  for (;;) {
    const r = __pySetIterNext(it);
    if (r.done) return out;
    __pyPush(out, r.value);
  }
}
// The caller's read-back indices as main collects them (`new Set(caller)`): ECMA-262's Set constructor runs
// AddEntriesFromIterable, GetIterator(caller) ONCE (one [[Get]] of @@iterator, one call, one [[Get]] of `next`), then per
// element one `next` call and one [[Get]] each of `done` and `value`, through the caller's own protocol whatever it is (a
// Proxy's `get` trap, an own iterator getter, a generator). The set made is a private subclass whose `add`, the adder the
// constructor looks up, is the load-time one (no caller-replaceable `Set.prototype.add` is reached).
const __PyReadBackSet = (() => {
  class ReadBackSet extends __pySet {}
  Object.defineProperty(ReadBackSet.prototype, "add", { value: Set.prototype.add });
  Object.freeze(ReadBackSet.prototype);
  Object.freeze(ReadBackSet);
  return ReadBackSet;
})();

export const LAYOUT_VERSION = "pyths-0.2.4-list-v1";
export const HEADER_BYTES = 8;
export const ELEM_BYTES = { "list[int]": 8, "list[float]": 8, "list[bool]": 4 };
export const SCALAR_PARAMS = new Set(["int", "float", "bool", "str"]);
// E1: a `list[int|float|bool]` RETURN is a pointer to the compiler's list record (the param layout:
// `[len:i32][cap:i32][elements]`), read EXACTLY by `readListReturn` before the arena reset. The compiler's
// `@wasm` admission does not lower a list return yet, so no artifact carries one today. The admitted set
// (`SCALAR_RETURNS`, the name kept from M0) includes them.
export const LIST_RETURNS = new Set(["list[int]", "list[float]", "list[bool]"]);
export const SCALAR_RETURNS = new Set(["int", "float", "bool", "None", "str", "str | None", ...LIST_RETURNS]);
// A.4 (spec 22-10-26-lib-a4-string-subset, R-A4-13): the str layout label (the in-kernel view header + the
// `[u32 len][UTF-8 bytes]` scalar record, D-A3), mirrors `abi.rs::STR_LAYOUT_VERSION` and
// `pythscribe/runtime/abi.py::STR_LAYOUT_VERSION`; REQUIRED in a module whose `exports` rows take or
// return a `str` (`checkStrLayout`), absent from every other module.
export const STR_LAYOUT_VERSION = "pyths-0.2.10-str-v1";
const STR_RETURNS = new Set(["str", "str | None"]);

// v0.2.5 callback path (B3): the compiler emits an exported `__err_code` global (only when a body
// uses `raise`/`assert`/`try` -- `needs_errors`) that a raising kernel SETS while returning a
// SENTINEL value. On the js+wasm glue path `bridge.rs::__check_err` reads it after every call and
// THROWS; on THIS shim path there is no glue, so `call()` checks+resets it beside `__ovf` and
// throws too (else a raising kernel returns its sentinel silently -- the silent-wrong-value class).
// `__ERROR_NAMES` mirrors the glue's map (bridge.rs __ERROR_NAMES): codes 1-10 are the fixed builtins;
// codes >= 100 are per-module CUSTOM exception classes (#585): their rows travel IN the module (the
// `pyths.abi` section's `exceptions` field, read by `exceptionsTable` at `instantiate`), so the shim
// throws an Error named as the class, with `.code` and `.pyMro` (CPython's `__mro__` names).
export const ERROR_NAMES = {
  1: "ValueError", 2: "TypeError", 3: "IndexError", 4: "KeyError",
  5: "ZeroDivisionError", 6: "AssertionError", 7: "RuntimeError",
  8: "Exception", 9: "OverflowError", 10: "AttributeError",
};

// #565: the codes a compiler-GENERATED raise sets (each with CPython's class and message); synced verbatim from
// crates/pyths_codegen_wasm/src/generated_raises.js by scripts/sync_settle_call.py.
// <pyths-generated-raises:begin>
// GENERATED -- do not edit by hand. Source: verification/message-table.json `generated_raises`; generator:
// scripts/gen_generated_raises.py. #565: code -> [CPython class, CPython `str(e)` (null: value-dependent)] of
// every raise the WASM compiler GENERATES; a user `raise X` keeps X's class code and its own message.
// An errno entry (`PyErr_SetFromErrno`: `(errno, strerror(errno))`) carries the HOST C library's text,
// decided from `process.platform` when this table is built: glibc's on linux, the Windows / macOS / BSD text
// elsewhere and where the platform is unknown (a browser).
const __PY_STRERROR = {
  34: ["Numerical result out of range", "Result too large"],
};
function __pyErrnoStr(n) {
  const p = typeof process === "object" && process !== null ? process.platform : undefined;
  const t = __PY_STRERROR[n];
  return `(${n}, '${p === "linux" ? t[0] : t[1]}')`;
}
const __PY_GENERATED_RAISES = {
  32: ["ZeroDivisionError", "division by zero"],
  33: ["ZeroDivisionError", "division by zero"],
  34: ["ZeroDivisionError", "division by zero"],
  35: ["IndexError", "list index out of range"],
  36: ["IndexError", "list assignment index out of range"],
  37: ["ValueError", "cannot convert float NaN to integer"],
  38: ["OverflowError", "cannot convert float infinity to integer"],
  39: ["ValueError", "negative shift count"],
  40: ["ZeroDivisionError", "zero to a negative power"],
  41: ["ValueError", "math domain error"],
  42: ["OverflowError", "math range error"],
  43: ["OverflowError", __pyErrnoStr(34)],
  44: ["OverflowError", "complex exponentiation"],
  45: ["ValueError", "range() arg 3 must not be zero"],
  46: ["TypeError", "'float' object cannot be interpreted as an integer"],
  47: ["ValueError", "Integers to negative integer powers are not allowed."],
  48: ["IndexError", "string index out of range"],
  49: ["ValueError", "substring not found"],
  50: ["ValueError", "empty separator"],
  51: ["ValueError", "slice step cannot be zero"],
  52: ["TypeError", "The fill character must be exactly one character long"],
  53: ["TypeError", "object of type 'NoneType' has no len()"],
  60: ["ValueError", null],
  61: ["OverflowError", null],
  62: ["OverflowError", null],
  63: ["IndexError", null],
  64: ["TypeError", null],
  65: ["ValueError", null],
  66: ["TypeError", null],
  67: ["AttributeError", null],
};
// <pyths-generated-raises:end>

// The callback path treats a non-finite SCALAR result (NaN, +/-inf) as an ERROR STATE, never a
// rendered value (S-r2-1): every HOST_MATH import is JS `Math.*`, so `math.sqrt(-1)->NaN`,
// `math.log(0)->-inf`, `math.exp(1000)->inf` and raw `f64.div` `1.0/0.0->inf` where CPython
// raises. A `-> int` result outside +/-2**53 crosses as a BigInt (`fromI64`) -- a LEGITIMATE
// large int, NOT an error -- so `Number.isFinite(1n)` (false) must not misclassify it.
export function isRenderableScalar(r) {
  return typeof r === "bigint" || Number.isFinite(r);
}

// `wasm_url` is root-absolute (`/gradio_api/file=...`); resolve it against Gradio's configured app
// root (`window.gradio_config.root`) so a sub-path mount / proxy prefix works wherever Gradio's own
// file route does. Exported HERE (one copy, under the shim byte-identity gate) so the Gradio load
// hook (`browser.py`) and the callback island share ONE resolver -- never a second inlined copy.
// A relative root (never emitted by Gradio today) or a non-root-absolute URL falls back to the raw
// path, never a hard error.
export function resolveUrl(u) {
  const cfg = typeof window !== "undefined" ? window.gradio_config : null;
  const root = cfg && typeof cfg.root === "string" && cfg.root ? cfg.root : null;
  if (!root || !u.startsWith("/")) return u;
  try { return new URL(u.replace(/^\/+/, ""), root.endsWith("/") ? root : root + "/").href; } catch (e) { return u; }
}

// ---------------------------------------------------------------------------------------------
// v0.2.5 M2c: TYPED-ARRAY marshalling (the browser leg of the numeric `Array[dtype, ndim]` ABI).
//
// A `@wasm` kernel may take fixed-width numeric arrays (`Array[dtype]` / `Array[dtype, 2]`).
// The SAME 16-byte ×8 header + row-major element layout the compiler already emits on the
// js+wasm glue path (`crates/pyths_codegen_wasm/src/bridge.rs::emit_array_helpers`) and on the
// server (`pythscribe/runtime/array_buffer.py`) is used here, so a typed array marshalled by
// this shim in the browser is byte-identical to one the server/glue crosses:
//
//     ptr -> [dtype tag:i32 @0][ndim:i32 @4][shape0:i32 @8][shape1:i32 @12][elements @16 ...]
//
//   dtype tag: int32=0 int64=1 float32=2 float64=3 uint8=4  (== array_buffer.DTYPE_TAG /
//              bridge.rs __ARR_DTYPES; the wire codes are single-sourced, DECLARED here to match)
//   ndim=1: `arr` is a flat TypedArray; ndim=2: `arr` is an Array of `nrows` TypedArray rows,
//           all of the compiled-for dtype and equal length `ncols` (rectangular / C-contiguous).
//   element region at ptr+16 is 8-aligned (the ×8 header + an 8-aligned base), MANDATORY:
//   a JS Float64Array/BigInt64Array view over WASM memory THROWS on a non-width-aligned offset.
//
// int64 crosses as BigInt64Array (its elements are BigInt), the four others as their Number
// TypedArray. This is "buffer, not elements": one bulk `.set()` per row each way, never per-item.
//
// TOTAL runtime check (requirements B1): the JS buffer MUST be a TypedArray whose constructor
// and BYTES_PER_ELEMENT match the compiled-for dtype (and, for 2-D, a rectangular Array of such
// rows). A mismatch is REFUSED (throws) — this shim has NO JS twin (its docstring above), so it
// refuses loudly rather than silently reading at the wrong width/stride. `ARRAY_LAYOUT_VERSION`
// is the array header's own version (the list header keeps `LAYOUT_VERSION`), bumped when the
// array layout changes; it must equal `array_buffer.ARRAY_LAYOUT_VERSION`.
export const ARRAY_LAYOUT_VERSION = "pyths-0.2.5-array-v2";
export const ARRAY_HEADER_BYTES = 16;
export const ARRAY_ELEM_OFFSET = 16;
export const ARR_DTYPES = {
  int32:   { ctor: Int32Array,    esize: 4, tag: 0 },
  int64:   { ctor: BigInt64Array, esize: 8, tag: 1 },
  float32: { ctor: Float32Array,  esize: 4, tag: 2 },
  float64: { ctor: Float64Array,  esize: 8, tag: 3 },
  uint8:   { ctor: Uint8Array,    esize: 1, tag: 4 },
};
// The same table, frozen and private (the exported one is the caller's to mutate), with each class's load-time name and
// prototype, and whether that prototype's load-time `constructor` / `BYTES_PER_ELEMENT` are the class's own (the 2-D
// row class check's fast arm)
const __PY_DT = (() => {
  const t = Object.create(null);
  for (const k of Object.keys(ARR_DTYPES)) {
    const v = ARR_DTYPES[k], p = v.ctor.prototype;
    t[k] = Object.freeze({ ctor: v.ctor, esize: v.esize, tag: v.tag, name: v.ctor.name });
  }
  return Object.freeze(t);
})();

// `Array[dtype]` / `Array[dtype, 1|2]` -> {dtype, ndim}, else null (mirrors
// pythscribe.runtime.array_param_spec and the ffi grammar in pythscribe/ffi/__init__.py).
const _ARRAY_ANN = /^\s*Array\[\s*([A-Za-z0-9_]+)\s*(?:,\s*([0-9]+)\s*)?\]\s*$/;
export function arrayParamSpec(t) {
  const m = __pyReExec(_ARRAY_ANN, t || "");
  if (!m) return null;
  const dtype = m[1];
  if (!__pyHasOwn(__PY_DT, dtype)) return null;
  const ndim = m[2] === undefined ? 1 : __pyParseInt(m[2], 10);
  if (ndim !== 1 && ndim !== 2) return null; // ndim>2 never admitted (refuse, never misread)
  return { dtype, ndim };
}

// W1 r4 (#580; Codex r3 B2, observable ordering): the plain-Array `list[float]` element loop, in MAIN's order. Main's
// `Float64Array.set` reads slot i and converts it (a float box's `valueOf()` runs there) before it reads slot i+1, so
// a conversion's side effect on a later slot is seen by that slot's read. This loop keeps that order exactly: slot i
// is read ONCE, checked, and stored (a plain Number: no user-visible conversion, so nothing to order) before slot
// i+1 is read. The first slot that is not a plain Number hands over to `__pyF64ListSlow` with the value already read
// (never read again), and the slow path converts it before it reads the next slot. The body is unrolled 32 slots per
// step (bound `a.length`, read here; the caller has checked it equals the allocated length and re-checks it after).
// The destination `v` may be a view over linear memory, and reading a slot can run caller code (an accessor element, a
// Proxy trap) that grows that memory: the view is then detached, and a store through it is dropped silently. So each
// slot of a block is also kept in a local of its own until the block ends, and ONE test per block (the block's last
// slot read back: `undefined` once the view is detached, hook-free) stores the block again through a fresh view
// (`__pyF64Redo`); the slots stored before the growth are in memory (a growth keeps every byte). A block left at a
// slot that is not a plain Number stores its earlier slots again the same way (`__pyF64Live`). CPython re-reads
// `ob_item` at each store for the same reason (`listobject.c:list_extend_iter_lock_held`). The elements after the last
// whole block (fewer than 32) read each store back at once.
// Returns `n`, or `~k` for the first slot the host rule refuses.
function __pyF64ListIn(v, a) {
  const n = __pyLen(a);
  let k = 0, x;
  let x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25, x26, x27, x28, x29, x30, x31;
  for (; k + 32 <= n; k += 32) {
    x = a[k]; if (typeof x !== "number") return __pyF64ListSlow(v, a, n, k, x); v[k] = x;
    x0 = x;
    x = a[k + 1]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 1, x0), a, n, k + 1, x); v[k + 1] = x;
    x1 = x;
    x = a[k + 2]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 2, x0, x1), a, n, k + 2, x); v[k + 2] = x;
    x2 = x;
    x = a[k + 3]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 3, x0, x1, x2), a, n, k + 3, x); v[k + 3] = x;
    x3 = x;
    x = a[k + 4]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 4, x0, x1, x2, x3), a, n, k + 4, x); v[k + 4] = x;
    x4 = x;
    x = a[k + 5]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 5, x0, x1, x2, x3, x4), a, n, k + 5, x); v[k + 5] = x;
    x5 = x;
    x = a[k + 6]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 6, x0, x1, x2, x3, x4, x5), a, n, k + 6, x); v[k + 6] = x;
    x6 = x;
    x = a[k + 7]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 7, x0, x1, x2, x3, x4, x5, x6), a, n, k + 7, x); v[k + 7] = x;
    x7 = x;
    x = a[k + 8]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 8, x0, x1, x2, x3, x4, x5, x6, x7), a, n, k + 8, x); v[k + 8] = x;
    x8 = x;
    x = a[k + 9]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 9, x0, x1, x2, x3, x4, x5, x6, x7, x8), a, n, k + 9, x); v[k + 9] = x;
    x9 = x;
    x = a[k + 10]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 10, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9), a, n, k + 10, x); v[k + 10] = x;
    x10 = x;
    x = a[k + 11]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 11, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10), a, n, k + 11, x); v[k + 11] = x;
    x11 = x;
    x = a[k + 12]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 12, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11), a, n, k + 12, x); v[k + 12] = x;
    x12 = x;
    x = a[k + 13]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 13, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12), a, n, k + 13, x); v[k + 13] = x;
    x13 = x;
    x = a[k + 14]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 14, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13), a, n, k + 14, x); v[k + 14] = x;
    x14 = x;
    x = a[k + 15]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 15, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14), a, n, k + 15, x); v[k + 15] = x;
    x15 = x;
    x = a[k + 16]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 16, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15), a, n, k + 16, x); v[k + 16] = x;
    x16 = x;
    x = a[k + 17]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 17, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16), a, n, k + 17, x); v[k + 17] = x;
    x17 = x;
    x = a[k + 18]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 18, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17), a, n, k + 18, x); v[k + 18] = x;
    x18 = x;
    x = a[k + 19]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 19, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18), a, n, k + 19, x); v[k + 19] = x;
    x19 = x;
    x = a[k + 20]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 20, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19), a, n, k + 20, x); v[k + 20] = x;
    x20 = x;
    x = a[k + 21]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 21, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20), a, n, k + 21, x); v[k + 21] = x;
    x21 = x;
    x = a[k + 22]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 22, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21), a, n, k + 22, x); v[k + 22] = x;
    x22 = x;
    x = a[k + 23]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 23, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22), a, n, k + 23, x); v[k + 23] = x;
    x23 = x;
    x = a[k + 24]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 24, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23), a, n, k + 24, x); v[k + 24] = x;
    x24 = x;
    x = a[k + 25]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 25, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24), a, n, k + 25, x); v[k + 25] = x;
    x25 = x;
    x = a[k + 26]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 26, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25), a, n, k + 26, x); v[k + 26] = x;
    x26 = x;
    x = a[k + 27]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 27, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25, x26), a, n, k + 27, x); v[k + 27] = x;
    x27 = x;
    x = a[k + 28]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 28, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25, x26, x27), a, n, k + 28, x); v[k + 28] = x;
    x28 = x;
    x = a[k + 29]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 29, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25, x26, x27, x28), a, n, k + 29, x); v[k + 29] = x;
    x29 = x;
    x = a[k + 30]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 30, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25, x26, x27, x28, x29), a, n, k + 30, x); v[k + 30] = x;
    x30 = x;
    x = a[k + 31]; if (typeof x !== "number") return __pyF64ListSlow(__pyF64Live(v, k, 31, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25, x26, x27, x28, x29, x30), a, n, k + 31, x); v[k + 31] = x;
    x31 = x;
    if (v[k + 31] === undefined) { v = __pyF64Redo(); v[k] = x0; v[k + 1] = x1; v[k + 2] = x2; v[k + 3] = x3; v[k + 4] = x4; v[k + 5] = x5; v[k + 6] = x6; v[k + 7] = x7; v[k + 8] = x8; v[k + 9] = x9; v[k + 10] = x10; v[k + 11] = x11; v[k + 12] = x12; v[k + 13] = x13; v[k + 14] = x14; v[k + 15] = x15; v[k + 16] = x16; v[k + 17] = x17; v[k + 18] = x18; v[k + 19] = x19; v[k + 20] = x20; v[k + 21] = x21; v[k + 22] = x22; v[k + 23] = x23; v[k + 24] = x24; v[k + 25] = x25; v[k + 26] = x26; v[k + 27] = x27; v[k + 28] = x28; v[k + 29] = x29; v[k + 30] = x30; v[k + 31] = x31; }
  }
  for (; k < n; k++) {
    x = a[k];
    if (typeof x !== "number") return __pyF64ListSlow(v, a, n, k, x);
    v[k] = x;
    if (v[k] === undefined) return __pyF64ListSlow(__pyF64Redo(), a, n, k, x);
  }
  return n;
}

// The view of a block left at its slot j: `v` when it is alive, else a fresh one with the block's slots before j
// (`x0`..) stored again (they were stored through the dead view, after the growth).
function __pyF64Live(v, k, j, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12, x13, x14, x15, x16, x17, x18, x19, x20, x21, x22, x23, x24, x25, x26, x27, x28, x29, x30) {
  if (__pyTALength(v) !== 0) return v;
  v = __pyF64Redo();
  switch (j) {
    case 31: v[k + 30] = x30; // falls through
    case 30: v[k + 29] = x29; // falls through
    case 29: v[k + 28] = x28; // falls through
    case 28: v[k + 27] = x27; // falls through
    case 27: v[k + 26] = x26; // falls through
    case 26: v[k + 25] = x25; // falls through
    case 25: v[k + 24] = x24; // falls through
    case 24: v[k + 23] = x23; // falls through
    case 23: v[k + 22] = x22; // falls through
    case 22: v[k + 21] = x21; // falls through
    case 21: v[k + 20] = x20; // falls through
    case 20: v[k + 19] = x19; // falls through
    case 19: v[k + 18] = x18; // falls through
    case 18: v[k + 17] = x17; // falls through
    case 17: v[k + 16] = x16; // falls through
    case 16: v[k + 15] = x15; // falls through
    case 15: v[k + 14] = x14; // falls through
    case 14: v[k + 13] = x13; // falls through
    case 13: v[k + 12] = x12; // falls through
    case 12: v[k + 11] = x11; // falls through
    case 11: v[k + 10] = x10; // falls through
    case 10: v[k + 9] = x9; // falls through
    case 9: v[k + 8] = x8; // falls through
    case 8: v[k + 7] = x7; // falls through
    case 7: v[k + 6] = x6; // falls through
    case 6: v[k + 5] = x5; // falls through
    case 5: v[k + 4] = x4; // falls through
    case 4: v[k + 3] = x3; // falls through
    case 3: v[k + 2] = x2; // falls through
    case 2: v[k + 1] = x1; // falls through
    default: v[k] = x0;
  }
  return v;
}

// The slow path of `__pyF64ListIn`, entered at slot k with `x`, the value the fast path read there (used, never read
// again). Element by element, as main: admit slot k (a Number crosses bit-exactly; the runtime's own float box by its
// [[NumberData]], `__pyF64Box`), THEN read slot k+1. A refused slot stops the walk: no slot past it is read, and the
// refused value is left in `__pyF64Refused` for the caller's message (its kind, named without a hook). Each store is
// read back at once (`undefined` once the view is detached: the read of this slot grew memory): the view is re-derived
// and the value in hand stored again.
function __pyF64ListSlow(v, a, n, k, x) {
  for (;;) {
    if (typeof x === "number") v[k] = x;
    else {
      const f = __pyF64Box(x);
      if (f === undefined) { __pyF64Refused = x; return ~k; }
      v[k] = f;
    }
    if (v[k] === undefined) { v = __pyF64Redo(); continue; }
    if (++k >= n) return n;
    x = a[k];
  }
}
let __pyF64Refused;
// The destination of the walk running now: () -> a FRESH view of the list's element block over the instance's CURRENT
// buffer (or the walk's JS-owned stage, which never dies). Set by `call`'s list turn around the walk, and restored
// after it (a call made by the walk's caller code sets its own and restores this one).
let __pyF64Redo;

// W1 r9 (Codex r8 B1; REVIEW.md "Coverage policy"; docs/known-limitations.md D18): THE admission of a plain-Array
// `list[float]` element that is not a primitive Number, decided and read WITHOUT calling any user hook. A JS object
// carrying conversion hooks has no CPython counterpart in a `list[float]` (a Python list[float] holds floats), so it is
// refused loudly; the boundary never converts it. W1 r10 (Codex r9 B1, plans/RCA_W1.md section 9): the admission is
// TRUSTED, never structural. r9 walked the element's prototype chain (`getPrototypeOf`, own-property and descriptor
// reads), and on a Proxy prototype every step of that walk is a user trap. Now it is exactly ONE test: the runtime
// REGISTERED the object's class (`__pyFloatBoxHas`: W1 r11, a registered class checker's private-brand membership,
// installed by the box's own class at construction: no trap, no property read). No `instanceof`, no prototype walk, no property or descriptor read
// before admission. The admitted box's value is its [[NumberData]] (`thisNumberValue`, captured at load: no trap, no
// property; CPython's `PyFloat_AsDouble` reads a float's stored double, a float subclass's too, without calling
// `__float__`), whatever hooks the box carries (a branded object that is not a Number is refused). Returns the f64,
// or undefined (refused).
// <pyths-float-box-registry:begin>
// THE float-box checker registry (W1 r11, plans/RCA_W1.md section 10; ONE helper, byte-identical at every site: both
// runtime copies' operators.js, the glue bridge.rs emits, the three list_buffer.mjs copies). A float box class declares
// its brand IN the class (`#pyFloatBrand;`, a private field without an initializer: no superclass, no constructor, no
// call; the per-box cost is the brand's install) and registers its checker ONCE per class, at load: `static
// __pyIsBox(o) { return #pyFloatBrand in o; }`. A boundary admits a non-primitive as a float only if a registered
// checker says so (`__pyFloatBoxHas`): `#x in o` runs no trap and reads no property (a Proxy, a Number whose prototype
// is a Proxy, a Number re-prototyped onto a box prototype: all false). A checker is accepted only if its source (read
// by the intrinsic Function.prototype.toString, which runs no trap) is exactly a private-brand test of its own
// parameter, so a registered checker can run no user code (a look-alike, a bound function, a Proxy: ignored). The
// registry is ONE function `reg` (a function argument registers a checker, an object is tested), shared by separately
// bundled modules through one own DATA property of globalThis (read by descriptor: no getter runs), created
// non-writable / non-configurable by the first module to load and accepted only if it is a function with source text
// (never a Proxy or a bound function: tested by toString, no trap); otherwise a module-private registry (other modules'
// boxes then refused loudly). Trust boundary: code that runs BEFORE the first pythscribe module loads is the embedder
// (it can already replace the intrinsics every boundary captures at load).
const __pyFloatBoxRegistry = (() => {
    const key = Symbol.for("pythscribe.float-box-checkers/2");
    const call = Function.prototype.call, own = call.bind(Object.prototype.hasOwnProperty);
    const src = call.bind(Function.prototype.toString), exec = call.bind(RegExp.prototype.exec);
    const shape = /^(?:static\s+)?[\w$]+\s*\(\s*([\w$]+)\s*\)\s*\{\s*return\s*#[\w$]+\s+in\s+([\w$]+)\s*;?\s*\}$/;
    const native = /\{\s*\[native code\]\s*\}$/;
    const make = () => {
        const checks = [];
        return function reg(x) {
            if (typeof x !== "function") {
                for (let i = 0; i < checks.length; i++) if (checks[i](x) === true) return true;
                return false;
            }
            const m = exec(shape, src(x));
            if (m === null || m[1] !== m[2]) return false;
            for (let i = 0; i < checks.length; i++) if (checks[i] === x) return true;
            checks[checks.length] = x;
            return true;
        };
    };
    const d = Object.getOwnPropertyDescriptor(globalThis, key);
    if (d !== undefined) {
        const r = own(d, "value") ? d.value : undefined;
        return typeof r === "function" && exec(native, src(r)) === null ? r : make();
    }
    const reg = make();
    try { Object.defineProperty(globalThis, key, { value: reg }); } catch (e) { /* a non-extensible global */ }
    return reg;
})();
const __pyFloatBoxHas = (o) => typeof o === "object" && o !== null && __pyFloatBoxRegistry(o) === true;
// <pyths-float-box-registry:end>
const __pyNumData = Function.prototype.call.bind(Number.prototype.valueOf);
function __pyF64Box(x) {
  if (!__pyFloatBoxHas(x)) return undefined;
  // W1 r11: a registered checker attests its class's brand, not that the class is a Number subclass; a branded non-Number
  // has no [[NumberData]] (`thisNumberValue` throws: no trap, no property) and is refused
  try { return __pyNumData(x); } catch (e) { return undefined; }
}

// W1 r9: the KIND of a refused value, named without a hook (`typeof`, and the Number-object test), for the refusal
// messages of the list[float] elements and the Array arguments (B2: never `x.constructor.name`, a hookable read).
function __pyKind(x) {
  if (x === null) return "null";
  const t = typeof x;
  if (t !== "object") return t === "undefined" ? "undefined" : "a " + t;
  if (__pyF64Box(x) !== undefined) return "the runtime's float box";
  try { __pyNumData(x); return "a Number object (not the runtime's float box)"; } catch (e) { return "an object"; }
}

// A genuine TypedArray of class `Ctor` (not a Proxy of one: `instanceof` admits a Proxy, whose `set` source walk runs
// its traps). Reading a genuine TypedArray's elements, or `set`ting from it, runs no caller code, so it may be written
// through a view directly.
function __pyGenuine(a, Ctor) {
  return __pyIsView(a) && a instanceof Ctor;
}

// The realm's TypedArray accessors and `set`, captured when the shim loads (code that runs later is caller code). Each
// reads a TypedArray's internal slots: an own `length` / `buffer` / `set` of a caller's TypedArray, a subclass's
// override or a Proxy is never consulted, so none of them runs caller code or receives anything of ours.
const __pyTAProto = Object.getPrototypeOf(Int8Array.prototype);
const __pyTAGetter = (k) => Function.prototype.call.bind(Object.getOwnPropertyDescriptor(__pyTAProto, k).get);
const __pyTALength = __pyTAGetter("length"); // 0 once the buffer is detached
const __pyTABuffer = __pyTAGetter("buffer");
const __pyTATag = __pyTAGetter(Symbol.toStringTag); // the class name, or undefined for anything that is not a TypedArray
const __pyTASet = Function.prototype.call.bind(__pyTAProto.set);
const __PY_TA_CLASSES = { Int8Array, Uint8Array, Uint8ClampedArray, Int16Array, Uint16Array, Int32Array, Uint32Array, Float32Array, Float64Array, BigInt64Array, BigUint64Array };
if (typeof Float16Array === "function") __PY_TA_CLASSES.Float16Array = Float16Array;
const __pyIsTA = (a) => __pyIsView(a) && __pyTATag(a) !== undefined;

const __pyTAByteOffset = __pyTAGetter("byteOffset");
const __pyTAByteLength = __pyTAGetter("byteLength");
// A TypedArray whose buffer is detached (another instance's memory grew, or the buffer was transferred) reads as
// EMPTY: its storage is gone, and CPython has no such argument. The intrinsic `ArrayBuffer.prototype.detached` getter
// (no hook; it throws, without running anything, on a SharedArrayBuffer, which never detaches); where the realm has
// no such getter, nothing is refused.
const __pyDetached = (() => {
  const g = Object.getOwnPropertyDescriptor(ArrayBuffer.prototype, "detached");
  if (!g || typeof g.get !== "function") return () => false;
  const detached = Function.prototype.call.bind(g.get);
  return function __pyDetached(a) {
    try { return detached(__pyTABuffer(a)) === true; } catch (e) { return false; }
  };
})();

// THE aliasing rule of the marshal (owner contract, v0.2.10). A caller's view of THIS instance's linear memory is a
// live export of storage the module's allocator owns: an allocation of the call, the kernel or a call nested in caller
// code may overwrite, move or detach it while the boundary still has to read it. Such an argument (at any depth) is
// refused, by key, before the call allocates anything: `call` reads every argument once, in parameter order, and
// decides each datum AT ITS READ (`__pyAliasOf`); nothing is allocated until the last argument was read (the commit).
// "This memory" is every buffer the memory has had: a growth replaces the buffer, and a view can only be made over a
// buffer somebody obtained from the memory, which only `WebAssembly.Memory.prototype.buffer`'s getter hands out. The
// realm's getter is therefore replaced, once, by one that calls the intrinsic on `this` (a receiver that is not a
// WebAssembly.Memory raises the intrinsic's own TypeError) and records the buffer for that memory, however the memory
// grew (the shim, a direct export call, `Memory.prototype.grow`) and however the getter is reached (`memory.buffer`,
// `Reflect.get`, the prototype's descriptor). The registry is ONE object shared by every pythscribe module of the realm
// through one own DATA property of globalThis (read by descriptor: no getter runs), created non-writable /
// non-configurable by the first module to load. Trust boundary, as the float-box registry: code that ran BEFORE the
// first pythscribe module loaded (it may hold the original getter).
const __pyMemBuffer0 = Function.prototype.call.bind(Object.getOwnPropertyDescriptor(WebAssembly.Memory.prototype, "buffer").get);
const __pyMemReg = (() => {
  const key = Symbol.for("pythscribe.memory-buffers/1");
  const own = Function.prototype.call.bind(Object.prototype.hasOwnProperty);
  const d = Object.getOwnPropertyDescriptor(globalThis, key);
  if (d !== undefined && own(d, "value")) {
    const r = d.value;
    if (r !== null && typeof r === "object" && Object.isFrozen(r) && r.version === 1) return r;
  }
  const byMem = new __pyWM();
  const all = new __pyWS();
  const note = (mem, b) => {
    let s = __pyWMGet(byMem, mem);
    if (s === undefined) { s = new __pyWS(); __pyWMSet(byMem, mem, s); }
    __pyWSAdd(s, b);
    __pyWSAdd(all, b);
    return s;
  };
  const intrinsic = __pyMemBuffer0;
  const pd = Object.getOwnPropertyDescriptor(WebAssembly.Memory.prototype, "buffer");
  let hooked = false;
  if (pd.configurable) {
    const get = Object.getOwnPropertyDescriptor({
      get buffer() {
        const b = intrinsic(this);
        note(this, b);
        return b;
      },
    }, "buffer").get;
    try {
      Object.defineProperty(WebAssembly.Memory.prototype, "buffer", { get, set: undefined, enumerable: pd.enumerable, configurable: true });
      hooked = true;
    } catch (e) { /* a frozen intrinsic: the instance accessor below is the fallback */ }
  }
  const r = Object.freeze({
    version: 1,
    hooked,
    // the memory's current buffer through the intrinsic (no recording frame), recorded
    current: (mem) => { const b = intrinsic(mem); note(mem, b); return b; },
    bufsOf: (mem) => note(mem, intrinsic(mem)),
    all, // the WeakSet itself (the 2-D row loop tests it inline)
  });
  try { Object.defineProperty(globalThis, key, { value: r }); } catch (e) { /* a non-extensible global */ }
  return r;
})();

// The memory's current buffer, read through the intrinsic getter (and recorded)
const __pyMemBuffer = (mem) => __pyMemReg.current(mem);
// Every buffer `mem` has handed out (the registry's set, which only grows), its current one recorded. One entry is
// cached: for the same memory and the same current buffer the set is the one returned before (that buffer is in it),
// so a call does not record again what the last call recorded; a buffer handed out since was recorded by the getter
// that handed it out. The cache holds the last memory used.
let __pyLastMem = null, __pyLastBuf = null, __pyLastBufs = null;
function __pyInstBufs(mem) {
  const b = __pyMemBuffer0(mem);
  if (mem === __pyLastMem && b === __pyLastBuf) return __pyLastBufs;
  const s = __pyMemReg.bufsOf(mem);
  __pyLastMem = mem; __pyLastBuf = b; __pyLastBufs = s;
  return s;
}
// Where the realm's getter could not be replaced (a frozen intrinsic), the memory gets an own accessor doing the same.
function __pyTrackMemory(mem) {
  if (!(mem instanceof WebAssembly.Memory)) return; // a module that exports no memory: nothing can view it
  __pyMemReg.bufsOf(mem);
  if (__pyMemReg.hooked) return;
  const get = Object.getOwnPropertyDescriptor({ get buffer() { return __pyMemReg.current(this); } }, "buffer").get;
  Object.defineProperty(mem, "buffer", { get, configurable: true, enumerable: false });
}
const __pyDVBuffer = Function.prototype.call.bind(Object.getOwnPropertyDescriptor(DataView.prototype, "buffer").get);
// A view's buffer from its internal slot (no hook), or undefined for anything that is not a view
const __pyViewBuffer = (a) => (!__pyIsView(a) ? undefined : __pyTATag(a) !== undefined ? __pyTABuffer(a) : __pyDVBuffer(a));
// Whether `a` views this instance's memory (`live`: its current buffer; `bufs`: every buffer it handed out), from its
// internal slots (no hook): a TypedArray's or a DataView's buffer.
function __pyAliasOf(ex, bufs, a) {
  const b = __pyViewBuffer(a);
  // THE ownership decision, `live` the memory's current buffer read now (and recorded)
  return b !== undefined && __pyOwnsBuffer(ex.memory, bufs, __pyMemBuffer(ex.memory), b);
}
// THE ownership authority: whether the buffer `b` is PROVABLY one of the memory's buffers, current or superseded, from
// state the shim records; it reads no caller-replaceable property, runs no caller code and writes no memory, so it is
// sound while other threads read and write the memory (WebAssembly JS API). Proof is identity, with:
// - `live` (the buffer the call read from the memory) and the registry `bufs`: every buffer this realm's getter handed
//   out for the memory, and every buffer the shim saw as the memory's current one (at `instantiate`, at a call's start
//   and end, at a decision), so every buffer a growth the shim observes supersedes, of any length, zero included;
// - the memory's CURRENT buffer, read from the memory through the intrinsic getter (recorded when it is not `live`):
//   `live` may predate caller code that grew the memory, and a buffer taken through another realm's getter is that
//   realm's intrinsic's.
//   A NON-shared memory's growth detaches the buffer it replaces ("refresh the memory buffer": DetachArrayBuffer), so
//   `live` is current exactly while it is attached (a hook-free 1-byte READ of it, cached per buffer) and the getter is
//   read only once it is not; a SHARED memory's buffers are never detached, so the current one is read every time.
// Everything else is accepted, as on main. Structure never PROVES ownership (a shared memory's buffers are frozen,
// page-sized SharedArrayBuffers, but so is a caller's frozen one and every other shared memory's); it may DISPROVE it:
// "create a fixed length memory buffer" freezes every buffer of a shared memory, so an extensible buffer (`b` is a
// genuine buffer at every call site: [[Extensible]] runs no trap) is none of them, without reading the memory.
// Stated residual (as main; `docs/known-limitations.md` D26): a SharedArrayBuffer of a shared memory that the shim
// never saw as its current buffer, once it is no longer current (a growth made outside the shim; in V8, a growth of any
// shared memory), and a structured clone of one (postMessage / `structuredClone`): JS relates two buffer objects over
// one block by no operation that does not write, so neither can be told from a foreign buffer.
function __pyOwnsBuffer(mem, bufs, live, b) {
  if (b === live) return true;
  if (__pyMemShared(mem)) {
    // every buffer of a shared memory is frozen, the recorded ones included: an extensible one is none of them
    if (__pyIsExtensible(b)) return false;
    if (__pyWSHas(bufs, b)) return true;
    // the current buffer is never shorter than `live` (a memory never shrinks); a frozen ArrayBuffer is no shared one
    let n;
    try { n = __pySABLen(b); } catch (e) { return false; }
    if (live !== __pyLenBuf) { __pyLenBuf = live; __pyLenLive = __pySABLen(live); }
    if (n < __pyLenLive) return false;
  } else {
    if (__pyWSHas(bufs, b)) return true;
    if (live !== __pyProbeBuf) { __pyProbeBuf = live; __pyProbeView = __pyLiveProbe(live); }
    if (__pyProbeView !== null && __pyProbeView[0] !== undefined) return false; // `live` is still the current buffer
  }
  // (`b` is not `live`: while `live` is still current, `b` is not; a new current buffer is recorded, then compared)
  if (__pyMemBuffer0(mem) === live) return false;
  return b === __pyMemBuffer(mem);
}
// the last shared `live` buffer and its length (a SharedArrayBuffer's length never changes)
let __pyLenBuf = null, __pyLenLive = 0;
// the last `live` buffer probed and its 1-byte view (shim-made; read, never written)
let __pyProbeBuf = null, __pyProbeView = null;
// A hook-free test of whether a non-shared `buf` is still attached: a 1-byte view of it, whose integer-indexed READ runs
// no caller code and is undefined once `buf` is detached (a growth, any delta, detaches a non-shared memory's buffer).
// null for an empty buffer (the current buffer is then read from the memory every time).
function __pyLiveProbe(buf) {
  return __pyABLen(buf) > 0 ? new __pyU8(buf, 0, 1) : null; // (a non-shared memory's buffer: an ArrayBuffer)
}
// Whether the memory is shared: its buffer is a SharedArrayBuffer (decided once per memory: a memory never changes kind)
const __pySharedMem = new __pyWM();
// (one entry kept: the memory decided last, the common case of a call's rows)
let __pyKindMem = null, __pyKindShared = false;
function __pyMemShared(mem) {
  if (mem === __pyKindMem) return __pyKindShared;
  let s = __pyWMGet(__pySharedMem, mem);
  if (s === undefined) {
    // (an engine without SharedArrayBuffers has `__pySABLen` null: calling it throws, so its memories are not shared)
    try { __pySABLen(__pyMemBuffer0(mem)); s = true; } catch (e) { s = false; }
    __pyWMSet(__pySharedMem, mem, s);
  }
  __pyKindMem = mem;
  __pyKindShared = s;
  return s;
}
// ONE datum (not read any deeper): the memory itself, one of its buffers, a view of one. `live` and the registry are the
// cheap tests; a datum neither of them claims is compared with the memory's ACTUAL current buffer, read from the memory
// itself (`live` may predate caller code that grew it, and a buffer obtained through another realm's getter was never
// recorded: that getter is another realm's intrinsic).
const __pyAliasDatum = (ex, bufs, live, v) => {
  const b = __pyViewBuffer(v);
  if (b !== undefined) return __pyOwnsBuffer(ex.memory, bufs, live, b);
  if (v === ex.memory) return true;
  if (__pyIsArray(v)) return false; // (an array is no buffer; the deep walk reads its elements)
  try { __pyBufLength(v); } catch (e) { return false; } // not a genuine buffer (a Proxy of one included): none of the memory's
  return __pyOwnsBuffer(ex.memory, bufs, live, v);
};
// THE deep decision, ITERATIVE (an explicit stack: a nesting depth never changes what a call raises), without running
// caller code: a view by its slots; an array (`Array.isArray`, which sees through a Proxy and runs no trap) through
// `Reflect.getOwnPropertyDescriptor` only (an own data property's value; an accessor is not called; a hole is not
// read), cycles once. Stated: a Proxy's own `getOwnPropertyDescriptor` trap, where it defines one, runs here (no
// standard JS test tells a Proxy apart without a trap); its `get` trap never does. Returns the path of the first
// aliasing datum, in element order, or null. `rows`: the root is a 2-D argument (its children are named `row r`).
const __pyIsArray = (v) => { try { return __pyArrIsArray(v); } catch (e) { return false; } }; // a revoked Proxy throws
function __pyOwnValue(a, k) {
  try {
    const d = __pyGOPD(a, k);
    return d !== undefined && __pyHasOwn(d, "value") ? d.value : undefined;
  } catch (e) { return undefined; }
}
function __pyDeepAlias(ex, bufs, live, root, where, rows) {
  if (typeof root !== "object" || root === null) return null;
  if (__pyAliasDatum(ex, bufs, live, root)) return where;
  if (!__pyIsArray(root)) return null;
  const seen = new __pySet();
  __pySetAdd(seen, root);
  // frames: [array, keys (null: 0..n-1), next position, end, path, child naming]; `top` frames are live
  const stack = [];
  let top = 0;
  const open = (a, path, asRows) => {
    const len = __pyOwnValue(a, "length");
    const n = typeof len === "number" && len >= 0 ? len : 0;
    // a sparse array of length 2**32 - 1 is read by its own keys, never walked index by index
    let keys = null;
    if (n > 1048576) {
      keys = [];
      const all = __pyOwnKeys(a);
      for (let q = 0; q < all.length; q++) {
        const k = all[q];
        if (typeof k === "string" && __pyString(k >>> 0) === k && (k >>> 0) < n) __pyPush(keys, k);
      }
    }
    __pyDefine(stack, top, { value: { a, keys, k: 0, end: keys === null ? n : keys.length, path, asRows }, writable: true, enumerable: true, configurable: true });
    top++;
  };
  open(root, where, rows === true);
  while (top !== 0) {
    const f = stack[top - 1];
    if (f.k >= f.end) { top--; continue; }
    const idx = f.keys === null ? f.k : __pyNumber(f.keys[f.k]);
    f.k++;
    const x = __pyOwnValue(f.a, idx);
    if (typeof x !== "object" || x === null) continue;
    const p = f.asRows ? `${f.path} row ${idx}` : `${f.path}[${idx}]`;
    if (__pyAliasDatum(ex, bufs, live, x)) return p;
    if (__pySetHas(seen, x) || !__pyIsArray(x)) continue;
    __pySetAdd(seen, x);
    open(x, p, false);
  }
  return null;
}
// a buffer's length from its slot (an ArrayBuffer's, or a SharedArrayBuffer's: the ArrayBuffer getter throws on one)
const __pyABLen = Function.prototype.call.bind(Object.getOwnPropertyDescriptor(ArrayBuffer.prototype, "byteLength").get);
// (a realm that hides the `SharedArrayBuffer` global, a page that is not cross-origin isolated, still makes shared
// memories, whose buffers are SharedArrayBuffers: the getter is then taken from one's prototype)
const __pySABLen = (() => {
  let p = typeof SharedArrayBuffer === "function" ? SharedArrayBuffer.prototype : null;
  if (p === null) { try { p = Object.getPrototypeOf(new WebAssembly.Memory({ initial: 0, maximum: 0, shared: true }).buffer); } catch (e) { p = null; } }
  const d = p === null ? undefined : Object.getOwnPropertyDescriptor(p, "byteLength");
  return d === undefined || typeof d.get !== "function" ? null : Function.prototype.call.bind(d.get);
})();
function __pyBufLength(b) {
  try { return __pyABLen(b); } catch (e) { return __pySABLen(b); }
}
const ALIAS_KEY = "arg-aliases-linear-memory";
// THE refusal of an aliasing argument: loud, keyed, naming the argument (and the row / element).
function __pyAliasRefusal(where) {
  const e = new PythsBoundaryFault(`pythscribe ffi: ${where}: ${ALIAS_KEY}: the argument views the kernel's own linear memory (a live view of storage the call allocates in); refused before anything was allocated`);
  e.finding = ALIAS_KEY;
  e.key = ALIAS_KEY;
  return e;
}
// A genuine TypedArray that crosses whole as a list of type `t` (no element walk: reading it runs no caller code).
function __pyWhole(t, a) {
  if (t === "list[int]") return __pyGenuine(a, __pyI32) || __pyGenuine(a, __pyBI64);
  return t === "list[float]" && (__pyGenuine(a, __pyF64) || __pyGenuine(a, __pyF32));
}
const __PY_ELEM_CTOR = { "list[int]": BigInt64Array, "list[float]": Float64Array, "list[bool]": Int32Array };

// A list's length: a genuine TypedArray's from its internal slot (an own `length` accessor is caller code and could
// misstate it), anything else's by [[Get]] (a plain Array's `length` is its own data property).
function __pyLen(a) {
  return __pyIsTA(a) ? __pyTALength(a) : a.length;
}

// One admitted-dtype TypedArray row check (shared by 1-D and each 2-D row): the exact
// compiled-for constructor + element width. A plain Array, a wrong-dtype TypedArray, or a
// DataView is refused. Matches bridge.rs __arrRowOk / the server check_array_buffer.
// The row's `constructor` and `BYTES_PER_ELEMENT` are the ARGUMENT's: read by [[Get]], in main's order, as main reads
// them (what the row's prototype chain holds answers, an intrinsic prototype's replaced property included).
function arrRowOk(row, d) {
  return __pyIsView(row) && row.constructor === d.ctor && row.BYTES_PER_ELEMENT === d.esize;
}

/** The TOTAL runtime check of an Array argument at its turn (the read phase), and its copy into its block's region.
 * Mirrors bridge.rs::__array_to_wasm. `blk(nrows, ncols)` lays the block out (no allocation) and returns its
 * element destination `(Ctor, len) -> view` (the free heap where the block will be allocated, or JS-owned storage).
 * A 1-D argument was decided for aliasing before the read phase (its slots); each 2-D row is decided at its read. */
function arrayToWasm(ex, bufs, live, arr, dtype, ndim, where, blk, ext) {
  const d = __PY_DT[dtype];
  if (ndim === 1) {
    // W1 r9 (Codex r8 B2): a value that is no buffer at all is CPython's KIND, a TypeError (`first_a_float64(None)`:
    // "'NoneType' object is not subscriptable"), with this pinned message (the boundary cannot know the kernel body's
    // CPython message); a buffer of the wrong dtype/width keeps the boundary-fault refusal
    if (!__pyIsView(arr)) throw new __pyTypeError(`pythscribe ffi: ${where}: Array[${dtype}] expects a ${d.name} buffer; got ${__pyKind(arr)}, which is not a buffer — refused, never read`);
    if (!arrRowOk(arr, d)) {
      throw new PythsBoundaryFault(`pythscribe ffi: ${where}: Array[${dtype}] expects a ${d.name} buffer (dtype/width match); got ${arr.constructor && arr.constructor.name} — refused (never read at the wrong width)`);
    }
    if (__pyTATag(arr) !== d.name) throw new PythsBoundaryFault(`pythscribe ffi: ${where}: Array[${dtype}] expects a ${d.name} buffer (dtype/width match); got a view that is not one — refused (never read at the wrong width)`);
    if (__pyDetached(arr)) throw new PythsBoundaryFault(`pythscribe ffi: ${where}: Array[${dtype}]'s buffer is detached (its storage is gone: a memory growth or a transfer) — refused, never read as empty`);
    const n = __pyTALength(arr);
    if (ext !== null && n > 0) __pyExt(ext, arr, __pyTABuffer(arr), n * d.esize);
    // the last caller hook of `arr` ran above (`arrRowOk`'s reads): copied at its turn
    __pyTASet(blk(n, 0)(d.ctor, n), arr);
    return;
  }
  if (!__pyArrIsArray(arr)) throw new __pyTypeError(`pythscribe ffi: ${where}: Array[${dtype}, 2] expects an array of ${d.name} rows; got ${__pyKind(arr)}, which is not an array — refused, never read`);
  const nrows = arr.length;
  if (nrows === 0) { blk(0, 0); return; }
  // Each row is read ONCE and decided at its read (one slot read and one identity compare: no descriptor read), its
  // class and length checked; the rows are copied after the last row's read (main's order: every row is validated
  // first). A row that views ANOTHER instance's memory is copied at its read (a later row's getter may call that
  // instance, whose allocations overwrite, or whose growth detaches, the bytes it views).
  __pyRows2D(ex, bufs, live, arr, nrows, d, dtype, where, blk, ext);
}

// The 2-D rows, each read ONCE and decided at its read, then copied into the block's region at once (CPython evaluates
// a row once, when it is read: caller code of a later row cannot change what crossed). A TypedArray row's buffer from
// its slot: a buffer of the memory (its ACTUAL current one, read from the memory whenever caller code may have replaced
// it, however the caller obtained it, through any realm's getter; one this realm handed out before a growth, shared or
// not) is THE keyed refusal, at the row's read; a row over any
// other buffer, another instance's memory included, is copied at its read. Its admitted class and
// main's hookable class check; its length (row 0's from its slot, a later row's by two hook-free integer-indexed
// reads). The block is laid out once row 0 gave the width (`blk`: the free heap at its offset, or JS-owned storage);
// the destination view is made again when caller code detached it (a growth). Refusals are cold helpers.
function __pyRows2D(ex, bufs, live, arr, nrows, d, dtype, where, blk, ext) {
  const name = d.name;
  let ncols = 0, n = 0, mk = null, dest = null;
  // the buffers of the last two rows accepted: a buffer the memory never handed out never becomes one of its buffers,
  // so a later row over either is decided by identity alone
  let okBuf = null, okBuf2 = null;
  const mem = ex.memory;
  for (let r = 0; r < nrows; r++) {
    const row = arr[r];
    const tag = __pyTATag(row); // undefined for anything that is not a TypedArray (no hook)
    if (tag === undefined) __pyRowOther(ex, bufs, live, row, dtype, name, where, r);
    const b = __pyTABuffer(row);
    // decided AT THIS READ by THE authority: the row's own getter may have grown the memory and returned a view of its
    // NEW buffer (which `live` predates, and which another realm's getter hands out unrecorded)
    if (b !== okBuf && b !== okBuf2) {
      if (__pyOwnsBuffer(mem, bufs, live, b)) throw __pyAliasRefusal(`${where} row ${r}`);
      okBuf2 = okBuf;
      okBuf = b;
    }
    // main's class check (`arrRowOk`: the row's own `constructor` and `BYTES_PER_ELEMENT`, by [[Get]]), its `isView`
    // already implied by the tag
    if (tag !== name || row.constructor !== d.ctor || row.BYTES_PER_ELEMENT !== d.esize) __pyRowNotTA(dtype, name, where, r);
    if (r === 0) {
      ncols = __pyTALength(row);
      if (ncols === 0) __pyRagged(row, ncols, dtype, where, r); // detached, or 0-wide
      n = nrows * ncols;
      mk = blk(nrows, ncols);
      dest = mk(d.ctor, n);
    } else if (row[ncols] !== undefined || row[ncols - 1] === undefined) __pyRagged(row, ncols, dtype, where, r);
    if (ext !== null) __pyExt(ext, row, b, ncols * d.esize);
    if (dest[0] === undefined) dest = mk(d.ctor, n); // the view died: caller code grew the memory
    if (ncols <= 16) {
      // a narrow row element by element (a genuine TypedArray's integer-indexed reads run no caller code)
      for (let j = 0, o = r * ncols; j < ncols; j++, o++) dest[o] = row[j];
    } else {
      __pyTASet(dest, row, r * ncols);
    }
  }
}
// a row that is not a TypedArray, decided at its read (it may be what an accessor returned, which the refusal scan
// does not read): a view of this memory (a DataView), or an array holding one at any depth, is THE keyed refusal;
// anything else is refused as not a row
function __pyRowOther(ex, bufs, live, row, dtype, name, where, r) {
  const w = __pyDeepAlias(ex, bufs, live, row, `${where} row ${r}`, false);
  if (w !== null) throw __pyAliasRefusal(w);
  __pyRowNotTA(dtype, name, where, r);
}
// a row that is not an admitted TypedArray: refused
function __pyRowNotTA(dtype, name, where, r) {
  throw new PythsBoundaryFault(`pythscribe ffi: ${where}: Array[${dtype}, 2] row ${r} must be a ${name} buffer (dtype/width match) — refused`);
}

// A row's length against the first row's (a row that reads as empty may be one whose buffer is detached: its
// storage is gone, refused as such, never read as an empty row)
function __pyRagged(row, ncols, dtype, where, r) {
  const len = __pyTALength(row);
  if (len === 0 && __pyDetached(row)) throw new PythsBoundaryFault(`pythscribe ffi: ${where}: Array[${dtype}, 2] row ${r}'s buffer is detached (its storage is gone: a memory growth or a transfer) — refused, never read as empty`);
  if (len !== ncols) throw new PythsBoundaryFault(`pythscribe ffi: ${where}: Array[${dtype}, 2] is ragged (row ${r} length ${len} != ${ncols}); only C-contiguous rectangular 2-D arrays cross — refused`);
}
// An Array argument's header, through a view made here and used at once (the commit). Returns `ptr`.
function __pyArrHead(ex, ptr, d, ndim, nrows, ncols) {
  const view = new __pyDV(__pyMemBuffer0(ex.memory));
  __pyDVSetI32(view, ptr, d.tag, true);
  __pyDVSetI32(view, ptr + 4, ndim, true);
  __pyDVSetI32(view, ptr + 8, nrows, true);
  __pyDVSetI32(view, ptr + 12, ncols, true);
  return ptr;
}

/** Self-checking bulk copy OUT: re-parse + validate the header against the compiled-for
 * (tag, ndim, shape) before trusting the element region, then bulk-copy into the caller's
 * TypedArray(s) in place. Mirrors bridge.rs::__array_write_back / array_buffer.read_back +
 * unpack_array_into (a drifted/corrupted header is a genuine corruption -> loud throw).
 * A row re-read here that views this memory is refused by key before it is written: the write-back never writes
 * into linear memory. */
function arrayWriteBack(ex, bufs, arr, ptr, dtype, ndim, where) {
  const d = __PY_DT[dtype];
  const view = new DataView(ex.memory.buffer);
  const tag = view.getInt32(ptr, true);
  const hdrNdim = view.getInt32(ptr + 4, true);
  const nrows = view.getInt32(ptr + 8, true);
  const ncols = view.getInt32(ptr + 12, true);
  if (tag !== d.tag) throw new Error(`pythscribe ffi: ${where}: array write-back dtype tag ${tag} != expected ${d.tag} (${dtype}); a wrong-width read would corrupt values — refused`);
  if (hdrNdim !== ndim) throw new Error(`pythscribe ffi: ${where}: array write-back ndim ${hdrNdim} != expected ${ndim} — refused`);
  // Each write is the intrinsic `set` (`__pyTASet`) on the caller's genuine TypedArray: no method of the caller's object
  // runs, so the view over linear memory is consumed inside the copy and never reaches caller code (an own or
  // inherited `set` would receive it, keep it, and read a detached buffer after the next growth).
  if (ndim === 1) {
    // `arr` passed the marshal's check (a genuine TypedArray of this dtype, not over this memory); its length is its
    // slot (0 once detached)
    const len = __pyTALength(arr);
    if (nrows !== len) throw new Error(`pythscribe ffi: ${where}: array out-parameter length changed (${len} -> ${nrows}); a fixed-capacity buffer cannot reflect a length-changing mutation — refused`);
    __pyTASet(arr, new d.ctor(ex.memory.buffer, ptr + ARRAY_ELEM_OFFSET, nrows));
  } else {
    if (nrows !== arr.length) throw new Error(`pythscribe ffi: ${where}: 2-D array out-parameter row count changed (${arr.length} -> ${nrows}) — refused`);
    for (let r = 0; r < nrows; r++) {
      const row = arr[r]; // read ONCE; its view is created after this read (a getter may grow memory)
      if (__pyAliasOf(ex, bufs, row)) throw __pyAliasRefusal(`${where} row ${r}`);
      if (!__pyIsTA(row) || __pyTATag(row) !== d.name) throw new Error(`pythscribe ffi: ${where}: 2-D array out-parameter row ${r} is not a ${d.name} buffer — refused`);
      const len = __pyTALength(row);
      if (len !== ncols) throw new Error(`pythscribe ffi: ${where}: 2-D array out-parameter row ${r} length changed (${len} -> ${ncols}) — refused`);
      __pyTASet(row, new d.ctor(ex.memory.buffer, ptr + ARRAY_ELEM_OFFSET + r * ncols * d.esize, ncols));
    }
  }
}

const SAFE_MAX = 9007199254740991n;
const SAFE_MIN = -9007199254740991n;

function isNode() {
  return typeof globalThis.process !== "undefined" && globalThis.process.versions != null
    && typeof globalThis.process.versions.node === "string";
}

/** The host functions a kernel may import: EXACTLY the codegen's `math.*` list
 * (crates/pyths_codegen_wasm/src/bridge.rs::math_import_js), name -> implementation. Never
 * `Math[name]`: `math.fabs` is `Math.abs`, and a name lookup would refuse a legal kernel
 * (opus m1.5 r2/NEW-3). The server twin is pythscribe/runtime/_jsmath.py::HOST_MATH;
 * tests/pythscribe/test_runtime.py::test_r5_host_imports_match_codegen pins all three. */
export const HOST_MATH = {
  pow: Math.pow, sqrt: Math.sqrt, sin: Math.sin, cos: Math.cos, tan: Math.tan, asin: Math.asin, acos: Math.acos,
  atan: Math.atan, atan2: Math.atan2, log: Math.log, log2: Math.log2, log10: Math.log10, exp: Math.exp,
  ceil: Math.ceil, floor: Math.floor, fabs: Math.abs,
};

// ---------------------------------------------------------------------------------------------
// v0.2.5 M2.1 (spec 13-09-26 §5.6): the WASM ABI loud-fail contract, tab side. Every module the
// pyths compiler emits carries a `pyths.abi` custom section `{abi, list_layout, array_layout,
// compiler, history}` (single source: crates/pyths_codegen_wasm/src/abi.rs) and the exported
// immutable global `__pyths_abi`. `checkAbi(module)` reads the section via
// `WebAssembly.Module.customSections` and compares the major AND BOTH layout strings -- each
// field independently, none informational -- against this shim's DECLARED MIRRORS
// (`SUPPORTED_ABI_MAJOR` here; `LAYOUT_VERSION` / `ARRAY_LAYOUT_VERSION` above, which K7 pins
// byte-identical to the server runtime). A module built by a compiler with a different layout
// is refused LOUDLY before instantiation (a thrown Error naming the field and both sides), never
// marshalled at the wrong width. The server twin is pythscribe/runtime/abi.py::check_module; the
// Rust<->Python<->JS labels are bound by tests/pythscribe/test_abi_binding.py.
export const ABI_SECTION_NAME = "pyths.abi";
export const SUPPORTED_ABI_MAJOR = 1;

/** #585 round 2: the repeated key of a JSON text (the first one found, in any object at any depth), or null. A
 * scanner over the text, run where `JSON.parse` has accepted it: a string followed by `:` inside an object is a key,
 * decoded by `JSON.parse` of its own token (so `"a"` and `"\u0061"` are the same key). The pip twin is
 * `abi._no_duplicate_keys` (`object_pairs_hook`). */
export function __pyJsonDupKey(text) {
  const stack = []; // one entry per open container: a Set of its keys (object) or null (array)
  const n = text.length;
  let i = 0;
  while (i < n) {
    const c = text[i];
    if (c === '"') {
      let j = i + 1;
      while (j < n && text[j] !== '"') j += text[j] === "\\" ? 2 : 1;
      const tok = text.slice(i, j + 1);
      i = j + 1;
      const keys = stack.length ? stack[stack.length - 1] : null;
      if (keys !== null) {
        let k = i;
        while (k < n && (text[k] === " " || text[k] === "\t" || text[k] === "\n" || text[k] === "\r")) k++;
        if (text[k] === ":") {
          const key = JSON.parse(tok);
          if (keys.has(key)) return key;
          keys.add(key);
        }
      }
      continue;
    }
    if (c === "{") stack.push(new Set());
    else if (c === "[") stack.push(null);
    else if (c === "}" || c === "]") stack.pop();
    i++;
  }
  return null;
}

export function readAbiSection(module) {
  const secs = WebAssembly.Module.customSections(module, ABI_SECTION_NAME);
  if (secs.length !== 1) {
    throw new Error(`pythscribe ffi: WASM ABI check failed: expected exactly one \`${ABI_SECTION_NAME}\` custom section, found ${secs.length} (this .wasm was not emitted by a pyths compiler this runtime can load; rebuild the artifact with \`pyths build --force\`)`);
  }
  let got;
  const text = new TextDecoder().decode(new Uint8Array(secs[0]));
  try { got = JSON.parse(text); }
  catch (e) { throw new Error(`pythscribe ffi: WASM ABI check failed: \`${ABI_SECTION_NAME}\` section is not valid JSON (${e.message})`); }
  // #585 round 2: `JSON.parse` keeps the LAST value of a repeated key, so a validator after it judges an object the
  // parser already rewrote: a repeated key anywhere in the section is refused before any field is read
  const dup = __pyJsonDupKey(text);
  if (dup !== null) throw new Error(`pythscribe ffi: WASM ABI check failed: \`${ABI_SECTION_NAME}\` section repeats the key ${JSON.stringify(dup)} in one object (ambiguous); refused`);
  if (!got || typeof got !== "object") throw new Error(`pythscribe ffi: WASM ABI check failed: \`${ABI_SECTION_NAME}\` section is not a JSON object`);
  for (const f of ["abi", "list_layout", "array_layout"]) {
    if (!(f in got)) throw new Error(`pythscribe ffi: WASM ABI check failed: \`${ABI_SECTION_NAME}\` section lacks the \`${f}\` field`);
  }
  return got;
}

function abiMismatch(field, got, want) {
  const e = new Error(`pythscribe ffi: WASM ABI mismatch on \`${field}\`: module=${JSON.stringify(got)} runtime=${JSON.stringify(want)} -- rebuild the artifact with the matching pyths compiler (a mismatched layout would be read at the wrong width; refused, never silently)`);
  e.name = "AbiMismatchError";
  e.field = field;
  return e;
}

/** Layer 1, tab side: throws unless the module's section agrees on major + both layouts.
 * THREE explicit comparisons (not a deep-equal) so each field has its own absent-comparison
 * mutant and its own patched-module control (validation §G-ABI-1 / §G-ABI-3 (v)(vi)). */
export function checkAbi(module) {
  const got = readAbiSection(module);
  if (got.abi !== SUPPORTED_ABI_MAJOR) throw abiMismatch("abi", got.abi, SUPPORTED_ABI_MAJOR);
  if (got.list_layout !== LAYOUT_VERSION) throw abiMismatch("list_layout", got.list_layout, LAYOUT_VERSION);
  if (got.array_layout !== ARRAY_LAYOUT_VERSION) throw abiMismatch("array_layout", got.array_layout, ARRAY_LAYOUT_VERSION);
  return got;
}

function buildImports(module) {
  const imports = {};
  for (const imp of WebAssembly.Module.imports(module)) {
    if (imp.module === "math" && imp.kind === "function" && Object.prototype.hasOwnProperty.call(HOST_MATH, imp.name)) {
      (imports.math ??= {})[imp.name] = HOST_MATH[imp.name];
      continue;
    }
    throw new Error(`pythscribe ffi: unsupported WASM import ${imp.module}.${imp.name} (${imp.kind})`);
  }
  return imports;
}

/** Instantiate a kernel's `.wasm`. `source`: a URL string (browser: streaming fetch; Node: file
 * path / file URL), an ArrayBuffer/Uint8Array of bytes, or a compiled WebAssembly.Module. */
export async function instantiate(source) {
  let module;
  let how;
  if (source instanceof WebAssembly.Module) {
    module = source;
    how = "module";
  } else if (source instanceof ArrayBuffer || ArrayBuffer.isView(source)) {
    module = await WebAssembly.compile(source);
    how = "bytes";
  } else if (typeof source === "string") {
    if (isNode()) {
      const { readFile } = await import("node:fs/promises");
      const { fileURLToPath } = await import("node:url");
      const p = source.startsWith("file:") ? fileURLToPath(source) : source;
      module = await WebAssembly.compile(await readFile(p));
      how = "node-file";
    } else if (typeof WebAssembly.compileStreaming === "function") {
      module = await WebAssembly.compileStreaming(fetch(source));
      how = "streaming";
    } else {
      module = await WebAssembly.compile(await fetch(source).then((r) => r.arrayBuffer()));
      how = "fetch-bytes";
    }
  } else {
    throw new TypeError("pythscribe ffi: instantiate() wants a URL/path, bytes, or a WebAssembly.Module");
  }
  const abi = checkAbi(module); // M2.1: BEFORE instantiation -- a mismatched module never runs
  const rows = exportsRows(abi); // spine 2.7a: the module's lane truth, from the SAME section
  checkStrLayout(abi, rows); // A.4 R-A4-13: before instantiation, field by field
  const excs = exceptionsTable(abi); // #585: the module's own custom-class rows, from the SAME section
  const instance = await WebAssembly.instantiate(module, buildImports(module));
  __pyTrackMemory(instance.exports.memory);
  if (excs !== null) __pyWMSet(__pyExcTables, instance.exports, excs);
  const exportNames = WebAssembly.Module.exports(module).map((e) => e.name);
  return { module, instance, exports: instance.exports, exportNames, how, abi, rows };
}

/** #585: the module's user exception classes from a parsed `pyths.abi` section's `exceptions` field: a
 * null-prototype object `code -> {name, mro}` (frozen), or null when the module has none (the field ABSENT).
 * Validated as a whole before instantiation, as the pip twin `abi.exceptions_rows` does: present means a non-empty
 * array (`null` refused), codes >= 100 and unique, names unique, `mro[0] === name`. A row is ITSELF (identity by
 * structure, never a name lookup, round 2): its parent is the OTHER row whose whole MRO is `mro.slice(1)`, else the
 * builtin whose CPython `__mro__` is `mro.slice(1)` (`BUILTIN_EXCEPTION_MRO`); a row whose MRO equals a builtin's own
 * is refused (names cannot tell it from that builtin). A violation throws (never decoded). */
const BUILTIN_EXCEPTION_MRO = {
  __proto__: null,
  ValueError: ["ValueError", "Exception", "BaseException", "object"],
  TypeError: ["TypeError", "Exception", "BaseException", "object"],
  IndexError: ["IndexError", "LookupError", "Exception", "BaseException", "object"],
  KeyError: ["KeyError", "LookupError", "Exception", "BaseException", "object"],
  ZeroDivisionError: ["ZeroDivisionError", "ArithmeticError", "Exception", "BaseException", "object"],
  AssertionError: ["AssertionError", "Exception", "BaseException", "object"],
  RuntimeError: ["RuntimeError", "Exception", "BaseException", "object"],
  Exception: ["Exception", "BaseException", "object"],
  OverflowError: ["OverflowError", "ArithmeticError", "Exception", "BaseException", "object"],
  AttributeError: ["AttributeError", "Exception", "BaseException", "object"],
};
// a Python identifier (`str.isidentifier`: XID_Start or `_`, then XID_Continue), as the pip reader requires
const __pyExcIdent = /^[\p{XID_Start}_]\p{XID_Continue}*$/u;
export function exceptionsTable(abi) {
  if (!Object.prototype.hasOwnProperty.call(abi, "exceptions")) return null;
  const bad = (why) => new Error(`pythscribe ffi: \`pyths.abi\` \`exceptions\`: ${why}; refused`);
  const raw = abi.exceptions;
  if (!Array.isArray(raw) || raw.length === 0) throw bad("not a non-empty array");
  const out = Object.create(null);
  const byName = Object.create(null);
  const rowMros = new Set(); // each row's whole MRO, joined (identifiers hold no comma)
  for (let i = 0; i < raw.length; i++) {
    const r = raw[i];
    const keys = r && typeof r === "object" ? Object.keys(r).sort().join(",") : "";
    if (keys !== "code,mro,name" && keys !== "code,live,mro,name") throw bad(`row ${i} is not exactly {code, name, mro[, live]}`);
    // #585 round 5: `live` (only `true`) marks a class the compiler's closed census could not fix from the module text
    if (keys === "code,live,mro,name" && r.live !== true) throw bad(`row ${i}: live ${JSON.stringify(r.live)} is not true`);
    const { code, name, mro } = r;
    if (!Number.isInteger(code) || code < 100 || code in out) throw bad(`row ${i}: code ${code} is not a fresh int >= 100`);
    if (typeof name !== "string" || !__pyExcIdent.test(name) || name in byName) throw bad(`row ${i}: name ${JSON.stringify(name)} is not a fresh identifier`);
    if (!Array.isArray(mro) || mro.length < 2 || mro[0] !== name || !mro.every((n) => typeof n === "string")) {
      throw bad(`row ${i}: mro does not start with its own name`);
    }
    const row = Object.freeze({ name, mro: Object.freeze(mro.slice()), live: r.live === true });
    out[code] = row;
    byName[name] = true;
    rowMros.add(row.mro.join(","));
  }
  const same = (a, b) => a.length === b.length && a.every((x, j) => x === b[j]);
  for (const code in out) {
    const { name, mro } = out[code];
    const own = BUILTIN_EXCEPTION_MRO[name];
    if (own && same(own, mro)) throw bad(`\`${name}\`'s mro ${JSON.stringify(mro)} is a builtin's own (ambiguous identity)`);
    const tail = mro.slice(1);
    if (rowMros.has(tail.join(","))) continue;
    const base = BUILTIN_EXCEPTION_MRO[tail[0]];
    if (!base || !same(base, tail)) throw bad(`\`${name}\`'s mro ${JSON.stringify(mro)} is neither another row's nor a builtin's`);
  }
  return Object.freeze(out);
}
// #585: instance exports (and the per-call settle target) -> the module's `exceptionsTable`, bound at `instantiate`
const __pyExcTables = new __pyWM();

/** A.4 R-A4-13: `str_layout` is REQUIRED iff a row takes or returns a `str`, and must be this shim's
 * label; a module carrying it with no str row is refused too (the pip twin is `abi.check_str_layout`). */
export function checkStrLayout(abi, rows) {
  const stringy = rows ? Object.keys(rows).filter((n) => (rows[n].params || []).includes("str") || STR_RETURNS.has(rows[n].returns)) : [];
  if (stringy.length) {
    if (abi.str_layout !== STR_LAYOUT_VERSION) throw abiMismatch("str_layout", abi.str_layout, STR_LAYOUT_VERSION);
  } else if (Object.prototype.hasOwnProperty.call(abi, "str_layout")) {
    throw abiMismatch("str_layout", abi.str_layout, null);
  }
}

/** Spine 2.7a: the `exports` table of a parsed `pyths.abi` section, keyed by export name (a
 * null-prototype object), or null for a table-less (v0.2.9) module. A non-array table throws. */
export function exportsRows(abi) {
  if (!Object.prototype.hasOwnProperty.call(abi, "exports")) return null;
  if (!Array.isArray(abi.exports)) throw new Error("pythscribe ffi: `pyths.abi` `exports` is not an array; refused");
  const rows = Object.create(null);
  for (const r of abi.exports) {
    if (!r || typeof r !== "object" || typeof r.name !== "string") throw new Error("pythscribe ffi: `pyths.abi` `exports` carries a row without a name; refused");
    if (r.name in rows) throw new Error(`pythscribe ffi: \`pyths.abi\` \`exports\` carries two rows for ${r.name}; refused`);
    rows[r.name] = r;
  }
  return rows;
}

// <shimWriteBack:begin>
/** Spine 2.7a §1.9: THE write-back set of one shim call, and the row's `frozen` column (#493b Mb1a, TO-B6:
 * a constant `false`; a row or caller claiming otherwise is refused). Tabled module: W = rows[fn].mutates
 * UNION opts.readBack on every row; a missing row / malformed `mutates` / a `frozen` that is not `false` /
 * an `opts.frozen` that disagrees with the row throws. Table-less: opts.readBack. */
export function effectiveReadBack(kernel, fn, paramTypes, opts) {
  // the caller's indices: read once (`opts.readBack`), iterated once through its own protocol, as main (`new Set(caller)`
  // table-less, `[...m, ...caller]` tabled); an absent one is no indices (main iterated a fresh `[]`)
  const caller = opts.readBack;
  if (kernel.rows === undefined) throw new __pyError(`pythscribe ffi: ${fn}: kernel has no \`rows\` (instantiate it through this shim)`);
  if (kernel.rows === null) return { readBack: caller == null ? new __PyReadBackSet() : new __PyReadBackSet(caller), frozen: opts.frozen };
  const out = new __PyReadBackSet();
  const row = kernel.rows[fn];
  if (!row) throw new __pyError(`pythscribe ffi: ${fn}: the module's \`exports\` table has no row for this export; refused (a tabled module never falls back to the caller's readBack)`);
  const m = row.mutates;
  let bad = !__pyArrIsArray(m);
  if (!bad) {
    for (let k = 0; k < m.length; k++) {
      const x = m[k];
      if (!__pyNumIsInt(x) || x < 0 || x >= paramTypes.length || (k > 0 && x <= m[k - 1])) { bad = true; break; }
    }
  }
  if (bad) throw new __pyError(`pythscribe ffi: ${fn}: the module's \`exports\` row has a malformed \`mutates\` (${__pyJSONText(m)}); refused`);
  if (row.frozen !== false) throw new __pyError(`pythscribe ffi: ${fn}: the module's \`exports\` row has \`frozen\` = ${__pyJSONText(row.frozen)}; only \`false\` exists in this version; refused`);
  if (opts.frozen !== undefined && opts.frozen !== row.frozen) {
    throw new __pyError(`pythscribe ffi: ${fn}: frozen-bit-mismatch: opts.frozen=${opts.frozen} but the module's exports row says ${row.frozen}; refused`);
  }
  for (let k = 0; k < m.length; k++) __pySetAdd(out, m[k]);
  // #709: the row's own `mutates` are the set's first `nWrites` entries, the kernel's write set (`readBack` only copies out)
  const nWrites = __pySetToArray(out).length;
  if (caller != null) {
    const c = [...caller];
    for (let i = 0; i < c.length; i++) __pySetAdd(out, c[i]);
  }
  return { readBack: out, frozen: row.frozen, nWrites };
}
// <shimWriteBack:end>

const I64_MAX = 9223372036854775807n;
const I64_MIN = -9223372036854775808n;

// <settleCall:begin>
// THE one settle order for every JS host of a @wasm call (spec 23-09-26 R-A3-7, #521): the npm
// js+wasm glue (bridge.rs include_str!s this file), the three list_buffer.mjs shims (synced verbatim
// by scripts/sync_settle_call.py) and the built Gradio chunk (a minify-free Vite rebuild). Do not
// edit a copy: edit crates/pyths_codegen_wasm/src/settle_call.js and re-run the sync script.
//
// A marshaller signals a boundary fault ONLY by throwing this class (the i64 guards, the non-finite
// pre-check, the array dtype/ragged/ndim checks, the shims' toI64). It IS a RangeError, so the
// declared `throw-range` refusal keeps its class and name.
class PythsBoundaryFault extends RangeError {
  constructor(message) {
    super(message);
    this.name = "RangeError";
  }
}

// #625: the `__ovf` cause-4 outcome (OVF_HEAP_EXHAUSTED: a heap allocation the kernel's 32-bit linear memory
// cannot hold, or a refused memory.grow). CPython's outcome is `MemoryError()` with an empty message, so that is
// its name and message; `.wasmOvf` / `.detail` carry the cause like `__pyOvfError`'s objects. It is a boundary
// fault so that a host-side refusal (nothing has run yet) takes step 0's twin re-run like any other.
class PythsHeapExhausted extends PythsBoundaryFault {
  constructor() {
    super("");
    this.name = "MemoryError";
    this.wasmOvf = 4;
    this.detail = __OVF_CAUSES[4].detail;
  }
}

// W1 (#509/#504, plans/PLAN_W1.md Root A): THE aligned-allocation rule of every JS host that lays a typed
// buffer into linear memory (the glue's list/array marshallers, the shims' list arm and arrayToWasm). Align
// the bump pointer up to 8, then request the size rounded up to 8: `__alloc` returns the old (now aligned)
// bump pointer, so a Float64Array/BigInt64Array view over the element block never lands on a misaligned
// offset (it THROWS there), whatever the module's heap base or the previous allocation left. The caller's
// arena reset (`__heap_ptr = sp`) reclaims the padding with the call. The pip twin is `_Instance._alloc8`.
function __pyAlloc8(ex, size) {
  ex.__heap_ptr.value = (ex.__heap_ptr.value + 7) & ~7;
  return __pyAllocRaw(ex, size, true);
}

// #625: THE checked host-side `__alloc` call of every JS host. A size outside [0, 2**32 - 8] (the module's
// HEAP_LIMIT) never crosses: `ToInt32` would wrap it into a short request; it is `PythsHeapExhausted`, a boundary
// fault (nothing has run, so settleCall's step 0 re-runs the exact twin where there is one) whose name and message
// are CPython's `MemoryError()`. `round8` rounds an admitted size up to a multiple of 8 (HEAP_LIMIT is one, so the
// rounded size stays admitted). A request the module cannot hold traps with `__ovf = 4` (OVF_HEAP_EXHAUSTED); the
// trap is classified by settleCall's step 0, the one reader of the status record. The pointer is returned
// UNSIGNED (`>>> 0`): a view over an allocation above 2 GiB needs the real offset.
function __pyAllocRaw(ex, size, round8) {
  if (!(size >= 0 && size <= 4294967288)) throw new PythsHeapExhausted();
  if (round8) size += (8 - (size % 8)) % 8;
  return ex.__alloc(size) >>> 0;
}

// W1 (#580): THE JS-host float rule of every JS host (the glue's public-entry classifier `__gIsFloat` is this
// function; the shims check every `float` argument and every plain-Array `list[float]` element with it). USER
// DECISION (locked 2026-10-09, the #569 "host values are floats" rule): JS has no int/float distinction, so
// the DECLARED parameter type is all a JS caller can say -- a JS Number of ANY value (integer-valued,
// non-integer, NaN, +-Infinity, -0) IS a Python float there, and so is a float box (`__pyfloat__ === true`).
// A boolean, a BigInt, a string, null/undefined, a Number wrapper or any other object is NOT: it reroutes to
// the exact JS twin, or is refused loudly where there is none. A function declaration (hoisted), so the
// glue's classifier constants defined above this block may reference it.
function __pyHostIsFloat(x) {
  return typeof x === "number" || (x != null && x.__pyfloat__ === true);
}

// #493a channel R (C.19/C.21/E.14): a kernel that will not compute a value CPython returns sets the
// exported `__refuse` i32 global to a reason code, then traps (`unreachable`). THE reason table:
// append-only (an id is never renumbered, reused or renamed), pinned BY VALUE against
// crates/pyths_codegen_wasm/src/abi.rs REFUSAL_REASONS and pythscribe/runtime/status.py
// REFUSAL_REASONS (tests/pythscribe/test_server_err_code_508.py, NC20).
const __REFUSAL_REASONS = { 1: "complex-result", 2: "output-int64-overflow", 3: "output-unrepresentable", 4: "uint64-out-of-range", 5: "na-operation", 6: "int-truediv-inexact", 7: "np-int-zero-div", 8: "np64-wrap", 9: "np-f64-zero-div", 10: "f32-zero-div", 11: "np64-pow-overflow", 12: "np64-shift-wrap", 13: "np-unsafe-store", 14: "agree-refuse" };

// W1 (#596): THE `__ovf` (channel O) cause table of the twinless JS hosts, keyed by the value the kernel set.
// Pinned BY VALUE against crates/pyths_codegen_wasm/src/abi.rs (OVF_LIST_REPEAT, OVF_INT_TRUEDIV) and
// pythscribe/runtime/status.py (tests/pythscribe/test_w1_ovf_596.py). Every host tests `__ovf` by truthiness,
// so a twin-bearing host re-runs the twin on ANY value (unchanged); a twinless host names the cause:
//   1  an i64 overflow: CPython returns the exact int (the JS target has the arbitrary-precision arm)
//   2  a list-repeat count past the kernel's 32-bit heap: CPython's exception type and message text for
//      `[x] * n` it cannot allocate, `MemoryError` with an empty message; `.detail` names the cause
//   3  an Int/Int `/` whose operands are not both exact doubles: CPython returns the rounded quotient
//   4  a heap allocation the kernel cannot hold (its 32-bit bump pointer would pass 2**32 - 8, or memory.grow
//      was refused): CPython's `MemoryError` with an empty message. Set just BEFORE a trap, so step 0 (a host-side
//      allocation while marshalling) and step 2 (the call) read it, never step 3.
// Any other value is an OverflowError naming the code, never another cause's text.
const __OVF_CAUSES = {
  1: { name: "OverflowError", text: "integer result exceeds the i64 range of the WASM fast path; refused, nothing written back (compile with --target js for arbitrary precision)" },
  2: { name: "MemoryError", text: "", detail: "list repeat count out of range for the WASM fast path: the repeated list cannot be held in the kernel's 32-bit heap; refused, nothing written back (compile with --target js to run it on the JS runtime)" },
  3: { name: "OverflowError", text: "int true division `a / b` with an operand that is not an exact double (|x| > 2**53) needs the arbitrary-precision quotient; refused, nothing written back (compile with --target js for the correctly rounded quotient)" },
  4: { name: "MemoryError", text: "", detail: "a heap allocation of the WASM fast path cannot be held in the kernel's 32-bit linear memory (or memory.grow was refused); refused before anything was written, nothing written back (compile with --target js to run it on the JS runtime)" },
};
function __pyOvfError(code) {
  if (code === 4) return new PythsHeapExhausted();
  const c = __OVF_CAUSES[code];
  const o = new Error(c ? c.text : "the @wasm kernel set the overflow flag with an unknown cause code " + code + "; refused, nothing written back");
  o.name = c ? c.name : "OverflowError";
  o.wasmOvf = code;
  if (c && c.detail) o.detail = c.detail;
  return o;
}

// settleCall(ex, marshal, callFn, writeBack, fallback)
//   ex        the instance exports (the status record: __ovf, __err_code, __err_msg, __refuse)
//   marshal   () -> args   (may throw PythsBoundaryFault; nothing has run yet)
//   callFn    (args) -> raw (the wasm export itself)
//   writeBack () -> void    (copies list/array params back into the caller's objects)
//   fallback  () -> value   (the exact JS twin; given ONLY on a host that has one)
// Order: (entry) presence-guarded stale clear -> (0) marshal -> (1) call -> (2) trap (a channel-R
// refusal FIRST: `__refuse` set -> PythscribeRefused, never the twin) ->
// (3) __ovf -> (4) write back, THEN raise a Python-level status. Steps (3)-(4) sit outside every
// try/catch: a Python raise is recognised ONLY from the status record, never by classifying a JS
// exception, so it can never be re-run on the twin over lists already written back.
function settleCall(ex, marshal, callFn, writeBack, fallback) {
  if (ex.__ovf) ex.__ovf.value = 0;
  if (ex.__err_code) ex.__err_code.value = 0;
  if (ex.__err_msg) ex.__err_msg.value = 0;
  if (ex.__refuse) ex.__refuse.value = 0;
  let args;
  // <step0:begin>
  try {
    args = marshal();
  } catch (e0) {
    // #625: the module refused an allocation the marshaller asked for (its trap carries cause 4; the entry clear
    // zeroed `__ovf`, so nothing else sets it here): the same boundary fault as a size refused before the crossing
    let e = e0;
    if (!(e0 instanceof PythsBoundaryFault) && ex.__ovf && ex.__ovf.value === 4) { ex.__ovf.value = 0; e = new PythsHeapExhausted(); }
    if (e instanceof PythsBoundaryFault && fallback) return fallback(); throw e;
  }
  // <step0:end>
  let raw;
  try {
    raw = callFn(args);
  } catch (e) {
    if (e instanceof WebAssembly.RuntimeError) {
      if (ex.__refuse && ex.__refuse.value) {
        // channel R: read the reason, clear __refuse / __err_code / __ovf (S9: a stale flag must never
        // misclassify the next call), throw the loud refusal. NEVER the twin.
        const code = ex.__refuse.value;
        ex.__refuse.value = 0;
        if (ex.__err_code) ex.__err_code.value = 0;
        if (ex.__ovf) ex.__ovf.value = 0;
        const reason = __REFUSAL_REASONS[code] || "unknown-reason-" + code;
        const rf = new Error("the @wasm kernel refused to compute this value (" + reason + ", refusal code " + code + "): CPython returns a value the WASM lowering cannot represent exactly; refused, never rerouted to the JS twin");
        rf.name = "PythscribeRefused";
        rf.refuseCode = code;
        rf.refuseReason = reason;
        throw rf;
      }
      // #625: an allocation the kernel cannot hold (cause 4, set just before its trap): cleared like every other
      // status (a stale flag never misclassifies the next call), then CPython's MemoryError where there is no twin
      const heapExhausted = ex.__ovf && ex.__ovf.value === 4;
      if (heapExhausted) ex.__ovf.value = 0;
      if (fallback) return fallback();
      if (heapExhausted) throw new PythsHeapExhausted();
      const r = new Error("the @wasm kernel trapped (" + e.message + "); refused, nothing written back (no JS re-run on this path)");
      r.name = "WasmTrap";
      r.cause = e;
      throw r;
    }
    throw e;
  }
  if (ex.__ovf && ex.__ovf.value) {
    const ovf = ex.__ovf.value;
    ex.__ovf.value = 0;
    if (fallback) return fallback();
    throw __pyOvfError(ovf);
  }
  const status = ex.__err_code ? ex.__err_code.value : 0;
  writeBack();
  if (status !== 0) __check_err(ex);
  return raw;
}
// <settleCall:end>

// <pyths-str-codec:begin>
// A.4 (spec 22-10-26-lib-a4-string-subset, R-A4-10..R-A4-12): THE one JS str codec of every WASM host:
// the npm js+wasm glue and its edge loaders (bridge.rs include_str!s this file into a module with a str
// in an export signature), the three list_buffer.mjs shims (synced verbatim by
// scripts/sync_settle_call.py) and the built Gradio chunk (the same block). Do not edit a copy: edit
// crates/pyths_codegen_wasm/src/str_codec.js and re-run the sync script.
// STRICT both ways (D-A3: a str crosses as `[u32 len][UTF-8 bytes]`, `0` = None): a lone surrogate is a
// boundary fault naming the argument (a bare TextEncoder would substitute U+FFFD); a return record that
// is not valid UTF-8 is a WasmInternalError (a fatal decoder, never U+FFFD); a leading U+FEFF is KEPT
// (ignoreBOM: true -- a default TextDecoder strips one).
const __pyStrEncoder = new TextEncoder();
const __pyStrDecoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
function __pyStrWellFormed(s) {
  if (typeof s.isWellFormed === "function") return s.isWellFormed();
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c >= 0xd800 && c <= 0xdbff) {
      const d = s.charCodeAt(i + 1);
      if (!(d >= 0xdc00 && d <= 0xdfff)) return false;
      i++;
    } else if (c >= 0xdc00 && c <= 0xdfff) {
      return false;
    }
  }
  return true;
}
function __pyStrInternal(msg) {
  const e = new Error("pythscribe: " + msg);
  e.name = "WasmInternalError";
  return e;
}
function __pyStrToRecord(ex, s, where) {
  if (typeof s !== "string") throw new PythsBoundaryFault("TypeError: " + where + " is not a str");
  if (!__pyStrWellFormed(s)) throw new PythsBoundaryFault("ValueError: " + where + " holds a lone surrogate, which is not encodable as UTF-8; refused at the WASM boundary");
  const bytes = __pyStrEncoder.encode(s);
  const p = ex.__alloc(bytes.length + 4);
  new DataView(ex.memory.buffer).setUint32(p, bytes.length, true);
  new Uint8Array(ex.memory.buffer).set(bytes, p + 4);
  return p;
}
function __pyStrFromRecord(ex, p, optional) {
  if (p === 0) {
    if (optional) return null;
    throw __pyStrInternal("the `str` return record is null (a `str` kernel never returns None)");
  }
  const buf = ex.memory.buffer;
  if (p < 0 || p + 4 > buf.byteLength) throw __pyStrInternal("the str return record " + p + " is outside linear memory");
  const n = new DataView(buf).getUint32(p, true);
  if (p + 4 + n > buf.byteLength) throw __pyStrInternal("the str return record " + p + " (+" + n + " B) is outside linear memory");
  try {
    return __pyStrDecoder.decode(new Uint8Array(buf, p + 4, n));
  } catch (e) {
    throw __pyStrInternal("the kernel returned bytes that are not valid UTF-8; a strict decode never substitutes U+FFFD");
  }
}
// <pyths-str-codec:end>

/** The shim's #508 status decoder, called by settleCall step (4) (AFTER the write-back) when the
 * kernel set `__err_code`: a plain Error named from the pinned code table (codes >= 100: the module's
 * own CLOSED class row, #585, named as the class with its CPython MRO in `.pyMro`; a `live` row or a code the module does not
 * carry -> "Exception" + `.code`), carrying the kernel's
 * pooled `raise X("msg")` literal exactly as the npm glue's `__check_err` does (`Name: msg`), read
 * bounded from linear memory (`__err_msg` -> `[len:i32][utf-8]`; any inconsistency -> no message). */
function __check_err(ex) {
  const code = ex.__err_code.value;
  ex.__err_code.value = 0;
  let msg = null;
  if (ex.__err_msg) {
    const mp = ex.__err_msg.value;
    ex.__err_msg.value = 0;
    const buf = ex.memory ? ex.memory.buffer : null;
    if (buf && mp > 0 && mp + 4 <= buf.byteLength) {
      const n = new DataView(buf).getInt32(mp, true);
      if (n >= 0 && mp + 4 + n <= buf.byteLength) {
        try { msg = __pyStrDecoder.decode(new Uint8Array(buf, mp + 4, n)); } catch (_) {} // (THE codec's decoder: a leading U+FEFF is kept)
      }
    }
  }
  const tbl = __pyWMGet(__pyExcTables, ex);
  const own = tbl !== undefined && code >= 100 ? tbl[code] : undefined;
  // #585 round 6: a `live` row's class is not fixed by the module text, and this host holds no Python class to construct
  // it: no class is claimed (main's own generic diagnostic, the no-row arm below), never a fabricated instance
  const row = own !== undefined && !own.live ? own : undefined;
  // #565: a generated raise's code carries CPython's class and message (the table wins over a pooled literal)
  const gen = row === undefined ? __PY_GENERATED_RAISES[code] : undefined;
  if (gen && gen[1] !== null) msg = gen[1];
  const name = row !== undefined ? row.name : gen ? gen[0] : (ERROR_NAMES[code] || "Exception");
  const head = row === undefined && !gen && code >= 100 ? `${name} (custom exception, code ${code})` : name;
  const e = new Error(msg !== null ? `${head}: ${msg}` : head);
  e.name = name;
  e.code = code;
  if (row !== undefined) e.pyMro = row.mro;
  throw e;
}

/** Exact i64 ingress or a loud refusal -- never a silent round/wrap (review r1/B2):
 * a Number must be a SAFE integer (|v| <= 2**53-1; anything larger has already lost
 * precision before it reached us), a BigInt must lie within signed i64. A range refusal is a
 * `PythsBoundaryFault` (a RangeError): settleCall step (0) re-throws it (no twin on this path). */
function toI64(v, where) {
  if (typeof v === "bigint") {
    if (v > I64_MAX || v < I64_MIN) throw new PythsBoundaryFault(`pythscribe ffi: ${where}: ${v}n is outside the i64 range`);
    return v;
  }
  if (typeof v === "number") {
    if (!__pyNumIsSafe(v)) throw new PythsBoundaryFault(`pythscribe ffi: ${where}: ${v} is not a safe integer (|v| <= 2**53-1); pass a BigInt for larger ints`);
    return __pyBigInt(v);
  }
  // a boolean never reaches here: every caller refuses it as a repr mismatch first
  __pyListRefused = v;
  throw new __pyTypeError(`pythscribe ffi: ${where}: expected an int, got ${typeof v}`);
}

function fromI64(v) {
  return v >= SAFE_MIN && v <= SAFE_MAX ? Number(v) : v;
}

/** Read an i64 list back EXACTLY (review r1/B1): Int32Array when every element fits int32
 * (the image fast path), otherwise a plain Array of Numbers (safe range) / BigInts. */
function readI64List(buffer, byteOffset, n) {
  const words = new Int32Array(buffer, byteOffset, n * 2);
  let fits = true;
  for (let k = 0, j = 0; k < n; k++, j += 2) {
    if (words[j + 1] !== (words[j] >> 31)) { fits = false; break; } // hi word must be lo's sign extension
  }
  if (fits) {
    const out = new Int32Array(n);
    for (let k = 0, j = 0; k < n; k++, j += 2) out[k] = words[j];
    return out;
  }
  const big = new BigInt64Array(buffer, byteOffset, n);
  const out = new Array(n);
  for (let k = 0; k < n; k++) out[k] = fromI64(big[k]);
  return out;
}

/** #521 (R-A3-7): mirror a read-back list INTO the caller's own list, in place, so the caller sees
 * the kernel's mutation exactly as CPython's aliasing shows it -- also when the kernel then raised
 * (settleCall writes back THEN raises). Exact only: a plain Array takes every value (Number/BigInt,
 * a real boolean for list[bool]); a TypedArray is written only when its element type holds the
 * values exactly (the read-back in `outs` stays the authoritative exact result otherwise). */
function writeListInPlace(a, vals, t) {
  const n = vals.length;
  if (Array.isArray(a)) {
    if (t === "list[bool]") for (let k = 0; k < n; k++) a[k] = vals[k] !== 0;
    else for (let k = 0; k < n; k++) a[k] = vals[k];
    return false;
  }
  if (a instanceof BigInt64Array) {
    for (let k = 0; k < n; k++) a[k] = BigInt(vals[k]);
    return true;
  }
  if (a instanceof Float64Array || (a instanceof Int32Array && vals instanceof Int32Array)) {
    a.set(vals);
    return true;
  }
  return false;
}

// G3 C9: the ONE argument-aliasing scan (bridge.rs ALIAS_SCAN_JS, byte-identical).
const __gOverlap = (a, b) => a === b || (ArrayBuffer.isView(a) && ArrayBuffer.isView(b) && a.buffer === b.buffer && a.byteOffset < b.byteOffset + b.byteLength && b.byteOffset < a.byteOffset + a.byteLength);
const __gAliased = (xs) => { for (let i = 0; i < xs.length; i++) for (let j = i + 1; j < xs.length; j++) if (__gOverlap(xs[i], xs[j])) return true; return false; };
// #709: the ONE Array-argument storage-sharing check (bridge.rs ARRAY_SHARE_JS, byte-identical).
const __gMapNew = () => new __pyWM(), __gMapGet = __pyWMGet, __gMapSet = __pyWMSet;
// The host defines `__gMapNew()`, `__gMapGet(m, k)` and `__gMapSet(m, k, v)`; nothing in this text runs at load.
// an argument's extents, flat `[buffer, lo, hi]` per non-empty view (the argument for 1-D, each row for 2-D; consecutive
// rows that touch on one buffer as one extent)
const __gExt = (v, nd) => {
  if (nd === 1) return ArrayBuffer.isView(v) && v.byteLength > 0 ? [v.buffer, v.byteOffset, v.byteOffset + v.byteLength] : [];
  const out = [], rows = Array.isArray(v) ? v : [];
  for (let i = 0, k = 0; i < rows.length; i++) {
    const r = rows[i];
    if (!ArrayBuffer.isView(r)) continue;
    const n = r.byteLength, o = r.byteOffset, b = r.buffer;
    // a view that starts where the last one ends on its buffer extends it (the same bytes: no overlap is lost)
    if (k > 0 && out[k - 1] === o && out[k - 3] === b) out[k - 1] = o + n;
    else if (n > 0) { out[k] = b; out[k + 1] = o; out[k + 2] = o + n; k += 3; }
  }
  return out;
};
// the indices `p[0..n)` sorted by (buffer number `kg`, then `kl`): a merge sort of the ascending runs already in `p` (each
// side's rows usually come in order: one merge), O(n log n) at worst; no method of any object is called
const __gSortIx = (p, n, kg, kl) => {
  const le = (x, y) => kg[x] < kg[y] || (kg[x] === kg[y] && kl[x] <= kl[y]);
  let rs = [0], nr = 1, src = p, dst = [];
  for (let k = 1; k < n; k++) if (!le(p[k - 1], p[k])) rs[nr++] = k;
  rs[nr] = n;
  while (nr > 1) {
    const ns = [];
    let m = 0;
    for (let q = 0; q < nr; q += 2) {
      const s = rs[q], mid = rs[q + 1], end = q + 2 <= nr ? rs[q + 2] : mid;
      ns[m++] = s;
      let i = s, j = mid, k = s;
      while (k < end) {
        if (j >= end || (i < mid && le(src[i], src[j]))) dst[k++] = src[i++];
        else dst[k++] = src[j++];
      }
    }
    ns[m] = n;
    rs = ns;
    nr = m;
    const t = src; src = dst; dst = t;
  }
  return src;
};
const __gArrShare = (a, ea, b, eb) => {
  if (a === b) return true;
  // the side with fewer extents is the one numbered (the test is symmetric)
  if (eb.length < ea.length) { const t = ea; ea = eb; eb = t; }
  const na = ea.length, nb = eb.length;
  if (na === 3 && nb === 3) return ea[0] === eb[0] && ea[1] < eb[2] && eb[1] < ea[2] && ea[1] < ea[2] && eb[1] < eb[2];
  // `a`'s buffers numbered (looked up only when the buffer changes between consecutive views), each with the hull of
  // its views on it; ga[v] is view v's buffer number (-1: an empty view, which shares nothing)
  const m = __gMapNew(), hl = [], hh = [], ga = [];
  let last = null, g, nh = 0;
  for (let i = 0, v = 0; i < na; i += 3, v++) {
    const lo = ea[i + 1], hi = ea[i + 2];
    if (lo >= hi) { ga[v] = -1; continue; }
    if (ea[i] !== last) {
      last = ea[i];
      g = __gMapGet(m, last);
      if (g === undefined) { g = nh++; __gMapSet(m, last, g); hl[g] = lo; hh[g] = hi; }
    }
    ga[v] = g;
    if (lo < hl[g]) hl[g] = lo;
    if (hi > hh[g]) hh[g] = hi;
  }
  // `b`'s views that meet a hull of `a` on their buffer; none: nothing is shared (O(rows), no sort)
  const kg = [], kl = [], kh = [], ks = [], hot = [];
  let n = 0;
  last = null; g = undefined;
  for (let j = 0; j < nb; j += 3) {
    const lo = eb[j + 1], hi = eb[j + 2];
    if (lo >= hi) continue;
    if (eb[j] !== last) { last = eb[j]; g = __gMapGet(m, last); }
    if (g !== undefined && lo < hh[g] && hl[g] < hi) { kg[n] = g; kl[n] = lo; kh[n] = hi; ks[n] = 1; n++; hot[g] = true; }
  }
  if (n === 0) return false;
  for (let i = 0, v = 0; i < na; i += 3, v++) {
    const q = ga[v];
    if (q >= 0 && hot[q] === true) { kg[n] = q; kl[n] = ea[i + 1]; kh[n] = ea[i + 2]; ks[n] = 0; n++; }
  }
  // one sweep in (buffer, lo) order: a view meets an earlier view of the other side on its buffer iff its lo is below
  // that side's largest hi so far
  const p = [];
  for (let k = 0; k < n; k++) p[k] = k;
  const o = __gSortIx(p, n, kg, kl);
  let cg = -1, ma = -1, mb = -1;
  for (let k = 0; k < n; k++) {
    const r = o[k];
    if (kg[r] !== cg) { cg = kg[r]; ma = -1; mb = -1; }
    if (ks[r] === 0) { if (kl[r] < mb) return true; if (kh[r] > ma) ma = kh[r]; }
    else { if (kl[r] < ma) return true; if (kh[r] > mb) mb = kh[r]; }
  }
  return false;
};
const __gShareFault = (f, p, q) => { const e = new PythsBoundaryFault("ValueError: args-share-storage: arguments `" + p + "` and `" + q + "` of " + f + "() share storage and the kernel writes one of them (one object in CPython, two independent copies on the WASM fast path); refused before the call, nothing written"); e.key = e.finding = "args-share-storage"; return e; };
// the shim's extent of one view of `len` bytes over `b`, its offset from its slot (no caller code runs): `buffer, lo, hi`
// onto `ext`, or the last extent extended when the view starts where that one ends on its buffer (as `__gExt`)
const __pyExt = (ext, v, b, len) => {
  const o = __pyTAByteOffset(v), k = ext.length;
  if (k > 0 && ext[k - 1] === o && ext[k - 3] === b) ext[k - 1] = o + len;
  else if (len > 0) { ext[k] = b; ext[k + 1] = o; ext[k + 2] = o + len; }
};

// nanprop r6 (Opus r5 BLOCKER 1): THE argument record. A NaN argument never passes through a JS number ARRAY: V8
// keeps an all-number array in a double backing store and, once the code writing it tiers up, canonicalizes a NaN
// stored there (`fff8000000000000` arrives as `7ff8000000000000`: the sign and the payload are lost; witnessed on
// `new Array(n)` at call 10). The record is an OBJECT with one named field per argument, `{ n, a0, a1, ... }` (the npm
// glue's `__a` record, bridge.rs), whose fields keep the f64 bits, and the export is called with the fields read
// inline (`callRecord`), never spread from an array. `call` takes the caller's arguments as an Array or as such a
// record; `decodeArgs` returns a record (a float wire carries NaN bits), and a frontend calls a glue export on it
// with `callRecord` too.
export function isArgRecord(x) {
  return x !== null && typeof x === "object" && !__pyArrIsArray(x) && !__pyIsView(x) && __pyNumIsInt(x.n) && x.n >= 0;
}

/** `f(r.a0, ..., r.a{n-1})`, every argument read from its record field at the call. Up to 16 arguments the call is
 * spelled out; past 16, `f` is bound one argument at a time (a bound function's arguments are tagged values, so the
 * bits survive) and called with none. */
export function callRecord(f, r) {
  if (!isArgRecord(r)) throw new __pyTypeError("pythscribe ffi: callRecord: expected an argument record { n, a0, a1, ... }");
  switch (r.n) {
    case 0: return f();
    case 1: return f(r.a0);
    case 2: return f(r.a0, r.a1);
    case 3: return f(r.a0, r.a1, r.a2);
    case 4: return f(r.a0, r.a1, r.a2, r.a3);
    case 5: return f(r.a0, r.a1, r.a2, r.a3, r.a4);
    case 6: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5);
    case 7: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6);
    case 8: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7);
    case 9: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8);
    case 10: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8, r.a9);
    case 11: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8, r.a9, r.a10);
    case 12: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8, r.a9, r.a10, r.a11);
    case 13: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8, r.a9, r.a10, r.a11, r.a12);
    case 14: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8, r.a9, r.a10, r.a11, r.a12, r.a13);
    case 15: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8, r.a9, r.a10, r.a11, r.a12, r.a13, r.a14);
    case 16: return f(r.a0, r.a1, r.a2, r.a3, r.a4, r.a5, r.a6, r.a7, r.a8, r.a9, r.a10, r.a11, r.a12, r.a13, r.a14, r.a15);
    default: {
      let g = f;
      for (let i = 0; i < r.n; i++) g = __pyBind(g, undefined, r["a" + i]);
      return g();
    }
  }
}

// The element walks of a plain `list[int]` / `list[bool]`: each element read ONCE (W1 r2: the check and the marshalled
// value see the same value), checked and stored before the next is read. As in `__pyF64ListIn`, a block's values stay
// in locals and ONE test per block stores them again through a fresh view (`mk()`) when the walk's caller code grew
// memory; the elements after the last whole block test the view before each store. Returns `n`, or `~k` for the first
// element of the wrong kind (a boolean in a `list[int]`, a non-boolean in a `list[bool]`); `toI64`'s own refusals
// throw, naming the element (`pre`).
function __pyI64ListIn(v, a, n, mk, pre) {
  let k = 0, x;
  let y0, y1, y2, y3, y4, y5, y6, y7;
  for (; k + 8 <= n; k += 8) {
    x = a[k]; if (typeof x === "boolean") return ~(k); y0 = toI64(x, `${pre}[${k}]`); v[k] = y0;
    x = a[k + 1]; if (typeof x === "boolean") return ~(k + 1); y1 = toI64(x, `${pre}[${k + 1}]`); v[k + 1] = y1;
    x = a[k + 2]; if (typeof x === "boolean") return ~(k + 2); y2 = toI64(x, `${pre}[${k + 2}]`); v[k + 2] = y2;
    x = a[k + 3]; if (typeof x === "boolean") return ~(k + 3); y3 = toI64(x, `${pre}[${k + 3}]`); v[k + 3] = y3;
    x = a[k + 4]; if (typeof x === "boolean") return ~(k + 4); y4 = toI64(x, `${pre}[${k + 4}]`); v[k + 4] = y4;
    x = a[k + 5]; if (typeof x === "boolean") return ~(k + 5); y5 = toI64(x, `${pre}[${k + 5}]`); v[k + 5] = y5;
    x = a[k + 6]; if (typeof x === "boolean") return ~(k + 6); y6 = toI64(x, `${pre}[${k + 6}]`); v[k + 6] = y6;
    x = a[k + 7]; if (typeof x === "boolean") return ~(k + 7); y7 = toI64(x, `${pre}[${k + 7}]`); v[k + 7] = y7;
    if (v[k + 7] === undefined) { v = mk(); v[k] = y0; v[k + 1] = y1; v[k + 2] = y2; v[k + 3] = y3; v[k + 4] = y4; v[k + 5] = y5; v[k + 6] = y6; v[k + 7] = y7; }
  }
  for (; k < n; k++) {
    x = a[k];
    if (typeof x === "boolean") return ~k;
    y0 = toI64(x, `${pre}[${k}]`);
    if (__pyTALength(v) === 0) v = mk();
    v[k] = y0;
  }
  return n;
}
// The value a scalar-list walk refused (read once; kept so the refusal can test it for aliasing without reading the
// list again). `__pyListBad` records it and returns `~k`.
let __pyListRefused;
function __pyListBad(x, k) {
  __pyListRefused = x;
  return ~k;
}
function __pyBoolListIn(v, a, n, mk) {
  let k = 0, x;
  let y0, y1, y2, y3, y4, y5, y6, y7;
  for (; k + 8 <= n; k += 8) {
    x = a[k]; if (typeof x !== "boolean") return __pyListBad(x, k); y0 = x ? 1 : 0; v[k] = y0;
    x = a[k + 1]; if (typeof x !== "boolean") return __pyListBad(x, k + 1); y1 = x ? 1 : 0; v[k + 1] = y1;
    x = a[k + 2]; if (typeof x !== "boolean") return __pyListBad(x, k + 2); y2 = x ? 1 : 0; v[k + 2] = y2;
    x = a[k + 3]; if (typeof x !== "boolean") return __pyListBad(x, k + 3); y3 = x ? 1 : 0; v[k + 3] = y3;
    x = a[k + 4]; if (typeof x !== "boolean") return __pyListBad(x, k + 4); y4 = x ? 1 : 0; v[k + 4] = y4;
    x = a[k + 5]; if (typeof x !== "boolean") return __pyListBad(x, k + 5); y5 = x ? 1 : 0; v[k + 5] = y5;
    x = a[k + 6]; if (typeof x !== "boolean") return __pyListBad(x, k + 6); y6 = x ? 1 : 0; v[k + 6] = y6;
    x = a[k + 7]; if (typeof x !== "boolean") return __pyListBad(x, k + 7); y7 = x ? 1 : 0; v[k + 7] = y7;
    if (v[k + 7] === undefined) { v = mk(); v[k] = y0; v[k + 1] = y1; v[k + 2] = y2; v[k + 3] = y3; v[k + 4] = y4; v[k + 5] = y5; v[k + 6] = y6; v[k + 7] = y7; }
  }
  for (; k < n; k++) {
    x = a[k];
    if (typeof x !== "boolean") return __pyListBad(x, k);
    if (__pyTALength(v) === 0) v = mk();
    v[k] = x ? 1 : 0;
  }
  return n;
}

/** nanprop r7: THE argument record of `call`, read ONCE from the caller's arguments (an Array, or an argument record
 * `{ n, a0, ... }` such as `decodeArgs` returns): `n` and each slot are read exactly once, into a fresh OBJECT record
 * (never a JS number Array, which loses NaN bits; never re-read from the caller). The count is checked against the
 * kernel's arity BEFORE any slot is read (a record claiming n = 1e9 is refused, never walked). */
function snapshotArgs(argsIn, fn, want) {
  const isArr = __pyArrIsArray(argsIn);
  const n = isArr ? argsIn.length
    : argsIn !== null && typeof argsIn === "object" && !__pyIsView(argsIn) ? argsIn.n : undefined;
  if (!isArr && (!__pyNumIsInt(n) || n < 0)) throw new __pyTypeError(`pythscribe ffi: ${fn}: the arguments must be an Array or an argument record { n, a0, a1, ... }`);
  if (n !== want) throw new __pyError(`pythscribe ffi: ${fn} takes ${want} params, got ${n} args`);
  const rec = { n };
  if (isArr) for (let i = 0; i < n; i++) rec[__pyAKey(i)] = argsIn[i];
  else for (let i = 0; i < n; i++) rec[__pyAKey(i)] = argsIn[__pyAKey(i)];
  return rec;
}

// The record field of argument i (`"a" + i`, made once per index)
const __PY_AKEYS = Array.from({ length: 64 }, (_, i) => "a" + i);
const __pyAKey = (i) => (i < 64 ? __PY_AKEYS[i] : "a" + i);
// A repr mismatch of argument i (element k): refused, never coerced
function __pyExactFail(fn, i, what, k) {
  throw new __pyTypeError(`pythscribe ffi: ${fn} param ${i}${k === undefined ? "" : `[${k}]`}: expected exactly ${what} (a repr mismatch is refused, never coerced)`);
}

// THE LAYOUT of `call`'s read phase (`st`: the call state `call` makes). `__alloc` is a bump allocator
// (`crates/pyths_codegen_wasm/src/emit.rs:alloc_function`: it returns the old pointer; memory below the pointer is
// owned) and `__pyAlloc8` aligns it to 8 first. Each block is laid out at its argument's turn, before any of its
// elements is read, at the aligned heap pointer, and RESERVED there: the pointer is moved past its end (no `__alloc`
// call, no growth). The read phase writes the argument's elements into its block (main's single write: no staging
// copy), so every allocator that caller code may reach during the read phase (the module's `__alloc`, an export, this
// shim nested, another copy of it) hands out memory above every block already laid out, whether or not it restores the
// pointer. A refusal of the read phase restores the pointer to `sp`; the commit then takes every block through the
// allocator at its offset. A block that does not fit the memory's current size is read into JS-owned storage instead
// and copied in at the commit (the growth comes after the decision). Offsets are UNSIGNED doubles below 2**32 from the
// read of the pointer to its write: the alignment and the end are computed before the one narrowing (`| 0`, the i32
// global's bit pattern), so an address at or above 2 GiB stays itself.
function __pyLayBlock(st, i, bytes, list, n, d, ndim, nrows, ncols) {
  const ex = st.ex;
  // above everything laid out so far and anything caller code allocated since (a raw allocation it did not release)
  const hp = __pyGGet(ex.__heap_ptr) >>> 0;
  const at = st.layEnd > hp ? st.layEnd : hp;
  const p = at + ((8 - (at % 8)) % 8);
  const size = bytes + ((8 - (bytes % 8)) % 8);
  // #625's heap limit (`__pyAllocRaw`): a block whose end passes 2**32 - 8 is CPython's MemoryError, before anything
  if (!(p + size <= 4294967288)) throw new PythsHeapExhausted();
  st.layEnd = p + size;
  __pyGSet(ex.__heap_ptr, st.layEnd | 0); // the reservation
  const fits = st.layEnd <= __pyBufLength(__pyMemBuffer0(st.mem));
  const b = { i, p, bytes, stage: fits ? null : new __pyAB(bytes), list, n, d, ndim, nrows, ncols };
  __pyPush(st.blocks, b);
  st.ptrs[i] = p;
  return b;
}
// a list block's element view: a fresh view over the CURRENT buffer (caller code in the read phase may grow memory),
// or its JS-owned storage (the elements only; linear memory holds the header then the elements)
function __pyListView(st, b, Ctor, len) {
  return b.stage === null ? new Ctor(__pyMemBuffer0(st.mem), b.p + HEADER_BYTES, len) : new Ctor(b.stage, HEADER_BYTES, len);
}
// A genuine TypedArray `src` (the caller's) into a list's elements, through a view made here and used at once:
// reading `src` runs no caller code.
function __pyListCopy(st, t, src, n, b) {
  if (t === "list[int]" && __pyGenuine(src, __pyI32)) {
    const v = __pyListView(st, b, __pyI32, n * 2); // (lo, hi) pairs, no BigInt
    for (let k = 0, j = 0; k < n; k++, j += 2) { const x = src[k]; v[j] = x; v[j + 1] = x >> 31; } // hi = sign extension
  } else {
    __pyTASet(__pyListView(st, b, __PY_ELEM_CTOR[t], n), src); // same class: exact by construction; Float32Array -> f64: exact
  }
}
// A refused list element that is an object is decided for aliasing first, at its read: a view of this memory at
// any depth inside it is THE keyed refusal.
function __pyElemAlias(st, i, k, x) {
  if (typeof x === "object" && x !== null) {
    const w = __pyDeepAlias(st.ex, st.bufs, __pyMemBuffer0(st.mem), x, `${st.fn} param ${i}[${k}]`, false);
    if (w !== null) throw __pyAliasRefusal(w);
  }
}
// The element walk of a list that does not cross whole: each element read ONCE, checked, stored. `mk()` is the
// destination: a fresh view of the list's elements (the walk's caller code may grow memory, which detaches the view
// it holds).
function __pyWalk(st, i, t, a, n, mk) {
  const fn = st.fn, bufs = st.bufs;
  if (t === "list[int]") {
    let r;
    __pyListRefused = undefined;
    try {
      r = __pyI64ListIn(mk(), a, n, mk, `${fn} param ${i}`);
    } catch (e) {
      const bad = __pyListRefused;
      __pyListRefused = undefined;
      if (bufs !== undefined && e instanceof __pyTypeError) {
        const m = __pyReExec(/\[(\d+)\]: expected an int/, e.message);
        if (m !== null) __pyElemAlias(st, i, __pyNumber(m[1]), bad);
      }
      throw e;
    }
    if (r < 0) __pyExactFail(fn, i, "an int (number|bigint)", ~r);
  } else if (t === "list[float]") {
    // #580 (W1): every element is checked with THE JS-host float rule (r9: hook-free, `__pyF64Box`; the glue's
    // `__gIsFloat`): a Number of any value or a float box crosses bit-exactly; a boolean / string /
    // BigInt / null / any other object is a loud TypeError (no twin on this path), never the
    // `Float64Array.set` coercion (true -> 1, "x" -> NaN, null -> 0) that computed a silent wrong value.
    // W1 r2 (Codex r1 B1/B2): each element is read ONCE (`x`), so the check and the marshalled value are
    // the same value (an accessor element cannot pass the check with one value and cross with another),
    // and the Number fast path (the rule's first disjunct, inline) stores it without a second lookup.
    // W1 r9 (Codex r8 B1): a non-Number element is admitted only as the runtime's own float box, and NO user hook
    // of the element is called, to admit it or to refuse it (`__pyF64Box`; the coverage policy)
    const outer = __pyF64Redo;
    __pyF64Redo = mk;
    let r;
    try {
      r = __pyF64ListIn(mk(), a);
    } finally {
      __pyF64Redo = outer;
    }
    const bad = __pyF64Refused;
    __pyF64Refused = undefined;
    if (r < 0 && bufs !== undefined) __pyElemAlias(st, i, ~r, bad);
    if (__pyLen(a) !== n) throw new __pyTypeError(`pythscribe ffi: ${fn} param ${i}: the list's length changed while it was marshalled (${n} -> ${__pyLen(a)}); refused, never written past its buffer`);
    if (r < 0) throw new __pyTypeError(`pythscribe ffi: ${fn} param ${i}[${~r}]: expected exactly a float (a number or a float box), got ${__pyKind(bad)} (a repr mismatch is refused, never coerced, and none of its hooks is called)`);
  } else {
    __pyListRefused = undefined;
    const r = __pyBoolListIn(mk(), a, n, mk);
    const bad = __pyListRefused;
    __pyListRefused = undefined;
    if (r < 0 && bufs !== undefined) __pyElemAlias(st, i, ~r, bad);
    if (r < 0) __pyExactFail(fn, i, "a bool", ~r);
  }
}
// ONE list's turn: its length, its block laid out, its elements straight into the block's region, before the next
// argument's first hook.
function __pyListTurn(st, i) {
  const fn = st.fn;
  const a = st.args[__pyAKey(i)];
  if (__pyIsTA(a) && __pyDetached(a)) {
    throw new __pyTypeError(`pythscribe ffi: ${fn} param ${i}: the list's buffer is detached (its storage is gone: a memory growth or a transfer); refused, never read as empty`);
  }
  const n0 = __pyLen(a);
  const t = st.paramTypes[i];
  const b = __pyLayBlock(st, i, HEADER_BYTES + n0 * ELEM_BYTES[t], true, n0, null, 0, 0, 0);
  // the length the layout used is authoritative: read again here (the JIT then bounds-checks the element loop
  // against `a.length`, main's speed) and REFUSED if it moved (a hook that resized this list): never written past,
  // never truncated silently
  const n = __pyLen(a);
  if (n !== n0) throw new __pyTypeError(`pythscribe ffi: ${fn} param ${i}: the list's length changed while it was marshalled (${n0} -> ${n}); refused, never written past its buffer`);
  if (__pyWhole(t, a)) {
    // a genuine TypedArray over another buffer: reading it runs no caller code; straight into its region
    __pyListCopy(st, t, a, n, b);
  } else {
    const Ctor = __PY_ELEM_CTOR[t];
    __pyWalk(st, i, t, a, n, () => __pyListView(st, b, Ctor, n));
  }
  // W1 r4 (the sweep's length axis): an element read that resized THIS list (an accessor that appends) is refused
  // on every lane, as the list[float] walk already was: the kernel would see n elements of a longer list
  if (__pyLen(a) !== n) throw new __pyTypeError(`pythscribe ffi: ${fn} param ${i}: the list's length changed while it was marshalled (${n} -> ${__pyLen(a)}); refused, never written past its buffer`);
}
// the read-phase scan of a refused call: everything, hook-free (`__pyDeepAlias`); the first aliasing datum in
// parameter order, or null
function __pyScanAll(st, arraySpecs, nArgs) {
  const live = __pyMemBuffer(st.mem);
  for (let i = 0; i < nArgs; i++) {
    const spec = arraySpecs[i];
    const w = __pyDeepAlias(st.ex, st.bufs, live, st.args[__pyAKey(i)], `${st.fn} param ${i}`, spec !== undefined && spec.ndim === 2);
    if (w !== null) return w;
  }
  return null;
}

// The exports as the blocks synced verbatim with the glue read them (`settleCall`, `__pyAlloc8`, the str codec): every
// exported WebAssembly.Global through the captured `value` accessors and the memory's buffer through the captured getter,
// as OWN accessors of this record, so no caller-replaceable prototype accessor is reached; every other export as it is.
// A frozen exports object (an instance's) gets one record, kept; any other is read again at each call.
const __pyWAGlobal = WebAssembly.Global;
const __pyGlobalProto = WebAssembly.Global.prototype;
// What settleCall reads the status globals through (its entry clears them before the marshal reads anything): the exports
// themselves where the realm's `WebAssembly.Global.prototype.value` is still its load-time accessor (read just now: no
// caller code runs in between), else the record (`stx()`), which carries the exports' #585 exception table
function __pySettleTarget(ex, stx) {
  const d = __pyGOPD(__pyGlobalProto, "value");
  if (d !== undefined && d.get === __pyGlobalValue.get && d.set === __pyGlobalValue.set) return ex;
  const s = stx();
  const t = __pyWMGet(__pyExcTables, ex);
  if (t !== undefined) __pyWMSet(__pyExcTables, s, t);
  return s;
}
const __pyWAMemory = WebAssembly.Memory;
const __pyIsFrozen = Object.isFrozen;
const __pyRecords = new __pyWM();
function __pyGlobalCell(g) {
  return { get value() { return __pyGGet(g); }, set value(v) { __pyGSet(g, v); } };
}
function __pyStatusOf(ex, mem) {
  const frozen = __pyIsFrozen(ex);
  if (frozen) { const r = __pyWMGet(__pyRecords, ex); if (r !== undefined) return r; }
  const s = { memory: mem instanceof __pyWAMemory ? { get buffer() { return __pyMemBuffer0(mem); } } : mem };
  const ks = __pyOwnKeys(ex);
  for (let q = 0; q < ks.length; q++) {
    const k = ks[q];
    if (k === "memory") continue;
    const g = ex[k];
    __pyDefine(s, k, { value: g instanceof __pyWAGlobal ? __pyGlobalCell(g) : g, writable: true, enumerable: true, configurable: true });
  }
  if (frozen) __pyWMSet(__pyRecords, ex, s);
  return s;
}

/** Call `fn` on an instantiated kernel.
 *   paramTypes: the kernel's annotations in order, e.g. ["list[int]","int","int","int","list[int]"]
 *               or, for M2c typed arrays, ["Array[uint8, 2]","int","int","int","Array[uint8, 2]"]
 *   args:       matching JS values -- int: number|bigint, float: number, bool: boolean,
 *               list[int]: Int32Array | BigInt64Array | number[]; list[float]: Float64Array | number[];
 *               Array[dtype]: the dtype's TypedArray (uint8->Uint8Array, int32->Int32Array,
 *               int64->BigInt64Array, float32->Float32Array, float64->Float64Array);
 *               Array[dtype, 2]: an Array of `nrows` such TypedArray rows (rectangular)
 *   opts.readBack: indices of list/array params to read back from memory after the call (the `out`
 *               buffers), UNIONED with the module's `exports` row (spine 2.7a; omitted = the row);
 *               a read-back list is also mirrored into the caller's list in place, and an
 *               array out-param is written back into the SAME TypedArray(s) in place
 *   opts.returnType: "int" | "float" | "bool" | "None" | "str" | "str | None" (default "int"; A.4: a str
 *               return is read STRICTLY from its `[u32 len][bytes]` record, `0` = None)
 *   opts.frozen: the `frozen` column of the module's `exports` row -- a constant `false` since #493b
 *               Mb1a deleted the frozen arm (TO-B6); anything else is refused. Every export's scalars
 *               and list elements must be EXACTLY their repr (A4/E.8): a `bool` param takes a JS
 *               boolean, an `int` param a number|bigint (never a boolean), a `float` param and a
 *               plain-Array `list[float]` element any number or the runtime's own float box (W1 r9:
 *               `__pyF64Box`, no user hook called; #580), a list[bool] element a boolean, a list[int] element
 *               never a boolean -- else a loud TypeError (no twin on this path). The E.16 range
 *               refusal (`toI64`) applies to every export.
 * Returns { value, outs: {index: TypedArray}, heapBytes }. The status is settled by the ONE
 * `settleCall` (R-A3-7): a trap or an i64 overflow is refused with nothing written back; a
 * Python-level raise writes the read-back lists back THEN throws -- never a JS re-run. */
export function call(kernel, fn, paramTypes, argsIn, opts = {}) {
  const ex = kernel.exports;
  const f = ex[fn];
  if (typeof f !== "function") throw new __pyError(`pythscribe ffi: wasm exports no function named ${fn}`);
  // nanprop r7 (Codex r6 B1, on W1 r2's read-once snapshot): THE argument record. Each caller-supplied slot is read
  // exactly ONCE, here (`snapshotArgs`), into an OBJECT record `{ n, a0, a1, ... }` whose fields keep the f64 bits
  // (never a JS number Array: V8 canonicalizes a NaN stored in a double backing store once the code tiers up).
  // Every later use -- the aliasing scan, allocation, the element write, the scalar marshal, the write-back, the
  // in-place mirror, `outs` -- reads ONLY the record (`arg(i)`), so a getter / Proxy slot runs once and cannot hand
  // the allocator one list and the writer or write-back another. The list objects themselves are shared, so a
  // read-back still mirrors into the caller's list in place; each list's length at allocation (`lens`) is the one
  // the element writer must see (a moved length is refused).
  const args = snapshotArgs(argsIn, fn, paramTypes.length);
  const nArgs = args.n;
  const arg = (i) => args[__pyAKey(i)];
  const lanes = effectiveReadBack(kernel, fn, paramTypes, opts);
  // the write-back set in its order (a Set read through the captured iterator)
  const readBack = __pySetToArray(lanes.readBack);
  const listIdx = [];
  // i -> {dtype, ndim} (M2c typed arrays), an own-indexed array (no Map method a caller can replace)
  const arraySpecs = [];
  let nArrays = 0;
  for (let i = 0; i < paramTypes.length; i++) {
    const t = paramTypes[i];
    if (t in ELEM_BYTES) { __pyPush(listIdx, i); continue; }
    const spec = arrayParamSpec(t);
    if (spec) { arraySpecs[i] = spec; nArrays++; continue; }
    if (!__pySetHas(SCALAR_PARAMS, t)) throw new __pyError(`pythscribe ffi: unsupported param type ${t} (param ${i} of ${fn})`);
  }
  for (let q = 0; q < readBack.length; q++) {
    const i = readBack[q];
    if (!(paramTypes[i] in ELEM_BYTES) && arraySpecs[i] === undefined) throw new __pyError(`pythscribe ffi: readBack index ${i} is not a list or array param`);
  }
  // A.4 codex r1 B2: the return kind is checked BEFORE the invoke; an unknown kind is refused, never undefined
  const rt = opts.returnType ?? "int";
  if (!__pySetHas(SCALAR_RETURNS, rt)) {
    const kinds = __pySetToArray(SCALAR_RETURNS);
    let text = "";
    for (let q = 0; q < kinds.length; q++) text += (q === 0 ? "" : ", ") + kinds[q];
    throw new __pyError(`pythscribe ffi: ${fn}: unsupported return type ${rt} (the shim returns ${text}); refused, never decoded as undefined`);
  }
  // #493b Mb1a (TO-B6): the `frozen` column is a constant `false`; anything else is refused, never re-routed
  const frozen = lanes.frozen ?? false;
  if (frozen !== false) {
    throw new __pyError(`pythscribe ffi: ${fn}: the descriptor's frozen bit is ${__pyJSONText(frozen)}; only \`false\` exists in this version; refused`);
  }
  // THE aliasing rule (owner contract, v0.2.10), step 1: every argument itself, in parameter order, from its slots (no
  // caller code), before any other read (the G3 scan below reads `buffer` through a property). Every deeper datum is
  // decided at its read, in the read phase below, before anything is allocated.
  const mem = ex.memory;
  const bufs = mem ? __pyInstBufs(mem) : undefined;
  // the memory's buffer now, through the intrinsic (`__pyInstBufs` recorded it)
  const live0 = bufs !== undefined ? __pyMemBuffer0(mem) : undefined;
  if (bufs !== undefined) {
    for (let i = 0; i < nArgs; i++) {
      const v = arg(i);
      // an array is never the memory, one of its buffers or a view (its elements are decided at their reads)
      if (typeof v === "object" && v !== null && !__pyIsArray(v) && __pyAliasDatum(ex, bufs, live0, v)) throw __pyAliasRefusal(`${fn} param ${i}`);
    }
  }
  // G3 C9: two list params bound to ONE caller object (or overlapping views of one buffer) are one
  // object in CPython; marshalled apart they would diverge silently. Refused loudly (no twin on this
  // path). `__gAliased` is the glue's text verbatim (bridge.rs ALIAS_SCAN_JS).
  if (listIdx.length > 1) {
    const xs = [];
    for (let q = 0; q < listIdx.length; q++) __pyPush(xs, arg(listIdx[q]));
    if (__gAliased(xs)) throw new __pyTypeError(`pythscribe ffi: ${fn}: list arguments alias one object (one object in CPython, two independent buffers on the WASM fast path; refused, never marshalled apart)`);
  }
  // #709: when two Array params meet a write, the read phase records each Array argument's extents where it reads it
  // (slot reads: no caller value is read again), and the pairs are decided before the commit. The write set is the
  // module row's `mutates`, `readBack`'s first `nWrites` entries (a caller's `readBack` copies an argument out, it is no
  // write); table-less: all of `readBack`.
  let ext = null, inW = null;
  const nw = lanes.nWrites ?? readBack.length;
  if (nArrays > 1 && nw > 0) { ext = []; inW = []; for (let q = 0; q < nw; q++) inW[readBack[q]] = true; }
  const exactOr = (ok, i, what, k) => {
    if (!ok) __pyExactFail(fn, i, what, k);
  };
  // the caller's parameter types, read as main reads them (`includes` is the caller array's own [[Get]])
  const hasStr = paramTypes.includes("str");
  if ((listIdx.length || nArrays || hasStr) && (typeof ex.__alloc !== "function" || !ex.__heap_ptr)) {
    throw new __pyError(`pythscribe ffi: ${fn} has list/array/str params but the wasm exports no __alloc/__heap_ptr`);
  }
  const sp = ex.__heap_ptr ? __pyGGet(ex.__heap_ptr) : 0;
  // the status record the synced blocks (`settleCall`, `__pyAlloc8`, the str codec) read the exports through
  // made when a synced block first needs it (an allocator that is not the bump allocator, a str argument, a replaced
  // `WebAssembly.Global.prototype.value` at settleCall's entry)
  let stx0 = null;
  const stx = () => (stx0 === null ? (stx0 = __pyStatusOf(ex, mem)) : stx0);
  // i -> the block's pointer (an own-indexed array)
  const ptrs = [];
  const outs = {};
  // THE call state of the read phase and the commit (`__pyLayBlock`, `__pyListTurn`, ...): the layout's blocks in
  // parameter order and the end of the last one
  const st = { ex, mem, fn, paramTypes, args, bufs, ptrs, blocks: [], layEnd: 0 };
  // (0) marshal: nothing runs until every list/array/scalar crossed (a refusal here is a
  // PythsBoundaryFault that settleCall re-throws: no fallback on this path)
  const marshal = () => {
    // THE READ PHASE: ONE pass in parameter order (CPython evaluates arguments left to right, each completely): an
    // argument's hooks run, it is read, decided and written into its reserved region, before the next argument's
    // first hook. Nothing is allocated (no `__alloc` call, no growth). A refusal of any kind here (a validation
    // refusal, a range refusal, a caller hook's own throw) first scans everything the phase did not read, hook-free:
    // an aliasing datum anywhere is THE keyed refusal, before the original exception. No caller code runs between
    // the refusal and `call`'s arena reset, which releases the reservations (the pointer back at `sp`).
    const callArgs = { n: nArgs };
    const strs = [];
    const blocks = st.blocks;
    st.layEnd = sp >>> 0;
    try {
      // the list and Array parameters, in PARAMETER order
      for (let i = 0; i < paramTypes.length; i++) {
        const spec = arraySpecs[i];
        if (spec) {
          const d = __PY_DT[spec.dtype];
          arrayToWasm(ex, bufs, __pyMemBuffer0(mem), arg(i), spec.dtype, spec.ndim, `${fn} param ${i}`, (nrows, ncols) => {
            const n = spec.ndim === 1 ? nrows : nrows * ncols;
            const b = __pyLayBlock(st, i, ARRAY_HEADER_BYTES + n * d.esize, false, 0, d, spec.ndim, nrows, ncols);
            return (Ctor, len) => (b.stage === null ? new Ctor(__pyMemBuffer0(mem), b.p + ARRAY_ELEM_OFFSET, len) : new Ctor(b.stage, ARRAY_ELEM_OFFSET, len));
          }, ext === null ? null : (ext[i] = []));
        } else if (paramTypes[i] in ELEM_BYTES) __pyListTurn(st, i);
      }
      // the scalars, into THE argument record (nanprop r6: an object, `callRecord`; never a JS number array)
      for (let i = 0; i < nArgs; i++) {
        const t = paramTypes[i];
        if (t in ELEM_BYTES || arraySpecs[i] !== undefined) { callArgs[__pyAKey(i)] = ptrs[i]; continue; }
        const x = arg(i); // THE record field (nanprop r7: read from the record, never from the caller again)
        if (t === "int") {
          exactOr(typeof x !== "boolean", i, "an int (number|bigint)");
          callArgs[__pyAKey(i)] = toI64(x, `${fn} param ${i}`);
        } else if (t === "float") {
          // W1 r3 (Codex r2 B2): a scalar `float` is a JS Number, as on main. A float BOX is refused: `ident(f) is f`
          // holds in CPython, and the shim can only return a fresh Number (the kernel's f64), so accepting the box
          // lost its identity silently. Main refused it with this text; so does head.
          exactOr(typeof x === "number", i, "a float (a number)");
          callArgs[__pyAKey(i)] = x;
        } else if (t === "str") {
          __pyPush(strs, i); // encoded (and allocated) at the commit
        } else {
          exactOr(typeof x === "boolean", i, "a bool");
          callArgs[__pyAKey(i)] = x ? 1 : 0;
        }
      }
    } catch (e) {
      if (bufs !== undefined && !(e instanceof PythsBoundaryFault && e.key === ALIAS_KEY)) {
        const w = __pyScanAll(st, arraySpecs, nArgs);
        if (w !== null) throw __pyAliasRefusal(w);
      }
      throw e;
    }
    // #709: two Array arguments over one storage, one of them in W: refused, keyed, before the commit (nothing allocated)
    if (ext !== null) for (let i = 0; i < arraySpecs.length; i++) for (let j = i + 1; j < arraySpecs.length; j++) {
      if (ext[i] !== undefined && ext[j] !== undefined && (inW[i] || inW[j]) && __gArrShare(arg(i), ext[i], arg(j), ext[j])) throw __gShareFault(fn, `param ${i}`, `param ${j}`);
    }
    // THE COMMIT: no caller code runs from here on. Every block is allocated in the layout's order, each at its
    // reserved offset (the pointer set there; the offset is aligned, so `__pyAllocRaw` is `__pyAlloc8` there: a bump
    // allocator returns it), JS-owned storage copied in, the headers written last; the pointer is then left at the
    // larger of the last block's end and where caller code left it (an allocation caller code made under the read
    // phase stays owned through the call, as on main).
    if (blocks.length !== 0) {
      const hp = __pyGGet(ex.__heap_ptr) >>> 0;
      let moved = false;
      for (let j = 0; j < blocks.length; j++) {
        const b = blocks[j];
        let p;
        if (b.p !== -1) {
          __pyGSet(ex.__heap_ptr, b.p | 0);
          p = __pyAllocRaw(ex, b.bytes, true);
        } else p = __pyAlloc8(stx(), b.bytes);
        if (p !== b.p) {
          // an allocator that is not the bump allocator the layout assumes (a host's own `__alloc`): every region not
          // yet placed is taken out of the free heap first (no caller code runs here), then each block is copied to
          // the offset it was given
          moved = true;
          for (let q = j; q < blocks.length; q++) {
            const c = blocks[q];
            if (c.stage === null) { c.stage = new __pyAB(c.bytes); __pyTASet(new __pyU8(c.stage), new __pyU8(__pyMemBuffer0(mem), c.p, c.bytes)); }
            c.p = -1;
          }
        }
        if (b.list && (p + HEADER_BYTES) % 8 !== 0) throw new __pyError(`pythscribe ffi: list ${b.i} of ${fn} landed at unaligned offset ${p}; the allocator layout changed`);
        if (b.p === -1) {
          ptrs[b.i] = p;
          callArgs[__pyAKey(b.i)] = p;
        }
        if (b.stage !== null) __pyTASet(new __pyU8(__pyMemBuffer0(mem), p, b.bytes), new __pyU8(b.stage, b.list ? HEADER_BYTES : ARRAY_ELEM_OFFSET, b.bytes - (b.list ? HEADER_BYTES : ARRAY_ELEM_OFFSET)), b.list ? HEADER_BYTES : ARRAY_ELEM_OFFSET);
        if (b.list) {
          const dv = new __pyDV(__pyMemBuffer0(mem));
          __pyDVSetI32(dv, p, b.n, true);
          __pyDVSetI32(dv, p + 4, b.n, true);
        } else __pyArrHead(ex, p, b.d, b.ndim, b.nrows, b.ncols);
      }
      // the bump allocator left the pointer at the last block's end, `layEnd`: read back only when caller code left
      // it higher, or a block was placed elsewhere
      if ((hp > st.layEnd || moved) && (__pyGGet(ex.__heap_ptr) >>> 0) < hp) __pyGSet(ex.__heap_ptr, hp | 0);
    }
    // A.4 R-A4-10: the STRICT codec (a lone surrogate is a boundary fault naming the param), a fresh
    // `[u32 len][UTF-8 bytes]` record the export wrapper finishes (D-A3)
    for (let q = 0; q < strs.length; q++) { const i = strs[q]; callArgs[__pyAKey(i)] = __pyStrToRecord(stx(), arg(i), `${fn} param ${i}`); }
    return callArgs;
  };
  // (4) write back: read the out-buffers BEFORE the heap is released, mirroring each read-back
  // list into the caller's list and each array out-param into its TypedArray, in place
  const writeBack = () => {
    // #573: the ONE list-header check, BEFORE any caller list is touched: the header length the
    // module left must still be the length the caller passed. A length-changing escape (an in-place
    // `append` bumps the header and stores PAST the caller's capacity == length buffer, into memory
    // the caller does not own) is REFUSED as `writeback-length-drift` -- never resized, never
    // truncated (the old read of `args[i].length` elements kept the OLD length silently). Twin of
    // the pip `WritebackLengthDrift` and of arrayWriteBack's header re-validation.
    for (let q = 0; q < readBack.length; q++) {
      const i = readBack[q];
      if (arraySpecs[i]) continue;
      const n = __pyLen(arg(i));
      const hdrN = new DataView(ex.memory.buffer).getInt32(ptrs[i], true);
      if (hdrN !== n) {
        const e = new Error(`pythscribe ffi: ${fn}: writeback-length-drift: list param ${i} was passed with ${n} element(s) but the module's list header now says ${hdrN} (a length-changing escape, e.g. an in-place append); refused, nothing written back`);
        e.finding = "writeback-length-drift";
        throw e;
      }
    }
    // Every read-back list is read out of linear memory (a JS-owned copy) BEFORE any caller object is written: a
    // caller's setter cannot change a block not read yet. An Array block is copied straight into the caller's
    // TypedArray(s) at its turn (one copy): none of them views this memory (refused at the marshal, and a row re-read
    // here is refused before it is written).
    for (let q = 0; q < readBack.length; q++) {
      const i = readBack[q];
      const p = ptrs[i];
      if (arraySpecs[i]) continue;
      const n = __pyLen(arg(i));
      const t = paramTypes[i];
      if (t === "list[int]") {
        outs[i] = readI64List(ex.memory.buffer, p + HEADER_BYTES, n);
      } else if (t === "list[float]") {
        outs[i] = new Float64Array(ex.memory.buffer, p + HEADER_BYTES, n).slice();
      } else {
        outs[i] = new Int32Array(ex.memory.buffer, p + HEADER_BYTES, n).slice();
      }
    }
    for (let q = 0; q < readBack.length; q++) {
      const i = readBack[q];
      const spec = arraySpecs[i];
      if (spec) {
        // typed-array out-parameter: self-checking bulk copy back INTO the caller's
        // TypedArray(s) in place (arrayWriteBack validates the header first). `outs[i]`
        // is the caller's own array (mutated), the out-buffer contract.
        arrayWriteBack(ex, bufs, arg(i), ptrs[i], spec.dtype, spec.ndim, `${fn} param ${i}`);
        outs[i] = arg(i);
        continue;
      }
      writeListInPlace(arg(i), outs[i], paramTypes[i]);
    }
  };
  try {
    const raw = settleCall(__pySettleTarget(ex, stx), marshal, (a) => callRecord(f, a), writeBack);
    let value;
    if (rt === "int") value = typeof raw === "bigint" ? fromI64(raw) : raw;
    else if (rt === "float") value = Number(raw);
    else if (rt === "bool") value = Boolean(raw);
    else if (STR_RETURNS.has(rt)) value = __pyStrFromRecord(ex, raw, rt === "str | None"); // A.4 R-A4-11, before the reset
    else if (LIST_RETURNS.has(rt)) value = readListReturn(ex, raw, rt, fn); // E1, before the reset
    else if (rt === "None") value = undefined;
    else throw new Error(`pythscribe ffi: ${fn}: the return decode has no arm for ${rt}; refused`);
    return { value, outs, heapBytes: bufs !== undefined ? __pyBufLength(__pyMemBuffer0(mem)) : ex.memory.buffer.byteLength };
  } finally {
    // the arena reset only: the status record is cleared by settleCall's (entry) step alone
    if (ex.__heap_ptr) __pyGSet(ex.__heap_ptr, sp);
    // a growth by the kernel or by caller code: a view of the old buffer still aliases (the old one is recorded: the call
    // began with it); the new one is recorded too
    if (bufs !== undefined) { const lb = __pyMemBuffer0(mem); if (lb !== live0) __pyWSAdd(bufs, lb); }
  }
}

/** E1: read a `list[int|float|bool]` RETURN record EXACTLY into a fresh plain Array: `list[int]`
 * elements as Numbers (safe range) or BigInts (`fromI64`, never rounded), `list[float]` as Numbers,
 * `list[bool]` as real booleans (an i32 slot other than 0/1 is refused, never coerced). A pointer that
 * is not a record inside linear memory is refused. */
function readListReturn(ex, ptr, rt, fn) {
  const buf = ex.memory.buffer;
  if (typeof ptr !== "number" || !Number.isInteger(ptr) || ptr <= 0 || ptr + HEADER_BYTES > buf.byteLength) {
    throw new Error(`pythscribe ffi: ${fn}: the ${rt} return ${String(ptr)} is not a list record in linear memory; refused`);
  }
  const dv = new DataView(buf);
  const n = dv.getInt32(ptr, true);
  const w = ELEM_BYTES[rt];
  const base = ptr + HEADER_BYTES;
  if (n < 0 || base + n * w > buf.byteLength) {
    throw new Error(`pythscribe ffi: ${fn}: the ${rt} return record claims ${n} element(s) past the end of linear memory; refused`);
  }
  const out = new Array(n);
  if (rt === "list[int]") for (let k = 0; k < n; k++) out[k] = fromI64(dv.getBigInt64(base + k * 8, true));
  else if (rt === "list[float]") for (let k = 0; k < n; k++) out[k] = dv.getFloat64(base + k * 8, true);
  else {
    for (let k = 0; k < n; k++) {
      const x = dv.getInt32(base + k * 4, true);
      if (x !== 0 && x !== 1) throw new Error(`pythscribe ffi: ${fn}: list[bool] return element [${k}] is ${x}, not 0/1; refused`);
      out[k] = x === 1;
    }
  }
  return out;
}

// E1: the ONE JS encoder of a crossed return value into the adapters' typed wire (its Python twin is
// `pythscribe.gradio._encode_return`; the server decodes with `_decode_return` for the DECLARED type):
//   float -> 16 hex chars (IEEE-754, little-endian; the form `float_bits` emits), int -> a signed hex string
//   `0x1f` / `-0x1f` / `0x0` (E1 r3 / B2: exact at any size, no `sys.int_max_str_digits` on the server's
//   `int(w, 16)`; a BigInt past 2**53 stays exact), bool -> true/false, str -> `strWire` (the string when it is
//   well-formed, else an Array of its code points: E1 r2 / B2, a lone surrogate is not valid UTF-8 and
//   Gradio's orjson refuses it), None -> null, `X | None` -> null or X's wire, `list[X]` -> an Array of X's wire.
// A value that is not EXACTLY the declared type THROWS (the adapter then runs the Python fallback):
// a Number for `-> int` must be a safe integer, a `-> bool` must be a real boolean (never 0/1), a
// `-> None` must be undefined/null. The glue's `__PyFloatW` (a Number subclass boxing an
// integer-valued float) is unboxed first.
export const RETURN_WIRE_TYPES = new Set(["float", "int", "bool", "str", "None", "str | None", "int | None",
  "float | None", "bool | None", "list[int]", "list[float]", "list[bool]"]);

/** The `int` wire (twin of `pythscribe.gradio._encode_scalar`'s `hex(v)`): `0x<lower-case hex>`, `-0x...` below 0. */
function intWire(b) {
  return b < 0n ? "-0x" + (-b).toString(16) : "0x" + b.toString(16);
}

function f64Hex(x) {
  const dv = new DataView(new ArrayBuffer(8));
  dv.setFloat64(0, x, true);
  let s = "";
  for (let i = 0; i < 8; i++) s += dv.getUint8(i).toString(16).padStart(2, "0");
  return s;
}

/** The `str` wire (twin of `pythscribe.gradio._str_wire`; CANONICAL, so a str has exactly one wire): the
 * string itself when it is well-formed UTF-16, else the Array of its code points (`Array.from` walks a
 * string by code point: a surrogate PAIR is one non-BMP code point, a LONE surrogate is its own entry). */
export function strWire(s) {
  return __pyStrWellFormed(s) ? s : Array.from(s, (c) => c.codePointAt(0));
}

/** The DISPLAY-only `value` a frontend publishes beside the wire (never read back: the server decodes the
 * wire): JSON-exact or null -- a bigint, undefined and a non-finite number become null, and a lone
 * surrogate becomes U+FFFD, so the display value is valid UTF-8 for every framework's serializer. */
export function displayReturn(raw) {
  if (Array.isArray(raw) || (ArrayBuffer.isView(raw) && !(raw instanceof DataView))) return Array.from(raw, displayReturn);
  const x = raw instanceof Number ? raw.valueOf() : raw;
  if (typeof x === "bigint" || x === undefined || (typeof x === "number" && !Number.isFinite(x))) return null;
  if (typeof x === "string" && !__pyStrWellFormed(x)) {
    return typeof x.toWellFormed === "function"
      ? x.toWellFormed()
      : x.replace(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g, "\uFFFD");
  }
  return x;
}

function encodeScalar(t, raw, where) {
  const x = raw instanceof Number ? raw.valueOf() : raw;
  const bad = (what) => new TypeError(`pythscribe ffi: ${where}: expected ${what}, got ${typeof x === "bigint" ? x + "n" : JSON.stringify(x) ?? String(x)} (${typeof x}); refused, never converted`);
  if (t === "float") { if (typeof x !== "number") throw bad("a float (a number)"); return f64Hex(x); }
  if (t === "int") {
    if (typeof x !== "bigint" && (typeof x !== "number" || !Number.isSafeInteger(x))) throw bad("an int (a safe-integer number or a bigint)");
    return intWire(BigInt(x));
  }
  if (t === "bool") { if (typeof x !== "boolean") throw bad("a bool (a boolean)"); return x; }
  if (t === "str") { if (typeof x !== "string") throw bad("a str (a string)"); return strWire(x); }
  throw new TypeError(`pythscribe ffi: ${where}: no wire encoding for ${t}`);
}

export function encodeReturn(rt, raw) {
  if (!RETURN_WIRE_TYPES.has(rt)) throw new TypeError(`pythscribe ffi: encodeReturn: ${rt} is not a crossed return type (${[...RETURN_WIRE_TYPES].join(", ")})`);
  if (rt === "None") {
    if (raw !== undefined && raw !== null) throw new TypeError(`pythscribe ffi: return: expected None (undefined/null), got ${typeof raw}; refused`);
    return null;
  }
  if (rt.endsWith(" | None")) return raw === undefined || raw === null ? null : encodeScalar(rt.slice(0, -7), raw, "return");
  if (rt.startsWith("list[")) {
    if (!Array.isArray(raw) && !(ArrayBuffer.isView(raw) && !(raw instanceof DataView))) throw new TypeError(`pythscribe ffi: return: expected ${rt} (an array), got ${typeof raw}; refused`);
    const t = rt.slice(5, -1);
    return Array.from(raw, (x, k) => encodeScalar(t, x, `return[${k}]`));
  }
  return encodeScalar(rt, raw, "return");
}

// E1 r3 (SHOULD-FIX + B2): the ARGUMENT side of the same codec. The server sends each argument as the typed wire
// of its DECLARED parameter type (`pythscribe.gradio._encode_args`, via the same `_encode_scalar` the returns
// use); `decodeArgs` rebuilds the JS value the kernel takes: an `int` as a Number (a BigInt past 2**53), a
// `float` from its IEEE-754 bits (-0.0 exact), a `bool` as a boolean, a `str` from its canonical wire (a code-point
// array may hold a lone surrogate: the str codec then refuses it at the WASM boundary, R-A4-10), a `list[int]` /
// `list[float]` element by element. A wire that is not canonical for its type THROWS (the adapter then reports
// the error and the server runs the Python fallback on the arguments it kept): never a coerced argument.
const INT_WIRE = /^(?:0x(?:0|[1-9a-f][0-9a-f]*)|-0x[1-9a-f][0-9a-f]*)$/;
const F64_WIRE = /^[0-9a-f]{16}$/;

function argError(where, what, w) {
  return new TypeError(`pythscribe ffi: ${where}: ${what}, got ${JSON.stringify(w) ?? String(w)}; refused`);
}

function decodeScalarArg(t, w, where) {
  if (t === "int") {
    if (typeof w !== "string" || !INT_WIRE.test(w)) throw argError(where, "an int wire is a canonical signed hex string (0x...)", w);
    const b = w[0] === "-" ? -BigInt(w.slice(1)) : BigInt(w);
    return b >= SAFE_MIN && b <= SAFE_MAX ? Number(b) : b;
  }
  if (t === "float") {
    if (typeof w !== "string" || !F64_WIRE.test(w)) throw argError(where, "a float wire is 16 lower-case hex chars", w);
    const dv = new DataView(new ArrayBuffer(8));
    for (let i = 0; i < 8; i++) dv.setUint8(i, parseInt(w.slice(2 * i, 2 * i + 2), 16));
    return dv.getFloat64(0, true);
  }
  if (t === "bool") {
    if (w !== true && w !== false) throw argError(where, "a bool wire is true/false", w);
    return w;
  }
  if (t === "str") return strFromWire(w, where);
  throw argError(where, `no argument wire for the parameter type ${t}`, w);
}

/** Inverse of `strWire` (twin of `pythscribe.gradio._str_from_wire`): a well-formed string, or the code-point array
 * of a string holding a lone surrogate. A non-canonical wire (a string with a lone surrogate, or a code-point array
 * of a well-formed string) throws. */
export function strFromWire(w, where = "str wire") {
  if (typeof w === "string") {
    if (!__pyStrWellFormed(w)) throw argError(where, "a str wire string holds a lone surrogate (not canonical)", "<ill-formed>");
    return w;
  }
  if (!Array.isArray(w) || w.some((c) => !Number.isInteger(c) || c < 0 || c > 0x10ffff)) throw argError(where, "a str wire is a string or a code-point array", w);
  let s = "";
  for (const c of w) s += String.fromCodePoint(c);
  if (__pyStrWellFormed(s)) throw argError(where, "a str code-point wire holds no lone surrogate (not canonical)", w);
  return s;
}

/** nanprop r7 (Codex r6 B2): THE argument-wire ABI table: every parameter type `decodeArgs` accepts, with the element
 * type of a list (null for a scalar). `decodeArgs` dispatches on THIS table and refuses any other type; the generated
 * shim sweep (`tests/pythscribe/data_engine/nanprop_sweep.py`) reads the same table from the shipped host to build its
 * parameter-type axis, so an accepted type without a generated arm fails the sweep. */
export const ARG_WIRE_TYPES = Object.freeze({
  "int": null,
  "float": null,
  "bool": null,
  "str": null,
  "list[int]": "int",
  "list[float]": "float",
});

export function decodeArgs(paramTypes, wires) {
  if (!Array.isArray(paramTypes) || !Array.isArray(wires) || paramTypes.length !== wires.length) {
    throw new TypeError(`pythscribe ffi: decodeArgs: ${JSON.stringify(paramTypes)} does not match ${Array.isArray(wires) ? wires.length : typeof wires} argument wire(s); refused`);
  }
  // nanprop r6: an ARGUMENT RECORD (`isArgRecord`), never a JS number array: a float wire carries NaN bits, which
  // an all-number array loses once V8 tiers up. Call a glue export with `callRecord(f, rec)`; `call` takes it as is.
  const rec = { n: wires.length };
  for (let i = 0; i < wires.length; i++) {
    const t = paramTypes[i];
    const w = wires[i];
    const where = `argument ${i} (${t})`;
    if (!Object.prototype.hasOwnProperty.call(ARG_WIRE_TYPES, t)) throw argError(where, `no argument wire for the parameter type ${t}`, w);
    const el = ARG_WIRE_TYPES[t];
    if (el === null) {
      rec["a" + i] = decodeScalarArg(t, w, where);
    } else {
      if (!Array.isArray(w)) throw argError(where, "a list wire is an array", w);
      if (el === "float") {
        // the elements land in a Float64Array (a typed-array store keeps the f64 bits; a JS number array does not)
        const xs = new Float64Array(w.length);
        for (let k = 0; k < w.length; k++) xs[k] = decodeScalarArg("float", w[k], `${where}[${k}]`);
        rec["a" + i] = xs;
      } else {
        rec["a" + i] = w.map((x, k) => decodeScalarArg(el, x, `${where}[${k}]`));
      }
    }
  }
  return rec;
}
