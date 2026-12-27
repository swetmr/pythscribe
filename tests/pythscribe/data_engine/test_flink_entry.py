"""The PyFlink entry's adapters in-process (no JVM): a GENERATED edge sweep against the plain function on this host.

Generator: (every kernel of `flink_kernels` + the raising / None-returning / non-numeric bodies) x (the value catalogue
of a Flink numeric column, plus the kinds the entry must refuse) x (the scalar form, called per value; the vectorised
form, called on Series of every numpy dtype the reader admits and of the dtypes it refuses). Observables per cell: the
value (`type`, `repr`, the sign of zero and NaN, None vs NaN), the Series dtype, the exception class and message, and
what the adapter did (compiled / NULL row / refused with which reason). The oracle: the same function, `f(*values)`
per row and `s.map(f)` per Series, on this interpreter.

Paired controls (test faults; each must turn generated rows RED): `flink_kind_unchecked`, `flink_never_compiled`,
`flink_null_to_kernel`, `flink_result_dtype`, `flink_refusal_unasked`, `flink_kernel_exception`, and the scalar
export's own `status_drop`."""
from __future__ import annotations

import datetime
import decimal
import math
import warnings

import pytest

from conftest import gate_import

pd = gate_import("pandas")
np = gate_import("numpy")

import flink_kernels as K  # noqa: E402
from m3_common import engine_env  # noqa: E402,F401
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.data import flink  # noqa: E402
from pythscribe.data import remote as R  # noqa: E402

NAN, INF = float("nan"), float("inf")


class IntSub(int):
    pass


class FloatSub(float):
    pass


INTS = [0, 1, -1, 7, -7, 3, 101, 2 ** 31, 2 ** 53, 2 ** 53 + 1, 3037000499, 2 ** 62, 2 ** 63 - 1, -(2 ** 63)]
FLOATS = [0.0, -0.0, 0.5, -0.5, 2.5, -2.5, 1e300, -1e300, 5e-324, INF, -INF, NAN, -NAN, 9007199254740993.0, 101.0]
BOOLS = [True, False]
REFUSED_VALUES = ["a", "", b"x", decimal.Decimal("1.5"), datetime.datetime(2024, 1, 5), datetime.date(2024, 1, 5),
                  [1], {"a": 1}, (1, 2), IntSub(3), FloatSub(2.5), complex(1, 2)]
SCALAR_VALUES = INTS + FLOATS + BOOLS + [None] + REFUSED_VALUES
KERNELS = K.EQUAL_KERNELS + [K.zdiv, K.none_neg, K.as_str, K.lbl, K.sq0]
# the two-argument scalar form: every pair of a small catalogue (numeric kinds, NULL, refused kinds)
PAIR_VALUES = [1.5, -0.0, NAN, 2 ** 53 + 1, -7, True, None, "a", decimal.Decimal("2"), IntSub(4)]
PAIRS = [(x, y) for x in PAIR_VALUES for y in PAIR_VALUES]

# the vectorised form: (dtype, values) admitted, and the dtypes refused
SERIES_ADMITTED = {
    "int64": INTS, "int32": [0, 5, -5, 2 ** 31 - 1, -(2 ** 31)], "int8": [0, 1, -128, 127], "uint8": [0, 255, 7],
    "uint64": [0, 1, 2 ** 63 - 1], "float64": FLOATS, "float32": [0.0, -0.0, 0.5, 3.25, INF, NAN], "bool": BOOLS,
}
SERIES_REFUSED = {
    "object": [1.5, None, 2.0], "str": ["a", "b"], "Int64": [1, None, 3], "Float64": [1.5, None], "boolean": [True, None],
    "datetime64[ns]": [datetime.datetime(2024, 1, 5)], "category": [1.0, 2.0], "float16": [1.0, 2.5],
    "complex128": [1 + 2j],
}


# arguments that are not a pandas Series (PyFlink never hands one, the entry still refuses it by name)
NOT_A_SERIES = {"ndarray": [1.5, -0.0], "list": [1.5, 2.0]}
NOT_A_SERIES_MAKE = {"ndarray": lambda v: np.array(v), "list": lambda v: list(v)}


