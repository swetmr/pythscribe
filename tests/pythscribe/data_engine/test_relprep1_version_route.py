"""RELPREP1 item 1 (tag audit 2026-11-09): an unsupported pandas / polars is ROUTED, never a raise from deep inside.

REVIEW.md "Coverage policy" (owner 2026-10-15, restated 2026-11-09) and the 2026-11-03 cut (pandas 3.1 support is
v0.2.11): a bare `pip install pythscribe pandas` resolves pandas 3.1.x, where every pandas entry of `engine=wasm` used
to raise `DataEngineVersionError` from inside the entry. Now the version gate's refusal is a COMPILE-phase reason of
THE fallback authority (`engine.offer_fallback`, `VERSION_REASONS`) on every entry:

* `fallback="python"` (the default): exactly `engine="python"`'s result, one `WasmEngineFallbackWarning` naming the
  reason, the installed version and the supported range (`unsupported-pandas-version 3.1.1; supported >=3.0,<3.1`),
  counted (`udf.fallbacks`), and NO crossing (nothing runs compiled on an unsupported version);
* `fallback="raise"`: `DataEngineVersionError` naming both versions, no warning, no crossing;
* inside the range the engine runs compiled (`batch_crossings > 0`, no warning).

The supported set is declared where the data engine's requirement is declared: pyproject's `pandas` / `polars`
extras, pinned here to `engine.pip_spec` (generated from `engine.PANDAS_RANGES` / `POLARS_RANGES`).

The version axis is generated from the gate's own ranges (each bound of each range, one below, one above, the gap
between two ranges, a two-digit minor that a string compare would misorder, pre-release / local suffixes). The entry axis is every entry that reads a library:
`Series.map` (engine), `udf.series` (`wasm(f)(s)`, `s.pipe`), `engine.apply` (axis=1 / axis=0 / raw=True),
`engine.apply.rows` (`wasm(g)(df)`), `udf.polars` (`wasm(f)(pl.Series)`, `map_batches`). The pandas protocol entries
(`s.map(f, engine=wasm)`, `df.apply(..., engine=wasm)`) exist only on a pandas that has the execution-engine protocol
(3.0); on the pandas 2.2 floor the axis is the wrapper entries (pandas 2.2 rejects `engine=` itself).

Floor (py3.12 + pandas 2.2): the installed-version arm asserts the COMPILED path on the floor too, and its paired
control `pandas_floor_unsupported` (the 2.2 range dropped from the gate) turns that SPOT RED.

Paired controls (each turns THE SPOT RED on every entry): `version_gate_ignored` (the gate is not read: the call runs
compiled on the unsupported version, no warning) and `version_refusal_not_routed` (the pre-RELPREP1 engine: the
refusal raises from inside the entry under the default). The installed-version arm reads the REAL `pandas.__version__`:
on a pandas 3.0.x venv it asserts the compiled path, on a pandas 3.1.x venv the routed one (both were run, see
plans/RELPREP1_evidence.md).
"""
from __future__ import annotations

import inspect
import re
import tomllib
import warnings
from pathlib import Path

import pytest

from conftest import gate_import

pd = gate_import("pandas")
np = gate_import("numpy")

from m3_common import engine_env  # noqa: E402,F401
from test_relprep3_route_sweep import J, same_result  # noqa: E402 -- the judge and the sweep's projection
from pythscribe import wasm  # noqa: E402
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.decorators import DataEngineVersionError, WasmEngineFallbackWarning  # noqa: E402

REPO = Path(__file__).resolve().parents[3]

KERNELS = '''
def sq(x: int) -> int:
    return x * x


def sq_row(row) -> int:
    return row["a"] * row["a"]


def first(r) -> int:
    return r[0]


def dbl(x: float) -> float:
    return x * 2.0
'''


def _mod(import_source):
    return import_source(KERNELS, "relprep1_kernels")


def _rng(lo, below):
    return f">={lo[0]}.{lo[1]}" + (f",<{below[0]}.{below[1]}" if below else "")


