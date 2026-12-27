"""J1 r4: paired main-vs-head timing of the J1 perf workloads, with an A/A band.

Each workload is compiled ONCE per binary (`pyths compile`, the package path), then the node runs
are INTERLEAVED (main, head, main, head, ...) so drift hits both sides alike. The A/A band is the
same comparison between two copies of the MAIN output (what "no change" looks like on this machine).

  python3.14 tests/differential/j1_bench/run_bench.py MAIN_BIN HEAD_BIN [N] [MAIN_RUNTIME_DIR]

MAIN_RUNTIME_DIR (optional) is the main tree's `runtime/src`: the main outputs (and the A/A copy) then
run against main's runtime and the head output against this tree's, so a runtime change is measured
too. Without it, both run against this tree's runtime.
Evidence, not a gate.
"""
import os
import pathlib
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
WORKLOADS = ["method_calls.py", "class_creation.py", "private_attrs.py"]


def compile_to(binary, src, out_dir, runtime_dir=None):
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / src.name
    shutil.copy(src, dst)
    js = dst.with_suffix(".js")
    subprocess.run([binary, "compile", str(dst), "-o", str(js)], check=True, capture_output=True)
    # resolve the runtime import against THIS tree's package runtime
    rt = (pathlib.Path(runtime_dir or REPO / "runtime" / "src") / "index.js").as_uri()
    text = js.read_text(encoding="utf-8").replace('"pyths-runtime"', f'"{rt}"')
    js = js.with_suffix(".mjs")
    js.write_text(text, encoding="utf-8")
    return js


def node_time(js):
    t = time.perf_counter()
    p = subprocess.run(["node", str(js)], capture_output=True, text=True)
    dt = time.perf_counter() - t
    if p.returncode != 0:
        raise SystemExit(f"{js}: {p.stderr[-400:]}")
    return dt, p.stdout.strip()


def main():
    main_bin, head_bin = sys.argv[1:3]
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 9
    main_rt = sys.argv[4] if len(sys.argv) > 4 else None
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        for w in WORKLOADS:
            src = HERE / w
            m = compile_to(main_bin, src, tmp / "main", main_rt)
            m2 = tmp / "main_copy" / m.name
            m2.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(m, m2)
            h = compile_to(head_bin, src, tmp / "head")
            ts = {"main": [], "main_copy": [], "head": []}
            outs = {k: set() for k in ts}
            for _ in range(n):
                for k, js in (("main", m), ("head", h), ("main_copy", m2)):
                    dt, out = node_time(js)
                    ts[k].append(dt)
                    outs[k].add(out)
            med = {k: statistics.median(v) for k, v in ts.items()}
            print(f"{w}: median main {med['main']:.3f}s head {med['head']:.3f}s "
                  f"main_copy {med['main_copy']:.3f}s | head/main {med['head'] / med['main']:.3f} "
                  f"A/A {med['main_copy'] / med['main']:.3f} | outputs {sorted(set().union(*outs.values()))}")
            print(f"   runs main {[round(x, 3) for x in ts['main']]}")
            print(f"   runs head {[round(x, 3) for x in ts['head']]}")


if __name__ == "__main__":
    main()
