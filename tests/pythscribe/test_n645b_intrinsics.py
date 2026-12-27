"""The marshal path runs no caller code between an argument's own read and its refusal or copy, whatever built-in the
caller replaced after the shim loaded; and a shared memory's superseded buffers are this memory's (#645, round 2).

Family I (replaced intrinsics), generated: `n645b_intrinsics_core.js` enumerates, by introspection of the running realm,
every caller-replaceable global binding and every caller-replaceable own property (string and symbol keys) of every
built-in constructor, namespace and prototype, and replaces each in turn by a counting Proxy, a subclass and an
accessor (each where the property allows it). With the replacement installed every case of the corpus (`plan_i`: every
arm of the marshal: 2-D rows plain / wide / accessor / cross-realm growth / DataView / nested / ragged / wrong dtype /
a subclass / an own `constructor` / a swapped prototype; 1-D; the three list kinds plain / whole / accessor / aliasing /
refused; scalars; two lists; str; argument records; read-back) runs through `call`; each hook call made inside the
marshal window (from `call`'s entry to the kernel's own export call, or to `call`'s throw; the corpus's own caller code
pauses it) is counted and attributed to the shim function on the stack. Judged: on head, every hook call is inside a
block synced verbatim with the npm glue (the functions of the `settleCall` / str-codec / float-box-registry regions and
the `ALIAS_SCAN_JS` text of `bridge.rs`, derived from the shim source, never listed by hand), and every observation
equals head's own observation without the replacement; the baseline (no replacement) equals main's on every case but
the cross-realm and superseded-shared-buffer rows this branch refuses. The paired controls: `origin/main` and round 1's
head (`00893c0b`) reach replaced intrinsics outside those blocks (RED), round 1 the realm's `Uint8Array` (the review's
blocker). Conditions: the four hosts, each under the browser condition too, and headless Chrome (an iframe's realm).

The review's witnesses (SPOT, `spot_i`): `globalThis.Uint8Array` replaced by a Proxy whose `construct` changes a row,
by a subclass doing the same, and by one returning an object whose `0` getter throws: head returns main's 10 and runs
none of them; round 1 returns 37 / 37 / a `SyntaxError` (RED).

Family S (superseded buffers), generated (`plan_s`): 1 to 3 growths x shared / unshared memory x the datum's position
(row 0 / row 1 of `t2`, row 1 of `lt`, element 1 of `fs`, the 1-D argument of `t1`) x the buffer viewed (every
superseded one and the current one) x when (an accessor of the datum grows the memory during the call, or it grew
before) x the view (Float64Array, DataView, an array holding a view), every buffer obtained through ANOTHER realm's
getter. Judged: shared, every row is THE keyed refusal naming the datum, nothing allocated, no kernel call; unshared,
a superseded buffer is detached: a loud refusal, no kernel call; the current one the keyed refusal. Silent values: 0.
The paired control: main (and round 1) accept the shared superseded rows (allocation + kernel call: RED).

Observations go to `$N645B_OBS_DIR` (default `plans/n645b_observations/`) with `N645B_RECORD=1`; the evidence's numbers
and quoted values are printed by `plans/n645b_evidence.py` from those files alone.
"""
from __future__ import annotations

import gzip
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from _dev_tree import dev_history
from conftest import gate, gate_node
from test_e29d8_boundary import KERNELS as KERNELS8, OBSERVER  # noqa: F401
from _old_shims import BEFORE_N645, N645_ROUND1, shims_at

# sweep18b A56: main carries #645 (this branch's refusals) since `Merge cloud/n645` de1d1cdd5; the paired control's
# "main" is main as it was BEFORE that merge, frozen


@pytest.fixture(scope="module")
def main8(tmp_path_factory) -> dict:
    return shims_at(tmp_path_factory.mktemp("n645bpre"), BEFORE_N645)
from test_e29d_growth import ROOT, SHIMS, chunk_path, export_names

KEY = "arg-aliases-linear-memory"
HERE = Path(__file__).resolve().parent
CORE = HERE / "n645b_intrinsics_core.js"
OBS_DIR = Path(os.environ.get("N645B_OBS_DIR") or ROOT / "plans" / "n645b_observations")
BASE_HOSTS = [*SHIMS, "gradio-chunk"]
NODE_CONDS = [*BASE_HOSTS, *(h + "+browser" for h in BASE_HOSTS)]
CHROME_CONDS = [h + "+chrome" for h in BASE_HOSTS]
CONDITIONS = [*NODE_CONDS, *CHROME_CONDS]
# family S also runs with the `SharedArrayBuffer` global deleted before the shim loads (Node), as a page that is not
# cross-origin isolated has it: shared memories exist, their buffers are SharedArrayBuffers
S_CONDITIONS = [*CONDITIONS, *(h + "+nosab" for h in BASE_HOSTS)]
KERNELS = KERNELS8 + '''

@wasm
def ll(xs: list[float], ys: list[int]) -> float:
    s = 0.0
    for i in range(len(xs)):
        s = s + xs[i]
    return s + len(ys)


@wasm
def sl(s: str, xs: list[float]) -> int:
    return len(s) + len(xs)


@wasm
def bt(xs: list[float]) -> bool:
    return len(xs) > 1


@wasm
def ss(s: str) -> str:
    return s
'''
TYPES = {"fs": ["list[float]"], "isum": ["list[int]"], "bc": ["list[bool]"], "t1": ["Array[float64]"],
         "t2": ["Array[float64, 2]"], "lt": ["list[float]", "Array[float64, 2]"], "fx": ["float"], "gl": ["int", "list[float]"],
         "sc1": ["Array[float64]"], "sc2": ["Array[float64, 2]"], "ll": ["list[float]", "list[int]"], "sl": ["str", "list[float]"],
         "bt": ["list[float]"], "ss": ["str"]}
RT = {"fs": "float", "isum": "int", "bc": "int", "t1": "float", "t2": "float", "lt": "float", "fx": "float", "gl": "int",
      "sc1": "None", "sc2": "None", "ll": "float", "sl": "int", "bt": "bool", "ss": "str"}


def _case(k: str, fn: str, **kw) -> dict:
    return {"k": k, "fn": fn, "types": TYPES[fn], "rt": RT[fn], **kw}  # `types` / `rt` in kw override


