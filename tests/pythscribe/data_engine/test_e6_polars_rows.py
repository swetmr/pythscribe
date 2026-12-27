"""the polars ROW kernel entry (`pl.struct(cols).map_batches(wasm(f))`, `wasm(f)(struct_series)`).

The generated sweep (`_gen_polars_rows.py`) judges every cell against the plain call (polars' own
`map_elements(f)`, one dict per row): an admitted shape must compile (crossings > 0) and equal it exactly; every
other shape must refuse under `fallback="raise"` and equal it under the default fallback. Each paired control below
plants one fault (`PYTHSCRIBE_TEST_FAULT`, or a compiler mutant) and must turn generated cells RED.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("polars")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _gen_polars_rows as G  # noqa: E402
from m3_common import engine_env, compiler_fault  # noqa: E402,F401


@pytest.fixture
def sweep_env(engine_env, monkeypatch, tmp_path, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_ENGINE_CHUNK_ROWS", str(G.CHUNK))
    monkeypatch.setenv("POLARS_ROWS_KERNEL_DIR", str(tmp_path))
    G._MODS.clear()
    yield
    G._MODS.clear()


def _run(cells) -> dict:
    recs = [G.run_cell(c) for c in cells]
    bad = [r for r in recs if r["verdict"] in ("DIFFERENT", "OVER")
           or (r["expect"] == "compiled" and r["verdict"] != "EQUAL")
           or (r["expect"] == "refused" and r["verdict"] != "REFUSED")
           or (r["expect"] == "loud" and r["verdict"] != "LOUD")]  # ("any": EQUAL / REFUSED / LOUD, never DIFFERENT)
    return {"recs": recs, "bad": bad}


def _cells(prefixes: tuple) -> list:
    return [c for c in G.cells(full=True) if c.cid.startswith(prefixes)]


def test_polars_rows_quick_sweep_equals_the_plain_call(sweep_env):
    out = _run(G.cells(full=False))
    assert not out["bad"], [(r["cid"], r["verdict"], r.get("reason")) for r in out["bad"]][:20]
    verdicts = {r["verdict"] for r in out["recs"]}
    assert {"EQUAL", "REFUSED", "LOUD"} <= verdicts


def test_polars_rows_exit_probes(sweep_env, import_source):
    """`rs.polars_struct_row` and the engine comparison's `shipping` / `loan_offer` polars arms, compiled."""
    import polars as pl

    from pythscribe import wasm

    m = import_source(
        "def k(row) -> float:\n    return row['A'] + row['B']\n\n\n"
        "def shipping(row) -> float:\n    w = row['weight']\n    d = row['distance']\n    if w <= 1.0:\n"
        "        base = 5.0\n    elif w <= 10.0:\n        base = 5.0 + 0.8 * (w - 1.0)\n    else:\n"
        "        base = 12.2 + 0.5 * (w - 10.0)\n    if d > 1000.0:\n        base = base * 1.5\n    return base\n")
    df = pl.DataFrame({"A": [1.0, -0.0, float("nan"), 1e300], "B": [2.0, -0.0, 1.0, 1e300]})
    u = wasm(m.k, fallback="raise")
    got = df.select(pl.struct("A", "B").map_batches(u, return_dtype=pl.Float64)).to_series()
    want = df.select(pl.struct("A", "B").map_elements(m.k, return_dtype=pl.Float64)).to_series()
    assert G._bits_list(got) == G._bits_list(want) and got.dtype == want.dtype and u.batch_crossings > 0
    df = pl.DataFrame({"weight": [0.5, 1.0, 5.0, 10.0, 20.0, -0.0], "distance": [10.0, 2000.0, 1000.0, 5.0, 3e3, 1.0]})
    u = wasm(m.shipping, fallback="raise")
    got = df.select(pl.struct("weight", "distance").map_batches(u, return_dtype=pl.Float64)).to_series()
    want = df.select(pl.struct("weight", "distance").map_elements(m.shipping, return_dtype=pl.Float64)).to_series()
    assert G._bits_list(got) == G._bits_list(want) and u.batch_crossings > 0


# ------------------------------------------------------------------------------- paired controls
CONTROLS = [
    # (fault, the cells it must turn RED)
    ("polars_rows_closed", ("ret/Float64/none/5/select", "pair/mix/Int8/String/none", "five/none/select")),
    ("polars_rows_attr_admitted", ("refuse/attr",)),
    ("polars_rows_outer_null_ignored", ("refuse/outer_null",)),
    # the result dtype is the plain call's (round 2): the oracle given the annotation's dtype; an all-null compiled
    # result typed by its lane; a None the function produced under a non-optional annotation raised loudly
    ("polars_rows_dtype_annotated", ("dtype/Float64/int/none-high/direct", "dtype/Int64/float/none-high/direct")),
    ("polars_rows_result_lane_typed", ("dtype/Float64/float | None/none-low/direct",
                                       "dtype/Int64/int | None/all-high/direct")),
    ("polars_rows_produced_none_raises", ("dtype/Float64/float/none-mixed/direct",)),
    # a NUL schema name reaches polars' export (the child process aborts: an isolated cell turns DIFFERENT)
    ("polars_export_names_unchecked", ("names/unread/nul", "names/k1_series/nul")),
    # the K1 str reader's derived Series exported under the user's name (a NUL name aborts the child: DIFFERENT)
    ("polars_internal_export_named", ("deploy/k1_str_name/nul",)),
    ("polars_rows_subclass_export", ("subclass/Float64", "subclass/String", "deploy/k1_subclass/lying/Float64")),
    ("polars_rows_uint64_unchecked", ("uint64_big",)),
    # round 3: a child the plain call cannot convert admitted because the kernel does not read it (M4), each arm
    # the compiled result as polars' own object (`self._from_pyseries`: a subclass receiver keeps its class)
    ("polars_result_class_dropped", ("subclass/Float64", "deploy/k1_subclass/plain/Float64")),
    ("polars_row_values_unchecked", ("materialise/unread/str/bad1/direct", "deploy/invalid_utf8/unread")),
    ("polars_row_values_utf8_unchecked", ("materialise/unread/str/list_bad/direct",
                                          "materialise/unread/str/categorical_bad/direct")),
    # polars' own conversion decides every other child
    ("polars_row_values_convert_skipped", ("materialise/unread/date/hi+1/direct",
                                           "materialise/unread/duration/ms/max/direct",
                                           "inventory/unread/present/Datetime/us/America/New_York/max/direct")),
    ("polars_row_values_first_value_only", ("materialise/unread/date/hi+1/direct",
                                            "inventory/unread/present/Date/past/direct")),
    ("polars_row_values_not_run", ("materialise/unread/date/hi+1/direct", "materialise/unread/str/bad1/direct")),
    # the ONE traversal of the dtype tree. A walk of only three named container classes lets a
    # name inside a `Map` reach polars' export (the child process aborts: DIFFERENT); a routed child admitted; the
    # field bound dropped
    ("polars_tree_listed_containers", ("tree/unread/map_value/nul", "tree/unread/map_key/nul",
                                       "tree/k1/list.map_value/nul")),
    ("polars_row_values_route_admitted", ("route/unbounded/list_date/unread", "route/unbounded/categorical/unread")),
    ("polars_row_convert_unbounded", ("route/wide/5/unread",)),
]
_NEEDS_MAP = ("polars_tree_listed_containers",)


