#!/usr/bin/env python3
"""The dict / set core keeps its search state operation-local: no ported unit writes a module or closure variable.

    python3.14 tests/linc/core_state_scan.py               the scan of both runtime copies (exit 1 when RED)
    python3.14 tests/linc/core_state_scan.py --controls    the scan, then each planted violation (each must be RED)

CPython keeps a lookup's state (the probe position, `freeslot`, the table being searched, the hash) in the C frame of
the one function that searches and inserts (`Objects/dictobject.c::_Py_dict_lookup`, `insertdict`,
`Objects/setobject.c::set_lookkey`, `set_add_entry`, ...); a `__eq__` / `__hash__` it calls may run any container
operation, and cannot reach that state. The runtime's ports of those functions (UNITS below) must do the same: the scan
parses `runtime/src/runtime.js` and the vendored copy (tests/linc/core_state_scan.mjs, the pinned TypeScript parser)
and FAILS (RED) when
  S1  a unit writes an identifier it does not declare itself (a parameter or a local): module or closure state, which a
      re-entrant hook's nested operation would share (round four's `__pySlotActive`);
  S2  a unit is missing from a copy (the list is the port table of plans/RCA_linc8.md).
Writes to the container's own table (`idx.tab[i] = ...`) are the container's state, as in CPython, and allowed.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
COPIES = (REPO / "runtime" / "src" / "runtime.js", REPO / "pythscribe" / "_runtime" / "pyths-runtime" / "src" / "runtime.js")
UNITS = ["__pyDictLookup", "__pyDictInsertdict", "__pySetLookkey", "__pySetAddEntry", "__pyKeySlot", "__pyStoreInsert",
         "__pyStoreRemove", "__pyStoreRemoveSlot", "__pySetMerge", "__pySetUpdateDict", "__pySetUpdateInternal",
         "__pyDictDictMerge", "__pyDictCopyPort", "__pyDictIdxInsert", "__pyDictIdxDel", "__pyDictResize",
         "__pySetCleanSlot", "__pySetResize", "__pySetIdxDel", "__pySetPopSlot", "__pyIdxBuild", "__pyIdxClear",
         "PyDict.[__PY_DICT_SETDEFAULT]", "PyDict.[__PY_DICT_POP]", "PyDict.[__PY_DICT_POPLAST]", "PySet.[__PY_SET_POPFIRST]"]


def scan(copies=COPIES) -> tuple[list[str], list[str]]:
    report, bad = [], []
    for f in copies:
        r = subprocess.run(["node", str(HERE / "core_state_scan.mjs"), str(f), *UNITS], capture_output=True, text=True,
                           cwd=REPO)
        if r.returncode != 0:
            return report, [f"S0 the parser failed on {f}: {r.stderr[-300:]}"]
        facts = json.loads(r.stdout)
        rel = f.relative_to(REPO).as_posix()
        found = sum(1 for u in UNITS if facts[u]["found"])
        report.append(f"{rel}: {found} of {len(UNITS)} units found; captured writes: "
                      + (", ".join(f"{u}: {facts[u]['writes']}" for u in UNITS if facts[u]["writes"]) or "none"))
        for u in UNITS:
            if not facts[u]["found"]:
                bad.append(f"S2 {rel}: the unit {u} is missing")
            elif facts[u]["writes"]:
                bad.append(f"S1 {rel}: {u} writes module / closure state {sorted(set(facts[u]['writes']))}")
    return report, bad


_RT = COPIES[0]
PLANTS = [
    # round four's mechanism: the set search leaves its freeslot in a module register for the insertion to read
    ("module_register", _RT, "        let freeslot = -1;\n        let i;\n",
     "        let freeslot = -1;\n        let i;\n        __pySlotFreePlant = freeslot;\n", "S1",
     "let __pySlotFreePlant = -1;\n"),
    # a unit dropped (renamed away): the scan must not pass over a missing port
    ("unit_missing", _RT, "function __pySetLookkey(self, k, c, h, proto, key) {", "function __pySetLookkeyX(self, k, c, h, proto, key) {",
     "S2", ""),
]


def controls() -> int:
    rc = 0
    for pid, f, old, new, rule, prefix in PLANTS:
        orig = f.read_bytes()
        try:
            text = orig.decode("utf-8")
            assert text.count(old) == 1, f"{pid}: anchor not unique ({text.count(old)})"
            f.write_bytes((prefix + text.replace(old, new, 1)).encode("utf-8"))
            _, bad = scan()
        finally:
            f.write_bytes(orig)
        hit = [b for b in bad if b.startswith(rule)]
        print(f"[core-state-scan-control] {pid}: {'RED' if hit else 'NOT RED (control FAILED)'}"
              f"{': ' + hit[0][:160] if hit else ''}")
        rc |= 0 if hit else 1
    return rc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--controls", action="store_true")
    a = ap.parse_args(argv)
    report, bad = scan()
    for ln in report:
        print("[core-state-scan] " + ln)
    for b in bad:
        print("[core-state-scan] RED " + b)
    print("[core-state-scan] " + ("RED" if bad else "GREEN: every ported unit keeps its search state operation-local"))
    rc = 1 if bad else 0
    if a.controls:
        rc |= controls()
    return rc


if __name__ == "__main__":
    sys.exit(main())


def gate() -> int:
    """The `linc-binding` gate's run: the scan GREEN, then each plant RED."""
    report, bad = scan()
    for ln in report:
        print("[core-state-scan] " + ln)
    for b in bad:
        print("[core-state-scan] RED " + b)
    return (1 if bad else 0) + controls()
