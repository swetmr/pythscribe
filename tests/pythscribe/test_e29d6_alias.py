"""An argument whose data views the called kernel's own linear memory is refused by key, before anything runs.

The JS shim (`list_buffer.mjs`: the pip node lane, the Streamlit component, the Gradio frontend, and the built Gradio
chunk) marshals a call's list and Array arguments into the kernel's linear memory. The v0.2.10 contract: a list or
Array argument, or a row of a 2-D Array argument (or a row the write-back re-reads), whose buffer is the kernel's
memory buffer (now, or before a growth) is refused with a `RangeError` keyed `arg-aliases-linear-memory` that names the
argument; the refusal comes before the call allocates anything, before the kernel runs and before any caller code
past the refusal point (a top-level argument: before any caller code at all; a row: after the getter that produced
it, before the next). Every other argument behaves as on main.

The generator (`plan()`): kernel tuple (the parameter kinds, `F` list[float], `A` Array[float64], `M`
Array[float64, 2]) x the target argument and its nesting (top level; row 0, a middle row, the last row) x where the
target's data lives (the JS heap; ANOTHER instance's memory; this memory far above the heap; this memory at the heap
pointer, where the call's blocks land; this memory before a growth, so the view is of an older buffer) x caller code
(none; a hook just before the target, just after it, or on the target itself) x what the hook does (nothing; a nested
call on the same instance; a nested call that grows memory) x host. Two more families: the write-back (a row the
write-back re-reads becomes a view of this memory) and the setter family (the reviewer's round-5 witness 1: a nested
call made by an earlier argument's getter writes back into a list whose setter writes into the target), plus the
reviewer's round-5 witness 2 and their non-aliasing variants.

Every case is observed three times: CPython 3.14.7 (the kernel source run over the values each argument holds at its
turn; `sweep_judge.observe`), the base's shim (`_old_shims.BASE`) and head's shim (each through `v8_observe.mjs`'s raw records), and
judged by `_e29d6_judge.judge`. Every observation is written to `plans/e29d6_observations/<host>.jsonl.gz` (with
`E29D6_RECORD=1`; gzip); `plans/e29d6_headline.py` derives the evidence headline from those files alone.

Paired controls: the judge's planted type change (an int observation turned into a str) and message change (one
character after the 200th) are RED; the shim with the aliasing test removed is RED (`MUTANTS6`).
"""
from __future__ import annotations

import gzip
import json
import os
import struct
import subprocess
from pathlib import Path

import pytest

import _e29d6_judge as JD
from conftest import gate, gate_node
from _old_shims import BASE, shims_at
from test_e29d_growth import ROOT, SHIMS, chunk_path, export_names

J = JD.J
HOSTS = [*SHIMS, "gradio-chunk"]
# where a recorded run writes (each round's evidence keeps its own records)
OBS_DIR = Path(os.environ["E29D6_OBS_DIR"]) if os.environ.get("E29D6_OBS_DIR") else ROOT / "plans" / "e29d6_observations"
OBSERVER = ROOT / "tests" / "sweep_judge" / "v8_observe.mjs"
MOD, MUL = 2147483647, 1000003
TYPE = {"F": "list[float]", "A": "Array[float64]", "M": "Array[float64, 2]"}
TUPLES = ["F", "A", "M", "FM", "MF", "AM", "MA", "MM", "FA", "AF", "FF"]
N1 = 5  # a list / 1-D Array
NR, NC = 4, 3  # a 2-D Array: four rows, so a target row has rows before and after it
GROW = 200000  # elements of the nested call that grows memory (1.6 MB)
CARRIERS = ["js", "other", "mem-far", "mem-heap", "old", "mem-dv", "js-dv", "js-spoof"]
ALIASING = {"mem-far", "mem-heap", "old", "mem-dv"}
# what a hook does: nothing; a nested call on the called kernel's instance (small, or one that grows its memory); the
# same on ANOTHER instance of the module (whose arena the "other" carrier's views lie in)
ACTS = ["count", "nested", "grow", "nested-other", "grow-other"]


def _module(host: str) -> Path:
    return chunk_path() if host == "gradio-chunk" else SHIMS[host]


# ------------------------------------------------------------------------------------------- the kernels
def _hash(kind: str, x: str) -> list[str]:
    if kind == "M":
        return [f"    for i in range(len({x})):", f"        for j in range({x}.shape[1]):",
                f"            h = (h * {MUL} + int({x}[i, j] * 2.0)) % {MOD}"]
    return [f"    for k in range(len({x})):", f"        h = (h * {MUL} + int({x}[k] * 2.0)) % {MOD}"]


