"""Per-entry cost of `engine=wasm` on string columns: the same K1 kernel on pandas `str`, pandas `string[pyarrow]` and
polars `String` (`pl.col(c).map_batches(wasm(f), return_dtype=...)`), against each library's own per-row path
(`s.map(f)` / `map_elements(f)`), plus a numeric control (`scale` on float64 / Float64).

Warm (each engine module compiled before timing), median of --reps per leg, legs interleaved round-robin so that
machine drift spreads over every leg alike. `--aa` adds an A/A leg: the polars `same_text` leg measured a second,
independent time; the relative gap between the two medians is the harness's own spread.

  PYTHSCRIBE_PYTHS=<release pyths> python benchmarks/str_entry/run.py [--rows 50000] [--reps 15] [--aa] [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import sys
import time
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
warnings.filterwarnings("ignore")
os.environ.pop("PYTHSCRIBE_NO_JIT", None)

import pandas as pd  # noqa: E402
import polars as pl  # noqa: E402

import kernels_bench as KB  # noqa: E402
from pythscribe import wasm  # noqa: E402

_PL = {str: pl.String, bool: pl.Boolean, float: pl.Float64}


def phones(n: int, rng: random.Random) -> list:
    forms = ("({a}) {b}-{c}", " {a}.{b}.{c} ", "{a}-{b}-{c}", "+1 {a} {b} {c}", "{a}{b}{c}", "call {a}-{b}")
    return [rng.choice(forms).format(a=rng.randint(100, 999), b=rng.randint(100, 999), c=rng.randint(1000, 9999))
            for _ in range(n)]


def cards(n: int, rng: random.Random) -> list:
    return ["".join(str(rng.randint(0, 9)) for _ in range(16)) for _ in range(n)]


def legs(rows: int) -> list:
    rng = random.Random(12345)
    data = {"phones": phones(rows, rng), "cards": cards(rows, rng),
            "floats": [rng.uniform(-1e3, 1e3) for _ in range(rows)]}
    out = []
    for fn, src, ret in ((KB.same_text, "phones", str), (KB.clean_phone, "phones", str), (KB.luhn_ok, "cards", bool),
                         (KB.scale, "floats", float)):
        u = wasm(fn, fallback="raise")
        vals = data[src]
        stores = (("pandas float64", "float64"),) if ret is float and src == "floats" else \
            (("pandas str", "str"), ("pandas string[pyarrow]", "string[pyarrow]"))
        for label, dt in stores:
            s = pd.Series(vals, dtype=dt, name="x")
            out.append((fn.__name__, label, u, (lambda s=s, u=u: s.map(u, engine=wasm)),
                        (lambda s=s, fn=fn: s.map(fn))))
        ps = pl.Series("x", vals)
        df = ps.to_frame()
        rd = _PL[ret]
        out.append((fn.__name__, "polars", u,
                    (lambda df=df, u=u, rd=rd: df.select(pl.col("x").map_batches(u, return_dtype=rd))),
                    (lambda ps=ps, fn=fn, rd=rd: ps.map_elements(fn, return_dtype=rd))))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=50_000)
    ap.add_argument("--reps", type=int, default=15)
    ap.add_argument("--warm", type=int, default=2)
    ap.add_argument("--aa", action="store_true")
    ap.add_argument("--only", default="", help="comma-separated kernel names")
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    L = legs(a.rows)
    if a.only:
        keep = set(a.only.split(","))
        L = [x for x in L if x[0] in keep]
    if a.aa:
        L += [(k + " (A/A)", st, u, e, p) for k, st, u, e, p in L if k == "same_text" and st == "polars"]
    for _, _, u, e, p in L:
        for _ in range(a.warm):
            e()
            p()
    times = {i: ([], []) for i in range(len(L))}
    for _ in range(a.reps):
        for i, (_, _, u, e, p) in enumerate(L):
            c0 = u.batch_crossings
            t0 = time.perf_counter()
            e()
            t1 = time.perf_counter()
            p()
            t2 = time.perf_counter()
            if u.batch_crossings == c0 or u.fallbacks:
                raise SystemExit(f"leg {L[i][0]} / {L[i][1]}: the compiled path did not run")
            times[i][0].append(t1 - t0)
            times[i][1].append(t2 - t1)
    res = []
    for i, (k, st, u, _, _) in enumerate(L):
        e, p = times[i]
        me, mp = statistics.median(e), statistics.median(p)
        res.append({"kernel": k, "storage": st, "rows": a.rows, "reps": a.reps,
                    "engine_us_per_row": me / a.rows * 1e6, "python_us_per_row": mp / a.rows * 1e6,
                    "speedup": mp / me, "engine_min_us_per_row": min(e) / a.rows * 1e6})
    print(f"{'kernel':<18}{'storage':<26}{'engine us/row':>14}{'python us/row':>15}{'speedup':>9}")
    for r in res:
        print(f"{r['kernel']:<18}{r['storage']:<26}{r['engine_us_per_row']:>14.3f}{r['python_us_per_row']:>15.3f}"
              f"{r['speedup']:>8.2f}x")
    aa = [r for r in res if r["kernel"].endswith("(A/A)")]
    if aa:
        base = next(r for r in res if r["kernel"] == "same_text" and r["storage"] == "polars")
        gap = abs(aa[0]["engine_us_per_row"] - base["engine_us_per_row"]) / base["engine_us_per_row"]
        print(f"A/A spread (polars same_text, two independent legs): {gap * 100:.1f}%")
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
