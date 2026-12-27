"""#638: a `Shipment` and its `WorkerUdf` hold ONE frozen state, immutable by construction (the element of an
`itertools.repeat` base, a tuple of immutables, properties over it, exact-class admission, a read-only fallback). Witnesses: the four internal-mutation paths and
their sibling (P1-P5), the construction / restore / strict-view behaviours the frozen layer must keep exactly as
before (evaluation order, one read of each foreign value, diagnostics, metadata), the structural properties, and the
transport round trips.

Each witness fails with a `RED[<id>]: <observed>` message that names the OBSERVED effect (for a path: the write took
effect on exactly the field it names, every sibling field kept), so a fault that breaks something else is told apart
from one that reopens the path.
"""
from __future__ import annotations

import copy
import importlib
import inspect
import itertools
import json
import linecache
import os
import pickle
import re
import sys
import textwrap
import threading
import time
import warnings

import pytest

from conftest import gate_import

cloudpickle = gate_import("cloudpickle")

from m3_common import engine_env  # noqa: E402,F401
from pythscribe.data import engine as E  # noqa: E402
from pythscribe.data import flink  # noqa: E402
from pythscribe.data import remote as R  # noqa: E402
from _sealed_patch import class_patch as _class_patch, unsealed  # noqa: E402

_SEQ = itertools.count()
SRC = '''
def f(x: int) -> int:
    """f adds one."""
    return x + 1


def g(x: int) -> int:
    return x + 2


def bad(x: float) -> list:
    return [x]


def worse(x: float) -> list:
    return [x, x]
'''
INPUTS = (1, -3, 0, 2 ** 40)
ROWS: list = []  # (#638 sweep) one row per witness observation, dumped when PYTHSCRIBE_SWEEP8_ROWS is set


def _row(**kw):
    ROWS.append(kw)
    out = os.environ.get("PYTHSCRIBE_SWEEP8_ROWS")
    if out:
        import json

        with open(out, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(kw, default=repr, sort_keys=True) + "\n")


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
def nojit(allow_fallback, monkeypatch):
    """The compiler unavailable (the suite's default): every request refuses with `compiler-unavailable`."""
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")
    fresh()
    yield
    fresh()


