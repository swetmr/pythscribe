"""Spine M2 (plan 2.3, 2.6): the admission table, the bind-time exact-element scan and the refusal
factory -- V-A2-3, V-XU5-1 (unit legs), V-XU5-2 (unit leg), V-XU5-3 (probe legs), V-XU2-5, and the
`_non_exact` ONE-definition control (#493a NC47, spine V-XU5-1 (d)).

Every property is paired with its named mutant, applied by monkeypatch, which must turn it RED
(`assert_red`). A mutant that stays green is a vacuous test and fails here.
"""
from __future__ import annotations

import ast
import enum
import json
import math
import struct
from contextlib import contextmanager, nullcontext
from pathlib import Path

import pytest

from conftest import gate, gate_import

pd = gate_import("pandas")
np = gate_import("numpy")

import pythscribe.runtime as RT  # noqa: E402
from pythscribe import decorators as D  # noqa: E402
from pythscribe.data import _engine_present, _engine_probe  # noqa: E402
from pythscribe.data import admission as A  # noqa: E402
from pythscribe.data import _pandas_reader as R  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE_TABLE = ROOT / "tests/fixtures/spine_m2/lane_exactness.3.14.json"


class Mode(enum.StrEnum):
    FAST = "fast"


class U(str):
    def upper(self):  # the silent-VALUE witness (k2_subclass_value_probe [B1])
        return "X"


def refusal(fn, *a, **k):
    with pytest.raises(D.WasmEngineRefusal) as ei:
        fn(*a, **k)
    return ei.value


def assert_red(check, *mutants):
    """`check()` must pass on the clean tree and FAIL (AssertionError / unexpected exception) under
    each mutant context."""
    check()
    for m in mutants:
        with m():
            try:
                check()
            except (Exception, pytest.fail.Exception):  # pytest.raises' "DID NOT RAISE" is a BaseException
                continue
            raise AssertionError(f"mutant {m.__name__} stayed GREEN: the check is vacuous")


# ---------------------------------------------------------------------------- _non_exact (NC47)
def test_non_exact_one_definition_full_table():
    defs = []
    for p in (ROOT / "pythscribe").rglob("*.py"):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            names = [n.name] if isinstance(n, ast.FunctionDef) else \
                [t.id for t in getattr(n, "targets", []) if isinstance(t, ast.Name)] if isinstance(n, ast.Assign) else []
            defs += [(nm, p.relative_to(ROOT).as_posix()) for nm in names if nm in ("_non_exact", "EXACT", "EXACT_ELEM")]
    assert sorted(defs) == [("EXACT", "pythscribe/runtime/__init__.py"), ("EXACT_ELEM", "pythscribe/runtime/__init__.py"),
                            ("_non_exact", "pythscribe/runtime/__init__.py")], defs
    for key in ("int", "float", "bool", "str", "list[int]", "list[float]", "list[bool]", "list[str]"):
        RT._non_exact(key, [] if key.startswith("list") else RT.EXACT[key]())  # every key present
    assert RT._non_exact("int", 1) is False and RT._non_exact("int", True) is True
    assert RT._non_exact("float", np.float64(1.0)) is True and RT._non_exact("bool", 1) is True
    assert RT._non_exact("str", Mode.FAST) is True and RT._non_exact("str", "fast") is False
    assert RT._non_exact("list[str]", ["a"]) is False and RT._non_exact("list[str]", ("a",)) is True
    assert RT._non_exact("list[int]", [1, True]) is True


# ------------------------------------------------------------------------------------ V-A2-3
REFUSED = [
    (pd.Series([1.0], dtype="float16"), "dtype-not-admitted"),
    (pd.Series(pd.to_timedelta([1], unit="s")), "dtype-not-admitted"),
    (pd.Series(pd.period_range("2020", periods=2)), "dtype-not-admitted"),
    (pd.Series(pd.arrays.SparseArray([0, 1])), "dtype-not-admitted"),
    (pd.Series(pd.to_datetime(["2020-01-01", None])), "timestamp-read"),
    (pd.Series(pd.to_datetime(["2020-01-01"]).tz_localize("UTC")), "timestamp-read"),
    (pd.Series(["a", "b", "a", None], dtype="category"), "category-under-map"),
    (pd.Series([1, 1.5], dtype=object), "object-mixed"),
    (pd.Series([1, "a"], dtype=object), "object-mixed"),
    (pd.Series(["a", None, math.nan], dtype=object), "object-missing-mixed"),
    (pd.Series([np.True_, None], dtype=object), "column-element-not-exact"),
    (pd.Series([np.int64(2**62), None], dtype=object), "column-element-not-exact"),
    (pd.Series([2**63], dtype=object), "object-int-out-of-range"),
    (pd.Series([1, math.nan], dtype=object), "object-missing-mixed"),
    (pd.Series(["a", pd.NaT], dtype=object), "object-mixed"),
    (pd.Series([None, None], dtype=object), "object-dtype"),
]
REFUSED = [r for r in REFUSED if r[0] is not None]


