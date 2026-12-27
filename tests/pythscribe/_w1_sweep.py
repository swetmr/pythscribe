"""W1 EDGE SWEEP, rounds 3-5 (plans/PLAN_W1.md; cloud_rules "Edge sweep", binding; Codex r1 B3/B4, r2 B2/B3): every value
lane the W1 hosts marshal, GENERATED as a cross product, CPython 3.14.7 the oracle, judged by THE shared exact judge
(`tests/sweep_judge/`, nanprop r5).

    python3.14 -c "import sys; sys.path.insert(0, 'tests/pythscribe'); import _w1_sweep as s; raise SystemExit(s.main())" \
        --tree <repo> --pyths <bin> --out rows.json [--shim <mjs>] [--legs a,b] [--pins <pins.json> --record]
(a helper module with no __main__ guard: its one runner is tests/pythscribe/test_w1_edge_sweep_580.py)

The four axes (REVIEW.md "Generate the cases from CPython, never from memory"):
  * LANES, by introspection (`lanes()`): the shim's `ELEM_BYTES` / `SCALAR_PARAMS` / `ARR_DTYPES` (read from the shim
    module under node) and the server's `runtime.ELEM_BYTES` / `array_buffer.DTYPES` must be ONE set; every lane gets
    its kernels from `kernel_templates` (a lane with no template is an error, never a silent skip). Scalars: `ident_T`
    (`return x`: IDENTITY) and `op_T`; `str` adds `op_str(x, n) = len(x) * n`. Lists, EVERY list kernel: `first_L`
    (`xs[0]`, identity), `op_L` (computes with it), `len_L`, `set0_L` (`xs[0] = v`: the caller's list after the call
    and `xs[0] is v`), `alias_L(a, b)` (`a[0] = c; return b[0]`). Arrays: `first_A`, `first2_A`, `set0_A`.
  * VALUES (`catalogue()`): the cloud_rules catalogue (ints of any size, +-0.0, nan / -nan, +-inf, 5e-324, 1e300,
    bool, int / float / str subclasses, strings incl. lone surrogates and NUL, b'', None, numeric-protocol objects,
    protocol-DISABLED objects, an opaque object) plus, on the JS legs, the values no Python value encodes to (a float
    box, `new Number`, `undefined`).
  * CONTAINERS (r3, Codex r2 B3), crossed with EVERY list kernel and EVERY catalogue element (`list_shapes`): empty,
    one `[v]`, many `[v, v, v]`, mixed `[ok, v]` and `[v, ok]` (`ok` a valid element of the lane), in every buffer form
    the leg accepts (`containers`: the server's list / tuple / list subclass / numpy / array.array; the JS legs' Array /
    Float64Array / Float32Array / BigInt64Array / Int32Array where the elements fit); `set0_L` also assigns every
    catalogue value into `[ok]` and into the EMPTY list (`IndexError` in CPython); `alias_L` crosses the shapes in its
    first argument, plus the empty list and the same object twice.
  * PATHS (`ALL_LEGS`): the browser shim in headless Chromium (the Gradio copy), the BUILT Gradio chunk in Chromium,
    the shim under node, the js+wasm glue (a twin), the wasm-edge glue (no twin), the pip server raw API, the public
    `@wasm` decorator (compile-on-first-call; the path recorded per cell), and the engine batch lane, once per pandas
    string storage (`batch-python`, `batch-pyarrow`; the second only where pyarrow is installed); on the JS legs
    also an ACCESSOR element (A on the first read, B after: the element double read).
  * OBSERVABLES: THE judge's observation (`sweep_judge.observe` / `observe_exception`): the exact type as observed,
    the full repr and str, a float's bits (zero and NaN sign), `==` with itself, the hash, the missing-value kind,
    `is` against the argument (`ident_T`, `first_L`), an exception's type, FULL message and `args`; plus `x.after`
    (every list argument's elements after the call, each a judge observation) and `x.set_is` (`set0_L`: `xs[0] is v`).
    How each leg's result becomes a Python value is the leg's OWN shipped decoding, never the declared type: the shim
    legs through the shim's `encodeReturn` wire, decoded by the server's `pythscribe.gradio._decode_return` (the
    adapters' path); the glue legs through the judge's V8 record (`decode_v8`: the JS value model, a boxed Number
    is a float, an unboxed integer-valued one an int); identity on the JS legs is `Object.is` against the argument.
    The JS legs' ORACLE input follows the same rule: a JS value means what that leg's contract says (the shim: the
    declared parameter type, the JS-host float rule; the glue: the JS value model).

Round 5 (Codex r4 B1, plans/RCA_W1.md option (b)): the length and position axes are DERIVED from the shim's own fast
path (`block_size()` reads `__pyF64ListIn`'s loop: BLOCK = 32), never reduced. `at_L(xs, i) -> xs[i]` observes the
element at a slot. The FULL catalogue (and the JS-only values) sits at slot 0, BLOCK-1, BLOCK and n-1 of every
`FULL_LENGTHS` list, in every buffer form (`first_L`: slot 0, the witness `first_list_float([-0.0] + [0.25] * 31)`). On the
JS float lane, the same cells also sit after a float box at slot 0 (the slow path stores them). Adequacy is proved by
mutants (plans/MUTANTS_W1.md; `test_mutant_is_killed_by_generated_rows`).

Round 9 (Codex r8 B1, the coverage policy): the r8 ECMA-262 conversion model is DELETED with the conversion it modelled;
the slow-path axis is ADMIT / REFUSE (`ADM_KINDS`, `ADMISSION`, `admission_branches()`), every hook a kind carries
counted and expected uncalled. B2: `nonlist()` values as the Array argument, the pinned `nonbuffer_message`.

THE COMPARISON is the judge's `compare` (exact on every field; object addresses `at 0x..` are the one normalization,
applied to both sides). MATCH only when it is empty. Every other cell gets a REASON from `reason()` (rules over the
cell, never a per-row list) or is PRE-EXISTING (its outcome is EXACTLY origin/main's, `classify_against_main`), else it
is UNCLASSIFIED (RED). An identity difference has no rule: it is pre-existing only where main shows the same outcome
(r2 labelled every identity loss "identical on main" by rule, which hid `ident_float(box)`, Codex r2 B2). The committed
pins file (`w1_sweep_pins.json`) records each non-MATCH cell's exact outcome and reason; `gate()` is RED on an
UNCLASSIFIED cell, a non-MATCH cell missing from the pins, a pinned cell whose outcome changed and a pinned cell gone.
One outcome is not pinned to the bit: on the Chromium legs a signalling NaN may also come back quieted (`outcomes`).
"""
from __future__ import annotations

import argparse
import array
import importlib.util
import json
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import sweep_judge as J  # noqa: E402  THE shared exact judge
from _w1_runner_js import NODE_V8_FLAGS, read_results, runner_path, spec_module  # noqa: E402

sys.set_int_max_str_digits(0) if hasattr(sys, "set_int_max_str_digits") else None  # the oracle prints any int

# ------------------------------------------------------------------------------------------------ lanes + kernels
SCALAR = {"int": "x + 1", "float": "x * 2.0", "bool": "not x"}
# sum_L (W1 r4, Codex r3 B2/B3): a kernel that reads EVERY element, so a slot read in the wrong order (or twice) anywhere
# in a long list changes the value
# (an index loop: `for v in xs` over several kernels that share the parameter name `xs` mis-types the loop target on
# the WASM fast path -- "binding a float value into a local variable of type bool"; pre-existing, backlog)
SUM_BODY = {"int": ("int", "acc = 0\n    for i in range(len(xs)):\n        acc = acc + xs[i]\n    return acc"),
            "float": ("float", "acc = 0.0\n    for i in range(len(xs)):\n        acc = acc + xs[i]\n    return acc"),
            "bool": ("int", "n = 0\n    for i in range(len(xs)):\n        if xs[i]:\n            n = n + 1\n    return n")}
LIST_CONST = {"int": "7", "float": "9.0", "bool": "True"}
ARR_RET = {"int32": "int", "int64": "int", "uint8": "int", "float32": "float", "float64": "float"}


def _k(name: str, params: str, ret: str, body: str) -> str:
    return f"@wasm\ndef {name}({params}) -> {ret}:\n    {body}\n"


def kernel_templates(lane: str) -> list[tuple[str, list[str], str, str, str | None]]:
    """(fn, param types, return type, source, identity observable) for one lane. KeyError = an untested lane."""
    if lane in SCALAR:
        return [(f"ident_{lane}", [lane], lane, _k(f"ident_{lane}", f"x: {lane}", lane, "return x"), "arg0"),
                (f"op_{lane}", [lane], lane, _k(f"op_{lane}", f"x: {lane}", lane, f"return {SCALAR[lane]}"), None)]
    if lane == "str":
        return [("ident_str", ["str"], "str", _k("ident_str", "x: str", "str", "return x"), "arg0"),
                ("op_str", ["str", "int"], "int", _k("op_str", "x: str, n: int", "int", "return len(x) * n"), None)]
    m = re.fullmatch(r"list\[(\w+)\]", lane)
    if m:
        t, s = m.group(1), lane.replace("[", "_").replace("]", "")
        return [(f"first_{s}", [lane], t, _k(f"first_{s}", f"xs: {lane}", t, "return xs[0]"), "arg0[0]"),
                (f"op_{s}", [lane], t, _k(f"op_{s}", f"xs: {lane}", t, "return " + SCALAR[t].replace("x", "xs[0]")), None),
                (f"len_{s}", [lane], "int", _k(f"len_{s}", f"xs: {lane}", "int", "return len(xs)"), None),
                # r5 (Codex r4 B1): the element AT a position (`xs[i]`, identity observed), so the value the hosts
                # marshalled into every slot is observed: value, bits (zero / NaN sign), type, identity
                (f"at_{s}", [lane, "int"], t, _k(f"at_{s}", f"xs: {lane}, i: int", t, "return xs[i]"), "arg0[arg1]"),
                (f"sum_{s}", [lane], SUM_BODY[t][0], _k(f"sum_{s}", f"xs: {lane}", SUM_BODY[t][0], SUM_BODY[t][1]), None),
                (f"set0_{s}", [lane, t], "None", _k(f"set0_{s}", f"xs: {lane}, v: {t}", "None", "xs[0] = v"), None),
                (f"alias_{s}", [lane, lane], t, _k(f"alias_{s}", f"a: {lane}, b: {lane}", t,
                                                   f"a[0] = {LIST_CONST[t]}\n    return b[0]"), None)]
    m = re.fullmatch(r"Array\[(\w+)\]", lane)
    if m:
        d = m.group(1)
        r = ARR_RET[d]
        return [(f"first_a_{d}", [f"Array[{d}]"], r, _k(f"first_a_{d}", f"a: Array[{d}]", r, "return a[0]"), None),
                (f"first2_a_{d}", [f"Array[{d}, 2]"], r, _k(f"first2_a_{d}", f"a: Array[{d}, 2]", r, "return a[0][0]"), None),
                (f"set0_a_{d}", [f"Array[{d}]", r], "None", _k(f"set0_a_{d}", f"a: Array[{d}], v: {r}", "None", "a[0] = v"), None)]
    raise KeyError(f"W1 sweep: lane {lane!r} has no kernel template (an untested lane is an error)")


def js_lanes(shim: Path) -> set[str]:
    code = (f'const m = await import({json.dumps(shim.as_uri())}); console.log(JSON.stringify('
            '[...Object.keys(m.ELEM_BYTES), ...m.SCALAR_PARAMS, ...Object.keys(m.ARR_DTYPES).map((d) => `Array[${d}]`)]));')
    r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(r.stderr)
    return set(json.loads(r.stdout))


def py_lanes() -> set[str]:
    from pythscribe import runtime as R
    from pythscribe.runtime import array_buffer as AB
    return set(R.ELEM_BYTES) | {"int", "float", "bool", "str"} | {f"Array[{d}]" for d in AB.DTYPES}


def lanes(shim: Path) -> list[str]:
    js, py = js_lanes(shim), py_lanes()
    if js != py:
        raise RuntimeError(f"W1 sweep: the shim's lanes {sorted(js)} != the server's {sorted(py)}")
    return sorted(js)


def kernels(lane_list: list[str]) -> list[tuple[str, str, list[str], str, str | None]]:
    return [(lane, fn, pt, ret, ident) for lane in lane_list for fn, pt, ret, _src, ident in kernel_templates(lane)]


def kernel_source(lane_list: list[str]) -> str:
    return "from pythscribe import wasm\n\n" + "\n".join(src for ln in lane_list for *_x, src, _i in kernel_templates(ln))


# ------------------------------------------------------------------------------------------------ the catalogue
class IntSub(int):
    pass


class FloatSub(float):
    pass


class StrSub(str):
    pass


class ListSub(list):
    pass


class GetitemList(list):
    """A list subclass whose `__getitem__` answers differently from its storage (CPython's `xs[0]` calls it)."""

    def __getitem__(self, i):
        return 5.0


class HasFloat:
    def __float__(self):
        return 2.5


class HasFloatSub:
    def __float__(self):
        return FloatSub(3.5)


class HasIndex:
    def __index__(self):
        return 4


class HasIndexSub:
    def __index__(self):
        return IntSub(6)


class HasInt:
    def __int__(self):
        return 8


class HasComplex:
    def __complex__(self):
        return 1j


class HasEq:
    def __eq__(self, o):
        return True

    __hash__ = object.__hash__


class FloatNone:
    __float__ = None


class IndexNone:
    __index__ = None


class HashNone:
    __hash__ = None


class Opaque:
    pass


class Undefined:
    """What JS `undefined` denotes (no CPython spelling; passed through as itself)."""


def _from_bits(b: int) -> float:
    return struct.unpack(">d", struct.pack(">Q", b))[0]


QUIET_BIT = 0x0008000000000000
NAN_PAYLOADS = [("snan:7ff4000000000001", 0x7FF4000000000001), ("-snan:fff4000000000001", 0xFFF4000000000001),
                ("nan:7ff80000deadbeef", 0x7FF80000DEADBEEF)]


def is_snan_bits(h: str | None) -> bool:
    """`h` (16 hex digits, big-endian) is a SIGNALLING NaN: exponent all ones, quiet bit clear, mantissa non-zero."""
    if not isinstance(h, str) or len(h) != 16:
        return False
    b = int(h, 16)
    return (b >> 52) & 0x7FF == 0x7FF and not b & QUIET_BIT and b & (QUIET_BIT - 1) != 0


_HEX16 = re.compile(r"(?<![0-9a-f])[0-9a-f]{16}(?![0-9a-f])")


def quiet_snans(o):
    """`o` (an observation) with the quiet bit SET in every signalling-NaN bit pattern it holds (its `bits`, and the bits
    inside `x.after`): what an IEEE-754 quieting of each sNaN makes of it, nothing else changed."""
    def q(m):
        h = m.group(0)
        return f"{int(h, 16) | QUIET_BIT:016x}" if is_snan_bits(h) else h
    if isinstance(o, str):
        return _HEX16.sub(q, o)
    if isinstance(o, dict):
        return {k: quiet_snans(v) for k, v in o.items()}
    if isinstance(o, list):
        return [quiet_snans(v) for v in o]
    return o


def holds_snan(e) -> bool:
    """Does an encoded argument (or a list of them) hold a SIGNALLING NaN? Read from the bits it sends, never a label."""
    if isinstance(e, dict):
        return is_snan_bits(e.get("nanbits")) or any(holds_snan(v) for v in e.values())
    if isinstance(e, list):
        return any(holds_snan(v) for v in e)
    return isinstance(e, str) and e.startswith("bits:") and is_snan_bits(e[5:])


def only_quieted(got, exact) -> bool:
    """`got` is `exact` but for the quiet bit SET in one or more of the signalling NaNs `exact` holds: every other field,
    sign, exponent and payload bit is equal, and no quiet bit is cleared."""
    if isinstance(exact, str):
        if not isinstance(got, str) or _HEX16.split(got) != _HEX16.split(exact):
            return False
        return all(g == e or g == quiet_snans(e) for g, e in zip(_HEX16.findall(got), _HEX16.findall(exact)))
    if isinstance(exact, dict):
        return isinstance(got, dict) and got.keys() == exact.keys() and all(only_quieted(got[k], v) for k, v in exact.items())
    if isinstance(exact, list):
        return isinstance(got, list) and len(got) == len(exact) and all(only_quieted(g, v) for g, v in zip(got, exact))
    return type(got) is type(exact) and got == exact


def catalogue() -> list[tuple[str, object]]:
    nan = float("nan")
    return [
        ("0", 0), ("1", 1), ("-1", -1), ("2**53", 2**53), ("2**53+1", 2**53 + 1), ("2**63-1", 2**63 - 1),
        ("-2**63", -(2**63)), ("2**63", 2**63), ("2**64", 2**64), ("10**30", 10**30), ("10**5000", 10**5000),
        ("IntSub(3)", IntSub(3)), ("True", True), ("False", False),
        ("0.0", 0.0), ("-0.0", -0.0), ("0.5", 0.5), ("-0.5", -0.5), ("1.0", 1.0), ("1e300", 1e300),
        ("5e-324", 5e-324), ("inf", math.inf), ("-inf", -math.inf), ("nan", nan), ("-nan", -nan),
        # r6 (Opus r5 SHOULD-FIX): NaN PAYLOADS, generated from the binary64 layout: a signalling NaN of each sign (quiet
        # bit clear, payload 1) and a quiet NaN with a payload (nanprop's 0xdeadbeef). CPython keeps every bit through
        # `xs[i]`; a host may only set the quiet bit (`reason()`: the value-domain row, docs/known-limitations.md W1)
        *[(lab, _from_bits(b)) for lab, b in NAN_PAYLOADS],
        ("FloatSub(1.5)", FloatSub(1.5)), ("FloatSub(-0.0)", FloatSub(-0.0)),
        ("''", ""), ("'a'", "a"), ("'e\\u0301'", "é"), ("'\\U0001f600'", "\U0001f600"), ("'\\ud800'", "\ud800"),
        ("'\\udc00'", "\udc00"), ("'a\\x00b'", "a\x00b"), ("StrSub('a')", StrSub("a")), ("b''", b""), ("None", None),
        ("HasFloat()", HasFloat()), ("HasFloatSub()", HasFloatSub()), ("HasIndex()", HasIndex()),
        ("HasIndexSub()", HasIndexSub()), ("HasInt()", HasInt()), ("HasComplex()", HasComplex()), ("HasEq()", HasEq()),
        ("FloatNone()", FloatNone()), ("IndexNone()", IndexNone()), ("HashNone()", HashNone()), ("Opaque()", Opaque()),
    ]


