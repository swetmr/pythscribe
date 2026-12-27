"""The remote-worker transport of an `engine=wasm` UDF: how a function whose body runs on the engine travels from a
driver to the Python workers of a distributed engine (PyFlink's Python UDF workers; Spark's pandas-UDF executors use
the same contract), and what each worker decides on its own.

    ship = Shipment(fn, fallback=None, fuel=None)        # driver: never raises for a kernel the engine cannot compile
    ...the host framework pickles `ship` (cloudpickle) inside its UDF and unpickles it on a worker...
    k, why = ship.kernel(["float"], entry="flink.pandas")  # worker: the module for these lanes, or None (fall back)
    ship.python_fn(...)                                     # the transported callable: THE CPython oracle

The contract (every entry that ships a UDF to a remote worker goes through this module; nothing else does it):

0. One callable per shipment. A shipment's inputs -- the callable, the options, the `decorated` flag, the entry's
   kind, and on a worker the (name, text) it received -- are fixed when it is constructed (`Shipment(...)`) or restored (unpickling, which
   builds a fresh instance and calls `__setstate__` once). Assigning or deleting `fn`, `options` or `decorated`
   (or `kind`) raises `AttributeError`, `options` is a read-only mapping, and a second `__init__` / `__setstate__` on a live
   shipment raises. A different callable or option set is a different `Shipment`. So every decision below, on the
   driver and on the worker, is for that one callable: the worker's engine UDF is built from the shipment, its
   `python_fn` IS the shipment's callable (set once), and a shipment holds no UDF built from another shipment. What
   can change is the callable's own state (its code, defaults, cells, the globals it reads), which item 4 owns.

   Structure of item 0 (#638): `Shipment` and `WorkerUdf` are internal, and their state is immutable by
   construction, not by guards. ONE frozen state (`_State`, a tuple of immutables: callable, options as (key, value)
   pairs, flag, kind, received (name, text), worker side) is built once by main's construction / restore code and
   SHARED by the shipment and its worker UDF (`worker.python_fn` IS `_state.fn`). Both classes keep it in the
   ELEMENT of an `itertools.repeat` base, which only the type's `__new__` writes (no `__init__`, `__setstate__`,
   member or slot reaches it), so no attribute store, dict entry, slot descriptor, re-initialisation or restore can
   replace it. Their fixed fields are properties over the element, found on the type before any instance-dict entry;
   `fallback` is one of them (a stricter policy is `under(fallback="raise")`, a separate sealed view whose element is
   derived from the worker's and checked by identity on every read). `options` is a fresh read-only mapping per read
   (no mapping object is shared, so nothing reachable from a shipment can be mutated into a different policy).
   `__class__` is a refusing property; neither class can be subclassed, and admission is exact-class: construction,
   restore and every `udf` hand-out check `type(...)` and the element itself, so a worker swapped in beneath the
   guards (a raw slot store) is refused at hand-out. The classes themselves are sealed (`_seal_classes`: CPython's
   immutable-type flag, as on its own built-in types): a class-level write or delete, and every `__class__`
   assignment of a sealed object or class, raises, so no decision is redirected through the type either. The per-call state (counters,
   the lock, captured metadata, the records' caches) stays an ordinary store, as on main.

1. What travels. The user's callable, pickled by the host framework's own pickler exactly as the plain UDF would be
   (by reference when importable, by value with its globals and closure otherwise); the kernel's name and the text the
   DRIVER bound to it (`engine.bound_source`), or nothing when the driver could not bind one; the options
   (`fallback`, `fuel`, `skip_nulls`); the entry's kind (`kind`). Never compiled bytes, never a callable rebuilt from
   text. `kind="K1"` states that the ENTRY calls the callable once per element (it builds the element-wise call
   itself, as Spark's forms do), so every refusal's oracle is that element-wise call: the worker's engine UDF takes it
   as its `entry_kind`, which `WasmUdf.kernel_kind` returns before reading anything from the text. `kind=None` (the
   default) leaves the kind to the engine's own reading, with its guard: a kind it cannot read has no fallback.

2. Source binding, decided on the worker. The text the worker compiles is bound to the callable the WORKER resolved
   (which may differ from the driver's: a by-reference callable resolves to the worker's module):
   (a) the worker binds its own text to that callable (`engine.bound_source`: the located `def`, recompiled, must give
       the callable's code object); else
   (b) the driver's text is admitted only if it compiles, alone, to a code object equal to the callable's
       (`engine._same_code`: bytecode, names, constants, nested code); else
   (c) the binding is refused (`source-stale`, or the worker's own binding reason).
   An entry decorator (`@flink.udf(...)`) hands the transport the raw function it decorates, so a decorated `def` is
   bound (`bound_source(decorated=True)`): a decorator cannot change the function's code; a decorated body that names
   itself is refused (its name is the decorator's result at call time).
   The binding is the whole compile UNIT (`engine.bound_unit`): the kernel and each module-level helper compiled with
   it, every one a function the WORKER resolved. The binding proof (item 4's module-shadow verdict) checks each of
   them in its own globals and its own builtins (`function.__builtins__`, fixed when the function was made), as on a
   local UDF; text admitted by (b) is a single def, so its unit is that one function.

3. Fallback. The transported callable is the oracle of every refusal on the worker: a binding refusal, a kind or
   arity the entry does not admit (the entry names its own admission reason, which must be in
   `engine.COMPILE_REASONS`), a compile refusal, the module-shadow gate. Each is a COMPILE-phase refusal decided by
   `engine.offer_fallback`: by default one `WasmEngineFallbackWarning` per (deserialised UDF, reason) and the
   callable's result; with `fallback="raise"` the refusal raises. A DATA-phase error (a row that raises, an
   overflow) is never a fallback.

4. Validity: every cached decision through THE authority (`pythscribe._kernel_validity`, whose docstring is the
   consumer contract this module follows). What a call runs -- the callable's code, defaults, kwdefaults and closure
   cells (a `@wasm` wrapper's binding and raw function included), the bindings of the names the kernel lowers, the
   compiler identity, the lanes -- is observed ONCE per call (`engine._observe`) and every decision is a decision of
   the RECORD kept for exactly that observation:
   * driver: the bundle (name, text, or the driver's binding refusal) is the payload of the record of the state
     being pickled, derived from that observation;
   * worker: the source binding (item 2), its refusal, the instantiated kernels per lane signature (the record's
     admissions) and the compiler's refusals (`Record.remember(..., REFUSE)`, used only under the same usable
     compiler); the module-shadow verdict per call (`Record.bindings`);
   * any change of an observed element is a new record, derived afresh; nothing is invalidated by hand.
   Across deserialisations (bundles, tasks, worker reuse) the only shared state is one process-wide table of COMPILE
   OUTCOMES, reached only from a record that has bound its text, keyed by (usable compiler identity, the compiler's
   test fault, kernel name, sha256 of the BOUND text, lane signature): a value is a pure function of its key, so one
   UDF's entry cannot answer for another. A `compiler-unavailable` refusal is never cached. The options, the
   warned-reasons set and the counters are per deserialised instance.

Spark-specific needs this interface leaves to its consumer: the Spark admission reason(s) for the SQL types it does
not read (Decimal, timestamp, binary, nested) named in `engine.COMPILE_REASONS` and refused through `refuse()` before
any data is read; one `Shipment` per deserialised task closure (Spark deserialises the function per task; the
process cache above is the only thing shared across tasks on a reused worker); worker counters reported per task.
"""
from __future__ import annotations

import ast
import itertools
import operator
import os
import sys
import types
import weakref
from typing import Any, Callable

from .. import _kernel_validity as _kv
from .._exc_text import exc_str as _exc_str
from . import engine as E

_AS_CAUGHT, _RETHROW = E._AS_CAUGHT, E._RETHROW  # (the engine's exact re-raise after a handler)

WIRE_VERSION = 2  # 2: the entry's kind travels
KINDS = (None, "K1")  # the kinds an entry may state (no shipping entry hands a row: K2 is not offered)
BINDING_REASON = "source-stale"

_OUTCOMES: dict = {}  # the process-wide compile-outcome table (contract item 4)
_OUTCOMES_LOCK = E._process_lock()
_REUSED: dict = {}  # only the `remote_udf_reused` mutant writes it: a UDF reused across deserialisations by name
_FN_PLANT: dict = {}  # only the `remote_fn_assignable` control writes it: id(shipment) -> (ref, callable)


