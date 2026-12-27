"""A shared diffkit generator: `fractions.Fraction` (#639), ported from `Lib/fractions.py`.

The case space is CPython's, never hand-picked:

  cpython      every closed expression of CPython 3.14.7's own `Lib/test/test_fractions.py` that calls `F(...)`
               (constructors, from_float / from_number / from_decimal, limit_denominator, round, the conversions,
               arithmetic and comparisons), every (fraction, spec) of its `test_format_*` tables and every spec of
               `test_invalid_formats` (`fraction_port.cpython_cases.json`, written by `fraction_cases_extract.py`)
  other operand EVERY cell of the shared edge-value catalogue (`diffkit.catalogue`, proved by `K.require`) plus
               Fraction cells, complex values and a user class with reflected methods, crossed with the fraction
               cells under the binary operators (+ - * / // % ** divmod) and the six comparisons, both orders
  constructor  Fraction(cell), Fraction(cell, 3), Fraction(3, cell), from_float / from_number / from_decimal of every
               catalogue cell, keywords, a subclass (with and without `__init__`)
  unary        - + abs bool int float complex round (every form) math.floor / ceil / trunc hash str repr format,
               limit_denominator, is_integer, as_integer_ratio, numerator / denominator, real / imag / conjugate,
               copy / deepcopy, set / dict keys across int / float / complex / Fraction
  access paths a literal, a variable, a container element, a parameter, an attribute, a subclass instance

Every cell is the raw value, or the exception (type, message, args) it raised.

  python3.14 tests/differential/diffkit run   --gen tests/differential/generators/fraction_port.py
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/fraction_port.py \
      --main-pyths <main pyths> --main-repo <main tree>

PINS: `fraction_port.pins.json`, the exact observation of every row known to differ from CPython, with its reason, and
`fraction_port.finite.json` (a Fraction mixed with a complex: a library call of the complex operation's port).
`FRACTION_PORT_BOOTSTRAP=1` runs the rows unpinned (to record a build's observations).
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

K = diffkit.catalogue
PINS = HERE / "fraction_port.pins.json"
CASES = json.loads((HERE / "fraction_port.cpython_cases.json").read_text(encoding="utf-8"))
LANES = ("compile", "run")
BOOTSTRAP = os.environ.get("FRACTION_PORT_BOOTSTRAP") == "1"

# the catalogue's setup, with its float constructor spelled without `struct` (not in the JS runtime's standard
# library): every catalogue bit pattern from float arithmetic (a NaN keeps its sign; its payload is not observed by a
# Fraction, which refuses every NaN), on every side alike
_STRUCT_F = '''import struct


def _f(h):
    return struct.unpack(">d", bytes.fromhex(h))[0]
'''
assert K.SETUP.count(_STRUCT_F) == 1, "the catalogue setup changed: re-derive fraction_port's float constructor"
_PLAIN_F = '''import math as _m


def _f(h):
    v = {"0000000000000000": 0.0, "3ff0000000000000": 1.0, "3fe0000000000000": 0.5, "7e37e43c8800759c": 1e300,
         "0000000000000001": 5e-324, "7ff0000000000000": float("inf")}
    if h in v:
        return v[h]
    if h[0] in "89abcdef":
        return -_f("%x" % (int(h[0], 16) - 8) + h[1:])
    return float("nan")
'''
SETUP = K.SETUP.replace(_STRUCT_F, _PLAIN_F) + r'''
import math
import copy
import operator
from decimal import Decimal
from fractions import Fraction
F = Fraction
inf = float('inf')
nan = float('nan')
INIT_LOG = []


class FS(Fraction):
    pass


class FI(Fraction):
    def __init__(self, *a):
        INIT_LOG.append(len(a))


class Refl:
    def __radd__(self, o):
        return 'radd'

    def __rsub__(self, o):
        return 'rsub'

    def __rmul__(self, o):
        return 'rmul'

    def __rtruediv__(self, o):
        return 'rtruediv'

    def __rfloordiv__(self, o):
        return 'rfloordiv'

    def __rmod__(self, o):
        return 'rmod'

    def __rdivmod__(self, o):
        return 'rdivmod'

    def __rpow__(self, o):
        return 'rpow'

    def __eq__(self, o):
        return 'eq'

    def __lt__(self, o):
        return 'lt'

    def __gt__(self, o):
        return 'gt'

    def __le__(self, o):
        return 'le'

    def __ge__(self, o):
        return 'ge'

    def __hash__(self):
        return 5


class Ratio:
    def __init__(self, n, d):
        self.n, self.d = n, d

    def as_integer_ratio(self):
        return (self.n, self.d)


class Ratio3:
    def as_integer_ratio(self):
        return (1, 2, 3)


class Ratio1:
    def as_integer_ratio(self):
        return (1,)


class FBadInit(Fraction):
    def __init__(self, *a):
        return 5


class FSOddNum(Fraction):
    @property
    def numerator(self):
        return 1.5


class Holder:
    def __init__(self, v):
        self.v = v


def _id(v):
    return v


def _o(v):
    if isinstance(v, Fraction):
        return ('Fraction', type(v).__name__, v.numerator, v.denominator)
    if isinstance(v, type):
        return ('class', v.__module__, v.__name__)
    if type(v) is int and abs(v) > 10 ** 4000:
        return ('int', v % 1000000007, v.bit_length())  # past the observer's 4300-digit str limit
    if type(v) is tuple:
        return tuple(_o(x) for x in v)
    if type(v) is list:
        return [_o(x) for x in v]
    return v


def _x(f):
    try:
        return _o(f())
    except Exception as e:
        return ('raise', _o(type(e)), str(e), _o(list(e.args)))
'''

FRAC = {"f0": "F(0)", "fh": "F(1, 2)", "fm73": "F(-7, 3)", "f5": "F(5)", "fbig": "F(10**30 + 1, 7)", "fsub": "FS(3, 4)"}
EXTRA = {"x_f13": "F(1, 3)", "x_fm1": "F(-1)", "x_fs": "FS(1, 2)", "x_c0": "complex(0.5, 0)", "x_c1": "1j",
         "x_cs": "ComplexSub(2)", "x_refl": "Refl()", "x_two": "2", "x_f2": "2.0", "x_big": "10**30"}
BINOPS = ["+", "-", "*", "/", "//", "%", "**"]
CMPOPS = ["==", "!=", "<", "<=", ">", ">="]
# `**` with an exponent of every kind but bounded size (a big int exponent is an unbounded computation on both sides)
POW_OTHERS = {"i0", "i1", "im1", "p05", "n05", "p0", "n0", "p1", "pinf", "ninf", "pnan", "nnan", "tiny", "m_none",
              "s_a", "o_true", "o_false", "o_intsub", "o_floatsub", "o_list1", "o_eq", "o_eq_none",
              "x_f13", "x_fm1", "x_fs", "x_c0", "x_c1", "x_cs", "x_refl", "x_two", "x_f2"}
UNARY = [
    "-{x}", "+{x}", "abs({x})", "bool({x})", "int({x})", "float({x})", "complex({x})", "round({x})", "round({x}, 2)",
    "round({x}, -1)", "round({x}, 0)", "round({x}, None)", "round({x}, ndigits=1)", "math.floor({x})", "math.ceil({x})",
    "math.trunc({x})", "hash({x})", "str({x})", "repr({x})", "f'{{{x}}}'", "f'{{{x}:.2f}}'", "f'{{{x}:>12}}'",
    "f'{{{x}:,.3f}}'", "f'{{{x}:e}}'", "f'{{{x}:.3g}}'", "f'{{{x}:%}}'", "f'{{{x}:z.1f}}'", "format({x}, '')",
    "format({x}, '+08.2f')", "'{{:.1f}}'.format({x})", "'%s' % ({x},)", "'%.3f' % ({x},)", "'%d' % ({x},)",
    "{x}.limit_denominator()", "{x}.limit_denominator(3)", "{x}.limit_denominator(max_denominator=1)",
    "{x}.limit_denominator(0)", "{x}.limit_denominator(1.5)", "{x}.limit_denominator('a')", "{x}.is_integer()",
    "{x}.as_integer_ratio()", "{x}.numerator", "{x}.denominator", "{x}.real", "{x}.imag", "{x}.conjugate()",
    "{x} == {x}", "{x} != {x}", "{x} in [{x}]", "len({{{x}, {x}}})", "{{{x}: 1}}.get({x}, 'missing')",
    "copy.copy({x}) is {x}", "copy.deepcopy({x}) == {x}", "type(copy.copy({x})).__name__", "type({x}).__name__",
    "type({x} + 0).__name__", "type(+{x}).__name__", "type({x}.real).__name__", "pow({x}, 2, 3)", "pow({x}, 2)",
    "{x}.__pow__(2, 3)", "{x}.__rpow__(2, 3)", "divmod({x}, 0)", "{x} / 0", "{x} // 0", "{x} % 0", "{x} ** -1",
    "{x} ** 0.5", "{x} ** (1+1j)", "2 ** {x}", "(-8) ** {x}", "2.0 ** {x}", "1j ** {x}", "{x}.from_float(0.25)",
    "{x}.__round__()", "{x}.__floor__()", "{x}.__float__()", "{x}.__complex__()",
]
CTOR_STR = ["'1/2'", "' -3/4 '", "'1_000/3'", "'1.5e-3'", "'-.5'", "'5.'", "'\\u0661/\\u0662'", "'1/0'", "''", "'1/'",
            "'1 / 2'", "'1.5/2'", "'0x10'", "'nan'", "'inf'", "'1e1_0'", "'+0'", "'-0.0'", "StrSub('2/3')",
            "'1\\x00'", "'\\u00b2'"]
PATH_OPS = ["{x} + F(1, 3)", "{x} * 3", "{x} / 7", "{x} == 0.5", "hash({x}) == hash(0.5)", "f'{{{x}:.2f}}'",
            "round({x}, 1)", "{x} < 1", "{x} == (0.5+0j)", "{x} != 0.5"]
PATHS = {"lit": "F(1, 2)", "var": "fh", "elem": "[fh][0]", "param": "_id(fh)", "attr": "Holder(fh).v",
         "sub": "FS(1, 2)"}
SETS = ["len({F(1, 2), 0.5, F(2), 2})", "{0.5: 'a'}.get(F(1, 2))", "{F(1, 2): 'a'}.get(0.5)", "F(1, 2) in {0.5}",
        "0.5 in {F(1, 2)}", "len({F(1), 1, 1.0, True, 1+0j})", "len({F(1, 3), 1/3})", "{2: 'a'}[F(2)]",
        "sorted([F(3, 2), 1, 0.5, F(-1)])", "max(F(1), 1.0)", "min(F(1), 1)", "sum([F(1, 3)] * 3)",
        "sum([F(1, 10)] * 10, 0.0)", "hash(F(1, 2)) == hash(0.5)", "hash(F(-1))", "hash(F(1, 2**61 - 1))",
        "hash(F(-1, 2**61 - 1))", "hash(F(2**61 - 1, 3))", "hash(F(10**30, 7))", "F(1, 2) == Decimal('0.5')",
        "Decimal('0.5') == F(1, 2)", "F(1, 2) < Decimal('0.6')", "F(Decimal('1.5'))", "F.from_decimal(Decimal('1.5'))",
        "F.from_decimal(3)", "F.from_decimal(1.5)", "F(Ratio(2, 4))", "F(Ratio(1, 0))", "F.from_number(Ratio(6, 4))",
        "F(Ratio(1.5, 2))", "F(Ratio(True, 1))", "FI(1, 2)", "(FI(3), INIT_LOG)", "type(FI(1, 2) + 1).__name__",
        "FS.from_float(0.5)", "type(FS.from_float(0.5)).__name__", "FS.from_number(2)", "FS(1, 2) == F(1, 2)",
        "repr(FS(1, 2))", "F.__module__", "F.__name__", "FS.__module__", "F(numerator=3, denominator=6)",
        "F(3, denominator=6)", "F(denominator=6)", "F(1, 2, 3)", "F(x=1)", "F(1, None)", "F(None)", "F([1])",
        "F(1, 2.0)", "F(1.5, 2)", "F(True, 2)", "F(IntSub(3), IntSub(6))", "F(F(1, 2), F(1, 3))", "F(2, F(-10, 9))",
        "F(10**400 + 1, 10**399)", "F(-2**63, 2**63)", "float(F(10**400, 3))", "float(F(-10**400, 3))",
        "int(F(-10**30 - 1, 10**10))", "F(0.1) == 0.1", "F(1, 3) == 1/3", "F(1, 3) < 1/3", "F(1, 3) > 1/3",
        "F(5) == 5.0", "F(5) == 5+0j", "F(5) == 5+1j", "F(5) != 5+1j", "F(1) < inf", "F(1) > -inf", "F(1) == nan",
        "F(1) < nan", "F(1) != nan", "F(1, 2) == ComplexSub(0.5)", "ComplexSub(0.5) == F(1, 2)",
        "F(1, 2) == FloatSub(0.5)", "FloatSub(0.5) < F(1)", "F(1) == IntSub(1)", "IntSub(1) == F(1)",
        "F(1, 3).limit_denominator(10**100)", "F(10**30 + 1, 3**40).limit_denominator(10**6)",
        "F('3.141592653589793').limit_denominator(10)", "F('3.141592653589793').limit_denominator(100)",
        "F(4321, 8765).limit_denominator(10000)", "F(-201, 200).limit_denominator(100)", "F(201, 200).limit_denominator(100)",
        "round(F(5, 2))", "round(F(7, 2))", "round(F(-5, 2))", "round(F(1, 3), 2)", "round(F(2675, 1000), 2)",
        "round(F(25), -1)", "round(F(35), -1)", "round(F(1, 3), 1.5)", "round(F(1, 3), 'a')",
        "format(F(1, 3), 5)", "F(1, 3).__format__(5)", "F(1, 2).__format__(StrSub('.3f'))", "format(F(2, 3), '\\U0001F600^9')",
        "format(F(-2, 3), '\\x00=12.3f')", "format(F(1, 7), '.60f')", "format(F(10**30, 7), '_.3e')",
        "F(1, 2).from_number(0.25)", "F(1, 2).__reduce__()",
        # three-argument pow (abstract.c:ternary_op): only the first operand's __pow__ takes a modulus
        "pow('a', 2, 3)", "pow(2, 'a', 3)", "pow(2, 3, 'a')", "pow(F(2), 2, 3)", "pow(2, F(2), 3)", "pow(2, 2, F(3))",
        "pow(2.0, 2, 3)", "pow(2, 2, 3.0)", "pow(1j, 2, 3)", "pow(2, 1j, 3)", "pow(2, 3, 1j)", "pow(None, 2, 3)",
        # the slot itself (hash() normalises -1 to -2 on its own) and a keyword that repeats a positional
        "F(-1).__hash__()", "F(-1, 3).__hash__()", "F(1, numerator=2)", "F(1, 3).limit_denominator(5, max_denominator=5)",
        "F(False)", "F(True, 2)", "F(1) == False", "F(0) == False",
        # the binding forms of a def (ceval.c:initialize_locals), every arm
        "F(1).__format__(format_spec='x')", "F(1).is_integer(1)", "F.from_float()", "F.from_number()",
        "F(1).__deepcopy__()", "F(1).__deepcopy__(None, 2)", "F(1).limit_denominator(1, 2, 3)", "F(1, 2).__round__(1, 2)",
        # divmod's own slots (the runtime's divmod() does not dispatch them: #637), called directly
        "F(7, 2).__divmod__(2)", "F(7, 2).__rdivmod__(2)", "F(7, 2).__divmod__(1.5)", "F(7, 2).__rdivmod__(1.5)",
        "F(7, 2).__divmod__('a')", "F(7, 2).__divmod__(F(1, 3))", "F(-7, 2).__rdivmod__(-3)", "divmod(1.5, F(10**400, 3))",
        # as_integer_ratio of the wrong length, an int-subclass storage past 2**53, an __init__ answering a value,
        # a numerator attribute that is not an int
        "F(Ratio3())", "F(Ratio1())", "F(IntSub(2**70))", "F(IntSub(2**70), IntSub(3))", "FBadInit(1, 2)",
        "F(FSOddNum(1, 2))", "F(1, 2) == FSOddNum(1, 2)",
        # the hash cache past its size (lru_cache(maxsize=1 << 14))
        "len({hash(F(i, 7)) for i in range(20000)})", "hash(F(5, 7))",
        # int three-argument pow (pyPowBuiltin's int arms)
        "pow(2, -1, 7)", "pow(3, 4, -5)", "pow(2, 3, 0)", "pow(True, 2, 3)", "pow(2, -1, 4)", "pow(-2, 3, 5)",
        "pow(IntSub(2), 3, 5)", "pow(IntSub(2), F(3), 5)",
        "F(1).from_decimal(2)", "F(1).from_decimal(1.5)", "divmod(1.5, F(-10**400, 3))", "F(3, 4).numerator", "F(3, 4)._numerator",
        "F(3, 4)._denominator", "F(-3, 4).real", "F(-3, 4).imag", "FS(3, 4).denominator"]


def _pins():
    """The rows known to differ (`fraction_port.pins.json`) and the host maths library's (`fraction_port.finite.json`:
    a Fraction mixed with a complex is a float operand of a complex operation, whose port calls the host's maths
    library, the documented divergence; complex_ops_route.py)."""
    if BOOTSTRAP or not PINS.is_file():
        return {}
    out = {}
    for path in (HERE / "fraction_port.finite.json", PINS):
        for cid, lanes in json.loads(path.read_text(encoding="utf-8")).items():
            out.setdefault(cid, {}).update(lanes)
    return out


def cases():
    pins = _pins()
    setup = SETUP + "".join(f"{n} = _id({e})\n" for n, e in FRAC.items())
    cat = K.cells()
    K.require(set(cat), (), "fraction_port: the other-operand axis")
    rows = []
    # CPython's own test expressions, format tables and invalid specs
    for i, e in enumerate(CASES["exprs"]):
        rows.append((f"cpy.{i:03d}", e, f"cpy{i // 120}"))
    for i, (fe, spec) in enumerate(CASES["formats"]):
        rows.append((f"cpyfmt.{i:03d}", f"format({fe}, {spec!r})", f"cpyfmt{i // 140}"))
    for i, spec in enumerate(CASES["invalid"]):
        rows.append((f"cpyinv.{i:02d}", f"format(F(2, 3), {spec!r})", "cpyinv"))
    # mixed operands: every catalogue cell (and the extras), both orders, every binary and comparison operator
    others = {**cat, **EXTRA}
    K.require(set(others) & set(cat), (), "fraction_port: the mixed-operand axis")
    for f in FRAC:
        for on, oe in others.items():
            for op in BINOPS + CMPOPS:
                if op == "**" and on not in POW_OTHERS:
                    continue
                if op == "**" and f == "fbig" and on not in ("i0", "i1", "im1", "o_true", "o_false", "x_two", "o_intsub"):
                    continue  # (10**30 + 1) / 7 to a float or complex power: an overflow on both sides, kept to ints
                rows.append((f"mix.{f}.{on}.{op}", f"({f} {op} {oe})", f"mix_{f}"))
                rows.append((f"mixr.{f}.{on}.{op}", f"({oe} {op} {f})", f"mixr_{f}"))
            rows.append((f"mixdm.{f}.{on}", f"divmod({f}, {oe})", f"mix_{f}"))
            rows.append((f"mixdmr.{f}.{on}", f"divmod({oe}, {f})", f"mixr_{f}"))
    # unary / methods / format over every fraction cell
    for f in FRAC:
        for i, u in enumerate(UNARY):
            rows.append((f"un.{f}.{i:02d}", u.format(x=f), "unary"))
    # construction over the catalogue: one argument, either position of two, the classmethods
    K.require(set(cat), (), "fraction_port: the constructor axis")
    for on, oe in cat.items():
        for j, form in enumerate(["F({c})", "F({c}, 3)", "F(3, {c})", "F.from_float({c})", "F.from_number({c})",
                                  "F.from_decimal({c})", "FS({c})"]):
            rows.append((f"ctorcat.{on}.{j}", form.format(c=oe), "ctor"))
    for i, s in enumerate(CTOR_STR):
        rows.append((f"ctorstr.{i:02d}", f"F({s})", "ctor"))
    # access paths
    for pn, pe in PATHS.items():
        for i, o in enumerate(PATH_OPS):
            rows.append((f"path.{pn}.{i}", o.format(x=pe), "paths"))
    for i, s in enumerate(SETS):
        rows.append((f"set.{i:03d}", s, "paths"))
    for cid, expr, group in rows:
        yield diffkit.case(cid, f"_x(lambda: {expr})", setup=setup, lanes=LANES, group=f"fracport_{group}",
                           label=f"fracport {expr}", pins=pins.get(cid, {}))
