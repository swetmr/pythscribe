"""The executed half of the engine's handler gate (the static half is `engine_handler_gate.py`, advisory).

usage: python engine_handler_probe.py --sink <tree> <out.json> [--shard i/n] [--variants k] [driver-prefix]
       python engine_handler_probe.py <tree> <out.json> [driver-prefix]   (a prefix runs only the drivers it names)
       python engine_handler_probe.py --cycles <tree> <out.json> [driver-prefix]

`--sink` (round 8) is THE gate: `engine_handler_sink.Sink` watches every start of Python code while every driver
runs under every generated operand variant (`engine_handler_sink.operand_variants`: each catalogued special method in
the plain / metaclass / `str`-subclass placements, the descriptor placement, and each placement with every hook); a
start of code outside `engine_handler_sink.ALLOWED` while an engine / remote handler is active is a RED row. The
probe's own patches (engine callees replaced by a stand-in) are registered as engine code: what a stand-in calls is
still judged. `--shard i/n` runs every n-th variant from the i-th (`--merge` joins shard outputs); `--variants k`
only the first k. Output: {"red", "finalizers", "need", "regions", "entered", "drivers", "variants"}.
The default mode below (hand-written hooks that record themselves) is kept for `--lifetime` / `--cycles` and the
earlier rounds' records.

`--cycles` runs the same drivers with no hooks and no tracing, the cyclic collector disabled during each driver: after
it, `gc.collect()` with `DEBUG_SAVEALL` lists every engine / remote frame left unreachable whose OWN local holds an
exception whose traceback runs through that frame (the frame-local exception -> traceback -> frame cycle:
`Python/frame.c:take_ownership` keeps the locals alive with the frame, an exported buffer included). The output:
{"cycles": {driver: ["function:local", ...]}, "drivers": {...}}.

Imports `pythscribe` from <tree> and drives the data engine's entry points and handler sites with USER objects whose
class and metaclass define every dunder and descriptor the engine can reach (each hook records itself, then does what
the default would), and with the process-wide hooks a user can install (`warnings.showwarning`,
`builtins.__import__`, an audit hook). Whenever a hook runs, the stack is walked: a frame of `pythscribe/data/engine.py`
or `remote.py` whose current line lies inside an `except` clause / body or a `finally` body OF ITS OWN FUNCTION
(the regions come from the files' AST, `engine_handler_gate.handler_regions`) makes that hook a RED row. A finalizer
(`__del__`) is recorded apart: it runs where the last reference is dropped, as CPython decides (`Objects/object.c`
`_Py_Dealloc`; `except ... as e` itself drops `e` at the handler's end, `Python/codegen.c:codegen_try_except`).

The output: {"red": [...], "finalizers": [...], "regions": N, "entered": [...], "drivers": {name: outcome}}. Each
driver patches at most one engine callee (the same patch on every tree), so what differs between trees is only the
handlers. `entered` lists the regions that ran (line events of the two files, `sys.settrace`), so a probe that
reaches nothing is not GREEN by vacuity.
"""
from __future__ import annotations

import ast
import builtins
import json
import os
import subprocess
import sys
import tempfile
import threading
import types
import warnings

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import engine_handler_gate as G  # noqa: E402

RED: list = []
FINALIZERS: list = []
ENTERED: set = set()
REGIONS: dict = {}  # filename -> [(first, last, fn_first, kind)]
_BUSY = threading.local()
DRIVER = [""]
_GETFRAME = sys._getframe
LIFETIME = [False]  # `--lifetime`: record the call / finalizer sequence instead of hooks
SEQ: list = []
HELD: list = [None]  # the buffer every injected exception holds a memoryview of (`--lifetime`, the `held` axis)
SINK: list = [None]  # `--sink`: the `engine_handler_sink.Sink` monitor
OPS: list = [None]  # `--sink`: the `engine_handler_sink.Operands` of the variant being run


def _hit(hook: str) -> None:
    """A hook ran: RED for every engine / remote frame on the stack that is inside one of its own handler regions.
    In `--lifetime` mode only a finalizer is recorded, as one event of the call sequence (`_profile`); in `--sink`
    mode nothing (the sink records every start of user code itself)."""
    if SINK[0] is not None:
        return
    if LIFETIME[0]:
        if hook.endswith("__del__"):
            SEQ.append(["del", hook])
        return
    if getattr(_BUSY, "on", False) or not REGIONS:
        return
    _BUSY.on = True
    try:
        f = _GETFRAME(1)
        while f is not None:
            regs = REGIONS.get(f.f_code.co_filename)
            if regs:
                ln, first = f.f_lineno, f.f_code.co_firstlineno
                for a, b, fn_first, kind in regs:
                    if a <= ln <= b and (fn_first == first or (fn_first == 0 and f.f_code.co_name == "<module>")):
                        row = {"hook": hook, "file": os.path.basename(f.f_code.co_filename),
                               "function": f.f_code.co_qualname if hasattr(f.f_code, "co_qualname") else
                               f.f_code.co_name, "line": ln, "region": [a, b, kind], "driver": DRIVER[0]}
                        if hook.endswith("__del__"):
                            FINALIZERS.append(row)
                        else:
                            RED.append(row)
            f = f.f_back
    finally:
        _BUSY.on = False


# ------------------------------------------------------------------ user objects carrying every hook
INSTANCE_HOOKS = ("__getattr__", "__setattr__", "__delattr__", "__repr__", "__str__", "__format__", "__hash__",
                  "__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__", "__bool__", "__len__", "__iter__",
                  "__index__", "__int__", "__float__", "__complex__", "__contains__", "__getitem__", "__dir__",
                  "__reduce__", "__reduce_ex__", "__sizeof__", "__fspath__", "__del__")


def _instance_ns(name: str, extra: dict | None = None) -> dict:
    ns: dict = {}

    def getattribute(self, n):
        _hit(f"{name}.__getattribute__({n})")
        return object.__getattribute__(self, n)
    ns["__getattribute__"] = getattribute

    def getattr_(self, n):
        _hit(f"{name}.__getattr__({n})")
        raise AttributeError(n)
    ns["__getattr__"] = getattr_

    def make(h):
        def hook(self, *a):
            _hit(f"{name}.{h}")
            if h == "__setattr__":
                return object.__setattr__(self, *a)
            if h == "__delattr__":
                return object.__delattr__(self, *a)
            if h in ("__repr__", "__str__"):
                return BaseException.__str__(self) if isinstance(self, BaseException) else object.__repr__(self)
            if h == "__format__":
                return format(BaseException.__str__(self) if isinstance(self, BaseException) else
                              object.__repr__(self), *a)
            if h == "__hash__":
                return object.__hash__(self)
            if h == "__eq__":
                return self is a[0]
            if h == "__ne__":
                return self is not a[0]
            if h in ("__lt__", "__le__", "__gt__", "__ge__"):
                return NotImplemented
            if h == "__bool__":
                return True
            if h == "__len__":
                return 0
            if h == "__iter__":
                return iter(())
            if h in ("__index__", "__int__"):
                return 0
            if h == "__float__":
                return 0.0
            if h == "__complex__":
                return 0j
            if h == "__contains__":
                return False
            if h == "__getitem__":
                raise KeyError(a[0])
            if h == "__dir__":
                return object.__dir__(self)
            if h in ("__reduce__", "__reduce_ex__"):
                return object.__reduce_ex__(self, 2)
            if h == "__sizeof__":
                return object.__sizeof__(self)
            if h == "__fspath__":
                return "/nonexistent"
            return None
        hook.__name__ = h
        return hook
    for h in INSTANCE_HOOKS:
        if h != "__getattr__":
            ns[h] = make(h)

    def class_(self):
        _hit(f"{name}.__class__")
        return type(self)
    ns["__class__"] = property(class_)
    ns.update(extra or {})
    return ns


def hook_meta(base_meta: type, name: str) -> type:
    """A metaclass over `base_meta` whose class-level hooks record: attribute reads (`__name__` too), writes,
    `__instancecheck__` / `__subclasscheck__`, hash, ==, repr."""
    def getattribute(cls, n):
        _hit(f"{name}.metaclass.__getattribute__({n})")
        return base_meta.__getattribute__(cls, n)

    def getattr_(cls, n):
        _hit(f"{name}.metaclass.__getattr__({n})")
        raise AttributeError(n)

    def setattr_(cls, n, v):
        _hit(f"{name}.metaclass.__setattr__({n})")
        base_meta.__setattr__(cls, n, v)

    def instancecheck(cls, x):
        _hit(f"{name}.metaclass.__instancecheck__")
        return base_meta.__instancecheck__(cls, x)

    def subclasscheck(cls, x):
        _hit(f"{name}.metaclass.__subclasscheck__")
        return base_meta.__subclasscheck__(cls, x)

    def hash_(cls):
        _hit(f"{name}.metaclass.__hash__")
        return base_meta.__hash__(cls)

    def eq(cls, o):
        _hit(f"{name}.metaclass.__eq__")
        return cls is o

    def repr_(cls):
        _hit(f"{name}.metaclass.__repr__")
        return base_meta.__repr__(cls)

    def name_(cls):
        _hit(f"{name}.metaclass.__name__")
        return type.__dict__["__name__"].__get__(cls)
    return type(base_meta)(HookedName(f"{name}Meta"), (base_meta,), {
        "__getattribute__": getattribute, "__getattr__": getattr_, "__setattr__": setattr_,
        "__instancecheck__": instancecheck, "__subclasscheck__": subclasscheck, "__hash__": hash_, "__eq__": eq,
        "__repr__": repr_, "__name__": property(name_)})  # (`__qualname__` reads reach `__getattribute__`)