PANDAS_RANGE = E.supported_text("pandas")
POLARS_RANGE = E.supported_text("polars")
PYARROW_RANGE = E.supported_text("pyarrow")
RANGE = {"pandas": PANDAS_RANGE, "polars": POLARS_RANGE, "pyarrow": PYARROW_RANGE}
assert POLARS_RANGE == _rng(E.POLARS_MIN, None)
# pandas' execution-engine protocol (`Series.map(..., engine=)`) is pandas 3.0's; pandas 2.2 has the wrapper entries only
PANDAS_PROTOCOL = "engine" in inspect.signature(pd.Series.map).parameters


# ---------------------------------------------------------------------------------- the version axis (generated)
def _version_axis(lo, below):
    """(version string, inside?) from the gate's own bounds."""
    rows = [(f"{lo[0]}.{lo[1]}.0", True), (f"{lo[0]}.{lo[1]}.99", True),
            (f"{lo[0]}.{lo[1]}.0rc1", True), (f"{lo[0]}.{lo[1]}.0.dev0+g1234", True),
            (f"{lo[0]}.{lo[1] - 1}.9" if lo[1] else f"{lo[0] - 1}.99.0", False), (f"{lo[0] - 1}.3.3", False)]
    if below is not None:
        rows += [(f"{below[0]}.{below[1]}.0", False), (f"{below[0]}.{below[1]}.1", False),
                 (f"{below[0]}.{below[1]}.0rc1", False), (f"{below[0]}.{below[1] * 10}.0", False),
                 (f"{below[0] + 1}.0.0", False)]
    else:
        rows += [(f"{lo[0]}.{lo[1] * 10 + 1}.0", True), (f"{lo[0] + 1}.0.0", True)]
    return rows


def _version_axis_set(ranges):
    """The axis of a SET of ranges: every range's own axis; a version generated INSIDE any range is inside (two ranges'
    rows can name the same version: 2.99.0 is below 3.0 and outside 2.2's cap alike), every other one is outside."""
    rows = [r for lo, below in ranges for r in _version_axis(lo, below)]
    inside = {v for v, ok in rows if ok}
    return sorted({(v, v in inside) for v, _ in rows})


VERSION_CASES = ([("pandas", v, ok) for v, ok in _version_axis_set(E.PANDAS_RANGES)]
                 + [("polars", v, ok) for v, ok in _version_axis_set(E.POLARS_RANGES)]
                 + [("pyarrow", v, ok) for v, ok in _version_axis_set(E.PYARROW_RANGES)])
assert {("pandas", "2.2.0", True), ("pandas", "2.3.0", False), ("pandas", "3.0.0", True),
        ("pandas", "3.1.0", False), ("pyarrow", "15.99.0", False), ("pyarrow", "16.0.0", True)} <= set(
    VERSION_CASES)  # the floor, the gap, the current minor, the cap; pyarrow's ChunkedArray-stream floor


@pytest.mark.parametrize("lib,version,inside", VERSION_CASES, ids=[f"{a}-{b}" for a, b, _ in VERSION_CASES])
def test_the_version_gate_over_the_generated_axis(lib, version, inside):
    e = E.version_refusal(lib, version)
    if inside:
        assert e is None, str(e)
        return
    rng = RANGE[lib]
    assert isinstance(e, DataEngineVersionError) and e.reason == f"unsupported-{lib}-version", e
    assert f"unsupported-{lib}-version {version}; supported {rng}" in str(e), str(e)
    assert e.reason in E.VERSION_REASONS and not (E.VERSION_REASONS & E.COMPILE_REASONS)


