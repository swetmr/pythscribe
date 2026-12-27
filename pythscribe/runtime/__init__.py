"""pythscribe.runtime -- the SERVER path (v0.2.5 M1.5): a `@wasm` kernel's compiled `.wasm`
run IN-PROCESS in plain CPython under wasmtime-py, inside a capability sandbox.

    from pythscribe.runtime import ServerKernel, Sandbox
    k = ServerKernel.from_artifact(binding.artifact, sandbox=Sandbox(fuel=50_000_000))
    r = k.call("edit_distance", ["list[int]", "list[int]"], [a_codes, b_codes], return_type="int")

ONE buffer channel. Lists cross the boundary in the compiler's OWN list layout, exactly as
the browser shim `pythscribe/ffi/list_buffer.mjs` lays them out (the declared binding K7):

    ptr -> [len:i32 LE][cap:i32 LE][elements...]   i64 for list[int], f64 for list[float], i32 for list[bool]

Every allocation THIS channel, the shim and the glue make goes through ONE aligned-allocation rule
(W1 #509/#504: `_Instance._alloc8` here, `__pyAlloc8` in settle_call.js there: align the bump pointer up to
8, then request the size rounded up to 8), and the compiler emits an 8-aligned heap base; the 8-byte
alignment of the element block is still ASSERTED (the invariant's tripwire); a stale `__ovf` is cleared at call
entry and an overflow after the call is REFUSED (OverflowError -- there is no JS twin on
this path, so nothing re-runs the call at arbitrary precision); the heap pointer is restored
in `finally`. `tests/pythscribe/test_runtime.py` pins this module's layout constants to the
shim's AND proves both channels write byte-identical linear memory for the same list.

The sandbox is STRUCTURAL, not a flag: the only host functions the linker ever defines are
the codegen's `math.*` f64 functions (`_jsmath`, JS semantics). There is no WASI object on
this path -- a module that imports `wasi_snapshot_preview1.fd_write` (or anything else) is
refused at link time (SandboxViolation), before a single instruction runs. Fuel metering
(`Sandbox(fuel=N)`) bounds execution: an unbounded loop traps with FuelExhausted. A memory
cap bounds linear memory. Nothing here can reach the filesystem, the network or the
environment on the kernel's behalf, because nothing here is wired to them.

Fuel is OPT-IN per kernel (`@wasm(fuel=N)`, `PYTHSCRIBE_FUEL`, `Sandbox(fuel=N)`): the default
`Sandbox()` is unmetered, so a trusted kernel pays nothing; for untrusted / generated code you
MUST set a budget -- without one an unbounded loop runs unbounded (no epoch interrupt is armed).

Threads: each Python thread gets its OWN Store + Instance (own linear memory) of the shared
compiled Module, so N threads run N WASM instances with no shared state; wasmtime-py's
ctypes bridge releases the GIL for the duration of the WASM call, which is what makes the
GIL-free fan-out real (measured, not asserted -- see the full-features notebook).
"""
from __future__ import annotations

import atexit
import hashlib
import inspect
import struct
import threading
import time
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from ..artifacts import ArtifactInfo
from ._jsmath import HOST_MATH

__all__ = [
    "ServerKernel",
    "Sandbox",
    "CallResult",
    "RuntimeUnavailable",
    "SandboxViolation",
    "FuelExhausted",
    "WasmTrap",
    "WasmRefused",
    "ReprMismatch",
    "frozen_bit_problem",
    "ServerFfiError",
    "PythscribeAliasingError",
    "WritebackLengthDrift",
    "Finding",
    "BoundaryFinding",
    "effective_write_back",
    "check_buffer_aliasing",
    "wasmtime_available",
    "AbiMismatchError",
    "LAYOUT_VERSION",
    "HEADER_BYTES",
    "ELEM_BYTES",
    "HOST_MODULE",
    "HOST_FUNCTIONS",
]

# --- the declared binding (K7): must equal pythscribe/ffi/list_buffer.mjs -------------------
LAYOUT_VERSION = "pyths-0.2.4-list-v1"
HEADER_BYTES = 8
ELEM_BYTES = {"list[int]": 8, "list[float]": 8, "list[bool]": 4}
_ELEM_FMT = {"list[int]": "q", "list[float]": "d", "list[bool]": "i"}
SCALAR_PARAMS = frozenset({"int", "float", "bool", "str"})
SCALAR_RETURNS = frozenset({"int", "float", "bool", "None", "str", "str | None"})
# A.4 (spec 22-10-26-lib-a4-string-subset, D-A3 / R-A4-10 / R-A4-11): a `str` crosses the scalar boundary as
# `[u32 len][UTF-8 bytes]` in BOTH directions; a `str | None` return is the address 0 for None. The spellings a
# signature may carry for the optional str return (the annotation text, the `exports` row) normalise to ONE.
STR_RETURN_SPELLINGS = {"str": "str", "str | None": "str | None", "None | str": "str | None",
                        "Optional[str]": "str | None", "typing.Optional[str]": "str | None"}


def normalize_return_type(t: Any) -> Any:
    """The ONE normaliser of a str return spelling (every other descriptor is returned unchanged)."""
    return STR_RETURN_SPELLINGS.get(t, t) if isinstance(t, str) else t

# The ONE exact-type predicate (#493a requirements A4, "ONE owner, three callers"). Whichever of
# #493a M2, the full-Unicode spec's MU3 and the data-engine spine's M2 lands first creates it HERE
# with the FULL table; spine M2 landed first, so this is #493a A4's text verbatim. The keys are the
# descriptor STRINGS the marshaller passes (never type objects). It never uses `isinstance`: an
# `IntEnum` member or `True` is not an exact `int`, `numpy.float64` is not an exact `float`, a
# `StrEnum` member is not an exact `str`. Callers import `pythscribe.runtime._non_exact`; a copy or
# a partial table anywhere else under `pythscribe/` is a defect (#493a NC47, spine V-XU5-1 (d)).
EXACT = {"int": int, "float": float, "bool": bool, "str": str}
EXACT_ELEM = {"list[int]": int, "list[float]": float, "list[bool]": bool, "list[str]": str}


def _non_exact(t: str, v: Any) -> bool:
    """True iff `v` is NOT exactly the descriptor `t`'s representation.

    Scalar descriptor: `type(v) is not EXACT[t]`. List descriptor: the container first
    (`type(v) is list`), then builtin iteration over the elements (`set(map(type, v)) <=
    {EXACT_ELEM[t]}`)."""
    if t in EXACT_ELEM:
        return type(v) is not list or not set(map(type, v)) <= {EXACT_ELEM[t]}
    return type(v) is not EXACT[t]

# The `__err_code` channel (the compiler's WASM error model). A kernel that `raise`s / fails an
# `assert` / indexes out of bounds SETS the exported `__err_code` global and RETURNS a sentinel;
# every host must check it after the call and raise, or the sentinel surfaces as a value (the
# silent-wrong-value class -- issue #508: this server path had no check at all). The code->name map
# is PINNED to its single source of truth -- `pyths_hir::wasm_analysis::exception_code` -- together
# with `bridge.rs __ERROR_NAMES` (the js+wasm glue) and `list_buffer.mjs ERROR_NAMES` (the browser
# shim) by `tests/pythscribe/test_server_err_code_508.py` (a one-sided edit goes RED). Codes 1-9 are
# the fixed builtins (injective: F-EXC-2 split `Exception` 8 from `RuntimeError` 7; 9 = OverflowError,
# reserved for #493); codes >= 100 are per-module CUSTOM exception classes whose names live only in
# the glue's table (the server path cannot see them) -> a generic `Exception` carrying the code.
from . import status as _status
from .status import ERROR_NAMES  # the ONE authority's table, re-exported (pinned by test_server_err_code_508)

# M2a-3/M2b: parse an `Array[dtype]` / `Array[dtype, ndim]` annotation to its
# (dtype, ndim), ndim ∈ {1, 2} (1-D default; 2-D C-contiguous row-major, M2b).
# Any other spelling (ndim>2, unknown dtype, malformed) → None, so the caller
# refuses it loudly. The normalization is single-sourced in the leaf marshalling
# library (`array_buffer.array_param_spec`, N3 unification) so the server runtime,
# the FFI grammar and the browser glue can never drift apart.
from . import array_buffer as _ab
from .array_buffer import array_param_spec  # re-exported for `pythscribe.runtime.array_param_spec`

# M2.1 (spec 13-09-26 §5.6): the ONE ABI authority. Imported AFTER LAYOUT_VERSION is bound above
# (abi.expected_layouts() reads it lazily from this module -- the K7 home is unchanged).
from . import abi as _abi
from .abi import AbiMismatchError


def array_param_dtype(param_type: str) -> str | None:
    """dtype spelling for an admitted `Array[dtype, 1|2]` param, else None."""
    spec = array_param_spec(param_type)
    return None if spec is None else spec[0]


# --- caller-side buffer-aliasing guard (issue #494) ----------------------------------------
# ONE total address primitive via the C buffer API. `PyObject_GetBuffer(obj, &view,
# PyBUF_INDIRECT)` returns the exporter's data pointer + shape/strides/suboffsets for ANY
# buffer-protocol object -- writable OR read-only, contiguous OR STRIDED, NumPy or not, ctypes
# array, `bytes`, `bytearray`, `memoryview` (incl. an offset or strided slice). From those we
# compute the memory FOOTPRINT (the `numpy.byte_bounds` rule) so a strided view's true span is
# covered. INDIRECT (not the earlier SIMPLE) matters because a STRIDED view can reach the
# aliasing check through the LIST sink: `_pack_list` iterates ANY int/float sequence, so a
# strided `memoryview`/ndarray view passes as a read-only `list[...]` input and would otherwise
# get "no extent" under SIMPLE and alias a mutated out-buffer SILENTLY.
#
# The list sink admits sequences BEYOND buffers, so the SINK's input domain is bounded to what
# this authority can reason about. `_pack_list` marshals through the object's OWN
# `__len__`/`__iter__`/`__getitem__`, so the admission (`_admit_list_arg` below) binds THAT SAME
# channel: when any out-param is mutated, a `list[...]` argument is admitted IFF (a) it is an
# EXACT `list`/`tuple`/`range` (C-level iteration over Python objects: cannot reference a
# foreign byte buffer), or (b) it is a buffer-protocol object built on one of the builtin
# buffer types whose sink slots AND buffer-protocol slots (`__buffer__`/`__release_buffer__`)
# are UNOVERRIDDEN (so its iteration reads exactly the storage the address authority sees)
# AND is extent-addressable. Anything else -- a `list` subclass, an
# `__array__` wrapper (`__array__` may return a COPY while `__getitem__` reads live memory, so
# `np.asarray` cannot make it sound), a generic Sequence -- is REFUSED LOUDLY, never marshalled
# to a silent independent copy. The old NumPy `byte_bounds` / `frombuffer` / `shares_memory` /
# exporter-identity tiers and the `__array__` admission tier are gone.
import array as _array
import ctypes as _ctypes
import sys as _sys


class _Py_buffer(_ctypes.Structure):
    _fields_ = [
        ("buf", _ctypes.c_void_p),
        ("obj", _ctypes.c_void_p),
        ("len", _ctypes.c_ssize_t),
        ("itemsize", _ctypes.c_ssize_t),
        ("readonly", _ctypes.c_int),
        ("ndim", _ctypes.c_int),
        ("format", _ctypes.c_char_p),
        ("shape", _ctypes.POINTER(_ctypes.c_ssize_t)),
        ("strides", _ctypes.POINTER(_ctypes.c_ssize_t)),
        ("suboffsets", _ctypes.POINTER(_ctypes.c_ssize_t)),
        ("internal", _ctypes.c_void_p),
    ]


# PyBUF_INDIRECT = PyBUF_STRIDES | 0x0100 = 0x0118: request shape + strides + suboffsets,
# read-only, WITHOUT PyBUF_FORMAT. Dropping FORMAT matters: with FORMAT set, GetBuffer raises
# for a FORMAT-unrepresentable dtype (e.g. datetime64 -> "cannot include dtype 'M'") on a
# buffer that IS addressable -- which would return None where the footprint is well-defined.
# 0x118 gives the address + shape/strides/suboffsets (itemsize is filled regardless of FORMAT).
_PyBUF_INDIRECT = 0x118
try:
    _PyObject_GetBuffer = _ctypes.pythonapi.PyObject_GetBuffer
    _PyObject_GetBuffer.argtypes = [_ctypes.py_object, _ctypes.POINTER(_Py_buffer), _ctypes.c_int]
    _PyObject_GetBuffer.restype = _ctypes.c_int
    _PyBuffer_Release = _ctypes.pythonapi.PyBuffer_Release
    _PyBuffer_Release.argtypes = [_ctypes.POINTER(_Py_buffer)]
    _PyBuffer_Release.restype = None
    _PyErr_Clear = _ctypes.pythonapi.PyErr_Clear
    _PyErr_Clear.argtypes = []
    _PyErr_Clear.restype = None
except Exception:  # pragma: no cover - pythonapi is always present on CPython
    _PyObject_GetBuffer = None


def _buffer_extent(obj: Any) -> "tuple[int, int] | None":
    """The half-open byte interval `(start_address, nbytes)` covering `obj`'s ENTIRE memory
    footprint -- including a STRIDED view's real span (the `numpy.byte_bounds` rule) -- or None
    when `obj` is not a directly addressable buffer: a plain `list`/int/None (GetBuffer raises),
    or a PIL-style indirect buffer whose `suboffsets` is non-NULL (genuinely not a flat address
    range). An EMPTY buffer is addressable with `nbytes == 0` (it overlaps nothing, but it IS
    something the authority can reason about, so admission must not refuse it). TOTAL and
    NumPy-free, so two buffers alias iff their footprints intersect, independent of
    dtype/shape/value/writability."""
    if _PyObject_GetBuffer is None:  # pragma: no cover
        return None
    view = _Py_buffer()
    try:
        # ctypes re-raises the exception GetBuffer sets for a NON-buffer (TypeError on a list).
        rc = _PyObject_GetBuffer(_ctypes.py_object(obj), _ctypes.byref(view), _PyBUF_INDIRECT)
    except Exception:
        return None
    if rc != 0:  # pragma: no cover - defensive: a build that returns -1 without ctypes raising
        _PyErr_Clear()
        return None
    try:
        if view.suboffsets:  # non-NULL -> indirect (PIL-style): not a flat addressable range
            return None
        buf = int(view.buf or 0)
        length = int(view.len)
        if length == 0:
            return buf, 0  # addressable, overlaps nothing (`_buffers_overlap` requires nbytes > 0)
        ndim = int(view.ndim)
        itemsize = int(view.itemsize) or 1
        if ndim == 0 or not view.strides or not view.shape:
            return buf, length  # scalar, or C-contiguous (len IS the footprint; strides NULL)
        low = high = buf  # byte_bounds: accumulate the min/max byte the strided view can touch
        for i in range(ndim):
            stride, n = int(view.strides[i]), int(view.shape[i])
            if stride >= 0:
                high += stride * (n - 1)
            else:  # NEGATIVE stride (a reversed view): extends the LOW bound, not the high
                low += stride * (n - 1)
        return low, (high + itemsize) - low
    finally:
        _PyBuffer_Release(_ctypes.byref(view))


def _resolve_extent(obj: Any) -> "tuple[int, int] | None":
    """`_buffer_extent(obj)`, but also resolving an `__array__`-exporting WRAPPER (e.g.
    `pandas.Series(x, copy=False)`) that does not itself export the buffer protocol: `np.asarray`
    hands back the underlying array (sharing memory for a no-copy wrapper), whose footprint IS
    addressable. Returns None for a genuine non-buffer / non-array object (a plain `list`, a
    user `Sequence` wrapper). NumPy stays OPTIONAL (the `__array__` tier is skipped when absent).

    This is EXTRA overlap DETECTION inside `_buffers_overlap` only -- NEVER an admission path:
    `__array__` may return a COPY while the wrapper's `__getitem__`/`__iter__` read live memory,
    so a disjoint `np.asarray` footprint proves nothing about what the list sink will read. The
    list-sink admission is `_admit_list_arg`, which does not consult `__array__` at all."""
    e = _buffer_extent(obj)
    if e is not None:
        return e
    if hasattr(type(obj), "__array__"):
        try:
            import numpy as _np
            return _buffer_extent(_np.asarray(obj))
        except Exception:
            return None
    return None


