"""Spine M4 SPOTs (plans/PLAN_spine_M4.md §4/§5): `DataFrame.apply(f, axis=1, engine=wasm)` -- the K2 row kernel --
against the live oracle `df.apply(f, axis=1)` on the SHIPPED path (the release pyths, wasmtime, pandas), with the
paired control of every gate (a runtime mutant through PYTHSCRIBE_TEST_FAULT, or a compiler mutant through the
test-faults pyths) RED.

Covered: the flagship `clean_row`; D-1's rows (V-A2-6 through apply); D-3 b-min on a field (V-A2-5); 3a/3b through
apply; N-4 (V-A2-3's K2 rows, the projection refusals); the in-kernel DICT reader (TO-SF4); the wrapper's entry
derivation (D-M4-8); D-7's fallback on the engine entry (V-A1-7's K2 legs); the cache key (V-A1-5); the row-bound
check (D-M4-2); the R-A2-5c note (V-XU5-2's kernel leg, message-only); V-XU5-3.
"""
from __future__ import annotations

import math
import warnings

import pytest

from conftest import gate_import
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)

pd = gate_import("pandas")
np = gate_import("numpy")

import m4_kernels as K  # noqa: E402
from m3_common import engine_apply_rows, engine_map, pandas_protocol, assert_same_series, compiler_fault, engine_env, outcome  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.data import _engine_present, _engine_probe  # noqa: E402
from pythscribe.decorators import (WasmEngineFallbackWarning, WasmEngineRefusal, WasmInternalError,  # noqa: E402
                                   WasmOutputOverflow)

warnings.filterwarnings("ignore", category=RuntimeWarning)


STRICT = wasm(fallback="raise")  # E3: the compiled path or its refusal, never the default CPython fallback


def both(df, f, **kw):
    if pandas_protocol():
        eng = df.apply(f, axis=1, engine=STRICT, **kw)
    else:  # pandas 2.2 (the floor): the wrapper entry with the same constants (apply passes **kw to `f` on both majors)
        assert not {"args", "raw", "result_type", "by_row"} & set(kw), "an apply option reaches the engine only via engine="
        eng = STRICT(f)(df, **kw)
    ora = df.apply(f, axis=1, **kw)
    assert _engine_probe() and _engine_present()  # V-XU5-3: every M4 end-to-end test
    return eng, ora


def same(df, f, **kw):
    assert_same_series(*both(df, f, **kw))


def refused(df, f, reason, **kw):
    with pytest.raises(WasmEngineRefusal) as ei:
        if pandas_protocol():
            df.apply(f, axis=1, engine=STRICT, **kw)
        else:  # pandas 2.2 (the floor): the wrapper entry, the same constants
            assert not {"args", "raw", "result_type", "by_row"} & set(kw), "an apply option needs engine="
            STRICT(f)(df, **kw)
    assert ei.value.reason == reason, (ei.value.reason, str(ei.value))
    return ei.value


def MIXED():
    df = pd.DataFrame({"sku": ["a", "b", "c", "d"], "price": [2.5, np.nan, 4.0, -1.0],
                       "qty": pd.Series([3, 2, None, 5], dtype=object)})
    df.index = ["w", "x", "y", "z"]
    return df


# --------------------------------------------------------------------------------------------- the flagship
def test_the_flagship_clean_row_equals_engine_python(engine_env):
    df = MIXED()
    eng, ora = both(df, K.clean_row)
    assert_same_series(eng, ora)
    assert eng.tolist()[0] == 7.5 and all(math.isnan(v) for v in eng.tolist()[1:])
    from pythscribe.data import engine as E

    u = E.udf_for(K.clean_row, fallback="raise")  # (the STRICT UDF `both` ran)
    assert u.batch_crossings >= 1 and u.last_batch_meta  # one crossing per batch (V-A2-7)


def test_one_crossing_per_batch_and_per_row_counts_n(engine_env, monkeypatch):
    from pythscribe.data import engine as E

    df = pd.DataFrame({"a": list(range(50)), "b": list(range(50))})
    u = E.udf_for(K.isum, fallback="raise")  # (the STRICT UDF `same` runs)
    before = u.batch_crossings
    same(df, K.isum)
    assert u.batch_crossings - before == 1
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "per_row_engine")  # control: a per-row engine registers N
    before = u.batch_crossings
    engine_apply_rows(df, K.isum, engine=STRICT)
    assert u.batch_crossings - before == 50


def test_constants_bind_as_batch_constants(engine_env):
    df = pd.DataFrame({"a": [1, 5, 2], "b": [0, 0, 0]})
    same(df, K.gt_k, args=(3,))
    same(df, K.scaled, k=3)
    same(df, K.scaled)  # the default
    with pytest.raises(WasmEngineRefusal) as ei:  # E-A: a numpy constant is not exactly an int
        df.apply(K.gt_k, axis=1, engine=wasm, args=(np.int64(3),))
    assert ei.value.reason == "argument-not-exact"


