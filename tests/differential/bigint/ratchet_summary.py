#!/usr/bin/env python3
"""The per-refactor merge gate's corpus comparison (user, plan §9): 0 lost matches, diverge not rising.

    python tests/differential/bigint/ratchet_summary.py summarize <harness --json dir> <out.json>
    python tests/differential/bigint/ratchet_summary.py compare <base.json> <cand.json>

`summarize` reduces the five `tests/conformance/harness.py <corpus> --json` files to
{corpus: {program: {path: status}}} (autotester: {program: {"run": "pass N/M"}}).
`compare` prints every moved program and exits 1 on a LOST match (match/pass/offwasm -> anything
else, or an autotester per-check count drop) or a rising diverge count. Control: compare a
summary against a copy with one `match` flipped to `diverge` -> RED.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

CORPORA = ["micropython", "nuitka_basics", "rustpython", "p2w_golden", "autotester"]
GOOD = {"match", "offwasm", "deviation"}


def summarize(src: Path, out: Path) -> None:
    res = {}
    for c in CORPORA:
        d = json.loads((src / f"{c}.json").read_text(encoding="utf-8"))
        rows = {}
        for prog, r in d.items():
            if c == "autotester":
                run = r.get("run", {})
                rows[prog] = {"run": f"{run.get('status')} {run.get('matched')}/{run.get('total')}"}
            else:
                rows[prog] = {p: r[p]["status"] for p in ("js", "wasm") if isinstance(r.get(p), dict)}
        res[c] = rows
    out.write_text(json.dumps(res, indent=0, sort_keys=True), encoding="utf-8")


def counts(rows: dict, path: str, status: str) -> int:
    return sum(1 for r in rows.values() if r.get(path) == status)


def compare(base: Path, cand: Path) -> int:
    b = json.loads(base.read_text(encoding="utf-8"))
    c = json.loads(cand.read_text(encoding="utf-8"))
    bad = 0
    for corpus in CORPORA:
        rb, rc = b[corpus], c[corpus]
        lost, moved = [], []
        for prog in sorted(set(rb) | set(rc)):
            sb, sc = rb.get(prog, {}), rc.get(prog, {})
            if sb == sc:
                continue
            moved.append(f"{prog}: {sb} -> {sc}")
            for path in set(sb) | set(sc):
                x, y = sb.get(path, "<absent>"), sc.get(path, "<absent>")
                if corpus == "autotester":
                    def m(s):
                        try:
                            return int(s.split()[1].split("/")[0])
                        except Exception:  # noqa: BLE001
                            return -1
                    if m(y) < m(x) or (x.startswith("pass") and not y.startswith("pass")):
                        lost.append(f"{prog}[{path}] {x} -> {y}")
                elif x in GOOD and y not in GOOD:
                    lost.append(f"{prog}[{path}] {x} -> {y}")
        div = {}
        if corpus != "autotester":
            for path in ("js", "wasm"):
                div[path] = (counts(rb, path, "diverge"), counts(rc, path, "diverge"))
                if div[path][1] > div[path][0]:
                    bad += 1
                    print(f"RED {corpus}: diverge rose on {path}: {div[path][0]} -> {div[path][1]}")
        print(f"{corpus}: {len(moved)} moved, {len(lost)} lost, diverge {div}")
        for mv in moved:
            print("    moved " + mv)
        for lo in lost:
            print("    LOST  " + lo)
        bad += len(lost)
    print("merge-gate corpus comparison: " + ("GREEN" if bad == 0 else f"RED ({bad})"))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    if sys.argv[1] == "summarize":
        summarize(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        sys.exit(compare(Path(sys.argv[2]), Path(sys.argv[3])))