def plan_i() -> list[dict]:
    """The corpus of family I: one case per arm of the marshal path (the arms of `call`'s read phase and commit)."""
    out = [_case("rows", "t2", w=2), _case("rows", "t2", w=17), _case("rows-getter-js", "t2"), _case("rows-getter-js", "t2", grow=1),
           _case("rows-getter-foreign", "t2", g=1, at="8192", fix=True), _case("rows-getter-foreign", "t2", g=0, at="sp8", fix=True),
           _case("rows-getter-foreign", "t2", g=1, at="8192", shared=True, fix=True)]
    for n in (1, 2, 3):
        for pos in range(n):
            out.append(_case("sup", "t2", g=1, n=n, pos=pos, when="during", view="f64"))
            # (round 4: a shared memory's buffer between two growths outside the shim, taken through another realm's
            # getter, was never seen by the shim: the documented residual, main's outcome; no longer a fixed row)
            out.append(_case("sup", "t2", g=1, n=n, pos=pos, when="during", view="f64", shared=True))
    out += [_case("rows-dv", "t2"), _case("rows-nested-mem", "t2"), _case("rows-mem", "t2", g=0), _case("rows-mem", "t2", g=1),
            _case("rows-ragged", "t2"), _case("rows-f32", "t2"), _case("rows-empty", "t2"), _case("rows-subclass", "t2"),
            _case("rows-own-ctor", "t2"), _case("rows-proto-swapped", "t2"),
            _case("a1", "t1", w=3), _case("a1-mem", "t1"), _case("a1-f32", "t1"),
            _case("fs", "fs", w=3), _case("fs", "fs", w=40), _case("fs-whole", "fs", w=5), _case("fs-getter", "fs"),
            _case("fs-mem", "fs"), _case("fs-bad", "fs"),
            _case("isum", "isum", w=3), _case("isum", "isum", w=11), _case("isum-i32", "isum", w=4), _case("isum-big", "isum"),
            _case("isum-bool", "isum"), _case("bc", "bc", w=10), _case("fx", "fx", x=1.5), _case("lt", "lt"), _case("gl", "gl"),
            _case("sc1", "sc1"), _case("sc2", "sc2"), _case("ll", "ll"), _case("ll", "ll", same=True), _case("ll-whole", "ll"),
            _case("ll-whole", "ll", alias=True), _case("sl", "sl", s="abc"), _case("sl", "sl", s="a\ud800"),
            _case("rows", "t2", w=2, record=True), _case("fs", "fs", w=3, record=True),
            _case("sc1", "sc1", readBack=[0]), _case("fs", "fs", w=3, readBack=[0]),
            # the refusal and edge arms of the path (the corpus reaches every branch of the changed functions)
            _case("sc1", "sc1", readBack=[0], rbKind="set"), _case("sc1", "sc1", readBack=[0], rbKind="iter"),
            _case("fs", "fs", w=3, readBack=[0], rows="null"), _case("fs", "fs", w=3, rows="none"),
            _case("fs", "fs", w=3, rows="empty"), _case("fs", "fs", w=3, rows="badmut"), _case("fs", "fs", w=3, rows="frozen"),
            _case("fs", "fs", w=3, opts={"frozen": True}), _case("fs", "fs", w=3, callFn="nosuchfn"),
            _case("fx", "fx", x=1.5, readBack=[0]), _case("fx", "fx", x=1.5, noRt=True), _case("fx", "fx", x=1.5, rt="complex"),
            _case("plain", "fx", types=["complex"], args=[1.5]), _case("plain", "fx", types=["Array[complex]"], args=[1.5]),
            _case("plain", "fx", types=["Array[float64, 3]"], args=[1.5]), _case("plain", "fx", types=[""], args=[1.5]),
            _case("plain", "fx", types=["float", "float"], args=[1.5]), _case("fx", "fx", x=1.5, badRecord=True),
            _case("fs", "fs", w=3, noalloc=True), _case("fx", "fx", x=1.5, nomem=True), _case("rows", "t2", w=2, emptymem=True),
            _case("rows", "t2", w=2, freeze=True), _case("fs", "fs", w=20000), _case("fs-huge", "fs"),
            _case("fs-detached", "fs"), _case("fs-grows-list", "fs"), _case("isum-str", "isum"), _case("isum-unsafe", "isum"),
            _case("isum-bigout", "isum"), _case("bc-bad", "bc"), _case("lt-scan", "lt"),
            _case("a1-subf32", "t1"), _case("a1-dv-ctor", "t1"), _case("a1-dv-ctor", "t1", bpe=True), _case("a1-number", "t1"),
            _case("rows-number", "t2"), _case("rows-own-ctor-getter", "t2"), _case("rows-sparse-mem", "t2"),
            *(_case("sc2-reread", "sc2", second=w) for w in ("number", "this", "foreign")),
            _case("sc2-reread", "sc2", second="shared-old", shared=True),
            _case("rows-own-setter-only", "t2"), _case("a1-own-ctor", "t1"), _case("a1-own-ctor-getter", "t1"), _case("a1-own-setter-only", "t1"), _case("rows-foreign-sab", "t2", bytes=16, shared=True),
            _case("rows-foreign-sab", "t2", bytes=65536 * 64, shared=True), _case("lt", "lt", rows="unsorted"),
            _case("fx", "fx", x=1.5, badRecord="number"), _case("lt-lower-hp", "lt"), _case("fs-length-moves", "fs"),
            _case("isum-grows-list", "isum"), _case("fs", "fs", w=3, rows="null", opts={"frozen": True}),
            _case("bt", "bt"), _case("ss", "ss", s="abc"), _case("ss", "ss", s="", rt="str | None"),
            _case("ss", "ss", s="abc", freeze=True)]
    for i, c in enumerate(out):
        c["id"] = i
    return out


# Family W (baseline only, head equal to main): the element walks' arms, from their own unroll widths (`__pyF64ListIn`
# reads 32 slots per block, `__pyI64ListIn` / `__pyBoolListIn` 8; read from the shim's `for (; k + W <= n; k += W)`)
def _widths() -> dict:
    src = SHIMS["ffi"].read_text(encoding="utf-8")
    out = {}
    for name, key in (("__pyF64ListIn", "f"), ("__pyI64ListIn", "i"), ("__pyBoolListIn", "b")):
        body = src[src.index(f"function {name}("):]
        m = re.search(r"for \(; k \+ (\d+) <= n; k \+= (\d+)\)", body)
        assert m and m[1] == m[2]
        out[key] = int(m[1])
    return out


def plan_w() -> list[dict]:
    fn = {"f": "fs", "i": "isum", "b": "bc"}
    out = []
    for kind, w in _widths().items():
        for j in range(w):
            out.append(_case("walk", fn[kind], list=kind, n=w, bad=j, growAt=-1))      # refused at slot j
            out.append(_case("walk", fn[kind], list=kind, n=w, bad=-1, growAt=j))      # a growth at slot j
            if j > 0:
                out.append(_case("walk", fn[kind], list=kind, n=w, bad=j, growAt=j - 1))  # a growth, then refused
        tail = w + 3
        out.append(_case("walk", fn[kind], list=kind, n=tail, bad=w + 1, growAt=-1))
        out.append(_case("walk", fn[kind], list=kind, n=tail, bad=-1, growAt=w + 1))
        if kind == "b":
            out += [_case("walk", "bc", list="b", n=w, bad=-1, growAt=-1, allb=v) for v in (True, False)]
    for i, c in enumerate(out):
        c["id"] = i
    return out


S_SITES = [("t2", 0), ("t2", 1), ("lt", 1), ("fs", 1), ("t1", 0)]


def s_where(c: dict) -> str:
    fn, g = c["fn"], c["g"]
    base = {"t2": f"param 0 row {g}", "lt": "param 1 row 1", "fs": "param 0[1]", "t1": "param 0"}[fn]
    return base + ("[0]" if c["view"] == "nested" else "")


