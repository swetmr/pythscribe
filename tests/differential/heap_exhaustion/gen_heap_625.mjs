// #625: generated rows for the WASM heap allocator and its JS hosts. Every row is judged against a
// contract computed here, independently of the code under test:
//
//   alloc    the SHIPPED `__alloc` of a module built by `pyths compile` (V8 commits linear memory lazily, so
//            the 4 GiB edge is cheap): every start pointer x every request size whose end lands at, one
//            below and one above HEAP_LIMIT (2**32 - 8) and 2**32. A request returns the old pointer, moves
//            the pointer to the exact end and leaves the memory large enough -- or it fails with the
//            heap-exhausted cause (`__ovf == 4`, a trap) and leaves the pointer where it was.
//   settle   THE settle order (`settle_call.js`, the body the compiler embeds in the fixture's glue; the shim copies
//            are byte-identical to it, `scripts/sync_settle_call.py --check`): every marshal outcome x every call
//            outcome x every `__ovf` value x `__err_code` x twin present/absent, against the order's table.
//   host     the host allocation rule (`__pyAlloc8` -> `__pyAllocRaw`): sizes across the u32 range and past it.
//   shim     the twinless shim's public `call()`: a list argument whose byte size passes 2**32 (CPython's
//            outcome for an allocation that cannot be made is `MemoryError()`), and, with --heavy, a kernel
//            whose allocations together pass 4 GiB (about 4.3 GB of real memory).
//
//   node tests/differential/heap_exhaustion/gen_heap_625.mjs --pyths <pyths> [--fault <name>] [--heavy] [--json]
//
// `--fault` builds the fixture with a `test-faults` pyths (`--test-fault <name>`): the paired negative
// controls `alloc_wrap` / `alloc_no_limit` / `alloc_grow_ignored` must turn rows RED. Exit status 1 iff a
// row differs from the contract (or the space is empty).
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, "..", "..", "..");
const SHIM = path.join(REPO, "pythscribe", "ffi", "list_buffer.mjs");
const HEAP_LIMIT = 2 ** 32 - 8;
const PAGE = 65536;
const MAX_PAGES = 65536;
const OVF_HEAP_EXHAUSTED = 4;

const argv = process.argv.slice(2);
const opt = (k) => { const i = argv.indexOf(k); return i >= 0 ? argv[i + 1] : undefined; };
const PYTHS = path.resolve(opt("--pyths") || process.env.PYTHS_BIN || path.join(REPO, "target", "release", "pyths"));
const FAULT = opt("--fault");
const HEAVY = argv.includes("--heavy");

const FIXTURE = `def checksum(xs: list[int], k: int) -> int:
    t = 0
    for x in xs:
        t += x
    return t + k

def checksum2(xs: list[int], ys: list[int]) -> int:
    t = 0
    for x in xs:
        t += x
    for y in ys:
        t += y
    return t

def rep(n: int, k: int) -> int:
    xs = [7] * n
    i = 0
    while i < k:
        ys = [i] * n
        i += 1
    return xs[0] + xs[n - 1] + len(xs)
`;

function build() {
  const dir = mkdtempSync(path.join(tmpdir(), "heap625-"));
  const ps = path.join(dir, "fx.ps");
  writeFileSync(ps, FIXTURE);
  const args = ["compile", ps];
  if (FAULT) args.push("--test-fault", FAULT);
  execFileSync(PYTHS, args, { cwd: dir, stdio: ["ignore", "pipe", "pipe"] });
  return { dir, wasm: readFileSync(path.join(dir, "fx.wasm")) };
}

const rows = [];
const row = (gen, id, want, got) => rows.push({ gen, id, want, got, ok: JSON.stringify(want) === JSON.stringify(got) });

// ------------------------------------------------------------------------------------------- alloc
function allocModel(s, z, memBytes) {
  const end = s + z;
  if (end > HEAP_LIMIT) return { kind: "exhausted", heap: s };
  if (end > memBytes) {
    const pages = Math.ceil((end - memBytes) / PAGE);
    if (memBytes / PAGE + pages > MAX_PAGES) return { kind: "exhausted", heap: s };
  }
  return { kind: "ok", ptr: s, heap: end };
}

