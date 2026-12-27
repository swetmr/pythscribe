"""The engine handler gate, decided at the SINK at run time: while an engine handler is active, no Python code
outside the committed module list (`ALLOWED`: the engine's own modules and the stdlib modules its handlers call)
may start.

A handler is active from its `except` clause's entry to its exit, and for a `finally` body while it runs: a frame of
`pythscribe/data/engine.py` or `remote.py` whose current line lies in one of its OWN handler regions
(`engine_handler_gate.handler_regions`, from the file's AST). The check is CPython's own call event: a
`sys.monitoring` tool (PEP 669, `Python/instrumentation.c`) registered for `PY_START`, `PY_RESUME` and `PY_THROW`
sees every entry into Python code, a generator or coroutine resumed or thrown into included, whatever dispatch
point reached it (a slot in `Objects/typeobject.c`'s `slotdefs`, `PyObject_Format`, a special lookup in
`Python/ceval.c`, a descriptor, a metaclass method, an audit hook, `builtins.__import__`). A code object of an
allowed module is answered with `sys.monitoring.DISABLE` (`Python/instrumentation.c`: that event of that code object
is never reported again), so the engine pays once per code object. Any other code object is judged at every start:
the stack is walked, and an engine / remote frame inside one of its handler regions makes the start a RED row.

Round 9 (Codex r8 B1): CPython also runs user code with no frame-entry event. (i) Audit hooks run with monitoring
suspended (`Python/sysmodule.c:sys_audit_tstate`): the sink registers its OWN audit hook first (`install_audit_hook`,
before the tree is imported; hooks run in registration order) and records every audit event raised while a handler
is active, so a handler's audited operation is RED whenever a user audit hook could observe it. (ii) A special method
backed by a C callable (`staticmethod(functools.partial(...))`, a bound builtin) starts no Python frame
(`Objects/typeobject.c:slot_tp_hash` -> `vectorcall_method`): the tool also listens to `CALL` / `C_RETURN` /
`C_RAISE`, and a `CALL` made while a handler is active whose callable or first argument carries a user-provided
C-backed callable (`c_backed`) is a RED row.

A finalizer is recorded apart, by identity: the code's qualname AND defining module, the engine function and region
kind it ran in, counted per driver and variant (`finalizer_counts`). CPython runs it where the last reference drops
(`Objects/object.c:_Py_Dealloc`), and `except ... as e` drops `e` at the handler's end
(`Python/codegen.c:codegen_try_except`), as main does. An explicit `x.__del__()` (or `g.close()`) is an ordinary
row: the sink notes each `CALL`'s Python callee, and a start that follows a `CALL` of the same code is no finalizer.

Round 9 (Codex r8 B2, a NOTE): the module list is keyed on code IDENTITY (`allowed_codes`: the code objects of the
functions whose `__globals__` is an allowed module's namespace, and the code constants nested in them), not on
`co_filename`.

The operands are GENERATED (`dunder_catalogue`, `attribute_names`, `operand_variants`): every special method name
CPython dispatches (the slot wrappers and special method descriptors of every built-in C type, introspected, and the
names the language reference documents as `object.__x__(...)`, `pydoc_data.topics`), each tagged with the
statement category that reaches it, x the placements plain class / metaclass / data descriptor / `str` subclass.

The static scan (`engine_handler_gate.handler_problems`) is an advisory report only.
"""
from __future__ import annotations

import os
import re
import sys
import threading

# ------------------------------------------------------------------ the committed module list
# {module: reason}. A code object is allowed when it is one of the module's own code objects (`allowed_codes`: by
# identity, round 9; round 8 matched `co_filename`, which a code object can be given). Each entry is load-bearing:
# dropping it alone turns the head gate RED
# on the interpreter(s) named in `NEEDED_ON` (`test_engine_handler_gate.py`), and an entry no handler run needs on
# any interpreter is a stale entry (RED).
ALLOWED = {
    "pythscribe.data.engine": "the engine itself (its handlers, and the engine functions they call)",
    "pythscribe.runtime.status": "the engine's test-fault switch `_fault()` (a mutant guard in a handler reads it; it "
                                 "reads `os.environ` only)",
    "os": "`os.environ` lookups (`_Environ.__getitem__` and its key `encode`), from `_fault()`",
    "_collections_abc": "`Mapping.get` on `os.environ`, from `_fault()`",
}
# the interpreters on which the head gate needs each entry (measured, `--need`; `test_engine_handler_gate.py` checks
# that dropping an entry is RED exactly where it is listed as needed)
NEEDED_ON: dict = {}

# ------------------------------------------------------------------ the generated operand catalogue
# statement category -> the special methods a handler statement of that kind reaches (CPython: `if x` / `not x` /
# `and` / `or`: `PyObject_IsTrue` -> `nb_bool`, else `mp_length` / `sq_length`; f-string / `format` / `str` / `repr`:
# `PyObject_Format`, `PyObject_Str`, `PyObject_Repr`; `==` / `<` ...: `PyObject_RichCompare`; a dict / set key:
# `PyObject_Hash` (+ `__eq__` on a collision); `x.a` / `getattr`: `PyObject_GetAttr` -> `tp_getattro`; `x(...)`:
# `tp_call`; `for` / `in` / unpacking: `PyObject_GetIter`, `tp_iternext`, `sq_contains`, `mp_subscript`)
CATEGORIES = {
    "truthiness": ("__bool__", "__len__"),
    "format": ("__format__", "__str__", "__repr__", "__bytes__", "__fspath__"),
    "compare": ("__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__"),
    "hash": ("__hash__",),
    "attribute": ("__getattribute__", "__getattr__", "__setattr__", "__delattr__", "__dir__", "__get__", "__set__",
                  "__delete__", "__set_name__"),
    "call": ("__call__", "__new__", "__init__", "__init_subclass__", "__instancecheck__", "__subclasscheck__",
             "__mro_entries__", "__prepare__", "__class_getitem__"),
    "iteration": ("__iter__", "__next__", "__reversed__", "__contains__", "__getitem__", "__setitem__",
                  "__delitem__", "__length_hint__", "__missing__", "__aiter__", "__anext__", "__await__"),
}
# never generated as a hook, each with its reason
EXCLUDED = {
    "__del__": "a finalizer runs where CPython drops the last reference: the lifetime rows compare its timing with main",
    "__subclasses__": "a `type` method returning the live subclass list (`type.__subclasses__`); no dispatch reads it",
    "__alloc__": "`bytearray`'s allocation size, read by no dispatch",
    "__getformat__": "`float`'s format query, read by no dispatch",
    "__getinitargs__": "`datetime`'s pickle helper, read by no dispatch",
    "__annotate__": "a function / class attribute (PEP 649), not a method a value dispatches to",
}
CLASS_METHODS = frozenset({"__init_subclass__", "__class_getitem__", "__prepare__", "__subclasshook__"})


