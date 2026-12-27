"""What runs inside an engine handler (`pythscribe/data/engine.py`), executed.

The class gate (`test_relprep3_route_sweep.py`) checks every call written in an `except` / `finally` body against its
allow-list. These rows check, at run time, the sites that gate decides:

  * The statements that reach the user's code run AFTER their handler, with a plain local set inside it: `udf_for`
    builds the `WasmUdf` of an unhashable callable (its constructor reads the callable's attributes), `kernel_kind`
    asks `_declares_element` (it reads the callable's signature), and the two `rerun`s test the user's exception
    against the kernel's class (`isinstance` reads a non-instance's `__class__`). No hook of the user's object runs
    while the engine's exception is handled, and an exception it raises carries exactly the context CPython gives it
    at that point in the caller (the engine's own exception is not part of it). Generated: the hook raises an
    exception with each history (fresh; a pre-set context; a context cycle; `from None`; a cause; the caller's
    handled exception; thrown into a suspended generator; a future's stored exception; raised in a nested handler of
    the caller's; a `__str__` that rewrites its own context) x the caller's state (nothing handled / one handled);
    the reference is the same hook called directly by the caller.
  * The type name read in a handler goes through `type`'s own getset (`engine._TYPE_NAME`): a metaclass's
    `__getattribute__` / `__name__` property never runs.
  * Everything else stays as CPython decides it inside the handler: a `WasmEngineRefusal` subclass carrying
    `compiler_replaced=True` is re-raised unchanged, an `OSError` subclass reports its own text, the pickle gate's
    refusal keeps the unit's refusal as its context, `_k2_handed_a_series` re-raises the caller's refusal with its own
    as context and its traceback holds both of its raises, and `_ContentSeal._arm`'s cleanup runs in its handler (an
    exception from `close()` has the arming exception as its context).
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import textwrap
import traceback

import pytest

from pythscribe import decorators as D
from pythscribe.data import engine as E

HOOKS: list = []  # (hook, the exception handled when it ran)


def _hook(name):
    HOOKS.append((name, sys.exc_info()[1]))


class _Meta(type):
    def __getattribute__(cls, n):
        _hook(f"meta.__getattribute__({n})")
        return type.__getattribute__(cls, n)

    def __instancecheck__(cls, x):
        _hook("meta.__instancecheck__")
        return type.__instancecheck__(cls, x)


class MetaError(Exception, metaclass=_Meta):
    pass


class AttrError(Exception):
    def __getattribute__(self, n):
        _hook(f"__getattribute__({n})")
        return object.__getattribute__(self, n)


class Replaced(D.WasmEngineRefusal):
    """A user subclass of the engine's refusal carrying `compiler_replaced`."""


class Missing(OSError):
    """A user subclass of OSError."""


class Outer(Exception):
    pass


def _engine_handled(caught):
    """The hooks that ran while the engine's caught exception was the handled one (inside its handler)."""
    return [h for h, handled in HOOKS if handled is caught]


# ------------------------------------------------------------------ the moved statements: the histories, generated
# (LookupError: `_declares_element` answers False for the TypeError / ValueError of an unreadable signature)
def _preset():
    x = LookupError("pre-set")
    x.__context__ = KeyError("old")
    return x


def _cycle():
    a, b = LookupError("a"), KeyError("b")
    a.__context__, b.__context__ = b, a
    return a


def _from_none():
    x = LookupError("from-none")
    x.__cause__, x.__suppress_context__ = None, True
    return x


def _caused():
    x = LookupError("caused")
    x.__cause__ = OSError("the cause")
    return x


def _thrown():
    def gen():
        yield 1
    g = gen()
    next(g)
    g.throw(LookupError("thrown"))


def _future():
    loop = asyncio.new_event_loop()
    try:
        fut = loop.create_future()
        x = LookupError("stored")
        x.__context__ = KeyError("old")
        fut.set_exception(x)
        return fut.result()
    finally:
        loop.close()


