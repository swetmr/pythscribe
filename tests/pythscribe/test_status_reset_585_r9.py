"""#585 round 9 (R9-3): the round-8 inventory's `status_exception` row. `status_exception` resets the status record
as it reads it; `settle` also resets on entry, so the reset is observable only with that entry reset switched off
(the `no_entry_reset` test fault). Kept in its own file so it runs as a killer on the round-8 tree too
(`mutants_r8b.py`), where the round-9 rows fail by design."""
from __future__ import annotations

import sys
from pathlib import Path

from conftest import gate

from pythscribe.runtime import ServerKernel, wasmtime_available

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_custom_exc_585_r8 import (
    _wasm,
)


def _out(call):
    try:
        return ("ok", call())
    except BaseException as e:  # noqa: BLE001
        return ("err", type(e).__name__, tuple(repr(a) for a in e.args))


ESCAPE = '''\
class C0(ValueError):
    pass


def g(n: int) -> int:
    if n > 0:
        raise C0
    return n
'''


def test_585_r9_a_user_raise_resets_the_status_record_itself(tmp_path, monkeypatch):
    """`status_exception` resets the record as it reads it (its docstring's contract): with `settle`'s entry reset
    switched off (`no_entry_reset`), a call after an escaped `raise C0` returns its own value, not the stale code's
    class (the round-8 inventory's `status_exception` row; `mutants_r8b.r8b-py-se-reset-skipped`)."""
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "no_entry_reset")
    ns: dict = {"__name__": "w"}
    exec(compile(ESCAPE, "w", "exec"), ns)  # noqa: S102
    k = ServerKernel(_wasm(tmp_path, ESCAPE), name="w")
    k.exceptions.bind_function(ns["g"])
    first = _out(lambda: k.call("g", ["int"], [1], return_type="int").value)
    then = _out(lambda: k.call("g", ["int"], [0], return_type="int").value)
    k.close()
    assert first == ("err", "C0", ())
    assert then == ("ok", 0)


def test_585_r9_a_code_the_module_does_not_carry_names_its_message(monkeypatch):
    """`status_exception` for a user code (>= 100) the module's table does not carry: the generic `Exception` names
    the fn, the code and the kernel's pooled message (`raise E("m")`), and none when it pooled none
    (`mutants_r8b.r8b-py-se-generic-detail-dropped`). A record with no status globals; the pooled message is the one
    `_err_message` would read from linear memory."""
    from pythscribe.runtime import status as S

    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)
    rec = S.StatusRecord(None, None, None, None, None, "k")
    monkeypatch.setattr(S, "_err_message", lambda r: "the message")
    exc = S.status_exception(rec, 150)
    assert type(exc) is Exception
    assert str(exc) == ("k: custom exception (WASM error code 150) raised inside the @wasm kernel: the message")
    assert exc.wasm_err_code == 150
    monkeypatch.setattr(S, "_err_message", lambda r: None)
    assert str(S.status_exception(rec, 150)).endswith("raised inside the @wasm kernel")
