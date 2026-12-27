"""`row.<name>` in a K2 row kernel: attribute or column is decided by the INSTALLED pandas, on every path.

What decides it is CPython's attribute lookup on the row (an exact `pandas.Series`): `slot_tp_getattr_hook` runs the
generic lookup first (`_PyType_Lookup` along `type(row).__mro__`) and calls pandas' `NDFrame.__getattr__` (which reads
the column) only when that finds nothing. The `Series` attribute set differs between pandas minors (pandas 2.2 has
`first`, `view`, ...; pandas 3.0 has `from_arrow`) and gains every accessor registered at run time, so the compiler's
projection refuses only the names that are an attribute on EVERY supported minor and reports the rest; the host decides
them against the live class on every call (`engine.row_attribute_collision`), in front of the JIT compile, the prebuilt
engine artifact and the AOT build.

The generated rows: every name in EITHER supported minor's attribute set (`series_attrs_by_pandas.json`, bound to the
live pandas below) plus plain column names and run-time attributes, x the leg's pandas (the floor leg: 2.2.3; the
current leg: 3.0.x) x the K2 row entry points (the wrapper `wasm(g)(df)`, the `@wasm`-decorated kernel through it,
pandas 3's protocol `df.apply(g, axis=1, engine=...)`) x JIT / prebuilt (an artifact built on this host, and one built
under the OTHER minor's decision), each judged against `engine="python"` -- pandas' own `df.apply(g, axis=1)`, whose
decision is OBSERVED per cell (the attribute kernel against the subscript kernel over a sentinel column), never assumed.

Paired controls (each RED): the compiler's table restored to the union over the minors (`engine_row_attrs_union`: pandas 3's valid
column reads refused again), the host decision skipped (`row_attr_host_unchecked`: the version-dependent attributes
compile as the column, a silent wrong value), the type lookup reading the class dict only (`row_attr_class_only`: an
inherited run-time attribute missed).
"""
from __future__ import annotations

import json
import keyword
import warnings
from pathlib import Path

import pytest

from conftest import gate_import

pd = gate_import("pandas")

from m3_common import compiler_fault, engine_env, pandas_protocol  # noqa: E402,F401
# the default-fallback cells ARE a subject here (the caller gets engine="python"'s answer): `allow_fallback`
from test_relprep3_route_sweep import same_result  # noqa: E402 -- THE exact judge
from pythscribe import wasm  # noqa: E402
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.decorators import WasmEngineRefusal  # noqa: E402

HERE = Path(__file__).resolve().parent
RECORD = json.loads((HERE / "series_attrs_by_pandas.json").read_text(encoding="utf-8"))
MINOR = ".".join(pd.__version__.split(".")[:2])
OTHER = {"2.2": "3.0", "3.0": "2.2"}.get(MINOR)
REASON = "row-attribute-collision"
SENTINEL = [98765.4321, -0.0]

# plain identifiers (never an attribute) and near-misses of attribute names: the column on every pandas
PLAIN = ["price", "zz", "first_", "First", "views", "from_arrow_", "Tt"]
# run-time class attributes (CPython's lookup sees them; no static table can): an accessor registered on Series, and
# a plain attribute set on its base class `NDFrame` (inherited: found only along the MRO)
RUNTIME_ACCESSOR, RUNTIME_INHERITED = "geo_rowattr", "inh_rowattr"


def live_names() -> list[str]:
    return sorted({n for k in pd.Series.__mro__ for n in vars(k) if not n.startswith("_")})


def accessor_names() -> set[str]:
    """The live names whose class attribute is a pandas accessor descriptor OUTSIDE `Series._accessors` (`list`,
    `struct`, `plot`): `row.<name>` is the column exactly when the accessor's constructor raises AttributeError for
    the row's dtype (CPython `slot_tp_getattr_hook` then calls pandas' `__getattr__`); the host refuses them by the
    type lookup alone -- a LOUD over-refusal where pandas reads the column (`list`, `struct` on a non-list row), the
    merge base's answer too. Derived by introspection, never listed by hand."""
    from pandas.core import accessor as acc

    kinds = tuple(getattr(acc, c) for c in ("CachedAccessor", "Accessor") if hasattr(acc, c))
    out = set()
    for n in live_names():
        raw = next(vars(k)[n] for k in pd.Series.__mro__ if n in vars(k))
        if isinstance(raw, kinds) and n not in pd.Series._accessors:
            out.add(n)
    return out