def _buffers_overlap(a: Any, b: Any) -> bool:
    """True when `a` and `b` are the SAME object or share (overlapping) backing memory, decided
    EXACTLY by memory-footprint overlap (`_resolve_extent`): distinct allocations and disjoint
    slices (`mv[:2]` / `mv[2:]`) are NOT over-refused, while ANY true overlap -- `x[:]`, a
    partial slice, a STRIDED view of the buffer (`x[::2]`), two DIFFERENT exporter objects over
    one `bytearray`, or an `__array__` wrapper (`pandas.Series(x, copy=False)`) over the buffer
    -- IS refused, regardless of dtype, shape, value, writability, or NumPy's presence. (Two
    interleaved strided views `x[::2]`/`x[1::2]` share no element but do share a byte range, so
    this refuses them -- conservative/loud, never silently wrong.) When an operand is neither an
    addressable buffer nor an array-exporting wrapper (e.g. a `list`), only object identity can
    alias it, so `a is b` above is the complete rule for that case and this returns False."""
    if a is b:
        return True
    ea, eb = _resolve_extent(a), _resolve_extent(b)
    if ea is None or eb is None:
        return False  # a non-buffer (list) / indirect operand: only identity (handled) aliases it
    (sa, na), (sb, nb) = ea, eb
    return na > 0 and nb > 0 and sa < sb + nb and sb < sa + na  # half-open intervals intersect


# --- list-sink ADMISSION (issue #494, the root) ------------------------------------------------
# `_pack_list` reads its argument through exactly three slots: `len(a)` (`__len__`) and
# `enumerate(a)` (`__iter__`, or the `__getitem__` sequence fallback when a type has no
# `__iter__` -- e.g. a ctypes array). The admission below binds THAT channel, so the invariant
# is: admitted => (its iteration reads exactly the storage the address authority addressed)
# OR (it cannot alias a foreign buffer at all).
#
# Rule (b) rests on TWO readers agreeing on one storage: the MARSHALLER reads through the
# iteration slots, the AUTHORITY (`_buffer_extent`) reads through the BUFFER PROTOCOL
# (`PyObject_GetBuffer` -> `bf_getbuffer` / `bf_releasebuffer`, which a Python subclass
# overrides via PEP 688's `__buffer__` / `__release_buffer__`, 3.12+). Those are DIFFERENT
# channels, so the identity "iteration storage == addressed storage" holds only while NEITHER
# channel is overridden ahead of the builtin base: an overriding `__buffer__` can hand the
# authority a DECOY view (disjoint from the out) while the inherited `__iter__` still reads the
# real -- aliased -- storage; an overriding `__release_buffer__` runs arbitrary Python between
# the authority's address read and the marshaller's iteration (it can resize/relocate the very
# storage it just certified). Hence two slot sets, kept SEPARATE because they name different
# readers: `_LIST_SINK_SLOTS` is what the marshaller reads, `_BUFFER_PROTO_SLOTS` is what the
# authority reads. Both must be unoverridden for (b) to be sound. (On < 3.12 a class-level
# `__buffer__` is an inert attribute; refusing it there is the conservative, loud direction.)
_EXACT_CONTAINERS = (list, tuple, range)  # EXACT types only: a subclass may override a slot
_LIST_SINK_SLOTS = ("__iter__", "__getitem__", "__len__")
_BUFFER_PROTO_SLOTS = ("__buffer__", "__release_buffer__")
# The raw `type` descriptors, so the MRO / per-class dict we inspect is the one CPython's own
# special-method lookup (`_PyType_Lookup`) walks -- a metaclass cannot answer for them.
_type_mro = type.__dict__["__mro__"].__get__
_type_dict = type.__dict__["__dict__"].__get__


def _safe_buffer_bases() -> "tuple[type, ...]":
    """The builtin buffer types whose sink slots are C-level reads of the SAME storage
    `PyObject_GetBuffer` exposes. `numpy.ndarray` is looked up WITHOUT importing NumPy: if it was
    never imported no ndarray can exist, so a missing entry can only over-refuse (loudly)."""
    bases: list[type] = [memoryview, bytes, bytearray, _array.array, _ctypes.Array]
    np = _sys.modules.get("numpy")
    nd = getattr(np, "ndarray", None) if np is not None else None
    if isinstance(nd, type):
        bases.append(nd)
    return tuple(bases)


def _admit_list_arg(v: Any) -> "str | None":
    """The ONE list-sink admission rule (issue #494): None when `v` may be marshalled by
    `_pack_list` while an out-param is mutated, else the reason it is refused.

    (a) `type(v)` is EXACTLY `list`, `tuple` or `range`: iteration is C-level over Python objects
        and cannot reference a foreign byte buffer. A SUBCLASS is NOT admitted here -- it may
        override `__iter__`/`__getitem__` to read a live buffer -- and it has no buffer base
        either, so it falls through to the refusal.
    (b) `v` is an instance of a builtin buffer type (`memoryview`/`bytes`/`bytearray`/
        `array.array`/`numpy.ndarray`/a ctypes array) and NO class ahead of that base in its MRO
        defines any of the ITERATION slots `__iter__`/`__getitem__`/`__len__` (a slot the base
        itself lacks -- ctypes arrays have no `__iter__` -- counts as overridden when a subclass
        ADDS it, because that changes the channel `enumerate` uses) NOR either BUFFER-PROTOCOL
        slot `__buffer__`/`__release_buffer__` (PEP 688: the channel the aliasing authority
        reads; an override can point it at a decoy or relocate the storage after it was
        addressed), AND `_buffer_extent(v)` is addressable. With all five slots unoverridden,
        both readers are the builtin base's own C-level reads of ONE storage, so its iteration
        reads exactly the storage the aliasing authority reasons over.
    Anything else -- a `list`/`tuple` subclass, an `__array__`-only wrapper (`pandas.Series`),
    a generic Sequence, a PIL-style indirect buffer -- is refused."""
    t = type(v)
    if t in _EXACT_CONTAINERS:
        return None
    mro = _type_mro(t)
    bases = _safe_buffer_bases()
    base = next((b for b in mro if b in bases), None)
    if base is None:
        return (
            f"got {t.__name__}: the list FFI marshals through the object's own "
            f"__len__/__iter__/__getitem__, which the buffer-aliasing authority cannot bind for "
            f"this type -- pass a plain list/tuple or an array; for a wrapper use "
            f".tolist()/.to_numpy()"
        )
    for cls in mro:
        if cls is base:
            break
        d = _type_dict(cls)
        for slot in _LIST_SINK_SLOTS:
            if slot in d:
                return (
                    f"got {t.__name__}, a {base.__name__} subclass that overrides {slot} "
                    f"(in {cls.__name__}), so its iteration need not read the storage the "
                    f"aliasing authority addresses -- pass a plain list/tuple or an unwrapped "
                    f"array; for a wrapper use .tolist()/.to_numpy()"
                )
        for slot in _BUFFER_PROTO_SLOTS:
            if slot in d:
                return (
                    f"got {t.__name__}, a {base.__name__} subclass that overrides the buffer "
                    f"protocol slot {slot} (in {cls.__name__}), so the storage the aliasing "
                    f"authority addresses need not be the storage its iteration reads -- pass "
                    f"a plain list/tuple or an unwrapped array; for a wrapper use "
                    f".tolist()/.to_numpy()"
                )
    if _buffer_extent(v) is None:
        return (
            f"got {t.__name__}, a buffer the aliasing authority cannot address (indirect "
            f"/ suboffsets buffer) -- pass a plain list/tuple or a flat array"
        )
    return None


def check_buffer_aliasing(
    fn: str,
    args: Sequence[Any],
    list_idx: Sequence[int],
    array_idx: Sequence[int],
    read_back: Sequence[int],
) -> None:
    """The ONE caller-side buffer authority for the server path (issue #494): it bounds the LIST
    sink's input domain AND refuses caller-side aliasing, so both are decided in one place.

    CPython aliases the SAME object across parameters (`shift_arr(x, x)`, a NumPy view
    `shift_arr(x[:], x)`, a strided view `rev(x[::2], x)`, or an `__array__` wrapper
    `rev(pd.Series(x), x)`); the server path marshals EACH buffer param to an INDEPENDENT WASM
    linear-memory buffer, so a mutated out-param and a second param that share one Python object
    diverge SILENTLY (last-writer-wins). This refuses that call LOUDLY (`PythscribeAliasingError`)
    instead of silently miscomputing -- CPython-faithful-by-refusal.

    (1) LIST-SINK ADMISSION. `_pack_list` iterates ANY sequence through the object's OWN
        `__len__`/`__iter__`/`__getitem__`, so a `list` subclass, an `__array__` wrapper
        (`pandas.Series`), or a user `Sequence` over `x` could read a mutated out-buffer that the
        address authority cannot see (or sees at a DIFFERENT address than the one it reads).
        When any out-param is mutated (`read_back` non-empty -- the only way an alias becomes a
        silent WRONG value), every `list[...]` argument must pass `_admit_list_arg`: an EXACT
        `list`/`tuple`/`range`, or a builtin-based buffer with UNOVERRIDDEN sink slots AND
        buffer-protocol slots (`__buffer__`/`__release_buffer__`, so the authority and the
        marshaller read ONE storage) that is extent-addressable. Anything else is refused with a
        `ServerFfiError`, never marshalled
        to a silent independent copy. (No mutation => no silent-wrong => the domain is not
        narrowed.)

    (2) ALIASING. Both the `list[...]` and `Array[...]` marshallers route their buffer indices
        through the SAME overlap check, so the list twin and the array twin are guarded
        identically. It fires only when at least one of the two shared params is a MUTATED
        out-param (`read_back`): two READ-ONLY inputs that share a buffer marshal to two identical
        copies, which is correct, so those are NOT refused -- the non-aliased path is never
        over-refused."""
    out = frozenset(read_back)
    if out:  # a mutated out-param exists -> bound the list sink to the authority's reasoning domain
        for i in list_idx:
            why = _admit_list_arg(args[i])
            if why is not None:
                raise ServerFfiError(
                    f"{fn}: parameter {i} is not admitted as a list[...] argument while an "
                    f"out-param is mutated -- {why} (refused, never silently aliased)."
                )
    idx = list(list_idx) + list(array_idx)
    for p in range(len(idx)):
        i = idx[p]
        for q in range(p + 1, len(idx)):
            j = idx[q]
            if i not in out and j not in out:
                continue  # neither buffer is mutated: sharing marshals to identical copies (correct)
            if _buffers_overlap(args[i], args[j]):
                lo, hi = (i, j) if i < j else (j, i)
                mutated = i if i in out else j
                other = j if mutated == i else i
                raise PythscribeAliasingError(
                    f"{fn}: parameters {lo} and {hi} are the SAME (or memory-overlapping) buffer, and "
                    f"parameter {mutated} is a mutated out-param: the server path marshals each buffer "
                    f"param to an INDEPENDENT WASM buffer (last-writer-wins), which diverges SILENTLY "
                    f"from CPython's shared-object aliasing. Pass an independent copy so the buffers do "
                    f"not alias (e.g. copy parameter {other} before the call) -- refused, never silently "
                    f"miscomputed."
                )


HOST_MODULE = "math"
HOST_FUNCTIONS = tuple(sorted(HOST_MATH))

_I64_MAX = 2**63 - 1
_I64_MIN = -(2**63)
DEFAULT_MEMORY_BYTES = 256 * 1024 * 1024


class RuntimeUnavailable(RuntimeError):
    """the wasm runtime (wasmtime) is not available -- it ships with pythscribe (`pip install --upgrade pythscribe`)."""


class ServerFfiError(RuntimeError):
    """An argument/return outside the crossable grammar, a bad arity, a missing export."""


class PythscribeAliasingError(ServerFfiError):
    """A single call passed the SAME (identical or memory-overlapping) buffer to two params
    where at least one is a MUTATED out-param (issue #494). CPython aliases the one object;
    the server path marshals each buffer param to an INDEPENDENT WASM buffer, so the result
    would diverge silently (last-writer-wins). Refused LOUDLY -- CPython-faithful-by-refusal --
    rather than silently miscomputed. A subclass of ServerFfiError so existing handlers still
    catch it, but a distinct type so a caller can special-case the aliasing contract."""

    key = "args-share-storage"  # the key the JS boundaries raise for the same refusal


class WritebackLengthDrift(ServerFfiError):
    """Issue #573, finding `writeback-length-drift`: a read-back `list[...]` param whose header
    length the module CHANGED (a length-changing escape such as an in-place `append`). The list
    write-back used to unpack `len(caller_list)` elements and never re-read the header, so the
    caller's list kept its OLD length: a silent wrong value (CPython's list grew). It is REFUSED,
    never resized: the caller packs `capacity == len`, and the WASM `append` lowering has no resize,
    so every element past the caller's length was stored OUTSIDE the buffer the caller allocated
    (in the bump heap, where a sibling buffer may sit) and cannot be read back as owned data.
    Checked for every read-back list BEFORE any caller list is mutated (all-or-nothing). The Array
    arm's twin is `array_buffer.read_back_element_bytes`' header re-validation."""

    finding = "writeback-length-drift"


def _check_writeback_length(fn: str, i: int, n: int, hdr_n: int) -> None:
    """#573: THE list write-back length check (both `_Instance.call` arms run it before any caller
    list is mutated). `n` is the caller's length, `hdr_n` the list header length the module left."""
    if hdr_n != n:
        raise WritebackLengthDrift(
            f"{fn}: writeback-length-drift: list param {i} was passed with {n} element(s) but the "
            f"module's list header now says {hdr_n} (a length-changing escape, e.g. an in-place "
            f"append); refused, nothing written back -- the elements past the caller's buffer "
            f"are not owned memory, so the list cannot be resized faithfully")


@dataclass(frozen=True)
class Finding:
    """A named lane-admission finding (spine 2.7a §1.8): `read-back-mismatch`, `param-types-mismatch`,
    `return-type-mismatch`, `table-missing`, `frozen-bit-mismatch`. A VALUE (pure readers return it);
    the call path raises it as `BoundaryFinding` before anything crosses."""

    finding: str
    message: str


class BoundaryFinding(ServerFfiError):
    """A call refused by a lane-admission `Finding` BEFORE anything crosses (`.finding` names it). The
    module's `exports` row is the authority for the descriptors and the write-back set; a caller value
    that contradicts it (or a table-less call that omits what only a row could supply) is refused, never
    silently reconciled."""

    def __init__(self, fn: str, f: Finding):
        super().__init__(f"{fn}: {f.finding}: {f.message}")
        self.finding = f.finding


def effective_write_back(row: dict | None, read_back: Sequence[int] | None) -> "frozenset[int] | Finding":
    """THE write-back set W of a call (spine 2.7a §1.8, §16.2 rows 5/8/10), pure. The module's row is the
    authority; the caller's `read_back` is an INPUT:
      * table-less (`row is None`, a v0.2.9 module)  -> the caller's set (v0.2.9 contract);
      * `read_back is None`                           -> the row's `mutates`;
      * a caller superset of the row                  -> that set (the union);
      * a caller set that DROPS a row index           -> `Finding("read-back-mismatch")` (a dropped index
        is a silently lost write; refused, never narrowed below the row).
    #493b Mb1a (TO-B6, contract gap G-B1): the `frozen` column is a constant `False` (no frozen arm exists), so
    every row follows the ONE rule above; a conservative row (`mutates_reason` set) is every list/Array param
    and a caller set that drops one of them is refused like any other dropping set.
    Computed ONCE per binding / memoized per (fn, read_back) on the kernel -- never per call."""
    if row is None:
        return frozenset(read_back or ())
    need = frozenset(row["mutates"])
    if read_back is None:
        return need
    got = frozenset(read_back)
    if not got >= need:
        dropped = sorted(need - got)
        return Finding("read-back-mismatch",
                       f"read_back={sorted(got)} drops index {dropped} that the module's exports row writes "
                       f"(mutates={sorted(need)}; reason={row['mutates_reason']!r}) -- a dropped write-back is a "
                       f"silently stale argument; pass a superset or read_back=None (the row)")
    return got


class SandboxViolation(RuntimeError):
    """The module asked for a capability the sandbox does not grant (an import outside
    `math.*`), or exceeded a resource bound (`.limit` names it: "fuel" or "memory")."""

    limit: str | None = None


class HeapRequestRefused(SandboxViolation):
    """#625: the host refused, before the i32 crossing, an allocation request no 32-bit linear memory can hold
    (`_Instance._alloc8`). Its callers classify it as the memory cause (`status.alloc_failure_cause`)."""

    limit = "memory"


class FuelExhausted(SandboxViolation):
    """Execution consumed the whole fuel budget (an unbounded / too-long computation)."""

    limit = "fuel"


def _over_memory(message: str) -> SandboxViolation:
    """The refusal of an argument the sandbox memory cannot hold."""
    e = SandboxViolation(message)
    e.limit = "memory"
    return e


class WasmTrap(RuntimeError):
    """The kernel trapped (unreachable / out-of-bounds / integer divide by zero ...)."""


