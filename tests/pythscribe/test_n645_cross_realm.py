"""A row (or element) whose buffer was obtained through ANOTHER realm's `WebAssembly.Memory.prototype.buffer` getter
after a growth is THE keyed refusal `arg-aliases-linear-memory` at its read, before anything is allocated (#645).

The ownership test of the marshal decides each read datum against the memory's ACTUAL current buffer, read from the
memory itself, and every buffer this realm's getter handed out. A getter of another realm (a Node `vm` context, a
browser iframe) is that realm's own intrinsic: it records nothing, so a test that relies on the recording getter alone
accepts the view (the paired control: `origin/main`'s shim, the old test, computes a value, a silent one over the
call's own reserved block).

Family X, generated (axes from the shim's own decision points: the 2-D row loop's TypedArray arm, `__pyRowOther`'s
non-TypedArray arm (a DataView, an array holding a view, the ArrayBuffer itself), a list element's arm):
- position: row 0 / row 1 of `t2(Array[float64, 2])`, row 1 of `lt`'s second argument, element 1 of `fs(list[float])`;
- where the buffer comes from: another realm's getter (`foreign`; in Chrome an iframe's), this realm's (`prop`,
  `reflect`, `descriptor`: the round-10 paths, equal to main);
- how the getter grows the memory: `grow(1)`, `grow(0)`, this realm's `Memory.prototype.grow`, the other realm's,
  the kernel's own `__alloc` (a growth inside WASM, the heap pointer restored);
- the view: Float64Array, Uint8Array, DataView, `[Float64Array]`, the ArrayBuffer;
- where it looks: byte 8192, or the call's reserved block (`sp + 8`, `sp + 16`, `sp + 24`; `sp` the aligned heap
  pointer at the call), where a missed refusal reads what the marshal writes (a silent value);
- twins that do not alias (a JS-heap row after the growth, 2 and 17 wide), a getter that grows twice (its view's
  buffer is detached: loud on both), and a chained case (an earlier argument's getter grows the memory, then a row
  views the buffer the turn began with, then grows again): equal to main;
- a SHARED memory condition (the kernel's exports given a shared memory: a growth replaces the SharedArrayBuffer
  without detaching the old one), aliasing rows only; an EMPTY memory condition (a 0-page memory, which the getter
  grows: the buffer the argument's turn began with has no byte to probe), aliasing rows at byte 8192 only.
Every condition: the four hosts, each again under the browser condition (`process.getBuiltinModule` removed), the
shared-memory condition on each host, and headless Chrome with an iframe's getter on each host.

Judged: every aliasing row on head is the keyed refusal naming the datum, 0 `__alloc` calls, no kernel call, the
heap pointer back, hooks before = the getters read; every other row equals main (whole observation) and, where it
computes, CPython 3.14.7's value. The control: main fails the keyed judge on the cross-realm rows (RED), with silent
values over the reserved block. Observations go to `$N645_OBS_DIR` (default `plans/n645_observations/`) with
`N645_RECORD=1`; the evidence headline is printed by `plans/n645_headline.py` from those files alone.
"""
from __future__ import annotations

import gzip
import json
import os
import subprocess
from pathlib import Path

import pytest

import _e29d6_judge as JD
from conftest import gate
from test_e29d8_boundary import BASE_HOSTS, HOSTS, OBSERVER, _base, _env, _module, built8  # noqa: F401
from _old_shims import BEFORE_N645, shims_at
from test_e29d_growth import ROOT, SHIMS, export_names

KEY = JD.KEY
OBS_DIR = Path(os.environ.get("N645_OBS_DIR") or ROOT / "plans" / "n645_observations")
TYPES = {"t2": ["Array[float64, 2]"], "lt": ["list[float]", "Array[float64, 2]"], "fs": ["list[float]"]}
RT = {"t2": "float", "lt": "float", "fs": "float"}
POSITIONS = [("t2", 0), ("t2", 1), ("lt", 1)]
GROWS = ["grow1", "grow0", "proto", "fgrow", "export"]
ATS = ["8192", "sp8", "sp16", "sp24"]
CHROME_HOSTS = [f"{h}+chrome" for h in BASE_HOSTS]
SHARED_HOSTS = [f"{h}+shared" for h in BASE_HOSTS]
EMPTY_HOSTS = [f"{h}+empty" for h in BASE_HOSTS]
CONDITIONS = [*HOSTS, *SHARED_HOSTS, *EMPTY_HOSTS, *CHROME_HOSTS]


