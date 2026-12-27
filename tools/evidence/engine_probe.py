"""The third-party engine identity probe (req 4.1 item 4b; codex x1 B1).

    <engine interpreter> -m tools.evidence.engine_probe <distribution>

Run by the writer under the SAME interpreter that executed the engine (``EngineRun.argv``), from the
repository root. It prints exactly one canonical JSON line ``{"name":<distribution>,
"version":<installed version>}`` from ``importlib.metadata`` -- the version the engine actually had,
never a typed one -- and exits 0; an absent distribution exits 3. Stdlib only.
"""
from __future__ import annotations

import importlib.metadata
import json
import sys


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        print("usage: python -m tools.evidence.engine_probe <distribution>", file=sys.stderr)
        return 2
    try:
        version = importlib.metadata.version(argv[0])
    except importlib.metadata.PackageNotFoundError:
        print(f"engine_probe: distribution {argv[0]!r} is not installed", file=sys.stderr)
        return 3
    print(json.dumps({"name": argv[0], "version": version}, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
