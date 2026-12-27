"""#534 C2: `cr_ref`, the correctly rounded reference (mpmath with a Ziv loop), plan C2 / requirements H10.

* One rounding, from an EXACT binary value (an mpmath mpf is `man * 2^exp`, exact), half-even, INTO the
  IEEE format WITH its exponent limits: the quantum is `2^max(e-52, -1074)` (binary32:
  `2^max(e-23, -149)`), so subnormal results are rounded ONCE (gradual underflow), and a magnitude that
  rounds past the format's largest finite value is `±inf`. Never through `float(mpf)` or `math.ldexp`
  (UCRT's `ldexp(7, -1075)` returns `3·2^-1074`, not the half-even `4·2^-1074`).
* Ziv: evaluate at precision p and p+64; when the two IEEE roundings agree the row is decided, else p
  grows; past the cap the row is UNDECIDED (`Undecided` is raised: an undecided row is RED, never a
  guess). V-C0.2's arm (a) forces the cap below the first precision.
* The C99/C23 Annex F special values (non-finite or zero arguments, domain errors) are a table, not an
  mpmath evaluation (mpmath has no signed zero: it gives `atan2(-0, x<0) = +pi`).
* `atan2(y, x > 0)` with a tiny exact quotient t = y/x (|t| < 2^-500) is decided by the exact bounds
  t - t^3/3 < atan(t) < t - t^3/3 + t^5/5 (t > 0): t can be an exact subnormal midpoint that no Ziv precision separates from
  atan(t) (found by the C3 lanes: 22 committed atan2 rows were wrong before this rule).
* `pow`'s EXACT and MIDPOINT results (requirements: Ziv is not a proof there) are decided by exact
  rational arithmetic: for a dyadic `y = n / 2^m` (m <= 6, |n| <= 4096), `x^y` is exact iff `x^|n|` is
  a perfect `2^m`-th power, and then that exact value is rounded once (`3.0 ** 34.0`, `(k^4) ** 1.25`).

Results are raw bit patterns (`int`), so a signed zero or a canonical NaN is never normalised.
"""
from __future__ import annotations

import math
import struct
from fractions import Fraction

from mpmath import libmp as L

NAN64, INF64, NAN32, INF32 = 0x7FF8000000000000, 0x7FF0000000000000, 0x7FC00000, 0x7F800000
FMT = {64: (52, -1074, 2047, 0x7FF0000000000000, 1 << 63), 32: (23, -149, 255, 0x7F800000, 1 << 31)}
DEFAULT_PRECS = (128, 192, 320, 576, 1088, 2112)
# The negative-control knobs (validation V-C0.2 / V-C0.3 / NC-C19 (b)); the product values are the defaults.
PRECS = DEFAULT_PRECS          # V-C0.2: the Ziv precision schedule (the cap is its last entry + 64)
GRADUAL_UNDERFLOW = True       # NC-C19 (b): False rounds to 53 (24) bits FIRST, then into the subnormal grid
TIE_AWAY = False               # V-C0.3: True breaks an exact tie away from zero (the planted tie error)


class Undecided(Exception):
    pass


# ----------------------------------------------------------------------------- bits <-> exact values
def bits_to_float(b: int, w: int = 64) -> float:
    return struct.unpack("<d", struct.pack("<Q", b))[0] if w == 64 else struct.unpack("<f", struct.pack("<I", b))[0]


def float_to_bits(x: float, w: int = 64) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0] if w == 64 else struct.unpack("<I", struct.pack("<f", x))[0]


def decompose(b: int, w: int = 64) -> tuple[int, int, int]:
    """(sign, integer significand, exponent) of a FINITE value: value = (-1)^sign * m * 2^e."""
    mb, emin, emax_field, _, sbit = FMT[w]
    sign = 1 if b & sbit else 0
    ef = (b >> mb) & emax_field
    frac = b & ((1 << mb) - 1)
    if ef == 0:
        return sign, frac, emin
    return sign, frac | (1 << mb), ef - (emax_field >> 1) - mb


def to_mpf(b: int, w: int = 64):
    s, m, e = decompose(b, w)
    return L.from_man_exp(-m if s else m, e)