class WasmRefused(ServerFfiError):
    """#493a channel R: the kernel REFUSED to compute a value CPython returns (e.g. a complex result
    of a float `**`), because neither the WASM lowering nor a twin computes it exactly. Carries
    `.wasm_refuse_code` / `.wasm_refuse_reason` (the ONE `status.REFUSAL_REASONS` table) and
    `.wasm_channel == "R"`. Never rerouted and never catchable inside the kernel."""


class ReprMismatch(Exception):
    """#493a A4 / OD1(a): an argument of a NON-FROZEN binding is not EXACTLY its annotated
    representation (`_non_exact`: an int to a `float` param, a bool or `IntEnum` to an `int` param,
    0/1 to a `bool` param, a `float` subclass, a tuple/range/dict/buffer or a non-exact element for a
    `list[...]` param). Raised by the pip boundary BEFORE anything crosses: nothing is packed, the
    kernel never runs, nothing is written back. `WasmBinding.run_server` catches it and runs the
    CPython body (`run_python`), so the caller gets CPython's value on its OWN arguments. Never raised
    on a frozen binding (A5(e)). Not a `ServerFfiError`: it is a routing signal, never a refusal."""

    def __init__(self, where: str, descriptor: str, got: Any):
        super().__init__(f"{where}: a {type(got).__name__} is not exactly `{descriptor}` (repr mismatch; the CPython body runs instead)")
        self.where = where
        self.descriptor = descriptor
        self.got_type = type(got)


class StrBoundaryRefused(ReprMismatch):
    """A.4 R-A4-10: a `str` argument holding a lone surrogate is not encodable as UTF-8, so it is refused at the
    WASM boundary, naming the parameter, BEFORE anything crosses (never a U+FFFD substitution). A `ReprMismatch`, so
    the binding's fallback policy runs the CPython body on the caller's own argument."""

    def __init__(self, where: str, got: str, err: Exception):
        Exception.__init__(self, f"{where}: a str holding a lone surrogate ({err.reason} at {err.start}) is not encodable "
                                 f"as UTF-8; refused at the WASM boundary, the CPython body runs instead")
        self.where = where
        self.descriptor = "str"
        self.got_type = type(got)


def frozen_bit_problem(param_types: Sequence[str], frozen: Any) -> str | None:
    """#493b Mb1a (TO-B6 / NC-B56; contract gap G-B1, `plans/PLAN_493_build.md` §6): the `frozen` column of
    the `exports` row is KEPT as a constant `False` (no schema bump) and every reader REFUSES anything else.
    No frozen arm exists after #493b: a row claiming `frozen: True` is a foreign / stale artifact, refused
    before any call, never re-routed. None when consistent; otherwise the refusal text."""
    _ = param_types
    if frozen is not False:
        return (
            f"the `frozen` column must be `false` (no frozen layout exists in this version), got {frozen!r}; "
            f"refused, never re-routed"
        )
    return None


def _exact_boundary_probe() -> bool:
    """#493a A4 "ONE probe": True iff the NON-FROZEN pip boundary refuses every probe case to the
    OD1(a) fallback (raises `ReprMismatch`, never converts), scalar AND per element, and admits the
    exact controls unchanged. Drives the SAME marshal step `_Instance.call` runs before packing
    (`_Instance._marshal_arg`, looked up at call time, never a copy). The `str` / `list[str]` rows are
    checked on `_non_exact` itself until a host `str` param exists (the full-Unicode spec's R-U-W4
    (a2)). Any exception inside returns False, never a crash."""
    try:
        import enum

        class _K(enum.IntEnum):
            Z = 0

        class _F(float):
            pass

        _str_enum = getattr(enum, "StrEnum", None)
        if _str_enum is None:  # pragma: no cover - Python < 3.11
            class _M(str, enum.Enum):
                FAST = "fast"
        else:
            class _M(_str_enum):  # type: ignore[no-redef]
                FAST = "fast"

        inst = _Instance.__new__(_Instance)
        inst.boundary_converted = None
        refused = _probe_refused_cases(_K, _F)
        for t, v in refused:
            try:
                _Instance._marshal_arg(inst, t, v, "probe")
            except ReprMismatch:
                continue
            return False
        for t, v in _PROBE_EXACT_CASES:
            _Instance._marshal_arg(inst, t, v, "probe")  # must cross unchanged (a raise -> False)
        if inst.boundary_converted is not None:  # the non-frozen arm never converts
            return False
        if not (_non_exact("str", _M.FAST) and _non_exact("list[str]", [_M.FAST]) and not _non_exact("str", "x")):
            return False
        return True
    except Exception:
        return False


def _probe_refused_cases(K: Any, F: Any) -> list:
    """The probe's refused cases (A4), scalar AND per element, plus the container cases."""
    return [
        ("float", 1), ("int", True), ("bool", 0), ("bool", 1), ("int", K.Z), ("float", F(2.0)),
        ("list[float]", [1]), ("list[int]", [True]), ("list[bool]", [0]), ("list[bool]", [1]),
        ("list[int]", [K.Z]), ("list[float]", [F(2.0)]),
        ("list[int]", (1, 2)), ("list[int]", range(1, 3)), ("list[int]", {1: "a", 2: "b"}),
    ]


_PROBE_EXACT_CASES = (("float", 2.5), ("int", 3), ("bool", True), ("list[int]", [1, 2]), ("list[float]", [1.5]), ("list[bool]", [False]))


def wasmtime_available() -> bool:
    try:
        import wasmtime  # noqa: F401
    except ImportError:
        return False
    return True


def _wasmtime():
    try:
        import wasmtime
    except ImportError as e:
        raise RuntimeUnavailable(
            "the server path needs the wasm runtime (wasmtime), which ships with pythscribe: "
            "`pip install --upgrade pythscribe` (or `pip install wasmtime`)"
        ) from e
    return wasmtime


@dataclass(frozen=True)
class Sandbox:
    """Resource bounds for in-process execution. `fuel=None` = unmetered (trusted code);
    an int meters execution and traps with FuelExhausted when exhausted. `memory_bytes`
    caps linear memory (a `memory.grow` past it fails inside the kernel)."""

    fuel: int | None = None
    memory_bytes: int = DEFAULT_MEMORY_BYTES

    def __post_init__(self) -> None:
        if self.fuel is not None and (isinstance(self.fuel, bool) or not isinstance(self.fuel, int) or self.fuel <= 0):
            raise ValueError(f"Sandbox.fuel must be a positive int or None, got {self.fuel!r}")
        if isinstance(self.memory_bytes, bool) or not isinstance(self.memory_bytes, int) or self.memory_bytes < 65536:
            raise ValueError(f"Sandbox.memory_bytes must be an int >= 65536, got {self.memory_bytes!r}")

    @property
    def metered(self) -> bool:
        return self.fuel is not None


@dataclass
class CallResult:
    value: Any
    outs: dict[int, list]  # read-back list params by index
    fuel_used: int | None
    heap_bytes: int
    thread_id: int = field(default_factory=threading.get_ident)


_engines: dict[tuple[bool, bool, bool], Any] = {}
_engines_lock = threading.Lock()
_kernels: "weakref.WeakSet[ServerKernel]" = None  # type: ignore[assignment]  (set below)


def _shutdown() -> None:
    """Close instances -> modules -> engines in order at interpreter exit, so wasmtime-py's
    `Managed.__del__` never runs after its ctypes bindings were torn down."""
    kernels = list(_kernels) if _kernels is not None else []
    for k in kernels:
        try:
            k.close()
        except Exception:  # pragma: no cover
            pass
    # a daemon thread still inside a WASM call at exit keeps its Module outstanding: THAT engine must not
    # be closed under it (r3/N2) and is left to interpreter teardown; every other engine is closed in
    # order as the docstring promises (r4/NEW-6 -- scoped, not all-or-nothing)
    outstanding = {id(k._engine) for k in kernels if k.release_pending}
    with _engines_lock:
        for key, eng in list(_engines.items()):
            if id(eng) in outstanding:
                continue
            try:
                eng.close()
            except Exception:  # pragma: no cover
                pass
            del _engines[key]


def _engine(metered: bool, pinned: bool = False):
    """One Engine per (fuel setting, memory pin) (a Module compiled with fuel accounting must run in a
    Store of the SAME engine); compilation is cached per engine by wasmtime itself.

    #585 round 7 (R7-4) / round 8 (R8-4): `pinned` engines set `memory_may_move = False` (wasmtime then never moves a
    linear memory; growth past the reservation fails instead, and a 32-bit memory fits the default 4 GiB reservation
    on the 64-bit hosts wasmtime-py ships for). Only a module whose section lists `exception_uses` gets one: its host
    holds a view of the note region for the store's life (`_Instance.exc_note_at`). Every other module runs on
    wasmtime's default configuration, as before.

    NaN propagation (owner, Q-nanprop-1 = B, 2026-11-06; spine I-13 / IC-5 as amended): Cranelift NaN
    canonicalization is OFF, so an arithmetic NaN keeps its operand's sign and payload as in CPython
    (`-nan * 2.0` is `-nan`), and a FRESH NaN computed at run time (`a - b` on `(inf, inf)`) takes the host
    CPU's default sign as in CPython (one binaryen constant-folded from literals at build time is already
    binaryen's `+nan` in the module; spine IC-5).
    The `nan_canonicalization_on` test fault restores the old `True` (the paired control: the generated
    propagation rows of tests/pythscribe/data_engine/test_nanprop_sweep.py go RED); the fault is part of the
    memo key, so a canonicalizing engine is never reused for an unfaulted call or vice versa."""
    canon = _status._fault_env() == "nan_canonicalization_on"  # raw read: engine creation adds no raise site
    key = (metered, canon, pinned)
    with _engines_lock:
        eng = _engines.get(key)
        if eng is None:
            wt = _wasmtime()
            cfg = wt.Config()
            cfg.consume_fuel = metered
            cfg.cranelift_nan_canonicalization = canon
            if pinned:
                cfg.memory_may_move = False
            eng = wt.Engine(cfg)
            _engines[key] = eng
        return eng


def _undecodable_return(return_type: Any, arm: str) -> Any:
    """THE answer of a return decode that has no arm for `return_type` (A.4 codex r1 B2): LOUD, never None. The
    ONE decode (`_decode_result`) ends here, so no return kind a host cannot decode is ever silently answered as
    None. The `return_decode_none_fallback` test fault restores the old `else: None` fallback (the paired control)."""
    if _status._fault() == "return_decode_none_fallback":
        return None
    raise ServerFfiError(f"the {arm} return decode has no arm for a {return_type!r} return (refused, never decoded "
                         f"as None)")


# ---- #493b Mb1a D.30 (requirements §4D; issue #559): ONE container authority for `Array[...]` arguments ---
# The Array member of #493a A4's exact-type family, beside `_non_exact`: `type(x) is T`, NEVER `isinstance`
# (a subclass is not its base at the boundary: a `__getitem__` override returns `9` where the kernel reads the
# raw buffer `5`; `numpy.ma.MaskedArray` answers `masked`). `numpy` is looked up in `sys.modules`, never
# imported. `_Instance.call` classifies every `Array` argument ONCE, before `pack_array_buffer`; a kind that
# does not accept the kernel's subscript forms takes the OD1(a) fallback (`ReprMismatch`: the CPython body
# runs on the caller's own arguments). NC-B52 (j)/(j')/(k)/(l).
CONTAINER_KINDS = ("ndarray", "memoryview", "array", "bytes", "bytearray", "ctypes", "other")

# D.28 (4) / D.30, as decided 2026-10-30 (plan §9, Mb1a review r1 B4): an ARRAY KERNEL ADMITS `numpy.ndarray`
# ONLY. The compiler lowers every element op of `Array[d]` with NumPy ELEMENT semantics (`Np(d)`: the uint8 /
# int32 per-op wrap, the float32 per-op rounding, the NEP 50 weak-scalar rules), which is what CPython computes
# when `a[i]` is a NumPy scalar -- and ONLY then. For `bytes`, `bytearray`, `array.array`, `memoryview` (a
# memoryview of an ndarray included) and an exact ctypes array, CPython's `a[i]` is a Python `int` / `float`,
# so CPython's answer uses Python semantics (`bytes([200, 100])`: `a[0] + a[1]` is 300, never the uint8 44).
# Those kinds therefore take the OD1(a) fallback (`ReprMismatch` -> the CPython body on the caller's own
# object; `python_calls` +1, the once-logged repr-fallback line): the value is always CPython's, at the cost
# of speed. The classifier (`container_kind`) still names every kind, so the fallback reason says which one.
# A 2-D param is admitted under the conservative form set T = every form, which only an exact
# `numpy.ndarray` accepts anyway (requirements D.28 "Why T is sound"); the per-function form set stays a
# B-Mb1b test obligation, now moot for admission (ndarray accepts every FORM).
FORMS_2D = {
    "ndarray": frozenset({"chained", "tuple", "shape", "len"}),
}
KINDS_1D = frozenset({"ndarray"})
FORM_SET_TOP = frozenset({"chained", "tuple", "shape", "len"})

def _ctypes_simple_table() -> dict:
    """D.30: the exact simple ctypes of each dtype, resolved by WIDTH on this platform (`c_long` is 32-bit on
    Windows and 64-bit on LP64 hosts; `c_int32` IS `c_long` there, so a name list alone would admit a 4-byte
    array for `int64`)."""
    import ctypes as _ct

    def pick(names: tuple, size: int) -> tuple:
        return tuple(n for n in names if getattr(_ct, n, None) is not None and _ct.sizeof(getattr(_ct, n)) == size)

    return {"int32": pick(("c_int32", "c_int", "c_long"), 4), "int64": pick(("c_int64", "c_longlong", "c_long"), 8),
            "uint8": ("c_uint8", "c_ubyte"), "float32": ("c_float",), "float64": ("c_double",)}


_CTYPES_SIMPLE = _ctypes_simple_table()


def _exact_ctypes_array(t: type, ndim: int, dtype: str | None = None) -> bool:
    """D.30: `t` is, at each of the `ndim` levels, EXACTLY the class ctypes' multiplication produces
    (`t.__bases__ == (ctypes.Array,)` AND `t._type_ * t._length_ is t`: ctypes caches one class per
    (element, length), so a user subclass fails the bases test and a hand-written `ctypes.Array` subclass
    fails the identity), and the element is by identity an exact simple ctype of `dtype` (any admitted
    simple ctype when `dtype` is None). A `ctypes.Structure` is not an array; a 3-D nesting fails at ndim."""
    import ctypes as _ct

    for _ in range(ndim):
        if not isinstance(t, type) or t.__bases__ != (_ct.Array,):
            return False
        try:
            if (t._type_ * t._length_) is not t:  # the class the multiplication itself produces
                return False
        except Exception:
            return False
        t = t._type_
    if not isinstance(t, type) or t.__bases__ != (_ct._SimpleCData,):
        return False
    names = _CTYPES_SIMPLE[dtype] if dtype is not None else tuple(n for v in _CTYPES_SIMPLE.values() for n in v)
    return any(getattr(_ct, n, None) is t for n in names)


def container_kind(x: Any, ndim: int, dtype: str | None = None) -> str:
    """D.30: the EXACT container kind of an `Array` argument (`type(x) is T`, never `isinstance`)."""
    import array as _array
    import sys as _sys

    t = type(x)
    np_mod = _sys.modules.get("numpy")
    if np_mod is not None and t is np_mod.ndarray:
        return "ndarray"
    if t is memoryview:
        return "memoryview"
    if t is _array.array:
        return "array"
    if t is bytes:
        return "bytes"
    if t is bytearray:
        return "bytearray"
    if _exact_ctypes_array(t, ndim, dtype):
        return "ctypes"
    return "other"


def array_container_admitted(x: Any, ndim: int, dtype: str | None = None, forms: "frozenset[str] | None" = None) -> str | None:
    """D.28 (4) / D.30 (r1 B4): None when `x` is an exact `numpy.ndarray` (the ONE kind whose `a[i]` is the
    NumPy scalar the kernel's element cells compute) and its kind accepts every subscript form the kernel
    uses (`forms`; None = T); else the refusal text naming the kind (the caller takes the OD1(a) fallback:
    the CPython body, exact, on the caller's own object)."""
    kind = container_kind(x, ndim, dtype)
    if ndim == 1:
        if kind in KINDS_1D:
            return None
        return (f"a {type(x).__name__} ({kind}) is not an exact numpy.ndarray: an Array kernel computes NumPy "
                f"element semantics, which CPython applies only to ndarray elements (a {kind} element is a Python "
                f"scalar); the CPython body runs instead")
    need = FORM_SET_TOP if forms is None else forms
    ok = FORMS_2D.get(kind, frozenset())
    if need <= ok:
        return None
    if kind not in FORMS_2D:
        return (f"a 2-D {type(x).__name__} ({kind}) is not an exact numpy.ndarray: an Array kernel computes NumPy "
                f"element semantics, which CPython applies only to ndarray elements; the CPython body runs instead")
    return (f"a 2-D {type(x).__name__} ({kind}) does not accept every subscript form the kernel uses "
            f"({', '.join(sorted(need - ok))})")


