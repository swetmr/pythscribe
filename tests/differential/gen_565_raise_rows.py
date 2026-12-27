#!/usr/bin/env python3
"""#565 rows: every compiler-GENERATED raise site kind x every lane that turns `__err_code` into an exception x the
observables (exception type, `str(e)`, `e.args`), against CPython 3.14.7, plus the user-`raise` twins of each class
code (no message / a user message) and the handler twins (an `except K` catches K's generated codes, and only those).

Lanes (each runs the SHIPPED artifact of one `pyths` binary):
  server  `pyths compile --target wasm` + `pythscribe.runtime.ServerKernel.call` (wasmtime): the pip `@wasm` server
          path; `wasm_err_code` proves the compiled kernel raised (never a CPython fallback);
  glue    `pyths compile --target js+wasm` + the emitted npm glue under node (`__check_err`); the row requires the
          glue to have called the WASM export (a `__wasm` call, not a JS twin);
  shim    the same `.wasm` through `pythscribe/ffi/list_buffer.mjs` (`instantiate` + `call`, the browser/callback
          shim; the streamlit and Gradio-frontend copies are byte-identical, `scripts/sync_settle_call.py --check`);
  chunk   the same `.wasm` through the BUILT Gradio chunk `templates/component/list_buffer-*.js` (its `call`/`instantiate`
          exports), when node can import it standalone.
A JS lane has no `args` tuple: its observables are the class (`e.name`) and `str(e)` (the message after `Name: `).

Usage: python tests/differential/gen_565_raise_rows.py --repo <tree> --pyths <binary> --out <records.jsonl>
Every row is written as one JSON record (case, lane, observable, CPython, ours, verdict); the evidence numbers are
derived from the records by `plans/n565/derive_evidence.py`.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

# ---------------------------------------------------------------------------------------------------------------
# The cases. `site` is the generated-raise table id the row exercises (or `user:<Class>` / `catch:<...>`).
# `expect_known` marks a VALUE-DEPENDENT entry (template null): the class must match, the message is a recorded
# divergence (backlog), never counted as a pass.
# ---------------------------------------------------------------------------------------------------------------
# Every case module also carries `g` (an `assert`), so the module has its error channel (`needs_errors`): without one
# an out-of-bounds read TRAPS (`unreachable`, a loud WasmTrap / a JS-twin re-run), which is not a generated raise.
_CHANNEL = "\n\ndef g(a: int) -> int:\n    assert a > 0\n    return a\n"


def _c(cid, site, src, ptypes, rtype, args, known=False):
    return {"id": cid, "site": site, "src": src + _CHANNEL, "ptypes": ptypes, "rtype": rtype, "args": args,
            "known": known}


II, FF = ["int", "int"], ["float", "float"]
CASES = [
    # --- int // % by zero (Objects/longobject.c l_divmod / l_mod)
    _c("int_floordiv_zero", "int_divmod_zero", "def f(a: int, b: int) -> int:\n    return a // b\n", II, "int", [7, 0]),
    _c("int_mod_zero", "int_divmod_zero", "def f(a: int, b: int) -> int:\n    return a % b\n", II, "int", [7, 0]),
    _c("int_floordiv_zero_neg", "int_divmod_zero", "def f(a: int, b: int) -> int:\n    return a // b\n", II, "int", [-7, 0]),
    _c("int_floordiv_zero_aug", "int_divmod_zero", "def f(a: int, b: int) -> int:\n    a //= b\n    return a\n", II, "int", [7, 0]),
    # --- Int/Int `/` by zero (long_true_divide)
    _c("int_truediv_zero", "int_true_div_zero", "def f(a: int, b: int) -> float:\n    return a / b\n", II, "float", [1, 0]),
    # --- float `/` `//` `%` by zero (float_div / float_rem / _float_div_mod), incl. -0.0 and a mixed operand
    _c("float_truediv_zero", "float_div_zero", "def f(a: float, b: float) -> float:\n    return a / (b - b)\n", FF, "float", [1.5, 0.5]),
    _c("float_truediv_negzero", "float_div_zero", "def f(a: float, b: float) -> float:\n    return a / (-(b - b))\n", FF, "float", [1.5, 0.5]),
    _c("float_truediv_nan_zero", "float_div_zero", "def f(a: float, b: float) -> float:\n    return a / (b - b)\n", FF, "float", [math.nan, 0.5]),
    _c("float_floordiv_zero", "float_div_zero", "def f(a: float, b: float) -> float:\n    return a // (b - b)\n", FF, "float", [1.5, 0.5]),
    _c("float_mod_zero", "float_div_zero", "def f(a: float, b: float) -> float:\n    return a % (b - b)\n", FF, "float", [1.5, 0.5]),
    _c("mixed_truediv_zero", "float_div_zero", "def f(a: float, b: int) -> float:\n    return a / b\n", ["float", "int"], "float", [1.5, 0]),
    # --- list index (list_item / list_ass_item)
    _c("list_load_oob", "list_index", "def f(xs: list[int], i: int) -> int:\n    return xs[i]\n", ["list[int]", "int"], "int", [[1, 2, 3], 3]),
    _c("list_load_oob_neg", "list_index", "def f(xs: list[int], i: int) -> int:\n    return xs[i]\n", ["list[int]", "int"], "int", [[1, 2, 3], -4]),
    _c("list_load_empty", "list_index", "def f(xs: list[float], i: int) -> float:\n    return xs[i]\n", ["list[float]", "int"], "float", [[], 0]),
    _c("list_load_big", "list_index", "def f(xs: list[int], i: int) -> int:\n    return xs[i]\n", ["list[int]", "int"], "int", [[1], 2**32]),
    _c("list_store_oob", "list_assign_index", "def f(xs: list[int], i: int) -> int:\n    xs[i] = 5\n    return 0\n", ["list[int]", "int"], "int", [[1, 2], 2]),
    _c("list_store_oob_neg", "list_assign_index", "def f(xs: list[float], i: int) -> int:\n    xs[i] = 5.0\n    return 0\n", ["list[float]", "int"], "int", [[1.5], -2]),
    # --- float -> int (PyLong_FromDouble) through int(), math.floor, math.ceil
    _c("int_of_nan", "float_nan_to_int", "def f(x: float) -> int:\n    return int(x)\n", ["float"], "int", [math.nan]),
    _c("floor_of_nan", "float_nan_to_int", "import math\n\ndef f(x: float) -> int:\n    return math.floor(x)\n", ["float"], "int", [math.nan]),
    _c("ceil_of_negnan", "float_nan_to_int", "import math\n\ndef f(x: float) -> int:\n    return math.ceil(x)\n", ["float"], "int", [-math.nan]),
    _c("int_of_inf", "float_inf_to_int", "def f(x: float) -> int:\n    return int(x)\n", ["float"], "int", [math.inf]),
    _c("int_of_neginf", "float_inf_to_int", "def f(x: float) -> int:\n    return int(x)\n", ["float"], "int", [-math.inf]),
    _c("floor_of_inf", "float_inf_to_int", "import math\n\ndef f(x: float) -> int:\n    return math.floor(x)\n", ["float"], "int", [math.inf]),
    # --- shifts (long_lshift / long_rshift)
    _c("lshift_neg", "negative_shift", "def f(a: int, b: int) -> int:\n    return a << b\n", II, "int", [1, -1]),
    _c("rshift_neg", "negative_shift", "def f(a: int, b: int) -> int:\n    return a >> b\n", II, "int", [1, -1]),
    _c("rshift_neg_zero_base", "negative_shift", "def f(a: int, b: int) -> int:\n    return a >> b\n", II, "int", [0, -5]),
    # --- pow (float_pow; math_pow_impl; complex_pow)
    _c("int_pow_zero_neg", "zero_neg_pow", "def f(a: int, b: int) -> int:\n    return a ** b\n", II, "int", [0, -1]),
    _c("float_pow_zero_neg", "zero_neg_pow", "def f(a: float, b: float) -> float:\n    return (a - a) ** (b - b - 1.0)\n", FF, "float", [0.5, 0.5]),
    _c("float_pow_negzero_neg", "zero_neg_pow", "def f(a: float, b: float) -> float:\n    return (-(a - a)) ** (b - b - 3.0)\n", FF, "float", [0.5, 0.5]),
    _c("builtin_pow_zero_neg", "zero_neg_pow", "def f(a: float, b: float) -> float:\n    return pow(a - a, b - b - 2.0)\n", FF, "float", [0.5, 0.5]),
    _c("math_pow_zero_neg", "math_domain", "import math\n\ndef f(a: float, b: float) -> float:\n    return math.pow(a - a, b - b - 1.0)\n", FF, "float", [0.5, 0.5]),
    _c("math_pow_neg_frac", "math_domain", "import math\n\ndef f(a: float, b: float) -> float:\n    return math.pow(a - 8.5, b)\n", FF, "float", [0.5, 0.5]),
    _c("math_pow_overflow", "math_range", "import math\n\ndef f(a: float, b: float) -> float:\n    return math.pow(a + 9.5, b + 399.5)\n", FF, "float", [0.5, 0.5]),
    _c("math_exp_overflow", "math_range", "import math\n\ndef f(x: float) -> float:\n    return math.exp(x)\n", ["float"], "float", [1000.5]),
    _c("float_pow_overflow", "float_pow_overflow", "def f(a: float, b: float) -> float:\n    return (a + 9.5) ** (b + 399.5)\n", FF, "float", [0.5, 0.5]),
    _c("float_pow_overflow_neg", "float_pow_overflow", "def f(a: float, b: float) -> float:\n    return (a - 2.5) ** (b + 10000.5)\n", FF, "float", [0.5, 0.5]),
    _c("complex_pow_overflow", "complex_pow_overflow", "def f(a: float, b: float) -> float:\n    return (a - 10.5) ** b\n", FF, "float", [0.5, 400.5]),
    # --- range step (validate_step)
    _c("range_step_zero", "range_step_zero",
       "def f(n: int, s: int) -> int:\n    t = 0\n    for i in range(0, n, s):\n        t += i\n    return t\n", II, "int", [5, 0]),
    # --- str kernels (unicodeobject.c / sliceobject.c / bltinmodule.c)
    _c("str_index_oob", "str_index", "@wasm\ndef f(s: str, i: int) -> str:\n    return s[i]\n", ["str", "int"], "str", ["ab", 5]),
    _c("str_index_oob_neg", "str_index", "@wasm\ndef f(s: str, i: int) -> str:\n    return s[i]\n", ["str", "int"], "str", ["", -1]),
    _c("str_index_notfound", "substring_not_found", "@wasm\ndef f(s: str, t: str) -> int:\n    return s.index(t)\n", ["str", "str"], "int", ["abc", "z"]),
    _c("str_split_empty", "empty_separator", "@wasm\ndef f(s: str, t: str) -> int:\n    return len(s.split(t))\n", ["str", "str"], "int", ["abc", ""]),
    _c("str_slice_step_zero", "slice_step_zero", "@wasm\ndef f(s: str, k: int) -> str:\n    return s[::k]\n", ["str", "int"], "str", ["abc", 0]),
    _c("str_center_fill", "fill_char", "@wasm\ndef f(s: str, c: str) -> str:\n    return s.center(5, c)\n", ["str", "str"], "str", ["a", "xy"]),
    # --- VALUE-DEPENDENT entries (template null): the class is CPython's, the message is a recorded divergence
    _c("math_sqrt_neg", "math_value_domain", "import math\n\ndef f(x: float) -> float:\n    return math.sqrt(x)\n", ["float"], "float", [-1.5], True),
    _c("math_log_zero", "math_value_domain", "import math\n\ndef f(x: float) -> float:\n    return math.log(x - x)\n", ["float"], "float", [0.5], True),
    _c("str_ord_len", "ord_length", "@wasm\ndef f(s: str) -> int:\n    return ord(s)\n", ["str"], "int", ["ab"], False),
]
# user-raise twins: for every class a generated entry raises, `raise K` (CPython: no args) and `raise K("user")`
TWIN_CLASSES = ["ZeroDivisionError", "IndexError", "ValueError", "OverflowError", "TypeError"]
for k in TWIN_CLASSES:
    CASES.append(_c(f"user_{k}_bare", f"user:{k}", f"def f(a: int) -> int:\n    if a < 0:\n        raise {k}\n    return a\n",
                    ["int"], "int", [-1]))
    CASES.append(_c(f"user_{k}_msg", f"user:{k}",
                    f"def f(a: int) -> int:\n    if a < 0:\n        raise {k}(\"user text\")\n    return a\n", ["int"], "int", [-1]))
    CASES.append(_c(f"user_{k}_empty_msg", f"user:{k}",
                    f"def f(a: int) -> int:\n    if a < 0:\n        raise {k}(\"\")\n    return a\n", ["int"], "int", [-1]))
# a user exception CLASS (code >= 100): the server, glue, shim and chunk lanes decode it from the module's own
# `pyths.abi` `exceptions` rows (#585). The engine (`worker`) refuses a kernel that raises a module class, loudly
# (`WasmEngineRefusal`: "custom exception ... is not ..."), on main and head alike: a recorded lane residual, not a decode
CASES.append(_c("user_custom_class", "user:custom",
                "class Boom(ValueError):\n    pass\n\n\ndef f(a: int) -> int:\n    if a < 0:\n        raise Boom\n    return a\n",
                ["int"], "int", [-1], known=("worker",)))
# the same module carries a custom class AND a generated raise: the glue's custom-rows `__check_err` variant and the
# shim's row lookup must still decode the generated code from the table (#565 x #585)
CASES.append(_c("custom_module_generated_raise", "int_divmod_zero",
                "class Boom(ValueError):\n    pass\n\n\ndef f(a: int, b: int) -> int:\n    if a < 0:\n        raise Boom\n"
                "    return a // b\n", ["int", "int"], "int", [7, 0], known=("worker",)))
# handler twins: `except K` catches K's generated codes; `except` of another class does not
CASES += [
    _c("catch_index", "catch:list_index",
       "def f(xs: list[int], i: int) -> int:\n    try:\n        r = xs[i]\n    except IndexError:\n        r = -7\n    return r\n", ["list[int]", "int"], "int", [[1], 4]),
    _c("catch_index_float_ret", "catch:list_index",
       "def f(xs: list[float], i: int) -> float:\n    try:\n        r = xs[i]\n    except IndexError:\n        r = -7.5\n    return r\n", ["list[float]", "int"], "float", [[1.5], 4]),
    _c("catch_value_shift", "catch:negative_shift",
       "def f(a: int, b: int) -> int:\n    try:\n        r = a << b\n    except ValueError:\n        r = -7\n    return r\n", II, "int", [1, -1]),
    _c("catch_tuple_index", "catch:list_index",
       "def f(xs: list[int], i: int) -> int:\n    try:\n        r = xs[i]\n    except (KeyError, IndexError):\n        r = -7\n    return r\n", ["list[int]", "int"], "int", [[1], 4]),
    _c("catch_exception_index", "catch:list_assign_index",
       "def f(xs: list[int], i: int) -> int:\n    try:\n        xs[i] = 1\n        r = 0\n    except Exception:\n        r = -7\n    return r\n", ["list[int]", "int"], "int", [[1], 4]),
    _c("nocatch_value_index", "catch:list_index",
       "def f(xs: list[int], i: int) -> int:\n    try:\n        r = xs[i]\n    except ValueError:\n        r = -7\n    return r\n", ["list[int]", "int"], "int", [[1], 4]),
    _c("nocatch_index_shift", "catch:negative_shift",
       "def f(a: int, b: int) -> int:\n    try:\n        r = a >> b\n    except IndexError:\n        r = -7\n    return r\n", II, "int", [1, -1]),
    _c("catch_then_user_raise", "catch:list_index",
       "def f(xs: list[int], i: int) -> int:\n    try:\n        r = xs[i]\n    except IndexError:\n        raise IndexError\n    return r\n", ["list[int]", "int"], "int", [[1], 4]),
    _c("catch_then_user_raise_msg", "catch:list_index",
       "def f(xs: list[int], i: int) -> int:\n    try:\n        r = xs[i]\n    except IndexError:\n        raise ValueError(\"user text\")\n    return r\n", ["list[int]", "int"], "int", [[1], 4]),
]

OBSERVABLES = ("type", "str", "args")
# the status code a kernel raise sets (the head table: `verification/message-table.json`, read from THIS checkout so a
# run against an older tree judges it by the same table): a generated site sets its entry's code, a user `raise X` the
# class code. Judged on the lanes that expose it (server `wasm_err_code`, the shims' `e.code`).
_TABLE = json.loads((Path(__file__).resolve().parents[2] / "verification" / "message-table.json").read_text(encoding="utf-8"))
GEN_CODE = {r["id"]: r["code"] for r in _TABLE["generated_raises"]}
CLASS_CODE = {"ValueError": 1, "TypeError": 2, "IndexError": 3, "KeyError": 4, "ZeroDivisionError": 5,
              "AssertionError": 6, "RuntimeError": 7, "Exception": 8, "OverflowError": 9, "AttributeError": 10}


def want_code(case, cp):
    site = case["site"]
    if site in GEN_CODE:
        return GEN_CODE[site]
    if site == "user:custom":
        return 100  # the first registered user class (emit.rs Step 5)
    if site.startswith("user:"):
        return CLASS_CODE[site.split(":", 1)[1]]
    if site.startswith("catch:") and not cp["ok"]:  # an escaping raise: the handler's twin, by what escaped
        return CLASS_CODE[cp["type"]] if case["id"].startswith("catch_then_user_raise") else GEN_CODE[site.split(":", 1)[1]]
    return None


def _jsonable(v):
    if isinstance(v, float):
        if math.isnan(v):
            return {"f": "nan", "neg": math.copysign(1.0, v) < 0}
        if math.isinf(v):
            return {"f": "inf" if v > 0 else "-inf"}
        return {"f": repr(v)}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v


def cpython(case):
    ns: dict = {}
    ns["wasm"] = lambda fn: fn  # the explicit `@wasm` request (a `.ps` source) is the identity under CPython
    exec(compile(case["src"], f"<{case['id']}>", "exec"), ns)
    args = [list(a) if isinstance(a, list) else a for a in case["args"]]
    try:
        v = ns["f"](*args)
        return {"ok": True, "value": _jsonable(v)}
    except BaseException as e:  # noqa: BLE001 -- the oracle's exception IS the observation
        return {"ok": False, "type": type(e).__name__, "str": str(e), "args": repr(e.args)}


def compile_case(pyths, case, work: Path):
    src = work / (f"{case['id']}.ps" if "@wasm" in case["src"] else f"{case['id']}.py")
    src.write_text(case["src"], encoding="utf-8")
    wasm = work / f"{case['id']}.wasm"
    js = work / f"{case['id']}.js"
    r1 = subprocess.run([pyths, "compile", str(src), "--target", "wasm", "-o", str(wasm)], capture_output=True, text=True)
    r2 = subprocess.run([pyths, "compile", str(src), "--target", "js+wasm", "-o", str(js)], capture_output=True, text=True)
    return (wasm if r1.returncode == 0 and wasm.is_file() else None,
            js if r2.returncode == 0 and js.is_file() else None, (r1.stderr + r2.stderr)[-400:])


def run_server(wasm, case):
    from pythscribe.runtime import Sandbox, ServerKernel
    k = ServerKernel.from_wasm(wasm, name=case["id"], sandbox=Sandbox(fuel=50_000_000))
    if "f" not in k.exports:
        return {"lane_error": "f not exported (not admitted)"}
    args = [list(a) if isinstance(a, list) else a for a in case["args"]]
    rb = [i for i, t in enumerate(case["ptypes"]) if t.startswith("list")]
    try:
        r = k.call("f", case["ptypes"], args, read_back=rb, return_type=case["rtype"])
        return {"ok": True, "value": _jsonable(r.value)}
    except BaseException as e:  # noqa: BLE001
        code = getattr(e, "wasm_err_code", None)
        if code is None:
            return {"lane_error": f"not a kernel raise: {type(e).__name__}: {e}"}
        return {"ok": False, "type": type(e).__name__, "str": str(e), "args": repr(e.args), "code": code}


def run_worker(case, work: Path):
    """The remote-worker lane (`pythscribe.data.remote`, through the PyFlink scalar adapter as a worker receives it:
    cloudpickled by reference to an importable module). A kernel raise is decoded by `status.py` (the class), then the
    worker replays the row on the transported CPython callable for CPython's own exception; the row requires the
    kernel's raise (`wasm_err_code`) in the exception's context, so a fallback run never passes for the compiled one.
    Scalar int/float signatures only (the scalar adapter's lanes)."""
    import importlib
    import pickle
    import warnings

    import cloudpickle
    from pythscribe.data import flink
    mod = f"wk565_{case['id']}"
    (work / f"{mod}.py").write_text(case["src"], encoding="utf-8")
    if str(work) not in sys.path:
        sys.path.insert(0, str(work))
    m = importlib.import_module(mod)
    a = pickle.loads(cloudpickle.dumps(flink.scalar_adapter(m.f, fallback="raise")))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            v = a(*case["args"])
            return {"ok": True, "value": _jsonable(v)}
        except BaseException as e:  # noqa: BLE001
            c = e.__context__
            code = getattr(c, "wasm_err_code", None) if c is not None else None
            if code is None:
                return {"lane_error": f"not a kernel raise: {type(e).__name__}: {e}"}
            return {"ok": False, "type": type(e).__name__, "str": str(e), "args": repr(e.args), "code": code}


NODE_DRV = r"""
import { readFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
const spec = JSON.parse(await readFile(process.argv[2], "utf8"));
const dec = (a) => (a && typeof a === "object" && !Array.isArray(a) && "f" in a)
  ? (a.f === "nan" ? (a.neg ? -NaN : NaN) : a.f === "inf" ? Infinity : a.f === "-inf" ? -Infinity : Number(a.f))
  : Array.isArray(a) ? a.map(dec) : a;
const args = spec.args.map(dec);
const fl = (v) => Number.isNaN(v) ? { f: "nan", neg: Object.is(v, -NaN) } : !Number.isFinite(v) ? { f: v > 0 ? "inf" : "-inf" }
  : { f: Number.isInteger(v) && Math.abs(v) < 1e16 ? `${v}.0` : String(v) };
const enc = (v) => (v && typeof v === "object" && "__pyfloat__" in v) ? fl(Number(v))
  : typeof v === "bigint" ? Number(v) : typeof v === "number" ? (spec.rtype === "float" ? fl(v) : v) : v;
let out;
try {
  let v;
  if (spec.lane === "glue") {
    const mod = await import(pathToFileURL(spec.module).href);
    v = mod.f(...args);
  } else {
    const lb = await import(pathToFileURL(spec.module).href);
    const inst = lb.instantiate || lb.s;
    const call = lb.call || lb.n;
    const k = await inst(new Uint8Array(await readFile(spec.wasm)));
    v = call(k, "f", spec.ptypes, args);
    if (v && typeof v === "object" && "value" in v) v = v.value;
  }
  out = { ok: true, value: enc(v) };
} catch (e) {
  out = { ok: false, name: e && e.name, msg: e && e.message, code: e && e.code };
}
process.stdout.write(JSON.stringify(out));
"""


def run_node(lane, module, wasm, case, work: Path):
    drv = work / "_drv565.mjs"
    drv.write_text(NODE_DRV, encoding="utf-8")
    spec = work / f"_spec_{case['id']}_{lane}.json"
    spec.write_text(json.dumps({"lane": lane, "module": str(module), "wasm": str(wasm) if wasm else None,
                                "ptypes": case["ptypes"], "rtype": case["rtype"],
                                "args": _jsonable(case["args"])}), encoding="utf-8")
    p = subprocess.run(["node", "--no-warnings", str(drv), str(spec)], capture_output=True, text=True, cwd=str(work),
                       timeout=60)
    if p.returncode != 0 or not p.stdout.strip():
        return {"lane_error": "node: " + p.stderr.strip()[-300:]}
    o = json.loads(p.stdout)
    if o["ok"]:
        return {"ok": True, "value": o["value"]}
    name, msg = o.get("name"), o.get("msg") or ""
    if name in (None, "Error", "RangeError", "PythsBoundaryFault") or (msg != name and not msg.startswith(f"{name}: ")
                                                                       and not msg.startswith(f"{name} (")):
        # the JS runtime's own exception (the glue re-ran the call on its exact JS twin): not the compiled path
        return {"lane_error": f"not a kernel raise (JS twin or host error): {name}: {msg[:200]}"}
    s = "" if msg == name else msg.split(": ", 1)[1] if ": " in msg else ""
    return {"ok": False, "type": name, "str": s, "args": None, "code": o.get("code")}


def judge(cp, ours, lane, known, code=None):
    """Per observable: 'pass' / 'fail' / 'known' (a value-dependent message, recorded) / 'n/a' (a JS lane's args)."""
    out = {}
    lane_known = isinstance(known, tuple) and lane in known  # a pre-existing divergence of this whole lane (#585)
    if "lane_error" in ours:
        return {o: ("known" if lane_known else "fail") for o in (OBSERVABLES if cp.get("ok") is False else ("value",))}
    if cp["ok"] or ours.get("ok"):
        return {"value": "pass" if (cp.get("ok") and ours.get("ok") and cp["value"] == ours["value"]) else "fail"}
    for o in OBSERVABLES:
        if o == "args" and lane not in ("server", "worker"):
            out[o] = "n/a"
            continue
        eq = cp[o] == ours[o]
        out[o] = "pass" if eq else ("known" if lane_known or (known is True and o != "type") else "fail")
    if code is not None and lane in ("server", "shim", "chunk", "worker"):
        out["code"] = "pass" if ours.get("code") == code else "fail"
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--pyths", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--label", default="head")
    ap.add_argument("--work", default="", help="keep the compiled cases here (a coverage run reads the glue texts)")
    a = ap.parse_args()
    repo = Path(a.repo).resolve()
    sys.path.insert(0, str(repo))
    os.environ["PYTHONPATH"] = str(repo)
    os.environ["PYTHSCRIBE_PYTHS"] = str(Path(a.pyths).resolve())  # the worker lane's engine compiler
    os.environ.pop("PYTHSCRIBE_NO_JIT", None)
    os.environ.pop("PYTHSCRIBE_TEST_FAULT", None)
    chunk = sorted((repo / "pythscribe/gradio/wasm_function/backend/gradio_wasmfunction/templates/component").glob("list_buffer-*.js"))
    shim = repo / "pythscribe/ffi/list_buffer.mjs"
    recs = []
    with tempfile.TemporaryDirectory() as td:
        work = Path(a.work) if a.work else Path(td)
        work.mkdir(parents=True, exist_ok=True)
        os.environ["PYTHSCRIBE_CACHE"] = str(work / "jit-cache")
        shutil.copytree(repo / "runtime", work / "node_modules" / "pyths-runtime", dirs_exist_ok=True)
        for case in CASES:
            cp = cpython(case)
            wasm, js, err = compile_case(a.pyths, case, work)
            lanes = {}
            try:
                lanes["server"] = run_server(wasm, case) if wasm else {"lane_error": "no wasm: " + err}
            except Exception:  # noqa: BLE001
                lanes["server"] = {"lane_error": traceback.format_exc()[-300:]}
            glue = work / f"{case['id']}.glue.js"
            glue_ok = js is not None and glue.is_file() and "__check_err" in glue.read_text(encoding="utf-8")
            lanes["glue"] = run_node("glue", js, None, case, work) if glue_ok else {"lane_error": "no wasm glue: " + err}
            lanes["shim"] = run_node("shim", shim, wasm, case, work) if wasm else {"lane_error": "no wasm"}
            if chunk:
                lanes["chunk"] = run_node("chunk", chunk[0], wasm, case, work) if wasm else {"lane_error": "no wasm"}
            if all(t in ("int", "float") for t in case["ptypes"]) and "@wasm" not in case["src"]:
                try:
                    lanes["worker"] = run_worker(case, work)
                except Exception:  # noqa: BLE001
                    lanes["worker"] = {"lane_error": traceback.format_exc()[-300:]}
            for lane, ours in lanes.items():
                wc = want_code(case, cp)
                verdict = judge(cp, ours, lane, case["known"], wc)
                for obs, v in verdict.items():
                    recs.append({"label": a.label, "case": case["id"], "site": case["site"], "lane": lane, "observable": obs,
                                 "cpython": cp.get(obs) if not cp["ok"] else cp.get("value"),
                                 "ours": ours.get(obs) if "lane_error" not in ours and not ours.get("ok") else
                                 (ours.get("value") if ours.get("ok") else ours.get("lane_error")),
                                 "code": ours.get("code"), "want_code": wc if obs == "code" else None,
                                 "verdict": v})
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    n = len(recs)
    bad = sum(1 for r in recs if r["verdict"] == "fail")
    print(f"[565 rows {a.label}] {n} rows over {len(CASES)} cases; fail {bad}; known {sum(1 for r in recs if r['verdict'] == 'known')}")


if __name__ == "__main__":
    main()
