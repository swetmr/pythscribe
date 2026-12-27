"""The pinned witnesses of strict mode and run records, each with the fault it exists for shown to fail.

Body runs are counted by the interpreter's call hook and crossings at the module boundary (`strict_harness.Observer`),
never read from the records. Records of a column are per call here: how it ended, its key, its calls, its discarded
attempts and its diagnostic runs."""
from __future__ import annotations

import gc
import os
import threading
from pathlib import Path

import pytest

import strict_harness as H
from strict_entries import Text, Whole
from strict_harness import observe, rows_of

from m3_common import engine_env  # noqa: F401 -- fixture

BOTH = ("raise", "python")


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    return tmp_path_factory.mktemp("strict")


@pytest.fixture
def m(engine_env, folder):  # noqa: F811
    return H.load_rules(folder)


@pytest.fixture
def strict(engine_env, folder):  # noqa: F811
    return H.load_rules(folder, H.STRICT_RULES, build=True)


def column(fn, values, policy, **kw):
    import pandas as pd

    from pythscribe import wasm

    return observe(fn, lambda: pd.Series(values, **kw).map(fn, engine=wasm(fallback=policy)))


def direct(fn, policy, *args, **kwargs):
    from pythscribe import wasm

    return observe(fn, lambda: wasm(fn, fallback=policy)(*args, **kwargs))


def unchecked(run, fn, args, kwargs, learn=False, key=None, asked=False):
    """The fault: `decorators.run_body` with nothing asked."""
    return fn(*args, **kwargs)


def agrees(seen, fallback_rows: int) -> bool:
    """I1: a call recorded as compiled ran no body but the diagnostic runs it records, and entered the module; every run
    of the body came through the one place that may start one."""
    diagnostic = sum(r["diagnostic_runs"] for r in seen.records)
    compiled = all(r["ended"] in ("value", "raised") for r in seen.records) and seen.records
    return seen.outside == 0 and seen.body == fallback_rows + diagnostic and (not compiled or seen.crossings > 0)


# ---------------------------------------------------------------- V1 - V3: a column that compiles, and one that does not
def test_v1_a_compiled_column(m, monkeypatch):
    s = column(m.ship_v1, [1, 2, 3, 4, 20001], "raise")
    assert s.out[1].tolist() == [720] * 4 + [1440] and s.body == 0
    assert rows_of(s.records) == [("Series.map", "value", None, 1, 0, 0)] and agrees(s, 0)
    # control: the engine call replaced by the plain function
    from pythscribe.data import engine as E

    monkeypatch.setattr(E, "map_series", lambda udf, s, args, kwargs, **kw: s.map(udf.python_fn))
    s = column(m.ship_v1, [1, 2, 3, 4, 20001], "raise")
    assert s.body == 5 and rows_of(s.records) == [("Series.map", "value", None, 1, 0, 0)] and not agrees(s, 0)


def test_v2_a_column_that_does_not_compile(m, monkeypatch, allow_fallback):
    s = column(m.dec_rule, [1.0, 2.0, 3.0, 4.0, 5.0], "python")
    assert s.out[1].tolist() == [2.0, 4.0, 6.0, 8.0, 10.0]
    assert (s.body, s.crossings) == (5, 0) and s.warned == ["WasmEngineFallbackWarning"]
    assert rows_of(s.records) == [("Series.map", "fallback", "kernel-not-compilable", 1, 0, 0)] and agrees(s, 5)
    # control: a fallback nobody recorded: the body does not run
    from pythscribe import decorators as D
    from pythscribe.data import engine as E

    monkeypatch.setattr(E, "_ran_on_cpython", lambda key, discarded=False: None)
    s = column(m.dec_rule, [1.0, 2.0, 3.0, 4.0, 5.0], "python")
    assert s.out[:2] == ("raise", "WasmInternalError") and s.body == 0 and s.records[0]["ended"] == "engine error"
    # and with that check gone too it is written as `value`
    monkeypatch.setattr(D, "run_body", unchecked)
    s = column(m.dec_rule, [1.0, 2.0, 3.0, 4.0, 5.0], "python")
    assert s.records[0]["ended"] == "value" and s.body == 5 and not agrees(s, 0)


def test_v3_strict_refuses_it(m, monkeypatch, allow_fallback):
    s = column(m.dec_rule, [1.0] * 5, "raise")
    assert s.out[:3] == ("raise", "WasmEngineRefusal", "kernel-not-compilable") and (s.body, s.crossings) == (0, 0)
    assert rows_of(s.records) == [("Series.map", "refused", "kernel-not-compilable", 1, 0, 0)]
    # control: the fallback admitted under strict
    from pythscribe.data import engine as E

    def admits(udf, e, entry, phase, **kw):
        E._ran_on_cpython(e.reason)
        return True

    monkeypatch.setattr(E, "offer_fallback", admits)
    s = column(m.dec_rule, [1.0] * 5, "raise")  # (stopped where the body would have run)
    assert s.out[:2] == ("raise", "WasmInternalError") and s.body == 0
    from pythscribe import decorators as D

    monkeypatch.setattr(D, "run_body", unchecked)
    assert column(m.dec_rule, [1.0] * 5, "raise").body == 5


