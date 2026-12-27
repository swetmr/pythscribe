#!/usr/bin/env python3
"""LINC: list the call cells of a sweep run that are not EQUAL, per table entry, with the call's arguments, CPython's
outcome and head's (the input of an RCA: the SYMPTOMS of an eviction, grouped by entry).

    py -3.14 tests/linc/silent_cells.py R.json [--verdict VAL-SILENT,VAL-HANG] [--entry '^A:re\\.'] [--lane compile]
                                               [--max 12] [--counts]

Reads the same DIFFKIT results file as `verdicts.py` and re-uses its `call_verdict`; nothing here judges a value."""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "linc"))
sys.path.insert(0, str(REPO / "tests" / "differential"))
sys.path.insert(0, str(REPO / "tests"))
import verdicts as V  # noqa: E402


def _catalogues():
    src = (REPO / "tests" / "differential" / "generators" / "linc.py").read_text(encoding="utf-8")
    ns: dict = {}
    for name in ("CATALOGUE", "SMALL", "TINY", "COMPLEX"):
        m = re.search(rf"^{name} = (\[.*?\])\n", src, re.S | re.M)
        ns[name] = eval(m.group(1))  # (the generator's own literal lists)
    return ns


def args_of(pid: str, cat: dict) -> str:
    if pid == "C0":
        return ""
    k, _, rest = pid.partition(".")
    if k == "C1" and rest[:1] == "z" and rest[1:].isdigit():
        return cat["COMPLEX"][int(rest[1:])]
    ix = [int(x) for x in rest.split(".")] if rest and all(x.isdigit() for x in rest.split(".")) else None
    if ix is None:
        return "?"
    if k == "CT":
        return "type of (" + ([""] + cat["CATALOGUE"])[ix[0]] + ")"
    if k == "C1":
        return cat["CATALOGUE"][ix[0]]
    if k == "C2":
        return ", ".join(cat["SMALL"][i] for i in ix)
    if k == "C3":
        return ", ".join(cat["TINY"][i] for i in ix)
    return "?"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("results", nargs="+")
    ap.add_argument("--verdict", default="VAL-SILENT,VAL-HANG")
    ap.add_argument("--entry", default=".")
    ap.add_argument("--lane", default="compile")
    ap.add_argument("--max", type=int, default=12)
    ap.add_argument("--counts", action="store_true")
    a = ap.parse_args(argv)
    want, ent, cat = set(a.verdict.split(",")), re.compile(a.entry), _catalogues()
    per: dict = collections.defaultdict(list)
    for path in a.results:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        for r in doc["records"]:
            axis, owner, name, pid = V.entry(r["id"])
            if not pid.startswith(V.CALL) or (a.lane and r.get("lane") != a.lane):
                continue
            key = f"{axis}:{owner}.{name}"
            if not ent.search(key):
                continue
            v = V.call_verdict(r, key)
            if v in want:
                per[key].append((pid, v, str(r["cpython"].get("repr", ""))[:150], str(r["got"].get("repr", r["got"].get("detail", "")))[:150]))
    for key in sorted(per):
        rows = per[key]
        print(f"{key}: {len(rows)} cell(s)")
        if a.counts:
            continue
        for pid, v, w, h in rows[:a.max]:
            print(f"    {pid:10s} ({args_of(pid, cat)})  {v}\n        cpython {w}\n        head    {h}")
        if len(rows) > a.max:
            print(f"    ... {len(rows) - a.max} more")
    print(f"[silent_cells] {sum(len(x) for x in per.values())} cell(s) over {len(per)} entr(ies)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
