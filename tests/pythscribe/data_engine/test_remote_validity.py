"""The remote-worker transport's cached decisions consult the kernel-validity authority (`pythscribe._kernel_validity`):
a decision is used only for the state it was made from, on the driver and on the worker, across bundles.

Cells (generated: invalidation x form x access path x bundles), each against the transported callable run by CPython
after the change (what the plain PyFlink UDF computes on that worker):
* code replaced (`f.__code__ = g.__code__`);
* a closure cell rebound (a `@wasm` kernel's wrapper cell now holding another kernel's binding);
* defaults / kwdefaults replaced (the compiler refuses an omitted parameter, so a compiled kernel never reads a
  default: the VALUE cannot differ; the cell checks the DECISION -- the record the call used is the one observed
  with the new defaults -- and the value);
* a lowered global rebound (`abs` shadowed in the kernel's module after the kernel compiled);
* the function redefined with the same name (its module reloaded from an edited file; a shipment of each);
* a different callable of the same name reusing the worker process;
* the driver: the callable's code replaced after the adapter was built and before it is pickled.

Paired controls (test faults; each turns its cells RED): `remote_record_pinned` (one worker record for the UDF's
lifetime), `remote_driver_bundle_pinned` (one driver bundle for the shipment's lifetime), the authority's own
`validity_token_ignored`, `validity_code_only`, `validity_proof_reused`, `validity_identity_ignored`; and
`remote_cache_unkeyed` and `remote_udf_reused` for the two cross-shipment cells."""
from __future__ import annotations

import importlib
import itertools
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

from m3_common import engine_env  # noqa: E402,F401
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.data import flink  # noqa: E402
from pythscribe.data import remote as R  # noqa: E402

NAN = float("nan")
FORMS = {"general": flink.scalar_adapter, "pandas": flink.vectorized_adapter}
_SEQ = itertools.count()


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
    return ("value", tuple(key(v) for v in r))


def fresh():
    with E._UDFS_LOCK:
        E._UDFS.clear()
    R.clear_cache()


@pytest.fixture
def env(engine_env, allow_fallback):
    fresh()
    yield
    fresh()


@pytest.fixture
def mkmod(tmp_path):
    """make(src) -> a fresh importable module written to its own file (a unique name per call)."""
    names: list = []
    sys.path.insert(0, str(tmp_path))

    def make(src: str, name: str | None = None):
        name = name or f"rv_mod_{next(_SEQ)}"
        (tmp_path / f"{name}.py").write_text(textwrap.dedent(src), encoding="utf-8")
        importlib.invalidate_caches()
        sys.modules.pop(name, None)
        linecache.clearcache()
        names.append(name)
        return importlib.import_module(name)

    yield make
    sys.path.remove(str(tmp_path))
    for n in names:
        sys.modules.pop(n, None)
    linecache.clearcache()


def ship(adapter, by_value=()):
    for m in by_value:
        cloudpickle.register_pickle_by_value(m)
    try:
        blob = cloudpickle.dumps(adapter)
    finally:
        for m in by_value:
            cloudpickle.unregister_pickle_by_value(m)
    return pickle.loads(blob)


# the CPython-oracle fallbacks the bundles took (RCA_sweep18 A40): a fallback answers with CPython's value, so a cell
# can equal CPython while the engine refused the module it was handed; the cross-shipment gate requires none
FALLBACKS: list[str] = []
FALLBACK_MARK = "ran on the CPython oracle"


def bundle(a, form, rows):
    """One bundle: the scalar form per row, the vectorised form on one Series (its fallback warnings recorded in
    `FALLBACKS`, not shown)."""
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        try:
            if form == "general":
                return [a(*r) for r in rows]
            return a(pd.Series([r[0] for r in rows])).tolist()
        finally:
            FALLBACKS.extend(str(x.message) for x in w if FALLBACK_MARK in str(x.message))


def plain(f, form, rows):
    if form == "general":
        return [f(*r) for r in rows]
    return pd.Series([r[0] for r in rows]).map(f).tolist()


