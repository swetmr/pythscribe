"""The aliasing boundary's shared gates (round 8): the exact judge's paired controls, the performance gate's rule, and
the whole-function V8 block coverage of every function of the shim this work changed, from the generated rows alone
(the growth, order, aliasing and reviewer-family generators, through their own runners)."""
from __future__ import annotations

import os
import sys

import pytest

import _e29d6_judge as JD
from conftest import gate_node
from test_e29d_growth import ROOT, SHIMS

J = JD.J
KEY = JD.KEY


# ------------------------------------------------------------------------------------------- the judge's controls
def test_exact_judge_sees_type_value_message_and_extras():
    """Planted changes each turn the shared judge RED: an int observed as the str of it, a different value, a refusal
    message changed one character after its 210th, a hook run twice, a residual admitted without main's own record."""
    cp = {"obs": J.observe(17), "hookRuns": 1}
    num = {"raw": {"js": "number", "boxed": False, "bits": "4031000000000000"}, "hookRuns": 1}
    assert JD.matches(cp, num)
    as_str = {**num, "raw": {"js": "string", "v": "17"}}
    other = {**num, "raw": {"js": "number", "boxed": False, "bits": "4032000000000000"}}
    assert not JD.matches(cp, as_str) and not JD.matches(cp, other)
    assert JD.judge_exact([{"id": 0, "cp": cp, "main": num, "head": as_str}])["regressions"]
    assert JD.judge_exact([{"id": 0, "cp": cp, "main": num, "head": {**num, "hookRuns": 2}}])["regressions"]
    assert JD.judge_exact([{"id": 0, "cp": cp, "main": num, "head": num}])["right"] == 1
    msg = "x" * 220
    err = {"raw": {"js": "error", "name": "TypeError", "message": msg, "args": None}, "hookRuns": 0}
    cpe = {"err": {"name": "TypeError", "message": msg}, "hookRuns": 0}
    assert JD.matches(cpe, err)
    cut = {**err, "raw": {**err["raw"], "message": msg[:211] + "y" + msg[212:]}}
    assert not JD.matches(cpe, cut)
    assert JD.judge_exact([{"id": 0, "cp": cpe, "main": err, "head": cut}])["regressions"]
    res = lambda c: True  # noqa: E731
    assert JD.judge_exact([{"id": 0, "cp": cp, "main": other, "head": other}], residual=res, equal_main=True)["residual"] == [0]
    assert JD.judge_exact([{"id": 0, "cp": cp, "main": other, "head": other}], residual=lambda c: False)["wrong"]
    assert JD.judge_exact([{"id": 0, "cp": cp, "main": other, "head": {**other, "hookRuns": 2}}], residual=res,
                          equal_main=True)["wrong"], "a residual needs CPython's hook count"
    assert JD.judge_exact([{"id": 0, "cp": cp, "main": None, "head": other}], residual=res)["wrong"]
    assert JD.judge_exact([{"id": 0, "cp": cp, "main": other, "head": as_str}], residual=res, equal_main=True)["wrong"]
    # the aliasing contract: only THE keyed refusal (its full message, key, finding, no hook) is refused-by-key
    want = JD.alias_want("k", "param 0 row 1", hookRuns=0)
    good = {"raw": want["raw"], "key": KEY, "finding": KEY, "hookRuns": 0, "aliasAt": ["param 0 row 1"]}
    case = lambda head: {"id": 0, "cp": cp, "main": num, "head": head, "alias": True, "alias_want": want}  # noqa: E731
    assert JD.judge_contract([case(good)])["refused_by_key"] == [0]
    for bad in ({**good, "hookRuns": 1}, {**good, "key": None}, {**good, "raw": {**good["raw"], "message": good["raw"]["message"][:-1]}},
                {**good, "raw": {**good["raw"], "name": "TypeError"}}, num):
        assert JD.judge_contract([case(bad)])["wrong"], bad
    # the declared-type compare of the growth generator: a float's bits, an int as a Number or a BigInt, never a str
    assert JD.matches_declared("float", 1.5, {"js": "number", "boxed": False, "bits": JD._bits(1.5)})
    assert not JD.matches_declared("float", 1.5, {"js": "string", "v": "1.5"})
    assert JD.matches_declared("int", 2 ** 60, {"js": "bigint", "digits": str(2 ** 60)})
    assert not JD.matches_declared("int", 2 ** 60, {"js": "number", "boxed": False, "bits": JD._bits(float(2 ** 60))})
    assert not JD.matches_declared("int", 3, {"js": "string", "v": "3"})


