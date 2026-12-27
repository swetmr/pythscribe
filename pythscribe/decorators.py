"""`@wasm` -- the runtime path with the load-bearing no-op Python fallback (plan §5) and,
since M1.5, the in-process SERVER path.

What the decorator does at import time, in order:

1. STATIC CHECK (`_static.locate`): the decoration must be a literal, unconditional,
   top-level `@wasm` bound to pythscribe's decorator. Anything else raises
   StaticDecorationError. This is the gate that prevents a silently-unrouted function.
   If the module's SOURCE is unavailable (sourceless deployment) there is nothing to
   check or build: the function falls back to plain Python with a logged warning
   (status 'unreadable-source') -- a deployed app must not die at import.
2. ARTIFACT LOOKUP (`artifacts.resolve`): a pre-built bundle beside the source whose
   manifest verifies against the CURRENT kernel source. Absent -> fallback, silently.
   Present-but-unusable -> fallback + logged warning. Explicit `artifact=` that is
   unusable -> ArtifactNotFoundError (never a silent no-op).
3. MODE RESOLUTION (`resolve_mode`, ONE authority, coerced ONCE here): which of the three
   modes this process runs the kernel in --
     server   = the artifact's `.wasm` in-process under wasmtime (`pythscribe.runtime`);
                a direct Python call runs WASM; adapters may still send it to the browser
     browser  = artifact bound, but the server path is unavailable here (wasmtime not
                installed / signature outside the FFI grammar): a direct call runs the
                Python body; the Gradio adapter runs the compiled kernel in the tab
     fallback = no usable artifact (or PYTHSCRIBE_MODE=fallback / artifacts disabled):
                plain Python everywhere
   Default `auto` picks the first available in that order. An EXPLICIT request
   (`PYTHSCRIBE_MODE=server|browser|fallback` or `@wasm(mode=...)`) that cannot be honoured
   raises ModeError at import -- a mode is never silently mis-selected; `binding.mode` and
   `binding.mode_reason` say what was chosen and why.
4. WRAP: return a wrapper that runs the server path or the plain Python function per the
   resolved mode. Nothing is compiled at IMPORT, ever (plan §6). But the FIRST CALL of an
   `auto`-mode kernel with no pre-built artifact triggers COMPILE-ON-FIRST-CALL
   (`WasmBinding.ensure_compiled`): the statically-checked source is compiled via the pyths
   compiler into a per-user, source-hash-keyed cache and the server path is bound -- so `@wasm`
   works with no explicit `python -m pythscribe.build` step. It is the SAME artifact/ABI the
   explicit build produces; only WHEN it is produced differs. Any failure (no compiler, not
   WASM-eligible, wasmtime missing, cache unusable) leaves the plain-Python fallback in place,
   never raising. Opt out with PYTHSCRIBE_NO_JIT=1 (prebuilt-only / no runtime compiler);
   override the cache location with PYTHSCRIBE_CACHE.
5. FALLBACK DIAGNOSTIC (A.7a I6, UD-6/UD-8): every fallback branch sets the ONE reason field
   `fallback_reason` (an A.14 name). An unintended fallback logs ONE WARNING per (source sha256,
   reason) per process naming the kernel and the code; the explicit opt-outs log INFO. `mode="server"`
   (or PYTHSCRIBE_MODE=server) is the documented STRICT switch: the fallback becomes `ModeError`.

Path markers (behaviour parity must never mask WHICH path executed): `python_calls` counts
(under a lock) how often the PYTHON BODY ran -- unchanged from M0/M1 -- and `server_calls`
how often the in-process WASM ran. The server path preserves the Python semantics of
in-place list mutation: every list parameter the kernel assigns into is read back from
WASM memory into the caller's list (`runtime.mutated_list_params`, static).

FFI note (plan §7 watch item): the browser adapter crosses exactly one return type, `float`
(as its IEEE-754 bit pattern). The server path returns int/float/bool/None exactly (an i64
that overflowed inside the kernel is REFUSED with OverflowError, never wrapped or re-run).
"""
from __future__ import annotations

import ast
import builtins
import functools
import inspect
import logging
import os
import shutil
import sys
import tempfile
import threading
import weakref
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import _binding_proof as _bp
from ._exc_text import exc_str as _exc_str
from . import _kernel_validity as _kv
from . import granularity as _granularity
from ._pin import COMPILER_VERSION
from ._static import Located, SourceUnavailable, StaticDecorationError, locate, positional_only_signature, signature_texts
from .artifacts import MANIFEST_NAME, ArtifactError, ArtifactInfo, ArtifactNotFoundError, resolve, verify

__all__ = ["wasm", "binding_of", "WasmBinding", "observe_records", "last_record", "FALLBACK_REASONS", "FALLBACK_OPT_OUT_REASONS", "StaticDecorationError", "ModeError", "MODES", "MODE_ENV", "FUEL_ENV", "NO_JIT_ENV"]

log = logging.getLogger("pythscribe")

MODES = ("server", "browser", "fallback")
MODE_ENV = "PYTHSCRIBE_MODE"
FUEL_ENV = "PYTHSCRIBE_FUEL"
NO_JIT_ENV = "PYTHSCRIBE_NO_JIT"  # opt out of compile-on-first-call (prebuilt-only / no runtime compiler)


class ModeError(RuntimeError):
    """An explicitly requested `@wasm` mode cannot be honoured in this process."""


# --------------------------------------------------------------------------------------------------
# A.14 (spine requirements §A3.6.5, plan 2.6): refusals are evidence events. `WasmEngineRefusal` is
# defined ONCE, here, beside `ModeError` (N-8; the full-Unicode spec's `SemanticsRefusal` subclasses
# it). Every refusal is built by the ONE factory `_refusal`, which sets `reason` / `reason_id` /
# `column` / `parameter` / `row` / `index_label` as ATTRIBUTES (never through a base `__init__`,
# A-S5c) and is the one emission point of the in-process event + counters. A direct
# `raise WasmEngineRefusal(` / `WasmOutputOverflow(` outside the factory is refused by a lint
# (tests/pythscribe/data_engine/test_refusal_factory.py).
# --------------------------------------------------------------------------------------------------
class WasmEngineRefusal(TypeError):
    """`engine=wasm` / `wasm(f)` cannot compile or admit this UDF, column, argument or construct."""


class WasmOutputOverflow(OverflowError):
    """A kernel result does not fit its output column (B1: refused, never wrapped)."""


class WasmInternalError(RuntimeError):
    """The engine boundary saw a state no correct kernel produces (a structural OutRecord check, a status /
    return-value disagreement, or a kernel that raised where CPython does not): loud, never a value."""


class DataEngineVersionError(RuntimeError):
    """The installed pandas / polars is outside the versions the engine's observation is pinned on (R-A1-8)."""


class WasmEngineFallbackWarning(UserWarning):
    """`engine=wasm` ran the CPython oracle because the kernel could not be compiled or admitted (plan §9: the
    default, `fallback="python"`; `fallback="raise"` refuses instead). Names the function, the entry and the reason."""


class WasmGranularityWarning(UserWarning):
    """R-A1-6 (advisory, spine M4): a `@wasm` function / `WasmUdf` is called once per row from inside a pandas /
    polars per-element loop -- the slowest configuration; batch it (`engine=wasm`, `map_batches(wasm(f))`)."""


# The closed set of stable refusal reason NAMES (§A3.6.5). An unlisted reason is a programming error
# (fail closed: no free-text reason ever reaches an evidence record).
REFUSAL_REASON_NAMES = frozenset({
    # admission (R-A2-3, D-1, D-3, D-5, D-8, N-4, R-A2-5b)
    "object-dtype", "dtype-not-admitted", "arrow-dtype-not-admitted", "category-under-map",
    "timestamp-read", "object-mixed", "object-missing-mixed", "object-int-out-of-range",
    "row-dtype-not-admitted", "row-conversion-not-exact", "duplicate-column-label",
    "column-not-a-label", "multiindex-columns", "uint64-out-of-range", "dict-index-out-of-range",
    "binding-not-modelled",
    # boundary (N-7, R-A2-4)
    "invalid-utf8", "string-data-too-large",
    # bind (R-A2-3a)
    "column-element-not-exact",
    # the call boundary (R-A1-11) and the role (R-A1-1), compile (R-A1-9)
    "argument-not-exact", "whole-object-slot", "entry-unregistered", "param-types-mismatch",
    "batch-export-raw-args", "export-undeclared", "return-type-mismatch", "read-back-mismatch",
    "table-missing", "role-undetermined", "source-stale", "list-element-not-exact",
    # output (R-A2-8)
    "output-int64-overflow", "output-unrepresentable",
    # spine M3 (plans/PLAN_spine_M3.md): the engine kernel's in-kernel refusals (wire ids, D-M3-5) and the
    # engine compile refusals (host names: the engine compile unit, the op table, the import rule, the toolchain)
    "na-operation", "int-truediv-inexact", "kernel-not-compilable", "engine-op-not-admitted",
    "engine-import-not-admitted", "compiler-unavailable",
    # the engine kernel's in-kernel refusal of a float `**` whose CPython result is a complex number (wire id 1)
    "complex-result",
    # spine M4 (plans/PLAN_spine_M4.md D-M4-9): the K2 projection's compile refusals (N-4) and the
    # `DataFrame.apply(..., engine=wasm)` admission refusals (R-A1-4)
    "row-access-not-projected", "row-attribute-collision", "apply-axis-not-rows", "apply-raw",
    # the PyFlink entry (pythscribe/data/flink.py): a kind, an arity or a result it does not compile (host-only)
    "flink-kind-not-numeric", "flink-multi-column", "flink-result-missing",
    # the PySpark entry (pythscribe/data/spark.py): an input kind the engine does not read (host-only)
    "spark-kind-unsupported",
})

# A.7a I6 (UD-6/UD-8): the decorator role's compile/bind-level FALLBACK causes. A SEPARATE registry from
# the spine's closed refusal set above: these are not refusals (nothing is refused; the Python body runs),
# they carry no reason_id, and `_refusal` rejects them. They are the A.14 gap A.7a needs filled -- recorded
# against A.14 (the fallback-cause names it does not yet publish), never minted inside the refusal set.
# `WasmBinding.fallback_reason` (the ONE reason field) carries them; the WARNING / INFO line / resolution
# record read only that field. UD-8: the explicit opt-outs log at INFO (never the WARNING); their record
# still carries lane `python-fallback` and the code. Every other cause is UNINTENDED and warns once (UD-6).
FALLBACK_OPT_OUT_REASONS = frozenset({"opt-out-mode-fallback", "opt-out-mode-browser",
                                      "opt-out-artifacts-disabled", "opt-out-no-jit"})
FALLBACK_REASONS = frozenset({"no-artifact", "not-compilable", "toolchain-failure", "artifact-unusable",
                              "unreadable-source", "no-wasmtime", "signature-not-bindable",
                              "list-use-not-bindable", "abi-mismatch", "artifact-load-failed",
                              # #534 r1 S3: the CORE-MATH splice / publish gate refused the module
                              "crm-publish-gate-red"}) | FALLBACK_OPT_OUT_REASONS
assert not (FALLBACK_REASONS & REFUSAL_REASON_NAMES)  # two disjoint registries; a fallback is never a refusal
_UNNOTED = object()  # `WasmBinding._noted` before the first note (differs from every reason, None included)
_ABSENT = object()  # G-A1: a lowered name the module does not bind (`WasmBinding._shadow_state`)

_REFUSAL_LOCK = threading.Lock()
_REFUSAL_COUNTS: dict[str, int] = {}


def refusal_counts() -> dict[str, int]:
    """The process-wide per-reason refusal counter (A.14; a snapshot copy)."""
    with _REFUSAL_LOCK:
        return dict(_REFUSAL_COUNTS)


def reset_refusal_counts() -> None:
    with _REFUSAL_LOCK:
        _REFUSAL_COUNTS.clear()


def _reason_id(reason: str) -> int | None:
    """The id of `reason` in the ONE ABI registry (`runtime.status.REFUSAL_REASONS`, mirrored from
    `abi.rs`). Spine gap 1, DECIDED (user 2026-10-08, "Name is the code"; requirements §A3.6.5): a
    host refusal is identified by its NAME from the closed set `REFUSAL_REASON_NAMES`; the numeric id
    exists only for a reason that crosses the WASM wire, so a host-only reason gets `None`, never an
    invented number."""
    from .runtime.status import REFUSAL_REASONS

    for rid, name in REFUSAL_REASONS.items():
        if name == reason:
            return rid
    return None


