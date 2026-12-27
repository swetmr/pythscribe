"""A shared diffkit generator: `complex` true division, ported from CPython 3.14.7's `Objects/complexobject.c`.

What CPython answers is decided by `_Py_c_quot` (complex / complex: Smith's algorithm, |b.real| >= |b.imag| or not or
a NaN part; C11 Annex G.5.2's two recovery arms of a nan+nanj result; a zero divisor raising ZeroDivisionError),
`_Py_rc_quot` (real / complex: the same three branches and its one recovery arm) and `_Py_cr_quot` (complex / real:
`if (b)`, a NaN divisor being true), reached through `complex_div` (COMPLEX_BINOP) by the operator and by the explicit
`__truediv__` / `__rtruediv__` calls. Which NaN a quotient answers (sign included) is a CPython build's compiled
operand order; this generator observes every part's BITS, and every row is judged against the RELEASE host's build
(`complex_host.py`: a row this host's CPython answers differently is pinned to the Windows record, `complex_div.host.json`).

  values   EVERY finite / infinite / NaN class a compiled program can spell: signed zeros, +-1-ish, a subnormal, a
           tiny and a huge magnitude, the largest double, both infinities, a NaN of each sign (a NaN payload or a
           signalling NaN cannot be written without `struct`, which compiled programs refuse: those are the
           operand-bit rows of `complex_arith_rows.py`, which drive the runtime module directly)
  operands complex / complex over values^4 (every branch and both recovery arms), real / complex and complex / real
           over values^3, a complex subclass on either side, the explicit dunders over the values^4 subset below

  python3.14 tests/differential/diffkit run --gen tests/differential/generators/complex_div.py

PINS: the host authority's, on a host whose own CPython answers a recorded row differently. `complex_div.finite.json`
holds no pin: a quotient is `_Py_c_quot` / `_Py_rc_quot` / `_Py_cr_quot`'s arithmetic and calls no library function.
Every row must equal the release host's CPython bit for bit.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import diffkit  # noqa: E402
import complex_host  # noqa: E402
import json  # noqa: E402

LANES = ("compile", "run")
# name -> a float expression both sides evaluate to the same bits (`-x` flips a NaN's sign bit on both)
VALUES = {
    "p0": "0.0", "n0": "-0.0", "p1": "1.0", "m15": "-1.5", "sub": "5e-324", "tiny": "1e-300", "mhuge": "-1e300",
    "max": "1.7976931348623157e308", "pinf": "float('inf')", "minf": "float('-inf')", "pnan": "float('nan')",
    "mnan": "-float('nan')",
}
# the explicit-dunder axis: one value per class (zero of each sign, finite, infinite, NaN of each sign)
DUNDER_VALUES = ("p0", "n0", "m15", "pinf", "pnan", "mnan")

SETUP = r'''
class ComplexSub(complex):
    pass


def _x(f):
    try:
        return f()
    except Exception as e:
        return ('raise', type(e).__name__, str(e))


''' + "".join(f"{n} = {e}\n" for n, e in VALUES.items())


def _c(r, i):
    return f"complex({r}, {i})"


def cases():
    rows = []
    names = list(VALUES)
    for ar in names:
        for ai in names:
            a = _c(ar, ai)
            for br in names:
                for bi in names:
                    rows.append((f"cq.{ar}.{ai}.{br}.{bi}", f"({a} / {_c(br, bi)})", f"cq_{ar}_{ai}"))
            for x in names:
                rows.append((f"cr.{ar}.{ai}.{x}", f"({a} / {x})", f"cr_{ar}"))
                rows.append((f"rc.{x}.{ar}.{ai}", f"({x} / {a})", f"rc_{x}"))
    # a complex subclass on either side (complex_div's PyComplex_Check admits subtypes; the result is exact complex)
    for ar in names:
        for br in names:
            rows.append((f"cs.{ar}.{br}", f"(ComplexSub({ar}, 1.0) / complex({br}, -0.0))", "cs"))
            rows.append((f"sc.{ar}.{br}", f"(complex(1.0, {ar}) / ComplexSub(-0.0, {br}))", "cs"))
    # the explicit dunders: `a.__truediv__(b)` and `b.__rtruediv__(a)` are complex_div(a, b) too
    d = DUNDER_VALUES
    for ar in d:
        for ai in d:
            for br in d:
                for bi in d:
                    a, b = _c(ar, ai), _c(br, bi)
                    rows.append((f"dt.{ar}.{ai}.{br}.{bi}", f"{a}.__truediv__({b})", f"dt_{ar}"))
                    rows.append((f"dr.{ar}.{ai}.{br}.{bi}", f"{b}.__rtruediv__({a})", f"dr_{ar}"))
            # (a REAL `-nan` argument of an explicit method call loses its sign under NODE_V8_COVERAGE:
            # a known call-transport limitation; the operator rows `cr.*` / `rc.*` carry the real -nan)
            for x in (v for v in d if v != "mnan"):
                rows.append((f"drr.{x}.{ar}.{ai}", f"{_c(ar, ai)}.__rtruediv__({x})", f"drr_{x}"))
                rows.append((f"dtr.{ar}.{ai}.{x}", f"{_c(ar, ai)}.__truediv__({x})", f"dtr_{ar}"))
    host = complex_host.Host(HERE / "complex_div.host.json", SETUP, {cid: f"_x(lambda: {expr})" for cid, expr, _ in rows})
    finite = json.loads((HERE / "complex_div.finite.json").read_text(encoding="utf-8"))
    gone = sorted(set(finite) - {cid for cid, _, _ in rows})
    if gone:
        raise diffkit.DiffkitError(f"complex_div.finite.json: {len(gone)} pinned cases are not cases (first: {gone[0]})")
    for cid, expr, group in rows:
        own = {lane: diffkit.Pin(p["reason"], p["obs"]) for lane, p in finite.get(cid, {}).items()}
        yield diffkit.case(cid, f"_x(lambda: {expr})", setup=SETUP, lanes=LANES, group=f"complexdiv_{group}",
                           label=f"complexdiv {expr}", pins=own or host.pins(cid, LANES))
