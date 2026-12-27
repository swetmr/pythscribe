"""The child-process target of test_e3_verdicts' fork/spawn lifecycle test (sweep18b A44).

Under `spawn` the child unpickles its target by IMPORTING the target's module. That import happens in a fresh
interpreter on the parent's `sys.path`. In the pip gate's FULL run (`pytest tests/pythscribe tests/assurance`), the
first `conftest` on that path is tests/assurance's. A test module that does `from conftest import ...` at import time
then fails in the child before the target runs. So the target lives here: this module imports no `conftest`, only the
standard library, pandas, pythscribe and `m3_common` (whose `conftest` imports are inside its fixtures).
"""
from __future__ import annotations

import warnings


def child_calls(q, path, call, fk=None):
    """In the child: the report before and after two fallen-back calls (`fk`: the parent's own function, under
    `fork`; else the kernel loaded from `path`)."""
    import importlib.util

    import pandas as pd_
    import pythscribe.data as PD_
    from pythscribe import wasm as wasm_

    from m3_common import engine_map

    if fk is None:
        spec = importlib.util.spec_from_file_location("e3v_fork_kernel", path)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        fk = m.fk
    before = sum(r["calls"] for r in PD_.fallback_report())
    if call:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            engine_map(pd_.Series([1.0]), fk, engine=wasm_)
            wasm_(fk)(2.0)  # the scalar entry: the UDF's own lock
    q.put((before, sum(r["calls"] for r in PD_.fallback_report())))
