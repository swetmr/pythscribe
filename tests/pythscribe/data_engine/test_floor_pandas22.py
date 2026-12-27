"""The pandas 2.2 floor (Python 3.11 / 3.12, pyarrow 20+): the two reader mechanisms whose answer depended on the
pandas major, generated sweeps through the SHIPPED path, each with a paired control that is RED on every leg.

M2 -- the Arrow source of a pyarrow-backed string column (`_pandas_reader.arrow_source`): pandas 3 exports the Series
itself (`Series.__arrow_c_stream__`); pandas 2.2 has no Series capsule, so the reader takes the array's own
`__arrow_array__()` ChunkedArray (the object pandas 3's export wraps). The sweep crosses every Arrow-backed string dtype
the installed pandas has x the A.4 kernels the corpus admits on a missing-bearing column x column shapes (no missing,
a missing first / middle / last, one row, two chunks) x the wrapper entries, engine (`fallback="raise"`) against the
oracle (`s.map(f)`) by THE exact judge; and, on a pandas whose Series has the capsule, reads each column BOTH ways
(the capsule removed from the class) and requires byte-identical wire columns (same chunks, offsets, validity).
Control `arrow_source_series_only` (the reader handed the Series only) with the capsule removed: RED (the read fails).

M3 -- the D-8 object pre-filter (`admission._admit_object`): pandas 2.2's `infer_dtype(skipna=True)` reports a float
column holding `None` as `mixed-integer-float` (pandas 3: `floating`); the pre-filter now runs over the non-missing
objects (`stored_objects`), so its class is the same on every pandas. The sweep crosses the D-8 element types x the
missing markers x the marker's position x kernels, engine against the oracle. Control `object_prefilter_skipna` (the
pre-filter over the column with skipna) under pandas 2.2's inference (the installed one on the floor; on pandas 3 the
2.2 answer is reproduced for exactly the float-with-None columns): RED (the admitted cells are refused).
"""
from __future__ import annotations

import inspect
import math
import warnings

import pytest

from conftest import gate_import

pd = gate_import("pandas")
np = gate_import("numpy")

from m3_common import engine_env  # noqa: E402,F401
from test_relprep3_route_sweep import same_result  # noqa: E402 -- THE exact judge
from pythscribe import wasm  # noqa: E402
from pythscribe.data import _pandas_reader as R  # noqa: E402
from pythscribe.data import admission as A  # noqa: E402
from pythscribe.data import layout as L  # noqa: E402
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.decorators import WasmEngineRefusal, WasmOutputOverflow  # noqa: E402

PANDAS3 = E._ver(pd.__version__) >= (3, 0)
SERIES_CAPSULE = hasattr(pd.Series, "__arrow_c_stream__")

KERNELS = '''
def fstr(s: str) -> str:
    return f'I am a {s}'


def slen(s: str) -> int:
    try:
        return len(s)
    except TypeError:
        return -1


def isnone_s(s: str | None) -> bool:
    return s is None


def opt_s(s: str | None) -> str | None:
    if s is None:
        return None
    return s + '!'


def isnone_f(x: float | None) -> bool:
    return x is None


def opt_f(x: float | None) -> float | None:
    if x is None:
        return None
    return x + 1.0


def arith_f(x: float) -> float:
    return x * 2.0 + 1.0


def isnone_i(x: int | None) -> bool:
    return x is None


def opt_i(x: int | None) -> int | None:
    if x is None:
        return None
    return x + 1


def isnone_b(x: bool | None) -> bool:
    return x is None


def dbl_i(x: int) -> int:
    return x + x


def neg_f(x: float) -> float:
    return -x


def not_b(x: bool) -> bool:
    return not x


def inv0(x: float) -> float:
    return 1.0 / (x - x)


def rsum(r) -> float:
    return r["a"] + r["b"]


def risum(r) -> int:
    return r["a"] * 2 + r["b"]


def rlen(r) -> int:
    return len(r["s"])


def rnone(r) -> bool:
    return r["a"] is None
'''

# ------------------------------------------------------------------------------------------------- the axes
STR_EDGE = ["", "a", "\U0001d518", "\x00", "é", "ß", "a long string past twelve bytes", "İ", " a b "]


def arrow_dtypes() -> list:
    """Every pyarrow-backed string dtype the installed pandas has (each is `str-pyarrow` in the admission table)."""
    gate_import("pyarrow")
    out = ["string[pyarrow]"]
    try:
        out.append(pd.StringDtype("pyarrow_numpy"))  # pandas 2.2's nan-semantics string (removed in pandas 3)
    except (TypeError, ValueError):
        pass
    if PANDAS3:
        out.append(pd.StringDtype("pyarrow", na_value=np.nan))  # pandas 3's `str` with pyarrow
    assert all(A.dtype_class(pd.Series(["a"], dtype=d)) == "str-pyarrow" for d in out)
    return out