def plan_s() -> list[dict]:
    """Family S: growths x memory kind x the datum's site x the buffer viewed x when x the view."""
    out = []
    for n in (1, 2, 3):
        for shared in (True, False):
            for fn, g in S_SITES:
                for pos in range(n + 1):
                    for when in ("during", "before"):
                        for view in ("f64", "dv", "nested"):
                            if fn == "t1" and view == "nested":
                                continue  # a 1-D argument holding an array is not an Array argument (refused as such)
                            c = _case("sup", fn, g=g, n=n, pos=pos, when=when, view=view, shared=shared)
                            c["current"] = pos == n
                            c["where"] = s_where(c)
                            out.append(c)
    for i, c in enumerate(out):
        c["id"] = i
    return out


# ------------------------------------------------------------------------------------------- the synced blocks
_MARKERS = [("// <settleCall:begin>", "// <settleCall:end>"), ("// <pyths-str-codec:begin>", "// <pyths-str-codec:end>"),
            ("// <pyths-float-box-registry:begin>", "// <pyths-float-box-registry:end>")]
_DEF = re.compile(r"(?:^|\n)\s*(?:function\s+([\w$]+)|class\s+([\w$]+)|const\s+([\w$]+)\s*=\s*(?:\([^)]*\)|[\w$]+)\s*=>)")


def synced_functions(src: str) -> set[str]:
    """The functions defined inside the blocks the shim carries verbatim from `crates/pyths_codegen_wasm/src/`
    (`settleCall`, the str codec, the float-box registry) and in `bridge.rs`'s `ALIAS_SCAN_JS` text."""
    spans = []
    for a, b in _MARKERS:
        i, j = src.index(a), src.index(b)
        spans.append(src[i:j])
    bridge = (ROOT / "crates" / "pyths_codegen_wasm" / "src" / "bridge.rs").read_text(encoding="utf-8")
    m = re.search(r'pub const ALIAS_SCAN_JS: &str = "((?:[^"\\]|\\.)*)";', bridge)
    assert m is not None
    alias = m.group(1).encode("utf-8").decode("unicode_escape")
    assert alias in src, "the shim no longer carries ALIAS_SCAN_JS verbatim"
    spans.append(alias)
    out = set()
    for sp in spans:
        for mm in _DEF.finditer(sp):
            out.add(next(g for g in mm.groups() if g))
    return out


# The synced functions that may still reach a replaced intrinsic, each because it reaches it through its OWN code on a
# value it is handed and the shim cannot route that through a captured form without editing the block (one text with the
# glue): the str codec (`s.isWellFormed`, the encoder, the record's views), the G3 alias scan (`ArrayBuffer.isView`, the
# views' `buffer` / `byteOffset` / `byteLength`) and the boundary-fault classes (`this.name = ...` at the refusal's
# construction). Every other synced function (`settleCall`, `__pyAlloc8`, `__pyAllocRaw`, `__check_err`, ...) is
# reached with the captured status record and must reach nothing.
RESIDUAL = frozenset({"__pyStrToRecord", "__pyStrWellFormed", "__gOverlap", "__gAliased", "PythsBoundaryFault", "PythsHeapExhausted"})


def residual_functions(src: str) -> set[str]:
    syn = synced_functions(src)
    assert RESIDUAL <= syn, sorted(RESIDUAL - syn)  # every residual one really is a synced block's
    return set(RESIDUAL)


# ------------------------------------------------------------------------------------------- builds and shims
@pytest.fixture(scope="module")
def built645b(tmp_path_factory):
    node = gate_node()
    from pythscribe.build import build_module
    d = tmp_path_factory.mktemp("n645b")
    src = d / "kernels.py"
    src.write_text(KERNELS, encoding="utf-8")
    try:
        build_module(src, force=True, quiet=True)
    except Exception as e:  # noqa: BLE001 -- the compiler is a precondition of this gate
        gate(False, f"the @wasm build is required: {e}")
    return node, d


@pytest.fixture(scope="module")
def round1(tmp_path_factory) -> dict:
    return shims_at(tmp_path_factory.mktemp("n645b_r1"), N645_ROUND1)


def head_module(host: str) -> Path:
    return chunk_path() if host == "gradio-chunk" else SHIMS[host]