def swept_names() -> list[str]:
    names = set(PLAIN)
    for minor in ("2.2", "3.0"):
        names |= set(RECORD[minor]["names"])
    assert not any(keyword.iskeyword(n) or not n.isidentifier() for n in names)
    return sorted(names)


def outcome(call, *, strict: bool = True):
    """("ok", value) / ("refused", reason) / ("raise", type, message). `strict`: a warning is an error (no fallback
    may hide behind a value)."""
    with warnings.catch_warnings():
        warnings.simplefilter("error" if strict else "ignore")
        try:
            return ("ok", call())
        except WasmEngineRefusal as e:
            return ("refused", getattr(e, "reason", None))
        except Exception as e:  # noqa: BLE001 -- the oracle's / the engine's own exception IS the observation
            return ("raise", type(e), str(e))


def same(got, want) -> bool:
    if got[0] == want[0] == "ok":
        return same_result(got[1], want[1]) == []
    return got[0] == want[0] == "raise" and got[1:] == want[1:]


def frame(n: str):
    return pd.DataFrame({n: SENTINEL, "b": [1.0, 2.0]})


def kernels_src(names) -> str:
    out = []
    for n in names:
        out.append(f"def a_{n}(row) -> float:\n    return row.{n} * 2.0\n\n\n"
                   f"def s_{n}(row) -> float:\n    return row[{n!r}] * 2.0\n\n\n"
                   f"@wasm\ndef d_{n}(row) -> float:\n    return row.{n} * 2.0\n\n\n"
                   # the name as the SECOND attribute-form read (the projection reports every one, in order)
                   f"def t_{n}(row) -> float:\n    return row.b * 0.0 + row.{n} * 2.0\n\n\n")
    return "from pythscribe import wasm\n\n\n" + "".join(out)


def aot_src(n: str) -> str:
    return (f"from pythscribe import wasm\n\n\n@wasm(signature={{'row': {{{n!r}: 'float64'}}}})\n"
            f"def p_{n}(row) -> float:\n    return row.{n} * 2.0\n")


def pandas_reads_column(m, n: str) -> tuple[bool, tuple]:
    """pandas' OWN decision for `row.<n>`, observed: the attribute kernel's result is the subscript kernel's (the
    sentinel column read) -- and the oracle result the engine is judged against."""
    want = outcome(lambda: frame(n).apply(getattr(m, f"a_{n}"), axis=1))
    sub = outcome(lambda: frame(n).apply(getattr(m, f"s_{n}"), axis=1))
    return sub[0] == "ok" and same(want, sub), want


def jit_cells(m, n: str, col: bool, want) -> dict:
    """{entry: verdict} for one name over the JIT entries; a verdict is OK (the decision and the value are
    engine="python"'s) or names what differs."""
    loud = col and n in accessor_names()  # pandas reads the column; the host's type lookup refuses (loud)
    raise_want = ("ok", want[1]) if col and not loud else ("refused", REASON)
    cells = {
        "wrapper": outcome(lambda: wasm(getattr(m, f"a_{n}"), fallback="raise")(frame(n))),
        "decorated": outcome(lambda: wasm(getattr(m, f"d_{n}"), fallback="raise")(frame(n))),
    }
    second = outcome(lambda: frame(n).apply(getattr(m, f"t_{n}"), axis=1))
    got2 = outcome(lambda: wasm(getattr(m, f"t_{n}"), fallback="raise")(frame(n)))
    if pandas_protocol():
        cells["protocol"] = outcome(lambda: frame(n).apply(getattr(m, f"a_{n}"), axis=1,
                                                         engine=wasm(fallback="raise")))
    ok = "LOUD" if loud else "OK"
    out = {k: (ok if (same(v, raise_want) if raise_want[0] == "ok" else v == raise_want) else f"DIFF {v[:2]!r}")
           for k, v in cells.items()}
    want2 = ("ok", second[1]) if col and not loud else ("refused", REASON)
    out["wrapper-second-read"] = ok if (same(got2, want2) if want2[0] == "ok" else got2 == want2) else f"DIFF {got2[:2]!r}"
    # the default fallback: whatever was decided, the caller gets engine="python"'s exact answer
    dflt = outcome(lambda: wasm(getattr(m, f"a_{n}"))(frame(n)), strict=False)
    out["wrapper-default"] = "OK" if same(dflt, want) else f"DIFF {dflt[:2]!r}"
    return out


