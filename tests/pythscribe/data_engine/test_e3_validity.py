"""The kernel-validity authority (`pythscribe._kernel_validity`): a cached decision is used only for the observation
it was made for, on every lane that keeps one.

SPOTs through the shipped path, each with its paired control (`PYTHSCRIBE_TEST_FAULT`):
  * a global AND the builtin of the same name rebound together after an admission (`validity_proof_reused`);
  * a `@wasm` kernel whose raw function is re-coded after both its server lane and the engine admitted it: the engine's
    CPython fallback calls the decorated function, and the decorated function itself, return CPython's value
    (`validity_never_checked`);
  * the function re-coded A -> B -> A while the first call derives its compile unit: no later call computes B
    (`source_reread_live`);
  * OQ2 (b): only a missing value the kernel RETURNS UNCHANGED (the same object) goes to the default fallback; a None
    produced from a NaN keeps its refusal (`provenance_input_only`);
  * a PATH compiler made executable (same bytes, same mtime) is found by the next call (`discovery_sig_no_mode`);
  * a `fork` child reuses the parent's records (never compiling what the parent compiled) and decides afresh on a
    change it makes itself; the parent is untouched (`validity_token_ignored`).
"""
from __future__ import annotations

import builtins
import math
import multiprocessing as mp
import os
import shutil
import warnings

import pytest

from conftest import gate_import

pd = gate_import("pandas")
try:
    import polars as pl
except ImportError:  # pragma: no cover
    pl = None

from m3_common import engine_apply_rows, engine_env, engine_map  # noqa: E402,F401
from pythscribe import _kernel_validity as KV  # noqa: E402
from pythscribe import wasm  # noqa: E402
from pythscribe.data import engine as E  # noqa: E402

POSIX = os.name != "nt"


def _quiet(fn):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return fn()


def _outcome(fn):
    try:
        v = _quiet(fn)
        return ("ok", v.tolist() if hasattr(v, "tolist") else v)
    except BaseException as e:  # noqa: BLE001
        return ("raise", type(e).__name__, getattr(e, "reason", None))


# ------------------------------------------------------------------------- a global and its builtin, rebound together
def _coordinated(import_source) -> list:
    m = import_source("def f(x: float) -> float:\n    return abs(x)\n", "kvabs")
    s = pd.Series([-1.0])
    warm = _outcome(lambda: engine_map(s, m.f, engine=wasm))
    r = (lambda v: 42.0)
    saved = builtins.abs
    builtins.abs = r
    m.f.__globals__["abs"] = r
    try:
        return [warm, _outcome(lambda: engine_map(s, m.f, engine=wasm)), s.map(m.f).tolist()]
    finally:
        builtins.abs = saved
        del m.f.__globals__["abs"]


def test_kv_coordinated_global_and_builtin(engine_env, import_source, allow_fallback):
    warm, got, want = _coordinated(import_source)
    assert warm == ("ok", [1.0]) and got == ("ok", want) == ("ok", [42.0])


def test_control_kv_coordinated_proof_reused_is_red(engine_env, import_source, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "validity_proof_reused")
    warm, got, want = _coordinated(import_source)
    assert warm == ("ok", [1.0]) and got == ("ok", [1.0]) != ("ok", want)  # the stale admission: RED


# ------------------------------------------------------------------- a decorated kernel re-coded after its admissions
DECO = '''from pythscribe import wasm


@wasm
def f(x: float) -> float:
    return x + 1.0


def replacement(x: float) -> float:
    return x + 2.0
'''


def _decorated(import_source) -> list:
    m = import_source(DECO, "kvdeco")
    f = m.f
    warm = [f(1.0), _outcome(lambda: wasm(f)(pd.Series([1.0])))]
    f.__wrapped__.__code__ = m.replacement.__code__
    out = [_outcome(lambda: wasm(f)(pd.Series([1.0]))), _outcome(lambda: f(1.0)),
           _outcome(lambda: engine_map(pd.Series([1.0]), f, engine=wasm))]
    return warm, out


def test_kv_decorated_recode_reaches_every_lane(engine_env, import_source, allow_fallback):
    warm, (engine, direct, smap) = _decorated(import_source)
    assert warm == [2.0, ("ok", [2.0])]
    assert engine == ("ok", [3.0]) and direct == ("ok", 3.0) and smap == ("ok", [3.0])