def test_a_kernel_reading_no_field_maps_every_row(engine_env):
    same(pd.DataFrame({"a": [1, 2, 3]}), K.one)


# --------------------------------------------------------------------------------------------- D-1 (V-A2-6)
def test_d1_admitted_cells_equal_the_oracle(engine_env):
    same(pd.DataFrame({"a": pd.Series([1, 2], dtype="int8"), "b": [3, 4]}), K.isum)  # int8 under int64
    same(pd.DataFrame({"a": pd.Series([1.5, 2.0], dtype="float32"), "b": [3.0, 4.0]}), K.total)  # float32 under float64
    # OQ1 (a): int64 under float64 -- the row field is pandas' np.float64, rounded past 2**53 as pandas rounds it
    same(pd.DataFrame({"a": [2 ** 53 + 1], "b": [1.0]}), K.total)
    same(pd.DataFrame({"a": [1, 2], "b": [True, False]}), K.isum)  # {int64, bool}: object rows
    same(pd.DataFrame({"a": pd.array([1, 2], dtype="Int8"), "b": pd.array([3, None], dtype="Int64")}), K.opt_ret)


@pytest.mark.parametrize("df,reason,col", [
    (lambda: pd.DataFrame({"a": pd.Series([1], dtype="int8"), "b": pd.Series([2], dtype="int8")}), "row-dtype-not-admitted", None),
    (lambda: pd.DataFrame({"a": pd.Series([1.0], dtype="float32"), "b": pd.Series([2.0], dtype="float32")}), "row-dtype-not-admitted", None),
    (lambda: pd.DataFrame({"a": pd.array([1], dtype="Int64"), "b": pd.array([1.5], dtype="Float64")}), "row-conversion-not-exact", "a"),
    (lambda: pd.DataFrame({"a": [True, True], "b": [True, False]}), "row-dtype-not-admitted", None),  # bool C (r1 B2)
    (lambda: pd.DataFrame({"a": [1.5, np.nan], "b": pd.array([1.0, 2.0], dtype="Float64")}), "row-conversion-not-exact", "a"),
])
def test_d1_refused_cells_are_named(engine_env, df, reason, col):
    f = K.isum if reason != "row-conversion-not-exact" or col != "a" else K.isum
    e = refused(df(), f, reason)
    if col is not None:
        assert e.column == col


def test_d1_float64_real_nan_splits_by_the_row_dtype(engine_env):
    real_nan = pd.arrays.FloatingArray(np.array([1.5, np.nan]), np.array([False, False]))
    # C = Float64: the real NaN is re-canonicalised to pd.NA -> math.isnan raises TypeError, as the oracle does
    df = pd.DataFrame({"x": real_nan, "y": pd.array([1.0, 2.0], dtype="Float64")})
    eng, ora = outcome(lambda: engine_apply_rows(df, K.kind_x, engine=wasm)), outcome(lambda: df.apply(K.kind_x, axis=1))
    assert eng[0] == ora[0] == "raise" and type(eng[1]) is type(ora[1]) is TypeError, (eng, ora)
    # C = object: the real NaN stays a float nan VALUE -> 1, as the oracle gives
    df2 = pd.DataFrame({"x": real_nan, "s": ["a", "b"]})
    same(df2, K.kind_x)


def test_d1_mask_only_control_is_red(engine_env, monkeypatch):
    """Control (V-A2-6 `mask-only`): the real NaN kept as a value under C = Float64 -> `1` where the oracle raises."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "k2_mask_only")
    real_nan = pd.arrays.FloatingArray(np.array([1.5, np.nan]), np.array([False, False]))
    df = pd.DataFrame({"x": real_nan, "y": pd.array([1.0, 2.0], dtype="Float64")})
    assert engine_apply_rows(df, K.kind_x, engine=wasm).tolist() == [0, 1]  # the oracle raises TypeError: RED


def test_d1_per_column_kind_control_is_red(engine_env, monkeypatch):
    """Control (V-A2-6 `per-column-kind`): the missing kind taken from the column (nan) instead of C (pd.NA)."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "per_column_kind")
    df = pd.DataFrame({"x": pd.array([1.5, None], dtype="Float64"), "y": pd.array([1.0, 2.0], dtype="Float64")})
    assert engine_apply_rows(df, K.kind_x, engine=wasm).tolist() == [0, 1]  # the oracle raises TypeError: RED


def test_d1_bool_complement_is_refused(engine_env):
    df = pd.DataFrame({"f": [True, False], "n": [1, 2], "s": ["x", "y"]})
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_apply_rows(df, K.bool_invert, engine=STRICT)
    assert ei.value.reason == "engine-op-not-admitted"


