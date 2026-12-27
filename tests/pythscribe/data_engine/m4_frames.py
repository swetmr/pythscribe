"""Spine M4: THE frame generator of the V-A2-5 apply property test (plans/PLAN_spine_M4.md §4 item 1), plain Python
over a `random.Random` -- ONE generator, two drivers: the Hypothesis property (`test_m4_exit_pbt.py`, through
`st.randoms()`) and the fresh-venv / no-pyarrow leg (`test_m4_fresh_venv.py`, a seeded `random.Random`, where only
pythscribe + pandas + polars are installed). It also holds the ONE equivalence rule.

Classes:
* MIXED: a `str` column `s` beside the fields `a`, `b`, so C (`df.iloc[0].dtype`) is `object`;
* HOMOGENEOUS: C in {int64, float64, Int64, Float64} with D-1's exact widenings.
"""
from __future__ import annotations

import math

import m4_kernels as K

INTS = ["int64", "int32", "int16", "int8", "uint8", "uint16", "uint32"]
FLOATS = ["float64", "float32"]
MASKED_INT = ["Int64", "Int32", "Int8"]
MASKED_FLOAT = ["Float64", "Float32"]
NUM_MIXED = INTS + FLOATS + ["Int64", "Float64", "object-int", "object-float", "cat-float", "cat-int"]
BOOL_MIXED = ["bool", "boolean", "object-bool"]
EDGE_F = [0.0, -0.0, 1.5, -2.25, 1e10, -1e10, math.inf, -math.inf, 0.1, 7.0]
LIMIT = 2 ** 20
UDF_DTYPES = [(K.p_lin, NUM_MIXED), (K.p_cmp, NUM_MIXED),
              (K.p_kind, ["float64", "float32", "Float64", "object-float", "cat-float", "int64", "Int64", "object-int"]),
              (K.p_bool, BOOL_MIXED)]
HOMOGENEOUS = {"int64": ("int64", INTS), "float64": ("float64", FLOATS), "Int64": ("Int64", MASKED_INT),
               "Float64": ("Float64", MASKED_FLOAT)}
MASKED = ("Int64", "Int32", "Int8", "Float64", "Float32", "boolean")


def _values(rnd, dtype, n):
    import numpy as np

    if dtype in ("bool", "boolean", "object-bool"):
        return [rnd.random() < 0.5 for _ in range(n)]
    if dtype in FLOATS + MASKED_FLOAT or dtype in ("object-float", "cat-float"):
        return [rnd.choice(EDGE_F) if rnd.random() < 0.4 else rnd.uniform(-1e6, 1e6) for _ in range(n)]
    np_dt = {"object-int": "int64", "cat-int": "int64"}.get(dtype, dtype.lower())
    info = np.iinfo(np_dt)
    lo, hi = max(int(info.min), -LIMIT), min(int(info.max), LIMIT)
    edges = [v for v in (0, 1, -1) if lo <= v <= hi]
    return [rnd.choice(edges) if rnd.random() < 0.3 else rnd.randint(lo, hi) for _ in range(n)]


def column(rnd, dtype, n):
    import numpy as np
    import pandas as pd

    vals = _values(rnd, dtype, n)
    has_missing = rnd.random() < 0.35 and dtype not in INTS + FLOATS + ["bool", "cat-int"]
    miss = [rnd.random() < 0.3 for _ in range(n)] if has_missing else [False] * n
    if dtype in FLOATS:
        if rnd.random() < 0.5:  # a real NaN VALUE (numpy floats never hold a missing slot, D-1)
            vals[rnd.randrange(n)] = math.nan
        return pd.Series(vals, dtype=dtype)
    if dtype in MASKED_FLOAT and rnd.random() < 0.3:
        # a masked float's REAL NaN (mask False): C = Float64 re-canonicalises it to pd.NA, C = object keeps it (D-1)
        data = np.array([math.nan if i == 0 else v for i, v in enumerate(vals)], dtype=dtype.lower())
        return pd.Series(pd.arrays.FloatingArray(data, np.array(miss, dtype=bool)))
    if dtype in MASKED_INT + MASKED_FLOAT + ["boolean"]:
        return pd.Series(pd.array([None if m else v for v, m in zip(vals, miss)], dtype=dtype))
    if dtype.startswith("object-"):
        miss[0] = False  # D-8: one non-missing element types the column (an all-missing one is refused)
        if dtype == "object-float" and n > 1 and rnd.random() < 0.5:
            vals[rnd.randint(1, n - 1)] = math.nan  # a float nan VALUE beside None (D-8: each slot its own)
        return pd.Series([None if m else v for v, m in zip(vals, miss)], dtype=object)
    if dtype == "cat-float":
        return pd.Series([None if m else v for v, m in zip(vals, miss)], dtype="category")
    if dtype == "cat-int":
        return pd.Series(vals, dtype="category")
    return pd.Series(vals, dtype=dtype)


