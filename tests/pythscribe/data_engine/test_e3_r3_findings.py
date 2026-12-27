"""E3 r3 (the Codex r2 findings on `engine=wasm` falls back to CPython BY DEFAULT, plan §9): each witness through the
SHIPPED path, `engine="python"` (or CPython) as the oracle, and the paired controls.

* B1  the replay runs pandas' OWN python-engine code -- the `DataFrame.apply` / `Series.map` code object the engine hook
      was called from, `engine=None` -- never the user-visible method again: a subclass whose `apply` / `map` adds 100
      adds it ONCE. The wrapper entries' vectorize oracle is the base `pandas.Series.map` / `DataFrame.apply` (the
      compiled path's semantics), never a subclass override. Control `fallback_replay_user_method` is RED.
* B2  the user's call is bound to the hook's DIRECT caller (pandas' `DataFrame.apply` / `Series.map` frame, checked by
      code identity, signature layout and argument identity): a transparently wrapped `DataFrame.apply` (no
      `__wrapped__`), a nested apply on the same frame and 8 threads applying to one frame all replay EXACTLY; when no
      such caller exists (the protocol called directly) the fallback is NOT exact and the compile refusal stands, loud
      ("fallback not provably exact"), never a defaulted parameter. `na_action` is recovered (an invalid one raises as
      on engine="python"). `pipe` / `agg` / `transform` / `Series.apply` have no engine slot. Control
      `fallback_inexact_guessed` is RED.
* B3  the replay calls the user's OWN callable: `df.apply(wasm(f), axis=1, engine=wasm)` equals
      `df.apply(wasm(f), axis=1, engine="python")` (pandas calls `u(row)`; the entry point, not the annotation, is the
      row). Control `fallback_replay_raw_fn` is RED.
* B4/B5  THE guard is cross-process (`PYTHSCRIBE_TEST_FALLBACK_LOG`, written by the authority): a generated test file
      run under the suite's real conftest FAILS when a fallback is admitted without opt-in -- in-process and in a
      child process -- and passes with `allow_fallback`; the guard's mutants (no `pytest.fail`; no cross-process log)
      make the control RED.
* S1  `engine_env` keeps an explicitly requested whole-suite mutation fault (`PYTHSCRIBE_TEST_FAULT_KEEP=1`), and so
      does every engine child process (`engine_child_env`).
"""
from __future__ import annotations

import inspect
import os
import subprocess
import sys
import threading
import warnings
from pathlib import Path

import pytest

from conftest import gate_import

pd = gate_import("pandas")
np = gate_import("numpy")

from _engine_fallback_guard import count_fallbacks  # noqa: E402
from m3_common import DATA_ENGINE, REPO, assert_same_series, engine_env, outcome  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.decorators import WasmEngineFallbackWarning, WasmEngineRefusal  # noqa: E402

SUITE = Path(__file__).resolve().parents[1]

KERNELS = '''
def sq(x: int) -> int:
    return x * x


def b3(x: int) -> int:
    return int(x.sum()) if hasattr(x, "sum") else x + 10


def colk(col, k):
    return col.sum() + k


def row_a(row) -> int:
    return row["a"] + 1
'''


def _mod(import_source, tag):
    return import_source(KERNELS, f"e3r3_{tag}")


def _quiet(call):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", WasmEngineFallbackWarning)
        warnings.simplefilter("ignore", RuntimeWarning)
        return call()


def _same(got, want):
    """Exactly engine="python"'s answer: the same type, dtypes, axes, values (exact Python values), attrs."""
    assert type(got) is type(want), (type(got), type(want))
    if isinstance(want, pd.DataFrame):
        pd.testing.assert_frame_equal(got, want, check_exact=True)
        assert list(got.dtypes) == list(want.dtypes) and got.to_dict("list") == want.to_dict("list")
    else:
        assert_same_series(got, want)
    assert got.attrs == want.attrs


