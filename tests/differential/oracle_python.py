"""THE oracle ENV authority for the Python-driven differential lanes (#490s r5).

Python twin of `tests/differential/oracle_python.mjs` (the JS lanes' authority). CPython
randomizes str/bytes hashing per process, so a set/frozenset holding strs iterates -- and
reprs -- in a per-run order; an unpinned oracle turns any such row into a flake. Every lane
that spawns the live CPython oracle as a SUBPROCESS passes `env=oracle_env(...)`. The pin is
applied last so neither the caller's env nor the ambient environment can unpin it; it is the
same pin the conformance harness uses (tests/conformance/harness.py ORACLE_FIXED_ENV).

PYTHS_ORACLE_HASHSEED overrides the seed ONLY for the paired negative control; it is
announced on stderr.
"""
from __future__ import annotations

import os
import sys

_SEED = os.environ.get("PYTHS_ORACLE_HASHSEED", "0")
if _SEED != "0":
    print(f"[oracle] WARNING: PYTHONHASHSEED={_SEED} (control override; not the pinned 0)", file=sys.stderr)
ORACLE_ENV_PIN = {"PYTHONHASHSEED": _SEED}


def oracle_env(env: dict | None = None) -> dict:
    """Ambient env (or the caller's full env) with the oracle pin applied last."""
    return {**(os.environ if env is None else env), **ORACLE_ENV_PIN}
