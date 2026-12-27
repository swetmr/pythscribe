"""diffkit mutants: a REPRODUCIBLE mutant table from COMMITTED anchor/replacement pairs (B8 r5, W445 r1).

  python3.14 tests/differential/diffkit mutants --gen G.py --mutants M.json [--pyths P --repo R] [--out TABLE.md]

M.json = `{"mutants": [{"id", "file", "anchor", "replacement", "reason"}, ..]}` (exactly those keys). `file` is a
path in the tree under `runtime/` (read by the `compile` lane) or `pythscribe/` (read by the `wasm` and `routed` lanes); `anchor`
must occur EXACTLY ONCE in it (absent or ambiguous is RED: the table must name one site), `replacement` must differ.
Each mutant is applied to a scratch COPY of those two directories (never the checkout), the generator's rows run on
the lanes that read the copy (`compile`, `wasm`, `routed`; the `run` lane's runtime is inside the binary, so its rows are not
run and the table says so), and each row's observation is compared by the judge with the UNMUTATED copy's. The rows
whose observation changed KILL the mutant; the table lists them (all ids, sorted) beside `file:line`. A mutant no
row kills SURVIVES: RED (an axis is missing; extend the generator). The same inputs give the same table.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import core as C

MUTANT_KEYS = {"id", "file", "anchor", "replacement", "reason"}
TREE_DIRS = ("runtime", "pythscribe")
MUTANT_LANES = ("compile", "wasm", "routed")


def load_mutants(path, repo: Path) -> list[dict]:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or set(doc) != {"mutants"} or not isinstance(doc["mutants"], list) or not doc["mutants"]:
        raise C.DiffkitError(f"mutants {path}: must be exactly {{\"mutants\": [non-empty list]}}")
    seen, out = set(), []
    for m in doc["mutants"]:
        if not isinstance(m, dict) or set(m) != MUTANT_KEYS or not all(isinstance(m[k], str) for k in MUTANT_KEYS):
            raise C.DiffkitError(f"mutants {path}: entry {str(m)[:200]} must be exactly {sorted(MUTANT_KEYS)} (strings)")
        if m["id"] in seen:
            raise C.DiffkitError(f"mutants {path}: duplicate mutant id {m['id']!r}")
        seen.add(m["id"])
        if Path(m["file"]).parts[0] not in TREE_DIRS or ".." in Path(m["file"]).parts:
            raise C.DiffkitError(f"mutant {m['id']}: {m['file']} is not under {TREE_DIRS} (the lanes this runner can "
                                 f"re-run without a rebuild)")
        src = (repo / m["file"]).read_text(encoding="utf-8")
        n = src.count(m["anchor"])
        if n != 1:
            raise C.DiffkitError(f"mutant {m['id']}: its anchor occurs {n} times in {m['file']} (must be exactly once: "
                                 f"a table must name ONE site)")
        if m["replacement"] == m["anchor"] or not m["reason"].strip():
            raise C.DiffkitError(f"mutant {m['id']}: the replacement equals the anchor, or no reason")
        m = dict(m, line=src[: src.index(m["anchor"])].count("\n") + 1)
        out.append(m)
    return out


def _copy_tree(repo: Path, dst: Path) -> Path:
    for d in TREE_DIRS:
        shutil.copytree(repo / d, dst / d, ignore=shutil.ignore_patterns("node_modules", "__pycache__", "*.pyc"))
    return dst


def run_mutants(cases, mutants: list[dict], pyths: Path, repo: Path, jobs: int) -> tuple[list[dict], dict]:
    not_run = sum(1 for c in cases for l in c.lanes if l not in MUTANT_LANES)
    cases = [C.Case(c.id, c.expr, c.setup, tuple(l for l in c.lanes if l in MUTANT_LANES), c.pins, c.group,
                    c.wasm if "wasm" in c.lanes else (), c.label) for c in cases if any(l in MUTANT_LANES for l in c.lanes)]
    if not cases:
        raise C.DiffkitError("mutants: no generated case runs on a lane that reads the tree (compile / wasm / routed)")
    with tempfile.TemporaryDirectory(prefix="diffkit_mut_") as td:
        td = Path(td)
        base_tree = _copy_tree(repo, td / "base")
        want, base = C.run_cases(cases, [C.Build("base", pyths, base_tree)], td / "w-base", jobs=jobs)
        # R2-M4: kills are judged against a CLEAN baseline only (every row executed and equal to CPython or pinned): a
        # mutant "killing" a row that never executed, or that already differed, measures nothing
        red, n = C.gate_head(C.with_stdout(cases), want, base, "base")
        if red or n["refused"] or C.executed_lanes(n) == 0:
            raise C.DiffkitError(f"mutants: the unmutated baseline is not clean ({n}); first: "
                                 + "; ".join(f"{c.id}[{l}] {w}" for c, l, _a, _b, w in red[:3]))
        table = []
        for m in mutants:
            tree = _copy_tree(repo, td / f"m-{m['id']}")
            p = tree / m["file"]
            p.write_text(p.read_text(encoding="utf-8").replace(m["anchor"], m["replacement"], 1), encoding="utf-8")
            _w, got = C.run_cases(cases, [C.Build("m", pyths, tree)], td / f"w-{m['id']}", jobs=jobs)
            kills = sorted(f"{c.id}[{lane}]" for c in C.with_stdout(cases) for lane in c.lanes
                           if not C.same(base[("base", lane)][c.id], got[("m", lane)][c.id]))
            table.append(dict(m, kills=kills))
            shutil.rmtree(tree)
    return table, {"cases": len(cases), "lane_cells": sum(len(c.lanes) for c in cases), "not_run": not_run}


def render(table: list[dict], meta: dict, source: str) -> str:
    out = [f"## diffkit mutants: {source} ({meta['cases']} cases, {meta['lane_cells']} lane cells on compile / wasm / routed; "
           f"{meta['not_run']} `run`-lane cells not run: that runtime is inside the binary)", "",
           "| mutant | file:line | reason | rows killing it | first kills |", "|---|---|---|---|---|"]
    for m in table:
        out.append(f"| `{m['id']}` | `{m['file']}:{m['line']}` | {m['reason']} | {len(m['kills'])} | "
                   + (", ".join(f"`{k}`" for k in m["kills"][:6]) or "**SURVIVES**") + " |")
    return "\n".join(out) + "\n"


def main(args, select, build) -> int:
    source, cases = select(args)
    b = build("head", args.pyths, args.repo, getattr(args, "pyths_launcher", None))
    mutants = load_mutants(args.mutants, b.repo)
    table, meta = run_mutants(cases, mutants, b.pyths, b.repo, args.jobs)
    text = render(table, meta, source)
    print(text)
    if args.out:
        table_p = Path(args.out).with_suffix(".table.json")
        if Path(args.out).resolve() == Path(args.mutants).resolve() or table_p.resolve() == Path(args.mutants).resolve():
            raise C.DiffkitError(f"--out {args.out} would overwrite the committed mutants file {args.mutants}")
        Path(args.out).write_text(text, encoding="utf-8")
        table_p.write_text(json.dumps(
            [{k: m[k] for k in ("id", "file", "line", "reason", "kills")} for m in table], indent=1) + "\n", encoding="utf-8")
    surv = [m["id"] for m in table if not m["kills"]]
    print(f"[diffkit mutants] {len(table) - len(surv)}/{len(table)} killed" + (f" -- RED: {surv} SURVIVE" if surv else ""))
    return 1 if surv else 0
