"""ONE marshalling order for the JS shim, and arguments that view the kernel's memory refused by key: generated over
interacting arguments.

The shim (`list_buffer.mjs`: the pip node lane, the Streamlit component, the Gradio frontend, and the built Gradio
chunk) marshals a call's list and Array arguments into linear memory. A marshalling step (caller code it runs, an
allocation, a write) may grow memory or overwrite the arena while another argument still needs its view. The rule:

- ORDER: the list and Array arguments take their turns in parameter order; an argument's hooks run and it is read
  before the next argument's first hook (CPython evaluates arguments left to right, and a kernel that reads `xs[0]`
  then `ys[0]` sees what `xs[0]`'s evaluation did to `ys`);
- ALIASING: a list or Array argument (or a 2-D row) that views the kernel's own memory is refused by key
  (`arg-aliases-linear-memory`, naming the argument and the row) before anything is allocated: the top-level arguments
  before any caller code, a row at its read;
- COST: every other call writes each argument straight into its block (one copy, as on main).

The generator: every ordered pair and triple of argument kinds (`list[float]`, `list[int]`, `list[bool]`,
`Array[float64]`, `Array[float64, 2]`: 25 + 125 kernels, each hashing every element of every argument in order) x
sizes (all small; one argument crossing the 64 KiB page, at each position) x where each TypedArray lives (the JS heap,
the arena base, the top of memory, every capable argument in the arena at once) x caller code at one argument (an
accessor element, a Proxy trap, an own `constructor` getter of an Array, a 2-D row getter) that writes element 0 of an
EARLIER or a LATER argument, re-enters the same instance with a call that grows memory, or both in either order x
host. CPython 3.14.7 runs the same kernel source over the values each argument holds at its turn (a write lands only
when the caller's own object still accepts it: the runner records that, through the caller's object). Every row is
observed three times (CPython, the base's shim (`_old_shims.BASE`), head) and judged by THE exact comparator
(`_e29d6_judge.judge_exact`, over DIFFKIT raw records). Two contracts of the boundary stand in for CPython's value where CPython has no
counterpart: a list whose length moves while it is marshalled, and a caller's TypedArray whose buffer the caller's own
code detached before its turn (both refused loudly, by name). A row whose plan places an argument or a row over the
kernel's memory expects the keyed refusal (`refused-by-key`, `_e29d6_judge.judge_contract`); every other row is judged
against CPython and main. One residual class (`heap_row_written_after_read`: a 2-D row on the JS heap written by a later
row's getter after its read; the kernel sees the write, as on main) is admitted only when head's observation is main's
own, and pinned row by row.

Paired controls: `MUTANTS3`, one planted fault per rule (each turns rows RED), and the judge's control.
"""
from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

import _e29d6_judge as JD
from _e29d6_judge import alias_message, alias_want, check_pins, judge_contract, judge_exact, load_pins
from _e29d6_judge import line_exact as line

J = JD.J
OBSERVER = Path(__file__).resolve().parents[1] / "sweep_judge" / "v8_observe.mjs"
from conftest import gate, gate_node
from _old_shims import BASE, BEFORE_E29D, ffi_shim
from test_e29d_growth import BRANCH, ROOT, SHIMS, chunk_path, export_names, judge, judge_branch, plan_rows, run_host
from test_e29d_growth import _oracle_ns as _oracle_ns1

HOSTS = [*SHIMS, "gradio-chunk"]
KINDS = "FIBAM"  # list[float], list[int], list[bool], Array[float64], Array[float64, 2]
TYPE = {"F": "list[float]", "I": "list[int]", "B": "list[bool]", "A": "Array[float64]", "M": "Array[float64, 2]", "S": "str"}
# list kernels with a trailing `str` (an Array kernel admits no str): a re-entrant call's str record is allocated by the
# codec, outside the marshal's block allocator, so only the nested call's lift keeps it off a pending view
STR_TUPLES = ["FFS", "IFS", "BFS", "FIS"]
SMALL = {"F": 3, "I": 3, "B": 3, "A": 3, "M": (2, 2)}
# each crosses the 64 KiB page on its own: 8193 x 8 B, 16385 x 4 B, 2 x 4097 x 8 B
BIG = {"F": 8193, "I": 8193, "B": 16385, "A": 8193, "M": (2, 4097)}
ARENA_OK = set("FIAM")  # kinds a caller can pass as a TypedArray viewing the instance's memory
HOOK_OK = set("FIBAM")
MOD = 2147483647
MUL = 1000003


def _module(host: str) -> Path:
    return chunk_path() if host == "gradio-chunk" else SHIMS[host]


# ------------------------------------------------------------------------------------------- the kernels
def _elem_hash(kind: str, j: int) -> list[str]:
    x = f"x{j}"
    if kind == "F" or kind == "A":
        return [f"    for k in range(len({x})):", f"        h = (h * {MUL} + int({x}[k] * 2.0)) % {MOD}"]
    if kind == "I":
        return [f"    for k in range(len({x})):", f"        h = (h * {MUL} + {x}[k]) % {MOD}"]
    if kind == "B":
        return [f"    for k in range(len({x})):", f"        if {x}[k]:", f"            h = (h * {MUL} + 3) % {MOD}",
                "        else:", f"            h = (h * {MUL} + 5) % {MOD}"]
    if kind == "S":
        return [f"    h = (h * {MUL} + len({x})) % {MOD}"]
    return [f"    for i in range(len({x})):", f"        for j in range({x}.shape[1]):",
            f"            h = (h * {MUL} + int({x}[i, j] * 2.0)) % {MOD}"]


def tuples() -> list[str]:
    return ["".join(t) for m in (2, 3) for t in itertools.product(KINDS, repeat=m)]


def kernels_source() -> str:
    out = ["from pythscribe import wasm, Array, float64", ""]
    for t in tuples() + STR_TUPLES:
        params = ", ".join(f"x{j}: {TYPE[k]}" for j, k in enumerate(t))
        out += ["", "@wasm", f"def k_{t}({params}) -> int:", "    h = 7"]
        for j, k in enumerate(t):
            out += _elem_hash(k, j)
            out.append(f"    h = (h * {MUL} + {11 + j}) % {MOD}")
        out += ["    return h", ""]
    return "\n".join(out)