def run_jit_sweep(m, names) -> dict:
    out = {}
    for n in names:
        col, want = pandas_reads_column(m, n)
        for entry, v in jit_cells(m, n, col, want).items():
            out[f"{n}|{'column' if col else 'attribute'}|{entry}|jit"] = v
    return out


@pytest.fixture
def kernels(engine_env, import_source):
    return import_source(kernels_src(swept_names()), "row_attrs")


# ------------------------------------------------------------------------------------------------ the record
def test_the_attribute_record_is_the_live_pandas():
    """The committed per-minor record is the live `Series` class's attribute set on this leg (introspection), so the
    swept union is generated, and a pandas patch that changes the set is RED here."""
    assert MINOR in RECORD, (MINOR, sorted(RECORD))
    assert live_names() == RECORD[MINOR]["names"], sorted(set(live_names()) ^ set(RECORD[MINOR]["names"]))
    assert set(live_names()) == {n for n in dir(pd.Series) if not n.startswith("_")}
    # the version-dependent names exist (the sweep is not degenerate): pandas 2.2 has 8 the 3.0 class lacks and 1 back
    assert sorted(set(RECORD["2.2"]["names"]) - set(RECORD["3.0"]["names"])) == [
        "backfill", "bool", "first", "last", "pad", "ravel", "swapaxes", "view"]
    assert sorted(set(RECORD["3.0"]["names"]) - set(RECORD["2.2"]["names"])) == ["from_arrow"]


# ------------------------------------------------------------------------------------- the generated JIT rows
def test_every_name_decides_as_the_installed_pandas_on_the_jit_entries(kernels, allow_fallback):
    v = run_jit_sweep(kernels, swept_names())
    bad = {k: x for k, x in v.items() if x not in ("OK", "LOUD")}
    assert bad == {}, bad
    # the LOUD cells are exactly the accessor names pandas reads as the column (`list`, `struct`), on the strict
    # entries only: the default fallback still hands engine="python"'s answer
    loud = {k for k, x in v.items() if x == "LOUD"}
    assert {k.split("|")[0] for k in loud} == {"list", "struct"} and not any("default" in k for k in loud), loud
    # the decision follows the installed pandas: pandas' own decision, observed above, is the live class lookup
    # (plus the accessors whose constructor raises AttributeError on a float row)
    cols = {k.split("|")[0] for k in v if k.split("|")[1] == "column"}
    want_cols = set(swept_names()) - set(live_names()) | {"list", "struct"}
    assert cols == want_cols, sorted(cols ^ want_cols)
    cols -= {"list", "struct"}
    if OTHER is not None:  # the names only the OTHER minor has are admitted columns here, and vice versa refused
        assert set(RECORD[OTHER]["names"]) - set(RECORD[MINOR]["names"]) <= cols
        assert not (set(RECORD[MINOR]["names"]) - set(RECORD[OTHER]["names"])) & cols
    # anti-vacuity: every admitted column read crossed the engine (compiled, not a fallback)
    crossed = sum(E.udf_for(getattr(kernels, f"a_{n}"), fallback="raise").batch_crossings > 0 for n in cols)
    assert crossed == len(cols), (crossed, len(cols))
    print(f"[row-attribute rows] pandas {pd.__version__}: {len(v)} JIT cells over {len(swept_names())} names "
          f"({len(cols)} column, {len(swept_names()) - len(cols) - 2} attribute, 2 accessor columns refused loudly: "
          f"{len(loud)} LOUD cells), 0 differing from engine='python'")


