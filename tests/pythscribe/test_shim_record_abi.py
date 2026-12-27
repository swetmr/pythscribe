"""nanprop r10 (cloud_rules "Edge sweep" steps 5-6, on the merged tree with W1 r8): THE argument record's functions
(`isArgRecord`, `callRecord`, `snapshotArgs`, `decodeArgs`; nanprop r6 / r7) reach 100 % whole-function block coverage
from GENERATED rows. W1 r8's coverage gate (`test_w1_coverage.py`, targets derived from `git diff origin/main`) found
that on the merged tree neither W1's rows nor nanprop's shim sweep reached `callRecord`'s arity table beyond 1-2,
`snapshotArgs`' refusals or `decodeArgs`' refusals (measured: callRecord 3 of 20 V8 ranges, snapshotArgs 2 of 7,
decodeArgs 8 of 11).

The axes are derived from the code itself, never listed by hand:
  * the ARITY axis is `callRecord`'s own `case <n>:` table plus its bound-chain `default` (n = max + 1, max + 2), read
    from each host's source; every operand POSITION of every arity carries a NaN of the other sign with a payload
    (`fff80000deadbeef`), the other operands `1.5`, through a probe whose fixed parameters each read their own bits;
    `CALLS` calls per cell (V8 tier-up);
  * the RECORD-SHAPE axis of `isArgRecord` / `snapshotArgs` (an Array, a record, and each non-record shape the
    predicate refuses: null, a number, a string, a typed array, `n` negative / fractional / missing, an Array of the
    wrong length, a record of the wrong `n`), each refusal judged on its exact type and message;
  * the WIRE axis of `decodeArgs` (its `ARG_WIRE_TYPES` table, read from the host): each accepted type with a
    well-formed wire (`decodeArgs` -> `call`, the value's bits), and each refusal arm (paramTypes / wires not arrays,
    a length mismatch, a type outside the table, a list wire that is not an array), exact messages.
Every host: the three byte-identical shim copies and the built Gradio chunk (its renamed exports).
MEASURED: the rows run under `NODE_V8_COVERAGE`, and every V8 range of the four functions executes (no exclusion).
Paired control: a shim whose `callRecord` canonicalizes the NaN at arity 3 is RED on exactly the arity-3 cells."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

try:
    from conftest import gate, gate_node
except ImportError:  # imported as a library by a coverage harness outside pytest
    gate = gate_node = None

ROOT = Path(__file__).resolve().parents[2]
SHIMS = {
    "ffi": ROOT / "pythscribe" / "ffi" / "list_buffer.mjs",
    "gradio-frontend": ROOT / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs",
    "streamlit": ROOT / "pythscribe" / "streamlit" / "wasm_component" / "list_buffer.mjs",
}
CHUNK_DIR = ROOT / "pythscribe" / "gradio" / "wasm_function" / "backend" / "gradio_wasmfunction" / "templates" / "component"
FUNCS = ("isArgRecord", "callRecord", "snapshotArgs", "decodeArgs")
NAN = "fff80000deadbeef"
ONE5 = "3ff8000000000000"
CALLS = 40
KERNEL = "from pythscribe import wasm\n\n\n@wasm\ndef neg1(a: float) -> float:\n    return -a\n"


def chunk_path() -> Path:
    found = sorted(CHUNK_DIR.glob("list_buffer-*.js"))
    assert len(found) == 1, found
    return found[0]


def hosts() -> dict[str, Path]:
    return {**SHIMS, "chunk": chunk_path()}


def export_names(path: Path) -> dict:
    src = path.read_text(encoding="utf-8")
    m = re.search(r"export\s*\{([^}]*)\}\s*;?\s*$", src)
    names = ("call", "decodeArgs", "callRecord", "instantiate", "ARG_WIRE_TYPES", "isArgRecord")
    if m is None:
        return {n: n for n in names}
    pairs = dict(re.findall(r"([\w$]+)\s+as\s+([\w$]+)", m.group(1)))
    return {n: pairs[n] for n in names if n in pairs}  # the chunk exports no ARG_WIRE_TYPES / isArgRecord


def arities(src: str) -> list[int]:
    """`callRecord`'s arity table from the host's own source: every `case <n>:` and two past its max (the default)."""
    body = src[src.index("function callRecord"):]
    body = body[:body.index("\n}\n")]
    cases = sorted({int(n) for n in re.findall(r"case (\d+):", body)})
    assert cases == list(range(len(cases))) and "default:" in body, cases
    return cases + [cases[-1] + 1, cases[-1] + 2]


def le_hex(be: str) -> str:
    """A float wire: the f64's little-endian IEEE-754 hex (`pythscribe.gradio._encode_args`)."""
    return "".join(be[2 * i:2 * i + 2] for i in range(7, -1, -1))


