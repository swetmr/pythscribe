"""#534 C2: `cr_ref_mpfr`, the SECOND, independent correctly rounded reference (gmpy2 / MPFR).

MPFR is correctly rounded including exact, midpoint and subnormal results when it rounds in the IEEE
context: `gmpy2.ieee(64)` / `gmpy2.ieee(32)` (precision 53/24, the format's emin/emax,
`subnormalize=True`; MPFR documents that a plain precision-53 rounding double-rounds in the subnormal
range, and the IEEE contexts apply `mpfr_subnormalize` with the first rounding's ternary value).
It is PRIMARY for `pow` / `powf` (requirements: where the exact and midpoint rows live), and the two
oracles must agree on every committed row (V-C0.1).

`gmpy2` is a corpus-test requirement (pinned in pyproject's `test` extra). It was NOT installed on the
dev machine at C2; since 2026-10-20 it is (gmpy2 2.3.2, MPFR 4.2.2: V-C0.1 0 disagreements). `available()` reports a
missing install, and the V-C0.1 tests then fail under
PYTHSCRIBE_REQUIRE_ORACLE (a missing oracle is RED, never a pass).
"""
from __future__ import annotations

try:
    import gmpy2  # type: ignore
except ImportError:  # pragma: no cover - environment-dependent
    gmpy2 = None

import cr_ref

SUBNORMALIZE = True  # NC-C19 (a) flips this to False (a plain precision context, then conversion)


def available() -> bool:
    return gmpy2 is not None


def _ctx(w: int):
    if SUBNORMALIZE:
        return gmpy2.ieee(w)
    c = gmpy2.context()
    c.precision = 53 if w == 64 else 24
    return c


def _mpfr(b: int, w: int):
    return gmpy2.mpfr(cr_ref.bits_to_float(b, w)) if w == 64 else gmpy2.mpfr(float(cr_ref.bits_to_float(b, w)))


def _bits(v, w: int) -> int:
    x = float(v)
    return cr_ref.float_to_bits(x, w)


_F = {"exp": "exp", "log": "log", "log2": "log2", "log10": "log10", "sin": "sin", "cos": "cos", "tan": "tan",
      "asin": "asin", "acos": "acos", "atan": "atan"}


def cr(f: str, args, w: int | None = None) -> int:
    if gmpy2 is None:
        raise RuntimeError("gmpy2 (MPFR) is not installed: the second oracle is unavailable")
    w = 32 if f == "powf" else (w or 64)
    with _ctx(w):  # a context is its own manager (gmpy2 2.3 deprecates local_context)
        if f in ("pow", "powf"):
            r = gmpy2.mpfr(_mpfr(args[0], w)) ** _mpfr(args[1], w)
        elif f == "atan2":
            r = gmpy2.atan2(_mpfr(args[0], w), _mpfr(args[1], w))
        else:
            r = getattr(gmpy2, _F[f])(_mpfr(args[0], w))
        return cr_ref.canonical(_bits(r, w), w)
