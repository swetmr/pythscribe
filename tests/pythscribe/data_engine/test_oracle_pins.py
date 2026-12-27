"""v0.2.10 data-engine spine, M0 — the oracle pinned as FAILING GATES (V-A0-1 + V-A0-2).

Every fact the spine's design rests on (`specs/23-09-26-lib-data-engine-spine/A0_pandas_engine_protocol.md`
§2-§5, the D-1 row-construction rule, and the R-A1-6 per-element dispatch-frame table) is encoded here
as a CELL: a probe run against the INSTALLED pandas / polars, and the pinned expected observation. A
pandas or polars release that changes any of them turns this file RED instead of silently changing
what `engine=wasm` / `wasm(f)` must reproduce.

  V-A0-1  `test_oracle_cell[<id>]` — one SPOT per cell (protocol shape, the §3 observation table incl.
          O-1 and the row mechanism, the FULL admitted D-1 matrix (C x projected column dtype x
          {no missing, NA, real NaN}), the §4 output-inference table, the §5 polars facts, the R-A1-6
          dispatch frames).
  V-A0-2  `test_perturbation_control` — the paired negative control: every cell's expected value is
          flipped, ONE AT A TIME, to a plausible wrong value (e.g. "float64 NaN observed as None",
          "int+None -> int64"), and the SAME verifier the pin test uses must report a mismatch for
          EACH. A perturbation that stays green is a vacuous pin, and the control fails. The cell
          count is pinned too, so the table cannot be silently shrunk.

pandas / polars are REQUIRED prerequisites under PYTHSCRIBE_REQUIRE_ORACLE=1 (the `test` extra pins
`pandas>=3.0.0,<3.1` and `polars>=1.20.0`): a skip is a FAILURE (the streamlit/numba rule).
Run on the floors (pandas 3.0.0, polars 1.20.0) and the tested versions (pandas 3.0.6, polars 1.44.2).
"""
from __future__ import annotations

import ctypes as C
import functools
import inspect
import math
import sys
import warnings
from dataclasses import dataclass
from typing import Any, Callable

import pytest

from conftest import gate_import

pd = gate_import("pandas")
pl = gate_import("polars")
np = gate_import("numpy")

warnings.filterwarnings("ignore", category=RuntimeWarning)  # numpy scalar wrap/div-by-zero is a pinned FACT here


# ---------------------------------------------------------------------------------------------------
# canonical observation tags (type class + value, never a lossy repr)
# ---------------------------------------------------------------------------------------------------
def tag(v: Any) -> str:
    """One canonical string per observed object: the Python type CLASS the UDF sees plus its value.
    NumPy scalars are checked BEFORE the builtins (np.float64 subclasses float)."""
    if v is None:
        return "None"
    if v is pd.NA:
        return "NA"
    if v is pd.NaT:
        return "NaT"
    if isinstance(v, np.generic):
        name = np.dtype(type(v)).name  # 'bool' on numpy 1.x and 2.x alike
        val = v.item()
        if isinstance(val, float) and math.isnan(val):
            return f"np.{name}:nan"
        return f"np.{name}:{val!r}"
    if isinstance(v, pd.Timestamp):
        return f"Timestamp:{v.isoformat()}"
    if isinstance(v, bool):
        return f"py.bool:{v!r}"
    if isinstance(v, int):
        return f"py.int:{v!r}"
    if isinstance(v, float):
        return "py.float:nan" if math.isnan(v) else f"py.float:{v!r}"
    if isinstance(v, str):
        return f"py.str:{v!r}"
    return f"{type(v).__module__}.{type(v).__qualname__}:{v!r}"


def seen_by_map(s) -> tuple[str, ...]:
    got: list[str] = []
    s.map(lambda x: got.append(tag(x)) or 0)
    return tuple(got)


def seen_by_map_ignore(s) -> tuple[str, ...]:
    got: list[str] = []
    s.map(lambda x: got.append(tag(x)) or 0, na_action="ignore")
    return tuple(got)


def seen_by_row(df, col: str = "a") -> tuple[str, ...]:
    got: list[str] = []
    df.apply(lambda r: got.append(tag(r[col])) or 0, axis=1)
    return tuple(got)


def row_dtype(df) -> str:
    return str(df.iloc[0].dtype)


def result_of(values: list, entry: str = "map") -> tuple[str, tuple[str, ...]]:
    """§4: `engine="python"` output inference -- the UDF returns values[i] on row i."""
    it = iter(values)
    if entry == "map":
        r = pd.Series(range(len(values))).map(lambda _x: next(it))
    else:
        r = pd.DataFrame({"a": range(len(values)), "s": ["x"] * len(values)}).apply(lambda _r: next(it), axis=1)
    return str(r.dtype), tuple(tag(v) for v in r.tolist())


def exc_name(fn: Callable[[], Any]) -> str:
    try:
        fn()
    except Exception as e:  # noqa: BLE001 -- the exception CLASS is the pinned fact
        return type(e).__name__
    return "no-exception"


# ---------------------------------------------------------------------------------------------------
# the cell registry
# ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Cell:
    cid: str
    probe: Callable[[], Any]
    expected: Any
    wrong: Any  # a PLAUSIBLE wrong observation (V-A0-2's perturbation), never a strawman

CELLS: list[Cell] = []


def cell(cid: str, expected: Any, wrong: Any):
    def deco(probe: Callable[[], Any]) -> Callable[[], Any]:
        CELLS.append(Cell(cid, probe, expected, wrong))
        return probe
    return deco


def add(cid: str, probe: Callable[[], Any], expected: Any, wrong: Any) -> None:
    CELLS.append(Cell(cid, probe, expected, wrong))


# ---- §2 the pandas engine protocol ----------------------------------------------------------------
def _engine_param_names(meth: str) -> tuple[str, ...]:
    from pandas.api.executors import BaseExecutionEngine
    return tuple(inspect.signature(getattr(BaseExecutionEngine, meth)).parameters)


add("P-1/map-signature", lambda: _engine_param_names("map"),
    ("data", "func", "args", "kwargs", "decorator", "skip_na"),
    ("data", "func", "args", "kwargs", "decorator", "na_action"))
add("P-1/apply-signature", lambda: _engine_param_names("apply"),
    ("data", "func", "args", "kwargs", "decorator", "axis"),
    ("data", "func", "args", "kwargs", "decorator", "axis", "engine_kwargs"))


def _static_abstract(meth: str) -> tuple[bool, bool]:
    from pandas.api.executors import BaseExecutionEngine
    raw = inspect.getattr_static(BaseExecutionEngine, meth)
    return isinstance(raw, staticmethod), bool(getattr(raw.__func__, "__isabstractmethod__", False))