def _fault() -> str | None:
    from ..runtime import status as _status

    return _status._fault()


def clear_cache() -> None:
    """Forget every cached compile outcome of this process (tests; a long-lived worker never needs it)."""
    with _OUTCOMES_LOCK:
        _OUTCOMES.clear()
        _REUSED.clear()


def cache_size() -> int:
    with _OUTCOMES_LOCK:
        return len(_OUTCOMES)


def _decorated(flag: bool) -> bool:
    return flag and _fault() != "remote_decorator_refused"  # (mutant: every decorated def refused)


def _is_refusal(e: BaseException) -> bool:
    return isinstance(e, E._errors().WasmEngineRefusal)


def _observation(x: Any) -> tuple:
    """`x` itself when it is already an observation (`engine._observe`'s tuple), else one observation of it."""
    return x if type(x) is tuple else E._observe(x)


def _raw(fn: Callable, obs: tuple | None = None) -> Callable:
    """The function CPython runs for `fn` as observed: a `@wasm` kernel's own body when `fn` IS the decorator's wrapper
    holding that binding (THE binding authority, `engine._inner`, through the observation), else `fn` itself."""
    binding, raw = _kv.inner_of(_observation(fn) if obs is None else obs)
    if binding is None:
        return fn
    return raw[0] if raw else binding.python_fn


def text_is_code(fn: Any, name: str, text: str) -> bool:
    """Does `text` (one top-level `def <name>`) compile, on its own, to the code object of `fn` AS OBSERVED (`fn` is
    a callable, observed now, or an observation; for a `@wasm` wrapper, its raw function's code)? Never executes
    anything."""
    obs = _observation(fn)
    binding, raw = _kv.inner_of(obs)
    code = _kv.code_of(raw) if binding is not None else _kv.code_of(obs)
    if code is None or code.co_freevars or code.co_name != name:
        return False  # a closure's free variables are not part of any text
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return False
    node = tree.body[0] if len(tree.body) == 1 else None
    if not isinstance(node, ast.FunctionDef) or node.name != name:
        return False
    if node.decorator_list and not (binding is not None and _literal_wasm(node.decorator_list)):
        return False  # (the compile unit's rule: an undecorated def, or a `@wasm` kernel's own text)
    try:
        whole = compile(tree, f"<shipped {name}>", "exec", dont_inherit=True)
    except (SyntaxError, ValueError):
        return False
    fcode = next((c for c in whole.co_consts if hasattr(c, "co_code") and c.co_name == name), None)
    return fcode is not None and E._same_code(fcode, code)


def _literal_wasm(decorators: list) -> bool:
    """Is the decorator list exactly `@wasm` (a decorator does not change the def's code object:
    `Python/codegen.c:codegen_function` applies it to the function object after `MAKE_FUNCTION`)?"""
    return len(decorators) == 1 and isinstance(decorators[0], ast.Name) and decorators[0].id == "wasm"


def bind_here(fn: Callable, name: str | None, text: str | None, *, decorated: bool = True,
              obs: tuple | None = None, store: Any = None) -> tuple[str, str, tuple]:
    """THE binding of the kernel text to the callable resolved in THIS process, as OBSERVED in `obs` (default:
    observed now) (contract item 2): the compile unit (name, text, parts), or the refusal raised. `parts` is
    `engine.bound_unit`'s: one (function, its own def text) pair per function the unit compiles, each a function
    resolved HERE, so the binding proof checks every one in its own namespaces (`WasmUdf._proof_unit`), exactly as
    a local UDF's. `text` is the driver's bound text (None when the driver bound none). `store`: the record payload
    the engine's source-location authority keeps its one located text in (`engine._located`), so a refusal kept by
    the caller lives exactly as long as that text (`engine._refusal_holds`)."""
    obs = obs if obs is not None else E._observe(fn)
    fault = _fault()
    if fault == "remote_driver_text_trusted" and text is not None:
        # mutant: the driver's text compiled without verification
        return name or getattr(fn, "__name__", "?"), text, ((_raw(fn, obs), text),)
    caught = None
    try:
        unit = E.bound_unit(fn, obs, store, decorated=_decorated(decorated))
    except BaseException as e:  # noqa: BLE001 -- only a binding refusal is answered below
        caught = e  # (decided after the handler: the exception may be the user's own)
    else:
        if fault == "remote_helper_proof_dropped":  # control: the kernel's own part only (helpers compiled, unproven)
            return unit[0], unit[1], unit[2][:1]
        return unit
    e, caught = caught, None
    try:
        if not _is_refusal(e):
            with _AS_CAUGHT:
                _RETHROW(e)
        own = e
    finally:
        e = None
    if text is None or fault == "remote_shipped_text_ignored":
        raise own
    if name and text_is_code(obs, name, text):
        # `text_is_code` admits exactly one def, compiling to the observed code: the unit is that one function
        return name, text, ((_raw(fn, obs), text),)
    raise E._refuse(f"engine=wasm: the kernel text shipped for `{name}` is not the function this worker resolved "
                    f"(it does not compile to that function's code; here: {own}); refused rather than compiling the "
                    "driver's text", BINDING_REASON)


def _outcome_key(ident: str, name: str, source: str, lanes: tuple) -> tuple:
    if _fault() == "remote_cache_unkeyed":
        return (name, lanes)  # mutant: the bound text is not in the key
    return (ident, os.environ.get("PYTHSCRIBE_TEST_COMPILER_FAULT", "").strip(), name, E.source_sha256(source), lanes)


def compiled(name: str, source: str, lanes: list, ident: str) -> tuple[bytes, bool]:
    """(the engine module of the bound text `source` for `lanes`, whether the compiler built it now) under the usable
    compiler `ident`, through the process-wide outcome table: a cached refusal is raised again (a fresh exception:
    nothing of one caller's exception object reaches another), a cached module is returned; otherwise the compiler is
    asked (its own disk cache is content-addressed too). Reached only from a record that has bound `source`
    (`WorkerUdf._shipped_bytes`), only when a compiler is usable."""
    key = _outcome_key(ident, name, source, tuple(lanes))
    with _OUTCOMES_LOCK:
        hit = None if _fault() == "remote_refusal_recompiled" else _OUTCOMES.get(key)
    if hit is not None:
        if hit[0] == "bytes":
            return hit[1], False
        raise E._verdict_refusal(hit[2], hit[1])  # (#636: a replayed compiler verdict, marked)
    caught = None
    try:
        data, built, _ = E.compile_engine(name, source, list(lanes), with_identity=True)
    except BaseException as e:  # noqa: BLE001 -- a refusal is recorded; anything else (a transient OSError) is not
        caught = e  # (decided after the handler: the exception may be the user's own)
    if caught is not None:
        e, caught = caught, None
        try:
            if _cacheable(e):
                with _OUTCOMES_LOCK:
                    _OUTCOMES[key] = ("refused", e.reason, str(e))
            with _AS_CAUGHT:
                _RETHROW(e)
        finally:
            e = None
    with _OUTCOMES_LOCK:
        _OUTCOMES[key] = ("bytes", data)
    return data, built


def _cacheable(e: BaseException) -> bool:
    """Is `e` a compiler's deterministic refusal (a pure function of the compiler, the text and the lanes)? Never a
    run the engine marked as NO verdict (`compiler_verdict is False`, #636: a compiler killed by a signal
    answered nothing, and the engine does not remember it either, `E._remember_refusal`)."""
    reason = getattr(e, "reason", None)
    return (_is_refusal(e) and reason in E.COMPILE_REASONS and reason != "compiler-unavailable"
            and (getattr(e, "compiler_verdict", None) is not False
                 or _fault() == "remote_killed_cached"))  # (control: the rule without it)


class _Bound(E._Derived):
    """What a worker derives from ONE observation (`_kernel_validity`'s record payload): the engine's own derivation
    plus the source binding's refusal (reason, message, the located entry it was made under), when the binding
    refused."""

    __slots__ = ("refusal",)

    def __init__(self, obs: tuple):
        super().__init__(obs)
        self.refusal = None


