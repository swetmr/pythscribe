"""Spine M3 EXIT item 1 (plans/PLAN_spine_M3.md §4): `s.map(f, engine=wasm)` and `pl.col("x").map_batches(wasm(f))`
equal the live oracle (`s.map(f)` / `map_elements`) on the V-A2-5 / V-A2-9 property tests -- value, per-element
Python type and dtype, or the same exception type (a pd.NA operation the oracle raises on is the engine's named
refusal, D-3) -- over >= 500 generated columns per entry point, plus the assembler PBT (V-A2-9) against
`Series.map(lambda i: vals[i])`. Count gates keep each property non-vacuous (the engine must actually run).

Paired controls: the NaN->null, kind-dropped, always-fast-path and generic-None mutants are each RED on a pinned
`@example` (test_m3_spots.py runs the same mutants as SPOTs).
"""
from __future__ import annotations

import math
import warnings
from collections import Counter

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from conftest import gate_import

pd = gate_import("pandas")
np = gate_import("numpy")

import m3_kernels as K  # noqa: E402
from m3_common import assert_same_series, engine_env, outcome  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.decorators import WasmEngineRefusal, WasmOutputOverflow  # noqa: E402

warnings.filterwarnings("ignore", category=RuntimeWarning)
PBT = settings(max_examples=500, derandomize=True, deadline=None,
               suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture,
                                      HealthCheck.filter_too_much])