# the values a JS caller can pass that no Python value encodes to
JS_ONLY = [("js:box(1.0)", {"box": "1"}), ("js:box(-0.0)", {"box": "-0"}), ("js:new Number(1.5)", {"nobj": "1.5"}),
           ("js:undefined", {"undef": 1})]
# the accessor element per list lane: A on the first read, B on every later read (the oracle reads once: A)
GETTERS = {"list[float]": ({"n": "0.5"}, {"n": "2"}), "list[int]": ({"n": "1"}, {"n": "2"}),
           "list[bool]": ({"bool": True}, {"bool": False})}

# ------------------------------------------------------------------------------------------------ encodings
TA = {"int32": "Int32Array", "int64": "BigInt64Array", "uint8": "Uint8Array", "float32": "Float32Array",
      "float64": "Float64Array"}
DT_RANGE = {"int32": (-(2**31), 2**31 - 1), "int64": (-(2**63), 2**63 - 1), "uint8": (0, 255)}


def f64_bits(x: float) -> str:
    return struct.pack(">d", x).hex()


def num_lit(x: float) -> dict:
    if math.isnan(x):
        return {"nanbits": f64_bits(x)}
    if math.isinf(x):
        return {"n": "Infinity" if x > 0 else "-Infinity"}
    return {"n": "-0" if x == 0 and math.copysign(1, x) < 0 else repr(float(x))}


def js_encoding(v) -> dict:
    """A Python value's JS-host encoding (bool -> boolean, int -> Number when safe else BigInt, float -> Number, str ->
    string, None -> null, a numeric-protocol object -> a plain object with valueOf, anything else -> an opaque
    object)."""
    if isinstance(v, bool):
        return {"bool": bool(v)}
    if isinstance(v, int):
        return {"n": str(int(v))} if abs(v) <= 2**53 - 1 else {"big": str(int(v))}
    if isinstance(v, float):
        return num_lit(float(v))
    if isinstance(v, str):
        return {"str": str(v)}
    if v is None:
        return {"nul": 1}
    if callable(getattr(v, "__float__", None)):
        return {"obj": repr(float(v))}
    if callable(getattr(v, "__index__", None)):
        return {"obj": str(v.__index__())}
    return {"opaque": 1}


def elem_decl(decl: str) -> str:
    """The element type a container param declares (`list[int]` -> `int`, `Array[uint8, 2]` -> `uint8`)."""
    m = re.fullmatch(r"(?:list|Array)\[(\w+)(?:, \d)?\]", decl)
    return m.group(1) if m else decl


def js_meaning(e: dict, decl: str, model: str = "declared"):
    """The Python value a JS value denotes (the JS legs' oracle input), under the leg's OWN contract (`model`):
    "declared" (the shim: JS has one Number type, so into a `float` (or float element / float dtype) a Number IS a
    float, the JS-host float rule, user decision 2026-10-09; into an `int` an integral Number is an int) or "v8" (the
    glue, which returns into the JS runtime: the JS value model, an unboxed integer-valued Number is an int, a boxed
    one a float, whatever the declared type). A boolean is a bool, a BigInt an int, a string a str, null None; a plain
    object is a dict (what the pyths JS runtime makes of one); an Array is a list and a TypedArray is a list (into a
    list param) or the dtype's NumPy array (into an Array param)."""
    ed = elem_decl(decl)
    intish = ed in ("int", "int32", "int64", "uint8") or model == "v8"
    if "n" in e:
        x = float(e["n"].replace("Infinity", "inf"))
        return int(x) if intish and math.isfinite(x) and x == int(x) else x  # an int has no -0
    if "nanbits" in e:
        return struct.unpack(">d", bytes.fromhex(e["nanbits"]))[0]
    if "box" in e:
        return float(e["box"])
    if "bx" in e:  # the runtime's float box (r7): its value as a float
        return float(js_meaning(e["bx"], "float", model))
    if "adm" in e:  # r9: an admit/refuse kind (the coverage policy): a float if admitted, else an opaque object
        return adm_meaning(e)
    for k in ("pbox", "fobj", "fprim", "nx"):
        if k in e:  # r9: a Proxy of a box, a branded plain object, `new Number`: refused (hook-bearing; no brand)
            return Opaque()
    if "thr" in e:
        if e["thr"] == "conv":
            # r10 (trusted registry): the shim ADMITS a registered box by its stored value (0.25), its own throwing
            # valueOf never called; the glue (v8) converts structurally, unchanged from r9's model
            return 0.25 if model != "v8" else Opaque()
        raise HostRaise(THROW_MSG[e["thr"]])
    if "prim" in e or "pobj" in e:
        return {}  # an unbranded object with a numeric protocol, as {obj}
    if "big" in e:
        return int(e["big"])
    if "bool" in e:
        return e["bool"]
    if "str" in e:
        return e["str"]
    if "nul" in e:
        return None
    if "undef" in e:
        return Undefined()
    if "arr" in e or "parr" in e:
        return arr_meaning(e.get("arr", e.get("parr")), ed, model)
    if "set" in e:  # r9 (Codex r8 B2): the non-list argument axis
        return set(js_meaning(x, ed, model) for x in e["set"])
    if "gen" in e:
        return (js_meaning(x, ed, model) for x in e["gen"])
    if "dict" in e:
        return {k: js_meaning(x, ed, model) for k, x in e["dict"].items()}
    if "getter" in e:
        return [js_meaning(e["getter"][0], ed, model)]
    if "ta" in e:
        d = {v: k for k, v in TA.items()}[e["ta"]]
        vals = [int(x) if d in DT_RANGE else
                (struct.unpack(">d", bytes.fromhex(x[5:]))[0] if x.startswith("bits:") else float(x)) for x in e["v"]]
        if decl.startswith("Array["):
            import numpy as np
            return np.array(vals, dtype=d)
        return vals
    if "rows" in e:
        import numpy as np
        rows = [js_meaning(r, f"Array[{ed}]") for r in e["rows"]]
        if not rows:
            return np.zeros((0, 0))
        return np.array(rows) if len({len(r) for r in rows}) == 1 else rows  # a ragged 2-D is rows, as passed
    if "obj" in e or "opaque" in e:
        return {}
    return Opaque()


class HostRaise(Exception):
    """r7: the JS host's own read or conversion of an element raised (a throwing accessor, a valueOf that throws; r8:
    ToPrimitive's TypeError when every hook answers an Object). CPython's analogue: an exception raised by an element's
    `__getitem__` / `__float__` propagates UNCHANGED (its type and message), here the JS exception's (`typ`)."""

    def __init__(self, msg: str, typ: str = "RangeError"):
        super().__init__(msg)
        self.typ = typ


THROW_MSG = {"get": "w1: the host read raised", "conv": "w1: the host conversion raised"}


def arr_meaning(items: list, ed: str, model: str, others: dict | None = None) -> list:
    """A plain Array's Python meaning, read the way main's shim reads it (`Float64Array.set`, the element loops): slot
    by slot, each slot read ONCE and converted before the next slot is read, up to the length as it stands at each
    step. An accessor slot (`getat`) means its first read; a side-effecting slot (`mut`) means its value, and its effect
    (writing a later or earlier slot, appending, truncating) lands before the next slot is read: CPython's analogue is a float
    subclass whose conversion mutates the list while the kernel iterates it (Codex r3 B2: 1.6502739940140694)."""
    vals, out, i = list(items), [], 0
    while i < len(vals):
        x = vals[i]
        if "getat" in x:
            out.append(js_meaning(x["getat"][0], ed, model))
        elif "mut" in x and x["mut"]["how"] != "get" and ed == "float":
            # r10: the shim admits the registered box by its stored value; its valueOf (the effect) never runs. The glue
            # (v8) model is r9's, unchanged
            out.append(js_meaning(x["mut"]["val"], ed, model) if model != "v8" else Opaque())
        elif "mut" in x:
            m = x["mut"]
            out.append(js_meaning(m["val"], ed, model))
            # r7: `on` names ANOTHER argument's list (its raw items, still unread: the host reads it later)
            tgt = vals if "on" not in m else (others or {})[m["on"]]
            if "set" in m:
                tgt[m["set"]] = m["to"]  # a slot already read keeps the value it was read as (the kernel saw that)
            if "push" in m:
                tgt.append(m["push"])
            if "trunc" in m:
                del tgt[m["trunc"]:]  # CPython's iteration stops at the shortened end
        else:
            out.append(js_meaning(x, ed, model))
        i += 1
    return out


# ------------------------------------------------------------------------------------------------ observables
_ADDR = re.compile(r" at 0x[0-9a-fA-F]+")
_NORMED = ("repr", "str", "args", "x.after")


def norm_msg(m: str) -> str:
    return _ADDR.sub(" at 0x?", m)


def norm(d: dict) -> dict:
    """The ONE normalization: an object address (`at 0x7f..`) differs run to run; identity is the `is` field."""
    return {k: (norm_msg(v) if k in _NORMED and isinstance(v, str) else v) for k, v in d.items()}


def f64_of(o: dict) -> str | None:
    return o.get("bits") if isinstance(o.get("bits"), str) else None


def _elems(a) -> list:
    if isinstance(a, list):
        return list(list.__iter__(a))  # the storage (a GetitemList answers `[]` differently)
    return list(a.tolist()) if hasattr(a, "tolist") else list(a)


def after_py(args, pt) -> str:
    """Every list argument's elements after the call, each a judge observation (one canonical JSON string)."""
    return json.dumps([[J.observe(x) for x in _elems(a)] for a, t in zip(args, pt) if t.startswith("list[")],
                      sort_keys=True)


def observe_py(ns, fn, args, ident, pt) -> dict:
    """CPython's (or a Python-host leg's) observation of `fn(*args)`, through THE judge."""
    refs = None
    if ident == "arg0":
        refs = [args[0]]
    elif ident in ("arg0[0]", "arg0[arg1]"):
        i = 0 if ident == "arg0[0]" else args[1]
        try:
            refs = [_elems(args[0])[i] if isinstance(args[0], list) else args[0][i]]
        except Exception:  # noqa: BLE001 -- an empty container / an index past the end: nothing to be identical to
            refs = None
    try:
        v = ns[fn](*args)
    except Exception as e:  # noqa: BLE001 -- the exception IS the observable
        return norm(J.observe_exception(e))
    d = J.observe(v, refs=refs)
    if fn.startswith(("set0_", "alias_")):
        d["x.after"] = after_py(args, pt)
    if fn.startswith("set0_") and isinstance(args[0], list) and _elems(args[0]):
        d["x.set_is"] = repr(_elems(args[0])[0] is args[1])
    return norm(d)


def _exc_type(name: str) -> str:
    import builtins
    cls = getattr(builtins, str(name), None)
    return f"builtins.{name}" if isinstance(cls, type) and issubclass(cls, BaseException) else f"js.{name}"


def _wire_value(rt: str, r: dict):
    """(ok, value): a shim wire decoded by the server's own decoder (`pythscribe.gradio._decode_return`)."""
    if "wire" not in r:
        return False, {"kind": "raise", "type": "js.encodeReturn", "str": r.get("wireErr", ""), "args": J.UNOBSERVED}
    from pythscribe.gradio import _decode_return
    try:
        return True, _decode_return(rt, r["wire"])
    except Exception as e:  # noqa: BLE001
        return False, dict(J.observe_exception(e), type="decode:" + J.qualname(type(e)))


UNREGISTERED: list[dict] = []  # W1 r11: glue-made boxes the registry does not attest (observe_js)


def observe_js(res: dict, ret: str, pt: list[str], model: str, ident, fn: str, setis: bool) -> dict:
    """A JS leg's observation: the shim legs decode the shim's own `encodeReturn` wire ("wire"), the glue legs the
    judge's V8 record ("v8"). Identity is `Object.is` against the argument, observed in JS."""
    if "err" in res:
        # #565: a kernel raise surfaces as a JS Error whose message is `<Name>: <str(e)>` (the glue's / shims'
        # `__check_err` format, `<Name>` alone for no args); `str` is the part after EXACTLY `<e.name>: `
        msg = res.get("msg", "")
        if isinstance(msg, str) and msg.startswith(f"{res['err']}: "):
            msg = msg[len(f"{res['err']}: "):]
        return norm({"kind": "raise", "type": _exc_type(res["err"]), "str": msg,
                     "args": res["args"] if isinstance(res.get("args"), str) else J.UNOBSERVED})
    if res.get("reg") is False:
        # W1 r11 (plans/RCA_W1.md section 10, B1): a glue RETURNED a float box (its own brand) that the shared registry
        # does not attest (its class never registered a checker): the shim would refuse it. Recorded apart from the
        # cell (`UNREGISTERED`, written beside the rows; asserted empty on head), so main's observation is unchanged
        # and main vs head compares like with like.
        UNREGISTERED.append({"fn": fn, "v8": res.get("v8", res.get("ok"))})
    if model == "wire":
        ok, v = _wire_value(ret, res)
        d = J.observe(v) if ok else v
    else:
        d = J.decode_v8(res["v8"])
    if ident and "same" in res and d.get("kind") == "value":
        d["is"] = [0] if res["same"] else []
    if fn.startswith(("set0_", "alias_")) and d.get("kind") == "value":
        lists = []
        for a, t in zip(res.get("after", []), [t for t in pt if t.startswith("list[")]):
            if model == "wire":
                ok, v = _wire_value(t, a)
                lists.append([J.observe(x) for x in v] if ok else [v])
            else:
                lists.append([J.decode_v8(x) for x in a["v8"]])
        d["x.after"] = json.dumps(lists, sort_keys=True)
    if setis and d.get("kind") == "value" and "setis" in res and res["setis"] is not None:
        d["x.set_is"] = repr(bool(res["setis"]))
    return norm(d)


def compare(got: dict, want: dict) -> str | None:
    """THE judge's comparison (`sweep_judge.compare`, exact on every field): None when equal, else the differing
    fields joined by ','."""
    d = J.compare(want, got)
    return ",".join(d) if d else None


# ------------------------------------------------------------------------------------------------ the reasons
REFUSAL_TEXT = (
    # the shim (#493a A4 / #580): a repr mismatch is refused, never coerced
    re.compile(r"^pythscribe ffi: \w+ param \d+(\[\d+\])?: expected exactly "),
    re.compile(r"^pythscribe ffi: \w+ param \d+(\[\d+\])?: .* (is not a safe integer|is outside the i64 range|expected an int)"),
    re.compile(r"^pythscribe ffi: \w+ param \d+: Array\["),
    re.compile(r"^pythscribe ffi: \w+: list arguments alias one object"),
    # the glue (#493a OD1(a)): rerouted to the twin, or refused where there is none
    re.compile(r"^TypeError: a list\[\w+\] element is not exactly an? "),
    re.compile(r"is not exactly an? (int|float|bool)"),
    re.compile(r"^(OverflowError: )?(list element|integer argument|\w+ param).*exceeds the i64 range"),
    re.compile(r"^pythscribe: Array\["),
    # any host: a boundary refusal names itself
    re.compile(r"\brefused\b|\brefusal\b|cannot be compiled"),
    # the engine batch lane: an int past int64 is a loud refusal (arbitrary precision is #38)
    re.compile(r"does not fit (int64|the kernel's int)"),
    # the server (OD1(a) ReprMismatch, the boundary checks, #494 aliasing)
    re.compile(r"(repr mismatch|not exactly|ReprMismatch|outside the i64|i64 range|refused at the WASM boundary|aliasing|alias)"),
    re.compile(r"(expects a|expected a|must be a|is not a|wrong dtype|dtype)"),
)
SURROGATE_TEXT = re.compile(r"(lone surrogate|surrogates not allowed|not encodable as UTF-8|R-A4-10)")


# e29d3 (plans/RCA_e29d.md R3): the read-back mirror assigns each element of the caller's list; an element the caller
# defined as an accessor WITHOUT a setter refuses the assignment (a JS TypeError in strict code), loudly, after the
# kernel ran. CPython's list item assignment has no such state. Reached on the cross-list rows since the marshal takes
# the arguments in order (before, the up-front length read refused the call first).
WRITE_BACK_NO_SETTER = re.compile(r"^Cannot set property \d+ of \[object Array\] which has only a getter$")
WRITE_BACK_NO_SETTER_REASON = ("write-back mirror into a caller element with no setter: the caller's object refuses the "
                               "assignment, a loud JS TypeError (no CPython counterpart)")
# Loud defects with a draft issue each; one rule per defect, on the exact outcome (anything else stays UNCLASSIFIED).
BOX_HOOK_REASON = ("loud defect, draft issue `glue-box-hook`: the glue reads a host float box through the box's OWN valueOf, "
                   "which empties the other list; CPython's list item store and read call no conversion")
NO_MEMORY_REASON = ("loud defect, draft issue `shim-no-memory`: a kernel object with no `memory` export runs, then the shim's "
                    "`heapBytes` read throws (no compiled module has this shape)")
SNAN_REASON = "value domain: a signalling NaN crosses quieted (quiet bit set; sign and payload kept; docs/known-limitations.md W1)"

# the engine batch lane, one leg per pandas string storage: a user's column has pyarrow storage where pyarrow is installed
BATCH_LEGS = {"batch-python": "python", "batch-pyarrow": "pyarrow"}


