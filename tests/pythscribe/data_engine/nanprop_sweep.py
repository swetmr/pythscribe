"""nanprop (owner Q-nanprop-1 = B, 2026-11-06; spine I-13 / IC-5 as amended): THE generated NaN-sign sweep.

The case space is GENERATED, never written from memory (cloud_rules "Edge sweep"):

  surface    CPython's float surface BY INTROSPECTION (`cpython_surface`, nanprop r4): every `ast` unary / binary /
             comparison / bool-op form, every `builtins` callable and every `math` callable that reaches a float
             dunder (a recorder object) or accepts float operands, with CPython's own arity and result type;
             CROSS-CHECKED (`surface_rows`) against the compiler's tables: `pyths op-table` (the codegen's
             `opcells::op_cell`, dumped by the shipped binary), `pythscribe/data/engine_ops.py::ENGINE_OPS` (drift-gated
             against `engine_ops.rs`), `numrepr_table.rs::BUILTINS`, `emit.rs::MATH_FUNCTIONS`, `crm/mod.rs::
             CRM_ROUTINES`. Every member of either is a classified row: BOTH, CPYTHON-ONLY (generated; its cells are
             what each lane does, mostly loud refusals) or COMPILER-ONLY (classified in `COMPILER_ONLY`)
  operands   GENERATED (nanprop r5, Codex r4 B2; `catalogue_floats` / `catalogue_ints`), never a hand list: the
             floats are each sign x each binary64 magnitude class read from `sys.float_info` / `math.ulp` (zero, the
             smallest and largest subnormal, the smallest normal, 0.5, 1.0, 1.5, 2.0, 2**53, 1e300, the max, inf)
             plus each sign x {the default quiet NaN, a quiet NaN with a payload}: 28 values (0.5, -0.5, 1.0, -1.0,
             1e300, -1e300 included); the ints are 0, +-1 and each sign of 2**k - 1, 2**k, 2**k + 1 for k = 53, 63
             (those past int64 and 10**(2*dig) are the bigints, scalar lanes only); True / False; on the scalar
             lanes also float SUBCLASS instances (`FloatSub` of each negative NaN, -0.0 and the smallest negative
             subnormal); the int / bool siblings of every unary op (never the float sign-bit path); nanprop r6: an
             int SUBCLASS and objects defining `__float__` / `__index__` / `__int__` / `__eq__` / `__hash__` (`OBJS`)
             through the unary siblings, `float(x)`, `math.fabs(x)`, `int(x)`, `not x`. Every op sees
             every catalogue value: a one-operand kernel over the whole catalogue, a two- / three-operand kernel over
             the COVERING cross (`_cover`: each position over the whole catalogue, the other positions over the
             generated partner set `partners`: each sign of the default NaN and of zero, 1.5 and -inf)
  paths      `Series.map(engine=wasm)`, `DataFrame.apply(axis=1, engine=wasm)`, polars `map_batches(wasm(f))` (float,
             int64 and bool columns), the server `@wasm` scalar path (wasmtime; Python floats and `np.float64`
             scalars), the NumPy ELEMENT lane `nparray` (`Array[float64, 1]` kernels on `numpy.ndarray`, the element
             returned and stored), the browser lane (the SAME artifact's `.glue.js` + `.wasm` under V8, every argument
             built from its exact bits by `sweep_judge`'s `callWire`, results recorded by its V8 observer), cold
             (`browser`) and after `WARM_CALLS` calls per kernel (`browserw`: V8's optimized tiers), the warm-call
             SHIM lanes (nanprop r6: the settleCall hosts, `shim` = `pythscribe/ffi/list_buffer.mjs`, `shimc` = the
             built Gradio chunk; the Streamlit path `decodeArgs` -> `call` -> `encodeReturn` -> `_decode_return`, every
             cell called `SHIM_CALLS` times; nanprop r7: on two ACCESS PATHS, `decodeArgs`'s record and the same
             arguments behind accessors that poison every second read (`shimg` / `shimcg`), and over the PARAMETER-TYPE
             axis of the decoder's own ABI table `ARG_WIRE_TYPES`: every scalar spec it accepts plus `list[T]` kernels
             with each catalogue value at every element position of lengths 1-3, a write-back kernel observing the
             caller's list after the call; `SHIM_MUTANTS` are the mutants each generated row set must kill), and the
             JS codegen lane (`pyths run`)
  observables  THE shared exact judge's (`tests/sweep_judge/`, nanprop r5): the OBSERVED qualified type (on V8 decoded
             from the representation, never from the declared return), `repr`, `str`, the exact f64 bits (sign and
             payload), `==` / hash, `is` identity against the arguments on the server and JS lanes, the missing-value
             kind; a raise's qualified type, FULL `str(e)` and FULL `repr(e.args)`; plus the result dtype on the
             engine lanes (an `x.dtype` extra). Every comparison is `sweep_judge.compare`: exact on every field

Every cell is classified against CPython 3.14.7 (the in-process oracle: the same expression on the same operands):

  EXACT        a non-NaN result or a raised exception: value, type, sign of zero (or the exception type, message, args)
  PROPAGATION  a NaN result with exactly one NaN operand class (or one NaN used twice): must match, sign included
  FRESH-RUNTIME  a NaN result from no NaN operand, computed from at least one RUNTIME value (`a - b` on (inf, inf),
               `x * 0.0` on inf): sign = the host CPU's default, as CPython's on the same host; pinned per arch AND
               gated equal to CPython on every lane (IC-5). Not the host CPU's: float `%` / `//` of an infinite
               dividend, whose NaN CPython takes from the C library's `fmod` (the Windows UCRT gives the dividend's
               sign, glibc the CPU's default); the engine's is the CPU's default on every host
               (`tests/pythscribe/_fmod_nan.py`, docs/known-limitations.md)
  FRESH-FOLDED a NaN result from LITERALS only (`math.inf - math.inf`): the optimizer may constant-fold it; on the
               server and browser artifacts binaryen `-Os` folds it to binaryen's own canonical +nan (`inf / inf`
               is not folded and follows the CPU); the engine lanes and the JS lane give the host CPU's NaN, as
               CPython; pinned per arch (IC-5, Q-nanprop-3)
  BOTH-NaN     two NaN operands of different sign: which one propagates is the CPU's rule; pinned per arch
  PENDING-CRM  a `math.*` / float `**` / `pow` row with a NaN input: the CORE-MATH canonicalizer (#534 R4) returns the
               canonical NaN; it flips in `cloud/nanprop-crm` (TRUST.md H1), so it is pinned, never a PASS or a bug
  (a `float(str)` cell, `float('-nan')` / `float(' -nan ')` / ..., is PROPAGATION: the owner contract names
  `float('-nan')`; the sign the string spells must survive)

A cell the engine REFUSES loudly (fallback="raise") is recorded as `refused`: a documented value-domain contract,
never compared as a value (and never counted as a PASS). A failing EXACT / PROPAGATION cell is either a bug (RED) or a
known RED pinned with its EXACT observation and a reason (`RED_REASONS`, nanprop r6: no family exemption); a NaN at any
depth of a container / complex result is a NaN result (`classify`).

A library of its gate `test_nanprop_sweep.py` (no `__main__` guard: the pip-suite gate collects the test, which
spawns the sweep). By hand, from this directory:

  python -c "import sys, nanprop_sweep as N; sys.exit(N.main())" run --out OBS.json [--paths ...] [--kernels RE]
  python -c "import sys, nanprop_sweep as N; sys.exit(N.main())" report OBS.json [--base MAIN.json]
         [--write-pins nanprop_pins_<arch>.json]

Env: PYTHSCRIBE_PYTHS (the ship binary), PYTHSCRIBE_CACHE (a JIT cache root), PYTHSCRIBE_TEST_FAULT (the paired
control `nan_canonicalization_on`), PYTHSCRIBE_NANPROP_SHIM (the shim lane's paired control: a mutant shim). Imports `pythscribe` from sys.path, so a main-vs-head run points PYTHONPATH at
the other checkout.
"""
from __future__ import annotations

import argparse
import importlib
import json
import math
import os
import platform
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "tests"))
import sweep_judge as J  # noqa: E402 -- THE shared exact sweep judge (nanprop r5)

class FloatSub(float):
    """The catalogue's float-SUBCLASS operand (cloud_rules "Edge sweep"): CPython's float operators on it return an
    exact `float`, an identity returns the subclass instance; the exact-type fallback must keep both."""


def _from_bits(bits: int) -> float:
    return struct.unpack(">d", struct.pack(">Q", bits))[0]


_QNAN = 0x7FF8000000000000
_SIGN = 0x8000000000000000
_PAYLOAD = 0xDEADBEEF  # a quiet-NaN payload (the low mantissa bits; the quiet bit stays set)


def catalogue_floats() -> list[tuple[str, float]]:
    """THE float operand catalogue (cloud_rules "Edge sweep"), GENERATED from the binary64 structure: each sign x each
    magnitude class (`sys.float_info` / `math.ulp`), then each sign x {the default quiet NaN, a payload NaN}. Names
    are `repr` (a NaN: `-nan`, `nan`, `-nan:deadbeef`, `nan:deadbeef`)."""
    fi = sys.float_info
    tiny = math.ulp(0.0)
    mags = [0.0, tiny, fi.min - tiny, fi.min, 0.5, 1.0, 1.5, 2.0, float(2 ** fi.mant_dig),
            10.0 ** (fi.max_10_exp - 8), fi.max, math.inf]
    out = []
    for payload in (0, _PAYLOAD):
        for sign in (_SIGN, 0):
            v = _from_bits(sign | _QNAN | payload)
            out.append((("-" if sign else "") + "nan" + (f":{payload:x}" if payload else ""), v))
    for m in mags:
        for sg in (-1.0, 1.0):
            v = math.copysign(m, sg)
            out.append((repr(v), v))
    return out


def catalogue_ints() -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    """(the int64 ints, the bigints): 0, +-1, each sign of 2**k - 1, 2**k, 2**k + 1 (k = 53: the float-exactness
    edge; k = 63: the int64 edge), and 10**(2 * float_info.dig) (a large bigint)."""
    vals = {0, 1, -1} | {sg * (2 ** k + d) for k in (53, 63) for d in (-1, 0, 1) for sg in (1, -1)}
    vals.add(10 ** (2 * sys.float_info.dig))
    ints = sorted(vals, key=lambda v: (abs(v), v))
    fits = [(repr(v), v) for v in ints if -2**63 <= v < 2**63]
    return fits, [(repr(v), v) for v in ints if not -2**63 <= v < 2**63]


FLOATS: list[tuple[str, float]] = catalogue_floats()
NNAN = FLOATS[0][1]
# the subclass instances: scalar lanes only (a pandas / polars float64 column cannot hold one; the V8 wire carries f64
# bits, so a JS caller cannot pass one either: the V8 and shim lanes record them `refused`, no wire): each negative NaN, -0.0 and the smallest
# negative subnormal (the values whose sign an exact-type fallback must keep)
SUBS: list[tuple[str, float]] = [("sub:" + n, FloatSub(v)) for n, v in FLOATS
                                 if math.copysign(1.0, v) < 0 and (math.isnan(v) or v == 0.0 or v == -math.ulp(0.0))]
INTS, BIGS = catalogue_ints()
BOOLS: list[tuple[str, bool]] = [(repr(b), b) for b in (True, False)]

# nanprop r6 (Opus r5 SHOULD-FIX 4; cloud_rules "Edge sweep" values): an int SUBCLASS instance and objects defining
# `__float__` / `__index__` / `__int__` / `__eq__` / `__hash__` (one `__float__` set to None, one returning a float
# subclass). ONE source, exec'd here (the oracle's classes) and pasted into the JS lane's program (`JS_PRELUDE`).
OBJ_CLASS_SRC = """
class IntSub(int):
    pass


class FloatTo:
    def __init__(self, v):
        self.v = v

    def __float__(self):
        return self.v


class IndexTo:
    def __init__(self, v):
        self.v = v

    def __index__(self):
        return self.v


class IntTo:
    def __init__(self, v):
        self.v = v

    def __int__(self):
        return self.v


class EqOnly:
    def __eq__(self, other):
        return True


class HashTo:
    def __init__(self, v):
        self.v = v

    def __eq__(self, other):
        return isinstance(other, HashTo) and other.v == self.v

    def __hash__(self):
        return self.v


class FloatNone:
    __float__ = None
"""
exec(OBJ_CLASS_SRC, globals())  # noqa: S102 -- the catalogue's classes (the same text runs on the JS lane)
OBJ_CLASSES = ("IntSub", "FloatTo", "IndexTo", "IntTo", "EqOnly", "HashTo", "FloatNone")
# (name = the constructor source, valid on both lanes: NNAN / PNAN / FloatSub exist in both namespaces)
_OBJ_SRCS = ["IntSub(-1)", "IntSub(0)", "IntSub(1)", "IntSub(-9223372036854775808)", "IntSub(9223372036854775808)",
             "FloatTo(NNAN)", "FloatTo(PNAN)", "FloatTo(-0.0)", "FloatTo(-5e-324)", "FloatTo(FloatSub(NNAN))",
             "IndexTo(-1)", "IndexTo(9007199254740993)", "IntTo(-1)", "EqOnly()", "HashTo(-1)", "FloatNone()"]
NNAN_ = math.copysign(math.nan, -1.0)
OBJS: list[tuple[str, object]] = [("obj:" + src, eval(src, {**globals(), "NNAN": NNAN_, "PNAN": math.nan}))  # noqa: S307
                                  for src in _OBJ_SRCS]
OBJ_OPS = [("neg", "-a"), ("pos", "+a"), ("abs", "abs(a)"), ("float", "float(a)"), ("fabs", "math.fabs(a)"),
           ("int", "int(a)"), ("not", "not a")]


def exotic(v) -> bool:
    """A catalogue value no engine column, V8 wire or argument wire can carry (a subclass / dunder object)."""
    return isinstance(v, FloatSub) or type(v).__name__ in OBJ_CLASSES


def operand_view(v):
    """A cell's operand as JSON (an object: the float its `__float__` gives, else its constructor's class name)."""
    if type(v).__name__ in OBJ_CLASSES and not isinstance(v, int):
        f = getattr(type(v), "__float__", None)
        if f is not None:
            r = f(v)
            if isinstance(r, float):
                return float(r)
        return type(v).__name__
    return v