def key(v):
    if v is None:
        return ("None",)
    if isinstance(v, float):
        return (type(v).__name__, repr(v), math.copysign(1.0, v))
    if isinstance(v, (np.floating,)):
        return (type(v).__name__, repr(float(v)), math.copysign(1.0, float(v)))
    return (type(v).__name__, repr(v))


def outcome(fn):
    """(kind, observable): a value's key, or the exception's class and message."""
    try:
        r = fn()
    except Exception as e:  # noqa: BLE001 -- the exception IS the observable
        return ("raise", type(e).__name__, str(e))
    if isinstance(r, pd.Series):
        return ("series", str(r.dtype), tuple(key(v) for v in r.tolist()))
    return ("value", key(r))


def _fresh():
    with E._UDFS_LOCK:
        E._UDFS.clear()
    R.clear_cache()  # the worker-process compile-outcome table (remote.py contract item 4)


def scalar_cells():
    """Every (kernel, row) cell of the scalar form: (cell, oracle outcome, adapter outcome, what the adapter did); a
    row is the tuple of the UDF's argument values."""
    out = []
    for f, rows in [(f, [(v,) for v in SCALAR_VALUES]) for f in KERNELS] + [(K.add2, PAIRS)]:
        a = flink.scalar_adapter(f)
        for v in rows:
            before, fb = a.stats.as_dict(), a.udf.fallbacks
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                got = outcome(lambda: a(*v))
            after = a.stats.as_dict()
            # a fallback is read from THE authority's own record on the UDF (`offer_fallback` -> `_record`), never
            # from the adapter's counters: a refusal that bypasses the authority is not a fallback
            did = ("compiled" if after["compiled_rows"] > before["compiled_rows"] else
                   "null" if after["null_rows"] > before["null_rows"] else
                   f"fallback:{a.udf.last_fallback_reason}" if a.udf.fallbacks > fb else
                   "raised")
            out.append(((f.__name__, v), outcome(lambda: f(*v)), got, did, [str(x.message) for x in w]))
    return out


def series_cells():
    out = []
    for f in KERNELS:
        a = flink.vectorized_adapter(f)
        for dt, vals in list(SERIES_ADMITTED.items()) + list(SERIES_REFUSED.items()) + list(NOT_A_SERIES.items()):
            try:
                s = NOT_A_SERIES_MAKE[dt](vals) if dt in NOT_A_SERIES else pd.Series(vals, dtype=dt)
            except (TypeError, ValueError):
                continue
            before, fb = a.stats.as_dict(), a.udf.fallbacks
            with warnings.catch_warnings(record=True):
                warnings.simplefilter("always")
                got = outcome(lambda: a(s))
            after = a.stats.as_dict()
            did = ("compiled" if after["compiled_rows"] > before["compiled_rows"] else
                   f"fallback:{a.udf.last_fallback_reason}" if a.udf.fallbacks > fb else
                   "raised")
            out.append(((f.__name__, dt), outcome(lambda: pd.Series.map(s, f)), got, did))
    return out


def _numeric(v) -> bool:
    return v is not None and type(v) in (int, float, bool)


def _row_numeric(row) -> bool:
    return all(_numeric(v) for v in row)


def _same_raise(oracle, got) -> bool:
    return oracle[0] == got[0] == "raise" and oracle[1] == got[1] and oracle[2] == got[2]


def _loud_refusal(oracle, got) -> bool:
    """A cell where the engine refused LOUDLY (int64 overflow, a value the kernel's lane cannot load) where CPython
    returns, or ahead of CPython's own exception at a later row (the batch stops at its first failing row): the
    documented value-domain contract, never a silent value."""
    return got[0] == "raise" and got[1] in (
        "OverflowError", "WasmOutputOverflow", "ServerFfiError", "WasmEngineRefusal")