def test_perf_gate_judge_fails_what_it_cannot_resolve():
    """The performance gate's rule, on synthetic round ratios: an A/A band that cannot resolve the ceiling fails; a slow
    head fails; a planted slowdown that is not seen fails; an empty or non-finite sample fails."""
    sys.path.insert(0, str(ROOT / "benchmarks" / "e29d_shim_marshal"))
    import gate as G

    def arm(center: float, spread: float, n: int = 61) -> list[float]:
        return [center + spread * ((i * 37) % n - n // 2) / (n // 2) for i in range(n)]

    good = {"aa": arm(1.0, 0.05), "head": arm(1.02, 0.05), "plant": arm(1.12, 0.05)}
    ok, lines = G.judge({"w": good}, G.CEILING)
    assert ok, lines
    assert not G.judge({"w": {**good, "aa": arm(1.0, 0.6)}}, G.CEILING)[0]
    assert not G.judge({"w": {**good, "aa": arm(1.05, 0.05)}}, G.CEILING)[0]
    assert not G.judge({"w": {**good, "head": arm(1.10, 0.05)}}, G.CEILING)[0]
    assert not G.judge({"w": {**good, "plant": arm(1.02, 0.05)}}, G.CEILING)[0]
    assert G.judge({"w": {**good, "head": arm(1.10, 0.05)}}, G.CEILING, expect_red=True)[0]
    for bad in ([], [float("nan")] * 61, [1.0] * 3):
        with pytest.raises(SystemExit):
            G.judge({"w": {**good, "head": bad}}, G.CEILING)
    assert G.median_ci([float(x) for x in range(1, 22)]) == (11.0, 6.0, 16.0)
    assert {"mixed list[float] 200000 + Array[float64, 2] 1x1 sum", "Array[float64, 2] sum 2000x100",
            "list[float] sum 200000"} <= set(G.GATED), "the gate measures 1-D, 2-D and mixed shapes"


# ------------------------------------------------------------------------------------------- coverage
# every function of the shim that differs from origin/main's (rounds 1-8), by name (V8's function names: a method of the
# memory registry by its property name; `get buffer`: the realm's getter and the frozen-prototype fallback)
CHANGED8 = ["__pyF64ListIn", "__pyF64Live", "__pyF64ListSlow", "__pyGenuine", "note", "get buffer", "current", "bufsOf",
            "__pyMemBuffer", "__pyInstBufs", "__pyTrackMemory", "__pyViewBuffer",
            "__pyAliasOf", "__pyAliasDatum", "__pyIsArray", "__pyOwnValue", "__pyDeepAlias", "open", "__pyBufLength",
            "__pyAliasRefusal", "__pyWhole", "__pyLen", "__pyDetached", "arrayToWasm",
            "__pyRows2D", "__pyRowOther", "__pyRowNotTA", "__pyRagged", "__pyArrHead", "arrayWriteBack", "instantiate", "toI64", "writeListInPlace", "__pyI64ListIn",
            "__pyListBad", "__pyBoolListIn", "snapshotArgs", "__pyAKey", "__pyExactFail", "__pyLayBlock", "__pyListView",
            "__pyListCopy", "__pyElemAlias", "__pyWalk", "__pyListTurn", "__pyScanAll", "call", "arg", "exactOr", "marshal",
            "writeBack"]


def test_changed_functions_fully_covered(tmp_path):
    sys.path.insert(0, str(ROOT / "tests" / "differential" / "diffkit"))
    import coverage_gate as CG
    import test_e29d3_order as T3
    import test_e29d6_alias as T6
    import test_e29d8_boundary as T8
    from test_e29d_growth import BRANCH, KERNELS, _oracle_ns, judge, judge_branch, plan_rows, run_host
    from pythscribe.build import build_module
    node = gate_node()
    dirs = {}
    for name, src in (("k1", KERNELS), ("k3", T3.kernels_source()), ("k6", T6.kernels_source()), ("k8", T8.KERNELS)):
        dd = tmp_path / name
        dd.mkdir()
        (dd / "kernels.py").write_text(src, encoding="utf-8")
        build_module(dd / "kernels.py", force=True, quiet=True)
        dirs[name] = dd
    cov = tmp_path / "v8"
    cov.mkdir()
    env = os.environ | dict(NODE_V8_COVERAGE=str(cov))
    shim = SHIMS["ffi"]
    rows1 = plan_rows()
    got1, br1 = run_host(node, dirs["k1"], "shim", shim, rows1, "cov8", env=env, branch=list(BRANCH), with_branch=True)
    T3.run3(node, dirs["k3"], shim, T3.plan3(), "cov8", env=env)
    T6.run6(node, dirs["k6"], shim, T6.plan(), "cov8", env=env, edges=True)
    cases8 = T8.plan()
    got8 = T8.run8(node, dirs["k8"], shim, cases8, "cov8", env=env)
    # the browser condition, and a realm whose WebAssembly.Memory.prototype is frozen (the getter cannot be replaced:
    # the instance accessor fallback), and a second module of the realm (the shared registry reused)
    got8b = T8.run8(node, dirs["k8"], shim, cases8, "cov8b", env={**env, "E29D8_BROWSER": "1", "E29D8_FROZEN": "1"})
    got8c = T8.run8(node, dirs["k8"], shim, cases8, "cov8c", env={**env, "E29D8_SECOND": "1"})
    assert not judge(_oracle_ns(), rows1, got1, glue=False)["wrong"] and not judge_branch(br1)
    assert all(not g.get("harness") for g in got8 + got8b + got8c)
    # #709: two Array arguments of a kernel that writes one (T6's `m_` kernels write their last): distinct arguments,
    # a zero-length view, a 2-D pair, and a shared row (refused by its key, nothing written)
    share = _share_rows(node, dirs["k6"], shim, env)
    ns6 = T6._oracle_ns()
    for name, (fn, mk) in SHARE709.items():
        args = mk()
        if name == "shared-row":
            assert share[name] == {"key": "args-share-storage", "x1": [list(r) for r in args[1]]}, share[name]
        else:
            want = ns6[fn](*[_Arr2(a) if a and isinstance(a[0], list) else a for a in args])
            assert share[name]["value"] == want, (name, share[name], want)
    # #585: a module that carries its own exception class binds its class table at `instantiate`. A function that raises
    # or handles a class of its own module has no kernel, so the module's kernel raises a BUILTIN class: the table is
    # still in the module's section (its `exceptions` rows), and the builtin raise reaches the caller as its own class
    assert _custom_exc_row(node, tmp_path, shim, env) == {"value": 3, "name": "ValueError",
                                                            "message": "ValueError: below zero", "mro": None,
                                                            "table": ["Neg"]}
    rep = CG.analyze(cov, [{"script": "pythscribe/ffi/list_buffer.mjs", "function": f} for f in CHANGED8], ROOT)
    print(CG.render(rep, "E29D8-COVERAGE"))
    for x in rep:
        for u in x["uncovered"]:
            print("UNCOV", x["function"], u)
    assert [x["function"] for x in rep] == CHANGED8
    assert all(x["verdict"] == "GREEN" for x in rep), [(x["function"], x["verdict"], x["uncovered"][:3]) for x in rep]


CUSTOM_EXC_SRC = '''class Neg(IndexError):
    pass


def up(n: int) -> int:
    if n < 0:
        raise ValueError("below zero")
    return n + 1
'''
CUSTOM_EXC_JS = r'''import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const [, , modPath, namesJson, wasm] = process.argv;
const ns = await import(pathToFileURL(modPath).href);
const N = JSON.parse(namesJson);
const k = await ns[N.instantiate](await WebAssembly.compile(readFileSync(wasm)));
const run = (n) => ns[N.call](k, "up", ["int"], [n], { returnType: "int" });
const out = { value: Number(run(2).value) };
try { run(-1); } catch (e) { out.name = e.name; out.message = e.message; out.mro = e.pyMro === undefined ? null : e.pyMro; }
// the module's own exception rows, as `instantiate` read them from the section it validated
out.table = JSON.parse(new TextDecoder().decode(WebAssembly.Module.customSections(await WebAssembly.compile(readFileSync(wasm)), "pyths.abi")[0])).exceptions.map((r) => r.name);
console.log(JSON.stringify(out));
'''


def _custom_exc_row(node, d, shim, env):
    import json
    import subprocess
    from test_e29d_growth import export_names
    from pythscribe.build import find_pyths
    src, wasm = d / "custom_exc.ps", d / "custom_exc.wasm"
    src.write_text(CUSTOM_EXC_SRC, encoding="utf-8")
    p = subprocess.run([str(find_pyths()), "compile", str(src), "--target", "wasm", "-o", str(wasm)],
                       capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr[-3000:]
    js = d / "custom_exc.mjs"
    js.write_text(CUSTOM_EXC_JS, encoding="utf-8")
    p = subprocess.run([node, str(js), str(shim), json.dumps(export_names(shim)), str(wasm)], capture_output=True, text=True, timeout=600, env=env)
    assert p.returncode == 0, p.stderr[-3000:]
    return json.loads(p.stdout)


# #709's rows for the coverage gate: (kernel, args) with JS-side twins built by `SHARE709_JS`
def _rows(nr, nc, seed):
    return [[((k * 7 + seed + 101 * r) % 50) * 0.5 for k in range(nc)] for r in range(nr)]


class _Arr2:  # CPython's view of a 2-D Array, as the kernels index it (`x[i, j]`, `.shape`)
    def __init__(self, rows):
        self.rows, self.shape = rows, (len(rows), len(rows[0]))

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, ij):
        return self.rows[ij[0]][ij[1]]

    def __setitem__(self, ij, v):
        self.rows[ij[0]][ij[1]] = v


def _shared():
    m = _rows(4, 3, 8)
    return [m[1], m]


SHARE709 = {
    "distinct-AM": ("m_AM", lambda: [_rows(1, 5, 3)[0], _rows(4, 3, 8)]),
    "zero-length-AM": ("m_AM", lambda: [[], _rows(4, 3, 8)]),
    "distinct-MM": ("m_MM", lambda: [_rows(4, 3, 3), _rows(4, 3, 8)]),
    "shared-row": ("m_AM", _shared),
}
SHARE709_JS = r'''import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const [, , modPath, namesJson, art, outPath] = process.argv;
const ns = await import(pathToFileURL(modPath).href);
const N = JSON.parse(namesJson);
const T = { A: "Array[float64]", M: "Array[float64, 2]" };
const rows = (nr, nc, seed) => Array.from({ length: nr }, (_, r) => Float64Array.from({ length: nc }, (_, k) => ((k * 7 + seed + 101 * r) % 50) * 0.5));
const m8 = () => rows(4, 3, 8);
const shared = () => { const m = m8(); return [m[1], m]; };
const cases = { "distinct-AM": ["m_AM", () => [rows(1, 5, 3)[0], m8()]], "zero-length-AM": ["m_AM", () => [new Float64Array(0), m8()]],
  "distinct-MM": ["m_MM", () => [rows(4, 3, 3), m8()]], "shared-row": ["m_AM", shared] };
const out = {};
for (const [name, [fn, mk]] of Object.entries(cases)) {
  const k = await ns[N.instantiate](await WebAssembly.compile(readFileSync(`${art}/${fn}/${fn}.wasm`)));
  const a = mk();
  try { out[name] = { value: Number(ns[N.call](k, fn, [T[fn[2]], T[fn[3]]], a, { returnType: "int" }).value) }; }
  catch (e) { out[name] = { key: e.key, x1: a[1].map((r) => Array.from(r)) }; }
}
writeFileSync(outPath, JSON.stringify(out));
'''


def _share_rows(node, d, shim, env):
    import json
    import subprocess
    from test_e29d_growth import export_names
    js, outp = d / "share709.mjs", d / "share709.json"
    js.write_text(SHARE709_JS, encoding="utf-8")
    p = subprocess.run([node, str(js), str(shim), json.dumps(export_names(shim)), str(d / "__pythscribe__"), str(outp)],
                       capture_output=True, text=True, timeout=600, env=env)
    assert p.returncode == 0, p.stderr[-3000:]
    return json.loads(outp.read_text(encoding="utf-8"))
