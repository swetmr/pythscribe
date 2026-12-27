"""#585 round 6: `raise C()` on a user class, and the bound host's model check on the error path only.

* R6-2 (Codex r5 #1): `raise C()` (no argument) on a user class is admitted, as on main. CPython makes the same fresh
  `C` instance for `raise C` and `raise C()` whenever constructing `C` is `BaseException`'s own
  (`Python/ceval.c:do_raise`, `Objects/typeobject.c:type_call`); the bound host checks that at the sink, a host with no
  namespace decodes only a row the module text fixes.
* R6-4 (Codex r5 #3): the bound pip host no longer walks every row before every call. An ESCAPING raise checks the
  raised row only (`status._escape_stale`); a raise that meets a handler in the kernel bumps the module's
  `__exc_dispatch` counter, and the host then checks the rows the called export names (`exception_uses`,
  `status._dispatch_stale`). A failed check runs CPython's own function; nothing was written back.

Paired RED controls: `exc_note_dropped` / `exc_uses_dropped` (compiler), `exc_model_check_skipped` (host).

Round 7 (R7-1) replaced the round-6 dispatch counter and the export-wide check by the kernel's note log (each class a
run read, checked alone: `tests/pythscribe/test_custom_exc_585_r7.py`); the expectations below that name what is checked
are round 7's (an escape notes its own class; a dispatch checks the classes the run read, not the export's set).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from conftest import gate
from pythscribe.runtime import ServerKernel, wasmtime_available
from pythscribe.runtime import abi as _abi
from pythscribe.runtime import status as S

SRC = '''\
class C1(ValueError):
    pass


class C2(C1):
    pass


def caught(n: int) -> int:
    try:
        if n > 0:
            raise C1()
    except ValueError:
        return 7
    return n


def escape(n: int) -> int:
    if n > 0:
        raise C2()
    return n


def miss(n: int) -> int:
    try:
        if n > 0:
            raise C1()
    except KeyError:
        return -1
    return n


def by_handler(n: int) -> int:
    try:
        if n > 0:
            raise KeyError("k")
    except C1:
        return 5
    return n


def via_callee(n: int) -> int:
    try:
        escape(n)
    except KeyError:
        return 3
    return n


def by_tuple(n: int) -> int:
    try:
        if n > 0:
            raise KeyError("t")
    except (ZeroDivisionError, C2):
        return 4
    return n


def builtin_escape(n: int) -> int:
    if n > 0:
        raise KeyError("b")
    return n


def plain(xs: list[int]) -> int:
    t = 0
    for x in xs:
        t += x
    return t
'''
EXPORTS = ("caught", "escape", "miss", "by_handler", "via_callee", "by_tuple", "builtin_escape")


def _pyths(fault: str | None = None) -> list[str]:
    from test_custom_exc_585 import _earlier

    return _earlier(fault)


def _wasm(tmp_path: Path, fault: str | None = None) -> Path:
    src = tmp_path / "r6.ps"
    src.write_text(SRC, encoding="utf-8")
    out = tmp_path / "r6.wasm"
    cmd = _pyths(fault) + [
        "compile", str(src), "--target", "wasm", "-o", str(out), "--verbose"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, r.stderr
    assert "Skipped" not in r.stdout + r.stderr, r.stdout + r.stderr  # every function admitted (R6-2)
    return out


def _ns() -> dict:
    ns: dict = {"__name__": "r6"}
    exec(compile(SRC, "r6", "exec"), ns)  # noqa: S102 -- the oracle
    return ns


def _out(call):
    try:
        return ("ok", call())
    except BaseException as e:  # noqa: BLE001 -- a user class may derive from BaseException
        return ("err", type(e), e.args)


def _bound(tmp_path, fault=None):
    ns = _ns()
    k = ServerKernel.from_wasm(_wasm(tmp_path, fault), name="r6")
    k.exceptions.bind_function(ns["caught"])
    return k, ns


def _k(k, fn, n):
    return _out(lambda: k.call(fn, ["int"], [n], return_type="int").value)


def _py(ns, fn, n):
    return _out(lambda: ns[fn](n))


# ---- R6-2: admitted, CPython-equal on every pip lane -----------------------------------------------------------------
def test_585_r6_raise_call_form_admitted_and_listed(tmp_path):
    sec = _abi.read_abi_section(_wasm(tmp_path).read_bytes())
    # (round 7: every export whose run can read a user class -- `escape` raises `C2`; `builtin_escape` names none;
    # `via_callee` reads `C2` through its callee; `by_tuple` names `C2` in a tuple handler)
    assert sec["exception_uses"] == {"caught": [100], "by_handler": [100], "miss": [100], "via_callee": [101],
                                     "by_tuple": [101], "escape": [101]}, sec.get("exception_uses")


def test_585_r6_raise_call_form_bound_equals_cpython(tmp_path):
    gate(wasmtime_available(), "wasmtime-py required")
    k, ns = _bound(tmp_path)
    for fn in EXPORTS:
        for n in (0, 1):
            assert _k(k, fn, n) == _py(ns, fn, n), (fn, n)
    k.close()


def test_585_r6_raise_call_form_unbound_closed_rows(tmp_path):
    """No namespace: the rows are closed (plain bodies), so the decode is the row's class, CPython's name and MRO."""
    gate(wasmtime_available(), "wasmtime-py required")
    k = ServerKernel.from_wasm(_wasm(tmp_path), name="r6")
    ns = _ns()
    for fn in EXPORTS:
        for n in (0, 1):
            got, want = _k(k, fn, n), _py(ns, fn, n)
            if want[0] == "ok":
                assert got == want, (fn, n)
            else:
                assert [c.__name__ for c in got[1].__mro__] == [c.__name__ for c in want[1].__mro__] and got[2] == want[2]
    k.close()


# ---- R6-4: the state changes; every path stays CPython's ------------------------------------------------------------
def _bad_init(self, *a):
    raise TypeError("ctor")


MUTATIONS = {
    "init-raises": lambda ns: setattr(ns["C1"], "__init__", _bad_init),
    "rebound-to-keyerror": lambda ns: ns.__setitem__("C1", KeyError),
    "rebound-to-factory": lambda ns: ns.__setitem__("C2", lambda: ValueError("f")),
    "new-returns-other": lambda ns: setattr(ns["C1"], "__new__", staticmethod(lambda cls, *a: TypeError("n"))),
}


@pytest.mark.parametrize("mutation", sorted(MUTATIONS))
def test_585_r6_state_changed_after_load_equals_cpython(tmp_path, mutation):
    gate(wasmtime_available(), "wasmtime-py required")
    k, ns = _bound(tmp_path)
    for fn in EXPORTS:  # before the change: the kernel's own run
        assert _k(k, fn, 1) == _py(ns, fn, 1)
    MUTATIONS[mutation](ns)
    for fn in EXPORTS:
        for n in (1, 0, 1):
            g, w = _k(k, fn, n), _py(ns, fn, n)
            assert g[:2] == w[:2] and (g[0] == "ok" or g[2] == w[2]), (mutation, fn, n, g, w)
    k.close()


def test_585_r6_stale_fallback_leaves_the_status_clear(tmp_path):
    """R-A3-6: a call exits with every status global clear. A stale model (the escape check, the dispatch check) ends the
    kernel's run without a write-back and runs CPython's function: the escaped code is not left in `__err_code`."""
    gate(wasmtime_available(), "wasmtime-py required")
    k, ns = _bound(tmp_path)
    MUTATIONS["rebound-to-factory"](ns)  # C2 -> a factory of ValueError: `escape` and `by_tuple` read it
    inst = k._instance()
    assert inst.err_code is not None
    for fn in ("escape", "by_tuple"):
        assert _k(k, fn, 1)[:2] == _py(ns, fn, 1)[:2]
        assert inst.err_code.value(inst.store) == 0, fn
        assert inst.err_msg is None or inst.err_msg.value(inst.store) == 0, fn
    k.close()


def _count_holds(monkeypatch) -> list:
    seen: list = []
    real = S.CustomExceptions.holds

    def holds(self, codes, fault=None):
        seen.append(tuple(codes))
        return real(self, codes, fault)
    monkeypatch.setattr(S.CustomExceptions, "holds", holds)
    real_all = S.CustomExceptions.model_holds

    def model_holds(self, fault=None):  # round 5's registry-wide check: recorded as the whole registry
        seen.append(("all",))
        return real_all(self, fault)
    monkeypatch.setattr(S.CustomExceptions, "model_holds", model_holds)
    return seen


def test_585_r6_success_path_checks_nothing(tmp_path, monkeypatch):
    """A call that raises nothing reads no class (CPython's own run reads none): zero checks, whatever the registry."""
    gate(wasmtime_available(), "wasmtime-py required")
    k, ns = _bound(tmp_path)
    seen = _count_holds(monkeypatch)
    for fn in EXPORTS:
        assert _k(k, fn, 0) == ("ok", 0)
    assert k.call("plain", ["list[int]"], [[1, 2, 3]], return_type="int").value == 6
    assert seen == []
    k.close()


def test_585_r6_error_paths_check_what_they_read(tmp_path, monkeypatch):
    """An escape checks the raised row only; a dispatch checks the rows the run read; a builtin raise that meets a user
    handler reads that handler's class (round 7: the run's note log, one check per call)."""
    gate(wasmtime_available(), "wasmtime-py required")
    k, ns = _bound(tmp_path)
    seen = _count_holds(monkeypatch)
    _k(k, "escape", 1)
    assert seen == [(101,)]
    seen.clear()
    _k(k, "caught", 1)
    assert seen == [(100,)]
    seen.clear()
    _k(k, "caught", 0)  # nothing noted since the last check: nothing read, nothing checked
    _k(k, "builtin_escape", 1)  # a builtin's escape reads no class of the module
    assert seen == []
    _k(k, "by_handler", 1)
    assert seen == [(100,)]
    seen.clear()
    _k(k, "miss", 1)  # the raise of C1 (the `KeyError` handler names no user class), then its escape: one row
    assert seen == [(100,)]
    k.close()


# ---- paired RED controls ---------------------------------------------------------------------------------------------
def test_585_r6_control_every_call_check_goes_red(tmp_path, monkeypatch):
    """Round 5's per-call scan restored (`exc_model_check_every_call`): the success path checks the whole registry
    on every call (RED for `test_585_r6_success_path_checks_nothing`)."""
    gate(wasmtime_available(), "wasmtime-py required")
    k, ns = _bound(tmp_path)
    seen = _count_holds(monkeypatch)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "exc_model_check_every_call")
    assert _k(k, "caught", 0) == ("ok", 0)
    assert seen[0] == ("all",)  # RED: the whole registry, on a call that raised nothing
    k.close()


