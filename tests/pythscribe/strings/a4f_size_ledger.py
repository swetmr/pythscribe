#!/usr/bin/env python3
"""A.4 A4-F: the size ledger of the codec unit (plan F.1 "its size-ledger row"; R-A4-57 / V-A4-20).

    python tests/pythscribe/strings/a4f_size_ledger.py           # print the measured row
    python tests/pythscribe/strings/a4f_size_ledger.py --write   # (re)write the committed ledger
    python tests/pythscribe/strings/a4f_size_ledger.py --check   # RED unless the committed ledger = the measurement

The row is measured from the COMMITTED blob (`crm/blob/num.wasm`, `crm/layout.json`) by the same reader the #534 size
rule uses (`scripts/crm/wasmscan.py`): the unit's bytes, its code and data, its stack need, and per entry the code it
reaches + the unit's data (the #534 per-routine measure); and the budget it is held to (the per-routine limit of
`recipe.json size_rule`, 64 KiB; the stack need <= CRM_need, so STACK_TOP is unmoved).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "scripts" / "crm"))
import wasmscan  # noqa: E402

CRM = REPO / "crates" / "pyths_codegen_wasm" / "src" / "crm"
LEDGER = Path(__file__).resolve().parent / "a4f_size_ledger.json"


def measure(blob_dir: Path = CRM / "blob", layout: Path = CRM / "layout.json") -> dict:
    lay = json.loads(layout.read_text(encoding="utf-8"))
    u = lay["units"]["num"]
    raw = (blob_dir / "num.wasm").read_bytes()
    m = wasmscan.parse(raw)
    data = sum(len(s.data) for s in m.data)
    code = sum(len(b.code) for b in m.bodies)
    entries = {}
    for e, x in u["entries"].items():
        fi = m.export_func(x["symbol"])
        reach = set(wasmscan.reachable(m, fi))
        entries[e] = {"symbol": x["symbol"], "need": x["need"],
                      "reach_code_plus_data": sum(len(b.code) for b in m.bodies if b.index in reach) + data}
    recipe = json.loads((REPO / "scripts" / "crm" / "recipe.json").read_text(encoding="utf-8"))
    return {
        "unit": "num",
        "consumer": u["consumer"],
        "crate": "crates/pyths_numtext",
        "wasm_bytes": len(raw),
        "code_bytes": code,
        "data_bytes": data,
        "range": [lay["ranges"]["NUM"]["start"], lay["ranges"]["NUM"]["end"]],
        "need": u["need"],
        "crm_need": lay["needs"]["CRM_need"],
        "entries": entries,
        "budget_per_routine_bytes": recipe["size_rule"]["per_routine_bytes"],
    }


def problems(row: dict, ledger: dict) -> list[str]:
    out = []
    if row != ledger:
        for k in sorted(set(row) | set(ledger)):
            if row.get(k) != ledger.get(k):
                out.append(f"size ledger `{k}`: measured {row.get(k)!r}, ledger {ledger.get(k)!r}")
    for e, x in row["entries"].items():
        if x["reach_code_plus_data"] > row["budget_per_routine_bytes"]:
            out.append(f"num_{e} reaches {x['reach_code_plus_data']} B > the {row['budget_per_routine_bytes']} B budget")
    if row["need"] > row["crm_need"]:
        out.append(f"NUM_need {row['need']} > CRM_need {row['crm_need']} (STACK_TOP would move)")
    return out


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    row = measure()
    if "--write" in argv:
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        LEDGER.write_text(json.dumps(row, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"a4f-size-ledger: wrote {LEDGER.relative_to(REPO)}")
        return 0
    if "--check" in argv:
        p = problems(row, json.loads(LEDGER.read_text(encoding="utf-8")))
        for x in p:
            print(f"a4f-size-ledger: RED -- {x}", file=sys.stderr)
        if not p:
            print(f"a4f-size-ledger: OK -- num.wasm {row['wasm_bytes']} B, need {row['need']} B")
        return 1 if p else 0
    print(json.dumps(row, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