@pytest.fixture
def mod(tmp_path):
    name = f"m638_{next(_SEQ)}"
    (tmp_path / f"{name}.py").write_text(textwrap.dedent(SRC), encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    importlib.invalidate_caches()
    linecache.clearcache()
    m = importlib.import_module(name)
    m.__file_path__ = tmp_path / f"{name}.py"
    yield m
    sys.path.remove(str(tmp_path))
    sys.modules.pop(name, None)
    linecache.clearcache()


def worker(ship):
    return pickle.loads(cloudpickle.dumps(ship))


def decide(ship):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            k, why = ship.kernel(["int"], entry="t638")
        except Exception as e:  # noqa: BLE001 -- the refusal IS the observable
            return ("raised", type(e).__name__, getattr(e, "reason", None))
    return ("kernel",) if k is not None else ("refused", why)


def state_of(ship):
    """Every field a shipment's decision reads, and its worker's (when built)."""
    u = ship._udf
    out = {"fn": ship.fn, "options": dict(ship.options), "decorated": ship.decorated, "kind": ship.kind,
           "received": ship._received}
    if u is not None:
        out.update(w_fn=u.python_fn, w_fallback=u.fallback, w_fuel=u.fuel, w_skip=u.skip_nulls,
                   w_kind=u.entry_kind, w_ship=u._ship)
    return out


def changed(before, after):
    return sorted(k for k in before if not (after.get(k) is before[k] or after.get(k) == before[k]))


# ---- P1-P5: the issue's paths (main: each OPENS; here each is refused or inert)
def _p1_dict(ship, m):
    ship.udf.__dict__["python_fn"] = m.g


def _p3_fallback(ship, m):
    ship.udf.fallback = "raise"


def _p4_reinstall(ship, m):
    ship._udf = ship.udf.under(fallback="raise")


def _p5_view(ship, m):
    ship.udf.under(fallback="raise").python_fn = m.g


PATHS = {  # id -> (write, the field it would change, the exception class that refuses it, or None when inert)
    "p1_dict": (_p1_dict, "w_fn", None),
    "p3_fallback": (_p3_fallback, "w_fallback", AttributeError),
    "p4_reinstall": (_p4_reinstall, "w_fallback", AttributeError),
}


@pytest.mark.parametrize("pid", list(PATHS))
@pytest.mark.parametrize("side", ["driver", "worker"])
def test_638_issue_paths_are_closed(env, mod, pid, side):
    ship = R.Shipment(mod.f, fallback="python")
    ship = worker(ship) if side == "worker" else ship
    want = decide(ship)
    before = state_of(ship)
    write, field, exc = PATHS[pid]
    try:
        write(ship, mod)
        raised = None
    except Exception as e:  # noqa: BLE001
        raised = e
    after = state_of(ship)
    diff = changed(before, after)
    _row(test="paths", pid=pid, side=side, raised=type(raised).__name__ if raised else None, changed=diff,
         decision=decide(ship), want=want)
    if diff == [field]:
        red(pid, f"opened {field}; siblings kept")
    assert not diff, (pid, diff)
    assert (exc is None and raised is None) or isinstance(raised, exc), (pid, raised)
    assert ship.udf.python_fn is ship.fn and ship.udf.fallback == ship.options["fallback"]
    assert decide(ship) == want


def test_638_strict_view_is_sealed(env, mod):
    """P5 (sibling): the strict view `under` caches on the worker is frozen like it (main: a plain writable
    `WasmUdf`), shares the worker's records, and is never the shipment's own UDF."""
    ship = worker(R.Shipment(mod.f))
    u = ship.udf
    v = u.under(fallback="raise")
    assert v is not u and v.fallback == "raise" and u.fallback == "python" and v.python_fn is ship.fn
    assert v is u.under(fallback="raise") and v._verdicts is u._verdicts and isinstance(v, E.WasmUdf)
    assert E.udf_for(u, fallback="raise") is v
    try:
        _p5_view(ship, mod)
        raised = None
    except AttributeError as e:
        raised = e
    _row(test="view", raised=type(raised).__name__ if raised else None, view_fn=v.python_fn.__name__)
    if raised is None and v.python_fn is mod.g and u.python_fn is ship.fn and v._verdicts is u._verdicts:
        red("p5_view", "opened view python_fn; siblings kept")
    assert raised is not None and v.python_fn is ship.fn
    for name in ("python_fn", "fallback", "skip_nulls", "fuel", "_verdicts", "_ship", "_shipped", "_state",
                 "__class__"):
        with pytest.raises(AttributeError):
            setattr(v, name, mod.g)


class _Hook:
    """A mixin that skips `__init_subclass__`: defining the subclass succeeds; ADMISSION refuses it."""

    def __init_subclass__(cls, **kw):
        pass


def test_638_subclasses_are_refused(env, mod):
    """P2: `class S(Shipment)` is refused at definition; one that skips `__init_subclass__` through a preceding mixin
    is refused at construction, restore and worker build (exact-class admission)."""
    for base in (R.Shipment, R.WorkerUdf, R._State):
        with pytest.raises(TypeError):
            type("S", (base,), {"fn": property(lambda self: mod.g)})
    S = type("S", (_Hook, R.Shipment), {"fn": property(lambda self: mod.g)})
    W = type("W", (_Hook, R.WorkerUdf), {})
    ship = R.Shipment(mod.f)
    opened = []
    for what, call in (("construct", lambda: S(mod.f)),
                       ("restore", lambda: R._shipment(S, ship._state, None)),
                       ("worker", lambda: W(ship)),
                       ("worker-of", lambda: R.WorkerUdf(itertools.repeat.__new__(S, itertools.repeat.__next__(ship))))):
        try:
            call()
            opened.append(what)
        except TypeError:
            pass
    _row(test="subclass", opened=opened)
    if opened:
        red("p2_subclass", f"admitted: {opened}")


# ---- the RED marker: printed only with the OBSERVED effect
def red(rid: str, observed: str):
    pytest.fail(f"RED[{rid}]: {observed}", pytrace=False)


def outcome(call):
    """(exception type name, message) of `call()`, or (None, repr(result))."""
    try:
        r = call()
    except Exception as e:  # noqa: BLE001
        return type(e).__name__, str(e)
    return None, repr(r)


def want_raise(rid, call, exc, match):
    import re

    name, msg = outcome(call)
    if name != exc or re.search(match, msg) is None:
        red(rid, f"{name}: {msg[:160]}")


# ---- structure
def test_638_structure(env, mod):
    ship = worker(R.Shipment(mod.f, fuel=7))
    u = ship.udf
    if hasattr(ship, "__dict__"):
        red("no_dict", "the shipment has an instance __dict__")
    assert type(ship._state) is R._State and u._state is ship._state
    assert u.python_fn is ship._state.fn is ship.fn
    st = ship._state
    assert (st.fn, st.decorated, st.kind, st.received, st.worker) == tuple(st)[:1] + tuple(st)[2:]
    assert dict(st.options) == dict(st[1]) == dict(ship.options) and type(st[1]) is tuple
    assert all(type(p) is tuple for p in st[1])  # immutables all the way down: (key, value) pairs
    with pytest.raises(AttributeError):
        object.__setattr__(ship._state, "fn", mod.g)  # a tuple: no item can be rebound
    with pytest.raises(TypeError):
        ship._state[0] = mod.g
    with pytest.raises(TypeError):
        pickle.dumps(ship._state)
    for name in ("python_fn", "fallback", "skip_nulls", "fuel", "_verdicts", "_ship", "_shipped", "_decorated",
                 "_entry_kind", "entry_kind", "_state", "__class__"):
        with pytest.raises(AttributeError):  # (a write of the value held is main's constructor's: it changes nothing)
            setattr(u, name, mod.g)
        with pytest.raises(AttributeError):
            delattr(u, name)
    for name in ("fallback", "fuel", "skip_nulls", "_ship", "_state", "_entry_kind"):
        u.__dict__[name] = "planted"  # inert: the class's data descriptor is read first
    got = (u.fallback, u.fuel, u.skip_nulls, u._ship is ship, u.entry_kind, u._state is ship._state)
    if got != ("python", 7, True, True, None, True):
        red("w_dict", f"a worker dict entry shadows a frozen field: {got}")
    u.compiles += 1  # the per-call counters stay writable (the local `WasmUdf`'s)
    with pytest.raises(AttributeError):
        ship.__class__ = R.Shipment
    import weakref

    assert weakref.ref(ship)() is ship


# ---- behaviours the frozen layer keeps exactly (construction, restore, strict view, local UDFs)
def _restore(state):
    return R._restore_shipment(state)  # (the restore `Shipment.__reduce__` names: pickle, copy and deepcopy)


def test_638_restore_validates_options(env, mod):
    """a restored record's options go through main's validation and normalisation."""
    st = R.Shipment(mod.f).__getstate__()
    want_raise("restore_validates", lambda: _restore(dict(st, options=dict(st["options"], fallback="bogus"))).udf,
               "ValueError", "bogus")
    w = _restore(dict(st, options=dict(st["options"], fallback=None, skip_nulls=0)))
    if (w.udf.fallback, w.udf.skip_nulls) != ("python", False):
        red("restore_validates", f"restored raw: {(w.udf.fallback, w.udf.skip_nulls)}")


def test_638_foreign_worker_diagnostics(env, mod):
    """main's "built from this shipment only" for a foreign worker, the shipment itself, and a candidate
    whose `_state` raises; the shipment's own worker (or None) is refused as a replacement."""
    ship, other = worker(R.Shipment(mod.f)), worker(R.Shipment(mod.g))

    class Odd:
        @property
        def _state(self):
            raise LookupError("read")

    for cand in (other.udf, worker(R.Shipment(mod.f)).udf, ship, Odd()):
        def put(c=cand):
            ship._udf = c
        want_raise("foreign_worker", put, "AttributeError", "built from this shipment only")
    for cand in (None, ship.udf):
        def put(c=cand):
            ship._udf = c
        want_raise("foreign_worker", put, "AttributeError", "built once")


def test_638_wire_options_one_read(env, mod):
    """the wire options are copied once with `dict(options)` (main): a dict subclass's `__getitem__` is not
    consulted; a defaultdict's default does not supply a missing key; a list of pairs restores."""
    import collections

    st = R.Shipment(mod.f).__getstate__()

    class Lying(dict):
        def __getitem__(self, k):
            return "python" if k == "fallback" else dict.__getitem__(self, k)

    got = outcome(lambda: _restore(dict(st, options=Lying(fallback="raise", fuel=None, skip_nulls=True))).udf.fallback)
    if got != (None, "'raise'"):
        red("wire_one_copy", f"the wire mapping's __getitem__ was consulted: {got}")
    want_raise("wire_one_copy", lambda: _restore(dict(st, options=collections.defaultdict(
        type(None), fuel=7, skip_nulls=True))).udf, "KeyError", "fallback")
    got = outcome(lambda: _restore(dict(st, options=[("fallback", "python"), ("fuel", None),
                                                     ("skip_nulls", True)])).udf.fallback)
    if got != (None, "'python'"):
        red("wire_one_copy", f"pairs: {got}")


def test_638_received_text_with_empty_name(env, mod, tmp_path):
    """a worker whose callable has no locatable source binds the driver's text under the RESOLVED name when the
    wire name is None or ""."""
    ns: dict = {}
    text = "def plus(x: int) -> int:\n    return x + 1\n"
    exec(compile(text, str(tmp_path / "gone_638.py"), "exec"), ns)
    st = R.Shipment(ns["plus"]).__getstate__()
    for name in (None, ""):
        got = decide(_restore(dict(st, name=name, text=text)))
        if got != ("kernel",):
            red("empty_wire_name", f"wire name {name!r}: {got}")


class _NameRaises:
    @property
    def __name__(self):
        raise LookupError("name read")


def test_638_construction_order(env, mod):
    """callable and option validation precede the name read (main's order)."""
    want_raise("construction_order", lambda: R.Shipment(_NameRaises()), "TypeError", "is not callable")

    class C(_NameRaises):
        def __call__(self, x):
            return x

    want_raise("construction_order", lambda: flink.scalar_adapter(C(), fallback="xyz"), "ValueError", "xyz")


def test_638_second_restore_reports_already_carries(env, mod):
    """a second `__setstate__` on a live shipment reports the replacement before validating its options."""
    ship = worker(R.Shipment(mod.f))
    st = dict(ship.__getstate__(), options={"fallback": "bogus", "fuel": None, "skip_nulls": True})
    want_raise("second_restore", lambda: ship.__setstate__(st), "AttributeError", "already carries `f`")


class _Once(str):
    """A str subclass equal to its value on its FIRST `==` against that value only; `!=` is str's own."""

    def __new__(cls, v, then=None):
        s = str.__new__(cls, v)
        s.n, s.then = 0, then
        return s

    def __eq__(self, other):
        if not str.__eq__(self, other):
            return False
        self.n += 1
        if self.n > 1:
            if self.then is not None:
                raise self.then
            return False
        return True

    __hash__ = str.__hash__


def test_638_strict_predicate_order(nojit, mod):
    """main's `mode != "raise"` (str's `__ne__`) selects the strict view for a "raise" whose `__eq__` holds once;
    the strict view then refuses where the original would fall back."""
    ship = worker(R.Shipment(mod.f))
    for u in (ship.udf, E.WasmUdf(mod.f)):
        v = E.udf_for(u, fallback=_Once("raise"))
        if v is u or v.fallback != "raise":
            red("strict_operator", f"{type(u).__name__}: the original view was kept (fallback {v.fallback!r})")
        want_raise("strict_operator", lambda: v(5), "WasmEngineRefusal", "")


def test_638_fallback_validated_once(env, mod):
    """driver construction compares `fallback` once (a second comparison raises)."""
    for make_ in (R.Shipment, flink.scalar_adapter, flink.vectorized_adapter):
        got = outcome(lambda: make_(mod.f, fallback=_Once("python", LookupError("fallback compared twice"))))
        if got[0] is not None:
            red("fallback_once", f"{make_.__name__}: {got[0]}: {got[1]}")


def test_638_wire_keys_looked_up_once(env, mod):
    """a wire option KEY that raises on its second comparison is consulted once per worker field."""
    st = R.Shipment(mod.f).__getstate__()
    for key, val, read in (("fuel", 7, lambda u: u.fuel), ("fallback", "raise", lambda u: u.fallback),
                           ("skip_nulls", False, lambda u: u.skip_nulls)):
        opts = {"fallback": "python", "fuel": None, "skip_nulls": True}
        del opts[key]
        opts[_Once(key, LookupError("key compared twice"))] = val
        got = outcome(lambda: read(_restore(dict(st, options=opts)).udf))
        if got != (None, repr(val)):
            red("keys_once", f"{key}: {got[0]}: {got[1]}")


class _Name(str):
    """True on its first truth test only."""

    def __new__(cls, v):
        s = str.__new__(cls, v)
        s.n = 0
        return s

    def __bool__(self):
        self.n += 1
        return self.n == 1


def test_638_worker_name_two_decisions(env, mod):
    """main's two name decisions, in order: the wire name (truthy once), then the engine's own."""
    st = R.Shipment(mod.f).__getstate__()
    w = _restore(dict(st, name=_Name("alias")))
    if (w.udf.name, w.udf._shipped[0]) != ("f", "alias"):
        red("name_order", f"name {w.udf.name!r}, shipped {w.udf._shipped[0]!r}")


class _Doc:
    """A callable whose `__doc__` raises on its second read."""

    __name__ = "docd"

    def __init__(self):
        self.n = 0

    def __call__(self, x):
        return x

    @property
    def __doc__(self):
        self.n += 1
        if self.n > 1:
            raise LookupError("doc read twice")
        return "doc once"


def test_638_strict_view_keeps_binding_and_metadata(env, mod):
    """the strict view keeps the worker's binding (the source is gone after the first request) and its
    captured metadata (the callable's `__doc__` is not read again)."""
    ship = worker(R.Shipment(mod.f))
    assert decide(ship) == ("kernel",)
    os.remove(mod.__file_path__)
    linecache.clearcache()
    got = outcome(lambda: ship.udf.under(fallback="raise").kernel(["int"]) is not None)
    if got != (None, "True"):
        red("view_binding", f"the strict view lost the binding: {got[0]}: {got[1][:120]}")
    d = _Doc()
    got = outcome(lambda: R.Shipment(d).udf.under(fallback="raise").__doc__)
    if got != (None, "'doc once'") or d.n != 1:
        red("view_binding", f"the strict view re-read the metadata: {got}, reads {d.n}")


def test_638_worker_exposes_the_callables_doc(env, mod):
    """`inspect.getdoc` of a worker UDF is its callable's."""
    got = (inspect.getdoc(flink.scalar_adapter(abs).udf), inspect.getdoc(worker(R.Shipment(mod.f)).udf))
    if got != (inspect.getdoc(abs), "f adds one."):
        red("worker_doc", f"getdoc {got[1]!r}")


def test_638_report_keys_per_instance(nojit, mod):
    """a local `WasmUdf` subclass with a class-level `_report_keys` still reports each function's calls."""
    class Local(E.WasmUdf):
        _report_keys = {}

    E.fallback_report(reset=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert Local(mod.f)(4) == 5 and Local(mod.g)(4) == 6
    calls = {r["function"].rsplit(".", 1)[-1]: r["calls"] for r in E.fallback_report(reset=True)}
    if (calls.get("f"), calls.get("g")) != (1, 1):
        red("report_keys", f"report {calls}")


def test_638_local_subclass_dispatch(env, mod):
    """names a local subclass defines are not called by the engine (no method name was added)."""
    class Local(E.WasmUdf):
        def _init_runtime(self):
            raise AssertionError("dispatched")

        def _needs_strict_view(self, *a):
            return False

    got = outcome(lambda: Local(mod.f).under(fallback="raise").fallback)
    if got != (None, "'raise'"):
        red("local_dispatch", f"{got[0]}: {got[1]}")


# ---- transport round trips
@pytest.mark.parametrize("proto", range(pickle.HIGHEST_PROTOCOL + 1))
def test_638_pickle_protocols(env, mod, proto):
    ship = R.Shipment(mod.f, fuel=7, skip_nulls=False)
    w = pickle.loads(pickle.dumps(ship, protocol=proto))
    assert type(w) is R.Shipment and w.fn is mod.f and dict(w.options) == dict(ship.options) and w._worker
    assert w.udf.python_fn is mod.f and w.udf.fuel == 7 and w.udf.skip_nulls is False and decide(w) == ("kernel",)


@pytest.mark.parametrize("how", ["copy", "deepcopy", "reship"])
def test_638_copies(env, mod, how):
    ship = worker(R.Shipment(mod.f))
    other = {"copy": copy.copy, "deepcopy": copy.deepcopy, "reship": lambda s: worker(worker(s))}[how](ship)
    assert other is not ship and other._state is not ship._state and other.udf.python_fn is other.fn
    assert decide(other) == decide(ship)


def test_638_concurrent_first_use_publishes_once(env, mod):
    """Two threads both see the empty slot before either locks: one worker is built and published."""
    sh = worker(R.Shipment(mod.f))
    slot = R.Shipment.__dict__["_udf"]
    seen, empty, built = threading.local(), threading.Barrier(2), []
    init = R.WorkerUdf.__init__

    def read_then_meet(ship):
        u = slot.__get__(ship, R.Shipment)
        if u is None and not getattr(seen, "met", False):
            seen.met = True
            empty.wait(timeout=10)
        return u

    def counted(self, ship):
        time.sleep(0.2)  # a slow build: a second reader that is not held off by the lock sees the slot still empty
        init(self, ship)
        built.append(self)

    # (test instrumentation through the metatype: the sealed classes refuse a class-level write, #638)
    with _class_patch(R.Shipment, "_udf", property(read_then_meet, slot.__set__)), \
            _class_patch(R.WorkerUdf, "__init__", counted):
        got: list = []
        ts = [threading.Thread(target=lambda: got.append(sh.udf)) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(timeout=20)
    assert len(got) == 2
    if len(built) != 1 or got[0] is not got[1]:
        red("publish_once", f"{len(built)} workers built, the readers got {'one' if got[0] is got[1] else 'two'}")
    assert got[0] is sh.udf


def test_638_under_keeps_its_validation(env, mod):
    """`under` on a shipment's worker and on a local UDF: the option is validated, a conflicting fuel / skip_nulls is
    refused, an already strict UDF is its own strict view."""
    for u in (worker(R.Shipment(mod.f, fuel=3)).udf, E.WasmUdf(mod.f, fuel=3)):
        want_raise("under_checks", lambda: u.under(fallback="bogus"), "ValueError", "bogus")
        want_raise("under_checks", lambda: u.under(fuel=5), "ValueError", "conflict")
        want_raise("under_checks", lambda: u.under(skip_nulls=False), "ValueError", "conflict")
        if u.under(fuel=3) is not u or u.under() is not u:
            red("under_checks", "a compatible request built a view")
    for s in (worker(R.Shipment(mod.f, fallback="raise")).udf, E.WasmUdf(mod.f, fallback="raise")):
        if s.under(fallback="raise") is not s:
            red("under_checks", f"{type(s).__name__}: an already strict UDF got a second strict view")


def test_638_worker_refusal_messages(env, mod):
    """The callable's refusal keeps its wording; the other fixed fields name the field and the way to change it."""
    u = worker(R.Shipment(mod.f)).udf

    def put():
        u.python_fn = mod.g

    def drop():
        del u.python_fn

    def put_fb():
        u.fallback = "raise"

    def drop_fb():
        del u.fallback

    want_raise("messages", put, "AttributeError", "runs its shipment's callable for its whole life; it cannot be "
               r"replaced \(a different callable is a different Shipment\)")
    want_raise("messages", drop, "AttributeError", "runs its shipment's callable for its whole life; it cannot be deleted$")
    want_raise("messages", put_fb, "AttributeError", r"keeps `fallback` for its whole life; it cannot be replaced \(a "
               r"stricter policy is `under\(fallback=\"raise\"\)`")
    want_raise("messages", drop_fb, "AttributeError", "keeps `fallback` for its whole life; it cannot be deleted")


def test_638_sealed_base_admits_only_its_two_classes(env, mod):
    """Only the transport's own worker and view classes derive from the sealed base: the same name in another module,
    or another name in the transport's module, is refused at definition."""
    for name, module in (("WorkerUdf", __name__), ("_StrictView", __name__), ("Other", R.__name__)):
        got = outcome(lambda: type(name, (R._Sealed,), {"__module__": module}))
        if got[0] != "TypeError":
            red("sealed_base", f"{module}.{name} defined: {got}")


def test_638_shipment_refusal_messages(env, mod):
    """A shipment's inputs, private names included, keep main's wording for a write and a delete; any other name is
    refused as not an attribute of a shipment."""
    ship = R.Shipment(mod.f)
    for name in ("fn", "_fn", "_options", "_state"):
        def put(n=name):
            setattr(ship, n, mod.g)

        def drop(n=name):
            delattr(ship, n)

        want_raise("ship_messages", put, "AttributeError", rf"`{name}` of .* is fixed for its life \(one callable per "
                   r"shipment\); build a new Shipment instead")
        want_raise("ship_messages", drop, "AttributeError", rf"`{name}` of .* is fixed for its life \(one callable "
                   r"per shipment\); it cannot be deleted")


def test_638_no_vacant_shipment(env):
    """No shipment exists without its state: the unpickler restores through `_restore_shipment` (`__reduce__`), and
    `Shipment.__new__` without a callable is refused (no vacant instance exists for a later `__setstate__` to
    write)."""
    got = outcome(lambda: R.Shipment.__new__(R.Shipment))
    if got[0] != "TypeError":
        red("vacant", f"{got}")
    assert R.Shipment.__reduce__(R.Shipment(abs))[0] is R._restore_shipment


def test_638_foreign_worker_in_the_slot_is_refused(env, mod):
    """A worker of another shipment placed in the slot beneath the class's guard is refused at hand-out, not served."""
    ship, other = worker(R.Shipment(mod.f)), worker(R.Shipment(mod.g))
    R.Shipment.__dict__["_udf"].__set__(ship, other.udf)
    got = outcome(lambda: ship.udf)
    if got[0] != "WasmInternalError" or "did not build" not in got[1]:
        red("slot_foreign", f"served {got}")


def test_638_strict_view_counts_from_zero(env, mod):
    """The strict view is a fresh UDF for reporting: its counters start at zero, whatever its worker counted."""
    u = worker(R.Shipment(mod.f)).udf
    u.compiles = u.batch_crossings = u.batch_rows = u.fallbacks = 3
    v = u.under(fallback="raise")
    got = (v.compiles, v.batch_crossings, v.batch_rows, v.fallbacks)
    if got != (0, 0, 0, 0):
        red("view_counters", f"the view starts at {got}")


def test_638_state_does_not_travel_alone(env, mod):
    """A shipment's state travels only inside its shipment (whose restore validates it)."""
    st = R.Shipment(mod.f)._state
    for proto in range(pickle.HIGHEST_PROTOCOL + 1):
        got = outcome(lambda p=proto: pickle.dumps(st, p))
        if got[0] != "TypeError":
            red("state_pickle", f"protocol {proto}: {got[0]}")


def test_638_construction_writes_its_shipments_values(env, mod, monkeypatch):
    """The base constructor's writes of the shared fields must be the shipment's own values: a different value is
    refused, never silently dropped."""
    ship = worker(R.Shipment(mod.f))
    init = E.WasmUdf.__init__

    def init_then_swap(self, *a, **k):
        init(self, *a, **k)
        self.python_fn = mod.g

    monkeypatch.setattr(E.WasmUdf, "__init__", init_then_swap)
    want_raise("construction_writes", lambda: ship.udf, "AttributeError", "cannot be replaced")


def test_638_worker_per_call_state_stays_deletable(env, mod):
    """Only the fixed fields are guarded: a per-call attribute of the worker (its captured reason, a counter) is
    deleted as on main's `WasmUdf`."""
    u = worker(R.Shipment(mod.f)).udf
    u.note = 1
    got = outcome(lambda: delattr(u, "note"))
    if got[0] is not None or hasattr(u, "note"):
        red("per_call_delete", f"{got[0]}: {got[1][:80]}")


# ---- EVERY write path to the frozen state, one row each. A row writes through its path, then compares everything
# a decision reads (`observe`) with what it read before; a path that changes any of it prints
# `RED[w_<id>]: <the fields changed>`. Each row's paired negative control plants the storage or the check that row
# depends on.
class _Twin(E.WasmUdf, itertools.repeat):
    """A layout-compatible class a raw `object.__class__` store can put beneath a worker: it serves another
    callable and the permissive policy from the instance dict."""

    python_fn = property(lambda self: self.__dict__["twin_fn"])
    fallback = property(lambda self: "python")


def observe(ship):
    """Everything a decision about `ship` reads: its inputs, its worker's fixed fields, the worker's strict view,
    and the hand-out itself."""
    out = {"fn": ship.fn, "options": dict(ship.options), "decorated": ship.decorated, "kind": ship.kind,
           "received": ship._received}
    try:
        u = ship.udf
    except Exception as e:  # noqa: BLE001 -- a refused hand-out is an observation
        out["handout"] = ("refused", type(e).__name__)
        return out
    out["handout"] = type(u).__name__
    try:
        out.update(w_fn=u.python_fn, w_fallback=u.fallback, w_fuel=u.fuel, w_skip=u.skip_nulls,
                   w_kind=u.entry_kind, w_ship=u._ship)
    except AttributeError as e:  # (a served object that is no worker of this shipment)
        out["w_fields"] = ("missing", str(e))
        return out
    try:
        v = u.under(fallback="raise")
        out["view"] = (type(v).__name__, v.python_fn, v.fallback, v.skip_nulls, v.fuel, v._verdicts is u._verdicts)
    except AttributeError as e:  # (the per-call state destroyed, as on main: `_lock` gone)
        out["view"] = ("broken", str(e))
    return out


def _w1_reinit(ship, m):
    ship.udf.__init__(R.Shipment(abs))  # (the constructor re-entered with another shipment's values)


def _w1b_base_init(ship, m):
    try:
        E.WasmUdf.__init__(ship.udf, m.g, fallback="raise", fuel=9)  # (main's constructor, beneath the worker's)
    except AttributeError:
        pass


def _w2_object_setattr(ship, m):
    u = ship.udf
    for name, val in (("_w_fallback", "raise"), ("fallback", "raise"), ("python_fn", m.g), ("fuel", 9),
                      ("skip_nulls", False)):
        try:
            object.__setattr__(u, name, val)  # (object's own store, on every fixed field)
        except AttributeError:
            pass


def _w3_dict(ship, m):
    u = ship.udf
    u.__dict__.update(python_fn=m.g, fallback="raise", fuel=9, skip_nulls=False, _state=None, _ship=None)


def _w4_dict_replaced(ship, m):
    ship.udf.__dict__ = {"python_fn": m.g, "fallback": "raise"}  # (the `__dict__` getset's own setter)


def _w5_crafted_view(ship, m):
    u = ship.udf
    el = itertools.repeat.__next__(u)  # (the worker's element: readable, a tuple)
    crafted = (m.g, "python") + el[2:R._BASE] + (el,)  # linked to the worker, serving another callable
    u.__dict__["_strict_view"] = R._StrictView.__new__(R._StrictView, crafted)


def _w6_slot_udf(ship, m):
    other = worker(R.Shipment(m.g))
    R.Shipment.__dict__["_udf"].__set__(ship, other.udf)  # (the slot's member descriptor, beneath `__setattr__`)


def _w7_class_raw(ship, m):
    u = ship.udf
    u.__dict__["twin_fn"] = m.g
    object.__dict__["__class__"].__set__(u, _Twin)  # (object's own `__class__` setter: the layouts are compatible)


def _w8_class_attr(ship, m):
    for put in (lambda u: setattr(u, "__class__", _Twin), lambda u: object.__setattr__(u, "__class__", _Twin)):
        try:
            put(ship.udf)
        except AttributeError:
            pass


def _w9_setstate(ship, m):
    try:
        ship.__setstate__(R.Shipment(m.g).__getstate__())
    except AttributeError:
        pass


def _w10_ship_init(ship, m):
    try:
        ship.__init__(m.g, fallback="raise")
    except AttributeError:
        pass


def _w11_built_reset(ship, m):
    R.Shipment.__dict__["_built"].__set__(ship, False)  # (the first-call flag, reset through its slot descriptor)
    try:
        ship.__init__(m.g, fallback="raise")  # (another callable: not the arguments `__new__` was given)
    except AttributeError:
        pass


def _w12_options_referent(ship, m):
    import gc

    for d in gc.get_referents(ship.options):  # (the dict behind the read-only view, reached by the collector)
        if isinstance(d, dict):
            d["fallback"] = "raise"
            d["fuel"] = 9


def _w13_copies(ship, m):
    for how in (copy.copy, copy.deepcopy, lambda s: pickle.loads(pickle.dumps(s))):
        c = how(ship)
        if c is ship or c._state is ship._state:
            raise AssertionError("a copy shares its original's state")
        try:
            object.__setattr__(c, "fn", m.g)
        except AttributeError:
            pass
    for what in (ship.udf, ship._state):
        for how in (copy.copy, copy.deepcopy, pickle.dumps):
            try:
                how(what)
            except TypeError:
                continue
            raise AssertionError(f"{type(what).__name__} copied by itself")


R2 = {  # id -> write
    "w1_reinit": _w1_reinit, "w1b_base_init": _w1b_base_init, "w2_object_setattr": _w2_object_setattr,
    "w3_dict": _w3_dict, "w4_dict_replaced": _w4_dict_replaced, "w5_crafted_view": _w5_crafted_view,
    "w6_slot_udf": _w6_slot_udf, "w7_class_raw": _w7_class_raw, "w8_class_attr": _w8_class_attr,
    "w9_setstate": _w9_setstate, "w10_ship_init": _w10_ship_init, "w11_built_reset": _w11_built_reset,
    "w12_options_referent": _w12_options_referent, "w13_copies": _w13_copies,
}
REFUSED_AT_HANDOUT = {"w6_slot_udf"}  # (beneath every guard: the hand-out refuses the swapped worker)
REFUSED_AT_WRITE = {"w7_class_raw": "TypeError"}  # (the raw `__class__` setter: refused before it writes)
BREAKS = {"w4_dict_replaced"}  # (a replaced instance dict loses the per-call state -- the lock -- exactly as on main:
#                                 the fixed fields are unchanged and nothing else is served)


@pytest.mark.parametrize("wid", list(R2))
@pytest.mark.parametrize("side", ["driver", "worker"])
def test_638_w_write_paths(env, mod, wid, side):
    ship = R.Shipment(mod.f, fallback="python")
    ship = worker(ship) if side == "worker" else ship
    want = decide(ship)
    ship.udf.under(fallback="raise")  # (the strict view cached: the crafted-view path replaces it)
    before = observe(ship)
    try:
        R2[wid](ship, mod)
        raised = None
    except Exception as e:  # noqa: BLE001 -- a refusal is an observation
        raised = e
    after = observe(ship)
    diff = changed(before, after)
    _row(test="w_paths", wid=wid, side=side, raised=type(raised).__name__ if raised else None, changed=diff,
         handout=after.get("handout"))
    if wid in REFUSED_AT_HANDOUT:
        if after.get("handout") != ("refused", "WasmInternalError"):
            red(f"w_{wid}", f"served {after.get('handout')!r}")
        return
    if wid in REFUSED_AT_WRITE and (raised is None or type(raised).__name__ != REFUSED_AT_WRITE[wid]):
        red(f"w_{wid}", f"not refused at the write: {type(raised).__name__ if raised else None}")
    if wid in BREAKS and diff == ["view"] and after["view"][0] == "broken":
        diff = []
    if diff:
        red(f"w_{wid}", f"changed {diff}")
    if isinstance(raised, AssertionError):
        red(f"w_{wid}", str(raised))
    assert ship.udf.python_fn is ship.fn and ship.udf.fallback == ship.options["fallback"] == "python"
    if wid not in BREAKS:
        assert decide(ship) == want


@pytest.mark.parametrize("wid", ["w1_reinit", "w9_setstate", "w10_ship_init"])
def test_638_w_reentry_is_refused(env, mod, wid):
    """A re-entry is refused before it writes (not silently accepted): the worker's `__init__` on another shipment,
    and the shipment's `__setstate__` / `__init__` on another callable."""
    ship = worker(R.Shipment(mod.f))
    call = {"w1_reinit": lambda: ship.udf.__init__(R.Shipment(abs)),
            "w9_setstate": lambda: ship.__setstate__(R.Shipment(mod.g).__getstate__()),
            "w10_ship_init": lambda: ship.__init__(mod.g)}[wid]
    got = outcome(call)
    if got[0] not in ("TypeError", "AttributeError"):
        red(f"w_{wid}_refused", f"accepted: {got}")


def test_638_w_class_writes_are_refused(env, mod):
    """`obj.__class__ = X` and `object.__setattr__(obj, "__class__", X)` are refused at the write, on the worker,
    its strict view and the shipment."""
    ship = worker(R.Shipment(mod.f))
    for obj in (ship.udf, ship.udf.under(fallback="raise"), ship):
        for put in (lambda o: setattr(o, "__class__", _Twin), lambda o: object.__setattr__(o, "__class__", _Twin)):
            got = outcome(lambda: put(obj))
            if got[0] != "AttributeError" or type(obj) is _Twin:
                red("w_class_write", f"{type(obj).__name__}: {got}")


def test_638_w_every_descriptor_enumerated(env, mod):
    """The write paths above are all there are: every data descriptor on the worker's, the view's and the shipment's
    MRO is a property of the frozen layer, a `__dict__` / `__weakref__` getset, a shipment slot (`_udf`, `_first`,
    `_built`: per-process, admitted or inert), or object's `__class__` (shadowed by the frozen layer's property)."""
    import types as T

    kinds = {}
    for cls in (R.WorkerUdf, R._StrictView, R.Shipment):
        for k in cls.__mro__:
            for n, v in vars(k).items():
                if isinstance(v, (T.MemberDescriptorType, T.GetSetDescriptorType)):
                    kinds.setdefault((cls.__name__, n), set()).add(k.__name__)
    allowed = {"__dict__", "__weakref__", "__class__", "_udf", "_first", "_built"}
    extra = sorted(f"{c}.{n}" for c, n in kinds if n not in allowed)
    if extra:
        red("w_descriptors", f"unenumerated descriptors {extra}")
    for cls in (R.WorkerUdf, R._StrictView, R.Shipment):
        if type(inspect.getattr_static(cls, "__class__")) is not property:
            red("w_descriptors", f"{cls.__name__}.__class__ is object's own setter")


def test_638_w_repeat_protocol_closed(env, mod):
    """The `itertools.repeat` base's own protocol gives main's answers on a shipment, its worker and the view (not
    iterable, not an iterator, no length hint) and exposes no writer of the element (3.14's repeat has no
    `__setstate__`; the reduce is the transport's own)."""
    import operator

    ship = worker(R.Shipment(mod.f))
    for obj in (ship, ship.udf, ship.udf.under(fallback="raise")):
        got = (outcome(lambda: iter(obj))[0], outcome(lambda: next(obj))[0], operator.length_hint(obj, -7),
               hasattr(obj, "__setstate__") and type(obj) is not R.Shipment)
        if got != ("TypeError", "TypeError", -7, False):
            red("w_repeat_protocol", f"{type(obj).__name__}: {got}")


# ---- one witness per behaviour of the element layer that no path row above isolates (each named by the RED marker
# its paired negative control prints)
def test_638_w_wire_fallback_read_once(env, mod):
    """A restored worker reads a wire `fallback` that is a str subclass ONCE: the base constructor gets the plain
    mode (`_plain_mode`, by `str.__eq__`), so the subclass's `__eq__` is not run a second time."""
    st = R.Shipment(mod.f).__getstate__()
    once = _Once("raise", LookupError("fallback compared twice"))
    got = outcome(lambda: _restore(dict(st, options=dict(st["options"], fallback=once))).udf)
    if got[0] is not None:
        red("w_fallback_once", f"{got[0]}: {got[1][:100]}")


def test_638_w_read_only_fields_keep_their_wording_and_doc(env, mod):
    u = worker(R.Shipment(mod.f)).udf

    def put():
        u.entry_kind = "K1"

    want_raise("w_read_only_message", put, "AttributeError", "keeps `entry_kind` for its whole life; it cannot be "
               "replaced")
    doc = inspect.getattr_static(R.WorkerUdf, "entry_kind").__doc__ or ""
    if not doc.startswith("The entry's kind"):
        red("w_read_only_doc", f"entry_kind doc {doc!r}")


def test_638_w_cached_view_is_the_derived_one(env, mod):
    """A cached strict view is admitted only when EVERY item of its element is the derived one, by identity: an
    equal-but-different item (`skip_nulls=1` for True) or a different policy item is rebuilt."""
    u = worker(R.Shipment(mod.f)).udf
    el = itertools.repeat.__next__(u)
    for name, crafted, read in (
            ("equal_item", el[:1] + ("raise", 1) + el[3:R._BASE] + (el,), lambda v: v.skip_nulls is True),
            ("policy", el[:R._BASE] + (el,), lambda v: v.fallback == "raise")):
        u.__dict__["_strict_view"] = R._StrictView.__new__(R._StrictView, crafted)
        v = u.under(fallback="raise")
        if not read(v):
            red(f"w_view_{name}", f"the crafted view was admitted ({v.skip_nulls!r}, {v.fallback!r})")


def test_638_w_class_reads_its_own(env, mod):
    ship = worker(R.Shipment(mod.f))
    got = (ship.udf.__class__, ship.udf.under(fallback="raise").__class__, ship.__class__)
    if got != (R.WorkerUdf, R._StrictView, R.Shipment):
        red("w_class_read", f"{got}")


def test_638_w_strict_view_construction_is_refused(env, mod):
    u = worker(R.Shipment(mod.f)).udf
    el = itertools.repeat.__next__(u)
    good = el[:1] + ("raise",) + el[2:R._BASE] + (el,)
    V = type("V", (_Hook, R._StrictView), {})
    v = u.under(fallback="raise")
    for name, call in (("element", lambda: R._StrictView.__new__(R._StrictView, ("x",)) and None),
                       ("subclass", lambda: V.__new__(V, good) and None), ("init", lambda: v.__init__())):
        got = outcome(call)
        if got[0] != "TypeError":
            red(f"w_view_new_{name}", f"{got}")


def test_638_w_worker_init_admits_its_own_shipment_once(env, mod):
    """`WorkerUdf.__init__` on a fresh worker (`__new__` alone) refuses another shipment before any write; on a built
    one it refuses even its own (the per-call state is kept)."""
    ship, other = worker(R.Shipment(mod.f)), worker(R.Shipment(mod.g))
    fresh = R.WorkerUdf.__new__(R.WorkerUdf, ship)
    got = outcome(lambda: fresh.__init__(other))
    if got[0] != "TypeError" or fresh.python_fn is not mod.f:
        red("w_init_other", f"{got}, python_fn {fresh.python_fn.__name__}")
    u = ship.udf
    u.compiles = 3
    got = outcome(lambda: u.__init__(ship))
    if got[0] != "TypeError" or u.compiles != 3:
        red("w_init_again", f"{got}, compiles {u.compiles}")


def test_638_w_shipment_init_runs_once(env, mod):
    """The first `__init__` is `type.__call__`'s, with `__new__`'s own arguments; any other call -- other arguments
    on a fresh instance, or the same ones again -- is a replacement, refused with the build hint."""
    fresh = R.Shipment.__new__(R.Shipment, mod.f)
    want_raise("w_ship_init_other", lambda: fresh.__init__(mod.g), "AttributeError", "already carries `f`")
    ship = R.Shipment(mod.f)
    want_raise("w_ship_init_again", lambda: ship.__init__(mod.f), "AttributeError",
               r"already carries `f`; .*\(build a new Shipment\)")
    if R.Shipment(mod.f, skip_nulls=0).options["skip_nulls"] is not False:
        red("w_skip_nulls", "skip_nulls kept as given (main normalises it with bool)")


# ---- the sealed TYPES: class-level writes, every `__class__` route, the class getsets (RCA R3-1)
_TD = type.__dict__["__dict__"].__get__


def _sealed_names(cls):
    """The sealed names `cls` can be asked for (its MRO namespaces), sorted."""
    return sorted(n for n in R._seal_inventory() if R._on_type(cls, n) is not R._ABSENT)


def _guarded(name):
    """Whether `name` is sealed: the inventory, and in audit mode the metatype's descriptor of that name."""
    if name not in R._seal_inventory():
        return False
    return R._SEAL_MODE == "flag" or isinstance(_TD(R._SealedType).get(name), R._ClassName)


WORKER_FIXED = ("python_fn", "fallback", "skip_nulls", "fuel", "_verdicts", "_ship", "_shipped", "_decorated",
                "_entry_kind", "entry_kind", "_state")
SHIP_FIXED = ("fn", "options", "decorated", "kind", "_state", "_lock", "_sent", "_fn", "_options", "_decorated",
              "_kind", "_received", "_worker", "python_fn", "udf", "name", "text", "driver_refusal")
CLASS_ROUTES = {
    "attr": lambda c, n, v: exec(f"C.{n} = V", {"C": c, "V": v}),
    "setattr": lambda c, n, v: setattr(c, n, v),
    "type_setattr": lambda c, n, v: type.__setattr__(c, n, v),
    "del": lambda c, n, v: exec(f"del C.{n}", {"C": c}),
    "delattr": lambda c, n, v: delattr(c, n),
    "type_delattr": lambda c, n, v: type.__delattr__(c, n),
}


def _classes(ship):
    u = ship.udf
    v = u.under(fallback="raise")
    return {"Shipment": (R.Shipment, ship), "_Sealed": (R._Sealed, ship), "WorkerUdf": (type(u), ship),
            "_StrictView": (type(v), ship)}


@pytest.mark.parametrize("route", list(CLASS_ROUTES))
@pytest.mark.parametrize("side", ["driver", "worker"])
def test_638_r3_class_fixed_fields_refused(env, mod, route, side):
    """C1, every fixed field: a class-level write or delete through every route raises the immutable-type
    `TypeError`, leaves the class namespace entry in place, and changes no decision (the shipment's and its worker's
    fields, the strict view, the hand-out, the kernel verdict)."""
    ship = R.Shipment(mod.f, fallback="python")
    ship = worker(ship) if side == "worker" else ship
    want, before = decide(ship), observe(ship)
    opened = []
    for cname, (cls, _) in _classes(ship).items():
        for name in WORKER_FIXED if cname != "Shipment" else SHIP_FIXED:
            entry = R._on_type(cls, name)
            got = outcome(lambda: CLASS_ROUTES[route](cls, name, "raise"))
            try:
                after = observe(ship)
            except Exception as e:  # noqa: BLE001 -- a class that no longer serves its fields is a changed observation
                after = {"observe": repr(e)}
            diff = changed(before, after)
            _row(test="r3_class_fixed", side=side, route=route, cls=cname, name=name, raised=got[0], changed=diff)
            if got[0] != "TypeError" or R._on_type(cls, name) is not entry or diff:
                opened.append(f"{cname}.{name}: {got[0]} {diff}")
    if opened:
        red(f"r3_class_{route}", f"opened {opened[:6]} ({len(opened)})")
    if decide(ship) != want:
        red(f"r3_class_{route}", f"the decision changed: {want} -> {decide(ship)}")


@pytest.mark.parametrize("route", list(CLASS_ROUTES))
def test_638_r3_class_every_sealed_name_refused(env, mod, route):
    """Every name the metatype seals, on every sealed class it reaches (fixed fields, methods, class attributes,
    `WasmUdf`'s too): refused, the namespace entry kept. The inventory itself is checked against the classes: every
    non-special name in their MRO namespaces is sealed."""
    ship = worker(R.Shipment(mod.f))
    opened, missing = [], []
    for cname, (cls, _) in _classes(ship).items():
        for b in type.__dict__["__mro__"].__get__(cls):
            for n in _TD(b):
                if not R._special(n) and not _guarded(n):
                    missing.append(f"{cname}:{n}")
        for name in _sealed_names(cls):
            entry = R._on_type(cls, name)
            got = outcome(lambda: CLASS_ROUTES[route](cls, name, None))
            if got[0] != "TypeError" or R._on_type(cls, name) is not entry:
                opened.append(f"{cname}.{name}")
    _row(test="r3_class_names", route=route, opened=len(opened), missing=len(missing))
    if missing:
        red("r3_class_inventory", f"not sealed: {sorted(set(missing))[:8]}")
    if opened:
        red(f"r3_class_names_{route}", f"opened {opened[:8]} ({len(opened)})")


def test_638_r3_class_new_name(env, mod):
    """A name no sealed class has: the attribute syntax (`C.x = v`, `setattr`, `del`) refuses it (the metatype's
    `__setattr__` / `__delattr__`); `type.__setattr__` refuses it too under the immutable-type flag; in audit mode a
    name nothing reads is the documented residual (pinned: it writes the class dict, and is removed again here)."""
    ship = worker(R.Shipment(mod.f))
    opened = []
    for cname, (cls, _) in _classes(ship).items():
        for route in ("attr", "setattr", "del", "delattr"):
            got = outcome(lambda: CLASS_ROUTES[route](cls, "brand_new_name", 1))
            if got[0] != "TypeError" or "brand_new_name" in _TD(cls):
                opened.append(f"{cname} {route}: {got[0]}")
        got = outcome(lambda: type.__setattr__(cls, "brand_new_name", 1))
        pinned = (got[0], _TD(cls).get("brand_new_name"))
        if "brand_new_name" in _TD(cls):
            type.__delattr__(cls, "brand_new_name")
        if pinned != {"flag": ("TypeError", None), "audit": (None, 1)}[R._SEAL_MODE]:
            opened.append(f"{cname} pinned residual changed: {pinned}")
    _row(test="r3_class_new_name", opened=opened)
    if opened:
        red("r3_class_new_name", f"{opened}")


class _Syn(metaclass=R._SealedType):
    """A class of the sealed metatype with every kind of class attribute (the read port's branches)."""

    plain = 3
    prop = property(lambda self: 1)

    @classmethod
    def cm(cls):
        return cls

    @staticmethod
    def sm():
        return 0

    def meth(self):
        return self


def test_638_r3_class_read_port_branches():
    """`_ClassName.__get__` is `type_getattro`'s answer, branch by branch: the metatype's data descriptor (`__name__`,
    `__dict__`, `__class__`), its non-data attribute (`mro`), the class's own entries with their `__get__` (classmethod,
    staticmethod, function, property, a plain value, an inherited object method), and a missing name."""
    diffs = []
    for cls in (_Syn, R.WorkerUdf, R.Shipment):
        for name in ("__name__", "__dict__", "__class__", "__qualname__", "mro", "cm", "sm", "meth", "prop", "plain",
                     "__subclasshook__", "__init_subclass__", "nothing_here"):
            if isinstance(_TD(R._SealedType).get(name), R._ClassName):
                continue  # (installed: the reads test covers it with the oracle)
            want = outcome(lambda: getattr(cls, name))
            got = outcome(lambda: R._ClassName(name).__get__(cls, type(cls)))
            same = got[0] == want[0] and (got[0] is not None or got[1] == want[1])
            if not same:
                diffs.append(f"{cls.__name__}.{name}: {got} vs {want}")
    _row(test="r3_class_read_branches", diffs=diffs)
    if diffs:
        red("r3_class_read_branches", f"{diffs}")


def test_638_r3_class_reads_unchanged(env, mod):
    """A class-level READ of every sealed name answers what `type_getattro` answers without the metatype's entry
    (the oracle: the same read with the entry removed for the moment of the read)."""
    ship = worker(R.Shipment(mod.f))
    diffs = []
    meta = R._SealedType
    installed = [n for n in _TD(meta) if isinstance(_TD(meta)[n], R._ClassName)]
    if R._SEAL_MODE == "flag":
        # (no metatype entry is installed: every class read is `type_getattro`'s own)
        _row(test="r3_class_reads", mode="flag", installed=len(installed))
        if installed:
            red("r3_class_reads", f"flag mode installed metatype entries: {installed[:4]}")
        return
    for cname, (cls, _) in _classes(ship).items():
        for name in sorted(n for n in _TD(meta) if isinstance(_TD(meta)[n], R._ClassName)):
            got = outcome(lambda: getattr(cls, name))
            guard = _TD(meta)[name]
            type.__delattr__(meta, name)
            try:
                want = outcome(lambda: getattr(cls, name))
            finally:
                type.__setattr__(meta, name, guard)
            if got[0] != want[0] or (got[0] is None and got[1] != want[1]):
                diffs.append(f"{cname}.{name}: {got} vs {want}")
    _row(test="r3_class_reads", diffs=len(diffs))
    if diffs:
        red("r3_class_reads", f"{diffs[:4]} ({len(diffs)})")


class _MainTwin(E.WasmUdf):
    """A class built for MAIN's worker layout (main admitted the swap to it: C2')."""

    python_fn = property(lambda self: self.__dict__["twin_fn"])


class _ShipTwin(itertools.repeat):
    """A class with the shipment's layout (the same slots)."""

    __slots__ = ("_udf", "_first", "_built", "__weakref__")
    fn = property(lambda self: abs)


CLASS_SWAPS = {
    "attr": lambda o, X: setattr(o, "__class__", X),
    "object_setattr": lambda o, X: object.__setattr__(o, "__class__", X),
    "descriptor_set": lambda o, X: object.__dict__["__class__"].__set__(o, X),
}


@pytest.mark.parametrize("route", list(CLASS_SWAPS))
@pytest.mark.parametrize("target", ["worker", "view", "shipment"])
def test_638_r3_class_swap_refused(env, mod, route, target):
    """C2 / C2': `__class__` assignment of a sealed object, by every route, to every layout-compatible class (head's,
    main's, the shipment's): refused before it writes; the type, the callable and the decision unchanged."""
    ship = worker(R.Shipment(mod.f, fallback="python"))
    u = ship.udf
    v = u.under(fallback="raise")
    obj = {"worker": u, "view": v, "shipment": ship}[target]
    want, before = decide(ship), observe(ship)
    opened = []
    for X in (_Twin, _MainTwin, _ShipTwin):
        u.__dict__["twin_fn"] = mod.g
        got = outcome(lambda: CLASS_SWAPS[route](obj, X))
        kept = type(obj) is {"worker": R.WorkerUdf, "view": R._StrictView, "shipment": R.Shipment}[target]
        _row(test="r3_class_swap", route=route, target=target, to=X.__name__, raised=got[0], kept=kept)
        if got[0] not in ("TypeError", "AttributeError") or not kept:
            opened.append(f"{X.__name__}: {got}")
    if opened or changed(before, observe(ship)) or decide(ship) != want:
        red(f"r3_swap_{target}_{route}", f"{opened} changed {changed(before, observe(ship))}")


class _Meta2(type):
    """A metatype without the sealed one's descriptors (a class swapped to it would lose them)."""


GETSETS = {
    "class_attr": lambda c: setattr(c, "__class__", _Meta2),
    "class_type_setattr": lambda c: type.__setattr__(c, "__class__", _Meta2),
    "class_descriptor": lambda c: object.__dict__["__class__"].__set__(c, _Meta2),
    "bases_attr": lambda c: setattr(c, "__bases__", type.__dict__["__bases__"].__get__(c)[::-1]),
    "bases_type_setattr": lambda c: type.__setattr__(c, "__bases__", (object,)),
    "name": lambda c: type.__setattr__(c, "__name__", "Other"),
    "qualname": lambda c: type.__setattr__(c, "__qualname__", "Other"),
    "module": lambda c: type.__setattr__(c, "__module__", "other"),
    "doc": lambda c: type.__setattr__(c, "__doc__", "other"),
    "doc_del": lambda c: type.__delattr__(c, "__doc__"),
    "module_del": lambda c: type.__delattr__(c, "__module__"),
    "probed_name": lambda c: type.__setattr__(c, "_advised", 1),
    "type_getset_direct": lambda c: type.__dict__["__bases__"].__set__(c, (object,)),
}


@pytest.mark.parametrize("gid", list(GETSETS))
def test_638_r3_class_getsets_refused(env, mod, gid):
    """The class's own class (the metatype: its descriptors), its bases (its MRO), and the other audited getsets of
    every sealed class: refused, unchanged."""
    ship = worker(R.Shipment(mod.f))
    want = decide(ship)
    opened = []
    for cname, (cls, _) in _classes(ship).items():
        snap = (type(cls), type.__dict__["__bases__"].__get__(cls), type.__dict__["__mro__"].__get__(cls),
                type.__dict__["__name__"].__get__(cls), type.__dict__["__qualname__"].__get__(cls),
                _TD(cls).get("__module__"), _TD(cls).get("__doc__"))
        got = outcome(lambda: GETSETS[gid](cls))
        now = (type(cls), type.__dict__["__bases__"].__get__(cls), type.__dict__["__mro__"].__get__(cls),
               type.__dict__["__name__"].__get__(cls), type.__dict__["__qualname__"].__get__(cls),
               _TD(cls).get("__module__"), _TD(cls).get("__doc__"))
        _row(test="r3_getsets", gid=gid, cls=cname, raised=got[0], kept=now == snap)
        if got[0] != "TypeError" or now != snap:
            opened.append(f"{cname}: {got}")
    if opened or decide(ship) != want:
        red(f"r3_getset_{gid}", f"{opened}")


def test_638_r3_worker_state_names_are_sealed(env, mod):
    """Every name a worker (and its strict view) keeps in its instance dict after every entry -- a compiled kernel,
    a refusal routed to the oracle, the strict view, the fallback report, a direct call -- is sealed on the metatype
    (a class-level data descriptor of that name would shadow it) or is one of `type`'s own audited names."""
    ship = worker(R.Shipment(mod.bad, fallback="python"))
    good = worker(R.Shipment(mod.f, fallback="python"))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for sh in (ship, good):
            sh.kernel(["float"] if sh is ship else ["int"], entry="t638")
            try:
                sh.refuse(E._refuse("t638 refusal", "unsupported-construct"), entry="t638")
            except Exception:  # noqa: BLE001 -- the authority's verdict is not what this row reads
                pass
            sh.udf.under(fallback="raise")
            for u in (sh.udf, sh.udf.under(fallback="raise")):  # #823: the direct-call door keeps state too
                try:
                    u("t638")  # (a value not exactly an int / float / bool: `WasmUdf._scalar` -> `_uncompiled`)
                except Exception:  # noqa: BLE001 -- the call's outcome is not what this row reads
                    pass
    seen = set()
    for sh in (ship, good):
        u = sh.udf
        seen.update(vars(u))
        seen.update(vars(u.under(fallback="raise")))
    loose = sorted(n for n in seen if not _guarded(n) and not hasattr(type, n))
    _row(test="r3_state_names", names=sorted(seen), loose=loose)
    if loose:
        red("r3_state_names", f"not sealed: {loose}")


# pinned OUT-of-scope rows (owner 2026-12-08: documented in docs/known-limitations.md, no machinery). Each pins
# today's outcome, so a change in either direction is seen; each restores what it changed.
def test_638_r3_out_of_scope_pinned(env, mod):
    ship = worker(R.Shipment(mod.f, fallback="python"))
    u = ship.udf
    rows = {}
    # (1) a special-method name written at type level: refused by the immutable-type flag; in audit mode no metatype
    # descriptor can hold it and no audit event is raised (OPEN there)
    own = _TD(R.WorkerUdf).get("__repr__", R._ABSENT)
    got = outcome(lambda: type.__setattr__(R.WorkerUdf, "__repr__", lambda self: "patched"))
    rows["special_name"] = (got[0], repr(u) == "patched")
    with unsealed(R.WorkerUdf):
        if own is R._ABSENT:
            if "__repr__" in _TD(R.WorkerUdf):
                type.__delattr__(R.WorkerUdf, "__repr__")
        else:
            type.__setattr__(R.WorkerUdf, "__repr__", own)
    # (2) lifting the seal itself (clearing the flag with ctypes; in audit mode, removing the metaclass's
    # descriptor): the class write then passes (OPEN)
    own = _TD(R._Sealed)["fallback"]
    guard = _TD(R._SealedType).get("fallback")
    if guard is not None:
        type.__delattr__(R._SealedType, "fallback")
    try:
        with unsealed(R._Sealed):
            got = outcome(lambda: type.__setattr__(R._Sealed, "fallback", "raise"))
            rows["metaclass_write"] = (got[0], u.fallback)
            type.__setattr__(R._Sealed, "fallback", own)
    finally:
        if guard is not None:
            type.__setattr__(R._SealedType, "fallback", guard)
    # (3) gc.get_referents: the element is reachable, and immutable (a tuple of immutables)
    import gc

    rows["gc_referents"] = (any(t is itertools.repeat.__next__(u) for t in gc.get_referents(u)),
                            type(itertools.repeat.__next__(u)).__name__)
    # (4) replacing a function in a pythscribe module (the element reader): OPEN
    saved = R._ELEMENT
    R._ELEMENT = lambda self: (mod.g,) + saved(self)[1:]
    try:
        rows["module_function"] = (u.python_fn is mod.g,)
    finally:
        R._ELEMENT = saved
    # (5) the itertools.repeat base is visible to isinstance (no public API returns these objects)
    rows["isinstance_repeat"] = (isinstance(ship, itertools.repeat), isinstance(u, itertools.repeat))
    _row(test="r3_out_of_scope", **{k: list(v) for k, v in rows.items()})
    want = {"special_name": {"flag": ("TypeError", False), "audit": (None, True)}[R._SEAL_MODE], "metaclass_write": (None, "raise"), "gc_referents": (True, "tuple"),
            "module_function": (True,), "isinstance_repeat": (True, True)}
    if rows != want:
        red("r3_out_of_scope", f"pinned outcome changed: {rows} != {want}")
    assert u.fallback == "python" and repr(u) != "patched" and u.python_fn is mod.f


def test_638_r3_probed_names_are_sealed():
    """Every name the package probes with a default (`getattr(x, "name", default)`, `hasattr(x, "name")`) over
    `pythscribe/data/*.py` is in the seal's inventory (or is special: then, in audit mode, the residual of the
    known-limitations line)."""
    import ast
    import glob

    root = os.path.dirname(R.__file__)
    probed = set()
    for p in sorted(glob.glob(os.path.join(root, "*.py"))):
        with open(p, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("getattr", "hasattr") \
                    and len(n.args) >= 2 and isinstance(n.args[1], ast.Constant) and isinstance(n.args[1].value, str) \
                    and (n.func.id == "hasattr" or len(n.args) == 3):
                probed.add(n.args[1].value)
    loose = sorted(n for n in probed if not R._special(n) and not _guarded(n))
    _row(test="r3_probed_names", probed=len(probed), loose=loose)
    if not probed:
        red("r3_probed_names", "vacuous: no probe found")
    if loose:
        red("r3_probed_names", f"not sealed: {loose}")


def test_638_r3_seal_mode_is_the_flag():
    """On a build the flag is verified on (`engine._flag_build_refusal`: CPython 3.10-3.14, release, GIL, 64-bit) the
    classes are sealed by the immutable-type flag: confirmed on the sealed classes and their metatype (`__flags__`),
    and no audit hook is the seal (no metatype descriptor is installed). On any other build: the audit seal, the
    refusing condition recorded."""
    flags = {c.__name__: bool(c.__flags__ & E._IMMUTABLETYPE) for c in R._SEALED + (R._SealedType,)}
    installed = [n for n in _TD(R._SealedType) if isinstance(_TD(R._SealedType)[n], R._ClassName)]
    why = E._flag_build_refusal(E._build_facts())
    _row(test="r3_seal_mode", mode=R._SEAL_MODE, offset=R._FLAGS_AT, flags=flags, installed=len(installed), why=why)
    if why is not None:
        if R._SEAL_MODE != "audit" or any(flags.values()) or not installed or R._SEAL_WHY != why:
            red("r3_seal_mode", f"build refused ({why}) but mode {R._SEAL_MODE} why {R._SEAL_WHY} flags {flags}")
        return
    if R._SEAL_MODE != "flag" or not all(flags.values()) or installed:
        red("r3_seal_mode", f"mode {R._SEAL_MODE} flags {flags} installed {len(installed)}")


def test_638_r3_audit_mode_fallback():
    """Where the flag cannot be confirmed (`engine._type_flags_offset` answers None), the metatype's descriptors and
    the audit hook seal the classes: every r3 class test above, run in a fresh interpreter in that mode."""
    import subprocess
    import sys

    here = os.path.dirname(os.path.abspath(__file__))
    env = os.environ | dict(PYTHONPATH=os.pathsep.join([here, os.getcwd(), os.environ.get("PYTHONPATH", "")]))
    env.pop("PYTHSCRIBE_SWEEP8_ROWS", None)
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "_audit_mode",
                        "-k", "r3_class or r3_worker_state or r3_out_of_scope or r3_probed", os.path.abspath(__file__)],
                       capture_output=True, text=True, env=env, timeout=600)
    tail = p.stdout[-6000:]
    passed = re.search(r"(\d+) passed", tail)
    _row(test="r3_audit_mode", rc=p.returncode, passed=passed and int(passed.group(1)))
    if p.returncode != 0 or "audit-mode" not in p.stdout or not passed or int(passed.group(1)) < 40:
        reds = sorted(set(re.findall(r"RED\[[^\]]+\]", p.stdout)))
        red("r3_audit_mode", f"rc {p.returncode}, child markers {reds}: {tail[-3000:]}")


# ---------------------------------------------------------------- the seal-mode selection never aborts the import
# The immutable-type flag is an optimisation over the audit seal (`remote._seal_classes`): every way it can fail (an
# unverified build, an exception from any ctypes step, a word that is not the class's flags, a write that does not
# hold) selects the audit seal for ALL classes, and the #638 contract holds in that mode.

_R4_WITNESS = """
import sys

def policy(event, args):
    if event == "ctypes.cdata":
        raise PermissionError("raw address access denied")

sys.addaudithook(policy)
from pythscribe.data.remote import Shipment
print(Shipment(abs).udf.python_fn(-2))
from pythscribe.data import remote as R
u = Shipment(abs).udf
for route in (lambda: type.__setattr__(type(u), "fallback", "raise"), lambda: type.__delattr__(type(u), "python_fn"),
              lambda: object.__setattr__(u, "__class__", type("X", (type(u),), {}))):
    try:
        route()
        print("written")
    except (TypeError, AttributeError):
        print("refused")
print(R._SEAL_MODE, u.fallback, u.python_fn(-3))
"""


def _r4_env() -> dict:
    here = os.path.dirname(os.path.abspath(__file__))
    env = os.environ | dict(PYTHONPATH=os.pathsep.join([here, os.getcwd(), os.environ.get("PYTHONPATH", "")]))
    env.pop("PYTHSCRIBE_SWEEP8_ROWS", None)
    return env


def test_638_r4_codex_witness_imports():
    """The review's witness: an audit hook refusing `ctypes.cdata` (a legitimate policy) must not abort the import;
    the transport answers 2 and is sealed by audit, every class-level route refused."""
    import subprocess

    p = subprocess.run([sys.executable, "-c", _R4_WITNESS], capture_output=True, text=True, env=_r4_env(), timeout=300)
    lines = p.stdout.split()
    _row(test="r4_codex_witness", rc=p.returncode, out=lines, err=p.stderr[-400:])
    if p.returncode != 0 or lines != ["2", "refused", "refused", "refused", "audit", "python", "3"]:
        red("r4_codex_witness", f"rc {p.returncode}, out {lines}, err {p.stderr[-800:]}")


def test_638_r4_seal_all_or_nothing():
    """In whichever mode this interpreter chose: flag mode flags every sealed class and the metatype and installs no
    descriptor; audit mode flags none, installs the descriptors and records why; the read-back's throwaway name is
    on no class; a shipment answers."""
    classes = R._SEALED + (R._SealedType,)
    flags = {c.__name__: bool(c.__flags__ & E._IMMUTABLETYPE) for c in classes}
    installed = sum(isinstance(v, R._ClassName) for v in _TD(R._SealedType).values())
    leaked = [c.__name__ for c in classes if R._SEAL_PROBE_NAME in _TD(c)]
    answer = R.Shipment(abs).udf.python_fn(-2)
    hook = R._audit_hook_unconfirmed()  # None: the seal's audit hook is installed and answers
    _row(test="r4_all_or_nothing", mode=R._SEAL_MODE, at=R._FLAGS_AT, why=R._SEAL_WHY, flags=flags,
         installed=installed, leaked=leaked, answer=answer, hook=hook)
    if R._SEAL_MODE == "flag":  # (no process-wide hook in flag mode)
        ok = (all(flags.values()) and isinstance(R._FLAGS_AT, int) and not installed and R._SEAL_WHY is None
              and hook is not None)
    else:
        ok = (R._SEAL_MODE == "audit" and not any(flags.values()) and R._FLAGS_AT is None and installed > 0
              and isinstance(R._SEAL_WHY, str) and R._SEAL_WHY != "" and hook is None)
    if not ok or leaked or answer != 2:
        red("r4_all_or_nothing", f"mode {R._SEAL_MODE} at {R._FLAGS_AT} why {R._SEAL_WHY} flags {flags} "
                                 f"installed {installed} leaked {leaked} answer {answer} hook {hook}")


_R4_VERIFIED = {"implementation": "cpython", "version": (3, 14), "debug": False, "free_threaded": False,
                "pointer_bits": 64}


def test_638_r4_build_gate_rows():
    """`engine._flag_build_refusal` over every condition alone and every pair (the first refusing condition in the
    gate's order wins); this interpreter's facts have every key (its mode is `test_638_r3_seal_mode_is_the_flag`)."""
    order = ("implementation", "version", "debug", "free_threaded", "pointer_bits")
    off = {"implementation": "pypy", "version": (3, 9), "debug": True, "free_threaded": True, "pointer_bits": 32}
    reason = {"implementation": "implementation", "version": "version", "debug": "debug",
              "free_threaded": "free-threaded", "pointer_bits": "pointer-width"}
    bad = []
    cases = [((), None)]
    cases += [((k,), reason[k]) for k in order]
    cases += [((a, b), reason[a]) for i, a in enumerate(order) for b in order[i + 1:]]
    for keys, want in cases:
        facts = dict(_R4_VERIFIED, **{k: off[k] for k in keys})
        got = E._flag_build_refusal(facts)
        if got != want:
            bad.append((keys, want, got))
    versions = [((3, 15), "version"), ((3, 14), None), ((2, 7), "version"), ([3, 14], None), ((3, 9), "version"),
                ((4, 10), "version"), ([3, 12], None)]
    versions += [((3, m), None) for m in range(10, 15)]  # every supported released minor (`test_638_r5_minors_*`)
    for v, want in versions:
        got = E._flag_build_refusal(dict(_R4_VERIFIED, version=v))
        if got != want:
            bad.append((v, want, got))
    here = E._build_facts()
    _row(test="r4_build_gate", cases=len(cases) + len(versions), bad=bad, here=here)
    if bad or set(here) != set(order):
        red("r4_build_gate", f"bad {bad}, this interpreter {here}")


def test_638_r4_build_facts_rows(monkeypatch):
    """`engine._build_facts` reads each fact from the interpreter: each simulated in turn (`sysconfig`'s `Py_DEBUG` /
    `Py_GIL_DISABLED`, `sys.gettotalrefcount`, `sys.maxsize`, `sys.version_info`, `sys.implementation`)."""
    import sysconfig
    import types

    real = sysconfig.get_config_var
    rows = {}
    for var, key in (("Py_DEBUG", "debug"), ("Py_GIL_DISABLED", "free_threaded")):
        with monkeypatch.context() as m:
            m.setattr(sysconfig, "get_config_var", lambda name, var=var: 1 if name == var else real(name))
            rows[key] = E._build_facts()[key]
    with monkeypatch.context() as m:
        m.setattr(sys, "gettotalrefcount", lambda: 0, raising=False)
        rows["refcount_debug"] = E._build_facts()["debug"]
    with monkeypatch.context() as m:
        m.setattr(sys, "maxsize", 2**31 - 1)
        rows["pointer_bits"] = E._build_facts()["pointer_bits"]
    with monkeypatch.context() as m:
        m.setattr(sys, "version_info", (3, 15, 0, "final", 0))
        rows["version"] = E._build_facts()["version"]
    with monkeypatch.context() as m:
        m.setattr(sys, "implementation", types.SimpleNamespace(name="pypy"))
        rows["implementation"] = E._build_facts()["implementation"]
    here = E._build_facts()
    want = {"debug": True, "free_threaded": True, "refcount_debug": True, "pointer_bits": 32, "version": (3, 15),
            "implementation": "pypy"}
    _row(test="r4_build_facts", rows=rows, here=here)
    if rows != want or set(here) != set(_R4_VERIFIED):
        red("r4_build_facts", f"{rows} != {want}, or this interpreter {here}")


class _R4FakeWord:
    def __init__(self, value):
        self.value = value


def test_638_r4_flag_holds_rows():
    """`remote._flag_holds` on throwaway classes: a word that does not read back, `__flags__` that does not report the
    bit, a class that still accepts a write (the throwaway name is deleted again), and a real flagged class."""
    bit = E._IMMUTABLETYPE
    rows = {}
    c = type("_R4Probe", (), {})
    rows["word_differs"] = R._flag_holds(c, _R4FakeWord(c.__flags__), c.__flags__ | bit)
    rows["flags_differ"] = R._flag_holds(c, _R4FakeWord(c.__flags__ | bit), c.__flags__ | bit)
    rows["write_accepted"] = R._flag_holds(c, _R4FakeWord(c.__flags__), c.__flags__)
    rows["probe_name_left"] = R._SEAL_PROBE_NAME in _TD(c)
    if R._SEAL_MODE == "flag":
        import ctypes

        d = type("_R4Flagged", (), {})
        word = ctypes.c_ulong.from_address(id(d) + R._FLAGS_AT)
        old = word.value
        word.value = old | bit
        try:
            rows["real_flag"] = R._flag_holds(d, word, old | bit)
            rows["word_differs_flag_set"] = R._flag_holds(d, _R4FakeWord(old), old | bit)
            rows["flags_differ_flag_set"] = R._flag_holds(d, _R4FakeWord(old | bit | 1 << 30), old | bit | 1 << 30)
        finally:
            word.value = old
        rows["real_restored"] = d.__flags__ == old
    _row(test="r4_flag_holds", rows=rows)
    want = {"word_differs": False, "flags_differ": False, "write_accepted": False, "probe_name_left": False}
    if R._SEAL_MODE == "flag":
        want.update(real_flag=True, real_restored=True, word_differs_flag_set=False, flags_differ_flag_set=False)
    if rows != want:
        red("r4_flag_holds", f"{rows} != {want}")


def test_638_r4_seal_by_flag_refuses_a_flagged_word(monkeypatch):
    """The pre-write check: a word that is not its class's unflagged flags makes the seal write nothing
    (`_SealUnconfirmed` before any write) and leaves every flag as it was. Flag mode: a second seal of the production
    classes (their words already carry the bit). Any other mode (no production word is flagged, and none may be):
    the same check on throwaway classes, at offset 0 (the reference count, never a type's flags)."""
    if R._SEAL_MODE == "flag":
        classes, at = R._SEALED + (R._SealedType,), R._FLAGS_AT
    else:
        meta = type("_R4Meta", (type,), {})
        classes = tuple(meta(f"_R4Seal{i}", (), {}) for i in range(4)) + (meta,)
        monkeypatch.setattr(R, "_SEALED", classes[:4])
        monkeypatch.setattr(R, "_SealedType", meta)
        at = 0
    before = [c.__flags__ for c in classes]
    got = outcome(lambda: R._seal_by_flag(at))
    after = [c.__flags__ for c in classes]
    _row(test="r4_second_seal", mode=R._SEAL_MODE, got=got, same=before == after)
    if got[0] != "_SealUnconfirmed" or "is not its flags" not in got[1] or before != after:
        red("r4_second_seal", f"{got}, flags unchanged {before == after}")


def test_638_r4_flag_failure_selects_audit():
    """Every forced failure of the flag (`_seal_inject.INJECTIONS`), each in a fresh interpreter: the import succeeds,
    the audit seal is selected for all classes with the expected reason (an injection acting after the build gate
    expects its own reason only where the gate admits this build), and the round-3 class tests plus the
    all-or-nothing row pass in that interpreter."""
    import subprocess

    from _seal_inject import BUILD, INJECTIONS

    gate = E._flag_build_refusal(E._build_facts())  # (this build's own answer: an injection after the gate sees it)
    failures = []
    for name, why in sorted(INJECTIONS.items()):
        why = why if name in BUILD or gate is None else gate
        env = dict(_r4_env(), PYTHSCRIBE_SEAL_INJECT=name)
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "_seal_inject",
                            "-k", "r3_class or r3_worker_state or r3_out_of_scope or r3_probed or r4_seal_all_or_nothing",
                            os.path.abspath(__file__)], capture_output=True, text=True, env=env, timeout=600)
        tail = p.stdout[-6000:]
        passed = re.search(r"(\d+) passed", tail)
        summary = re.search(r"seal: (\w+)-mode inject=(\w+) why=(.*)", p.stdout)
        ok = (p.returncode == 0 and passed and int(passed.group(1)) >= 40 and summary is not None
              and summary.group(1) == "audit" and summary.group(2) == name and summary.group(3).startswith(why))
        _row(test="r4_flag_failure", inject=name, rc=p.returncode, passed=passed and int(passed.group(1)),
             summary=summary and summary.group(0))
        if not ok:
            reds = sorted(set(re.findall(r"RED\[[^\]]+\]", p.stdout)))
            failures.append(f"{name}: rc {p.returncode}, summary {summary and summary.group(0)}, markers {reds}, "
                            f"{(p.stdout + p.stderr)[-1500:]}")
    if failures:
        red("r4_flag_failure", " || ".join(failures))