def mem_mode(cond: str) -> str:
    """The memory the harness gives the shim: the kernel's own (""), a shared one, or an empty one."""
    m = cond.partition("+")[2]
    return m if m in ("shared", "empty") else ""


def _where(c: dict) -> str:
    if c["fn"] == "fs":
        base = f"param 0[{c['g']}]"
    else:
        base = f"param {1 if c['fn'] == 'lt' else 0} row {c['g']}"
    return base + ("[0]" if c["view"] in ("nested", "nestedbuf") else "")


def plan(mode: str = "") -> list[dict]:
    """Family X. `mode` "shared" / "empty": the aliasing rows that condition runs (no growth inside WASM: the kernel's
    own memory is not the one the harness gives the shim; an empty memory only at byte 8192 and only grown by at least a
    page, the place every growth makes exist)."""
    out: list[dict] = []
    shared = mode != ""
    grows = [g for g in GROWS if not (shared and g == "export") and not (mode == "empty" and g == "grow0")]
    ats = ["8192"] if mode == "empty" else ATS

    def add(**c):
        c.setdefault("which", "new")
        c.setdefault("width", 2)
        c["alias"] = c["view"] != "js" and c["which"] != "twice"
        if c["alias"]:
            c["where"] = _where(c)
            c["hooks_before"] = 2 if c["which"] == "chain" else 1
            c["grows"] = c["grow"] != "grow0" or c["which"] == "chain"
        out.append(c)

    for fn, g in POSITIONS:
        # another realm's getter: every growth, every view, every place
        for grow in grows:
            for view in ("f64", "u8", "dv", "nested"):
                for at in ats:
                    add(fn=fn, g=g, src="foreign", grow=grow, view=view, at=at)
            add(fn=fn, g=g, src="foreign", grow=grow, view="buf", at="8192")
            add(fn=fn, g=g, src="foreign", grow=grow, view="nestedbuf", at="8192")
        if shared:
            continue
        # this realm's getter (round 10's paths): equal to main
        for src in ("prop", "reflect", "descriptor"):
            for grow in ("grow1", "grow0"):
                for view in ("f64", "dv"):
                    for at in ("8192", "sp8"):
                        add(fn=fn, g=g, src=src, grow=grow, view=view, at=at)
        # non-aliasing twins: a JS-heap row after the growth (2 and 17 wide)
        for grow in GROWS:
            for width in (2, 17):
                add(fn=fn, g=g, src="foreign", grow=grow, view="js", at="8192", width=width)
        # a getter that grows twice and returns a view of the intermediate (detached) buffer
        add(fn=fn, g=g, src="foreign", grow="grow1", view="f64", at="8192", which="twice")
    if not shared:
        # chained: `lt`'s list element grows the memory (unrecorded), the row views the buffer the turn began with
        for at in ("8192", "sp8"):
            add(fn="lt", g=1, src="foreign", grow="grow1", view="f64", at=at, which="chain")
        # a list element (decided through the element walk, which already read the current buffer): equal to main
        for src in ("foreign", "prop"):
            for view in ("f64", "dv", "buf"):
                add(fn="fs", g=1, src=src, grow="grow1", view=view, at="8192")
    for i, c in enumerate(out):
        c["id"] = i
    return out