# ------------------------------------------------------------------------------------------- runners
# The Node runner (written next to the build at run time): argv = shim URL, artifacts dir, call export, instantiate
# export, cases JSON path, core script path, [from, to]
NODE_RUNNER = r'''// Node runner of the replaced-intrinsic witness: argv = shim URL, artifacts dir, call export, instantiate export,
// cases JSON path, core script path, [from, to]. The other realm is a `vm` context. Prints the result through the
// observer's own writer.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { observe, observeError, emit } from "__OBSERVER__";

if (process.env.E29D8_BROWSER === "1") delete process.getBuiltinModule; // the browser condition: no Node probe
// the hidden-global condition (a page that is not cross-origin isolated): no `SharedArrayBuffer` global, shared memories still
if (process.env.N645B_NO_SAB === "1") delete globalThis.SharedArrayBuffer;
// an engine without threads: no SharedArrayBuffer, and no shared memories
if (process.env.N645B_NO_THREADS === "1") {
  delete globalThis.SharedArrayBuffer;
  const RealMem = WebAssembly.Memory;
  const M = function Memory(d) {
    if (d && d.shared) throw new TypeError("WebAssembly.Memory: shared memories are not supported");
    return Reflect.construct(RealMem, [d], new.target || M);
  };
  M.prototype = RealMem.prototype;
  WebAssembly.Memory = M;
}
const ctx = vm.createContext({});
const fbuf = vm.runInContext("Object.getOwnPropertyDescriptor(WebAssembly.Memory.prototype, 'buffer').get", ctx);
const RApply = Reflect.apply;
const realm = { buf: (m) => RApply(fbuf, m, []) };
const [shimUrl, art, callName, instName, casesPath, corePath, from, to] = process.argv.slice(2);
const cases = JSON.parse(readFileSync(casesPath, "utf-8"));
const fns = [];
for (const c of cases) if (!fns.includes(c.fn)) fns.push(c.fn);
const modules = {};
for (const fn of fns) modules[fn] = await WebAssembly.compile(readFileSync(`${art}/${fn}/${fn}.wasm`));
const mod = await import(shimUrl);
// the observation equality, hook-free (the observer's records are plain objects of primitives)
const RGOPD = Reflect.getOwnPropertyDescriptor, ROwnKeys = Reflect.ownKeys;
function eq(a, b) {
  if (a === b) return true;
  if (typeof a !== "object" || typeof b !== "object" || a === null || b === null) return false;
  const ka = ROwnKeys(a), kb = ROwnKeys(b);
  if (ka.length !== kb.length) return false;
  for (let i = 0; i < ka.length; i++) {
    const da = RGOPD(a, ka[i]), db = RGOPD(b, ka[i]);
    if (db === undefined || !eq(da.value, db.value)) return false;
  }
  return true;
}
vm.runInThisContext(readFileSync(corePath, "utf-8"));
const out = await globalThis.__n645bRun(mod[callName], mod[instName], modules, realm, observe, observeError, {
  cases, eq, shimMark: shimUrl.slice(shimUrl.lastIndexOf("/") + 1), skipGlobals: ["process", "global", "globalThis", "console"],
  from: from === undefined ? 0 : Number(from), to: to === undefined ? undefined : Number(to),
  only: process.env.N645B_ONLY === "none" ? [] : undefined,
});
emit(out);
'''
CHROME_DRIVER = r'''
const http = require("node:http"), fs = require("node:fs"), path = require("node:path");
const { chromium } = require("playwright");
const [shimDir, art, shimName, callName, instName, casesPath, observerPath, corePath, only] = process.argv.slice(2);
const types = { ".mjs": "text/javascript", ".js": "text/javascript", ".wasm": "application/wasm", ".html": "text/html" };
const cases = fs.readFileSync(casesPath, "utf-8");
const fns = [...new Set(JSON.parse(cases).map((c) => c.fn))];
const page = `<!doctype html><meta charset="utf-8"><iframe id="f" src="about:blank"></iframe>
<script src="/core.js"></script><script type="module">
import * as mod from "/shim/${shimName}";
import { observe, observeError } from "/obs/v8_observe.mjs";
const w = document.getElementById("f").contentWindow;
const fbuf = Object.getOwnPropertyDescriptor(w.WebAssembly.Memory.prototype, "buffer").get;
const RApply = Reflect.apply, RGOPD = Reflect.getOwnPropertyDescriptor, ROwnKeys = Reflect.ownKeys;
const realm = { buf: (m) => RApply(fbuf, m, []) };
function eq(a, b) {
  if (a === b) return true;
  if (typeof a !== "object" || typeof b !== "object" || a === null || b === null) return false;
  const ka = ROwnKeys(a), kb = ROwnKeys(b);
  if (ka.length !== kb.length) return false;
  for (let i = 0; i < ka.length; i++) { const da = RGOPD(a, ka[i]), db = RGOPD(b, ka[i]); if (db === undefined || !eq(da.value, db.value)) return false; }
  return true;
}
const cases = await (await fetch("/cases.json")).json();
const labels = "${only}" === "none" ? [] : await (await fetch("/labels.json")).json();
const modules = {};
for (const fn of ${JSON.stringify(fns)}) modules[fn] = await WebAssembly.compile(await (await fetch("/art/" + fn + "/" + fn + ".wasm")).arrayBuffer());
try {
  const opts = { cases, eq, shimMark: "${shimName}", skipGlobals: ["window", "self", "document", "globalThis", "console", "frames", "parent", "top", "location", "navigator"] };
  opts.only = labels;
  window.__out = await globalThis.__n645bRun(mod["${callName}"], mod["${instName}"], modules, realm, observe, observeError, opts);
} catch (e) { window.__out = { error: String(e && e.stack || e) }; }
</script>`;
const srv = http.createServer((req, res) => {
  const u = decodeURIComponent(new URL(req.url, "http://x").pathname);
  let body = null, file = null;
  if (u === "/" || u === "/index.html") body = page;
  else if (u === "/cases.json") body = cases;
  else if (u === "/core.js") file = corePath;
  else if (u === "/labels.json" && only !== "none") file = only;
  else if (u === "/obs/v8_observe.mjs") file = observerPath;
  else if (u.startsWith("/shim/")) file = path.join(shimDir, u.slice(6));
  else if (u.startsWith("/art/")) file = path.join(art, u.slice(5));
  if (file !== null) { try { body = fs.readFileSync(file); } catch (e) { res.writeHead(404); res.end(); return; } }
  if (body === null) { res.writeHead(404); res.end(); return; }
  res.writeHead(200, { "content-type": types[path.extname(file || "/x.html")] || "application/octet-stream" });
  res.end(body);
});
srv.listen(0, "127.0.0.1", async () => {
  const browser = await chromium.launch();
  try {
    const p = await browser.newPage();
    const errs = [];
    p.on("pageerror", (e) => errs.push(String(e)));
    await p.goto(`http://127.0.0.1:${srv.address().port}/`);
    await p.waitForFunction(() => window.__out !== undefined, null, { timeout: 1500000, polling: 1000 });
    const out = await p.evaluate(() => window.__out);
    if (!out || out.error || !Array.isArray(out.baseline)) throw new Error("page failed: " + JSON.stringify(out).slice(0, 2000) + " " + errs.join("; "));
    process.stdout.write(JSON.stringify(out));
  } finally { await browser.close(); srv.close(); }
});
'''


# Chrome enumerates the targets Node's realm enumerates (the ECMAScript and WebAssembly built-ins and the globals the two
# hosts share; a page's DOM interfaces are not on the marshal path): the label list of a Node run of the same shim
_LABELS: dict = {}


def run_cond(node: str, d: Path, module: Path, cond: str, cases: list[dict], tag: str, only_none: bool = False) -> dict:
    names = export_names(module)
    spec = d / f"n645b_cases_{tag}.json"
    spec.write_text(json.dumps(cases), encoding="utf-8")
    m = module.resolve()
    if cond.endswith("+chrome"):
        drv = d / "n645b_chrome.cjs"
        drv.write_text(CHROME_DRIVER, encoding="utf-8")
        labels = "none"
        if not only_none:
            if "node" not in _LABELS:
                _LABELS["node"] = run_cond(node, d, SHIMS["ffi"], "ffi", cases[:1], "labels")["labels"]
            lp = d / "n645b_labels.json"
            lp.write_text(json.dumps(_LABELS["node"]), encoding="utf-8")
            labels = str(lp)
        argv = [node, str(drv), str(m.parent), str(d / "__pythscribe__"), m.name, names["call"], names["instantiate"], str(spec),
                str(OBSERVER), str(CORE), labels]
        r = subprocess.run(argv, capture_output=True, text=True, timeout=3000, cwd=str(ROOT))
    else:
        env = os.environ.copy()
        env.pop("E29D8_BROWSER", None)
        env.pop("N645B_ONLY", None)
        env.pop("N645B_NO_SAB", None)
        if cond.endswith("+nosab"):
            env["N645B_NO_SAB"] = "1"
        env.pop("N645B_NO_THREADS", None)
        if cond.endswith("+nothreads"):
            env["N645B_NO_THREADS"] = "1"
        if cond.endswith("+browser"):
            env["E29D8_BROWSER"] = "1"
        if only_none:
            env["N645B_ONLY"] = "none"
        runner = d / "n645b_node_runner.mjs"
        if not runner.exists():
            runner.write_text(NODE_RUNNER.replace("__OBSERVER__", OBSERVER.as_uri()), encoding="utf-8")
        argv = [node, str(runner), m.as_uri(), str(d / "__pythscribe__"), names["call"], names["instantiate"], str(spec), str(CORE)]
        r = subprocess.run(argv, capture_output=True, text=True, timeout=3000, env=env)
    gate(r.returncode == 0, f"the n645b runner failed ({tag}): {r.stderr[-3000:]}")
    out = json.loads(r.stdout)
    assert [b["id"] for b in out["baseline"]] == [c["id"] for c in cases]
    return out


def _record(name: str, obj) -> None:
    if os.environ.get("N645B_RECORD") != "1":
        return
    OBS_DIR.mkdir(parents=True, exist_ok=True)
    rows = obj if isinstance(obj, list) else [obj]
    text = "".join(json.dumps(x, sort_keys=True) + "\n" for x in rows)
    (OBS_DIR / f"{name}.jsonl.gz").write_bytes(gzip.compress(text.encode("utf-8"), compresslevel=9, mtime=0))


