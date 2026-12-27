"""`_Instance._pack_list` fast path (marshalling perf regression fix).

The server-path list marshaller validated every element in a Python loop (isinstance + i64 range
check + append) before `struct.pack`, ~15x slower than letting `struct.pack` validate at C speed.
For a marshalling-bound `@wasm` kernel (e.g. `hashed_energy`: two 6000-element list inputs, tiny
compute) that per-element loop dominated the runtime and made `@wasm` barely beat plain Python.

The fix packs the happy path directly through `struct.pack` and drops to the per-element loop ONLY
to locate the offending element when the fast path raises. These tests pin that the fast path is
byte-identical to the reference AND that every loud-fail contract is preserved -- i.e. the speedup is
not a silent behaviour change.

#493a M2 OD1(a) (the pip boundary, Python callers): a list argument must be EXACTLY its annotated
repr -- `type(a) is list` and every element's type exactly `int` / `float` / `bool` -- or the
marshaller raises the routing signal `ReprMismatch` BEFORE anything is packed (the decorator then
runs the CPython body on the caller's own list). The pre-M2 coercions (an int packed into a
`list[float]` as `float(x)`, a bool packed into a `list[int]` as 0/1, a 0/1 int into a `list[bool]`)
are gone: each is now a mismatch, never a converted pack. The i64 range arm stays a refusal
(`ServerFfiError` with the precise `[k]` index), located by the per-element loop the fast path drops
to.
"""
from __future__ import annotations

import re
import struct

import pytest

from pythscribe import runtime as _rt
from pythscribe.runtime import ReprMismatch, ServerFfiError, _Instance

pk = lambda t, a, where="p": _Instance._pack_list(None, t, a, where)  # _pack_list uses no instance state


def test_fast_path_bytes_are_identical_to_the_reference():
    a = [0, 1, -1, 2, 3, -5, 1_000_000, 2**62, -(2**62)]
    assert pk("list[int]", a) == struct.pack(f"<ii{len(a)}q", len(a), len(a), *a)
    f = [0.0, 1.5, -3.0, 4.0, 1e300, -1e-9, -0.0, float("inf"), float("nan")]
    assert pk("list[float]", f) == struct.pack(f"<ii{len(f)}d", len(f), len(f), *f)
    # M2 OD1(a): an int element of a `list[float]` is no longer packed as float(x) -- it is a repr
    # mismatch, raised before any byte is packed (the CPython body answers on the caller's list)
    with pytest.raises(ReprMismatch, match=r"p: a list is not exactly `list\[float\]`") as ei:
        pk("list[float]", [0.0, 1.5, 4])
    assert not isinstance(ei.value, ServerFfiError)


def test_bool_in_int_list_is_a_repr_mismatch_never_0_1():
    # M2 OD1(a): a bool in a `list[int]` is no longer packed as 0/1 (CPython keeps the bool); it is
    # the routing signal, never a converted pack and never a refusal
    with pytest.raises(ReprMismatch, match=r"p: a list is not exactly `list\[int\]`") as ei:
        pk("list[int]", [True, False, 5])
    assert not isinstance(ei.value, ServerFfiError)


@pytest.mark.parametrize(
    "t, a",
    [
        ("list[int]", [1, 2, 3.5, 4]),      # a float in an int list
        ("list[int]", [1, "x"]),            # a str in an int list
        ("list[float]", [1.0, "x"]),        # a str in a float list
        ("list[float]", [1.0, True]),       # a bool in a float list
        ("list[int]", (1, 2)),              # not a list (a tuple)
    ],
)
def test_wrong_typed_element_is_a_repr_mismatch(t, a):
    # NEGATIVE CONTROL: an invalid element never packs to (silently wrong) bytes; under M2 it is the
    # `ReprMismatch` routing signal, raised before the struct.pack fast path runs
    with pytest.raises(ReprMismatch, match=rf"p: a {type(a).__name__} is not exactly `{re.escape(t)}`") as ei:
        pk(t, a)
    assert not isinstance(ei.value, ServerFfiError)


@pytest.mark.parametrize("a, k", [([1, 2**70], 1), ([2**63, 1], 0), ([1, 2, -(2**63) - 1], 2)])
def test_error_locating_is_preserved(a, k):
    # NEGATIVE CONTROL: an exact-int list with an out-of-i64 element passes the exact test, so the
    # struct.pack fast path is what raises (a generic struct.error); the fallback loop must still
    # locate the PRECISE `[k]` and refuse it -- never a wrapped pack. Removing the loop makes this RED.
    with pytest.raises(ServerFfiError) as ei:
        pk("list[int]", a)
    assert f"p[{k}]: " in str(ei.value) and "outside the i64 range" in str(ei.value)


def test_list_bool_uses_the_loop_and_refuses_non_bool():
    # list[bool] packs exact bools on the per-element path; a 0/1 int (pre-M2: admitted) and a
    # non-0/1 int are both repr mismatches now
    packed = pk("list[bool]", [True, False, True, False])
    assert packed == struct.pack("<ii4i", 4, 4, 1, 0, 1, 0)
    for bad in ([True, 0, 1, False], [1, 2]):
        with pytest.raises(ReprMismatch, match=r"p: a list is not exactly `list\[bool\]`"):
            pk("list[bool]", bad)


def test_planted_coercion_is_observable(monkeypatch):
    """Paired control of the M2 tests above: plant the pre-M2 coercing marshaller (the exact-repr
    test `_non_exact` disabled) and each coercion they forbid becomes a silent pack -- the bytes the
    tests above refuse to produce -- so those tests cannot pass vacuously."""
    monkeypatch.setattr(_rt, "_non_exact", lambda t, v: False)
    assert pk("list[int]", [True, False, 5]) == struct.pack("<ii3q", 3, 3, 1, 0, 5)
    assert pk("list[float]", [0.0, 1.5, 4]) == struct.pack("<ii3d", 3, 3, 0.0, 1.5, 4.0)
    assert pk("list[bool]", [True, 0, 1, False]) == struct.pack("<ii4i", 4, 4, 1, 0, 1, 0)
