// THE V8 side of the shared exact sweep judge (tests/sweep_judge/__init__.py: the contract; nanprop r5).
// It only RECORDS what V8 holds; `decode_v8` / `decode_js_lane` (Python) turn a record into an observation.
//   observe(v)       -> {js: typeof, boxed, pyfloat (the box's `__pyfloat__` BRAND), bits (f64, big-endian hex),
//                        digits (BigInt), v (bool / string), ctor}
//   observeError(e)  -> {js: "error", name, message (full), args (repr string only if the error carries one)}
//   fromWire(a)      -> the JS argument for {t: "float", b: <bits>} / {t: "int", v} / {t: "bool", v} / {t: "str", v}:
//                       a float from its exact bits, BOXED when integer-valued (the JS value model: an unboxed number
//                       is an int, so an integer-valued float, -0.0 included, crosses as a `Number` carrying the
//                       runtime's float-box protocol `__pyfloat__ === true`, as the glue's own `__PyFloatW` does)
//   callWire(fn, w)  -> fn(fromWire(w[0]), ...): the arguments decoded INLINE, never held in a JS array (V8
//                       canonicalizes a NaN stored into an all-number array's double backing store once the caller
//                       tiers up: a harness that spreads `[...]` loses the very bits it claims to send)
// Loaded as a module (`import { observe } from ".../v8_observe.mjs"`) or preloaded (`node --import`), which also
// installs `globalThis.__sweepJudgeObserve(v)` -> a JSON string (the JS codegen lane's program calls it). It is also
// embedded as plain script text (tests/pythscribe/_w1_runner_js.py, node and Chromium): no `import`, no backtick.
//
// ROUND 2 (RCA_diffkit.md R2-M3; Codex r1 B3: a Number whose `valueOf` is overridden was observed as the bits of
// what `valueOf` RETURNED, with one hook call): the recorder runs NO code of the value. It reads only through
//   * `typeof` (no hook),
//   * the INTRINSICS captured below at load (before any program runs), called through the captured `Reflect.apply`:
//     `Number.prototype.valueOf` reads the [[NumberData]] internal slot and THROWS on anything else (THE box test,
//     never `instanceof`, `.valueOf()`, `toString` or `Symbol.toPrimitive`); `BigInt.prototype.toString` likewise,
//   * own property DESCRIPTORS walked up the prototype chain (`Object.getOwnPropertyDescriptor` /
//     `Object.getPrototypeOf` run no code of an ordinary object; a Proxy anywhere on the chain stops the walk, tested
//     with node's `util.types.isProxy`, obtained without an import), never a getter call. A field is read only as a
//     DATA property of the expected primitive type; an accessor is recorded as `<accessor>`, never invoked.
//   * THE BRAND REGISTRY: `__pyfloat__` marks a float box only as a data property `true`, or a getter whose source
//     text (the captured `Function.prototype.toString`, which no getter can intercept) is one of the registered
//     runtime brand getters (`get __pyfloat__() { return true; }`: every runtime / glue / payload copy). A lookalike
//     getter with any other body is not the brand, and it is never called.
// ROUND 3 (RCA_diffkit.md R3-M3; Codex r2 B3: an inherited `Object.prototype.toJSON` replaced the record, because
// `JSON.stringify` dispatches `toJSON` on every object AND primitive it writes): the record is written by the recorder's
// OWN type-exact writer (`writeRecord`): the record's own keys (`Reflect.ownKeys`), each field through its own DATA
// descriptor, only `string` (`jsonString`: each UTF-16 unit by the captured `String.prototype.charCodeAt`, exactly
// `JSON.stringify`'s escapes, a lone surrogate as `\udXXX`), `boolean` and `null`. `JSON` is never referenced.
// ROUND 4 (PLAN_DIFFKIT.md R4-3: EVERY way a recorded value leaves the V8 process goes through this file's writer):
// `writeValue` is THE type-exact JSON writer (own DATA properties of a plain object, a plain array's elements by own
// descriptor, string / boolean / null / undefined / number / bigint; anything else THROWS: no getter, no `toJSON`, no
// prototype method runs), and `emit` / `emitLine` write its text through `process.stdout.write` captured at load.
// The JS codegen lane prints its observation line through `globalThis.__sweepJudgeEmit` (never the runtime's
// `json.dumps` / `print`), and every runner of the recorder prints through `emit` (never `JSON.stringify`).
// `observer_hooks.mjs` checks this file's observer functions on their AST, every identifier RESOLVED TO ITS BINDING
// (round 3, R3-M4): no member access except on the recorder's own objects, no call except a captured intrinsic or an
// observer function, no coercive operator (`+`, `-`, `<`, `` ` ``, `String(x)`, a typed-array store, ..) on anything
// not PROVABLY primitive (a parameter only after its leading `typeof` guard); `test_sweep_judge.py` runs every hook a
// value can carry (valueOf / toString / Symbol.toPrimitive / getters / Proxy traps / a patched prototype / an
// inherited toJSON) at 0 calls.
const f64 = new Float64Array(1);
const u64 = new BigUint64Array(f64.buffer);
const ReflectApply = Reflect.apply;
const NumberValueOf = Number.prototype.valueOf;
const BigIntToString = BigInt.prototype.toString;
const FunctionToString = Function.prototype.toString;
const getProto = Object.getPrototypeOf;
const ownDesc = Object.getOwnPropertyDescriptor;
const hasOwn = Object.hasOwn;
const ownKeys = Reflect.ownKeys;
const StringOf = String;
const StringFromCharCode = String.fromCharCode;
const StringCharCodeAt = String.prototype.charCodeAt;
const StringPadStart = String.prototype.padStart;
const isProxy = (typeof process === "object" && process !== null && typeof process.getBuiltinModule === "function")
  ? process.getBuiltinModule("node:util").types.isProxy : null;
