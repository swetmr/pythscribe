#!/usr/bin/env python3
"""Run the bigint-completion SPOT witnesses (spots.py) through the SHIPPED path vs live CPython.

    PYTHS_ORACLE_PYTHON="py -3.14" python tests/differential/bigint/run_spots.py [--only ID ...]
        [--mutant flip:<ID>] [--json out.json]

Lanes: `js` = `pyths run prog.ps`; `pkg` = `pyths compile --target js` + node on runtime/src; `jswasm` = `pyths compile --target js+wasm --verbose` + node
(the npm js+wasm lane, the #358 twin re-run included); `pip` = the program under CPython with the
worktree's `pythscribe` on PYTHONPATH (`wasm(f)` on the data engine). Binary: $PYTHSCRIBE_PYTHS, else
target/release/pyths(.exe). Every process goes through tests/conformance/spawn.run_capped (1 GiB,
60 s, <= 4 at once).

The ratchet is TWO-SIDED against spots.PINNED_RED: exit 0 iff every pinned row is RED and every
other row is green. A pinned row that matches is a STALE PIN (RED); an unpinned row that differs
is a REGRESSION (RED).

Paired negative control: `--mutant flip:<ID>` perturbs the subject's stdout of row ID; on a green
row the run must go RED (a REGRESSION), on a pinned row it must stay RED (still differing).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lanes as L  # noqa: E402
import spots as S  # noqa: E402
from lanes import spawn  # noqa: E402

REPO = L.REPO
SCRATCH = REPO / "target" / "bigint_spots"
PYTHS = L.PYTHS
LANES = {"js": L.lane_js, "jswasm": L.lane_jswasm, "pkg": L.lane_pkg}
_oracle = L.oracle
_lane_pip = L.lane_pip


def run_spot(spot: dict, mutant: str | None) -> dict:
    work = SCRATCH / spot["id"]
    work.mkdir(parents=True, exist_ok=True)
    res = {"id": spot["id"], "gap": spot["gap"], "lanes": {}}
    if "oracle_program" in spot:  # the pip leg: CPython's value or a refusal naming the operation
        want = _oracle(spot["oracle_program"], work).splitlines()
        got, _ = _lane_pip(spot["program"], work)
        if mutant == f"flip:{spot['id']}":
            got = "MUTANT\n" + got
        lines = got.splitlines()
        ok = len(lines) == len(want)
        for w, g in zip(want, lines):
            if g == w:
                continue
            if g.startswith("REFUSED:") and spot["refusal_must_name"] in g:
                continue
            ok = False
        res["lanes"]["pip"] = {"ok": ok, "want": "\n".join(want), "got": got}
        res["ok"] = ok
        return res
    want = _oracle(spot["program"], work)
    ok_all = True
    for lane in spot["lanes"]:
        lw = work / lane
        lw.mkdir(exist_ok=True)
        got, admitted = LANES[lane](spot["program"], lw)
        if mutant == f"flip:{spot['id']}":
            got = "MUTANT\n" + got
        ok = got == want
        notes = []
        if lane == "jswasm":
            for fn in spot.get("admitted", []):
                if fn not in admitted:
                    ok = False
                    notes.append(f"{fn} not admitted to WASM")
            for fn in spot.get("not_admitted", []):
                if fn in admitted:
                    ok = False
                    notes.append(f"{fn} admitted to WASM")
        res["lanes"][lane] = {"ok": ok, "want": want, "got": got, "admitted": admitted, "notes": notes}
        ok_all &= ok
    res["ok"] = ok_all
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="+")
    ap.add_argument("--mutant")
    ap.add_argument("--json")
    a = ap.parse_args()
    if not PYTHS.exists():
        print(f"no pyths binary at {PYTHS}", file=sys.stderr)
        return 2
    rows = S.SPOTS + S.PIP_SPOTS
    ids = [r["id"] for r in rows]
    assert len(set(ids)) == len(ids), "duplicate spot id"
    for pid in S.PINNED_RED:
        if pid not in ids:
            print(f"PINNED_RED names unknown row {pid}", file=sys.stderr)
            return 2
    if a.mutant:
        kind, _, name = a.mutant.partition(":")
        if kind != "flip" or name not in ids:
            print(f"unknown mutant {a.mutant}", file=sys.stderr)
            return 2
    if a.only:
        rows = [r for r in rows if r["id"] in a.only]
    SCRATCH.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=spawn.jobs()) as ex:
        results = list(ex.map(lambda r: run_spot(r, a.mutant), rows))
    bad = 0
    for r in results:
        pinned = S.PINNED_RED.get(r["id"])
        if r["ok"] and pinned:
            verdict = f"STALE PIN (pinned RED {pinned}, now matches)"
            bad += 1
        elif r["ok"]:
            verdict = "green"
        elif pinned:
            verdict = f"RED (pinned {pinned})"
        else:
            verdict = "REGRESSION (unpinned row differs)"
            bad += 1
        r["verdict"] = verdict
        print(f"{r['id']:10s} {verdict}")
        if not r["ok"] or "STALE" in verdict:
            for lane, lr in r["lanes"].items():
                if not lr["ok"] or "STALE" in verdict:
                    print(f"    [{lane}] CPython: {lr['want'].strip()[:300]!r}")
                    print(f"    [{lane}] pyths  : {lr['got'].strip()[:300]!r} {lr.get('notes') or ''}")
    if a.json:
        Path(a.json).write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(f"\n{len(results)} rows; {sum(1 for r in results if r['ok'])} match CPython; "
          f"{sum(1 for r in results if r['id'] in S.PINNED_RED)} pinned RED; ratchet "
          + ("GREEN" if bad == 0 else f"RED ({bad})"))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
