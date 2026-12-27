"""A shared diffkit generator: the exponent boundaries of the `decimal` value model (#637), through the shipped path.

CPython holds a Decimal's exponent as an `mpd_ssize_t` (int64): every value whose exponent lies inside the exact
conversion's limits exists (`mpdecimal.h`: MPD_MAX_EMAX = 999999999999999999, MPD_MIN_ETINY = -1999999999999999997;
beyond them the constructor signals InvalidOperation), and every operation on it is exact integer arithmetic on the
exponent. The case space:

  exponents     2**31, 2**51, 2**53, 2**63, MPD_MAX_EMAX, MPD_MIN_EMIN, MPD_MIN_ETINY, each -1 / +0 / +1, both signs
                (the JS number's edges: 2**51 the runtime's narrow form, 2**53 a double's exact integers; 2**63 beyond
                int64; CPython's own limits)
  coefficients  1, -1, 0, a 28-digit one, 12.5 (an adjusted exponent one above the exponent's digit)
  constructors  a string literal (the compile-time pass sees it), a run-time string, `value=` by keyword, a tuple
                `(sign, digits, exponent)` with an int exponent; the int and `from_float` forms as the OTHER operand
                (neither can carry such an exponent itself); `Context.create_decimal` is not exported (a documented
                contract: no context object exists) and is crossed in the decimal gate's `expbound` set instead
  operations    every public attribute of CPython's `decimal.Decimal` that the runtime ports, enumerated by
                introspection (`dir(Decimal)` minus the shipped `_UNPORTED` / `_UNPORTED_SLOTS` lists and object's own
                slots), each through its templates below (the run fails on a ported name without one), plus the rich
                comparisons, `hash`, `str` / `repr` / `format`, with an int, a `from_float` value, the opposite
                exponent, the next exponent and itself as the other operand

Excluded by construction (each counted in `EXCLUDED`): the integer conversions (`int`, `math.floor` / `ceil` / `trunc`,
`round(x)`) of a nonzero value with a positive exponent above 10**8 (every positive one here), `as_integer_ratio` of a
nonzero value (every exponent here is beyond 10**8 in magnitude), and a fixed-point format: CPython builds a result of
2**31 or more digits there and does not finish or runs out of memory (measured: more than 120 s, or MemoryError under
a 3 GB cap); the fixed-point formats (`'.2f'`, `'.1%'`, `'f'`) are rows only where the result is short (a zero with a
positive exponent; a zero or a small value with a precision); the runtime refuses each loudly by its resource bound (`decimal.js:_DIGITS_BOUND`, a result of more than
10**8 digits), which is not a value-domain question of the exponent.

  python3.14 tests/differential/diffkit run   --gen tests/differential/generators/decimal_expbound.py
  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/decimal_expbound.py \\
      --main-pyths <main pyths> --main-repo <main tree>

Every case id is ASCII letters, digits, '.', '_' and '-' only.
"""
import re
import sys
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
import diffkit  # noqa: E402

LANES = ("compile", "run")
MAX_EMAX, MIN_EMIN, MIN_ETINY = 999999999999999999, -999999999999999999, -1999999999999999997
BASES = [("p31", 2 ** 31), ("p51", 2 ** 51), ("p53", 2 ** 53), ("p63", 2 ** 63), ("emax", MAX_EMAX),
         ("emin", MIN_EMIN), ("etiny", MIN_ETINY)]
# (id, string coefficient, sign, digits, exponent shift of the tuple form)
COEFFS = [("one", "1", 0, "1", 0), ("neg", "-1", 1, "1", 0), ("zero", "0", 0, "0", 0),
          ("c28", "1234567890123456789012345678", 0, "1234567890123456789012345678", 0), ("frac", "12.5", 0, "125", -1)]
FORMS = ("lit", "dyn", "kw", "tup")

SETUP = r'''
import math
from decimal import Decimal


def _s(v):
    return v


def _o(v):
    if isinstance(v, Decimal):
        return ('Decimal', type(v).__name__, str(v))
    if isinstance(v, (tuple, list)):
        return tuple(_o(e) for e in v)
    return (type(v).__name__, repr(v))


def _x(f):
    try:
        v = f()
    except Exception as e:
        return ('raise', type(e).__name__, str(e))
    return _o(v)
'''