@pytest.fixture(scope="module")
def built3(tmp_path_factory):
    node = gate_node()
    from pythscribe.build import build_module
    d = tmp_path_factory.mktemp("e29d3")
    src = d / "kernels.py"
    src.write_text(kernels_source(), encoding="utf-8")
    try:
        build_module(src, force=True, quiet=True)
    except Exception as e:  # noqa: BLE001 -- the compiler is a precondition of this gate
        gate(False, f"the @wasm build is required: {e}")
    return node, d


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """Rounds 1-2's kernels (for the coverage gate over all three generators)."""
    from test_e29d_growth import KERNELS
    node = gate_node()
    from pythscribe.build import build_module
    d = tmp_path_factory.mktemp("e29d12")
    src = d / "kernels.py"
    src.write_text(KERNELS, encoding="utf-8")
    build_module(src, force=True, quiet=True)
    return node, d


# ------------------------------------------------------------------------------------------- the generator
def _sizes(t: str) -> list[list]:
    pats = [[SMALL[k] for k in t]]
    for p in range(len(t)):
        pats.append([BIG[k] if j == p else SMALL[k] for j, k in enumerate(t)])
    return pats


def plan3(subset: int = 0) -> list[dict]:
    """Every row of the generator. `subset` > 0 keeps every subset-th tuple (the mutant and coverage runs use the full
    plan; a subset exists only for local iteration and is never a gate)."""
    rows: list[dict] = []

    def add(t, sizes, place, hook=None):
        rows.append({"id": len(rows), "fn": f"k_{t}", "kinds": t, "sizes": sizes, "place": place, "hook": hook,
                     "seed": len(rows) % 97, "types": [TYPE[k] for k in t]})

    for ti, t in enumerate(tuples()):
        if subset and ti % subset:
            continue
        m = len(t)
        cap = [j for j, k in enumerate(t) if k in ARENA_OK]
        base = ["plain"] * m
        for sizes in _sizes(t):
            add(t, sizes, base)
            add(t, sizes, ["ta" if k in "FI" else "plain" for k in t])  # genuine TypedArray lists (JS heap)
            for j in cap:
                add(t, sizes, ["arena" if q == j else "plain" for q in range(m)])
            if len(cap) > 1:
                add(t, sizes, ["arena" if q in cap else "plain" for q in range(m)])
            if cap:
                add(t, sizes, ["top" if q == cap[-1] else "plain" for q in range(m)])
                # a view over a SharedArrayBuffer (it never detaches; the detached test must not refuse it)
                add(t, sizes, ["sab" if q == cap[0] else "plain" for q in range(m)])
            for h in range(m):
                how = {"F": "acc", "I": "acc", "B": "acc", "A": "ctor", "M": "rowget"}[t[h]]
                if t[h] == "F" and (len(rows) % 2):
                    how = "proxy"
                # a 2-D row getter at the first row (it runs before the block is allocated) or at the last
                hk = lambda act, q: {"h": h, "how": how, "act": act, "t": q, "r": -(len(rows) % 2)}  # noqa: E731
                for q in range(m):
                    if q == h:
                        continue
                    add(t, sizes, base, hk("w", q))
                    if t[q] in "FIBM":
                        add(t, sizes, base, hk("p", q))  # append to a plain list / a row to the rows Array
                    if q in cap:
                        add(t, sizes, ["arena" if r == q else "plain" for r in range(m)], hk("w", q))
                        add(t, sizes, ["foreign" if r == q else "plain" for r in range(m)], hk("gf", q))
                    if q > h:
                        pl = ["arena" if r == q and q in cap else "plain" for r in range(m)]
                        add(t, sizes, pl, hk("wg", q))
                        add(t, sizes, pl, hk("gw", q))
                add(t, sizes, base, hk("g", -1))
                others = ["arena" if (r in cap and r != h) else "plain" for r in range(m)]
                if others != base:
                    add(t, sizes, others, hk("g", -1))
        # the edge sizes: an empty argument (a pending view of no byte; a 2-D Array of no row), a one-row 2-D Array
        for j, k in enumerate(t):
            if k in "FAM":
                sz = [SMALL[q] for q in t]
                sz[j] = (0, 0) if k == "M" else 0
                add(t, sz, ["arena" if (q == j and k != "M") else "plain" for q in range(m)])
            if k == "M":
                sz = [SMALL[q] for q in t]
                sz[j] = (1, 3)
                add(t, sz, ["arena" if q == j else "plain" for q in range(m)])
                add(t, sz, ["top" if q == j else "plain" for q in range(m)])
                sz = [SMALL[q] for q in t]
                sz[j] = (2, 0)  # rows of no element over this memory
                add(t, sz, ["arena" if q == j else "plain" for q in range(m)])
                # row 0 on the JS heap (the fast path), the later rows over this memory: from the arena base, and (the
                # first argument) from where the block's unwritten tail will be
                add(t, [SMALL[q] for q in t], ["mixed" if q == j else "plain" for q in range(m)])
                if j == 0:
                    add(t, [SMALL[q] for q in t], ["mixedtail"] + ["plain"] * (m - 1))
            if k in "FIB" and m == 2:
                # a Proxy list whose `length` trap answers n, then n + 1 (the turn reads the length twice, around the
                # allocation): refused, never written past its block
                add(t, [SMALL[q] for q in t], ["lentrap" if q == j else "plain" for q in range(m)])
    for t in tuples():
        if len(t) == 3 and t[0] in "FIB" and t[1] in "FA" and t[2] == "M":
            # the rows of the 2-D argument view the bytes of the pending argument before it (placed just above the
            # first block): the allocator skipped those bytes, so they lie in a gap between two written blocks
            add(t, [SMALL[t[0]], 3, (1, 3)], ["plain", "arena40", "aliasprev"])
        if "M" in t:
            # the last row's getter writes the row before it, of its OWN argument, already read: never seen
            j = t.index("M")
            sz = [SMALL[q] for q in t]
            sz[j] = (3, 2)
            add(t, sz, ["plain"] * len(t), {"h": j, "how": "rowget", "act": "ws", "t": j, "r": -1})
    for t in STR_TUPLES:
        sz = [SMALL["F"], SMALL[t[1]], 2]
        add(t, sz, ["plain"] * 3)
        for pl in ("top", "arena"):
            add(t, sz, ["plain", pl, "plain"], {"h": 0, "how": "acc", "act": "g", "t": -1, "r": 0})
            add(t, sz, ["plain", pl, "plain"], {"h": 0, "how": "acc", "act": "wg", "t": 1, "r": 0})
    return rows


# the element values: the same formula here and in the runner
def vals_of(kind: str, n: int, seed: int) -> list:
    if kind in "FAM":
        return [((k * 7 + seed) % 50) * 0.5 for k in range(n)]
    if kind == "I":
        return [(k * 5 + seed) % 97 for k in range(n)]
    return [((k * 3 + seed) % 2) == 0 for k in range(n)]


WRITE = {"F": 77.5, "A": 77.5, "M": 77.5, "I": 777}