def _nested():
    o = sys.exception()
    if o is None:
        raise LookupError("nested, nothing handled")
    try:
        raise o
    except Outer:
        raise LookupError("nested")


class _Rewrites(OSError):
    def __str__(self):
        self.__context__ = KeyError("changed")
        raise self


def _rewrites():
    str(_Rewrites("rewrites"))


def _raising(make):
    def hook():
        raise make()
    return hook


HISTORIES = {
    "fresh": _raising(lambda: LookupError("fresh")),
    "a pre-set context": _raising(_preset),
    "a context cycle": _raising(_cycle),
    "from None": _raising(_from_none),
    "a cause": _raising(_caused),
    "the caller's handled exception": _raising(lambda: sys.exception() or LookupError("none handled")),
    "thrown into a generator": _thrown,
    "a future's stored exception": _future,
    "raised in a nested handler": _nested,
    "a __str__ rewriting its context": _rewrites,
}


def chain(x, known):
    out, seen = [], set()
    while x is not None and id(x) not in seen and len(out) < 8:
        seen.add(id(x))
        out.append(next((k for k, v in known.items() if v is x), f"{type(x).__name__}{BaseException.__dict__['args'].__get__(x)!r}"))
        x = x.__context__
    return out


def observe(run, outer):
    """(the escaping exception's context chain, cause, suppression, the hooks' handled exceptions) of `run()` called
    with nothing handled, or while `Outer` is handled."""
    known = {}
    HOOKS.clear()

    def go():
        try:
            run()
        except BaseException as x:  # noqa: BLE001 -- the outcome is the row
            return x
        return None
    if outer:
        try:
            raise Outer("outer")
        except Outer as o:
            known["outer"] = o
            x = go()
    else:
        x = go()
    assert x is not None
    return (chain(x, known), type(x.__cause__).__name__ if x.__cause__ else None, x.__suppress_context__,
            [type(h).__name__ if h is not None and h is not known.get("outer") else ("outer" if h is not None else None)
             for _, h in HOOKS])


def _callable_with(hook):
    class C:
        __hash__ = None

        def __call__(self, x):
            return x

        @property
        def __name__(self):
            _hook("__name__")
            hook()
    return C()


def _sites():
    """The moved statements, each driven with a user object whose hook runs `hook()` (and records its handled state)."""
    def udf_for(hook):
        E.udf_for(_callable_with(hook))

    def kernel_kind(hook):
        armed = []

        class Hooked:  # (`inspect.unwrap` reads `f.__wrapped__.__wrapped__`: this object's `__getattr__`)
            def __getattr__(self, n):
                if n == "__wrapped__" and armed:
                    _hook("__wrapped__")
                    hook()
                raise AttributeError(n)

        def f(x):
            return x
        u = E.WasmUdf(f)
        f.__wrapped__ = Hooked()

        def project(name, src):
            armed.append(1)
            raise E._refuse("engine=wasm: no compiler", "compiler-unavailable")
        saved = E.project_kernel, E._usable_compiler_identity
        E.project_kernel, E._usable_compiler_identity = project, lambda: "ident"
        try:
            u.kernel_kind()
        finally:
            E.project_kernel, E._usable_compiler_identity = saved
            del f.__wrapped__

    def rerun(hook):
        class Raised(Exception):
            def __getattribute__(self, n):
                if n == "__class__":
                    _hook("__class__")
                    hook()
                return object.__getattribute__(self, n)

        def g(v):
            raise Raised("u")
        saved = E.row_value
        E.row_value = lambda col, row: row
        try:
            with E._Run(E.udf_for(g), "udf.series"):  # (the body runs only inside an open call)
                E._rerun(g, None)(0, KeyError)
        finally:
            E.row_value = saved

    def rerun_polars(hook):
        class Raised(Exception):
            def __getattribute__(self, n):
                if n == "__class__":
                    _hook("__class__")
                    hook()
                return object.__getattribute__(self, n)

        def one(*a):
            raise Raised("u")
        saved = E._polars_one_row
        E._polars_one_row = one
        try:
            E._rerun_polars_row(None, None, (), {})(0, KeyError)
        finally:
            E._polars_one_row = saved

    return {"udf_for": udf_for, "kernel_kind": kernel_kind, "rerun": rerun, "rerun (polars row)": rerun_polars}