# ------------------------------------------------------------------------------------------- the entry axis
def _entries(m, *, lib="pandas"):
    """(id, engine call, engine="python" oracle, warned function, warned entry, strict call, the UDF the stats are on)."""
    s = lambda: pd.Series([3, -1, 2], index=["p", "q", "r"], name="v")  # noqa: E731
    df = lambda: pd.DataFrame({"a": [3, -1, 2], "b": [1, 2, 3]})  # noqa: E731
    st = wasm(fallback="raise")
    if lib == "polars":
        import polars as pl

        ps = lambda: pl.Series("v", [3, None, 2])  # noqa: E731
        return [
            ("wrapper_polars", lambda: wasm(m.sq)(ps()), lambda: ps().map_elements(m.sq, return_dtype=pl.Int64),
             "sq", "udf.polars", lambda: wasm(m.sq, fallback="raise")(ps()), lambda: E.udf_for(m.sq)),
            ("map_batches", lambda: pl.DataFrame({"v": [3, None, 2]}).select(
                pl.col("v").map_batches(wasm(m.dbl), return_dtype=pl.Float64)).to_series(),
             lambda: pl.Series("v", [3.0, None, 2.0]).map_elements(m.dbl, return_dtype=pl.Float64), "dbl",
             "udf.polars", None, lambda: E.udf_for(m.dbl)),
        ]
    return [
        ("series_map", lambda: s().map(m.sq, engine=wasm), lambda: s().map(m.sq), "sq", "Series.map",
         lambda: s().map(m.sq, engine=st), lambda: E.udf_for(m.sq)),
        ("wrapper_series", lambda: wasm(m.dbl)(s()), lambda: s().map(m.dbl), "dbl", "udf.series",
         lambda: wasm(m.dbl, fallback="raise")(s()), lambda: E.udf_for(m.dbl)),
        ("pipe", lambda: s().pipe(wasm(m.dbl)), lambda: s().map(m.dbl), "dbl", "udf.series",
         lambda: s().pipe(wasm(m.dbl, fallback="raise")), lambda: E.udf_for(m.dbl)),
        ("apply_rows", lambda: df().apply(m.sq_row, axis=1, engine=wasm), lambda: df().apply(m.sq_row, axis=1),
         "sq_row", "engine.apply", lambda: df().apply(m.sq_row, axis=1, engine=st), lambda: E.udf_for(m.sq_row)),
        ("wrapper_frame", lambda: wasm(m.sq_row)(df()), lambda: df().apply(m.sq_row, axis=1), "sq_row",
         "engine.apply.rows", lambda: wasm(m.sq_row, fallback="raise")(df()), lambda: E.udf_for(m.sq_row)),
        ("apply_axis0", lambda: df().apply(m.sq, axis=0, engine=wasm), lambda: df().apply(m.sq, axis=0), "sq",
         "engine.apply", lambda: df().apply(m.sq, axis=0, engine=st), lambda: E.udf_for(m.sq)),
        ("apply_raw", lambda: df().apply(m.first, axis=1, raw=True, engine=wasm),
         lambda: df().apply(m.first, axis=1, raw=True), "first", "engine.apply",
         lambda: df().apply(m.first, axis=1, raw=True, engine=st), lambda: E.udf_for(m.first)),
    ]


PROTOCOL_IDS = ("series_map", "apply_rows", "apply_axis0", "apply_raw")  # pandas' engine protocol (3.0)
PANDAS_IDS = [i for i in ["series_map", "wrapper_series", "pipe", "apply_rows", "wrapper_frame", "apply_axis0",
                          "apply_raw"] if PANDAS_PROTOCOL or i not in PROTOCOL_IDS]


def _pandas_entries(m):
    """`_entries(m)` restricted to the entries the installed pandas has, in PANDAS_IDS order."""
    rows = dict((r[0], r) for r in _entries(m))
    return [rows[i] for i in PANDAS_IDS]
POLARS_IDS = ["wrapper_polars", "map_batches"]


def _same(got, want):
    """relprep3 (RCA_relprep3.md M2; Codex astra r2): THE shared exact judge over the route sweep's own projection
    (exact type, dtype, name, labels, every element's exact type, f64 bits and missing kind), never `==`:
    `assert_same_series` / `assert_frame_equal` / a `to_list()` compare pass `[0.0]` against `[-0.0]` and a NaN of
    either sign (the twins are RED in test_relprep3_route_sweep.py)."""
    assert same_result(got, want) == [], (got, want)