def _logical_export_fails() -> bool:
    """Does the installed polars fail to export a struct holding a logical (`Date`) child (polars 1.x, 7.6)? Then
    that struct is refused at its export whatever the value check says, and the temporal arms are not observable."""
    import polars as pl

    from pythscribe.data import _cdata
    from pythscribe.data import _pandas_reader as R

    s = pl.DataFrame({"x": [1.0], "d": pl.Series([0], dtype=pl.Int32).cast(pl.Date)}).select(pl.struct("x", "d"))
    try:
        R.read_polars_struct(s.to_series(), ["x"])
    except _cdata.ArrowImportError:
        return True
    return False


_TEMPORAL_ARMS = ("polars_row_values_convert_skipped", "polars_row_values_first_value_only",
                  "polars_row_convert_unbounded")


@pytest.mark.parametrize("fault,prefixes", CONTROLS, ids=[c[0] for c in CONTROLS])
def test_polars_rows_control_is_red(sweep_env, monkeypatch, fault, prefixes):
    if fault in _TEMPORAL_ARMS and _logical_export_fails():
        pytest.skip("the installed polars cannot export a struct with a logical child: that refusal comes first")
    if fault in _NEEDS_MAP and not hasattr(__import__("polars"), "Map"):
        pytest.skip("the installed polars has no container beyond List / Array / Struct")
    cells = _cells(prefixes)
    assert len(cells) >= len(prefixes)
    assert not _run(cells)["bad"]  # green without the fault
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    G._MODS.clear()
    bad = _run(cells)["bad"]
    assert bad, f"{fault}: no cell turned RED"


def test_polars_rows_compiler_control_attr_unreported_is_red(sweep_env, compiler_fault):
    cells = _cells(("refuse/attr",))
    compiler_fault("engine_project_attr_unreported")
    G._MODS.clear()
    assert _run(cells)["bad"]


# ------------------------------------------------------------------- the struct reader (`_cdata.read_struct`)
def _struct_reader_cases():
    """(id, producer, keys, the expected per-key python values) -- generated over child types x offsets (a sliced
    pyarrow StructArray exports a NON-zero parent offset; polars always folds the slice into the children) x child
    nulls x one or several chunks."""
    import pyarrow as pa

    kids = {"i8": (pa.int8(), [1, None, -128, 127, 0, 5]), "u64": (pa.uint64(), [0, 2**63 - 1, None, 7, 1, 2]),
            "f32": (pa.float32(), [1.5, None, -0.0, float("inf"), 3.0, 0.25]),
            "f64": (pa.float64(), [float("nan"), -0.0, None, 1e300, 5e-324, 2.0]),
            "b": (pa.bool_(), [True, None, False, True, True, False]),
            "s": (pa.string(), ["", None, "\U0001F642", "a\x00b", "é", "xyz"]),
            "c d": (pa.large_string(), ["q", "r", None, "", "t", "u"])}
    full = pa.StructArray.from_arrays([pa.array(v, type=t) for t, v in kids.values()], names=list(kids))
    out = []
    for off, n in ((0, 6), (1, 4), (2, 3), (5, 1), (6, 0)):
        arr = full.slice(off, n)
        want = {k: v[off:off + n] for k, (t, v) in kids.items()}
        out.append((f"slice{off}/{n}", arr, list(kids), want))
        out.append((f"chunked{off}/{n}", pa.chunked_array([arr, full.slice(1, 2)]), list(kids),
                    {k: v[off:off + n] + v[1:3] for k, (t, v) in kids.items()}))
    return out


def _py(col):
    from pythscribe.data.engine import row_value

    return [row_value(col, i) for i in range(col.length)]


def _same(a, b):
    import struct

    def key(v):
        return ("f", struct.pack("<d", v)) if type(v) is float else (type(v).__name__, v)

    return [key(v) for v in a] == [key(v) for v in b]


@pytest.mark.parametrize("case", _struct_reader_cases(), ids=lambda c: c[0])
def test_struct_reader_reads_each_child_over_the_parent_rows(case):
    from pythscribe.data import _cdata

    cid, arr, keys, want = case
    chunks, outer = _cdata.read_struct(arr, keys)
    assert sum(outer) == 0
    for i, k in enumerate(keys):
        got = [v for ch in chunks for v in _py(ch[i])]
        exp = [float(__import__("numpy").float32(v)) if k == "f32" and v is not None else v for v in want[k]]
        assert _same(got, exp), (cid, k, got, exp)


def test_struct_reader_control_parent_offset_dropped_is_red(monkeypatch):
    from pythscribe.data import _cdata

    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "struct_child_offset_dropped")
    red = 0
    for cid, arr, keys, want in _struct_reader_cases():
        chunks, _ = _cdata.read_struct(arr, keys)
        got = [v for ch in chunks for v in _py(ch[keys.index("i8")])]
        red += not _same(got, want["i8"])
    assert red > 0