SITES = _sites()
MOVED_ROWS = [(s, h, o) for s in SITES for h in HISTORIES for o in (False, True)]


@pytest.mark.parametrize("site,history,outer", MOVED_ROWS, ids=[f"{s} | {h} | {'outer' if o else 'none'}"
                                                                 for s, h, o in MOVED_ROWS])
def test_a_moved_statement_raises_as_the_callers_own_code_would(site, history, outer):
    """The reference is the hook called directly by the caller (CPython's own decisions, no engine frame): the engine's
    exception is in no chain, and the hook ran with the caller's handled exception, never the engine's."""
    hook = HISTORIES[history]
    got = observe(lambda: SITES[site](hook), outer)

    def direct():
        _hook("direct")
        hook()
    want = observe(direct, outer)
    assert got[:3] == want[:3], (got, want)
    assert got[3] and set(got[3]) == set(want[3]), (got, want)


@pytest.mark.parametrize("site", sorted(SITES))
def test_control_a_moved_statement_put_back_in_its_handler_runs_the_hook_there(monkeypatch, site):
    """The same rows on main's form of each site (the statement inside the handler, reconstructed here): the hook runs
    with the engine's exception handled, and that exception is in the chain -- so the rows above tell the two apart."""
    def fresh():
        raise LookupError("fresh")
    if site == "udf_for":
        def udf_for(fn, **k):
            try:
                {}.setdefault(fn)
            except TypeError:
                return E.WasmUdf(fn)
        monkeypatch.setattr(E, "udf_for", udf_for)
    elif site == "kernel_kind":
        real = E._declares_element

        def declares(fn):  # (main asked it inside the handler: the refusal is handled while it runs)
            try:
                raise E._refuse("engine=wasm: no compiler", "compiler-unavailable")
            except D.WasmEngineRefusal:
                return real(fn)
        monkeypatch.setattr(E, "_declares_element", declares)
    else:
        def rerun_factory(g, *a):
            def rerun(row, etype):
                try:
                    g(row) if site == "rerun" else g()
                except BaseException as e:  # noqa: BLE001
                    return e if isinstance(e, etype) else None
            return rerun
        if site == "rerun":
            monkeypatch.setattr(E, "_rerun", rerun_factory)
        else:
            monkeypatch.setattr(E, "_rerun_polars_row", lambda udf, s, a, k: rerun_factory(E._polars_one_row))
    got = observe(lambda: SITES[site](fresh), False)
    assert len(got[0]) >= 2 and got[3][0] is not None, got


# ------------------------------------------------------------------ the type name: `type`'s own getset
@pytest.mark.parametrize("make,want", [
    (lambda: MetaError("m"), "no usable compiler (MetaError)"),
    (lambda: Missing("x"), "no usable compiler (Missing)"),
])
def test_compiler_bindings_answer_names_the_failure_without_its_metaclass(monkeypatch, make, want):
    e = make()

    def boom():
        raise e

    monkeypatch.setattr(E, "_compiler_identity_full", boom)
    HOOKS.clear()
    assert E.compiler_bindings_answer("def f(x):\n    return x\n") == (None, want)
    assert HOOKS == [], HOOKS


def test_the_compiler_could_not_be_started_names_the_oserror_without_its_metaclass(monkeypatch, tmp_path):
    class MetaOS(OSError, metaclass=_Meta):
        pass

    monkeypatch.setattr(E, "_compiler_identity_full", lambda: ("pyths", ("ident", tmp_path.name), "digest"))
    monkeypatch.setattr(E, "_spawn_compiler", lambda *a, **k: (_ for _ in ()).throw(MetaOS("no exec")))
    HOOKS.clear()
    got = E.compiler_bindings_answer(f"def f(x):\n    return x  # {tmp_path.name}\n")
    assert got == (None, "the compiler could not be started (MetaOS)") and HOOKS == [], (got, HOOKS)


