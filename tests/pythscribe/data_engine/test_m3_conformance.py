"""Spine M3 (user decision 2026-10-19; V-F1 pip arm): ONE adapter-conformance matrix and ONE status reader.

Every adapter -- the raw host-neutral `_batch.run_batch` (the Spark / Flink seam: wire columns in, a wire column
out), `s.map(f, engine=wasm)`, `wasm(f)(pd.Series)`, `wasm(f)(pl.Series)`, `map_batches(wasm(f))` and the PyFlink
vectorised entry (`flink.vectorized_adapter`) -- reaches the
kernel through `runtime._Instance.call_batch` and its outcome through `status.read_batch_status`. The matrix
(adapter x {a value, a raise, an int64 overflow, a load refusal, a None slot}) must give every adapter the SAME
outcome class. Paired control: `batch_status_drop` (an adapter path that never reads the OutRecord) turns every
non-OK cell of every adapter into a silent value (RED).
"""
from __future__ import annotations

import pytest

from conftest import gate_import

pd = gate_import("pandas")

import m3_kernels as K  # noqa: E402
from m3_common import engine_map, engine_env  # noqa: E402,F401
from pythscribe import wasm  # noqa: E402
from pythscribe.data import flink  # noqa: E402
from pythscribe.data import layout as L  # noqa: E402
from pythscribe.data._batch import run_batch  # noqa: E402

CASES = {
    # case: (kernel, values, wire tag, pandas dtype, polars dtype, expected outcome class)
    "value": (K.dbl, [1.5, 2.0], L.FLOAT64, "float64", "Float64", ("ok", [3.0, 4.0])),
    "raise": (K.zdiv, [1, 0], L.INT64, "int64", "Int64", ("raise", "ZeroDivisionError")),
    "overflow": (K.sq, [3, 3_037_000_500], L.INT64, "int64", "Int64", ("raise", "WasmOutputOverflow")),
    "load-refusal": (K.ident, [1, 2 ** 63], L.UINT64, "uint64", "UInt64", ("raise", "WasmEngineRefusal")),
}


def _raw(f, vals, tag):
    from pythscribe.data import engine as E

    u = E.udf_for(f)
    lane = {L.FLOAT64: "float", L.INT64: "int", L.UINT64: "int"}[tag]
    k = u.kernel([lane])
    res = run_batch(k.server, k.batch, [L.from_pylist("x", tag, vals)], [])
    import struct

    return list(struct.unpack(f"<{res.length}{'d' if res.type_tag == L.FLOAT64 else 'q'}", res.data))


def _per_row(a, vals):
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Warning)  # the per-row granularity advisory
        return [a(v) for v in vals]


# the adapters whose outcome the SCALAR status reader decides (`status.settle`); every other adapter is a batch one
SCALAR_PATH = frozenset({"flink.general"})
# the scalar path's own outcome where it differs by CLASS (both loud): an i64 overflow is the scalar export's channel O,
# `status.channel_o_exception` -> `OverflowError` (as `wasm(f)(x)`, the `udf.scalar` entry, raises it); the batch
# path names it `WasmOutputOverflow` (an `OverflowError` subclass); an argument outside the lane's range is refused
# at the scalar FFI boundary (`ServerFfiError`: "outside the i64 range (refused, never wrapped)"), as `udf.scalar` does,
# where the batch reader refuses the column (`WasmEngineRefusal`)
SCALAR_OUTCOME = {"overflow": ("raise", "OverflowError"), "load-refusal": ("raise", "ServerFfiError")}


def expected(a: str, c: str):
    return SCALAR_OUTCOME.get(c, CASES[c][5]) if a in SCALAR_PATH else CASES[c][5]


