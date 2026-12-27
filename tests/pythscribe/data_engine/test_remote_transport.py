"""The remote-worker transport (`pythscribe.data.remote`) through the PyFlink adapters, in-process: every UDF crosses a
real pickle round trip (cloudpickle, as PyFlink ships a UDF) and is called as a worker calls it.

Cells (generated from the contract's axes, each against the plain function on this interpreter):
* binding: decorated defs (an entry-like decorator), a decorated body naming itself; a driver/worker module mismatch
  (the worker's module differs), the worker without its file (the driver's text verified against the worker's code
  object, admitted or refused);
* fallback: by-value callables reading module globals / `globals()` / a closure / a mutable global, repeated over
  bundles, each bundle's own counters and warnings;
* arguments: multi-column bodies x dtypes x arities (vectorised and scalar forms);
* every refusal path on the worker (binding, kind, arity, compile, module shadow, missing result) x {default fallback:
  the exact CPython result, `fallback="raise"`: the refusal};
* cache: two functions of one name, two deserialisations on one worker with different options.

Paired controls (test faults; each turns its cells RED): `remote_decorator_refused`, `remote_callable_rebuilt`,
`remote_driver_text_trusted`, `remote_shipped_text_ignored`, `remote_oracle_drops_args`, `remote_cache_unkeyed`,
`remote_udf_reused`, `remote_refusal_recompiled`; the kernel-validity controls are in
`test_remote_validity.py`."""
from __future__ import annotations

import importlib
import linecache
import math
import os
import pickle
import sys
import textwrap
import warnings

import pytest

from conftest import gate_import

pd = gate_import("pandas")
cloudpickle = gate_import("cloudpickle")

import flink_kernels as K  # noqa: E402
import remote_kernels as RK  # noqa: E402
import remote_shadow_kernels as SK  # noqa: E402
from m3_common import engine_env  # noqa: E402,F401
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.data import flink  # noqa: E402
from pythscribe.data import remote as R  # noqa: E402
from _sealed_patch import class_patch as _class_patch  # noqa: E402

NAN = float("nan")
FORMS = {"general": flink.scalar_adapter, "pandas": flink.vectorized_adapter}


def key(v):
    if v is None:
        return ("None",)
    if isinstance(v, float):
        return ("float", repr(v), math.copysign(1.0, v))
    return (type(v).__name__, repr(v))


def outcome(fn):
    try:
        r = fn()
    except Exception as e:  # noqa: BLE001 -- the exception IS the observable
        return ("raise", type(e).__name__, str(e))
    if isinstance(r, pd.Series):
        return ("series", tuple(key(v) for v in r.tolist()))
    return ("value", key(r))


def fresh():
    with E._UDFS_LOCK:
        E._UDFS.clear()
    R.clear_cache()


@pytest.fixture
def env(engine_env, allow_fallback):
    fresh()
    yield
    fresh()


def ship(adapter, by_value=()):
    """The adapter as a worker receives it: cloudpickle (PyFlink's pickler), optionally with modules pickled BY VALUE
    (a cluster whose workers do not have them)."""
    for m in by_value:
        cloudpickle.register_pickle_by_value(m)
    try:
        blob = cloudpickle.dumps(adapter)
    finally:
        for m in by_value:
            cloudpickle.unregister_pickle_by_value(m)
    return pickle.loads(blob)


def call(a, form, rows):
    """One bundle: the scalar form per row, the vectorised form on one Series per column."""
    if form == "general":
        return [a(*r) for r in rows]
    cols = list(zip(*rows))
    return a(*[pd.Series(list(c)) for c in cols]).tolist()


def plain(f, form, rows):
    if form == "general":
        return [f(*r) for r in rows]
    cols = list(zip(*rows))
    if len(cols) == 1:
        return pd.Series(list(cols[0])).map(f).tolist()
    return [f(*r) for r in zip(*[pd.Series(list(c)).tolist() for c in cols])]


# ------------------------------------------------------------------------------------------- B1: decorated defs
DECORATED = [(RK.deco_poly, [(0.5,), (-0.0,), (3.25,), (NAN,), (1e300,)]), (RK.deco_twice, [(0,), (7,), (-3,), (2 ** 40,)])]


