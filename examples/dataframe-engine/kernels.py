"""The demo kernels: plain Python functions that `engine=wasm` compiles from their own source.

This is the ONE module of demo UDFs: every notebook (`data_engine.ipynb`, `spark_demo.ipynb`, `flink_demo.ipynb`,
`jit_comparison.ipynb`) and every app (`gradio_app/`, `streamlit_app/`) imports its kernels from here, and runs them on
the one dataset of `data.py` (`load_trips`: the NYC TLC Yellow Taxi records plus the SYNTHETIC `rider_phone` column).

| kernel | shape | on |
|---|---|---|
| `tip_pct(row) -> float` | row: `tip_amount`, `fare_amount` | the trips |
| `trip_minutes(row) -> float` | row: `pickup_us`, `dropoff_us` (`epoch_us(df)` adds them) | the trips |
| `fare_months(fare: float) -> float` | element, a compute-bound loop | `fare_amount` |
| `clean_phone_s(raw: str) -> str \\| None` | element, text: compiled `str` methods only | `rider_phone` (SYNTHETIC) |
| `clean_phone_re(raw: str) -> str \\| None` | the same cleaning with `re` and `.lower()`: falls back to CPython | `rider_phone` |
| `tip_pct_fsum(row) -> float` | `tip_pct`, bit for bit, through `math.fsum`, which the engine does not compile: falls back to CPython | the trips |
| `order_total(row) -> float` | row: `qty`, `unit_price`, `discount` | the server apps' edited table |
| `payoff(balance: float) -> float` | element, a compute-bound loop (`docs/spark.md`) | data_engine sections 1 and 5 |
| `loan_months(row) -> float` | row: `principal`, `rate`, `payment`, a compute-bound loop | data_engine section 1 |
| `parse_qty(raw: str) -> int`, `parse_price(raw: str) -> float` | element, `int(s)` / `float(s)` | data_engine section 1 |
| `shout_name(name: str) -> str` | element, refused ON PURPOSE (`str.upper`) | data_engine, spark |

`clean_phone_s` and `clean_phone_re` compute the same function (checked equal on every row of the demos' column):
1. the earlier rule, kept exactly: of the text, only the ASCII digits `0`-`9` count (every other character, a tab, a
   `/`, a letter, a digit of another script such as the full-width `５`, is discarded); when exactly ten remain the row
   is `+1-AAA-EEE-LLLL`: `"\t555-246-8100\t"`, `"555/246/8100"` and `"５555-246-8100"` all give `"+1-555-246-8100"`;
2. otherwise, the formats added for the taxi data: an extension from the first `x` or `X` on is cut, and a `1` prefix
   of eleven digits or a `001` prefix of thirteen is dropped (`"1 (555) 246-8100"`, `"001 555 246 8100"`,
   `"555-246-8100 x12"`);
3. anything else is `None`. A missing row (`None`, or pandas' `nan` in a `str` column) gives `None`: the method call
   raises `AttributeError`, caught.
So every input the earlier rule cleaned is cleaned to the same value (step 1 runs first). A full-width digit is a code
point outside `"0123456789"`: it is dropped by the membership test, in CPython and on the engine alike, with no read
of the Unicode database.

`order_total` is a numeric ROW kernel (`df.apply(order_total, axis=1, engine=wasm)`): a missing number is `nan`
and propagates, as in CPython, sign included: a `-nan` input carried through the product stays `-nan`, and a fresh
NaN (`qty=inf, unit_price=0.0`) has the CPU's sign on both paths -- checked cell by cell in
tests/pythscribe/test_e2r4_sweep.py.
"""
from __future__ import annotations

import math
import re


def order_total(row) -> float:
    return row["qty"] * row["unit_price"] * (1.0 - row["discount"])


# The `payoff` loop of docs/spark.md: the months a balance takes to pay off at 1 % a month and 50 a month, capped at
# 600. Up to 600 float iterations per row, so the per-row body cost dominates the engine's fixed cost per call.
def payoff(balance: float) -> float:
    months = 0
    b = balance * 100.0 + 1000.0
    while b > 0.0 and months < 600:
        b = b * 1.01 - 50.0
        months += 1
    return float(months)