def test_struct_reader_schema_answers():
    """Not a struct, an absent field, a duplicate field (pyarrow can export one; polars cannot build it), an
    unread child type, an outer null: each answered before any value is read."""
    import pyarrow as pa

    from pythscribe.data import _cdata

    dup = pa.StructArray.from_arrays([pa.array([1.0]), pa.array([2.0])], names=["a", "a"])
    nested = pa.StructArray.from_arrays([pa.array([{"z": 1}])], names=["a"])
    lst = pa.StructArray.from_arrays([pa.array([[1]])], names=["a"])
    for obj, keys, kind in ((pa.array([1.0]), ["a"], "not-struct"), (dup, ["b"], "absent"), (dup, ["a"], "duplicate"),
                            (nested, ["a"], "unsupported"), (lst, ["a"], "unsupported")):
        with pytest.raises(_cdata.StructShape) as ei:
            _cdata.read_struct(obj, keys)
        assert ei.value.kind == kind
    masked = pa.StructArray.from_arrays([pa.array([1.0, 2.0, 3.0])], names=["a"],
                                        mask=pa.array([False, True, False]))
    chunks, outer = _cdata.read_struct(masked, ["a"])
    assert outer == [1]
    assert _cdata.read_struct(dup, [])[0] == [[]]  # (no field read: nothing read, the schema still checked)


def test_uint64_bound_reads_only_present_values():
    """`_uint64_past_int64`: a value from 2**63 up in a PRESENT slot is past int64; a null slot's stored bytes are
    never read as a value (polars zeroes them; another producer may not)."""
    import struct as st

    from pythscribe.data import engine as E
    from pythscribe.data import layout as L
    from pythscribe.data._normalize import NormalizedColumn, pack_bits

    def col(vals, valid):
        data = b"".join(st.pack("<Q", v) for v in vals)
        validity = None if all(valid) else pack_bits(valid)
        return NormalizedColumn("a", L.UINT64, L.AS_NONE, len(vals), valid.count(False), data, validity)

    assert E._uint64_past_int64(col([1, 2**63], [True, True]))
    assert not E._uint64_past_int64(col([1, 2**63 - 1], [True, True]))
    assert not E._uint64_past_int64(col([1, 2**64 - 1], [True, False]))
    assert E._uint64_past_int64(col([2**64 - 1, 0], [True, False]))


# ------------------------------------------------- round 2: what other legs show, pinned on this one by simulation
def test_polars_export_names_walks_every_schema_name():
    """`polars_export_names` refuses a NUL in the Series name and in every field name, at any depth and through
    `List` / `Array`, and admits every other name (empty, 10 000 characters, non-BMP). (Every container of the
    installed polars, at every nesting: `test_dtype_tree_*` below and the generated `tree/` cells.)"""
    import polars as pl

    from pythscribe.data import _pandas_reader as R

    def series(nm: str, where: str):
        if where == "series":
            return pl.Series(nm, [1.0])
        if where == "field":
            return pl.Series("s", [{"x": 1.0, nm: 1}])
        if where == "nested":
            return pl.Series("s", [{"x": 1.0, "n": {nm: 1}}])
        if where == "list":
            return pl.Series("s", [{"x": 1.0, "l": [{nm: 1}]}])
        return pl.Series("s", [{"x": 1.0, "a": [{nm: 1}, {nm: 2}]}], dtype=pl.Struct(
            {"x": pl.Float64, "a": pl.Array(pl.Struct({nm: pl.Int64}), 2)}))

    for where in ("series", "field", "nested", "list", "array"):
        for nm in ("a\x00b", "\x00", "ab\x00"):
            with pytest.raises(R.UnrepresentableName):
                R.polars_export_names(series(nm, where))
        for nm in ("", "n" * 10000, "\U0001F642", "a b", "é"):
            R.polars_export_names(series(nm, where))


@pytest.mark.parametrize("fault", [None, "polars_rows_export_error_raised"])
def test_polars_rows_export_failure_is_the_struct_refusal(sweep_env, import_source, monkeypatch, fault):
    """polars 1.20 cannot export a struct with a logical child (its stream fails, `ArrowImportError`): simulated
    here by the reader failing the same way. The row entry refuses (`binding-not-modelled`) and by default returns
    the plain call; the control (`polars_rows_export_error_raised`) raises the export error instead (RED)."""
    import polars as pl

    from pythscribe import wasm
    from pythscribe.data import _cdata

    def failing(*a, **k):
        raise _cdata.ArrowImportError("get_next failed (2001): simulated producer failure")

    monkeypatch.setattr(_cdata, "read_struct", failing)
    if fault:
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    m = import_source("def k(row) -> float:\n    return row['x'] * 2.0\n", "e6xfail")
    df = pl.DataFrame({"x": [1.5, 2.0, -0.0]})
    want = df.select(pl.struct("x").map_batches(lambda s: pl.Series.map_elements(s, m.k))).to_series()
    s = df.select(pl.struct("x")).to_series()
    if fault is None:
        with pytest.raises(Exception) as ei:
            wasm(m.k, fallback="raise")(s)
        assert getattr(ei.value, "reason", None) == "binding-not-modelled"
        got = wasm(m.k)(s)
        assert G._bits_list(got) == G._bits_list(want) and got.dtype == want.dtype
    else:
        with pytest.raises(_cdata.ArrowImportError):
            wasm(m.k)(s)


@pytest.mark.parametrize("fault", [None, "symtable_annotation_required"])
def test_binding_proof_inventory_without_annotation_blocks(monkeypatch, fault):
    """CPython 3.10 / 3.11 have no annotation block type in `_symtable` (`TYPE_ANNOTATION`, 3.12+): the compile unit's
    global-read scan (the helper discovery; the binding inventory itself is the compiler's) must not read it there (it
    raised AttributeError on every engine entry). Simulated by removing the constant; the control
    (`symtable_annotation_required`) reads it unconditionally (RED)."""
    import _symtable

    from pythscribe.data import engine as E

    src = "def k(row) -> float:\n    return abs(row['x']) + len('a')\n"
    want = E._source_globals(src)
    assert want == ["abs", "len"]
    monkeypatch.delattr(_symtable, "TYPE_ANNOTATION", raising=False)
    if fault:
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
        with pytest.raises(AttributeError):
            E._source_globals(src)
    else:
        assert E._source_globals(src) == want


