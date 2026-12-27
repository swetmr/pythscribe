"""A.4 A4-E EXIT (plan §A4-E, "on a clean pip install with no Node and no pyarrow"; spine V-A2-13 / V-N1): the §S
exit in a subprocess where `import pyarrow` FAILS (a meta-path blocker, asserted first) and `node` is NOT on PATH
(asserted first), on `py -3.14` (pandas 3.0.5, no pyarrow installed) and on this interpreter (pyarrow blocked; polars
where installed). Paired controls: a broken blocker and a node left on PATH each fail the leg before it runs.
The fresh-venv twin (`pip install` of the local tree into an empty venv) is `test_m4_fresh_venv.py`'s form, gated on
`PYTHSCRIBE_A4E_VENV` (the venv's interpreter).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest

from conftest import gate
from _jit_cache import new_jit_cache  # noqa: E402
from m3_common import DATA_ENGINE, REPO, engine_child_env, release_pyths, scrubbed_env

LEG = r'''
import importlib.abc, json, math, os, shutil, sys
BLOCK = os.environ.get("A4E_BLOCK_PYARROW", "1") == "1"
class _NoPyarrow(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "pyarrow" or name.startswith("pyarrow."):
            raise ModuleNotFoundError("pyarrow is blocked (A4-E exit)")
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
    print(json.dumps(out)); sys.exit(3)
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])
import warnings; warnings.filterwarnings("ignore")
import pandas as pd
import a4e_kernels as K
from pythscribe import wasm
from pythscribe.data import engine as E
CORPUS = ["(555) 123-4567", None, " 555.987.6543 ", "bad", "５５５１２３４５６７",
          "٥٥٥١٢٣٤٥٦٧", "\xa0(555)　123-4567\xa0", "555-123-456\xe97", ""]
def norm(xs):
    return [["nan"] if isinstance(x, float) and math.isnan(x) else [type(x).__name__, x] for x in xs]
out["pandas"] = pd.__version__
res = []
for dt, miss in (("str", math.nan), (object, None), ("string[python]", pd.NA)):
    s = pd.Series([miss if v is None else v for v in CORPUS], dtype=dt)
    df = pd.DataFrame({"phone": s})
    for f, g in ((K.clean_phone_s, K.clean_row_s), (K.mask_s, K.mask_row_s)):
        e, o = s.map(f, engine=wasm), s.map(f)
        ea, oa = df.apply(g, axis=1, engine=wasm), df.apply(g, axis=1)
        res.append([norm(e.tolist()) == norm(o.tolist()) and str(e.dtype) == str(o.dtype),
                    norm(ea.tolist()) == norm(oa.tolist()) and str(ea.dtype) == str(oa.dtype)])
out["pandas_equal"] = res
out["crossings"] = E.udf_for(K.clean_phone_s).batch_crossings
try:
    import polars as pl
    s = pl.Series("phone", CORPUS, dtype=pl.String)
    pres = []
    for f in (K.clean_phone_s, K.mask_s):
        w = s.map_elements(f, return_dtype=pl.String)
        b = s.to_frame().select(pl.col("phone").map_batches(wasm(f), return_dtype=pl.String)).to_series()
        pres.append(b.to_list() == w.to_list() and b.dtype == w.dtype)
    out["polars_equal"] = pres
except ImportError:
    out["polars_equal"] = None
print(json.dumps(out))
'''


def _interpreters() -> list[list[str]]:
    out = [[sys.executable]]
    py = shutil.which("py")
    if py:
        r = subprocess.run([py, "-3.14", "-c", "import pandas, wasmtime"], capture_output=True, timeout=120)
        if r.returncode == 0:
            out.append([py, "-3.14"])
    venv = os.environ.get("PYTHSCRIBE_A4E_VENV")
    if venv:
        out.append([venv])
    return out


def _run(interp, tmp_path, *, block=True, scrub=True):
    p = release_pyths()
    gate(p is not None, "a release pyths is required")
    env = engine_child_env(new_jit_cache(), base=scrubbed_env(no_node=scrub), PYTHSCRIBE_PYTHS=str(p),
                           A4E_BLOCK_PYARROW="1" if block else "0")  # r3 B4/S1: THE engine child env
    return subprocess.run([*interp, "-c", LEG, str(DATA_ENGINE), str(REPO)], capture_output=True, text=True, env=env,
                          timeout=900, cwd=str(tmp_path))


# ids name the ROLE, never the interpreter path: a node id must not depend on the machine or venv location
@pytest.mark.parametrize("interp", _interpreters(), ids=lambda i: "session-python" if i == [sys.executable]
                         else "py-3.14" if i[1:] == ["-3.14"] else "a4e-venv")
def test_a4e_exit_without_pyarrow_and_without_node(interp, tmp_path):
    r = _run(interp, tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["pyarrow_importable"] is False and out["node"] is None
    assert out["pandas_equal"] == [[True, True]] * 6, out
    assert out["crossings"] == 3  # one per Series.map batch (three dtypes)
    if out["polars_equal"] is not None:
        assert out["polars_equal"] == [True, True]


def test_control_a_broken_blocker_fails_the_leg_first(tmp_path):
    r = subprocess.run([sys.executable, "-c", "import pyarrow"], capture_output=True)
    gate(r.returncode == 0, "pyarrow is not installed here: the blocker control needs it present")
    r = _run([sys.executable], tmp_path, block=False)
    assert r.returncode == 3 and json.loads(r.stdout)["pyarrow_importable"] is True


def test_control_node_on_path_fails_the_leg_first(tmp_path):
    gate(shutil.which("node") is not None, "node is not on PATH here: the scrub control needs it present")
    r = _run([sys.executable], tmp_path, scrub=False)
    assert r.returncode == 3 and json.loads(r.stdout)["node"]