# A multi-column ROW kernel: pandas `df.apply(loan_months, axis=1)` and polars
# `pl.struct("principal", "rate", "payment").map_batches(wasm(loan_months))` hand it one row (a pandas Series, a
# polars dict) and the engine reads the three fields as columns.
def loan_months(row) -> float:
    b = row["principal"]
    monthly = 1.0 + row["rate"] / 12.0
    pay = row["payment"]
    months = 0
    while b > 0.0 and months < 600:
        b = b * monthly - pay
        months += 1
    return float(months)


# Parsing text: CPython's own `int(s)` / `float(s)` grammar (signs, surrounding whitespace, underscores, Unicode
# decimal digits, `inf` / `nan`), with the ValueError of a malformed row caught.
def parse_qty(raw: str) -> int:
    try:
        return int(raw)
    except ValueError:
        return -1


def parse_price(raw: str) -> float:
    try:
        return float(raw)
    except ValueError:
        return -1.0


# Refused ON PURPOSE: `str.upper` reads the Unicode database, which the engine does not compile in this release
# (docs/known-limitations.md). `s.map(shout_name, engine=wasm)` runs it on CPython, returns exactly
# `engine="python"`'s result and emits one `WasmEngineFallbackWarning` naming the kernel and the reason;
# `engine=wasm(fallback="raise")` raises `WasmEngineRefusal` instead.
def shout_name(name: str) -> str:
    return name.upper()


# ------------------------------------------------------------------ the taxi kernels (`data.load_trips`, all demos)
# Numeric, on the TLC columns. `tip_pct` and `trip_minutes` are ROW kernels (pandas `df.apply(f, axis=1)`, polars
# `pl.struct(...).map_batches(wasm(f))`); `fare_months` is an element kernel with a compute-bound loop.
def tip_pct(row) -> float:
    fare = row["fare_amount"]
    if fare > 0.0:
        return row["tip_amount"] / fare * 100.0
    return 0.0


# `tip_pct_fsum`: the ROW kernels' twin that falls back. It returns `tip_pct`'s value bit for bit: the same float
# operations in the same order, then `math.fsum` of that one float. `fsum` returns a single finite non-zero summand
# exactly, and an infinity or a NaN as it is, but it drops zero summands and an empty sum is `+0.0`, so `fsum([-0.0])`
# is `+0.0`; `math.copysign` puts the summand's own sign back, which only changes that zero. The engine does not
# compile `math.fsum`, so `df.apply(f, axis=1, engine=wasm)` runs it on CPython, returns exactly `engine="python"`'s
# result with one `WasmEngineFallbackWarning`, and `fallback="raise"` refuses it. The equality with `tip_pct` is
# checked bit by bit on generated edge rows (`props.twin_rows`, `props.twin_equivalence`).
def tip_pct_fsum(row) -> float:
    fare = row["fare_amount"]
    if fare > 0.0:
        pct = row["tip_amount"] / fare * 100.0
        return math.copysign(math.fsum([pct]), pct)
    return 0.0


# --- the twin-equivalence property's paired control only: the twin without `math.copysign`. A row whose tip
# percentage is a negative zero (`fare_amount=10.0, tip_amount=-0.0`) gives `+0.0` here and `-0.0` from `tip_pct`, so
# the bit comparison must go RED.
def tip_pct_fsum_mut(row) -> float:
    fare = row["fare_amount"]
    if fare > 0.0:
        return math.fsum([row["tip_amount"] / fare * 100.0])
    return 0.0


# The trip's duration in minutes, from the pickup and drop-off times as int64 microseconds since the epoch
# (`epoch_us(df)` adds the two columns: the engine reads numbers, not timestamps).
def trip_minutes(row) -> float:
    return (row["dropoff_us"] - row["pickup_us"]) / 60_000_000.0


