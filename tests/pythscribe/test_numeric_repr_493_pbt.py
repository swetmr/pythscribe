"""#493a A-M3b — the V2 class guard: the property-based differential of the scalar numeric-repr
contract (validation V2; plan 4.5), through the SHIPPED paths against the CPython running this test.

THE property (requirements §2, I-493a, CPython-or-refuse): every call of every admitted function
ends with (i) CPython's value under `same_repr` (type AND value, floats bitwise), or (ii) CPython's
exception class, or (iii) a LOUD outcome LICENSED by a (cell id, loud kind) pair: a cell the
program evaluated (the compiler's `--emit-numrepr-trace` maps each op line to its A3 cell id) that
declares kind `k` (`loud_rows.json`), whose predicate holds on the evaluation's operands and
CPython's outcome there (`loud_pred.py`, read from a traced CPython run of the same program), with
the observed channel equal to `chanOfLoud k`. Anything else is RED. There is NO float tolerance.

Two phases:
* DIRECTED (deterministic): one function per exact A3 cell (every `op × {Bool,Int,Float}ⁿ`, the
  builtins, every `MATH_FUNCTIONS` entry, `and`/`or` in value AND test position, `range` loops),
  called on the boundary pools, plus every non-tie `tests/pythscribe/pow_specials.json` row injected into
  its `**` / `math.pow` form (V2.2). This makes the coverage ledger reachable by construction.
* RANDOM (Hypothesis, `derandomize=True`): batches of three-address programs (1–3 params, 1–5
  statements: op assignments, `try/except <class>` around a raise cell, `for i in range(k)`
  accumulators), return annotations drawn independently (D2 mismatches are generated), and
  mismatched-repr arguments at a fixed rate (the A4 guard's fallback).

Lanes (V2.3): `direct` (the CLI's `.wasm` under wasmtime `ServerKernel`) for every call, `pip`
(`@wasm`) for every 3rd function, `glue` (node) for every 4th function.

Anti-vacuity (V2.5), each its own RED: the coverage LEDGER (every exact cell of the shipped table
hit by a call that ran on WASM; NC9 drops the compare class → RED), the ADMISSION FLOOR (NC10:
a refuse-everything compiler → RED, while the property stays green), the MISMATCH floor (>= 1
mismatched-repr call per random batch reached the guard), and the licence discrimination (NC28:
a runtime table override sending `add(Int,Int)` to R and `truediv(Int,Int)` to O is RED with the
clean comparator, the `3 / 2` row GREEN under the result-keyed comparator mutant, both GREEN under
a license-everything comparator).

Budget (V2.6): gate profile = the directed phase + 60 random batches, deterministic.
`PYTHSCRIBE_PBT_DEEP=1` runs 1500 batches.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

import pytest

import loud_pred as lp
from conftest import REPO, gate
from numrepr_lanes import (compile_to, numrepr_table, numrepr_trace, pyths, run_direct, run_glue_many, run_pip,
                           same_repr, tf_pyths)
from pythscribe.runtime import wasmtime_available

from hypothesis import HealthCheck, Phase, given, settings  # a missing Hypothesis is a FAIL (V2.5), never a skip
from hypothesis import strategies as st

DEEP = os.environ.get("PYTHSCRIBE_PBT_DEEP") == "1"
GATE_BATCHES = int(os.environ.get("PYTHSCRIBE_PBT_BATCHES") or (1500 if DEEP else 60))
FNS_PER_BATCH = 8
LOUD_ROWS = json.loads((REPO / "tests" / "pythscribe" / "loud_rows.json").read_text(encoding="utf-8"))["rows"]
POW_SPECIALS = json.loads((REPO / "tests" / "pythscribe" /
                           "pow_specials.json").read_text(encoding="utf-8"))["rows"]

# admission floor per op class: fixed at A-M3b from the measured rate minus a margin (V2.5)
ADMISSION_FLOOR = 0.25

BIN_SYM = {"add": "+", "sub": "-", "mul": "*", "truediv": "/", "floordiv": "//", "mod": "%", "pow": "**",
           "lshift": "<<", "rshift": ">>", "and": "&", "or": "|", "xor": "^", "eq": "==", "ne": "!=",
           "lt": "<", "le": "<=", "gt": ">", "ge": ">=", "land": "and", "lor": "or"}
UN_SYM = {"neg": "-", "pos": "+", "invert": "~", "not": "not "}
ANN = {"Bool": "bool", "Int": "int", "Float": "float"}
OP_CLASS = {**{k: "arith" for k in ("add", "sub", "mul")}, **{k: "div" for k in ("truediv", "floordiv", "mod")},
            "pow": "pow", **{k: "bits" for k in ("lshift", "rshift", "and", "or", "xor")},
            **{k: "compare" for k in ("eq", "ne", "lt", "le", "gt", "ge")}, "land": "logic", "lor": "logic",
            **{k: "unary" for k in ("neg", "pos", "invert", "not")}, "int": "builtin", "float": "builtin",
            "abs": "builtin", "range": "range"}

INT_POOL = [0, 1, 2, 3, 7, -1, -2, 2**31 + 1, 2**53 + 1, -(2**53) - 1, 2**62, 2**63 - 1, -(2**63)]
FLOAT_POOL = [0.0, -0.0, 0.5, -0.5, 1.0, -1.0, 1.5, 2.0, 0.1, 7.0, 1e20, 1e308, -1e308, 5e-324, 2.0**53,
              1025.0, -1075.0, 1074.0, 1076.0, math.inf, -math.inf, math.nan, -8.0, 1.0 / 3.0]
BOOL_POOL = [True, False]
POOL = {"Int": INT_POOL, "Float": FLOAT_POOL, "Bool": BOOL_POOL}
LIT_INT = [0, 1, 2, 3, 7, 2**53 + 1, 9223372036854775807]
# the RIGHT operand of an Int `**` / `<<` / `>>` is drawn from these (an exponent / count of 2**62 makes
# CPython allocate ~2**62 bits: MemoryError, a value-domain edge recorded in backlog_v0.2.11.md)
SMALL_EXP = [0, 1, 2, 3, 7, 40, 62, 63, 64, -1, -2]
# M-CRM cells (#534 D5r): their finite VALUE is the CR routine's at #534 C4 / A-M3c. Until then it was
# the HOST value: equal to CPython on pip / direct (`_jsmath` -> CPython's libm) but V8 `Math.*` on the
# glue, so a glue VALUE difference on an evaluation of one of these is deferred (C.24), never licensed.
# sweep18b A56: #534 C4 is on main -- every backend (direct and pip included) returns the CR value, and CR !=
# this platform's libm is the divergence-list class (P-C5; glibc 2.39's log10(1/3) is 1 ulp from CR). A VALUE
# difference after an M-CRM evaluation is deferred on every lane, as on the glue.
CRM_PREFIXES = ("math.sin(", "math.cos(", "math.tan(", "math.asin(", "math.acos(", "math.atan(", "math.atan2(",
                "math.log(", "math.log2(", "math.log10(", "math.exp(", "math.pow(")


def is_crm(cid: str) -> bool:
    return cid.startswith(CRM_PREFIXES) or (cid.startswith("pow(") and "Float" in cid)
LIT_FLOAT = [0.0, 0.5, 1.0, 1.5, 2.0, 0.1, 7.0, 1e20, 1e308, 5e-324, 1025.0, 1074.0]


def _req():
    pyths()
    gate(wasmtime_available(), "wasmtime-py is REQUIRED (the pip / direct lanes)")


# ------------------------------------------------------------------------------------------- IR
@dataclass
class Fn:
    name: str
    params: list  # [(name, repr)]
    ret: str  # annotation repr
    lines: list  # body lines (oracle form, with `__T(...)`), and the plain form at build time
    plain: list
    ops: dict = field(default_factory=dict)  # body line index -> op token
    calls: list = field(default_factory=list)  # argument tuples
    cls: str = "mixed"


def _lit(r: str, v) -> str:
    if r == "Float":
        if math.isnan(v):
            return "(0.0 * 1e400)"  # never: literals are finite (the pools feed args)
        return repr(float(v))
    return repr(v)


def _expr(tok: str, opers: list[str]) -> str:
    if tok in BIN_SYM:
        return f"{opers[0]} {BIN_SYM[tok]} {opers[1]}"
    if tok in UN_SYM:
        return f"{UN_SYM[tok]}{opers[0]}"
    if tok.startswith("math."):
        return f"{tok}({', '.join(opers)})"
    return f"{tok}({', '.join(opers)})"


def _traced(tok: str, opers: list[str], expr: str, line_key: int) -> str:
    return f"__T({line_key}, {tok!r}, ({', '.join(opers)},), lambda: ({expr}))"


TRACE_PRELUDE = '''
__EVENTS = []
def __T(line, tok, args, thunk):
    try:
        v = thunk()
    except Exception as e:
        __EVENTS.append((line, tok, args, ("err", type(e).__name__)))
        raise
    __EVENTS.append((line, tok, args, ("ok", v)))
    return v
'''


def render(fns: list[Fn]) -> tuple[str, str, dict]:
    """(plain module source, traced oracle source, {module line -> (fn, op token)})."""
    plain = ["import math", ""]
    traced = ["import math", TRACE_PRELUDE]
    linemap: dict[int, tuple[str, str]] = {}
    for f in fns:
        sig = f"def {f.name}({', '.join(f'{n}: {ANN[r]}' for n, r in f.params)}) -> {ANN[f.ret]}:"
        plain.append(sig)
        traced.append(sig)
        for k, (pl, tr) in enumerate(zip(f.plain, f.lines)):
            if k in f.ops:
                linemap[len(plain) + 1] = (f.name, f.ops[k])
                tr = tr.replace("__LINE__", str(len(plain) + 1))
            plain.append(pl)
            traced.append(tr)
        plain.append("")
        traced.append("")
    return "\n".join(plain) + "\n", "\n".join(traced) + "\n", linemap


def _cpython(traced: str, fn: str, args: list):
    ns: dict = {}
    exec(compile(traced, "<oracle>", "exec"), ns)  # noqa: S102 -- the CPython oracle, traced
    ns["__EVENTS"].clear()
    try:
        out = ("ok", ns[fn](*args))
    except Exception as e:  # noqa: BLE001
        out = ("err", type(e).__name__)
    return out, list(ns["__EVENTS"])


# ------------------------------------------------------------------------------------------- licence
def _channel(got) -> str | None:
    if got[0] != "err":
        return None
    if len(got) > 2 and got[2] in ("O", "R"):
        return got[2]
    if got[1] in ("PythscribeRefused",):
        return "R"
    if got[1] in ("WasmTrap",):
        return "trap"
    return None


def licensed(got, events, cells_by_line: dict, comparator: str = "clean") -> bool:
    """A loud outcome `got` is licensed iff some traced evaluation's cell declares kind `k` whose
    predicate holds there, with the observed channel `chanOfLoud k` (V2.4)."""
    ch = _channel(got)
    if ch is None:
        return False
    if comparator == "everything":  # NC28 mutant: a license-everything comparator
        return True
    for line, tok, args, outcome in events:
        if comparator == "result-keyed":  # NC28 mutant: O whenever a CPython outcome is a float
            if ch == "O" and outcome[0] == "ok" and type(outcome[1]) is float:
                return True
            continue
        for cid in cells_by_line.get(line, ()):
            if not cid.startswith(tok + "("):
                continue
            for k in LOUD_ROWS.get(cid, ()):
                if lp.CHANNEL[k] == ch and lp.loud_pred(k, tok, list(args), outcome):
                    return True
    return False


def verdict(got, want, events, cells_by_line, comparator="clean", crm_deferred=None) -> str | None:
    """None = GREEN; else the RED reason. `crm_deferred` (a list, every lane since #534 C4): a VALUE
    difference after an M-CRM evaluation is recorded there instead (C.24, A-M3c)."""
    if got[0] == "refused":
        return None
    if want[0] == "ok" and got[0] == "ok":
        if same_repr(got[1], want[1]):
            return None
        if crm_deferred is not None and type(got[1]) is type(want[1]) and any(
                is_crm(c) for line, *_ in events for c in cells_by_line.get(line, ())):
            crm_deferred.append((got, want))
            return None
        return f"value {got[1]!r} != CPython {want[1]!r}"
    if want[0] == "err" and got[0] == "err" and got[1] == want[1]:
        return None
    if licensed(got, events, cells_by_line, comparator):
        return None
    return f"{got} vs CPython {want}: no (cell, kind) licence"


# ------------------------------------------------------------------------------------------- harness
@dataclass
class Report:
    calls: int = 0
    ran_wasm: int = 0
    red: list = field(default_factory=list)
    hit: set = field(default_factory=set)
    admitted: dict = field(default_factory=dict)  # class -> [admitted, total]
    mismatch_hits: int = 0
    crm_deferred: list = field(default_factory=list)  # glue VALUE rows deferred to A-M3c (C.24)


def run_batch(fns: list[Fn], work: Path, stem: str, rep: Report, *, pyths_bin: Path | None = None,
              fault: str | None = None, comparator: str = "clean", refuse_all: bool = False,
              lanes=("direct", "glue", "pip")):
    p = pyths_bin or pyths()
    src, traced, linemap = render(fns)
    try:
        wasm = compile_to(p, src, work / stem, stem, "wasm", fault=fault)
    except AssertionError:
        wasm = None  # nothing admitted: the CLI writes no .wasm
    if wasm is not None and not wasm.exists():
        wasm = None
    trace = [] if refuse_all else numrepr_trace(p, src, work / stem, stem + "_t", fault=fault)
    cells_by_line: dict[int, list[str]] = {}
    for c in trace:
        cells_by_line.setdefault(c["line"], []).append(c["cell"])
    from pythscribe.runtime import ServerKernel

    exports = set()
    if wasm is not None and not refuse_all:
        exports = set(ServerKernel.from_wasm(wasm, name=stem).exports)
    glue_js = None
    if "glue" in lanes and exports:
        js = compile_to(p, src, work / (stem + "_g"), stem, "js+wasm", fault=fault)
        glue_js = js.with_name(js.stem + ".glue.js")
    for idx, f in enumerate(fns):
        a = rep.admitted.setdefault(f.cls, [0, 0])
        a[1] += 1
        if f.name in exports:
            a[0] += 1
        pt = [ANN[r] for _, r in f.params]
        rt = ANN[f.ret]
        glue_calls = []
        for args in f.calls:
            rep.calls += 1
            want, events = _cpython(traced, f.name, list(args))
            mismatched = any(type(v).__name__ != t for v, t in zip(args, pt))
            if f.name in exports and "direct" in lanes:
                got, _ = run_direct(wasm, f.name, pt, rt, list(args))
                if got[:2] == ("err", "ReprMismatch"):
                    rep.mismatch_hits += 1
                else:
                    rep.ran_wasm += 1
                    for line in {e[0] for e in events}:
                        rep.hit.update(c for c in cells_by_line.get(line, ()))
                    why = verdict(got, want, events, cells_by_line, comparator, crm_deferred=rep.crm_deferred)
                    if why:
                        rep.red.append(f"direct {f.name}{tuple(args)}: {why}\n{src}")
            if glue_js is not None and f.name in exports and idx % 4 == 0 and not mismatched:
                glue_calls.append((args, want, events))
        if glue_calls:
            outs = run_glue_many(glue_js, f.name, rt, [list(a) for a, _, _ in glue_calls])
            for (args, want, events), got in zip(glue_calls, outs):
                why = verdict(got, want, events, cells_by_line, comparator, crm_deferred=rep.crm_deferred)
                if why:
                    rep.red.append(f"glue {f.name}{tuple(args)}: {why}\n{src}")
        if "pip" in lanes and idx % 3 == 0 and fault is None and not refuse_all:
            one = "import math\n\n" + "\n".join(src.split("\n")[2:])
            for args in f.calls[:3]:
                want, events = _cpython(traced, f.name, list(args))
                got, lane, _ = run_pip(one, f.name, list(args), work / (stem + "_pip"), f"{stem}_{f.name}", pyths_bin=p)
                if lane == "python" and any(type(v).__name__ != t for v, t in zip(args, pt)):
                    rep.mismatch_hits += 1
                why = verdict(got, want, events, cells_by_line, comparator, crm_deferred=rep.crm_deferred)
                if why:
                    rep.red.append(f"pip {f.name}{tuple(args)}: {why}\n{one}")
    return rep


# ------------------------------------------------------------------------------------------- directed
def shipped_cells(p: Path | None = None) -> list[dict]:
    return [json.loads(l) for l in numrepr_table(p or pyths(), "json").splitlines() if l.strip()]


def _pool_args(reprs: list[str], n: int, salt: int, small_rhs: bool = False) -> list[tuple]:
    out = []
    for k in range(n):
        row = []
        for i, r in enumerate(reprs):
            pool = SMALL_EXP if (small_rhs and i == 1 and r == "Int") else POOL[r]
            row.append(pool[(salt * 7 + k * (i + 3) * 5 + i) % len(pool)])
        out.append(tuple(row))
    return out


def directed_fns(cells: list[dict], drop_class: set[str] = frozenset()) -> list[Fn]:
    fns: list[Fn] = []
    for n, c in enumerate(cells):
        if c["kind"] != "cell":
            continue
        tok, reprs, res = c["op"], c["operands"], c["result"]
        if OP_CLASS.get(tok, "math" if tok.startswith("math.") else "builtin") in drop_class:
            continue
        names = [f"p{i}" for i in range(len(reprs))]
        params = list(zip(names, reprs))
        name = f"c{n}"
        if tok == "range":
            lines = [f"    s = 0", f"    for i in {_traced('range', names, _expr('range', names), '__LINE__')}:",
                     "        s = s + 1", "    return s"]
            plain = ["    s = 0", f"    for i in range({', '.join(names)}):", "        s = s + 1", "    return s"]
            f = Fn(name, params, "Int", lines, plain, {1: "range"}, cls="range")
            f.calls = [tuple(v if isinstance(v, (bool, float)) else abs(v) % 7 for v in a)
                       for a in _pool_args(reprs, 3, n)]
        elif res == "Mixed":  # `and` / `or` of distinct reprs: a truth test only
            e = _expr(tok, names)
            lines = [f"    if {_traced(tok, names, e, '__LINE__')}:", "        return 1", "    return 0"]
            plain = [f"    if {e}:", "        return 1", "    return 0"]
            f = Fn(name, params, "Int", lines, plain, {0: tok}, cls="logic")
            f.calls = _pool_args(reprs, 4, n)
        else:
            e = _expr(tok, names)
            lines = [f"    t = {_traced(tok, names, e, '__LINE__')}", "    return t"]
            plain = [f"    t = {e}", "    return t"]
            f = Fn(name, params, res, lines, plain, {0: tok},
                   cls=OP_CLASS.get(tok, "math" if tok.startswith("math.") else "builtin"))
            f.calls = _pool_args(reprs, 6, n, small_rhs=tok in ("pow", "lshift", "rshift"))
            if tok in ("pow", "math.pow") and reprs != ["Int", "Int"]:
                f.calls += _pow_injections(tok, reprs)
        fns.append(f)
    return fns


def _pow_injections(tok: str, reprs: list[str]) -> list[tuple]:
    """V2.2: every non-tie D5p row of `pow_specials.json` whose operand forms match the cell."""
    def form(v: str):
        if v in ("True", "False"):
            return "Bool", v == "True"
        try:
            return "Int", int(v)
        except ValueError:
            return "Float", float(v)
    want_op = "pow" if tok == "pow" else "mpow"
    out = []
    for r in POW_SPECIALS:
        if r["op"] != want_op or r["tie"]:
            continue
        (rx, x), (ry, y) = form(r["x"]), form(r["y"])
        if [rx, ry] == reprs:
            out.append((x, y))
    return out


# ------------------------------------------------------------------------------------------- random
PICK_OPS = [t for t in BIN_SYM if t not in ("land", "lor")] + list(UN_SYM) + ["int", "float", "abs", "math.sqrt",
                                                                            "math.exp", "math.log", "math.sin",
                                                                            "math.floor", "math.pow", "math.atan2"]
ARITY = {**{k: 2 for k in BIN_SYM}, **{k: 1 for k in UN_SYM}, "int": 1, "float": 1, "abs": 1, "math.sqrt": 1,
         "math.exp": 1, "math.log": 1, "math.sin": 1, "math.floor": 1, "math.pow": 2, "math.atan2": 2}
EXC = ["ZeroDivisionError", "ValueError", "OverflowError", "Exception", None]


@st.composite
def program(draw, cells_index: dict, n_fns: int = FNS_PER_BATCH, drop_class: frozenset = frozenset()):
    fns = []
    for fi in range(n_fns):
        nparams = draw(st.integers(1, 3))
        params = [(f"p{i}", draw(st.sampled_from(["Int", "Float", "Bool"]))) for i in range(nparams)]
        env = dict(params)
        lines, plain, ops = [], [], {}
        temps = 0
        cls = "random"
        for _ in range(draw(st.integers(1, 5))):
            kind = draw(st.sampled_from(["op", "op", "op", "op", "try", "for"]))
            ok_ops = [t for t in PICK_OPS if OP_CLASS.get(t, "math" if t.startswith("math.") else "builtin") not in drop_class]
            tok = draw(st.sampled_from(ok_ops))
            opers, oreprs = [], []
            for oi in range(ARITY[tok]):
                if oi == 1 and tok in ("pow", "lshift", "rshift") and draw(st.booleans()):
                    v = draw(st.sampled_from(SMALL_EXP))
                    opers.append(f"({v})" if v < 0 else str(v))
                    oreprs.append("Int")
                    continue
                if oi == 1 and tok in ("pow", "lshift", "rshift"):
                    # a Float / Bool right operand only (an Int count from a param could be 2**62)
                    r = draw(st.sampled_from(["Float", "Bool"]))
                    cand = [nm for nm in sorted(env) if env[nm] == r]
                    if cand and draw(st.booleans()):
                        nm = draw(st.sampled_from(cand))
                        opers.append(nm)
                        oreprs.append(r)
                    else:
                        v = draw(st.sampled_from({"Float": LIT_FLOAT, "Bool": BOOL_POOL}[r]))
                        opers.append(_lit(r, v))
                        oreprs.append(r)
                    continue
                if env and draw(st.booleans()):
                    nm = draw(st.sampled_from(sorted(env)))
                    opers.append(nm)
                    oreprs.append(env[nm])
                else:
                    r = draw(st.sampled_from(["Int", "Float", "Bool"]))
                    v = draw(st.sampled_from({"Int": LIT_INT, "Float": LIT_FLOAT, "Bool": BOOL_POOL}[r]))
                    opers.append(_lit(r, v))
                    oreprs.append(r)
            row = cells_index.get(f"{tok}({','.join(oreprs)})")
            if row is None or row["kind"] != "cell" or row["result"] not in ANN:
                continue
            res = row["result"]
            t = f"t{temps}"
            temps += 1
            e = _expr(tok, opers)
            if kind == "op":
                ops[len(lines)] = tok
                lines.append(f"    {t} = {_traced(tok, opers, e, '__LINE__')}")
                plain.append(f"    {t} = {e}")
            elif kind == "try":
                exc = draw(st.sampled_from(EXC))
                h = f"except {exc}:" if exc else "except:"
                lit = _lit(res, {"Int": 0, "Float": 0.0, "Bool": False}[res])
                lines.append("    try:")
                plain.append("    try:")
                ops[len(lines)] = tok
                lines.append(f"        {t} = {_traced(tok, opers, e, '__LINE__')}")
                plain.append(f"        {t} = {e}")
                lines += [f"    {h}", f"        {t} = {lit}"]
                plain += [f"    {h}", f"        {t} = {lit}"]
                cls = "try"
            else:  # for-loop accumulator: t = t <op> i with an Int/Float accumulator
                if res not in ("Int", "Float") or tok not in ("add", "sub", "mul"):
                    continue
                k = draw(st.integers(0, 4))
                lit = _lit(res, {"Int": 1, "Float": 1.5}[res])
                lines += [f"    {t} = {lit}", f"    for i in range({k}):"]
                plain += [f"    {t} = {lit}", f"    for i in range({k}):"]
                ops[len(lines)] = tok
                lines.append(f"        {t} = {_traced(tok, [t, 'i'], f'{t} {BIN_SYM[tok]} i', '__LINE__')}")
                plain.append(f"        {t} = {t} {BIN_SYM[tok]} i")
            env[t] = res
        if not ops:
            continue
        ret_name = draw(st.sampled_from(sorted(env)))
        ret = env[ret_name] if draw(st.integers(0, 4)) else draw(st.sampled_from(["Int", "Float", "Bool"]))
        lines.append(f"    return {ret_name}")
        plain.append(f"    return {ret_name}")
        f = Fn(f"r{fi}", params, ret, lines, plain, ops, cls=cls)
        calls = []
        for _ in range(3):
            calls.append(tuple(draw(st.sampled_from(POOL[r])) if draw(st.booleans())
                               else draw({"Int": st.integers(-(2**63), 2**63 - 1),
                                          "Float": st.floats(allow_nan=True, allow_infinity=True, allow_subnormal=True),
                                          "Bool": st.booleans()}[r]) for _, r in params))
        # a deliberately mismatched-repr argument (the A4 guard's fallback), once per function
        mm = list(calls[0])
        i0 = 0
        mm[i0] = {"Int": True, "Float": 1, "Bool": 1}[params[i0][1]]
        calls.append(tuple(mm))
        f.calls = calls
        fns.append(f)
    return fns


# ------------------------------------------------------------------------------------------- tests
def _ledger_problems(rep: Report, cells: list[dict]) -> list[str]:
    exact = {c["id"] for c in cells if c["kind"] == "cell"}
    missing = sorted(exact - rep.hit)
    return [f"{len(missing)} exact cells never hit on WASM: {missing[:12]}"] if missing else []


def _floor_problems(rep: Report) -> list[str]:
    bad = []
    for cls, (adm, tot) in sorted(rep.admitted.items()):
        if tot and adm / tot < ADMISSION_FLOOR:
            bad.append(f"admission floor: class {cls} admitted {adm}/{tot} < {ADMISSION_FLOOR:.0%}")
    return bad


def directed_report(work: Path, *, drop_class=frozenset(), refuse_all=False, fault=None, pyths_bin=None,
                    comparator="clean", lanes=("direct", "glue", "pip")) -> tuple[Report, list[dict]]:
    cells = shipped_cells(pyths_bin)
    fns = directed_fns(cells, drop_class)
    rep = Report()
    for b in range(0, len(fns), 24):
        run_batch(fns[b:b + 24], work, f"d{b}", rep, pyths_bin=pyths_bin, fault=fault, comparator=comparator,
                  refuse_all=refuse_all, lanes=lanes)
    return rep, cells


@pytest.fixture(scope="module")
def clean_directed(tmp_path_factory):
    _req()
    return directed_report(tmp_path_factory.mktemp("pbt_dir"))


def test_directed_phase_cpython_or_licensed_loud(clean_directed):
    rep, cells = clean_directed
    assert rep.calls > 1000 and rep.ran_wasm > 800, (rep.calls, rep.ran_wasm)
    assert not rep.red, f"{len(rep.red)} RED; first:\n" + "\n\n".join(rep.red[:4])


def test_coverage_ledger_complete(clean_directed):
    rep, cells = clean_directed
    assert _ledger_problems(rep, cells) == []


def test_admission_floor(clean_directed):
    rep, _ = clean_directed
    assert _floor_problems(rep) == [], rep.admitted


def test_nc9_dropping_a_generator_class_reddens_the_ledger(tmp_path):
    _req()
    rep, cells = directed_report(tmp_path, drop_class=frozenset({"compare"}), lanes=("direct",))
    bad = _ledger_problems(rep, cells)
    assert bad and "eq(" in bad[0], f"NC9 must go RED on the compare cells: {bad}"


def test_nc10_refuse_everything_reddens_the_floor_not_the_property(tmp_path):
    _req()
    rep, _ = directed_report(tmp_path, refuse_all=True, lanes=("direct",))
    assert not rep.red, "the property itself stays green (a refusal is never wrong)"
    assert _floor_problems(rep), "NC10: the admission floor must go RED"


NC28_SRC = ("def s(a: int, b: int) -> int:\n    t = a + b\n    return t\n\n"
            "def d(a: int, b: int) -> float:\n    t = a / b\n    return t\n")


def test_nc28_the_licence_discriminates_on_cell_and_inputs(tmp_path):
    """The RUNTIME table override (a test-faults compiler) sends `2 + 3` to R and `3 / 2` to O: the
    clean comparator is RED on both (no declared kind's predicate holds there); the result-keyed
    comparator licenses `3 / 2` (a float CPython outcome) but not `2 + 3`; license-everything licenses
    both. The clean compiler is GREEN."""
    _req()
    tf = tf_pyths()
    s = Fn("s", [("a", "Int"), ("b", "Int")], "Int",
           [f"    t = {_traced('add', ['a', 'b'], 'a + b', '__LINE__')}", "    return t"], ["    t = a + b", "    return t"],
           {0: "add"}, [(2, 3)], cls="arith")
    d = Fn("d", [("a", "Int"), ("b", "Int")], "Float",
           [f"    t = {_traced('truediv', ['a', 'b'], 'a / b', '__LINE__')}", "    return t"], ["    t = a / b", "    return t"],
           {0: "truediv"}, [(3, 2)], cls="div")

    def reds(fault, comparator):
        rep = Report()
        run_batch([s, d], tmp_path / f"{fault}_{comparator}", "nc28", rep, pyths_bin=tf, fault=fault,
                  comparator=comparator, lanes=("direct",))
        return {r.split()[1].split("(")[0] for r in rep.red}

    assert reds(None, "clean") == set(), "the clean compiler is GREEN"
    assert reds("nc28_table_override", "clean") == {"s", "d"}, "NC28: the clean comparator is RED on both"
    assert reds("nc28_table_override", "result-keyed") == {"s"}, "the result-keyed mutant licenses 3 / 2"
    assert reds("nc28_table_override", "everything") == set(), "license-everything licenses both"


@pytest.fixture(scope="module")
def cells_index():
    _req()
    return {c["id"]: c for c in shipped_cells()}


_BATCH = {"n": 0}


# The gate profile does not SHRINK (a 24-call batch shrinks for minutes); a RED batch is saved whole
# under `_pbt_failures/` for promotion to a SPOT (V2.4).
@settings(max_examples=GATE_BATCHES, derandomize=True, deadline=None, phases=(Phase.explicit, Phase.generate),
          suppress_health_check=list(HealthCheck), database=None)
@given(data=st.data())
def test_random_programs_cpython_or_licensed_loud(data, cells_index, tmp_path_factory):
    fns = data.draw(program(cells_index))
    if not fns:
        return
    _BATCH["n"] += 1
    work = tmp_path_factory.mktemp(f"pbt_r{_BATCH['n']}")
    rep = run_batch(fns, work, "r", Report())
    if rep.red:
        out = REPO / "tests" / "pythscribe" / "_pbt_failures"
        out.mkdir(exist_ok=True)
        (out / f"batch_{_BATCH['n']}.txt").write_text("\n\n".join(rep.red), encoding="utf-8")
    assert not rep.red, "RED (program below):\n" + "\n\n".join(rep.red[:3])
    assert rep.mismatch_hits >= 1, "mismatch floor: no mismatched-repr call reached the A4 guard"