def decorated_cells():
    out = []
    for f, rows in DECORATED:
        for form, make in FORMS.items():
            a = ship(make(f, fallback="raise"))
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", E._errors().WasmGranularityWarning)
                got = outcome(lambda: call(a, form, rows))
            out.append(((f.__name__, form), outcome(lambda: plain(f, form, rows)), got, a.stats.compiled_rows))
    return out


def test_decorated_def_compiles_through_the_transport(env):
    """The decorated `def` is bound on the worker (the decorator does not change its code) and runs compiled."""
    cells = decorated_cells()
    assert all(o == g and n > 0 for _, o, g, n in cells), cells
    assert len(cells) == 4 and RK._tag.seen.count("deco_poly") == 1


def test_decorated_def_naming_itself_is_refused_and_exact(env):
    a = ship(flink.scalar_adapter(RK.deco_self))
    with pytest.warns(Warning, match=r"names itself.*kernel-not-compilable|kernel-not-compilable"):
        assert a(3) == RK.deco_self(3)
    assert a.stats.compiled_rows == 0 and a.udf.last_fallback_reason == "kernel-not-compilable"
    with pytest.raises(E._errors().WasmEngineRefusal, match="names itself"):
        ship(flink.scalar_adapter(RK.deco_self, fallback="raise"))(3)


def test_control_decorator_refused_is_red(env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "remote_decorator_refused")
    for f, rows in DECORATED:  # the default mode (strict mode would raise the refusal under the mutant)
        a = ship(flink.vectorized_adapter(f))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            a(pd.Series([r[0] for r in rows]))
        assert a.stats.compiled_rows == 0  # RED: the decorated def never compiles