def test_control_kv_decorated_never_checked_is_red(engine_env, import_source, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "validity_never_checked")
    warm, (engine, direct, smap) = _decorated(import_source)
    assert warm == [2.0, ("ok", [2.0])]
    assert engine == ("ok", [2.0]) and direct == ("ok", 2.0)  # the stale server kernel, through the fallback: RED


def test_kv_decorated_run_server_refuses_a_recoded_kernel(engine_env, import_source):
    """`run_server` runs the lowered bytes BY REQUEST: on a re-coded raw function it raises instead of computing the
    old function; restored, it runs them again."""
    from pythscribe.decorators import ModeError, binding_of

    m = import_source(DECO, "kvdecos")
    b = binding_of(m.f)
    assert m.f(1.0) == 2.0 and b.mode == "server" and b.run_server(1.0) == 2.0
    code = m.f.__wrapped__.__code__
    m.f.__wrapped__.__code__ = m.replacement.__code__
    with pytest.raises(ModeError, match="changed after it was compiled"):
        b.run_server(1.0)
    m.f.__wrapped__.__code__ = code
    assert b.run_server(1.0) == 2.0


# ---------------------------------------------------------------------------- A -> B -> A during the source read
def _abba(import_source) -> tuple:
    a = import_source("def f(x: float) -> float:\n    return x + 1.0\n", "kva")
    b = import_source("def f(x: float) -> float:\n    return x + 2.0\n", "kvb")
    f, code_a, code_b = a.f, a.f.__code__, b.f.__code__
    orig = E.bound_unit  # the unit's one source read (`WasmUdf._unit`)
    state = {"done": False}

    def interleaved(*args, **kw):  # a second thread's two stores, scheduled inside the first call's source read
        if state["done"]:
            return orig(*args, **kw)
        state["done"] = True
        f.__code__ = code_b
        try:
            return orig(*args, **kw)
        finally:
            f.__code__ = code_a

    E.bound_unit = interleaved
    try:
        first = _outcome(lambda: engine_map(pd.Series([1.0]), f, engine=wasm))
    finally:
        E.bound_unit = orig
    return first, _outcome(lambda: engine_map(pd.Series([1.0]), f, engine=wasm)), pd.Series([1.0]).map(f).tolist()


def test_kv_source_is_the_observation_s(engine_env, import_source, allow_fallback):
    first, later, want = _abba(import_source)
    assert first[0] == "ok" and first[1] in ([2.0], [3.0]) and later == ("ok", want) == ("ok", [2.0])


def test_control_kv_source_reread_live_is_red(engine_env, import_source, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "source_reread_live")
    first, later, want = _abba(import_source)
    assert later == ("ok", [3.0]) != ("ok", want)  # source B published under observation A, for good: RED


# ------------------------------------------------------------------------------------- OQ2 (b): the value given
PROV = '''def none_from_nan(x: float) -> float:
    return None


def s_id(s: str) -> str:
    return s


def s_none(s: str) -> str:
    return None
'''


def _provenance(import_source) -> list:
    m = import_source(PROV, "kvprov")
    s = pd.Series(["a", None, "b"], dtype="str")
    return [_outcome(lambda: engine_map(pd.Series([float("nan")]), m.none_from_nan, engine=wasm)),
            _outcome(lambda: engine_map(s, m.s_id, engine=wasm)), [str(v) for v in s.map(m.s_id).tolist()],
            _outcome(lambda: engine_map(s, m.s_none, engine=wasm))]


def test_kv_only_the_value_given_falls_back(engine_env, import_source, allow_fallback):
    produced, given, want, none = _provenance(import_source)
    assert produced == ("raise", "WasmEngineRefusal", "output-unrepresentable")
    assert given[0] == "ok" and [str(v) for v in given[1]] == want
    assert none == ("raise", "WasmEngineRefusal", "output-unrepresentable")


def test_control_kv_provenance_input_only_is_red(engine_env, import_source, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "provenance_input_only")
    produced, *_ = _provenance(import_source)
    assert produced == ("ok", [None])  # a None PRODUCED from a nan routed to the fallback: RED


