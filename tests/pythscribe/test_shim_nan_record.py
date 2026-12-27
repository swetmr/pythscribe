"""nanprop r6 (Opus r5 BLOCKER 1, SHOULD-FIX 1): every settleCall HOST carries an f64 argument's exact bits on EVERY call.

The root cause of the r4/r5 regressions is a NaN held in a JS number ARRAY: V8 keeps an all-number array in a double
backing store and canonicalizes a NaN written there once the writing code tiers up (`fff8000000000000` arrives as
`7ff8000000000000`). r5 fixed the npm glue (`bridge.rs`, `test_glue_nan_record.py`); the three shipped `list_buffer.mjs`
shims and the built Gradio chunk still marshalled into `new Array(args.length)` and called `f(...a)`, and their wire
decoder `decodeArgs` returned an array the Gradio frontend spread into the glue (`f(...args)`).

The fix (`list_buffer.mjs`, one source, the copies byte-identical; the chunk rebuilt by
`scripts/gradio_component_build.py`): THE argument record `{ n, a0, a1, ... }` (an object, whose fields keep the bits),
called through `callRecord` (each field read inline at the call; past 16 arguments a bound-function chain);
`decodeArgs` returns such a record (a `list[float]` wire decodes into a Float64Array); `Index.svelte` calls the glue
export with `callRecord`.

This gate drives every shipped host for `CALLS` calls per NaN pattern, through the shared exact judge
(`tests/sweep_judge`):
  * `call` on each shim copy and on the built chunk: Opus r5's witness `lnega(xs, a) = (-a) + xs[0]` with
    `xs = Float64Array([-5e-324])` (the caller's array generic), `lneg(xs, a) = -a` (SHOULD-FIX 1, pre-existing on
    main from call 5), the scalar `nega(a, b) = (-a) + b` and an 18-parameter kernel (the bound-chain arm), each
    argument passed as an Array AND as a record from `decodeArgs` (the Streamlit path, line for line);
  * the Gradio path, line for line: `decodeArgs` -> `callRecord(glue export, record)`.
Paired control: the same shim with the pre-r6 call restored (`new Array(n)` + `f(...a)`) loses a NaN's bits (RED).
"""
from __future__ import annotations

import json
import re
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate, gate_node

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from sweep_judge import compare, observe  # noqa: E402

WIDE = 18
KERNELS = '''from pythscribe import wasm


@wasm
def lnega(xs: list[float], a: float) -> float:
    return (-a) + xs[0]


@wasm
def lneg(xs: list[float], a: float) -> float:
    return -a


@wasm
def nega(a: float, b: float) -> float:
    return (-a) + b


@wasm
def wide(''' + ", ".join(f"a{i}: float" for i in range(WIDE)) + f''') -> float:
    return -a{WIDE - 1}
'''

# -nan, a negative payload NaN and a positive payload NaN (big-endian hex of the f64 bits)
PATTERNS = ["fff8000000000000", "fff80000deadbeef", "7ff80000deadbeef"]
CALLS = 60
SUB = "8000000000000001"  # -5e-324
ONE5 = "3ff8000000000000"  # 1.5

# (kernel, param types, the operands as (kind, bits): "x" = the NaN under test; "L" = a list[float] of one element)
CASES = {
    "lnega": (["list[float]", "float"], [("L", SUB), ("f", "x")]),
    "lneg": (["list[float]", "float"], [("L", ONE5), ("f", "x")]),
    "nega": (["float", "float"], [("f", "x"), ("f", SUB)]),
    "wide": (["float"] * WIDE, [("f", ONE5)] * (WIDE - 1) + [("f", "x")]),
}

SHIMS = {
    "ffi": ROOT / "pythscribe" / "ffi" / "list_buffer.mjs",
    "gradio-frontend": ROOT / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs",
    "streamlit": ROOT / "pythscribe" / "streamlit" / "wasm_component" / "list_buffer.mjs",
}
CHUNK_DIR = ROOT / "pythscribe" / "gradio" / "wasm_function" / "backend" / "gradio_wasmfunction" / "templates" / "component"

