"""609a perf gate driver: bench.ps compiled by BOTH compilers, each against its OWN runtime tree, run
main / candidate / main INTERLEAVED for --rounds rounds. Per cell: median ms per build, ratio =
candidate / main, and the A/A ratio main(2nd) / main(1st) (the noise band). A cell is RED when
ratio > THRESHOLD + |aa - 1| (THRESHOLD 1.2, the 609a merge gate's "about 1.2x of main").

  python benchmarks/609a_iter/run.py --main-bin <pyths @ main> --main-runtime <main runtime/src> \
      [--cand-bin target/release/pyths] [--cand-runtime runtime/src] [--rounds 7] [--out r.json]
"""
import argparse
import json
import os
import pathlib
import re
import statistics
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
THRESHOLD = 1.2


def build(pyths, runtime, work, tag):
    d = pathlib.Path(work) / tag
    d.mkdir(parents=True, exist_ok=True)
    src = d / "bench.ps"
    src.write_text((HERE / "bench.ps").read_text(encoding="utf-8"), encoding="utf-8")
    out = d / "bench.mjs"
    r = subprocess.run([str(pathlib.Path(pyths).resolve()), "compile", str(src), "-o", str(out)], capture_output=True, text=True,
                       env=dict(os.environ, PYTHS_NO_CACHE="1"), timeout=120)
    if r.returncode != 0:
        sys.exit(f"{tag}: compile failed\n{r.stdout}\n{r.stderr}")
    base = pathlib.Path(runtime).resolve().as_uri()
    js = out.read_text(encoding="utf-8")
    js = js.replace('from "pyths-runtime"', f'from "{base}/index.js"')
    # #534 C6: bench.ps imports `random`, so the module carries the CR link prologue
    # (`import "pyths-runtime/crm/<f>";`); normalise it to the `from` form the rewrite below resolves
    js = re.sub(r'^import "pyths-runtime/', 'import {} from "pyths-runtime/', js, flags=re.M)
    js = re.sub(r'from "pyths-runtime/([^"]+)"', lambda m: f'from "{base}/{m.group(1)}.js"', js)
    out.write_text(js, encoding="utf-8")
    return out


def run_once(mjs):
    r = subprocess.run(["node", str(mjs)], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        sys.exit(f"run failed: {mjs}\n{r.stderr[-2000:]}")
    cells = {}
    for line in r.stdout.splitlines():
        if line.startswith("CELL "):
            _, name, ms = line.split()
            cells[name] = float(ms)
    return cells


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--main-bin", required=True)
    ap.add_argument("--main-runtime", required=True)
    ap.add_argument("--cand-bin", default=str(REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths")))
    ap.add_argument("--cand-runtime", default=str(REPO / "runtime" / "src"))
    ap.add_argument("--rounds", type=int, default=7)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    with tempfile.TemporaryDirectory(dir=str(REPO / ".scratch") if (REPO / ".scratch").is_dir() else None) as work:
        m = build(a.main_bin, a.main_runtime, work, "main")
        c = build(a.cand_bin, a.cand_runtime, work, "cand")
        runs = {"main": [], "cand": [], "main2": []}
        for i in range(a.rounds):
            order = [("main", m), ("cand", c), ("main2", m)]
            order = order[i % 3:] + order[:i % 3]
            for tag, mjs in order:
                runs[tag].append(run_once(mjs))
    res = {}
    red = []
    for name in runs["main"][0]:
        mm = statistics.median(r[name] for r in runs["main"])
        cc = statistics.median(r[name] for r in runs["cand"])
        m2 = statistics.median(r[name] for r in runs["main2"])
        ratio, aa = cc / mm, m2 / mm
        res[name] = {"main_ms": round(mm, 3), "cand_ms": round(cc, 3), "ratio": round(ratio, 3), "aa": round(aa, 3)}
        flag = "RED" if ratio > THRESHOLD + abs(aa - 1) else "ok"
        if flag == "RED":
            red.append(name)
        print(f"{name:26s} main {mm:9.2f} ms  cand {cc:9.2f} ms  ratio {ratio:5.2f}  A/A {aa:5.2f}  {flag}")
    if a.out:
        pathlib.Path(a.out).write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    if red:
        print("RED cells:", ", ".join(red))
        sys.exit(1)
    print("609a perf gate: GREEN")


if __name__ == "__main__":
    main()