# extension modules not imported for the catalogue: importing them changes the terminal or needs a display
_NO_IMPORT = ("_test", "readline", "_curses", "_tkinter", "_gdbm", "_dbm", "xx")


def _c_types() -> set:
    """Every type reachable from `object.__subclasses__()` after importing the interpreter's built-in modules
    (`sys.builtin_module_names`) and its extension modules (`lib-dynload`); C-implemented methods are told apart by
    their descriptor kind (`dunder_catalogue`), so an extension module's heap types (`PyType_FromSpec`) count."""
    import importlib
    import pkgutil
    import sysconfig
    names = list(sys.builtin_module_names)
    dyn = os.path.join(sysconfig.get_path("platstdlib"), "lib-dynload")
    if os.path.isdir(dyn):
        names += [m.name for m in pkgutil.iter_modules([dyn])]
    for name in names:
        if name not in sys.modules and not name.startswith(_NO_IMPORT):
            try:
                importlib.import_module(name)
            except Exception:  # noqa: BLE001 -- a module this build cannot import has no types to read
                pass
    import warnings
    seen, todo = {object}, [object]
    with warnings.catch_warnings():  # (a deprecated alias class warns when hashed)
        warnings.simplefilter("ignore")
        return _walk(seen, todo)


def _walk(seen, todo):
    while todo:
        t = todo.pop()
        subs = type.__subclasses__(t) if t is not type else type.__subclasses__(type)
        for s in subs:
            if s not in seen:
                seen.add(s)
                todo.append(s)
    return seen


_DUNDER = re.compile(r"^__[a-z][a-z0-9_]*__$")
_CACHE: dict = {}
_FRESH = False  # set in the fresh catalogue process (`--catalogue`)


def dunder_catalogue() -> dict:
    """{special method name: category}: the slot wrappers / method descriptors of every built-in C type
    (introspected), together with every `object.__x__(...)` / `type.__x__(...)` the language reference documents
    (`pydoc_data.topics`), minus `EXCLUDED`. A name in no `CATEGORIES` entry is "other" (numbers, `with`, pickling,
    buffers, ...)."""
    if "dunders" in _CACHE:
        return _CACHE["dunders"]
    if not _FRESH:
        # computed in a fresh interpreter (`-I -S`: no site-packages, nothing imported beforehand), so the catalogue
        # is the interpreter's alone -- the same in the probe's process and in pytest's, whatever either has loaded
        import json
        import subprocess
        out = subprocess.run([sys.executable, "-I", "-S", os.path.abspath(__file__), "--catalogue"], check=True,
                             capture_output=True, text=True).stdout
        _CACHE["dunders"] = json.loads(out)
        return _CACHE["dunders"]
    kinds = ("wrapper_descriptor", "method_descriptor", "classmethod_descriptor", "builtin_function_or_method")
    names = set()
    for t in _c_types():
        for k, v in vars(t).items():
            if _DUNDER.match(k) and type(v).__name__ in kinds:
                names.add(k)
    try:
        from pydoc_data.topics import topics
        names |= set(re.findall(r"\b(?:object|type|class|cls|metaclass|self)\.(__[a-z][a-z0-9_]*__)\(",
                                "\n".join(topics.values())))
    except ImportError:  # (a build without pydoc_data: the introspected set alone)
        pass
    # the protocols the stdlib defines in Python (`collections.abc`, `contextlib`'s abstract context managers,
    # `os.PathLike`, `numbers`, `typing`'s `Supports*`), and the special names `copy` / `copyreg` / `pickle` look up
    import collections.abc
    import contextlib
    import copy
    import copyreg
    import numbers
    import pickle
    import typing
    protos = [v for m in (collections.abc, numbers) for v in vars(m).values() if isinstance(v, type)]
    protos += [contextlib.AbstractContextManager, contextlib.AbstractAsyncContextManager, os.PathLike]
    protos += [v for k, v in vars(typing).items() if k.startswith("Supports") and isinstance(v, type)]
    for t in protos:
        names |= {k for k in vars(t) if _DUNDER.match(k) and callable(vars(t)[k])}
    for m in (copy, copyreg, pickle):
        try:
            import inspect
            names |= set(re.findall(r"(?:getattr|hasattr)\([^,()]+,\s*[\"'](__[a-z][a-z0-9_]*__)[\"']",
                                    inspect.getsource(m)))
        except (OSError, TypeError):
            pass
    names -= {"__module__", "__qualname__", "__doc__", "__dict__", "__slots__", "__weakref__", "__abstractmethods__",
              "__name__", "__main__", "__builtins__", "__class__", "__bases__", "__mro__", "__orig_bases__",
              "__parameters__", "__args__", "__origin__", "__all__", "__file__", "__spec__", "__loader__",
              "__package__", "__annotations__", "__type_params__", "__protocol_attrs__", "__flags__"}  # (attributes)
    cat = {n: c for c, ns in CATEGORIES.items() for n in ns}
    out = {n: cat.get(n, "other") for n in sorted(names) if n not in EXCLUDED}
    _CACHE["dunders"] = out
    return out


# attribute names a handler's operand may be asked for beyond the engine's own reads (CPython reads them itself):
# `__class__` (`Objects/abstract.c:object_isinstance`), `__bases__` (`abstract_get_bases`), `__name__` /
# `__qualname__` / `__module__` (`Objects/typeobject.c:type_repr`, `Lib/traceback.py`), `__traceback__` /
# `__context__` / `__cause__` / `__suppress_context__` / `__notes__` (`Lib/traceback.py`), `args`
# (`Objects/exceptions.c:BaseException_repr`)
RUNTIME_READS = ("__class__", "__bases__", "__name__", "__qualname__", "__module__", "__traceback__", "__context__",
                 "__cause__", "__suppress_context__", "__notes__", "args")
