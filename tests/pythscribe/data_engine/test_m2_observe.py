"""Spine M2 exit (plan 2.5, V-A2-2 / V-A2-4 / V-A2-13): frames from pandas (with and without pyarrow) and
polars -> the reader -> layout bytes -> the reference reader -> `observe()` must equal what the LIVE
`engine="python"` / `map_elements` hands the UDF, value AND Python type, per row (Hypothesis, >= 500
frames per entry point).

K1 (`Series.map`, polars `map_elements`) is compared type-STRICT. K2 (`apply(axis=1)`) is strict under
`C = object`; under a numeric `C` pandas hands NumPy scalars where the kernel sees the Python value of
the same class (D-1 (A)), a message-only difference R-A2-5c reports, so there the oracle's NumPy
scalar is compared through `.item()` (the value and the class are still compared).

Paired controls (RED): `missing-as-none` (every missing slot observed as None), `int-na-stays-int`
(R-A2-5's Int*-under-map float rule dropped), `nan-as-null` (a numpy float64 NaN value written as a
null -- C-2's lossy capsule), and V-A2-13's blocker check (`import pyarrow` must fail first).
"""
from __future__ import annotations

import math
import subprocess
import sys
import textwrap
import warnings
from contextlib import contextmanager
from pathlib import Path

import pytest
from hypothesis import HealthCheck, assume, event, example, given, settings, strategies as st

from conftest import gate_import

pd = gate_import("pandas")
np = gate_import("numpy")

from pythscribe.data import _pandas_reader as R  # noqa: E402
from pythscribe.data import admission as A  # noqa: E402
from pythscribe.data import layout as L  # noqa: E402
from pythscribe.data import observe as O  # noqa: E402
from pythscribe.decorators import WasmEngineRefusal  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
SETTINGS = settings(max_examples=500, derandomize=True, deadline=None,
                    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much])
warnings.filterwarnings("ignore", category=RuntimeWarning)


def wire(cols):
    img = L.write_batch(cols, base=8)
    return L.read_batch(img, 8)[0]


def same(kernel, oracle, *, numpy_ok=False):
    assert len(kernel) == len(oracle)
    for i, (k, o) in enumerate(zip(kernel, oracle)):
        if numpy_ok and isinstance(o, np.generic):
            o = o.item()
        assert type(k) is type(o), f"row {i}: kernel {type(k).__name__} {k!r} vs oracle {type(o).__name__} {o!r}"
        if o is pd.NA or o is None:
            assert k is o, f"row {i}"
        elif isinstance(o, float) and math.isnan(o):
            assert math.isnan(k), f"row {i}"
        else:
            assert k == o, f"row {i}: {k!r} vs {o!r}"


def oracle_map(s):
    seen = []
    s.map(lambda x: seen.append(x))
    return seen


# --------------------------------------------------------------------------------- generators
INT_NP = ["int8", "int16", "int32", "int64", "uint8", "uint16", "uint32"]
MASKED = ["Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32", "Float32", "Float64", "boolean"]
HAS_PA = __import__("importlib").util.find_spec("pyarrow") is not None
STRS = ["str", "string[python]"] + (["string[pyarrow]"] if HAS_PA else [])
OBJ = ["object<float>", "object<str>", "object<str:nan>", "object<int>", "object<bool>"]
ALL_K1 = INT_NP + ["float32", "float64", "bool"] + MASKED + STRS + OBJ
text = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=14)


@st.composite
def series(draw, dtypes=ALL_K1):
    dt = draw(st.sampled_from(dtypes))
    n = draw(st.integers(0, 12))
    miss = draw(st.lists(st.booleans(), min_size=n, max_size=n))
    if dt in INT_NP:
        info = np.iinfo(dt)
        vals = draw(st.lists(st.integers(int(info.min), int(info.max)), min_size=n, max_size=n))
        return pd.Series(vals, dtype=dt)
    if dt in ("float32", "float64"):
        vals = draw(st.lists(st.one_of(st.floats(width=32 if dt == "float32" else 64), st.just(-math.nan)),
                             min_size=n, max_size=n))
        return pd.Series(vals, dtype=dt)
    if dt == "bool":
        return pd.Series(draw(st.lists(st.booleans(), min_size=n, max_size=n)), dtype=bool)
    if dt in MASKED:
        if dt == "boolean":
            vals = draw(st.lists(st.booleans(), min_size=n, max_size=n))
        elif dt.startswith("Float"):
            vals = draw(st.lists(st.floats(allow_nan=False, width=32 if dt == "Float32" else 64), min_size=n, max_size=n))
        else:
            info = np.iinfo(dt.lower())
            vals = draw(st.lists(st.integers(int(info.min), int(info.max)), min_size=n, max_size=n))
        return pd.Series([None if m else v for v, m in zip(vals, miss)], dtype=dt)
    if dt in STRS:
        vals = draw(st.lists(text, min_size=n, max_size=n))
        kw = {"dtype": None} if dt == "str" else {"dtype": dt}
        return pd.Series([None if m else v for v, m in zip(vals, miss)], **kw) if dt != "str" else \
            pd.Series([math.nan if m else v for v, m in zip(vals, miss)], dtype="str")
    kind = dt[7:-1]
    base = {"float": st.floats(), "str": text, "str:nan": text, "int": st.integers(-2**63, 2**63 - 1),
            "bool": st.booleans()}[kind]
    vals = draw(st.lists(base, min_size=max(n, 1), max_size=max(n, 1)))
    miss = (miss + [False])[: len(vals)]
    miss[0] = False  # one non-missing value types the object column (D-8)
    marker = math.nan if kind == "str:nan" else None
    return pd.Series([marker if m else v for v, m in zip(vals, miss)], dtype=object)