@pytest.mark.parametrize("s,reason", REFUSED, ids=[f"{r[1]}:{r[0].dtype}" for r in REFUSED])
def test_refused_dtypes_name_column_and_dtype(s, reason):
    e = refusal(R.read_column, s, "col_x", entry=A.SERIES_MAP, parameter="x")
    assert e.reason == reason, (e.reason, str(e))
    assert e.column == "col_x" and e.parameter == "x" and "col_x" in str(e)
    if reason in ("dtype-not-admitted", "timestamp-read", "category-under-map"):
        assert str(s.dtype) in str(e)


def test_datetime_unread_on_the_wire_and_projection():
    s = pd.Series(pd.to_datetime(["2020-01-01", None]).tz_localize("Asia/Kolkata"))
    col = R.read_column(s, "t", entry=A.FRAME_APPLY, reads=False)  # an unread column crosses the wire
    unit = {"s": 0, "ms": 1, "us": 2, "ns": 3}[s.dtype.unit]
    assert col.type_tag == 14 and col.null_count == 1 and col.aux == (unit | 0x100) and col.extra["tz"] == "Asia/Kolkata"
    df = pd.DataFrame({"a": [1, 2], "t": pd.to_datetime(["2020", "2021"])})
    assert R.read_frame(df, ["a"])[0] is not None  # the unread timestamp never blocks projection (D-5)
    assert refusal(R.read_frame, df, ["a", "t"]).reason == "timestamp-read"


ADMITTED = [pd.Series([1, None], dtype="Int8"), pd.Series([1.5, None], dtype=object),
            pd.Series(["x", None], dtype=object), pd.Series(["x", math.nan], dtype=object),
            pd.Series([True, None], dtype=object), pd.Series([1, None], dtype=object),
            pd.Series([1, 2], dtype="uint64"), pd.Series(["é", None]), pd.Series([0.5], dtype="float32")]


@pytest.mark.parametrize("s", ADMITTED, ids=[str(s.dtype) + str(i) for i, s in enumerate(ADMITTED)])
def test_admitted_cross(s):
    R.read_column(s, "c", entry=A.SERIES_MAP)


def test_d8_isinstance_mutant_and_refusal_arm_mutants(monkeypatch):
    """The `isinstance`-instead-of-`type is` mutant admits `[np.float64(1.5), None]` (np.float64
    subclasses float): the oracle hands `v + v` as numpy.float64, the kernel a Python float -- the type
    half of the observation contract. (Measured: `[np.True_, None]` is NOT a discriminating witness
    for this mutant -- numpy.bool_ does not subclass bool -- so it stays a plain refusal SPOT.)"""
    from contextlib import contextmanager

    s = pd.Series([np.float64(1.5), None], dtype=object)
    seen = []
    s.map(lambda v: seen.append(type(v)))
    assert seen[0] is np.float64  # what the UDF receives under engine="python"

    def check():
        assert refusal(R.read_column, s, "b", entry=A.SERIES_MAP).reason == "column-element-not-exact"

    @contextmanager
    def isinstance_scan():
        with pytest.MonkeyPatch.context() as m:
            m.setattr(RT, "_non_exact", lambda t, v: not all(isinstance(x, RT.EXACT_ELEM[t]) for x in v))
            yield

    assert_red(check, isinstance_scan)

    cat = pd.Series(["a", "b"], dtype="category")

    def check_cat():
        assert refusal(R.read_column, cat, "c", entry=A.SERIES_MAP).reason == "category-under-map"

    @contextmanager
    def category_admitted_under_map():
        with pytest.MonkeyPatch.context() as m:
            m.setattr(A, "SERIES_MAP", "<deleted arm>")
            yield

    assert_red(check_cat, category_admitted_under_map)


def test_category_under_apply_admitted_and_the_map_oracle_witnesses():
    s = pd.Series(["a", "b", "a", None], dtype="category")
    assert str(s.map(lambda v: v.upper() if isinstance(v, str) else v).dtype) == "category"  # fable r1 B3
    col = R.read_column(s, "c", entry=A.FRAME_APPLY)
    assert col.type_tag == 13 and col.null_count == 1 and col.dictionary.length == 2