# ------------------------------------------------------------------------------------ D-3 / 3a / 3b (V-A2-5)
def test_v_a2_5_observation_cells_through_apply(engine_env):
    same(pd.DataFrame({"x": [1.5, np.nan], "y": [1.0, 2.0]}), K.kind_x)                       # float64 NaN value
    same(pd.DataFrame({"x": pd.Series([1.5, None], dtype=object), "s": ["a", "b"]}), K.kind_x)   # object None
    same(pd.DataFrame({"x": [1.5, np.nan], "s": ["a", "b"]}), K.kind_ne)                       # the x != x probe
    # Float64 [1.5, NA] via apply: math.isnan(NA) raises TypeError in both (D-3 b-min)
    df = pd.DataFrame({"x": pd.array([1.5, None], dtype="Float64"), "y": pd.array([1.0, 2.0], dtype="Float64")})
    eng, ora = outcome(lambda: engine_apply_rows(df, K.kind_x, engine=wasm)), outcome(lambda: df.apply(K.kind_x, axis=1))
    assert type(eng[1]) is type(ora[1]) is TypeError, (eng, ora)


def test_d3_an_na_operation_is_a_refusal_naming_the_row(engine_env):
    df = pd.DataFrame({"x": pd.array([1.5, None], dtype="Float64"), "y": pd.array([1.0, 2.0], dtype="Float64")},
                      index=["p", "q"])
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_apply_rows(df, K.na_add, engine=wasm)
    assert ei.value.reason == "na-operation" and ei.value.row == 1 and ei.value.index_label == "q"


def test_3b_nan_to_null_control_is_red(engine_env, monkeypatch):
    df = pd.DataFrame({"x": [1.5, np.nan], "y": [1.0, 2.0]})
    assert engine_apply_rows(df, K.kind_x, engine=wasm).tolist() == [0, 1]
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "nan_to_null")
    assert engine_apply_rows(df, K.kind_x, engine=wasm).tolist() == [0, 2]  # the oracle gives 1: RED


def test_3a_overflow_names_the_row_and_its_in_range_twin_does_not(engine_env):
    with pytest.raises(WasmOutputOverflow) as ei:
        engine_apply_rows(pd.DataFrame({"a": [3, 3_037_000_500]}, index=["p", "q"]), K.sq_row, engine=wasm)
    assert ei.value.row == 1 and ei.value.index_label == "q"
    same(pd.DataFrame({"a": [3, 3_037_000_499]}, index=["p", "q"]), K.sq_row)


def test_raises_are_cpythons_own_with_the_r_a2_5c_note(engine_env):
    from pythscribe.data import engine as E

    df = pd.DataFrame({"a": [1, 9]})
    with pytest.raises(ValueError) as eo:
        df.apply(K.raiser, axis=1)
    with pytest.raises(ValueError) as ei:
        engine_apply_rows(df, K.raiser, engine=wasm)
    assert str(ei.value) == str(eo.value)
    notes = getattr(ei.value, "__notes__", [])
    assert any("row field 'a'" in n and "pandas' own engine=\"python\" run of this row" in n for n in notes), notes  # message-only, every unproven field
    assert E.udf_for(K.raiser).last_field_reports
    with pytest.raises(ZeroDivisionError):
        engine_apply_rows(pd.DataFrame({"a": [1, 2], "b": [1, 0], "s": ["x", "y"]}), K.div_row, engine=wasm)


def test_optional_returns_and_the_assembler_control(engine_env, monkeypatch):
    same(pd.DataFrame({"a": [-1, 5]}), K.opt_ret)          # float64 [nan, 5.0] (Series(dict) inference)
    same(pd.DataFrame({"a": [-1, -2]}), K.opt_ret)         # all None -> object
    same(pd.DataFrame({"f": [True, False, True], "n": [1, 2, -1], "s": list("xyz")}), K.bool_row)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "k2_always_fast_path")
    assert engine_apply_rows(pd.DataFrame({"a": [-1, 5]}), K.opt_ret, engine=wasm).dtype == "int64"  # oracle float64: RED


# ------------------------------------------------------------------------------------------------- N-4
@pytest.mark.parametrize("f,reason", [(K.attr_name, "row-attribute-collision"), (K.attr_size, "row-attribute-collision"),
                                      (K.escapes, "row-access-not-projected"), (K.iterates, "row-access-not-projected"),
                                      (K.stores, "row-access-not-projected")])
def test_n4_non_projection_reads_are_refused_at_compile_time(engine_env, f, reason):
    refused(pd.DataFrame({"a": [1, 2], "name": [5, 6]}), f, reason)


def test_n4_a_dynamic_key_is_refused(engine_env):
    refused(pd.DataFrame({"a": [1, 2]}), K.dyn_key, "row-access-not-projected", args=("a",))