add("P-1/map-staticmethod-abstract", lambda: _static_abstract("map"), (True, True), (False, True))
add("P-1/apply-staticmethod-abstract", lambda: _static_abstract("apply"), (True, True), (False, True))
add("P-1/executors-export", lambda: __import__("pandas.core.apply", fromlist=["x"]).BaseExecutionEngine
    is __import__("pandas.api.executors", fromlist=["x"]).BaseExecutionEngine, True, False)


def _mock_engine():
    calls: list[tuple[str, dict]] = []

    class Eng:
        @staticmethod
        def map(**kw):
            calls.append(("map", kw))
            return kw["data"].to_numpy() * 0 + 7

        @staticmethod
        def apply(**kw):
            calls.append(("apply", kw))
            return np.array([0]) if isinstance(kw["data"], np.ndarray) else "ENGINE-RESULT"

    class Deco:  # discovery is by attribute (hasattr(engine, "__pandas_udf__")), never isinstance
        __pandas_udf__ = Eng

    return Deco, calls


def _apply_dispatch_keys():
    deco, calls = _mock_engine()
    r = pd.DataFrame({"a": [1, 2]}).apply(lambda r: 0, axis=1, engine=deco)
    return r, calls[0][0], tuple(sorted(calls[0][1])), calls[0][1]["axis"], calls[0][1]["decorator"] is deco


add("P-1/apply-dispatch-kwargs", lambda: _apply_dispatch_keys()[1:],
    ("apply", ("args", "axis", "data", "decorator", "func", "kwargs"), 1, True),
    ("apply", ("args", "axis", "by_row", "data", "decorator", "engine_kwargs", "func", "kwargs"), 1, True))
add("P-3/apply-result-returned-unchanged", lambda: _apply_dispatch_keys()[0], "ENGINE-RESULT", "wrapped")


def _axis_unnormalised():
    deco, calls = _mock_engine()
    pd.DataFrame({"a": [1]}).apply(lambda r: 0, axis="columns", engine=deco)
    return calls[0][1]["axis"]


add("P-1/axis-arrives-unnormalised", _axis_unnormalised, "columns", 1)


def _engine_kwargs_dropped():
    deco, calls = _mock_engine()
    pd.DataFrame({"a": [1]}).apply(lambda r: 0, axis=1, engine=deco, engine_kwargs={"x": 1}, by_row=False)
    kw = calls[0][1]
    return ("engine_kwargs" in kw, "by_row" in kw)


add("P-2/engine_kwargs-and-by_row-dropped", _engine_kwargs_dropped, (False, False), (True, False))


def _result_type_refused():
    deco, calls = _mock_engine()
    name = exc_name(lambda: pd.DataFrame({"a": [1]}).apply(lambda r: 0, axis=1, engine=deco, result_type="expand"))
    return name, len(calls)


add("P-2/result_type-NotImplementedError", _result_type_refused, ("NotImplementedError", 0), ("no-exception", 1))


def _empty_axis_short_circuit():
    deco, calls = _mock_engine()
    seen: list[str] = []
    r = pd.DataFrame({"a": pd.Series([], dtype="int64")}).apply(
        lambda s: seen.append(f"{type(s).__name__}:{s.dtype}") or 0, axis=1, engine=deco)
    return len(calls), tuple(seen), type(r).__name__


add("P-2/empty-axis-never-reaches-engine", _empty_axis_short_circuit, (0, ("Series:float64",), "Series"),
    (1, (), "Series"))


def _raw_true_ndarray():
    deco, calls = _mock_engine()
    pd.DataFrame({"a": [1], "s": ["x"]}).apply(lambda r: 0, axis=1, raw=True, engine=deco)
    d = calls[0][1]["data"]
    return type(d).__name__, d.ndim, str(d.dtype)


add("P-2/raw-true-2d-object-ndarray", _raw_true_ndarray, ("ndarray", 2, "object"), ("DataFrame", 2, "object"))
add("P-1/unknown-engine-ValueError",
    lambda: exc_name(lambda: pd.DataFrame({"a": [1]}).apply(lambda r: 0, axis=1, engine=object())),
    "ValueError", "AttributeError")


def _series_map_dispatch():
    deco, calls = _mock_engine()
    r = pd.Series([1, 2], index=["p", "q"], name="nm").map(lambda x: x, engine=deco, na_action="ignore", k=3)
    kw = calls[0][1]
    return (calls[0][0], tuple(sorted(kw)), kw["args"], kw["skip_na"], kw["kwargs"],
            type(r).__name__, tuple(r.index), r.name, tuple(r.tolist()))


add("P-4/series-map-dispatch", _series_map_dispatch,
    ("map", ("args", "data", "decorator", "func", "kwargs", "skip_na"), (), True, {"k": 3},
     "Series", ("p", "q"), "nm", (7, 7)),
    ("map", ("args", "data", "decorator", "func", "kwargs", "skip_na"), (), False, {"k": 3},
     "Series", ("p", "q"), "nm", (7, 7)))
add("P-4/series-map-invalid-engine-ValueError",
    lambda: exc_name(lambda: pd.Series([1]).map(lambda x: x, engine=object())), "ValueError", "TypeError")
add("P-5/no-engine-slot-Series.apply", lambda: "engine" in inspect.signature(pd.Series.apply).parameters, False, True)
add("P-5/no-engine-slot-DataFrame.map", lambda: "engine" in inspect.signature(pd.DataFrame.map).parameters, False, True)
add("P-2/DataFrame.apply-has-engine-kwargs", lambda: tuple(
    k for k in ("engine", "engine_kwargs", "raw", "result_type", "by_row") if k in inspect.signature(pd.DataFrame.apply).parameters),
    ("engine", "engine_kwargs", "raw", "result_type", "by_row"), ("engine", "raw", "result_type", "by_row"))