# ------------------------------------------------------------------------------------------- the runner
RUNNER3 = r'''// The round-3 order/ownership differential's JS executor (tests/pythscribe/test_e29d3_order.py plans and judges).
//   node e29d3_runner.mjs <module path> <names json> <plan json> <out path>
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const [, , modPath, namesJson, planPath, outPath, observerPath] = process.argv;
const OB = await import(pathToFileURL(observerPath).href);
const ownData = (o, k) => { const d = Object.getOwnPropertyDescriptor(o, k); return d && "value" in d && typeof d.value === "string" ? d.value : null; };
const P = JSON.parse(readFileSync(planPath, "utf8"));
const ns = await import(pathToFileURL(modPath).href);
const N = JSON.parse(namesJson);
const ffi = { call: ns[N.call], instantiate: ns[N.instantiate] };
const mods = new Map();
const modOf = async (fn) => { if (!mods.has(fn)) mods.set(fn, await WebAssembly.compile(readFileSync(`${P.art}/${fn}/${fn}.wasm`))); return mods.get(fn); };
const valsOf = (kind, n, seed) => {
  const o = new Array(n);
  for (let k = 0; k < n; k++) o[k] = kind === "I" ? (k * 5 + seed) % 97 : kind === "B" ? ((k * 3 + seed) % 2) === 0 : ((k * 7 + seed) % 50) * 0.5;
  return o;
};
const WRITE = { F: 77.5, A: 77.5, M: 77.5, I: 777 };
const nOf = (kind, s) => (kind === "M" ? s[0] * s[1] : s);
const out = [];
for (const row of P.rows) {
  const rec = { id: row.id };
  const kernel = await ffi.instantiate(await modOf(row.fn));
  const ex = kernel.exports;
  const other = row.place.includes("foreign") ? await ffi.instantiate(await modOf(row.fn)) : null;
  const m = row.kinds.length;
  const V = [];
  for (let j = 0; j < m; j++) V.push(row.kinds[j] === "S" ? null : valsOf(row.kinds[j], nOf(row.kinds[j], row.sizes[j]), row.seed + j));
  // room for every placement: grow first (a growth detaches views), then lay the views out
  const bytesOf = (j) => (row.kinds[j] === "I" ? (j % 2 ? 8 : 4) : 8) * V[j].length;
  let need = 0;
  for (let j = 0; j < m; j++) if (row.place[j] === "arena" || row.place[j] === "top" || row.place[j].startsWith("mixed") || row.place[j] === "arena40") need += bytesOf(j) + 8;
  const base0 = (ex.__heap_ptr.value + 7) & ~7;
  const wantBytes = base0 + 2 * need + 65536;
  if (ex.memory.buffer.byteLength < wantBytes) ex.memory.grow(Math.ceil((wantBytes - ex.memory.buffer.byteLength) / 65536));
  if (other) other.exports.memory.grow(2);
  const buf = ex.memory.buffer;
  let at = base0;
  let topAt = buf.byteLength;
  let fAt = other ? (other.exports.__heap_ptr.value + 7) & ~7 : 0;
  const placed = []; // [j, byteOffset, byteLength, row] of every view over this instance's memory (each M row)
  const viewAt = (j, C, n, r = 0) => {
    const w = C.BYTES_PER_ELEMENT;
    if (row.place[j] === "foreign") { const off = fAt; fAt = (fAt + n * w + 7) & ~7; return new C(other.exports.memory.buffer, off, n); }
    if (row.place[j] === "sab") return new C(new SharedArrayBuffer(Math.max(1, n) * w), 0, n);
    // over the called kernel's memory: recorded on the record as it is built (the argument, or its row)
    (rec.aliasAt || (rec.aliasAt = [])).push(row.kinds[j] === "M" ? `param ${j} row ${r}` : `param ${j}`);
    let off;
    if (row.place[j] === "top") { topAt = (topAt - n * w) & ~7; off = topAt; }
    else if (row.place[j] === "arena40") off = base0 + 40;
    else { off = at; at = (at + n * w + 7) & ~7; }
    placed.push([j, off, n * w, r]);
    return new C(buf, off, n);
  };
  let hookRuns = 0, landed = null, fired = 0;
  const objs = []; // each argument's caller object (rows: the Array of rows)
  const reenter = () => {
    fired++;
    // 1.6 MB per argument: the re-entrant call always grows memory (with a str: small lists and a 300 KB string,
    // whose record the codec allocates)
    const R = row.kinds.includes("S") ? 1 : 200000;
    const big = row.kinds.split("").map((k) => (k === "F" ? new Array(R).fill(1.5) : k === "I" ? new Array(R).fill(3)
      : k === "B" ? new Array(R).fill(true) : k === "A" ? new Float64Array(R) : k === "S" ? "x".repeat(300000) : [new Float64Array(R)]));
    try { ffi.call(kernel, row.fn, row.types, big, { returnType: "int" }); } catch (e) { rec.innerError = OB.observeError(e); }
  };
  const write = () => {
    const t = row.hook.t, k = row.kinds[t], o = objs[t];
    if (row.hook.act === "ws") { const rp = Object.getOwnPropertyDescriptor(o, o.length - 2).value; landed = true; rp[0] = WRITE.M; return; }
    if (k === "M") { const r0 = o[0]; landed = r0.length > 0; r0[0] = WRITE.M; return; }
    if (k === "B") { o[0] = !V[t][0]; landed = true; return; }
    landed = ArrayBuffer.isView(o) ? o.length > 0 : true;
    o[0] = k === "I" && o instanceof BigInt64Array ? BigInt(WRITE.I) : WRITE[k];
  };
  const push = () => {
    const t = row.hook.t, k = row.kinds[t], o = objs[t];
    if (k === "M") o.push(new Float64Array(row.sizes[t][1]).fill(WRITE.M));
    else o.push(k === "B" ? true : WRITE[k]);
    landed = true;
  };
  const hook = () => {
    hookRuns++;
    if (hookRuns > 1) return;
    const a = row.hook.act;
    if (a === "w" || a === "ws") write();
    else if (a === "p") push();
    else if (a === "gf") { fired++; other.exports.memory.grow(1); }
    else if (a === "g") reenter();
    else if (a === "wg") { write(); reenter(); }
    else { reenter(); write(); }
  };
  for (let j = 0; j < m; j++) {
    const k = row.kinds[j], v = V[j], pl = row.place[j];
    const hooked = row.hook && row.hook.h === j;
    let o;
    if (k === "S") {
      objs.push("ab");
      continue;
    }
    if (k === "M") {
      const [nr, nc] = row.sizes[j];
      const rows = [];
      for (let r = 0; r < nr; r++) {
        if (pl === "mixedtail" && r === 1) at = base0 + 16 + nc * 8; // the block lands at base0: row 1's own destination
        if (pl === "aliasprev") {
          const pv = objs[j - 1];
          V[j] = V[j - 1].slice(0, nr * nc);
          const rr = new Float64Array(pv.buffer, pv.byteOffset + r * nc * 8, nc);
          (rec.aliasAt || (rec.aliasAt = [])).push(`param ${j} row ${r}`); // the previous argument's view: this memory
          placed.push([j, pv.byteOffset + r * nc * 8, nc * 8, r]);
          rows.push(rr);
          continue;
        }
        const rr = pl === "plain" || ((pl === "mixed" || pl === "mixedtail") && r === 0) ? new Float64Array(nc) : viewAt(j, Float64Array, nc, r);
        for (let c = 0; c < nc; c++) rr[c] = v[r * nc + c];
        rows.push(rr);
      }
      o = rows.slice();
      if (hooked) { const hr = row.hook.r < 0 ? nr - 1 : 0; const rh = rows[hr]; Object.defineProperty(o, hr, { get() { hook(); return rh; }, enumerable: true, configurable: true }); }
    } else if (k === "A" || ((k === "F" || k === "I") && pl !== "plain" && pl !== "lentrap")) {
      const C = k === "I" ? (j % 2 ? BigInt64Array : Int32Array) : Float64Array;
      o = pl === "ta" || pl === "plain" ? new C(v.length) : viewAt(j, C, v.length);
      for (let q = 0; q < v.length; q++) o[q] = C === BigInt64Array ? BigInt(v[q]) : v[q];
      if (hooked) Object.defineProperty(o, "constructor", { get() { hook(); return Float64Array; }, configurable: true });
    } else if (pl === "lentrap") {
      let reads = 0;
      o = new Proxy(v.slice(), { get(tg, key) { if (key === "length") return tg.length + (reads++ > 0 ? 1 : 0); return tg[key]; } });
    } else {
      o = v.slice();
      if (hooked && row.hook.how === "proxy") {
        o = new Proxy(o, { get(tg, key) { if (key === "0") hook(); return tg[key]; } });
      } else if (hooked) {
        const v0 = o[0];
        Object.defineProperty(o, 0, { get() { hook(); return v0; }, enumerable: true, configurable: true });
      }
    }
    objs.push(o);
  }
  const pages0 = ex.memory.buffer.byteLength >> 16;
  try {
    const r = ffi.call(kernel, row.fn, row.types, objs, { returnType: "int" });
    rec.raw = OB.observe(r.value);
  } catch (e) {
    rec.raw = OB.observeError(e);
    if (e !== null && typeof e === "object") { rec.key = ownData(e, "key"); rec.finding = ownData(e, "finding"); }
    // a refusal is judged by what the marshal left in the refused row's bytes: re-read them through fresh views
    rec.placedIntact = placed.map(([j, off, bytes, r]) => {
      if (row.kinds[j] !== "M") return true;
      const f = new Float64Array(ex.memory.buffer, off, bytes / 8);
      const nc = row.sizes[j][1];
      for (let c = 0; c < nc; c++) if (f[c] !== V[j][r * nc + c]) return false;
      return true;
    });
    rec.placedArg = placed.map(([j]) => j);
  }
  rec.hookRuns = hookRuns;
  rec.landed = landed;
  rec.fired = fired;
  rec.grew = (ex.memory.buffer.byteLength >> 16) > pages0;
  out.push(rec);
}
writeFileSync(outPath, JSON.stringify({ rows: out }));
'''