def partners(cls: str, arity: int = 2) -> list[tuple[str, object]]:
    """The partner operands of a covering cross (`_cover`): for a float, each sign of the default NaN and of zero, the
    non-integer 1.5 and -inf (a ternary member: the NaNs and 1.5); for an int 0, -1 and the int64 max; both bools."""
    if cls == "float":
        keep = {"-nan", "nan", "1.5"} | (set() if arity > 2 else {"-0.0", "0.0", "-inf"})
        return [(n, v) for n, v in FLOATS if n in keep]
    if cls == "int":
        return [(n, v) for n, v in INTS if v in (0, -1, 2**63 - 1)]
    return list(BOOLS)


# the literal operands a K1 (one-parameter) kernel can carry: an engine kernel cannot spell a NaN literal
# (`math.nan` is refused as attribute access, `float("nan")` as a string literal), so the NaN operand is the column
# (1.0 / -1.0 / 1 / -1 are the identities a peephole optimizer targets: `x * 1.0`, `x * -1.0` -> `-x`, `x - 0.0`)
def _lits() -> list[tuple[str, str, str]]:
    """The literal operands (name, source spelling, class), GENERATED from the catalogue: each sign of the float
    zero, 0.5, 1.0, 2.0 and inf (the identities and halvings a peephole optimizer targets: `x * 1.0`, `x * -1.0` ->
    `-x`, `x - 0.0`, `x * 0.5`), and the ints 0, 1, -1."""
    out = []
    for n, v in FLOATS:
        if not math.isnan(v) and abs(v) in (0.0, 0.5, 1.0, 2.0, math.inf):
            out.append((n, n if math.isfinite(v) else ("-math.inf" if v < 0 else "math.inf"), "float"))
    out += [(n, n, "int") for n, v in INTS if abs(v) <= 1]
    return out


LITS: list[tuple[str, str, str]] = _lits()
LIT_VALUES = {n: (float(src.replace("math.", "")) if c == "float" else int(src)) for n, src, c in LITS}
# the constant-folding leg: a kernel body made of literals only (no NaN literal is admitted, so every NaN here is a
# FRESH one the compiler or binaryen may fold at build time), then each sibling op applied to it
FOLD_SRC = [("inf_m_inf", "(math.inf - math.inf)"), ("inf_t_0", "(math.inf * 0.0)"), ("0_t_ninf", "(0.0 * -math.inf)"),
            ("ninf_p_inf", "(-math.inf + math.inf)"), ("inf_d_inf", "(math.inf / math.inf)")]
# the composite leg: sign-bit ops (neg / abs) around and inside each float binary op, runtime operands only, so no
# folding happens and only a peephole rewrite (binaryen `-Os`: `abs(x / y)` -> `abs(x) / abs(y)`, `-(a - b)` ...) can
# change a sign
COMPOSITE = [("nego", "-({a} {op} {b})"), ("absa", "abs({a} {op} {b})"), ("nega", "(-{a}) {op} {b}"),
             ("negb", "{a} {op} (-{b})"), ("absab", "abs({a}) {op} abs({b})"), ("negab", "(-{a}) {op} (-{b})"),
             ("chain", "({a} {op} {b}) {op} {a}")]
# the operands the ARITHMETIC op of each composite form sees (the classifier judges those: `(-a) + b` with a = b =
# nan adds two NaNs of DIFFERENT sign, a CPU-rule BOTH-NaN cell, not a propagation)
_NEG, _ABS = (lambda v: -v), abs
COMPOSITE_XF = {"nega": (_NEG, None), "negb": (None, _NEG), "absab": (_ABS, _ABS), "negab": (_NEG, _NEG)}
FOLD_WRAP = [("id", "{}"), ("neg", "-{}"), ("abs", "abs({})"), ("t2", "{} * 2.0"), ("p1", "{} + 1.0"),
             ("m0", "{} - 0.0"), ("tm1", "{} * -1.0"), ("t1", "{} * 1.0"), ("tx", "{} * {}")]
# the str-to-float leg (owner contract: `float('-nan')` is a PROPAGATION guarantee): the spellings as a parameter
# (str column / str argument) and as a literal inside the kernel
STR_NANS = ["-nan", "nan", "+nan", "-NaN", " -nan "]
CMP = {"==", "!=", "<", "<=", ">", ">="}


# ------------------------------------------------------------------- the CPython surface, BY INTROSPECTION
# nanprop r4 (Codex r3 B1): the float surface is read from CPython itself, never from a list written here:
#   * the syntax: every `ast.unaryop` / `ast.operator` / `ast.cmpop` / `ast.boolop` node, spelled by `ast.unparse`,
#     evaluated on a recorder object (not a float) whose every `float.__dict__` dunder delegates to `float` and logs
#     its name: a member is a form that reaches a float dunder without TypeError;
#   * the builtins: every callable in `builtins` (except the interactive / IO ones below, which read stdin, start a
#     debugger or a pager, or print) called on the recorder as (f), (f, f) and (f, i): a member reaches a float dunder;
#   * `math`: every public callable called with (f), (f, f), (f, i), (f, f, f): a member does not raise TypeError.
# The arity and the result type of each member are CPython's (a normal operand, then a few others where it raises).
_PROBE_F, _PROBE_I = 1.5, 2
NOT_PROBED = frozenset({"input", "breakpoint", "help", "print", "exit", "quit", "copyright", "credits", "license"})
_FLOAT_DUNDERS = sorted(k for k, v in float.__dict__.items() if k.startswith("__") and callable(v)
                        and k not in ("__new__", "__getformat__", "__getnewargs__", "__init_subclass__"))


class _Rec:
    """The probe operand: not a float, every float dunder delegated to `float` and recorded."""
    hits: list = []

    def __init__(self, v: float):
        self.v = v


def _rec_method(name: str):
    def m(self, *args):
        _Rec.hits.append(name)
        return getattr(float, name)(self.v, *[a.v if isinstance(a, _Rec) else a for a in args])
    return m


for _n in _FLOAT_DUNDERS:
    setattr(_Rec, _n, _rec_method(_n))


def _probe(call):
    """(the float dunders reached) when `call` reaches one without TypeError, else None."""
    _Rec.hits = []
    try:
        call()
    except TypeError:
        return None
    except Exception:  # noqa: BLE001 -- ValueError / OverflowError / ...: the form exists for floats
        pass
    return list(_Rec.hits) or None


def _ret_of(fn, pat) -> str:
    """CPython's result type of a member on float operands (a normal value first; others where it raises)."""
    for fv in (_PROBE_F, 0.5, 2.0, -1.5):
        try:
            r = fn(*[fv if t == "float" else _PROBE_I for t in pat])
        except Exception:  # noqa: BLE001
            continue
        if isinstance(r, tuple):
            return "tuple[" + ", ".join(type(x).__name__ for x in r) + "]"
        return type(r).__name__
    return "float"


def cpython_surface() -> dict[str, dict]:
    """member key -> {via, expr (over params a, b, c), params (operand classes), ret}. Keys: `u-` / `u+` / `not` /
    `u~` (unary syntax), the binary / comparison / bool-op spelling (`+`, `<=`, `and`), `<builtin>/<arity>`,
    `math.<fn>/<arity>`."""
    import ast
    import builtins
    out: dict[str, dict] = {}
    nm = ast.Name
    for c in ast.unaryop.__subclasses__():
        expr = ast.unparse(ast.UnaryOp(c(), nm("a")))
        hit = _probe(lambda e=expr: eval(e, {}, {"a": _Rec(_PROBE_F)}))  # noqa: S307 -- the CPython probe
        if hit:
            key = expr.split()[0] if expr[0].isalpha() else "u" + expr[0]
            out[key] = {"via": hit[0], "expr": expr, "params": ("float",),
                        "ret": _ret_of(lambda a, e=expr: eval(e, {}, {"a": a}), ("float",))}  # noqa: S307
    nodes = ([ast.BinOp(nm("a"), c(), nm("b")) for c in ast.operator.__subclasses__()]
             + [ast.Compare(nm("a"), [c()], [nm("b")]) for c in ast.cmpop.__subclasses__()]
             + [ast.BoolOp(c(), [nm("a"), nm("b")]) for c in ast.boolop.__subclasses__()])
    for node in nodes:
        expr = ast.unparse(node)
        hit = _probe(lambda e=expr: eval(e, {}, {"a": _Rec(_PROBE_F), "b": _Rec(2.0)}))  # noqa: S307
        if hit:
            out[expr[2:-2]] = {"via": hit[0], "expr": expr, "params": ("float", "float"),
                               "ret": _ret_of(lambda a, b, e=expr: eval(e, {}, {"a": a, "b": b}),  # noqa: S307
                                              ("float", "float"))}
    for n in sorted(dir(builtins)):
        fn = getattr(builtins, n)
        if (n.startswith("_") or n in NOT_PROBED or not callable(fn)
                or (isinstance(fn, type) and issubclass(fn, BaseException))):
            continue
        for pat in (("float",), ("float", "float"), ("float", "int")):
            if pat == ("float", "int") and f"{n}/2" in out:
                continue
            hit = _probe(lambda fn=fn, pat=pat: fn(*[_Rec(_PROBE_F) if t == "float" else _PROBE_I for t in pat]))
            if hit:
                out[f"{n}/{len(pat)}"] = {"via": hit[0], "expr": f"{n}({', '.join('abc'[:len(pat)])})",
                                          "params": pat, "ret": _ret_of(fn, pat)}
    for n in sorted(dir(math)):
        fn = getattr(math, n)
        if n.startswith("_") or not callable(fn):
            continue
        for pat in (("float",), ("float", "float"), ("float", "int"), ("float", "float", "float")):
            if pat == ("float", "int") and f"math.{n}/2" in out:
                continue
            try:
                fn(*[_PROBE_F if t == "float" else _PROBE_I for t in pat])
            except TypeError:
                continue
            except Exception:  # noqa: BLE001 -- a domain error: the member exists
                pass
            out[f"math.{n}/{len(pat)}"] = {"via": f"math.{n}", "expr": f"math.{n}({', '.join('abc'[:len(pat)])})",
                                           "params": pat, "ret": _ret_of(fn, pat)}
    return out


# ----------------------------------------------------------------------------------------------- the op tables
def crm_routines() -> list[str]:
    src = (REPO / "crates/pyths_codegen_wasm/src/crm/mod.rs").read_text(encoding="utf-8")
    m = re.search(r"pub const CRM_ROUTINES: &\[&str\] = &\[(.*?)\];", src, re.S)
    assert m, "CRM_ROUTINES not found in crm/mod.rs"
    return re.findall(r'"([a-z0-9_]+)"', m.group(1))


def math_functions() -> list[tuple[str, int]]:
    """The codegen's `math.*` table (`emit.rs::MATH_FUNCTIONS`, name and arity)."""
    src = (REPO / "crates/pyths_codegen_wasm/src/emit.rs").read_text(encoding="utf-8")
    m = re.search(r"pub const MATH_FUNCTIONS: &\[\(&str, u32\)\] = &\[(.*?)\];", src, re.S)
    assert m, "MATH_FUNCTIONS not found in emit.rs"
    return [(n, int(a)) for n, a in re.findall(r'\("([a-z0-9_]+)",\s*(\d+)\)', m.group(1))]


def numrepr_builtins() -> list[tuple[str, int]]:
    """The codegen's builtin table (`numrepr_table.rs::BUILTINS`, one row per (name, arity))."""
    src = (REPO / "crates/pyths_codegen_wasm/src/numrepr_table.rs").read_text(encoding="utf-8")
    m = re.search(r"pub const BUILTINS: &\[\(&str, &\[usize\]\)\] = &\[(.*?)\];", src, re.S)
    assert m, "BUILTINS not found in numrepr_table.rs"
    return [(n, int(a)) for n, ar in re.findall(r'\("([a-z_]+)",\s*&\[([\d,\s]*)\]\)', m.group(1))
            for a in re.findall(r"\d+", ar)]


_ENGINE_UNARY_KEY = {"neg": "u-", "pos": "u+", "invert": "u~", "not": "not", "truth": "bool/1", "abs": "abs/1",
                     "float": "float/1", "int": "int/1"}


def compiler_surface(pyths: str) -> dict[str, list[str]]:
    """member key (as `cpython_surface`) -> the compiler tables that lower it with a float operand or a float result."""
    out: dict[str, list[str]] = {}
    for op, l, r in scalar_float_rows(pyths):
        key = op if r is not None else {"-": "u-", "+": "u+", "~": "u~"}.get(op, op)
        out.setdefault(key, []).append("op-table")
    for op, cls, _ret in engine_float_rows():
        key = _ENGINE_UNARY_KEY[op] if "," not in cls else op
        out.setdefault(key, []).append("ENGINE_OPS")
    for n, a in numrepr_builtins():
        out.setdefault(f"{n}/{a}", []).append("numrepr BUILTINS")
    for n, a in math_functions():
        out.setdefault(f"math.{n}/{a}", []).append("MATH_FUNCTIONS")
    cs = cpython_surface()
    for n in crm_routines():
        a = min((int(k.split("/")[1]) for k in cs if k.split("/")[0] == f"math.{n}"), default=1)
        out.setdefault(f"math.{n}/{a}", []).append("CRM_ROUTINES")
    return {k: sorted(set(v)) for k, v in out.items()}


# The compiler-table members that are NOT CPython float-surface members, each classified (a new one is RED until it
# is classified here; a stale one is RED too)
COMPILER_ONLY = {
    "len/1": "a container builtin (numrepr BUILTINS): no float operand",
    "range/1": "an int-range builtin: no float operand (CPython raises TypeError on a float)",
    "range/2": "an int-range builtin: no float operand",
    "range/3": "an int-range builtin: no float operand",
    "sum/1": "an iterable builtin: its float cases are the container sweeps', not a float operand",
    "sorted/1": "an iterable builtin: not a float operand",
}


def surface_rows(pyths: str, specs: list) -> list[dict]:
    """THE cross-check of the two surfaces: one row per member of either, classified BOTH / CPYTHON-ONLY /
    COMPILER-ONLY, with the generated kernels that exercise it."""
    cs, comp = cpython_surface(), compiler_surface(pyths)
    by_member: dict[str, list[str]] = {}
    for s in specs:
        if s.member:
            by_member.setdefault(s.member, []).append(s.name)
    rows = []
    for k in sorted(set(cs) | set(comp)):
        cls = "BOTH" if k in cs and k in comp else "CPYTHON-ONLY" if k in cs else "COMPILER-ONLY"
        rows.append({"member": k, "class": cls, "cpython": cs.get(k, {}).get("via"), "compiler": comp.get(k, []),
                     "reason": COMPILER_ONLY.get(k), "kernels": sorted(by_member.get(k, []))})
    return rows