def kernels_source() -> str:
    """`h_<T>` hashes every element of every argument in order; `m_<T>` does the same, then scales its LAST argument
    in place (the module's `exports` row writes that argument back)."""
    out = ["from pythscribe import wasm, Array, float64", ""]
    for t in TUPLES:
        params = ", ".join(f"x{j}: {TYPE[k]}" for j, k in enumerate(t))
        for mut in (False, True):
            out += ["", "@wasm", f"def {'m' if mut else 'h'}_{t}({params}) -> int:", "    h = 7"]
            for j, k in enumerate(t):
                out += _hash(k, f"x{j}")
                out.append(f"    h = (h * {MUL} + {11 + j}) % {MOD}")
            if mut:
                x = f"x{len(t) - 1}"
                if t[-1] == "M":
                    out += [f"    for i in range(len({x})):", f"        for j in range({x}.shape[1]):",
                            f"            {x}[i, j] = {x}[i, j] * 1.5"]
                else:
                    out += [f"    for i in range(len({x})):", f"        {x}[i] = {x}[i] * 1.5"]
            out += ["    return h", ""]
    return "\n".join(out)


def _oracle_ns() -> dict:
    ns: dict = {}
    src = kernels_source().replace("from pythscribe import wasm, Array, float64",
                                   "def wasm(f):\n    return f\n\n\nclass Array:\n    __class_getitem__ = classmethod("
                                   "lambda c, k: c)\n\n\nfloat64 = float")
    exec(compile(src, "<e29d6 kernels>", "exec"), ns)  # noqa: S102 -- the test's own kernel source, on CPython
    return ns


# ------------------------------------------------------------------------------------------- the generator
def vals(n: int, seed: int) -> list[float]:
    return [((k * 7 + seed) % 50) * 0.5 for k in range(n)]


