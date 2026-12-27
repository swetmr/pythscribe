"""Spine M6 completion: the paired negative controls of the ten V-rows the control registry listed `missing`
(specs/23-09-26-lib-data-engine-spine/validation.md; `test_controls_registry.py`).

Each row has ONE check: the SPOT of its own property, run on the SHIPPED path (the release `pyths` engine compile,
wasmtime, pandas). V-L3 / V-L4 observe Lean, so they run on the Lean leg, not here: `tests/lean_leg/test_e11_lean.py`
(the control registry records each row's owning leg). The positive test runs the check on the clean tree (GREEN). Each control plants a fault that violates exactly that
property -- a `test-faults` compiler fault (`pyths --test-fault`) or a pip fault (`PYTHSCRIBE_TEST_FAULT`, honoured
only by a test build) -- and requires the SAME
check to fail on its own assertion (`red_under`), then pins the mutant's own wrong observation, so a control cannot
pass on a crash or on an unrelated failure.

  * V-A1-2   `s.map(f, engine=wasm)` == `s.map(f)` and `df.apply(g, axis=1, engine=wasm)` == `df.apply(g, axis=1)`
             (dtype checked) over generated frames; control: `engine_wrong_kernel` (`+ 1` compiled as `+ 2`).
  * V-A2-5d  a refusal is never caught by user code: the str form of `na_plus` (and its bare-`except:` twin, under
             `Series.map` and `apply(axis=1)`) raises `WasmEngineRefusal` naming row 1 where the oracle's handler
             returns -1; control: `engine_refuse_as_exc` (the refusal stub on channel E), which returns -1.
  * V-A2-6c  no coercion at the return: the three shipped witnesses are refused at admission
             (`test_m3_spots.test_return_annotation_mismatch_is_refused`); control: `engine_return_coerce`.
  * V-A2-7b  fuel is per row (`test_m3_spots.test_fuel_is_per_row`); controls: `fuel_whole_batch`,
             `fuel_no_cursor`, `fuel_status_first`.
  * V-A2-9b  chunk invariance; controls: `per_chunk_inference` and `per_chunk_null_count`.
  * V-A2-10  an Optional return; control: `engine_none_validity_kept` (the validity bit left 1).
  * V-A2-12  the batch call's pointers are fresh allocations of that call (instrumented); control:
             `batch_out_aliases_input`.
  * V-XU5-3  `_engine_probe()` is bound to the engine: True on every end-to-end run, False with the engine import
             blocked (no traceback), and `_engine_present` fails closed; controls: `engine_probe_stuck_false`,
             `engine_probe_stuck_true`, `engine_present_fail_open`.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

from conftest import gate_import

pd = gate_import("pandas")
np = gate_import("numpy")
hypothesis = gate_import("hypothesis")
from hypothesis import HealthCheck, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

import e11_kernels as E  # noqa: E402
import m3_kernels as K3  # noqa: E402
import m4_kernels as K4  # noqa: E402
import test_m2_admission as T2  # noqa: E402  (the shipped SPOTs a control re-runs under its fault)
import test_m3_spots as T3  # noqa: E402
import test_m4_spots as T4  # noqa: E402
from m3_common import assert_same_series, compiler_fault, engine_env, outcome  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.decorators import WasmEngineRefusal, WasmInternalError  # noqa: E402
from pythscribe.runtime import FuelExhausted  # noqa: E402

warnings.filterwarnings("ignore", category=RuntimeWarning)

REPO = Path(__file__).resolve().parents[3]
STRICT = wasm(fallback="raise")  # E3: the compiled path or its refusal, never the CPython fallback


def red_under(check, *also: type[BaseException]) -> BaseException:
    """Run the SPOT `check` under the active mutant: it must FAIL on its own assertion (AssertionError, or pytest's
    `Failed` from a `pytest.raises` that did not raise) or with one of the exception types `also` names (the
    mutant's own wrong outcome escaping the SPOT). Any other exception propagates, so a crash is never RED."""
    try:
        check()
    except (AssertionError, pytest.fail.Exception, *also) as e:
        return e
    raise AssertionError("the SPOT stayed GREEN under its mutant: the control is vacuous")


def pip_fault(monkeypatch, name: str) -> None:
    from pythscribe.runtime import status

    assert status.test_faults_enabled(), "a test build (pythscribe/_test_faults.marker) is required for pip faults"
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", name)


# ============================================================================================== V-A1-2
PBT = settings(max_examples=25, deadline=None, derandomize=True, database=None,
               suppress_health_check=list(HealthCheck))
INTS = st.lists(st.integers(-(2 ** 62), 2 ** 62), max_size=40)
FLOATS = st.lists(st.floats(allow_nan=True, allow_infinity=True, width=64), max_size=40)


def check_a1_2() -> None:
    """V-A1-2: the engine-registered equality, SPOT + PBT over generated admitted frames (int64 / float64 columns,
    0-40 rows; `Series.map` and `DataFrame.apply(axis=1)`), `assert_series_equal` with `check_dtype=True`."""
    s = pd.Series([3, -7, 0], index=["a", "b", "c"], name="n")
    pd.testing.assert_series_equal(s.map(E.inc, engine=STRICT), s.map(E.inc), check_dtype=True)
    df = pd.DataFrame({"a": [3, -7, 0]})
    pd.testing.assert_series_equal(df.apply(E.inc_row, axis=1, engine=STRICT), df.apply(E.inc_row, axis=1),
                                   check_dtype=True)

    @PBT
    @given(INTS, FLOATS)
    def pbt(ints, floats):
        si = pd.Series(ints, dtype="int64")
        pd.testing.assert_series_equal(si.map(E.inc, engine=STRICT), si.map(E.inc), check_dtype=True)
        sf = pd.Series(floats, dtype="float64")
        pd.testing.assert_series_equal(sf.map(E.inc_f, engine=STRICT), sf.map(E.inc_f), check_dtype=True)
        if ints:
            d = pd.DataFrame({"a": ints})
            pd.testing.assert_series_equal(d.apply(E.inc_row, axis=1, engine=STRICT), d.apply(E.inc_row, axis=1),
                                           check_dtype=True)

    pbt()


def test_v_a1_2_engine_equals_python_on_generated_frames(engine_env):
    check_a1_2()


def test_v_a1_2_control_a_wrong_kernel_fails_the_equality(compiler_fault):
    compiler_fault("engine_wrong_kernel")
    red_under(check_a1_2)
    s = pd.Series([3, -7, 0])
    assert s.map(E.inc, engine=STRICT).tolist() == [5, -5, 2]  # `x + 2` where the oracle computes `x + 1`
    assert pd.DataFrame({"a": [3]}).apply(E.inc_row, axis=1, engine=STRICT).tolist() == [5]


# ============================================================================================== V-A2-5d
NA_STR = ("string", "python")  # pandas' python-backed `string` dtype: a missing row is pd.NA


def check_a2_5d() -> None:
    """V-A2-5d: the refusal is never caught. On `["c", <NA>]` the oracle runs `NA + "a"` -> NA, `NA > "b"` -> NA,
    `bool(NA)` -> TypeError, which its handler turns into -1; the engine refuses at the `+` (D-3) and the refusal
    leaves the kernel past the user's `except Exception:` / bare `except:`, naming row 1."""
    s = pd.Series(["c", None], dtype=pd.StringDtype(*NA_STR[1:]))
    df = pd.DataFrame({"x": s})
    legs = [(f, lambda f=f: s.map(f), lambda f=f: s.map(f, engine=STRICT)) for f in (E.na_plus_s, E.na_plus_s_bare)]
    legs += [(f, lambda f=f: df.apply(f, axis=1), lambda f=f: df.apply(f, axis=1, engine=STRICT))
             for f in (E.na_plus_row, E.na_plus_row_bare)]
    for f, oracle, engine in legs:
        assert oracle().tolist() == [1, -1], f.__name__  # the premise: CPython's handler catches row 1
        kind, got = outcome(engine)
        assert kind == "raise", (f.__name__, "the engine returned", got.tolist())
        assert isinstance(got, WasmEngineRefusal), (f.__name__, got)
        assert got.reason == "na-operation" and got.row == 1, (f.__name__, got.reason, got.row)
    # the numeric spec witness (`na_plus`, Float64 [1.5, NA] via apply(axis=1)): a try around a raising slot read is a
    # compile refusal until M1b (the #445 interim guard), so it is refused too -- never the handler's -1
    nd = pd.DataFrame({"x": pd.array([1.5, None], dtype="Float64")})
    assert nd.apply(K4.na_plus, axis=1).tolist() == [1, -1]
    kind, got = outcome(lambda: nd.apply(K4.na_plus, axis=1, engine=STRICT))
    assert kind == "raise" and isinstance(got, WasmEngineRefusal), got


def test_v_a2_5d_a_refusal_is_never_caught_by_user_code(engine_env):
    check_a2_5d()


def test_v_a2_5d_control_refusal_as_exception_is_caught(compiler_fault):
    compiler_fault("engine_refuse_as_exc")
    red_under(check_a2_5d)
    s = pd.Series(["c", None], dtype=pd.StringDtype(*NA_STR[1:]))
    assert s.map(E.na_plus_s, engine=STRICT).tolist() == [1, -1]  # the user handler ran on the refused row
    assert pd.DataFrame({"x": s}).apply(E.na_plus_row_bare, axis=1, engine=STRICT).tolist() == [1, -1]


# ============================================================================================== V-A2-6c
def test_v_a2_6c_control_coerce_at_return_admits_the_witnesses(compiler_fault):
    """The shipped SPOT (`test_return_annotation_mismatch_is_refused`) re-run under `engine_return_coerce`."""
    compiler_fault("engine_return_coerce")
    red_under(lambda: T3.test_return_annotation_mismatch_is_refused(None))
    s = pd.Series([1, -1])
    got = {f.__name__: s.map(f, engine=STRICT) for f in (K3.b2i, K3.i2f, K3.i2b)}
    want = {f.__name__: s.map(f) for f in (K3.b2i, K3.i2f, K3.i2b)}
    assert [str(got[k].dtype) for k in got] == ["int64", "float64", "bool"]
    assert [str(want[k].dtype) for k in want] == ["bool", "int64", "int64"]  # the oracle: the value unconverted
    assert got["b2i"].tolist() == [1, 0]


# ============================================================================================== V-A2-7b
def test_v_a2_7b_control_whole_batch_fuel_fails_the_positive_spot(engine_env, monkeypatch):
    pip_fault(monkeypatch, "fuel_whole_batch")
    red_under(lambda: T3.test_fuel_is_per_row(None), FuelExhausted)
    with pytest.raises(FuelExhausted):  # the positive leg: 200 rows, each under the per-row budget, run out
        wasm(K3.spin, fuel=50_000)(pd.Series([10] * 200))


def test_v_a2_7b_control_no_cursor_cannot_name_the_row(engine_env, monkeypatch):
    pip_fault(monkeypatch, "fuel_no_cursor")
    red_under(lambda: T3.test_fuel_is_per_row(None))
    with pytest.raises(FuelExhausted) as ei:
        wasm(K3.spin, fuel=50_000)(pd.Series([10, 10, 10 ** 7]))
    assert "row 0" in str(ei.value)  # the trap is still classified, but the row is not the cursor's


def test_v_a2_7b_control_status_first_reports_the_trapped_call_ok(engine_env, monkeypatch):
    pip_fault(monkeypatch, "fuel_status_first")
    e = red_under(lambda: T3.test_fuel_is_per_row(None), WasmInternalError)
    # the trap was read as OK: the zeroed result descriptor then fails the tag check, never FuelExhausted
    assert isinstance(e, WasmInternalError) and "result tag" in str(e), e


# ============================================================================================== V-A2-9b
LANE_PROBE_ROWS = [2**53 + 1, 2, 3, 4, 2**53 + 1, 6, 7, None]  # chunk 1 has no NA; chunk 2 holds the only NA


def check_a2_9b() -> None:
    """V-A2-9b at chunk size 4: one inference over the whole column, one missing kind over the whole column, and
    the first failing row global. Each witness through `Series.map` (the shipped path) against the oracle."""
    t = pd.Series([0, 1, 2, 3, -1, 5, 6, 7])  # the spec's witness: chunk 2 holds the None
    assert_same_series(t.map(K3.g, engine=STRICT), t.map(K3.g))
    for vals in ([0, 1, 2, 3, -1, -2, -3, -4], [-1, -2, -3, -4, 0, 1, 2, 3]):  # one chunk entirely None
        t = pd.Series(vals)
        got, want = t.map(K3.g, engine=STRICT), t.map(K3.g)
        assert str(want.dtype) == "float64"
        assert_same_series(got, want)
    i64 = pd.Series(LANE_PROBE_ROWS, dtype="Int64")  # the only NA in the last chunk
    got, want = i64.map(E.lane_probe, engine=STRICT), i64.map(E.lane_probe)
    assert want.tolist() == [False] * 8  # the oracle observes chunk 1 as float (2**53 + 1 rounds to 2**53)
    assert_same_series(got, want)
    s2 = pd.Series([0, 1, 1, 0, 1, 2, 3, 1, 1, 9])
    with pytest.raises(ValueError, match="too big") as ei:
        s2.map(K3.raiser, engine=STRICT)
    assert "row 6" in "".join(getattr(ei.value, "__notes__", []))


def test_v_a2_9b_chunk_invariance(engine_env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", "4")
    check_a2_9b()


def test_v_a2_9b_control_per_chunk_inference(engine_env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", "4")
    pip_fault(monkeypatch, "per_chunk_inference")
    red_under(check_a2_9b)
    got = pd.Series([0, 1, 2, 3, -1, -2, -3, -4]).map(K3.g, engine=STRICT)
    assert str(got.dtype) == "object" and got.tolist() == [0, 1, 2, 3, None, None, None, None]  # int64 + object


def test_v_a2_9b_control_per_chunk_null_count(engine_env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", "4")
    pip_fault(monkeypatch, "per_chunk_null_count")
    red_under(check_a2_9b)
    got = pd.Series(LANE_PROBE_ROWS, dtype="Int64").map(E.lane_probe, engine=STRICT)
    assert got.tolist() == [True] + [False] * 7  # chunk 1 observed as int (exact); chunk 2 (the NA) as float


# ============================================================================================== V-A2-10
def check_a2_10() -> None:
    """V-A2-10: `int | None` on [-1, 5] -> pandas float64 [nan, 5.0] and polars Int64 [null, 5]; `bool | None` ->
    pandas object [None, True]; all None -> object."""
    for s, f in ((pd.Series([-1, 5]), K3.g), (pd.Series([-1, 5]), K3.gb), (pd.Series([-1, -2]), K3.g)):
        assert_same_series(s.map(f, engine=STRICT), s.map(f))
    pl = gate_import("polars")
    df = pl.DataFrame({"x": pl.Series("x", [-1, 5], dtype=pl.Int64)})
    eng = df.select(pl.col("x").map_batches(wasm(K3.g, fallback="raise"))).to_series()
    ora = df.select(pl.col("x").map_elements(K3.g, return_dtype=pl.Int64)).to_series()
    assert eng.dtype == ora.dtype == pl.Int64 and eng.to_list() == ora.to_list() == [None, 5]


def test_v_a2_10_optional_return(engine_env):
    check_a2_10()


def test_v_a2_10_control_none_validity_kept(compiler_fault):
    compiler_fault("engine_none_validity_kept")
    red_under(check_a2_10)
    got = pd.Series([-1, 5]).map(K3.g, engine=STRICT)
    assert str(got.dtype) == "int64" and got.tolist() == [0, 5]  # the None row stored as the stub's zero


# ============================================================================================== V-A2-12
class BatchPointers:
    """The instrumentation of V-A2-12: every `_Instance.call_batch` records the allocations it made, the heap
    pointer before them, every call of its batch export (the exact pointer arguments) and every
    `check_buffer_aliasing` call made inside it (the read-back authority of the scalar path)."""

    def __init__(self, monkeypatch):
        import wasmtime as wt

        from pythscribe import runtime as rt

        self.calls: list[dict] = []
        self._cur: dict | None = None
        orig_alloc, orig_batch, orig_call = rt._Instance._batch_alloc, rt._Instance.call_batch, wt.Func.__call__
        orig_alias = rt.check_buffer_aliasing
        rec = self

        def batch_alloc(inst, store, size):
            p = orig_alloc(inst, store, size)
            if rec._cur is not None:
                rec._cur["allocs"].append((p, size))
            return p

        def call_batch(inst, fn, *a, **k):
            rec._cur = {"fn": fn, "export": inst.exports.get(fn), "sp": inst.heap_ptr.value(inst.store),
                        "allocs": [], "invocations": [], "alias_calls": 0, "inst": inst}
            rec.calls.append(rec._cur)
            try:
                return orig_batch(inst, fn, *a, **k)
            finally:
                rec._cur = None

        def func_call(f, store, *args):
            cur = rec._cur
            if cur is not None and f is cur["export"]:
                cur["invocations"].append({"args": args, "heap": cur["inst"].heap_ptr.value(store)})
            return orig_call(f, store, *args)

        def alias(*a, **k):
            if rec._cur is not None:
                rec._cur["alias_calls"] += 1
            return orig_alias(*a, **k)

        monkeypatch.setattr(rt._Instance, "_batch_alloc", batch_alloc)
        monkeypatch.setattr(rt._Instance, "call_batch", call_batch)
        monkeypatch.setattr(wt.Func, "__call__", func_call)
        monkeypatch.setattr(rt, "check_buffer_aliasing", alias)


def check_a2_12(monkeypatch) -> None:
    """V-A2-12 (#494 cannot arise on the batch path): each batch invocation's pointer arguments (the InBatch and the
    OutRecord) are distinct fresh allocations of that crossing, disjoint, inside the heap window [heap pointer at
    entry, heap pointer at the invocation); no read-back authority runs; the result is the oracle's."""
    rec = BatchPointers(monkeypatch)
    for s, f in ((pd.Series([1.5, -2.0, 0.25]), K3.dbl), (pd.Series([3, 4, 5]), K3.ident)):
        kind, got = outcome(lambda: s.map(f, engine=STRICT))
        assert rec.calls, "no batch crossing was observed"
        for c in rec.calls:
            assert c["alias_calls"] == 0, "the batch call ran the scalar path's read-back aliasing authority"
            assert len(c["invocations"]) == 1, c["invocations"]
            inv = c["invocations"][0]
            args, starts = list(inv["args"]), {p for p, _ in c["allocs"]}
            assert all(isinstance(a, int) for a in args) and len(args) == 2, args
            assert len(set(args)) == len(args), f"a batch out-parameter aliases another argument: {args}"
            for a in args:
                assert a in starts, f"pointer {a} is not a fresh allocation of this crossing ({c['allocs']})"
            spans = sorted(c["allocs"])
            for (a, n), (b, _) in zip(spans, spans[1:]):
                assert a + n <= b, f"overlapping allocations {spans}"
            assert all(c["sp"] <= p and p + n <= inv["heap"] for p, n in spans), (c["sp"], spans, inv["heap"])
        rec.calls.clear()
        assert kind == "ok", got
        assert_same_series(got, s.map(f))


def test_v_a2_12_batch_pointers_are_fresh_allocations(engine_env, monkeypatch):
    check_a2_12(monkeypatch)


def test_v_a2_12_control_out_parameter_aliasing_the_input(engine_env, monkeypatch):
    pip_fault(monkeypatch, "batch_out_aliases_input")
    with pytest.MonkeyPatch.context() as m:
        e = red_under(lambda: check_a2_12(m))
    assert "aliases another argument" in str(e), e  # the instrumentation's own assertion, before any value check


# ============================================================================================== V-XU5-3
BLOCKED_CHILD = r"""
import importlib.abc, json, sys
class _Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "pythscribe.data.engine":
            raise ImportError("blocked by the V-XU5-3 SPOT")
        return None
sys.meta_path.insert(0, _Block())
from pythscribe.data import _engine_probe
print(json.dumps([_engine_probe(), "pythscribe.data.engine" in sys.modules]))
"""


def blocked_probe(fault: str | None = None) -> tuple[list, str]:
    env = {k: v for k, v in os.environ.items() if k != "PYTHSCRIBE_TEST_FAULT"}
    env["PYTHONPATH"] = os.pathsep.join([str(REPO)] + [p for p in [os.environ.get("PYTHONPATH")] if p])
    if fault:
        env["PYTHSCRIBE_TEST_FAULT"] = fault
    r = subprocess.run([sys.executable, "-c", BLOCKED_CHILD], cwd=str(REPO), env=env, capture_output=True, text=True,
                       timeout=300)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1]), r.stderr


def check_xu5_3_blocked(fault: str | None = None) -> None:
    out, err = blocked_probe(fault)
    assert out == [False, False], out  # the engine import blocked: the probe is False, and the engine never loaded
    assert err == "", err  # no traceback


def test_v_xu5_3_probe_true_end_to_end_and_false_when_blocked(engine_env):
    from pythscribe.data import _engine_present, _engine_probe

    T3.both(pd.Series([1.5, 2.0]), K3.dbl)  # an M3 end-to-end run asserts the probe (test_m3_spots.both)
    T4.both(pd.DataFrame({"a": [1, 2]}), K4.scaled)  # and an M4 one (test_m4_spots.both)
    assert _engine_probe() is True and _engine_present() is True
    check_xu5_3_blocked()


def test_v_xu5_3_control_probe_stuck_false_fails_every_end_to_end_run(engine_env, monkeypatch):
    pip_fault(monkeypatch, "engine_probe_stuck_false")
    for run in (lambda: T3.both(pd.Series([1.5, 2.0]), K3.dbl), lambda: T4.both(pd.DataFrame({"a": [1, 2]}), K4.scaled)):
        red_under(run)
    assert pd.Series([1.5]).map(K3.dbl, engine=STRICT).tolist() == [3.0]  # the engine works; the probe says False


def test_v_xu5_3_control_probe_stuck_true_in_the_blocked_child(engine_env):
    red_under(lambda: check_xu5_3_blocked("engine_probe_stuck_true"))
    assert blocked_probe("engine_probe_stuck_true")[0] == [True, False]  # True with the engine never imported


def test_v_xu5_3_control_present_probe_failing_open(engine_env, monkeypatch):
    pip_fault(monkeypatch, "engine_present_fail_open")
    with pytest.MonkeyPatch.context() as m:
        red_under(lambda: T2.test_xu5_3_engine_probe_false_leg(m))