# #638: THE frozen state of a shipment's engine UDF is the ELEMENT of an `itertools.repeat` base
# (`Modules/itertoolsmodule.c`: `repeat_new` is the only writer of `ro->element`; the type has no `tp_init`, no
# `__setstate__` and no member exposing it; `repeat_next` returns it unchanged for an unbounded repeat). No slot, no
# dict entry and no re-initialisation can replace it. Each fixed field is a property over the element: found on the
# type before the instance dict for get AND set (`Objects/object.c:_PyObject_GenericGetAttrWithDict` /
# `_PyObject_GenericSetAttrWithDict`; `object.__setattr__` is that function), its setter accepting only a write of
# the value it already holds (main's constructor writes them) and refusing every other one. No `__setattr__` is
# defined: a per-call counter write is `object`'s own store into the instance dict.
_ELEMENT = itertools.repeat.__next__  # (the slot wrapper of `repeat_next`: C code, reads the element, changes nothing)
# the worker's element, by position
_FN, _FALLBACK, _SKIP, _FUEL, _RECORDS, _SHIP, _SHIPPED, _DECORATED, _KIND, _STATE, _BASE = range(11)


def _fixed_refusal(u: Any, name: str, verb: str) -> AttributeError:
    if name == "python_fn":  # (main's wording for the callable)
        tail = ("it cannot be replaced (a different callable is a different Shipment)" if verb == "replaced"
                else "it cannot be deleted")
        return AttributeError(f"engine=wasm: the worker UDF of `{u.name}` runs its shipment's callable for its "
                              f"whole life; {tail}")
    return AttributeError(f"engine=wasm: the worker UDF of `{u.name}` keeps `{name}` for its whole life; it cannot "
                          f"be {verb} (a stricter policy is `under(fallback=\"raise\")`, a separate view; other "
                          "options are another Shipment)")


def _plain_mode(mode: Any) -> Any:
    """The `fallback` mode as the plain `FALLBACK_MODES` string it equals (compared by `str.__eq__` itself: no hook
    of a str subclass runs), handed to the base constructor so its validation reads no user code a second time;
    `mode` itself when it is no such string."""
    for m in E.FALLBACK_MODES:
        if mode is m or (isinstance(mode, str) and str.__eq__(mode, m) is True):
            return m
    return mode


def _frozen(i: int, name: str) -> property:
    """The fixed field at element position `i`: read from the element; a write of the SAME value (the base
    constructor's) is accepted and changes nothing; any other write and every delete refuse."""

    def get(self: Any) -> Any:
        return _ELEMENT(self)[i]

    def put(self: Any, value: Any) -> None:
        cur = _ELEMENT(self)[i]
        if value is cur:
            return
        if i == _FALLBACK and value is _plain_mode(cur):  # (the base constructor's write of the plain mode)
            return
        if i == _RECORDS and type(value) is _kv.Verdicts and value.peek() is None:
            return  # (the base constructor's fresh, empty store: the worker's records are the element's)
        raise _fixed_refusal(self, name, "replaced")

    def drop(self: Any) -> None:
        raise _fixed_refusal(self, name, "deleted")

    return property(get, put, drop)


def _read_only(i: int, name: str, doc: str | None = None) -> property:
    def get(self: Any) -> Any:
        return _ELEMENT(self)[i]

    def put(self: Any, value: Any) -> None:
        raise _fixed_refusal(self, name, "replaced")

    def drop(self: Any) -> None:
        raise _fixed_refusal(self, name, "deleted")

    return property(get, put, drop, doc)


_RAISE = "raise"


def _same(got: tuple, want: tuple) -> bool:
    """Is a cached view's element the one derived from its worker's, item by item, by identity? (control: only
    its link to the worker is checked, the crafted-view path)"""
    if _fault() == "remote_view_link_only":
        return got[_BASE] is want[_BASE]
    return len(got) == len(want) and all(a is b for a, b in zip(got, want))


def _not_an_iterator(self: Any) -> Any:
    raise TypeError(f"'{type(self).__name__}' object is not an iterator")


def _no_length_hint(self: Any) -> Any:
    return NotImplemented  # (`Objects/abstract.c:PyObject_LengthHint`: the default, as for main's plain object)


def _own_class(self: Any) -> type:
    return type(self)


def _class_fixed(self: Any, value: Any) -> None:
    raise _fixed_refusal(self, "__class__", "replaced")


def _class_kept(self: Any) -> None:
    raise _fixed_refusal(self, "__class__", "deleted")


# #638: the TYPES of the sealed objects are sealed too. A decision about a worker is read through attribute lookup,
# which consults the instance's type namespace (`_PyType_Lookup` over `type(u).__mro__`) and, through `ob_type`, which
# namespace that is. CPython closes both for a type with `Py_TPFLAGS_IMMUTABLETYPE` (`type_setattro` refuses every
# write and delete of the class, its getsets refuse, `object_set_class` refuses every `__class__` assignment from or to
# it), at no cost to an attribute READ. `_seal_classes` sets that flag on the sealed classes and their metatype, where
# its word is confirmed (`engine._type_flags_offset`: CPython with ctypes, as the runtime's `_Py_buffer` bridge).
# `_SealedType.__setattr__` / `__delattr__` refuse the attribute syntax with the same wording.
# Where the flag cannot be confirmed, the two interception points CPython offers Python code are used instead:
# * the metatype's namespace: `type_setattro` hands a write or delete of `name` on a class to a DATA descriptor of that
#   name on the METATYPE before it touches the class dict, so each name the sealed classes can be asked for
#   (`_seal_inventory`) gets a `_ClassName` there that refuses both; its `__get__` is `type_getattro`'s own answer
#   without it, so class-level reads are unchanged;
# * `_seal_audit`, an audit hook: `object_set_class` and the class getsets raise the `object.__setattr__` /
#   `object.__delattr__` audit event before they write; the hook refuses it for a sealed object or class. It costs a
#   Python call per audit event process-wide (the compiled Flink row raises ~99, mostly wasmtime's ctypes calls), which
#   is why it is the fallback only. Its residual: special-method names (`__call__`, ...) written by
#   `type.__setattr__` (no metatype descriptor can hold them: `update_one_slot`; their dict write raises no event).
#   `sys.addaudithook` adds nothing, silently, when an installed hook vetoes it, so the hook is confirmed live after
#   the add, on the very event it guards (`_audit_hook_unconfirmed`); where neither the flag nor the hook is
#   confirmed, no shipment is built.
_TYPE_DICT = type.__dict__["__dict__"].__get__  # (a class's namespace proxy, read by type's own getset)
_TYPE_MRO = type.__dict__["__mro__"].__get__
_ABSENT = object()


def _special(name: str) -> bool:
    return name[:2] == "__" and name[-2:] == "__" and len(name) > 4


def _on_type(tp: type, name: str) -> Any:
    """`_PyType_Lookup(tp, name)`: the first entry for `name` in `tp`'s MRO namespaces, or `_ABSENT`."""
    for b in _TYPE_MRO(tp):
        d = _TYPE_DICT(b)
        if name in d:
            return d[name]
    return _ABSENT


def _immutable(cls: Any, name: Any) -> TypeError:
    # (`Objects/typeobject.c:type_setattro` / `check_set_special_type_attr`: the refusal of an immutable type)
    return TypeError(f"cannot set {name!r} attribute of immutable type '{type.__dict__['__name__'].__get__(cls)}'")


class _ClassName:
    """The metatype's data descriptor for one name of the sealed classes: writes and deletes through the class refuse;
    a read is `Objects/typeobject.c:_Py_type_getattro_impl` without this entry (the metatype's own data descriptor,
    then the class's MRO with `tp_descr_get(attr, NULL, cls)`, then the metatype's other attribute)."""

    __slots__ = ("name",)

    def __init__(self, name: str):
        self.name = name

    def __get__(self, cls: Any, meta: Any = None) -> Any:
        if cls is None:
            return self
        name = self.name
        meta = type(cls)
        meta_attr = _ABSENT
        for b in _TYPE_MRO(meta):
            if b is _SealedType:  # (this entry's own namespace)
                continue
            d = _TYPE_DICT(b)
            if name in d:
                meta_attr = d[name]
                break
        meta_get = None
        if meta_attr is not _ABSENT:
            mt = type(meta_attr)
            meta_get = _on_type(mt, "__get__")
            meta_get = None if meta_get is _ABSENT else meta_get
            if meta_get is not None and (_on_type(mt, "__set__") is not _ABSENT
                                         or _on_type(mt, "__delete__") is not _ABSENT):
                return meta_get(meta_attr, cls, meta)
        attr = _on_type(cls, name)
        if attr is not _ABSENT:
            local_get = _on_type(type(attr), "__get__")
            return attr if local_get is _ABSENT else local_get(attr, None, cls)
        if meta_get is not None:
            return meta_get(meta_attr, cls, meta)
        if meta_attr is not _ABSENT:
            return meta_attr
        raise AttributeError(f"type object '{type.__dict__['__name__'].__get__(cls)}' has no attribute '{name}'")

    def __set__(self, cls: Any, value: Any) -> None:
        raise _immutable(cls, self.name)

    def __delete__(self, cls: Any) -> None:
        raise _immutable(cls, self.name)


