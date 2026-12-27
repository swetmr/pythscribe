"""#493a M2 list-marshalling microbench: paired, interleaved, A/A-banded (see README.md).

    python benchmarks/m2_marshal/run.py --pyths main=<pyths built at dev main> \
        --pyths pre=<pyths before the change> --pyths head=target/release/pyths.exe

The FIRST `--pyths` is the baseline. It is compiled TWICE (`<label>` and `<label>-AA`): two
independent glue modules of one compiler, so the A/A row measures the harness's own noise band.
Every variant compiles `kernels.ps` with `--target js+wasm` (the shipped glue), its runtime imports
rewired to the in-repo runtime (as tests/differential/wasm_net does). One node process times every
variant interleaved (bench.mjs); this script reports, per case and per variant, the median of the
PAIRED per-round ratios variant/baseline, with the worst (max) and best (min) round ratio beside it
(T15), and the untimed validation (each variant's read-back reprs + value hash).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RUNTIME_INDEX = ROOT / "runtime" / "src" / "index.js"
BUILD = HERE / ".build"


def rewire(path: Path) -> None:
    js = path.read_text(encoding="utf-8")
    js = re.sub(r'from\s+["\']pyths-runtime["\']', f'from "{RUNTIME_INDEX.as_uri()}"', js)
    js = re.sub(
        r'from\s+["\']pyths-runtime/([\w/.-]+)["\']',
        lambda m: f'from "{(RUNTIME_INDEX.parent / (m.group(1) + ".js")).resolve().as_uri()}"',
        js,
    )
    path.write_text(js, encoding="utf-8")


def compile_variant(label: str, pyths: Path) -> Path:
    out = BUILD / label
    out.mkdir(parents=True, exist_ok=True)
    out_js = out / "kernels.js"
    env = {**os.environ, "PYTHS_NO_CACHE": "1"}
    r = subprocess.run([str(pyths), "compile", str(HERE / "kernels.ps"), "--target", "js+wasm", "-o", str(out_js), "--verbose"],
                       env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    log = (r.stdout or "") + (r.stderr or "")
    if r.returncode != 0:
        sys.exit(f"{label}: compile failed\n{log}")
    admitted = set(re.findall(r"WASM: (\w+)", re.sub(r"\x1b\[[0-9;]*m", "", log)))
    if not {"rf", "ri", "rb", "wf"} <= admitted:
        sys.exit(f"{label}: not every kernel was admitted to WASM ({sorted(admitted)}); the bench would time the JS path\n{log}")
    for f in (out_js, out / "kernels.glue.js"):
        rewire(f)
    return out / "kernels.glue.js"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyths", action="append", required=True, help="label=path (the first one is the baseline)")
    ap.add_argument("--n", type=int, default=200_000)
    ap.add_argument("--rounds", type=int, default=31)
    ap.add_argument("--warmup", type=int, default=5)
    ap.add_argument("--json", type=Path, help="also write the raw result here")
    a = ap.parse_args()
    if a.rounds < 15:
        sys.exit("--rounds must be >= 15 (median-of->=15)")
    pairs = [p.split("=", 1) for p in a.pyths]
    base = pairs[0][0]
    variants = [{"label": base, "glue": compile_variant(base, Path(pairs[0][1])).as_uri()},
                {"label": base + "-AA", "glue": compile_variant(base + "-AA", Path(pairs[0][1])).as_uri()}]
    variants += [{"label": lab, "glue": compile_variant(lab, Path(p)).as_uri()} for lab, p in pairs[1:]]
    cfg = {"runtime": RUNTIME_INDEX.as_uri(), "n": a.n, "rounds": a.rounds, "warmup": a.warmup, "variants": variants}
    cfg_path = BUILD / "config.json"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    r = subprocess.run(["node", "--expose-gc", "--max-old-space-size=4096", str(HERE / "bench.mjs"), str(cfg_path)],
                       capture_output=True, text=True, encoding="utf-8", check=False)
    if r.returncode != 0:
        sys.exit(f"bench.mjs failed:\n{r.stderr}")
    res = json.loads(r.stdout.strip().splitlines()[-1])
    if a.json:
        a.json.write_text(json.dumps(res, indent=1), encoding="utf-8")
    labels = [v["label"] for v in variants]
    print(f"n={res['n']} rounds={res['rounds']} (paired per-round ratios vs `{base}`; checksum {res['checksum']:.6g})\n")
    print("| case | " + " | ".join(f"{l} ms" for l in labels) + " | " + " | ".join(f"{l}/{base} median [min, max]" for l in labels[1:]) + " |")
    print("|---|" + "---|" * (2 * len(labels) - 1))
    for case, by in res["samples"].items():
        meds = [statistics.median(by[l]) for l in labels]
        cells = []
        for l in labels[1:]:
            rat = [x / y for x, y in zip(by[l], by[base])]
            cells.append(f"{statistics.median(rat):.3f} [{min(rat):.3f}, {max(rat):.3f}]")
        print(f"| {case} | " + " | ".join(f"{m:.2f}" for m in meds) + " | " + " | ".join(cells) + " |")
    print("\nvalidation (untimed; read-back reprs + value hash per variant):")
    for case, by in res["validation"].items():
        print(f"  {case}")
        for l in labels:
            v = by[l]
            print(f"    {l:>10}: ret={v['ret']} reprs={v['reprs']} hash={v['valueHash']} first={v['first']} last={v['last']}")


if __name__ == "__main__":
    main()