def test_frame_labels_n4():
    df = pd.DataFrame([[1, 2], [3, 4]], columns=["a", "a"])
    e = refusal(A.admit_frame, df, ["a"])
    assert e.reason == "duplicate-column-label" and e.column == "a"
    assert isinstance(df.apply(lambda r: r["a"], axis=1), pd.DataFrame)  # the oracle expands: never first-match
    e = refusal(A.admit_frame, pd.DataFrame({"a": [1]}), [0])
    assert e.reason == "column-not-a-label" and e.column == 0
    # OQ1 (a): a NumPy int column under C = float64 is admitted (the row is pandas' float64 array); the same column
    # under the pre-OQ1 refusal (the paired control) is the old D-1 refusal
    assert str(A.admit_frame(pd.DataFrame({"a": [1], "b": [1.5]}), ["a"])) == "float64"
    assert refusal(A.admit_frame, pd.DataFrame({"a": [True]}), ["a"]).reason == "row-dtype-not-admitted"
    assert refusal(A.admit_frame, pd.DataFrame({"a": [1], "b": pd.array([2], dtype="Int64")}), ["a"]).reason \
        == "row-conversion-not-exact"  # a numpy column under a masked C (its NaN would become pd.NA)
    # D-1 clarification (M2 build): numpy float64 under C = Float64 is refused too (loud over-refusal)
    assert refusal(A.admit_frame, pd.DataFrame({"a": [1.5], "b": pd.array([2.5], dtype="Float64")}), ["a"]).reason \
        == "row-conversion-not-exact"


def test_invalid_utf8_lone_surrogate_named():
    e = refusal(R.read_column, pd.Series(["ok", "\ud800"], dtype=object), "s", entry=A.SERIES_MAP)
    assert e.reason == "invalid-utf8" and e.row == 1 and e.column == "s"


@contextmanager
def branch_unwrapped():
    """Control: the reader's one refusal boundary removed (the pre-SF2 shape, a branch left unwrapped)."""
    with pytest.MonkeyPatch.context() as m:
        m.setattr(R, "_boundary", lambda column, parameter: nullcontext())
        yield


def test_every_read_branch_refuses_through_the_one_boundary():
    """fable review SF2 (SPOTs, shipped path `read_column`): a read-time condition in ANY branch is a
    named refusal through `_refusal`, naming the column and the parameter, not only in `read_capsule`.
    Legs: a lone surrogate in an object category's categories (the `_read_object` branch, which was
    unwrapped), and string data over the i32 offset range (`LayoutTooLarge`, injected at the encoder)
    on the python-`str` branch. The pyarrow-`str` branch is in `test_arrow_sources_refuse_named`."""
    cats = pd.Index(["ok", "\ud800"], dtype=object)  # explicit: pandas 3 would infer `str` categories
    cat = pd.Series(pd.Categorical.from_codes([0, 1], categories=cats))
    assert str(cat.dtype.categories.dtype) == "object"

    def check_cat():
        e = refusal(R.read_column, cat, "cc", entry=A.FRAME_APPLY, parameter="r")
        assert (e.reason, e.column, e.parameter) == ("invalid-utf8", "cc", "r") and "'cc'" in str(e)

    def too_large(objs, valid):
        raise R.LayoutTooLarge("2147483648 bytes of string data exceed the i32 offset range")

    def check_large():
        with pytest.MonkeyPatch.context() as m:
            m.setattr(R, "encode_str_objects", too_large)
            e = refusal(R.read_column, pd.Series(["a"], dtype=pd.StringDtype("python")), "cl",
                        entry=A.SERIES_MAP, parameter="x")
        assert (e.reason, e.column, e.parameter) == ("string-data-too-large", "cl", "x") and "'cl'" in str(e)

    assert_red(check_cat, branch_unwrapped)
    assert_red(check_large, branch_unwrapped)