_CLASSES: dict = {}


NAME_HOOKS = ("__format__", "__str__", "__repr__", "__hash__", "__eq__", "__ne__", "__lt__", "__le__", "__gt__",
              "__ge__", "__len__", "__iter__", "__add__", "__radd__", "__mod__", "__rmod__", "__mul__", "__contains__",
              "__getitem__", "__bytes__", "__index__", "__float__", "__int__", "__bool__", "__fspath__")


def _name_ns() -> dict:
    """A `str` subclass's namespace whose every hook records itself, then answers as `str` would (round 7, Codex r6
    B3: a heap type stores its `__name__` as given, `type_set_name` / `type_new` accept a `str` subclass)."""
    ns: dict = {}

    def getattribute(self, n):
        _hit(f"TypeName.__getattribute__({n})")
        return str.__getattribute__(self, n)
    ns["__getattribute__"] = getattribute

    def make(h):
        real = getattr(str, h, None)

        def hook(self, *a):
            _hit(f"TypeName.{h}")
            if real is None:  # (`str` has no such slot: the operation falls back as it would for `str`)
                return NotImplemented
            return real(self, *a)
        hook.__name__ = h
        return hook
    for h in NAME_HOOKS:
        ns[h] = make(h)
    return ns


HookedName = type("HookedName", (str,), _name_ns())
_exact = str.__dict__["__str__"]  # (the probe's own reading of a name: an exact `str`, no hook)
_RECIPES: dict = {}  # id(exception) -> how to build another like it (`_raiser` in `--lifetime` mode)


def hooked_exception(base: type, *args, **attrs) -> BaseException:
    """An instance of a user subclass of `base` carrying every hook (and its metaclass's); its class's `__name__` is
    a `HookedName` (every `str` hook records). In `--lifetime` mode with the `held` axis it also holds a memoryview of
    the run's buffer (`HELD`). In `--sink` mode: the variant's generated class (`engine_handler_sink.Operands`)."""
    if SINK[0] is not None:
        with SINK[0].pause():
            ops = OPS[0]
            cls = ops.cls(base, "UserError")
            x = cls(*[ops.text(a) for a in args])
            for k, v in attrs.items():
                object.__setattr__(x, k, ops.text(v))
            return x
    cls = _CLASSES.get(base)
    if cls is None:
        cls = hook_meta(type(base), "UserError")(HookedName(f"UserError_{base.__name__}"), (base,),
                                                 _instance_ns("UserError"))
        _CLASSES[base] = cls
    x = cls(*args)
    for k, v in attrs.items():
        object.__setattr__(x, k, v)
    if HELD[0] is not None:
        object.__setattr__(x, "held", memoryview(HELD[0]))
    _RECIPES[id(x)] = lambda: hooked_exception(base, *args, **attrs)
    return x


def hooked_callable(body=None, unhashable=False):
    """A user callable (the UDF) carrying every hook; its `__name__` / `__qualname__` / `__module__` / `__wrapped__` /
    `__signature__` / `__code__` reads are hooks too. In `--sink` mode: the variant's generated class, `__call__` and
    (for `unhashable`) `__hash__` user code; `unhashable == "none"` is `__hash__ = None` (Codex r7's input)."""
    if SINK[0] is not None:
        with SINK[0].pause():
            ops = OPS[0]
            log = ops.effects  # (round 10: the callable's own hooks record into the variant's effect log too)

            def __call__(self, x=None, *a, **k):
                log.append("UserCallable.__call__")
                if body is not None:
                    return body(x)
                return x
            import engine_handler_sink as S
            extra = {"__call__": S._renamed(__call__, "UserCallable.__call__", "__call__")}
            if unhashable == "none":
                extra["__hash__"] = None
            elif unhashable:
                def __hash__(self):
                    log.append("UserCallable.__hash__")
                    raise hooked_exception(TypeError, "unhashable type: 'UserCallable'")
                extra["__hash__"] = S._renamed(__hash__, "UserCallable.__hash__", "__hash__")
            inst = ops.cls(object, "UserCallable", extra)()
            object.__setattr__(inst, "__name__", ops.text("user_callable"))
            return inst

    def call(self, x=None, *a, **k):
        _hit("UserCallable.__call__")
        if body is not None:
            return body(x)
        return x
    extra = {"__call__": call}
    for attr in ("__name__", "__wrapped__", "__signature__", "__code__",
                 "__defaults__", "__kwdefaults__", "__annotations__", "__globals__", "__self__", "__func__"):
        def prop(self, attr=attr):
            _hit(f"UserCallable.{attr}")
            if attr == "__name__":
                return "user_callable"
            raise AttributeError(attr)
        extra[attr] = property(prop)
    ns = _instance_ns("UserCallable", extra)
    if unhashable == "none":
        ns_none = True
    else:
        ns_none = False
    if unhashable and not ns_none:
        def unhash(self):  # (Codex r6 B3: a TypeError SUBCLASS whose class name is a hooked `str` subclass)
            _hit("UserCallable.__hash__")
            raise hooked_exception(TypeError, "unhashable type: 'UserCallable'")
        ns["__hash__"] = unhash
    if ns_none:
        ns["__hash__"] = None
    cls = hook_meta(type, "UserCallable")(HookedName("UserCallable"), (), ns)
    return cls()


# ------------------------------------------------------------------ process-wide hooks
def _install_process_hooks():
    real_import = builtins.__import__

    def imp(name, *a, **k):
        _hit(f"builtins.__import__({name})")
        return real_import(name, *a, **k)
    builtins.__import__ = imp

    def show(message, category, filename, lineno, file=None, line=None):
        _hit(f"warnings.showwarning({category.__name__})")
    warnings.showwarning = show
    warnings.simplefilter("always")

    def audit(event, args):
        if event not in ("sys._getframe", "object.__getattr__"):  # (the recorder's own walk)
            _hit(f"audit({event})")
    sys.addaudithook(audit)


# ------------------------------------------------------------------ drivers
class _Patch:
    def __init__(self):
        self.undo = []

    def set(self, obj, name, value):
        old = obj.__dict__.get(name, _MISSING) if isinstance(obj, (type, types.ModuleType)) else getattr(obj, name)
        self.undo.append((obj, name, old))
        if SINK[0] is not None:
            _standin(value)
        setattr(obj, name, value)

    def env(self, name, value):
        self.undo.append((os.environ, name, os.environ.get(name)))
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value

    def restore(self):
        for obj, name, old in reversed(self.undo):
            if obj is os.environ:
                if old is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = old
            elif old is _MISSING:
                delattr(obj, name)
            else:
                setattr(obj, name, old)
        self.undo.clear()


def _standin(value, depth=0):
    """`--sink`: a value the probe installs in place of an engine callee stands for engine code: its code objects
    (nested ones included) are judged as the engine's own, so a handler calling the patched callee is not RED by the
    patch itself. What the stand-in calls is still judged (a user hook it reaches is RED)."""
    if depth > 3:
        return
    if isinstance(value, staticmethod | classmethod):
        value = value.__func__
    if isinstance(value, types.MethodType):
        value = value.__func__
    if isinstance(value, types.FunctionType):
        todo = [value.__code__]
        while todo:
            c = todo.pop()
            if c.co_filename == PROBE_FILE:
                SINK[0].standins.add(c)
            todo += [k for k in c.co_consts if isinstance(k, types.CodeType)]
    elif isinstance(value, type) and value.__module__ == __name__:
        for v in vars(value).values():
            _standin(v, depth + 1)


_MISSING = object()
E = D = R = None
ROW_SOURCE = "def f(x: int):\n    return x\n"
ROW_FN = "def f(r):\n    return r['a']\n"
_SRC = tempfile.mkdtemp()
_N = [0]


def _raiser(x):
    """A callee that raises `x`. In `--lifetime` mode the callee gives up its own reference as it raises (the next
    call raises a fresh copy), so the engine frames are what keep the exception alive and its finalizer runs where
    they release it."""
    if not LIFETIME[0]:
        def boom(*a, **k):
            raise x
        return boom
    recipe = _RECIPES.pop(id(x), None)
    if recipe is None:  # (not built by `hooked_exception`: kept, as outside `--lifetime`)
        def boom(*a, **k):
            raise x
        return boom
    cell = [x]
    del x

    def boom(*a, **k):
        if cell:
            raise cell.pop()
        raise recipe()
    return boom


def udf(src=ROW_SOURCE, fallback=None, name="f"):
    _N[0] += 1
    path = os.path.join(_SRC, f"udf_{_N[0]}.py")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src)
    ns: dict = {"__name__": f"udf_{_N[0]}"}
    exec(compile(src, path, "exec"), ns)
    return E.WasmUdf(ns[name], fallback=fallback) if fallback else E.WasmUdf(ns[name])


