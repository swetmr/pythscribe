"""The functions of the NYC taxi Streamlit demo.

Two groups:

* the three per-row functions of the server-side race (`fare_estimate`, `vowel_score`, `zone_key`), with the NumPy
  and Numba rewrites they are compared against;
* the three browser kernels (`fare_whatif`, `sgd_fit`, `dbscan`). Each is ordinary Python. The page compiles it to
  WebAssembly once and calls it in the tab; the server runs the SAME function, unchanged, as plain Python on Python
  lists for the "ordinary Streamlit" side. Same source, same order of operations, so the answers are identical.

The `Array[float64]` / `Array[int64]` annotations tell the compiler the element type. Annotations are never
evaluated in plain Python (`from __future__ import annotations`), so the plain-Python side needs no import for them.
Inside a kernel, array elements are read through `float(...)` / `int(...)` so every local has one type.
"""
from __future__ import annotations

import numpy as np

# --------------------------------------------------------------------------------------------- server-side race


def fare_estimate(row) -> float:
    """The TLC fare rules for one trip (a pandas row)."""
    miles = row["trip_distance"]
    minutes = row["duration_min"]
    hour = row["pickup_hour"]
    weekday = row["is_weekday"]
    rate_code = row["RatecodeID"]
    pickup = row["PULocationID"]

    if rate_code == 2.0:                 # JFK flat fare
        fare = 70.0
    else:
        speed = miles / (minutes / 60.0)
        if speed >= 12.0:
            fare = 3.0 + 3.5 * miles     # $0.70 per 1/5 mile
        else:
            fare = 3.0 + 0.7 * minutes   # $0.70 per minute
        if rate_code == 3.0:             # Newark
            fare += 20.0
    if hour >= 20 or hour < 6:
        fare += 1.0                      # overnight
    elif weekday == 1 and hour >= 16:
        fare += 2.5                      # weekday rush hour
    if pickup == 132 or pickup == 138:
        fare += 1.75                     # JFK / LaGuardia airport fee
    return fare


def vowel_score(zone: str) -> int:
    """A character-class score of a zone name: vowel +2, separator -1, anything else +1."""
    score = 0
    for c in zone:
        if c in "aeiouAEIOU":
            score += 2
        elif c == " " or c == "/" or c == "-":
            score -= 1
        else:
            score += 1
    return score


