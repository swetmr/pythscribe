"""THE documented engine NaN of float `%` and `//` with an infinite dividend (`docs/known-limitations.md`: a numeric
kernel and an `@wasm` function return Linux's NaN for `+inf % y` and `+inf // y` on every platform).

CPython's `float_rem` / `_float_div_mod` (`Objects/floatobject.c`) take that NaN from the C library's `fmod`, and C
libraries differ in its sign: glibc gives the x86-64 default NaN `0xfff8000000000000` whatever the dividend's sign, the
Windows UCRT the dividend's sign (`+inf` gives `0x7ff8000000000000`). The engine's own `fmod` gives `0xfff8...` on
every host. A check that compares the engine with CPython bit for bit expects, on exactly these cells, the engine's
documented NaN, and CPython's there to be one of the two C library forms (anything else is RED)."""
from __future__ import annotations

import math
import struct

ENGINE_NAN = 0xFFF8000000000000  # the x86-64 default NaN (`inf / inf` in `f64.div`): glibc's, and the engine's
_DIVIDEND_SIGN = {True: 0xFFF8000000000000, False: 0x7FF8000000000000}  # the UCRT's: the dividend's sign


def bits(v: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", float(v)))[0]


def documented_cell(op: str, operands) -> bool:
    """A float `%` / `//` cell whose NaN `fmod` creates: an infinite float dividend, a divisor that is a non-zero
    number (an int, or a float that is neither zero nor NaN)."""
    if op not in ("%", "//") or len(operands) != 2:
        return False
    x, y = operands
    if isinstance(x, bool) or not isinstance(x, float) or not math.isinf(x):
        return False
    if isinstance(y, bool) or not isinstance(y, (int, float)):
        return False
    return y != 0 and y == y


def cpython_forms(operands) -> set[int]:
    """The NaN bits a C library's `fmod` gives CPython on the cell: glibc's default NaN, or the dividend's sign."""
    return {ENGINE_NAN, _DIVIDEND_SIGN[math.copysign(1.0, operands[0]) < 0]}


C_LIBRARY_NANS = {ENGINE_NAN, _DIVIDEND_SIGN[False]}  # every NaN a C library's fmod creates from +-inf


def documented_fresh(op: str, want_bits: str | None, got_bits: str | None) -> bool:
    """A FRESH NaN of float `%` / `//` (no NaN operand: an infinite dividend is the only way these operations create
    one) where the lane returned the engine's documented NaN and CPython a C library form (hex bits, as the sweep
    judge records them). On Linux the two are equal and the cell passes without this rule."""
    if op not in ("%", "//") or want_bits is None or got_bits is None:
        return False
    return int(got_bits, 16) == ENGINE_NAN and int(want_bits, 16) in C_LIBRARY_NANS