# ------------------------------------------------------------------------- a PATH compiler made executable
def _exec_permission(import_source, monkeypatch, tmp_path) -> tuple:
    import pythscribe.build as B

    m = import_source("def refused(x: float) -> float:\n    a = {'k': x}\n    return a['k'] + 1.0\n", "kvexec")
    real = os.environ["PYTHSCRIBE_PYTHS"]
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    shutil.copy2(real, a / "pyths")
    shutil.copy2(real, b / "pyths")
    os.chmod(a / "pyths", 0o644)
    st = os.stat(a / "pyths")
    monkeypatch.delenv(B.PYTHS_ENV)
    monkeypatch.setenv("PATH", f"{a}{os.pathsep}{b}{os.pathsep}{os.environ['PATH']}")
    empty = tmp_path / "none"
    empty.mkdir()
    monkeypatch.setattr(B, "_BUNDLED_DIR", empty)
    monkeypatch.setattr(B, "_REPO_ROOT", empty)
    monkeypatch.setattr(E, "_DISCOVERY", [None])
    _outcome(lambda: engine_map(pd.Series([1.0]), m.refused, engine=wasm))
    before = str(E._DISCOVERY[0][1])
    os.chmod(a / "pyths", 0o755)
    os.utime(a / "pyths", ns=(st.st_atime_ns, st.st_mtime_ns))
    _outcome(lambda: engine_map(pd.Series([1.0]), m.refused, engine=wasm))
    return before, str(E._DISCOVERY[0][1]), str(B.find_pyths()), str(a / "pyths")


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits")
def test_kv_path_compiler_made_executable_is_found(engine_env, import_source, monkeypatch, tmp_path, allow_fallback):
    before, after, answer, pa = _exec_permission(import_source, monkeypatch, tmp_path)
    assert before != pa and after == answer == pa


@pytest.mark.skipif(not POSIX, reason="POSIX execute bits")
def test_control_kv_discovery_sig_no_mode_is_red(engine_env, import_source, monkeypatch, tmp_path, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "discovery_sig_no_mode")
    before, after, answer, pa = _exec_permission(import_source, monkeypatch, tmp_path)
    assert answer == pa and after == before != pa  # the old compiler kept: RED


# ------------------------------------------------------------------------------------------------ fork
FORKK = '''def f(x: float) -> float:
    return x * 2.0 + 1.0


def refused_body(x: float) -> float:
    a = {"k": x}
    return a["k"] * 3.0
'''


def _fork_child(q):
    f, alt = _FORK_FN
    u = E.udf_for(f)
    held = u._verdicts.peek()
    c0 = u.compiles
    same = engine_map(pd.Series([1.0, 2.0]), f, engine=wasm).tolist()
    reused = u._verdicts.peek() is held
    f.__code__ = alt.__code__  # a change made in the child: the child's next observation decides afresh
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        changed = engine_map(pd.Series([1.0, 2.0]), f, engine=wasm).tolist()
    q.put((held is not None, reused, u.compiles - c0, same, changed))


_FORK_FN: list = []


def _fork_problems(import_source) -> list:
    m = import_source(FORKK, "kvfork")
    _FORK_FN[:] = [m.f, m.refused_body]
    parent = engine_map(pd.Series([1.0, 2.0]), m.f, engine=wasm).tolist()
    ctx = mp.get_context("fork")
    q = ctx.Queue()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        p = ctx.Process(target=_fork_child, args=(q,))
        p.start()
    p.join(120)
    if p.is_alive():
        p.kill()
        return ["the child hung"]
    held, reused, compiled, same, changed = q.get(timeout=10)
    probs = []
    if not held:
        probs.append("vacuous: the child inherited no record")
    if not reused or compiled:
        probs.append(f"the child did not reuse the parent's record (compiled {compiled})")
    if parent != [3.0, 5.0] or same != [3.0, 5.0]:
        probs.append(f"values: parent {parent}, child {same}")
    if changed != [3.0, 6.0]:
        probs.append(f"the child's own change: {changed}, CPython [3.0, 6.0]")
    if engine_map(pd.Series([1.0, 2.0]), m.f, engine=wasm).tolist() != [3.0, 5.0]:
        probs.append("the parent saw the child's change")
    return probs


@pytest.mark.skipif(not hasattr(os, "fork"), reason="fork")
def test_kv_fork_child_reuses_records_and_sees_its_own_changes(engine_env, import_source, allow_fallback):
    assert _fork_problems(import_source) == []