def engine_float_rows() -> list[tuple[str, str, str]]:
    """(op, operand classes, result repr) of every ENGINE_OPS row touching a float. The engine-only maths rows
    (`math.*`, `round`, `min`, `max`) are not rows of this sweep: `engine_math_sweep.py` generates them over NaNs of
    both signs and with a payload, and judges the result bits (sign and payload included) against CPython."""
    from pythscribe.data.engine_ops import ENGINE_OPS
    return [(r[0], r[1], r[5]) for r in ENGINE_OPS
            if ("float" in r[1] or r[5] == "float") and not (r[0].startswith("math.") or r[0] in ("round", "min", "max"))]


def scalar_float_rows(pyths: str) -> list[tuple[str, str, str | None]]:
    """(op, l, r) of every `pyths op-table` row with a float operand, a lowering cell and number-only operands."""
    rows = []
    for d in op_table(pyths):
        if d["cell"] is None or "float" not in (d["l"], d["r"]):
            continue
        if any(c not in (None, "float", "int", "bool") for c in (d["l"], d["r"])):
            continue  # `and`/`or` with a str / list / container: not a float result (out of this sweep)
        rows.append((d["op"], d["l"], d["r"]))
    return sorted(set(rows), key=str)


# ------------------------------------------------------------------------------------------ expressions + oracle
def unary_expr(op: str, a: str) -> tuple[str, str]:
    """(expression, return annotation) of an engine unary row / scalar unary op on operand `a`."""
    return {"neg": (f"-{a}", "float"), "-": (f"-{a}", "float"), "pos": (f"+{a}", "float"),
            "+": (f"+{a}", "float"), "not": (f"not {a}", "bool"), "truth": (f"1 if {a} else 0", "int"),
            "abs": (f"abs({a})", "float"), "float": (f"float({a})", "float"), "int": (f"int({a})", "int"),
            "round": (f"round({a})", "int")}[op]


def binary_expr(op: str, a: str, b: str) -> tuple[str, str]:
    if op in CMP:
        return f"{a} {op} {b}", "bool"
    if op in ("min", "max"):
        return f"{op}({a}, {b})", "float"
    if op in ("and", "or"):
        return f"{a} {op} {b}", "float"
    return f"{a} {op} {b}", "float"


def _deep_has_nan(deep) -> bool:
    """CPython's result holds a NaN INSIDE a container or complex (the judge's `deep` structure, nanprop r6)."""
    if not isinstance(deep, str) or not deep.startswith("{"):
        return False

    def walk(n) -> bool:
        if isinstance(n, dict):
            for k in ("b", "re", "im"):
                b = n.get(k)
                if isinstance(b, str) and ":" not in b and len(b) == 16:
                    v = int(b, 16)
                    if (v >> 52) & 0x7FF == 0x7FF and v & ((1 << 52) - 1):
                        return True
            return any(walk(x) for k, x in n.items() if k in ("e", "kv", "s"))
        if isinstance(n, list):
            return any(walk(x) for x in n)
        return False
    return walk(json.loads(deep))


def classify(kind: str, operands: list, want: dict) -> str:
    """The class of a cell from its operands and CPython's own outcome (never from the lane under test). A NaN result
    is a top-level NaN or (nanprop r6) a NaN at any depth of a container / complex result (`divmod(-nan, 1.5)`)."""
    flat = [y for x in operands for y in (x if isinstance(x, (list, tuple)) else [x])]  # nanprop r7: list arguments
    nan_ops = [x for x in flat if isinstance(x, float) and math.isnan(x)]
    if kind == "crm" and nan_ops:
        return "PENDING-CRM"
    if want.get("kind") != "value" or (want.get("missing") != "NaN" and not _deep_has_nan(want.get("deep"))):
        return "EXACT"
    if kind == "str":
        return "PROPAGATION"  # `float('-nan')`: the sign the string spells is the operand's
    if not nan_ops:
        return "FRESH-FOLDED" if kind == "fold" else "FRESH-RUNTIME"
    if len({struct.pack("<d", x) for x in nan_ops}) > 1:
        return "BOTH-NaN"
    return "PROPAGATION"


REFUSAL_TYPES = ("WasmEngineRefusal", "ServerFfiError", "SandboxViolation", "PythscribeRefused")


def refusal_of(e: BaseException) -> str | None:
    """A LOUD refusal (a documented value-domain contract, never compared as a value): its reason, else None."""
    name = type(e).__name__
    if name in REFUSAL_TYPES or "Refus" in name:
        return f"{name}: {e}"
    return None


def observed(call, refs=None, extra=None) -> tuple[dict | None, str | None]:
    """(the shared judge's observation of `call()`, the refusal reason if it refused loudly)."""
    try:
        v = call()
    except Exception as e:  # noqa: BLE001 -- a raise / refusal IS the observation
        return J.observe_exception(e), refusal_of(e)
    return J.observe(v, refs=refs, extra=extra), None


def oracle(expr: str, params: list[str], args: list, refs: bool = False, dtype: bool = False) -> dict:
    """CPython 3.14.7's observation of `expr` on `args` (the shared judge's): identity asked against the arguments
    when `refs`; with `dtype`, the dtype pandas gives a Series of the result (the engine lanes' `x.dtype`)."""
    import warnings
    ns: dict = {"math": math}
    exec(f"def _o({', '.join(params)}):\n    return {expr}\n", ns)  # noqa: S102 -- the CPython oracle
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # NumPy's RuntimeWarning on an element `1 / 0.0` (the value is the oracle)
            v = ns["_o"](*args)
    except Exception as e:  # noqa: BLE001 -- the oracle's own exception IS the expected outcome
        return J.observe_exception(e)
    extra = None
    if dtype:
        import pandas as pd
        extra = {"dtype": str(pd.Series([v]).dtype)}
    return J.observe(v, refs=list(args) if refs else None, extra=extra)


def np_item(v):
    """OD4(a) (#493b): an element-derived result crosses as the Python scalar of the same kind (`.item()`)."""
    return v.item() if hasattr(v, "item") and type(v).__module__ == "numpy" else v


# ------------------------------------------------------------------------------------------------ kernel specs
class Spec:
    """One kernel: `name(params) -> ret: return expr`, its cells (operand tuples) and the op it exercises."""

    def __init__(self, name, op, form, kind, params, anns, expr, ret, cells, xf=None, member=None):
        self.name, self.op, self.form, self.kind = name, op, form, kind
        self.params, self.anns, self.expr, self.ret, self.cells = params, anns, expr, ret, cells
        self.xf = xf  # per-operand transform before the arithmetic op (composite forms), for `classify` only
        self.member = member  # the surface member (`cpython_surface` key) the kernel exercises, for the cross-check

    def seen(self, ops) -> list:
        if not self.xf:
            return list(ops)
        return [f(v) if f is not None and isinstance(v, float) else v for f, v in zip(self.xf, ops)]

    stmt: str | None = None  # nanprop r7: a statement run before the return (a list kernel that writes back)
    post: tuple = ()  # nanprop r7: the list parameters observed after the call (the caller's list, written back)

    def source(self, decorator: str = "") -> str:
        ps = ", ".join(f"{p}: {a}" if a else p for p, a in zip(self.params, self.anns))
        body = f"    {self.stmt}\n" if self.stmt else ""
        return f"{decorator}def {self.name}({ps}) -> {self.ret}:\n{body}    return {self.expr}\n\n\n"


def _vals(cls: str, scalar: bool = False):
    """The catalogue values of an operand class; `scalar` (the server / browser / JS lanes) adds the float SUBCLASS
    instances and the bigint, which no engine column can hold."""
    if scalar:
        return {"float": FLOATS + SUBS, "int": INTS + BIGS, "bool": BOOLS}[cls]
    return {"float": FLOATS, "int": INTS, "bool": BOOLS}[cls]


def op_kind(op: str) -> str:
    """The kind of a binary operator row, on every lane: a float `**` is computed by the correctly rounded `pow`
    routine (`crm`: its NaN results are the PENDING-CRM class), every other operator is plain arithmetic."""
    return "crm" if op == "**" else "arith"


def engine_sibling_rows() -> list[tuple[str, str, str]]:
    """(op, int|bool, result) of every ENGINE_OPS UNARY row over an int / bool operand whose op also has a float row:
    the int / bool siblings of the float sign-bit ops (CPython: `-True == -1`, `-0 == 0`, an int stays int), which
    must NOT take the float lowering (nanprop r4, Codex r3 B1)."""
    from pythscribe.data.engine_ops import ENGINE_OPS
    fl = {r[0] for r in engine_float_rows() if r[1] == "float"}
    return [(r[0], r[1], r[5]) for r in ENGINE_OPS if r[1] in ("int", "bool") and r[0] in fl]


def engine_k1_specs() -> list[Spec]:
    """Series.map / polars map_batches: unary rows over the column; binary rows as `x OP L` / `L OP x` (L a literal
    of the row's other operand class) and `x OP x` (one NaN used twice)."""
    out: list[Spec] = []
    seen = set()
    for op, cls, ret in engine_float_rows():
        parts = cls.split(",")
        if len(parts) == 1:
            if parts[0] != "float" and op != "float":
                continue
            if parts[0] != "float":
                continue  # float(int) / float(bool): no NaN can enter (the int column is covered by apply)
            key = ("u", op)
            if key in seen:
                continue
            seen.add(key)
            e, r = unary_expr(op, "x")
            out.append(Spec(f"u_{_ident(op)}", op, "u", "arith", ["x"], ["float"], e, r,
                            [((v,), (n,)) for n, v in FLOATS], member=_ENGINE_UNARY_KEY[op]))
            continue
        l, rr = parts
        for side, lit_cls in (("x,L", rr), ("L,x", l)):
            xcls = l if side == "x,L" else rr
            if xcls != "float":
                continue
            for ln, lsrc, lc in LITS:
                if lc != lit_cls:
                    continue
                key = (op, side, ln)
                if key in seen:
                    continue
                seen.add(key)
                e, r = binary_expr(op, "x", lsrc) if side == "x,L" else binary_expr(op, lsrc, "x")
                out.append(Spec(f"b_{_ident(op)}_{'xl' if side == 'x,L' else 'lx'}_{_ident(ln)}", op, side, op_kind(op),
                                ["x"], ["float"], e, r,
                                [(((v, LIT_VALUES[ln]) if side == "x,L" else (LIT_VALUES[ln], v)), (n,))
                                 for n, v in FLOATS], member=op))
        if cls == "float,float" and (op, "x,x") not in seen:
            seen.add((op, "x,x"))
            e, r = binary_expr(op, "x", "x")
            out.append(Spec(f"b_{_ident(op)}_xx", op, "x,x", op_kind(op), ["x"], ["float"], e, r,
                            [((v, v), (n,)) for n, v in FLOATS], member=op))
    for op in ("+", "-", "*", "/"):  # the composite leg on one column: b = x (one NaN seen twice) and b = 2.0
        for bn, bsrc in (("x", "x"), ("two", "2.0")):
            for cn, form in COMPOSITE:
                e = form.format(a="x", b=bsrc, op=op)
                xf = COMPOSITE_XF.get(cn)
                out.append(Spec(f"c_{_ident(op)}_{cn}_{bn}", f"{op}:{cn}", "x,x" if bn == "x" else "x,L", "arith",
                                ["x"], ["float"], e, "float",
                                [((v, v if bn == "x" else 2.0), (n,)) for n, v in FLOATS], xf=xf))
    for op, cls, ret in engine_sibling_rows():  # the int / bool siblings over an int64 / bool column
        e, r = unary_expr(op, "x")
        out.append(Spec(f"ui_{_ident(op)}_{cls[0]}", op, "u", "arith", ["x"], [cls], e, r,
                        [((v,), (n,)) for n, v in _vals(cls)], member=_ENGINE_UNARY_KEY[op]))
    return out + fold_specs("e", "x", "float") + str_specs("e", "x", "x")


def engine_k2_specs() -> list[Spec]:
    """DataFrame.apply(axis=1): every binary row over the full operand cross (a, b columns), unary rows over a."""
    out: list[Spec] = []
    seen = set()
    for op, cls, ret in engine_float_rows():
        parts = cls.split(",")
        if len(parts) == 1:
            if parts[0] != "float" or ("u", op) in seen:
                continue
            seen.add(("u", op))
            e, r = unary_expr(op, 'row["a"]')
            out.append(Spec(f"ru_{_ident(op)}", op, "u", "arith", ["row"], [None], e, r,
                            [((v,), (n,)) for n, v in FLOATS], member=_ENGINE_UNARY_KEY[op]))
            continue
        if (op, cls) in seen:
            continue
        seen.add((op, cls))
        l, rr = parts
        e, r = binary_expr(op, 'row["a"]', 'row["b"]')
        out.append(Spec(f"rb_{_ident(op)}_{l[0]}{rr[0]}", op, cls, op_kind(op), ["row"], [None], e, r,
                        _cover_classes((l, rr)), member=op))
    for op in ("+", "-", "*", "/"):  # the composite leg over the full a x b cross
        for cn, form in COMPOSITE:
            e = form.format(a='row["a"]', b='row["b"]', op=op)
            out.append(Spec(f"rc_{_ident(op)}_{cn}", f"{op}:{cn}", "float,float", "arith", ["row"], [None], e,
                            "float", _cover_classes(("float", "float")), xf=COMPOSITE_XF.get(cn)))
    for op, cls, ret in engine_sibling_rows():  # the int / bool siblings over an int64 / bool column
        e, r = unary_expr(op, 'row["a"]')
        out.append(Spec(f"rui_{_ident(op)}_{cls[0]}", op, "u", "arith", ["row"], [None], e, r,
                        [((v,), (n,)) for n, v in _vals(cls)], member=_ENGINE_UNARY_KEY[op]))
    return out + fold_specs("r", "row", None) + str_specs("r", "row", 'row["a"]', None)


def str_specs(prefix: str, param: str, use: str, ann: str | None = "str") -> list[Spec]:
    """`float(<str>)` over the NaN spellings: the str as the kernel's operand (a str column / argument), and as a
    literal inside the kernel (the operand is then a dummy float)."""
    out = [Spec(f"{prefix}_str_param", "float(str)", "u", "str", [param], [ann], f"float({use})", "float",
                [((v,), (repr(v),)) for v in STR_NANS])]
    for i, v in enumerate(STR_NANS):
        out.append(Spec(f"{prefix}_str_lit{i}", "float(str)", "const", "str", [param],
                        [None if ann is None else "float"], f"float({v!r})", "float", [((1.0,), ("1.0",))]))
    return out


