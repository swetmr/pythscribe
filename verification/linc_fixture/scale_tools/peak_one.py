"""Peak RAM and time of `lake env lean <module>.lean` for each named module of a built package.
usage: peak_one.py <worktree> <pkg dir> <module> ..."""
import os
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
wt, pkg = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(wt / "verification"))
import lean_ram_gate as ram  # noqa: E402

os.environ["LEAN_NUM_THREADS"] = "1"
for mod in sys.argv[3:]:
    t0 = time.time()
    rc, proc_mb, tree_mb = ram.run_peak(["lake", "env", "lean", mod + ".lean"], pkg, pkg / f"peak_{mod}.log", 12000)
    tail = (pkg / f"peak_{mod}.log").read_text(encoding="utf-8", errors="replace")[-200:].replace("\n", " | ")
    print(f"{mod}: rc={rc} largest-process={proc_mb} MB {time.time() - t0:.0f} s {tail}")
