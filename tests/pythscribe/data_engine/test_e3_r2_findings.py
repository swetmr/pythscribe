"""E3 r2 (the Codex r1 findings on `engine=wasm` falls back to CPython BY DEFAULT, plan §9): each finding's witness
through the SHIPPED path (the release `pyths`, wasmtime, pandas 3.0), with `engine="python"` / CPython as the oracle,
and the paired controls.

* B1  the fallback REPLAYS the user's own pandas call on engine="python" (pandas' ufunc / str / raw dispatch, its
      result constructor and `__finalize__`), never a re-implementation: `df.apply(np.negative, axis=1)` keeps
      `a = -(2**53 + 1)` int64 on every apply form; `s.map(f, engine=wasm, k=2)` carries `k`.
* S4  a raw=True result is RE-WRAPPED by pandas' engine branch without `attrs` / `flags`: a frame carrying them keeps
      the strict refusal (loud, naming why) instead of a result without them; the non-raw forms keep `attrs`.
* B2  a KNOWN kind goes through the authority (a scalar-annotated first parameter: `def sq(x: int)` under
      PYTHSCRIBE_NO_JIT, `def up(s: str): return s.upper()`); only an UNDETERMINED kind stays strict, its message
      naming why. Control `kind_annotation_ignored` is RED.
* B3  THE no-silent-fallback guard (`_engine_fallback_guard.py`, autouse in tests/pythscribe/conftest.py) turns the
      compile gates RED under `compile_always_refuses` (the M3 / M4 exit-PBT comparators alone stay green: CPython vs
      CPython).
* S1  under `simplefilter("error", WasmEngineFallbackWarning)` EVERY call raises the warning; nothing is recorded.
* S2  an existing `WasmUdf` handed to an engine: options validated, an explicit strict mode wins.
* S3  the scalar execution, the reader and the lane / constants admission ask the authority (DATA: always raise);
      under `fallback_on_data_refusal` each of them falls back -- the routing is real.
"""
from __future__ import annotations

import random
import warnings

import pytest

from conftest import gate_import

pd = gate_import("pandas")
np = gate_import("numpy")

import m4_frames as FR  # noqa: E402
import m3_kernels as K3  # noqa: E402
from _engine_fallback_guard import count_fallbacks  # noqa: E402
from m3_common import assert_same_series, engine_env, outcome  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.decorators import WasmEngineFallbackWarning, WasmEngineRefusal  # noqa: E402

warnings.filterwarnings("ignore", category=RuntimeWarning)

KERNELS = '''
def sq(x: int) -> int:
    return x * x


def up(s: str) -> str:
    return s.upper()


def up_u(s):
    return s.upper()


def up_kw(s: str, k: int) -> str:
    return s.upper() * k


def row_up(row) -> str:
    return row["s"].upper()


def ident(x):
    return x


def div(x: int, k: int) -> int:
    return x // k
'''
WORDS = ["abc", "Straße", "ǆ"]
UPPER = ["ABC", "STRASSE", "Ǆ"]


def _mod(import_source, tag="r2"):
    return import_source(KERNELS, f"e3r2_{tag}")


def _s():
    return pd.Series(WORDS, dtype=object, name="w")


def _quiet(call):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", WasmEngineFallbackWarning)
        return call()


def _assert_same_frame(got, want):
    assert isinstance(got, pd.DataFrame), type(got)
    pd.testing.assert_frame_equal(got, want, check_exact=True)
    assert list(got.dtypes) == list(want.dtypes) and got.attrs == want.attrs
    assert got.to_dict("list") == want.to_dict("list")  # (exact Python values: -(2**53 + 1) survives)


# ------------------------------------------------------------------------------------------------- B1
BIG = 2 ** 53 + 1


@pytest.mark.parametrize("kw", [{"axis": 1}, {"axis": 0}, {"axis": 1, "raw": True}, {"axis": 0, "raw": True},
                                {"axis": "columns"}, {"axis": "index"}],
                         ids=["axis1", "axis0", "raw1", "raw0", "columns", "index"])