RUNNER = r"""
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { observe, emit } from %(observer)s;
const [,, shimPath, names, plan] = process.argv;
const ns = await import(pathToFileURL(shimPath).href);
const N = JSON.parse(names);
const ffi = Object.fromEntries(Object.entries(N).map(([k, v]) => [k, ns[v]]));
const P = JSON.parse(readFileSync(plan, "utf8"));
const f64 = new Float64Array(1), u64 = new BigUint64Array(f64.buffer);
const num = (h) => { u64[0] = BigInt("0x" + h); return f64[0]; };
const hex = (h) => { const b = []; for (let i = 7; i >= 0; i--) b.push(h.slice(2 * i, 2 * i + 2)); return b.join(""); };
const out = {};
for (const c of P.cases) {
  const kernel = await ffi.instantiate(readFileSync(c.wasm));
  const glue = c.glue ? await import(pathToFileURL(c.glue).href) : null;
  for (const h of P.patterns) {
    for (const mode of P.modes) {
      if (mode === "gradio" && !glue) continue;
      const seen = [];
      for (let i = 0; i < P.calls; i++) {
        try {
          if (mode === "array") {
            // the caller's own Array: a list operand makes it generic (Opus r5's witness), the floats unboxed
            const args = [];
            for (const [k, b] of c.ops) args.push(k === "L" ? new Float64Array([num(b === "x" ? h : b)]) : num(b === "x" ? h : b));
            seen.push(observe(ffi.call(kernel, c.fn, c.types, args, { returnType: "float" }).value));
          } else {
            // the wires the server sends (`_encode_args`: a float as its little-endian IEEE-754 hex)
            const wires = c.ops.map(([k, b]) => k === "L" ? [hex(b === "x" ? h : b)] : hex(b === "x" ? h : b));
            const rec = ffi.decodeArgs(c.types, wires);
            if (mode === "streamlit") seen.push(observe(ffi.call(kernel, c.fn, c.types, rec, { returnType: "float" }).value));
            else seen.push(observe(ffi.callRecord(glue[c.fn], rec)));  // Index.svelte::run, line for line
          }
        } catch (e) { seen.push({ js: "error", name: String(e && e.name), message: String(e && e.message) }); }
      }
      out[`${c.fn}|${h}|${mode}`] = seen;
    }
  }
}
emit(out);  // R4-3: the recorder writes its records (never JSON.stringify)
"""


def _f(bits: str) -> float:
    return struct.unpack(">d", bytes.fromhex(bits))[0]


def _want(fn: str, h: str) -> float:
    x = _f(h)
    return {"lnega": lambda: (-x) + _f(SUB), "lneg": lambda: -x, "nega": lambda: (-x) + _f(SUB),
            "wide": lambda: -x}[fn]()


def chunk_path() -> Path:
    found = sorted(CHUNK_DIR.glob("list_buffer-*.js"))
    assert len(found) == 1, found
    return found[0]


def export_names(path: Path) -> dict:
    """{shim export: the module's exported name} (the built chunk renames its exports: `export { call as n, ... }`)."""
    src = path.read_text(encoding="utf-8")
    m = re.search(r"export\s*\{([^}]*)\}\s*;?\s*$", src)
    if m is None:  # the source shim: `export function call(...)`
        return {n: n for n in ("call", "decodeArgs", "callRecord", "instantiate")}
    pairs = dict(re.findall(r"([\w$]+)\s+as\s+([\w$]+)", m.group(1)))
    return {n: pairs[n] for n in ("call", "decodeArgs", "callRecord", "instantiate")}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    node = gate_node()
    from pythscribe.build import build_module
    d = tmp_path_factory.mktemp("shim_nan")
    src = d / "kernels.py"
    src.write_text(KERNELS, encoding="utf-8")
    try:
        build_module(src, force=True, quiet=True)
    except Exception as e:  # noqa: BLE001 -- the compiler is a precondition of this gate
        gate(False, f"the @wasm build is required: {e}")
    return node, d