def reason(cell: dict) -> str:
    """The documented reason of a non-MATCH cell, by RULE (never a per-row list); `UNCLASSIFIED` is RED unless the
    cell's outcome is exactly origin/main's (`classify_against_main`). There is deliberately NO identity rule and no
    value rule: a fresh object, a changed type or value is pre-existing only where main shows the same outcome."""
    got, want, diff, leg = cell["got"], cell["want"], cell["diff"].split(","), cell["leg"]
    if "x.hooks" in diff:
        # r8: a hook called a different number of times than one read and one conversion call it: never documented
        # (a repeated read or conversion is the W1 r1 class: a silent wrong value once a hook changes its answer)
        return "UNCLASSIFIED"
    lone = cell["value"] in ("'\\ud800'", "'\\udc00'") or "'\\ud800'" in cell["value"] or "'\\udc00'" in cell["value"]
    if got.get("kind") == "raise":
        msg = got.get("str", "")
        if want.get("kind") == "raise" and set(diff) == {"args"} and got.get("args") == J.UNOBSERVED:
            return "V8 wire: a JS Error carries no Python args (UNOBSERVED); its type and FULL message equal CPython's"
        if lone and cell["lane"] == "str" and SURROGATE_TEXT.search(msg):
            return "R-A4-10 strict str codec: a lone surrogate is a loud boundary refusal (docs/known-limitations.md W1)"
        if any(p.search(msg) for p in REFUSAL_TEXT):
            return "boundary refusal: the JS-host / exact-repr rule refuses loudly (documented value-domain contract)"
        if WRITE_BACK_NO_SETTER.search(msg):
            return WRITE_BACK_NO_SETTER_REASON
        if leg.startswith("glue-") and cell["value"] == "box truncates arg1" and want.get("kind") == "value" and \
                (got.get("type"), msg) == ("builtins.IndexError", "list index out of range"):
            return BOX_HOOK_REASON
        if cell["value"] == "abi:no-memory-scalar" and want.get("kind") == "value" and \
                (got.get("type"), msg) == ("builtins.TypeError", "Cannot read properties of undefined (reading 'buffer')"):
            return NO_MEMORY_REASON
        if want.get("kind") == "raise" and got.get("type") == want.get("type") and msg in ("", got.get("type", "").split(".")[-1]):
            return "#565: a generated raise carries no CPython message (pre-existing, identical on main; #565)"
    if got != want and json.dumps(got, sort_keys=True) == json.dumps(quiet_snans(want), sort_keys=True):
        # r6 (Opus r5 SHOULD-FIX; pre-existing on main): the ONLY difference is that every signalling NaN the oracle
        # holds has its quiet bit SET in ours (the sign and the payload kept): the f64 round trip through wasm / V8
        # quiets it, as IEEE-754 permits. Outside the owner's NaN-SIGN contract; docs/known-limitations.md W1
        return SNAN_REASON
    if got.get("kind") == "value" and want.get("kind") == "value" and leg in ("server-raw", "server-deco", *BATCH_LEGS) \
            and set(diff) <= {"bits", "repr", "str", "x.after"} and want.get("missing") == "NaN" and got.get("missing") == "NaN":
        return "server NaN canonicalization (pre-existing; flips when cloud/nanprop lands)"
    if set(diff) <= {"type", "repr", "str", "hash", "bits", "eq_self"} and got.get("kind") == "value" and cell["lane"].startswith("Array[") \
            and str(want.get("type", "")).startswith("numpy."):
        return "Array return kind: the kernel returns a Python scalar where CPython returns the NumPy scalar (pre-existing)"
    return "UNCLASSIFIED"


# ------------------------------------------------------------------------------------------------ the cases
def cases(lane: str, fn: str, pt: list[str], js: bool) -> list[tuple[str, list]]:
    """(value label, arguments) for one kernel: Python values on the server legs, JS encodings on the JS legs."""
    out: list[tuple[str, list]] = []
    enc = js_encoding if js else (lambda v: v)
    cat = catalogue()
    if fn.startswith("op_str"):
        return [(lab, [enc(v), enc(1)]) for lab, v in cat] + ([(lab, [e, {"n": "1"}]) for lab, e in JS_ONLY] if js else [])
    if lane in SCALAR or lane == "str":
        return [(lab, [enc(v)]) for lab, v in cat] + ([(lab, [e]) for lab, e in JS_ONLY] if js else [])
    if lane.startswith("list["):
        return list_cases(lane, fn, js)
    # Array lanes
    d = lane[6:-1]
    vals = array_values(d)
    if fn.startswith("first2_"):
        shapes = [("2d:1x1:" + lab, [[v]]) for lab, v in vals] + [("2d:0x0", []), ("2d:ragged", "RAGGED")]
    else:
        shapes = [(lab, [v]) for lab, v in vals] + [("1d:empty", [])]
    out = []
    for lab, rows in shapes:
        if js:
            if rows == "RAGGED":
                out.append((lab, [{"rows": [{"ta": TA[d], "v": ["1", "2"] if d != "int64" else ["1", "2"]}, {"ta": TA[d], "v": ["1"]}]}]))
            elif fn.startswith("first2_"):
                out.append((lab, [{"rows": [{"ta": TA[d], "v": [lit(x, d) for x in r]} for r in rows]}]))
            else:
                out.append((lab, [{"ta": TA[d], "v": [lit(x, d) for x in rows]}]))
        else:
            import numpy as np
            if rows == "RAGGED":
                out.append((lab, [[np.array([1, 2], dtype=d), np.array([1], dtype=d)]]))
            else:
                out.append((lab, [np.array(rows, dtype=d) if rows else np.zeros((0, 0) if fn.startswith("first2_") else (0,), dtype=d)]))
    # r8 (Codex r7 B2): the FULL shared catalogue AS the array argument (not an element of one): `None`, a number, a
    # str, a list, any object is no buffer. CPython: `first_a_float64(None)` raises TypeError ("'NoneType' object is not
    # subscriptable"); every host refuses it loudly (the `typeof arr` arm of arrayToWasm / __array_to_wasm)
    for lab, e, v in _vals(js):
        out.append((f"arg:{lab}", [e if js else v]))
    # r9 (Codex r8 B2): every NON-LIST value as the argument (CPython's kinds: a TypeError for None / a number / a set /
    # a generator; a value for a str / bytes / tuple; a KeyError for a dict): a value that is no buffer is refused with
    # CPython's kind, TypeError, and the pinned message (`nonbuffer_message`) on every twinless host
    for lab, e, v in nonlist():
        out.append((f"arg:nonlist:{lab}", [e if js else v]))
    # a wrong-dtype buffer and a plain list
    other = "float64" if d != "float64" else "int32"
    if js:
        out += [("wrong-dtype", [{"ta": TA[other], "v": ["1"]}]), ("plain-list", [{"arr": [{"n": "1"}]}])]
    else:
        import numpy as np
        out += [("wrong-dtype", [np.array([1], dtype=other)]), ("plain-list", [[1]])]
    if fn.startswith("set0_"):
        out = [(lab, args + [enc(1 if ARR_RET[d] == "int" else 1.5)]) for lab, args in out if not lab.startswith("2d")]
    return out


# ------------------------------------------------------------------------------------------------ list containers
OK = {"int": 1, "float": 0.25, "bool": True}  # a valid element of each list lane (the `ok` of the mixed shapes)
OTHER = {"int": 2, "float": 2.0, "bool": False}  # alias_L's second list
JS_TA = {  # the JS typed-array forms of a list argument, where every element fits exactly
    "float": [("Float64Array", "float64", lambda v: type(v) is float),
              ("Float32Array", "float32", lambda v: type(v) is float and _f32_exact(v))],
    "int": [("BigInt64Array", "int64", lambda v: type(v) is int and -(2**63) <= v < 2**63),
            ("Int32Array", "int32", lambda v: type(v) is int and -(2**31) <= v < 2**31)],
}


def _f32_exact(v: float) -> bool:
    if math.isnan(v):
        # r6: a NaN fits a Float32Array only if its payload fits binary32 (the low 29 mantissa bits clear, the quiet bit
        # set); a payload NaN would be a DIFFERENT value in the caller's buffer than in the oracle's input
        b = struct.unpack(">Q", struct.pack(">d", v))[0]
        return b & ((1 << 29) - 1) == 0 and bool(b & QUIET_BIT)
    if math.isinf(v):
        return True
    try:
        return struct.unpack("<f", struct.pack("<f", v))[0] == v
    except OverflowError:
        return False


def _vals(js: bool) -> list[tuple[str, object, object]]:
    """(label, JS encoding, Python value): the catalogue, plus the JS-only values on the JS legs."""
    cat = catalogue()
    if js:
        return [(lab, js_encoding(v), v) for lab, v in cat] + [(lab, e, None) for lab, e in JS_ONLY]
    return [(lab, None, v) for lab, v in cat]


def list_shapes(t: str, e, v) -> list[tuple[str, list]]:
    """The non-empty container shapes of one element (`e` its JS encoding, `v` its Python value): one, many, mixed."""
    ok = (js_encoding(OK[t]), OK[t])
    return [("one", [(e, v)]), ("many", [(e, v)] * 3), ("ok,v", [ok, (e, v)]), ("v,ok", [(e, v), ok])]


def list_forms(t: str, js: bool, items: list) -> list[tuple[str, object]]:
    """(label prefix, argument): the buffer forms of one element list on a leg (`containers` on the server)."""
    if js:
        out = [("", {"arr": [e for e, _v in items]})]
        pys = [v for _e, v in items]
        for ta, d, fits in JS_TA.get(t, []):
            if all(fits(v) for v in pys):  # r4 (Codex r3 B3): the EMPTY typed arrays too
                out.append((f"{ta}:", {"ta": ta, "v": [lit(v, d) for v in pys]}))
        return out
    xs = [v for _e, v in items]
    return [("" if form == "list" else f"{form}:", wrap(list(xs))) for form, wrap in containers(t, xs)]


def list_cases(lane: str, fn: str, js: bool) -> list[tuple[str, list]]:
    """EVERY list kernel x EVERY catalogue element x EVERY container shape and buffer form (Codex r2 B3), plus the
    length axis (`length_cases`, Codex r3 B3)."""
    t = lane[5:-1]
    ok_arg = js_encoding(OK[t]) if js else OK[t]
    other = {"arr": [js_encoding(OTHER[t])]} if js else [OTHER[t]]
    rows: list[tuple[str, list]] = []

    def shaped(mk):
        for lab, e, v in _vals(js):
            for sh, items in list_shapes(t, e, v):
                for pre, arg in list_forms(t, js, items):
                    rows.append((f"{pre}{sh}:{lab}", mk(arg)))
    empty = list_forms(t, js, [])
    if fn.startswith(("first_", "op_", "len_", "sum_")):
        rows += [(f"{pre}[] (empty)", [arg]) for pre, arg in empty]
        shaped(lambda a: [a])
        if not fn.startswith("len_"):
            rows.append(("getter A then B", [{"getter": list(GETTERS[lane])}]) if js else ("GetitemList", [GetitemList([0.5])]))
        return rows + length_cases(lane, fn, js)
    if fn.startswith("at_"):
        # r5: the element-at kernel lives on the length x position axis (`length_cases`); here only the empty list
        zero = js_encoding(0) if js else 0
        return [(f"{pre}[] (empty)", [arg, zero]) for pre, arg in empty] + length_cases(lane, fn, js)
    if fn.startswith("set0_"):
        shaped(lambda a: [a, ok_arg])
        one = list_forms(t, js, [(js_encoding(OK[t]), OK[t])])
        for lab, e, v in _vals(js):
            val = e if js else v
            # r4 (Codex r3 B3): the assignment into EVERY buffer form, the empty ones included (CPython: IndexError
            # for an empty list, TypeError for a tuple, `set0_list_float((), 0.5)`)
            rows += [(f"{pre}assign:{lab}", [arg, val]) for pre, arg in one]
            rows += [(f"{pre}assign-empty:{lab}", [arg, val]) for pre, arg in empty]
        return rows + length_cases(lane, fn, js)
    if fn.startswith("alias_"):
        shaped(lambda a: [a, other])
        if js:
            rows += [("same-object", [{"arr": [js_encoding(OK[t])]}, {"sameas": 0}]), ("empty-first", [{"arr": []}, other])]
            rows += cross_list_cases(lane)
        else:
            rows += [("same-object", "SAME"), ("empty-first", [[], other])]
        return rows + length_cases(lane, fn, js)
    raise KeyError(f"W1 sweep: list kernel {fn!r} has no case generator")


# ------------------------------------------------------------------------------------------------ the length axis
# W1 r5 (Codex r4 B1, RCA_W1.md option (b)): the axes are DERIVED from what the code reads, never a reduced list. The
# shim's plain-Array `list[float]` fast path (`__pyF64ListIn`) has exactly two code shapes: an unrolled body of BLOCK
# slots (`for (; k + BLOCK <= n; k += BLOCK)`) and a tail. BLOCK is read from that loop in the generator's own shim (the
# same constant on every swept tree, so main and head generate the same cells; a shim whose loop changes shape fails
# here, loudly).
SHIM_SRC = HERE.parent.parent / "pythscribe" / "ffi" / "list_buffer.mjs"


def block_size(src: Path = SHIM_SRC) -> int:
    """The fast path's body width, read from `__pyF64ListIn` itself: its loop header and the unrolled slots must agree."""
    text = src.read_text(encoding="utf-8")
    a = text.index("function __pyF64ListIn(")
    body = text[a:text.index("\n}\n", a)]
    m = re.search(r"for \(; k \+ (\d+) <= n; k \+= (\d+)\)", body)
    if not m or m.group(1) != m.group(2):
        raise RuntimeError("W1 sweep: __pyF64ListIn's block loop changed shape; re-derive the length axis")
    b = int(m.group(1))
    slots = body_slots(src)
    if sorted(slots) != list(range(b)):
        raise RuntimeError(f"W1 sweep: __pyF64ListIn unrolls slots {sorted(slots)}, its loop steps {b}")
    return b


def body_slots(src: Path = SHIM_SRC) -> list[int]:
    """W1 r6 (Opus r5 B1): the STATEMENTS of `__pyF64ListIn`'s unrolled body, in source order: the slot offset j of each
    body line `x = a[k + j]; if (...) return __pyF64ListSlow(...); v[k + j] = x;` (slot 0: `x = a[k]; if`). A
    comment never counts. Each statement can be wrong on its own (a copy-paste typo in one line), so the sweep crosses
    EVERY one of them (`body_cases`), not the loop's boundaries. A duplicated offset is refused here."""
    text = src.read_text(encoding="utf-8")
    a = text.index("function __pyF64ListIn(")
    body = text[a:text.index("\n}\n", a)]
    slots = [int(j or 0) for j in re.findall(r"^    x = a\[k(?: \+ (\d+))?\]; if \(", body, flags=re.M)]
    if len(set(slots)) != len(slots):
        raise RuntimeError(f"W1 sweep: __pyF64ListIn unrolls a slot twice ({slots}); re-derive the length axis")
    return slots


BLOCK = block_size()
# the lengths that reach every shape: empty, the tail only (1, 2, B-1), exactly one body, one body + tail, two bodies,
# two bodies + tail, and a large list (many bodies; the all-ok and per-kind rows only)
LENGTHS = (0, 1, 2, BLOCK - 1, BLOCK, BLOCK + 1, 2 * BLOCK, 2 * BLOCK + 1, 1000)
# the lengths that carry the FULL catalogue at every derived position: 1000 adds no code shape (it is BLOCK-periodic
# past 2 * BLOCK + 1, which already has a tail after two whole bodies), only rows
FULL_LENGTHS = tuple(n for n in LENGTHS if 0 < n <= 2 * BLOCK + 1)


def positions(n: int) -> list[int]:
    """The slots where a block boundary or an end lies: first, last, and each side of the first two block edges."""
    return sorted({0, n - 1, *[p for p in (BLOCK - 1, BLOCK, 2 * BLOCK - 1, 2 * BLOCK) if p < n]}) if n else []


def catalogue_positions(n: int) -> list[int]:
    """Where the FULL catalogue goes (orchestrator r5 (b)): slot 0, the last slot of block 1 (BLOCK - 1), the first
    of block 2 (BLOCK), and the last element (n - 1: a tail slot, or the last body slot when BLOCK divides n)."""
    return sorted({p for p in (0, BLOCK - 1, BLOCK, n - 1) if 0 <= p < n})


def kinds(js: bool) -> list[tuple[str, object, object]]:
    """One catalogue value per element KIND, generated (never hand-picked): on the JS legs per JS encoding kind (the
    first value with each encoding key: a Number, a NaN with bits, a BigInt, a boolean, a string, null, a valueOf
    object, an opaque object, a float box, a Number wrapper, undefined); on the server per Python type."""
    seen, out = set(), []
    for lab, e, v in _vals(js):
        k = next(iter(e)) if js else type(v)
        if k not in seen:
            seen.add(k)
            out.append((lab, e, v))
    return out


def _mutations(t: str, n: int, p: int) -> list[tuple[str, dict, list]]:
    """(label, the side-effecting slot's encoding, the effect's targets) at slot p of an n-list of `ok`s: an accessor
    (every lane) and, on the float lane, a float box whose valueOf() runs the effect; each writes the NEXT slot (read
    after it: main's order makes the write visible), the PREVIOUS slot (already read: invisible), appends, or
    truncates the list right after this slot."""
    a, b = GETTERS[f"list[{t}]"]
    hows = [("get", a)] + ([("valueOf", {"box": "0.5"})] if t == "float" else [])
    out = []
    for how, val in hows:
        tag = "box" if how == "valueOf" else "get"
        if p + 1 < n:
            out.append((f"{tag} sets [{p + 1}]", {"mut": {"how": how, "val": val, "set": p + 1, "to": b}}))
        if p >= 1:
            out.append((f"{tag} sets [{p - 1}]", {"mut": {"how": how, "val": val, "set": p - 1, "to": b}}))
        out.append((f"{tag} pushes", {"mut": {"how": how, "val": val, "push": b}}))
        if p + 1 < n:  # r4 self-review: the shrinking sibling (the slots after this one are dropped)
            out.append((f"{tag} truncates", {"mut": {"how": how, "val": val, "trunc": p + 1}}))
    return out


def length_cases(lane: str, fn: str, js: bool) -> list[tuple[str, list]]:
    """The length axis x the boundary slots x the element kinds and (JS) the side effects at those slots, in every buffer
    form that holds them. Every list kernel gets the all-`ok` lists of every length; the kernels that read every element
    or the length (`sum_L`, `len_L`) also get one kind at each boundary slot, an accessor there (A then B), and a
    side effect there (`_mutations`)."""
    t = lane[5:-1]
    ok = (js_encoding(OK[t]), OK[t])
    rows: list[tuple[str, list]] = []

    def args_of(arg, n=0):
        if fn.startswith("at_"):
            return [arg, js_encoding(max(n - 1, 0)) if js else max(n - 1, 0)]
        if fn.startswith("set0_"):
            return [arg, js_encoding(OK[t]) if js else OK[t]]
        if fn.startswith("alias_"):
            return [arg, {"arr": [js_encoding(OTHER[t])]} if js else [OTHER[t]]]
        return [arg]
    for n in LENGTHS:
        if n > 2 * BLOCK + 1 and fn.startswith(("set0_", "alias_")):
            # the large list only where the kernel reads elements: set0_L / alias_L observe every element of the list
            # after the call (`x.after`), so a 1000-element row pins 1000 observations; their write-back paths are
            # reached by 0 .. 65 (two blocks + 1)
            continue
        for pre, arg in list_forms(t, js, [ok] * n):
            rows.append((f"{pre}len{n}:all-ok", args_of(arg, n)))
        if n in FULL_LENGTHS and fn.startswith(("at_", "first_")):
            # r5 (Codex r4 B1): EVERY catalogue value (and the JS-only values) at each derived position, in every
            # buffer form that holds it; `at_L(xs, p)` returns the element there, `first_L` the slot-0 element (the
            # witness: first_list_float([-0.0] + [0.25] * 31) is -0.0)
            for p in (catalogue_positions(n) if fn.startswith("at_") else [0]):
                for lab, e, v in _vals(js):
                    items = [ok] * n
                    items[p] = (e, v)
                    for pre, arg in list_forms(t, js, items):
                        idx = [js_encoding(p) if js else p] if fn.startswith("at_") else []
                        rows.append((f"{pre}len{n}@{p}:{lab}", [arg] + idx))
            if js and t == "float" and fn.startswith("at_"):
                # r5 self-review: the SLOW path (`__pyF64ListSlow`, entered at the first non-Number slot) also stores
                # every later slot; a float box at slot 0 hands the whole walk to it, so each catalogue value at each
                # later derived position is stored by the slow path (the box's value equals `ok`: the list's meaning
                # is unchanged)
                for p in [q for q in catalogue_positions(n) if q > 0]:
                    for lab, e, v in _vals(js):
                        items = [ok] * n
                        items[0] = ({"box": repr(OK[t])}, OK[t])
                        items[p] = (e, v)
                        rows.append((f"len{n}@{p}:{lab} after box@0", [{"arr": [x for x, _v in items]}, js_encoding(p)]))
        if not fn.startswith(("sum_", "len_")):
            continue
        for p in positions(n):
            for lab, e, v in kinds(js):
                items = [ok] * n
                items[p] = (e, v)
                for pre, arg in list_forms(t, js, items):
                    rows.append((f"{pre}len{n}@{p}:{lab}", [arg]))
            if js:
                g = [ok[0]] * n
                g[p] = {"getat": list(GETTERS[lane])}
                rows.append((f"len{n}@{p}:getter A then B", [{"arr": g}]))
                for lab, slot in _mutations(t, n, p):
                    m = [ok[0]] * n
                    m[p] = slot
                    rows.append((f"len{n}@{p}:{lab}", [{"arr": m}]))
    return rows