def str_shapes() -> list:
    """(name, values, chunks): the edge strings with no missing, one missing first / middle / last, one row; and the
    same values split in two Arrow chunks."""
    rows = [("none", STR_EDGE, 1), ("one", ["a"], 1)]
    for pos in ("first", "middle", "last"):
        v = list(STR_EDGE)
        v.insert({"first": 0, "middle": len(v) // 2, "last": len(v)}[pos], None)
        rows.append((f"missing_{pos}", v, 1))
    rows.append(("two_chunks", STR_EDGE, 2))
    rows.append(("two_chunks_missing", STR_EDGE[:3] + [None] + STR_EDGE[3:], 2))
    rows.append(("sliced", [None] + STR_EDGE, "slice"))  # an Arrow chunk with a non-zero offset (`s.iloc[1:]`)
    rows.append(("sliced_missing", ["x"] + STR_EDGE[:2] + [None] + STR_EDGE[2:], "slice"))
    return rows


def build(values, dtype, chunks):
    if chunks == "slice":
        s = pd.Series(values, dtype=dtype).iloc[1:].reset_index(drop=True)
        assert s.array.__arrow_array__().chunk(0).offset == 1, "the sliced shape must reach the reader with an offset"
        return s
    if chunks == 1:
        return pd.Series(values, dtype=dtype)
    h = len(values) // 2
    s = pd.concat([pd.Series(values[:h], dtype=dtype), pd.Series(values[h:], dtype=dtype)], ignore_index=True)
    assert s.array.__arrow_array__().num_chunks == 2, "the two-chunk shape must reach the reader as two chunks"
    return s


ENTRIES = {"wrapper": lambda f, s: wasm(f, fallback="raise")(s),
           "pipe": lambda f, s: s.pipe(wasm(f, fallback="raise"))}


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
    """EQUAL / EQUAL_RAISE / REFUSED (a named refusal: loud) / DIFFERENT."""
    if got[0] == "refused":
        return "REFUSED"
    if got[0] == want[0] == "ok":
        return "EQUAL" if same_result(got[1], want[1]) == [] else "DIFFERENT"
    if got[0] == want[0] == "raise":
        return "EQUAL_RAISE" if got[1:] == want[1:] else "DIFFERENT"
    return "DIFFERENT"


def str_cells():
    return [(f"{getattr(d, 'storage', d)}-{getattr(d, 'na_value', '')}-{shape}-{k}-{entry}", d, values, chunks, k, entry)
            for d in arrow_dtypes() for shape, values, chunks in str_shapes()
            for k in ("fstr", "slen", "isnone_s", "opt_s") for entry in ENTRIES]


def run_str_sweep(m) -> dict:
    """{cell id: verdict} over the M2 sweep; the engine's crossings are counted (anti-vacuity)."""
    out = {}
    for cid, d, values, chunks, k, entry in str_cells():
        f = getattr(m, k)
        want = outcome(lambda: build(values, d, chunks).map(f))
        got = outcome(lambda: ENTRIES[entry](f, build(values, d, chunks)))
        out[cid] = judge(got, want)
    return out


def sweep_ok(verdicts: dict, crossings: int) -> list[str]:
    bad = [f"{c}: {v}" for c, v in verdicts.items() if v not in ("EQUAL", "EQUAL_RAISE", "REFUSED")]
    compiled = sum(v in ("EQUAL", "EQUAL_RAISE") for v in verdicts.values())
    if not verdicts or compiled * 2 < len(verdicts) or crossings == 0:
        bad.append(f"vacuous: {compiled} of {len(verdicts)} cells compiled, {crossings} crossings")
    return bad


def crossings(m, names) -> int:
    return sum(E.udf_for(getattr(m, n), fallback="raise").batch_crossings for n in names)  # the sweep's strict UDFs


# ---------------------------------------------------------------------------------------------- M2: the sweep
def test_floor_arrow_strings_equal_the_oracle(engine_env, import_source):
    m = import_source(KERNELS, "floor_m2_kernels")
    v = run_str_sweep(m)
    assert sweep_ok(v, crossings(m, ["fstr", "slen", "isnone_s", "opt_s"])) == [], v
    print(f"[floor M2] {len(v)} cells: " + ", ".join(f"{k} {list(v.values()).count(k)}"
                                                    for k in ("EQUAL", "EQUAL_RAISE", "REFUSED")))


def test_floor_arrow_source_without_the_series_capsule(engine_env, import_source, monkeypatch):
    """The pandas 2.2 arm on any pandas: with `Series.__arrow_c_stream__` removed from the class (pandas 2.2 has none),
    the sweep is the same; and where the Series HAS the capsule, both sources give byte-identical wire columns."""
    m = import_source(KERNELS, "floor_m2_nocap_kernels")
    both = {}
    if SERIES_CAPSULE:
        for cid, d, values, chunks, *_ in str_cells():
            col = R.read_column(build(values, d, chunks), "c", entry=A.SERIES_MAP)
            both[cid] = (col.data, bytes(col.offsets), col.validity, col.null_count, col.missing_kind, col.length)
        monkeypatch.delattr(pd.Series, "__arrow_c_stream__")
    for cid, d, values, chunks, *_ in str_cells():
        s = build(values, d, chunks)
        assert not hasattr(s, "__arrow_c_stream__")
        col = R.read_column(s, "c", entry=A.SERIES_MAP)
        if both:
            assert (col.data, bytes(col.offsets), col.validity, col.null_count, col.missing_kind, col.length) == both[cid], cid
    v = run_str_sweep(m)
    assert sweep_ok(v, crossings(m, ["fstr", "slen", "isnone_s", "opt_s"])) == [], v


def test_control_the_arrow_source_sweep_is_red_when_the_series_alone_is_read(engine_env, import_source, monkeypatch,
                                                                              record_property):
    """RED as required: `arrow_source_series_only` hands the reader a Series that has no capsule (pandas 2.2's; here the
    class capsule removed on any pandas): every Arrow cell fails to read, so the sweep reports non-loud failures."""
    if SERIES_CAPSULE:
        monkeypatch.delattr(pd.Series, "__arrow_c_stream__")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "arrow_source_series_only")
    record_property("control_required", "RED")
    m = import_source(KERNELS, "floor_m2_mut_kernels")
    v = run_str_sweep(m)
    bad = sweep_ok(v, crossings(m, ["fstr", "slen", "isnone_s", "opt_s"]))
    record_property("control_observed", "RED" if bad != [] else "GREEN")
    assert bad != []


# ------------------------------------------------------------------------------------------ M3: the D-8 sweep
OBJ_ELEMS = {"float": ([1.5, -0.0, 0.5, 1e300, math.inf], ["isnone_f", "opt_f", "arith_f"]),
             "int": ([1, -7, 2 ** 53 + 1, 0], ["isnone_i", "opt_i"]),
             "str": (["a", "", "\U0001d518", "é"], ["isnone_s", "opt_s", "slen"]),
             "bool": ([True, False, True], ["isnone_b"])}


def obj_cells():
    rows = []
    for elem, (vals, ks) in OBJ_ELEMS.items():
        shapes = [("none", list(vals))]
        for marker in ("None", "nan"):
            for pos in ("first", "middle", "last"):
                v = list(vals)
                v.insert({"first": 0, "middle": len(v) // 2, "last": len(v)}[pos], None if marker == "None" else math.nan)
                shapes.append((f"{marker}_{pos}", v))
        rows += [(f"{elem}-{shape}-{k}", v, k) for shape, v in shapes for k in ks]
    return rows


def run_obj_sweep(m) -> dict:
    out = {}
    for cid, values, k in obj_cells():
        f = getattr(m, k)
        want = outcome(lambda: pd.Series(values, dtype=object).map(f))
        got = outcome(lambda: wasm(f, fallback="raise")(pd.Series(values, dtype=object)))
        out[cid] = judge(got, want)
    return out


OBJ_KERNELS = ["isnone_f", "opt_f", "arith_f", "isnone_i", "opt_i", "isnone_s", "opt_s", "slen", "isnone_b"]
# the cells D-8 must ADMIT on every pandas (a float column whose missing marker is None: S2 of the RCA)
FLOAT_NONE = [c for c, *_ in obj_cells() if c.startswith("float-None_")]


def test_floor_object_columns_equal_the_oracle(engine_env, import_source):
    m = import_source(KERNELS, "floor_m3_kernels")
    v = run_obj_sweep(m)
    assert sweep_ok(v, crossings(m, OBJ_KERNELS)) == [], v
    assert [c for c in FLOAT_NONE if v[c] == "REFUSED"] == [], v  # the pre-filter admits them on every pandas
    print(f"[floor M3] {len(v)} cells: " + ", ".join(f"{k} {list(v.values()).count(k)}"
                                                    for k in ("EQUAL", "EQUAL_RAISE", "REFUSED")))


def _pandas22_inference(monkeypatch):
    """pandas 2.2's `infer_dtype(skipna=True)` on a float object column holding `None` (`mixed-integer-float`): the
    installed one on the floor; on pandas 3 reproduced for exactly that input (every other input: pandas' own)."""
    if not PANDAS3:
        return
    real = pd.api.types.infer_dtype

    def infer_dtype(values, skipna=True):
        got = real(values, skipna=skipna)
        objs = list(values)
        if got == "floating" and any(o is None for o in objs):
            return "mixed-integer-float"
        return got

    assert "skipna" in inspect.signature(real).parameters
    monkeypatch.setattr(pd.api.types, "infer_dtype", infer_dtype)


def test_floor_object_prefilter_under_the_pandas22_inference(engine_env, import_source, monkeypatch):
    """The fix holds under pandas 2.2's inference on any leg: the float-with-None cells are admitted and equal."""
    _pandas22_inference(monkeypatch)
    m = import_source(KERNELS, "floor_m3_22_kernels")
    v = run_obj_sweep(m)
    assert sweep_ok(v, crossings(m, OBJ_KERNELS)) == [], v
    assert [c for c in FLOAT_NONE if v[c] != "EQUAL" and v[c] != "EQUAL_RAISE"] == [], v


def test_control_the_object_sweep_is_red_when_the_prefilter_reads_the_column(engine_env, import_source, monkeypatch,
                                                                             record_property):
    """RED as required: `object_prefilter_skipna` (the pre-filter over the column with skipna, the pre-floor code) under
    pandas 2.2's inference refuses the float-with-None cells the oracle answers."""
    _pandas22_inference(monkeypatch)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "object_prefilter_skipna")
    record_property("control_required", "RED")
    m = import_source(KERNELS, "floor_m3_mut_kernels")
    v = run_obj_sweep(m)
    refused = [c for c in FLOAT_NONE if v[c] == "REFUSED"]
    record_property("control_observed", "RED" if refused != [] else "GREEN")
    assert refused != []


# ------------------------------------------------------------- M0: every dtype class of the reader, both entries
FLOAT_EDGE = [0.0, -0.0, 1.5, -2.5, 5e-324, 1e300, math.inf, -math.inf, math.nan, -math.nan]
INT_EDGE = [0, 1, -1, 7, 2 ** 53 + 1, 2 ** 62, -(2 ** 63)]


def class_columns() -> list:
    """(dtype class, column name, builder, kernels): one or more columns of EVERY class `admission.dtype_class` names in
    its contract that a pandas Series can hold (the object / pyarrow-string classes are M3 / M2's), with and without
    missing values; each builder is checked to land in its class."""
    S = pd.Series
    rows = [
        ("np-int", "int64", lambda: S(INT_EDGE, dtype="int64"), ["dbl_i"]),
        ("np-int", "int32", lambda: S([0, 1, -7, 2 ** 31 - 1], dtype="int32"), ["dbl_i"]),
        ("np-int", "uint8", lambda: S([0, 1, 255], dtype="uint8"), ["dbl_i"]),
        # inv0: a row's exception is the HOST's (its type and message: `float division by zero` on CPython 3.12,
        # `division by zero` on 3.14), never the compiled module's -- the cross-minor witness of the contract
        ("np-float", "float64", lambda: S(FLOAT_EDGE, dtype="float64"), ["neg_f", "arith_f", "inv0"]),
        ("np-float", "float32", lambda: S([0.5, -0.0, 3.25], dtype="float32"), ["neg_f"]),
        ("np-bool", "bool", lambda: S([True, False, True]), ["not_b"]),
        ("masked-int", "Int64", lambda: S([1, None, -2, 2 ** 53 + 1], dtype="Int64"), ["opt_i", "isnone_i", "dbl_i"]),
        ("masked-int", "Int64-full", lambda: S([1, -2, 3], dtype="Int64"), ["opt_i", "dbl_i"]),
        ("masked-float", "Float64", lambda: S([1.5, None, -0.0], dtype="Float64"), ["opt_f", "isnone_f", "neg_f"]),
        ("boolean", "boolean", lambda: S([True, None, False], dtype="boolean"), ["isnone_b", "not_b"]),
        ("str-python", "string[python]", lambda: S(["a", None, "\U0001d518"], dtype="string[python]"),
         ["slen", "isnone_s", "fstr"]),
        ("category", "category", lambda: S(pd.Categorical(["a", None, "b"])), ["slen"]),
        ("datetime", "datetime64", lambda: S(pd.to_datetime(["2024-01-01", None])), ["isnone_f"]),
    ]
    for cls, _, b, _ in rows:
        assert A.dtype_class(b()) == cls, (cls, A.dtype_class(b()))
    named = set(A.dtype_class.__doc__.split("One of:")[1].split(".")[0].replace("\n", " ").replace(" ", "").split(","))
    covered = {c for c, *_ in rows} | {"object", "str-pyarrow"}  # (M3 / M2 sweep those two)
    assert named - covered == {"arrow-other", "multi", "other"}, named - covered  # (no pandas 2.2/3.0 Series reaches them
    return rows                                                                  # admitted; refused by name)


FRAMES = {
    "float-float": (lambda: pd.DataFrame({"a": [1.5, -0.0, math.nan], "b": [2.0, 1e300, 1.0]}), ["rsum"]),
    "int-int": (lambda: pd.DataFrame({"a": [1, -3, 2 ** 40], "b": [4, 5, -6]}), ["risum"]),
    "int-float": (lambda: pd.DataFrame({"a": pd.Series([1, 2, 3], dtype="int64"), "b": [0.5, -1.5, 2.0]}), ["rsum"]),
    "Float64": (lambda: pd.DataFrame({"a": pd.Series([1.0, None], dtype="Float64"),
                                      "b": pd.Series([2.0, 3.0], dtype="Float64")}), ["rsum", "rnone"]),
    "str-float": (lambda: pd.DataFrame({"s": ["ab", "", "\U0001d518"], "a": [1.0, 2.0, 3.0]}), ["rlen"]),
}


def run_class_sweep(m) -> dict:
    out = {}
    for cls, name, b, ks in class_columns():
        for k in ks:
            f = getattr(m, k)
            for entry in ENTRIES:
                want = outcome(lambda: b().map(f))
                got = outcome(lambda: ENTRIES[entry](f, b()))
                out[f"{cls}-{name}-{k}-{entry}"] = judge(got, want)
    for name, (b, ks) in FRAMES.items():
        for k in ks:
            g = getattr(m, k)
            want = outcome(lambda: b().apply(g, axis=1))
            got = outcome(lambda: wasm(g, fallback="raise")(b()))
            out[f"rows-{name}-{k}"] = judge(got, want)
    return out


CLASS_KERNELS = ["dbl_i", "neg_f", "arith_f", "inv0", "not_b", "opt_i", "isnone_i", "opt_f", "isnone_f", "isnone_b", "slen",
                 "isnone_s", "fstr", "rsum", "risum", "rlen", "rnone"]


def test_floor_every_dtype_class_equals_the_oracle(engine_env, import_source):
    m = import_source(KERNELS, "floor_m0_kernels")
    v = run_class_sweep(m)
    assert sweep_ok(v, crossings(m, CLASS_KERNELS)) == [], v
    assert v["np-float-float64-inv0-wrapper"] == "EQUAL_RAISE", v  # the host's own ZeroDivisionError text
    print(f"[floor M0] {len(v)} cells: " + ", ".join(f"{k} {list(v.values()).count(k)}"
                                                    for k in ("EQUAL", "EQUAL_RAISE", "REFUSED")))


# ------------------------------- M6 / M9: `row.<name>` for the Series attributes only pandas 2.2 has (3.0 removed them)
FLOOR_ONLY_ATTRS = ("backfill", "bool", "first", "last", "pad", "ravel", "swapaxes", "view")


def test_floor_row_attribute_reads_of_floor_series_attributes_follow_the_installed_pandas(engine_env, import_source):
    """`row.<name>` for every name pandas 2.2's Series has and pandas 3's lacks: on pandas 2.2 the oracle reads the
    bound METHOD (a value computed from it would be a silent wrong value), so the engine refuses it
    (`row-attribute-collision`; the default fallback then runs pandas' own `apply`); on pandas 3 the oracle reads the
    column, and the engine compiles the same read, equal to the oracle (the installed pandas decides;
    the full generated sweep is test_floor_row_attrs.py). The same column read by subscript (`row["<name>"]`) is a
    field and compiles, equal to the oracle, on both."""
    names = FLOOR_ONLY_ATTRS
    live = {n for n in dir(pd.Series) if not n.startswith("_")}
    assert (set(names) <= live) is (not PANDAS3), sorted(set(names) & live)
    src = "".join(f"def a_{n}(row) -> float:\n    return row.{n} * 2.0\n\n\n"
                  f"def s_{n}(row) -> float:\n    return row[{n!r}] * 2.0\n\n\n" for n in names)
    m = import_source(src, "floor_m6_kernels")
    for n in names:
        df = lambda: pd.DataFrame({n: [1.5, -0.0], "b": [1.0, 2.0]})  # noqa: E731
        got = outcome(lambda: wasm(getattr(m, f"a_{n}"), fallback="raise")(df()))
        if PANDAS3:
            assert judge(got, outcome(lambda: df().apply(getattr(m, f"a_{n}"), axis=1))) == "EQUAL", (n, got)
        else:
            assert got == ("refused", "row-attribute-collision"), (n, got)
        want = outcome(lambda: df().apply(getattr(m, f"s_{n}"), axis=1))
        sub = outcome(lambda: wasm(getattr(m, f"s_{n}"), fallback="raise")(df()))
        assert judge(sub, want) == "EQUAL", (n, sub, want)
    assert sum(E.udf_for(getattr(m, f"s_{n}"), fallback="raise").batch_crossings for n in names) == len(names)


# ------------------------------------------ M3: the pre-filter against main's, over the missing-marker catalogue
def marker_catalogue() -> list:
    """Every missing marker pandas' `isna` recognises in an object column (each checked to be one), plus non-missing
    look-alikes: the kinds D-8's marker rule and `infer_dtype`'s skipna treat differently."""
    import decimal

    ms = [None, math.nan, -math.nan, np.nan, np.float64("nan"), pd.NA, pd.NaT, np.datetime64("NaT"),
          np.timedelta64("NaT"), decimal.Decimal("NaN")]
    assert all(bool(pd.isna(m)) for m in ms)
    return ms


ELEMS = {"float": [1.5, -0.0, 1e300], "int": [1, -7, 2 ** 62], "str": ["a", "", "\U0001d518"], "bool": [True, False],
         "float_int": [1.5, 2], "str_int": ["a", 1], "empty": []}


def prefilter_cells():
    out = []
    for ek, vals in ELEMS.items():
        out.append((f"{ek}-none", list(vals)))
        for mi, mk in enumerate(marker_catalogue()):
            for pos in ("first", "last"):
                v = list(vals)
                v.insert(0 if pos == "first" else len(v), mk)
                out.append((f"{ek}-m{mi}-{pos}", v))
            out.append((f"{ek}-m{mi}-and-None", list(vals) + [mk, None]))
    return out


def admit_verdict(values):
    try:
        return ("admitted", A.admit_series(pd.Series(values, dtype=object), "c", entry=A.SERIES_MAP))
    except WasmEngineRefusal as e:
        return ("refused", e.reason)


def test_floor_object_prefilter_equals_mains_except_the_pandas22_none_cells(monkeypatch):
    """The admission verdict (class or refusal reason) of every generated object column with the new pre-filter
    against main's (`object_prefilter_skipna` IS main's line): identical on pandas 3; on pandas 2.2 different ONLY
    where main's pre-filter over-refused a float column holding `None` (pandas 2.2's `infer_dtype` bug), and there
    the verdict is D-8's marker rule over a float column, as on pandas 3."""
    cells = prefilter_cells()
    new = {cid: admit_verdict(v) for cid, v in cells}
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "object_prefilter_skipna")
    old = {cid: admit_verdict(v) for cid, v in cells}
    diff = {cid: (old[cid], new[cid]) for cid, _ in cells if old[cid] != new[cid]}
    if PANDAS3:
        assert diff == {}, diff
    else:
        none_float = {cid for cid, v in cells if any(x is None for x in v)
                      and all(type(x) is float for x in v if not pd.isna(x)) and any(type(x) is float for x in v)}
        assert set(diff) <= none_float, sorted(set(diff) - none_float)
        # past the pre-filter the class is float and D-8's marker rule decides, as on pandas 3: admitted, or (an
        # np.float64 nan beside None) the marker refusal
        assert all(n in (("admitted", "object:float"), ("refused", "object-missing-mixed")) for _, n in diff.values()), diff
        assert any(n == ("admitted", "object:float") for _, n in diff.values()), diff
        assert diff, "pandas 2.2's infer_dtype bug no longer reproduces: the floor's M3 premise changed"
    assert len(cells) == 7 * (1 + 10 * 3)


# ------------------------------- M7: an exported capsule released on a thread that is inside the producer's own code
# The producer holds no lock (its release callbacks and capsule destructors are each ONE atomic dict operation), so the
# property M7 guards, "a release that runs on a thread already inside the producer completes", is judged at EVERY line
# of producer code: the export, the capsule destructors and the release callbacks (`_cdata.py` frames). The scenarios
# can deadlock (the control's by design), and a deadlocked thread keeps what it planted for the life of its process, so
# every scenario runs in a child process (`producer_reentry.py`, through the capped spawner, which terminates and reaps
# it); this process then checks that its own producer is untouched and still round-trips.
import producer_reentry as reentry  # noqa: E402

REPO_ROOT = reentry.os.path.dirname(reentry.os.path.dirname(reentry.os.path.dirname(reentry.HERE)))
DE_TESTS = "tests/pythscribe/data_engine/"
# the reviewer's sequence: the floor test, the deadlock control, then a normal producer round-trip, in ONE process
ONE_PROCESS = [DE_TESTS + "test_floor_pandas22.py::test_floor_an_export_released_inside_the_producer_does_not_deadlock",
               DE_TESTS + "test_floor_pandas22.py::test_control_a_producer_lock_deadlocks",
               DE_TESTS + "test_m2_cdata.py::test_producer_roundtrip_through_our_consumer_releases_once"]
ONE_PROCESS_TIMEOUT = 900  # s: the backstop (the three take about 25 s); a hang is the spawner's TIMEOUT_RC, i.e. RED
IN_PROCESS_TIMEOUT = 900  # s: the backstop; the planted hang is judged from the round-trip's own start (HANG_WATCH)
HANG_WATCH_AFTER = 30.0  # s after the round-trip test starts (it takes milliseconds): its child ends itself
# the judge's watchdog in the child: armed when the watched test's setup starts, so a slow start never counts
_HANG_WATCH_PLUGIN = '''
import faulthandler
import os


_OUT = []


def pytest_runtest_setup(item):
    if item.nodeid.endswith(os.environ["N630_HANG_WATCH_TEST"]):
        # its own file: pytest's fd capture would swallow a banner written to stderr when the process ends
        _OUT.append(open(os.environ["N630_HANG_WATCH_FILE"], "w"))
        faulthandler.dump_traceback_later(float(os.environ["N630_HANG_WATCH_AFTER"]), exit=True, file=_OUT[0])
'''


def test_floor_an_export_released_inside_the_producer_does_not_deadlock():
    got = reentry.sweep()
    assert got["rc"] == 0 and got["hung"] is None and got["done"], \
        f"a release inside the producer deadlocked or the sweep child failed: {got}"
    assert got["lines"] > 10 and got["in_release"], got  # the line axis reaches the release callbacks
    want = {(n, k) for n in reentry.SCENARIOS for k in range(got["lines"])}
    assert got["ok"] == want, f"cases not seen to finish: {sorted(want - got['ok'])[:10]}"
    assert got["live"][0] == got["live"][1] and got["none_keys"] == 0, got
    assert reentry.producer_intact() == []


def test_control_a_producer_lock_deadlocks(record_property):
    """RED as required: with a plain (non-re-entrant) Lock around every release callback (planted by the tracer, the
    pre-#630 design), a release run inside a release callback never returns. Each scenario runs in its own child,
    which the spawner terminates on its timeout; without the planted lock the same children return (so a run that
    always times out cannot pass as a deadlock); and this process's producer is untouched afterwards."""
    # a child terminated before it entered the scenario is an error, never a deadlock (judged on a real child)
    spawn = reentry._spawn()
    late = spawn.run_capped([reentry.sys.executable, "-c", "import time; print('AT 3', flush=True); time.sleep(60)"],
                            timeout=3)
    assert late[0] == spawn.TIMEOUT_RC and reentry.classify(*late).startswith("error"), late
    record_property("control_required", "RED")
    assert reentry.scenario_verdicts(locked=False) == {n: "returned" for n in reentry.SCENARIOS}
    locked = reentry.scenario_verdicts(locked=True)
    record_property("control_observed", "RED" if locked == {n: "deadlocked" for n in reentry.SCENARIOS} else "GREEN")
    assert locked == {n: "deadlocked" for n in reentry.SCENARIOS}
    assert reentry.producer_intact() == []


def test_floor_the_deadlock_control_then_a_roundtrip_in_one_process_passes():
    """The floor test, the deadlock control and then a normal producer round-trip, in ONE test process (a child, under
    the spawner's hard timeout): all three pass, never hang."""
    rc, out = reentry.pytest_in_one_process(ONE_PROCESS, ONE_PROCESS_TIMEOUT, env=_child_env(), cwd=REPO_ROOT)
    assert rc == 0 and "3 passed" in out, (rc, out[-3000:])


# round 3's design, planted back: the control's scenarios on daemon threads of the TEST process, abandoned on timeout
_IN_PROCESS_PLUGIN = """
import pytest


@pytest.hookimpl(tryfirst=True)
def pytest_collection_finish(session):
    import threading

    import producer_reentry as reentry
    from pythscribe.data import _cdata, layout

    def in_process(locked, timeout=reentry.CASE_TIMEOUT):
        lines, inside = reentry.first_line_inside_a_release(_cdata, layout)
        out = {}
        for name, scenario in reentry.release_paths(_cdata, layout):
            lock = threading.Lock() if locked else None
            t = threading.Thread(target=lambda: reentry.inside_the_producer(_cdata, layout, scenario, inside[0], lock),
                                 daemon=True)
            t.start()
            t.join(3.0)
            out[name] = "deadlocked" if t.is_alive() else "returned"
        return out
    reentry.scenario_verdicts = in_process
"""


def _child_env(extra: str | None = None) -> dict:
    from pythscribe.data import _cdata

    up = reentry.os.path.dirname
    root = up(up(up(reentry.os.path.abspath(_cdata.__file__))))
    env = reentry.os.environ.copy()
    env["PYTHONPATH"] = reentry.os.pathsep.join([p for p in (extra, root, env.get("PYTHONPATH")) if p])
    return env


def test_control_the_in_process_deadlock_control_hangs_the_next_test(tmp_path, record_property):
    """RED as required: with round 3's in-process scenarios planted back (a plugin replacing the runner), the same
    one-process sequence HANGS at the round-trip and the spawner terminates it."""
    record_property("control_required", "RED")
    (tmp_path / "n630_in_process.py").write_text(_IN_PROCESS_PLUGIN, encoding="utf-8")
    (tmp_path / "n630_hang_watch.py").write_text(_HANG_WATCH_PLUGIN, encoding="utf-8")
    env = _child_env(str(tmp_path))
    watch = tmp_path / "hang_watch.txt"
    env.update(N630_HANG_WATCH_TEST=ONE_PROCESS[-1].split("/")[-1], N630_HANG_WATCH_AFTER=str(HANG_WATCH_AFTER),
               N630_HANG_WATCH_FILE=str(watch))
    rc, out = reentry.pytest_in_one_process(["-p", "n630_hang_watch", "-p", "n630_in_process", *ONE_PROCESS[1:]],
                                            IN_PROCESS_TIMEOUT, env=env, cwd=REPO_ROOT)
    hung = rc == reentry._spawn().TIMEOUT_RC or (
        rc == 1 and watch.exists() and watch.read_text(encoding="utf-8").startswith(reentry.HANG_BANNER))
    record_property("control_observed", "RED" if hung else "GREEN")
    assert hung, (rc, out[-3000:])
    # the hang is the round-trip's: the control ran (and failed its own producer check), the round-trip never ended
    assert "test_control_a_producer_lock_deadlocks FAILED" in out, out[-3000:]
    last = [ln for ln in out.splitlines() if "::" in ln][-1]
    assert last.split()[0].endswith("::test_producer_roundtrip_through_our_consumer_releases_once") and not \
        {"PASSED", "FAILED", "ERROR"} & set(last.split()), out[-3000:]  # its node id, and no result after it


def test_control_the_producer_check_is_red_on_a_leaked_patch_or_a_hang(monkeypatch, record_property):
    """RED as required: `producer_intact` reports a class whose `__arrow_c_array__` is not the producer's (the leak of
    round 3), and a round-trip that does not finish; each planted in this process and undone."""
    record_property("control_required", "RED")
    import threading

    from pythscribe.data import _cdata

    real = _cdata.ExportedArray.__arrow_c_array__

    def leaked_export(self, requested_schema=None):
        return real(self, requested_schema)
    monkeypatch.setattr(_cdata.ExportedArray, "__arrow_c_array__", leaked_export)
    got = reentry.producer_intact()
    assert len(got) == 1 and "not the producer's" in got[0], got

    gate = threading.Event()

    def blocked_export(self, requested_schema=None):
        gate.wait()
        raise RuntimeError("released by the control")  # exports nothing: no live export outlasts the control
    monkeypatch.setattr(_cdata.ExportedArray, "__arrow_c_array__", blocked_export)
    try:
        got = reentry.producer_intact(timeout=1.0)
    finally:
        gate.set()
    assert any("did not finish" in g for g in got), got
    held = []

    def leaking_export(self, requested_schema=None):
        held.append(real(self, requested_schema))  # one more export, never released while `held` lives
        return real(self, requested_schema)
    monkeypatch.setattr(_cdata.ExportedArray, "__arrow_c_array__", leaking_export)
    got = reentry.producer_intact()
    record_property("control_observed", "RED" if any(g.startswith("live exports") for g in got) else "GREEN")
    assert any(g.startswith("live exports") for g in got), got
    monkeypatch.undo()
    held.clear()
    assert reentry.producer_intact() == []


# --------------------------------------- M8: the pickled-kernel check on a pre-3.12 AST (no `FunctionDef.type_params`)
def test_floor_the_pickled_kernel_check_reads_a_pre_312_ast(monkeypatch):
    """CPython 3.11's `ast.FunctionDef` has no `type_params` (PEP 695 is 3.12): the unpickle-time source check must not
    read it unconditionally (it raised AttributeError there). The 3.11 AST is reproduced on any leg by deleting the
    field from every parsed def; the admitted form passes and a def with another decorator is still refused."""
    import ast

    from pythscribe.data import engine as E
    from pythscribe.decorators import WasmInternalError

    real = ast.parse

    def parse_311(*a, **kw):
        tree = real(*a, **kw)
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and hasattr(n, "type_params"):
                del n.type_params
        return tree

    monkeypatch.setattr(ast, "parse", parse_311)
    assert not hasattr(ast.parse("def f(x): pass").body[0], "type_params")
    node = E.check_pickled_source("f", "def f(x: float) -> float:\n    return x * 2.0\n")
    assert node.name == "f"
    with pytest.raises(WasmInternalError):
        E.check_pickled_source("f", "@other\ndef f(x: float) -> float:\n    return x\n")
