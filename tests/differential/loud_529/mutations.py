#!/usr/bin/env python3
"""loud_529 mutation drills — the paired NEGATIVE controls for the #529 fix.

Each mutation disables ONE arm of the fix, rebuilds the shipped `pyths` binary (the runtime
is embedded at build time), runs the Rust controls that pin that arm, records which went
RED, and restores the file byte-for-byte from memory (works on an uncommitted tree too).
A control that stayed GREEN under the mutation that removes its property would be vacuous;
the ledger shows every arm is load-bearing.

    python tests/differential/loud_529/mutations.py [--only M1,M4]

Writes tests/differential/loud_529/evidence/mutation-drills.txt.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent
LEDGER = HERE / "evidence" / "mutation-drills.txt"

PARSER = "crates/pyths_parser/src/parser.rs"
PLIB = "crates/pyths_parser/src/lib.rs"
EMIT = "crates/pyths_codegen_js/src/emit.rs"
TABLE = "crates/pyths_codegen_js/src/method_table.rs"
RT = "runtime/src/runtime.js"
OPS = "runtime/src/operators.js"
BISECT = "runtime/src/stdlib/bisect.js"

CLI = ("pyths_cli", "loud_529")
PARSE_T = ("pyths_parser", "future_import_529")

# (id, description, [(file, old, new)], [(crate, test-target)] expected to go RED)
MUTATIONS = [
    ("M1", "parser: no `__future__` validation (unknown feature / braces / position accepted)",
     [(PARSER, "if level == 0 && full_module == \"__future__\" {", "if false && level == 0 && full_module == \"__future__\" {")],
     [PARSE_T, CLI]),
    ("M2", "parse(): the directive is NOT dropped (reaches the backends as an ES import)",
     [(PLIB, "module.body.retain(|s| !parser::is_future_import(s));", "module.body.retain(|s| true || !parser::is_future_import(s));")],
     [PARSE_T, CLI]),
    ("M3", "codegen: the `...` literal is emitted verbatim (not the Ellipsis singleton)",
     [(EMIT, "if name == \"...\" {\n                    // #529: the parser spells", "if name == \"....\" {\n                    // #529: the parser spells")],
     [CLI]),
    ("M4", "runtime: filter(None, it) calls None (no identity predicate)",
     [(RT, "if (pyBool(pred === null ? x : pred(x))) yield x;", "if (pyBool(pred(x))) yield x;")],
     [CLI]),
    ("M10", "review r1 B1: `undefined` treated as None (identity filter) in filter AND filterfalse",
     [(RT, "    let pred = null;\n    if (fn !== null) {", "    let pred = null;\n    if (fn !== null && fn !== undefined) {"),
      ("runtime/src/stdlib/itertools.js", "const none = predicate === null;", "const none = predicate === null || predicate === undefined;")],
     [CLI]),
    ("M11", "review r1 S1: filter is EAGER again (predicate runs at construction)",
     [(RT, "    return __pyFilterGen(fn, it);", "    return [...__pyFilterGen(fn, it)];")],
     [CLI]),
    ("M12", "review r1 S2: insort splices ANY Array (a tuple is silently mutated)",
     [(BISECT, "if (Array.isArray(a) && !a.__pytuple__) {", "if (Array.isArray(a)) {")],
     [CLI]),
    ("M13", "review r1 S3: to_bytes/from_bytes not readable as values",
     [(RT, "    if ((name === \"to_bytes\" || name === \"from_bytes\")\n", "    if (false && (name === \"to_bytes\" || name === \"from_bytes\")\n")],
     [CLI]),
    ("M5", "runtime: int(s, base) ignores the 0x/0o/0b prefix",
     [(OPS, "if ((p === \"x\" && (b === 16 || b === 0))", "if (false && (p === \"x\" && (b === 16 || b === 0))")],
     [CLI]),
    ("M6", "codegen: `.to_bytes` / `.from_bytes` not lowered (verbatim JS method call)",
     [(TABLE, "Entry::rt(\"to_bytes\", ReceiverKind::Multi, \"pyIntToBytes\"),", "Entry::rt(\"to_bytes_off\", ReceiverKind::Multi, \"pyIntToBytes\"),"),
      (TABLE, "Entry::rt(\"from_bytes\", ReceiverKind::Multi, \"pyIntFromBytes\"),", "Entry::rt(\"from_bytes_off\", ReceiverKind::Multi, \"pyIntFromBytes\"),")],
     [CLI]),
    ("M7", "inline mirror: the hand-inlined __pyIsInstance loses its `ellipsis` case",
     [(EMIT, "            case \"ellipsis\": return obj === __pyEllipsis;\n            case \"object\": return true;", "            case \"object\": return true;")],
     [CLI]),
    ("M8", "codegen: to_bytes/from_bytes keywords as a bare plain object (no __pyMarkKw carrier)",
     [(EMIT, "const MARKED_KW_HELPERS: &[&str] = &[\"pyIntToBytes\", \"pyIntFromBytes\"];", "const MARKED_KW_HELPERS: &[&str] = &[];")],
     [CLI]),
    ("M9", "runtime: bisect ignores key=",
     [(BISECT, "if (pyLt(key === null ? v : key(v), x)) lo = mid + 1;", "if (pyLt(v, x)) lo = mid + 1;")],
     [CLI]),
]


def sh(cmd: list[str]) -> subprocess.CompletedProcess:
    env = {**os.environ, "CARGO_INCREMENTAL": "0", "CARGO_PROFILE_DEV_DEBUG": "line-tables-only",
           "CARGO_PROFILE_TEST_DEBUG": "line-tables-only"}
    return subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, check=False)


def run_tests(targets) -> dict[str, str]:
    out = {}
    for crate, test in targets:
        r = sh(["cargo", "test", "-p", crate, "--test", test])
        m = re.search(r"test result: (\w+)\. (\d+) passed; (\d+) failed", r.stdout + r.stderr)
        fails = re.findall(r"^test (\S+) \.\.\. FAILED", r.stdout, re.M)
        verdict = f"{m.group(1)} ({m.group(2)} passed, {m.group(3)} failed)" if m else f"BUILD/RUN ERROR rc={r.returncode}"
        out[f"{crate}::{test}"] = verdict + (f"  RED: {', '.join(fails)}" if fails else "")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only")
    ns = ap.parse_args()
    only = set(ns.only.split(",")) if ns.only else None
    lines = ["# loud_529 mutation drills (each arm disabled in turn; RED = the control caught it)", ""]
    ok = True
    for mid, desc, edits, targets in MUTATIONS:
        if only and mid not in only:
            continue
        saved = {}
        try:
            for f, old, new in edits:
                p = ROOT / f
                src = saved.setdefault(f, p.read_text(encoding="utf-8"))
                cur = p.read_text(encoding="utf-8")
                assert cur.count(old) == 1, f"{mid}: anchor not unique in {f}: {old[:60]!r}"
                p.write_text(cur.replace(old, new, 1), encoding="utf-8", newline="")
            b = sh(["cargo", "build", "-p", "pyths_cli"])
            res = run_tests(targets) if b.returncode == 0 else {"build": "BUILD FAILED"}
        finally:
            for f, src in saved.items():
                (ROOT / f).write_text(src, encoding="utf-8", newline="")
        red = all("failed" in v and not v.startswith("ok") for v in res.values())
        ok &= red
        lines.append(f"{mid} {'RED (caught)' if red else 'GREEN — VACUOUS CONTROL'}: {desc}")
        for k, v in res.items():
            lines.append(f"    {k}: {v}")
        print(lines[-1 - len(res)], flush=True)
    sh(["cargo", "build", "-p", "pyths_cli"])  # restore the fixed binary
    LEDGER.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
