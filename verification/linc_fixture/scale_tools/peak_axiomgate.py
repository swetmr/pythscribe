"""Peak RAM of the repo's axiomgate exe replaying modules of a built throwaway package.
usage: peak_axiomgate.py <worktree> <pkg dir> [module ...]   (default: every built module)"""
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
wt, pkg = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(wt / "verification"))
import lean_ram_gate as ram  # noqa: E402

exe = str(wt / "verification" / ".lake" / "build" / "bin" / "axiomgate")
mods = sys.argv[3:] or sorted(p.stem for p in (pkg / ".lake" / "build" / "lib" / "lean").glob("*.olean"))
t0 = time.time()
rc, proc_mb, tree_mb = ram.run_peak(["lake", "env", exe] + mods, pkg, pkg / "axiomgate.log", 12000)
print(f"axiomgate over {len(mods)} modules: rc={rc} largest-process={proc_mb} MB (budget {ram.PEAK_BUDGET_MB['axiomgate']}) "
      f"{time.time() - t0:.0f} s")
print((pkg / "axiomgate.log").read_text(encoding="utf-8", errors="replace")[-300:])
