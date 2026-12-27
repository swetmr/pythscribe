"""Livermore A/B on the auto-routed js+wasm path (every kernel's allocations go through the module's `__alloc`):
each of the 24 kernels (tests/differential/livermore/*.ps) compiled by main and by head, called through its glue
with the arguments of its own driver line, `--rounds` samples per build, the builds interleaved (order alternating
per round). Writes the DIFFKIT perf SAMPLES file (`python3.14 tests/differential/diffkit perf <out>` judges it).

  python3.14 benchmarks/heap_alloc_625/livermore_ab.py --main <pyths>:<tree> --head <pyths>:<tree> --out S.json
"""
import argparse
import ast
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
KDIR = REPO / "tests" / "differential" / "livermore"


def driver_call(src: str):
    m = re.search(r"^print\(repr\((k\w+)\((.*)\)\)\)\s*$", src, re.M)
    if not m:
        sys.exit("no driver line")
    return m.group(1), [ast.literal_eval(a.strip()) for a in m.group(2).split(",")]


def build(pyths, tree, ps, out_dir):
    out = out_dir / (ps.stem + ".js")
    r = subprocess.run([pyths, "compile", str(ps), "--target", "js+wasm", "-o", str(out)], capture_output=True,
                       text=True, timeout=300)
    if r.returncode:
        sys.exit(f"compile failed: {r.stderr[-500:]}")
    r = subprocess.run(["node", str(Path(tree) / "tests/differential/rewire.mjs"), str(out),
                        str(out_dir / (ps.stem + ".run.mjs")), tree], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"rewire failed: {r.stderr[-500:]}")
    return out_dir / (ps.stem + ".glue.js")


def sample(glue, fn, args, iters):
    r = subprocess.run(["node", str(HERE / "one.mjs"), str(glue), fn, json.dumps(args), str(iters)],
                       capture_output=True, text=True, timeout=600)
    if r.returncode:
        sys.exit(f"run failed {glue}: {r.stderr[-500:]}")
    return int(r.stdout.split()[0])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--main", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--rounds", type=int, default=9)
    ap.add_argument("--iters", type=int, default=200)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="", help="a kernel-name substring (e.g. k03) to re-measure one kernel")
    a = ap.parse_args()
    builds = {"main": a.main.split(":", 1), "head": a.head.split(":", 1)}
    rows = []
    with tempfile.TemporaryDirectory() as w:
        w = Path(w)
        glues = {}
        for name, (pyths, tree) in builds.items():
            (w / name).mkdir()
            for ps in sorted(KDIR.glob("k[0-9][0-9]_*.ps")):
                if a.only not in ps.stem:
                    continue
                glues[(name, ps.stem)] = build(pyths, tree, ps, w / name)
        for ps in sorted(KDIR.glob("k[0-9][0-9]_*.ps")):
            if a.only not in ps.stem:
                continue
            fn, args = driver_call(ps.read_text(encoding="utf-8"))
            s = {"main": [], "head": []}
            for r in range(a.rounds):
                order = ("main", "head") if r % 2 == 0 else ("head", "main")
                for name in order:
                    s[name].append(sample(glues[(name, ps.stem)], fn, args, a.iters))
            rows.append({"id": ps.stem, "ops": a.iters, "main_ns": s["main"], "head_ns": s["head"]})
            print(ps.stem, sorted(s["main"])[len(s["main"]) // 2], sorted(s["head"])[len(s["head"]) // 2], flush=True)
    Path(a.out).write_text(json.dumps({"rows": rows}, indent=1))


if __name__ == "__main__":
    main()