def test_arrow_sources_refuse_named():
    """The Arrow-producer legs of SF1 / SF2 / SF4 (shipped paths; needs pyarrow):
    SF1 `pa.array([None, None])` (Arrow `null`, 0 buffers) -> `dtype-not-admitted` naming the column;
    SF2 a pandas `string[pyarrow]` column holding invalid UTF-8 -> `invalid-utf8` naming the column
    and row (the `str-pyarrow` branch goes through the same boundary as `read_capsule`);
    SF4 a pyarrow dictionary whose valid index reaches a null value -> observed missing and counted."""
    pa = gate_import("pyarrow")
    from pythscribe.data import layout as L

    e = refusal(R.read_capsule, pa.array([None, None]), "cn", parameter="x")
    assert (e.reason, e.column, e.parameter) == ("dtype-not-admitted", "cn", "x") and "null" in str(e)

    bad = pa.Array.from_buffers(pa.string(), 2, [None, pa.py_buffer(struct.pack("<3i", 0, 1, 2)),
                                                 pa.py_buffer(b"a\xff")])
    s = pd.Series(pd.arrays.ArrowStringArray(pa.chunked_array([bad])))
    assert A.dtype_class(s) == "str-pyarrow"

    def check_pa_str():
        e = refusal(R.read_column, s, "cs", entry=A.SERIES_MAP, parameter="x")
        assert (e.reason, e.column, e.parameter, e.row) == ("invalid-utf8", "cs", "x", 1)

    assert_red(check_pa_str, branch_unwrapped)

    d = pa.DictionaryArray.from_arrays(pa.array([0, 1, 0], pa.int32()), pa.array(["a", None]))
    rc = L.read_batch(L.write_batch([R.read_capsule(d, "dd")]), L.ALIGN)[0][0]
    assert (rc.valid, rc.values, rc.null_count) == ([True, False, True], ["a", None, "a"], 1)


def test_timestamp_read_same_reason_on_both_paths():
    """fable review SF3 (SPOT): R-A2-3's timestamp row is ONE contract ("wire ok; a kernel reading it
    is refused", D-5), so pandas `datetime64`, polars `Datetime` and a pyarrow timestamp give the SAME
    reason name `timestamp-read`, and an unread one crosses the wire as TIMESTAMP on both paths.
    Control `capsule-reads-leg-dropped` (the pre-SF3 shape: `read_capsule` has no `reads` leg, so a
    timestamp falls to the generic `dtype-not-admitted`) goes RED."""
    import datetime

    from pythscribe.data import layout as L

    pdt = pd.Series(pd.to_datetime(["2020-01-01", None]))
    assert refusal(R.read_column, pdt, "t", entry=A.SERIES_MAP).reason == "timestamp-read"
    sources = []
    try:
        import polars as pl

        sources.append(("polars", pl.Series([datetime.datetime(2020, 1, 1), None])))
    except ImportError:
        pass
    try:
        import pyarrow as pa

        sources.append(("pyarrow", pa.array([0, None], pa.timestamp("ms", tz="UTC"))))
    except ImportError:
        pass
    gate(bool(sources), "neither polars nor pyarrow is importable: the capsule leg needs an Arrow producer")

    def check():
        for label, src in sources:
            e = refusal(R.read_capsule, src, "t", parameter="x")
            assert (e.reason, e.column, e.parameter) == ("timestamp-read", "t", "x"), (label, e.reason, str(e))
            col = R.read_capsule(src, "t", reads=False)
            assert col.type_tag == L.TIMESTAMP and col.null_count == 1, label

    @contextmanager
    def capsule_reads_leg_dropped():
        real = R.read_capsule

        def no_reads_leg(obj, column, *, parameter=None, missing_kind=L.AS_NONE, reads=True):
            col = real(obj, column, parameter=parameter, missing_kind=missing_kind, reads=False)
            if col.type_tag == L.TIMESTAMP:
                raise A.refuse("Arrow type timestamp is not admitted", reason="dtype-not-admitted",
                               column=column, parameter=parameter)
            return col

        with pytest.MonkeyPatch.context() as m:
            m.setattr(R, "read_capsule", no_reads_leg)
            yield

    assert_red(check, capsule_reads_leg_dropped)


# ------------------------------------------------------------------------- V-XU5-1 unit legs
# pandas 3's DEFAULT `str` is python-storage without pyarrow (py -3.14 here) and pyarrow-storage with it
# (the conda leg): only the python-storage default holds Python objects, so only it is scanned.
DEFAULT_PY = pd.Series(["a"]).dtype.storage == "python"
MODE_COLUMNS = {"string[python]": lambda v: pd.Series([v], dtype=pd.StringDtype("python"))}
if DEFAULT_PY:
    MODE_COLUMNS["default-str"] = lambda v: pd.Series([v])


def cat_py(values):
    """A categorical whose categories are python-storage strings (the default without pyarrow)."""
    if DEFAULT_PY:
        return pd.Series(values, dtype="category")
    return pd.Series(values, dtype=pd.StringDtype("python", na_value=float("nan"))).astype("category")


def _bind_k1(s, param="raw"):
    return R.read_column(s, "c", entry=A.SERIES_MAP, parameter=param)