NO_DESCRIPTOR = {
    "__dict__": "replacing the instance dictionary's descriptor breaks every attribute store",
    "__weakref__": "the weak reference slot",
}


def attribute_names(sources) -> list:
    """Every attribute name `sources` (the engine's / remote's source text) read or write on any value (`x.a`, and
    the string constants passed to `getattr` / `hasattr` / `setattr` / `delattr`), and `RUNTIME_READS`; the
    descriptor placement puts a user data descriptor under each (`NO_DESCRIPTOR` excepted). A special method name is
    left to the method placements."""
    import ast
    names = set(RUNTIME_READS)
    for src in sources:
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                  and node.func.id in ("getattr", "hasattr", "setattr", "delattr") and len(node.args) >= 2
                  and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)):
                names.add(node.args[1].value)
    dunders = dunder_catalogue()
    return sorted(n for n in names if n not in NO_DESCRIPTOR and n not in dunders and n not in EXCLUDED)


PLACEMENTS = ("plain", "metaclass", "descriptor", "str subclass")


def operand_variants() -> list:
    """[(placement, dunder or None, category)]: every catalogued special method alone in the plain and metaclass
    placements (one per variant: a hook defined beside another can mask it, `__bool__` masks `__len__`), every one
    `str` has in the `str`-subclass placement, the descriptor placement once (a descriptor under every
    `attribute_names` entry: descriptors on different names do not mask each other), and each placement once with
    every hook at once."""
    cat = dunder_catalogue()
    out = [(p, None, "every hook") for p in ("plain", "metaclass", "str subclass")]
    for placement in ("plain", "metaclass"):
        out += [(placement, d, c) for d, c in cat.items()]
    out += [("str subclass", d, c) for d, c in cat.items() if hasattr(str, d) or d in ("__bool__", "__getattr__")]
    out.append(("descriptor", None, "attribute"))
    return out


# ------------------------------------------------------------------ the user classes of one variant
_ABSENT_TYPEERROR = object()


def _absent(h, self, a):
    """What a hook does when no base class defines the method: what CPython does without it."""
    if h == "__bool__":
        for b in type.__dict__["__mro__"].__get__(type(self)):
            if "__len__" in b.__dict__ and b.__dict__["__len__"] is not None and b is not _OWN[0]:
                return b.__dict__["__len__"](self) != 0
        return True
    if h == "__getattr__":
        raise AttributeError(a[0] if a else h)
    if h in ("__set__", "__delete__"):
        raise AttributeError(h)
    if h == "__get__":
        return self
    if h == "__missing__":
        raise KeyError(a[0] if a else None)
    if h == "__set_name__":
        return None
    if h in ("__length_hint__", "__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__") or h.startswith("__r") \
            or h.startswith("__i") and h not in ("__index__", "__int__", "__init__", "__invert__", "__iter__",
                                                  "__instancecheck__", "__init_subclass__"):
        return NotImplemented
    if h in ("__add__", "__sub__", "__mul__", "__matmul__", "__truediv__", "__floordiv__", "__mod__", "__divmod__",
             "__pow__", "__lshift__", "__rshift__", "__and__", "__xor__", "__or__"):
        return NotImplemented
    raise TypeError(f"'{type.__dict__['__name__'].__get__(type(self))}' does not support {h}")


_OWN = [None]


def _renamed(f, qualname: str, name: str):
    f.__code__ = f.__code__.replace(co_name=name, co_qualname=qualname)
    f.__name__ = name
    f.__qualname__ = qualname
    return f


def _method(owner_cell: list, h: str, label: str, log: list):
    """The generated hook `h` for the class in `owner_cell[0]`: it runs (a Python start the sink sees), records
    itself into the operand's effect log `log` (round 10: the effect the sink samples at handler-region boundaries),
    then does what the class would do without it (the next definition in the MRO, else `_absent`). Its code object is
    named `<label>.<h>` (each hook its own code object)."""
    mro_get = type.__dict__["__mro__"].__get__
    mark = f"{label}.{h}"

    if h in CLASS_METHODS:
        def hook(cls, *a, **k):
            log.append(mark)
            for b in mro_get(owner_cell[0])[1:]:
                if h in b.__dict__:
                    return b.__dict__[h].__get__(None, cls)(*a, **k)
            if h == "__class_getitem__":
                raise TypeError(h)
            return None
        return classmethod(_renamed(hook, f"{label}.{h}", h))
    if h == "__new__":
        def hook(cls, *a, **k):
            log.append(mark)
            for b in mro_get(owner_cell[0])[1:]:
                if "__new__" in b.__dict__:
                    new = b.__dict__["__new__"]
                    new = getattr(new, "__func__", new)
                    if b is object:
                        return new(cls)
                    return new(cls, *a, **k)
            return object.__new__(cls)
        return staticmethod(_renamed(hook, f"{label}.{h}", h))

    def hook(self, *a, **k):
        log.append(mark)
        for b in mro_get(owner_cell[0])[1:]:
            if h in b.__dict__:
                impl = b.__dict__[h]
                if h == "__init__" and b is object:  # (`Objects/typeobject.c:object_init`: the arguments were
                    return None  # the overriding `__new__`'s; without this hook `object.__init__` ignores them)
                if impl is None:  # (`__hash__ = None`: unhashable)
                    raise TypeError(f"unhashable type: '{type.__dict__['__name__'].__get__(type(self))}'")
                get = getattr(type(impl), "__get__", None)
                if get is not None:
                    impl = get(impl, self, type(self))
                return impl(*a, **k)
        _OWN[0] = owner_cell[0]
        return _absent(h, self, a)
    return _renamed(hook, f"{label}.{h}", h)


