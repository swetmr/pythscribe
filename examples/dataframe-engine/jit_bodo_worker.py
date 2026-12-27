"""The Bodo arm of `jit_comparison.ipynb`, run in its own environment (`envs/jit_bodo.txt`).

Bodo 2026.8 requires numba >= 0.62, so it cannot share the notebook's environment (numba 0.61.0). The notebook writes
the input columns to a Parquet file and runs this script with the Bodo environment's Python:

    python jit_bodo_worker.py <inputs.parquet> <out dir> <kernel> <mode: check | time>

For each call it wraps the same pandas operation the CPython oracle runs (`df.apply(f, axis=1)` for a row kernel,
`s.map(f)` for an element kernel) in `bodo.jit(spawn=False)`, calls it twice (the first call compiles) and writes
`<out dir>/<kernel>.json` (the Bodo, numba and pandas versions of THIS process, the two call times, or the refusal's
type and message) and, in `check` mode, the result column as `<out dir>/<kernel>.parquet`.

`KERNELS` (kernel -> shape, input columns) is also the notebook's table of the kernels and their columns.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

KERNELS: dict[str, tuple[str, list[str]]] = {
    "tip_pct": ("row", ["tip_amount", "fare_amount"]),
    "trip_minutes": ("row", ["pickup_us", "dropoff_us"]),
    "fare_months": ("element", ["fare_amount"]),
    "clean_phone_s": ("element", ["rider_phone"]),
    "clean_phone_re": ("element", ["rider_phone"]),
}


def main(argv: list[str]) -> int:
    inputs, out_dir, kernel, mode = argv
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import bodo
    import numba
    import pandas as pd
    import pyarrow

    import kernels

    shape, cols = KERNELS[kernel]
    fn = getattr(kernels, kernel)
    df = pd.read_parquet(inputs, columns=cols)
    if shape == "row":
        def op(d):
            return d.apply(fn, axis=1)
        arg = df
    else:
        def op(s):
            return s.map(fn)
        arg = df[cols[0]]
    rec = {"engine_version": {"bodo": bodo.__version__, "numba": numba.__version__, "pandas": pd.__version__,
                              "pyarrow": pyarrow.__version__, "python": sys.version.split()[0]}}
    jitted = bodo.jit(spawn=False)(op)
    t0 = time.perf_counter()
    try:
        res = jitted(arg)
    except Exception as e:  # a compile refusal or an error while running: the notebook classifies it
        rec.update(error_type=f"{type(e).__module__}.{type(e).__name__}", error_message=str(e),
                   first_call_s=time.perf_counter() - t0)
    else:
        rec["first_call_s"] = time.perf_counter() - t0
        t0 = time.perf_counter()
        res = jitted(arg)
        rec["warm_call_s"] = time.perf_counter() - t0
        rec["dtype"] = str(res.dtype)
        if mode == "check":
            pd.DataFrame({"result": res}).to_parquet(Path(out_dir) / f"{kernel}.parquet")
    (Path(out_dir) / f"{kernel}.json").write_text(json.dumps(rec), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
