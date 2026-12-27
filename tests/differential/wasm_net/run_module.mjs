// wasm_net: the JS and GLUE arms. Imports a compiled ES module (either the plain
// `--target js` output, or the `--target js+wasm` entry whose wrappers call the .wasm
// and re-run the exact JS twin on overflow/trap) and drives every call of a spec.
//
//   node run_module.mjs <entry.js> <spec.json>
//
// spec = { functions: { name: { params: [type...], ret: type, calls: [[args...]...] } } }
// stdout: JSON { name: [outcome...] }.  An outcome is
//   { kind: "ok", value, lists } | { kind: "err", exc } | { kind: "hang" } | { kind: "not-exported" }
// with values normalized EXACTLY like the CPython driver (int -> decimal string,
// float -> little-endian IEEE-754 hex, bool -> "True"/"False") so the Python side can
// diff strings. `lists` = the list ARGUMENTS after the call (write-back witness).
// Calls run under the per-call watchdog (watchdog.mjs): a non-returning call is
// recorded as `hang`, never a stuck harness.
import { pathToFileURL } from "node:url";
import { existsSync, readFileSync } from "node:fs";
import { workerData } from "node:worker_threads";
import { isMainThread, orchestrate, serve } from "./watchdog.mjs";

function bitsOf(n) {
  if (Number.isNaN(n)) return "nan";
  const b = Buffer.alloc(8);
  b.writeDoubleLE(n);
  return b.toString("hex");
}

// ---- #493a M0 (F1): TYPE-EXACT normalisation, the ONE rule of encoding_fixture.json (shared
// with cpython_arm.py::norm; both sides assert the fixture, so they cannot drift). The ACTUAL
// Python type of an arm value is read from its JS form under the runtime's #451 classification
// (`__isFloat`: a non-integer Number or a `__pyfloat__`-branded box is a float; an integer
// Number or a BigInt is an int; a boolean is a bool) and TAGGED whenever it differs from the
// declared type. WASM_NET_LEGACY_NORM=1 restores the pre-M0 declared-type rule (the NC17
// harness lever; under it the collapse-return mutant changes nothing).
const LEGACY_NORM = (process.env.WASM_NET_LEGACY_NORM || "") !== "" && process.env.WASM_NET_LEGACY_NORM !== "0";
// A duck-typed Python float box for HARNESS-built float arguments: the runtime's own boundary
// (`__isFloat` / `__reqNum` in runtime/src/operators.js) keys on the `__pyfloat__` brand and
// `valueOf`, exactly what `PyFloat` provides, so an integer-valued float argument (1.0) is a
// FLOAT to the compiled code — a plain Number 1 would be an int (#451), a harness collapse.
class HarnessFloat extends Number {
  get __pyfloat__() { return true; }
}
function boxFloat(n) { return Number.isInteger(n) ? new HarnessFloat(n) : n; }
function kindOf(v) {
  if (typeof v === "boolean") return "bool";
  if (typeof v === "bigint") return "int";
  if (typeof v === "number") return Number.isInteger(v) ? "int" : "float";
  if (v === null || v === undefined) return "None";
  if (Array.isArray(v)) return "list";
  if (typeof v === "object" && v.__pyfloat__ === true) return "float";
  return "other:" + (v.constructor ? v.constructor.name : typeof v);
}
function numOf(v) { return typeof v === "object" ? v.valueOf() : Number(v); }
function intStr(v) { return typeof v === "bigint" ? v.toString() : BigInt(numOf(v)).toString(); }
function normScalar(v, ty) {
  if (LEGACY_NORM) return normScalarLegacy(v, ty);
  const k = kindOf(v);
  if (ty === "None") return k === "None" ? "None" : "nonnull:" + (k.startsWith("other") ? "other" : k);
  if (k === "None") return "other:NoneType";
  if (k === "list") return "other:list";
  if (k.startsWith("other")) return k;
  if (ty === "int") {
    if (k === "int") return intStr(v);
    if (k === "bool") return v ? "bool:True" : "bool:False";
    return "float:" + bitsOf(numOf(v));
  }
  if (ty === "float") {
    if (k === "float") return bitsOf(numOf(v));
    if (k === "bool") return v ? "bool:True" : "bool:False";
    return "int:" + intStr(v);
  }
  if (ty === "bool") {
    if (k === "bool") return v ? "True" : "False";
    if (k === "int") return "int:" + intStr(v);
    return "float:" + bitsOf(numOf(v));
  }
  throw new Error(`unknown declared type ${ty}`);
}