# ---------------------------------------------------------------- V4, V5, V9: a decorated kernel, an inexact argument
def test_v4_v9_strict_refuses_an_inexact_argument(strict):
    from pythscribe.decorators import last_record

    s = observe(strict.twice, lambda: strict.twice(2))
    assert s.out[:3] == ("raise", "WasmEngineRefusal", "argument-not-exact") and (s.body, s.crossings) == (0, 0)
    assert "`x`" in s.out[3] and "`float`" in s.out[3]
    assert rows_of(s.records) == [("decorator", "refused", "argument-not-exact", 1, 0, 0)]
    assert last_record() is None  # (neither lane was entered)

    def three():
        assert strict.twice(2.0) == 4.0
        with pytest.raises(TypeError) as e:
            strict.twice(2)
        assert e.value.reason == "argument-not-exact" and e.value.parameter == "x" and e.value.__context__ is None
        assert strict.twice(3.0) == 6.0

    s = observe(strict.twice, three)
    assert s.out[0] == "ok" and (s.body, s.crossings) == (0, 2), s.out
    assert rows_of(s.records) == [("decorator", "refused", "argument-not-exact", 1, 0, 0), ("decorator", "value", None, 2, 0, 0)]


def test_v4_control_mains_behaviour(strict, monkeypatch):
    """Main reads `requested_mode` nowhere on this path: with it unread the body answers."""
    binding = strict.twice.__pythscribe__
    monkeypatch.setattr(binding, "requested_mode", "auto")
    s = observe(strict.twice, lambda: strict.twice(2))
    assert s.out == ("ok", 4.0) and s.body == 1


def test_v5_v9_default_mode_runs_the_body_with_a_key(m):
    def three():
        return [m.twice(2.0), m.twice(2), m.twice(3.0)]

    s = observe(m.twice, three)
    assert s.out == ("ok", [4.0, 4.0, 6.0]) and (s.body, s.crossings) == (1, 2) and s.warned == []
    assert rows_of(s.records) == [("decorator", "fallback", "argument-not-exact", 1, 0, 0), ("decorator", "value", None, 2, 0, 0)]


def test_v9_control_the_lane_of_the_first_call(m, monkeypatch):
    from pythscribe import decorators as D

    def first_lane(run, fn, args, kwargs, *more):
        run.record_server_call()
        return fn(*args, **kwargs)

    monkeypatch.setattr(D, "run_body", first_lane)
    s = observe(m.twice, lambda: [m.twice(2.0), m.twice(2), m.twice(3.0)])
    assert rows_of(s.records) == [("decorator", "value", None, 3, 0, 0)] and s.body == 1 and not agrees(s, 0)


@pytest.mark.parametrize("key", [None, "", "because", "not-a-key"])
def test_v5_control_a_record_without_a_key_is_rejected(m, key):
    from pythscribe import decorators as D

    for ended in ("fallback", "refused"):
        with pytest.raises(ValueError, match="cannot have the key"):
            D._run_record("f", "udf.scalar", ended, key)
    m.twice(2.0)
    if key is None:  # (None asks for the binding's own reason; a bound kernel has none)
        assert m.twice.__pythscribe__.fallback_reason is None
    with pytest.raises(ValueError, match="cannot have the key"):
        D.run_body(m.twice.__pythscribe__, m.twice.__wrapped__, (1.0,), {}, False, key)
    with pytest.raises(ValueError, match="is not one of"):
        D._run_record("f", "udf.scalar", "compiled")
    with pytest.raises(ValueError, match="cannot have the key"):
        D._run_record("f", "udf.scalar", "value", "argument-not-exact")


# ---------------------------------------------------------------- V6: an integer result that does not fit
@pytest.mark.parametrize("policy", BOTH)
def test_v6_overflow_is_refused_on_a_column_and_on_one_value(m, policy):
    s = column(m.overflow, [2, 2**40, 3], policy)
    assert s.out[1:3] == ("WasmOutputOverflow", "output-int64-overflow") and s.body == 0
    assert rows_of(s.records) == [("Series.map", "refused", "output-int64-overflow", 1, 0, 0)]
    s = direct(m.overflow, policy, 2**40)
    assert s.out[1] == "OverflowError" and s.body == 0
    assert rows_of(s.records) == [("udf.scalar", "refused", "output-int64-overflow", 1, 0, 0)]


def test_v6_control_recorded_as_a_fallback(m, monkeypatch):
    from pythscribe import decorators as D

    real = D.call_end
    monkeypatch.setattr(D, "call_end", lambda e: ("fallback", real(e)[1]))
    s = direct(m.overflow, "python", 2**40)
    assert s.records[0]["ended"] == "fallback" and s.body == 0 and not agrees(s, 1)


# ---------------------------------------------------------------- V7, V10: diagnostic runs and discarded attempts
@pytest.mark.parametrize("policy", BOTH)
def test_v7_a_rule_that_raises(m, policy):
    s = column(m.raises_at_3, [1, 2, 3, 4, 5], policy)
    assert s.out == ("raise", "ValueError", None, "three") and s.body == 1 and s.crossings == 1
    assert rows_of(s.records) == [("Series.map", "raised", None, 1, 0, 1)] and agrees(s, 0)


def test_v7_control_the_diagnostic_run_is_not_counted(m, monkeypatch):
    from pythscribe import decorators as D

    real = D.run_body

    def silent(run, fn, args, kwargs, learn=False, *more):
        try:
            return real(run, fn, args, kwargs, learn, *more)
        finally:
            run.diagnostic -= learn

    monkeypatch.setattr(D, "run_body", silent)
    s = column(m.raises_at_3, [1, 2, 3, 4, 5], "python")
    assert s.body == 1 and not agrees(s, 0)


