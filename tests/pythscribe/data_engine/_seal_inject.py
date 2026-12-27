"""A pytest plugin (`-p _seal_inject`, with `PYTHSCRIBE_SEAL_INJECT=<name>`): one way the immutable-type flag can fail,
forced before the remote transport is imported, so `remote._seal_classes` must select the audit seal for every class.
The patches are lifted once `remote` is imported (a patched `ctypes.c_ulong` would break other ctypes users); an audit
hook cannot be removed, so the `witness_hook` policy refuses `ctypes.cdata` only until then (wasmtime's own bridge
reads through `from_address` too; the review's witness, refusing it for good, is `test_638_r4_codex_witness_imports`)."""
from __future__ import annotations

import ctypes
import os
import sys

from pythscribe.data import engine as E

# the injections that replace the build facts: their reason holds on every interpreter; every other one acts after
# the gate, so its reason is expected only where the gate admits this build (else the gate's own reason)
BUILD = ("build_facts_raise", "build_pypy", "build_309", "build_315", "build_debug", "build_free_threaded", "build_32bit")
INJECTIONS = {  # name -> the start of `remote._SEAL_WHY` it must produce
    "witness_hook": "PermissionError: raw address access denied",
    "probe_oserror": "OSError: injected",
    "probe_valueerror": "ValueError: injected",
    "probe_memoryerror": "MemoryError: injected",
    "production_refused": "PermissionError: injected after the probe",
    "offset_unconfirmed": "offset-unconfirmed",
    "word_mismatch": "_SealUnconfirmed: the word of Shipment is not its flags",
    "readback_dropped": "_SealUnconfirmed: the flag did not hold on WorkerUdf",
    "readback_raises": "OSError: injected on the write of _StrictView",
    "build_facts_raise": "RuntimeError: injected",
    "build_pypy": "implementation",
    "build_309": "version",
    "build_315": "version",
    "build_debug": "debug",
    "build_free_threaded": "free-threaded",
    "build_32bit": "pointer-width",
}
_REAL_WORD = ctypes.c_ulong
_REAL_OFFSET = E._type_flags_offset
_REAL_FACTS = E._build_facts
_HOOK = {"on": False}


class _Word:
    """A real `c_ulong` at an address whose write is dropped, or raises (a write that does not hold)."""

    def __init__(self, word, mode: str, name: str):
        self._word, self._mode, self._name = word, mode, name

    @property
    def value(self):
        return self._word.value

    @value.setter
    def value(self, v):
        if self._mode == "raise":
            raise OSError(f"injected on the write of {self._name}")
        if self._mode != "drop":
            self._word.value = v


def _shim(*, first=None, after_probe=None, nth=None, mode=None, name=""):
    """`ctypes.c_ulong` replaced: `first` raised by every `from_address`; `after_probe` raised once the probe answered;
    the `nth` production word (1-based, after the probe) wrapped in `_Word(mode)`."""
    state = {"after": False, "n": 0}

    class Shim:
        @staticmethod
        def from_address(address):
            if first is not None:
                raise first
            if state["after"] and after_probe is not None:
                raise after_probe
            word = _REAL_WORD.from_address(address)
            if state["after"]:
                state["n"] += 1
                if state["n"] == nth:
                    return _Word(word, mode, name)
            return word

    def offset():
        try:
            return _REAL_OFFSET()
        finally:
            state["after"] = True

    ctypes.c_ulong = Shim
    E._type_flags_offset = offset


def _facts(**over):
    def facts():
        f = _REAL_FACTS()
        f.update(over)
        return f

    E._build_facts = facts


def apply(name: str) -> None:
    if name not in INJECTIONS:
        raise SystemExit(f"unknown seal injection {name!r}")
    if name == "witness_hook":
        def policy(event, args):
            if event == "ctypes.cdata" and _HOOK["on"]:
                raise PermissionError("raw address access denied")

        _HOOK["on"] = True
        sys.addaudithook(policy)
    elif name.startswith("probe_"):
        _shim(first={"oserror": OSError, "valueerror": ValueError, "memoryerror": MemoryError}[name[6:]]("injected"))
    elif name == "production_refused":
        _shim(after_probe=PermissionError("injected after the probe"))
    elif name == "offset_unconfirmed":
        E._type_flags_offset = lambda: None
    elif name == "word_mismatch":
        E._type_flags_offset = lambda: (lambda at: None if at is None else at + ctypes.sizeof(ctypes.c_void_p))(
            _REAL_OFFSET())
    elif name == "readback_dropped":  # the third production class (WorkerUdf): two are flagged already
        _shim(nth=3, mode="drop", name="WorkerUdf")
    elif name == "readback_raises":  # the fourth (_StrictView): three are flagged already
        _shim(nth=4, mode="raise", name="_StrictView")
    elif name == "build_facts_raise":
        def broken():
            raise RuntimeError("injected")

        E._build_facts = broken
    else:
        _facts(**{"build_pypy": {"implementation": "pypy"}, "build_309": {"version": (3, 9)},
                  "build_315": {"version": (3, 15)}, "build_debug": {"debug": True},
                  "build_free_threaded": {"free_threaded": True}, "build_32bit": {"pointer_bits": 32}}[name])


def lift() -> None:
    _HOOK["on"] = False
    ctypes.c_ulong = _REAL_WORD
    E._type_flags_offset = _REAL_OFFSET
    E._build_facts = _REAL_FACTS


INJECT = os.environ.get("PYTHSCRIBE_SEAL_INJECT", "")
if INJECT:
    apply(INJECT)
    try:
        from pythscribe.data import remote as _R  # noqa: F401  (sealed here, under the injection)
    finally:
        lift()


def pytest_terminal_summary(terminalreporter):
    from pythscribe.data import remote as R

    terminalreporter.write_line(f"seal: {R._SEAL_MODE}-mode inject={INJECT} why={R._SEAL_WHY}")