def check_scalar(cells):
    bad = []
    for cell, oracle, got, did, msgs in cells:
        row = cell[1]
        # one row has no "later row" to stop ahead of: where CPython RAISES for the row, the adapter raises CPython's
        # own exception (flink.py: `_cpython_exception`, type AND message); a loud refusal stands only where CPython
        # returns a value. (sweep5 #565: the kernel's generated raises now carry CPython's message, so the
        # flink_kernel_exception control's only witness is a row whose kernel refusal differs from CPython's raise.)
        if not (oracle == got or (oracle[0] != "raise" and _loud_refusal(oracle, got))):
            bad.append((cell, "value", oracle, got, did))
            continue
        odd =any(v is not None and not _numeric(v) for v in row)
        if odd and did != f"fallback:{flink.KIND_REASON}":
            bad.append((cell, "a non-numeric value must be refused", did))
        if not odd and any(v is None for v in row) and did != "null":
            bad.append((cell, "a NULL row must run on CPython", did))
        if _row_numeric(row) and did.startswith("fallback:") and did[9:] not in E.COMPILE_REASONS:
            bad.append((cell, "a numeric row fell back for a non-compile reason", did))
    return bad


def check_series(cells):
    bad = []
    for cell, oracle, got, did in cells:
        if not (oracle == got or _loud_refusal(oracle, got)):
            bad.append((cell, "value", oracle, got, did))
        if (cell[1] in SERIES_REFUSED or cell[1] in NOT_A_SERIES) and did != f"fallback:{flink.KIND_REASON}":
            bad.append((cell, "a non-numpy-numeric Series must be refused", did))
    return bad


@pytest.fixture
def sweep(engine_env, allow_fallback):
    _fresh()
    yield
    _fresh()


def test_flink_scalar_sweep_equals_plain_function(sweep):
    cells = scalar_cells()
    bad = check_scalar(cells)
    assert not bad, f"{len(bad)} of {len(cells)} scalar cells: {bad[:5]}"
    compiled = sum(1 for c in cells if c[3] == "compiled")
    assert len(cells) >= 600 and compiled >= 150, (len(cells), compiled)  # anti-vacuity: the kernel really ran


def test_flink_pandas_sweep_equals_series_map(sweep):
    cells = series_cells()
    bad = check_series(cells)
    assert not bad, f"{len(bad)} of {len(cells)} Series cells: {bad[:5]}"
    compiled = sum(1 for c in cells if c[3] == "compiled")
    assert len(cells) >= 300 and compiled >= 60, (len(cells), compiled)


def test_flink_refusals_are_loud_and_named(sweep):
    a = flink.scalar_adapter(K.dec_float)
    with pytest.warns(Warning, match=r"flink\.scalar.*flink-kind-not-numeric.*Decimal"):
        assert a(decimal.Decimal("2")) == K.dec_float(decimal.Decimal("2"))
    v = flink.vectorized_adapter(K.add2)
    s = pd.Series([1.5, -0.0])
    with pytest.warns(Warning, match=r"flink\.pandas.*flink-multi-column"):
        r = v(s, s)
    assert [key(x) for x in r] == [key(K.add2(x, x)) for x in s]
    n = flink.vectorized_adapter(K.none_neg)
    s = pd.Series([1.0, -2.0, 3.0])
    with pytest.warns(Warning, match=r"flink-result-missing"):
        r = n(s)
    assert str(r.dtype) == str(s.map(K.none_neg).dtype) and [key(x) for x in r] == [key(x) for x in s.map(K.none_neg)]


def test_flink_strict_mode_raises_the_refusal(sweep):
    from pythscribe.decorators import WasmEngineRefusal

    with pytest.raises(WasmEngineRefusal, match="flink-kind-not-numeric"):
        flink.scalar_adapter(K.dbl, fallback="raise")("x")
    with pytest.raises(WasmEngineRefusal, match="flink-kind-not-numeric"):
        flink.vectorized_adapter(K.dbl, fallback="raise")(pd.Series(["x"]))
    with pytest.raises(WasmEngineRefusal, match="flink-multi-column"):
        flink.vectorized_adapter(K.add2, fallback="raise")(pd.Series([1.0]), pd.Series([2.0]))
    # a COMPILE refusal (the kernel itself) in strict mode raises on both forms
    with pytest.raises(WasmEngineRefusal, match="cannot be compiled"):
        flink.scalar_adapter(K.as_str_refused, fallback="raise")(3)
    with pytest.raises(WasmEngineRefusal, match="cannot be compiled"):
        flink.vectorized_adapter(K.as_str_refused, fallback="raise")(pd.Series([3], dtype="int64"))
    assert repr(flink.scalar_adapter(K.dbl)) == "<ScalarAdapter dbl>"