def exponents() -> list:
    """(id, exponent) for every boundary: each base -1 / +0 / +1, both signs (a value once)."""
    out, seen = [], set()
    for bid, b in BASES:
        for oid, off in (("m1", -1), ("0", 0), ("p1", 1)):
            for sid, sg in (("", 1), ("n", -1)):
                e = sg * (b + off)
                if e not in seen:
                    seen.add(e)
                    out.append((f"{sid}{bid}{oid}", e))
    return out


def ctor(form: str, coeff: tuple, e: int) -> str:
    """The constructor expression of the value `coeff` x 10**e in one form."""
    _cid, s, sign, digits, shift = coeff
    text = f"{s}E{e:+d}"
    if form == "lit":
        return f"Decimal({text!r})"
    if form == "dyn":
        return f"Decimal(_s({text!r}))"
    if form == "kw":
        return f"Decimal(value={text!r})"
    return f"Decimal(({sign}, ({', '.join(digits)},), {e + shift}))"


def ported() -> list:
    """The public attributes of CPython's Decimal the shipped runtime ports (introspection minus the refused lists)."""
    src = (REPO / "runtime" / "src" / "stdlib" / "decimal.js").read_text(encoding="utf-8")
    refused = set()
    for var in ("_UNPORTED", "_UNPORTED_SLOTS"):
        m = re.search(rf"const {var} = \[(.*?)\];", src, re.S)
        if m is None:
            raise diffkit.DiffkitError(f"decimal_expbound: decimal.js's {var} list moved")
        refused |= set(re.findall(r'"(\w+)"', m.group(1)))
    names = sorted(set(dir(Decimal)) - set(dir(object)) - refused - {"__module__"})
    if len(names) < 40:
        raise diffkit.DiffkitError(f"decimal_expbound: implausibly few ported names: {names}")
    return names


# templates per ported name: `{x}` the boundary value, `{y}` the opposite exponent, `{n}` the next exponent (same form)
T = {
    "__abs__": ["abs({x})"], "__neg__": ["-{x}"], "__pos__": ["+{x}"], "__bool__": ["bool({x})"],
    "__add__": ["{x} + 7", "{x} + {y}", "{x} + {n}", "{x} + Decimal.from_float(0.1)"],
    "__radd__": ["7 + {x}"],
    "__sub__": ["{x} - 7", "{x} - {x}", "{x} - {n}"], "__rsub__": ["7 - {x}"],
    "__mul__": ["{x} * 7", "{x} * {y}", "{x} * {n}", "{x} * Decimal.from_float(0.5)"], "__rmul__": ["7 * {x}"],
    "__truediv__": ["{x} / 7", "{x} / {y}", "{x} / {x}"], "__rtruediv__": ["7 / {x}"],
    "__floordiv__": ["{x} // 7", "{x} // {n}"], "__rfloordiv__": ["7 // {x}"],
    "__mod__": ["{x} % 7", "{x} % {n}"], "__rmod__": ["7 % {x}"],
    "__divmod__": ["divmod({x}, 7)"], "__rdivmod__": ["divmod(7, {x})"],
    "__float__": ["float({x})"], "__complex__": ["complex({x})"],
    "__int__": ["int({x})"], "__floor__": ["math.floor({x})"], "__ceil__": ["math.ceil({x})"],
    "__trunc__": ["math.trunc({x})"], "__round__": ["round({x})", "round({x}, 2)", "round({x}, -3)"],
    "__copy__": ["{x}.__copy__()"], "__deepcopy__": ["{x}.__deepcopy__({{}})"],
    "adjusted": ["{x}.adjusted()"], "as_integer_ratio": ["{x}.as_integer_ratio()"], "canonical": ["{x}.canonical()"],
    "compare": ["{x}.compare({y})", "{x}.compare({n})", "{x}.compare(7)"], "conjugate": ["{x}.conjugate()"],
    "copy_abs": ["{x}.copy_abs()"], "copy_negate": ["{x}.copy_negate()"],
    "copy_sign": ["{x}.copy_sign(Decimal(-1))", "Decimal(3).copy_sign({x})"],
    "from_float": ["Decimal.from_float(0.5) + {x}"], "from_number": ["Decimal.from_number({x})"],
    "imag": ["{x}.imag"], "real": ["{x}.real"], "is_canonical": ["{x}.is_canonical()"],
    "is_finite": ["{x}.is_finite()"], "is_infinite": ["{x}.is_infinite()"], "is_nan": ["{x}.is_nan()"],
    "is_qnan": ["{x}.is_qnan()"], "is_signed": ["{x}.is_signed()"], "is_snan": ["{x}.is_snan()"],
    "is_zero": ["{x}.is_zero()"], "radix": ["{x}.radix()"],
    "quantize": ["{x}.quantize(Decimal('1E-2'))", "{x}.quantize({x})", "Decimal(5).quantize({x})"],
    "to_eng_string": ["{x}.to_eng_string()"],
}
# object's own slots the class defines (comparisons, hash, str, repr, format) and the constructor itself
EXTRA = ["{x} == {y}", "{x} == {n}", "{x} != {x}", "{x} < {n}", "{x} >= {y}", "{x} == 7", "{x} > Decimal.from_float(0.5)",
         "hash({x})", "str({x})", "repr({x})", "format({x}, 'e')", "format({x}, '.3e')", "format({x}, '.5g')",
         "format({x}, '')", "f'{{{x}}}'", "Decimal({x})", "Decimal(str({x})) == {x}"]
