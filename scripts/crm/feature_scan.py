"""#534: the `crm-feature-scan` gate (requirements §4.2, NC-C15).

    python scripts/crm/feature_scan.py               # every committed blob module
    python scripts/crm/feature_scan.py A.wasm B.wasm # the named modules

RED unless every module is MVP-only (an instruction-level walk: every opcode in the WebAssembly 1.0
set, MVP block types and encodings), has no imported or exported mutable global, no table / element /
start section, no `call_indirect`, no `producers` / `target_features` custom section, and no `.debug_*` (DWARF)
custom section.
`__stack_pointer` is a DEFINED internal global in a non-relocatable link, which is MVP: no allowance.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wasmscan  # noqa: E402

ROOT = Path(os.environ.get("PYTHS_CRM_ROOT") or Path(__file__).resolve().parents[2])
BLOB_DIR = ROOT / "crates" / "pyths_codegen_wasm" / "src" / "crm" / "blob"


def scan(paths: list[Path]) -> list[str]:
    problems = []
    if not paths:
        return [f"no module to scan under {BLOB_DIR}"]
    for p in paths:
        for v in wasmscan.feature_scan(p.read_bytes()):
            problems.append(f"{p.name}: {v}")
    return problems


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    paths = [Path(a) for a in args] if args else sorted(BLOB_DIR.glob("*.wasm"))
    problems = scan(paths)
    if problems:
        print(f"crm-feature-scan: RED ({len(problems)}):", file=sys.stderr)
        for x in problems:
            print("  " + x, file=sys.stderr)
        return 1
    print(f"crm-feature-scan: OK -- {len(paths)} module(s) MVP-only, no mutable-global import/export, no table, "
          "no producers/target_features/.debug_*")
    return 0


if __name__ == "__main__":
    sys.exit(main())