# ----------------------------------------------------------------------------------- K1 pandas
def _k1(s):
    col = R.read_column(s, "c", entry=A.SERIES_MAP)
    return O.observe(wire([col])[0], A.SERIES_MAP)


@SETTINGS
@given(series())
@example(pd.Series([1.5, math.nan, -math.nan]))                      # NaN is a VALUE (C-2)
@example(pd.Series([1, None, 3], dtype="Int64"))                     # Int* with NA -> every row float
@example(pd.Series([1, 2], dtype="Int64"))                           # Int* without NA -> int
@example(pd.Series(["a", None], dtype="string[python]"))             # pd.NA
@example(pd.Series(["é", math.nan], dtype="str"))                    # float nan in a str column
@example(pd.Series([1.5, None, math.nan], dtype=object))             # None AND a nan value (r2 SF5)
def test_k1_series_map_observation_equals_engine_python(s):
    same(_k1(s), oracle_map(s))


def test_k1_mutants_red():
    cases = [pd.Series([1, None, 3], dtype="Int64"), pd.Series(["é", math.nan], dtype="str"),
             pd.Series([1.5, math.nan])]

    def check():
        for s in cases:
            same(_k1(s), oracle_map(s))

    @contextmanager
    def missing_as_none():
        with pytest.MonkeyPatch.context() as m:
            m.setattr(O, "_missing", lambda kind: None)
            yield

    @contextmanager
    def int_na_stays_int():
        real = R._read_admitted

        def mut(s, column, k, entry, parameter):
            return real(s, column, k, A.FRAME_APPLY if k == "masked-int" else entry, parameter)
        with pytest.MonkeyPatch.context() as m:
            m.setattr(R, "_read_admitted", mut)
            yield

    @contextmanager
    def nan_as_null():
        real = R._read_admitted

        def mut(s, column, k, entry, parameter):
            col = real(s, column, k, entry, parameter)
            if k == "np-float":
                isn = np.isnan(s.to_numpy())
                from pythscribe.data._normalize import mask_to_validity
                col.validity, col.null_count, col.missing_kind = mask_to_validity(isn), int(isn.sum()), L.AS_NONE
            return col
        with pytest.MonkeyPatch.context() as m:
            m.setattr(R, "_read_admitted", mut)
            yield

    check()
    for mut in (missing_as_none, int_na_stays_int, nan_as_null):
        with mut():
            with pytest.raises(AssertionError):
                check()


# ----------------------------------------------------------------------------------- K2 pandas
FAMILIES = [["int8", "int16", "int32", "int64", "uint8", "uint16", "uint32"], ["float32", "float64"],
            ["Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32"], ["Float32", "Float64"],
            ["str", "string[python]"] + (["string[pyarrow]"] if HAS_PA else []), ALL_K1,
            # mixed kinds -> C = object, the per-column to_numpy(object) cell (D-1), weighted up
            ["int64", "float64", "bool", "Int64", "Float64", "boolean", "str", "string[python]"] + OBJ] * 1
FAMILIES += [FAMILIES[-1]] * 3


@st.composite
def frames(draw):
    fam = draw(st.sampled_from(FAMILIES))
    k = draw(st.integers(1, 3))
    cols = [draw(series(fam)) for _ in range(k)]
    n = min(len(c) for c in cols)
    return pd.DataFrame({f"c{i}": c.iloc[:n].reset_index(drop=True) for i, c in enumerate(cols)})


@SETTINGS
@given(frames())
def test_k2_apply_observation_equals_engine_python(df):
    assume(len(df) > 0)
    proj = list(df.columns)
    try:
        C, cols = R.read_frame(df, proj)
    except WasmEngineRefusal as e:  # every refusal is a NAMED D-1 / D-3 / D-8 refusal, never a crash
        assert e.reason in ("row-dtype-not-admitted", "row-conversion-not-exact", "object-mixed",
                            "object-missing-mixed", "column-element-not-exact", "object-dtype") and e.column in proj
        event(f"refused {e.reason}")
        return
    event(f"compared C={C}")
    got = wire(cols)
    for key, rc in zip(proj, got):
        seen = []
        df.apply(lambda r: seen.append(r[key]), axis=1)
        same(O.observe(rc, A.FRAME_APPLY, C), seen, numpy_ok=str(C) != "object")


