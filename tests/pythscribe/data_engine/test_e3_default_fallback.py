"""E3 (plan §9, owner 2026-11-03; amends spine D-7's default): `engine=wasm` falls back to CPython with a warning BY
DEFAULT. A COMPILE refusal (`COMPILE_REASONS`, plus `APPLY_ADMISSION_REASONS` on `DataFrame.apply`'s engine entry)
computes exactly `engine="python"`'s result, with a `WasmEngineFallbackWarning` naming the function, the entry and the
reason (once per (kernel, reason), never per row), counted in the batch stats; `fallback="raise"` keeps the strict
refusal. A DATA refusal (an int64 overflow naming the row) always raises. ONE authority decides it for every entry
(`engine.offer_fallback`).

SPOTs through the SHIPPED path (the release `pyths`, wasmtime, pandas / polars), every entry x {a kernel using
`str.upper()` (one of the 19 UCD methods refused until MU3 lands, v0.2.11), `axis=0`, `raw=True`}, and the paired
controls: `fallback_on_data_refusal` (the authority falls back on a DATA refusal: the data-refusal SPOT goes RED) and
`fallback_silent` (no warning: the warning SPOT goes RED).

The OPEN contract question (pinned as strict xfail rows, not decided here): on the WRAPPER Series entries
(`wasm(f)(s)`, `s.pipe(wasm(f))`, `wasm(f)(pl.Series)`, `map_batches(wasm(f))`) a kernel that calls a method
DIRECTLY on its UNANNOTATED first parameter (`def up_u(s): return s.upper()`) has an undetermined K1/K2 kind (r2 B2:
a scalar annotation, `s: str`, declares the kind K1 and falls back -- test_e3_r2_findings.py), and the spine M4 review
fold S1 (R-A1-11 fail-closed) refuses it `kernel-not-compilable` with "the CPython fallback does not apply" whatever
the option. The same kernel falls back on pandas' `Series.map` engine entry, and a K1-readable spelling falls back on
every entry.
"""
from __future__ import annotations

import re
import warnings

import pytest

from conftest import gate_import

pd = gate_import("pandas")
np = gate_import("numpy")

import m4_kernels as K4  # noqa: E402
from m3_common import assert_same_series, engine_env  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.decorators import WasmEngineFallbackWarning, WasmEngineRefusal, WasmOutputOverflow  # noqa: E402

warnings.filterwarnings("ignore", category=RuntimeWarning)

# Fresh per test (`import_source`): a new function is a new WasmUdf, so "once per (kernel, reason)" never leaks.
KERNELS = '''
def up(s: str) -> str:
    return s.upper()


def up_u(s):
    return s.upper()


def up_k1(s: str) -> str:
    t = s
    return t.upper()


def row_up(row) -> str:
    return row["s"].upper()


def sq(x: int) -> int:
    return x * x


def sq_row(row) -> int:
    return row["a"] * row["a"]
'''

UCD = "kernel-not-compilable"
WORDS = ["abc", "Straße", "ǆ"]  # (CPython's `upper` maps ß -> SS and the titlecase digraph ǆ -> Ǆ)


def _mod(import_source):
    return import_source(KERNELS, "e3_kernels")


def _s():
    return pd.Series(WORDS, dtype=object)


def _df():
    return pd.DataFrame({"s": WORDS})


def _fell_back(call, *, name: str, entry: str, reason: str = UCD):
    """The result of `call` and the ONE fallback warning it emitted, which names the function, the entry and the
    reason (the refusal text, e.g. the `str` method, follows)."""
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        got = call()
    fb = [x for x in w if issubclass(x.category, WasmEngineFallbackWarning)]
    assert len(fb) == 1, [str(x.message) for x in w]
    msg = str(fb[0].message)
    assert f"`{name}`" in msg and f"entry `{entry}`" in msg and f"reason `{reason}`" in msg, msg
    return got, msg


def _refused(call, reason: str = UCD):
    with warnings.catch_warnings():
        warnings.simplefilter("error", WasmEngineFallbackWarning)  # strict: never the fallback
        with pytest.raises(WasmEngineRefusal) as ei:
            call()
    assert ei.value.reason == reason, (ei.value.reason, str(ei.value))
    return ei.value


# ------------------------------------------------------------------------------------------- the option
def test_the_option_is_python_by_default_or_raise(engine_env, import_source):
    m = _mod(import_source)
    assert E.udf_for(m.sq).fallback == "python" == E.DEFAULT_FALLBACK
    assert wasm(m.sq) is wasm(m.sq, fallback="python") is wasm(m.sq, fallback=None)  # ONE UDF, one compile cache
    assert wasm(m.sq, fallback="raise").fallback == "raise" and wasm(m.sq, fallback="raise") is not wasm(m.sq)
    with pytest.raises(ValueError, match="'python'.*'raise'"):
        wasm(m.sq, fallback="numpy")