class ServerKernel:
    """A compiled kernel module + the sandbox it runs in. Thread-safe: every calling thread
    gets its own Store/Instance (own memory); the Module is shared."""

    def __init__(self, wasm_bytes: bytes, *, sandbox: Sandbox | None = None, name: str = "<wasm>"):
        wt = _wasmtime()
        self.sandbox = sandbox or Sandbox()
        self.name = name
        self.wasm_sha256 = hashlib.sha256(wasm_bytes).hexdigest()
        self.wasm_bytes_len = len(wasm_bytes)
        self._engine = _engine(self.sandbox.metered)  # (replaced below by the pinned one for a note region)
        # M2.1 (spec 13-09-26 §5.6, Layer 1): the module's OWN `pyths.abi` section must agree with
        # this runtime -- major AND both layout strings -- AND it must export exactly one defined,
        # immutable i32 `__pyths_abi` global == the major (codex B7: the section is forgeable
        # provenance; the exported global is the load-bearing half), BEFORE wasmtime compiles it and
        # before any export is called. A mismatched / absent section is refused LOUDLY (AbiMismatchError names
        # the field and both sides) and SHORT-CIRCUITS: `wt.Module` is never reached on a mismatch
        # (codex m2 should-fix -- compiling first let an invalid core section flip the diagnosis to
        # WasmTrap and hide the ABI verdict; control: zero `wt.Module` calls, §G-ABI-5). Only bytes
        # our section walk cannot parse AS A CONTAINER (bad magic / truncated section -- no verdict
        # is possible) get wasmtime's own diagnosis (WasmTrap); compilation never runs `start`.
        try:
            self.abi = _abi.check_module(wasm_bytes, name=name)
        except AbiMismatchError:
            raise  # the verdict IS the diagnosis: no compilation, no instantiation
        except ValueError as walk_err:
            try:
                wt.Module(self._engine, wasm_bytes)
            except wt.WasmtimeError as e:
                raise WasmTrap(f"{name}: not a valid WebAssembly module ({str(e).splitlines()[0]})") from e
            # a module wasmtime accepts but our section walk could not read: refuse, never skip
            raise AbiMismatchError(f"{name}: cannot read the `{_abi.ABI_SECTION_NAME}` section ({walk_err})", field="section") from walk_err
        # spine 2.7a §1.8: the module's `exports` table, bound in the SAME section walk, BEFORE `wt.Module`, on
        # every constructor (`ServerKernel(bytes)`, `from_wasm(path|bytes)`, `from_artifact` all land here). None =
        # a table-less (v0.2.9) module. A malformed / §1.3-violating / NC-Z9-violating table is refused here.
        self.exports_table: dict[str, dict] | None = _abi.exports_table(self.abi)
        # #585: the module's user exception classes (codes >= 100), from the SAME section, validated here; the
        # decode `status.CustomExceptions` raises the module's own class (once `@wasm` binds its namespace)
        # #585 round 5: the rows the compiler marked `live` (its closed census could not fix the class from the module
        # text) are checked against the bound module's state before each call (`call`)
        exc_live: set[int] = set()
        exc_rows = _abi.exceptions_rows(self.abi, exc_live)
        # #585 round 6 (R6-4): per export, the rows a kernel dispatch reached from it can read (checked on the error
        # path only: `status.settle`)
        self.exceptions = _status.CustomExceptions(exc_rows, module_name=name, live=frozenset(exc_live),
                                                   uses=_abi.exception_uses(self.abi, exc_rows, self.exports_table))
        if self.exceptions.uses:
            self._engine = _engine(self.sandbox.metered, pinned=True)  # R8-4: the Module and its Stores share it
        try:
            self._module = wt.Module(self._engine, wasm_bytes)
        except wt.WasmtimeError as e:
            raise WasmTrap(f"{name}: not a valid WebAssembly module ({str(e).splitlines()[0]})") from e
        self._func_types: dict[str, tuple[list[str], list[str]]] = {
            e.name: ([str(p) for p in e.type.params], [str(r) for r in e.type.results])
            for e in self._module.exports if isinstance(e.type, wt.FuncType)
        }
        self._check_exports_table()
        # (fn, param_types, return_type, read_back, frozen) -> the resolved call lanes: check ONCE, then the old
        # fast path (the per-call cost is one tuple key + one dict lookup; never per-call generic dispatch)
        self._lanes: dict[tuple, tuple] = {}
        # the capability check happens at LINK time, once, on the module's import list --
        # before any instance exists
        self.host_imports: tuple[str, ...] = tuple(dict.fromkeys(self._check_imports()))  # deduped: a repeated import must not double-define
        self.exports: tuple[str, ...] = tuple(e.name for e in self._module.exports)
        self._linker = self._build_linker()
        self._local = threading.local()
        # RE-ENTRANT (opus m1.5 r4/NEW-2): an _Instance finalizer fired by GC while this thread holds the
        # lock re-enters _try_release_module; a plain Lock self-deadlocked the process
        self._stats_lock = threading.RLock()
        # weak: a thread that dies (or resets) releases its Store + linear memory; nothing here
        # pins an instance per thread forever (opus m1.5 r1/S9)
        self._all_instances: "weakref.WeakSet[_Instance]" = weakref.WeakSet()
        self.calls = 0
        self.instances = 0
        self._closed = False
        self.module_released = False
        self.release_pending = False
        _kernels.add(self)

    # ----------------------------------------------------------------- the exports table (spine 2.7a)
    def _check_exports_table(self) -> None:
        """Every row-bearing export has exactly one row and every row an export (keyed by name), and each
        row agrees with its export's wasmtime `FuncType` through the ONE descriptor->valtype map
        (`abi.descriptor_valtype`). `kind: batch` FAILS CLOSED until M3 defines its rule. A table-less
        module may not export a `__pyths_batch_*` function (its lanes would be the caller's guess)."""
        funcs = self._func_types
        table = self.exports_table
        if table is None:
            if "arrow_layout" in self.abi:
                _abi.check_arrow_layout(self.abi, funcs, name=self.name)
            batch = sorted(n for n in funcs if n.startswith("__pyths_batch_"))
            if batch and _status._fault() != "table_less_batch":
                raise AbiMismatchError(f"{self.name}: a table-less module exports batch entry point(s) {batch}; a "
                                       "batch export's lanes exist only in an `exports` row -- refused at construction",
                                       field="exports", actual=batch)
            return
        rowed = {n for n in funcs if not n.startswith("__") or n.startswith("__pyths_batch_")}
        if set(table) != rowed:
            raise AbiMismatchError(
                f"{self.name}: the `exports` table does not match the module's exports (rows without an export: "
                f"{sorted(set(table) - rowed)}; exports without a row: {sorted(rowed - set(table))}); refused",
                field="exports", expected=sorted(rowed), actual=sorted(table))
        _abi.check_arrow_layout(self.abi, funcs, name=self.name)
        # A.4 R-A4-13: `str_layout` is REQUIRED iff a row has a `str` param / return, and must be THIS runtime's
        _abi.check_str_layout(self.abi, list(table.values()), name=self.name)
        for fname, row in table.items():
            if row["kind"] == "batch":
                # spine M3 (plans/PLAN_spine_M3.md §1.2): the batch rule -- the row's own grammar, and the export is
                # `(i32 in_ptr, i32 out_ptr) -> i32` (the OutRecord status)
                problem = _abi.batch_row_problem(row)
                if problem is None and funcs[fname] != (["i32", "i32"], ["i32"]):
                    problem = f"its FuncType is {funcs[fname]}, not (i32, i32) -> i32"
                if problem is not None:
                    raise AbiMismatchError(f"{self.name}: batch row `{fname}`: {problem}; refused before any call",
                                           field="exports", actual=row)
                continue
            want_p = [_abi.descriptor_valtype(p) for p in row["params"]]
            want_r = _abi.return_valtypes(row["returns"])
            if None in want_p or want_r is None:
                continue  # a spelling the pip runtime cannot marshal yet: refused at CALL ("unsupported"), §1.5
            got_p, got_r = funcs[fname]
            if want_p != got_p or want_r != got_r:
                raise AbiMismatchError(
                    f"{self.name}: row `{fname}` (params {row['params']} -> {row['returns']}) disagrees with the "
                    f"export's FuncType ({got_p} -> {got_r}; the row maps to {want_p} -> {want_r}); refused before any call",
                    field="exports", expected=[got_p, got_r], actual=[want_p, want_r])

    def _resolve_lanes(self, fn, param_types, return_type, read_back, frozen) -> tuple:
        """The lanes of ONE call shape: (param types, return type, write-back set W, frozen, aliasing set).
        With a table the ROW is the authority and every caller value is CHECKED against it; table-less, the
        caller's descriptors are cross-checked against the export's FuncType (the v0.2.9 contract)."""
        fault = _status._fault()
        table = self.exports_table
        if table is not None:
            row = table.get(fn)
            if row is None:
                raise ServerFfiError(f"wasm exports no function named {fn} (exports: {', '.join(self.exports)})")
            trusted = fault == "caller_declared_lanes"  # mutant (b): the caller's lanes over the row
            types = list(row["params"]) if param_types is None else list(param_types)
            if param_types is not None and not trusted and not _same_descriptors(types, row["params"]):
                raise BoundaryFinding(fn, Finding("param-types-mismatch",
                                                  f"param_types={types} but the module's exports row says {row['params']}"))
            ret = row["returns"] if return_type is None else return_type
            if return_type is not None and not trusted and return_type != row["returns"]:
                raise BoundaryFinding(fn, Finding("return-type-mismatch",
                                                  f"return_type={return_type!r} but the module's exports row says {row['returns']!r}"))
            # #493b Mb1a (G-B1): the row's `frozen` column is a constant `False`; an explicit caller value
            # that disagrees with the row is a lane-truth conflict, refused (the row is the ONE writer)
            if frozen is None:
                frz = row["frozen"]
            elif frozen is not row["frozen"]:
                raise BoundaryFinding(fn, Finding("frozen-bit-mismatch",
                                                  f"frozen={frozen!r} but the module's exports row says frozen={row['frozen']!r} "
                                                  "(the row is the ONE writer of lane truth)"))
            else:
                frz = frozen
            for i in read_back or ():  # a malformed caller index is the caller's error, named as such, first
                if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(types) or not types[i].startswith(("list[", "Array[")):
                    raise ServerFfiError(f"read_back index {i} is not a list or array param")
            w = frozenset(read_back or ()) if trusted else effective_write_back(row, read_back)
            if isinstance(w, Finding):
                raise BoundaryFinding(fn, w)
        else:
            if param_types is None:
                raise BoundaryFinding(fn, Finding("table-missing", "the module carries no `exports` table (a pre-2.7a "
                                                  "artifact), so the call must pass param_types="))
            if return_type is None:
                raise BoundaryFinding(fn, Finding("table-missing", "the module carries no `exports` table (a pre-2.7a "
                                                  "artifact), so the call must pass return_type="))
            types, ret = list(param_types), return_type
            ft = self._func_types.get(fn)
            if ft is not None and fault != "table_less_descriptors_trusted":  # mutant (i): no cross-check
                got_p, got_r = ft
                want_p = [_abi.descriptor_valtype(t) for t in types]
                want_r = _abi.return_valtypes(ret)
                if len(want_p) != len(got_p) or any(w is not None and w != g for w, g in zip(want_p, got_p)):
                    raise BoundaryFinding(fn, Finding("param-types-mismatch",
                                                      f"param_types={types} map to {want_p}, the export's FuncType takes {got_p}"))
                if want_r is not None and want_r != got_r:
                    raise BoundaryFinding(fn, Finding("return-type-mismatch",
                                                      f"return_type={ret!r} maps to {want_r}, the export's FuncType returns {got_r}"))
            frz = frozen
            w = effective_write_back(None, read_back)
        if fault == "skip_write_back":
            w = frozenset()  # V-EH-2 / TO-5 mutant: the write-back skipped
        alias = frozenset(read_back or ()) if fault == "aliasing_guard_caller_set" else w  # CG-1: ONE W
        return types, ret, sorted(w), frz, sorted(alias)

    def call_batch(self, fn: str, columns: Sequence[Any], args: Sequence[Any] = (), *, fuel: int | None = None,
                   row_base: int = 0, label_of: Any = None, rerun: Any = None,
                   n_rows: int | None = None) -> "BatchResult":
        """Spine M3: one batch crossing on this thread's instance (`_Instance.call_batch`); `n_rows` states the
        length of a batch with no column (spine M4: a K2 kernel reading no field)."""
        r = self._instance().call_batch(fn, columns, args, fuel=fuel, row_base=row_base, label_of=label_of, rerun=rerun,
                                        n_rows=n_rows)
        with self._stats_lock:
            self.calls += 1
        return r

    # ----------------------------------------------------------------- construction helpers
    @classmethod
    def from_wasm(cls, path: str | Path | bytes, *, sandbox: Sandbox | None = None, name: str | None = None) -> "ServerKernel":
        if isinstance(path, (bytes, bytearray)):
            return cls(bytes(path), sandbox=sandbox, name=name or "<bytes>")
        p = Path(path)
        return cls(p.read_bytes(), sandbox=sandbox, name=name or p.name)

    @classmethod
    def from_artifact(cls, info: ArtifactInfo, *, sandbox: Sandbox | None = None) -> "ServerKernel":
        """The verified artifact's `.wasm` (`artifacts.verify` already hashed it against the manifest)."""
        return cls(info.wasm.read_bytes(), sandbox=sandbox, name=info.function)

    def _check_imports(self) -> list[str]:
        wt = _wasmtime()
        names: list[str] = []
        for imp in self._module.imports:
            mod, name = imp.module, imp.name
            if mod != HOST_MODULE or name not in HOST_MATH or not isinstance(imp.type, wt.FuncType):
                raise SandboxViolation(
                    f"{self.name}: import `{mod}.{name}` refused -- the sandbox grants no capability beyond "
                    f"the pure `{HOST_MODULE}.*` functions ({', '.join(HOST_FUNCTIONS)}); no filesystem, "
                    "network, clock or environment is reachable from a kernel"
                )
            arity, _ = HOST_MATH[name]
            ty = imp.type
            if len(ty.params) != arity or len(ty.results) != 1 or any(str(p) != "f64" for p in ty.params) or str(ty.results[0]) != "f64":
                raise SandboxViolation(f"{self.name}: import `{mod}.{name}` has signature {ty}, not f64^{arity} -> f64")
            names.append(name)
        return names

    def _build_linker(self):
        wt = _wasmtime()
        linker = wt.Linker(self._engine)
        f64 = wt.ValType.f64()
        for name in self.host_imports:
            arity, impl = HOST_MATH[name]
            linker.define_func(HOST_MODULE, name, wt.FuncType([f64] * arity, [f64]), impl)
        # deliberately NO linker.define_wasi(): the absence is the sandbox
        return linker

    # ----------------------------------------------------------------- instances
    def _instance(self):
        if self._closed:
            raise ServerFfiError(f"{self.name}: this ServerKernel was closed")
        inst = getattr(self._local, "inst", None)
        if inst is None:
            inst = self.new_instance()
            self._local.inst = inst
        return inst

    def new_instance(self) -> "_Instance":
        """A fresh Store + Instance (fresh linear memory). Called once per thread lazily; call
        it yourself for an isolated run of untrusted code (nothing survives between instances)."""
        if self._closed:  # r4/NEW-3: a closed kernel hands out no new instances (they would block the release)
            raise ServerFfiError(f"{self.name}: this ServerKernel was closed")
        wt = _wasmtime()
        store = wt.Store(self._engine)
        store.set_limits(memory_size=self.sandbox.memory_bytes)
        if self.sandbox.metered:
            store.set_fuel(self.sandbox.fuel)  # type: ignore[arg-type]
        try:
            instance = self._linker.instantiate(store, self._module)
        except wt.WasmtimeError as e:
            raise SandboxViolation(f"{self.name}: instantiation refused: {str(e).splitlines()[0]}") from e
        ex = instance.exports(store)
        inst = _Instance(store, ex, self)
        with self._stats_lock:
            self.instances += 1
            self._all_instances.add(inst)
        return inst

    def close(self) -> None:
        """Mark closed (every later call is refused) and release what can be released SAFELY:
        every instance that is not currently inside a WASM call. An instance owned by another
        thread that IS inside a call (GIL released; `_Instance.in_call`) must not have its Store
        freed under it (opus m1.5 r2/NEW-5; keyed on the in-call flag, not thread liveness --
        r3/N8); it is deferred, its next call is refused, and its own `close()` (or GC) retries
        the Module release. RE-ENTRANT: a later `close()` retries a pending release (r3/N2), so
        the Module/Linker are never leaked for the process lifetime. `module_released` says
        whether the release has happened."""
        self._closed = True
        with self._stats_lock:
            insts = list(self._all_instances)
        self._local = threading.local()
        for inst in insts:
            # check-and-claim UNDER the lock that the call prologue also takes (r4/NEW-1): an instance
            # that is (or is about to be) inside a call is deferred, never freed under its owner.
            # DECISION (r5/R5-5): the claim (`closed = True`) is made under the lock, the Store is freed
            # outside it; between the two, _try_release_module may see "no busy instance" and release
            # the Module while this Store is still open -- safe, because wasmtime clones the module
            # into the store at instantiation, so the host Module handle is not what keeps it alive.
            with self._stats_lock:
                claim = not inst.in_call and not inst.closed
                if claim:
                    inst.closed = True
            if claim:
                inst._release_store()
        self._try_release_module()

    def _try_release_module(self) -> None:
        """Release the Linker + Module once no instance is still inside a call (idempotent)."""
        if not self._closed or self.module_released:
            return
        with self._stats_lock:
            busy = [i for i in self._all_instances if i.in_call or not i.closed]
            if busy:
                self.release_pending = True
                return
            self.release_pending = False
            self.module_released = True  # published under the lock as the CLAIM; the closes run outside it on
        try:  # purpose (never hold the lock across a ctypes close -- r5/R5-4): a reader may see True a moment early
            self._linker.close()
            self._module.close()
        except Exception:  # pragma: no cover
            pass

    def reset_thread_instance(self) -> None:
        """Drop (and close) THIS thread's instance; the next call gets fresh linear memory."""
        inst = getattr(self._local, "inst", None)
        self._local.inst = None
        if inst is not None:
            inst.close()

    # ----------------------------------------------------------------- the call
    def call(
        self,
        fn: str,
        param_types: Sequence[str] | None,
        args: Sequence[Any],
        *,
        read_back: Sequence[int] | None = None,
        return_type: str | None = None,
        fuel: int | None = None,
        instance: "_Instance | None" = None,
        frozen: bool | None = None,
    ) -> CallResult:
        """Call export `fn`. Mirrors `list_buffer.mjs::call` exactly (see module docstring).
        `fuel` overrides the sandbox's per-call budget (only in a metered sandbox).

        Spine 2.7a: the module's `exports` row (`self.exports_table`) is the ONE authority for the call's
        lanes. `param_types` / `return_type` / `frozen` = None take the row's; an explicit value is CHECKED
        against it (`param-types-mismatch` / `return-type-mismatch` / `frozen-bit-mismatch`, raised as
        `BoundaryFinding`, a `ServerFfiError` carrying `.finding`, BEFORE the grammar checks). The write-back
        set is `effective_write_back(row, read_back)`: `read_back=None` (the default since 2.7a) writes back
        what the module declares, on frozen and non-frozen rows alike; a superset is the union; a set that
        drops a row index is refused (`read-back-mismatch`), so `read_back=()` is legal only on a row whose
        `mutates` is empty -- EXCEPT on a conservative frozen row (`mutates_reason` set), where an explicit
        set keeps BASE's caller contract (Q-2 = a, until #493b). A TABLE-LESS (pre-2.7a) module keeps the v0.2.9 contract: the caller's set and
        descriptors, the latter cross-checked against the export's `FuncType`; omitting `param_types` or
        `return_type` there is `table-missing` (the pre-2.7a defaults `()` / `"int"` are gone). Resolved ONCE
        per call shape and memoized (check once, then the old fast path)."""
        inst = instance or self._instance()
        if inst.kernel is not self:  # codex m1.5 r2/#3: an instance of ANOTHER module would run that module's export
            raise ServerFfiError(f"{fn}: the given instance belongs to kernel `{inst.kernel.name}`, not `{self.name}`")
        fault_env = _status._fault_env()
        key = (fn, param_types if param_types is None else tuple(param_types), return_type,
               read_back if read_back is None else tuple(read_back), frozen, fault_env)
        lanes = self._lanes.get(key)
        if lanes is None:
            lanes = self._resolve_lanes(fn, param_types, return_type, read_back, frozen)
            if len(self._lanes) >= 256:  # bounded: a caller that varies its descriptors per call never grows it
                self._lanes.clear()
            self._lanes[key] = lanes
        types, ret, wb, frz, alias = lanes
        exc = self.exceptions
        # control: round 5's scan, every call (the fault name the lane key already read: no second env read)
        if fault_env == "exc_model_check_every_call" and exc.rows:
            if not exc.model_holds():
                return self._python_call(fn, args, wb)
        try:
            r = inst.call(fn, types, list(args), read_back=wb, return_type=ret, fuel=fuel, frozen=frz,
                          alias_read_back=alias)
        except _status.ModelStale:
            # #585 round 6 (R6-4) / round 7 (R7-1): the kernel's run read a class (a raise's, or a handler's it reached)
            # that is not, in the bound module's state now, what its compiled model assumed (rebound, decorated, a
            # member or a hook added). Nothing was written back: the call is CPython's own run of the export's
            # Python function on the caller's arguments (lists mutated in place, as CPython does)
            return self._python_call(fn, args, wb)
        with self._stats_lock:
            self.calls += 1
        return r

    def _python_call(self, fn: str, args: Sequence[Any], wb: Sequence[int]) -> CallResult:
        """#585 round 5: the export run as CPython runs it (a model check on the error path failed). The function is
        the bound one (or a plain function of that name in its module); with neither the call is refused loudly
        (`WasmInternalError`), never run on a model the module's state contradicts."""
        pyfn = self.exceptions.fallback_function(fn)
        if pyfn is None:
            from ..decorators import WasmInternalError

            raise WasmInternalError(
                f"{fn}: a class the kernel models is not, in its module's state now, the class its compiled model "
                "assumed, and no Python function of this export is bound to run instead: refused")
        args = list(args)
        value = pyfn(*args)
        with self._stats_lock:
            self.calls += 1
        return CallResult(value=value, outs={i: args[i] for i in wb}, fuel_used=None, heap_bytes=0)