@pytest.mark.skipif(not hasattr(os, "fork"), reason="fork")
def test_control_kv_fork_token_ignored_is_red(engine_env, import_source, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "validity_token_ignored")
    assert _fork_problems(import_source) == ["the child's own change: [3.0, 5.0], CPython [3.0, 6.0]"]


# ------------------------------------------------------------- a function wrapped by another decorator
WRAPS = '''import functools


def deco(fn):
    @functools.wraps(fn)
    def inner(*a, **k):
        return fn(*a, **k)
    return inner


@deco
def f(x: float, c: float = 1.0) -> float:
    return x + c
'''


def test_kv_a_wraps_decorated_function_falls_back(engine_env, import_source, allow_fallback):
    """The call's constants are bound by the signature `inspect.signature` reports (it follows `__wrapped__`), so a
    function wrapped by another decorator reaches the compile unit's own refusal and falls back, as before."""
    m = import_source(WRAPS, "kvwraps")
    got = _outcome(lambda: engine_map(pd.Series([1.0, 2.5]), m.f, engine=wasm))
    assert got == ("ok", [2.0, 3.5]) and E.udf_for(m.f).last_fallback_reason == "kernel-not-compilable"


# ------------------------------------------------------------------------------------- the observation itself
def test_kv_observation_covers_code_defaults_kwdefaults_cells():
    def make(c):
        def g(x, k=1.0, *, z=2.0):
            return x + c + k + z
        return g

    g = make(1.0)
    o = KV.observe(g)
    assert KV.same(o, KV.observe(g))
    changes = [lambda: setattr(g, "__defaults__", (3.0,)), lambda: setattr(g, "__kwdefaults__", {"z": 4.0}),
               lambda: setattr(g.__closure__[0], "cell_contents", 9.0),
               lambda: setattr(g, "__code__", g.__code__.replace())]
    for ch in changes:
        ch()
        assert not KV.same(o, KV.observe(g))
        o = KV.observe(g)
    assert KV.observe(len) == (len,) and KV.code_of(KV.observe(len)) is None


def test_kv_observation_edge_arms():
    """An empty closure cell is observed as a marker (not skipped); an inner map whose inner object is not a function
    is observed as itself; a non-function is observed as itself."""
    def outer():
        def g(x):
            return y + x  # noqa: F821 -- `y` is assigned after g is made: an empty cell until then
        o = KV.observe(g)
        y = 1.0  # noqa: F841
        return g, o

    g, o = outer()
    assert len(o) == 6 and o[5] is KV._EMPTY_CELL and not KV.same(o, KV.observe(g))
    holder = object()
    o2 = KV.observe(g, lambda s: (holder, len))
    assert KV.inner_of(o2) == (holder, (len,))
    assert KV.inner_of(KV.observe(g)) == (None, ()) and KV.holds(None, g) is False
    assert KV.cells_of(KV.observe(len)) == ()


def test_kv_kernels_view_lists_and_forgets_the_record_s_modules(engine_env, import_source):
    m = import_source("def f(x: float) -> float:\n    return x * 2.0\n", "kvview")
    u = E.udf_for(m.f)
    assert engine_map(pd.Series([1.0]), m.f, engine=wasm).tolist() == [2.0]
    assert len(u._kernels) == 1 and u._kernels.keys() == [("float",)]
    u._kernels.clear()
    assert len(u._kernels) == 0
    c0 = u.compiles
    assert engine_map(pd.Series([1.0]), m.f, engine=wasm).tolist() == [2.0]
    assert len(u._kernels) == 1 and u.compiles >= c0