def _annotation_only_names(src: str) -> set:
    """The names a kernel's source reads ONLY inside annotations (CPython never evaluates them when the function
    runs, `Python/symtable.c` annotation blocks; before 3.12 they are evaluated where the `def` runs)."""
    import ast

    tree = ast.parse(src)
    ann, other = set(), set()
    for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        anns = [a.annotation for a in fn.args.args + fn.args.kwonlyargs if a.annotation is not None]
        anns += [fn.returns] if fn.returns is not None else []
        for a in anns:
            ann |= {n.id for n in ast.walk(a) if isinstance(n, ast.Name)}
        for st in fn.body:
            other |= {n.id for n in ast.walk(st) if isinstance(n, ast.Name)}
    return ann - other


def test_binding_proof_inventory_over_the_generated_kernels(monkeypatch):
    """Over EVERY kernel source the polars-row generator produces: the compile unit's global-read scan (the helper
    discovery) is the same with and without `_symtable.TYPE_ANNOTATION` (CPython 3.10 / 3.11 have no annotation
    blocks), and never holds a name the kernel reads only in an annotation."""
    import _symtable

    from pythscribe.data import engine as E

    srcs = sorted({c.kernel.src for c in G.cells(full=True)})
    assert len(srcs) > 50
    want = {s: E._source_globals(s) for s in srcs}
    for s in srcs:
        assert not (set(want[s]) & _annotation_only_names(s)), s
    if hasattr(_symtable, "TYPE_ANNOTATION"):
        monkeypatch.delattr(_symtable, "TYPE_ANNOTATION")
        for s in srcs:
            assert E._source_globals(s) == want[s], s


@pytest.mark.parametrize("fault", [None, "polars_probe_warnings_leak"])
def test_polars_rows_internal_probes_do_not_warn(sweep_env, import_source, monkeypatch, fault):
    """polars 1.x warns `MapWithoutReturnDtypeWarning` on every `map_elements` without `return_dtype` (simulated
    here on any polars): the row entry's INTERNAL probes (the all-null dtype probe, the one-row provenance run) must
    not show it, nor fail under an "error" filter for it; the compiled all-null result is still the plain call's.
    The control (`polars_probe_warnings_leak`) lets the probes warn (RED: the compiled call raises the warning)."""
    import warnings

    import polars as pl

    from pythscribe import wasm

    real = pl.Series.map_elements
    cat = pl.exceptions.MapWithoutReturnDtypeWarning

    def warning_map_elements(self, function, return_dtype=None, *, skip_nulls=True):
        if return_dtype is None:
            warnings.warn("simulated polars 1.x advice", cat, stacklevel=2)
        return real(self, function, return_dtype=return_dtype, skip_nulls=skip_nulls)

    if fault:
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    m = import_source("def k(row) -> float | None:\n    if row['x'] > 100.0:\n        return row['x']\n    return None\n",
                      "e6quiet")
    s = pl.DataFrame({"x": [1.5, 2.0, -0.0]}).select(pl.struct("x")).to_series()
    want = real(s, m.k)  # the plain call (all None: polars' own dtype)
    u = wasm(m.k, fallback="raise")
    monkeypatch.setattr(pl.Series, "map_elements", warning_map_elements)
    with warnings.catch_warnings():
        warnings.simplefilter("error", cat)
        if fault:
            with pytest.raises(cat):
                u(s)
            return
        got = u(s)
    assert u.batch_crossings > 0 and got.dtype == want.dtype and got.to_list() == want.to_list()


def test_polars_rows_unread_unconvertible_child_is_the_plain_calls_exception(sweep_env):
    """Review r2 witness 1: an UNREAD `String` child holding invalid UTF-8 beside `x`; the plain call panics building
    the row dict, so the row entry refuses (strict) and the default computes the plain call (polars' own panic)."""
    recs = [G.run_cell(c) for c in G.cells(full=False) if c.cid == "deploy/invalid_utf8/unread"]
    r = recs[0]
    assert r["plain"]["raised"] == "PanicException" and r["verdict"] == "REFUSED", r
    assert r["reason"] == "binding-not-modelled" and r["default"]["raised"] == "PanicException"


def _child_cases():
    """Every materialise encoding, and every inventory encoding (each dtype class of the installed polars, nested
    every way), with whether the plain call converts it."""
    import polars as pl

    enc = [(key, build) for key, build, _r in G.materialise_encodings()]
    enc += [(f"inventory/{key}", (lambda b=build, h=how: G._nest(b(), h)))
            for key, build, how in G.inventory_encodings() if build is not None]
    return [(key, build, _plain_converts(pl, build)) for key, build in enc]


def _plain_converts(pl, build) -> bool:
    s = pl.DataFrame({"x": [1.0, 2.0, 3.0, 4.0], "y": build()}).select(pl.struct("x", "y")).to_series()
    try:
        pl.Series.map_elements(s, lambda r: 1.0, skip_nulls=True)
    except BaseException:  # noqa: BLE001 -- polars' PanicException derives from BaseException
        return False
    return True


def test_polars_row_values_admits_only_what_the_plain_call_converts():
    """The check over every generated child encoding, against polars' own plain call over the same struct, in this
    interpreter: a child the plain call cannot convert is never admitted, and a child it converts is never refused
    for its VALUES (the check RUNS that conversion), except invalid bytes in a NULL slot of a `String` child (polars
    validates the whole buffer). A child refused by its dtype alone is routed (`test_dtype_tree_kinds_*`)."""
    import polars as pl

    from pythscribe.data import _pandas_reader as R

    over, n = [], 0
    for key, build, ok in _child_cases():
        s = pl.DataFrame({"x": [1.0, 2.0, 3.0, 4.0], "y": build()}).select(pl.struct("x", "y")).to_series()
        n += 1
        try:
            R.polars_row_values(R.polars_row_plan(s))
            admitted = True
        except R.UnconvertibleChild as e:
            admitted = False
            routed = e.routed
        assert ok or not admitted, f"{key}: admitted, but the plain call cannot convert it"
        if ok and not admitted and not routed:
            over.append(key)  # (refused by a VALUE the plain call converts)
    assert n > 300
    assert all(k == "str/bad_null_slot" for k in over), over


