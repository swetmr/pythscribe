"""Spine M3 (user decision 2026-10-19): the `wasm(f)` kernel object is shippable to another process. A `WasmUdf`
pickles as (kernel source, options, the compiled engine modules + the compiler identity); a FRESH process with the
runtime compiler DISABLED (`PYTHSCRIBE_NO_JIT=1`: it cannot compile) unpickles it and runs it on the shipped bytes,
equal to the oracle, with 0 compiles. Paired control: a pickle that drops the artifacts (`pickle_drop_artifacts`)
cannot run there (`compiler-unavailable`) -- the bytes are what travel. (Pickle is a trusted-source format: the
blobs here are this test's own objects.)
"""
from __future__ import annotations

import base64
import json
import os
import pickle
import subprocess
import sys

import pytest

from conftest import gate_import
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (+ the child env)

pd = gate_import("pandas")

import m3_kernels as K  # noqa: E402
from m3_common import DATA_ENGINE, REPO, engine_child_env, engine_env  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402

CHILD = r'''
import base64, json, pickle, sys, warnings
warnings.filterwarnings("ignore")
sys.path.insert(0, sys.argv[1])
import pandas as pd
u = pickle.loads(base64.b64decode(sys.stdin.read()))
out = {"type": type(u).__name__}
try:
    s = pd.Series([1.5, -2.0, 4.0])
    out["got"] = u(s).tolist()
    out["want"] = s.map(u.python_fn).tolist()
    out["compiles"] = u.compiles
    out["crossings"], out["fallbacks"] = u.batch_crossings, u.fallbacks  # E3 r2 B3: it ran COMPILED
except Exception as e:
    out["error"] = [type(e).__name__, getattr(e, "reason", None), str(e)[:200]]
print(json.dumps(out))
'''


def _child(blob: bytes, tmp_path) -> dict:
    env = engine_child_env(new_jit_cache("child"), PYTHSCRIBE_NO_JIT="1")  # the child imports THIS checkout
    r = subprocess.run([sys.executable, "-c", CHILD, str(DATA_ENGINE)], input=base64.b64encode(blob).decode(),
                       capture_output=True, text=True, env=env, timeout=600, cwd=str(tmp_path))
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_a_wasmudf_round_trips_into_a_process_that_cannot_compile(engine_env, tmp_path):
    u = wasm(K.dbl)
    u(pd.Series([1.0]))  # compile the float lane here
    out = _child(pickle.dumps(u), tmp_path)
    assert out["type"] == "WasmUdf" and "error" not in out, out
    assert out["got"] == out["want"] == [3.0, -4.0, 8.0]
    assert out["compiles"] == 0  # the shipped engine module ran; nothing was recompiled
    # E3 r2 B3: and it RAN there (one crossing, no fallback) -- under the default a missing module would silently
    # compute CPython's equal values instead (the control below)
    assert out["crossings"] >= 1 and out["fallbacks"] == 0, out


@pytest.mark.parametrize("fallback", [None, "raise"])
def test_control_a_pickle_without_its_artifacts_cannot_run_there(engine_env, tmp_path, monkeypatch, fallback,
                                                                 allow_fallback):
    # (E3 r3 B4: the child's default-mode fallback IS this control's subject; the cross-process guard now sees it)
    u = wasm(K.dbl, fallback=fallback)
    u(pd.Series([1.0]))
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "pickle_drop_artifacts")
    blob = pickle.dumps(u)
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT")
    out = _child(blob, tmp_path)
    if fallback == "raise":
        assert out["error"][:2] == ["WasmEngineRefusal", "compiler-unavailable"], out
    else:  # the default: the CPython oracle ran (equal values) -- the round-trip test's crossing check is RED on it
        assert out["got"] == out["want"] and out["crossings"] == 0 and out["fallbacks"] == 1, out


# ------------------------------------------------------------------ review r1 S2: the pickle hardening contract
from pythscribe.data import engine as E  # noqa: E402

DBL_SRC = "def dbl(x: float) -> float:\n    return x * 2.0\n"
TRIPLE_SRC = "def dbl(x: float) -> float:\n    return x * 3.0\n"  # same name + lane, other body: the "foreign" module
MARK = "PYTHSCRIBE_PICKLE_PWN_MARK"


def _state(source, artifacts=None, name="dbl"):
    return {"name": name, "source": source, "fallback": None, "skip_nulls": True, "fuel": None,
            "artifacts": artifacts or {}}


class _Payload:
    """A pickle that calls `_rebuild_udf` with a crafted state (what a restricted unpickler allowing it sees)."""

    def __init__(self, state):
        self.state = state

    def __reduce__(self):
        return (E._rebuild_udf, (self.state,))


GADGETS = {
    "module-statement": "import os\nos.environ['" + MARK + "'] = '1'\n" + DBL_SRC,
    "default-expression": "def dbl(x: float = __import__('os').environ.setdefault('" + MARK + "', '1')) -> float:\n"
                          "    return x * 2.0\n",
    "annotation-call": "def dbl(x: float) -> __import__('os').environ.setdefault('" + MARK + "', '1'):\n"
                       "    return x * 2.0\n",
    "foreign-decorator": "@__import__('os').environ.setdefault\ndef dbl(x: float) -> float:\n    return x * 2.0\n",
    "second-def": DBL_SRC + "def other():\n    pass\n",
    "class-body": "class dbl:\n    __import__('os').environ['" + MARK + "'] = '1'\n",
}


