#!/usr/bin/env python3
"""LINC #543 (dict views): a MEASUREMENT, not a gate. Where does a program write `x.keys()` / `x.values()` /
`x.items()`, and is the view consumed where it is created or does it ESCAPE (assigned, returned, stored, passed to a
call that is not a known consumer)? A view that escapes can be observed after the dict changed: on head it is a
snapshot (silent). A view consumed in place can only differ from CPython by a mutation DURING the iteration.

    py -3.14 tests/linc/dict_view_scan.py                 the corpus rows (tests/differential/corpus.d) + the repo's
                                                          .py / .ps programs under examples/, demos/, tests/pythscribe
    py -3.14 tests/linc/dict_view_scan.py --list          also list every escaping site

The receiver's static type is NOT known here (a `.keys()` on a non-dict is counted too): an upper bound."""
from __future__ import annotations

import argparse
import ast
import collections
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
VIEWS = {"keys", "values", "items"}
# a call whose argument is iterated (or measured) before the call returns: the view does not outlive it
CONSUMERS = {"list", "tuple", "set", "frozenset", "sorted", "len", "sum", "min", "max", "any", "all", "enumerate",
             "zip", "dict", "reversed", "map", "filter", "iter", "next", "print", "repr", "str", "bool", "type",
             "isinstance", "join", "extend", "update", "union", "intersection", "difference", "issubset",
             "issuperset", "isdisjoint", "symmetric_difference", "Counter", "OrderedDict", "deque", "chain",
             "fromkeys", "_probe", "linc_obs", "linc_call"}


def is_view(n: ast.AST) -> bool:
    return (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in VIEWS
            and not n.args and not n.keywords)


def classify(tree: ast.AST):
    parent = {}
    for p in ast.walk(tree):
        for c in ast.iter_child_nodes(p):
            parent[c] = p
    for n in ast.walk(tree):
        if not is_view(n):
            continue
        p = parent.get(n)
        while isinstance(p, ast.Starred):
            p = parent.get(p)
        if isinstance(p, (ast.For, ast.AsyncFor)) and p.iter is n or isinstance(p, ast.comprehension) and p.iter is n:
            yield "iterated in place", n
        elif isinstance(p, ast.Compare):
            yield "membership / comparison in place", n
        elif isinstance(p, ast.Call):
            f = p.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            yield ("argument of a consuming call" if name in CONSUMERS else "ESCAPES: argument of another call"), n
        elif isinstance(p, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
            yield "ESCAPES: assigned", n
        elif isinstance(p, (ast.Return, ast.Yield, ast.YieldFrom)):
            yield "ESCAPES: returned / yielded", n
        elif isinstance(p, (ast.BinOp, ast.BoolOp, ast.UnaryOp, ast.IfExp, ast.Subscript, ast.Attribute)):
            yield "operand in place (set algebra, subscript, attribute)", n
        elif isinstance(p, ast.Expr):
            yield "discarded", n
        elif isinstance(p, (ast.FormattedValue, ast.JoinedStr)):
            yield "formatted in place", n
        elif isinstance(p, (ast.Lambda,)):
            yield "ESCAPES: returned / yielded", n
        else:
            yield "ESCAPES: stored in a container / other", n


def sources():
    for f in sorted((REPO / "tests" / "differential" / "corpus.d").glob("*.json")):
        if f.name == "MANIFEST.json":
            continue
        try:
            rows = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        for r in rows if isinstance(rows, list) else rows.get("rows", []):
            if isinstance(r, dict) and "id" in r:
                src = r.get("_setup", "") + "\n" + (r.get("src") or "") + "\n"
                if r.get("expr"):
                    src += "LINC_E = (" + r["expr"] + ")\n"
                yield "corpus", r["id"], src
    for d in ("examples", "demos", "tests/pythscribe"):
        for f in sorted((REPO / d).rglob("*")):
            if f.suffix in (".py", ".ps") and f.is_file() and "__pythscribe__" not in f.parts:
                yield "repo", str(f.relative_to(REPO)), f.read_text(encoding="utf-8", errors="replace")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args(argv)
    for kind in ("corpus", "repo"):
        n = unparsed = with_view = 0
        by = collections.Counter()
        esc_programs, sites = set(), []
        for k, name, src in sources():
            if k != kind:
                continue
            n += 1
            try:
                tree = ast.parse(src)
            except SyntaxError:
                unparsed += 1
                continue
            found = list(classify(tree))
            if found:
                with_view += 1
            for what, node in found:
                by[what] += 1
                if what.startswith("ESCAPES"):
                    esc_programs.add(name)
                    sites.append((name, what, ast.unparse(node)))
        print(f"[dict-view-scan] {kind}: {n} programs ({unparsed} not parseable as plain Python), {with_view} write a "
              f"view call, {len(esc_programs)} have a view that ESCAPES its expression")
        for what, c in sorted(by.items(), key=lambda kv: (-kv[1], kv[0])):
            print(f"[dict-view-scan]   {c:5d}  {what}")
        if a.list:
            for s in sites:
                print(f"[dict-view-scan]     {s[0]}: {s[1]}: {s[2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
