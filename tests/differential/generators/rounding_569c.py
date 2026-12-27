"""The half-integer rounding witnesses (n569c): every rounding site of the runtime, at the predecessor / exact /
successor of each half-integer, crossed with the sign, against CPython 3.14.7.

The class: a rounding decision computed on a pre-rounded double (`Math.floor(x + 0.5)`: the addition rounds the
predecessor of 0.5 up to 1.0 before the floor sees it), where CPython decides on the EXACT value (C `round`, half away
from zero; `float.__round__`'s half-even fix-up; `float_floor_div`'s `div - floordiv > 0.5`).

Axes (crossed in `cases()`):
  * SITES (every rounding site of the runtime audit, RCA_569c section 5), each as a Python expression of `v`:
      - `delta_new` (C `round(leftover_us)` and the half-even tie fix-up): `timedelta(0, 0, v)` fields, alone and with
        an accumulated whole microsecond of either parity (`milliseconds=+-0.001`), and through `seconds=v / 1e6`;
      - `float.__round__` (`round(v)`, `round(v, None)`, `round(v, 0)`);
      - `float_floor_div` / `float_divmod` (`v // 1.0`, `v % 1.0`, `divmod(v, 1.0)`, `v // 0.5`, `v // -1.0`), on a
        literal operand and through an untyped parameter (the runtime operator vs the inline mirror);
      - the UTC-offset minutes of `timezone.tzname` / `datetime.isoformat` (`Math.round(abs % 60)`), at offsets of
        `v` minutes;
  * VALUES: k + 0.5 for k in 0, 1, 2, 3, 59 and 2**51 (both parities, a minute boundary, the last exact half), at the
    predecessor (`nextafter(h, -inf)`), exactly, and at the successor;
  * SIGN: + and -;
  * BOUNDS: the range decisions of the same ported code at +-1 of each bound (`new_timezone`'s one day, the C-int
    and 999999999 bounds on the days);
  * OBSERVERS: `type`, `repr`, `math.copysign(1, float(r))` of the result (an exception is its type name);
  * LANES: `compile`, `run`.
`random.js:__mSinpi` (`Math.round(2.0 * y)`) is the one site with no row: it is reached only from `__mLgamma` with
`x < 0`, and its only caller (`binomialvariate`'s BTRS step) passes `k + 1` / `n - k + 1` (>= 1): no Python value
reaches it.

  python3.14 tests/differential/diffkit sweep --gen tests/differential/generators/rounding_569c.py \\
      --main-pyths <merge-base pyths> --main-repo <merge-base tree>
"""
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
PINS_FILE = HERE / "rounding_569c.pins.json"

SETUP = '''import math, datetime
def _c(f):
    try:
        return f()
    except Exception as e:
        return type(e).__name__
def _o(r):
    return (type(r).__name__, repr(r), _c(lambda: math.copysign(1.0, float(r))))
def _fd(a, b):
    return a // b
def _fm(a, b):
    return a % b
def _dm(a, b):
    return divmod(a, b)
'''

KS = (0, 1, 2, 3, 59, 2**51)

SITES = {
    # delta_new: C round(leftover_us) + the half-even fix-up on the accumulated whole microseconds
    "td.us": "datetime.timedelta(0, 0, {v}).microseconds",
    "td.s": "datetime.timedelta(0, 0, {v}).seconds",
    "td.d": "datetime.timedelta(0, 0, {v}).days",
    "td.ms+.us": "datetime.timedelta(0, 0, {v}, 0.001).microseconds",
    "td.ms-.us": "datetime.timedelta(0, 0, {v}, -0.001).microseconds",
    "td.ms+.s": "datetime.timedelta(0, 0, {v}, 0.001).seconds",
    "td.ms-.d": "datetime.timedelta(0, 0, {v}, -0.001).days",
    "td.sec.us": "datetime.timedelta(seconds={v} / 1e6).microseconds",
    "td.total": "datetime.timedelta(0, 0, {v}).total_seconds()",
    # float.__round__
    "round1": "round({v})",
    "roundNone": "round({v}, None)",
    "round0": "round({v}, 0)",
    # float_floor_div / float_divmod: literal operands and an untyped parameter
    "fd1": "{v} // 1.0",
    "fm1": "{v} % 1.0",
    "dm1.q": "divmod({v}, 1.0)[0]",
    "dm1.r": "divmod({v}, 1.0)[1]",
    "fdh": "{v} // 0.5",
    "fdn1": "{v} // -1.0",
    "p.fd1": "_fd({v}, 1.0)",
    "p.fm1": "_fm({v}, 1.0)",
    "p.dm1.q": "_dm({v}, 1.0)[0]",
    "p.fdh": "_fd({v}, 0.5)",
    # the UTC-offset minutes formatting
    "tz.name": "datetime.timezone(datetime.timedelta(minutes={v})).tzname(None)",
    "tz.iso": "datetime.datetime(2000, 1, 2, tzinfo=datetime.timezone(datetime.timedelta(minutes={v}))).isoformat()",
}
# the offset of a timezone must be < 24 h: 2**51 minutes is a ValueError on every side (still a row: the error type)