def test_polars_row_values_kinds_cover_the_dtype_inventory():
    """Every leaf class of the installed polars' dtype tree has a generator builder or a named reason, and the
    reader decides each built dtype (every nesting) by one of its four kinds."""
    from pythscribe.data import _pandas_reader as R
    import polars as pl

    inv = G.dtype_inventory()
    assert len(inv) >= 25
    missing = [c.__name__ for c in inv if c.__name__ not in G.NOT_A_CHILD and not G.inventory_values(c)]
    assert not missing, missing
    kinds = {}
    for key, build, how in G.inventory_encodings():
        y = G._nest(build(), how)
        tree = R._dtype_tree(pl, "s", pl.Struct({"x": pl.Float64, "y": y.dtype}))
        assert tree.bad_name is None and tree.unvalidated is None, key
        assert [n for n, _d, _k in tree.fields] == ["x", "y"] and tree.fields[0][2] == R._PRIMITIVE
        kinds[key] = tree.fields[1][2]
    assert set(kinds.values()) == {R._PRIMITIVE, R._UTF8, R._CONVERT, R._ROUTE}
    assert kinds["Datetime/us/America/New_York/v/direct"] == R._CONVERT
    assert kinds["Int64/v/list_struct"] == R._PRIMITIVE and kinds["String/v/array"] == R._UTF8
    # a converted leaf is admitted only as a top-level field; a value of unbounded size per row routes
    for key, kind in kinds.items():
        cls, how = key.split("/")[0], key.rsplit("/", 1)[1]
        if cls in ("Date", "Datetime", "Duration", "Time", "Decimal"):
            assert kind == (R._CONVERT if how == "direct" else R._ROUTE), key
        if cls in ("Categorical", "Enum", "Map", "Extension"):
            assert kind == R._ROUTE, key


def _zone_witness(env_absent: bool) -> str:
    """An unread zoned `Datetime` child in a CHILD interpreter, the zone database present or absent (`PYTHONTZPATH` an empty
    directory and `import tzdata` blocked): the plain call and `polars_row_values`, for each time unit."""
    import os
    import subprocess

    code = ("import os, sys\n"
            "if os.environ.get('NO_TZ'): sys.modules['tzdata'] = None\n"
            "import polars as pl\n"
            "from pythscribe.data import _pandas_reader as R\n"
            "for unit in ('ms', 'us', 'ns'):\n"
            "    y = pl.Series([0, 1000], dtype=pl.Int64).cast(pl.Datetime(unit, 'America/New_York'))\n"
            "    for how in ('direct', 'list'):\n"
            "        yy = y if how == 'direct' else pl.DataFrame({'q': y}).select(pl.concat_list('q')).to_series()\n"
            "        s = pl.DataFrame({'x': [1.5, 2.0], 'y': yy}).select(pl.struct('x', 'y')).to_series()\n"
            "        try:\n"
            "            pl.Series.map_elements(s, lambda r: r['x'] * 2.0); plain = 'ok'\n"
            "        except Exception as e:\n"
            "            plain = type(e).__name__\n"
            "        try:\n"
            "            R.polars_row_values(R.polars_row_plan(s)); check = 'admitted'\n"
            "        except R.UnconvertibleChild as e:\n"
            "            check = 'routed' if e.routed else 'refused'\n"
            "        print(unit, how, plain, check)\n")
    env = os.environ.copy()
    if env_absent:
        env.update(NO_TZ="1", PYTHONTZPATH=G._empty_tzpath())
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=300,
                       cwd=str(Path(__file__).resolve().parent))
    assert p.returncode == 0, p.stderr[-2000:]
    return p.stdout


@pytest.mark.parametrize("absent", [False, True], ids=["zone_db_present", "zone_db_absent"])
def test_polars_row_values_zone_conversion_is_the_plain_calls(absent):
    """An unread zoned `Datetime` child is admitted exactly when the plain call converts it,
    in an interpreter with and without a zone database (`ZoneInfoNotFoundError` -> refused)."""
    lines = _zone_witness(absent).split("\n")
    rows = [ln.split() for ln in lines if ln.strip()]
    assert len(rows) == 6
    for unit, how, plain, check in rows:
        if how == "list":  # (a zoned value inside a container is routed by its dtype, whatever the interpreter)
            assert check == "routed", (unit, how, plain, check)
            continue
        assert (plain == "ok") == (check == "admitted"), (unit, how, plain, check)
        if absent and G.zone_db() == "present":  # (the parent resolves the zone: the child's absence is ours)
            assert plain == "ZoneInfoNotFoundError", (unit, how, plain)


def test_polars_rows_str_builder_probe_is_the_installed_polars(sweep_env):
    """The probe answers what the installed polars' plain call does (1.20-1.35 truncate, 1.36+ do not), and a
    truncating polars simulated on a correct one refuses the `str | None` row kernel before any row runs."""
    import polars as pl

    from pythscribe import wasm
    from pythscribe.data import engine as E
    from pythscribe.decorators import WasmEngineRefusal

    outs = iter([None, "a", "b"])
    r = pl.Series([{"p": 0}, {"p": 1}, {"p": 2}]).map_elements(lambda row: next(outs, None), skip_nulls=True)
    assert E._polars_str_result_truncates() is (len(r) != 3)
    fn = G.load_kernel(G.Kernel("sbp", "def sbp(row) -> str | None:\n    return row['y']\n", "str"))
    s = pl.DataFrame({"x": [1.0, 2.0, 3.0], "y": [None, "a", "b"]}).select(pl.struct("x", "y")).to_series()
    saved = list(E._STR_RESULT_TRUNCATES)
    try:
        E._STR_RESULT_TRUNCATES[:] = [True]
        u = wasm(fn, fallback="raise")
        with pytest.raises(WasmEngineRefusal) as ei:
            u(s)
        assert ei.value.reason == "binding-not-modelled" and u.batch_crossings == 0
        E._STR_RESULT_TRUNCATES[:] = [False]
        E._UDFS.pop(fn, None)
        u = wasm(fn, fallback="raise")
        assert u(s).to_list() == [None, "a", "b"] and u.batch_crossings > 0
    finally:
        E._STR_RESULT_TRUNCATES[:] = saved