# ------------------------------------------------------------------------------------------- family I
@pytest.fixture(scope="module")
def observedI(built645b, main8, round1) -> dict:
    node, d = built645b
    cases = plan_i()
    res = {}
    for cond in CONDITIONS:
        host = cond.split("+")[0]
        res[cond] = {"head": run_cond(node, d, head_module(host), cond, cases, f"head_{cond}"),
                     "main": run_cond(node, d, main8[host], cond, cases, f"main_{cond}"),
                     "round1": run_cond(node, d, round1[host], cond, cases, f"r1_{cond}")}
        for rev in ("head", "main", "round1"):
            o = res[cond][rev]
            _record(f"I-{cond}-{rev}", {"cond": cond, "rev": rev, "targets": o["targets"], "installs": o["installs"],
                                        "refused": o["refused"], "cases": cases, "baseline": o["baseline"], "rows": o["rows"]})
    return res


# Round 3 (#645, n645c): a CALLER value is read as main reads it ([[Get]] / the iterator protocol, once), so a replaced
# intrinsic reached THROUGH an argument's own prototype chain (a row's `constructor`, the read-back iterable's
# iterator, the caller's `paramTypes.includes`) runs as on main. Such a hit is allowed exactly at a line the
# marshalling scan lists as a caller-value operation (`n645c_marshal_scan.mjs`), for a target the scan's
# caller-value keys reach on the argument shapes (`test_n645c_rows.arg_targets`); its count against main is judged
# by `test_n645c_rows.py`. Every other hit outside the synced blocks is the shim's own operation running caller code.
def _site_ok(site: str, label: str, synced: set[str], allow: tuple[set, set] | None) -> bool:
    name, _, line = site.partition("@")
    if name in synced:
        return True
    if allow is None:
        return False
    lines, targets = allow
    norm = label.replace("[Symbol.", "@@").replace("]", "") if "[Symbol." in label else label
    return line.isdigit() and int(line) in lines and norm in targets


def judgeI(cond: str, o: dict, cases: list[dict], synced: set[str], allow: tuple[set, set] | None = None) -> dict:
    head, main, r1 = o["head"], o["main"], o["round1"]
    outside = lambda rows, al=None: [r for r in rows if r["hits"] > 0 and any(not _site_ok(s, r["t"], synced, al) for s in r["sites"])]  # noqa: E731
    r = {"cond": cond, "targets": head["targets"], "installs": head["installs"], "cases": len(cases),
         "witnesses": head["installs"] * len(cases), "refused_installs": len(head["refused"]),
         "head_caller_code": len(outside(head["rows"], allow)),
         "head_argument_reads": len([x for x in head["rows"] if x["hits"] > 0 and allow is not None and not outside([x], allow) and outside([x])]),
         "head_synced": sorted({r_["t"] for r_ in head["rows"] if r_["hits"] > 0}),
         "head_not_equal": 0, "post_window_as_main": 0,
         "main_caller_code": len(outside(main["rows"])), "r1_caller_code": len(outside(r1["rows"])),
         "r1_uint8": len([x for x in outside(r1["rows"]) if x["t"] == "globalThis.Uint8Array"]),
         "baseline_differs": [], "baseline_fixed": 0, "baseline_fixed_m3b": 0}
    # an unequal observation with no hook call in the window, after the kernel WAS called with the same allocations and
    # kernel calls as without the replacement, differs only in what the code after the kernel's call did (`settleCall`'s
    # trap classification reads `WebAssembly.RuntimeError`): outside the window, counted apart
    main_rows = {(x["t"], x["v"], x["c"]): x for x in main["rows"]}
    for x in head["rows"]:
        if x["same"]:
            continue
        # round 3: an argument-reached replacement changes what the ARGUMENT's own read answers (a Proxy or subclass
        # VALUE of `constructor` is not the class): main's observation under the same replacement
        mx = main_rows.get((x["t"], x["v"], x["c"]))
        if allow is not None and mx is not None and not mx["same"] and mx.get("raw") == x.get("raw") and mx.get("key") == x.get("key"):
            r["as_main_under_replacement"] = r.get("as_main_under_replacement", 0) + 1
            continue
        b = head["baseline"][x["c"]]
        if x["hits"] == 0 and b["proof"]["kcalls"] >= 1 and x.get("proof") == b["proof"]:
            r["post_window_as_main"] += 1
        else:
            r["head_not_equal"] += 1
    for c, h, m in zip(cases, head["baseline"], main["baseline"]):
        same = h["raw"] == m["raw"] and h.get("key") == m.get("key") and h["proof"] == m["proof"]
        if not same:
            if c.get("fix") and h.get("key") == KEY and h["proof"]["allocs"] == 0 and h["proof"]["kcalls"] == 0:
                r["baseline_fixed"] += 1
            elif m["raw"].get("message") == "__pySABLen is not a function" and h["raw"].get("message") != m["raw"].get("message"):
                # main's crash on a shared memory where the realm hides the SharedArrayBuffer global (RCA M3b)
                r["baseline_fixed_m3b"] += 1
            else:
                r["baseline_differs"].append(c["id"])
    return r


def caller_read_allowance(module: Path) -> tuple[set, set]:
    """(the scan's caller-value lines of `module`, the argument-reached targets): round 3's allowance (see `_site_ok`)."""
    import tempfile
    from test_n645c_rows import arg_targets, scan_json
    with tempfile.TemporaryDirectory() as t:
        ref = Path(t) / "main.mjs"
        ref.write_text(subprocess.run(["git", "-C", str(ROOT), "show", "origin/main:pythscribe/ffi/list_buffer.mjs"], check=True,
                                      capture_output=True, text=True).stdout, encoding="utf-8")
        sj = scan_json(module, ref, Path(t) / "scan.json")
    lines = {o_["line"] for o_ in sj["head"]["ops"]}
    for i, ln in enumerate(module.read_text(encoding="utf-8").splitlines(), 1):
        if "class ReadBackSet extends" in ln:
            lines.add(i)
    # every argument shape of family I: each TypedArray class (its prototype and constructor), plain objects and arrays
    tas = ["Int8Array", "Uint8Array", "Uint8ClampedArray", "Int16Array", "Uint16Array", "Int32Array", "Uint32Array",
           "Float16Array", "Float32Array", "Float64Array", "BigInt64Array", "BigUint64Array"]
    from test_n645c_rows import ARG_PROTOS
    protos = [*ARG_PROTOS, *(t + ".prototype" for t in tas), *tas]
    return lines, set(arg_targets([sj], protos))


def lineI(r: dict) -> str:
    return (f"N645B-I cond={r['cond']} targets={r['targets']} installs={r['installs']} cases={r['cases']} "
            f"witnesses={r['witnesses']} head-caller-code={r['head_caller_code']} head-argument-reads-as-main={r.get('head_argument_reads', 0)} head-not-equal={r['head_not_equal']} "
            f"synced-residual={len(r['head_synced'])} main-caller-code={r['main_caller_code']} "
            f"round1-caller-code={r['r1_caller_code']} round1-Uint8Array={r['r1_uint8']} "
            f"after-the-kernel={r['post_window_as_main']} baseline-fixed={r['baseline_fixed']} "
            f"baseline-fixed-m3b={r['baseline_fixed_m3b']} baseline-differs={len(r['baseline_differs'])}")


