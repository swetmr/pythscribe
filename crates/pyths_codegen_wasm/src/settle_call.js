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