# THE case core, plain script text (no import, no backtick: it runs in Node and in Chromium). `realm` supplies the
# OTHER realm's intrinsics: `buf(m)` (its `buffer` getter called on m), `grow(m, n)` (its `Memory.prototype.grow`).
CORE = r'''
globalThis.__n645Run = async function (call, instantiate, wasmOf, cases, realm, observe, observeError, TYPES, RT, memMode) {
  var BUF = Object.getOwnPropertyDescriptor(WebAssembly.Memory.prototype, "buffer").get;
  var live = function (m) { return Reflect.apply(BUF, m, []); };
  var out = [];
  for (var ci = 0; ci < cases.length; ci++) {
    var c = cases[ci];
    var rec = { id: c.id };
    var st = { allocs: 0, kcalls: 0, hooks: 0 };
    try {
      var inst = await instantiate(await wasmOf(c.fn));
      var real = inst.exports;
      var ex = {};
      var names = Object.keys(real);
      for (var q = 0; q < names.length; q++) ex[names[q]] = real[names[q]];
      var mem = real.memory;
      if (memMode === "shared") {
        var pages = live(real.memory).byteLength / 65536;
        mem = new WebAssembly.Memory({ initial: pages, maximum: pages + 64, shared: true });
        ex.memory = mem;
      } else if (memMode === "empty") {
        mem = new WebAssembly.Memory({ initial: 0 });
        ex.memory = mem;
      }
      var ra = real.__alloc, rf = real[c.fn];
      ex.__alloc = function (n) { st.allocs++; return ra(n); };
      ex[c.fn] = function () { st.kcalls++; return rf.apply(null, arguments); };
      var k = Object.assign({}, inst, { exports: ex }); // the kernel record the shim made (its rows table), our exports
      var hp0 = real.__heap_ptr.value >>> 0;
      var sp = hp0 + ((8 - (hp0 % 8)) % 8);
      var grow = function () {
        if (c.grow === "grow1") mem.grow(1);
        else if (c.grow === "grow0") mem.grow(0);
        else if (c.grow === "proto") WebAssembly.Memory.prototype.grow.call(mem, 1);
        else if (c.grow === "fgrow") realm.grow(mem, 1);
        else { var s0 = real.__heap_ptr.value; ra(4000000); real.__heap_ptr.value = s0; }
      };
      var reach = function () {
        if (c.src === "foreign") return realm.buf(mem);
        if (c.src === "prop") return mem.buffer;
        if (c.src === "reflect") return Reflect.get(mem, "buffer");
        return Object.getOwnPropertyDescriptor(WebAssembly.Memory.prototype, "buffer").get.call(mem);
      };
      var off = c.at === "8192" ? 8192 : sp + Number(c.at.slice(2));
      var mk = function (b) {
        if (c.view === "buf") return b;
        if (c.view === "nestedbuf") return [b];
        var v = c.view === "u8" ? new Uint8Array(b, off, 16) : c.view === "dv" ? new DataView(b, off, 16) : new Float64Array(b, off, 2);
        if (c.at === "8192" && (c.view === "f64" || c.view === "nested")) v.set([1.5, 3]);
        return c.view === "nested" ? [v] : v;
      };
      var make = function () {
        st.hooks++;
        if (c.view === "js") { grow(); var w = new Float64Array(c.width); for (var j = 0; j < c.width; j++) w[j] = 1.5 + j; return w; }
        // the view is made BEFORE the (second) growth detaches its buffer
        if (c.which === "twice") { grow(); var v1 = mk(reach()); grow(); return v1; }
        if (c.which === "chain") { var v0 = mk(reach()); grow(); return v0; }
        grow();
        return mk(reach());
      };
      var width = c.view === "js" ? c.width : 2;
      var row = function (x) { var w = new Float64Array(width); for (var j = 0; j < width; j++) w[j] = x + j; return w; };
      var args;
      if (c.fn === "fs") {
        var a = [0.5, 1.5, 2.5];
        Object.defineProperty(a, c.g, { get: make, enumerable: true, configurable: true });
        args = [a];
      } else {
        var rows = [row(0.5), row(1.5)];
        Object.defineProperty(rows, c.g, { get: make, enumerable: true, configurable: true });
        if (c.fn === "lt") {
          var xs = [0.25, 1, 2];
          if (c.which === "chain") Object.defineProperty(xs, 0, { get: function () { st.hooks++; mem.grow(1); return 0.25; }, enumerable: true, configurable: true });
          args = [xs, rows];
        } else args = [rows];
      }
      var size0 = live(mem).byteLength;
      var hooksAtErr = null;
      try {
        var r = call(k, c.fn, TYPES[c.fn], args, { returnType: RT[c.fn] });
        rec.raw = observe(r.value);
      } catch (e) {
        hooksAtErr = st.hooks;
        rec.raw = observeError(e);
        if (e && typeof e === "object") { rec.key = typeof e.key === "string" ? e.key : null; rec.finding = typeof e.finding === "string" ? e.finding : null; }
      }
      rec.proof = { allocs: st.allocs, kcalls: st.kcalls, hooksBefore: hooksAtErr === null ? st.hooks : hooksAtErr,
                    grew: live(mem).byteLength !== size0, hp0: hp0, hpAfter: real.__heap_ptr.value >>> 0 };
    } catch (e) { rec.raw = observeError(e); rec.harness = true; }
    out.push(rec);
  }
  return out;
};
'''

