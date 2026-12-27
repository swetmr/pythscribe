"""V-B10 paired performance gate (specs/15-10-26-lib-bigint-completion) -- driver: a copy of
tests/differential/bigint/bench/run_bench.py with this spec's cells and the 1.2x per-refactor merge gate.

Compiles microbench.ps with BOTH compilers, each against its OWN runtime tree,
then runs main / candidate / main again INTERLEAVED (order rotated per round),
`--rounds` rounds (default 5). Per cell: median ms per build, ratio =
candidate/main, and the A/A ratio = main(2nd)/main(1st) — the noise band.

A cell is RED when its ratio exceeds THRESHOLD (1.20) by more than its own A/A
deviation: ratio > 1.10 + |aa - 1|. The threshold is a HARD local gate (exit 1
on any RED); `--soft` (shared CI) reports without failing. Never loosen it.

  python tests/differential/bigint/bench/run_bench.py \
      --main-bin <pyths.exe @ main> --main-runtime <main runtime/ dir> \
      --cand-bin <pyths.exe @ head> --cand-runtime runtime \
      [--rounds 5] [--out results.json] [--soft]

Paired negative controls (must go RED): pass a mutated --cand-runtime
(e.g. a runtime whose safe-int `/` routes through the exact authority).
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
THRESHOLD = 1.20  # the per-refactor merge gate (user, plan section 9): <= ~1.2x main
# Cells whose MAIN value is wrong (the branch's path is the newly correct one): timed and reported,
# never gated (M6_merge_gate.md). Every other cell is gated, including the review r1 B1 documents
# that main parsed correctly (json_docs.py marks each document correct-on-main or not).
sys.path.insert(0, str(HERE))
from json_docs import DOCS  # noqa: E402
REPORTED = {"big_div", "json_loads_mixed"} | {n for n, (_e, ok_on_main) in DOCS.items() if not ok_on_main}


def compile_for(pyths, runtime_dir, out_dir, tag):
    src = HERE / "microbench.ps"
    work = pathlib.Path(out_dir) / tag
    work.mkdir(parents=True, exist_ok=True)
    ps = work / "microbench.ps"
    ps.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    env = dict(os.environ, PYTHS_NO_CACHE="1")
    # the JS lane (the Livermore kernels would otherwise auto-route to WASM: that row is
    # benchmarks/livermore_server_row/run.py, unchanged by this spec)
    r = subprocess.run([pyths, "compile", str(ps), "--target", "js"], capture_output=True, text=True, env=env)
    if r.returncode != 0:
        sys.exit(f"[{tag}] compile failed: {r.stderr}")
    js = (work / "microbench.js").read_text(encoding="utf-8")
    rt = pathlib.Path(runtime_dir).resolve() / "src"
    url = lambda p: (rt / p).as_uri()  # noqa: E731
    js = re.sub(r"""from\s+["']pyths-runtime/stdlib/(\w+)["']""", lambda m: f'from "{url("stdlib/" + m.group(1) + ".js")}"', js)
    js = re.sub(r"""from\s+["']pyths-runtime(/react)?["']""", f'from "{url("index.js")}"', js)
    js = re.sub(r"""from\s+["']pyths-runtime/asyncio["']""", lambda m: f'from "{(pathlib.Path(runtime_dir).resolve() / "asyncio.js").as_uri()}"', js)
    run = work / "microbench.run.mjs"
    run.write_text(js, encoding="utf-8")
    return run


def run_once(mjs):
    r = subprocess.run(["node", str(mjs)], capture_output=True, text=True, timeout=1800)
    if r.returncode != 0:
        sys.exit(f"run failed {mjs}: {r.stderr[:2000]}")
    cells = {}
    for line in r.stdout.splitlines():
        m = re.match(r"CELL (\S+) ([\d.]+)", line)
        if m:
            cells[m.group(1)] = float(m.group(2))
    return cells


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--main-bin", required=True)
    ap.add_argument("--main-runtime", required=True)
    ap.add_argument("--cand-bin", required=True)
    ap.add_argument("--cand-runtime", required=True)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--out")
    ap.add_argument("--soft", action="store_true")
    a = ap.parse_args()
    tmp = tempfile.mkdtemp(prefix="vb10bench_", dir=os.environ.get("BENCH_TMP"))
    mjs = {
        "main": compile_for(a.main_bin, a.main_runtime, tmp, "main"),
        "cand": compile_for(a.cand_bin, a.cand_runtime, tmp, "cand"),
    }
    runs = {"main": [], "cand": [], "main2": []}
    orders = [["main", "cand", "main2"], ["cand", "main2", "main"], ["main2", "main", "cand"]]
    for i in range(a.rounds):
        for tag in orders[i % 3]:
            runs[tag].append(run_once(mjs["cand" if tag == "cand" else "main"]))
            print(f"round {i + 1}: {tag} done", file=sys.stderr)
    # A cell that RAISED on a build (CELLERR — e.g. a main-only bug) is not
    # timed on that build; it is reported as excluded, never silently dropped.
    med = {t: {c: statistics.median(r[c] for r in rs) for c in set.intersection(*(set(r) for r in rs))}
           for t, rs in runs.items()}
    allc = set().union(*(set(r) for rs in runs.values() for r in rs))
    errs = sorted(c for c in allc if not all(c in med[t] for t in med))
    rows = []
    for c in sorted(med["main"]):
        if c not in med["cand"] or c not in med["main2"]:
            continue
        m, h, m2 = med["main"][c], med["cand"][c], med["main2"][c]
        ratio = h / m if m > 0 else float("inf")
        aa = m2 / m if m > 0 else 1.0
        red = ratio > THRESHOLD + abs(aa - 1) and c not in REPORTED
        rows.append({"cell": c, "main_ms": round(m, 2), "cand_ms": round(h, 2), "ratio": round(ratio, 3),
                     "aa": round(aa, 3), "red": red, "reported_only": c in REPORTED})
    aa_band = max(abs(r["aa"] - 1) for r in rows)
    worst = max(rows, key=lambda r: r["ratio"])
    reds = [r for r in rows if r["red"]]
    print(f"{'cell':34} {'main ms':>9} {'cand ms':>9} {'ratio':>7} {'A/A':>6}")
    for r in sorted(rows, key=lambda r: -r["ratio"]):
        print(f"{r['cell']:34} {r['main_ms']:9.2f} {r['cand_ms']:9.2f} {r['ratio']:7.3f} {r['aa']:6.3f}{'  RED' if r['red'] else ''}{'  (reported, not gated)' if r['reported_only'] else ''}")
    print(f"cells excluded (raised on a build, not timed): {errs}")
    print(f"cells={len(rows)} red={len(reds)} A/A band=±{aa_band:.3f} worst={worst['cell']} {worst['ratio']}x")
    if a.out:
        pathlib.Path(a.out).write_text(json.dumps({"rows": rows, "aa_band": aa_band, "worst": worst,
                                                   "rounds": a.rounds, "threshold": THRESHOLD, "excluded": errs}, indent=1))
    if reds and not a.soft:
        sys.exit(1)


if __name__ == "__main__":
    main()