def run3(node: str, d: Path, module: Path, rows: list[dict], tag: str, env=None) -> list[dict]:
    plan = d / f"plan3_{tag}.json"
    outp = d / f"out3_{tag}.json"
    plan.write_text(json.dumps({"art": str(d / "__pythscribe__"), "rows": rows}), encoding="utf-8")
    runner = d / "e29d3_runner.mjs"
    if not runner.exists() or runner.read_text(encoding="utf-8") != RUNNER3:
        runner.write_text(RUNNER3, encoding="utf-8")
    p = subprocess.run([node, "--max-old-space-size=3072", str(runner), str(module), json.dumps(export_names(module)),
                        str(plan), str(outp), str(OBSERVER)], capture_output=True, text=True, timeout=3600, env=env)
    assert p.returncode == 0, p.stderr[-3000:]
    return json.loads(outp.read_text(encoding="utf-8"))["rows"]


# ------------------------------------------------------------------------------------------- the oracle and the judge
def _oracle_ns3() -> dict:
    ns: dict = {}
    src = kernels_source().replace("from pythscribe import wasm, Array, float64",
                                   "class Array:\n    __class_getitem__ = classmethod(lambda c, k: c)\n\n\nfloat64 = float\n\n\n"
                                   "def wasm(f):\n    return f")
    exec(compile(src, "<e29d3 kernels>", "exec"), ns)  # noqa: S102 -- the test's own kernel source, on CPython
    return ns


def at_turn(row: dict, got: dict) -> tuple[list, list]:
    """The value each argument holds at its turn, and the 2-D shapes: its own values, with element 0 replaced (or one
    element / one row appended) when an EARLIER argument's hook wrote it and the write landed (the runner observed the
    caller's object accept it). A write from a LATER argument's hook comes after the turn: never seen."""
    vs, shapes = [], []
    for j, k in enumerate(row["kinds"]):
        s = row["sizes"][j]
        n = s[0] * s[1] if k == "M" else s
        vs.append("ab" if k == "S" else vs[j - 1][:n] if row["place"][j] == "aliasprev" else vals_of(k, n, row["seed"] + j))
        shapes.append(list(s) if k == "M" else None)
    hk = row["hook"]
    if hk and hk["act"] in ("w", "wg", "gw", "p") and got.get("landed") and hk["h"] < hk["t"]:
        t = hk["t"]
        k = row["kinds"][t]
        if hk["act"] == "p":
            if k == "M":
                vs[t] += [WRITE["M"]] * shapes[t][1]
                shapes[t][0] += 1
            else:
                vs[t].append(True if k == "B" else WRITE[k])
        else:
            vs[t][0] = (not vs[t][0]) if k == "B" else WRITE[k]
    return vs, shapes


def expected3(ns: dict, row: dict, vs: list, shapes: list):
    import numpy as np
    args = []
    for j, k in enumerate(row["kinds"]):
        if k == "A":
            args.append(np.array(vs[j], dtype=np.float64))
        elif k == "M":
            args.append(np.array(vs[j], dtype=np.float64).reshape(shapes[j]))
        else:
            args.append(vs[j])
    return ns[row["fn"]](*args)


DETACHED3 = ("the list's buffer is detached", "]'s buffer is detached", "'s buffer is detached (its storage is gone")


