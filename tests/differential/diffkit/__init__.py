"""diffkit: THE shared validation toolkit (PLAN_DIFFKIT.md; `python3.14 tests/differential/diffkit --help`).

A generator imports this package and yields `diffkit.case(...)` from `cases()`; see tests/differential/README.md
"Adding a generator". A generator that sweeps a surface crosses it with `diffkit.catalogue` (the shared edge-value
catalogue) and proves each axis with `diffkit.catalogue.require`; it keeps no value table of its own."""
import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent))
from core import LANES, Case, DiffkitError, Pin, case, collect  # noqa: E402,F401
import catalogue  # noqa: E402,F401 -- THE shared edge-value catalogue (`diffkit.catalogue`)

_sys.path.pop(0)
