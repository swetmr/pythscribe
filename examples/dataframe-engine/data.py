"""The ONE dataset of the demos: NYC TLC Yellow Taxi trip records, plus a SYNTHETIC messy phone column.

Every notebook and app in this folder loads its data here, so the engines and kernels all run on the same rows:

    from data import load_trips
    df = load_trips(10_000_000)                  # the first 10M trips of 2023, plus `rider_phone`
    df = load_trips(1_000, columns=["fare_amount", "rider_phone"])

**The trips** are the NYC Taxi & Limousine Commission's Yellow Taxi trip records
(https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page), read from the TLC's own monthly Parquet files
(`https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_YYYY-MM.parquet`). The data is the TLC's, published
under the City of New York's open-data terms of use (https://www.nyc.gov/home/terms-of-use.page); it is never
committed here. `load_trips` downloads the months it needs (2023 for up to 38M rows; 2021 to 2023 for 100M) into the
user's cache directory, checks each file against `data_manifest.json` (url, sha256, rows) before reading it, and takes
the first `n` rows in a fixed order: month by month, each file in its own row order. The columns are normalised to one
schema (`SCHEMA`), since the published files differ in integer widths and in the spelling of `airport_fee`.

**`rider_phone` is SYNTHETIC.** The TLC records carry no rider data. The column is generated, seeded, beside the trips:
about ten messy formats of a ten-digit North-American number (spaces, dashes, dots, parentheses, `+1` / `001` / `1`
prefixes, a lowercase `x` extension, padding), about 2% `None` and about 1% invalid entries. The same seed gives the
same column, and the first `n` rows of a longer load are the rows of a shorter one.

**The synthetic substitute** (`source="synthetic"`): a seeded, schema-faithful synthetic trips table with the same
columns, dtypes and missing-value pattern (the TLC's `payment_type` 0 rows carry missing passenger counts, rate codes,
flags and surcharges), for a machine that cannot reach the TLC source. It is never used silently: it is chosen only by
`source="synthetic"`, and the frame says so in `df.attrs["trips_source"]` (`source_label(df)`). Its values are
generated, not observed: they demonstrate the engines and kernels, not the city's taxi trips.

    python data.py --pin [--months 2023-01 ...]   # download, then write each file's sha256 and row count to the manifest
    python data.py --check                        # verify every cached file against the manifest
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "data_manifest.json"
URL = "https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_{month}.parquet"
SEED = 20261128
CHUNK = 1_000_000  # the synthetic generators work in chunks of this many rows, each seeded from (SEED, chunk index)

# The normalised schema of the TLC Yellow Taxi records (the 2021-2023 files; `Airport_fee` is spelled `airport_fee`).
SCHEMA: dict[str, str] = {
    "VendorID": "int64",
    "tpep_pickup_datetime": "datetime64[us]",
    "tpep_dropoff_datetime": "datetime64[us]",
    "passenger_count": "float64",
    "trip_distance": "float64",
    "RatecodeID": "float64",
    "store_and_fwd_flag": "str",
    "PULocationID": "int64",
    "DOLocationID": "int64",
    "payment_type": "int64",
    "fare_amount": "float64",
    "extra": "float64",
    "mta_tax": "float64",
    "tip_amount": "float64",
    "tolls_amount": "float64",
    "improvement_surcharge": "float64",
    "total_amount": "float64",
    "congestion_surcharge": "float64",
    "airport_fee": "float64",
}
PHONE = "rider_phone"
TRIP_ID = "trip_id"  # the row id every demo joins its results by: the row's position in the fixed load order
SOURCES = ("tlc", "synthetic")


class TripsUnavailable(RuntimeError):
    """The TLC files could not be fetched or verified. Nothing is substituted: pass `source="synthetic"` to use the
    labelled synthetic substitute instead."""


# ------------------------------------------------------------------------------------------------ the phone column
# Ten formats of one ten-digit number (area, exchange, line); `x` is the only extension marker, lowercase.
_FORMATS = (
    "{a}{e}{l}",
    "{a}-{e}-{l}",
    "{a}.{e}.{l}",
    "({a}) {e}-{l}",
    "{a} {e} {l}",
    "+1 {a} {e} {l}",
    "+1-{a}-{e}-{l}",
    "001 {a} {e} {l}",
    "{a}-{e}-{l} x{x}",
    "  1 ({a}) {e}.{l} ",
)
# Invalid entries: too few or too many digits, letters, an empty string.
_INVALID = (
    "{a}-{e}-{s}",
    "{a}-{e}-{l}{d}",
    "n/a",
    "",
    "call {a}",
    "{a}-{e}-ABCD",
)


def synthetic_phones(n: int, seed: int = SEED) -> list[str | None]:
    """`rider_phone`, SYNTHETIC: `n` messy phone strings, about 2% None and 1% invalid; prefix-stable in `n`."""
    out: list[str | None] = []
    for k in range(0, n, CHUNK):
        m = min(CHUNK, n - k)
        # every chunk draws CHUNK values and keeps the first m, so a shorter load is a prefix of a longer one
        r = np.random.default_rng([seed, 1, k // CHUNK])
        a = r.integers(200, 1000, CHUNK)[:m]
        e = r.integers(200, 1000, CHUNK)[:m]
        ln = r.integers(0, 10000, CHUNK)[:m]
        fmt = r.integers(0, len(_FORMATS), CHUNK)[:m]
        bad = r.integers(0, len(_INVALID), CHUNK)[:m]
        x = r.integers(1, 1000, CHUNK)[:m]
        u = r.random(CHUNK)[:m]
        fs, bs = _FORMATS, _INVALID
        for i in range(m):
            if u[i] < 0.02:
                out.append(None)
                continue
            f = bs[bad[i]] if u[i] < 0.03 else fs[fmt[i]]
            l4 = f"{ln[i]:04d}"
            out.append(f.format(a=a[i], e=e[i], l=l4, x=x[i], s=l4[:3], d=x[i] % 10))
        if len(out) > n:
            del out[n:]
    return out


# ----------------------------------------------------------------------------------------- the synthetic substitute
def _synthetic_chunk(k: int, m: int, seed: int) -> dict[str, np.ndarray]:
    """Rows [k*CHUNK, k*CHUNK + m) of the synthetic substitute: every SCHEMA column, from (seed, 0, k). Called with
    m = CHUNK and sliced, so a shorter load is a prefix of a longer one."""
    r = np.random.default_rng([seed, 0, k])
    year_us = 365 * 86_400 * 1_000_000
    base = np.datetime64("2023-01-01T00:00:00", "us").astype("int64")
    # pickups advance through 2023 in file order (the TLC files are roughly ordered by pickup), with jitter
    pos = (k * CHUNK + np.arange(m)) / 40_000_000
    pickup = base + (pos * year_us).astype("int64") + r.integers(-3_600_000_000, 3_600_000_000, m)
    minutes = np.clip(r.lognormal(2.5, 0.6, m), 0.5, 240.0)
    dropoff = pickup + (minutes * 60_000_000).astype("int64")
    dist = np.round(np.clip(minutes * r.uniform(0.08, 0.35, m), 0.0, 120.0), 2)
    pay = r.choice(np.array([0, 1, 2, 3, 4]), m, p=[0.03, 0.78, 0.16, 0.01, 0.02])
    fare = np.round(3.0 + 2.5 * dist + 0.5 * minutes + r.normal(0.0, 1.0, m), 1)
    refund = r.random(m) < 0.006  # refunds and corrections: negative amounts, as in the TLC files
    fare = np.where(refund, -np.abs(fare), fare)
    tip = np.where(pay == 1, np.round(np.clip(fare, 0.0, None) * r.choice([0.0, 0.15, 0.2, 0.25, 0.3], m)
                                      + r.normal(0.0, 0.3, m).clip(0.0), 2), 0.0)
    extra = r.choice(np.array([0.0, 1.0, 2.5, 5.0]), m)
    mta = np.where(refund, -0.5, 0.5)
    tolls = np.where(r.random(m) < 0.07, 6.94, 0.0)
    surcharge = np.where(refund, -1.0, 1.0)
    unknown = pay == 0  # the TLC's payment_type 0 rows: the dispatch fields are missing
    nan = np.full(m, np.nan)
    passengers = np.where(unknown, nan, r.choice(np.array([0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]), m,
                                                 p=[0.02, 0.73, 0.15, 0.04, 0.02, 0.02, 0.02]))
    ratecode = np.where(unknown, nan, r.choice(np.array([1.0, 2.0, 3.0, 4.0, 5.0, 99.0]), m,
                                               p=[0.94, 0.04, 0.004, 0.002, 0.01, 0.004]))
    congestion = np.where(unknown, nan, np.where(r.random(m) < 0.9, 2.5, 0.0))
    airport = np.where(unknown, nan, np.where(r.random(m) < 0.08, 1.75, 0.0))
    flag = np.where(unknown, None, np.where(r.random(m) < 0.005, "Y", "N")).astype(object)
    total = np.round(fare + extra + mta + tip + tolls + surcharge + np.nan_to_num(congestion)
                     + np.nan_to_num(airport), 2)
    return {
        "VendorID": r.choice(np.array([1, 2]), m, p=[0.27, 0.73]),
        "tpep_pickup_datetime": pickup.astype("datetime64[us]"),
        "tpep_dropoff_datetime": dropoff.astype("datetime64[us]"),
        "passenger_count": passengers,
        "trip_distance": dist,
        "RatecodeID": ratecode,
        "store_and_fwd_flag": flag,
        "PULocationID": r.integers(1, 266, m),
        "DOLocationID": r.integers(1, 266, m),
        "payment_type": pay.astype("int64"),
        "fare_amount": fare,
        "extra": extra,
        "mta_tax": mta,
        "tip_amount": tip,
        "tolls_amount": tolls,
        "improvement_surcharge": surcharge,
        "total_amount": total,
        "congestion_surcharge": congestion,
        "airport_fee": airport,
    }


def _synthetic_trips(n: int, columns: list[str], seed: int) -> pd.DataFrame:
    # each column is allocated once and filled chunk by chunk, so a 100M-row load holds one copy of its columns
    out: dict[str, np.ndarray] = {}
    for k in range(0, n, CHUNK):
        m = min(CHUNK, n - k)
        chunk = {c: v[:m] for c, v in _synthetic_chunk(k // CHUNK, CHUNK, seed).items()}
        for c in columns:
            if c not in out:
                out[c] = np.empty(n, dtype=chunk[c].dtype)
            out[c][k:k + len(chunk[c])] = chunk[c]
        del chunk
    return pd.DataFrame({c: _typed(out.pop(c) if n else np.array([]), c) for c in columns})


def _typed(a, col: str) -> pd.Series:
    t = SCHEMA[col]
    if t == "str":
        return pd.Series(a, dtype="str", name=col)
    return pd.Series(a, name=col).astype(t)


# ------------------------------------------------------------------------------------------------- the TLC files
def months_for(n: int) -> list[str]:
    """The months to read, in order, for `n` rows: from the manifest's row counts when pinned, else 2023 (n <= 38M)
    or 2021 to 2023."""
    man = read_manifest()
    order = [f["month"] for f in man["files"]]
    if all(f.get("rows") for f in man["files"]):
        rows = {f["month"]: f["rows"] for f in man["files"]}
        start = order.index("2023-01") if n <= sum(rows[m] for m in order if m.startswith("2023")) else 0
        out, total = [], 0
        for mth in order[start:]:
            out.append(mth)
            total += rows[mth]
            if total >= n:
                return out
        raise TripsUnavailable(f"the manifest's months hold {total} rows; {n} were asked for")
    return [m for m in order if m.startswith("2023")] if n <= 38_000_000 else order


def tlc_pinned(n: int) -> tuple[bool, str]:
    """(True, "") when every month the first `n` TLC rows need is pinned in the manifest (sha256 and rows), else
    (False, why): `load_trips(n, source="tlc")` would refuse, so a notebook can say so instead of failing."""
    man = {f["month"]: f for f in read_manifest()["files"]}
    total, need = 0, []
    for month in months_for(n):
        f = man[month]
        if not (f.get("sha256") and f.get("rows")):
            return False, (f"{MANIFEST.name} pins {total:,} rows ({need[0]} to {need[-1]})" if need else
                           f"{MANIFEST.name} does not pin {month}") + f"; {n:,} rows need {month} too"
        need.append(month)
        total += f["rows"]
        if total >= n:
            return True, ""
    return False, f"the manifest's months hold {total:,} rows; {n:,} were asked for"


def read_manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def cache_root(cache_dir: str | os.PathLike | None = None) -> Path:
    if cache_dir is not None:
        return Path(cache_dir)
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "pythscribe-demos" / "tlc"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch(month: str, cache_dir=None, *, verify: bool = True) -> Path:
    """The cached, verified file of one month (downloaded on first use)."""
    entry = next((f for f in read_manifest()["files"] if f["month"] == month), None)
    if entry is None:
        raise TripsUnavailable(f"{month} is not in {MANIFEST.name}")
    path = cache_root(cache_dir) / f"yellow_tripdata_{month}.parquet"
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        try:
            with urllib.request.urlopen(entry["url"], timeout=120) as resp, open(tmp, "wb") as out:
                while block := resp.read(1 << 20):
                    out.write(block)
        except OSError as e:
            tmp.unlink(missing_ok=True)
            raise TripsUnavailable(f"cannot download {entry['url']}: {e}. Nothing is substituted; "
                                   f'load_trips(..., source="synthetic") uses the labelled synthetic table') from None
        tmp.replace(path)
    if verify:
        if not entry.get("sha256"):
            raise TripsUnavailable(f"{MANIFEST.name} has no sha256 for {month}: pin it with `python data.py --pin`")
        got = sha256_of(path)
        if got != entry["sha256"]:
            raise TripsUnavailable(f"{path.name}: sha256 {got} differs from the manifest's {entry['sha256']}")
    return path


def _normalise(t, columns: list[str]) -> pd.DataFrame:
    names = {c.lower(): c for c in t.column_names}
    df = t.select([names[c.lower()] for c in columns]).to_pandas()
    df.columns = columns
    return pd.DataFrame({c: _typed(df[c].to_numpy(), c) for c in columns})


def _tlc_trips(n: int, columns: list[str], cache_dir) -> tuple[pd.DataFrame, list[str]]:
    import pyarrow.parquet as pq

    man = {f["month"]: f for f in read_manifest()["files"]}
    parts, total, used = [], 0, []
    for month in months_for(n):
        f = pq.ParquetFile(fetch(month, cache_dir))
        if f.metadata.num_rows != man[month]["rows"]:
            raise TripsUnavailable(f"{month}: {f.metadata.num_rows} rows, the manifest says {man[month]['rows']}")
        want = n - total
        file_cols = {c.lower(): c for c in f.schema_arrow.names}
        t = f.read(columns=[file_cols[c.lower()] for c in columns]).slice(0, want)
        parts.append(_normalise(t, columns))
        total += t.num_rows
        used.append(month)
        if total >= n:
            break
    if total < n:
        raise TripsUnavailable(f"the months read hold {total} rows; {n} were asked for")
    return pd.concat(parts, ignore_index=True), used


# ------------------------------------------------------------------------------------------------- the one loader
def load_trips(n: int = 10_000_000, *, cache_dir: str | os.PathLike | None = None, columns: list[str] | None = None,
               source: str = "tlc", seed: int = SEED) -> pd.DataFrame:
    """The first `n` trips (normalised to SCHEMA) plus the SYNTHETIC `rider_phone` column, in a fixed order.

    `columns` selects a subset (SCHEMA names and/or `rider_phone`; default all). The first column is always
    `trip_id` (int64, 0 to n-1: the row's position in the load order), the id the demos align every result by. `source="tlc"` reads the TLC files,
    checked against the manifest, and raises `TripsUnavailable` if they cannot be fetched or verified;
    `source="synthetic"` builds the seeded synthetic substitute. `df.attrs["trips_source"]` names which one it is.
    """
    if source not in SOURCES:
        raise ValueError(f"source must be one of {SOURCES}, not {source!r}")
    cols = list(SCHEMA) + [PHONE] if columns is None else [c for c in columns if c != TRIP_ID]
    unknown = [c for c in cols if c not in SCHEMA and c != PHONE]
    if unknown:
        raise KeyError(f"unknown columns {unknown}; the columns are {list(SCHEMA) + [PHONE]}")
    trip_cols = [c for c in cols if c != PHONE]
    if source == "tlc":
        df, used = _tlc_trips(n, trip_cols, cache_dir) if trip_cols else (pd.DataFrame(index=range(n)), [])
        label = f"NYC TLC Yellow Taxi trip records ({used[0]} to {used[-1]})" if used else "NYC TLC (no trip column)"
    else:
        df = _synthetic_trips(n, trip_cols, seed) if trip_cols else pd.DataFrame(index=range(n))
        label = (f"SYNTHETIC SUBSTITUTE for the NYC TLC Yellow Taxi records: seeded (seed {seed}), schema-faithful, "
                 "generated values (the TLC source was not used)")
    if PHONE in cols:
        df[PHONE] = pd.Series(synthetic_phones(n, seed), dtype="str")
    df[TRIP_ID] = np.arange(n, dtype="int64")
    df = df[[TRIP_ID] + cols]
    df.attrs["trips_source"] = label
    df.attrs["rider_phone"] = f"SYNTHETIC (seeded, seed {seed}): not part of the TLC records"
    return df


def source_label(df: pd.DataFrame) -> str:
    return df.attrs.get("trips_source", "unknown")


def _main(argv: list[str]) -> int:
    if "--pin" in argv:
        man = read_manifest()
        want = argv[argv.index("--months") + 1:] if "--months" in argv else [f["month"] for f in man["files"]]
        import pyarrow.parquet as pq

        for f in man["files"]:
            if f["month"] in want:
                p = fetch(f["month"], verify=False)
                f["sha256"], f["rows"] = sha256_of(p), pq.ParquetFile(p).metadata.num_rows
                print(f"{f['month']}: {f['rows']} rows, sha256 {f['sha256']}")
        MANIFEST.write_text(json.dumps(man, indent=1) + "\n", encoding="utf-8")
        return 0
    if "--check" in argv:
        bad = 0
        for f in read_manifest()["files"]:
            p = cache_root() / f"yellow_tripdata_{f['month']}.parquet"
            if p.is_file():
                ok = f.get("sha256") and sha256_of(p) == f["sha256"]
                bad += not ok
                print(f"{f['month']}: {'ok' if ok else 'MISMATCH'}")
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
