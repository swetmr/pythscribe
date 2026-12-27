"""Per-row cost of `engine=wasm` on the pandas string entries, for every pandas string storage, before and after a
change: the same three K1 kernels (`kernels_bench.py`) through `Series.map(engine=wasm)` on pandas `str` (pyarrow
storage), `string[pyarrow]`, `string[python]` and `object`, plus `DataFrame.apply(axis=1, engine=wasm)` with
`same_text` over one field, and the numeric control (`scale` on float64).

The driver runs each TREE (a checkout whose `pythscribe` package is measured) in its own worker processes, round-robin:
tree A, tree B, tree B again (the A/A leg), in the reverse order every other round, repeated `--rounds` times, `--reps`
timed calls per leg per worker after a warm-up. Each leg's figure is the median of its samples (rounds x reps), with
the spread given as the interquartile range; the A/A gap (tree B against itself) is the harness's own noise band.
Every worker checks that the compiled path ran on every leg (a crossing, no fallback).

  PYTHSCRIBE_PYTHS=<release pyths> python benchmarks/str_entry/pandas_bulk.py --before <tree A> --after <tree B> \\
      [--rows 50000] [--rounds 3] [--reps 5] [--json out.json]

`--collect` exits 0 when every leg has at least 15 finite samples per tree (and non-zero otherwise); `--check`
also requires `same_text` on the Arrow storages to reach parity with plain Python beyond the A/A band on tree B, and
the numeric control and the Python-object storages on tree B to stay within the band of tree A.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STORAGES = ("str", "string[pyarrow]", "string[python]", "object")
ARROW = ("str", "string[pyarrow]")


def _data(rows: int) -> dict:
    rng = random.Random(12345)
    forms = ("({a}) {b}-{c}", " {a}.{b}.{c} ", "{a}-{b}-{c}", "+1 {a} {b} {c}", "{a}{b}{c}", "call {a}-{b}")
    return {"phones": [rng.choice(forms).format(a=rng.randint(100, 999), b=rng.randint(100, 999),
                                                c=rng.randint(1000, 9999)) for _ in range(rows)],
            "cards": ["".join(str(rng.randint(0, 9)) for _ in range(16)) for _ in range(rows)],
            "floats": [rng.uniform(-1e3, 1e3) for _ in range(rows)]}


def _legs(rows: int) -> list:
    import pandas as pd

    import kernels_bench as KB
    from pythscribe import wasm

    data = _data(rows)
    out = []
    for fn, src in ((KB.same_text, "phones"), (KB.clean_phone, "phones"), (KB.luhn_ok, "cards")):
        u = wasm(fn, fallback="raise")
        for dt in STORAGES:
            s = pd.Series(data[src], dtype=dt, name="x")
            out.append((f"{fn.__name__}|{dt}|map", u, (lambda s=s, u=u: s.map(u, engine=wasm)),
                        (lambda s=s, fn=fn: s.map(fn))))
    row = wasm(_row_same_text, fallback="raise")
    for dt in ("str", "object"):
        df = pd.DataFrame({"x": pd.Series(data["phones"], dtype=dt)})
        out.append((f"same_text|{dt}|apply", row, (lambda df=df, row=row: df.apply(row, axis=1, engine=wasm)),
                    (lambda df=df: df.apply(_row_same_text, axis=1))))
    u = wasm(KB.scale, fallback="raise")
    s = pd.Series(data["floats"], dtype="float64", name="x")
    out.append(("scale|float64|map", u, (lambda s=s, u=u: s.map(u, engine=wasm)), (lambda s=s: s.map(KB.scale))))
    return out


def _row_same_text(row) -> str:
    return row["x"]


def worker(rows: int, reps: int, warm: int, only: str = "") -> dict:
    legs = [x for x in _legs(rows) if not only or x[0] in only.split(",")]
    for _, _, e, p in legs:
        for _ in range(warm):
            e()
            p()
    times = {k: ([], []) for k, _, _, _ in legs}
    for _ in range(reps):
        for k, u, e, p in legs:
            c0, f0 = u.batch_crossings, u.fallbacks
            t0 = time.perf_counter()
            e()
            t1 = time.perf_counter()
            p()
            t2 = time.perf_counter()
            if u.batch_crossings == c0 or u.fallbacks != f0:
                raise SystemExit(f"leg {k}: the compiled path did not run")
            times[k][0].append((t1 - t0) / rows * 1e6)
            times[k][1].append((t2 - t1) / rows * 1e6)
    return times


def _run_worker(tree: str, rows: int, reps: int, warm: int, cache: str, only: str = "") -> dict:
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([tree, str(HERE)]), PYTHSCRIBE_CACHE=cache)
    env.pop("PYTHSCRIBE_NO_JIT", None)
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as fh:
        out = fh.name
    cmd = [sys.executable, str(Path(__file__).resolve()), "--worker", "--rows", str(rows), "--reps", str(reps),
           "--warm", str(warm), "--json", out, "--only", only]
    subprocess.run(cmd, env=env, check=True, cwd=tempfile.gettempdir())
    try:
        return json.loads(Path(out).read_text())
    finally:
        os.unlink(out)


def _stats(xs: list) -> dict:
    q = statistics.quantiles(xs, n=4) if len(xs) >= 2 else [xs[0]] * 3
    return {"median": statistics.median(xs), "q1": q[0], "q3": q[2], "n": len(xs)}


def summarize(samples: dict) -> list:
    """samples: tree label -> leg -> (engine samples, python samples)."""
    out = []
    for leg in samples["after"]:
        row = {"leg": leg}
        for t in ("before", "after", "after_aa"):
            e, p = samples[t][leg]
            row[t] = _stats(e)
            row[t + "_python"] = _stats(p)
        a, aa = row["after"]["median"], row["after_aa"]["median"]
        row["aa_band"] = abs(a - aa) / a
        row["speedup_vs_before"] = row["before"]["median"] / a
        row["ratio_to_python"] = row["after_python"]["median"] / a
        row["before_ratio_to_python"] = row["before_python"]["median"] / row["before"]["median"]
        out.append(row)
    return out


def integrity(samples: dict, need: int = 15) -> list:
    bad = []
    for t, legs in samples.items():
        for leg, (e, p) in legs.items():
            if len(e) < need or len(p) < need or not all(math.isfinite(x) for x in e + p):
                finite = all(map(math.isfinite, e + p))
                bad.append(f"{t}/{leg}: {len(e)} engine / {len(p)} python samples, finite={finite}")
    return bad


def check(rows: list) -> list:
    bad = []
    for r in rows:
        kern, st, entry = r["leg"].split("|")
        band = r["aa_band"]
        if kern == "same_text" and st in ARROW and entry == "map" and r["ratio_to_python"] < 1.0 + band:
            bad.append(f"{r['leg']}: {r['ratio_to_python']:.2f}x plain Python, not beyond parity + band {band:.3f}")
        if st in ("string[python]", "object", "float64") and r["speedup_vs_before"] < 1.0 - max(band, 0.05):
            bad.append(f"{r['leg']}: {r['speedup_vs_before']:.3f}x of before, slower beyond the band")
    return bad


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", action="store_true")
    ap.add_argument("--before", default="")
    ap.add_argument("--after", default="")
    ap.add_argument("--rows", type=int, default=50_000)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--warm", type=int, default=2)
    ap.add_argument("--json", default="")
    ap.add_argument("--only", default="", help="comma-separated leg names (kernel|storage|entry)")
    ap.add_argument("--collect", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    if a.worker:
        Path(a.json).write_text(json.dumps(worker(a.rows, a.reps, a.warm, a.only)))
        return
    before, after = os.path.abspath(a.before), os.path.abspath(a.after)
    trees = {"before": before, "after": after, "after_aa": after}
    caches = {t: tempfile.mkdtemp(prefix=f"strbulk_{t}_") for t in trees}
    samples: dict = {t: {} for t in trees}
    for r in range(a.rounds):
        order = list(trees.items())
        for t, tree in (order if r % 2 == 0 else order[::-1]):  # alternate the order: no tree always runs first
            got = _run_worker(tree, a.rows, a.reps, a.warm, caches[t], a.only)
            for leg, (e, p) in got.items():
                se, sp = samples[t].setdefault(leg, ([], []))
                se.extend(e)
                sp.extend(p)
    rows = summarize(samples)
    print(f"{'leg':<30}{'before us/row':>14}{'after us/row':>14}{'IQR after':>18}{'A/A':>7}{'x before':>9}"
          f"{'x python':>9}")
    for r in rows:
        print(f"{r['leg']:<30}{r['before']['median']:>14.3f}{r['after']['median']:>14.3f}"
              f"{'[%.3f, %.3f]' % (r['after']['q1'], r['after']['q3']):>18}{r['aa_band'] * 100:>6.1f}%"
              f"{r['speedup_vs_before']:>8.2f}x{r['ratio_to_python']:>8.2f}x")
    if a.json:
        Path(a.json).write_text(json.dumps({"rows": rows, "samples": samples}, indent=1))
    bad = integrity(samples)
    if a.check:
        bad += check(rows)
    for b in bad:
        print("FAIL", b)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