def test_n4_labels(engine_env):
    same(pd.DataFrame({0: [1, 2], 1: [3, 4]}), K.int_key)                                       # an int label
    refused(pd.DataFrame({"0": [1, 2]}), K.int_key, "column-not-a-label")                       # row[0] on "0"
    refused(pd.DataFrame([[1, 2]], columns=["a", "a"]), K.isum, "duplicate-column-label")       # r2 SF7
    # projection keeps unread object / timestamp columns out; a READ timestamp is refused (D-5)
    same(pd.DataFrame({"a": [1, 2], "b": [3, 4], "t": pd.to_datetime(["2020-01-01", "2021-01-01"]),
                       "o": pd.Series([{"k": 1}, None], dtype=object)}), K.isum)
    refused(pd.DataFrame({"a": pd.to_datetime(["2020-01-01"]), "b": [1]}), K.isum, "timestamp-read")


def test_n4_attribute_mutant_is_red(compiler_fault, monkeypatch):
    """Control: the pandas.Series attribute list skipped in the compiler AND the host's live decision skipped --
    `row.name` compiles as the COLUMN `name` (5, 6) where the oracle reads the index label (0, 1): a silent wrong
    value, RED. With the compiler's list skipped alone, the host still refuses it (the live class has `name`)."""
    compiler_fault("engine_row_attr_unchecked")
    df = pd.DataFrame({"a": [1, 2], "name": [5, 6]})
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_apply_rows(df, K.attr_name, engine=wasm(fallback="raise"))
    assert ei.value.reason == "row-attribute-collision"
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "row_attr_host_unchecked")
    assert engine_apply_rows(df, K.attr_name, engine=wasm).tolist() == [5, 6]
    assert df.apply(K.attr_name, axis=1).tolist() == [0, 1]


# --------------------------------------------------------------------------------------- DICT (TO-SF4)
def test_category_fields_read_the_dictionary(engine_env):
    same(pd.DataFrame({"c": pd.Series([1.0, 2.0, None], dtype="category"), "s": list("xyz")}), K.pick)
    same(pd.DataFrame({"c": pd.Series([1, 2, 1], dtype="category"), "s": list("xyz")}), K.pick_int)
    # an int category with a missing row: the oracle hands a float nan into an int field -> no model, refused
    e = refused(pd.DataFrame({"c": pd.Series([1, None, 1], dtype="category"), "s": list("xyz")}), K.pick_int,
                "binding-not-modelled")
    assert e.column == "c"


def _dict_call(fault_env=None):
    """A DICT field whose VALID code 1 reaches a NULL dictionary value (pandas categories are never null; an Arrow
    dictionary can be), driven through the shipped batch call."""
    from pythscribe.data import _batch, engine as E, layout as L
    from pythscribe.data._normalize import NormalizedColumn, pack_bits

    u = E.udf_for(K.pick)
    params = ['row["c"]: float']
    k = u.kernel_k2(params, "test-dict-null")
    # the dictionary: values [1.5, 4.0], slot 1 NULL (validity bit 0) while its data still holds 4.0
    dvals = NormalizedColumn("d", L.FLOAT64, L.NONE_POSSIBLE, 2, 1, np.array([1.5, 4.0]).tobytes(), pack_bits([True, False]))
    codes = np.array([0, 1], dtype=np.int32).tobytes()
    col = NormalizedColumn("c", L.DICT, L.AS_NAN_FLOAT, 2, 0, codes, None, None, dvals)
    res = _batch.run_batch(k.server, k.batch, [col], [])
    return np.frombuffer(res.data, dtype="<f8", count=2).tolist()


def test_to_sf4_a_null_dictionary_value_is_missing_and_its_mutant_is_red(engine_env, compiler_fault):
    v = _dict_call()
    assert v[0] == 2.25 and math.isnan(v[1])  # the null dictionary slot is the missing row (nan * 1.5 = nan)
    compiler_fault("engine_dict_null_value_ignored")
    from pythscribe.data import engine as E

    E._PROJ.clear()
    v = _dict_call()
    assert v == [2.25, 6.0]  # the mutant reads the slot's 4.0: RED


def test_two_slot_equality_and_its_left_only_mutant(engine_env, compiler_fault):
    df = pd.DataFrame({"a": pd.Series([1, None, None, 2], dtype=object), "b": pd.Series([1, None, 3, None], dtype=object),
                       "s": list("wxyz")})
    same(df, K.both_eq)
    same(df, K.both_ne)
    # (1, NA): the oracle's `1 == NA` is NA; a comparison on an NA slot is a refusal (D-3), on EITHER side
    na = pd.DataFrame({"a": pd.Series([1, None], dtype=object), "b": pd.array([None, 1], dtype="Int64"), "s": ["x", "y"]})
    assert na.apply(K.both_eq, axis=1).tolist()[0] is pd.NA
    with pytest.raises(WasmEngineRefusal) as ei:
        engine_apply_rows(na, K.both_eq, engine=wasm)
    assert ei.value.reason == "na-operation" and ei.value.row == 0
    compiler_fault("engine_two_slot_left_only")
    assert engine_apply_rows(na, K.both_eq, engine=wasm).tolist() == [False, False]  # a value where NA is due: RED


