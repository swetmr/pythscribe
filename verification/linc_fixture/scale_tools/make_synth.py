"""Synthetic LINC inputs at the plan's scale (PLAN_LINC §2.2/§5.1), to budget the Lean build. Not committed data."""
import json
import random
import sys
from pathlib import Path

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
scale = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
rnd = random.Random(7)


def N(axis, owner, name):
    return {"axis": axis, "owner": owner, "name": name}


def key(n):
    return f"LINC:{n['axis']}:{n['owner']}.{n['name']}"


entries, cpy, cells = [], [], []
KJS = ["read", "call", "object", "presence"]


def cell(lane, n, kind, variant, head, cobs):
    cells.append({"id": f"{key(n)[5:]}|{kind}|{lane}|{variant}", "lane": lane, "name": n, "kind": kind,
                  "head": head, "cpython": {"obs": cobs}})


def owner_block(axis, owner, n_names, shipped_frac):
    for i in range(n_names):
        n = N(axis, owner, f"name_{i}")
        cpy.append(n)
        if rnd.random() < shipped_frac:
            callable_ = rnd.random() < 0.7
            kinds = ["read"] + (["call"] if callable_ else []) + (["object"] if rnd.random() < 0.6 else []) + ["presence"]
            entries.append({**n, "callable": callable_, "lanes": {"js": kinds}})
            for k in KJS:
                reps = 12 if k == "call" else 3
                if k in kinds:
                    for r in range(reps):
                        obs = f"{owner}.{n['name']}:{k}:{r}:value"
                        cell("js", n, k, r, {"outcome": "ran", "via": "compiled", "obs": obs}, obs)
                elif k == "call" and not callable_:
                    continue
                else:
                    for r in range(2):
                        cell("js", n, k, r, {"outcome": "run_refused", "key": key(n)}, "x")
        else:
            for k in KJS:
                for r in range(2):
                    head = {"outcome": "compile_refused" if r == 0 else "run_refused", "key": key(n)}
                    cell("js", n, k, r, head, "x")
    for i in range(3):  # host names
        n = N(axis, owner, f"host_{i}")
        for k in ("read", "presence"):
            for r in range(2):
                obs = f"exc:AttributeError:{owner}.{n['name']}:{k}:{r}"
                cell("js", n, k, r, {"outcome": "ran", "via": "compiled", "obs": obs}, obs)


for m in range(19):
    owner_block("A", f"mod{m}", int(46 * scale), 0.3)
owner_block("B", "builtins", int(159 * scale), 0.6)
for t in range(15):
    owner_block("T", f"type{t}", int(57 * scale), 0.5)
owner_block("M", "-", int(300 * scale), 0.07)


def w(name, obj):
    (out / name).write_text(json.dumps(obj, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


w("inclusion.json", {"entries": entries})
w("cpython_names.json", {"names": cpy})
w("manifest.json", {"schema": "linc-manifest/1", "lanes": ["js"],
                    "cells": [{k: c[k] for k in ("id", "lane", "name", "kind")} for c in cells]})
w("observed.json", {"schema": "linc-observed/1", "run": {"id": "synthetic"}, "cells": cells})
print(len(entries), "entries", len(cpy), "cpython names", len(cells), "cells")