def in_call(u=None):
    """A call of `u` is open (the engine runs the Python body only inside one; an older tree has no such record)."""
    import contextlib

    return E._Run(u or udf(), "udf.series") if hasattr(E, "_Run") else contextlib.nullcontext()


def fn(src=ROW_SOURCE, name="f"):
    return udf(src).python_fn


def refusal(reason, **attrs):
    return lambda: hooked_refusal(reason, **attrs)


def hooked_refusal(reason, code=None, **attrs):
    """`code`: the WASM error code, recorded the way the host records it (`status.host_annotate`: the engine reads the
    host registry, never an attribute of a user-class exception)."""
    if SINK[0] is not None:
        with SINK[0].pause():
            x = hooked_exception(D.WasmEngineRefusal, f"engine=wasm: injected [{reason}]")
            object.__setattr__(x, "reason", OPS[0].text(reason))
            for k, v in attrs.items():
                object.__setattr__(x, k, OPS[0].text(v))
            if code is not None:
                E._st().host_annotate(x, code, "injected")
            return x
    x = hooked_exception(D.WasmEngineRefusal, f"engine=wasm: injected [{reason}]")
    object.__setattr__(x, "reason", reason)
    for k, v in attrs.items():
        object.__setattr__(x, k, v)
    if code is not None:
        E._st().host_annotate(x, code, "injected")
    _RECIPES[id(x)] = lambda: hooked_refusal(reason, code=code, **attrs)
    return x