def round_exact(sign: int, man: int, exp: int, w: int = 64) -> int:
    """Round (-1)^sign * man * 2^exp (man >= 0, exact) to the IEEE format, half-even, ONCE."""
    mb, emin, emax_field, inf, sbit = FMT[w]
    sb = sbit if sign else 0
    if man == 0:
        return sb
    e = exp + man.bit_length() - 1          # value in [2^e, 2^(e+1))
    if not GRADUAL_UNDERFLOW and e < emin + mb:
        # the NC-C19 (b) mutant: an unbounded-exponent rounding to the format's precision, then a second
        # rounding into the subnormal grid (the double rounding the IEEE contexts avoid)
        q1 = e - mb
        if exp < q1:
            s1 = q1 - exp
            M1, rem = man >> s1, man & ((1 << s1) - 1)
            if rem > (1 << (s1 - 1)) or (rem == (1 << (s1 - 1)) and (M1 & 1)):
                M1 += 1
            man, exp = M1, q1
    if e <= emin - 2:                        # below half the least subnormal: rounds to ±0
        return sb
    if e > (emax_field >> 1) + 1:            # beyond every finite value: ±inf
        return sb | inf
    q = max(e - mb, emin)                    # the quantum (gradual underflow below the normal range)
    if exp >= q:
        M = man << (exp - q)
    else:
        s = q - exp
        M, rem = man >> s, man & ((1 << s) - 1)
        half = 1 << (s - 1)
        if rem > half or (rem == half and ((M & 1) or TIE_AWAY)):
            M += 1
    if M >> (mb + 1):                        # rounding carried into a new binade
        M >>= 1
        q += 1
    if M >> mb:                              # normal
        ef = q + mb + (emax_field >> 1)
        if ef >= emax_field:
            return sb | inf
        return sb | (ef << mb) | (M & ((1 << mb) - 1))
    return sb | M                            # subnormal (q == emin)


def round_mpf(v, w: int = 64) -> int:
    sign, man, exp, _bc = v
    if man == 0 and exp == 0 and sign == 0 and v == L.fzero:
        return 0
    if v in (L.finf, L.fninf, L.fnan):
        raise ValueError("non-finite mpf from an evaluation: a specials-table gap")
    return round_exact(sign, man, exp, w)


def round_fraction(fr: Fraction, w: int = 64) -> int:
    """Round an exact rational once (used by the exact pow path and the V-C0.4 witnesses)."""
    sign = 1 if fr < 0 else 0
    fr = abs(fr)
    if fr == 0:
        return 0
    n, d = fr.numerator, fr.denominator
    # scale to an integer with >= 2 guard bits beyond the format's precision, keeping a sticky bit
    k = max(0, (d.bit_length() - n.bit_length()) + FMT[w][0] + 4 + 1100)
    q, r = divmod(n << k, d)
    man = (q << 1) | (1 if r else 0)        # sticky bit: exactness preserved for the half-even test
    return round_exact(sign, man, -k - 1, w)


def is_nan(b: int, w: int = 64) -> bool:
    mb, _, emax_field, _, _ = FMT[w]
    return ((b >> mb) & emax_field) == emax_field and (b & ((1 << mb) - 1)) != 0


def is_inf(b: int, w: int = 64) -> bool:
    return (b & ~FMT[w][4]) == FMT[w][3]


# ----------------------------------------------------------------------------- the evaluations
def _pi_bits(frac: Fraction | None, sign: int, w: int) -> int:
    """±(pi * frac), correctly rounded (Ziv over mpmath's pi)."""
    def ev(p):
        v = L.mpf_mul(L.mpf_pi(p + 16), L.from_rational(frac.numerator, frac.denominator, p + 16), p, "n")
        return L.mpf_neg(v) if sign else v
    return ziv(ev, w)


def ziv(ev, w: int = 64, precs=None) -> int:
    prev = None
    for p in (PRECS if precs is None else precs):
        r = round_mpf(ev(p), w)
        if prev is not None and r == prev:
            return r
        prev = r
        r2 = round_mpf(ev(p + 64), w)
        if r2 == r:
            return r
        prev = r2
    raise Undecided("the Ziv loop did not converge within the precision cap")


ONE_ARG = {
    "exp": lambda x, p: L.mpf_exp(x, p, "n"),
    "log": lambda x, p: L.mpf_log(x, p, "n"),
    "log2": lambda x, p: L.mpf_div(L.mpf_log(x, p + 20, "n"), L.mpf_ln2(p + 20), p, "n"),
    "log10": lambda x, p: L.mpf_div(L.mpf_log(x, p + 20, "n"), L.mpf_ln10(p + 20), p, "n"),
    "sin": lambda x, p: L.mpf_sin(x, p, "n"),
    "cos": lambda x, p: L.mpf_cos(x, p, "n"),
    "tan": lambda x, p: L.mpf_tan(x, p, "n"),
    "asin": lambda x, p: L.mpf_asin(x, p, "n"),
    "acos": lambda x, p: L.mpf_acos(x, p, "n"),
    "atan": lambda x, p: L.mpf_atan(x, p, "n"),
}