# ---- §3 the observation table: Series.map --------------------------------------------------------
NAN = float("nan")
SM = [  # (cid, series factory, expected tags, plausible-wrong tags)
    ("O/map/float64", lambda: pd.Series([1.5, NAN]), ("py.float:1.5", "py.float:nan"), ("py.float:1.5", "None")),
    ("O/map/float32-widened", lambda: pd.Series([0.1], dtype="float32"), ("py.float:0.10000000149011612",), ("py.float:0.1",)),
    ("O/map/int64", lambda: pd.Series([3], dtype="int64"), ("py.int:3",), ("np.int64:3",)),
    ("O/map/int8", lambda: pd.Series([3], dtype="int8"), ("py.int:3",), ("np.int8:3",)),
    ("O/map/uint32", lambda: pd.Series([3], dtype="uint32"), ("py.int:3",), ("np.uint32:3",)),
    ("O/map/uint64-past-2**63", lambda: pd.Series([2**63 + 1], dtype="uint64"), (f"py.int:{2**63 + 1}",), ("py.int:-9223372036854775807",)),
    ("O/map/bool", lambda: pd.Series([True]), ("py.bool:True",), ("np.bool:True",)),
    ("O/map/Int64-no-NA", lambda: pd.Series([1, 2], dtype="Int64"), ("py.int:1", "py.int:2"), ("py.float:1.0", "py.float:2.0")),
    ("O/map/Int64-with-NA-all-float", lambda: pd.Series([1, None], dtype="Int64"), ("py.float:1.0", "py.float:nan"), ("py.int:1", "NA")),
    ("O/map/Float64-NA-as-nan", lambda: pd.Series([1.5, None], dtype="Float64"), ("py.float:1.5", "py.float:nan"), ("py.float:1.5", "NA")),
    ("O/map/boolean-NA", lambda: pd.Series([True, None], dtype="boolean"), ("py.bool:True", "NA"), ("py.bool:True", "py.float:nan")),
    ("O/map/str-default-nan", lambda: pd.Series(["a", None]), ("py.str:'a'", "py.float:nan"), ("py.str:'a'", "None")),
    ("O/map/string-python-NA", lambda: pd.Series(["a", None], dtype="string[python]"), ("py.str:'a'", "NA"), ("py.str:'a'", "py.float:nan")),
    ("O/map/category-nan", lambda: pd.Series(["a", None], dtype="category"), ("py.str:'a'", "py.float:nan"), ("py.str:'a'", "None")),
    ("O/map/datetime-us", lambda: pd.Series([pd.Timestamp("2020-01-02"), None], dtype="datetime64[us]"),
     ("Timestamp:2020-01-02T00:00:00", "NaT"), ("Timestamp:2020-01-02T00:00:00", "None")),
    ("O/map/object-float-None", lambda: pd.Series([1.5, None], dtype=object), ("py.float:1.5", "None"), ("py.float:1.5", "py.float:nan")),
    ("O/map/object-float-nan", lambda: pd.Series([1.5, NAN], dtype=object), ("py.float:1.5", "py.float:nan"), ("py.float:1.5", "None")),
    ("O/map/object-int-and-float", lambda: pd.Series([1, 2.5], dtype=object), ("py.int:1", "py.float:2.5"), ("py.float:1.0", "py.float:2.5")),
]
for _cid, _mk, _exp, _wrong in SM:
    add(_cid, (lambda mk=_mk: seen_by_map(mk())), _exp, _wrong)
add("O/map/Int64-with-NA-na_action-ignore", lambda: seen_by_map_ignore(pd.Series([1, None], dtype="Int64")),
    ("py.float:1.0",), ("py.int:1",))

# ---- §3 DataFrame.apply(axis=1): mixed (object row) vs homogeneous --------------------------------
MIX = [  # column a of the given dtype beside an object-forcing str column
    ("O/row-mixed/float64", lambda: pd.Series([1.5, NAN]), ("py.float:1.5", "py.float:nan"), ("np.float64:1.5", "np.float64:nan")),
    ("O/row-mixed/float32-widened", lambda: pd.Series([0.1, 0.2], dtype="float32"),
     ("py.float:0.10000000149011612", "py.float:0.20000000298023224"), ("np.float32:0.10000000149011612", "np.float32:0.20000000298023224")),
    ("O/row-mixed/int64", lambda: pd.Series([3, 4], dtype="int64"), ("py.int:3", "py.int:4"), ("np.int64:3", "np.int64:4")),
    ("O/row-mixed/Int64-NA", lambda: pd.Series([3, None], dtype="Int64"), ("py.int:3", "NA"), ("py.float:3.0", "py.float:nan")),
    ("O/row-mixed/Float64-NA", lambda: pd.Series([1.5, None], dtype="Float64"), ("py.float:1.5", "NA"), ("py.float:1.5", "py.float:nan")),
    ("O/row-mixed/boolean-NA", lambda: pd.Series([True, None], dtype="boolean"), ("py.bool:True", "NA"), ("py.bool:True", "None")),
    ("O/row-mixed/str-nan", lambda: pd.Series(["a", None]), ("py.str:'a'", "py.float:nan"), ("py.str:'a'", "NA")),
    ("O/row-mixed/string-NA", lambda: pd.Series(["a", None], dtype="string"), ("py.str:'a'", "NA"), ("py.str:'a'", "py.float:nan")),
    ("O/row-mixed/datetime", lambda: pd.Series([pd.Timestamp("2020-01-02"), None], dtype="datetime64[us]"),
     ("Timestamp:2020-01-02T00:00:00", "NaT"), ("Timestamp:2020-01-02T00:00:00", "None")),
    ("O/row-mixed/object-None", lambda: pd.Series([1.5, None], dtype=object), ("py.float:1.5", "None"), ("py.float:1.5", "py.float:nan")),
]
for _cid, _mk, _exp, _wrong in MIX:
    add(_cid, (lambda mk=_mk: seen_by_row(pd.DataFrame({"a": mk(), "s": ["x", "y"]}))), _exp, _wrong)

HOM = [  # column a alone (the row's common dtype is a's own)
    ("O/row-homog/float64", lambda: pd.Series([1.5, NAN]), ("np.float64:1.5", "np.float64:nan"), ("py.float:1.5", "py.float:nan")),
    ("O/row-homog/float32", lambda: pd.Series([0.5], dtype="float32"), ("np.float32:0.5",), ("py.float:0.5",)),
    ("O/row-homog/int64", lambda: pd.Series([3], dtype="int64"), ("np.int64:3",), ("py.int:3",)),
    ("O/row-homog/bool", lambda: pd.Series([True]), ("np.bool:True",), ("py.bool:True",)),
    ("O/row-homog/Int64-NA", lambda: pd.Series([3, None], dtype="Int64"), ("np.int64:3", "NA"), ("py.int:3", "NA")),
    ("O/row-homog/Float64-NA", lambda: pd.Series([1.5, None], dtype="Float64"), ("np.float64:1.5", "NA"), ("np.float64:1.5", "np.float64:nan")),
    ("O/row-homog/boolean-NA", lambda: pd.Series([True, None], dtype="boolean"), ("np.bool:True", "NA"), ("py.bool:True", "NA")),
    ("O/row-homog/str-nan", lambda: pd.Series(["a", None]), ("py.str:'a'", "py.float:nan"), ("py.str:'a'", "NA")),
    ("O/row-homog/object-None", lambda: pd.Series([1.5, None], dtype=object), ("py.float:1.5", "None"), ("np.float64:1.5", "np.float64:nan")),
]
for _cid, _mk, _exp, _wrong in HOM:
    add(_cid, (lambda mk=_mk: seen_by_row(pd.DataFrame({"a": mk()}))), _exp, _wrong)