# ----------------------------------------------------------------------------- the wrapper (D-M4-8)
def test_the_wrapper_routes_a_dataframe_to_the_row_kernel(engine_env):
    df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    assert_same_series(wasm(K.isum)(df), df.apply(K.isum, axis=1))
    assert_same_series(wasm(K.gt_k)(df, 1), df.apply(lambda r: K.gt_k(r, 1), axis=1))


@pytest.mark.parametrize("fallback", [None, "python"])
def test_entry_unregistered_whatever_the_opt_in(engine_env, fallback):
    df = pd.DataFrame({"a": [1.5, 2.0]})
    for call in (lambda: wasm(K.elementwise, fallback=fallback)(df),          # a K1 kernel handed a DataFrame
                 lambda: wasm(K.isum, fallback=fallback)(df["a"]),            # a K2 kernel handed a Series
                 lambda: wasm(K.isum, fallback=fallback)(np.array([1.0])),    # an ndarray
                 lambda: df.apply(wasm(K.isum, fallback=fallback), axis=1)):  # per-row: a K2 wrapper handed a row Series
        with pytest.raises(WasmEngineRefusal) as ei:
            call()
        assert ei.value.reason == "entry-unregistered", str(ei.value)


def test_a_polars_dataframe_is_entry_unregistered_naming_the_workaround(engine_env):
    pl = gate_import("polars")
    with pytest.raises(WasmEngineRefusal) as ei:
        wasm(K.isum)(pl.DataFrame({"a": [1], "b": [2]}))
    assert ei.value.reason == "entry-unregistered" and "to_pandas()" in str(ei.value) and "map_batches" in str(ei.value)