class _TypeEntry(str):
    """`_SealedType`'s own `__module__` / `__doc__`: the str `type`'s getsets read for the metatype itself, and, for
    the sealed classes, the data descriptor `_ClassName` is (a plain str entry of the metatype's namespace would be
    found by `type_setattro` before `type`'s getset, which audits, and the class write would pass unrefused)."""

    __slots__ = ()
    name = ""

    def __get__(self, cls: Any, meta: Any = None) -> Any:
        return self if cls is None else _ClassName(self.name).__get__(cls, meta)

    def __set__(self, cls: Any, value: Any) -> None:
        raise _immutable(cls, self.name)

    def __delete__(self, cls: Any) -> None:
        raise _immutable(cls, self.name)

    def __reduce__(self) -> tuple:
        return (str, (str.__str__(self),))  # (pickled as the plain str: the metatype pickles by reference)


class _ModuleEntry(_TypeEntry):
    __slots__ = ()
    name = "__module__"


class _DocEntry(_TypeEntry):
    __slots__ = ()
    name = "__doc__"


class _SealedType(type):
    """The metaclass of `Shipment` and of the worker UDF classes (#638): their namespaces are fixed once built."""

    def __setattr__(cls, name: str, value: Any) -> None:
        raise _immutable(cls, name)

    def __delattr__(cls, name: str) -> None:
        raise _immutable(cls, name)


class _Sealed(E.WasmUdf, itertools.repeat, metaclass=_SealedType):
    """A shipment's engine UDF with its fixed fields frozen (#638): the worker itself and the strict view `under`
    derives from it. Both are `WasmUdf`s (every engine path takes them as main did); the fixed fields are the
    `itertools.repeat` element (one tuple, built once by `__new__`), never an attribute store. The repeat's own
    protocol is closed to main's answers (not iterable, not an iterator, no length hint)."""

    __slots__ = ()
    __iter__ = None  # (`slot_tp_iter`: "object is not iterable", as for main's plain object)
    __next__ = _not_an_iterator
    __length_hint__ = _no_length_hint
    __class__ = property(_own_class, _class_fixed, _class_kept)  # (`obj.__class__ = X` / `object.__setattr__` refuse)

    def __init_subclass__(cls, **kwargs: Any) -> None:
        if cls.__module__ != __name__ or cls.__qualname__ not in ("WorkerUdf", "_StrictView"):
            raise TypeError(f"engine=wasm: {cls.__qualname__}: a shipment's worker UDF is not subclassable (its state "
                            "is the shipment's; a subclass could serve another callable)")
        super().__init_subclass__(**kwargs)

    python_fn = _frozen(_FN, "python_fn")
    python_fn.__doc__ = "The shipment's callable: THE shared state's (`_state.fn`), never rebound (contract item 0)."
    fallback = _frozen(_FALLBACK, "fallback")
    fallback.__doc__ = "The policy, read-only (`under` derives a stricter view)."
    skip_nulls = _frozen(_SKIP, "skip_nulls")
    fuel = _frozen(_FUEL, "fuel")
    _verdicts = _frozen(_RECORDS, "_verdicts")
    _ship = _read_only(_SHIP, "_ship")
    _shipped = _read_only(_SHIPPED, "_shipped")
    _decorated = _read_only(_DECORATED, "_decorated")
    _entry_kind = _read_only(_KIND, "_entry_kind")
    entry_kind = _read_only(_KIND, "entry_kind", "The entry's kind, fixed with the shipment (`WasmUdf.entry_kind`).")
    _state = _read_only(_STATE, "_state")

    def under(self, *, fallback: str | None = None, skip_nulls: bool = True, fuel: int | None = None) -> E.WasmUdf:
        """`WasmUdf.under` for a shipment's UDF: main's decision (`engine._strict_needed`), and main's strict view
        (the same instance-dict copy, the same resets), built once as a sealed `_StrictView` whose element is this
        UDF's with `fallback="raise"`: it shares the records and the captured metadata and has the BASE engine
        methods, as main's plain-`WasmUdf` view had. The cached view (main's `_strict_view` dict key) is ADMITTED on
        every read: only a `_StrictView` derived from this UDF's element is returned; anything else is rebuilt."""
        if not E._strict_needed(self, fallback, skip_nulls, fuel):
            return self
        el = _ELEMENT(self)
        want = el[:_FALLBACK] + (_RAISE,) + el[_FALLBACK + 1:_BASE] + (el,)
        with self._lock:
            v = self.__dict__.get("_strict_view")
            if type(v) is not _StrictView or not _same(_ELEMENT(v), want):
                v = _StrictView.__new__(_StrictView, want)
                v.__dict__.update(self.__dict__)  # shares the derived caches' lock and the captured metadata
                v.compiles = v.batch_crossings = v.batch_rows = v.fallbacks = 0
                v.last_batch_meta, v.last_timing, v.last_fallback_reason = [], {}, None
                v._fallback_warned = set()
                v.__dict__.pop("_strict_view", None)
                E._UDF_REGISTRY.add(v)
                self.__dict__["_strict_view"] = v
        return v


class _StrictView(_Sealed):
    """The strict view of a shipment's worker UDF (`under(fallback="raise")`): frozen like the worker, with the base
    `WasmUdf` engine methods (main's view was a plain `WasmUdf` copy)."""

    __slots__ = ()

    def __new__(cls, element: tuple) -> "_StrictView":
        if cls is not _StrictView or type(element) is not tuple or len(element) != _BASE + 1 \
                or type(element[_BASE]) is not tuple:
            raise TypeError("engine=wasm: a strict view is built only by its worker's `under`")
        return itertools.repeat.__new__(cls, element)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise TypeError("engine=wasm: a strict view is built only by its worker's `under`")


