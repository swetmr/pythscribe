"""PyFlink entry: scalar and vectorised (pandas) Python UDFs with an `engine=wasm` kernel inside, numeric columns only.

    from pythscribe.data import flink
    from pyflink.table import DataTypes

    @flink.udf(result_type=DataTypes.DOUBLE())                      # Flink calls it once per row
    def payoff(x: float) -> float: ...

    @flink.udf(result_type=DataTypes.DOUBLE(), func_type="pandas")  # one call per batch; the body stays ELEMENT-wise
    def payoff_v(x: float) -> float: ...

Each form computes exactly what the same function computes without the engine:

* ``func_type="general"`` (entry ``flink.scalar``): ``f(*row)`` per row. A row whose values are all exactly ``int`` /
  ``float`` / ``bool`` runs the compiled kernel (one scalar export call); a row holding SQL NULL (``None``) runs ``f``
  on CPython, as PyFlink itself does.
* ``func_type="pandas"`` (entry ``flink.pandas``): ``s.map(f)`` over the Series PyFlink hands the UDF (every row, NaN
  included, reaches ``f``). A numpy-backed numeric Series crosses into the kernel in one batch per chunk.

Any other kind (a string, decimal, temporal or nested value, a non-numpy Series dtype), more than one Series in the
pandas form, or a result with a missing slot is REFUSED with a named reason. By default the refusal is loud (one
``WasmEngineFallbackWarning`` per function and reason) and the call runs the function on CPython; with
``fallback="raise"`` the refusal raises. Every refusal is decided by the engine's one fallback authority, before any
result of the call is visible. Neither pyflink nor pandas nor numpy is imported until a UDF is built or called.
"""
from __future__ import annotations

import time
import warnings
from typing import Any, Callable

from . import engine as E, layout as L, remote as R
from ._batch import BatchStats, run_batch
from ._normalize import NormalizedColumn

SCALAR_ENTRY = "flink.scalar"
PANDAS_ENTRY = "flink.pandas"
KIND_REASON = "flink-kind-not-numeric"
MULTI_REASON = "flink-multi-column"
MISSING_REASON = "flink-result-missing"
FUNC_TYPES = ("general", "pandas")

_NUMERIC = (int, float, bool)
# a numpy dtype name -> its wire type tag (float16 and complex have no lane)
_NP_TAG = {"int8": L.INT8, "int16": L.INT16, "int32": L.INT32, "int64": L.INT64, "uint8": L.UINT8,
           "uint16": L.UINT16, "uint32": L.UINT32, "uint64": L.UINT64, "float32": L.FLOAT32, "float64": L.FLOAT64,
           "bool": L.BOOL}
_RESULT_NP = {L.INT64: "<i8", L.FLOAT64: "<f8"}


def _fault() -> str | None:
    from ..runtime import status as _status

    return _status._fault()


def _refusal(message: str, reason: str) -> BaseException:
    return E._refuse(f"engine=wasm (Flink): {message} [{reason}]", reason)


def _kind(v: Any) -> str:
    t = type(v)
    return f"{t.__module__}.{t.__qualname__}" if t.__module__ != "builtins" else t.__qualname__


class FlinkStats:
    """What one adapter did: rows / calls that ran the compiled kernel, rows handed to CPython because they hold SQL
    NULL, calls that fell back (with the last reason), and the batch crossings of the pandas form."""

    __slots__ = ("compiled_calls", "compiled_rows", "null_rows", "fallback_calls", "fallback_reason", "crossings")

    def __init__(self) -> None:
        self.compiled_calls = self.compiled_rows = self.null_rows = self.fallback_calls = self.crossings = 0
        self.fallback_reason: str | None = None

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__slots__}


