"""Spine M3 (plans/PLAN_spine_M3.md; spec `specs/23-09-26-lib-data-engine-spine/` M3.4): the K1 data engine.

    s.map(f, engine=wasm)                      # pandas' engine protocol -> `wasm.__pandas_udf__.map`
    wasm(f)(s)  /  s.pipe(wasm(f))             # the vectorize model (D-14): element-wise over the Series
    pl.col("x").map_batches(wasm(f))           # polars: D-9 skip_nulls=True by default

Every call reads the column through its NATIVE storage (`_pandas_reader`: never pandas' Arrow capsule, C-1/C-2,
#511) or polars' PyCapsule (`_cdata`), types the kernel's parameter from the OBSERVATION (D-11: the lane, never
the annotation), compiles (once per lane signature, cached) the ENGINE module through the pinned compiler
(`pyths compile --target wasm --engine`), crosses ONCE per batch chunk through the host-neutral `_batch.run_batch`,
and assembles exactly what `engine="python"` / `map_elements` builds (`_assemble`). A non-CPython outcome is a named,
row-addressed refusal (`WasmEngineRefusal` / `WasmOutputOverflow`) or CPython's own exception for that row; never a
silent value -- except that a COMPILE refusal runs the CPython oracle BY DEFAULT (plan §9, owner 2026-11-03, amending
D-7's default): `fallback="python"` (the default) computes `engine="python"`'s result with a `WasmEngineFallbackWarning`
naming the function, the entry and the reason (once per (kernel, reason)), counted in the batch stats and in the
process's `fallback_report()`; `fallback="raise"` keeps the strict refusal. A DATA refusal always raises, with one
exception (OQ2 (b), owner 2026-11-13): a kernel that RETURNS the missing value it was GIVEN where its output lane
cannot hold one (`output-unrepresentable` from the kernel's return, on a row whose input was missing) falls back like
a compile refusal (the provenance fact: `_returned_given`). The fallback's result STANDS for the whole column: once a
call is routed to CPython, `engine="python"`'s exact result is the answer for every row, including a row after the
trigger whose missing value the function produced itself (`pd.Series([None, 1.5], dtype=object)` under
`return None` is `[None, None]`, as `engine="python"` gives). A DATA refusal is raised only for a row the ENGINE
computed and would commit: a missing value produced at a non-missing input, with no earlier trigger in the column,
raises `output-unrepresentable`. ONE authority decides it for every entry: `offer_fallback`. A refused compile is remembered for
the process (`_REFUSED`, keyed like the module cache), so a repeat call of a refused kernel spawns no compiler and
costs what `engine="python"` costs. Every remembered verdict -- a compiled module or a refusal -- is used only while
the function token and the compiler it was made for still hold (`WasmUdf._current`, `_usable_compiler_identity`).

THE COMPILER IS FIXED FOR THE LIFE OF THE PROCESS once it is discovered; a process that replaces the `pyths` binary
must restart. The per-call re-checks (`_find_compiler`: the environment and the stat signature of every location
discovery consulted) see the ordinary changes -- another `PYTHSCRIBE_PYTHS`, a `PATH` edit, a new file renamed over
the compiler, a mode change -- and discovery publishes its answer only together with observations taken around it (a
change made while it answers is never recorded as seen). A change no stat field shows (on Windows `st_ctime` is the
file's CREATION time, `Modules/posixmodule.c:win32_xstat`, so a rewrite in place with its mtime restored keeps them
all) is caught by the CONTENT identity: the compiler's bytes (sha256) are part of its identity, and THE identity
(`_compiler_identity_full`, which every consumer of a remembered decision asks -- a module, a refusal, a projection, a
kind, the scalar memo, a remote outcome, the strict offer of a replayed verdict) verifies them on every call. The
check is O(1) while nothing touched the file: a kernel change channel armed on the compiler BEFORE its bytes are
hashed (`_ContentSeal`: inotify on Linux, kqueue on macOS / BSD, a handle that admits no writer on Windows) says
whether the file may have changed since; only then are the bytes hashed again. Where no channel can be armed the
bytes are hashed on every call. A mismatch poisons the identity for the life of the process: every consumer gets the
loud `compiler-unavailable` refusal naming the restart (the default policy then returns CPython's exact result).

Nothing here imports pandas / polars / numpy at import time (R-A2-13); `import pythscribe` never imports this module.
"""
from __future__ import annotations

import ast
import functools
import hashlib
import linecache
import logging
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import types
import warnings
import weakref
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from .. import _binding_proof as _bproof
from .._proc import run_text
from .. import _kernel_validity as _kv
from . import admission as A, layout as L
from ._batch import BatchStats, ResultColumn, Utf8Chunk, declared_result_tag, run_batch
from ._normalize import NormalizedColumn, bit_is_set, mask_to_validity

# THE locks of the data package's per-process state (#636): every lock the package takes is made by `_process_lock`
# and recorded here (a `WeakSet`: `_thread.lock` takes weak references, so a dead UDF's or shipment's lock leaves it).
# The fork child hook (`_after_fork_in_child`) re-initialises every one: a lock another parent thread held at the
# fork is never released in the child (`Lib/logging/__init__.py:_register_at_fork_reinit_lock`'s pattern).
_PROCESS_LOCKS: "weakref.WeakSet" = weakref.WeakSet()


def _process_lock() -> "threading.Lock":
    lock = threading.Lock()
    _PROCESS_LOCKS.add(lock)
    return lock


# A class's `__name__` read through `type`'s own getset (`Objects/typeobject.c:type_name`), taken once here: a
# metaclass's `__name__` property or `__getattribute__` never runs (`cls.__name__` goes through `type_getattro`).
# A heap type stores its name as given (`type_set_name` and `type_new` accept a `str` subclass), so the getset's
# answer is copied to an exact `str` by `str`'s own `__str__` slot (`Objects/unicodeobject.c:unicode_str`: the object
# itself when exact, else `_PyUnicode_Copy`), as a static type's `PyUnicode_FromString(tp->tp_name)` already is: no
# `__format__` / `__str__` / `__hash__` of a subclass runs where the name is used.
_TYPE_NAME_GET = type.__dict__["__name__"].__get__
_EXACT_STR = str.__dict__["__str__"]


def _TYPE_NAME(t: type) -> str:
    return _EXACT_STR(_TYPE_NAME_GET(t))


# The exact re-raise of an exception caught earlier in the same function, after its handler: what a bare `raise` in
# that handler gives, with no handler running. `_RETHROW` is an exhausted generator's `throw`
# (`Objects/genobject.c:_gen_throw` restores the exception as it is, `PyErr_Restore`: no new `__context__`; the
# completed frame then fails at once, adding no frame of its own); the `with _AS_CAUGHT:` line around it adds one
# traceback entry, which `_AsCaught.__exit__` drops through `BaseException`'s own `__traceback__` getset, and the
# `with` statement then re-raises with `RERAISE` (no entry). Usage, after `except ... as e: caught = e`:
#     with _AS_CAUGHT:
#         _RETHROW(e)
def _spent():
    return
    yield


_SPENT = _spent()
next(_SPENT, None)
_RETHROW = _SPENT.throw
_TB_GET = BaseException.__dict__["__traceback__"].__get__
_TB_SET = BaseException.__dict__["__traceback__"].__set__


class _AsCaught:
    __slots__ = ()

    def __enter__(self) -> None:
        return None

    def __exit__(self, t: Any, e: Any, tb: Any) -> bool:
        if e is not None:
            _TB_SET(e, _TB_GET(e).tb_next)  # (the `with` line's own entry: a bare `raise` adds none)
        return False


_AS_CAUGHT = _AsCaught()


# `Include/object.h:Py_TPFLAGS_IMMUTABLETYPE` (3.10+): `Objects/typeobject.c:type_setattro` refuses every write or
# delete on a type that has it, its getsets (`__bases__`, `__name__`, ...) refuse too, and `object_set_class` refuses a
# `__class__` assignment from or to it. CPython sets it on static and `PyType_FromSpec` types; the remote transport
# sets it on its sealed classes (`remote._seal_classes`) through the word located here.
_IMMUTABLETYPE = 1 << 8


def _build_facts() -> dict:
    """The facts of this interpreter's build that decide whether the flag may be written raw (`_flag_build_refusal`)."""
    import sysconfig

    return {
        "implementation": sys.implementation.name,
        "version": tuple(sys.version_info[:2]),
        "debug": bool(sysconfig.get_config_var("Py_DEBUG")) or hasattr(sys, "gettotalrefcount"),
        "free_threaded": bool(sysconfig.get_config_var("Py_GIL_DISABLED")),
        "pointer_bits": 64 if sys.maxsize > 2**32 else 32,
    }


# The CPython minors the raw `tp_flags` write is verified on: every released minor the package supports
# (`requires-python = ">=3.10"`). On each, `tp_flags` sits at the same place in `PyTypeObject` and `type_setattro`,
# the type getsets and `object_set_class` refuse on the flag; a new minor is admitted only once verified.
_FLAG_VERIFIED_MINORS = ((3, 10), (3, 11), (3, 12), (3, 13), (3, 14))


def _flag_build_refusal(facts: dict) -> str | None:
    """None on a build where the raw `tp_flags` write is verified, else the condition that refuses it:
    CPython (the flag is its object model), a verified minor (`_FLAG_VERIFIED_MINORS`: the `PyTypeObject` layout and
    the flag's checks verified there), a release build (a debug build may add `Py_TRACE_REFS` header words and
    type-state assertions), a GIL build (the free-threaded header differs and CPython writes `tp_flags` only under its
    types lock), 64-bit (the offsets verified on LP64 / LLP64 only)."""
    if facts["implementation"] != "cpython":
        return "implementation"
    if tuple(facts["version"]) not in _FLAG_VERIFIED_MINORS:
        return "version"
    if facts["debug"]:
        return "debug"
    if facts["free_threaded"]:
        return "free-threaded"
    if facts["pointer_bits"] != 64:
        return "pointer-width"
    return None


def _type_flags_offset() -> int | None:
    """The byte offset of `tp_flags` in a type object, or None where it cannot be confirmed (not CPython, no ctypes).
    Found on a throwaway class: the word that reads as its `__flags__`, CONFIRMED by setting the immutable bit there
    and seeing both `__flags__` report it and `type.__setattr__` refuse; every word tried is restored. It may raise
    (a ctypes call refused by an audit hook, or failing): its one caller, `remote._seal_classes`, then seals by audit."""
    if sys.implementation.name != "cpython":
        return None
    try:
        import ctypes
    except ImportError:
        return None
    probe = type("_flags_probe", (), {})
    flags, width = probe.__flags__, ctypes.sizeof(ctypes.c_void_p)
    for at in range(0, 48 * width, width):
        word = ctypes.c_ulong.from_address(id(probe) + at)
        if word.value != flags:
            continue
        word.value = flags | _IMMUTABLETYPE
        try:
            if probe.__flags__ == flags | _IMMUTABLETYPE:
                try:
                    type.__setattr__(probe, "probe", 1)
                except TypeError:
                    return at
        finally:
            word.value = flags
    return None

# The supported library minors: a SET of half-open [lo, below) ranges, the ONE authority of the version gate
# (`version_refusal`), of the declared extras (`pip_spec`, pinned to pyproject.toml) and of every test axis. pandas 3.0.x
# carries the execution-engine protocol and the A0-P §1 observation; pandas 2.2.x is the PyFlink / Databricks floor
# (Python 3.11 / 3.12, pyarrow 20+): the same observation measured on it, entered through the wrapper forms only
# (`wasm(f)(s)`, `s.pipe(wasm(f))`, `wasm(f)(df)`), since pandas 2.2 has no `engine=` protocol. pandas 2.3.x and 3.1.x
# are outside: their observation is not pinned.
PANDAS_RANGES = (((2, 2), (2, 3)), ((3, 0), (3, 1)))
POLARS_MIN = (1, 20)
POLARS_RANGES = ((POLARS_MIN, None),)
# pyarrow is not a dependency (a pyarrow-backed column implies it): where pandas has loaded it, the engine reads such a
# column through `ChunkedArray.__arrow_c_stream__`, which pyarrow has from 16.0 (14.x / 15.x export only the Array
# capsule). Below it every pandas entry is ROUTED like an unsupported pandas, never a raw Arrow import error.
PYARROW_RANGES = (((16, 0), None),)
BATCH_PREFIX = "__pyths_batch_"
# D-7: the refusals the fallback covers -- the kernel cannot be COMPILED (never a data refusal)
COMPILE_REASONS = frozenset({"kernel-not-compilable", "engine-op-not-admitted", "engine-import-not-admitted",
                             "compiler-unavailable", "binding-not-modelled", "source-stale",
                             # spine M4 (N-4): the K2 projection's compile refusals
                             "row-access-not-projected", "row-attribute-collision",
                             # the PyFlink entry (flink.py): decided before any result of the call is visible
                             "flink-kind-not-numeric", "flink-multi-column", "flink-result-missing",
                             # the PySpark entry (spark.py): an input kind the engine does not read, before any data
                             "spark-kind-unsupported"})
# spine M4 (R-A1-5 r17, D-7 (c) on the ENGINE entries): `DataFrame.apply(..., engine=wasm)` admission findings that
# pandas' own engine="python" path is the oracle of -- the fallback covers them there (never at the wrapper)
APPLY_ADMISSION_REASONS = frozenset({"apply-axis-not-rows", "apply-raw"})
FRAME_ENTRY = "engine.apply.rows"
APPLY_ENTRY = "engine.apply"  # `__pandas_udf__.apply`'s admission step (axis / raw), before the row kernel
# plan §9 (owner, 2026-11-03): the fallback modes; the DEFAULT is the CPython oracle with a warning
FALLBACK_MODES = ("python", "raise")
DEFAULT_FALLBACK = "python"
# `offer_fallback`'s phases: only an exception raised while COMPILING (or the apply admission) may fall back
COMPILE, DATA = "compile", "data"
# E3 r3 B4 (tests only): when set, every fallback THE authority admits is appended (one JSON line) to this file, so the
# suite's no-silent-fallback guard sees the fallbacks of a CHILD process too (tests/pythscribe/_engine_fallback_guard.py)
FALLBACK_LOG_ENV = "PYTHSCRIBE_TEST_FALLBACK_LOG"
# E3 r3 B2: the words of every "the fallback cannot be made exact" refusal (the compile refusal stands, loud)
NOT_EXACT = "fallback not provably exact"
# (only an exception raised while COMPILING -- `WasmUdf.kernel` -- is ever offered to the fallback; a column / row
# refusal raised by the reader, the lane or the batch is a DATA refusal and always raises)
# the compile refusals whose cause can be the OBSERVED lane (S5: they name it); never source-stale / compiler-unavailable
_LANE_REASONS = frozenset({"kernel-not-compilable", "engine-op-not-admitted"})
# #634 (`WasmUdf._shadow_inputs`): the compile unit was read and no inventory exists yet, and a compile follows that
# answers it (the call path only). The ONE value that skips a proof, and never an unreadable unit (that refusal
# propagates) nor a terminal consumer (it gets a refused inventory instead).
_DEFERRED = ("deferred",)
_INT_TAGS = {L.INT8, L.INT16, L.INT32, L.INT64, L.UINT8, L.UINT16, L.UINT32, L.UINT64}


_MODS: dict = {}  # the sibling modules the hot paths read, imported once (a function-local import runs the import
# machinery on every call; these are the same module objects)


def _errors():
    D = _MODS.get("decorators")
    if D is None:
        from .. import decorators as D

        _MODS["decorators"] = D
    return D


def _st():
    m = _MODS.get("status")
    if m is None:
        from ..runtime import status as m

        _MODS["status"] = m
    return m


def _build_mod():
    m = _MODS.get("build")
    if m is None:
        from .. import build as m

        _MODS["build"] = m
    return m


def _refuse(message: str, reason: str, **kw: Any) -> BaseException:
    D = _errors()
    return D._refusal(D.WasmEngineRefusal, message, reason=reason, **kw)


# ------------------------------------------------------------------------------------------- run records
_RUN = threading.local()  # `.top`: the run the calling thread is in
_ONE_VALUE = frozenset({int, float, bool, str, type(None)})  # the exact types a direct call may be given
_NO_DATA: Any = type("_NoData", (), {"__repr__": lambda self: "<required>"})()  # `WasmUdf.__call__` without its first argument


class _Run:
    """One host call, open while it runs: `with _Run(udf, entry): ...` at every door of the engine (`WasmUdf.__call__`,
    `pandas_map`, `pandas_apply`). The steps below a door mark the open run (`_ran_on_cpython`, `_entered`), and the
    Python body runs only through it (`decorators.run_body`); how the call ended is decided once, here, when it closes,
    and recorded (`decorators._run_record`). A `with` adds no Python frame, and `__exit__` runs none of the user's code."""

    open = False
    key: str | None = None  # why CPython answered; None: it did not
    entered = False  # the call has its compiled module
    no_rows = False  # the input has no rows, so the host library calls nothing
    discarded = diagnostic = 0

    def __init__(self, udf: "WasmUdf", entry: str):
        self.udf, self.entry = udf, entry
        self.strict = udf.fallback == "raise"
        self.function = udf.__dict__.get("_function_name") or _function_name(udf)

    def __enter__(self) -> "_Run":
        self.outer = getattr(_RUN, "top", None)
        self.open = True
        _RUN.top = self
        return self

    def __exit__(self, t: Any, e: Any, tb: Any) -> None:
        _RUN.top = self.outer
        self.open = False
        D = _errors()
        if self.key is not None:
            end = ("fallback", self.key)
        elif e is None:
            end = ("value", None)
        else:
            end = D.call_end(e)
        if end is None:
            return
        if self.discarded or self.diagnostic:
            D._run_record(self.function, self.entry, *end, discarded=self.discarded, diagnostic=self.diagnostic)
        else:
            D._run_record(self.function, self.entry, *end)


def _ran_on_cpython(key: str | None, discarded: bool = False) -> None:
    """The open call is answered by the Python body, for the reason `key` (None: it was, and the answer is refused).
    `discarded`: compiled code had run before."""
    run = getattr(_RUN, "top", None)
    if run is not None:
        run.key = key
        run.discarded += discarded


class _WorkerRun:
    """What `decorators.run_body` asks for, in a remote worker: the call there is counted by its adapter's own statistics,
    so nothing is recorded. `key`: why the Python body answers."""

    open, no_rows, diagnostic = True, False, 0

    def __init__(self, strict: bool, key: str | None = None):
        self.strict, self.key = strict, key
        self.entered = key is None  # (no key: a diagnostic run, after the compiled code raised)


def _open_run(udf: Any = None) -> "_Run | None":
    """The run the calling thread is in, when it is a call of `udf`."""
    run = getattr(_RUN, "top", None)
    return run if run is None or udf is None or run.udf is udf else None


def _entered(k: Any) -> Any:
    """The open call has its compiled module `k`."""
    run = getattr(_RUN, "top", None)
    if run is not None:
        run.entered = True
    return k


def _declared_types(fn: Any) -> list[str]:
    """The declared type of each parameter of `fn` by position, as text; empty for what is not a Python function. Reads
    the annotations without running them: one may name what only a type checker imports."""
    if type(fn) is not types.FunctionType:
        return []
    if sys.version_info >= (3, 14):
        import annotationlib

        ann = annotationlib.get_annotations(fn, format=annotationlib.Format.STRING)
    else:
        ann = fn.__annotations__
    code = fn.__code__
    names = code.co_varnames[:code.co_argcount]
    return [str(getattr(t, "__name__", None) or t) for t in (ann.get(n, "") for n in names)]


def _function_name(udf: "WasmUdf") -> str:
    """The qualified name of the user's function, as the fallback report and the run records give it."""
    name = udf.__dict__.get("_function_name")
    if name is None:
        fn = _oracle_fn(udf)
        mod = getattr(fn, "__module__", None)
        qual = getattr(fn, "__qualname__", None) or udf.name
        name = udf.__dict__["_function_name"] = f"{mod}.{qual}" if isinstance(mod, str) and mod else str(qual)
    return name


# ------------------------------------------------------------------------------------------- versions
def _ver(s: str) -> tuple[int, int]:
    nums = re.findall(r"\d+", str(s))[:2]
    return (int(nums[0]), int(nums[1]) if len(nums) > 1 else 0) if nums else (0, 0)


def _range(lo: tuple[int, int], below: tuple[int, int] | None) -> str:
    return f">={lo[0]}.{lo[1]}" + (f",<{below[0]}.{below[1]}" if below else "")


def supported_ranges(lib: str) -> tuple:
    """The supported [lo, below) minor ranges of `lib` ("pandas" / "polars" / "pyarrow"), ascending and disjoint."""
    return {"pandas": PANDAS_RANGES, "polars": POLARS_RANGES, "pyarrow": PYARROW_RANGES}[lib]


def supported_text(lib: str) -> str:
    """The supported set as the refusal names it, e.g. `>=2.2,<2.3 or >=3.0,<3.1`."""
    return " or ".join(_range(lo, below) for lo, below in supported_ranges(lib))


def pip_spec(lib: str) -> str:
    """The supported set as ONE PEP 440 specifier (the `pythscribe[<lib>]` extra): `>=<first lo>.0`, `<<last below>`,
    and `!=<m>.*` for each minor between two ranges -- every minor up to the next range within one major, and the first
    excluded minor of a major the next range leaves (pandas 2.3 is the last 2.x; the gate refuses any later 2.x anyway)."""
    rs = supported_ranges(lib)
    parts = [f">={rs[0][0][0]}.{rs[0][0][1]}.0"]
    for (_, below), (lo, _) in zip(rs, rs[1:]):
        last = lo[1] if below[0] == lo[0] else below[1] + 1
        parts += [f"!={below[0]}.{m}.*" for m in range(below[1], last)]
    if rs[-1][1] is not None:
        parts.append(f"<{rs[-1][1][0]}.{rs[-1][1][1]}")
    return ",".join(parts)


# RELPREP1 (REVIEW.md "Coverage policy": an unsupported host library version is ROUTED, never a raise from deep
# inside; owner 2026-11-03: pandas 3.1 is not supported): the version gate's refusal is a COMPILE-phase reason of
# THE fallback authority (`offer_fallback`) on every entry. `fallback="python"` (the default) computes exactly
# engine="python"'s result with a `WasmEngineFallbackWarning` naming the reason and both versions; `fallback="raise"`
# raises the refusal itself (`DataEngineVersionError`). The supported range is declared ONCE more, where the data
# engine's requirement is declared: pyproject.toml's `pandas` / `polars` extras (pinned to these constants by
# tests/pythscribe/data_engine/test_relprep1_version_route.py).
VERSION_REASONS = frozenset({"unsupported-pandas-version", "unsupported-polars-version", "unsupported-pyarrow-version"})
_WHY = {"pandas": "the engine's observation contract is pinned on pandas 2.2.x and 3.0.x",
        "polars": "the engine reads polars through its PyCapsule export (polars >= 1.20)",
        "pyarrow": "the engine reads a pyarrow-backed pandas column through its Arrow C stream "
                   "(`ChunkedArray.__arrow_c_stream__`, pyarrow >= 16.0)"}


def version_refusal(lib: str, installed: str) -> BaseException | None:
    """The version gate's verdict for `lib` ("pandas" / "polars" / "pyarrow") at `installed`: None inside one of the supported
    ranges (`supported_ranges`), else the `DataEngineVersionError` (with its `reason`) naming the installed version and
    the supported set."""
    from ..runtime import status as _status

    v = _ver(installed)
    ranges = supported_ranges(lib)
    if _status._fault() == "pandas_floor_unsupported" and lib == "pandas":
        ranges = ranges[1:]  # mutant (the floor leg's control): the pandas 2.2 range dropped -- the floor all routed
    if any(lo <= v and (below is None or v < below) for lo, below in ranges):
        return None
    reason = f"unsupported-{lib}-version"
    supported = supported_text(lib)
    how = (f"`pip install \"{lib}{pip_spec(lib)}\"`" if lib == "pyarrow" else
           f"the declared range (`pip install \"pythscribe[{lib}]\"`, i.e. `{lib}{pip_spec(lib)}`)")
    e = _errors().DataEngineVersionError(
        f"engine=wasm: {reason} {installed}; supported {supported}: {lib} {installed} is installed and "
        f"{_WHY[lib]}. Install {how} to run compiled")
    e.reason = reason
    e.installed, e.supported = str(installed), supported
    return e


def check_pandas_version(pd: Any) -> None:
    e = version_refusal("pandas", pd.__version__)
    if e is not None:
        raise e


def check_polars_version(pl: Any) -> None:
    e = version_refusal("polars", pl.__version__)
    if e is not None:
        raise e


def _route_version(udf: "WasmUdf", entry: str, lib: Any, inexact: str | None = None) -> bool:
    """RELPREP1: the entry `entry`'s version gate, ROUTED through THE authority. True: the installed `lib` is outside
    the supported range and the authority admitted the fallback (warned, counted); the caller runs its
    FALLBACK_ORACLE row. False: the version is supported. Otherwise the refusal raises (`fallback="raise"`, or a
    fallback that cannot be made exact)."""
    _status = _st()

    fault = _status._fault()
    if fault == "version_gate_ignored":  # mutant: the gate is not read (the engine runs on an unsupported version)
        return False
    name = lib.__name__.split(".")[0]
    e = version_refusal(name, lib.__version__)
    if e is None and name == "pandas" and fault != "pyarrow_gate_ignored":  # (mutant: pyarrow's row not read)
        pa = sys.modules.get("pyarrow")  # loaded by pandas when installed; never imported here
        if getattr(pa, "__version__", None):
            e = version_refusal("pyarrow", pa.__version__)
    if e is None:
        return False
    if fault == "version_refusal_not_routed":  # mutant (the pre-RELPREP1 engine): the version refusal always raises
        raise e
    if offer_fallback(udf, e, entry, COMPILE, inexact=inexact):
        return True
    raise e


# --------------------------------------------------------------------------------- the compile unit
def _first_line(node: ast.AST) -> int:
    decs = getattr(node, "decorator_list", [])
    return min([d.lineno for d in decs] + [node.lineno])


_WRAPPER_CODE: list = []


def _wrapper_code() -> Any:
    if not _WRAPPER_CODE:
        from .. import decorators as _dec

        _WRAPPER_CODE.append(next((c for c in _dec._apply.__code__.co_consts
                                   if hasattr(c, "co_code") and c.co_name == "wrapper"), None))
    return _WRAPPER_CODE[0]


def _inner(state: tuple) -> tuple | None:
    """`_kernel_validity.observe`'s inner map: (the `@wasm` binding, its raw function) when the observed function IS
    the decorator's own wrapper of that binding -- it runs the decorator's wrapper code (the OBSERVED code) and the
    binding is held in one of its OBSERVED closure cells -- else None. A `__pythscribe__` attribute set on any other
    object (a plain function, another kernel's wrapper) is not a binding: the call runs that object, so the engine
    must compile it. Read from the function's own `__dict__` (no attribute hook runs)."""
    f, code = state[0], state[1]
    if code is not _wrapper_code():
        return None
    binding = f.__dict__.get("__pythscribe__")
    if binding is None or type(binding) is not _errors().WasmBinding:
        return None
    if not any(c is binding for c in _kv.cells_of(state)):
        return None
    return binding, binding.python_fn


def _binding_of(fn: Any) -> Any:
    """THE `@wasm` binding of `fn`, or None (`_inner` on one observation of `fn`)."""
    return _kv.inner_of(_observe(fn))[0]


def _binding_source(binding: Any, raw_state: tuple) -> tuple[str, str]:
    """A `@wasm` binding's `kernel_source`, while the OBSERVED raw function is the one (code, defaults, closure) that
    text was located from (`WasmBinding.kernel_obs`)."""
    if not _kv.same(binding.kernel_obs or (), raw_state):
        raise _refuse(f"engine=wasm: the code of `{binding.name}` was replaced after it was decorated (or its defaults "
                      "or closure); its kernel text is not the live function, so it is refused rather than compiled "
                      "stale", "source-stale")
    return binding.name, binding.kernel_source


def _observed_code(fn: Any, obs: tuple) -> Any:
    """The code a text is located from and bound to: the OBSERVATION's (never a second read of `fn`)."""
    if _status_fault() == "source_reread_live":  # control: the live function read again
        return fn.__code__
    return _kv.code_of(obs)


def bound_source(fn: Callable, obs: tuple | None = None, store: Any = None, *,
                 decorated: bool = False) -> tuple[str, str]:
    """(name, source) of the kernel the engine compiles for `fn` as OBSERVED in `obs` (default: observed now)
    (R-A1-9): a `@wasm` binding's statically-checked `kernel_source`, or an undecorated `def`'s own text read from the
    file (or the `linecache`-registered notebook cell) and BOUND to the observed code (`_locate`: the text, compiled
    in a unit CPython can have compiled it in, must give that code object; a stale or edited text is `source-stale`,
    r17). Lambdas, closures, sourceless functions and anything that is not a function object (an object exposing
    some function's `__code__` is not that function) are compile refusals. `store` (a record's `_Derived`) keeps the
    ONE located text of the observation, which `kind_source` shares.

    `decorated=True` (the remote-worker transport, `remote.py`: an entry DECORATOR such as `@flink.udf(...)` hands
    the engine the raw function it decorates): a decorated `def` is bound too. The bind proves the text compiles to
    the observed code object, which a decorator cannot change; what a decorator does change is the module binding of
    the def's NAME (`Python/symtable.c`: the name belongs to the enclosing scope), so a decorated body that names
    itself is refused (`kernel-not-compilable`)."""
    name, source, _parts = bound_unit(fn, obs, store, decorated=decorated)
    return name, source


def bound_unit(fn: Callable, obs: tuple | None = None, store: Any = None, *,
               decorated: bool = False) -> tuple[str, str, tuple]:
    """`bound_source`, with the unit's PARTS: one `(function, its own def text)` pair per function the unit compiles
    (the kernel first, then each helper as observed), from which each function's binding obligations are proved
    against its OWN namespaces (`Record.bindings`). A `@wasm` binding's unit is its `kernel_source` alone: no parts
    (its lane proves `kernel_inv` on its raw function). `store`, `decorated`: as `bound_source`'s (the kernel's text is
    the record's one located text)."""
    obs = obs if obs is not None else _observe(fn)
    binding, raw = _kv.inner_of(obs)
    if binding is not None and binding.kernel_source:
        return _binding_source(binding, raw) + ((),)
    if len(obs) < 2:
        raise _refuse(f"engine=wasm: {object.__repr__(fn)} is not a Python function", "kernel-not-compilable")
    code = _observed_code(fn, obs)
    name = code.co_name
    if name == "<lambda>":
        raise _refuse("engine=wasm: a lambda has no return annotation, which a K1 kernel needs to type its output "
                      "column; write `def f(x) -> float: ...` (lambdas need return-lane inference: later)",
                      "kernel-not-compilable")
    if code.co_freevars:
        raise _refuse(f"engine=wasm: `{name}` closes over {list(code.co_freevars)}; a kernel's free variables are not "
                      "part of the compile unit (a stale value would be baked in)", "kernel-not-compilable")
    name, text = _located(obs[0], code, store, compile_unit=True, decorated=decorated).text(compile_unit=True,
                                                                                           decorated=decorated)
    helpers = _unit_helpers(obs, name, text)
    return name, "".join(h + "\n\n" for _, h in helpers) + text, ((obs[0], text),) + tuple(helpers)


def _source_globals(text: str) -> list:
    """The names the def `text` reads as globals (CPython's own symbol table), sorted: the unit's HELPER discovery
    only (which module-level functions `bound_unit` compiles with the kernel). The binding inventory is never computed
    here (#634: it is the compiler's, `_binding_proof.parse_inventory`); a name this misses is a helper not compiled,
    which the compiler then refuses as an unknown name."""
    import _symtable

    out: set = set()
    _global_reads(_symtable, _symtable.symtable(text, "<unit>", "exec"), out)
    return sorted(out)


def _global_reads(st, table, out: set) -> None:
    """The names every function / lambda / comprehension / class scope under `table` reads as globals (`st`: the
    `_symtable` module, `Python/symtable.c`); annotation scopes are skipped (CPython 3.14 never evaluates an annotation
    when the function runs)."""
    shift, mask = st.SCOPE_OFF, st.SCOPE_MASK
    scopes = (st.GLOBAL_IMPLICIT, st.GLOBAL_EXPLICIT)
    # an annotation scope exists from CPython 3.12 (`Python/symtable.c`: `AnnotationBlock`); before it `_symtable` has
    # no such block type (an annotation is evaluated where the `def` runs, in the enclosing scope), so nothing is skipped
    annotation = getattr(st, "TYPE_ANNOTATION", None) if _status_fault() != "symtable_annotation_required" else \
        st.TYPE_ANNOTATION  # (mutant: the 3.12+ constant read unconditionally)
    for child in table.children:
        if annotation is not None and child.type == annotation:
            continue
        if child.type in (st.TYPE_FUNCTION, st.TYPE_CLASS):  # (a class body inside runs on a call too)
            for n, flags in child.symbols.items():
                if (flags >> shift) & mask in scopes and flags & st.USE:
                    out.add(n)
        _global_reads(st, child, out)


def _unit_helpers(obs: tuple, name: str, text: str) -> list:
    """e5rows M2: `(function, text)` of each module-level function the kernel's unit calls, each text BOUND to its
    observed code by THE source-location authority (`_located`, as the kernel's), in discovery order.

    A name the unit's texts read is resolved through the OBSERVATION only (`_kernel_validity.resolution_of`: its
    binding in the kernel's globals when the call was observed). The unit compiles `def n` for a name `n` it calls, and
    WASM's call of `n` reaches that def; CPython's reaches whatever `n` is bound to at the call (`LOAD_GLOBAL`). So
    every call edge -- recursion back to the kernel included -- is checked against the resolution (review r1 N2): a
    name the unit already compiles (the kernel's own name, or a helper reached earlier) must resolve to EXACTLY the
    function compiled for it (`is`), else the unit is refused (`kernel-not-compilable`, naming the edge; by default
    CPython then runs, giving its value or its TypeError / NameError). A name resolving to an exact Python function
    becomes a helper; a name the G-A1 gate governs (a builtin or `math` obligation) never does. A helper the unit
    cannot carry exactly -- another module's function, a lambda, a closure, defaults, a decorated or nested def, a
    function bound under another name -- is a loud compile refusal naming it. Any other binding is not compiled (the
    compiler refuses the unknown name)."""
    from .. import _binding_proof as _bp

    f = obs[0]
    res, states = _kv.resolution_of(obs), _kv.helpers_of(obs)
    if _status_fault() == "helper_obs_dropped":  # control: the helpers read LIVE (the observation holds none)
        part = (_kv.HELPERS,) + _kv._helper_part(f, _kv.code_of(obs))[1:]
        res, states = _kv.resolution_of(part), _kv.helpers_of(part)
    compiled = {name: f}
    out, todo = [], [text]
    while todo:
        for n in _source_globals(todo.pop(0)):
            if _bp.obligation(n) is not None:
                continue
            v = res.get(n, _kv.MISS)
            if n not in res and _status_fault() == "helper_resolution_dropped":  # (control: read live, as round 1)
                v = f.__globals__.get(n, _kv.MISS)
            if n in compiled:
                if v is not compiled[n] and _status_fault() != "helper_edge_unchecked":  # (control: by name, as r1)
                    now = ("unbound" if v is _kv.MISS else f"bound to {object.__repr__(v)}")
                    raise _refuse(f"engine=wasm: `{name}`'s compile unit calls `{n}` as the function compiled under "
                                  f"that name, but the module's `{n}` is {now} (CPython calls what the name is bound "
                                  "to at the call); refused rather than compiling a call to another function",
                                  "kernel-not-compilable")
                continue
            if type(v) is not _kv.FUNCTION:
                continue
            st = next((s for s in states if s[0] is v), None)
            if st is None:  # the kernel itself under another name (the observation keeps its state at the front)
                st = obs[:5 + obs[4]]
            h, code = st[0], st[1]
            why = None
            if h.__globals__ is not f.__globals__:
                why = f"is defined in another module ({h.__module__!r}); only a function of the kernel's own module is compiled with it"
            elif code.co_name == "<lambda>":
                why = "is a lambda; write it as a `def`"
            elif code.co_name != n:
                why = f"is the function `{code.co_name}` bound under another name"
            elif code.co_qualname != code.co_name:
                why = f"is not a module-level def (`{code.co_qualname}`)"
            elif code.co_freevars:
                why = f"closes over {list(code.co_freevars)}"
            elif st[2] is not None or st[3] is not None:
                why = "has default argument values (not part of the compile unit)"
            if why is not None:
                raise _refuse(f"engine=wasm: `{name}` calls `{n}`, which {why}; a helper is compiled into the kernel's "
                              "unit only as a plain module-level def of the kernel's module", "kernel-not-compilable")
            if _status_fault() == "helper_unbound":  # control: the helper's text read without the bind
                import inspect

                htext = textwrap.dedent(inspect.getsource(h))
            else:
                htext = _located(h, code, compile_unit=True).text(compile_unit=True)[1]
            compiled[n] = h
            out.append((h, htext))
            todo.append(htext)
    return out