def fold_specs(prefix: str, param: str, ann: str | None) -> list[Spec]:
    out = []
    for sn, src in FOLD_SRC:
        for wn, w in FOLD_WRAP:
            e = w.format(src, src) if w.count("{}") == 2 else w.format(src)
            out.append(Spec(f"{prefix}_fold_{sn}_{wn}", f"fold:{wn}", "const", "fold", [param], [ann],
                            e, "float", [((1.0,), ("1.0",))]))
    return out


def scalar_specs(pyths: str) -> list[Spec]:
    """The server @wasm / browser / JS lanes: every op-table float row over its full operand cross, the float
    builtins, and math.* (the CRM set + the f64-instruction members)."""
    out: list[Spec] = []
    rows = scalar_float_rows(pyths)
    seen = set()
    for op, l, r in rows:  # the literal-operand leg (binaryen peepholes see a constant operand)
        if r is None or op in ("**",):
            continue
        for side, xcls, lcls in (("x,L", l, r), ("L,x", r, l)):
            if xcls != "float" or lcls not in ("float", "int"):
                continue
            for ln, lsrc, lc in LITS:
                if lc != lcls or (op, side, ln) in seen:
                    continue
                seen.add((op, side, ln))
                e, ret = binary_expr(op, "a", lsrc) if side == "x,L" else binary_expr(op, lsrc, "a")
                out.append(Spec(f"s_l_{_ident(op)}_{'xl' if side == 'x,L' else 'lx'}_{_ident(ln)}", op, side, "arith",
                                ["a"], ["float"], e, ret, [((v,), (n,)) for n, v in FLOATS]))
    out += fold_specs("s", "a", "float") + str_specs("s", "a", "a")
    for op in ("+", "-", "*", "/"):  # the composite leg (every float arithmetic op the op table lowers to one f64 op)
        if not any(r[0] == op and r[1:] == ("float", "float") for r in rows):
            continue
        for cn, form in COMPOSITE:
            e = form.format(a="a", b="b", op=op)
            out.append(Spec(f"s_c_{_ident(op)}_{cn}", f"{op}:{cn}", "float,float", "arith", ["a", "b"],
                            ["float", "float"], e, "float", _cover_classes(("float", "float")),
                            xf=COMPOSITE_XF.get(cn)))
    # nanprop r6 (Opus r5 SHOULD-FIX 4): the subclass / dunder objects x the unary siblings, `float(x)`, `math.fabs(x)`,
    # `int(x)`, `not x`, each through a `float`- and an `int`-annotated parameter (the exact-type fallback must give
    # CPython's own outcome: `-F()` is `TypeError: bad operand type for unary -: 'FloatTo'`)
    for on, e in OBJ_OPS:
        for ann in ("float", "int"):
            ret = {"not": "bool", "int": "int", "float": "float", "fabs": "float"}.get(on, ann)
            out.append(Spec(f"s_o_{on}_{ann[0]}", {"neg": "-", "pos": "+"}.get(on, on), "u", "arith", ["a"], [ann], e,
                            ret, [((v,), (n,)) for n, v in OBJS]))
    for cn, e in (("negneg", "-(-a)"), ("absneg", "abs(-a)"), ("negabs", "-abs(a)"), ("posneg", "+(-a)")):
        out.append(Spec(f"s_c_u_{cn}", f"u:{cn}", "u", "arith", ["a"], ["float"], e, "float",
                        [((v,), (n,)) for n, v in FLOATS]))
    for op, l, r in rows:
        if r is None:
            uop = {"-": "neg", "+": "pos"}.get(op, op)
            e, ret = unary_expr(op if op != "not" else "not", "a")
            out.append(Spec(f"s_u_{_ident(uop)}", op, "u", "arith", ["a"], [l], e, ret,
                            [((v,), (n,)) for n, v in _vals(l, True)], member=_UNARY_KEY.get(op, op)))
            continue
        kind = op_kind(op)
        e, ret = binary_expr(op, "a", "b")
        out.append(Spec(f"s_b_{_ident(op)}_{l[0]}{r[0]}", op, f"{l},{r}", kind, ["a", "b"], [l, r], e, ret,
                        _cover_classes((l, r), True), member=op))
    for op, l in scalar_unary_siblings(pyths):  # the int / bool siblings of the float unary ops (nanprop r4)
        uop = {"-": "neg", "+": "pos"}.get(op, op)
        e, ret = unary_expr(op, "a")
        ret = "int" if uop in ("neg", "pos") else ret  # an int / bool operand: CPython's result is an int
        out.append(Spec(f"s_ui_{_ident(uop)}_{l[0]}", op, "u", "arith", ["a"], [l], e, ret,
                        [((v,), (n,)) for n, v in _vals(l, True)], member=_UNARY_KEY.get(op, op)))
    # the CPython surface by introspection: every builtin and `math.*` member (and any syntax member no op-table row
    # covers), each over the full catalogue cross of its operand classes, plus the int / bool siblings of each unary
    # member. A member the compiler does not lower is a CPYTHON-ONLY row whose cells are (expectedly) refusals.
    crm = set(crm_routines())
    cs = cpython_surface()
    covered = {s.member for s in out if s.member}
    for key, m in sorted(cs.items()):
        if key in covered:
            continue
        base, _, ar = key.partition("/")
        arities = sorted(int(k.partition("/")[2]) for k in cs if k.partition("/")[0] == base) if ar else []
        primary = not ar or int(ar) == arities[0]
        if base.startswith("math."):
            fn = base[5:]
            name, kind = f"s_m_{fn}" + ("" if primary else f"_{ar}"), "crm" if fn in crm else "math"
        elif ar:
            name, kind = f"s_f_{base}" + ("" if primary else f"_{ar}"), "crm" if base == "pow" else "arith"
        else:
            name, kind = f"s_x_{_ident(key)}", "crm" if key == "**" else "arith"
        params = list("abc"[:len(m["params"])])
        full = [FLOATS if len(params) == 3 else _vals(t, True) for t in m["params"]]
        part = [partners(t, len(params)) for t in m["params"]]
        if base == "hash":  # CPython's `hash(nan)` is the object's identity hash (3.10+), not a value: no NaN cell
            full, part = ([[(n, v) for n, v in vs if not (isinstance(v, float) and math.isnan(v))] for vs in ls]
                          for ls in (full, part))
        out.append(Spec(name, base if ar else key, ",".join(m["params"]) if len(params) > 1 else "u", kind, params,
                        list(m["params"]), m["expr"], m["ret"], _cover(full, part), member=key))
        if len(params) == 1:
            for cls in ("int", "bool"):
                out.append(Spec(f"{name}_{cls[0]}", base if ar else key, "u", kind, params, [cls], m["expr"],
                                _ret_of(eval(f"lambda a: {m['expr']}", {"math": math}), (cls,)),  # noqa: S307
                                [((v,), (n,)) for n, v in _vals(cls, True)], member=key))
    return out


_UNARY_KEY = {"-": "u-", "+": "u+", "~": "u~"}


def _cover(full: list[list[tuple[str, object]]], part: list[list[tuple[str, object]]] | None = None
           ) -> list[tuple[tuple, tuple]]:
    """THE covering cross (nanprop r5): every operand tuple with one position over its whole catalogue list (`full`)
    and the others over their partner lists (`part`), for each position in turn, deduplicated. So every op sees every
    catalogue value in every position, both orders, without the full n-ary product. One position: the catalogue."""
    import itertools
    part = part if part is not None else full
    seen: set = set()
    cells: list[tuple[tuple, tuple]] = []
    for i in range(len(full)):
        lists = [full[j] if j == i else part[j] for j in range(len(full))]
        for combo in itertools.product(*lists):
            names = tuple(n for n, _ in combo)
            if names not in seen:
                seen.add(names)
                cells.append((tuple(v for _, v in combo), names))
    return cells


def _cover_classes(classes, scalar: bool = False) -> list[tuple[tuple, tuple]]:
    """The covering cross over operand CLASSES (`float` / `int` / `bool`): the catalogue of each, its partners."""
    ar = len(classes)
    return _cover([_vals(c, scalar) for c in classes], [partners(c, ar) for c in classes])


_OP_TABLE: dict[str, list[dict]] = {}


def op_table(pyths: str) -> list[dict]:
    """Every `pyths op-table` row (the codegen's `opcells::op_cell`, dumped by the shipped binary)."""
    if pyths not in _OP_TABLE:
        out = subprocess.run([pyths, "op-table"], capture_output=True, text=True, check=True).stdout
        _OP_TABLE[pyths] = [json.loads(ln) for ln in out.splitlines() if ln.strip()]
    return _OP_TABLE[pyths]


def scalar_unary_siblings(pyths: str) -> list[tuple[str, str]]:
    """(op, int|bool) of every op-table UNARY row with a lowering cell over an int / bool operand whose op also
    lowers a float operand (`-True`, `-0`, `+False`, `not 3`)."""
    rows = op_table(pyths)
    fl = {d["op"] for d in rows if d["r"] is None and d["l"] == "float" and d["cell"] is not None}
    return sorted({(d["op"], d["l"]) for d in rows if d["r"] is None and d["l"] in ("int", "bool")
                   and d["cell"] is not None and d["op"] in fl})


def _ident(s: str) -> str:
    return {"+": "add", "-": "sub", "*": "mul", "/": "div", "//": "fdiv", "%": "mod", "**": "pow", "==": "eq",
            "!=": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge", "-0.0": "nz", "0.0": "z", "2.0": "two",
            "1.0": "one", "-1.0": "mone", "inf": "inf", "-inf": "ninf", "0": "i0", "1": "i1", "-1": "im1",
            "3": "i3"}.get(s, re.sub(r"\W", "_", s))


# ------------------------------------------------------------------------------------------------------ lanes
def _write_module(tmp: Path, mod: str, specs: list[Spec], decorator: str = "") -> object:
    src = "import math\n" + ("from pythscribe import wasm\n" if decorator else "") + "\n\n"
    src += "".join(s.source(decorator) for s in specs)
    (tmp / f"{mod}.py").write_text(src, encoding="utf-8")
    if str(tmp) not in sys.path:
        sys.path.insert(0, str(tmp))
    return importlib.import_module(mod)


def _cell(s: "Spec", ops, want: dict, got: dict | None, compiled: bool, refused: str | None, **more) -> dict:
    """One sweep cell: the kernel, the operands its arithmetic sees, CPython's observation, the lane's observation
    (both the shared judge's), whether it ran compiled, and the refusal reason of a loud refusal."""
    c = {"op": s.op, "form": s.form, "expr": s.expr, "kind": s.kind,
         "operands": [operand_view(v) for v in s.seen(list(ops))], "want": want,
         "got": got, "compiled": bool(compiled)}
    if refused is not None:
        c["refused"] = refused
    c.update(more)
    return c


def _ran_compiled(u, c0: int, f0: int, got: dict | None, refused: str | None) -> bool:
    """The cell ran in the kernel: a batch crossed, or (fallback="raise", so no CPython re-run exists) the kernel
    itself raised a Python exception; never a fallback, never a refusal."""
    if u.fallbacks - f0 != 0 or refused is not None:
        return False
    return (u.batch_crossings - c0) > 0 or (got or {}).get("kind") == "raise"


def run_engine_k1(tmp: Path, path: str, specs: list[Spec]) -> dict:
    import pandas as pd
    from pythscribe import wasm
    from pythscribe.data import engine as E
    pl = None
    if path == "polars":
        import polars as pl
    m = _write_module(tmp, f"np_k1_{path}", specs)
    res = {}
    for s in specs:
        fn = getattr(m, s.name)
        u = E.udf_for(fn, fallback="raise")
        for ops, names in s.cells:
            x = ops[0] if s.form in ("u", "x,L", "x,x", "const") else ops[1]
            cid = f"{path}|{s.name}|{'|'.join(names)}"
            is_s = isinstance(x, str)  # the `float(str)` leg: a str column
            col = "str" if is_s else (s.anns[0] if s.anns[0] in ("int", "bool") else "float")  # r4: int / bool column
            if path == "polars":  # the polars-native oracle: the SAME untyped `map_batches` over the CPython twin
                rd = {"float": pl.Float64, "bool": pl.Boolean, "int": pl.Int64}[s.ret]
                sch = {"x": {"str": pl.String, "int": pl.Int64, "bool": pl.Boolean, "float": pl.Float64}[col]}
                # polars 2.1 cannot infer the output dtype of a str-leg UDF (the engine's refusal is then swallowed
                # into "not able to infer the output type"): the str leg states it, on both sides
                kw = {"return_dtype": rd} if s.kind == "str" else {}

                def native(fn=fn, rd=rd, sch=sch, kw=kw):
                    wr = pl.DataFrame({"x": [x]}, schema=sch).select(pl.col("x").map_batches(
                        lambda col, fn=fn, rd=rd: col.map_elements(fn, return_dtype=rd), **kw)).to_series()
                    return wr
                try:
                    wr = native()
                    want = J.observe(wr.to_list()[0], extra={"dtype": str(wr.dtype)})
                except Exception as e:  # noqa: BLE001
                    want = J.observe_exception(e)
            else:  # map: CPython on the Python operand, the dtype pandas gives a Series of the result
                want = oracle(s.expr, ["x"], [x], dtype=True)
            c0, f0 = u.batch_crossings, u.fallbacks
            try:
                if path == "map":
                    r = pd.Series([x], dtype={"str": "str", "int": "int64", "bool": "bool", "float": "float64"}[col]).map(
                        fn, engine=wasm(fallback="raise"))
                else:
                    r = pl.DataFrame({"x": [x]}, schema=sch).select(
                        pl.col("x").map_batches(wasm(fn, fallback="raise"), **kw)).to_series()
                got, refused = J.observe(r.to_list()[0], extra={"dtype": str(r.dtype)}), None
            except Exception as e:  # noqa: BLE001 -- a raise / refusal IS the observation
                got, refused = J.observe_exception(e), refusal_of(e)
            res[cid] = _cell(s, ops, want, got, _ran_compiled(u, c0, f0, got, refused), refused)
    return res