# Judged with `caller_read_allowance`, which reads `origin/main`'s shim and the round-3 row module: a
# development-history test, absent from the published tree (as the mutants below).
@dev_history("origin/main")
@pytest.mark.parametrize("cond", CONDITIONS)
def test_n645b_replaced_intrinsics(observedI, cond):
    cases = plan_i()
    host = cond.split("+")[0]
    synced = residual_functions(head_module(host).read_text(encoding="utf-8")) if host != "gradio-chunk" \
        else residual_functions(SHIMS["ffi"].read_text(encoding="utf-8"))
    r = judgeI(cond, observedI[cond], cases, synced, caller_read_allowance(head_module(host)))
    print(lineI(r))
    print(f"N645B-I-RESIDUAL cond={cond} {r['head_synced']}")
    assert r["installs"] > 2000 and r["refused_installs"] == 0
    assert r["head_caller_code"] == 0
    assert r["head_not_equal"] == 0
    assert r["baseline_differs"] == [], r["baseline_differs"]
    assert r["baseline_fixed"] == sum(1 for c in cases if c.get("fix"))
    # the paired controls: main and round 1 reach replaced intrinsics outside the synced blocks; round 1 the realm's
    # Uint8Array (the review's blocker)
    assert r["main_caller_code"] > 0 and r["r1_caller_code"] > 0 and r["r1_uint8"] > 0


def test_n645b_synced_set_is_derived():
    """The synced-function set comes from the shim's markers and bridge.rs; a planted function inside a marker region
    joins it, one outside does not (the attribution cannot be widened by hand)."""
    src = SHIMS["ffi"].read_text(encoding="utf-8")
    base = synced_functions(src)
    assert {"settleCall", "PythsBoundaryFault", "__pyStrToRecord", "__gOverlap", "__gAliased"} <= base
    assert "__pyRows2D" not in base and "call" not in base and "__pyOwnsBuffer" not in base
    planted = src.replace("// <settleCall:end>", "function __plantedInside() {}\n// <settleCall:end>", 1)
    assert "__plantedInside" in synced_functions(planted)


# ------------------------------------------------------------------------------------------- SPOT: the review's witnesses
SPOT = r'''
import { readFileSync } from "node:fs";
const mod = await import(process.argv[2]);
const call = mod[process.argv[4]], instantiate = mod[process.argv[5]];
const bytes = readFileSync(process.argv[3] + "/t2/t2.wasm");
const U8 = globalThis.Uint8Array;
const out = [];
for (const variant of ["proxy", "subclass", "throwing-index"]) {
  const k = await instantiate(new U8(bytes));
  const rows = [new Float64Array([1, 2]), new Float64Array([3, 4])];
  let calls = 0;
  if (variant === "proxy") {
    globalThis.Uint8Array = new Proxy(U8, { construct(t, a, nt) { calls++; rows[1][0] = 30; return Reflect.construct(t, a, nt); } });
  } else if (variant === "subclass") {
    globalThis.Uint8Array = class extends U8 { constructor(...a) { calls++; rows[1][0] = 30; super(...a); } };
  } else {
    globalThis.Uint8Array = new Proxy(U8, { construct(t, a, nt) { calls++; return Object.defineProperty({}, 0, { get() { throw new SyntaxError("index getter"); } }); } });
  }
  let r;
  try { r = { value: call(k, "t2", ["Array[float64, 2]"], [rows], { returnType: "float" }).value }; }
  catch (e) { r = { error: e.name + ": " + e.message }; }
  globalThis.Uint8Array = U8;
  out.push({ variant, ...r, calls });
}
process.stdout.write(JSON.stringify(out));
'''


def run_spot(node: str, d: Path, module: Path, tag: str) -> list[dict]:
    p = d / "n645b_spot.mjs"
    p.write_text(SPOT, encoding="utf-8")
    names = export_names(module)
    r = subprocess.run([node, str(p), module.resolve().as_uri(), str(d / "__pythscribe__"), names["call"], names["instantiate"]],
                       capture_output=True, text=True, timeout=600)
    gate(r.returncode == 0, f"spot {tag}: {r.stderr[-2000:]}")
    return json.loads(r.stdout)


@pytest.mark.parametrize("host", BASE_HOSTS)
def test_n645b_review_witnesses(built645b, main8, round1, host):
    node, d = built645b
    head = run_spot(node, d, head_module(host), f"head_{host}")
    main = run_spot(node, d, main8[host], f"main_{host}")
    r1 = run_spot(node, d, round1[host], f"r1_{host}")
    _record(f"SPOT-{host}", {"host": host, "head": head, "main": main, "round1": r1})
    print(f"N645B-SPOT host={host} head={[(x['variant'], x.get('value', x.get('error')), x['calls']) for x in head]} "
          f"main={[(x.get('value', x.get('error')), x['calls']) for x in main]} round1={[(x.get('value', x.get('error')), x['calls']) for x in r1]}")
    for h, m in zip(head, main):
        assert h == m and h.get("value") == 10 and h["calls"] == 0, (h, m)
    # the control: round 1 runs the replacement (the value 37 twice, the index getter's throw once)
    assert [x.get("value") for x in r1[:2]] == [37, 37] and r1[2].get("error", "").startswith("SyntaxError")


# ------------------------------------------------------------------------------------------- family S
@pytest.fixture(scope="module")
def observedS(built645b, main8, round1) -> dict:
    node, d = built645b
    cases = plan_s()
    res = {}
    for cond in S_CONDITIONS:
        host = cond.split("+")[0]
        res[cond] = {rev: run_cond(node, d, mod, cond, cases, f"S_{rev}_{cond}", only_none=True)["baseline"]
                     for rev, mod in (("head", head_module(host)), ("main", main8[host]), ("round1", round1[host]))}
        _record(f"S-{cond}", [{**c, "cond": cond, "head": h, "main": m, "round1": q}
                              for c, h, m, q in zip(cases, res[cond]["head"], res[cond]["main"], res[cond]["round1"])])
    return res


def refusal_message(fn: str, where: str) -> str:
    return (f"pythscribe ffi: {fn} {where}: {KEY}: the argument views the kernel's own linear memory (a live view of storage "
            "the call allocates in); refused before anything was allocated")


def s_refused(c: dict, o: dict) -> bool:
    p = o["proof"]
    return (o.get("key") == KEY and o["raw"].get("js") == "error" and o["raw"].get("message") == refusal_message(c["fn"], c["where"])
            and p["allocs"] == 0 and p["kcalls"] == 0)


def s_loud(o: dict) -> bool:
    return o["raw"].get("js") == "error" and o["proof"]["kcalls"] == 0


