"""E1 r3 edge sweep (cloud_rules.md "Edge sweep BEFORE you report"): the GENERATED case space of the Gradio /
Streamlit `@wasm` adapters, run against whatever `pythscribe` is importable (the branch, or `origin/main` through
PYTHONPATH), with CPython (this interpreter: 3.14.7) as the oracle. A harness module (driven by the gate
`test_e1r3_edge_sweep.py`, never run as a script):

    python -c "import sys; sys.path.insert(0, 'tests/pythscribe'); import _e1r3_sweep as S; S.main(['--out', 'rows.jsonl'])"

Axes (every cell is one row):
  * SURFACE (r4, introspected): `CROSSED_RETURN_TYPES` x (`_TAB_SCALAR_PARAMS` + `_TAB_LIST_PARAMS`) read from the
    shipped `pythscribe.gradio`, one GENERATED kernel `k_x_<param>__<return>` per cell (`PARAM_PRED` x `RETURN_BODY`);
    the scalar-protocol adapter packages (`dispatch` / `result_of` / `deadline_result`) and the modules defining
    `client_side` discovered by import. A member with no rule or driver is a surface problem: exit 3 (`main`).
  * ANNOTATIONS: one hand-written kernel per admitted parameter / return annotation (`int`, `float`, `bool`, `str`,
    `None`, `Optional[int|float|bool|str]`, `list[int|float|bool]`), identities for BOTH directions (the argument
    crosses in, the result crosses out) plus computing kernels (`10**n`, `-(10**n)`, `float(len(s))`, list sums).
    Each kernel is BUILT ON ITS OWN (`BUILD_EACH`): the module build stops at its first refused kernel.
  * VALUES: the edge catalogue per parameter type (`EDGES`): ints 0, +-1, 2**53, 2**53+1, -(2**53+1), i64 bounds,
    2**64, 10**4300, 10**5000, -(10**5000), bool-for-int, float-for-int; floats +-0.0, +-0.5, 1e300, 5e-324, +-inf,
    nan, -nan, int-for-float, bool-for-float; strs '', 'a', NUL, a lone high / low surrogate, a surrogate PAIR as two
    code points, a non-BMP char, a combining sequence, a long str ending in a lone surrogate; lists [], [x],
    [2**53+1], [True], a tuple, [10**5000], [+-0.0], [inf, nan]; and (r4, `CATALOGUE_R4`) for every scalar parameter
    an int / float / str / list SUBCLASS instance, an `__index__` object, bytes, bytearray, dict and None, for the
    list parameters a list subclass, `[I(1)]` / `[F(0.5)]`, a wrong element type, None, dict and bytes.
  * ENTRY POINTS (`ENTRIES`): Gradio and Streamlit, each through the TAB (the payload's own route: the real
    frontend's lines emulated in Node over the real shim and the compiled artifact -- `decodeArgs` -> the glue
    export (Gradio) / `ffi.call` (Streamlit) -> `encodeReturn`; or the Python fallback when the payload carries
    no bundle), the FALLBACK with no artifact, a BROWSER ERROR (the direct fallback), the DEADLINE; and
    `client_side` (`makeScalarClient(...).run`, in-tab only, no fallback).
  * OBSERVABLES: the outcome kind (value / reported error / refusal), `type()`, `repr()` (an int past the 4300-digit
    limit by its hex), the float's IEEE-754 bits (the sign of zero and of NaN).

Each row carries `cls`: `match` (value equal to CPython, type, repr and bits included), `raises-match` (CPython
raises; the adapter reports the same exception class), `refused` (a loud refusal or a reported error where
CPython returns: a documented contract, never a silent value), `MISMATCH` (a value different from CPython's: a
silent wrong value, the blocker class), `n/a` (the entry point does not apply: e.g. the deadline of a call
that never went to the tab), `harness-error` (r5: the Node tab leg died, so the row has no outcome; never a
fallback `match`), `pending` (a row never settled) or `nan-sign-pin` (r5: a `FRESH_NAN_KERNELS` row differing from
CPython only in a fresh NaN's sign, the owner's value-domain contract; pinned per architecture by the gate). `compare_main.py`-style classification of main vs the branch is
`test_e1r3_edge_sweep.py::classify`.
"""
from __future__ import annotations

import argparse
import base64
import importlib
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path
from urllib.parse import unquote

HAND_KERNELS = '''from typing import Optional
from pythscribe import wasm


@wasm
def k_iid(x: int) -> int:
    return x


@wasm
def k_fid(x: float) -> float:
    return x


@wasm
def k_bid(b: bool) -> bool:
    return b


@wasm
def k_sid(s: str) -> str:
    return s


@wasm
def k_slen(s: str) -> float:
    return float(len(s))


@wasm
def k_pow10(n: int) -> int:
    return 10 ** n


@wasm
def k_negpow10(n: int) -> int:
    return -(10 ** n)


@wasm
def k_none(x: int) -> None:
    y = x + 1


@wasm
def k_optint(x: int) -> Optional[int]:
    if x == 0:
        return None
    return x


@wasm
def k_optfloat(x: float) -> Optional[float]:
    if x == 1.0:
        return None
    return x


@wasm
def k_optbool(b: bool) -> Optional[bool]:
    if b:
        return None
    return b


@wasm
def k_optstr(s: str) -> Optional[str]:
    if s == "":
        return None
    return s


@wasm
def k_lint(xs: list[int]) -> list[int]:
    out = []
    for x in xs:
        out.append(x)
    return out


@wasm
def k_lfloat(xs: list[float]) -> list[float]:
    out = []
    for x in xs:
        out.append(x)
    return out


@wasm
def k_lbool(n: int) -> list[bool]:
    out = []
    for i in range(n):
        out.append(i % 2 == 0)
    return out


@wasm
def k_lisum(xs: list[int]) -> int:
    t = 0
    for x in xs:
        t = t + x
    return t


@wasm
def k_lfsum(xs: list[float]) -> float:
    t = 0.0
    for x in xs:
        t = t + x
    return t


@wasm
def k_fresh_nan(x: float) -> float:
    y = x * x
    return y - y


@wasm
def k_fresh_nan_neg(x: float) -> float:
    y = x * x
    return -(y - y)
'''