# ------------------------------------------------------------------------- the invalidations (worker side)
CODE_SRC = """
def f(x: int) -> int:
    return x + 1


def g(x: int) -> int:
    return x * 3 - 2
"""
WASM_SRC = """
from pythscribe import wasm


@wasm
def f(x: int) -> int:
    return x + 1


@wasm
def g(x: int) -> int:
    return x * 3 - 2
"""
DEFAULTS_SRC = """
def f(x: int, y: int = 1) -> int:
    return x + y


def g(x: int, *, z: int = 1) -> int:
    return x + z
"""
SHADOW_SRC = """
def f(x: float) -> float:
    return abs(x) + 1.0
"""
INT_ROWS = [(1,), (-3,), (2 ** 40,), (0,)]
FLOAT_ROWS = [(2.0,), (-0.0,), (-7.5,), (NAN,)]


def m_code(m, w):
    w.__code__ = m.g.__code__


def m_closure(m, w):
    """Rebind the wrapper's cell holding its binding to `g`'s binding (and the attribute the decorator set)."""
    b_old, b_new = w.__dict__["__pythscribe__"], m.g.__dict__["__pythscribe__"]
    for c in w.__closure__:
        if c.cell_contents is b_old:
            c.cell_contents = b_new
    w.__pythscribe__ = b_new


def m_defaults(m, w):
    w.__defaults__ = (5,)


def m_kwdefaults(m, w):
    w.__kwdefaults__ = {"z": 9}


def m_shadow(m, w):
    m.abs = lambda v: -v  # a module global shadowing the builtin the kernel lowers


# name -> (source, which function, rows, mutation, by-value possible, compiled after the change?, decision only)
INVALIDATIONS = {
    "code": (CODE_SRC, "f", INT_ROWS, m_code, True, True, False),
    "closure": (WASM_SRC, "f", INT_ROWS, m_closure, False, True, False),
    "defaults": (DEFAULTS_SRC, "f", [(1, 2), (-3, 4)], m_defaults, True, True, True),
    "kwdefaults": (DEFAULTS_SRC, "g", INT_ROWS, m_kwdefaults, True, False, True),
    "global": (SHADOW_SRC, "f", FLOAT_ROWS, m_shadow, False, False, False),
}


def _forms(case):
    rows = INVALIDATIONS[case][2]
    return ["general"] if len(rows[0]) > 1 else list(FORMS)


CELLS = [(c, form, path) for c in INVALIDATIONS for form in _forms(c)
         for path in (("reference", "value") if INVALIDATIONS[c][4] else ("reference",))]


def invalidation_cell(mkmod, case, form, path):
    """Ship, run one bundle, change the WORKER's callable, run two more bundles. Returns the observations."""
    src, fname, rows, mutate, _, _, _ = INVALIDATIONS[case]
    m = mkmod(src)
    fn = getattr(m, fname)
    a = ship(FORMS[form](fn), by_value=(m,) if path == "value" else ())
    w = a.ship.fn  # the worker's callable (the same object by reference; the unpickled copy by value)
    before = outcome(lambda: bundle(a, form, rows))
    want_before = outcome(lambda: plain(w, form, rows))
    mutate(m, w)
    c0 = a.stats.compiled_rows
    after = [outcome(lambda: bundle(a, form, rows)) for _ in range(2)]
    want = outcome(lambda: plain(a.ship.python_fn, form, rows))
    rec = a.udf._verdicts.peek()
    return {"before": (before, want_before), "after": after, "want": want, "compiled_after": a.stats.compiled_rows - c0,
            "rec_is_current": rec is not None and _identical(rec.obs, E._observe(w)),
            "reason": a.udf.last_fallback_reason}


def _identical(a: tuple, b: tuple) -> bool:
    """The observer's own comparison (never the authority's `same`, which a control mutates)."""
    return len(a) == len(b) and all(x is y for x, y in zip(a, b))


def _green(case, got) -> bool:
    compiled = INVALIDATIONS[case][5]
    return (got["before"][0] == got["before"][1] and all(x == got["want"] for x in got["after"])
            and (got["compiled_after"] > 0) == compiled and got["rec_is_current"])


@pytest.mark.parametrize("cell", CELLS, ids=["-".join(c) for c in CELLS])
def test_invalidation_cell_equals_cpython(env, mkmod, cell):
    got = invalidation_cell(mkmod, *cell)
    assert _green(cell[0], got), (cell, got)


