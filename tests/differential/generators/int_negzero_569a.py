"""The int-negative-zero generator (n569a): a Python `int` is never a negative zero, and a float's signed zero is
kept, on every int-producing operation the runtime and the compiler lower to a JS Number operation.

Axes (each a table below, crossed in `cases()`):
  * OPERATIONS: the int producers of the port table (`*`, `//`, `%`, `divmod`, unary `-`, the in-place forms,
    `operator.mul / floordiv / mod / neg`, `math.prod`, `int()`, `round()`, `round(n, -k)`, `math.floor / ceil /
    trunc`, `json.loads`) and, as controls that must stay right, the int operations that cannot make -0 from
    canonical ints (`+`, `-`, `**`, `| & ^ << >>`, `~`, `abs`, `+x`, `min`, `max`, `pow`), each in its source
    spellings (operator, builtin, in-place statement, a function parameter, a container element);
  * OPERANDS: every way an int zero arises (a literal, `False`, `-0`, a variable, an attribute, a class attribute,
    a container element, a call result, a parameter negated, a computed product / quotient / remainder, `int()` of
    a negative float, `round`, `math.floor / ceil / trunc`, `int("-0")`, `json.loads("-0")`, `operator.neg`,
    `math.prod`) and signed non-zero ints (+-1, +-5, bools, 2**53, +-2**64), for the left operand; a
    representative set of each for the right operand;
  * FLOAT INPUTS of the float -> int conversions: -0.0, 0.0, the values in (-1, 0) and (0, 1), the half points,
    subnormals, -2.0, -(2.0**53);
  * FLOAT CONTROLS: a Python float `-0.0` (or `0.0`) through the same operations must keep CPython's sign;
  * OBSERVABLES of each result `r`: the value, `float(r)`, `math.copysign(1.0, float(r))`, `f"{r:.1f}"`, `f"{r}"`
    and `"%f" % r`, as one tuple the judge reads element by element (raw values; the strings are the formatting
    observables the brief names);
  * HOST FLOATS: a Float64Array element read unboxed (an unboxed -0 keeps IEEE semantics; an unboxed +0.0 is the int
    0 by the #451 D1 contract), an untrusted `int` annotation and a name rebound to a float in another scope, and
    objects that convert only through `__float__`;
  * BENCHMARK: task Mbpp/98 (`multiply_num`, the MBPP+ reference solution) over int and float tuples / lists;
  * LANES: `compile` (the package runtime) and `run` (the inline runtime of `pyths run`); the WASM back end and
    the pip lane through the `wasm` group's kernels (`@wasm(fallback="raise")`).

  python3.14 tests/differential/diffkit run   --gen tests/differential/generators/int_negzero_569a.py
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/int_negzero_569a.py \\
      --main-pyths <main pyths> --main-repo <main tree>
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

# KNOWN divergences of the build under test that are NOT this generator's property (each pre-existing on main and
# reasoned): the exact observation each lane must keep producing, replayed value for value by `diffkit run`.
PINS = HERE / "int_negzero_569a.pins.json"

SETUP = '''import math, operator, json
_z = 0
_f = False
_t = True
_n5 = -5
_p5 = 5
_n1 = -1
_big = 2 ** 64
_nbig = -(2 ** 64)
_s53 = 2 ** 53
_fz = 0.0
_fnz = -0.0
def _id(v):
    return v
def _neg_p(v):
    return -v
def _imul(a, b):
    a *= b
    return a
def _ifdiv(a, b):
    a //= b
    return a
def _imod(a, b):
    a %= b
    return a
class _C:
    a = 0
    def __init__(self):
        self.b = 0
_o = _C()
_l = [0, -5, 5]
def _obs(r):
    return (r, float(r), math.copysign(1.0, float(r)), f"{r:.1f}", f"{r}", "%f" % r)
class _FF:
    def __float__(self):
        return -0.5
class _FZ:
    def __float__(self):
        return -0.0
'''

# every way an int zero arises (CPython: each is the int 0)
ZERO = {
    "lit": "0", "false": "False", "neglit": "-0", "negfalse": "-False", "var": "_z", "fvar": "_f",
    "negvar": "(-_z)", "negfvar": "(-_f)", "attr": "_o.b", "clsattr": "_C.a", "elem": "_l[0]", "call": "_id(_z)",
    "negparam": "_neg_p(_z)", "mul": "(_z * -5)", "mullit": "(0 * -5)", "fdiv": "(_z // -5)", "mod": "(-5 % 5)",
    "divq": "divmod(_z, -3)[0]", "divr": "divmod(-3, 3)[1]", "intf": "int(-0.5)", "intnz": "int(-0.0)",
    "round": "round(-0.4)", "roundnz": "round(-0.0)", "roundnd": "round(-4, -1)", "floor": "math.floor(-0.0)",
    "ceil": "math.ceil(-0.5)", "trunc": "math.trunc(-0.5)", "str": 'int("-0")', "json": 'json.loads("-0")',
    "jsonl": 'json.loads("[-0]")[0]', "jsono": 'json.loads(\'{"a": -0}\')["a"]', "opneg": "operator.neg(_z)",
    "prod": "math.prod([-5, 0])",
}
NONZERO = {
    "n5": "-5", "n5v": "_n5", "p5": "5", "p5v": "_p5", "p1": "1", "n1": "-1", "n1v": "_n1", "true": "True",
    "tvar": "_t", "s53": "_s53", "big": "_big", "nbig": "_nbig", "negp5v": "(-_p5)", "elem1": "_l[1]",
}
LEFT = {**ZERO, **NONZERO}
RIGHT = {k: LEFT[k] for k in ("lit", "neglit", "var", "negvar", "false", "json", "intf", "n5", "n5v", "p5", "p1",
                              "n1", "true", "big", "nbig")}
# the right operand of `**` / `<<` / `>>`: non-negative and small (a negative or huge count is an unrelated error)
RIGHT_SMALL = {k: LEFT[k] for k in ("lit", "neglit", "var", "negvar", "false", "json", "p1", "p5", "true")}

BINARY = {  # (spelling, right-operand table); {a} / {b} are the operands
    "mul": ("({a} * {b})", RIGHT), "fdiv": ("({a} // {b})", RIGHT), "mod": ("({a} % {b})", RIGHT),
    "divq": ("divmod({a}, {b})[0]", RIGHT), "divr": ("divmod({a}, {b})[1]", RIGHT),
    "opmul": ("operator.mul({a}, {b})", RIGHT), "opfdiv": ("operator.floordiv({a}, {b})", RIGHT),
    "opmod": ("operator.mod({a}, {b})", RIGHT), "imul": ("_imul({a}, {b})", RIGHT),
    "ifdiv": ("_ifdiv({a}, {b})", RIGHT), "imod": ("_imod({a}, {b})", RIGHT), "prod": ("math.prod([{a}, {b}])", RIGHT),
    # controls: cannot make -0 from canonical ints
    "add": ("({a} + {b})", RIGHT), "sub": ("({a} - {b})", RIGHT), "pow": ("({a} ** {b})", RIGHT_SMALL),
    "bor": ("({a} | {b})", RIGHT), "band": ("({a} & {b})", RIGHT), "bxor": ("({a} ^ {b})", RIGHT),
    "shl": ("({a} << {b})", RIGHT_SMALL), "shr": ("({a} >> {b})", RIGHT_SMALL), "min": ("min({a}, {b})", RIGHT),
    "max": ("max({a}, {b})", RIGHT), "powb": ("pow({a}, {b})", RIGHT_SMALL),
}
UNARY = {
    "neg": "(-{a})", "dneg": "(-(-{a}))", "pos": "(+{a})", "abs": "abs({a})", "inv": "(~{a})", "int": "int({a})",
    "round": "round({a})", "roundnd": "round({a}, -1)", "opneg": "operator.neg({a})", "negp": "_neg_p({a})",
    "floor": "math.floor({a})", "ceil": "math.ceil({a})", "trunc": "math.trunc({a})", "elem": "[{a}][0]",
    "ifexp": "({a} if _t else 1)", "json": "json.loads(str({a}))", "negmul": "(-{a} * 1)", "negadd": "(-{a} + -0.0)",
    "div": "({a} / -1)", "atan2": "math.atan2({a}, -1)",
}
FLOATS = {
    "nz": "-0.0", "z": "0.0", "nh": "-0.5", "nq": "-0.4", "n9": "-0.9", "ph": "0.5", "p4": "0.4", "n15": "-1.5",
    "n25": "-2.5", "nsub": "-5e-324", "ntiny": "-1e-300", "n2": "-2.0", "n53": "-(2.0 ** 53)", "fvnz": "_fnz",
}
FCONV = {
    "int": "int({f})", "round": "round({f})", "floor": "math.floor({f})", "ceil": "math.ceil({f})",
    "trunc": "math.trunc({f})", "negint": "(-int({f}))", "intmul": "(int({f}) * -1)", "roundnd": "round(int({f}), -1)",
}
# objects that convert only through `__float__` (math.floor / ceil read PyFloat_AsDouble; trunc and int need a slot)
FOBJ = {"ff": "_FF()", "fz": "_FZ()"}
FOBJ_OPS = {"floor": "math.floor({f})", "ceil": "math.ceil({f})", "trunc": "math.trunc({f})", "negfloor": "(-math.floor({f}))"}

# a float that entered UNBOXED from the host: a Float64Array element on the JS lanes (CPython reads the NameError
# arm's list of floats). An unboxed -0 is never an int, so the int producers keep its IEEE result; an unboxed +0.0
# is the int 0 under the #451 contract (docs/known-limitations.md D1 "Residual boundary"): where CPython's float
# result is -0.0 the head row is a declared INTENDED change (plans/RCA_569a.md section 6).
HOST_SETUP = SETUP + '''try:
    _h = Float64Array.of(0.0, -0.0, 1.0, 2.5)
except NameError:
    _h = [0.0, -0.0, 1.0, 2.5]
def _obsf(r):
    return (float(r), math.copysign(1.0, float(r)))
'''
HOST_IDX = {"pz": "0", "nz": "1", "one": "2", "half": "3"}
HOST_OPS = {
    "mul2": "(_h[{i}] * 2)", "lmul2": "(2 * _h[{i}])", "muln2": "(_h[{i}] * -2)", "add": "(_h[{i}] + _h[{i}])",
    "add0": "(_h[{i}] + 0)", "sub0": "(_h[{i}] - 0)", "rsub": "(0 - _h[{i}])", "neg": "(-_h[{i}])",
    "fdiv": "(_h[{i}] // 5)", "fdivn": "(_h[{i}] // -5)", "mulz": "(_h[{i}] * _z)", "abs": "abs(_h[{i}])",
    "float": "float(_h[{i}])", "int": "int(_h[{i}])", "floor": "math.floor(_h[{i}])",
}

# an untrusted `int` annotation and a name another scope rebinds to a float: the `-x` lowering of a "provably
# numeric" operand must still negate a float as a float (and flip a NaN's sign)
ANN_SETUP = SETUP + '''def _fneg(x: int):
    return -x
G = 0
K = 0
def _rb():
    global G, K
    G = 0.0
    K = float("nan")
_rb()
def _loopneg():
    r = None
    for i in range(1):
        i = 0.0
        r = -i
    return r
def _obsn(r):
    return (r, math.copysign(1.0, r))
'''
ANN = {
    "fneg0f": "_obs(_fneg(0.0))", "fneg2f": "_obs(_fneg(2.0))", "fnegnz": "_obs(_fneg(-0.0))", "fneg0": "_obs(_fneg(0))",
    "fnegfalse": "_obs(_fneg(False))", "fnegnan": '_obsn(_fneg(float("nan")))', "fnegnnan": '_obsn(_fneg(-float("nan")))',
    "negG": "_obs(-G)", "negK": "_obsn(-K)", "loop": "_obs(_loopneg())", "dnegG": "_obs(-(-G))",
}

# a Python float's signed zero must keep CPython's sign through the same operations
FCTRL_IN = {"nz": "-0.0", "z": "0.0", "nzv": "_fnz", "zv": "_fz"}
FCTRL = {
    "mul2": "({f} * 2)", "mulneg": "({f} * -2)", "lmul": "(2 * {f})", "zmul": "(_z * {f})", "n5mul": "(_n5 * {f})",
    "neg": "(-{f})", "addnz": "({f} + -0.0)", "addz": "({f} + 0)", "sub": "({f} - 0)", "intneg": "((-_z) + {f})",
    "fdiv": "({f} // 1)", "fdivn": "({f} // -1)", "mod": "({f} % 5)", "modn": "({f} % -5)", "divq": "divmod({f}, 1)[0]",
    "round1": "round({f}, 1)", "float": "float({f})", "abs": "abs({f})", "pos": "(+{f})", "opneg": "operator.neg({f})",
    "opmul": "operator.mul({f}, -1)", "prod": "math.prod([{f}, -1])", "elem": "[{f}][0]", "negp": "_neg_p({f})",
}

# benchmark task Mbpp/98 (MBPP+ `multiply_num`, the reference solution verbatim): CPython 0.0 where the compiled
# program gave -0.0, for an int product that reaches zero with a negative factor; float inputs are the control
MBPP98_SETUP = SETUP + '''def multiply_num(numbers):
    total = 1
    for x in numbers:
        total *= x
    return total/len(numbers)
'''
MBPP98_ARGS = ["(8, 2, 3, -1, 7)", "(-10, -20, -30)", "(19, 15, 18)", "(0, -1)", "(-1, 0)", "(-2, 0, 5)",
               "(0, -2, -3)", "[0, -5]", "[-5, 0]", "(0,)", "(-0, -1)", "[False, -3]", "(0.0, -1.0)", "(-0.0, 2)",
               "(0.0, 1)"]

WASM_SETUP = SETUP + '''def kmul(a: int, b: int) -> int:
    return a * b
def kfdiv(a: int, b: int) -> int:
    return a // b
def kmod(a: int, b: int) -> int:
    return a % b
def kneg(a: int) -> int:
    return -a
'''
WASM_KERNELS = ("kmul", "kfdiv", "kmod", "kneg")
WASM_ARGS = [("0", "-5"), ("0", "-3"), ("0", "5"), ("-5", "5"), ("5", "-5"), ("-5", "-5"), ("0", "-1"), ("-1", "1")]


def _case(cid, e, pins, **kw):
    return diffkit.case(cid, f"_obs({e})", label=e, pins=pins.get(cid, {}), **kw)


# the other branches of every changed runtime function (pyNeg, pyInt, pyRound, math's __mathRound, json.loads's
# __jsonNumScan / __jsonPatch / __jsonScalarToken), one row per branch of the function's own decision structure, so
# whole-function coverage is reached from generated rows (the changed zero arms sit inside these functions)
COV_SETUP = SETUP + '''class _Neg:
    def __neg__(self):
        return 7
class _S(str):
    pass
class _SI(str):
    def __int__(self):
        return 5
class _I:
    def __int__(self):
        return 3
class _IB:
    def __int__(self):
        return True
class _IF:
    def __int__(self):
        return 1.5
class _IN:
    __int__ = None
class _IX:
    def __index__(self):
        return 4
class _IBig:
    def __int__(self):
        return 2 ** 64
class _IFalse:
    def __int__(self):
        return False
class _Ki(int):
    pass
class _ISub:
    def __int__(self):
        return _Ki(3)
class _R:
    def __round__(self, n=None):
        return 9 if n is None else n
class _Fl:
    def __floor__(self):
        return 4
    def __ceil__(self):
        return 6
    def __trunc__(self):
        return 5
'''
COV = [
    "-_Neg()", "operator.neg(_Neg())", "int()", 'int("10", base=2)', "int(base=16)", 'int(_S("12"))',
    'int(_S("101"), 2)', 'int(_SI("3"))', 'int("ff", 16)', 'int("z", 99)', "int(7, 2)", 'int("101", 2.0)',
    'int(b"12")', 'int(b"-0")', 'int(float("nan"))', 'int(float("inf"))', "int(_I())", "int(_IB())", "int(_IF())",
    "int(_IN())", "int(_IX())", "int(object())", "int(True)", "int(_big)", "int(2.5)", "int(-2.5)", "int(1e300)",
    "round(1.5, ndigits=0)", "round()", "round(_R())", "round(_R(), 2)", "round(_big, -1)", "round(_big, -100)",
    "round(_nbig, -100)", 'round(float("nan"))', 'round(float("inf"))', 'round(float("nan"), 1)', 'round("a")',
    "round(1.5, 2 ** 70)", "round(1.5, -(2 ** 70))", "round(1.7e308, -308)", "round(True)", "round(-0.0, 1)",
    "round(-4.0, -1)", "round(-0.5)", "round(-1.5)", "round(2.5)", "round(-2.5, 0)", "round(_z, 2)",
    "math.floor(_Fl())", "math.ceil(_Fl())", "math.trunc(_Fl())", "math.floor(_big)", "math.ceil(True)",
    "math.floor(-0.5)", 'math.floor("a")',
    'json.loads("2.5")', 'json.loads("-0.0")', 'json.loads(\'"a"\')', 'json.loads("null")', 'json.loads("[1, [2, 3], 2.5]")',
    'json.loads("[1.0, 1]")', 'json.loads("[-0, [-0.0, 0]]")', 'json.loads(\'{"0": 1}\')', 'json.loads(\'{"a": 1, "b": {"c": 2}}\')',
    'json.loads(\'{"a": 2.0, "b": 1}\')', 'json.loads(\'{"a": -0, "a": 1}\')', 'json.loads(\'{"a": [-0], "b": {"c": -0}}\')',
    'json.loads(\'[-0, true, false, null, "s", 1.5, 12345678901234567890]\')', 'json.loads("[1e400, -0]")',
    'json.loads("[12345678901234567890, 1.0]")', 'json.loads(\'{"x": 12345678901234567890, "0": -0}\')',
    'json.loads(\'{"a\\\\u0041": -0}\')', 'json.loads("[]")', 'json.loads("{}")', 'json.loads(\'{"a": {}}\')',
    'int("10", _big)', "int(None)", "int(_IBig())", "int(_IFalse())", "int(_ISub())", "math.floor(None)",
    'json.loads("[[12345678901234567890]]")', 'json.loads(\'{"0": true, "1": false, "2": null, "3": -0}\')',
]


# the self-review pass (cloud_rules edge sweep step 3): sibling arms of the producers, spelled once each
REVIEW = [
    "pow(0, 3, -5)", "pow(-5, 1, 5)", "pow(_z, 1, -3)", "pow(_n5, 2, 25)", "hex(-_z)", "bin(-_z)", "oct(-_z)",
    'format(-_z, "x")', 'format(-_z, "+d")', 'format(-_z, ".2f")', '"%x" % -_z', '"%e" % (_z * _n5)', "sum([-0.0])",
    "sum([_z * _n5, -0.0])", "sum([-0.0, -0.0], -0.0)", "math.fsum([-0.0])", '"ab" * (_z * _n5)', "[1] * -_z",
    "list(range(-_z, 3))", "[1, 2, 3][-_z:]", "[1, 2, 3][_z * _n5]", "math.fmod(-0.0, 1)", "math.copysign(1, _z * _n5)",
    "-0.0 * _z", "_z * -0.0", "float(_z * _n5) * -1", "_z * _n5 + _z * _n5", "(_z * _n5) - (_z * _n5)",
    "max(_z * _n5, -0.0)", "min(-0.0, _z * _n5)", "divmod(0, True)[0]", "-_z // 1", "-(_z // -1)", "divmod(-0.0, 5)",
    "divmod(0.0, -5)", "-0.0 // 5", "0.0 % -5", "{-_z: 1}", "[(_z * _n5), -0.0].count(0)", "(-_z).bit_length()",
    "float(-_z).hex()", "str(_z * _n5)", "repr(-_z)", "f'{_z * _n5:g}'", "math.atan2(_z * _n5, -1.0)",
]


def cases():
    pins = json.loads(PINS.read_text(encoding="utf-8")) if PINS.is_file() else {}
    lanes = ("compile", "run")
    for op, (spell, rtab) in BINARY.items():
        for an, a in LEFT.items():
            for bn, b in rtab.items():
                e = spell.format(a=a, b=b)
                yield _case(f"NZ.bin.{op}.{an}.{bn}", e, pins, setup=SETUP, lanes=lanes, group=f"NZbin_{op}")
    for op, spell in UNARY.items():
        for an, a in LEFT.items():
            e = spell.format(a=a)
            yield _case(f"NZ.un.{op}.{an}", e, pins, setup=SETUP, lanes=lanes, group="NZun")
    for op, spell in FCONV.items():
        for fn, f in FLOATS.items():
            e = spell.format(f=f)
            yield _case(f"NZ.fconv.{op}.{fn}", e, pins, setup=SETUP, lanes=lanes, group="NZfconv")
    for op, spell in FCTRL.items():
        for fn, f in FCTRL_IN.items():
            e = spell.format(f=f)
            yield _case(f"NZ.fctrl.{op}.{fn}", e, pins, setup=SETUP, lanes=lanes, group="NZfctrl")
    for op, spell in FOBJ_OPS.items():
        for fn, f in FOBJ.items():
            e = spell.format(f=f)
            yield _case(f"NZ.fobj.{op}.{fn}", e, pins, setup=SETUP, lanes=lanes, group="NZfconv")
    for op, spell in HOST_OPS.items():
        for xn, i in HOST_IDX.items():
            e = spell.format(i=i)
            cid = f"NZ.host.{op}.{xn}"
            yield diffkit.case(cid, f"_obsf({e})", setup=HOST_SETUP, lanes=lanes, group="NZhost", label=e,
                               pins=pins.get(cid, {}))
    for n, e in ANN.items():
        cid = f"NZ.ann.{n}"
        yield diffkit.case(cid, e, setup=ANN_SETUP, lanes=lanes, group="NZann", label=e, pins=pins.get(cid, {}))
    for i, e in enumerate(COV):
        cid = f"NZ.cov.{i:03d}"
        yield diffkit.case(cid, e, setup=COV_SETUP, lanes=lanes, group="NZcov", label=e, pins=pins.get(cid, {}))
    for i, e in enumerate(REVIEW):
        cid = f"NZ.rev.{i:03d}"
        yield diffkit.case(cid, e, setup=SETUP, lanes=lanes, group="NZrev", label=e, pins=pins.get(cid, {}))
    for i, arg in enumerate(MBPP98_ARGS):
        yield _case(f"NZ.mbpp98.{i}", f"multiply_num({arg})", pins, setup=MBPP98_SETUP, lanes=lanes, group="NZmbpp98")
    for k in WASM_KERNELS:
        for i, (x, y) in enumerate(WASM_ARGS):
            e = f"{k}({x})" if k == "kneg" else f"{k}({x}, {y})"
            if k == "kneg" and i > 3:
                continue
            yield _case(f"NZ.wasm.{k}.{i}", e, pins, setup=WASM_SETUP, lanes=("compile", "run", "wasm"),
                        wasm=WASM_KERNELS, group="NZwasm")
