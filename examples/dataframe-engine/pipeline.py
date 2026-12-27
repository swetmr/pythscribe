"""The handlers both apps call: filter and compute the demos' taxi trips, and clean an edited customer table.

The taxi trips (`trips_handle`): the one dataset of the demos (`data.load_trips`: the NYC TLC Yellow Taxi records
plus the SYNTHETIC `rider_phone` column), filtered on the server by fare range, pickup hour and payment type, then
computed with the kernels of `kernels.py` through `engine=wasm` over EVERY matching row: `tip_pct` and
`trip_minutes` (`df.apply(axis=1)`), `fare_months` and `clean_phone_s` (`Series.map`). The rows shown are checked
against `engine="python"` on the same rows, and `clean_phone_re` (the same cleaning with `re` / `.lower()`) is run
with `engine=wasm` on them to show its fallback to CPython. `DEMO_TRIPS_N` (default 10000000) and
`DEMO_TRIPS_SOURCE` (`tlc`, the default, or `synthetic`: the labelled synthetic substitute) choose the data.

The customer table (`clean_table`, `handle`):

    clean_table(df, "wasm")    # the engine: s.map(engine=wasm), df.apply(axis=1, engine=wasm), polars map_batches(wasm(f))
    clean_table(df, "python")  # the CPython oracle of each (what the e2e compares against)

`engine=wasm` falls back to CPython by default (`fallback="python"`, spelled out below): if no compiler is available
(none bundled, a version mismatch, or `PYTHSCRIBE_NO_JIT=1`) each step still answers, with engine="python"'s result,
raises a `WasmEngineFallbackWarning`, and the stats SAY so: `fallbacks` counts the CPython calls and `warnings` carries
each warning's text, which both apps display. `batch_crossings` / `batch_rows` count the engine's batch calls.
"""
from __future__ import annotations

import json
import math
import os
import pickle
import warnings
from typing import Any

import demo_deps

_MISSING = demo_deps.check("plain")  # refuse at import, once, naming the package: never deep inside the handler
if _MISSING:
    raise demo_deps.DemoDependencyMissing(_MISSING)

import pandas as pd  # noqa: E402
import polars as pl  # noqa: E402

import align  # noqa: E402
import data  # noqa: E402
import entries  # noqa: E402  (the engine entries, each beside its plain twin: the same calls the demos check)
from kernels import (  # noqa: E402
    clean_phone_mut, clean_phone_re, clean_phone_s, epoch_us, fare_months, order_total, tip_pct, trip_minutes,
)
from pythscribe import wasm  # noqa: E402
from pythscribe.decorators import WasmEngineFallbackWarning  # noqa: E402

COLUMNS = ["name", "phone", "qty", "unit_price", "discount"]

# A messy customer table: separators, padding, letters, None, NaN, non-ASCII names and text, digits of other scripts.
CUSTOMERS = [
    ("Ada Lovelace", "(555) 123-4567", 2.0, 9.5, 0.1),
    ("José Núñez", " 555.987.6543 ", 1.0, 1.25, 0.0),
    ("Zoë Ångström", None, 3.0, 4.0, 0.25),
    ("李小龙", "555 222 3333", None, 2.0, 0.0),
    ("Søren", "bad", 1.0, None, 0.0),
    ("Ελένη", "５５５１２３４５６７", 2.0, 3.5, 0.5),
    ("محمد", "٥٥٥١٢٣٤٥٦٧", 1.0, 10.0, 0.0),
    ("Chloé", "phone: 555-010-9999 ☎", 4.0, 0.75, 0.1),
    ("Ωmega 🙂", "🙂 555 777 8888", 1.0, 99.99, 0.0),
    ("Nadia", "+1 (555) 321-0000 ext 9", 2.0, 5.0, 0.0),
]


def initial_table() -> pd.DataFrame:
    return pd.DataFrame(CUSTOMERS, columns=COLUMNS)


def _control() -> str:  # the e2e's paired controls only (PYTHSCRIBE_E2_CONTROL): "" in a real run
    return os.environ.get("PYTHSCRIBE_E2_CONTROL", "")


def _counters(udfs) -> dict:
    return {u.name: (u.batch_crossings, u.batch_rows, u.fallbacks, u.last_fallback_reason) for u in udfs}


