"""In-process paired Livermore A/B (#625 round 3): every kernel compiled by main and by head (`--target js+wasm`,
rewired against each build's own tree), both glues loaded in ONE node process (`inproc_ab.mjs`), samples taken in
interleaved, order-alternating blocks, repeated over `--procs` fresh processes (the samples of all processes are
pooled). Paired sampling cancels the machine's slow drift and bursts, which a sample per fresh process cannot.
The defaults (10 processes x 200 blocks x 20 calls) keep each A sample next to its B sample in time: this sandbox's
bursts last tens of ms, so coarse blocks (5 x 20 x 100, the first cut) let one burst land unevenly and the pooled
median of a two-mode mixture moved by several % (k16_monte_carlo x1.081 RED on that cut; its paired A/B per
process was x0.992 to x1.034).
Writes the DIFFKIT perf SAMPLES file (`python3.14 tests/differential/diffkit perf <out>` judges it).

  python3.14 benchmarks/heap_alloc_625/inproc_ab.py --main <pyths>:<tree> --head <pyths>:<tree> --out S.json
  --aa            A/A: head against a second instance of head (main is not built)
  --control-k05   the paired NEGATIVE control: head's k05_tridiag is called with loop=5 instead of 4 (a real,
                  larger workload, about +20%); its row must be RED (only k05 is measured)
"""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from livermore_ab import KDIR, build, driver_call  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--main")
    ap.add_argument("--head", required=True)
    ap.add_argument("--procs", type=int, default=10)
    ap.add_argument("--blocks", type=int, default=200)
    ap.add_argument("--iters", type=int, default=20)
    ap.add_argument("--only", default="")
    ap.add_argument("--aa", action="store_true")
    ap.add_argument("--control-k05", action="store_true")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.control_k05:
        a.only = "k05_tridiag"
    if not a.aa and not a.main:
        sys.exit("--main is required unless --aa")
    builds = {"head": a.head.split(":", 1)} if a.aa else {"main": a.main.split(":", 1), "head": a.head.split(":", 1)}
    kernels = [ps for ps in sorted(KDIR.glob("k[0-9][0-9]_*.ps")) if a.only in ps.stem]
    if not kernels:
        sys.exit("no kernel selected")
    rows = []
    with tempfile.TemporaryDirectory() as w:
        w = Path(w)
        glues = {}
        for name, (pyths, tree) in builds.items():
            (w / name).mkdir()
            for ps in kernels:
                glues[(name, ps.stem)] = build(pyths, tree, ps, w / name)
        side_a = "head" if a.aa else "main"
        for ps in kernels:
            fn, args = driver_call(ps.read_text(encoding="utf-8"))
            args_b = list(args)
            if a.control_k05:
                args_b[1] = args[1] + 1
            s = {"main_ns": [], "head_ns": []}
            for p in range(a.procs):
                r = subprocess.run(["node", str(HERE / "inproc_ab.mjs"), str(glues[(side_a, ps.stem)]),
                                    str(glues[("head", ps.stem)]), fn, json.dumps(args), json.dumps(args_b),
                                    str(a.blocks), str(a.iters)], capture_output=True, text=True, timeout=900)
                if r.returncode:
                    sys.exit(f"run failed {ps.stem}: {r.stderr[-500:]}")
                d = json.loads(r.stdout)
                s["main_ns"] += d["a_ns"]
                s["head_ns"] += d["b_ns"]
            rows.append({"id": ps.stem, "ops": a.iters, **s})
            mm = sorted(s["main_ns"])[len(s["main_ns"]) // 2]
            hm = sorted(s["head_ns"])[len(s["head_ns"]) // 2]
            print(ps.stem, mm, hm, f"{hm / mm:.4f}", flush=True)
    Path(a.out).write_text(json.dumps({"rows": rows}, indent=1))


if __name__ == "__main__":
    main()