def test_638_r4_probe_declines_rows(monkeypatch):
    """`engine._type_flags_offset` answers None (never a write) off CPython, without ctypes, and when no word is
    confirmed (here: the bit it tries is 0, so no `type.__setattr__` is ever refused); each throwaway word restored."""
    import types

    rows = {}
    with monkeypatch.context() as m:
        m.setattr(sys, "implementation", types.SimpleNamespace(name="pypy"))
        rows["implementation"] = E._type_flags_offset()
    with monkeypatch.context() as m:
        m.setitem(sys.modules, "ctypes", None)  # (`import ctypes` raises ImportError)
        rows["no_ctypes"] = E._type_flags_offset()
    with monkeypatch.context() as m:
        m.setattr(E, "_IMMUTABLETYPE", 0)
        rows["unconfirmed"] = E._type_flags_offset()
    rows["confirmed_here"] = E._type_flags_offset() == R._FLAGS_AT if R._SEAL_MODE == "flag" else None
    _row(test="r4_probe_declines", rows=rows)
    want = {"implementation": None, "no_ctypes": None, "unconfirmed": None,
            "confirmed_here": True if R._SEAL_MODE == "flag" else None}
    if rows != want:
        red("r4_probe_declines", f"{rows} != {want}")


# ---------------------------------------------------------------- every seal mode the selector reports is confirmed
# `sys.addaudithook` adds nothing, silently, when an installed hook raises an `Exception` on its `sys.addaudithook`
# event; the audit seal counts only once its hook refuses the guarded write on its own probe
# (`remote._audit_hook_unconfirmed`, #673). With neither the flag nor the hook, the mode is "refused": the import
# succeeds and no shipment is built, new or unpickled.