# The range boundaries the same ported code decides (exact ints, so no pred / succ): `new_timezone`'s strict one-day
# bound (+-1 microsecond around +-24 h) and `microseconds_to_delta_ex`'s C-int conversion of the days before
# `new_delta`'s 999999999 bound.
BOUNDS = {
    "tz.range": ("datetime.timezone(datetime.timedelta(microseconds={v})).utcoffset(None)",
                 [s * (86400 * 10**6 + d) for s in (1, -1) for d in (-1, 0, 1)]),
    "tz.range.name": ("datetime.timezone(datetime.timedelta(microseconds={v})).tzname(None)",
                      [s * (86400 * 10**6 + d) for s in (1, -1) for d in (-1, 0, 1)]),
    # each optional field of format_utcoffset alone (microseconds without seconds, seconds without microseconds),
    # and a zero offset of either sign (timezone_str's "UTC")
    "tz.fields": ("datetime.timezone(datetime.timedelta(microseconds={v})).tzname(None)",
                  [s * v for s in (1, -1) for v in (1, 999999, 10**6, 60 * 10**6 + 1, 3600 * 10**6 + 1)] + [0]),
    "tz.zero": ("datetime.timezone(datetime.timedelta(minutes={v})).tzname(None)", [0, 0.0, -0.0]),
    # the other arms of the same functions: a named zone, a non-timedelta offset / non-str name (timezone_new's
    # argument parsing), and isoformat without a zone and with microseconds (date / time / datetime)
    "tz.named": ("datetime.timezone(datetime.timedelta(minutes={v}), 'X').tzname(None)", [0, 30, -90]),
    "tz.badoffset": ("datetime.timezone({v})", [0, 0.5, "'x'", None]),
    "tz.badname": ("datetime.timezone(datetime.timedelta(0), {v})", [0, None, b"x"]),
    "iso.dt": ("datetime.datetime(2000, 1, 2, 3, 4, 5, {v}).isoformat()", [0, 1, 999999]),
    "iso.dt.sep": ("datetime.datetime(2000, 1, 2, 3, 4, 5, {v}).isoformat(' ')", [0, 7]),
    "iso.dt.tz": ("datetime.datetime(2000, 1, 2, 3, 4, 5, {v}, tzinfo=datetime.timezone.utc).isoformat()", [0, 8]),
    "iso.date": ("datetime.date(2000, 1, {v}).isoformat()", [2, 31]),
    "iso.time": ("datetime.time(3, 4, 5, {v}).isoformat()", [0, 9]),
    "td.cint": ("datetime.timedelta(days={v}).days",
                [s * b + d for s in (1, -1) for b in (2**31, 10**9) for d in (-1, 0, 1)]),
    "td.cint.s": ("datetime.timedelta(seconds={v} * 86400).days",
                  [s * b + d for s in (1, -1) for b in (2**31, 10**9) for d in (-1, 0, 1)]),
}


def values():
    for k in KS:
        h = k + 0.5
        for side, x in (("pred", math.nextafter(h, -math.inf)), ("exact", h), ("succ", math.nextafter(h, math.inf))):
            for sign in ("+", "-"):
                yield f"{k}.{side}.{sign}", repr(x if sign == "+" else -x)


def cases():
    import diffkit  # noqa: PLC0415
    pins = json.loads(PINS_FILE.read_text(encoding="utf-8")) if PINS_FILE.is_file() else {}
    for site, tmpl in SITES.items():
        for vid, v in values():
            yield diffkit.case(f"RW.{site}.{vid}", f"_o({tmpl.format(v=f'({v})')})", setup=SETUP,
                               lanes=("compile", "run"), group=f"RW.{site}")
    for site, (tmpl, vals) in BOUNDS.items():
        for v in vals:
            yield diffkit.case(f"RW.{site}.{v}", f"_o({tmpl.format(v=f'({v})')})", setup=SETUP,
                               lanes=("compile", "run"), group=f"RW.{site}", pins=pins.get(f"RW.{site}.{v}", {}))
