"""A shared diffkit generator: the `decimal` port (#637), every ported operation x the edge values x the access paths.

The case space is the port table's CPython decisions (`plans/decport/PORT_TABLE.md`), crossed with:

  decimal cells  signed zeros (with exponents), +-1, a tie (2.675), 0.1 from str and from float, the 28 / 29-digit
                 boundary, Emax / Etiny neighbours, quiet / signed / payload NaN, sNaN, +-Infinity, a Decimal subclass
  other operand  EVERY cell of the shared edge-value catalogue (`diffkit.catalogue`: floats by bit pattern incl. -0.0
                 and signed NaNs, ints at 2**53 / 2**63, big ints, str, None, builtin-subclass instances, protocol
                 objects, containers, bools), plus Fraction, complex and a user class with reflected methods
  operations     + - * / // % divmod ** in both orders, the six comparisons in both orders, unary - + abs, bool, int,
                 float, complex, round (both forms), math.floor / ceil / trunc, hash, str, repr, format / f-strings,
                 quantize, compare, copy_sign, the predicates, as_integer_ratio, set / dict keys, the constructor
                 over every catalogue cell, strings, tuples and keywords, and the refused (unported) attributes
  access paths   a literal, a variable, a container element, a parameter, an attribute, a subclass instance

Every cell is the raw value, or the exception (type, message, args) it raised; the toolkit observes type, repr, str,
== and hash. One program per group and lane (`compile`: the package runtime; `run`: the inlined one).

  python3.14 tests/differential/diffkit run   --gen tests/differential/generators/decimal_port.py
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/decimal_port.py \
      --main-pyths <main pyths> --main-repo <main tree>

PINS: `decimal_port.pins.json`, the exact observation of every row known to differ from CPython, with its reason.
`DECIMAL_PORT_BOOTSTRAP=1` runs the rows unpinned (to record a build's observations).
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

K = diffkit.catalogue
PINS = HERE / "decimal_port.pins.json"
LANES = ("compile", "run")
BOOTSTRAP = os.environ.get("DECIMAL_PORT_BOOTSTRAP") == "1"

# the catalogue's setup, with its float constructor spelled without `struct` (not in the JS runtime's standard library):
# every catalogue bit pattern from float arithmetic; a NaN keeps its sign but not its payload (a Decimal reads a float
# NaN as NaN whatever its payload), on every side alike
_STRUCT_F = '''import struct


def _f(h):
    return struct.unpack(">d", bytes.fromhex(h))[0]
'''
assert K.SETUP.count(_STRUCT_F) == 1, "the catalogue setup changed: re-derive decimal_port's float constructor"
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
import decimal
from decimal import Decimal
from fractions import Fraction


class MyDec(Decimal):
    pass


class _S(str):
    pass


class _FracN(Fraction):
    # (decport6) a Fraction whose numerator read runs a Decimal operation: CPython's convert_op_cmp reads it in
    # the middle of a comparison
    @property
    def numerator(self):
        Decimal('1.5') + Decimal('2.25')
        return 1

    @property
    def denominator(self):
        return 2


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

    def __hash__(self):
        return 5


class Holder:
    def __init__(self, v):
        self.v = v


def _id(v):
    return v


def _o(v):
    if isinstance(v, Decimal):
        return ('Decimal', type(v).__name__, str(v))
    if v is object or (isinstance(v, type) and v.__name__ == 'object' and not getattr(v, '__bases__', ())):
        return ('class', 'builtins', 'object')  # the root (the JS runtime's MRO root reads as __main__: backlog)
    if type(v) is str and len(v) > 4000:
        # a million-character format result: its length, ends and a digest (the observers copy whole strings)
        return ('str', len(v), v[:60], v[-60:], sum(ord(c) * (i % 9973 + 1) for i, c in enumerate(v)) % 1000000007)
    if type(v) is int and abs(v) > 10 ** 4000:
        return ('int', v % 1000000007, v.bit_length())  # past the observer's 4300-digit str limit
    if isinstance(v, type):
        return ('class', v.__module__, v.__name__)
    if type(v) is tuple:
        return tuple(_o(x) for x in v)
    if type(v) is list:
        return [_o(x) for x in v]
    return v


def _x(f):
    try:
        return _o(f())
    except Exception as e:
        return ('raise', _o(type(e)), str(e), _o(list(e.args)), [_o(c) for c in (type(e).__mro__ or ())])
'''

DEC = {
    "dz": "Decimal('0')", "dnz": "Decimal('-0')", "dz2": "Decimal('0.00')", "dnz3": "Decimal('-0E+3')",
    "d1": "Decimal('1')", "dm1": "Decimal('-1')", "d15": "Decimal('1.5')", "dtie": "Decimal('2.675')",
    "dp1": "Decimal('0.1')", "dfp1": "Decimal(0.1)", "dh": "Decimal('0.5')", "d28": "Decimal('1234567890123456789012345678')",
    "d29": "Decimal('12345678901234567890123456789')", "d9s": "Decimal('9999999999999999999999999999')",
    "dmax": "Decimal('9.99E+999999')", "demax": "Decimal('1E+999999')", "dtiny": "Decimal('1E-999999')",
    "detiny": "Decimal('1E-1000026')", "dnan": "Decimal('NaN')", "dnnan": "Decimal('-NaN')", "dnanp": "Decimal('NaN123')",
    "dsnan": "Decimal('sNaN')", "dinf": "Decimal('Infinity')", "dninf": "Decimal('-Infinity')", "dsub": "MyDec('2.5')",
}
# the decimal cells of the mixed-type axis (every catalogue cell is crossed with each)
MIX = ["dz", "dnz", "d1", "dm1", "dh", "dtie", "dnan", "dsnan", "dinf", "d29", "dsub"]
EXTRA = {"x_frac": "Fraction(1, 2)", "x_frac3": "Fraction(-7, 3)", "x_c0": "complex(0.5, 0)", "x_c1": "1j",
         "x_refl": "Refl()", "x_two": "2", "x_f2": "2.0", "x_m0": "-0.0", "x_intsub_bool": "IntSub(True)",
         # a module object: in the JS runtime an import namespace, an object with no prototype at all
         "x_module": "math"}
BINOPS = ["+", "-", "*", "/", "//", "%", "**"]
POW_OTHERS = {"i0", "i1", "p05", "n0", "pnan", "m_none", "s_a", "x_frac", "x_two", "x_refl", "o_intsub"}
CMPOPS = ["==", "!=", "<", "<=", ">", ">="]
UNARY = [
    "-{x}", "+{x}", "abs({x})", "bool({x})", "int({x})", "float({x})", "complex({x})", "round({x})", "round({x}, 2)",
    "round({x}, -1)", "round({x}, 0)", "round({x}, None)", "math.floor({x})", "math.ceil({x})", "math.trunc({x})",
    "hash({x})", "str({x})", "repr({x})", "f'{{{x}}}'", "f'{{{x}:.2f}}'", "f'{{{x}:.0f}}'", "f'{{{x}:>12}}'",
    "f'{{{x}:,.3f}}'", "f'{{{x}:e}}'", "f'{{{x}:.3g}}'", "f'{{{x}:%}}'", "f'{{{x}:z.1f}}'", "format({x}, '')",
    "format({x}, '+08.2f')", "'{{:.1f}}'.format({x})", "'%s' % ({x},)", "{x}.quantize(Decimal('0.01'))",
    "{x}.quantize(Decimal('1'), rounding=decimal.ROUND_UP)", "{x}.quantize(Decimal('1'), decimal.ROUND_HALF_DOWN)",
    "{x}.quantize(Decimal('1E+3'))", "{x}.quantize(Decimal('1E-30'))", "{x}.quantize(1)", "{x}.compare(Decimal('1'))",
    "{x}.compare(0)", "{x}.copy_sign(Decimal('-1'))", "{x}.copy_sign(1)", "{x}.copy_abs()", "{x}.copy_negate()",
    "{x}.adjusted()", "{x}.is_nan()", "{x}.is_snan()", "{x}.is_qnan()", "{x}.is_infinite()", "{x}.is_finite()",
    "{x}.is_zero()", "{x}.is_signed()", "{x}.is_canonical()", "{x}.as_integer_ratio()", "{x}.to_eng_string()",
    "{x}.real", "{x}.imag", "{x}.conjugate()", "{x} == {x}", "{x} != {x}", "{x} in [{x}]", "len({{{x}, {x}}})",
    "{{{x}: 1}}.get({x}, 'missing')", "type({x})", "type({x}).__name__", "type({x}).__module__", "Decimal({x})",
    "Decimal.from_float(1.5)", "{x}.sqrt()", "{x} ** 2", "{x}.normalize()", "{x}.as_tuple()", "{x}.exp()",
]
CONSTRUCT = ["'1.50'", "' 1.5 '", "'1_000.5'", "'-0'", "'+0E-7'", "'.5'", "'5.'", "'1e+5'", "'1E999999'",
             "'1E+1000000'", "'1E-1000026'", "'1E-1000027'", "'1E+999999999999999999'", "'1E+1000000000000000000'",
             "'inf'", "'-Infinity'", "'nan'", "'-nan5'", "'sNaN007'", "'NaN0'", "'abc'", "''", "'1 2'", "'1.2.3'",
             "'\\u0661\\u0662'", "'\\u00b2'", "(0, (1, 2), -1)", "(1, (0,), 0)", "(0, (), 0)", "(1, (), 'F')",
             "(0, (1,), 'n')", "(1, (2,), 'N')", "(2, (1,), 0)", "(0, (10,), 0)", "(0, (1,), 'x')", "(0, (1,), 1.5)",
             "[0, [1, 2], -3]", "(0, (1,))", "True", "False", "10**40", "-2**63", "0.1", "-0.0", "float('inf')",
             "float('-nan')", "1j", "b'1'", "None", "Fraction(1, 2)", "Decimal('7.25')", "MyDec('3')"]
# the expressions of a short computation, each spelled on every access path
PATH_OPS = ["{x} + Decimal('0.005')", "{x} * 3", "{x} / 7", "{x} == 0.5", "hash({x}) == hash(0.5)",
            "f'{{{x}:.2f}}'", "round({x}, 1)", "{x} < 1"]
PATHS = {"lit": "Decimal('0.5')", "var": "dh", "elem": "[dh][0]", "param": "_id(dh)", "attr": "Holder(dh).v",
         "sub": "MyDec('0.5')"}
SETS = ["len({Decimal('2'), Decimal('2.0'), 2})", "len({Decimal('0.5'), 0.5, Fraction(1, 2)})", "{2: 'a'}[Decimal('2')]",
        "{Decimal('2.0'): 'a'}[2]", "Decimal('2.0') in {2}", "2 in {Decimal('2')}", "0.5 in {Decimal('0.5')}",
        "sorted([Decimal('1.5'), 1, 0.5, Decimal('-0')])", "max(Decimal('1'), Decimal('1.0'))",
        "min(Decimal('1.0'), Decimal('1'))", "sum([Decimal('1.1'), Decimal('2.2')])", "sum([Decimal('0.1')] * 10, 0)",
        "Decimal('0.1') + Decimal('0.2')", "Decimal(1) / Decimal(3)", "Decimal(2) / Decimal(3) * 3",
        "Decimal('1E+999999') * 10", "Decimal('1E-999999') * Decimal('1E-30')", "Decimal('-0') + Decimal('-0')",
        "Decimal('-0') - Decimal('0')", "Decimal('0.5') == 0.5", "Decimal(0.1) == 0.1", "Decimal('0.1') < 0.2",
        "hash(Decimal('2')) == hash(2)", "hash(Decimal('2.0')) == hash(Decimal('2'))",
        "f\"{Decimal('2.675'):.2f}\"", "f\"{Decimal('12345678901234567890.125'):.2f}\"",
        "decimal.ROUND_05UP", "decimal.ROUND_HALF_DOWN", "decimal.Overflow.__mro__", "decimal.DivisionByZero.__mro__",
        "decimal.Underflow.__mro__", "decimal.FloatOperation.__mro__", "issubclass(decimal.DivisionUndefined, ZeroDivisionError)",
        "repr(decimal.InvalidOperation)", "decimal.Decimal.__module__", "divmod(Decimal(7), Decimal(-2))",
        "divmod(Decimal(1), Decimal(0))", "divmod(Decimal(0), Decimal(0))", "Decimal(7) // Decimal(0)",
        "Decimal(0) % Decimal(0)", "Decimal('1E+30') // Decimal('1E-10')", "_id(Decimal(10)) ** 30 * 7 + 1"]


def _pins():
    if BOOTSTRAP or not PINS.is_file():
        return {}
    return json.loads(PINS.read_text(encoding="utf-8"))


def cases():
    pins = _pins()
    # the decimal cells are bound through `_id`, so each is a RUN-TIME receiver: the operations this generator lists
    # as refused (`**`, `.sqrt()`, ...) then reach the runtime's keyed refusal at the call. On a STATICALLY known
    # receiver they are refused at compile time instead (generators/decimal_refusal.py)
    setup = SETUP + "".join(f"{n} = _id({e})\n" for n, e in DEC.items())
    cat = K.cells()
    K.require(set(cat), (), "decimal_port: the other-operand axis")
    rows = []
    # mixed operands: every catalogue cell (and the extras), both orders, every binary and comparison operator
    others = {**cat, **EXTRA}
    for d in MIX:
        for on, oe in others.items():
            for op in BINOPS + CMPOPS:
                if op == "**" and on not in POW_OTHERS:
                    continue  # `**` is a listed refusal: one keyed outcome, crossed with a few operand kinds only
                rows.append((f"mix.{d}.{on}.{op}", f"({d} {op} {oe})", f"mix_{d}"))
                rows.append((f"mixr.{d}.{on}.{op}", f"({oe} {op} {d})", f"mixr_{d}"))
            rows.append((f"mixdm.{d}.{on}", f"divmod({d}, {oe})", f"mix_{d}"))
            rows.append((f"mixdmr.{d}.{on}", f"divmod({oe}, {d})", f"mixr_{d}"))
    # decimal x decimal
    for a in DEC:
        for b in DEC:
            for op in BINOPS[:6] + ["==", "<"]:
                rows.append((f"dd.{a}.{b}.{op}", f"({a} {op} {b})", f"dd_{a}"))
            rows.append((f"dd.{a}.{b}.divmod", f"divmod({a}, {b})", f"dd_{a}"))
    # unary / methods / format over every decimal cell
    for d in DEC:
        for i, u in enumerate(UNARY):
            rows.append((f"un.{d}.{i:02d}", u.format(x=d), "unary"))
    # construction
    for i, c in enumerate(CONSTRUCT):
        rows.append((f"ctor.{i:02d}", f"Decimal({c})", "ctor"))
    for on, oe in cat.items():
        rows.append((f"ctorcat.{on}", f"Decimal({oe})", "ctor"))
    for i, c in enumerate(["Decimal(value='2.5')", "Decimal('2.5', None)", "Decimal('2.5', context=None)",
                           "Decimal('2.5', 5)", "Decimal()", "Decimal(value=3)", "MyDec('1.5') + 1",
                           "type(MyDec('1.5') + 1).__name__", "type(MyDec.from_float(0.5)).__name__",
                           "MyDec.from_float(0.5)", "Decimal.from_float('1')", "Decimal.from_number(1.5)",
                           "Decimal.from_number('1')", "Decimal('1').quantize(Decimal('0.1'), rounding='nope')",
                           "Decimal('1').quantize(Decimal('0.1'), context=5)", "Decimal('1').quantize('0.1')"]):
        rows.append((f"ctorkw.{i:02d}", c, "ctor"))
    # (decport6) the call shapes that reach the runtime's own binding of the constructor and of quantize (a keyword
    # carrier, `*` / `**`, a stored or `getattr` bound method, an unbound call, too many arguments) x receivers, and
    # the constructor's identity / result type for a one-argument call
    for rn, re_ in {"d": "Decimal('2.567')", "n": "Decimal('-7.5')", "s": "MyDec('2.5')"}.items():
        for i, c in enumerate(["{r}.quantize(Decimal('0.1'))", "{r}.quantize(Decimal('0.1'), decimal.ROUND_UP)",
                               "{r}.quantize(Decimal('0.1'), None, None)", "{r}.quantize(Decimal('0.1'), None, None, None)",
                               "{r}.quantize(Decimal('0.1'), rounding=decimal.ROUND_DOWN)", "{r}.quantize(exp=Decimal('0.1'))",
                               "{r}.quantize(**{{'exp': Decimal('0.1'), 'rounding': decimal.ROUND_CEILING}})",
                               "{r}.quantize(*[Decimal('0.1'), decimal.ROUND_FLOOR])",
                               "{r}.quantize(Decimal('0.1'), **{{'rounding': decimal.ROUND_UP}})",
                               "(lambda f: f(Decimal('0.1'), rounding=decimal.ROUND_UP))({r}.quantize)",
                               "getattr({r}, 'quantize')(Decimal('0.1'), rounding=decimal.ROUND_HALF_UP)",
                               "Decimal.quantize({r}, Decimal('0.1'), rounding=decimal.ROUND_UP)",
                               "{r}.quantize(Decimal('0.1'), context=None, rounding=decimal.ROUND_UP)",
                               "{r}.quantize()", "{r}.quantize(Decimal('0.1'), bogus=1)",
                               "Decimal({r}) is {r}", "(lambda v: Decimal(v) is v)({r})", "type(Decimal({r})).__name__",
                               "Decimal(*[{r}])", "Decimal(**{{'value': {r}}})", "Decimal(*['1.25', None])",
                               "Decimal(**{{'value': '1.25'}})", "Decimal(*['1.25'])", "(lambda v: Decimal(v) is v)(Decimal(Decimal('1.5')))"]):
            rows.append((f"shape6.{rn}.{i:02d}", c.format(r=re_), "ctor"))
    # (decport6) the arms the changed functions' coverage needs: an operand read that runs a Decimal operation inside a
    # comparison, str subclasses and interior whitespace in the constructor, a tuple whose exponent is beyond CPython's
    # bounds
    for i, c in enumerate(["Decimal('0.5') == _FracN(1, 2)", "Decimal('0.25') < _FracN(1, 2)", "Decimal('0.5') >= _FracN(1, 2)",
                           "Decimal(_S('1.5'))", "Decimal(_S('x1'))", "Decimal(_S(' 2_5 '))", "Decimal('1 2')",
                           "Decimal('1\\u00a02')", "Decimal('\\t3\\n')", "Decimal((0, (1,), 10**18))",
                           "Decimal((1, (2, 5), -10**19))"]):
        rows.append((f"cov6.{i:02d}", c, "ctor"))
    # (decport7) the arms of round 7's changed functions no other row reaches: format's argument checks and its
    # resource bounds (a width / precision of 10**8 or more, a fixed-point result beyond 10**8 digits on either side:
    # CPython builds such a string in well under a second, so its length is the observation and the runtime's loud
    # refusal is pinned), the three round(d, n) argument arms, an as_integer_ratio whose numerator is even
    for i, c in enumerate(["Decimal(1).__format__(5)", "format(Decimal('1.5'), _id('N'))",
                           "len(format(Decimal(1), '100000000'))", "len(format(Decimal('1E+100000001'), 'f'))",
                           "len(format(Decimal('0E-100000005'), 'f'))", "round(Decimal('1.25'), '2')",
                           "round(Decimal('1.25'), 2**63)", "round(Decimal('1.25'), -2**63)",
                           "Decimal('0.2').as_integer_ratio()", "Decimal('-0.75').as_integer_ratio()"]):
        rows.append((f"cov7.{i:02d}", c, "ctor"))
    # access paths
    for pn, pe in PATHS.items():
        for i, o in enumerate(PATH_OPS):
            rows.append((f"path.{pn}.{i}", o.format(x=pe), "paths"))
    for i, s in enumerate(SETS):
        rows.append((f"set.{i:02d}", s, "paths"))
    for cid, expr, group in rows:
        yield diffkit.case(cid, f"_x(lambda: {expr})", setup=setup, lanes=LANES, group=f"decport_{group}", label=f"decport {expr}",
                           pins=pins.get(cid, {}))
