"""Spine M4 EXIT (plans/PLAN_spine_M4.md §4 items 1-5): `df.apply(f, axis=1, engine=wasm)` end to end in a
subprocess where `import pyarrow` FAILS (a meta-path blocker, asserted RED first: V-A2-13) and `node` is NOT on PATH
(asserted first: V-N1), on every interpreter available:

* the FRESH VENV of the exit criterion -- only `pip install -e <this checkout> pandas polars`, nothing else (no
  pyarrow, no pytest, no hypothesis) -- given by `PYTHSCRIBE_M4_VENV=<its python>` (created with
  `py -3.14 -m venv <dir> && <dir>/Scripts/python -m pip install -e . pandas polars`);
* `py -3.14` (pandas 3.0.5, no pyarrow installed at all);
* this interpreter (pyarrow installed, blocked).

The leg runs the V-A2-5 apply property over 500 MIXED + 500 HOMOGENEOUS frames from THE generator (`m4_frames.py`,
a seeded `random.Random`: the same generator and equivalence rule the Hypothesis property uses), the flagship
`clean_row`, pre-decorated reuse (an `@wasm(signature=...)` kernel built by `pythscribe.build`, then 0 compiles on
an empty engine cache, its undecorated twin 1), the conditional warning (1 without the engine, 0 with it), the 3a
overflow through apply, and `_engine_probe() and _engine_present()`. Paired controls: a broken blocker (pyarrow
importable) and a node still on PATH each FAIL the leg before it runs.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest

from conftest import gate
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority
from m3_common import DATA_ENGINE, REPO, engine_child_env, release_pyths, scrubbed_env

LEG = r'''
import importlib.abc, json, os, random, shutil, sys, textwrap, warnings
BLOCK = os.environ.get("M4_BLOCK_PYARROW", "1") == "1"
class _NoPyarrow(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "pyarrow" or name.startswith("pyarrow."):
            # ModuleNotFoundError, as for a package that is not installed (polars 2.x probes for pyarrow at import
            # and treats only that class as "absent")
            raise ModuleNotFoundError("pyarrow is blocked (V-A2-13)", name=name)
if BLOCK:
    sys.meta_path.insert(0, _NoPyarrow())
out = {}
try:
    import pyarrow  # noqa: F401
    out["pyarrow_importable"] = True
except ImportError:
    out["pyarrow_importable"] = False
out["node"] = shutil.which("node")
if out["pyarrow_importable"] or out["node"]:
    print(json.dumps(out)); sys.exit(3)       # the paired control: the leg never runs vacuously
sys.path.insert(0, sys.argv[1])
warnings.filterwarnings("ignore", category=RuntimeWarning)
import pandas as pd
import pythscribe
import m4_frames as FR, m4_kernels as K
from pythscribe import wasm
from pythscribe.data import _engine_present, _engine_probe, engine as E
from pythscribe.decorators import WasmGranularityWarning, WasmOutputOverflow
out["pandas"], out["pythscribe"] = pd.__version__, pythscribe.__file__
try:
    import polars
    out["polars"] = polars.__version__
except ImportError:
    out["polars"] = None
# 1. the V-A2-5 apply property (THE generator, a seeded Random)
counts, fails = {}, []
for cls, make in (("mixed", FR.mixed_frame), ("homo", FR.homogeneous_frame)):
    rnd = random.Random(20261021)
    for _ in range(500):
        f, df = make(rnd)
        kind, why = FR.judge(FR.outcome(lambda: df.apply(f, axis=1, engine=wasm)),
                             FR.outcome(lambda: df.apply(f, axis=1)), df)
        counts[f"{cls}:{kind}"] = counts.get(f"{cls}:{kind}", 0) + 1
        if why is not None and len(fails) < 5:
            fails.append([cls, f.__name__, why, str(df.to_dict("list"))[:300]])
out["counts"], out["fails"] = counts, fails
# 2. the flagship
df = pd.DataFrame({"sku": ["a", "b", "c", "d"], "price": [2.5, float("nan"), 4.0, -1.0],
                   "qty": pd.Series([3, 2, None, 5], dtype=object)})
e, o = df.apply(K.clean_row, axis=1, engine=wasm), df.apply(K.clean_row, axis=1)
out["flagship"] = FR.same_series(e, o) is None and e.tolist()[0] == 7.5
# 3. 3a through apply
try:
    pd.DataFrame({"a": [3, 3_037_000_500]}, index=["p", "q"]).apply(K.sq_row, axis=1, engine=wasm)
    out["3a"] = "no-raise"
except WasmOutputOverflow as ex:
    out["3a"] = [ex.row, ex.index_label, ex.reason]
# 4. pre-decorated reuse: build the AOT engine artifact, then a FRESH import on an empty engine cache
open("aotmod.py", "w").write(textwrap.dedent("""
    from pythscribe import wasm


    @wasm(signature={"row": {"a": "int64", "b": "int64"}})
    def addab(row) -> int:
        return row["a"] + row.b


    def addab_twin(row) -> int:
        return row["a"] + row.b
