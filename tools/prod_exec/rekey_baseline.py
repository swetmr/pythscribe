#!/usr/bin/env python3
"""Re-key a prod_exec baseline to the crate-hash-free region keys (`regions.demangle` / `canonical_v0`).

A baseline written before the #534-gates key fix (or merged in from a branch that still used raw v0 keys) carries
`Cs<StableCrateId hash>_` crate roots and raw back-references in every region key. This rewrites each unit key's
`<fn>` part to its canonical name, keeping the unit set, file, text hash and ordinal; it refuses a key whose v0 name
does not parse and a re-key that would collapse two units. Idempotent: an already-canonical baseline is unchanged
(no repin entry is added).

    python tools/prod_exec/rekey_baseline.py [path/to/prod_exec_baseline.json] --reason TEXT
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
import regions as R  # noqa: E402


def rekey(base: dict) -> tuple[dict, int]:
    new: dict[str, dict] = {}
    n = 0
    for key, u in base["unevidenced"].items():
        if u.get("fn"):  # a region unit, or an emitted-arm unit (`<region key>|arm:<arm>#<k>`)
            fn = u["fn"]
            if not key.startswith(fn + "|"):
                raise SystemExit(f"[rekey] key does not start with its fn: {key}")
            if fn.startswith("_R"):
                R._V0(fn).symbol()  # must parse: never a silent pass-through
            cfn = R.demangle(fn)
            nk = cfn + key[len(fn):]
            n += nk != key
            u = {**u, "fn": cfn}
        else:
            nk = key
        if nk in new:
            raise SystemExit(f"[rekey] two units collapse to {nk}")
        new[nk] = u
    return {**base, "unevidenced": dict(sorted(new.items()))}, n


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", nargs="?", default=str(ROOT / "tests" / "differential" / "wasm_net" / "prod_exec_baseline.json"))
    ap.add_argument("--reason", required=True)
    a = ap.parse_args()
    p = Path(a.path)
    base = json.loads(p.read_text(encoding="utf-8"))
    out, n = rekey(base)
    if n == 0:
        print("[rekey] already canonical: unchanged")
        return 0
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=str(ROOT)).stdout.strip()
    out["repins"] = base.get("repins", []) + [{"date": dt.date.today().isoformat(), "head": head[:12], "reason": a.reason,
                                              "added": [], "removed_stale": [], "removed_gone": [], "rekeyed": n}]
    p.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"[rekey] {n} region keys renamed ({len(out['unevidenced'])} units, 0 added, 0 removed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
