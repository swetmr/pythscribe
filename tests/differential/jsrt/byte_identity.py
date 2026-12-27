#!/usr/bin/env python3
"""#jsrt byte-identity check: for programs that bind NO reserved name, the emitted JS (and any glue /
wasm) must be byte-identical between a BASE compiler and the fixed one -- the user-identifier mapping
only moves when a user name spells a helper.

Corpus: every row of tests/differential/cpython_corpus.json + tests/differential/corpus.d/*.json,
materialised exactly as tests/differential/run.mjs does (`<setup>\\nprint(repr(<expr>))\\n`). Rows whose
program binds a reserved name (none today; checked against verification/reserved-names.txt) are
reported separately -- for them a difference is EXPECTED.

Usage:  python tests/differential/jsrt/byte_identity.py --base <pyths-at-02c82498> [--new <pyths>]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent
DIFF = HERE.parent
EXE = "pyths.exe" if sys.platform == "win32" else "pyths"
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def rows() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    main = json.loads((DIFF / "cpython_corpus.json").read_text(encoding="utf-8"))
    files = [("main", main)]
    for p in sorted((DIFF / "corpus.d").glob("*.json")):
        if p.name == "MANIFEST.json":
            continue
        files.append((p.stem, json.loads(p.read_text(encoding="utf-8"))))
    for label, data in files:
        entries = data if isinstance(data, list) else data.get("cases", data.get("entries", []))
        for i, e in enumerate(entries):
            if not isinstance(e, dict) or "expr" not in e or e.get("_skip"):
                continue
            setup = e.get("_setup") or e.get("setup") or ""
            out.append((f"{label}_{i:04d}", f"{setup}\n" if setup else "" if False else (f"{setup}\n" if setup else "") + f"print(repr({e['expr']}))\n"))
    return out


def compile_all(pyths: str, programs: list[tuple[str, str]], out: pathlib.Path) -> dict[str, dict[str, str]]:
    out.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHS_NO_CACHE="1")
    hashes: dict[str, dict[str, str]] = {}
    for cid, src in programs:
        ps = out / f"{cid}.ps"
        ps.write_text(src, encoding="utf-8")
        r = subprocess.run([pyths, "compile", str(ps)], capture_output=True, text=True, env=env, cwd=str(out))
        files: dict[str, str] = {"rc": str(r.returncode)}
        for ext in (".js", ".glue.js", ".wasm", ".d.ts"):
            f = out / f"{cid}{ext}"
            if f.exists():
                files[ext] = hashlib.sha256(f.read_bytes()).hexdigest()
        hashes[cid] = files
    return hashes


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--new", default=str(ROOT / "target" / "release" / EXE))
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    reserved = {l.strip() for l in (ROOT / "verification" / "reserved-names.txt").read_text(encoding="utf-8").splitlines()
                if l.strip() and not l.startswith("#")}
    # a JS reserved word (`default`, `delete`, ...) was already escaped `<name>$` in the JS before this fix; the
    # `.d.ts` now declares that same spelling (dts.rs), so a program binding one is EXPECTED to differ in `.d.ts`
    # only (its `.js` must still be byte-identical) -- read the list from the one authority, which r2 moved to
    # pyths_syntax::js_reserved (shared with the WASM glue)
    src = (ROOT / "crates" / "pyths_syntax" / "src" / "js_reserved.rs").read_text(encoding="utf-8")
    body = src.split("pub fn is_js_reserved_word", 1)[1].split("\n}\n", 1)[0]
    reserved |= set(re.findall(r'"([A-Za-z_][A-Za-z0-9_]*)"', body))
    reserved_table = {l.strip() for l in (ROOT / "verification" / "reserved-names.txt").read_text(encoding="utf-8").splitlines()
                      if l.strip() and not l.startswith("#")}
    programs = rows()
    binds = {cid for cid, src in programs if reserved & set(IDENT.findall(src))}
    work = pathlib.Path(tempfile.mkdtemp(prefix="jsrt_bytes_", dir=ROOT / "target"))
    try:
        hb = compile_all(a.base, programs, work / "base")
        hn = compile_all(a.new, programs, work / "new")
    finally:
        if not a.keep:
            shutil.rmtree(work, ignore_errors=True)
    same = diff = 0
    red: list[str] = []
    expected: list[str] = []
    for cid, _ in programs:
        if hb[cid] == hn[cid]:
            same += 1
        else:
            diff += 1
            # a program that binds a reserved name may differ, but its `.js` differs only if the name is in the
            # compiler-reserved set (a JS reserved word was already escaped in the JS: `.d.ts`-only)
            js_same = hb[cid].get(".js") == hn[cid].get(".js")
            ok = cid in binds and (js_same or any(n in reserved_table for n in IDENT.findall(dict(programs)[cid])))
            (expected if ok else red).append(f"{cid}: base={hb[cid]} new={hn[cid]}")
    print(f"[jsrt-bytes] {len(programs)} programs: {same} byte-identical, {diff} differ "
          f"({len(expected)} bind a reserved name -> expected; {len(red)} unexpected)")
    for r in red[:40]:
        print("  RED", r)
    for r in expected[:10]:
        print("  expected", r)
    print("[jsrt-bytes] RED" if red else "[jsrt-bytes] GREEN")
    return 1 if red else 0


if __name__ == "__main__":
    raise SystemExit(main())
