"""Composed complex expressions: the value one operation makes, consumed by another (stdlib only).

`complex_ops_rows.py` judges each complex operation on operands the user writes. This module judges the boundary
BETWEEN operations: a case is `consumer(producer(a, b), c)` (or `consumer(c, producer(a, b))`), so the value the
consumer reads is whatever the producer made -- an overflowed, underflowed or exceptional part included. Every
operation of the complex number protocol and of `cmath` is a producer and a consumer:

  producers  z + w, z - w, z * w, z / w, z ** w (complex, complex); z OP x and x OP z with a float x (the mixed-mode
             kernels); -z, z.conjugate(), abs(z), cmath.phase(z), every one-argument cmath function returning a
             complex, cmath.log(z, w)
  consumers  v OP c and c OP v for + - * / **, -v, abs(v), bool(v), every one-argument cmath function (and phase,
             polar, isnan, isinf, isfinite), cmath.log(v, c), cmath.log(c, v)

Five families of cases. The SEEDED family (the first `len(cases())` cases): operands are drawn from PARTS[:N_SEED],
the edge catalogue (signed zeros, units, the range edges where a quotient's
`x*x + y*y` or a product leaves the normal doubles, the extremes, infinities, NaNs of both signs). Each
(producer, consumer, side) cell draws ROWS cases from a generator seeded by the cell's name (`random.Random(str)` is
the same on every platform), half of each producer's operands from the range edges.
The UNIT-CIRCLE family: the producers `cmath.exp(k j)` and `cmath.rect(1.0, k)` for the angles k = 1 .. 100 (values
of magnitude one, where `hypot` decides a logarithm's sign and a power's phase), into every consumer, the binary
consumers with each operand of UNIT_OTHER (infinite and NaN exponents and bases among them). The UNIT-LITERAL family:
the same points written as operands -- the release host's own (cos k, sin k) bits (`complex_compose.unit.json`), passed
through the exact producer `z * 1.0` -- so the consumer reads the same value on every build, whatever its library's
cos / sin answer. The BOUNDARY family:
every one-argument producer on the full grid GRID x GRID of operand parts (signed zeros, +-1, +-0.5, +-2, the
extremes: the operands whose values land on the consumers' branch cuts, exact zeros and range transitions), into
every consumer. The ORDINARY family: every two-operand producer on operands drawn from GRID, GRID_ROWS seeded rows per
cell.

A case is a tuple of small ints: (cell index, a.re, a.im, b.re, b.im, c.re, c.im), each part an index into PARTS
(an unused operand is 0; `cmath.rect(r, phi)` reads a.re and b.re). The same list is read by the Node driver of the
runtime copies.

A library, not an entry point. From this directory, with CPython 3.14.7 on any platform:

  python -c "import complex_compose as m; m.record('<out.json.gz>')"     this build's observation of every case
"""
import cmath
import gzip
import json as _json
import json
import math
import operator
import os
import platform
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import complex_ops_rows as R  # noqa: E402  (the observation spelling: R.show)

ROWS = 800


def _f(h):
    return struct.unpack(">d", bytes.fromhex(h))[0]


def _h(x):
    return struct.pack(">d", x).hex()


# the edge catalogue (index 0 is +0.0, the filler of an unused operand); NaNs by bits so their signs are exact
PARTS = (
    "0000000000000000", "8000000000000000", _h(1.0), _h(-1.0), _h(0.5), _h(-2.0), _h(3.0), _h(0.1), _h(-7.5), _h(1e10),
    _h(1e-100),
    # the range edges: a quotient's denominator x*x + y*y underflows below 2**-537 and leaves the normal doubles below
    # 2**-511; it overflows above 2**511; a product of two parts leaves them outside [2**-511, 2**511]
    _h(1e-200), _h(-1e-200), _h(1e-160), _h(-1e-160), _h(2.0 ** -500), _h(math.nextafter(2.0 ** -500, 0)),
    _h(2.0 ** -537), _h(2.0 ** 500), _h(math.nextafter(2.0 ** 500, math.inf)), _h(-(2.0 ** 500)), _h(1e200), _h(-1e200),
    _h(1e300), _h(1e308), _h(-1e308), _h(5e-324), _h(1e-310), _h(2.2250738585072014e-308),
    # the exceptional parts
    _h(math.inf), _h(-math.inf), "7ff8000000000000", "fff8000000000000",
    # (the seeded family draws from the parts above only: N_SEED)
    _h(2.0), _h(-0.5), _h(-3.0), _h(-0.1), _h(7.5), _h(-1e10), _h(1.5),
) + tuple(_h(float(k)) for k in range(1, 101))  # the unit-circle family's angles
N_SEED = 33
ANGLES = tuple(range(N_SEED + 7, N_SEED + 107))
# the release host's (cos k, sin k), k = 1 .. 100, as exact bits (computed there: `cmath.exp(complex(0, k))`)
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "complex_compose.unit.json"), encoding="utf-8") as _fh:
    UNIT_POINTS = tuple((c, s) for c, s in _json.load(_fh)["points"])
