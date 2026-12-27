"""Spine M4 EXIT item 1 (plans/PLAN_spine_M4.md §4): `df.apply(f, axis=1, engine=wasm)` equals the live oracle
`df.apply(f, axis=1)` on the V-A2-5 property test -- value, per-element Python type, dtype and index, or the same
exception type, or a loud named refusal ONLY in a cell the contract makes loud (a pd.NA operation, D-3) -- over
>= 500 generated frames of each class (`m4_frames.py`: THE generator and THE equivalence rule, shared with the
fresh-venv leg):

* MIXED: a `str` column beside the fields, so the common row dtype C is `object` (D-1: each column by its own
  `to_numpy(object)`): numpy ints / uints / floats / bool, masked Int64 / Float64 / boolean with NA (and a masked
  float's real NaN), D-8 object int / float (None and a float nan VALUE), numeric categories (the in-kernel DICT);
* HOMOGENEOUS: C in {int64, float64, Int64, Float64} with D-1's exact widenings.

Plus the K2 assembler PBT (D-M4-5) against the live `DataFrame.apply(axis=1)` result constructor. Count gates keep
each property non-vacuous. Sensitivity (measured while building, each RED on this property): `nan_to_null`,
`per_column_kind`, `k2_mask_only`, `k2_always_fast_path`; test_m4_spots.py pins each as a SPOT control.
"""
from __future__ import annotations

import math
import warnings
from collections import Counter

from hypothesis import HealthCheck, given, settings, strategies as st

from conftest import gate_import

pd = gate_import("pandas")
np = gate_import("numpy")

import m4_frames as FR  # noqa: E402
from m3_common import engine_apply_rows, assert_same_series, engine_env, outcome  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402

warnings.filterwarnings("ignore", category=RuntimeWarning)
PBT = settings(max_examples=500, derandomize=True, deadline=None,
               suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture,
                                      HealthCheck.filter_too_much, HealthCheck.data_too_large])
RAN = Counter()


def _check(make, rnd, cls) -> None:
    f, df = make(rnd)
    kind, why = FR.judge(outcome(lambda: engine_apply_rows(df, f, engine=wasm)), outcome(lambda: df.apply(f, axis=1)), df)
    assert why is None, (f.__name__, why, df.to_dict("list"), df.dtypes.tolist())
    RAN[f"{cls}:{kind}"] += 1


@PBT
@given(st.randoms(use_true_random=False))
def test_v_a2_5_apply_mixed_frames_equal_the_oracle(engine_env, rnd):
    _check(FR.mixed_frame, rnd, "mixed")


@PBT
@given(st.randoms(use_true_random=False))
def test_v_a2_5_apply_homogeneous_frames_equal_the_oracle(engine_env, rnd):
    _check(FR.homogeneous_frame, rnd, "homo")


def test_v_a2_5_apply_count_gate():
    """Non-vacuity: both properties above executed the engine on most examples (run after them, same module).
    Robust form (C7 B17, the repo's flaky-test rule): an absolute `ok >= 300` floor went RED once inside the full
    pip suite (`homo:ok` 254) while the same tree measured 314 alone, so the gate is RELATIVE to what Hypothesis
    actually ran -- most of the 500 examples executed, and at least 40% of them compared a value. The absolute floor
    lives on in the PINNED seeded sweep below, which no Hypothesis scheduling can move."""
    print("V-A2-5 apply outcomes:", dict(RAN))
    for cls in ("mixed", "homo"):
        total = sum(v for k, v in RAN.items() if k.startswith(cls + ":"))
        assert total >= 400, (cls, total, RAN)
        assert RAN[f"{cls}:ok"] >= 0.4 * total, (cls, RAN)


PINNED_SEED, PINNED_N = 20261103, 300


def test_v_a2_5_apply_pinned_seed_sweep(engine_env):
    """The pinned case (C7 B17): THE generator over a fixed `random.Random` seed, so its counts are a pure function of
    the code. Every frame satisfies the equivalence rule, and the value-comparing class keeps a fixed floor."""
    import random

    ran = Counter()
    for cls, make in (("mixed", FR.mixed_frame), ("homo", FR.homogeneous_frame)):
        rnd = random.Random(PINNED_SEED)
        for _ in range(PINNED_N):
            f, df = make(rnd)
            kind, why = FR.judge(outcome(lambda: engine_apply_rows(df, f, engine=wasm)), outcome(lambda: df.apply(f, axis=1)),
                                 df)
            assert why is None, (cls, f.__name__, why, df.to_dict("list"), df.dtypes.tolist())
            ran[f"{cls}:{kind}"] += 1
    print("V-A2-5 pinned sweep:", dict(ran))
    # measured 2026-11-03 on main 66d76d3 + C7-fix: mixed ok 275 / 300, homo ok 213 / 300 (floors ~90% of that)
    assert ran["mixed:ok"] >= 250 and ran["homo:ok"] >= 190, ran


# ------------------------------------------------------------------------------ the K2 assembler (D-M4-5)
@st.composite
def results(draw):
    lane = draw(st.sampled_from(["int", "float", "bool"]))
    n = draw(st.integers(1, 12))
    if lane == "int":
        el = st.one_of(st.integers(-(2 ** 63), 2 ** 63 - 1), st.sampled_from([0, 2 ** 53 + 1, 2 ** 63 - 1]))
    elif lane == "float":
        el = st.one_of(st.floats(allow_nan=True), st.sampled_from([0.0, -0.0, math.nan]))
    else:
        el = st.booleans()
    vals = draw(st.lists(st.one_of(el, st.none()) if draw(st.booleans()) else el, min_size=n, max_size=n))
    return lane, vals, draw(st.booleans())


@PBT
@given(results())
def test_k2_assembler_equals_the_apply_constructor(r):
    from pythscribe.data import _assemble, layout as L
    from pythscribe.data._batch import ResultColumn
    from pythscribe.data._normalize import pack_bits

    lane, vals, labelled = r
    n = len(vals)
    tag = {"int": L.INT64, "float": L.FLOAT64, "bool": L.BOOL}[lane]
    valid = [v is not None for v in vals]
    if tag == L.BOOL:
        data = pack_bits([bool(v) for v in vals], n)
    else:
        data = np.array([0 if v is None else v for v in vals], dtype="<i8" if tag == L.INT64 else "<f8").tobytes()
    res = ResultColumn(tag, n, data, pack_bits(valid) if not all(valid) else None, valid.count(False))
    df = pd.DataFrame({"i": range(n)}, index=[f"k{i}" for i in range(n)] if labelled else None)
    got = _assemble.pandas_rows(res, df.index)
    want = df.apply(lambda row: vals[row["i"]], axis=1)
    assert_same_series(got, want)