def _bind_k2(df, col="c"):
    return R.read_frame(df, [col])


def test_xu5_1_unit_legs():
    assert str(pd.Series([Mode.FAST]).dtype) == "str"  # measured: the 3.0.x default is `str`
    if not DEFAULT_PY:  # Arrow-native storage holds no Python object: admitted, the oracle sees a plain str
        _bind_k1(pd.Series([Mode.FAST]))
        assert pd.Series([Mode.FAST]).map(type).iloc[0] is str
    for name, mk in MODE_COLUMNS.items():
        e = refusal(_bind_k1, mk(Mode.FAST))
        assert e.reason == "column-element-not-exact" and e.column == "c" and e.parameter == "raw" and "Mode" in str(e), name
    e = refusal(_bind_k2, pd.DataFrame({"c": cat_py([Mode.FAST]), "n": [1]}))
    assert e.reason == "column-element-not-exact" and "Mode" in str(e)
    assert refusal(_bind_k1, pd.Series([Mode.FAST], dtype="category")).reason == "category-under-map"  # table first
    for s in (pd.Series(["fast"]), pd.Series(["fast"], dtype=pd.StringDtype("python")),
              pd.Series(["fast", None], dtype=pd.StringDtype("python"))):
        _bind_k1(s)
    _bind_k2(pd.DataFrame({"c": pd.Series(["fast"], dtype="category"), "n": [1]}))
    for df in (pd.DataFrame({"c": pd.Series([U("fast")], dtype=pd.StringDtype("python")), "n": [1]}),
               pd.DataFrame({"c": pd.Series([U("fast")], dtype=pd.StringDtype("python")), "t": pd.Series(["y"], dtype=pd.StringDtype("python"))}),
               *([pd.DataFrame({"c": [U("fast")], "t": ["y"]})] if DEFAULT_PY else []),
               pd.DataFrame({"c": cat_py([U("fast")]), "n": [1]})):
        assert df.apply(lambda r: r["c"].upper(), axis=1).iloc[0] == "X"  # the oracle sees U (silent-value arm)
        e = refusal(_bind_k2, df)
        assert e.reason == "column-element-not-exact" and e.column == "c" and "U" in str(e)


def test_xu5_1_spy_called_once_per_column_with_a_list(monkeypatch):
    calls = []
    real = RT._non_exact
    monkeypatch.setattr(RT, "_non_exact", lambda t, v: calls.append((t, type(v), len(v))) or real(t, v))
    _bind_k1(pd.Series(["a", "b", None], dtype=pd.StringDtype("python")))
    _bind_k2(pd.DataFrame({"c": cat_py(["a", "b", "a"]), "n": [1, 2, 3]}))
    assert calls == [("list[str]", list, 2), ("list[str]", list, 2)], calls


def test_xu5_1_mutants():
    from contextlib import contextmanager

    def check():
        test_xu5_1_unit_legs()

    @contextmanager
    def column_subclass_unchecked():
        with pytest.MonkeyPatch.context() as m:
            m.setattr(A, "scan_column", lambda *a, **k: None)
            yield

    @contextmanager
    def isinstance_scan():
        with pytest.MonkeyPatch.context() as m:
            m.setattr(RT, "_non_exact", lambda t, v: not all(isinstance(x, RT.EXACT_ELEM[t]) for x in v))
            yield

    @contextmanager
    def scan_includes_missing():
        with pytest.MonkeyPatch.context() as m:
            m.setattr(A, "stored_objects", lambda s: list(s.cat.categories) if str(s.dtype) == "category"
                      else s.to_numpy(dtype=object).tolist())
            yield

    @contextmanager
    def copied_predicate():
        with pytest.MonkeyPatch.context() as m:
            m.setattr(RT, "_non_exact", lambda t, v: (_ for _ in ()).throw(AssertionError("spy: 0 calls expected")))
            m.setattr(A, "scan_column", _local_copy_scan)
            yield

    @contextmanager
    def storage_predicate_narrowed():
        orig = A.holds_python_objects
        with pytest.MonkeyPatch.context() as m:
            m.setattr(A, "holds_python_objects", lambda s: False if str(s.dtype) == "category" else orig(s))
            yield

    assert_red(check, column_subclass_unchecked, isinstance_scan, scan_includes_missing, storage_predicate_narrowed)
    # (d) copied-predicate: a local copy gives the same verdicts, so only the spy catches it
    calls = []
    real = RT._non_exact
    with pytest.MonkeyPatch.context() as m:
        m.setattr(RT, "_non_exact", lambda t, v: calls.append(t) or real(t, v))
        m.setattr(A, "scan_column", _local_copy_scan)
        with pytest.raises(D.WasmEngineRefusal):
            _bind_k1(pd.Series([Mode.FAST], dtype=pd.StringDtype("python")))
    assert calls == [], "the spy must count 0 calls under copied-predicate (RED for the spy test)"