@dataclass
class BatchResult:
    """The result column of one batch crossing (wire form, copied out of linear memory) + its timing."""
    type_tag: int
    missing_kind: int
    length: int
    null_count: int
    data: bytes
    validity: bytes | None
    write_ns: int = 0
    invoke_ns: int = 0
    read_ns: int = 0
    fuel_used: int | None = None
    # the column descriptor as WRITTEN into linear memory (test observability: `last_batch_meta`, V-L2)
    in_type_tag: int = 0
    in_missing_kind: int = 0
    # A.4 A4-E: a UTF8 result's (n + 1) little-endian i32 offsets (None for every other tag)
    offsets: bytes | None = None
    # test-only (V-A4-13): the kernel's per-row working (high, low) water, under `engine_str_row_stats`
    row_stats: tuple | None = None


def _same_descriptors(a: Sequence[str], b: Sequence[str]) -> bool:
    """Caller descriptors vs the row's canonical spellings: equal text, or the same admitted `Array[dtype,
    ndim]` (`Array[float64]` == `Array[float64, 1]`). Anything else (an alias spelling such as `List[int]`)
    differs: the caller passes None to take the row's."""
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        if x == y:
            continue
        sx, sy = array_param_spec(x), array_param_spec(y)
        if sx is None or sx != sy:
            return False
    return True


def _note_memory(store, exports, named) -> Any:
    """#585 round 8 (R8-1): the memory the note region lies in (memory index 0, the module's only memory): the export
    named `memory` (the compiler's ABI) when there is one, else the module's ONE exported memory under any name (a
    renamed export is the same memory). None when the module exports no memory at all; refused when it exports two
    distinct memories (the region's memory would be ambiguous)."""
    if named is not None:
        return named
    wt = _wasmtime()
    import ctypes

    found: dict[int, Any] = {}
    for v in exports.values():
        if isinstance(v, wt.Memory):
            found.setdefault(ctypes.addressof(v.data_ptr(store).contents), v)
    if len(found) > 1:
        raise ServerFfiError(f"the module exports {len(found)} distinct memories and no `memory`: the note region's "
                             f"memory is ambiguous; refused before any call")
    return next(iter(found.values()), None)


def _exc_notes_base(store, exports, kernel: "ServerKernel", memory) -> int | None:
    """#585 round 7 (R7-1), round 8 (R8-1): the address of the module's note region, from its immutable `__exc_notes`
    export (written by `crates/pyths_codegen_wasm/src/emit.rs::emit_exc_note`, layout `abi.rs::EXC_NOTES_*`), inside
    `memory` (`_note_memory`). None for a module whose section carries no `exception_uses`. Refused loudly (never a
    silent skip of the error-path check): listed exports without the region, a region with rows but no listed
    exports, a mutable or non-i32 global, a region outside the memory, and a region in a memory the module does not
    export at all (the host could not read what a run read; the compiler never emits that shape)."""
    g = exports.get("__exc_notes")
    uses = kernel.exceptions.uses
    if not uses and (g is None or not kernel.exceptions.rows):
        return None  # (a region with no rows: no class to check, never read)
    why = None
    if g is None:
        why = "the section lists `exception_uses` but the module exports no `__exc_notes` region"
    elif not uses:
        why = "the module exports `__exc_notes` and carries exception rows, but its section lists no `exception_uses`"
    else:
        ty, base = _status.notes_global(store, g)  # (the authority reads every kernel global's value)
        rows = len(kernel.exceptions.by_slot)
        end = (base if isinstance(base, int) else -1) + 8 + 5 * rows
        if ty.mutable or str(ty.content) != "i32" or not isinstance(base, int) or base < 0 or base % 4:
            why = f"`__exc_notes` is not an immutable aligned i32 address ({ty}, {base!r})"
        elif memory is None:
            why = "the note region lies in a memory the module does not export (what a run read is unobservable)"
        elif end > memory.data_len(store):
            why = f"the note region [{base}, {end}) lies outside the module's memory"
        else:
            return base
    raise ServerFfiError(f"{kernel.name}: {why}; refused before any call")