async function allocRows(wasm) {
  const module = await WebAssembly.compile(wasm);
  if (WebAssembly.Module.imports(module).length) throw new Error("the fixture module must import nothing");
  const imports = {};
  const starts = [8, 1 << 20, 2 ** 31 - 8, 2 ** 31, 2 ** 32 - PAGE, 2 ** 32 - 24, 2 ** 32 - 16, HEAP_LIMIT];
  for (const s of starts) {
    const sizes = new Set([0, 1, 7, 8, 16, PAGE, 2 ** 31 - 1, 2 ** 31, 2 ** 32 - 16, 2 ** 32 - 8, 2 ** 32 - 1]);
    for (const end of [HEAP_LIMIT - 1, HEAP_LIMIT, HEAP_LIMIT + 1, 2 ** 32, 2 ** 32 + 8]) {
      if (end >= s && end - s < 2 ** 32) sizes.add(end - s);
    }
    for (const z of [...sizes].sort((a, b) => a - b)) {
      // a fresh instance per row: the memory each row grows is released with it
      const inst = await WebAssembly.instantiate(module, imports);
      const ex = inst.exports;
      ex.__heap_ptr.value = s | 0;
      ex.__ovf.value = 0;
      const want = allocModel(s, z, ex.memory.buffer.byteLength);
      let got;
      try {
        const p = ex.__alloc(z | 0) >>> 0;
        const heap = ex.__heap_ptr.value >>> 0;
        if (ex.__ovf.value !== 0) got = { kind: "returned-with-cause", ovf: ex.__ovf.value };
        else if (heap > ex.memory.buffer.byteLength) got = { kind: "end-past-memory", ptr: p, heap };
        else got = { kind: "ok", ptr: p, heap };
      } catch (e) {
        const heap = ex.__heap_ptr.value >>> 0;
        got = e instanceof WebAssembly.RuntimeError && ex.__ovf.value === OVF_HEAP_EXHAUSTED
          ? { kind: "exhausted", heap }
          : { kind: "trap-without-cause", ovf: ex.__ovf.value, msg: String(e.message) };
      }
      row("alloc", `start=${s} size=${z}`, want, got);
    }
  }
}

// ------------------------------------------------------------------------------------------- settle
// The settle body, imported from the twinless shim copy as a module of its own (the body is not exported by
// the shim): the region between the settle markers, plus the shim's `__check_err` stand-in that records
// the status it was asked to raise.
async function loadSettle(dir) {
  // the body the compiler EMITTED into the fixture's glue (a `--fault` glue-body control applies to it); the
  // shim copies are byte-identical to it (`scripts/sync_settle_call.py --check`)
  // `--settle-from <file>`: a planted mutant of settle_call.js (the mutant table's JS arm), instead of the glue's body
  const shim = readFileSync(opt("--settle-from") || path.join(dir, "fx.glue.js"), "utf8");
  const a = shim.indexOf("// <settleCall:begin>");
  const b = shim.indexOf("// <settleCall:end>");
  if (a < 0 || b < 0) throw new Error("the shim carries no settle body");
  const src = shim.slice(a, b) +
    "\nfunction __check_err(ex) { const c = ex.__err_code.value; ex.__err_code.value = 0; const e = new Error('status ' + c); e.name = 'PyStatus'; throw e; }\n" +
    "export { settleCall, __pyAlloc8, __pyAllocRaw, __pyOvfError, PythsBoundaryFault, PythsHeapExhausted };\n";
  const f = path.join(dir, "settle_body.mjs");
  writeFileSync(f, src);
  return import(pathToFileURL(f).href);
}

const g = (v) => ({ value: v });

// The settle order's table (the comment block of settle_call.js), written out: what one call yields.
function settleModel(m, c, ovf, err, twin, shape) {
  if (m === "boundary" || m === "heap" || m === "trap4") return twin ? "twin" : (m === "boundary" ? "RangeError" : "MemoryError");
  if (m === "other") return "Error";
  if (m === "trap") return "RuntimeError"; // a marshal-phase trap without the cause is not a boundary fault
  if (c === "refuse" && shape.refuse) return "PythscribeRefused";
  if (c === "refuse") return twin ? "twin" : "WasmTrap"; // no `__refuse` global: a bare trap
  if (!shape.err) err = 0; // an EH-free kernel has no `__err_code`
  if (c === "trap4") return twin ? "twin" : "MemoryError";
  if (c === "trap") return twin ? "twin" : "WasmTrap";
  if (c === "jsError") return "TypeError";
  if (ovf) return twin ? "twin" : (ovf === 1 || ovf === 3 ? "OverflowError" : ovf === 2 || ovf === 4 ? "MemoryError" : "OverflowError");
  if (err) return "PyStatus+writeBack";
  return "value+writeBack";
}

