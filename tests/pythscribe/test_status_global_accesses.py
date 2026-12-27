"""The pip server path's host global accesses per call, counted (no wall clock).

A wasmtime-py global access costs microseconds (a write several times a read), so the count per call is the cost of
the crossing. A call that follows a call whose status record was proven clean writes no status global and reads only
the ones that carry its outcome (`__ovf`, `__err_code`, `__err_msg`); `__heap_ptr` is rewritten before an allocation
only when it is misaligned. The value rows pin what the saved writes must never change: a status a previous call left
set is never reported by a later call (CPython clears the error indicator where it consumes it,
`Python/errors.c _PyErr_Clear`; a bare `raise TypeError` carries no message, `Objects/exceptions.c`).

Paired controls (`PYTHSCRIBE_TEST_FAULT`): `status_reset_always` (the entry reset made unconditional again) and
`heap_align_always` (the realignment written on every allocation) turn the counts RED; `clean_ignores_msg` (a caught
`raise X("msg")` not seen at the exit), `entry_keeps_clean` (the record marked dirty neither before nor after the
kernel runs) and `kernel_keeps_clean` (the flag a call nested before the kernel set kept after the kernel) turn a value
row RED.
"""
from __future__ import annotations

import contextlib

import pytest

from conftest import gate
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from pythscribe.build import BuildError, find_pyths
from pythscribe.runtime import wasmtime_available

KSRC = '''
from pythscribe import wasm


@wasm(fuel=20_000_000)
def k(mode: int, xs: list[int]) -> int:
    s = 0
    for x in xs:
        s = s + x
    if mode == 1:
        raise ValueError("bad value")
    if mode == 2:
        raise TypeError
    if mode == 3:
        try:
            raise ValueError("inner")
        except ValueError:
            s = s + 100
    if mode == 4:
        s = s * 4611686018427387904 * 4
        i = 0
        while i < 100000000:
            i = i + 1
    return s
'''
XS = [3, 1, 4, 1, 5]


@pytest.fixture(autouse=True)
def _jit_on(monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)


@pytest.fixture
def kernel(import_source):
    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(wasmtime_available(), "wasmtime-py required for the server path")
    from pythscribe import binding_of

    m = import_source(KSRC, "status_counts")
    assert m.k(0, list(XS)) == 14
    b = binding_of(m.k)
    assert b.mode == "server", b.mode_reason
    inst = b.server._instance()
    # non-vacuity: the module carries the three outcome globals the count is about
    assert inst.ovf is not None and inst.err_code is not None and inst.err_msg is not None
    return m.k, inst


def counted(monkeypatch, inst, call):
    """Run `call()` with every `wasmtime.Global` access counted, by which global it touched."""
    import wasmtime as wt

    names = {id(inst.ovf): "status", id(inst.err_code): "status", id(inst.err_msg): "status",
             id(inst.heap_ptr): "heap"}
    if inst.refuse is not None:
        names[id(inst.refuse)] = "status"
    c = {"status_w": 0, "status_r": 0, "heap_w": 0, "heap_r": 0}
    real_set, real_get = wt.Global.set_value, wt.Global.value

    def cset(self, store, v):
        k = names.get(id(self))
        if k:
            c[k + "_w"] += 1
        return real_set(self, store, v)

    def cget(self, store):
        k = names.get(id(self))
        if k:
            c[k + "_r"] += 1
        return real_get(self, store)

    with monkeypatch.context() as mp:
        mp.setattr(wt.Global, "set_value", cset)
        mp.setattr(wt.Global, "value", cget)
        out = call()
    return out, c


def _misaligned(inst) -> int:
    return 1 if inst.heap_ptr.value(inst.store) & 7 else 0


def test_status_counts_clean_call_after_clean_call(kernel, monkeypatch):
    k, inst = kernel
    k(0, list(XS))  # the previous call: clean
    extra = _misaligned(inst)
    v, c = counted(monkeypatch, inst, lambda: k(0, list(XS)))
    assert v == 14
    # no status write; one read each of __ovf, __err_code, __err_msg
    assert (c["status_w"], c["status_r"]) == (0, 3), c
    # __heap_ptr: the entry read, the alignment read (+ a write only if misaligned), the restore write
    assert (c["heap_w"], c["heap_r"]) == (1 + extra, 2), c


def test_status_counts_after_a_raise_and_after_a_caught_message(kernel, monkeypatch):
    k, inst = kernel
    with pytest.raises(ValueError) as ei:
        k(1, list(XS))  # the raising call clears the record where it reads it
    assert str(ei.value) == "bad value"
    _, c = counted(monkeypatch, inst, lambda: k(0, list(XS)))
    assert (c["status_w"], c["status_r"]) == (0, 3), c
    assert k(3, list(XS)) == 114  # the handler takes the caught raise's message out with its class (#717)
    _, c = counted(monkeypatch, inst, lambda: k(0, list(XS)))
    assert (c["status_w"], c["status_r"]) == (0, 3), c  # so the record is proven clean at that exit