def test_registry_open_control_is_red(engine_env, monkeypatch):
    """Control (V-GW-1 (c) `registry-open`): an unclassified call defaults to an entry -- a K1 kernel handed a
    DataFrame is run as a row kernel (its projection refused) instead of `entry-unregistered`."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "registry_open")
    with pytest.raises(WasmEngineRefusal) as ei:
        wasm(K.elementwise, fallback="raise")(pd.DataFrame({"a": [1.5]}))
    assert ei.value.reason != "entry-unregistered"


# ---------------------------------------------------------------------- D-7 on the engine entry (V-A1-7)
def test_fallback_covers_compile_and_admission_on_the_engine_entry(engine_env, allow_fallback):
    df = pd.DataFrame({"a": [1, 5], "b": [2, 0]})
    with pytest.warns(WasmEngineFallbackWarning):  # a compile refusal (row.name): pandas' own result
        got = engine_apply_rows(df, K.attr_name, engine=wasm(fallback="python"))
    assert_same_series(got, df.apply(K.attr_name, axis=1))
    with pytest.warns(WasmEngineFallbackWarning):  # axis=0
        got = df.apply(K.colsum, axis=0, engine=wasm(fallback="python"))
    assert_same_series(got, df.apply(K.colsum, axis=0))
    with pytest.warns(WasmEngineFallbackWarning):  # raw=True
        got = df.apply(K.rawsum, axis=1, raw=True, engine=wasm(fallback="python"))
    assert_same_series(got, df.apply(K.rawsum, axis=1, raw=True))
    for kw, reason in (({"axis": 0}, "apply-axis-not-rows"), ({"axis": 1, "raw": True}, "apply-raw")):
        with pytest.raises(WasmEngineRefusal) as ei:  # fallback="raise": loud (E3: the default falls back)
            df.apply(K.colsum, engine=STRICT, **kw)
        assert ei.value.reason == reason


def test_fallback_carries_the_constants_and_never_covers_a_data_refusal(engine_env, allow_fallback, monkeypatch):
    df = pd.DataFrame({"a": [1, 5, 2], "b": [4, 2, 0]})
    w2 = lambda r, k: int(r["a"] > k)  # noqa: E731 -- compile-refused (a lambda: no return lane)
    with pytest.warns(WasmEngineFallbackWarning) as rec:
        got = df.apply(w2, axis=1, args=(3,), engine=wasm)
    assert_same_series(got, df.apply(lambda r: int(r["a"] > 3), axis=1))
    assert sum(issubclass(r.category, WasmEngineFallbackWarning) for r in rec) == 1  # one per (kernel, reason)
    # E3 r3 B3: a `WasmUdf` handed to the engine entry replays as pandas calls it -- `u(row, 3)`, the wrapper handed a
    # row Series, which is `entry-unregistered` on engine="python" too (`test_s1_a_lambda_row_kernel_...` pins it)
    u = wasm(lambda r, k: int(r["a"] > k), fallback="python")
    want = outcome(lambda: df.apply(u, axis=1, args=(3,)))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", WasmEngineFallbackWarning)
        got = outcome(lambda: df.apply(u, axis=1, args=(3,), engine=wasm))
    assert got[0] == want[0] == "raise" and getattr(got[1], "reason", None) == want[1].reason == "entry-unregistered"
    with pytest.raises(WasmOutputOverflow):  # a data refusal always raises
        engine_apply_rows(pd.DataFrame({"a": [3, 3_037_000_500]}), K.sq_row, engine=wasm(fallback="python"))
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "k2_fallback_drops_constants")
    w3 = lambda r, k: int(r["a"] > k)  # noqa: E731 -- a fresh kernel: its first fallback warns (once per reason)
    with pytest.warns(WasmEngineFallbackWarning):
        out = outcome(lambda: df.apply(w3, axis=1, args=(3,), engine=wasm))
    assert out[0] == "raise" or out[1].tolist() != [0, 1, 0]  # the constants dropped: RED (TypeError or a value)


# --------------------------------------------------------------------------- the cache key (V-A1-5)
def test_v_a1_5_the_cache_key_separates_schemas(engine_env, tmp_path, monkeypatch):
    from pythscribe.data import engine as E

    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache("fresh")))
    E._PROJ.clear()
    u = E.udf_for(K.half, fallback="raise")  # (the STRICT UDF `same` runs)
    c0 = u.compiles
    i64 = pd.DataFrame({"a": [3, 4]})
    f64 = pd.DataFrame({"a": [3.0, 4.5]})
    same(i64, K.half)
    same(f64, K.half)
    assert u.compiles - c0 == 2
    same(i64, K.half)
    same(f64, K.half)
    assert u.compiles - c0 == 2  # a repeat: 0 compiles


def test_v_a1_5_key_without_schema_control_is_red(engine_env, tmp_path, monkeypatch):
    from pythscribe.data import engine as E

    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache("mutant")))
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "k2_key_without_schema")
    E._UDFS.clear()
    i64 = pd.DataFrame({"a": [3, 4]})
    f64 = pd.DataFrame({"a": [3.0, 4.5]})
    engine_apply_rows(i64, K.half, engine=wasm)
    E._UDFS.clear()  # a fresh UDF object: only the (mutated) disk key separates the schemas
    out = outcome(lambda: engine_apply_rows(f64, K.half, engine=wasm))
    # the int-specialised module is reused for the float frame: refused by the row-bound check, or a wrong value
    assert out[0] == "raise" or out[1].tolist() != f64.apply(K.half, axis=1).tolist()


def test_the_row_bound_check_and_its_control(engine_env, monkeypatch):
    """D-M4-2: a module whose row fields are not the fields read is refused (never run on the wrong columns);
    control `k2_row_unchecked` runs it."""
    from pythscribe.data import engine as E

    df = pd.DataFrame({"a": [1, 2], "b": [10, 20]})
    other = E.udf_for(K.isum)
    engine_apply_rows(df, K.isum, engine=wasm)
    wrong = next(iter(other._bytes.values()))[2]  # the isum module: fields a, b
    u = E.udf_for(K.total)
    monkeypatch.setattr(E.WasmUdf, "_engine_artifact", lambda self, params, rec=None: wrong)
    with pytest.raises(WasmInternalError):
        engine_apply_rows(pd.DataFrame({"a": [1.5], "b": [2], "s": ["x"]}), K.total, engine=wasm)
    u._kernels.clear()
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "k2_row_unchecked")
    out = outcome(lambda: engine_apply_rows(pd.DataFrame({"a": [1.5], "b": [2], "s": ["x"]}), K.total, engine=wasm))
    assert out[0] == "raise" or out[1].tolist() != [5.0]  # run on the wrong module: RED


def test_a_row_kernel_pickles_with_its_engine_modules(engine_env):
    """The user decision 2026-10-19 (M3's pickle contract) holds for K2: the source + the bound engine-module bytes
    travel; the unpickled wrapper maps the frame with 0 compiles and equals the oracle."""
    import pickle

    from pythscribe.data import engine as E

    df = MIXED()
    u = wasm(K.clean_row)
    first = u(df)
    blob = pickle.dumps(u)
    E._UDFS.clear()
    v = pickle.loads(blob)
    assert v is not u and v.compiles == 0
    assert_same_series(v(df), first)
    assert v.compiles == 0  # the shipped bytes were reused (same compiler identity)
    assert_same_series(v(df), df.apply(K.clean_row, axis=1))


# ------------------------------------------------------------------- the M4 review fold (r1 S1, S2, N-2)
import m4_fold_kernels as KF  # noqa: E402


def _call(fn):
    """(outcome, value-or-exception, the number of WasmEngineFallbackWarnings)."""
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        try:
            out = ("value", fn())
        except Exception as e:  # noqa: BLE001
            out = ("raise", e)
    return out + (sum(isinstance(x.message, WasmEngineFallbackWarning) for x in w),)


def _int_frame():
    return pd.DataFrame({"a": [1, 5, 2], "b": [4, 2, 0]})


def test_s1_a_lambda_called_attribute_is_never_vectorized(engine_env):
    """Review r1 S1 repro A (T13): a lambda's kind used to default OPEN (`_unit()` refused it IC-3b before the
    projection, the refusal was swallowed, the K1 vectorize oracle ran): a DataFrame `[[1, 3], [3, 2], [2, 0]]`
    where CPython raises AttributeError. Now the lambda is located and projected; `r.bit_length()` is
    `role-undetermined`, so the K1 compile refusal stands, RAISED, with no fallback (no oracle is known)."""
    df = _int_frame()
    with pytest.raises(AttributeError):
        df.apply(lambda r: r.bit_length(), axis=1)  # the oracle
    for frame, f in ((df, lambda r: r.bit_length()),
                     (pd.DataFrame({"a": [1.5, 2.0], "b": [3.0, 0.5]}), lambda r: r.is_integer())):
        kind, got, warns = _call(lambda: frame.apply(wasm(f, fallback="python"), axis=1))
        assert kind == "raise" and isinstance(got, WasmEngineRefusal), (kind, got)
        assert got.reason == "kernel-not-compilable" and "kind is undetermined" in str(got), str(got)
        assert warns == 0
        kind, got, _ = _call(lambda: wasm(f, fallback="python")(frame))  # the frame arm: no entry either
        assert kind == "raise" and getattr(got, "reason", None) == "role-undetermined", (kind, got)


def test_s1_a_lambda_row_kernel_gets_the_wrapper_fallback_like_its_def_twin(engine_env, allow_fallback):
    """Review r1 S1 repro B: `wasm(lambda r: r["a"] * 2, fallback="python")(df)` raised `kernel-not-compilable` with
    0 warnings (the kind query refused the lambda); its `def` twin got `df.apply(g, axis=1)` + 1 warning. Now both
    are K2 (R-A1-3 holds for lambdas as for defs): the lambda's compile refusal (IC-3b) is covered by D-7."""
    df = _int_frame()
    oracle = df.apply(KF.times2, axis=1)
    for g in (KF.times2, lambda r: r["a"] * 2):
        kind, got, warns = _call(lambda: wasm(g, fallback="python")(df))
        assert kind == "value" and warns == 1, (kind, got, warns)
        assert_same_series(got, oracle)
    # ... and a K2 LAMBDA handed a Series is `entry-unregistered` whatever the opt-in (R-A1-3 r16), as the def is
    for fb in (None, "python"):
        kind, got, _ = _call(lambda: wasm(lambda r: r["a"] + 1, fallback=fb)(df["a"]))
        assert kind == "raise" and getattr(got, "reason", None) == "entry-unregistered", (fb, kind, got)
    # V-A1-7's `W2` (a lambda) in the no-engine form: the ruled `entry-unregistered` (was a TypeError by accident)
    kind, got, _ = _call(lambda: df.apply(wasm(lambda r, k: r["a"] * k, fallback="python"), axis=1, args=(3,)))
    assert kind == "raise" and getattr(got, "reason", None) == "entry-unregistered", (kind, got)
    # ... and its engine form carries the constant (the leg's intent)
    kind, got, warns = _call(lambda: df.apply(KF.times_k, axis=1, args=(3,), engine=wasm(fallback="python")))
    assert kind == "value" and got.tolist() == df.apply(KF.times_k, axis=1, args=(3,)).tolist(), (kind, got)