def contract_refusal(row: dict, got: dict) -> str | None:
    """None when CPython's value is the only admissible outcome; else the loud refusal the boundary's contract names
    for a state CPython has no counterpart of."""
    if "lentrap" in row["place"]:
        return "length"
    hk = row["hook"]
    if hk and hk["act"] == "gf" and hk["h"] < hk["t"]:
        return "detached"  # the argument's buffer was detached by caller code before its turn: never read as empty
    return None


# where the runner places data over the called kernel's memory: a list / 1-D Array argument, a 2-D argument's rows
# (`mixed` / `mixedtail`: row 0 on the JS heap, the later rows over this memory)
TOP_ALIAS = {"arena", "top", "arena40"}
ROWS_ALIAS = {"arena", "top", "mixed", "mixedtail", "aliasprev"}


def aliasing3(row: dict) -> bool:
    """A predicate over the PLAN: some argument, or some row of a 2-D argument, views the called kernel's memory."""
    return any(row["place"][j] in (ROWS_ALIAS if k == "M" else TOP_ALIAS) for j, k in enumerate(row["kinds"]))


def alias_want3(row: dict) -> dict:
    """The keyed refusal the plan fixes (round 8). Every argument ITSELF is decided first, from its slots, in parameter
    order, before anything is read (no hook runs): the first top-level argument over this memory is the one refused.
    Otherwise the read phase reads the arguments in parameter order, each completely, and decides every 2-D row at its
    read: the first row over this memory in that order is refused, after exactly the hooks read before it (a hook of
    an earlier argument, or the row getter of its own argument at or before that row), with nothing allocated."""
    hk = row["hook"]
    for j, k in enumerate(row["kinds"]):
        if k != "M" and row["place"][j] in TOP_ALIAS:
            return alias_want(row["fn"], f"param {j}", hookRuns=0)
    for j, k in enumerate(row["kinds"]):
        pl = row["place"][j]
        if k != "M" or pl not in ROWS_ALIAS:
            continue
        nr = row["sizes"][j][0]
        rows = list(range(1 if pl in ("mixed", "mixedtail") else 0, nr))
        if not rows:
            continue
        r = rows[0]
        before = hk is not None and (hk["h"] < j or (hk["h"] == j and hk["how"] == "rowget"
                                                       and (nr - 1 if hk["r"] < 0 else 0) <= r))
        return alias_want(row["fn"], f"param {j} row {r}", hookRuns=1 if before else 0)
    raise AssertionError("an aliasing plan names no datum")


def heap_row_written_after_read(row: dict) -> bool:
    """THE residual class of this generator, a predicate over the PLAN: the last row's getter of a 2-D argument writes
    the row before it, of the same argument, on the JS heap and already read (`ws`). The kernel sees the write: the
    rows are copied after the last row's read (main's reading). Admitted only when head's observation is main's own
    (and the getter ran as often as CPython runs it); pinned row by row."""
    hk = row["hook"]
    return (hk is not None and hk["act"] == "ws" and hk["t"] == hk["h"] and row["kinds"][hk["h"]] == "M"
            and row["place"][hk["h"]] == "plain")


def observe3(ns: dict, rows: list[dict], got: list[dict], main: list[dict] | None) -> list[dict]:
    """Per row, the three observations. CPython: the kernel over the values each argument holds at its turn, the hook
    site run exactly once (never, after an earlier refusal), a growing hook really re-entering; or the contract
    refusal, exactly as the boundary words it."""
    assert [g["id"] for g in got] == [r["id"] for r in rows], "every row ran, in order"
    out, cache = [], {}
    for i, (r, g) in enumerate(zip(rows, got)):
        hk = r["hook"]
        vs, shapes = at_turn(r, g)
        key = (r["fn"], json.dumps(shapes), json.dumps(r["sizes"]), r["seed"], json.dumps(vs) if hk else "")
        if key not in cache:
            cache[key] = expected3(ns, r, vs, shapes)
        cp: dict = {"obs": J.observe(cache[key]), "hookRuns": 1 if hk is not None else 0}
        con = contract_refusal(r, g)
        if con == "length":
            j = r["place"].index("lentrap")
            n = SMALL[r["kinds"][j]]
            cp = {"err": {"name": "TypeError", "message": (f"pythscribe ffi: {r['fn']} param {j}: the list's length changed "
                                                           f"while it was marshalled ({n} -> {n + 1}); refused, never "
                                                           f"written past its buffer")}, "hookRuns": 0}
        elif con is not None and JD.err_of(g.get("raw")) and any(x in g["raw"]["message"] for x in DETACHED3):
            # the refused argument is named (`param <i>`); the marshal stops there, so a hook at a later argument never runs
            rp = int(re.search(r" param (\d+)", g["raw"]["message"]).group(1))
            cp = {"err": JD.err_of(g["raw"]), "hookRuns": 1 if hk is not None and rp >= hk["h"] else 0}
        if hk is not None and cp["hookRuns"] == 1 and hk["act"] in ("g", "wg", "gw", "gf"):
            cp["refired"] = True
        alias = aliasing3(r)
        o = {**r, "cp": cp, "head": {**g, "refired": bool(g["fired"])}, "main": main[i] if main else None, "contract": con,
             "alias": alias, "alias_want": alias_want3(r) if alias else None,
             "tag": f"{r['fn']}/{'-'.join(r['place'])}/{json.dumps(r['sizes'])}/{json.dumps(r['hook'])}"}
        out.append(o)
    return out


def judge3(ns: dict, rows: list[dict], got: list[dict], main: list[dict] | None, pins: dict | None = None) -> dict:
    obs = observe3(ns, rows, got, main)
    r = judge_contract(obs, residual=heap_row_written_after_read, pins=load_pins("order") if pins is None else pins,
                       equal_main=True)
    r["obs"] = obs
    r["grew"] = sum(1 for g in got if g["grew"])
    return r


# ------------------------------------------------------------------------------------------- the gates
@pytest.fixture(scope="module")
def main3(built3, tmp_path_factory):
    """The base's shim (`_old_shims.BASE`), and its observation of every generated row (run once for the module)."""
    node, d = built3
    p = ffi_shim(BASE, tmp_path_factory.mktemp("e29d3main") / "list_buffer_main.mjs")
    return run3(node, d, p, plan3(), "main")