def body_filler(i: int) -> float:
    """r6: the DISTINCT filler of slot i (i + 0.25: exact in binary64 and float32, and no catalogue value), so a store
    into the wrong slot, a swap or a skipped store changes the value observed there."""
    return i + 0.25


def body_cases(lane: str, fn: str) -> list[tuple[str, list]]:
    """W1 r6 (Opus r5 B1, RCA_W1.md section 5 option (b)): EVERY statement of the shim's unrolled body (`body_slots()`,
    read from `__pyF64ListIn`) x the FULL catalogue and the JS-only values. The list has 2 * BLOCK + 1 elements, so each
    statement runs twice (k = 0 and k = BLOCK) and the tail runs after two bodies: every slot 0 .. 2 * BLOCK holds each
    value once. Every other slot holds its distinct filler (`body_filler`). `at_L(xs, p)` observes the value at p
    (bits, type, identity); `sum_L(xs)` observes every slot at once (a filler clobbered by a misdirected or
    swapped store changes the sum; an accessor at each slot, A then B, catches a statement that reads its slot twice).
    The all-filler list is observed at EVERY slot (`at_L(xs, i)`). Only the plain-Array
    form on the shim legs: the one path into `__pyF64ListIn` (a TypedArray takes the native `set`; the glue and the
    server marshal by their own code). The runner gives each of these calls a FRESH buffer (`fresh`: the linear memory
    above `__heap_ptr` is poisoned before the call), so a skipped store never reads back the previous call's value."""
    if lane != "list[float]" or not fn.startswith(("at_", "sum_")):
        return []
    slots = body_slots()
    n = 2 * BLOCK + 1
    every = sorted({k + j for k in (0, BLOCK) for j in slots} | set(range(2 * BLOCK, n)))
    if every != list(range(n)):
        raise RuntimeError(f"W1 sweep: the body statements {slots} do not reach every slot of a {n}-list")
    fill = [js_encoding(body_filler(i)) for i in range(n)]
    rows: list[tuple[str, list]] = []
    if fn.startswith("at_"):
        rows += [(f"body{n}:filler@{i}", [{"arr": list(fill)}, js_encoding(i)]) for i in every]
    else:
        rows.append((f"body{n}:filler", [{"arr": list(fill)}]))
        # an ACCESSOR at every statement (A on the first read, B after): a statement that reads its slot twice stores
        # B, and the sum sees it (`at_L` would read the slot again to observe identity, so the sum observes it)
        for p in every:
            items = list(fill)
            items[p] = {"getat": list(GETTERS[lane])}
            rows.append((f"body{n}@{p}:getter A then B", [{"arr": items}]))
    for p in every:
        for lab, e, _v in _vals(True):
            items = list(fill)
            items[p] = e
            rows.append((f"body{n}@{p}:{lab}", [{"arr": items}] + ([js_encoding(p)] if fn.startswith("at_") else [])))
    return rows

# ------------------------------------------------------------------------------------------------ the slow-path axis
# W1 r7 (Codex r6 B1): the slow path's element kinds are DERIVED from the branches the shim applies to the value it
# read, crossed with the POSITION relative to the switch into the slow path (the slot before it: the fast path's store;
# the switch slot; the first slot after it; the last slot, where `++k >= n` ends the walk) at every switch point the
# fast path derives (slot 0, the last statement of body 1, the first of body 2, the tail), and with the catalogue.
# W1 r9 (Codex r8 B1; the coverage policy, plans/RCA_W1.md section 8): the boundary no longer CONVERTS a foreign object
# (the r8 ToPrimitive model and its hook axis are deleted). The axis is ADMIT / REFUSE: every element kind derived from
# the admission rule's branches (`__pyF64Box`, `admission_branches()`), judged on the value, the exact refusal and the
# call counts of every hook the kind carries (ZERO on every kind: the boundary calls none). W1 r10 (Codex r9 B1): r9's
# residual (`proto-proxy-box`, a Proxy prototype inspected through its traps) is closed by the trusted registry.
SLOW_B = {"n": "1234.5"}  # an index accessor's LATER answers (no catalogue or filler value)


def _fn_body(name: str, src: Path = SHIM_SRC) -> str:
    text = src.read_text(encoding="utf-8")
    a = text.index(f"function {name}(")
    return text[a:text.index("\n}\n", a)]


def slow_branches(src: Path = SHIM_SRC) -> list[str]:
    """The statements `__pyF64ListSlow` applies to the value it read, in source order (the derivation's input). The
    kinds below are generated for exactly this list; a shim whose slow path does anything else fails here, loudly."""
    body = _fn_body("__pyF64ListSlow", src)
    got = [ln.strip() for ln in body.splitlines()[2:-1] if ln.strip() not in ("else {", "}")]
    want = ['if (typeof x === "number") v[k] = x;', "const f = __pyF64Box(x);",
            "if (f === undefined) { __pyF64Refused = x; return ~k; }", "v[k] = f;",
            # e29d4: the store read back (a growth caused by the read of this slot detached the view: re-derived, the
            # same value stored again); no element kind decides it, a growth does (the e29d generators reach it)
            "if (v[k] === undefined) { v = __pyF64Redo(); continue; }", "if (++k >= n) return n;", "x = a[k];"]
    if got != want:
        raise RuntimeError(f"W1 sweep: __pyF64ListSlow's branches changed ({got}); re-derive the element kinds")
    return got


# The admission rule's tests, in source order, each with the generated kinds that decide it (the derivation table):
# every test is reached true and false by some kind, so a mutant of any one of them changes a generated row.
# W1 r10 (Codex r9 B1, plans/RCA_W1.md section 9): the rule is TRUSTED, two tests, no structural read of the element.
# W1 r11 (plans/RCA_W1.md section 10): a registered CLASS checker decides the brand; the stored-value read then refuses
# a branded object that is not a Number (`forged-brand`: a class with an exactly-shaped checker that does not extend
# Number; its `thisNumberValue` throws, no trap).
ADMISSION = [
    ("!__pyFloatBoxHas(x)", ["box", "box-sub", "new-Number", "setproto-number-box", "base-proto-number",
                             "proto-proxy-box", "proxy-box", "create-box-proto", "symbol", "cat:None", "cat:'a'",
                             "cat:True", "cat:2**63"]),
    ("?try { return __pyNumData(x); } catch (e) { return undefined; }", ["box", "box-sub", "forged-brand"]),
]


def admission_branches(src: Path = SHIM_SRC) -> list[str]:
    """The tests of `__pyF64Box`, parsed from the shim (each `if (...) return`, and the `try`), in source order. They
    must be exactly `ADMISSION`'s: a changed rule fails here, loudly (re-derive the kinds)."""
    body = _fn_body("__pyF64Box", src)
    tests = []
    for ln in body.splitlines()[1:]:
        st = ln.strip()
        if st.startswith("//"):
            continue
        if st.startswith("if ("):
            tests.append(st[4:st.index(") return")])
        elif st and st != "return __pyNumData(x);":
            tests.append("?" + st)
    want = [t for t, _k in ADMISSION]
    if tests != want:
        raise RuntimeError(f"W1 sweep: __pyF64Box's tests changed ({tests}); re-derive the admission kinds")
    return tests


# (label, admitted) for every non-Number element kind the runner builds (`{adm: {k, v}}`, _w1_runner_js.py): every hook
# a kind carries is a STATEFUL function or accessor that COUNTS its calls (`<slot>:<name>`), every Proxy counts every
# trap (`<slot>:trap.<trap>:<key>`); a `-throw` Proxy counts and THROWS from every trap. W1 r10: admitted == REGISTERED
# (r11: its class carries the private brand and registered its checker: the runner's box class is the emitted `__PyFloatW` text with THE registry
# helper), read by
# its stored value; the expected count is ZERO for every kind, with no exception mechanism (`ADM_HOOKS` is deleted).
ADM_KINDS = [
    ("box", True),                         # the box (a Number subclass registered by its constructor)
    ("box-sub", True),                     # a subclass of it (its constructor runs the box's: registered)
    ("box-own-valueOf", True),             # a box with an own valueOf (counted; never called: the stored value)
    ("box-own-toString", True),
    ("box-own-toPrimitive", True),
    ("box-own-toPrimitive-null", True),    # Codex r8 B1's branch: `@@toPrimitive = null` (never looked at)
    ("box-own-brand", True),               # a box with an own counted `__pyfloat__` getter (never read)
    ("box-own-getters", True),             # brand, @@toPrimitive, valueOf, toString as own counted getters
    ("box-sub-valueOf", True),             # a box subclass overriding valueOf (counted)
    ("box-sub-toString", True),
    ("box-sub-toPrimitive-getter", True),  # a box subclass with a counted `get [Symbol.toPrimitive]`
    ("box-proto-proxy", True),             # a box whose prototype was then set to a counting Proxy (no trap runs)
    ("box-proto-proxy-throw", True),       # ... to a Proxy whose every trap counts and throws
    ("box-proto-null", True),              # a box whose prototype was then set to null
    ("box-frozen", True),                  # a frozen box
    ("proto-proxy-box", False),            # Codex r9 B1: `new Number` whose prototype is a counting Proxy of the box's
    ("proto-proxy-box-throw", False),      # Codex r9 B1's witness: ... a Proxy whose every trap counts and throws
    ("proto-proxy-chain", False),          # `new Number` -> a plain object -> a counting Proxy of the box prototype
    ("setproto-number-box", False),        # `Object.setPrototypeOf(new Number(v), <the box prototype>)`
    ("setproto-plain-box", False),         # `Object.setPrototypeOf({valueOf: counted}, <the box prototype>)`
    ("create-box-proto", False),           # `Object.create(<the box prototype>)` (no [[NumberData]], unregistered)
    ("base-proto-number", False),          # `Object.setPrototypeOf(new Number(v), <the shared box BASE prototype>)`
    ("new-Number", False),                 # `new Number(v)`: a Number wrapper
    ("numsub", False),                     # an unbranded Number subclass
    ("numsub-data-brand", False),          # a Number subclass whose prototype has a DATA `__pyfloat__: true`
    ("numsub-brand", False),               # a Number subclass with the brand GETTER but no registration (r9 admitted)
    ("number-null-proto", False),          # a Number object with a null prototype
    ("proxy-box", False),                  # a counting Proxy of a box
    ("proxy-box-throw", False),            # a Proxy of a box whose every trap counts and throws
    ("proxy-plain", False),                # a counting Proxy of a plain object
    ("proxy-plain-throw", False),          # a Proxy of a plain object whose every trap counts and throws
    ("plain-valueOf", False),              # a plain object with a counted valueOf
    ("plain-brand-valueOf", False),        # r8's branded valueOf object: a counted brand getter + valueOf
    ("plain-toPrimitive", False),          # a plain object with a counted Symbol.toPrimitive
    ("plain-brand-toPrimitive-null", False),  # branded, `@@toPrimitive = null`, a counted valueOf
    ("function", False),                   # a function object with a counted valueOf
    ("symbol", False),                     # a Symbol
    ("forged-brand", False),               # r11: a class with an exactly-shaped, REGISTERED checker that does not extend
                                           # Number (counted valueOf): attested by the registry, no [[NumberData]]
]
ADMITTED = {k for k, ok in ADM_KINDS if ok}


def adm(kind: str, e: dict) -> dict:
    return {"adm": {"k": kind, "v": e}}


def adm_meaning(e: dict):
    """An {adm} element's Python meaning: an admitted kind is its float value; a refused kind is an opaque object (the
    oracle is handed something no `list[float]` holds; the host's refusal is a documented loud TypeError)."""
    a = e["adm"]
    if a["k"] in ADMITTED:
        return float(js_meaning(a["v"], "float"))
    return Opaque()


def spec_element(x, slot: int, counts: dict, ed: str = "float") -> tuple[bool, object]:
    """The shim's steps on the value `x` read from the slot: (True, meaning) admitted, (False, meaning) refused. A Number
    crosses as is; an {adm} kind by `ADMITTED`, its hooks never called (r10: no exception); every
    other value by its meaning (a float is admitted). The int and bool lanes apply only their primitive check."""
    if ed != "float":
        v = js_meaning(x, ed)
        return (type(v) is bool) if ed == "bool" else (type(v) is int), v
    if isinstance(x, dict) and "adm" in x:
        return x["adm"]["k"] in ADMITTED, adm_meaning(x)
    v = js_meaning(x, "float")
    return isinstance(v, float), v


def spec_walk(items: list, ed: str = "float", parr: bool = False) -> tuple[dict, int | None, Exception | None]:
    """The single-read walk of the whole list (main's element order, W1 r4): slot i is read once (an accessor's getter
    called once: `i:slot.get`; a Proxy ARRAY's `get` trap once: `i:arr.get`), checked before slot i + 1 is read; the
    walk STOPS at the first refused slot (no later slot is read) or at a raise. Returns (counts, the refused slot or
    None, the raise or None)."""
    counts: dict = {}
    items = list(items)
    i = 0
    while i < len(items):
        it = items[i]
        if parr:
            counts[f"{i}:arr.get"] = counts.get(f"{i}:arr.get", 0) + 1
        if isinstance(it, dict) and "mut" in it:  # a side-effecting slot (uncounted): its effect on THIS list lands first
            m = it["mut"]
            x = m["val"]
            if m["how"] == "get" and "on" not in m:
                if "set" in m:
                    items[m["set"]] = m["to"]
                if "push" in m:
                    items.append(m["push"])
                if "trunc" in m:
                    del items[m["trunc"]:]
            if m["how"] != "get":
                i += 1  # r10: a registered box is admitted by its stored value; its valueOf (the effect) never runs
                continue
        elif isinstance(it, dict) and "getat" in it:
            counts[f"{i}:slot.get"] = counts.get(f"{i}:slot.get", 0) + 1
            x = it["getat"][0]
        elif isinstance(it, dict) and it.get("thr") == "get":
            counts[f"{i}:slot.get"] = counts.get(f"{i}:slot.get", 0) + 1
            return counts, None, HostRaise(THROW_MSG["get"])
        else:
            x = it
        ok, _v = spec_element(x, i, counts, ed)
        if not ok:
            return counts, i, None
        i += 1
    return counts, None, None


def hooked(args) -> bool:
    """Does a call hold a counted hook (an accessor slot, a throwing slot, an {adm} element, a Proxy array)? Its row
    observes `x.hooks` (the shim legs)."""
    def walk(e):
        if isinstance(e, dict):
            return bool({"getat", "thr", "adm", "parr"} & e.keys()) or any(walk(v) for v in e.values())
        if isinstance(e, list):
            return any(walk(v) for v in e)
        return False
    return any(walk(a) for a in args)


def spec_hooks(args, pt: list[str]) -> str:
    """The model's `x.hooks`: the counts of every plain-Array argument's single-read walk, in argument order (a list
    is walked only when the previous lists crossed), as one canonical JSON string."""
    counts: dict = {}
    for a, decl in zip(args, pt):
        if isinstance(a, dict) and ("arr" in a or "parr" in a):
            c, stop, err = spec_walk(a.get("arr", a.get("parr")), elem_decl(decl), "parr" in a)
            counts.update(c)
            if stop is not None or err is not None:
                break
    return json.dumps(dict(sorted(counts.items())), sort_keys=True)


def slow_kinds() -> list[tuple[str, object, str]]:
    """(kind label, encoder of the value <enc>, the branch): a plain Number, an index accessor of one (`get-chg`) and of
    a box (`get-chg-box`), and every {adm} kind (`ADM_KINDS`), admitted or refused. Checked against the shim first."""
    slow_branches()
    admission_branches()
    out = [("num", lambda e: e, "number"), ("get-chg", lambda e: {"getat": [e, SLOW_B]}, "number"),
           ("get-chg-box", lambda e: {"getat": [adm("box", e), adm("box", SLOW_B)]}, "admit")]
    for k, ok in ADM_KINDS:
        out.append((k, (lambda e, k=k: adm(k, e)), "admit" if ok else "refuse"))
    return out


SLOW_THROWS = [("throw-read", {"thr": "get"})]


def slow_numeric() -> list[tuple[str, dict, float]]:
    """(label, Number encoding, value): every catalogue value that is a float."""
    return [(lab, num_lit(float(v)), float(v)) for lab, v in catalogue() if isinstance(v, float)]


def slow_probes(full: bool = True) -> list[tuple[str, dict]]:
    """Every probe element: each kind x every float of the catalogue (an index accessor `get-chg` answers ELEMENTS: the
    full catalogue), the FULL catalogue and the JS-only values as they are (`cat:`), and the throwing read.
    `full=False` (behind a switch other than `box`): every kind x 0.5 and -0.0."""
    num = [(lab, e) for lab, e, _v in slow_numeric()]
    few = [(lab, e) for lab, e, _v in slow_numeric() if lab in ("0.5", "-0.0")]
    out = []
    elems = [(lab, e) for lab, e, _v in _vals(True)]
    for kl, enc, _br in slow_kinds():
        vals = (elems if kl == "get-chg" else num) if full else few
        out += [(f"{kl}({lab})", enc(e)) for lab, e in vals]
    if full:
        out += [(f"cat:{lab}", e) for lab, e, _v in _vals(True)]
    return out + SLOW_THROWS