# the def-form name a located lambda is projected under (a plain identifier: the projection CLI names a function)
LAMBDA_KIND_NAME = "_lambda"


def kind_source(fn: Callable, obs: tuple | None = None, store: Any = None) -> tuple[str, str]:
    """(name, source) the kernel's KIND (K1 element / K2 row, D-M4-8) is read from (review fold S1), for `fn` as
    OBSERVED in `obs`. The kind needs only the projection (no return lane), so it reads the located text BOUND to the
    observed code (R-A1-9) without the compile unit's own refusals (IC-3b's return annotation, free variables, a
    decorator): a `@wasm` binding's `kernel_source`, a `def`'s bound text, or a LAMBDA located by `co_firstlineno` +
    its `co_positions()` columns and written in def form (`def _lambda(<params>): return <body>`). A text that cannot
    be located or bound raises its refusal; the caller (`WasmUdf.kernel_kind`) then calls the kind UNDETERMINED
    (fail-closed). `store`: as `bound_source` (the same one located text)."""
    obs = obs if obs is not None else _observe(fn)
    binding, raw = _kv.inner_of(obs)
    if binding is not None and binding.kernel_source:
        return _binding_source(binding, raw)
    if len(obs) < 2:
        raise _refuse(f"engine=wasm: {object.__repr__(fn)} is not a Python function", "kernel-not-compilable")
    return _located(obs[0], _observed_code(fn, obs), store).text(compile_unit=False)


def located_text(fn: Callable) -> tuple[str, str]:
    """(name, source) of `fn`'s own text as the engine locates and binds it (`kind_source` on one observation now):
    the text every reader of a kernel's source takes (the binding proof's inventory included), never a second
    locator."""
    return kind_source(fn)


# ---- THE source-location authority (#618): one read of the text, one bind to the observed code
# The `__future__` features a code object records (`Python/compile.c:compute_code_flags` ORs `cf_flags & PyCF_MASK`
# into `co_flags`; `Include/cpython/compile.h:PyCF_MASK` is exactly these `compiler_flag`s).
_FUTURE_MASK = functools.reduce(lambda a, f: a | getattr(__import__("__future__"), f).compiler_flag,
                                __import__("__future__").all_feature_names, 0)


class _Located:
    """The answer of `_locate` for one observed code object: the kernel's (name, text) and whether its def carries a
    decorator, or the refusal the location or the bind raised. Kept per record (`_Derived.located`), so the compile
    unit, the kind, the binding proof's inventory and the pickle all take ONE read of the text. A refusal is kept as
    its (message, reason) and raised afresh on each ask. Every answer keeps an immutable snapshot of the `lines` it
    judged (a tuple, never `linecache`'s own list, which can be changed in place), because a consumer may refuse a
    located text too (`refusal`): `_located` keeps an answer a consumer refuses only while those lines stand."""

    __slots__ = ("name", "source", "decorated", "failure", "self_named", "lines")

    def __init__(self, name: str, source: str | None = None, decorated: bool = False,
                 failure: tuple[str, str] | None = None, self_named: bool = False):
        self.name, self.source, self.decorated, self.failure = name, source, decorated, failure
        self.self_named = self_named  # the def's body names the def's own name (read from the same node)
        self.lines = None  # the snapshot (a tuple) of the `linecache.getlines` answer it judged (`_locate`)

    def refusal(self, *, compile_unit: bool, decorated: bool = False) -> tuple[str, str] | None:
        """The (message, reason) this answer is refused with for its consumer, or None: `compile_unit` adds the
        compile unit's own refusal (a decorator other than the literal `@wasm`; with `decorated` -- an entry
        decorator's raw function -- a decorated body that names itself), in this order: a text that cannot be located
        first, then the decorator, then the bind. Every one of them is a judgement of the text (`lines`)."""
        if self.failure is not None and self.source is None:  # the text could not be located
            return self.failure
        if compile_unit and self.decorated and decorated:
            if self.self_named:
                return (f"engine=wasm: the decorated `{self.name}` names itself in its body, where `{self.name}` is "
                        "the decorator's result (the module binding), not the kernel", "kernel-not-compilable")
        elif compile_unit and self.decorated:
            return (f"engine=wasm: `{self.name}` carries a decorator other than a literal `@wasm`; the engine "
                    "compiles an undecorated def or a `@wasm` kernel", "kernel-not-compilable")
        return self.failure  # located, but not bound to the observed code (or None: bound)

    def text(self, *, compile_unit: bool, decorated: bool = False) -> tuple[str, str]:
        """(name, source), or the `refusal` for this consumer raised."""
        why = self.refusal(compile_unit=compile_unit, decorated=decorated)
        if why is not None:
            raise _refuse(*why)
        return self.name, self.source


def _located(fn: Callable, code: Any, store: Any = None, *, compile_unit: bool = False, decorated: bool = False,
             held: bool = False) -> _Located:
    """`_locate(fn, code)`, kept in `store` (a record's `_Derived`), as asked by ONE consumer (`compile_unit`,
    `decorated`: `_Located.refusal`'s). An answer the consumer ACCEPTS is a binding (its text compiled to the observed
    code, which the record is keyed on) and is reused for the life of the observation. An answer the consumer REFUSES
    -- the location's own refusal or the consumer's (a decorator), and any refusal a caller keeps derived from it
    (`held`: `_refusal_holds`) -- is a function of the code and of the lines `linecache.getlines` returned, and nothing
    else, so it is kept only while those lines stand: each use reads them again (as `Lib/inspect.py:findsource` and
    `Lib/traceback.py` read `linecache` on every ask, and `Lib/linecache.py:getlines` keeps no failed read), compares
    them with the answer's immutable snapshot, and locates afresh, from that one read, when they differ (a text
    restored, repaired in place, registered, made parsable again or undecorated binds; a text changed to another
    failure reports it)."""
    if store is None:
        return _locate(fn, code)
    hit, lines = store.located, None
    fault = _status_fault()
    if hit is not None and hit[0] is code and fault != "located_reread":  # (control: every reader reads again)
        loc = hit[1]
        if fault == "located_consumer_refusal_kept":  # control: a located success kept whatever its consumer refuses
            refused = loc.failure is not None
        else:
            refused = held or loc.refusal(compile_unit=compile_unit, decorated=decorated) is not None
        if not refused or fault == "located_refusal_kept":  # (control: a refusal kept for good)
            return loc
        lines = _snapshot(linecache.getlines(code.co_filename, fn.__globals__))
        if lines == loc.lines or fault == "located_refusal_unread":  # (control: the lines read, never compared)
            return loc
    store.located = (code, _locate(fn, code, lines))
    return store.located[1]


def _snapshot(lines: list) -> tuple | list:
    """The immutable copy of a `linecache.getlines` answer an answer is judged on (the list itself is the cache
    entry's, `Lib/linecache.py:getlines`, and may be changed in place)."""
    if _status_fault() == "located_lines_by_reference":  # control: linecache's own (mutable) list kept
        return lines
    return tuple(lines)


def _locate(fn: Callable, code: Any, lines: Any = None) -> _Located:
    """THE located text of the function whose observed code is `code`, BOUND to it (R-A1-9, r17, #618). One
    `linecache.getlines` (a file, or the cell an interactive shell registered: `IPython/core/compilerop.py:
    CachingCompiler.cache`), or the snapshot the caller has just read; the function is the def (or lambda) whose
    first line, decorators included, is `co_firstlineno` (`Lib/inspect.py:findsource`); the bind (`_bind`) requires
    the text to compile to that code. Every answer records the snapshot of the lines it judged (`_located`)."""
    if lines is None:
        lines = _snapshot(linecache.getlines(code.co_filename, fn.__globals__))
    loc = _locate_in(lines, code)
    loc.lines = lines
    return loc


def _locate_in(lines: Any, code: Any) -> _Located:
    """`_locate` on the lines read."""
    name = code.co_name
    lam = name == "<lambda>"
    kname = LAMBDA_KIND_NAME if lam else name
    where = f"the lambda at line {code.co_firstlineno} of {code.co_filename!r}" if lam else None
    if not lines:
        return _Located(kname, failure=(
            f"engine=wasm: the source of {where} is unavailable; the engine reads kernels from source" if lam else
            f"engine=wasm: the source of `{name}` is unavailable ({code.co_filename!r}); the engine compiles from "
            "source", "kernel-not-compilable"))
    src = "".join(lines)
    try:
        tree = ast.parse(src, code.co_filename)
    except SyntaxError:
        tree = None
    if tree is None:
        return _Located(kname, failure=(
            f"engine=wasm: {where}: its source file does not compile as it stands" if lam else
            f"engine=wasm: `{name}`: its source file does not parse as it stands", "source-stale"))
    if lam:
        return _locate_lambda(src, tree, code, where)
    node = next((n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and n.name == name and _first_line(n) == code.co_firstlineno), None)
    if node is None:
        return _Located(name, failure=(f"engine=wasm: no `def {name}` starts at line {code.co_firstlineno} of "
                                       f"{code.co_filename!r} (the file changed since it was imported)",
                                       "source-stale"))
    seg = textwrap.dedent(ast.get_source_segment(src, node) or "")
    seg = seg + ("" if seg.endswith("\n") else "\n")
    decorated = bool(node.decorator_list)
    named = decorated and any(isinstance(n, ast.Name) and n.id == name for st in node.body for n in ast.walk(st))
    try:
        compile(seg, code.co_filename, "exec", dont_inherit=True)
        alone = True
    except SyntaxError:
        alone = False
    if not alone:
        return _Located(name, seg, decorated, (f"engine=wasm: `{name}`: the located text does not compile",
                                               "source-stale"), named)
    hit, compiled = _bind(src, tree, code, lambda whole: _find_code(whole, name, code.co_firstlineno),
                          lambda c: _same_code(c, code))
    if hit is None:
        return _Located(name, seg, decorated, (
            f"engine=wasm: the text of `{name}` in {code.co_filename!r} is not the live function (edited since "
            "import?); refused rather than compiling a stale kernel" if compiled else
            f"engine=wasm: `{name}`: the located text does not compile", "source-stale"), named)
    return _Located(name, seg, decorated, self_named=named)


def _units(src: str, tree: ast.Module, line: int) -> list:
    """The compile units CPython can have compiled a function whose first line is `line` in: the whole text as ONE
    module (a file: `Lib/importlib/_bootstrap_external.py:SourceLoader.source_to_code`, `runpy`, `exec`), and the
    top-level statement holding that line ALONE (an interactive shell compiles a cell statement by statement:
    `IPython/core/interactiveshell.py:run_ast_nodes`, `Module([node], [])` -- its `single` mode, `Interactive([node])`,
    differs only at the top level, `Python/compile.c` `IS_INTERACTIVE_TOP_LEVEL` is false in a nested scope, so a
    function's code is the same). The unit decides a function's bytecode through the module's symbol table:
    `Python/codegen.c:maybe_optimize_method_call` skips the method-call form when `is_import_originated` (the
    receiver is a top-scope name an `import` binds, `Python/symtable.c:symtable_visit_alias` `DEF_IMPORT`)."""
    units: list = [src]
    # control: main's bind (the whole text, one unit); e5rows M3's `bind_whole_unit_only` is the same cut
    if _status_fault() in ("bind_whole_text_only", "bind_whole_unit_only"):
        return units
    stmt = next((n for n in tree.body if _first_line(n) <= line <= (n.end_lineno or n.lineno)), None)
    if stmt is not None and len(tree.body) > 1:
        units.append(ast.Module([stmt], []))
    return units


def _bind(src: str, tree: ast.Module, code: Any, find: Callable, same: Callable) -> tuple[Any, bool]:
    """(the code object compiled from the located text that IS the live `code`, or None; whether any unit compiled).
    Each unit of `_units` is compiled as CPython compiled the live code: with the `__future__` features the code
    records (`co_flags & PyCF_MASK`, `compute_code_flags`; an interactive shell keeps an earlier cell's future import
    in its compiler flags, `CachingCompiler.flags`) and nothing inherited from this module (`dont_inherit=True`). The
    comparison stays exact (`same`): the unit changes only the method-call form and the future features, so a def
    whose own text changed gives other code in every unit and stays refused."""
    if _status_fault() == "bind_skipped":  # control: the stale refusal removed (any located text admitted)
        return code, True
    flags = 0 if _status_fault() == "bind_future_flags_ignored" else code.co_flags & _FUTURE_MASK  # (control: M2)
    compiled = False
    for unit in _units(src, tree, code.co_firstlineno):
        try:
            whole = compile(unit, code.co_filename, "exec", flags=flags, dont_inherit=True)
        except SyntaxError:
            continue
        compiled = True
        hit = find(whole)
        if hit is not None and same(hit):
            return hit, True
    return None, compiled


def _refusal_holds(fn: Callable, obs: tuple, store: Any, loc: Any) -> bool:
    """Is a binding refusal, made while `store`'s located entry was `loc`, still the answer for the observation
    `obs`? A refusal made with no located text (`loc` None: not a function, a lambda, a closure -- decided by the
    observation alone) holds for the record's life; one made under a located entry -- the location's refusal or a
    consumer's refusal of a located text (a decorated body naming itself) -- holds while `_located` still gives that
    entry, re-checked as a refusal (`held`: its lines re-read and compared). For a consumer that keeps a refusal
    derived from the text (the remote transport's driver bundle and worker binding)."""
    if loc is None or len(obs) < 2:
        return True
    return _located(obs[0], _observed_code(fn, obs), store, held=True) is loc


def _text_refused(store: Any) -> bool:
    """Does the record's located entry (`_Derived.located`) hold a refusal of the text?"""
    hit = store.located
    return (hit is not None and hit[1].failure is not None
            and _status_fault() != "kind_refusal_remembered")  # (control: the kind memo keeps it for good)


def _code_objects(co: Any):
    for c in co.co_consts:
        if hasattr(c, "co_code"):
            yield c
            yield from _code_objects(c)


def _locate_lambda(src: str, tree: ast.Module, code: Any, where: str) -> _Located:
    """R-A1-9 for a lambda: the text (one unit of `_bind`) must compile to a code object equal to the live one AT THE
    SAME POSITIONS (line + columns of every instruction); the lambda node is then the innermost `lambda` on that line
    whose span holds those positions, written in def form. Anything else -- no positions, an edited text, an
    ambiguous location -- is refused ("use a def")."""
    positions = getattr(code, "co_positions", None)
    if positions is None:  # pragma: no cover - CPython < 3.11 (no columns): never guess between lambdas
        return _Located(LAMBDA_KIND_NAME, failure=(f"engine=wasm: {where} cannot be located without instruction "
                                                   "columns; use a def", "kernel-not-compilable"))
    pos = list(positions())

    def find(whole: Any) -> Any:
        hits = [c for c in _code_objects(whole) if c.co_name == "<lambda>" and c.co_firstlineno == code.co_firstlineno
                and list(c.co_positions()) == pos and _same_code(c, code)]
        return hits[0] if len(hits) == 1 else None

    hit, compiled = _bind(src, tree, code, find, lambda c: True)
    if hit is None:
        return _Located(LAMBDA_KIND_NAME, failure=(
            f"engine=wasm: the text of {where} is not the live lambda (edited since import, or not uniquely "
            "located); use a def" if compiled else
            f"engine=wasm: {where}: its source file does not compile as it stands", "source-stale"))
    # every instruction's (line, col) span but the prologue's: MAKE_CELL / COPY_FREE_VARS carry no position, and
    # RESUME sits at (first line, column 0), where no part of a lambda's body can start (`lambda` precedes it)
    fl = code.co_firstlineno
    spots = [(p[0], p[2], p[1], p[3]) for p in pos if None not in p and tuple(p) != (fl, fl, 0, 0)]

    def holds(n: ast.Lambda) -> bool:
        lo, hi = (n.body.lineno, n.body.col_offset), (n.end_lineno, n.end_col_offset)
        return all(lo <= (l0, c0) and (l1, c1) <= hi for l0, c0, l1, c1 in spots)

    nodes = [n for n in ast.walk(tree) if isinstance(n, ast.Lambda) and n.lineno == code.co_firstlineno and holds(n)]
    if not spots or not nodes:
        return _Located(LAMBDA_KIND_NAME, failure=(f"engine=wasm: {where} cannot be located in its source; use a def",
                                                   "kernel-not-compilable"))
    node = min(nodes, key=lambda n: ((n.end_lineno or 0) - n.lineno, (n.end_col_offset or 0) - n.col_offset))
    inner = [n for n in nodes if n is not node and holds(n)]
    if any(((m.end_lineno or 0) - m.lineno, (m.end_col_offset or 0) - m.col_offset)
           == ((node.end_lineno or 0) - node.lineno, (node.end_col_offset or 0) - node.col_offset) for m in inner):
        return _Located(LAMBDA_KIND_NAME, failure=(f"engine=wasm: {where} is ambiguous in its source; use a def",
                                                   "kernel-not-compilable"))
    return _Located(LAMBDA_KIND_NAME,
                    f"def {LAMBDA_KIND_NAME}({ast.unparse(node.args)}):\n    return {ast.unparse(node.body)}\n")


def _find_code(co: Any, name: str, line: int) -> Any:
    if co is None:
        return None
    for c in co.co_consts:
        if hasattr(c, "co_code"):
            if c.co_name == name and c.co_firstlineno == line:
                return c
            hit = _find_code(c, name, line)
            if hit is not None:
                return hit
    return None


def _same_code(a: Any, b: Any) -> bool:
    if (a.co_code, a.co_names, a.co_varnames, a.co_argcount, a.co_freevars) != (
            b.co_code, b.co_names, b.co_varnames, b.co_argcount, b.co_freevars):
        return False
    ca = [c for c in a.co_consts if not hasattr(c, "co_code")]
    cb = [c for c in b.co_consts if not hasattr(c, "co_code")]
    if [(type(x), repr(x)) for x in ca] != [(type(x), repr(x)) for x in cb]:
        return False
    na = [c for c in a.co_consts if hasattr(c, "co_code")]
    nb = [c for c in b.co_consts if hasattr(c, "co_code")]
    return len(na) == len(nb) and all(_same_code(x, y) for x, y in zip(na, nb))


# ------------------------------------------------------------------------------------- the compiler
_PYTHS_ID: dict = {}
# E3: `find_pyths` validates the compiler it finds (a bundled binary is read whole and inspected; a PATH
# candidate is run with `--version`), which a refused kernel paid on EVERY call. Its answer is remembered with the
# list of every location it CONSULTED to reach it, in its own order (`_discovery_probes`: the `PYTHSCRIBE_PYTHS`
# path; else the bundled binaries, the dev build, then each PATH entry up to the answer), each with its stat, and the
# environment it read (`PYTHSCRIBE_PYTHS`, `PATH`, `PATHEXT`). Every call re-checks exactly those: a changed variable,
# a compiler replaced in place, a retargeted symlink, a binary appearing where `find_pyths` would look first (an
# earlier PATH entry included) is found again on THAT call -- as far as a stat signature can see it (`_sig`). Beyond
# that the compiler is fixed for the life of the process (the module docstring): a process that replaces the `pyths`
# binary must restart.
_DISCOVERY: list = [None]  # (environment read, the answer, its stat signature, the probes, the identity-memo key)
_ENV_KEYS: dict = {}


def _env_raw(name: str) -> Any:
    """`os.environ[name]` as stored, or None: `os._Environ`'s own mapping read without the decode (`Lib/os.py`
    `_Environ.__getitem__` is `self._data[self.encodekey(key)]`, then `decodevalue`); compared, never used as text."""
    env = os.environ
    data = getattr(env, "_data", None)
    if type(data) is not dict:  # pragma: no cover - not CPython's os.environ
        return env.get(name)
    k = _ENV_KEYS.get(name)
    if k is None:
        k = _ENV_KEYS[name] = env.encodekey(name)
    return data.get(k)


def _sig(p: str) -> tuple | None:
    """What `find_pyths` decides a location from, as `stat` reports it: which file (device, inode), its contents
    (size, mtime), and whether `execve` accepts it (the mode bits). On POSIX `st_ctime` is the inode-change time
    (`chmod` / `chown` / a link change / a write move it, and no program can set it back;
    `Modules/posixmodule.c:_pystat_fromstructstat`); on Windows it is the file's CREATION time
    (`Modules/posixmodule.c:win32_xstat`), so an in-place rewrite that keeps the size and mtime keeps the whole
    signature there (the compiler is fixed for the process: the module docstring)."""
    try:
        st = os.stat(p)
    except (OSError, ValueError):
        return None
    if _status_fault() == "discovery_sig_no_mode":  # control: the signature without the mode / ctime
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_mode)


def _discovery_inputs() -> tuple:
    return (_env_raw(_build_mod().PYTHS_ENV), _env_raw("PATH"), _env_raw("PATHEXT") if os.name == "nt" else None)


def _discovery_probes(found: Path) -> tuple:
    """Every location `build.find_pyths` consults before (and at) its answer `found`, in its order, with its stat
    signature: the env path (`PYTHSCRIBE_PYTHS`, stat through a symlink); else each bundled binary name, each dev-build
    name, and each `<PATH entry>/pyths<ext>` (absolute entries, `_path_candidates`' order), up to the answer."""
    from ..build import PYTHS_ENV, _BINARY_NAMES, _BUNDLED_DIR, _REPO_ROOT

    env = os.environ.get(PYTHS_ENV)
    if env:
        return ((env, _sig(env)),)
    probes = []
    want = os.path.normcase(os.path.normpath(str(found)))

    def hit(p: Path) -> bool:
        try:
            return os.path.normcase(os.path.normpath(str(p.resolve()))) == want
        except OSError:
            return False

    for d in (_BUNDLED_DIR, _REPO_ROOT / "target" / "release"):
        for n in _BINARY_NAMES:
            p = d / n
            probes.append((str(p), _sig(str(p))))
            if p.is_file():  # `find_pyths` answers with (or fails on) the first that exists here
                return tuple(probes)
    exts = [""]
    if os.name == "nt":
        exts = [e.lower() for e in os.environ.get("PATHEXT", ".EXE;.BAT;.CMD").split(os.pathsep) if e] + [""]
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d or not os.path.isabs(d):
            continue
        for ext in exts:
            p = Path(d) / f"pyths{ext}"
            probes.append((str(p), _sig(str(p))))
            if p.is_file() and hit(p):
                return tuple(probes)
    return tuple(probes)  # pragma: no cover - `found` came from one of these


def _discovery_locations() -> list:
    """Every location `build.find_pyths` MAY consult under the current environment, in its order, not cut at an
    answer: the `PYTHSCRIBE_PYTHS` path; else every bundled name, every dev-build name and every
    `<absolute PATH entry>/pyths<ext>`. (`_discovery_probes` is the prefix of this list up to the answer.)"""
    from ..build import PYTHS_ENV, _BINARY_NAMES, _BUNDLED_DIR, _REPO_ROOT

    env = os.environ.get(PYTHS_ENV)
    if env:
        return [env]
    locs = [str(d / n) for d in (_BUNDLED_DIR, _REPO_ROOT / "target" / "release") for n in _BINARY_NAMES]
    exts = [""]
    if os.name == "nt":
        exts = [e.lower() for e in os.environ.get("PATHEXT", ".EXE;.BAT;.CMD").split(os.pathsep) if e] + [""]
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if d and os.path.isabs(d):
            locs.extend(str(Path(d) / f"pyths{ext}") for ext in exts)
    return locs


_UNSEEN = object()
_DISCOVERY_ATTEMPTS = 3


def _find_compiler(find: Callable) -> tuple[Path, tuple, tuple]:
    """(the compiler `find()` resolves to, its stat signature, the identity-memo key), `find` asked again only when
    the environment it reads or any location it consulted changed.

    #636: the memo is published only with the observations that JUSTIFY its answer. Every location `find()` may
    consult is observed BEFORE it runs, the locations it did consult (`_discovery_probes`) are observed AFTER, and the
    answer is published only when every consulted location's signature is equal at both points (the environment is
    the one read before, which the next call compares):
    a change made while `find()` runs (another thread making an earlier PATH entry executable) is then never recorded
    as already accounted for. An unstable answer is retried, and after `_DISCOVERY_ATTEMPTS` it is returned
    unpublished (asked again next call)."""
    inputs = _discovery_inputs()
    d = _DISCOVERY[0]
    if d is not None and d[0] == inputs:
        if _status_fault() == "compiler_memo_stale":  # (mutant: never re-checked)
            return d[1], d[2], d[4]
        for p, sig in d[3]:
            if _sig(p) != sig:
                break
        else:
            return d[1], d[2], d[4]
    unbracketed = _status_fault() == "discovery_unbracketed"  # control: main's publication (observed after only)
    for _ in range(_DISCOVERY_ATTEMPTS):
        inputs = _discovery_inputs()
        seen = {} if unbracketed else {p: _sig(p) for p in _discovery_locations()}
        path = find()
        probes = _discovery_probes(path)
        sig = _sig(str(path))
        if sig is None:  # (vanished between the find and the stat: ask again next call)
            raise FileNotFoundError(str(path))
        key = (str(path), sig)
        # (an environment edit while `find()` runs needs no check here: the memo keeps the environment read BEFORE
        # it, so the next call's comparison above asks again)
        if unbracketed or all(seen.get(p, _UNSEEN) == s for p, s in probes):
            _DISCOVERY[0] = (inputs, path, sig, probes, key)
            return path, sig, key
    return path, sig, key  # never stable while asked: answered, not remembered


def _identity_of(ver: str, path: Path, sig: tuple, digest: str = "") -> str:
    """THE compiler identity every remembered decision is keyed on (the on-disk module and refusal keys of
    `compile_engine`, `project_kernel`'s `_PROJ` and refusal keys, `Record.verdict`, the pickled bytes): what the
    compiler says it is (the version), which file discovery answered (the path and its stat signature `_sig`, so a
    new file or a mode change is a new identity, as before) and what that file CONTAINS (#636: `digest`, the sha256 of
    its bytes, `_content_digest`). A stat signature is not the content: on Windows `st_ctime`
    is the file's creation time (`Modules/posixmodule.c:win32_xstat`), so an in-place rewrite that restores the mtime
    keeps every stat field; the content digest does not. The stat signature (`_sig`) stays the cheap per-call trigger
    of re-discovery; the content is verified wherever a compiler VERDICT is made or a remembered one surfaced
    (`_spawn_compiler`), and THE identity (`_compiler_identity_full`) re-verifies it on every call through the content
    seal (`_ContentSeal`)."""
    if _status_fault() == "compiler_identity_reduced":  # control: version + size + mtime (two compilers collide)
        return f"{ver}-{sig[2]}-{sig[3]}"
    h = hashlib.sha256(repr((str(path), tuple(sig), digest)).encode("utf-8", "surrogateescape")).hexdigest()
    return f"{ver}-{h[:24]}"


def _content_digest(p: Any) -> str | None:
    """The sha256 of the compiler file's bytes (`Lib/hashlib.py:file_digest`), or None when it cannot be read."""
    try:
        with open(p, "rb") as fh:
            return hashlib.file_digest(fh, "sha256").hexdigest()
    except (OSError, ValueError):
        return None


def _replaced(pyths: Any, was: str, now: str | None) -> BaseException:
    """THE loud answer to a compiler whose bytes changed under this process (the owner's contract: the compiler is
    fixed for the life of the process; replacing it requires a restart). `compiler-unavailable`: never remembered,
    routed by the fallback authority like a missing compiler (`fallback="raise"` raises it)."""
    e = _refuse(f"engine=wasm: the pyths compiler at {pyths} was replaced while this process runs (its content "
                f"sha256 was {was[:16]}..., now {(now or 'unreadable')[:16]}...); the compiler is fixed for the "
                "life of the process: restart the process to use the new compiler", "compiler-unavailable")
    e.compiler_replaced = True
    return e


# ------------------------------------------------------------------ #636: the content seal
# inotify(7) event bits (<sys/inotify.h>): a write, a metadata change, a writer's close, the file moved or deleted;
# reading or executing the file raises none of them. IN_IGNORED / IN_Q_OVERFLOW end the watch's coverage.
_IN_MODIFY, _IN_ATTRIB, _IN_CLOSE_WRITE, _IN_DELETE_SELF, _IN_MOVE_SELF = 0x2, 0x4, 0x8, 0x400, 0x800
_IN_Q_OVERFLOW, _IN_IGNORED = 0x4000, 0x8000
_IN_MASK = _IN_MODIFY | _IN_ATTRIB | _IN_CLOSE_WRITE | _IN_DELETE_SELF | _IN_MOVE_SELF
# kqueue EVFILT_VNODE notes (<sys/event.h>, the values `Modules/selectmodule.c` exports as `select.KQ_NOTE_*`)
_KQ_NOTES = ("KQ_NOTE_WRITE", "KQ_NOTE_EXTEND", "KQ_NOTE_ATTRIB", "KQ_NOTE_DELETE", "KQ_NOTE_RENAME", "KQ_NOTE_REVOKE")
_SEALS: "weakref.WeakSet" = weakref.WeakSet()


class _ContentSeal:
    """A kernel change channel on ONE compiler file (#636): `changed()` is False only while the kernel
    guarantees that the file's bytes are the ones hashed after the seal was armed (or last `settle`d). Armed BEFORE
    the identity's digest is taken, so a write after the digest is always seen.

    * Linux: an inotify watch (`IN_MODIFY | IN_ATTRIB | IN_CLOSE_WRITE | IN_DELETE_SELF | IN_MOVE_SELF`), polled with
      `poll(0)` (`Modules/selectmodule.c:select_poll_poll`); a pending event means "may have changed". A queue overflow
      or a removed watch (`IN_Q_OVERFLOW`, `IN_IGNORED`) degrades the seal to "always changed".
    * macOS / BSD: a kqueue `EVFILT_VNODE` filter (`select.kqueue`), polled with a zero timeout.
    * Windows: the file held open with `FILE_SHARE_READ | FILE_SHARE_DELETE` (`CreateFileW`; CPython's `open()` cannot
      restrict sharing, `Modules/_io/fileio.c` `_wopen`): no handle can WRITE it while the seal lives, so its bytes
      cannot change in place; a file renamed or deleted over it is a new file, which the stat signature sees.
    * none of these: `changed()` is always True (the caller hashes the bytes on every call: sound, slow).

    After a `fork` (`os.register_at_fork`, `Modules/posixmodule.c:PyOS_AfterFork_Child`) the child drops the inherited
    channel (an inotify descriptor's events are shared with the parent: a child read would steal them) and re-arms its
    own at its next use, which reports "changed" once (the bytes are hashed again)."""

    __slots__ = ("path", "kind", "_fd", "_poll", "_kq", "_h", "_stale", "__weakref__")

    def __init__(self, path: Any):
        self.path = str(path)
        self.kind, self._fd, self._poll, self._kq, self._h = None, None, None, None, None
        self._stale = True  # (`changed()` until the first `settle`: the caller's digest is taken after arming)
        self._arm()
        _SEALS.add(self)

    def _arm(self) -> None:
        if _status_fault() == "compiler_seal_unavailable":  # control: no channel (the bytes hashed on every call)
            return
        try:
            if sys.platform.startswith("linux"):
                self._arm_inotify()
            elif sys.platform == "win32":
                self._arm_win32(None)
            else:
                import select

                if hasattr(select, "kqueue"):
                    self._arm_kqueue(select)
        except Exception:  # noqa: BLE001 -- no channel: `changed()` stays True (hash on every call)
            self.close()

    def _arm_inotify(self) -> None:
        import ctypes
        import select

        libc = ctypes.CDLL(None, use_errno=True)
        fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)  # (IN_NONBLOCK / IN_CLOEXEC are these flags)
        if fd < 0:
            raise OSError(ctypes.get_errno(), "inotify_init1")
        if libc.inotify_add_watch(fd, os.fsencode(self.path), ctypes.c_uint32(_IN_MASK)) < 0:
            err = ctypes.get_errno()
            os.close(fd)
            raise OSError(err, "inotify_add_watch")
        self._fd, self._poll = fd, select.poll()
        self._poll.register(fd, select.POLLIN)
        self.kind = "inotify"

    def _arm_kqueue(self, select: Any) -> None:
        notes = 0
        for n in _KQ_NOTES:
            notes |= getattr(select, n, 0)
        fd = os.open(self.path, os.O_RDONLY | getattr(os, "O_EVTONLY", 0) | getattr(os, "O_CLOEXEC", 0))
        try:
            kq = select.kqueue()
            kq.control([select.kevent(fd, filter=select.KQ_FILTER_VNODE,
                                      flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR, fflags=notes)], 0, 0)
        except BaseException:
            os.close(fd)
            raise
        self._fd, self._kq, self.kind = fd, kq, "kqueue"

    def _arm_win32(self, kernel32: Any) -> None:
        import ctypes

        if kernel32 is None:  # pragma: no cover - Windows only
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                             wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
            kernel32.CreateFileW.restype = ctypes.c_void_p
        # GENERIC_READ; FILE_SHARE_READ | FILE_SHARE_DELETE (no FILE_SHARE_WRITE); OPEN_EXISTING; FILE_ATTRIBUTE_NORMAL
        h = kernel32.CreateFileW(self.path, 0x80000000, 0x1 | 0x4, None, 3, 0x80, None)
        if h is None or h == ctypes.c_void_p(-1).value:
            raise OSError(f"CreateFileW {self.path}")
        self._h, self._kq, self.kind = h, kernel32, "win32"  # (`_kq` keeps the module that closes the handle)

    def changed(self) -> bool:
        """May the file's bytes differ from the ones last hashed? (O(1): one `poll(0)` on Linux.)"""
        if self._stale:
            return True
        k = self.kind
        if k == "inotify":
            if self._poll.poll(0):  # (the fault switch is read only when an event is pending: off the hot path)
                return _status_fault() != "compiler_seal_ignored"  # control: a stat-only memo
            return False
        if k == "win32":
            return False
        if k == "kqueue":
            if self._kq.control(None, 8, 0):
                self._stale = True  # (the events are consumed by the read: remembered until `settle`)
            return self._stale
        return True

    def begin(self) -> None:
        """Before the bytes are hashed again: mark the seal stale and drain the channel (an event after this drain is
        one the coming hash may not have seen: it is left pending)."""
        self._stale = True
        if self.kind == "rearm":
            self.close()
            self._arm()
            return
        if self.kind == "inotify":
            while True:
                try:
                    buf = os.read(self._fd, 65536)
                except BlockingIOError:
                    break
                off = 0
                while off + 16 <= len(buf):  # (struct inotify_event: wd, mask, cookie, len, then `len` name bytes)
                    _, mask, _, n = struct.unpack_from("=iIII", buf, off)
                    if mask & (_IN_IGNORED | _IN_Q_OVERFLOW | _IN_DELETE_SELF | _IN_MOVE_SELF):
                        self.close()  # (the watch no longer covers the file: hash on every call from here)
                        return
                    off += 16 + n
        elif self.kind == "kqueue":
            while self._kq.control(None, 8, 0):
                pass

    def settle(self) -> None:
        """The bytes were hashed after `begin` and are the identity's: the channel is trusted again. (A seal without a
        channel, or one to re-arm, is never trusted: `changed` answers True for every kind it does not know.)"""
        self._stale = False

    def close(self) -> None:
        if self._poll is not None and self._fd is not None:
            try:
                self._poll.unregister(self._fd)
            except (KeyError, ValueError, OSError):
                pass
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
        if self._kq is not None and self.kind == "kqueue":
            self._kq.close()
        if self._h is not None and self._kq is not None:
            try:
                self._kq.CloseHandle(self._h)
            except Exception:  # noqa: BLE001
                pass
        self.kind, self._fd, self._poll, self._kq, self._h = None, None, None, None, None
        self._stale = True

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:  # noqa: BLE001 -- (interpreter shutdown)
            pass

    def _after_fork(self) -> None:
        """In the child: drop the inherited channel without reading it; re-armed (and the bytes hashed again) at
        the next use."""
        if _status_fault() == "compiler_seal_fork_inherited":  # control: the child keeps reading the parent's events
            return
        if self.kind == "inotify":
            try:
                os.close(self._fd)  # (closes the child's descriptor only; no event is read)
            except OSError:
                pass
            self._fd, self._poll = None, None
        elif self.kind == "kqueue":  # (a kqueue is not inherited across fork: its fd is already invalid)
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd, self._kq = None, None
        if self.kind in ("inotify", "kqueue"):
            self.kind = "rearm"  # (`changed` is True for it: re-armed by the next `begin`, the bytes hashed again)


