"""V5 low-noise paired A/B driver (p10, interleaved, ONE node process).

Complements run_bench.py (process-level, 5 rounds): on a shared machine the
process-level A/A band is too wide to judge a single cell, so this runs the
same microbench cell bodies in one high-priority node process, interleaved per
cell in `--blocks` rounds of `--block`-call blocks, and reports the 10th
percentile block time (preemption only adds time).

FOUR independent module instances run side by side: main_a, main_b, cand_a,
cand_b. Each instance is compiled against its OWN copy of its runtime tree,
so each has its own V8 type feedback and its own JIT decisions (inlining,
tier-up). The A/A band is the spread between the two main instances AND
between the two candidate instances — it covers timing noise AND
JIT-decision luck, which a single instance timed twice cannot see. The cell
ratio is the candidate pair's mean over the main pair's mean.

  python benchmarks/branded_repr/run_p10.py \
      --main-bin <pyths.exe @ main> --main-runtime <main runtime/ dir> \
      --cand-bin <pyths.exe @ head> --cand-runtime runtime \
      [--blocks 101] [--block 2000] [--out rows.json] [cell ...]

Cell bodies come from microbench.ps (p10_cells.py).
"""
import argparse
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import p10_cells  # noqa: E402
import run_bench  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--main-bin", required=True)
    ap.add_argument("--main-runtime", required=True)
    ap.add_argument("--cand-bin", required=True)
    ap.add_argument("--cand-runtime", required=True)
    ap.add_argument("--blocks", type=int, default=101)
    ap.add_argument("--block", type=int, default=2000)
    ap.add_argument("--out")
    ap.add_argument("cells", nargs="*")
    a = ap.parse_args()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="p10_"))
    src = tmp / "src"
    src.mkdir()
    p10_cells.generate(src / "microbench.ps", set(a.cells) or None)
    run_bench.HERE = src  # compile_for reads HERE / "microbench.ps"
    mjs = []
    for tag, binp, rt in (("main_a", a.main_bin, a.main_runtime), ("main_b", a.main_bin, a.main_runtime),
                          ("cand_a", a.cand_bin, a.cand_runtime), ("cand_b", a.cand_bin, a.cand_runtime)):
        # An independent copy of the runtime tree => an independent module
        # graph (own feedback, own JIT decisions) in the one node process.
        rt_copy = tmp / f"rt_{tag}"
        shutil.copytree(pathlib.Path(rt) / "src", rt_copy / "src")
        mjs.append(str(run_bench.compile_for(binp, rt_copy, tmp, tag)))
    env = dict(os.environ)
    if a.out:
        env["P10_JSON"] = str(pathlib.Path(a.out).resolve())
    r = subprocess.run(["node", str(HERE / "p10_ab.mjs"), *mjs, str(a.blocks), str(a.block)], env=env)
    shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(r.returncode)


if __name__ == "__main__":
    main()