def slow_switches() -> list[tuple[str, object, bool]]:
    """(label, encoder of the slot's filler value, the walk continues) for the element that hands the walk to the slow
    path: one per kind that is not a plain Number (the list's meaning is unchanged where it is admitted), plus the
    refused non-objects (null, undefined, a string)."""
    out = [(kl, enc, br == "admit") for kl, enc, br in slow_kinds() if br in ("admit", "refuse")]
    out += [("null", lambda e: {"nul": 1}, False), ("undefined", lambda e: {"undef": 1}, False),
            ("str", lambda e: {"str": "a"}, False)]
    return out


def slow_cases(lane: str, fn: str) -> list[tuple[str, list]]:
    """The slow-path cross product (r7; r9 the admit/refuse kinds), on `at_L(xs, p)` (the value at the probe slot: bits,
    type) over a 2 * BLOCK + 1 list of distinct fillers, every row also judged on the hooks' call counts (`x.hooks`):
      * every probe AT the switch slot s (the probe itself enters the slow path, or the fast path stores it), also with
        the list a counting Proxy of the Array (`parr`: its index `get` trap read once per slot);
      * an index accessor in the fast-path PREFIX (slot s - 1, read by the fast path) before every switch;
      * an ADMITTED switch at s x the probes at s + 1 and n - 1 (the slow path's stores): behind `box` every probe,
        behind every other admitted kind every kind x 0.5 / -0.0;
      * a REFUSED switch at s x a throwing accessor at s + 1 and n - 1 (the walk stops at the refusal: no later slot
        is read; CPython reads none either), and x a plain probe (the refusal is observed).
    Switch points: slot 0, BLOCK - 1, BLOCK, 2 * BLOCK (the tail): the fast path's entries into the slow path."""
    if lane != "list[float]" or not fn.startswith("at_"):
        return []
    n = 2 * BLOCK + 1
    fill = [js_encoding(body_filler(i)) for i in range(n)]
    probes, few = slow_probes(), slow_probes(full=False)
    rows: list[tuple[str, list]] = []

    def row(lab, items, p, key="arr"):
        rows.append((lab, [{key: items}, js_encoding(p)]))
    for s in (0, BLOCK - 1, BLOCK, 2 * BLOCK):
        for pl, pe in probes:  # the probe at the switch slot
            items = list(fill)
            items[s] = pe
            row(f"slow{n}@{s}:{pl}", items, s)
            if not pl.startswith(("cat:", "get-chg(")):
                row(f"pslow{n}@{s}:{pl}", list(items), s, "parr")
        for sl, senc, cont in slow_switches():
            sw = senc(js_encoding(body_filler(s)))
            after = sorted({q for q in (s + 1, n - 1) if s < q < n})
            if cont:
                for p in sorted({s - 1, *after} - {-1}):
                    for pl, pe in (probes if sl == "box" else few):
                        items = list(fill)
                        items[s] = sw
                        items[p] = pe
                        row(f"slow{n}:{sl}@{s},{pl}@{p}", items, p)
            else:
                for p in after:
                    for pl, pe in SLOW_THROWS + [("cat:0.5", js_encoding(0.5))]:
                        items = list(fill)
                        items[s] = sw
                        items[p] = pe
                        row(f"slow{n}:{sl}@{s},{pl}@{p}", items, p)
    return rows


# W1 r10 (Codex r9 B2, plans/RCA_W1.md section 9 option (b)): THE 4-way cross product of the slow path's axes. r9's
# `hook_length_cases` fixed every kind's value at 0.5 and met the catalogue only at length 65, so a conditional
# sign-loss mutant of the slow-path store survived (Codex's witness: a 32-element list, `box-sub(-0.0)` at 31). Here
# every KIND (`slow_kinds()`, derived from the shim's rule) x every float VALUE of the shared catalogue
# (`slow_numeric()`) x every LENGTH class (`FULL_LENGTHS`) x every POSITION class (`positions(n)`) x the slow-path
# CONTEXT of the slot: the element is the switch itself ("alone"), the slow path entered at slot 0 by a box ("box@0"),
# or entered on the slot just before ("box@p-1"). `cross_combinations()` asserts the product is complete.
CROSS_CONTEXTS = ("alone", "box@0", "box@p-1")


def cross_rows() -> list[tuple[tuple, str, list]]:
    """((kind, value, n, p, context), label, items) for every cell of the product (a context needing p > 0 skips p = 0)."""
    out = []
    for n in FULL_LENGTHS:
        fill = [js_encoding(body_filler(i)) for i in range(n)]
        for p in positions(n):
            for ctx in CROSS_CONTEXTS:
                if (ctx != "alone" and p == 0) or (ctx == "box@p-1" and p == 1):
                    continue  # no slot before 0; at p = 1 "box@p-1" IS "box@0" (one row)
                s = None if ctx == "alone" else (0 if ctx == "box@0" else p - 1)
                for kl, enc, _br in slow_kinds():
                    for vl, ve, _v in slow_numeric():
                        items = list(fill)
                        if s is not None:
                            items[s] = adm("box", js_encoding(body_filler(s)))
                        items[p] = enc(ve)
                        lab = f"cross{n}@{p}:{kl}({vl})" if s is None else f"cross{n}:box@{s},{kl}({vl})@{p}"
                        out.append(((kl, vl, n, p, ctx), lab, items))
    return out


def cross_combinations() -> int:
    """The completeness check: every (kind, value, length, position) combination, and every context where it applies,
    has a row; and the labels are distinct. Returns the row count. RED (RuntimeError) on a missing cell."""
    rows = cross_rows()
    got = {k for k, _l, _i in rows}
    if len({lab for _k, lab, _i in rows}) != len(rows):
        raise RuntimeError("W1 sweep: duplicate cross-product labels")
    for kl, _e, _b in slow_kinds():
        for vl, _ve, _v in slow_numeric():
            for n in FULL_LENGTHS:
                for p in positions(n):
                    for ctx in CROSS_CONTEXTS:
                        c = "box@0" if (ctx == "box@p-1" and p == 1) else ctx
                        if (ctx == "alone" or p > 0) and (kl, vl, n, p, c) not in got:
                            raise RuntimeError(f"W1 sweep: the cross product misses {(kl, vl, n, p, ctx)}")
    return len(rows)


def cross_cases(lane: str, fn: str) -> list[tuple[str, list]]:
    """`at_L(xs, p)` over every cell of `cross_rows()` (the plain-Array float lane; the shim legs)."""
    if lane != "list[float]" or not fn.startswith("at_"):
        return []
    return [(lab, [{"arr": items}, js_encoding(p)]) for (_k, _v, _n, p, _c), lab, items in cross_rows()]


def cross_list_cases(lane: str) -> list[tuple[str, list]]:
    """r7 (measured coverage, `call`'s per-list length check): a read of list 0's element RESIZES list 1 between list 1's
    allocation and its write (an accessor that appends to or truncates the OTHER list). Every host refuses a moved
    length loudly; CPython's kernel sees the resized list. r9: the float lane's float box with a side-effecting valueOf
    (r7's second kind) is refused at the boundary (an own valueOf), so its effect never runs: kept, as a refusal row."""
    t = lane[5:-1]
    a, b = GETTERS[lane]
    hows = [("get", a)] + ([("valueOf", {"box": "0.5"})] if t == "float" else [])
    rows = []
    for how, val in hows:
        tag = "box" if how == "valueOf" else "get"
        for eff, m in (("pushes", {"push": b}), ("truncates", {"trunc": 0})):
            slot = {"mut": {"how": how, "val": val, "on": 1, **m}}
            rows.append((f"{tag} {eff} arg1", [{"arr": [slot]}, {"arr": [js_encoding(OTHER[t])]}]))
    return rows


# ------------------------------------------------------------------------------------------------ the host-ABI axis
# W1 r8 (Codex r7 B2, plans/RCA_W1.md section 7 option (b)): the contract arms of `call`, `settleCall` and `__pyOvfError`
# (the changed functions measured WHOLE) are reached by GENERATED rows. The axis is derived from what `call` reads:
# its parameters (the export name, the param types, the argument count, `opts.returnType` / `readBack` / `frozen`),
# the shim's ABI tables (`ELEM_BYTES`, `SCALAR_PARAMS`, `SCALAR_RETURNS`, `LIST_RETURNS`), the export record `call`
# and `settleCall` read (the function, `__alloc`, `__heap_ptr`, `__err_code`, `memory`, `rows`), and the status
# channels' code tables (`__REFUSAL_REASONS`, `__OVF_CAUSES`), each parsed from the shim. Each row's outcome is the
# contract's exact text (a value where the call succeeds: CPython's, through the same kernel).
def _shim_text(src: Path = SHIM_SRC) -> str:
    return src.read_text(encoding="utf-8")


def refusal_reasons(src: Path = SHIM_SRC) -> dict[int, str]:
    m = re.search(r"const __REFUSAL_REASONS = \{(.*?)\};", _shim_text(src))
    if not m:
        raise RuntimeError("W1 sweep: the shim has no __REFUSAL_REASONS table")
    return {int(k): v for k, v in re.findall(r'(\d+): "([\w-]+)"', m.group(1))}


def ovf_causes(src: Path = SHIM_SRC) -> dict[int, tuple[str, str]]:
    text = _shim_text(src)
    a = text.index("const __OVF_CAUSES = {")
    body = text[a:text.index("\n};", a)]
    out = {int(c): (n, x) for c, n, x in re.findall(r'(\d+): \{ name: "(\w+)", text: "(.*?)"', body)}
    if not out:
        raise RuntimeError("W1 sweep: the shim has no __OVF_CAUSES table")
    return out


def table(name: str, src: Path = SHIM_SRC) -> list[str]:
    """An exported Set of the shim (its literal members, in order; `...LIST_RETURNS` expanded)."""
    text = _shim_text(src)
    m = re.search(rf"export const {name} = new Set\(\[(.*?)\]\);", text)
    out = []
    for part in [x.strip() for x in m.group(1).split(",")]:
        out += table(part[3:], src) if part.startswith("...") else [json.loads(part)]
    return out


HEAP_LIMIT = 2**32 - 8  # the module's (`crates/pyths_codegen_wasm/src/abi.rs`); a longer request never crosses
HEAP_EXHAUSTED = 4  # `__ovf`'s cause for it


def elem_bytes(src: Path = SHIM_SRC) -> dict[str, int]:
    """The shim's `ELEM_BYTES` table: each list lane's element size."""
    m = re.search(r"export const ELEM_BYTES = \{(.*?)\};", _shim_text(src), re.S)
    out = {k: int(v) for k, v in re.findall(r'"(list\[\w+\])": (\d+)', m.group(1))} if m else {}
    if not out:
        raise RuntimeError("W1 sweep: the shim has no ELEM_BYTES table")
    return out


def _err(typ: str, msg: str) -> dict:
    """The contract's raise: the JS error's name (as the judge maps it) and its FULL message; a JS Error carries no
    Python args, so the want's are CPython's form (the `V8 wire` reason admits exactly that field)."""
    return norm({"kind": "raise", "type": _exc_type(typ), "str": msg, "args": repr((msg,))})


def abi_cases(mode: str) -> list[tuple[str, str, list[str], str, dict, object]]:
    """(label, fn, param types, return type, the call's extra fields, the want: a contract raise, or ("py", args): the
    kernel's CPython result). `mode` "shim" (every row) or "glue" (the status channels through the glue's instance)."""
    reasons, causes = refusal_reasons(), ovf_causes()
    rows: list = []
    f1 = [{"arr": [js_encoding(0.5)]}]
    if mode == "shim":
        rets = ", ".join(table("SCALAR_RETURNS"))
        rows += [
            ("no-such-export", "w1_missing", ["int"], "int", {"args": [js_encoding(1)]},
             _err("Error", "pythscribe ffi: wasm exports no function named w1_missing")),
            ("arity", "ident_int", ["int"], "int", {"args": [js_encoding(1), js_encoding(2)]},
             _err("Error", "pythscribe ffi: ident_int takes 1 params, got 2 args")),
            ("returnType-default", "ident_int", ["int"], "int", {"args": [js_encoding(5)], "opts": {}}, ("py", [5])),
            ("returnType-unknown", "ident_int", ["int"], "int", {"args": [js_encoding(5)], "opts": {"returnType": "complex"}},
             _err("Error", f"pythscribe ffi: ident_int: unsupported return type complex (the shim returns {rets}); refused, "
                           "never decoded as undefined")),
            ("readBack-scalar", "ident_int", ["int"], "int", {"args": [js_encoding(5)], "opts": {"returnType": "int", "readBack": [0]}},
             _err("Error", "pythscribe ffi: readBack index 0 is not a list or array param")),
            ("rows-null", "ident_int", ["int"], "int", {"args": [js_encoding(5)], "kwrap": {"rows": None}}, ("py", [5])),
            ("rows-null-frozen", "ident_int", ["int"], "int",
             {"args": [js_encoding(5)], "kwrap": {"rows": None}, "opts": {"returnType": "int", "frozen": True}},
             _err("Error", "pythscribe ffi: ident_int: the descriptor's frozen bit is true; only `false` exists in this "
                           "version; refused")),
            ("no-heap-ptr-scalar", "ident_int", ["int"], "int", {"args": [js_encoding(5)], "kwrap": {"omit": ["__heap_ptr"]}}, ("py", [5])),
            ("no-memory-scalar", "ident_int", ["int"], "int", {"args": [js_encoding(5)], "kwrap": {"omit": ["memory"]}}, ("py", [5])),
            ("no-err-code", "ident_int", ["int"], "int", {"args": [js_encoding(5)], "kwrap": {"omit": ["__err_code"]}}, ("py", [5])),
            ("int-as-number", "ident_int", ["int"], "int", {"args": [js_encoding(5)], "fault": {"fn": "ident_int", "how": "num"}}, ("py", [5])),
            ("alloc-skew", "first_list_float", ["list[float]"], "float", {"args": f1, "fault": {"alloc": "skew"}},
             _err("Error", "pythscribe ffi: list 0 of first_list_float landed at unaligned offset 4; the allocator layout changed")),
            ("hdr-drift", "set0_list_float", ["list[float]", "float"], "None",
             {"args": f1 + [js_encoding(0.25)], "fault": {"fn": "set0_list_float", "how": "hdr", "arg": 0}},
             {**_err("Error", "pythscribe ffi: set0_list_float: writeback-length-drift: list param 0 was passed with 1 "
                              "element(s) but the module's list header now says 2 (a length-changing escape, e.g. an "
                              "in-place append); refused, nothing written back")}),
            ("noarm", "ident_int", ["int"], "w1-noarm", {"args": [js_encoding(5)], "tableAdd": "w1-noarm"},
             _err("Error", "pythscribe ffi: ident_int: the return decode has no arm for w1-noarm; refused")),
        ]
        for t in [x for x in ("dict", "list[str]", "tuple", "Array[complex128]") if x not in table("SCALAR_PARAMS")]:
            rows.append((f"param-type:{t}", "ident_int", [t], "int", {"args": [js_encoding(1)]},
                         _err("Error", f"pythscribe ffi: unsupported param type {t} (param 0 of ident_int)")))
        for omit in (["__alloc"], ["__heap_ptr"]):
            rows.append((f"no{omit[0]}", "first_list_float", ["list[float]"], "float", {"args": f1, "kwrap": {"omit": omit}},
                         _err("Error", "pythscribe ffi: first_list_float has list/array/str params but the wasm exports "
                                       "no __alloc/__heap_ptr")))
        lists = {"list[float]": ([0.5, -0.0], 8, False), "list[int]": ([1, 2**53], 8, True), "list[bool]": ([True, False], 4, False)}
        for rt in table("LIST_RETURNS"):
            vals, esize, big = lists[rt]
            enc = [js_encoding(v) if rt == "list[float]" else v for v in vals]
            rows.append((f"list-return:{rt}", "ident_int", ["int"], rt,
                         {"args": [js_encoding(5)], "fault": {"fn": "ident_int", "how": "listret", "vals": enc,
                                                              "esize": esize, **({"big": True} if big else {})}},
                         ("value", vals)))
    # the status channels (every host: the shim, the twin glue, the twinless edge glue)
    rows.append(("trap", "ident_int", ["int"], "int", {"args": [js_encoding(5)], "fault": {"fn": "ident_int", "how": "trap"}},
                 ("twin-or", _err("WasmTrap", "the @wasm kernel trapped (w1: unreachable); refused, nothing written back "
                                              "(no JS re-run on this path)"))))
    rows.append(("jserr", "ident_int", ["int"], "int", {"args": [js_encoding(5)], "fault": {"fn": "ident_int", "how": "jserr"}},
                 _err("TypeError", "w1: the export threw a JS error")))
    for code in [*sorted(reasons), max(reasons) + 1]:
        reason_ = reasons.get(code, f"unknown-reason-{code}")
        rows.append((f"refuse:{code}", "ident_int", ["int"], "int",
                     {"args": [js_encoding(5)], "fault": {"fn": "ident_int", "how": "refuse", "code": code}},
                     _err("PythscribeRefused", f"the @wasm kernel refused to compute this value ({reason_}, refusal code "
                                               f"{code}): CPython returns a value the WASM lowering cannot represent exactly; "
                                               "refused, never rerouted to the JS twin")))
    # a trap with the overflow flag set: cause 4 (the kernel set it just before trapping on an allocation it cannot hold)
    # is CPython's MemoryError; any other cause is not a trap's, so the trap is reported as a trap
    for code in [*sorted(causes), max(causes) + 1]:
        want = _err("MemoryError", "") if code == HEAP_EXHAUSTED else _err(
            "WasmTrap", "the @wasm kernel trapped (w1: unreachable); refused, nothing written back (no JS re-run on this path)")
        rows.append((f"trap-ovf:{code}", "ident_int", ["int"], "int",
                     {"args": [js_encoding(5)], "fault": {"fn": "ident_int", "how": "trap-ovf", "code": code}}, ("twin-or", want)))
    # the heap limit, per list lane: the longest list whose block is an admitted request (the module cannot hold it), and
    # one element more (refused before the crossing). The shim refuses both sides from the length alone; it is given the
    # longer one only (the other is first read into storage of its own, 4 GiB of it)
    for lane, esize in elem_bytes().items():
        most = (HEAP_LIMIT - 8) // esize
        for n in ([most + 1] if mode == "shim" else [most, most + 1]):
            s = lane.replace("[", "_").replace("]", "")
            rows.append((f"heap:{lane}:{n}", f"len_{s}", [lane], "int", {"args": [{"sparse": n}]},
                         ("twin-or", _err("MemoryError", ""), [range(n)])))
    for code in [*sorted(causes), max(causes) + 1]:
        name, text = causes.get(code, ("OverflowError", f"the @wasm kernel set the overflow flag with an unknown cause code "
                                                        f"{code}; refused, nothing written back"))
        rows.append((f"ovf:{code}", "ident_int", ["int"], "int",
                     {"args": [js_encoding(5)], "fault": {"fn": "ident_int", "how": "ovf", "code": code}},
                     ("twin-or", _err(name, text))))
    return rows