def test_s1_kind_default_open_control_is_red(engine_env, allow_fallback, monkeypatch):
    """Control (T13 RED): `kind_default_open` restores the pre-fix kind reader -- repro A vectorizes again (the
    DataFrame the review measured) and repro B raises with 0 warnings."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "kind_default_open")
    df = _int_frame()
    kind, got, warns = _call(lambda: df.apply(wasm(lambda r: r.bit_length(), fallback="python"), axis=1))
    # (E3: the per-row fallback warns once per (kernel, reason), not per row)
    assert kind == "value" and got.values.tolist() == [[1, 3], [3, 2], [2, 0]] and warns == 1, (kind, got)
    kind, got, warns = _call(lambda: wasm(lambda r: r["a"] * 2, fallback="python")(df))
    assert kind == "raise" and getattr(got, "reason", None) == "kernel-not-compilable" and warns == 0


def _sourceless():
    ns: dict = {}
    exec("def dbl(x):\n    return x * 2\n", ns)  # noqa: S102 -- the sourceless function under test
    return ns["dbl"]


def test_s1_an_unreadable_kernel_kind_is_refused_never_defaulted(engine_env, allow_fallback):
    """R-A1-11 fail-closed: a function with no locatable source (an `exec` string; `wasm()` itself refuses it
    statically, so the wrapper is `udf_for`'s, the object `s.map(f, engine=wasm)` builds) has an UNDETERMINED kind.
    The WRAPPER handed a Series raises its K1 compile refusal (no fallback: which oracle applies is what cannot be
    read), handed a DataFrame it is `role-undetermined`. On pandas' `Series.map` ENGINE entry the oracle is pandas'
    own `s.map` whatever the kind, so D-7 still covers the compile refusal there (M3, unchanged)."""
    from pythscribe.data import engine as E

    dbl, df = _sourceless(), _int_frame()
    kind, got, warns = _call(lambda: E.udf_for(dbl, fallback="python")(df["a"]))
    assert kind == "raise" and got.reason == "kernel-not-compilable" and "kind is undetermined" in str(got), got
    assert warns == 0
    kind, got, _ = _call(lambda: E.udf_for(dbl, fallback="python")(df))
    assert kind == "raise" and got.reason == "role-undetermined", (kind, got)
    kind, got, warns = _call(lambda: engine_map(df["a"], dbl, engine=wasm(fallback="python")))
    assert kind == "value" and got.tolist() == [2, 10, 4] and warns == 1, (kind, got, warns)


def test_s1_unreadable_kind_control_is_red(engine_env, allow_fallback, monkeypatch):
    """Control: under `kind_default_open` the sourceless wrapper's undetermined kind defaults to `udf.series` again
    (its fallback vectorizes: a value where the fixed path raises)."""
    from pythscribe.data import engine as E

    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "kind_default_open")
    kind, got, warns = _call(lambda: E.udf_for(_sourceless(), fallback="python")(_int_frame()["a"]))
    assert kind == "value" and got.tolist() == [2, 10, 4] and warns == 1, (kind, got)


def test_n2_a_k1_scalar_method_keeps_its_k1_compile_refusal(engine_env):
    """Review r1 N-2 (folded into S1): `def f(x) -> int: return x.bit_length()` handed a Series reported
    `entry-unregistered` ("a row kernel reads a DataFrame's rows") -- the projection read `x.bit_length` as a K2
    field. A called attribute is `role-undetermined` now, so its own K1 compile refusal is the answer."""
    s = _int_frame()["a"]
    for fb in (None, "python"):
        kind, got, warns = _call(lambda: wasm(KF.bitlen, fallback=fb)(s))
        assert kind == "raise" and got.reason == "kernel-not-compilable", (fb, kind, got)
        assert "bit_length" in str(got) and warns == 0


def test_n2_called_attribute_as_field_control_is_red(engine_env, compiler_fault):
    """Control (compiler mutant `engine_row_call_as_field`): the called attribute read as the row field again ->
    the misleading `entry-unregistered` returns (RED)."""
    compiler_fault("engine_row_call_as_field")
    kind, got, _ = _call(lambda: wasm(KF.bitlen)(_int_frame()["a"]))
    assert kind == "raise" and got.reason == "entry-unregistered", (kind, got)


def test_s2_an_alias_in_an_unprojected_form_is_refused_by_the_projection(engine_env):
    """Review r1 S2: `n = row["a"]; return {n: 1}[n]` (a module constant `n = 10` beside it) is refused by the
    PROJECTION (`row-access-not-projected`, naming the alias) -- not left unbound for the op table; the walked twin
    equals the oracle."""
    df = _int_frame()
    e = refused(df, KF.alias_in_tuple, "row-access-not-projected")
    assert "`n` (the field" in str(e), str(e)
    same(df, KF.alias_walked)


def test_s2_alias_unchecked_control_is_red(engine_env, compiler_fault):
    """Control (compiler mutant `engine_alias_unchecked`: the closing walk's alias arm dropped): the projection
    passes with `n` unbound, so the refusal is no longer the projection's (RED)."""
    compiler_fault("engine_alias_unchecked")
    # STRICT (E3): under the default the mutant's later compile refusal ran silently on the CPython oracle, which the
    # conftest guard rejects; the strict UDF shows WHICH refusal the mutant reaches -- no longer the projection's
    kind, got, _ = _call(lambda: engine_apply_rows(_int_frame(), KF.alias_in_tuple, engine=STRICT))
    assert kind == "raise" and isinstance(got, WasmEngineRefusal), (kind, got)
    assert got.reason != "row-access-not-projected", (kind, got)


def test_s1_lambdas_are_located_by_their_columns(engine_env, allow_fallback, monkeypatch):
    """R-A1-9 for the kind reader: two lambdas on one line are told apart by `co_positions` (one K2, one K1), and a
    closure lambda is classified from its bound text (its compile is refused: the D-7 fallback covers it). Control:
    under `kind_default_open` (the pre-fix reader) none of them is classified."""
    from pythscribe.data import engine as E

    df = _int_frame()
    assert E.udf_for(KF.row_l).kernel_kind() == "K2"
    assert E.udf_for(KF.elem_l).kernel_kind() == "K1"
    kind, got, warns = _call(lambda: wasm(KF.closure_lambda(3), fallback="python")(df))
    assert kind == "value" and got.tolist() == [4, 8, 5] and warns == 1, (kind, got, warns)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "kind_default_open")
    E._UDFS.clear()
    for f in (KF.row_l, KF.elem_l):
        with pytest.raises(WasmEngineRefusal):
            E.udf_for(f).kernel_kind()
