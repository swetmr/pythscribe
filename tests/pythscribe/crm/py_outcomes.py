"""#534 C2 (requirements §4.3, §4.6): the Python-level outcome of a corpus row, two ways.

* `cpython_outcome` -- what THIS interpreter returns or raises for the Python expression (`math.<f>(x)`,
  `math.atan2(y, x)`, `x ** y`, `math.pow(x, y)`), read as raw bits.
* `cr_outcome` -- what pythscribe returns or raises: the CR raw result composed with #493a's raising
  cells by the CPython `math_1` / `math_pow` / `float_pow` decision over the CR result's CLASS
  (requirements §4.3: pre-guards on the input, post-guards on the CR result, D5p for `**`).

Outcomes are tuples: ("value", bits) | ("raise", "ValueError" | "OverflowError" | "ZeroDivisionError") |
("complex",). Pure stdlib: runs under the pinned PYTHS_ORACLE_PYTHON (3.14.7) without mpmath.
"""
from __future__ import annotations

import math
import struct

NAN = 0x7FF8000000000000


def f(b: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", b))[0]


def bits(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def isnan_b(b: int) -> bool:
    return (b >> 52) & 0x7FF == 0x7FF and (b & ((1 << 52) - 1)) != 0


def isinf_b(b: int) -> bool:
    return (b & ~(1 << 63)) == 0x7FF0000000000000


ONE_ARG = ("exp", "log", "log2", "log10", "sin", "cos", "tan", "asin", "acos", "atan")
OPS = {**{g: ("math." + g,) for g in ONE_ARG}, "atan2": ("math.atan2",), "pow": ("pow", "mpow")}


def _arg0(flags: int, b: int):
    x = f(b)
    if flags & 1 and math.isfinite(x) and x == int(x):
        return int(x)
    return x


def cpython_outcome(op: str, flags: int, args: tuple[int, ...]):
    try:
        if op.startswith("math.") and op != "math.atan2":
            r = getattr(math, op[5:])(_arg0(flags, args[0]))
        elif op == "math.atan2":
            r = math.atan2(f(args[0]), f(args[1]))
        elif op == "pow":
            r = _arg0(flags, args[0]) ** f(args[1])
        elif op == "mpow":
            r = math.pow(_arg0(flags, args[0]), f(args[1]))
        else:
            raise ValueError(op)
    except (ValueError, OverflowError, ZeroDivisionError) as e:
        return ("raise", type(e).__name__)
    if isinstance(r, complex):
        return ("complex",)
    return ("value", NAN if r != r else bits(float(r)))


def _odd_int(y: float) -> bool:
    return math.isfinite(y) and y == math.floor(y) and math.fmod(abs(y), 2.0) == 1.0


def cr_outcome(op: str, args: tuple[int, ...], cr: int):
    """pythscribe's outcome for the row, from the committed CR raw result `cr`."""
    if op.startswith("math.") and op != "math.atan2":
        g = op[5:]
        x = f(args[0])
        if x != x:
            return ("value", NAN)
        if g in ("log", "log2", "log10") and x <= 0.0:
            return ("raise", "ValueError")
        if g in ("asin", "acos") and abs(x) > 1.0:
            return ("raise", "ValueError")
        if g in ("sin", "cos", "tan") and math.isinf(x):
            return ("raise", "ValueError")
        if isnan_b(cr):
            return ("raise", "ValueError")
        if isinf_b(cr) and math.isfinite(x):
            return ("raise", "OverflowError" if g == "exp" else "ValueError")
        return ("value", cr)
    if op == "math.atan2":
        return ("value", NAN if isnan_b(cr) else cr)
    x, y = f(args[0]), f(args[1])
    finite = math.isfinite(x) and math.isfinite(y)
    if op == "mpow":
        # CPython `math_pow` decides NaN inputs by CLASS before libm (r1 B2): NaN**0 = 1, 1**NaN = 1
        if x != x:
            return ("value", bits(1.0) if y == 0.0 else NAN)
        if y != y:
            return ("value", bits(1.0) if x == 1.0 else NAN)
        if finite:
            if isnan_b(cr):
                return ("raise", "ValueError")
            if isinf_b(cr):
                return ("raise", "ValueError" if x == 0.0 else "OverflowError")
        return ("value", NAN if isnan_b(cr) else cr)
    # float `**` (D5p): the ordered guard sequence of CPython's float_pow around the CR routine
    if y == 0.0:
        return ("value", bits(1.0))
    # CPython `float_pow`'s NaN specials, by CLASS (r1 B2): nan**w = nan (w != 0), 1**nan = 1
    if x != x:
        return ("value", NAN)
    if y != y:
        return ("value", bits(1.0) if x == 1.0 else NAN)
    if finite:
        if x == 0.0 and y < 0.0:
            return ("raise", "ZeroDivisionError")
        if x < 0.0 and y != math.floor(y):
            return ("complex",)
        if isinf_b(cr):
            return ("raise", "OverflowError")
    return ("value", NAN if isnan_b(cr) else cr)


def same(a, b) -> bool:
    return a == b  # values are compared on canonical bits: NaN results compare by class (requirements §4.4)


def kind(cp, cr) -> str:
    if cp[0] == "value" and cr[0] == "value":
        return "value"
    if cp[0] == "raise" and cr[0] == "raise":
        return "error-kind"
    return "error-occurrence"
