"""``python -m tools.evidence.guard --tree T -- <cmd...>`` (req 8, R2-S4).

Hashes every file under ``T/assurance/`` (tracked or not; sorted relative path +
bytes) before and after the guarded command. If the digests differ it exits 1 with
``assurance/ modified by the guarded command`` whatever the command's status;
otherwise it returns the command's status. It compares before with AFTER, not with
HEAD, so a legitimate uncommitted append made before the gate still passes.
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

MSG = "assurance/ modified by the guarded command"


def digest(tree):
    base = Path(tree) / "assurance"
    h = hashlib.sha256()
    if base.exists():
        for p in sorted(base.rglob("*"), key=lambda q: q.relative_to(base).as_posix()):
            if p.is_file():
                rel = p.relative_to(base).as_posix().encode("utf-8")
                h.update(len(rel).to_bytes(8, "big") + rel)
                b = p.read_bytes()
                h.update(len(b).to_bytes(8, "big") + b)
    return h.hexdigest()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) < 4 or argv[0] != "--tree" or argv[2] != "--":
        print("usage: python -m tools.evidence.guard --tree T -- <cmd...>", file=sys.stderr)
        return 2
    tree, cmd = argv[1], argv[3:]
    before = digest(tree)
    try:
        rc = subprocess.run(cmd).returncode
    except OSError as e:
        print(f"guard: cannot run {cmd[0]!r}: {e}", file=sys.stderr)
        rc = 127
    after = digest(tree)
    print(f"guard: assurance/ digest before={before[:16]} after={after[:16]}", file=sys.stderr)
    if after != before:
        print(f"guard: {MSG}", file=sys.stderr)
        return 1
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