def check_routed(row, *, lib: str, version: str):
    """THE SPOT of one entry on an unsupported `version`: the default returns engine="python"'s exact result with
    ONE warning naming the reason, the installed version and the range; counted; no crossing. The strict twin
    raises `DataEngineVersionError` naming both, with no warning and no crossing."""
    rid, call, oracle, fn, entry, strict, udf = row
    rng = RANGE[lib]
    text = f"unsupported-{lib}-version {version}; supported {rng}"
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        got = call()
    fb = [str(x.message) for x in w if issubclass(x.category, WasmEngineFallbackWarning)]
    assert len(fb) == 1, (rid, fb)
    assert (f"`{fn}`" in fb[0] and f"entry `{entry}`" in fb[0] and f"reason `unsupported-{lib}-version`" in fb[0]
            and text in fb[0]), (rid, fb[0])
    _same(got, oracle())
    u = udf()
    assert u.batch_crossings == 0 and u.fallbacks >= 1 and u.last_fallback_reason == f"unsupported-{lib}-version", (
        rid, u.batch_crossings, u.fallbacks, u.last_fallback_reason)
    if strict is not None:
        with warnings.catch_warnings():
            warnings.simplefilter("error", WasmEngineFallbackWarning)  # strict: never the fallback
            with pytest.raises(DataEngineVersionError) as ei:
                strict()
        assert text in str(ei.value) and ei.value.reason == f"unsupported-{lib}-version", (rid, str(ei.value))
        # relprep3: exactly the gate's refusal (type, full message, args), raised from no handler (no `__context__`,
        # no `__cause__`), by the judge
        assert J.compare(J.observe_exception(E.version_refusal(lib, version)), J.observe_exception(ei.value)) == [], rid
        assert u.batch_crossings == 0, rid


def _spoof(monkeypatch, lib, version):
    mod = pd if lib == "pandas" else gate_import(lib)
    monkeypatch.setattr(mod, "__version__", version)


@pytest.mark.parametrize("version", ["3.1.1", "2.3.3", "2.1.4"])
@pytest.mark.parametrize("i", range(len(PANDAS_IDS)), ids=PANDAS_IDS)
def test_an_unsupported_pandas_is_routed_on_every_entry(engine_env, import_source, allow_fallback, monkeypatch, i,
                                                       version):
    m = _mod(import_source)
    _spoof(monkeypatch, "pandas", version)
    check_routed(_pandas_entries(m)[i], lib="pandas", version=version)


@pytest.mark.parametrize("i", range(len(PANDAS_IDS)), ids=PANDAS_IDS)
def test_an_unsupported_pyarrow_is_routed_on_every_pandas_entry(engine_env, import_source, allow_fallback, monkeypatch,
                                                               i):
    """pyarrow < 16 has no `ChunkedArray.__arrow_c_stream__` (the stream the engine reads a pyarrow-backed column
    through): where pandas has loaded it, every pandas entry is ROUTED (the default computes engine="python"'s result
    with the warning; strict raises `DataEngineVersionError`), never an Arrow import error from inside the read."""
    gate_import("pyarrow")
    m = _mod(import_source)
    _spoof(monkeypatch, "pyarrow", "15.0.2")
    check_routed(_pandas_entries(m)[i], lib="pyarrow", version="15.0.2")


def test_the_installed_pyarrow_has_the_stream_the_gate_requires():
    """The gate's floor is the feature: a supported pyarrow's ChunkedArray exports the Arrow C stream."""
    pa = gate_import("pyarrow")
    assert E.version_refusal("pyarrow", pa.__version__) is None, pa.__version__
    assert hasattr(pa.chunked_array([["a", None]]), "__arrow_c_stream__"), pa.__version__


def test_control_the_pyarrow_route_spot_is_red_when_its_row_is_ignored(engine_env, import_source, allow_fallback,
                                                                       monkeypatch):
    gate_import("pyarrow")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "pyarrow_gate_ignored")
    _spoof(monkeypatch, "pyarrow", "15.0.2")
    m = _mod(import_source)
    with pytest.raises(AssertionError):
        check_routed(_pandas_entries(m)[PANDAS_IDS.index("wrapper_series")], lib="pyarrow", version="15.0.2")


@pytest.mark.parametrize("i", range(len(POLARS_IDS)), ids=POLARS_IDS)
def test_an_unsupported_polars_is_routed_on_every_entry(engine_env, import_source, allow_fallback, monkeypatch, i):
    gate_import("polars")
    m = _mod(import_source)
    _spoof(monkeypatch, "polars", "1.19.0")
    check_routed(_entries(m, lib="polars")[i], lib="polars", version="1.19.0")


def _compiled(row):
    """Inside the range: the engine runs compiled (a crossing, no fallback, no warning) and equals the oracle."""
    rid, call, oracle, fn, entry, strict, udf = row
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        got = call()
    assert not [x for x in w if issubclass(x.category, WasmEngineFallbackWarning)], (rid, [str(x.message) for x in w])
    _same(got, oracle())
    u = udf()
    assert u.batch_crossings > 0 and u.fallbacks == 0, (rid, u.batch_crossings, u.fallbacks)


