"""Spine M3 SPOTs through the SHIPPED path (the release `pyths` engine compile + wasmtime + pandas / polars), each
with its paired negative control (plans/PLAN_spine_M3.md §4/§5). Oracle = the live `engine="python"` /
`map_elements` on the same frame.

  * 3a (V-A2-8): `sq` overflow raises `WasmOutputOverflow` naming row 1 and index 'b'; the in-range twin equals the
    oracle; control: the `engine_ovf_ignore` compiler mutant returns the wrapped value.
  * 3b (V-A2-5): numpy float64 NaN / Float64 pd.NA via map / object None SPOTs equal the oracle; control: the
    NaN->null mutant (C-2's lossy capsule) returns 2 where the oracle gives 1.
  * V-A2-7 crossings: 1 per batch; 10 000 rows at chunk 4 096 -> 3; control: the per-row engine -> N.
  * D-11 (V-A2-6 / V-A2-5b), V-A2-10, V-A2-5e, V-A2-9b/9c, V-A2-6c, V-A2-7b, V-A3-1/5, V-A1-7/8, the slot kind mutant,
    the uint64 load refusal and its mutant.
"""
from __future__ import annotations

import functools
import math
import warnings

import pytest

from conftest import gate_import

pd = gate_import("pandas")
np = gate_import("numpy")

import m3_kernels as K  # noqa: E402
from m3_common import engine_apply_rows, engine_map, pandas_protocol, assert_same_series, compiler_fault, engine_env  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.decorators import (DataEngineVersionError, WasmEngineFallbackWarning, WasmEngineRefusal,  # noqa: E402
                                   WasmOutputOverflow)

warnings.filterwarnings("ignore", category=RuntimeWarning)


def both(s, f, **kw):
    # E3: the compiled path (or its refusal), never the default CPython fallback -- else an engine regression into a
    # compile refusal would pass here vacuously (the fallback IS the oracle)
    if pandas_protocol():
        got = s.map(f, engine=wasm(fallback="raise"), **kw)
        assert_probe_invariant()  # V-XU5-3: the engine just ran to a result
        return got, s.map(f, **kw)
    # pandas 2.2 (the floor): the wrapper entry with the same constants; pandas 2.2's `map` passes no keyword to `f`, so
    # the oracle binds them itself (what pandas 3's `map(f, **kw)` does). `na_action` needs the protocol.
    assert "na_action" not in kw, "na_action= reaches the engine only through pandas 3's engine= protocol"
    got = wasm(f, fallback="raise")(s, **kw)
    assert_probe_invariant()  # V-XU5-3: the engine just ran to a result
    return got, s.map(functools.partial(f, **kw) if kw else f)


def assert_probe_invariant():
    from pythscribe.data import _engine_present, _engine_probe

    # V-XU5-3 (every M3 end-to-end test): the probe is True while the engine works (an implication alone,
    # `(not probe) or present`, stays green under a probe stuck False), and `_engine_probe() => _engine_present()`
    assert _engine_probe() is True and _engine_present() is True


# ------------------------------------------------------------------------------------------------ 3a
def test_3a_overflow_is_refused_naming_the_row_and_its_index_label(engine_env):
    s = pd.Series([3, 3_037_000_500], index=["a", "b"])
    with pytest.raises(WasmOutputOverflow) as ei:
        engine_map(s, K.sq, engine=wasm)
    e = ei.value
    assert e.reason == "output-int64-overflow" and e.row == 1 and e.index_label == "b"
    assert "row 1" in str(e) and "'b'" in str(e)
    with pytest.raises(OverflowError):  # WasmOutputOverflow IS an OverflowError
        engine_map(s, K.sq, engine=wasm)
    twin = pd.Series([3, 3_037_000_499], index=["a", "b"])
    assert_same_series(*both(twin, K.sq))
    assert_probe_invariant()


def test_3a_control_the_ovf_ignore_mutant_wraps(compiler_fault):
    compiler_fault("engine_ovf_ignore")
    got = engine_map(pd.Series([3, 3_037_000_500], index=["a", "b"]), K.sq, engine=wasm)
    assert got.tolist()[1] == 3_037_000_500 ** 2 - 2 ** 64  # the wrapped i64: the gate above goes RED under it