def _rearm_seals_in_child() -> None:
    """Every live seal, in a `fork` child: its channel is the parent's (see `_ContentSeal._after_fork`)."""
    for seal in list(_SEALS):
        seal._after_fork()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_rearm_seals_in_child)

_PYTHS_LOCK = _process_lock()


def _compiler_identity_full() -> tuple[Path, str, str]:
    """(the pinned compiler, its identity (`_identity_of`) for every cache key, its content digest): THE content
    authority (#636). Every call verifies that the compiler's bytes are the ones the identity names: the
    seal (`_ContentSeal.changed`) answers in O(1) while the kernel saw nothing; otherwise the bytes are hashed again
    (the channel drained first), and a different digest poisons the identity for the life of the process (`_replaced`,
    raised to this and every later consumer)."""
    B = _build_mod()
    caught = None
    try:
        pyths, sig, key = _find_compiler(B.find_pyths)
    except (B.BuildError, OSError) as e:
        caught = e  # (the message is formatted after the handler: `str(e)` dispatches on the exception's class)
    if caught is not None:
        e, caught = caught, None
        try:
            raise _refuse(f"engine=wasm: no pyths compiler ({e})", "compiler-unavailable") from None
        finally:
            e = None
    hit = _PYTHS_ID.get(key)
    if hit is None:
        from .._pin import COMPILER_VERSION

        seal = _ContentSeal(pyths)  # armed BEFORE the bytes are read: a later write is always seen
        digest = _content_digest(pyths)
        if digest is None:
            seal.close()
            raise _refuse(f"engine=wasm: no pyths compiler (cannot read {pyths})", "compiler-unavailable")
        ver = B.pyths_version(pyths)
        after = _content_digest(pyths)  # the version is the answer of THESE bytes only if they held across the run
        if after != digest:
            seal.close()
            raise _replaced(pyths, digest, after)
        if ver != COMPILER_VERSION:
            seal.close()
            raise _refuse(f"engine=wasm: pyths reports {ver!r} but pythscribe is pinned to {COMPILER_VERSION!r}",
                          "compiler-unavailable")
        with _PYTHS_LOCK:  # (a write after `after` is an event still pending on the seal: the next call re-hashes)
            seal.settle()
            hit = _PYTHS_ID.setdefault(key, (_identity_of(ver, pyths, sig, digest), digest, seal))
    elif hit[0] is None:  # poisoned: replaced under this process
        raise _replaced(pyths, hit[1], hit[3])
    elif hit[2].changed() and _status_fault() != "compiler_content_unchecked":  # (control: main's stat-only memo)
        with _PYTHS_LOCK:
            hit = _PYTHS_ID[key]
            if hit[0] is None:
                raise _replaced(pyths, hit[1], hit[3])
            seal = hit[2]
            seal.begin()
            now = _content_digest(pyths)
            if now != hit[1]:
                seal.close()
                _PYTHS_ID[key] = (None, hit[1], None, now)
                raise _replaced(pyths, hit[1], now)
            seal.settle()
    return pyths, hit[0], hit[1]


def _compiler_identity() -> tuple[Path, str]:
    """The pinned compiler and its identity (`_identity_of`) for every cache key."""
    pyths, ident, _ = _compiler_identity_full()
    return pyths, ident


def _verify_content(pyths: Any, digest: str) -> None:
    """Raise `_replaced` when the compiler's bytes are no longer the ones its identity was made from."""
    if _status_fault() == "compiler_content_unchecked":  # control: main's stat-only identity
        return
    now = _content_digest(pyths)
    if now != digest:
        raise _replaced(pyths, digest, now)


def _spawn_compiler(pyths: Any, digest: str, argv: list, *, text_errors: str | None = None, **kw: Any) -> Any:
    """THE one spawn of the discovered compiler for a verdict (`compile_engine`, `bindings_payload`,
    `project_kernel_access`): its content is verified before the run and after it, so a verdict is remembered under
    an identity only when the bytes that gave it are the bytes the identity names. With `text_errors` the output is
    read as text (UTF-8, that error handler: `run_text`); without it, as bytes."""
    _verify_content(pyths, digest)
    if text_errors is not None:
        proc = run_text([str(pyths), *argv], errors=text_errors, **kw)
    else:
        proc = subprocess.run([str(pyths), *argv], **kw)
    _verify_content(pyths, digest)
    return proc


def _verify_replayed(e: BaseException) -> None:
    """#636: before a compiler verdict is surfaced to a strict caller (`offer_fallback` declining it), THE content
    authority is asked (`_compiler_identity_full`): a refusal the compiler now in place may not give is never raised
    as its answer; `_replaced` is raised instead. (No verdict bypasses it, not even one this call's spawn made: the
    authority is O(1) while the seal holds.)"""
    if _status_fault() == "strict_offer_unverified":  # control: the strict offer surfaces the verdict unasked
        return
    _compiler_identity_full()


def _verdict_refusal(message: str, reason: str) -> BaseException:
    """THE replay of a remembered COMPILER verdict (#636): a fresh refusal marked `compiler_verdict`, so the
    fallback authority asks the content authority before it surfaces it (`offer_fallback`). Every replay is built
    here: the refusal cache (`_raise_cached_refusal`, `_PROJ`'s refusals included), the scalar memo, and the remote
    transport's record and outcome table (`remote.WorkerUdf._shipped_bytes`, `remote.compiled`)."""
    e = _refuse(message, reason)
    if _status_fault() != "verdict_replay_unmarked":  # control: unmarked remote replays
        e.compiler_verdict = True
    return e


_NO_JIT_OFF = (None, b"", b"0", b"false", b"no", "", "0", "false", "no")


def _usable_compiler_identity() -> str | None:
    """The identity of a compiler THIS process may use, or None when it has none (no pinned pyths, a version
    mismatch, or PYTHSCRIBE_NO_JIT). The pickle contract (`WasmUdf.kernel`) keys on this, and so does every
    remembered verdict (`WasmUdf._admitted`, `_scalar_verdict`): it is asked on every call."""
    NO_JIT_ENV = _errors().NO_JIT_ENV
    raw = _env_raw(NO_JIT_ENV)
    if raw not in _NO_JIT_OFF and os.environ.get(NO_JIT_ENV, "").strip() not in ("", "0", "false", "no"):
        return None
    caught = None
    try:
        return _compiler_identity()[1]
    except BaseException as e:
        caught = e  # (decided after the handler: `getattr` dispatches on the exception's class)
    e, caught = caught, None
    try:
        if getattr(e, "compiler_replaced", False) and _status_fault() != "usable_identity_swallows":
            with _AS_CAUGHT:  # (#636: a replaced compiler is never "no compiler": every consumer gets the refusal)
                _RETHROW(e)
        return None
    finally:
        e = None


def source_sha256(source: str) -> str:
    """The kernel-source digest that binds an engine module to the text it was compiled from (the compile cache
    key hashes the same text)."""
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def _cache_root() -> Path:
    from .._pin import COMPILER_VERSION
    from ..decorators import _jit_cache_root

    return _jit_cache_root() / COMPILER_VERSION / "engine"


_REFUSAL_LINE = re.compile(r"engine refusal \[([a-z0-9-]+)\]: (.*)")

# THE compile-refusal cache (E3, OQ6 (a)): the compiler's verdict on (compiler identity, test fault, the request --
# lane signature or row spec + schema fingerprint, or the projection --, kernel source) is a pure function of that
# key, so a refusal is remembered for the process like a module is remembered on disk: a repeat call of a refused
# kernel spawns no compiler. Only a compiler that EXITED with a refusal is cached; a compiler that could not run
# (`compiler-unavailable`, raised before any spawn), was killed by a signal or timed out is asked again next time.
_REFUSED: dict = {}
_REFUSED_LOCK = _process_lock()


def _refusal_key(ident: str, fault: str, request: str, source: str) -> str:
    _status = _st()

    if _status._fault() == "refusal_key_without_identity":
        ident = ""  # mutant (E3 control): a refusal outlives the compiler that gave it
    return hashlib.sha256(f"{ident}\0{fault}\0{request}\0{source}".encode("utf-8")).hexdigest()


def _raise_cached_refusal(key: str) -> None:
    """Raise the remembered refusal of `key` as a NEW `WasmEngineRefusal` (the fallback authority writes into the
    exception it is offered, so a cached exception object is never re-raised), or return when there is none."""
    with _REFUSED_LOCK:
        hit = _REFUSED.get(key)
    if hit is not None:
        raise _verdict_refusal(hit[1], hit[0])


def _remember_refusal(key: str, proc: Any, message: str, reason: str) -> BaseException:
    """The refusal of a compiler run `proc`, remembered under `key` when the compiler exited normally."""
    _status = _st()

    e = _refuse(message, reason)
    if proc.returncode > 0:  # a verdict (a compiler killed by a signal gave none)
        e.compiler_verdict = True
        if _status._fault() != "refusal_never_cached":  # (mutant: the pre-E3 engine)
            with _REFUSED_LOCK:
                _REFUSED[key] = (reason, message)
    else:  # (#636: explicitly NO verdict: no cache remembers it, `remote._cacheable` included)
        e.compiler_verdict = False
    return e


def compile_engine(name: str, source: str, lanes: list[str], *, spec: str | None = None,
                   fingerprint: str = "", with_identity: bool = False) -> tuple:
    """The engine module of `name` for `lanes` (K1: the column lane, then the constants): (bytes, compiled-now).
    Cached by (compiler identity, kernel-source sha256, lane signature) -- R-A1-10 -- and published atomically.
    Spine M4: a K2 caller passes its own `spec` (`<name>@row:<fields>;<constants>`) and the input-schema
    `fingerprint` (kind K2, per projected column its wire type tag + missing kind, the common row dtype C, the output
    target), which joins the cache key (R-A1-10: two schemas never share a cached kernel). `with_identity`: the
    identity of the compiler that made the bytes is returned third (what a remembered module is checked against)."""
    from ..decorators import NO_JIT_ENV

    if os.environ.get(NO_JIT_ENV, "").strip() not in ("", "0", "false", "no"):
        raise _refuse(f"engine=wasm: `{name}` needs its engine module compiled, and {NO_JIT_ENV} disables the runtime "
                      "compiler (prebuilt-only deployment)", "compiler-unavailable")
    pyths, ident, digest = _compiler_identity_full()
    spec = spec if spec is not None else f"{name}:{';'.join(lanes)}"
    # tests only: a `test-faults` pyths applies a compiler mutant (`--test-fault`); a release pyths refuses the flag
    fault = os.environ.get("PYTHSCRIBE_TEST_COMPILER_FAULT", "").strip()
    _status = _st()

    keyed = f"{spec}\0{fingerprint}" if fingerprint else spec  # (K1 keys are M3's, unchanged)
    if fingerprint and _status._fault() == "k2_key_without_schema":
        keyed = name  # mutant (V-A1-5): the schema (lanes + fingerprint) dropped from the key
    key = hashlib.sha256(f"{ident}\0{fault}\0{keyed}\0{source}".encode("utf-8")).hexdigest()
    refused = _refusal_key(ident, fault, "compile\0" + keyed, source)
    _raise_cached_refusal(refused)
    root = _cache_root()
    path = root / f"{key}.wasm"
    try:
        data = path.read_bytes()
        return (data, False, ident) if with_identity else (data, False)
    except OSError:
        pass
    root.mkdir(parents=True, exist_ok=True)
    import shutil  # (before the `try`: a replaced `builtins.__import__` never runs while it is handled)

    tmp = Path(tempfile.mkdtemp(dir=str(root)))
    out, caught = None, None
    try:
        ps = tmp / "kernel.ps"
        ps.write_bytes(source.encode("utf-8"))
        from ..build.optimizer import compiler_pass_off_env

        pre = ["--test-fault", fault] if fault else []
        proc = _spawn_compiler(pyths, digest, [*pre, "compile", str(ps), "--target", "wasm", "--engine", spec,
                                               "--engine-bindings-out", str(tmp / "kernel.bindings"),
                                               "-o", str(tmp / "kernel.js"), "--quiet"], capture_output=True,
                               text_errors="replace", env=compiler_pass_off_env(tmp), timeout=600)
        try:  # #634: the compiler's binding inventory of the unit, answered by this same run (also when it refuses)
            _bproof.remember_payload(source, (tmp / "kernel.bindings").read_bytes())
        except OSError:
            pass
        if proc.returncode != 0:
            m = _REFUSAL_LINE.search(proc.stderr)
            D = _errors()
            if m and m.group(1) in D.REFUSAL_REASON_NAMES:
                raise _remember_refusal(refused, proc, f"engine=wasm: `{name}` cannot be compiled: {m.group(2)} "
                                        f"[{m.group(1)}]", m.group(1))
            raise _remember_refusal(refused, proc, f"engine=wasm: `{name}` cannot be compiled: "
                                    f"{proc.stderr.strip() or proc.stdout.strip()}", "kernel-not-compilable")
        data = (tmp / "kernel.wasm").read_bytes()
        try:
            os.replace(str(tmp / "kernel.wasm"), str(path))
        except OSError:
            pass  # a concurrent publisher won: both built the same bytes
        out = (data, True, ident) if with_identity else (data, True)
    except BaseException as e:
        caught = e  # (re-raised after the cleanup, as the `finally` did: the cleanup's audit events run outside)
    try:  # (the cleanup runs while the exception is held, as the `finally` ran; the reference is dropped on every
        # exit, a cleanup that raises included: no frame -> exception -> traceback -> frame cycle)
        shutil.rmtree(tmp, ignore_errors=True)
        if caught is not None:
            with _AS_CAUGHT:
                _RETHROW(caught)
    finally:
        caught = None
    return out


# #634: the compiler's binding inventory of a kernel source, per (compiler identity, test fault, source)
_BINDINGS: dict = {}
_BINDINGS_TIMEOUT = 600  # seconds: the compiler's inventory answer for one source
_BINDINGS_LOCK = _process_lock()


def compiler_bindings_answer(source: str) -> tuple[bytes | None, str]:
    """The pinned compiler's `pyths.bindings` payload for `source` (`pyths compile --target wasm --engine-bindings`:
    the names its blocks read as globals, its `math.<attr>` reads and the source text, decided by the compiler's port
    of `Python/symtable.c`, the SAME payload every module it writes carries), as `(payload, "")`, or `(None, why)`
    naming the way the compiler failed to answer: none usable, it could not be started (OSError), it timed out, it
    exited non-zero or was killed by a signal (an unparsable source included). Asked under PYTHSCRIBE_NO_JIT too: it
    compiles nothing (the inventory only). Successful answers are remembered per (compiler identity, test fault,
    source); a failure is not (a compiler may become usable later in this process)."""
    caught = None
    try:
        pyths, ident, digest = _compiler_identity_full()
    except BaseException as e:  # noqa: BLE001 -- `compiler-unavailable`: the compile path raises it
        caught = e  # (classified after the handler: `isinstance` reads a non-instance's `__class__`)
    if caught is not None:
        e, caught = caught, None
        try:
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                with _AS_CAUGHT:
                    _RETHROW(e)
            return None, f"no usable compiler ({_TYPE_NAME(type(e))})"
        finally:
            e = None
    fault = os.environ.get("PYTHSCRIBE_TEST_COMPILER_FAULT", "").strip()
    key = (ident, fault, source)
    with _BINDINGS_LOCK:
        hit = _BINDINGS.get(key)
    if hit is not None:
        return hit, ""
    import shutil  # (before the `try`: a replaced `builtins.__import__` never runs while it is handled)

    tmp = Path(tempfile.mkdtemp())
    out, caught = None, None
    try:
        ps = tmp / "kernel.ps"
        ps.write_bytes(source.encode("utf-8"))
        pre = ["--test-fault", fault] if fault else []
        try:
            proc = _spawn_compiler(pyths, digest, [*pre, "compile", str(ps), "--target", "wasm",
                                                   "--engine-bindings"], capture_output=True, timeout=_BINDINGS_TIMEOUT)
        except _errors().WasmEngineRefusal:  # a replaced compiler (`_replaced`): the compile path raises it
            out = None, "the compiler was replaced while this process runs"
        except subprocess.TimeoutExpired:
            out = None, f"the compiler did not answer within {_BINDINGS_TIMEOUT} s"
        except OSError as e:
            out = None, f"the compiler could not be started ({_TYPE_NAME(type(e))})"
    except BaseException as e:
        caught = e  # (re-raised after the cleanup, as the `finally` did: the cleanup's audit events run outside)
    try:  # (the cleanup runs while the exception is held, as the `finally` ran; the reference is dropped on every
        # exit, a cleanup that raises included: no frame -> exception -> traceback -> frame cycle)
        shutil.rmtree(tmp, ignore_errors=True)
        if caught is not None:
            with _AS_CAUGHT:
                _RETHROW(caught)
    finally:
        caught = None
    if out is not None:
        return out
    if proc.returncode != 0:
        how = f"was killed by signal {-proc.returncode}" if proc.returncode < 0 else f"exited {proc.returncode}"
        return None, f"the compiler {how}"
    with _BINDINGS_LOCK:
        _BINDINGS[key] = proc.stdout
    return proc.stdout, ""



def bindings_payload(source: str) -> bytes | None:
    """The compiler's `pyths.bindings` payload for `source` (`compiler_bindings_answer`), or None when it gave none:
    for the callers that decide before a compile, which raises the refusal itself. The module-record authority
    (`authenticated_module_inventory`) reads `compiler_bindings_answer` directly, so that every failure refuses."""
    return compiler_bindings_answer(source)[0]


# The controls under which a module's record is read as #634 read it (no comparison with the compiler): #640's own,
# and #634's digest / source controls, which model the reader before #634 (it had no comparison either).
_AUTHENTIC: dict = {}  # (source, the compiler's payload) -> its parsed inventory: parsed once, only compared
_UNAUTHENTICATED_CONTROLS = ("inventory_unauthenticated", "inventory_digest_unchecked", "inventory_source_unchecked")


def authenticated_module_inventory(data, source) -> tuple:
    """#640: THE reader of a compiled module's binding inventory. The record (`_binding_proof.module_inventory`: one
    `pyths.bindings` section, its format, digest and source) is accepted only when it EQUALS the pinned compiler's
    answer for that same source (`pyths compile --engine-bindings`, the port of `Python/symtable.c` that wrote it):
    the record and its digest are bytes of the module, so a rewrite that recomputes the digest is caught only by
    evidence the module does not carry. A module this process compiled costs nothing extra (its compile remembered
    the answer); otherwise one compiler run per source, remembered. A record that cannot be authenticated is refused,
    whatever the reason the compiler gave no answer (`compiler_bindings_answer`: none usable, not startable, timed out,
    non-zero exit or signal) or when its answer does not parse: the refusal is keyed, so `auto` falls back to the
    interpreter and an explicit `engine=wasm` raises."""
    inv = _bproof.module_inventory(data, source)
    if inv[0][:1] == (_bproof.REFUSED,) or _status_fault() in _UNAUTHENTICATED_CONTROLS:
        return inv
    payload = _bproof.known_payload(source)
    if payload is None:
        try:
            payload, why = compiler_bindings_answer(source)
        except Exception as e:  # noqa: BLE001 -- fail closed: an authority that cannot ask cannot authenticate
            payload, why = None, f"the compiler could not be asked ({_TYPE_NAME(type(e))})"
        if payload is None:
            return _bproof.refused(f"the module's binding inventory cannot be authenticated: {why}; a compiled module "
                                   f"runs only where the pinned compiler can confirm its bindings")
        _bproof.remember_payload(source, payload)
    want = _AUTHENTIC.get((source, payload))
    if want is None:
        want = _bproof.parse_inventory(payload, source)
        if want[0][:1] == (_bproof.REFUSED,):
            return _bproof.refused("the module's binding inventory cannot be authenticated: the compiler's answer for "
                                   "its source does not parse")
        _AUTHENTIC[(source, payload)] = want
    if want != inv:
        logging.getLogger("pythscribe").warning(
            "pythscribe: a WASM module's binding inventory differs from the one the pinned compiler records for its "
            "source; the module is refused")
        return _bproof.refused("the module's binding inventory is not the one the pinned compiler records for its "
                               "source (rows added, removed or changed after the module was written)")
    return inv


_PROJ: dict = {}
_PROJ_LOCK = _process_lock()


def _last_line(text: str) -> str:
    """The last LF-terminated line of a compiler's stdout. NOT `str.splitlines()`: that also splits at U+2028 /
    U+0085 / ..., which a JSON-spelled column label may hold raw (a found bug: a label `\\u2028` broke the read)."""
    return text.rstrip("\r\n").rsplit("\n", 1)[-1].rstrip("\r")


def _series_class_attribute(series: type, name: str) -> bool:
    """CPython's type lookup for `row.<name>` (`Objects/typeobject.c:_PyType_LookupRef` / `find_name_in_mro`): the
    name is in the dict of some class along `type(row).__mro__`. A row of `DataFrame.apply(axis=1)` over an exact
    `DataFrame` is an exact `pandas.Series` (the engine admits no subclass)."""
    from ..runtime import status as _status

    if _status._fault() == "row_attr_class_only":
        return name in vars(series)  # mutant: the class's own dict, not the MRO
    return any(name in vars(k) for k in series.__mro__)


def row_attribute_collision(name: str, attrs: Any) -> BaseException | None:
    """THE host decision of `row.<a>` for each attribute-form read `a` the compiler's projection admitted and
    reported (`pyths compile --engine-project`: `attrs`): the refusal when `a` is NOT the column under the INSTALLED
    pandas, else None. `row.<a>` is CPython's `slot_tp_getattr_hook` on a `pandas.Series` (`Objects/typeobject.c`):
    the generic lookup first (`Objects/object.c:_PyObject_GenericGetAttrWithDict`, whose type lookup finds a class
    attribute: `_series_class_attribute`; the row's instance dict holds private names only, which the compiler refuses),
    and only when that finds nothing pandas' `NDFrame.__getattr__` (`pandas/core/generic.py`), which reads the column
    unless `a` is in `_internal_names_set` / `_metadata` / `_accessors`. The installed `Series` class decides: its
    attribute set differs between pandas minors (2.2's `first`, 3.0's `from_arrow`) and gains every accessor registered
    at run time, so this runs on EVERY call (after `project_kernel`'s cache), in front of every K2 executor (the JIT
    compile, the prebuilt engine artifact, the pickled module) and of the AOT build (`build_engine_artifact`).

    Listed refusal (docs/known-limitations.md): a name that is a descriptor on the installed `Series` class is refused
    by the class lookup alone, also where the descriptor raises AttributeError and pandas' `__getattr__` then reads the
    column (`row.list` / `row.struct` on a non-list row; a user `Series` property whose getter raises AttributeError):
    the descriptor is never run. A keyed, loud refusal: `fallback="raise"` raises it, the default fallback returns
    pandas' own result."""
    from ..runtime import status as _status

    attrs = list(attrs)
    if not attrs or _status._fault() == "row_attr_host_unchecked":
        return None
    try:
        import pandas as pd
    except ImportError:
        pd = None
    if pd is None:
        return _refuse(f"engine=wasm: `{name}` reads its row as `row.{attrs[0]}`, and without pandas whether that is "
                       f"a column or a pandas.Series attribute cannot be decided; write `row[{attrs[0]!r}]`",
                       "row-attribute-collision")
    series = pd.Series
    never_column = set()
    for nm in ("_internal_names_set", "_metadata", "_accessors"):
        never_column |= set(getattr(series, nm, ()) or ())
    for a in attrs:
        if a in never_column or _series_class_attribute(series, a):
            return _refuse(f"engine=wasm: `{name}` cannot be compiled as a row kernel: `row.{a}` reads the "
                           f"pandas.Series attribute `{a}` of the row under the installed pandas {pd.__version__} "
                           f"(engine=\"python\" never sees a column through it, unless that attribute raises "
                           f"AttributeError: refused then too, a listed refusal); write `row[{a!r}]` for a column "
                           f"named `{a}`", "row-attribute-collision")
    return None


def project_kernel(name: str, source: str) -> tuple[list, int]:
    """Spine M4 D-M4-2: THE K2 projection of `name` -- (the constant-key fields its row is read with, in
    first-occurrence order; its constant count) -- asked of the pinned compiler (`pyths compile --engine-project`,
    which runs the projection pass the K2 compile runs). The runtime never models N-4. Cached by (compiler identity,
    test-fault, name, kernel source). A refused projection raises the compiler's stable refusal (a COMPILE refusal:
    `row-access-not-projected` / `row-attribute-collision` / `kernel-not-compilable` / `binding-not-modelled`); every
    `row.<name>` read the compiler admitted is then decided against the installed pandas, on every call
    (`row_attribute_collision`)."""
    fields, consts, attrs = project_kernel_access(name, source)
    e = row_attribute_collision(name, attrs)  # per call: the installed pandas decides, never the cache
    if e is not None:
        raise e
    return fields, consts


def project_kernel_access(name: str, source: str) -> tuple[list, int, tuple]:
    """`project_kernel` without the pandas decision: (fields, constant count, the field names read in the
    `row.<name>` form), from the same compiler run and cache entry. A pandas row decides `row.<name>` against the
    installed `Series` class (`project_kernel`); a polars row is a `dict`, which has no such attribute."""
    import json

    from ..decorators import NO_JIT_ENV

    if os.environ.get(NO_JIT_ENV, "").strip() not in ("", "0", "false", "no"):
        raise _refuse(f"engine=wasm: `{name}` needs its row projection from the compiler, and {NO_JIT_ENV} disables "
                      "the runtime compiler (prebuilt-only deployment)", "compiler-unavailable")
    pyths, ident, digest = _compiler_identity_full()
    fault = os.environ.get("PYTHSCRIBE_TEST_COMPILER_FAULT", "").strip()
    key = (ident, fault, name, source)
    with _PROJ_LOCK:
        hit = _PROJ.get(key)
    if hit is not None:
        return list(hit[0]), hit[1], hit[2]
    refused = _refusal_key(ident, fault, "project\0" + name, source)
    _raise_cached_refusal(refused)
    import shutil  # (before the `try`: a replaced `builtins.__import__` never runs while it is handled)

    tmp = Path(tempfile.mkdtemp())
    caught = None
    try:
        ps = tmp / "kernel.ps"
        ps.write_bytes(source.encode("utf-8"))
        pre = ["--test-fault", fault] if fault else []
        proc = _spawn_compiler(pyths, digest, [*pre, "compile", str(ps), "--target", "wasm", "--engine-project",
                                               name], capture_output=True, text_errors="replace", timeout=600)
    except BaseException as e:
        caught = e  # (re-raised after the cleanup, as the `finally` did: the cleanup's audit events run outside)
    try:  # (the cleanup runs while the exception is held, as the `finally` ran; the reference is dropped on every
        # exit, a cleanup that raises included: no frame -> exception -> traceback -> frame cycle)
        shutil.rmtree(tmp, ignore_errors=True)
        if caught is not None:
            with _AS_CAUGHT:
                _RETHROW(caught)
    finally:
        caught = None
    if proc.returncode != 0:
        m = _REFUSAL_LINE.search(proc.stderr)
        D = _errors()
        if m and m.group(1) in D.REFUSAL_REASON_NAMES:
            raise _remember_refusal(refused, proc, f"engine=wasm: `{name}` cannot be compiled as a row kernel: "
                                    f"{m.group(2)} [{m.group(1)}]", m.group(1))
        raise _remember_refusal(refused, proc, f"engine=wasm: `{name}`: the row projection failed: "
                                f"{proc.stderr.strip() or proc.stdout.strip()}", "kernel-not-compilable")
    caught = None
    try:
        out = json.loads(_last_line(proc.stdout))
        fields, consts, attrs = list(out["fields"]), int(out["consts"]), tuple(out["attrs"])
        if not all(type(k) in (str, int) for k in fields) or not all(type(a) is str and a in fields for a in attrs):
            raise ValueError(fields)
    except (ValueError, KeyError, IndexError, TypeError) as e:
        caught = e  # (the message reads the process record after the handler)
    if caught is not None:
        e, caught = caught, None
        try:
            raise _errors().WasmInternalError(f"`{name}`: the compiler's projection output is not "
                                              f"{{fields, consts, attrs}}: {proc.stdout!r}") from None
        finally:
            e = None
    with _PROJ_LOCK:
        _PROJ[key] = (tuple(fields), consts, attrs)
    return fields, consts, attrs


class _Kernel:
    """One engine module (one lane signature) under wasmtime; its lanes are READ from the module's `exports` row."""

    def __init__(self, data: bytes, name: str, fuel: int | None):
        from ..runtime import Sandbox, ServerKernel

        self.bytes = data
        self.batch = BATCH_PREFIX + name
        self.server = ServerKernel(data, sandbox=Sandbox(fuel=fuel), name=name)
        row = (self.server.exports_table or {}).get(self.batch)
        if row is None or row["kind"] != "batch":
            raise _errors().WasmInternalError(f"engine module of `{name}` carries no batch row for {self.batch}")
        self.lanes = list(row["params"])
        self.returns = row["returns"]
        self.scalar_export = name if name in (self.server.exports_table or {}) else None
        # E2.2b (rev. 4): does this ABI REQUIRE the `kind: scalar` export? The compiler emits it exactly for a K1
        # module whose every param lane and return lane is plain and not str (`engine.rs::specialise`
        # `export_scalar`); its host twin is read from the module's own batch row. A non-plain return slot
        # (`-> int | None`) or a str return lane is a LEGITIMATELY batch-only ABI.
        from ..runtime import abi as _abi

        def plain_num(lane: Any) -> bool:
            p = _abi.parse_batch_lane(lane)
            return p is not None and p[1] == "" and p[0] != "str"

        self.scalar_required = all(plain_num(p) for p in self.lanes) and plain_num(self.returns)


# ---------------------------------------------------------------------------------- lanes (D-11)
def lane_of(col: NormalizedColumn, column: Any, parameter: str | None) -> str:
    """The OBSERVED lane of a wire column (D-11): its scalar from the wire type, its slot from the missing kind
    (computed over the WHOLE column, before chunking). A binding the kernel cannot model is refused naming the
    parameter and the column (R-A2-5b)."""
    _status = _st()

    tag = col.type_tag
    if tag in _INT_TAGS:
        scalar = "int"
    elif tag in (L.FLOAT32, L.FLOAT64):
        scalar = "float"
    elif tag == L.BOOL:
        scalar = "bool"
    elif tag == L.UTF8:
        return _str_lane(col, column, parameter)
    elif tag == L.TIMESTAMP:
        raise A.refuse("reading a timestamp in a kernel is refused (timestamps are not supported in a kernel yet)", reason="timestamp-read",
                       column=column, parameter=parameter)
    else:
        raise A.refuse(f"wire type tag {tag} has no K1 lane", reason="binding-not-modelled", column=column,
                       parameter=parameter)
    if _status._fault() == "annotation_lanes":
        return scalar  # mutant: the missing slot dropped (never reached by the shipped path)
    if col.null_count == 0 or col.missing_kind == L.NONE_POSSIBLE:
        return scalar
    if col.missing_kind == L.AS_NAN_FLOAT and scalar == "float":
        return scalar  # a missing row IS a float nan value
    if col.missing_kind == L.AS_NONE:
        return f"{scalar} | None"
    if col.missing_kind == L.AS_PD_NA and scalar == "bool":
        return "bool | NA"
    raise A.refuse(f"a {scalar} column whose missing value is observed as kind {col.missing_kind} has no K1 model",
                   reason="binding-not-modelled", column=column, parameter=parameter)


def _str_lane(col: NormalizedColumn, column: Any, parameter: str | None) -> str:
    """A.4 A4-E (R-A4-20): the str lane of a `utf8` wire column -- its slot is the observed missing kind over the
    WHOLE column (R-A2-5): `str` (no missing row, or a skipped row), `str | None` (AS_NONE), `str | nan`
    (AS_NAN_FLOAT: pandas' default `str` dtype hands the UDF the float nan), `str | NA` (AS_PD_NA, D-3)."""
    _status = _st()

    if _status._fault() == "annotation_lanes":
        return "str"  # mutant: the missing slot dropped (the spine's annotation-trust control, str twin)
    if col.null_count == 0 or col.missing_kind == L.NONE_POSSIBLE:
        return "str"
    mk = col.missing_kind
    if mk == L.AS_NONE:
        return "str | None"
    if mk == L.AS_NAN_FLOAT:
        return "str | nan"
    if mk == L.AS_PD_NA:
        return "str | NA"
    raise A.refuse(f"a str column whose missing value is observed as kind {mk} has no str lane",
                   reason="binding-not-modelled", column=column, parameter=parameter)