NODE_RUNNER = r'''
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { observe, observeError, emit } from "__OBSERVER__";
if (process.env.E29D8_BROWSER === "1") delete process.getBuiltinModule; // the browser condition: no Node probe
const ctx = vm.createContext({});
const fbuf = vm.runInContext("Object.getOwnPropertyDescriptor(WebAssembly.Memory.prototype, 'buffer').get", ctx);
const fgrow = vm.runInContext("WebAssembly.Memory.prototype.grow", ctx);
const realm = { buf: (m) => Reflect.apply(fbuf, m, []), grow: (m, n) => Reflect.apply(fgrow, m, [n]) };
const mod = await import(process.argv[2]);
const art = process.argv[3];
const cases = JSON.parse(readFileSync(process.argv[6], "utf-8"));
__CORE__
const out = await globalThis.__n645Run(mod[process.argv[4]], mod[process.argv[5]], async (fn) => readFileSync(`${art}/${fn}/${fn}.wasm`),
  cases, realm, observe, observeError, __TYPES__, __RT__, process.env.N645_MEM || "");
emit(out);
'''

# headless Chrome: the page imports the shim and the observer over HTTP; the other realm is an iframe's window
CHROME_DRIVER = r'''
const http = require("node:http"), fs = require("node:fs"), path = require("node:path");
const { chromium } = require("playwright");
const [shimDir, art, shimName, callName, instName, casesPath, observerPath] = process.argv.slice(2);
const types = { ".mjs": "text/javascript", ".js": "text/javascript", ".wasm": "application/wasm", ".html": "text/html" };
const cases = fs.readFileSync(casesPath, "utf-8");
const page = `<!doctype html><meta charset="utf-8"><iframe id="f" src="about:blank"></iframe><script type="module">
import * as mod from "/shim/${shimName}";
import { observe, observeError } from "/obs/v8_observe.mjs";
__CORE__
const w = document.getElementById("f").contentWindow;
const fbuf = Object.getOwnPropertyDescriptor(w.WebAssembly.Memory.prototype, "buffer").get;
const fgrow = w.WebAssembly.Memory.prototype.grow;
const realm = { buf: (m) => Reflect.apply(fbuf, m, []), grow: (m, n) => Reflect.apply(fgrow, m, [n]) };
const cases = await (await fetch("/cases.json")).json();
const wasmOf = async (fn) => new Uint8Array(await (await fetch("/art/" + fn + "/" + fn + ".wasm")).arrayBuffer());
try { window.__out = await globalThis.__n645Run(mod["${callName}"], mod["${instName}"], wasmOf, cases, realm, observe, observeError, __TYPES__, __RT__, ""); }
catch (e) { window.__out = { error: String(e && e.stack || e) }; }
</script>`;
const srv = http.createServer((req, res) => {
  const u = decodeURIComponent(new URL(req.url, "http://x").pathname);
  let body = null, file = null;
  if (u === "/" || u === "/index.html") body = page;
  else if (u === "/cases.json") body = cases;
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
    await p.waitForFunction(() => window.__out !== undefined, null, { timeout: 600000 });
    const out = await p.evaluate(() => window.__out);
    if (!Array.isArray(out)) throw new Error("page failed: " + JSON.stringify(out) + " " + errs.join("; "));
    process.stdout.write(JSON.stringify({ out, ua: await p.evaluate(() => navigator.userAgent) }));
  } finally { await browser.close(); srv.close(); }
});
'''