# ------------------------------------------------------------------------------------------------ 3b
@pytest.mark.parametrize("f", [K.kind, K.kind_ne])
def test_3b_missingness_per_source_dtype(engine_env, f):
    for s, want in [(pd.Series([1.5, np.nan]), [0, 1]),
                    (pd.Series([1.5, None], dtype="Float64"), [0, 1]),
                    (pd.Series([1.5, None], dtype=object), [0, 2])]:
        got, oracle = both(s, f)
        assert oracle.tolist() == want
        assert_same_series(got, oracle)
    assert_probe_invariant()


def test_3b_control_nan_to_null_diverges(engine_env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "nan_to_null")
    got = engine_map(pd.Series([1.5, np.nan]), K.kind, engine=wasm)
    assert got.tolist() == [0, 2]  # the oracle gives [0, 1]: the 3b gate goes RED under the lossy-capsule mutant


def test_3b_pandas_capsule_is_never_used(engine_env, monkeypatch):
    """V-A2-4: with pandas' own Arrow export raising, the engine still runs and matches (it reads native storage)."""
    def boom(*a, **k):
        raise AssertionError("pandas' __arrow_c_stream__ must never be called by the engine")

    monkeypatch.setattr(pd.Series, "__arrow_c_stream__", boom, raising=False)
    monkeypatch.setattr(pd.DataFrame, "__arrow_c_stream__", boom, raising=False)
    assert_same_series(*both(pd.Series([1.5, np.nan, 2.0]), K.kind))


# ------------------------------------------------------------------------------------------- crossings
def test_one_crossing_per_batch_and_per_chunk(engine_env, monkeypatch):
    u = wasm(K.dbl)
    s = pd.Series(np.arange(10_000, dtype="float64"))
    before = u.batch_crossings
    assert_same_series(u(s), s.map(K.dbl))
    assert u.batch_crossings - before == 1
    monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", "4096")
    before = u.batch_crossings
    assert_same_series(u(s), s.map(K.dbl))
    assert u.batch_crossings - before == 3 and u.last_timing["crossings"] == 3
    assert [m for m in u.last_batch_meta] == [(11, 0)] * 3  # FLOAT64 / NONE_POSSIBLE read back from the written desc


def test_crossings_control_the_per_row_engine_counts_n(engine_env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "per_row_engine")
    u = wasm(K.dbl)
    before = u.batch_crossings
    u(pd.Series([1.0, 2.0, 3.0, 4.0]))
    assert u.batch_crossings - before == 4  # the counter counts: the per-batch gate above goes RED under it


def test_chunk_invariance_first_failing_row_is_global(engine_env, monkeypatch):
    """V-A2-9b: chunk size 4 -- one inference over the whole column; a raise at rows 6 and 9 names row 6."""
    monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", "4")
    s = pd.Series([0, 1, 2, 3, -1, 5, 6, 7])
    assert_same_series(*both(s, K.g))  # chunk 1 all int, chunk 2 holds the None: one float64 column
    s2 = pd.Series([0, 1, 1, 0, 1, 2, 3, 1, 1, 9])
    with pytest.raises(ValueError, match="too big") as ei:
        engine_map(s2, K.raiser, engine=wasm)
    assert "row 6" in "".join(getattr(ei.value, "__notes__", []))


# ---------------------------------------------------------------------------------- D-11 observation typing
def test_d11_parameters_are_typed_from_the_observation(engine_env):
    assert_same_series(*both(pd.Series([3]), K.h))                          # int column into x: float -> int64 [1]
    assert_same_series(*both(pd.Series([1, None, 0], dtype="Int64"), K.m))   # SPOT 5b: [1, 1, -2]
    assert_same_series(*both(pd.Series([3, 4], dtype="Int64"), K.h))         # Int64 without NA -> int
    got, want = both(pd.Series([3, None], dtype="Int64"), K.dbl)            # Int64 with NA under map -> float
    assert_same_series(got, want)


def test_loaders_are_representation_exact(engine_env):
    for s in [pd.Series([-1], dtype="int8"), pd.Series([255], dtype="uint8"), pd.Series([4294967295], dtype="uint32"),
              pd.Series([-(2 ** 63)], dtype="int64"), pd.Series([2 ** 63 - 1], dtype="uint64")]:
        assert_same_series(*both(s, K.ident))
    f32 = pd.Series([0.1], dtype="float32")
    assert_same_series(*both(f32, K.dbl))  # the exact f32 -> f64 widening
    b = pd.Series([True, False])
    assert_same_series(*both(b, K.boolid))  # bool dtype stays bool