def _observation(col: NormalizedColumn, lib: str, entry: str) -> str:
    """Where a column lane came from, for a refusal message: the source dtype, whether it holds a missing value, and
    the entry (pandas `Int64` with NA under `Series.map` hands the UDF floats, so the lane is `float`)."""
    src = col.source_dtype or "?"
    miss = f", {col.null_count} missing" if col.null_count else ""
    return f"{lib} `{src}`{miss}, under {entry}"


def row_value(col: NormalizedColumn, i: int) -> Any:
    """The Python object `engine="python"` hands the UDF at row `i` of the wire column (the observation, R-A2-5;
    pinned against the live oracle by the M2 round-trip): used for CPython's own message (D-M3-3)."""
    if col.validity is not None and not bit_is_set(col.validity, i):
        if col.missing_kind == L.AS_NAN_FLOAT:
            return math.nan
        if col.missing_kind == L.AS_PD_NA:
            import pandas as pd

            return pd.NA
        return None
    tag = col.type_tag
    if tag == L.DICT:  # spine M4: a category field -- the code selects the dictionary slot (TO-SF4: a null slot is missing)
        code = struct.unpack_from("<i", col.data, i * 4)[0]
        d = col.dictionary
        if d.validity is not None and not bit_is_set(d.validity, code):
            return row_value(NormalizedColumn(col.name, L.FLOAT64, col.missing_kind, 1, 1, b"\0" * 8, b"\0"), 0)
        return row_value(d, code)
    if tag == L.BOOL:
        return bit_is_set(col.data, i)
    if tag == L.UTF8:  # A.4 A4-E: the row's str, decoded strictly (the reader encoded it strictly)
        lo, hi = struct.unpack_from("<ii", col.offsets, i * 4)
        mv = col.data.cast("B") if isinstance(col.data, memoryview) else memoryview(col.data)
        return bytes(mv[lo:hi]).decode("utf-8")
    fmt = L.FIXED_FMT[tag]
    w = struct.calcsize("<" + fmt)
    v = struct.unpack_from("<" + fmt, col.data, i * w)[0]
    return float(v) if tag in (L.FLOAT32, L.FLOAT64) else int(v)


# ------------------------------------------------------------------------------- K2 field lanes (D-1)


def field_lane(col: NormalizedColumn, C: Any, key: Any) -> tuple[NormalizedColumn, str]:
    """Spine M4 D-M4-3: the OBSERVED lane of a projected K2 field (D-11) and the wire column the kernel reads.

    `col` is the field's column as `read_frame` read it (admitted, R-A2-3a-scanned) and `C` the frame's common row
    dtype (D-1, `admission.row_dtype`, computed over the WHOLE frame before any chunking). The ONE row rule decides
    the missing kind: `C = object` keeps the column's own kind (masked -> pd.NA, a real NaN with mask False a float
    nan VALUE, D-8 None, numpy NaN a value); any other `C` hands `C.na_value` for every missing field
    (`_pandas_reader.missing_kind_of`, read from the value, never the dtype's name): a masked `C` (pd.NA; Int64 /
    Float64 are the ones admitted) re-canonicalises every missing value AND every real NaN to pd.NA
    (`C._from_sequence`); a string `C` hands its own missing value (pandas 3's `str` and pandas 2.2's
    `string[pyarrow_numpy]`: nan; `string`: pd.NA); `C` in {int64, float64} hands no missing kind. A string field is A.4's;
    a field whose missing row has no model in its lane (an int category whose missing row the oracle hands as a
    float nan) is refused naming the field (R-A2-5b)."""
    from . import _pandas_reader as R

    _status = _st()  # once, for the whole function (the module cache, as the other K2 helpers)

    tag = col.type_tag
    vtag = col.dictionary.type_tag if tag == L.DICT and col.dictionary is not None else tag
    ck = str(C)
    na_row = ck != "object" and R.missing_kind_of(C) == L.AS_PD_NA  # a masked C: every missing field is pd.NA
    if vtag == L.UTF8:
        # A.4 A4-E (R-A4-20, D-1): a str field. Under `C = object` the row hands the UDF each value's own object
        # (the column's missing kind: a `str` column's nan, an object column's None, a `string` column's pd.NA);
        # under a str-family common dtype every missing value is that dtype's own NA object. A dictionary-encoded
        # str field (`category<str>`) is not modelled (OQ-E3).
        if tag == L.DICT:
            raise A.refuse("a `category` string field (dictionary-encoded str) is not modelled on the engine str lane "
                           "yet", reason="binding-not-modelled", column=key)
        if col.null_count and ck != "object":
            # THE row rule: the missing value is `C.na_value` (`R.missing_kind_of`), never read off C's NAME (pandas
            # 2.2's `string[pyarrow_numpy]` is NAMED `string` and hands nan)
            mk = R.missing_kind_of(C)
            if _status._fault() == "missing_kind_by_dtype_name":  # mutant: the kind keyed on the dtype's name
                mk = {"str": L.AS_NAN_FLOAT, "string": L.AS_PD_NA}.get(ck)
            if mk not in (L.AS_NAN_FLOAT, L.AS_PD_NA):
                raise A.refuse(f"a str field with a missing row under the common row dtype {ck} has no model",
                               reason="binding-not-modelled", column=key)
            col = NormalizedColumn(col.name, col.type_tag, mk, col.length, col.null_count, col.data, col.validity,
                                   col.offsets, col.dictionary, col.aux, col.source_dtype, dict(col.extra))
        return col, _str_lane(col, key, None)
    if vtag in _INT_TAGS and tag != L.DICT and ck == "float64":
        # OQ1 (a): an int column under the common row dtype float64 (D-1 admits NumPy ints only there). pandas hands
        # the UDF the row of ONE float64 array (`FrameColumnApply.series_generator` -> `BlockManager._interleave`:
        # `result[rl.indexer] = arr`, NumPy's int -> float64 assignment cast); `astype` runs the same cast loop, so
        # every value -- past 2**53, uint64 included -- is the double pandas builds, and the field is a float field
        col = _int_field_as_float64(col, key)
        tag = vtag = col.type_tag
    if vtag in _INT_TAGS:
        scalar = "int"
    elif vtag in (L.FLOAT32, L.FLOAT64):
        scalar = "float"
    elif vtag == L.BOOL:
        scalar = "bool"
    else:
        raise A.refuse(f"wire type tag {vtag} has no K2 field lane", reason="binding-not-modelled", column=key)
    if na_row and scalar == "float" and tag != L.DICT:
        # C._from_sequence: a masked float's real NaN (mask False) is re-canonicalised to pd.NA like a missing slot
        import numpy as np

        vals = np.frombuffer(col.data, dtype="<f4" if tag == L.FLOAT32 else "<f8", count=col.length)
        nan = np.isnan(vals)
        if nan.any():
            valid = (np.unpackbits(np.frombuffer(bytes(col.validity), dtype=np.uint8), bitorder="little",
                                   count=col.length).astype(bool)
                     if col.validity is not None else np.ones(col.length, dtype=bool))
            if _status._fault() != "k2_mask_only":  # mutant (V-A2-6 mask-only): the real NaN stays a value
                valid = valid & ~nan
            miss = ~valid
            col = NormalizedColumn(col.name, col.type_tag, L.AS_PD_NA, col.length, int(miss.sum()), col.data,
                                   mask_to_validity(miss) if miss.any() else None, col.offsets, col.dictionary,
                                   col.aux, col.source_dtype, dict(col.extra))
    if col.null_count == 0 or _status._fault() == "annotation_lanes":
        return col, scalar
    mk = col.missing_kind
    if na_row and mk != L.AS_PD_NA and _status._fault() != "per_column_kind":
        mk = L.AS_PD_NA  # THE row rule: under a masked C every missing field is C.na_value (pd.NA)
        col = NormalizedColumn(col.name, col.type_tag, mk, col.length, col.null_count, col.data, col.validity,
                               col.offsets, col.dictionary, col.aux, col.source_dtype, dict(col.extra))
    if ck != "object" and not na_row and mk != L.AS_NAN_FLOAT:
        raise _errors().WasmInternalError(f"field {key!r}: a missing row under the row dtype {ck} (none is admitted)")
    if _status._fault() == "per_column_kind" and na_row:
        mk = L.AS_NAN_FLOAT  # mutant: the missing kind from the column's own dtype, not from C
        col = NormalizedColumn(col.name, col.type_tag, mk, col.length, col.null_count, col.data, col.validity,
                               col.offsets, col.dictionary, col.aux, col.source_dtype, dict(col.extra))
    if mk == L.AS_NAN_FLOAT and scalar == "float":
        return col, scalar  # a missing row IS a float nan value
    if mk == L.AS_NONE:
        return col, f"{scalar} | None"
    if mk == L.AS_PD_NA:
        return col, f"{scalar} | NA"
    raise A.refuse(f"a {scalar} field whose missing row is observed as kind {mk} (a float nan under a common row "
                   f"dtype {ck}) has no model in an `{scalar}` lane", reason="binding-not-modelled",
                   column=key)


def _observed_signature(udf: "WasmUdf", rec: "_kv.Record | None") -> Any:
    """The signature of the function as OBSERVED in the call's record (its code, defaults and kwdefaults; a `@wasm`
    wrapper's raw function), so the constants and the module of one call come from ONE observation."""
    import inspect

    if rec is None:
        return inspect.signature(udf.python_fn)
    binding, raw = _kv.inner_of(rec.obs)
    st = raw if binding is not None and len(raw) > 4 else rec.obs
    if len(st) < 5:
        return inspect.signature(udf.python_fn)
    f = st[0]
    if "__wrapped__" in f.__dict__ or "__signature__" in f.__dict__:
        # `inspect.signature` follows `__wrapped__` / honours `__signature__` (a decorated function): its answer, as
        # before (such a function is not a compile unit of its own; its constants only order the refusals)
        return inspect.signature(udf.python_fn)
    g = types.FunctionType(st[1], f.__globals__, f.__name__, st[2], f.__closure__)
    g.__kwdefaults__ = st[3]
    return inspect.signature(g)


def _constants(udf: "WasmUdf", args: tuple, kwargs: dict, rec: "_kv.Record | None" = None) -> tuple[list, list[str]]:
    """The batch constants (every parameter after the column): bound by the kernel's own signature, each an EXACT
    int / float / bool (E-A: `type(v) is`, never `isinstance`; numpy scalars are refused naming the parameter).
    `rec`: the call's record (the defaults are the observed ones)."""
    caught = None
    try:
        sig = _observed_signature(udf, rec)
        bound = sig.bind(None, *args, **kwargs)
    except TypeError as e:
        caught = e  # (the message is formatted after the handler)
    if caught is not None:
        e, caught = caught, None
        try:
            raise _refuse(f"engine=wasm: `{udf.name}`: {e}", "binding-not-modelled") from None
        finally:
            e = None
    bound.apply_defaults()
    names = list(sig.parameters)[1:]
    slots, lanes = [], []
    for nm in names:
        v = bound.arguments[nm]
        t = type(v)
        if t is bool:
            slots.append(L.ArgSlot(L.BOOL, v))
            lanes.append("bool")
        elif t is int:
            if not -2**63 <= v < 2**63:
                raise _refuse(f"engine=wasm: constant `{nm}` = {A.int_text(v)} does not fit int64 (an int beyond int64 is not supported yet)",
                              "argument-not-exact", parameter=nm)
            slots.append(L.ArgSlot(L.INT64, v))
            lanes.append("int")
        elif t is float:
            slots.append(L.ArgSlot(L.FLOAT64, v))
            lanes.append("float")
        elif t is str:
            # A.4 A4-E (R-A4-21): a `utf8` batch constant, encoded STRICTLY (a lone surrogate is refused at the
            # boundary naming the parameter, spine N-7 / R-A4-10); a `str` subclass is not exact (E-A)
            caught = None
            try:
                b = v.encode("utf-8")
            except UnicodeEncodeError as e:
                caught = e  # (refused after the handler, naming the parameter)
            if caught is not None:
                e, caught = caught, None
                try:
                    raise _refuse(f"engine=wasm: constant `{nm}` holds a lone surrogate, which is not valid UTF-8 (refused "
                                  "at the boundary, never replaced)", "argument-not-exact", parameter=nm) from None
                finally:
                    e = None
            slots.append(L.ArgSlot(L.UTF8, b))
            lanes.append("str")
        else:
            raise _refuse(f"engine=wasm: constant `{nm}` is a {t.__module__}.{t.__qualname__}, not exactly int / float / "
                          "bool (a batch constant crosses as one of those three)", "argument-not-exact", parameter=nm)
    return slots, lanes


def _skip_column(col: NormalizedColumn, skip_mask: Any) -> NormalizedColumn:
    """D-M3-4: the SKIPPED rows (pandas `na_action="ignore"`: `isna`; polars `skip_nulls`: null) as 0 validity bits
    of a NONE_POSSIBLE column -- the kernel never calls the body on them."""
    validity = mask_to_validity(skip_mask)
    nc = int(skip_mask.sum()) if hasattr(skip_mask, "sum") else sum(skip_mask)
    return NormalizedColumn(col.name, col.type_tag, L.NONE_POSSIBLE, col.length, nc, col.data, validity, col.offsets,
                            col.dictionary, col.aux, col.source_dtype, dict(col.extra))


# ------------------------------------------------------------------------------------------ WasmUdf
class _Derived:
    """What the engine derives from ONE observation of the function a UDF calls (`_kernel_validity`'s record payload):
    its compile unit (`name`, `source`, located from the observation's own code), the module bytes it records for a
    pickle (`bytes`), why its kind is undetermined, its G-A1 shadow inputs. The engine modules, the compiler's
    refusals and the kind are the record's remembered decisions (`Record.verdict` / `remember`)."""

    __slots__ = ("name", "source", "parts", "bytes", "kind_why", "shadow_in", "located")

    def __init__(self, obs: tuple):
        self.name = self.source = None
        self.parts: tuple | None = None  # `bound_unit`'s (function, own text) per unit function
        self.located = None  # (the observed code, `_Located`): THE one read of the text (`_located`)
        self.bytes: dict = {}
        self.kind_why = ""
        self.shadow_in = None


def _observe(fn: Any) -> tuple:
    """THE one read of the called function's state per call (`_kernel_validity.observe`, with a `@wasm` wrapper's
    binding and raw function)."""
    return _kv.observe_unit(fn, _inner)


# every live UDF, for the fork hook (`_after_fork_in_child`): its lock is re-initialised in the child
_UDF_REGISTRY: "weakref.WeakSet" = weakref.WeakSet()


def _strict_needed(udf: Any, fallback: str | None, skip_nulls: bool, fuel: int | None) -> bool:
    """`WasmUdf.under`'s decision, shared by the local UDF and a shipment's sealed worker (#638): does
    handing `udf` to an engine with these options need its strict view? The options are validated as on every other
    path; a conflicting `fuel` / `skip_nulls` raises. A module function, not a method, so no method name is added to
    `WasmUdf` (a local subclass dispatches exactly what it did); its statements are `under`'s own, in its order."""
    mode = _fallback_mode(fallback) if fallback is not None else None
    if (fuel is not None and fuel != udf.fuel) or (not skip_nulls and udf.skip_nulls):
        raise ValueError(f"engine=wasm: `{udf.name}` is already a WasmUdf (fuel={udf.fuel!r}, skip_nulls="
                         f"{udf.skip_nulls!r}); the engine's fuel={fuel!r} / skip_nulls={skip_nulls!r} conflict "
                         "with it -- set the options on one of them")
    if mode != "raise" or udf.fallback == "raise":
        return False
    return True