@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
def test_compiler_bindings_answer_still_propagates_an_interrupt(monkeypatch, exc):
    raised = exc()

    def boom():
        raise raised

    monkeypatch.setattr(E, "_compiler_identity_full", boom)
    with pytest.raises(exc) as info:
        E.compiler_bindings_answer("def f(x):\n    return x\n")
    assert info.value is raised and raised.__context__ is None


def test_authenticated_module_inventory_names_the_failure_without_its_metaclass(monkeypatch):
    e = MetaError("x")

    def boom(source):
        raise e

    monkeypatch.setattr(E._bproof, "module_inventory", lambda data, source: (("ok",),))
    monkeypatch.setattr(E._bproof, "known_payload", lambda source: None)
    monkeypatch.setattr(E, "_status_fault", lambda: None)
    monkeypatch.setattr(E, "compiler_bindings_answer", boom)
    HOOKS.clear()
    got = E.authenticated_module_inventory(b"", "def f(x):\n    return x\n")
    assert "the compiler could not be asked (MetaError)" in repr(got) and HOOKS == [], (got, HOOKS)


def test_control_the_spelled_type_name_runs_the_metaclass():
    """`type(e).__name__` (the form the gate refuses) runs the metaclass's `__getattribute__`; `_TYPE_NAME` does not."""
    HOOKS.clear()
    assert E._TYPE_NAME(type(MetaError("m"))) == "MetaError" and HOOKS == []
    assert type(MetaError("m")).__name__ == "MetaError" and HOOKS == [("meta.__getattribute__(__name__)", None)]


# ------------------------------------------------------------------ main's decisions, kept
def test_a_replaced_compiler_refusal_subclass_is_reraised_unchanged(monkeypatch):
    """`_compiler_identity` raises a user subclass of `WasmEngineRefusal` carrying `compiler_replaced=True`:
    `_usable_compiler_identity` re-raises the identical exception, its context untouched."""
    r = Replaced("replaced")
    r.compiler_replaced = True

    def boom():
        raise r

    monkeypatch.delenv(D.NO_JIT_ENV, raising=False)
    monkeypatch.setattr(E, "_compiler_identity", boom)
    with pytest.raises(Replaced) as info:
        E._usable_compiler_identity()
    assert info.value is r and r.__context__ is None and r.__cause__ is None


def test_an_oserror_subclass_reports_its_own_text(monkeypatch):
    """`_find_compiler` raises `Missing("compiler missing")` (`Missing(OSError)`): the refusal says
    `(compiler missing)`, no cause, suppressed; worded after the handler, so its context is the caller's handled
    exception (here none), not the `Missing` (the narrow contract's context row)."""
    m = Missing("compiler missing")

    def boom(find):
        raise m

    monkeypatch.setattr(E, "_find_compiler", boom)
    with pytest.raises(D.WasmEngineRefusal) as info:
        E._compiler_identity_full()
    v = info.value
    assert str(v) == "engine=wasm: no pyths compiler (compiler missing)" and v.reason == "compiler-unavailable"
    assert v.__context__ is None and v.__cause__ is None and v.__suppress_context__ is True