def _descriptor(owner_cell: list, name: str, label: str, log: list):
    """A user data descriptor under `name`: `__get__` / `__set__` / `__delete__` run (Python starts the sink sees),
    record themselves into the effect log `log`, then do what the lookup would do without it (the instance
    dictionary, then the next class in the MRO)."""
    mro_get = type.__dict__["__mro__"].__get__
    dict_get = object.__getattribute__

    def _next(owner):
        for b in mro_get(owner_cell[0])[1:]:
            if name in b.__dict__:
                return b.__dict__[name]
        return _ABSENT_TYPEERROR

    q = f"{label}.descriptor({name})"

    def get(self, obj, owner=None):
        log.append(q + ".__get__")
        nxt = _next(owner)
        if obj is not None:
            try:
                d = dict_get(obj, "__dict__")
            except AttributeError:
                d = None
            if d is not None and name in d and not hasattr(type(nxt), "__set__"):
                return d[name]
        if nxt is _ABSENT_TYPEERROR:
            raise AttributeError(name)
        g = getattr(type(nxt), "__get__", None)
        return g(nxt, obj, owner) if g is not None else nxt

    def set_(self, obj, value):
        log.append(q + ".__set__")
        nxt = _next(type(obj))
        s = getattr(type(nxt), "__set__", None)
        if s is not None:
            return s(nxt, obj, value)
        dict_get(obj, "__dict__")[name] = value

    def delete(self, obj):
        log.append(q + ".__delete__")
        nxt = _next(type(obj))
        dl = getattr(type(nxt), "__delete__", None)
        if dl is not None:
            return dl(nxt, obj)
        try:
            del dict_get(obj, "__dict__")[name]
        except KeyError:
            raise AttributeError(name) from None
    ns = {"__get__": _renamed(get, f"{q}.__get__", "__get__"), "__set__": _renamed(set_, f"{q}.__set__", "__set__"),
          "__delete__": _renamed(delete, f"{q}.__delete__", "__delete__")}
    return type("UserDescriptor", (), ns)()


def _hooked_str_class(dunders, log: list) -> type:
    cell: list = [None]
    ns = {h: _method(cell, h, "UserStr", log) for h in dunders}
    cls = type("UserStr", (str,), ns)
    cell[0] = cls
    return cls


class Operands:
    """The user classes of one variant: `(placement, dunder or None, category)`; `None` with "every hook" defines
    every catalogued hook at once; the descriptor placement puts a user data descriptor under every name of
    `attrs`. Round 10: every hook records into `effects`, the operand's effect log (the sink samples it at each
    handler region's entry and exit, `Sink.effect_logs`)."""

    def __init__(self, variant, attrs):
        self.placement, self.dunder, self.category = variant
        self.attrs = attrs
        self.effects: list = []
        cat = dunder_catalogue()
        self.hooks = list(cat) if self.dunder is None else [self.dunder]
        if self.placement == "str subclass":
            self.hooks = [h for h in self.hooks if hasattr(str, h) or h in ("__bool__", "__getattr__")]
            self.str_cls = _hooked_str_class(self.hooks, self.effects)
        self._classes: dict = {}

    def text(self, s):
        """A string the operand carries (a class name, a message, a reason): a hooked `str` subclass instance in the
        `str`-subclass placement, else an exact `str`."""
        if self.placement == "str subclass" and type(s) is str:
            return self.str_cls(s)
        return s

    def _meta(self, base_meta: type, label: str) -> type:
        cell: list = [None]
        ns: dict = {}
        if self.placement == "metaclass":
            for h in self.hooks:
                if h in ("__new__", "__init__", "__init_subclass__", "__set_name__", "__class_getitem__"):
                    continue  # (run once, at the class statement below: no handler can reach them on the class)
                ns[h] = _method(cell, h, f"{label}Meta", self.effects)
        elif self.placement == "descriptor":
            for n in self.attrs:  # (`__qualname__` cannot be one: `type_new` requires a `str` there, and
                # `type_set_qualname` too)
                if n not in ("__name__", "__module__", "__bases__", "__class__", "__doc__"):
                    continue
                ns[n] = _descriptor(cell, n, f"{label}Meta", self.effects)
        meta = type(base_meta)(f"{label}Meta", (base_meta,), ns)
        cell[0] = meta
        return meta

    def cls(self, base: type, label: str, extra: dict | None = None) -> type:
        """The user class over `base` for this variant, `extra` (e.g. the callable's `__call__`) in its namespace."""
        key = (base, label, tuple(sorted((k, v is None) for k, v in (extra or {}).items())))
        c = self._classes.get(key)
        if c is not None:
            return c
        cell: list = [None]
        ns: dict = dict(extra or {})
        if self.placement == "plain":
            for h in self.hooks:
                if h not in ns:
                    ns[h] = _method(cell, h, label, self.effects)
        elif self.placement == "descriptor":
            for n in self.attrs:
                if n not in ns:  # (`__qualname__` is set below: `type_new` requires a `str` there)
                    ns[n] = _descriptor(cell, n, label, self.effects)
        ns["__qualname__"] = self.text(label)
        ns["__module__"] = self.text("user_module")
        meta = self._meta(type(base) if base is not object else type, label)
        c = meta(self.text(label), (base,) if base is not object else (), ns)
        cell[0] = c
        self._classes[key] = c
        return c


# ------------------------------------------------------------------ hook-free reads (round 9)
_TYPE_DICT = type.__dict__["__dict__"].__get__
_TYPE_MRO = type.__dict__["__mro__"].__get__
_TYPE_FLAGS = type.__dict__["__flags__"].__get__
_TYPE_QUALNAME = type.__dict__["__qualname__"].__get__
_HEAPTYPE = 1 << 9
_FUNC = type(lambda: None)
_METHOD = type((lambda: None).__get__(0))
_SM_FUNC = staticmethod.__dict__["__func__"].__get__
_CM_FUNC = classmethod.__dict__["__func__"].__get__
_MT_FUNC = _METHOD.__dict__["__func__"].__get__
_BUILTIN = type(len)
_BUILTIN_SELF = _BUILTIN.__dict__["__self__"].__get__
_FUNC_CODE = _FUNC.__dict__["__code__"].__get__
_FUNC_GLOBALS = _FUNC.__dict__["__globals__"].__get__
_BUILTIN_NAME = _BUILTIN.__dict__["__name__"].__get__


def _gen_types():
    def g():
        yield

    async def c():
        pass

    async def ag():
        yield
    co = c()
    out = {type(g()): type(g()).__dict__["gi_code"].__get__, type(co): type(co).__dict__["cr_code"].__get__,
           type(ag()): type(ag()).__dict__["ag_code"].__get__}
    co.close()
    return out


_GEN_CODE = _gen_types()
# the C types' own descriptors: a class dict entry of one of these kinds is a built-in implementation (e.g.
# `__hash__ = object.__hash__`), not user code
_C_OWN = frozenset({type(object.__dict__["__hash__"]), type(str.__dict__["join"]), type(dict.__dict__["fromkeys"]),
                    type(type.__dict__["__qualname__"]), type(BaseException.__dict__["__suppress_context__"])})