class WasmUdf:
    """`wasm(f)` on an undecorated function (N-3) -- and the engine object of a `@wasm` kernel: a K1 element
    kernel applied element-wise over a pandas / polars Series (the vectorize model, D-14), one batch crossing per
    chunk. Picklable (user decision 2026-10-19): the kernel source, the options and the compiled engine modules
    travel; another process reuses the bytes (or recompiles from the source when its compiler differs)."""

    def __init__(self, fn: Callable | None, *, fallback: str | None = None, skip_nulls: bool = True,
                 fuel: int | None = None, _name: str | None = None, _source: str | None = None,
                 _parts: tuple | None = None):
        self.python_fn = fn
        self.fallback = _fallback_mode(fallback)
        self.skip_nulls = bool(skip_nulls)
        self.fuel = fuel
        self._name = _name or getattr(fn, "__name__", None)
        # THE derived caches: `_kernel_validity`'s per-callable store, one record per observation of the function;
        # shared by the strict view (`under`). A rebuilt (unpickled) UDF starts from its pickled source.
        self._verdicts = _kv.Verdicts(_Derived)
        if _source is not None:  # (with its parts: the unit's functions, each proven in its own namespaces)
            d = self._verdicts.record(_observe(fn)).payload
            d.name, d.source, d.parts = self._name, _source, _parts
        self._lock = _process_lock()
        _UDF_REGISTRY.add(self)
        self.compiles = 0
        self.batch_crossings = 0
        self.batch_rows = 0
        self.last_batch_meta: list = []
        self.last_timing: dict = {}
        self.fallbacks = 0
        self.last_fallback_reason: str | None = None
        self._fallback_warned: set = set()  # the reasons this UDF has already warned about (once per (kernel, reason))
        self.kind_why = ""  # why `kernel_kind()` is `undetermined` (review fold S1)
        if fn is not None:
            try:
                self.__wrapped__ = fn
                self.__name__ = fn.__name__
                self.__doc__ = fn.__doc__
            except AttributeError:  # pragma: no cover
                pass

    @property
    def name(self) -> str:
        return self._name or "?"

    @property
    def entry_kind(self) -> str | None:
        """The kind the ENTRY fixed for this UDF ("K1": it calls the function once per element, so every refusal's
        oracle is that element-wise call), or None: the kind is read from the function (`kernel_kind`). Set once, at
        construction, by an entry that builds the element-wise call itself (`remote.WorkerUdf` from its shipment's
        `kind`); a bare `wasm(f)` never has one."""
        return self.__dict__.get("_entry_kind")

    def __repr__(self) -> str:
        return f"<pythscribe WasmUdf {self.name}>"

    def under(self, *, fallback: str | None = None, skip_nulls: bool = True, fuel: int | None = None) -> "WasmUdf":
        """r2 S2: this UDF handed to an engine whose options are (`fallback`, `skip_nulls`, `fuel`) -- e.g.
        `s.map(wasm(f), engine=wasm(fallback="raise"))`. The options are validated exactly as on every other path
        (`_fallback_mode`); the strict mode WINS (either side's `fallback="raise"` refuses); a conflicting `fuel` /
        `skip_nulls` is refused (ValueError), never silently dropped. Returns this UDF, or its strict view (one per
        UDF: the same compile cache, its own counters)."""
        if not _strict_needed(self, fallback, skip_nulls, fuel):
            return self
        with self._lock:
            v = self.__dict__.get("_strict_view")
            if v is None:
                v = WasmUdf.__new__(WasmUdf)
                v.__dict__.update(self.__dict__)  # shares the derived caches (`_verdicts`) and `_lock`
                v.fallback = "raise"
                v.compiles = v.batch_crossings = v.batch_rows = v.fallbacks = 0
                v.last_batch_meta, v.last_timing, v.last_fallback_reason = [], {}, None
                v._fallback_warned = set()
                v.__dict__.pop("_strict_view", None)
                _UDF_REGISTRY.add(v)
                self.__dict__["_strict_view"] = v
        return v

    # ---- THE kernel-validity authority (`pythscribe._kernel_validity`)
    def _current(self) -> "_kv.Record":
        """The record for the function as it is NOW: ONE observation (`_observe`: the code, defaults, kwdefaults and
        closure cells of the called function, and of a `@wasm` wrapper's binding and raw function), and the record the
        authority keeps for exactly that observation (a fresh one, derived from the observation's own objects, when
        anything differs or after a `fork`). Every entry takes ONE record per call and passes it to every reader:
        the compile unit, the shadow gate, the constants, the modules, the shipped bytes, the kind, the scalar memo.
        The compiler identity is the second key of every remembered decision (`Record.verdict`)."""
        return self._verdicts.record(_observe(self.python_fn))

    @property
    def _source(self) -> str | None:
        return self._current().payload.source

    @property
    def _bytes(self) -> dict:
        return self._current().payload.bytes

    @property
    def _kernels(self) -> "_KernelView":
        return _KernelView(self._current())

    @property
    def _shadow_state(self) -> tuple | None:
        return self._current().proof

    def _admitted(self, rec: "_kv.Record", key: tuple) -> "_Kernel | None":
        """A remembered engine module of `rec` for `key`, if it may run now (`Record.verdict`: built by the compiler
        this process would use NOW; a verified engine artifact; or, when no compiler is usable now, bytes a compiler
        made, which are then the artifact). A module from ANOTHER compiler is compiled again."""
        k = rec.verdict(("K",) + key, _usable_compiler_identity())
        if k is _kv.MISS and _status_fault() == "kernel_key_without_lanes":  # control: the input signature ignored
            k = next((v for kk, (i, kind, v) in rec.entries.items() if kk[:1] == ("K",) and kk[1:2] != ("K2",)
                      and len(key) and key[0] != "K2"), _kv.MISS)
        return None if k is _kv.MISS else k

    # ---- the compile unit and its modules
    def _unit(self, rec: "_kv.Record | None" = None) -> tuple[str, str]:
        """(name, source) of the compile unit of `rec` (default: the current record), derived once per record from
        the record's OWN observation (never a second read of the function)."""
        rec = rec if rec is not None else self._current()
        d = rec.payload
        if d.source is None:
            n, s, parts = bound_unit(self.python_fn, rec.obs, d)
            d.name, d.source, d.parts = n, s, parts
            self._name = n
        return d.name, d.source

    # ---- G-A1 (#493a A-M3b) on the engine lane: the module-shadow gate
    # The engine module is compiled from the function's OWN source, so a rebinding of a name the WASM lowering fixes
    # (`def abs`, `builtins.round = f`, `math = numpy`, `math.exp = f`) is invisible to it, while CPython honours it at
    # CALL time. `kernel` / `kernel_k2` -- the only producers of an executable engine module, which every entry (K1 map
    # / polars / `udf.scalar`, K2 rows, the K2 AOT artifact) reaches -- run this gate FIRST, before their module
    # cache, on every call: a binding not proven to be the interpreter's own (`_binding_proof`, through the record:
    # `Record.bindings`) is a COMPILE refusal (`kernel-not-compilable`), so by default the CPython oracle runs with
    # its warning, and under `fallback="raise"` the call raises `WasmEngineRefusal`.
    def _shadow_fn(self, rec: "_kv.Record") -> Any:
        """The function whose namespaces the kernel's names resolve in: a `@wasm` kernel's raw function (what the
        wrapper lane checks), else the observed def."""
        binding, raw = _kv.inner_of(rec.obs)
        if binding is not None and binding.kernel_source:
            return raw[0] if raw else binding.python_fn
        return rec.obs[0]

    def _shadow_inputs(self, rec: "_kv.Record | None" = None, query: bool = False) -> tuple:
        """(the function whose namespaces the kernel's names resolve in, the kernel's binding inventory) (#634: the
        inventory is the COMPILER's: the `pyths.bindings` section of the record's modules, all equal, else the
        compiler's answer for the compile unit, remembered from this process's compile of it or, with `query`, asked
        (`bindings_payload`); never computed in this process).

        An unobtainable compile unit (no source, a stale or unbindable text: `_unit`'s refusal) PROPAGATES to the
        consumer, which refuses or routes it under its fallback: no source can be proven, so nothing is admitted on
        it, and the consumer never reads the source a second time to find one. `_DEFERRED` is returned only when the
        unit WAS read, no inventory exists yet AND a compile follows (`query` False: that compile answers it,
        `_bind_inventory` for a module, `_after_refusal` for a refusal, so no extra compiler spawn). A terminal
        consumer (`query`: the pickle gate) never gets `_DEFERRED`: with neither a module nor a compiler answer it
        gets a refused inventory."""
        rec = rec if rec is not None else self._current()
        d = rec.payload
        inp = d.shadow_in
        if inp is not None:
            return inp
        source = d.source  # the record's unit when it holds one (its one read; no call, no fault lookup per call)
        if source is None and _status_fault() == "unit_unavailable_deferred":  # control: the pre-fix `None`
            D = _errors()
            try:
                _, source = self._unit(rec)
            except (D.WasmEngineRefusal, SyntaxError):
                return _DEFERRED
        elif source is None:
            _, source = self._unit(rec)  # the first read (a refusal propagates: never "nothing to prove")
        mods = [v[2] for v in list(d.bytes.values())] if d.bytes else None
        if mods:
            invs = [authenticated_module_inventory(m, source) for m in mods]
            inv = invs[0] if all(i == invs[0] for i in invs) else _bproof.refused(
                "the recorded modules of this kernel carry different binding inventories")
        else:
            # the compiler's answer for the unit: remembered from this process's compile of it (`compile_engine`
            # writes it from the same run, also when the compile refuses), else asked only where no compile follows
            # (`query`: the pickle gate)
            payload = _bproof.known_payload(source)
            if payload is None:
                if not query:
                    return _DEFERRED
                payload = bindings_payload(source)
                if payload is None:
                    if _status_fault() == "pickle_inventory_deferred":  # control: the pre-fix deferral
                        return _DEFERRED
                    # a TERMINAL consumer (`query`: no compile follows) with neither a module nor a compiler answer:
                    # the bindings cannot be listed, so nothing is admitted (not remembered: a compiler may become
                    # usable later in this process)
                    return (self._shadow_fn(rec), _bproof.refused(
                        "no usable compiler can list them (`pyths compile --engine-bindings`) and no compiled "
                        "module of this kernel records them"))
                _bproof.remember_payload(source, payload)
            inv = _bproof.parse_inventory(payload, source)
        inp = d.shadow_in = (self._shadow_fn(rec), inv)
        return inp

    def _proof_unit(self, rec: "_kv.Record", inp: tuple) -> tuple:
        """The pairs `Record.bindings` proves: one `(function whose OWN namespaces its names resolve in, inventory)`
        per function of the compile unit -- the kernel (`inp[0]`) and each helper `bound_unit` compiled with it
        (`d.parts`, e5rows N1: a helper's global reads resolve in ITS globals and ITS `__builtins__`, the
        `func_builtins` fixed when it was made). The inventory is #634's, the COMPILER's for the whole unit (`inp[1]`;
        the compiler records one per compile unit): every name a helper's text reads is in it, so each function is
        proven for at least its own reads, never fewer (a name only another unit function reads is proven in that
        helper's namespaces too, a refusal at worst)."""
        parts = rec.payload.parts
        if parts is None and _status_fault() != "unit_parts_unchecked":  # (control: a unit without parts proved
            # on the kernel's namespaces, as the remote worker did before it carried them)
            # every writer of a record's unit stores its parts with it (`WasmUdf._unit`, `remote.WorkerUdf._unit`,
            # `_rebuild_udf`); a unit without them cannot say which functions to prove, so nothing is admitted on it
            raise _refuse(f"engine=wasm: `{self.name}`: the compile unit was bound without the functions it compiles, "
                          "so their bindings cannot each be proven in their own namespaces; refused rather than "
                          "proving the kernel's only", "kernel-not-compilable")
        if not parts or _status_fault() == "helper_proof_kernel_only":  # (control: the kernel's namespaces only)
            return (inp,)
        return (inp,) + tuple((h, inp[1]) for h, _ in parts[1:])

    def _bind_inventory(self, rec: "_kv.Record", data: bytes, source: str) -> None:
        """#634: the module about to be remembered (and run) must carry the inventory the gate proves: its OWN
        `pyths.bindings` section (`_binding_proof.module_inventory`, the source it records equal to this unit's).
        When the gate had none (no compiler answered before this module existed: a shipped or prebuilt module), the
        module's inventory becomes the gate's and the gate runs now; when it had one, they must be equal."""
        inv = authenticated_module_inventory(data, source)
        d = rec.payload
        late = d.shadow_in is None  # the gate had no inventory before this module (its compile answered it)
        inp = d.shadow_in if not late else self._shadow_inputs(rec)
        if inv[0][:1] == (_bproof.REFUSED,) and inp is not _DEFERRED and inp[1][0][:1] != (_bproof.REFUSED,):
            # #640: the gate holds the compiler's inventory, the module's record is refused (rewritten or stale):
            # the module is not run, a refusal like any unproven binding (auto: the CPython oracle runs)
            raise _refuse(f"engine=wasm: `{self.name}`: {inv[1][0]}; the module is not run (binding-check)",
                          "kernel-not-compilable")
        if inp is _DEFERRED:  # no answer but the module's own record (a module no compile of this process made)
            d.shadow_in = (self._shadow_fn(rec), inv)
        elif inp[1] != inv and _status_fault() != "module_inventory_unchecked":
            raise _errors().WasmInternalError(
                f"engine module of `{self.name}` carries another binding inventory than the one its bindings were "
                "proven against; refused (never run with unproven bindings)")
        if late:
            self._shadow_gate(rec=rec)

    def _shadow_gate(self, pickling: bool = False, rec: "_kv.Record | None" = None) -> tuple[str, str] | None:
        """Raise the G-A1 compile refusal when a binding the lowered bytes implement is not PROVEN to be the
        interpreter's own NOW (`Record.bindings` -> `_binding_proof`), or when the compile unit cannot be obtained
        (its refusal propagates). `pickling` (from `__reduce__`): the same verdict, worded for the pickle -- the
        fallback does not help there, because the pickle carries the source only and the rebuilt oracle would not
        see the binding either. Returns the compile unit `(name, source)` whose bindings were proven (the record's
        one read of it: a pickle carries exactly this), or None when the proof is deferred to the compile that
        follows (`_DEFERRED`, the call path only)."""
        rec = rec if rec is not None else self._current()
        D = _errors()
        caught = None
        try:
            inp = self._shadow_inputs(rec, query=pickling)
        except D.WasmEngineRefusal as e:
            caught = e  # (decided after the handler)
        if caught is not None:
            e, caught = caught, None
            try:
                if not pickling:
                    with _AS_CAUGHT:  # the call path: the entry's fallback authority routes it, as the compile's own
                        _RETHROW(e)
                raise _refuse(f"engine=wasm: `{self.name}`: {e}; a pickled UDF carries the source whose bindings were "
                              "proven, and none could be read, so nothing is pickled (whatever `fallback` is)",
                              e.reason) from None
            finally:
                e = None
        if inp is _DEFERRED:
            if pickling and _status_fault() not in ("pickle_inventory_deferred", "unit_unavailable_deferred"):
                raise D.WasmInternalError(f"engine=wasm: `{self.name}`: the pickle gate was deferred; refused")
            return None
        problem = rec.bindings(self._proof_unit(rec, inp), D.prove_bindings, D.module_shadow_problem)
        if problem is None:
            return rec.payload.name, rec.payload.source
        if pickling:
            raise _refuse(f"engine=wasm: `{self.name}`: {problem}; a pickled UDF carries the function's own source "
                          "only, so the binding would not travel and the unpickled UDF (its kernel AND its CPython "
                          "oracle) would compute without it (binding-check). Refused to pickle, whatever `fallback` is. Remove "
                          "or rename the module binding, or pickle the raw function instead",
                          "kernel-not-compilable")
        raise _refuse(f"engine=wasm: `{self.name}`: {problem}; the WASM kernel is compiled from the function's own "
                      "source and would not see that binding, so it cannot run this program (binding-check). Remove or "
                      "rename the module binding, or drop `fallback=\"raise\"` (the CPython oracle then runs, with "
                      "a warning)",
                      "kernel-not-compilable")

    def kernel(self, lanes: list[str], observed: str | None = None, rec: "_kv.Record | None" = None) -> _Kernel:
        """The engine module for `lanes`; `observed` (the adapters pass it) says where the column lane came from, so
        a compile refusal names the OBSERVED lane, not just the compiler's slot message (review r1 S5). `rec` is the
        call's record (default: observed now)."""
        rec = rec if rec is not None else self._current()
        self._shadow_gate(rec=rec)  # G-A1, per call (outside the try: a module shadow is not an observed-lane refusal)
        caught = cause = None
        try:
            return _entered(self._kernel(lanes, rec))
        except BaseException as e:
            caught = e  # (classified after the handler: `isinstance` / `getattr` / `str` dispatch on its class)
        try:
            D = _errors()
            e = caught
            if isinstance(e, D.WasmEngineRefusal) and getattr(e, "reason", None) in _LANE_REASONS and lanes:
                caught, cause = _refuse(f"{e} -- {self._observed_note(lanes, observed, rec)}", e.reason), e
            self._after_refusal(caught, rec)  # (after the handler: the proof reads the program's bindings)
            if cause is not None:
                raise caught from cause
            raise caught
        finally:
            # (as the handler's own `del e`: the frame stops holding the exception whose traceback holds the frame,
            # so a refused call leaves no reference cycle for the cyclic collector)
            caught = cause = e = None

    def _observed_note(self, lanes: list[str], observed: str | None, rec: "_kv.Record | None" = None) -> str:
        """`x` is observed as `float` (<where>); the kernel is compiled for the observed lanes (D-11), so a `-> T`
        annotation must hold the result computed from them."""
        try:
            src = (rec if rec is not None else self._current()).payload.source
            fn = ast.parse(src or "").body[0]
            names = [a.arg for a in fn.args.posonlyargs + fn.args.args]
        except (SyntaxError, IndexError, AttributeError):
            names = []
        parts = [f"`{n}` is observed as `{ln}`" for n, ln in zip(names, lanes)] or [f"the lanes are {lanes}"]
        where = f" ({observed})" if observed else ""
        return (f"the kernel is specialised to the OBSERVED lanes: {parts[0]}{where}"
                + "".join(f", {x}" for x in parts[1:])
                + "; annotate the parameters / return to what the column actually holds (e.g. `-> float` for a "
                  "float lane)")

    def _kernel(self, lanes: list[str], rec: "_kv.Record | None" = None) -> _Kernel:
        _always_refuse_mutant(self)
        key = tuple(lanes)
        rec = rec if rec is not None else self._current()
        k = self._admitted(rec, key)
        if k is not None:
            return k
        with self._lock:
            k = self._admitted(rec, key)  # (the SAME record: a second observation would be another call's)
            if k is not None:
                return k
            name, source = self._unit(rec)  # (one record: its key, its source and its modules belong together)
            t0 = time.perf_counter_ns()
            data, ident = self._shipped_bytes(key, source, rec)
            if data is None:
                data, built, ident = compile_engine(name, source, lanes, with_identity=True)
                if built:
                    self.compiles += 1
            k = _Kernel(data, name, self.fuel)
            if k.lanes != list(lanes):
                raise _errors().WasmInternalError(f"engine module of `{name}` was built for {k.lanes}, asked {lanes}")
            self._bind_inventory(rec, data, source)
            rec.payload.bytes[key] = (ident, source_sha256(source), data)
            rec.remember(("K",) + key, ident, _kv.ADMIT, k)
            self.last_timing["compile_ns"] = time.perf_counter_ns() - t0
            return k

    def kernel_k2(self, params: list[str], fingerprint: str, rec: "_kv.Record | None" = None) -> _Kernel:
        """Spine M4: the K2 engine module for the batch row `params` (the fields `row[<key>]: <lane>`, then the
        constants), compile-on-first-call keyed by the input-schema `fingerprint` (R-A1-10). A `@wasm` UDF whose
        verified ENGINE ARTIFACT (`@wasm(signature=...)`, built by `python -m pythscribe.build`) carries exactly these
        params runs it: no compile (V-A1-4)."""
        rec = rec if rec is not None else self._current()
        self._shadow_gate(rec=rec)  # G-A1, per call, before the cache and the AOT artifact (both were built from the source)
        try:
            return _entered(self._kernel_k2(params, fingerprint, rec))
        except BaseException as e:
            caught = e
        try:
            self._after_refusal(caught, rec)  # (after the handler: the proof reads the program's bindings)
            raise caught
        finally:
            caught = None  # (no frame <-> traceback cycle: as `kernel`)

    def _after_refusal(self, e: BaseException, rec: "_kv.Record") -> None:
        """#634: a compile refusal raised while the gate had no inventory (the compile was the first to ask the
        compiler): when the refusing run answered the inventory (`compile_engine` remembers the compiler's answer
        for the unit, also when it refuses), the gate runs now and a binding that is not the interpreter's own is the
        refusal reported (the shadow takes precedence, as when the gate knew the inventory before the compile).
        A refusal that left no answer (`compiler-unavailable`: no compiler ran) gives the gate nothing it did not
        have before the compile, so it is not re-run (its answer would be the same deferral); the refusal itself
        propagates. Nothing is remembered: the next call asks for a compiler again."""
        d = rec.payload
        if d.shadow_in is None and (d.bytes or _bproof.known_payload(d.source) is not None) \
                and isinstance(e, _errors().WasmEngineRefusal):
            self._shadow_gate(rec=rec)

    def _kernel_k2(self, params: list[str], fingerprint: str, rec: "_kv.Record") -> _Kernel:
        _always_refuse_mutant(self)
        key = ("K2", tuple(params), fingerprint)
        k = self._admitted(rec, key)
        if k is not None:
            return k
        with self._lock:
            k = self._admitted(rec, key)
            if k is not None:
                return k
            name, source = self._unit(rec)
            t0 = time.perf_counter_ns()
            data, ident, artifact = self._engine_artifact(params, rec), "", True
            if data is None:
                artifact = False
                data, ident = self._shipped_bytes(key, source, rec)  # the pickle contract, as K1's
            if data is None:
                data, built, ident = compile_engine(name, source, [], spec=f"{name}@row:" + ";".join(params),
                                                    fingerprint=fingerprint, with_identity=True)
                if built:
                    self.compiles += 1
            k = _Kernel(data, name, self.fuel)
            _status = _st()

            if k.lanes != list(params) and _status._fault() != "k2_row_unchecked":
                # the read set is BOUND to the executing module (D-M4-2): its row spells the fields it reads
                raise _errors().WasmInternalError(f"engine module of `{name}` is the row kernel {k.lanes}, but the "
                                                  f"batch reads {params}; refused (never run on the wrong columns)")
            self._bind_inventory(rec, data, source)
            rec.payload.bytes[key] = (ident or _safe_identity(), source_sha256(source), data)
            rec.remember(("K",) + key, None if artifact else ident, _kv.ADMIT, k)  # (an artifact: no compiler made it)
            self.last_timing["compile_ns"] = time.perf_counter_ns() - t0
            return k

    def _engine_artifact(self, params: list[str], rec: "_kv.Record | None" = None) -> bytes | None:
        """The verified engine artifact of a `@wasm(signature=...)` UDF, iff its batch row is exactly `params`
        (D-M4-6); else None (compile on first use -- never a scalar-path fallback for engine=wasm, I-17). Reached only
        after `_unit(rec)`, which refuses a binding whose raw function is not the observed state the artifact's text
        was located from (`_binding_source`)."""
        _status = _st()

        if _status._fault() == "engine_artifact_ignored":
            return None  # mutant (V-A1-4): the pre-built engine module is never used
        rec = rec if rec is not None else self._current()
        binding = _kv.inner_of(rec.obs)[0]
        info = getattr(binding, "engine_artifact", None)
        if info is None:
            return None
        try:
            data = info.wasm.read_bytes()
            from ..runtime import abi as _abi

            row = (_abi.exports_table(_abi.read_abi_section(data)) or {}).get(BATCH_PREFIX + self.name)
        except Exception:  # noqa: BLE001 -- an unreadable artifact is no artifact (compile on first use)
            return None
        if row is None or row.get("kernel") != "K2" or list(row.get("params", [])) != list(params):
            return None
        return data

    def kernel_kind(self) -> str:
        """Spine M4 D-M4-8: the kernel's static kind for the wrapper's routing -- `K2` when the compiler's projection
        reads >= 1 field of the first parameter (or refuses a `pandas.Series` attribute of it: only a row has one),
        `either` when the first parameter is unused (both oracles agree: a constant), `K1` when the projection
        refused the first parameter as a row -- read from `kind_source` (the bound text; a lambda located and
        projected in def form, review fold S1). An entry that fixed the kind (`entry_kind`) decides it first. Any other outcome (no locatable / bound text, a called attribute of
        the first parameter `role-undetermined`, no compiler to ask) is `undetermined` (`kind_why` says why), and
        `derive_entry` REFUSES it (R-A1-11 fail-closed): an undetermined kind never defaults to an entry. Remembered
        per record (except `compiler-unavailable`: the projection may be askable later)."""
        fixed = self.entry_kind
        if fixed is not None and _st()._fault() != "engine_entry_kind_ignored":  # (control: the entry's kind unread)
            self.kind_why = ""
            return fixed  # the entry decided it: nothing is read from the text, nothing is remembered
        rec = self._current()
        D = _errors()
        try:
            here = _usable_compiler_identity()
        except D.WasmEngineRefusal:  # (`_usable_compiler_identity` raises only a replacement)
            # #636: the compiler was replaced: no kind a compiler read is consumed (an identity no record holds), and
            # the projection below refuses `compiler-unavailable` exactly as with no compiler (the annotation rule)
            here = "\0replaced"
        held = rec.verdict(("kind",), here)
        if held is not _kv.MISS:
            self.kind_why = rec.payload.kind_why
            return held
        _status = _st()

        cache, undetermined = True, False
        self.kind_why = ""
        try:
            if _status._fault() == "kind_default_open":
                # mutant (review r1 S1): the pre-fix kind reader -- the compile unit's text only (a lambda is
                # refused IC-3b before any projection) and every unmapped refusal propagates
                name, src = self._unit(rec)
            else:
                name, src = (self._unit(rec) if rec.payload.source is not None
                             else kind_source(self.python_fn, rec.obs, rec.payload))
            fields, _ = project_kernel(name, src)
            k = "K2" if fields else "either"
        except D.WasmEngineRefusal as e:
            caught = e  # (classified after the handler: `getattr` / `str` dispatch on the exception's class)
        else:
            caught = None
        if caught is not None:
            e, caught = caught, None
            try:
                if getattr(e, "reason", None) == "row-attribute-collision":
                    k = "K2"
                elif getattr(e, "reason", None) in ("row-access-not-projected", "binding-not-modelled"):
                    k = "K1"
                elif _status._fault() == "kind_default_open":
                    with _AS_CAUGHT:
                        _RETHROW(e)
                else:
                    k, self.kind_why = "undetermined", f"{e} [{getattr(e, 'reason', None)}]"
                    # (nor one read from a REFUSED text: it holds only while that text stands, `_located`, so the
                    # next ask reads the text again; asked below)
                    cache = getattr(e, "reason", None) != "compiler-unavailable"
                    undetermined = True
                    # (asked after the handler, while its exception is held, as main asked it inside the handler:
                    # `inspect.signature` reads the user's callable)
                    if _declares_element(self.python_fn) and _status._fault() != "kind_annotation_ignored":
                        # r2 B2: the projection cannot read the kind (no compiler, or a method called directly on
                        # the first parameter), but the function DECLARES an element kernel: its first parameter is
                        # annotated with a scalar type (`x: int`, `s: str`, `x: float | None`), which a row (a
                        # pandas.Series) never is -- so the kind is K1 and the vectorize oracle `s.map(f)` is known
                        k, self.kind_why = "K1", ""
            finally:
                e = None
        if cache and undetermined and _text_refused(rec.payload):
            cache = False
        if cache:
            # (an `undetermined` kind read without a compiler is never cached; a kind read from the text alone --
            # the annotation rule -- holds for any compiler)
            rec.remember(("kind",), here, _kv.ADMIT, k)
            rec.payload.kind_why = self.kind_why
        return k

    def _shipped_bytes(self, key: tuple, source: str, rec: "_kv.Record | None" = None) -> tuple[bytes | None, str]:
        """THE pickle contract for shipped engine modules (user decision 2026-10-19, review r1 S2(c)). Shipped bytes
        are used only when they are BOUND to this UDF's source (their recorded sha256 is the source's; an unbound
        pair is refused at unpickle already, `_rebuild_udf`), and then:
          * this process has a compiler whose identity EQUALS the recorded one -> the bytes are reused;
          * it has a compiler with a DIFFERENT identity (another build, another file, another host: the identity is
            the binary's version + path + stat signature, `_identity_of`, so it is machine-local) -> the bytes are
            ignored and the source is recompiled;
          * it has NO usable compiler (none pinned, a version mismatch, or PYTHSCRIBE_NO_JIT) -> the bound bytes are
            returned, and their binding inventory is then refused by `authenticated_module_inventory` when the
            compiler cannot be asked for it (#640, owner decision 2026-12-08: an unauthenticated record admits
            nothing), so the kernel falls back / raises; under NO_JIT with a compiler present the bytes run
            (sandboxed: wasmtime, no imports; every call still goes through the ABI section + lane checks of
            `_Kernel`).
        Returns (bytes or None = compile, the identity to record)."""
        _status = _st()

        shipped = (rec if rec is not None else self._current()).payload.bytes.get(key)
        if shipped is None:
            return None, ""
        ident, sha, data = shipped
        if sha != source_sha256(source) and _status._fault() != "pickle_bytes_unbound":
            raise _errors().WasmInternalError(f"engine module of `{self.name}` for {list(key)} is not bound to this "
                                              "UDF's source (its sha256 differs); refused")
        here = _usable_compiler_identity()
        if here is None or here == ident or _status._fault() == "pickle_identity_trusted":
            return data, ident
        return None, ""

    # ---- the call (routing by shape, D-14)
    def __call__(self, data: Any = _NO_DATA, *args: Any, **kwargs: Any) -> Any:
        if data is _NO_DATA:  # `k(x=v)`: every argument by keyword
            if not kwargs or any(_shape(v) is not None for v in kwargs.values()):
                raise TypeError("WasmUdf.__call__() missing 1 required positional argument: 'data'")
            with _Run(self, "udf.scalar"):
                return self._uncompiled("binding-not-modelled", args, kwargs)
        kind = _shape(data)
        if kind == "pandas.Series":
            with _Run(self, "udf.series"):
                return map_series(self, data, args, kwargs, skip=False)
        if kind == "polars.Series":
            with _Run(self, "udf.polars"):
                return map_polars(self, data, args, kwargs)
        if kind == "pandas.DataFrame":
            with _Run(self, FRAME_ENTRY):
                derive_entry(self, kind)  # spine M4: a row kernel's entry, or `entry-unregistered` (whatever the opt-in)
                return apply_rows(self, data, args, kwargs)
        if kind is not None:
            with _Run(self, kind):  # (the shape is the record's entry: it has none of its own)
                derive_entry(self, kind)  # always raises: a polars DataFrame / an ndarray has no entry (no oracle)
        _granularity_note(self)
        with _Run(self, "udf.scalar"):
            return self._scalar(data, args, kwargs)

    def _uncompiled(self, key: str, args: tuple, kwargs: dict) -> Any:
        """A direct call with one value that the module's scalar export cannot take exactly: strict refuses it and runs
        nothing; by default the Python body answers it, with no warning."""
        if self.fallback == "raise":
            raise _refuse(f"engine=wasm: `{self.name}`: " + (
                "an argument is not exactly an int, a float or a bool of the declared type, so the compiled kernel would "
                "not see the value CPython sees" if key == "argument-not-exact" else
                "the compiled kernel cannot be called directly with a keyword argument, a str or None")
                + "; fallback=\"raise\" refuses such a call and does not run the Python body. Pass exact values by "
                  "position, call it on a Series, or drop fallback=\"raise\"", key)
        _ran_on_cpython(key)
        return _errors().run_body(_open_run(self), self.python_fn, args, kwargs)

    def _uncompiled_key(self, values: tuple, kwargs: dict) -> str:
        """Why `_uncompiled`: the binding first (a keyword; a `str` or `None` that is exactly what its parameter
        declares, or whose parameter declares nothing), then the values."""
        if kwargs:
            return "binding-not-modelled"
        if not _ONE_VALUE.issuperset(map(type, values)):
            return "argument-not-exact"
        known = self.__dict__.get("_declared")
        if known is None or known[0] is not self.python_fn:
            known = self.__dict__["_declared"] = (self.python_fn, _declared_types(self.python_fn))
        declared = known[1]
        for k, v in enumerate(values):
            word = r"\bstr\b" if type(v) is str else r"\b(None|Optional)\b" if v is None else ""
            if word and k < len(declared) and not re.search(word, declared[k]) and declared[k]:
                return "argument-not-exact"
        return "binding-not-modelled"

    def _scalar(self, data: Any, args: tuple, kwargs: dict) -> Any:
        """`udf.scalar`: one exact scalar call through the module's scalar export (same lanes); a call it cannot take
        exactly runs the Python body by default (#493a OD1(a)) and is refused under `fallback="raise"`
        (`_uncompiled`)."""
        allv = (data, *args)
        if kwargs or any(type(v) not in (int, float, bool) for v in allv):
            return self._uncompiled(self._uncompiled_key(allv, kwargs), allv, kwargs)
        key = tuple(type(v).__name__ for v in allv)
        fell, refused, ident = False, None, None
        rec = self._current()  # ONE observation for this call: the memo, the gate, the module and a new refusal
        caught = None
        try:
            # E3 / #620: the compiler's refusal for these types, remembered and VALIDATED (the shadow gate first)
            fell = self._scalar_verdict(key, rec)
            if not fell:
                ident = _usable_compiler_identity()  # what a refusal of this call is made under
                k = self.kernel(list(key), rec=rec)
        except BaseException as e:
            caught = e  # (decided after the handler: the exception may be the user's own)
        if caught is not None:
            e, caught = caught, None
            try:
                if not offer_fallback(self, e, "udf.scalar", COMPILE):
                    with _AS_CAUGHT:
                        _RETHROW(e)
                refused = e
                fell = True
            finally:
                e = None
        if fell:  # nanprop r10 (RCA R10 M10-2): the oracle runs AFTER the handler: no `__context__`
            if (refused is not None and ident is not None and _compiler_verdict(refused)
                    and _status_fault() != "refusal_never_cached"):
                # (a new refusal with the same reason and text: the caught one's traceback keeps this call's frames)
                rec.remember(("scalar", self.fallback) + key, ident, _kv.REFUSE,
                            _verdict_refusal(str(refused), refused.reason))
            refused = None
            return FALLBACK_ORACLE["udf.scalar"](self, data, args, kwargs)
        if k.scalar_export is None:
            from ..runtime import status as _status

            fault = _status._fault()
            if fault == "scalar_no_export_runs_python":
                return self.python_fn(data, *args, **kwargs)  # mutant (k): the pre-E2 silent Python run
            if k.scalar_required or fault == "scalar_no_export_blanket":
                # N1: the ABI requires the export and the module lacks it -- a compiler / host disagreement, in both
                # fallback modes (never routed to the fallback, never a Python run)
                raise _errors().WasmInternalError(
                    f"engine module of `{self.name}` has no scalar export for the plain lanes {k.lanes} -> "
                    f"{k.returns}; the compiler and the host disagree")
            # N2: a legitimately batch-only ABI (a non-plain return slot, a str return lane) runs ON THE ENGINE as a
            # one-row batch through the shipped batch path -- when the call can be bound to that ABI (e2build2 M-G);
            # one it cannot represent (an int outside int64) is a COMPILE-phase routing of THE authority
            routed = False
            caught = None
            try:
                col, slots = _scalar_batch_bind(self, data, args, kwargs)
            except BaseException as e:
                caught = e  # (decided after the handler: the exception may be the user's own)
            if caught is not None:
                e, caught = caught, None
                try:
                    if fault != "scalar_bind_runs_python" and not offer_fallback(self, e, "udf.scalar", COMPILE):
                        with _AS_CAUGHT:
                            _RETHROW(e)
                    routed = True
                finally:
                    e = None
            if routed and fault == "scalar_bind_runs_python":
                return self.python_fn(data, *args, **kwargs)
            if routed:  # the oracle runs AFTER the handler (r10 M10-2): no `__context__`
                return FALLBACK_ORACLE["udf.scalar"](self, data, args, kwargs)
            # e2build3 M-K: a RESULT the batch ABI cannot represent is the same route property as an argument it
            # cannot bind (`_scalar_as_batch` raises it keyed, after its handler): routed by THE authority
            caught = None
            try:
                out = _scalar_as_batch(self, k, col, slots, args, kwargs)
            except BaseException as e:
                caught = e  # (decided after the handler: the exception may be the user's own)
            if caught is not None:
                e, caught = caught, None
                try:
                    if getattr(e, "route", None) != "scalar-batch-abi" or not offer_fallback(self, e, "udf.scalar",
                                                                                             COMPILE):
                        with _AS_CAUGHT:
                            _RETHROW(e)
                    routed = True
                finally:
                    e = None
            if routed:  # (after the handler, as above)
                return FALLBACK_ORACLE["udf.scalar"](self, data, args, kwargs)
            return out
        raised = None
        caught = None
        try:
            return k.server.call(k.scalar_export, None, list(allv)).value
        except BaseException as e:
            caught = e  # (decided after the handler: the exception may be the user's own)
        if caught is not None:
            e, caught = caught, None
            try:
                if _st().err_code_of(e) is not None:  # #585 r5: the host registry (no user attribute hook runs)
                    raised = e  # replayed after the handler: the user's function never runs inside it
                # r2 S3: the scalar execution asks the authority too (a DATA refusal -- an int64 overflow -- always raises)
                elif not offer_fallback(self, e, "udf.scalar", DATA):
                    with _AS_CAUGHT:
                        _RETHROW(e)
            finally:
                e = None
        if raised is not None:
            # the kernel raised a Python exception: its message is CPython's own run on the same values (the D-M3-3
            # replay of the batch entries), never the kernel's pooled text
            raise _replay_scalar(self, raised, data, args)  # outside any handler: no context to suppress
        return FALLBACK_ORACLE["udf.scalar"](self, data, args, kwargs)  # after the handler (r10 M10-2)

    def _scalar_verdict(self, lanes: tuple, rec: "_kv.Record") -> bool:
        """#620: `udf.scalar` is called once per ELEMENT when the UDF is handed to a per-element loop (`s.map(wasm(f))`),
        so its compile refusal is remembered in the call's record per argument types (`Record.verdict`: the record is
        the observation it was made for, and a refusal holds only under the same usable compiler; none usable now is
        `compiler-unavailable`, asked afresh), after the per-call shadow gate (whose refusal takes precedence, as in
        `kernel`). It is then offered to the fallback authority (counted, reported, warned once) without asking the
        compiler. True: the authority admitted the fallback (the caller runs the oracle)."""
        key = ("scalar", self.fallback) + lanes  # (the strict view shares the records, not this memo)
        hit = rec.verdict(key, _usable_compiler_identity())
        if hit is _kv.MISS:
            return False
        self._shadow_gate(rec=rec)
        if offer_fallback(self, hit, "udf.scalar", COMPILE):
            return True
        rec.forget(key)  # (the authority's answer changed, e.g. a warning filter: ask afresh)
        return False

    # ---- pickling (the kernel object is shippable to another process)
    def __reduce__(self):
        """The SOURCE travels, never bytecode: (name, the def text, the options, {lane key: (compiler identity,
        source sha256, engine-module bytes)}). Unpickling (`_rebuild_udf`) admits exactly one `def` and refuses
        bytes not bound to its source; `_shipped_bytes` is the reuse contract.

        G-A1 (review r3 S1): module bindings do not travel, so a UDF whose module CURRENTLY shadows a lowered name
        (`def abs`, `math = numpy`) is refused here (`kernel-not-compilable`), in both `fallback` modes: the rebuilt
        UDF would run its kernel and its oracle in a fresh namespace without the shadow -- a silent wrong value vs
        the origin module. (`copy.copy` / `copy.deepcopy` go through here too.)

        #634: the pickle carries exactly the compile unit the gate proved (`_shadow_gate`'s return: the record's one
        read of the source), never a second read; a unit that cannot be read is refused, never pickled unproven."""
        _status = _st()

        rec = self._current()
        unit = None
        if _status._fault() != "pickle_shadow_ungated":  # the paired control: the pre-fix, ungated pickle
            unit = self._shadow_gate(pickling=True, rec=rec)
        if unit is None or _status._fault() == "pickle_unit_reread":  # (controls: the pre-fix second read)
            unit = bound_source(self.python_fn, rec.obs) if _status._fault() == "pickle_unit_reread" \
                else self._unit(rec)
        name, source = unit
        art = {} if _status._fault() == "pickle_drop_artifacts" else dict(rec.payload.bytes)
        return (_rebuild_udf, ({"name": name, "source": source, "fallback": self.fallback,
                                "skip_nulls": self.skip_nulls, "fuel": self.fuel, "artifacts": art},))


class _KernelView:
    """`udf._kernels` (inspection): the engine modules remembered in the current record; `clear()` forgets them."""

    def __init__(self, rec: "_kv.Record"):
        self._rec = rec

    def _keys(self) -> list:
        return [k for k in self._rec.entries if k and k[0] == "K"]

    def __len__(self) -> int:
        return len(self._keys())

    def keys(self) -> list:
        return [k[1:] for k in self._keys()]

    def clear(self) -> None:
        for k in self._keys():
            self._rec.forget(k)


def _status_fault() -> str | None:
    return _st()._fault()


def _compiler_verdict(e: BaseException) -> bool:
    """Is `e` (or the refusal it re-words, `WasmUdf.kernel`'s observed-lane note) the COMPILER's refusal -- a verdict
    on the source and the types, which `_scalar_verdict` may remember -- rather than a per-call gate's (G-A1's module
    shadow, which a later call can see removed) or a missing compiler?"""
    for x in (e, e.__cause__):
        if x is not None and getattr(x, "compiler_verdict", None) is True:
            return True
    return False


def _safe_identity() -> str:
    try:
        return _compiler_identity()[1]
    except BaseException:
        return "?"


_ANNOT_NODES = (ast.Name, ast.Constant, ast.Attribute, ast.BinOp, ast.BitOr, ast.Load)


def _literal(e: ast.AST) -> bool:
    """A literal default / decorator argument: a constant, optionally negated (`-1`, `-1.5`)."""
    if isinstance(e, ast.UnaryOp) and isinstance(e.op, (ast.USub, ast.UAdd)):
        e = e.operand
    return isinstance(e, ast.Constant) and type(e.value) in (int, float, bool, str, type(None))


def _annotation_ok(e: ast.AST | None) -> bool:
    """An annotation built only of names, dotted names, constants and `|` (`int`, `float | None`, `typing.Optional`
    is refused: no call, no subscript, nothing that runs code when the def statement executes)."""
    return e is None or all(isinstance(n, _ANNOT_NODES) for n in ast.walk(e))


def _wasm_decorator_ok(d: ast.AST) -> bool:
    if isinstance(d, ast.Name):
        return d.id == "wasm"
    return (isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id == "wasm" and not d.args
            and all(k.arg is not None and _literal(k.value) for k in d.keywords))


def check_pickled_source(name: str, src: str) -> ast.FunctionDef:
    """The ONE admission of a pickled kernel text (review r1 S2(a)): exactly one top-level `def <name>`, optionally
    decorated with a literal `@wasm` / `@wasm(k=<literal>, ...)`, and nothing else -- no other statement, no
    import, no expression that runs when the def statement executes (literal defaults; annotations of names and
    `|` only). A restricted unpickler that allows `_rebuild_udf` therefore re-creates a function, never runs code.
    (The def's BODY is the user's function: it runs when the UDF is called on the CPython oracle, as any pickled
    function would.)"""
    _status = _st()

    if _status._fault() == "pickle_source_unrestricted":
        return None  # the paired control: any module text is exec'd
    caught = None
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        caught = e  # (refused after the handler, naming the function)
    if caught is not None:
        e, caught = caught, None
        try:
            raise _errors().WasmInternalError(f"pickled engine UDF `{name}`: its source does not parse; refused") from None
        finally:
            e = None
    return pickled_unit(name, tree.body)[-1]


def pickled_unit(name: str, body: list) -> list:
    """The defs of a pickled compile unit, the kernel `name` LAST: e5rows M2's helper defs (each a plain, undecorated
    def with no default, names unique), then the kernel (`check_pickled_source`'s rules). Nothing but defs."""
    why = None
    fns = [n for n in body if isinstance(n, ast.FunctionDef)]
    if not body or len(fns) != len(body):
        why = f"it holds {len(body)} top-level statement(s), not only `def`s"
    elif body[-1].name != name:
        why = f"its last def is `{body[-1].name}`, not `{name}`"
    elif len({f.name for f in fns}) != len(fns):
        why = "two defs share a name"
    for i, fn in enumerate(fns):
        if why:
            break
        kernel = i == len(fns) - 1
        a = fn.args
        defaults = list(a.defaults) + [d for d in a.kw_defaults if d is not None]
        annots = [x.annotation for x in a.posonlyargs + a.args + a.kwonlyargs] + [fn.returns]
        annots += [x.annotation for x in (a.vararg, a.kwarg) if x is not None]
        if not kernel and (fn.decorator_list or defaults):
            why = f"the helper `{fn.name}` carries a decorator or a default"
        elif not all(_wasm_decorator_ok(d) for d in fn.decorator_list) or len(fn.decorator_list) > 1:
            why = "a decorator other than one literal `@wasm`"
        elif not all(_literal(d) for d in defaults):
            why = "a default that is not a literal"
        elif not all(_annotation_ok(e) for e in annots):
            why = "an annotation that is not a name / `|` union"
        elif getattr(fn, "type_params", ()):  # (PEP 695, CPython 3.12+: before it the syntax cannot parse)
            why = "type parameters"
    if why:
        raise _errors().WasmInternalError(f"pickled engine UDF `{name}`: refused -- {why} (a pickled kernel is its "
                                          "def and its module-level helper defs; the source travels, no other code)")
    return fns


def _rebuild_udf(state: dict) -> WasmUdf:
    name, src = state["name"], state["source"]
    node = check_pickled_source(name, src)
    nodes = pickled_unit(name, ast.parse(src).body) if node is not None else []
    texts = [ast.get_source_segment(src, n) or "" for n in nodes]  # each def's own text (kernel last)
    sha = source_sha256(src)
    art = {}
    _status = _st()

    for key, entry in dict(state["artifacts"]).items():
        if not (isinstance(entry, tuple) and len(entry) == 3 and isinstance(entry[2], (bytes, bytearray))):
            raise _errors().WasmInternalError(f"pickled engine UDF `{name}`: artifact {key!r} is not (identity, "
                                              "source sha256, bytes); refused")
        if entry[1] != sha and _status._fault() != "pickle_bytes_unbound":
            raise _errors().WasmInternalError(f"pickled engine UDF `{name}`: the engine module for {list(key)} is not "
                                              "bound to the pickled source (its sha256 differs); refused, never run")
        art[tuple(key)] = (str(entry[0]), str(entry[1]), bytes(entry[2]))
    ns: dict = {"math": math, "__name__": "__pythscribe_udf__"}
    if node is not None:
        nodes[-1].decorator_list = []  # the one admitted decorator is the literal `@wasm` form; the plain def is exec'd
        unit: Any = ast.Module(body=nodes, type_ignores=[])
    else:  # (only under the `pickle_source_unrestricted` control: the whole text, as before the fix)
        unit = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("@wasm")) + "\n"
    exec(compile(unit, f"<pythscribe udf {name}>", "exec", dont_inherit=True), ns)  # the compile unit IS the function
    fn = ns[name]
    # the unit's parts, as `bound_unit`'s: the kernel first, then each helper def, every one the function just made
    # (all of them in `ns`, so with its globals and the builtins `exec` installed there)
    parts = ((fn, texts[-1] if texts else src),) + tuple((ns[n.name], t) for n, t in zip(nodes[:-1], texts))
    u = WasmUdf(fn, fallback=state["fallback"], skip_nulls=state["skip_nulls"], fuel=state["fuel"],
                _name=name, _source=src, _parts=parts)
    u._current().payload.bytes.update(art)
    return u


def _shape(x: Any) -> str | None:
    """The container shapes (by exact type through `sys.modules`; nothing imported)."""
    t = type(x)
    if t is float or t is int or t is bool:  # (a per-element call: never a container)
        return None
    import sys

    pd = sys.modules.get("pandas")
    if pd is not None:
        if t is pd.Series or isinstance(x, pd.Series):
            return "pandas.Series"
        if isinstance(x, pd.DataFrame):
            return "pandas.DataFrame"
    pl = sys.modules.get("polars")
    if pl is not None:
        if isinstance(x, pl.Series):
            return "polars.Series"
        if isinstance(x, (pl.DataFrame, pl.LazyFrame)):
            return "polars.DataFrame"
    np = sys.modules.get("numpy")
    if np is not None and isinstance(x, np.ndarray):
        return "numpy.ndarray"
    return None


def _always_refuse_mutant(udf: "WasmUdf") -> None:
    """r2 B3's paired control (`compile_always_refuses`): every K1 / K2 engine compile is refused (a compile
    reason), so by default every engine call silently becomes the CPython oracle -- the compile gates of the suite
    (the M3 / M4 exit PBTs, the SPOT helpers) must go RED under it, never compare CPython with CPython."""
    _status = _st()

    if _status._fault() == "compile_always_refuses":
        raise _refuse(f"engine=wasm: `{udf.name}`: every compile refused (test fault)", "kernel-not-compilable")


_SCALAR_ANNOTATIONS = {"int": int, "float": float, "bool": bool, "str": str}


def _declares_element(fn: Any) -> bool:
    """r2 B2: does `fn` DECLARE an element kernel -- its first positional parameter annotated with a scalar type
    (`int` / `float` / `bool` / `str`, optionally `| None` / `Optional[...]`; a string annotation under
    `from __future__ import annotations` is read the same way)? A row is a pandas.Series, never one of these, so such
    a function's kind is K1 whatever the projection can read. Anything else (no annotation, `pd.Series`, `Any`, an
    unreadable signature) is False: the kind stays the projection's."""
    import inspect
    import types
    import typing

    try:
        params = [p for p in inspect.signature(fn).parameters.values()
                  if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    except (TypeError, ValueError):
        return False
    if not params or params[0].annotation is inspect.Parameter.empty:
        return False
    ann = params[0].annotation
    if isinstance(ann, str):
        text = ann.strip()
        m = re.fullmatch(r"Optional\[\s*(\w+)\s*\]", text)
        parts = [m.group(1)] if m else [p.strip() for p in text.split("|")]
        named = [p for p in parts if p != "None"]
        return bool(named) and all(p in _SCALAR_ANNOTATIONS for p in named)
    if isinstance(ann, types.UnionType) or typing.get_origin(ann) is typing.Union:
        named = [a for a in typing.get_args(ann) if a is not type(None)]
        return bool(named) and all(a in _SCALAR_ANNOTATIONS.values() for a in named)
    return ann in _SCALAR_ANNOTATIONS.values()


def _fallback_mode(fallback: str | None) -> str:
    """The `fallback=` option, normalised: None is the default (`"python"`, plan §9); `"raise"` is the strict mode."""
    if fallback is None:
        return DEFAULT_FALLBACK
    if fallback not in FALLBACK_MODES:
        raise ValueError(f"wasm(fallback=...) is 'python' (the default: a kernel that cannot be compiled runs on "
                         f"CPython with a warning) or 'raise' (refuse instead), got {fallback!r}")
    return fallback




def offer_fallback(udf: WasmUdf, e: BaseException, entry: str, phase: str, *,
                   inexact: str | None = None) -> bool:
    """THE one fallback authority of the data engine (plan §9, owner 2026-11-03): may the call whose step `phase` of
    entry `entry` raised `e` compute `engine="python"`'s result on the CPython oracle instead? Every entry asks
    here -- `udf.scalar`, `Series.map` / `udf.series` (`s.map(f, engine=wasm)`, `wasm(f)(s)`, `s.pipe`),
    `udf.polars` (`map_batches(wasm(f))`, `wasm(f)(pl.Series)`), `engine.apply` (`axis=0` / `raw=True`) and
    `engine.apply.rows` (the K2 projection and compile) -- for its COMPILE step and its DATA step alike, so the rule
    is stated once:

    * only a COMPILE-phase exception (`WasmUdf.kernel` / `kernel_k2` / `project_kernel`, or the `engine.apply`
      admission) whose reason is in `COMPILE_REASONS` (plus `APPLY_ADMISSION_REASONS` on `engine.apply`) falls back;
      so does the version gate's refusal (`VERSION_REASONS`, RELPREP1: an unsupported pandas / polars, on every
      entry, through `_route_version`);
    * a DATA-phase exception (the reader, the lane, `run_batch`: an overflow naming the row, an unmodelled field,
      CPython's own exception for a row) never does: the caller re-raises it -- except the kernel's own
      `output-unrepresentable` for a RETURNED missing value (OQ2 (b), `_missing_returned`), which falls back like a
      compile refusal;
    * `fallback="raise"` never falls back;
    * r3 B2: a fallback that cannot be made EXACT (`inexact` says why: on pandas' engine entries the user's own call
      could not be recovered with certainty, or its result cannot come back through the protocol unchanged) never
      falls back either -- `e` gains "fallback not provably exact: <why>" and the caller re-raises it (fail closed:
      no parameter is ever defaulted).

    On True the fallback is warned (`WasmEngineFallbackWarning` naming the function, the entry and the reason, once per
    (kernel, reason)), counted (`BatchStats.fallbacks` through `_record`) and, in the test suite, logged
    (`FALLBACK_LOG_ENV`); the caller runs `FALLBACK_ORACLE`."""
    _status = _st()

    reason = getattr(e, "reason", None)
    fault = _status._fault()
    if fault == "fallback_on_data_refusal":
        # mutant (E3 control): the phase and the reason are not read -- a DATA refusal falls back too
        admitted = udf.fallback != "raise"
    elif phase == COMPILE:
        allowed = (COMPILE_REASONS | APPLY_ADMISSION_REASONS) if entry == APPLY_ENTRY else COMPILE_REASONS
        allowed = allowed | VERSION_REASONS  # RELPREP1: an unsupported pandas / polars is routed on every entry
        admitted = udf.fallback != "raise" and reason in allowed
    else:
        admitted = (udf.fallback != "raise" and _missing_returned(e)
                    and fault != "missing_returned_not_routed")  # (mutant: the pre-OQ2 engine)
    if not admitted:
        if _compiler_verdict(e):  # #636: a remembered verdict is surfaced only while its compiler's bytes stand
            _verify_replayed(e)
        return False
    if inexact is not None and fault != "fallback_inexact_guessed":  # (mutant: the r2 guess)
        _not_exact(e, inexact)
        return False
    # r2 S1: the warning is ISSUED before any state is recorded -- under `simplefilter("error")` it raises here, and
    # nothing (neither the once-per-reason mark nor the counter) is left behind, so a retry raises it again
    # (the run record is marked first: it says what the call was doing, whatever the user's filter makes of the warning)
    # (compiled code ran before a data step's fallback, and before a one-value call's result left its batch ABI)
    _ran_on_cpython(reason or (_errors().call_end(e) or (None, None))[1],  # (an overflow is named by its end)
                    phase == DATA or getattr(e, "domain_reason", None) is not None)
    _warn_fallback(udf, e, entry, reason)
    _record_fallback(udf, 2 if fault == "fallback_counted_twice" else 1, reason)
    _report_fallback(udf, entry, reason)
    _log_fallback(udf, entry, reason)
    return True


def _missing_returned(e: BaseException) -> bool:
    """OQ2 (b) (owner 2026-11-13): the ONE data refusal the default fallback covers -- the kernel RETURNED the missing
    value it was GIVEN (`None`, `nan`, `pd.NA`) where its output lane cannot hold one, and CPython builds the column
    with it. Two marks, each set where its fact is known: `runtime.status.read_batch_status` marks the engine helpers'
    refusal id 3 (`returned_unrepresentable`: a missing value was returned), and `data._batch.run_batch`, which holds
    the row's inputs, adds `missing_returned` only when the refused row's input was missing. A missing value the kernel
    produced itself, and the size limits that share the reason name `output-unrepresentable`, keep raising."""
    D = _errors()
    return (isinstance(e, D.WasmEngineRefusal) and getattr(e, "reason", None) == "output-unrepresentable"
            and getattr(e, "missing_returned", None) is True)


# OQ6 (c): the process's fallback record -- every call the authority sent to the CPython oracle, per (function, entry,
# reason), fed by `offer_fallback` at the point the UDF's own counter moves
_REPORT: dict = {}
_REPORT_LOCK = _process_lock()


def _report_fallback(udf: WasmUdf, entry: str, reason: str | None) -> None:
    _status = _st()

    if _status._fault() == "fallback_report_unfed":  # mutant (E3 control): the report is never fed
        return
    key = (_function_name(udf), entry, reason)
    with _REPORT_LOCK:
        _REPORT[key] = _REPORT.get(key, 0) + 1


def fallback_report(*, reset: bool = False) -> list[dict]:
    """The calls of this process that ran on the CPython oracle instead of the compiled kernel (`engine=wasm` under
    the default `fallback="python"`): one row per (function, entry, reason) -- `function` the qualified name of the
    user's function, `entry` the engine entry (`Series.map`, `udf.series`, `udf.polars`, `udf.scalar`,
    `engine.apply`, `engine.apply.rows`), `reason` the refusal's reason code, `calls` how many calls fell back --
    most calls first. `reset=True` clears the record after reading it. The warning is issued once per (function,
    reason); this record counts every call."""
    with _REPORT_LOCK:
        rows = [{"function": f, "entry": en, "reason": r, "calls": n} for (f, en, r), n in _REPORT.items()]
        if reset:
            _REPORT.clear()
    rows.sort(key=lambda d: (-d["calls"], d["function"], d["entry"], str(d["reason"])))
    return rows


def _after_fork_in_child() -> None:
    """THE process lifecycle of the engine's per-process state, run in a `fork` child before it returns from
    `os.fork()` (`os.register_at_fork`; CPython runs the hooks from `PyOS_AfterFork_Child`). Every lock the data
    package made (`_PROCESS_LOCKS`: the module tables', each live UDF's and shipment's) is re-initialised in place
    (`_at_fork_reinit`: a lock another parent thread held at the fork is never released in the child; the pattern of
    `logging._after_at_fork_child_reinit_locks`) -- and the fallback report is cleared: its counts are the parent's
    calls, and `fallback_report()` is this process's. The refusal, discovery and identity memos are kept (a verdict
    about a source and a compiler file stays true; each is validated per call). A spawned child imports afresh."""
    _status = _st()

    if _status._fault() == "fork_state_inherited":  # mutant: the child keeps the parent's state
        return
    for lock in list(_PROCESS_LOCKS):  # (every lock the package made: module tables, UDFs, shipments)
        lock._at_fork_reinit()
    _REPORT.clear()


def _not_exact(e: BaseException, why: str) -> None:
    """The compile refusal `e` stands: it names why engine="python"'s exact result cannot be produced."""
    head = e.args[0] if e.args else str(e)
    e.args = (f"{head}; the CPython fallback does not apply ({NOT_EXACT}): {why}",) + tuple(e.args[1:])


def _log_fallback(udf: WasmUdf, entry: str, reason: str | None) -> None:
    """r3 B4 (tests only): one JSON line per admitted fallback into `FALLBACK_LOG_ENV`'s file -- the suite's guard reads
    it after each test, so a child process's fallback is seen too. A write failure raises (a guard that cannot record
    must not pass silently)."""
    if not _env_raw(FALLBACK_LOG_ENV):
        return
    path = os.environ.get(FALLBACK_LOG_ENV)
    if not path:
        return
    import json

    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"pid": os.getpid(), "udf": udf.name, "entry": entry, "reason": reason}) + "\n")