def zone_key(zone: str) -> str:
    """A short key for a zone name: the part before '/', letters only, first four letters of each word."""
    head = zone.split("/")[0]
    kept = "".join(c for c in head if c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ ")
    words = [w for w in kept.split(" ") if w != ""]
    return "-".join(w[:4] for w in words)


FARE_COLUMNS = ["trip_distance", "duration_min", "pickup_hour", "is_weekday", "RatecodeID", "PULocationID"]


def fare_numpy(df):
    """`fare_estimate` rewritten as whole-column NumPy expressions."""
    miles, minutes = df["trip_distance"].to_numpy(), df["duration_min"].to_numpy()
    hour, weekday = df["pickup_hour"].to_numpy(), df["is_weekday"].to_numpy()
    rate_code, pickup = df["RatecodeID"].to_numpy(), df["PULocationID"].to_numpy()
    speed = miles / (minutes / 60.0)
    metered = np.where(speed >= 12.0, 3.0 + 3.5 * miles, 3.0 + 0.7 * minutes)
    metered = np.where(rate_code == 3.0, metered + 20.0, metered)
    fare = np.where(rate_code == 2.0, 70.0, metered)
    night = (hour >= 20) | (hour < 6)
    fare = np.where(night, fare + 1.0, np.where((weekday == 1) & (hour >= 16), fare + 2.5, fare))
    return np.where((pickup == 132) | (pickup == 138), fare + 1.75, fare)


def vowel_score_numpy(names):
    """`vowel_score` rewritten as array operations over a fixed-width table of character codes."""
    text = names.to_numpy(dtype=str).astype("U")
    codes = text.view(np.uint32).reshape(len(text), text.dtype.itemsize // 4)   # 0 = padding after the name
    vowels = np.isin(codes, [ord(v) for v in "aeiouAEIOU"])
    separators = np.isin(codes, [ord(" "), ord("/"), ord("-")])
    other = (codes != 0) & ~vowels & ~separators
    return (2 * vowels.sum(axis=1) - separators.sum(axis=1) + other.sum(axis=1)).astype(np.int64)


def _fare_numba_py(miles, minutes, hour, weekday, rate_code, pickup):
    out = np.empty(len(miles))
    for i in range(len(miles)):
        if rate_code[i] == 2.0:
            fare = 70.0
        else:
            speed = miles[i] / (minutes[i] / 60.0)
            if speed >= 12.0:
                fare = 3.0 + 3.5 * miles[i]
            else:
                fare = 3.0 + 0.7 * minutes[i]
            if rate_code[i] == 3.0:
                fare += 20.0
        if hour[i] >= 20 or hour[i] < 6:
            fare += 1.0
        elif weekday[i] == 1 and hour[i] >= 16:
            fare += 2.5
        if pickup[i] == 132 or pickup[i] == 138:
            fare += 1.75
        out[i] = fare
    return out


def _vowel_score_numba_py(names):
    out = np.empty(len(names), dtype=np.int64)
    for i in range(len(names)):
        score = 0
        for c in names[i]:
            if c in "aeiouAEIOU":
                score += 2
            elif c == " " or c == "/" or c == "-":
                score -= 1
            else:
                score += 1
        out[i] = score
    return out


def numba_versions():
    """(fare_numba, vowel_score_numba) compiled lazily by Numba, or None when Numba is not installed."""
    try:
        import numba
    except ImportError:
        return None
    return numba.njit(_fare_numba_py), numba.njit(_vowel_score_numba_py)


# --------------------------------------------------------------------------------------------- browser kernels


def fare_whatif(miles: Array[float64], minutes: Array[float64], hour: Array[float64], weekday: Array[float64],
                rate_code: Array[float64], pickup: Array[float64], per_mile: float, per_minute: float,
                overnight: float, rush: float, airport: float, out: Array[float64], by_hour: Array[float64]) -> float:
    """The TLC fare rules with the five rates as parameters. Writes each trip's fare into `out` and the revenue per
    pickup hour into `by_hour` (24 slots); returns the total revenue. With the published rates (3.5, 0.7, 1.0, 2.5,
    1.75) every fare equals `fare_estimate`'s."""
    for h in range(24):
        by_hour[h] = 0.0
    total = 0.0
    for i in range(len(miles)):
        m = float(miles[i])
        t = float(minutes[i])
        hr = float(hour[i])
        rc = float(rate_code[i])
        if rc == 2.0:
            fare = 70.0
        else:
            speed = m / (t / 60.0)
            if speed >= 12.0:
                fare = 3.0 + per_mile * m
            else:
                fare = 3.0 + per_minute * t
            if rc == 3.0:
                fare += 20.0
        if hr >= 20.0 or hr < 6.0:
            fare += overnight
        elif float(weekday[i]) == 1.0 and hr >= 16.0:
            fare += rush
        p = float(pickup[i])
        if p == 132.0 or p == 138.0:
            fare += airport
        out[i] = fare
        k = int(hr)
        by_hour[k] = float(by_hour[k]) + fare
        total += fare
    return total


def sgd_fit(x: Array[float64], y: Array[float64], n: int, d: int, lr: float, epochs: int,
            w: Array[float64]) -> float:
    """Linear regression by plain stochastic gradient descent: rows in order, one update per row, `epochs` passes.
    `x` holds `n` rows of `d` standardized features, row after row; `w` gets the intercept then the `d` weights.
    Returns the mean squared error of the last pass (measured before each row's update)."""
    for j in range(d + 1):
        w[j] = 0.0
    loss = 0.0
    for e in range(epochs):
        loss = 0.0
        for i in range(n):
            base = i * d
            pred = float(w[0])
            for j in range(d):
                pred += float(w[j + 1]) * float(x[base + j])
            err = pred - float(y[i])
            loss += err * err
            step = lr * err
            w[0] = float(w[0]) - step
            for j in range(d):
                w[j + 1] = float(w[j + 1]) - step * float(x[base + j])
    return loss / n


def dbscan(px: Array[float64], py: Array[float64], eps: float, min_samples: int, labels: Array[int64],
           queue: Array[int64], nb: Array[int64]) -> int:
    """DBSCAN in 2-D (Euclidean). A point with at least `min_samples` points (itself included) within `eps` is a
    core point; clusters grow from core points; the rest is noise (-1). Writes each point's cluster into `labels`
    (0, 1, ... in the order clusters are found) and returns the number of clusters. `queue` and `nb` are scratch
    buffers of the same length as `px`. Every point's neighbours are found once, by a scan over all points."""
    n = len(px)
    eps2 = eps * eps
    for i in range(n):
        labels[i] = -2                   # not visited yet
    cluster = 0
    for i in range(n):
        if int(labels[i]) != -2:
            continue
        xi = float(px[i])
        yi = float(py[i])
        k = 0
        for j in range(n):
            dx = float(px[j]) - xi
            dy = float(py[j]) - yi
            if dx * dx + dy * dy <= eps2:
                nb[k] = j
                k += 1
        if k < min_samples:
            labels[i] = -1               # noise (may become a border point of a later cluster)
            continue
        labels[i] = cluster
        tail = 0
        for q in range(k):
            j = int(nb[q])
            lj = int(labels[j])
            if lj == -1:
                labels[j] = cluster
            elif lj == -2:
                labels[j] = cluster
                queue[tail] = j
                tail += 1
        head = 0
        while head < tail:
            p = int(queue[head])
            head += 1
            xp = float(px[p])
            yp = float(py[p])
            k = 0
            for j in range(n):
                dx = float(px[j]) - xp
                dy = float(py[j]) - yp
                if dx * dx + dy * dy <= eps2:
                    nb[k] = j
                    k += 1
            if k >= min_samples:
                for q in range(k):
                    j = int(nb[q])
                    lj = int(labels[j])
                    if lj == -1:
                        labels[j] = cluster
                    elif lj == -2:
                        labels[j] = cluster
                        queue[tail] = j
                        tail += 1
        cluster += 1
    return cluster


# The browser kernels: name -> (function, parameter types for the FFI shim, return type, indices written back)
BROWSER_KERNELS = {
    "fare_whatif": (fare_whatif, ["Array[float64]"] * 6 + ["float"] * 5 + ["Array[float64]", "Array[float64]"],
                    "float", [11, 12]),
    "sgd_fit": (sgd_fit, ["Array[float64]", "Array[float64]", "int", "int", "float", "int", "Array[float64]"],
                "float", [6]),
    "dbscan": (dbscan, ["Array[float64]", "Array[float64]", "float", "int", "Array[int64]", "Array[int64]",
                        "Array[int64]"], "int", [4]),
}