def test_uint64_past_2_63_is_refused_naming_the_row(engine_env):
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_map(pd.Series([1, 2 ** 63], dtype="uint64"), K.ident, engine=wasm)
    assert ei.value.reason == "uint64-out-of-range" and ei.value.row == 1


def test_uint64_control_the_sign_wrap_mutant(compiler_fault):
    compiler_fault("engine_uint64_sign_wrap")
    got = engine_map(pd.Series([1, 2 ** 63], dtype="uint64"), K.ident, engine=wasm)
    assert got.tolist()[1] == -(2 ** 63)  # silently wrapped: the refusal gate above goes RED under it


def test_the_slot_kind_carries_none(engine_env):
    assert_same_series(*both(pd.Series([1.5, None], dtype=object), K.scale))


def test_slot_control_the_kind_dropped_mutant(compiler_fault):
    compiler_fault("engine_optional_kind_dropped")
    got = engine_map(pd.Series([1.5, None], dtype=object), K.kind, engine=wasm)
    assert got.tolist() == [0, 0]  # the None row computed on 0.0: the 3b object-None gate goes RED under it


def test_v_a2_5b_spot_3_try_except_typeerror_is_refused_until_m1b(engine_env):
    """SPOT 3 (`try: return x + 1 / except TypeError`) needs M1b: the raising slot read sits in a non-tail
    position of a try body (the #497 interim guard). Until then it is a LOUD compile refusal, never a value."""
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_map(pd.Series([1, None], dtype=object), K.inc_try, engine=wasm(fallback="raise"))
    assert ei.value.reason == "kernel-not-compilable"
    # the plain-lane twin compiles and matches
    assert_same_series(*both(pd.Series([1, 2]), K.inc_try))


def test_a_none_slot_raises_cpythons_own_typeerror(engine_env, allow_fallback):
    def oracle_msg():
        try:
            pd.Series([1, None], dtype=object).map(K.ident)
        except TypeError as e:
            return str(e)

    s = pd.Series([1, None], dtype=object)
    # `ident(x: int)` returns its slot under a non-Optional return: None is unrepresentable -> refused (strict)
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_map(s, K.ident, engine=wasm(fallback="raise"))
    assert ei.value.reason == "output-unrepresentable" and ei.value.row == 1
    assert oracle_msg() is None  # CPython returns None there (no raise): the refusal is the loud contract
    # OQ2 (b): by default the returned missing value runs CPython instead (test_e3_fallback_contract.py)
    with pytest.warns(WasmEngineFallbackWarning, match="reason `output-unrepresentable`"):
        got = engine_map(s, K.ident, engine=wasm)
    assert_same_series(got, s.map(K.ident))  # pandas' own result: [1.0, nan] (float64)
    with pytest.raises(TypeError) as ei:
        engine_map(s, K.sq, engine=wasm)  # None * None
    with pytest.raises(TypeError) as eo:
        s.map(K.sq)
    assert str(ei.value) == str(eo.value)  # D-M3-3: CPython's own message


def test_na_slot_d3_bmin(engine_env):
    s = pd.Series([True, None], dtype="boolean")
    with pytest.raises(TypeError):
        s.map(K.bcode)  # oracle: bool(pd.NA)
    with pytest.raises(TypeError):
        engine_map(s, K.bcode, engine=wasm)  # the same type (D-3 b-min: truthiness of NA raises)
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_map(s, K.kind_ne, engine=wasm)  # pd.NA != pd.NA is NA: refused (D-3), never a value
    assert ei.value.reason == "na-operation" and ei.value.row == 1


# ------------------------------------------------------------------------------------ output (V-A2-9/10)
def test_optional_return_and_dtype_inference(engine_env):
    assert_same_series(*both(pd.Series([-1, 5]), K.g))   # float64 [nan, 5.0]
    assert_same_series(*both(pd.Series([-1, 5]), K.gb))  # object [None, True]
    assert_same_series(*both(pd.Series([-1, -2]), K.g))  # all None -> object
    assert_same_series(*both(pd.Series([1.5, 0.5]), K.pos))


def test_zero_rows_compile_nothing(engine_env):
    for dt in ["float64", "int64", "Int64", "Float64", "boolean", "object"]:
        s = pd.Series([], dtype=dt)
        u = wasm(K.dbl)
        before = u.compiles
        assert_same_series(engine_map(s, K.dbl, engine=wasm), s.map(K.dbl))
        assert u.compiles == before


