#!/usr/bin/env python3
"""wasm_sha_list — the byte-identity evidence for a compiler milestone (#493a M0 exit).

For every module of the wasm_net corpus (`wasm_net.corpus()`) and every Livermore kernel
(`tests/differential/livermore/*.ps`), compile with `pyths compile --target js+wasm
--verbose` (cache off) and print ONE line per module:

    <corpus>/<module>  admitted=<sorted admitted set>  wasm=<sha256 of the .wasm | ->

The list is committed before and after a milestone (`specs/.../evidence/m0-wasm-sha-{before,
after}.txt`); a milestone that must not change compiler behaviour has identical lines for
every module present on both sides (rows the milestone ADDS to the corpus appear only in the
`after` list and are listed separately in the evidence). Run from the repo root:

    python tests/differential/wasm_net/wasm_sha_list.py [--out FILE]
Env: PYTHS_BIN (default target/release/pyths[.exe]), WASM_NET_SCRATCH.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import wasm_net  # noqa: E402  (the corpus + PYTHS resolution are the net's own)

LIVERMORE = HERE.parent / "livermore"
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def compile_one(pyths: str, src: Path, out_js: Path) -> tuple[list[str], str]:
    env = {**os.environ, "PYTHS_NO_CACHE": "1"}
    r = subprocess.run([pyths, "compile", str(src), "--target", "js+wasm", "-o", str(out_js), "--verbose"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=600, check=False)
    log = ANSI.sub("", (r.stdout or "") + (r.stderr or ""))
    admitted = sorted(set(re.findall(r"WASM: (\w+)", log)))
    wasm = out_js.with_suffix(".wasm")
    sha = hashlib.sha256(wasm.read_bytes()).hexdigest() if wasm.exists() else ("-" if r.returncode == 0 else "compile-fail")
    return admitted, sha


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", help="write the list here (also printed)")
    args = ap.parse_args()
    pyths = str(wasm_net.PYTHS)
    if not Path(pyths).exists():
        print(f"[wasm_sha_list] pyths binary not found: {pyths}", file=sys.stderr)
        return 2
    scratch = Path(os.environ.get("WASM_NET_SCRATCH") or (HERE / ".scratch_sha"))
    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.mkdir(parents=True)
    lines = []
    for mod in wasm_net.corpus(None):
        src = scratch / f"{mod.name}.ps"
        src.write_text(mod.source.lstrip("\n"), encoding="utf-8")
        admitted, sha = compile_one(pyths, src, scratch / f"{mod.name}.js")
        lines.append(f"wasm_net/{mod.name}  admitted={admitted}  wasm={sha}")
    for name, source in wasm_net.DETERMINISM_MODULES.items():
        src = scratch / f"det_{name}.ps"
        src.write_text(source, encoding="utf-8")
        admitted, sha = compile_one(pyths, src, scratch / f"det_{name}.js")
        lines.append(f"wasm_net/determinism::{name}  admitted={admitted}  wasm={sha}")
    for src in sorted(LIVERMORE.glob("*.ps")):
        admitted, sha = compile_one(pyths, src, scratch / f"{src.stem}.js")
        lines.append(f"livermore/{src.stem}  admitted={admitted}  wasm={sha}")
    ver = subprocess.run([pyths, "--version"], capture_output=True, text=True, check=False).stdout.strip()
    header = f"# wasm_sha_list: pyths={ver} modules={len(lines)}"
    text = "\n".join([header, *lines]) + "\n"
    print(text, end="")
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8", newline="\n")
    shutil.rmtree(scratch, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
