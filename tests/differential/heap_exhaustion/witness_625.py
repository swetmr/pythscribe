"""#625 heavy rows: allocations that together pass the 32-bit WASM heap (4 GiB) inside ONE kernel call, through the
shipped lanes, against CPython 3.14.7, on one or two builds (main vs head).

Programs (each a kernel plus a driver that prints one line per call):
  witness   three live lists of 2**28 - 1024 ints (the reported witness: CPython 268434432; a wrapping heap answered 3)
  temps_*   one live list, then temporaries that CPython frees and the bump allocator keeps, for each element width
            (int / float: 8 bytes, bool: 4), sized so the running total passes 4 GiB
Lanes:
  oracle    CPython (`PYTHS_ORACLE_PYTHON`, default python3.14)
  compile   `pyths compile` + node over the build's runtime/src (the glue re-runs the exact JS twin when the kernel
            refuses an allocation: the CPython value or the JS runtime's own MemoryError)
  pip       the build's pythscribe `ServerKernel` with `Sandbox(memory_bytes=4 << 30)` (twinless: CPython's MemoryError)
After each heavy call the SAME instance runs a small call, which must equal CPython.

Each child runs under `tests/conformance/spawn.run_capped` with an 8 GiB cap (the CPython oracle of `witness` builds
6.4 GB of lists; every other child stays under 4.5 GB). A row is RED when a lane prints a value that differs from
CPython's (a silent wrong value); a loud `MemoryError` where CPython returns is the documented refusal of a size the
32-bit kernel heap cannot hold, counted separately.

  python3.14 tests/differential/heap_exhaustion/witness_625.py --build head=<pyths>:<tree> [--build main=<pyths>:<tree>]
  (the first --build is the build under test: exit 1 iff it prints a value that differs from CPython)
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "tests" / "conformance"))
import spawn  # noqa: E402

ORACLE = os.environ.get("PYTHS_ORACLE_PYTHON", "python3.14")
CAP = 8 << 30
TIMEOUT = 1200

KERNEL = '''
def lens(n: int, which: int) -> int:
    xs = [1] * n
    ys = [2] * n
    zs = [3] * n
    if which == 0:
        return len(xs)
    if which == 1:
        return len(ys)
    if which == 2:
        return len(zs)
    if which == 3:
        return xs[0] + xs[n - 1]
    if which == 4:
        return ys[0] + ys[n - 1]
    return zs[0] + zs[n - 1]

def temps_int(n: int, k: int) -> int:
    xs = [7] * n
    i = 0
    t = 0
    while i < k:
        ys = [i] * n
        t += ys[n - 1]
        i += 1
    return t + xs[0] + xs[n - 1] + len(xs)

def temps_float(n: int, k: int) -> float:
    xs = [1.5] * n
    i = 0
    t = 0.0
    while i < k:
        ys = [0.25] * n
        t += ys[n - 1]
        i += 1
    return t + xs[0] + xs[n - 1] + len(xs)

def temps_bool(n: int, k: int) -> int:
    xs = [True] * n
    i = 0
    t = 0
    while i < k:
        ys = [False] * n
        t += ys[n - 1]
        i += 1
    return t + xs[0] + xs[n - 1] + len(xs)
'''

# (program, [(call expression, small follow-up call)]); the running totals: witness 3 x 2 GiB, temps 18 x 256 MiB
PROGRAMS = {
    "witness": [(f"lens({2**28 - 1024}, {w})", "lens(1000, 3)") for w in range(6)],
    "temps_int": [(f"temps_int({2**25}, 17)", "temps_int(1000, 3)"), (f"temps_int({2**25}, 15)", "temps_int(10, 2)")],
    "temps_float": [(f"temps_float({2**25}, 17)", "temps_float(1000, 3)")],
    "temps_bool": [(f"temps_bool({2**26}, 33)", "temps_bool(1000, 3)"), (f"temps_bool({2**26}, 31)", "temps_bool(10, 2)")],
}


def driver(calls) -> str:
    lines = []
    for i, (big, small) in enumerate(calls):
        for j, e in enumerate((big, small)):
            key = f"{2 * i + j}:{e}"  # positional: the same follow-up call after each heavy one is its own row
            lines.append(f"try:\n    print({key!r} + '\\t' + repr({e}))\nexcept MemoryError:\n    print({key!r} + '\\tMemoryError')")
    return KERNEL + "\n" + "\n".join(lines) + "\n"


PIP = '''
import sys
sys.path.insert(0, {tree!r})
from pythscribe.runtime import Sandbox, ServerKernel
k = ServerKernel.from_wasm({wasm!r}, sandbox=Sandbox(memory_bytes=4 << 30), name="w625")
SIG = {{"lens": ["int", "int"], "temps_int": ["int", "int"], "temps_float": ["int", "int"], "temps_bool": ["int", "int"]}}
RET = {{"lens": "int", "temps_int": "int", "temps_float": "float", "temps_bool": "int"}}
for i, e in enumerate({exprs!r}):
    key = str(i) + ":" + e
    fn, rest = e.split("(", 1)
    args = [int(a) for a in rest.rstrip(")").split(",")]
    try:
        v = k.call(fn, SIG[fn], args, return_type=RET[fn]).value
        print(key + "\t" + repr(v))
    except MemoryError:
        print(key + "\tMemoryError")
    except Exception as x:
        print(key + "\t" + type(x).__name__)
'''


def run(cmd, cwd):
    rc, out, err = spawn.run_capped([str(c) for c in cmd], cwd=cwd, timeout=TIMEOUT, limit=CAP,
                                    oracle=(cmd[0] == ORACLE))
    return rc, out, err


def lane_lines(out: str) -> dict:
    d = {}
    for ln in out.splitlines():
        if "\t" in ln:
            e, _, v = ln.partition("\t")
            d[e] = v
    return d


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="append", required=True, help="name=<pyths>:<tree>")
    ap.add_argument("--only", default="")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    # a Windows drive colon is not the separator (winfix1 M1)
    builds = [(b.split("=", 1)[0], *spawn.split_build_paths(b.split("=", 1)[1], 1)) for b in a.build]
    report = {}
    work = Path(tempfile.mkdtemp(prefix="w625-"))
    try:
        for prog, calls in PROGRAMS.items():
            if a.only and a.only != prog:
                continue
            d = work / prog
            d.mkdir()
            src = driver(calls)
            (d / "p.py").write_text(src)
            rc, out, err = run([ORACLE, "-I", d / "p.py"], d)
            oracle = lane_lines(out)
            row = {"oracle": oracle, "oracle_rc": rc}
            for name, pyths, tree in builds:
                bd = d / name
                bd.mkdir()
                (bd / "p.ps").write_text(src)
                run([pyths, "compile", bd / "p.ps"], bd)
                run(["node", Path(tree) / "tests/differential/rewire.mjs", bd / "p.js", bd / "p.run.mjs", tree], bd)
                rc1, out1, _ = run(["node", bd / "p.run.mjs"], bd)
                kd = bd / "k"
                kd.mkdir()
                (kd / "k.ps").write_text(KERNEL)
                run([pyths, "compile", kd / "k.ps", "--target", "wasm", "-o", kd / "k.js"], kd)
                exprs = [e for c in calls for e in c]
                (kd / "pip.py").write_text(PIP.format(tree=str(tree), wasm=str(kd / "k.wasm"), exprs=exprs))
                rc2, out2, _ = run([ORACLE, kd / "pip.py"], kd)
                row[name] = {"compile": lane_lines(out1), "compile_rc": rc1, "pip": lane_lines(out2), "pip_rc": rc2}
            report[prog] = row
            print(f"[w625] {prog}: done", flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    counts = {name: {"same": 0, "loud": 0, "loud_kind": 0, "silent": 0} for name, *_ in builds}
    for prog, row in report.items():
        for e, want in row["oracle"].items():
            for name, *_ in builds:
                for lane in ("compile", "pip"):
                    got = row[name][lane].get(e, "<missing>")
                    # a lane prints a value as its repr and an exception as its bare type name
                    verdict = "SAME" if got == want else "LOUD" if got == "MemoryError" else \
                        "MISSING" if got == "<missing>" else "LOUD-KIND" if got.isidentifier() else "SILENT"
                    counts[name][{"SAME": "same", "LOUD": "loud", "LOUD-KIND": "loud_kind"}.get(verdict, "silent")] += 1
                    print(f"{verdict:7} {name:5} {lane:7} {e}: CPython {want} got {got}")
    for name, c in counts.items():
        print(f"[w625] {name}: rows {sum(c.values())} same {c['same']} loud-MemoryError {c['loud']} "
              f"loud-other-exception {c['loud_kind']} silent-or-missing {c['silent']}")
    if a.out:
        Path(a.out).write_text(json.dumps(report, indent=1))
    # the FIRST build is the one under test: any silent / missing row of it is RED; so is an EMPTY sample (an
    # oracle that printed nothing, a parser that read nothing) -- fail closed
    expected = sum(2 * len(c) for p, c in PROGRAMS.items() if not a.only or a.only == p)
    got_rows = sum(len(r["oracle"]) for r in report.values())
    if got_rows != expected:
        print(f"[w625] FAIL CLOSED: the oracle produced {got_rows} rows, {expected} expected")
        return 1
    return 1 if counts[builds[0][0]]["silent"] else 0


if __name__ == "__main__":
    sys.exit(main())