class _Adapter:
    """The callable PyFlink pickles and calls. It travels as ONE `remote.Shipment` (the remote-worker transport, whose
    docstring is the contract): the user's function itself, pickled exactly as plain PyFlink pickles a UDF (it is the
    CPython oracle of every row this entry does not compile), beside the kernel text the driver bound; each worker
    binds the text to the function IT resolved before compiling, and every refusal there falls back to that function
    (or raises under `fallback="raise"`). Compile outcomes are cached per worker process by (compiler, bound text,
    lanes); counters, warnings and the binding verdict are per deserialised adapter."""

    entry = ""

    def __init__(self, fn: Callable, *, fallback: str | None = None, fuel: int | None = None) -> None:
        self.ship = R.Shipment(fn, fallback=fallback, fuel=fuel)
        self._init_local()

    def _init_local(self) -> None:
        self.stats = FlinkStats()
        self._kind_refusals: dict = {}
        self._null_run = E._WorkerRun(False, "binding-not-modelled")  # (SQL NULL and an empty batch: CPython's in both modes)
        self._learn_run = E._WorkerRun(True)

    @property
    def python_fn(self) -> Callable:
        return self.ship.python_fn

    @property
    def udf(self) -> Any:
        return self.ship.udf

    def __getstate__(self) -> dict:
        return {"ship": self.ship}

    def __setstate__(self, state: dict) -> None:
        self.ship = state["ship"]
        self._init_local()

    def _kernel(self, lanes: list, observed: str | None = None) -> Any:
        """The engine kernel for `lanes`, or None when THE authority routes this call to CPython (counted)."""
        k, reason = self.ship.kernel(lanes, entry=self.entry, observed=observed)
        if k is None:
            self._count_fallback(reason)
        return k

    def _refused(self, e: BaseException) -> None:
        """THE authority's verdict on a refusal of this call: return to run CPython (counted), or raise it."""
        if _fault() == "flink_refusal_unasked":
            self._count_fallback(getattr(e, "reason", None))  # mutant: the authority is not asked (never raises)
            return
        self._count_fallback(self.ship.refuse(e, entry=self.entry))

    def _body(self, fn: Callable, args: tuple) -> Any:
        """The Python body answers this call, which the authority routed to it."""
        return _run_body(E._WorkerRun(self.udf.fallback == "raise", self.stats.fallback_reason), fn, args, {})

    def _count_fallback(self, reason: str | None) -> None:
        self.stats.fallback_calls += 1
        self.stats.fallback_reason = reason

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.ship.name}>"


class ScalarAdapter(_Adapter):
    """``func_type="general"``: called once per row with the row's Python values (every argument column)."""

    entry = SCALAR_ENTRY

    def __call__(self, *values: Any) -> Any:
        f = self.python_fn
        fault = _fault()
        odd = [v for v in values if v is not None and type(v) not in _NUMERIC]
        if odd and fault != "flink_kind_unchecked":  # (mutant: any value reaches the kernel's lane derivation)
            kinds = tuple(type(v) for v in values)
            e = self._kind_refusals.get(kinds)  # one refusal per value-type signature, asked about on every row
            if e is None:
                e = self._kind_refusals[kinds] = _refusal(
                    f"`{self.ship.name}` takes a {_kind(odd[0])} value; the Flink entry compiles numeric (int / float / "
                    "bool) columns only", KIND_REASON)
            self._refused(e)
            return self._body(f, values)
        if not values or (any(v is None for v in values) and fault != "flink_null_to_kernel"):
            self.stats.null_rows += 1 if values else 0
            return _run_body(self._null_run, f, values, {})  # SQL NULL: CPython's own `f(None)`, as plain PyFlink calls it
        if fault == "flink_never_compiled":
            return f(*values)  # mutant: the engine never runs (CPython vs CPython)
        k = self._kernel([type(v).__name__ for v in values])
        if k is None or k.scalar_export is None:
            return _run_body(self._null_run, f, values, {}) if k is not None else self._body(f, values)
        self._advise_once()
        own = None
        try:
            out = k.server.call(k.scalar_export, None, list(values)).value
        except Exception as e:  # the row raised: CPython's own exception for it (type AND message, D-M3-3)
            own = None if fault == "flink_kernel_exception" else _cpython_exception(f, values, self._learn_run)
            if own is None:
                raise  # CPython returns a value here: the kernel's own refusal stands (loud, never a value)
        if own is not None:
            raise own  # raised outside the handler: no `__context__` from the kernel's exception
        self.stats.compiled_calls += 1
        self.stats.compiled_rows += 1
        return out

    def _advise_once(self) -> None:
        """ADVISORY (never a value or an admission decision): PyFlink calls a general UDF once per row, so every row
        crosses into the kernel on its own; one warning per adapter per process names the batched form."""
        if getattr(self, "_advised", False):
            return
        self._advised = True
        try:
            warnings.warn(f"engine=wasm (Flink): `{self.ship.name}` is a func_type=\"general\" UDF, which PyFlink calls "
                          "once per row, so each row crosses into the kernel separately (the slowest configuration); "
                          "func_type=\"pandas\" crosses once per Arrow batch", E._errors().WasmGranularityWarning,
                          stacklevel=3)
        except Exception:  # noqa: BLE001 -- advisory: `-W error` turns it into an exception; never into the call
            pass


