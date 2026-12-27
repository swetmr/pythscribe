"""Generate the p10 cell module (p10_cells.ps) from microbench.ps.

Each microbench cell `CELL <name>` becomes `f_k(r, n)` — the cell's loop body
run `n` times on receiver `r` — plus `mk_k()` building the cell's receiver
(the same literal microbench.ps passes). The module exports CELLS / FNS / MKS
for p10_ab.mjs. Bodies are copied verbatim, so the per-call code each build
emits is exactly the microbench's.

    python benchmarks/branded_repr/p10_cells.py OUT.ps [cell ...]   # no cell = all
"""
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent


def generate(out, cells=None):
    src = (HERE / "microbench.ps").read_text(encoding="utf-8")
    head = src[: src.index("def _key(")]
    glob = "".join(l + "\n" for l in src.splitlines() if re.match(r"[A-Z]\w* = ", l) and not l.startswith("N ="))
    defs = re.split(r"(?m)^(?=def _[cx]\d+\()", src[src.index("def _c0("):])
    calls = {m.group(1): m.group(2) for m in re.finditer(r"(?m)^(_[cx]\d+)\((.*)\)$", src)}
    body = [head, "def _key(x):\n    return x\n", glob]
    names = []
    for d in defs:
        mm = re.search(r"CELL (\S+)'", d)
        if not mm or (cells and mm.group(1) not in cells):
            continue
        fn = re.match(r"def (_[cx]\d+)\(", d).group(1)
        lines = d.splitlines()
        li = next(j for j, l in enumerate(lines) if "for i in range(N)" in l)
        loop = []
        for l in lines[li + 1:]:
            if l.startswith("            "):
                loop.append(l)
            else:
                break
        k = len(names)
        names.append(mm.group(1))
        arg = "r" if fn.startswith("_c") else "_r"
        body.append(f"def f{k}({arg}, n):\n    global _sink\n    for i in range(n):\n" + "\n".join(l[4:] for l in loop) + "\n")
        body.append(f"def mk{k}():\n    return {calls.get(fn, 'None') or 'None'}\n")
    body.append("CELLS = [" + ", ".join(repr(n) for n in names) + "]\n")
    body.append("FNS = [" + ", ".join(f"f{k}" for k in range(len(names))) + "]\n")
    body.append("MKS = [" + ", ".join(f"mk{k}" for k in range(len(names))) + "]\n")
    pathlib.Path(out).write_text("".join(body), encoding="utf-8")
    return names


if __name__ == "__main__":
    generate(sys.argv[1], set(sys.argv[2:]) or None)