def test_flink_spot_null_rows_and_empty_batch(sweep):
    a = flink.scalar_adapter(K.dbl_n)
    assert a(None) == -1.0 and a(2.0) == 5.0
    assert a.stats.null_rows == 1 and a.stats.compiled_rows == 1
    v = flink.vectorized_adapter(K.dbl)
    e = pd.Series([], dtype="float64")
    assert str(v(e).dtype) == str(e.map(K.dbl).dtype) and v.stats.compiled_calls == 0
    with pytest.raises(TypeError) as got:
        flink.scalar_adapter(K.dbl)(None)
    with pytest.raises(TypeError) as want:
        K.dbl(None)
    assert str(got.value) == str(want.value)


def test_flink_spot_pickle_round_trip(sweep):
    """The adapter travels as PyFlink pickles it: one `remote.Shipment` (the function, the oracle, beside its bound text)."""
    import pickle

    for f, x in ((K.loop, 3.0), (K.dec_float, decimal.Decimal("1.25"))):
        a = pickle.loads(pickle.dumps(flink.scalar_adapter(f)))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            assert key(a(x)) == key(f(x))
    from pythscribe.decorators import WasmEngineRefusal

    strict = pickle.loads(pickle.dumps(flink.scalar_adapter(K.dbl, fallback="raise")))
    with pytest.raises(WasmEngineRefusal, match="flink-kind-not-numeric"):
        strict("x")  # the strict mode travels with the UDF
    b = pickle.loads(pickle.dumps(flink.vectorized_adapter(K.loop)))
    s = pd.Series([0.5, -0.0, NAN])
    assert [key(x) for x in b(s)] == [key(x) for x in s.map(K.loop)] and b.stats.compiled_rows == 3


def test_flink_spot_engine_pickle_unavailable(sweep):
    """A function without a readable source (defined by `exec`) still travels: the shipment carries the function and
    no text (the driver could not bind one); the worker cannot bind one either, so every row is a LOUD binding refusal
    and runs on CPython."""
    ns: dict = {}
    exec(compile("def nosrc(x: float) -> float:\n    return x * 2.0\n", "<no file>", "exec"), ns)
    for make, arg, want in ((flink.scalar_adapter, 1.5, 3.0),
                            (flink.vectorized_adapter, pd.Series([1.5, -0.0]), [3.0, -0.0])):
        _fresh()  # one warning per (UDF, reason): each form gets its own UDF
        a = make(ns["nosrc"])
        state = a.__getstate__()["ship"].__getstate__()
        assert state["text"] is None and state["fn"] is ns["nosrc"] and state["driver_refusal"][0]
        b = type(a).__new__(type(a))
        b.__setstate__(a.__getstate__())
        with pytest.warns(Warning, match="ran on the CPython oracle"):
            got = b(arg)
        assert [key(x) for x in (got if isinstance(got, pd.Series) else [got])] == [
            key(x) for x in (want if isinstance(want, list) else [want])]
        assert b.stats.compiled_rows == 0 and b.udf.fallbacks >= 1


def _compile_calls(monkeypatch) -> list:
    calls: list = []
    real = E.compile_engine

    def counted(*a, **kw):
        calls.append(a[0])
        return real(*a, **kw)

    monkeypatch.setattr(E, "compile_engine", counted)
    return calls


def _refused_rows(n: int = 5) -> tuple:
    a, v = flink.scalar_adapter(K.as_str_refused), flink.vectorized_adapter(K.as_str_refused)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        got = [a(i) for i in range(n)] + [v(pd.Series([i], dtype="int64")).tolist() for i in range(n)]
    assert got == [K.as_str_refused(i) for i in range(n)] + [[K.as_str_refused(i)] for i in range(n)]
    return a, v