def _warn_fallback(udf: WasmUdf, e: BaseException, entry: str, reason: str | None) -> None:
    """One `WasmEngineFallbackWarning` per (kernel, reason): a later call (or row) of the same UDF refused for the same
    reason is counted, not warned again. The reason is marked only AFTER `warnings.warn` returned (r2 S1)."""
    _status = _st()

    if reason in udf._fallback_warned or _status._fault() == "fallback_silent":  # (mutant: never warned)
        return
    warnings.warn(f"engine=wasm: `{udf.name}` ran on the CPython oracle (entry `{entry}`, reason `{reason}`), so this "
                  f"result is engine=\"python\"'s; pass fallback=\"raise\" to refuse instead: {e}",
                  _errors().WasmEngineFallbackWarning, stacklevel=5)
    udf._fallback_warned.add(reason)


# -------------------------------------------------------------------------------------- pandas
def map_series(udf: WasmUdf, s: Any, args: tuple, kwargs: dict, *, skip: bool, wrapper: bool = True,
               call: "_PandasCall | None" = None) -> Any:
    """`s.map(g)` (g = the UDF with its constants) on the engine: entry `Series.map` (`wrapper=False`: pandas
    invoked `__pandas_udf__.map` from the user's `s.map(func, ..., engine=wasm)` = `call`, which the fallback REPLAYS
    on pandas' own python path, r3 B1-B3) or `udf.series` (the wrapper handed a Series, D-14: whether its oracle is
    `s.map(f)` depends on the kernel's kind)."""
    import pandas as pd

    g = (lambda x: udf.python_fn(x, *args, **kwargs))
    na_action = "ignore" if skip else None
    entry = "udf.series" if wrapper else "Series.map"
    inexact = None if wrapper else call.why
    if _route_version(udf, entry, pd, inexact):
        if wrapper:
            return FALLBACK_ORACLE[entry](udf, s, args, kwargs, skip=skip)
        return FALLBACK_ORACLE[entry](udf, call)
    if len(s) == 0:
        if udf.fallback == "raise":
            return _empty_series(udf, s, args, kwargs, g, skip, entry, wrapper, inexact)
        # pandas' own path, no compile (V-A2-9c): it calls the UDF for no row, but for each category (or the fill value)
        run = _open_run(udf)
        key = _mapped_without_rows(s)
        if run is not None:
            run.no_rows, run.key = key is None, key
        if not wrapper and inexact is None:
            return call.replay(udf)
        return _errors().run_body(run, pd.Series.map, (s, g), {"na_action": na_action})
    try:
        return _map_series(udf, s, args, kwargs, g, skip, entry, wrapper, inexact)
    except _FallBack:
        pass  # nanprop r10 (RCA R10 M10-2): the oracle runs AFTER the handler: no `__context__`
    if wrapper:
        return FALLBACK_ORACLE[entry](udf, s, args, kwargs, skip=skip)
    return FALLBACK_ORACLE[entry](udf, call)  # r3: the user's call replayed on engine="python"


class _FallBack(Exception):
    """Internal: the authority (`offer_fallback`) admitted the fallback; the entry runs its FALLBACK_ORACLE row."""


def _data_step(udf: "WasmUdf", entry: str, step: Callable, inexact: str | None = None) -> Any:
    """r2 S3: a DATA step of an entry (the reader, the lane admission, the constants) -- its refusal is offered to
    THE authority in the DATA phase (which never admits it outside the `fallback_on_data_refusal` mutant) and
    re-raised."""
    caught = None
    try:
        return step()
    except BaseException as e:
        caught = e  # (decided after the handler: the exception may be the user's own)
    if caught is not None:
        e, caught = caught, None
        try:
            if offer_fallback(udf, e, entry, DATA, inexact=inexact):
                raise _FallBack() from e
            with _AS_CAUGHT:
                _RETHROW(e)
        finally:
            e = None


def _mapped_without_rows(s: Any) -> str | None:
    """Why pandas' `Series.map` calls its function on the empty `s` all the same (`Categorical.map`: once per category;
    `SparseArray.map`: on the fill value), as the key of the run record; None: it calls nothing."""
    import pandas as pd

    if isinstance(s.dtype, pd.CategoricalDtype):
        return "category-under-map" if len(s.dtype.categories) else None
    return "dtype-not-admitted" if isinstance(s.dtype, pd.SparseDtype) else None


# ---- the strict mode on an input with no rows: refused exactly where the same input with a row is, else an empty result
# of the type the compiled rule returns. The Python body is not run, and neither is the compiled one.
_CELLS = {"str": "", "int": 0, "float": 0.0, "bool": False}  # a value of each type an `object` column may hold
_MAX_TYPINGS = 64  # the typings of a table's `object` columns that are tried


def _one_row(dtype: Any, cell: Any) -> Any:
    """A Series of one row of `dtype` (`cell` where the dtype is `object`): what decides for an empty column."""
    import pandas as pd

    if isinstance(dtype, pd.CategoricalDtype):
        return pd.Series(pd.Categorical.from_codes([0 if len(dtype.categories) else -1], dtype=dtype))
    if dtype == object:
        return pd.Series([cell], dtype=object)
    if dtype.kind in "iufb":
        return pd.Series([False if dtype.kind == "b" else 0], dtype=dtype)
    if dtype.type is str:
        return pd.Series([""], dtype=dtype)
    return pd.Series([], dtype=dtype).reindex([0])  # a missing row; pandas may widen the dtype, never change its kind


def _first_that_compiles(attempts: Iterable) -> Any:
    """The first of the `attempts` (functions) that is not refused for a reason of compiling; the first refusal where every
    one is. An empty `object` column shows no type, so the rule is compiled when it compiles for a type."""
    first = None
    # (`first` is let go on EVERY exit, the return of a later attempt included: a refusal kept in it carries a traceback
    # through this frame, so a frame that returned holding it would be a frame -> exception -> traceback -> frame cycle;
    # CPython clears an `except ... as name` the same way, `name = None; del name` at the end of the handler)
    try:
        for attempt in attempts:
            caught = None
            try:
                return attempt()
            except _errors().WasmEngineRefusal as e:
                caught = e
            e, caught = caught, None
            try:
                of_the_data = getattr(e, "reason", None) not in COMPILE_REASONS  # (no other type changes that)
                if first is None or of_the_data:
                    first = e
            finally:
                e = None
            if of_the_data:
                break
        raise first
    finally:
        first = None


def _no_rows_of(k: Any, assemble: Callable) -> Any:
    """The empty result of the compiled kernel `k`: what `assemble` makes of one row of its declared type, without the row."""
    tag = declared_result_tag(k.server, k.batch)
    one = ResultColumn(tag, 1, None, None, 0, [Utf8Chunk(1, b"", None, bytes(8))]) if tag == L.UTF8 else \
        ResultColumn(tag, 1, bytes(8), None, 0)
    return assemble(one)[:0]


def _empty_series(udf: "WasmUdf", s: Any, args: tuple, kwargs: dict, *rest: Any) -> Any:
    declared = (_declared_types(_oracle_fn(udf)) or [""])[0]
    cells = sorted(_CELLS, key=lambda t: re.search(rf"\b{t}\b", declared) is None) if s.dtype == object else ["int"]
    ones = (_one_row(s.dtype, _CELLS[t]).rename(s.name) for t in cells)
    return _first_that_compiles((lambda one=one: _map_series(udf, one, args, kwargs, *rest, empty=s)) for one in ones)


def _empty_rows(udf: "WasmUdf", df: Any, args: tuple, kwargs: dict, inexact: str | None) -> Any:
    import itertools

    import pandas as pd

    fields = project_kernel(*udf._unit(udf._current()))[0]  # (its refusal is the one-row call's own)
    shown = [i for i, c in enumerate(df.columns) if df.dtypes.iloc[i] == object and c in fields]
    cells = list(_CELLS.values())
    typings = [(v,) * len(shown) for v in cells] if shown else [()]
    typings += [t for t in itertools.islice(itertools.product(cells, repeat=len(shown)), _MAX_TYPINGS) if len(set(map(type, t))) > 1]

    def attempt(typing: tuple) -> Any:
        cell = dict(zip(shown, typing))
        one = pd.DataFrame({i: _one_row(d, cell.get(i, "")) for i, d in enumerate(df.dtypes)}, index=[0])
        one.columns = df.columns
        return _apply_rows(udf, one, args, kwargs, inexact, empty=df)

    return _first_that_compiles((lambda t=t: attempt(t)) for t in typings)


def _map_series(udf: "WasmUdf", s: Any, args: tuple, kwargs: dict, g: Callable, skip: bool, entry: str,
                wrapper: bool, inexact: str | None = None, empty: Any = None) -> Any:
    """`empty`: the caller's column has no rows and `s` is a row that stands for it (`_empty_series`)."""
    _status = _st()

    if _status._fault() == "per_chunk_null_count":
        from ._batch import _chunk_rows

        k = _chunk_rows()
        if len(s) > k:  # mutant (V-L2 perChunkInt64): each chunk read, and its missing kind decided, ALONE
            import pandas as pd

            parts, meta = [], []
            for a in range(0, len(s), k):
                parts.append(_map_series(udf, s.iloc[a:a + k], args, kwargs, g, skip, entry, wrapper, inexact))
                meta += udf.last_batch_meta
            udf.last_batch_meta = meta
            return pd.concat(parts)
    t0 = time.perf_counter_ns()
    rec = udf._current()  # ONE observation of the function for this call (`_kernel_validity`)
    pname = _first_param(udf)
    from . import _pandas_reader as R

    _status = _st()

    late = _status._fault() == "constants_after_read"  # (mutant: the column read first)
    if not late:  # no row decides the arguments' refusals
        slots, clanes = _data_step(udf, entry, lambda: _constants(udf, args, kwargs, rec), inexact)
    col = _data_step(udf, entry, lambda: R.read_column(s, s.name, entry=A.SERIES_MAP, parameter=pname), inexact)
    if late:
        slots, clanes = _data_step(udf, entry, lambda: _constants(udf, args, kwargs, rec), inexact)

    if _status._fault() == "nan_to_null" and col.type_tag == L.FLOAT64 and col.null_count == 0:
        # mutant (C-2): the lossy capsule's NaN -> null, observed as None
        import numpy as np

        nanmask = np.isnan(np.frombuffer(col.data, dtype="<f8"))
        col = NormalizedColumn(col.name, col.type_tag, L.AS_NONE, col.length, int(nanmask.sum()), col.data,
                               mask_to_validity(nanmask), source_dtype=col.source_dtype)
    if _status._fault() == "str_nan_as_none" and col.type_tag == L.UTF8 and col.missing_kind == L.AS_NAN_FLOAT:
        # mutant (V-A4-11 nan-as-none): a pandas `str` column's float nan observed as None
        col = NormalizedColumn(col.name, col.type_tag, L.AS_NONE, col.length, col.null_count, col.data, col.validity,
                               col.offsets, col.dictionary, col.aux, col.source_dtype, dict(col.extra))
    skipped = None
    if skip:
        skipped = s.isna().to_numpy()
        if _status._fault() == "skip_validity_only" and col.validity is None:
            import numpy as np

            skipped = np.zeros(len(s), dtype=bool)
        col = _skip_column(col, skipped)
    lane = _data_step(udf, entry, lambda: lane_of(col, s.name, pname), inexact)
    lanes = [lane] + clanes
    t1 = time.perf_counter_ns()
    caught = None
    try:
        k = udf.kernel(lanes, observed=_observation(col, "pandas", "Series.map"), rec=rec)
    except BaseException as e:
        caught = e  # (decided after the handler: the exception may be the user's own)
    if caught is not None:
        e, caught = caught, None
        try:
            if getattr(e, "reason", None) in COMPILE_REASONS:
                _k2_handed_a_series(udf, "pandas.Series", e, wrapper=wrapper)  # spine M4: a ROW kernel has no entry
            if offer_fallback(udf, e, entry, COMPILE, inexact=inexact):
                raise _FallBack() from e
            with _AS_CAUGHT:
                _RETHROW(e)
        finally:
            e = None
    if empty is not None:
        from ._assemble import arrow_source, pandas_series

        return _no_rows_of(k, lambda res: pandas_series(res, s.index, s.name, src=arrow_source([col]))).set_axis(empty.index)
    index = s.index
    stats = BatchStats()
    g1 = _raw_call(udf, args, kwargs)
    res = _data_step(udf, entry, lambda: run_batch(k.server, k.batch, [col], slots, fuel_per_row=udf.fuel,
                                                   label_of=lambda i: index[i], rerun=_rerun(g1, col),
                                                   given=_returned_given(g1, col), stats=stats),
                     inexact)
    from ._assemble import arrow_source, pandas_series

    src = arrow_source([col])
    col = None  # the assembler needs only the result: a str result is not held beside its input
    t2 = time.perf_counter_ns()
    fill = s.array.to_numpy() if skip else None
    if _status._fault() == "per_chunk_inference" and res.type_tag != L.UTF8 and skipped is None:
        from ._assemble import per_chunk_series
        from ._batch import _chunk_rows

        out = per_chunk_series(res, index, s.name, _chunk_rows())  # (mutant V-A2-9b: each chunk inferred alone)
    else:
        out = pandas_series(res, index, s.name, skipped=skipped, fill=fill, src=src)
    t3 = time.perf_counter_ns()
    _record(udf, stats, read_ns=t1 - t0, kernel_ns=t2 - t1, assemble_ns=t3 - t2)
    return out


def _first_param(udf: WasmUdf) -> str | None:
    import inspect

    try:
        return next(iter(inspect.signature(udf.python_fn).parameters))
    except (TypeError, ValueError, StopIteration):
        return None


def _raw_call(udf: WasmUdf, args: tuple, kwargs: dict) -> Callable:
    """The element replay's function: the RAW Python function with the constants (a `@wasm` UDF's own body, never
    its decorated wrapper, which would run the scalar lowering instead of CPython)."""
    f = _oracle_fn(udf)
    return lambda x: f(x, *args, **kwargs)


def _rerun(g: Callable, col: NormalizedColumn, run: Any = None) -> Callable:
    """D-M3-3: CPython's own exception for the failing row (the UDF run once on the row's observed value)."""
    run = run or _open_run()

    def rerun(row: int, etype: type) -> BaseException | None:
        got = None
        v = row_value(col, row)
        try:
            try:
                _errors().run_body(run, g, (v,), {}, True)
            except BaseException as e:  # noqa: BLE001 -- the oracle's own exception IS the answer
                got = e
            # (tested after the handler: `isinstance` reads the user's exception's `__class__` when it is not an
            # instance)
            return got if got is not None and isinstance(got, etype) else None
        finally:
            got = None  # (no frame -> traceback -> exception cycle: main's `except ... as e` cleanup drops it too)

    return rerun


def _returned_given(g: Callable, col: NormalizedColumn) -> Callable:
    """OQ2 (b), the producing boundary's provenance fact for a row whose kernel RETURNED a missing value its output
    lane cannot hold (`returned_unrepresentable`): did it return the missing value it was GIVEN? Answered on that row
    only, by CPython itself: the raw function run once on that row's element, True only when the element is missing
    AND the function returns the very object it was handed (`RETURN_VALUE` hands back the same reference; `IS_OP`).
    For a float NaN the function is run on a FRESH copy of the element (`_fresh_nan`), so a NaN constant the function
    names itself (`math.nan`) is never taken for the value given. For the `None` / `pd.NA` singletons the identity is
    the rule as it stands: a column routed this way is answered by CPython for EVERY row (the fallback's result is
    `engine="python"`'s, the owner's contract), so no committed row carries an unproven value. A None produced from a
    NaN, a new NaN, an exception: False (the refusal stands)."""
    def given(row: int) -> bool:
        x = row_value(col, row)
        if not _given_missing_value(x):
            return False
        probe = x if _status_fault() == "provenance_stored_identity" else _fresh_nan(x)  # (control: the stored NaN)
        if probe is None:  # a singleton (None, pd.NA): the object itself
            probe = x
        try:
            with _fallback_scope():
                r = _errors().run_body(_open_run(), g, (probe,), {}, True)
        except BaseException:  # noqa: BLE001 -- no value was returned: nothing was propagated
            return False
        return r is probe

    return given


def _fresh_nan(x: Any) -> Any:
    """A NEW float object with the exact bits of `x` when `x` is an exact float NaN, else None. `struct.unpack` boxes
    the double afresh (`Objects/floatobject.c:PyFloat_FromDouble`; floats are never interned), so no code but the
    caller holds the result."""
    if type(x) is not float or x == x:
        return None
    return struct.unpack("<d", struct.pack("<d", x))[0]


def _given_missing_value(x: Any) -> bool:
    """Is `x` one of the missing values an engine column hands a kernel (None, `pd.NA`, a float NaN)?"""
    if x is None:
        return True
    if type(x) is float:
        return x != x
    t = type(x)
    return t.__name__ == "NAType" and t.__module__.startswith("pandas")


def _returned_given_row(udf: WasmUdf, df: Any, args: tuple, kwargs: dict, fields: Any) -> Callable:
    """K2's form of `_returned_given`: the raw function run once on the refused row as pandas' own `engine="python"`
    hands it (`DataFrame.apply(axis=1)` over a copy of that one row in which every object-column field holding a float
    NaN holds a FRESH one, `_fresh_nan`); True only when the result IS one of the row's missing field objects. A
    numeric-dtype column's value is boxed by pandas when the row is built (a new float nobody else holds); under an
    all-numeric row dtype pandas boxes a new scalar per access, so the identity cannot be established and the
    refusal stands (the conservative side)."""
    oracle = _row_oracle(udf, args, kwargs)
    stored = _status_fault() == "provenance_stored_identity"  # control: the stored objects (a shared NaN kept)

    def given(row: int) -> bool:
        import pandas as pd

        one = df.iloc[[row]]
        if not stored:
            one = one.copy()
            for pos, k in enumerate(one.columns):
                if one.dtypes.iloc[pos] != object:
                    continue
                fresh = _fresh_nan(one.iat[0, pos])
                if fresh is not None:
                    col = one.iloc[:, pos].astype(object).copy()
                    col.iloc[0] = fresh
                    one.isetitem(pos, col)
        seen: list = []

        def probe(r: Any) -> Any:
            out = _errors().run_body(_open_run(udf), oracle, (r,), {}, True)
            seen.append((r, out))
            return out

        try:
            with _fallback_scope():
                pd.DataFrame.apply(one, probe, axis=1)
        except BaseException:  # noqa: BLE001
            return False
        if not seen:
            return False
        r, out = seen[0]
        for k in fields:
            try:
                v = r[k]
            except Exception:  # noqa: BLE001
                continue
            if out is v and _given_missing_value(v):
                return True
        return False

    return given


def _record_fallback(udf: WasmUdf, n: int, reason: str | None) -> None:
    """`_record(udf, BatchStats(fallbacks=n, fallback_reason=reason))`, field for field: a fallen-back call crossed
    nothing, so its batch meta, row stats and per-call timing are empty / zero."""
    udf.fallbacks += n
    udf.last_fallback_reason = reason
    udf.last_batch_meta = []
    udf.last_row_stats = []
    udf.last_timing.update(write_ns=0, invoke_ns=0, read_ns=0, crossings=0, fallbacks=n)


def _record(udf: WasmUdf, stats: BatchStats, **timing: int) -> None:
    """The call's stats onto the UDF: a compiled call's crossings / rows / timing, or a fallback (`stats.fallbacks`,
    `stats.fallback_reason`: no crossing) -- `udf.fallbacks` counts every call that ran the CPython oracle."""
    udf.fallbacks += stats.fallbacks
    udf.last_fallback_reason = stats.fallback_reason
    udf.batch_crossings += stats.crossings
    udf.batch_rows += stats.rows
    udf.last_batch_meta = list(stats.meta)
    udf.last_row_stats = list(stats.row_stats)  # test-only (A4-E V-A4-13 witness validity)
    udf.last_timing.update(timing, write_ns=stats.write_ns, invoke_ns=stats.invoke_ns, read_ns=stats.read_ns,
                           crossings=stats.crossings, fallbacks=stats.fallbacks)


# -------------------------------------------------------------------------------------- polars
def map_polars(udf: WasmUdf, s: Any, args: tuple, kwargs: dict) -> Any:
    """`map_batches(wasm(f))` / `wasm(f)(pl.Series)`: element-wise `map_elements` semantics, D-9 `skip_nulls`."""
    import polars as pl

    if _polars_struct(s):
        return map_polars_rows(udf, s, args, kwargs)
    # relprep3 (RCA_relprep3.md M1): the version gate is asked straight-line, before the `try`: a routed version
    # creates NO exception, so the oracle (the user's callback) runs with exactly the caller's exception state
    if not _route_version(udf, "udf.polars", pl):
        try:
            return _map_polars(udf, s, args, kwargs)
        except _FallBack:
            pass  # nanprop r10 (RCA R10 M10-2): the oracle runs AFTER the handler: no `__context__`
    return FALLBACK_ORACLE["udf.polars"](udf, s, args, kwargs, skip=udf.skip_nulls)


POLARS_ROWS_ENTRY = "udf.polars.rows"


def map_polars_rows(udf: WasmUdf, s: Any, args: tuple, kwargs: dict) -> Any:
    """the dispatcher of a polars `Struct` input (`pl.struct(cols).map_batches(wasm(f))`,
    `wasm(f)(struct_series)`): the row entry `udf.polars.rows` for a row kernel (K2); any other kernel keeps E3's
    struct refusal (`_map_polars`). Either way polars hands the UDF one dict per row, so the oracle is this entry's
    table row (polars' `map_elements`), run after the handler as at every dispatcher."""
    import polars as pl

    run = getattr(_RUN, "top", None)
    if run is not None:
        run.entry = POLARS_ROWS_ENTRY
    if not _route_version(udf, POLARS_ROWS_ENTRY, pl):
        try:
            if _polars_rows(udf, s):
                return _map_polars_rows(udf, s, args, kwargs)
            return _map_polars(udf, s, args, kwargs)
        except _FallBack:
            pass  # the oracle runs AFTER the handler: no `__context__`
    return FALLBACK_ORACLE[POLARS_ROWS_ENTRY](udf, s, args, kwargs, skip=udf.skip_nulls)


def _polars_rows(udf: "WasmUdf", s: Any) -> bool:
    """the ROW entry's routing -- a polars `Struct` Series handed to a kernel whose kind is K2 (the
    compiler's projection reads a field of its first parameter). The kind decides compile vs refuse only: polars
    hands the UDF one `dict` per row whatever the kind, so the oracle (`map_elements`) is the same on both entries;
    a K1 / `either` / undetermined kernel keeps the E3 struct refusal of `_map_polars`."""
    if _st()._fault() in ("struct_refusal_data", "polars_rows_closed"):
        return False  # (mutant `polars_rows_closed`: the earlier refusal of every Struct input)
    return udf.kernel_kind() == "K2"


def _map_polars(udf: "WasmUdf", s: Any, args: tuple, kwargs: dict) -> Any:
    entry = "udf.polars"
    t0 = time.perf_counter_ns()
    rec = udf._current()  # ONE observation of the function for this call (`_kernel_validity`)
    pname = _first_param(udf)
    _status = _st()
    from . import _cdata
    from . import _pandas_reader as R

    # the arguments first: their refusal depends on no row, and polars' `map_batches` calls every function with
    # `return_dtype=` first and again without it on that `TypeError`, so a read before it is a read thrown away
    late = _status._fault() == "constants_after_read"  # (mutant: the column read first)
    if not late:
        slots, clanes = _data_step(udf, entry, lambda: _constants(udf, args, kwargs, rec))
    if _polars_struct(s) and _status._fault() != "struct_refusal_data":  # (mutant: the DATA read refusal decides)
        # E3: a Struct column hands the UDF one `dict` per row (polars' own `map_elements`, the entry's oracle); no
        # engine lane models a dict, so the kernel cannot be compiled for this input -- a COMPILE refusal the
        # authority decides (by default the oracle, warned and counted), never the reader's DATA refusal
        caught = None
        try:
            raise _refuse(f"engine=wasm: `{udf.name}`: column {s.name!r} (parameter {pname!r}) is a polars Struct, "
                          "which hands the UDF one dict per row, and no engine lane models a dict, so the kernel "
                          "cannot be compiled for it", "binding-not-modelled", column=s.name, parameter=pname)
        except BaseException as e:  # (raised and offered here, like every compile refusal: the signal from a handler)
            caught = e  # (decided after the handler: the exception may be the user's own)
        if caught is not None:
            e, caught = caught, None
            try:
                if offer_fallback(udf, e, entry, COMPILE):
                    raise _FallBack() from e
                with _AS_CAUGHT:
                    _RETHROW(e)
            finally:
                e = None
    unexportable = export_failed = None
    try:
        col = _data_step(udf, entry, lambda: R.read_polars(s, s.name, parameter=pname, missing_kind=L.AS_NONE))
    except (R.UnrepresentableName, R.UnvalidatedExport) as e:
        unexportable = e
    except _cdata.ArrowImportError as e:  # polars' own export of the Series failed (polars 1.20 cannot export a
        # `Categorical` / `Enum` column through its stream): the oracle never exports, so this is a COMPILE refusal
        if _status._fault() == "polars_export_error_raised":  # (mutant: the export error raised)
            raise
        export_failed = e
    if export_failed is not None:  # (offered after the handler, like the schema refusal below)
        _offer_compile(udf, entry, _refuse(f"engine=wasm: `{udf.name}`: polars could not export the Series (parameter "
                                           f"{pname!r}) through the Arrow C data interface ({export_failed}), so the "
                                           "kernel cannot be compiled for it", "binding-not-modelled", parameter=pname))
    if unexportable is not None:  # (a schema polars cannot export: a COMPILE refusal, offered after the handler)
        _offer_compile(udf, entry, _refuse(f"engine=wasm: `{udf.name}`: {unexportable.where} of the polars Series "
                                           f"(parameter {pname!r}) {_unexportable_why(unexportable)}, so the kernel "
                                           "cannot be compiled for it", "binding-not-modelled", parameter=pname))
    if late:
        slots, clanes = _data_step(udf, entry, lambda: _constants(udf, args, kwargs, rec))
    if udf.skip_nulls and col.null_count:
        col = NormalizedColumn(col.name, col.type_tag, L.NONE_POSSIBLE, col.length, col.null_count, col.data,
                               col.validity, col.offsets, col.dictionary, col.aux, col.source_dtype, dict(col.extra))
    lane = _data_step(udf, entry, lambda: lane_of(col, s.name, pname))
    t1 = time.perf_counter_ns()
    caught = None
    try:
        k = udf.kernel([lane] + clanes, observed=_observation(col, "polars", "a polars Series"), rec=rec)
    except BaseException as e:
        caught = e  # (decided after the handler: the exception may be the user's own)
    if caught is not None:
        e, caught = caught, None
        try:
            if getattr(e, "reason", None) in COMPILE_REASONS:
                _k2_handed_a_series(udf, "polars.Series", e)  # spine M4: a ROW kernel handed a Series has no entry
            if offer_fallback(udf, e, entry, COMPILE):
                raise _FallBack() from e
            with _AS_CAUGHT:
                _RETHROW(e)
        finally:
            e = None
    stats = BatchStats()
    g1 = _raw_call(udf, args, kwargs)
    res = _data_step(udf, entry, lambda: run_batch(k.server, k.batch, [col], slots, fuel_per_row=udf.fuel,
                                                   rerun=_rerun(g1, col), given=_returned_given(g1, col),
                                                   stats=stats))
    col = None  # the assembler needs only the result: a str result is not held beside its input
    t2 = time.perf_counter_ns()
    from ._assemble import polars_series

    # polars' own result object: `Series.map_elements` returns `self._from_pyseries(...)` (the receiver's class, a
    # subclass included) named by the receiver's own (Rust) name
    import polars as pl

    out = _polars_result_object(s, polars_series(res, pl.Series.name.fget(s) if isinstance(s, pl.Series) else s.name))
    _record(udf, stats, read_ns=t1 - t0, kernel_ns=t2 - t1, assemble_ns=time.perf_counter_ns() - t2)
    return out


# ---------------------------------------------------------------------------- the polars ROW kernel (K2)
_ROW_CHILD_TAGS = _INT_TAGS | {L.FLOAT32, L.FLOAT64, L.BOOL, L.UTF8}  # the K1 polars lanes (`lane_of`)


def _struct_refusal(udf: "WasmUdf", s: Any, pname: str | None, why: str, field: Any = None) -> BaseException:
    """The E3 struct refusal (`binding-not-modelled`, a COMPILE refusal: by default the oracle computes the call) for
    a polars row shape the row entry does not model; `why` names the shape (and `field`, the field)."""
    where = f"; field {field!r}" if field is not None else ""
    return _refuse(f"engine=wasm: `{udf.name}`: column {s.name!r} (parameter {pname!r}) is a polars Struct, which "
                   f"hands the UDF one dict per row{where}: {why}, so the kernel cannot be compiled for it",
                   "binding-not-modelled", column=s.name, parameter=pname)


def _offer_compile(udf: "WasmUdf", entry: str, e: BaseException) -> None:
    """Raise `e` (a COMPILE refusal) and offer it to the authority from its handler, like every compile refusal."""
    pending = None
    try:
        raise e
    except BaseException as caught:
        pending = caught  # (decided after the handler: the exception may be the user's own)
    if pending is not None:
        caught, pending = pending, None
        try:
            if offer_fallback(udf, caught, entry, COMPILE):
                raise _FallBack() from caught
            with _AS_CAUGHT:
                _RETHROW(caught)
        finally:
            caught = None


def _compile_step(udf: "WasmUdf", entry: str, step: Callable) -> Any:
    """A COMPILE step of an entry: its refusal is offered to THE authority in the COMPILE phase (by default the
    oracle runs) and re-raised otherwise -- the COMPILE twin of `_data_step`."""
    caught = None
    try:
        return step()
    except BaseException as e:
        caught = e  # (decided after the handler: the exception may be the user's own)
    if caught is not None:
        e, caught = caught, None
        try:
            if offer_fallback(udf, e, entry, COMPILE):
                raise _FallBack() from e
            with _AS_CAUGHT:
                _RETHROW(e)
        finally:
            e = None


