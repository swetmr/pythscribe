"""A shipment carries exactly one callable for its whole life (`pythscribe.data.remote`, contract item 0): its callable,
options and `decorated` flag are fixed by construction or by deserialisation, every write of them raises, and every
decision on the driver and on the worker is for that one callable.

Rows (generated): write path (each fixed input: public and private name, assignment / `setattr` / deletion, the
options mapping's items, a second `__init__` / `__setstate__`, the worker UDF's `python_fn`) x callable (an admitted
`def`, a refused lambda, a `@wasm` kernel) x side (the driver's shipment, a worker's unpickled one, by reference and by
value) x moment (before the worker's first request, after it). Each row checks the write raises the stated exception
and that, afterwards, the shipment, its oracle and its worker UDF are still the first callable, with the decision (the
kernel's value or the refusal's reason) and the oracle's value as before the write.

The two single-shipment replacement cells (an admission, and under `PYTHSCRIBE_NO_JIT=1` with `fallback="raise"` a
refusal) are checked separately, with their paired control `remote_fn_assignable` (the callable assignable again: the
worker keeps the first callable's admission or refusal while the oracle is the second callable: RED)."""
from __future__ import annotations

import copy
import importlib
import itertools
import linecache
import pickle
import sys
import textwrap
import warnings

import pytest

from conftest import gate_import

cloudpickle = gate_import("cloudpickle")

from m3_common import engine_env  # noqa: E402,F401
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.data import remote as R  # noqa: E402