def _shape(kind: str, big: bool = False):
    if kind == "M":
        return [2, GROW // 2] if big else [NR, NC]
    return GROW if big else N1


def _positions(t: str) -> list[tuple]:
    """Every hookable read of a tuple's arguments, in CPython's order: a list's middle element, an Array's
    `constructor` (read by the dtype check), each row of a 2-D Array."""
    out = []
    for j, k in enumerate(t):
        if k == "F":
            out.append((j, 2))
        elif k == "A":
            out.append((j, "ctor"))
        else:
            out += [(j, r) for r in range(NR)]
    return out


def _order(pos: tuple) -> tuple:
    j, r = pos
    return (j, -1 if r == "ctor" else r)


def _nested_args(t: str, big: bool) -> list[dict]:
    """The nested call's arguments (the same kernel, so the same linear memory): JS-heap values; `big` makes its first
    argument large enough that the call grows memory."""
    return [{"kind": k, "shape": _shape(k, big and j == 0), "seed": 40 + j} for j, k in enumerate(t)]


def plan_marshal() -> list[dict]:
    cases = []
    for t in TUPLES:
        for tj, tk in enumerate(t):
            for nest in (["top"] if tk != "M" else [0, NR // 2, NR - 1]):
                # a DataView is no list (a list's elements are read through it): only the aliasing one is generated
                cars = (["js-plain", "js-ta", *[x for x in CARRIERS[1:] if x not in ("js-dv", "js-spoof")]] if tk == "F"
                        else [x for x in CARRIERS if x != "js-spoof"] if tk == "A" else CARRIERS)
                for car in cars:
                    # the target's own hookable read: a plain list's element, an Array's `constructor`, the row's
                    # getter (a list that is a TypedArray has none)
                    if tk == "F":
                        own = (tj, 2) if car == "js-plain" else None
                    elif tk == "A":
                        own = (tj, "ctor")
                    else:
                        own = (tj, nest)
                    tord = (tj, -2) if nest == "top" else (tj, nest)
                    pos = [p for p in _positions(t) if p[0] != tj or (tk == "M" and p != own)]
                    before = [p for p in pos if _order(p) < tord]
                    after = [p for p in pos if _order(p) > tord]
                    hooks = [None]
                    for where, ps in (("before", before[-1:]), ("after", after[:1]), ("self", [own] if own else [])):
                        for p in ps:
                            for act in ACTS:
                                # a call on the other instance before the target's read overwrites (or detaches) the
                                # bytes an "other" target views: its value at its turn is then what that call left,
                                # which this oracle does not model; after the read it must not reach the target
                                if act.endswith("-other") and where != "after":
                                    continue
                                hooks.append({"pos": list(p), "act": act, "where": where})
                    for h in hooks:
                        cases.append(_case(t, "h_" + t, tj, nest, car, h))
    return cases


def _case(t: str, fn: str, tj: int, nest, car: str, hook: dict | None, **more) -> dict:
    args = []
    for j, k in enumerate(t):
        a = {"kind": k, "shape": _shape(k), "seed": 3 + 5 * j}
        if j == tj:
            if k == "M":
                a["rows"] = ["js"] * NR
                a["rows"][nest] = car
            else:
                a["carrier"] = car
        else:
            a["carrier"] = "js-plain" if k == "F" else "js"
            if k == "M":
                a["rows"] = ["js"] * NR
        args.append(a)
    alias = car in ALIASING
    where = f"param {tj}" if nest == "top" else f"param {tj} row {nest}"
    c = {"family": more.pop("family", "marshal"), "t": t, "fn": fn, "types": [TYPE[k] for k in t], "args": args,
         "target": [tj, nest], "carrier": car, "hook": hook, "alias": alias, "alias_where": where,
         "expect_kernel_calls": 0, "wb": None}
    if hook is not None:
        p = tuple(hook["pos"])
        # after the refusal point: a top-level target is refused before any caller code; a row after its own getter
        hook["after_refusal"] = (nest == "top") or _order(p) > (tj, nest)
        if hook["act"] != "count":
            hook["nested"] = _nested_args(t, hook["act"].startswith("grow"))
    c.update(more)
    return c


def plan_writeback() -> list[dict]:
    """`m_M`: the write-back re-reads the 2-D out-argument's rows. A row's getter returns the caller's JS-heap row
    during the marshal and, once the kernel ran, the same row, or a view of this memory (the write-back must refuse it
    before writing it, and write nothing into linear memory)."""
    cases = []
    for r in (0, NR // 2, NR - 1):
        for second in ("same", "mem-far", "old"):
            c = _case("M", "m_M", 0, r, "js", {"pos": [0, r], "act": "count", "where": "self"}, family="writeback")
            c["wb"] = second
            c["alias"] = second != "same"
            c["expect_kernel_calls"] = 1
            c["hook"]["after_refusal"] = False
            cases.append(c)
    return cases


def plan_setter() -> list[dict]:
    """The reviewer's round-5 witness 1 and its family: `m_FF(x0, x1)`; x0's element 2 getter makes a nested call
    `m_FF(small, out)`; `out` is a plain list whose element-0 setter (run by the nested call's write-back) writes the
    value into the outer x1[0]. x1 is the target: a view of this memory (refused by key before the getter runs), a
    JS-heap TypedArray, a plain list, or another instance's memory."""
    cases = []
    for car in ("mem-far", "mem-heap", "js-ta", "js-plain", "other"):
        for act in ("setter", "setter-grow"):
            c = _case("FF", "m_FF", 1, "top", car, {"pos": [0, 2], "act": act, "where": "before"}, family="setter")
            c["hook"]["after_refusal"] = True
            c["hook"]["nested"] = _nested_args("FF", act == "setter-grow")
            cases.append(c)
    return cases


def plan_witness() -> list[dict]:
    """The reviewer's round-5 witness 2: `[Float64Array([3, -2, 3, -2]), row]` with `row` a view of this memory just
    past the heap pointer (row 0's block lands over it), and its non-aliasing variant (the row on the JS heap)."""
    cases = []
    for car in ("mem-heap", "js", "other"):
        c = _case("M", "h_M", 0, 1, car, None, family="witness2")
        c["args"][0]["shape"] = [2, 4]
        c["args"][0]["rows"] = ["js", car]
        c["args"][0]["fixed"] = [[3, -2, 3, -2], [6, -4, 6, -4]]
        cases.append(c)
    return cases


def plan() -> list[dict]:
    cases = plan_marshal() + plan_writeback() + plan_setter() + plan_witness()
    for i, c in enumerate(cases):
        c["id"] = i
    return cases


# ------------------------------------------------------------------------------------------- the JS executor
RUNNER6 = r'''// The aliasing generator's JS executor (tests/pythscribe/test_e29d6_alias.py plans; _e29d6_judge.py judges).
//   node e29d6_runner.mjs <shim module> <names json> <plan json> <out path> <v8_observe.mjs>
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const [, , modPath, namesJson, planPath, outPath, observerPath] = process.argv;
const P = JSON.parse(readFileSync(planPath, "utf8"));
const ns = await import(pathToFileURL(modPath).href);
const OB = await import(pathToFileURL(observerPath).href);
const N = JSON.parse(namesJson);
const ffi = { call: ns[N.call], instantiate: ns[N.instantiate] };
const mods = new Map();
const modOf = async (fn) => { if (!mods.has(fn)) mods.set(fn, await WebAssembly.compile(readFileSync(`${P.art}/${fn}/${fn}.wasm`))); return mods.get(fn); };
const valsOf = (n, seed) => { const o = new Array(n); for (let k = 0; k < n; k++) o[k] = ((k * 7 + seed) % 50) * 0.5; return o; };
const al8 = (x) => (x + 7) & ~7;
const f1 = new Float64Array(1), u1 = new BigUint64Array(f1.buffer);
const bitsOf = (x) => { f1[0] = x; return u1[0].toString(16).padStart(16, "0"); };
const ownData = (e, k) => { if (e === null || typeof e !== "object") return null; const d = Object.getOwnPropertyDescriptor(e, k); return d && "value" in d && typeof d.value === "string" ? d.value : null; };
const out = [];
for (const c of P.cases) {
  const kernel = await ffi.instantiate(await modOf(c.fn));
  const other = await ffi.instantiate(await modOf(c.fn)); // another instance: its memory is not the called kernel's
  const real = kernel.exports;
  let depth = 0, inCall = false, outerAllocs = 0, kernelCalls = 0, kernelRan = false;
  const exw = { ...real };
  exw.__alloc = (n) => { if (inCall && depth === 0) outerAllocs++; return real.__alloc(n); };
  exw[c.fn] = function (...a) { if (inCall && depth === 0) { kernelCalls++; kernelRan = true; } return real[c.fn](...a); };
  const kw = { ...kernel, exports: exw };
  // room: one page above everything for the "far" views
  real.memory.grow(1);
  const hp = al8(real.__heap_ptr.value);
  const far = real.memory.buffer.byteLength - 4096;
  let farUsed = 0;
  const regions = []; // [offset, bytes] of every view of this memory the case made (the proof reads them)
  const memView = (vals, at) => { const v = new Float64Array(real.memory.buffer, at, vals.length); v.set(vals); regions.push([at, vals.length * 8]); return v; };
  // at the other instance's arena base: where a call on that instance allocates
  const otherView = (vals) => { const v = new Float64Array(other.exports.memory.buffer, al8(other.exports.__heap_ptr.value), vals.length); v.set(vals); return v; };
  let pendingOld = false;
  const make = (car, vals, heapAt) => {
    if (car === "js-plain") return vals.slice();
    if (car === "js" || car === "js-ta") return Float64Array.from(vals);
    if (car === "other") return otherView(vals);
    if (car === "mem-heap") return memView(vals, heapAt);
    if (car === "js-spoof") { const v = Float64Array.from(vals); Object.defineProperty(v, "constructor", { value: Int32Array }); return v; } // a row that claims another class
    if (car === "js-dv") { const dv = new DataView(new ArrayBuffer(vals.length * 8)); vals.forEach((x, k) => dv.setFloat64(k * 8, x, true)); return dv; }
    if (car === "mem-dv") { const at = far + farUsed; farUsed += al8(vals.length * 8) + 64; memView(vals, at); return new DataView(real.memory.buffer, at, vals.length * 8); }
    const at = far + farUsed; farUsed += al8(vals.length * 8) + 64;
    const v = memView(vals, at);
    if (car === "old") pendingOld = true;
    return v;
  };
  const build = (args, mine) => args.map((a, j) => {
    if (a.kind === "M") {
      const [nr, nc] = a.shape;
      const rows = [];
      for (let r = 0; r < nr; r++) {
        const v = a.fixed ? a.fixed[r].slice() : valsOf(nc, a.seed + 101 * r);
        rows.push(mine ? make(a.rows[r], v, hp + 8 + r * 0) : Float64Array.from(v));
      }
      return rows;
    }
    const v = valsOf(a.shape, a.seed);
    if (!mine) return a.kind === "F" ? v : Float64Array.from(v);
    return make(a.carrier, v, hp + 8);
  });
  const objs = build(c.args, true);
  if (pendingOld) real.memory.grow(1); // every "old" view now views an older buffer of this memory
  const rec = { id: c.id, hookRuns: 0, inner: [], after: null };
  let snap = null, snapPages = 0;
  const takeSnap = () => {
    snap = regions.map(([at, n]) => Array.from(new Uint8Array(real.memory.buffer, at, n)).join(","));
    snapPages = real.memory.buffer.byteLength >> 16;
  };
  const nestedCall = (args, on) => {
    depth++;
    try {
      const r = ffi.call(on || kw, c.fn, c.types, args, { returnType: "int" });
      rec.inner.push(OB.observe(r.value));
    } catch (e) { rec.inner.push(OB.observeError(e)); }
    finally { depth--; }
  };
  let hooksAfterRefusal = 0;
  const h = c.hook;
  if (h !== null) {
    const [hj, hr] = h.pos;
    const hookRun = () => {
      rec.hookRuns++;
      if (h.after_refusal) hooksAfterRefusal++;
      if (rec.hookRuns !== 1) return;
      if (h.act === "nested" || h.act === "grow") nestedCall(build(h.nested, false));
      else if (h.act === "nested-other" || h.act === "grow-other") nestedCall(build(h.nested, false), other);
      else if (h.act === "setter" || h.act === "setter-grow") {
        // the nested call writes back into `outList`, whose element-0 setter writes into the outer x1[0]
        const nargs = build(h.nested, false);
        const outList = nargs[1];
        let held = outList[0];
        Object.defineProperty(outList, 0, { get() { return held; }, set(v) { held = v; const t = objs[1]; t[0] = v; }, enumerable: true, configurable: true });
        nestedCall(nargs);
      }
      takeSnap();
    };
    const o = objs[hj];
    if (c.family === "writeback") {
      const row = o[hr];
      const second = c.wb === "same" ? row : (() => { const v = make(c.wb === "old" ? "mem-far" : c.wb, Array.from(row), 0); if (c.wb === "old") real.memory.grow(1); return v; });
      let made = null;
      Object.defineProperty(o, hr, { get() { if (!kernelRan) { hookRun(); return row; } if (second === row) return row; if (made === null) { made = second(); takeSnap(); } return made; }, enumerable: true, configurable: true });
    } else if (hr === "ctor") {
      Object.defineProperty(o, "constructor", { get() { hookRun(); return Float64Array; }, configurable: true });
    } else {
      const v0 = o[hr];
      Object.defineProperty(o, hr, { get() { hookRun(); return v0; }, enumerable: true, configurable: true });
    }
  }
  takeSnap();
  inCall = true;
  try {
    const r = ffi.call(kw, c.fn, c.types, objs, { returnType: "int" });
    rec.raw = OB.observe(r.value);
  } catch (e) {
    rec.raw = OB.observeError(e);
    rec.finding = ownData(e, "finding");
    rec.key = ownData(e, "key");
  }
  inCall = false;
  if (c.fn.startsWith("m_")) {
    const last = objs[objs.length - 1];
    const rows = c.args[c.args.length - 1].kind === "M" ? last : [last];
    rec.after = rows.map((row) => { const n = ArrayBuffer.isView(row) ? row.length : row.length; const o = []; for (let k = 0; k < n; k++) { const x = row[k]; o.push(typeof x === "number" ? bitsOf(x) : String(typeof x)); } return o; });
  }
  const now = regions.map(([at, n]) => Array.from(new Uint8Array(real.memory.buffer, at, n)).join(","));
  rec.proof = { outerAllocs, kernelCalls, hooksAfter: hooksAfterRefusal,
    bytesSame: now.every((x, k) => x === snap[k]), callGrew: (real.memory.buffer.byteLength >> 16) > snapPages };
  out.push(rec);
}
if (P.edges) {
  // the arms no argument reaches: a kernel instantiated from a file path; a module that exports no memory (its custom
  // sections only); a call on a kernel with no memory (scalars only)
  const edges = {};
  const viaPath = async (src) => {
    try { return OB.observe(ffi.call(await ffi.instantiate(src), "h_F", ["list[float]"], [[1.5, 2.5]], { returnType: "int" }).value); }
    catch (e) { return OB.observeError(e); }
  };
  edges.fromPath = await viaPath(`${P.art}/h_F/h_F.wasm`);
  edges.fromUrl = await viaPath(pathToFileURL(`${P.art}/h_F/h_F.wasm`).href);
  try { await ffi.instantiate(42); edges.badSource = OB.observe(null); } catch (e) { edges.badSource = OB.observeError(e); }
  // a browser host (no `process`): a URL is fetched, streamed when the realm can, else as bytes
  {
    const proc = globalThis.process, cs = WebAssembly.compileStreaming, fe = globalThis.fetch;
    const url = pathToFileURL(`${P.art}/h_F/h_F.wasm`).href;
    const bytes0 = readFileSync(`${P.art}/h_F/h_F.wasm`);
    globalThis.fetch = async (u) => new Response(bytes0, { headers: { "content-type": "application/wasm" } });
    try {
      globalThis.process = undefined;
      edges.browserStreaming = await viaPath(url);
      WebAssembly.compileStreaming = undefined;
      edges.browserBytes = await viaPath(url);
    } finally { globalThis.process = proc; WebAssembly.compileStreaming = cs; globalThis.fetch = fe; }
  }
  const bytes = readFileSync(`${P.art}/h_F/h_F.wasm`);
  const parts = [Uint8Array.from([0, 97, 115, 109, 1, 0, 0, 0])];
  for (let i = 8; i < bytes.length;) {
    const id = bytes[i]; let j = i + 1, n = 0, sh = 0, b;
    do { b = bytes[j++]; n |= (b & 127) << sh; sh += 7; } while (b & 128);
    if (id === 0) parts.push(bytes.subarray(i, j + n));
    i = j + n;
  }
  const noMem = await ffi.instantiate(Buffer.concat(parts));
  edges.noMemory = OB.observe(noMem.exports.memory === undefined);
  try { edges.scalarNoMemory = OB.observe(ffi.call({ exports: { f: (x) => x + 1n }, rows: null }, "f", ["int"], [6], { returnType: "int" }).value); }
  catch (e) { edges.scalarNoMemory = OB.observeError(e); }
  writeFileSync(outPath + ".edges.json", OB.writeValue(edges));
}
let text = "[";
for (let k = 0; k < out.length; k++) { if (k) text += ","; text += OB.writeValue(out[k]); }
writeFileSync(outPath, text + "]");
'''


def run6(node: str, d: Path, module: Path, cases: list[dict], tag: str, env=None, edges=False) -> list[dict]:
    plan_p = d / f"plan6_{tag}.json"
    outp = d / f"out6_{tag}.json"
    plan_p.write_text(json.dumps({"art": str(d / "__pythscribe__"), "cases": cases, "edges": edges}), encoding="utf-8")
    runner = d / "e29d6_runner.mjs"
    if not runner.exists() or runner.read_text(encoding="utf-8") != RUNNER6:
        runner.write_text(RUNNER6, encoding="utf-8")
    p = subprocess.run([node, "--max-old-space-size=3072", str(runner), str(module), json.dumps(export_names(module)),
                        str(plan_p), str(outp), str(OBSERVER)], capture_output=True, text=True, timeout=3600, env=env)
    assert p.returncode == 0, p.stderr[-3000:]
    got = json.loads(outp.read_text(encoding="utf-8"))
    assert [g["id"] for g in got] == [c["id"] for c in cases], "every case ran, in order"
    return got


# ------------------------------------------------------------------------------------------- the oracle
def _bits(x: float) -> str:
    return struct.pack(">d", x).hex()


def expected(ns: dict, c: dict) -> dict:
    """CPython's observation: the kernel over the values each argument holds at its turn (a hook runs once, at its
    read; a nested call is the same kernel over its own JS-heap values; the setter family's nested write-back writes
    into the outer x1[0]); `m_` kernels scale their last argument in place. Returns {"obs", "extra"}."""
    f = ns[c["fn"]]
    inner = []

    def values(args, mine):
        out = []
        for a in args:
            if a["kind"] == "M":
                nr, nc = a["shape"]
                out.append([list(map(float, a["fixed"][r])) if a.get("fixed") else vals(nc, a["seed"] + 101 * r)
                            for r in range(nr)])
            else:
                out.append(vals(a["shape"], a["seed"]))
        return out

    class Arr2:  # what the kernel indexes as `x[i, j]` with `.shape`: CPython's view of a 2-D Array
        def __init__(self, rows):
            self.rows = rows
            self.shape = (len(rows), len(rows[0]) if rows else 0)

        def __len__(self):
            return len(self.rows)

        def __getitem__(self, ij):
            return self.rows[ij[0]][ij[1]]

        def __setitem__(self, ij, v):
            self.rows[ij[0]][ij[1]] = v

    def run(fn_args):
        return f(*[Arr2(a) if isinstance(a, list) and a and isinstance(a[0], list) else a for a in fn_args])

    outer = values(c["args"], True)
    h = c["hook"]
    if h is not None and h["act"] in ("nested", "grow", "nested-other", "grow-other"):
        inner.append(J.observe(run(values(h["nested"], False))))
    if h is not None and h["act"] in ("setter", "setter-grow"):
        nargs = values(h["nested"], False)
        inner.append(J.observe(run(nargs)))
        outer[1][0] = nargs[1][0]  # the nested call's write-back of out[0] ran its setter: x1[0] = out[0]
    value = run(outer)
    after = None
    if c["fn"].startswith("m_"):
        last = outer[-1]
        after = [[_bits(x) for x in row] for row in (last if c["args"][-1]["kind"] == "M" else [last])]
    return {"obs": J.observe(value), "extra": {"hookRuns": 0 if h is None else 1, "inner": inner, "after": after}}


def _js_extra(rec: dict) -> dict:
    return {"hookRuns": rec["hookRuns"], "inner": [J.decode_v8(x) for x in rec["inner"]], "after": rec["after"]}


def _side(rec: dict) -> dict:
    return {"raw": rec["raw"], "extra": _js_extra(rec), "finding": rec.get("finding"), "key": rec.get("key"),
            "proof": rec["proof"], "hookRuns": rec["hookRuns"], "inner": rec["inner"], "after": rec["after"]}


# ------------------------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def built6(tmp_path_factory):
    node = gate_node()
    from pythscribe.build import build_module
    d = tmp_path_factory.mktemp("e29d6")
    src = d / "kernels.py"
    src.write_text(kernels_source(), encoding="utf-8")
    try:
        build_module(src, force=True, quiet=True)
    except Exception as e:  # noqa: BLE001 -- the compiler is a precondition of this gate
        gate(False, f"the @wasm build is required: {e}")
    return node, d


@pytest.fixture(scope="module")
def main_shims(tmp_path_factory) -> dict:
    return shims_at(tmp_path_factory.mktemp("e29d6main"), BASE)


@pytest.fixture(scope="module")
def observed(built6, main_shims) -> dict:
    """{host: [case with cp / main / head]}: every case observed on CPython, main and head, per host."""
    node, d = built6
    ns = _oracle_ns()
    cases = plan()
    cps = [expected(ns, c) for c in cases]
    res = {}
    for host in HOSTS:
        head = run6(node, d, _module(host), cases, f"head_{host}")
        main = run6(node, d, main_shims[host], cases, f"main_{host}")
        res[host] = [{**c, "host": host, "cp": cp, "main": _side(m), "head": _side(hh)}
                     for c, cp, m, hh in zip(cases, cps, main, head)]
    if os.environ.get("E29D6_RECORD") == "1":
        OBS_DIR.mkdir(parents=True, exist_ok=True)
        for host, rows in res.items():
            text = "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)
            (OBS_DIR / f"{host}.jsonl.gz").write_bytes(gzip.compress(text.encode("utf-8"), compresslevel=9, mtime=0))
    return res


# ------------------------------------------------------------------------------------------- the gates
@pytest.mark.parametrize("host", HOSTS)
def test_e29d6_aliasing_refused_by_key_and_the_rest_equals_main(observed, host):
    r = JD.judge(observed[host])
    print(JD.line("E29D6", r, host=host))
    assert r["aliasing"] > 0 and r["non_aliasing"] > 0, "both classes are generated"
    assert r["wrong"] == [], r["wrong"][:5]
    assert r["regressions"] == [] and r["newly_refused"] == [], r["regressions"][:5]
    assert len(r["refused_by_key"]) == r["aliasing"]
    if BASE == "HEAD":      # the tree against itself: a row that is not CPython's counts as the base's own, so count them
        assert (r["right"], len(r["pre_existing"])) == (637, 476)


def test_e29d6_the_judge_sees_type_and_full_message(observed):
    """The judge's paired controls (round-5 finding 3): an int observation turned into the str of it, and a refusal
    message changed one character after its 200th, each turn the judge RED."""
    rows = observed["ffi"]
    ok_value = next(c for c in rows if not c["alias"] and c["head"]["raw"]["js"] == "number"
                    and JD.judge([c])["right"] == 1)
    planted1 = json.loads(json.dumps(ok_value))
    planted1["head"]["raw"] = {"js": "string", "v": str(J.decode_v8(ok_value["head"]["raw"])["repr"])}
    assert JD.judge([planted1])["wrong"], "an int observed as its str is RED"
    refused = max((c for c in rows if c["alias"] and JD.judge([c])["refused_by_key"]),
                  key=lambda c: len(c["head"]["raw"]["message"]))
    # round 9: the refusal text is shorter than 200 characters, so the control's refusal is the same record under an
    # export name 32 characters longer (the judge derives the expected text from the case's `fn`): unplanted GREEN,
    # one character changed after the 200th RED
    long_fn = "p" * 32 + refused["fn"]
    refused = json.loads(json.dumps(refused))
    refused["fn"] = long_fn
    refused["head"]["raw"]["message"] = refused["head"]["raw"]["message"].replace(
        f"pythscribe ffi: {refused['fn'][32:]} ", f"pythscribe ffi: {long_fn} ", 1)
    assert JD.judge([refused])["refused_by_key"], "the long-name refusal is judged GREEN unplanted"
    msg = refused["head"]["raw"]["message"]
    assert len(msg) > 213, "the refusal text is longer than the old judge's 200-character cut"
    planted = json.loads(json.dumps(refused))
    planted["head"]["raw"]["message"] = msg[:212] + ("X" if msg[212] != "X" else "Y") + msg[213:]
    assert JD.judge([planted])["wrong"], "a message change after character 200 is RED"
    # the same two plants on a non-aliasing case judged against main (the regression arm)
    reg = next(c for c in rows if not c["alias"] and JD.judge([c])["main_right"] == 1)
    planted3 = json.loads(json.dumps(reg))
    planted3["head"]["raw"] = {"js": "string", "v": str(J.decode_v8(reg["head"]["raw"])["repr"])}
    assert JD.judge([planted3])["regressions"], "a type change against main is a REGRESSION"
    if os.environ.get("E29D6_RECORD") == "1":
        ctl = {"type-vs-cpython": {"case": ok_value["id"], "red": bool(JD.judge([planted1])["wrong"])},
               "message-after-200": {"case": refused["id"], "at": 212, "len": len(msg), "red": bool(JD.judge([planted])["wrong"])},
               "type-vs-main": {"case": reg["id"], "red": bool(JD.judge([planted3])["regressions"])},
               "unplanted": {"cases": [ok_value["id"], refused["id"], reg["id"]],
                             "red": bool(JD.judge([ok_value, refused, reg])["wrong"])}}
        OBS_DIR.mkdir(parents=True, exist_ok=True)
        (OBS_DIR / "judge_controls.json").write_text(json.dumps(ctl, indent=1, sort_keys=True) + "\n", encoding="utf-8")


# round 8: the alias generator runs the round-8 mutants that name it (`test_e29d8_boundary.MUTANTS8`)
def _mutants6() -> dict:
    from test_e29d8_boundary import MUTANTS8
    return {k: (o, n) for k, (o, n, kill) in MUTANTS8.items() if "e29d6" in kill}


MUTANTS6 = _mutants6()


_NOT_RUN = {"raw": {"js": "<main not run>"}, "extra": None, "finding": None, "key": None, "proof": None, "hookRuns": -1,
            "inner": [], "after": None}


def _killed(rows_obs: list[dict], cases: list[dict], ns: dict) -> set:
    """The ids a shim's observations get wrong, judged with main NOT run (no main observation can excuse a value)."""
    rows = [{**c, "cp": expected(ns, c), "main": _NOT_RUN, "head": _side(g)} for c, g in zip(cases, rows_obs)]
    return {w[0] for w in JD.judge(rows)["wrong"]}


@pytest.fixture(scope="module")
def head_baseline(built6) -> set:
    """What the unmutated head gets wrong under the same no-main judge (its pre-existing rows): a mutant kills only rows
    outside it."""
    node, d = built6
    cases = plan()
    return _killed(run6(node, d, SHIMS["ffi"], cases, "mut_baseline"), cases, _oracle_ns())


@pytest.mark.parametrize("mutant", sorted(MUTANTS6))
def test_e29d6_mutants_are_red(built6, head_baseline, tmp_path, mutant):
    node, d = built6
    src = SHIMS["ffi"].read_text(encoding="utf-8")
    old, new = MUTANTS6[mutant]
    assert src.count(old) == 1, f"mutant {mutant}: anchor not found once"
    p = tmp_path / f"m_{mutant}.mjs"
    p.write_text(src.replace(old, new), encoding="utf-8")
    cases = plan()
    killed = _killed(run6(node, d, p, cases, f"mut_{mutant}"), cases, _oracle_ns()) - head_baseline
    print(f"E29D6-MUTANT {mutant} killed={len(killed)} baseline={len(head_baseline)}")
    rec = os.environ.get("E29D8_MUTANT_LOG")
    if rec:
        with open(rec, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"mutant": mutant, "generator": "e29d6", "killed": len(killed)}) + "\n")
    assert killed, f"mutant {mutant} survived"


@pytest.mark.parametrize("host", HOSTS)
def test_e29d6_edge_arms(built6, host):
    """The arms no argument reaches, on every host: a path-instantiated kernel computes CPython's value; a module that
    exports no memory instantiates; a scalar call on a kernel with no memory reaches main's own outcome (a TypeError reading the memory's size)."""
    node, d = built6
    run6(node, d, _module(host), [], f"edges_{host}", edges=True)
    e = json.loads((d / f"out6_edges_{host}.json.edges.json").read_text(encoding="utf-8"))
    if host == "gradio-chunk":
        # the browser bundle stubs `node:fs` (main's chunk too): a path cannot be read under Node
        assert e["fromPath"]["js"] == "error" and e["fromUrl"]["js"] == "error"
    else:
        assert J.decode_v8(e["fromPath"]) == J.observe(_oracle_ns()["h_F"]([1.5, 2.5]))
        assert e["fromUrl"] == e["fromPath"]
    assert J.decode_v8(e["browserStreaming"]) == J.observe(_oracle_ns()["h_F"]([1.5, 2.5]))
    assert e["browserBytes"] == e["browserStreaming"]
    assert e["badSource"]["js"] == "error" and e["badSource"]["name"] == "TypeError"
    assert e["noMemory"] == {"js": "boolean", "v": True}
    # main's own outcome (its result record reads the memory's size): a TypeError after the kernel ran, unchanged
    assert e["scalarNoMemory"]["js"] == "error" and e["scalarNoMemory"]["name"] == "TypeError"
    assert "reading 'buffer'" in e["scalarNoMemory"]["message"]
