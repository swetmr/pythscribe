#!/usr/bin/env python
"""#493b B-Mb1a perf evidence (review r1 B5): the REAL Array-kernel benchmark, numba-independent, interleaved A/B
between two compiler builds, through the shipped `@wasm` server path (pythscribe + wasmtime).

Why this exists: `tests/pythscribe/test_wasm_speedup.py`'s measuring tests need numba (skipped on a host without it),
and the Livermore kernels carry no `Array[...]` parameter -- so neither measured the unfrozen Array lowering.

Kernels (1-D, N elements): `dot` (float64), `isum` (int64, the agreement accumulator), `cnt` (int32 compare +
count), `saxpy` (float32: the OD3(a) per-op rounding, the user-accepted cost), `daxpy` (float64), `blur` (uint8
box blur, the former G2 refusal). One SIDE = one checkout + its compiler binary, run in its OWN child process
(main's checkout is used READ-ONLY: `PYTHONDONTWRITEBYTECODE=1`, the JIT cache outside the repo). The driver
interleaves the sides round-robin (A B A B ...), `--rounds` rounds each, and also runs an A/A pair (two children
of the same side) for the noise band. Each child compiles once, warms up, then reports the median and min of
`--reps` calls per kernel. Output: a markdown table of per-kernel medians (ms), the A/A band and the B/A ratio.

    py -3.14 benchmarks/array_kernels_ab/bench.py --a-wt <main checkout> --a-bin <main pyths.exe> \
        --b-wt <branch worktree> --b-bin <branch pyths.exe> --n 1000000 --reps 9 --rounds 3

A child is capped at --child-timeout seconds. Nothing is installed; nothing is written into either checkout.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

KERNELS = '''from __future__ import annotations
from pythscribe import wasm

@wasm
def dot(a: Array[float64, 1], b: Array[float64, 1], n: int) -> float:
    s = 0.0
    for i in range(n):
        s += a[i] * b[i]
    return s

@wasm
def isum(a: Array[int64, 1], n: int) -> int:
    s = 0
    for i in range(n):
        s = s + a[i]
    return s

@wasm
def cnt(a: Array[int32, 1], n: int, t: int) -> int:
    c = 0
    for i in range(n):
        if a[i] > t:
            c += 1
    return c

@wasm
def saxpy(x: Array[float32, 1], y: Array[float32, 1], n: int, alpha: float) -> int:
    for i in range(n):
        y[i] = y[i] + alpha * x[i]
    return 0

@wasm
def daxpy(x: Array[float64, 1], y: Array[float64, 1], n: int, alpha: float) -> int:
    for i in range(n):
        y[i] = y[i] + alpha * x[i]
    return 0

@wasm
def blur(a: Array[uint8, 1], d: Array[uint8, 1], n: int) -> int:
    for i in range(1, n - 1):
        d[i] = (a[i - 1] + a[i + 1]) // 2
    return 0
'''

CHILD = r'''
import importlib.util, json, os, statistics, sys, tempfile, time
from pathlib import Path
wt, binp, n, reps, cache = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
sys.path.insert(0, wt)
os.environ["PYTHSCRIBE_PYTHS"] = binp
os.environ["PYTHSCRIBE_CACHE"] = cache
os.environ.pop("PYTHSCRIBE_NO_JIT", None)
import numpy as np
import pythscribe
assert pythscribe.__file__.startswith(wt), pythscribe.__file__
from pythscribe import binding_of
d = Path(tempfile.mkdtemp(dir=cache)); p = d / "abkernels.py"; p.write_text(open(sys.argv[6], encoding="utf-8").read(), encoding="utf-8")
spec = importlib.util.spec_from_file_location("abkernels", p); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
rng = np.random.default_rng(493)
a64 = rng.random(n); b64 = rng.random(n); y64 = rng.random(n)
i64 = rng.integers(0, 1000, n, dtype=np.int64); i32 = rng.integers(-1000, 1000, n, dtype=np.int32)
x32 = rng.random(n, dtype=np.float32); y32 = rng.random(n, dtype=np.float32)
u8 = rng.integers(0, 256, n, dtype=np.uint8); du8 = np.zeros(n, np.uint8)
cases = [("dot", (a64, b64, n)), ("isum", (i64, n)), ("cnt", (i32, n, 10)), ("saxpy", (x32, y32, n, 0.5)),
         ("daxpy", (a64, y64, n, 0.5)), ("blur", (u8, du8, n))]
out = {}
for name, args in cases:
    fn = getattr(m, name); b = binding_of(fn); b.ensure_compiled()
    fn(*args); fn(*args)  # warm-up (compile on first call + JIT cache)
    ts = []
    for _ in range(reps):
        t0 = time.perf_counter(); fn(*args); ts.append(time.perf_counter() - t0)
    out[name] = {"mode": b.mode, "median_ms": statistics.median(ts) * 1e3, "min_ms": min(ts) * 1e3,
                 "reason": (b.mode_reason or "")[:80] if b.mode != "server" else ""}
print(json.dumps(out))
'''


def run_side(tag: str, wt: str, binp: str, n: int, reps: int, timeout: int, scratch: Path, src: Path) -> dict:
    cache = tempfile.mkdtemp(prefix=f"ab_{tag}_", dir=str(scratch))
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHSCRIBE_CACHE": cache}
    child = scratch / f"child_{tag}.py"
    child.write_text(CHILD, encoding="utf-8")
    r = subprocess.run([sys.executable, "-u", str(child), wt, binp, str(n), str(reps), cache, str(src)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env, cwd=str(scratch))
    if r.returncode != 0:
        raise SystemExit(f"[{tag}] child failed:\n{r.stderr[-3000:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--a-wt", required=True)
    ap.add_argument("--a-bin", required=True)
    ap.add_argument("--b-wt", required=True)
    ap.add_argument("--b-bin", required=True)
    ap.add_argument("--n", type=int, default=1_000_000)
    ap.add_argument("--reps", type=int, default=9)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--child-timeout", type=int, default=300)
    ap.add_argument("--out", help="write the markdown report here")
    a = ap.parse_args()
    scratch = Path(tempfile.mkdtemp(prefix="array_ab_"))
    src = scratch / "kernels_src.py"
    src.write_text(KERNELS, encoding="utf-8")
    runs: dict[str, list[dict]] = {"A": [], "B": [], "A2": []}
    for rnd in range(a.rounds):
        for tag, wt, binp in (("A", a.a_wt, a.a_bin), ("B", a.b_wt, a.b_bin), ("A2", a.a_wt, a.a_bin)):
            res = run_side(tag, wt, binp, a.n, a.reps, a.child_timeout, scratch, src)
            runs[tag].append(res)
            print(f"round {rnd + 1} {tag}: " + ", ".join(f"{k}={v['median_ms']:.2f}ms[{v['mode'][:3]}]" for k, v in res.items()), file=sys.stderr)
    names = list(runs["A"][0])
    lines = [f"| kernel | A main median ms (min) | A/A twin median ms | B branch median ms (min) | A/A band | B/A |",
             "|---|---|---|---|---|---|"]
    for k in names:
        med = lambda tag: statistics.median(r[k]["median_ms"] for r in runs[tag])  # noqa: E731
        mn = lambda tag: min(r[k]["min_ms"] for r in runs[tag])  # noqa: E731
        ma, ma2, mb = med("A"), med("A2"), med("B")
        band = max(ma, ma2) / min(ma, ma2) if min(ma, ma2) > 0 else float("nan")
        modes = f"{runs['A'][0][k]['mode']}/{runs['B'][0][k]['mode']}"
        note = "" if modes == "server/server" else f" ({modes}{': ' + runs['A'][0][k]['reason'] if runs['A'][0][k]['reason'] else ''})"
        lines.append(f"| {k}{note} | {ma:.2f} ({mn('A'):.2f}) | {ma2:.2f} | {mb:.2f} ({mn('B'):.2f}) | {band:.2f}x | {mb / ma:.2f}x |")
    report = "\n".join(lines)
    print(report)
    if a.out:
        Path(a.out).write_text(report + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
