// #493b V4 (NEP 50 PBT): run MANY calls of a compiled js+wasm Array-kernel artifact under Node in ONE
// process -- the EMITTED-GLUE arm of the element differential.
//   node _v4_node_runner.mjs <entry.js>   (stdin: JSON { calls: [ {fn, args, readback}, ... ] })
// An arg is { t: "<TypedArray ctor>", d: [...] } (BigInt64Array values as decimal strings) or { s: <scalar> }
// (a decimal string for an `int` param -> BigInt; a JS number for a float; a boolean for a bool).
// stdout: { results: [ { ok: true, ret, readback } | { ok: false, error, refused: bool, readback } ] }.
// `refused` is true when the throw is the kernel's channel-R disposition (a `PythscribeRefused` /
// "refused" text), so the harness can count it as LOUD rather than as a wrong value. The `readback`
// of a THROWING call carries the caller's TypedArrays as the glue left them (r3 codex S5): channel E
// writes the buffers back and then throws (`settleCall`), so the harness compares them there too.
import { pathToFileURL } from "node:url";

const [, , entry] = process.argv;
if (!entry) {
  console.error("usage: node _v4_node_runner.mjs <entry.js> < spec.json");
  process.exit(2);
}
const chunks = [];
for await (const c of process.stdin) chunks.push(c);
const spec = JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}");

const CTORS = { Int32Array, BigInt64Array, Float32Array, Float64Array, Uint8Array };

// r3: a Python float whose value is integral (`2.0`, `16777216.0`, `-0.0`) is indistinguishable from an int as a
// plain JS number; the glue's EXACT float entry (`__gIsFloatX`, TO-B4) takes it only as the `__pyfloat__`-branded
// Number box the glue itself emits (`__PyFloatW`), so the runner -- standing in for a Python caller -- boxes it.
function pyfloat(v) {
  const b = new Number(v);
  Object.defineProperty(b, "__pyfloat__", { value: true });
  return b;
}

function build(arg) {
  if (Object.prototype.hasOwnProperty.call(arg, "s")) {
    if (typeof arg.s === "string") return BigInt(arg.s);
    if (typeof arg.s === "number" && Number.isInteger(arg.s)) return pyfloat(arg.s);
    return arg.s;
  }
  // r2: a non-finite float scalar crosses as its JS spelling ("NaN" / "Infinity" / "-Infinity")
  if (Object.prototype.hasOwnProperty.call(arg, "f")) {
    return Number(arg.f);
  }
  const Ctor = CTORS[arg.t];
  if (!Ctor) throw new Error(`unknown TypedArray ${arg.t}`);
  // r2: a non-finite float element likewise (JSON has none of them)
  const data = arg.t === "BigInt64Array" ? arg.d.map((x) => BigInt(x)) : arg.d.map((x) => (typeof x === "string" ? Number(x) : x));
  return Ctor.from(data);
}

function num(x) {
  // JSON has no NaN / Infinity and loses the sign of -0: carry those as strings
  if (typeof x === "number" && !Number.isFinite(x)) return String(x);
  if (typeof x === "number" && x === 0 && 1 / x < 0) return "-0.0";
  return x;
}

function dump(v) {
  if (ArrayBuffer.isView(v)) {
    return Array.from(v, (x) => (typeof x === "bigint" ? x.toString() : num(x)));
  }
  if (typeof v === "bigint") return v.toString();
  // the glue's integer-valued float box (`__PyFloatW extends Number`, the `__pyfloat__` brand): unwrap to the
  // bit-exact number (`valueOf`), so `-0.0` / `12.0` keep their sign and value through JSON
  if (v !== null && typeof v === "object" && v.__pyfloat__ === true) v = v.valueOf();
  if (typeof v === "number" && !Number.isFinite(v)) return String(v); // "NaN" / "Infinity" / "-Infinity"
  if (typeof v === "number" && v === 0 && 1 / v < 0) return "-0.0";
  return v;
}

const mod = await import(pathToFileURL(entry).href);
const results = [];
for (const call of spec.calls || []) {
  const f = mod[call.fn];
  if (typeof f !== "function") {
    results.push({ ok: false, error: `no export ${call.fn}`, refused: false, missing: true });
    continue;
  }
  let args = [];
  try {
    args = call.args.map(build);
    const ret = f(...args);
    const readback = (call.readback || []).map((i) => dump(args[i]));
    results.push({ ok: true, ret: dump(ret), readback });
  } catch (e) {
    const text = String(e && e.stack ? e.stack.split("\n")[0] : e);
    const name = (e && e.name) || "";
    const refused = /refus|PythscribeRefused|WasmRefused/i.test(text) || /Refused/.test(name);
    const readback = (call.readback || []).map((i) => (ArrayBuffer.isView(args[i]) ? dump(args[i]) : null));
    results.push({ ok: false, error: text, name, refused, readback });
  }
}
process.stdout.write(JSON.stringify({ results }));