@pytest.mark.parametrize("make,reason,text", [
    (lambda: E._refuse("engine=wasm: `f`: refused", "kernel-not-compilable"), "kernel-not-compilable",
     "engine=wasm: `f`: refused"),
    (lambda: E._refuse("engine=wasm: unit", "binding-not-modelled"), "binding-not-modelled", "engine=wasm: unit"),
    (lambda: D._refusal(Replaced, "mine", reason="kernel-not-compilable"), "kernel-not-compilable", "mine"),
])
def test_the_pickle_gate_rewords_a_refusal_in_its_handler(monkeypatch, make, reason, text):
    raised = make()

    def inputs(self, rec, query=False):
        raise raised

    def f(x):
        return x

    u = E.WasmUdf(f)
    monkeypatch.setattr(E.WasmUdf, "_shadow_inputs", inputs)
    with pytest.raises(D.WasmEngineRefusal) as info:
        u._shadow_gate(pickling=True, rec=object())
    assert info.value.reason == reason and f"`{u.name}`: {text}; a pickled UDF" in str(info.value)
    # (reworded after the handler: the context is the caller's handled exception, here none -- the context row)
    assert info.value.__cause__ is None and info.value.__suppress_context__ and info.value.__context__ is None


def _frames(x):
    return [(os.path.basename(f.filename), f.name, (f.line or "").strip()) for f in traceback.extract_tb(x.__traceback__)]


def test_the_k2_check_reraises_the_series_refusal_chained_to_its_own(monkeypatch):
    own = E._refuse("engine=wasm: kind", "role-undetermined")
    cause = E._refuse("engine=wasm: `f`: cannot be compiled", "kernel-not-compilable")

    def derive(udf, shape):
        raise own

    class U:
        kind_why = ""

    monkeypatch.setattr(E, "derive_entry", derive)
    with pytest.raises(D.WasmEngineRefusal) as info:
        E._k2_handed_a_series(U(), "pandas.Series", cause)
    # (raised after the handler: no engine exception is handled, so the context is the caller's -- the context row)
    assert info.value is cause and cause.__context__ is None and "the kernel's kind is undetermined" in str(cause)


def test_the_k2_checks_explicit_raise_keeps_its_traceback_entries():
    """The shipped `derive_entry` refuses a K2 kernel handed a Series; `_k2_handed_a_series` raises that refusal `from`
    the caller's: its traceback holds the explicit raise and the `derive_entry` call, each once."""
    class U:
        name = "row_kernel"
        kind_why = ""

        def kernel_kind(self):
            return "K2"

    cause = E._refuse("compile refused", "kernel-not-compilable")
    with pytest.raises(D.WasmEngineRefusal) as info:
        E._k2_handed_a_series(U(), "pandas.Series", cause)
    fr = _frames(info.value)
    names = [name for _file, name, _line in fr]
    assert info.value.__cause__ is cause and info.value.reason == "entry-unregistered"
    assert ("engine.py", "_k2_handed_a_series", "raise e from cause") in fr, fr
    assert ("engine.py", "_k2_handed_a_series", "derive_entry(udf, shape)") in fr, fr
    assert names.count("derive_entry") == 1 and names.count("_k2_handed_a_series") == 2, fr


@pytest.mark.parametrize("close_raises", [RuntimeError, KeyboardInterrupt])
def test_an_exception_from_close_keeps_the_arming_exception_as_its_context(monkeypatch, tmp_path, close_raises):
    """`close()` runs in `_arm`'s handler (admitted: the seal's own method): the arming exception A is handled when
    `close()` raises C, so C.__context__ is A (`Python/errors.c:_PyErr_SetObject`), no cause, no suppression."""
    armed = OSError(24, "Too many open files")
    f = tmp_path / "compiler"
    f.write_bytes(b"x")
    handled = []

    def arm(self):
        raise armed

    def close(self):
        if self.path != str(f):  # (another seal's finalizer)
            return
        handled.append(sys.exc_info()[1])
        raise close_raises("close failed")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(E._ContentSeal, "_arm_inotify", arm)
    monkeypatch.setattr(E._ContentSeal, "close", close)
    with pytest.raises(close_raises) as info:
        E._ContentSeal(f)
    c = info.value
    assert c.__context__ is armed and c.__cause__ is None and c.__suppress_context__ is False
    assert armed.__context__ is None and handled == [armed]