def _polars_rows_shape(udf: "WasmUdf", s: Any, pname: str | None, fields: list, attrs: list) -> None:
    """The row entry's admission of the READ SET, decided from the projection alone (before any data is read), each
    rule a shape where the polars row (a `dict`, `polars-python` `conversion/mod.rs::struct_dict`) and the row the K2
    module models differ: `row.k` is CPython's `AttributeError` on a dict (`Objects/object.c:PyObject_GetAttr`), a
    non-`str` key a `KeyError` (`Objects/dictobject.c:dict_subscript`: a field name is a `str`)."""
    fault = _st()._fault()
    if not fields:
        raise _struct_refusal(udf, s, pname, "the kernel reads no field of its row")
    if attrs and fault != "polars_rows_attr_admitted":  # (mutant: `row.k` read as the field `k`)
        raise _struct_refusal(udf, s, pname, f"the kernel reads `{pname}.{attrs[0]}`, an attribute of the row, and a "
                              "dict has no such attribute (CPython raises AttributeError; write "
                              f"`{pname}[{attrs[0]!r}]`)", attrs[0])
    for k in fields:
        if type(k) is not str and fault != "polars_rows_int_key_admitted":
            raise _struct_refusal(udf, s, pname, f"the kernel reads `{pname}[{k!r}]`, and a polars row's keys are its "
                                  "field names (str): CPython raises KeyError", k)


def _unexportable_why(e: BaseException) -> str:
    """The refusal text of a polars schema the reader does not export (`_pandas_reader._dtype_tree`)."""
    from . import _pandas_reader as R

    if isinstance(e, R.UnvalidatedExport):
        return f"cannot be validated for the Arrow C data interface ({e.why})"
    return ("holds a NUL, which the Arrow C data interface cannot carry (polars' export would abort the process)"
            if type(e.name) is str and "\0" in e.name else
            "is not a str the Arrow C data interface can carry (polars' export would abort the process)")


def _polars_row_plan(udf: "WasmUdf", s: Any, pname: str | None) -> Any:
    """The dtype-level decision of the row entry (`_pandas_reader.polars_row_plan`: the one traversal of the dtype
    tree), before anything is compiled, exported or converted; each refusal is the E3 struct refusal (a COMPILE
    refusal: by default the exact fallback)."""
    from . import _pandas_reader as R

    refused = None
    try:
        return R.polars_row_plan(s)
    except (R.UnrepresentableName, R.UnvalidatedExport, R.UnconvertibleChild) as e:
        refused = e
    if isinstance(refused, R.UnconvertibleChild):
        _offer_compile(udf, POLARS_ROWS_ENTRY, _struct_refusal(udf, s, pname, _unconvertible_why(refused)))
    _offer_compile(udf, POLARS_ROWS_ENTRY, _struct_refusal(udf, s, pname, f"{refused.where} "
                                                           f"{_unexportable_why(refused)}"))


def _unconvertible_why(e: Any) -> str:
    if e.routed:  # (decided by the dtype: no value was converted)
        return (f"{e.where}: {e.why}; the plain call converts every field of every row to a Python object, read or "
                "not, and the row kernel does not run beside such a field")
    return (f"{e.where} holds a value polars cannot hand the function as a Python object ({e.why}): the plain call "
            "converts every field of every row, read or not, and raises")


def _polars_row_values(udf: "WasmUdf", s: Any, pname: str | None, plan: Any) -> None:
    """The value-level check of the row entry (`_pandas_reader.polars_row_values`), its LAST step before the first
    crossing: every other refusal is decided by now, so the pass is not paid for a call that falls back anyway."""
    from . import _pandas_reader as R

    refused = None
    try:
        R.polars_row_values(plan)
    except R.UnconvertibleChild as e:
        refused = e
    if refused is not None:
        _offer_compile(udf, POLARS_ROWS_ENTRY, _struct_refusal(udf, s, pname, _unconvertible_why(refused)))


def _read_polars_rows(udf: "WasmUdf", s: Any, pname: str | None, fields: list, plan: Any) -> list[NormalizedColumn]:
    """The projected children as wire columns, refusing (the E3 struct refusal) a field the row entry does not model:
    absent (CPython's `KeyError`), duplicate (`struct_dict` keeps one of them), an Arrow type `_cdata` does not read
    or that has no K1 lane (polars hands a `datetime` / `date` / `list` / `dict` / `Decimal` / `bytes` / a category's
    `str`: `conversion/any_value.rs::any_value_into_py_object`), and an outer-null row (`skip_nulls` skips it; the K2
    batch has no skipped row). A reader refusal (a buffer the C data interface does not allow) is a DATA refusal."""
    from . import _cdata
    from . import _pandas_reader as R

    entry = POLARS_ROWS_ENTRY
    fault = _st()._fault()
    shape = caught = None
    try:
        cols, outer = R.read_polars_struct(s, list(fields), parameter=pname, plan=plan)
    except (_cdata.StructShape, R.UnconvertibleChild) as e:
        shape = e
    except _cdata.ArrowImportError as e:  # polars' own export failed (polars 1.20 exports a struct with a logical
        # child -- Datetime, Date, Duration, Time, Decimal, Categorical, Enum -- as physical arrays under the logical
        # schema, and its stream refuses them): the oracle never exports, so this is a COMPILE refusal (exact fallback)
        shape = e if fault != "polars_rows_export_error_raised" else None  # (mutant: the export error raised)
        if shape is None:
            raise
    except BaseException as e:
        caught = e  # (decided after the handler: the exception may be the user's own)
    if caught is not None:
        e, caught = caught, None
        try:
            if offer_fallback(udf, e, entry, DATA):
                raise _FallBack() from e
            with _AS_CAUGHT:
                _RETHROW(e)
        finally:
            e = None
    if isinstance(shape, R.UnconvertibleChild):  # (a read `String` field the plain call cannot decode)
        _offer_compile(udf, entry, _struct_refusal(udf, s, pname, _unconvertible_why(shape)))
    elif isinstance(shape, _cdata.ArrowImportError):
        _offer_compile(udf, entry, _struct_refusal(udf, s, pname, f"polars could not export the struct through the "
                                                   f"Arrow C data interface ({shape})"))
    elif shape is not None:  # (offered after the reader's handler: a COMPILE refusal of its own)
        why = {"absent": "the struct has no such field (CPython raises KeyError)",
               "duplicate": f"the field name is not unique in the struct ({shape.detail})",
               "unsupported": f"the field's Arrow type {shape.detail} has no engine lane",
               "not-struct": f"the exported array is not a struct ({shape.detail})"}[shape.kind]
        _offer_compile(udf, entry, _struct_refusal(udf, s, pname, why, shape.field))
    if outer and fault != "polars_rows_outer_null_ignored":  # (mutant: an outer-null row computed from its children)
        _offer_compile(udf, entry, _struct_refusal(udf, s, pname, f"{outer} row(s) of the struct are null (polars "
                                                   "skips them under skip_nulls; a row kernel batch has no skipped row)"))
    for k, c in zip(fields, cols):
        if c.type_tag == L.UINT64 and fault != "polars_rows_uint64_unchecked" and _uint64_past_int64(c):
            # polars hands the UDF the exact `int` (`any_value_into_py_object`: `AnyValue::UInt64`); the kernel's int
            # is int64, so the shape is not modelled -- refused before any row, the fallback computes it exactly
            _offer_compile(udf, entry, _struct_refusal(udf, s, pname, "a UInt64 value from 2**63 up does not fit the "
                                                       "kernel's int (int64)", k))
        if c.type_tag not in _ROW_CHILD_TAGS:
            _offer_compile(udf, entry, _struct_refusal(udf, s, pname, f"the field's type {c.source_dtype} has no engine "
                                                       "lane (polars hands the UDF an object the kernel does not "
                                                       "model)", k))
    return cols


def _uint64_past_int64(c: NormalizedColumn) -> bool:
    """Does a present (non-null) value of the uint64 wire column `c` reach 2**63?"""
    import numpy as np

    vals = np.frombuffer(c.data, dtype="<u8", count=c.length)
    big = vals >= np.uint64(2**63)
    if c.validity is not None:
        valid = np.unpackbits(np.frombuffer(bytes(c.validity), dtype=np.uint8), bitorder="little",
                              count=c.length).astype(bool)
        big &= valid
    return bool(big.any())


def _map_polars_rows(udf: "WasmUdf", s: Any, args: tuple, kwargs: dict) -> Any:
    """THE polars ROW kernel entry (`udf.polars.rows`): `pl.struct(cols).map_batches(wasm(f))` and
    `wasm(f)(struct_series)` with a K2 kernel. The oracle is the entry's table row (`_oracle_polars_rows`: the plain
    `map_elements`, one dict per row, a null child as `None`, the dtype polars infers); the compiled path is the
    pandas K2 module over the struct's children as wire columns (`_cdata.read_struct`: no per-row Python).

    constants (first: polars' `map_batches` retries without `return_dtype=` on that TypeError) -> the projection
    (fields + their access form, one compiler run) -> the read-set admission -> the children (each admitted,
    refused as the E3 struct refusal when not modelled) -> the lanes (`lane_of`: the K1 polars lanes) -> the K2
    module (keyed by the struct fingerprint) -> `run_batch` (chunked; CPython's own exception for a raising row, the
    one-row slice re-run by `map_elements`) -> the K1 polars assembler, typed as polars infers the plain call's
    result (`polars_series_inferred`)."""
    import polars as pl

    entry = POLARS_ROWS_ENTRY
    t0 = time.perf_counter_ns()
    rec = udf._current()  # ONE observation of the function for this call (`_kernel_validity`)
    pname = _first_param(udf)
    slots, clanes = _data_step(udf, entry, lambda: _constants(udf, args, kwargs, rec))
    empty = pl.Series.__len__(s) == 0
    if empty and udf.fallback != "raise":
        # polars calls nothing on an empty Series: the entry's table row answers (the plain call: polars' own
        # `ComputeError`, the output type cannot be determined)
        run = _open_run(udf)
        if run is not None:
            run.no_rows = True
        return FALLBACK_ORACLE[POLARS_ROWS_ENTRY](udf, s, args, kwargs, skip=udf.skip_nulls)
    plan = _polars_row_plan(udf, s, pname)  # (the dtype tree: before any compile, export or conversion)
    name, source = _compile_step(udf, entry, lambda: udf._unit(rec))
    fields, nconst, attrs = _compile_step(udf, entry, lambda: project_kernel_access(name, source))
    _compile_step(udf, entry, lambda: _polars_rows_shape(udf, s, pname, fields, attrs))
    cols = _read_polars_rows(udf, s, pname, fields, plan)
    lanes = [_data_step(udf, entry, lambda: lane_of(c, k, None)) for k, c in zip(fields, cols)]
    if len(clanes) != nconst:  # pragma: no cover - _constants binds the same signature the compiler counted
        raise _errors().WasmInternalError(f"`{name}`: {len(clanes)} constants bound, the projection counts {nconst}")
    from ..runtime import abi as _abi

    params = [_abi.row_field_spelling(k, ln) for k, ln in zip(fields, lanes)] + clanes
    fp = "|".join(["K2", "polars-struct"] + [f"{c.type_tag}/{c.missing_kind}/{ln}" for c, ln in zip(cols, lanes)]
                  + ["polars"])
    t1 = time.perf_counter_ns()
    k = _compile_step(udf, entry, lambda: udf.kernel_k2(params, fp, rec=rec))
    if udf.skip_nulls and _optional_str_result(k) and _polars_str_result_truncates():
        # the installed polars builds an inferred `str` result that starts with a null from its leading nulls and
        # its first value only (polars 1.20-1.35 `map/mod.rs::iterator_to_string`; never calling the function on a
        # later row): the assembler builds every row, so this shape is refused before any row runs (exact fallback)
        _offer_compile(udf, entry, _struct_refusal(udf, s, pname, "the installed polars builds a str result that "
                                                   "starts with a null from its leading rows only (polars < 1.36 "
                                                   "under skip_nulls), which the row kernel's result does not "
                                                   "reproduce"))
    if _st()._fault() != "polars_row_values_not_run":  # (mutant: the value pass never discharged)
        _polars_row_values(udf, s, pname, plan)  # (last: every other refusal is decided)
    if empty:  # (strict: decided as with rows, by the dtypes; the result has the compiled rule's type)
        from ._assemble import polars_series

        return _polars_result_object(s, _no_rows_of(k, lambda res: polars_series(res, pl.Series.name.fget(s))))
    stats = BatchStats()
    n = pl.Series.__len__(s)
    res = _data_step(udf, entry, lambda: run_batch(
        k.server, k.batch, cols, slots, n_rows=n, fuel_per_row=udf.fuel, rerun=_rerun_polars_row(udf, s, args, kwargs),
        given=_returned_given_polars_row(udf, s, args, kwargs, fields), stats=stats))
    cols = None  # the assembler needs only the result
    t2 = time.perf_counter_ns()
    from ._assemble import polars_series_inferred

    # the plain call's dtype (polars infers it from the values; never the annotation) and its name (polars' own)
    out = _polars_result_object(s, polars_series_inferred(res, pl.Series.name.fget(s), lambda: _plain_null_dtype(udf, s)))
    _record(udf, stats, read_ns=t1 - t0, kernel_ns=t2 - t1, assemble_ns=time.perf_counter_ns() - t2)
    return out


def _polars_result_object(s: Any, out: Any) -> Any:
    """The compiled result as the object the plain call returns: polars' `Series.map_elements` wraps its native
    result with `self._from_pyseries(...)` (`polars/series/series.py`), so a `pl.Series` subclass receiver gets an
    instance of its own class; an exact `pl.Series` is returned as built."""
    import polars as pl

    if type(s) is pl.Series or not isinstance(s, pl.Series) or _st()._fault() == "polars_result_class_dropped":  # (mutant: always a plain pl.Series)
        return out
    return s._from_pyseries(out._s)


def _optional_str_result(k: Any) -> bool:
    """Is the K2 kernel's result lane `str | None` (its batch export's `returns` row, the one source of the lane)?"""
    from ..runtime import abi as _abi

    row = (getattr(k.server, "exports_table", None) or {}).get(k.batch) or {}
    return _abi.parse_batch_lane(row.get("returns")) == ("str", "None")


_STR_RESULT_TRUNCATES: list = []  # the installed polars' answer, once per process (polars cannot change under it)


def _polars_str_result_truncates() -> bool:
    """Does the INSTALLED polars' plain call (`map_elements` without `return_dtype`, `skip_nulls=True`, over a
    struct) return FEWER rows than its input when the inferred `str` result starts with a null? polars' own run of a
    3-row struct whose function returns `None`, `"a"`, `"b"`: polars 1.20.0 ... 1.35.2 return `[None, "a"]`
    (`polars-python` `src/map/mod.rs::iterator_to_string` has no `.chain(it)` after the leading nulls), 1.36.0 onward
    every row. Asked of the behaviour, never of a version number."""
    import polars as pl

    if _st()._fault() == "polars_str_result_unprobed":
        return False  # mutant: the assembler trusted on every polars
    if not _STR_RESULT_TRUNCATES:
        outs = iter([None, "a", "b"])
        with _fallback_scope(), _quiet_polars_probe():
            r = pl.Series.map_elements(pl.Series("", [{"p": 0}, {"p": 1}, {"p": 2}]), lambda row: next(outs, None),
                                       skip_nulls=True)
        _STR_RESULT_TRUNCATES.append(pl.Series.__len__(r) != 3)
    return _STR_RESULT_TRUNCATES[0]


def _polars_one_row(udf: "WasmUdf", s: Any, row: int, args: tuple, kwargs: dict, seen: list) -> None:
    """polars' own run of the RAW function on row `row` (the one-row slice through `map_elements`, so the dict is the
    one polars builds); `seen` receives (the dict, the result)."""
    import polars as pl

    f = _oracle_fn(udf)

    def probe(r: Any) -> Any:
        out = _errors().run_body(_open_run(udf), f, (r, *args), kwargs, True)
        seen.append((r, out))
        return out

    with _fallback_scope(), _quiet_polars_probe():  # (the plain call, as the entry's oracle: no `return_dtype`)
        pl.Series.map_elements(pl.Series.slice(s, row, 1), probe, skip_nulls=udf.skip_nulls)


@contextmanager
def _quiet_polars_probe() -> Iterator[None]:
    """An INTERNAL polars query of the row entry (the null-dtype probe, the one-row rerun / provenance runs) is not
    the user's call: polars' own advice on `map_elements` (polars 1.x warns `MapWithoutReturnDtypeWarning` on every
    call without `return_dtype`; `PolarsInefficientMapWarning`) is not shown for it, and under `simplefilter("error")`
    it must not abort the query. Every other warning (the user function's own) passes."""
    import polars as pl

    with warnings.catch_warnings():
        if _st()._fault() != "polars_probe_warnings_leak":  # (mutant: the probes warn as the user's call would)
            for nm in ("MapWithoutReturnDtypeWarning", "PolarsInefficientMapWarning"):
                cat = getattr(pl.exceptions, nm, None)
                if cat is not None:
                    warnings.filterwarnings("ignore", category=cat)
        yield


def _plain_null_dtype(udf: "WasmUdf", s: Any) -> Any:
    """The dtype the installed polars gives the PLAIN call's result when every value is null: polars' own
    `map_elements` (no `return_dtype`) on the first row, whose function returns `None` (`from_any_values` over nulls
    depends on the input's dtype and `skip_nulls` only: polars 2.x `Null`, polars 1.x the input's dtype)."""
    import polars as pl

    with _fallback_scope(), _quiet_polars_probe():
        out = pl.Series.map_elements(pl.Series.slice(s, 0, 1), lambda r: None, skip_nulls=udf.skip_nulls)
    return pl.Series.dtype.fget(out)


def _rerun_polars_row(udf: "WasmUdf", s: Any, args: tuple, kwargs: dict) -> Callable:
    """D-M3-3 on a polars row: CPython's own exception for the failing row."""
    def rerun(row: int, etype: type) -> BaseException | None:
        got = None
        try:
            try:
                _polars_one_row(udf, s, row, args, kwargs, [])
            except BaseException as e:  # noqa: BLE001 -- the oracle's own exception IS the answer
                got = e
            # (tested after the handler: `isinstance` reads the user's exception's `__class__` when it is not an
            # instance)
            return got if got is not None and isinstance(got, etype) else None
        finally:
            got = None  # (no frame -> traceback -> exception cycle: main's `except ... as e` cleanup drops it too)

    return rerun


def _returned_given_polars_row(udf: "WasmUdf", s: Any, args: tuple, kwargs: dict, fields: list) -> Callable:
    """OQ2 (b) on a polars row, widened by the row entry's dtype rule (the plain call decides the result; an
    annotation never makes the call raise where the plain call does not): True when the function, run by polars on
    that row, returns `None` -- one of the row's own missing fields OR a `None` it produced. polars writes it as a
    null (`call_and_collect_anyvalues`: `None` -> `AnyValue::Null`) whatever the annotation, and the entry's oracle IS
    the plain call, so the fallback is exact. (A float NaN is no missing value to a float lane, which holds it.)"""
    fault = _st()._fault()

    def given(row: int) -> bool:
        seen: list = []
        try:
            _polars_one_row(udf, s, row, args, kwargs, seen)
        except BaseException:  # noqa: BLE001 -- no value was returned
            return False
        if not seen:
            return False
        r, out = seen[0]
        if fault == "polars_rows_produced_none_raises":  # (mutant: round 1's rule, a produced None raised loudly)
            return any(type(r) is dict and k in r and out is r[k] and _given_missing_value(r[k]) for k in fields)
        return out is None

    return given


def _polars_struct(s: Any) -> bool:
    """Is `s` a polars Series of dtype `Struct`? Read with polars' own `Series.dtype` (never a subclass override)."""
    import polars as pl

    try:
        dt = pl.Series.dtype.fget(s)
    except Exception:  # noqa: BLE001 -- not readable as a polars Series: the reader decides
        return False
    return isinstance(dt, pl.Struct) or dt is pl.Struct


def _pl_dtype_of(udf: WasmUdf) -> Any:
    import polars as pl

    ann = getattr(udf.python_fn, "__annotations__", {}).get("return")
    name = getattr(ann, "__name__", None) or str(ann)
    return {"int": pl.Int64, "float": pl.Float64, "bool": pl.Boolean, "str": pl.String}.get(name.split("|")[0].strip())


# ---------------------------------------------------------------- the pandas engine protocol entries
_UDFS: "weakref.WeakKeyDictionary[Any, dict]" = weakref.WeakKeyDictionary()
_UDFS_LOCK = _process_lock()


def udf_for(fn: Callable, *, fallback: str | None = None, skip_nulls: bool = True, fuel: int | None = None) -> WasmUdf:
    """THE one WasmUdf per (function, options) (reuse: `wasm(f)` twice, or `s.map(f, engine=wasm)` per call, never
    recompiles). An existing `WasmUdf` handed to an engine (`s.map(wasm(f), engine=wasm(fallback="raise"))`) goes
    through the SAME option validation and an explicit strict mode wins (r2 S2: `WasmUdf.under`)."""
    if isinstance(fn, WasmUdf):
        return fn.under(fallback=fallback, skip_nulls=skip_nulls, fuel=fuel)
    fallback = _fallback_mode(fallback)  # `wasm(f)` and `wasm(f, fallback="python")` are ONE UDF (one compile cache)
    key = (fallback, bool(skip_nulls), fuel)
    with _UDFS_LOCK:
        caught = None
        try:
            per = _UDFS.setdefault(fn, {})
        except TypeError as e:
            caught = e  # unhashable: not remembered
        if caught is not None:  # (built after the handler, while its exception is held: the constructor reads the
            e, caught = caught, None  # user's callable)
            try:
                return WasmUdf(fn, fallback=fallback, skip_nulls=skip_nulls, fuel=fuel)
            finally:
                e = None
        u = per.get(key)
        if u is None:
            u = per[key] = WasmUdf(fn, fallback=fallback, skip_nulls=skip_nulls, fuel=fuel)
        return u


def _options_of(decorator: Any) -> dict:
    return dict(getattr(decorator, "__pythscribe_options__", {}) or {})


def pandas_map(data: Any, func: Any, args: tuple, kwargs: dict, decorator: Any, skip_na: bool) -> Any:
    """`wasm.__pandas_udf__.map` (pandas calls it for `s.map(f, engine=wasm)`, A0-P §2.3)."""
    import sys

    pd = sys.modules.get("pandas")
    if pd is None or not isinstance(data, pd.Series):
        raise _refuse("engine=wasm: `__pandas_udf__.map` maps a pandas Series (DataFrame.map has no engine slot)",
                      "entry-unregistered")
    call = _pandas_call("Series.map", sys._getframe(1), data, func, args, kwargs, decorator, skip_na)
    opts = _options_of(decorator)
    u = udf_for(func, fallback=opts.get("fallback"), skip_nulls=opts.get("skip_nulls", True), fuel=opts.get("fuel"))
    with _Run(u, "Series.map"):
        return map_series(u, data, tuple(args or ()), dict(kwargs or {}), skip=bool(skip_na), wrapper=False, call=call)


def pandas_apply(data: Any, func: Any, args: tuple, kwargs: dict, decorator: Any, axis: Any) -> Any:
    """`wasm.__pandas_udf__.apply` -- pandas calls it for `df.apply(f, axis=..., raw=..., engine=wasm)` (A0-P §2.2;
    pandas handles an empty axis itself, refuses `result_type=`, and returns this result unchanged). R-A1-4:
    `axis` in {1, "columns"} runs the K2 row kernel (`apply_rows`); `axis` in {0, "index"} is refused
    `apply-axis-not-rows` and `raw=True` (an ndarray `data`) `apply-raw`. On this ENGINE entry the fallback (the
    default, plan §9; `fallback="raise"` refuses) covers both and every compile refusal (D-7 (c): "cannot be compiled
    or admitted"), computing pandas' own engine="python" result with a `WasmEngineFallbackWarning` (R-A1-5 r17)."""
    import sys

    call = _pandas_call("DataFrame.apply", sys._getframe(1), data, func, args, kwargs, decorator, axis)
    opts = _options_of(decorator)
    u = udf_for(func, fallback=opts.get("fallback"), skip_nulls=opts.get("skip_nulls", True), fuel=opts.get("fuel"))
    with _Run(u, APPLY_ENTRY) as run:
        return _apply(run, u, data, args, kwargs, axis, call)


def _apply(run: _Run, u: WasmUdf, data: Any, args: tuple, kwargs: dict, axis: Any, call: _PandasCall) -> Any:
    args, kwargs = tuple(args or ()), dict(kwargs or {})
    pd = sys.modules.get("pandas")
    np = sys.modules.get("numpy")
    # RELPREP1: the version gate first, on every branch of this entry (axis=0 / raw=True included), so the strict mode
    # names the versions and the default routes the user's call to engine="python"
    if pd is not None and _route_version(u, APPLY_ENTRY, pd, call.why):
        return FALLBACK_ORACLE[APPLY_ENTRY](u, call)
    axis_rows = axis in (1, "columns")
    if np is not None and isinstance(data, np.ndarray):
        e = _refuse("engine=wasm: DataFrame.apply(raw=True) hands the UDF ndarray rows / columns, which the compiled "
                    "subset does not model; drop raw=True", "apply-raw")
        if not offer_fallback(u, e, APPLY_ENTRY, COMPILE, inexact=call.why):
            raise e
        return FALLBACK_ORACLE[APPLY_ENTRY](u, call)
    if pd is None or not isinstance(data, pd.DataFrame):
        raise _refuse("engine=wasm: `__pandas_udf__.apply` applies over a pandas DataFrame", "entry-unregistered")
    if not axis_rows:
        e = _refuse("engine=wasm: DataFrame.apply(axis=0) hands the UDF whole columns (column-wise UDFs use Series "
                    "methods, outside the compiled subset); a row kernel is `axis=1`", "apply-axis-not-rows")
        if not offer_fallback(u, e, APPLY_ENTRY, COMPILE, inexact=call.why):
            raise e
        return FALLBACK_ORACLE[APPLY_ENTRY](u, call)
    run.entry = FRAME_ENTRY
    return apply_rows(u, data, args, kwargs, call=call)


# r3 B2: pandas' two engine-protocol callers -- (module, the parameters of the pinned 3.0.x signature, then **kwargs).
# The hook is bound to the user's call only through its DIRECT caller being this code (never a stack search).
_PANDAS_CALLERS = {
    "DataFrame.apply": ("pandas.core.frame",
                        ("self", "func", "axis", "raw", "result_type", "args", "by_row", "engine", "engine_kwargs")),
    "Series.map": ("pandas.core.series", ("self", "func", "na_action", "engine")),
}


class _PandasCall:
    """r3 B1-B3: the user's own pandas call that reached the engine hook (`df.apply(..., engine=wasm)` /
    `s.map(..., engine=wasm)`), which the fallback REPLAYS on engine="python": `fn` is the very code object of pandas'
    method the hook was called from (a function over pandas' own code and globals -- never the user-visible
    method, which a subclass or a wrapper may override), `obj` its `self`, `kw` every argument of that call exactly as
    pandas holds it (the user's own `func` object included), then `engine=None`. `why` is set (and `fn` None) when
    the call cannot be recovered with certainty: the fallback is then not exact and the compile refusal stands."""

    __slots__ = ("method", "fn", "obj", "kw", "why", "data", "func", "proto")

    def __init__(self, method, fn, obj, kw, why, data, func, proto):
        self.method, self.fn, self.obj, self.kw, self.why = method, fn, obj, kw, why
        self.data, self.func, self.proto = data, func, proto  # (the protocol's own arguments: the r2 guess mutant)

    def replay(self, udf: "WasmUdf | None" = None) -> Any:
        _status = _st()

        fault = _status._fault()
        if self.fn is None:  # only reachable under the `fallback_inexact_guessed` mutant (the r2 guess)
            return self._guess(udf)
        kw = dict(self.kw)
        if fault == "fallback_replay_raw_fn" and udf is not None:
            kw["func"] = _oracle_fn(udf)  # mutant (r2 B3): the raw function, not the user's callable
        if fault == "k2_fallback_drops_constants" and "args" in kw:
            kw["args"] = ()  # mutant (V-A1-7 `fallback-drops-constants`): the constants dropped
        with _fallback_scope():
            if fault == "fallback_replay_user_method":  # mutant (r2 B1): the user-visible method, re-entered
                return getattr(self.obj, self.method.split(".")[1])(**kw, engine=None)
            return _errors().run_body(_open_run(udf), self.fn, (self.obj,), {**kw, "engine": None})

    def _guess(self, udf: "WasmUdf | None") -> Any:
        import pandas as pd

        data, args, kwargs, extra = self.data, *self.proto
        with _fallback_scope():
            if self.method == "Series.map":
                return _errors().run_body(_open_run(udf), pd.Series.map, (data, self.func),
                                          {"na_action": "ignore" if extra else None, **kwargs})
            return _errors().run_body(_open_run(udf), pd.DataFrame.apply, (data, self.func),
                                      {"axis": extra, "raw": False, "by_row": "compat", "args": tuple(args or ()),
                                       **dict(kwargs or {})})


def _pandas_call(method: str, hook: Any, data: Any, func: Any, args: Any, kwargs: Any, decorator: Any,
                 extra: Any) -> _PandasCall:
    """The user's call (`_PandasCall`), bound to the engine hook's DIRECT caller `hook.f_back` -- `hook` is the
    `_WasmPandasEngine.map` / `.apply` frame. It is pandas' own `method` only if: its code is that method's (qualified
    name, module globals, the pinned parameter layout, no closure) and its locals hold THIS call (`engine` is the
    decorator handed here, `func` / `args` / `kwargs` / `data` the very objects; `self` is `data` for `Series.map`).
    A direct caller is unambiguous (one per hook call, per thread; a nested call has its own), so a wrapper around
    the method, a subclass, threads and nested applies on one object replay exactly. Anything else -- the protocol
    called directly, another pandas, a changed layout -- is `why` (fail closed: no parameter is defaulted). On
    `raw=True` a frame with `attrs` / `flags` is `why` too (pandas re-wraps a raw result without `__finalize__`)."""
    import sys
    import types

    why = _caller_problem(method, hook, data, func, args, kwargs, decorator, extra)
    fn = obj = kw = None
    if why is None:
        caller = hook.f_back
        loc = caller.f_locals
        names = _PANDAS_CALLERS[method][1]
        obj = loc["self"]
        kw = {n: loc[n] for n in names if n not in ("self", "engine")}
        kw.update(loc["kwargs"])
        fn = types.FunctionType(caller.f_code, caller.f_globals, caller.f_code.co_name)
        pd = sys.modules["pandas"]
        base = pd.DataFrame if method == "DataFrame.apply" else pd.Series
        if not _exact_pandas_type(obj, base):
            # r4 (Codex r3 B1): a subclass can re-wrap (`_constructor_sliced`), re-read (`.values`) or finalize
            # (`__finalize__`) a replayed result differently from the single python-engine pass, so the replay is
            # exact only on the base type itself (fail closed for every subclass, every axis / raw / by_row).
            why = (f"the calling object is a subclass of pandas.{base.__name__} ({type(obj).__qualname__}): a subclass "
                   "may rebuild or finalize the result differently, so the engine cannot return engine=\"python\"'s "
                   "exact result; use engine=\"python\"")
        elif method == "DataFrame.apply" and kw["raw"]:
            if obj.attrs or not obj.flags.allows_duplicate_labels:
                why = ("pandas' engine protocol re-wraps a raw=True result without the frame's `attrs` / `flags`, so "
                       "the engine cannot return engine=\"python\"'s exact result; drop raw=True or use "
                       "engine=\"python\"")
    if why is not None:
        fn = None
    return _PandasCall(method, fn, obj, kw, why, data, func, (args, kwargs, extra))


def _exact_pandas_type(obj: Any, base: type) -> bool:
    """The replay is exact only on pandas' own class, never a subclass (Codex r3 B1; see `_pandas_call`)."""
    return type(obj) is base


def _caller_problem(method: str, hook: Any, data: Any, func: Any, args: Any, kwargs: Any, decorator: Any,
                    extra: Any) -> str | None:
    import sys

    from ..decorators import _WasmPandasEngine

    hook_fn = _WasmPandasEngine.__dict__[method.split(".")[1]]
    if hook is None or hook.f_code is not getattr(hook_fn, "__func__", hook_fn).__code__:
        return "the engine was not entered through `wasm.__pandas_udf__`"
    caller = hook.f_back
    modname, names = _PANDAS_CALLERS[method]
    mod = sys.modules.get(modname)
    if caller is None or mod is None:
        return f"the protocol was not called by pandas' `{method}`"
    code = caller.f_code
    layout = (code.co_argcount == len(names) and code.co_kwonlyargcount == 0 and bool(code.co_flags & 0x08)
              and code.co_varnames[:len(names) + 1] == names + ("kwargs",) and not code.co_freevars)
    if getattr(code, "co_qualname", None) != method or caller.f_globals is not mod.__dict__ or not layout:
        return f"the protocol was not called by pandas' own `{method}` (pandas 3.0.x)"
    loc = caller.f_locals
    same = (loc.get("engine") is decorator and loc.get("func") is func and loc.get("kwargs") is kwargs
            and all(n in loc for n in names))
    if method == "DataFrame.apply":
        same = same and loc.get("data") is data and loc.get("args") is args and loc.get("axis") is extra
    else:
        same = same and loc.get("self") is data and args == ()
    if not same:
        return f"pandas' `{method}` frame does not hold this call"
    return None


# ---------------------------------------------------------------- spine M4: the K2 row kernel (DataFrame.apply)
_ENTRY_HINT = {
    "K1@pandas.DataFrame": "an element kernel (K1) maps a Series: map a column (`df.apply(wasm(f))` maps each column, "
                           "`df[c].map(f, engine=wasm)` one), or write a row kernel and run "
                           "`df.apply(g, axis=1, engine=wasm)`",
    "K2@pandas.Series": "a row kernel (K2) reads a DataFrame's rows: run `df.apply(g, axis=1, engine=wasm)`",
    "K2@polars.Series": "a row kernel (K2) reads a row's fields: hand it a struct of the columns, "
                        "`pl_df.select(pl.struct(cols).map_batches(wasm(g)))`",
    "polars.DataFrame": "polars has no DataFrame engine slot: run a row kernel over a struct of the columns, "
                        "`pl_df.select(pl.struct(cols).map_batches(wasm(g)))` (or on pandas, "
                        "`pl_df.to_pandas().apply(g, axis=1, engine=wasm)`), or map a column with "
                        "`pl.col(c).map_batches(wasm(f))`",
    "numpy.ndarray": "an ndarray has no engine entry: wrap it, `pd.Series(a)` (or `pl.Series(a)`)",
}


def derive_entry(udf: WasmUdf, shape: str) -> str:
    """Spine M4 (D-M4-1, D-M4-8): THE entry of a container call on the wrapper, from the kernel's static kind and the
    argument's shape -- `engine.apply.rows` (a row kernel over a DataFrame), `udf.series` / `udf.polars` (an element
    kernel over a Series) -- or `entry-unregistered` naming the workaround, raised whatever `fallback=` says (there
    is no oracle: per-column map, per-row apply and an ndarray map are three answers). The compiled path and the
    fallback both route through here (ONE classification, two executors). When the call boundary (2.7) lands, this
    moves into `_admit` unchanged."""
    _status = _st()

    if shape in ("polars.DataFrame", "numpy.ndarray"):
        raise _refuse(f"engine=wasm: `{udf.name}` was given a {shape}; {_ENTRY_HINT[shape]}", "entry-unregistered")
    kind = udf.kernel_kind()
    if _status._fault() == "registry_open":
        return {"pandas.DataFrame": FRAME_ENTRY, "pandas.Series": "udf.series"}.get(shape, "udf.polars")
    if kind == "undetermined":
        # review fold S1 (R-A1-11 fail-closed, R-A1-1 `role-undetermined`): the kind -- and so the entry and its
        # oracle -- cannot be read; never a default entry, whatever `fallback=` says
        raise _refuse(f"engine=wasm: `{udf.name}` was given a {shape}, and whether it is an element kernel (K1) or a "
                      f"row kernel (K2) cannot be determined: {udf.kind_why}", "role-undetermined")
    if shape == "pandas.DataFrame":
        if kind == "K1":
            raise _refuse(f"engine=wasm: `{udf.name}` was given a pandas.DataFrame; {_ENTRY_HINT['K1@pandas.DataFrame']}",
                          "entry-unregistered")
        return FRAME_ENTRY
    if kind == "K2":
        raise _refuse(f"engine=wasm: `{udf.name}` was given a {shape}; {_ENTRY_HINT['K2@' + shape]}",
                      "entry-unregistered")
    return "udf.series" if shape == "pandas.Series" else "udf.polars"