def test_runtime_class_attributes_are_decided_live(kernels, import_source, allow_fallback):
    """An accessor registered at run time (on `Series`) and an attribute added to the base class `NDFrame` (found
    only along the MRO) are attributes for pandas; a column of that name read as `row.<name>` is refused, and is the
    column again once the attribute is gone (the decision is per call, never cached)."""
    m = import_source(kernels_src([RUNTIME_ACCESSOR, RUNTIME_INHERITED]), "row_attrs_runtime")
    for n in (RUNTIME_ACCESSOR, RUNTIME_INHERITED):
        col, want = pandas_reads_column(m, n)
        assert col
        assert all(x == "OK" for x in jit_cells(m, n, col, want).values())
    from pandas.core.generic import NDFrame

    pd.api.extensions.register_series_accessor(RUNTIME_ACCESSOR)(type("GeoAcc", (), {"__init__": lambda s, o: None}))
    NDFrame.inh_rowattr = 7.0
    try:
        for n in (RUNTIME_ACCESSOR, RUNTIME_INHERITED):
            col, want = pandas_reads_column(m, n)
            assert not col, n
            v = jit_cells(m, n, col, want)
            assert all(x == "OK" for x in v.values()), (n, v)
    finally:
        delattr(pd.Series, RUNTIME_ACCESSOR)
        pd.Series._accessors.discard(RUNTIME_ACCESSOR)
        del NDFrame.inh_rowattr
    col, want = pandas_reads_column(m, RUNTIME_INHERITED)
    assert col and jit_cells(m, RUNTIME_INHERITED, col, want)["wrapper"] == "OK"


# ------------------------------------------------------------------------------------- the generated prebuilt rows
def _other_minor_decision(name, attrs):
    """The decision of the OTHER supported minor (from its record): a build host running that pandas."""
    for a in attrs:
        if a in RECORD[OTHER]["names"]:
            return E._refuse(f"`{name}`: `row.{a}` is a pandas {OTHER} Series attribute", REASON)
    return None


def _build_and_run(tmp_path, n: str, *, decision=None) -> tuple:
    """Build `p_<n>`'s engine artifact (under `decision`, the build host's, when given), import it fresh, run it;
    (build verdict, run outcome, compiles, crossings)."""
    import importlib.util
    import sys

    from pythscribe.build import BuildError, build_module

    d = tmp_path / f"aot_{n}_{'x' if decision else 'h'}"
    d.mkdir()
    f = d / f"aot_{n}.py"
    f.write_text(aot_src(n), encoding="utf-8")
    real = E.row_attribute_collision
    try:
        if decision is not None:
            E.row_attribute_collision = decision
        build_module(f, quiet=True, force=True)
        built = "built"
    except BuildError as e:
        built = "refused" if REASON in str(e) else f"build error {e}"
    finally:
        E.row_attribute_collision = real
    if built != "built":
        return built, None, None, None
    spec = importlib.util.spec_from_file_location(f"aot_{n}_{id(d)}", f)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    k = getattr(mod, f"p_{n}")
    assert k.__pythscribe__.engine_artifact is not None, n
    if pandas_protocol():
        got = outcome(lambda: frame(n).apply(k, axis=1, engine=wasm(fallback="raise")))
    else:
        got = outcome(lambda: wasm(k, fallback="raise")(frame(n)))
    u = E.udf_for(k, fallback="raise")
    return built, got, u.compiles, u.batch_crossings


def prebuilt_names() -> list[str]:
    """Every version-dependent name (in exactly one minor's set), the plain names, and a sample of the
    version-invariant ones (refused by the compiler at build on every pandas)."""
    a, b = set(RECORD["2.2"]["names"]), set(RECORD["3.0"]["names"])
    return sorted((a ^ b) | set(PLAIN) | {"name", "size", "index", "sum", "T", "list"})