UNIT_AT = len(PARTS)
PARTS = PARTS + tuple(p for cs in UNIT_POINTS for p in cs)
# the boundary / ordinary families' operand parts: signed zeros, units, halves, small integers, the extremes
GRID = (0, 1, 2, 3, 4, 34, 33, 5, 6, 35, 7, 36, 37, 8, 39, 9, 38, 11, 12, 21, 22, 26, 28, 24, 25)
GRID_ROWS = 1500
# the other operand of a binary consumer in the unit-circle family (re, im): 1-infj, 1+infj, -1+infj, inf+1j, infj,
# -infj, 2+1e308j, 0.5+nanj, 1e-100+infj, 1+1j, -inf, 3-7.5j, 0.5, -2+0j
UNIT_OTHER = ((2, 30), (2, 29), (3, 29), (29, 2), (0, 29), (0, 30), (33, 24), (4, 31), (10, 29), (2, 2), (30, 0),
              (6, 8), (4, 0), (5, 0))
# ... and in the boundary family: 0.5, -1+2j, nan+1j, 1-infj
GRID_OTHER = ((4, 0), (3, 33), (31, 2), (2, 30))
EDGE = tuple(range(11, 29))  # the range edges above (the finite parts a finite path can leave its range on)
EXC = (29, 30, 31, 32)  # inf, -inf, nan, -nan
VAL = tuple(_f(p) for p in PARTS)
assert [VAL[i] for i in (33, 34, 35, 36, 37, 38, 39)] == [2.0, -0.5, -3.0, -0.1, 7.5, -1e10, 1.5] and VAL[ANGLES[9]] == 10.0

C1 = ("sqrt", "exp", "log", "log10", "sin", "cos", "tan", "sinh", "cosh", "tanh", "asin", "acos", "atan", "asinh",
      "acosh", "atanh")
# producer: (name, kind of its operands: "cc" two complexes, "cf" a complex and a float, "fc" a float and a complex,
# "c" one complex)
PRODUCERS = (
    [(n, "cc") for n in ("add", "sub", "mul", "div", "pow", "logb")]
    + [(n + "_" + k, k) for n in ("add", "sub", "mul", "div", "pow") for k in ("cf", "fc")]
    + [(n, "c") for n in ("neg", "conj", "abs", "phase")]
    + [("cmath." + n, "c") for n in C1]
    + [("rect", "ff")]  # cmath.rect(a.re, b.re): two floats (appended last: the earlier cells keep their indices)
)
# consumer: (name, side) -- "L": v OP c; "R": c OP v; "U": a function of v alone
CONSUMERS = (
    [(n, s) for n in ("add", "sub", "mul", "div", "pow", "logb") for s in ("L", "R")]
    + [(n, "U") for n in ("neg", "abs", "bool", "phase", "polar", "isnan", "isinf", "isfinite")]
    + [("cmath." + n, "U") for n in C1]
)
CELLS = tuple((p, k, c, s) for p, k in PRODUCERS for c, s in CONSUMERS)

_BIN = {"add": operator.add, "sub": operator.sub, "mul": operator.mul, "div": operator.truediv, "pow": operator.pow,
        "logb": cmath.log}
