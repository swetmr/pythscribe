"""The missing-value KIND a kernel sees and returns is exactly what `engine="python"` hands the same UDF, on every
storage the engine admits, on every supported pandas (2.2 and 3.0), through every entry point.

pandas decides the missing value a UDF is handed: a `Series.map` element is the column's own missing value (a masked
numeric's is a float nan), and a row field of `DataFrame.apply(axis=1)` is the frame's common row dtype's `na_value`
whenever that dtype is not `object` (the column's own otherwise). The engine reads that decision at ONE authority,
`_pandas_reader.missing_kind_of` (the dtype's `na_value`, never its name: pandas 2.2's `string[pyarrow_numpy]` is
NAMED `string` and hands nan).

The sweep is generated: storage (every admitted dtype the installed pandas has, by name and storage) x the missing
marker the column is built with (None / nan / pd.NA, and no missing value) x entry (`wasm(f)(s)`, `s.pipe(wasm(f))`,
`s.map(f, engine=)` where pandas has the protocol; `wasm(f)(df)` and `df.apply(f, axis=1, engine=)` over the column
alone, beside a twin of its own storage, beside a float64 column, and beside every other storage) x kernels that
observe the kind (`str()`, `is None`, `==`, `len()`, arithmetic, concatenation), each cell the engine
(`fallback="raise"`) against `engine="python"` by THE exact judge. A cell is EQUAL / EQUAL_RAISE / REFUSED (a named
refusal: loud) / DIFFERENT; any DIFFERENT is RED.

Paired controls: `missing_kind_swapped` (the authority hands the other kind) is RED on every pandas;
`missing_kind_by_dtype_name` (a K2 str field's kind keyed on the common dtype's NAME, the rule before this fix) is RED
on pandas 2.2 (on pandas 3 every name agrees with its `na_value`, so that rule is not observable there).
"""
from __future__ import annotations

import json
import os
import warnings
from pathlib import Path

import pytest

from conftest import gate_import

pd = gate_import("pandas")
np = gate_import("numpy")

from m3_common import engine_env, pandas_protocol  # noqa: E402,F401
from test_relprep3_route_sweep import same_result  # noqa: E402 -- THE exact judge
from pythscribe import wasm  # noqa: E402
from pythscribe.data import _pandas_reader as R  # noqa: E402
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.data import layout as L  # noqa: E402
from pythscribe.decorators import WasmEngineRefusal, WasmOutputOverflow  # noqa: E402

PANDAS22 = E._ver(pd.__version__) < (3, 0)

KERNELS = '''
def k_str(x) -> str:
    return str(x)


def k_is_none(x) -> bool:
    return x is None


def k_self_eq(x) -> bool:
    return x == x


def k_len(x) -> int:
    return len(x)


def k_add(x) -> float:
    return x + 1.0


def k_cat(x) -> str:
    return x + "!"


def r_str(row) -> str:
    return str(row["a"])


def r_is_none(row) -> bool:
    return row["a"] is None


def r_self_eq(row) -> bool:
    return row["a"] == row["a"]


def r_len(row) -> int:
    return len(row["a"])


def r_add(row) -> float:
    return row["a"] + 1.0


def r_both(row) -> str:
    return str(row["a"]) + "|" + str(row["b"])
'''
ELEMENT_KERNELS = ("k_str", "k_is_none", "k_self_eq", "k_len", "k_add", "k_cat")
ROW_KERNELS = ("r_str", "r_is_none", "r_self_eq", "r_len", "r_add", "r_both")

# ------------------------------------------------------------------------------------------------------ the axes
MARKERS = {"None": None, "nan": float("nan"), "NA": "NA", "-": "-"}  # "-": the column holds no missing value
VALUES = {"str": ["a", "\U0001d518", "", "bc"], "int": [1, -2, 0, 7], "float": [1.5, -0.0, 2.0, -3.25],
          "bool": [True, False, True, False]}


def storages() -> list:
    """(name, dtype, element kind): every storage the engine admits that the installed pandas has -- the object
    column, the three `string` storages (python, pyarrow, and pandas 2.2's `pyarrow_numpy`), pandas 3's `str` (both
    storages), the masked numerics and `boolean`, and numpy float64 (the nan-as-value column)."""
    out = [("object", object, "str"), ("string[python]", "string[python]", "str"),
           ("string[pyarrow]", "string[pyarrow]", "str")]
    if PANDAS22:
        out.append(("string[pyarrow_numpy]", pd.StringDtype("pyarrow_numpy"), "str"))
    else:
        out += [("str[pyarrow]", pd.StringDtype("pyarrow", na_value=np.nan), "str"),
                ("str[python]", pd.StringDtype("python", na_value=np.nan), "str")]
    out += [("Int64", "Int64", "int"), ("Int32", "Int32", "int"), ("Float64", "Float64", "float"),
            ("Float32", "Float32", "float"), ("boolean", "boolean", "bool"), ("float64", "float64", "float")]
    return out


