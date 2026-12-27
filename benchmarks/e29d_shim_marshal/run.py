"""Run the shim list-marshalling microbench (bench.mjs): the shim at a base revision vs the working tree, with the
base loaded twice (its A/A row is the harness's own noise band).

  PYTHSCRIBE_PYTHS=<release pyths> python benchmarks/e29d_shim_marshal/run.py --base origin/main [--rounds 21]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))


def _rev(d: Path, rev: str) -> Path:
    src = subprocess.run(["git", "show", f"{rev}:pythscribe/ffi/list_buffer.mjs"], cwd=ROOT, check=True,
                         capture_output=True, text=True).stdout
    p = d / f"rev_{rev.replace('/', '_')}.mjs"
    p.write_text(src, encoding="utf-8")
    return p


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--rounds", type=int, default=21)
    ap.add_argument("--also", action="append", default=[], help="another revision of the shim, as its own variant")
    ap.add_argument("--raw", help="write every variant's raw per-round samples (ms per call) here, as JSON")
    ap.add_argument("--only", help="run only the cases whose name contains this text")
    a = ap.parse_args()
    from pythscribe.build import build_module
    d = Path(tempfile.mkdtemp(prefix="shim_bench_"))
    shutil.copy(HERE / "kernels.py", d / "kernels.py")
    build_module(d / "kernels.py", force=True, quiet=True)
    base = subprocess.run(["git", "show", f"{a.base}:pythscribe/ffi/list_buffer.mjs"], cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout
    (d / "base.mjs").write_text(base, encoding="utf-8")
    (d / "base_aa.mjs").write_text(base, encoding="utf-8")
    cfg = {"art": str(d / "__pythscribe__"), "rounds": a.rounds,
           "variants": [{"label": "base", "shim": (d / "base.mjs").as_uri()},
                        {"label": "base-AA", "shim": (d / "base_aa.mjs").as_uri()},
                        *[{"label": rev, "shim": _rev(d, rev).as_uri()} for rev in a.also],
                        {"label": "head", "shim": (ROOT / "pythscribe" / "ffi" / "list_buffer.mjs").as_uri()}]}
    (d / "cfg.json").write_text(json.dumps(cfg), encoding="utf-8")
    env = dict(os.environ, **({"E29D_BENCH_ONLY": a.only} if a.only else {}))
    p = subprocess.run(["node", "--expose-gc", str(HERE / "bench.mjs"), str(d / "cfg.json")], capture_output=True,
                       text=True, check=True, env=env)
    res = json.loads(p.stdout)
    if a.raw:
        Path(a.raw).write_text(json.dumps({"rounds": res["rounds"], "variants": [v["label"] for v in cfg["variants"]],
                                           "rows": [{"case": r["case"], "raw": r["raw"]} for r in res["rows"]]}, indent=1),
                               encoding="utf-8")
    extra = [v["label"] for v in cfg["variants"][2:-1]]
    print("| case | base ms | head ms | A/A median [min, max] | "
          + "".join(f"{x}/base median [min, max] | " for x in extra) + "head/base median [min, max] |")
    print("|---|---|---|---|" + "---|" * len(extra) + "---|")
    for r in res["rows"]:
        ms = dict(r["ms"])
        q = {x[0]: x[1:] for x in r["ratio"]}
        aa, hd = q["base-AA"], q["head"]
        cells = "".join(f"{q[x][0]:.3f} [{q[x][1]:.3f}, {q[x][2]:.3f}] | " for x in extra)
        print(f"| {r['case']} | {ms['base']:.4f} | {ms['head']:.4f} | {aa[0]:.3f} [{aa[1]:.3f}, {aa[2]:.3f}] | "
              f"{cells}{hd[0]:.3f} [{hd[1]:.3f}, {hd[2]:.3f}] |")
    print(f"rounds={res['rounds']} checksum={res['checksum']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