async function settleRows(S) {
  // marshal outcomes: ok, a boundary fault, a size refused before the crossing, an allocation the module refused
  // while marshalling (its trap with cause 4), a marshal-phase trap without the cause, any other error
  const marshals = ["ok", "boundary", "heap", "trap4", "trap", "other"];
  const calls = ["ok", "refuse", "trap4", "trap", "jsError"];
  // the status globals a module exports (every access in the body is presence-guarded): all of them, an EH-free
  // kernel (no `__err_code` / `__err_msg`), a kernel with no channel-R site (no `__refuse`)
  const shapes = [{ err: true, refuse: true }, { err: false, refuse: true }, { err: true, refuse: false }];
  for (const shape of shapes) for (const m of marshals) for (const c of calls) for (const ovf of [0, 1, 2, 3, 4, 9]) for (const err of [0, 5]) for (const twin of [false, true]) for (const rcode of [3, 99]) {
    // after a throw the post-call status is never read; but a trap can follow another channel-O cause the kernel
    // set earlier in the call (an i64 overflow flag, then an out-of-bounds trap): only cause 4 is the heap's
    if (c !== "ok" && err) continue;
    if (c !== "ok" && ovf && !(c === "trap" && ovf !== OVF_HEAP_EXHAUSTED)) continue;
    if (rcode !== 3 && c !== "refuse") continue; // the refusal code matters only to a refusal
    if (shape !== shapes[0] && m !== "ok") continue; // the marshal axis is independent of the globals
    const ex = { __ovf: g(7) };
    if (shape.err) { ex.__err_code = g(7); ex.__err_msg = g(7); }
    if (shape.refuse) ex.__refuse = g(7);
    let wrote = false;
    const marshal = () => {
      if (ex.__ovf.value || (ex.__err_code && ex.__err_code.value) || (ex.__refuse && ex.__refuse.value)) throw new Error("the entry clear did not run");
      if (m === "boundary") throw new S.PythsBoundaryFault("x");
      if (m === "heap") throw new S.PythsHeapExhausted();
      if (m === "trap4") { ex.__ovf.value = OVF_HEAP_EXHAUSTED; throw new WebAssembly.RuntimeError("unreachable"); }
      if (m === "trap") throw new WebAssembly.RuntimeError("unreachable");
      if (m === "other") throw new Error("marshal failed");
      return [];
    };
    const callFn = () => {
      if (c === "refuse") { if (ex.__refuse) ex.__refuse.value = rcode; throw new WebAssembly.RuntimeError("unreachable"); }
      if (c === "trap4") { ex.__ovf.value = OVF_HEAP_EXHAUSTED; throw new WebAssembly.RuntimeError("unreachable"); }
      if (c === "trap") { ex.__ovf.value = ovf; throw new WebAssembly.RuntimeError("unreachable"); }
      if (c === "jsError") throw new TypeError("host");
      ex.__ovf.value = ovf;
      if (ex.__err_code) ex.__err_code.value = err;
      return 42;
    };
    let got;
    let e_refuseReason;
    try {
      const r = S.settleCall(ex, marshal, callFn, () => { wrote = true; }, twin ? () => "twin" : undefined);
      got = r === "twin" ? "twin" : r === 42 && wrote ? "value+writeBack" : "value-without-writeBack";
    } catch (e) {
      e_refuseReason = e.refuseReason;
      got = e.name === "PyStatus" ? (wrote ? "PyStatus+writeBack" : "PyStatus-before-writeBack") : e.name;
      if (e.name === "MemoryError" && (e.message !== "" || e.wasmOvf === undefined)) got = "MemoryError-not-CPython's";
    }
    // a heap-exhausted outcome never leaves the cause behind for the next call
    if ((c === "trap4" || m === "heap" || m === "trap4") && ex.__ovf.value === OVF_HEAP_EXHAUSTED) got += "+stale-cause";
    if (e_refuseReason !== undefined && e_refuseReason !== (rcode === 3 ? "output-unrepresentable" : "unknown-reason-99")) got += "+wrong-reason";
    row("settle", `globals=${JSON.stringify(shape)} marshal=${m} call=${c} ovf=${ovf} err=${err} twin=${twin} refuse=${rcode}`, settleModel(m, c, ovf, err, twin, shape), got);
  }
}

