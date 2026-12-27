"""The kernels of `spark_4_3.ipynb`, importable so Spark's Python workers load them by reference.

| kernel | shape | used for |
|---|---|---|
| `rule16(x: float) -> float` | element, 16 iterations with a branch | the timing (also written as a SQL expression, `RULE16_SQL`) |
| `qi(x: int) -> int` | element | the query forms, `bigint` column |
| `qf(x: float) -> float` | element, a NaN argument gives -1.0 | the query forms, `double` column |
| `qb(x: bool) -> bool` | element | the query forms, `boolean` column |
| `qs(s: str) -> str` | element, a missing value gives "NONE" (None) or "NAN" (NaN) | the query forms, `string` column |

The query-form kernels make the value their argument arrived as visible in the result where they can, so a row shows
what reached the kernel, not only that two arms agree.

The per-worker compile probe: when `SPARK43_PROBE_LOG` names a file, importing this module in a worker wraps the
engine's compile step (`engine.compile_engine`: the module's bytes compiled, or read from the engine cache) and its
module load (`engine._Kernel`) so that each call appends one JSON line (pid, what, kernel, lanes) to that file. The
wrappers call the originals unchanged; nothing else is changed.
"""
from __future__ import annotations

import json
import os

RULE16_SQL = "aggregate(sequence(0, 15), x, (t, i) -> CASE WHEN t > 100.0 THEN t * 0.5 - i ELSE t * 1.01 + 0.25 END)"


def rule16(x: float) -> float:
    t = x
    for i in range(16):
        t = t * 0.5 - i if t > 100.0 else t * 1.01 + 0.25
    return t


def qi(x: int) -> int:
    return x * 3 - 7


def qf(x: float) -> float:
    if x != x:
        return -1.0
    return x * 0.5 + 1.0


def qb(x: bool) -> bool:
    return not x


def qs(s: str) -> str:
    if s is None:
        return "NONE"
    if s != s:  # pandas 3's `str` dtype holds a missing value as NaN
        return "NAN"
    return "<" + s + ">"


QUERY_KERNELS = {"int": qi, "float": qf, "bool": qb, "string": qs}


def _install_probe() -> None:
    path = os.environ.get("SPARK43_PROBE_LOG")
    if not path:
        return
    from pythscribe.data import engine as E

    if getattr(E, "_spark43_probe", False):
        return
    E._spark43_probe = True

    def log(what: str, name: str, lanes) -> None:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"pid": os.getpid(), "what": what, "name": name, "lanes": list(lanes)}) + "\n")

    real_compile = E.compile_engine

    def compile_engine(name, source, lanes, *a, **kw):
        log("compile", name, lanes)
        return real_compile(name, source, lanes, *a, **kw)

    E.compile_engine = compile_engine
    real_kernel = E._Kernel

    class _Kernel(real_kernel):
        def __init__(self, data, name, fuel):
            super().__init__(data, name, fuel)
            log("load", name, self.lanes)

    E._Kernel = _Kernel


_install_probe()
