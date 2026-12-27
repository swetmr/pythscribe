"""A shared diffkit generator: `complex` arithmetic (#639 M7), ported from CPython 3.14.7's `Objects/complexobject.c`.

What CPython answers is decided by `COMPLEX_BINOP` (a complex and a REAL operand combine without coercing the real:
`_Py_c_*` / `_Py_cr_*` / `_Py_rc_*`, 3.14's mixed-mode rules), `_Py_c_prod` / `_Py_c_quot` / `_Py_rc_quot` (Smith's
division, C11 Annex G's recovery of infinities and zeros, a zero divisor raising ZeroDivisionError) and
`complex_pow` (`c_powi` for a small integral exponent, `_Py_c_pow` otherwise, "zero to a negative or complex
power", "complex exponentiation", "complex modulo"). The axes are those branches:

  complex cells  zeros of every sign, +-1, 1j, a big / tiny magnitude, infinite and NaN parts, a complex subclass
  other operand  EVERY cell of the shared edge-value catalogue (`K.require`) and the complex cells themselves
  operations     + - * / ** in both orders; pow with a modulus

  python3.14 tests/differential/diffkit run --gen tests/differential/generators/complex_arith.py

PINS: `complex_arith.pins.json` (rows known to differ, each with its reason). `COMPLEX_ARITH_BOOTSTRAP=1` runs unpinned.
Which NaN a `+ - * /` answers is a CPython build's compiled operand order: every other row is judged against the
RELEASE host's build (`complex_host.py`: a row this host's CPython answers differently is pinned to the Windows
record, `complex_arith.host.json`).
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import diffkit  # noqa: E402
import complex_host  # noqa: E402

K = diffkit.catalogue
PINS = HERE / "complex_arith.pins.json"
FINITE = HERE / "complex_arith.finite.json"
LANES = ("compile", "run")
BOOTSTRAP = os.environ.get("COMPLEX_ARITH_BOOTSTRAP") == "1"

_STRUCT_F = '''import struct


def _f(h):
    return struct.unpack(">d", bytes.fromhex(h))[0]
'''
assert K.SETUP.count(_STRUCT_F) == 1, "the catalogue setup changed: re-derive complex_arith's float constructor"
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
import cmath
def _id(v):
    return v


def _x(f):
    try:
        return f()
    except Exception as e:
        return ('raise', type(e).__name__, str(e))
'''
CPLX = {"z0": "complex(0.0, 0.0)", "zn0": "complex(-0.0, 0.0)", "z0n": "complex(0.0, -0.0)", "znn": "complex(-0.0, -0.0)",
        "z1": "complex(1.0, 0.0)", "zm1": "complex(-1.0, 0.0)", "zj": "1j", "zmj": "-1j", "z12": "complex(1.5, -2.0)",
        "zbig": "complex(1e300, 1e300)", "ztiny": "complex(5e-324, -5e-324)", "zinf": "complex(float('inf'), 0.0)",
        "zinfj": "complex(1.0, float('-inf'))", "znan": "complex(float('nan'), 1.0)", "zsub": "ComplexSub(2.0)",
        # C11 Annex G's recovery arms: a NaN imaginary part, an overflowing product with a NaN, inf with a NaN, inf+infj
        "znanj": "complex(1.0, float('nan'))", "zbign": "complex(1e300, float('nan'))",
        "zinfn": "complex(float('inf'), float('nan'))", "zinfinf": "complex(float('inf'), float('inf'))",
        "znanbig": "complex(float('nan'), 1e300)", "znaninf": "complex(float('nan'), float('inf'))"}
OPS = ["+", "-", "*", "/", "**"]


def _pins():
    """The runtime's own pins (`complex_arith.pins.json`) and the host maths library's (`complex_arith.finite.json`:
    a row whose port calls the host's maths library and lands another last digit; none today)."""
    if BOOTSTRAP or not PINS.is_file():
        return {}
    out = {}
    for path in (FINITE, PINS):
        for cid, lanes in json.loads(path.read_text(encoding="utf-8")).items():
            out.setdefault(cid, {}).update(lanes)
    return out


def cases():
    pins = _pins()
    setup = SETUP + "".join(f"{n} = _id({e})\n" for n, e in CPLX.items())
    cat = K.cells()
    K.require(set(cat), (), "complex_arith: the other-operand axis")
    # (+ an int past the double range: real_to_double's OverflowError)
    others = {**cat, **{f"c_{n}": n for n in CPLX}, "x_huge": "10**400", "x_mhuge": "-(10**400)"}
    rows = []
    for z in CPLX:
        for on, oe in others.items():
            for op in OPS:
                rows.append((f"ca.{z}.{on}.{op}", f"({z} {op} {oe})", f"ca_{z}"))
                rows.append((f"car.{z}.{on}.{op}", f"({oe} {op} {z})", f"car_{z}"))
        for i, m in enumerate(["pow({z}, 2, 3)", "pow(2, {z}, 3)", "pow(2, 3, {z})", "pow({z}, 2)", "pow({z}, -1)",
                               "pow({z}, 101)", "pow({z}, 100)", "pow({z}, 0.5)", "{z} ** -2", "-{z}", "+{z}", "abs({z})",
                               "{z}.__pow__(2, 3)", "{z}.__rpow__(2, 3)", "{z}.__pow__(2, None)", "{z}.__add__('a')"]):
            rows.append((f"cm.{z}.{i:02d}", m.format(z=z), "cmisc"))
    # the arithmetic dunders called EXPLICITLY (`z.__rsub__(w)`): the only route to a reflected dunder's complex-operand
    # arm (an operator `w - z` with a complex `w` is answered by `w.__sub__`), crossed with complex and real operands
    dund = ["__add__", "__radd__", "__sub__", "__rsub__", "__mul__", "__rmul__", "__truediv__", "__rtruediv__"]
    # (no `-float('nan')` here: an explicit method call's argument loses a NaN's sign under NODE_V8_COVERAGE on main
    # too -- a pre-existing call-transport finding, reported; the operator rows keep the catalogue's `-nan` cells)
    reals = {"r15": "1.5", "r0": "0.0", "rn0": "-0.0", "rnan": "float('nan')", "ri2": "2", "rhuge": "10**400",
             "rtrue": "True"}
    for z in CPLX:
        for wn, we in {**{f"c_{n}": n for n in CPLX}, **reals}.items():
            for d in dund:
                rows.append((f"cd.{z}.{wn}.{d}", f"{z}.{d}({we})", f"cd_{z}"))
    # the OTHER runtime copy's complex (`pyths run` inlines one runtime, the package `cmath` builds its results with
    # the package copy): COMPLEX_BINOP's complex-complex arm by PyComplex_Check (the brand), not this copy's class
    for xn, xe in {"xexp": "cmath.exp(0j)", "xrect": "cmath.rect(2.0, -0.0)"}.items():
        for z in CPLX:
            for op in ("+", "-", "*", "/"):
                rows.append((f"cx.{xn}.{z}.{op}", f"({xe} {op} {z})", "cx"))
                rows.append((f"cxr.{xn}.{z}.{op}", f"({z} {op} {xe})", "cx"))
    host = complex_host.Host(HERE / "complex_arith.host.json", setup, {cid: f"_x(lambda: {expr})" for cid, expr, _ in rows})
    for cid, expr, group in rows:
        own = pins.get(cid, {})  # (a row never carries both: the host record leaves a pinned row to its pin)
        yield diffkit.case(cid, f"_x(lambda: {expr})", setup=setup, lanes=LANES, group=f"complexar_{group}",
                           label=f"complexar {expr}", pins=own or host.pins(cid, LANES))