class _Instance:
    """One Store + Instance: NOT thread-safe (a Store is single-threaded by wasmtime's rules)."""

    def __init__(self, store, exports, kernel: ServerKernel):
        self.store = store
        self.exports = exports
        self.kernel = kernel
        self.memory = exports.get("memory")
        self.alloc = exports.get("__alloc")
        self.heap_ptr = exports.get("__heap_ptr")
        self.ovf = exports.get("__ovf")
        # #508: the error channel (present iff the module uses raise/assert/try -- `needs_errors`)
        # and the message pointer (present iff it also pools strings).
        self.err_code = exports.get("__err_code")
        self.err_msg = exports.get("__err_msg")
        # #493a channel R: the refusal-reason global (present iff the module has a refusing cell)
        self.refuse = exports.get("__refuse")
        # #585 round 7 (R7-1) / round 8 (R8-1): the note region's address (`__exc_notes`, present iff the section
        # carries `exception_uses`), read once and validated here: the region lies inside the memory the module
        # exports (by any name) and fits the rows
        note_mem = None
        if kernel.exceptions.uses or "__exc_notes" in exports:
            note_mem = _note_memory(store, exports, self.memory)
        self.exc_notes = _exc_notes_base(store, exports, kernel, note_mem)
        # per listed export, the region's bytes: ONE memoryview over the pinned linear memory (the kernel's engine sets
        # `memory_may_move = False`, `_engine`), built once, so the success path reads the pending byte with no engine
        # call and `take_notes` / `discard_notes` index it directly; an unlisted export maps to nothing
        self.exc_note_at: dict[str, Any] = {}
        if self.exc_notes is not None:
            import ctypes

            size = 8 + 5 * len(kernel.exceptions.by_slot)
            at = ctypes.addressof(note_mem.data_ptr(store).contents) + self.exc_notes
            self.exc_note_at = dict.fromkeys(kernel.exceptions.uses, memoryview((ctypes.c_ubyte * size).from_address(at)).cast("B"))
        # the instance's ONE status record: its `clean` state spans calls (status.settle's entry step); `fn` and the
        # export's note region are set per call
        self.status = _status.StatusRecord(store, self.ovf, self.err_code, self.err_msg, self.memory, "", self.refuse,
                                           kernel.exceptions)
        # #493a A4 "ONE report": None, or [(param label, conversion)] for the CURRENT call; reset at
        # the pre-call of every `call` (#493b Mb1a: no arm converts any more, so it stays None)
        self.boundary_converted: list | None = None
        self.owner = threading.get_ident()
        self.closed = False
        self.in_call = False  # True while inside the wasmtime section (GIL may be released)

    def _release_store(self) -> None:
        try:
            self.store.close()
        except Exception:  # pragma: no cover
            pass

    def close(self) -> None:
        with self.kernel._stats_lock:  # the flag transition in call() and this check exclude each other
            if self.closed:
                return
            if self.in_call:
                raise ServerFfiError("cannot close an instance from inside its own call")
            self.closed = True
        self._release_store()
        self.kernel._try_release_module()  # the last deferred instance completes a pending kernel release (r3/N2)

    def __del__(self) -> None:  # a deferred instance collected by GC also retries the release
        try:
            do_release = False
            with self.kernel._stats_lock:
                if not self.closed and not self.in_call:
                    self.closed = True
                    do_release = True
            if do_release:
                self._release_store()
            self.kernel._try_release_module()
        except Exception:
            pass

    # ---- the NON-FROZEN boundary (#493a A4): ONE exact-type predicate, OD1(a) on a mismatch -------------
    # The v0.2.9 coercions (int -> float, bool -> int, 0/1 -> bool, `isinstance` admission, the bool
    # pre-scan of the float fast path) were deleted with the frozen arm (#493b Mb1a). Here an argument either
    # IS its annotated representation (`_non_exact` false) and crosses unchanged, or `ReprMismatch`
    # routes the whole call to the CPython body. The E.16 i64-range refusal stays IN FRONT of the
    # exact-type test, scalar and per element (`ServerFfiError`, never a fallback, never a wrap).
    def _scalar_in(self, t: str, v: Any, where: str) -> Any:
        if t not in SCALAR_PARAMS:
            raise ServerFfiError(f"{where}: unsupported param type {t}")
        if t == "int" and isinstance(v, int) and (v > _I64_MAX or v < _I64_MIN):
            raise ServerFfiError(f"{where}: {v} is outside the i64 range (refused, never wrapped)")
        if _non_exact(t, v):
            raise ReprMismatch(where, t, v)
        if t == "str":
            # A.4 R-A4-10: the STRICT encode (a lone surrogate raises, never `surrogatepass` / U+FFFD); the record
            # `[u32 len][bytes]` is laid out by `call`'s marshal step (the `str` arm of step 3)
            try:
                return _StrArg(v.encode("utf-8"))
            except UnicodeEncodeError as e:
                raise StrBoundaryRefused(where, v, e) from e
        return (1 if v else 0) if t == "bool" else v

    def _pack_list(self, t: str, a: Sequence[Any], where: str) -> bytes:
        # the per-element gate runs BEFORE the struct.pack fast path, as a type scan at C speed (the
        # list form of `_non_exact`: `type(a) is list`, then `set(map(type, a)) <= {T}`)
        if _non_exact(t, a):
            if t == "list[int]" and type(a) is list:  # E.16 element range arm, in front of the exact test
                for k, x in enumerate(a):
                    if isinstance(x, int) and (x > _I64_MAX or x < _I64_MIN):
                        raise ServerFfiError(f"{where}[{k}]: {x} is outside the i64 range (refused, never wrapped)")
            raise ReprMismatch(where, t, a)
        n = len(a)
        if t == "list[bool]":
            return struct.pack(f"<ii{n}i", n, n, *[1 if x else 0 for x in a])
        try:
            return struct.pack(f"<ii{n}{_ELEM_FMT[t]}", n, n, *a)  # exact int/float elements: C speed
        except (struct.error, OverflowError) as e:
            for k, x in enumerate(a):  # list[int] only: locate the out-of-i64 element (E.16)
                if x > _I64_MAX or x < _I64_MIN:
                    raise ServerFfiError(f"{where}[{k}]: {x} is outside the i64 range (refused, never wrapped)") from e
            raise ServerFfiError(f"{where}: {e}") from e  # pragma: no cover

    def _marshal_arg(self, t: str, v: Any, where: str) -> Any:
        """THE non-frozen marshal step for one scalar or `list[...]` argument, run ONCE per argument
        by `call` BEFORE `check_buffer_aliasing` and before any byte crosses (and driven by
        `_exact_boundary_probe`). Returns the wasm scalar or the packed list bytes."""
        if t in ELEM_BYTES:
            return self._pack_list(t, v, where)
        return self._scalar_in(t, v, where)

    def call(self, fn: str, param_types: list[str], args: list[Any], *, read_back: list[int], return_type: str, fuel: int | None, frozen: bool | None = None, alias_read_back: list[int] | None = None) -> CallResult:
        if threading.get_ident() != self.owner:
            raise ServerFfiError("a wasmtime Store is single-threaded: use ServerKernel.call (per-thread instances) or new_instance() on this thread")
        self.boundary_converted = None  # the ONE per-call report, reset at the pre-call (A4)
        wt = _wasmtime()
        f = self.exports.get(fn)
        if f is None or not isinstance(f, wt.Func):
            raise ServerFfiError(f"wasm exports no function named {fn} (exports: {', '.join(self.kernel.exports)})")
        if len(param_types) != len(args):
            raise ServerFfiError(f"{fn} takes {len(param_types)} params, got {len(args)} args")
        return_type = normalize_return_type(return_type)
        if return_type not in SCALAR_RETURNS:
            raise ServerFfiError(f"{fn}: unsupported return type {return_type} (server path returns {sorted(SCALAR_RETURNS)}; lists cross as out-buffers)")
        list_idx = [i for i, t in enumerate(param_types) if t in ELEM_BYTES]
        # M2a-3: array params (`Array[dtype]`) marshal through the typed-array
        # channel (array_buffer.py) — the 16-byte header + bulk element copy —
        # rather than the 8-byte list header.
        array_idx: dict[int, str] = {}
        array_ndim: dict[int, int] = {}  # M2b: 1 or 2, threaded to pack / read-back
        for i, t in enumerate(param_types):
            spec = array_param_spec(t)
            if spec is not None:
                array_idx[i], array_ndim[i] = spec
            elif t not in ELEM_BYTES and t not in SCALAR_PARAMS:
                raise ServerFfiError(f"unsupported param type {t} (param {i} of {fn})")
        for i in read_back:
            if i not in list_idx and i not in array_idx:
                raise ServerFfiError(f"read_back index {i} is not a list or array param")
        # spine 2.7a CG-5: the writability of EVERY array index in W is decided BEFORE the invoke (a read-only
        # out-buffer kept by the conservative row would otherwise be discovered only after the kernel ran)
        if array_idx and read_back and _status._fault() != "readonly_writeback_post_invoke":
            for i in read_back:
                if i in array_idx:
                    try:
                        ro = memoryview(args[i]).readonly
                    except (TypeError, ValueError):
                        continue  # not a (supported) buffer: the total marshaller check refuses it below, loudly
                    if ro:
                        raise _ab.ArrayMarshalError(f"{fn} param {i}: out-buffer is read-only; the write-back needs a writable buffer (refused before the call)")
        # #493b Mb1a (G-B1 / TO-B6): the `frozen` column is a constant `False`; anything else is refused
        if frozen is None:
            frozen = False
        problem = frozen_bit_problem(param_types, frozen)
        if problem is not None:
            raise ServerFfiError(f"{fn}: {problem}")
        # #493a A4: the ONE exact-type pass, ONCE per scalar/list argument (array kernels included,
        # #493b Mb1a), BEFORE the #494 aliasing authority (a non-`list` container takes OD1(a) here, so
        # `_admit_list_arg` sees only an exact list) and before any byte crosses.
        prepacked: dict[int, Any] = {}
        for i, t in enumerate(param_types):
            if i in array_idx:
                # #493b D.28 (4) / D.30: the exact container kind, ONCE per Array argument, BEFORE any pack;
                # a kind outside the admitted set (a subclass, `MaskedArray`, a 2-D memoryview / ctypes
                # array under T) is the OD1(a) fallback (CPython's own exception / value), never read raw
                problem = array_container_admitted(args[i], array_ndim[i], array_idx[i])
                if problem is not None:
                    raise ReprMismatch(f"{fn} param {i}", f"an exact Array container ({problem})", args[i])
                continue
            prepacked[i] = self._marshal_arg(t, args[i], f"{fn} param {i}")
        # #494: refuse caller-side buffer aliasing (the SAME/overlapping object passed to two
        # buffer params, one a mutated out-param) BEFORE any pack -- the list + array marshallers
        # both route through this ONE authority, so both twins are guarded identically.
        check_buffer_aliasing(fn, args, list(list_idx), list(array_idx), read_back if alias_read_back is None else alias_read_back)
        # G3 C9: a NON-mutated alias (the same list object bound to two list params) is still
        # identity-observable (`a == b` on one object is True by identity, `[nan] == [nan]` on two
        # buffers is not): never marshalled apart, it takes OD1(a) -- the CPython body, exact. The
        # MUTATED alias stays #494's loud refusal above (a locked decision).
        if len(list_idx) > 1 and _status._fault() != "no_alias_scan":
            outs = frozenset(read_back)
            for p, i in enumerate(list_idx):
                for j in list_idx[p + 1:]:
                    # a pair with a mutated member is #494's (refused above); this arm owns the rest
                    if i not in outs and j not in outs and args[i] is args[j]:
                        raise ReprMismatch(f"{fn} params {i} and {j}", "an unaliased list", args[j])
        if (list_idx or array_idx) and (self.alloc is None or self.heap_ptr is None or self.memory is None):
            raise ServerFfiError(f"{fn} has list/array params but the wasm exports no __alloc/__heap_ptr/memory")
        store = self.store
        # claim the instance BEFORE the first store operation (r4/NEW-1): from here every touch of the
        # Store happens with in_call set, under the same lock close() uses for its check-and-claim
        with self.kernel._stats_lock:
            if self.closed or self.kernel._closed:
                raise ServerFfiError(f"{fn}: this instance/kernel was closed")
            self.in_call = True
        sp: int | None = None
        budget = None
        try:
            if self.kernel.sandbox.metered:
                budget = self.kernel.sandbox.fuel if fuel is None else fuel
                if not isinstance(budget, int) or isinstance(budget, bool) or budget <= 0:
                    raise ValueError(f"fuel must be a positive int, got {budget!r}")
                store.set_fuel(budget)
            elif fuel is not None:
                raise ValueError("per-call fuel needs a metered sandbox: Sandbox(fuel=...)")
            sp = self.heap_ptr.value(store) if self.heap_ptr is not None else 0
            ptrs: dict[int, int] = {}
            array_meta: dict[int, dict] = {}
            outs: dict[int, Any] = {}

            def marshal() -> list:
                # 1. allocate EVERY list first (__alloc may grow memory), 8-byte rounded, alignment asserted
                for i in list_idx:
                    n = len(args[i])
                    size = (HEADER_BYTES + n * ELEM_BYTES[param_types[i]] + 7) & ~7
                    p = self._alloc_arg(store, size, fn, f"list param {i}", budget)
                    if (p + HEADER_BYTES) % 8 != 0:
                        raise ServerFfiError(f"list {i} of {fn} landed at unaligned offset {p}; the allocator layout changed")
                    ptrs[i] = p
                # 2. headers + elements
                for i in list_idx:
                    payload = prepacked[i]
                    try:
                        self.memory.write(store, payload, ptrs[i])
                    except IndexError as e:  # pragma: no cover - the bound check above makes this unreachable
                        raise _over_memory(f"{fn}: list param {i} does not fit in linear memory (memory cap {self.kernel.sandbox.memory_bytes} B): {e}") from e
                # 2b. M2a-3 array params: pack through the TOTAL runtime marshaller check
                # (array_buffer.pack_array_buffer -- a wrong-dtype / strided / wrong-ndim buffer throws
                # ArrayMarshalError loudly HERE, before a single byte crosses), alloc the ×8-header +
                # element payload, write it in ONE bulk copy.
                for i, dt in array_idx.items():
                    payload, meta = _ab.pack_array_buffer(args[i], dt, array_ndim[i])
                    array_meta[i] = meta
                    size = meta["alloc_size"]  # already a multiple of 8
                    p = self._alloc_arg(store, size, fn, f"array param {i}", budget)
                    # The ×8 header needs an 8-aligned BASE so the element region at ptr+16 keeps
                    # every dtype's width-alignment (B3).
                    if p % 8 != 0:
                        raise ServerFfiError(f"array {i} of {fn} landed at unaligned base {p}; the allocator layout changed")
                    try:
                        self.memory.write(store, payload, p)
                    except IndexError as e:  # pragma: no cover
                        raise _over_memory(f"{fn}: array param {i} does not fit in linear memory: {e}") from e
                    ptrs[i] = p
                # 3. scalars (A.4: a `str` argument is a fresh `[u32 len][UTF-8 bytes]` record, D-A3)
                call_args = []
                for i, t in enumerate(param_types):
                    if i in ptrs:  # a list or array param passes its buffer pointer
                        call_args.append(ptrs[i])
                    elif isinstance(prepacked[i], _StrArg):
                        call_args.append(self._str_record(store, prepacked[i].data, fn, i, budget))
                    else:
                        call_args.append(prepacked[i])
                return call_args

            def write_back() -> None:
                # 5. read the out-buffers back BEFORE releasing the heap. #521 (R-A3-7): this runs on
                # an OK status AND before a Python-level raise (settle writes back THEN raises), so a
                # read-back list is mirrored into the caller's own list here, in place -- the caller
                # sees CPython's (partial) mutation alongside the exception.
                # #573: the ONE list-header check, BEFORE any caller list is touched: the header
                # length the module left must still be the
                # length the caller passed, else `writeback-length-drift` (WritebackLengthDrift).
                for i in read_back:
                    if i in array_idx:
                        continue
                    (hdr_n,) = struct.unpack("<i", self.memory.read(store, ptrs[i], ptrs[i] + 4))
                    _check_writeback_length(fn, i, len(args[i]), hdr_n)
                for i in read_back:
                    if i in array_idx:
                        # M2a-3 array write-back: re-validate the header against the compiled-for
                        # (dtype, ndim, n) (drift/corruption is REFUSED, never truncated) and bulk copy
                        # the element region INTO the caller's out-buffer in place; `outs[i]` is None.
                        dt = array_idx[i]
                        n = array_meta[i]["n"]
                        total = _ab.array_alloc_size(n, dt)
                        payload = bytes(self.memory.read(store, ptrs[i], ptrs[i] + total))
                        nd = array_ndim[i]
                        elem_bytes = _ab.read_back_element_bytes(payload, dt, nd, n)
                        _ab.unpack_array_into(elem_bytes, args[i], dt, nd)
                        outs[i] = None
                        continue
                    t = param_types[i]
                    # every element crossed EXACTLY its repr, so the read-back is repr-exact (E.2)
                    n = len(args[i])
                    start = ptrs[i] + HEADER_BYTES
                    vals = list(struct.unpack(f"<{n}{_ELEM_FMT[t]}", self.memory.read(store, start, start + n * ELEM_BYTES[t])))
                    outs[i] = [bool(v) for v in vals] if t == "list[bool]" else vals
                    args[i][:] = outs[i]  # Python semantics: the caller's (exact) list mutated in place

            def classify_trap(e: BaseException) -> BaseException | None:
                # step (2): a GENUINE engine trap (wasmtime.Trap carrying a trap code) -> its named
                # refusal; out-of-fuel is the sandbox's bound. Anything else propagates unchanged.
                if isinstance(e, wt.Trap) and e.trap_code is not None:
                    if e.trap_code == wt.TrapCode.OUT_OF_FUEL:
                        return FuelExhausted(f"{fn}: fuel budget of {budget} exhausted (execution bounded by the sandbox)")
                    return WasmTrap(f"{fn}: wasm trap {e.trap_code.name}: {e.message.splitlines()[0]}")
                # not a genuine trap: never the trap arm (no fallback, no refusal routing) -- it
                # propagates loudly, named, with nothing written back
                if isinstance(e, wt.Trap):
                    raise WasmTrap(f"{fn}: wasm trap ?: {e.message.splitlines()[0]}") from e
                if isinstance(e, wt.WasmtimeError):
                    raise WasmTrap(f"{fn}: {str(e).splitlines()[0]}") from e
                return None

            rec = self.status
            rec.fn = fn
            rec.notes = self.exc_note_at.get(fn)  # #585: this export's note region, or None
            raw = _status.settle(rec, marshal, lambda a: f(store, *a), write_back, classify_trap=classify_trap)
            # the static result descriptor (the annotation, exact by construction after M1's D2; #493b: an
            # element return crosses as the Python scalar of the SAME kind, OD4(a))
            if return_type in ("str", "str | None"):
                value = self._read_str_result(store, fn, raw, optional=(return_type == "str | None"))
            else:
                value = _decode_result(return_type, raw)
            fuel_used = (budget - store.get_fuel()) if budget is not None else None
            heap = self.memory.data_len(store) if self.memory is not None else 0
            return CallResult(value=value, outs=outs, fuel_used=fuel_used, heap_bytes=heap)
        finally:
            # cleanup store ops inside the in-call window; a failure here must never pin in_call (r5/R5-3),
            # and each op is guarded on its own so one failure does not skip the other (r6/R6-5)
            try:
                if self.heap_ptr is not None and sp is not None:  # sp is None iff the prologue raised before reading it
                    self.heap_ptr.set_value(store, sp)
            except Exception:  # pragma: no cover
                pass
            # the status record is cleared by `status.settle`'s (entry) step alone (R-A3-6): a clear
            # here would mask the entry clear's own mutation control (V-F2)
            with self.kernel._stats_lock:
                self.in_call = False
                closed_meanwhile = self.kernel._closed
            if closed_meanwhile:  # closed while we were inside the call: release now, on the owner thread
                self.close()

    # ---- A.4 (spec 22-10-26-lib-a4-string-subset): the scalar str boundary (D-A3, R-A4-10, R-A4-11) ------------
    def _str_record(self, store, data: bytes, fn: str, i: int, budget) -> int:
        """Lay one `str` argument out as a fresh `[u32 len][UTF-8 bytes]` record (the export wrapper finishes it)."""
        size = 4 + len(data)
        p = self._alloc_arg(store, size, fn, f"str param {i}", budget)
        self.memory.write(store, struct.pack("<I", len(data)) + data, p)
        return p

    def _read_str_result(self, store, fn: str, raw: Any, *, optional: bool) -> Any:
        """R-A4-11: the returned `[u32 len][bytes]` record decoded STRICTLY (`utf-8`, never `utf-8-sig`, never
        `errors="replace"`: a decode failure is a `WasmInternalError`, a leading U+FEFF is kept); `0` is None for a
        `str | None` return and an internal error for a `str` one. Read before the heap pointer is restored."""
        from ..decorators import WasmInternalError

        p = int(raw or 0)
        fault = _status._fault()
        if p == 0:
            if fault == "str_zero_is_empty":
                return ""  # mutant (V-A4-4 zero-is-empty): the null record read as the empty string
            if optional:
                return None
            raise WasmInternalError(f"{fn}: the `str` return record is null (a `str` kernel never returns None)")
        size = self.memory.data_len(store)
        if p < 0 or p + 4 > size:
            raise WasmInternalError(f"{fn}: the str return record {p} is outside linear memory")
        (n,) = struct.unpack("<I", bytes(self.memory.read(store, p, p + 4)))
        if p + 4 + n > size:
            raise WasmInternalError(f"{fn}: the str return record {p} (+{n} B) is outside linear memory")
        data = bytes(self.memory.read(store, p + 4, p + 4 + n))
        codec, errors = "utf-8", "strict"
        if fault == "str_lenient_decode":
            errors = "replace"  # mutant (V-A4-4 lenient-decoder)
        if fault == "str_bom_stripped":
            codec = "utf-8-sig"  # mutant (V-A4-4 bom-stripped)
        try:
            return data.decode(codec, errors)
        except UnicodeDecodeError as e:
            raise WasmInternalError(f"{fn}: the kernel returned bytes that are not valid UTF-8 ({e.reason} at {e.start}); "
                                    "a strict decode never substitutes U+FFFD") from e

    # ---- spine M3 (plans/PLAN_spine_M3.md D-M3-2): THE invoker of a `__pyths_batch_*` export --------------------
    def _alloc8(self, store, size: int) -> int:
        """W1 (#509/#504, plans/PLAN_W1.md Root A): THE aligned-allocation rule of the server FFI (the JS twin
        is `__pyAlloc8` in crates/pyths_codegen_wasm/src/settle_call.js). Align the bump pointer up to 8, then
        request the size rounded up to 8: `__alloc` returns the old, now aligned, bump pointer, whatever the
        module's heap base (a v0.2.9 module's follows an odd-length string pool, #509) or the previous
        allocation left. Every list / array / str / batch allocation goes through here; the callers' arena
        reset (`__heap_ptr = sp`) reclaims the padding. The callers keep their alignment asserts as the
        invariant's tripwire.

        #625: a request whose size the module cannot hold never crosses -- wasmtime converts the Python int to the
        i32 parameter modulo 2**32, so `2**32 + 8` would arrive as 8 -- and the returned pointer is read UNSIGNED
        (a pointer >= 2**31 comes back negative, and `Memory.write` / `read` index a negative offset from the END
        of memory). A request the module refuses traps (`__ovf = OVF_HEAP_EXHAUSTED`): the callers' trap arms."""
        if self.heap_ptr is not None:  # the emitter exports `__heap_ptr` with `__alloc`; presence-guarded
            hp = self.heap_ptr.value(store)
            if hp & 7 or _status._fault() == "heap_align_always":  # a write costs ~5x a read: only when misaligned
                self.heap_ptr.set_value(store, (hp + 7) & ~7)
        req = (size + 7) & ~7
        if not 0 <= req <= _status.HEAP_LIMIT:
            raise HeapRequestRefused(f"allocating {size} B exceeds the 32-bit linear memory of a WASM module "
                                     f"({_status.HEAP_LIMIT} B at most): memory cap")
        return self.alloc(store, req) & 0xFFFFFFFF

    def _failed_alloc_cause(self, store, exc: BaseException | None) -> str:
        """#625: the cause of a failed host-side allocation, decided by THE classifier (`status.alloc_failure_cause`)
        from the trap code and `__ovf`, which is consumed here (a host-side failure happens before or outside the
        call, so no settle arm would clear it)."""
        return _status.alloc_failure_cause(exc, _status.take_heap_cause(self.status) if exc is not None else 0)

    def _alloc_arg(self, store, size: int, fn: str, what: str, budget) -> int:
        """#625: THE host allocation of one call argument (`what`: "list param i" / "array param i" / "str param i"),
        `size` bytes, before a single byte is written. A failure is classified once (`_failed_alloc_cause`) and keeps
        the sandbox's established diagnostic for its cause:
        - fuel: `FuelExhausted("{fn}: fuel budget of {budget} exhausted while allocating {what}")`, from the trap;
        - memory (`__alloc` refused, the host's range refusal, or a returned pointer past the memory):
          `SandboxViolation("{fn}: allocating {size} B for {what} exceeded the sandbox memory cap ({cap} B):
          memory.grow refused")`, no chained engine exception;
        - a genuine trap: the same prefix with the trap's first line, from the trap."""
        wt = _wasmtime()
        head = f"{fn}: allocating {size} B for {what} exceeded the sandbox memory cap ({self.kernel.sandbox.memory_bytes} B)"
        p: int | None = None
        try:
            p = self._alloc8(store, size)
        except (wt.Trap, HeapRequestRefused) as e:
            cause = self._failed_alloc_cause(store, e)
            if cause == _status.ALLOC_FUEL:
                raise FuelExhausted(f"{fn}: fuel budget of {budget} exhausted while allocating {what}") from e
            if cause != _status.ALLOC_MEMORY or _status._fault() == "alloc_engine_text":
                raise SandboxViolation(f"{head}: {getattr(e, 'message', str(e)).splitlines()[0]}") from e
            e.with_traceback(None)  # not kept: its traceback is a cycle through wasmtime's frame (see `_batch_alloc`)
        if p is not None and p + size <= self.memory.data_len(store):
            return p
        # memory (p is None: `__alloc` or the host refused; else a module whose `__alloc` hands back a pointer past
        # the memory): raised OUTSIDE the handler, as the post-call bound check always raised it
        raise _over_memory(f"{head}: memory.grow refused")

    def _batch_alloc(self, store, size: int) -> int:
        """#625: one engine batch buffer. Memory (classified once, `_failed_alloc_cause`) is `BatchOutOfMemory` (the
        chunk halves, R-A2-7); fuel and a genuine trap propagate unchanged, as they always did."""
        wt = _wasmtime()
        p: int | None = None
        try:
            p = self._alloc8(store, size)
        except (wt.Trap, HeapRequestRefused) as e:
            if self._failed_alloc_cause(store, e) != _status.ALLOC_MEMORY:
                raise
            # dropped with its traceback: wasmtime's frame in it holds the trap (a cycle that would keep this frame,
            # `call_batch`'s and `run_batch`'s alive with every chunk past a halving)
            e.with_traceback(None)
        if p is None or p % 8 or p + size > self.memory.data_len(store):
            # memory: `__alloc` refused, the request is past the 32-bit heap, or (a module that predates the checked
            # allocator) the pointer it handed back is past the memory
            raise _status.BatchOutOfMemory(f"allocating {size} B for a batch exceeded the sandbox memory cap "
                                           f"({self.kernel.sandbox.memory_bytes} B)")
        return p

    def call_batch(self, fn: str, columns: Sequence[Any], args: Sequence[Any], *, fuel: int | None = None,
                   row_base: int = 0, label_of: Any = None, rerun: Any = None,
                   n_rows: int | None = None) -> "BatchResult":
        """ONE crossing: write the `pyths-0.2.10-arrow-batch-v1` InBatch of `columns` (wire `NormalizedColumn`s) and
        `args` (`layout.ArgSlot`s) into fresh linear memory, invoke the batch entry once, decide its outcome through
        the ONE status authority (`status.read_batch_status`: a trap first, then the OutRecord), and copy the result
        column out. The heap pointer is restored on every path (nothing survives the call); no caller buffer is ever
        an argument (R-A2-12). Only `data/_batch.run_batch` calls this (the single-invoker lint)."""
        if threading.get_ident() != self.owner:
            raise ServerFfiError("a wasmtime Store is single-threaded: use ServerKernel.call_batch (per-thread instances)")
        wt = _wasmtime()
        from ..data import layout as _L

        row = (self.kernel.exports_table or {}).get(fn)
        f = self.exports.get(fn)
        if row is None or row["kind"] != "batch" or not isinstance(f, wt.Func):
            raise ServerFfiError(f"{fn} is not a batch entry of this module (exports: {', '.join(self.kernel.exports)})")
        if self.alloc is None or self.heap_ptr is None or self.memory is None:
            raise ServerFfiError(f"{fn}: an engine module exports __alloc / __heap_ptr / memory; this one does not")
        store = self.store
        with self.kernel._stats_lock:
            if self.closed or self.kernel._closed:
                raise ServerFfiError(f"{fn}: this instance/kernel was closed")
            self.in_call = True
        sp: int | None = None
        try:
            budget = None
            if self.kernel.sandbox.metered:
                budget = self.kernel.sandbox.fuel if fuel is None else fuel
                store.set_fuel(budget)
            elif fuel is not None:
                raise ValueError("per-call fuel needs a metered sandbox: Sandbox(fuel=...)")
            sp = self.heap_ptr.value(store)
            t0 = time.perf_counter_ns()
            base = self._batch_alloc(store, _L.batch_size(columns, args))
            out = self._batch_alloc(store, _L.OUT_RECORD_SIZE)
            if _status._fault() == "batch_out_aliases_input":
                out = base  # (mutant V-A2-12: the OutRecord out-parameter is the caller-written InBatch)
            self.memory.write(store, _L.write_batch(columns, args, base=base, n_rows=n_rows), base)
            self.memory.write(store, bytes(_L.OUT_RECORD_SIZE), out)
            in_tag, in_mk = struct.unpack("<II", bytes(self.memory.read(store, base + _L.IN_HEADER_SIZE,
                                                                         base + _L.IN_HEADER_SIZE + 8))) \
                if columns else (0, 0)
            # R-A3-9: the status globals are reset and read ONLY by the status authority (the scalar
            # `settle` and this batch arm share `reset_status` / `read_refuse`)
            srec = self.status
            srec.fn = fn
            srec.notes = None  # the batch arm reads no notes
            _status.reset_status(srec)
            srec.clean = False  # the batch entry runs (it may leave a row's status set)
            t1 = time.perf_counter_ns()
            ret, trap = None, None
            try:
                ret = f(store, base, out)
            except (wt.Trap, wt.WasmtimeError) as e:  # a trap is classified FIRST, by the status authority
                # no traceback: kept here it is a frame -> local -> traceback -> frame cycle that holds `run_batch`'s frame,
                # so every result chunk, past the return of a batch that halved
                trap = e if _status._fault() == "batch_trap_keeps_traceback" else e.with_traceback(None)
            t2 = time.perf_counter_ns()
            refuse = _status.read_refuse(srec)
            # #625: the cause a trap carries, consumed here (never left set past the failing exit)
            heap_ovf = _status.take_heap_cause(srec) if trap is not None else 0
            rec = bytes(self.memory.read(store, out, out + _L.OUT_RECORD_SIZE))
            kmsg = None
            mptr, mlen = struct.unpack_from("<II", rec, _L.OUT_MSG)
            if trap is None and mptr and 0 <= mlen <= 1 << 20 and mptr + mlen <= self.memory.data_len(store):
                kmsg = bytes(self.memory.read(store, mptr, mptr + mlen)).decode("utf-8", errors="replace")
            _status.read_batch_status(fn, ret, rec, trap, refuse, row_base=row_base, label_of=label_of, rerun=rerun,
                                      fuel=budget, kernel_message=kmsg, ovf=heap_ovf,
                                      exceptions=self.kernel.exceptions)
            tag, mk, n, nc, vptr, optr, dptr, dlen = struct.unpack_from("<8I", rec, _L.OUT_RESULT)
            size = self.memory.data_len(store)
            vlen = (n + 7) // 8
            # A.4 A4-E (R-A4-24): a UTF8 result carries (n + 1) i32 offsets; every other result carries none
            utf8 = tag == _L.UTF8
            olen = 4 * (n + 1)
            if (dptr + dlen > size) or (vptr and vptr + vlen > size) or (bool(vptr) != bool(nc)) \
                    or (bool(optr) != utf8) or (utf8 and optr + olen > size):
                from ..decorators import WasmInternalError

                raise WasmInternalError(f"{fn}: the result descriptor is out of bounds or malformed")
            data = bytes(self.memory.read(store, dptr, dptr + dlen)) if dlen else b""
            validity = bytes(self.memory.read(store, vptr, vptr + vlen)) if vptr else None
            offsets = bytes(self.memory.read(store, optr, optr + olen)) if utf8 else None
            stats = None
            if _status._fault() == "engine_str_row_stats":
                # test-only (V-A4-13 witness validity): the test-faults kernel's per-row working high / low water
                stats = struct.unpack_from("<qq", rec, _L.OUT_A)
            t3 = time.perf_counter_ns()
            used = (budget - store.get_fuel()) if budget is not None else None
            return BatchResult(tag, mk, n, nc, data, validity, write_ns=t1 - t0, invoke_ns=t2 - t1, read_ns=t3 - t2,
                               fuel_used=used, in_type_tag=in_tag, in_missing_kind=in_mk, offsets=offsets,
                               row_stats=stats)
        finally:
            try:
                if sp is not None:
                    self.heap_ptr.set_value(store, sp)
            except Exception:  # pragma: no cover
                pass
            with self.kernel._stats_lock:
                self.in_call = False
                closed_meanwhile = self.kernel._closed
            if closed_meanwhile:
                self.close()

    def memory_bytes(self, start: int, stop: int) -> bytes:
        """Raw linear memory (the K7 byte-identity test dumps a written list with this)."""
        return bytes(self.memory.read(self.store, start, stop))