class _Proc:
    def __init__(self, stdout="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, "", returncode


def _fake_identity(P):
    from pathlib import Path
    P.set(E, "_compiler_identity_full", lambda: (Path("/nonexistent/pyths"), "ident", "digest"))


def _series():
    import pandas as pd
    return pd.Series([1, 2, 3], name="x")


def _pseries():
    import polars as pl
    return pl.Series("x", [1, 2, 3])


def _frame():
    import pandas as pd
    return pd.DataFrame({"a": [1, 2]})


DRIVERS: list = []


def driver(name, variants=(None,)):
    def deco(f):
        for v in variants:
            DRIVERS.append((name + (f" [{v}]" if v is not None else ""), f, v))
        return f
    return deco


# --- engine.py handler sites, an engine callee raising the USER's exception
@driver("_compiler_identity_full")
def _d1(P, v):
    P.set(E, "_find_compiler", _raiser(hooked_exception(OSError, "missing")))
    return E._compiler_identity_full()


@driver("_usable_compiler_identity", variants=("replaced", "plain"))
def _d2(P, v):
    P.env(D.NO_JIT_ENV, None)
    P.set(E, "_compiler_identity", _raiser(hooked_refusal("compiler-unavailable", **(
        {"compiler_replaced": True} if v == "replaced" else {}))))
    return E._usable_compiler_identity()


@driver("compile_engine (cleanup)")
def _d3(P, v):
    from pathlib import Path
    P.env(D.NO_JIT_ENV, None)
    _fake_identity(P)
    root = tempfile.mkdtemp()
    P.set(E, "_cache_root", lambda: Path(root))
    P.set(E, "_spawn_compiler", _raiser(hooked_exception(OSError, "spawn")))
    return E.compile_engine("f", ROW_SOURCE + "# d3\n", ["int"])


@driver("compiler_bindings_answer (identity)", variants=("Exception", "KeyboardInterrupt"))
def _d4(P, v):
    P.set(E, "_compiler_identity_full", _raiser(hooked_exception(RuntimeError if v == "Exception" else
                                                                 KeyboardInterrupt, "x")))
    return E.compiler_bindings_answer(ROW_SOURCE + "# d4\n")


@driver("compiler_bindings_answer (spawn)", variants=("refusal", "timeout", "oserror", "other"))
def _d5(P, v):
    _fake_identity(P)
    x = {"refusal": lambda: hooked_refusal("compiler-unavailable"),
         "timeout": lambda: hooked_exception(subprocess.TimeoutExpired, ["pyths"], 5),
         "oserror": lambda: hooked_exception(OSError, "spawn"),
         "other": lambda: hooked_exception(RuntimeError, "other")}[v]()
    P.set(E, "_spawn_compiler", _raiser(x))
    _N[0] += 1
    return E.compiler_bindings_answer(ROW_SOURCE + f"# d5 {_N[0]}\n")


@driver("authenticated_module_inventory")
def _d6(P, v):
    P.set(E._bproof, "module_inventory", lambda data, source: (("ok",),))
    P.set(E._bproof, "known_payload", lambda source: None)
    P.set(E, "_status_fault", lambda: None)
    P.set(E, "compiler_bindings_answer", _raiser(hooked_exception(RuntimeError, "asked")))
    return E.authenticated_module_inventory(b"", ROW_SOURCE)


@driver("project_kernel_access", variants=("spawn", "malformed"))
def _d7(P, v):
    P.env(D.NO_JIT_ENV, None)
    _fake_identity(P)
    P.set(E, "_raise_cached_refusal", lambda key: None)
    if v == "spawn":
        P.set(E, "_spawn_compiler", _raiser(hooked_exception(OSError, "spawn")))
    else:
        P.set(E, "_spawn_compiler", lambda *a, **k: _Proc('{"fields": [], "consts": 0, "attrs": []}'))
        P.set(E, "_last_line", _raiser(hooked_exception(ValueError, "bad")))
    _N[0] += 1
    return E.project_kernel_access("f", ROW_SOURCE + f"# d7 {_N[0]}\n")


@driver("_constants", variants=("bind", "surrogate"))
def _d8(P, v):
    if v == "bind":
        P.set(E, "_observed_signature", _raiser(hooked_exception(TypeError, "bind")))
        return E._constants(udf(), (), {}, None)
    return E._constants(udf("def f(x, c):\n    return x\n"), ("\ud800",), {}, None)


@driver("check_pickled_source")
def _d9(P, v):
    import ast
    P.set(E, "ast", types.SimpleNamespace(**{**{k: getattr(ast, k) for k in dir(ast) if not k.startswith("__")},
                                           "parse": _raiser(hooked_exception(SyntaxError, "bad"))}))
    return E.check_pickled_source("f", ROW_SOURCE)


@driver("_shadow_gate", variants=("pickling", "call"))
def _d10(P, v):
    P.set(E.WasmUdf, "_shadow_inputs", _raiser(hooked_refusal("kernel-not-compilable")))
    return udf()._shadow_gate(pickling=v == "pickling", rec=object())


@driver("kernel", variants=("lane reason", "user exception"))
def _d11(P, v):
    x = hooked_refusal("kernel-not-compilable") if v == "lane reason" else hooked_exception(ValueError, "user")
    P.set(E.WasmUdf, "_shadow_gate", lambda self, pickling=False, rec=None: None)
    P.set(E.WasmUdf, "_kernel", _raiser(x))
    u = udf()
    return u.kernel(["int"], observed="here", rec=u._current())


@driver("kernel_kind", variants=("row-attribute-collision", "compiler-unavailable", "kernel-not-compilable"))
def _d12(P, v):
    P.set(E, "_usable_compiler_identity", lambda: "ident")
    P.set(E, "project_kernel", _raiser(hooked_refusal(v)))
    return udf("def f(x):\n    return x\n").kernel_kind()


@driver("_scalar (verdict)", variants=("python", "raise"))
def _d13(P, v):
    P.set(E.WasmUdf, "_scalar_verdict", _raiser(hooked_refusal("kernel-not-compilable")))
    return udf(fallback=v)._scalar(1, (), {})


def _batch_only(P):
    P.set(E.WasmUdf, "_scalar_verdict", lambda self, key, rec: False)
    P.set(E, "_usable_compiler_identity", lambda: "ident")
    k = types.SimpleNamespace(scalar_export=None, scalar_required=False, lanes=["int"], returns="int",
                              server=types.SimpleNamespace(call=None))
    P.set(E.WasmUdf, "kernel", lambda self, lanes, observed=None, rec=None: k)


@driver("_scalar (batch bind)", variants=("python", "raise"))
def _d14(P, v):
    _batch_only(P)
    P.set(E, "_scalar_batch_bind", _raiser(hooked_refusal("binding-not-modelled")))
    return udf(fallback=v)._scalar(1, (), {})


@driver("_scalar (batch result)", variants=("python", "raise", "user exception"))
def _d15(P, v):
    _batch_only(P)
    P.set(E, "_scalar_batch_bind", lambda *a: (None, []))
    x = hooked_exception(ZeroDivisionError, "user") if v == "user exception" else hooked_refusal(
        "binding-not-modelled", route="scalar-batch-abi")
    P.set(E, "_scalar_as_batch", _raiser(x))
    return udf(fallback=None if v == "user exception" else v)._scalar(1, (), {})


@driver("_scalar (the call)", variants=("wasm_err_code", "python", "raise", "user exception"))
def _d16(P, v):
    P.set(E.WasmUdf, "_scalar_verdict", lambda self, key, rec: False)
    P.set(E, "_usable_compiler_identity", lambda: "ident")
    x = hooked_exception(ZeroDivisionError, "user") if v == "user exception" else hooked_refusal(
        "output-int64-overflow", code=1 if v == "wasm_err_code" else None)
    k = types.SimpleNamespace(scalar_export="f", scalar_required=False, lanes=["int"], returns="int",
                              server=types.SimpleNamespace(call=_raiser(x)))
    P.set(E.WasmUdf, "kernel", lambda self, lanes, observed=None, rec=None: k)
    if v == "wasm_err_code":
        P.set(E, "_replay_scalar", lambda u, raised, data, args: hooked_exception(ZeroDivisionError, "replayed"))
    return udf(fallback=None if v in ("wasm_err_code", "user exception") else v)._scalar(1, (), {})


@driver("_data_step", variants=("python", "raise", "user exception"))
def _d17(P, v):
    x = hooked_exception(ValueError, "user") if v == "user exception" else hooked_refusal("kernel-not-compilable")
    return E._data_step(udf(fallback=None if v == "user exception" else v), "udf.series", _raiser(x))


@driver("_compile_step / _offer_compile", variants=("python", "raise"))
def _d18(P, v):
    try:
        E._compile_step(udf(fallback=v), "udf.polars", _raiser(hooked_refusal("kernel-not-compilable")))
    except BaseException:  # noqa: BLE001
        pass
    return E._offer_compile(udf(fallback=v), "udf.polars", hooked_refusal("binding-not-modelled"))


@driver("map_series (kernel / data / k2)", variants=("kernel python", "kernel raise", "data", "role-undetermined"))
def _d19(P, v):
    if v == "data":
        P.set(E, "lane_of", _raiser(hooked_refusal("argument-not-exact")))
    else:
        P.set(E.WasmUdf, "kernel", _raiser(hooked_refusal("kernel-not-compilable")))
    if v == "role-undetermined":
        P.set(E, "derive_entry", _raiser(hooked_refusal("role-undetermined")))
    return E.map_series(udf(fallback="raise" if v == "kernel raise" else None), _series(), (), {}, skip=False)


@driver("map_polars (kernel / export / struct)", variants=("kernel", "export", "struct", "k2"))
def _d20(P, v):
    from pythscribe.data import _cdata, _pandas_reader as PR
    s = _pseries()
    if v == "kernel":
        P.set(E.WasmUdf, "kernel", _raiser(hooked_refusal("kernel-not-compilable")))
    elif v == "export":
        P.set(PR, "read_polars", _raiser(hooked_exception(_cdata.ArrowImportError, "export")))
    elif v == "k2":
        P.set(E.WasmUdf, "kernel", _raiser(hooked_refusal("kernel-not-compilable")))
        P.set(E, "derive_entry", _raiser(hooked_refusal("entry-unregistered")))
    else:
        import polars as pl
        s = pl.Series("x", [{"a": 1}, {"a": 2}])
    return E._map_polars(udf(), s, (), {})


@driver("_read_polars_rows", variants=("export", "data", "user exception"))
def _d21(P, v):
    import polars as pl
    from pythscribe.data import _cdata, _pandas_reader as PR
    x = {"export": lambda: hooked_exception(_cdata.ArrowImportError, "export"),
         "data": lambda: hooked_refusal("argument-not-exact"),
         "user exception": lambda: hooked_exception(ValueError, "user")}[v]()
    P.set(PR, "read_polars_struct", _raiser(x))
    s = pl.Series("r", [{"a": 1}, {"a": 2}])
    return E._read_polars_rows(udf(ROW_FN), s, "r", ["a"], None)


@driver("_k2_handed_a_series", variants=("entry-unregistered", "role-undetermined", "binding-not-modelled"))
def _d22(P, v):
    P.set(E, "derive_entry", _raiser(hooked_refusal(v)))
    u = udf()
    u.kind_why = ""
    return E._k2_handed_a_series(u, "pandas.Series", hooked_refusal("kernel-not-compilable"))


@driver("_scalar_batch_bind", variants=("with parameter", "user exception"))
def _d23(P, v):
    x = hooked_refusal("argument-not-exact", parameter="c") if v == "with parameter" else hooked_exception(
        ValueError, "user")
    P.set(E, "_constants", _raiser(x))
    return E._scalar_batch_bind(udf("def f(x, c=7):\n    return x\n"), 1, (), {})


@driver("_scalar_as_batch", variants=("domain", "user exception"))
def _d24(P, v):
    x = hooked_refusal("output-int64-overflow") if v == "domain" else hooked_exception(ZeroDivisionError, "user")
    P.set(E, "run_batch", _raiser(x))
    return E._scalar_as_batch(udf(), types.SimpleNamespace(server=None, batch=None), None, [], (), {})


@driver("_apply_rows", variants=("projection", "error state", "kernel"))
def _d25(P, v):
    x = hooked_refusal("kernel-not-compilable")
    if v == "projection":
        P.set(E.WasmUdf, "_unit", _raiser(x))
    else:
        P.set(E.WasmUdf, "_unit", lambda self, rec=None: ("f", ROW_FN))
        P.set(E, "project_kernel", lambda name, src: (["a"], 0))
        if v == "error state":
            P.set(E, "_numpy_error_state_check", _raiser(x))
        else:
            P.set(E.WasmUdf, "kernel_k2", _raiser(x))
    return E._apply_rows(udf(ROW_FN), _frame(), (), {})


@driver("replays (rerun / polars rerun)", variants=("same class", "other class"))
def _d26(P, v):
    x = hooked_exception(ValueError, "user")
    P.set(E, "row_value", lambda col, row: row)
    with in_call():
        a = E._rerun(_raiser(x), None)(0, ValueError if v == "same class" else KeyError)
    P.set(E, "_polars_one_row", _raiser(x))
    b = E._rerun_polars_row(None, None, (), {})(0, ValueError if v == "same class" else KeyError)
    return a is x, b is x


@driver("_first_that_compiles", variants=("for compiling", "for the data"))
def _d26b(P, v):
    refused = hooked_refusal("kernel-not-compilable" if v == "for compiling" else "output-int64-overflow")
    return E._first_that_compiles([_raiser(refused), lambda: "the next type"])


# --- the entry points, with the user's callable / function carrying the hooks
@driver("udf_for", variants=("hashable", "unhashable", "hash None"))
def _d27(P, v):
    return type(E.udf_for(hooked_callable(unhashable="none" if v == "hash None" else v == "unhashable"))).__name__


@driver("WasmUdf entry points (user callable)", variants=("scalar", "series", "polars", "frame", "kind"))
def _d28(P, v):
    u = E.WasmUdf(hooked_callable())
    if v == "scalar":
        return u(1)
    if v == "series":
        return E.map_series(u, _series(), (), {}, skip=False)
    if v == "polars":
        return E.map_polars(u, _pseries(), (), {})
    if v == "frame":
        return E.apply_rows(u, _frame(), (), {})
    return u.kernel_kind()


@driver("WasmUdf entry points (user function raising the user's exception)",
        variants=("scalar", "series", "polars", "polars rows", "frame"))
def _d29(P, v):
    src = "def f(x: int):\n    return 1 // x\n" if v != "frame" and v != "polars rows" else \
        "def f(r):\n    return 1 // r['a']\n"
    u = udf(src)
    err = hooked_exception(ZeroDivisionError, "integer division or modulo by zero")
    real = u.python_fn

    def user(*a, **k):
        try:
            return real(*a, **k)
        except ZeroDivisionError:
            pass
        raise err
    user.__wrapped__ = real
    P.set(E, "_oracle_fn", lambda udf_: user)
    if v == "scalar":
        return u(0)
    if v == "series":
        import pandas as pd
        return E.map_series(u, pd.Series([1, 0]), (), {}, skip=False)
    if v == "polars":
        import polars as pl
        return E.map_polars(u, pl.Series("x", [1, 0]), (), {})
    if v == "polars rows":
        import polars as pl
        return E.map_polars_rows(u, pl.Series("r", [{"a": 1}, {"a": 0}]), (), {})
    import pandas as pd
    return E.apply_rows(u, pd.DataFrame({"a": [1, 0]}), (), {})


# --- remote.py
@driver("remote.bind_here", variants=("refusal", "user exception"))
def _r1(P, v):
    x = hooked_refusal("source-stale") if v == "refusal" else hooked_exception(ValueError, "user")
    P.set(E, "bound_unit", _raiser(x))
    return R.bind_here(fn(), None, None)


@driver("remote.compiled", variants=("refusal", "user exception"))
def _r2(P, v):
    x = hooked_refusal("kernel-not-compilable") if v == "refusal" else hooked_exception(OSError, "transient")
    P.set(E, "compile_engine", _raiser(x))
    _N[0] += 1
    return R.compiled("f", ROW_SOURCE + f"# r2 {_N[0]}\n", ["int"], "ident")


@driver("remote.Shipment (bundle / unit / bytes / kernel)", variants=("refusal", "user exception"))
def _r3(P, v):
    x = hooked_refusal("source-stale") if v == "refusal" else hooked_exception(ValueError, "user")
    out = []
    for step in ("bundle", "unit", "bytes", "kernel"):
        Q = _Patch()
        try:
            ship = R.Shipment(fn())
            if step in ("bundle", "unit"):
                Q.set(R, "bind_here", _raiser(x))
                out.append(repr(ship.name if step == "bundle" else ship.udf._unit()))
            elif step == "bytes":
                Q.set(E, "_usable_compiler_identity", lambda: "ident")
                Q.set(R, "compiled", _raiser(x))
                out.append(repr(ship.udf._shipped_bytes(("int",), ROW_SOURCE)))
            else:
                Q.set(E.WasmUdf, "kernel", _raiser(x))
                out.append(repr(ship.kernel(["int"], entry="udf.series")))
        except BaseException as e:  # noqa: BLE001
            out.append(f"raised {type.__dict__['__name__'].__get__(type(e))}")
        finally:
            Q.restore()
    return out


@driver("remote seal (flag rollback / audit confirmation / mode)", variants=("flag", "TypeError", "Exception", "mode"))
def _r4(P, v):
    if v == "flag":
        probe = type("_probe_sealed", (), {})
        P.set(R, "_SEALED", (probe,))
        P.set(R, "_SealedType", type("_probe_meta", (type,), {}))
        P.set(R, "_flag_holds", _raiser(hooked_exception(RuntimeError, "flag")))
        at = E._type_flags_offset()
        if at is None:
            return "no offset"
        return R._seal_by_flag(at)
    if v in ("TypeError", "Exception"):
        P.set(R, "_SET_CLASS", _raiser(hooked_exception(TypeError if v == "TypeError" else RuntimeError, "probe")))
        return R._audit_hook_unconfirmed()
    P.set(E, "_flag_build_refusal", _raiser(hooked_exception(RuntimeError, "facts")))
    P.set(R, "_seal_by_audit", lambda: None)
    return R._seal_classes()


# --- #676-11 (round 7): the handler regions no driver above entered, each entered with generated inputs (the
# regions proved unreachable on this platform or outside a test fault are listed in `plans/sweep13/regions_r7.md`)
def _seal_file():
    fd, p = tempfile.mkstemp()
    os.write(fd, b"pyths")
    os.close(fd)
    return p


@driver("r7 _type_flags_offset (no ctypes)")
def _q1(P, v):
    old = sys.modules.get("ctypes", _MISSING)
    sys.modules["ctypes"] = None  # (`import ctypes` raises ImportError)
    try:
        return repr(E._type_flags_offset())
    finally:
        if old is _MISSING:
            del sys.modules["ctypes"]
        else:
            sys.modules["ctypes"] = old


@driver("r7 _locate_in / _bind (text that does not compile)", variants=("parse", "alone", "units"))
def _q2(P, v):
    code = fn().__code__
    if v == "parse":
        return repr(E._locate_in(["def f(:\n"], code).failure)
    src = "def f(x: int):\n    nonlocal y\n    return x\n"
    if v == "alone":
        return repr(E._locate_in(src.splitlines(True), code).failure)
    return repr(E._bind(src, ast.parse(src), code, lambda whole: None, lambda c: False))


@driver("r7 compiler discovery (stat / resolve / digest)", variants=("sig", "resolve", "digest"))
def _q3(P, v):
    from pathlib import Path
    from pythscribe import build as B
    if v == "sig":
        return repr(E._sig("\0"))
    if v == "digest":
        return repr(E._content_digest(os.path.join(tempfile.mkdtemp(), "absent")))
    P.env(B.PYTHS_ENV, None)
    empty, on_path = tempfile.mkdtemp(), tempfile.mkdtemp()  # (no bundled / dev-build compiler: PATH is consulted)
    Path(on_path, "pyths").write_bytes(b"")
    P.set(B, "_BUNDLED_DIR", Path(empty))
    P.set(B, "_REPO_ROOT", Path(empty))
    P.env("PATH", on_path)
    real = Path.resolve
    x = hooked_exception(OSError, "resolve")
    P.set(Path, "resolve", lambda self, strict=False: (_ for _ in ()).throw(x) if self.name.startswith("pyths")
          else real(self, strict))
    return repr(len(E._discovery_probes(Path("/nonexistent/pyths"))))


@driver("r7 _ContentSeal (arm / kqueue / begin / close / __del__ / fork)",
        variants=("arm", "kqueue", "begin", "close", "__del__", "fork"))
def _q4(P, v):
    p = _seal_file()
    if v == "arm":
        P.set(E._ContentSeal, "_arm_inotify", _raiser(hooked_exception(OSError, "inotify")))
        return repr(E._ContentSeal(p).kind)
    s = E._ContentSeal(p)
    if v == "kqueue":
        sel = types.SimpleNamespace(kqueue=_raiser(hooked_exception(OSError, "kqueue")), KQ_FILTER_VNODE=0,
                                    KQ_EV_ADD=0, KQ_EV_CLEAR=0, kevent=lambda *a, **k: None)
        return s._arm_kqueue(sel)
    if v == "begin":
        s.begin()
        return repr(s.kind)
    if v == "__del__":
        P.set(E._ContentSeal, "close", _raiser(hooked_exception(RuntimeError, "close")))
        s.__del__()
        P.restore()
        s.close()
        return "ok"
    s.close()  # (the real channel closed first: the planted state below is all the handlers see)
    if v == "close":
        def unregister(fd):
            raise hooked_exception(OSError, "unregister")

        def close_handle(h):
            raise hooked_exception(RuntimeError, "CloseHandle")
        s.kind, s._fd, s._h = "win32", -1, 1
        s._poll = types.SimpleNamespace(unregister=unregister)
        s._kq = types.SimpleNamespace(CloseHandle=close_handle, close=lambda: None)
        s.close()
        return repr(s.kind)
    out = []
    for kind in ("inotify", "kqueue"):
        s.kind, s._fd = kind, -1
        s._after_fork()
        out.append(repr(s.kind))
    s.close()
    return out


@driver("r7 compile_engine (bindings unread / publish lost)")
def _q5(P, v):
    from pathlib import Path
    P.env(D.NO_JIT_ENV, None)
    _fake_identity(P)
    root = tempfile.mkdtemp()
    P.set(E, "_cache_root", lambda: Path(root))

    def spawn(pyths, digest, args, **k):
        out = Path(args[args.index("-o") + 1])
        (out.parent / "kernel.wasm").write_bytes(b"\0asm\1\0\0\0")  # (no `kernel.bindings`: its read raises)
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")
    P.set(E, "_spawn_compiler", spawn)
    real = os.replace
    x = hooked_exception(OSError, "replace")

    def replace(a, b, *r, **k):
        if str(a).endswith("kernel.wasm"):
            raise x
        return real(a, b, *r, **k)
    P.set(os, "replace", replace)
    return repr(len(E.compile_engine("f", ROW_SOURCE + "# q5\n", ["int"])[0]))


@driver("r7 row_attribute_collision (no pandas)")
def _q6(P, v):
    old = sys.modules.get("pandas", _MISSING)
    sys.modules["pandas"] = None
    try:
        r = E.row_attribute_collision("f", ["a"])
        return type.__dict__["__name__"].__get__(type(r))
    finally:
        if old is _MISSING:
            del sys.modules["pandas"]
        else:
            sys.modules["pandas"] = old


@driver("r7 WasmUdf (a callable with no name)")
def _q7(P, v):
    x = hooked_exception(AttributeError, "__name__")

    class Nameless:
        def __call__(self, v=None):
            return v

        def __getattr__(self, n):
            if n == "__name__":
                raise x
            raise AttributeError(n)
    return repr(E.WasmUdf(Nameless()).name)


@driver("r7 _engine_artifact (unreadable artifact)")
def _q8(P, v):
    def read_bytes():
        raise hooked_exception(OSError, "artifact")
    info = types.SimpleNamespace(wasm=types.SimpleNamespace(read_bytes=read_bytes))
    binding = types.SimpleNamespace(engine_artifact=info)
    P.set(E._kv, "inner_of", lambda obs: (binding, None))
    return repr(udf()._engine_artifact(["x"], types.SimpleNamespace(obs=None)))


@driver("r7 kernel_kind / _safe_identity (the compiler replaced or unreadable)", variants=("kind", "identity"))
def _q9(P, v):
    if v == "kind":
        P.set(E, "_usable_compiler_identity", _raiser(hooked_refusal("compiler-unavailable")))
        return udf().kernel_kind()
    P.set(E, "_compiler_identity", _raiser(hooked_exception(RuntimeError, "identity")))
    return E._safe_identity()


@driver("r7 signature readers (_declares_element / _first_param)", variants=("declares", "first"))
def _q10(P, v):
    if v == "first":
        return repr(E._first_param(udf("def f():\n    return 1\n")))
    x = hooked_exception(ValueError, "signature")

    class Unsigned:
        def __call__(self, v=None):
            return v

        @property
        def __signature__(self):
            raise x
    return repr(E._declares_element(Unsigned()))


@driver("r7 provenance answers (given)", variants=("returned", "row oracle", "row field", "polars row"))
def _q11(P, v):
    import pandas as pd
    if v == "returned":
        P.set(E, "row_value", lambda col, row: float("nan"))
        with in_call():
            return repr(E._returned_given(_raiser(hooked_exception(ValueError, "given")), None)(0))
    if v in ("row oracle", "row field"):
        u = udf("def f(r):\n    raise ValueError('row')\n") if v == "row oracle" else udf("def f(r):\n    return r\n")
        with in_call(u):
            return repr(E._returned_given_row(u, pd.DataFrame({"a": [1.0]}), (), {}, ["zz"])(0))
    P.set(E, "_polars_one_row", _raiser(hooked_exception(ValueError, "polars row")))
    return repr(E._returned_given_polars_row(udf(), _pseries(), (), {}, ["a"])(0))


@driver("r7 polars row plan / values (refused)", variants=("plan", "values"))
def _q12(P, v):
    from pythscribe.data import _pandas_reader as PR
    if v == "plan":
        P.set(PR, "polars_row_plan", _raiser(hooked_exception(PR.UnvalidatedExport, "field", "probe")))
        return repr(E._polars_row_plan(udf(), _pseries(), "x"))
    P.set(PR, "polars_row_values", _raiser(hooked_exception(PR.UnconvertibleChild, "field", "probe")))
    return repr(E._polars_row_values(udf(), _pseries(), "x", None))


@driver("r7 _polars_struct (not a polars Series)")
def _q13(P, v):
    return repr(E._polars_struct(hooked_callable()))


@driver("r7 replays (_replay_scalar / _rerun_row)", variants=("scalar", "row"))
def _q14(P, v):
    import pandas as pd
    u = udf("def f(x):\n    return 1 // 0\n")
    if v == "scalar":
        return type.__dict__["__name__"].__get__(type(E._replay_scalar(u, hooked_exception(ZeroDivisionError, "z"),
                                                                       1, ())))
    r = E._rerun_row(u, pd.DataFrame({"a": [1]}), (), {}, [])(0, KeyError)
    return repr(r)


@driver("r7 _apply_rows (metadata not finalized)")
def _q15(P, v):
    import pandas as pd
    for cls in (pd.Series, pd.DataFrame):  # (the assembled result is either)
        def finalize(self, other, method=None, _real=cls.__finalize__, **k):
            if method == "apply":
                raise hooked_exception(RuntimeError, "finalize")
            return _real(self, other, method=method, **k)
        P.set(cls, "__finalize__", finalize)
    P.env(D.NO_JIT_ENV, None)  # (the row kernel compiled and run: the result is assembled, then finalized)
    return repr(E._apply_rows(udf("def f(r) -> int:\n    return r['a'] + 1\n"), _frame(), (), {}).shape)


@driver("r7 remote text_is_code (does not compile)", variants=("parse", "compile"))
def _q16(P, v):
    f = fn("def f(x):\n    return x\n")
    text = "def f(:\n" if v == "parse" else "def f(x):\n    nonlocal y\n    return x\n"
    return repr(R.text_is_code(f, "f", text))


@driver("r7 remote Shipment._bundle (bind raises)", variants=("refusal", "user exception"))
def _q17(P, v):
    x = hooked_refusal("source-stale") if v == "refusal" else hooked_exception(ValueError, "user")
    P.set(R, "bind_here", _raiser(x))
    return repr(R.Shipment(fn(ROW_SOURCE + f"# q17 {v}\n"))._bundle().refusal)


@driver("r7 remote seal (flag refused / restore raises)", variants=("flag", "restore"))
def _q18(P, v):
    if v == "flag":
        return repr(R._flag_holds(int, types.SimpleNamespace(value=int.__flags__), int.__flags__))
    import ctypes
    probe = type("_probe_sealed", (), {})
    P.set(R, "_SEALED", (probe,))
    P.set(R, "_SealedType", type("_probe_meta", (type,), {}))
    x = hooked_exception(OSError, "restore")

    class Word:  # (no memory is written: the word reads its class's flags, takes one write, refuses the restore)
        def __init__(self, cls):
            self.cls, self.writes = cls, 0

        @property
        def value(self):
            return self.cls.__flags__ if self.writes == 0 else self._v

        @value.setter
        def value(self, n):
            self.writes += 1
            if self.writes > 1:
                raise x
            self._v = n
    by_id = {id(c): c for c in R._SEALED + (R._SealedType,)}
    P.set(ctypes.c_ulong, "from_address", staticmethod(lambda a: Word(by_id[a])))
    return R._seal_by_flag(0)


@driver("r7 _shadow_inputs (the unit_unavailable_deferred control)")
def _q19(P, v):
    """The handler runs only under that test fault (a test build: `status._fault_env` answers None in a release)."""
    P.set(E, "_status_fault", lambda: "unit_unavailable_deferred")
    P.set(E.WasmUdf, "_unit", _raiser(hooked_refusal("source-stale")))
    r = udf("def f(x: int):\n    return x + 7\n")._shadow_inputs()
    return "deferred" if r is E._DEFERRED else repr(type(r))


# ------------------------------------------------------------------ the run
def _self_held(frame) -> list:
    """The locals of `frame` holding an exception whose traceback (or a `__context__` / `__cause__` link's) runs
    through `frame` itself: the frame-local exception -> traceback -> frame cycle."""
    out = []
    for name, v in dict(frame.f_locals).items():
        seen, todo = set(), [v]
        while todo:
            x = todo.pop()
            if not isinstance(x, BaseException) or id(x) in seen:
                continue
            seen.add(id(x))
            tb = BaseException.__dict__["__traceback__"].__get__(x)
            while tb is not None:
                if tb.tb_frame is frame:
                    out.append(name)
                    todo = []
                    break
                tb = tb.tb_next
            todo += [BaseException.__dict__["__context__"].__get__(x), BaseException.__dict__["__cause__"].__get__(x)]
    return out


def _trace(frame, event, arg):
    """The region-entry tracer (anti-vacuity). Its own frame reads raise audit events (`object.__getattr__`
    `f_code`): in `--sink` mode it runs paused, as the probe's own work."""
    pz = SINK[0].paused if SINK[0] is not None else None
    if pz is not None:
        prev, pz.on = getattr(pz, "on", False), True
    try:
        code = frame.f_code
    finally:
        if pz is not None:
            pz.on = prev
    regs = REGIONS.get(code.co_filename)
    if not regs:
        return None
    first = code.co_firstlineno
    base = os.path.basename(code.co_filename)

    def local(f, ev, a):
        if ev == "line":
            ln = f.f_lineno
            for r in regs:
                if r[0] <= ln <= r[1] and (r[2] == first or (r[2] == 0 and code.co_name == "<module>")):
                    ENTERED.add((base, r[0], r[3]))
        return local
    return local


# ------------------------------------------------------------------ `--lifetime` (round 7, Codex r6 B1 / B2)
# head's own helpers, with no counterpart on main: dropped from the sequence before the comparison
HELPERS = frozenset({"_AsCaught.__enter__", "_AsCaught.__exit__", "_TYPE_NAME"})
PROBE_FILE = os.path.abspath(__file__)
CLEANUP_RAISES = [False]


def _profile(frame, event, arg):
    """`sys.setprofile`: every call / return of an engine or remote function, every call an engine / remote frame
    makes directly into other Python code (the user's function, the stdlib), in order; `_hit` adds the finalizers."""
    if event != "call" and event != "return":
        return
    code = frame.f_code
    fn = code.co_filename
    if fn in REGIONS:
        if code.co_qualname not in HELPERS:
            SEQ.append([event, os.path.basename(fn), code.co_qualname])
    elif event == "call" and fn != PROBE_FILE:
        back = frame.f_back
        if back is not None and back.f_code.co_filename in REGIONS and back.f_code.co_qualname not in HELPERS:
            SEQ.append(["call", os.path.basename(fn), code.co_qualname])


def _cleanup_audit(event, args):
    if CLEANUP_RAISES[0] and event == "shutil.rmtree":
        raise OSError("the cleanup was refused (probe)")


def _lifetime_run(f, v, collector, held, cleanup):
    import gc
    SEQ.clear()
    buf = bytearray(b"12345678") if held else None
    HELD[0] = buf
    CLEANUP_RAISES[0] = cleanup
    gc.collect()
    was = gc.isenabled()
    if collector == "gc disabled":
        gc.disable()
    P = _Patch()
    chained = 0
    resize = []

    def try_resize():
        if buf is not None:
            try:
                buf.extend(b"x")
                resize.append("ok")
            except BufferError:
                resize.append("BufferError")
    sys.setprofile(_profile)
    try:
        try:
            r = f(P, v)
            outcome = "returned " + _exact(r if isinstance(r, str) else type.__dict__["__name__"].__get__(type(r)))
            r = None
        except BaseException as e:  # noqa: BLE001 -- the outcome is the row
            outcome = "raised " + _exact(type.__dict__["__name__"].__get__(type(e)))
            chained = _chained_injected(e)
        finally:
            P.restore()
            CLEANUP_RAISES[0] = False
            HELD[0] = None
        SEQ.append(["mark", "the driver returned"])
        try_resize()  # (before any collection: what only reference counting released)
        SEQ.append(["mark", "a collection"])
        gc.collect()
        try_resize()
    finally:
        sys.setprofile(None)
    seq = [list(x) for x in SEQ]
    if was:
        gc.enable()
    return {"outcome": outcome, "seq": seq, "resize": resize, "chained": chained}


def _chained_injected(x) -> int:
    """How many injected exceptions the escaping exception's `__context__` chain holds (read through
    `BaseException`'s own getset: no hook runs): what main's raise inside a handler chains and so keeps alive."""
    hooked = set(_CLASSES.values())
    get = BaseException.__dict__["__context__"].__get__
    n, o, seen = 0, get(x), set()
    while o is not None and id(o) not in seen and len(seen) < 16:
        seen.add(id(o))
        n += type(o) in hooked
        o = get(o)
    return n


def lifetime_main(argv):
    """Every driver x gc enabled / disabled x the injected exceptions holding a memoryview of a buffer or not; and,
    for a driver whose run calls `shutil.rmtree`, the cleanup refused by an audit hook (`OSError`). Each row: the
    outcome, the call / finalizer sequence, and whether the buffer resizes after the driver returned (before any
    collection, then after one)."""
    tree, out = argv[:2]
    only = argv[2] if len(argv) > 2 else ""
    _load(tree)
    LIFETIME[0] = True
    sys.addaudithook(_cleanup_audit)
    rows = {}
    for name, f, v in DRIVERS:
        if not name.startswith(only):
            continue
        DRIVER[0] = name
        axes = [(c, h, False) for c in ("gc enabled", "gc disabled") for h in (False, True)]
        first = _lifetime_run(f, v, "gc enabled", False, False)
        rows[f"{name} | gc enabled | plain | cleanup ok"] = first
        if any(x[0] == "call" and x[1] == "shutil.py" and x[2] == "rmtree" for x in first["seq"]):
            axes += [(c, h, True) for c in ("gc enabled", "gc disabled") for h in (False, True)]
        for c, h, cl in axes[1:]:
            rows[f"{name} | {c} | {'held' if h else 'plain'} | cleanup {'raises' if cl else 'ok'}"] = \
                _lifetime_run(f, v, c, h, cl)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"rows": rows}, fh, sort_keys=True)
    print(f"{len(rows)} lifetime rows over {len({k.split(' | ')[0] for k in rows})} drivers")