const ArrayIsArray = Array.isArray;
const ObjectProto = Object.prototype;
const Stdout = (typeof process === "object" && process !== null && typeof process.stdout === "object") ? process.stdout : null;
const StdoutWrite = Stdout !== null ? Stdout.write : null;
const BRAND_GETTERS = ["get __pyfloat__() { return true; }"];
const MAX_CHAIN = 64;

// `n` is a primitive number (a number `typeof`, or the [[NumberData]] slot's value): no coercion hook can run
export function bitsOf(n) {
  if (typeof n !== "number") throw "bitsOf: not a primitive number";
  f64[0] = n;
  return ReflectApply(StringPadStart, ReflectApply(BigIntToString, u64[0], [16]), [16, "0"]);
}

// [true, the f64 in the [[NumberData]] slot] for a Number object (never a Proxy: it has no such slot), else [false, 0]
function numberData(o) {
  try {
    return [true, ReflectApply(NumberValueOf, o, [])];
  } catch (_e) {
    return [false, 0];
  }
}

// the descriptor of `key` on `o` or its nearest prototype holding it; "<proxy>" when a Proxy is met; undefined if none
export function findDesc(o, key) {
  if (typeof key !== "string") throw "findDesc: not a string key";
  let cur = o;
  for (let i = 0; i < MAX_CHAIN && cur !== null; i++) {
    if (isProxy !== null && isProxy(cur)) return "<proxy>";
    const d = ownDesc(cur, key);
    if (d !== undefined) return d;
    cur = getProto(cur);
  }
  return undefined;
}

// a DATA property's value when it is of type `kind`; "<accessor>" / "<proxy>" / "<other>" / undefined (absent)
function dataField(o, key, kind) {
  const d = findDesc(o, key);
  if (d === undefined || d === "<proxy>") return d;
  if (!hasOwn(d, "value")) return "<accessor>";
  const x = d.value;
  return typeof x === kind ? x : "<other>";
}

// THE brand registry read: is `o` a runtime float box (no getter is called)
function floatBrand(o) {
  const d = findDesc(o, "__pyfloat__");
  if (d === undefined || d === "<proxy>") return false;
  if (hasOwn(d, "value")) return d.value === true;
  const g = d.get;
  if (typeof g !== "function" || (isProxy !== null && isProxy(g))) return false;
  const src = ReflectApply(FunctionToString, g, []);
  for (let i = 0; i < BRAND_GETTERS.length; i++) if (src === BRAND_GETTERS[i]) return true;
  return false;
}

// a constructor's name, read through data properties only
function ctorName(o) {
  const c = dataField(o, "constructor", "function");
  if (typeof c !== "function") return typeof c === "string" ? c : "";
  if (isProxy !== null && isProxy(c)) return "<proxy>";
  const n = dataField(c, "name", "string");
  return typeof n === "string" ? n : "";
}

// a PRIMITIVE's text: its only caller (`observeError`) has excluded objects and functions, and `String` of a
// number / boolean / undefined / symbol / null runs no prototype method
export function primText(x) {
  if (x !== null && (typeof x === "object" || typeof x === "function")) throw "primText: not a primitive";
  const t = typeof x;
  if (t === "string") return x;
  if (t === "bigint") return ReflectApply(BigIntToString, x, []);
  return StringOf(x);
}

