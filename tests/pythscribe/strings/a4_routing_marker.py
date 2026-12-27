#!/usr/bin/env python3
"""The A.4 ROUTING MARKER (spec 22-10-26-lib-a4-string-subset, plan A4-0 task 0.4; gate V-A4-14).

    python tests/pythscribe/strings/a4_routing_marker.py [--mutant auto-admits-str]
    python tests/pythscribe/strings/a4_routing_marker.py --record      (re-pin the base; a reviewed change only)

R-A4-70 (decision Q1): string admission applies to EXPLICIT WASM requests only. Two legs:

  * the ROUTING TABLE of the A.11 corpora (tests/conformance/{p2w_golden, nuitka_basics, micropython, rustpython,
    autotester}: every program of each corpus.json's globs) under AUTOMATIC routing (`pyths compile` with no
    --target, --verbose): per program, the functions routed to WASM and the functions kept on JS (the compiler's
    `WASM: f` / `Skipped f: ...` lines), or `compile-refused`. It must EQUAL the base table
    (`a4_routing_table_base.json`, recorded by the base compiler) -- the A.11 corpora keep today's routing, so their
    three-bucket triage cannot move.
  * the ROUTING SPOT: `def f(s: str) -> int: return len(s)` under automatic routing stays JS and the routing
    report names the reason (the `str` parameter); the same function with `@wasm` is an EXPLICIT request: refused
    today (`cannot be honored`), compiled to WASM from A4-R (EXPLICIT_STR_ADMITTED flips there).

INTEGRITY: programs loaded == programs compiled == programs compared, every corpus at its pinned expected_count.
Mutant `auto-admits-str` (V-A4-14's paired control). A4-R: the codegen's test fault `auto_admits_str` (the admission
parameter ignores the request kind; `pyths --test-fault auto_admits_str`, the test-faults pyths), the comparison
unchanged: RED on the table comparison and on the SPOT.
Exit: 0 GREEN, 1 RED, 2 a prerequisite missing.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _a4legs as L  # noqa: E402

REPO = L.REPO
CORPORA = ("p2w_golden", "nuitka_basics", "micropython", "rustpython", "autotester")
GOLDEN = HERE / "a4_routing_table_base.json"
MUTANTS = ("auto-admits-str",)
EXPLICIT_STR_ADMITTED = True           # A4-R (R-A4-70: an explicit request admits the str kernel)
_WASM = re.compile(r"^\s*WASM: (\w+)\s*$", re.M)
_SKIP = re.compile(r"^\s*Skipped (\w+): (.*)$", re.M)
SPOT_SRC = "def f(s: str) -> int:\n    return len(s)\n\nprint(f('ab'))\n"


def programs() -> list[tuple[str, Path]]:
    out = []
    for c in CORPORA:
        base = REPO / "tests" / "conformance" / c
        cfg = json.loads((base / "corpus.json").read_text(encoding="utf-8"))
        root = base / cfg["programs_dir"]
        files = sorted({Path(p) for g in cfg["globs"] for p in glob.glob(str(root / g))})
        if len(files) != cfg["expected_count"]:
            raise RuntimeError(f"{c}: {len(files)} programs found, corpus.json pins {cfg['expected_count']}")
        out += [(f"{c}/{p.relative_to(root).as_posix()}", p) for p in files]
    return out


def route(pyths: str, src: str, work: Path, stem: str = "prog", fault: str | None = None) -> dict:
    """The compiler's routing report of one program under AUTOMATIC routing (no --target)."""
    work.mkdir(parents=True, exist_ok=True)
    ps = work / f"{stem}.ps"
    ps.write_text(src, encoding="utf-8", newline="\n")
    env = os.environ | {"PYTHS_NO_CACHE": "1", "PYTHS_WASM_OPT": str((work / ".no-wasm-opt").resolve())}
    pre = ["--test-fault", fault] if fault else []
    rc, out, err = L.run([pyths, *pre, "compile", str(ps), "-o", str(work / f"{stem}.js"), "--no-dts", "--verbose"],
                         cwd=work, env=env)
    log = L._ANSI.sub("", out + err)
    if rc != 0:
        return {"compile": "refused", "why": L.first_error(log)}
    return {"wasm": sorted(set(_WASM.findall(log))), "js": dict(sorted(_SKIP.findall(log)))}


def table(pyths: str, work: Path, fault: str | None = None) -> dict:
    progs = programs()

    def one(it):
        i, (pid, path) = it
        d = work / f"p{i:04d}"
        r = route(pyths, path.read_text(encoding="utf-8", errors="surrogateescape"), d, fault=fault)
        shutil.rmtree(d, ignore_errors=True)
        return pid, r
    return dict(L.pool(one, list(enumerate(progs))))


def shape(r: dict) -> dict:
    """The compared form: function -> 'wasm' | 'js' (reasons are the compiler's wording, never compared), or the
    program's compile refusal."""
    if "compile" in r:
        return {"compile": "refused"}
    return {**{f: "wasm" for f in r["wasm"]}, **{f: "js" for f in r["js"]}}