def lifetime_verdict(a, b):
    """One row, main `a` vs head `b`:
    - equal;
    - CONTEXT: the outcome, the buffer rows and the calls / returns are equal and the same finalizers run, but a
      finalizer runs EARLIER on head, moved only across `return` events: the frames that unwind with an exception a
      moved statement raised. Main's raise inside the handler made the caught exception that new exception's
      `__context__`, which kept it alive until the new one was dropped; head's raise does not chain it (the narrow
      contract's classified context change), so head drops it at the hand-off's `finally` as the frames unwind.
      A finalizer moved across a CALL (a statement main ran while the exception was held now runs after it: Codex r6
      B1) or run later (a reference kept: B2) is a REGRESSION, and so is an earlier finalizer unless main's escaping
      exception chained at least that many injected exceptions that head's does not (`chained`): the move is
      allowed across the unwinding frames' returns and the end-of-driver marks (main's chain may sit in main's own
      frame cycle, released by the collection: `MAIN_CYCLES`). Rows whose only difference is that head's escaping
      exception chains fewer injected exceptions (a cleanup's OSError raised outside the handler) are CONTEXT too,
      and a head chain longer than main's is a REGRESSION;
    - REGRESSION otherwise (a row missing on either side included)."""
    if a is None or b is None:
        return "REGRESSION"
    if a == b:
        return "equal"
    if a["outcome"] != b["outcome"] or a["resize"] != b["resize"]:
        return "REGRESSION"
    unchained = a.get("chained", 0) - b.get("chained", 0)  # (the injected exceptions main's chain kept, head's not)

    def split(seq):
        rest, dels = [], []
        for x in seq:
            if x[0] == "del":
                dels.append((x[1], len(rest)))
            else:
                rest.append(x)
        return rest, dels
    ra, da = split(a["seq"])
    rb, db = split(b["seq"])
    if ra != rb or [d[0] for d in da] != [d[0] for d in db]:
        return "REGRESSION"
    moved = 0
    for (_, pa), (_, pb) in zip(da, db):
        if pb > pa or any(x[0] not in ("return", "mark") for x in ra[pb:pa]):
            return "REGRESSION"
        moved += pb < pa
    return "CONTEXT" if 0 < unchained and moved <= unchained else "REGRESSION"


