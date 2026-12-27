"""Spine M3 perf (plans/PLAN_spine_M3.md §7): the K1 engine batch (`s.map(f, engine=wasm)`) vs the CPython loop
(`s.map(f)`) vs the per-element `@wasm` scalar path (`s.map(clean_scalar)`, one crossing per element), warm (the
engine module compiled once before timing). Median of --reps with a 95 % bootstrap CI; plus the per-batch boundary
timing the engine records (write / invoke / read / assemble), which prices a Tier-2 host.

  PYTHSCRIBE_PYTHS=<release pyths> python benchmarks/spine_m3/run.py [--reps 15]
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

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import kernels_bench as KB  # noqa: E402
from pythscribe import wasm  # noqa: E402


def timed(fn, reps):
    out = []
    for _ in range(reps):
        t0 = time.perf_counter()
        fn()
        out.append(time.perf_counter() - t0)
    return out


def ci(xs, n=2000):
    rng = random.Random(0)
    meds = sorted(statistics.median(rng.choices(xs, k=len(xs))) for _ in range(n))
    return meds[int(0.025 * n)], meds[int(0.975 * n)]


def row(label, xs, nrows):
    m = statistics.median(xs)
    lo, hi = ci(xs)
    return {"leg": label, "rows": nrows, "median_s": m, "ci95": [lo, hi], "ns_per_row": m / nrows * 1e9}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=15)
    a = ap.parse_args()
    out = []
    rng = np.random.default_rng(0)
    for n in (10_000, 1_000_000):
        s = pd.Series(rng.normal(size=n))
        s[::97] = np.nan
        s.map(KB.clean, engine=wasm)  # warm: compile once
        assert s.map(KB.clean, engine=wasm).equals(s.map(KB.clean))
        out.append(row("engine batch  s.map(f, engine=wasm)", timed(lambda: s.map(KB.clean, engine=wasm), a.reps), n))
        out.append(row("CPython loop  s.map(f)", timed(lambda: s.map(KB.clean), max(3, a.reps // 3)), n))
        if n <= 10_000:
            KB.clean_scalar(1.0)  # compile-on-first-call of the scalar artifact
            out.append(row("@wasm scalar  s.map(clean_scalar) (1 crossing / row)",
                           timed(lambda: s.map(KB.clean_scalar), max(3, a.reps // 3)), n))
        u = wasm(KB.clean)
        u(s)
        out.append({"leg": "engine boundary timing (last call)", "rows": n, **{k: v for k, v in u.last_timing.items()}})
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