def _homog_arith(dtype: str, a, b, op: Callable[[Any, Any], Any]) -> str:
    got: list[str] = []
    pd.DataFrame({"a": pd.Series([a], dtype=dtype), "b": pd.Series([b], dtype=dtype)}).apply(
        lambda r: got.append(tag(op(r["a"], r["b"]))) or 0, axis=1)
    return got[0]


add("O/row-homog/float32-arith-in-f32", lambda: _homog_arith("float32", 0.1, 0.2, lambda x, y: x + y),
    f"np.float32:{float(np.float32(0.1) + np.float32(0.2))!r}", "py.float:0.30000000447034836")
add("O/row-homog/int64-mul-wraps", lambda: _homog_arith("int64", 2**62, 4, lambda x, y: x * y), "np.int64:0",
    f"py.int:{2**64}")
add("O/row-homog/int64-floordiv-zero-gives-0", lambda: _homog_arith("int64", 7, 0, lambda x, y: x // y), "np.int64:0",
    "ZeroDivisionError")
add("O/row-homog/bool-invert-logical", lambda: _homog_arith("bool", True, True, lambda x, _y: ~x), "np.bool:False",
    "py.int:-2")


def _row_facts():
    got: dict[str, Any] = {}

    def f(r, k=0):
        got.update(name=r.name, index=tuple(r.index), attr=tag(r.a), k=k)
        return 0

    pd.DataFrame({"a": [5], "s": ["x"]}, index=["L"]).apply(f, axis=1, k=10)
    return got["name"], got["index"], got["attr"], got["k"]


add("O/row-object-facts", _row_facts, ("L", ("a", "s"), "py.int:5", 10), (0, ("a", "s"), "py.int:5", 0))

# ---- §3 O-1: the row dtype is the COMMON dtype over ALL columns ------------------------------------
O1 = [
    ("O-1/int64-big+float64", {"a": pd.Series([2**53 + 1], dtype="int64"), "b": pd.Series([0.5])},
     ("float64", ("np.float64:9007199254740992.0",)), ("object", (f"py.int:{2**53 + 1}",))),
    ("O-1/int8-wrap", {"a": pd.Series([100], dtype="int8"), "b": pd.Series([100], dtype="int8")},
     ("int8", ("np.int8:100",)), ("int64", ("np.int64:100",))),
    ("O-1/int64+uint64", {"a": pd.Series([5], dtype="int64"), "b": pd.Series([1], dtype="uint64")},
     ("float64", ("np.float64:5.0",)), ("int64", ("np.int64:5",))),
    ("O-1/int64+float32", {"a": pd.Series([5], dtype="int64"), "b": pd.Series([1], dtype="float32")},
     ("float64", ("np.float64:5.0",)), ("float32", ("np.float32:5.0",))),
    ("O-1/float32+float64", {"a": pd.Series([0.1], dtype="float32"), "b": pd.Series([1.0])},
     ("float64", ("np.float64:0.10000000149011612",)), ("float64", ("np.float64:0.1",))),
    ("O-1/Int64-big+Float64", {"a": pd.Series([2**53 + 1], dtype="Int64"), "b": pd.Series([0.5], dtype="Float64")},
     ("Float64", ("np.float64:9007199254740992.0",)), ("object", (f"py.int:{2**53 + 1}",))),
    ("O-1/int64+bool", {"a": pd.Series([5], dtype="int64"), "b": pd.Series([True])},
     ("object", ("py.int:5",)), ("int64", ("np.int64:5",))),
    ("O-1/int64+str", {"a": pd.Series([2**53 + 1], dtype="int64"), "s": pd.Series(["x"])},
     ("object", (f"py.int:{2**53 + 1}",)), ("float64", ("np.float64:9007199254740992.0",))),
]
for _cid, _cols, _exp, _wrong in O1:
    add(_cid, (lambda cols=_cols: (row_dtype(pd.DataFrame(cols)), seen_by_row(pd.DataFrame(cols)))), _exp, _wrong)
add("O-1/int8-sum-wraps", lambda: _homog_arith("int8", 100, 100, lambda x, y: x + y), "np.int8:-56", "py.int:200")

MECH = [  # the row-construction mechanism: missing values re-canonicalised to C's na_value
    ("MECH/str+str", {"a": pd.Series(["x", None]), "b": pd.Series(["p", "q"])}, ("str", ("py.str:'x'", "py.float:nan"))),
    ("MECH/str+string", {"a": pd.Series(["x", None]), "b": pd.Series(["p", "q"], dtype="string")}, ("string", ("py.str:'x'", "NA"))),
    ("MECH/category+string", {"a": pd.Series(["x", None], dtype="category"), "b": pd.Series(["p", "q"], dtype="string")},
     ("string", ("py.str:'x'", "NA"))),
    ("MECH/category+str", {"a": pd.Series(["x", None], dtype="category"), "b": pd.Series(["p", "q"])}, ("str", ("py.str:'x'", "py.float:nan"))),
    ("MECH/Float64-NA+str", {"a": pd.Series([1.5, None], dtype="Float64"), "b": pd.Series(["p", "q"])}, ("object", ("py.float:1.5", "NA"))),
    ("MECH/float64-nan+Float64", {"a": pd.Series([1.5, NAN]), "b": pd.Series([1.0, 2.0], dtype="Float64")}, ("Float64", ("np.float64:1.5", "NA"))),
]
_MECH_WRONG = {"py.float:nan": "NA", "NA": "py.float:nan"}
for _cid, _cols, _exp in MECH:
    _w = (_exp[0], (_exp[1][0], _MECH_WRONG[_exp[1][1]]))  # the column's OWN missing kind (the B2 hazard)
    add(_cid, (lambda cols=_cols: (row_dtype(pd.DataFrame(cols)), seen_by_row(pd.DataFrame(cols)))), _exp, _w)


# ---- D-1: the FULL admitted (C x projected column dtype x {no missing, NA, real NaN}) matrix -------
def _col(d: str, kind: str, v: Any):
    """A 2-row projected column: row 0 holds a value (so a category column HAS categories), row 1 the
    cell under test: `v` (no missing), a missing value built from None ("na"), or a real NaN ("nan";
    for a masked float column a NaN held with mask False, reachable only through low-level construction)."""
    if kind == "none":
        return pd.Series([v, v], dtype=d)
    if kind == "na":
        return pd.Series([v, None], dtype=d)
    if d in ("Float64", "Float32"):
        return pd.Series(pd.arrays.FloatingArray(np.array([v, np.nan], dtype="float64" if d == "Float64" else "float32"),
                                                 np.array([False, False])))
    return pd.Series([v, NAN], dtype=d)


# per C: the forcing column (b) that makes C the common row dtype, and the admitted projected columns
# with, per missing kind, the RULE's expected tag for row 1.
# The expected tags are derived from D-1's ONE rule by hand (never read back from pandas):
#   C object      -> each column's own to_numpy(object)
#   C non-object  -> C._from_sequence: value converted to C, every missing re-canonicalised to C.na_value
def _D1():
    rows = []
    B = {  # the forcing column per C (2 rows)
        "object": lambda: pd.Series(["z", "z"], dtype=object), "str": lambda: pd.Series(["z", "z"]),
        "string": lambda: pd.Series(["z", "z"], dtype="string"), "int64": lambda: pd.Series([1, 1], dtype="int64"),
        "float64": lambda: pd.Series([1.0, 1.0]), "Int64": lambda: pd.Series([1, 1], dtype="Int64"),
        "Float64": lambda: pd.Series([1.0, 1.0], dtype="Float64"),
    }

    def r(C_, d, kind, v, exp):
        rows.append((C_, d, kind, (lambda d=d, kind=kind, v=v: _col(d, kind, v)), B[C_], exp))

    # --- C = object ------------------------------------------------------------------------------
    for d, v, vt in (("int64", 5, "py.int:5"), ("int8", 5, "py.int:5"), ("uint32", 5, "py.int:5"), ("bool", True, "py.bool:True")):
        r("object", d, "none", v, vt)
    for d, v, vt in (("float64", 1.5, "py.float:1.5"), ("float32", 0.5, "py.float:0.5")):
        r("object", d, "none", v, vt)
        r("object", d, "na", v, "py.float:nan")
        r("object", d, "nan", v, "py.float:nan")
    for d, v, vt in (("Int64", 5, "py.int:5"), ("Int8", 5, "py.int:5"), ("UInt32", 5, "py.int:5"), ("boolean", True, "py.bool:True")):
        r("object", d, "none", v, vt)
        r("object", d, "na", v, "NA")
    for d, v, vt in (("Float64", 1.5, "py.float:1.5"), ("Float32", 0.5, "py.float:0.5")):
        r("object", d, "none", v, vt)
        r("object", d, "na", v, "NA")
        r("object", d, "nan", v, "py.float:nan")  # a real NaN (mask False) stays a float nan in an object row
    for d, na_tag in (("str", "py.float:nan"), ("string", "NA"), ("category", "py.float:nan")):
        r("object", d, "none", "x", "py.str:'x'")
        r("object", d, "na", "x", na_tag)
        r("object", d, "nan", "x", na_tag)
    r("object", "object", "none", 1.5, "py.float:1.5")
    r("object", "object", "na", 1.5, "None")
    r("object", "object", "nan", 1.5, "py.float:nan")
    # --- C = str / string ------------------------------------------------------------------------
    for C_, cols, na_tag in (("str", ("str", "category"), "py.float:nan"), ("string", ("str", "string", "category"), "NA")):
        for d in cols:
            r(C_, d, "none", "x", "py.str:'x'")
            r(C_, d, "na", "x", na_tag)
            r(C_, d, "nan", "x", na_tag)
    # --- C = int64 (numpy ints have no missing value) --------------------------------------------
    for d in ("int64", "int32", "int16", "int8", "uint32", "uint16", "uint8"):
        r("int64", d, "none", 5, "np.int64:5")
    # --- C = float64 ------------------------------------------------------------------------------
    for d, v, vt in (("float64", 1.5, "np.float64:1.5"), ("float32", 0.5, "np.float64:0.5")):
        r("float64", d, "none", v, vt)
        r("float64", d, "na", v, "np.float64:nan")
        r("float64", d, "nan", v, "np.float64:nan")
    # a NumPy int column under C = float64 (no missing value): the row is ONE float64 array, so the value is
    # NumPy's int -> float64 cast (`BlockManager._interleave`), rounded past 2**53 -- what the kernel reads
    for d in ("int64", "int32", "int16", "int8", "uint64", "uint32", "uint16", "uint8"):
        r("float64", d, "none", 5, "np.float64:5.0")
    # --- C = Int64 / Float64 (masked) -------------------------------------------------------------
    for d in ("Int64", "Int32", "Int16", "Int8", "UInt32", "UInt16", "UInt8"):
        r("Int64", d, "none", 5, "np.int64:5")
        r("Int64", d, "na", 5, "NA")
    for d, v, vt in (("Float64", 1.5, "np.float64:1.5"), ("Float32", 0.5, "np.float64:0.5")):
        r("Float64", d, "none", v, vt)
        r("Float64", d, "na", v, "NA")
        r("Float64", d, "nan", v, "NA")  # a real NaN is re-canonicalised to C's na_value
    return rows


# the plausible wrong answer per expected tag: the column's OWN kind leaking through (the B2 hazard) /
# a NumPy-vs-native type-class swap / NaN-vs-None confusion
_D1_WRONG = {
    "py.float:nan": "None", "NA": "py.float:nan", "None": "py.float:nan", "py.str:'x'": "NA",
    "np.int64:5": "py.int:5", "np.float64:1.5": "py.float:1.5", "np.float64:0.5": "np.float32:0.5",
    "np.float64:nan": "py.float:nan", "py.int:5": "np.int64:5", "py.float:1.5": "np.float64:1.5",
    "py.float:0.5": "np.float32:0.5", "py.bool:True": "np.bool:True",
    "np.float64:5.0": "np.int64:5", "np.float64:9007199254740992.0": "np.float64:9007199254740993.0",
    "np.float64:1.8446744073709552e+19": "np.uint64:18446744073709551615",
}

for _C, _coldt, _kind, _mk_a, _mk_b, _exp in _D1():
    add(f"D1/C={_C}/col={_coldt}/{_kind}",
        (lambda mk_a=_mk_a, mk_b=_mk_b: (row_dtype(pd.DataFrame({"a": mk_a(), "b": mk_b()})),
                                         seen_by_row(pd.DataFrame({"a": mk_a(), "b": mk_b()}))[-1:])),
        (_C, (_exp,)), (_C, (_D1_WRONG[_exp],)))

# the rounding of that cast, pinned at the first int64 above 2**53 and at uint64's maximum
for _d, _v, _exp in (("int64", 2 ** 53 + 1, "np.float64:9007199254740992.0"),
                     ("uint64", 2 ** 64 - 1, "np.float64:1.8446744073709552e+19")):
    add(f"D1/C=float64/col={_d}/rounded",
        (lambda d=_d, v=_v: (row_dtype(pd.DataFrame({"a": pd.Series([v, v], dtype=d), "b": [1.0, 1.0]})),
                             seen_by_row(pd.DataFrame({"a": pd.Series([v, v], dtype=d), "b": [1.0, 1.0]}))[-1:])),
        ("float64", (_exp,)), ("float64", (_D1_WRONG[_exp],)))

# ---- §4 output-dtype inference ---------------------------------------------------------------------
BIG = 2**63 + 5
I4 = [
    ("I/int64", [1, 2], ("int64", ("np.int64:1", "np.int64:2")), ("object", ("py.int:1", "py.int:2"))),
    ("I/int+None-float64", [1, None], ("float64", ("np.float64:1.0", "np.float64:nan")), ("Int64", ("np.int64:1", "NA"))),
    ("I/int-past-2**63-uint64", [1, BIG], ("uint64", ("np.uint64:1", f"np.uint64:{BIG}")), ("object", ("py.int:1", f"py.int:{BIG}"))),
    ("I/int-past-2**64-object", [1, 2**64 + 3], ("object", ("py.int:1", f"py.int:{2**64 + 3}")), ("uint64", ("np.uint64:1", "np.uint64:3"))),
    ("I/negative+past-2**63-object", [-1, BIG], ("object", ("py.int:-1", f"py.int:{BIG}")), ("float64", ("np.float64:-1.0", f"np.float64:{float(BIG)!r}"))),
    ("I/float+None", [1.5, None], ("float64", ("np.float64:1.5", "np.float64:nan")), ("object", ("py.float:1.5", "None"))),
    ("I/int+float", [1, 2.5], ("float64", ("np.float64:1.0", "np.float64:2.5")), ("object", ("py.int:1", "py.float:2.5"))),
    ("I/bool", [True, False], ("bool", ("np.bool:True", "np.bool:False")), ("object", ("py.bool:True", "py.bool:False"))),
    ("I/bool+None-object", [True, None], ("object", ("py.bool:True", "None")), ("boolean", ("np.bool:True", "NA"))),
    ("I/bool+int-object", [True, 2], ("object", ("py.bool:True", "py.int:2")), ("int64", ("np.int64:1", "np.int64:2"))),
    ("I/str", ["a", "b"], ("str", ("py.str:'a'", "py.str:'b'")), ("object", ("py.str:'a'", "py.str:'b'"))),
    ("I/str+None-str-nan", ["a", None], ("str", ("py.str:'a'", "py.float:nan")), ("object", ("py.str:'a'", "None"))),
    ("I/str+int-object", ["a", 1], ("object", ("py.str:'a'", "py.int:1")), ("str", ("py.str:'a'", "py.str:'1'"))),
    ("I/all-None-object", [None, None], ("object", ("None", "None")), ("float64", ("np.float64:nan", "np.float64:nan"))),
]


def _norm_result(r: tuple[str, tuple[str, ...]]) -> tuple[str, tuple[str, ...]]:
    # `.tolist()` returns natives for numpy dtypes; re-tag through the dtype so the cell pins BOTH
    dtype, tags = r
    if dtype in ("int64", "uint64", "float64", "bool"):
        tags = tuple("np." + dtype + ":" + t.split(":", 1)[1] if t.startswith(("py.int", "py.float", "py.bool")) else t for t in tags)
    return dtype, tags


for _cid, _vals, _exp, _wrong in I4:
    add(_cid + "/map", (lambda v=_vals: _norm_result(result_of(v, "map"))), _exp, _wrong)
    add(_cid + "/apply", (lambda v=_vals: _norm_result(result_of(v, "apply"))), _exp, _wrong)


def _zero_row_map(dtype: str) -> str:
    called: list[int] = []
    r = pd.Series([], dtype=dtype).map(lambda x: called.append(1) or x)
    assert not called
    return str(r.dtype)


for _dt, _res, _w in (("float64", "float64", "object"), ("int64", "int64", "float64"), ("str", "str", "object"),
                      ("Int64", "int64", "Int64"), ("Float64", "float64", "Float64"), ("boolean", "bool", "boolean"),
                      ("object", "object", "float64")):
    add(f"I/zero-row-map/{_dt}", (lambda d=_dt: _zero_row_map(d)), _res, _w)
add("I/empty-frame-apply-axis1", lambda: str(pd.DataFrame({"a": pd.Series([], dtype="int64")}).apply(lambda r: 1, axis=1).dtype),
    "float64", "int64")


def _na_ignore(dtype: str, vals: list) -> tuple[str, tuple[str, ...]]:
    r = pd.Series(vals, dtype=dtype).map(lambda x: 1, na_action="ignore")
    return str(r.dtype), tuple(tag(v) for v in r.tolist())


add("I/na_action-ignore/boolean", lambda: _na_ignore("boolean", [True, None]), ("object", ("py.int:1", "NA")), ("float64", ("py.float:1.0", "py.float:nan")))
add("I/na_action-ignore/string", lambda: _na_ignore("string", ["a", None]), ("object", ("py.int:1", "NA")), ("float64", ("py.float:1.0", "py.float:nan")))
# the skipped slot keeps the ORIGINAL missing object before inference: None -> the int+None rule -> float64
add("I/na_action-ignore/object", lambda: _na_ignore("object", ["a", None]), ("float64", ("py.float:1.0", "py.float:nan")), ("object", ("py.int:1", "None")))
add("I/na_action-ignore/float64", lambda: _na_ignore("float64", [1.5, NAN]), ("float64", ("py.float:1.0", "py.float:nan")), ("object", ("py.int:1", "py.float:nan")))


def _category_map(fn) -> tuple[str, tuple[str, ...], int]:
    calls: list[int] = []

    def f(x):
        calls.append(1)
        return fn(x)

    r = pd.Series(["a", "b", "a", None], dtype="category").map(f)
    return str(r.dtype), tuple(tag(v) for v in r.tolist()), len(calls)


add("I/category-map-once-per-category", lambda: _category_map(lambda x: x.upper() if isinstance(x, str) else x),
    ("category", ("py.str:'A'", "py.str:'B'", "py.str:'A'", "py.float:nan"), 3),
    ("str", ("py.str:'A'", "py.str:'B'", "py.str:'A'", "py.float:nan"), 4))
add("I/category-map-non-unique-takes", lambda: _category_map(lambda x: len(x) if isinstance(x, str) else -1)[:2],
    ("int64", ("py.int:1", "py.int:1", "py.int:1", "py.int:-1")), ("category", ("py.int:1", "py.int:1", "py.int:1", "py.int:-1")))


# ---- §5 polars -------------------------------------------------------------------------------------
def _params(fn) -> tuple[tuple[str, str, Any], ...]:
    out = []
    for p in list(inspect.signature(fn).parameters.values())[1:]:
        if p.name.startswith("_"):
            continue
        out.append((p.name, p.kind.name, p.default if p.default is not inspect.Parameter.empty else "<req>"))
    return tuple(out)


add("L-1/Expr.map_batches-params", lambda: tuple(n for n, _k, _d in _params(pl.Expr.map_batches) if n in ("function", "return_dtype")),
    ("function", "return_dtype"), ("function",))
add("L-1/Expr.map_elements-skip_nulls-default", lambda: dict((n, d) for n, _k, d in _params(pl.Expr.map_elements))["skip_nulls"], True, False)
add("L-1/Series.map_elements-skip_nulls-default", lambda: dict((n, d) for n, _k, d in _params(pl.Series.map_elements))["skip_nulls"], True, False)


def _pl_elements(skip_nulls: bool) -> tuple[str, ...]:
    got: list[str] = []
    pl.Series("f", [1.5, NAN, None]).map_elements(lambda x: got.append(tag(x)) or 0.0, return_dtype=pl.Float64, skip_nulls=skip_nulls)
    return tuple(got)


add("L-2/map_elements-skip_nulls-default-nan-is-value", lambda: _pl_elements(True), ("py.float:1.5", "py.float:nan"),
    ("py.float:1.5", "py.float:nan", "None"))
add("L-2/map_elements-skip_nulls-False-null-is-None", lambda: _pl_elements(False), ("py.float:1.5", "py.float:nan", "None"),
    ("py.float:1.5", "py.float:nan"))


def _pl_null_stays_null() -> tuple[str | None, ...]:
    r = pl.Series("f", [1.0, None]).map_elements(lambda x: x * 2, return_dtype=pl.Float64)
    return tuple(r.to_list())


add("L-2/map_elements-null-output-stays-null", _pl_null_stays_null, (2.0, None), (2.0, 0.0))


def _pl_batches_receives():
    got: list[tuple[str, tuple]] = []

    def f(s):
        got.append((str(s.dtype), tuple("nan" if isinstance(v, float) and math.isnan(v) else v for v in s.to_list())))
        return s

    pl.DataFrame({"f": [1.5, NAN, None]}).select(pl.col("f").map_batches(f))
    return tuple(got)


# VERSION-KEYED polars facts (bisected over the supported range 1.20.0..1.44.2; `pv` below): the other
# band's value is each cell's perturbation, so a band edge that moves is RED, never silently absorbed.
PV = tuple(int(x) for x in pl.__version__.split(".")[:3])
DUMMY_BAND = (1, 33, 0)   # from 1.33.0 an unset return_dtype makes polars call the UDF on dummy data first
INFER_BAND = (1, 36, 0)   # from 1.36 (1.36.1; 1.36.0 is not on PyPI) map_elements' inference errors are SchemaError


def _banded(band: tuple[int, int, int], new: Any, old: Any) -> tuple[Any, Any]:
    return (new, old) if PV >= band else (old, new)


add("L-3/map_batches-no-return_dtype-dummy-call", lambda: len(_pl_batches_receives()) >= 2, *_banded(DUMMY_BAND, True, False))
add("L-3/map_batches-real-batch-is-last", lambda: _pl_batches_receives()[-1], ("Float64", (1.5, "nan", None)),
    ("Float64", (1.5, None, None)))


def _pl_infer(vals: list):
    it = iter(vals)
    try:
        r = pl.Series("x", list(range(len(vals)))).map_elements(lambda _x: next(it))
    except Exception as e:  # noqa: BLE001
        return type(e).__name__
    return str(r.dtype), tuple(r.to_list())


for _cid, _vals, _exp, _wrong in (
    ("L-4/int+None-Int64-null", [1, None, 3], ("Int64", (1, None, 3)), ("Float64", (1.0, None, 3.0))),
    ("L-4/bool+None-Boolean", [True, None], ("Boolean", (True, None)), ("Object", (True, None))),
    ("L-4/str+None-String", ["a", None], ("String", ("a", None)), ("Object", ("a", None))),
    ("L-4/all-None", [None, None], *_banded(INFER_BAND, ("Null", (None, None)), ("Int64", (None, None)))),
    ("L-4/int-past-2**63-refused", [1, 2**63, 3], *_banded(INFER_BAND, "SchemaError", "OverflowError")),
    ("L-4/int-then-float-refused", [1, 2.5], *_banded(INFER_BAND, "SchemaError", "TypeError")),
):
    add(_cid, (lambda v=_vals: _pl_infer(v)), _exp, _wrong)

add("L-5/Series-arrow_c_stream-no-arrow_c_array", lambda: (hasattr(pl.Series, "__arrow_c_stream__"), hasattr(pl.Series, "__arrow_c_array__"),
                                                           hasattr(pl.DataFrame, "__arrow_c_stream__")), (True, False, True), (True, True, True))


class _ArrowSchema(C.Structure):
    pass


_ArrowSchema._fields_ = [("format", C.c_char_p), ("name", C.c_char_p), ("metadata", C.c_char_p), ("flags", C.c_int64),
                         ("n_children", C.c_int64), ("children", C.POINTER(C.POINTER(_ArrowSchema))),
                         ("dictionary", C.POINTER(_ArrowSchema)), ("release", C.CFUNCTYPE(None, C.POINTER(_ArrowSchema))),
                         ("private_data", C.c_void_p)]


class _ArrowArrayStream(C.Structure):
    pass


_ArrowArrayStream._fields_ = [("get_schema", C.CFUNCTYPE(C.c_int, C.POINTER(_ArrowArrayStream), C.POINTER(_ArrowSchema))),
                              ("get_next", C.c_void_p), ("get_last_error", C.c_void_p),
                              ("release", C.CFUNCTYPE(None, C.POINTER(_ArrowArrayStream))), ("private_data", C.c_void_p)]


def _pl_export_format(s) -> tuple[str, str | None]:
    """The Arrow format string (and the dictionary's value format) of a polars Series' C stream,
    read with ctypes only (no pyarrow) -- `A0-P §5` / C-3."""
    get = C.pythonapi.PyCapsule_GetPointer
    get.restype, get.argtypes = C.c_void_p, [C.py_object, C.c_char_p]
    cap = s.__arrow_c_stream__()
    st = C.cast(get(cap, b"arrow_array_stream"), C.POINTER(_ArrowArrayStream)).contents
    sch = _ArrowSchema()
    assert st.get_schema(C.byref(st), C.byref(sch)) == 0
    try:
        fmt = sch.format.decode()
        # a struct-wrapped stream (a DataFrame) is not what we export here; a Series is the flat field
        dfmt = sch.dictionary.contents.format.decode() if sch.dictionary else None
        return fmt, dfmt
    finally:
        sch.release(C.byref(sch))


add("L-6/String-exports-utf8_view", lambda: _pl_export_format(pl.Series("s", ["a", None])), ("vu", None), ("u", None))
add("L-6/Float64-exports-double", lambda: _pl_export_format(pl.Series("f", [1.5, NAN, None])), ("g", None), ("f", None))
add("L-6/UInt64-exports-uint64", lambda: _pl_export_format(pl.Series("u", [1], dtype=pl.UInt64)), ("L", None), ("l", None))
add("L-6/Datetime-us-exports-timestamp-us", lambda: _pl_export_format(pl.Series("d", [0], dtype=pl.Datetime("us")))[0].split(":")[0],
    "tsu", "tsn")
add("L-6/Categorical-exports-dict-uint32-string_view", lambda: _pl_export_format(pl.Series("c", ["a", "b"], dtype=pl.Categorical)),
    ("I", "vu"), ("i", "u"))


class _StreamOnly:
    def __init__(self, s):
        self._s = s

    def __arrow_c_stream__(self, requested_schema=None):
        return self._s.__arrow_c_stream__(requested_schema)


add("L-7/pl.Series-imports-a-capsule-stream", lambda: pl.Series("x", _StreamOnly(pl.Series("y", [1, 2]))).to_list(), [1, 2], None)
add("L-7/pd.Series-wraps-a-capsule-as-a-scalar", lambda: (len(pd.Series([_StreamOnly(pl.Series("y", [1, 2]))])),
                                                          str(pd.Series([_StreamOnly(pl.Series("y", [1, 2]))]).dtype)), (1, "object"), (2, "int64"))


# ---- R-A1-6: the per-element dispatch-frame table (granularity.in_per_element_loop()'s pinned table) --
DISPATCH_FRAMES = frozenset({
    ("pandas.core.algorithms", "map_array"),            # Series.map / Series.apply / DataFrame.map / Categorical.map
    ("pandas.core.apply", "apply_series_generator"),    # DataFrame.apply(axis=1) row loop
    ("polars.series.series", "map_elements"),           # the polars map_elements Python shim
})
MAX_FRAMES = 8


def _frames_hit(run: Callable[[Callable[[Any], Any]], Any]) -> tuple[tuple[str, str], ...]:
    """Run `run(udf)`; the udf walks at most MAX_FRAMES caller frames and records every table hit."""
    hits: set[tuple[str, str]] = set()

    def udf(x):
        fr = sys._getframe(1)
        for _ in range(MAX_FRAMES):
            if fr is None:
                break
            key = (fr.f_globals.get("__name__"), fr.f_code.co_name)
            if key in DISPATCH_FRAMES:
                hits.add(key)
            fr = fr.f_back
        return x

    run(udf)
    return tuple(sorted(hits))


add("R-A1-6/Series.map", lambda: _frames_hit(lambda u: pd.Series([1, 2]).map(u)), (("pandas.core.algorithms", "map_array"),), ())
add("R-A1-6/Series.apply", lambda: _frames_hit(lambda u: pd.Series([1.5]).apply(u)), (("pandas.core.algorithms", "map_array"),), ())
add("R-A1-6/DataFrame.map", lambda: _frames_hit(lambda u: pd.DataFrame({"a": [1]}).map(u)),
    (("pandas.core.algorithms", "map_array"), ("pandas.core.apply", "apply_series_generator")), ())
add("R-A1-6/Categorical.map", lambda: _frames_hit(lambda u: pd.Series(["a"], dtype="category").map(u)),
    (("pandas.core.algorithms", "map_array"),), ())
add("R-A1-6/DataFrame.apply-axis1", lambda: _frames_hit(lambda u: pd.DataFrame({"a": [1], "s": ["x"]}).apply(lambda r: u(r["a"]), axis=1)),
    (("pandas.core.apply", "apply_series_generator"),), ())
add("R-A1-6/polars-Series.map_elements", lambda: _frames_hit(lambda u: pl.Series([1, 2]).map_elements(u, return_dtype=pl.Int64)),
    (("polars.series.series", "map_elements"),), ())
add("R-A1-6/polars-Expr.map_elements", lambda: _frames_hit(
    lambda u: pl.DataFrame({"a": [1]}).select(pl.col("a").map_elements(u, return_dtype=pl.Int64))),
    (("polars.series.series", "map_elements"),), ())
add("R-A1-6/direct-user-loop-no-hit", lambda: _frames_hit(lambda u: [u(x) for x in (1, 2)]), (), (("pandas.core.algorithms", "map_array"),))
add("R-A1-6/empty-axis-probe-no-hit", lambda: _frames_hit(
    lambda u: pd.DataFrame({"a": pd.Series([], dtype="int64")}).apply(lambda s: u(0), axis=1)), (),
    (("pandas.core.apply", "apply_series_generator"),))


# ---------------------------------------------------------------------------------------------------
# the gates
# ---------------------------------------------------------------------------------------------------
# The pinned SIZE of the registry: a cell deleted (or a loop silently emptied) turns V-A0-2 RED.
PINNED_CELL_COUNT = 243
_BY_ID = {c.cid: c for c in CELLS}


@functools.lru_cache(maxsize=None)
def observe(cid: str) -> Any:
    return _BY_ID[cid].probe()


def verify(cid: str, expected: Any) -> None:
    """THE verifier (shared by the pin test and the perturbation control)."""
    got = observe(cid)
    assert got == expected, f"oracle drift in cell {cid}: pandas {pd.__version__} / polars {pl.__version__} observed {got!r}, pinned {expected!r}"


def test_cell_ids_unique():
    assert len(_BY_ID) == len(CELLS), "duplicate cell ids"


@pytest.mark.parametrize("cid", [c.cid for c in CELLS])
def test_oracle_cell(cid):
    """V-A0-1: one SPOT per pinned fact, against the installed pandas / polars."""
    verify(cid, _BY_ID[cid].expected)


def _vacuous_cells(verifier: Callable[[str, Any], None]) -> list[str]:
    vacuous = []
    for c in CELLS:
        assert c.wrong != c.expected, f"{c.cid}: the perturbation equals the pinned value"
        try:
            verifier(c.cid, c.wrong)
        except AssertionError:
            continue  # RED under the perturbation: the pin discriminates
        vacuous.append(c.cid)
    return vacuous


def test_perturbation_control():
    """V-A0-2: every expected cell, flipped ONE AT A TIME to its plausible wrong value, must make the
    SAME verifier report a mismatch. A cell whose perturbation stays green is a vacuous pin."""
    assert len(CELLS) == PINNED_CELL_COUNT, f"cell registry size {len(CELLS)} != pinned {PINNED_CELL_COUNT} (a shrunk table is RED)"
    vacuous = _vacuous_cells(verify)
    assert not vacuous, f"perturbed cells that stayed GREEN (vacuous pins): {vacuous}"


def test_perturbation_control_catches_a_vacuous_verifier():
    """The control's own negative: a verifier that never compares (the vacuity V-A0-2 exists to catch)
    leaves EVERY perturbed cell green, and the control reports all of them."""
    assert _vacuous_cells(lambda cid, expected: observe(cid)) == [c.cid for c in CELLS]