class _StrArg:
    """A strictly-encoded `str` argument (the marshal step's pre-pass result; laid out by `_str_record`)."""

    __slots__ = ("data",)

    def __init__(self, data: bytes):
        self.data = data


def _decode_result(return_type: str, raw: Any) -> Any:
    """THE return decode: the static result descriptor (M1 D2 refuses any `return` whose repr differs
    from the annotation; #493b OD4(a): an element return is the Python scalar of the SAME kind)."""
    if return_type == "int":
        return int(raw)
    if return_type == "float":
        return float(raw)
    if return_type == "bool":
        return bool(raw)
    if return_type == "None":
        return None
    # A.4 codex r1 B2: no silent None for a kind this decode has no arm for (the str kinds are decoded before it)
    return _undecodable_return(return_type, "scalar")


_kernels = weakref.WeakSet()
atexit.register(_shutdown)


def mutated_list_params(node) -> frozenset[str]:
    """Names of list params the kernel assigns INTO (`out[i] = ...`, `out[i] += ...`): the
    server path reads exactly those back and writes them into the caller's lists in place, so
    the Python semantics (mutation visible to the caller) are preserved. Static, from the same
    statically-checked def the build compiled."""
    import ast

    names: set[str] = set()

    def base_name(t) -> str | None:
        while isinstance(t, ast.Subscript):
            t = t.value
        return t.id if isinstance(t, ast.Name) else None

    def targets(t) -> None:
        if isinstance(t, ast.Subscript):
            nm = base_name(t)
            if nm:
                names.add(nm)
        elif isinstance(t, (ast.Tuple, ast.List)):
            for e in t.elts:
                targets(e)
        elif isinstance(t, ast.Starred):
            targets(t.value)

    for sub in ast.walk(node):
        if isinstance(sub, ast.Assign):
            for t in sub.targets:
                targets(t)
        elif isinstance(sub, (ast.AugAssign, ast.AnnAssign)):
            targets(sub.target)
        elif isinstance(sub, (ast.For, ast.comprehension)):
            targets(sub.target)
        elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
            nm = base_name(sub.func.value)
            if nm and sub.func.attr in {"append", "extend", "insert", "pop", "clear", "sort", "reverse", "remove"}:
                names.add(nm)
    params = {a.arg for a in node.args.posonlyargs + node.args.args}
    return frozenset(n for n in names if n in params)


_LENGTH_CHANGING = {"append", "extend", "insert", "pop", "clear", "remove", "sort", "reverse"}
# builtins that only READ a list (or copy it): a list parameter may be passed to these
_READ_ONLY_BUILTINS = {"len", "min", "max", "sum", "abs", "any", "all", "sorted", "list", "tuple", "enumerate", "zip",
                       "reversed", "iter", "range", "float", "int", "bool", "str", "print", "isinstance"}


_IMM_ELEMENT_NAMES = {"int", "float", "bool", "str", "bytes", "complex"}


def _ann_head(e) -> str | None:
    """The head name of an annotation (`list`, `typing.List` -> `List`, `builtins.int` -> `int`)."""
    import ast
    if isinstance(e, ast.Name):
        return e.id
    if isinstance(e, ast.Attribute) and isinstance(e.value, ast.Name) and e.value.id in ("typing", "builtins"):
        return e.attr
    return None


def _ann_union_members(e):
    import ast
    if isinstance(e, ast.BinOp) and isinstance(e.op, ast.BitOr):
        return (_ann_union_members(e.left) or [e.left]) + (_ann_union_members(e.right) or [e.right])
    if isinstance(e, ast.Subscript):
        h = _ann_head(e.value)
        if h == "Optional":
            return [e.slice]
        if h == "Union":
            return list(e.slice.elts) if isinstance(e.slice, ast.Tuple) else [e.slice]
    return None


def _ann_is_none(e) -> bool:
    import ast
    return (isinstance(e, ast.Constant) and e.value is None) or _ann_head(e) == "None"


def _ann_deep_immutable(e) -> bool:
    import ast
    if _ann_is_none(e):
        return True
    ms = _ann_union_members(e)
    if ms is not None:
        return all(_ann_deep_immutable(m) for m in ms)
    if isinstance(e, (ast.Name, ast.Attribute)):
        return _ann_head(e) in _IMM_ELEMENT_NAMES
    if isinstance(e, ast.Subscript):
        h = _ann_head(e.value)
        if h in ("tuple", "Tuple"):
            sl = e.slice
            if isinstance(sl, ast.Tuple):
                if not sl.elts:
                    return True  # tuple[()]
                if len(sl.elts) == 2 and isinstance(sl.elts[1], ast.Constant) and sl.elts[1].value is Ellipsis:
                    return _ann_deep_immutable(sl.elts[0])  # tuple[X, ...]
                return all(_ann_deep_immutable(x) for x in sl.elts)
            return _ann_deep_immutable(sl)
        if h in ("frozenset", "FrozenSet"):
            return _ann_deep_immutable(e.slice)
    return False


def _ann_join(a, b):
    if a == b and a[0] in ("imm", "array"):
        return a
    if a[0] == "list" and b[0] == "list":
        return ("list", _ann_join(a[1], b[1]))
    return ("opaque",)