# ------------------------------------------------------------- OQ2 (b), generated: (storage x kernel x entry)
PROVK = '''
def f_id(x: float) -> float:
    return x


def f_none(x: float) -> float:
    return None


def i_id(x: int) -> int:
    return x


def i_none(x: int) -> int:
    return None


def s_id(s: str) -> str:
    return s


def s_none(s: str) -> str:
    return None


def r_id(r) -> float:
    return r["a"]


def r_none(r) -> float:
    a = r["a"]
    return None


def rs_id(r) -> str:
    return r["a"]


def rs_none(r) -> str:
    a = r["a"]
    return None
'''
NAN = float("nan")
# (entry, storage, build, kernel, the first row's given value IS what the kernel returns?) -- the missing row first.
# For a NaN the kernel is run on a fresh copy (a NaN constant it names itself is not the value given); for the None /
# pd.NA singletons the identity is the rule, and the column's result is then CPython's for every row
PROV_ROWS = [
    ("map", "float64 nan", lambda: pd.Series([NAN, 1.5]), "f_id", True),
    ("map", "float64 nan", lambda: pd.Series([NAN, 1.5]), "f_none", False),
    ("map", "object None", lambda: pd.Series([None, 1.5], dtype=object), "f_id", True),
    ("map", "object None", lambda: pd.Series([None, 1.5], dtype=object), "f_none", True),  # (the None singleton)
    ("map", "Float64 NA", lambda: pd.Series([None, 1.5], dtype="Float64"), "f_id", True),
    ("map", "Float64 NA", lambda: pd.Series([None, 1.5], dtype="Float64"), "f_none", False),
    ("map", "Int64 NA", lambda: pd.Series([None, 1], dtype="Int64"), "i_id", True),
    ("map", "Int64 NA", lambda: pd.Series([None, 1], dtype="Int64"), "i_none", False),
    ("map", "str nan", lambda: pd.Series([None, "a"], dtype="str"), "s_id", True),
    ("map", "str nan", lambda: pd.Series([None, "a"], dtype="str"), "s_none", False),
    ("map", "string[pyarrow] NA", lambda: pd.Series([None, "a"], dtype="string[pyarrow]"), "s_id", True),
    ("map", "string[pyarrow] NA", lambda: pd.Series([None, "a"], dtype="string[pyarrow]"), "s_none", False),
    ("rows", "object None", lambda: pd.DataFrame({"a": pd.Series([None, 1.5], dtype=object)}), "r_id", True),
    ("rows", "float64 nan", lambda: pd.DataFrame({"a": [NAN, 1.5]}), "r_id", True),
    ("rows", "float64 nan", lambda: pd.DataFrame({"a": [NAN, 1.5]}), "r_none", False),
    ("rows", "str nan", lambda: pd.DataFrame({"a": pd.Series([None, "a"], dtype="str")}), "rs_id", True),
    ("rows", "str nan", lambda: pd.DataFrame({"a": pd.Series([None, "a"], dtype="str")}), "rs_none", False),
    ("map", "object math.nan", lambda: pd.Series([math.nan, "a"], dtype=object), "s_id", True),
    ("map", "object math.nan", lambda: pd.Series([math.nan, "a"], dtype=object), "s_none", False),
    ("rows", "object math.nan", lambda: pd.DataFrame({"a": pd.Series([math.nan, "a"], dtype=object)}), "rs_id", True),
    ("rows", "object math.nan", lambda: pd.DataFrame({"a": pd.Series([math.nan, "a"], dtype=object)}), "rs_none",
     False),
    ("polars", "Float64 null", lambda: pl.Series("x", [None, 1.5], dtype=pl.Float64), "f_id", True),
    ("polars", "Int64 null", lambda: pl.Series("x", [None, 1], dtype=pl.Int64), "i_none", True),  # (None given)
    ("polars", "String null", lambda: pl.Series("x", [None, "a"], dtype=pl.String), "s_id", True),
]


def _prov_problem(import_source, entry, storage, build, kname, given) -> str | None:
    m = import_source(PROVK, "kvprovgen")
    f = getattr(m, kname)
    if entry == "map":
        eng = _outcome(lambda: engine_map(build(), f, engine=wasm))
        py = _outcome(lambda: build().map(f))
    elif entry == "rows":
        eng = _outcome(lambda: engine_apply_rows(build(), f, engine=wasm))
        py = _outcome(lambda: build().apply(f, axis=1))
    else:
        eng = _outcome(lambda: wasm(f, skip_nulls=False)(build()))
        py = _outcome(lambda: build().map_elements(f, skip_nulls=False))
    if eng[0] == "ok":
        if py[0] != "ok" or [str(v) for v in eng[1]] != [str(v) for v in py[1]]:
            return f"WRONG {eng} vs engine=python {py}"
        u = E.udf_for(f) if entry != "polars" else wasm(f, skip_nulls=False)
        if not given and u.last_fallback_reason == "output-unrepresentable":
            return f"a produced missing value routed to the fallback: {eng}"
        return None
    if eng[2] != "output-unrepresentable":
        return f"unexpected refusal {eng}"
    if given:
        # (identity cannot be established for a numeric row's field: pandas boxes a new scalar per access)
        return None if (entry, storage) == ("rows", "float64 nan") else f"the given value refused: {eng}"
    return None


