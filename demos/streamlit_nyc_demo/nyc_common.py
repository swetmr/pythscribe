"""Data loading and kernel building shared by `app.py` and `check_kernels.py`.

The data is the NYC Taxi & Limousine Commission's January 2023 yellow-taxi trip records and its taxi-zone lookup
table (https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page). Both files are downloaded once into the user's
cache directory and checked against the SHA-256 digests below before they are read.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import inspect
import os
import tempfile
import textwrap
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

import nyc_kernels

FILES = {
    "yellow_tripdata_2023-01.parquet": (
        "https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_2023-01.parquet",
        "32df6f67578fa86c484a6b5ef23a5281992ff085521082340b0f9e5889e9a572"),
    "taxi_zone_lookup.csv": (
        "https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv",
        "1a99e105092230f8620f301edcca7f80d3080642ff404d28ed957d3fa222c8ed"),
}
CLUSTER_ROWS = 10_000
FARE_INPUTS = ("miles", "minutes", "hour", "weekday", "rate_code", "pickup")
# Column-major wire format. Keep uint16 columns first for naturally aligned typed-array views.
TRIP_WIRE = (("miles", "<u2", 100), ("minutes", "<u2", 60), ("actual", "<u2", 100), ("pickup", "<u2", 1),
             ("hour", "u1", 1), ("weekday", "u1", 1), ("rate_code", "u1", 1))


def cache_dir() -> Path:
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


def fetch(name: str) -> Path:
    """The cached file, downloaded on first use; refused if its SHA-256 differs from the pinned digest."""
    url, digest = FILES[name]
    path = cache_dir() / name
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        with urllib.request.urlopen(url, timeout=300) as resp, open(tmp, "wb") as out:
            while block := resp.read(1 << 20):
                out.write(block)
        tmp.replace(path)
    got = sha256_of(path)
    if got != digest:
        raise RuntimeError(f"{name}: SHA-256 {got} differs from the pinned {digest}; delete the file to re-download")
    return path


def load_trips() -> tuple[pd.DataFrame, dict]:
    """All eligible trips in seeded random order; no million-row cap."""
    raw = pd.read_parquet(fetch("yellow_tripdata_2023-01.parquet"))
    zones = pd.read_csv(fetch("taxi_zone_lookup.csv"))

    minutes = (raw["tpep_dropoff_datetime"] - raw["tpep_pickup_datetime"]).dt.total_seconds() / 60.0
    ok = (raw["fare_amount"] > 0) & (raw["trip_distance"] > 0) & (raw["trip_distance"] < 100) \
        & (minutes >= 1) & (minutes <= 180) & raw["RatecodeID"].notna()

    trips = raw[ok].sample(frac=1, random_state=0)
    trips["duration_min"] = minutes.loc[trips.index].to_numpy()
    trips["pickup_hour"] = trips["tpep_pickup_datetime"].dt.hour.astype("int64")
    trips["is_weekday"] = (trips["tpep_pickup_datetime"].dt.dayofweek < 5).astype("int64")
    names = zones.set_index("LocationID")["Zone"].fillna("Unknown")
    trips["pickup_zone"] = trips["PULocationID"].map(names).fillna("Unknown").astype("str")
    keep = nyc_kernels.FARE_COLUMNS + ["pickup_zone", "fare_amount"]
    return trips[keep].reset_index(drop=True), {
        "file_rows": len(raw), "ordinary": len(trips), "sampled": len(trips),
    }


# --------------------------------------------------------------------------------------------- browser inputs


def fare_columns(trips: pd.DataFrame, n: int) -> dict[str, np.ndarray]:
    """The first `n` trips as float64 columns."""
    t = trips.iloc[:n]
    return {"miles": t["trip_distance"].to_numpy(np.float64), "minutes": t["duration_min"].to_numpy(np.float64),
            "hour": t["pickup_hour"].to_numpy(np.float64), "weekday": t["is_weekday"].to_numpy(np.float64),
            "rate_code": t["RatecodeID"].to_numpy(np.float64), "pickup": t["PULocationID"].to_numpy(np.float64),
            "actual": t["fare_amount"].to_numpy(np.float64)}


def pack_trips(cols: dict[str, np.ndarray]) -> bytes:
    """Gzip the exact cents, seconds, and integer columns consumed by both browser tabs."""
    chunks = []
    for name, dtype, scale in TRIP_WIRE:
        original = cols[name]
        integer = np.rint(original * scale).astype(dtype)
        if not np.array_equal((integer.astype(np.float64) / scale).view(np.uint64), original.view(np.uint64)):
            raise ValueError(f"Trip column {name} cannot be encoded exactly")
        chunks.append(integer.tobytes())
    return gzip.compress(b"".join(chunks), compresslevel=1, mtime=0)


FEATURES = ["distance (mi)", "duration (min)", "pickup hour", "weekday (1/0)", "airport pickup (1/0)"]


def regression_data(trips: pd.DataFrame, n: int, train_share: float = 0.8) -> dict:
    """Features and target for the fare predictor: the first `n` trips, the first `train_share` of them for training,
    the rest held out. Features are standardized with the training rows' mean and standard deviation (NumPy, once,
    on the server), so the browser kernel and plain Python train on the very same numbers."""
    t = trips.iloc[:n]
    raw = np.column_stack([t["trip_distance"].to_numpy(np.float64), t["duration_min"].to_numpy(np.float64),
                           t["pickup_hour"].to_numpy(np.float64), t["is_weekday"].to_numpy(np.float64),
                           t["PULocationID"].isin([132, 138]).to_numpy(np.float64)])
    y = t["fare_amount"].to_numpy(np.float64)
    n_train = int(n * train_share)
    mu = raw[:n_train].mean(axis=0)
    sd = raw[:n_train].std(axis=0)
    z = (raw - mu) / sd
    return {"x_train": np.ascontiguousarray(z[:n_train]).ravel(), "y_train": y[:n_train],
            "x_test": np.ascontiguousarray(z[n_train:]).ravel(), "y_test": y[n_train:],
            "mu": mu, "sd": sd, "d": raw.shape[1], "n_train": n_train, "n_test": n - n_train}


def original_units(w: list[float] | np.ndarray, mu: np.ndarray, sd: np.ndarray) -> tuple[float, list[float]]:
    """(intercept, weights) of a model on standardized features, expressed on the raw features."""
    w = np.asarray(w, dtype=np.float64)
    coef = w[1:] / sd
    return float(w[0] - (coef * mu).sum()), coef.tolist()


def r2(pred: np.ndarray, y: np.ndarray) -> float:
    return float(1.0 - ((y - pred) ** 2).sum() / ((y - y.mean()) ** 2).sum())


def cluster_points(trips: pd.DataFrame, n: int) -> dict[str, np.ndarray]:
    """`n` trips as 2-D points: log trip distance and log fare, each standardized. The JFK flat fare, the short
    city hops and the long metered rides form separate dense regions."""
    t = trips.iloc[:n]
    lx = np.log(t["trip_distance"].to_numpy(np.float64))
    ly = np.log(t["fare_amount"].to_numpy(np.float64))
    return {"px": (lx - lx.mean()) / lx.std(), "py": (ly - ly.mean()) / ly.std(),
            "miles": t["trip_distance"].to_numpy(np.float64), "fare": t["fare_amount"].to_numpy(np.float64)}


# --------------------------------------------------------------------------------------------- kernel building


def kernel_source(fn) -> str:
    return textwrap.dedent(inspect.getsource(fn)).rstrip() + "\n"


def build_browser_kernels(out_dir: Path | None = None) -> dict:
    """Compile each browser kernel (its own source, unchanged) to WebAssembly with the `pyths` compiler.
    The artifacts go to a temporary directory, never into the repository. Returns name -> {wasm, bytes, source,
    seconds} with the module bytes base64-encoded."""
    import time

    from pythscribe.build import build_kernel

    out_dir = Path(out_dir or tempfile.mkdtemp(prefix="pythscribe-streamlit-nyc-"))
    result = {}
    for name, (fn, _types, _ret, _back) in nyc_kernels.BROWSER_KERNELS.items():
        src = kernel_source(fn)
        start = time.perf_counter()
        info = build_kernel(out_dir / f"{name}_src.py", name, "@wasm\n" + src, quiet=True)
        data = info.wasm.read_bytes()
        result[name] = {"wasm_b64": base64.b64encode(data).decode("ascii"), "bytes": len(data), "source": src,
                        "seconds": time.perf_counter() - start, "path": str(info.wasm)}
    return result


def shim_path() -> Path:
    import importlib.util

    return Path(importlib.util.find_spec("pythscribe").origin).parent / "ffi" / "list_buffer.mjs"
