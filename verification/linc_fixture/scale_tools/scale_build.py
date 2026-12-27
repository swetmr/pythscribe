"""Build the Lean generated from a set of LINC inputs in a throwaway lake package, under the repo's peak reader.
usage: scale_build.py <worktree> <inputs dir> <pkg dir>"""
import os
import shutil
import sys
import time
from pathlib import Path

wt, inputs, pkg = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
sys.path.insert(0, str(wt / "verification"))
sys.path.insert(0, str(wt / "scripts"))
import gen_linc_lean as g  # noqa: E402
import lean_ram_gate as ram  # noqa: E402

pkg.mkdir(parents=True, exist_ok=True)
for k, v in [a.split("=") for a in sys.argv[4:]]:
    setattr(g, k, int(v))
shutil.copy(wt / "verification" / "LincAdmission.lean", pkg)
shutil.copy(wt / "verification" / "lean-toolchain", pkg)
data = g.read_inputs({k: inputs / (k + ".json") for k in g.REAL})
t0 = time.time()
files = g.render(data, "synthetic")
g.write_files(files, pkg)
print(f"generated {len(files)} files, {sum(len(v) for v in files.values()) // 1024} KiB, {time.time() - t0:.1f} s")
(pkg / "lakefile.toml").write_text(
    'name = "LincScale"\ndefaultTargets = ["LincObserved"]\nleanOptions = { maxHeartbeats = 60000 }\n'
    '[[lean_lib]]\nname = "LincAdmission"\n[[lean_lib]]\nname = "LincData"\n[[lean_lib]]\nname = "LincObserved"\n'
    + g.roots_line(files) + "\n", encoding="utf-8")
os.environ["LEAN_NUM_THREADS"] = "1"
t0 = time.time()
rc, proc_mb, tree_mb = ram.run_peak(["lake", "build", "LincObserved"], pkg, pkg / "build.log", ram.TREE_BUDGET_MB)
print(f"build: rc={rc} largest-process={proc_mb} MB tree={tree_mb} MB {time.time() - t0:.0f} s")
log = (pkg / "build.log").read_text(encoding="utf-8", errors="replace")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
errs = [ln for ln in log.splitlines() if "error" in ln or "Built" in ln and "s)" in ln]
def secs(ln):  # "(3.9s)" or "(353ms)"
    t = ln.split("(")[-1].rstrip(")")
    return float(t[:-2]) / 1000 if t.endswith("ms") else float(t.rstrip("s"))


slow = sorted(((secs(ln), ln) for ln in errs if "Built" in ln), reverse=True)[:5]
for _, ln in slow:
    print("  " + ln)
for ln in [e for e in errs if "error" in e][:12]:
    print("  " + ln[:300])
print(log[-300:])
