"""Shared helpers of the spine M3 tests (plans/PLAN_spine_M3.md §4/§5)."""
from __future__ import annotations

import math
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)

_ENGINE_ROOT = None  # the session's engine cache root (lazily, from the authority)

REPO = Path(__file__).resolve().parents[3]
DATA_ENGINE = Path(__file__).resolve().parent
TEST_FAULTS_ENV = "PYTHSCRIBE_TEST_FAULTS_PYTHS"


def pandas_protocol() -> bool:
    """True iff the installed pandas has the execution-engine protocol (`Series.map(..., engine=)`, pandas 3.0)."""
    import inspect

    import pandas as pd

    return "engine" in inspect.signature(pd.Series.map).parameters


def engine_map(s, fn, engine=None, **kw):
    """`s.map(fn, engine=engine, **kw)` where pandas has the execution-engine protocol (pandas 3: exactly that call);
    on a pandas without it (the 2.2 floor) the wrapper entry `engine(fn)(s, **kw)` (D-14: its oracle is the same
    `s.map`; on pandas 3 the two forms give identical results over the denplan corpus). `engine` is `wasm` or a
    configured `wasm(...)`."""
    from pythscribe import wasm

    engine = wasm if engine is None else engine
    if pandas_protocol():
        return s.map(fn, engine=engine, **kw)
    return _wrapper_twin(fn, engine)(s, **kw)


def _wrapper_twin(fn, engine):
    """The wrapper entry of `fn` under `engine`: `engine(fn)`; for a function already decorated (a `WasmUdf`, which
    `@wasm` does not re-wrap) the UDF the protocol itself resolves (`engine.udf_for(fn, <engine's options>)`)."""
    from pythscribe.data import engine as E

    if not isinstance(fn, E.WasmUdf):
        return engine(fn)
    opts = E._options_of(engine)
    return E.udf_for(fn, fallback=opts.get("fallback"), skip_nulls=opts.get("skip_nulls", True), fuel=opts.get("fuel"))


def python_map(s, fn, **kw):
    """`s.map(fn, **kw)`, the oracle of an `engine_map` call with keyword constants, where pandas passes keywords
    through `Series.map` (pandas 3: exactly that call, which binds them with `functools.partial`); on a pandas without
    the pass-through (the 2.2 floor) `s.map` of the same `functools.partial`."""
    import functools

    if not kw or pandas_protocol():
        return s.map(fn, **kw)
    return s.map(functools.partial(fn, **kw))


def engine_apply_rows(df, fn, engine=None):
    """`df.apply(fn, axis=1, engine=engine)` where pandas has the protocol, else the wrapper entry `engine(fn)(df)`."""
    from pythscribe import wasm

    engine = wasm if engine is None else engine
    if pandas_protocol():
        return df.apply(fn, axis=1, engine=engine)
    return _wrapper_twin(fn, engine)(df)


def release_pyths() -> Path | None:
    env = os.environ.get("PYTHSCRIBE_PYTHS")
    if env and Path(env).is_file():
        return Path(env)
    p = REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths")
    return p if p.is_file() else None


def faults_pyths() -> Path | None:
    env = os.environ.get(TEST_FAULTS_ENV)
    if env and Path(env).is_file():
        return Path(env)
    p = REPO / "target" / "test-faults" / "release" / ("pyths.exe" if os.name == "nt" else "pyths")
    return p if p.is_file() else None


@pytest.fixture
def engine_env(monkeypatch, tmp_path_factory):
    """The engine compiles on first use: the compile-on-first-call opt-out the suite sets by default is lifted,
    the release compiler is pinned, and the engine module cache is a per-session directory."""
    from conftest import gate

    from _engine_fallback_guard import kept_fault

    p = release_pyths()
    gate(p is not None, "a release `pyths` (target/release) is required for the engine tests")
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
    if kept_fault() is None:  # r3 S1: a whole-suite mutation run (PYTHSCRIBE_TEST_FAULT_KEEP=1) keeps its fault
        monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    monkeypatch.delenv("PYTHSCRIBE_TEST_COMPILER_FAULT", raising=False)
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(p))
    global _ENGINE_ROOT
    if _ENGINE_ROOT is None:  # one engine cache per session (the authority's short root)
        _ENGINE_ROOT = new_jit_cache("m3")
    root = _ENGINE_ROOT
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(root))
    _forget_udfs()
    yield p
    _forget_udfs()