def argerr(where: str, what: str, w) -> str:
    """`list_buffer.mjs::argError`'s message (JSON.stringify of the wire)."""
    return f"pythscribe ffi: {where}: {what}, got {json.dumps(w, separators=(',', ':'))}; refused"


def shape_cases() -> list[tuple[str, str, str | None, str | None]]:
    """(label, the JS expression of `argsIn` for `call(k, "neg1", ["float"], argsIn)`, the error type, the message) of
    the record-shape axis (None: a value cell, judged on its bits)."""
    bad = "pythscribe ffi: neg1: the arguments must be an Array or an argument record { n, a0, a1, ... }"
    return [
        # the caller's Array is GENERIC (`[null]`, then the slot written): an all-number array literal is the
        # CALLER's double backing store, which V8 canonicalizes once the caller tiers up (r5/r6) before `call` runs
        ("array", "(() => { const a = [null]; a[0] = NUM(NAN); return a; })()", None, None),
        ("record", "{ n: 1, a0: NUM(NAN) }", None, None),
        ("null", "null", "TypeError", bad),
        ("number", "5", "TypeError", bad),
        ("string", "'s'", "TypeError", bad),
        ("typed", "new Float64Array([1.5])", "TypeError", bad),
        ("n-negative", "{ n: -1 }", "TypeError", bad),
        ("n-fraction", "{ n: 1.5, a0: 1.5 }", "TypeError", bad),
        ("n-missing", "{ a0: 1.5 }", "TypeError", bad),
        ("array-short", "[]", "Error", "pythscribe ffi: neg1 takes 1 params, got 0 args"),
        ("array-long", "[1.5, 2.5]", "Error", "pythscribe ffi: neg1 takes 1 params, got 2 args"),
        ("record-n0", "{ n: 0 }", "Error", "pythscribe ffi: neg1 takes 1 params, got 0 args"),
        ("record-n2", "{ n: 2, a0: 1.5, a1: 2.5 }", "Error", "pythscribe ffi: neg1 takes 1 params, got 2 args"),
    ]


def record_refusals() -> list[tuple[str, str]]:
    """`callRecord(f, x)` for each value `isArgRecord` refuses (TypeError, exact message)."""
    return [(lab, js) for lab, js in [("array", "[]"), ("null", "null"), ("number", "5"), ("typed", "new Float64Array(1)"),
                                       ("n-negative", "{ n: -1 }"), ("n-fraction", "{ n: 0.5 }"), ("n-missing", "{}")]]