# fixed-point formats: CPython builds every digit, so only where the result is short (a zero; a small value with a
# precision) -- the others are excluded (EXCLUDED)
FIXED = ["format({x}, '.2f')", "format({x}, '.1%')", "format({x}, 'f')"]
INT_CONV = {"int({x})", "math.floor({x})", "math.ceil({x})", "math.trunc({x})", "round({x})"}
EXCLUDED = {"integer conversion of a value of more than 10**8 digits": 0, "as_integer_ratio beyond 10**8": 0,
            "fixed-point format of more than 10**8 digits": 0}


def rows():
    names = ported()
    missing = [n for n in names if n not in T]
    if missing:
        raise diffkit.DiffkitError(f"decimal_expbound: ported names without a template: {missing}")
    templates = ([(n, i, t) for n in names for i, t in enumerate(T[n])] + [("obj", i, t) for i, t in enumerate(EXTRA)]
                 + [("fixed", i, t) for i, t in enumerate(FIXED)])
    for eid, e in exponents():
        for coeff in COEFFS:
            nonzero = coeff[0] != "zero"
            for form in FORMS:
                x, y, n = ctor(form, coeff, e), ctor(form, COEFFS[0], -e), ctor(form, COEFFS[0], e + 1)
                group = f"eb_{eid}_{coeff[0]}_{form}"
                for name, i, t in templates:
                    if nonzero and e > 10 ** 8 and t in INT_CONV:
                        EXCLUDED["integer conversion of a value of more than 10**8 digits"] += 1
                        continue
                    # a fixed-point form is short for a zero with a positive exponent, or with a precision; for a
                    # nonzero only with a precision and a negative exponent
                    if name == "fixed" and (t == "format({x}, 'f')" and (nonzero or e < 0) or nonzero and e > 0):
                        EXCLUDED["fixed-point format of more than 10**8 digits"] += 1
                        continue
                    if nonzero and name == "as_integer_ratio":
                        EXCLUDED["as_integer_ratio beyond 10**8"] += 1
                        continue
                    cid = f"eb.{eid}.{coeff[0]}.{form}.{name.strip('_')}.{i}"
                    yield cid, t.format(x=x, y=y, n=n), group


def cases():
    for cid, expr, group in rows():
        yield diffkit.case(cid, f"_x(lambda: {expr})", setup=SETUP, lanes=LANES, group=group, label=f"expbound {expr}")