// ------------------------------------------------------------------------------------------- host
function hostRows(S) {
  // a fake instance whose `__alloc` records the size it was handed (as the i32 parameter would see it)
  const sizes = [0, 1, 7, 8, 9, 2 ** 31 - 8, 2 ** 31 - 1, 2 ** 31, 2 ** 32 - 16, HEAP_LIMIT - 1, HEAP_LIMIT,
    HEAP_LIMIT + 1, 2 ** 32 - 1, 2 ** 32, 2 ** 32 + 8, 2 ** 53, -1, -8, NaN, Infinity];
  for (const z of sizes) {
    for (const mode of ["ok", "trap4", "trap"]) {
      const ex = { __heap_ptr: g(13), __ovf: g(0), __alloc(n) {
        if (mode === "trap4") { this.__ovf.value = OVF_HEAP_EXHAUSTED; throw new WebAssembly.RuntimeError("unreachable"); }
        if (mode === "trap") throw new WebAssembly.RuntimeError("unreachable");
        this.seen = n | 0; return -8; } };
      const rounded = Number.isInteger(z) && z >= 0 ? z + ((8 - (z % 8)) % 8) : z;
      const fits = Number.isInteger(z) && z >= 0 && rounded <= HEAP_LIMIT;
      // a trap of the module's own `__alloc` propagates raw: settleCall's step 0 (the one status reader) classifies it
      const want = !fits ? "MemoryError" : mode === "ok" ? `ptr=${2 ** 32 - 8} size=${rounded | 0} heap=16` : "RuntimeError";
      let got;
      try {
        const p = S.__pyAlloc8(ex, z);
        got = `ptr=${p} size=${ex.seen} heap=${ex.__heap_ptr.value}`;
      } catch (e) {
        got = e.name === "MemoryError" ? (e instanceof S.PythsBoundaryFault && e.message === "" && e.wasmOvf === 4 ? "MemoryError" : "MemoryError-malformed") : e.name;
      }
      row("host", `size=${z} alloc=${mode}`, want, got);
    }
  }
  // the cause table's twinless object for code 4 is the same class
  const e4 = S.__pyOvfError(4);
  row("host", "pyOvfError(4)", "MemoryError/boundary", e4.name + (e4 instanceof S.PythsBoundaryFault ? "/boundary" : ""));
  const e2 = S.__pyOvfError(2);
  row("host", "pyOvfError(2)", "MemoryError", e2.name);
}

// ------------------------------------------------------------------------------------------- shim
async function shimRows(dir) {
  const shim = await import(pathToFileURL(SHIM).href);
  const kernel = await shim.instantiate(path.join(dir, "fx.wasm"));
  const big = (n) => new Proxy({ length: n }, { get: (t, k) => (k === "length" ? n : 1n) });
  const outcome = (f) => { try { return String(f().value); } catch (e) { return e.name; } };
  // a list argument whose byte size (8 + n * 8) passes 2**32 - 8: refused before a byte crosses
  for (const n of [2 ** 29 - 1, 2 ** 29, 2 ** 29 + 1, 2 ** 30, 2 ** 32]) {
    row("shim", `list[int] length=${n}`, "MemoryError", outcome(() => shim.call(kernel, "checksum", ["list[int]", "int"], [big(n), 0n])));
  }
  // a list whose size crosses, but whose END passes the 32-bit heap because an earlier list took the bottom:
  // the module's own __alloc refuses it (cause 4) before a single element is written
  for (const n of [2 ** 29 - 2, 2 ** 29 - 3]) {
    row("shim", `list[int] after a list, length=${n}`, "MemoryError",
      outcome(() => shim.call(kernel, "checksum2", ["list[int]", "list[int]"], [[1n, 2n, 3n, 4n, 5n, 6n, 7n, 8n, 9n, 10n, 11n, 12n, 13n, 14n, 15n, 16n], big(n)])));
  }
  // the next call on the same instance is exact (no stale cause, the arena reset)
  row("shim", "after: checksum([1,2,3], 4)", "10", outcome(() => shim.call(kernel, "checksum", ["list[int]", "int"], [[1n, 2n, 3n], 4n])));
  if (HEAVY) {
    // CPython: 7 + 7 + n. The allocations together pass 4 GiB inside ONE call.
    const n = 2 ** 25, k = 17;
    row("shim", `rep(${n}, ${k}) [heavy]`, "MemoryError", outcome(() => shim.call(kernel, "rep", ["int", "int"], [BigInt(n), BigInt(k)])));
    row("shim", "after heavy: rep(1000, 3)", String(14 + 1000), outcome(() => shim.call(kernel, "rep", ["int", "int"], [1000n, 3n])));
  }
}

const { dir, wasm } = build();
try {
  await allocRows(wasm);
  const S = await loadSettle(dir);
  await settleRows(S);
  hostRows(S);
  await shimRows(dir);
} finally {
  rmSync(dir, { recursive: true, force: true });
}
const per = {};
for (const r of rows) { per[r.gen] ??= { rows: 0, red: 0 }; per[r.gen].rows++; if (!r.ok) per[r.gen].red++; }
const red = rows.filter((r) => !r.ok);
if (argv.includes("--json")) console.log(JSON.stringify({ fault: FAULT ?? null, per, red }, null, 1));
else {
  for (const r of red.slice(0, 40)) console.log(`RED ${r.gen} ${r.id}: want ${JSON.stringify(r.want)} got ${JSON.stringify(r.got)}`);
  console.log(`[heap625] fault=${FAULT ?? "none"} rows ${rows.length} red ${red.length} ` + Object.entries(per).map(([k, v]) => `${k}=${v.rows}/${v.red}`).join(" "));
}
process.exit(rows.length === 0 || red.length ? 1 : 0);