def _refusal(cls: type, message: str, *, reason: str, column: Any = None, parameter: str | None = None,
             row: int | None = None, index_label: Any = None, counters: tuple = ()) -> BaseException:
    """THE refusal factory. Returns the exception (the caller writes `raise _refusal(...)`).

    `counters`: extra per-batch / per-UDF counters (dicts reason -> count) bumped beside the
    process-wide one."""
    if not (isinstance(cls, type) and issubclass(cls, (WasmEngineRefusal, WasmOutputOverflow))):
        raise TypeError(f"_refusal: {cls!r} is not a refusal class")
    if reason not in REFUSAL_REASON_NAMES:
        raise ValueError(f"_refusal: unregistered refusal reason {reason!r}")
    exc = cls(message)
    exc.reason = reason
    exc.reason_id = _reason_id(reason)
    exc.column = column
    exc.parameter = parameter
    exc.row = row
    exc.index_label = index_label
    exc.evidence = {"class": "deterministic", "reason": reason, "reason_id": exc.reason_id,
                    "column": None if column is None else str(column), "parameter": parameter, "row": row}
    with _REFUSAL_LOCK:
        _REFUSAL_COUNTS[reason] = _REFUSAL_COUNTS.get(reason, 0) + 1
    for c in counters:
        c[reason] = c.get(reason, 0) + 1
    return exc


# --------------------------------------------------------------------------------------------------
# Run records: how every call of a rule ended, on decorated kernels and on the data engine, counted by what ran
# (never by the mode asked for, nor by the absence of a warning). One row per (function, entry, how it ended, key).
# A decorated kernel's ordinary ends are not written per call: `WasmBinding` already counts a compiled call after it
# returned (`server_calls`) and a run of the body when it starts (`python_calls`, by key: `run_body`), and `run_records`
# reads those.
# Every other end is written by `_run_record`.
# --------------------------------------------------------------------------------------------------
CALL_ENDS = ("value", "raised", "refused", "fallback", "stopped", "engine error")
VERSION_KEYS = frozenset({"unsupported-pandas-version", "unsupported-polars-version", "unsupported-pyarrow-version"})
RUN_KEYS = REFUSAL_REASON_NAMES | FALLBACK_REASONS | VERSION_KEYS  # the closed lists a record's key comes from
DECORATOR_ENTRY = "decorator"
_RUNS: dict[tuple, list[int]] = {}  # (function, entry, ended, key) -> [calls, discarded attempts, diagnostic runs]
_RUNS_LOCK = threading.Lock()
_BINDINGS: dict[int, Any] = {}  # id -> the weak reference of every live binding
_RETIRED: deque = deque()  # the counts of collected bindings, not added to `_RUNS` yet (a finalizer takes no lock)


def _add_run(row: tuple, calls: int, discarded: int = 0, diagnostic: int = 0) -> None:
    """Under `_RUNS_LOCK`: add to one row, which must be a well-formed record."""
    n = _RUNS.get(row)
    if n is None:  # (a row that is there was checked when it was made)
        _, _, ended, key = row
        if ended not in CALL_ENDS:
            raise ValueError(f"run record: {ended!r} is not one of {CALL_ENDS}")
        if (key not in RUN_KEYS) if ended in ("refused", "fallback") else (key is not None):
            raise ValueError(f"run record: a call that ended {ended!r} cannot have the key {key!r}")
        n = _RUNS[row] = [0, 0, 0]
    n[0] += calls
    n[1] += discarded
    n[2] += diagnostic


def _run_record(function: str, entry: str, ended: str, key: str | None = None, *, discarded: int = 0,
                diagnostic: int = 0) -> None:
    """One call of `function` through `entry` ended `ended`. A refusal or a fallback without a key of the closed lists
    is rejected here, when the record is made."""
    row = (function, entry, ended, key)
    with _RUNS_LOCK:
        n = _RUNS.get(row)
        if n is None or discarded or diagnostic:
            _add_run(row, 1, discarded, diagnostic)
        else:
            n[0] += 1


def _fold_retired() -> None:
    """Under `_RUNS_LOCK`: add the counts collected bindings left behind."""
    while _RETIRED:
        for row, calls in _RETIRED.popleft():
            _add_run(row, calls)


def run_records(*, reset: bool = False) -> list[dict]:
    """How the calls of this process ended, most calls first: one row per (`function`, `entry`, `ended`, `key`) with
    `calls`, `discarded_attempts` (compiled runs thrown away because CPython then answered the call) and
    `diagnostic_runs` (runs of the Python body whose answer is not the call's: to learn CPython's exception, where a
    missing value came from, or the shape of an empty table's result). `ended` is one of `value` (the compiled code
    returned), `raised` (the compiled code raised the rule's exception), `refused`, `fallback` (the Python body
    answered), `stopped` (the call reached a limit of its sandbox) and `engine error` (the compiled code failed); only
    `refused` and `fallback` have a key. `reset=True` clears the records after reading them."""
    with _RUNS_LOCK:
        live = [b for b in (ref() for ref in list(_BINDINGS.values())) if b is not None]
        _fold_retired()  # (after `live` holds its bindings: one collected in between is counted in one place)
        total = {row: list(n) for row, n in _RUNS.items()}
        for b in live:
            for row, calls in b._take_ends(reset):
                total.setdefault(row, [0, 0, 0])[0] += calls
        if reset:
            _RUNS.clear()
    rows = [{"function": f, "entry": en, "ended": ended, "key": key, "calls": n[0], "discarded_attempts": n[1],
             "diagnostic_runs": n[2]} for (f, en, ended, key), n in total.items()]
    rows.sort(key=lambda d: (-d["calls"], d["function"], d["entry"], d["ended"], d["key"] or ""))
    return rows


def _runs_after_fork() -> None:
    """A `fork` child starts with no records: the counts it inherits are the parent's calls."""
    _RUNS_LOCK._at_fork_reinit()
    _RETIRED.clear()
    for ref in list(_BINDINGS.values()):
        b = ref()
        if b is not None:
            b._lock._at_fork_reinit()
            b._take_ends(True)
    _RUNS.clear()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_runs_after_fork)


def _ends_by_type() -> dict[type, tuple]:
    """The closed list: exception type -> how a call that raised it ended, and its key (`...`: the exception names it). A
    subclass ends as its nearest listed base. A type that is not here says nothing about the rule: no record."""
    from .runtime import RuntimeUnavailable, SandboxViolation, ServerFfiError, WasmRefused, WasmTrap
    from .runtime.abi import AbiMismatchError
    from .runtime.array_buffer import ArrayMarshalError, ArrayReadBackError

    ends = {
        WasmEngineRefusal: ("refused", ...), WasmOutputOverflow: ("refused", ...), DataEngineVersionError: ("refused", ...),
        WasmRefused: ("refused", ...),
        # a check that ended the call before the kernel ran
        ArrayMarshalError: ("refused", "argument-not-exact"),  # an array of another dtype, dimension or layout
        ServerFfiError: ("refused", "binding-not-modelled"),  # what the boundary cannot carry, such as an int past 64 bits
        AbiMismatchError: ("refused", "abi-mismatch"),
        RuntimeUnavailable: ("refused", "no-wasmtime"),
        # the compiled code failed, or the engine's own checks of what it returned
        WasmInternalError: ("engine error", None), WasmTrap: ("engine error", None), SandboxViolation: ("engine error", None),
        ArrayReadBackError: ("engine error", None),
    }
    normalize, wt = sys.modules.get("pythscribe.data._normalize"), sys.modules.get("wasmtime")
    if normalize is not None:  # a column whose buffers are not what their producer declares
        ends[normalize.LayoutError] = ("refused", "binding-not-modelled")
    if wt is not None:  # wasmtime's own, where it reaches the caller as it is
        ends[wt.Trap] = ends[wt.WasmtimeError] = ("engine error", None)
    return ends


def _at_a_limit(e: BaseException) -> bool:
    """Did the call stop at a limit of its sandbox (`fuel`, memory)? Read off the marks the runtime sets, never the text."""
    if getattr(e, "limit", None) is not None or getattr(e, "wasm_ovf", None) is not None and type(e) is MemoryError:
        return True
    wt = sys.modules.get("wasmtime")
    return wt is not None and isinstance(e, wt.Trap) and e.trap_code == wt.TrapCode.OUT_OF_FUEL


def call_end(e: BaseException) -> tuple[str, str | None] | None:
    """How a call that raised `e` ended, and its key: the one classification, for every entry. None: `e` says nothing about
    the rule (Python rejected the call, an interrupt, an error of the host's own), so the call leaves no record.
    Runs no code of the user's: `e` may be an instance of the user's own class, so the host's registry is asked first
    and an attribute is read only from an instance of a listed type."""
    from .runtime import status as _status

    t = type(e)
    if _status.err_code_of(e) is not None:
        return "raised", None
    if t is OverflowError:  # (the kernel's own signal: an `int` result that does not fit)
        key = {1: "output-int64-overflow", _status.OVF_INT_TRUEDIV: "int-truediv-inexact"}.get(
            getattr(e, "wasm_ovf", None))
        return None if key is None else ("refused", key)
    ends = _ends_by_type()
    end = next((ends[c] for c in t.__mro__ if c in ends), None)
    if (end is not None or t is MemoryError) and _at_a_limit(e):
        return "stopped", None
    if end is None or end[1] is None:
        return end
    key = end[1]
    if key is ...:
        key = getattr(e, "wasm_refuse_reason" if hasattr(e, "wasm_refuse_reason") else "reason", None)
        return ("refused", key) if key in RUN_KEYS else ("engine error", None)  # (a refusal the package has no name for)
    named = getattr(e, "finding", None)  # (a lane finding names itself)
    return "refused", named if named in RUN_KEYS else key


def run_body(run: Any, fn: Callable[..., Any], args: tuple, kwargs: dict, learn: bool = False, key: str | None = None,
             asked: bool = False) -> Any:
    """THE one place where the package runs a rule's Python body: every entry, fallback, diagnostic run and adapter comes
    here, with `fn` the rule's own function, or the pandas / polars method that is handed it.

    `run` is the record of the call: a `WasmBinding` (a decorated kernel: the run is counted here, under `key`), or the open
    run of an engine entry (`data.engine._Run`). `learn`: a diagnostic run, whose answer is not the call's. `asked`: the
    caller named the Python body itself (`WasmBinding.run_python`). Refused: a run nobody opened a record for, any run of
    a strict call except a diagnostic one after its compiled code ran, and an answer that is not recorded as a fallback."""
    if type(run) is WasmBinding:
        if run.requested_mode == "server" and not asked:
            raise WasmInternalError(f"`{run.name}`: the Python body was about to run under mode=\"server\"")
        if key is None:
            key = run.fallback_reason
        if key not in RUN_KEYS:
            raise ValueError(f"run record: a fallback of `{run.name}` cannot have the key {key!r}")
        with run._lock:
            run.python_calls += 1
            run._keyed[key] = run._keyed.get(key, 0) + 1
    elif run is None or not run.open:
        raise WasmInternalError("the Python body was about to run in a call that has no open run record")
    elif run.strict and not (learn and run.entered):
        raise WasmInternalError("the Python body was about to run under fallback=\"raise\"")
    elif learn:
        run.diagnostic += 1
    elif run.key is None and not run.no_rows:
        raise WasmInternalError("the Python body was about to answer a call that is not recorded as a fallback")
    return fn(*args, **kwargs)