@pytest.mark.parametrize("fault", [None, "polars_str_result_unprobed"])
def test_polars_rows_str_builder_control_is_red(sweep_env, monkeypatch, fault):
    """Paired control of the probe: on a polars whose builder truncates (1.20-1.35) the `strbuild/` cells turn RED
    when the probe is skipped; on a correct polars the probe and its skip agree (asserted green either way)."""
    cells = _cells(("strbuild/lead1/skip1/direct", "strbuild/raise_after/skip1/direct"))
    if fault:
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    G._MODS.clear()
    bad = _run(cells)["bad"]
    from pythscribe.data import engine as E

    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    truncates = E._polars_str_result_truncates()
    assert bool(bad) is bool(fault and truncates), bad


# ------------------------------------------- the ONE traversal of a polars dtype tree (`_pandas_reader._dtype_tree`)
def _tree_series():
    """(path key, name key, the wrapped name-carrier Series) for every container path of the installed polars."""
    out = []
    for key, wraps in G.tree_paths():
        assert wraps is not None, f"{key}: a container class of the installed polars has no wrapper"
        for nkey, nm in G.NAMES.items():
            c = G._carrier(nm)
            try:
                for w in wraps:
                    c = w(c)
            except BaseException as e:  # noqa: BLE001 -- polars cannot build this nesting (its error or panic)
                if not isinstance(e, Exception) and type(e).__name__ != "PanicException":
                    raise
                continue
            out.append((key, nkey, c))
    return out


def test_dtype_tree_containers_are_derived_from_the_installed_polars():
    """The container classes come from polars' own dtype tree, and each has a wrapper per child position."""
    import polars as pl

    names = G.tree_containers()
    assert {"List", "Array", "Struct"} <= set(names)
    assert ("Map" in names) is hasattr(pl, "Map")
    assert not [n for n in names if n not in G.TREE_WRAP], names


def test_dtype_tree_decides_export_and_admission_in_one_visit(monkeypatch):
    """For every container path x name: the K1 reader's export check and the row entry's plan are the SAME
    traversal's answer (a NUL name anywhere in the tree: `UnrepresentableName` from both, and nothing is exported;
    any other name: neither raises it), and each reader runs the traversal exactly once before its export."""
    import polars as pl

    from pythscribe.data import _pandas_reader as R

    calls = []
    real_tree, real_export = R._dtype_tree, R._PolarsOwnExport.__arrow_c_stream__

    def tree(*a, **k):
        calls.append("tree")
        return real_tree(*a, **k)

    def export(self, requested_schema=None):
        calls.append("export")
        return real_export(self, requested_schema)

    monkeypatch.setattr(R, "_dtype_tree", tree)
    monkeypatch.setattr(R._PolarsOwnExport, "__arrow_c_stream__", export)
    n = 0
    for key, nkey, c in _tree_series():
        n += 1
        nul = "\0" in G.NAMES[nkey]
        s = pl.DataFrame({"x": [1.5, -0.0, 2.0, 4.0], "y": c}).select(pl.struct("x", "y")).to_series()
        for who, call in (("k1", lambda: R.read_polars(c.alias("v"), "v")),
                          ("rows", lambda: R.read_polars_struct(s, ["x"]))):
            calls.clear()
            try:
                call()
                got = "read"
            except R.UnrepresentableName:
                got = "name"
            except R.UnconvertibleChild as e:
                got = "routed" if e.routed else "value"
            except Exception as e:  # noqa: BLE001 -- the wire reader's own refusal, after the export
                got = type(e).__name__
            assert calls[:1] == ["tree"] and calls.count("tree") == 1, (key, nkey, who, calls)
            if nul:
                assert got == "name" and "export" not in calls, (key, nkey, who, got, calls)
            else:
                assert got != "name", (key, nkey, who, got)
                if who == "rows":
                    routed = any(p in G.TREE_ROUTED for p in key.split("."))
                    assert got == ("routed" if routed else "read"), (key, nkey, got)
                    assert ("export" in calls) is (not routed), (key, nkey, calls)
    assert n >= 100


@pytest.mark.parametrize("fault", ["polars_tree_listed_containers", "polars_export_names_unchecked"])
def test_dtype_tree_control_listed_containers_is_red(monkeypatch, fault):
    """Paired control: with the traversal walking only three named container classes, a NUL name
    under a container polars has beyond them is no longer found; with the name check off, none is."""
    import polars as pl

    from pythscribe.data import _pandas_reader as R

    if fault == "polars_tree_listed_containers" and not hasattr(pl, "Map"):
        pytest.skip("the installed polars has no container beyond List / Array / Struct")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    missed = 0
    for key, nkey, c in _tree_series():
        if "\0" not in G.NAMES[nkey]:
            continue
        try:
            R.polars_export_names(c.alias("v"))
            missed += 1
        except R.UnrepresentableName:
            pass
    assert missed > 0