class WorkerUdf(_Sealed):
    """The engine UDF of ONE deserialised shipment: `python_fn` IS the transported callable (the shipment's shared
    state). Every decision about it is a decision of the record for the call's observation (`WasmUdf._current`): the
    compile text bound HERE to that observation (`bind_here`) or its refusal, the kernels, the compiler's refusals,
    the shadow verdict."""

    __slots__ = ()

    def __new__(cls, ship: "Shipment") -> "WorkerUdf":
        """The element, from main's construction expressions in main's order, each evaluated ONCE (the name; the
        options looked up as main's base call did; the base constructor's `_fallback_mode` and `bool`)."""
        if cls is not WorkerUdf or type(ship) is not Shipment:  # exact-class admission (#638)
            raise TypeError(f"engine=wasm: a worker UDF is built only as `WorkerUdf` from a `Shipment` itself, not "
                            f"{cls.__qualname__} from {type(ship).__qualname__}")
        fn, opts = ship.fn, ship.options  # the shipment's fixed inputs (contract item 0)
        name = ship._received[0] or getattr(fn, "__name__", None) or "?"
        fallback, skip_nulls, fuel = opts["fallback"], opts["skip_nulls"], opts["fuel"]
        fallback = E._fallback_mode(fallback)  # (the base constructor's validation, evaluated here once)
        skip_nulls = bool(skip_nulls)
        return itertools.repeat.__new__(cls, (fn, fallback, skip_nulls, fuel, _kv.Verdicts(_Bound), ship,
                                              (name, ship._received[1]), ship.decorated, ship.kind, ship._state, None))

    def __init__(self, ship: "Shipment"):
        """main's constructor on the element's values. The shipment must be the element's (checked before anything
        is written), and a built worker is never initialised again."""
        el = _ELEMENT(self)
        if ship is not el[_SHIP]:
            raise TypeError(f"engine=wasm: the worker UDF of `{el[_SHIPPED][0]}` is built from its own shipment only; "
                            "it cannot be initialised again from another (a different callable is a different "
                            "Shipment)")
        if self.__dict__:
            raise TypeError(f"engine=wasm: the worker UDF of `{el[_SHIPPED][0]}` is already built; it cannot be "
                            "initialised again")
        super().__init__(el[_FN], fallback=_plain_mode(el[_FALLBACK]), skip_nulls=el[_SKIP], fuel=el[_FUEL],
                         _name=el[_SHIPPED][0])

    def _current(self) -> _kv.Record:
        if _fault() == "remote_record_pinned":  # control: one record for the UDF's lifetime, whatever the state
            r = self._verdicts.peek()
            if r is not None:
                return r
        return super()._current()

    def _unit(self, rec: _kv.Record | None = None) -> tuple[str, str]:
        """(name, source) bound to `rec`'s OWN observation, derived once per record; or that binding's refusal. The
        record keeps the unit's parts with it (`bind_here`): the binding proof checks each function of the unit in
        its own namespaces (`WasmUdf._proof_unit`), as on the local UDF."""
        rec = rec if rec is not None else self._current()
        d = rec.payload
        if d.source is None:
            if d.refusal is not None and not _holds(self.python_fn, rec.obs, d, d.refusal[2]):
                d.refusal = None  # (the text it was refused on changed: bind again)
            if d.refusal is None:
                caught = None
                try:
                    d.name, d.source, d.parts = bind_here(self.python_fn, *self._shipped,
                                                          decorated=self._decorated, obs=rec.obs, store=d)
                except BaseException as e:  # noqa: BLE001 -- a binding refusal is every request's refusal while it holds
                    caught = e  # (decided after the handler: the exception may be the user's own)
                if caught is not None:
                    e, caught = caught, None
                    try:
                        if not _is_refusal(e):
                            with _AS_CAUGHT:
                                _RETHROW(e)
                        d.refusal = (getattr(e, "reason", None), str(e), _located_entry(d))
                    finally:
                        e = None
            if d.refusal is not None:
                raise E._refuse(d.refusal[1], d.refusal[0])
            self._name = d.name
        return d.name, d.source

    def _shipped_bytes(self, key: tuple, source: str, rec: _kv.Record | None = None) -> tuple[bytes | None, str]:
        """The module for `key` from the process-wide outcome table (the base `_kernel` then remembers it in the
        record as an admission of that compiler). A compile refusal is remembered in the record too and used only
        through `Record.verdict` (the same usable compiler). None: no usable compiler (the base asks the compiler,
        which raises `compiler-unavailable`)."""
        rec = rec if rec is not None else self._current()
        ident = E._usable_compiler_identity()
        if ident is None:
            return None, ""
        rkey = ("refused",) + tuple(key)
        hit = rec.verdict(rkey, ident)
        if hit is not _kv.MISS:
            raise E._verdict_refusal(hit[1], hit[0])  # (#636: a replayed compiler verdict, marked)
        caught = None
        try:
            data, built = compiled(rec.payload.name or self.name, source, list(key), ident)
        except BaseException as e:  # noqa: BLE001 -- remembered when deterministic, then raised
            caught = e  # (decided after the handler: the exception may be the user's own)
        if caught is not None:
            e, caught = caught, None
            try:
                if _cacheable(e):
                    rec.remember(rkey, ident, _kv.REFUSE, (e.reason, str(e)))
                with _AS_CAUGHT:
                    _RETHROW(e)
            finally:
                e = None
        self.compiles += built
        return data, ident

    def __reduce__(self):  # pragma: no cover - a worker UDF is rebuilt from its Shipment, never pickled itself
        raise TypeError("a worker's engine UDF travels as its Shipment (pythscribe.data.remote), not by itself")


def _located_entry(store: Any) -> Any:
    """The source-location authority's entry in `store` a binding refusal is made under (None: no text located)."""
    return store.located[1] if store.located is not None else None


def _holds(fn: Callable, obs: tuple, store: Any, loc: Any) -> bool:
    """Does a kept binding refusal still hold (`engine._refusal_holds`)? (control: a refusal kept for good)"""
    return _fault() == "remote_refusal_kept" or E._refusal_holds(fn, obs, store, loc)


class _Bundle:
    """What the DRIVER derives from ONE observation (a record payload): the shipped (name, text) or the driver's
    binding refusal (reason, message)."""

    __slots__ = ("done", "name", "text", "refusal", "located", "refused_under")

    def __init__(self, obs: tuple):
        self.done = False
        self.name = self.text = self.refusal = None
        self.located = None  # the engine's located text of this observation (`engine._located`)
        self.refused_under = None  # the located entry the driver's refusal was made under


_FIXED = ("_fn", "_options", "_decorated", "_kind", "_received", "_worker", "_state")  # a shipment's inputs (item 0)
_PUBLIC = ("fn", "options", "decorated", "kind")


def _options_view(pairs: tuple) -> types.MappingProxyType:
    """The options as main's read-only mapping, built fresh from the state's immutable pairs on every read (a
    mutation of the dict behind one view, `gc.get_referents` included, reaches nothing else)."""
    if _fault() == "remote_options_shared":  # control: one shared dict behind every view (the nested path)
        return _OPTIONS_PLANT.setdefault(pairs, types.MappingProxyType(dict(pairs)))
    return types.MappingProxyType(dict(pairs))


_OPTIONS_PLANT: dict = {}  # (written only by the `remote_options_shared` control)


class _State(tuple):
    """THE frozen state of one shipment (#638), shared by the shipment and its worker UDF: (callable, options as
    (key, value) pairs, `decorated`, kind, received (name, text), worker side). A tuple of immutables: no Python code
    can rebind an item or mutate a nested one. Built once, by `Shipment.__new__` / `_restore_shipment`, from the
    values main's construction and restore code computed. It never travels by itself; a shipment travels as its wire
    record (`Shipment.__getstate__`)."""

    __slots__ = ()

    def __new__(cls, fn: Callable, options: tuple, decorated: bool, kind: str | None,
                received: tuple, worker: bool) -> "_State":
        return tuple.__new__(cls, (fn, options, decorated, kind, received, worker))

    def __init_subclass__(cls, **kwargs: Any) -> None:
        raise TypeError("engine=wasm: a shipment's state is not subclassable")

    def __reduce_ex__(self, protocol: Any) -> Any:
        raise TypeError("engine=wasm: a shipment's state travels only inside its Shipment (whose restore validates "
                        "it), never by itself")

    fn = property(operator.itemgetter(0))
    options = property(lambda self: _options_view(self[1]))
    decorated = property(operator.itemgetter(2))
    kind = property(operator.itemgetter(3))
    received = property(operator.itemgetter(4))
    worker = property(operator.itemgetter(5))


def _exact(cls: Any) -> None:
    """Exact-class admission (#638): a subclass (even one that skipped `__init_subclass__` through a preceding
    mixin) could serve another callable through its own accessors."""
    if cls is not Shipment:
        raise TypeError(f"engine=wasm: a shipment is admitted only as `Shipment` itself, not "
                        f"{getattr(cls, '__qualname__', cls)} (its state is fixed by Shipment's own code)")


# a shipment's element, by position: THE frozen state, this process's lock and binding records, the constructor's
# own arguments (identity-checked by the first `__init__`: `type.__call__` hands `__init__` what `__new__` got)
_S_STATE, _S_LOCK, _S_SENT, _S_ARGS = range(4)


def _shipment(cls: Any, state: _State, args: tuple | None) -> "Shipment":
    _exact(cls)
    if _SEAL_MODE == "refused":  # (#638 fail-closed: every worker and strict view is built from a shipment)
        raise RuntimeError(f"engine=wasm: a Shipment cannot be built in this process: its state cannot be sealed "
                           f"(neither the immutable-type flag nor the audit hook is available: {_SEAL_WHY})")
    self = itertools.repeat.__new__(cls, (state, E._process_lock(), _kv.Verdicts(_Bundle), args))
    object.__setattr__(self, "_udf", None)  # (this process's own slots: written here, internally, once)
    object.__setattr__(self, "_first", None)
    object.__setattr__(self, "_built", args is None)  # (a restored shipment is built; a new one binds in `__init__`)
    return self


def _ship_inputs(fn: Callable, fallback: str | None, fuel: int | None, skip_nulls: bool, decorated: bool,
                 kind: str | None) -> tuple:
    """main's construction expressions, in main's order: the callable checked, then the options, the flag, the kind
    and the received name."""
    if not callable(fn):
        raise TypeError(f"engine=wasm: {fn!r} is not callable")
    return (fn, {"fallback": E._fallback_mode(fallback), "fuel": fuel, "skip_nulls": bool(skip_nulls)},
            bool(decorated), _kind_of(kind), (getattr(fn, "__name__", None), None), False)