# each control -> the cells it must turn RED (and the observable that turns: value or decision)
CONTROLS = {
    "remote_record_pinned": {"code": "value", "closure": "value", "defaults": "decision", "kwdefaults": "decision"},
    "validity_token_ignored": {"code": "value", "closure": "value", "defaults": "decision", "kwdefaults": "decision"},
    "validity_code_only": {"closure": "value", "defaults": "decision", "kwdefaults": "decision"},
    "validity_proof_reused": {"global": "value"},
}


@pytest.mark.parametrize("fault", list(CONTROLS))
def test_control_is_red_on_its_cells(env, mkmod, monkeypatch, fault):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    for cell in CELLS:
        case = cell[0]
        fresh()
        got = invalidation_cell(mkmod, *cell)
        kind = CONTROLS[fault].get(case)
        if kind is None:
            continue
        assert not _green(case, got), (fault, cell, got)  # RED
        if kind == "value":
            assert any(x != got["want"] for x in got["after"]), (fault, cell, got)  # a wrong VALUE, silently
        else:
            assert not got["rec_is_current"], (fault, cell, got)  # the decision of another observation


def test_defaults_never_reach_a_compiled_kernel(env, mkmod):
    """Why the default cells are decision cells: a parameter the batch does not bind is a compile refusal (the
    compiler's `binding-not-modelled`), so the kernel never reads a default; with the omitted parameter the call is
    CPython's."""
    m = mkmod(DEFAULTS_SRC)
    a = ship(flink.scalar_adapter(m.f, fallback="raise"))
    with pytest.raises(E._errors().WasmEngineRefusal, match="binding-not-modelled|batch binds 1"):
        a(1)
    a = ship(flink.scalar_adapter(m.f))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert a(1) == m.f(1) == 2 and a.stats.compiled_rows == 0


# ------------------------------------------------------------------------- the compiler identity
def identity_cell(mkmod, monkeypatch):
    """A refusal remembered under compiler A; the worker's usable compiler becomes B, which admits the kernel. Returns
    (value, CPython, compiled rows of the second call)."""
    m = mkmod(CODE_SRC)
    a = ship(flink.scalar_adapter(m.f))
    real = E.compile_engine
    ident = {"v": "compiler-A"}
    monkeypatch.setattr(E, "_usable_compiler_identity", lambda: ident["v"])

    def a_refuses(*args, **kw):
        raise E._refuse("engine=wasm: compiler A refuses (test)", "engine-op-not-admitted")

    monkeypatch.setattr(E, "compile_engine", a_refuses)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert a(1) == m.f(1) and a.stats.compiled_rows == 0
        monkeypatch.setattr(E, "compile_engine", real)
        ident["v"] = "compiler-B"
        c0 = a.stats.compiled_rows
        return a(1), m.f(1), a.stats.compiled_rows - c0


def test_a_refusal_is_used_only_under_its_compiler(env, mkmod, monkeypatch):
    got, want, n = identity_cell(mkmod, monkeypatch)
    assert (got, n) == (want, 1)


def test_control_identity_ignored_is_red(env, mkmod, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "validity_identity_ignored")
    got, want, n = identity_cell(mkmod, monkeypatch)
    assert got == want and n == 0  # RED: compiler A's refusal answers for compiler B (the kernel never runs)


# ------------------------------------------------------------------------- the driver bundle
def driver_cell(mkmod, tmp_path):
    """The adapter is built for `f`; then `f.__code__` is replaced and the adapter is pickled (by value: the worker has
    no file, so it can compile only the DRIVER's text). Returns (value, CPython, compiled rows, reason)."""
    m = mkmod(CODE_SRC)
    ad = flink.scalar_adapter(m.f)
    m.f.__code__ = m.g.__code__
    cloudpickle.register_pickle_by_value(m)
    try:
        blob = cloudpickle.dumps(ad)
    finally:
        cloudpickle.unregister_pickle_by_value(m)
    os.remove(m.__file__)
    linecache.clearcache()
    a = pickle.loads(blob)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        got = a(4)
    return got, a.ship.fn(4), a.stats.compiled_rows, a.udf.last_fallback_reason


def test_driver_bundle_is_the_state_pickled(env, mkmod, tmp_path):
    got, want, n, why = driver_cell(mkmod, tmp_path)
    assert (got, n, why) == (want, 1, None)