_UN = {"neg": operator.neg, "conj": lambda z: z.conjugate(), "abs": abs, "bool": bool, "phase": cmath.phase,
       "polar": cmath.polar, "isnan": cmath.isnan, "isinf": cmath.isinf, "isfinite": cmath.isfinite}
for _n in C1:
    _UN["cmath." + _n] = getattr(cmath, _n)


def _draw(rng, edge):
    """One part index: from the range edges with probability `edge`, else from the whole catalogue."""
    return rng.choice(EDGE) if rng.random() < edge else rng.randrange(N_SEED)


def cases():
    """The seeded family, in order: (cell, a.re, a.im, b.re, b.im, c.re, c.im)."""
    out = []
    for i, (p, k, c, s) in enumerate(CELLS):
        if k == "ff":
            continue
        rng = random.Random(f"complex_compose|{p}|{c}|{s}")
        for _ in range(ROWS):
            a = (_draw(rng, 0.5), _draw(rng, 0.5))
            b = (_draw(rng, 0.5), _draw(rng, 0.5)) if k != "c" else (0, 0)
            if k == "cf":
                b = (b[0], 0)
            if k == "fc":
                a = (a[0], 0)
            # the consumer's other operand: an exceptional part half of the time (the operand the review's witness
            # pairs with an overflowed quotient), else any part
            cc = (rng.choice(EXC) if rng.random() < 0.5 else rng.randrange(N_SEED), rng.randrange(N_SEED)) \
                if s != "U" else (0, 0)
            out.append((i, a[0], a[1], b[0], b[1], cc[0], cc[1]))
    return out


# the review's witness and its family, always present (cell of (div_fc, mul, R): complex(1, nan) * (1 / w))
def witnesses():
    i = CELLS.index(("div_fc", "fc", "mul", "R"))
    one, nan, tiny, ntiny = 2, 31, 11, 12
    return [(i, one, 0, tiny, tiny, one, nan), (i, one, 0, tiny, ntiny, one, nan), (i, one, 0, ntiny, tiny, nan, one),
            (i, one, 0, 13, 13, one, nan), (i, one, 0, 16, 17, 31, 32)]


def unit_cases():
    """The unit-circle family: exp(k j) and rect(1.0, k), k = 1 .. 100, into every consumer."""
    out = []
    for i, (p, k, c, s) in enumerate(CELLS):
        if (p, k) not in (("cmath.exp", "c"), ("rect", "ff")):
            continue
        for ang in ANGLES:
            a, b = ((0, ang), (0, 0)) if k == "c" else ((2, 0), (ang, 0))
            for cc in (UNIT_OTHER if s != "U" else ((0, 0),)):
                out.append((i, a[0], a[1], b[0], b[1], cc[0], cc[1]))
    return out


def unit_literal_cases():
    """The unit-literal family: the release host's points of the unit circle, as operands of the exact `z * 1.0`."""
    out = []
    for i, (p, k, c, s) in enumerate(CELLS):
        if (p, k) != ("mul_cf", "cf"):
            continue
        for n in range(len(UNIT_POINTS)):
            for cc in (UNIT_OTHER if s != "U" else ((0, 0),)):
                out.append((i, UNIT_AT + 2 * n, UNIT_AT + 2 * n + 1, 2, 0, cc[0], cc[1]))
    return out


def boundary_cases():
    """The boundary family: every one-argument producer on GRID x GRID, into every consumer."""
    out = []
    for i, (p, k, c, s) in enumerate(CELLS):
        if k != "c":
            continue
        for x in GRID:
            for y in GRID:
                for cc in (GRID_OTHER if s != "U" else ((0, 0),)):
                    out.append((i, x, y, 0, 0, cc[0], cc[1]))
    return out


def ordinary_cases():
    """The ordinary family: every two-operand producer on operands drawn from GRID."""
    out = []
    for i, (p, k, c, s) in enumerate(CELLS):
        if k == "c":
            continue
        rng = random.Random(f"complex_compose|ordinary|{p}|{c}|{s}")
        for _ in range(GRID_ROWS):
            a = (rng.choice(GRID), rng.choice(GRID) if k not in ("fc", "ff") else 0)
            b = (rng.choice(GRID), rng.choice(GRID) if k not in ("cf", "ff") else 0)
            cc = (rng.choice(GRID + EXC), rng.choice(GRID)) if s != "U" else (0, 0)
            out.append((i, a[0], a[1], b[0], b[1], cc[0], cc[1]))
    return out