def test_skip_na_keeps_the_original_missing_object(engine_env):
    for s, f in [(pd.Series([1.5, np.nan]), K.dbl), (pd.Series([3, None], dtype="Int64"), K.dbl),
                 (pd.Series([1.5, None, np.nan], dtype=object), K.pos), (pd.Series([1.5, None, np.nan], dtype=object), K.dbl),
                 (pd.Series([True, None], dtype="boolean"), K.boolid)]:
        assert_same_series(*both(s, f, na_action="ignore"))


def test_skip_control_validity_only_calls_f_on_nan(engine_env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "skip_validity_only")
    got = pd.Series([1.5, np.nan]).map(K.kind, na_action="ignore", engine=wasm)
    assert got.tolist() == [0, 1]  # f was called on the NaN row (oracle: [0, nan]): the skip gate goes RED


def test_assembler_controls(engine_env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "always_fast_path")
    assert engine_map(pd.Series([-1, 5]), K.g, engine=wasm).dtype == "int64"  # oracle float64: RED under the mutant
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "generic_none")
    got = pd.Series([True, None], dtype="boolean").map(K.boolid, na_action="ignore", engine=wasm)
    assert got.tolist()[1] is None  # oracle keeps pd.NA: RED under the mutant


def test_return_annotation_mismatch_is_refused(engine_env):
    """V-A2-6c / IC-3b: never a coercion at the return (#493a D2)."""
    for f in (K.b2i, K.i2f, K.i2b):
        with pytest.raises(WasmEngineRefusal) as ei:
            engine_map(pd.Series([1, -1]), f, engine=wasm(fallback="raise"))
        assert ei.value.reason == "kernel-not-compilable" and "return" in str(ei.value)


# -------------------------------------------------------------------------------------- closed world
@pytest.mark.parametrize("f,reason", [(K.hypotf, "engine-op-not-admitted"), (K.powb, "engine-op-not-admitted"),
                                      (K.minf, "engine-op-not-admitted"), (K.dictk, "kernel-not-compilable")])
def test_unadmitted_operations_are_refused_named(engine_env, f, reason):
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_map(pd.Series([1.0, 2.0] if f in (K.hypotf, K.minf) else [1, 2]), f, engine=wasm(fallback="raise"))
    assert ei.value.reason == reason


def test_closed_world_control_the_table_bypass(compiler_fault):
    compiler_fault("engine_table_bypass")
    got = engine_map(pd.Series([2, 3]), K.powb, engine=wasm)  # x ** True compiles without the table
    assert got.tolist() == [2, 3]  # the refusal gate above goes RED under the bypass


def test_constants_cross_and_a_raise_is_cpythons(engine_env):
    assert_same_series(*both(pd.Series([3, 4]), K.div, k=2))
    with pytest.raises(ZeroDivisionError) as ei:
        engine_map(pd.Series([3, 4]), K.div, engine=wasm, k=0)
    with pytest.raises(ZeroDivisionError) as eo:
        pd.Series([3, 4]).map(K.div, k=0)
    assert str(ei.value) == str(eo.value)
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_map(pd.Series([3]), K.div, engine=wasm, k=np.int64(2))  # a numpy scalar constant is not exactly int
    assert ei.value.reason == "argument-not-exact"


def test_fuel_is_per_row(engine_env):
    u = wasm(K.spin, fuel=50_000)
    assert_same_series(u(pd.Series([10] * 200)), pd.Series([10] * 200).map(K.spin))
    from pythscribe.runtime import FuelExhausted

    with pytest.raises(FuelExhausted, match="row 2"):
        u(pd.Series([10, 10, 10 ** 7]))


# -------------------------------------------------------------------------------- D-7 / version gates
def test_fallback_covers_compile_refusals_only(engine_env, allow_fallback):
    u = wasm(K.hypotf, fallback="python")
    s = pd.Series([1.0, math.e])
    with pytest.warns(WasmEngineFallbackWarning):
        got = u(s)
    assert_same_series(got, s.map(K.hypotf))
    v = wasm(K.sq, fallback="python")
    with pytest.raises(WasmOutputOverflow):  # a data refusal always raises
        v(pd.Series([3_037_000_500]))