@pytest.mark.parametrize("host", HOSTS)
def test_order_and_ownership_rows_equal_cpython(built3, main3, host):
    node, d = built3
    rows = plan3()
    got = run3(node, d, _module(host), rows, host)
    if host == "ffi":
        check_pins("order", [o for o in observe3(_oracle_ns3(), rows, got, main3) if not o["alias"]], heap_row_written_after_read)
    r = judge3(_oracle_ns3(), rows, got, main3)
    pairs = sum(1 for x in rows if len(x["kinds"]) == 2)
    print(line("E29D5-ORDER", r, host=host, pairs=pairs, triples=len(rows) - pairs, kernels=len(tuples()), grew=r["grew"]))
    if os.environ.get("E29D3_DUMP"):
        byid = {x["id"]: x for x in rows}
        Path(os.environ["E29D3_DUMP"]).write_text(json.dumps([[w, byid.get(w[0]) if isinstance(w, (list, tuple)) else None] for w in r["wrong"][:40]], default=str, indent=1))
    assert not r["regressions"], r["regressions"][:3]
    assert not r["wrong"], r["wrong"][:3]
    assert not r["newly_refused"], r["newly_refused"][:5]
    # a contract refusal where main returns a value: main read that argument out of CPython's order (a list before the
    # Array whose hook detaches it); every one of them is a `detached` contract of an argument AFTER the hook
    assert all(o["contract"] == "detached" for o in r["obs"] if o["id"] in set(r["contract_where_main_returns"]))
    assert r["grew"] > len(rows) // 4, "the growth axis is exercised"


WITNESS_JS = r'''
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const [, , modPath, namesJson, art, observerPath] = process.argv;
const OB = await import(pathToFileURL(observerPath).href);
const ns = await import(pathToFileURL(modPath).href);
const N = JSON.parse(namesJson);
const call = ns[N.call], instantiate = ns[N.instantiate];
const inst = (fn) => instantiate(readFileSync(`${art}/${fn}/${fn}.wasm`));
const run = (k, fn, types, args) => { try { return OB.observe(call(k, fn, types, args, { returnType: "int" }).value); } catch (e) { return OB.observeError(e); } };
const base = (k) => (k.exports.__heap_ptr.value + 7) & ~7;
const o = {};
{ // review B1: ys over the top of memory; xs[0]'s getter writes ys[0] = 9
  const k = await inst("k_FF"); const m = k.exports.memory.buffer;
  const ys = new Float64Array(m, m.byteLength - 8, 1); ys[0] = 2;
  const xs = [0]; Object.defineProperty(xs, 0, { get() { ys[0] = 9; return 1; } });
  o.B1 = run(k, "k_FF", ["list[float]", "list[float]"], [xs, ys]);
}
{ // review B2: [7, 8], then an Array viewing [1, 2] at the arena base
  const k = await inst("k_FA");
  const a = new Float64Array(k.exports.memory.buffer, base(k), 2); a[0] = 1; a[1] = 2;
  o.B2 = run(k, "k_FA", ["list[float]", "Array[float64]"], [[7, 8], a]);
}
{ // the position axis of B1: a 2-D row getter at param 0 writes xs[0] = 9 of param 1
  const k = await inst("k_MF");
  const xs = [2]; const rows = []; const r0 = new Float64Array([1]);
  Object.defineProperty(rows, 0, { get() { xs[0] = 9; return r0; }, enumerable: true }); rows.length = 1;
  o.B1swap = run(k, "k_MF", ["Array[float64, 2]", "list[float]"], [rows, xs]);
}
{ // rows over the arena base (the staged path)
  const k = await inst("k_MF"); const b = base(k), m = k.exports.memory.buffer;
  const r0 = new Float64Array(m, b, 2), r1 = new Float64Array(m, b + 16, 2); r0.set([1, 2]); r1.set([3, 4]);
  o.rowsArena = run(k, "k_MF", ["Array[float64, 2]", "list[float]"], [[r0, r1], [5]]);
}
{ // own-top: no growth, the caller's view stays attached
  const k = await inst("k_AF"); const m = k.exports.memory.buffer;
  const a = new Float64Array(m, m.byteLength - 16, 2); a.set([1, 2]);
  const p0 = m.byteLength >> 16;
  o.ownTop = run(k, "k_AF", ["Array[float64]", "list[float]"], [a, [5]]);
  o.ownTopAfter = p0 + "->" + (k.exports.memory.buffer.byteLength >> 16) + "|" + a.length;
}
OB.emit(o);
'''


@pytest.mark.parametrize("host", HOSTS)
def test_review_witnesses_r3(built3, host):
    """The review's three witnesses (blockers 1 and 2 here; blocker 3 is the bench) and the re-audit's two, as the
    kernels of this generator: each against CPython's value, or, where it passes a view of the kernel's own memory, the
    keyed refusal."""
    node, d = built3
    w = d / "e29d3_witness.mjs"
    w.write_text(WITNESS_JS, encoding="utf-8")
    mod = _module(host)
    p = subprocess.run([node, str(w), str(mod), json.dumps(export_names(mod)), str(d / "__pythscribe__"), str(OBSERVER)],
                       capture_output=True, text=True, timeout=600)
    assert p.returncode == 0, p.stderr[-2000:]
    o = json.loads(p.stdout.strip().splitlines()[-1])
    import numpy as np
    ns = _oracle_ns3()
    # B1, B2, rowsArena and ownTop pass a view of the kernel's own memory: refused by key (the argument named, nothing
    # allocated, so memory does not grow and the caller's view stays attached); B1swap is CPython's value
    ref = lambda fn, where: {"raw": {"js": "error", "name": "RangeError", "message": alias_message(fn, where), "args": None}}  # noqa: E731
    want = {
        "B1": ref("k_FF", "param 1"),
        "B2": ref("k_FA", "param 1"),
        "B1swap": {"obs": J.observe(ns["k_MF"](np.array([[1.0]]), [9.0]))},
        "rowsArena": ref("k_MF", "param 0 row 0"),
        "ownTop": ref("k_AF", "param 0"),
    }
    print(f"E29D3-WITNESS host={host} " + " ".join(f"{k}={o[k]}" for k in want))
    assert all(JD.matches(want[k], {"raw": o[k]}) for k in want), {k: o[k] for k in want}
    assert o["ownTopAfter"] == "1->1|2"