def test_control_driver_bundle_pinned_is_red(env, mkmod, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "remote_driver_bundle_pinned")
    got, want, n, why = driver_cell(mkmod, tmp_path)
    assert got == want and (n, why) == (0, "source-stale")  # RED: the construction-time text, refused on the worker


def test_driver_bundle_per_observation_on_the_shipment(env, mkmod):
    """The bundle on the shipment is the one of the state NOW (its text follows the code)."""
    m = mkmod(CODE_SRC)
    sh = R.Shipment(m.f)
    t1 = sh.text
    m.f.__code__ = m.g.__code__
    assert "x + 1" in t1 and "x * 3 - 2" in sh.text and sh.name == "g"


# ------------------------------------------------------------------------- across shipments on one worker process
REDEF_1 = "def f(x: int) -> int:\n    return x + 1\n"
REDEF_2 = "def f(x: int) -> int:\n    return x * 10 + 7\n"


def redefined_cell(mkmod, form):
    """`f` shipped; its module file edited and reloaded (a new `f`, the same name); the new `f` shipped; both used
    again. Returns [(value, CPython)] per (shipment, bundle)."""
    m = mkmod(REDEF_1)
    a1 = ship(FORMS[form](m.f))
    out = [(outcome(lambda: bundle(a1, form, INT_ROWS)), outcome(lambda: plain(a1.ship.fn, form, INT_ROWS)))]
    with open(m.__file__, "w", encoding="utf-8") as fh:
        fh.write(REDEF_2 + "\n# edited\n")
    linecache.clearcache()
    importlib.reload(m)
    a2 = ship(FORMS[form](m.f))
    for a in (a2, a1, a2):
        out.append((outcome(lambda a=a: bundle(a, form, INT_ROWS)),
                    outcome(lambda a=a: plain(a.ship.fn, form, INT_ROWS))))
    return out


def other_callable_cell(mkmod, form):
    """Two different callables named `f` (two modules) shipped one after the other to one worker process."""
    m1, m2 = mkmod(REDEF_1), mkmod(REDEF_2)
    out = []
    for m in (m1, m2, m1):
        a = ship(FORMS[form](m.f))
        out.append((outcome(lambda a=a: bundle(a, form, INT_ROWS)), outcome(lambda m=m: plain(m.f, form, INT_ROWS))))
    return out


@pytest.mark.parametrize("form", list(FORMS))
@pytest.mark.parametrize("which", ["redefined", "other"])
def test_cross_shipment_cells_equal_cpython(env, mkmod, which, form):
    FALLBACKS.clear()
    cells = (redefined_cell if which == "redefined" else other_callable_cell)(mkmod, form)
    assert all(g == w for g, w in cells), cells
    assert not FALLBACKS, FALLBACKS  # every cell ran its own kernel (a fallback hides a crossed module)


@pytest.mark.parametrize("which,fault", [("redefined", "remote_cache_unkeyed"), ("other", "remote_cache_unkeyed"),
                                         ("other", "remote_udf_reused")])
def test_control_cross_shipment_is_red(env, mkmod, monkeypatch, which, fault):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    FALLBACKS.clear()
    cells = (redefined_cell if which == "redefined" else other_callable_cell)(mkmod, "general")
    # RED either way the gate checks: one callable's kernel answers for another (silent), or -- since #634's binding
    # inventory names the source it was recorded for -- the crossed module is refused and the cell falls back
    # (RCA_sweep18 A40)
    crossed = [m for m in FALLBACKS if "recorded for another source" in m]
    assert any(g != w for g, w in cells) or crossed, (cells, FALLBACKS)


# ------------------------------------------------------------------------- the oracle is THE binding authority's
def test_a_pythscribe_attribute_on_a_plain_function_is_not_its_oracle(env, mkmod):
    """Only the `@wasm` decorator's own wrapper holding its binding is a kernel (`engine._inner`); any other object
    carrying a `__pythscribe__` attribute is what the call runs, so it is the oracle and the compile unit."""
    m = mkmod(WASM_SRC.replace("@wasm\ndef f", "def f"))
    m.f.__pythscribe__ = m.g.__dict__["__pythscribe__"]
    a = ship(flink.scalar_adapter(m.f))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert [a(v) for v in (1, 5)] == [m.f(1), m.f(5)] == [2, 6]
    assert a.ship.python_fn is a.ship.fn


