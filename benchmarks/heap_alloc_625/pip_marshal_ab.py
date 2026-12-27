"""The pip argument marshaller's success path, main vs head: `ServerKernel.call` of a kernel with two list params
and one str param (every argument allocation goes through the host allocation rule), `--rounds` samples per build,
each the wall time of `--iters` calls, the builds interleaved in separate processes (order alternating per round).
Writes the DIFFKIT perf SAMPLES file (`python3.14 tests/differential/diffkit perf <out>` judges it).

  python3.14 benchmarks/heap_alloc_625/pip_marshal_ab.py --main <pyths>:<tree> --head <pyths>:<tree> --out S.json
"""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

KERNEL = '''
def lists(xs: list[int], ys: list[float]) -> int:
    return len(xs) + len(ys)
'''
ONE = r'''
import sys, time
sys.path.insert(0, sys.argv[1])
from pythscribe.runtime import ServerKernel
k = ServerKernel.from_wasm(open(sys.argv[2], "rb").read(), name="m")
n, iters = int(sys.argv[3]), int(sys.argv[4])
xs, ys = list(range(n)), [0.5] * n
for _ in range(50):
    k.call("lists", ["list[int]", "list[float]"], [xs, ys], return_type="int")
t = time.perf_counter_ns()
for _ in range(iters):
    k.call("lists", ["list[int]", "list[float]"], [xs, ys], return_type="int")
print(time.perf_counter_ns() - t)
'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--main", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--rounds", type=int, default=9)
    ap.add_argument("--iters", type=int, default=2000)
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    builds = {"main": a.main.split(":", 1), "head": a.head.split(":", 1)}
    rows = []
    with tempfile.TemporaryDirectory() as w:
        w = Path(w)
        (w / "one.py").write_text(ONE)
        wasm = {}
        for name, (pyths, tree) in builds.items():
            ps = w / f"{name}.ps"
            ps.write_text(KERNEL)
            subprocess.run([pyths, "compile", str(ps), "--target", "wasm", "-o", str(w / f"{name}.js")], check=True,
                           capture_output=True)
            wasm[name] = w / f"{name}.wasm"
        for n in (4, 1000, 100000):
            s = {"main": [], "head": []}
            iters = a.iters if n < 100000 else max(1, a.iters // 50)
            for r in range(a.rounds):
                for name in (("main", "head") if r % 2 == 0 else ("head", "main")):
                    out = subprocess.run([a.python, str(w / "one.py"), builds[name][1], str(wasm[name]), str(n),
                                          str(iters)], check=True, capture_output=True, text=True).stdout
                    s[name].append(int(out.split()[0]))
            rows.append({"id": f"lists_n{n}", "ops": iters, "main_ns": s["main"], "head_ns": s["head"]})
            print(f"lists_n{n}", sorted(s["main"])[a.rounds // 2], sorted(s["head"])[a.rounds // 2], flush=True)
    Path(a.out).write_text(json.dumps({"rows": rows}, indent=1))


if __name__ == "__main__":
    main()