def run_engine_k2(tmp: Path, specs: list[Spec]) -> dict:
    import pandas as pd
    from pythscribe import wasm
    from pythscribe.data import engine as E
    m = _write_module(tmp, "np_k2", specs)
    res = {}
    for s in specs:
        fn = getattr(m, s.name)
        u = E.udf_for(fn, fallback="raise")
        for ops, names in s.cells:
            cid = f"apply|{s.name}|{'|'.join(names)}"
            cols = {"a": [ops[0]]}
            if len(ops) == 2:
                cols["b"] = [ops[1]]
            df = pd.DataFrame(cols)
            try:
                wr = df.apply(fn, axis=1)
                want = J.observe(wr.to_list()[0], extra={"dtype": str(wr.dtype)})
            except Exception as e:  # noqa: BLE001
                want = J.observe_exception(e)
            c0, f0 = u.batch_crossings, u.fallbacks
            try:
                r = df.apply(fn, axis=1, engine=wasm(fallback="raise"))
                got, refused = J.observe(r.to_list()[0], extra={"dtype": str(r.dtype)}), None
            except Exception as e:  # noqa: BLE001
                got, refused = J.observe_exception(e), refusal_of(e)
            # the operands the UDF OBSERVES (D-1: a mixed int/float row is constructed as float64)
            raw = [float(v) if df.dtypes.iloc[i].kind == "f" else v for i, v in enumerate(ops)]
            # D-1 (spine non-goal "No NumPy-scalar semantics"): pandas hands the UDF NumPy scalars, so the pandas
            # oracle can differ from Python-float semantics (`np.float64(1) / 0.0` is inf, not ZeroDivisionError);
            # the engine computes Python semantics. Recorded beside the pandas oracle, judged in `verdict`.
            py = oracle(s.expr.replace('row["a"]', "a").replace('row["b"]', "b"), ["a", "b"][:len(raw)], raw)
            c = _cell(s, raw, want, got, _ran_compiled(u, c0, f0, got, refused), refused, want_py=py)
            res[cid] = c
    return res


def run_server(tmp: Path, specs: list[Spec]) -> tuple[dict, dict]:
    """The server `@wasm` scalar path (wasmtime). Identity is observed: the result `is` which argument, as in
    CPython (`+x is x` for an exact float, `max(a, b) is a`)."""
    from pythscribe import binding_of
    try:
        import numpy as np
    except ImportError:  # pragma: no cover -- the NumPy legs need NumPy (a pip-suite dependency)
        np = None
    m = _write_module(tmp, "np_srv", specs, decorator="@wasm\n")
    res, arts = {}, {}
    for s in specs:
        fn = getattr(m, s.name)
        b = binding_of(fn)
        try:
            b.ensure_compiled()
        except Exception:  # noqa: BLE001 -- recorded through b.mode below
            pass
        cells = [(ops, names, None) for ops, names in s.cells]
        if np is not None and s.anns and all(t == "float" for t in s.anns):
            # nanprop r4 (Codex r3 B1): `np.float64` SCALARS into the float parameters (every float-only kernel,
            # the plain-float cells): the NumPy oracle beside the Python one (D-1, judged in `verdict`)
            cells += [(tuple(np.float64(v) for v in ops), tuple("np:" + n for n in names), ops)
                      for ops, names in s.cells if not any(exotic(v) for v in ops)]
        for ops, names, py_ops in cells:
            cid = f"server|{s.name}|{'|'.join(names)}"
            want = oracle(s.expr, s.params, list(ops), refs=True)
            sv0, py0 = b.server_calls, b.python_calls
            got, refused = observed(lambda: fn(*ops), refs=list(ops))
            # the kernel ran on the server lane: a value counts one server call; a raise inside the kernel counts
            # none, but never a Python-body call either (the fallback marker)
            compiled = b.mode == "server" and b.python_calls == py0 and (b.server_calls - sv0 == 1
                                                                          or got.get("kind") == "raise")
            more = {}
            if py_ops is not None:
                more = {"want_py": oracle(s.expr, s.params, list(py_ops), refs=True), "np": "scalar"}
            res[cid] = _cell(s, py_ops or ops, want, got, compiled and refused is None, refused, **more)
        if b.mode == "server":
            arts[s.name] = True
    return res, arts



def array_specs(specs: list[Spec]) -> list[Spec]:
    """nanprop r4 (Codex r3 B1): the NumPy ELEMENT paths (#493b `Array[float64, 1]`, server lane): every float-only
    scalar kernel of arity <= 2 (the op-table rows, the builtins, `math.*`, the composite and unary-composite forms)
    with its operands read from the array (`a` -> `x[0]`, `b` -> `x[1]`), returned (`ar_`), and, for a float
    result, stored into an out array (`aw_`: the element store); the cells are the plain-float cells."""
    import ast
    out = []
    for s in specs:
        if (not s.anns or len(s.params) > 2 or any(t != "float" for t in s.anns) or s.kind not in ("arith", "crm", "math")
                or not s.name.startswith(("s_u_", "s_b_", "s_f_", "s_m_", "s_c_", "s_x_"))):
            continue
        tree = ast.parse(s.expr, mode="eval")

        class _Sub(ast.NodeTransformer):
            def visit_Name(self, n):  # noqa: N802
                if n.id in s.params:
                    return ast.Subscript(ast.Name("x"), ast.Constant(s.params.index(n.id)))
                return n
        e = ast.unparse(_Sub().visit(tree))
        cells = [(ops, names) for ops, names in s.cells if not any(exotic(v) for v in ops)]
        out.append(Spec("ar_" + s.name[2:], s.op, s.form, s.kind, ["x"], ["Array[float64, 1]"], e, s.ret, cells,
                        xf=s.xf, member=s.member))
        if s.ret == "float":
            out.append(Spec("aw_" + s.name[2:], s.op, s.form, s.kind, ["x", "out"],
                            ["Array[float64, 1]", "Array[float64, 1]"], e, "int", cells, xf=s.xf, member=s.member))
    return out


def run_server_arrays(tmp: Path, specs: list[Spec]) -> dict:
    """The NumPy element lane: each `ar_` / `aw_` kernel under `@wasm` called with `numpy.ndarray` arguments; the
    oracle is the kernel's Python body on copies (NumPy element semantics), its result crossed as the Python scalar
    (OD4(a)); an `aw_` cell observes the stored element (`out[0]`, its exact bits)."""
    import warnings

    import numpy as np
    from pythscribe import binding_of
    src = "from __future__ import annotations\nimport math\nfrom pythscribe import wasm\n\n\n"
    for s in specs:
        ps = ", ".join(f"{p}: {a}" for p, a in zip(s.params, s.anns))
        body = f"    out[0] = {s.expr}\n    return 0\n" if s.name.startswith("aw_") else f"    return {s.expr}\n"
        src += f"@wasm\ndef {s.name}({ps}) -> {s.ret}:\n{body}\n\n"
    (tmp / "np_arr.py").write_text(src, encoding="utf-8")
    if str(tmp) not in sys.path:
        sys.path.insert(0, str(tmp))
    m = importlib.import_module("np_arr")
    res = {}
    for s in specs:
        fn = getattr(m, s.name)
        b = binding_of(fn)
        try:
            b.ensure_compiled()
        except Exception:  # noqa: BLE001 -- recorded through b.mode below
            pass
        store = s.name.startswith("aw_")
        for ops, names in s.cells:
            cid = f"nparray|{s.name}|{'|'.join(names)}"  # the server lane, NumPy element arguments
            arr = np.array(list(ops) + [0.0] * (2 - len(ops)), dtype=np.float64)
            o_arr = np.zeros(1, dtype=np.float64)
            w_x, w_o = arr.copy(), o_arr.copy()
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    r = eval(s.expr, {"math": math}, {"x": w_x})  # noqa: S307 -- the NumPy-element oracle
                    if store:
                        w_o[0] = r
                want = J.observe(np_item(w_o[0]) if store else np_item(r))
            except Exception as e:  # noqa: BLE001
                want = J.observe_exception(e)
            sv0, py0 = b.server_calls, b.python_calls
            def call(fn=fn, arr=arr, o_arr=o_arr, store=store):
                r = fn(arr, o_arr) if store else fn(arr)
                return np_item(o_arr[0]) if store else r  # a store cell observes the stored element (its bits)
            got, refused = observed(call)
            compiled = b.mode == "server" and b.python_calls == py0 and (b.server_calls - sv0 == 1
                                                                          or got.get("kind") == "raise")
            res[cid] = _cell(s, ops, want, got, compiled and refused is None, refused,
                             np="store" if store else "element")
    return res


BROWSER_JS = r"""
import { pathToFileURL } from "node:url";
import { observe, observeError, callWire, emit } from %(observer)s;
const [,, plan] = process.argv;
const P = JSON.parse((await import("node:fs")).readFileSync(plan, "utf8"));
const out = {};
for (const k of P.kernels) {
  let mod;
  try { mod = await import(pathToFileURL(k.glue).href); }
  catch (e) { for (const c of k.cells) out[c.id] = { js: "import-error", message: String(e.message) }; continue; }
  // the WARM lane (nanprop r4): the kernel is first called P.warm times, so every cell runs in V8's optimized
  // tiers (a JIT tier is an access path: a real page calls a kernel many times)
  if (P.warm > 0 && k.cells.length) {
    for (let i = 0; i < P.warm; i++) { try { callWire(mod[k.fn], k.cells[0].args); } catch (e) { /* not observed */ } }
  }
  // every argument is built from its exact bits INLINE at the call (`callWire`; never a JS number array) and every
  // result recorded raw (`observe`: typeof, the float box, the f64 bits); the Python side decodes (`decode_v8`)
  for (const c of k.cells) {
    try { out[c.id] = observe(callWire(mod[k.fn], c.args)); } catch (e) { out[c.id] = observeError(e); }
  }
}
emit(out);  // R4-3: the recorder writes its records (never JSON.stringify)
"""


def _be_hex(x: float) -> str:
    return struct.pack(">d", float(x)).hex()


WARM_CALLS = 200


def _not_on_v8_wire(v) -> bool:
    """A value a JS caller cannot pass: a float SUBCLASS instance, an int subclass, a dunder object (the server / JS
    lanes' cells)."""
    return exotic(v)


def _wire(v) -> dict:
    if isinstance(v, bool):
        return {"t": "bool", "v": v}
    if isinstance(v, float):
        return {"t": "float", "b": _be_hex(v)}
    if isinstance(v, int):
        return {"t": "int", "v": str(v) if abs(v) > 2**53 else v}  # past 2**53: a BigInt (exact)
    return {"t": "str", "v": v}


# sweep18b A49: every kernel's glue is an ES module and its own WASM instance; node never unloads a module, so a
# single process importing all of them grows with the kernel count (684 kernels: 4.0 GB peak, past the gate's
# 3 GiB cap on the sweep -- V8 "Check failed: (result.ptr) != nullptr"). The lane runs them in chunks, one node
# process each; a kernel's cells (and its warm calls) stay in one process, and no cell is dropped or repeated.
BROWSER_CHUNK = 96


def browser_chunks(plan: dict, size: int = BROWSER_CHUNK) -> list[dict]:
    ks = plan["kernels"]
    return [dict(plan, kernels=ks[i:i + size]) for i in range(0, len(ks), size)] or [dict(plan, kernels=[])]


def run_browser(tmp: Path, specs: list[Spec], wasm_ok: dict, lane: str = "browser", warm: int = 0) -> dict:
    """The SAME artifact the server path compiled, under V8: its `.glue.js` imported by node (the glue's isNode
    branch reads the `.wasm`), each argument built from its exact bits by `sweep_judge`'s `callWire`, each result
    recorded by its V8 observer and decoded from the OBSERVED representation (`decode_v8`; never from `s.ret`)."""
    cache = Path(os.environ["PYTHSCRIBE_CACHE"])
    plan = {"kernels": [], "warm": warm}
    meta = {}
    res = {}
    for s in specs:
        globs = sorted(cache.rglob(f"__pythscribe__/{s.name}/{s.name}.glue.js"))
        cells = []
        for ops, names in s.cells:
            cid = f"{lane}|{s.name}|{'|'.join(names)}"
            if any(_not_on_v8_wire(v) for v in ops):  # nanprop r6: recorded, never a silent gap
                res[cid] = _cell(s, ops, oracle(s.expr, s.params, list(ops)), None, False, "no V8 wire for the value")
                continue
            if not globs:  # no artifact (the compiler refused the kernel): a refused cell, never a silent gap
                res[cid] = _cell(s, ops, oracle(s.expr, s.params, list(ops)), None, False, "no artifact")
                continue
            cells.append({"id": cid, "args": [_wire(v) for v in ops]})
            meta[cid] = (s, ops)
        if globs:
            plan["kernels"].append({"fn": s.name, "glue": str(globs[-1]), "cells": cells})
    (tmp / "browser_run.mjs").write_text(BROWSER_JS % {"observer": json.dumps(J.V8_OBSERVER.as_uri())},
                                         encoding="utf-8")
    raw = {}
    for n, part in enumerate(browser_chunks(plan)):  # sweep18b A49: one node process per chunk (the memory cap)
        (tmp / f"{lane}_plan_{n}.json").write_text(json.dumps(part), encoding="utf-8")
        p = subprocess.run(["node", str(tmp / "browser_run.mjs"), str(tmp / f"{lane}_plan_{n}.json")],
                           capture_output=True, text=True, timeout=1200)
        if p.returncode != 0:
            raise RuntimeError(f"browser lane failed (chunk {n}): {p.stderr[-2000:]}")
        raw.update(json.loads(p.stdout))
    for cid, (s, ops) in meta.items():
        rec = raw.get(cid, {"js": "missing"})
        refused = None
        if rec.get("js") == "import-error":
            refused = f"glue import: {rec.get('message')}"
        elif rec.get("js") == "error" and "Refus" in str(rec.get("name")):
            refused = f"{rec.get('name')}: {rec.get('message')}"
        got = J.decode_v8(rec)
        # a kernel the compiler kept off WASM runs the glue's JS twin: not this lane's subject (the js lane's)
        compiled = bool(wasm_ok.get(s.name)) and refused is None
        res[cid] = _cell(s, ops, oracle(s.expr, s.params, list(ops)), got, compiled, refused)
    return res