def lifetime_compare(main_path, head_path, base_path=None):
    """Head vs main, row by row (`lifetime_verdict`). A remote seal row (#673's code: main has none of it) is
    compared against `base_path` (the reviewed #673 tree) instead."""
    m = json.load(open(main_path, encoding="utf-8"))["rows"]
    h = json.load(open(head_path, encoding="utf-8"))["rows"]
    base = json.load(open(base_path, encoding="utf-8"))["rows"] if base_path else {}
    counts: dict = {}
    for k in sorted(set(m) | set(h)):
        a, b = m.get(k), h.get(k)
        v = lifetime_verdict(a, b)
        if v == "REGRESSION" and k.startswith("remote seal") and k in base:
            vb = lifetime_verdict(base[k], b)
            v = f"BASE-{vb}" if vb != "REGRESSION" else v
        counts[v] = counts.get(v, 0) + 1
        if v == "equal":
            continue
        print(f"{v} {k}")
        if a is None or b is None:
            print("   missing on", "main" if a is None else "head")
            continue
        for fld in ("outcome", "resize"):
            if a[fld] != b[fld]:
                print(f"   {fld}: main {a[fld]} head {b[fld]}")
        if a["seq"] != b["seq"]:
            i = next((j for j in range(min(len(a["seq"]), len(b["seq"]))) if a["seq"][j] != b["seq"][j]),
                     min(len(a["seq"]), len(b["seq"])))
            print(f"   seq from {i}: main {a['seq'][max(0, i - 2):i + 4]}\n{' ' * 16}head {b['seq'][max(0, i - 2):i + 4]}")
    dels = sum(1 for r in h.values() for x in r["seq"] if x[0] == "del")
    held = sum(1 for k in h if "| held |" in k)
    print(f"{len(set(m) | set(h))} rows ({held} with a held buffer, "
          f"{sum(1 for k in h if 'cleanup raises' in k)} with a raising cleanup, {dels} finalizer events on head): "
          + ", ".join(f"{n} {v}" for v, n in sorted(counts.items())))
    return counts.get("REGRESSION", 0)