def abi_rows(leg: str, mode: str, path: Path, wasm: Path, work: Path, ns) -> list[dict]:
    """Run the host-ABI axis on one leg (its own process: the instantiate hook is installed before any module loads)."""
    cases = abi_cases("shim" if mode == "shim" else "glue")
    calls = []
    for lab, fn, pt, ret, extra, _want in cases:
        c = {"fn": fn, "types": pt, "observe": True, **extra}
        if mode == "glue":
            c["glue"] = str(path)
        else:
            c.update({"wasm": str(wasm)})
            c.setdefault("opts", {"returnType": ret})
        calls.append(c)
    spec = {"mode": mode, "abi": True, "calls": calls}
    if mode != "glue":
        spec["shim"] = str(path)
    res = run_js(spec, work)
    out = []
    model = "v8" if mode == "glue" else "wire"
    twin = leg == "glue-twin"
    for (lab, fn, pt, ret, extra, want), r in zip(cases, res):
        if isinstance(want, tuple) and want[0] == "twin-or":
            want = ("py", want[2] if len(want) > 2 else [5]) if twin else want[1]
        if isinstance(want, tuple) and want[0] == "py":
            want = observe_py(ns, fn, list(want[1]), None, pt)
        elif isinstance(want, tuple) and want[0] == "value":
            want = norm(J.observe(list(want[1])))
        got = observe_js(r, "int" if ret.startswith("w1-") else ret, pt, model, None, fn, False)
        out.append((lab, fn, got, want))
    return out


# ------------------------------------------------------------------------------------------------ the marshal axis
# The read phase and the commit of `call` branch on STATE, not on values: where the kernel's memory grows under the
# walk, which storage two Array arguments view, whether an argument views the kernel's own memory, what the allocator
# answers, whether a block fits. Each state is a dimension here, crossed with the walk's positions / the dtypes / the
# argument positions; the want is CPython running the same kernel on the same data (NumPy views of one buffer where the
# JS views share one), or the contract's exact refusal where CPython has no such value. The rows run on the ffi shim
# under node, each with its own kernel instance, in processes of their own (no other row's call sequence changes).
MARSHAL_ALLOC = 64  # bytes a caller's element getter takes from the kernel's heap


def marshal_dtypes(src: Path = SHIM_SRC) -> list[str]:
    """The shim's `ARR_DTYPES` table: every dtype of an Array argument."""
    m = re.search(r"export const ARR_DTYPES = \{(.*?)\n\};", _shim_text(src), re.S)
    out = [k for k in re.findall(r"^\s*(\w+):\s*\{", m.group(1), re.M)] if m else []
    if not out:
        raise RuntimeError("W1 sweep: the shim has no ARR_DTYPES table")
    return out


def marshal_source() -> str:
    """The axis's own kernels (a module of their own): two Array arguments, one written or neither, per dtype; a list, an
    Array and a list together (three blocks); a kernel that allocates."""
    out = ["from pythscribe import wasm\n"]
    for d in marshal_dtypes():
        r, a = ARR_RET[d], f"Array[{d}]"
        c = "7" if r == "int" else "7.5"
        out += [_k(f"pair_w0_{d}", f"a: {a}, b: {a}, i: int", r, f"a[0] = {c}\n    return {r}(b[i])"),
                _k(f"pair_w1_{d}", f"a: {a}, b: {a}, i: int", r, f"b[0] = {c}\n    return {r}(a[i])"),
                _k(f"pair_r_{d}", f"a: {a}, b: {a}, i: int", r, f"return {r}(a[i]) * 1000 + {r}(b[i])")]
    out += [_k("three", "a: list[float], b: Array[float64], c: list[int], i: int", "float",
               "b[0] = a[0]\n    return a[i] * 100.0 + float(b[i]) * 10.0 + c[i]"),
            _k("rows_after", "a: list[float], b: Array[float64, 2]", "float", "return a[0] + float(b[0][0])"),
            _k("fills", "xs: list[float]", "float", "ys = [1.5] * 64\n    ys[0] = xs[0]\n    return ys[0] + ys[63]")]
    return "\n".join(out)


def _growth_cases() -> list[tuple[str, str, list[str], str, dict]]:
    """The kernel's memory grows (every view of it dies) while slot g is read; then, on the float lane, a float box at slot
    j leaves the fast path. Every slot's value is observed twice over: through the list written back (`set0_`), and
    slot 0 through the element read. g: both ends of each block, the slot after each, the tail; j: every slot."""
    rows = []
    for lane, block in (("list[float]", BLOCK), ("list[int]", 8), ("list[bool]", 8)):
        t, s = lane[5:-1], lane.replace("[", "_").replace("]", "")
        n = 2 * block + 1
        for g in (0, 1, block - 1, block, block + 1, 2 * block - 1, 2 * block):
            for j in (None, *range(n)) if t == "float" else (None,):
                if j == g:
                    continue
                vals = [body_filler(k) if t == "float" else k + 1 if t == "int" else k % 3 == 0 for k in range(n)]
                items = [js_encoding(v) for v in vals]
                items[g] = {"mut": {"how": "get", "val": items[g], "grow": 1, "settable": 1}}
                if j is not None:
                    items[j] = {"bx": items[j]}
                lab = f"grow@{g}" + ("" if j is None else f",box@{j}")
                rows.append((lab, f"set0_{s}", [lane, t], "None", {"args": [{"arr": items}, js_encoding(vals[1])]}))
                rows.append((lab, f"at_{s}", [lane, "int"], t, {"args": [{"arr": items}, js_encoding(0)]}))
    return rows


def _pair_cases() -> list[tuple[str, str, list[str], str, dict]]:
    """Two Array arguments: the storage relation (one buffer of 6 elements, or two buffers; a block that fits the
    memory, or one that does not) x the written argument (0, 1, none) x the dtype x the element read."""
    import numpy as np
    rows = []
    for d in marshal_dtypes():
        r, whole = ARR_RET[d], [str(k) if ARR_RET[d] == "int" else f"{k}.5" for k in range(1, 7)]
        first = {"ta": TA[d], "v": whole, "win": [0, 3]}
        many = 2**23 // np.dtype(d).itemsize  # past the module's initial memory
        big = lambda x: {"ta": TA[d], "len": many, "at": {"0": whole[x], "1": whole[x + 1]}}  # noqa: E731, B023
        two = [("one view twice", first, {"sameas": 0}), *[
            (f"one buffer, elements 0-2 and {o}-{o + n - 1}", first, {"viewof": 0, "ta": TA[d], "off": o, "count": n})
            for o, n in ((0, 3), (1, 2), (2, 2), (3, 2), (4, 2))],
            ("two buffers", first, {"ta": TA[d], "v": whole[3:]}), ("an empty one", first, {"ta": TA[d], "v": []}),
            ("a large one, then a small one", big(0), {"ta": TA[d], "v": whole[3:]}),
            ("a small one, then a large one", {"ta": TA[d], "v": whole[3:]}, big(0))]
        for lab, a, b in two:
            for fn in (f"pair_w0_{d}", f"pair_w1_{d}", f"pair_r_{d}"):
                for i in (0, 1):
                    rows.append((f"{lab} [{i}]", fn, [f"Array[{d}]", f"Array[{d}]", "int"], r, {"args": [a, b, js_encoding(i)]}))
    return rows


def marshal_cases() -> list[tuple[str, str, str, list[str], str, dict, object]]:
    """(module, label, fn, param types, return type, the call's extra fields, the want: None for CPython's own answer, or a
    contract refusal). `module`: "k" the sweep's kernels, "m" `marshal_source()`."""
    rows: list = [("k", lab, fn, pt, ret, x, None) for lab, fn, pt, ret, x in _growth_cases()]
    rows += [("m", lab, fn, pt, ret, x, None) for lab, fn, pt, ret, x in _pair_cases()]
    three = ["list[float]", "Array[float64]", "list[int]", "int"]
    la, ab, lc = {"arr": [{"n": "0.5"}, {"n": "1.5"}]}, {"ta": "Float64Array", "v": ["2.5", "3.5"]}, {"arr": [{"n": "4"}, {"n": "5"}]}
    # the allocator answers another address than the layout assumed: every block is placed where it says
    rows += [("m", f"guarded allocator [{i}]", "three", three, "float",
              {"args": [la, ab, lc, js_encoding(i)], "fault": {"alloc": "guard"}}, None) for i in (0, 1)]
    # an element getter takes memory from the kernel's heap: still the caller's after the kernel allocated its own
    for k in (0, 1):
        items = [{"n": "0.5"}, {"n": "1.5"}]
        items[k] = {"mut": {"how": "get", "val": items[k], "alloc": MARSHAL_ALLOC}}
        rows.append(("m", f"a getter at slot {k} allocates", "fills", ["list[float]"], "float", {"args": [{"arr": items}]}, None))
    # an argument over the kernel's own linear memory, in each position, alone and behind an argument refused first
    own = [("a view", {"kmem": "view", "ta": "Float64Array"}), ("a DataView", {"kmem": "dataview"}),
           ("the buffer", {"kmem": "buffer"}), ("the memory", {"kmem": "memory"})]
    alias = lambda fn, i: _err("RangeError", (  # noqa: E731
        f"pythscribe ffi: {fn} param {i}: arg-aliases-linear-memory: the argument views the kernel's own linear memory (a live "
        "view of storage the call allocates in); refused before anything was allocated"))
    for lab, e in own:
        for i in range(3):
            args = [la, ab, lc, js_encoding(0)]
            args[i] = e
            rows.append(("m", f"{lab} of the kernel's memory as argument {i}", "three", three, "float", {"args": args}, alias("three", i)))
    inside = {"rows": [ab, {"kmem": "view", "ta": "Float64Array"}]}
    rows.append(("m", "a refused element, then a row over the kernel's memory", "rows_after", ["list[float]", "Array[float64, 2]"], "float",
                 {"args": [{"arr": [{"bool": True}]}, inside]}, alias("rows_after", "1 row 1")))
    # a view that is not the class it claims, and one whose storage is gone
    for d in marshal_dtypes():
        other = "float64" if d != "float64" else "int64"
        where = f"pythscribe ffi: first_a_{d} param 0: Array[{d}]"
        rows += [("k", f"another class claiming to be {TA[d]}", f"first_a_{d}", [f"Array[{d}]"], ARR_RET[d],
                  {"args": [{"ta": TA[other], "v": ["1"], "spoof": TA[d]}]},
                  _err("RangeError", f"{where} expects a {TA[d]} buffer (dtype/width match); got a view that is not one — refused "
                                     "(never read at the wrong width)")),
                 ("k", "a detached buffer", f"first_a_{d}", [f"Array[{d}]"], ARR_RET[d],
                  {"args": [{"ta": TA[d], "v": ["1"], "detach": 1}]},
                  _err("RangeError", f"{where}'s buffer is detached (its storage is gone: a memory growth or a transfer) — refused, "
                                     "never read as empty"))]
    return rows


def _marshal_py(args: list[dict], pt: list[str]) -> list:
    """The Python arguments of a marshal row: NumPy views over one buffer exactly where the JS views share one."""
    import numpy as np
    out: list = []
    for e, decl in zip(args, pt):
        if "sameas" in e:
            out.append(out[e["sameas"]])
        elif "viewof" in e:
            out.append(out[e["viewof"]].base[e["off"]:e["off"] + e["count"]])
        elif "len" in e:
            a = np.zeros(e["len"], dtype=elem_decl(decl))
            for k, x in e["at"].items():
                a[int(k)] = float(x) if "." in x else int(x)
            out.append(a)
        elif "win" in e:
            out.append(js_meaning({"ta": e["ta"], "v": e["v"]}, decl)[e["win"][0]:e["win"][0] + e["win"][1]])
        elif "arr" in e:
            out.append(arr_meaning(list(e["arr"]), elem_decl(decl), "wire"))
        else:
            out.append(js_meaning(e, decl, "wire"))
    return out


def marshal_rows(pyths: str, shim: Path, wasm: Path, work: Path, ns) -> list[tuple[str, str, dict, dict]]:
    """The axis on one shim copy. `wasm` / `ns`: the sweep's own kernels, compiled and in CPython."""
    msrc = marshal_source()
    (work / "m.ps").write_text(msrc, encoding="utf-8")
    wasm_m, ns_m = work / "m.wasm", oracle_ns(msrc)
    compile_ps(pyths, work / "m.ps", wasm_m, "wasm")
    cases_ = marshal_cases()
    res: dict[int, dict] = {}
    # the allocator fault needs the instantiate hook; every other row runs on the instance's own exports
    for hooked_ in (False, True):
        idx = [i for i, c in enumerate(cases_) if ("fault" in c[5]) == hooked_]
        calls = []
        for i in idx:
            mod, _lab, fn, pt, ret, extra, _want = cases_[i]
            c = {"fn": fn, "types": pt, "observe": True, "own": True, "opts": {"returnType": ret}, "wasm": str(wasm if mod == "k" else wasm_m), **extra}
            small = [q for q, (t, e) in enumerate(zip(pt, extra["args"])) if ("list[" in t or "Array[" in t) and "len" not in e]
            c.update({"lists": small, "setis": fn.startswith("set0_")})
            calls.append(c)
        out = run_js({"mode": "shim", "shim": str(shim), "calls": calls, **({"abi": True} if hooked_ else {})}, work)
        res.update(zip(idx, out))
    rows = []
    for i, (mod, lab, fn, pt, ret, extra, want) in enumerate(cases_):
        r, args = res[i], extra["args"]
        got = observe_js(r, ret, pt, "wire", None, fn, fn.startswith("set0_"))
        if want is None:
            py = _marshal_py(args, pt)
            want = observe_py(ns if mod == "k" else ns_m, fn, py, None, pt)
            if mod == "m" and want.get("kind") == "value":
                keep = [q for q, (t, e) in enumerate(zip(pt, args)) if t.startswith("Array[") and "len" not in e]
                want["x.arrays"] = json.dumps([[J.observe(x) for x in py[q].tolist()] for q in keep], sort_keys=True)
                if got.get("kind") == "value":
                    seen = dict(zip([q for q, (t, e) in enumerate(zip(pt, args)) if ("list[" in t or "Array[" in t) and "len" not in e], r["after"]))
                    got["x.arrays"] = json.dumps([[J.decode_v8(x) for x in seen[q]["v8"]] for q in keep], sort_keys=True)
            if any("alloc" in x.get("mut", {}) for a in args for x in a.get("arr", [])):
                want["x.held"], got["x.held"] = "True", str(r.get("held"))
        rows.append((lab, fn, got, want))
    return rows


# W1 r10/r11 (Codex r9 B1, r10 B2; plans/RCA_W1.md sections 9, 10): the REGISTRY-STATE axis. Every host carries THE
# registry helper (`__pyFloatBoxRegistry`: one checker-registry function on globalThis under one Symbol.for key); its
# branches are decided by the slot's state when a module loads, so each state is its own process (`registry` in the
# node runner's spec): the runner loads first (every other row of the sweep), the module under test loads first
# (`module-first`: it DEFINES the slot), a hostile ACCESSOR is there (never called; a module-private registry), a
# counting callable Proxy is there (`not-a-registry`: toString shows no source; never called; private), a counting
# Proxy object is there (`not-a-function`: never read; private), the global is non-extensible (the definition fails;
# private). Where the registry is SHARED the
# shim admits the runner's box; where it is private the box is refused loudly (unregistered there). Every row observes the
# hostile slot's hook count (`x.slot`: zero). The glue legs run the same states (their helper is a coverage target;
# the glue's own admission is structural and does not consult the base).
REG_STATES = {"module-first": True, "accessor": False, "not-a-registry": False, "not-a-function": False,
              "non-extensible": False}


def registry_cases() -> list[tuple[str, str, list[str], str, list]]:
    """(label, fn, param types, return type, args): a box (admitted iff the set is shared), a -0.0 box after a Number,
    a plain Number list (always admitted), on `at_list_float`."""
    box = lambda v: adm("box", js_encoding(v))  # noqa: E731
    return [("box@0", "at_list_float", ["list[float]", "int"], "float", [{"arr": [box(0.5), js_encoding(0.25)]}, js_encoding(0)]),
            ("box(-0.0)@1", "at_list_float", ["list[float]", "int"], "float",
             [{"arr": [js_encoding(0.25), box(-0.0)]}, js_encoding(1)]),
            ("numbers", "at_list_float", ["list[float]", "int"], "float", [{"arr": [js_encoding(-0.5)]}, js_encoding(0)]),
            # r11: refused kinds, so the module that DEFINES the registry (module-first) is exercised on a refusal: its
            # checker validation (a look-alike or a mismatched checker the runner offers would admit, or throw) and
            # its stored-value read (a branded non-Number)
            ("new-Number@0", "at_list_float", ["list[float]", "int"], "float",
             [{"arr": [adm("new-Number", js_encoding(0.5))]}, js_encoding(0)]),
            ("forged-brand@1", "at_list_float", ["list[float]", "int"], "float",
             [{"arr": [js_encoding(0.25), adm("forged-brand", js_encoding(0.5))]}, js_encoding(1)])]


def registry_rows(leg: str, mode: str, path: Path, wasm: Path, work: Path, ns) -> list[tuple]:
    out = []
    model = "v8" if mode == "glue" else "wire"
    for state, shared in REG_STATES.items():
        if state == "non-extensible" and leg == "glue-twin":
            # the js+wasm glue imports the runtime, which itself needs an extensible global (`operators.js`'s
            # `__INT_MAX_STR_DIGITS` slot, pre-existing): the state cannot load that module at all. glue-edge carries the
            # same emitted helper text without the runtime, and runs it
            continue
        calls = []
        for _lab, fn, pt, ret, args in registry_cases():
            c = {"fn": fn, "types": pt, "args": args, "observe": True}
            if mode == "glue":
                c["glue"] = str(path)
            else:
                c.update({"wasm": str(wasm), "opts": {"returnType": ret}})
            calls.append(c)
        spec = {"mode": mode, "registry": state, "calls": calls}
        if mode != "glue":
            spec["shim"] = str(path)
        res = run_js(spec, work)
        for (lab, fn, pt, ret, args), r in zip(registry_cases(), res):
            wargs = args
            if mode != "glue" and not shared:  # the runner's box is unregistered in the shim's private set
                wargs = json.loads(json.dumps(args).replace('"k": "box"', '"k": "new-Number"'))
            got = observe_js(r, ret, pt, model, None, fn, False)
            want = js_want(ns, fn, wargs, pt, None, model)
            got["x.slot"], want["x.slot"] = str(r.get("slot")), "0"
            out.append((f"registry:{state}:{lab}", fn, got, want))
    return out