class VectorizedAdapter(_Adapter):
    """``func_type="pandas"``: called once per batch with one pandas Series per argument column."""

    entry = PANDAS_ENTRY

    def __call__(self, *series: Any) -> Any:
        fault = _fault()
        if len(series) != 1:
            self._refused(_refusal(f"`{self.ship.name}` takes {len(series)} columns; the vectorised Flink entry "
                                   "compiles one-column functions (every column reaches the CPython function; "
                                   "func_type=\"general\" compiles several)", MULTI_REASON))
            return self._body(self._elementwise, series)
        s = series[0]
        why = None if fault == "flink_kind_unchecked" else _not_numeric(s)
        if why is not None:
            self._refused(_refusal(f"`{self.ship.name}` reads {why}; the Flink entry compiles numpy-backed numeric "
                                   "(int / uint / float32 / float64 / bool) columns only", KIND_REASON))
            return self._body(self._elementwise, series)
        if len(s) == 0 or fault == "flink_never_compiled":
            return self.oracle(s)  # an empty batch: `Series.map` does not call `f`, so nothing is compiled
        out = self._compiled(s)
        return self._body(self._elementwise, series) if out is None else out

    def oracle(self, *series: Any) -> Any:
        """The function without the engine: `s.map(f)` (one column), else `f` over the rows of every column
        (`remote.elementwise`: pandas' own `Series.map` inference)."""
        return _run_body(self._null_run, self._elementwise, series, {})

    def _elementwise(self, *series: Any) -> Any:
        with E._fallback_scope():
            return R.elementwise(self.python_fn, series)

    def _compiled(self, s: Any) -> Any:
        """The kernel over the Series in one batch per chunk; None when the authority routes this call to the
        oracle (a compile refusal, a result kind this entry does not assemble)."""
        import pandas as pd

        t0 = time.perf_counter_ns()
        col = read_numeric(s)
        udf = self.udf
        pname = E._first_param(udf)
        lane = E.lane_of(col, s.name, pname)
        k = self._kernel([lane], observed=f"a numpy {s.dtype} Series (Flink)")
        if k is None:
            return None
        f = self.python_fn
        stats = BatchStats()
        t1 = time.perf_counter_ns()
        res = run_batch(k.server, k.batch, [col], [], fuel_per_row=udf.fuel, rerun=E._rerun(f, col, self._learn_run),
                        stats=stats)
        t2 = time.perf_counter_ns()
        self.stats.crossings += stats.crossings
        E._record(udf, stats, read_ns=t1 - t0, kernel_ns=t2 - t1)
        if res.type_tag not in (L.INT64, L.FLOAT64, L.BOOL):
            self._refused(_refusal(f"`{self.ship.name}` returns a non-numeric value (wire type {res.type_tag}); the "
                                   "Flink entry assembles numeric results only", KIND_REASON))
            return None
        if res.null_count and not _missing_assembled():
            self._refused(_refusal(f"`{self.ship.name}` returned None for {res.null_count} of {res.length} rows; a "
                                   "missing result is computed by CPython (`Series.map`'s own inference)", MISSING_REASON))
            return None
        self.stats.compiled_calls += 1
        self.stats.compiled_rows += res.length
        return pd.Series(result_values(res), index=s.index, name=s.name)


def _missing_assembled() -> bool:
    """The `flink_null_to_kernel` mutant also assembles a missing result slot as whatever its data bytes hold."""
    return _fault() == "flink_null_to_kernel"


def _run_body(run: Any, fn: Callable, args: tuple, kwargs: dict) -> Any:
    return E._errors().run_body(run, fn, args, kwargs, run.entered)


