"""Spine M3 EXIT item 5 + #511 (tag item 1, 3b): the engine end to end in a subprocess where `import pyarrow` FAILS
(a meta-path blocker, asserted RED first: V-A2-13) and `node` is NOT on PATH (asserted first: V-N1), on `py -3.14`
(pandas 3.0.5, no pyarrow installed at all) and on this interpreter (pyarrow installed, blocked). The leg runs the 3a
overflow SPOT and its in-range twin, the 3b float64-NaN / Float64-via-map / object-None SPOTs (+ the NaN->null mutant
diverging), the crossing counter, compile-on-first-call, and (where polars is installed) `map_batches(wasm(f))`.
Paired controls: a broken blocker (pyarrow importable) and a node still on PATH each FAIL the leg before it runs.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys

import pytest

from conftest import gate
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority
from m3_common import DATA_ENGINE, REPO, engine_child_env, release_pyths, scrubbed_env

LEG = r'''
import importlib.abc, json, os, shutil, sys
BLOCK = os.environ.get("M3_BLOCK_PYARROW", "1") == "1"
class _NoPyarrow(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "pyarrow" or name.startswith("pyarrow."):
            raise ImportError("pyarrow is blocked (V-A2-13)")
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
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])
import warnings; warnings.filterwarnings("ignore")
import numpy as np, pandas as pd
import m3_kernels as K
from pythscribe import wasm
from pythscribe.decorators import WasmOutputOverflow
from pythscribe.data import _engine_present, _engine_probe
out["pandas"] = pd.__version__
out["probe"] = [_engine_present(), _engine_probe()]
s = pd.Series([3, 3_037_000_500], index=["a", "b"])
try:
    s.map(K.sq, engine=wasm); out["3a"] = "no-raise"
except WasmOutputOverflow as e:
    out["3a"] = [e.row, e.index_label, e.reason]
out["3a_twin"] = pd.Series([3, 3_037_000_499]).map(K.sq, engine=wasm).tolist() == pd.Series([3, 3_037_000_499]).map(K.sq).tolist()
cells = []
for s in (pd.Series([1.5, np.nan]), pd.Series([1.5, None], dtype="Float64"), pd.Series([1.5, None], dtype=object)):
    e, o = s.map(K.kind, engine=wasm), s.map(K.kind)
    cells.append([e.tolist(), o.tolist(), str(e.dtype), str(o.dtype)])
out["3b"] = cells
_kept = os.environ.get("PYTHSCRIBE_TEST_FAULT")  # (r3 S1: a whole-suite mutation fault, restored after the control)
os.environ["PYTHSCRIBE_TEST_FAULT"] = "nan_to_null"
out["3b_mutant"] = pd.Series([1.5, np.nan]).map(K.kind, engine=wasm).tolist()
if _kept is None:
    del os.environ["PYTHSCRIBE_TEST_FAULT"]
else:
    os.environ["PYTHSCRIBE_TEST_FAULT"] = _kept
u = wasm(K.dbl)
c0 = u.batch_crossings
u(pd.Series(np.arange(1000.0)))
out["crossings"] = u.batch_crossings - c0
out["compiled"] = u.compiles
try:
    import polars as pl
    df = pl.DataFrame({"x": [1.5, float("nan"), None]})
    out["polars"] = [df.select(pl.col("x").map_batches(wasm(K.kind_ne))).to_series().to_list(),
                     df.select(pl.col("x").map_elements(K.kind_ne, return_dtype=pl.Int64)).to_series().to_list()]
except ImportError:
    out["polars"] = None
print(json.dumps(out))
'''


def _interpreters() -> list[list[str]]:
    out = [[sys.executable]]
    py = shutil.which("py")
    if py:
        r = subprocess.run([py, "-3.14", "-c", "import pandas, wasmtime"], capture_output=True, timeout=120)
        if r.returncode == 0:
            out.append([py, "-3.14"])
    return out


def _run(interp, tmp_path, *, block=True, scrub=True):
    p = release_pyths()
    gate(p is not None, "a release pyths is required")
    # review r1 S2: child_env = an authority root + PYTHONPATH=<this checkout> (the package under test)
    env = engine_child_env(new_jit_cache(), base=scrubbed_env(no_node=scrub), PYTHSCRIBE_PYTHS=str(p),
                           M3_BLOCK_PYARROW="1" if block else "0")  # r3 B4/S1: THE engine child env
    return subprocess.run([*interp, "-c", LEG, str(DATA_ENGINE), str(REPO)], capture_output=True, text=True, env=env,
                          timeout=900, cwd=str(tmp_path))


# ids name the ROLE, never the interpreter path: a node id must not depend on the machine or venv location
@pytest.mark.parametrize("interp", _interpreters(), ids=lambda i: "session-python" if i == [sys.executable]
                         else "py-3.14")
def test_engine_end_to_end_without_pyarrow_and_without_node(interp, tmp_path):
    r = _run(interp, tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["pyarrow_importable"] is False and out["node"] is None
    assert out["probe"] == [True, True]
    assert out["3a"] == [1, "b", "output-int64-overflow"] and out["3a_twin"] is True
    want = [[0, 1], [0, 1], [0, 2]]
    for (e, o, de, do), w in zip(out["3b"], want):
        assert e == o == w and de == do == "int64"
    assert out["3b_mutant"] == [0, 2]  # the NaN->null mutation diverges from the oracle's [0, 1]
    assert out["crossings"] == 1 and out["compiled"] >= 1
    if out["polars"] is not None:
        e, o = out["polars"]
        assert e == o == [0, 1, None]


def test_control_a_broken_blocker_fails_the_leg_first(tmp_path):
    r = subprocess.run([sys.executable, "-c", "import pyarrow"], capture_output=True)
    gate(r.returncode == 0, "pyarrow is not installed here: the blocker control needs it present")
    r = _run([sys.executable], tmp_path, block=False)
    assert r.returncode == 3 and json.loads(r.stdout)["pyarrow_importable"] is True


def test_control_node_on_path_fails_the_leg_first(tmp_path):
    gate(shutil.which("node") is not None, "node is not on PATH here: the scrub control needs it present")
    r = _run([sys.executable], tmp_path, scrub=False)
    assert r.returncode == 3 and json.loads(r.stdout)["node"]