def _is_heap(t) -> bool:
    return bool(_TYPE_FLAGS(t) & _HEAPTYPE)


def _class_module(c):
    m = _TYPE_DICT(c).get("__module__")
    return str.__str__(m) if isinstance(m, str) else None  # (exact: a `str` subclass never reaches a comparison)


def _python_backed(v, depth=0) -> bool:
    """Is calling `v` (a class-dict value, looked up by a slot) a start of Python code the sink sees at `PY_START`?"""
    t = type(v)
    if t is _FUNC:
        return True
    if depth > 4:
        return False
    if t is staticmethod:
        return _python_backed(_SM_FUNC(v), depth + 1)
    if t is classmethod:
        return _python_backed(_CM_FUNC(v), depth + 1)
    if t is _METHOD:
        return _python_backed(_MT_FUNC(v), depth + 1)
    if t is property:
        return all(f is None or _python_backed(f, depth + 1)
                   for f in (property.__dict__[n].__get__(v) for n in ("fget", "fset", "fdel")))
    if _is_heap(t):  # (an instance of a Python class: calling / binding it runs its `__call__` / `__get__`)
        for c in _TYPE_MRO(t):
            d = _TYPE_DICT(c)
            for n in ("__call__", "__get__"):
                if n in d:
                    return _python_backed(d[n], depth + 1)
    return False


class CBacked:
    """`c_backed(obj)`: the user-provided C-backed callables an operand carries -- a class of its type's MRO (or of
    its own MRO, for a class), outside the module list, holding a catalogued special method (or `__call__`) that is
    neither None, nor a C type's own descriptor, nor Python code (`_python_backed`). Calling a C function on such an
    operand can run the user's callable with no Python frame (`Objects/typeobject.c:slotdefs` dispatch through the
    MRO dict, whatever it holds). Cached per type (by identity: a metaclass `__hash__` never runs)."""

    def __init__(self, allowed_modules):
        self.allowed = set(allowed_modules)
        self.names = set(dunder_catalogue()) | {"__call__"}
        self._cache: dict = {}

    def of_type(self, t) -> tuple:
        hit = self._cache.get(id(t))
        if hit is not None and hit[0] is t:
            return hit[1]
        out = []
        for c in _TYPE_MRO(t):
            if not _is_heap(c):
                continue
            mod = _class_module(c)
            if mod is not None and mod in self.allowed:
                continue
            for k, v in list(_TYPE_DICT(c).items()):
                if type(k) is str and k in self.names and v is not None and type(v) not in _C_OWN \
                        and not _python_backed(v):
                    out.append((f"{str.__str__(_TYPE_QUALNAME(c))}.{k}", mod))
        res = tuple(out)
        self._cache[id(t)] = (t, res)
        return res

    def __call__(self, obj) -> tuple:
        t = type(obj)
        got = self.of_type(t)
        if any(c is type for c in _TYPE_MRO(t)):  # (a class: calling it runs its own `__new__` / `__init__`)
            got += self.of_type(obj)
        return got


# ------------------------------------------------------------------ the audit hook (round 9)
_AUDIT = {"sink": None, "installed": False, "order": None}


def install_audit_hook():
    """Register the sink's audit hook, once per process. Audit hooks run in registration order and a raising hook
    stops the rest (`Python/sysmodule.c:sys_audit_tstate`): the probe calls this before it imports the tree or
    registers any other hook, so every audit event reaches it first. The hook records only while a `Sink` is
    installed."""
    if _AUDIT["installed"]:
        return
    _AUDIT["installed"] = True

    def sink_audit(event, args):
        s = _AUDIT["sink"]
        if s is not None:
            s._audit(event, args)
    sys.addaudithook(sink_audit)


# ------------------------------------------------------------------ the handler clauses (round 10)
def clause_ids(regions: dict) -> dict:
    """{filename: [(first, last, fn_first, kind, clause id)]}: each handler region with its id, `<kind>#<n>`, `n` its
    ordinal among its function's handler regions in `engine_handler_gate.handler_regions` order (a `try`'s `except`
    clauses in order, then its `finally`, then the nested ones). An id names the same clause on head and main wherever
    the function's handler structure is the same (line numbers do not)."""
    out: dict = {}
    for fname, regs in regions.items():
        n: dict = {}
        rows = []
        for a, b, fn_first, kind in regs:
            i = n.get(fn_first, 0)
            n[fn_first] = i + 1
            rows.append((a, b, fn_first, kind, f"{kind}#{i}"))
        out[fname] = rows
    return out


def _entry_text(x) -> str:
    """An effect log entry for a row label, hook-free: an exact `str` / `int` as its repr, else its class's
    qualname."""
    if type(x) is str or type(x) is int:
        return repr(x)
    return str.__str__(_TYPE_QUALNAME(type(x)))