def element_shape(e, top: bool = True):
    """#601: what an element read of a list/Array parameter reaches (the Python copy of the Rust
    `list_params.rs::element_shape`): ("imm",) a deep-immutable value, ("list", inner),
    ("array", ndim_left), or ("opaque",) when not proven. CPython hands out the element OBJECT
    itself (`Objects/listobject.c::list_subscript` / `listiter_next` / `list_contains`), so a read is
    a pure value read only when that object cannot be mutated through the reference."""
    import ast
    if _ann_deep_immutable(e):
        return ("imm",)
    ms = _ann_union_members(e)
    if ms is not None:
        ms = [m for m in ms if not (top and _ann_is_none(m))]
        if not ms:
            return ("opaque",)
        acc = element_shape(ms[0], top)
        for m in ms[1:]:
            acc = _ann_join(acc, element_shape(m, top))
        return acc
    if isinstance(e, (ast.Name, ast.Attribute)):
        return ("list", ("opaque",)) if _ann_head(e) in ("list", "List") else ("opaque",)
    if isinstance(e, ast.Subscript):
        h = _ann_head(e.value)
        if h in ("list", "List"):
            return ("list", element_shape(e.slice, False))
        if h == "Array" and isinstance(e.slice, (ast.Name, ast.Attribute)):
            return ("array", 1)  # `Array[dtype]`: one dimension
        if h == "Array" and isinstance(e.slice, ast.Tuple) and len(e.slice.elts) == 2:
            nd = e.slice.elts[1]
            if isinstance(nd, ast.Constant) and type(nd.value) is int and nd.value >= 1:
                return ("array", nd.value)
    return ("opaque",)


def _shape_index(shape, width: int = 1):
    if shape[0] == "list":
        return shape[1]
    if shape[0] == "array":
        return ("array", shape[1] - width) if shape[1] > width else ("imm",)
    return shape


def _chain_exposes(shape, links) -> bool:
    """#601: the subscript chain `p[links[0]][links[1]]...` (root-outward) may alias mutable data of `p`."""
    import ast
    fresh = False
    for k, ix in enumerate(links):
        is_slice = isinstance(ix, ast.Slice) or (isinstance(ix, ast.Tuple) and any(isinstance(x, ast.Slice) for x in ix.elts))
        if is_slice:
            fresh = k > 0 and shape[0] == "list"
        else:
            shape = _shape_index(shape, max(len(ix.elts), 1) if isinstance(ix, ast.Tuple) else 1)
            fresh = False
    return not (shape == ("imm",) or (fresh and _shape_index(shape) == ("imm",)))


def unsupported_list_use(node) -> str | None:
    """A reason the server path must NOT bind this kernel, or None. The read-back honours
    exactly one shape -- element assignment INTO a list parameter through its own name, with
    the length unchanged. Anything the read-back could get silently wrong is refused here
    (opus m1.5 r1/S2), never ignored: a list parameter that is ALIASED (`tmp = out`), REBOUND
    (`out = ...`), passed to a call, deleted from, slice-assigned, or mutated by a
    length-changing method.

    Completeness note (opus m1.5 r2/NEW-7, corrected r3/N7): the predicate is syntactic and
    checks every BINDING SITE a list parameter can flow through -- assignment / annotated /
    walrus values, loop iterables (`for tmp in [out]`), call arguments, and return values --
    via `flows_out`; a nested-list box (`box = [out]; box[0][0] = k`) compiles and is caught by
    the assignment arm; a tuple-RHS alias `tmp, n = out, len(out)` is caught by the same arm
    (flows_out walks the RHS tuple) AND refused by the compiler at pyths 0.2.4. Assignment TARGETS
    are checked too (`target_leak`, r5/R5-1): `[out][0][0] = v` and its literal/tuple/nested/
    augmented siblings compile at 0.2.4 and are refused here. The rule is positional, not a list of
    shapes: every expression of every statement -- values, targets, iterables, call arguments,
    returns, bare expressions -- is walked, and a list parameter may appear only indexed by an element (never a slice), iterated,
    tested for membership (`x in out`), or passed to a read-only builtin. A future tier that admits new statement kinds must
    add them to the walk."""
    import ast

    # v0.2.5 M2c: the SAME aliasing/rebinding/length-change hazards apply to a numeric
    # `Array[dtype, ndim]` out-parameter (the server writes it back IN PLACE through the total
    # marshaller, so an alias / rebinding / non-standard mutation would be lost exactly as for a
    # list). Guard both; an over-broad refusal here is SOUND (the kernel falls to the Python/browser
    # path, still correct) — never a silent wrong write-back. #493b Mb1a: `p.shape` / `p.ndim` on an
    # ARRAY param is a HEADER read (the D.28 FORM `p.shape[k]`), not a flow-out -- the row narrows to
    # the params actually written (mirrors the Rust `list_params.rs` Attribute arm); any other
    # attribute use stays a flow-out.
    list_params = {
        a.arg for a in node.args.posonlyargs + node.args.args
        if a.annotation is not None
        and (ast.unparse(a.annotation).startswith("list[") or ast.unparse(a.annotation).startswith("Array["))
    }
    array_params = {
        a.arg for a in node.args.posonlyargs + node.args.args
        if a.annotation is not None and ast.unparse(a.annotation).startswith("Array[")
    }
    if not list_params:
        return None
    # #601: the element shape of each list param (the ONE authority the admitted reads consult)
    shapes = {a.arg: element_shape(a.annotation) for a in node.args.posonlyargs + node.args.args if a.arg in list_params}

    def exposes(name: str) -> bool:
        return _shape_index(shapes[name]) != ("imm",)

    def is_param(e) -> bool:
        return isinstance(e, ast.Name) and e.id in list_params

    def base_name(t) -> str | None:
        while isinstance(t, ast.Subscript):
            t = t.value
        return t.id if isinstance(t, ast.Name) else None

    def rebinds(t) -> str | None:
        if isinstance(t, ast.Name) and t.id in list_params:
            return t.id
        if isinstance(t, (ast.Tuple, ast.List)):
            for e in t.elts:
                r = rebinds(e)
                if r:
                    return r
        if isinstance(t, ast.Starred):
            return rebinds(t.value)
        return None

    def flows_out(expr) -> str | None:
        """A list param used as a VALUE anywhere in `expr` (not merely indexed by an element, iterated, tested for membership
        or passed to a read-only builtin) may create an alias the read-back cannot see -- e.g.
        `tmp = out if c else out`, `tmp = [out][0]`, `tmp = out or other` (codex m1.5 r2/#1)."""
        allowed_ids: set[int] = set()
        inner_links = {id(e.value) for e in ast.walk(expr) if isinstance(e, ast.Subscript)}
        for e in ast.walk(expr):
            if isinstance(e, ast.Subscript) and id(e) not in inner_links:
                # #601: an OUTERMOST subscript chain rooted at a param is admitted only when its value
                # cannot alias a mutable element of the param
                links, root = [], e
                while isinstance(root, ast.Subscript):
                    links.append(root.slice)
                    root = root.value
                if is_param(root) and not isinstance(links[-1], ast.Slice) and not _chain_exposes(shapes[root.id], links[::-1]):
                    allowed_ids.add(id(root))
                # out[i]: an element read (a SLICE of the param is a list value -- r8/N8-2 -- not admitted)
            if isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id in _READ_ONLY_BUILTINS:
                for a in e.args:
                    # #601: every read-only builtin but len/bool reads the elements
                    if is_param(a) and (e.func.id in ("len", "bool") or not exposes(a.id)):
                        allowed_ids.add(id(a))  # len(out)
            elif (isinstance(e, ast.Attribute) and is_param(e.value) and e.value.id in array_params
                  and e.attr in ("shape", "ndim")):
                allowed_ids.add(id(e.value))  # a.shape[k] / a.ndim: the array HEADER read (#493b Mb1a)
            elif isinstance(e, ast.Compare):
                # ONLY `x in out` / `x not in out` (the param as the RIGHT operand of a membership test)
                # is an element-wise read. A list param on either side of ==/!=/</<=/>/>= (or as the
                # LEFT operand of `in`) is a list-to-list comparison, which the WASM lowering performs on
                # HANDLES, not contents (opus m1.5 r7/NEW-1: `if out == o:` decided the wrong branch and
                # corrupted the caller's list) -- refused, and recorded upstream.
                for op, c in zip(e.ops, e.comparators):
                    if isinstance(op, (ast.In, ast.NotIn)) and is_param(c) and not exposes(c.id):
                        allowed_ids.add(id(c))
        for e in ast.walk(expr):
            if is_param(e) and id(e) not in allowed_ids:
                return e.id
        return None

    def target_leak(t) -> str | None:
        """An assignment TARGET may reach a list param ONLY as a subscript chain rooted at the
        param's own name (`out[i]`, `out[i][j]` -- the mutation the read-back honours). A target
        that reaches it any other way (`[out][0][0] = v`, `(out,)[0][0] = v`, `[[out]][0][0][0]`)
        is a boxed alias the read-back cannot see (opus m1.5 r5/R5-1)."""
        if rebinds(t):
            return None  # a plain rebinding (`out = ...`) is reported by the rebinding arm with its own message
        if isinstance(t, (ast.Tuple, ast.List)):
            for e in t.elts:
                r = target_leak(e)
                if r:
                    return r
            return None
        if isinstance(t, ast.Starred):
            return target_leak(t.value)
        if isinstance(t, ast.Subscript) and base_name(t) in list_params:
            # the legitimate shape; the INDEX expressions may still carry an alias (`out[[out][0][0]]`)
            n = t
            while isinstance(n, ast.Subscript):
                r = flows_out(n.slice)
                if r:
                    return r
                n = n.value
            return None
        return flows_out(t)

    def call_arm_finding(v) -> bool:
        """A DIRECT list-param argument to a call the Call arm will REPORT (not a read-only builtin,
        which that arm admits) -- the one case the generic walk defers so the message stays
        "passed to a call" (r6/R6-2: a read-only builtin never qualifies, so `print(out, [out])`
        is still refused by the walk)."""
        return (isinstance(v, ast.Call)
                and not (isinstance(v.func, ast.Name) and v.func.id in _READ_ONLY_BUILTINS)
                and (any(is_param(a) for a in v.args) or any(is_param(kw.value) for kw in v.keywords)))

    # fields that BIND (target position): routed through target_leak; every other expression child
    # of a statement-like node is a VALUE position: routed through flows_out (r6/R6-1 -- positional,
    # not a list of shapes; `for`/`if`/`while`/`assert`/`del`/`with`/`except`/`match` included)
    target_fields = {ast.Assign: {"targets"}, ast.AnnAssign: {"target"}, ast.AugAssign: {"target"}, ast.For: {"target"},
                     ast.AsyncFor: {"target"}, ast.comprehension: {"target"}, ast.withitem: {"optional_vars"},
                     ast.NamedExpr: {"target"}, ast.Delete: {"targets"}}
    stmt_like = (ast.stmt, ast.comprehension, ast.withitem, ast.ExceptHandler, ast.match_case, ast.NamedExpr)

    for sub in ast.walk(node):
        # ---- specific arms first: they own the precise messages ------------------------------------
        if isinstance(sub, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            value = sub.value
            targets = sub.targets if isinstance(sub, ast.Assign) else [sub.target]
            if value is not None:
                leaked = flows_out(value)
                if leaked:
                    return f"list parameter `{leaked}` is aliased (it flows into `{ast.unparse(value)}`): writes through the alias could not be read back"
            for t in targets:
                r = rebinds(t)
                if r:
                    return f"list parameter `{r}` is rebound inside the kernel: the caller's list would no longer be the one mutated"
                if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Slice) and base_name(t) in list_params:
                    return f"slice assignment into list parameter `{base_name(t)}` may change its length"
            for t in targets:
                leaked = target_leak(t)
                if leaked:
                    return f"list parameter `{leaked}` is aliased through the assignment target `{ast.unparse(t)}`: a boxed write could not be read back"
        elif isinstance(sub, (ast.AugAssign, ast.For, ast.AsyncFor, ast.comprehension)):
            r = rebinds(sub.target)
            if r:
                return f"list parameter `{r}` is rebound inside the kernel"
            t = sub.target
            if isinstance(sub, ast.AugAssign) and isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Slice) and base_name(t) in list_params:
                return f"slice assignment into list parameter `{base_name(t)}` may change its length"
            leaked = target_leak(t)
            if leaked:
                return f"list parameter `{leaked}` is aliased through the assignment target `{ast.unparse(t)}`: a boxed write could not be read back"
            # the THIRD binding site (opus m1.5 r3/N1): `for tmp in [out]:` binds tmp to the list itself;
            # `for x in out:` yields ELEMENTS and is fine -- reuse flows_out (len(out)/range(len(out)) stay allowed).
            # (A comprehension's iterable is reached first by the positional walk of its enclosing statement,
            # so this arm is only ever the `For` statement's -- r7/NEW-3.)
            if isinstance(sub, (ast.For, ast.AsyncFor)) and not is_param(sub.iter):
                leaked = flows_out(sub.iter)
                if leaked:
                    return f"list parameter `{leaked}` is aliased: it flows into a loop iterable (`{ast.unparse(sub.iter)}`), so the loop variable may alias it"
        elif isinstance(sub, ast.Delete):
            for t in sub.targets:
                if base_name(t) in list_params:
                    return f"`del` on list parameter `{base_name(t)}` changes its length"
        elif isinstance(sub, ast.Call):
            if isinstance(sub.func, ast.Attribute) and is_param(sub.func.value) and sub.func.attr in _LENGTH_CHANGING:
                return f"`{sub.func.value.id}.{sub.func.attr}(...)` changes/reorders list parameter `{sub.func.value.id}` in a way the read-back cannot honour"
            if call_arm_finding(sub):
                who = next((a for a in sub.args if is_param(a)), None) or next(kw.value for kw in sub.keywords if is_param(kw.value))
                return f"list parameter `{who.id}` is passed to a call: mutation through the callee could not be read back"
        elif isinstance(sub, ast.Return) and sub.value is not None:
            leaked = flows_out(sub.value)
            if leaked:
                return f"list parameter `{leaked}` is returned (or flows into the return value)"
        elif isinstance(sub, ast.Expr):  # a bare expression statement (`print([out])`) -- r5/R5-2, latent today
            if not call_arm_finding(sub.value):
                leaked = flows_out(sub.value)
                if leaked:
                    return f"list parameter `{leaked}` is aliased: it flows into a bare expression `{ast.unparse(sub.value)}` (a loop iterable or a call), so an alias could escape"
        elif isinstance(sub, ast.ExceptHandler) and sub.name in list_params:
            return f"list parameter `{sub.name}` is rebound by `except ... as {sub.name}`"
        elif isinstance(sub, ast.match_case):
            for pat in ast.walk(sub.pattern):
                nm = getattr(pat, "name", None) or getattr(pat, "rest", None)
                if isinstance(nm, str) and nm in list_params:
                    return f"list parameter `{nm}` is rebound by a match pattern"
        # ---- the positional walk: EVERY immediate expression child of a statement-like node ---------
        if isinstance(sub, stmt_like):
            tf = target_fields.get(type(sub), set())
            # target fields FIRST so a rebinding is diagnosed as such (`with o as out` names `out`, not `o` -- r7/NEW-4)
            fields = sorted(ast.iter_fields(sub), key=lambda fv: 0 if fv[0] in tf else 1)
            for field, value in fields:
                for ch in (value if isinstance(value, list) else [value]):
                    if not isinstance(ch, ast.expr):
                        continue
                    if field in tf:
                        r = rebinds(ch)
                        if r:
                            return f"list parameter `{r}` is rebound in the `{field}` position of a `{type(sub).__name__}`"
                        leaked = target_leak(ch)
                    elif field == "iter" and is_param(ch) and not exposes(ch.id):
                        leaked = None  # `for x in out:` yields elements (#601: deep-immutable ones)
                    elif isinstance(sub, ast.Expr) and call_arm_finding(ch):
                        leaked = None  # reported by the Call arm (visited next by ast.walk)
                    else:
                        leaked = flows_out(ch)
                    if leaked:
                        return (f"list parameter `{leaked}` reaches `{ast.unparse(ch)}` in the `{field}` position of a "
                                f"`{type(sub).__name__}`: a list parameter may only be indexed, iterated, tested for membership (`x in out`), or passed to a read-only builtin")
    return None


def bind_positional(fn, args: tuple, kwargs: dict) -> list[Any]:
    """Map a Python call (positional and/or keyword) onto the kernel's positional parameter
    order, applying defaults, so the server path accepts every call the Python body would."""
    sig = inspect.signature(fn)
    bound = sig.bind(*args, **kwargs)
    bound.apply_defaults()
    return [bound.arguments[p] for p in sig.parameters]