def column(dtype, kind: str, marker: str, n: int = 4, pos: int = 1):
    """The storage's column with the marker at `pos` (or none); None when pandas cannot build it (recorded)."""
    vals = list(VALUES[kind][:n])
    if marker != "-":
        vals[pos] = pd.NA if marker == "NA" else MARKERS[marker]
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return pd.Series(vals, dtype=dtype)
    except (TypeError, ValueError):
        return None


def _engine(**kw):
    return wasm(fallback="raise", **kw)


SERIES_ENTRIES = {"wrapper": lambda f, s: wasm(f, fallback="raise")(s),
                  "pipe": lambda f, s: s.pipe(wasm(f, fallback="raise"))}
FRAME_ENTRIES = {"wrapper": lambda f, df: wasm(f, fallback="raise")(df)}
if pandas_protocol():
    SERIES_ENTRIES["protocol"] = lambda f, s: s.map(f, engine=_engine())
    FRAME_ENTRIES["protocol"] = lambda f, df: df.apply(f, axis=1, engine=_engine())


def python_map(f, s):
    return s.map(f)  # engine="python": pandas' own element loop (pandas 2.2 has no engine= on map)


def python_rows(f, df):
    return df.apply(f, axis=1, engine="python") if PANDAS22 else df.apply(f, axis=1)


def outcome(call):
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # no fallback warning may hide behind a value
        try:
            return ("ok", call())
        except (WasmEngineRefusal, WasmOutputOverflow) as e:  # a NAMED refusal: loud by contract
            return ("refused", getattr(e, "reason", None))
        except Exception as e:  # noqa: BLE001 -- the oracle's / the engine's own exception IS the observation
            return ("raise", type(e), str(e))


def judge(got, want) -> str:
    if got[0] == "refused":
        return "REFUSED"
    if got[0] == want[0] == "ok":
        return "EQUAL" if same_result(got[1], want[1]) == [] else "DIFFERENT"
    if got[0] == want[0] == "raise":
        return "EQUAL_RAISE" if got[1:] == want[1:] else "DIFFERENT"
    return "DIFFERENT"


def frame_shapes(name, dtype, kind, marker):
    """(shape, builder) of the frames a storage's column `a` sits in: alone; beside a twin of its own storage (the
    common row dtype is the storage itself); beside a float64 column; beside every other storage (holding a None-built
    missing value at another row), so the common row dtype runs over pandas' whole `find_common_type` cross."""
    a = lambda: column(dtype, kind, marker)  # noqa: E731
    out = [("alone", lambda: pd.DataFrame({"a": a()})),
           ("twin", lambda: pd.DataFrame({"a": a(), "b": column(dtype, kind, marker, pos=2)})),
           ("float64", lambda: pd.DataFrame({"a": a(), "b": [0.5, 1.5, 2.5, 3.5]}))]
    for other, odt, okind in storages():
        if other != name:
            out.append((f"with:{other}", lambda odt=odt, okind=okind: pd.DataFrame(
                {"a": a(), "b": column(odt, okind, "None", pos=2)})))
    return out


def cells():
    """Every (cell id, kind of entry, kernel, builder, entry) of the sweep, and the unbuildable (storage, marker)
    pairs (pandas refuses to build them: recorded, never silently dropped)."""
    out, unbuildable = [], []
    for name, dtype, kind in storages():
        for marker in MARKERS:
            if column(dtype, kind, marker) is None:
                unbuildable.append(f"{name}/{marker}")
                continue
            for entry in SERIES_ENTRIES:
                for k in ELEMENT_KERNELS:
                    out.append((f"{name}/{marker}/map-{entry}/{k}", "map", k,
                                lambda d=dtype, kd=kind, m=marker: column(d, kd, m), entry))
            for shape, b in frame_shapes(name, dtype, kind, marker):
                if b()["a"] is None or (shape.startswith("with:") and marker not in ("None", "-")):
                    continue  # (the storage cross runs on the None-built column; the marker axis on alone / twin)
                ks = ROW_KERNELS if shape != "alone" else ROW_KERNELS[:-1]
                for entry in FRAME_ENTRIES:
                    for k in ks:
                        out.append((f"{name}/{marker}/rows-{shape}-{entry}/{k}", "rows", k, b, entry))
    return out, unbuildable


def _frame_ok(b) -> bool:
    try:
        df = b()
        return all(c is not None for c in df.columns)
    except (TypeError, ValueError):
        return False


def run_sweep(m) -> dict:
    """{cell id: (verdict, holds a missing value)}."""
    out = {}
    cs, _ = cells()
    for cid, kind, k, b, entry in cs:
        f = getattr(m, k)
        if kind == "map":
            want = outcome(lambda: python_map(f, b()))
            got = outcome(lambda: SERIES_ENTRIES[entry](f, b()))
            miss = bool(b().isna().any())
        else:
            want = outcome(lambda: python_rows(f, b()))
            got = outcome(lambda: FRAME_ENTRIES[entry](f, b()))
            miss = bool(b().isna().any().any())
        out[cid] = (judge(got, want), miss)
    return out