def test_decorated_public_syntax_with_pyflink(env, tmp_path, monkeypatch):
    """The exact public syntax `@flink.udf(result_type=..., func_type=...)` (PyFlink needed: the Flink leg)."""
    pytest.importorskip("pyflink")
    (tmp_path / "pubdeco.py").write_text(textwrap.dedent('''
        from pyflink.table import DataTypes
        from pythscribe.data import flink

        @flink.udf(result_type=DataTypes.DOUBLE(), func_type="pandas", fallback="raise")
        def payoff(x: float) -> float:
            return (x - 1.0) * (x - 1.0) * 0.5

        @flink.udf(result_type=DataTypes.BIGINT(), fallback="raise", input_types=[DataTypes.BIGINT()],
                   deterministic=True)
        def bump(x: int) -> int:
            return x * 3 - 1
    '''), encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    mod = importlib.import_module("pubdeco")
    v = ship(mod.payoff._func)
    s = pd.Series([0.5, 2.0, -0.0, 7.25])
    assert [key(x) for x in v(s)] == [key((x - 1.0) * (x - 1.0) * 0.5) for x in s] and v.stats.compiled_rows == 4
    g = ship(mod.bump._func)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", E._errors().WasmGranularityWarning)
        assert [g(x) for x in (0, 5, -9)] == [-1, 14, -28] and g.stats.compiled_rows == 3


# ------------------------------------------------------------------- B2: the transported callable is the oracle
def _fallback_fns():
    return {"gdep": RK.gdep, "gget": RK.gget, "counted": RK.counted, "closure": RK.make_adder(7),
            "lambda": (lambda x: x + RK.OFFSET)}


ROWS = {"gdep": [(1,), (-5,), (2 ** 40,)], "gget": [(1,), (0,)], "counted": [(1.5,), (-0.0,)], "closure": [(1,), (9,)],
        "lambda": [(1,), (2,)]}


def fallback_cells(bundles=3):
    """(cell, plain, got per bundle, per-bundle (compiled, fallback) deltas, per-bundle warning counts). The plain
    UDF is the same function shipped the SAME way (cloudpickle by reference, or by value as on a cluster whose workers
    lack the module: then only the globals the code names travel, so `globals().get("OFFSET")` is absent on the worker
    for the plain UDF too)."""
    out = []
    for mode, by_value in (("by-reference", ()), ("by-value", (RK,))):
        for name, f in _fallback_fns().items():
            for form, make in FORMS.items():
                a = ship(make(f), by_value=by_value)
                pf = ship(f, by_value=by_value)
                want = outcome(lambda: plain(pf, form, ROWS[name]))
                gots, deltas, warns = [], [], []
                for _ in range(bundles):
                    before = (a.stats.compiled_rows, a.stats.fallback_calls)
                    with warnings.catch_warnings(record=True) as w:
                        warnings.simplefilter("always")
                        gots.append(outcome(lambda: call(a, form, ROWS[name])))
                    deltas.append((a.stats.compiled_rows - before[0], a.stats.fallback_calls - before[1]))
                    warns.append(sum(1 for x in w if "CPython oracle" in str(x.message)))
                out.append(((name, form, mode), want, gots, deltas, warns))
    return out


def test_worker_fallback_is_the_transported_callable(env):
    RK.CALLS.clear()
    cells = fallback_cells()
    bad = [c for c in cells if any(g != c[1] for g in c[2])]
    assert not bad, bad
    for (name, form, _), _, _, deltas, warns in cells:
        n = len(ROWS[name]) if form == "general" else 1
        assert deltas == [(0, n)] * 3, (name, form, deltas)  # every bundle falls back, none compiles
        assert warns == [1, 0, 0], (name, form, warns)  # once per (deserialised UDF, reason)
    # by reference, the module's own list: the adapters' 3 bundles x (2 scalar rows + 2 Series rows) = 12, plus the
    # by-reference plain oracle's 2 + 2 = 4; by value, each worker copy appends to its own list, never this one
    assert len(RK.CALLS) == 16, RK.CALLS
    assert {c[1] for c in cells if c[0][0] == "gget"} == {("value", ("list", "[8, 7]")), ("value", ("list", "[1, 0]"))}


def test_control_callable_rebuilt_is_red(env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "remote_callable_rebuilt")
    cells = fallback_cells(bundles=1)
    bad = [c for c in cells if c[2][0] != c[1]]
    assert {c[0][0] for c in bad} >= {"gdep", "gget"}, cells  # RED: NameError / `x + 0` instead of `x + 7`


# --------------------------------------------------------------- S-B2: the text is bound to the worker's callable
def _two_modules(tmp_path, worker_body: str, keep_worker_file: bool):
    d, w = tmp_path / "drv", tmp_path / "wrk"
    d.mkdir()
    w.mkdir()
    (d / "mm_remote.py").write_text("def inc(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (w / "mm_remote.py").write_text(f"def inc(x: int) -> int:\n    return {worker_body}\n", encoding="utf-8")
    return d, w


def mismatch_cell(tmp_path, worker_body: str, keep_worker_file: bool):
    """The driver pickles `mm_remote.inc` BY REFERENCE (importable); the worker resolves its own `mm_remote`. Returns
    (worker plain f(1), adapter(1), compiled rows, fallback reason)."""
    d, w = _two_modules(tmp_path, worker_body, keep_worker_file)
    sys.path.insert(0, str(d))
    try:
        sys.modules.pop("mm_remote", None)
        drv = importlib.import_module("mm_remote")
        blob = cloudpickle.dumps(flink.scalar_adapter(drv.inc))
    finally:
        sys.path.remove(str(d))
        sys.modules.pop("mm_remote", None)
    sys.path.insert(0, str(w))
    try:
        wrk = importlib.import_module("mm_remote")
        if not keep_worker_file:
            os.remove(w / "mm_remote.py")
        linecache.clearcache()
        a = pickle.loads(blob)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            got = a(1)
        return wrk.inc(1), got, a.stats.compiled_rows, a.udf.last_fallback_reason
    finally:
        sys.path.remove(str(w))
        sys.modules.pop("mm_remote", None)
        linecache.clearcache()


MISMATCH = {
    # worker body, worker keeps its file -> (compiled rows, fallback reason)
    "worker module differs, file present": ("x + 2", True, 1, None),
    "worker module differs, no file": ("x + 2", False, 0, "source-stale"),
    "worker module same, no file": ("x + 1", False, 1, None),
}


@pytest.mark.parametrize("case", list(MISMATCH))
def test_text_is_bound_to_the_worker_callable(env, tmp_path, case):
    body, keep, compiled, reason = MISMATCH[case]
    want, got, n, why = mismatch_cell(tmp_path, body, keep)
    assert (got, n, why) == (want, compiled, reason), (case, want, got, n, why)


def test_control_driver_text_trusted_is_red(env, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "remote_driver_text_trusted")
    want, got, n, _ = mismatch_cell(tmp_path, "x + 2", True)
    assert got != want and n == 1  # RED: the driver's `x + 1` compiled for the worker's `x + 2` (silent 2 vs 3)


def test_control_shipped_text_ignored_is_red(env, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "remote_shipped_text_ignored")
    want, got, n, why = mismatch_cell(tmp_path, "x + 1", False)
    assert got == want and n == 0 and why == "kernel-not-compilable"  # RED: the verified text is never admitted


def test_text_is_code_never_admits_another_function():
    """The verifier's own cells: the text must be exactly one undecorated `def` of the name, compiling to the code."""
    ns: dict = {}
    exec(compile("def f(x: int) -> int:\n    return x + 1\n", "<f>", "exec"), ns)
    f = ns["f"]
    assert R.text_is_code(f, "f", "def f(x: int) -> int:\n    return x + 1\n")
    for text in ("def f(x: int) -> int:\n    return x + 2\n", "def g(x: int) -> int:\n    return x + 1\n",
                 "@d\ndef f(x: int) -> int:\n    return x + 1\n", "x = 1\ndef f(x: int) -> int:\n    return x + 1\n",
                 "def f(x: int) -> int:\n    return x +\n", "def f(y: int) -> int:\n    return y + 1\n", ""):
        assert not R.text_is_code(f, "f", text), text
    assert not R.text_is_code(f, "g", "def g(x: int) -> int:\n    return x + 1\n")  # the name is the function's
    assert not R.text_is_code(RK.make_adder(1), "adder", "def adder(x: int) -> int:\n    return x + k\n")
    assert not R.text_is_code(len, "len", "def len(x):\n    return 0\n")


# -------------------------------------------------------------------------------- B3: every argument travels
MULTI = [RK.add_xy, RK.wsum3, RK.mix_iy, RK.need2, RK.cmp2, K.add2]
COLS = {"float64": [1.5, -0.0, NAN, 1e300, -2.5], "int64": [1, -7, 0, 2 ** 53 + 1, 3], "bool": [True, False, True, True, False]}


def _arity(f) -> int:
    return f.__code__.co_argcount


def multi_cells():
    """(cell, independent oracle, adapter, compiled rows): every kernel x every dtype assignment of its columns x
    {its arity, one column fewer, one more}; the oracle is `f(*row)` over the zipped rows (as a list), the adapter's
    result as a list."""
    import itertools

    out = []
    for f in MULTI:
        n = _arity(f)
        for width in sorted({max(1, n - 1), n, n + 1}):
            for dts in itertools.product(COLS, repeat=width):
                cols = [pd.Series(COLS[d], dtype=d) for d in dts]
                rows = list(zip(*[c.tolist() for c in cols]))
                want = outcome(lambda: [f(*r) for r in rows])
                for form, make in FORMS.items():
                    a = ship(make(f))
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        if form == "general":
                            got = outcome(lambda: [a(*r) for r in rows])
                        else:
                            got = outcome(lambda: a(*cols).tolist())
                    out.append(((f.__name__, dts, form), want, got, a.stats.compiled_rows))
    return out


def _loud(got) -> bool:
    return got[0] == "raise" and got[1] in ("OverflowError", "WasmOutputOverflow", "ServerFfiError",
                                            "WasmEngineRefusal")


def test_multi_column_cells_equal_the_plain_function(env):
    cells = multi_cells()
    bad = [c for c in cells if not (c[1] == c[2] or (c[1][0] == "value" and _loud(c[2])))]
    assert not bad, f"{len(bad)} of {len(cells)}: {bad[:4]}"
    scalar_compiled = sum(1 for c in cells if c[0][2] == "general" and c[3] > 0)
    assert len(cells) >= 600 and scalar_compiled >= 25, (len(cells), scalar_compiled)  # the kernels ran (each cell 5 rows;
    # the other scalar cells are lane refusals: an int or bool column for a `float` annotation, a missing or extra column)


def test_control_oracle_drops_args_is_red(env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "remote_oracle_drops_args")
    a = ship(flink.vectorized_adapter(RK.add_xy))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        got = a(pd.Series([1.0]), pd.Series([10.0])).tolist()
    assert got == [1.0] != [RK.add_xy(1.0, 10.0)]  # RED: `y` dropped, its default used


# ---------------------------------------------------- every refusal path on the worker: exact fallback / loud raise
def _closure():
    return RK.make_adder(7)


def _nosrc():
    ns: dict = {}
    exec(compile("def nosrc(x: float) -> float:\n    return x * 2.0\n", "<no file>", "exec"), ns)
    return ns["nosrc"]


REFUSALS = [
    # (path, function, form, rows, reason)
    ("binding: closure", _closure, "general", [(1,), (5,)], "kernel-not-compilable"),
    ("binding: lambda", lambda: (lambda x: x * 3), "general", [(2,)], "kernel-not-compilable"),
    ("binding: no source", _nosrc, "pandas", [(1.5,), (-0.0,)], "kernel-not-compilable"),
    ("binding: decorated self", lambda: RK.deco_self, "general", [(3,)], "kernel-not-compilable"),
    ("kind: str", lambda: K.strlen, "general", [("ab",)], flink.KIND_REASON),
    ("kind: str series", lambda: K.strlen, "pandas", [("ab",), ("",)], flink.KIND_REASON),
    ("arity: two columns", lambda: RK.add_xy, "pandas", [(1.0, 2.0), (-0.0, 0.5)], flink.MULTI_REASON),
    ("compile: str result", lambda: K.as_str_refused, "general", [(3,)], "kernel-not-compilable"),
    ("compile: str result series", lambda: K.as_str_refused, "pandas", [(3,), (4,)], "kernel-not-compilable"),
    ("module shadow", lambda: SK.shabs, "general", [(2.5,)], "kernel-not-compilable"),
    ("module shadow series", lambda: SK.shabs, "pandas", [(2.5,), (-1.0,)], "kernel-not-compilable"),
    ("missing result", lambda: K.none_neg, "pandas", [(1.0,), (-2.0,)], flink.MISSING_REASON),
]


@pytest.mark.parametrize("case", REFUSALS, ids=[c[0] for c in REFUSALS])
def test_every_worker_refusal_falls_back_exactly(env, case):
    path, mk, form, rows, reason = case
    f = mk()
    a = ship(FORMS[form](f))
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        got = outcome(lambda: call(a, form, rows))
    assert got == outcome(lambda: plain(f, form, rows)), (path, got)
    assert a.stats.compiled_rows == 0 and a.stats.fallback_reason == reason, (path, a.stats.as_dict())
    assert any(reason in str(x.message) for x in w), (path, [str(x.message) for x in w])
    strict = ship(FORMS[form](f, fallback="raise"))
    with pytest.raises(E._errors().WasmEngineRefusal) as e:
        call(strict, form, rows)
    assert getattr(e.value, "reason", None) == reason, (path, e.value)


# ------------------------------------------------------------------------------------- the cache contract
def _same_name_pair(tmp_path):
    out = []
    for i, body in enumerate(("x * 2.0", "x * 3.0 + 1.0")):
        p = tmp_path / f"same_name_{i}.py"
        p.write_text(f"def f(x: float) -> float:\n    return {body}\n", encoding="utf-8")
        ns: dict = {"__name__": f"same_name_{i}"}
        exec(compile(p.read_text(encoding="utf-8"), str(p), "exec"), ns)
        out.append(ns["f"])
    return out


def same_name_cell(tmp_path):
    f1, f2 = _same_name_pair(tmp_path)
    s = pd.Series([1.5, -2.0])
    a1, a2 = ship(flink.vectorized_adapter(f1)), ship(flink.vectorized_adapter(f2))
    return a1(s).tolist(), a2(s).tolist(), s.map(f1).tolist(), s.map(f2).tolist(), a2.stats.compiled_rows


def test_cache_two_functions_of_one_name_never_share_a_module(env, tmp_path):
    g1, g2, w1, w2, n2 = same_name_cell(tmp_path)
    assert (g1, g2) == (w1, w2) and n2 == 2 and R.cache_size() == 2


def test_control_cache_unkeyed_is_red(env, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "remote_cache_unkeyed")
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        g1, g2, w1, w2, n2 = same_name_cell(tmp_path)
    # RED on the gate's predicate: the second function was handed the first one's module. Either it ran it (a wrong
    # value), or -- since #634's binding inventory names the source it was recorded for -- that module is refused and
    # the rows fall back, so none ran compiled (RCA_sweep18 A40)
    crossed = any("recorded for another source" in str(x.message) for x in w)
    assert g1 == w1 and (g2 != w2 or (n2 == 0 and crossed)), (g1, g2, w1, w2, n2, [str(x.message)[:200] for x in w])
    assert not ((g1, g2) == (w1, w2) and n2 == 2 and R.cache_size() == 2)


def reuse_cells():
    """Two deserialisations of one name on ONE worker process (a reused worker, two tasks), with different options:
    the strict one must raise, the default one must fall back (and warn on its own)."""
    out = []
    for first, second in (("raise", None), (None, "raise")):
        R.clear_cache()  # each pair is its own worker process
        a1 = ship(flink.scalar_adapter(K.as_str_refused, fallback=first))
        a2 = ship(flink.scalar_adapter(K.as_str_refused, fallback=second))
        res = []
        for a in (a1, a2):
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                res.append((outcome(lambda: a(3)), sum(1 for x in w if "CPython oracle" in str(x.message))))
        out.append(((first, second), res))
    return out


def _expected_reuse(mode):
    return (("raise", "WasmEngineRefusal") if mode == "raise" else ("value", key("3")))


def test_cache_options_and_warnings_are_per_deserialisation(env):
    for (first, second), res in reuse_cells():
        for mode, (got, warned) in zip((first, second), res):
            assert got[:2] == _expected_reuse(mode) if mode == "raise" else got == _expected_reuse(mode), (mode, got)
            assert warned == (0 if mode == "raise" else 1), (mode, warned)


def test_control_udf_reused_is_red(env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "remote_udf_reused")
    wrong = 0
    for (first, second), res in reuse_cells():
        got = res[1][0]
        want = _expected_reuse(second)
        wrong += (got[:2] != want) if second == "raise" else (got != want)
    assert wrong == 2  # RED: the second task ran under the first task's policy, both ways


def test_cache_survives_deserialisations_and_counts_one_compile(env, monkeypatch):
    calls: list = []
    real = E.compile_engine

    def counted(*a, **kw):
        calls.append(a[0])
        return real(*a, **kw)

    monkeypatch.setattr(E, "compile_engine", counted)
    blob = cloudpickle.dumps(flink.vectorized_adapter(K.loop))
    s = pd.Series([0.5, 1.5])
    for _ in range(4):  # four tasks on one reused worker
        assert pickle.loads(blob)(s).tolist() == s.map(K.loop).tolist()
    blob2 = cloudpickle.dumps(flink.scalar_adapter(K.as_str_refused))
    for _ in range(4):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            assert pickle.loads(blob2)(5) == "5"
    assert calls == ["loop", "as_str_refused"], calls  # one compile and one refusal for the process


def test_control_refusal_recompiled_is_red(env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "remote_refusal_recompiled")
    calls: list = []
    real = E.compile_engine
    monkeypatch.setattr(E, "compile_engine", lambda *a, **kw: (calls.append(a[0]), real(*a, **kw))[1])
    blob = cloudpickle.dumps(flink.scalar_adapter(K.as_str_refused))
    for _ in range(3):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            pickle.loads(blob)(5)
    assert len(calls) == 3  # RED: the compiler asked again by every task


def test_compiler_unavailable_is_never_cached(env, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    a = ship(flink.scalar_adapter(K.dbl))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert a(2.0) == K.dbl(2.0) and a.stats.fallback_reason == "compiler-unavailable"
    assert R.cache_size() == 0
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT")
    b = ship(flink.scalar_adapter(K.dbl))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert b(2.0) == K.dbl(2.0) and b.stats.compiled_rows == 1


def test_wire_version_mismatch_is_refused(env):
    sh = R.Shipment(K.dbl)
    state = sh.__getstate__()
    state["v"] = 999
    with pytest.raises(E._errors().WasmInternalError, match="wire version"):
        R._restore_shipment(state)  # (#638: THE restore; a vacant `Shipment.__new__` instance no longer exists)
    with pytest.raises(E._errors().WasmInternalError, match="wire version"):
        sh.__setstate__(state)  # (a live shipment checks the version first, as main's restore did)
    with pytest.raises(TypeError, match="not callable"):
        R.Shipment(3)
    assert repr(sh) == "<pythscribe Shipment dbl>" and R.elementwise(lambda: 4, ()) == 4
    with pytest.raises(ValueError, match="different lengths"):
        R.elementwise(lambda x, y: x, (pd.Series([1.0]), pd.Series([1.0, 2.0])))


# ---------------------------------------------------------------------- axes found by the mutant table (MUTANTS)
def test_cached_refusal_keeps_its_own_reason(env):
    """A cached compile refusal is raised again with ITS reason (here `engine-op-not-admitted`), on every later
    deserialisation, never another one."""
    import m3_kernels as M

    blob = cloudpickle.dumps(flink.scalar_adapter(M.powb, fallback="raise"))
    reasons = []
    for _ in range(3):
        with pytest.raises(E._errors().WasmEngineRefusal) as e:
            pickle.loads(blob)(3)
        reasons.append(e.value.reason)
    assert reasons == ["engine-op-not-admitted"] * 3 and R.cache_size() == 1


def test_a_cached_module_for_other_lanes_is_never_run(env):
    """The process table is keyed by lanes; a module whose own exports row names other lanes (a corrupted entry) is an
    internal error, never run."""
    a = ship(flink.scalar_adapter(K.dbl))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert a(2.0) == K.dbl(2.0) and a.stats.compiled_rows == 1
    (key, val), = list(R._OUTCOMES.items())
    R._OUTCOMES[key[:-1] + (("int",),)] = val  # the float module filed under the int lane
    b = ship(flink.scalar_adapter(K.dbl))
    with pytest.raises(E._errors().WasmInternalError, match="was built for"):
        b(3)


def test_decorated_def_without_its_file_on_the_worker(env, tmp_path, monkeypatch):
    """A decorated def shipped by value to a worker that does not have its file: the DRIVER's bound text (a decorated
    def's) is verified against the worker's code object and compiled."""
    (tmp_path / "deco_nofile.py").write_text(textwrap.dedent('''
        def tag(f):
            return f

        @tag
        def scaled(x: float) -> float:
            return x * 4.0 - 1.0
    '''), encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    mod = importlib.import_module("deco_nofile")
    try:
        cloudpickle.register_pickle_by_value(mod)
        blob = cloudpickle.dumps(flink.vectorized_adapter(mod.scaled, fallback="raise"))
    finally:
        cloudpickle.unregister_pickle_by_value(mod)
    os.remove(tmp_path / "deco_nofile.py")
    linecache.clearcache()
    a = pickle.loads(blob)
    s = pd.Series([0.5, -0.0, 2.25])
    assert a(s).tolist() == [x * 4.0 - 1.0 for x in s] and a.stats.compiled_rows == 3
    sys.modules.pop("deco_nofile", None)


def test_multi_column_result_dtype_is_series_map_inference(env):
    """The vectorised multi-column oracle's result dtype is what `Series.map` infers for those Python values (float64,
    int64, bool), never an object column."""
    ints = (pd.Series([1, 5, -2], dtype="int64"), pd.Series([3, 2, -2], dtype="int64"))
    floats = (pd.Series([1.5, -0.0, 2.0]), pd.Series([0.25, 3.0, -1.0]))
    for f, cols, dt in ((RK.add_xy, floats, "float64"), (RK.add_xy, ints, "int64"), (RK.need2, ints, "int64"),
                        (RK.cmp2, floats, "bool"), (RK.mix_iy, (ints[0], floats[1]), "float64")):
        a = ship(flink.vectorized_adapter(f))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            got = a(*cols)
        assert str(got.dtype) == dt, (f.__name__, got.dtype)


def test_text_that_parses_but_does_not_compile_is_not_the_code():
    ns: dict = {}
    exec(compile("def f(x: int) -> int:\n    return x\n", "<f>", "exec"), ns)
    assert not R.text_is_code(ns["f"], "f", "def f(x: int) -> int:\n    nonlocal y\n    return x\n")


def test_a_non_refusal_error_while_binding_is_not_a_fallback(env, monkeypatch):
    """Only a binding REFUSAL is answered by the transport; any other error (here an OSError reading the source)
    propagates on the driver and on the worker, never becomes a silent fallback."""
    sh = R.Shipment(K.dbl)

    def broken(*a, **kw):
        raise OSError("source unreadable (test)")

    monkeypatch.setattr(E, "bound_unit", broken)  # THE unit binding (`bound_source` reads it too)
    with pytest.raises(OSError):
        R.Shipment(K.dbl)
    other = R._restore_shipment(sh.__getstate__())  # (the driver's bundle for this state was bound before the patch)
    with pytest.raises(OSError):
        other.kernel(["float"], entry=flink.PANDAS_ENTRY)  # the worker binds at its first request: it raises


def test_concurrent_first_use_builds_one_udf_and_one_kernel(env):
    """Two threads asking at once: the second waits on the lock and takes what the first built (the UDF, then the
    kernel the record admitted), never a second instance."""
    import threading
    import time

    from pythscribe import _kernel_validity as KV

    sh = R.Shipment(K.dbl)
    # #638: `_udf` is a slot written only by `udf` itself; the rendezvous sits in its accessor, after the read: each
    # thread's FIRST read that sees no worker waits for the other's, so the check inside the lock decides.
    slot = R.Shipment.__dict__["_udf"]
    seen = threading.local()
    empty = threading.Barrier(2)
    built: list = []
    init = R.WorkerUdf.__init__

    def read_then_meet(ship):
        u = slot.__get__(ship, R.Shipment)
        if u is None and not getattr(seen, "met", False):
            seen.met = True
            empty.wait(timeout=10)  # both readers have seen the empty cache
        return u

    def counted_init(self, ship):
        init(self, ship)
        built.append(self)

    # (test instrumentation through the metatype: the sealed classes refuse a class-level write, #638)
    with _class_patch(R.Shipment, "_udf", property(read_then_meet, slot.__set__)), \
            _class_patch(R.WorkerUdf, "__init__", counted_init):
        got: list = []
        readers = [threading.Thread(target=lambda: got.append(sh.udf)) for _ in range(2)]
        for t in readers:
            t.start()
        for t in readers:
            t.join(timeout=20)
    assert len(got) == 2 and len(built) == 1 and got[0] is got[1] is built[0] is sh.udf
    mine = got[0]
    k0 = mine.kernel(["float"])
    rec = mine._current()
    mine._kernels.clear()
    out: list = []
    with mine._lock:
        t = threading.Thread(target=lambda: out.append(mine._kernel(["float"], rec)))
        t.start()
        time.sleep(0.2)
        rec.remember(("K", "float"), E._usable_compiler_identity(), KV.ADMIT, k0)
    t.join()
    assert out == [k0]


def test_the_scalar_advisory_never_reaches_the_call(env):
    """The once-per-adapter granularity advisory is advice: under `-W error` it is swallowed, never the call's outcome."""
    a = ship(flink.scalar_adapter(K.dbl))
    with warnings.catch_warnings():
        warnings.simplefilter("error", E._errors().WasmGranularityWarning)
        assert a(2.0) == K.dbl(2.0) and a.stats.compiled_rows == 1