// The pre-#493a DECLARED-type normalisation, kept ONLY as the NC17 harness lever: `True`
// under `-> int` is "1", an int under `-> float` is its float bits — the same collapse the
// compiler performs, so it could never see the class.
function normScalarLegacy(v, ty) {
  // Under `-> None` a returned value is a divergence, tagged by KIND like the CPython arm.
  if (ty === "None") {
    if (v === undefined || v === null) return "None";
    const kind = Array.isArray(v) ? "list" : typeof v === "boolean" ? "bool" : typeof v === "bigint" ? "int"
      : typeof v === "number" ? (Number.isInteger(v) ? "int" : "float") : "other";
    return "nonnull:" + kind;
  }
  // A non-scalar result (a list where an int was declared) is tagged like the CPython arm.
  if (Array.isArray(v)) return "other:list";
  if (v !== null && typeof v === "object" && !("valueOf" in v && typeof v.valueOf() === "number")) return "other:" + (v.constructor ? v.constructor.name : typeof v);
  if (ty === "int") {
    if (typeof v === "bigint") return v.toString();
    if (typeof v === "boolean") return v ? "1" : "0";
    const n = Number(v);
    if (Number.isInteger(n)) return BigInt(n).toString();
    return "float:" + bitsOf(n);
  }
  if (ty === "float") return bitsOf(Number(v));
  if (ty === "bool") {
    // Only a real boolean is "True"/"False"; a number under `-> bool` is TAGGED like
    // the CPython arm tags an int (the boundary repr must be visible, opus r1/SF4).
    if (typeof v === "boolean") return v ? "True" : "False";
    if (typeof v === "bigint") return "int:" + v.toString();
    const n = Number(v);
    return Number.isInteger(n) && typeof v === "number" ? "int:" + BigInt(n).toString() : "float:" + bitsOf(n);
  }
  throw new Error(`unknown declared type ${ty}`);
}

function elemType(listTy) {
  return listTy.slice("list[".length, -1);
}

// ---- M2a-4b: the glue arm's typed-array marshalling. A param typed `Array[dtype]` is
// passed to the emitted glue as a real TypedArray (the glue's __array_to_wasm validates
// its constructor/width and marshals it); after the call the out-buffers are read back
// (the glue's __array_write_back has mutated them in place). Scalar/list params are
// unchanged.
const ARR_CTOR = {
  int32: Int32Array, int64: BigInt64Array, float32: Float32Array,
  float64: Float64Array, uint8: Uint8Array,
};
function arrDtype(t) { return t.slice("Array[".length, -1).split(",")[0].trim(); }
function arrNdim(t) {
  const parts = t.slice("Array[".length, -1).split(",");
  return parts.length > 1 ? Number(parts[1].trim()) : 1;
}
function numFromToken(v) {
  if (v === "inf") return Infinity;
  if (v === "-inf") return -Infinity;
  if (v === "nan") return NaN;
  if (v === "-0.0") return -0;
  return Number(v);
}
function buildTypedArray(values, dtype) {
  const Ctor = ARR_CTOR[dtype];
  if (dtype === "int64") return Ctor.from(values.map((v) => BigInt(v)));
  if (dtype === "float32" || dtype === "float64") return Ctor.from(values.map(numFromToken));
  return Ctor.from(values.map((v) => Number(v)));
}
function readTypedArray(ta, dtype) {
  if (dtype === "int64") return Array.from(ta, (x) => x.toString());
  if (dtype === "int32" || dtype === "uint8") return Array.from(ta, (x) => String(x));
  // floats -> little-endian IEEE-754 hex ("nan" for NaN): lossless across the JSON hop
  // (raw numbers lose -0.0 and map inf/nan to `null` — review B1/S1). bitsOf is defined above.
  return Array.from(ta, (x) => bitsOf(x)); // float32 / float64 -> f64 IEEE bits
}
// M2b: build the 2-D glue input — an Array of same-dtype TypedArray rows (what
// __array_to_wasm(arr, dtype, 2) expects). `nested` is a list-of-rows.
function build2dRows(nested, dtype) {
  return nested.map((row) => buildTypedArray(row, dtype));
}
// Read a 2-D glue out-param (Array of TypedArray rows) back as a FLAT row-major
// list (the oracle compares flattened row-major).
function read2dFlat(rows, dtype) {
  const out = [];
  for (const r of rows) for (const v of readTypedArray(r, dtype)) out.push(v);
  return out;
}

