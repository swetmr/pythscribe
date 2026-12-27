"""Spine 2.7a §4 paired write-back microbench: BASE (dev main) vs CANDIDATE (this tree), interleaved.

    python benchmarks/spine_2_7a_writeback/run.py --base <dir holding BASE's pythscribe/> [--rounds 5]

Legs (each the median of 100 samples, a sample = the mean of a 200-call batch; 95 % bootstrap CI of the median):
  raw/<k>      `ServerKernel.call(k, None, args)` on the candidate (the row's W); `read_back=<the same W>` on BASE
  wrapper/<k>  the `@wasm` wrapper (`binding._srv`) on both
over `reverse_list` (n = 8, W = [1]) and `bump` (n = 8, W = [0]). Plus the COUNT leg: `memory.read` calls per
call, which must be EQUAL (the write-back set is the same; spine 2.7a moves where it is decided, not what is
copied). Gate (plan §4): the candidate median sits inside BASE's CI, or the absolute delta is nano-scale.
Each measurement runs in its own subprocess (one interpreter per side), alternated `--rounds` times.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KERNELS = textwrap.dedent("""\
    from pythscribe import wasm

    @wasm
    def reverse_list(src: list[int], out: list[int], n: int) -> int:
        for i in range(n):
            out[i] = src[n - 1 - i]
        return n

    @wasm
    def bump(xs: list[int], n: int) -> int:
        for i in range(n):
            xs[i] = xs[i] + 1
        return 0
""")

CHILD = textwrap.dedent(r"""
    import importlib.util, json, sys, time
    sys.path.insert(0, sys.argv[1])
    spec = importlib.util.spec_from_file_location("bench_kernels", sys.argv[2])
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    from pythscribe import binding_of
    candidate = sys.argv[3] == "candidate"
    out = {}
    n = 8
    cases = {"reverse_list": (lambda: [list(range(n)), [0] * n, n], [1]), "bump": (lambda: [[0] * n, n], [0])}
    for name, (mk, w) in cases.items():
        fn = getattr(mod, name)
        b = binding_of(fn)
        assert b.mode == "server", (name, b.mode, b.mode_reason)
        srv = b.server
        args = mk()
        types = [t for _, t in b.params]
        if candidate:
            raw = lambda: srv.call(name, None, args)
        else:
            raw = lambda: srv.call(name, types, args, read_back=w, return_type="int")
        # COUNT leg: memory.read calls per raw call
        inst = srv._instance()
        mem = inst.memory
        reads = [0]
        real = type(mem).read
        def spy(self, *a, **k):
            reads[0] += 1
            return real(self, *a, **k)
        type(mem).read = spy
        try:
            raw()
        finally:
            type(mem).read = real
        out[f"count/{name}"] = reads[0]
        for leg, f in (("raw", raw), ("wrapper", lambda: fn(*args))):
            for _ in range(200):
                f()
            samples = []
            for _ in range(100):
                t0 = time.perf_counter()
                for _ in range(200):
                    f()
                samples.append((time.perf_counter() - t0) / 200 * 1e6)
            out[f"{leg}/{name}"] = samples
    print(json.dumps(out))
""")


def _boot_ci(xs: list[float], reps: int = 2000) -> tuple[float, float]:
    rng = random.Random(7)
    meds = sorted(statistics.median(rng.choices(xs, k=len(xs))) for _ in range(reps))
    return meds[int(0.025 * reps)], meds[int(0.975 * reps) - 1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="a directory whose pythscribe/ is BASE (e.g. `git archive main pythscribe`)")
    ap.add_argument("--rounds", type=int, default=5)
    a = ap.parse_args()
    work = Path(tempfile.mkdtemp(prefix="spine27a_bench_", dir=os.environ.get("BENCH_TMP")))
    child = work / "child.py"
    child.write_text(CHILD, encoding="utf-8")
    sides = {"base": a.base, "candidate": str(ROOT)}
    srcs = {}
    for side, root in sides.items():  # each side builds its OWN artifact (its own manifest writer), same compiler
        (work / side).mkdir()
        srcs[side] = work / side / "bench_kernels.py"
        srcs[side].write_text(KERNELS, encoding="utf-8")
        subprocess.run([sys.executable, "-m", "pythscribe.build", str(srcs[side]), "--quiet"], check=True,
                       env={**os.environ, "PYTHONPATH": root}, cwd=str(work), timeout=300)  # cwd: never import the tree by ''
    acc: dict[str, dict[str, list]] = {s: {} for s in sides}
    for _ in range(a.rounds):
        for side, root in sides.items():
            e = {**os.environ, "PYTHONPATH": root}
            r = subprocess.run([sys.executable, str(child), root, str(srcs[side]), side], capture_output=True, text=True, env=e,
                               cwd=str(work), timeout=600)
            if r.returncode != 0:
                print(r.stderr, file=sys.stderr)
                return 1
            for k, v in json.loads(r.stdout.strip().splitlines()[-1]).items():
                acc[side].setdefault(k, []).extend(v if isinstance(v, list) else [v])
    report = {}
    for k in sorted(acc["base"]):
        bv, cv = acc["base"][k], acc["candidate"][k]
        if k.startswith("count/"):
            report[k] = {"base": sorted(set(bv)), "candidate": sorted(set(cv)), "equal": set(bv) == set(cv)}
            continue
        bm, cm = statistics.median(bv), statistics.median(cv)
        lo, hi = _boot_ci(bv)
        report[k] = {"base_us": round(bm, 3), "base_ci": [round(lo, 3), round(hi, 3)], "candidate_us": round(cm, 3),
                     "ratio": round(cm / bm, 3), "inside_base_ci": lo <= cm <= hi, "delta_us": round(cm - bm, 3)}
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