def test_v10_a_missing_value_handed_back(m, monkeypatch, allow_fallback):
    s = column(m.ident_s, ["a", None, "b"], "python", dtype=object)
    import pandas as pd

    pd.testing.assert_series_equal(s.out[1], pd.Series(["a", None, "b"], dtype=object).map(m.ident_s))
    assert s.crossings == 1
    # one compiled attempt thrown away; 3 rows on CPython, and 1 run to learn where the missing value came from
    assert rows_of(s.records) == [("Series.map", "fallback", "output-unrepresentable", 1, 1, 1)] and agrees(s, 3)
    s = column(m.ident_s, ["a", None, "b"], "raise", dtype=object)
    assert rows_of(s.records) == [("Series.map", "refused", "output-unrepresentable", 1, 0, 1)] and agrees(s, 0)
    # control: the attempt is kept as a compiled call beside the fallback
    from pythscribe import decorators as D
    real = D._run_record

    def keeps(function, entry, ended, key=None, **kw):
        if kw.get("discarded"):
            real(function, entry, "value")
        real(function, entry, ended, key, **kw)

    monkeypatch.setattr(D, "_run_record", keeps)
    s = column(m.ident_s, ["a", None, "b"], "python", dtype=object)
    assert sum(r["calls"] for r in s.records) == 2  # (one call was made)