# the entries that run compiled on a supported version (axis=0 / raw=True are admission fallbacks on any version)
COMPILED_IDS = [i for i in ["series_map", "wrapper_series", "pipe", "apply_rows", "wrapper_frame"] if i in PANDAS_IDS]


@pytest.mark.parametrize("rid", COMPILED_IDS)
def test_the_installed_pandas_takes_its_own_arm(engine_env, import_source, allow_fallback, rid):
    """The REAL installed pandas (no spoof): 3.0.x and the 2.2.x floor run compiled (crossings > 0); 3.1.x (a bare
    `pip install pandas` today) and 2.3.x are routed. Run on every leg."""
    m = _mod(import_source)
    row = dict((r[0], r) for r in _entries(m))[rid]
    if E.version_refusal("pandas", pd.__version__) is None:
        _compiled(row)
    else:
        check_routed(row, lib="pandas", version=pd.__version__)


def test_the_installed_polars_takes_its_own_arm(engine_env, import_source, allow_fallback):
    pl = gate_import("polars")
    m = _mod(import_source)
    row = _entries(m, lib="polars")[0]
    if E.version_refusal("polars", pl.__version__) is None:
        _compiled(row)
    else:
        check_routed(row, lib="polars", version=pl.__version__)


# --------------------------------------------------------------------------------------------- paired controls
@pytest.mark.parametrize("fault", ["version_gate_ignored", "version_refusal_not_routed"])
def test_control_the_route_spot_is_red_under_each_mutant(engine_env, import_source, allow_fallback, monkeypatch, fault):
    """RED as required: under `version_gate_ignored` the call runs compiled on pandas "3.1.1" with no warning; under
    `version_refusal_not_routed` the default raises from inside the entry. THE SPOT fails on every pandas entry that
    reads the version (axis=0 / raw=True still fall back for their own admission reason under the first mutant, so
    the warning names the wrong reason: RED too)."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    _spoof(monkeypatch, "pandas", "3.1.1")
    for i, rid in enumerate(PANDAS_IDS):
        m = import_source(KERNELS, f"relprep1_mut_{fault}_{rid}")  # fresh kernels: nothing warned / counted yet
        with pytest.raises((AssertionError, DataEngineVersionError)):
            check_routed(_pandas_entries(m)[i], lib="pandas", version="3.1.1")


WRAPPER_IDS = ["wrapper_series", "pipe", "wrapper_frame"]  # the entries every supported pandas has


@pytest.mark.parametrize("rid", WRAPPER_IDS)
def test_the_floor_pandas_runs_compiled(engine_env, import_source, allow_fallback, monkeypatch, rid):
    """THE floor SPOT on any leg: pandas reporting the floor's 2.2.3 runs compiled on every wrapper entry (crossings > 0,
    no warning, the oracle's exact result). On the floor leg the version is the real one (no spoof needed)."""
    if E._ver(pd.__version__) != (2, 2):
        _spoof(monkeypatch, "pandas", "2.2.3")
    m = import_source(KERNELS, f"relprep1_floor_{rid}")
    _compiled(dict((r[0], r) for r in _entries(m))[rid])