def lifetime_controls():
    """Paired controls of `lifetime_verdict`, each RED alone: a finalizer moved across a call (B1), run later (B2),
    a buffer row changed, a row missing; the CONTEXT move alone is CONTEXT."""
    m = {"outcome": "raised X", "resize": ["ok", "ok"], "chained": 1, "seq": [
        ["call", "engine.py", "f"], ["call", "engine.py", "_refuse"], ["return", "engine.py", "_refuse"],
        ["call", "engine.py", "_declares_element"], ["return", "engine.py", "_declares_element"],
        ["return", "engine.py", "f"], ["del", "UserError.__del__"]]}
    ctx = dict(m, seq=m["seq"][:5] + [m["seq"][6], m["seq"][5]], chained=0)
    b1 = dict(m, seq=m["seq"][:3] + [m["seq"][6]] + m["seq"][3:6], chained=0)  # (unchained: only the call rule)
    later = {"outcome": "raised X", "resize": ["ok", "ok"], "chained": 0,
             "seq": [m["seq"][0], m["seq"][6], m["seq"][5]]}
    out = {"context move alone": lifetime_verdict(m, ctx),
           "moved across a call": lifetime_verdict(m, b1),
           "run later": lifetime_verdict(dict(later, chained=1),  # (unchained: only the later rule)
                                         dict(later, seq=[later["seq"][0], later["seq"][2], later["seq"][1]])),
           "buffer row": lifetime_verdict(m, dict(m, resize=["BufferError", "ok"])),
           "earlier with nothing unchained": lifetime_verdict(dict(m, chained=0), dict(ctx, chained=0)),
           "head chains more": lifetime_verdict(dict(m, chained=0), dict(m, chained=1)),
           "row missing": lifetime_verdict(m, None)}
    out["chain dropped alone"] = lifetime_verdict(m, dict(m, chained=0))
    ok = ("context move alone", "chain dropped alone")
    want = {k: "CONTEXT" if k in ok else "REGRESSION" for k in out}
    return out, out == want


def _load(tree):
    global E, D, R
    sys.path.insert(0, os.path.abspath(tree))
    import pythscribe
    assert os.path.abspath(pythscribe.__file__).startswith(os.path.abspath(tree)), pythscribe.__file__
    from pythscribe import decorators as D_
    from pythscribe.data import engine as E_, remote as R_
    E, D, R = E_, D_, R_
    for mod in (E, R):
        with open(mod.__file__, encoding="utf-8") as fh:
            REGIONS[mod.__file__] = G.handler_regions(fh.read())
    try:  # (warm the lazy imports outside the probe)
        import pandas  # noqa: F401
        import polars  # noqa: F401
    except ImportError:
        pass


# ------------------------------------------------------------------ `--sink` (round 8, Codex r7 B1): THE gate
def _outcome(f, P, v):
    try:
        r = f(P, v)
        return "returned " + _exact(r if isinstance(r, str) else type.__dict__["__name__"].__get__(type(r)))
    except BaseException as e:  # noqa: BLE001 -- the outcome is the row
        return "raised " + _exact(type.__dict__["__name__"].__get__(type(e)))
    finally:
        P.restore()


