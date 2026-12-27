#!/usr/bin/env python3
"""V-B11: the D2 decimal-conversion census (spec 15-10-26-lib-bigint-completion, requirements D2 / I6).

    python tests/differential/bigint/conversion_census.py            # REPORT mode: list + count (T8)
    python tests/differential/bigint/conversion_census.py --hard     # every site authority or allowlisted
    python tests/differential/bigint/conversion_census.py --hard --mutant fixture   # paired control

Scope: both runtime copies' sources (runtime/src/**/*.js, non-test; the pip copy
pythscribe/_runtime/pyths-runtime/src is a byte mirror of it, gated by scripts/verify_runtime_mirror.py)
and the codegen inline mirror (the `r#"..."#` raw strings of crates/pyths_codegen_js/src/emit.rs).

Pattern set (D2: a site that may turn an int into decimal text or decimal text into an int):
  tostring   a radix-less or radix-10 `.toString()`
  string     `String(`
  parseint   `parseInt(`
  bigint     `BigInt(` (text or number -> BigInt)
  numtext    `Number(` of a text-named operand (s / str / text / tok / token / digits)
HARD mode: each site either calls the I6 authority pair on the same line (`__pyIntToDec` /
`__pyIntFromDec`) or is listed in conversion_census_allow.json under its (file, normalised line)
key with a reason. A new site, or an edited allowlisted line, is RED until classified. A stale
allowlist entry (its line no longer exists) is RED too (two-sided).

Template interpolation and `+` concatenation of an int are not statically typable here; they are
counted in REPORT mode (advisory) and covered behaviourally by V-B5 (every I6 sink x {4300, 4301}).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
ALLOW = Path(__file__).resolve().parent / "conversion_census_allow.json"
AUTHORITY = re.compile(r"__pyIntToDec|__pyIntFromDec|__pyIntTextLimit")
PATTERNS = {
    # (also through the trusted call primitive: `__pyFnCall(__pyExcHost(x.toString), x)` / `..., x, 10)`)
    "tostring": re.compile(r"\.toString\(\s*(?:10\s*)?\)|__pyExcHost\([\w$.\[\]]+\.toString\), [^,()]+(?:,\s*10\s*)?\)"),
    "string": re.compile(r"(?<![\w$.])String\("),
    "parseint": re.compile(r"(?<![\w$])parseInt\("),
    "bigint": re.compile(r"(?<![\w$.])BigInt\((?!\s*\d+\s*\))"),
    "numtext": re.compile(r"(?<![\w$.])Number\(\s*(?:s|str|text|tok|token|digits|src)\s*[,)]"),
}
ADVISORY = {
    "template": re.compile(r"\$\{"),
}
FIXTURE = ("runtime/src/stdlib/__census_fixture__.js",
           "function __jsonScalar(v) { if (typeof v === \"bigint\") return BigInt(v).toString(); }")


def _strip_comment(line: str) -> str:
    s = line.strip()
    if s.startswith("//") or s.startswith("*") or s.startswith("/*"):
        return ""
    # drop a trailing // comment that is not inside a string (good enough for this code base)
    m = re.search(r"\s//\s", line)
    return line[: m.start()] if m else line


def sources(mutant: str | None):
    for p in sorted((REPO / "runtime" / "src").rglob("*.js")):
        if p.name.endswith((".test.js",)) or "fixtures" in p.parts:
            continue
        yield p.relative_to(REPO).as_posix(), p.read_text(encoding="utf-8").splitlines()
    emit = REPO / "crates" / "pyths_codegen_js" / "src" / "emit.rs"
    text = emit.read_text(encoding="utf-8")
    lines = []
    for m in re.finditer(r'r#"(.*?)"#', text, re.S):
        lines.extend(m.group(1).splitlines())
    yield "crates/pyths_codegen_js/src/emit.rs#inline", lines
    if mutant == "fixture":
        yield FIXTURE[0], [FIXTURE[1]]


def census(mutant: str | None):
    sites, adv = [], Counter()
    for rel, lines in sources(mutant):
        for i, raw in enumerate(lines, 1):
            line = _strip_comment(raw)
            if not line:
                continue
            for name, pat in PATTERNS.items():
                for _ in pat.finditer(line):
                    sites.append({"file": rel, "line": i, "pattern": name, "text": raw.strip()[:240],
                                  "authority": bool(AUTHORITY.search(line))})
            for name, pat in ADVISORY.items():
                adv[(rel, name)] += len(pat.findall(line))
    return sites, adv


def key(s: dict) -> str:
    return f"{s['file']}::{s['pattern']}::{s['text']}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hard", action="store_true")
    ap.add_argument("--mutant", choices=["fixture"])
    ap.add_argument("--json")
    a = ap.parse_args()
    sites, adv = census(a.mutant)
    by = Counter((s["file"], s["pattern"]) for s in sites)
    print(f"V-B11 census: {len(sites)} sites ({sum(1 for s in sites if s['authority'])} via the I6 authority)")
    for (f, p), n in sorted(by.items()):
        print(f"  {n:4d}  {p:9s} {f}")
    print(f"  advisory (not typable statically; V-B5 covers): "
          f"{sum(adv.values())} template interpolations")
    if a.json:
        Path(a.json).write_text(json.dumps(sites, indent=1), encoding="utf-8")
    if not a.hard:
        print("REPORT mode (no gate)")
        return 0
    allow = json.loads(ALLOW.read_text(encoding="utf-8")) if ALLOW.exists() else {"sites": {}}
    entries = allow["sites"]
    reasons = allow.get("reasons", {})
    bad = 0
    seen = set()
    for s in sites:
        k = key(s)
        if s["authority"]:
            continue
        if k in entries:
            seen.add(k)
            if entries[k] not in reasons:
                print(f"RED: allowlist reason {entries[k]!r} is not a registered reason ({k})")
                bad += 1
            continue
        print(f"RED: unclassified conversion site {s['file']}:{s['line']} [{s['pattern']}] {s['text']}")
        bad += 1
    for k in entries:
        if k not in seen:
            print(f"RED: stale allowlist entry (line gone or now via the authority): {k}")
            bad += 1
    print(f"HARD mode: {'GREEN' if bad == 0 else f'RED ({bad})'}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