def judgeS(rows: list[dict]) -> dict:
    r = {"rows": len(rows), "shared": 0, "shared_refused": 0, "shared_residual": 0, "unshared_superseded": 0, "unshared_loud": 0,
         "unshared_current": 0, "unshared_current_refused": 0, "silent_head": 0, "silent_main": 0, "control_red": 0, "control_rows": 0,
         "r1_red": 0, "wrong": []}
    for c in rows:
        h, m, q = c["head"], c["main"], c["round1"]
        # round 4 (owner contract): the shared memory of these cases is the harness's own (never `instantiate`d), and
        # every buffer is taken through another realm's getter. Provably the memory's: the current one (position `n`) and,
        # when the growths happen during the call, position 0 (the buffer the call began with). Any other position was
        # current only before or between growths outside the shim, never seen by it: the documented residual, which
        # gets main's outcome. (`t1`'s datum is the argument itself: `call` snapshots its arguments, running the getter,
        # before it first reads the memory, so there position 0 is unseen too.)
        began = c["when"] == "during" and c["pos"] == 0 and c["fn"] != "t1"
        residual = c["shared"] and c["pos"] < c["n"] and not began
        r["silent_head"] += h["raw"].get("js") != "error" and not residual
        r["silent_main"] += m["raw"].get("js") != "error"
        if residual:
            r["shared_residual"] += 1
            ok = (h["raw"], h.get("key")) == (m["raw"], m.get("key"))
            if not ok and m["raw"].get("message") == "__pySABLen is not a function" and h.get("key") != KEY:
                # main's crash where the realm hides SharedArrayBuffer (RCA_n645b M3b, fixed since round 2): head's
                # outcome is main's without the crash, never the alias refusal
                ok = True
                r["shared_residual_main_m3b"] = r.get("shared_residual_main_m3b", 0) + 1
        elif c["shared"]:
            r["shared"] += 1
            ok = s_refused(c, h)
            r["shared_refused"] += ok
            # the control rows: an own buffer that no identity of the turn's start claims (main's test refuses the
            # buffer the argument's turn began with, `live`, by identity)
            if not began:
                r["control_rows"] += 1
                r["control_red"] += not s_refused(c, m)
                r["r1_red"] += not s_refused(c, q)
        elif c["current"]:
            r["unshared_current"] += 1
            ok = s_refused(c, h)
            r["unshared_current_refused"] += ok
        else:
            r["unshared_superseded"] += 1
            ok = s_loud(h) and h == m  # detached: loud, and main's own refusal
            r["unshared_loud"] += ok
        if not ok:
            r["wrong"].append(c["id"])
    return r


def lineS(r: dict, cond: str) -> str:
    return (f"N645B-S cond={cond} rows={r['rows']} shared-refused={r['shared_refused']}/{r['shared']} shared-residual-as-main={r['shared_residual']} "
            f"unshared-current-refused={r['unshared_current_refused']}/{r['unshared_current']} "
            f"unshared-superseded-loud={r['unshared_loud']}/{r['unshared_superseded']} silent head={r['silent_head']} "
            f"main={r['silent_main']} control-red={r['control_red']}/{r['control_rows']} round1-red={r['r1_red']}/{r['control_rows']} "
            f"wrong={len(r['wrong'])}")


@pytest.mark.parametrize("cond", S_CONDITIONS)
def test_n645b_superseded_buffers(observedS, cond):
    cases = plan_s()
    rows = [{**c, "head": h, "main": m, "round1": q} for c, h, m, q in
            zip(cases, observedS[cond]["head"], observedS[cond]["main"], observedS[cond]["round1"])]
    r = judgeS(rows)
    print(lineS(r, cond))
    assert r["wrong"] == [], r["wrong"][:10]
    assert r["silent_head"] == 0
    # the paired control (round 4): main, judged the same way, leaves own rows unrefused (the ones that became current
    # during the call through a getter it does not hook); round 1, whose test was round 3's class rule, refuses them all
    assert r["control_rows"] > 0 and r["control_red"] > 0


def test_n645b_judge_controls(observedS):
    """The judges' own planted faults: a keyed refusal with the wrong place, one after an allocation, a silent value."""
    rows = [{**c, "head": h, "main": m, "round1": q} for c, h, m, q in
            zip(plan_s(), observedS["ffi"]["head"], observedS["ffi"]["main"], observedS["ffi"]["round1"])]
    a = next(x for x in rows if x["shared"] and not x["current"])
    bad = json.loads(json.dumps(a))
    bad["head"]["raw"]["message"] = bad["head"]["raw"]["message"].replace("row", "rows")
    assert judgeS([bad])["wrong"]
    bad = json.loads(json.dumps(a))
    bad["head"]["proof"]["allocs"] = 1
    assert judgeS([bad])["wrong"]
    bad = json.loads(json.dumps(a))
    bad["head"]["raw"] = {"js": "number", "bits": "0000000000000000"}
    assert judgeS([bad])["silent_head"] == 1


@pytest.mark.parametrize("cond", NODE_CONDS)
def test_n645b_walk_arms(built645b, main8, cond):
    """Family W: every arm of the element walks, head equal to main on the whole observation."""
    node, d = built645b
    cases = plan_w()
    host = cond.split("+")[0]
    head = run_cond(node, d, head_module(host), cond, cases, f"W_head_{cond}", only_none=True)["baseline"]
    main = run_cond(node, d, main8[host], cond, cases, f"W_main_{cond}", only_none=True)["baseline"]
    _record(f"W-{cond}", [{**c, "cond": cond, "head": h, "main": m} for c, h, m in zip(cases, head, main)])
    diff = [c["id"] for c, h, m in zip(cases, head, main) if h != m]
    silent_refused = [c["id"] for c, h in zip(cases, head) if c["bad"] >= 0 and h["raw"].get("js") != "error"]
    print(f"N645B-W cond={cond} rows={len(cases)} equal-main={len(cases) - len(diff)}/{len(cases)} refused-silent={len(silent_refused)}")
    assert diff == [] and silent_refused == []


@pytest.mark.parametrize("host", BASE_HOSTS)
def test_n645b_engine_without_threads(built645b, main8, host):
    """An engine without shared memories (no `SharedArrayBuffer`, `WebAssembly.Memory` refuses `shared`, set before the
    shim loads): every non-shared case of family I equals main."""
    node, d = built645b
    cases = [c for c in plan_i() if not c.get("shared")]
    cond = host + "+nothreads"
    head = run_cond(node, d, head_module(host), cond, cases, f"T_head_{cond}", only_none=True)["baseline"]
    main = run_cond(node, d, main8[host], cond, cases, f"T_main_{cond}", only_none=True)["baseline"]
    _record(f"T-{cond}", [{**c, "cond": cond, "head": h, "main": m} for c, h, m in zip(cases, head, main)])
    diff = [c["id"] for c, h, m in zip(cases, head, main) if (h["raw"], h.get("key"), h["proof"]) != (m["raw"], m.get("key"), m["proof"])
            and not c.get("fix")]
    fixed = sum(1 for c in cases if c.get("fix"))
    print(f"N645B-T cond={cond} rows={len(cases)} equal-main={len(cases) - fixed - len(diff)}/{len(cases) - fixed} fixed={fixed}")
    assert diff == []