def _sub(text: str) -> str:
    return (text.replace("__CORE__", CORE).replace("__OBSERVER__", OBSERVER.as_uri())
            .replace("__TYPES__", json.dumps(TYPES)).replace("__RT__", json.dumps(RT)))


def run_node(node: str, d: Path, module: Path, cases: list[dict], tag: str, env: dict) -> list[dict]:
    names = export_names(module)
    runner = d / f"n645_{tag}.mjs"
    runner.write_text(_sub(NODE_RUNNER), encoding="utf-8")
    spec = d / f"n645_cases_{tag}.json"
    spec.write_text(json.dumps(cases), encoding="utf-8")
    r = subprocess.run([node, str(runner), module.as_uri(), str(d / "__pythscribe__"), names["call"], names["instantiate"],
                        str(spec)], capture_output=True, text=True, timeout=1800, env=env)
    gate(r.returncode == 0, f"the n645 runner failed ({tag}): {r.stderr[-2000:]}")
    got = json.loads(r.stdout)
    assert [g["id"] for g in got] == [c["id"] for c in cases]
    return got


def run_chrome(node: str, d: Path, module: Path, cases: list[dict], tag: str) -> list[dict]:
    """The cases in headless Chromium, the other realm an iframe's window (the shim served from its own directory,
    so a built chunk's sibling imports resolve)."""
    names = export_names(module)
    driver = d / f"n645_chrome_{tag}.cjs"
    driver.write_text(_sub(CHROME_DRIVER), encoding="utf-8")
    spec = d / f"n645_cases_{tag}.json"
    spec.write_text(json.dumps(cases), encoding="utf-8")
    m = module.resolve()
    r = subprocess.run([node, str(driver), str(m.parent), str(d / "__pythscribe__"), m.name, names["call"], names["instantiate"],
                        str(spec), str(OBSERVER)], capture_output=True, text=True, timeout=1800, cwd=str(ROOT))
    gate(r.returncode == 0, f"the n645 Chrome driver failed ({tag}): {r.stderr[-2000:]}")
    got = json.loads(r.stdout)["out"]
    assert [g["id"] for g in got] == [c["id"] for c in cases]
    return got


def cpython(c: dict) -> float | None:
    """CPython 3.14.7's value of a non-aliasing twin (the kernels' bodies, in Python)."""
    if c["alias"] or c["which"] == "twice":
        return None
    w = c["width"]
    rows = [[0.5 + j for j in range(w)], [1.5 + j for j in range(w)]]
    rows[c["g"]] = [1.5 + j for j in range(w)]
    s = 0.25 if c["fn"] == "lt" else 0.0
    for r in rows:
        for x in r:
            s = s + x
    return s


def _float_of(raw: dict) -> float | None:
    if raw.get("js") != "number" or "bits" not in raw:
        return None
    import struct
    return struct.unpack(">d", bytes.fromhex(raw["bits"]))[0]


def _condition_env(cond: str) -> dict:
    base, _, mode = cond.partition("+")
    env = _env(base + ("+browser" if mode == "browser" else ""))
    env.pop("N645_MEM", None)
    if mem_mode(cond):
        env["N645_MEM"] = mem_mode(cond)
    return env


def _main_module(main8: dict, cond: str) -> Path:
    return main8[_base(cond)]


def run_condition(node: str, d: Path, module: Path, cond: str, tag: str) -> list[dict]:
    cases = plan(mem_mode(cond))
    if cond.endswith("+chrome"):
        return run_chrome(node, d, module, cases, tag)
    return run_node(node, d, module, cases, tag, _condition_env(cond))


# sweep18b A56: main carries #645 since `Merge cloud/n645` de1d1cdd5, so its shim now refuses the cross-realm rows and
# the control (the OLD test) read nothing. "main" here is main as it was BEFORE that merge, frozen.


@pytest.fixture(scope="module")
def main8(tmp_path_factory) -> dict:
    return shims_at(tmp_path_factory.mktemp("n645pre"), BEFORE_N645)