def test_prebuilt_artifacts_follow_the_installed_pandas(kernels, tmp_path):
    """Built HERE: an artifact is built exactly when this pandas reads the column, and then runs with 0 compiles and
    equals engine="python". Built under the OTHER minor's decision (a build host on the other pandas) and run here: an
    artifact whose read this pandas resolves to an attribute is REFUSED (never run), one it resolves to the column runs
    (0 compiles, equal)."""
    rows = {}
    for n in prebuilt_names():
        col, want = pandas_reads_column(kernels, n)
        for host in ("here", "other") if OTHER else ("here",):
            dec = _other_minor_decision if host == "other" else None
            invariant = n in RECORD["2.2"]["names"] and n in RECORD["3.0"]["names"]
            loud = col and n in accessor_names()
            built_ok = (col and not loud) if host == "here" else not (invariant or n in RECORD[OTHER]["names"])
            built, got, compiles, crossings = _build_and_run(tmp_path, n, decision=dec)
            if not built_ok:
                ok = built == "refused"
            elif col and not loud:
                ok = built == "built" and got[0] == "ok" and same(got, ("ok", want[1])) and compiles == 0 and crossings
            else:
                ok = built == "built" and got == ("refused", REASON)
            rows[f"{n}|{'column' if col else 'attribute'}|{host}|prebuilt"] = "OK" if ok else (built, got, compiles)
    bad = {k: v for k, v in rows.items() if v != "OK"}
    assert bad == {}, bad
    cross = [k for k in rows if k.endswith("|other|prebuilt") and "|attribute|" in k
             and k.split("|")[0] not in RECORD[OTHER]["names"]] if OTHER else []
    if OTHER:  # the cross-version case exists: built where the other pandas admits, refused here at run time
        assert cross, rows
    print(f"[row-attribute rows] pandas {pd.__version__}: {len(rows)} prebuilt cells, {len(cross)} cross-version "
          "artifacts refused at run time, 0 differing from engine='python'")


# --------------------------------------------------------------------------------------------- paired controls
def test_control_the_union_table_is_red(compiler_fault, import_source, allow_fallback):
    """The union table restored in the compiler (`engine_row_attrs_union`): on pandas 3 the valid column reads of
    pandas 2.2's names are refused again, on pandas 2.2 `row.from_arrow` is: RED, exactly those cells."""
    compiler_fault("engine_row_attrs_union")
    extra = ["backfill", "bool", "first", "from_arrow", "last", "pad", "ravel", "swapaxes", "view"]
    m = import_source(kernels_src(extra), "row_attrs_union")
    v = run_jit_sweep(m, extra)
    red = sorted({k.split("|")[0] for k, x in v.items() if x != "OK"})
    assert red == sorted(set(extra) - set(live_names())), (red, v)


def test_control_the_host_decision_skipped_is_red(engine_env, monkeypatch, import_source, allow_fallback):
    """`row_attr_host_unchecked`: every reported attribute read compiles as the column -- the names this pandas has
    and the other minor lacks then return the column where engine="python" reads the attribute: a silent wrong
    value, RED."""
    names = sorted(set(live_names()) - set(RECORD[OTHER]["names"])) if OTHER else ["first"]
    m = import_source(kernels_src(names), "row_attrs_unchecked")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "row_attr_host_unchecked")
    v = run_jit_sweep(m, names)
    red = sorted({k.split("|")[0] for k, x in v.items() if x != "OK" and k.endswith("|wrapper|jit")})
    assert red == names, (red, v)


def test_control_the_class_only_lookup_is_red(engine_env, monkeypatch, import_source, allow_fallback):
    """`row_attr_class_only` (the type lookup reads `vars(Series)`, not the MRO): an attribute inherited from
    `NDFrame` is missed and compiles as the column: RED (on pandas 2.2 also its own inherited `first` etc.)."""
    from pandas.core.generic import NDFrame

    m = import_source(kernels_src([RUNTIME_INHERITED]), "row_attrs_class_only")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "row_attr_class_only")
    NDFrame.inh_rowattr = 7.0
    try:
        col, want = pandas_reads_column(m, RUNTIME_INHERITED)
        assert not col
        assert jit_cells(m, RUNTIME_INHERITED, col, want)["wrapper"] != "OK"
    finally:
        del NDFrame.inh_rowattr