// Decode a wire value by its SHAPE (wasm_net.enc: a JSON bool is a bool, a decimal string is
// an int, a JSON number or a token is a float, a list decodes element-wise). The declared
// type never enters: the actual type is what the call passes (the repr_boundary family hands
// a bool to an `int` param on purpose, and the arm must pass exactly that).
function argOf(v, ty) {
  void ty;
  if (typeof v === "boolean") return v;
  if (typeof v === "string") {
    if (v === "inf") return Infinity;
    if (v === "-inf") return -Infinity;
    if (v === "nan") return NaN;
    if (v === "-0.0") return boxFloat(-0);
    return BigInt(v); // ints travel as decimal strings
  }
  if (typeof v === "number") return boxFloat(v); // a JSON number is a float (1.0 arrives as 1)
  if (Array.isArray(v)) return v.map((e) => argOf(e, ty));
  if (v === null || v === undefined) return v;
  throw new Error(`unknown wire value ${JSON.stringify(v)}`);
}

// Pass safe ints as plain numbers (what a real caller does), only big ones as BigInt.
function jsInt(b) {
  if (typeof b !== "bigint") return b;
  return b >= -9007199254740991n && b <= 9007199254740991n ? Number(b) : b;
}

function normArg(v, ty) {
  const a = argOf(v, ty);
  if (Array.isArray(a)) return a.map(jsInt);
  return jsInt(a);
}

// `--check-fixture`: assert the type-exact rule against the committed fixture (the node half
// of the drift guard; the CPython arm asserts the same file).
function checkFixture(path) {
  const cases = JSON.parse(readFileSync(path, "utf8")).cases;
  const bad = [];
  for (const c of cases) {
    const v = argOf(c.value, c.declared);
    const got = c.declared.startsWith("list[") ? v.map((e) => normScalar(e, elemType(c.declared))) : normScalar(v, c.declared);
    if (JSON.stringify(got) !== JSON.stringify(c.expect)) bad.push(`${c.declared} ${JSON.stringify(c.value)}: got ${JSON.stringify(got)} expected ${JSON.stringify(c.expect)}`);
  }
  if (bad.length) {
    process.stderr.write("[run_module] encoding fixture MISMATCH:\n  " + bad.join("\n  ") + "\n");
    return 1;
  }
  process.stdout.write(`[run_module] encoding fixture OK (${cases.length} cases)\n`);
  return 0;
}

// G3 M0 (3): `globalThis.__wasmNetTwin` counts the glue's settleCall reroutes to the exact JS twin
// (wasm_net.rewire instruments the glue's `__twin = true`); an outcome produced by a reroute is
// tagged `arm: "twin"` so a twin-produced mismatch is attributed to the JS arm, not to WASM.
function tagArm(o, t0) {
  if ((globalThis.__wasmNetTwin || 0) > t0) o.arm = "twin";
  return o;
}

function excName(e) {
  if (e && typeof e.name === "string" && /^[A-Z][A-Za-z]*(Error|Exception|Exit|Interrupt)$/.test(e.name)) return e.name;
  const m = String(e && e.message !== undefined ? e.message : e).match(/([A-Z][A-Za-z]*(?:Error|Exception))/);
  if (m) return m[1];
  return "JSError:" + String(e).slice(0, 80);
}