# ------------------------------------------------------------------- every entry x the UCD `str.upper()` kernel
def _ucd_entries(m):
    """(entry id, the engine call, the engine="python" result, the warning's function and entry, the strict call)."""
    pl = None
    try:
        import polars as pl  # noqa: F811
    except ImportError:  # pragma: no cover - polars is a REQUIRED oracle under PYTHSCRIBE_REQUIRE_ORACLE
        pass
    st = wasm(fallback="raise")
    rows = [
        ("Series.map engine=wasm", lambda: _s().map(m.up, engine=wasm), lambda: _s().map(m.up), "up", "Series.map",
         lambda: _s().map(m.up, engine=st)),
        ("wasm(f)(s)", lambda: wasm(m.up_k1)(_s()), lambda: _s().map(m.up_k1), "up_k1", "udf.series",
         lambda: wasm(m.up_k1, fallback="raise")(_s())),
        ("s.pipe(wasm(f))", lambda: _s().pipe(wasm(m.up_k1)), lambda: _s().map(m.up_k1), "up_k1", "udf.series",
         lambda: _s().pipe(wasm(m.up_k1, fallback="raise"))),
        ("DataFrame.apply axis=1 engine=wasm", lambda: _df().apply(m.row_up, axis=1, engine=wasm),
         lambda: _df().apply(m.row_up, axis=1), "row_up", "engine.apply.rows",
         lambda: _df().apply(m.row_up, axis=1, engine=st)),
        ("wasm(g)(df)", lambda: wasm(m.row_up)(_df()), lambda: _df().apply(m.row_up, axis=1), "row_up",
         "engine.apply.rows", lambda: wasm(m.row_up, fallback="raise")(_df())),
    ]
    if pl is not None:
        ps = lambda: pl.Series("s", WORDS)  # noqa: E731
        rows += [
            ("wasm(f)(pl.Series)", lambda: wasm(m.up_k1)(ps()),
             lambda: ps().map_elements(m.up_k1, return_dtype=pl.String), "up_k1", "udf.polars",
             lambda: wasm(m.up_k1, fallback="raise")(ps())),
            ("map_batches(wasm(f))",
             lambda: pl.DataFrame({"s": WORDS}).select(pl.col("s").map_batches(wasm(m.up_k1), return_dtype=pl.String)
                                                       ).to_series(),
             lambda: ps().map_elements(m.up_k1, return_dtype=pl.String), "up_k1", "udf.polars", None),
        ]
    return rows


UCD_IDS = ["series_map", "wrapper_series", "pipe", "apply_rows", "wrapper_frame", "wrapper_polars", "map_batches"]


def _values(x):
    return x.tolist() if hasattr(x, "tolist") else x.to_list()


@pytest.mark.parametrize("i", range(len(UCD_IDS)), ids=UCD_IDS)
def test_a_ucd_str_method_runs_cpython_with_the_warning_on_every_entry(engine_env, import_source, allow_fallback, i):
    m = _mod(import_source)
    rows = _ucd_entries(m)
    if i >= len(rows):
        pytest.skip("polars is not installed")
    _check_ucd_entry(m, rows[i])


def _check_ucd_entry(m, row):
    """THE SPOT of one entry (its paired control runs this same check under `fallback_silent`)."""
    name, call, oracle, fn, entry, _ = row
    got, msg = _fell_back(call, name=fn, entry=entry)
    want = oracle()
    if hasattr(want, "dtype") and isinstance(want, pd.Series):
        assert_same_series(got, want)  # exactly engine="python"'s result: values, types, dtype, index, name
    else:
        assert got.dtype == want.dtype and got.name == want.name, (got, want)
    assert _values(got) == _values(want) == ["ABC", "STRASSE", "Ǆ"], (name, _values(got))
    assert "`.upper()`" in msg, msg  # the refusal reason names the str method
    u = E.udf_for(getattr(m, fn))
    assert u.fallbacks == 1 and u.last_fallback_reason == UCD and u.batch_crossings == 0, name
    assert u.last_timing["fallbacks"] == 1 and u.last_timing["crossings"] == 0  # counted in the batch stats


@pytest.mark.parametrize("i", range(len(UCD_IDS) - 1), ids=UCD_IDS[:-1])
def test_fallback_raise_reproduces_the_refusal(engine_env, import_source, i):
    m = _mod(import_source)
    rows = _ucd_entries(m)
    if i >= len(rows):
        pytest.skip("polars is not installed")
    e = _refused(rows[i][5])
    assert "`.upper()`" in str(e) and "reads the Unicode database" in str(e), str(e)


