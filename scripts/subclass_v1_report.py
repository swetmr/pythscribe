#!/usr/bin/env python3
"""subclass_v1_report.py -- run the 609c generated programs (tests/pythscribe/_gen_609c.py: V1, V9,
the C-S SPOTs) through `pyths run` of a given binary and CPython 3.14, and print the per-family
outcome counts (refused / ran; rows matching CPython). The M0 record of the CPython side on main
(everything is a compile refusal there except V9's plain rows) and the milestone summaries; the
GATE is tests/pythscribe/test_609c_differential.py, which scores rows the same way.

  python scripts/subclass_v1_report.py --bin PYTHS [--only PREFIX] [--show N]
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests/pythscribe"))
import _gen_609c as G  # noqa: E402


def _rows(t):
    out = {}
    for line in t.splitlines():
        k, s, v = line.partition(": ")
        if s:
            out[k] = v
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--show", type=int, default=0)
    a = ap.parse_args(argv)
    progs = dict(G.v1_programs())
    for s in (1, 2, 3, 4):
        progs[f"v9_{s}"] = G.v9_program(s, 160)
    progs["v9_plain"] = G.v9_program(9, 160, plain_only=True)
    for k, v in G.SPOTS.items():
        progs[k.replace("-", "_")] = v
    progs = {k: v for k, v in progs.items() if k.startswith(a.only)}
    env = {**os.environ, "PYTHS_NO_CACHE": "1", "PYTHONHASHSEED": "0", "PYTHONIOENCODING": "utf-8"}
    td = tempfile.mkdtemp(dir=ROOT / ".s609" if (ROOT / ".s609").exists() else None)

    def one(name):
        f = pathlib.Path(td) / f"{name}.py"
        f.write_text(progs[name], encoding="utf-8")
        cpy = subprocess.run([sys.executable, "-X", "utf8", str(f)], capture_output=True, text=True,
                             timeout=60, env=env, encoding="utf-8")
        try:
            got = subprocess.run([a.bin, "run", str(f)], capture_output=True, text=True, timeout=60,
                                 env=env, encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            return name, "timeout", 0, 0, []
        c, g = _rows(cpy.stdout), _rows(got.stdout)
        if got.returncode != 0 and not g:
            st = "refused" if "boundary:" in (got.stdout + got.stderr) else "failed"
            return name, st, 0, len(c), [(got.stdout + got.stderr)[-300:]]
        same = sum(1 for k in c if c[k] == g.get(k))
        diffs = [f"{k}\n   C: {c[k]}\n   P: {g.get(k)}" for k in c if c[k] != g.get(k)]
        return name, "ran" if got.returncode == 0 else "crashed", same, len(c), diffs

    res = []
    with cf.ThreadPoolExecutor(4) as ex:
        for r in ex.map(one, sorted(progs)):
            res.append(r)
    fam = {}
    for name, st, same, tot, diffs in res:
        key = name.split("_")[0] + ("_" + name.split("_")[1] if name.startswith("v1") else "")
        f = fam.setdefault(key, {"programs": 0, "refused": 0, "ran": 0, "crashed": 0, "failed": 0,
                                 "timeout": 0, "rows": 0, "rows_match": 0})
        f["programs"] += 1
        f[st] += 1
        f["rows"] += tot
        f["rows_match"] += same
    tot = {k: sum(v[k] for v in fam.values()) for k in ["programs", "refused", "ran", "crashed", "failed",
                                                          "timeout", "rows", "rows_match"]}
    for k in sorted(fam):
        print(k, fam[k])
    print("TOTAL", tot)
    if a.show:
        for name, st, same, t, diffs in res:
            for d in diffs[: a.show]:
                print(f"--- {name} [{st}] {d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