def clean_table(df: pd.DataFrame, engine: str = "wasm") -> tuple[pd.DataFrame, pl.DataFrame, dict]:
    """(result, polars result, stats). `result` = the input columns plus `phone_clean` (Series.map), `total`
    (df.apply, a row kernel) and `phone_clean_pl` (the polars column, for display); `polars result` = the polars
    frame itself (`phone`: pl.String). `engine` is "wasm" or "python"."""
    df = df[COLUMNS].copy()
    for c in ("name", "phone"):  # pandas' `str` dtype whatever the UI sent (object / str); a missing cell is nan
        df[c] = df[c].astype("str")
    for c in ("qty", "unit_price", "discount"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")  # a cleared number cell is nan
    phone_fn = clean_phone_mut if engine == "wasm" and _control() == "mutant" else clean_phone_s
    out = df.copy()
    pl_phone = pl.from_pandas(df[["phone"]])
    k_phone = wasm(phone_fn, fallback="python")
    k_row = wasm(order_total, fallback="python")
    before = _counters([k_phone, k_row])
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", WasmEngineFallbackWarning)
        if engine == "wasm":
            out["phone_clean"] = df["phone"].map(phone_fn, engine=wasm(fallback="python"))
            out["total"] = df.apply(order_total, axis=1, engine=wasm(fallback="python"))
            pl_out = pl_phone.select(pl.col("phone").map_batches(k_phone, return_dtype=pl.String))
        elif engine == "python":
            out["phone_clean"] = df["phone"].map(phone_fn)
            out["total"] = df.apply(order_total, axis=1)
            pl_out = pl_phone.select(pl.col("phone").map_elements(phone_fn, return_dtype=pl.String))
        else:
            raise ValueError(f"engine must be 'wasm' or 'python', not {engine!r}")
    for w in caught:  # anything but the engine's own fallback warning goes on to the caller unchanged
        if not issubclass(w.category, WasmEngineFallbackWarning):
            warnings.warn_explicit(w.message, w.category, w.filename, w.lineno)
    after = _counters([k_phone, k_row])  # the engine's own counters, read on BOTH paths (0 crossings on "python")
    stats = {n: {"batch_crossings": after[n][0] - before[n][0], "batch_rows": after[n][1] - before[n][1],
                 "fallbacks": after[n][2] - before[n][2],
                 "fallback_reason": after[n][3] if after[n][2] > before[n][2] else None} for n in after}
    # the warning is raised once per (kernel, reason) per process; the counters and reason above are per call
    stats["warnings"] = [str(w.message) for w in caught if issubclass(w.category, WasmEngineFallbackWarning)]
    if engine == "wasm" and _control() == "dtype":  # the dtype control: same values, `total` as object
        out["total"] = out["total"].astype(object)
    out["phone_clean_pl"] = pd.Series(pl_out["phone"].to_list(), index=out.index, dtype=object)
    if engine == "wasm" and _control() == "nakind":  # the e2e's control: one None stored as nan instead
        out.loc[2, "phone_clean_pl"] = float("nan")
    if engine == "wasm" and _control() == "mask":  # the e2e's control: a handler that forces `str`, masking pandas' dtype
        out["phone_clean"] = out["phone_clean"].astype("str")
    if engine == "wasm" and _control() == "sign":  # the sweep's control: every zero / NaN total with its sign flipped
        t = out["total"].to_numpy(copy=True)
        flip = (t == 0) | (t != t)
        t[flip] = -t[flip]
        out["total"] = pd.Series(t, index=out.index, dtype="float64")
    if engine == "wasm" and _control() == "kindall":  # the sweep's control: every None shown as nan instead
        out["phone_clean_pl"] = pd.Series([float("nan") if v is None else v for v in out["phone_clean_pl"].tolist()],
                                          index=out.index, dtype=object)
    return out, pl_out, stats


def summary(stats: dict) -> str:
    """The apps' one-line engine status: the batch crossings, or -- loudly -- every CPython fallback and why."""
    udfs = {k: v for k, v in stats.items() if k != "warnings"}
    fell = {k: v for k, v in udfs.items() if v["fallbacks"]}
    ran = ", ".join(f"{k}: {v['batch_crossings']} batch crossing(s), {v['batch_rows']} rows" for k, v in udfs.items())
    if not fell:
        return f"engine=wasm ran every step ({ran}); no CPython fallback."
    why = ", ".join(f"{k} x{v['fallbacks']} ({v['fallback_reason']})" for k, v in fell.items())
    return (f"WARNING: engine=wasm fell back to CPython for {why}; the result is engine=\"python\"'s. "
            + " ".join(stats["warnings"])).rstrip()


def _cell(v: Any) -> list:
    if v is None:
        return ["None", "None"]
    if v is pd.NA:
        return ["NAType", "<NA>"]
    if isinstance(v, float) and math.isnan(v):  # its own type (float / float64) and its sign: `nan` or `-nan`
        return [type(v).__name__, "-nan" if math.copysign(1.0, v) < 0 else "nan"]
    return [type(v).__name__, repr(v)]  # a zero's sign is in its repr (`-0.0`)


def canon(df: pd.DataFrame) -> dict:
    """Per column, per cell `[type name, repr]` (None, nan and pd.NA stay apart, a float is its repr, a NaN shows
    its sign: `nan` / `-nan`), and per
    column its dtype. A DISPLAY of the result, not the equality the e2e checks (that is `assert_frame_equal` on the
    handler's real output frames)."""
    return {"dtypes": {c: str(df[c].dtype) for c in df.columns},
            "cells": {c: [_cell(v) for v in df[c].tolist()] for c in df.columns}}


def handle(df: pd.DataFrame) -> tuple[pd.DataFrame, str, str]:
    """The apps' button handler: (the result table, the engine status line, the canonical JSON + engine stats)."""
    out, pl_out, stats = clean_table(df, "wasm")
    dump = os.environ.get("PYTHSCRIBE_E2_DUMP")
    if dump:  # test hook: the exact frame the handler received and the exact frames it returned (dtypes included)
        with open(dump, "wb") as fh:
            pickle.dump({"received": df, "output": out, "output_pl": pl_out}, fh)
    return out, summary(stats), json.dumps({"output": canon(out), "stats": stats}, ensure_ascii=False)


# ------------------------------------------------------------------------------------------------- the taxi trips
TRIP_COLUMNS = ["tpep_pickup_datetime", "tpep_dropoff_datetime", "payment_type", "fare_amount", "tip_amount",
                "rider_phone"]
PAYMENT_TYPES = {"all": None, "1 card": 1, "2 cash": 2, "3 no charge": 3, "4 dispute": 4, "0 unknown": 0}
HOURS = ["all"] + [str(h) for h in range(24)]
SHOWN_COLUMNS = ["trip_id", "tpep_pickup_datetime", "payment_type", "fare_amount", "tip_amount", "rider_phone",
                 "tip_pct", "trip_minutes", "fare_months", "phone_clean"]
# each shown result column: (the kernel, the input columns it reads), for the per-trip check (`rows_by_trip_id`)
RESULT_OF = {"tip_pct": (tip_pct, ["tip_amount", "fare_amount"]), "trip_minutes": (trip_minutes, ["pickup_us", "dropoff_us"]),
             "fare_months": (fare_months, ["fare_amount"]), "phone_clean": (clean_phone_s, ["rider_phone"])}
# each computed column: (the engine entry, the kernel, its input columns); `entries.run` / `entries.plain` are the
# calls the demos' entry checks observe (tests/pythscribe/test_demo_entry_matrix.py)
TRIPS_STEPS = {"tip_pct": ("pandas df.apply(f, axis=1, engine=wasm)", tip_pct, ["tip_amount", "fare_amount"]),
               "trip_minutes": ("pandas df.apply(f, axis=1, engine=wasm)", trip_minutes, ["pickup_us", "dropoff_us"]),
               "fare_months": ("pandas s.map(f, engine=wasm)", fare_months, ["fare_amount"]),
               "phone_clean": ("pandas s.map(f, engine=wasm)", clean_phone_s, ["rider_phone"])}
_TRIPS: dict = {}
_WARNED: dict[str, str] = {}  # the engine warns once per (kernel, reason) per process: the text, kept for the UI


def trips_config() -> tuple[int, str]:
    return int(os.environ.get("DEMO_TRIPS_N", "10000000")), os.environ.get("DEMO_TRIPS_SOURCE", "tlc")


def trips() -> pd.DataFrame:
    """The trips of `trips_config()`, loaded once per process, with `pickup_us` / `dropoff_us` (`epoch_us`)."""
    key = trips_config()
    if key not in _TRIPS:
        df = data.load_trips(key[0], columns=TRIP_COLUMNS, source=key[1])
        label = data.source_label(df)
        df = epoch_us(df)
        df.attrs["trips_source"] = label
        _TRIPS[key] = df
    return _TRIPS[key]


def data_label(df: pd.DataFrame) -> str:
    return (f"data: {data.source_label(df)}; {len(df)} trips. The rider_phone column is SYNTHETIC "
            "(seeded; not part of the TLC records).")


def filter_trips(df: pd.DataFrame, fare_lo: float, fare_hi: float, hour: str = "all",
                 payment: str = "all") -> pd.DataFrame:
    """The trips with `fare_lo <= fare_amount <= fare_hi`, the pickup hour `hour` ("all" or "0".."23") and the
    payment type `payment` (a key of PAYMENT_TYPES), in their order."""
    m = (df["fare_amount"] >= float(fare_lo)) & (df["fare_amount"] <= float(fare_hi))
    if str(hour) != "all":
        m &= df["tpep_pickup_datetime"].dt.hour == int(hour)
    if PAYMENT_TYPES[payment] is not None:
        m &= df["payment_type"] == PAYMENT_TYPES[payment]
    return df[m]


def trips_calc(view: pd.DataFrame, engine: str = "wasm") -> tuple[pd.DataFrame, dict]:
    """(the shown columns of `view` plus the four kernels' columns, the engine's counters per kernel). `engine` is
    "wasm" (each kernel over every row of `view`, `fallback="python"`) or "python" (the CPython oracle)."""
    phone_fn = clean_phone_mut if engine == "wasm" and _control() == "mutant" else clean_phone_s
    udfs = [wasm(f, fallback="python") for f in (tip_pct, trip_minutes, fare_months, phone_fn)]
    before = _counters(udfs)
    out = view[SHOWN_COLUMNS[:6]].copy()
    if engine not in ("wasm", "python"):
        raise ValueError(f"engine must be 'wasm' or 'python', not {engine!r}")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", WasmEngineFallbackWarning)
        for col, (form, fn, cols) in TRIPS_STEPS.items():
            fn = phone_fn if col == "phone_clean" else fn
            out[col] = (entries.run(form, view, fn, cols, fallback="python") if engine == "wasm"
                        else entries.plain(form, view, fn, cols))
    _keep_warnings(caught)
    after = _counters(udfs)
    stats = {n: {"batch_crossings": after[n][0] - before[n][0], "batch_rows": after[n][1] - before[n][1],
                 "fallbacks": after[n][2] - before[n][2],
                 "fallback_reason": after[n][3] if after[n][2] > before[n][2] else None} for n in after}
    return out, stats


def _keep_warnings(caught) -> None:
    for w in caught:
        if issubclass(w.category, WasmEngineFallbackWarning):
            name = str(w.message).split("`")[1] if "`" in str(w.message) else "?"
            _WARNED.setdefault(name, str(w.message))
        else:
            warnings.warn_explicit(w.message, w.category, w.filename, w.lineno)


def _kinds(s: pd.Series) -> list[list]:
    return [_cell(v) for v in s.tolist()]


def same_rows(got: pd.DataFrame, ref: pd.DataFrame) -> tuple[bool, str]:
    """`got` equals `ref` exactly: values, dtypes, index and column order (`assert_frame_equal(check_exact=True)`),
    and per cell its type, repr, missing-value kind and the sign of a zero or NaN (`canon`)."""
    import pandas.testing as pdt

    try:
        pdt.assert_frame_equal(got, ref, check_exact=True)
    except AssertionError as e:
        return False, str(e).splitlines()[0] if str(e) else "frames differ"
    bad = [c for c in ref.columns if _kinds(got[c]) != _kinds(ref[c])]
    return (not bad), (f"cell kinds differ in {bad}" if bad else "")


def rows_by_trip_id(inputs: pd.DataFrame, rows: pd.DataFrame) -> bool:
    """Every shown result is CPython's on the inputs of ITS trip: the shown rows are joined to the input rows by
    `trip_id` (`align.attach`), and each result cell is recomputed from that trip's own inputs (`align.belongs`)."""
    for col, (fn, cols) in RESULT_OF.items():
        joined = align.attach(inputs[["trip_id", *cols]], rows[["trip_id", col]])
        if not align.belongs(joined, fn, cols, col)[0]:
            return False
    return True


def regex_twin(rows: pd.DataFrame) -> dict:
    """`clean_phone_re` through `engine=wasm` on the shown rows: it falls back to CPython (`re`, `.lower()`), so its
    result is engine="python"'s; the counters and the warning say so."""
    u = wasm(clean_phone_re, fallback="python")
    b = (u.batch_crossings, u.fallbacks)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", WasmEngineFallbackWarning)
        got = rows["rider_phone"].map(clean_phone_re, engine=wasm(fallback="python"))
    _keep_warnings(caught)
    ref = rows["rider_phone"].map(clean_phone_re)
    compiled = rows["rider_phone"].map(clean_phone_s)
    return {"fallbacks": u.fallbacks - b[1], "batch_crossings": u.batch_crossings - b[0],
            "reason": u.last_fallback_reason, "warning": _WARNED.get("clean_phone_re", ""),
            "equals_engine_python": bool(same_rows(got.to_frame(), ref.to_frame())[0]),
            "equals_clean_phone_s": bool(got.tolist() == compiled.tolist()
                                         and _kinds(got) == _kinds(compiled))}


def config_label() -> str:
    n, source = trips_config()
    return (f"data: the first {n} trips of `data.load_trips` (source `{source}`), loaded on the first Compute "
            "(`DEMO_TRIPS_N`, `DEMO_TRIPS_SOURCE`). The rider_phone column is SYNTHETIC.")


def trips_handle(fare_lo: float = 0.0, fare_hi: float = 100.0, hour: str = "all", payment: str = "all",
                 shown: int = 50) -> tuple[pd.DataFrame, str, str, str, str]:
    """The apps' trips handler: (the rows shown, the engine status line, the check line, the JSON of stats, the
    data label).

    The kernels run with engine=wasm over every matching trip; the first `shown` rows are displayed and recomputed
    with engine="python" for the check. If the data cannot be loaded (`data.TripsUnavailable`: the TLC files
    unreachable or not matching the manifest) nothing is substituted: the status says why and no row is shown."""
    try:
        df = trips()
    except data.TripsUnavailable as e:
        msg = f"trips: the data is unavailable: {e}"
        return (pd.DataFrame(columns=SHOWN_COLUMNS), msg, "check: no rows (the data is unavailable)",
                json.dumps({"trips_error": str(e)}), config_label())
    view = filter_trips(df, fare_lo, fare_hi, hour, payment)
    out, stats = trips_calc(view, "wasm")
    shown = max(0, int(shown))
    rows = out.head(shown)
    if _control() == "shift" and len(rows) > 1:  # the e2e's alignment control only: each result one row off
        rows = rows.copy()
        for c in RESULT_OF:
            rows[c] = list(rows[c].iloc[1:]) + [rows[c].iloc[0]]
    ref, _ = trips_calc(view.head(shown), "python")
    ok, why = same_rows(rows, ref)
    by_id = rows_by_trip_id(view.head(shown), rows)
    twin = regex_twin(view.head(shown))
    n = len(view)
    agg = {"matching_trips": n, "mean_tip_pct": float(out["tip_pct"].mean()) if n else None,
           "median_trip_minutes": float(out["trip_minutes"].median()) if n else None,
           "mean_fare_months": float(out["fare_months"].mean()) if n else None,
           "phones_cleaned": int(out["phone_clean"].notna().sum())}
    fell = {k: v for k, v in stats.items() if v["fallbacks"]}
    if fell:
        why_fb = ", ".join(f"{k} ({v['fallback_reason']})" for k, v in fell.items())
        status = (f"trips: WARNING: engine=wasm fell back to CPython for {why_fb}; the results are "
                  f"engine=\"python\"'s. " + " ".join(_WARNED.get(k, "") for k in fell)).rstrip()
    else:
        status = ("trips: engine=wasm ran every kernel over the " + str(n) + " matching trips ("
                  + ", ".join(f"{k}: {v['batch_crossings']} batch crossing(s), {v['batch_rows']} rows"
                              for k, v in stats.items()) + "); no CPython fallback.")
    status += (f" | clean_phone_re (re / .lower()) on the {len(rows)} rows shown: fell back to CPython "
               f"{twin['fallbacks']} time(s) ({twin['reason']}); equal to engine=\"python\": "
               f"{twin['equals_engine_python']}, to clean_phone_s: {twin['equals_clean_phone_s']}. "
               f"{twin['warning']}").rstrip()
    check = (f"check: the {len(rows)} rows shown equal engine=\"python\" on the same rows (values, dtypes, "
             f"missing kinds): {ok}" + (f" ({why})" if why else "")
             + f"; each shown result is CPython's on its own trip_id's inputs: {by_id}")
    dump = os.environ.get("PYTHSCRIBE_E2_TRIPS_DUMP")
    if dump:  # test hook: the arguments, the rows the kernels ran on, and the exact frame shown
        with open(dump, "wb") as fh:
            pickle.dump({"args": (float(fare_lo), float(fare_hi), str(hour), str(payment), shown),
                         "view_index": view.index.to_numpy(), "shown_input": view.head(shown), "output": rows,
                         "stats": stats, "twin": twin, "ok": ok, "by_trip_id": by_id}, fh)
    doc = {"trips_stats": stats, "aggregates_over_matching_trips": agg, "regex_twin": twin, "rows_shown": len(rows),
           "rows_equal_engine_python": ok, "rows_by_trip_id": by_id}
    return rows, status, check, json.dumps(doc, ensure_ascii=False, default=str), data_label(df)