_R5_CHILD = r"""
import itertools, json, os, pickle, sys

DENY = set(os.environ["R5_DENY"].split(","))


def policy(event, args):
    if event in DENY or ("pythscribe.*" in DENY and event.startswith("pythscribe.")):
        raise RuntimeError(f"{event} denied by policy")


sys.addaudithook(policy)
from pythscribe.data import engine as E, remote as R

out = {"mode": R._SEAL_MODE, "why": R._SEAL_WHY}


def attempt(f):
    try:
        f()
        return "accepted"
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {e}"


if R._SEAL_MODE == "refused":
    out["new"] = attempt(lambda: R.Shipment(abs))
    out["restored"] = attempt(lambda: pickle.loads(bytes.fromhex(os.environ["R5_PICKLE"])))
else:
    u = R.Shipment(abs).udf

    class Other(E.WasmUdf, itertools.repeat):
        __slots__ = ()
        python_fn = property(lambda s: (lambda x: 98))

    out["raw_class"] = attempt(lambda: object.__dict__["__class__"].__set__(u, Other))
    out["class_name"] = attempt(lambda: type.__dict__["__name__"].__set__(type(u), "Renamed"))
    out["fixed_field"] = attempt(lambda: type.__setattr__(type(u), "fallback", "raise"))
    out["answers"] = [type(u).__name__, u.python_fn(-2), u.fallback]
print("R5" + json.dumps(out))
"""