_NAN = float("nan")


# --- catalogue objects (cloud_rules "Edge sweep" values: SUBCLASS instances, an `__index__` object; fable r3)
class I(int):
    """An int subclass (its repr is int's, its type() is not)."""


class F(float):
    """A float subclass."""


class S(str):
    """A str subclass."""


class L(list):
    """A list subclass."""


class D(dict):
    """A dict subclass (fable r4 NIT: the catalogue's dict SUBCLASS instance)."""


class Idx:
    """An object defining only `__index__` (CPython's int-protocol duck)."""

    def __index__(self):
        return 3

    def __repr__(self):
        return "Idx()"


# Rows every SCALAR parameter takes besides its own catalogue: none of them is exactly the declared type, so each
# must be a loud refusal or the documented Python fallback (`browser_refused`), never a silent value.
_FOREIGN_SCALAR = {"sub_int": I(1), "sub_float": F(1.5), "sub_str": S("a"), "sub_list": L([1]), "index_obj": Idx(),
                   "bytes": b"a", "bytearray": bytearray(b"a"), "dict": {}, "sub_dict": D(), "none": None}
EDGES = {
    "int": {"zero": 0, "one": 1, "neg_one": -1, "two_53": 2**53, "two_53_plus_1": 2**53 + 1,
            "neg_two_53_plus_1": -(2**53 + 1), "i64_max": 2**63 - 1, "i64_min": -2**63, "two_64": 2**64,
            "neg_big": -(10**30), "ten_4300": 10**4300, "ten_5000": 10**5000, "neg_ten_5000": -(10**5000),
            "bool_true": True, "float_3": 3.0, **_FOREIGN_SCALAR},
    "float": {"zero": 0.0, "neg_zero": -0.0, "half": 0.5, "neg_half": -0.5, "big": 1e300, "denorm": 5e-324,
              "inf": math.inf, "neg_inf": -math.inf, "nan": _NAN, "neg_nan": -_NAN, "one": 1.0,
              "int_2_53": 2**53, "int_2_53_plus_1": 2**53 + 1, "bool_true": True, "int_3": 3, **_FOREIGN_SCALAR},
    "bool": {"true": True, "false": False, "int_1": 1, "int_0": 0, **_FOREIGN_SCALAR},
    "str": {"empty": "", "a": "a", "nul": "\x00", "lone_high": "\ud800", "lone_low": "\udfff",
            "pair_as_two": chr(0xD83D) + chr(0xDE00), "non_bmp": chr(0x1F600), "combining": "e" + chr(0x301),
            "long_lone": "ab" * 500 + "\udbff", **_FOREIGN_SCALAR},
    "list[int]": {"empty": [], "one": [1], "two_53_plus_1": [2**53 + 1], "bool_elem": [True], "tuple": (1,),
                  "ten_5000": [10**5000], "mixed": [-1, 0], "sub_list": L([1]), "sub_elem": [I(1)],
                  "float_elem": [1.0], "none": None, "dict": {}, "sub_dict": D(), "bytes": b"a"},
    "list[float]": {"empty": [], "half": [0.5], "zeros": [0.0, -0.0], "nonfinite": [math.inf, _NAN],
                    "int_elem": [1], "tuple": (0.5,), "sub_list": L([0.5]), "sub_elem": [F(0.5)],
                    "bool_elem": [True], "none": None, "dict": {}, "sub_dict": D(), "bytes": b"a"},
}
# the catalogue rows fable r3 asked for (SHOULD-FIX `_e1r3_sweep.py:161`); their outcomes are pinned exactly
CATALOGUE_R4 = frozenset(_FOREIGN_SCALAR) | {"sub_elem", "float_elem", "int_3"} | {"bool_elem"}
FRESH_NAN_CASES = {"big": 1e308, "neg_big": -1e308, "one": 1.0, "zero": 0.0}
# The kernels whose result is a FRESH NaN (owner contract 2026-11-05, REVIEW.md): its sign is CPU / engine-defined,
# even in CPython (x86 sets it, ARM clears it). A row of these kernels whose only difference from CPython is the sign
# of a NaN is classed `nan-sign-pin` (a documented value-domain contract, never `match`); the gate pins its bits per
# architecture (`test_e1r3_edge_sweep.py::FRESH_NAN_PINS`). Any other difference is a MISMATCH as everywhere.
FRESH_NAN_KERNELS = ("k_fresh_nan", "k_fresh_nan_neg")
POW_N = {"n0": 0, "n15": 15, "n18": 18, "n19": 19, "n300": 300, "n4300": 4300, "n5000": 5000}
# hand-written kernel -> the value set of its one parameter
HAND_CASES = {
    "k_iid": EDGES["int"], "k_fid": EDGES["float"], "k_bid": EDGES["bool"], "k_sid": EDGES["str"],
    "k_slen": EDGES["str"], "k_pow10": POW_N, "k_negpow10": {"n4300": 4300, "n5000": 5000},
    "k_none": {"zero": 0, "two_53_plus_1": 2**53 + 1}, "k_optint": {"zero": 0, "one": 1, "ten_5000": 10**5000},
    "k_optfloat": {"one": 1.0, "neg_zero": -0.0, "neg_nan": -_NAN}, "k_optbool": {"true": True, "false": False},
    "k_optstr": {"empty": "", "lone_low": "\udfff", "non_bmp": "\U0001F600"},
    "k_lint": EDGES["list[int]"], "k_lfloat": EDGES["list[float]"], "k_lbool": {"n0": 0, "n1": 1, "n3": 3},
    "k_lisum": EDGES["list[int]"], "k_lfsum": EDGES["list[float]"],
    # fable r4 SHOULD-FIX b: a NaN COMPUTED in the tab (`inf - inf` from a finite argument, so the call goes to the tab)
    # and its negation (sign PROPAGATION, guaranteed). `big` / `neg_big` overflow to inf; `one` / `zero` stay finite.
    "k_fresh_nan": FRESH_NAN_CASES, "k_fresh_nan_neg": FRESH_NAN_CASES,
}