def _carriers_broken(label: str):
    """Anti-vacuity for one variant (`OPS[0]`): each carrier kind builds (the injected exception, the refusal, the
    callable hashable / unhashable / `__hash__ = None`). [label, the exception's class name] when one cannot: a
    variant whose operands cannot be built tests nothing."""
    try:
        hooked_exception(TypeError, "x")
        hooked_refusal("source-stale")
        for h in (False, True, "none"):
            hooked_callable(unhashable=h)
    except BaseException as e:  # noqa: BLE001 -- reported, not raised: the run goes on and the test reads the list
        return [label, _exact(type.__dict__["__name__"].__get__(type(e)))]
    return None


def sink_main(argv, allowed=None):
    """Every generated operand variant x every driver, under the sink. `allowed` overrides
    `engine_handler_sink.ALLOWED` (the dropped-entry controls)."""
    import engine_handler_sink as S
    S.install_audit_hook()  # (round 9: FIRST, before the tree is imported and before any other audit hook)
    shard, nvar, rest = (0, 1), None, []
    it = iter(argv)
    for a in it:
        if a == "--shard":
            i, n = next(it).split("/")
            shard = (int(i), int(n))
        elif a == "--variants":
            nvar = int(next(it))
        elif a == "--allow-drop":  # (a control: run with one ALLOWED entry dropped)
            drop = next(it)
            allowed = {k: v for k, v in S.ALLOWED.items() if k != drop}
        else:
            rest.append(a)
    tree, out = rest[:2]
    only = rest[2] if len(rest) > 2 else ""
    S.dunder_catalogue()  # (introspected before the tree is imported: the interpreter's own types)
    _load(tree)
    with open(E.__file__, encoding="utf-8") as fh1, open(R.__file__, encoding="utf-8") as fh2:
        attrs = S.attribute_names([fh1.read(), fh2.read()])
    variants = S.operand_variants()
    if nvar is not None:
        variants = variants[:nvar]
    mine = [v for i, v in enumerate(variants) if i % shard[1] == shard[0]]
    sink = S.Sink(REGIONS, S.ALLOWED if allowed is None else allowed)
    SINK[0] = sink
    _install_process_hooks()
    sink.install()
    outcomes: dict = {}
    broken: list = []
    trace_first = shard[0] == 0
    try:
        for vi, variant in enumerate(mine):
            OPS[0] = S.Operands(variant, attrs)
            sink.set_effect_logs([OPS[0].effects])  # (round 10: every hook of the variant records here)
            label = f"{variant[0]} | {variant[1] or variant[2]}"
            sink.variant = label
            b = _carriers_broken(label)
            if b is not None:
                broken.append(b)
            if trace_first and vi == 0:
                sys.settrace(_trace)
                threading.settrace(_trace)
            for name, f, v in DRIVERS:
                if not name.startswith(only):
                    continue
                sink.driver = name
                o = _outcome(f, _Patch(), v)
                if vi == 0:
                    outcomes[name] = o
            if trace_first and vi == 0:
                sys.settrace(None)
                threading.settrace(None)
            sink.driver = ""
    finally:
        sink.uninstall()
    total = sum(len(v) for v in REGIONS.values())
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"red": sink.rows, "finalizers": sink.finalizers, "need": sorted(sink.need), "regions": total,
                   "entered": sorted(map(list, ENTERED)), "drivers": outcomes,
                   "variants": [f"{v[0]} | {v[1] or v[2]}" for v in mine], "allowed": sorted(sink.allowed),
                   "broken": broken, "handled": {k: sorted(map(list, v)) for k, v in sink.handled.items()},
                   "c_calls": sink.c_calls, "audit_events": sink.audit_events,
                   "effect_samples": sink.effect_samples,
                   "python": sys.version.split()[0]}, fh, indent=1, sort_keys=True)
    print(f"C calls inside handler regions: {sink.c_calls[0]} (ended: {sink.c_calls[1]}); audit events inside "
          f"handlers: {sink.audit_events}")
    print(f"{len(sink.rows)} red, {len(sink.finalizers)} finalizer rows; {len(mine)} variants x {len(outcomes)} "
          f"drivers; {len(ENTERED)} of {total} regions entered; allowed modules needed: {sorted(sink.need)}")


def sink_merge(out, parts):
    """Join `--sink --shard` outputs."""
    docs = [json.load(open(p, encoding="utf-8")) for p in parts]
    first = docs[0]
    merged = {"red": [r for d in docs for r in d["red"]], "finalizers": [r for d in docs for r in d["finalizers"]],
              "need": sorted({n for d in docs for n in d["need"]}), "regions": first["regions"],
              "entered": sorted({tuple(e) for d in docs for e in d["entered"]}),
              "drivers": next((d["drivers"] for d in docs if d["drivers"]), {}),
              "variants": [v for d in docs for v in d["variants"]], "allowed": first["allowed"],
              "broken": [b for d in docs for b in d["broken"]],
              "handled": {k: v for d in docs for k, v in d["handled"].items()},
              "c_calls": [sum(d["c_calls"][i] for d in docs) for i in (0, 1)],
              "effect_samples": [sum(d["effect_samples"][i] for d in docs) for i in (0, 1)],
              "audit_events": {k: sum(d["audit_events"].get(k, 0) for d in docs)
                               for k in sorted({k for d in docs for k in d["audit_events"]})},
              "python": first["python"]}
    merged["entered"] = [list(e) for e in merged["entered"]]
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(merged, fh, indent=1, sort_keys=True)
    sizes = sorted(len(v) for v in merged["handled"].values())
    print(f"broken variants: {len(merged['broken'])}; handlers entered per variant: min {sizes[0] if sizes else 0} "
          f"max {sizes[-1] if sizes else 0} over {len(sizes)} variants")
    print(f"{len(merged['red'])} red, {len(merged['finalizers'])} finalizer rows; {len(merged['variants'])} variants; "
          f"{len(merged['entered'])} of {merged['regions']} regions entered; needed: {merged['need']}")


def main():
    global E, D, R
    if sys.argv[1] == "--sink":
        return sink_main(sys.argv[2:])
    if sys.argv[1] == "--merge":
        return sink_merge(sys.argv[2], sys.argv[3:])
    if sys.argv[1] == "--lifetime":
        return lifetime_main(sys.argv[2:])
    if sys.argv[1] == "--lifetime-compare":  # main head [base]
        got, held = lifetime_controls()
        print(f"paired controls: {got} -> {'GREEN' if held else 'RED'}")
        sys.exit(1 if lifetime_compare(*sys.argv[2:5]) or not held else 0)
    cycles = sys.argv[1] == "--cycles"
    argv = sys.argv[1 + cycles:]
    tree, out = argv[:2]
    only = argv[2] if len(argv) > 2 else ""
    sys.path.insert(0, os.path.abspath(tree))
    import pythscribe
    assert os.path.abspath(pythscribe.__file__).startswith(os.path.abspath(tree)), pythscribe.__file__
    from pythscribe import decorators as D_
    from pythscribe.data import engine as E_, remote as R_
    E, D, R = E_, D_, R_
    for mod in (E, R):
        with open(mod.__file__, encoding="utf-8") as fh:
            REGIONS[mod.__file__] = G.handler_regions(fh.read())
    try:  # (warm the lazy imports outside the probe)
        import pandas  # noqa: F401
        import polars  # noqa: F401
    except ImportError:
        pass
    import gc
    if cycles:
        _BUSY.on = True  # (the hooks record nothing: this mode only looks for frames left in cycles)
    else:
        _install_process_hooks()
    outcomes, left = {}, {}
    if not cycles:
        sys.settrace(_trace)
        threading.settrace(_trace)
    for name, f, v in DRIVERS:
        if not name.startswith(only):
            continue
        DRIVER[0] = name
        if cycles:
            gc.collect()
            gc.disable()
        P = _Patch()
        try:
            r = f(P, v)
            outcomes[name] = "returned " + _exact(r if isinstance(r, str) else type.__dict__["__name__"].__get__(type(r)))
        except BaseException as e:  # noqa: BLE001 -- the outcome is the row
            outcomes[name] = "raised " + _exact(type.__dict__["__name__"].__get__(type(e)))
        finally:
            P.restore()
        if cycles:
            gc.set_debug(gc.DEBUG_SAVEALL)
            gc.collect()
            fns = sorted({f"{g.f_code.co_qualname}:{n}" for g in gc.garbage if isinstance(g, types.FrameType)
                          and g.f_code.co_filename in REGIONS for n in _self_held(g)})
            gc.garbage.clear()
            gc.set_debug(0)
            gc.enable()
            if fns:
                left[name] = fns
        DRIVER[0] = ""
    sys.settrace(None)
    gc.collect()
    if cycles:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump({"cycles": left, "drivers": outcomes}, fh, indent=1, sort_keys=True)
        print(f"{sum(map(len, left.values()))} engine frames left in cycles by {len(left)} of {len(outcomes)} drivers")
        return
    total = sum(len(v) for v in REGIONS.values())
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"red": RED, "finalizers": FINALIZERS, "regions": total,
                   "entered": sorted(map(list, ENTERED)), "drivers": outcomes}, fh, indent=1, sort_keys=True)
    print(f"{len(RED)} red, {len(FINALIZERS)} finalizer rows; {len(ENTERED)} of {total} regions entered; "
          f"{len(outcomes)} drivers")


if __name__ == "__main__":
    main()