# ---------------------------------------------------------------------------------------- polars
@SETTINGS
@given(st.sampled_from(["Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32", "UInt64", "Float32",
                        "Float64", "Boolean", "String"]), st.lists(st.booleans(), max_size=10), st.data(),
       st.booleans())
def test_polars_map_elements_observation(dt, miss, data, skip_nulls):
    pl = gate_import("polars")
    n = len(miss)
    if dt == "Boolean":
        vals = data.draw(st.lists(st.booleans(), min_size=n, max_size=n))
    elif dt == "String":
        vals = data.draw(st.lists(text, min_size=n, max_size=n))
    elif dt.startswith("Float"):
        vals = data.draw(st.lists(st.floats(width=32 if dt == "Float32" else 64), min_size=n, max_size=n))
    else:
        info = np.iinfo(dt.lower())
        vals = data.draw(st.lists(st.integers(int(info.min), int(info.max)), min_size=n, max_size=n))
    s = pl.Series("p", [None if m else v for v, m in zip(vals, miss)], dtype=getattr(pl, dt))
    assume(s.null_count() < len(s))  # an all-null input is a documented polars ComputeError (R-A2-10)
    seen = []
    s.map_elements(lambda x: seen.append(x) or 0, return_dtype=pl.Int64, skip_nulls=skip_nulls)
    col = R.read_capsule(s, "p")
    got = [v for v in O.observe(wire([col])[0], A.POLARS_ELEMENTS, skip_nulls=skip_nulls) if v is not O.SKIPPED]
    same(got, seen)


# ------------------------------------------------------------------------------------- V-A2-4
def test_pandas_numeric_never_read_through_its_capsule(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the lossy pandas capsule was used (C-1/C-2)")
    monkeypatch.setattr(pd.Series, "__arrow_c_stream__", boom, raising=False)
    monkeypatch.setattr(pd.DataFrame, "__arrow_c_stream__", boom, raising=False)
    for s in (pd.Series([1.5, math.nan]), pd.Series([1, None], dtype="Int64"), pd.Series([True, False]),
              pd.Series(["a", None], dtype="string[python]")):
        same(_k1(s), oracle_map(s))


# ------------------------------------------------------------------------------------ V-A2-13
BLOCKED = textwrap.dedent("""
    import sys, math
    class Block:
        def find_spec(self, name, path=None, target=None):
            if name == "pyarrow" or name.startswith("pyarrow."):
                raise ImportError("pyarrow blocked (V-A2-13)")
    sys.meta_path.insert(0, Block())
    try:
        import pyarrow  # noqa
        print("BLOCKER-BROKEN"); sys.exit(3)
    except ImportError:
        pass
    import pandas as pd
    from pythscribe.data import _pandas_reader as R, admission as A, layout as L, observe as O
    s = pd.Series([1, None, 3], dtype="Int64")
    col = R.read_column(s, "c", entry=A.SERIES_MAP)
    got = O.observe(L.read_batch(L.write_batch([col]), 8)[0][0], A.SERIES_MAP)
    seen = []; s.map(lambda x: seen.append(x))
    assert [type(x) for x in got] == [type(x) for x in seen] and got[0] == seen[0] and math.isnan(got[1])
    try:
        import polars as pl
    except ImportError:
        print("OK-NO-POLARS"); sys.exit(0)
    p = pl.Series("p", [1, None, 3])
    got = [v for v in O.observe(L.read_batch(L.write_batch([R.read_capsule(p, "p")]), 8)[0][0], A.POLARS_ELEMENTS)
           if v is not O.SKIPPED]
    seen = []; p.map_elements(lambda x: seen.append(x) or 0, return_dtype=pl.Int64)
    assert got == seen == [1, 3]
    print("OK-POLARS")
""")


def _run_blocked(src):
    env = __import__("os").environ | {"PYTHONPATH": str(ROOT)}
    return subprocess.run([sys.executable, "-c", src], capture_output=True, text=True, env=env, timeout=300)


def test_arrow_without_pyarrow_subprocess():
    r = _run_blocked(BLOCKED)
    assert r.returncode == 0 and r.stdout.strip().startswith("OK"), r.stdout + r.stderr


def test_arrow_without_pyarrow_blocker_control():
    """The blocker must be live: with the meta-path hook removed, a pyarrow-equipped interpreter
    reaches `BLOCKER-BROKEN` (RED) instead of passing vacuously."""
    if not HAS_PA:
        r = _run_blocked(BLOCKED.replace("sys.meta_path.insert(0, Block())", "pass"))
        assert r.returncode == 0  # pyarrow is genuinely absent here: the import fails without the hook
        return
    r = _run_blocked(BLOCKED.replace("sys.meta_path.insert(0, Block())", "pass"))
    assert r.returncode == 3 and "BLOCKER-BROKEN" in r.stdout