def test_fallback_raise_reproduces_the_refusal_through_map_batches(engine_env, import_source):
    """polars re-raises a UDF's exception as its own error type: the refusal text survives, not the class."""
    pl = gate_import("polars")
    m = _mod(import_source)
    with pytest.raises(Exception, match=re.escape("`.upper()`")):
        pl.DataFrame({"s": WORDS}).select(pl.col("s").map_batches(wasm(m.up_k1, fallback="raise"),
                                                                  return_dtype=pl.String))


# --------------------------------------------------------------------- the DataFrame.apply admission findings
@pytest.mark.parametrize("kw,reason", [({"axis": 0}, "apply-axis-not-rows"), ({"axis": 1, "raw": True}, "apply-raw")],
                         ids=["axis0", "raw"])
def test_apply_admission_findings_run_pandas_own_path_with_the_warning(engine_env, allow_fallback, kw, reason):
    df = pd.DataFrame({"a": [1, 5], "b": [2, 0]})
    f = K4.colsum if kw["axis"] == 0 else K4.rawsum
    E.udf_for(f)._fallback_warned.discard(reason)  # (a module kernel: this SPOT's own first warning)
    got, msg = _fell_back(lambda: df.apply(f, engine=wasm, **kw), name=f.__name__, entry="engine.apply", reason=reason)
    assert_same_series(got, df.apply(f, **kw))  # pandas' own engine="python" result
    _refused(lambda: df.apply(f, engine=wasm(fallback="raise"), **kw), reason)


def test_an_admission_reason_falls_back_on_the_engine_apply_entry_only(allow_fallback):
    """The authority's reason set is per entry: `apply-axis-not-rows` / `apply-raw` are compile findings of
    `DataFrame.apply`'s engine entry only (pandas' own path is their oracle), never of another entry."""
    u = E.WasmUdf(K4.colsum)
    e = E._refuse("x", "apply-raw")
    assert not E.offer_fallback(u, e, "udf.series", E.COMPILE)
    assert not E.offer_fallback(u, e, E.FRAME_ENTRY, E.COMPILE)
    with pytest.warns(WasmEngineFallbackWarning):
        assert E.offer_fallback(u, e, E.APPLY_ENTRY, E.COMPILE)
    assert not E.offer_fallback(u, E._refuse("x", UCD), "udf.series", E.DATA)  # never the DATA phase
    assert not E.offer_fallback(E.WasmUdf(K4.colsum, fallback="raise"), e, E.APPLY_ENTRY, E.COMPILE)


# ------------------------------------------------------------------------------- once per (kernel, reason)
def test_the_warning_is_once_per_kernel_and_reason_and_every_fallback_is_counted(engine_env, import_source,
                                                                                  allow_fallback):
    m = _mod(import_source)
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        for _ in range(3):
            assert _s().map(m.up, engine=wasm).tolist() == ["ABC", "STRASSE", "Ǆ"]
            assert _df().apply(m.row_up, axis=1, engine=wasm).tolist() == ["ABC", "STRASSE", "Ǆ"]
    msgs = [str(x.message) for x in w if issubclass(x.category, WasmEngineFallbackWarning)]
    assert len(msgs) == 2 and "`up`" in msgs[0] and "`row_up`" in msgs[1], msgs  # one per kernel, not per call
    assert E.udf_for(m.up).fallbacks == 3 and E.udf_for(m.row_up).fallbacks == 3  # every call counted


# ---------------------------------------------------------------------------- a DATA refusal always raises
def _data_refusals(m):
    yield "Series.map", lambda: pd.Series([3, 3_037_000_500]).map(m.sq, engine=wasm)
    yield "wasm(f)(s)", lambda: wasm(m.sq)(pd.Series([3, 3_037_000_500]))
    yield "apply rows", lambda: pd.DataFrame({"a": [3, 3_037_000_500]}).apply(m.sq_row, axis=1, engine=wasm)
    try:
        import polars as pl
    except ImportError:  # pragma: no cover
        return
    yield "wasm(f)(pl.Series)", lambda: wasm(m.sq)(pl.Series("x", [3, 3_037_000_500]))


def test_a_data_refusal_still_raises_under_the_default(engine_env, import_source):
    m = _mod(import_source)
    _check_data_refusals(m)
    # liveness: the twin that does not overflow runs COMPILED on the same kernels
    assert pd.Series([3, 4]).map(m.sq, engine=wasm).tolist() == [9, 16] and E.udf_for(m.sq).batch_crossings >= 1