_SEQ = itertools.count()
SRC = """
from pythscribe import wasm


def f(x: int) -> int:
    return x + 1


def g(x: int) -> int:
    return x + 2


lam = lambda x: x + 1  # noqa: E731


@wasm
def k(x: int) -> int:
    return x * 3 - 2
"""
INPUTS = (1, -3, 0, 2 ** 40)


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
def mod(tmp_path):
    name = f"oc_mod_{next(_SEQ)}"
    (tmp_path / f"{name}.py").write_text(textwrap.dedent(SRC), encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    importlib.invalidate_caches()
    linecache.clearcache()
    m = importlib.import_module(name)
    yield m
    sys.path.remove(str(tmp_path))
    sys.modules.pop(name, None)
    linecache.clearcache()


def make(m, which, side, **kw):
    ship = R.Shipment(getattr(m, which), **kw)
    if side == "driver":
        return ship
    by_value = side == "worker-value"
    if by_value:
        cloudpickle.register_pickle_by_value(m)
    try:
        blob = cloudpickle.dumps(ship)
    finally:
        if by_value:
            cloudpickle.unregister_pickle_by_value(m)
    return pickle.loads(blob)


def decision(ship):
    """What the shipment decides for one request, and what its kernel computes: ("kernel", values) or
    ("refused", reason) -- plus the oracle's values. Never raises for a refusal (default fallback)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        k, why = ship.kernel(["int"], entry="oc.test")
    oracle = tuple(ship.python_fn(x) for x in INPUTS)
    if k is None:
        return ("refused", why), oracle
    return ("kernel", tuple(k.server.call(k.scalar_export, None, [x]).value for x in INPUTS)), oracle


def snapshot(ship):
    return {"fn": ship.fn, "python_fn": ship.python_fn, "options": dict(ship.options), "decorated": ship.decorated,
            "name": ship.name}


# ---- the write paths: name -> (write(ship, m), the exception it must raise)
def _w_assign(attr, value_of):
    """The statement `ship.<attr> = v` itself (STORE_ATTR), not `setattr`."""
    code = compile(f"ship.{attr} = v", "<write>", "exec")
    return lambda ship, m: exec(code, {}, {"ship": ship, "v": value_of(ship, m)})


def _w_setattr(attr, value_of):
    return lambda ship, m: setattr(ship, attr, value_of(ship, m))


def _w_del(attr):
    return lambda ship, m: delattr(ship, attr)


def _other_fn(ship, m):
    return m.g


def _set_item(ship, m):
    ship.options["fallback"] = "raise"


def _reinit(ship, m):
    ship.__init__(m.g)


def _resetstate(ship, m):
    ship.__setstate__(R.Shipment(m.g).__getstate__())


def _worker_fn(ship, m):
    ship.udf.python_fn = m.g


def _worker_fn_del(ship, m):
    del ship.udf.python_fn


VALUES = {"fn": _other_fn, "_fn": _other_fn, "options": lambda s, m: {"fallback": "raise", "fuel": 1, "skip_nulls": False},
          "_options": lambda s, m: {"fallback": "raise", "fuel": 1, "skip_nulls": False},
          "decorated": lambda s, m: not s.decorated, "_decorated": lambda s, m: not s.decorated,
          "_received": lambda s, m: ("g", None), "_worker": lambda s, m: not s._worker}
WRITES = {}
for _a, _v in VALUES.items():
    WRITES[f"assign {_a}"] = (_w_assign(_a, _v), AttributeError)
    WRITES[f"setattr {_a}"] = (_w_setattr(_a, _v), AttributeError)
    WRITES[f"del {_a}"] = (_w_del(_a), AttributeError)
WRITES.update({"options item": (_set_item, TypeError), "__init__ again": (_reinit, AttributeError),
               "__setstate__ again": (_resetstate, AttributeError),
               "udf.python_fn": (_worker_fn, AttributeError), "del udf.python_fn": (_worker_fn_del, AttributeError)})
CALLABLES = ("f", "lam", "k")
SIDES = ("driver", "worker-reference", "worker-value")
MOMENTS = ("before-request", "after-request")
ROWS = [(w, c, s, t) for w in WRITES for c in CALLABLES for s in SIDES for t in MOMENTS
        if not (s == "worker-value" and c == "k")  # a `@wasm` kernel travels by reference (its module is importable)
        and not (w.startswith(("udf.", "del udf.")) and t == "before-request")]  # (`udf` is the first request)


def boundary_row(m, write, which, side, moment):
    ship = make(m, which, side)
    want = decision(ship) if moment == "after-request" else None
    before = snapshot(ship)
    fn, exc = WRITES[write]
    try:
        fn(ship, m)
        raised = None
    except Exception as e:  # noqa: BLE001 -- the exception IS the observable
        raised = type(e)
    after = snapshot(ship)
    got = decision(ship)
    if want is None:
        want = decision(make(m, which, side))  # what a shipment of the first callable decides
    return {"raised": raised, "want_exc": exc, "same_inputs": all(after[k] is before[k] or after[k] == before[k]
                                                                   for k in before),
            "worker_is_ship": ship.udf.python_fn is ship.fn, "decision": got, "want": want}


def _green(r) -> bool:
    return (r["raised"] is r["want_exc"] and r["same_inputs"] and r["worker_is_ship"] and r["decision"] == r["want"])


@pytest.mark.parametrize("row", ROWS, ids=["|".join(r) for r in ROWS])
def test_a_shipment_input_is_fixed_for_its_life(env, mod, row):
    r = boundary_row(mod, *row)
    assert _green(r), (row, r)


# ---- the construction and restore paths stay open (each is a fresh shipment of the same callable)
RESTORES = {"pickle": lambda s: pickle.loads(cloudpickle.dumps(s)), "copy": copy.copy, "deepcopy": copy.deepcopy,
            "reship": lambda s: pickle.loads(cloudpickle.dumps(pickle.loads(cloudpickle.dumps(s))))}


@pytest.mark.parametrize("how", list(RESTORES))
@pytest.mark.parametrize("which", CALLABLES)
def test_restore_paths_carry_the_same_callable(env, mod, how, which):
    ship = R.Shipment(getattr(mod, which), fallback="python", fuel=None)
    want = decision(ship)
    other = RESTORES[how](ship)
    assert other is not ship
    # the same object, except a callable cloudpickle writes by value (a lambda): its copy
    assert other.fn is ship.fn if (how in ("copy", "deepcopy") or which != "lam") else other.fn.__name__ == "<lambda>"
    assert dict(other.options) == dict(ship.options) and other.decorated == ship.decorated
    assert decision(other) == want and other.udf.python_fn is other.fn


def test_a_new_shipment_is_the_way_to_another_callable(env, mod):
    a = make(mod, "f", "worker-reference")
    first = decision(a)
    b = make(mod, "g", "worker-reference")
    assert decision(a) == first and first[0][1] == tuple(x + 1 for x in INPUTS)
    assert decision(b)[0] == ("kernel", tuple(x + 2 for x in INPUTS)) and decision(b)[1] == decision(b)[0][1]


def test_the_options_are_a_read_only_mapping(env, mod):
    ship = R.Shipment(mod.f, fallback="raise", fuel=7, skip_nulls=False)
    assert dict(ship.options) == {"fallback": "raise", "fuel": 7, "skip_nulls": False}
    w = pickle.loads(cloudpickle.dumps(ship))
    assert dict(w.options) == dict(ship.options) and w.udf.fallback == "raise" and w.udf.fuel == 7
    assert w.udf.skip_nulls is False
    with pytest.raises(TypeError):
        w.options["fuel"] = None


def test_worker_cache_cannot_be_replaced(env, mod):
    """#638: the per-process state (the built UDF) is published once, by the first `udf` request, and kept; a
    shipment takes no other attribute (slots, no `__dict__`). Main allowed `_udf = None` / `_udf = u` / `note = 1`."""
    ship = make(mod, "f", "worker-reference")
    u = ship.udf
    for replacement in (None, u):
        with pytest.raises(AttributeError, match="built once, by its first `udf` request"):
            ship._udf = replacement
    with pytest.raises(AttributeError, match="takes no attribute `note`"):
        ship.note = 1
    for name in ("_udf", "note"):
        with pytest.raises(AttributeError, match="cannot be deleted"):
            delattr(ship, name)
    assert not hasattr(ship, "__dict__")
    assert ship.udf is u and ship.udf.python_fn is ship.fn and decision(ship)[0][0] == "kernel"


@pytest.mark.parametrize("moment", MOMENTS)
def test_a_worker_udf_of_another_shipment_is_refused(env, mod, moment):
    ship, other = make(mod, "f", "worker-reference"), make(mod, "g", "worker-reference")
    want = decision(ship) if moment == "after-request" else None
    with pytest.raises(AttributeError, match="built from this shipment only"):
        ship._udf = other.udf
    with pytest.raises(AttributeError, match="built from this shipment only"):
        ship._udf = make(mod, "f", "worker-reference").udf  # another shipment of the SAME callable: still not its own
    assert ship.udf.python_fn is ship.fn and ship.udf._ship is ship
    assert decision(ship) == (want or decision(make(mod, "f", "worker-reference")))


# ---- the single-shipment replacement cells and their control
def admission_cell(m):
    """One shipment of `f`, one request, then its callable replaced by `g`: three requests."""
    ship = make(m, "f", "worker-reference")
    decision(ship)
    try:
        ship.fn = m.g
        raised = None
    except AttributeError as e:
        raised = str(e)
    picks = [decision(ship) for _ in range(3)]
    return raised, picks, ship.udf.python_fn is ship.fn


def refusal_cell(m, monkeypatch):
    """`PYTHSCRIBE_NO_JIT=1`, `fallback="raise"`: a refused lambda's shipment, then its callable replaced by `g`."""
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")

    def ask(s):
        with pytest.raises(E._errors().WasmEngineRefusal) as ei:
            s.kernel(["int"], entry="oc.test")
        return ei.value.reason

    ship = make(m, "lam", "worker-reference", fallback="raise")  # (a lambda travels by value: the worker's copy)
    orig = ship.fn
    first = ask(ship)
    try:
        ship.fn = m.g
        raised = None
    except AttributeError as e:
        raised = str(e)
    return raised, first, ask(ship), ask(make(m, "g", "worker-reference", fallback="raise")), ship.fn is orig


def test_replacing_an_admitted_callable_raises(env, mod):
    raised, picks, worker_is_ship = admission_cell(mod)
    assert raised is not None and "fixed for its life" in raised
    assert all(p == (("kernel", tuple(x + 1 for x in INPUTS)), tuple(x + 1 for x in INPUTS)) for p in picks)
    assert worker_is_ship


def test_replacing_a_refused_callable_raises(env, mod, monkeypatch):
    raised, first, again, fresh_g, kept = refusal_cell(mod, monkeypatch)
    assert raised is not None and kept
    assert (first, again, fresh_g) == ("kernel-not-compilable", "kernel-not-compilable", "compiler-unavailable")


def test_control_fn_assignable_is_red(env, mod, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "remote_fn_assignable")
    raised, picks, worker_is_ship = admission_cell(mod)
    assert raised is None and not worker_is_ship  # the assignment went through; the worker kept `f`
    # the OLD admission: the kernel computes f while the oracle is g -- a silent wrong value
    assert all(p[0] == ("kernel", tuple(x + 1 for x in INPUTS)) and p[1] == tuple(x + 2 for x in INPUTS)
               for p in picks)
    fresh()
    raised, first, again, fresh_g, kept = refusal_cell(mod, monkeypatch)
    assert raised is None and not kept
    assert again == first == "kernel-not-compilable" != fresh_g == "compiler-unavailable"  # the OLD refusal


def test_control_fn_assignable_turns_exactly_its_rows_red(env, mod, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "remote_fn_assignable")
    red = []
    for row in ROWS:
        fresh()
        if not _green(boundary_row(mod, *row)):
            red.append(row)
    want = [r for r in ROWS if r[0] in ("assign fn", "setattr fn")]
    assert red == want, (len(red), len(want), [r for r in red if r not in want][:5])


# ---- the flag and the received name, as the worker's UDF reads them from its shipment
DECO_SRC = """
def entry(fn):
    return fn


@entry
def d(x: int) -> int:
    return x * 2 + 1
"""


@pytest.mark.parametrize("decorated", [True, False])
@pytest.mark.parametrize("side", SIDES[1:])
def test_the_decorated_flag_is_the_shipments(env, tmp_path, decorated, side):
    """A decorated `def` is bound only when the shipment says an entry decorator handed it over (`decorated=True`);
    the worker's UDF follows the shipment's flag, on both pickling paths."""
    name = f"oc_deco_{next(_SEQ)}"
    (tmp_path / f"{name}.py").write_text(textwrap.dedent(DECO_SRC), encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        importlib.invalidate_caches()
        m = importlib.import_module(name)
        ship = make(m, "d", side, decorated=decorated)
        assert ship.decorated is decorated and ship.udf._decorated is decorated
        got, oracle = decision(ship)
        assert oracle == tuple(x * 2 + 1 for x in INPUTS)
        if decorated:
            assert got == ("kernel", oracle)
        else:
            assert got[0] == "refused" and got[1] in E.COMPILE_REASONS
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop(name, None)
        linecache.clearcache()


def test_a_worker_reports_the_name_it_received(env, mod):
    """On a worker, `name` is the kernel name the driver sent, whatever the callable's state does there later; on the
    driver it is the name bound to the callable's state now."""
    w = make(mod, "f", "worker-value")
    assert w.name == "f"
    w.fn.__code__ = mod.g.__code__.replace(co_name="g")
    assert w.name == "f" and w.text is not None and "x + 2" in w.text  # the bundle follows the state; the name does not
    d = make(mod, "f", "worker-value")
    d2 = R.Shipment(d.fn)  # a driver shipment of the worker's copy
    d.fn.__code__ = mod.g.__code__.replace(co_name="g")
    assert d2.name == "g"