def _adapters():
    out = {
        "raw run_batch": lambda f, v, tag, pdt, pldt: _raw(f, v, tag),
        "Series.map engine": lambda f, v, tag, pdt, pldt: engine_map(pd.Series(v, dtype=pdt), f, engine=wasm).tolist(),
        "wasm(f)(pd.Series)": lambda f, v, tag, pdt, pldt: wasm(f)(pd.Series(v, dtype=pdt)).tolist(),
        # the PyFlink vectorised entry (pythscribe/data/flink.py): the batch PyFlink hands a pandas UDF
        "flink.pandas": lambda f, v, tag, pdt, pldt: flink.vectorized_adapter(f)(pd.Series(v, dtype=pdt)).tolist(),
        # the PyFlink scalar entry: one call per row through the scalar export (`ServerKernel.call` -> `status.settle`,
        # the SCALAR status path; every other row here reaches `read_batch_status`)
        "flink.general": lambda f, v, tag, pdt, pldt: _per_row(flink.scalar_adapter(f), v),
    }
    try:
        import polars as pl

        out["wasm(f)(pl.Series)"] = lambda f, v, tag, pdt, pldt: wasm(f)(pl.Series("x", v, dtype=getattr(pl, pldt))).to_list()
        out["map_batches"] = lambda f, v, tag, pdt, pldt: pl.DataFrame({"x": pl.Series(v, dtype=getattr(pl, pldt))}).select(
            pl.col("x").map_batches(wasm(f))).to_series().to_list()
    except ImportError:  # pragma: no cover - the polars legs need polars (conda / the oracle env)
        pass
    return out


def outcome_class(fn):
    try:
        return ("ok", fn())
    except Exception as e:  # noqa: BLE001
        return ("raise", type(e).__name__)


def matrix():
    return {(a, c): outcome_class(lambda: run(f, v, tag, pdt, pldt))
            for a, run in _adapters().items() for c, (f, v, tag, pdt, pldt, _) in CASES.items()}


def test_every_adapter_reaches_the_one_outcome(engine_env):
    m = matrix()
    for (a, c), got in m.items():
        assert got == expected(a, c), (a, c, got)
    assert len({a for a, _ in m}) >= 3 and SCALAR_PATH <= {a for a, _ in m}


def test_a_none_slot_is_one_observation_on_every_adapter(engine_env):
    got = {
        "Series.map engine": engine_map(pd.Series([1.5, None], dtype=object), K.kind, engine=wasm).tolist(),
        "wasm(f)(pd.Series)": wasm(K.kind)(pd.Series([1.5, None], dtype=object)).tolist(),
    }
    try:
        import polars as pl

        got["wasm(f, skip_nulls=False)(pl.Series)"] = wasm(K.kind, skip_nulls=False)(pl.Series("x", [1.5, None])).to_list()
    except ImportError:  # pragma: no cover
        pass
    assert all(v == [0, 2] for v in got.values()), got


def test_control_an_adapter_bypassing_the_status_reader_is_red(engine_env, monkeypatch):
    """`batch_status_drop` mutates the BATCH reader only: every batch adapter's non-OK cell turns into a silent value
    (RED), and the scalar-path adapters are untouched by it (they never visit that reader)."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "batch_status_drop")
    m = matrix()
    for (a, c), got in m.items():
        if a in SCALAR_PATH:
            assert got == expected(a, c), (a, c, got)  # not this control's path
        elif CASES[c][5][0] == "raise":
            # the record unread: no adapter raises the classified exception any more (a value or garbage): RED
            assert got != CASES[c][5], (a, c, got)


def test_control_the_scalar_status_path_is_red(engine_env, monkeypatch):
    """`status_drop` mutates the SCALAR reader (`status.settle`, reached by `ServerKernel.call`): the scalar-path
    adapters' raising cells turn into silent values (RED); the batch adapters are untouched by it."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "status_drop")
    m = matrix()
    red = 0
    for (a, c), got in m.items():
        if a not in SCALAR_PATH:
            assert got == expected(a, c), (a, c, got)  # not this control's path
        elif c in ("raise", "overflow"):
            assert got != expected(a, c), (a, c, got)
            red += 1
    assert red == 2 * len(SCALAR_PATH)


# ----------------------------------------------- review r1 B1: the 0-row cell (every adapter, every return lane)
# A 0-row column runs no chunk, so nothing but the kernel's declared `returns` lane can type the result. The raw
# seam and both polars adapters must give the annotation's lane (R-A2-10: "typed from the annotation, never Null");
# the pandas adapters must give exactly pandas' own `s.map(f)` (V-A2-9c). Kernels: one per return lane.
EMPTY_KERNELS = {"float": (K.dbl, L.FLOAT64, "float64", "Float64"),
                 "bool": (K.pos, L.FLOAT64, "float64", "Float64"),
                 "int": (K.sq, L.INT64, "int64", "Int64")}
_TAG_LANE = {L.FLOAT64: "float", L.BOOL: "bool", L.INT64: "int"}