def _wire_inputs(state: dict) -> tuple:
    """main's `__setstate__` expressions, in main's order: the wire version first, then the record's fields."""
    if state.get("v") != WIRE_VERSION:
        raise E._errors().WasmInternalError(f"engine=wasm shipment of wire version {state.get('v')!r}; this "
                                            f"worker reads version {WIRE_VERSION} (driver and workers must run "
                                            "the same pythscribe)")
    return (state["fn"], dict(state["options"]), bool(state["decorated"]), _kind_of(state["kind"]),
            (state["name"], state["text"]), True)


def _state_of(fn: Callable, options: dict, decorated: bool, kind: str | None, received: tuple,
              worker: bool) -> _State:
    # (`options` is the dict its caller built for this call: its pairs, read once, are the state's)
    return _State(fn, tuple(dict.items(options)), decorated, kind, tuple(received), worker)


def _restore_shipment(state: dict) -> "Shipment":
    """THE restore of a shipment from its wire record (`Shipment.__reduce__`: pickle, copy and deepcopy): main's
    `__setstate__` statements, then the element."""
    return _shipment(Shipment, _state_of(*_wire_inputs(state)), None)


def _already(st: _State) -> AttributeError:
    return AttributeError(f"engine=wasm: this Shipment already carries `{getattr(st[0], '__name__', '?')}`; a "
                          "shipment's callable and options are fixed for its life (build a new Shipment)")


def _s_read(i: int) -> property:
    return property(lambda self: _ELEMENT(self)[_S_STATE][i])


class Shipment(itertools.repeat, metaclass=_SealedType):
    """One `engine=wasm` UDF as it travels to remote workers (the module docstring is its contract). Build it on the
    driver; the host framework pickles it inside its own UDF object; on each worker, `udf` binds and `kernel` asks.
    Its callable, options and flag are fixed for its life (contract item 0): one frozen `_State`, the ELEMENT of its
    `itertools.repeat` base (written once by `__new__`; no slot, dict entry or re-initialisation reaches it); no
    instance `__dict__`; every attribute write refused."""

    __slots__ = ("_udf", "_first", "_built", "__weakref__")
    __iter__ = None  # (the repeat's protocol, closed to main's answers: see `_Sealed`)
    __next__ = _not_an_iterator
    __length_hint__ = _no_length_hint

    def __init_subclass__(cls, **kwargs: Any) -> None:
        raise TypeError(f"engine=wasm: {cls.__qualname__}: Shipment is not subclassable (one callable per shipment, "
                        "fixed by Shipment's own code)")

    def __new__(cls, fn: Callable, *, fallback: str | None = None, fuel: int | None = None,
                skip_nulls: bool = True, decorated: bool = True, kind: str | None = None) -> "Shipment":
        st = _state_of(*_ship_inputs(fn, fallback, fuel, skip_nulls, decorated, kind))
        return _shipment(cls, st, (fn, fallback, fuel, skip_nulls, decorated, kind))

    def __init__(self, fn: Callable, *, fallback: str | None = None, fuel: int | None = None,
                 skip_nulls: bool = True, decorated: bool = True, kind: str | None = None) -> None:
        """The first call (`type.__call__`, right after `__new__` with these same arguments) binds the first bundle
        (main's last statement); any other call is a replacement: main's argument expressions, then the refusal."""
        el = _ELEMENT(self)
        args = el[_S_ARGS]
        if not self._built and args is not None and all(a is b for a, b in zip(
                args, (fn, fallback, fuel, skip_nulls, decorated, kind))):
            object.__setattr__(self, "_built", True)
            self._bundle()  # bound now (a binding error that is not a refusal raises here, as before)
            return
        _ship_inputs(fn, fallback, fuel, skip_nulls, decorated, kind)
        raise _already(el[_S_STATE])

    def __reduce__(self):
        """A shipment travels as its wire record (`__getstate__`) and is restored by `_restore_shipment`."""
        return (_restore_shipment, (self.__getstate__(),))

    __class__ = property(_own_class, lambda self, v: Shipment.__setattr__(self, "__class__", v),
                         lambda self: Shipment.__delattr__(self, "__class__"))

    def __setattr__(self, name: str, value: Any) -> None:
        if name in _PUBLIC or name in _FIXED:
            if name == "fn" and _fault() == "remote_fn_assignable":  # control: round 3's writable callable
                _FN_PLANT[id(self)] = (weakref.ref(self), value)
                return
            raise AttributeError(f"engine=wasm: `{name}` of {self!r} is fixed for its life (one callable per "
                                 "shipment); build a new Shipment instead")
        if name == "_udf" and value is not None and getattr(value, "_ship", None) is not self:
            raise AttributeError(f"engine=wasm: the worker UDF of {self!r} is built from this shipment only (a UDF "
                                 "of another shipment runs another callable)")
        if name == "_udf":
            raise AttributeError(f"engine=wasm: the worker UDF of {self!r} is built once, by its first `udf` request, "
                                 "and kept for the shipment's life; it cannot be replaced or reset")
        raise AttributeError(f"engine=wasm: {self!r} takes no attribute `{name}`: a shipment's state is fixed for its "
                             "life (build a new Shipment)")

    def __delattr__(self, name: str) -> None:
        if name in _PUBLIC or name in _FIXED:
            raise AttributeError(f"engine=wasm: `{name}` of {self!r} is fixed for its life (one callable per "
                                 "shipment); it cannot be deleted")
        raise AttributeError(f"engine=wasm: `{name}` of {self!r} cannot be deleted: a shipment's state is fixed for "
                             "its life")

    @property
    def fn(self) -> Callable:
        """The callable this shipment carries (as transported; `python_fn` is its oracle)."""
        if _FN_PLANT:  # (written only by the `remote_fn_assignable` control)
            p = _FN_PLANT.get(id(self))
            if p is not None and p[0]() is self:
                return p[1]
        return _ELEMENT(self)[_S_STATE][0]

    @property
    def options(self) -> types.MappingProxyType:
        """The options (`fallback`, `fuel`, `skip_nulls`), read-only (a fresh view per read)."""
        return _options_view(_ELEMENT(self)[_S_STATE][1])

    @property
    def decorated(self) -> bool:
        return _ELEMENT(self)[_S_STATE][2]

    @property
    def kind(self) -> str | None:
        """The entry's kind (contract item 1): "K1" when the entry calls the callable once per element, else None."""
        return _ELEMENT(self)[_S_STATE][3]

    # main's private names, read-only views of the one element (the transport's own code reads them)
    _state = property(lambda self: _ELEMENT(self)[_S_STATE])
    _lock = property(lambda self: _ELEMENT(self)[_S_LOCK])
    _sent = property(lambda self: _ELEMENT(self)[_S_SENT])  # this process's bundles, one per observation of `fn`
    _fn = _s_read(0)
    _options = property(lambda self: _options_view(_ELEMENT(self)[_S_STATE][1]))
    _decorated = _s_read(2)
    _kind = _s_read(3)
    _received = _s_read(4)
    _worker = _s_read(5)

    def _bundle(self) -> _Bundle:
        """The bundle of the state of `fn` NOW: the record's own, derived once from its observation (on a worker that
        re-ships, the text it received is verified against that observation like any shipped text)."""
        if _fault() == "remote_driver_bundle_pinned" and self._first is not None:
            rec = self._first  # control: the first bundle for the shipment's lifetime, whatever the state
        else:
            rec = self._sent.record(E._observe(self.fn))
        if self._first is None:
            object.__setattr__(self, "_first", rec)  # (read only by the mutant above)
        b = rec.payload
        if b.done and b.refusal is not None and not _holds(self.fn, rec.obs, b, b.refused_under):
            b.done, b.refusal = False, None  # (the text the driver was refused on changed: bind again)
        if not b.done:
            caught = None
            try:
                b.name, b.text, _ = bind_here(self.fn, *self._received, decorated=self.decorated, obs=rec.obs,
                                              store=b)  # (the text travels; each worker derives its own parts)
            except BaseException as e:  # noqa: BLE001 -- recorded, never raised here: the worker decides (contract 2)
                caught = e  # (decided after the handler: the exception may be the user's own)
            if caught is not None:
                e, caught = caught, None
                try:
                    if not _is_refusal(e):
                        with _AS_CAUGHT:
                            _RETHROW(e)
                    b.name, b.text = self._received[0], None
                    b.refusal = (getattr(e, "reason", None), str(e))
                    b.refused_under = _located_entry(b)
                finally:
                    e = None
            b.done = True
        return b

    @property
    def name(self) -> str | None:
        """The kernel's name: as received from the driver (a worker), else as bound to the state of `fn` now."""
        return self._received[0] if self._worker else self._bundle().name

    @property
    def text(self) -> str | None:
        return self._bundle().text

    @property
    def driver_refusal(self) -> tuple | None:
        return self._bundle().refusal

    def __getstate__(self) -> dict:
        b = self._bundle()  # the state being pickled (the host pickles `fn` in this same call)
        return {"v": WIRE_VERSION, "fn": self.fn, "name": b.name, "text": b.text, "driver_refusal": b.refusal,
                "decorated": self.decorated, "options": dict(self.options),
                "kind": None if _fault() == "remote_kind_dropped" else self.kind}  # (control: the wire drops it)

    def __setstate__(self, state: dict) -> None:
        """Every shipment carries its state from `__new__` (a restore is `_restore_shipment`): a `__setstate__` on a
        live shipment is a replacement. main's expressions run first (the version check, the record's fields), then
        the refusal."""
        _wire_inputs(state)
        raise _already(_ELEMENT(self)[_S_STATE])

    @property
    def python_fn(self) -> Callable:
        """The CPython oracle: the transported callable itself (a `@wasm` kernel's own body)."""
        if _fault() == "remote_callable_rebuilt":  # mutant: the oracle rebuilt from the text in a fresh namespace
            return _rebuilt(*self._received) or _raw(self.fn)
        return _raw(self.fn)

    @property
    def udf(self) -> WorkerUdf:
        """The engine UDF of THIS deserialised shipment (its options, counters and records), built once."""
        u = self._udf
        if u is not None and type(u) is WorkerUdf and _ELEMENT(u)[_SHIP] is self:  # exact-class admission
            return u
        with self._lock:
            if self._udf is None:
                if _fault() == "remote_udf_reused":  # mutant: one UDF per name for the whole process
                    with _OUTCOMES_LOCK:
                        hit = _REUSED.get(self._received[0])
                    if hit is not None:
                        object.__setattr__(self, "_udf", hit)
                        return hit
                object.__setattr__(self, "_udf", self._bind())
                if _fault() == "remote_udf_reused":
                    with _OUTCOMES_LOCK:
                        _REUSED.setdefault(self._received[0], self._udf)
            u = self._udf
            if type(u) is not WorkerUdf or _ELEMENT(u)[_SHIP] is not self:
                raise E._errors().WasmInternalError(f"engine=wasm: {self!r} holds a worker UDF it did not build "
                                                    f"({type(u).__qualname__}); refused")
            return u

    def _bind(self) -> WorkerUdf:
        return WorkerUdf(self)  # built FROM the shipment: its callable, options, flag and received text

    def kernel(self, lanes: list, *, entry: str, observed: str | None = None) -> tuple[Any, str | None]:
        """(the engine module for `lanes`, None), or (None, the refusal's reason) when THE authority routes this call
        to the oracle; raises when it does not (`fallback="raise"`, or not a COMPILE refusal)."""
        u = self.udf
        try:
            return u.kernel(list(lanes), observed=observed), None
        except BaseException as e:  # noqa: BLE001 -- the authority decides; the oracle runs after the handler
            err = e
        if not E.offer_fallback(u, err, entry, E.COMPILE):
            raise err
        return None, getattr(err, "reason", None)

    def refuse(self, e: BaseException, *, entry: str) -> str | None:
        """An entry's own admission refusal `e` (a kind, an arity, a result it does not assemble): THE authority's
        verdict -- returns the reason (run the oracle) or raises `e`."""
        if not E.offer_fallback(self.udf, e, entry, E.COMPILE):
            raise e
        return getattr(e, "reason", None)

    def __repr__(self) -> str:
        return f"<pythscribe Shipment {_ELEMENT(self)[_S_STATE][4][0]}>"


