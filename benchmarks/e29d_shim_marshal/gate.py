"""The shim performance gate: head's `list_buffer.mjs` against a base revision's, on real workloads.

  PYTHSCRIBE_PYTHS=<release pyths> python benchmarks/e29d_shim_marshal/gate.py --base origin/main [--raw out.json]

Method. Every measurement is its own Node process (`gate_worker.mjs`: one shim, one workload, the kernel instantiated
once, a warm-up, then SAMPLES samples, each a BATCH of calls). The process's figure is its fastest sample, in ms per
call: on a shared machine the minimum is the sample least disturbed by the other tenants (measured here, the standard
deviation of the log of an A/A process ratio: 0.096 with the minimum, 0.214 with the median). A round runs four
processes one after another, in an order rotated per round: `base`, `base` again (A/A), `head`, and `base` with a
planted slowdown of PLANT (every call made that fraction longer: a shim known to be that much slower than base). Each round gives three PAIRED ratios against that
round's first `base` process.

The statistic of an arm is the MEDIAN of its round ratios, reported with its distribution-free 95% confidence interval
(the order-statistic interval of a median: exact binomial ranks, no resampling, no distribution assumed). The rule,
the same for every workload (no workload is labelled into a looser one):
- RESOLUTION: the A/A interval is the band of this measurement. It must lie strictly inside 1 +- CEILING / 2, so that
  an effect of CEILING stands clear of it; otherwise the workload is UNRESOLVED and the gate FAILS (it never passes on
  a measurement that could not have seen the effect). Its width is printed;
- head PASSES when the upper end of its interval is at most 1 + CEILING;
- the planted control is judged by the SAME test and must fail it (RED): a gate that passes a shim slowed by PLANT
  fails;
- a statistic over an empty or non-finite sample fails.
Exit status 0 only when every workload passes all of these. `--expect-red` inverts the head test (the paired test of
this gate runs it on a slowed shim).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

CEILING = 0.075
PLANT = 0.10
GATED = ["list[float] sum 200000", "Array[float64, 2] sum 20000x10", "Array[float64, 2] sum 2000x100", "Array[float64, 2] sum 200x1000",
         "mixed list[float] 200000 + Array[float64, 2] 1x1 sum", "mixed list[float] 200000 + Array[float64, 2] 16x16 sum",
         "mixed list[float] 1000 + Array[float64, 2] 2000x100 sum", "mixed list[float] 1000 + Array[float64, 2] 20000x10 sum",
         "short rms_gain list[float] 1024 + float", "short rms_gain list[float] 64 + float", "short list[float] sum 64 + int"]
# calls per sample: a sample is at least some tens of milliseconds, so a timer tick or one scheduler slice is small in it
CALLS = {"short rms_gain list[float] 1024 + float": 20000, "short rms_gain list[float] 64 + float": 30000,
         "short list[float] sum 64 + int": 30000, "list[float] sum 1000": 4000, "Array[float64, 2] pick 1x1": 4000, "list[int] pick 200000": 3}
DEFAULT_CALLS = 40


def _rev(d: Path, rev: str, name: str) -> Path:
    src = subprocess.run(["git", "show", f"{rev}:pythscribe/ffi/list_buffer.mjs"], cwd=ROOT, check=True,
                         capture_output=True, text=True).stdout
    p = d / name
    p.write_text(src, encoding="utf-8")
    return p


def worker(shim: Path, art: Path, workload: str, samples: int, calls: int, plant: float = 0.0) -> float:
    cmd = ["node", str(HERE / "gate_worker.mjs"), shim.as_uri(), str(art), workload, str(samples), str(calls)]
    if plant:
        cmd.append(repr(plant))
    out = json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout)
    xs = out["samples"]
    if not xs or not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in xs):
        raise SystemExit(f"gate: empty or non-finite sample for {workload}: {xs!r}")
    return float(min(xs))


def median_ci(xs: list[float]) -> tuple[float, float, float]:
    """(median, lo, hi): the distribution-free 95% interval of the median, [x_(l), x_(n + 1 - l)] with l the largest
    rank whose binomial tail P(Bin(n, 1/2) < l) is at most 0.025. Fails on an empty or non-finite sample."""
    n = len(xs)
    if n < 6 or not all(isinstance(x, float) and math.isfinite(x) and x > 0 for x in xs):
        raise SystemExit(f"gate: a statistic needs at least 6 finite positive ratios, got {xs!r}")
    s = sorted(xs)
    tail, l = 0.0, 0
    while True:
        t = tail + math.comb(n, l) / 2 ** n
        if t > 0.025:
            break
        tail, l = t, l + 1
    if l == 0:
        raise SystemExit(f"gate: {n} rounds are too few for a 95% interval of the median")
    return statistics.median(s), s[l - 1], s[n - l]


def judge(rows: dict[str, dict[str, list[float]]], ceiling: float, expect_red: bool = False) -> tuple[bool, list[str]]:
    """rows: workload -> {"aa": [...], "head": [...], "plant": [...]} (paired round ratios, unrounded)."""
    ok, lines = True, []
    for name, r in rows.items():
        aa, head, plant = (median_ci(r[k]) for k in ("aa", "head", "plant"))
        verdict = []
        if not (1 - ceiling / 2 < aa[1] and aa[2] < 1 + ceiling / 2):
            verdict.append(f"UNRESOLVED (the A/A band [{aa[1]:.4f}, {aa[2]:.4f}] is not inside 1 +- {ceiling / 2:.4f})")
        if not plant[2] > 1 + ceiling:
            verdict.append(f"the planted control is not RED (upper end {plant[2]:.4f})")
        slow = head[2] > 1 + ceiling
        if slow != expect_red:
            verdict.append(f"head's upper end {head[2]:.4f} is {'over' if slow else 'not over'} the ceiling {1 + ceiling:.3f}")
        ok = ok and not verdict
        lines.append(f"{'PASS' if not verdict else 'FAIL'} {name}: head/base {head[0]:.4f} [{head[1]:.4f}, {head[2]:.4f}]"
                     f" | A/A {aa[0]:.4f} [{aa[1]:.4f}, {aa[2]:.4f}] width {aa[2] - aa[1]:.4f}"
                     f" | planted {plant[0]:.4f} [{plant[1]:.4f}, {plant[2]:.4f}]"
                     + ("".join(" | " + v for v in verdict)))
    return ok, lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--head", help="a shim file to measure in place of the working tree's")
    ap.add_argument("--rounds", type=int, default=160)
    ap.add_argument("--samples", type=int, default=7)
    ap.add_argument("--all", action="store_true", help="every workload of gate_worker.mjs, not only the gated three")
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--also", action="append", default=[], help="another revision of the shim, reported as its own column")
    ap.add_argument("--also-file", action="append", default=[], metavar="LABEL=PATH", help="another shim file, as its own column")
    ap.add_argument("--raw", help="write every process's figure and every round ratio here, as JSON")
    ap.add_argument("--expect-red", action="store_true")
    a = ap.parse_args()
    from pythscribe.build import build_module
    d = Path(tempfile.mkdtemp(prefix="shim_gate_"))
    shutil.copy(HERE / "kernels.py", d / "kernels.py")
    build_module(d / "kernels.py", force=True, quiet=True)
    art = d / "__pythscribe__"
    base = _rev(d, a.base, "base.mjs")
    head = Path(a.head).resolve() if a.head else ROOT / "pythscribe" / "ffi" / "list_buffer.mjs"
    also = {rev: _rev(d, rev, f"rev_{k}.mjs") for k, rev in enumerate(a.also)}
    also.update({x.split("=", 1)[0]: Path(x.split("=", 1)[1]).resolve() for x in a.also_file})
    names = a.only or (json.loads(subprocess.run(["node", str(HERE / "gate_worker.mjs"), "-", "-", "--list"], capture_output=True,
                                                 text=True, check=True).stdout) if a.all else GATED)
    # the planted control is the BASE shim slowed by PLANT: a shim known to be PLANT slower than base, whatever head's
    # speed (a control planted on head goes vacuous when head is faster than base by more than PLANT - CEILING)
    variants = [("base", base, 0.0), ("aa", base, 0.0), ("head", head, 0.0), ("plant", base, PLANT),
                *[(rev, p, 0.0) for rev, p in also.items()]]
    raw, rows = {}, {}
    for name in names:
        calls = CALLS.get(name, DEFAULT_CALLS)
        fig: dict[str, list[float]] = {v[0]: [] for v in variants}
        for rnd in range(a.rounds):
            for j in range(len(variants)):
                label, shim, plant = variants[(j + rnd) % len(variants)]
                fig[label].append(worker(shim, art, name, a.samples, calls, plant))
        ratio = {k: [x / b for x, b in zip(v, fig["base"])] for k, v in fig.items() if k != "base"}
        raw[name] = {"calls_per_sample": calls, "ms_per_call": fig, "round_ratio": ratio}
        rows[name] = ratio
        extra = "".join(" | %s %.4f [%.4f, %.4f]" % (rev, *median_ci(ratio[rev])) for rev in also)
        print(f"  {name}: base {statistics.median(fig['base']):.4f} ms, head {statistics.median(fig['head']):.4f} ms{extra}", flush=True)
    ok, lines = judge({k: {q: v[q] for q in ("aa", "head", "plant")} for k, v in rows.items()}, CEILING, a.expect_red)
    print("\n".join(lines))
    print(f"gate: {'PASS' if ok else 'FAIL'} (ceiling {CEILING}, planted {PLANT}, rounds {a.rounds}, samples {a.samples}, base {a.base})")
    if a.raw:
        Path(a.raw).write_text(json.dumps({"base": a.base, "rounds": a.rounds, "samples": a.samples, "ceiling": CEILING,
                                           "plant": PLANT, "workloads": raw}, indent=1), encoding="utf-8")
    shutil.rmtree(d, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
