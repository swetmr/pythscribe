"""How often an engine kernel's correctly rounded result differs from the host's CPython, per function.

Seeded random arguments over each function's natural domain (uniform and log-uniform magnitudes mixed) go through
the SHIPPED engine path (`engine=wasm(fallback="raise")`: `Series.map` for one operand, a `DataFrame.apply(axis=1)`
row kernel for two) and through CPython (the same function, per row). Every row is compared bit for bit, and EVERY
row of both sides is compared with MPFR (gmpy2, emulated binary64: the correctly rounded double), so the result
says, over all rows, how often each side is not correctly rounded, and on the differing rows which side is.

`host()` and `measure(n)` are the whole measurement. The committed run for one host is
`golden/engine_libm_rates_linux_x86_64_glibc_2_39.json` (`{"host": host(), "rows_per_function": n, "functions":
measure(n)}` with n = 100,000); the documentation's table is that file's numbers (`test_engine_libm_rates.py` binds
the two and re-measures a sample).
"""
import math
import platform
import random
import struct

import gmpy2
import pandas as pd

from pythscribe import wasm
from m3_common import engine_apply_rows, engine_map  # noqa: E402 -- protocol-neutral entries

STRICT = wasm(fallback="raise")
# binary64: 53 bits, the exponent range of a double, gradual underflow
CTX = gmpy2.context(precision=53, emin=-1073, emax=1024, subnormalize=True)


def k_exp(x: float) -> float:
    return math.exp(x)


def k_log(x: float) -> float:
    return math.log(x)


def k_log2(x: float) -> float:
    return math.log2(x)


def k_log10(x: float) -> float:
    return math.log10(x)


def k_sin(x: float) -> float:
    return math.sin(x)


def k_cos(x: float) -> float:
    return math.cos(x)


def k_tan(x: float) -> float:
    return math.tan(x)


def k_asin(x: float) -> float:
    return math.asin(x)


def k_acos(x: float) -> float:
    return math.acos(x)


def k_atan(x: float) -> float:
    return math.atan(x)


def k_atan2(row) -> float:
    return math.atan2(row["a"], row["b"])


def k_mpow(row) -> float:
    return math.pow(row["a"], row["b"])


def k_pow(row) -> float:
    # the fields converted first: under a float64 row pandas hands NumPy scalars, whose `**` is NumPy's power
    # (the engine refuses `**` over a row field), while the measured function is CPython's float `**`
    return float(row["a"]) ** float(row["b"])


def k_square(x: float) -> float:
    return x ** 2


def k_half(x: float) -> float:
    return x ** 0.5


def sgn(r):
    return -1.0 if r.random() < 0.5 else 1.0


def logu(r, lo, hi):
    return math.exp(r.uniform(lo, hi))