# ------------------------------------------------- a Series descriptor that raises AttributeError (a listed refusal)
RAISING_PROP = "unavailable_rowattr"


def _with_raising_property():
    """A user property on `pandas.Series` whose getter raises AttributeError: CPython's `slot_tp_getattr_hook` then
    calls pandas' `NDFrame.__getattr__`, which reads the column of that name."""
    def unavailable(self):
        raise AttributeError("not available for this row")

    setattr(pd.Series, RAISING_PROP, property(unavailable))


def _raising_property_cells(m) -> tuple:
    """(engine="python"'s outcome, {strict entry: outcome}, the default wrapper's outcome) for `row.<RAISING_PROP>`."""
    n = RAISING_PROP
    want = outcome(lambda: frame(n).apply(getattr(m, f"a_{n}"), axis=1))
    strict = {
        "wrapper": outcome(lambda: wasm(getattr(m, f"a_{n}"), fallback="raise")(frame(n))),
        "decorated": outcome(lambda: wasm(getattr(m, f"d_{n}"), fallback="raise")(frame(n))),
        "wrapper-second-read": outcome(lambda: wasm(getattr(m, f"t_{n}"), fallback="raise")(frame(n))),
    }
    if pandas_protocol():
        strict["protocol"] = outcome(lambda: frame(n).apply(getattr(m, f"a_{n}"), axis=1,
                                                          engine=wasm(fallback="raise")))
    from pythscribe.decorators import WasmEngineFallbackWarning

    with pytest.warns(WasmEngineFallbackWarning, match=REASON):
        dflt = ("ok", wasm(getattr(m, f"a_{n}"))(frame(n)))
    return want, strict, dflt


def test_a_series_property_raising_attributeerror_is_a_listed_refusal(kernels_raising, allow_fallback):
    """The listed refusal (docs/known-limitations.md): `row.<name>` where `<name>` is a descriptor on the installed
    `pandas.Series` class is refused as `row-attribute-collision`, even when its getter raises AttributeError and
    pandas falls back to the column. LOUD under `fallback="raise"` on every strict entry; EXACT under the default
    (the caller gets engine="python"'s own result, with the warning naming the reason)."""
    _with_raising_property()
    try:
        col, _ = pandas_reads_column(kernels_raising, RAISING_PROP)
        assert col  # pandas reads the column: the refusal is an over-refusal, never a silent value
        want, strict, dflt = _raising_property_cells(kernels_raising)
        assert want[0] == "ok"
        assert strict and all(v == ("refused", REASON) for v in strict.values()), strict
        assert same(dflt, want), (dflt, want)
    finally:
        delattr(pd.Series, RAISING_PROP)
    # the decision is per call: with the property gone the name is a plain column again, compiled
    col, want = pandas_reads_column(kernels_raising, RAISING_PROP)
    assert col and jit_cells(kernels_raising, RAISING_PROP, col, want)["wrapper"] == "OK"


def test_control_the_raising_property_refusal_skipped_is_red(kernels_raising, monkeypatch, allow_fallback):
    """The pin's paired control: the host decision skipped (`row_attr_host_unchecked`) compiles `row.<name>` as the
    column -- the strict entries no longer refuse, so the loud-refusal pin above goes RED."""
    _with_raising_property()
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "row_attr_host_unchecked")
    try:
        n = RAISING_PROP
        got = outcome(lambda: wasm(getattr(kernels_raising, f"a_{n}"), fallback="raise")(frame(n)))
        assert got != ("refused", REASON), got
    finally:
        delattr(pd.Series, RAISING_PROP)


@pytest.fixture
def kernels_raising(engine_env, import_source):
    return import_source(kernels_src([RAISING_PROP]), "row_attrs_raising")


def test_without_pandas_an_attribute_read_is_refused(monkeypatch):
    """Fail closed: with pandas not importable, whether `row.<name>` is the column cannot be decided -- refused;
    a kernel with no attribute-form read needs no decision."""
    import sys

    monkeypatch.setitem(sys.modules, "pandas", None)
    e = E.row_attribute_collision("k", ["price"])
    assert e is not None and e.reason == REASON, e
    assert E.row_attribute_collision("k", []) is None