# ------------------------------------------------------------------------------------------- mutants of the changed lines
MUTANTS = {
    # blocker 1 back: the probe through the realm's global constructor
    "probe-global-ctor": ("? new __pyU8(buf, 0, 1) : null;", "? new Uint8Array(buf, 0, 1) : null;", "I"),
    # a registry test through the WeakSet prototype method
    "row-test-prototype-has": ("    if (__pyWSHas(bufs, b)) return true;\n    if (live !== __pyProbeBuf)", "    if (bufs.has(b)) return true;\n    if (live !== __pyProbeBuf)", "I"),
    # settleCall given the raw exports (the status globals' prototype accessor)
    "settle-raw-exports": ("const raw = settleCall(__pySettleTarget(ex, stx), marshal,", "const raw = settleCall(ex, marshal,", "I"),
    # the layout through the prototype accessor of the heap pointer
    "layout-prototype-value": ("  const hp = __pyGGet(ex.__heap_ptr) >>> 0;\n  const at", "  const hp = ex.__heap_ptr.value >>> 0;\n  const at", "I"),
    # (round 3 replaced round 2's `__pyArgGet` / `__pyRowClassOk` / `__pyValuesOf` and its storage probe; their mutants
    # are re-planted on the code that replaced them)
    # the read-back set made with the realm's Set (its replaceable `Set.prototype.add` reached by the constructor)
    "readback-realm-set": ("caller == null ? new __PyReadBackSet() : new __PyReadBackSet(caller)", "caller == null ? new __PyReadBackSet() : new Set(caller)", "I"),
    # (round 4 deleted the structural shared-memory test; its mutants are re-planted on the identity that replaced it)
    # the current buffer read through the realm's (replaceable) `buffer` getter instead of the captured intrinsic
    "memsab-realm-isextensible": ("  return b === __pyMemBuffer(mem);\n}", "  return b === mem.buffer;\n}", "I"),
    # the module's own `mutates` iterated through the realm's array iterator
    "readback-mutates-for-of": ("  for (let k = 0; k < m.length; k++) __pySetAdd(out, m[k]);", "  for (const x of m) __pySetAdd(out, x);", "I"),
    # the shared memory's current buffer never read (only `live` and the registry decide a shared memory's buffers)
    "storage-never": ("    if (n < __pyLenLive) return false;\n", "    return false;\n", "S"),
    # a caller's own SharedArrayBuffer taken for the memory's (every shared buffer refused on a shared memory)
    "storage-one-read": ("    if (__pyIsExtensible(b)) return false;", "    if (__pyIsExtensible(b)) return true;", "S2"),
    # the memory-kind cache inverted
    "shared-kind-inverted": ("    try { __pySABLen(__pyMemBuffer0(mem)); s = true; } catch (e) { s = false; }",
                             "    try { __pySABLen(__pyMemBuffer0(mem)); s = false; } catch (e) { s = true; }", "S"),
    # no SharedArrayBuffer getter where the global is hidden (round 1's shape): run under the hidden-global condition
    "sablen-no-fallback": ("  if (p === null) { try { p = Object.getPrototypeOf(new WebAssembly.Memory(", "  if (false) { try { p = Object.getPrototypeOf(new WebAssembly.Memory(", "SN"),
    # the row loop decides only row 0 by the authority
    "rows-no-storage": ("      if (__pyOwnsBuffer(mem, bufs, live, b)) throw", "      if (r === 0 && __pyOwnsBuffer(mem, bufs, live, b)) throw", "S"),
}


def _mutant(name: str, d: Path) -> Path:
    old, new, _ = MUTANTS[name]
    src = SHIMS["ffi"].read_text(encoding="utf-8")
    assert src.count(old) == 1, f"mutant {name}: its site moved"
    p = d / f"mut_{name}.mjs"
    p.write_text(src.replace(old, new), encoding="utf-8")
    return p


FOREIGN_SAB_AT_0 = r'''
import { readFileSync } from "node:fs";
const mod = await import(process.argv[2]);
const k = await mod.instantiate(new Uint8Array(readFileSync(process.argv[3] + "/t2/t2.wasm")));
const real = k.exports, pages = real.memory.buffer.byteLength / 65536;
const mem = new WebAssembly.Memory({ initial: pages, maximum: pages + 4, shared: true });
const ex = Object.assign({}, real, { memory: mem });
const foreign = new SharedArrayBuffer(65536);
// a foreign shared buffer whose byte 0 already holds what the probe writes: one read cannot tell it apart
new Uint8Array(foreign)[0] = new Uint8Array(mem.buffer)[0] ^ 1;
const row = new Float64Array(foreign, 8, 2); row.set([3, 4]);
let r;
try { r = { value: mod.call(Object.assign({}, k, { exports: ex }), "t2", ["Array[float64, 2]"], [[new Float64Array([1, 2]), row]], { returnType: "float" }).value }; }
catch (e) { r = { error: e.name, key: e.key ?? null }; }
process.stdout.write(JSON.stringify(r));
'''


# Family I reads `origin/main`'s shim (caller_read_allowance): a development-history test, absent from the published tree.
@dev_history("origin/main")
@pytest.mark.parametrize("name", sorted(MUTANTS))
def test_n645b_mutants_are_red(built645b, tmp_path, name):
    node, d = built645b
    p = _mutant(name, tmp_path)
    fam = MUTANTS[name][2]
    killed = 0
    if fam == "I":
        cases = plan_i()
        o = run_cond(node, d, p, "ffi", cases, f"mut_{name}")
        ref = run_cond(node, d, SHIMS["ffi"], "ffi", cases, "mut_ref_head", only_none=True)["baseline"]
        synced = residual_functions(SHIMS["ffi"].read_text(encoding="utf-8"))
        allow = caller_read_allowance(p)
        killed = len([r for r in o["rows"] if (r["hits"] > 0 and any(not _site_ok(s, r["t"], synced, allow) for s in r["sites"])) or not r["same"]])
        killed += len([1 for a, b in zip(o["baseline"], ref) if a["raw"] != b["raw"] or a.get("key") != b.get("key") or a["proof"] != b["proof"]])
    elif fam in ("S", "SN"):
        cases = plan_s()
        got = run_cond(node, d, p, "ffi+nosab" if fam == "SN" else "ffi", cases, f"mut_{name}", only_none=True)["baseline"]
        killed = len([c for c, g in zip(cases, got) if c["shared"] and not s_refused(c, g)])
    else:
        sp = tmp_path / "foreign_sab.mjs"
        sp.write_text(FOREIGN_SAB_AT_0, encoding="utf-8")
        out = {}
        for tag, m in (("head", SHIMS["ffi"]), ("mut", p)):
            r = subprocess.run([node, str(sp), m.resolve().as_uri(), str(d / "__pythscribe__")], capture_output=True, text=True, timeout=120)
            assert r.returncode == 0, r.stderr
            out[tag] = json.loads(r.stdout)
        assert out["head"].get("key") is None, out  # head: the foreign buffer is not this memory's
        killed = int(out["mut"].get("key") == KEY)  # the mutant refuses a buffer that does not alias
    print(f"N645B-MUTANT {name} family={fam} killed={killed}")
    _record(f"MUT-{name}", {"mutant": name, "family": fam, "killed": killed})
    assert killed > 0, f"mutant {name} survived"