@dataclass
class WasmBinding:
    name: str
    source_file: Path
    kernel_source: str | None
    source_sha256: str | None
    artifact: ArtifactInfo | None
    artifact_status: str  # 'resolved' | 'absent' | 'disabled' | 'unusable' | 'unreadable-source'
    python_fn: Callable[..., Any]
    python_calls: int = 0
    # (name, annotation text) per parameter and the return annotation text, read from the
    # SAME statically-checked source the build compiles (M1: the FFI shim marshals by these;
    # one source of truth for what crosses the boundary). None when the source is unreadable.
    params: tuple[tuple[str, str], ...] | None = None
    return_type: str | None = None
    # True iff every parameter is positional with no default (the only shape the FFI shim
    # can call by position); None when the source is unreadable
    positional_only: bool | None = None
    # M1.5 -- the resolved mode (one of MODES), why, and the server-path objects
    mode: str = "fallback"
    mode_reason: str = ""
    requested_mode: str = "auto"
    fuel: int | None = None
    server: Any = None  # pythscribe.runtime.ServerKernel when mode == 'server'
    mutated_params: frozenset[str] = frozenset()
    list_use_problem: str | None = None  # why the server path cannot honour this kernel's list mutation (None = fine)
    # spine 2.7a §1.8/§1.11: the module's `exports` row of this kernel -- the ONE writer of lane truth -- read
    # once at bind (`_bind_row`) from the bound artifact's `.wasm`. `tabled` is None until read, False for a
    # table-less (v0.2.9) module. `bound_frozen` is the ROW's `frozen` (table-less scalar/list kernel: False,
    # the v0.2.9 contract; a table-less `Array[...]` kernel cannot know it: `frozen-bit-missing`). `_wb` is
    # the write-back set W bound ONCE (`effective_write_back(row, None)`; frozen / table-less: the Python
    # `mutated_params`, BASE). `_types` are the descriptors `_srv` validates by; `_call_types` / `_call_ret`
    # what it passes to `ServerKernel.call` (None = the row's).
    row: dict | None = None
    tabled: bool | None = None
    row_problem: str | None = None
    bound_frozen: bool | None = None
    _wb: tuple = ()
    _array_out: frozenset = frozenset()
    _types: list | None = None
    _call_types: list | None = None
    _call_ret: str | None = None
    server_calls: int = 0
    # spine M4 D-M4-6: the K2 AOT form `@wasm(signature={"row": {col: dtype}})` and its verified ENGINE artifact
    # (`__pythscribe__/<fn>.engine/`, built by `python -m pythscribe.build`); None = compile on first use
    engine_signature: Any = None
    engine_artifact: Any = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)
    # compile-on-first-call (auto mode, no pre-built artifact): attempted at most once; the
    # reason is kept when it declines/fails so the plain-Python fallback stays explainable.
    _jit_attempted: bool = field(default=False, repr=False, compare=False)
    # #493a A-M3b (G-A1, TO-A5): the bindings the kernel lowers (`kernel_inventory`: the obligation names its source
    # reads as globals, and the `math` attributes) and their proof state. CPython resolves a global at CALL time, so
    # the check is PER CALL. `_shadow_state` is the ONE published state:
    # None until the first check, then `(snap, problem)` -- `snap` the objects the proof read
    # (`_binding_proof.prove_function`: the function's globals and builtins namespace, each name's binding, each
    # module whose attributes are read with its type, each attribute), `problem` the verdict computed FROM those objects. It is replaced by ONE attribute store and read
    # ONCE per call, so a reader never pairs one refresh's snapshot with another's verdict. A call whose objects are
    # all still `is`-identical to `snap` (and each module still of its type) reuses `problem`: every property the
    # proof established is an immutable property of those objects. Any other call re-runs the proof.
    kernel_inv: tuple = field(default=((), ()), repr=False, compare=False)
    _shadow_state: tuple | None = field(default=None, repr=False, compare=False)
    # the observation (`_kernel_validity.observe`: code, defaults, kwdefaults, closure cells) of the raw function
    # `kernel_source` was located from: every lane that runs bytes compiled from that text (the server lane, the
    # browser lane, the data engine) runs them only while the raw function is still in exactly this state
    kernel_obs: tuple | None = field(default=None, repr=False, compare=False)
    _shadow_noted: set = field(default_factory=set, repr=False, compare=False)  # the lanes that logged a shadow
    _jit_reason: str = field(default="", repr=False, compare=False)
    _jit_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)
    # #493a OD1(a): the repr-mismatch fallback is logged ONCE per binding
    _repr_fallback_logged: bool = field(default=False, repr=False, compare=False)
    # A.7a I6: THE one fallback-reason field (an A.14 name from FALLBACK_REASONS, or None while the
    # server path is bound). Every fallback branch sets it through `_set_fallback`; the WARNING, the
    # INFO line and the resolution record read it and nothing else. (#493a OD1(a)'s PER-CALL
    # repr-mismatch fallback is not a binding-level fallback: the server path stays bound and the
    # record shows it as a MEASURED in-span Python body — lane `python-fallback`, reason None.)
    fallback_reason: str | None = None
    qualname: str = ""
    # I6, check-once: the reason this binding last noted (WARNING / INFO), so the per-call path pays one
    # attribute compare and the once-guard's lock is taken once per (binding, reason), never per call.
    _noted: Any = field(default=_UNNOTED, repr=False, compare=False)
    # S-B: the per-thread resolution slot holds THIS weak reference (made once, here), never the binding
    # or its ServerKernel, so a dropped `@wasm` function's binding + wasmtime Store are collectable.
    _wref: Any = field(default=None, init=False, repr=False, compare=False)
    # run records: `python_calls` by key, and the counts already handed over by a reset
    _keyed: dict = field(default_factory=dict, init=False, repr=False, compare=False)
    _taken: dict = field(default_factory=dict, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        self._wref = weakref.ref(self)
        _BINDINGS[id(self)] = self._wref
        if len(_RETIRED) > 256:  # a program that makes and drops many kernels
            with _RUNS_LOCK:
                _fold_retired()

    def __del__(self, _retired: Any = _RETIRED, _bindings: Any = _BINDINGS) -> None:
        ends = self._take_ends(True, locked=False)  # (nobody else can hold the lock of an unreachable binding)
        if ends:
            _retired.append(ends)
        _bindings.pop(id(self), None)

    def _function(self) -> str:
        return f"{getattr(self.python_fn, '__module__', '?')}.{self.qualname or self.name}"

    def _take_ends(self, reset: bool, locked: bool = True) -> list:
        """The run records this binding's own counters hold, as `(row, calls)`; `reset` hands them over."""
        if locked:
            with self._lock:
                return self._take_ends(reset, False)
        now = {("fallback", k): n for k, n in self._keyed.items()}
        if self.server_calls:
            now[("value", None)] = self.server_calls
        out = [((self._function(), DECORATOR_ENTRY, *end), n - self._taken.get(end, 0)) for end, n in now.items()]
        if reset:
            self._taken = now
        return [(row, n) for row, n in out if n]

    def _note_end(self, ended: str, key: str | None = None) -> None:
        """The rare ends of a call, which no counter of this binding holds."""
        _run_record(self._function(), DECORATOR_ENTRY, ended, key)

    @property
    def frozen(self) -> bool | None:
        """#493a A5 / spine 2.7a §1.11: the compiler-emitted `frozen` bit of this kernel -- its `exports` ROW
        (bound once at bind, NC-Z9-checked by `runtime.abi.exports_rows`), never the manifest, never
        recomputed here; None when no artifact is bound (or a table-less `Array[...]` kernel)."""
        return self.bound_frozen

    @property
    def browser_ready(self) -> bool:
        return self.artifact is not None

    @property
    def server_ready(self) -> bool:
        return self.mode == "server" and self.server is not None

    def record_server_call(self) -> int:
        with self._lock:
            self.server_calls += 1
            return self.server_calls

    def calls(self) -> int:
        """Python-body runs (the M0/M1 path marker; unchanged meaning)."""
        with self._lock:
            return self.python_calls

    def server_runs(self) -> int:
        with self._lock:
            return self.server_calls

    def counts(self) -> tuple[int, int]:
        """(python_calls, server_calls) read under ONE lock -- the snapshot adapters record at
        dispatch and compare at result time, so a concurrent call can never be attributed to
        one marker and not the other (codex m1.5 r2/#2)."""
        with self._lock:
            return self.python_calls, self.server_calls

    # ------------------------------------------------------------------ the two paths
    def run_python(self, *args: Any, **kwargs: Any) -> Any:
        """The plain Python body, counted. Adapters call this EXPLICITLY for the fallback
        re-run so the `python-fallback` marker keeps its meaning whatever the mode. Under
        `mode="server"` too: the caller asked for the body by name, and it is recorded as a fallback."""
        return self._py(args, kwargs, 0, asked=True)

    def run_server(self, *args: Any, **kwargs: Any) -> Any:
        """The in-process WASM path: marshal by the statically-read signature, call the
        export, write mutated lists back into the caller's lists, return the scalar. It executes the
        lowered bytes BY REQUEST, so a module shadow (G-A1) raises `ModeError` whatever the mode."""
        problem = self._lowered_lane_problem()
        if problem is not None:
            self._note_end("refused", "kernel-not-compilable" if self.code_problem() is None else "source-stale")
            raise ModeError(self._shadow_refusal(problem, "run_server"))
        return self._srv(args, kwargs, 0)

    def _py(self, args: tuple, kwargs: dict, compiled: int, key: str | None = None, asked: bool = False) -> Any:
        # I2, check-once: the per-call cost is ONE thread-local write of the measured lane facts; the record
        # dict is built only when a consumer asks (`last_record`) or a sink is registered. Steady state: the
        # binding's weak reference ALONE encodes (python lane, body delta 1, compile delta 0); the first call
        # that compiled writes the full tuple. The slot never holds a strong reference (S-B).
        try:
            return run_body(self, self.python_fn, args, kwargs, False,
                            key or self.fallback_reason or "opt-out-mode-fallback", asked)
        finally:
            _tls.last = (self._wref, False, 1, compiled, self.fallback_reason, None) if compiled else self._wref
            if _SINKS:
                _emit(_tls.last)

    def _srv(self, args: tuple, kwargs: dict, compiled: int) -> Any:
        from .runtime import ReprMismatch, ServerFfiError, bind_positional

        # B3: a raise before the lane is entered (an arity TypeError in `bind_positional`, a mutated
        # non-list, an unbound server) is a LOUD user error that resolved nothing: it makes NO record,
        # and this clear keeps `last_record()` from reporting a previous call's resolution.
        _tls.last = None
        if self.server is None or self.params is None or self.return_type is None:
            raise ModeError(f"`{self.name}`: server path not bound (mode={self.mode}: {self.mode_reason})")
        pos = bind_positional(self.python_fn, args, kwargs)
        # spine 2.7a: W (`_wb`), the descriptors and the frozen bit were bound ONCE at bind from the module's
        # `exports` row (`_bind_lanes`); nothing here re-derives them per call. M2c: a W index whose param is an
        # `Array[dtype, ndim]` (`_array_out`) is a buffer-protocol object `ServerKernel.call` validates and writes
        # back IN PLACE (its `outs[i]` is None); a W `list[...]` param is a real list written back there.
        # Read INLINE (A.7a B1 caps the per-call decorators.py frames at 3: wrapper -> _srv -> record_server_call;
        # a property getter would be a 4th Python call per call).
        read_back = self._wb
        frozen = self.bound_frozen
        for i in read_back:  # validated BEFORE the call: the write-back needs a real list/buffer (opus m1.5 r1/S11)
            if i in self._array_out:
                continue  # ServerKernel.call's total check refuses a non-buffer / wrong-dtype loudly
            # a non-`list` container is a repr mismatch -> the CPython body (#493a A4), below
        srv = self.server
        compiled_call = True
        try:
            mismatch = None
            try:
                r = srv.call(self.name, self._call_types, pos, read_back=read_back, return_type=self._call_ret, fuel=None, frozen=frozen)
            except ReprMismatch as e:
                mismatch = e
            if mismatch is not None:
                compiled_call = False
                if self.requested_mode == "server":  # strict: no run of the body, whatever the argument
                    raise self._inexact_refusal(mismatch)
                # #493a OD1(a): an argument is not EXACTLY its annotated repr (non-frozen binding). Nothing
                # crossed and nothing was written back; the CPython body runs on the caller's OWN arguments
                # (counted as a python call: `python_calls` +1, `server_calls` +0). The body runs INSIDE
                # this span and writes `_tls.last` (the measured body mark), so the ONE A.7a record this
                # wrapper entry makes -- the outer `finally` below -- MEASURES it (lane `python-fallback`,
                # python_body_delta 1). M2 r4 B2: NOT `run_python`: `_py` emits its own record, so the
                # fallback would emit TWICE per entry (sum of body deltas 2 vs a counts() delta of 1),
                # breaking S-A (one record per wrapper ENTRY). Per-call frames stay <= 3 (A.7a B1).
                # nanprop r10 (RCA R10 M10-2): the body runs AFTER the `except` clause, never inside it, so an
                # exception it raises carries no `__context__` (CPython's own call has none; inside the handler
                # the internal ReprMismatch was chained onto the user's exception, and its traceback said
                # "During handling of the above exception, another exception occurred").
                if not self._repr_fallback_logged:  # steady state: no 4th decorators.py frame per call
                    self._log_repr_fallback(mismatch)
                mismatch = None
                try:
                    return run_body(self, self.python_fn, args, kwargs, False, "argument-not-exact")
                finally:
                    _tls.last = self._wref
        except BaseException as e:
            end = call_end(e) if compiled_call else None  # (the body's own exception: recorded above)
            if end is not None:
                self._note_end(*end)
            raise
        finally:  # a trapping/raising WASM call is still lane `wasm`
            # The Python-body delta is MEASURED, not declared: `_tls.last` was cleared above and every run
            # of a Python body writes it, so a body of THIS binding run on this thread inside the server
            # span shows here (the record's lane is then `python-fallback`, as the old per-call frame did).
            if mismatch is not None:  # refused: neither lane was entered, so no resolution record (B3)
                mismatch = None  # (no frame -> exception -> traceback cycle)
            else:
                t = getattr(_tls, "last", None)
                w = self._wref
                body = 1 if (t is w or (type(t) is tuple and t[0] is w and not t[1])) else 0
                # S-B: the CALLED kernel's module sha (hashed from the bytes it instantiated) is captured as a
                # string; the ServerKernel itself (and its wasmtime Store) is never pinned by the slot.
                _tls.last = t = (w, True, body, compiled, None, getattr(srv, "wasm_sha256", None))
                if _SINKS:
                    _emit(t)
        self.record_server_call()
        # Python semantics: every read-back list / array was mutated IN PLACE by the status authority
        # (`runtime.status.settle` writes back, THEN raises) -- there is no second writer here
        return r.value

    def _inexact_refusal(self, e: Any) -> BaseException:
        """Strict: the refusal of a call whose argument is not exactly the declared type, recorded."""
        self._note_end("refused", "argument-not-exact")
        at = e.where.rpartition(" ")[2]
        name = self.params[int(at)][0] if at.isdigit() and int(at) < len(self.params) else None
        return _refusal(WasmEngineRefusal,
                        f"`{self.name}`: {f'parameter `{name}`' if name else e.where} was given a {e.got_type.__name__}, which is "
                        f"not exactly `{e.descriptor}`; mode=\"server\" runs the compiled kernel only. Pass exactly the "
                        "declared type, or leave the mode on 'auto' (the CPython body then runs)",
                        reason="argument-not-exact", parameter=name)

    def _log_repr_fallback(self, e: BaseException) -> None:
        with self._lock:
            if self._repr_fallback_logged:
                return
            self._repr_fallback_logged = True
        log.info("pythscribe: `%s` ran the Python body for a call whose arguments are not exactly the annotated types (%s); later such calls are not logged", self.name, e)

    # ------------------------------------------------------------- compile-on-first-call
    # ------------------------------------------------- G-A1: the module-shadow gate (#493a A-M3b)
    # ONE authority for "may the lowered bytes run on THIS call?", keyed on the LANE, never on the
    # requested-mode spelling (review m3b r1 B1): every lane that executes the compiled artifact passes
    # it -- the in-process server lane (the wrapper, inline; `run_server`) and every adapter lane that
    # ships the bytes to a browser tab (`lowered_artifact`). On a shadow: an `auto` binding runs the
    # CPython body; an EXPLICIT mode (`mode="server"|"browser"`, or PYTHSCRIBE_MODE) raises `ModeError`
    # naming the binding (the user asked for a lane that cannot honour the program). The shadow-blind
    # kernel never runs.
    @property
    def shadow_problem(self) -> str | None:
        """The last check's G-A1 refusal text (None = clean, or not checked yet)."""
        st = self._shadow_state
        return None if st is None else st[1]

    def _shadow_current(self) -> tuple[tuple | None, bool]:
        """(the published state, stale?): stale when the check has not run or an object the last proof read changed
        (`_binding_proof.stale`). The state is read ONCE. (The wrapper inlines the reader: the A.7a B1 per-call
        frame cap.)"""
        st = self._shadow_state
        if st is None:
            return st, True
        return st, _bp.stale(st[0])

    def _refresh_shadow(self) -> str | None:
        """Re-run the proof and publish `(snap, problem)` in ONE store. The verdict is computed from the objects the
        proof itself read (not a second read of the module), so the pair is consistent by construction; a rebinding
        racing the proof leaves the module unequal to `snap`, and the next call re-checks."""
        with self._jit_lock:
            snap = prove_bindings(self.python_fn, self.kernel_inv)
            problem = module_shadow_problem(self.python_fn, self.kernel_inv, snap) if self.kernel_inv[0] else None
            self._shadow_state = (snap, problem)
            return problem

    def code_problem(self) -> str | None:
        """The refusal text when the raw function is no longer the one the lowered bytes were compiled from (its code,
        defaults or closure cells changed since `kernel_source` was located: `_kernel_validity.holds` on
        `kernel_obs`), else None. CPython runs the function as it is now; the bytes compute the old one."""
        if _kv.holds(self.kernel_obs, self.python_fn):
            return None
        return ("the function's code, defaults or closure changed after it was compiled (the lowered bytes compute "
                "the old function)")

    def _lowered_lane_problem(self) -> str | None:
        """The G-A1 refusal text for running the lowered bytes NOW (None = they may run): the function must still be
        the one they were compiled from (`code_problem`), and every binding they lower proven (the shadow state).
        Demotes an `auto` binding whose FIRST check (whichever lane runs it) finds a shadow (`_demote_first`)."""
        problem = self.code_problem()
        if problem is not None:
            return problem
        st, stale = self._shadow_current()
        problem = self._refresh_shadow() if stale else st[1]
        if problem is not None and st is None:
            self._demote_first(problem)
        return problem

    def _shadow_refusal(self, problem: str, lane: str) -> str:
        return (f"`{self.name}`: {lane} requested (mode={self.requested_mode!r}), but {problem}; the WASM kernel is "
                f"compiled from the function's own source and would not see that binding, so it cannot run this "
                f"program (binding-check). Remove or rename the module binding, or leave the mode on 'auto' (the CPython body runs).")

    def _demote_first(self, problem: str) -> None:
        """A shadow found by the binding's FIRST check, before any call ran (whichever lane checked: the
        wrapper or an adapter, review m3b r2 S-r2-1): an `auto` server binding becomes a binding-level
        fallback for good (S-F: mode / fallback_reason settle before the first call's record); the I6
        note names it. A later un-shadow does NOT re-promote it. An explicit mode is never demoted (it
        raises at each lane instead)."""
        if self.requested_mode != "auto":
            return
        with self._jit_lock:
            if self.mode == "server" and self.counts() == (0, 0):
                self._jit_attempted = True
                self._jit_reason = f"[binding-check] {problem}; the WASM kernel is compiled from the function's own source, so it would not see the binding; ran as Python"
                self.mode, self.mode_reason = "fallback", f"auto: {problem} (binding-check: the kernel would not see it)"
                self.server = None
                _set_fallback(self, "not-compilable")

    def _note_shadow(self, lane: str, problem: str, text: str) -> None:
        if lane not in self._shadow_noted:
            self._shadow_noted.add(lane)
            log.info("pythscribe: `%s`: %s (binding-check); %s", self.name, problem, text)

    def _shadow_python(self, stale: bool, st: tuple | None) -> bool:
        """The wrapper's slow path on the server lane (reached only when the inline identity test saw a
        changed binding, the check has not run, or the published verdict is a shadow; `st` is the state
        the wrapper read). True: this call runs the CPython body. Raises `ModeError` on an explicit mode."""
        problem = self._refresh_shadow() if stale else st[1]
        if problem is None:
            return False
        if self.requested_mode != "auto":
            self._note_end("refused", "kernel-not-compilable")
            raise ModeError(self._shadow_refusal(problem, "the server lane"))
        if st is None:
            self._demote_first(problem)
        if self.mode == "server":
            # a rebinding AFTER the first call: the server path stays bound (S-F: mode / reason do not
            # move) and each call runs the CPython body while the shadow exists -- the WASM kernel again
            # once the binding is back to what the lowering assumes. Logged once per binding.
            self._note_shadow("server", problem, "calls run the Python body while the module binds it")
        return True

    def _stale_code_python(self, args: tuple, kwargs: dict, compiled: int) -> Any:
        """The wrapper's path when `code_problem` holds: an explicit mode raises `ModeError`; `auto` runs the CPython
        body for this call (the server path stays bound; once the function is back in the compiled state the kernel
        runs again), noted once per binding."""
        problem = self.code_problem()
        if problem is None:  # (restored meanwhile: the kernel computes the function as it is now)
            return self._srv(args, kwargs, compiled)
        if self.requested_mode != "auto":
            self._note_end("refused", "source-stale")
            raise ModeError(self._shadow_refusal(problem, "the server lane"))
        self._note_shadow("code", problem, "calls run the Python body while it differs")
        return self._py(args, kwargs, compiled, "source-stale")

    def lowered_artifact(self) -> ArtifactInfo | None:
        """THE gate for every adapter lane that ships the lowered bytes to a browser tab (the Gradio
        bundle / `.wasm` URL, the image and scalar clients, client callbacks, the Streamlit inline
        `.wasm`): the bound artifact, or None when there is none OR a module shadow (G-A1) means the
        bytes would not compute what CPython does (`auto`: the adapter's Python fallback runs; an
        adapter with no fallback refuses loudly). An EXPLICIT mode raises `ModeError`."""
        art = self.artifact
        if art is None:
            return None
        problem = self._lowered_lane_problem()
        if problem is None:
            return art
        if self.requested_mode != "auto":
            raise ModeError(self._shadow_refusal(problem, "the browser lane"))
        self._note_shadow("browser", problem, "the browser lane is not offered, the Python body runs")
        return None

    def lowered_status(self) -> str:
        """The artifact status as the adapter lanes see it: `artifact_status`, or the G-A1 refusal."""
        return f"binding-check: {self.shadow_problem}" if self.artifact is not None and self.shadow_problem else self.artifact_status

    def ensure_compiled(self) -> int:
        """Zero-config path: if `@wasm` fell back ONLY because no artifact was pre-built, compile
        the (already statically-checked) kernel source now -- once -- into a per-user, source-hash
        keyed cache, and bind the server path. `@wasm` is thereby the whole story: decorate an
        ordinary function and call it; it runs as WASM, no `python -m pythscribe.build`, no
        `import kernels`, no plumbing. Import stays cheap (nothing compiles at import); the one-time
        cost is paid on the FIRST call. ANY failure (no compiler, not WASM-eligible, wasmtime
        missing) leaves the plain-Python fallback in place, logged once -- so a call never crashes
        because a kernel could not be compiled. This is the SAME artifact + server path an explicit
        build produces (one ABI); it only changes WHEN the artifact is produced."""
        if self._jit_attempted or self.mode == "server":
            return 0
        with self._jit_lock:
            if self._jit_attempted or self.mode == "server":
                return 0
            self._jit_attempted = True
            # opt-OUT knob (default on): a prebuilt-only / no-compiler-at-runtime deployment, or a
            # test pinning the plain-Python fallback path, sets PYTHSCRIBE_NO_JIT.
            if os.environ.get(NO_JIT_ENV, "").strip() not in ("", "0", "false", "no"):
                self._jit_reason = f"disabled by {NO_JIT_ENV}"
                _set_fallback(self, "opt-out-no-jit")
                return 0
            # JIT is the AUTO path AND fires ONLY when the sole gap is a MISSING artifact. Key on the
            # STATUS, never on `artifact is None`: 'disabled' (PYTHSCRIBE_DISABLE_ARTIFACTS), 'unusable'
            # (a corrupt bundle beside the source) and 'unreadable-source' ALSO have artifact is None,
            # and each is an explicit "stay on Python" that the JIT must not silently override.
            if self.requested_mode != "auto" or self.artifact_status != "absent":
                self._jit_reason = f"not applicable (status={self.artifact_status}, requested={self.requested_mode})"
                return 0
            if self.kernel_source is None or self.source_sha256 is None:
                self._jit_reason = "kernel source unavailable"
                return 0
            try:
                from .build import BuildError, CrmPublishGateError, build_kernel, find_pyths  # noqa: F401
            except Exception as e:  # pragma: no cover - defensive
                self._jit_reason = f"build support unavailable: {_exc_str(e)}"
                _set_fallback(self, "toolchain-failure")
                return 0
            try:
                find_pyths()  # the compiler must be present; a pip-only env without it stays fallback
            except BuildError as e:
                self._jit_reason = f"compiler not found; ran as Python ({e})"
                _set_fallback(self, "no-artifact")
                log.info("pythscribe: `%s` running Python fallback (%s)", self.name, self._jit_reason)
                return 0
            try:
                info, built = _compile_to_cache(self.name, self.source_sha256, self.kernel_source)
            except CrmPublishGateError as e:
                # #534 r1 S3: NOT an ordinary ineligible kernel. The compiler built it; the CORE-MATH splice
                # or its publish gate refused the result (a compiler defect). The Python body runs, so the
                # kernel's math is the platform libm's, NOT the correctly rounded routines: say so, loudly,
                # with its own reason (the call-time WARNING carries the same code).
                self._jit_reason = ("the CORE-MATH publish gate refused the compiled module; ran as Python, so "
                                    f"math results are the platform libm's, not correctly rounded ({e})")
                _set_fallback(self, "crm-publish-gate-red")
                log.warning("pythscribe: `%s` [reason=crm-publish-gate-red]: %s", self.name, self._jit_reason)
                return 0
            except BuildError as e:
                self._jit_reason = f"not WASM-eligible; ran as Python ({e})"
                _set_fallback(self, "not-compilable")
                log.info("pythscribe: `%s` compile-on-first-call fell back: %s", self.name, e)
                return 0
            except Exception as e:  # noqa: BLE001 -- compile-on-first-call must NEVER crash a call
                # unwritable/absent cache, no resolvable home, a torn concurrent build, a misconfigured
                # `pyths` (empty --version -> IndexError; non-UTF-8 compiler output -> UnicodeDecodeError),
                # a self-check ArtifactError -- NONE are the kernel's fault; run plain Python. Catch
                # broadly by design so a new failure surface in the toolchain can never escape here.
                self._jit_reason = f"compile cache unavailable; ran as Python ({type(e).__name__}: {_exc_str(e)})"
                _set_fallback(self, "toolchain-failure")
                log.info("pythscribe: `%s` compile-on-first-call fell back: %s", self.name, e)
                return 0
            self.artifact = info
            self.artifact_status = "resolved"
        # Bind through the ONE authority (resolve_mode) so mode/mode_reason are TRUTHFUL, including
        # the case where the artifact compiled but the server path can't bind here (-> browser).
        resolve_mode(self, self.requested_mode)
        if self.mode == "server":
            self.mode_reason = "auto: compiled on first call"
        else:
            self._jit_reason = f"compiled, but server path did not bind: {self.mode_reason}"
            log.info("pythscribe: `%s` compiled; mode=%s (%s)", self.name, self.mode, self.mode_reason)
        # the compile delta of THIS call: 1 iff it ran the compiler (bound or not); 0 when it ADOPTED an
        # artifact another process (or an earlier run) already published in the cache (S-D)
        return 1 if built else 0


# ==================================================================================================
# A.7a I2 + I6: the interim resolution-record producer and the fallback diagnostic.
#
# I2 (before spine 2.7): every kernel call through `run_server` / `run_python` yields ONE resolution
# record. CHECK-ONCE (B1): the per-call path stores only the minimal measured facts, ONE thread-local
# write per call by `_py` / `_srv` of `(binding weakref, server_ran, python_body_delta, compile_delta,
# reason, module_sha256)` -- or, for the steady-state Python lane, the bare binding weakref, which means
# (python lane, body delta 1, compile delta 0, reason read from the binding). The slot holds NO strong
# reference (S-B): a dropped function's binding and its ServerKernel / wasmtime Store are collectable;
# a record whose binding is gone materializes as None. The record DICT is built by the ONE
# constructor `_resolution_record` only when a consumer asks (`last_record()`) or a sink is registered
# (`observe_records()`). The measured
# fields (lane, body delta, compile delta, reason, and the `wasm_sha256` of the `ServerKernel` actually
# called, hashed from the bytes it instantiated, never copied from the manifest) are captured at the
# call; the static fields (kernel name, source sha, artifact key, mode) are read from the binding when
# the record is materialized. A call that raises before its lane is entered makes no record (B3).
# RECURSION (S-A): one record per wrapper ENTRY; a recursive fallback kernel entered N times yields N
# records, each with python_body_delta 1, summing to the counts() delta.
# INVARIANT the lazy read relies on (S-F): a binding's `mode`, `fallback_reason` and `artifact` are
# IMMUTABLE after its FIRST call (all three settle inside that call's `ensure_compiled` / `resolve_mode`,
# before the lane runs; nothing later writes them), so reading them when the record is materialized
# equals reading them at the call. A change that lets any of the three move after the first call (a
# rebind, a hot-reload, a runtime downgrade) must capture that field in the tuple instead. (G-A1 keeps
# this: a module shadow found at the FIRST call demotes inside that call; one found later never moves the
# three -- each shadowed call runs the CPython body with the server path still bound, `_shadow_python`.)
# Spine 2.7 moves this to `_admit` and DELETES this producer in the same change (V-R1 / V-M2).
# ==================================================================================================
RECORD_SCHEMA = "a7a.resolution/1"
RECORD_FIELDS = ("schema", "kernel", "lane", "source_sha256", "module_sha256", "export", "entry", "host",
                 "spec_key", "reason", "python_body_delta", "compile_delta", "mode")


_tls = threading.local()  # `.last`: the calling thread's last resolution (the tuple above, or the bare binding weakref)
_SINKS: list = []
_SINK_LOCK = threading.Lock()


# #493a A-M3b (G-A1, TO-A5): the names whose meaning the WASM lowering FIXES -- the builtins, `reduce`, the `math`
# module and its functions and constants, the `Array` annotation head. The pip kernel is compiled from the function's
# OWN source, so a rebinding of one of them (`def len`, `builtins.round = f`, `math = numpy`, `math.exp = f`) is
# invisible to the compiler; CPython honours it, at CALL time. THE authority is `_binding_proof`: the inventory of the
# bindings a kernel lowers (from CPython's symbol table and the interpreter's C tables), and their PROOF at the time
# the lowered bytes are about to run (from C structures no Python code can set; nothing is captured at import).
# Every lane reads it: the wrapper (inline, per call), `run_server` / the adapters (`_shadow_current`), the engine
# (`WasmUdf._shadow_gate`, before its kernel cache). On a binding that is not proven an `auto` binding runs the
# CPython body (`python_calls` +1) and an explicit mode raises `ModeError`.
_ABSENT = _bp.ABSENT
_kv_holds = _kv.holds  # the wrapper's per-call validity check (one global read)
_TYPE = _bp.TYPE  # the C `type`: the wrapper's inline reader never resolves `type` through the program's builtins
_NO_BINDINGS = ({}, {}, (), (), (), None)  # the proof of a kernel that lowers no binding


def kernel_inventory(source: str | None) -> tuple:
    """(the obligation names, the `math` attributes) the kernel `source` reads, as the COMPILER records them (#634:
    `pyths compile --engine-bindings`, the payload every module it writes carries; `_binding_proof.parse_inventory`),
    never computed in this process; empty when there is no source (nothing is lowered); a refused inventory when no
    compiler can answer (the bindings cannot then be listed)."""
    if not source:
        return (), ()
    payload = _bp.known_payload(source)
    if payload is None:
        try:
            from .data.engine import bindings_payload

            payload = bindings_payload(source)
        except Exception as e:  # noqa: BLE001 -- fail closed: the bindings cannot be listed
            return _bp.refused(f"the compiler could not be asked for them ({type(e).__name__})")
        if payload is None:
            return _bp.refused("no usable compiler can list them (`pyths compile --engine-bindings`)")
        _bp.remember_payload(source, payload)
    return _bp.parse_inventory(payload, source)


def artifact_inventory(binding: "WasmBinding", data: bytes | None) -> tuple:
    """#634: the inventory of the bound artifact's module bytes (`_binding_proof.module_inventory`: its ONE
    `pyths.bindings` section, recorded for exactly the binding's `kernel_source`), a refused inventory when the
    bytes cannot be read or the binding has no source to match."""
    if data is None:
        return _bp.refused("the artifact's module cannot be read")
    if not binding.kernel_source:
        return _bp.refused("the kernel's source is unavailable, so the artifact's inventory cannot be matched to it")
    from .data.engine import authenticated_module_inventory  # #640: THE reader of a module's inventory

    return authenticated_module_inventory(data, binding.kernel_source)


def prove_bindings(fn: Callable[..., Any], inv: tuple) -> tuple:
    """`(globals, builtins, name entries, module entries, attribute entries, problem)`: `fn`'s bindings NOW, read and
    proven by `_binding_proof.prove_function` (which reads the function's namespaces itself)."""
    return _bp.prove_function(fn, inv[0], inv[1]) if inv[0] else _NO_BINDINGS


def module_shadow_problem(fn: Callable[..., Any], inv: tuple | None = None, snap: tuple | None = None) -> str | None:
    """THE verdict every lane takes: the refusal text when a binding `fn`'s kernel lowers is not proven to be the
    interpreter's own (None = every one is). `snap` is a proof the caller already read (its verdict is ITS objects'),
    else the bindings are read and proven now; `inv` defaults to the inventory of `fn`'s own source (a source that
    cannot be read is refused: its bindings cannot be inventoried)."""
    if snap is None:
        if inv is None:
            try:
                from .data.engine import located_text  # THE source-location authority (#618), never a second locator

                inv = kernel_inventory(located_text(fn)[1])
            except Exception as e:  # noqa: BLE001 -- fail closed
                return f"the kernel's source cannot be read ({type(e).__name__}), so the bindings it lowers cannot be inventoried"
        snap = prove_bindings(fn, inv)
    return snap[5]


def _set_fallback(binding: "WasmBinding", reason: str | None) -> None:
    if reason is not None and reason not in FALLBACK_REASONS:
        raise ValueError(f"_set_fallback: {reason!r} is not a fallback reason")
    binding.fallback_reason = reason


def _status_reason(binding: "WasmBinding") -> str | None:
    return {"disabled": "opt-out-artifacts-disabled", "unusable": "artifact-unusable",
            "unreadable-source": "unreadable-source"}.get(binding.artifact_status)


def _why_reason(why_not: str) -> str:
    """Map `_server_capability`'s why-not onto its A.14 fallback name (fail closed: an unmapped
    why-not is a programming error, never a free-text reason)."""
    if why_not == NO_RUNTIME_WHY:
        return "no-wasmtime"
    for prefix, code in (("no usable artifact", "no-artifact"), ("signature outside the FFI grammar", "signature-not-bindable"),
                         ("the server path cannot honour", "list-use-not-bindable"), ("WASM ABI mismatch", "abi-mismatch"),
                         ("cannot load the artifact", "artifact-load-failed"), ("frozen-bit-missing", "artifact-unusable")):
        if why_not.startswith(prefix):
            return code
    raise ValueError(f"unmapped server why-not: {why_not!r}")


def _resolution_record(t: Any) -> dict | None:
    """THE one record constructor on the Python server path (I2; V-M2 counts constructors). None when
    the binding the slot names has been collected (S-B)."""
    if type(t) is not tuple:  # the steady-state Python lane: the bare binding weakref
        binding = t()
        if binding is None:
            return None
        t = (binding, False, 1, 0, binding.fallback_reason, None)
    else:
        binding = t[0]()
        if binding is None:
            return None
    _, server_ran, body, compiled, reason, module_sha = t
    wasm_lane = server_ran and body == 0
    man = binding.artifact.manifest if binding.artifact is not None else {}
    opt = man.get("optimizer") if isinstance(man.get("optimizer"), dict) else {}
    key = None
    if binding.artifact is not None:
        key = (man.get("source_sha256"), (man.get("compiler") or {}).get("version"), opt.get("id"))
    return {"schema": RECORD_SCHEMA,
            "kernel": f"{getattr(binding.python_fn, '__module__', '?')}.{binding.qualname or binding.name}",
            "lane": "wasm" if wasm_lane else "python-fallback",
            "source_sha256": binding.source_sha256,
            "module_sha256": module_sha if wasm_lane else None,
            "export": "scalar", "entry": "decorator", "host": "wasmtime" if wasm_lane else "cpython",
            "spec_key": key, "reason": None if wasm_lane else reason,
            "python_body_delta": body, "compile_delta": compiled, "mode": binding.mode}


def _emit(t: Any) -> None:
    """Reached only while a sink is registered: materialize once, hand the record to every sink."""
    rec = _resolution_record(t)
    if rec is None:
        return
    with _SINK_LOCK:
        for s in _SINKS:
            s.append(rec)


class observe_records:
    """`with observe_records() as recs:` collects every resolution record made (any thread)."""

    def __enter__(self) -> list:
        self.recs: list = []
        with _SINK_LOCK:
            _SINKS.append(self.recs)
        return self.recs

    def __exit__(self, *exc) -> None:
        with _SINK_LOCK:
            _SINKS.remove(self.recs)


def last_record() -> dict | None:
    """The calling thread's most recent resolution record, materialized on demand (None after a call
    that raised before its lane was entered, B3, or once that call's binding has been collected, S-B)."""
    t = getattr(_tls, "last", None)
    return None if t is None else _resolution_record(t)


_FALLBACK_NOTED: set = set()
_FALLBACK_LOCK = threading.Lock()


def _fallback_key(binding: "WasmBinding", reason: str) -> tuple:
    if binding.source_sha256:
        return ("sha", binding.source_sha256, reason)
    return ("file", str(binding.source_file), binding.qualname or binding.name)  # I6: no source sha


def _note_fallback(binding: "WasmBinding") -> None:
    """I6 / UD-6 / UD-8: an UNINTENDED compile/bind-level fallback logs ONE WARNING per (kernel
    source sha256, reason) per process, naming the kernel and the A.14 reason; an explicit opt-out
    logs at INFO. Reads ONLY the binding's one reason field. Thread-safe check-and-set."""
    field_value = binding.fallback_reason
    reason = "UNSET" if field_value is None else field_value  # an invariant break: loud, never a crashed call
    key = _fallback_key(binding, reason)
    with _FALLBACK_LOCK:
        binding._noted = field_value  # check-once: this binding never re-enters for this reason
        if key in _FALLBACK_NOTED:
            return
        _FALLBACK_NOTED.add(key)
    name = binding.qualname or binding.name
    if reason in FALLBACK_OPT_OUT_REASONS:
        log.info("pythscribe: `%s` runs as plain Python by explicit opt-out [reason=%s] (%s)", name, reason, binding.mode_reason)
    else:
        log.warning("pythscribe: `%s` fell back to plain Python [reason=%s] (%s; %s). "
                    "Use @wasm(mode=\"server\") or PYTHSCRIBE_MODE=server to make this fatal.",
                    name, reason, binding.mode_reason, binding._jit_reason or "-")


def jit_cache_key_dir(sha: str, optimizer_id: str) -> Path:
    """The JIT cache address of a kernel: `<root>/<COMPILER_VERSION>/<optimizer id, one path segment>/
    <source-sha>` (M3). Different optimizer states are DIFFERENT keys; adoption never crosses them."""
    from .build import crm_blob_digest
    from .build.optimizer import optimizer_key
    from .runtime import status as _status

    # #534: the CORE-MATH blob digest is a key segment (a kernel spliced under one blob is never adopted
    # under another); `crm_blob_key_off` is the paired control's mutant (the segment removed)
    blob = "crm-" + crm_blob_digest()[:16]
    if _status._fault() == "crm_blob_key_off":
        return _jit_cache_root() / COMPILER_VERSION / optimizer_key(optimizer_id) / sha
    return _jit_cache_root() / COMPILER_VERSION / blob / optimizer_key(optimizer_id) / sha


def _compile_to_cache(name: str, sha: str, ksrc: str) -> tuple[ArtifactInfo, bool]:
    """THE boundary of the JIT cache step (contract below, `_compile_to_cache_at`). Any non-BuildError failure the
    OS raised for a path's LENGTH leaves as `CachePathTooLong` (an OSError: the caller's fallback, its code and
    its never-raise contract are unchanged; only the reason text is attributed)."""
    from .build import BuildError

    try:
        return _compile_to_cache_at(name, sha, ksrc)
    except (BuildError, CachePathTooLong):
        raise  # the kernel's own verdict, or already attributed
    except Exception as e:  # noqa: BLE001 -- re-attributed only when the OS refused a path for its length
        _raise_if_path_overflow(None, name, e)
        raise


def _compile_to_cache_at(name: str, sha: str, ksrc: str) -> tuple[ArtifactInfo, bool]:
    """Compile `ksrc` into the shared per-user cache CONCURRENCY-SAFELY. The ONE authority split that
    closes the whole class (r1/r2/r3): `build_kernel` (which rmtree+rebuilds IN PLACE on any invalid
    manifest) is called ONLY on a PRIVATE temp dir; the SHARED keyed dir is adopted via `verify()` (a
    pure verifier that never builds) and mutated only by a single atomic `os.replace` when it is
    ABSENT. So the shared dir is never rebuilt in place, and there is no evict/TOCTOU window.

    Cache dir keyed by (COMPILER_VERSION, ambient optimizer id, source-sha256) -- M3: a compiler
    upgrade, a cache shared across venvs, or a different optimizer state (none vs `wasm-opt/<ver>`)
    lands on an EMPTY key -> atomic publish; `_valid_at` ALSO checks the manifest's optimizer id
    (defensive) so an entry can never be adopted across optimizer states. Outcomes: (a) a valid
    current artifact is adopted; (b) an absent key is built privately + published atomically (a
    loser of the race adopts the winner); (c) a present-but-INVALID entry (rare same-version
    corruption) is left UNTOUCHED and this process uses its own private build (never a concurrent
    in-place rebuild of the shared dir). Returns `(verified ArtifactInfo, built)`: `built` is True iff
    THIS call ran `build_kernel` (paths b and c, including a race loser that built and then adopted the
    winner), False on a pure adopt (path a) -- the caller's compile delta (S-D). Raises BuildError
    (kernel not WASM-eligible) or OSError/ArtifactError (cache unusable) -- both handled by the
    caller (-> plain-Python fallback)."""
    from .build import BuildError, artifact_is_current, build_kernel
    from .build.optimizer import resolve_wasm_opt

    optimizer = resolve_wasm_opt()  # the ambient identity: part of the KEY and of the freshness check
    keyed = jit_cache_key_dir(sha, optimizer.id)
    root = keyed.parent  # <root>/<COMPILER_VERSION>/<optimizer key>: private builds are siblings of the keyed dir
    root.mkdir(parents=True, exist_ok=True)  # OSError/RuntimeError here -> caller runs Python

    def _valid_at(d: Path) -> ArtifactInfo | None:
        """Pure verify (NEVER builds): a valid artifact under `d` that is FRESH for this compiler pin
        AND this optimizer identity -> info, else None. `verify()` itself stays integrity-only."""
        ad = d / "__pythscribe__" / name
        if not (ad / MANIFEST_NAME).is_file():
            return None
        try:
            info = verify(ad, function=name, expected_source_sha256=sha)
        except (ArtifactError, OSError):
            return None
        # M3 freshness (pin + optimizer id + source sha) AND M2.1 ABI loadability -- a cache entry of
        # the SAME pin but a pre-ABI / drifted module (no or mismatched `pyths.abi` section) is INVALID
        # here -> path (c): a private build, never a silent adopt.
        return info if artifact_is_current(info, optimizer) else None

    # (a) adopt a valid published artifact -- pure verify, never touches the shared dir with a builder
    info = _valid_at(keyed)
    if info is not None:
        return info, False

    # build PRIVATELY (build_kernel's in-place rmtree is confined to `tmp`)
    tmp = Path(tempfile.mkdtemp(dir=str(root)))
    keep_tmp = False
    try:
        try:
            build_kernel(tmp / "kernel.py", name, ksrc, quiet=True, optimizer=optimizer)  # -> tmp/__pythscribe__/<name>
        except BuildError:
            raise  # the kernel's own verdict (not WASM-eligible): never re-attributed
        except Exception as e:  # noqa: BLE001 -- a build self-check that failed on a path past MAX_PATH
            _raise_if_path_overflow(tmp, name, e)
            raise
        try:
            os.replace(str(tmp), str(keyed))  # (b) publish atomically IFF keyed is ABSENT
            renamed = True
        except OSError:
            renamed = False  # keyed occupied (a winner, or a rare present-but-invalid entry)
        if renamed:
            info = _valid_at(keyed)
            if info is not None:
                return info, True
            _raise_if_path_overflow(keyed, name)
            raise OSError(f"published artifact failed verification for {name!r} at {keyed}")
        info = _valid_at(keyed)
        if info is not None:
            return info, True  # adopt the winner (tmp cleaned in finally); this call DID compile
        # (c) present-but-INVALID keyed (rare same-version corruption): use our PRIVATE build; NEVER
        # mutate the shared dir concurrently. A version bump or manual cache clear supersedes it.
        info = _valid_at(tmp)
        if info is None:
            _raise_if_path_overflow(tmp, name)
            raise OSError(f"compile produced no valid artifact for {name!r}")
        keep_tmp = True
        log.info("pythscribe: `%s` cache entry at %s is invalid; using a private build (clear the cache to re-share)", name, keyed)
        return info, True
    finally:
        if not keep_tmp and tmp.exists():  # not kept as the live artifact and not renamed away
            shutil.rmtree(tmp, ignore_errors=True)


def _jit_cache_root() -> Path:
    """Where compile-on-first-call lays its per-user artifact cache (override with
    PYTHSCRIBE_CACHE). Keyed by kernel source-sha256 below this root, so the cache is stable
    across processes/notebook restarts and shared by identical kernels."""
    env = os.environ.get("PYTHSCRIBE_CACHE", "").strip()
    if env:
        return Path(env)
    try:
        return Path.home() / ".cache" / "pythscribe" / "jit"
    except RuntimeError:
        # no resolvable home (docker --user with no passwd entry, systemd DynamicUser, locked CI):
        # fall back to the temp dir rather than letting the FIRST CALL raise (never crash a call).
        return Path(tempfile.gettempdir()) / "pythscribe-jit"


# The Windows MAX_PATH diagnostic of the JIT cache. The cache key (`<root>/<ver>/crm-<16>/<optimizer id>/
# <sha256>/__pythscribe__/<fn>/pyths-runtime/<file>`) puts the deepest artifact file ~150 chars below the root,
# so a deep PYTHSCRIBE_CACHE on a host without long-path support makes the published entry unverifiable and
# the kernel runs as Python. The fallback and its A.14 code are UNCHANGED (`toolchain-failure`: A.7a I6 maps a
# cache/toolchain failure there and never mints a local code); this marker is the stable token the
# `_jit_reason` -- and so the first-call WARNING -- carries, so a cache demoted by PATH LENGTH is distinguishable
# from every other unusable cache and names its fix. The `cache_path_diag_off` test fault is its mutant.
CACHE_PATH_TOO_LONG = "cache-path-too-long"
WIN_MAX_PATH = 260  # MAX_PATH counts the terminating NUL: the longest usable path is 259 chars


class CachePathTooLong(OSError):
    """A JIT cache entry is unusable because a path under it reaches the Windows MAX_PATH limit."""


def _win_long_paths_enabled() -> bool:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as k:
            return winreg.QueryValueEx(k, "LongPathsEnabled")[0] == 1
    except Exception:  # noqa: BLE001 -- unknown: the diagnosis below stays conservative (it needs a long path)
        return False


def _cache_path_overflow(d: Path) -> tuple[int, str] | None:
    """(length, path) of the longest entry under `d` whose path reaches MAX_PATH, on Windows without long-path
    support; else None. Listed through the `\\\\?\\` form, which reaches entries past the limit. Diagnostic
    only: it runs after a cache step has ALREADY failed, never on the success path."""
    if os.name != "nt" or _win_long_paths_enabled():
        return None
    base = os.path.abspath(str(d))
    if base.startswith("\\\\"):
        return None  # a UNC / already-verbatim root: no stable length to report
    worst: tuple[int, str] | None = None
    prefix = "\\\\?\\"
    for dp, dns, fns in os.walk(prefix + base):
        for n in (*dns, *fns):
            p = os.path.join(dp, n)[len(prefix):]
            if len(p) >= WIN_MAX_PATH and (worst is None or len(p) > worst[0]):
                worst = (len(p), p)
    return worst


def _cause_path_overflow(cause: BaseException | None) -> tuple[int, str] | None:
    """(length, path) when `cause` (or an exception it chains) is the OS refusing a path for its LENGTH:
    ERROR_FILENAME_EXCED_RANGE (206), or a not-found error naming a path of MAX_PATH chars or more. A path that
    was never created leaves nothing under the cache dir to find, so the walk alone cannot see it."""
    seen: set[int] = set()
    e = cause
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        if isinstance(e, OSError):
            names = [str(f) for f in (e.filename, e.filename2) if f is not None]
            longest = max(names, key=len, default="")
            if getattr(e, "winerror", None) == 206:
                return (len(longest), longest)
            if isinstance(e, FileNotFoundError) and len(longest) >= WIN_MAX_PATH and not _win_long_paths_enabled():
                return (len(longest), longest)
        e = e.__cause__ or e.__context__
    return None


def _raise_if_path_overflow(d: Path | None, name: str, cause: BaseException | None = None) -> None:
    """Re-attribute a failed cache step to MAX_PATH when a path under `d` reaches it, or when the failure itself
    is the OS refusing a path for its length (the ONE writer of the `cache-path-too-long` diagnosis)."""
    from .runtime import status as _status

    if os.name != "nt" or _status._fault() == "cache_path_diag_off":
        return
    hit = _cause_path_overflow(cause) or (_cache_path_overflow(d) if d is not None else None)
    if hit is None:
        return
    n, p = hit
    root = os.path.abspath(str(_jit_cache_root()))
    where = f"needs a {n}-char path ({p})" if n else "needs a path"
    below = f"; the cache key needs ~{n - len(root)} chars below the cache root" if n > len(root) else ""
    raise CachePathTooLong(
        f"[{CACHE_PATH_TOO_LONG}] the JIT cache entry of {name!r} {where}, past the Windows path-length "
        f"limit (MAX_PATH {WIN_MAX_PATH}; 248 for a directory) on a host without long-path support{below}: set "
        f"PYTHSCRIBE_CACHE to a shorter directory (now {root}), or enable Windows long paths"
    ) from cause


def _requested_mode(explicit: str | None) -> str:
    """The decorator argument wins over the environment; both must name a known mode."""
    req = explicit if explicit is not None else os.environ.get(MODE_ENV, "").strip().lower() or "auto"
    if req not in MODES and req != "auto":
        raise ModeError(f"{MODE_ENV}/mode={req!r}: expected one of {MODES} or 'auto'")
    return req


def _requested_fuel(explicit: int | None) -> int | None:
    if explicit is not None:
        if isinstance(explicit, bool) or not isinstance(explicit, int) or explicit <= 0:
            raise ModeError(f"@wasm(fuel=...) must be a positive int, got {explicit!r}")
        return explicit
    raw = os.environ.get(FUEL_ENV, "").strip()
    if not raw:
        return None
    try:
        v = int(raw, 10)
    except ValueError:
        raise ModeError(f"{FUEL_ENV}={raw!r} is not an int") from None
    if v <= 0:
        raise ModeError(f"{FUEL_ENV} must be a positive int, got {v}")
    return v


NO_RUNTIME_WHY = "the wasm runtime (wasmtime) is not available -- it ships with pythscribe; reinstall with `pip install --upgrade pythscribe`"


def _server_capability(binding: WasmBinding, wasm_bytes: bytes | None) -> tuple[Any, str]:
    """Try to bind the server path. Returns (ServerKernel, '') or (None, why-not).

    ORDER IS LOAD-BEARING: the wasmtime probe runs LAST among the static preconditions (artifact,
    FFI grammar, list use), so a `NO_RUNTIME_WHY` why-not means every OTHER server precondition
    already passed -- wasmtime is the SOLE blocker. `_warn_if_no_runtime` keys on exactly that."""
    from . import runtime
    from .ffi import FfiError, signature_of

    if binding.artifact is None:
        return None, f"no usable artifact ({binding.artifact_status})"
    try:
        signature_of(binding)
    except FfiError as e:
        return None, f"signature outside the FFI grammar: {e}"
    if binding.row_problem:
        return None, binding.row_problem
    problem = _list_use_verdict(binding)
    if problem:
        return None, f"the server path cannot honour this kernel's list use: {problem}"
    if not runtime.wasmtime_available():
        return None, NO_RUNTIME_WHY
    if wasm_bytes is None:  # unreachable: `_bind_row` read the bytes or set `row_problem`
        return None, f"no usable artifact ({binding.artifact_status})"
    try:
        sandbox = runtime.Sandbox(fuel=binding.fuel)
        kernel = runtime.ServerKernel(wasm_bytes, sandbox=sandbox, name=binding.artifact.function)
    except runtime.AbiMismatchError as e:
        # M2.1: `resolve()` already classifies a mismatched artifact as unusable, so this is the
        # rare skew between resolve and bind; it is LOUD (warning + the explicit-mode ModeError
        # carries the message), never a silent misread.
        log.warning("pythscribe: `%s` artifact refused by the WASM ABI check (%s)", binding.name, e)
        return None, f"WASM ABI mismatch: {e}"
    except (runtime.SandboxViolation, runtime.WasmTrap, runtime.RuntimeUnavailable, ValueError, OSError) as e:
        # OSError: the artifact's .wasm was deleted between verify and read_bytes (a concurrent
        # cache eviction) -> treat as unbindable and fall back, never let it escape.
        return None, f"cannot load the artifact's .wasm under wasmtime: {e}"
    if binding.tabled and kernel.exports_table.get(binding.name) != binding.row:  # one read, one row
        return None, "WASM ABI mismatch: the kernel's exports row changed between bind and load"
    # #585: a user exception class escaping the kernel is the decorated function's module's OWN class, looked up at
    # raise time in its globals (as CPython's `raise E` loads it), never a generic `Exception`. (Today a kernel is
    # compiled alone, so the compiler refuses one that raises a module class and it runs as CPython; this binding
    # keeps the decode exact the day such a kernel compiles.)
    kernel.exceptions.bind_function(binding.python_fn)
    return kernel, ""


def _bind_row(binding: WasmBinding) -> bytes | None:
    """Spine 2.7a §1.8/§1.11: read the bound artifact's `.wasm` ONCE and bind this kernel's `exports` row
    (the ONE writer of lane truth) through the ONE reader `runtime.abi.exports_table`. Returns the bytes
    (`_server_capability` instantiates exactly these), or None. A section the reader refuses (malformed,
    §1.3-violating, NC-Z9) or a table without this kernel's row is a `row_problem` (the server path is not
    bound: auto -> fallback with a WARNING, explicit server -> ModeError; never a silent misread). A
    table-less (v0.2.9) artifact keeps the v0.2.9 contract for a scalar/list kernel; for an `Array[...]`
    kernel it cannot know the compiler's `frozen` bit (the manifest form is gone): `frozen-bit-missing`."""
    from .runtime import abi as _abi
    from .runtime import array_param_spec

    binding.row, binding.tabled, binding.row_problem, binding.bound_frozen = None, None, None, None
    # #634: the bindings the lowered bytes fix are the ones THIS artifact records; re-proven from scratch
    binding.kernel_inv, binding._shadow_state = ((), ()), None
    if binding.artifact is None:
        return None
    try:
        data = binding.artifact.wasm.read_bytes()
    except OSError as e:
        binding.kernel_inv = artifact_inventory(binding, None)
        binding.row_problem = f"cannot load the artifact's .wasm under wasmtime: {e}"
        return None
    binding.kernel_inv = artifact_inventory(binding, data)
    if binding.params is None:
        return None
    try:
        table = _abi.exports_table(_abi.read_abi_section(data))
    except _abi.AbiMismatchError as e:
        log.warning("pythscribe: `%s` artifact refused by the WASM ABI check (%s)", binding.name, e)
        binding.row_problem = f"WASM ABI mismatch: {e}"
        return None
    except ValueError as e:
        binding.row_problem = f"cannot load the artifact's .wasm under wasmtime: {e}"
        return None
    if table is None:
        binding.tabled = False
        arrays = [n for n, t in binding.params if array_param_spec(t) is not None]
        if arrays:
            binding.row_problem = (
                f"frozen-bit-missing: the artifact {binding.artifact.dir} carries no `exports` table (built by an "
                f"older compiler), so this `Array[...]` kernel (params {arrays}) predates the current element lowering; "
                f"rebuild it with `python -m pythscribe.build --force <module.py>`")
        else:
            binding.bound_frozen = False  # v0.2.9 contract: a scalar/list kernel is non-frozen (A5: frozen <=> an Array param)
        return data
    binding.tabled = True
    row = table.get(binding.name)
    if row is None:
        binding.row_problem = f"WASM ABI mismatch: the module's `exports` table has no row for `{binding.name}` (rows: {sorted(table)})"
        return None
    binding.row = row
    binding.bound_frozen = row["frozen"]
    return data


def _list_use_verdict(binding: WasmBinding) -> str | None:
    """Whether the server path can honour this kernel's list use, and the bind-time drift guard (spine 2.7a
    §1.9 row 713, §1.10). A tabled row decides, frozen or not: an escaping row (`mutates_reason` set) is never
    bound in server mode -- the ONE disposition of a `py and Err` kernel in the wrapper is the Python body.
    The Python check is the COMPARATOR: `not py and Ok` (Python refuses, the module narrows) or `Ok and
    mutates does not cover PY` is `read-back-mismatch` -- loud, once, at bind; never a silent narrowing. A
    NARROWED frozen row (Q-2 = a: BASE byte-identical until #493b) must moreover EQUAL Python's set, so the
    row's W the wrapper binds IS BASE's set (review r1 B1 + its backlog note). A CONSERVATIVE frozen row (an
    escape reason, e.g. a 2-D `a.shape` read) proves nothing narrower, so it keeps Python's verdict and BASE's
    set; a table-less module keeps Python's verdict."""
    row = binding.row
    if not binding.tabled or row is None:
        return binding.list_use_problem
    if row["mutates_reason"] is not None:
        py = f"; the Python check: {binding.list_use_problem}" if binding.list_use_problem else "; the Python check admits it"
        return f"the module's exports row names an escape ({row['mutates_reason']}){py}"
    names = [n for n, _ in binding.params]
    py_set = {i for i, n in enumerate(names) if n in binding.mutated_params}
    if binding.list_use_problem is not None:
        return (f"read-back-mismatch: the Python check refuses ({binding.list_use_problem}) but the module's exports "
                f"row narrows the write-back to {row['mutates']} (a compiler/Python drift; the Python body runs)")
    if not set(row["mutates"]) >= py_set:
        return (f"read-back-mismatch: the module's exports row writes back {row['mutates']} but the Python check "
                f"says {sorted(py_set)} is mutated (a compiler/Python drift; the Python body runs)")
    return None


def _bind_lanes(binding: WasmBinding) -> None:
    """Bind W and the call descriptors ONCE (spine 2.7a §1.8): a tabled row -> W = `effective_write_back(row,
    None)` (the row; the drift guard already proved it covers Python's set, and EQUALS it on a narrowed frozen
    row, so a frozen binding's W is BASE's), the row's descriptors (`ServerKernel.call` gets None = the row's);
    a conservative frozen row -> W = the Python set (BASE, Q-2 = a); a table-less module -> W = the Python
    `mutated_params` (v0.2.9), the annotation descriptors."""
    from .runtime import array_param_spec, effective_write_back

    names = [n for n, _ in binding.params]
    py_wb = [i for i, n in enumerate(names) if n in binding.mutated_params]
    row = binding.row
    if binding.tabled and row is not None:
        binding._types = list(row["params"])
        binding._call_types, binding._call_ret = None, None
        wb = sorted(effective_write_back(row, None))
    else:
        binding._types = [t for _, t in binding.params]
        binding._call_types, binding._call_ret = binding._types, binding.return_type
        wb = py_wb
    binding._wb = tuple(wb)
    binding._array_out = frozenset(i for i in wb if array_param_spec(binding._types[i]) is not None)


_warned_no_runtime = False
_warn_lock = threading.Lock()  # the once-flag's check-and-set is atomic (a 2-thread probe emitted 2 warnings before)


def _warn_if_no_runtime(binding: "WasmBinding", why_not: str) -> None:
    """LOUD, once-per-process: if `@wasm` degraded to the Python path SOLELY because the wasm
    runtime (wasmtime) is absent, say so -- a silent no-speedup is the footgun that made users
    think `@wasm` was broken. wasmtime is a CORE dependency, so this fires only on a stripped /
    partial install. PRECISE by construction: `why_not` is `NO_RUNTIME_WHY` only when a usable
    artifact is bound AND the signature is inside the FFI grammar AND the list use is honourable
    (`_server_capability` probes wasmtime LAST) -- i.e. the kernel WOULD run server-side and
    reinstalling wasmtime is the fix. A genuine fallback (no artifact, non-compilable kernel, FFI
    grammar, list use) never reaches here, whether or not wasmtime happens to be installed."""
    global _warned_no_runtime
    if why_not != NO_RUNTIME_WHY:
        return  # degraded for some OTHER reason -- reinstalling wasmtime cannot help; stay quiet
    with _warn_lock:
        if _warned_no_runtime:
            return
        _warned_no_runtime = True
    # S6: ONE warning, not two. This once-per-process runtime warning carries the I6 coded fields (kernel,
    # `[reason=no-wasmtime]`, the strict switch) and claims that kernel's (source sha256, reason) once-key,
    # so its first call adds no second WARNING. Later no-wasmtime kernels warn once each at first call (I6).
    with _FALLBACK_LOCK:
        _FALLBACK_NOTED.add(_fallback_key(binding, "no-wasmtime"))
        binding._noted = binding.fallback_reason
    log.warning(
        "pythscribe: `%s` fell back to plain Python [reason=no-wasmtime]: the wasm runtime (wasmtime) is not "
        "available, so `@wasm` kernels run as plain Python with NO speedup. wasmtime ships with pythscribe -- "
        "reinstall with `pip install --upgrade pythscribe` (or `pip install wasmtime`). Run `pyths doctor` to "
        "check. Use @wasm(mode=\"server\") or PYTHSCRIBE_MODE=server to make this fatal.",
        binding.qualname or binding.name)


def resolve_mode(binding: WasmBinding, requested: str) -> None:
    """ONE authority for the three modes; sets binding.mode / mode_reason / server."""
    binding.requested_mode = requested
    wasm_bytes = _bind_row(binding)  # spine 2.7a: the ONE read of the module's lane truth (NC-Z9 runs in its reader)
    if requested == "fallback":
        binding.mode, binding.mode_reason = "fallback", "requested"
        _set_fallback(binding, "opt-out-mode-fallback")
        return
    if requested == "browser":  # no server probe at all: nothing is compiled that will not be used
        if binding.artifact is None:
            raise ModeError(f"`{binding.name}`: mode 'browser' requested but no usable artifact ({binding.artifact_status})")
        binding.mode, binding.mode_reason = "browser", "requested (direct calls run the Python body; adapters run the artifact in the tab)"
        _set_fallback(binding, "opt-out-mode-browser")
        return
    server, why_not = _server_capability(binding, wasm_bytes)
    if server is not None:
        _bind_lanes(binding)
    if requested == "server":
        if server is None:
            raise ModeError(f"`{binding.name}`: mode 'server' requested but unavailable: {why_not}")
        binding.server, binding.mode_reason, binding.mode = server, "requested", "server"  # server FIRST: a reader seeing mode==server always sees it bound
        _set_fallback(binding, None)
        return
    # auto
    if server is not None:
        binding.server, binding.mode_reason, binding.mode = server, "auto: artifact + wasmtime + FFI grammar", "server"  # server before mode (free-threaded safe)
        _set_fallback(binding, None)
    elif binding.artifact is not None:
        binding.mode, binding.mode_reason = "browser", f"auto: artifact bound, server path unavailable ({why_not})"
        _set_fallback(binding, _why_reason(why_not))
        _warn_if_no_runtime(binding, why_not)  # ONLY here: an artifact is bound, so wasmtime can be the sole blocker
        log.info("pythscribe: `%s` mode=browser (%s)", binding.name, why_not)
    else:
        # no artifact at all: reinstalling wasmtime cannot change this outcome -> never the runtime warning
        binding.mode, binding.mode_reason = "fallback", f"auto: {why_not}"
        _set_fallback(binding, _status_reason(binding) or "no-artifact")


def _apply(fn: Callable[..., Any], *, artifact: str | os.PathLike | None, mode: str | None, fuel: int | None,
           signature: Any = None) -> Callable[..., Any]:
    if not inspect.isfunction(fn):
        raise StaticDecorationError(f"@wasm expects a plain Python function, got {fn!r}")
    requested = _requested_mode(mode)
    # THE one read of the function's executable state at decoration (`_kernel_validity` rule 1): the kernel text is
    # located from THIS observation's code and the binding is validated against this observation, so the pair is
    # never (text of one code, observation of another), whatever another thread stores into `fn.__code__` meanwhile
    # (a store after this read is a change the wrapper's per-call `holds` sees, as at any later call)
    late = _kv._fault() == "decoration_observe_late"  # control: the text located first, the observation taken after
    obs = None if late else _kv.observe(fn)
    code = fn.__code__ if late else _kv.code_of(obs)
    try:
        loc: Located | None = locate(fn, code)
    except SourceUnavailable as e:
        if artifact is not None:
            raise ArtifactNotFoundError(
                f"`{fn.__name__}`: explicit artifact {artifact!s} cannot be verified: {e}"
            ) from e
        # INFO here: the ONE coded WARNING (reason `unreadable-source`) fires at the first call (I6)
        log.info("pythscribe: %s; running the Python fallback", e)
        loc = None

    if loc is None:
        info, status = None, "unreadable-source"
    elif requested == "fallback":
        # PYTHSCRIBE_MODE=fallback is the SAME authority as PYTHSCRIBE_DISABLE_ARTIFACTS:
        # nothing is bound, so adapters fall back too. An EXPLICIT artifact= must still
        # exist and verify (a decoration that names a target never silently no-ops).
        if artifact is not None:
            resolve(code.co_filename, fn.__name__, loc.source_sha256, explicit=artifact)
        info, status = None, "disabled"
    else:
        info, status = resolve(code.co_filename, fn.__name__, loc.source_sha256, explicit=artifact)
    sig = signature_texts(loc.node) if loc else (None, None)
    binding = WasmBinding(
        name=fn.__name__,
        source_file=Path(code.co_filename),
        kernel_source=loc.kernel_source if loc else None,
        source_sha256=loc.source_sha256 if loc else None,
        artifact=info,
        artifact_status=status,
        python_fn=fn,
        qualname=getattr(fn, "__qualname__", fn.__name__),
        params=sig[0],
        return_type=sig[1],
        positional_only=positional_only_signature(loc.node) if loc else None,
        fuel=_requested_fuel(fuel),
    )
    if loc is not None:
        from .runtime import mutated_list_params, unsupported_list_use

        binding.mutated_params = mutated_list_params(loc.node)
        binding.list_use_problem = unsupported_list_use(loc.node)
        binding.kernel_obs = _kv.observe(fn) if late else obs
    if signature is not None:
        from ._static import engine_signature_problem
        from .artifacts import resolve_engine

        params = list(inspect.signature(fn).parameters)
        problem = engine_signature_problem(signature, params[0] if params else None)
        if problem is not None:
            raise StaticDecorationError(f"`{fn.__name__}`: {problem}")
        binding.engine_signature = signature
        if loc is not None:
            binding.engine_artifact = resolve_engine(code.co_filename, fn.__name__, loc.source_sha256)
    resolve_mode(binding, requested)

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        # compile-on-first-call: the first time an `auto` kernel with no pre-built artifact is
        # called, try to compile+bind the server path (once). Never touches import time.
        # B1 check-once: the steady state pays main's two attribute checks, one reason compare on the
        # Python path, and ONE thread-local tuple write inside `_py`/`_srv` (I2). No dict, no lock, no frame.
        # spine M4 R-A1-6 (advisory, check-once): one WasmGranularityWarning per function when called per row from
        # a pandas / polars dispatch loop; after it fires the cost is this one attribute read
        if not getattr(binding, "_pyths_granularity_warned", False):
            _granularity.warn_once(binding, binding.name)
        compiled = 0
        if binding.mode != "server" and not binding._jit_attempted:
            compiled = binding.ensure_compiled()
        # G-A1 (review m3b r1 B1/B2), PER CALL on the lane that runs the lowered bytes, whatever mode was
        # requested: the inline mirror of `_binding_proof.stale` (no extra frame, A.7a B1) -- `is` tests of the
        # objects the last proof read (each lowered name by CPython's LOAD_GLOBAL rule, the type of each module whose
        # attributes the kernel reads, each such attribute). Any change (or a pending check, or a standing refusal)
        # takes the slow path, which re-proves and demotes (auto) or raises (explicit).
        if binding.mode == "server" and not _kv_holds(binding.kernel_obs, binding.python_fn):
            # the raw function is no longer the one the bound kernel was compiled from (`_kernel_validity`): CPython
            # runs it as it is now, so this call runs the CPython body (an explicit mode raises)
            return binding._stale_code_python(args, kwargs, compiled)
        if binding.mode == "server":
            st = binding._shadow_state  # read ONCE: the snapshot and its verdict are one object (B-r2-1)
            stale = st is None
            if not stale:
                snap = st[0]
                g, b = snap[0], snap[1]  # the namespaces the proof itself read
                for n, v in snap[2]:
                    r = g.get(n, _ABSENT)
                    if r is _ABSENT:
                        r = b.get(n, _ABSENT)
                    if r is not v:
                        stale = True
                        break
                else:
                    for m, t in snap[3]:
                        if _TYPE(m) is not t:
                            stale = True
                            break
                    else:
                        for d, a, v in snap[4]:
                            if d.get(a, _ABSENT) is not v:
                                stale = True
                                break
            if (not stale and st[1] is None) or not binding._shadow_python(stale, st):
                return binding._srv(args, kwargs, compiled)
            if binding.mode == "server":  # shadowed after the first call: this call runs the CPython body
                return binding._py(args, kwargs, compiled, "kernel-not-compilable")
        if binding._noted is not binding.fallback_reason:  # I6: noted once per (binding, reason)
            _note_fallback(binding)
        return binding._py(args, kwargs, compiled)

    wrapper.__pythscribe__ = binding  # type: ignore[attr-defined]
    return wrapper


class _WasmPandasEngine:
    """`wasm.__pandas_udf__` (spine M3, A0-P §2.1): pandas' execution-engine protocol. pandas never checks
    `isinstance(..., BaseExecutionEngine)`; it reads `__pandas_udf__` and calls `.map(...)` / `.apply(...)` with
    keyword arguments, so this plain class (no pandas import, R-A1-2) is the protocol object. `map` runs the K1
    engine (`pythscribe.data.engine.pandas_map`); `apply` (the K2 row kernel) is spine M4."""

    @staticmethod
    def map(data: Any, func: Any, args: tuple, kwargs: dict, decorator: Any, skip_na: bool) -> Any:
        from .data.engine import pandas_map

        return pandas_map(data, func, args, kwargs, decorator, skip_na)

    @staticmethod
    def apply(data: Any, func: Any, args: tuple, kwargs: dict, decorator: Any, axis: Any) -> Any:
        from .data.engine import pandas_apply

        return pandas_apply(data, func, args, kwargs, decorator, axis)


def _wrapper_role(fn: Any) -> bool:
    """Spine M3 (R-A1-1 steps 4-5, N-3, I-8): `wasm(f)` is the WRAPPER role -- it returns a `WasmUdf` -- for a
    lambda, or for a `def` whose located node (the def at `co_firstlineno`, read by the same source mechanism the
    static check uses) carries NO decorator: `f = wasm(f)`, `wasm(g)` inside a pipeline. A decorated def keeps the
    shipped path verbatim (`_apply` -> `_static.locate`: the literal `@wasm` is the decorator role; every other
    form raises `StaticDecorationError` exactly as shipped). An unreadable source keeps the shipped decorator path
    (its R1/B4a fallback; the spec's `role-undetermined` arm lands with the 2.7 boundary)."""
    if not inspect.isfunction(fn):
        return False
    if fn.__name__ == "<lambda>":
        return True
    import ast
    import linecache

    code = fn.__code__
    if not code.co_filename or (code.co_filename.startswith("<") and not code.co_filename.startswith("<ipython")):
        return False
    lines = linecache.getlines(code.co_filename, fn.__globals__)
    if not lines:
        return False
    try:
        tree = ast.parse("".join(lines), code.co_filename)
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == fn.__name__:
            first = min([d.lineno for d in node.decorator_list] + [node.lineno])
            if first == code.co_firstlineno:
                return not node.decorator_list
    return False


def wasm(
    fn: Callable[..., Any] | None = None,
    *,
    artifact: str | os.PathLike | None = None,
    mode: str | None = None,
    fuel: int | None = None,
    fallback: str | None = None,
    skip_nulls: bool = True,
    signature: Any = None,
):
    """Decorate a module-level numeric kernel. `@wasm` and `@wasm(artifact=<dir>, mode=<server|
    browser|fallback>, fuel=<int>)` are the only admitted forms (see `_static`). `fuel` meters
    the server path (untrusted / LLM-generated code): execution past the budget traps. Fuel is
    OPT-IN: without `fuel=` (or PYTHSCRIBE_FUEL) the server path runs UNMETERED, i.e. an
    unbounded loop runs unbounded -- always set a budget for code you did not write.

    Spine M3: `wasm` is also the data engine. `s.map(f, engine=wasm)` runs `f` as a K1 element kernel over the
    Series (one batch crossing per chunk); `wasm(f)` on an undecorated function (or a `@wasm` one) returns a
    `WasmUdf` that maps element-wise over a pandas / polars Series (`pl.col("x").map_batches(wasm(f))`);
    a kernel that cannot be COMPILED runs the CPython oracle with a `WasmEngineFallbackWarning` BY DEFAULT
    (`fallback="python"`, plan §9; never a data refusal, which always raises), and `wasm(fallback="raise")` refuses
    it instead (`WasmEngineRefusal`); `skip_nulls` is polars' D-9 null rule. `fuel` is per row on the engine path.

    Spine M4: `df.apply(g, axis=1, engine=wasm)` runs a ROW kernel `g(row) -> T` (its constant-key fields
    `row["a"]` / `row.a` are the batch lanes, N-4). `@wasm(signature={"row": {col: dtype}})` is its AOT form:
    `python -m pythscribe.build` then builds the engine module, which `engine=wasm` reuses (no compile)."""
    if fallback is not None:
        # r2 S2: the option is validated on EVERY path (the decorator factory used as `engine=wasm(fallback=...)`
        # included) by the engine's ONE validator, at the call that names it
        from .data.engine import _fallback_mode

        _fallback_mode(fallback)
    if fn is None:

        def deco(f: Callable[..., Any]) -> Callable[..., Any]:
            if isinstance(getattr(f, "__pythscribe__", None), WasmBinding) or _wrapper_role(f):
                from .data.engine import udf_for

                return udf_for(f, fallback=fallback, skip_nulls=skip_nulls, fuel=fuel)
            return _apply(f, artifact=artifact, mode=mode, fuel=fuel, signature=signature)

        deco.__pandas_udf__ = _WasmPandasEngine  # type: ignore[attr-defined]
        deco.__pythscribe_options__ = {"fallback": fallback, "skip_nulls": skip_nulls, "fuel": fuel}  # type: ignore[attr-defined]
        return deco
    if isinstance(getattr(fn, "__pythscribe__", None), WasmBinding) or _wrapper_role(fn):
        from .data.engine import udf_for

        return udf_for(fn, fallback=fallback, skip_nulls=skip_nulls, fuel=fuel)
    return _apply(fn, artifact=artifact, mode=mode, fuel=fuel, signature=signature)


wasm.__pandas_udf__ = _WasmPandasEngine  # type: ignore[attr-defined]
wasm.__pythscribe_options__ = {"fallback": None, "skip_nulls": True, "fuel": None}  # type: ignore[attr-defined]


def binding_of(fn: Callable[..., Any]) -> WasmBinding:
    b = getattr(fn, "__pythscribe__", None)
    if not isinstance(b, WasmBinding):
        raise TypeError(f"{fn!r} is not a @wasm function")
    return b
