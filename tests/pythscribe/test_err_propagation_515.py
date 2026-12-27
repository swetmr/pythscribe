"""#515 / #445 (PLAN_445 §2 root fix): a raising user callee STOPS its caller, on the SHIPPED path.

v0.2.9 (#515, a silent wrong value): outside any `try`, a call to a user function that set
`__err_code` returned its sentinel and the caller kept running: it stored into lists after the error
(`out[0] = 99` landed, CPython never performs it) and looped on the sentinel (`while pick(xs, i) != 5`
hung where CPython raises). The root fix emits, after every user call, `if __err_code: propagate`
(a `br` to the active handler inside a try, `sentinel; return` outside), and a raise site inside a
try branches to the handler dispatch at the site.

Every SPOT is compiled by the real `pyths` and run on three arms against a LIVE CPython (the same
source `exec`'d here): value / exception class, and every list argument after the call.
  * direct: `pyths compile --target wasm` + `pythscribe.runtime.ServerKernel.call` (wasmtime),
    the #515 issue's own harness;
  * pip:    the `@wasm` decorator. Its kernel source is PER FUNCTION (the decorated def alone), so
    a kernel that calls a module helper is not WASM-admitted on pip and runs as CPython (the
    fallback lane, recorded per SPOT). The outcome must still be CPython's. The pip server
    runtime for a multi-function kernel is `ServerKernel`, i.e. the direct arm;
  * glue:   `pyths compile --target js+wasm`, the emitted glue under node.

The order on every host is stop at the site -> write back -> raise (spec 23-09-26 R-A3-7 / #521,
requirements D9 NEW-F): a store made BEFORE the raising call stays visible (CPython mutates in place),
a store after it never happens. Paired RED controls (the `test-faults` `pyths`):
  * `no_post_call_check` (codegen fault): the check after the call removed -> the caller stores 99
    after the raise on direct and glue; the hang loops (fuel / timeout bound) instead of raising;
  * `glue_raise_before_write_back` / `raise_before_write_back` (settle-order faults): the partial
    mutation made before the raise is dropped -> RED vs CPython's `[7, 5, 7]`.

#515 r1 (codex B1/B2): the `ord-*` SPOTs pin the ASSIGNMENT evaluation order (`t[i] = v`: v, t, i,
store; `t[i] op= v`: t and i once, load, v, store; chained targets left to right, the value once;
`t[i]: T = v` is the store). Paired codegen faults `assign_target_before_rhs`, `aug_double_eval`,
`ann_subscript_drop` restore each pre-fix defect; every RED control pins the mutant's EXACT outcome.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import REPO, gate, gate_node, import_module_from
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from pythscribe.build import BuildError, find_pyths
from pythscribe.runtime import FuelExhausted, Sandbox, ServerKernel, wasmtime_available

RUNTIME_DIR = REPO / "runtime"

G = ("def pick(xs: list[int], i: int) -> int:\n    if i > 100:\n        raise ValueError\n    return xs[i]\n\n")
R515 = G + "def f(xs: list[int], out: list[int]) -> int:\n    v = pick(xs, 10)\n    out[0] = 99\n    return v\n"
R515P = G + "def f(xs: list[int], out: list[int]) -> int:\n    out[1] = 5\n    v = pick(xs, 10)\n    out[0] = 99\n    return v\n"
HANG = G + "def f(xs: list[int], out: list[int]) -> int:\n    i = 0\n    while pick(xs, i) != 5:\n        i = i + 1\n    out[0] = i\n    return i\n"
FOR = G + ("def f(xs: list[int], out: list[int]) -> int:\n    for k in range(3):\n        out[k] = pick(xs, k + 1)\n"
           "    return 0\n")
COND = G + ("def f(xs: list[int], out: list[int]) -> int:\n    if pick(xs, 10) > 0:\n        out[0] = 1\n    else:\n"
            "        out[0] = 2\n    return 0\n")
TAIL = G + "def f(xs: list[int], out: list[int]) -> int:\n    out[1] = 4\n    return pick(xs, 10)\n"
TRANS = G + ("def hop(xs: list[int], i: int) -> int:\n    v = pick(xs, i)\n    return v + 1\n\n"
             "def f(xs: list[int], out: list[int]) -> int:\n    v = hop(xs, 10)\n    out[0] = v\n    return v\n")
VALUEERR = G + "def f(xs: list[int], out: list[int]) -> int:\n    v = pick(xs, 200)\n    out[0] = v\n    return v\n"
# inside a try (admitted by the #445-interim guard: a single raising call, the handler overwrites)
TRYCALL = G + ("def f(xs: list[int], out: list[int]) -> int:\n    x = 0\n    try:\n        x = pick(xs, 10)\n"
               "    except IndexError:\n        x = -1\n    out[0] = x\n    return x\n")
# D5c option (ii): a #493a raising cell reached through a callee (C.18-1), now admitted
C18 = ("def inv(a: float) -> float:\n    return 1.0 / a\n\n"
       "def f(xs: list[float], a: float) -> None:\n    r = inv(a)\n    xs[0] = r + 1.0\n")

# #515 r1 (codex B1/B2): the ASSIGNMENT evaluation order, newly reachable once D5c option (ii)
# admits a raising helper in a non-tail position. CPython: `t[i] = v` evaluates v, then t, then i,
# then stores; `t[i] op= v` evaluates t and i ONCE, loads t[i], evaluates v, stores. `index`
# mutates its argument (an observable effect of evaluating the index).
INV = "def inv(a: float) -> float:\n    return 1.0 / a\n\n"
IDX = "def index(out: list[int]) -> int:\n    out[0] = out[0] + 1\n    return 0\n\n"
IDX99 = "def index(out: list[int]) -> int:\n    out[0] = 99\n    return 0\n\n"
FXA = "def f(xs: list[float], a: float) -> None:\n"
FXOA = "def f(xs: list[float], out: list[int], a: float) -> None:\n"
ORD_B1 = INV + FXA + "    xs[10] = inv(a)\n"  # the RHS raises before the target's IndexError
ORD_B1_IDX = INV + IDX99 + FXOA + "    xs[index(out)] = inv(a)\n"  # the index call never runs
ORD_B2 = INV + IDX + FXOA + "    xs[index(out)] += inv(a)\n"  # the index call runs ONCE
ORD_AUG_LOAD = INV + FXA + "    xs[5] += inv(a)\n"  # the load's IndexError precedes the RHS
ORD_CHAIN = IDX + "def f(xs: list[int], out: list[int]) -> None:\n    xs[0] = xs[1] = index(out)\n"
ORD_CHAIN_LR = INV + FXA + "    xs[0] = xs[5] = inv(a)\n"  # targets left to right: xs[0] stored first
ORD_ANN = INV + IDX + FXOA + "    xs[index(out)]: float = inv(a)\n"  # was silently DROPPED

L3 = [1, 2, 3]
FOA = ["list[float]", "list[int]", "float"]
# (id, source, param types of f, return type, args)
SPOTS = [
    ("515-issue", R515, ["list[int]", "list[int]"], "int", [L3, [7, 7, 7]]),
    ("515-partial", R515P, ["list[int]", "list[int]"], "int", [L3, [7, 7, 7]]),
    ("515-hang", HANG, ["list[int]", "list[int]"], "int", [L3, [7, 7, 7]]),
    ("515-hang-ok", HANG, ["list[int]", "list[int]"], "int", [[1, 5, 3], [7, 7, 7]]),
    ("515-for", FOR, ["list[int]", "list[int]"], "int", [L3, [7, 7, 7]]),
    ("515-cond", COND, ["list[int]", "list[int]"], "int", [L3, [7, 7, 7]]),
    ("515-tail", TAIL, ["list[int]", "list[int]"], "int", [L3, [7, 7, 7]]),
    ("515-transitive", TRANS, ["list[int]", "list[int]"], "int", [L3, [7, 7, 7]]),
    ("515-valueerror", VALUEERR, ["list[int]", "list[int]"], "int", [L3, [7, 7, 7]]),
    ("445-try-call", TRYCALL, ["list[int]", "list[int]"], "int", [L3, [7, 7, 7]]),
    ("d5c-c18", C18, ["list[float]", "float"], "None", [[7.5], 0.0]),
    ("d5c-c18-ok", C18, ["list[float]", "float"], "None", [[7.5], 4.0]),
    ("ord-b1", ORD_B1, ["list[float]", "float"], "None", [[7.5], 0.0]),
    ("ord-b1-oob", ORD_B1, ["list[float]", "float"], "None", [[7.5], 2.0]),
    ("ord-b1-index", ORD_B1_IDX, FOA, "None", [[7.5], [7], 0.0]),
    ("ord-b1-index-ok", ORD_B1_IDX, FOA, "None", [[7.5], [7], 2.0]),
    ("ord-b2", ORD_B2, FOA, "None", [[7.5], [0], 0.0]),
    ("ord-b2-ok", ORD_B2, FOA, "None", [[7.5], [0], 2.5]),  # #584 r1 S2: 2.5 keeps WASM (no reroute)
    ("ord-aug-load", ORD_AUG_LOAD, ["list[float]", "float"], "None", [[1.0], 0.0]),
    ("ord-chain", ORD_CHAIN, ["list[int]", "list[int]"], "None", [[5, 5], [0]]),
    ("ord-chain-lr", ORD_CHAIN_LR, ["list[float]", "float"], "None", [[7.5], 2.0]),
    ("ord-ann", ORD_ANN, FOA, "None", [[7.5], [0], 0.0]),
    ("ord-ann-ok", ORD_ANN, FOA, "None", [[7.5], [0], 2.5]),  # #584 r1 S2: 2.5 keeps WASM (no reroute)
]
BY_ID = {s[0]: s for s in SPOTS}


def _cpython(src: str, args: list):
    ns: dict = {}
    exec(compile(src, "<spot>", "exec"), ns)  # noqa: S102 - the oracle: the same source under CPython
    a = [list(x) if isinstance(x, list) else x for x in args]
    try:
        v = ns["f"](*a)
        return ("ok", v, [x for x in a if isinstance(x, list)])
    except Exception as e:  # noqa: BLE001
        return ("err", type(e).__name__, [x for x in a if isinstance(x, list)])


def _norm(o):
    kind, v, lists = o
    return (kind, None if (kind == "ok" and v is None) else v, [list(map(float, x)) if any(isinstance(y, float) for y in x) else list(x) for x in lists])


def _tf_pyths() -> Path:
    cand = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or str(
        REPO / "target" / "test-faults" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    gate(Path(cand).is_file(), f"the test-faults pyths is a REQUIRED oracle for the RED controls: {cand}")
    return Path(cand)


def _pyths() -> Path:
    try:
        return find_pyths()
    except BuildError as e:
        gate(False, str(e))
        raise


def _compile(pyths: Path, src: str, work: Path, stem: str, target: str, fault: str | None = None) -> Path:
    work.mkdir(parents=True, exist_ok=True)
    p = work / f"{stem}.ps"
    p.write_text(src, encoding="utf-8")
    out = work / (f"{stem}.wasm" if target == "wasm" else f"{stem}.js")
    cmd = [str(pyths)] + (["--test-fault", fault] if fault else []) + ["compile", str(p), "--target", target, "-o", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, f"{stem} ({target}, fault={fault}): {r.stderr[-800:]}"
    return out


# ------------------------------------------------------------------------------------------- arms
def run_direct(wasm: Path, ptypes, rtype, args, fault_env: str | None = None):
    k = ServerKernel.from_wasm(wasm, name=wasm.stem, sandbox=Sandbox(fuel=50_000_000))
    assert "f" in k.exports, f"`f` must be WASM-admitted: {k.exports}"
    a = [list(x) if isinstance(x, list) else x for x in args]
    rb = [i for i, t in enumerate(ptypes) if t.startswith("list")]
    old = os.environ.get("PYTHSCRIBE_TEST_FAULT")
    if fault_env:
        os.environ["PYTHSCRIBE_TEST_FAULT"] = fault_env
    try:
        r = k.call("f", ptypes, a, read_back=rb, return_type=rtype)
        res = ("ok", None if rtype == "None" else r.value)
    except FuelExhausted:
        res = ("err", "FuelExhausted")
    except Exception as e:  # noqa: BLE001
        res = ("err", type(e).__name__)
    finally:
        if fault_env:
            if old is None:
                os.environ.pop("PYTHSCRIBE_TEST_FAULT", None)
            else:
                os.environ["PYTHSCRIBE_TEST_FAULT"] = old
    return (*res, [x for x in a if isinstance(x, list)])


NODE_DRV = r"""
import { readFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
const spec = JSON.parse(await readFile(process.argv[2], "utf8"));
const mod = await import(pathToFileURL(spec.module).href);
const args = spec.args;
let out;
try { const v = mod.f(...args); out = { ok: true, v: v === undefined ? null : v, args }; }
catch (e) { out = { ok: false, name: e && e.name, args }; }
process.stdout.write(JSON.stringify(out));
"""


def run_glue(js: Path, args, timeout=60):
    d = js.parent
    nm = d / "node_modules" / "pyths-runtime"
    if not nm.exists():
        shutil.copytree(RUNTIME_DIR, nm)
    (d / "_drv.mjs").write_text(NODE_DRV, encoding="utf-8")
    (d / "_spec.json").write_text(json.dumps({"module": str(js), "args": args}), encoding="utf-8")
    try:
        p = subprocess.run([shutil.which("node"), "--no-warnings", str(d / "_drv.mjs"), str(d / "_spec.json")],
                           capture_output=True, text=True, cwd=str(d), timeout=timeout)
    except subprocess.TimeoutExpired:
        return ("err", "Timeout", [])
    assert p.returncode == 0, p.stderr[-800:]
    o = json.loads(p.stdout)
    lists = [x for x in o["args"] if isinstance(x, list)]
    return ("ok", o["v"], lists) if o["ok"] else ("err", o["name"], lists)


def run_pip(src: str, stem: str, args, work: Path, pyths: Path):
    from pythscribe import binding_of

    work.mkdir(parents=True, exist_ok=True)
    body = "from pythscribe import wasm\n" + src.replace("def f(", "@wasm\ndef f(")
    p = work / f"{stem}.py"
    p.write_text(body, encoding="utf-8")
    keys = ("PYTHSCRIBE_NO_JIT", "PYTHSCRIBE_CACHE", "PYTHSCRIBE_PYTHS")
    old = {k: os.environ.get(k) for k in keys}
    os.environ.pop("PYTHSCRIBE_NO_JIT", None)
    os.environ["PYTHSCRIBE_CACHE"] = str(new_jit_cache())
    os.environ["PYTHSCRIBE_PYTHS"] = str(pyths)
    try:
        m = import_module_from(p, f"ep515_{stem}")
        b = binding_of(m.f)
        b.ensure_compiled()
        # per-function kernel source: a call into a module helper is not admitted on pip
        assert b.mode != "server" and "pyths compile failed" in (b._jit_reason or ""), (b.mode, b._jit_reason)
        a = [list(x) if isinstance(x, list) else x for x in args]
        try:
            res = ("ok", m.f(*a))
        except Exception as e:  # noqa: BLE001
            res = ("err", type(e).__name__)
        return (*res, [x for x in a if isinstance(x, list)])
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# ------------------------------------------------------------------------------------------ tests
@pytest.fixture(scope="module")
def work(tmp_path_factory):
    gate(wasmtime_available(), "wasmtime-py is required for the direct / pip arms")
    return tmp_path_factory.mktemp("ep515")


@pytest.mark.parametrize("sid", [s[0] for s in SPOTS])
def test_spot_equals_cpython_on_direct_pip_glue(work, sid):
    _, src, ptypes, rtype, args = BY_ID[sid]
    pyths = _pyths()
    want = _norm(_cpython(src, args))
    stem = "k_" + sid.replace("-", "_")
    wasm = _compile(pyths, src, work / "direct", stem, "wasm")
    assert _norm(run_direct(wasm, ptypes, rtype, args)) == want, f"{sid}: direct vs CPython {want}"
    assert _norm(run_pip(src, stem, args, work / "pip", pyths)) == want, f"{sid}: pip vs CPython {want}"
    gate_node()
    js = _compile(pyths, src, work / f"glue_{stem}", stem, "js+wasm")
    assert _norm(run_glue(js, args)) == want, f"{sid}: glue vs CPython {want}"


def test_spots_pin_the_issue_outcomes():
    """The CPython outcomes the SPOTs are held to (so an oracle drift is visible here)."""
    assert _cpython(R515, [L3, [7, 7, 7]]) == ("err", "IndexError", [L3, [7, 7, 7]])
    assert _cpython(R515P, [L3, [7, 7, 7]]) == ("err", "IndexError", [L3, [7, 5, 7]])
    assert _cpython(HANG, [L3, [7, 7, 7]]) == ("err", "IndexError", [L3, [7, 7, 7]])
    assert _cpython(FOR, [L3, [7, 7, 7]]) == ("err", "IndexError", [L3, [2, 3, 7]])
    # #515 r1: the assignment-order witnesses (codex B1 / B2)
    assert _cpython(ORD_B1, [[7.5], 0.0]) == ("err", "ZeroDivisionError", [[7.5]])
    assert _cpython(ORD_B1_IDX, [[7.5], [7], 0.0]) == ("err", "ZeroDivisionError", [[7.5], [7]])
    assert _cpython(ORD_B2, [[7.5], [0], 0.0]) == ("err", "ZeroDivisionError", [[7.5], [1]])
    assert _cpython(ORD_B2, [[7.5], [0], 2.0]) == ("ok", None, [[8.0], [1]])
    assert _cpython(ORD_AUG_LOAD, [[1.0], 0.0]) == ("err", "IndexError", [[1.0]])
    assert _cpython(ORD_CHAIN, [[5, 5], [0]]) == ("ok", None, [[0, 0], [1]])
    assert _cpython(ORD_CHAIN_LR, [[7.5], 2.0]) == ("err", "IndexError", [[0.5]])
    assert _cpython(ORD_ANN, [[7.5], [0], 2.0]) == ("ok", None, [[0.5], [1]])


# ------------------------------------------------------------------------------ paired RED controls
# the EXACT v0.2.9 outcome without the post-call check (#515 r1: pinned, not "any divergence"):
# the callee returns the sentinel 0 and the caller's continuation stores after the raise
NC_RED = {
    "515-issue": ("err", "IndexError", [L3, [99, 7, 7]]),
    "515-partial": ("err", "IndexError", [L3, [99, 5, 7]]),
    "515-for": ("err", "IndexError", [L3, [2, 3, 0]]),
    "515-transitive": ("err", "IndexError", [L3, [1, 7, 7]]),
}


@pytest.mark.parametrize("sid", sorted(NC_RED))
def test_red_no_post_call_check_stores_after_the_raise(work, sid):
    _, src, ptypes, rtype, args = BY_ID[sid]
    tf = _tf_pyths()
    want = _norm(_cpython(src, args))
    red_want = _norm(NC_RED[sid])
    assert red_want != want
    stem = "nc_" + sid.replace("-", "_")
    wasm = _compile(tf, src, work / "nc_direct", stem, "wasm", fault="no_post_call_check")
    assert _norm(run_direct(wasm, ptypes, rtype, args)) == red_want, f"{sid}: direct mutant must be RED"
    gate_node()
    js = _compile(tf, src, work / f"nc_glue_{stem}", stem, "js+wasm", fault="no_post_call_check")
    assert _norm(run_glue(js, args)) == red_want, f"{sid}: glue mutant must be RED"


def test_red_no_post_call_check_hangs_bounded(work):
    _, src, ptypes, rtype, args = BY_ID["515-hang"]
    tf = _tf_pyths()
    wasm = _compile(tf, src, work / "nc_direct", "nc_hang", "wasm", fault="no_post_call_check")
    assert run_direct(wasm, ptypes, rtype, args)[:2] == ("err", "FuelExhausted"), "the mutant spins on the sentinel"
    gate_node()
    js = _compile(tf, src, work / "nc_glue_hang", "nc_hang", "js+wasm", fault="no_post_call_check")
    assert run_glue(js, args, timeout=20)[:2] == ("err", "Timeout"), "the glue mutant spins on the sentinel"


def test_red_raise_before_write_back_drops_the_partial_mutation(work):
    """The settle order: CPython keeps `out[1] = 5` (made before the raise). Raising before the
    write-back (the settle-order faults) drops it -> RED on direct (the pip runtime's
    `raise_before_write_back`) and glue."""
    _, src, ptypes, rtype, args = BY_ID["515-partial"]
    want = _norm(_cpython(src, args))
    assert want[2][1] == [7, 5, 7]
    pyths = _pyths()
    wasm = _compile(pyths, src, work / "ord_direct", "ord", "wasm")
    red = _norm(run_direct(wasm, ptypes, rtype, args, fault_env="raise_before_write_back"))
    assert red != want and red[2][1] == [7, 7, 7], f"direct settle-order mutant must be RED: {red}"
    gate_node()
    js = _compile(_tf_pyths(), src, work / "ord_glue", "ord", "js+wasm", fault="glue_raise_before_write_back")
    red = _norm(run_glue(js, args))
    assert red != want and red[2][1] == [7, 7, 7], f"glue settle-order mutant must be RED: {red}"


# ------------------------------------------------------- #515 r1: assignment-order RED controls
# Each codegen fault restores ONE pre-fix defect; the mutant's outcome is pinned EXACTLY (the
# pre-fix wrong answer), not merely "differs from CPython", so a control that fails for an
# unrelated reason cannot pass. (sid, fault, the mutant's exact outcome on direct, GLUE)
#
# #584: GLUE says which lowering the glue arm runs for these args. A float arg that crosses JSON
# as an int (`0.0`, `2.0`) faults the repr gate and REROUTES to the JS twin, so a WASM-emitter
# fault is not observable on that arm -- the old pins there were the JS twin's own (pre-#584)
# target-first order, or did not hold at all. Per row:
#   "wasm"             -- no reroute: the glue mutant under `fault` equals the pinned outcome;
#   ("twin", js_fault, js_red) -- reroute: under `fault` the glue is GREEN (CPython: the twin ran),
#                         and the JS twin's paired fault `js_fault` gives `js_red` exactly;
#   "twin"             -- reroute, and the twin has no lowering of this defect: GREEN under `fault`.
ORDER_RED = [
    # the target is checked before the RHS: IndexError instead of the RHS's ZeroDivisionError
    # (the twin's `pySetItem(xs, 10, inv(a))` evaluates the raising argument before its bounds
    # check, so no JS mutant of this row exists: the twin's order is pinned by ord-b1-index)
    ("ord-b1", "assign_target_before_rhs", ("err", "IndexError", [[7.5]]), "twin"),
    # the index call runs before the raising RHS: CPython never performs `out[0] = 99`
    ("ord-b1-index", "assign_target_before_rhs", ("err", "ZeroDivisionError", [[7.5], [99]]),
     ("twin", "js_assign_target_before_rhs", ("err", "ZeroDivisionError", [[7.5], [99]]))),
    # the RHS is re-evaluated per chained target: `index` runs twice
    ("ord-chain", "assign_target_before_rhs", ("ok", None, [[0, 0], [2]]), "wasm"),
    # `t[i] = t[i] op v`: the index call runs twice (with the RHS raising, the new RHS-first
    # store order alone already stops before the second evaluation, so the non-raising twin
    # is the witness of this fault). #584 r1 S2: a = 2.5 is not integer-valued, so the repr
    # gate does not reroute and the WASM mutant stays observable on the glue arm too.
    ("ord-b2-ok", "aug_double_eval", ("ok", None, [[7.9], [2]]), "wasm"),
    # `t[i]: T = v` silently dropped: no store, no call
    ("ord-ann-ok", "ann_subscript_drop", ("ok", None, [[7.5], [0]]), "wasm"),
]


@pytest.mark.parametrize("sid,fault,red_want,glue", ORDER_RED, ids=[f"{r[0]}-{r[1]}" for r in ORDER_RED])
def test_red_assignment_order_faults(work, sid, fault, red_want, glue):
    _, src, ptypes, rtype, args = BY_ID[sid]
    want = _norm(_cpython(src, args))
    red_want = _norm(red_want)
    assert red_want != want, f"{sid}: the pinned mutant outcome must differ from CPython's {want}"
    tf = _tf_pyths()
    stem = "ord_" + sid.replace("-", "_") + "_" + fault
    wasm = _compile(tf, src, work / "ord_red_direct", stem, "wasm", fault=fault)
    assert _norm(run_direct(wasm, ptypes, rtype, args)) == red_want, f"{sid}: direct mutant `{fault}`"
    # the same test-faults binary WITHOUT the fault is GREEN (the fault, not the binary, is RED)
    wasm_ok = _compile(tf, src, work / "ord_green_direct", stem, "wasm")
    assert _norm(run_direct(wasm_ok, ptypes, rtype, args)) == want, f"{sid}: test-faults binary, no fault"
    gate_node()
    js = _compile(tf, src, work / f"ord_red_glue_{stem}", stem, "js+wasm", fault=fault)
    if glue == "wasm":
        assert _norm(run_glue(js, args)) == red_want, f"{sid}: glue mutant `{fault}`"
        return
    # #584: these args reroute to the JS twin, which the WASM fault does not touch
    assert _norm(run_glue(js, args)) == want, f"{sid}: glue reroutes to the (correct) JS twin under `{fault}`"
    if isinstance(glue, tuple):
        _, js_fault, js_red = glue
        js_red = _norm(js_red)
        assert js_red != want, f"{sid}: the pinned twin mutant outcome must differ from CPython's {want}"
        jsm = _compile(tf, src, work / f"ord_red_twin_{stem}", stem, "js+wasm", fault=js_fault)
        assert _norm(run_glue(jsm, args)) == js_red, f"{sid}: JS-twin mutant `{js_fault}`"


# ------------------------------------------------------------------ #515 r3: no placeholder values
# Constructs whose emitter arm had no lowering and pushed a stand-in constant (or skipped the loop):
# before r3 each `f` was WASM-admitted and returned the placeholder (the pre-fix wasmi outcome is in
# the comment; the in-crate twin is `spot_515_r3_*` in err_propagation_controls.rs). On the SHIPPED
# path `f` must be REFUSED (absent from the module's exports, its `anchor` sibling still admitted)
# and the pip `@wasm` call must equal CPython. The paired RED controls are the in-crate layer
# controls (each goes RED with its fix reverted).
ANCHOR = "def anchor(n: int) -> int:\n    return n + 1\n\n"
STANDIN = [
    ("rng-len-name", "def f(n: int) -> int:\n    x = range(n)\n    return len(x)\n", [4]),  # was 0
    ("rng-iter-name", "def f(n: int) -> int:\n    y = range(n)\n    k = 0\n    for i in y:\n        k = k + i\n    return k\n", [4]),  # was 0
    ("rng-len-call", "def f(n: int) -> int:\n    return len(range(n))\n", [4]),  # was 0
    ("rng-ifexp", "def f(n: int) -> int:\n    return 3 if range(n) else 4\n", [2]),  # was 4
    ("rng-if", "def f(n: int) -> int:\n    if range(n):\n        return 1\n    return 0\n", [3]),  # was 0
    ("rng-operand", "def f(n: int) -> int:\n    k = 0\n    k = k + range(3)\n    return k\n", [3]),  # was 0
    ("rng-arg", "def g(x: int) -> int:\n    return x + 1\n\ndef f(n: int) -> int:\n    return g(range(n))\n", [3]),  # was 1
    ("len-int", "def f(n: int) -> int:\n    return len(n)\n", [4]),  # was 0
    ("len-float", "def f(x: float) -> int:\n    return len(x)\n", [2.5]),  # was 0
    ("len-expr", "def f(n: int) -> int:\n    return len(n + 1)\n", [4]),  # was 0
    ("len-bool", "def f(n: int) -> int:\n    return len(n > 1)\n", [4]),  # was 0
    ("for-int", "def f(n: int) -> int:\n    k = 0\n    for i in n:\n        k = k + 1\n    return k\n", [4]),  # was 0
    ("for-abs", "def f(n: int) -> int:\n    k = 0\n    for i in abs(n):\n        k = k + 1\n    return k\n", [4]),  # was 4
    # the audit's adjacent arm: a scalar-only operation on a container's heap pointer
    ("ptr-neg", "def f(xs: list[int]) -> int:\n    k = -xs\n    return 1\n", [[1, 2]]),  # was 1
    ("ptr-lt", "def f(xs: list[int]) -> int:\n    return 1 if xs < 3 else 0\n", [[1, 2]]),  # pointer compare
]


@pytest.mark.parametrize("sid", [s[0] for s in STANDIN])
def test_r3_standin_refused_on_the_shipped_path(work, sid):
    _, body, args = next(s for s in STANDIN if s[0] == sid)
    pyths = _pyths()
    src = ANCHOR + body
    want = _cpython(src, args)[:2]
    wasm = _compile(pyths, src, work / "r3_direct", "r3_" + sid.replace("-", "_"), "wasm")
    k = ServerKernel.from_wasm(wasm, name=wasm.stem, sandbox=Sandbox(fuel=50_000_000))
    assert "anchor" in k.exports and "f" not in k.exports, f"{sid}: `f` must be refused: {k.exports}"
    # pip `@wasm`: the per-function kernel is refused, so the call runs on CPython
    from pythscribe import binding_of

    p = work / "r3_pip" / f"r3_{sid.replace('-', '_')}.py"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("from pythscribe import wasm\n" + src.replace("def f(", "@wasm\ndef f("), encoding="utf-8")
    keys = ("PYTHSCRIBE_NO_JIT", "PYTHSCRIBE_CACHE", "PYTHSCRIBE_PYTHS")
    old = {kk: os.environ.get(kk) for kk in keys}
    os.environ.pop("PYTHSCRIBE_NO_JIT", None)
    os.environ["PYTHSCRIBE_CACHE"] = str(new_jit_cache())
    os.environ["PYTHSCRIBE_PYTHS"] = str(pyths)
    try:
        m = import_module_from(p, f"ep515r3_{sid.replace('-', '_')}")
        b = binding_of(m.f)
        b.ensure_compiled()
        assert b.mode != "server", f"{sid}: pip must not run `f` as a WASM kernel ({b.mode})"
        try:
            got = ("ok", m.f(*[list(a) if isinstance(a, list) else a for a in args]))
        except Exception as e:  # noqa: BLE001
            got = ("err", type(e).__name__)
    finally:
        for kk, v in old.items():
            if v is None:
                os.environ.pop(kk, None)
            else:
                os.environ[kk] = v
    assert got == want, f"{sid}: pip vs CPython {want}"