def wire_cases(table: dict) -> list[tuple[str, str, str, str | None, str | None]]:
    """(label, paramTypes JSON, wires JSON, the error type, the message) of `decodeArgs`' arms; every type of the
    host's `ARG_WIRE_TYPES` table with a well-formed wire, then each refusal."""
    ok = {"int": "0x5", "float": le_hex(NAN), "bool": True, "str": "s", "list[int]": ["0x1", "-0x2"],
          "list[float]": [le_hex(NAN), le_hex(ONE5)]}
    missing = sorted(set(table) - set(ok))
    if missing:
        raise KeyError(f"no generated wire for the accepted wire type(s) {missing}")
    rows = [(f"ok:{t}", json.dumps([t]), json.dumps([ok[t]]), None, None) for t in sorted(table)]
    mism = "pythscribe ffi: decodeArgs: {} does not match {} argument wire(s); refused"
    rows += [
        ("types-not-array", json.dumps("float"), json.dumps(["x"]), "TypeError", mism.format('"float"', 1)),
        ("wires-not-array", json.dumps(["float"]), json.dumps("x"), "TypeError", mism.format('["float"]', "string")),
        ("length-mismatch", json.dumps(["float", "float"]), json.dumps([le_hex(ONE5)]), "TypeError",
         mism.format('["float","float"]', 1)),
        ("type-outside-table", json.dumps(["list[bool]"]), json.dumps([[True]]), "TypeError",
         argerr("argument 0 (list[bool])", "no argument wire for the parameter type list[bool]", [True])),
        ("list-wire-not-array", json.dumps(["list[float]"]), json.dumps([le_hex(ONE5)]), "TypeError",
         argerr("argument 0 (list[float])", "a list wire is an array", le_hex(ONE5))),
    ]
    return rows


RUNNER = r"""
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const [,, shimPath, names, planPath] = process.argv;
const ns = await import(pathToFileURL(shimPath).href);
const N = JSON.parse(names);
const S = Object.fromEntries(Object.entries(N).map(([k, v]) => [k, ns[v]]));
const P = JSON.parse(readFileSync(planPath, "utf8"));
const f64 = new Float64Array(1), u64 = new BigUint64Array(f64.buffer);
const NUM = (h) => { u64[0] = BigInt("0x" + h); return f64[0]; };
const B = (x) => { f64[0] = x; return u64[0].toString(16).padStart(16, "0"); };
const NAN = P.nan;
const err = (e) => ({ err: String(e && e.name), msg: String(e && e.message) });
const out = { arity: {}, rec: {}, shape: {}, wire: {}, table: S.ARG_WIRE_TYPES ? Object.keys(S.ARG_WIRE_TYPES) : null };
// the arity axis: a probe with n FIXED parameters, each read to its own bits (no rest array, no arguments object)
for (const n of P.arities) {
  const ps = Array.from({ length: n }, (_, i) => "p" + i);
  const probe = new Function("B", `return function (${ps.join(", ")}) { return [${ps.map((p) => `B(${p})`).join(", ")}]; };`)(B);
  for (const p of (n === 0 ? [null] : ps.map((_, i) => i))) {
    const seen = new Set();
    for (let c = 0; c < P.calls; c++) {
      const r = { n };
      for (let i = 0; i < n; i++) r["a" + i] = NUM(i === p ? NAN : P.one5);
      try { seen.add(JSON.stringify(S.callRecord(probe, r))); } catch (e) { seen.add(JSON.stringify(err(e))); }
    }
    out.arity[`${n}|${p ?? "g"}`] = [...seen];
  }
}
for (const [lab, js] of P.rec) {
  try { S.callRecord(() => 0, eval(`(${js})`)); out.rec[lab] = { ok: true }; } catch (e) { out.rec[lab] = err(e); }
}
const k = await S.instantiate(readFileSync(P.wasm));
for (const [lab, js] of P.shape) {
  const seen = new Set();
  for (let c = 0; c < P.calls; c++) {
    try { seen.add(JSON.stringify({ bits: B(S.call(k, "neg1", ["float"], eval(`(${js})`), { returnType: "float" }).value) })); }
    catch (e) { seen.add(JSON.stringify(err(e))); }
  }
  out.shape[lab] = [...seen];
}
for (const [lab, ts, ws] of P.wire) {
  try {
    const r = S.decodeArgs(JSON.parse(ts), JSON.parse(ws));
    const v = [];
    for (let i = 0; i < r.n; i++) {
      const x = r["a" + i];
      v.push(typeof x === "number" ? { f: B(x) } : x instanceof Float64Array ? { f64: Array.from(x, B) } :
             Array.isArray(x) ? { arr: x.map((y) => typeof y === "bigint" ? y.toString() + "n" : y) } :
             typeof x === "bigint" ? { big: x.toString() } : { v: x });
    }
    out.wire[lab] = { n: r.n, v };
  } catch (e) { out.wire[lab] = err(e); }
}
process.stdout.write(JSON.stringify(out));
"""