def _kind_of(kind: Any) -> str | None:
    """`kind` validated: one of `KINDS` (an entry states only what its own call establishes)."""
    if kind not in KINDS or (kind is not None and type(kind) is not str):
        raise ValueError(f"engine=wasm: a Shipment's kind is one of {KINDS} (\"K1\": the entry calls the callable "
                         f"once per element), not {kind!r}")
    return kind


def _rebuilt(name: str | None, text: str | None) -> Callable | None:
    """(the `remote_callable_rebuilt` mutant only) the function rebuilt from its text in a fresh namespace."""
    if not name or not text:
        return None
    ns: dict = {"__name__": "__pythscribe_udf__"}
    exec(compile(text, f"<rebuilt {name}>", "exec", dont_inherit=True), ns)  # noqa: S102 -- test mutant only
    return ns.get(name)


def elementwise(f: Callable, series: tuple) -> Any:
    """The plain vectorised UDF of an ELEMENT-wise body over pandas Series: one column is `Series.map(s, f)`; several
    are `Series.map` over the row positions, row i calling `f` with the i-th element of EVERY column, each element as
    `Series.__iter__` yields it (a numpy int64 / float64 / bool element is a Python int / float / bool, as `map` hands
    it). The result's dtype is pandas' own `Series.map` inference in both cases (no second copy of it)."""
    import pandas as pd

    if not series:
        return f()
    if len(series) == 1:
        return pd.Series.map(series[0], f)
    cols = [list(s) for s in series]
    if _fault() == "remote_oracle_drops_args":
        cols = cols[:1]  # mutant: only the first column reaches `f`
    n = len(cols[0]) if cols else 0
    if any(len(c) != n for c in cols):
        raise ValueError(f"engine=wasm: the argument columns have different lengths {[len(c) for c in cols]}")
    rows = pd.Series(range(n), index=series[0].index if series else None, dtype="int64")
    return pd.Series.map(rows, lambda i: f(*[c[i] for c in cols]))


# the names a built worker keeps in its instance dict (`WasmUdf.__init__`, the per-call counters and caches): a
# class-level data descriptor of one of them would shadow it, so each is sealed on the metatype too (a drift test drives
# a worker through every entry and checks its dict against this tuple)
_WORKER_STATE = ("_name", "_lock", "compiles", "batch_crossings", "batch_rows", "last_batch_meta", "last_timing",
                 "fallbacks", "last_fallback_reason", "_fallback_warned", "kind_why", "__wrapped__", "_strict_view",
                 "_report_keys", "last_row_stats", "last_field_reports", "_function_name", "_declared")
# the names the package probes with a default (`getattr(x, name, default)` / `hasattr`): a class-level entry of one
# of them would change what such a probe answers on a worker, so each is sealed too (a drift test scans the package)
_PROBED = ("BaseExtension", "Categorical", "Enum", "O_CLOEXEC", "O_EVTONLY", "TYPE_ANNOTATION", "_advised", "_data",
           "_ship", "add_note", "co_code", "co_positions", "co_qualname", "compiler_replaced", "compiler_verdict",
           "decorator_list", "domain_reason", "dtype", "engine_artifact", "exports_table", "gettotalrefcount",
           "kqueue", "missing_returned", "na_value", "name", "parameter", "reason", "register_at_fork",
           "returned_unrepresentable", "route", "row", "row_stats", "storage", "sum", "tobytes", "top", "type_params",
           "tz", "wasm_err_code")
_SEALED = (Shipment, _Sealed, WorkerUdf, _StrictView)
_SEALED_IDS = frozenset(map(id, _SEALED))


class _SealHookLive(Exception):
    """`_seal_audit`'s answer to the guarded write on THIS module's `_HOOK_PROBE`: the hook is installed, and its
    refusal of an `object.__setattr__` event comes back out of the audited operation."""


class _HookProbe:
    """The confirmation's throwaway object: `__class__` assignment to `object` audits, then can never land."""

    __slots__ = ()


_HOOK_PROBE = _HookProbe()  # (one per module copy: another copy's hook passes over it, by identity)
_SET_CLASS = object.__dict__["__class__"].__set__  # (`Objects/typeobject.c:object_set_class`, read once)