# ------------------------------------------------------------------------- a code replacement after binding
@pytest.mark.parametrize("form", list(FORMS))
def test_code_replaced_after_binding_runs_the_new_code(env, mkmod, form):
    """`f(x) = x + 1` bound and run; `f.__code__` replaced by the code of `x + 2`; CPython's `f(1)` is 3."""
    m = mkmod("def f(x: int) -> int:\n    return x + 1\n\n\ndef g(x: int) -> int:\n    return x + 2\n")
    a = ship(FORMS[form](m.f, fallback="raise"))
    assert bundle(a, form, [(1,)]) == [2]
    m.f.__code__ = m.g.__code__
    assert m.f(1) == 3 and bundle(a, form, [(1,)]) == [3] and a.stats.compiled_rows == 2
    assert "x + 2" in a.udf._unit()[1]  # the kernel the call used is bound to the code it runs


# ------------------------------------------------------------------------- a call uses the state it OBSERVED
@pytest.mark.parametrize("case", ["code", "defaults", "kwdefaults"])
def test_binding_is_of_the_observation_not_a_later_read(env, mkmod, case):
    """Linearisation (the authority's contract): a call observes once; a change after the observation is the NEXT
    call's. The binding and the driver-text check both read the observation they are given."""
    src, fname, _, mutate, _, _, _ = INVALIDATIONS[case]
    m = mkmod(src)
    fn = getattr(m, fname)
    obs = E._observe(fn)
    name, text, parts = R.bind_here(fn, None, None, obs=obs)
    assert parts == ((fn, text),)  # the unit's one function: the observed one, with its own text
    mutate(m, fn)
    assert R.bind_here(fn, None, None, obs=obs)[:2] == (name, text)  # the worker's own text, located from obs's code
    assert R.text_is_code(obs, name, text)
    linecache.cache[fn.__code__.co_filename] = (0, None, [], fn.__code__.co_filename)  # (no file: the driver's text)
    try:
        assert R.bind_here(fn, name, text, obs=obs) == (name, text, ((fn, text),))
    finally:
        linecache.clearcache()


def test_a_wasm_kernel_whose_body_is_replaced_by_equal_code(env, mkmod):
    """The raw function of a `@wasm` kernel gets an EQUAL but new code object (recompiled from the same text): the
    binding's own text is refused as stale (another object), and the driver's text, verified against the RAW
    function's code, is admitted -- compiled, not a fallback."""
    m = mkmod(WASM_SRC)
    a = ship(flink.scalar_adapter(m.f, fallback="raise"))
    assert bundle(a, "general", INT_ROWS) == plain(m.f, "general", INT_ROWS)
    raw = m.f.__dict__["__pythscribe__"].python_fn
    with open(m.__file__, encoding="utf-8") as fh:
        whole = compile(fh.read(), m.__file__, "exec", dont_inherit=True)
    raw.__code__ = next(c for c in whole.co_consts if getattr(c, "co_name", None) == "f")
    c0 = a.stats.compiled_rows
    assert bundle(a, "general", INT_ROWS) == plain(raw, "general", INT_ROWS)
    assert a.stats.compiled_rows - c0 == len(INT_ROWS)


def test_compiler_unavailable_from_the_compiler_is_never_remembered(env, mkmod, monkeypatch):
    """The compiler itself reports `compiler-unavailable` (it vanished after the identity was read): never remembered,
    in the record or the process table; the next call compiles."""
    m = mkmod(CODE_SRC)
    a = ship(flink.scalar_adapter(m.f))
    real, n = E.compile_engine, {"calls": 0}

    def gone_once(*args, **kw):
        n["calls"] += 1
        if n["calls"] == 1:
            raise E._refuse("engine=wasm: no pyths compiler (test)", "compiler-unavailable")
        return real(*args, **kw)

    monkeypatch.setattr(E, "compile_engine", gone_once)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert a(1) == m.f(1) and a.stats.compiled_rows == 0 and a.udf.last_fallback_reason == "compiler-unavailable"
        assert a(1) == m.f(1) and a.stats.compiled_rows == 1