# ---------------------------------------------------------------- V8: threads
def test_v8_four_threads(m):
    from pythscribe import wasm
    from pythscribe.data import run_records

    n, made = 300, 4 * 300
    u = wasm(m.ship_v1, fallback="raise")
    u(1), m.twice(1.0)
    run_records(reset=True)
    start = threading.Barrier(4)

    def caller():
        start.wait()
        for _ in range(n):
            u(1), m.twice(1.0), m.twice(1)

    threads = [threading.Thread(target=caller) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    name = m.__name__
    want = [("decorator", "fallback", "argument-not-exact", made, 0, 0), ("decorator", "value", None, made, 0, 0),
            ("udf.scalar", "value", None, made, 0, 0)]
    records = run_records()
    assert rows_of(r for r in records if r["function"].startswith(name)) == want
    # control: one known record discarded after the run
    from pythscribe import decorators as D

    row = (f"{name}.ship_v1", "udf.scalar", "value", None)
    with D._RUNS_LOCK:
        D._RUNS[row][0] -= 1
    assert sum(r["calls"] for r in run_records() if r["function"].startswith(name)) == 3 * made - 1


# ---------------------------------------------------------------- V11, #791: a direct call the kernel cannot take
def test_791_the_program_of_the_report(m):
    from pythscribe import wasm

    k = wasm(m.ship_v1, fallback="raise")
    s = observe(m.ship_v1, lambda: k(Whole(20001)))
    assert s.out[:3] == ("raise", "WasmEngineRefusal", "argument-not-exact") and (s.body, s.crossings) == (0, 0)
    assert rows_of(s.records) == [("udf.scalar", "refused", "argument-not-exact", 1, 0, 0)]


def _inexact():
    import numpy as np

    class Real(float):
        pass

    A, B = "argument-not-exact", "binding-not-modelled"
    # rule, value, parameter, the key by position
    return [("ship_v1", Whole(20001), "g", A), ("ship_v1", np.int64(20001), "g", A), ("ship_v1", np.bool_(True), "g", A),
            ("float_rule", Real(1.5), "x", A), ("float_rule", np.float64(1.5), "x", A), ("float_rule", np.float32(1.5), "x", A),
            ("bool_rule", np.bool_(True), "x", A), ("ident_s", "a", "s", B), ("ident_s", Text("a"), "s", A),
            ("ident_s", np.str_("a"), "s", A), ("ship_v1", "a", "g", A), ("ship_v1", None, "g", A), ("add2", 1, None, B)]


@pytest.mark.parametrize("at", range(13))
def test_v11_by_position_and_by_keyword(m, at):
    rule, value, name, key = _inexact()[at]
    fn = getattr(m, rule)
    calls = [((value,), {}, key), ((), {name: value}, "binding-not-modelled")] if name else \
        [((1,), {"b": 2}, key), ((), {"a": 1, "b": 2}, key)]
    for args, kwargs, want in calls:
        s = direct(fn, "raise", *args, **kwargs)
        assert s.out[:3] == ("raise", "WasmEngineRefusal", want), (args, kwargs, s.out)
        assert (s.body, s.crossings) == (0, 0) and rows_of(s.records) == [("udf.scalar", "refused", want, 1, 0, 0)]
        s, plain = direct(fn, "python", *args, **kwargs), observe(fn, lambda: fn(*args, **kwargs))
        assert s.out == plain.out and s.warned == [] and (s.body, s.crossings) == (1, 0), (args, kwargs, s.out)
        assert rows_of(s.records) == [("udf.scalar", "fallback", want, 1, 0, 0)] and agrees(s, 1)


def test_v11_control_mains_behaviour(m, monkeypatch):
    """Main runs the function before it asks anybody."""
    from pythscribe.data import engine as E

    monkeypatch.setattr(E.WasmUdf, "_uncompiled", lambda self, key, args, kwargs: self.python_fn(*args, **kwargs))
    s = direct(m.ship_v1, "raise", Whole(20001))
    assert s.out == ("ok", 1440) and s.body == 1 and not agrees(s, 0)


def test_a_call_without_its_argument_never_reached_the_rule(m):
    import pandas as pd

    for args, kwargs in (((), {}), ((), {"g": pd.Series([1])})):
        s = direct(m.ship_v1, "raise", *args, **kwargs)
        assert s.out[:3] == ("raise", "TypeError", None) and "'data'" in s.out[3] and s.records == [] and s.body == 0
    s = direct(m.ship_v1, "raise", data=5)  # (the wrapper's own name for it, as before)
    assert s.out == ("ok", 720) and s.records[0]["ended"] == "value"


@pytest.mark.parametrize("policy", BOTH)
@pytest.mark.parametrize("entry", ["Series.map", "udf.series", "engine.apply.rows", "wrapper rows"])
def test_791_a_column_of_inexact_values(m, entry, policy):
    """Every entry a column can carry such a value through: refused as a whole, in both modes, with no body run."""
    import pandas as pd

    from pythscribe import wasm

    import numpy as np

    class Real(float):
        pass

    for rule, row, exact, values in (("ship_v1", "row_rule", 2, (Whole(2), np.int64(2), np.int32(2))),
                                     ("float_rule", "row_inverse", 1.5, (Real(1.5), np.float64(1.5), np.float32(1.5))),
                                     ("bool_rule", "row_bool", True, (np.bool_(True),)),
                                     ("text_rule", "row_text", "a", (Text("a"), np.str_("a")))):
        rows = entry in ("engine.apply.rows", "wrapper rows")
        fn = getattr(m, row if rows else rule)
        engine, udf = wasm(fallback=policy), wasm(fn, fallback=policy)

        def call(v):
            s = pd.Series([exact, v], dtype=object)
            if entry == "Series.map":
                return s.map(fn, engine=engine)
            if entry == "udf.series":
                return udf(s)
            df = pd.DataFrame({"s" if row == "row_text" else "x": s})
            return df.apply(fn, axis=1, engine=engine) if entry == "engine.apply.rows" else udf(df)

        name = "engine.apply.rows" if rows else entry
        s = observe(fn, lambda: call(exact))
        assert rows_of(s.records) == [(name, "value", None, 1, 0, 0)] and s.body == 0, (fn, s)
        for v in values:
            s = observe(fn, lambda: call(v))
            assert s.out[0] == "raise" and s.out[2] == "column-element-not-exact", (type(v), s.out)
            assert rows_of(s.records) == [(name, "refused", s.out[2], 1, 0, 0)] and (s.body, s.crossings) == (0, 0)


def test_791_a_decorated_kernel(m, strict):
    import numpy as np

    for v in (Whole(2), np.int64(2), np.int32(2), np.bool_(True)):
        s = observe(strict.d_int_rule, lambda: strict.d_int_rule(v))
        assert s.out[2] == "argument-not-exact" and (s.body, s.crossings) == (0, 0), type(v)
        assert rows_of(s.records) == [("decorator", "refused", "argument-not-exact", 1, 0, 0)]
        s = observe(m.d_int_rule, lambda: m.d_int_rule(v))
        assert s.out[0] == "ok" and (s.body, s.crossings) == (1, 0), type(v)
        assert rows_of(s.records) == [("decorator", "fallback", "argument-not-exact", 1, 0, 0)]


# ---------------------------------------------------------------- V13, V14, V16: the null rule, and what is decided first
def test_v13_a_skipped_row_is_no_fallback_row(m, allow_fallback):
    import pandas as pd
    import polars as pl

    from pythscribe import wasm

    s = observe(m.dec_rule, lambda: pd.Series([1.0, None, 2.0]).map(m.dec_rule, engine=wasm, na_action="ignore"))
    assert rows_of(s.records) == [("Series.map", "fallback", "kernel-not-compilable", 1, 0, 0)] and agrees(s, 2)
    s = observe(m.dec_rule, lambda: wasm(m.dec_rule, skip_nulls=True)(pl.Series([1.0, None, 2.0])))
    assert rows_of(s.records) == [("udf.polars", "fallback", "kernel-not-compilable", 1, 0, 0)] and agrees(s, 2)
    assert not agrees(s, 3)  # control: the skipped row counted as a fallback row


@pytest.mark.parametrize("policy", BOTH)
def test_v14_arguments_are_checked_before_any_row_runs(m, policy, monkeypatch):
    s = column(m.text_rule, ["a", "r", Text("a")], policy, dtype=object)
    assert s.records[0]["ended"] == "refused" and (s.body, s.crossings) == (0, 0)
    # control: checked chunk by chunk, with chunks of one row
    import pandas as pd

    from pythscribe.data import engine as E
    real = E.map_series

    def by_chunk(udf, s, args, kwargs, **kw):
        return pd.concat([real(udf, s.iloc[i:i + 1], args, kwargs, **kw) for i in range(len(s))])

    monkeypatch.setattr(E, "map_series", by_chunk)
    s = column(m.text_rule, ["a", "r", Text("a")], policy, dtype=object)
    assert s.out == ("raise", "ValueError", None, "r")


@pytest.mark.parametrize("policy", BOTH)
def test_v16_an_untyped_column_is_refused_as_a_whole(m, policy, monkeypatch, allow_fallback):
    s = column(m.ident_s, [None] * 3, policy, dtype=object)
    assert s.out[2] == "object-dtype" and (s.body, s.crossings) == (0, 0)
    assert rows_of(s.records) == [("Series.map", "refused", "object-dtype", 1, 0, 0)]
    if policy == "python":  # control: the default mode falls back on it, row by row
        from pythscribe.data import engine as E

        monkeypatch.setattr(E, "offer_fallback", lambda udf, e, entry, phase, **kw: E._ran_on_cpython(e.reason) is None)
        s = column(m.ident_s, [None] * 3, policy, dtype=object)
        assert s.records[0]["ended"] == "fallback" and s.body == 3


# ---------------------------------------------------------------- V15: an engine error is never a refusal
@pytest.mark.parametrize("policy", BOTH)
def test_v15_a_faulty_compiler(m, folder, policy, monkeypatch):
    from pythscribe import decorators as D
    from pythscribe.data import engine as E

    real = E.compile_engine

    def faulty(name, source, lanes, **kw):
        return real(name, source.replace("return x * x", "if x == 2:\n        raise ValueError(\"bad\")\n    return x * x"),
                    lanes, **kw)

    monkeypatch.setattr(E, "compile_engine", faulty)
    monkeypatch.setattr(E.WasmUdf, "_bind_inventory", lambda self, rec, data, source: None)
    s = column(m.overflow, [1, 2, 4], policy)
    assert s.out[1] == "WasmInternalError" and s.body == 1
    assert rows_of(s.records) == [("Series.map", "engine error", None, 1, 0, 1)]
    s = direct(m.int_rule, policy, 2)
    assert s.out[1] == "WasmInternalError" and rows_of(s.records) == [("udf.scalar", "engine error", None, 1, 0, 1)]
    # control: recorded as a refusal, the finding is not in the records
    end = D.call_end
    monkeypatch.setattr(D, "call_end", lambda e: ("refused", "kernel-not-compilable")
                        if end(e) == ("engine error", None) else end(e))
    fresh = H.load_rules(folder)  # (a second call would find that the module is not of this function's text)
    s = column(fresh.overflow, [1, 2, 4], policy)
    assert [r["ended"] for r in s.records] == ["refused"], (s.out, s.warned)


@pytest.mark.parametrize("policy", BOTH)
def test_a_failure_of_the_module_itself(m, policy, monkeypatch):
    """The compiled code itself failed: an engine error on every entry."""
    import pandas as pd

    from pythscribe import runtime as R
    from pythscribe import wasm

    df = pd.DataFrame({"x": [1, 2]})
    calls = {"Series.map": (m.overflow, lambda: df["x"].map(m.overflow, engine=wasm(fallback=policy))),
             "engine.apply.rows": (m.row_rule, lambda: df.apply(m.row_rule, axis=1, engine=wasm(fallback=policy)))}

    def broken(inst, *a, **kw):
        raise R.WasmTrap("the module failed")

    monkeypatch.setattr(R._Instance, "call_batch", broken)
    for entry, (fn, call) in calls.items():
        s = observe(fn, call)
        assert s.out[0] == "raise" and rows_of(s.records) == [(entry, "engine error", None, 1, 0, 0)], (s.out, s.records)


# ---------------------------------------------------------------- the records themselves
def test_the_strict_ends_of_a_changed_function(strict):
    """A function changed after its kernel was compiled: `source-stale`, and a rebound name: `kernel-not-compilable`."""
    fn = strict.twice
    assert fn(1.0) == 2.0
    code = fn.__wrapped__.__code__
    fn.__wrapped__.__code__ = (lambda x: x * 3.0).__code__
    try:
        for call in (lambda: fn(1.0), lambda: fn.__pythscribe__.run_server(1.0)):
            s = observe(fn, call)
            assert s.out[1] == "ModeError" and rows_of(s.records) == [("decorator", "refused", "source-stale", 1, 0, 0)]
    finally:
        fn.__wrapped__.__code__ = code
    assert fn(1.0) == 2.0


SHADOW = "from pythscribe import wasm\n\n\n@wasm\ndef size(x: int) -> int:\n    return abs(x)\n"


def test_the_default_ends_of_a_changed_function(engine_env, folder):  # noqa: F811
    from pythscribe.data import run_records

    mod = H.load_rules(folder, SHADOW)
    run_records(reset=True)
    assert mod.size(-2) == 2
    mod.abs = lambda v: 7
    assert mod.size(-2) == 7
    del mod.abs
    code = mod.size.__wrapped__.__code__
    mod.size.__wrapped__.__code__ = (lambda x: 9).__code__
    assert mod.size(-2) == 9
    mod.size.__wrapped__.__code__ = code
    assert mod.size.__pythscribe__.run_python(-2) == 2  # (asked for by an adapter)
    mine = [r for r in run_records() if r["function"].startswith(mod.__name__)]
    assert rows_of(mine) == [("decorator", "fallback", "kernel-not-compilable", 1, 0, 0),
                             ("decorator", "fallback", "opt-out-mode-fallback", 1, 0, 0),
                             ("decorator", "fallback", "source-stale", 1, 0, 0), ("decorator", "value", None, 1, 0, 0)]


def test_a_strict_kernel_whose_builtin_is_rebound(engine_env, folder):  # noqa: F811
    from pythscribe.data import run_records

    mod = H.load_rules(folder, SHADOW.replace("@wasm\n", "@wasm(mode=\"server\")\n"), build=True)
    run_records(reset=True)
    assert mod.size(-2) == 2
    mod.abs = lambda v: 7
    with pytest.raises(Exception) as e:
        mod.size(-2)
    assert type(e.value).__name__ == "ModeError"
    assert rows_of(r for r in run_records() if r["function"].startswith(mod.__name__)) == [
        ("decorator", "refused", "kernel-not-compilable", 1, 0, 0), ("decorator", "value", None, 1, 0, 0)]


def test_the_key_of_a_call_with_several_values(m):
    s = direct(m.add2, "raise", 1, Whole(2))
    assert rows_of(s.records) == [("udf.scalar", "refused", "argument-not-exact", 1, 0, 0)]
    s = direct(m.add2, "raise", 1, 2)
    assert s.out == ("ok", 3) and rows_of(s.records) == [("udf.scalar", "value", None, 1, 0, 0)]
    s = direct(m.add2, "raise", Whole(1), b=2)  # (a keyword is the first thing no compiled kernel can take)
    assert rows_of(s.records) == [("udf.scalar", "refused", "binding-not-modelled", 1, 0, 0)]
    for args, key in ((("a", 1), "binding-not-modelled"), ((1, "a"), "argument-not-exact"), (("a", 1, "b"), "binding-not-modelled")):
        s = direct(m.repeat, "raise", *args)
        assert rows_of(s.records) == [("udf.scalar", "refused", key, 1, 0, 0)], args
    s = direct(m.untyped, "raise", "a")
    assert rows_of(s.records) == [("udf.scalar", "refused", "binding-not-modelled", 1, 0, 0)]
    s = direct(m.add2, "raise", 1, 2, 3)  # (too many: the engine's own refusal)
    assert rows_of(s.records) == [("udf.scalar", "refused", "binding-not-modelled", 1, 0, 0)] and s.body == 0


UNRESOLVED = """
from typing import TYPE_CHECKING

from pythscribe import wasm

if TYPE_CHECKING:
    from somewhere import Money


def fee(x: Money) -> int:
    return 7


def quoted(x: "str", *more) -> int:
    return 7
"""


def test_an_annotation_only_a_type_checker_can_resolve(engine_env, folder):  # noqa: F811
    """The key of a call is found without running the annotations; the body runs as Python runs it."""
    import sys

    text = UNRESOLVED if sys.version_info >= (3, 14) else "from __future__ import annotations\n" + UNRESOLVED
    mod = H.load_rules(folder, text)
    for fn, key in ((mod.fee, "argument-not-exact"), (mod.quoted, "binding-not-modelled")):
        s = direct(fn, "python", "a")
        assert s.out == ("ok", 7) and rows_of(s.records) == [("udf.scalar", "fallback", key, 1, 0, 0)]
        assert direct(fn, "raise", "a").out[2] == key
    from pythscribe.data import engine as E

    assert E._declared_types(len) == [] and E._declared_types(mod.quoted)[0].strip("'") == "str"


@pytest.mark.parametrize("policy", BOTH)
def test_an_exact_int_for_a_float_runs_compiled(m, policy):
    """The engine compiles a rule for the type it is given, so the compiled answer is CPython's for an exact `int`."""
    s = direct(m.float_rule, policy, 2)
    assert s.out == ("ok", 2.5) and (s.body, s.crossings) == (0, 1)
    assert rows_of(s.records) == [("udf.scalar", "value", None, 1, 0, 0)]


def test_an_optional_result_that_does_not_fit(m, allow_fallback):
    """One value through a rule that may return None runs as a batch of one: by default CPython answers what does not
    fit, and the compiled attempt is counted as thrown away."""
    s = direct(m.maybe_square, "python", 2**40)
    assert s.out == ("ok", 2**80) and s.crossings == 1 and agrees(s, 1)
    assert rows_of(s.records) == [("udf.scalar", "fallback", "binding-not-modelled", 1, 1, 0)]
    s = direct(m.maybe_square, "raise", 2**40)
    assert s.out[0] == "raise" and s.records[0]["ended"] == "refused" and s.body == 0


def test_a_decorated_kernel_called_by_keyword(m, strict, monkeypatch):
    """`f(x=v)` is the same call as `f(v)`: compiled, or refused under strict with no run of the body."""
    s = observe(strict.twice, lambda: strict.twice(x=2.0))
    assert s.out == ("ok", 4.0) and (s.body, s.crossings) == (0, 1)
    assert rows_of(s.records) == [("decorator", "value", None, 1, 0, 0)]
    s = observe(strict.twice, lambda: strict.twice(x=2))
    assert s.out[:3] == ("raise", "WasmEngineRefusal", "argument-not-exact") and (s.body, s.crossings) == (0, 0)
    assert rows_of(s.records) == [("decorator", "refused", "argument-not-exact", 1, 0, 0)]
    s = observe(m.twice, lambda: m.twice(x=2))
    assert s.out == ("ok", 4.0) and rows_of(s.records) == [("decorator", "fallback", "argument-not-exact", 1, 0, 0)] and agrees(s, 1)
    # control: the body run on a keyword call. The place that runs it refuses; with its check gone the answer is the body's
    from pythscribe import decorators as D

    real = D.WasmBinding._srv
    monkeypatch.setattr(D.WasmBinding, "_srv", lambda self, args, kwargs, compiled: self._py(args, kwargs, compiled) if kwargs
                        else real(self, args, kwargs, compiled))
    s = observe(strict.twice, lambda: strict.twice(x=2.0))
    assert s.out[:2] == ("raise", "WasmInternalError") and s.body == 0
    monkeypatch.setattr(D, "run_body", unchecked)
    s = observe(strict.twice, lambda: strict.twice(x=2.0))
    assert s.out == ("ok", 4.0) and s.body == 1


def test_the_other_ends_of_a_decorated_kernel(m):
    s = observe(m.d_int_rule, lambda: m.d_int_rule(3))
    assert s.out == ("raise", "ValueError", None, "3") and rows_of(s.records) == [("decorator", "raised", None, 1, 0, 0)]
    s = observe(m.d_int_rule, lambda: m.d_int_rule(2**40))
    assert rows_of(s.records) == [("decorator", "refused", "output-int64-overflow", 1, 0, 0)]
    s = observe(m.d_int_rule, lambda: m.d_int_rule(2**70))
    assert rows_of(s.records) == [("decorator", "refused", "binding-not-modelled", 1, 0, 0)]
    s = observe(m.d_int_rule, lambda: m.d_int_rule())
    assert s.out[1] == "TypeError" and s.records == []


def test_a_collected_kernel_keeps_its_records(engine_env, folder):  # noqa: F811
    import weakref

    from pythscribe.data import run_records

    mod = H.load_rules(folder)
    run_records(reset=True)
    mod.twice(1.0), mod.twice(2.0), mod.twice(1)
    name, ref = mod.__name__, weakref.ref(mod.twice.__pythscribe__)
    want = [("decorator", "fallback", "argument-not-exact", 1, 0, 0), ("decorator", "value", None, 2, 0, 0)]
    mine = lambda: rows_of(r for r in run_records() if r["function"].startswith(name))  # noqa: E731
    assert mine() == want
    import sys

    del sys.modules[name], mod
    gc.collect()
    assert ref() is None and mine() == want == mine()  # (counted once, however often it is read)
    run_records(reset=True)
    assert mine() == []


def test_many_dropped_kernels_are_all_counted(engine_env):  # noqa: F811
    """A program that makes and drops kernels: their counts are added up as it goes, not kept one by one."""
    from pythscribe import decorators as D
    from pythscribe.data import run_records

    gc.collect()
    run_records(reset=True)
    known = len(D._BINDINGS)
    for _ in range(60):
        made = [D.WasmBinding("f", Path("f.py"), None, None, None, "disabled", len, fallback_reason="opt-out-no-jit")
                for _ in range(10)]
        [D.run_body(b, len, ((),), {}) for b in made]
        del made
    assert len(D._RETIRED) < 300 and len(D._BINDINGS) <= known  # (nothing is kept of a dropped kernel but its counts)
    live = [D.WasmBinding("f", Path("f.py"), None, None, None, "disabled", len, fallback_reason="opt-out-no-jit")
            for _ in range(2)]
    [D.run_body(b, len, ((),), {}) for b in live], D.run_body(live[0], len, ((),), {}, False, "source-stale")
    records = run_records()
    assert rows_of(r for r in records if r["function"] == "builtins.f") == \
        [("decorator", "fallback", "opt-out-no-jit", 602, 0, 0), ("decorator", "fallback", "source-stale", 1, 0, 0)]
    calls = [r["calls"] for r in records]
    assert calls[0] == 602 and calls == sorted(calls, reverse=True)  # (most calls first)


def test_diagnostic_runs_of_a_table(m, allow_fallback):
    """Every run of the body that only learns something is counted as that, on the row entries too."""
    import pandas as pd
    import polars as pl

    from pythscribe import wasm

    df = pd.DataFrame({"s": pd.Series(["a", None], dtype=object)})
    s = observe(m.row_text, lambda: df.apply(m.row_text, axis=1, engine=wasm))
    assert rows_of(s.records) == [("engine.apply.rows", "fallback", "output-unrepresentable", 1, 1, 1)] and agrees(s, 2)
    st = pl.DataFrame({"s": ["a", None]}).to_struct("s")
    s = observe(m.row_text, lambda: wasm(m.row_text, skip_nulls=False)(st))
    assert agrees(s, 2 * (s.records[0]["ended"] == "fallback")), (s.records, s.body)
    # NumPy's own division by zero does not raise, so CPython's exception takes a second run of the row
    z = pd.DataFrame({"x": [1.0, 0.0]})
    s = observe(m.row_inverse, lambda: z.apply(m.row_inverse, axis=1, engine=wasm))
    assert s.out[1] == "ZeroDivisionError" and s.body == 2
    assert rows_of(s.records) == [("engine.apply.rows", "raised", None, 1, 0, 2)]


def test_an_empty_table(m):
    """No row, so nothing ran compiled and nothing fell back; pandas may ask the function for the result's shape."""
    import pandas as pd

    from pythscribe import wasm

    s = observe(m.row_rule, lambda: wasm(m.row_rule)(pd.DataFrame({"x": pd.Series([], dtype="int64")})))
    assert s.crossings == 0 and rows_of(s.records) == [("engine.apply.rows", "value", None, 1, 0, s.body)]
    s = observe(m.int_rule, lambda: wasm(m.int_rule)(pd.Series([], dtype="int64")))
    assert (s.body, s.crossings) == (0, 0) and rows_of(s.records) == [("udf.series", "value", None, 1, 0, 0)]


def test_an_answer_that_is_refused_is_no_fallback(m, monkeypatch, allow_fallback):
    """`raw=True`: CPython ran the rule, and its result cannot come back through pandas: the call is refused."""
    import pandas as pd

    from pythscribe import wasm
    from pythscribe.data import engine as E

    df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    call = lambda: df.apply(m.first_two, axis=1, raw=True, engine=wasm)  # noqa: E731
    s = observe(m.first_two, call)
    assert rows_of(s.records) == [("engine.apply", "fallback", "apply-raw", 1, 0, 0)] and agrees(s, 2)
    real = E._PandasCall.replay
    monkeypatch.setattr(E._PandasCall, "replay", lambda self, udf: real(self, udf).rename(index={0: 7}))
    s = observe(m.first_two, call)
    assert s.out[0] == "raise" and s.out[2] == "apply-raw", s.out
    assert rows_of(s.records) == [("engine.apply", "refused", "apply-raw", 1, 0, 0)]


def test_a_call_inside_a_call(m):
    """A rule on CPython may call another compiled rule: each call has its own record, and what is noted after the inner
    call ended belongs to the outer one again."""
    from pythscribe import decorators as D
    from pythscribe import wasm
    from pythscribe.data import engine as E
    from pythscribe.data import run_records

    outer, inner = wasm(m.int_rule), wasm(m.ship_v1)
    outer(1), inner(1)
    run_records(reset=True)
    with E._Run(outer, "Series.map"):
        E._entered(None)
        assert inner(1) == 720
        assert D.run_body(E._open_run(outer), m.int_rule, (2,), {}, True) == 4
    assert E._RUN.top is None
    ends = {r["function"].rpartition(".")[2]: rows_of([r]) for r in run_records()}
    assert ends == {"int_rule": [("Series.map", "value", None, 1, 0, 1)], "ship_v1": [("udf.scalar", "value", None, 1, 0, 0)]}


def test_a_container_without_an_entry(m):
    import numpy as np
    import polars as pl

    for shape, value in (("numpy.ndarray", np.array([1])), ("polars.DataFrame", pl.DataFrame({"x": [1]}))):
        s = direct(m.int_rule, "python", value)
        assert rows_of(s.records) == [(shape, "refused", "entry-unregistered", 1, 0, 0)] and s.body == 0


def test_reset_hands_the_counts_over_once(m):
    from pythscribe.data import run_records

    run_records(reset=True)
    m.twice(1.0)
    m.twice(1)
    mine = lambda **kw: rows_of(r for r in run_records(**kw) if r["function"].startswith(m.__name__))  # noqa: E731
    first = mine(reset=True)
    assert len(first) == 2 and mine() == []
    m.twice(1.0)
    assert mine() == [("decorator", "value", None, 1, 0, 0)]
    assert m.twice.__pythscribe__.counts() == (1, 2)  # (the binding's own counters are not reset)


@pytest.mark.skipif(not hasattr(os, "fork"), reason="POSIX fork")
def test_a_forked_child_starts_with_no_records(m):
    from pythscribe import wasm
    from pythscribe.data import run_records

    m.twice(1), wasm(m.ship_v1)(Whole(1))
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:  # pragma: no cover - the child
        try:
            before = len(run_records())
            m.twice(1)
            os.write(w, f"{before} {len(run_records())}".encode())
        finally:
            os._exit(0)
    os.waitpid(pid, 0)
    assert os.read(r, 100) == b"0 1"
    assert len(run_records()) >= 2
    os.close(r), os.close(w)


def test_the_fallback_report_keeps_its_shape(m, allow_fallback):
    """R5: the old report has the same rows as before, and the calls that never warned are not in it."""
    from pythscribe.data import fallback_report

    fallback_report(reset=True)
    direct(m.dec_rule, "python", 1.0)
    direct(m.ship_v1, "python", Whole(1))
    assert fallback_report() == [{"function": f"{m.__name__}.dec_rule", "entry": "udf.scalar",
                                  "reason": "kernel-not-compilable", "calls": 1}]


def test_the_version_keys_are_the_engines():
    from pythscribe import decorators as D
    from pythscribe.data import engine as E

    assert D.VERSION_KEYS == E.VERSION_REASONS and E.VERSION_REASONS <= D.RUN_KEYS


# ---------------------------------------------------------------- V12: the demo
DEMO = Path(__file__).resolve().parents[4] / "examples" / "checks" / "strict_demo.py"


def _demo(env, package):
    import subprocess
    import sys

    return subprocess.run([sys.executable, str(DEMO)], capture_output=True, text=True, timeout=300,
                          env={**env, "PYTHONPATH": str(package)})


def test_v12_the_demo_exits_0_and_names_a_dropped_key(engine_env, tmp_path, allow_fallback):  # noqa: F811
    import shutil

    import pythscribe

    package = Path(pythscribe.__file__).parent  # (an installed one, or the tree's)
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHSCRIBE_MODE", "PYTHSCRIBE_NO_JIT")}
    good = _demo(env, package.parent)
    assert good.returncode == 0 and "all as expected" in good.stdout, good.stdout + good.stderr
    # control: a test build that drops one key
    shutil.copytree(package, tmp_path / "pythscribe", ignore=shutil.ignore_patterns("review", "node_modules"))
    path = tmp_path / "pythscribe" / "decorators.py"
    text = path.read_text(encoding="utf-8")
    old = '"ended": ended, "key": key, "calls"'
    assert text.count(old) == 1
    path.write_text(text.replace(old, '"ended": ended, "key": None if entry_is_scalar(en, key) else key, "calls"')
                    + "\n\ndef entry_is_scalar(en, key):\n    return en == 'udf.scalar' and key == 'argument-not-exact'\n",
                    encoding="utf-8")
    bad = _demo(env, tmp_path)
    assert bad.returncode == 1, bad.stdout + bad.stderr
    assert any(ln.startswith("WRONG shipping") and "argument-not-exact" in ln for ln in bad.stdout.splitlines()), bad.stdout