def _same_outcome(e, o):
    assert e[0] == o[0], (e, o)
    if e[0] == "raise":
        assert type(e[1]) is type(o[1]) and str(e[1]) == str(o[1]), (e, o)
    else:
        _same(e[1], o[1])


class SubF(pd.DataFrame):
    """A DataFrame subclass whose `apply` adds 100 to pandas' result (Codex r2 B1)."""

    def apply(self, *a, **k):
        return super().apply(*a, **k) + 100


class SubS(pd.Series):
    """A Series subclass whose `map` adds 100 to pandas' result (Codex r2 B1)."""

    def map(self, *a, **k):
        return super().map(*a, **k) + 100


def _neg_ser(x):
    return 10 if isinstance(x, pd.Series) else x + 1


# ------------------------------------------------------------------------------------------------- B1
class SubSliced(pd.DataFrame):
    """Codex r3 B1 witness: `_constructor_sliced` adds 100 (a raw=True replay rebuilt it twice: [203, 207])."""

    @property
    def _constructor(self):
        return SubSliced

    @property
    def _constructor_sliced(self):
        return lambda *a, **k: pd.Series(*a, **k) + 100


class SubFinal(pd.Series):
    """Codex r3 S-1 witness: `__finalize__(method="map")` adds 100 (a replay finalized twice: [201, 204])."""

    @property
    def _constructor(self):
        return SubFinal

    def __finalize__(self, other, method=None, **kw):
        out = super().__finalize__(other, method=method, **kw)
        return out + 100 if method == "map" else out


def _plus100_apply(monkeypatch):
    """The base `pandas.DataFrame.apply` itself wrapped to add 100 (type(df) stays exactly DataFrame)."""
    real = pd.DataFrame.apply

    def apply(self, *a, **k):
        return real(self, *a, **k) + 100

    monkeypatch.setattr(pd.DataFrame, "apply", apply)


def test_b1_a_wrapped_base_apply_runs_once(engine_env, monkeypatch, allow_fallback):
    """Codex r2 B1 on the base type: `a=[1,2]`, `np.negative`, `apply` adding 100: engine="python" `[99, 98]`; a
    replay that re-entered the user-visible method gave `[199, 198]`."""
    _plus100_apply(monkeypatch)
    df = pd.DataFrame({"a": [1, 2]})
    want = df.apply(np.negative)
    got = _quiet(lambda: df.apply(np.negative, engine=wasm))
    _same(got, want)
    assert got["a"].tolist() == [99, 98]


@pytest.mark.parametrize("make,call", [
    (lambda: SubF({"a": [1, 2]}), lambda d, e: d.apply(np.negative, **e)),
    (lambda: SubF({"a": [1, 2]}), lambda d, e: d.apply(np.negative, axis=1, **e)),
    (lambda: SubF({"a": [1, 2]}), lambda d, e: d.apply([_neg_ser], by_row=False, **e)),
    (lambda: SubSliced({"a": [1, 2], "b": [3, 4]}), lambda d, e: d.apply(lambda x: x.sum(), raw=True, axis=0, **e)),
], ids=["subF_axis0", "subF_axis1", "subF_list", "sliced_raw"])
def test_b1_a_subclass_fallback_is_refused_not_exact(engine_env, make, call):
    """Codex r3 B1: on a pandas DataFrame SUBCLASS the replay cannot be proved exact (re-wrapping, re-reading,
    finalizing), so the compile refusal stands, loud, naming why -- never a value -- with no fallback warning."""
    d = make()
    with warnings.catch_warnings():
        warnings.simplefilter("error", WasmEngineFallbackWarning)
        with pytest.raises(WasmEngineRefusal, match=E.NOT_EXACT) as ei:
            call(d, {"engine": wasm})
    assert "subclass of pandas." in str(ei.value)
    call(d, {})  # engine="python" itself still answers