# A compute-bound loop on `fare_amount`: the months a balance of 40x the fare takes to pay off at 1.5 % a month and
# 25 a month, capped at 120 (fares above about 41 never pay off and run all 120 iterations).
def fare_months(fare: float) -> float:
    months = 0
    b = fare * 40.0
    while b > 0.0 and months < 120:
        b = b * 1.015 - 25.0
        months += 1
    return float(months)


def epoch_us(df):
    """`df` with `pickup_us` / `dropoff_us`: the two TLC timestamps as int64 microseconds since the epoch."""
    return df.assign(pickup_us=df["tpep_pickup_datetime"].astype("datetime64[us]").astype("int64"),
                     dropoff_us=df["tpep_dropoff_datetime"].astype("datetime64[us]").astype("int64"))


# String cleaning, side by side, on the SYNTHETIC `rider_phone` column (the rule: the module docstring).
#
# `clean_phone_s` uses only what the engine compiles: `strip` with explicit characters, `in` over a str, `join` over a
# generator, `find`, `startswith` and slicing. It runs compiled.
def clean_phone_s(raw: str) -> str | None:
    try:
        digits = "".join(c for c in raw.strip(" \t") if c in "0123456789")
        if len(digits) != 10:
            cut = raw.find("x")
            up = raw.find("X")
            if up >= 0 and (cut < 0 or up < cut):
                cut = up
            if cut >= 0:
                digits = "".join(c for c in raw[:cut] if c in "0123456789")
            if len(digits) == 11 and digits.startswith("1"):
                digits = digits[1:]
            elif len(digits) == 13 and digits.startswith("001"):
                digits = digits[3:]
        if len(digits) == 10:
            return "+1-" + digits[:3] + "-" + digits[3:6] + "-" + digits[6:]
        return None
    except (ValueError, AttributeError):
        return None


# `clean_phone_re`: the same cleaning written with `re.sub` / `re.fullmatch` and `.lower()` (`[0-9]` is the ASCII
# range, unlike `\d`; `.lower()` turns only `X` into an `x`). The engine does not compile `re` or the Unicode case
# mapping, so `engine=wasm` runs it on CPython, returns exactly `engine="python"`'s result with one
# `WasmEngineFallbackWarning`, and `engine=wasm(fallback="raise")` refuses it.
def clean_phone_re(raw: str) -> str | None:
    try:
        low = raw.lower()
        digits = re.sub(r"[^0-9]", "", low)
        if len(digits) != 10:
            m = re.fullmatch(r"(?:1|001)?([0-9]{10})", re.sub(r"[^0-9]", "", low.split("x", 1)[0]))
            digits = m.group(1) if m is not None else ""
        if len(digits) == 10:
            return "+1-" + digits[:3] + "-" + digits[3:6] + "-" + digits[6:]
        return None
    except (ValueError, AttributeError):
        return None


# --- the e2e's paired control only (PYTHSCRIBE_E2_CONTROL=mutant): `clean_phone_s` without the `1`-prefix step.
# A table holding a `1 (AAA) EEE-LLLL` row cleans differently from `engine="python"` of `clean_phone_s`, so the e2e
# value check must go RED.
def clean_phone_mut(raw: str) -> str | None:
    # the mutant: a `1` prefix is never dropped, so an 11-digit `1-AAA-EEE-LLLL` row becomes None
    try:
        digits = "".join(c for c in raw.strip(" \t") if c in "0123456789")
        if len(digits) != 10:
            cut = raw.find("x")
            up = raw.find("X")
            if up >= 0 and (cut < 0 or up < cut):
                cut = up
            if cut >= 0:
                digits = "".join(c for c in raw[:cut] if c in "0123456789")
            if len(digits) == 13 and digits.startswith("001"):
                digits = digits[3:]
        if len(digits) == 10:
            return "+1-" + digits[:3] + "-" + digits[3:6] + "-" + digits[6:]
        return None
    except (ValueError, AttributeError):
        return None
