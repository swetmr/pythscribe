#!/usr/bin/env python3
"""`pyths compile --target js` of every program of a directory of `.ps` files (the differential corpus as
run.mjs writes it) by two binaries: counts the programs and lists every one whose emitted JS differs.

Usage: compile_identity.py --a PATH --b PATH --dir DIR [--jobs N]
       compile_identity.py --emitted DIR_A DIR_B   (compare the `<id>.js` files two run.mjs trees already wrote)
"""
import argparse
import concurrent.futures as cf
import subprocess
import sys
from pathlib import Path


def emit(binpath, ps):
    p = subprocess.run([binpath, "compile", "--target", "js", "--stdout", str(ps)],
                       capture_output=True, timeout=300)
    return p.returncode, p.stdout


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a")
    ap.add_argument("--b")
    ap.add_argument("--dir")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--emitted", nargs=2)
    a = ap.parse_args()
    if a.emitted:
        da, db = (Path(x) for x in a.emitted)
        pa = {p.name for p in da.glob("*.ps")}
        pb = {p.name for p in db.glob("*.ps")}
        both = sorted(pa & pb)
        differ = []
        for n in both:
            ja, jb = da / n.replace(".ps", ".js"), db / n.replace(".ps", ".js")
            if (ja.read_bytes() if ja.exists() else None) != (jb.read_bytes() if jb.exists() else None):
                differ.append(n)
        print(f"compile corpus programs differing {len(differ)}/{len(both)} "
              f"(programs only in A: {len(pa - pb)}, only in B: {len(pb - pa)})")
        for n in differ:
            print("  differs:", n)
        return 1 if differ or not both else 0
    progs = sorted(Path(a.dir).glob("*.ps"))

    def one(ps):
        return ps.name, emit(a.a, ps) == emit(a.b, ps)

    with cf.ThreadPoolExecutor(a.jobs) as ex:
        res = list(ex.map(one, progs))
    differ = [n for n, same in res if not same]
    print(f"compile corpus programs differing {len(differ)}/{len(res)}")
    for n in differ:
        print("  differs:", n)
    return 1 if differ or not res else 0


if __name__ == "__main__":
    sys.exit(main())