@pytest.mark.parametrize("cls", [SubS, SubFinal], ids=["subS_map", "finalize_map"])
def test_b1_a_series_subclass_map_fallback_is_refused_not_exact(engine_env, import_source, monkeypatch, cls):
    """Codex r3 S-1 (`__finalize__(method="map")` adding 100: a replay finalized twice) and the r2 `SubS.map`
    witness: a compile refusal (no compiler, `PYTHSCRIBE_NO_JIT=1`) on a Series SUBCLASS is not provably exact."""
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    m = _mod(import_source, f"b1s_{cls.__name__}")
    s = cls([1, 2])
    with warnings.catch_warnings():
        warnings.simplefilter("error", WasmEngineFallbackWarning)
        with pytest.raises(WasmEngineRefusal, match=E.NOT_EXACT) as ei:
            s.map(m.sq, engine=wasm)
    assert "subclass of pandas.Series" in str(ei.value)
    assert s.map(m.sq).tolist() == [101, 104]  # engine="python" itself: the subclass adds 100 once


def test_b1_the_wrapper_oracle_is_the_base_vectorize_map(engine_env, import_source, monkeypatch, allow_fallback):
    """`wasm(f)(s)` is the vectorize model (the compiled path's semantics, D-14): the base `pandas.Series.map`, never
    a subclass override of `map` (the user did not call it)."""
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    m = _mod(import_source, "b1wrap")
    got = _quiet(lambda: wasm(m.sq)(SubS([1, 2])))
    assert got.tolist() == [1, 4], got.tolist()


def test_b1_control_replaying_the_user_method_is_red(engine_env, monkeypatch, allow_fallback):
    _plus100_apply(monkeypatch)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "fallback_replay_user_method")
    df = pd.DataFrame({"a": [1, 2]})
    got = _quiet(lambda: df.apply(np.negative, engine=wasm))
    assert got["a"].tolist() == [199, 198]  # RED: the wrapped method ran twice


def _ea_frame():
    """Codex r4 B1 witness: an IntegerArray subclass whose `to_numpy` has a side effect (a read counter)."""
    import itertools

    ticks = itertools.count(1)
    ea = type("EA", (pd.arrays.IntegerArray,), {
        "to_numpy": lambda self, *a, **k: pd.arrays.IntegerArray.to_numpy(self, *a, **k) + 100 * next(ticks)})
    return pd.DataFrame({"a": ea(np.array([1, 2]), np.array([False, False]))})


_OUT_OF_CONTRACT = ("OUT OF CONTRACT (owner, 2026-11-03): the default fallback is exact for unpatched pandas and "
                    "side-effect-free data conversion; it REPLAYS the user's pandas call, so a side-effecting "
                    "conversion or a patched pandas base method runs twice (docs/known-limitations.md). Pinned RED "
                    "until v0.2.11's no-replay fallback")


@pytest.mark.xfail(strict=True, reason=_OUT_OF_CONTRACT)
def test_pinned_a_side_effecting_extension_array_conversion_is_read_once(engine_env, allow_fallback):
    """Codex r4 B1: engine="python" `[203]` (one conversion); the replay converts twice: `[403]`."""
    want = _ea_frame().apply(lambda x: x.sum(), raw=True)
    got = _quiet(lambda: _ea_frame().apply(lambda x: x.sum(), raw=True, engine=wasm))
    assert got.tolist() == want.tolist()


@pytest.mark.xfail(strict=True, reason=_OUT_OF_CONTRACT)
def test_pinned_a_patched_base_constructor_reconstructs_once(engine_env, monkeypatch, allow_fallback):
    """Codex r4 B2: `pd.DataFrame._constructor_sliced` patched on the BASE class (+100): engine="python"
    `[103, 107]`; the replay and pandas' outer reconstruction both apply it: `[203, 207]`."""
    monkeypatch.setattr(pd.DataFrame, "_constructor_sliced",
                        staticmethod(lambda *a, **k: pd.Series(*a, **k) + 100))
    df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    want = df.apply(lambda x: x.sum(), raw=True)
    got = _quiet(lambda: df.apply(lambda x: x.sum(), raw=True, engine=wasm))
    assert got.tolist() == want.tolist()