def storage_rows(path: Path, work: Path, ns) -> list[tuple]:
    """One signalling NaN returned by `first_list_bool` (the glue hands a list it refuses to the twin, which reads the
    caller's own array), once from an array the engine stores as raw doubles and once from one it stores as objects: the
    storage, not the call, decides whether the quiet bit is set. One process of their own."""
    lab0, bits = NAN_PAYLOADS[0]
    pt, fn = ["list[bool]"], "first_list_bool"
    cells = [(f"{lab0} in {what} array", [{"arr": [js_encoding(_from_bits(bits))], "store": store}])
             for store, what in (("double", "a double-storage"), ("object", "an object-storage"))]
    res = run_js({"mode": "glue", "calls": [{"fn": fn, "types": pt, "args": a, "observe": True, "glue": str(path)}
                                            for _lab, a in cells]}, work)
    return [(lab, fn, observe_js(r, "bool", pt, "v8", None, fn, False), js_want(ns, fn, a, pt, None, "v8"))
            for (lab, a), r in zip(cells, res)]


def lit(x, d: str) -> str:
    if d in DT_RANGE:
        return str(int(x))
    e = num_lit(float(x))
    return e["n"] if "n" in e else "bits:" + e["nanbits"]


def array_values(d: str) -> list[tuple[str, object]]:
    """Every catalogue value the dtype holds exactly (ints in range; floats for the float dtypes)."""
    out = []
    for lab, v in catalogue():
        if type(v) is int and d in DT_RANGE and DT_RANGE[d][0] <= v <= DT_RANGE[d][1]:
            out.append((lab, v))
        elif type(v) is float and d not in DT_RANGE:
            import numpy as np
            if math.isnan(v) or float(np.array(v, dtype=d)) == v:  # held exactly (float32: not 1e300, not 5e-324)
                out.append((lab, v))
    return out


def nonlist() -> list[tuple[str, dict, object]]:
    """r9 (Codex r8 B2): (label, JS encoding, Python value) of every non-list catalogue value: None, an int, a float, a
    str, bytes (in JS a Uint8Array: a buffer, of another dtype), a dict (a plain object), a set (a Set), a tuple (in JS an
    Array) and a generator (a JS generator object). The Python generator is created per call (`_fresh`)."""
    return [("None", {"nul": 1}, None), ("int", {"n": "1"}, 1), ("float", {"n": "1.5"}, 1.5), ("str", {"str": "a"}, "a"),
            ("bytes", {"ta": "Uint8Array", "v": ["97", "98"]}, b"ab"), ("dict", {"dict": {"a": {"n": "1"}}}, {"a": 1.0}),
            ("set", {"set": [{"n": "1"}]}, {1.0}), ("tuple", {"arr": [{"n": "1"}]}, (1.0,)),
            ("generator", {"gen": [{"n": "1"}]}, Gen((1.0,)))]


def nonlist_by_label() -> dict[str, dict]:
    return {lab: e for lab, e, _v in nonlist()}


def js_value_by_label(lab: str) -> dict:
    """The JS encoding of a `_vals(True)` label (the catalogue and the JS-only values)."""
    return {la: e for la, e, _v in _vals(True)}[lab]


class Gen:
    """A generator argument, fresh per call: `_fresh` turns it into a new generator object over its items."""

    def __init__(self, items):
        self.items = items

    def make(self):
        return (x for x in self.items)


def nonbuffer_kind(e: dict, leg: str) -> str | None:
    """The kind the twinless hosts name for a non-buffer argument (`__pyKind` in the shim, `typeof` in the glue), or
    None when the JS value IS an ArrayBuffer view (refused, if at all, as a wrong-dtype buffer)."""
    if "ta" in e or "f64" in e or "i32" in e:
        return None
    glue = leg.startswith("glue-")
    if "nul" in e:
        return "null"
    if "undef" in e:
        return "undefined"
    prim = {"n": "number", "nanbits": "number", "str": "string", "big": "bigint", "bool": "boolean"}
    for k, ty in prim.items():
        if k in e:
            return ty if glue else "a " + ty
    if glue:
        return "object"
    if "box" in e or "bx" in e:
        return "the runtime's float box"
    if "nobj" in e:
        return "a Number object (not the runtime's float box)"
    return "an object"


def nonbuffer_message(leg: str, fn: str, dtype: str, ndim: int, kind: str) -> tuple[str, str]:
    """(type, message): the PINNED refusal of a non-buffer `Array` argument on a twinless host (r9, Codex r8 B2)."""
    ctor = TA[dtype]
    pre = "pythscribe: " if leg.startswith("glue-") else f"pythscribe ffi: {fn} param 0: "
    if ndim == 1:
        return "js.TypeError", f"{pre}Array[{dtype}] expects a {ctor} buffer; got {kind}, which is not a buffer — refused, never read"
    return "js.TypeError", f"{pre}Array[{dtype}, 2] expects an array of {ctor} rows; got {kind}, which is not an array — refused, never read"


def containers(t: str, xs: list):
    """The server's list-argument access paths: list, tuple, list subclass, numpy array, array.array."""
    forms = [("list", list), ("tuple", tuple), ("ListSub", ListSub)]
    if all(type(x) in (int, float) and not isinstance(x, bool) for x in xs):
        if t == "float" and all(type(x) is float for x in xs):
            forms += [("numpy", lambda v: __import__("numpy").array(v, dtype="float64")), ("array.array", lambda v: array.array("d", v))]
        if t == "int" and all(type(x) is int and -(2**63) <= x < 2**63 for x in xs):
            forms += [("numpy", lambda v: __import__("numpy").array(v, dtype="int64")), ("array.array", lambda v: array.array("q", v))]
    return forms


def arg_kinds(pt: list[str]) -> list[str]:
    return pt


# ------------------------------------------------------------------------------------------------ the oracle
def oracle_ns(src: str) -> dict:
    ns: dict = {"wasm": lambda f: f}
    exec(src.replace("from pythscribe import wasm\n", ""), ns)  # noqa: S102 -- the sweep's own kernels, the oracle
    return ns


# ------------------------------------------------------------------------------------------------ the legs
def run_js(spec: dict, work: Path) -> list:
    f = work / f"spec_{spec['mode']}_{len(spec['calls'])}_{abs(hash(json.dumps(spec))) % 10**9}.json"
    f = spec_module(spec, f)
    r = subprocess.run(["node", *NODE_V8_FLAGS, str(runner_path()), str(f)], capture_output=True, text=True, timeout=1800)
    if r.returncode != 0:
        raise RuntimeError(f"w1 runner ({spec['mode']}) failed:\n{r.stderr[-3000:]}")
    out = read_results(r.stdout)
    assert len(out) == len(spec["calls"])
    return out


def compile_ps(pyths: str, src: Path, out: Path, target: str) -> None:
    r = subprocess.run([pyths, "compile", str(src), "--target", target, "-o", str(out)], capture_output=True,
                       text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"pyths compile --target {target} failed:\n{r.stderr}\n{r.stdout}")


def rewire(path: Path, tree: Path) -> None:
    idx = tree / "runtime" / "src" / "index.js"
    js = path.read_text(encoding="utf-8")
    js = re.sub(r'from\s+["\']pyths-runtime["\']', f'from "{idx.as_uri()}"', js)
    js = re.sub(r'^import "pyths-runtime/', 'import {} from "pyths-runtime/', js, flags=re.M)
    js = re.sub(r'from\s+["\']pyths-runtime/([\w/.-]+)["\']',
                lambda m: f'from "{(idx.parent / (m.group(1) + ".js")).as_uri()}"', js)
    js = js.replace('import { wasm } from "pythscribe";', "const wasm = (f) => f;")
    # (newline="\n": the compiled glue is LF and stays byte-exact; text mode would write CRLF on Windows, and the
    # coverage gate indexes this file by V8 offsets and compares it with the LF shim)
    path.write_text(js, encoding="utf-8", newline="\n")


def built_chunk(tree: Path) -> tuple[Path, dict]:
    d = tree / "pythscribe" / "gradio" / "wasm_function" / "backend" / "gradio_wasmfunction" / "templates" / "component"
    [c] = sorted(d.glob("list_buffer-*.js"))
    m = re.search(r"export \{([^}]*)\};?\s*$", c.read_text(encoding="utf-8").strip())
    alias = {}
    for part in m.group(1).split(","):
        local, _, a = part.strip().partition(" as ")
        alias[local.strip()] = (a or local).strip()
    return c, {"call": alias["call"], "instantiate": alias["instantiate"], "encodeReturn": alias["encodeReturn"]}


def js_calls(klist, mode: str, wasm: Path | None, glue: Path | None):
    """The JS legs' calls and their (lane, fn, value, want) metadata."""
    calls, meta = [], []
    for lane, fn, pt, ret, ident in klist:
        # r6: the shim legs also cross every statement of `__pyF64ListIn`'s body (`body_cases`), each with a fresh buffer
        body = body_cases(lane, fn) + slow_cases(lane, fn) + cross_cases(lane, fn) if mode != "glue" else []
        for lab, args in cases(lane, fn, pt, js=True) + body:
            c = {"fn": fn, "args": args, "observe": True}
            if mode != "glue" and lane == "list[float]":
                c["fresh"] = True  # r6: poison the memory above __heap_ptr first (a skipped store reads the poison)
            # identity is observed unless the argument is an accessor (reading it again would be a third read)
            # (r7: nor when an element is a host object or an accessor: the observation would read or convert it again)
            obs = ident if ident and not any("getter" in a for a in args if isinstance(a, dict)) \
                and not _host_objects(args) and not lab.startswith("slow") else None
            if obs:
                c["ident"] = obs
            if fn.startswith(("set0_", "alias_")):
                c["lists"] = [i for i, t in enumerate(pt) if t.startswith("list[")]
            if fn.startswith("set0_") and pt[0].startswith("list["):
                c["setis"] = True
            if mode != "glue" and hooked(args):
                c["hooks"] = True  # r8: the per-hook call counts are observed (`x.hooks`, the conversion model's count)
            c["types"] = pt
            if mode == "glue":
                c["glue"] = str(glue)
            else:
                c.update({"wasm": str(wasm), "opts": {"returnType": ret}})
            calls.append(c)
            meta.append((lane, fn, pt, ret, obs, lab, args))
    return calls, meta


R7_KEYS = {"getat", "thr", "bx", "nx", "pbox", "fobj", "fprim", "prim", "pobj", "adm"}


def _host_objects(args) -> bool:
    """r7: does an argument hold an element of the slow-path kinds (an accessor slot, a throwing slot, a host object)?"""
    def walk(e):
        if isinstance(e, dict):
            return bool(R7_KEYS & e.keys()) and "arr" not in e or any(walk(v) for v in e.values())
        if isinstance(e, list):
            return any(walk(v) for v in e)
        return False
    return any(walk(a) for a in args)


def js_want(ns, fn, args, pt, ident, model):
    py: list = []
    # r7: every plain-Array argument's items, mutable: an effect of a read of one list (`mut` with `on`) changes a
    # LATER list before the host reads it (in argument order, as every host marshals)
    raw = {i: list(a["arr"]) for i, a in enumerate(args) if isinstance(a, dict) and "arr" in a}
    try:
        for i, (a, decl) in enumerate(zip(args, pt)):
            if isinstance(a, dict) and "sameas" in a:
                py.append(py[a["sameas"]])
            elif i in raw:
                py.append(arr_meaning(raw[i], elem_decl(decl), model, raw))
            else:
                py.append(js_meaning(a, decl, model))
    except HostRaise as h:
        return norm({"kind": "raise", "type": _exc_type(h.typ), "str": str(h), "args": repr((str(h),))})
    return observe_py(ns, fn, py, ident, pt)


def sweep(tree: Path, pyths: str, shim: Path | None, legs: set[str], work: Path) -> list[dict]:
    sys.path.insert(0, str(tree))
    import pythscribe
    if not Path(pythscribe.__file__).resolve().is_relative_to(tree):
        raise RuntimeError(f"W1 sweep: pythscribe imports from {pythscribe.__file__}, not the swept tree {tree}")
    os.environ["PYTHSCRIBE_PYTHS"] = pyths
    shim_ffi = shim or tree / "pythscribe" / "ffi" / "list_buffer.mjs"
    lane_list = lanes(tree / "pythscribe" / "ffi" / "list_buffer.mjs")
    klist = kernels(lane_list)
    src = kernel_source(lane_list)
    (work / "k.ps").write_text(src, encoding="utf-8")
    compile_ps(pyths, work / "k.ps", work / "k.wasm", "wasm")
    compile_ps(pyths, work / "k.ps", work / "k.js", "js+wasm")
    rewire(work / "k.glue.js", tree)
    (work / "edge").mkdir(exist_ok=True)
    compile_ps(pyths, work / "k.ps", work / "edge" / "k.js", "wasm-edge")
    ns = oracle_ns(src)
    rows: list[dict] = []

    def add(leg, lane, fn, lab, got, want, path=None, model=None, snan=False):
        diff = compare(got, want) or ""
        cell = {"leg": leg, "lane": lane, "fn": fn, "value": lab, "got": got, "want": want, "diff": diff}
        if path:
            cell["path"] = path
        if model:
            cell["model"] = model
        if snan:
            cell["snan"] = True  # an argument holds a signalling NaN (`outcomes`)
        cell["class"] = "MATCH" if not diff else reason(cell)
        rows.append(cell)

    # ---- the JS legs
    chunk = names = None
    if "chunk-browser" in legs:
        chunk, names = built_chunk(tree)
    js_legs = [("shim-node", "shim", shim_ffi), ("shim-browser", "browser",
               tree / "pythscribe" / "gradio" / "wasm_function" / "frontend" / "list_buffer.mjs"),
               ("chunk-browser", "browser", chunk), ("glue-twin", "glue", work / "k.glue.js"),
               ("glue-edge", "glue", work / "edge" / "k.js")]
    for leg, mode, path in js_legs:
        if leg not in legs:
            continue
        calls, meta = js_calls(klist, mode, work / "k.wasm", path if mode == "glue" else None)
        spec = {"mode": mode, "calls": calls}
        if mode != "glue":
            spec["shim"] = str(path)
        if leg == "chunk-browser":
            spec["names"] = names
        res = run_js(spec, work)
        model = "v8" if mode == "glue" else "wire"
        for (lane, fn, pt, ret, ident, lab, args), r, c in zip(meta, res, calls):
            got = observe_js(r, ret, pt, model, ident, fn, fn.startswith("set0_"))
            want = js_want(ns, fn, args, pt, ident, model)
            if c.get("hooks"):
                # r8 (Codex r7 B1): the CALL COUNTS of every hook are an observable: the shim's must equal the model's
                # single read and single conversion per element (the value alone cannot see a repeated step)
                got["x.hooks"] = json.dumps(dict(sorted(r.get("hooks", {}).items())), sort_keys=True) if "hooks" in r \
                    else J.UNOBSERVED
                want["x.hooks"] = spec_hooks(args, pt)
            add(leg, lane, fn, lab, got, want, snan=holds_snan(args))
    # ---- r8: the host-ABI axis (each JS leg node can measure; the Chromium copies are byte-identical to the ffi copy)
    for leg, mode, path in js_legs:
        if leg in legs and leg in ("shim-node", "glue-twin", "glue-edge"):
            for lab, fn, got, want in abi_rows(leg, mode, path, work / "k.wasm", work, ns):
                add(leg, "abi", fn, f"abi:{lab}", got, want)
            # r10: the registry-state axis (each state its own process)
            for lab, fn, got, want in registry_rows(leg, mode, path, work / "k.wasm", work, ns):
                add(leg, "list[float]", fn, lab, got, want)
    if "glue-twin" in legs:
        for lab, fn, got, want in storage_rows(work / "k.glue.js", work, ns):
            add("glue-twin", "list[bool]", fn, lab, got, want, snan=True)
    # ---- the marshal axis (the ffi shim under node)
    if "shim-node" in legs:
        for lab, fn, got, want in marshal_rows(pyths, shim_ffi, work / "k.wasm", work, ns):
            add("shim-node", "marshal", fn, lab, got, want)
    # ---- the server legs
    if legs & {"server-raw", "server-deco"}:
        from pythscribe.runtime import ServerKernel
        k = ServerKernel.from_wasm(work / "k.wasm", name="w1sweep")
        deco = _decorated(work, src) if "server-deco" in legs else None
        from pythscribe import binding_of
        for lane, fn, pt, ret, ident in klist:
            for lab, args in cases(lane, fn, pt, js=False):
                if args == "SAME":
                    def mk():
                        x = [OK[lane[5:-1]]]
                        return [x, x]
                else:
                    def mk(args=args):
                        return [_fresh(a) for a in args]
                want = observe_py(ns, fn, mk(), ident, pt)
                if "server-raw" in legs:
                    a = mk()
                    add("server-raw", lane, fn, lab,
                        observe_py({fn: lambda *xs: k.call(fn, None, list(xs)).value}, fn, a, ident, pt), want)
                if deco is not None:
                    f = getattr(deco, fn)
                    b = binding_of(f)
                    p0 = b.python_calls
                    got = observe_py({fn: f}, fn, mk(), ident, pt)
                    # the path is RECORDED per cell (REVIEW.md: prove the compiled path): "wasm" (the kernel ran),
                    # "python-body" (the documented reroute of a value the boundary refuses), or
                    # "unbound:<reason>" (the binding is not on the server path at all: every call is the body)
                    if b.mode != "server":
                        path = f"unbound:{b.fallback_reason}"
                    else:
                        path = "python-body" if b.python_calls > p0 else "wasm"
                    add("server-deco", lane, fn, lab, got, want, path)
    for leg, storage in BATCH_LEGS.items():
        if leg not in legs:
            continue
        if storage == "pyarrow" and not has_pyarrow():
            print(f"{leg}: not run, pyarrow is not installed (its pins are not checked)")
            continue
        rows += _batch_rows(work, src, klist, ns, leg, storage)
    return rows


