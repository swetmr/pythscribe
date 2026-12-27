"""The path witness of the bulk string boundary rows (`test_strbulk_*.py`): ONE test-side authority that proves which
path ran, used by every gate before it asserts a value or a RED.

  * tripwire (T): the row-by-row form of each bulk step (`_normalize._check_utf8_rows`, `_normalize._rebase_rows`,
    `_assemble._str_objects`) replaced by a raiser for the duration of a block. A call that completes under (T) was
    done by the bulk steps.
  * spy (S): counts the calls into a function and the values it returns (a bulk step's declines).
  * zero-copy (Z): the data buffer of a bulk-built str result is the result chunk's own `bytes` (same address).
"""
from __future__ import annotations

import contextlib
import os

ROW_STEPS = {"utf8": ("_normalize", "_check_utf8_rows"), "rebase": ("_normalize", "_rebase_rows"),
             "result": ("_assemble", "_str_objects")}


class Tripped(AssertionError):
    """A row-by-row step ran inside a tripwire block."""


@contextlib.contextmanager
def tripwire(*steps: str):
    """(T) over `steps` (keys of ROW_STEPS; all of them when none is named)."""
    from pythscribe.data import _assemble, _normalize

    mods = {"_normalize": _normalize, "_assemble": _assemble}
    saved = []
    for k in steps or tuple(ROW_STEPS):
        mod, name = ROW_STEPS[k]
        m = mods[mod]
        saved.append((m, name, getattr(m, name)))

        def trip(*a, _k=k, **kw):
            raise Tripped(f"the row-by-row step {_k!r} ran")

        setattr(m, name, trip)
    try:
        yield
    finally:
        for m, name, f in saved:
            setattr(m, name, f)


@contextlib.contextmanager
def spy(module, name: str):
    """(S): yields a list that collects each call's return value."""
    f = getattr(module, name)
    seen: list = []

    def wrapped(*a, **kw):
        r = f(*a, **kw)
        seen.append(r)
        return r

    setattr(module, name, wrapped)
    try:
        yield seen
    finally:
        setattr(module, name, f)


@contextlib.contextmanager
def fault(name: str | None):
    """The pip test-fault channel set for a block (None: cleared)."""
    old = os.environ.get("PYTHSCRIBE_TEST_FAULT")
    if name is None:
        os.environ.pop("PYTHSCRIBE_TEST_FAULT", None)
    else:
        os.environ["PYTHSCRIBE_TEST_FAULT"] = name
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("PYTHSCRIBE_TEST_FAULT", None)
        else:
            os.environ["PYTHSCRIBE_TEST_FAULT"] = old


def outcome(call) -> tuple:
    """("ok", value) or ("raise", type name, message, row)."""
    try:
        return ("ok", call())
    except Tripped:
        raise
    except Exception as e:  # noqa: BLE001 -- the refusal is the observable
        return ("raise", type(e).__name__, str(e), getattr(e, "row", None))


def peak(fn) -> int:
    """tracemalloc's peak of `fn()` above what was allocated when it started."""
    import tracemalloc

    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        base = tracemalloc.get_traced_memory()[0]
        fn()
        return tracemalloc.get_traced_memory()[1] - base
    finally:
        tracemalloc.stop()