@pytest.mark.parametrize("fault,field", [("status_reset_always", "status_w"), ("heap_align_always", "heap_w")])
def test_status_counts_control_red(kernel, monkeypatch, fault, field):
    k, inst = kernel
    k(0, list(XS))
    extra = _misaligned(inst)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    v, c = counted(monkeypatch, inst, lambda: k(0, list(XS)))
    assert v == 14  # the value is unchanged under the lever: only the count moves
    clean = {"status_w": 0, "heap_w": 1 + extra}[field]
    assert c[field] > clean, (fault, c)  # RED: the count the clean path saves is spent again


def _message_ptr(monkeypatch, k, inst) -> int:
    """The `__err_msg` value a raise with a message sets (read by the host as it reports `ValueError("bad value")`)."""
    import wasmtime as wt

    seen = []
    real_get = wt.Global.value

    def cget(self, store):
        v = real_get(self, store)
        if self is inst.err_msg and v:
            seen.append(v)
        return v

    with monkeypatch.context() as mp:
        mp.setattr(wt.Global, "value", cget)
        with pytest.raises(ValueError):
            k(1, list(XS))
    assert seen, "non-vacuity: the raise with a message set __err_msg"
    return seen[0]


def _stale_rows(k, plant=None):
    """(1) a raise with a message caught inside the kernel, then a message-less raise: TypeError(), as CPython;
    (2) a call that set __ovf and then trapped (its status never read), then a clean call: its value.
    `plant` wraps the caught-raise call: it leaves a message pending, as a kernel whose handler kept it would."""
    assert k(0, list(XS)) == 14
    if plant is None:
        assert k(3, list(XS)) == 114
    else:
        with plant():
            assert k(3, list(XS)) == 114
    with pytest.raises(TypeError) as ei:
        k(2, list(XS))
    row1 = str(ei.value)
    assert k(0, list(XS)) == 14
    with pytest.raises(Exception) as ei:
        k(4, list(XS))
    assert type(ei.value).__name__ == "FuelExhausted", ei.value
    try:
        row2 = k(0, list(XS))
    except OverflowError as e:
        row2 = e
    return row1, row2


def test_status_never_stale(kernel):
    k, _ = kernel
    row1, row2 = _stale_rows(k)
    assert row1 == "", "CPython's `raise TypeError` has no message; a caught earlier message must not leak"
    assert row2 == 14, "an __ovf left by a trapped call must not refuse the next clean call"


@pytest.mark.parametrize("fault,row", [("clean_ignores_msg", 0), ("entry_keeps_clean", 1)])
def test_status_never_stale_control_red(kernel, monkeypatch, fault, row):
    k, inst = kernel
    plant = None
    if fault == "clean_ignores_msg":
        # the emitted handler clears the caught message (#717), so the exit check is planted from the host: the record
        # a kernel that kept the message would leave
        from pythscribe.runtime import status as st

        ptr = _message_ptr(monkeypatch, k, inst)
        real = st.settle

        def kept(rec, marshal, call_fn, write_back, fallback=None, **kw):
            def run(a):
                raw = call_fn(a)
                inst.err_msg.set_value(inst.store, ptr)  # the kernel returns with the caught message pending
                return raw
            return real(rec, marshal, run, write_back, fallback, **kw)

        @contextlib.contextmanager
        def plant():
            with monkeypatch.context() as mp:
                mp.setattr(st, "settle", kept)
                yield
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    got = _stale_rows(k, plant)
    want = ("", 14)
    assert got[row] != want[row], (fault, got)  # RED: the stale status reaches the later call


def _nested_rows(k, monkeypatch):
    """#717 item 1: a call on the same instance runs between the outer call's entry and its kernel (from `marshal`: a
    finalizer, a handler); the outer kernel then sets __ovf and traps; the next call must report its own value."""
    from pythscribe.runtime import status as st

    real = st.settle
    armed = [True]

    def nested(rec, marshal, call_fn, write_back, fallback=None, **kw):
        m = marshal
        if armed[0]:
            armed[0] = False

            def m():
                assert k(0, list(XS)) == 14  # the nested call: clean, proven clean at its exit
                return marshal()
        return real(rec, m, call_fn, write_back, fallback, **kw)

    assert k(0, list(XS)) == 14
    with monkeypatch.context() as mp:
        mp.setattr(st, "settle", nested)
        with pytest.raises(Exception) as ei:
            k(4, list(XS))
        assert not armed[0], "non-vacuity: the nested call ran"
    assert type(ei.value).__name__ == "FuelExhausted", ei.value
    try:
        return k(0, list(XS))
    except OverflowError as e:
        return e


def test_status_never_stale_nested_call(kernel, monkeypatch):
    k, _ = kernel
    assert _nested_rows(k, monkeypatch) == 14, "an __ovf left by the outer trapped kernel must not refuse the next call"


def test_status_never_stale_nested_call_control_red(kernel, monkeypatch):
    k, _ = kernel
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "kernel_keeps_clean")
    got = _nested_rows(k, monkeypatch)
    assert got != 14, got  # RED: the flag the nested call set survives the outer kernel