# ------------------------------------------------------------------------------------------------- the surface
# fable r3 SHOULD-FIX (`_e1r3_sweep.py:48,180,189,411`): the surface is INTROSPECTED from the shipped adapter
# (`CROSSED_RETURN_TYPES` x (`_TAB_SCALAR_PARAMS` + `_TAB_LIST_PARAMS`)) and one kernel is GENERATED per cell from the
# two rule tables below. A return or parameter type with no rule, an adapter module with no driver, or an in-tab
# client with no driver is a SURFACE PROBLEM: the sweep exits 3 and the gate is RED (never green at the old count).
# A boolean of the parameter (it uses the argument, so the argument really crosses the tab boundary).
PARAM_PRED = {"int": "x > 0", "float": "x > 0.0", "bool": "x", "str": "len(x) > 0", "list[int]": "len(x) > 0",
              "list[float]": "len(x) > 0"}
# A body that returns the declared type from `c` (both arms of each Optional; a value past 2**53 for int).
RETURN_BODY = {
    "float": ["if c:", "    return 1.5", "return -0.0"],
    "int": ["if c:", "    return 9007199254740993", "return -1"],
    "bool": ["return c"],
    "str": ["if c:", "    return \"a\\U0001F600\"", "return \"\""],
    "None": ["if c:", "    y = 1"],
    "str | None": ["if c:", "    return \"s\"", "return None"],
    "int | None": ["if c:", "    return 7", "return None"],
    "float | None": ["if c:", "    return -0.0", "return None"],
    "bool | None": ["if c:", "    return False", "return None"],
    "list[int]": ["out = []", "if c:", "    out.append(9007199254740993)", "return out"],
    "list[float]": ["out = []", "if c:", "    out.append(-0.0)", "return out"],
    "list[bool]": ["out = []", "out.append(c)", "return out"],
}
# The scalar-protocol adapters this sweep drives (dispatch / result_of / deadline_result) and the in-tab clients.
DRIVERS = ("gradio", "streamlit")
# (adapter package, module defining `client_side`) -> the entry-point prefix of its rows
CLIENT_DRIVERS = {("gradio", "browser"): "client_side"}
_PROTOCOL = ("dispatch", "result_of", "deadline_result")


def _ann(t: str) -> str:
    """The annotation text of a surface type (`X | None` is spelt `Optional[X]`, as the kernels write it)."""
    return f"Optional[{t[:-7]}]" if t.endswith(" | None") else t


def _kname(p: str, r: str) -> str:
    import re

    return "k_x_" + re.sub(r"\W+", "_", p).strip("_") + "__" + re.sub(r"\W+", "_", r).strip("_")