def test_b1_an_engine_apply_fallback_is_the_users_call_on_engine_python(engine_env, allow_fallback, kw):
    """Codex r1 B1: a ufunc keeps pandas' per-block dispatch -- int64 `a = -(2**53 + 1)`, never a float row."""
    df = pd.DataFrame({"a": [BIG, 3], "b": [0.5, 1.5]})
    if not kw.get("raw"):
        df.attrs = {"units": "m"}
    got = _quiet(lambda: df.apply(np.negative, engine=wasm, **kw))
    want = df.apply(np.negative, **kw)
    _assert_same_frame(got, want)
    assert got["a"].tolist() == [-BIG, -3] and str(got["a"].dtype) == "int64"


def test_b1_a_raw_lambda_and_a_str_result_replay_pandas_raw_path(engine_env, allow_fallback):
    df = pd.DataFrame({"a": [BIG, 2], "b": [1, 4]})  # (all int64: `.values` is exact)
    for f in (lambda r: r.sum(), lambda r: str(r[0])):
        got = _quiet(lambda: df.apply(f, axis=1, raw=True, engine=wasm))
        assert_same_series(got, df.apply(f, axis=1, raw=True))


def test_b1_a_series_map_fallback_carries_the_users_kwargs(engine_env, import_source, allow_fallback):
    m = _mod(import_source)
    with pytest.warns(WasmEngineFallbackWarning, match="entry `Series.map`"):
        got = _s().map(m.up_kw, engine=wasm, k=2)
    assert_same_series(got, _s().map(m.up_kw, k=2))
    assert got.tolist() == [w * 2 for w in UPPER]


def test_b1_a_row_kernel_compile_refusal_on_the_engine_entry_keeps_attrs(engine_env, import_source, allow_fallback):
    m = _mod(import_source)
    df = pd.DataFrame({"s": WORDS})
    df.attrs = {"units": "m"}
    got = _quiet(lambda: df.apply(m.row_up, axis=1, engine=wasm))
    want = df.apply(m.row_up, axis=1)
    assert_same_series(got, want)
    assert got.attrs == want.attrs == {"units": "m"}
    assert E.udf_for(m.row_up).fallbacks == 1


# ------------------------------------------------------------------------------------------------- S4
@pytest.mark.parametrize("axis", [0, 1])
def test_s4_a_raw_frame_with_attrs_keeps_the_strict_refusal_naming_why(engine_env, axis):
    """pandas' engine branch re-wraps a raw result without `__finalize__`: engine="python"'s exact result (with
    `attrs`) cannot come back through the protocol, so the refusal stands -- loud, never a result without attrs."""
    df = pd.DataFrame({"a": [1, 2], "b": [3.0, 4.0]})
    df.attrs = {"units": "meters"}
    with count_fallbacks() as c, warnings.catch_warnings():
        warnings.simplefilter("error", WasmEngineFallbackWarning)
        with pytest.raises(WasmEngineRefusal) as ei:
            df.apply(lambda r: r.sum(), axis=axis, raw=True, engine=wasm)
    assert ei.value.reason == "apply-raw" and "attrs" in str(ei.value), str(ei.value)
    assert not c.events
    assert df.apply(lambda r: r.sum(), axis=axis, raw=True).attrs == {"units": "meters"}  # (what it would have to be)


def test_s4_the_same_raw_call_without_attrs_falls_back_exactly(engine_env, allow_fallback):
    df = pd.DataFrame({"a": [1, 2], "b": [3.0, 4.0]})
    got = _quiet(lambda: df.apply(lambda r: r.sum(), axis=1, raw=True, engine=wasm))
    assert_same_series(got, df.apply(lambda r: r.sum(), axis=1, raw=True))


# ------------------------------------------------------------------------------------------------- B2
def _fell_back_once(call, entry, reason):
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        got = call()
    fb = [str(x.message) for x in w if issubclass(x.category, WasmEngineFallbackWarning)]
    assert len(fb) == 1 and f"entry `{entry}`" in fb[0] and f"reason `{reason}`" in fb[0], fb
    return got


@pytest.mark.parametrize("form", ["wrapper", "pipe"])
def test_b2_a_scalar_annotated_kernel_falls_back_without_a_compiler(engine_env, import_source, monkeypatch,
                                                                    allow_fallback, form):
    """Codex r1 B2 witness: PYTHSCRIBE_NO_JIT, `def sq(x: int) -> int`, `wasm(sq)(s)` / `s.pipe(wasm(sq))`."""
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    m = _mod(import_source, f"nojit_{form}")
    s = pd.Series([1, 2])
    call = (lambda: wasm(m.sq)(s)) if form == "wrapper" else (lambda: s.pipe(wasm(m.sq)))
    got = _fell_back_once(call, "udf.series", "compiler-unavailable")
    assert_same_series(got, s.map(m.sq))
    assert E.udf_for(m.sq).kernel_kind() == "K1"
    with pytest.raises(WasmEngineRefusal) as ei:  # the strict mode still refuses
        wasm(m.sq, fallback="raise")(s)
    assert ei.value.reason == "compiler-unavailable"