# nanprop r6 (Opus r5 BLOCKER 1 / SHOULD-FIX 1): THE warm-call SHIM lanes. The Streamlit component's path, line for
# line (`index.html::run`), through a settleCall host: the argument wires of the shipped codec
# (`pythscribe.gradio._encode_scalar`, the exact bits; NOT the server tab's admission `_tab_arg`, which keeps a
# non-finite float on the server: the shim is also a public JS entry, `browser_scalar.js`, `ffi.call`, so a NaN does
# reach it) -> the shim's `decodeArgs` -> `call(kernel, fn, types, record, {returnType})` -> `encodeReturn` -> the server's
# `_decode_return` for the DECLARED return (the wire is typed by it: the shipped contract). Each cell is called
# `SHIM_CALLS` times (V8 tiers the shim up within the first ~10 calls; the r5 witness flipped from call 5), and the
# cell's observation is the first call that differs from CPython's (else the first): a sign lost on any call is RED.
# Lanes: `shim` = `pythscribe/ffi/list_buffer.mjs` (the Gradio frontend's and Streamlit's copies are byte-identical,
# `test_shim_nan_record.py`), `shimc` = the BUILT Gradio chunk (`list_buffer-*.js`, its renamed exports mapped). A
# throw in the browser makes the server run the Python fallback: never a compiled value, recorded `refused`.
SHIM_CALLS = 8
# nanprop r7 (Codex r6 B1; cloud_rules "Edge sweep" access paths): each shim cell runs on TWO access paths of the
# caller's arguments. `rec` passes `decodeArgs`'s own result (the Streamlit path, line for line). `get` passes the
# same arguments behind ACCESSORS: each slot's first read returns the real argument, every later read a POISON value
# of the same type (another list / number / string). CPython evaluates each argument once, so the oracle is the same;
# a host that reads a slot twice computes with, marshals or writes back into the poison, and that is RED. A `get` cell
# runs on lane `<lane>g` (`shimg`, `shimcg`).
SHIM_PATHS = {"rec": "", "get": "g"}
SHIM_JS = r"""
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const [,, shimPath, names, plan] = process.argv;
const ns = await import(pathToFileURL(shimPath).href);
const ffi = Object.fromEntries(Object.entries(JSON.parse(names)).map(([k, v]) => [k, ns[v]]));
const P = JSON.parse(readFileSync(plan, "utf8"));
const poison = (t, v) => {
  if (t === "list[float]") return new Float64Array(v.length).fill(7.25);
  if (t === "list[int]") return new Array(v.length).fill(7);
  if (t === "float") return 7.25;
  if (t === "int") return typeof v === "bigint" ? 7n : 7;
  if (t === "bool") return !v;
  return "☃poison";
};
// the caller's arguments behind accessors (the shape decodeArgs returned: an Array on a pre-r6 shim, else a record)
const behindGetters = (a, types) => {
  const isArr = Array.isArray(a);
  const n = isArr ? a.length : a.n;
  const out = isArr ? new Array(n) : { n };
  for (let i = 0; i < n; i++) {
    const real = isArr ? a[i] : a["a" + i];
    let reads = 0;
    Object.defineProperty(out, isArr ? String(i) : "a" + i, {
      get() { reads++; return reads === 1 ? real : poison(types[i], real); }, enumerable: true, configurable: true });
  }
  return out;
};
const slot = (a, i) => (Array.isArray(a) ? a[i] : a["a" + i]);
const out = {};
for (const k of P.kernels) {
  let kernel;
  try { kernel = await ffi.instantiate(readFileSync(k.wasm)); }
  catch (e) { for (const c of k.cells) out[c.id] = Object.fromEntries(P.paths.map((p) => [p, [{ error: String(e && e.name) + ": " + String(e && e.message) }]])); continue; }
  for (const c of k.cells) {
    const per = {};
    for (const path of P.paths) {
      const seen = [];
      for (let i = 0; i < P.calls; i++) {
        try {
          const rec = ffi.decodeArgs(k.types, c.wires);
          const r = ffi.call(kernel, k.fn, k.types, path === "get" ? behindGetters(rec, k.types) : rec, { returnType: k.ret });
          const o = { wire: ffi.encodeReturn(k.ret, r.value) };
          // the caller's own list after the call (the in-place write-back), for a kernel that mutates one
          if (k.post.length) o.post = k.post.map((j) => ffi.encodeReturn(k.types[j], slot(rec, j)));
          seen.push(o);
        } catch (e) { seen.push({ error: String(e && e.name) + ": " + String(e && e.message) }); break; }
      }
      per[path] = seen;
    }
    out[c.id] = per;
  }
}
process.stdout.write(JSON.stringify(out));
"""
SHIM_EXPORTS = ("call", "decodeArgs", "encodeReturn", "instantiate")


def shim_hosts() -> dict[str, Path]:
    """{lane: the shipped settleCall host it drives}. `PYTHSCRIBE_NANPROP_SHIM` (the paired control only) replaces
    them with one mutant shim on the `shim` lane."""
    if os.environ.get("PYTHSCRIBE_NANPROP_SHIM"):
        return {"shim": Path(os.environ["PYTHSCRIBE_NANPROP_SHIM"])}
    import pythscribe  # the tree under test (PYTHONPATH): a main-vs-head run drives each tree's own shim and chunk
    pkg = Path(pythscribe.__file__).resolve().parent
    comp = pkg / "gradio" / "wasm_function" / "backend" / "gradio_wasmfunction" / "templates" / "component"
    chunk = sorted(comp.glob("list_buffer-*.js"))
    return {"shim": pkg / "ffi" / "list_buffer.mjs", **({"shimc": chunk[-1]} if chunk else {})}


def shim_export_names(path: Path) -> dict[str, str]:
    """{shim export: the name the module exports it under} (the built chunk renames: `export { call as n, ... }`)."""
    src = path.read_text(encoding="utf-8")
    m = re.search(r"export\s*\{([^}]*)\}\s*;?\s*$", src)
    if m is None:
        return {n: n for n in SHIM_EXPORTS}
    pairs = dict(re.findall(r"([\w$]+)\s+as\s+([\w$]+)", m.group(1)))
    return {n: pairs[n] for n in SHIM_EXPORTS}


# nanprop r7 (Codex r6 B2, RCA M7-2): THE parameter-type axis of the shim lanes is the decoder's own ABI table,
# `ARG_WIRE_TYPES` in the host (`decodeArgs` dispatches on it and refuses every other type), read from each host's
# shipped text (the built chunk does not export it). A host without the table (a pre-r7 tree, for main vs head) takes
# this generator's tree's table, the same decoder arms. Every accepted type must have a generator arm here.
_ABI_RE = re.compile(r"ARG_WIRE_TYPES\s*=\s*Object\.freeze\(\s*\{([^}]*)\}\s*\)")


def shim_abi(host: Path) -> dict[str, str | None]:
    """{accepted parameter type: its list element type, or None for a scalar}, from the host's `ARG_WIRE_TYPES`."""
    m = _ABI_RE.search(host.read_text(encoding="utf-8"))
    if m is None:
        own = REPO / "pythscribe" / "ffi" / "list_buffer.mjs"
        m = _ABI_RE.search(own.read_text(encoding="utf-8"))
        if m is None:
            raise RuntimeError(f"no ARG_WIRE_TYPES table in {host} or {own}")
    out: dict[str, str | None] = {}
    for k, v in re.findall(r'"([^"]+)"\s*:\s*("[^"]*"|null)', m.group(1)):
        out[k] = None if v == "null" else v.strip('"')
    if not out:
        raise RuntimeError(f"an empty ARG_WIRE_TYPES table in {host}")
    return out


# the list element positions and lengths: every position k of every length n in LIST_LENS (n > k); the element at k
# is each catalogue value of the element type, every other element one partner (each partner in turn)
LIST_LENS = (1, 2, 3)
# the list kernels, per element type: (form, expr template over `xs` and position {k}, a statement run first or None,
# the extra scalar parameter or None). `mut` writes the element back negated: its observation is (the return, the
# caller's list after the call), so a write-back that loses or flips a sign is RED.
LIST_FORMS = {
    "float": [("id", "xs[{k}]", None, None), ("neg", "-xs[{k}]", None, None), ("sq", "xs[{k}] * xs[{k}]", None, None),
              ("lnega", "(-a) + xs[{k}]", None, "float"), ("mut", "xs[{k}]", "xs[{k}] = -xs[{k}]", None)],
    "int": [("id", "xs[{k}]", None, None), ("neg", "-xs[{k}]", None, None), ("mut", "xs[{k}]", "xs[{k}] = -xs[{k}]", None)],
}
# the operands the arithmetic of a list form sees (`Spec.xf`, as COMPOSITE_XF): `(-a) + xs[k]` adds the NEGATED scalar,
# so `a = -nan` with `xs[k] = -nan` is two NaNs of different sign at the `+` (BOTH-NaN: which one comes back is the
# compiler's operand order and the CPU's rule, the documented two-NaN divergence), not one NaN used twice
LIST_XF = {"lnega": (None, _NEG)}


def list_cells(el: str, k: int, extra: str | None) -> list[tuple[tuple, tuple]]:
    """Each catalogue value of `el` at position k of every length n > k, the other positions one partner; with an
    extra scalar parameter, the list cells cross the scalar's partners and the scalar's catalogue crosses list
    partners (the covering cross, `_cover`, over the two parameters)."""
    vals = _vals(el, True) if el == "int" else FLOATS  # no float SUBCLASS element: the wire carries exact floats
    parts = partners(el)
    cells, seen = [], set()

    def add(xs: list, xn: list, rest=(), rn=()):
        names = ("[" + ",".join(xn) + "]",) + tuple(rn)
        if names not in seen:
            seen.add(names)
            cells.append(((xs,) + tuple(rest), names))
    for n in LIST_LENS:
        if n <= k:
            continue
        for vn, v in vals:
            for pn, p in (parts if n > 1 else [(None, None)]):
                xs = [v if j == k else p for j in range(n)]
                xn = [vn if j == k else pn for j in range(n)]
                if extra is None:
                    add(xs, xn)
                else:
                    for an, av in partners(extra):
                        add(xs, xn, (av,), (an,))
        if extra is not None:
            for an, av in _vals(extra):
                for pn, p in parts:
                    add([p] * n, [pn] * n, (av,), (an,))
    return cells


def list_specs(t: str, el: str) -> list[Spec]:
    if el not in LIST_FORMS:
        raise RuntimeError(f"no shim generator arm for the accepted list wire type {t} (element {el})")
    out = []
    for form, e, stmt, extra in LIST_FORMS[el]:
        for k in range(max(LIST_LENS)):
            params, anns = ["xs"] + (["a"] if extra else []), [t] + ([extra] if extra else [])
            sp = Spec(f"sl_{_ident(el)}_{form}_{k}", f"list:{form}", f"{t}" + (f",{extra}" if extra else ""),
                      "arith", params, anns, e.format(k=k), el, list_cells(el, k, extra), xf=LIST_XF.get(form))
            sp.stmt = None if stmt is None else stmt.format(k=k)
            sp.post = (0,) if stmt is not None else ()
            out.append(sp)
    return out


def shim_specs(scalar: list[Spec], abi: dict[str, str | None]) -> list[Spec]:
    """THE shim lanes' kernels: every scalar spec whose parameter types the decoder accepts, and the list kernels of
    every accepted list type. An accepted type with no generated kernel is an error (never a silent gap)."""
    out = [s for s in scalar if s.anns and all(a in abi and abi[a] is None for a in s.anns)]
    for t, el in sorted(abi.items()):
        if el is not None:
            out += list_specs(t, el)
    covered = {a for s in out for a in s.anns}
    missing = sorted(set(abi) - covered)
    if missing:
        raise RuntimeError(f"no shim generator arm for the accepted wire type(s) {missing}")
    return out


def oracle_post(s: Spec, ops: list) -> dict:
    """CPython's observation of a kernel that mutates a list argument: (the return, the list after the call)."""
    import copy
    ns: dict = {"math": math}
    exec(s.source(), ns)  # noqa: S102 -- the CPython oracle (the kernel's own source)
    args = copy.deepcopy(list(ops))
    try:
        r = ns[s.name](*args)
    except Exception as e:  # noqa: BLE001
        return J.observe_exception(e)
    return J.observe((r,) + tuple(args[j] for j in s.post))


def compile_specs(tmp: Path, specs: list[Spec], mod: str) -> dict:
    """Compile each kernel under `@wasm` (its artifact lands in the JIT cache, as the server lane's do): {name: True}
    for each that compiled to a server kernel."""
    from pythscribe import binding_of
    m = _write_module(tmp, mod, specs, decorator="@wasm\n")
    ok = {}
    for s in specs:
        b = binding_of(getattr(m, s.name))
        try:
            b.ensure_compiled()
        except Exception:  # noqa: BLE001 -- recorded through b.mode
            pass
        ok[s.name] = b.mode == "server"
    return ok


def run_shim(tmp: Path, specs: list[Spec], wasm_ok: dict, lane: str, host: Path, paths=tuple(SHIM_PATHS)) -> dict:
    from pythscribe.gradio import _decode_return, _encode_scalar
    cache = Path(os.environ["PYTHSCRIBE_CACHE"])
    plan = {"kernels": [], "calls": SHIM_CALLS, "paths": list(paths)}
    meta, res = {}, {}
    lanes = {p: lane + SHIM_PATHS[p] for p in paths}

    def wire(t, v, where):
        if t.startswith("list["):
            if type(v) is not list:
                raise TypeError(f"{where}: expected a list")
            return [_encode_scalar(t[5:-1], x, f"{where}[{j}]") for j, x in enumerate(v)]
        return _encode_scalar(t, v, where)
    for s in specs:
        wasm = sorted(cache.rglob(f"__pythscribe__/{s.name}/{s.name}.wasm"))
        post = getattr(s, "post", ())
        cells = []
        for ops, names in s.cells:
            key = f"{s.name}|{'|'.join(names)}"  # the plan's cell id: the kernel and its operands
            want = oracle_post(s, list(ops)) if post else oracle(s.expr, s.params, list(ops))
            if not wasm or not wasm_ok.get(s.name):
                for ln in lanes.values():
                    res[f"{ln}|{key}"] = _cell(s, ops, want, None, False, "no artifact")
                continue
            try:
                wires = [wire(t, v, f"argument {i} ({t})") for i, (t, v) in enumerate(zip(s.anns, ops))]
            except TypeError as e:  # not exactly the declared type (a subclass): no wire exists for it
                for ln in lanes.values():
                    res[f"{ln}|{key}"] = _cell(s, ops, want, None, False, f"no wire: {e}")
                continue
            cells.append({"id": key, "wires": wires})
            meta[key] = (s, ops, want)
        if cells:
            plan["kernels"].append({"fn": s.name, "wasm": str(wasm[-1]), "types": list(s.anns), "ret": s.ret,
                                    "post": list(post), "cells": cells})
    (tmp / f"{lane}_plan.json").write_text(json.dumps(plan), encoding="utf-8")
    (tmp / "shim_run.mjs").write_text(SHIM_JS, encoding="utf-8")
    p = subprocess.run(["node", str(tmp / "shim_run.mjs"), str(host), json.dumps(shim_export_names(host)),
                        str(tmp / f"{lane}_plan.json")], capture_output=True, text=True, timeout=2400)
    if p.returncode != 0:
        raise RuntimeError(f"{lane} lane failed: {p.stderr[-2000:]}")
    raw = json.loads(p.stdout)
    for key, (s, ops, want) in meta.items():
        post = getattr(s, "post", ())
        for path, ln in lanes.items():
            cid = f"{ln}|{key}"
            seen = (raw.get(key) or {}).get(path) or [{"error": "missing"}]
            err = next((o["error"] for o in seen if "error" in o), None)
            if err is not None:
                res[cid] = _cell(s, ops, want, None, False, f"browser throw (server fallback): {err[:200]}",
                                 calls=len(seen))
                continue
            obs = []
            for o in seen:
                try:
                    v = _decode_return(s.ret, o["wire"])
                    if post:
                        v = (v,) + tuple(_decode_return(s.anns[j], w) for j, w in zip(post, o["post"]))
                    obs.append(J.observe(v))
                except Exception as e:  # noqa: BLE001 -- a malformed wire: the server runs the fallback
                    obs.append(None)
                    err = f"wire: {type(e).__name__}: {e}"
            if err is not None:
                res[cid] = _cell(s, ops, want, None, False, err, calls=len(seen))
                continue
            bad = [i for i, o in enumerate(obs) if not J.equal(want, o)]
            got = obs[bad[0]] if bad else obs[0]
            distinct = len({json.dumps(o, sort_keys=True) for o in obs})  # 1: every call observed the same value
            res[cid] = _cell(s, ops, want, got, True, None, calls=len(obs), bad_calls=[i + 1 for i in bad],
                             distinct=distinct)
    return res