if (isMainThread && process.argv[2] === "--check-fixture") {
  process.exit(checkFixture(process.argv[3]));
} else if (isMainThread) {
  // argv[4] = the arm MODE: "host" (default; the `glue` arm), "exact" (the `exact` arm: the
  // glue's internal `__pyx$<name>`), "exact-via-public" (its paired control: the public entry).
  const [, , entry, specPath, mode = "host"] = process.argv;
  if (!["host", "exact", "exact-via-public"].includes(mode)) {
    process.stderr.write(`run_module.mjs: unknown mode ${mode}\n`);
    process.exit(2);
  }
  const spec = JSON.parse(readFileSync(specPath, "utf8"));
  const results = await orchestrate(spec, import.meta.url, { entry, specPath, mode });
  process.stdout.write(JSON.stringify(results));
} else {
  const spec = JSON.parse(readFileSync(workerData.specPath, "utf8"));
  const mod = await import(pathToFileURL(workerData.entry).href);
  // B2 (user decision 2026-10-09): this arm is a JS HOST (JSON Numbers in). The host-float rule
  // lives ONLY at the glue's public export; the compiled module's export of a @wasm kernel is the
  // EXACT Python version. So a WASM-routed function is called through `<stem>.glue.js` (what a JS
  // host calls), a JS-only function through the compiled module.
  const gluePath = workerData.entry.replace(/\.js$/, ".glue.js");
  const glueMod = gluePath !== workerData.entry && existsSync(gluePath)
    ? await import(pathToFileURL(gluePath).href) : {};
  // The `exact` arm (B2): the glue's INTERNAL `__pyx$<name>` -- the binding the compiled module
  // exports and compiled importers see -- held to plain CPython. `exact-via-public` is its paired
  // control (the public host-rule `<name>`; integer-valued float rows must go RED).
  const mode = workerData.mode || "host";
  const pick = (name) => {
    const internal = glueMod["__pyx$" + name];
    // #491 rebinding guard. This runner calls the GLUE's kernel entry in preference to the
    // compiled module's `<name>`; that is only the same Python binding while the module still
    // exports the glue's `__pyx$<name>`. A #491 cell (`export let <name>`) rebound at module scope,
    // or an emitter that stops binding the glue's entry, would make the net silently test a
    // function the module no longer exports -- so a mismatch is a loud, distinct outcome.
    if (typeof internal === "function" && name in mod && mod[name] !== internal) {
      return { rebound: true };
    }
    if (mode === "exact") return { fn: typeof internal === "function" ? internal : mod[name] };
    return { fn: typeof glueMod[name] === "function" ? glueMod[name] : mod[name] };
  };
  serve(spec, (name, i) => {
    const f = spec.functions[name];
    const picked = pick(name);
    if (picked.rebound) return { kind: "err", exc: "WasmNetReboundExport" };
    const fn = picked.fn;
    if (typeof fn !== "function") return { kind: "not-exported" };
    const hasArray = f.params.some((ty) => ty.startsWith("Array["));
    if (hasArray) {
      // The typed-array glue arm: build real TypedArrays, call, read the out-buffers back.
      // A wrong-dtype/ndim buffer (the negative-shape rows) makes the glue throw a
      // RangeError -> reroute to the JS twin; whatever it does, it is NEVER a silent
      // wrong-width misread, which array_net asserts.
      const args = f.calls[i].map((a, k) => {
        const ty = f.params[k];
        if (ty.startsWith("Array[")) {
          // A negative-shape probe overrides the buffer dtype: {"__buf__": "float32",
          // "v": [...]} builds a WRONG-dtype buffer for this Array[...] param, so the
          // glue's total check must refuse it (RangeError -> twin reroute), never a
          // silent wrong-width read.
          if (a && !Array.isArray(a) && typeof a === "object" && a.__buf__) {
            return buildTypedArray(a.v, a.__buf__);
          }
          // M2b: a 2-D array crosses as an Array of same-dtype TypedArray rows;
          // 1-D as a flat TypedArray.
          return arrNdim(ty) === 2 ? build2dRows(a, arrDtype(ty)) : buildTypedArray(a, arrDtype(ty));
        }
        return normArg(a, ty);
      });
      const t0 = globalThis.__wasmNetTwin || 0;
      try {
        const r = fn(...args);
        const arrays = {};
        f.params.forEach((ty, k) => {
          if (ty.startsWith("Array[")) {
            arrays[k] = arrNdim(ty) === 2
              ? read2dFlat(args[k], arrDtype(ty))
              : readTypedArray(args[k], arrDtype(ty));
          }
        });
        return tagArm({ kind: "ok", value: normScalar(r, f.ret), arrays }, t0);
      } catch (e) {
        return tagArm({ kind: "err", exc: excName(e) }, t0);
      }
    }
    const jsArgs = f.calls[i].map((a, k) => normArg(a, f.params[k]));
    for (const [src, dst] of f.alias || []) jsArgs[dst] = jsArgs[src]; // the same array object
    const t0 = globalThis.__wasmNetTwin || 0;
    try {
      const r = fn(...jsArgs);
      const lists = {};
      f.params.forEach((ty, k) => {
        if (ty.startsWith("list[")) lists[k] = jsArgs[k].map((e) => normScalar(e, elemType(ty)));
      });
      return tagArm({ kind: "ok", value: normScalar(r, f.ret), lists }, t0);
    } catch (e) {
      return tagArm({ kind: "err", exc: excName(e) }, t0);
    }
  });
}