def _local_copy_scan(s, column, parameter=None, elem="list[str]"):
    objs = A.stored_objects(s)
    if any(type(o) is not str for o in objs):
        raise A.refuse("local copy", reason="column-element-not-exact", column=column, parameter=parameter)


def test_xu5_1_e_absent_key_unscanned_and_mark_before_scan():
    """(e) the scan is storage-triggered: an absent key, an empty (version-mismatch) table or a planted
    `marked` cell never skips it. The mutant is r12's rule (scan iff field_report says `scan`)."""
    t = json.loads(EVIDENCE_TABLE.read_text(encoding="utf-8"))
    deleted = {"cells": {k: v for k, v in t["cells"].items() if k != f"{A.FRAME_APPLY}|string|string/python|none"},
               "meta": t["meta"]}
    marked = json.loads(json.dumps(t))
    marked["cells"][f"{A.SERIES_MAP}|-|str/python|none"]["verdict"] = "marked"
    df = pd.DataFrame({"c": pd.Series([U("fast")], dtype=pd.StringDtype("python")), "t": pd.Series(["y"], dtype=pd.StringDtype("python"))})
    k1 = pd.Series([Mode.FAST], dtype=pd.StringDtype("python", na_value=float("nan")))  # key `str/python`

    def check_for(table):
        def check():
            assert refusal(_bind_k2, df).reason == "column-element-not-exact"
            assert refusal(_bind_k1, k1).reason == "column-element-not-exact"
        return check

    from contextlib import contextmanager

    for table in (deleted, {"cells": {}, "meta": {}}, marked):
        @contextmanager
        def r12_rule(table=table):
            orig = A.scan_column

            def scan_iff_verdict(s, column, parameter=None, elem="list[str]"):
                C = "string" if column == "c" and parameter is None else "-"
                entry = A.FRAME_APPLY if parameter is None else A.SERIES_MAP
                if A.field_report(entry, C, A.column_key(s), bool(s.isna().any()), table).verdict == "scan":
                    orig(s, column, parameter, elem)
            with pytest.MonkeyPatch.context() as m:
                m.setattr(A, "scan_column", scan_iff_verdict)
                yield
        assert_red(check_for(table), r12_rule)


# -------------------------------------------------------------------------- V-XU5-2 unit leg
def test_xu5_2_field_report_unit_leg():
    t = json.loads(EVIDENCE_TABLE.read_text(encoding="utf-8"))

    def check():
        for C, key, np_t in (("int64", "int64", "numpy.int64"), ("Int64", "Int64", "numpy.int64"),
                             ("float64", "float64", "numpy.float64"), ("Float64", "Float64", "numpy.float64")):
            r = A.field_report(A.FRAME_APPLY, C, key, False, t)
            assert r.report and np_t in r.note, (C, r)
        assert A.field_report(A.FRAME_APPLY, "object", "int64", False, t).verdict == "exact"
        assert A.field_report(A.FRAME_APPLY, "string", "string/python", False, t).verdict == "scan"
        assert A.field_report("polars.map_elements", "-", "Int64", False, t).report  # absent: marked by default
        assert refusal(_bind_k2, pd.DataFrame({"s": pd.Series([Mode.FAST], dtype=pd.StringDtype("python")),
                                               "t": pd.Series(["y"], dtype=pd.StringDtype("python"))}), "s").column == "s"

    from contextlib import contextmanager

    @contextmanager
    def row_numpy_unmarked():
        orig = A.field_report
        with pytest.MonkeyPatch.context() as m:
            m.setattr(A, "field_report", lambda e, C, k, miss, table=None: A.FieldReport("exact", False, "")
                      if k in ("int64", "Int64", "float64", "Float64") else orig(e, C, k, miss, table))
            yield

    @contextmanager
    def row_scan_skipped():
        orig = A.scan_column
        with pytest.MonkeyPatch.context() as m:
            m.setattr(A, "scan_column", lambda s, c, p=None, elem="list[str]": orig(s, c, p, elem) if p else None)
            yield

    assert_red(check, row_numpy_unmarked, row_scan_skipped)


