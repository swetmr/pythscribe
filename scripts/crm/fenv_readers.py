"""#534: the `fenv` reader-set derivation (requirements §3.1; the NC-C6 / NC-C16 expectation sets).

A CALL-GRAPH reachability, never a text grep: the shim `fenv.h` DEFINES `fegetround` & co. as
`static inline` functions, so every TU that merely includes it contains the token. The derivation runs
over clang's -O0 LLVM IR of each routine TU (built with the recipe's target flags and the shim headers):
an edge F -> G for every `call @G` in F's body; the reader sets are the entries `cr_<f>` from which a
call to a fenv reader is REACHABLE. An unreachable static helper adds nothing, an include adds nothing.

Deviation from the requirements text (recorded in C0 `evidence/crm-cost.md` §5.1 and PROVENANCE.md):
the edges come from the -O0 IR (the front end's own call edges, before any optimisation) rather than
from `-ast-dump=json`; NC-C21's trio shows it discriminates (include-only absent, reachable caller
present, unreachable caller absent).

    python scripts/crm/fenv_readers.py            # print the classification table (JSON)
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_crm_blob as bcb  # noqa: E402

ROUND = {"fegetround"}
FREAD = {"fetestexcept", "fegetexceptflag", "feholdexcept", "feupdateenv"}
FWRITE = {"feraiseexcept", "feclearexcept", "fesetexceptflag"}


def ir_graph(src: Path, recipe: dict, root: Path, extra_inc: list[Path] = ()) -> dict[str, set[str]]:
    flags = [f for f in recipe["cflags"] if f.startswith(("--target", "-mcpu", "-mno-", "-ffp-contract"))]
    cmd = [bcb.tool(root, "clang"), *flags, "-O0", "-I" + str(ROOT / recipe["shim_include"]),
           "-I" + str(src.parent), *["-I" + str(p) for p in extra_inc], "-S", "-emit-llvm", "-o", "-", str(src)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f"fenv_readers: clang failed on {src}:\n{p.stderr[-2000:]}")
    g: dict[str, set[str]] = {}
    cur = None
    for line in p.stdout.splitlines():
        m = re.match(r"define .*?@([\w.$]+)\(", line)
        if m:
            cur = m.group(1)
            g[cur] = set()
            continue
        if cur and line.startswith("}"):
            cur = None
            continue
        if cur:
            for c in re.findall(r"call [^@]*@([\w.$]+)\(", line):
                g[cur].add(c)
    return g


def reach(g: dict[str, set[str]], root_fn: str) -> set[str]:
    seen, st = set(), [root_fn]
    while st:
        n = st.pop()
        if n in seen:
            continue
        seen.add(n)
        st.extend(g.get(n, ()))
    return seen


def classify_src(src: Path, entry: str, recipe: dict, root: Path) -> dict:
    r = reach(ir_graph(src, recipe, root), entry)
    return {"rounding_reads": sorted(r & ROUND), "flag_reads": sorted(r & FREAD), "flag_writes": sorted(r & FWRITE)}


def derive(recipe: dict | None = None, src_override: dict[str, str] | None = None) -> dict[str, dict]:
    recipe = recipe or bcb.load_recipe()
    root = bcb.check_toolchain(recipe)
    src_override = src_override or {}
    out = {}
    for u in bcb.consumer_units(recipe, "CRM"):  # the C math routines only (the UCD unit is Rust: no fenv)
        for src_rel in u["sources"]:
            name = Path(src_rel).stem
            if name not in u["entries"]:
                continue
            src = Path(src_override.get(src_rel, ROOT / src_rel))
            out[name] = classify_src(src, "cr_" + name, recipe, root)
    return out


def reader_sets(cls: dict[str, dict]) -> dict[str, list[str]]:
    return {"rounding_reads": sorted(f for f, c in cls.items() if c["rounding_reads"]),
            "flag_reads": sorted(f for f, c in cls.items() if c["flag_reads"]),
            "flag_writes_only": sorted(f for f, c in cls.items() if c["flag_writes"] and not c["flag_reads"])}


if __name__ == "__main__":
    c = derive()
    print(json.dumps({"classification": c, "sets": reader_sets(c)}, indent=1))