def _k2_handed_a_series(udf: WasmUdf, shape: str, cause: BaseException, *, wrapper: bool = True) -> None:
    """The K1 Series path keeps M3's direct K1 compile; only when THAT compile is refused is the kind asked
    (`derive_entry`, the ONE classifier): a row kernel handed a Series is `entry-unregistered` (never a K1 fallback,
    D-M4-8). An UNDETERMINED kind (review fold S1/N-2: fail-closed, never `udf.series` by default) leaves the K1
    compile refusal standing and RAISED -- no fallback covers it, since which oracle (`s.map(f)` or the
    row oracle) is CPython's own answer is exactly what cannot be read. On pandas' `Series.map` ENGINE entry
    (`wrapper=False`) the oracle does not depend on the kind (pandas' own `s.map` is it), so there an undetermined
    kind leaves the K1 compile refusal to D-7 as in M3. Returns only for a K1 / either kind (or that entry)."""
    D = _errors()
    _status = _st()

    if not wrapper:
        # r3 B3: on pandas' `Series.map` ENGINE entry the entry point fixes the kind (pandas hands `func` one element),
        # and pandas' own `s.map` is the oracle -- the kind (projection or annotation) is never asked there
        return
    caught = None
    try:
        derive_entry(udf, shape)
    except D.WasmEngineRefusal as e:
        caught = e  # (decided after the handler: the exception may be the user's own)
    if caught is not None:
        e, caught = caught, None
        try:
            reason = getattr(e, "reason", None)
            if reason != "entry-unregistered" and _status._fault() == "kind_default_open":
                return  # mutant (review r1 S1): the pre-fix swallow -- the K1 path (and its fallback) runs
            if reason == "role-undetermined" and not wrapper:
                return  # `Series.map` engine entry: pandas' own `s.map` is the oracle whatever the kind (D-7 as in M3)
            if reason == "role-undetermined":
                # r2 B2: ONLY an undetermined kind stays strict (owner: no oracle is known); a known kind (K1 /
                # either, incl. a scalar-annotated first parameter, `_declares_element`) returns and the authority decides
                cause.args = (f"{cause.args[0] if cause.args else cause} -- and the kernel's kind is undetermined "
                              f"({udf.kind_why or 'the projection cannot read it'}), so the CPython fallback does not "
                              "apply (no oracle is known); annotate the first parameter with its element type (e.g. "
                              "`s: str`) to declare an element kernel",) + tuple(cause.args[1:])
                raise cause
            # the kind is read from the source, so a kernel that only READS like a row lands here: name the compile refusal
            e.args = (f"{e.args[0] if e.args else e} (compiling it as an element kernel was refused: {cause})",
                      ) + tuple(e.args[1:])
            raise e from cause
        finally:
            e = None


def _oracle_fn(udf: WasmUdf) -> Callable:
    """The RAW Python function (a `@wasm` UDF's own body, never its decorated wrapper): CPython's own run."""
    binding = _binding_of(udf.python_fn)
    return binding.python_fn if binding is not None else udf.python_fn


def _fallback_scope():
    from .. import granularity as _gr

    return _gr.suppressed()


def _row_oracle(udf: WasmUdf, args: tuple, kwargs: dict) -> Callable:
    _status = _st()

    f = _oracle_fn(udf)
    if _status._fault() == "k2_fallback_drops_constants":
        return lambda r: f(r)  # mutant (V-A1-7 `fallback-drops-constants`): the constants dropped
    return lambda r: f(r, *args, **kwargs)


def _oracle_apply_rows(udf: WasmUdf, df: Any, args: tuple, kwargs: dict, skip: bool = False) -> Any:
    """The wrapper's D-14 row oracle (`wasm(g)(df)`): pandas' BASE `DataFrame.apply` (r3 B1: never a subclass
    override the user did not call -- the compiled path's semantics)."""
    import pandas as pd

    with _fallback_scope():
        return _errors().run_body(_open_run(udf), pd.DataFrame.apply, (df, _row_oracle(udf, args, kwargs)), {"axis": 1})


def _oracle_series(udf: WasmUdf, s: Any, args: tuple, kwargs: dict, skip: bool = False) -> Any:
    """The wrapper's D-14 vectorize oracle (`wasm(f)(s)`, `s.pipe(wasm(f))`): pandas' BASE `Series.map` (r3 B1).
    pandas decides how to use what it is handed from that object's own attributes (`map_array`: a mapping when
    `is_dict_like` -- `__getitem__`, `keys`, `__contains__` -- else a callable), and the user's function object may
    carry those attributes, so pandas is never handed `f` itself: with no constants it gets a FRESH
    `functools.partial(f)` -- a callable of a type with no mapping attributes that nobody else holds (the dispatch
    class of main's forwarding lambda), exactly the object pandas 3.0's `Series.map` builds itself, and C-level, so
    each element costs no extra Python frame (#620); with constants, the forwarding lambda (the element first)."""
    import pandas as pd

    _status = _st()

    f = udf.python_fn
    fault = _status._fault()
    if fault == "wrapper_oracle_direct" and not args and not kwargs:
        g = f  # mutant: the user's object itself, which pandas may read as a mapping
    elif not args and not kwargs and fault != "wrapper_oracle_lambda":  # (mutant: the pre-#620 per-element lambda)
        g = functools.partial(f)
    else:
        g = (lambda x: f(x, *args, **kwargs))
    with _fallback_scope():
        return _errors().run_body(_open_run(udf), pd.Series.map, (s, g), {"na_action": "ignore" if skip else None})


def _oracle_polars(udf: WasmUdf, s: Any, args: tuple, kwargs: dict, skip: bool = True) -> Any:
    import polars as pl

    g = (lambda x: udf.python_fn(x, *args, **kwargs))
    with _fallback_scope():
        return _errors().run_body(_open_run(udf), pl.Series.map_elements, (s, g),
                                  {"skip_nulls": skip, "return_dtype": _pl_dtype_of(udf)})


def _scalar_batch_bind(udf: WasmUdf, data: Any, args: tuple, kwargs: dict) -> tuple[NormalizedColumn, list]:
    """E2.2b N2, the BIND step (e2build2 M-G): the scalar call as the batch ABI's inputs -- the first argument a
    one-row wire column of its EXACT lane, the others the batch constants (the batch entries' own binder) -- decided
    BEFORE anything executes. A Python `int` outside int64 (CPython's `int` is unbounded, `Objects/longobject.c`;
    the int64 lane is `PyLong_AsLongLongAndOverflow`'s domain) cannot be bound: the call is not representable in the
    module's ABI, which is a property of the ROUTE, not of observed data. It is raised as a COMPILE-phase refusal
    (`binding-not-modelled`, naming the parameter and the lane), so THE authority routes it: CPython's exact result
    with a warning by default, `WasmEngineRefusal` under `fallback="raise"`, never a silent Python run."""
    import struct as _struct

    from ..runtime import status as _status

    fault = _status._fault()

    def unbound(nm: str, v: Any, what: str) -> BaseException:
        # (e2build3 M-J: the value's text is THE bounded diagnostic, never an unbounded decimal conversion; the mutant
        # `scalar_bind_int_decimal` restores the pre-fix `{v}`)
        vt = str(v) if fault == "scalar_bind_int_decimal" else A.int_text(v)
        if fault == "scalar_bind_data_refusal":  # mutant (the pre-fix route): a DATA refusal in both modes
            return _refuse(f"engine=wasm: `{udf.name}`: the {what} {vt} does not fit int64", "argument-not-exact")
        e = _refuse(f"engine=wasm: `{udf.name}`: the scalar call cannot be bound to the module's batch ABI: the {what} "
                    f"`{nm}` = {vt} does not fit its int64 lane (a scalar call of a batch-only kernel crosses as a "
                    "one-row batch; an int beyond int64 is not supported yet)", "binding-not-modelled", parameter=nm)
        e.route = "scalar-batch-abi"  # type: ignore[attr-defined] -- the routing key (the scalar route's boundary)
        return e

    first = _first_param(udf) or "x"
    t = type(data)
    if t is bool:
        tag, buf = L.BOOL, bytes([1 if data else 0])
    elif t is int:
        if not -2**63 <= data < 2**63:
            raise unbound(first, data, "argument")
        tag, buf = L.INT64, _struct.pack("<q", data)
    else:
        tag, buf = L.FLOAT64, _struct.pack("<d", data)
    unbound_constant = None
    caught = None
    try:
        slots, _ = _constants(udf, args, kwargs)
    except BaseException as e:
        caught = e  # (decided after the handler: the exception may be the user's own)
    if caught is not None:
        e, caught = caught, None
        try:
            if getattr(e, "reason", None) != "argument-not-exact" or getattr(e, "parameter", None) is None:
                with _AS_CAUGHT:
                    _RETHROW(e)
            unbound_constant = e.parameter
        finally:
            e = None
    if unbound_constant is not None:  # (after the handler: nothing runs inside it)
        raise unbound(unbound_constant, _bound_argument(udf, args, kwargs, unbound_constant), "constant")
    col = NormalizedColumn(first, tag, L.NONE_POSSIBLE, 1, 0, buf, None, source_dtype="python")
    return col, slots


def _bound_argument(udf: WasmUdf, args: tuple, kwargs: dict, nm: str) -> Any:
    import inspect

    b = inspect.signature(udf.python_fn).bind(None, *args, **kwargs)
    b.apply_defaults()
    return b.arguments[nm]


# e2build3 M-K: the engine's value-domain refusals (`runtime.status.REFUSAL_REASONS`): the kernel refused to compute
# a value CPython returns (`long_add` ... grow, `long_true_divide` is exact, `float_pow` returns a complex)
SCALAR_RESULT_DOMAIN = frozenset({"output-int64-overflow", "int-truediv-inexact", "complex-result"})


def _scalar_as_batch(udf: WasmUdf, k: _Kernel, col: NormalizedColumn, slots: list, args: tuple,
                     kwargs: dict) -> Any:
    """E2.2b N2 (rev. 4): `udf.scalar` of a legitimately batch-only module (`-> T | None`, `-> str`), executed by the
    engine on the inputs `_scalar_batch_bind` built, through `run_batch` -- the path every batch entry takes, its
    exception replay (D-M3-3: CPython's own exception object for the row) included. Row 0 of the result is decoded to
    the Python object CPython returns: `None` for an absent row, a strictly decoded `str` (THE decoder, `utf8_rows`:
    no NumPy), an exact `int` / `float` / `bool`. A value-domain refusal of that path (an int64 overflow of the
    result, e2build3 M-K) is the call's route not representing it: raised keyed for `_scalar` to route."""
    import struct as _struct

    from ..runtime import status as _status
    from ._assemble import _str_objects, utf8_rows

    # a DATA step never falls back (`offer_fallback`'s rule): CPython's own exception for the row (the `rerun`
    # replay) and every other refusal propagate, in both fallback modes. e2build3 M-K: the engine's VALUE-DOMAIN
    # refusals (`SCALAR_RESULT_DOMAIN`: the kernel refused to compute a value CPython returns -- an int beyond the int64
    # lane, an inexact int quotient, a complex power) are, for a SCALAR call, the call not being representable in the
    # module's batch ABI: no column was observed, so it is a property of the route, keyed as the unbound argument
    # (`binding-not-modelled`, route `scalar-batch-abi`) and raised AFTER the handler (no `__context__`); `_scalar`
    # offers it to THE authority (CPython's result by default, `WasmEngineRefusal` under `fallback="raise"`).
    domain = None
    caught = None
    try:
        res = run_batch(k.server, k.batch, [col], slots, fuel_per_row=udf.fuel,
                        rerun=_rerun(_raw_call(udf, args, kwargs), col))
    except BaseException as e:
        caught = e  # (decided after the handler: the exception may be the user's own)
    if caught is not None:
        e, caught = caught, None
        try:
            # #585 r5: a kernel-decoded exception (the host registry, no user attribute hook runs) is raised as is,
            # BEFORE any attribute of it is read (a user class's `__getattribute__` must not run where CPython runs none)
            if _status.err_code_of(e) is not None:
                with _AS_CAUGHT:
                    _RETHROW(e)
            reason = getattr(e, "reason", None)
            if reason not in SCALAR_RESULT_DOMAIN or _status._fault() == "scalar_result_data_refusal":
                with _AS_CAUGHT:  # (mutant: the pre-fix DATA refusal)
                    _RETHROW(e)
            domain = reason
        finally:
            e = None
    if domain is not None:
        r = _refuse(f"engine=wasm: `{udf.name}`: the scalar call cannot be represented in the module's batch ABI: "
                    f"its result is outside the engine's value domain ({domain}: {_status._REFUSAL_TEXT[domain]})",
                    "binding-not-modelled", parameter="return")
        r.route = "scalar-batch-abi"  # type: ignore[attr-defined]
        r.domain_reason = domain  # type: ignore[attr-defined]
        raise r
    if res.type_tag == L.UTF8:
        if _status._fault() == "scalar_str_decode_numpy":  # mutant (the pre-fix decode): through the array adapter
            return _str_objects(res)[0]
        return next(utf8_rows(res))
    if res.validity is not None and not (res.validity[0] & 1):
        return None
    if res.type_tag == L.INT64:
        return _struct.unpack_from("<q", res.data, 0)[0]
    if res.type_tag == L.FLOAT64:
        return _struct.unpack_from("<d", res.data, 0)[0]
    if res.type_tag == L.BOOL:
        return bool(res.data[0] & 1)
    raise _errors().WasmInternalError(f"{udf.name}: a one-row batch result of type tag {res.type_tag} has no "
                                      "scalar decoding (refused, never guessed)")


def _oracle_polars_rows(udf: WasmUdf, s: Any, args: tuple, kwargs: dict, skip: bool = True) -> Any:
    """The polars ROW entry's oracle: the plain call, `pl.Series.map_elements(s, f, skip_nulls=...)` with NO
    `return_dtype`, so the result dtype is polars' own inference over the values `f` returned (polars-python
    `series/map.rs::map_elements` -> `Series::from_any_values(strict)`: the first non-null value's dtype, `Null` when
    there is none, polars' `ComputeError` for an all-null / empty input) whatever `f`'s annotation says. With no
    constants polars is handed a FRESH `functools.partial(f)`: C-level, so a row costs no Python frame beyond the
    function's own (the plain call has none either), and not the user's object itself (as `_oracle_series`)."""
    import polars as pl

    if not args and not kwargs and _st()._fault() != "polars_rows_oracle_lambda":  # (mutant: a frame per row)
        g = functools.partial(udf.python_fn)
    else:
        g = (lambda x: udf.python_fn(x, *args, **kwargs))
    with _fallback_scope():
        if _st()._fault() == "polars_rows_dtype_annotated":  # (mutant: round 1's oracle, the annotation's dtype)
            return _errors().run_body(_open_run(udf), pl.Series.map_elements, (s, g),
                                      {"skip_nulls": skip, "return_dtype": _pl_dtype_of(udf)})
        return _errors().run_body(_open_run(udf), pl.Series.map_elements, (s, g), {"skip_nulls": skip})


def _replay_scalar(udf: WasmUdf, raised: BaseException, data: Any, args: tuple) -> BaseException:
    """CPython's own exception for a `udf.scalar` call whose kernel raised `raised`: the RAW function run once on the
    same values. A CPython run that does not raise that class is a divergence (`WasmInternalError`, never a value)."""
    code = _st().err_code_of(raised)
    want = type(raised)
    got = None
    try:
        with _fallback_scope():
            _errors().run_body(_open_run(udf), _oracle_fn(udf), (data, *args), {}, True)
    except BaseException as e:  # noqa: BLE001 -- the oracle's own exception IS the answer
        got = e  # judged after the handler (no call inside it)
    if got is not None and isinstance(got, want):
        # #585 r5: the host's metadata, never through the user's object (`status.host_annotate`: a builtin class gets
        # `.wasm_err_code` and the note; a user class's instance is recorded by identity, untouched)
        _st().host_annotate(got, code, f"raised inside the engine kernel `{udf.name}` (udf.scalar; pip lane: CPython's "
                            "own message)")
        return got
    return _errors().WasmInternalError(
        f"{udf.name}: the kernel raised {type(raised).__name__} where CPython's own run of the UDF on the same values "
        "does not raise it -- a divergence, refused (never a value)")


def _oracle_scalar(udf: WasmUdf, data: Any, args: tuple, kwargs: dict, skip: bool = False) -> Any:
    return _errors().run_body(_open_run(udf), udf.python_fn, (data, *args), kwargs)


def _oracle_series_map(udf: WasmUdf, call: _PandasCall) -> Any:
    """The user's `s.map(func, na_action=..., engine=wasm, **kwargs)` replayed on engine="python" (r3 B1-B3):
    pandas' own `Series.map` code (never a subclass override), the user's OWN `func` object (a `WasmUdf` / `@wasm`
    function too: pandas' python path calls it), the recovered `na_action` and `kwargs`. pandas' engine branch then
    `__finalize__`s it again (idempotent)."""
    return call.replay(udf)


def _oracle_engine_apply(udf: WasmUdf, call: _PandasCall) -> Any:
    """The user's `DataFrame.apply(..., engine=wasm)` call replayed on engine="python" (r3 B1-B3): pandas' own
    `DataFrame.apply` code, the calling frame, the user's OWN `func` object, `axis`, `raw`, `result_type` (None:
    pandas refuses any other with a custom engine), `args`, `by_row`, `engine_kwargs`, `kwargs`. pandas' engine branch
    returns a non-raw result unchanged; a raw one it RE-WRAPS by the frame's axes, which is exact only when the result
    already carries exactly those axes -- otherwise the call is refused (fail closed), never re-labelled."""
    out = call.replay(udf)
    if call.fn is not None and call.kw.get("raw"):
        _raw_rewrap_check(call, out)
    return out


def _raw_rewrap_check(call: _PandasCall, out: Any) -> None:
    """pandas' raw=True engine branch builds `DataFrame(result, index=self.index, columns=self.columns)` (2-D) or
    `Series(result, index=agg_axis)` (1-D) from what the engine returns: an identity only when `result`'s axes are
    IDENTICAL (labels, dtype, names) to those."""
    frame = call.obj
    axis = frame._get_axis_number(call.kw["axis"])
    agg = frame._get_agg_axis(axis)
    ok = (out.index.identical(frame.index) and out.columns.identical(frame.columns) if out.ndim == 2
          else out.index.identical(agg))
    if not ok:
        e = _refuse("engine=wasm: DataFrame.apply(raw=True) hands the UDF ndarray rows / columns, which the compiled "
                    "subset does not model; drop raw=True", "apply-raw")
        _ran_on_cpython(None)  # (the body ran, and its answer is refused)
        _not_exact(e, "engine=\"python\"'s raw=True result does not carry the frame's own axes, and pandas' engine "
                      "protocol re-labels whatever the engine returns by them")
        raise e


# THE fallback table (R-A1-5 r17, spine plan 3.4 / 4.2; r2 B1): per entry, engine="python"'s answer to the USER'S
# call -- on pandas' engine entries (`Series.map`, `engine.apply`) that call itself replayed on pandas' python path;
# on the wrapper entries the D-14 vectorize oracle -- every non-`data` argument carried. `entry-unregistered` has no
# row: it is re-raised (no oracle).
FALLBACK_ORACLE: dict = {
    "Series.map": _oracle_series_map,
    "udf.series": _oracle_series,
    "udf.polars": _oracle_polars,
    POLARS_ROWS_ENTRY: _oracle_polars_rows,  # the plain call: polars infers the result dtype
    APPLY_ENTRY: _oracle_engine_apply,
    FRAME_ENTRY: _oracle_apply_rows,
    "udf.scalar": _oracle_scalar,
}


def _int_field_as_float64(col: NormalizedColumn, key: Any) -> NormalizedColumn:
    """The float64 wire column of a NumPy int column under C = float64 (OQ1 (a)): NumPy's own int -> float64 cast of
    the stored values (the cast pandas' row construction performs). A masked / missing int never reaches here (D-1
    admits only NumPy int classes under float64, which hold no missing value)."""
    import numpy as np

    if col.null_count or col.source_dtype not in _NP_INT_DTYPES:
        raise _errors().WasmInternalError(f"field {key!r}: an int field under the row dtype float64 must be a NumPy "
                                          f"int column without missing values (got {col.source_dtype!r}, "
                                          f"{col.null_count} missing)")
    ints = np.frombuffer(col.data, dtype=np.dtype(col.source_dtype).newbyteorder("<"), count=col.length)
    if _st()._fault() == "d1_int_under_float_int_lane":
        return col  # the paired control: the kernel reads the int column as ints (not the row pandas builds)
    vals = ints.astype(np.float64)
    return NormalizedColumn(col.name, L.FLOAT64, col.missing_kind, col.length, 0, vals.astype("<f8").tobytes(),
                            None, source_dtype=col.source_dtype, extra=dict(col.extra, int_as_float=True))


_NP_INT_DTYPES = frozenset({"int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64"})


def _fingerprint(C: Any, cols: list, lanes: list) -> str:
    """R-A1-10's input-schema fingerprint of a K2 call: the kind, the common row dtype (with its storage), per
    projected column in order its wire type tag (a DICT's value tag beside it), missing kind and lane, the output
    target."""
    parts = ["K2", A.row_dtype_key(C)]
    for c, lane in zip(cols, lanes):
        vt = c.dictionary.type_tag if c.type_tag == L.DICT and c.dictionary is not None else c.type_tag
        parts.append(f"{c.type_tag}/{vt}/{c.missing_kind}/{lane}")
    parts.append("pandas")
    return "|".join(parts)


def apply_rows(udf: WasmUdf, df: Any, args: tuple, kwargs: dict, call: "_PandasCall | None" = None) -> Any:
    """The K2 adapter's fallback dispatch (r2 B1, r3): on pandas' ENGINE entry (`call`, the user's own
    `DataFrame.apply` call) the fallback REPLAYS that call on engine="python" (`FALLBACK_ORACLE[APPLY_ENTRY]`: pandas'
    own code, ufunc / str dispatch, result constructor and `__finalize__`, the user's own `func`) -- and when that
    call cannot be recovered exactly (`call.why`) the compile refusal stands; at the wrapper (`wasm(g)(df)`, no
    `call`) it is the D-14 vectorize oracle `DataFrame.apply(df, lambda r: g(r, *args, **kwargs), axis=1)`
    (`FALLBACK_ORACLE[FRAME_ENTRY]`)."""
    import pandas as pd

    inexact = None if call is None else call.why
    # relprep3 (RCA_relprep3.md M1): the version gate is asked straight-line, before the `try` (never by raising
    # `_FallBack` from inside `_apply_rows`): a routed version creates NO exception on this entry
    if not _route_version(udf, FRAME_ENTRY, pd, inexact):
        try:
            return _apply_rows(udf, df, args, kwargs, inexact)
        except _FallBack:
            pass  # nanprop r10 (RCA R10 M10-2): the oracle runs AFTER the handler: no `__context__`
    if call is not None:
        return FALLBACK_ORACLE[APPLY_ENTRY](udf, call)
    return FALLBACK_ORACLE[FRAME_ENTRY](udf, df, args, kwargs)


def _apply_rows(udf: WasmUdf, df: Any, args: tuple, kwargs: dict, inexact: str | None = None,
                empty: Any = None) -> Any:
    """Spine M4: THE K2 adapter -- `df.apply(f, axis=1, engine=wasm)` and `wasm(g)(df)` (entry `engine.apply.rows`).

    projection (the compiler, D-M4-2) -> `read_frame` (N-4 labels, D-1 over the WHOLE frame, each projected column
    admitted and R-A2-3a-scanned once) -> the field lanes (D-M4-3) and the R-A2-5c reports -> the constants (E-A
    exact) -> the kernel (compile on first call keyed by the schema fingerprint, or the engine artifact) -> the
    row-bound check (the module's fields are the fields read) -> ONE `run_batch` crossing per chunk -> pandas' own
    apply(axis=1) result constructor (D-M4-5). A compile refusal (by default; not under `fallback="raise"`) computes
    the oracle with a warning (on the engine entry pandas' own engine="python" path; at the wrapper the FALLBACK_ORACLE row: the same
    computation: `df.apply(lambda r: f(r, *args, **kwargs), axis=1)` on the RAW function, which is pandas' own
    engine="python" path); a data refusal always raises. The version gate is the dispatcher's (`apply_rows`).
    `empty`: the caller's table has no rows and `df` is a row that stands for it (`_empty_rows`)."""
    import pandas as pd

    D = _errors()
    if len(df) == 0:
        if udf.fallback == "raise":
            return _empty_rows(udf, df, args, kwargs, inexact)
        # (pandas answers an empty axis before it calls the engine; the wrapper's 0-row call is pandas' own path too:
        # it may run the function once on an empty row, to learn the result's shape)
        oracle = _row_oracle(udf, args, kwargs)
        run = _open_run(udf)

        def probe(r: Any) -> Any:
            return D.run_body(run, oracle, (r,), {}, True)

        with _fallback_scope():
            return pd.DataFrame.apply(df, probe, axis=1)
    t0 = time.perf_counter_ns()
    rec = udf._current()  # ONE observation of the function for this call (`_kernel_validity`)
    caught = None
    try:
        name, source = udf._unit(rec)
        fields, nconst = project_kernel(name, source)
    except D.WasmEngineRefusal as e:
        caught = e  # (decided after the handler: the exception may be the user's own)
    if caught is not None:
        e, caught = caught, None
        try:
            if offer_fallback(udf, e, FRAME_ENTRY, COMPILE, inexact=inexact):
                raise _FallBack() from e
            with _AS_CAUGHT:
                _RETHROW(e)
        finally:
            e = None
    from . import _pandas_reader as R

    _status = _st()

    late = _status._fault() == "constants_after_read"  # (mutant: the frame read first)
    if not late:  # no row decides the arguments' refusals
        slots, clanes = _data_step(udf, FRAME_ENTRY, lambda: _constants(udf, args, kwargs, rec), inexact)
    C, raw_cols = _data_step(udf, FRAME_ENTRY, lambda: R.read_frame(df, list(fields)), inexact)
    caught = None
    try:
        _numpy_error_state_check(udf, C)
    except D.WasmEngineRefusal as e:
        caught = e  # (decided after the handler: the exception may be the user's own)
    if caught is not None:
        e, caught = caught, None
        try:
            if offer_fallback(udf, e, FRAME_ENTRY, COMPILE, inexact=inexact):
                raise _FallBack() from e
            with _AS_CAUGHT:
                _RETHROW(e)
        finally:
            e = None
    if late:
        slots, clanes = _data_step(udf, FRAME_ENTRY, lambda: _constants(udf, args, kwargs, rec), inexact)
    cols, lanes = [], []

    for key, col in zip(fields, raw_cols):
        c2, lane = _data_step(udf, FRAME_ENTRY, lambda: field_lane(col, C, key), inexact)
        if _status._fault() == "nan_to_null" and c2.type_tag == L.FLOAT64 and c2.null_count == 0:
            # mutant (C-2, 3b): the lossy capsule's NaN -> null, observed as None
            import numpy as np

            nanmask = np.isnan(np.frombuffer(c2.data, dtype="<f8"))
            if nanmask.any():
                c2 = NormalizedColumn(c2.name, c2.type_tag, L.AS_NONE, c2.length, int(nanmask.sum()), c2.data,
                                      mask_to_validity(nanmask), source_dtype=c2.source_dtype)
                lane = "float | None"
        cols.append(c2)
        lanes.append(lane)
    if len(clanes) != nconst:  # pragma: no cover - _constants binds the same signature the compiler counted
        raise D.WasmInternalError(f"`{name}`: {len(clanes)} constants bound, the projection counts {nconst}")
    from ..runtime import abi as _abi

    params = [_abi.row_field_spelling(k, ln) for k, ln in zip(fields, lanes)] + clanes
    reports = []
    for key in fields:
        s = df[key]
        rep = A.field_report(A.FRAME_APPLY, A.row_dtype_key(C), A.column_key(s), bool(s.isna().any()))
        if rep.report:
            reports.append((key, rep))
    udf.last_field_reports = reports
    t1 = time.perf_counter_ns()
    caught = None
    try:
        k = udf.kernel_k2(params, _fingerprint(C, cols, lanes), rec=rec)
    except D.WasmEngineRefusal as e:
        caught = e  # (decided after the handler: the exception may be the user's own)
    if caught is not None:
        e, caught = caught, None
        try:
            if offer_fallback(udf, e, FRAME_ENTRY, COMPILE, inexact=inexact):
                raise _FallBack() from e
            with _AS_CAUGHT:
                _RETHROW(e)
        finally:
            e = None
    if empty is not None:
        from ._assemble import arrow_source, pandas_rows

        out = _no_rows_of(k, lambda res: pandas_rows(res, df.index, src=arrow_source(cols))).set_axis(empty.index)
        return out.__finalize__(empty, method="apply")
    index = df.index
    stats = BatchStats()
    res = _data_step(udf, FRAME_ENTRY, lambda: run_batch(
        k.server, k.batch, cols, slots, n_rows=len(df), fuel_per_row=udf.fuel, label_of=lambda i: index[i],
        rerun=_rerun_row(udf, df, args, kwargs, reports), given=_returned_given_row(udf, df, args, kwargs, fields),
        stats=stats), inexact)
    from ._assemble import arrow_source, pandas_rows

    src = arrow_source(cols)
    cols = raw_cols = col = c2 = None  # the assembler needs only the result (as in `map_series`)
    t2 = time.perf_counter_ns()
    out = pandas_rows(res, index, src=src)
    try:
        out = out.__finalize__(df, method="apply")  # the oracle's DataFrame.apply finalizes its result (attrs)
    except Exception:  # noqa: BLE001 -- metadata only
        pass
    _record(udf, stats, read_ns=t1 - t0, kernel_ns=t2 - t1, assemble_ns=time.perf_counter_ns() - t2)
    return out


# NumPy's default floating-point error handling (`numpy/_core/_ufunc_config.py`: `seterr` defaults)
_NP_DEFAULT_ERRSTATE = {"divide": "warn", "over": "warn", "under": "ignore", "invalid": "warn"}
_NP_ROW_DTYPES = frozenset({"int64", "float64", "Int64", "Float64"})


def _numpy_error_state_check(udf: WasmUdf, C: Any) -> None:
    """Under a numeric common row dtype pandas hands a row kernel NumPy scalars, whose arithmetic consults NumPy's
    floating-point error state (`np.seterr` / `np.errstate`: `numpy/_core/src/umath/extobj.c` -> the scalar math's
    `PyUFunc_GiveFloatingpointErrors`), which can make an underflow, overflow, division or invalid operation RAISE
    (`FloatingPointError`) or call a handler. The kernel does not read that state, so a call made under any
    non-default state is a compile refusal (`binding-not-modelled`): by default CPython runs it."""
    if str(C) not in _NP_ROW_DTYPES or _st()._fault() == "np_errstate_unchecked":
        return
    import numpy as np

    state = np.geterr()
    if {k: state.get(k) for k in _NP_DEFAULT_ERRSTATE} != _NP_DEFAULT_ERRSTATE:
        raise _refuse(f"engine=wasm: `{udf.name}`: NumPy's floating-point error state is {state} (not NumPy's default "
                      f"{_NP_DEFAULT_ERRSTATE}); under the row dtype {C} the row's fields are NumPy scalars, whose "
                      "arithmetic follows that state, which the kernel does not model", "binding-not-modelled")


def _rerun_row(udf: WasmUdf, df: Any, args: tuple, kwargs: dict, reports: list) -> Callable:
    """D-M4-4 (the D-M3-3 form on a row): CPython's own exception for the failing row -- the RAW UDF run by pandas'
    base `DataFrame.apply(axis=1)` over the failing row as a one-row frame of the SAME frame (every column, so the
    row dtype is the frame's). The object handed to the UDF is then the one pandas' own `engine="python"` path hands
    it (`FrameColumnApply.series_generator`: NumPy scalars under a numeric row dtype, Python objects under `object`),
    so an exception whose message depends on the operand's type (`math.log` of an `int` vs a `numpy.int64`:
    `mathmodule.c` `loghelper` vs `math_1`) is CPython's for that row. A field the R-A2-5c table does not prove
    exact adds ONE note."""
    oracle = _row_oracle(udf, args, kwargs)
    fn = _oracle_fn(udf)

    def rerun(row: int, etype: type) -> BaseException | None:
        import pandas as pd

        one = df.iloc[[row]]
        got = None
        try:
            with _fallback_scope():
                _errors().run_body(_open_run(udf), pd.DataFrame.apply, (one, oracle), {"axis": 1}, True)
        except BaseException as e:  # noqa: BLE001 -- the oracle's own exception IS the answer
            got = e
        note = (" (the message is pandas' own engine=\"python\" run of this row, which hands the UDF the "
                "row's own objects)")
        if not isinstance(got, etype):
            # pandas' run does not raise the kernel's exception: NumPy's operation on the row's scalars does not raise
            # where Python's does (a float `/` by zero: D-1). The kernel computes Python's operation, so the answer
            # is CPython's own run on the row's Python values (`Series.tolist`), as a stand-in row.
            stand_in = pd.Series(one.iloc[0].tolist(), index=pd.Index(list(one.columns), dtype=object), dtype=object)
            got = None
            try:
                with _fallback_scope():
                    _errors().run_body(_open_run(udf), fn, (stand_in, *args), kwargs, True)
            except BaseException as e:  # noqa: BLE001
                got = e
            if not isinstance(got, etype):
                return None
            note = (" (pandas' engine=\"python\" hands the UDF NumPy scalars, whose operation does not raise "
                    "here; this is CPython's own run on the row's Python values)")
            if hasattr(got, "add_note"):
                got.add_note(note.strip(" ()"))
            return got
        if reports and hasattr(got, "add_note"):
            got.add_note("; ".join(f"row field {k!r}: {rep.note}" for k, rep in reports) + note)
        return got

    return rerun


def _granularity_note(udf: Any) -> None:
    """R-A1-6 (advisory): ONE `WasmGranularityWarning` per function per process when a scalar call arrives from
    inside a pinned pandas / polars per-element dispatch loop. Never changes a value or an admission decision; every
    exception inside is swallowed (`granularity.warn_once`)."""
    _gr = _MODS.get("granularity")
    if _gr is None:
        from .. import granularity as _gr

        _MODS["granularity"] = _gr
    _gr.warn_once(udf, getattr(udf, "name", None) or getattr(udf, "__name__", "?"))


if hasattr(os, "register_at_fork"):  # (POSIX; nothing forks the engine's state elsewhere)
    os.register_at_fork(after_in_child=_after_fork_in_child)