@pytest.mark.parametrize("which", sorted(GADGETS))
def test_s2a_a_pickled_text_other_than_one_def_is_refused_and_never_runs(engine_env, monkeypatch, which):
    monkeypatch.delenv(MARK, raising=False)
    from pythscribe.decorators import WasmInternalError

    with pytest.raises(WasmInternalError, match="refused"):
        pickle.loads(pickle.dumps(_Payload(_state(GADGETS[which]))))
    assert MARK not in os.environ, f"{which}: the payload ran code at unpickle"


def test_s2a_the_admitted_forms_still_round_trip(engine_env):
    for src in (DBL_SRC, "@wasm\n" + DBL_SRC, "@wasm(fuel=100000)\n" + DBL_SRC,
                "def dbl(x: float, k: float = -1.5) -> float | None:\n    return x * 2.0\n"):
        u = pickle.loads(pickle.dumps(_Payload(_state(src))))
        assert u.python_fn(2.0) == 4.0, src


def test_s2a_control_the_unrestricted_exec_runs_the_payload(engine_env, monkeypatch):
    """RED as required: with the source admission off (`pickle_source_unrestricted`), the module statement of the
    payload runs at unpickle."""
    monkeypatch.delenv(MARK, raising=False)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "pickle_source_unrestricted")
    pickle.loads(pickle.dumps(_Payload(_state(GADGETS["module-statement"]))))
    assert os.environ.get(MARK) == "1"


def _foreign_bytes():
    data, _ = E.compile_engine("dbl", TRIPLE_SRC, ["float"])
    return data


def test_s2b_bytes_of_another_source_are_refused_at_unpickle(engine_env):
    from pythscribe.decorators import WasmInternalError

    ident = E._safe_identity()
    art = {("float",): (ident, E.source_sha256(TRIPLE_SRC), _foreign_bytes())}
    with pytest.raises(WasmInternalError, match="not bound to the pickled source"):
        pickle.loads(pickle.dumps(_Payload(_state(DBL_SRC, art))))


def test_s2b_control_unbound_bytes_run_the_foreign_kernel(engine_env, monkeypatch):
    """RED as required: with the binding off (`pickle_bytes_unbound`), a process with no compiler runs the other
    kernel's bytes under this source -- x * 3, not the oracle's x * 2. (#634: the module's binding inventory is
    bound to the source it was compiled from too, so that second binding is switched off as well here --
    `inventory_source_unchecked` -- and the row below shows it refusing on its own.)"""
    from pythscribe import _binding_proof as bp

    art = {("float",): (E._safe_identity(), E.source_sha256(TRIPLE_SRC), _foreign_bytes())}
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "pickle_bytes_unbound")
    real = bp.module_inventory
    monkeypatch.setattr(bp, "module_inventory", lambda d, src, fault=None: real(d, src, "inventory_source_unchecked"))
    u = pickle.loads(pickle.dumps(_Payload(_state(DBL_SRC, art))))
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    assert u(pd.Series([1.5])).tolist() == [4.5]  # the foreign module ran; the oracle is [3.0]


def test_s2b_unbound_bytes_are_refused_by_their_inventory_too(engine_env, monkeypatch, allow_fallback):
    """#634: with only the pickle's sha binding off, the foreign module's binding inventory names another source
    than this UDF's, so its bindings cannot be listed: the oracle runs (x * 2), never the foreign kernel."""
    art = {("float",): (E._safe_identity(), E.source_sha256(TRIPLE_SRC), _foreign_bytes())}
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "pickle_bytes_unbound")
    u = pickle.loads(pickle.dumps(_Payload(_state(DBL_SRC, art))))
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    assert u(pd.Series([1.5])).tolist() == [3.0]


def test_s2c_identity_mismatch_with_a_compiler_recompiles(engine_env, monkeypatch, tmp_path):
    """The identity is machine-local (version + size + mtime of the binary): bytes recorded under another identity
    are ignored and the source is recompiled; under the SAME identity they are reused (0 compiles)."""
    u0 = wasm(K.dbl)
    u0(pd.Series([1.0]))
    (ident, sha, data), = u0._bytes.values()
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache("fresh")))  # a compile is observable as compiles == 1
    same = pickle.loads(pickle.dumps(u0))
    assert same(pd.Series([1.5])).tolist() == [3.0] and same.compiles == 0
    moved = pickle.loads(pickle.dumps(_Payload(_state(u0._source, {("float",): ("0.2.9-other-host", sha, data)}))))
    assert moved(pd.Series([1.5])).tolist() == [3.0] and moved.compiles == 1


def test_s2c_control_a_trusted_foreign_identity_skips_the_recompile(engine_env, monkeypatch, tmp_path):
    """RED as required: with the identity check off (`pickle_identity_trusted`), bytes recorded under another
    compiler identity are reused on a host that has a compiler (0 compiles where the contract recompiles)."""
    u0 = wasm(K.dbl)
    u0(pd.Series([1.0]))
    (ident, sha, data), = u0._bytes.values()
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache("fresh")))
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "pickle_identity_trusted")
    moved = pickle.loads(pickle.dumps(_Payload(_state(u0._source, {("float",): ("0.2.9-other-host", sha, data)}))))
    moved(pd.Series([1.5]))
    assert moved.compiles == 0
