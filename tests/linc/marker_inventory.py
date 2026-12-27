#!/usr/bin/env python3
"""The runtime-marker inventory: every access to a `__py<name>__` marker in BOTH runtime copies, GENERATED from a parse.

    python3.14 tests/linc/marker_inventory.py                    the inventory and the gate (exit 1 when RED)
    python3.14 tests/linc/marker_inventory.py --json OUT         also write the inventory
    python3.14 tests/linc/marker_inventory.py --controls         the gate, then each planted violation (each must be RED)

A Python attribute is an own JS property of the same name, so a runtime marker keyed by a STRING is a name any Python
program can write (`setattr(o, "__pysubkind__", "str")`), and every reader of it can be impersonated. The builtin-
subclass KIND (`str` / `int` / `float` / `bytes` / `tuple` / `dict` ... of a subclass instance) is the runtime's type
identity, CPython's `Py_TYPE(o)->tp_flags` (PyUnicode_Check, PyLong_Check, ...), which no Python attribute reaches:
it is the registered symbol `__PY_SUBKIND`, never the string.

The gate (RED):
  M1  a STRING-keyed access of `__pysubkind__` in either copy (a read, a write, a defineProperty, an own-property
      test, a name list): the kind must be keyed by `__PY_SUBKIND` only;
  M2  no symbol-keyed write of the kind (the subclass installers must write it), or no symbol-keyed read;
  M3  the two copies' inventories differ.
The inventory also lists every OTHER string-keyed marker name and its readers: the input of the generated rows
(tests/linc/marker_rows.py) and of the backlog entry for the markers this round does not move.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
COPIES = (REPO / "runtime" / "src", REPO / "pythscribe" / "_runtime" / "pyths-runtime" / "src")
KIND = "__pysubkind__"


def runtime_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.js") if ".test." not in p.name and "fixtures" not in p.parts)


def facts(root: Path) -> dict:
    files = runtime_files(root)
    r = subprocess.run(["node", str(HERE / "marker_inventory.mjs"), *map(str, files)], capture_output=True, text=True,
                       cwd=REPO)
    if r.returncode != 0:
        raise SystemExit(f"[marker-inventory] RED: the parser failed: {r.stderr[-400:]}")
    raw = json.loads(r.stdout)
    return {Path(f).resolve().relative_to(root).as_posix(): v for f, v in raw.items()}


def inventory(root: Path) -> dict:
    """{markers: {name: {reads, writes, readers: [file::fn]}}, kind_strings: [...], kind_symbol: {reads, writes, readers}}"""
    fx = facts(root)
    markers = defaultdict(lambda: {"reads": 0, "writes": 0, "readers": set()})
    kind_strings, sym = [], {"reads": 0, "writes": 0, "readers": set(), "writers": set()}
    for f, rec in sorted(fx.items()):
        for a in rec["strings"]:
            m = markers[a["name"]]
            m["writes" if a["write"] else "reads"] += 1
            if not a["write"]:
                m["readers"].add(f"{f}::{a['fn']}")
            if a["name"] == KIND:
                kind_strings.append(f"{f}:{a['line']} {a['fn']} [{a['form']}] {a['text'][:100]}")
        for a in rec["symbols"]:
            sym["writes" if a["write"] else "reads"] += 1
            sym["writers" if a["write"] else "readers"].add(f"{f}::{a['fn']}")
    return {"markers": {k: {"reads": v["reads"], "writes": v["writes"], "readers": sorted(v["readers"])}
                        for k, v in sorted(markers.items())},
            "kind_strings": kind_strings,
            "kind_symbol": {k: (sorted(v) if isinstance(v, set) else v) for k, v in sym.items()}}


def gate(invs: list[dict]) -> list[str]:
    bad = []
    for root, inv in zip(COPIES, invs):
        rel = root.relative_to(REPO).as_posix()
        for s in inv["kind_strings"]:
            bad.append(f"M1 {rel}/{s}")
        ks = inv["kind_symbol"]
        if not ks["reads"] or not ks["writers"]:
            bad.append(f"M2 {rel}: the kind symbol has {ks['reads']} reads and writers {ks['writers']}")
    a, b = invs
    if json.dumps(a, sort_keys=True) != json.dumps(b, sort_keys=True):
        bad.append("M3 the two runtime copies' marker inventories differ")
    return bad


def report(invs: list[dict]) -> list[str]:
    inv = invs[0]
    ks = inv["kind_symbol"]
    lines = [f"kind symbol __PY_SUBKIND: {ks['reads']} reads in {len(ks['readers'])} functions, {ks['writes']} writes "
             f"({', '.join(ks['writers'])})",
             f"string-keyed __pysubkind__ accesses: {len(inv['kind_strings'])}",
             f"other string-keyed markers: {len(inv['markers']) - (KIND in inv['markers'])} names, "
             f"{sum(v['reads'] for k, v in inv['markers'].items() if k != KIND)} reads"]
    for k, v in inv["markers"].items():
        lines.append(f"  {k}: reads {v['reads']} writes {v['writes']} readers {len(v['readers'])}")
    return lines


PLANTS = [
    ("string_kind_read", REPO / "runtime" / "src" / "operators.js", "export function pySum(iterable, startArg) {",
     "export function pySum(iterable, startArg) {\n    if (iterable !== null && iterable.__pysubkind__ === \"x\") return 0;", "M1"),
    ("string_kind_define", REPO / "runtime" / "src" / "stdlib" / "collections.js", "export function namedtuple(",
     "const __plantKind = (P) => Object.defineProperty(P, \"__pysubkind__\", { value: \"tuple\" });\nexport function namedtuple(", "M1"),
    ("vendored_copy_only", COPIES[1] / "operators.js", "export function pySum(iterable, startArg) {",
     "export function pySum(iterable, startArg) {\n    if (iterable !== null && iterable[\"__pysubkind__\"] === \"x\") return 0;", "M1"),
]


def controls() -> int:
    rc = 0
    for pid, f, old, new, rule in PLANTS:
        orig = f.read_bytes()
        try:
            text = orig.decode("utf-8")
            assert text.count(old) == 1, f"{pid}: anchor not unique ({text.count(old)})"
            f.write_bytes(text.replace(old, new, 1).encode("utf-8"))
            hit = [b for b in gate([inventory(c) for c in COPIES]) if b.startswith(rule)]
        finally:
            f.write_bytes(orig)
        print(f"[marker-inventory-control] {pid}: {'RED' if hit else 'NOT RED (control FAILED)'}"
              f"{': ' + hit[0][:140] if hit else ''}")
        rc |= 0 if hit else 1
    return rc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json")
    ap.add_argument("--controls", action="store_true")
    a = ap.parse_args(argv)
    invs = [inventory(c) for c in COPIES]
    bad = gate(invs)
    for ln in report(invs):
        print("[marker-inventory] " + ln)
    for b in bad:
        print("[marker-inventory] RED " + b)
    print("[marker-inventory] " + ("RED" if bad else "GREEN: the builtin-subclass kind is keyed by __PY_SUBKIND only"))
    if a.json:
        Path(a.json).write_text(json.dumps(invs[0], indent=1, sort_keys=True) + "\n", encoding="utf-8")
    rc = 1 if bad else 0
    if a.controls:
        rc |= controls()
    return rc


if __name__ == "__main__":
    sys.exit(main())