def spot(pyths: str, work: Path, fault: str | None = None) -> list[str]:
    probs = []
    auto = route(pyths, SPOT_SRC, work / "spot_auto", fault=fault)
    if "compile" in auto:
        probs.append(f"routing SPOT: automatic routing refused the program ({auto['why']})")
    elif "f" in auto["wasm"]:
        probs.append("routing SPOT: `def f(s: str) -> int: return len(s)` went to WASM under AUTOMATIC routing "
                     "(R-A4-70: string admission is for explicit requests only)")
    elif "f" not in auto["js"] or "str" not in auto["js"]["f"]:
        probs.append(f"routing SPOT: the routing report does not name the `str` reason for `f` ({auto})")
    d = work / "spot_explicit"
    d.mkdir(parents=True, exist_ok=True)
    (d / "w.ps").write_text("@wasm\n" + SPOT_SRC, encoding="utf-8", newline="\n")
    rc, log = L.compile_ps(pyths, d / "w.ps", "js+wasm", d / "w.js")
    admitted = rc == 0 and (d / "w.wasm").is_file()
    if admitted != EXPLICIT_STR_ADMITTED:
        probs.append(f"routing SPOT: the explicit `@wasm` request was {'admitted' if admitted else 'refused'}, "
                     f"this milestone expects {'admitted' if EXPLICIT_STR_ADMITTED else 'refused'} ({L.first_error(log)})")
    elif not admitted and "cannot be honored" not in log:
        probs.append(f"routing SPOT: the explicit request was refused for a reason that is not the admission's: "
                     f"{L.first_error(log)}")
    return probs


def run(mutant: str | None = None, work: Path | None = None) -> tuple[list, list, dict]:
    if mutant is not None and mutant not in MUTANTS:
        raise ValueError(mutant)
    problems, pending, stats = [], [], {}
    pyths = L.pyths_bin()
    if not pyths:
        pending.append("the `pyths` compiler (PYTHSCRIBE_PYTHS / target/release/pyths)")
        return problems, pending, stats
    fault = None
    if mutant == "auto-admits-str":
        # A4-R: the plant is the codegen's test fault, through the test-faults pyths
        tf = L.tf_pyths_bin()
        if not tf:
            pending.append("the test-faults pyths (PYTHSCRIBE_PYTHS_TEST_FAULTS) for the `auto_admits_str` fault")
            return problems, pending, stats
        pyths, fault = tf, "auto_admits_str"
    own = work is None
    work = Path(tempfile.mkdtemp(prefix="a4r_")) if own else Path(work)
    try:
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        stats["base"] = f"{golden['base_commit']} ({golden['pyths_version']})"
        head = table(pyths, work / "t", fault)
        problems += spot(pyths, work, fault)
    finally:
        if own:
            shutil.rmtree(work, ignore_errors=True)
    base = golden["programs"]
    stats["programs_base"] = len(base)
    stats["programs_head"] = len(head)
    compared = 0
    for pid, b in sorted(base.items()):
        h = head.get(pid)
        if h is None:
            problems.append(f"{pid}: in the base table, absent from head (a shrunk corpus)")
            continue
        compared += 1
        hs = shape(h)
        if hs != b:
            moved = sorted(f for f in set(hs) | set(b) if hs.get(f) != b.get(f))
            problems.append(f"{pid}: routing differs from base for {moved} "
                            f"(base={ {f: b.get(f) for f in moved} } head={ {f: hs.get(f) for f in moved} })")
    for pid in sorted(set(head) - set(base)):
        problems.append(f"{pid}: in the head corpus, absent from the base table (re-record deliberately)")
    stats["programs_compared"] = compared
    stats["wasm_functions_base"] = sum(1 for b in base.values() for v in b.values() if v == "wasm")
    stats["js_functions_base"] = sum(1 for b in base.values() for v in b.values() if v == "js")
    if compared != len(base) or not base:
        problems.append(f"INTEGRITY: {len(base)} base programs loaded, {compared} compared")
    return problems, pending, stats


def record() -> int:
    pyths = L.pyths_bin()
    work = Path(tempfile.mkdtemp(prefix="a4r_rec_"))
    try:
        head = table(pyths, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    ver = L.run([pyths, "--version"])[1].strip()
    rev = L.run(["git", "-C", str(REPO), "rev-parse", "--short=8", "HEAD"])[1].strip()
    base = L.run(["git", "-C", str(REPO), "merge-base", "HEAD", "main"])[1].strip()[:8]
    doc = {"schema": "a4-routing-table/1", "base_commit": base or rev, "recorded_at": rev, "pyths_version": ver,
           "note": "automatic routing (no --target) of every A.11 corpus program, recorded by the BASE compiler",
           "programs": {k: shape(v) for k, v in sorted(head.items())}}
    GOLDEN.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    n_w = sum(1 for b in doc["programs"].values() for v in b.values() if v == "wasm")
    print(f"a4_routing_marker: recorded {len(doc['programs'])} programs ({n_w} WASM functions) from {ver} at {rev}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mutant", choices=MUTANTS)
    ap.add_argument("--record", action="store_true")
    a = ap.parse_args(argv)
    if a.record:
        return record()
    problems, pending, stats = run(a.mutant)
    for k, v in stats.items():
        print(f"[a4-routing] {k}: {v}")
    for p in pending:
        print(f"[a4-routing] PENDING {p}")
    for p in problems[:40]:
        print(f"[a4-routing] RED {p}")
    if len(problems) > 40:
        print(f"[a4-routing] RED ... {len(problems) - 40} more")
    green = not problems and not pending
    print(f"[a4-routing] {'GREEN' if green else 'RED' if problems else 'PENDING'}: {len(problems)} problem(s)")
    return 0 if green else 1 if problems else 2


if __name__ == "__main__":
    sys.exit(main())