GLUE3_JS = r"""// The npm glue lane of the round-3 generator: the same rows (JS-heap placements, no growth), each through the
// kernel's own glue module, imported fresh per row (a fresh instance).
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const [, , planPath, outPath, observerPath] = process.argv;
const OB = await import(pathToFileURL(observerPath).href);
const P = JSON.parse(readFileSync(planPath, "utf8"));
const valsOf = (kind, n, seed) => { const o = new Array(n); for (let k = 0; k < n; k++) o[k] = kind === "I" ? (k * 5 + seed) % 97 : kind === "B" ? ((k * 3 + seed) % 2) === 0 : ((k * 7 + seed) % 50) * 0.5; return o; };
const WRITE = { F: 77.5, A: 77.5, M: 77.5, I: 777 };
const out = [];
let seq = 0;
for (const row of P.rows) {
  const rec = { id: row.id };
  const g = await import(pathToFileURL(`${P.art}/${row.fn}/${row.fn}.glue.js`).href + `?r=${seq++}`);
  const m = row.kinds.length;
  let hookRuns = 0, landed = null;
  const objs = [];
  const act = () => {
    const t = row.hook.t, k = row.kinds[t], o = objs[t];
    if (row.hook.act === "p") { if (k === "M") o.push(new Float64Array(row.sizes[t][1]).fill(WRITE.M)); else o.push(k === "B" ? true : WRITE[k]); landed = true; return; }
    if (k === "M") { o[0][0] = WRITE.M; landed = true; return; }
    o[0] = k === "B" ? !o[0] : k === "I" && o instanceof BigInt64Array ? BigInt(WRITE.I) : WRITE[k];
    landed = true;
  };
  const hook = () => { hookRuns++; if (hookRuns === 1) act(); };
  for (let j = 0; j < m; j++) {
    const k = row.kinds[j], hooked = row.hook.h === j;
    const n = k === "M" ? row.sizes[j][0] * row.sizes[j][1] : row.sizes[j];
    const v = valsOf(k, n, row.seed + j);
    let o;
    if (k === "M") {
      const [nr, nc] = row.sizes[j];
      const rows = []; for (let r = 0; r < nr; r++) rows.push(Float64Array.from(v.slice(r * nc, (r + 1) * nc)));
      o = rows.slice();
      if (hooked) { const hr = row.hook.r < 0 ? nr - 1 : 0; const rh = rows[hr]; Object.defineProperty(o, hr, { get() { hook(); return rh; }, enumerable: true, configurable: true }); }
    } else if (k === "A") {
      o = Float64Array.from(v);
      if (hooked) Object.defineProperty(o, "constructor", { get() { hook(); return Float64Array; }, configurable: true });
    } else {
      o = v.slice();
      if (hooked && row.hook.how === "proxy") o = new Proxy(o, { get(tg, key) { if (key === "0") hook(); return tg[key]; } });
      // the accessor has a setter: the glue writes every list back after the call, a read-only kernel's too
      // (B-e29d-2), and a getter-only element would make that write-back throw
      else if (hooked) { let v0 = o[0]; Object.defineProperty(o, 0, { get() { hook(); return v0; }, set(x) { v0 = x; }, enumerable: true, configurable: true }); }
    }
    objs.push(o);
  }
  try { rec.raw = OB.observe(g[row.fn](...objs)); } catch (e) { rec.raw = OB.observeError(e); }
  rec.hookRuns = hookRuns; rec.landed = landed; rec.fired = 0; rec.grew = false;
  out.push(rec);
}
writeFileSync(outPath, JSON.stringify({ rows: out }));
"""


GLUE_LEN_REFUSAL = ("@wasm out-parameter list length changed", "@wasm 2-D array out-parameter row count changed")


def judge_glue3(ns: dict, rows: list[dict], got: list[dict]) -> dict:
    """The glue lane's judge: the ORDER (every value CPython's), with the glue's two pre-existing, separate gaps
    counted, not judged: it reads an element more than once (`hookRuns` > 1: its element walk is not read-once), and it
    writes every list back after the call, so a list a LATER hook appended to after its marshal is refused there
    (`out-parameter list length changed`, its loud contract)."""
    wrong, multi, lenref = [], 0, 0
    for r, g in zip(rows, got):
        hk = r["hook"]
        vs, shapes = at_turn(r, g)
        want = expected3(ns, r, vs, shapes)
        multi += g["hookRuns"] > 1
        e = JD.err_of(g["raw"])
        if e is None:
            ok = JD.matches({"obs": J.observe(want)}, g) and g["hookRuns"] >= 1
        else:
            ok = hk["act"] == "p" and hk["h"] > hk["t"] and any(x in e["message"] for x in GLUE_LEN_REFUSAL)
            lenref += ok
        if not ok:
            wrong.append((r["id"], r["fn"], r["hook"], r["sizes"], want, g))
    return {"wrong": wrong, "multi": multi, "lenref": lenref}


def test_glue_order_rows_equal_cpython(built3):
    """The npm glue (its instance is module-private, so the ownership arms cannot arise there): the order rule, over
    every hook row of the generator that keeps its arguments on the JS heap and does not grow memory (the glue's
    growth arms are loud and reported, B-e29d-1)."""
    node, d = built3
    rows = [r for r in plan3() if r["hook"] and r["hook"]["act"] in ("w", "p") and set(r["place"]) <= {"plain"}]
    got = _run_glue3(node, d, d / "__pythscribe__", rows, "lane")
    r = judge_glue3(_oracle_ns3(), rows, got)
    print(f"E29D3-GLUE rows={len(rows)} wrong={len(r['wrong'])} hook-read-more-than-once={r['multi']} "
          f"length-refused-at-write-back={r['lenref']}")
    assert not r["wrong"], r["wrong"][:4]


def _run_glue3(node: str, d: Path, art: Path, rows: list[dict], tag: str) -> list[dict]:
    plan = d / f"plan3_glue_{tag}.json"
    outp = d / f"out3_glue_{tag}.json"
    plan.write_text(json.dumps({"art": str(art), "rows": rows}), encoding="utf-8")
    runner = d / "e29d3_glue.mjs"
    runner.write_text(GLUE3_JS, encoding="utf-8")
    p = subprocess.run([node, "--max-old-space-size=3072", str(runner), str(plan), str(outp), str(OBSERVER)], capture_output=True,
                       text=True, timeout=3600)
    assert p.returncode == 0, p.stderr[-3000:]
    return json.loads(outp.read_text(encoding="utf-8"))["rows"]


def test_glue_order_control_goes_red(built3, tmp_path):
    """The glue lane's paired control: the same rows over glues whose marshal lines are re-sorted every list first
    (the emitter's order before round 3) go RED."""
    import shutil
    node, d = built3
    rows = [r for r in plan3() if r["hook"] and r["hook"]["act"] == "w" and set(r["place"]) <= {"plain"}
            and "A" in r["kinds"] or (r["hook"] and r["hook"]["act"] == "w" and set(r["place"]) <= {"plain"} and "M" in r["kinds"])]
    art = tmp_path / "glue_lists_first"
    line = re.compile(r"^\s*const __wb_arg_\d+ = __(list|array)_to_wasm\(.*$", re.M)
    for fn in sorted({r["fn"] for r in rows}):
        shutil.copytree(d / "__pythscribe__" / fn, art / fn)
        g = art / fn / f"{fn}.glue.js"
        src = g.read_text(encoding="utf-8")
        found = list(line.finditer(src))
        block = src[found[0].start():found[-1].end()]
        lines = block.split("\n")
        assert len(lines) == len(found), fn
        swapped = "\n".join(sorted(lines, key=lambda x: "__array_to_wasm(" in x))
        g.write_text(src.replace(block, swapped), encoding="utf-8")
    got = _run_glue3(node, d, art, rows, "control")
    r = judge_glue3(_oracle_ns3(), rows, got)
    print(f"E29D3-GLUE-CONTROL rows={len(rows)} red={len(r['wrong'])}")
    assert r["wrong"], "the glue lane cannot see a lists-first marshal"