def test_b1_control_the_exact_type_check_is_load_bearing(engine_env, monkeypatch, allow_fallback):
    """Paired control of the subclass refusal: with the exact-type check removed (`type(obj) is base` -> always
    True), the r3 witness replays to CPython's WRONG twin [203, 207] (engine="python" gives [103, 107])."""
    monkeypatch.setattr(E, "_exact_pandas_type", lambda obj, base: True)
    d = SubSliced({"a": [1, 2], "b": [3, 4]})
    want = d.apply(lambda x: x.sum(), raw=True, axis=0)
    got = _quiet(lambda: d.apply(lambda x: x.sum(), raw=True, axis=0, engine=wasm))
    assert want.tolist() == [103, 107] and got.tolist() == [203, 207]  # RED as required


# ------------------------------------------------------------------------------------------------- B2
def test_b2_a_transparently_wrapped_apply_replays_exactly(engine_env, monkeypatch, allow_fallback):
    """Codex r2 B2 witness: `DataFrame.apply` wrapped without `__wrapped__`, `df.apply([f], by_row=False)`."""
    real = pd.DataFrame.apply

    def wrapped(self, *a, **k):
        return real(self, *a, **k)

    monkeypatch.setattr(pd.DataFrame, "apply", wrapped)
    df = pd.DataFrame({"a": [1, 3], "b": [2, 4]})
    for by_row in (False, "compat"):
        want = df.apply([_neg_ser], by_row=by_row)
        got = _quiet(lambda: df.apply([_neg_ser], by_row=by_row, engine=wasm))
        _same(got, want)
    assert df.apply([_neg_ser], by_row=False).values.tolist() == [[10, 10]]


def test_b2_a_nested_apply_on_the_same_frame_replays_each_call_exactly(engine_env, allow_fallback):
    df = pd.DataFrame({"a": [1, 3], "b": [2, 4]})

    def outer(col):
        inner = df.apply([_neg_ser], by_row="compat", engine=wasm)  # the same frame, other parameters
        return 10 if isinstance(col, pd.Series) else col + int(inner.to_numpy().sum())

    want = _quiet(lambda: df.apply([outer], by_row=False))  # (its inner call is an engine=wasm fallback too)
    got = _quiet(lambda: df.apply([outer], by_row=False, engine=wasm))
    _same(got, want)