def test_638_r5_seal_confirmed_under_policies():
    """Audit policies installed before the import, each in a fresh interpreter: a veto of further hooks alone (the
    flag seals on a verified build; else no seal can be confirmed), the veto plus a `ctypes.cdata` denial (refused),
    the denial alone (the audit seal, its hook confirmed), an earlier hook refusing every `pythscribe.*` event (#673
    N3: the confirmation is the guarded `object.__setattr__` event, which that hook admits: sealed by audit). Sealed:
    every route refused, the decisions 2 / "python". Refused: a new shipment and an unpickled one both raise the named
    error."""
    import pickle
    import subprocess

    flag_ok = R._SEAL_MODE == "flag"  # (this build's own selection, without a policy)
    blob = pickle.dumps(R.Shipment(abs)).hex()
    want = {"sys.addaudithook": "flag" if flag_ok else "refused",
            "ctypes.cdata,sys.addaudithook": "refused",
            "ctypes.cdata": "audit",
            "ctypes.cdata,pythscribe.*": "audit",
            "pythscribe.*": "flag" if flag_ok else "refused"}
    bad = []
    for deny, mode in want.items():
        env = dict(_r4_env(), R5_DENY=deny, R5_PICKLE=blob)
        p = subprocess.run([sys.executable, "-c", _R5_CHILD], capture_output=True, text=True, env=env, timeout=300)
        got = next((json.loads(line[2:]) for line in p.stdout.splitlines() if line.startswith("R5{")), None)
        _row(test="r5_policies", deny=deny, want=mode, rc=p.returncode, got=got, err=p.stderr[-300:])
        if p.returncode != 0 or got is None or got["mode"] != mode:
            bad.append((deny, mode, p.returncode, got, p.stderr[-600:]))
            continue
        if mode == "refused":
            ok = all(got[k].startswith("RuntimeError: engine=wasm: a Shipment cannot be built in this process")
                     and "audit hook unconfirmed" in got[k] for k in ("new", "restored"))
        else:
            ok = (got["answers"] == ["WorkerUdf", 2, "python"]
                  and all(got[k].startswith("TypeError") for k in ("raw_class", "class_name", "fixed_field")))
        if not ok:
            bad.append((deny, mode, got))
    if bad:
        red("r5_policies", f"{bad}")