# nanprop r7 (cloud_rules "Edge sweep" step 5; REVIEW.md "A sweep proves its coverage by killing mutants"): THE
# mutants of the lines this round changed in the settleCall host (`pythscribe/ffi/list_buffer.mjs`), each a textual
# (anchor -> replacement) edit of the shipped shim. Each must turn at least one GENERATED shim-lane row RED
# (`test_nanprop_sweep.py::test_each_shim_mutant_is_killed_by_a_generated_row`; the table is `MUTANTS_nanprop.md`).
SHIM_MUTANTS = {
    "canon-list-nan": ("decodeArgs canonicalizes a decoded NaN list element",
                       'xs[k] = decodeScalarArg("float", w[k], `${where}[${k}]`);',
                       '{ const v = decodeScalarArg("float", w[k], `${where}[${k}]`); xs[k] = Number.isNaN(v) ? NaN : v; }'),
    "canon-scalar-nan": ("call's scalar marshal canonicalizes a float NaN",
                         'callArgs[__pyAKey(i)] = x;',
                         'callArgs[__pyAKey(i)] = Number.isNaN(x) ? NaN : x;'),
    "reread-arg": ("every use rereads the caller's slot (no snapshot record)",
                   'const arg = (i) => args[__pyAKey(i)];',
                   'const arg = (i) => (Array.isArray(argsIn) ? argsIn[i] : argsIn[__pyAKey(i)]);'),
    "writeback-sign": ("the in-place write-back flips each element's sign",
                       'if (a instanceof Float64Array || (a instanceof Int32Array && vals instanceof Int32Array)) {\n    a.set(vals);',
                       'if (a instanceof Float64Array || (a instanceof Int32Array && vals instanceof Int32Array)) {\n    a.set(vals.map((v) => -v));'),
    "record-array": ("the argument record is stored in a plain JS Array",
                     'const arg = (i) => args[__pyAKey(i)];',
                     'const argv = new Array(nArgs); for (let i = 0; i < nArgs; i++) argv[i] = args[__pyAKey(i)]; '
                     'const arg = (i) => argv[i];'),
    "list-reorder": ("decodeArgs stores a list's elements in reverse order",
                     'xs[k] = decodeScalarArg("float", w[k], `${where}[${k}]`);',
                     'xs[w.length - 1 - k] = decodeScalarArg("float", w[k], `${where}[${k}]`);'),
}
# the kernels a mutant run sweeps (the list kernels and the scalar NaN-witness kernels; every row is generated)
MUTANT_KERNELS = r"^(sl_.*|s_u_neg|s_c_u_negneg|s_c_add_nega|s_b_add_ff|s_b_mul_ff)$"


def shim_mutant(src: str, name: str) -> str:
    """The shipped shim's text with mutant `name` applied (its anchor must occur exactly once)."""
    _, a, b = SHIM_MUTANTS[name]
    if src.count(a) != 1:
        raise RuntimeError(f"mutant {name}: anchor occurs {src.count(a)} times (the changed line moved)")
    return src.replace(a, b)


def _js_lit(n: str, v) -> str:
    """The JS lane's spelling of an operand: a Python literal where one exists; a payload NaN (no literal, and no
    `struct` on the JS lane) through the shared judge's `js_lane_float(<bits>)`, an f64 from its exact bits."""
    if n.startswith("sub:"):
        return f"FloatSub({_js_lit(n[4:], float(v))})"
    if n.startswith("obj:"):
        return n[4:]
    if isinstance(v, float) and math.isnan(v):
        if n in ("-nan", "nan"):
            return {"-nan": "NNAN", "nan": "PNAN"}[n]
        return J.js_lane_float(_be_hex(v))  # nanprop r8: a direct call of the judge's alias, never an attribute call
    if isinstance(v, float) and math.isinf(v):
        return "float('-inf')" if v < 0 else "float('inf')"
    return repr(v)


# the classes the JS lane's observer names by identity (`sweep_judge.JS_LANE_SHOW`): the result types and every
# exception class CPython raises in this sweep, and the float subclass under its oracle-side qualified name
JS_TYPES = ["float", "int", "bool", "str", "complex", "tuple", "list", "dict", "set", "frozenset", "type(None)",
            "ZeroDivisionError", "OverflowError", "ValueError", "TypeError", "ArithmeticError"]
JS_PRELUDE = (["import json", "import math", "", "class FloatSub(float):", "    pass", ""]
              + OBJ_CLASS_SRC.strip("\n").splitlines() + ["", "",
               "NNAN = math.copysign(float('nan'), -1.0)", "PNAN = float('nan')",
               "_SJ_TYPES = {" + ", ".join(f"'builtins.{t if t != 'type(None)' else 'NoneType'}': {t}" for t in JS_TYPES)
               + f", {J.qualname(FloatSub)!r}: FloatSub"
               + "".join(f", {(__name__ + '.' + c)!r}: {c}" for c in OBJ_CLASSES) + "}", ""])


def _js_program(tmp: Path, specs: list[Spec], pyths: str, tag: str, only: set | None = None):
    lines = list(JS_PRELUDE) + J.JS_LANE_SHOW.strip("\n").splitlines() + [""]
    lines += [s.source().rstrip() + "\n" for s in specs]
    for s in specs:
        for ops, names in s.cells:
            cid = f"js|{s.name}|{'|'.join(names)}"
            if only is not None and cid not in only:
                continue
            lines.append(J.js_lane_call(cid, s.name, [_js_lit(n, v) for n, v in zip(names, ops)]))
    prog = tmp / f"np_js_lane{tag}.py"
    prog.write_text("\n".join(lines) + "\n", encoding="utf-8")
    env = os.environ.copy()
    env["NODE_OPTIONS"] = (env.get("NODE_OPTIONS", "") + f" --import {J.V8_OBSERVER.as_uri()}").strip()
    cov = os.environ.get("PYTHSCRIBE_NANPROP_JS_COVERAGE")
    if cov:
        # nanprop r10 (RCA R10 M10-1 (b) 4): the observer's V8 block coverage as the FULL sweep uses it, and a copy of
        # each executed script (`pyths run` deletes its bundle), read by `test_sweep_judge.observer_coverage`
        Path(cov).mkdir(parents=True, exist_ok=True)
        env["NODE_V8_COVERAGE"] = cov
        keep = tmp / "np_keep_script.mjs"
        keep.write_text('import { copyFileSync } from "node:fs";\n'
                        f'copyFileSync(process.argv[1], {json.dumps(cov)} + "/script-" + process.pid + ".mjs");\n',
                        encoding="utf-8")
        env["NODE_OPTIONS"] += f" --import {keep.as_uri()}"
    return subprocess.run([pyths, "run", str(prog)], capture_output=True, text=True, timeout=1200, cwd=tmp, env=env)


def _js_compile_error(p) -> bool:
    return p.returncode != 0 and "compile error" in p.stderr and not any(
        ln.startswith("js|") for ln in p.stdout.splitlines())


JS_UNCATCHABLE_ROUNDS = 400


def run_js(tmp: Path, specs: list[Spec], pyths: str) -> dict:
    """The JS codegen lane: generated programs (`pyths run`, node preloaded with `sweep_judge`'s V8 observer), each
    cell printed by the shared judge's in-program observer (`sweep_judge.JS_LANE_SHOW`) as `id TAB <json>`: the
    runtime's own `type()` / `repr` / `str` / `==` / `hash` / `is`, the raw V8 record of the value (its f64 bits and
    float box), or a raise's qualified type, full `str(e)` and full `repr(e.args)`; decoded by `decode_js_lane`. A kernel the JS compiler refuses at compile time (an unsupported
    `math.*` name: the whole program would not run) is split out, its cells recorded as `refused` with the error."""
    refused: dict[str, str] = {}
    live = list(specs)
    p = _js_program(tmp, live, pyths, "")
    rounds = 0
    while _js_compile_error(p) and live and rounds < 12:
        rounds += 1
        names = set(re.findall(r"`([\w.]+)`: PythScribe", p.stderr))
        hit = [s for s in live if any(re.search(rf"(?<![\w.]){re.escape(n)}\(", s.expr) for n in names)]
        if not hit:  # an error that names no attribute: isolate by halving
            lo, hi = live[: len(live) // 2], live[len(live) // 2:]
            hit = hi if not _js_compile_error(_js_program(tmp, lo, pyths, "_h")) else lo
            if len(hit) > 1:
                live_ok = [s for s in live if s not in hit]
                for s in hit:  # one kernel at a time inside the failing half
                    q = _js_program(tmp, [s], pyths, "_1")
                    if _js_compile_error(q):
                        refused[s.name] = q.stderr.strip().splitlines()[0][:200]
                    else:
                        live_ok.append(s)
                live = live_ok
                p = _js_program(tmp, live, pyths, "")
                continue
        err = {ln for ln in p.stderr.splitlines() if ln.startswith("error:")}
        for s in hit:
            refused[s.name] = next((e for e in sorted(err) if any(n in e and n in s.expr for n in names)),
                                   "compile error")[:200]
        live = [s for s in live if s not in hit]
        p = _js_program(tmp, live, pyths, "")
    # sweep18b A50: a LINC refusal (`PythscribeRefused`) is loud and UNCATCHABLE by design, so the cell that raises
    # one ends the shared program and every later cell would print nothing. The candidate is the first cell (in
    # program order) without output; node can drop the tail of its piped stdout when it dies, so the candidate is
    # run ALONE: if it refuses alone it is recorded refused with the refusal's own line, if it prints alone its line
    # is kept. The program then re-runs the cells still pending.
    got_lines: dict[str, str] = {}
    uncatchable: dict[str, str] = {}
    spec_of = {f"js|{s.name}|{'|'.join(names)}": s for s in live for _, names in s.cells}
    order = list(spec_of)

    def lines_of(proc) -> dict:
        return {ln.split("\t")[0]: ln for ln in proc.stdout.splitlines() if ln.startswith("js|")}
    for _ in range(JS_UNCATCHABLE_ROUNDS):
        got_lines.update(lines_of(p))
        if p.returncode == 0 or not re.search(r"^PythscribeRefused: ", p.stderr, re.M):
            break
        rest = [c for c in order if c not in got_lines and c not in uncatchable]
        if not rest:
            break
        q = _js_program(tmp, [spec_of[rest[0]]], pyths, "_1", only={rest[0]})
        got_lines.update(lines_of(q))
        if rest[0] not in got_lines:
            mq = re.search(r"^PythscribeRefused: (.*)$", q.stderr, re.M)
            uncatchable[rest[0]] = (f"PythscribeRefused: {mq.group(1)}" if mq else
                                    f"no output alone (rc {q.returncode}): {q.stderr[-160:]}")[:200]
        rest = [c for c in rest if c not in got_lines and c not in uncatchable]
        if not rest:
            break
        p = _js_program(tmp, live, pyths, "_r", only=set(rest))
    else:
        got_lines.update(lines_of(p))
    res = {}
    for s in specs:
        for ops, names in s.cells:
            cid = f"js|{s.name}|{'|'.join(names)}"
            ln = got_lines.get(cid)
            got, refused_r = None, None
            if s.name in refused:
                refused_r = f"compile: {refused[s.name]}"
            elif cid in uncatchable:
                refused_r = uncatchable[cid]
            elif ln is None:
                refused_r = f"no output (rc {p.returncode}): {p.stderr[-160:]}"
            else:
                got = J.decode_js_lane(ln.split("\t", 1)[1])
                if got["kind"] == "raise" and "Refus" in got["type"]:
                    refused_r = f"{got['type']}: {got['str']}"
            res[cid] = _cell(s, ops, oracle(s.expr, s.params, list(ops), refs=True), got, refused_r is None,
                             refused_r)
    return res


# --------------------------------------------------------------------------------------------- verdicts
def verdict(cell: dict) -> str:
    """`pass` / `fail` / `refused` / `contract` of one cell (got vs CPython), the comparison being the shared exact
    judge's (`sweep_judge.compare`: every field, no tolerance; nanprop r5)."""
    w, g = cell["want"], cell["got"]
    if cell.get("refused") is not None or not cell.get("compiled") or g is None:
        return "refused"  # a loud refusal, or a cell that did not run compiled: never a PASS
    if J.equal(w, g):
        return "pass"
    py = cell.get("want_py")
    if py is not None:
        # D-1 (spine non-goal "No NumPy-scalar semantics"): a NumPy scalar operand (pandas `apply`'s row values, an
        # `np.float64` argument) has NumPy semantics in the oracle (`np.float64(1) / 0.0` is inf, not
        # ZeroDivisionError; the result is an `np.float64`); the engine computes Python-float semantics. On `apply`
        # only a raise-vs-value difference is D-1 (the pre-r4 rule); on an `np.float64` argument any difference is.
        # The Python oracle carries no Series dtype, so the lane's `x.dtype` is not part of THIS question (it never
        # yields a pass: a D-1 cell is `contract`).
        if J.equal(py, {k: v for k, v in g.items() if k != "x.dtype"}) and (
                cell.get("np") == "scalar" or w.get("kind") != py.get("kind")):
            return "contract"
    return "fail"


def annotate(cells: dict) -> dict:
    for c in cells.values():
        c["class"] = classify(c["kind"], c["operands"], c["want"])
        c["verdict"] = verdict(c)
    return cells


def pin_view(c: dict) -> str:
    """The pinned part of a cell: the lane's whole observation (the shared judge's, as canonical JSON), or `refused`
    (a refusal pins its class only, never its message text)."""
    if c.get("refused") is not None or not c.get("compiled") or c.get("got") is None:
        return "refused"
    return json.dumps(c["got"], sort_keys=True)


PINNED_CLASSES = ("FRESH-RUNTIME", "FRESH-FOLDED", "BOTH-NaN", "PENDING-CRM")

# nanprop r6 (Opus r5 BLOCKER 2): NO inexact exemption. A known RED is an EXACT pinned observation: the full
# observation the shared judge produced for that cell, recorded with a REASON (a backlog entry). The gate compares the
# observation exactly (`resolve_pins` + `pin_diffs`), so the cell is RED if it changes in EITHER direction: another
# message, another sign, another type, or a pass. The reason is documentation: it never decides a verdict. `red_reason`
# only LABELS a failing cell when the pins are (re)written; a failing cell it cannot label refuses the write.
RED_REASONS = {
    "EXC-MESSAGE": "the exception type equals CPython's, the message / args do not: the V8 glue's `Error` "
                   "carries no `args` and its message starts with the class name (`ZeroDivisionError: ...`), the "
                   "JS lane's float `**` overflow message differs (backlog: the error channel's text)",
    "JS-EXC-CLASS": "the JS lane raises a JS Error NAMED after the Python class: `isinstance(e, ZeroDivisionError)` is "
                    "False and `type(e).__module__` / `__qualname__` are None (backlog)",
    "IDENTITY": "every observable equals CPython's but `is`: the JS lane's `is` on an unboxed number is value "
                "equality (`-x is x` True: 7690 cells at r5), the server FFI returns a new object (`+x is x`, `max(a, b) "
                "is a`, `a and b` in CPython) (backlog, Opus r5 SHOULD-FIX; not fixed here)",
    "I64-OVERFLOW": "an int result past int64 (`-(-2**63)`, `abs(-2**63)`, `int(-1.7976931348623157e+308)`): a LOUD "
                    "overflow refusal where CPython returns the bigint (polars' own UDF path cannot hold it either)",
    "GLUE-TWIN-MATH": "an int argument past int64 reroutes the browser call to the glue's JS twin, whose `math.*` is "
                      "unbound: `ReferenceError: math is not defined` (loud; backlog)",
    # nanprop r8: JS-NAN-MOD and JS-COMPLEX-NAN are RETRACTED. Each labelled ONE cell (`js|s_l_mod_xl__0_5|-nan`,
    # `js|s_f_complex|-nan`) whose `+nan` was the r7 judge's own observer losing the sign through a JS array literal
    # (Codex r7 B1, RCA_nanprop.md R8-B), not the runtime: with the fixed observer both read CPython's `fff8...` on
    # main AND head (the mod cell still differs on `is` only: IDENTITY). A stale label must not shelter a bug.
    "HOST-LIBM": "a float `**` / `math.*` cell computed by the correctly rounded routine whose value is the correctly "
                 "rounded double (checked against MPFR when the pin is written) where this host's C library, and so "
                 "CPython, returns a neighbouring double: the documented platform divergence of those functions "
                 "(docs/known-limitations.md, the engine's maths functions)",
    "JS-MATH": "the JS lane's `math.*`: domain / range errors, NaN signs and last-ulp results (`isclose`, `hypot`, "
               "`fmod`, `acosh`, `atanh`, `log1p`, `cosh`, `sinh`, `expm1`), `floor` / `ceil` / `trunc` of nan / +-inf "
               "returning a float (backlog)",
}


def red_reason(cid: str, c: dict) -> str | None:
    """The backlog REASON a failing cell is labelled with when the pins are written (never a verdict: the pin is the
    exact observation). None: no known reason, so the cell cannot be pinned."""
    lane, name = cid.split("|")[:2]
    w, g = c["want"], c["got"] or {}
    diff = J.compare(w, g)
    if w.get("kind") == "raise" and g.get("kind") == "raise" and w.get("type") == g.get("type"):
        return "EXC-MESSAGE"
    if lane == "js" and w.get("kind") == "raise" and g.get("kind") == "raise" and str(g.get("type")).startswith(
            "None.None|name=" + str(w.get("type")).rpartition(".")[2]):
        return "JS-EXC-CLASS"
    if diff == ["is"]:
        return "IDENTITY"
    if g.get("kind") == "raise" and ("i64 overflow inside the WASM kernel" in g.get("str", "")
                                     or "int result does not fit int64" in g.get("str", "")) and (
            w.get("type") == "builtins.int" or (lane == "polars" and w.get("type") == "builtins.OverflowError")):
        return "I64-OVERFLOW"
    if lane in ("browser", "browserw") and g.get("type") == "builtins.ReferenceError" \
            and g.get("str") == "math is not defined":
        return "GLUE-TWIN-MATH"
    if lane == "js" and name.startswith("s_m_"):
        return "JS-MATH"
    if c.get("kind") == "crm" and _correctly_rounded_where_cpython_is_not(c):
        return "HOST-LIBM"
    return None


def _correctly_rounded_where_cpython_is_not(c: dict) -> bool:
    """Both sides returned a float, they differ, and the lane's value is the correctly rounded double of the cell's
    operation over its operands (MPFR, `engine_math_sweep.reference`: independent of both sides)."""
    w, g = c["want"], c["got"] or {}
    if not (w.get("kind") == g.get("kind") == "value" and w.get("type") == g.get("type") == "builtins.float"):
        return False
    if w.get("bits") == g.get("bits") or J.compare(dict(w, bits=g["bits"], repr=g["repr"], str=g["str"],
                                                       hash=g["hash"]), g):
        return False  # equal, or some observable other than the value itself differs
    import engine_math_sweep as M

    op = c.get("op")
    if op not in M._MPFR or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in c["operands"]):
        return False
    ref = M.reference(op, tuple(c["operands"]))
    return ref is not None and struct.pack(">d", ref).hex() == g["bits"]