def test_b2_eight_threads_on_one_frame_each_replay_their_own_call(engine_env, import_source, allow_fallback):
    m = _mod(import_source, "b2thr")
    df = pd.DataFrame({"a": [1, 3], "b": [2, 4]})
    calls = [(lambda i=i: df.apply([_neg_ser], by_row=(False if i % 2 else "compat"), engine=wasm),
              lambda i=i: df.apply([_neg_ser], by_row=(False if i % 2 else "compat"))) if i < 4 else
             (lambda i=i: df.apply(m.colk, axis=0, args=(i,), engine=wasm), lambda i=i: df.apply(m.colk, axis=0, args=(i,)))
             for i in range(8)]
    out: dict = {}
    gate = threading.Barrier(8)

    def run(i):
        gate.wait()
        for _ in range(5):
            out.setdefault(i, []).append(outcome(calls[i][0]))

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ts = [threading.Thread(target=run, args=(i,)) for i in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
    for i in range(8):
        want = outcome(calls[i][1])
        for e in out[i]:
            _same_outcome(e, want)


@pytest.mark.parametrize("kind", ["apply-axis0", "apply-raw", "apply-rows", "map"])
def test_b2_no_pandas_caller_means_no_exact_fallback(engine_env, import_source, monkeypatch, kind):
    """The protocol called directly (no pandas `DataFrame.apply` / `Series.map` frame is its caller): the user's
    `raw` / `by_row` / `na_action` cannot be known, so the compile refusal stands, loud -- never a defaulted
    parameter -- with no warning and no fallback counted."""
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    m = _mod(import_source, f"b2direct_{kind}")
    df = pd.DataFrame({"a": [1, 2]})
    P = wasm.__pandas_udf__
    call = {"apply-axis0": lambda: P.apply(data=df, func=np.negative, args=(), kwargs={}, decorator=wasm, axis=0),
            "apply-raw": lambda: P.apply(data=df.values, func=np.negative, args=(), kwargs={}, decorator=wasm, axis=1),
            "apply-rows": lambda: P.apply(data=df, func=m.row_a, args=(), kwargs={}, decorator=wasm, axis=1),
            "map": lambda: P.map(data=df["a"], func=m.sq, args=(), kwargs={}, decorator=wasm, skip_na=False)}[kind]
    with count_fallbacks() as c, warnings.catch_warnings():
        warnings.simplefilter("error", WasmEngineFallbackWarning)
        with pytest.raises(WasmEngineRefusal) as ei:
            call()
    assert "fallback not provably exact" in str(ei.value), str(ei.value)
    assert not c.events


def test_b2_control_a_guessed_parameter_is_red(engine_env, monkeypatch, allow_fallback):
    """RED as required: `fallback_inexact_guessed` restores the r2 guess (pandas' defaults when no caller is found):
    the direct protocol call returns a value instead of the loud refusal."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "fallback_inexact_guessed")
    df = pd.DataFrame({"a": [1, 2]})
    got = _quiet(lambda: wasm.__pandas_udf__.apply(data=df, func=np.negative, args=(), kwargs={}, decorator=wasm,
                                                   axis=0))
    assert got["a"].tolist() == [-1, -2]


def test_b2_an_invalid_na_action_raises_as_on_engine_python(engine_env, import_source, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    m = _mod(import_source, "b2na")
    s = pd.Series([1, 2])
    _same_outcome(outcome(lambda: _quiet(lambda: s.map(m.sq, na_action="bogus", engine=wasm))),
                  outcome(lambda: s.map(m.sq, na_action="bogus")))


def test_b2_pipe_agg_transform_and_series_apply_have_no_engine_slot(engine_env, import_source):
    """They cannot reach `__pandas_udf__` (pandas 3.0 is pinned): `pipe` hands the wrapper the frame (its own
    entry), the others take no `engine=`."""
    for f in (pd.DataFrame.pipe, pd.DataFrame.agg, pd.DataFrame.transform, pd.Series.apply, pd.Series.agg,
              pd.Series.transform, pd.Series.pipe):
        assert "engine" not in inspect.signature(f).parameters, f
    m = _mod(import_source, "b2pipe")
    df = pd.DataFrame({"a": [1, 2]})
    assert_same_series(df.pipe(wasm(m.row_a, fallback="raise")), wasm(m.row_a, fallback="raise")(df))


# ------------------------------------------------------------------------------------------------- B3
def test_b3_an_existing_wasmudf_replays_as_pandas_calls_it(engine_env, import_source, monkeypatch, allow_fallback):
    """Codex r2 B3 witness: `u = wasm(f)`, `f(x: int)` sums a row / adds 10 to a scalar, PYTHSCRIBE_NO_JIT:
    engine="python" calls `u(row)` (the wrapper maps the row element-wise: `[[11, 12], [13, 14]]`); the fallback
    called the raw `f(row)` (`[3, 7]`)."""
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    m = _mod(import_source, "b3")
    u = wasm(m.b3)
    df = pd.DataFrame({"a": [1, 3], "b": [2, 4]})
    want = _quiet(lambda: df.apply(u, axis=1, engine="python"))
    got = _quiet(lambda: df.apply(u, axis=1, engine=wasm))
    _same(got, want)
    assert got.values.tolist() == [[11, 12], [13, 14]]
    s = pd.Series([1, 2])
    _same(_quiet(lambda: s.map(u, engine=wasm)), _quiet(lambda: s.map(u)))


def test_b3_control_replaying_the_raw_function_is_red(engine_env, import_source, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "fallback_replay_raw_fn")
    m = _mod(import_source, "b3ctl")
    got = _quiet(lambda: pd.DataFrame({"a": [1, 3], "b": [2, 4]}).apply(wasm(m.b3), axis=1, engine=wasm))
    assert got.tolist() == [3, 7]  # RED: the raw `f(row)`, not pandas' `u(row)`


# ------------------------------------------------------------------------------------------------- B4 / B5
GEN_KERNEL = "def sq(x: int) -> int:\n    return x * x\n"

GEN_TESTS = r'''
import os, subprocess, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
CHILD = (
    "import sys; sys.path.insert(0, sys.argv[1])\n"
    "import warnings; warnings.simplefilter('ignore')\n"
    "import pandas as pd, gk\n"
    "from pythscribe import wasm\n"
    "print(wasm(gk.sq)(pd.Series([1, 2])).tolist())\n")


def _fall_back():
    import warnings
    import pandas as pd
    sys.path.insert(0, str(HERE))
    import gk
    from pythscribe import wasm
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert wasm(gk.sq)(pd.Series([1, 2])).tolist() == [1, 4]


def test_in_process():
    _fall_back()


def test_child_process():
    r = subprocess.run([sys.executable, "-c", CHILD, str(HERE)], capture_output=True, text=True,
                       env=os.environ.copy(), timeout=600)
    assert r.returncode == 0 and r.stdout.strip().endswith("[1, 4]"), r.stdout + r.stderr


def test_opted_in(allow_fallback):
    _fall_back()


def test_kept_fault(engine_env):
    print("FAULT=" + str(os.environ.get("PYTHSCRIBE_TEST_FAULT")))
'''

GEN_CONFTEST = r'''
import sys, types
SUITE, DATA_ENGINE, REPO, MUTANT = {suite!r}, {data_engine!r}, {repo!r}, {mutant!r}
for p in (REPO, SUITE, DATA_ENGINE):
    sys.path.insert(0, p)
MUTANTS = {{"no_fail": ("conftest.py", "pytest.fail(why, pytrace=False)", "pass"),
           "no_child_log": ("_engine_fallback_guard.py", "os.environ[LOG_ENV] = str(path)", "pass")}}


def _load(name, fname):
    path = SUITE + "/" + fname
    src = open(path, encoding="utf-8").read()
    if MUTANT and MUTANTS[MUTANT][0] == fname:
        old, new = MUTANTS[MUTANT][1:]
        assert src.count(old) == 1, ("the mutant's site is gone", MUTANT, old)
        src = src.replace(old, new)
    mod = types.ModuleType(name)
    mod.__file__ = path
    sys.modules[name] = mod
    exec(compile(src, path, "exec"), mod.__dict__)
    return mod


_load("_engine_fallback_guard", "_engine_fallback_guard.py")
_suite = _load("_suite_conftest", "conftest.py")
_no_silent_engine_fallback = _suite._no_silent_engine_fallback
allow_fallback = _suite.allow_fallback
_no_jit_by_default = _suite._no_jit_by_default
_jit_cache_authority, pytest_configure = _suite._jit_cache_authority, _suite.pytest_configure
gate, gate_import = _suite.gate, _suite.gate_import  # (`from conftest import gate` in the suite helpers)
from m3_common import engine_env  # noqa: E402,F401
'''


def _run_generated(tmp_path, test_id, *, mutant=None, env_extra=None):
    """Run ONE generated test under the suite's REAL guard (the conftest + `_engine_fallback_guard.py` source,
    optionally with one guard mutant applied) in a fresh pytest process. Returns (rc, output)."""
    import tempfile

    root = Path(tempfile.mkdtemp(prefix=f"gen_{mutant or 'real'}_", dir=tmp_path))
    (root / "data_engine").mkdir(parents=True)
    (root / "data_engine" / "gk.py").write_text(GEN_KERNEL, encoding="utf-8")
    (root / "data_engine" / "test_gen.py").write_text(GEN_TESTS, encoding="utf-8")
    (root / "conftest.py").write_text(GEN_CONFTEST.format(suite=str(SUITE), data_engine=str(DATA_ENGINE),
                                                          repo=str(REPO), mutant=mutant), encoding="utf-8")
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    env = os.environ.copy()
    for k in ("PYTHSCRIBE_TEST_FALLBACK_LOG", "PYTHSCRIBE_TEST_FAULT", "PYTHSCRIBE_TEST_FAULT_KEEP"):
        env.pop(k, None)  # (the generated session's own guard sets the log; nothing of THIS test leaks in)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO), env.get("PYTHONPATH", "")])
    env.update(env_extra or {})
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-s", "-p", "no:cacheprovider", "-c",
                        str(root / "pytest.ini"), "--rootdir", str(root),
                        str(root / "data_engine" / "test_gen.py") + "::" + test_id],
                       capture_output=True, text=True, env=env, cwd=str(root), timeout=900)
    return r.returncode, r.stdout + r.stderr


GUARD_MSG = "silently ran on the CPython oracle"


def _guard_red(rc, out):
    return rc != 0 and GUARD_MSG in out


def test_b5_the_guard_fails_a_test_that_falls_back_in_process(engine_env, tmp_path):
    rc, out = _run_generated(tmp_path, "test_in_process")
    assert _guard_red(rc, out), out[-3000:]
    rc, out = _run_generated(tmp_path, "test_opted_in")  # the opt-in passes (the guard is not over-firing)
    assert rc == 0, out[-3000:]


def test_b4_the_guard_fails_a_test_whose_child_process_falls_back(engine_env, tmp_path):
    rc, out = _run_generated(tmp_path, "test_child_process")
    assert _guard_red(rc, out) and "child process" in out, out[-3000:]


def test_b5_control_the_guard_without_pytest_fail_is_red(engine_env, tmp_path):
    """RED as required: the guard with its `pytest.fail` removed lets the in-process fallback test PASS."""
    rc, out = _run_generated(tmp_path, "test_in_process", mutant="no_fail")
    assert not _guard_red(rc, out) and rc == 0, out[-3000:]


def test_b4_control_the_guard_without_the_cross_process_log_is_red(engine_env, tmp_path):
    """RED as required: without the cross-process log the child process's fallback is invisible (the r2 hole)."""
    rc, out = _run_generated(tmp_path, "test_child_process", mutant="no_child_log")
    assert not _guard_red(rc, out) and rc == 0, out[-3000:]


