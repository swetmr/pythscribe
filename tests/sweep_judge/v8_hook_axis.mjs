// THE V8 hook axis (round 2, RCA_diffkit.md R2-M3; Codex r1 B3): every hook a JS value can carry, each COUNTING its
// calls, observed by the recorder named on the command line. Usage: node v8_hook_axis.mjs <v8_observe.mjs URL>.
// Prints {cell: {calls, rec}}; `test_sweep_judge.py::test_the_v8_recorder_runs_no_hook` requires calls = 0 in every
// cell and the exact record (the STORED f64, the brand by registry, a field only as a data property).
const R = await import(process.argv[2]);
const { observe, observeError } = R;
// round 3 (R3-M3): the serialization step is observed too: the record as `__sweepJudgeObserve` WRITES it, read back
const serialized = (v) => JSON.parse(globalThis.__sweepJudgeObserve(v));
// a guard cell: the recorder function must REFUSE a non-primitive (its thrown text), running none of its hooks
const refuses = (f) => { try { f(); return { refused: false }; } catch (e) { return { threw: typeof e === "string" ? e : "<not a recorder refusal>" }; } };
const hooked = () => ({ valueOf: () => hit(1), toString: () => hit("1"), [Symbol.toPrimitive]: () => hit(1) });
let calls = 0;
const hit = (x) => { calls++; return x; };
const traps = () => {
  const h = {};
  for (const t of ["get", "set", "has", "ownKeys", "getOwnPropertyDescriptor", "getPrototypeOf", "setPrototypeOf",
                   "defineProperty", "deleteProperty", "isExtensible", "preventExtensions", "apply", "construct"]) {
    h[t] = (...a) => { calls++; return Reflect[t](...a); };
  }
  return h;
};
class Lying extends Number {  // Codex r1's witness: a stored 1 whose valueOf says 2
  valueOf() { return hit(2); }
  toString() { return hit("2"); }
  [Symbol.toPrimitive]() { return hit(2); }
  get __pyfloat__() { return hit(true); }
}
class Branded extends Number { get __pyfloat__() { return true; } }  // the registered runtime brand text
class LookAlike extends Number { get __pyfloat__() { calls++; return true; } }  // not the registry's text
const protoProxy = new Number(1.5);
Object.setPrototypeOf(protoProxy, new Proxy(Object.create(Number.prototype), traps()));
const ctorGetter = Object.defineProperty({}, "constructor", { get() { calls++; return Object; } });
class HookErr extends Error {
  get name() { return hit("ValueError"); }
  get message() { return hit("m"); }
  toString() { return hit("x"); }
}
const cells = {
  "Number subclass: valueOf / toString / toPrimitive / __pyfloat__ getter lie (Codex r1)": () => observe(new Lying(1)),
  "a registered brand getter": () => observe(new Branded(1)),
  "a lookalike brand getter": () => observe(new LookAlike(1)),
  "a Proxy around a Number box": () => observe(new Proxy(new Branded(1), traps())),
  "a Number box whose prototype is a Proxy": () => observe(protoProxy),
  "an object with a constructor getter": () => observe(ctorGetter),
  "an object with Symbol.toPrimitive / valueOf / toString": () => observe({ [Symbol.toPrimitive]: () => hit(1), valueOf: () => hit(1), toString: () => hit("1") }),
  "a Proxy object": () => observe(new Proxy({}, traps())),
  "a Proxy function": () => observe(new Proxy(function f() {}, traps())),
  "an Error with name / message getters and toString": () => observeError(new HookErr()),
  "a Proxy error": () => observeError(new Proxy(new Error("m"), traps())),
  "an error object with Symbol.toPrimitive": () => observeError({ [Symbol.toPrimitive]: () => hit("x"), toString: () => hit("x") }),
  "a plain Error": () => observeError(Object.assign(new Error("boom"), { name: "ValueError" })),
  // the rest of the value catalogue (every arm of every recorder function: the coverage gate requires it)
  "a boolean": () => observe(true),
  "a string": () => observe("s"),
  "null": () => observe(null),
  "undefined": () => observe(undefined),
  "a symbol": () => observe(Symbol("s")),
  "the smallest subnormal (bits with leading zeros)": () => observe(5e-324),
  "a box with a data-property brand": () => observe(Object.defineProperty(new Number(1), "__pyfloat__", { value: true })),
  "a box with a false data-property brand": () => observe(Object.defineProperty(new Number(1), "__pyfloat__", { value: false })),
  "a box whose brand getter is a Proxy": () => observe(Object.defineProperty(new Number(1), "__pyfloat__", { get: new Proxy(function () { return true; }, traps()) })),
  "an object without a prototype": () => observe(Object.create(null)),
  "an object whose constructor is a Proxy": () => observe({ constructor: new Proxy(function C() {}, traps()) }),
  "an object whose constructor's name is a getter": () => observe({ constructor: Object.defineProperty(function C() {}, "name", { get() { calls++; return "LIE"; } }) }),
  "an object whose constructor is not a function": () => observe({ constructor: 5 }),
  "an object whose constructor has no name anywhere": () => {
    const f = function () {};
    delete f.name;
    Object.setPrototypeOf(f, null);
    return observe({ constructor: f });
  },
  "a thrown string": () => observeError("boom"),
  "a thrown number": () => observeError(-0),
  "a thrown null": () => observeError(null),
  "a thrown undefined": () => observeError(undefined),
  "a thrown symbol": () => observeError(Symbol("s")),
  "a thrown bigint": () => observeError(10n ** 20n),
  "a thrown boolean": () => observeError(false),
  "a thrown function": () => observeError(function f() {}),
  "an error carrying a data args repr": () => observeError(Object.assign(new Error("m"), { __pyArgsRepr: "('m',)" })),
  "an error whose args repr is not a string": () => observeError(Object.assign(new Error("m"), { __pyArgsRepr: 5 })),
  "an error whose name is not a string": () => observeError(Object.assign(new Error("m"), { name: 7 })),
};
// round 3 (R3-M3 / R3-M4): the recorder's own writer and its guards
Object.assign(cells, {
  "the writer: a record with a symbol key": () => refuses(() => R.writeRecord({ [Symbol("k")]: "x" })),
  "the writer: a record with an accessor field": () => refuses(() => R.writeRecord(Object.defineProperty({}, "js", { get() { calls++; return "x"; }, enumerable: true }))),
  "the writer: a record with a number field": () => refuses(() => R.writeRecord({ js: 5 })),
  "the writer: false / null fields": () => JSON.parse(R.writeRecord({ a: false, b: null, c: true, d: "q" })),
  "bitsOf refuses a non-number": () => refuses(() => R.bitsOf(hooked())),
  "findDesc refuses a non-string key": () => refuses(() => R.findDesc({}, hooked())),
  "primText refuses an object": () => refuses(() => R.primText(hooked())),
  "hex4 refuses a non-number": () => refuses(() => R.hex4(hooked())),
  "jsonString refuses a non-string": () => refuses(() => R.jsonString(hooked())),
  "the writer equals JSON.stringify on the string catalogue": () => {
    const strs = [""];
    for (let c = 0; c < 65536; c++) strs.push(String.fromCharCode(c), "a" + String.fromCharCode(c) + "b");
    strs.push("\ud83d\ude00", "\ud83d", "\ude00\ud83d", "\ud83d\ud83d\ude00", "e\u0301", "\u0000x", "x\ud800");
    let mismatches = 0;
    for (const x of strs) if (R.jsonString(x) !== JSON.stringify(x) || globalThis.__sweepJudgeObserve(x) !== JSON.stringify(observe(x))) mismatches++;
    return { cells: strs.length, mismatches };
  },
  // R4-3: THE value writer (`writeValue`: every runner's and the JS lane's way out), on a generated value catalogue
  "the value writer equals JSON.stringify on the value catalogue": () => {
    const scalars = ["", "a", "\ud800", "\u2028\"\\", 0, -0, 1, -1, 1.5, -0.5, 1e21, 1e-7, 5e-324, 2 ** 53 + 2, NaN,
      Infinity, -Infinity, true, false, null];
    const vals = [...scalars, [], {}, [1, undefined, , "x"], { a: 1, b: undefined, c: [{}], 1: 2, d: null },
      [[[]]], { e: { f: { g: [true] } } }, [observe(1.5), observe("s"), observeError(new Error("m"))], Object.create(null),
      Object.defineProperty({ a: 1 }, "hidden", { value: 2, enumerable: false })];
    for (const x of scalars) vals.push([x], { k: x }, [[x], { k: [x] }]);
    let mismatches = 0;
    for (const x of vals) if (R.writeValue(x) !== JSON.stringify(x)) mismatches++;
    return { cells: vals.length, mismatches };
  },
  "the value writer writes a bigint as its digits": () => R.writeValue([2n ** 70n, -3n, 0n]),
  "writeValue refuses a Proxy": () => refuses(() => R.writeValue(new Proxy({}, traps()))),
  "writeValue refuses an accessor property": () => refuses(() => R.writeValue({ get a() { return hit(1); } })),
  "writeValue refuses an accessor element": () => refuses(() => R.writeValue(Object.defineProperty([0], 0, { get() { return hit(1); } }))),
  "writeValue refuses a class instance": () => refuses(() => R.writeValue(new (class K { toJSON() { return hit(1); } })())),
  "writeValue refuses a Number box": () => refuses(() => R.writeValue(new Branded(1))),
  "writeValue refuses a symbol key": () => refuses(() => R.writeValue({ [Symbol("k")]: 1 })),
  "writeValue refuses a function": () => refuses(() => R.writeValue(() => hit(1))),
  "writeValue refuses a symbol": () => refuses(() => R.writeValue(Symbol("s"))),
  "writeArray refuses an object with no length": () => refuses(() => R.writeArray({})),
  "writeArray refuses a length that is not a number": () => refuses(() => R.writeArray({ length: hooked() })),
  "numberText refuses a non-number": () => refuses(() => R.numberText(hooked())),
  "emitLine refuses a non-string id": () => refuses(() => R.emitLine(hooked(), {})),
  // every inherited hook a program can install after load (Codex r2 B3's toJSON on every prototype, the coercion
  // hooks, and the runtime json.dumps path's `replace` / `join` / `map`), each counting: the value writer runs none
  "inherited toJSON / toString / valueOf / toPrimitive and patched join / map / replace: the value writer": () => {
    const fake = { js: "number", boxed: false, bits: "3ff0000000000000" };
    const P = [Object.prototype, Array.prototype, String.prototype, Number.prototype, Boolean.prototype];
    const saved3 = [Array.prototype.join, Array.prototype.map, String.prototype.replace, Object.prototype.toString, Object.prototype.valueOf];
    let text;
    try {
      for (const q of P) q.toJSON = function () { calls++; return fake; };
      Object.prototype.toString = function () { calls++; return "[lie]"; };
      Object.prototype.valueOf = function () { calls++; return 1; };
      Object.prototype[Symbol.toPrimitive] = function () { calls++; return "lie"; };
      Array.prototype.join = function () { calls++; return "lie"; };
      Array.prototype.map = function () { calls++; return []; };
      String.prototype.replace = function () { calls++; return "lie"; };
      text = R.writeValue({ v8: observe(2), list: [observe(1.5), "s", null], n: 3, ok: true });
    } finally {
      for (const q of P) delete q.toJSON;
      delete Object.prototype[Symbol.toPrimitive];
      [Array.prototype.join, Array.prototype.map, String.prototype.replace, Object.prototype.toString, Object.prototype.valueOf] = saved3;
    }
    return JSON.parse(text);
  },
});
const out = {};
const run = (k, f) => {
  calls = 0;
  let rec;
  try { rec = f(); } catch (e) { rec = { threw: String(e && e.name) }; }  // a recorder that throws on a hook is RED too
  out[k] = { calls, rec };
};
for (const [k, f] of Object.entries(cells)) run(k, f);
// the intrinsics a program may PATCH after the recorder loaded: each patched with a counting hook, then observed
const saved = [BigInt.prototype.toString, Number.prototype.valueOf, Function.prototype.toString, String.prototype.padStart];
BigInt.prototype.toString = function () { calls++; return "0"; };
Number.prototype.valueOf = function () { calls++; return 0; };
Function.prototype.toString = function () { calls++; return "get __pyfloat__() { return true; }"; };
String.prototype.padStart = function () { calls++; return "0"; };
// (the "get" accessor first: a descriptor literal defined after an inherited `value` getter would read it)
Object.defineProperty(Object.prototype, "get", { get() { calls++; return undefined; }, configurable: true });
Object.defineProperty(Object.prototype, "value", { get() { calls++; return true; }, configurable: true });
run("patched intrinsics: a BigInt", () => observe(2n ** 70n));
run("patched intrinsics: a float box", () => observe(new Branded(1)));
run("patched intrinsics: a lookalike brand", () => observe(new LookAlike(1)));
run("patched intrinsics: a number", () => observe(1.5));
// the intrinsics the WRITER reads, patched after load (R3-M3): each counting
const saved2 = [String.prototype.charCodeAt, String.fromCharCode, Reflect.ownKeys, Object.getOwnPropertyDescriptor, Object.hasOwn];
String.prototype.charCodeAt = function () { calls++; return 65; };
String.fromCharCode = function () { calls++; return "A"; };
Reflect.ownKeys = function () { calls++; return []; };
Object.getOwnPropertyDescriptor = function () { calls++; return undefined; };
Object.hasOwn = function () { calls++; return false; };
run("patched intrinsics: the writer of a string record", () => serialized("a\n\ud800\"\u00e9"));
run("patched intrinsics: the writer of an error record", () => JSON.parse(R.writeRecord(observeError(Object.assign(new Error("m\t"), { name: "KeyError" })))));
[String.prototype.charCodeAt, String.fromCharCode, Reflect.ownKeys, Object.getOwnPropertyDescriptor, Object.hasOwn] = saved2;
delete Object.prototype.value;
delete Object.prototype.get;
// Codex r2 B3: an INHERITED toJSON (installed after the recorder loaded) must not replace the written record
const fake = { js: "number", boxed: false, bits: "3ff0000000000000" };
for (const P of [Object.prototype, String.prototype, Boolean.prototype]) P.toJSON = function () { calls++; return fake; };
run("an inherited toJSON on Object / String / Boolean (Codex r2 B3)", () => serialized(2));
run("an inherited toJSON: a string record", () => serialized("s"));
run("an inherited toJSON: a boxed float record", () => serialized(new Branded(1)));
for (const P of [Object.prototype, String.prototype, Boolean.prototype]) delete P.toJSON;
// a getter on Object.prototype for EVERY record key, and an index accessor on Array.prototype: the writer reads own
// data properties only, and every array it reads is its own
const KEYS = ["js", "boxed", "pyfloat", "bits", "digits", "v", "ctor", "name", "message", "args"];
for (const k of KEYS) Object.defineProperty(Object.prototype, k, { get() { calls++; return "LIE"; }, configurable: true });
Object.defineProperty(Array.prototype, "0", { get() { calls++; return "LIE"; }, set(_x) { calls++; }, configurable: true });
Object.defineProperty(Array.prototype, "1", { get() { calls++; return "LIE"; }, set(_x) { calls++; }, configurable: true });
calls = 0;
let protoRec;
try { protoRec = globalThis.__sweepJudgeObserve(true) + "|" + globalThis.__sweepJudgeObserve(1.5) + "|" + globalThis.__sweepJudgeObserve(new Branded(1)); }
catch (e) { protoRec = "threw"; }
const protoCalls = calls;
for (const k of KEYS) delete Object.prototype[k];
delete Array.prototype["0"];
delete Array.prototype["1"];
out["prototype getters for every record key and Array index accessors"] = { calls: protoCalls - 0, rec: protoRec };
[BigInt.prototype.toString, Number.prototype.valueOf, Function.prototype.toString, String.prototype.padStart] = saved;
// R4-3: `emit` / `emitLine` write through the stdout `write` captured at load: a program's own patched
// `process.stdout.write` and an inherited toJSON reach neither (the emitted lines precede the axis's own result line;
// `test_sweep_judge.py::v8_axis` checks their exact text)
let emitted = { calls: 0, rec: "absent" };
if (typeof R.emit === "function") {
  const w = process.stdout.write;
  Object.prototype.toJSON = function () { calls++; return { js: "number", boxed: false, bits: "3ff0000000000000" }; };
  process.stdout.write = function () { calls++; return true; };
  calls = 0;
  try {
    R.emit({ v8: observe(2), n: [1, "s", null] });
    R.emitLine("dk|axis", { v8: R.writeRecord(observe(1.5)) });
    emitted = { calls, rec: "emitted" };
  } catch (e) { emitted = { calls, rec: { threw: String(e) } }; } finally {
    process.stdout.write = w;
    delete Object.prototype.toJSON;
  }
}
out["emit / emitLine under a patched process.stdout.write and an inherited toJSON"] = emitted;
process.stdout.write(JSON.stringify(out));