if pl is not None:
    PROV_IDS = [f"{e}-{s}-{k}" for e, s, _, k, _ in PROV_ROWS]
else:  # pragma: no cover
    PROV_ROWS, PROV_IDS = [r for r in PROV_ROWS if r[0] != "polars"], None


@pytest.mark.parametrize("entry,storage,build,kname,given", PROV_ROWS, ids=PROV_IDS)
def test_kv_provenance_generated(entry, storage, build, kname, given, engine_env, import_source, allow_fallback):
    assert _prov_problem(import_source, entry, storage, build, kname, given) is None


@pytest.mark.parametrize("entry,storage,build,kname,given", [r for r in PROV_ROWS if not r[4]])
def test_control_kv_provenance_generated_input_only_is_red(entry, storage, build, kname, given, engine_env,
                                                           import_source, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "provenance_input_only")
    p = _prov_problem(import_source, entry, storage, build, kname, given)
    assert p is not None and "routed" in p, p


# ---------------------------------------------- the fallback's result stands; a committed row keeps its refusal
FBK = """def f(x: float) -> float:
    return None


def g(x: float) -> float:
    if x > 1.0:
        return None
    return x
"""


def _stands(import_source) -> tuple:
    """The example: `return None` over [None, 1.5] (object). Row 0 was handed None and returned it: the call falls
    back, and CPython's result answers row 1 too (a None it produced at a non-missing input)."""
    m = import_source(FBK, "kvstands")
    s = pd.Series([None, 1.5], dtype=object)
    return _outcome(lambda: engine_map(s, m.f, engine=wasm)), s.map(m.f).tolist(), E.udf_for(m.f).last_fallback_reason


def _committed(import_source) -> tuple:
    """A missing value PRODUCED at a non-missing input on a row the engine computes, no earlier trigger: [0.5, 2.0]
    under `g` (row 1: 2.0 -> None)."""
    m = import_source(FBK, "kvcommit")
    return _outcome(lambda: engine_map(pd.Series([0.5, 2.0]), m.g, engine=wasm)), E.udf_for(m.g).fallbacks


def test_kv_fallback_result_stands_for_the_column(engine_env, import_source, allow_fallback):
    got, want, reason = _stands(import_source)
    assert want == [None, None] and got == ("ok", want) and reason == "output-unrepresentable"


def test_control_kv_fallback_result_stands_not_routed_is_red(engine_env, import_source, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "missing_returned_not_routed")
    got, want, _ = _stands(import_source)
    assert got == ("raise", "WasmEngineRefusal", "output-unrepresentable")  # RED: the routed column raises


def test_kv_committed_row_produced_missing_raises(engine_env, import_source, allow_fallback):
    got, fallbacks = _committed(import_source)
    assert got == ("raise", "WasmEngineRefusal", "output-unrepresentable") and fallbacks == 0  # as on main


def test_control_kv_committed_row_routed_is_red(engine_env, import_source, monkeypatch, allow_fallback):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "missing_provenance_ignored")
    got, fallbacks = _committed(import_source)
    assert got[0] == "ok" and str(got[1]) == "[0.5, nan]" and fallbacks == 1  # RED: a committed row went to CPython


# ------------------------------------------------------------- generated rows for every observed input
def _plain_function_rows(m, f, change) -> None:
    u = E.udf_for(f)
    o = KV.observe(f)
    assert engine_map(pd.Series([1.0]), f, engine=wasm).tolist() == pd.Series([1.0]).map(f).tolist()
    r0 = u._verdicts.peek()
    change()
    assert not KV.same(o, KV.observe(f))
    assert engine_map(pd.Series([1.0]), f, engine=wasm).tolist() == pd.Series([1.0]).map(f).tolist()
    assert u._verdicts.peek() is not r0 and KV.same(u._verdicts.peek().obs, E._observe(f))