# ------------------------------------------------------------------------------------------------- S1
def test_s1_engine_env_keeps_an_explicitly_requested_suite_mutation(engine_env, tmp_path):
    rc, out = _run_generated(tmp_path, "test_kept_fault", env_extra={"PYTHSCRIBE_TEST_FAULT": "compile_always_refuses",
                                                                     "PYTHSCRIBE_TEST_FAULT_KEEP": "1"})
    assert rc == 0 and "FAULT=compile_always_refuses" in out, out[-3000:]
    rc, out = _run_generated(tmp_path, "test_kept_fault", env_extra={"PYTHSCRIBE_TEST_FAULT": "compile_always_refuses"})
    assert rc == 0 and "FAULT=None" in out, out[-3000:]  # (without KEEP a stray fault is still cleared)


def test_s1_an_engine_child_keeps_the_suite_mutation(engine_env, monkeypatch):
    from m3_common import engine_child_env

    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "compile_always_refuses")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT_KEEP", "1")
    env = engine_child_env(PYTHSCRIBE_PYTHS="x")
    assert env.get("PYTHSCRIBE_TEST_FAULT") == "compile_always_refuses" and "PYTHSCRIBE_NO_JIT" not in env
    assert env.get("PYTHSCRIBE_TEST_FALLBACK_LOG") == os.environ.get("PYTHSCRIBE_TEST_FALLBACK_LOG")
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT_KEEP")
    assert "PYTHSCRIBE_TEST_FAULT" not in engine_child_env(PYTHSCRIBE_PYTHS="x")