def build(d: Path) -> None:
    from pythscribe.build import build_module
    src = d / "k.py"
    src.write_text(KERNEL, encoding="utf-8")
    build_module(src, force=True, quiet=True)


def generated_rows(shim: Path, d: Path, node: str = "node") -> list[str]:
    """THE generated rows of this axis on `shim` (its failures; [] = all exact): a library entry for coverage
    harnesses that measure the shim under their own `NODE_V8_COVERAGE` (`_w1_coverage.measure` on a merged tree)."""
    d.mkdir(parents=True, exist_ok=True)
    build(d)
    return failures(run(node, d, shim))


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    node = gate_node()
    d = tmp_path_factory.mktemp("shim_record_abi")
    try:
        build(d)
    except Exception as e:  # noqa: BLE001 -- the compiler is a precondition of this gate
        gate(False, f"the @wasm build is required: {e}")
    return node, d


def run(node: str, d: Path, shim: Path, cov: Path | None = None) -> dict:
    src = shim.read_text(encoding="utf-8")
    # the wire table the host reads (the chunk inlines it unexported: the frontend copy it is built from)
    tsrc = shim if "ARG_WIRE_TYPES" in export_names(shim) else SHIMS["gradio-frontend"]
    table = json.loads(subprocess.run([node, "--input-type=module", "-e",
                                       f"import * as m from {json.dumps(tsrc.as_uri())}; "
                                       "process.stdout.write(JSON.stringify(m.ARG_WIRE_TYPES))"],
                                      capture_output=True, text=True, check=True).stdout)
    plan = {"nan": NAN, "one5": ONE5, "calls": CALLS, "arities": arities(src), "wasm": str(d / "__pythscribe__" / "neg1" / "neg1.wasm"),
            "rec": record_refusals(), "shape": [(lab, js) for lab, js, _t, _m in shape_cases()],
            "wire": [(lab, ts, ws) for lab, ts, ws, _t, _m in wire_cases(table)]}
    (d / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    runner = d / "run.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    env = None
    if cov is not None:
        import os
        env = os.environ | dict(NODE_V8_COVERAGE=str(cov))
    p = subprocess.run([node, str(runner), str(shim), json.dumps(export_names(shim)), str(d / "plan.json")],
                       capture_output=True, text=True, timeout=600, env=env)
    assert p.returncode == 0, p.stderr[-3000:]
    return dict(json.loads(p.stdout), plan=plan, table_py=table)


def failures(res: dict) -> list[str]:
    """Every generated row that is not CPython's / the contract's exact outcome."""
    bad = []
    plan = res["plan"]
    for n in plan["arities"]:
        for p in ([None] if n == 0 else range(n)):
            want = [json.dumps([NAN if i == p else ONE5 for i in range(n)])]
            got = res["arity"][f"{n}|{'g' if p is None else p}"]
            if got != [want[0].replace(" ", "")]:
                bad.append(f"arity {n} position {p}: {got[:3]}")
    msg = "pythscribe ffi: callRecord: expected an argument record { n, a0, a1, ... }"
    for lab, _js in record_refusals():
        if res["rec"][lab] != {"err": "TypeError", "msg": msg}:
            bad.append(f"callRecord refusal {lab}: {res['rec'][lab]}")
    neg = "7ff80000deadbeef"  # CPython: -(fff80000deadbeef) flips the sign only
    for lab, _js, t, m in shape_cases():
        want = [json.dumps({"bits": neg}, separators=(",", ":"))] if t is None else \
            [json.dumps({"err": t, "msg": m}, separators=(",", ":"))]
        if res["shape"][lab] != want:
            bad.append(f"call shape {lab}: {res['shape'][lab]} (want {want})")
    for lab, ts, ws, t, m in wire_cases(res["table_py"]):
        got = res["wire"][lab]
        if t is not None:
            if got != {"err": t, "msg": m}:
                bad.append(f"decodeArgs {lab}: {got} (want {t}: {m})")
        elif not (got.get("n") == 1 and "err" not in got):
            bad.append(f"decodeArgs {lab}: {got}")
    exp = {"ok:float": {"f": NAN}, "ok:list[float]": {"f64": [NAN, ONE5]}, "ok:int": {"f": "4014000000000000"}, "ok:bool": {"v": True},
           "ok:str": {"v": "s"}, "ok:list[int]": {"arr": [1, -2]}}
    for lab, v in exp.items():
        if res["wire"].get(lab, {}).get("v") != [v]:
            bad.append(f"decodeArgs {lab}: {res['wire'].get(lab)} (want {v})")
    return bad


def function_coverage(cov: Path, shim: Path) -> dict:
    """{function: (V8 ranges, executed, [uncovered text])} of FUNCS in `shim`'s script (innermost-range counts)."""
    u16 = shim.read_bytes().decode("utf-8").encode("utf-16-le", "surrogatepass")  # exact: V8 offsets count \r (winfix1 M2)
    out = {}
    for f in sorted(cov.glob("coverage-*.json")):
        for res in json.loads(f.read_text(encoding="utf-8"))["result"]:
            if res["url"] != shim.as_uri():
                continue
            for fn in res["functions"]:
                if fn["functionName"] in FUNCS:
                    rs = fn["ranges"]
                    unc = [" ".join(u16[2 * r["startOffset"]:2 * r["endOffset"]].decode("utf-16-le").split())[:100]
                           for r in rs if r["count"] == 0]
                    out[fn["functionName"]] = (len(rs), len(rs) - len(unc), unc)
    return out


@pytest.mark.parametrize("host", sorted(SHIMS) + ["chunk"])
def test_the_record_functions_carry_every_arity_and_refuse_every_other_shape(built, host):
    node, d = built
    res = run(node, d, hosts()[host])
    assert res["table"] is None or set(res["table"]) == set(res["table_py"])
    assert failures(res) == []


@pytest.mark.parametrize("host", ["ffi", "chunk"])
def test_the_record_functions_are_fully_covered_by_the_generated_rows(built, tmp_path, host):
    """Measured (cloud_rules step 6): every V8 range of `isArgRecord`, `callRecord`, `snapshotArgs` and `decodeArgs`
    executes from the generated rows alone (the gradio-frontend and streamlit copies are byte-identical to ffi)."""
    node, d = built
    shim = hosts()[host]
    cov = tmp_path / "v8cov"
    assert failures(run(node, d, shim, cov)) == []
    got = function_coverage(cov, shim)
    assert set(got) == set(FUNCS), got
    for name, (n, ok, unc) in got.items():
        print(f"[coverage] {host} {name}: {ok}/{n} V8 ranges executed")
        assert unc == [], (name, unc)


def test_control_a_canonicalizing_arity_is_red_on_exactly_its_cells(built, tmp_path):
    """The paired negative control: `callRecord` canonicalizing the NaN at arity 3 turns exactly the arity-3 cells RED."""
    node, d = built
    src = SHIMS["ffi"].read_text(encoding="utf-8")
    a = "    case 3: return f(r.a0, r.a1, r.a2);\n"
    assert src.count(a) == 1
    mut = tmp_path / "list_buffer.mjs"
    mut.write_text(src.replace(a, "    case 3: return f(r.a0, r.a1, Number.isNaN(r.a2) ? NaN : r.a2);\n"), encoding="utf-8")
    for dep in SHIMS["ffi"].parent.glob("*.mjs"):  # the shim's own sibling imports, if any
        if dep.name != "list_buffer.mjs":
            (tmp_path / dep.name).write_text(dep.read_text(encoding="utf-8"), encoding="utf-8")
    bad = failures(run(node, d, mut))
    assert bad == ["arity 3 position 2: " + str([json.dumps([ONE5, ONE5, "7ff8000000000000"]).replace(" ", "")])], bad
