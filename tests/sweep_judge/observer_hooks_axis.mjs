// THE axis of the V8 recorder's whitelist CHECKER itself (round 3, RCA_diffkit.md R3-M4): every construct the scope
// analysis resolves, and every program-level rule, planted into the shipped recorder with the verdict it must give.
// Usage: node --expose-internals observer_hooks_axis.mjs <v8_observe.mjs> -> {cell: {want, got, ok}} on stdout.
// `test_sweep_judge.py::test_the_v8_whitelist_checker_axis` requires every cell ok; run under NODE_V8_COVERAGE, it is
// also the checker's whole-function coverage (with the shipped recorder and the planted hook mutants).
//   want "GREEN"        -> violations(src) == []
//   want "RED:<text>"   -> some violation contains <text>
import { readFileSync } from "node:fs";
import { violations } from "./observer_hooks.mjs";

const SRC = readFileSync(process.argv[2], "utf8");
const OBS = "export function observe(v) {\n  const t = typeof v;\n";
const at = (body) => [OBS, OBS + body];
export const CELLS = {
  // ---- scope resolution: a local of a trusted spelling, through every binding form, is NOT the trusted binding
  "an object-destructured local spelled isProxy": [at("  const { isProxy } = { isProxy: v };\n  isProxy();\n"), "RED:ObjectPattern (H3)"],
  "an array-destructured local with a hole spelled hasOwn": [at("  const [, hasOwn] = [1, v];\n  hasOwn();\n"), "RED:ArrayPattern (H3)"],
  "a defaulted / rest array pattern": [at("  const [a0 = 1, ...ReflectApply] = [];\n  ReflectApply();\n"), "RED:RestElement (H3)"],
  "a destructuring store": [at("  let q0;\n  ({ q0 } = v);\n"), "RED:a destructuring store (H3)"],
  "a for-of local spelled isProxy": [at("  for (const isProxy of [v]) isProxy();\n"), "RED:ForOfStatement (H3)"],
  "a for-in over the value into an outer let": [at("  let k0;\n  for (k0 in v) k0 = 1;\n"), "RED:ForInStatement (H3)"],
  "a var without an initializer, then the value": [at("  var z0;\n  z0 = v;\n  if (t === \"x\") z0.x;\n"), "RED:a member access of something that is not the recorder's own object (H2)"],
  "a var hoisted out of a block shadows an observer function": [["    if (c !== c) break;", "    if (c !== c) break;\n    { var hex4 = s; }"], "RED:a call whose callee does not resolve"],
  "a named function expression spelled isProxy": [at("  const g0 = function isProxy() {};\n"), "RED:a nested function (H3)"],
  "a catch parameter destructured": [at("  try { t0(); } catch ({ message }) { }\n"), "RED:ObjectPattern (H3)"],
  "a catch parameter spelled ownDesc": [at("  try { } catch (ownDesc) { ownDesc(); }\n"), "RED:a call whose callee does not resolve"],
  "a switch-case let spelled getProto": [at("  switch (t) { case \"x\": { const getProto = v; getProto(); } }\n"), "RED:a call whose callee does not resolve"],
  "a block-scoped function declaration spelled isProxy": [at("  { function isProxy() {} isProxy(); }\n"), "RED:a nested function (H3)"],
  "a destructuring parameter with a default": [["export function hex4(c) {", "export function hex4(c, [, q1 = 1] = [], { r1 } = {}, ...rest1) {"], "RED:ArrayPattern (H3)"],
  "a computed object-literal key from the value": [at("  const o0 = { [v]: 1 };\n"), "RED:a computed object-literal key"],
  "an update of a member": [at("  if (t === \"x\") f64[0]++;\n"), "RED:on an operand that is not provably primitive (H4)"],
  "a call through a comma expression": [at("  const q2 = (0, bitsOf)(1) + \"\";\n"), "RED:a call whose callee does not resolve"],
  "a loose comparison inside arithmetic": [at("  const q5 = (t == \"x\") + 1;\n"), "RED:the `==` operator (H3)"],
  "an unbound non-primitive global in arithmetic": [at("  const q3 = Math + 1;\n"), "RED:the coercive `+`"],
  // ---- every per-function rule, by its own message
  "a call of the recorder's own module object": [at("  if (t === \"x\") f64();\n"), "RED:a call of a module object (H1)"],
  "Reflect.apply with a non-literal argument list": [at("  if (t === \"x\") ReflectApply(BigIntToString, 1n, v);\n"), "RED:argument list is not an array literal"],
  "StringOf outside primText": [at("  if (t === \"x\") StringOf(1);\n"), "RED:String() outside primText (H1)"],
  "a spread argument": [at("  if (t === \"x\") bitsOf(...[1]);\n"), "RED:a spread argument (H3)"],
  "a delete": [at("  if (t === \"x\") delete f64[0];\n"), "RED:delete (H3)"],
  "a member store on a literal": [at("  if (t === \"x\") ({}).x = 1;\n"), "RED:a member store (H3)"],
  "a typed-array store at another index": [at("  if (t === \"x\") f64[1] = 0;\n"), "RED:a member store (H3)"],
  "a store to a module binding": [at("  if (t === \"x\") MAX_CHAIN = 1;\n"), "RED:a store to a module / global binding (H3)"],
  "a compound assignment of the value": [at("  let w1 = v;\n  w1 += 1;\n"), "RED:the coercive `+=`"],
  "a sibling declarator using a const before its guard": [["    const k = ks[i];\n", "    const k = ks[i], k2 = k + \"\";\n"], "RED:the coercive `+`"],
  // ---- the paired GREENs: primitive forms the checker must accept (no false positive)
  "primitive locals: unary, logical, compound, undefined, an uninitialized let": [at(
    "  let i0 = 0;\n  let u0;\n  const u1 = undefined;\n  i0 += 1;\n  const q4 = -i0 + ~i0 + +i0 + (i0 || 1) + (u0 === u1 ? 1 : 2);\n"), "GREEN"],
  "a labeled loop and a switch with a case-local": [at("  lbl: for (let j0 = 0; j0 < 2; j0++) { switch (j0) { case 1: { const s0 = j0 + 1; if (s0 === 2) break lbl; } } }\n"), "GREEN"],
  "the object/function refutation guard in the other order": [['if (x !== null && (typeof x === "object" || typeof x === "function")) throw',
    'if (x !== null && (typeof x === "function" || typeof x === "object")) throw'], "GREEN"],
  "a guard whose throw is in a block": [['  if (typeof n !== "number") throw "bitsOf: not a primitive number";',
    '  if (typeof n !== "number") { throw "bitsOf: not a primitive number"; }'], "GREEN"],
  "an export specifier at module level": [["globalThis.__sweepJudgeFloat", "export { observe as observeAlias };\nglobalThis.__sweepJudgeFloat"], "GREEN"],
  // ---- program-level rules
  "a captured intrinsic missing": [["const ownKeys = Reflect.ownKeys;\n", ""], "RED:ownKeys is not a module const"],
  "isProxy missing": [["const isProxy = (typeof process", "const isProxyX = (typeof process"], "RED:isProxy is not a module const"],
  "isProxy with another initializer": [['.types.isProxy : null;', '.types.isProxy : (x0) => false;'], "RED:isProxy is not a module const"],
  "the brand registry missing": [['const BRAND_GETTERS = ["get __pyfloat__() { return true; }"];\n', ""], "RED:BRAND_GETTERS is not a module const"],
  "the brand registry not a string-literal array": [['const BRAND_GETTERS = ["get __pyfloat__() { return true; }"];', "const BRAND_GETTERS = [String(1)];"], "RED:BRAND_GETTERS is not a module const"],
  "an observer function missing": [["export function hex4(c) {", "export function hex4X(c) {"], "RED:hex4: not a module-level function declaration"],
  "an observer function reassigned": [["globalThis.__sweepJudgeFloat", "hex4 = null;\nglobalThis.__sweepJudgeFloat"], "RED:a module function that is reassigned"],
  "the install missing": [["globalThis.__sweepJudgeObserve = (v) => writeRecord(observe(v));\n", ""], "RED:installed 0 times"],
  "the install doubled": [["globalThis.__sweepJudgeObserve = (v) => writeRecord(observe(v));\n",
    "globalThis.__sweepJudgeObserve = (v) => writeRecord(observe(v));\nglobalThis.__sweepJudgeObserve = (v) => writeRecord(observe(v));\n"], "RED:installed 2 times"],
  // ---- R4-3: the captured stdout, the lane's printer install, nothing else on globalThis, the writer's own rules
  "the stdout write captured live": [["const StdoutWrite = Stdout !== null ? Stdout.write : null;",
    "const StdoutWrite = Stdout !== null ? process.stdout.write : null;"], "RED:StdoutWrite is not a module const"],
  "the stdout object missing": [["const Stdout = (typeof process", "const StdoutX = (typeof process"], "RED:Stdout is not a module const"],
  "the lane printer installed another way": [["globalThis.__sweepJudgeEmit = (cid, o) => emitLine(cid, o);",
    "globalThis.__sweepJudgeEmit = (cid, o) => emit(o);"], "RED:__sweepJudgeEmit is not installed as"],
  "the lane printer missing": [["globalThis.__sweepJudgeEmit = (cid, o) => emitLine(cid, o);\n", ""], "RED:__sweepJudgeEmit is installed 0 times"],
  "another install on globalThis": [["globalThis.__sweepJudgeFloat", "globalThis.__sweepJudgeJSON = 1;\nglobalThis.__sweepJudgeFloat"],
    "RED:an install on globalThis that is not one of"],
  "a computed install on globalThis": [["globalThis.__sweepJudgeFloat", "globalThis[\"x\"] = 1;\nglobalThis.__sweepJudgeFloat"],
    "RED:an install on globalThis that is not one of"],
  "the writer reads an element by a getter": [["    else out = out + writeValue(e.value);", "    else out = out + writeValue(a[i]);"],
    "RED:a member access of something that is not the recorder's own object (H2)"],
  "the writer applies a live write": [["  ReflectApply(StdoutWrite, Stdout, [line]);\n}\n\n// the JS codegen",
    "  ReflectApply(Stdout.write, Stdout, [line]);\n}\n\n// the JS codegen"], "RED:Reflect.apply of something that is not a captured intrinsic method"],
  "the writer coerces an id": [["  const line = cid + \"\\t\" + writeValue(o) + \"\\n\";", "  const line = o + \"\\t\" + writeValue(o) + \"\\n\";"],
    "RED:the coercive `+`"],
  "an import": [["const f64 = new Float64Array(1);", "import { readFileSync as rf0 } from \"node:fs\";\nconst f64 = new Float64Array(1);"], "RED:an import"],
};

const out = {};
for (const [name, [[a, b], want]] of Object.entries(CELLS)) {
  const n = SRC.split(a).length - 1;
  if (n !== 1) { out[name] = { want, got: [`ANCHOR occurs ${n} times`], ok: false }; continue; }
  let got;
  try { got = violations(SRC.replace(a, b)); } catch (e) { got = [`THREW ${e && e.message}`]; }
  const ok = want === "GREEN" ? got.length === 0 : got.some((x) => x.includes(want.slice(4)));
  out[name] = { want, got: got.slice(0, 3), ok };
}
process.stdout.write(JSON.stringify(out));