def _special_one(f: str, b: int, w: int) -> int | None:
    sbit = FMT[w][4]
    nan, inf = (NAN64, INF64) if w == 64 else (NAN32, INF32)
    neg = bool(b & sbit)
    zero = (b & ~sbit) == 0
    if is_nan(b, w):
        return nan
    if is_inf(b, w):
        return {"exp": 0 if neg else inf, "log": nan if neg else inf, "log2": nan if neg else inf,
                "log10": nan if neg else inf, "sin": nan, "cos": nan, "tan": nan, "asin": nan, "acos": nan,
                "atan": _pi_bits(Fraction(1, 2), 1 if neg else 0, w)}[f]
    if zero:
        one = float_to_bits(1.0, w)
        return {"exp": one, "log": sbit | inf, "log2": sbit | inf, "log10": sbit | inf, "sin": b, "cos": one,
                "tan": b, "asin": b, "acos": _pi_bits(Fraction(1, 2), 0, w), "atan": b}[f]
    if neg and f in ("log", "log2", "log10"):
        return nan
    x = bits_to_float(b, w)
    if f in ("asin", "acos") and abs(x) > 1.0:
        return nan
    if f in ("log", "log2", "log10") and x == 1.0:
        return 0
    if f == "acos" and x == 1.0:
        return 0
    return None


def _is_int(fr: Fraction) -> bool:
    return fr.denominator == 1


def _odd_int(fr: Fraction) -> bool:
    return fr.denominator == 1 and fr.numerator % 2 != 0


def _exact_float(b: int, w: int) -> Fraction:
    s, m, e = decompose(b, w)
    v = Fraction(m) * (Fraction(2) ** e)
    return -v if s else v