def _cpython_exception(f: Callable, values: tuple, run: Any) -> BaseException | None:
    """The exception CPython raises for the ONE row `f(*values)` (the kernel raised on it), else None. A per-row call
    has no row order to keep, so whatever CPython raises for this row is exactly what the plain UDF raises."""
    try:
        _run_body(run, f, values, {})
    except BaseException as e:  # noqa: BLE001 -- the oracle's own exception IS the answer
        return e
    return None


def _not_numeric(s: Any) -> str | None:
    """Why the Series `s` is not a numeric column this entry reads (a phrase naming it), or None when it is one."""
    import numpy as np
    import pandas as pd

    if not isinstance(s, pd.Series):
        return f"a {_kind(s)} argument (not a pandas Series)"
    dt = s.dtype
    if not isinstance(dt, np.dtype):
        return f"a Series of extension dtype {dt}"
    if dt.name not in _NP_TAG:
        return f"a Series of dtype {dt}"
    return None


def read_numeric(s: Any) -> NormalizedColumn:
    """The wire column of a numpy-backed numeric Series: its values buffer, zero-copy when contiguous (a numpy column
    has no missing slot: a NaN is a value, the one `Series.map` hands the function)."""
    import numpy as np

    arr = s.to_numpy()
    dt = arr.dtype.name
    n = len(arr)
    if dt == "bool":
        return NormalizedColumn(s.name, L.BOOL, L.NONE_POSSIBLE, n, 0, np.packbits(arr, bitorder="little").tobytes(),
                                source_dtype=dt)
    a = np.ascontiguousarray(arr)
    return NormalizedColumn(s.name, _NP_TAG[dt], L.NONE_POSSIBLE, n, 0, memoryview(a).cast("B"), source_dtype=dt)


def result_values(res: Any) -> Any:
    """The result column as the numpy array `Series.map` builds from the same Python values (int64 / float64 /
    bool), every slot holding a value."""
    import numpy as np

    n = res.length
    if res.type_tag == L.BOOL:
        return np.unpackbits(np.frombuffer(res.data, dtype=np.uint8), bitorder="little", count=n).astype(bool)
    if _fault() == "flink_result_dtype" and res.type_tag == L.INT64:
        return np.frombuffer(res.data, dtype="<i8", count=n).astype("float64")  # mutant: an int result as float64
    return np.frombuffer(res.data, dtype=_RESULT_NP[res.type_tag], count=n).copy()


def host_record() -> dict:
    """The PyFlink this adapter runs on: `{"host": "apache-flink", "version", "tested", "tested_versions", "note"}`,
    with `note` "version not in the tested list" on a version the adapter is not tested on (it runs as on a tested
    one)."""
    from pyflink.version import __version__

    from . import _hosts

    return _hosts.record("apache-flink", __version__)


def scalar_adapter(fn: Callable, *, fallback: str | None = None, fuel: int | None = None) -> ScalarAdapter:
    return ScalarAdapter(fn, fallback=fallback, fuel=fuel)


def vectorized_adapter(fn: Callable, *, fallback: str | None = None, fuel: int | None = None) -> VectorizedAdapter:
    return VectorizedAdapter(fn, fallback=fallback, fuel=fuel)


def udf(f: Callable | None = None, *, result_type: Any, func_type: str = "general", input_types: Any = None,
        fallback: str | None = None, fuel: int | None = None, name: str | None = None,
        deterministic: bool | None = None) -> Any:
    """A PyFlink UDF (`pyflink.table.udf.udf`) whose body runs on the engine. Usable as `flink.udf(f, result_type=..)`
    or as a decorator `@flink.udf(result_type=...)`."""
    if func_type not in FUNC_TYPES:
        raise ValueError(f"flink.udf: func_type is one of {FUNC_TYPES}, got {func_type!r}")
    if f is None:
        return lambda g: udf(g, result_type=result_type, func_type=func_type, input_types=input_types,
                             fallback=fallback, fuel=fuel, name=name, deterministic=deterministic)
    from pyflink.table.udf import udf as _pyflink_udf

    adapter = (ScalarAdapter if func_type == "general" else VectorizedAdapter)(f, fallback=fallback, fuel=fuel)
    kw: dict = {"result_type": result_type, "func_type": func_type, "name": name or getattr(f, "__name__", None)}
    if input_types is not None:
        kw["input_types"] = input_types
    if deterministic is not None:
        kw["deterministic"] = deterministic
    return _pyflink_udf(adapter, **kw)