@pytest.fixture(scope="module")
def observedX(built8, main8) -> dict:
    node, d = built8
    res = {}
    for cond in CONDITIONS:
        cases = plan(mem_mode(cond))
        head = run_condition(node, d, _module(_base(cond)), cond, f"head_{cond}")
        main = run_condition(node, d, _main_module(main8, cond), cond, f"main_{cond}")
        res[cond] = [{**c, "cond": cond, "cp": cpython(c), "main": m, "head": h} for c, m, h in zip(cases, main, head)]
    if os.environ.get("N645_RECORD") == "1":
        OBS_DIR.mkdir(parents=True, exist_ok=True)
        for cond, rows in res.items():
            text = "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)
            (OBS_DIR / f"{cond}.jsonl.gz").write_bytes(gzip.compress(text.encode("utf-8"), compresslevel=9, mtime=0))
    return res


# ------------------------------------------------------------------------------------------- the judge
def refused(c: dict, o: dict) -> bool:
    """THE keyed refusal of `c`'s datum at its read: nothing allocated, no kernel call, the heap pointer back."""
    p = o.get("proof") or {}
    want = {"js": "error", "name": "RangeError", "message": JD.refusal_message(c["fn"], c["where"]), "args": None}
    return (o.get("key") == KEY and o.get("finding") == KEY and o["raw"] == want and not o.get("harness")
            and p.get("allocs") == 0 and p.get("kcalls") == 0 and p.get("hpAfter") == p.get("hp0")
            and p.get("hooksBefore") == c["hooks_before"] and p.get("grew") is c["grows"])


# the review's witness on main (the old test): row 0 plus the view's [1.5, 3], summed as the kernel does
WITNESS_MAIN = 0.0 + 0.5 + 1.5 + 1.5 + 3.0


def silent(o: dict) -> bool:
    return o["raw"].get("js") != "error"


def judgeX(rows: list[dict]) -> dict:
    r = {"cases": len(rows), "cross": 0, "cross_refused": 0, "aliasing": 0, "refused": 0, "reserved": 0,
         "reserved_silent_head": 0, "reserved_silent_main": 0, "same": 0, "same_equal": 0, "control_red": 0,
         "witness_red": 0, "harness": 0, "wrong": []}
    for c in rows:
        h, m = c["head"], c["main"]
        if h.get("harness") or m.get("harness"):
            r["harness"] += 1
            r["wrong"].append((c["id"], "harness"))
            continue
        if c["alias"]:
            r["aliasing"] += 1
            ok = refused(c, h)
            r["refused"] += ok
            if not ok:
                r["wrong"].append((c["id"], "aliasing row not refused by key"))
            if c["at"] != "8192":
                r["reserved"] += 1
                r["reserved_silent_head"] += silent(h)
                r["reserved_silent_main"] += silent(m)
        if c["alias"] and c["src"] == "foreign" and c["which"] == "new" and c["fn"] != "fs":
            r["cross"] += 1
            r["cross_refused"] += refused(c, h)
            red = not refused(c, m)
            r["control_red"] += red
            if c["fn"] == "t2" and c["g"] == 1 and c["grow"] == "grow1" and c["view"] == "f64" and c["at"] == "8192":
                r["witness_red"] += red and silent(m) and _float_of(m["raw"]) == WITNESS_MAIN
            continue
        # every other row: head equals main (round 10) on the whole observation, and CPython where it computes
        r["same"] += 1
        eq = h == m
        if c["cp"] is not None:
            eq = eq and _float_of(h["raw"]) == c["cp"]
        if c["which"] == "twice":
            eq = eq and not silent(h)
        r["same_equal"] += eq
        if not eq:
            r["wrong"].append((c["id"], "differs from main / CPython"))
    return r


def lineX(r: dict, cond: str) -> str:
    return (f"N645 cond={cond} cases={r['cases']} cross-realm={r['cross_refused']}/{r['cross']} "
            f"aliasing-refused={r['refused']}/{r['aliasing']} reserved-silent head={r['reserved_silent_head']} "
            f"main={r['reserved_silent_main']} of {r['reserved']} same-as-main={r['same_equal']}/{r['same']} "
            f"control-red={r['control_red']}/{r['cross']} witness-red={r['witness_red']} harness={r['harness']} wrong={len(r['wrong'])}")