# ------------------------------------------------------------------------------------------- paired controls
MUTANTS3 = {
    # retired: order-early-copy, turn-reads-caller-view, list-view-not-recorded, not-by-value-after-a-view-row,
    # 2d-copy-deferred-to-write, row-dest-not-rederived: the code it mutated was removed; the aliasing contract's
    # mutants are MUTANTS6 in test_e29d6_alias.py
    # ORDER: every list before every Array (main's order) -- the position axis
    "order-lists-first": [("      for (let i = 0; i < paramTypes.length; i++) {\n        const spec = arraySpecs[i];\n",
                           "      for (const i of [...Array(paramTypes.length).keys()].sort((p, q) => (arraySpecs[p] !== undefined ? 1 : 0) - (arraySpecs[q] !== undefined ? 1 : 0))) {\n"
                           "        const spec = arraySpecs[i];\n")],
    # ORDER: a later list's length read up front (main's step 1)
    "order-lengths-up-front": [("  const n0 = __pyLen(a);", "  const n0 = st.upFront.get(i);"),
                               ("    st.layEnd = sp >>> 0;\n",
                                "    st.layEnd = sp >>> 0;\n"
                                "    st.upFront = new Map();\n"
                                "    for (let i = 0; i < paramTypes.length; i++) if (paramTypes[i] in ELEM_BYTES) st.upFront.set(i, __pyLen(arg(i)));\n")],
    # a detached TypedArray read as empty (no refusal)
    "detached-read-as-empty": [("    try { return detached(__pyTABuffer(a)) === true; } catch (e) { return false; }",
                                "    return false;")],
    # ORDER: the per-turn length re-check cut (only a length that moves between the turn's two reads reaches it)
    "per-turn-length-check-cut": [("  if (n !== n0) throw new __pyTypeError(`pythscribe ffi: ${fn} param ${i}: the list's length changed while it was marshalled (${n0} -> ${n}); refused, never written past its buffer`);\n", "")],
    # a 2-D argument read by value (a later 2-D argument follows) staged with its rows shifted by one
    # the 2-D row read twice (main's shape: the getter runs again)
    "row-read-twice": [("      for (let j = 0, o = r * ncols; j < ncols; j++, o++) dest[o] = row[j];", "      { const again = arr[r]; for (let j = 0, o = r * ncols; j < ncols; j++, o++) dest[o] = again[j]; }")],
}


def mutant3(d: Path, name: str) -> Path:
    src = SHIMS["ffi"].read_text(encoding="utf-8")
    for old, new in MUTANTS3[name]:
        assert src.count(old) == 1, f"mutant {name}: its site moved ({old[:70]!r})"
        src = src.replace(old, new, 1)
    p = d / f"list_buffer_m3_{name}.mjs"
    p.write_text(src, encoding="utf-8")
    return p


@pytest.mark.parametrize("name", list(MUTANTS3))
def test_mutant3_goes_red(built3, main3, name):
    node, d = built3
    rows = plan3()
    got = run3(node, d, mutant3(d, name), rows, f"m3_{name}")
    r = judge3(_oracle_ns3(), rows, got, main3)
    print(f"E29D5-ORDER-MUTANT {name} rows_red={len(r['wrong'])} regressions={len(r['regressions'])}")
    out = os.environ.get("E29D_MUTANT_TABLE")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"mutant": name, "red": len(r["wrong"]), "regressions": len(r["regressions"]),
                                 "first": r["wrong"][:1]}, default=str) + "\n")
    assert r["wrong"], f"mutant {name} survived: no generated row went RED"


def test_judge_control_goes_red(built3, main3):
    """The judge's own control: the generated rows judged against a CPython that sees every write (whatever the
    position) must go RED, so the order axis is observable to the judge."""
    node, d = built3
    plan = plan3()
    rows = [r for r in plan if r["hook"] and r["hook"]["act"] == "w" and r["hook"]["h"] > r["hook"]["t"]][:200]
    main = [main3[r["id"]] for r in rows]
    got = run3(node, d, SHIMS["ffi"], rows, "judge_ctl")
    assert not judge3(_oracle_ns3(), rows, got, main)["wrong"]
    flipped = [dict(r, hook=dict(r["hook"], h=-1)) for r in rows]
    assert judge3(_oracle_ns3(), flipped, got, main)["wrong"], "the judge cannot see a write that the order must hide"
    # the former residual class (a later row's getter writes a row already read; round 8 copies each row at its read):
    # every row of it is CPython-right with NO residual admitted, and main (which reads the rows again after the last
    # row's read) observes the write, so judged as head main's records are WRONG there
    ws = [r for r in plan if heap_row_written_after_read(r)]
    wmain = [main3[r["id"]] for r in ws]
    wgot = run3(node, d, SHIMS["ffi"], ws, "judge_ctl_ws")
    real = judge3(_oracle_ns3(), ws, wgot, wmain)
    assert ws and not real["wrong"] and not real["residual"]
    obs = observe3(_oracle_ns3(), ws, wgot, wmain)
    assert not judge_contract(obs, residual=lambda c: False)["wrong"]
    # (main carries this fix since the e29d merge 23e663d9c, so `origin/main`'s reading is CPython-right now: the
    # control reads the class through main's shim as it was BEFORE that merge, frozen -- sweep18b A53)
    pre = ffi_shim(BEFORE_E29D, d / "list_buffer_pre_e29d.mjs")
    wpre = run3(node, d, pre, ws, "judge_ctl_pre")
    assert judge3(_oracle_ns3(), ws, wpre, wpre)["wrong"], "main's (pre-e29d) reading of the class must be RED"
    # a planted type change (the int observed as the str of it): RED on every row of the class
    other = [{**g, "raw": {"js": "string", "v": g["raw"]["digits"] if "digits" in g["raw"] else "x"}} if g["raw"].get("js") != "error" else g for g in wgot]
    assert len(judge3(_oracle_ns3(), ws, other, wmain)["wrong"]) == sum(1 for g in wgot if g["raw"].get("js") != "error")