def _pl_lane(dt) -> str:
    import polars as pl

    return {pl.Float64: "float", pl.Boolean: "bool", pl.Int64: "int"}.get(dt, f"other:{dt}")


def empty_matrix():
    from pythscribe.data import engine as E

    out = {}
    for lane, (f, tag, pdt, pldt) in EMPTY_KERNELS.items():
        def raw():
            k = E.udf_for(f).kernel([{L.FLOAT64: "float", L.INT64: "int"}[tag]])
            r = run_batch(k.server, k.batch, [L.from_pylist("x", tag, [])], [])
            return (r.length, _TAG_LANE.get(r.type_tag, f"tag:{r.type_tag}"))

        out[("raw run_batch", lane)] = (outcome_class(raw), ("ok", (0, lane)))
        oracle_pd = str(pd.Series([], dtype=pdt).map(f).dtype)
        out[("Series.map engine", lane)] = (
            outcome_class(lambda: (0, str(engine_map(pd.Series([], dtype=pdt), f, engine=wasm).dtype))), ("ok", (0, oracle_pd)))
        out[("wasm(f)(pd.Series)", lane)] = (
            outcome_class(lambda: (0, str(wasm(f)(pd.Series([], dtype=pdt)).dtype))), ("ok", (0, oracle_pd)))
        try:
            import polars as pl
        except ImportError:  # pragma: no cover
            continue

        def pls():
            r = wasm(f)(pl.Series("x", [], dtype=getattr(pl, pldt)))
            return (len(r), _pl_lane(r.dtype))

        def mb():
            r = pl.DataFrame({"x": pl.Series([], dtype=getattr(pl, pldt))}).select(
                pl.col("x").map_batches(wasm(f))).to_series()
            return (len(r), _pl_lane(r.dtype))

        out[("wasm(f)(pl.Series)", lane)] = (outcome_class(pls), ("ok", (0, lane)))
        out[("map_batches", lane)] = (outcome_class(mb), ("ok", (0, lane)))
    return out


def test_b1_a_zero_row_column_is_typed_by_the_declared_return_lane(engine_env):
    m = empty_matrix()
    bad = {k: v for k, v in m.items() if v[0] != v[1]}
    assert not bad, bad
    assert len({a for a, _ in m}) >= 3


def test_b1_spot_an_empty_polars_result_concatenates_with_a_full_one(engine_env):
    pl = gate_import("polars")
    a = wasm(K.dbl)(pl.Series("x", [], dtype=pl.Float64))
    b = wasm(K.dbl)(pl.Series("x", [1.0]))
    assert pl.concat([a, b]).to_list() == [2.0]  # pre-fix: SchemaError Float64 vs Int64


def test_b1_control_the_constant_int64_tag_is_red(engine_env, monkeypatch):
    """RED as required: the pre-fix default (`empty_result_int64_default`: every 0-row result typed INT64) breaks
    the float and bool cells of the raw seam and of both polars adapters."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "empty_result_int64_default")
    m = empty_matrix()
    # D1 r2 (Codex SHOULD-FIX): the RED must be THIS mutant's divergence, never "any outcome but the reference" (an
    # unrelated error -- e.g. every empty call raising `WasmInternalError` -- used to count as evidence). The mutant's
    # exact signature: the 0-row float/bool result typed INT64 (value `(0, "int")`) on the raw seam and the polars
    # wrapper, and polars' own return-dtype check (`InvalidOperationError`) on `map_batches`; every other cell, the int
    # lane and the pandas entries (typed by pandas' oracle dtype), keeps its reference outcome.
    want = {("raw run_batch", "float"): ("ok", (0, "int")), ("raw run_batch", "bool"): ("ok", (0, "int"))}
    try:
        import polars  # noqa: F401
    except ImportError:  # pragma: no cover
        polars = None
    if polars is not None:
        want.update({("wasm(f)(pl.Series)", "float"): ("ok", (0, "int")),
                     ("wasm(f)(pl.Series)", "bool"): ("ok", (0, "int")),
                     ("map_batches", "float"): ("raise", "InvalidOperationError"),
                     ("map_batches", "bool"): ("raise", "InvalidOperationError")})
    got = {k: v[0] for k, v in m.items() if v[0] != v[1]}
    assert got == want, m
    assert all(m[k][1] != v for k, v in want.items()), m  # each divergence differs from the reference