export function observe(v) {
  const t = typeof v;
  if (t === "number") return { js: "number", boxed: false, bits: bitsOf(v) };
  if (t === "bigint") return { js: "bigint", digits: ReflectApply(BigIntToString, v, []) };
  if (t === "boolean") return { js: "boolean", v: v };
  if (t === "string") return { js: "string", v: v };
  if (v === null) return { js: "null" };
  if (t === "undefined") return { js: "undefined" };
  if (t === "object") {
    const nd = numberData(v);
    if (nd[0] === true) return { js: "number", boxed: true, pyfloat: floatBrand(v), bits: bitsOf(nd[1]) };
  }
  if (t === "symbol") return { js: "symbol", ctor: "" };
  return { js: t, ctor: ctorName(v) };
}

export function observeError(e) {
  const t = typeof e;
  if (e === null || (t !== "object" && t !== "function")) {
    return { js: "error", name: t, message: primText(e), args: null };
  }
  const name = dataField(e, "name", "string");
  const message = dataField(e, "message", "string");
  const args = dataField(e, "__pyArgsRepr", "string");
  return {
    js: "error",
    name: name === undefined ? t : name,
    message: message === undefined ? "<object>" : message,
    // a JS Error has no Python `args`; only a string repr carried by the error itself (a data property) counts
    args: typeof args === "string" && args !== "<accessor>" && args !== "<proxy>" && args !== "<other>" ? args : null,
  };
}

// four hex digits (lowercase) of a UTF-16 unit, as `JSON.stringify` writes `\u00XX` / a lone surrogate
export function hex4(c) {
  if (typeof c !== "number") throw "hex4: not a primitive number";
  let out = "";
  for (let k = 12; k >= 0; k = k - 4) {
    const h = (c >> k) & 15;
    out = out + StringFromCharCode(h < 10 ? 48 + h : 87 + h);
  }
  return out;
}

// a primitive string as a JSON string literal, byte for byte as `JSON.stringify` writes it (well-formed: a lone
// surrogate escaped), read one UTF-16 unit at a time through the captured `charCodeAt` (NaN past the end)
export function jsonString(s) {
  if (typeof s !== "string") throw "jsonString: not a primitive string";
  let out = "\"";
  for (let i = 0; ; i++) {
    const c = ReflectApply(StringCharCodeAt, s, [i]);
    if (c !== c) break;
    if (c === 34) out = out + "\\\"";
    else if (c === 92) out = out + "\\\\";
    else if (c === 8) out = out + "\\b";
    else if (c === 12) out = out + "\\f";
    else if (c === 10) out = out + "\\n";
    else if (c === 13) out = out + "\\r";
    else if (c === 9) out = out + "\\t";
    else if (c < 32) out = out + "\\u" + hex4(c);
    else if (c >= 55296 && c <= 56319) {
      const lo = ReflectApply(StringCharCodeAt, s, [i + 1]);
      if (lo >= 56320 && lo <= 57343) {
        out = out + StringFromCharCode(c, lo);
        i++;
      } else out = out + "\\u" + hex4(c);
    } else if (c >= 56320 && c <= 57343) out = out + "\\u" + hex4(c);
    else out = out + StringFromCharCode(c);
  }
  return out + "\"";
}

// THE writer of a record (`observe` / `observeError`'s own object literal): its own keys in order, each an own DATA
// property holding a string / boolean / null; anything else throws (no getter, no `toJSON`, no prototype read)
export function writeRecord(rec) {
  const ks = ownKeys(rec);
  let out = "{";
  for (let i = 0; i < ks.length; i++) {
    const k = ks[i];
    if (typeof k !== "string") throw "writeRecord: a key that is not a string";
    const d = ownDesc(rec, k);
    if (d === undefined || !hasOwn(d, "value")) throw "writeRecord: a field that is not a data property";
    const x = d.value;
    if (i > 0) out = out + ",";
    out = out + jsonString(k) + ":";
    if (typeof x === "string") out = out + jsonString(x);
    else if (x === true) out = out + "true";
    else if (x === false) out = out + "false";
    else if (x === null) out = out + "null";
    else throw "writeRecord: a field that is not a string / boolean / null";
  }
  return out + "}";
}