def test_dtype_tree_derives_children_from_the_dtype_parameters():
    """A dtype class the reader has never seen is walked by its instance's parameters: a dtype parameter is a child
    (a NUL name under it is found), a `str` parameter must be a C string, a parameter of an unknown type cannot be
    validated (no export), and the class itself routes."""
    import polars as pl

    from pythscribe.data import _pandas_reader as R

    class Later(pl.DataType):
        def __init__(self, **kw):
            self.__dict__.update(kw)

    def tree(**kw):
        return R._dtype_tree(pl, "s", pl.Struct({"x": pl.Float64, "y": pl.List(Later(**kw))}))

    t = tree(payload=pl.Struct({"a\0b": pl.Int64}))
    assert t.bad_name == ("the field 'y' -> 'a\\x00b'", "a\0b") and t.unvalidated is None
    t = tree(label="a\0b")
    assert t.bad_name is not None and t.bad_name[1] == "a\0b"
    t = tree(thing=object())
    assert t.bad_name is None and t.unvalidated is not None and "thing" in t.unvalidated[1]
    t = tree(label="\ud800")  # (a lone surrogate does not encode as UTF-8)
    assert t.bad_name is not None and t.bad_name[1] == "\ud800"
    assert R._c_string("") and R._c_string("a b") and not R._c_string(b"a") and not R._c_string(None)
    for kw in ({}, {"payload": pl.Int64, "n": 3, "shape": (1, 2), "zone": None, "label": "\U0001F642"}):
        t = tree(**kw)
        assert t.bad_name is None and t.unvalidated is None
        assert [(n, k) for n, _d, k in t.fields] == [("x", R._PRIMITIVE), ("y", R._ROUTE)]
    s = pl.Series("s", [{"x": 1.0}])
    assert R.polars_row_plan(s).convert == [] and R.polars_row_plan(s).utf8 == []


def test_dtype_tree_unvalidated_parameter_is_refused_before_export(monkeypatch):
    """A Series whose dtype tree holds a parameter the traversal cannot validate is not exported by either reader
    (`UnvalidatedExport`); the control exports it."""
    import polars as pl

    from pythscribe.data import _pandas_reader as R

    real = R._dtype_tree

    def with_unknown(pl_, name, root, fault=None):
        class Later(pl.DataType):
            def __init__(self):
                self.thing = object()

        return real(pl_, name, pl.Struct({"x": pl.Float64, "y": Later()}), fault)

    monkeypatch.setattr(R, "_dtype_tree", with_unknown)
    exported = []
    real_export = R._PolarsOwnExport.__arrow_c_stream__
    monkeypatch.setattr(R._PolarsOwnExport, "__arrow_c_stream__",
                        lambda self, rs=None: (exported.append(1), real_export(self, rs))[1])
    s = pl.Series("s", [{"x": 1.0, "y": 2.0}])
    with pytest.raises(R.UnvalidatedExport):
        R.read_polars_struct(s, ["x"])
    with pytest.raises(R.UnvalidatedExport):
        R.read_polars(pl.Series("v", [[1.0]]), "v")
    assert not exported
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "polars_tree_unknown_parameter_exported")
    try:
        R.read_polars(pl.Series("v", [[1.0]]), "v")
    except R.UnvalidatedExport:  # pragma: no cover - the control must not refuse
        raise AssertionError("the control still refuses")
    except Exception:  # noqa: BLE001 -- the wire reader's refusal of a List column, after the export
        pass
    assert exported


def test_polars_row_plan_bounds_the_converted_fields(monkeypatch):
    """At most `ROW_CONVERT_FIELDS` top-level date / time / decimal fields are admitted (converted in ONE pass);
    one more routes before any value is read; the controls drop the bound."""
    import polars as pl

    from pythscribe.data import _pandas_reader as R

    def struct(n):
        cols = {"x": pl.Series([1.0, 2.0])}
        cols.update({f"d{i}": pl.Series([0, 1], dtype=pl.Int32).cast(pl.Date) for i in range(n)})
        return pl.DataFrame(cols).to_struct("s")

    assert G.CONVERT_BOUND == R.ROW_CONVERT_FIELDS
    for n in range(0, R.ROW_CONVERT_FIELDS + 1):
        plan = R.polars_row_plan(struct(n))
        assert plan.convert == [f"d{i}" for i in range(n)] and plan.utf8 == []
    with pytest.raises(R.UnconvertibleChild) as ei:
        R.polars_row_plan(struct(R.ROW_CONVERT_FIELDS + 1))
    assert ei.value.routed
    for fault in ("polars_row_convert_unbounded", "polars_row_values_per_field"):
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
        assert len(R.polars_row_plan(struct(R.ROW_CONVERT_FIELDS + 1)).convert) == R.ROW_CONVERT_FIELDS + 1


def test_polars_row_values_converts_the_fields_in_one_pass(monkeypatch):
    """The value pass converts the `convert` fields with ONE struct conversion per slice of rows (never one per
    field), the slices bounded by `_CONVERT_SLICE`; the control (a pass per field) makes one or more per
    field."""
    import polars as pl

    from pythscribe.data import _pandas_reader as R

    n = 3 * R._CONVERT_SLICE + 5
    cols = {"x": pl.Series([1.0] * n)}
    cols.update({f"d{i}": pl.Series(list(range(n)), dtype=pl.Int32).cast(pl.Date) for i in range(3)})
    s = pl.DataFrame(cols).to_struct("s")
    seen = []
    real = pl.Series.to_list
    monkeypatch.setattr(pl.Series, "to_list", lambda self, *a, **k: (seen.append((len(self), len(self.dtype.fields))),
                                                                     real(self, *a, **k))[1])
    R.polars_row_values(R.polars_row_plan(s))
    assert seen == [(R._CONVERT_SLICE, 3)] * 3 + [(5, 3)], seen
    seen.clear()
    # the reader alone (no plan handed in) is complete: it runs the same pass before it returns
    cols, outer = R.read_polars_struct(s, ["x"])
    assert outer == 0 and seen == [(R._CONVERT_SLICE, 3)] * 3 + [(5, 3)], seen
    bad = pl.DataFrame({"x": [1.0, 2.0], "d": pl.Series([0, 2932897], dtype=pl.Int32).cast(pl.Date)}).to_struct("s")
    with pytest.raises(R.UnconvertibleChild) as ei:
        R.read_polars_struct(bad, ["x"])
    assert not ei.value.routed
    seen.clear()
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "polars_row_values_per_field")
    R.polars_row_values(R.polars_row_plan(s))
    assert len(seen) == 3 and all(w == 1 for _n, w in seen), seen