def test_b2_an_annotated_direct_method_kernel_falls_back_on_the_wrapper(engine_env, import_source, allow_fallback):
    m = _mod(import_source)
    got = _fell_back_once(lambda: wasm(m.up)(_s()), "udf.series", "kernel-not-compilable")
    assert_same_series(got, _s().map(m.up))
    assert got.tolist() == UPPER


def test_b2_an_undetermined_kind_stays_strict_naming_why(engine_env, import_source):
    """Owner decision (v0.2.11): no oracle is known for an undetermined kind -- strict whatever `fallback=` says."""
    m = _mod(import_source)
    assert E.udf_for(m.up_u).kernel_kind() == "undetermined"
    with warnings.catch_warnings():
        warnings.simplefilter("error", WasmEngineFallbackWarning)
        with pytest.raises(WasmEngineRefusal) as ei:
            wasm(m.up_u)(_s())
    msg = str(ei.value)
    assert "kind is undetermined" in msg and "role-undetermined" in msg and "annotate the first parameter" in msg, msg


def test_b2_control_the_annotation_ignored_is_red(engine_env, import_source, monkeypatch):
    """RED as required: without the scalar-annotation rule the NO_JIT witness above is refused (no fallback)."""
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "kind_annotation_ignored")
    m = _mod(import_source, "ctl")
    with pytest.raises(WasmEngineRefusal, match="kind is undetermined"):
        wasm(m.sq)(pd.Series([1, 2]))


# ------------------------------------------------------------------------------------------------- S1
def test_s1_warning_as_error_raises_on_every_call_and_records_nothing(engine_env, import_source, allow_fallback):
    m = _mod(import_source)
    with warnings.catch_warnings():
        warnings.simplefilter("error", WasmEngineFallbackWarning)
        for _ in range(2):  # the retry raises again: never a silent fallback
            with pytest.raises(WasmEngineFallbackWarning):
                _s().map(m.up, engine=wasm)
    u = E.udf_for(m.up)
    assert u.fallbacks == 0 and not u._fallback_warned


# ------------------------------------------------------------------------------------------------- S2
def test_s2_an_explicit_strict_engine_wins_over_an_existing_wasmudf(engine_env, import_source):
    m = _mod(import_source)
    u = wasm(m.up)
    with warnings.catch_warnings():
        warnings.simplefilter("error", WasmEngineFallbackWarning)
        with pytest.raises(WasmEngineRefusal) as ei:
            _s().map(u, engine=wasm(fallback="raise"))
        assert ei.value.reason == "kernel-not-compilable"
        with pytest.raises(WasmEngineRefusal):  # the UDF's own strict mode wins over the default engine too
            _s().map(wasm(m.up, fallback="raise"), engine=wasm)
    assert u.fallbacks == 0


def test_s2_the_options_are_validated_on_every_path(engine_env, import_source):
    m = _mod(import_source)
    u = wasm(m.up)
    with pytest.raises(ValueError, match="'python'.*'raise'"):
        wasm(fallback="bad")
    with pytest.raises(ValueError, match="'python'.*'raise'"):
        E.udf_for(u, fallback="bad")
    with pytest.raises(ValueError, match="conflict"):
        E.udf_for(u, fuel=1000)
    assert E.udf_for(u) is u and E.udf_for(u, fallback="python") is u
    assert E.udf_for(u, fallback="raise") is E.udf_for(u, fallback="raise")  # one strict view per UDF


def test_s2_the_default_engine_keeps_the_udfs_own_counters(engine_env, import_source, allow_fallback):
    m = _mod(import_source)
    u = wasm(m.up)
    assert _quiet(lambda: _s().map(u, engine=wasm)).tolist() == UPPER
    assert u.fallbacks == 1