def summary(v: dict) -> str:
    miss = [x for x, has in v.values() if has]
    return (f"{len(v)} cells, {len(miss)} with a missing value: "
            + ", ".join(f"{k} {miss.count(k)}" for k in ("EQUAL", "EQUAL_RAISE", "REFUSED", "DIFFERENT")))


def sweep_bad(v: dict, m) -> list[str]:
    """RED reasons: any DIFFERENT cell, and vacuity (too little compiled, no crossings, a storage never compiled on a
    missing-bearing cell, the observing kernels never compiled on a missing row)."""
    bad = [f"{c}: DIFFERENT" for c, (x, _) in v.items() if x == "DIFFERENT"]
    compiled_miss = {c for c, (x, has) in v.items() if has and x in ("EQUAL", "EQUAL_RAISE")}
    if len(compiled_miss) * 4 < sum(has for _, has in v.values()):
        bad.append(f"vacuous: {len(compiled_miss)} compiled missing-value cells")
    for name, _, _ in storages():
        if not any(c.startswith(name + "/") for c in compiled_miss):
            bad.append(f"vacuous: storage {name} never compiled on a missing-value cell")
    for k in ("k_str", "r_str", "r_both", "k_is_none", "r_is_none"):
        if not any(c.endswith("/" + k) for c in compiled_miss):
            bad.append(f"vacuous: kernel {k} never compiled on a missing-value cell")
    if sum(E.udf_for(getattr(m, k), fallback="raise").batch_crossings for k in ELEMENT_KERNELS + ROW_KERNELS) == 0:
        bad.append("vacuous: no batch crossed into the engine")
    return bad


# ------------------------------------------------------------------------------------------------------- the sweep
def test_missing_kind_equals_engine_python_on_every_storage_and_entry(engine_env, import_source):
    m = import_source(KERNELS, "floor2_mkind_kernels")
    v = run_sweep(m)
    _, unbuildable = cells()
    print(f"[floor2 missing-kind] pandas {pd.__version__}: {summary(v)}; unbuildable {unbuildable}")
    if os.environ.get("PYTHSCRIBE_SWEEP_DUMP"):  # the per-cell verdicts, for a main-vs-head comparison
        Path(os.environ["PYTHSCRIBE_SWEEP_DUMP"]).write_text(json.dumps(v, indent=0, sort_keys=True), encoding="utf-8")
    assert sweep_bad(v, m) == [], sweep_bad(v, m)[:40]
    if PANDAS22:  # the reviewer's witness: a homogeneous pyarrow_numpy frame hands nan
        for entry in FRAME_ENTRIES:
            assert v[f"string[pyarrow_numpy]/None/rows-alone-{entry}/r_str"] == ("EQUAL", True)


def test_the_authority_reads_the_missing_value_not_the_name():
    """`missing_kind_of` over every admitted dtype: the kind is what `na_value` IS (the oracle: the object pandas
    hands at a missing slot of a one-row frame of that dtype)."""
    seen = []
    for name, dtype, kind in storages():
        s = column(dtype, kind, "None")
        if s is None or name in ("object", "float64"):
            continue
        handed = pd.DataFrame({"a": s}).iloc[1]["a"]  # the row pandas' apply(axis=1) hands (`DataFrame._ixs`)
        want = (L.AS_PD_NA if handed is pd.NA else L.AS_NAN_FLOAT if isinstance(handed, float) and handed != handed
                else L.AS_NONE)
        assert R.missing_kind_of(s.dtype) == want, (name, handed)
        seen.append((name, want))
    assert {w for _, w in seen} == {L.AS_PD_NA, L.AS_NAN_FLOAT}, seen  # both kinds exist on every supported pandas


# ------------------------------------------------------------------------------------------------ paired controls
def _red_under(fault, monkeypatch, import_source, tag) -> dict:
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    m = import_source(KERNELS, f"floor2_mkind_kernels_{tag}")
    return run_sweep(m)


def test_control_the_sweep_is_red_when_the_missing_kind_is_swapped(engine_env, import_source, monkeypatch):
    v = _red_under("missing_kind_swapped", monkeypatch, import_source, "swap")
    diff = [c for c, (x, _) in v.items() if x == "DIFFERENT"]
    assert diff, "the missing-kind sweep is GREEN with the kind swapped at its authority"
    assert any("/rows-" in c for c in diff) and any("/map-" in c for c in diff), diff[:10]


def test_control_the_sweep_is_red_when_the_row_kind_is_keyed_on_the_dtype_name(engine_env, import_source,
                                                                                 monkeypatch):
    v = _red_under("missing_kind_by_dtype_name", monkeypatch, import_source, "name")
    diff = sorted(c for c, (x, _) in v.items() if x == "DIFFERENT")
    if not PANDAS22:  # pandas 3: every string dtype's name agrees with its na_value -- the old rule is not observable
        assert diff == [], diff[:10]
        return
    assert diff and all(c.startswith("string[pyarrow_numpy]/") for c in diff), diff[:10]
    assert "string[pyarrow_numpy]/None/rows-alone-wrapper/r_str" in diff, diff