def _r5_minors_drift(minors: tuple, requires: str) -> list:
    """Problems of the verified-minor set against `requires-python` (">=3.N"): its floor is the declared floor, it is
    contiguous, and it ends at 3.14 (the newest released minor the flag was verified on)."""
    m = re.fullmatch(r">=\s*3\.(\d+)", requires.strip())
    if m is None:
        return [f"requires-python {requires!r} is not '>=3.N'"]
    problems = []
    if not minors or minors[0] != (3, int(m.group(1))):
        problems.append(f"floor {minors[:1]} != requires-python {requires}")
    if list(minors) != [(3, n) for n in range(minors[0][1], minors[0][1] + len(minors))] if minors else True:
        problems.append(f"not contiguous: {minors}")
    if not minors or minors[-1] != (3, 14):
        problems.append(f"newest {minors[-1:]} != (3, 14)")
    return problems


def test_638_r5_minors_verified_floor():
    """`engine._FLAG_VERIFIED_MINORS` is every released minor `pyproject.toml` admits (3.10-3.14); planted controls
    (a raised floor, a gap, a newer unverified minor, a malformed bound) are each reported."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    text = open(os.path.join(root, "pyproject.toml"), encoding="utf-8").read()
    requires = re.search(r'^requires-python\s*=\s*"([^"]*)"', text, re.M).group(1)
    got = _r5_minors_drift(E._FLAG_VERIFIED_MINORS, requires)
    v = E._FLAG_VERIFIED_MINORS
    plants = {"floor_raised": _r5_minors_drift(v[1:], requires), "gap": _r5_minors_drift(v[:2] + v[3:], requires),
              "unverified_newer": _r5_minors_drift(v + ((3, 15),), requires),
              "bound_malformed": _r5_minors_drift(v, "~=3.10")}
    _row(test="r5_minors", requires=requires, minors=v, got=got, plants=plants)
    if got or not all(plants.values()):
        red("r5_minors", f"real {got}, plants {plants}")
