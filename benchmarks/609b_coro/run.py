"""609b perf gate driver: bench.ps compiled by main (the JS form) and by the candidate TWICE -- as is
(the JS form, `cand`, which must be byte-identical to main's) and with the coroutine-protocol evidence
line appended (`proto`, protocol mode) -- each against its OWN runtime tree, run main / cand / proto /
main INTERLEAVED for --rounds rounds. Per cell: median ms, ratio = cand / main and proto / main, and the
A/A ratio main(2nd) / main(1st) (the noise band). A cell is RED when a ratio > THRESHOLD + |aa - 1|
(THRESHOLD 1.2, the 609b merge gate's "about 1.2x of main").

  python benchmarks/609b_coro/run.py --main-bin <pyths @ main> --main-root <main runtime/ tree> \
      [--cand-bin target/release/pyths] [--cand-root runtime] [--rounds 7] [--out r.json]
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
EVIDENCE = ("\nasync def _evidence():\n    return 0\n_c = _evidence()\ntry:\n    _c.send(None)\n"
            "except StopIteration:\n    pass\n")


def build(pyths, root, work, tag, evidence):
    d = pathlib.Path(work) / tag
    d.mkdir(parents=True, exist_ok=True)
    src = d / "bench.ps"
    text = (HERE / "bench.ps").read_text(encoding="utf-8")
    src.write_text(text + (EVIDENCE if evidence else ""), encoding="utf-8")
    out = d / "bench.mjs"
    r = subprocess.run([str(pathlib.Path(pyths).resolve()), "compile", str(src), "-o", str(out)],
                       capture_output=True, text=True, env=dict(os.environ, PYTHS_NO_CACHE="1"), timeout=120)
    if r.returncode != 0:
        sys.exit(f"{tag}: compile failed\n{r.stdout}\n{r.stderr}")
    root = pathlib.Path(root).resolve()
    js = out.read_text(encoding="utf-8")
    emitted = js
    js = js.replace('from "pyths-runtime/asyncio"', f'from "{root.as_uri()}/asyncio.js"')
    js = js.replace('from "pyths-runtime"', f'from "{(root / "src").as_uri()}/index.js"')
    js = re.sub(r'from "pyths-runtime/([^"]+)"', lambda m: f'from "{(root / "src").as_uri()}/{m.group(1)}.js"', js)
    out.write_text(js, encoding="utf-8")
    return out, emitted


def run_once(mjs):
    r = subprocess.run(["node", str(mjs)], capture_output=True, text=True, timeout=300)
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
    ap.add_argument("--main-root", required=True)
    ap.add_argument("--cand-bin", default=str(REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths")))
    ap.add_argument("--cand-root", default=str(REPO / "runtime"))
    ap.add_argument("--rounds", type=int, default=7)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    with tempfile.TemporaryDirectory(dir=str(REPO / "target")) as work:
        m, m_js = build(a.main_bin, a.main_root, work, "main", False)
        c, c_js = build(a.cand_bin, a.cand_root, work, "cand", False)
        p, p_js = build(a.cand_bin, a.cand_root, work, "proto", True)
        same = m_js == c_js
        print(f"JS form byte-identical to main: {same}")
        assert "__pyCoroDef" in p_js and "__pyCoroDef" not in c_js, "the protocol switch did not flip"
        runs = {"main": [], "cand": [], "proto": [], "main2": []}
        for i in range(a.rounds):
            order = [("main", m), ("cand", c), ("proto", p), ("main2", m)]
            order = order[i % 4:] + order[:i % 4]
            for tag, mjs in order:
                runs[tag].append(run_once(mjs))
    res = {"js_form_byte_identical": same}
    red = []
    for name in runs["main"][0]:
        mm = statistics.median(r[name] for r in runs["main"])
        cc = statistics.median(r[name] for r in runs["cand"])
        pp = statistics.median(r[name] for r in runs["proto"])
        m2 = statistics.median(r[name] for r in runs["main2"])
        rc, rp, aa = cc / mm, pp / mm, m2 / mm
        res[name] = {"main_ms": round(mm, 3), "cand_ms": round(cc, 3), "proto_ms": round(pp, 3),
                     "cand_ratio": round(rc, 3), "proto_ratio": round(rp, 3), "aa": round(aa, 3)}
        band = THRESHOLD + abs(aa - 1)
        flag = "RED" if (rc > band or rp > band) else "ok"
        if flag == "RED":
            red.append(name)
        print(f"{name:14s} main {mm:9.2f} ms  cand {cc:9.2f} ({rc:4.2f})  proto {pp:9.2f} ({rp:4.2f})  "
              f"A/A {aa:4.2f}  {flag}")
    if a.out:
        pathlib.Path(a.out).write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    if red or not same:
        print("RED cells:", ", ".join(red) or "-", "| byte-identical:", same)
        sys.exit(1)
    print("609b perf gate: GREEN")


if __name__ == "__main__":
    main()