def test_kv_observation_of_a_plain_function_covers_defaults(engine_env, import_source):
    """A function without a closure: replacing its defaults is a new observation; the engine takes a new record."""
    m = import_source("def f(x: float, c: float = 1.0) -> float:\n    return x + c\n", "kvdefs")
    _plain_function_rows(m, m.f, lambda: setattr(m.f, "__defaults__", (2.0,)))


def test_kv_observation_of_a_plain_function_covers_kwdefaults(engine_env, import_source, allow_fallback):
    """... and its keyword defaults (a keyword-only parameter is not modelled: the call falls back, from a record of
    the CURRENT observation)."""
    m = import_source("def f(x: float, *, k: float = 0.0) -> float:\n    return x + k\n", "kvkwdefs")
    _plain_function_rows(m, m.f, lambda: setattr(m.f, "__kwdefaults__", {"k": 3.0}))


TWO_KERNELS = '''from pythscribe import wasm


@wasm
def dk(x: float) -> float:
    return x * 2.0


@wasm
def dk2(x: float) -> float:
    return x * 3.0
'''


def test_kv_a_wrapper_carrying_another_binding_compiles_what_it_calls(engine_env, import_source, allow_fallback):
    """A decorated kernel's wrapper whose `__pythscribe__` attribute is replaced by another kernel's binding still
    calls the binding in its own closure: the engine must compile THAT one (the observed cell), never the attribute."""
    m = import_source(TWO_KERNELS, "kvtwo")
    m.dk.__pythscribe__ = m.dk2.__pythscribe__
    s = pd.Series([1.0, 2.0])
    assert _outcome(lambda: engine_map(s, m.dk, engine=wasm)) == ("ok", s.map(m.dk).tolist()) == ("ok", [2.0, 4.0])


INTERLEAVE = '''def abs(v):
    return 99.0


def a(x: float, c: float = 1.0) -> float:
    return x + c


def b(x: float, c: float = 1.0) -> float:
    return abs(x) + c
'''


def test_kv_one_observation_from_gate_to_module(engine_env, import_source, monkeypatch, allow_fallback):
    """A second thread re-codes the function to a SHADOWED body right after this call's binding gate passed: the call
    still runs what it observed (A), and the next call runs CPython's B (the shadow refuses its kernel). A module
    derived from a second observation would run B unchecked: the builtin `abs`, which neither state computes."""
    m = import_source(INTERLEAVE, "kvgate")
    f, code_a, code_b = m.a, m.a.__code__, m.b.__code__
    orig = E.WasmUdf._shadow_gate
    done = []

    def gate_then_swap(self, *a, **k):
        r = orig(self, *a, **k)
        if not done and not k.get("pickling"):
            done.append(1)
            f.__code__ = code_b
        return r

    monkeypatch.setattr(E.WasmUdf, "_shadow_gate", gate_then_swap)
    s = pd.Series([-2.0])
    first = _outcome(lambda: engine_map(s, f, engine=wasm))
    later = _outcome(lambda: engine_map(s, f, engine=wasm))
    f.__code__ = code_a
    assert first in (("ok", [-1.0]), ("ok", [100.0])) and later == ("ok", [100.0]), (first, later)


def test_kv_one_observation_from_constants_to_module(engine_env, import_source, monkeypatch, allow_fallback):
    """A second thread stores a new code object and then new defaults right after this call observed the function:
    the call's constants and module both come from the observation (A with its default), never A's module with B's
    default -- a state that never existed."""
    m = import_source(INTERLEAVE.replace("return abs(x) + c", "return x * 10.0 + c").replace(
        "def b(x: float, c: float = 1.0)", "def b(x: float, c: float = 7.0)"), "kvconst")
    f, code_a, code_b, defaults_b = m.a, m.a.__code__, m.b.__code__, m.b.__defaults__
    orig = E.WasmUdf._current
    done = []

    def observe_then_swap(self):
        r = orig(self)
        if not done:
            done.append(1)
            f.__code__ = code_b
            f.__defaults__ = defaults_b
        return r

    monkeypatch.setattr(E.WasmUdf, "_current", observe_then_swap)
    s = pd.Series([1.0])
    first = _outcome(lambda: engine_map(s, f, engine=wasm))
    assert first in (("ok", [2.0]), ("ok", [17.0])), first  # A(1, 1.0) or B(1, 7.0); never A(1, 7.0) = 8.0