def test_a_remembered_refusal_keeps_its_reason_on_one_udf(env):
    """The record's remembered compile refusal is raised again with ITS reason, row after row, on one UDF."""
    import m3_kernels as M

    a = ship(flink.scalar_adapter(M.powb, fallback="raise"))
    for v in (2, 3, 4):
        with pytest.raises(E._errors().WasmEngineRefusal) as got:
            a(v)
        assert got.value.reason == "engine-op-not-admitted"


def test_compiles_are_counted_once_per_process(env, mkmod):
    """`udf.compiles` counts the compiler's builds: the first deserialisation's, never a cached module's."""
    import random

    m = mkmod(CODE_SRC.replace("x + 1", f"x + {random.randrange(10 ** 12, 10 ** 13)}"))  # (a text no cache holds)
    blob = cloudpickle.dumps(flink.scalar_adapter(m.f))
    counts = []
    for _ in range(2):
        a = pickle.loads(blob)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            assert a(1) == m.f(1)
        counts.append(a.udf.compiles)
    assert counts == [1, 0]


def test_a_worker_reships_the_text_it_received(env, mkmod):
    """A shipment re-pickled on a worker that has no file sends on the text it received and verified (bound to its
    callable), so the next process can compile it too."""
    m = mkmod(CODE_SRC)
    cloudpickle.register_pickle_by_value(m)
    try:
        blob = cloudpickle.dumps(flink.scalar_adapter(m.f))
        os.remove(m.__file__)
        linecache.clearcache()
        hop = pickle.loads(cloudpickle.dumps(pickle.loads(blob)))
    finally:
        cloudpickle.unregister_pickle_by_value(m)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert hop(4) == m.f(4) and hop.stats.compiled_rows == 1 and hop.ship.text is not None


def test_an_admission_is_not_reused_under_another_compiler(env, mkmod, monkeypatch):
    """A kernel admitted under compiler A is compiled again when the usable compiler is B."""
    m = mkmod(CODE_SRC)
    a = ship(flink.scalar_adapter(m.f))
    ident = {"v": "compiler-A"}
    monkeypatch.setattr(E, "_usable_compiler_identity", lambda: ident["v"])
    real, asked = E.compile_engine, []
    monkeypatch.setattr(E, "compile_engine", lambda *x, **k: (asked.append(ident["v"]), real(*x, **k))[1])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        a(1)
        ident["v"] = "compiler-B"
        assert a(1) == m.f(1)
    assert asked == ["compiler-A", "compiler-B"]


def test_the_driver_refusal_follows_the_state(env, mkmod):
    closure = "\n\ndef outer():\n    k = 3\n\n    def c(x: int) -> int:\n        return x + k\n    return c\n"
    m = mkmod(CODE_SRC + closure)
    sh = R.Shipment(m.f)
    assert sh.driver_refusal is None
    c = m.outer()
    sh2 = R.Shipment(c)
    assert sh2.driver_refusal[0] == "kernel-not-compilable" and sh2.text is None


@pytest.mark.parametrize("deco,for_wasm,want", [
    ("", True, True), ("@wasm\n", True, True), ("@other\n", True, False), ("@wasm\n@wasm\n", True, False),
    ("@wasm()\n", True, False), ("@pythscribe.wasm\n", True, False), ("", False, True), ("@wasm\n", False, False)])
def test_driver_text_decorators(env, mkmod, deco, for_wasm, want):
    """The driver's text is admitted undecorated, or with the literal `@wasm` line of a `@wasm` kernel's own text;
    any other decorator is refused (the engine's compile-unit rule)."""
    m = mkmod(WASM_SRC if for_wasm else CODE_SRC)
    text = deco + "def f(x: int) -> int:\n    return x + 1\n"
    assert R.text_is_code(m.f, "f", text) is want


def test_the_oracle_of_a_wasm_kernel_is_its_own_body(env, mkmod):
    """For the decorator's own wrapper, the oracle is the binding's raw function (CPython's body), never the wrapper
    (which would cross into an engine again inside the fallback) -- also after the wrapper's cell is rebound."""
    m = mkmod(WASM_SRC)
    a = ship(flink.scalar_adapter(m.f))
    assert a.ship.python_fn is m.f.__dict__["__pythscribe__"].python_fn
    m_closure(m, m.f)
    assert a.ship.python_fn is m.g.__dict__["__pythscribe__"].python_fn