def test_flink_compile_refusal_is_remembered(sweep, monkeypatch):
    """A kernel the engine refuses is compiled ONCE per (compiler, bound text, lane signature) in a worker process
    (remote.py contract item 4), not once per row / batch / adapter; every call still asks the authority (each one is
    a counted fallback, on each adapter's own UDF)."""
    calls = _compile_calls(monkeypatch)
    a, v = _refused_rows()
    assert len(calls) == 1, calls  # the scalar `int` lane and the int64 Series' `int` lane are one key
    assert a.udf.fallbacks == 5 and v.udf.fallbacks == 5 and a.stats.fallback_calls == 5 and v.stats.fallback_calls == 5


def test_flink_transient_compile_failure_is_not_remembered(sweep, monkeypatch):
    """Only a compile REFUSAL (a reason of `COMPILE_REASONS`) is remembered; an error of the compile step itself (here
    a transient `OSError`) raises, and the next row compiles."""
    real, n = E.compile_engine, {"calls": 0}

    def flaky(*a, **kw):
        n["calls"] += 1
        if n["calls"] == 1:
            raise OSError("disk full (transient)")
        return real(*a, **kw)

    monkeypatch.setattr(E, "compile_engine", flaky)
    d = flink.scalar_adapter(K.poly_i)
    with pytest.raises(OSError):
        d(3)
    assert d(4) == K.poly_i(4) and d.stats.compiled_rows == 1


def test_flink_kind_refusal_is_remembered_per_value_types(sweep):
    from pythscribe.decorators import WasmEngineRefusal

    c, seen = flink.scalar_adapter(K.dbl, fallback="raise"), []
    for v in ("x", b"y", "z"):
        with pytest.raises(WasmEngineRefusal, match=type(v).__name__) as got:
            c(v)
        seen.append(got.value)
    assert seen[0] is seen[2] and seen[1] is not seen[0]


def test_flink_compile_refusal_cache_control_is_red(sweep, monkeypatch):
    """The process-wide outcome table's control: without it each deserialised UDF asks the compiler (its own record
    then remembers the refusal for its later rows and batches)."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "remote_refusal_recompiled")
    calls = _compile_calls(monkeypatch)
    _refused_rows()
    assert len(calls) == 2, calls  # RED: once per adapter instead of once per worker process


def test_flink_scalar_form_advises_the_batched_form(sweep):
    from pythscribe.decorators import WasmGranularityWarning

    a = flink.scalar_adapter(K.dbl)
    with pytest.warns(WasmGranularityWarning, match='func_type="pandas"'):
        assert a(2.0) == 5.0
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert a(3.0) == 7.5  # once per adapter


def test_flink_udf_needs_pyflink_lazily():
    """Nothing is imported at module import time; `flink.udf` validates its options before it imports PyFlink."""
    with pytest.raises(ValueError, match="func_type"):
        flink.udf(K.dbl, result_type=None, func_type="table")


# ------------------------------------------------------------------------------------------- paired controls
SCALAR_CONTROLS = ["flink_kind_unchecked", "flink_never_compiled", "flink_null_to_kernel", "flink_refusal_unasked",
                   "flink_kernel_exception", "status_drop"]
SERIES_CONTROLS = ["flink_kind_unchecked", "flink_never_compiled", "flink_result_dtype", "flink_refusal_unasked",
                   "batch_status_drop"]


@pytest.mark.parametrize("fault", SCALAR_CONTROLS)
def test_flink_scalar_control_is_red(sweep, monkeypatch, fault):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    try:
        cells = scalar_cells()
    except Exception:  # noqa: BLE001 -- the mutant broke the sweep itself: RED
        return
    bad = check_scalar(cells)
    compiled = sum(1 for c in cells if c[3] == "compiled")
    assert bad or compiled < 150, f"control {fault} stayed green"


@pytest.mark.parametrize("fault", SERIES_CONTROLS)
def test_flink_pandas_control_is_red(sweep, monkeypatch, fault):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    try:
        cells = series_cells()
    except Exception:  # noqa: BLE001
        return
    bad = check_series(cells)
    compiled = sum(1 for c in cells if c[3] == "compiled")
    assert bad or compiled < 60, f"control {fault} stayed green"


def test_flink_missing_result_control_is_red(sweep, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "flink_null_to_kernel")
    s = pd.Series([1.0, -2.0])
    got = outcome(lambda: flink.vectorized_adapter(K.none_neg)(s))
    assert got != outcome(lambda: s.map(K.none_neg))