def _fresh(a):
    """A fresh copy of a case argument (the mutation legs must not share a list between the oracle and a host)."""
    if isinstance(a, Gen):
        return a.make()
    if isinstance(a, GetitemList):
        return GetitemList(list.__iter__(a))
    if isinstance(a, ListSub):
        return ListSub(a)
    if isinstance(a, list):
        return list(a)
    if isinstance(a, array.array):
        return array.array(a.typecode, a)
    if hasattr(a, "copy") and hasattr(a, "dtype"):
        return a.copy()
    return a


def _decorated(work: Path, src: str):
    """The sweep kernels through the PUBLIC `@wasm` decorator. Compile-on-first-call is forced ON here (the pip
    suite defaults it OFF, conftest `_no_jit_by_default`): with it off, every decorator call ran the Python body
    (W1 r1's vacuous leg)."""
    os.environ.pop("PYTHSCRIBE_NO_JIT", None)
    os.environ.setdefault("PYTHSCRIBE_CACHE", str(work / "jit"))
    p = work / "w1sweepmod.py"
    p.write_text("from __future__ import annotations\n" + src, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("w1sweepmod", p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["w1sweepmod"] = mod
    spec.loader.exec_module(mod)
    return mod


def has_pyarrow() -> bool:
    return importlib.util.find_spec("pyarrow") is not None


def _batch_rows(work: Path, src: str, klist, ns, leg: str, storage: str) -> list[dict]:
    """The engine batch lane: `Series.map(f, engine=wasm(fallback="raise"))` over a 1-row Series of each catalogue
    value, for the scalar kernels (the batch allocations W1's `_alloc8` serves). Oracle: `Series.map(f)` (CPython).
    A str column is held in `storage`, set here and never left to the host (pandas' default is pyarrow where it is
    installed). The two differ on two kinds of value. A lone surrogate: pyarrow storage cannot hold one, so pandas' own
    encoder raises in the oracle and in the engine run alike and the kernel's boundary is never reached; python storage
    hands it to the engine, which refuses it. A `str` subclass: python storage keeps the object, which the engine refuses;
    pyarrow storage keeps only its text, so the kernel runs. `storage` in a str cell is what the column really had."""
    import pandas as pd
    from pythscribe import wasm
    p = work / "w1batchmod.py"
    p.write_text("from __future__ import annotations\n" + src.replace("from pythscribe import wasm\n", "")
                 .replace("@wasm\n", ""), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("w1batchmod", p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["w1batchmod"] = mod
    spec.loader.exec_module(mod)
    rows = []
    for lane, fn, pt, ret, _ident in klist:
        if lane not in SCALAR and lane != "str" or len(pt) != 1:
            continue
        f = getattr(mod, fn)
        for lab, v in catalogue():
            def series(v=v):
                return pd.Series([v])  # pandas infers the dtype, as a user's column would

            def run(thunk):
                try:
                    with pd.option_context("mode.string_storage", storage):
                        s = thunk()
                except Exception as e:  # noqa: BLE001
                    return norm(J.observe_exception(e))
                vals = s.tolist()
                d = J.observe(vals[0]) if len(vals) == 1 else {"kind": "value", "x.len": len(vals)}
                d["x.dtype"] = str(s.dtype)
                return norm(d)
            want = run(lambda: series().map(f))
            got = run(lambda: series().map(f, engine=wasm(fallback="raise")))
            diff = compare(got, want) or ""
            cell = {"leg": leg, "lane": lane, "fn": fn, "value": lab, "got": got, "want": want, "diff": diff}
            cell["class"] = "MATCH" if not diff else reason(cell)
            if isinstance(v, str):
                try:
                    with pd.option_context("mode.string_storage", storage):
                        cell["storage"] = getattr(series().dtype, "storage", None)
                except UnicodeEncodeError:
                    cell["storage"] = "refused by pandas"
            rows.append(cell)
    return rows


ALL_LEGS = {"shim-node", "shim-browser", "chunk-browser", "glue-twin", "glue-edge", "server-raw", "server-deco", *BATCH_LEGS}


# ------------------------------------------------------------------------------------------------ the gate
def key(r: dict) -> str:
    return f"{r['leg']}|{r['lane']}|{r['fn']}|{r['value']}"


PRE = "pre-existing: the same outcome on origin/main (not W1; backlog)"


def classify_against_main(rows: list[dict], main_rows: list[dict]) -> None:
    """An UNCLASSIFIED head cell whose outcome is EXACTLY main's (the same got, the same diff) is pre-existing: data,
    never a per-row judgement. Anything else stays UNCLASSIFIED (RED)."""
    by = {key(r): r for r in main_rows}
    for r in rows:
        m = by.get(key(r))
        if r["class"] == "UNCLASSIFIED" and m is not None and m["got"] == r["got"] and m["diff"] == r["diff"]:
            r["class"] = PRE


def main_vs_head(main_rows: list[dict], head_rows: list[dict]) -> dict:
    """Every cell whose outcome changed between main and head, classified: FIXED-MATCH (head MATCH, main not),
    FIXED-LOUD (main UNCLASSIFIED -- a silent wrong value or an undocumented outcome -- and head a documented loud
    refusal), INTENDED (both documented, the outcome changed: a message, a newly accepted value), REGRESSION (main
    MATCH and head not, or head UNCLASSIFIED)."""
    by = {key(r): r for r in main_rows}
    out: dict = {"FIXED-MATCH": [], "FIXED-LOUD": [], "INTENDED": [], "INTENDED-LOUD": [], "VALUE-DOMAIN": [],
                 "REGRESSION": [], "NEW-CELL": []}
    for r in head_rows:
        m = by.get(key(r))
        if m is None:
            out["NEW-CELL"].append(key(r))
            continue
        if m["got"] == r["got"]:
            continue
        if r["class"] == "MATCH":
            out["FIXED-MATCH"].append((key(r), m["class"], m["got"]))
        elif m["class"] == "MATCH" and r["leg"] in ("shim-node", "shim-browser", "chunk-browser") and \
                r["lane"] == "list[float]" and r["got"].get("kind") == "raise" and \
                "expected exactly a float (a number or a float box)" in r["got"].get("str", ""):
            # #580: main's MATCH was the `Float64Array.set` coercion agreeing by luck (`[True] * 2.0`: true -> 1);
            # the JS-host float rule (user decision 2026-10-09) refuses a non-Number element loudly, as the
            # twinless glue does on main and head
            out["INTENDED-LOUD"].append((key(r), m["got"], r["got"]))
        elif m["class"] == "MATCH" and r["leg"] in ("shim-node", "shim-browser", "chunk-browser") and \
                r["class"].startswith("boundary refusal") and r["got"].get("kind") == "raise" and \
                "the list's length changed while it was marshalled" in r["got"].get("str", ""):
            # r4: an element read that APPENDED to its own list: main marshalled the first n elements silently and
            # agreed with CPython only where the appended element does not change the result (`False` into a count);
            # head refuses every length change loudly, on every lane (the W1 r2 length rule, now after the walk too)
            out["INTENDED-LOUD"].append((key(r), m["got"], r["got"]))
        elif m["class"] == "MATCH" and r["class"] == SNAN_REASON:
            # r7 (docs/known-limitations.md D17): main kept a signalling NaN's bits where head sets its quiet bit, and
            # the ONLY difference is that bit (`reason()` admits nothing else: sign and payload kept). Measured on the
            # Chromium legs only, in lists the slow path walks (main's native `set` copied the bits; head's JS store
            # quiets them in Chromium's JIT, not in node's). Inside the owner's NaN contract (the sign); reported apart,
            # never folded into a FIXED or MATCH bucket, and an open contract question for the owner.
            out["VALUE-DOMAIN"].append((key(r), m["got"], r["got"]))
        elif m["class"] == "MATCH" or r["class"] == "UNCLASSIFIED":
            out["REGRESSION"].append((key(r), m["got"], r["got"]))
        elif m["class"] == "UNCLASSIFIED":
            out["FIXED-LOUD"].append((key(r), m["diff"], m["got"], r["class"], r["got"]))
        else:
            out["INTENDED"].append((key(r), m["class"], r["class"], m["got"], r["got"]))
    return out


def pins_of(rows: list[dict]) -> dict:
    return {key(r): {"class": r["class"], "diff": r["diff"], "got": r["got"]} for r in rows if r["class"] != "MATCH"}


def dump_pins(flat: dict) -> str:
    """The pins file: {reason: {diff: {outcome (canonical JSON): [cell keys]}}} -- one line per distinct outcome, so
    a reviewer reads each pinned outcome once, with every cell that shows it."""
    tree: dict = {}
    for k, p in flat.items():
        o = json.dumps(p["got"], sort_keys=True, ensure_ascii=True)
        tree.setdefault(p["class"], {}).setdefault(p["diff"], {}).setdefault(o, []).append(k)
    for r in tree.values():
        for d in r.values():
            for o in d:
                d[o].sort()
    return json.dumps(tree, indent=1, sort_keys=True) + "\n"


CHROMIUM_LEGS = ("shim-browser", "chunk-browser")


def quieted_cells(rows: list[dict], pins: dict) -> list[str]:
    """The cells whose outcome is their pin's but for a signalling NaN's quiet bit, on a Chromium leg, where an argument
    holds a signalling NaN. A cell with no pin is pinned to CPython's answer (MATCH). V8 may set that bit when a double
    moves between its storage forms; in Chromium which form runs also depends on time, and the bit is outside the contract
    (docs/known-limitations.md D17). The bit may be set, never cleared: pinned quieted and now exact is not in this list."""
    out = []
    for r in rows:
        if r["leg"] in CHROMIUM_LEGS and r.get("snan"):
            pin = pins.get(key(r))
            exact = pin["got"] if pin else r["want"]
            if r["got"] != exact and only_quieted(r["got"], exact):
                out.append(key(r))
    return out


def outcomes(rows: list[dict], pins: dict) -> dict:
    """What the gate and the recorder compare with the pins: `pins_of(rows)`, where each of `quieted_cells` reads as its
    pin. THE one place an outcome other than the pinned one is accepted; the pins file keeps the exact bits."""
    now = pins_of(rows)
    for k in quieted_cells(rows, pins):
        now.pop(k, None)
        if k in pins:
            now[k] = pins[k]
    return now


def record_pins(rows: list[dict], pins: dict) -> tuple[dict, list[str]]:
    """(the new pins, the cells refused) for `--record`: this run's non-MATCH cells, and the old pins of every leg the run
    did not sweep. An UNCLASSIFIED cell is written only where its old pin is `PRE` with the very same outcome (kept as it
    is); any other one is refused, so a new outcome is never recorded before a rule of `reason()` names it."""
    legs = {r["leg"] for r in rows}
    out = {k: p for k, p in pins.items() if k.split("|", 1)[0] not in legs}
    refused = []
    for k, p in outcomes(rows, pins).items():
        if p["class"] == "UNCLASSIFIED":
            if pins.get(k) != {**p, "class": PRE}:
                refused.append(k)
                continue
            p = pins[k]
        out[k] = p
    return out, refused


# The array marshaller's wrong-dtype refusal quotes the buffer's struct format code (`array_buffer.check_array_buffer`:
# `memoryview(buf).format`), which names an element type by the C type of its width ON THE HOST: NumPy's int32 is
# `'i'` on LP64 (Linux, macOS) and `'l'` on LLP64 (Windows, where `long` is 32-bit). The pinned refusal is the same on
# every host but that code, so a pinned message's code is keyed on the host's own code for the dtype it names.
_PINNED_FORMAT = re.compile(r"buffer dtype ((?:un)?signed )?([a-z]+)(\d+) \(format '([^'\\]+)', itemsize (\d+)\)")


def host_format(dtype: str) -> str:
    """The struct format code this host's NumPy buffer of `dtype` carries (what the marshaller quotes)."""
    import numpy as np
    return memoryview(np.zeros(1, dtype=dtype)).format


def key_on_host(v, fmt=host_format):
    """`v` (a pinned outcome) with the struct code of every wrong-dtype refusal message replaced by `fmt(dtype)`, the
    host's code for the dtype the message names (`signed int32` -> int32, `unsigned int8` -> uint8, `float64`). The
    dtype, the itemsize and every other byte stay pinned exactly."""
    if isinstance(v, str):
        def sub(m):
            dt = ("u" if m.group(1) == "unsigned " else "") + m.group(2) + m.group(3)
            try:
                code = fmt(dt)
            except TypeError:  # not a NumPy dtype name: the pin keeps its code
                return m.group(0)
            return m.group(0).replace(f"(format '{m.group(4)}'", f"(format '{code}'", 1)
        return _PINNED_FORMAT.sub(sub, v)
    if isinstance(v, dict):
        return {k: key_on_host(x, fmt) for k, x in v.items()}
    if isinstance(v, list):
        return [key_on_host(x, fmt) for x in v]
    return v


def load_pins(text: str, fmt=host_format) -> dict:
    flat = {}
    for cls, by_diff in json.loads(text).items():
        for diff, by_out in by_diff.items():
            for o, keys in by_out.items():
                keyed = "(format '" in o
                for k in keys:
                    flat[k] = {"class": cls, "diff": diff, "got": key_on_host(json.loads(o), fmt) if keyed else json.loads(o)}
    return flat


def gate(rows: list[dict], pins: dict) -> list[str]:
    """The sweep's verdict: [] = green. RED on an UNCLASSIFIED cell, a non-MATCH cell missing from the pins, a
    pinned cell whose outcome (type, message, value, identity) changed, a pinned cell now MATCH, and a pinned cell
    gone. Only the pins of the legs this run swept are checked (a one-leg control run is judged on its leg).
    EXACT pins (nanprop r10 close-out, RCA_nanprop.md MC-3 (b), M10-4 (c)), but for one bit on two legs: `outcomes`. W1 r8's
    class-level exemption (`_engine_bits`: MATCH <-> a NaN-bit class with any bits, pinned or not) stays deleted. The
    node legs tier up synchronously (`_w1_runner_js.NODE_V8_FLAGS`), so there a cell's outcome is a function of its call
    sequence; Chromium's flags do not give that for a signalling NaN when the machine is loaded."""
    legs = {r["leg"] for r in rows}
    pins = {k: v for k, v in pins.items() if k.split("|", 1)[0] in legs}
    bad = []
    now = outcomes(rows, pins)
    for k, p in now.items():
        if p["class"] == "UNCLASSIFIED" and pins.get(k, {}).get("class") == PRE and \
                {**pins[k], "class": "UNCLASSIFIED"} == p:
            continue  # recorded against main as pre-existing, outcome unchanged
        if p["class"] == "UNCLASSIFIED":
            bad.append(f"UNCLASSIFIED {k}: {p['diff']} got={p['got']}")
        elif k not in pins:
            bad.append(f"NEW non-MATCH {k}: {p['class']} ({p['diff']}) got={p['got']}")
        elif pins[k] != p:
            bad.append(f"CHANGED pinned {k}: pinned={pins[k]} now={p}")
    seen = {key(r) for r in rows}
    for k in pins:
        if k not in now and k in seen:
            bad.append(f"FIXED (re-pin) {k}: now MATCH")
        elif k not in seen:
            bad.append(f"GONE pinned {k}")
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree", required=True, type=Path)
    ap.add_argument("--pyths", required=True)
    ap.add_argument("--shim", type=Path, default=None, help="the shim copy for the node leg (default: the tree's ffi copy)")
    ap.add_argument("--legs", default=",".join(sorted(ALL_LEGS)))
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--pins", type=Path, default=None)
    ap.add_argument("--record", action="store_true", help="write the pins file from this run (`record_pins`)")
    ap.add_argument("--main-rows", type=Path, default=None,
                    help="origin/main's rows (the same generator on the main tree): marks pre-existing cells and prints "
                         "the main-vs-head classification")
    a = ap.parse_args(sys.argv[1:] if argv is None else argv)
    if os.environ.get("PYTHONHASHSEED") != "0":
        # the judge observes `hash()`: a str's hash is salted per process, so pins and main-vs-head would differ by
        # the salt alone (r3: 69 false "regressions"). One seed, every run.
        print("W1 sweep: run with PYTHONHASHSEED=0 (the judge observes str hashes)", file=sys.stderr)
        return 2
    import _utf8_mode  # the runner's and the oracles' UTF-8 output is read as text: the suite's precondition

    why = _utf8_mode.problem()
    if why is not None:
        print(f"W1 sweep: {why}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="w1sweep") as d:
        rows = sweep(a.tree.resolve(), a.pyths, a.shim, set(a.legs.split(",")), Path(d))
    if a.main_rows:
        main_rows = json.loads(a.main_rows.read_text(encoding="utf-8"))
        classify_against_main(rows, main_rows)
        d = main_vs_head(main_rows, rows)
        print("main vs head: " + ", ".join(f"{c} {len(v)}" for c, v in d.items()))
        for c in ("REGRESSION", "VALUE-DOMAIN", "INTENDED-LOUD", "FIXED-MATCH", "FIXED-LOUD", "INTENDED"):
            for x in d[c][:400]:
                print(c, json.dumps(x)[:400])
    a.out.write_text(json.dumps(rows, indent=0), encoding="utf-8")
    a.out.with_name(a.out.name + ".unregistered.json").write_text(json.dumps(UNREGISTERED), encoding="utf-8")
    print(f"unregistered glue boxes {len(UNREGISTERED)}")
    counts: dict = {}
    for r in rows:
        counts[(r["leg"], r["class"])] = counts.get((r["leg"], r["class"]), 0) + 1
    for (leg, c), n in sorted(counts.items()):
        print(f"{leg:14s} {n:5d}  {c}")
    print(f"rows {len(rows)}")
    if a.pins and a.record:
        new, refused = record_pins(rows, load_pins(a.pins.read_text(encoding="utf-8")) if a.pins.is_file() else {})
        if refused:
            for k in refused[:200]:
                print("UNCLASSIFIED", k)
            print(f"nothing recorded: {len(refused)} unclassified cell(s)")
            return 1
        a.pins.write_text(dump_pins(new), encoding="utf-8")
        print(f"recorded {len(new)} pins -> {a.pins}")
    elif a.pins:
        pins = load_pins(a.pins.read_text(encoding="utf-8"))
        bad = gate(rows, pins)
        quieted = quieted_cells(rows, pins)
        print(f"signalling-NaN cells accepted with the quiet bit set: {len(quieted)}")
        for k in quieted[:200]:
            print("QUIETED", k)
        for b in bad[:200]:
            print("RED", b)
        print(f"gate: {'PASS' if not bad else 'FAIL'} ({len(bad)} problem(s))")
        return 1 if bad else 0
    return 0