def test_column_key_and_row_dtype_key():
    st_ = "python" if DEFAULT_PY else "pyarrow"
    assert A.column_key(pd.Series(["a"])) == f"str/{st_}"
    assert A.column_key(pd.Series(["a"], dtype="category")) == f"category<str/{st_}>"
    assert A.column_key(pd.Series([1, None], dtype=object)) == "object<int>"
    assert A.row_dtype_key(pd.DataFrame({"a": ["x"], "b": ["y"]}).iloc[0].dtype) == f"str/{st_}"
    assert A.holds_python_objects(pd.Series(["a"])) is DEFAULT_PY and not A.holds_python_objects(pd.Series([1]))
    assert A.holds_python_objects(pd.Series(["a"], dtype="category")) is DEFAULT_PY
    assert not A.holds_python_objects(pd.Series([1], dtype="category"))


def test_table_absent_reports_every_field(tmp_path, monkeypatch):
    """R-A2-5c, unconditional (fable review SF6): the ABSENT case is set up explicitly (TABLE_PATH
    pointed at a file that does not exist), never inferred from whether plan 0.4 has landed the table.
    Paired positive control: a present, current-minor table with an `exact` cell for the same key does
    NOT report it, so a `field_report` that always reports goes RED here; a table generated on another
    pandas minor gives no cells again."""
    key = f"{A.SERIES_MAP}|-|int64|none"
    monkeypatch.setattr(A, "TABLE_PATH", tmp_path / "absent" / "lane_exactness.json")
    assert not A.TABLE_PATH.exists()
    assert A.load_table() == {"cells": {}, "meta": {}}
    r = A.field_report(A.SERIES_MAP, "-", "int64", False)  # the default path -> the absent table
    assert (r.verdict, r.report) == ("absent", True)
    for entry, row_c, k in ((A.FRAME_APPLY, "object", "int64"), (A.POLARS_ELEMENTS, "-", "str/python")):
        assert A.field_report(entry, row_c, k, False).report

    present = tmp_path / "lane_exactness.json"
    present.write_text(json.dumps({"meta": {"pandas": pd.__version__}, "cells": {key: {"verdict": "exact"}}}),
                       encoding="utf-8")
    monkeypatch.setattr(A, "TABLE_PATH", present)
    assert A.field_report(A.SERIES_MAP, "-", "int64", False) == A.FieldReport("exact", False, "")
    present.write_text(json.dumps({"meta": {"pandas": "9.99.0"}, "cells": {key: {"verdict": "exact"}}}),
                       encoding="utf-8")
    assert A.field_report(A.SERIES_MAP, "-", "int64", False).verdict == "absent"


def test_lane_table_is_package_data():
    """SF6: an installed wheel carries `pythscribe/data/lane_exactness.json` once plan 0.4 generates it."""
    import tomllib

    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]
    assert "pythscribe.data" in cfg["packages"]
    assert A.TABLE_PATH.name in cfg["package-data"]["pythscribe.data"]
    assert A.TABLE_PATH.parent == ROOT / "pythscribe" / "data"


# --------------------------------------------------------------------------- V-XU5-3 probes
def test_xu5_3_engine_probes():
    # spine M3: the engine has landed (structurally AND functionally), and the invariant every M3/M4 end-to-end
    # test also asserts holds: `_engine_probe() => _engine_present()`
    assert _engine_present() is True and _engine_probe() is True
    assert (not _engine_probe()) or _engine_present()
    assert A._column_mark_probe() is False  # fails closed until the call boundary (plan 2.7) and table (0.4) land


@pytest.mark.xfail(strict=True, reason="spine M3 shipped the engine BEFORE plan 2.7 (the ONE call boundary `_admit` / "
                   "`_admission_verdict`) and the generated lane table (0.4): the full-Unicode consumer's gate conjunct "
                   "is RED by design until they land (plans/PLAN_spine_M3.md D-M3-2); this flips to a pass then")
def test_xu5_3_gate_conjunct_with_the_engine_present():
    assert (not _engine_present()) or (_engine_probe() and A._column_mark_probe())


def test_xu5_3_engine_probe_false_leg(monkeypatch):
    """`_engine_present` fails CLOSED: an exception reads True, so the conjunct demands the working
    probes (engine-probe-false / present-probe-raises)."""
    import importlib.util

    monkeypatch.setattr(importlib.util, "find_spec", lambda *_: (_ for _ in ()).throw(RuntimeError("boom")))
    assert _engine_present() is True
    assert not ((not _engine_present()) or (_engine_probe() and A._column_mark_probe()))