# ------------------------------------------------------------------ no process-wide state (the round-4 tool is gone)
_AUDIT = textwrap.dedent("""
    import sys
    from pythscribe.data import engine as E

    class C:
        __hash__ = None
        __name__ = "plain"

        def __call__(self, x):
            return x

    E.udf_for(C())
    refused = []

    def hook(event, args):
        if event.startswith("sys.monitoring") and not refused:
            refused.append(event)
            raise RuntimeError("refused " + event)

    sys.addaudithook(hook)
    E.udf_for(C())
    E.udf_for(C())
    try:
        raise ValueError("unrelated")
    except ValueError as v:
        print(refused, v.__context__, hasattr(sys, "monitoring") and sys.monitoring.get_tool(3), sys.monitoring.get_tool(4)
              if hasattr(sys, "monitoring") else None)
""")


def test_an_audit_hook_refusing_monitoring_changes_nothing():
    """An audit hook refusing the first `sys.monitoring` event: both `udf_for` calls succeed, the engine asked for no
    monitoring tool, and an unrelated exception has no context."""
    r = subprocess.run([sys.executable, "-c", _AUDIT], capture_output=True, text=True, timeout=120,
                       env=os.environ | {"PYTHONPATH": os.pathsep.join(sys.path)})
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.split() == ["[]", "None", "None", "None"], r.stdout


def test_the_engine_uses_no_monitoring_tool():
    src = open(E.__file__, encoding="utf-8").read()
    assert "sys.monitoring" not in src and "settrace" not in src and "setprofile" not in src


# ------------------------------------------------------------------ the moved statements' results (main's, unchanged)
def test_udf_for_remembers_a_hashable_function_and_builds_an_unhashable_ones_each_time():
    def f(x):
        return x

    class C:
        __hash__ = None
        __name__ = "c"

        def __call__(self, x):
            return x
    a = E.udf_for(f)
    assert E.udf_for(f) is a and type(a) is E.WasmUdf and a.python_fn is f
    c = C()
    u, v = E.udf_for(c, fallback="raise"), E.udf_for(c, fallback="raise")
    assert u is not v and type(u) is E.WasmUdf and u.python_fn is c and u.fallback == "raise" == v.fallback


@pytest.mark.parametrize("reason,want", [("row-attribute-collision", "K2"), ("row-access-not-projected", "K1"),
                                         ("compiler-unavailable", "K1"), ("kernel-not-compilable", "K1")])
def test_kernel_kind_asks_the_declared_element_only_when_the_kind_is_undetermined(monkeypatch, reason, want):
    """`def f(x: int)` declares an element kernel: K1 when the projection cannot read the kind; a kind the projection
    did read (a row-attribute collision is K2) is kept."""
    def f(x: int):
        return x
    asked = []
    real = E._declares_element
    monkeypatch.setattr(E, "_declares_element", lambda fn: asked.append(fn) or real(fn))
    monkeypatch.setattr(E, "project_kernel", lambda name, src: (_ for _ in ()).throw(E._refuse("refused", reason)))
    monkeypatch.setattr(E, "_usable_compiler_identity", lambda: "ident")
    u = E.WasmUdf(f)
    assert u.kernel_kind() == want and u.kind_why == ""
    assert asked == ([f] if reason in ("compiler-unavailable", "kernel-not-compilable") else [])


@pytest.mark.parametrize("which", ["rerun", "rerun (polars row)"])
def test_rerun_answers_the_users_exception_only_when_it_is_the_kernels_class(monkeypatch, which):
    raised = LookupError("u")

    def g(*a):
        raise raised
    if which == "rerun":
        monkeypatch.setattr(E, "row_value", lambda col, row: row)
    else:
        monkeypatch.setattr(E, "_polars_one_row", g)
    with E._Run(E.udf_for(g), "udf.series"):  # (the body runs only inside an open call)
        r = E._rerun(g, None) if which == "rerun" else E._rerun_polars_row(None, None, (), {})
        assert r(0, LookupError) is raised and r(0, Exception) is raised and r(0, KeyError) is None
        if which == "rerun":
            assert E._rerun(lambda v: v, None)(0, LookupError) is None