# ------------------------------------------- the provenance hook at its boundary: element kind x function behaviour
# `_returned_given(g, col)` decides for ANY callable the engine's fallback would run (the raw function); a compiled
# kernel reaches it only with the outcomes the lowering can produce, so the decision itself is generated here over
# every element an engine column hands (`row_value`) and every way the function can answer. Routed (True) only when
# the element is a float NaN and the function returns the very object it was handed.
_SHARED_NAN = math.nan
HOOK_ELEMENTS = {"None": lambda: None, "pd.NA": lambda: pd.NA, "shared nan (math.nan)": lambda: _SHARED_NAN,
                 "fresh nan": lambda: float("nan"), "-nan": lambda: -float("nan"), "1.0": lambda: 1.0,
                 "'a'": lambda: "a"}


def _raises(x):
    raise ValueError("no value")


HOOK_FUNCTIONS = {"returns its argument": lambda x: x, "returns None": lambda x: None,
                  "returns math.nan": lambda x: _SHARED_NAN, "returns a new nan": lambda x: float("nan"),
                  "returns pd.NA": lambda x: pd.NA, "raises": _raises}


def _in_call(u=None):
    """A call of `u` is open: the engine runs the Python body only inside one."""
    return E._Run(u or E.udf_for(_raises), "udf.series")


HOOK_CELLS = [(e, g) for e in HOOK_ELEMENTS for g in HOOK_FUNCTIONS]


@pytest.mark.parametrize("element,behaviour", HOOK_CELLS)
def test_kv_provenance_hook_generated(element, behaviour, monkeypatch):
    x = HOOK_ELEMENTS[element]()
    monkeypatch.setattr(E, "row_value", lambda col, row: x)
    with _in_call():
        got = E._returned_given(HOOK_FUNCTIONS[behaviour], None)(0)
    # (a NaN: only its own fresh copy returned; a singleton: the object itself, whichever expression named it)
    want = ((behaviour == "returns its argument" and type(x) is float and x != x)
            or (x is None and behaviour in ("returns its argument", "returns None"))
            or (x is pd.NA and behaviour in ("returns its argument", "returns pd.NA")))
    assert got is want, (element, behaviour, got)


@pytest.mark.parametrize("element", ["shared nan (math.nan)", "fresh nan", "-nan"])
def test_control_kv_provenance_hook_stored_identity_is_red(element, monkeypatch):
    """The stored NaN's own identity: a function returning that shared constant (`math.nan`) is taken to return the
    value it was given (RED on the shared element)."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "provenance_stored_identity")
    x = _SHARED_NAN if element.startswith("shared") else HOOK_ELEMENTS[element]()
    monkeypatch.setattr(E, "row_value", lambda col, row: x)
    with _in_call():
        got = E._returned_given(HOOK_FUNCTIONS["returns math.nan"], None)(0)
    assert got is (x is _SHARED_NAN)


ROWK = '''import math


def r_arg(r) -> str:
    return r["a"]


def r_shared(r) -> str:
    return math.nan


def r_none(r) -> str:
    return None


def r_raise(r) -> str:
    raise KeyError("no value")
'''


@pytest.mark.parametrize("kname,stored,want", [("r_arg", "math.nan", True), ("r_shared", "math.nan", False),
                                               ("r_none", "math.nan", False), ("r_arg", "None", True),
                                               ("r_shared", "None", False), ("r_none", "None", True),
                                               ("r_raise", "math.nan", False), ("r_raise", "None", False)])
@pytest.mark.parametrize("fields", [["a"], ["zz", "a"]])  # (a projected field the row does not hold is skipped)
def test_kv_provenance_row_hook_generated(kname, stored, want, fields, import_source):
    """K2: an object field holding the SHARED `math.nan` (or None): only the function returning its own field's
    object is routed (a shared NaN constant returned without being handed it is not)."""
    m = import_source(ROWK, "kvrowhook")
    df = pd.DataFrame({"a": pd.Series([math.nan if stored == "math.nan" else None, "b"], dtype=object)})
    u = E.udf_for(getattr(m, kname))
    with _in_call(u):
        got = E._returned_given_row(u, df, (), {}, fields)(0)
    assert got is want, (kname, stored, got)