def test_control_the_floor_spot_is_red_when_the_floor_range_is_dropped(engine_env, import_source, allow_fallback,
                                                                       monkeypatch):
    """RED as required: under `pandas_floor_unsupported` (the 2.2 range dropped from the gate) every wrapper entry on
    pandas 2.2.x is routed to CPython (a warning, no crossing), so THE floor SPOT fails on each."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "pandas_floor_unsupported")
    if E._ver(pd.__version__) != (2, 2):
        _spoof(monkeypatch, "pandas", "2.2.3")
    for rid in WRAPPER_IDS:
        m = import_source(KERNELS, f"relprep1_floor_mut_{rid}")
        with pytest.raises(AssertionError):
            _compiled(dict((r[0], r) for r in _entries(m))[rid])


def test_control_the_polars_route_spot_is_red_when_the_gate_is_ignored(engine_env, import_source, allow_fallback,
                                                                      monkeypatch):
    gate_import("polars")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "version_gate_ignored")
    _spoof(monkeypatch, "polars", "1.19.0")
    m = _mod(import_source)
    with pytest.raises(AssertionError):
        check_routed(_entries(m, lib="polars")[0], lib="polars", version="1.19.0")


# ------------------------------------------------------------------------ the declared range (pyproject extras)
_SPEC = re.compile(r"^(pandas|polars)((?:[<>=!]=?[0-9.*]+,?)+)(?:\s*;.*)?$")


def extras_problems(pyproject_text: str) -> list[str]:
    """The `pandas` / `polars` extras must declare exactly the engine's supported set (`engine.pip_spec`)."""
    extras = tomllib.loads(pyproject_text)["project"].get("optional-dependencies", {})
    want = {lib: set(E.pip_spec(lib).split(",")) for lib in ("pandas", "polars")}
    assert want["pandas"] == {">=2.2.0", "!=2.3.*", "<3.1"} and want["polars"] == {">=1.20.0"}
    problems = []
    for lib, spec in want.items():
        reqs = extras.get(lib)
        if not reqs or len(reqs) != 1:
            problems.append(f"extra `{lib}` missing or not one requirement: {reqs!r}")
            continue
        mt = _SPEC.match(reqs[0].replace(" ", "").replace(";", " ;", 1))
        got = set(mt.group(2).split(",")) if mt and mt.group(1) == lib else None
        if got != spec:
            problems.append(f"extra `{lib}` declares {reqs[0]!r}; the engine supports {sorted(spec)}")
    return problems


def test_the_extras_declare_the_engines_range():
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert extras_problems(text) == []
    # the [test] extra installs the same pandas range (the suite's oracle)
    assert "pandas>=3.0.0,<3.1; python_version >= '3.11'" in tomllib.loads(text)["project"]["optional-dependencies"]["test"]


def pyarrow_problems(pyproject_text: str) -> list[str]:
    """pyarrow's lower bound is the run-time gate's (`engine.PYARROW_RANGES`), named beside the `pandas` extra, and
    no extra REQUIRES pyarrow (installing it would change what pandas builds: pandas 3's default `str` storage)."""
    extras = tomllib.loads(pyproject_text)["project"].get("optional-dependencies", {})
    problems = [f"extra `{k}` requires pyarrow: {r!r}" for k, rs in extras.items() if k != "test" for r in rs
                if re.match(r"^\s*pyarrow\b", r)]
    sect = pyproject_text.index("\npandas = [")
    comment = pyproject_text[pyproject_text.rindex("\n\n", 0, sect) if "\n\n" in pyproject_text[:sect] else 0:sect]
    if f"pyarrow{E.pip_spec('pyarrow')}" not in comment.replace("\n# ", " "):
        problems.append(f"the comment above the `pandas` extra does not name pyarrow{E.pip_spec('pyarrow')}")
    return problems


def test_the_pyarrow_floor_is_the_runtime_gates_and_never_required():
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert pyarrow_problems(text) == []
    # controls: the named bound drifted from the gate, or an extra requiring pyarrow, is RED
    assert pyarrow_problems(text.replace("pyarrow>=16.0.0", "pyarrow>=15.0.0", 1)) != []
    assert pyarrow_problems(text.replace('polars = ["polars>=1.20.0"]', 'polars = ["polars>=1.20.0", "pyarrow>=16"]',
                                         1)) != []


@pytest.mark.parametrize("old,new", [("pandas>=2.2.0,!=2.3.*,<3.1;", "pandas>=2.2.0,!=2.3.*,<3.2;"),
                                     ("pandas>=2.2.0,!=2.3.*,<3.1;", "pandas>=2.2.0,!=2.3.*;"),
                                     ("pandas>=2.2.0,!=2.3.*,<3.1;", "pandas>=2.2.0,<3.1;"),
                                     ("pandas>=2.2.0,!=2.3.*,<3.1;", "pandas>=3.0.0,<3.1;"),
                                     ('polars = ["polars>=1.20.0"]', 'polars = ["polars>=1.19.0"]'),
                                     ('polars = ["polars>=1.20.0"]\n', "")],
                         ids=["pandas_cap_widened", "pandas_cap_dropped", "pandas_gap_dropped", "pandas_floor_dropped",
                              "polars_floor_lowered", "polars_extra_deleted"])
def test_control_a_drifted_extra_is_red(old, new):
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    sect = text.index("\npandas = [")
    head, tail = text[:sect], text[sect:]
    assert old in tail
    assert extras_problems(head + tail.replace(old, new, 1)) != []
