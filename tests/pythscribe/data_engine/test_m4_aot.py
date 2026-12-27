"""Spine M4 V-A1-4 (plans/PLAN_spine_M4.md D-M4-6): pre-decorated reuse -- `@wasm(signature={"row": {col: dtype}})`
is the K2 AOT form. `python -m pythscribe.build` builds the ENGINE artifact (`__pythscribe__/<fn>.engine/`), and in a
FRESH process with an EMPTY engine cache `df.apply(k, axis=1, engine=wasm)` equals the oracle with ZERO compiles and
one crossing. The undecorated twin shows 1 compile then 0 (the counter counts); the `engine_artifact_ignored`
mutant shows 1 (RED); another schema compiles on first use; a tampered artifact is never run (compile on first use,
never a scalar-path fallback, I-17); a malformed signature is refused at import and at build.
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap

import pytest

from conftest import gate_import
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (+ the child env)

pd = gate_import("pandas")

from m3_common import REPO, engine_child_env, engine_env  # noqa: E402,F401

MODULE = textwrap.dedent('''
    from pythscribe import wasm


    @wasm(signature={"row": {"a": "int64", "b": "int64"}})
    def addab(row) -> int:
        return row["a"] + row.b


    def addab_twin(row) -> int:
        return row["a"] + row.b
''')

PROBE = textwrap.dedent('''
    import json, sys
    sys.path.insert(0, ".")
    import pandas as pd
    from pythscribe import wasm
    from pythscribe.data import engine as E
    import aotmod
    out = {}
    b = aotmod.addab.__pythscribe__
    out["artifact"] = None if b.engine_artifact is None else b.engine_artifact.dir.name
    df = pd.DataFrame({"a": [1, 2, 3], "b": [10, 20, 30]})
    r = df.apply(aotmod.addab, axis=1, engine=wasm)
    u = E.udf_for(aotmod.addab)
    out["value"] = r.tolist() == df.apply(aotmod.addab, axis=1).tolist() and str(r.dtype) == "int64"
    out["compiles"], out["crossings"] = u.compiles, u.batch_crossings
    t = E.udf_for(aotmod.addab_twin)
    df.apply(aotmod.addab_twin, axis=1, engine=wasm)
    out["twin_first"] = t.compiles
    df.apply(aotmod.addab_twin, axis=1, engine=wasm)
    out["twin_second"] = t.compiles
    f = pd.DataFrame({"a": [True, False], "b": [1, 2], "s": ["x", "y"]})  # another schema (a bool lane): compile
    out["other_schema"] = f.apply(aotmod.addab, axis=1, engine=wasm).tolist() == f.apply(aotmod.addab, axis=1).tolist()
    out["compiles_after_other"] = u.compiles
    print("RESULT " + json.dumps(out))
''')


def _env(cache, fault=None):
    # r3 B4/S1: THE engine child env (an authority root, PYTHONPATH=<this checkout>, the guard's log)
    return engine_child_env(cache, **({"PYTHSCRIBE_TEST_FAULT": fault} if fault else {}))


def _run(cwd, code, env):
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(cwd), env=env,
                          timeout=900)
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")), None)
    assert line, (proc.stdout, proc.stderr)
    return json.loads(line[7:])


@pytest.fixture
def built(engine_env, tmp_path):
    (tmp_path / "aotmod.py").write_text(MODULE, encoding="utf-8")
    proc = subprocess.run([sys.executable, "-m", "pythscribe.build", "aotmod.py"], capture_output=True, text=True,
                          cwd=str(tmp_path), env=_env(new_jit_cache("build")), timeout=900)
    assert proc.returncode == 0, proc.stderr
    adir = tmp_path / "__pythscribe__" / "addab.engine"
    assert (adir / "addab.engine.wasm").is_file() and (adir / "manifest.json").is_file()
    assert json.loads((adir / "manifest.json").read_text(encoding="utf-8"))["target"] == "engine"
    assert not (tmp_path / "__pythscribe__" / "addab").exists()  # a row kernel gets ONLY its engine module (R-A1-7)
    return tmp_path


def test_v_a1_4_a_built_engine_artifact_is_reused_with_zero_compiles(built):
    out = _run(built, PROBE, _env(new_jit_cache("fresh")))
    assert out["artifact"] == "addab.engine"
    assert out["value"] is True
    assert out["compiles"] == 0 and out["crossings"] == 1, out
    assert (out["twin_first"], out["twin_second"]) == (1, 1), out  # the counter counts: 1 compile, then 0 more
    assert out["other_schema"] is True and out["compiles_after_other"] == 1, out


def test_v_a1_4_artifact_ignored_control_is_red(built):
    out = _run(built, PROBE, _env(new_jit_cache("fresh2"), fault="engine_artifact_ignored"))
    assert out["value"] is True and out["compiles"] == 1  # the mutant recompiles: RED against the design's 0


def test_a_tampered_engine_artifact_is_never_run(built):
    wasm_path = built / "__pythscribe__" / "addab.engine" / "addab.engine.wasm"
    data = bytearray(wasm_path.read_bytes())
    data[-1] ^= 0xFF
    wasm_path.write_bytes(bytes(data))
    out = _run(built, PROBE, _env(new_jit_cache("fresh3")))
    assert out["artifact"] is None  # the sha256 mismatch: unusable (logged), never adopted
    assert out["value"] is True and out["compiles"] == 1  # compiled on first use, the engine path (never a fallback)


def test_a_malformed_signature_is_refused_at_import_and_at_build(engine_env, tmp_path):
    cache = new_jit_cache()
    bad = MODULE.replace('"b": "int64"', '"b": "str"')
    (tmp_path / "badmod.py").write_text(bad, encoding="utf-8")
    proc = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, '.'); import badmod"],
                          capture_output=True, text=True, cwd=str(tmp_path), env=_env(cache), timeout=300)
    assert proc.returncode != 0 and "StaticDecorationError" in proc.stderr and "'str'" in proc.stderr
    proc = subprocess.run([sys.executable, "-m", "pythscribe.build", "badmod.py"], capture_output=True, text=True,
                          cwd=str(tmp_path), env=_env(cache), timeout=300)
    assert proc.returncode != 0
    wrong = MODULE.replace('"b": "int64"', '"c": "int64"')  # the signature's columns are not the projection's
    (tmp_path / "wrongmod.py").write_text(wrong, encoding="utf-8")
    proc = subprocess.run([sys.executable, "-m", "pythscribe.build", "wrongmod.py"], capture_output=True, text=True,
                          cwd=str(tmp_path), env=_env(cache), timeout=300)
    assert proc.returncode != 0 and "the same set" in proc.stderr