@pytest.mark.parametrize("cond", CONDITIONS)
def test_n645_cross_realm_rows(observedX, cond):
    r = judgeX(observedX[cond])
    print(lineX(r, cond))
    assert r["harness"] == 0 and r["wrong"] == [], r["wrong"][:10]
    assert r["cross"] > 0 and r["cross_refused"] == r["cross"]
    assert r["reserved_silent_head"] == 0 and (r["reserved"] > 0 or mem_mode(cond) == "empty")
    # the paired control: main's (the old) test misses every cross-realm 2-D row; the review's witness computes a value
    # and the reserved-block rows return silent values. (Under the shared-memory condition the kernel's own memory is
    # not the shared one the harness gives the shim, so main's acceptance shows as an allocation and a kernel call
    # that traps, not as a value: RED all the same.)
    assert r["control_red"] == r["cross"]
    if not mem_mode(cond):
        assert r["witness_red"] == 1 and r["reserved_silent_main"] > 0


def test_n645_judge_controls(observedX):
    """The judge's own planted faults: a refusal with the wrong text, an allocation before it, a twin off by one ulp."""
    rows = observedX["ffi"]
    a = next(c for c in rows if c["alias"] and c["src"] == "foreign")
    bad = json.loads(json.dumps(a))
    bad["head"]["raw"]["message"] += "x"
    assert not refused(bad, bad["head"])
    bad = json.loads(json.dumps(a))
    bad["head"]["proof"]["allocs"] = 1
    assert not refused(bad, bad["head"])
    t = next(c for c in rows if c["view"] == "js")
    bad = json.loads(json.dumps(t))
    bad["cp"] = bad["cp"] + 2 ** -40
    assert judgeX([bad])["wrong"]


# ------------------------------------------------------------------------------------------- mutants of the changed lines
MUTANTS = {
    # (round 3 moved the row loop's decision into THE ownership authority, `__pyOwnsBuffer`; each mutant is planted on the
    # line that now carries its meaning)
    # the memory's current buffer never re-read (round 10's test)
    "rows-no-refresh": ("  return b === __pyMemBuffer(mem);\n}", "  return false;\n}"),
    # the probe trusted even where it cannot tell (an empty buffer: no byte to read)
    "rows-null-probe-trusted": ("  if (__pyProbeView !== null && __pyProbeView[0] !== undefined) return false;",
                                "  if (__pyProbeView === null || __pyProbeView[0] !== undefined) return false;"),
    # the replaced buffer stands for the current one (round 3: nothing is recorded on the way; the authority compares the
    # datum with the memory's current buffer itself)
    "rows-no-record": ("  return b === __pyMemBuffer(mem);\n}", "  return b === live;\n}"),
    # a view datum is not compared with the current buffer
    "datum-view-no-current": ("  if (b !== undefined) return __pyOwnsBuffer(ex.memory, bufs, live, b);", "  if (b !== undefined) return b === live || __pyWSHas(bufs, b);"),
    # a non-view datum (the ArrayBuffer itself) is not compared with the current buffer
    "datum-buffer-no-current": ("  return __pyOwnsBuffer(ex.memory, bufs, live, v);\n};",
                                "  return v === live || __pyWSHas(bufs, v);\n};"),
}


@pytest.mark.parametrize("mutant", sorted(MUTANTS))
def test_n645_mutants_are_red(built8, tmp_path, mutant):
    node, d = built8
    old, new = MUTANTS[mutant]
    src = SHIMS["ffi"].read_text(encoding="utf-8")
    assert src.count(old) == 1, mutant
    p = tmp_path / f"mut_{mutant}.mjs"
    p.write_text(src.replace(old, new), encoding="utf-8")
    killed = {}
    for cond in ("ffi", "ffi+shared"):
        cases = plan(mem_mode(cond))
        got = run_node(node, d, p, cases, f"mut_{mutant}_{cond}", _condition_env(cond))
        killed[cond] = [c["id"] for c, g in zip(cases, got) if c["alias"] and not refused(c, g)]
    print(f"N645-MUTANT {mutant} killed ffi={len(killed['ffi'])} ffi+shared={len(killed['ffi+shared'])}")
    assert killed["ffi"] or killed["ffi+shared"], f"mutant {mutant} survived"