NUMERIC = ["int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "float32", "float64", "bool"]
MASKED = ["Int64", "Int32", "Float64", "boolean"]
OBJECT = ["object-float", "object-int", "object-bool"]
# (UDF, the source dtypes whose observed lane it compiles for)
UDFS = [
    (K.kind, NUMERIC[:9] + ["Int64", "Int32", "Float64", "object-float", "object-int"]),
    (K.kind_ne, NUMERIC + MASKED + OBJECT),
    (K.scale, NUMERIC[:9] + ["Int64", "Int32", "Float64", "object-float", "object-int"]),
    (K.bcode, ["bool", "boolean", "object-bool"]),
    (K.trunc, ["float32", "float64", "Float64", "int64", "int32"]),
    (K.g, ["int8", "int64", "uint16"]),  # (Int64 with an NA is observed as float under map: `-> int` refuses, IC-3b)
    (K.pos, ["float64", "float32", "int64", "Float64", "object-float"]),
]
EDGE_F = [0.0, -0.0, 1.5, -2.25, 1e300, -1e300, math.inf, -math.inf, 0.1, 2.0 ** 53, 7.0]


@st.composite
def column(draw, dtype):
    n = draw(st.integers(1, 12))
    if dtype == "bool" or dtype in ("boolean", "object-bool"):
        vals = draw(st.lists(st.booleans(), min_size=n, max_size=n))
    elif dtype.startswith(("float", "Float", "object-float")):
        vals = draw(st.lists(st.one_of(st.sampled_from(EDGE_F), st.floats(-1e6, 1e6, allow_nan=False),
                                       st.just(math.nan)), min_size=n, max_size=n))
    else:
        info = np.iinfo({"Int64": "int64", "Int32": "int32", "object-int": "int64"}.get(dtype, dtype))
        lo, hi = max(int(info.min), -(2 ** 40)), min(int(info.max), 2 ** 40)
        edge = [v for v in (0, 1, -1, lo, hi) if lo <= v <= hi]
        vals = draw(st.lists(st.one_of(st.integers(lo, hi), st.sampled_from(edge)), min_size=n, max_size=n))
    miss = draw(st.lists(st.booleans(), min_size=n, max_size=n)) if dtype in MASKED + OBJECT else [False] * n
    if dtype in MASKED:
        return pd.Series([None if m else v for v, m in zip(vals, miss)], dtype=dtype)
    if dtype in OBJECT:
        # D-8: an object column needs one non-missing, non-NaN element to type (an all-missing one is refused
        # `object-dtype`: test_m3_spots.py pins that refusal)
        miss[0] = False
        if isinstance(vals[0], float) and math.isnan(vals[0]):
            vals[0] = 1.5
        return pd.Series([None if m else v for v, m in zip(vals, miss)], dtype=object)
    if dtype.startswith("float"):
        return pd.Series(vals, dtype=dtype)
    return pd.Series(vals, dtype=dtype)


@st.composite
def case(draw):
    f, dtypes = draw(st.sampled_from(UDFS))
    dt = draw(st.sampled_from(dtypes))
    return f, dt, draw(column(dt)), draw(st.booleans())


RAN = Counter()


def _outside_int64(vo) -> bool:
    """The oracle's result holds an exact int outside int64 (CPython's int is unbounded; the engine's column is not)."""
    vals = vo.tolist() if hasattr(vo, "tolist") else [vo]
    return any(type(v) is int and not (-2 ** 63 <= v < 2 ** 63) for v in vals)


def _equivalent(eng, ora, s) -> None:
    ke, ve = eng
    ko, vo = ora
    if ko == "ok" and ke == "raise" and type(ve) is WasmOutputOverflow and _outside_int64(vo):
        # sweep18b A23: channel O (B1): an int result outside int64 is the loud overflow refusal, never wrapped
        RAN["refused-ovf"] += 1
        return
    if ko == "ok":
        assert ke == "ok", (ve, vo.tolist() if hasattr(vo, "tolist") else vo, s.tolist(), s.dtype)
        assert_same_series(ve, vo)
        RAN["ok"] += 1
        return
    # the oracle raised: the engine raises the same type, or (a pd.NA cell) its named refusal (D-3 b-min)
    assert ke == "raise", (ve, vo, s.tolist(), s.dtype)
    if isinstance(ve, WasmEngineRefusal) and ve.reason in ("na-operation", "output-unrepresentable"):
        assert s.isna().any(), ve
        RAN["refused-na"] += 1
        return
    assert type(ve) is type(vo), (ve, vo, s.tolist(), s.dtype)
    RAN["raise"] += 1


@PBT
@given(case())
def test_v_a2_5_series_map_engine_equals_the_oracle(engine_env, c):
    f, dt, s, skip = c
    na = "ignore" if skip else None
    eng = outcome(lambda: s.map(f, na_action=na, engine=wasm))
    ora = outcome(lambda: s.map(f, na_action=na))
    if eng[0] == "raise" and isinstance(eng[1], WasmEngineRefusal) and eng[1].reason in (
            "kernel-not-compilable", "engine-op-not-admitted"):
        pytest.fail(f"{f.__name__} over {dt} must compile (the UDF/dtype matrix): {eng[1]}")
    _equivalent(eng, ora, s)


def test_v_a2_5_count_gate():
    """Non-vacuity: the property above executed the engine on most examples (run after it, same module)."""
    assert RAN["ok"] >= 300, RAN


# -------------------------------------------------------------------------------- polars (V-A2-5/9)
def _pl():
    return gate_import("polars")


PL_CASES = [(K.kind_ne, "Float64"), (K.scale, "Float64"), (K.dbl, "Float64"), (K.g, "Int64"), (K.bcode, "Boolean"),
            (K.ident, "Int8"), (K.pos, "Float32")]


@st.composite
def pl_case(draw):
    f, dt = draw(st.sampled_from(PL_CASES))
    n = draw(st.integers(1, 10))
    if dt == "Boolean":
        vals = draw(st.lists(st.one_of(st.booleans(), st.none()), min_size=n, max_size=n))
    elif dt.startswith("Float"):
        vals = draw(st.lists(st.one_of(st.sampled_from(EDGE_F), st.just(math.nan), st.none()), min_size=n, max_size=n))
    else:
        vals = draw(st.lists(st.one_of(st.integers(-100, 100), st.none()), min_size=n, max_size=n))
    return f, dt, vals, draw(st.booleans())


PL_RAN = Counter()


def _return_base(ann):
    """The non-None member of a UDF's return annotation (`float`, `float | None`, `Optional[float]`). Never keyed on
    `__name__`: on CPython 3.14 `(float | None).__name__ == 'Union'` (C7 B14)."""
    import types
    import typing

    if isinstance(ann, types.UnionType) or typing.get_origin(ann) is typing.Union:
        rest = [a for a in typing.get_args(ann) if a is not type(None)]
        assert len(rest) == 1, ann
        return rest[0]
    return ann


def test_return_base_reads_the_optional_member():
    """SPOT for the helper above (paired control: `float | None` must NOT read as 'Union', `int` must not read as
    `float`)."""
    import typing

    assert _return_base(float | None) is float and _return_base(typing.Optional[int]) is int
    assert _return_base(bool) is bool and _return_base(int | None) is not float


@PBT
@given(pl_case())
def test_v_a2_5_polars_map_batches_equals_map_elements(engine_env, c):
    pl = _pl()
    f, dt, vals, skip_nulls = c
    s = pl.Series("x", vals, dtype=getattr(pl, dt))
    if s.null_count() == len(s):
        return  # R-A2-10 documented deviation: an all-null input raises ComputeError in polars
    ann = f.__annotations__["return"]
    ret = {int: pl.Int64, float: pl.Float64, bool: pl.Boolean}[_return_base(ann)]
    u = wasm(f, skip_nulls=skip_nulls, fallback="raise")  # the COMPILED kernel is judged (OQ2 (b): by default a
    df = pl.DataFrame({"x": s})                            # returned None would run CPython instead)
    eng = outcome(lambda: df.select(pl.col("x").map_batches(u)).to_series())
    ora = outcome(lambda: df.select(pl.col("x").map_elements(f, return_dtype=ret, skip_nulls=skip_nulls)).to_series())
    if (ora[0] == "ok" and eng[0] == "raise" and isinstance(eng[1], WasmEngineRefusal)
            and "[output-unrepresentable]" in str(eng[1]) and not skip_nulls):
        # IC-3b: the UDF returned the None it was handed under a non-Optional annotation -- loud, never a value.
        # (polars re-raises a map_batches UDF's exception as a fresh instance of the same type: the message is the
        # carrier there, the attributes are not)
        import re

        row = int(re.search(r"row (\d+)", str(eng[1])).group(1))
        assert ora[1][row] is None
        PL_RAN["refused"] += 1
        return
    if ora[0] == "ok":
        assert eng[0] == "ok", (eng[1], vals)
        a, b = eng[1].to_list(), ora[1].to_list()
        assert eng[1].dtype == ora[1].dtype, (eng[1].dtype, ora[1].dtype)
        assert len(a) == len(b) and all((x is None and y is None) or (isinstance(x, float) and isinstance(y, float)
                                                                       and math.isnan(x) and math.isnan(y)) or x == y
                                        for x, y in zip(a, b)), (a, b)
        PL_RAN["ok"] += 1
    else:
        assert eng[0] == "raise", (eng[1], ora[1], vals)
        PL_RAN["raise"] += 1


def test_polars_count_gate():
    if not PL_RAN:
        pytest.skip("polars leg did not run")
    assert PL_RAN["ok"] >= 200, PL_RAN


# ------------------------------------------------------------------------------ the assembler (V-A2-9)
@st.composite
def results(draw):
    lane = draw(st.sampled_from(["int", "float", "bool"]))
    n = draw(st.integers(0, 12))
    if lane == "int":
        el = st.one_of(st.integers(-(2 ** 63), 2 ** 63 - 1), st.sampled_from([0, 2 ** 53 + 1, 2 ** 63 - 1]))
    elif lane == "float":
        el = st.one_of(st.floats(allow_nan=True), st.sampled_from([0.0, -0.0, math.nan]))
    else:
        el = st.booleans()
    vals = draw(st.lists(st.one_of(el, st.none()) if draw(st.booleans()) else el, min_size=n, max_size=n))
    return lane, vals


@PBT
@given(results())
def test_v_a2_9_assembler_equals_series_map_inference(r):
    from pythscribe.data import _assemble, layout as L
    from pythscribe.data._batch import ResultColumn
    from pythscribe.data._normalize import pack_bits

    lane, vals = r
    n = len(vals)
    tag = {"int": L.INT64, "float": L.FLOAT64, "bool": L.BOOL}[lane]
    valid = [v is not None for v in vals]
    if tag == L.BOOL:
        data = pack_bits([bool(v) for v in vals], n)
    else:
        data = np.array([0 if v is None else v for v in vals], dtype="<i8" if tag == L.INT64 else "<f8").tobytes()
    res = ResultColumn(tag, n, data, pack_bits(valid) if not all(valid) else None, valid.count(False))
    idx = pd.RangeIndex(n)
    got = _assemble.pandas_series(res, idx, "x")
    want = pd.Series(range(n), name="x").map(lambda i: vals[i])
    if n == 0:
        return  # a 0-row map never reaches the assembler (pandas' own path, V-A2-9c)
    assert_same_series(got, want)


def test_sweep18b_a23_an_overflow_refusal_is_accepted_only_for_an_out_of_int64_oracle():
    """Paired control of the channel-O arm: the same overflow refusal against an oracle whose ints all fit int64 (or
    a float result) stays RED; against an int beyond int64 it is the contract's refusal."""
    ovf = ("raise", WasmOutputOverflow("row 0: int result does not fit int64"))
    s = pd.Series([1e300])
    _equivalent(ovf, ("ok", pd.Series([10 ** 300], dtype=object)), s)
    for fits in (pd.Series([2 ** 63 - 1], dtype=object), pd.Series([1.0])):
        with pytest.raises(AssertionError):
            _equivalent(ovf, ("ok", fits), s)