def test_polars_rows_value_pass_runs_after_every_other_refusal(sweep_env, import_source, monkeypatch):
    """The conversion pass is the entry's LAST step: a call that is refused for any other reason (here: a field the
    kernel reads has no lane; a kernel the compiler refuses) never runs it, so the plain call's work is not paid
    twice. A call that compiles runs it once."""
    import polars as pl

    from pythscribe import wasm
    from pythscribe.data import _pandas_reader as R

    runs, utf8 = [], []
    real, real_utf8 = R._convert_as_the_plain_call, R._check_utf8
    monkeypatch.setattr(R, "_convert_as_the_plain_call", lambda *a, **k: (runs.append(1), real(*a, **k))[1])
    monkeypatch.setattr(R, "_check_utf8", lambda pl_, c, steps, path, fault: (
        utf8.append(path), real_utf8(pl_, c, steps, path, fault))[1])
    df = pl.DataFrame({"x": [1.5, 2.0], "b": [b"a", b"b"], "d": pl.Series([0, 1], dtype=pl.Int32).cast(pl.Date),
                       "t": ["p", "q"], "u": ["r", "s"]})
    s = df.to_struct("s")
    m = import_source("def ok(row) -> float:\n    return row['x'] * 2.0 + len(row['t'])\n\n\n"
                      "def nolane(row) -> int:\n    return len(row['b'])\n\n\n"
                      "def nocompile(row) -> float:\n    return float(str(row['x']).zfill(3)[::-1].swapcase()"
                      ".encode().hex(), 16) if False else row['x'].__class__.__mro__[0](2.0)\n", "e6vlast")
    plain = s.map_elements(m.ok, return_dtype=pl.Float64).to_list()
    exports_logical = G._logical_struct_exports()
    u = wasm(m.ok)
    assert u(s).to_list() == plain
    assert len(runs) == (1 if exports_logical else 0) and (u.batch_crossings > 0) is exports_logical
    if exports_logical:  # each `String` field validated once: the read one before its read, the unread one last
        assert utf8 == [("t",), ("u",)], utf8
    for fn in (m.nolane, m.nocompile):
        runs.clear()
        u = wasm(fn)
        want = s.map_elements(fn).to_list()
        assert u(s).to_list() == want and u.batch_crossings == 0 and u.fallbacks > 0
        assert not runs, fn.__name__


@pytest.mark.parametrize("fault", [None, "polars_rows_oracle_lambda"])
def test_polars_rows_oracle_adds_no_python_frame_per_row(sweep_env, import_source, monkeypatch, fault):
    """The row entry's fallback is the plain call: without constants polars is handed a C-level
    `functools.partial(f)` (no forwarding frame per row; never the user's object itself). The control hands it a
    forwarding lambda."""
    import functools

    import polars as pl

    from pythscribe import wasm

    m = import_source("def k(row) -> float:\n    return row['x'] * 2.0\n", "e6oracle")
    seen = []
    real = pl.Series.map_elements
    monkeypatch.setattr(pl.Series, "map_elements", lambda self, function, *a, **k: (
        seen.append(function), real(self, function, *a, **k))[1])
    if fault:
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    s = pl.Series("s", [{"x": 1.5}, None, {"x": 2.0}])  # (an outer-null row: the struct refusal, the oracle runs)
    out = wasm(m.k)(s)
    assert out.to_list() == [3.0, None, 4.0]
    assert len(seen) == 1 and seen[0] is not m.k
    assert isinstance(seen[0], functools.partial) is (fault is None)
    if fault is None:
        assert seen[0].func is m.k and not seen[0].args and not seen[0].keywords


def test_dtype_tree_reports_the_first_offender_in_schema_order():
    """Several names the schema cannot carry: the one reported is the first polars' export would write (a field,
    then the names under it, then the next field)."""
    import polars as pl

    from pythscribe.data import _pandas_reader as R

    inner = pl.Struct({"ok": pl.Int64, "n\0": pl.Int64})
    t = R._dtype_tree(pl, "s", pl.Struct({"x": pl.Float64, "y": pl.List(inner), "z\0": pl.Int64, "w\0": pl.Int64}))
    assert t.bad_name == ("the field 'y' -> 'n\\x00'", "n\0")
    t = R._dtype_tree(pl, "s", pl.Struct({"x": pl.Float64, "z\0": pl.Int64, "y": pl.List(inner)}))
    assert t.bad_name == ("the field 'z\\x00'", "z\0")
    t = R._dtype_tree(pl, "bad\0", pl.Struct({"z\0": pl.Int64}))
    assert t.bad_name == ("the Series name", "bad\0")
    assert [(n, k) for n, _d, k in R._dtype_tree(pl, "s", pl.Struct(
        {"a": pl.Int8, "b": pl.String, "c": pl.Date, "d": pl.List(pl.Date), "e": pl.List(pl.String)})).fields] == [
        ("a", R._PRIMITIVE), ("b", R._UTF8), ("c", R._CONVERT), ("d", R._ROUTE), ("e", R._UTF8)]


@pytest.mark.parametrize("fault", [None, "polars_export_error_raised"])
def test_polars_k1_export_failure_is_a_refusal(sweep_env, import_source, monkeypatch, fault):
    """polars' own export of a Series can fail (polars 1.20 cannot export a `Categorical` column through its stream):
    simulated here by the reader failing the same way. The K1 entry refuses (`binding-not-modelled`) and by default
    returns the plain call, as the row entry does; the control raises the export error instead (RED)."""
    import polars as pl

    from pythscribe import wasm
    from pythscribe.data import _cdata
    from pythscribe.decorators import WasmEngineRefusal

    def failing(*a, **k):
        raise _cdata.ArrowImportError("get_next failed (2001): simulated producer failure")

    monkeypatch.setattr(_cdata, "read_arrow", failing)
    if fault:
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    m = import_source("def k(v: int) -> int:\n    return v * 2\n", "e6k1xfail")
    s = pl.Series("v", [1, 2, 3])
    want = s.map_elements(m.k, return_dtype=pl.Int64).to_list()
    if fault:
        with pytest.raises(_cdata.ArrowImportError):
            wasm(m.k)(s)
        return
    u = wasm(m.k)
    assert u(s).to_list() == want and u.fallbacks == 1 and u.batch_crossings == 0
    with pytest.raises(WasmEngineRefusal) as ei:
        wasm(m.k, fallback="raise")(s)
    assert ei.value.reason == "binding-not-modelled" and "could not export" in str(ei.value)
