#!/usr/bin/env python3
"""loud_529 — the #529 loud-crash cluster 3-way differential.

Every `cases/*.ps` is a plain-Python PROGRAM that CPython 3.14 runs and that the JS
backend used to REJECT (compile-then-crash). One case per item of issue #529:

    01  `from __future__ import ...` — a compile-time directive (was an ES import of
        a package named `--future--` -> ERR_MODULE_NOT_FOUND); the js+wasm arm must
        still ADMIT the annotated kernels (future import does not disturb routing)
    02  the Ellipsis literal (was a bare JS `...` -> SyntaxError)
    03  `None` as the function: filter / itertools.filterfalse / key=None family,
        incl. bisect's keyword arguments (lo=/hi=/key=)
    04  int(s, base) with 0b/0o/0x prefixes, base 0, underscores, Unicode digits,
        the 4300-digit limit — plus a seeded generated sweep
    05  int.to_bytes / int.from_bytes (+ the `(127).to_bytes` literal receiver) —
        plus a seeded generated round-trip sweep

Each case runs on the same THREE arms as `../shadow_491` (the driver is reused) and
is diffed as exact stdout:

    cpython   the pinned oracle (PYTHS_ORACLE_PYTHON, default `py -3.14` / `python3.14`)
    js        `pyths compile --target js`      + node   (pyths-runtime -> runtime/src/index.js)
    js+wasm   `pyths compile --target js+wasm` + node   (glue entry: WASM + the JS twin)

Paired negative control: at the base commit e8708636 EVERY case is RED on both
compiled arms (evidence/base-e8708636.txt, produced by running this file from a
worktree of the base commit with the base binary); evidence/fixed.txt is the green
run. The CPython-refused forms of item 1 (unknown feature, `braces`, not at the
beginning of the file, barry_as_FLUFL) are pinned by the Rust controls in
crates/pyths_cli/tests/loud_529.rs and crates/pyths_parser (their base-RED /
mutation drills are recorded in evidence/).

Run from the repo root (needs target/{release,debug}/pyths[.exe], node, the oracle):
    python tests/differential/loud_529/run.py [--only NAME] [--keep]
Env: PYTHS_BIN, PYTHS_ORACLE_PYTHON, LOUD_529_SCRATCH.
"""
from __future__ import annotations

import importlib.util
import os
import shlex
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DRIVER = HERE.parent / "shadow_491" / "shadow_491.py"
DEFAULT_ORACLE = "py -3.14" if sys.platform == "win32" else "python3.14"


def main() -> int:
    spec = importlib.util.spec_from_file_location("shadow_491_driver", DRIVER)
    assert spec is not None and spec.loader is not None, DRIVER
    driver = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = driver  # the driver's @dataclass bodies resolve via sys.modules
    spec.loader.exec_module(driver)
    # `driver.main()` reads these module globals at call time.
    driver.CASES = HERE / "cases"
    driver.SCRATCH = Path(os.environ.get("LOUD_529_SCRATCH") or (HERE / ".scratch"))
    driver.ORACLE = shlex.split(os.environ.get("PYTHS_ORACLE_PYTHON", DEFAULT_ORACLE))
    return driver.main()


if __name__ == "__main__":
    sys.exit(main())