def surface_of(G) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(return types, parameter types) of the shipped adapter, by introspection."""
    return tuple(G.CROSSED_RETURN_TYPES), tuple(G._TAB_SCALAR_PARAMS) + tuple(G._TAB_LIST_PARAMS)


def generated(returns, params) -> tuple[str, dict, list[str]]:
    """(kernel source, cases, problems): one kernel per (parameter type, return type) cell of the surface."""
    src, cases, problems = [], {}, []
    for p in params:
        if p not in PARAM_PRED or p not in EDGES:
            problems.append(f"parameter type {p!r} has no generator rule (PARAM_PRED / EDGES)")
            continue
        for r in returns:
            if r not in RETURN_BODY:
                if p == params[0]:
                    problems.append(f"return type {r!r} has no generator rule (RETURN_BODY)")
                continue
            name = _kname(p, r)
            body = "\n".join("    " + ln for ln in [f"c = {PARAM_PRED[p]}", *RETURN_BODY[r]])
            src.append(f"\n\n@wasm\ndef {name}(x: {_ann(p)}) -> {_ann(r)}:\n{body}\n")
            cases[name] = EDGES[p]
    return "".join(src), cases, problems


def signatures(source: str) -> dict[str, tuple[str, str]]:
    """kernel -> (parameter type, return type), read back from the kernel SOURCE by `ast` (not from the tables)."""
    import ast

    def norm(a) -> str:
        t = ast.unparse(a)
        return f"{t[9:-1]} | None" if t.startswith("Optional[") else t

    out = {}
    for n in ast.parse(source).body:
        if isinstance(n, ast.FunctionDef) and len(n.args.args) == 1:
            out[n.name] = (norm(n.args.args[0].annotation), norm(n.returns))
    return out


def discover_adapters(pkg) -> tuple[set[str], set[tuple[str, str]]]:
    """(scalar-protocol adapter packages, in-tab clients) under `pythscribe`, by import + introspection."""
    import pkgutil

    adapters, clients = set(), set()
    for m in pkgutil.iter_modules(pkg.__path__):
        if not m.ispkg:
            continue
        try:
            mod = importlib.import_module(f"{pkg.__name__}.{m.name}")
        except Exception:  # noqa: BLE001, S112 - a package that does not import is not an adapter here
            continue
        if not all(callable(getattr(mod, f, None)) for f in _PROTOCOL):
            continue
        adapters.add(m.name)
        for sub in pkgutil.iter_modules(mod.__path__):
            try:
                sm = importlib.import_module(f"{mod.__name__}.{sub.name}")
            except Exception:  # noqa: BLE001, S112 - a submodule that does not import defines no client here
                continue
            if callable(getattr(sm, "client_side", None)):
                clients.add((m.name, sub.name))
    return adapters, clients


def surface_problems(G, pkg, kernels_src: str, cases: dict, gen_problems: list[str]) -> list[str]:
    returns, params = surface_of(G)
    sig = signatures(kernels_src)
    have = {sig[k] for k in cases if k in sig}
    problems = list(gen_problems)
    problems += [f"no kernel for (param {p!r}, return {r!r})" for p in params for r in returns if (p, r) not in have]
    problems += [f"kernel {k} is in CASES but not in the source" for k in cases if k not in sig]
    adapters, clients = discover_adapters(pkg)
    problems += [f"adapter module pythscribe.{a} is not driven by the sweep" for a in sorted(adapters - set(DRIVERS))]
    problems += [f"driver {a!r} names no adapter module" for a in sorted(set(DRIVERS) - adapters)]
    problems += [f"in-tab client pythscribe.{a}.{m}.client_side is not driven" for a, m in sorted(clients - set(CLIENT_DRIVERS))]
    problems += [f"client driver pythscribe.{a}.{m} defines no client_side" for a, m in sorted(set(CLIENT_DRIVERS) - clients)]
    return problems


# the configured sweep (set by `configure`; the hand set until then)
KERNELS = HAND_KERNELS
CASES = dict(HAND_CASES)
_ORACLE_NS: dict = {}


def configure(returns, params) -> list[str]:
    global KERNELS, CASES
    src, cases, problems = generated(returns, params)
    KERNELS = HAND_KERNELS + src
    CASES = {**HAND_CASES, **cases}
    _ORACLE_NS.clear()
    return problems


ENTRIES = ("gradio:tab", "gradio:no-artifact", "gradio:browser-error", "gradio:deadline",
           "streamlit:tab", "streamlit:no-artifact", "streamlit:browser-error", "streamlit:deadline",
           "client_side:tab")


# ------------------------------------------------------------------------------------------------- observables
def obs(v):
    """The observables of a value: type, repr (an int past the repr limit by its hex), float bits (zero / NaN sign)."""
    if isinstance(v, (list, tuple)):
        return {"t": type(v).__name__, "items": [obs(x) for x in v]}
    try:
        r = repr(v)
    except ValueError:
        r = "int:" + hex(v)
    o = {"t": type(v).__name__, "r": r}
    if type(v) is float:
        o["bits"] = struct.pack("<d", v).hex()
    return o


def oracle(fn_name: str, arg):
    if not _ORACLE_NS:
        exec(compile(KERNELS.replace("from pythscribe import wasm", "wasm = lambda f: f"), "<k>", "exec"), _ORACLE_NS)
    try:
        return {"kind": "value", "obs": obs(_ORACLE_NS[fn_name](arg))}
    except Exception as e:  # noqa: BLE001 - the oracle's exception class is the observable
        return {"kind": "raises", "exc": type(e).__name__}


# ------------------------------------------------------------------------------------------------- Node "tab"
NODE_RUNNER = r'''
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const jobs = JSON.parse(readFileSync(0, "utf8"));
const f64hex = (x) => { const dv = new DataView(new ArrayBuffer(8)); dv.setFloat64(0, x, true); let s = ""; for (let i = 0; i < 8; i++) s += dv.getUint8(i).toString(16).padStart(2, "0"); return s; };
// a JS value from the sweep's OWN descriptor (independent of the shim's codec, so it also drives main)
const jsv = (d) => {
  if (d === null || typeof d === "boolean") return d;
  if (Array.isArray(d)) return d.map(jsv);
  if ("$int" in d) { const b = d.$int[0] === "-" ? -BigInt(d.$int.slice(1)) : BigInt(d.$int); return b >= -(2n ** 53n - 1n) && b <= 2n ** 53n - 1n ? Number(b) : b; }
  if ("$f" in d) { const dv = new DataView(new ArrayBuffer(8)); for (let i = 0; i < 8; i++) dv.setUint8(i, parseInt(d.$f.slice(2 * i, 2 * i + 2), 16)); return dv.getFloat64(0, true); }
  if ("$s" in d) { let s = ""; for (const c of d.$s) s += String.fromCodePoint(c); return s; }
  throw new Error("bad descriptor");
};
// test-only NEGATIVE control (fable r4 BLOCKER; `--mutant str_return_throws`, never shipped): the shim's
// `encodeReturn` str arm regresses to throw on a lone-surrogate result, so the tab reports an error and the server's
// Python fallback answers with the same value. Only the PATH tells the two apart (the gate pins it).
const withMutant = (ffi, j) => j.mutant !== "str_return_throws" ? ffi : { ...ffi, encodeReturn: (rt, raw) => {
  if ((rt === "str" || rt === "str | None") && typeof raw === "string" && !raw.isWellFormed()) throw new TypeError("mutant str_return_throws: encodeReturn refused a lone-surrogate str result");
  return ffi.encodeReturn(rt, raw);
} };
const out = [];
for (const j of jobs) {
  try {
    const ffi = withMutant(await import(pathToFileURL(j.shim).href), j);
    const p = j.payload;
    if (j.mode === "gradio") {
      // pythscribe/gradio/wasm_function/frontend/Index.svelte::run, line for line
      const mod = await import(pathToFileURL(j.glue).href);
      const f = mod[p.fn];
      if (typeof f !== "function") throw new Error(`bundle exports no function named ${p.fn}`);
      if (ffi.decodeArgs) {
        const args = ffi.decodeArgs(p.param_types, p.args);
        const raw = ffi.callRecord ? ffi.callRecord(f, args) : f(...args);  // nanprop r6: an argument record
        const rt = p.return_type ?? "float";
        const wire = ffi.encodeReturn(rt, raw);
        out.push({ result: { value: ffi.displayReturn(raw), bits: rt === "float" ? wire : null, wire, return_type: rt, path: "browser-wasm", python_calls: 0 } });
      } else { // origin/main's frontend (float-only M0)
        const raw = f(...p.args);
        if (typeof raw === "bigint") throw new Error("BigInt result cannot cross the Gradio return path (int kernels are not admitted in M0)");
        const value = Number(raw);
        out.push({ result: { value: Number.isFinite(value) ? value : null, bits: f64hex(value), path: "browser-wasm", python_calls: 0 } });
      }
    } else if (j.mode === "streamlit") {
      // pythscribe/streamlit/wasm_component/index.html::run, line for line
      const kernel = await ffi.instantiate(Buffer.from(p.wasm_b64, "base64"));
      const rt = p.return_type || "float";
      if (ffi.decodeArgs) {
        const args = ffi.decodeArgs(p.param_types, p.args);
        const r = ffi.call(kernel, p.fn, p.param_types, args, { returnType: rt });
        const wire = ffi.encodeReturn(rt, r.value);
        out.push({ result: { value: ffi.displayReturn(r.value), bits: rt === "float" ? wire : null, wire, return_type: rt, path: "browser-wasm", python_calls: 0, wasm_how: kernel.how, wasm_export: p.fn } });
      } else {
        const r = ffi.call(kernel, p.fn, p.param_types, p.args, { returnType: rt });
        const raw = r.value;
        if (typeof raw === "bigint") throw new Error("BigInt result cannot cross the Streamlit return path (int kernels are not admitted in M0)");
        if (typeof raw !== "number") throw new Error(`kernel returned a non-float (${typeof raw}); M0 admits only float returns`);
        const value = Number(raw);
        out.push({ result: { value: Number.isFinite(value) ? value : null, bits: f64hex(value), path: "browser-wasm", python_calls: 0, wasm_how: kernel.how, wasm_export: p.fn } });
      }
    } else {
      // client_side: browser_scalar.js `makeScalarClient(ffi, spec).run(name, args)`
      globalThis.resolveUrl = (u) => decodeURIComponent(u.replace(/^\/gradio_api\/file=/, ""));
      const src = readFileSync(j.client_js, "utf8");
      const client = new Function("ffi", "spec", src + "\nreturn makeScalarClient(ffi, spec);")(ffi, j.spec);
      const r = await client.run(j.name, [jsv(j.arg)]);
      out.push({ client: { wire: r.wire === undefined ? null : r.wire, has_wire: r.wire !== undefined, bits: r.bits, value: typeof r.value === "bigint" ? { $big: r.value.toString() } : r.value } });
    }
  } catch (e) {
    out.push({ error: String(e && e.message ? e.message : e) });
  }
}
process.stdout.write(JSON.stringify(out));
'''


def js_desc(v):
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, int):
        return {"$int": hex(v)}
    if isinstance(v, float):
        return {"$f": struct.pack("<d", v).hex()}
    if isinstance(v, str):
        return {"$s": [ord(c) for c in v]}
    if isinstance(v, (list, tuple)):
        return [js_desc(x) for x in v]
    raise TypeError(type(v))


# A tab job whose Node result never arrived (the runner died, or answered fewer jobs than it was given) is a HARNESS
# failure, never the adapter's documented browser-error fallback: `flush` classes it `harness-error` (a counted
# bucket, T7) and the gate asserts there are none (fable r4 SHOULD-FIX a).
HARNESS_ERROR = "node runner failed: "
CHUNK = 40
_KILL_LEFT = [0]  # `--mutant kill_chunk`: how many tab chunks still to kill (one)


def run_node(jobs: list[dict], workdir: Path, mutant: str | None = None) -> list[dict]:
    runner = workdir / "_sweep_runner.mjs"
    runner.write_text(NODE_RUNNER, encoding="utf-8")
    out: list[dict] = []
    for i in range(0, len(jobs), CHUNK):  # bounded batches
        chunk = [{**j, "mutant": mutant} for j in jobs[i:i + CHUNK]]
        cmd = ["node", "--stack-size=8000", str(runner)]
        if mutant == "kill_chunk" and _KILL_LEFT[0] > 0:
            # test-only NEGATIVE control: ONE chunk (the first kernel's) dies, as an OOM'd Node would (exit 134);
            # every later chunk runs, so the failure is PARTIAL
            _KILL_LEFT[0] -= 1
            cmd = ["node", "-e", "process.exit(134)"]
        r = subprocess.run(cmd, input=json.dumps(chunk), capture_output=True, text=True, timeout=600)
        res = None
        if r.returncode == 0:
            try:
                res = json.loads(r.stdout)
            except ValueError:
                res = None
        if not isinstance(res, list) or len(res) != len(chunk):
            why = f"exit {r.returncode}, {len(res) if isinstance(res, list) else 'no'} results for {len(chunk)} jobs"
            out.extend({"error": HARNESS_ERROR + why + ": " + r.stderr[-400:]} for _ in chunk)
        else:
            out.extend(res)
    return out


# ------------------------------------------------------------------------------------------------- the sweep
def _classify(want: dict, got: dict | None) -> str:
    if got is None:
        return "pending"
    if got["kind"] in ("n/a", "harness-error"):
        return got["kind"]
    if want["kind"] == "raises":
        if got["kind"] == "error" and got.get("msg", "").startswith(want["exc"] + ":"):
            return "raises-match"
        return "refused" if got["kind"] in ("error", "refused") else "MISMATCH"
    if got["kind"] == "value":
        return "match" if got["obs"] == want["obs"] else "MISMATCH"
    return "refused"


def _is_nan_bits(h: str) -> bool:
    i = int.from_bytes(bytes.fromhex(h), "little")
    return (i >> 52) & 0x7FF == 0x7FF and i & ((1 << 52) - 1) != 0


def _nan_sign_only(want: dict, got: dict) -> bool:
    """Both are a float NaN and they differ in the sign bit only."""
    if want.get("kind") != "value" or got.get("kind") != "value":
        return False
    a, b = want["obs"], got["obs"]
    if a.get("t") != "float" or b.get("t") != "float" or not (_is_nan_bits(a["bits"]) and _is_nan_bits(b["bits"])):
        return False
    return int.from_bytes(bytes.fromhex(a["bits"]), "little") ^ int.from_bytes(bytes.fromhex(b["bits"]), "little") == 1 << 63


def row_class(kernel: str, want: dict, got: dict | None) -> str:
    """`_classify`, plus the fresh-NaN carve-out: a FRESH_NAN_KERNELS row differing from CPython ONLY in a NaN's
    sign is `nan-sign-pin` (the owner's value-domain contract; pinned per architecture by the gate)."""
    cls = _classify(want, got)
    if cls == "MISMATCH" and kernel in FRESH_NAN_KERNELS and _nan_sign_only(want, got):
        return "nan-sign-pin"
    return cls


def _outcome_of_result(r) -> dict:
    if r is None:
        return {"kind": "n/a", "why": "no result (nothing to wait for)"}
    if r.get("error"):
        return {"kind": "error", "msg": str(r["error"])[:300], "path": r.get("path")}
    return {"kind": "value", "obs": obs(r["value"]), "path": r.get("path"), "browser_error": r.get("browser_error")}


def _serialize(adapter: str, payload: dict) -> dict:
    """The framework's own serializer hop (Gradio: the module its ORJSONResponse calls; Streamlit: JSON as UTF-8, as its
    protobuf requires)."""
    if adapter == "gradio":
        import gradio.routes

        from _gradio_serializer import serializer_of

        gjson = serializer_of(gradio.routes)
        if gjson is None:
            raise RuntimeError("cannot resolve the serializer gradio.routes.ORJSONResponse calls")
        return gjson.loads(gjson.dumps(payload))
    return json.loads(json.dumps(payload, ensure_ascii=False).encode("utf-8").decode("utf-8"))


# The paired NEGATIVE controls (test code; never shipped): each re-opens one fixed class in-process, and the gate
# (`test_e1r3_edge_sweep.py`) asserts the sweep goes RED on it. The last two act in the Node tab leg (`NODE_MUTANTS`):
# `str_return_throws` (the shim's `encodeReturn` throws on a lone-surrogate str result: the fallback answers, only
# the PATH differs) and `kill_chunk` (one Node chunk dies: its rows must be `harness-error`, never a fallback match).
MUTANTS = ("decimal_int_wire", "raw_args", "int_for_float", "str_return_throws", "kill_chunk")
NODE_MUTANTS = ("str_return_throws", "kill_chunk")
# The paired controls of the SURFACE check (fable r3): each grows the shipped surface by one member the sweep has no
# rule / driver for; the sweep must exit 3 naming it (never stay green at the old cell count).
SURFACE_MUTANTS = ("new_return_type", "new_param_type", "new_adapter", "new_client")


def _install_surface_mutant(name: str, G, pkg, workdir: Path) -> None:
    if name == "new_return_type":
        G.CROSSED_RETURN_TYPES = (*G.CROSSED_RETURN_TYPES, "list[str]")
    elif name == "new_param_type":
        G._TAB_LIST_PARAMS = {**G._TAB_LIST_PARAMS, "list[bool]": "bool"}
    elif name in ("new_adapter", "new_client"):
        # a real package on pythscribe's search path, found by the same import-based discovery
        root = workdir / "_surface_mutant"
        if name == "new_adapter":
            d = root / "sweepfake"
            d.mkdir(parents=True)
            (d / "__init__.py").write_text("def dispatch(fn, *a): pass\ndef result_of(fn, p): pass\n"
                                           "def deadline_result(fn, p, wait_s=0.0): pass\n", encoding="utf-8")
        else:  # an in-tab client in a driven adapter's package
            d = root / "gradio"
            d.mkdir(parents=True)
            (d / "sweepfake_client.py").write_text("def client_side(k): pass\n", encoding="utf-8")
            __import__("pythscribe.gradio")
            sys.modules["pythscribe.gradio"].__path__.append(str(d))
            return
        pkg.__path__.append(str(root))
    else:
        raise SystemExit(f"unknown surface mutant {name}")


def _install_mutant(name: str, G) -> None:
    if name == "decimal_int_wire":  # round 2's decimal int wire (B2: 10**4300 refused)
        orig = G._encode_scalar
        G._encode_scalar = lambda t, v, where: str(v) if t == "int" and type(v) is int else orig(t, v, where)
        G._INT_WIRE = __import__("re").compile(r"-?(0|[1-9][0-9]*)")
        G._decode_scalar_orig = G._decode_scalar
        G._decode_scalar = lambda t, w: int(w, 10) if t == "int" else G._decode_scalar_orig(t, w)
    elif name == "raw_args":  # round 2's raw `args` (the SHOULD-FIX: a lone surrogate breaks the serializer)
        orig = G._tab_args
        G._tab_args = lambda params, args: (list(args), None) if orig(params, args)[0] is not None or any(
            isinstance(a, str) for a in args) else orig(params, args)
    elif name == "int_for_float":  # main's silent int -> float argument conversion
        orig = G._tab_arg
        G._tab_arg = lambda t, v, where: orig(t, float(v) if t == "float" and type(v) is int and abs(v) < 2**53 else v, where)
    else:
        raise SystemExit(f"unknown mutant {name}")


# `python -m pythscribe.build m.py` stops the MODULE at its first refused kernel (a `BuildError`), so every kernel after
# an unlowerable one (`-> Optional[int]`) would be left without an artifact and silently swept on the fallback only.
# Build each kernel on its own (the same `build_kernel` the module build calls) and keep going past a refusal.
BUILD_EACH = r"""
import sys
from pathlib import Path
from pythscribe._static import find_wasm_defs, kernel_source
from pythscribe.build import BuildError, build_kernel
src_file = Path(sys.argv[1]).resolve()
text = src_file.read_text(encoding="utf-8")
for node in find_wasm_defs(text, str(src_file)):
    try:
        build_kernel(src_file, node.name, kernel_source(text, node))
        print("built", node.name)
    except BuildError as e:
        print("refused", node.name, str(e).splitlines()[0][:160])
"""


def sweep(workdir: Path, only: list[str] | None = None, mutant: str | None = None,
          surface: tuple[tuple[str, ...], tuple[str, ...]] | None = None) -> list[dict]:
    import pythscribe
    import pythscribe.gradio as G
    import pythscribe.streamlit as S
    from pythscribe import binding_of

    _KILL_LEFT[0] = 1 if mutant == "kill_chunk" else 0
    if mutant in SURFACE_MUTANTS:
        _install_surface_mutant(mutant, G, pythscribe, workdir)
    elif mutant and mutant not in NODE_MUTANTS:
        _install_mutant(mutant, G)
        S._tab_args = G._tab_args
    try:
        returns, params = surface if surface else surface_of(G)
        gen_problems = configure(returns, params)
        if surface:  # imposed (main-vs-head comparison only): the run is never a passing gate
            gen_problems.append(f"surface imposed by --surface, not introspected: {surface}")
    except AttributeError as e:  # an adapter without the introspectable surface (origin/main before E1)
        returns, params, gen_problems = (), (), [f"the adapter exposes no surface to introspect ({e})"]
        configure((), ())
    problems = surface_problems(G, pythscribe, KERNELS, CASES, gen_problems) if returns and not surface else gen_problems
    adapters = {"gradio": G, "streamlit": S}
    assert set(adapters) == set(DRIVERS)

    (workdir / "sweep_kernels.py").write_text(KERNELS, encoding="utf-8")
    env = os.environ.copy()
    r = subprocess.run([sys.executable, "-c", BUILD_EACH, "sweep_kernels.py"], cwd=workdir, env=env,
                       capture_output=True, text=True, timeout=1800)
    build_log = r.stdout[-2000:] + r.stderr[-2000:]
    sys.path.insert(0, str(workdir))
    os.chdir(workdir)
    mod = importlib.import_module("sweep_kernels")
    pkg = Path(pythscribe.__file__).parent
    shim_g = pkg / "ffi" / "list_buffer.mjs"
    shim_s = pkg / "streamlit" / "wasm_component" / "list_buffer.mjs"
    client_js = pkg / "gradio" / "browser_scalar.js"
    lowered = {k: binding_of(getattr(mod, k)).lowered_artifact() is not None for k in CASES}

    rows: list[dict] = []
    jobs: list[dict] = []
    pending: list[tuple[int, str, dict, object]] = []  # (row index, adapter, payload, fn)

    def add(kernel, case, arg, entry, got):
        want = oracle(kernel, arg)
        rows.append({"id": f"{entry}|{kernel}|{case}", "entry": entry, "kernel": kernel, "case": case,
                     "lowered": lowered[kernel], "want": want, "got": got, "cls": row_class(kernel, want, got)})
        return len(rows) - 1

    def flush(jobs: list[dict], pending: list) -> None:
        """Run the queued tab jobs and settle each through `result_of`. Called once per KERNEL: the adapters keep a
        bounded dispatch history (`_DISPATCH_HISTORY`), so settling only at the end of the sweep would answer early
        nonces with "unknown dispatch nonce" (a harness artifact, not the adapter's behaviour)."""
        results = run_node(jobs, workdir, mutant)
        assert len(results) == len(pending), (len(results), len(pending))
        for (i, adapter, p, fn), res in zip(pending, results):
            row = rows[i]
            if str(res.get("error", "")).startswith(HARNESS_ERROR):
                got = {"kind": "harness-error", "msg": res["error"][:300]}
            elif adapter == "client":
                if "error" in res:
                    got = {"kind": "refused", "msg": "client_side: " + res["error"][:280]}
                else:
                    ret = p["spec"]["return_type"]
                    c = res["client"]
                    try:
                        if c.get("has_wire"):
                            got = {"kind": "value", "obs": obs(G._decode_return(ret, c["wire"]))}
                        else:  # origin/main's client (float only): the bits
                            got = {"kind": "value", "obs": obs(G.float_from_bits(c["bits"]))}
                    except Exception as e:  # noqa: BLE001
                        got = {"kind": "refused", "msg": f"client wire undecodable: {e}"[:300]}
            else:
                A = G if adapter == "gradio" else S
                kw = {} if adapter == "gradio" else {"expect_nonce": p["nonce"]}
                back = {**p, "result": res["result"], "error": None} if "result" in res else {**p, "result": None, "error": res["error"]}
                try:
                    got = _outcome_of_result(A.result_of(fn, _serialize(adapter, back), **kw))
                except Exception as e:  # noqa: BLE001
                    got = {"kind": "refused", "msg": f"{type(e).__name__}: {e}"[:300]}
                if "error" in res:
                    got["tab_error"] = res["error"][:200]
            row["got"] = got
            row["cls"] = row_class(row["kernel"], row["want"], got)
        jobs.clear()
        pending.clear()

    for kernel, values in CASES.items():
        if only and kernel not in only:
            continue
        fn = getattr(mod, kernel)
        for case, arg in values.items():
            for adapter, A in adapters.items():
                kw = (lambda p: {}) if adapter == "gradio" else (lambda p: {"expect_nonce": p["nonce"]})
                # --- tab: the payload's own route
                try:
                    p = _serialize(adapter, A.dispatch(fn, arg))
                except Exception as e:  # noqa: BLE001
                    for leg in ("tab", "no-artifact", "browser-error", "deadline"):
                        add(kernel, case, arg, f"{adapter}:{leg}", {"kind": "refused", "msg": f"{type(e).__name__}: {e}"[:300]})
                    continue
                in_tab = bool(p.get("bundle")) if adapter == "gradio" else bool(p.get("wasm_b64"))
                if in_tab:
                    if adapter == "gradio":
                        glue = unquote(p["bundle"].replace("/gradio_api/file=", ""))
                        jobs.append({"mode": "gradio", "shim": str(shim_g), "glue": glue, "payload": p})
                    else:
                        jobs.append({"mode": "streamlit", "shim": str(shim_s), "payload": p})
                    i = add(kernel, case, arg, f"{adapter}:tab", None)
                    pending.append((i, adapter, p, fn))
                else:
                    try:
                        got = _outcome_of_result(A.result_of(fn, p, **kw(p)))
                    except Exception as e:  # noqa: BLE001
                        got = {"kind": "refused", "msg": f"{type(e).__name__}: {e}"[:300]}
                    if got.get("kind") == "value":
                        got["route"] = "fallback (no tab): " + str(p.get("browser_refused"))[:120]
                    add(kernel, case, arg, f"{adapter}:tab", got)
                # --- no artifact: the Python fallback
                try:
                    if adapter == "gradio":
                        orig = G.bundle_url
                        G.bundle_url = lambda f: None
                        try:
                            p2 = _serialize(adapter, G.dispatch(fn, arg))
                        finally:
                            G.bundle_url = orig
                    else:
                        orig = S._wasm_b64
                        S._wasm_b64 = lambda f: (None, 0, "no artifact (sweep)")
                        try:
                            p2 = _serialize(adapter, S.dispatch(fn, arg))
                        finally:
                            S._wasm_b64 = orig
                    got = _outcome_of_result(A.result_of(fn, _serialize(adapter, p2), **kw(p2)))
                except Exception as e:  # noqa: BLE001
                    got = {"kind": "refused", "msg": f"{type(e).__name__}: {e}"[:300]}
                add(kernel, case, arg, f"{adapter}:no-artifact", got)
                # --- a browser error (the direct fallback) and the deadline, on a payload that went to the tab
                for leg in ("browser-error", "deadline"):
                    if not in_tab:
                        add(kernel, case, arg, f"{adapter}:{leg}", {"kind": "n/a", "why": "the call never went to the tab"})
                        continue
                    try:
                        p3 = _serialize(adapter, A.dispatch(fn, arg))
                        if leg == "browser-error":
                            p3["error"] = "TypeError: Failed to fetch dynamically imported module"
                            got = _outcome_of_result(A.result_of(fn, _serialize(adapter, p3), **kw(p3)))
                        else:
                            if adapter == "streamlit":
                                p3["dispatched_at"] = -1e9
                            got = _outcome_of_result(A.deadline_result(fn, p3, wait_s=0.0))
                    except Exception as e:  # noqa: BLE001
                        got = {"kind": "refused", "msg": f"{type(e).__name__}: {e}"[:300]}
                    add(kernel, case, arg, f"{adapter}:{leg}", got)
            # --- client_side (in-tab only, no fallback). Its inputs are BROWSER values (Gradio component values through
            # the `Arg` transforms), not Python objects: a JS number has no int/float distinction, so a Python value
            # that is not exactly its parameter's type has no client_side counterpart (n/a, never compared).
            ptype = KERNELS.split(f"def {kernel}(")[1].split(":")[1].split(")")[0].strip()
            exact = {"int": int, "float": float, "bool": bool, "str": str}.get(ptype)
            elem = {"list[int]": int, "list[float]": float}.get(ptype)
            # a JS string is UTF-16: a high + low surrogate written as two Python code points IS the non-BMP char there
            utf16 = (lambda x: x.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass") == x)
            if ((exact and type(arg) is not exact) or (elem and (type(arg) is not list or any(type(x) is not elem for x in arg)))
                    or (exact is str and not utf16(arg))):
                add(kernel, case, arg, "client_side:tab", {"kind": "n/a", "why": "a browser input has no such Python type"})
                continue
            try:
                from pythscribe.gradio.browser import scalar_kernel_spec

                spec = {kernel: scalar_kernel_spec(fn)}
                i = add(kernel, case, arg, "client_side:tab", None)
                jobs.append({"mode": "client", "shim": str(shim_g), "client_js": str(client_js), "spec": spec,
                             "name": kernel, "arg": js_desc(arg)})
                pending.append((i, "client", {"spec": spec[kernel]}, fn))
            except Exception as e:  # noqa: BLE001
                add(kernel, case, arg, "client_side:tab", {"kind": "refused", "msg": f"{type(e).__name__}: {e}"[:300]})
        flush(jobs, pending)

    flush(jobs, pending)
    # every selected kernel produced exactly one row per entry point (a driver that silently drops a leg is RED)
    per = {}
    for row in rows:
        per.setdefault((row["kernel"], row["entry"]), 0)
        per[(row["kernel"], row["entry"])] += 1
    for kernel, values in CASES.items():
        if only and kernel not in only:
            continue
        for entry in ENTRIES:
            if per.get((kernel, entry), 0) != len(values):
                problems.append(f"{kernel} @ {entry}: {per.get((kernel, entry), 0)} rows, want {len(values)}")
    rows.append({"id": "_meta", "lowered": lowered, "build_log_tail": build_log[-600:], "pythscribe": str(pkg),
                 "surface": {"returns": list(returns), "params": list(params)}, "surface_problems": problems,
                 "expected_cells": sum(len(v) for k, v in CASES.items() if not only or k in only) * len(ENTRIES)})
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="", help="comma-separated kernel names (default: all)")
    ap.add_argument("--surface", default=None,
                    help='JSON [returns, params] imposed instead of introspected (main-vs-head comparison; exits 3)')
    ap.add_argument("--mutant", default=None, choices=MUTANTS + SURFACE_MUTANTS,
                    help="a paired negative control (test only)")
    a = ap.parse_args(argv)
    out = Path(a.out).resolve()
    with tempfile.TemporaryDirectory(prefix="e1r3sweep") as d:
        try:
            surf = tuple(tuple(x) for x in json.loads(a.surface)) if a.surface else None
            rows = sweep(Path(d), [k for k in a.only.split(",") if k] or None, a.mutant, surf)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return 2
    out.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    counts: dict[str, int] = {}
    for r in rows:
        if r["id"] != "_meta":
            counts[r["cls"]] = counts.get(r["cls"], 0) + 1
    print("e1r3 sweep:", len(rows) - 1, "cells", json.dumps(counts, sort_keys=True))
    meta = rows[-1]
    if meta["surface_problems"]:
        print("e1r3 sweep: SURFACE INCOMPLETE:", *meta["surface_problems"], sep="\n  ")
        return 3
    return 0