def _seal_audit(event: str, args: tuple) -> None:
    """The audit hook (`sys.addaudithook`): refuse `object_set_class` on a sealed object, and every audited write or
    delete on a sealed class (`__class__`, `__bases__`, `__name__`, ...). Membership by `id`: no user hook runs.
    It answers the guarded write on this copy's own probe by raising `_SealHookLive` (`_audit_hook_unconfirmed`)."""
    if (event == "object.__setattr__" or event == "object.__delattr__") and len(args) >= 2:
        obj = args[0]
        if id(obj) in _SEALED_IDS:
            raise _immutable(obj, args[1])
        if id(type(obj)) in _SEALED_IDS and type(args[1]) is str and args[1] == "__class__":
            # (`Objects/typeobject.c:object_set_class_world_stopped`: the refusal of an immutable type)
            raise TypeError("__class__ assignment only supported for mutable types or ModuleType subclasses")
        if obj is _HOOK_PROBE:
            raise _SealHookLive()


def _seal_inventory() -> list:
    """Every non-special name the sealed classes can be asked for: their MRO namespaces, a worker's instance-dict
    names, the package's probes."""
    names = {n for c in _SEALED for b in _TYPE_MRO(c) for n in _TYPE_DICT(b) if not _special(n)}
    names.update(n for n in _WORKER_STATE + _PROBED if not hasattr(type, n))
    return sorted(names)


def _set_immutable(cls: type, on: bool) -> None:
    """Set or clear `Py_TPFLAGS_IMMUTABLETYPE` on `cls` (the word `engine._type_flags_offset` confirmed); flag mode
    only (the tests' instrumentation lifts the seal through it)."""
    import ctypes

    word = ctypes.c_ulong.from_address(id(cls) + _FLAGS_AT)
    word.value = word.value | E._IMMUTABLETYPE if on else word.value & ~E._IMMUTABLETYPE


_FLAGS_AT: "int | None" = None  # the confirmed offset of `tp_flags` in flag mode (set by `_seal_classes`)
_SEAL_PROBE_NAME = "_pyths_seal_probe"  # the throwaway name the read-back writes (a name no class or probe uses)


class _SealUnconfirmed(Exception):
    """The flag write did not hold on a class (raised inside `_seal_by_flag`, caught by `_seal_classes`)."""


def _flag_holds(cls: type, word: Any, want: int) -> bool:
    """After the write: the word reads back, `__flags__` reports the bit, and `type_setattro` refuses a class-level
    write of a throwaway name (were it accepted, it is deleted again)."""
    if word.value != want or cls.__flags__ != want:
        return False
    try:
        type.__setattr__(cls, _SEAL_PROBE_NAME, 1)
    except TypeError:
        return True
    type.__delattr__(cls, _SEAL_PROBE_NAME)
    return False


def _seal_by_flag(at: int) -> None:
    """The immutable-type flag on every sealed class and the metatype, all or nothing: every word is located and
    checked against its class's `__flags__` BEFORE anything is written; each write is read back (`_flag_holds`); on
    any mismatch or exception every word written is restored and the exception propagates."""
    import ctypes

    words = []
    for cls in _SEALED + (_SealedType,):
        word = ctypes.c_ulong.from_address(id(cls) + at)
        if word.value != cls.__flags__ or word.value & E._IMMUTABLETYPE:
            raise _SealUnconfirmed(f"the word of {cls.__qualname__} is not its flags")
        words.append((cls, word, word.value))
    written = []
    caught = None
    try:
        for cls, word, old in words:
            written.append((word, old))
            word.value = old | E._IMMUTABLETYPE
            if not _flag_holds(cls, word, old | E._IMMUTABLETYPE):
                raise _SealUnconfirmed(f"the flag did not hold on {cls.__qualname__}")
    except BaseException as e:
        caught = e  # (decided after the handler: the exception may be the user's own)
    if caught is not None:
        e, caught = caught, None
        try:
            for word, old in reversed(written):  # each on its own: one restore that raises must not skip the others
                try:
                    word.value = old
                except Exception:  # noqa: BLE001 -- (a write that raised may not have happened: its word is still old)
                    pass
            with _AS_CAUGHT:
                _RETHROW(e)
        finally:
            e = None


def _audit_hook_unconfirmed() -> str | None:
    """None when THIS module's `_seal_audit` is installed and its refusal of the event it guards comes back out of an
    audited operation, else why not. The operation is the guarded write itself, on this copy's probe:
    `Objects/typeobject.c:object_set_class` raises `object.__setattr__` after its `PyType_Check` and before the layout
    and mutable-type checks, so the probe's `__class__` assignment to `object` is audited and can never land (CPython
    refuses it next). `Python/sysmodule.c:sys_audit_tstate` calls the hooks in order and stops at the first that
    raises; `sys_addaudithook_impl` adds nothing when an installed hook raises an `Exception` on `sys.addaudithook`.
    So `_SealHookLive` comes back only if our hook was added and every earlier hook admits the guarded event; an
    earlier copy of this module's hook passes over this copy's probe (its identity test is false)."""
    caught, typed = None, False
    try:
        _SET_CLASS(_HOOK_PROBE, object)
    except _SealHookLive:
        return None
    except TypeError as e:
        caught = e  # (worded after the handler: `str(e)` dispatches on the exception's class)
        typed = True
    except Exception as e:  # noqa: BLE001 -- an earlier hook refused the guarded event: ours cannot be shown to run
        caught = e
    if caught is not None:
        e, caught = caught, None
        try:
            if typed:
                if type(_HOOK_PROBE) is _HookProbe and "__class__ assignment only supported" in _exc_str(e):
                    return "audit hook unconfirmed: sys.addaudithook did not add it (an installed audit hook vetoed it)"
                return f"audit hook unconfirmed: {type(e).__name__}: {_exc_str(e)}"
            return ("audit hook unconfirmed: an earlier audit hook refused object.__setattr__: "
                    f"{type(e).__name__}: {_exc_str(e)}")
        finally:
            e = None
    return "audit hook unconfirmed: the probe's __class__ assignment was not refused"


def _seal_by_audit() -> str | None:
    """The fallback seal: the metatype's descriptors for every sealed name and the audit hook, the hook CONFIRMED.
    Answers None, or why the hook is not confirmed."""
    for n in _seal_inventory():
        type.__setattr__(_SealedType, n, _ClassName(n))
    type.__setattr__(_SealedType, "__module__", _ModuleEntry(_TYPE_DICT(_SealedType)["__module__"]))
    type.__setattr__(_SealedType, "__doc__", _DocEntry(_TYPE_DICT(_SealedType)["__doc__"]))
    sys.addaudithook(_seal_audit)
    return _audit_hook_unconfirmed()


def _seal_classes() -> tuple:
    """Seal the classes, once, at import, after every sealed class exists; THE one place the seal mode is chosen, and
    every mode it answers is confirmed.
    The immutable-type flag is an optimisation (zero per-row cost) over the audit seal: it is used only where the build
    is one it was verified on (`engine._flag_build_refusal`), the word is confirmed on a throwaway class
    (`engine._type_flags_offset`) and every production write reads back (`_seal_by_flag`). Every failure of any of
    these, an exception of any kind included (a ctypes call refused by an audit hook), selects the audit seal for ALL
    classes, with no class left flagged. The audit seal counts only once its hook is confirmed live
    (`_audit_hook_unconfirmed`); where it is not, the mode is "refused": no shipment is built in this process
    (`_shipment`). Answers (mode, offset or None, the reason the flag (and the hook) was not used, or None)."""
    caught = None
    try:
        why = E._flag_build_refusal(E._build_facts())
        at = None
        if why is None:
            at = E._type_flags_offset()
            if at is None:
                why = "offset-unconfirmed"
        if why is None:
            _seal_by_flag(at)
            return "flag", at, None
    except Exception as e:  # noqa: BLE001 -- every failure of the optimisation selects the fallback seal
        caught = e  # (decided after the handler: the exception may be the user's own)
    if caught is not None:
        e, caught = caught, None
        try:
            why = f"{type(e).__name__}: {_exc_str(e)}"
        finally:
            e = None
    unconfirmed = _seal_by_audit()
    if unconfirmed is None:
        return "audit", None, why
    return "refused", None, f"{why}; {unconfirmed}"


_SEAL_MODE, _FLAGS_AT, _SEAL_WHY = _seal_classes()
