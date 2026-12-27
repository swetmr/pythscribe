#!/usr/bin/env python3
"""V-B9 (spec 15-10-26-lib-bigint-completion, I9 / #512): the data-engine overflow claim says what ships.

    python tests/differential/bigint/claim_wording_gate.py [--plan-dir DIR] [--mutant reinsert]

The pip data engine (`engine=wasm`, `wasm(f)`) REFUSES an int64 overflow naming the row (and an inexact int
true division naming the operation); it never computes the arbitrary-precision value. So no published text
may claim that an overflowing UDF "matches CPython". The gate scans the repo's public texts (README.md,
TRUST.md, RELEASING.md, SKILL.md, technical_summary.md, docs/**/*.md, pythscribe/README.md) -- and, with
`--plan-dir`, the user's plan documents and the deck's slide/notes text -- for the old sentence, and
requires TRUST.md to state the I9 contract ("the result equals CPython, or the call is refused naming the
row"). The spine's V-A2-8 property test (an equal result, or a refusal) is the behavioural half.

Paired control: `--mutant reinsert` scans a copy of README.md with the old sentence re-inserted -> RED.
"""
from __future__ import annotations

import argparse
import re
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
OLD = re.compile(r"overflow[^.\n|]{0,80}\bmatch(?:es)?\s+CPython|\bmatch(?:es)?\s+CPython[^.\n|]{0,60}overflow"
                 r"|int64-overflowing UDF matches CPython", re.I)
CONTRACT = "the result equals CPython, or the call is refused naming the row"
OLD_SENTENCE = "Overflow: an int64-overflowing UDF matches CPython (the data engine)."


def texts(plan_dir):
    files = [REPO / n for n in ("README.md", "TRUST.md", "RELEASING.md", "SKILL.md", "technical_summary.md")]
    files += sorted((REPO / "docs").rglob("*.md")) + [REPO / "pythscribe" / "README.md"]
    for f in files:
        if f.exists():
            yield f.relative_to(REPO).as_posix(), f.read_text(encoding="utf-8", errors="replace")
    if plan_dir:
        for f in sorted(Path(plan_dir).glob("*.md")):
            yield f"plan/{f.name}", f.read_text(encoding="utf-8", errors="replace")
        for f in sorted(Path(plan_dir).glob("*.pptx")):
            z = zipfile.ZipFile(f)
            body = " ".join(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf-8", "ignore"))
                            for n in z.namelist() if n.endswith(".xml") and ("slide" in n or "notes" in n))
            yield f"plan/{f.name}", body


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan-dir")
    ap.add_argument("--mutant", choices=["reinsert"])
    a = ap.parse_args()
    bad = 0
    seen_contract = False
    for name, body in texts(a.plan_dir):
        if a.mutant == "reinsert" and name == "README.md":
            body = body + "\n" + OLD_SENTENCE + "\n"
        if name == "TRUST.md" and CONTRACT in " ".join(body.replace("**", "").split()):
            seen_contract = True
        for m in OLD.finditer(body):
            line = body.count("\n", 0, m.start()) + 1
            print(f"RED {name}:{line}: the old claim ({' '.join(m.group(0).split())[:120]!r}); the I9 wording is "
                  f"\"{CONTRACT}\"")
            bad += 1
    if not seen_contract:
        print(f"RED TRUST.md does not state the I9 contract (\"{CONTRACT}\")")
        bad += 1
    print("V-B9 claim wording: " + ("GREEN" if bad == 0 else f"RED ({bad})"))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