def run_host(node: str, d: Path, shim: Path, modes: list[str], calls: int = CALLS) -> dict:
    from sweep_judge import V8_OBSERVER
    art = d / "__pythscribe__"
    plan = {"patterns": PATTERNS, "calls": calls, "modes": modes,
            "cases": [{"fn": fn, "types": t, "ops": ops, "wasm": str(art / fn / f"{fn}.wasm"),
                       "glue": str(art / fn / f"{fn}.glue.js")} for fn, (t, ops) in CASES.items()]}
    (d / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    runner = d / "run_shim.mjs"
    runner.write_text(RUNNER % {"observer": json.dumps(V8_OBSERVER.as_uri())}, encoding="utf-8")
    p = subprocess.run([node, str(runner), str(shim), json.dumps(export_names(shim)), str(d / "plan.json")],
                       capture_output=True, text=True, timeout=600)
    assert p.returncode == 0, p.stderr[-3000:]
    return json.loads(p.stdout)


def losses(raw: dict) -> dict:
    """{fn|pattern|mode: [(call number, differing fields)]} of every call that is not CPython's float, exactly (the
    shim's declared `-> float` return is a plain JS number: compared on its f64 bits; the type is the wire's)."""
    bad = {}
    for key, seen in raw.items():
        fn, h, _mode = key.split("|")
        want = observe(_want(fn, h))
        for i, o in enumerate(seen):
            if o.get("js") != "number" or o.get("boxed"):
                bad.setdefault(key, []).append((i + 1, ["kind", o.get("js"), o.get("message")]))
                continue
            got = observe(_f(o["bits"]))
            diff = compare(want, got)
            if diff:
                bad.setdefault(key, []).append((i + 1, diff))
    return bad


def test_every_shim_copy_is_the_one_source():
    src = SHIMS["ffi"].read_bytes()
    assert all(p.read_bytes() == src for p in SHIMS.values())
    assert "const callArgs = { n: nArgs };" in src.decode() and "(a) => callRecord(f, a)" in src.decode()
    assert "new Array(args.length)" not in src.decode() and "f(...a)" not in src.decode()
    # nanprop r7: THE argument record is read once at entry (`snapshotArgs`), never W1's Array snapshot
    assert "const args = snapshotArgs(argsIn, fn, paramTypes.length);" in src.decode() and "new Array(argsIn.length)" not in src.decode()


@pytest.mark.parametrize("host", [*SHIMS, "gradio-chunk"])
def test_every_call_keeps_the_nan_bits(built, host):
    """Every kernel, every NaN pattern, `CALLS` calls (V8 tiers the shim up within the first ~10), as an Array and as
    a `decodeArgs` record through `call`, and through `callRecord` on the glue: each call equals CPython exactly."""
    node, d = built
    shim = chunk_path() if host == "gradio-chunk" else SHIMS[host]
    raw = run_host(node, d, shim, ["array", "streamlit", "gradio"])
    assert len(raw) == len(CASES) * len(PATTERNS) * 3 and all(len(v) == CALLS for v in raw.values()), sorted(raw)
    assert losses(raw) == {}


def test_control_the_array_record_loses_the_nan_bits(built, tmp_path):
    """The paired control: the shim with the pre-r6 call restored (the record copied into `new Array(n)` and spread)
    loses a NaN's bits on some call (RED), so the gate above sees the property it claims."""
    node, d = built
    js = SHIMS["ffi"].read_text(encoding="utf-8")
    anchor = "(a) => callRecord(f, a)"
    assert js.count(anchor) == 1
    mut = js.replace(anchor, '(a) => { const c = new Array(a.n); for (let i = 0; i < a.n; i++) c[i] = a["a" + i]; '
                             "return f(...c); }")
    shim = tmp_path / "list_buffer_array_mutant.mjs"
    shim.write_text(mut, encoding="utf-8")
    bad = losses(run_host(node, d, shim, ["array", "streamlit"], calls=200))
    assert bad, "the array-record mutant kept every NaN: the gate cannot see the V8 canonicalization"
    print("[shim control] lost:", json.dumps({k: v[:2] for k, v in sorted(bad.items())[:6]}))


# ------------------------------------------------------------------- nanprop r7 (Codex r6 B1): the slot is read once
SUM_SQUARES = ROOT / "examples" / "wasm-use-cases" / "__pythscribe__" / "sum_squares" / "sum_squares.wasm"
GETTER_JS = r"""
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const [,, shimPath, names, wasm] = process.argv;
const ns = await import(pathToFileURL(shimPath).href);
const N = JSON.parse(names);
const ffi = Object.fromEntries(Object.entries(N).map(([k, v]) => [k, ns[v]]));
const k = await ffi.instantiate(readFileSync(wasm));
const out = {};
for (const shape of ["array", "record"]) {
  // Codex r6's witness: args[0] is a getter returning Float64Array([2]) that sets the element to 3 on its third read
  const xs = new Float64Array([2]);
  let reads = 0;
  const args = shape === "array" ? [] : { n: 1 };
  Object.defineProperty(args, shape === "array" ? "0" : "a0", {
    get() { reads++; if (reads === 3) xs[0] = 3; return xs; }, enumerable: true });
  let value = null, err = null;
  try { value = ffi.call(k, "sum_squares", ["list[float]"], args, { returnType: "float" }).value; }
  catch (e) { err = String(e && e.name) + ": " + String(e && e.message); }
  out[shape] = { value, err, reads, xs0: xs[0] };
}
process.stdout.write(JSON.stringify(out));
"""


@pytest.mark.parametrize("host", [*SHIMS, "gradio-chunk"])
def test_codex_r6_getter_slot_is_read_once(tmp_path, host):
    """Codex r6 B1 (RCA M7-1): every caller slot is read exactly ONCE, into THE argument record, and every later use
    reads the record. CPython `sum_squares(xs)` with `xs = [2.0]` gives 4.0 and leaves `xs[0] == 2`, evaluating `xs`
    once; the shim reads the getter once (main 0df0ef39 read it twice, r6 three times, so r6 left 3), for the caller's
    Array and for an argument record alike, and raises nothing."""
    node = gate_node()
    ns: dict = {}
    src = (ROOT / "examples" / "wasm-use-cases" / "__pythscribe__" / "sum_squares" / "sum_squares.ps").read_text()
    exec("\n".join(ln for ln in src.splitlines() if not ln.startswith("@")), ns)  # noqa: S102 -- the CPython oracle
    xs = [2.0]
    want = (ns["sum_squares"](xs), xs[0])
    assert want == (4.0, 2.0)
    shim = chunk_path() if host == "gradio-chunk" else SHIMS[host]
    (tmp_path / "g.mjs").write_text(GETTER_JS, encoding="utf-8")
    names = dict(export_names(shim))
    p = subprocess.run([node, str(tmp_path / "g.mjs"), str(shim), json.dumps(names), str(SUM_SQUARES)],
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-2000:]
    got = json.loads(p.stdout)
    for shape, o in got.items():
        assert (o["err"], o["value"], o["xs0"], o["reads"]) == (None, want[0], want[1], 1), (shape, o)


def test_control_a_rereading_shim_is_red_on_the_getter_witness(tmp_path):
    """The paired control: the shim with every use rereading the caller's slot (no snapshot record; the
    `reread-arg` mutant of `nanprop_sweep.SHIM_MUTANTS`) reads the getter more than once (RED)."""
    node = gate_node()
    js = SHIMS["ffi"].read_text(encoding="utf-8")
    anchor = 'const arg = (i) => args[__pyAKey(i)];'
    assert js.count(anchor) == 1
    shim = tmp_path / "list_buffer_reread.mjs"
    shim.write_text(js.replace(anchor, 'const arg = (i) => (Array.isArray(argsIn) ? argsIn[i] : argsIn[__pyAKey(i)]);'),
                    encoding="utf-8")
    (tmp_path / "g.mjs").write_text(GETTER_JS, encoding="utf-8")
    p = subprocess.run([node, str(tmp_path / "g.mjs"), str(shim), json.dumps(export_names(shim)), str(SUM_SQUARES)],
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-2000:]
    got = json.loads(p.stdout)
    print("[shim control reread]", json.dumps(got, sort_keys=True))
    assert all(o["reads"] > 1 for o in got.values()), got


HUGE_JS = r"""
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const [,, shimPath, names, wasm] = process.argv;
const ns = await import(pathToFileURL(shimPath).href);
const ffi = Object.fromEntries(Object.entries(JSON.parse(names)).map(([k, v]) => [k, ns[v]]));
const k = await ffi.instantiate(readFileSync(wasm));
const out = [];
for (const a of [{ n: 1e9 }, Object.assign([], { length: 1e9 })]) {
  const t = Date.now();
  try { ffi.call(k, "sum_squares", ["list[float]"], a, { returnType: "float" }); out.push({ ok: true }); }
  catch (e) { out.push({ message: String(e && e.message), ms: Date.now() - t }); }
}
process.stdout.write(JSON.stringify(out));
"""


@pytest.mark.parametrize("host", [*SHIMS, "gradio-chunk"])
def test_the_argument_count_is_checked_before_any_slot_is_read(tmp_path, host):
    """nanprop r7 self-review: `snapshotArgs` checks the count against the kernel's arity BEFORE it reads a slot, so a
    record claiming `n = 1e9` (or a sparse Array of that length) is refused at once, never walked."""
    node = gate_node()
    shim = chunk_path() if host == "gradio-chunk" else SHIMS[host]
    (tmp_path / "h.mjs").write_text(HUGE_JS, encoding="utf-8")
    p = subprocess.run([node, str(tmp_path / "h.mjs"), str(shim), json.dumps(export_names(shim)), str(SUM_SQUARES)],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr[-2000:]
    for o in json.loads(p.stdout):
        assert o.get("message") == "pythscribe ffi: sum_squares takes 1 params, got 1000000000 args" and o["ms"] < 1000, o