@pytest.fixture
def compiler_fault(monkeypatch, engine_env):
    """Run the engine compile on the `test-faults` pyths with one compiler mutant."""
    from conftest import gate

    tf = faults_pyths()
    gate(tf is not None, "a test-faults `pyths` (target/test-faults) is required for the compiler mutants")

    def use(name: str) -> None:
        monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(tf))
        monkeypatch.setenv("PYTHSCRIBE_TEST_COMPILER_FAULT", name)
        _forget_udfs()

    return use


def _forget_udfs() -> None:
    try:
        from pythscribe.data import engine as E

        with E._UDFS_LOCK:
            E._UDFS.clear()
    except Exception:  # pragma: no cover
        pass


def is_missing(v) -> bool:
    import pandas as pd

    return v is None or v is pd.NA or (isinstance(v, float) and math.isnan(v))


def assert_same_series(got, want) -> None:
    """Value AND per-element Python type AND dtype AND index / name (`assert_series_equal` does not tell None /
    nan / pd.NA apart)."""
    import pandas as pd

    assert isinstance(got, pd.Series), type(got)
    assert got.dtype == want.dtype, (got.dtype, want.dtype, got.tolist(), want.tolist())
    assert list(got.index) == list(want.index) and got.name == want.name
    g, w = got.tolist(), want.tolist()
    assert len(g) == len(w)
    for i, (a, b) in enumerate(zip(g, w)):
        assert type(a) is type(b), (i, a, b, g, w)
        if is_missing(b):
            assert is_missing(a) and (a is b or (isinstance(a, float) and isinstance(b, float))), (i, a, b)
        else:
            assert a == b, (i, a, b)


def outcome(fn):
    """('ok', result) or ('raise', exception)."""
    try:
        return ("ok", fn())
    except Exception as e:  # noqa: BLE001
        return ("raise", e)


def scrubbed_env(*, no_node: bool = True) -> dict:
    """An environment whose PATH holds no `node` (V-N1)."""
    env = os.environ.copy()
    if no_node:
        keep = []
        for d in env.get("PATH", "").split(os.pathsep):
            if d and shutil.which("node", path=d) is None:
                keep.append(d)
        env["PATH"] = os.pathsep.join(keep)
    return env


ENGINE_LOCAL_ENV = ("PYTHSCRIBE_NO_JIT", "PYTHSCRIBE_TEST_FAULT", "PYTHSCRIBE_TEST_COMPILER_FAULT")


def engine_child_env(root=None, *, base: dict | None = None, **extra: str) -> dict:
    """THE environment of a child process that runs the ENGINE (r3 B4 / S1): `child_env` (an authority cache root,
    PYTHONPATH = this checkout), the engine-local settings of the parent test cleared (`ENGINE_LOCAL_ENV`: the
    suite's NO_JIT default, a test's own fault) EXCEPT a kept whole-suite mutation fault, the guard's cross-process
    fallback log carried, then `extra` (a child-specific fault wins)."""
    from _engine_fallback_guard import LOG_ENV, kept_fault
    from _jit_cache import child_env

    env = child_env(root, base=base)
    keep = kept_fault()
    for k in ENGINE_LOCAL_ENV:
        env.pop(k, None)
    if keep is not None:
        env["PYTHSCRIBE_TEST_FAULT"] = keep
        env["PYTHSCRIBE_TEST_FAULT_KEEP"] = "1"
    if os.environ.get(LOG_ENV):
        env[LOG_ENV] = os.environ[LOG_ENV]
    env.update(extra)
    return env


def run_py(interp: list[str], code: str, env: dict, timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run([*interp, "-c", code], capture_output=True, text=True, env=env, timeout=timeout, cwd=str(REPO))