# ------------------------------------------------------------------ the monitor
class Sink:
    """The `sys.monitoring` tool. `regions`: {filename: [(first, last, fn_first, kind)]} (the engine / remote
    handler regions); `allowed`: {module: reason}. `driver` / `variant`: the labels of the rows being recorded."""

    EVENTS = ("PY_START", "PY_RESUME", "PY_THROW", "CALL", "C_RETURN", "C_RAISE", "EXCEPTION_HANDLED", "LINE",
              "PY_RETURN", "PY_YIELD", "PY_UNWIND")

    def __init__(self, regions: dict, allowed: dict):
        self.regions = regions
        self._clauses = clause_ids(regions)  # filename -> [(first, last, fn_first, kind, clause id)]
        self.allowed = dict(allowed)
        self.rows: list = []
        self.fin_counts: dict = {}  # (driver, variant) -> {(code, module, engine, kind): count}
        self.seen: set = set()
        self.driver = ""
        self.variant = ""
        self.paused = threading.local()
        self.local = threading.local()  # `busy` (inside a callback), `pending` (the last CALL's Python callee)
        self._verdict: dict = {}
        self._files: dict = {}
        self._nmods = -1
        self.tool = None
        self.handled: dict = {}  # variant -> {(file, function)} of engine / remote handlers entered
        self.need: set = set()  # allowed modules whose code started inside an active handler
        self.standins: set = set()  # code objects the probe installed in place of an engine callee
        self.allowed_codes: dict = {}  # code object -> allowed module (by identity)
        self._collected: dict = {}  # module name -> (the module object collected, its namespace size then)
        self.c_backed = CBacked(self.allowed)
        self.c_calls = [0, 0]  # anti-vacuity: C calls made from inside a handler region ([CALL, C_RETURN / C_RAISE])
        self.audit_events: dict = {}  # event -> count raised while a handler was active (each one also a RED row)
        # round 10 (Codex r9 B1): the effect logs of the user's operands (each generated operand's `effects`, a
        # control's `hits`), sampled at every line boundary of an engine / remote frame inside its own handler region
        self.effect_logs: list = []
        self._discount: list = []  # per log: growth during the probe's own (paused) work
        self._open: dict = {}  # id(frame) -> (code, region, the logs' lengths at the region's entry, line)
        self._has_regions: dict = {}  # code -> does the code own a handler region
        self.effect_samples = [0, 0]  # anti-vacuity: [region lines sampled, region exits checked]

    @property
    def finalizers(self) -> list:
        """Every finalizer row with its multiplicity in its (driver, variant) run."""
        return [{"driver": d, "variant": v, "code": k[0], "module": k[1], "engine": k[2],
                 "region": [0, 0, k[3].split("#")[0]], "clause": k[3], "count": n}
                for (d, v), c in sorted(self.fin_counts.items()) for k, n in sorted(c.items())]

    # -- the module of a code object, and the allowed code objects (by identity)
    def _module_of(self, filename: str):
        m = self._files.get(filename)
        if m is None and len(sys.modules) != self._nmods:
            self._nmods = len(sys.modules)
            for name, mod in list(sys.modules.items()):
                f = getattr(mod, "__file__", None)
                if isinstance(f, str):
                    self._files.setdefault(os.path.realpath(f), name)
                    self._files.setdefault(f, name)
            m = self._files.get(filename)
        if m is None and filename.startswith("<frozen ") and filename.endswith(">"):
            m = filename[len("<frozen "):-1]
        if m is None:
            m = self._files.get(os.path.realpath(filename)) if os.path.isabs(filename) else None
        return m

    def _collect(self):
        """The code objects of every allowed module imported (again, when `sys.modules` holds another module object
        under its name): each function (a class's methods, properties, static / class methods, `__wrapped__`, and the
        attributes of the module's own instances, e.g. `os.environ`'s key encoders, included) whose `__globals__` IS
        the module's namespace, and every code constant nested in its code."""
        for name in self.allowed:
            mod = sys.modules.get(name)
            if mod is None or not self._stale(name):
                continue
            ns = mod.__dict__
            self._collected[name] = (mod, len(ns))
            todo, seen = list(ns.values()), set()
            while todo:
                v = todo.pop()
                if id(v) in seen:
                    continue
                seen.add(id(v))
                t = type(v)
                if t is _FUNC:
                    if _FUNC_GLOBALS(v) is ns:
                        codes = [_FUNC_CODE(v)]
                        while codes:
                            c = codes.pop()
                            self.allowed_codes.setdefault(c, name)
                            codes += [k for k in c.co_consts if type(k) is type(c)]
                        w = v.__dict__.get("__wrapped__")
                        if w is not None:
                            todo.append(w)
                elif t is staticmethod:
                    todo.append(_SM_FUNC(v))
                elif t is classmethod:
                    todo.append(_CM_FUNC(v))
                elif t is property:
                    todo += [property.__dict__[n].__get__(v) for n in ("fget", "fset", "fdel")]
                elif any(c is type for c in _TYPE_MRO(t)):
                    if _is_heap(v):  # (a class in the namespace; its functions are kept only if defined here)
                        todo += list(_TYPE_DICT(v).values())
                elif _is_heap(t) and _class_module(t) == name:  # (an instance the module made: `os.environ`)
                    try:
                        todo += list(object.__getattribute__(v, "__dict__").values())
                    except (AttributeError, TypeError):
                        pass

    def _stale(self, name) -> bool:
        """Not yet collected, another module object under the name, or its namespace grew since (a module still
        being imported when it was collected)."""
        mod = sys.modules.get(name)
        got = self._collected.get(name)
        return mod is not None and (got is None or got[0] is not mod or got[1] != len(mod.__dict__))

    def _allowed_code(self, code):
        m = self.allowed_codes.get(code)
        if m is None and any(self._stale(n) for n in self.allowed):
            self._collect()
            m = self.allowed_codes.get(code)
        return m

    def _judge(self, code):
        """(module for the report, allowed module or "")."""
        mv = self._verdict.get(code)
        if mv is None:
            a = self._allowed_code(code)
            mod = a if a is not None else self._module_of(code.co_filename)
            mv = (mod, a or "")
            self._verdict[code] = mv
        return mv

    def _in_own_region(self, g):
        return self._region_at(g.f_code, g.f_lineno)

    def _region_at(self, code, ln):
        """The INNERMOST of `code`'s own handler regions holding line `ln`: (first, last, kind, clause id) or None
        (round 10: the exact clause, Codex r9 B3)."""
        regs = self._clauses.get(code.co_filename)
        best = None
        if regs and ln is not None:
            first = code.co_firstlineno
            for a, b, fn_first, kind, cid in regs:
                if a <= ln <= b and (fn_first == first or (fn_first == 0 and code.co_name == "<module>")) \
                        and (best is None or b - a <= best[1] - best[0]):
                    best = (a, b, kind, cid)
        return best

    def _active(self, frame, inclusive=False):
        """The innermost engine / remote frame on the stack from `frame` (inclusive) or above it whose current line
        lies in one of its OWN handler regions: (frame, region) or None."""
        g = frame if inclusive else frame.f_back
        while g is not None:
            r = self._in_own_region(g)
            if r is not None:
                return g, r
            g = g.f_back
        return None

    def _row(self, code_label, mod, ev, g, region):
        row = {"code": code_label, "file": "", "module": mod, "event": ev,
               "engine": g.f_code.co_qualname, "engine file": os.path.basename(g.f_code.co_filename),
               "line": g.f_lineno, "region": list(region), "driver": self.driver, "variant": self.variant}
        return row

    def _record(self, row):
        key = tuple(str(x) for x in row.values())
        if key not in self.seen:
            self.seen.add(key)
            self.rows.append(row)

    def _event(self, code, offset, ev, exc=None):
        loc = self.local
        pending, loc.pending = getattr(loc, "pending", None), None
        if getattr(self.paused, "on", False) or getattr(loc, "busy", False):
            return None
        if code in self.standins:
            return None
        loc.busy = True
        try:
            return self._event_body(code, ev, exc, pending)
        finally:
            loc.busy = False

    def _event_body(self, code, ev, exc, pending):
        mod, v = self._judge(code)
        frame = sys._getframe(3)
        if frame.f_code is not code:  # (the started frame is the caller of this callback's wrapper)
            f = sys._getframe(2)
            while f is not None and f.f_code is not code:
                f = f.f_back
            if f is None:
                return None
            frame = f
        if ev != "PY_START" and self._owns_regions(code):  # (round 10: a resumed frame re-opens its region)
            self._open_at(frame, code, frame.f_lineno)
        hit = self._active(frame)
        if v:
            if hit is not None:
                self.need.add(v)
            return None
        if hit is None:
            return None
        g, region = hit
        # a finalizer: `__del__`, or `GeneratorExit` thrown into a generator as it is closed
        # (`Objects/genobject.c:_PyGen_Finalize` -> `gen_close`), unless a `CALL` of this very code started it (an
        # explicit `x.__del__()` / `g.close()` is an ordinary call: an ordinary row)
        fin = (code.co_name == "__del__" or (ev == "PY_THROW" and type(exc) is GeneratorExit)) and pending is not code
        if fin:
            c = self.fin_counts.setdefault((self.driver, self.variant), {})
            k = (code.co_qualname, mod, g.f_code.co_qualname, region[3])
            c[k] = c.get(k, 0) + 1
            return None
        row = self._row(code.co_qualname, mod, ev, g, region)
        row["file"] = os.path.basename(code.co_filename)
        self._record(row)
        return None

    def _call(self, code, offset, callable_, arg0):
        """`CALL` (round 9): note the Python callee (explicit-call detection), and judge a C callee: RED when a
        handler is active and the callable or its first argument carries a user-provided C-backed callable."""
        loc = self.local
        loc.pending = None
        if getattr(self.paused, "on", False) or getattr(loc, "busy", False):
            return None
        loc.busy = True  # (from here on: this callback's own reads raise audit events, `object.__getattr__`)
        try:
            return self._call_body(loc, code, callable_, arg0)
        finally:
            loc.busy = False

    def _call_body(self, loc, code, callable_, arg0):
        mod, v = self._judge(code)
        if not v and code not in self.standins and code.co_filename not in self.regions:
            return sys.monitoring.DISABLE  # (user / library code: its own start is judged at PY_START)
        t = type(callable_)
        if t is _FUNC:
            loc.pending = _FUNC_CODE(callable_)
            return None
        if t is _METHOD:
            f = _MT_FUNC(callable_)
            if type(f) is _FUNC:
                loc.pending = _FUNC_CODE(f)
                return None
        if t is _BUILTIN and _BUILTIN_NAME(callable_) in ("close", "throw", "send"):
            gen = _BUILTIN_SELF(callable_)
            getter = _GEN_CODE.get(type(gen))
            if getter is not None:  # (an explicit `g.close()` / `g.throw()`: what it runs is no finalizer)
                loc.pending = getter(gen)
        frame = sys._getframe(2)
        if self._in_own_region(frame) is not None:
            self.c_calls[0] += 1
        found = list(self.c_backed(callable_))
        if t is _BUILTIN:
            found += self.c_backed(_BUILTIN_SELF(callable_))
        if arg0 is not sys.monitoring.MISSING:
            found += self.c_backed(arg0)
        if not found:
            return None
        hit = self._active(frame, inclusive=True)
        if hit is None:
            return None
        g, region = hit
        for label, cmod in found:
            row = self._row(label, cmod, "CALL (C-backed)", g, region)
            row["file"] = "<C>"
            self._record(row)
        return None

    def _c_end(self, code, offset, callable_, arg0):
        loc = self.local
        if getattr(self.paused, "on", False) or getattr(loc, "busy", False):
            return None
        loc.busy = True
        try:
            if code.co_filename in self.regions and self._in_own_region(sys._getframe(1)) is not None:  # (no wrapper)
                self.c_calls[1] += 1
        finally:
            loc.busy = False
        return None

    @staticmethod
    def _in_finalizer(frame, g) -> bool:
        """sweep18b A20: the audit event is raised inside a `__del__` frame that runs above the handler frame `g`.
        That finalizer was already judged at its own PY_START (`_start`): a finalizer run where CPython dropped the
        last reference (`Objects/object.c:PyObject_CallFinalizerFromDealloc`, or a `gc` collection the handler's
        allocation triggered: `Python/gc.c:finalize_garbage`) is counted apart in `fin_counts`, and an explicit
        `x.__del__()` is an ordinary RED row there. Its own audit events are part of that one verdict, not a second
        one (a collection freeing an earlier driver's wasmtime objects audits `ctypes.call_function`)."""
        f = frame
        while f is not None and f is not g:
            if f.f_code.co_name == "__del__":
                return True
            f = f.f_back
        return False

    def _audit(self, event, args):
        """Every audit event raised while a handler is active: a user audit hook would run there."""
        loc = self.local
        if getattr(self.paused, "on", False) or getattr(loc, "busy", False):
            return
        loc.busy = True
        try:
            hit = self._active(sys._getframe(2), inclusive=True)
            if hit is None:
                return
            g, region = hit
            if self._in_finalizer(sys._getframe(2), g):
                return
            self.audit_events[event] = self.audit_events.get(event, 0) + 1
            import traceback
            what = event if event != "object.__getattr__" else f"{event} {args[1]!s}"
            row = self._row(f"audit({what})", "<audit hook>", "AUDIT", g, region)
            row["stack"] = traceback.format_stack(sys._getframe(2), limit=4)
            row["file"] = "<audit>"
            self._record(row)
        finally:
            loc.busy = False

    # -- round 10 (Codex r9 B1): the operands' effects, sampled at handler-region boundaries
    def set_effect_logs(self, logs):
        """The effect logs to sample from now on (the probe: the variant's `Operands.effects`; a control: `hits`)."""
        self.effect_logs = list(logs)
        self._discount = [0] * len(self.effect_logs)
        self._open.clear()

    def _raw(self) -> tuple:
        return tuple(len(log) for log in self.effect_logs)

    def _lengths(self) -> tuple:
        return tuple(len(log) - d for log, d in zip(self.effect_logs, self._discount))

    def _owns_regions(self, code) -> bool:
        v = self._has_regions.get(code)
        if v is None:
            first = code.co_firstlineno
            v = any(fn_first == first or (fn_first == 0 and code.co_name == "<module>")
                    for _, _, fn_first, _, _ in self._clauses.get(code.co_filename, ()))
            self._has_regions[code] = v
        return v

    @staticmethod
    def _frame(code, depth):
        f = sys._getframe(depth + 1)
        while f is not None and f.f_code is not code:
            f = f.f_back
        return f

    def _open_at(self, frame, code, line):
        r = self._region_at(code, line)
        if r is None:
            self._open.pop(id(frame), None)
            return
        self.effect_samples[0] += 1
        self._open[id(frame)] = (code, r, self._lengths(), line)

    def _close(self, frame, code):
        """The frame leaves (or moves within) its region: any growth of an effect log since the region's last line
        boundary is a RED row (`EFFECT`), whatever path ran the operand."""
        st = self._open.pop(id(frame), None)
        if st is None or st[0] is not code:
            return
        self.effect_samples[1] += 1
        now = self._lengths()
        if len(now) != len(st[2]):
            return
        new = []
        for log, n0, n1 in zip(self.effect_logs, st[2], now):
            if n1 > n0:
                new += log[len(log) - (n1 - n0):]
        if not new:
            return
        label = ", ".join(_entry_text(x) for x in new[:4]) + (", ..." if len(new) > 4 else "")
        row = {"code": f"effect({label})", "file": "<effect log>", "module": "<effect log>", "event": "EFFECT",
               "engine": code.co_qualname, "engine file": os.path.basename(code.co_filename), "line": st[3],
               "region": list(st[1]), "driver": self.driver, "variant": self.variant}
        self._record(row)

    def _line(self, code, line):
        """`LINE` of an engine / remote code object owning a handler region (any other code: `DISABLE`)."""
        loc = self.local
        if getattr(self.paused, "on", False) or getattr(loc, "busy", False):
            return None
        if not self._owns_regions(code):
            return sys.monitoring.DISABLE
        loc.busy = True
        try:
            frame = self._frame(code, 1)
            if frame is not None:
                self._close(frame, code)
                self._open_at(frame, code, line)
        finally:
            loc.busy = False
        return None

    def _leave(self, code, offset, arg):
        """`PY_RETURN` / `PY_YIELD` / `PY_UNWIND`: a frame leaving (or suspending in) its region closes it."""
        loc = self.local
        if getattr(self.paused, "on", False) or getattr(loc, "busy", False):
            return None
        if not self._owns_regions(code):
            return None
        loc.busy = True
        try:
            frame = self._frame(code, 1)
            if frame is not None:
                self._close(frame, code)
        finally:
            loc.busy = False
        return None

    def _leave_local(self, code, offset, arg):
        if not self._owns_regions(code):
            return sys.monitoring.DISABLE
        return self._leave(code, offset, arg)

    def _handled(self, code, offset, exc):
        """`EXCEPTION_HANDLED`: an engine / remote handler caught an exception (per variant: the anti-vacuity
        record, every variant must reach the handlers)."""
        if code.co_filename in self.regions:
            self.handled.setdefault(self.variant, set()).add((os.path.basename(code.co_filename), code.co_qualname))
        return None

    def install(self):
        mon = sys.monitoring
        for tid in (mon.PROFILER_ID, 3, 4, mon.DEBUGGER_ID, mon.COVERAGE_ID, mon.OPTIMIZER_ID):
            if mon.get_tool(tid) is None:
                mon.use_tool_id(tid, "engine-handler-sink")
                self.tool = tid
                break
        else:
            raise RuntimeError("no free sys.monitoring tool id")
        self._collect()
        E = mon.events
        mon.register_callback(self.tool, E.PY_START, lambda code, off: self._event(code, off, "PY_START"))
        mon.register_callback(self.tool, E.PY_RESUME, lambda code, off: self._event(code, off, "PY_RESUME"))
        mon.register_callback(self.tool, E.PY_THROW, lambda code, off, exc: self._event(code, off, "PY_THROW", exc))
        mon.register_callback(self.tool, E.CALL, self._call)
        mon.register_callback(self.tool, E.C_RETURN, self._c_end)
        mon.register_callback(self.tool, E.C_RAISE, self._c_end)
        mon.register_callback(self.tool, E.EXCEPTION_HANDLED, self._handled)
        mon.register_callback(self.tool, E.LINE, self._line)
        mon.register_callback(self.tool, E.PY_RETURN, self._leave_local)
        mon.register_callback(self.tool, E.PY_YIELD, self._leave_local)
        mon.register_callback(self.tool, E.PY_UNWIND, self._leave)
        mon.set_events(self.tool, E.PY_START | E.PY_RESUME | E.PY_THROW | E.CALL | E.C_RETURN | E.C_RAISE
                       | E.EXCEPTION_HANDLED | E.LINE | E.PY_RETURN | E.PY_YIELD | E.PY_UNWIND)
        install_audit_hook()  # (a no-op when the probe registered it first, as it does)
        _AUDIT["sink"] = self

    def uninstall(self):
        mon = sys.monitoring
        _AUDIT["sink"] = None
        if self.tool is not None:
            mon.set_events(self.tool, 0)
            for name in self.EVENTS:
                mon.register_callback(self.tool, getattr(mon.events, name), None)
            mon.free_tool_id(self.tool)
            self.tool = None

    class _Paused:
        def __init__(self, sink):
            self.sink = sink

        def __enter__(self):
            self.prev = getattr(self.sink.paused, "on", False)
            self.sink.paused.on = True
            self.logs, self.raw = self.sink.effect_logs, self.sink._raw()

        def __exit__(self, *exc):
            s = self.sink
            if not self.prev and s.effect_logs is self.logs:  # (round 10: the probe's own effects are discounted)
                s._discount = [d + n1 - n0 for d, n0, n1 in zip(s._discount, self.raw, s._raw())]
            s.paused.on = self.prev

    def pause(self):
        """The probe's own work (building an operand, patching a callee) is not the engine's: not judged."""
        return Sink._Paused(self)


if __name__ == "__main__" and sys.argv[1:] == ["--catalogue"]:
    import json
    _FRESH = True
    print(json.dumps(dunder_catalogue()))
