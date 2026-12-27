"""The stdlib-producer number-representation generator (n569b): every value a runtime stdlib module (or a runtime
helper) computes in JS and hands back as a Python `int` or `float` keeps CPython's type and sign of zero.

A Python float that leaves a module as an UNBOXED integer-valued JS Number is read as an int (its type, its repr and
every int operation then disagree with CPython), and a Python int that leaves a module as JS `-0` carries a sign no
CPython int has. Both are entry-boundary defects: the value never passed the float authority (`__pyF`) or the int
authority (a canonical int: `__norm` of an exact BigInt, or a zero result made `+0`).

Axes (crossed in `cases()`):
  * PRODUCERS: every stdlib API that returns an int or a float it computed, enumerated from the module sources
    (`runtime/src/stdlib/*.js`), each fed the inputs that make a zero (both signs), a whole-valued float, a NaN or an
    infinity where the API admits one: `datetime.timedelta` (`days`, `seconds`, `microseconds`, `total_seconds()`,
    over every constructor argument, int and float, both zero signs, the half-microsecond rounding), `datetime`
    differences and fields, `math`, `cmath`, `fractions`, `decimal`, `json`, `random` (seeded), `unicodedata`,
    `itertools`, `collections`, `sys`, `bisect`, `heapq`, `operator`, `re`;
  * OBSERVERS of each producer value `x` (the sign-sensitive ones the review names): `repr(float(x))`,
    `math.copysign(1, float(x))`, `-x`, `x * -1`, `x // -1` (each as its type, repr and zero sign), `type(x)`;
  * LANES: `compile` (the package runtime) and `run` (the inline runtime of `pyths run`).

  python3.14 tests/differential/diffkit run   --gen tests/differential/generators/stdlib_numrepr_569b.py
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/stdlib_numrepr_569b.py \\
      --main-pyths <main pyths> --main-repo <main tree>
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

# KNOWN divergences of the build under test that are NOT this generator's property (each pre-existing on main and
# reasoned): the exact observation each lane must keep producing.
PINS = HERE / "stdlib_numrepr_569b.pins.json"

SETUP = '''import math, cmath, json, random, operator, itertools, collections, fractions, decimal, unicodedata, sys
import bisect, heapq, re
from datetime import timedelta, datetime, date
def _s(v):
    return (type(v).__name__, repr(v), math.copysign(1.0, float(v)))
_R = random.Random(12345)
_e0 = datetime(2020, 1, 1)
def _upd(c, m):
    c.update(m)
    return c
class _FS(float):
    pass
class _IS(int):
    pass
def _sub(c, m):
    c.subtract(m)
    return c
'''

# The observers: each maps the producer value `{x}` to one comparable observation.
OBSERVERS = {
    "float": "repr(float({x}))",
    "copysign": "math.copysign(1, float({x}))",
    "neg": "_s(-({x}))",
    "mulneg1": "_s(({x}) * -1)",
    "fdivneg1": "_s(({x}) // -1)",
    "type": "type({x}).__name__",
}

_TD_ARGS = {
    "0": "0", "negz": "-0.0", "posz": "0.0", "all_negz": "-0.0, -0.0, -0.0, -0.0, -0.0, -0.0, -0.0",
    "s_negz": "seconds=-0.0", "us_negz": "microseconds=-0.0", "ms_negz": "milliseconds=-0.0",
    "min_negz": "minutes=-0.0", "h_negz": "hours=-0.0", "w_negz": "weeks=-0.0", "1": "1", "neg1": "-1",
    "half_day": "0.5", "neg_half_day": "-0.5", "s_neg1": "seconds=-1", "us_neg1": "microseconds=-1",
    "us_half": "microseconds=0.5", "us_07": "microseconds=0.7", "us_neg07": "microseconds=-0.7",
    "us_big": "microseconds=2**60", "nan": "float('nan')", "inf": "float('-inf')", "str": "'a'", "none": "seconds=None",
    "over": "10**9", "under": "-10**9", "fsub": "_FS(-0.0)", "isub": "_IS(0)", "us_2half": "microseconds=2.5", "us_neg1half": "microseconds=-1.5",
    "us_neg2half": "microseconds=-2.5", "s_half_us": "seconds=1, microseconds=0.5", "ms_half": "milliseconds=0.0005",
    "big_s": "seconds=10**12", "w_neg": "weeks=-1, days=6", "s_float": "seconds=86400.0", "d_frac": "days=1e-11", "us_1half": "microseconds=1.5", "us_neghalf": "microseconds=-0.5",
    "us_neg_small": "microseconds=-0.4", "ms_small": "milliseconds=-0.0004", "s_frac": "seconds=-1e-7",
    "true": "True", "false": "False", "big": "999999999", "nbig": "-999999999", "mixed": "1, -86400",
    "w_half": "weeks=0.5", "h_frac": "hours=-1/3600000000",
}
_TD_FIELDS = ("days", "seconds", "microseconds", "total_seconds()")

PRODUCERS = {}
for _an, _a in _TD_ARGS.items():
    for _f in _TD_FIELDS:
        PRODUCERS[f"td.{_f.rstrip('()')}.{_an}"] = f"timedelta({_a}).{_f}"
PRODUCERS.update({
    # datetime: differences, fields, weekday, timetuple
    "dt.sub.days": "(_e0 - _e0).days",
    "dt.sub.total": "(_e0 - _e0).total_seconds()",
    "dt.sub.neg.days": "(_e0 - datetime(2020, 1, 1, 0, 0, 1)).days",
    "dt.sub.neg.secs": "(_e0 - datetime(2020, 1, 1, 0, 0, 1)).seconds",
    "dt.sub.neg.total": "(_e0 - datetime(2020, 1, 1, 0, 0, 1)).total_seconds()",
    "date.sub.days": "(date(2020, 1, 2) - date(2020, 1, 2)).days",
    "date.sub.total": "(date(2020, 1, 1) - date(2020, 1, 2)).total_seconds()",
    "date.weekday": "date(2024, 1, 1).weekday()",
    "date.isoweekday": "date(2024, 1, 1).isoweekday()",
    "dt.microsecond": "datetime(2020, 1, 1).microsecond",
    "dt.timetuple.sec": "_e0.timetuple()[5]",
    "dt.add.us": "(_e0 + timedelta(microseconds=-0.0)).microsecond",
    "dt.add.us1": "(_e0 + timedelta(microseconds=1)).microsecond", "dt.sub.us1": "(_e0 - timedelta(microseconds=1)).microsecond",
    "dt.sub.td.sec": "(_e0 - timedelta(seconds=1.5)).second", "td.eq": "int(timedelta(1) == timedelta(hours=24))",
    "td.eq.us": "int(timedelta(microseconds=1) == timedelta(0))", "td.lt": "int(timedelta(0) < timedelta(microseconds=1))",
    "td.lt.neg": "int(timedelta(microseconds=1) < timedelta(-1))",
    "dt.fromiso.us": "datetime.fromisoformat('2020-01-01T00:00:00').microsecond",
    "dt.strptime.sec": "datetime.strptime('00', '%S').second",
    # math
    "math.fsum.negz": "math.fsum([-0.0])", "math.fsum.empty": "math.fsum([])", "math.fsum.cancel": "math.fsum([1.0, -1.0])",
    "math.fsum.ints": "math.fsum([1, 2])", "math.sqrt.negz": "math.sqrt(-0.0)", "math.sqrt.4": "math.sqrt(4)",
    "math.fabs.negz": "math.fabs(-0.0)", "math.fabs.int": "math.fabs(-3)", "math.fmod.negz": "math.fmod(-0.0, 1)",
    "math.fmod.int": "math.fmod(-4, 2)", "math.modf.negz.0": "math.modf(-0.0)[0]", "math.modf.negz.1": "math.modf(-0.0)[1]",
    "math.modf.int.1": "math.modf(-3)[1]", "math.frexp.negz": "math.frexp(-0.0)[0]", "math.frexp.int.0": "math.frexp(4)[0]",
    "math.frexp.int.1": "math.frexp(0)[1]", "math.ldexp.negz": "math.ldexp(-0.0, 3)", "math.ldexp.int": "math.ldexp(1, 3)",
    "math.hypot.0": "math.hypot()", "math.hypot.negz": "math.hypot(-0.0)", "math.hypot.34": "math.hypot(3, 4)",
    "math.dist.0": "math.dist([0], [0])", "math.prod.empty": "math.prod([])", "math.prod.negz": "math.prod([-0.0])",
    "math.prod.mixed": "math.prod([2, -0.0])", "math.isqrt.0": "math.isqrt(0)", "math.gcd.0": "math.gcd(0, 0)",
    "math.gcd.neg": "math.gcd(0, -0)", "math.lcm.0": "math.lcm(0, -3)", "math.comb.0": "math.comb(3, 4)",
    "math.perm.0": "math.perm(3, 4)", "math.factorial.0": "math.factorial(0)", "math.log1p.negz": "math.log1p(-0.0)",
    "math.expm1.negz": "math.expm1(-0.0)", "math.atan.negz": "math.atan(-0.0)", "math.sin.negz": "math.sin(-0.0)",
    "math.sin.int": "math.sin(0)", "math.cos.0": "math.cos(0)", "math.tan.negz": "math.tan(-0.0)",
    "math.asin.negz": "math.asin(-0.0)", "math.acos.1": "math.acos(1)", "math.sinh.negz": "math.sinh(-0.0)",
    "math.tanh.negz": "math.tanh(-0.0)", "math.asinh.negz": "math.asinh(-0.0)", "math.atanh.negz": "math.atanh(-0.0)",
    "math.cosh.0": "math.cosh(0)", "math.erf.negz": "math.erf(-0.0)", "math.erfc.big": "math.erfc(0)",
    "math.gamma.1": "math.gamma(1)", "math.lgamma.1": "math.lgamma(1)", "math.exp.0": "math.exp(0)",
    "math.exp2.0": "math.exp2(0)", "math.log.1": "math.log(1)", "math.log2.4": "math.log2(4)",
    "math.log10.1": "math.log10(1)", "math.log.base": "math.log(8, 2)", "math.pow.negz": "math.pow(-0.0, 1)",
    "math.pow.int": "math.pow(2, 3)", "math.radians.negz": "math.radians(-0.0)", "math.degrees.negz": "math.degrees(-0.0)",
    "math.remainder.negz": "math.remainder(-0.0, 1)", "math.remainder.int": "math.remainder(4, 2)",
    "math.remainder.negres": "math.remainder(-4, 2)", "math.copysign.int": "math.copysign(0, -1)",
    "math.nextafter.0": "math.nextafter(0, 0)", "math.ulp.1": "math.ulp(1.0) * 0", "math.cbrt.negz": "math.cbrt(-0.0)",
    "math.cbrt.8": "math.cbrt(8)", "math.sumprod.0": "math.sumprod([], [])", "math.sumprod.negz": "math.sumprod([-0.0], [1])",
    "math.sumprod.int": "math.sumprod([0], [-1])", "math.fma.negz": "math.fma(-0.0, 1, -0.0)", "math.atan2.0": "math.atan2(0, 1)",
    "math.trunc.negz": "math.trunc(-0.0)", "math.floor.negz": "math.floor(-0.0)", "math.ceil.neg": "math.ceil(-0.5)",
    "math.pi0": "math.pi * 0", "math.inf": "math.inf", "math.nan": "math.nan",
    # cmath
    "cmath.phase.negz": "cmath.phase(-0.0)", "cmath.phase.0": "cmath.phase(0)", "cmath.phase.c": "cmath.phase(complex(-0.0, 0.0))",
    "cmath.polar.r": "cmath.polar(0j)[0]", "cmath.polar.phi": "cmath.polar(complex(-0.0, -0.0))[1]",
    "cmath.abs": "abs(cmath.rect(0, 0))", "cmath.rect.real": "cmath.rect(0, 0).real", "cmath.rect.imag": "cmath.rect(-0.0, 0).imag",
    "cmath.sqrt.real": "cmath.sqrt(-0j).real", "cmath.sqrt.imag": "cmath.sqrt(complex(0, -0.0)).imag",
    "cmath.exp.real": "cmath.exp(0).real", "cmath.exp.imag": "cmath.exp(complex(0, -0.0)).imag",
    "cmath.log.real": "cmath.log(1).real", "cmath.sin.imag": "cmath.sin(complex(-0.0, 0)).real",
    "complex.real": "complex(0, 1).real", "complex.imag": "complex(1, 0).imag", "complex.neg.imag": "(-complex(1, 0)).imag",
    "complex.abs": "abs(complex(0, 0))", "complex.mul.real": "(complex(0, 1) * complex(0, 1)).imag",
    # fractions
    "frac.float.0": "float(fractions.Fraction(0))", "frac.float.neg": "float(fractions.Fraction(-1, 2))",
    "frac.int": "int(fractions.Fraction(-1, 2))", "frac.floor": "math.floor(fractions.Fraction(1, 2))",
    "frac.ceil": "math.ceil(fractions.Fraction(-1, 2))", "frac.trunc": "math.trunc(fractions.Fraction(-1, 2))",
    "frac.round": "round(fractions.Fraction(-1, 2))", "frac.round.nd": "round(fractions.Fraction(-1, 3), 0)",
    "frac.num": "fractions.Fraction(0, -5).numerator", "frac.den": "fractions.Fraction(0, -5).denominator",
    "frac.mul.num": "(fractions.Fraction(0) * -1).numerator", "frac.fdiv": "fractions.Fraction(0) // -1",
    "frac.mod": "fractions.Fraction(-1) % 1", "frac.ratio": "fractions.Fraction(0).as_integer_ratio()[0]",
    "frac.fromfloat": "fractions.Fraction(-0.0).numerator",
    "frac.den.is": "int(fractions.Fraction(1, 3).denominator is 3)", "frac.num.is": "int(fractions.Fraction(-2, 3).numerator is -2)", "frac.mixed": "fractions.Fraction(1, 2) * 0.0",
    # decimal
    "dec.float.negz": "float(decimal.Decimal('-0'))", "dec.float.1": "float(decimal.Decimal('1'))",
    "dec.int": "int(decimal.Decimal('-0.5'))", "dec.int.negz": "int(decimal.Decimal('-0'))",
    "dec.round": "round(decimal.Decimal('-0.4'))", "dec.floor": "math.floor(decimal.Decimal('-0.0'))",
    "dec.ceil": "math.ceil(decimal.Decimal('-0.5'))", "dec.trunc": "math.trunc(decimal.Decimal('-0.5'))",
    "dec.ratio": "decimal.Decimal('-0').as_integer_ratio()[0]", "dec.adjusted": "decimal.Decimal('-0').adjusted()",
    # json
    "json.negz.int": "json.loads('-0')", "json.negz.float": "json.loads('-0.0')", "json.posz.float": "json.loads('0.0')",
    "json.e": "json.loads('1e0')", "json.negze": "json.loads('-0e0')", "json.arr": "json.loads('[0.0]')[0]",
    "json.obj": "json.loads('{\"a\": -0.0}')['a']", "json.big": "json.loads('1E400') * 0",
    "json.pf": "json.loads('-0', parse_float=float)", "json.pi": "json.loads('-0.0', parse_int=int)",
    # random (seeded)
    "rnd.uniform0": "_R.uniform(0, 0)", "rnd.uniform.negz": "_R.uniform(-0.0, -0.0)", "rnd.randint": "_R.randint(0, 0)",
    "rnd.randrange": "_R.randrange(0, 1)", "rnd.choice": "_R.choice([0.0])", "rnd.gauss0": "_R.gauss(0, 0)",
    "rnd.normal0": "_R.normalvariate(0, 0)", "rnd.triangular0": "_R.triangular(0, 0, 0)",
    "rnd.triangular.negz": "_R.triangular(-0.0, -0.0, -0.0)", "rnd.lognorm": "_R.lognormvariate(0, 0)",
    "rnd.getrandbits0": "_R.getrandbits(0)", "rnd.expo": "_R.expovariate(1) * 0", "rnd.random0": "_R.random() * 0",
    "rnd.vonmises": "_R.vonmisesvariate(0, 0) * 0", "rnd.binom0": "_R.binomialvariate(0, 0.5)",
    "rnd.binom.p0": "_R.binomialvariate(5, 0.0)", "rnd.beta": "_R.betavariate(1, 1) * 0",
    "rnd.mod.uniform": "random.uniform(1, 1)",
    # unicodedata
    "ucd.numeric": "unicodedata.numeric('0')", "ucd.numeric.1": "unicodedata.numeric('1')",
    "ucd.numeric.half": "unicodedata.numeric('\\u00bd')", "ucd.digit": "unicodedata.digit('0')",
    "ucd.decimal": "unicodedata.decimal('0')", "ucd.combining": "unicodedata.combining('a')",
    # itertools / collections / functools / operator
    "it.count.f": "next(itertools.count(0.0))", "it.count.negz": "next(itertools.count(-0.0))",
    "it.count.step": "list(itertools.islice(itertools.count(1.0, -1.0), 2))[1]",
    "it.count.istep": "list(itertools.islice(itertools.count(0, -0.0), 2))[1]",
    "it.count.f2": "list(itertools.islice(itertools.count(1.0), 2))[1]",
    "it.count.fstep": "list(itertools.islice(itertools.count(0, 0.5), 3))[2]",
    "it.count.int": "list(itertools.islice(itertools.count(-1), 2))[1]",
    "it.acc.f": "list(itertools.accumulate([1.0, 2.0]))[1]", "it.acc.i": "list(itertools.accumulate([-1, 1]))[1]",
    "it.acc": "list(itertools.accumulate([0, -0.0]))[1]",
    "it.acc.init": "list(itertools.accumulate([1, 2], initial=0.0))[1]",
    "it.acc.func": "list(itertools.accumulate([1.0, 2], operator.mul))[1]",
    "it.acc.funcinit": "list(itertools.accumulate([2], operator.mul, initial=-0.0))[1]",
    "it.count.kw": "next(itertools.count(start=1.0))", "it.count.kwstep": "list(itertools.islice(itertools.count(1, step=0.5), 2))[1]",
    "it.count.kwboth": "list(itertools.islice(itertools.count(start=-0.0, step=0), 2))[1]", "it.acc.mul": "list(itertools.accumulate([0, -5], operator.mul))[1]",
    "coll.counter.total": "collections.Counter().total()", "coll.counter.sub": "(collections.Counter(a=1) - collections.Counter(a=1))['a']",
    "coll.counter.get": "collections.Counter(a=0.0)['a']",
    "coll.c.copy.negz": "collections.Counter({'a': -0.0})['a']", "coll.c.upd.f": "_upd(collections.Counter(a=1), {'a': 1.0})['a']",
    "coll.c.upd.negz": "_upd(collections.Counter(b=1), {'a': -0.0})['a']", "coll.c.upd.i": "_upd(collections.Counter(a=1), {'a': -1})['a']",
    "coll.c.upd.it": "_upd(collections.Counter(a=1.0), 'aa')['a']", "coll.c.elems": "collections.Counter('aa')['a']",
    "coll.c.sub.f": "_sub(collections.Counter(a=1), {'a': 1.0})['a']", "coll.c.sub.it": "_sub(collections.Counter(a=1.0), 'a')['a']",
    "coll.c.sub.negz": "_sub(collections.Counter(), {'a': 0.0})['a']", "coll.c.total.f": "collections.Counter({'a': 1.5, 'b': 0.5}).total()",
    "coll.c.total.i": "collections.Counter({'a': 1, 'b': -1}).total()", "coll.c.add.f": "(collections.Counter({'a': 1.5}) + collections.Counter({'a': 0.5}))['a']",
    "coll.c.add.only": "(collections.Counter() + collections.Counter({'a': 2.0}))['a']", "coll.c.add.zero": "(collections.Counter({'a': 1.0}) + collections.Counter({'a': -1.0}))['a']",
    "coll.c.sub2.f": "(collections.Counter({'a': 3.0}) - collections.Counter({'a': 1.0}))['a']", "coll.c.sub2.only": "(collections.Counter() - collections.Counter({'a': -2.0}))['a']",
    "coll.c.sub2.onlypos": "(collections.Counter() - collections.Counter({'a': 2.0}))['a']",
    "coll.c.kw": "collections.Counter(a=-0.0)['a']",
    "coll.c.upd.map": "_upd(collections.Counter(a=1), collections.Counter(a=1.0))['a']",
    "coll.c.upd.mapfast": "collections.Counter(collections.Counter(a=-0.0))['a']",
    "coll.c.upd.dict": "_upd(collections.Counter(a=1), dict(a=1.0))['a']",
    "coll.c.sub.map": "_sub(collections.Counter(a=1), collections.Counter(a=1.0))['a']",
    "coll.c.add.miss": "(collections.Counter(a=1.0) + collections.Counter(b=1))['a']",
    "coll.c.sub2.miss": "(collections.Counter(a=1.0) - collections.Counter(b=1))['a']",
    "it.count.kwstep0": "next(itertools.count(step=0.5))", "coll.c.kwupd": "_upd(collections.Counter(a=1), collections.Counter(a=0.5))['a']",
    "coll.c.sub.ctr": "_sub(collections.Counter(a=1), collections.Counter(a=0.5))['a']", "coll.c.list": "collections.Counter([0.0, 0.0])[0.0]", "coll.counter.mc": "collections.Counter('a').most_common()[0][1]",
    "coll.deque.idx": "collections.deque([0]).index(0)", "coll.deque.count": "collections.deque([]).count(0)",
    "ft.reduce": "functools.reduce(operator.mul, [0, -5])", "op.neg": "operator.neg(0)", "op.mul": "operator.mul(0, -1)",
    "op.truediv": "operator.truediv(0, -1)", "op.index": "operator.index(0)", "op.countof": "operator.countOf([], 0)",
    # sys / bisect / heapq / re
    "sys.maxsize": "sys.maxsize * 0", "sys.fi.max.v": "sys.float_info.max", "sys.fi.max": "sys.float_info.max * 0", "sys.fi.eps": "sys.float_info.epsilon * 0",
    "sys.hash.inf": "sys.hash_info.inf * 0", "bisect.l": "bisect.bisect_left([], 0)", "bisect.r": "bisect.bisect_right([0.0], -0.0)",
    "heapq.pop": "heapq.heappop([-0.0])", "heapq.small": "heapq.nsmallest(1, [0.0])[0]",
    "re.start": "re.match('a', 'a').start()", "re.span": "re.search('', '').span()[0]", "re.end": "re.match('', 'a').end()",
    # builtin helpers that compute a number
    "bi.sum.empty": "sum([])", "bi.sum.negz": "sum([-0.0])", "bi.sum.start": "sum([], -0.0)",
    "bi.abs.negz": "abs(-0.0)", "bi.divmod.f": "divmod(-0.0, 1)[0]", "bi.divmod.fm": "divmod(0.0, -1)[1]",
    "bi.pow.f": "pow(-0.0, 1)", "bi.pow.neg": "pow(2, -1) * 0", "bi.round.f": "round(-0.4, 0)",
    "bi.round.i": "round(-0.4)", "bi.float.trunc": "(-0.5).__trunc__()", "bi.ratio": "(-0.0).as_integer_ratio()[0]",
    "bi.fromhex": "float.fromhex('-0x0p0')", "bi.fromhex.1": "float.fromhex('0x1p0')", "bi.bitlen": "(0).bit_length()",
    "bi.int.str": "int('-0')", "bi.float.str": "float('-0')", "bi.min": "min(-0.0, 0)", "bi.max": "max(0, -0.0)",
    "bi.len": "len([])", "bi.hash": "hash(-0.0)", "bi.truediv": "0 / -1", "bi.truediv.ii": "-0 / 1",
})

# APIs `pyths` refuses at COMPILE time (a loud "not supported yet" error, a documented value-domain contract, not a
# wrong value): no program reaches a runtime producer, so they are not rows here.
REFUSED_AT_COMPILE = ("math.cbrt", "math.dist", "math.erf", "math.erfc", "math.exp2", "math.fma", "math.frexp",
                      "math.gamma", "math.ldexp", "math.lgamma", "math.modf", "math.nextafter", "math.remainder",
                      "math.sumprod", "math.ulp", "operator.countOf", "operator.index", "sys.hash_info")
PRODUCERS = {k: v for k, v in PRODUCERS.items() if not any(r + "(" in v or r + "." in v for r in REFUSED_AT_COMPILE)}


def cases():
    pins = json.loads(PINS.read_text(encoding="utf-8")) if PINS.is_file() else {}
    lanes = ("compile", "run")
    for pn, p in PRODUCERS.items():
        for on, o in OBSERVERS.items():
            cid = f"SN.{pn}.{on}"
            yield diffkit.case(cid, o.format(x=p), setup=SETUP, lanes=lanes, group="SN", label=o.format(x=p),
                               pins=pins.get(cid, {}))
