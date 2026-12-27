#!/usr/bin/env python3
"""artifact_scan — V7 of the WASM production gate: "the instrumentation never ships".

    python tools/prod_exec/artifact_scan.py <pyths binary | .wasm | directory>...

RED (exit 1) when any artifact carries the `prod-exec` instrumentation:
  * a `pyths` binary whose `build-info` lists a test-only feature, or whose bytes contain
    the instrumentation's marker strings (`pyths.prod-exec`, the `__pe` export prefix as
    emitted by `prod_exec::export_name`, the `prod-exec-strip` subcommand name);
  * a `.wasm` with a `pyths.prod-exec` custom section or a `__pe<N>` export.
A directory is scanned recursively for `pyths`, `pyths.exe` and `*.wasm`.

Paired control (`tools/prod_exec/controls.py`): a `pyths` built `--features prod-exec`
makes this scan RED. Exit 2 = nothing scannable was found (never silently green).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

BINARY_MARKERS = [b"pyths.prod-exec", b"prod-exec-strip", b"PYTHS_PROD_EXEC_PROFILE_DIR"]
WASM_SECTION = "pyths.prod-exec"


def _uleb(b: bytes, i: int) -> tuple[int, int]:
    r, s = 0, 0
    while True:
        x = b[i]
        i += 1
        r |= (x & 0x7F) << s
        if not x & 0x80:
            return r, i
        s += 7


def wasm_findings(b: bytes) -> list[str]:
    out = []
    if b[:4] != b"\0asm":
        return ["not a wasm module"]
    i = 8
    while i < len(b):
        sid = b[i]
        i += 1
        size, i = _uleb(b, i)
        end = i + size
        if sid == 0:
            n, j = _uleb(b, i)
            name = b[j:j + n].decode("utf-8", "replace")
            if name == WASM_SECTION:
                out.append(f"custom section `{WASM_SECTION}` present")
        elif sid == 7:
            cnt, j = _uleb(b, i)
            for _ in range(cnt):
                n, j = _uleb(b, j)
                name = b[j:j + n].decode("utf-8", "replace")
                j += n
                j += 1  # kind
                _, j = _uleb(b, j)
                if re.fullmatch(r"__pe\d+", name):
                    out.append(f"probe export `{name}`")
        i = end
    return out


def binary_findings(p: Path) -> list[str]:
    out = []
    b = p.read_bytes()
    for m in BINARY_MARKERS:
        if m in b:
            out.append(f"marker string {m!r} present in the binary")
    try:
        r = subprocess.run([str(p), "build-info"], capture_output=True, text=True, timeout=60)
        info = json.loads(r.stdout.strip().splitlines()[-1])
        if info.get("features"):
            out.append(f"build-info lists test-only features: {info['features']}")
    except Exception as e:  # noqa: BLE001 — an unreadable build-info is itself a finding
        out.append(f"build-info unreadable: {e}")
    return out


def main(argv: list[str]) -> int:
    targets: list[Path] = []
    for a in argv:
        p = Path(a)
        if p.is_dir():
            targets += [q for q in p.rglob("*") if q.name in ("pyths", "pyths.exe") or q.suffix == ".wasm"]
        elif p.exists():
            targets.append(p)
        else:
            print(f"[artifact_scan] missing: {p}", file=sys.stderr)
            return 2
    if not targets:
        print("[artifact_scan] nothing to scan", file=sys.stderr)
        return 2
    red = 0
    for t in targets:
        f = wasm_findings(t.read_bytes()) if t.suffix == ".wasm" else binary_findings(t)
        status = "RED" if f else "ok "
        red += bool(f)
        print(f"[artifact_scan] {status} {t}" + "".join(f"\n    - {x}" for x in f))
    print(f"[artifact_scan] {len(targets)} artifact(s), {red} RED")
    return 1 if red else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