# ------------------------------------------------------------------------------------------------- S3
def _s3_cases(m):
    """(name, the engine call, CPython's answer): a DATA refusal at the scalar execution, the reader, the constants."""
    ts = pd.Series(pd.to_datetime(["2020-01-01", "2021-06-01"]))
    return [
        ("scalar execution", lambda: wasm(m.sq)(3_037_000_500), lambda: m.sq(3_037_000_500)),
        ("reader", lambda: ts.map(m.ident, engine=wasm), lambda: ts.map(m.ident)),
        ("constants", lambda: pd.Series([3]).map(m.div, engine=wasm, k=np.int64(2)),
         lambda: pd.Series([3]).map(m.div, k=np.int64(2))),
    ]


def test_s3_a_data_refusal_of_every_step_raises_under_the_default(engine_env, import_source):
    m = _mod(import_source)
    for name, call, _ in _s3_cases(m):
        with count_fallbacks() as c, warnings.catch_warnings():
            warnings.simplefilter("error", WasmEngineFallbackWarning)
            with pytest.raises(Exception) as ei:
                call()
        assert not isinstance(ei.value, WasmEngineFallbackWarning) and not c.events, (name, ei.value)
    assert wasm(m.sq)(7) == 49  # liveness: the scalar twin runs


def test_s3_control_the_routing_is_real(engine_env, import_source, monkeypatch, allow_fallback):
    """RED as required: under `fallback_on_data_refusal` each step's DATA refusal reaches the authority and falls
    back (so the step DOES ask it); before r2 the scalar / reader / constants raised past it."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "fallback_on_data_refusal")
    m = _mod(import_source, "s3ctl")
    for name, call, oracle in _s3_cases(m):
        with count_fallbacks() as c:
            got = _quiet(call)
        want = oracle()
        assert c.events, name
        if isinstance(want, pd.Series):
            assert_same_series(got, want)
        else:
            assert got == want == 9223372037000250000, (name, got)


# ------------------------------------------------------------------------------------------------- B3
def _m4_gate_body(rnd):
    """The M4 exit PBT's comparator (test_m4_exit_pbt.py::_check) on one generated frame."""
    f, df = FR.mixed_frame(rnd)
    return FR.judge(outcome(lambda: df.apply(f, axis=1, engine=wasm)), outcome(lambda: df.apply(f, axis=1)), df)


def _m3_gate_body():
    """The M3 exit PBT's comparison (test_m3_exit_pbt.py) on a few K1 kernels."""
    out = []
    for f in (K3.scale, K3.kind_ne, K3.pos):
        s = pd.Series([1.5, -2.0, 0.0])
        e, o = outcome(lambda: s.map(f, engine=wasm)), outcome(lambda: s.map(f))
        out.append(e[0] == o[0] == "ok" and e[1].tolist() == o[1].tolist())
    return out


def test_b3_the_guard_is_installed_on_this_directory(engine_env):
    """Liveness of THE guard (r3 B4: the cross-process log): a test here that did not opt in runs with the authority's
    test log pointed at a fresh file, the name the engine writes (the B5 control in test_e3_r3_findings.py proves it
    FAILS a test)."""
    import os

    from _engine_fallback_guard import LOG_ENV

    assert LOG_ENV == E.FALLBACK_LOG_ENV and os.environ.get(LOG_ENV), os.environ.get(LOG_ENV)


def test_b3_the_compile_gates_compile_and_never_fall_back(engine_env, allow_fallback):
    with count_fallbacks() as c:
        rnd = random.Random(7)
        verdicts = [_m4_gate_body(rnd) for _ in range(12)]
        m3 = _m3_gate_body()
    assert all(why is None for _, why in verdicts) and all(m3), (verdicts, m3)
    assert c.verdict() is None, c.verdict()


def test_b3_control_compile_always_refuses_turns_the_compile_gates_red(engine_env, monkeypatch, allow_fallback):
    """RED as required: every K1 / K2 compile refused. The gates' comparators alone stay GREEN (CPython vs CPython --
    the Codex r1 B3 hole); the guard turns them RED."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "compile_always_refuses")
    with count_fallbacks() as c:
        rnd = random.Random(7)
        verdicts = _quiet(lambda: [_m4_gate_body(rnd) for _ in range(12)])
        m3 = _quiet(_m3_gate_body)
    assert all(why is None for _, why in verdicts) and all(m3), (verdicts, m3)  # the comparators: green
    why = c.verdict()
    assert why is not None and "silently ran on the CPython oracle" in why, why  # the guard: RED
    assert {ev[1] for ev in c.events} == {"engine.apply.rows", "Series.map"}, c.events