def mixed_frame(rnd):
    import pandas as pd

    f, dtypes = rnd.choice(UDF_DTYPES)
    n = rnd.randint(1, 10)
    a, b = column(rnd, rnd.choice(dtypes), n), column(rnd, rnd.choice(dtypes), n)
    df = pd.DataFrame({"s": [f"r{i}" for i in range(n)], "a": a, "b": b})
    if rnd.random() < 0.5:
        df.index = [f"i{i}" for i in range(n)]
    assert str(df.iloc[0].dtype) == "object"
    return f, df


def homogeneous_frame(rnd):
    import pandas as pd

    C = rnd.choice(sorted(HOMOGENEOUS))
    anchor, widen = HOMOGENEOUS[C]
    f = rnd.choice([K.p_lin, K.p_cmp] + ([K.p_kind] if C != "int64" else []))
    n = rnd.randint(1, 10)
    cols = [column(rnd, anchor, n), column(rnd, rnd.choice(widen), n)]
    if rnd.random() < 0.5:
        cols.reverse()
    df = pd.DataFrame({"a": cols[0], "b": cols[1]})
    assert str(df.iloc[0].dtype) == C, (C, df.dtypes.tolist())  # the generator builds the class it names
    return f, df


def has_na(df) -> bool:
    """A field the oracle hands a pd.NA: a masked column's NA, or (C = Float64) a masked float's REAL NaN, which the
    row construction re-canonicalises to pd.NA (D-1)."""
    import numpy as np

    out = False
    for c in ("a", "b"):
        s = df[c]
        if str(s.dtype) in MASKED:
            out |= bool(s.isna().any())
            if str(s.dtype).startswith("Float") and str(df.iloc[0].dtype) != "object":
                out |= bool(np.isnan(s.to_numpy(dtype="float64", na_value=0.0)).any())
    return out


def outcome(fn):
    try:
        return ("ok", fn())
    except Exception as e:  # noqa: BLE001
        return ("raise", e)


def same_series(got, want) -> str | None:
    """None when `got` equals `want` by value, per-element Python type, dtype, index and name (the M3
    `assert_same_series` rule, returning the first difference instead of asserting)."""
    import pandas as pd

    def missing(v):
        return v is None or v is pd.NA or (isinstance(v, float) and math.isnan(v))

    if got.dtype != want.dtype:
        return f"dtype {got.dtype} != {want.dtype}"
    if list(got.index) != list(want.index) or got.name != want.name:
        return "index / name"
    for i, (a, b) in enumerate(zip(got.tolist(), want.tolist())):
        if type(a) is not type(b):
            return f"row {i}: type {type(a).__name__} != {type(b).__name__}"
        if missing(b):
            if not (missing(a) and (a is b or (isinstance(a, float) and isinstance(b, float)))):
                return f"row {i}: {a!r} != {b!r}"
        elif a != b:
            return f"row {i}: {a!r} != {b!r}"
    return None if len(got) == len(want) else "length"


def judge(eng, ora, df) -> tuple[str, str | None]:
    """THE equivalence rule of the property: (outcome class, failure or None). The engine equals the oracle (value,
    type, dtype, index), or raises the oracle's exception type, or refuses a pd.NA operation (D-3) ONLY when a field
    holds one; a compile refusal of the generated matrix is a failure."""
    from pythscribe.decorators import WasmEngineRefusal

    ke, ve = eng
    ko, vo = ora
    if ke == "raise" and isinstance(ve, WasmEngineRefusal):
        if ve.reason == "na-operation":
            return "refused-na", None if has_na(df) else f"na-operation without a pd.NA field: {ve}"
        if ko == "ok" or ve.reason in ("kernel-not-compilable", "engine-op-not-admitted"):
            return "fail", f"refused {ve.reason}: {ve}"
    if ko == "ok":
        if ke != "ok":
            return "fail", f"engine raised {ve!r}, oracle {vo.tolist()}"
        why = same_series(ve, vo)
        return ("ok", None) if why is None else ("fail", why)
    if ke != "raise":
        return "fail", f"engine {ve.tolist()}, oracle raised {vo!r}"
    return ("raise", None) if type(ve) is type(vo) else ("fail", f"{type(ve).__name__} != {type(vo).__name__}")