def _check_data_refusals(m):
    """THE SPOT (its paired control runs this same check under `fallback_on_data_refusal`)."""
    for name, call in _data_refusals(m):
        with warnings.catch_warnings():
            warnings.simplefilter("error", WasmEngineFallbackWarning)
            with pytest.raises(WasmOutputOverflow) as ei:
                call()
        assert ei.value.reason == "output-int64-overflow" and ei.value.row == 1, (name, str(ei.value))
    assert E.udf_for(m.sq).fallbacks == 0 and E.udf_for(m.sq_row).fallbacks == 0


# ----------------------------------------------------------------------------------------- the paired controls
def test_control_falling_back_on_a_data_refusal_is_red(engine_env, import_source, monkeypatch, allow_fallback):
    """RED as required: with the authority deciding without the phase / the reason (`fallback_on_data_refusal`), the
    overflow of every entry above is answered by CPython's unbounded int instead of the row-naming refusal."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "fallback_on_data_refusal")
    m = _mod(import_source)
    # THE SPOT goes RED: its strict filter turns the fallback's warning (reason `output-int64-overflow`) into an
    # error, or (no warning) its `pytest.raises(WasmOutputOverflow)` does not raise
    with pytest.raises((pytest.fail.Exception, WasmEngineFallbackWarning), match="DID NOT RAISE|output-int64-overflow"):
        _check_data_refusals(m)
    for name, call in _data_refusals(m):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                got = call()
            except Exception as e:  # noqa: BLE001
                got = e
        # never the row-naming refusal the data-refusal SPOT above requires: a value (CPython's big int on the pandas
        # Series entries; on the row entry pandas' int64 row WRAPS to -9223372036709301616 -- the silent wrong value
        # the DATA refusal exists to prevent) or, on polars, map_elements' own Int64 schema error
        assert not isinstance(got, WasmOutputOverflow), (name, got)
        if not isinstance(got, Exception):
            v = _values(got)
            assert v[0] == 9 and v[1] in (3_037_000_500 ** 2, 3_037_000_500 ** 2 - 2 ** 64), (name, v)


def test_control_a_silent_fallback_is_red(engine_env, import_source, monkeypatch, allow_fallback):
    """RED as required: with the warning dropped (`fallback_silent`) the UCD kernel still computes CPython's value
    but nothing says so -- the warning SPOT above would fail."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "fallback_silent")
    m = _mod(import_source)
    for row in _ucd_entries(m):
        with pytest.raises(AssertionError):
            _check_ucd_entry(m, row)  # THE SPOT goes RED on every entry
    m = import_source(KERNELS, "e3_kernels_silent")  # fresh kernels: nothing warned yet
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        assert _s().map(m.up, engine=wasm).tolist() == ["ABC", "STRASSE", "Ǆ"]
    assert not [x for x in w if issubclass(x.category, WasmEngineFallbackWarning)]
    assert E.udf_for(m.up).fallbacks == 1  # (still counted: only the warning is dropped)


# ------------------------------------------------------------- the open contract question (pinned, not decided)
OPEN_Q = ("OPEN contract question (E3 vs spine M4 review fold S1, R-A1-11; owner: strict for v0.2.11): a method "
          "called directly on an UNANNOTATED first parameter leaves the wrapper's K1/K2 kind undetermined, which "
          "fails closed (no fallback, no oracle known)")


@pytest.mark.xfail(strict=True, raises=Exception, reason=OPEN_Q)
@pytest.mark.parametrize("entry", ["wrapper_series", "pipe", "wrapper_polars", "map_batches"])
def test_open_question_a_direct_method_call_on_the_wrapper_falls_back(engine_env, import_source, allow_fallback, entry):
    m = _mod(import_source)
    assert E.udf_for(m.up_u).kernel_kind() == "undetermined"
    pl = gate_import("polars")
    call = {"wrapper_series": lambda: wasm(m.up_u)(_s()), "pipe": lambda: _s().pipe(wasm(m.up_u)),
            "wrapper_polars": lambda: wasm(m.up_u)(pl.Series("s", WORDS)),
            "map_batches": lambda: pl.DataFrame({"s": WORDS}).select(
                pl.col("s").map_batches(wasm(m.up_u), return_dtype=pl.String)).to_series()}[entry]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", WasmEngineFallbackWarning)
        assert _values(call()) == ["ABC", "STRASSE", "Ǆ"]


def test_open_question_today_the_wrapper_refuses_it_naming_why(engine_env, import_source):
    """What ships today for the open question: loud, and the message says the fallback does not apply."""
    m = _mod(import_source)
    e = _refused(lambda: wasm(m.up_u)(_s()))
    assert "kind is undetermined" in str(e) and "fallback does not apply" in str(e), str(e)