// THE type-exact JSON writer (R4-3): byte for byte `JSON.stringify` on every value it accepts (a finite number by its
// Number::toString, a non-finite one as null; an undefined object field omitted, an undefined / hole element null),
// plus a bigint as its decimal digits. A Proxy, an accessor, a class instance, a function or a symbol THROWS.
export function writeValue(x) {
  if (typeof x === "string") return jsonString(x);
  if (x === true) return "true";
  if (x === false) return "false";
  if (x === null || x === undefined) return "null";
  if (typeof x === "number") return numberText(x);
  if (typeof x === "bigint") return ReflectApply(BigIntToString, x, []);
  if (typeof x !== "object") throw "writeValue: a value of type " + typeof x;
  if (isProxy !== null && isProxy(x)) throw "writeValue: a Proxy";
  if (ArrayIsArray(x)) return writeArray(x);
  const p = getProto(x);
  if (p !== ObjectProto && p !== null) throw "writeValue: an object that is not a plain object";
  return writeObject(x);
}

// a primitive number as `JSON.stringify` writes it
export function numberText(n) {
  if (typeof n !== "number") throw "numberText: not a primitive number";
  if (n !== n || n === Infinity || n === -Infinity) return "null";
  return primText(n);
}

// a plain array: its own `length` data property, each element by its own DATA descriptor (a hole is null)
export function writeArray(a) {
  const d = ownDesc(a, "length");
  if (d === undefined || !hasOwn(d, "value")) throw "writeArray: no length data property";
  const n = d.value;
  if (typeof n !== "number") throw "writeArray: a length that is not a number";
  let out = "[";
  for (let i = 0; i < n; i++) {
    if (i > 0) out = out + ",";
    const e = ownDesc(a, i);
    if (e === undefined) out = out + "null";
    else if (!hasOwn(e, "value")) throw "writeArray: an accessor element";
    else out = out + writeValue(e.value);
  }
  return out + "]";
}

// a plain object: its own enumerable string-keyed DATA properties, in own-key order (an undefined value omitted)
export function writeObject(o) {
  const names = ownKeys(o);
  let out = "{";
  let first = true;
  for (let i = 0; i < names.length; i++) {
    const key = names[i];
    if (typeof key !== "string") throw "writeObject: a symbol key";
    const d = ownDesc(o, key);
    if (!hasOwn(d, "value")) throw "writeObject: an accessor property";
    if (d.enumerable === true && d.value !== undefined) {
      if (first === false) out = out + ",";
      first = false;
      out = out + jsonString(key) + ":" + writeValue(d.value);
    }
  }
  return out + "}";
}

// THE way a recorded value leaves the process: `writeValue(x)` and a newline, through the captured stdout write (in a
// browser page there is none: `StdoutWrite` is null and the apply throws a TypeError, loudly)
export function emit(x) {
  const line = writeValue(x) + "\n";
  ReflectApply(StdoutWrite, Stdout, [line]);
}

// the JS codegen lane's observation line (`<cid> TAB <json>`): `cid` is the harness's own id string
export function emitLine(cid, o) {
  if (typeof cid !== "string") throw "emitLine: an id that is not a string";
  const line = cid + "\t" + writeValue(o) + "\n";
  ReflectApply(StdoutWrite, Stdout, [line]);
}

class SweepFloatBox extends Number { get __pyfloat__() { return true; } }

export function fromWire(a) {
  if (a.t === "float") {
    u64[0] = BigInt("0x" + a.b);
    const n = f64[0];
    return Number.isInteger(n) ? new SweepFloatBox(n) : n;
  }
  if (a.t === "int") return typeof a.v === "string" ? BigInt(a.v) : a.v;
  return a.v;
}

export function callWire(fn, w) {
  switch (w.length) {
    case 0: return fn();
    case 1: return fn(fromWire(w[0]));
    case 2: return fn(fromWire(w[0]), fromWire(w[1]));
    case 3: return fn(fromWire(w[0]), fromWire(w[1]), fromWire(w[2]));
    case 4: return fn(fromWire(w[0]), fromWire(w[1]), fromWire(w[2]), fromWire(w[3]));
    default: throw new Error("callWire: arity " + w.length + " is not supported");
  }
}

globalThis.__sweepJudgeObserve = (v) => writeRecord(observe(v));
// the JS codegen lane's printer of its observation line (R4-3): the recorder writes the line, not the runtime
globalThis.__sweepJudgeEmit = (cid, o) => emitLine(cid, o);
// the JS codegen lane's constructor of an f64 that has no Python literal (a payload NaN: no `struct` there)
globalThis.__sweepJudgeFloat = (bits) => fromWire({ t: "float", b: bits });
