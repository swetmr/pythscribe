"""Prove a regenerated wasm_net `baseline.json` never LOOSENED relative to a parent baseline.

Used when the ratchet file is regenerated on a MERGED tree (both parents re-pinned it, so a textual
merge is meaningless and a hand-made union could silently loosen a cell). Every ARM of every row that
exists in the parent is compared cell by cell with the regenerated file:

  * status : parent not-WORSE -> new WORSE is a LOOSENING (STOP); parent WORSE -> new ok is an IMPROVEMENT (listed)
  * counts : ovf / gaps / mism / bnd may only stay equal or SHRINK; any growth is a LOOSENING
  * arms   : an arm the parent pinned that the new file lacks is a LOOSENING (a cell vanished)
  * rows   : a parent row missing from the new file is a LOOSENING (the corpus shrank)
  * tags   : a row RED in BOTH files must keep the parent's tag (an issue pin may not be silently re-labelled)

Exit 0 only when NO cell loosened against the parent. Usage:

  python baseline_compare.py <parent.json> <new.json> [--label main]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

WORSE = ("RED", "REFUSED", "compile-fail", "arm-failed", "missing")
COUNTS = ("ovf", "gaps", "mism", "bnd")


def compare(parent: dict, new: dict, label: str) -> tuple[list[str], list[str], list[str]]:
    loosened, improved, same = [], [], []
    ps, ns = parent.get("state", {}), new.get("state", {})
    for rid in sorted(ps):
        if rid not in ns:
            loosened.append(f"{rid}: row pinned on {label} is MISSING from the regenerated baseline")
            continue
        parms, narms = ps[rid].get("arms", {}), ns[rid].get("arms", {})
        for arm in sorted(parms):
            p = parms[arm]
            n = narms.get(arm)
            if n is None:
                loosened.append(f"{rid}[{arm}]: arm pinned on {label} is MISSING")
                continue
            cells = []
            p_bad, n_bad = p["status"] in WORSE, n["status"] in WORSE
            if p["status"] != n["status"]:
                if n_bad and not p_bad:
                    loosened.append(f"{rid}[{arm}] status {p['status']} -> {n['status']}")
                elif p_bad and not n_bad:
                    cells.append(f"status {p['status']} -> {n['status']}")
                elif p_bad and n_bad:
                    # both bad (e.g. RED -> REFUSED): a different failure, not a tightening -- report as loosened
                    loosened.append(f"{rid}[{arm}] status {p['status']} -> {n['status']} (bad -> different bad)")
                else:
                    same.append(f"{rid}[{arm}] status {p['status']} -> {n['status']} (both non-worse)")
            for k in COUNTS:
                pv, nv = p.get(k, 0), n.get(k, 0)
                if nv > pv:
                    loosened.append(f"{rid}[{arm}] {k} {pv} -> {nv}")
                elif nv < pv:
                    cells.append(f"{k} {pv} -> {nv}")
            if cells:
                improved.append(f"{rid}[{arm}] " + ", ".join(cells))
        # a row RED on both sides keeps the parent's tag (issue pins are not re-labelled by a merge)
        ptag, ntag = parent.get("tags", {}).get(rid), new.get("tags", {}).get(rid)
        p_red = any(a["status"] in WORSE for a in parms.values())
        n_red = any(a["status"] in WORSE for a in narms.values())
        if p_red and n_red and ptag and ntag != ptag:
            loosened.append(f"{rid}: tag {ptag!r} on {label} -> {ntag!r} (pin re-labelled)")
    if new.get("rows", 0) < parent.get("rows", 0):
        loosened.append(f"rows {parent.get('rows')} -> {new.get('rows')} (corpus shrank)")
    if new.get("calls", 0) < parent.get("calls", 0):
        loosened.append(f"calls {parent.get('calls')} -> {new.get('calls')} (corpus shrank)")
    return loosened, improved, same


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    label = argv[argv.index("--label") + 1] if "--label" in argv else Path(argv[1]).stem
    parent = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    new = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
    loosened, improved, same = compare(parent, new, label)
    p_rows, n_rows = len(parent.get("state", {})), len(new.get("state", {}))
    print(f"[baseline_compare] parent={label} rows={p_rows} tags={len(parent.get('tags', {}))} | "
          f"new rows={n_rows} tags={len(new.get('tags', {}))} | rows new-only={n_rows - len(set(parent.get('state', {})) & set(new.get('state', {})))}")
    print(f"[baseline_compare] cells compared on {len(set(parent.get('state', {})) & set(new.get('state', {})))} shared rows")
    print(f"[baseline_compare] IMPROVED cells (parent RED/count -> better): {len(improved)}")
    for x in improved:
        print(f"  + {x}")
    if same:
        print(f"[baseline_compare] non-worse status relabels: {len(same)}")
        for x in same:
            print(f"  = {x}")
    if loosened:
        print(f"[baseline_compare] STOP -- {len(loosened)} cell(s) LOOSENED vs {label}:")
        for x in loosened:
            print(f"  - {x}")
        return 1
    print(f"[baseline_compare] OK -- no cell loosened vs {label}; every pinned row/arm/count is equal or better")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