@pytest.mark.parametrize("fault", ["exc_note_dropped", "exc_uses_dropped"])
def test_585_r6_control_compiler_dispatch_unreported_goes_red(tmp_path, fault):
    """The kernel's dispatch goes unreported: after `C1.__init__` raises, the caught raise returns the kernel's 7
    where CPython raises `TypeError("ctor")` (RED)."""
    gate(wasmtime_available(), "wasmtime-py required")
    k, ns = _bound(tmp_path, fault)
    MUTATIONS["init-raises"](ns)
    assert _py(ns, "caught", 1)[1] is TypeError
    assert _k(k, "caught", 1) == ("ok", 7)  # RED
    k.close()


def test_585_r6_control_host_check_skipped_goes_red(tmp_path, monkeypatch):
    gate(wasmtime_available(), "wasmtime-py required")
    k, ns = _bound(tmp_path)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "exc_model_check_skipped")
    MUTATIONS["rebound-to-factory"](ns)
    assert _py(ns, "escape", 1)[1] is ValueError
    assert _k(k, "escape", 1)[1] is not ValueError  # RED: the decode ran on a model the module no longer has
    k.close()


def test_585_r6_exception_uses_reader_refuses_malformed():
    rows = {100: ("C1", ("C1", "ValueError", "Exception", "BaseException", "object"))}
    exports = {"f": {}}
    assert _abi.exception_uses({"exception_uses": {"f": [100]}}, rows, exports) == {"f": (100,)}
    assert _abi.exception_uses({}, rows, exports) == {}
    for bad in ({}, [], {"g": [100]}, {"f": []}, {"f": [101]}, {"f": [100, 100]}, {"f": "100"}):
        with pytest.raises(_abi.AbiMismatchError) as ei:
            _abi.exception_uses({"exception_uses": bad}, rows, exports)
        assert ei.value.field == "exception_uses" and "`exception_uses`" in str(ei.value), ei.value