DOMAINS = {  # name -> (kernel, MPFR function, argument generator)
    "math.exp": (k_exp, lambda x: gmpy2.exp(x), lambda r: (r.uniform(-745.0, 709.7),) if r.random() < 0.7 else (r.uniform(-2.0, 2.0),)),
    "math.log": (k_log, lambda x: gmpy2.log(x), lambda r: (logu(r, -700, 700),) if r.random() < 0.7 else (r.uniform(0.5, 2.0),)),
    "math.log2": (k_log2, lambda x: gmpy2.log2(x), lambda r: (logu(r, -700, 700),) if r.random() < 0.7 else (r.uniform(0.5, 2.0),)),
    "math.log10": (k_log10, lambda x: gmpy2.log10(x), lambda r: (logu(r, -700, 700),) if r.random() < 0.7 else (r.uniform(0.5, 2.0),)),
    "math.sin": (k_sin, lambda x: gmpy2.sin(x), lambda r: (r.uniform(-1000.0, 1000.0),) if r.random() < 0.7 else (sgn(r) * logu(r, -12, 23),)),
    "math.cos": (k_cos, lambda x: gmpy2.cos(x), lambda r: (r.uniform(-1000.0, 1000.0),) if r.random() < 0.7 else (sgn(r) * logu(r, -12, 23),)),
    "math.tan": (k_tan, lambda x: gmpy2.tan(x), lambda r: (r.uniform(-1000.0, 1000.0),) if r.random() < 0.7 else (sgn(r) * logu(r, -12, 23),)),
    "math.asin": (k_asin, lambda x: gmpy2.asin(x), lambda r: (r.uniform(-1.0, 1.0),)),
    "math.acos": (k_acos, lambda x: gmpy2.acos(x), lambda r: (r.uniform(-1.0, 1.0),)),
    "math.atan": (k_atan, lambda x: gmpy2.atan(x), lambda r: (sgn(r) * logu(r, -30, 30),)),
    "math.atan2": (k_atan2, lambda y, x: gmpy2.atan2(y, x), lambda r: (sgn(r) * logu(r, -30, 30), sgn(r) * logu(r, -30, 30))),
    "math.pow": (k_mpow, lambda x, y: x ** y, lambda r: (r.uniform(0.001, 50.0), r.uniform(-8.0, 8.0))),
    "x ** y": (k_pow, lambda x, y: x ** y, lambda r: (r.uniform(0.001, 50.0), r.uniform(-8.0, 8.0))),
    "x ** 2": (k_square, lambda x: x ** gmpy2.mpfr(2), lambda r: (r.uniform(-1000.0, 1000.0),) if r.random() < 0.7 else (sgn(r) * logu(r, -100, 100),)),
    "x ** 0.5": (k_half, lambda x: x ** gmpy2.mpfr(0.5), lambda r: (r.uniform(0.0, 1000.0),) if r.random() < 0.7 else (logu(r, -100, 100),)),
}


def bits(v: float) -> int:
    return struct.unpack("<q", struct.pack("<d", v))[0]


def ulps(a: float, b: float) -> int:
    o = lambda i: i if i >= 0 else -(i & 0x7FFFFFFFFFFFFFFF)  # noqa: E731
    return abs(o(bits(a)) - o(bits(b)))


def host() -> dict:
    return {"python": platform.python_version(), "libc": " ".join(platform.libc_ver()),
            "machine": platform.machine(), "mpfr": gmpy2.mpfr_version(), "gmpy2": gmpy2.version()}


def measure(n: int, seed: int = 617, only=None) -> dict:
    """The per-function comparison over `n` seeded random argument tuples."""
    assert n > 0, "an empty sample measures nothing"
    out = {}
    for name, (k, mp, gen) in DOMAINS.items():
        if only is not None and name not in only:
            continue
        r = random.Random(seed)
        args = [gen(r) for _ in range(n)]
        if len(args[0]) == 1:
            xs = [a[0] for a in args]
            eng = engine_map(pd.Series(xs), k, engine=STRICT).tolist()
            cpy = [k(x) for x in xs]
        else:
            df = pd.DataFrame({"a": [a[0] for a in args], "b": [a[1] for a in args]})
            eng = engine_apply_rows(df, k, engine=STRICT).tolist()
            cpy = [k({"a": a, "b": b}) for a, b in args]
        assert len(eng) == len(cpy) == n and n > 0
        differ = eng_not_cr = cpy_not_cr = eng_cr_on_differ = max_ulp = 0
        witnesses = []
        with gmpy2.context(CTX):
            for a, e, c in zip(args, eng, cpy):
                ref = float(mp(*[gmpy2.mpfr(v) for v in a]))
                eng_not_cr += bits(e) != bits(ref)
                cpy_not_cr += bits(c) != bits(ref)
                if bits(e) != bits(c):
                    differ += 1
                    eng_cr_on_differ += bits(e) == bits(ref)
                    max_ulp = max(max_ulp, ulps(e, c))
                    if len(witnesses) < 3:
                        witnesses.append({"args": [repr(v) for v in a], "engine": repr(e), "cpython": repr(c),
                                          "mpfr": repr(ref)})
        out[name] = {"rows": n, "differ": differ, "rate_percent": 100.0 * differ / n, "max_ulp": max_ulp,
                     "engine_correctly_rounded_on_differing_rows": eng_cr_on_differ,
                     "engine_not_correctly_rounded_all_rows": eng_not_cr,
                     "cpython_not_correctly_rounded_all_rows": cpy_not_cr, "witnesses": witnesses}
    return out