def _iroot(n: int, k: int) -> int | None:
    """The exact integer k-th root of n >= 0, or None."""
    if n < 2:
        return n
    r = 1 << ((n.bit_length() + k - 1) // k)
    while True:
        s = ((k - 1) * r + n // r ** (k - 1)) // k
        if s >= r:
            break
        r = s
    return r if r ** k == n else None


def _pow_exact(ax: Fraction, y: Fraction, w: int) -> int | None:
    """|x|^y exactly, when y = n/2^m (m <= 6, |n| <= 4096) and the result is a dyadic rational."""
    n, d = y.numerator, y.denominator
    if d & (d - 1) or d > 64 or abs(n) > 4096:
        return None
    m = d.bit_length() - 1
    num, den = ax.numerator, ax.denominator          # den is a power of two
    k = 1 << m
    # x = num / den with den = 2^t; x^(1/k) dyadic iff num is a perfect k-th power and k | t
    t = den.bit_length() - 1
    rn = _iroot(num, k)
    if rn is None or t % k:
        return None
    root = Fraction(rn, 1 << (t // k))
    v = root ** abs(n)
    if n < 0:
        v = 1 / v
    if v.numerator.bit_length() > 4000 or v.denominator.bit_length() > 4000:
        return None
    return round_fraction(v, w)


def cr_pow(bx: int, by: int, w: int = 64) -> int:
    sbit = FMT[w][4]
    nan, inf = (NAN64, INF64) if w == 64 else (NAN32, INF32)
    one = float_to_bits(1.0, w)
    xnan, ynan = is_nan(bx, w), is_nan(by, w)
    # NaN inputs are decided by CLASS, never by quietness or payload (r1 B2, reversing r0's F-SNAN): C23
    # F.10.4.5 makes pow(x, ±0) and pow(+1, y) 1 even for a NaN, and CPython's `math_pow` / `float_pow`
    # decide these specials BEFORE libm, so `math.pow(sNaN, 0.0) == 1.0` on every platform. A signalling
    # NaN IS a Python-level value (`struct.unpack`, `ctypes`, `array`, NumPy, any binary file make one).
    # The reference models the SHIPPED entries: the call-site wrapper and the raw entry canonicalize every
    # input, so a signalling NaN reaches the core as the quiet NaN. The bare vendored core `cr_pow` returns
    # a NaN for pow(sNaN, ±0) / pow(1, sNaN) (pow.wc's 6 sNaN rows); it is never called directly
    # (verify_final (b) re-derives every wrapper and raw entry, input canonicalization included).
    if (by & ~sbit) == 0:
        return one                                    # pow(x, ±0) = 1, even for a NaN x
    if bx == one:
        return one                                    # pow(+1, y) = 1, even for a NaN y
    if xnan or ynan:
        return nan
    xneg, xzero, xinf = bool(bx & sbit), (bx & ~sbit) == 0, is_inf(bx, w)
    yneg, yinf = bool(by & sbit), is_inf(by, w)
    yfr = None if yinf else _exact_float(by, w)
    y_odd = yfr is not None and _odd_int(yfr)
    if xzero:
        if yneg:
            return (bx & sbit) | inf if y_odd else inf
        return bx if y_odd else 0
    if yinf:
        ax = abs(_exact_float(bx, w)) if not xinf else None
        if ax == 1:
            return one                                # pow(-1, ±inf) = 1
        big = xinf or ax > 1
        return (inf if big else 0) if not yneg else (0 if big else inf)
    if xinf:
        if xneg:
            if yneg:
                return sbit if y_odd else 0
            return sbit | inf if y_odd else inf
        return 0 if yneg else inf
    xfr = _exact_float(bx, w)
    if xneg and not _is_int(yfr):
        return nan
    neg = xneg and y_odd
    ex = _pow_exact(abs(xfr), yfr, w)
    if ex is not None:
        return ex | (sbit if neg else 0)
    ax = to_mpf(bx & ~sbit, w)
    yv = to_mpf(by, w)

    def ev(p):
        return L.mpf_exp(L.mpf_mul(yv, L.mpf_log(ax, p + 40, "n"), p + 40, "n"), p, "n")

    r = ziv(ev, w)
    return r | (sbit if neg else 0)


def cr_atan2(by: int, bx: int, w: int = 64) -> int:
    sbit = FMT[w][4]
    nan = NAN64 if w == 64 else NAN32
    if is_nan(by, w) or is_nan(bx, w):
        return nan
    ys, xs = 1 if by & sbit else 0, 1 if bx & sbit else 0
    yzero, xzero = (by & ~sbit) == 0, (bx & ~sbit) == 0
    yinf, xinf = is_inf(by, w), is_inf(bx, w)
    if yzero:
        if xs == 0:
            return by                                  # atan2(±0, +0 or x > 0) = ±0
        return _pi_bits(Fraction(1), ys, w)            # atan2(±0, -0 or x < 0) = ±pi
    if yinf and xinf:
        return _pi_bits(Fraction(3, 4) if xs else Fraction(1, 4), ys, w)
    if xinf:
        return _pi_bits(Fraction(1), ys, w) if xs else (by & sbit)
    if yinf or xzero:
        return _pi_bits(Fraction(1, 2), ys, w)
    if xs == 0:
        # x > 0: atan2(y, x) = atan(t) with t = y / x an EXACT rational. When |t| is tiny the result lies
        # within |t|^3/3 of t, far below any Ziv precision, and t itself can be an exact subnormal MIDPOINT
        # (both precisions then "agree" on the tie and round it the wrong way). Decide it rigorously
        # instead: for 0 < |t| < 1 the alternating series brackets atan(t) STRICTLY between its partial sums
        # t - t^3/3 and t - t^3/3 + t^5/5 (t itself is excluded: it may be the midpoint).
        t = _exact_float(by, w) / _exact_float(bx, w)
        if abs(t) < Fraction(1, 2 ** 500):
            lo, hi = t - t ** 3 / 3, t - t ** 3 / 3 + t ** 5 / 5
            a, b = round_fraction(lo, w), round_fraction(hi, w)
            if a == b:
                return a
            raise Undecided("atan2: the exact bounds of a tiny quotient round apart")
    yv, xv = to_mpf(by, w), to_mpf(bx, w)
    return ziv(lambda p: L.mpf_atan2(yv, xv, p, "n"), w)


def cr(f: str, args: tuple[int, ...] | list[int], w: int | None = None) -> int:
    """The CR result bits of routine `f` on raw input bits `args` (binary64; `powf` binary32)."""
    if f == "powf":
        return cr_pow(args[0], args[1], 32)
    w = w or 64
    if f == "pow":
        return cr_pow(args[0], args[1], w)
    if f == "atan2":
        return cr_atan2(args[0], args[1], w)
    sp = _special_one(f, args[0], w)
    if sp is not None:
        return sp
    x = to_mpf(args[0], w)
    return ziv(lambda p: ONE_ARG[f](x, p), w)


def canonical(b: int, w: int = 64) -> int:
    """The ONE canonical NaN (R1/R4): every NaN result compares as 0x7ff8000000000000 / 0x7fc00000."""
    return (NAN64 if w == 64 else NAN32) if is_nan(b, w) else b


if __name__ == "__main__":
    import sys

    f = sys.argv[1]
    args = [int(a, 16) for a in sys.argv[2:]]
    print("%x" % cr(f, args))
    _ = math