def _obs_key(view: str) -> str:
    import hashlib
    return hashlib.sha256(view.encode("utf-8")).hexdigest()[:16]


def pins_of(cells: dict) -> dict:
    """THE pin document of a run (observations interned by content hash, each stored once):
      pins          every FRESH-RUNTIME / FRESH-FOLDED / BOTH-NaN / PENDING-CRM cell -> its observation key, or `refused`
      non_pass      every EXACT / PROPAGATION cell that is not a pass -> `refused` (a loud refusal), `contract` (a D-1
                    NumPy-scalar cell), or {"fail": <its observation key>, "reason": <a RED_REASONS key>} (a known RED,
                    pinned EXACTLY)
      observations  {key: the observation, canonical JSON}; reasons: RED_REASONS.
    Raises ValueError naming every failing cell `red_reason` cannot label (a new RED is never pinned silently)."""
    obs: dict[str, str] = {}

    def key(view: str) -> str:
        if view == "refused":
            return view
        k = _obs_key(view)
        obs[k] = view
        return k
    pins = {cid: key(pin_view(c)) for cid, c in sorted(cells.items()) if c["class"] in PINNED_CLASSES}
    non_pass, unlabelled = {}, []
    for cid, c in sorted(cells.items()):
        if c["class"] in PINNED_CLASSES or c["verdict"] == "pass":
            continue
        if c["verdict"] != "fail":
            non_pass[cid] = c["verdict"]
            continue
        r = red_reason(cid, c)
        if r is None:
            unlabelled.append(cid)
        non_pass[cid] = {"fail": key(pin_view(c)), "reason": r}
    if unlabelled:
        raise ValueError(f"{len(unlabelled)} failing cells have no known reason (fix them, or add a reason): "
                         + ", ".join(unlabelled[:20]))
    return {"pins": pins, "non_pass": non_pass, "observations": dict(sorted(obs.items())), "reasons": RED_REASONS}


def resolve_pins(doc: dict) -> dict:
    """{"pins": {cid: view}, "non_pass": {cid: view}} with every observation key replaced by the observation itself
    (a failing cell's view is `fail:` + its observation; its reason is documentation and not part of the view)."""
    o = doc.get("observations", {})
    out = {"pins": {cid: (v if v == "refused" else o[v]) for cid, v in doc["pins"].items()}, "non_pass": {}}
    for cid, v in doc["non_pass"].items():
        out["non_pass"][cid] = "fail:" + o[v["fail"]] if isinstance(v, dict) else v
    return out


def pin_diffs(want_doc: dict, got_doc: dict) -> dict:
    """{part: {cid: (pinned view, observed view)}} of every cell whose resolved view differs (a missing cell is None):
    the exact comparison of the pins, in either direction."""
    w, g = resolve_pins(want_doc), resolve_pins(got_doc)
    return {part: {k: (w[part].get(k), g[part].get(k)) for k in sorted(set(w[part]) | set(g[part]))
                   if w[part].get(k) != g[part].get(k)} for part in ("pins", "non_pass")}


def summary(cells: dict) -> dict:
    out: dict = {}
    for cid, c in cells.items():
        lane = cid.split("|")[0]
        k = out.setdefault(lane, {}).setdefault(c["class"], {"pass": 0, "fail": 0, "refused": 0, "contract": 0})
        k[c["verdict"]] += 1
    return out


def write_result(path: Path | str, doc: dict) -> None:
    """The run's document, written piece by piece: `json.dumps` first builds every piece, the joined text and (on
    write) its encoded copy in memory, on top of the cells, and the sweep runs under the test's memory cap."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=0, sort_keys=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--out", required=True)
    r.add_argument("--paths", default="map,apply,polars,server,browser,browserw,shim,shimc,shimg,shimcg,js")
    r.add_argument("--kernels", default="", help="a regex on kernel names (the paired controls run a subset)")
    rp = sub.add_parser("report")
    rp.add_argument("obs")
    rp.add_argument("--base")
    rp.add_argument("--pins")
    rp.add_argument("--write-pins")
    a = ap.parse_args()
    if a.cmd == "run":
        pyths = os.environ["PYTHSCRIBE_PYTHS"]
        paths = a.paths.split(",")
        cells: dict = {}
        keep = re.compile(a.kernels) if a.kernels else None

        def pick(specs: list[Spec]) -> list[Spec]:
            return [x for x in specs if keep is None or keep.search(x.name)]
        with tempfile.TemporaryDirectory(prefix="nanprop_") as td:
            tmp = Path(td)
            os.environ.setdefault("PYTHSCRIBE_CACHE", str(tmp / "jit"))
            k1 = pick(engine_k1_specs())
            for p in ("map", "polars"):
                if p in paths:
                    cells.update(run_engine_k1(tmp, p, k1))
            if "apply" in paths:
                cells.update(run_engine_k2(tmp, pick(engine_k2_specs())))
            all_sc = scalar_specs(pyths)
            sc = pick(all_sc)
            shim_lanes = {ln + g for ln in ("shim", "shimc") for g in SHIM_PATHS.values()}
            if {"server", "browser", "browserw"} & set(paths) or shim_lanes & set(paths):
                srv, wasm_ok = run_server(tmp, sc)
                if "server" in paths:
                    cells.update(srv)
                    cells.update(run_server_arrays(tmp, pick(array_specs(all_sc))))
                if "browser" in paths:
                    cells.update(run_browser(tmp, sc, wasm_ok))
                if "browserw" in paths:  # the same artifacts, every kernel warmed up first (V8's optimized tiers)
                    cells.update(run_browser(tmp, sc, wasm_ok, lane="browserw", warm=WARM_CALLS))
                for lane, host in shim_hosts().items():  # nanprop r6: the settleCall hosts, every cell warm-called
                    want_paths = tuple(p for p, g in SHIM_PATHS.items() if lane + g in paths)
                    if want_paths:
                        # nanprop r7: the parameter-type axis from the host's decoder table (`shim_abi`)
                        specs = pick(shim_specs(all_sc, shim_abi(host)))
                        lists = [x for x in specs if x.name.startswith("sl_")]
                        ok = dict(wasm_ok, **compile_specs(tmp, lists, f"np_shim_{lane}")) if lists else wasm_ok
                        cells.update(run_shim(tmp, [x for x in specs if x.name.startswith("sl_") or x in sc], ok,
                                              lane, host, want_paths))
            if "js" in paths:
                cells.update(run_js(tmp, sc, pyths))
        annotate(cells)
        every = engine_k1_specs() + engine_k2_specs() + all_sc + array_specs(all_sc)
        doc = {"arch": platform.machine(), "python": sys.version.split()[0],
               "fault": os.environ.get("PYTHSCRIBE_TEST_FAULT") or None, "cells": cells,
               "summary": summary(cells), "surface": surface_rows(pyths, every)}
        write_result(a.out, doc)
        print(json.dumps(doc["summary"], sort_keys=True))
        return 0
    doc = json.loads(Path(a.obs).read_text(encoding="utf-8"))
    cells = doc["cells"]
    print(f"arch={doc['arch']} fault={doc['fault']} cells={len(cells)}")
    for lane, cl in sorted(doc["summary"].items()):
        print(f"  {lane:8s} " + "  ".join(f"{k}={v['pass']}/{v['fail']}/{v['refused']}/{v['contract']}"
                                    for k, v in sorted(cl.items())) + "   (class=pass/fail/refused/contract)")
    if a.write_pins:
        pins = {"arch": doc["arch"], "python": doc["python"], **pins_of(cells)}
        Path(a.write_pins).write_text(json.dumps(pins, indent=0, sort_keys=True) + "\n", encoding="utf-8",
                                      newline="\n")  # the same bytes on every host (a committed file)
        from collections import Counter
        reds = Counter(v["reason"] for v in pins["non_pass"].values() if isinstance(v, dict))
        print(f"wrote {len(pins['pins'])} pins, {len(pins['non_pass'])} non-pass verdicts "
              f"({sum(reds.values())} exact known reds: {json.dumps(dict(sorted(reds.items())))}), "
              f"{len(pins['observations'])} distinct observations")
    if a.base:
        base = json.loads(Path(a.base).read_text(encoding="utf-8"))["cells"]
        changed = [(cid, base[cid], cells[cid]) for cid in sorted(cells) if cid in base
                   and pin_view(base[cid]) != pin_view(cells[cid])]
        print(f"changed vs base: {len(changed)} (only-base {len(set(base) - set(cells))}, "
              f"only-head {len(set(cells) - set(base))})")
        from collections import Counter
        tally = Counter((c["class"], b["verdict"], c["verdict"]) for _, b, c in changed)
        for (cl, vb, vh), n in sorted(tally.items()):
            print(f"  {cl:12s} {vb:8s} -> {vh:8s} {n}")
    return 0