"""))
from pythscribe.build import build_module
build_module("aotmod.py", quiet=True)
os.environ["PYTHSCRIBE_CACHE"] = os.environ["M4_EMPTY_ENGINE_CACHE"]  # a second, EMPTY root (the authority)
sys.path.insert(0, ".")
import aotmod
fr = pd.DataFrame({"a": [1, 2, 3], "b": [10, 20, 30]})
r = fr.apply(aotmod.addab, axis=1, engine=wasm)
u = E.udf_for(aotmod.addab)
t = fr.apply(aotmod.addab_twin, axis=1, engine=wasm)
ut = E.udf_for(aotmod.addab_twin)
out["reuse"] = [r.tolist() == [11, 22, 33], u.compiles, u.batch_crossings, t.tolist() == [11, 22, 33], ut.compiles]
# 5. the conditional warning (R-A1-6): a @wasm row kernel called per row without the engine warns once
open("decmod.py", "w").write("from pythscribe import wasm\n\n\n@wasm\ndef rowk(row) -> int:\n    return row['a'] * 2\n")
import decmod
def n_warn(fn):
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always")
        fn()
    return sum(issubclass(w.category, WasmGranularityWarning) for w in rec)
g = pd.DataFrame({"a": [1, 2, 3, 4], "s": list("wxyz")})
out["warn"] = [n_warn(lambda: g.apply(decmod.rowk, axis=1, engine=wasm)), n_warn(lambda: g.apply(decmod.rowk, axis=1))]
out["probe"] = [_engine_present(), _engine_probe()]
# 6. polars (installed by the exit's `pip install ... polars`): a polars DataFrame has no row-kernel entry (D-M4-8);
# M3's map_batches leg is recorded, not asserted here (its own exit test pins it)
try:
    import polars as pl
    from pythscribe.decorators import WasmEngineRefusal
    try:
        wasm(K.isum)(pl.DataFrame({"a": [1], "b": [2]}))
        out["pl_frame"] = "no-raise"
    except WasmEngineRefusal as ex:
        out["pl_frame"] = [ex.reason, "to_pandas()" in str(ex)]
    try:
        got = pl.DataFrame({"x": [1.5, 2.0]}).select(pl.col("x").map_batches(wasm(K.per_elem))).to_series().to_list()
        out["pl_map_batches"] = got
    except Exception as ex:  # noqa: BLE001
        out["pl_map_batches"] = f"{type(ex).__name__}: {str(ex)[:200]}"
except ImportError:
    out["pl_frame"] = out["pl_map_batches"] = None
print(json.dumps(out))
'''


def _interpreters() -> list[tuple[str, list[str]]]:
    out = [("this", [sys.executable])]
    py = shutil.which("py")
    if py:
        r = subprocess.run([py, "-3.14", "-c", "import pandas, wasmtime"], capture_output=True, timeout=120)
        if r.returncode == 0:
            out.append(("py314", [py, "-3.14"]))
    venv = os.environ.get("PYTHSCRIBE_M4_VENV")
    if venv:
        out.append(("fresh-venv", [venv]))
    return out


def _run(interp, tmp_path, *, block=True, scrub=True, pythonpath=True):
    p = release_pyths()
    gate(p is not None, "a release pyths is required")
    # review r1 S2: child_env = an authority root + PYTHONPATH=<this checkout> (the package under test)
    env = engine_child_env(new_jit_cache(), base=scrubbed_env(no_node=scrub), PYTHSCRIBE_PYTHS=str(p),
                           M4_EMPTY_ENGINE_CACHE=str(new_jit_cache("empty")), M4_BLOCK_PYARROW="1" if block else "0")
    if not pythonpath:
        env.pop("PYTHONPATH", None)  # the fresh venv: pythscribe is ITS install (editable), nothing on PYTHONPATH
    return subprocess.run([*interp, "-c", LEG, str(DATA_ENGINE)], capture_output=True, text=True, env=env,
                          timeout=1800, cwd=str(tmp_path))


@pytest.mark.parametrize("name,interp", _interpreters(), ids=[n for n, _ in _interpreters()])
def test_m4_exit_without_pyarrow_and_without_node(name, interp, tmp_path):
    r = _run(interp, tmp_path, pythonpath=name != "fresh-venv")
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    print(f"[{name}] pandas {out['pandas']} polars {out['polars']} counts {out['counts']} "
          f"reuse {out['reuse']} warn {out['warn']} pl_frame {out['pl_frame']} pl_map_batches {out['pl_map_batches']}")
    assert out["pyarrow_importable"] is False and out["node"] is None
    assert out["fails"] == [], out["fails"]
    assert out["counts"].get("mixed:ok", 0) >= 300 and out["counts"].get("homo:ok", 0) >= 300, out["counts"]
    assert out["flagship"] is True
    assert out["3a"] == [1, "q", "output-int64-overflow"]
    assert out["reuse"] == [True, 0, 1, True, 1], out["reuse"]  # pre-decorated: 0 compiles; the twin: 1
    assert out["warn"] == [0, 1], out["warn"]
    assert out["probe"] == [True, True]
    if out["polars"] is not None:
        assert out["pl_frame"] == ["entry-unregistered", True], out["pl_frame"]
    if name == "fresh-venv":
        assert "pts-m4" in out["pythscribe"].replace("\\", "/") or str(REPO) in out["pythscribe"]


def test_control_a_broken_blocker_fails_the_leg_first(tmp_path):
    r = subprocess.run([sys.executable, "-c", "import pyarrow"], capture_output=True)
    gate(r.returncode == 0, "pyarrow is not installed here: the blocker control needs it present")
    r = _run([sys.executable], tmp_path, block=False)
    assert r.returncode == 3 and json.loads(r.stdout)["pyarrow_importable"] is True


def test_control_node_on_path_fails_the_leg_first(tmp_path):
    gate(shutil.which("node") is not None, "node is not on PATH here: the scrub control needs it present")
    r = _run([sys.executable], tmp_path, scrub=False)
    assert r.returncode == 3 and json.loads(r.stdout)["node"]
