"""609a merge-gate Livermore A/B: the 24 Livermore kernels (tests/differential/livermore/*.ps)
compiled to JS by main and by the candidate (each against its own runtime), each run --rounds
times interleaved; reports the median wall time per kernel and the total ratio cand/main.

  python benchmarks/609a_iter/livermore_ab.py --main-bin <pyths @ main> --main-runtime <main runtime/src>
"""
import argparse
import pathlib
import re
import statistics
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
KDIR = REPO / "tests" / "differential" / "livermore"


def build(pyths, runtime, src, out):
    r = subprocess.run([str(pathlib.Path(pyths).resolve()), "compile", str(src), "--target", "js", "-o", str(out)],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        sys.exit(f"compile failed {src}: {r.stderr[-800:]}")
    base = pathlib.Path(runtime).resolve().as_uri()
    js = out.read_text(encoding="utf-8")
    js = js.replace('from "pyths-runtime"', f'from "{base}/index.js"')
    js = re.sub(r'from "pyths-runtime/([^"]+)"', lambda m: f'from "{base}/{m.group(1)}.js"', js)
    out.write_text(js, encoding="utf-8")


def wall(mjs):
    t0 = time.perf_counter()
    r = subprocess.run(["node", str(mjs)], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        sys.exit(f"run failed {mjs}: {r.stderr[-800:]}")
    return time.perf_counter() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--main-bin", required=True)
    ap.add_argument("--main-runtime", required=True)
    ap.add_argument("--cand-bin", default=str(REPO / "target" / "release" / "pyths.exe"))
    ap.add_argument("--cand-runtime", default=str(REPO / "runtime" / "src"))
    ap.add_argument("--rounds", type=int, default=5)
    a = ap.parse_args()
    tot = {"main": 0.0, "cand": 0.0}
    with tempfile.TemporaryDirectory(dir=str(REPO / ".scratch")) as w:
        w = pathlib.Path(w)
        for k in sorted(KDIR.glob("k*.ps")):
            m, c = w / f"{k.stem}_main.mjs", w / f"{k.stem}_cand.mjs"
            build(a.main_bin, a.main_runtime, k, m)
            build(a.cand_bin, a.cand_runtime, k, c)
            tm, tc = [], []
            for i in range(a.rounds):
                if i % 2:
                    tc.append(wall(c)); tm.append(wall(m))
                else:
                    tm.append(wall(m)); tc.append(wall(c))
            mm, cc = statistics.median(tm), statistics.median(tc)
            tot["main"] += mm
            tot["cand"] += cc
            print(f"{k.stem:24s} main {mm * 1000:8.1f} ms  cand {cc * 1000:8.1f} ms  ratio {cc / mm:5.2f}")
    print(f"TOTAL main {tot['main'] * 1000:.0f} ms  cand {tot['cand'] * 1000:.0f} ms  ratio {tot['cand'] / tot['main']:.3f}")


if __name__ == "__main__":
    main()