# ---------------------------------------------------------------------------------- V-XU2-5
def test_xu2_5_every_refusal_carries_its_reason():
    def check():
        e = refusal(R.read_column, pd.Series([{"a": 1}], dtype=object), "o", entry=A.SERIES_MAP)
        assert e.reason in D.REFUSAL_REASON_NAMES and e.column == "o" and e.evidence["reason"] == e.reason
        e = refusal(R.read_column, pd.Series([Mode.FAST], dtype=object), "o", entry=A.SERIES_MAP)
        assert e.reason == "column-element-not-exact"  # the 2.2.3-default object column: the same id as 3.0's
        ov = D._refusal(D.WasmOutputOverflow, "row 5", reason="output-int64-overflow", row=5, index_label="c7")
        assert isinstance(ov, OverflowError) and ov.reason == "output-int64-overflow" and ov.row == 5

    from contextlib import contextmanager

    @contextmanager
    def reason_dropped():
        orig = D._refusal

        def dropped(*a, **k):
            exc = orig(*a, **k)
            del exc.reason
            return exc
        with pytest.MonkeyPatch.context() as m:
            m.setattr(D, "_refusal", dropped)
            m.setattr(A, "_refusal", dropped)
            yield

    assert_red(check, reason_dropped)
    with pytest.raises(ValueError):
        D._refusal(D.WasmEngineRefusal, "x", reason="a-free-text-reason")


def test_xu2_5_host_reasons_are_named_not_numbered():
    """Spine gap 1, user decision 2026-10-08 ("Name is the code"): a host refusal is identified by its
    stable NAME from the ONE closed set `REFUSAL_REASON_NAMES`; `reason_id` exists only for a reason
    that crosses the WASM wire (`$pyrefuse`, the `runtime.status.REFUSAL_REASONS` mirror of abi.rs).
    Controls: `open-set` (the factory accepts a name outside the closed set) and `invented-id` (the
    factory numbers a host-only reason) each go RED."""
    from pythscribe.runtime.status import REFUSAL_REASONS

    wire = {name: rid for rid, name in REFUSAL_REASONS.items()}

    def check():
        for name in sorted(D.REFUSAL_REASON_NAMES):
            e = D._refusal(D.WasmEngineRefusal, "x", reason=name)
            assert e.reason == name and e.evidence["reason"] == name
            assert e.reason_id == wire.get(name), (name, e.reason_id)  # None for every host-only name
            assert e.evidence["reason_id"] == e.reason_id
        with pytest.raises(ValueError, match="unregistered refusal reason"):
            D._refusal(D.WasmEngineRefusal, "x", reason="not-in-the-closed-set")

    class _Open(frozenset):
        def __contains__(self, item):
            return True

    @contextmanager
    def open_set():
        with pytest.MonkeyPatch.context() as m:
            m.setattr(D, "REFUSAL_REASON_NAMES", _Open(D.REFUSAL_REASON_NAMES))
            yield

    @contextmanager
    def invented_id():
        names = sorted(D.REFUSAL_REASON_NAMES)
        with pytest.MonkeyPatch.context() as m:
            m.setattr(D, "_reason_id", lambda reason: 1000 + names.index(reason) if reason in names else None)
            yield

    assert_red(check, open_set, invented_id)


def test_xu2_5_counters():
    D.reset_refusal_counts()
    refusal(R.read_column, pd.Series([1, 1.5], dtype=object), "o", entry=A.SERIES_MAP)
    udf = {}
    D._refusal(D.WasmEngineRefusal, "x", reason="object-mixed", counters=(udf,))
    assert D.refusal_counts() == {"object-mixed": 2} and udf == {"object-mixed": 1}


DIRECT = ("WasmEngineRefusal", "WasmOutputOverflow", "SemanticsRefusal")


def direct_raises(tree: ast.AST) -> list[int]:
    """Lines constructing a refusal class directly outside the ONE factory `_refusal`."""
    bad = []

    class V(ast.NodeVisitor):
        stack: list = []

        def visit_FunctionDef(self, n):
            self.stack.append(n.name)
            self.generic_visit(n)
            self.stack.pop()

        def visit_Call(self, n):
            f = n.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
            if name in DIRECT and "_refusal" not in self.stack:
                bad.append(n.lineno)
            self.generic_visit(n)

    V().visit(tree)
    return bad


def test_xu2_5_direct_raise_lint():
    offenders = {p.relative_to(ROOT).as_posix(): direct_raises(ast.parse(p.read_text(encoding="utf-8")))
                 for p in (ROOT / "pythscribe").rglob("*.py")}
    assert {k: v for k, v in offenders.items() if v} == {}
    assert direct_raises(ast.parse('def f():\n    raise WasmEngineRefusal("x")\n')) == [2]  # the planted control