# four named witnesses (cells of the boundary and the unit-circle families, repeated here for the report)
def review_witnesses():
    c = CELLS.index
    return [(c(("cmath.sqrt", "c", "cmath.atan", "U")), 5, 0, 0, 0, 0, 0),   # atan(sqrt(complex(-2.0, 0.0)))
            (c(("cmath.sqrt", "c", "cmath.asinh", "U")), 5, 1, 0, 0, 0, 0),  # asinh(sqrt(complex(-2.0, -0.0)))
            (c(("cmath.exp", "c", "pow", "L")), 0, ANGLES[9], 0, 0, 2, 30),  # exp(10j) ** complex(1, -inf)
            (c(("rect", "ff", "pow", "L")), 2, 0, ANGLES[9], 0, 2, 30)]      # rect(1.0, 10.0) ** complex(1, -inf)


FAMILIES = (("seeded", cases), ("witness", witnesses), ("unit", unit_cases), ("unit_literal", unit_literal_cases),
            ("boundary", boundary_cases), ("ordinary", ordinary_cases), ("review", review_witnesses))


def family_spans():
    """[(name, first index, count)] of `all_cases()`."""
    out, at = [], 0
    for name, f in FAMILIES:
        n = len(f())
        out.append((name, at, n))
        at += n
    return out


def all_cases():
    out = []
    for _, f in FAMILIES:
        out.extend(f())
    return out


def produce(p, k, a, b):
    if k == "c":
        return _UN[p](a)
    if k == "ff":
        return cmath.rect(a, b)
    name = p.split("_")[0] if k in ("cf", "fc") else p
    return _BIN[name](a, b)


def consume(c, s, v, w):
    if s == "U":
        return _UN[c](v)
    return _BIN[c](v, w) if s == "L" else _BIN[c](w, v)


def operands(case):
    i, ar, ai, br, bi, cr, ci = case
    p, k, c, s = CELLS[i]
    a = VAL[ar] if k in ("fc", "ff") else complex(VAL[ar], VAL[ai])
    b = VAL[br] if k in ("cf", "ff") else complex(VAL[br], VAL[bi])
    return p, k, c, s, a, b, complex(VAL[cr], VAL[ci])


def observe(case):
    p, k, c, s, a, b, w = operands(case)
    # Each case starts with C's errno clear (`math.sqrt` sets errno = 0 before its call). complexobject.c:_Py_c_abs
    # returns Py_NAN for a NaN part WITHOUT touching errno, and complex_abs then reads errno: without this line
    # `abs(complex(nan, 1.0))` raises OverflowError whenever the PREVIOUS case's last library call left ERANGE, and the
    # record of a case would depend on the case before it.
    math.sqrt(4.0)
    try:
        v = produce(p, k, a, b)
    except Exception as e:  # the producer's exception is the case's observation (the consumer never runs)
        return "P" + type(e).__name__ + ":" + str(e)
    try:
        return R.show(consume(c, s, v, w))
    except Exception as e:
        return type(e).__name__ + ":" + str(e)


def record(path):
    """This build's observation of every case: {"python", "platform", "machine", "c_library", "parts", "cells",
    "rows", "table", "obs"} (obs: one index into table per case, in `all_cases()` order)."""
    table, index, obs = [], {}, []
    for case in all_cases():
        o = observe(case)
        if o not in index:
            index[o] = len(table)
            table.append(o)
        obs.append(index[o])
    doc = {"python": sys.version, "platform": sys.platform, "machine": platform.machine(), "c_library": R.c_library(),
           "parts": PARTS, "cells": CELLS, "rows": ROWS, "table": table, "obs": obs}
    with open(path, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as fh:
        fh.write((json.dumps(doc, separators=(",", ":"), sort_keys=True) + "\n").encode())
    return len(obs)