def test_version_gates(engine_env, monkeypatch, allow_fallback):
    """V-A1-8 as routed by RELPREP1 (REVIEW.md coverage policy): outside the range the strict mode raises
    `DataEngineVersionError` naming both versions, and the default runs engine="python" with the warning
    (every entry: test_relprep1_version_route.py)."""
    import inspect
    import re

    from pythscribe.data import engine as E

    if "engine" in inspect.signature(pd.Series.map).parameters:  # pandas' engine protocol (pandas 3.0)
        call = lambda fb: engine_map(pd.Series([1.0]), K.dbl, engine=wasm(fallback=fb))  # noqa: E731
    else:  # the pandas 2.2 floor has the wrapper entry only
        call = lambda fb: wasm(K.dbl, fallback=fb)(pd.Series([1.0]))  # noqa: E731
    assert E.supported_text("pandas") == ">=2.2,<2.3 or >=3.0,<3.1"
    for bad in ("2.3.3", "3.1.0", "2.1.4"):
        monkeypatch.setattr(pd, "__version__", bad)
        with pytest.raises(DataEngineVersionError, match=bad):
            call("raise")
        with pytest.warns(WasmEngineFallbackWarning,
                          match=re.escape(f"unsupported-pandas-version {bad}; supported {E.supported_text('pandas')}")):
            assert call("python").tolist() == [2.0]
        E.udf_for(K.dbl)._fallback_warned.clear()
    monkeypatch.undo()
    E.check_pandas_version(pd)  # the installed pin passes: the gate is conditional, not constant


def test_dataframe_apply_of_a_lambda_is_a_compile_refusal(engine_env):
    """Spine M4 landed `DataFrame.apply(axis=1, engine=wasm)` (tests/pythscribe/data_engine/test_m4_*.py); a lambda
    still has no return annotation for its output lane (R-A1-9's lambda arm: return-lane inference, later): a loud
    compile refusal, never `entry-unregistered` (M3's placeholder) and never a value."""
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_apply_rows(pd.DataFrame({"a": [1]}), lambda r: r["a"], engine=wasm(fallback="raise"))
    assert ei.value.reason == "kernel-not-compilable"


# ------------------------------------------------------------------------- review r1 S3 / S5 (diagnostics)
def test_s3_a_nested_annotated_def_is_not_falsely_source_stale(engine_env):
    """The bind compiles the file with ITS OWN future flags only (`dont_inherit=True`): a kernel with an annotated
    nested def is refused for what it is (the compiler's reason), never `source-stale` (pre-fix: the engine
    module's `from __future__ import annotations` leaked into the recompile and the code objects differed)."""
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_map(pd.Series([1]), K.nested_def, engine=wasm(fallback="raise"))
    assert ei.value.reason != "source-stale", str(ei.value)
    assert "edited since import" not in str(ei.value)


def test_s5_a_compile_refusal_names_the_observed_lane(engine_env):
    """`-> int` over a pandas `Int64` column with NA under `Series.map`: pandas hands the UDF floats, so the lane is
    `float`; the refusal says so (the parameter, its observed lane, the source dtype and the entry)."""
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_map(pd.Series([1, None], dtype="Int64"), K.sq, engine=wasm(fallback="raise"))
    msg = str(ei.value)
    assert ei.value.reason == "kernel-not-compilable"
    assert "`x` is observed as `float`" in msg and "pandas `Int64`" in msg and "Series.map" in msg, msg


# ------------------------------------------------------------------------- review r1 S4 (`and` / `or` rows)
def test_s4_and_or_go_through_their_table_rows(engine_env):
    assert_same_series(*both(pd.Series([0, 3, -2]), K.band))
    assert_same_series(*both(pd.Series([0.0, 0.7, -6.0]), K.bmix))


def test_s4_control_the_and_or_rows_dropped_is_red(compiler_fault):
    """RED as required: with the six `and` / `or` rows removed from the closed world
    (`engine_and_or_rows_dropped`), the same kernels are refused -- so the rows are consulted, not dead."""
    compiler_fault("engine_and_or_rows_dropped")
    for f, s in ((K.band, pd.Series([0, 3])), (K.bmix, pd.Series([0.0, 0.7]))):
        with pytest.raises(WasmEngineRefusal) as ei:
            engine_map(s, f, engine=wasm(fallback="raise"))
        assert ei.value.reason == "engine-op-not-admitted" and (" or " in str(ei.value) or " and " in str(ei.value))
