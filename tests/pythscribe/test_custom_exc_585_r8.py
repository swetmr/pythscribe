"""#585 round 8: the classes a run read belong to THAT run, and checking one raised class is O(1).

R8-1. The kernel's note region (`__exc_notes`) is consumed or discarded on every exit of every call -- a bound call,
an unbound call, an escape, a dispatch, a trap, fuel exhaustion -- so a later call never checks a class an earlier call
read (CPython: the reads are the executing frame's, `_PyEval_EvalFrameDefault`). The region is read from the memory the
module exports, under whatever name; a module that exports no memory is refused at instantiation.

R8-2. A class is validated once per (binding, type state), in one loop over its ancestry (never recursive), and the
validation is cached until `PyType_Modified` touches any class of its chain (`Objects/typeobject.c:
type_modified_unlocked` notifies the type watcher, `PyType_Watch`). A raise then costs one O(1) check of what CPython's
run reads and can change without `PyType_Modified`: the binding, the metaclass, `__name__`, the `__mro__` tuple. The
relation between the classes one run read is checked as `PyType_IsSubtype` decides it.

Paired RED controls: `exc_notes_carried` (round 7's exits), `exc_validation_uncached` (every raise re-validates),
`exc_relation_unchecked` (a redefined handler class of the same shape is taken for the ancestor).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate
from pythscribe.runtime import Sandbox, ServerKernel, wasmtime_available
from pythscribe.runtime import status as S

CODEX = None  # (built lazily per N: the module text of Codex r7's program)


def codex_source(n: int) -> str:
    """Codex r6 / r7's generator: N classes `C{i}(ValueError)`; `many_caught(i)` raises only `C{i}` and catches it as
    `ValueError`; `many_caught(-1)` (Codex's `many_ok`) raises nothing; `spin` catches `C0` and then loops."""
    src = "".join(f"class C{i}(ValueError):\n    pass\n" for i in range(n))
    src += "\ndef many_caught(n: int) -> int:\n    try:\n"
    src += "".join(f"        if n == {i}:\n            raise C{i}\n" for i in range(n))
    src += "    except ValueError:\n        return 7\n    return 0\n"
    src += ("\ndef spin(n: int) -> int:\n    t = 0\n    try:\n        raise C0\n    except ValueError:\n"
            "        t = 1\n    i = 0\n    while i < n:\n        i = i + 1\n    return t + i\n")
    return src


def chain_source(d: int) -> str:
    """Codex r7's B3 shape: `C0(ValueError)`, `C{i}(C{i-1})`; `leaf(1)` raises the deepest class and catches it as
    `ValueError`; `escape(1)` lets it leave the kernel."""
    src = "class C0(ValueError):\n    pass\n" + "".join(f"class C{i}(C{i - 1}):\n    pass\n" for i in range(1, d))
    last = f"C{d - 1}"
    src += (f"\ndef leaf(n: int) -> int:\n    try:\n        if n > 0:\n            raise {last}\n"
            "    except ValueError:\n        return 7\n    return 0\n")
    src += f"\ndef escape(n: int) -> int:\n    if n > 0:\n        raise {last}\n    return 0\n"
    return src


RELATE = '''\
class C0(ValueError):
    pass


class C1(C0):
    pass


def h(n: int) -> int:
    try:
        if n > 0:
            raise C1
    except C0:
        return 5
    return 0
'''

PLAIN = '''\
def add(n: int) -> int:
    return n + 1
'''


def _pyths() -> list[str]:
    from test_custom_exc_585 import _earlier

    return _earlier()


_BUILT: dict[str, bytes] = {}


def _wasm(tmp_path: Path, src: str) -> bytes:
    if src not in _BUILT:
        p = tmp_path / "r8.ps"
        p.write_text(src, encoding="utf-8")
        out = tmp_path / "r8.wasm"
        r = subprocess.run([*_pyths(), "compile", str(p), "--target", "wasm", "-o", str(out), "--verbose"],
                           capture_output=True, text=True, encoding="utf-8", timeout=900)
        assert r.returncode == 0, r.stderr
        assert "Skipped" not in r.stdout + r.stderr, r.stdout + r.stderr
        _BUILT[src] = out.read_bytes()
    return _BUILT[src]


def _ns(src: str) -> dict:
    ns: dict = {"__name__": "r8"}
    exec(compile(src + "\ndef anchor():\n    pass\n", "r8", "exec"), ns)  # noqa: S102 -- the oracle
    return ns


def _out(call):
    try:
        return ("ok", call())
    except BaseException as e:  # noqa: BLE001 -- a user class may derive from BaseException
        return ("err", type(e), e.args)


def _k(k, fn, n, **kw):
    return _out(lambda: k.call(fn, ["int"], [n], return_type="int", **kw).value)


def _py(fn, n):
    return _out(lambda: fn(n))


def _spy(monkeypatch) -> dict:
    """Counts every validation call: `_checked` (the per-class check a raise costs) and `_validate` (a full check of a
    class and its ancestry)."""
    n = {"checked": 0, "validate": 0}
    real_c, real_v = S.CustomExceptions._checked, S.CustomExceptions._validate

    def checked(self, *a):
        n["checked"] += 1
        return real_c(self, *a)

    def validate(self, *a):
        n["validate"] += 1
        return real_v(self, *a)
    monkeypatch.setattr(S.CustomExceptions, "_checked", checked)
    monkeypatch.setattr(S.CustomExceptions, "_validate", validate)
    return n


def _region(k):
    inst = k._instance()
    m = inst.exc_note_at[next(iter(inst.exc_note_at))]
    rows = len(k.exceptions.by_slot)
    return m[0], int.from_bytes(m[4:8], "little"), bytes(m[8 + 4 * rows:])


# ---- R8-1 (Codex r7 B1): an earlier call's notes never reach a later call -----------------------------------------------
def _codex_b1(tmp_path, monkeypatch, fault=None):
    """Codex's sequence: `many_caught(0)` unbound (it reads `C0`); bind through `anchor`; delete `C0`; `many_ok(-1)`
    twice. The export's Python function is kept only under an alias (the oracle), so the kernel has no same-name
    fallback: a stale check would be loud."""
    src = codex_source(3)
    ns = _ns(src)
    oracle = ns.pop("many_caught")
    k = ServerKernel(_wasm(tmp_path, src), name="r8")
    if fault:
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    assert _k(k, "many_caught", 0) == _py(oracle, 0) == ("ok", 7)
    k.exceptions.bind_function(ns["anchor"])
    del ns["C0"]
    got = [_k(k, "many_caught", -1), _k(k, "many_caught", -1)]
    k.close()
    return got, [_py(oracle, -1), _py(oracle, -1)]


def test_585_r8_unbound_notes_never_reach_a_later_call(tmp_path, monkeypatch):
    gate(wasmtime_available(), "wasmtime-py required")
    got, want = _codex_b1(tmp_path, monkeypatch)
    assert got == want == [("ok", 0), ("ok", 0)], got


def test_585_r8_control_notes_carried_goes_red(tmp_path, monkeypatch):
    """Round 7's unbound exit (the log left for the first bound call): the raise-free call checks the deleted `C0` and
    is refused (RED for `test_585_r8_unbound_notes_never_reach_a_later_call`)."""
    gate(wasmtime_available(), "wasmtime-py required")
    got, want = _codex_b1(tmp_path, monkeypatch, "exc_notes_carried")
    assert want == [("ok", 0), ("ok", 0)]
    assert got[0][0] == "err" and got[0][1].__name__ == "WasmInternalError", got  # RED


def _codex_b1_fuel(tmp_path, monkeypatch, fault=None):
    """Codex's second sequence: a bound, metered kernel; `spin` catches `C0` (a note) and then exhausts its fuel; delete
    `C0`; `many_ok(-1)` twice with no same-name fallback."""
    src = codex_source(3)
    ns = _ns(src)
    oracle = ns.pop("many_caught")
    k = ServerKernel(_wasm(tmp_path, src), name="r8", sandbox=Sandbox(fuel=10_000_000))
    k.exceptions.bind_function(ns["anchor"])
    if fault:
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    spun = _k(k, "spin", 10 ** 9, fuel=20_000)
    assert spun[0] == "err" and spun[1].__name__ == "FuelExhausted", spun
    del ns["C0"]
    got = [_k(k, "many_caught", -1), _k(k, "many_caught", -1)]
    region = _region(k)
    k.close()
    return got, [_py(oracle, -1), _py(oracle, -1)], region


def test_585_r8_fuel_exit_discards_the_notes(tmp_path, monkeypatch):
    gate(wasmtime_available(), "wasmtime-py required")
    got, want, region = _codex_b1_fuel(tmp_path, monkeypatch)
    assert got == want == [("ok", 0), ("ok", 0)], got
    assert region == (0, 0, bytes(3))  # pending, count and every seen byte clear


def test_585_r8_control_fuel_notes_carried_goes_red(tmp_path, monkeypatch):
    gate(wasmtime_available(), "wasmtime-py required")
    got, want, _region_ = _codex_b1_fuel(tmp_path, monkeypatch, "exc_notes_carried")
    assert got[0][0] == "err" and got[0][1].__name__ == "WasmInternalError", got  # RED


def test_585_r8_every_exit_leaves_the_region_empty(tmp_path):
    """Each exit kind, bound and unbound: return, escape, dispatch, fuel. After each call the region is empty."""
    gate(wasmtime_available(), "wasmtime-py required")
    src = codex_source(3)
    for bound in (False, True):
        ns = _ns(src)
        k = ServerKernel(_wasm(tmp_path, src), name="r8", sandbox=Sandbox(fuel=10_000_000))
        if bound:
            k.exceptions.bind_function(ns["anchor"])
        for fn, n, kw in (("many_caught", -1, {}), ("many_caught", 2, {}), ("spin", 3, {}),
                          ("spin", 10 ** 9, {"fuel": 20_000})):
            _k(k, fn, n, **kw)
            assert _region(k) == (0, 0, bytes(3)), (bound, fn, n)
        k.close()


# ---- R8-1 (Codex r7 B2): a module whose memory export is renamed reads its region --------------------------------------
@pytest.mark.parametrize("n", [1, 50, 500])
def test_585_r8_renamed_memory_checks_only_what_a_run_raised(tmp_path, monkeypatch, n):
    """gen_585's `patch-no-memory` shape (the memory export renamed): `many_ok` does 0 class validations and
    `many_caught(0)` exactly 1, at every N; after `del C0` with no same-name fallback the raise-free call keeps
    returning 0 (CPython's and main's answer)."""
    gate(wasmtime_available(), "wasmtime-py required")
    src = codex_source(n)
    ns = _ns(src)
    oracle = ns.pop("many_caught")
    w = _wasm(tmp_path, src)
    entry = b"\x06memory\x02"
    assert w.count(entry) == 1
    k = ServerKernel(w.replace(entry, b"\x06memorz\x02"), name="r8")
    k.exceptions.bind_function(ns["anchor"])
    cnt = _spy(monkeypatch)
    for _ in range(3):
        assert _k(k, "many_caught", -1) == _py(oracle, -1) == ("ok", 0)
    assert cnt == {"checked": 0, "validate": 0}, cnt
    for i in range(3):
        assert _k(k, "many_caught", 0) == _py(oracle, 0) == ("ok", 7)
        assert cnt["checked"] == i + 1, cnt  # one per call: the raised class only
    del ns["C0"]
    for _ in range(3):
        assert _k(k, "many_caught", -1) == _py(oracle, -1) == ("ok", 0)
    k.close()


# ---- R8-2 (Codex r7 B3): one raised leaf costs one check, never a recursion ------------------------------------------
@pytest.mark.parametrize("limit", [None, 400])
@pytest.mark.parametrize("d", [1, 50, 500, 1000, 5000])
def test_585_r8_chain_leaf_costs_one_check(tmp_path, monkeypatch, d, limit):
    """A leaf of a d-deep inheritance chain, raised and caught as `ValueError` (Codex r7: head `RecursionError` at
    1,000 classes and the default limit, and at 500 with the limit at 400; main and CPython 7). Every call is
    CPython-equal; every call costs one `_checked`; the ancestry is validated once (`_validate` on the first raise
    only, while the type watcher is available)."""
    gate(wasmtime_available(), "wasmtime-py required")
    src = chain_source(d)
    ns = _ns(src)
    k = ServerKernel(_wasm(tmp_path, src), name="r8")
    k.exceptions.bind_function(ns["anchor"])
    cnt = _spy(monkeypatch)
    old = sys.getrecursionlimit()
    try:
        if limit:
            sys.setrecursionlimit(limit)
        for i in range(3):
            assert _k(k, "leaf", 1) == _py(ns["leaf"], 1) == ("ok", 7)
            got, want = _k(k, "escape", 1), _py(ns["escape"], 1)
            assert got[:2] == want[:2] and got[1] is ns[f"C{d - 1}"], (got, want)
    finally:
        sys.setrecursionlimit(old)
    assert cnt["checked"] == 6, cnt  # one per call
    assert cnt["validate"] == (1 if S._type_watch() else 6), cnt  # once per (binding, type state)
    k.close()


def test_585_r8_control_uncached_validates_every_raise(tmp_path, monkeypatch):
    """`exc_validation_uncached`: every raise re-validates its whole ancestry (RED for the `validate` count of
    `test_585_r8_chain_leaf_costs_one_check`)."""
    gate(wasmtime_available(), "wasmtime-py required")
    gate(bool(S._type_watch()), "the type watcher (Python >= 3.12)")
    src = chain_source(50)
    ns = _ns(src)
    k = ServerKernel(_wasm(tmp_path, src), name="r8")
    k.exceptions.bind_function(ns["anchor"])
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "exc_validation_uncached")
    cnt = _spy(monkeypatch)
    for _ in range(3):
        assert _k(k, "leaf", 1) == ("ok", 7)
    assert cnt["validate"] == 3, cnt  # RED: one full validation per raise
    k.close()


def _bad_init(self, *a):
    raise TypeError("ctor")


@pytest.mark.parametrize("change", ["ancestor-init", "ancestor-member", "rebase", "rename-leaf", "rebind-leaf",
                                    "del-ancestor-binding"])
def test_585_r8_a_change_to_the_chain_reaches_the_next_raise(tmp_path, monkeypatch, change):
    """Mutation AFTER a cached validation, before the next call: every change CPython's run would observe reaches the
    next raise (the watcher's epoch for `PyType_Modified` changes; a per-raise check for the binding, the name and the
    `__mro__` tuple), and the result stays CPython-equal. Deleting an ancestor's binding is not read by CPython's run
    (no handler names it): the kernel keeps answering, with no revalidation."""
    gate(wasmtime_available(), "wasmtime-py required")
    src = chain_source(6)
    ns = _ns(src)
    k = ServerKernel(_wasm(tmp_path, src), name="r8")
    k.exceptions.bind_function(ns["anchor"])
    assert _k(k, "escape", 1)[1] is ns["C5"]
    cnt = _spy(monkeypatch)
    if change == "ancestor-init":
        ns["C1"].__init__ = _bad_init
    elif change == "ancestor-member":
        ns["C2"].hook = staticmethod(lambda: 1)
    elif change == "rebase":
        ns["D"] = type("D", (ValueError,), {"__module__": "r8"})
        ns["C3"].__bases__ = (ns["D"],)
    elif change == "rename-leaf":
        ns["C5"].__name__ = "Z"
    elif change == "rebind-leaf":
        ns["C5"] = type("C5", (ns["C4"],), {"__module__": "r8"})
    else:
        del ns["C2"]
    for fn in ("leaf", "escape"):
        got, want = _k(k, fn, 1), _py(ns[fn], 1)
        assert got[:3] == want[:3], (change, fn, got, want)
        if got[0] == "err" and want[1] is not TypeError:
            assert type(got) is type(want) and got[1] is want[1], (change, got, want)
    # a stale chain is re-validated on each raise (and sent to CPython's run); a rebound leaf of the same shape is
    # validated once, then cached; an unread binding costs nothing
    want_v = {"del-ancestor-binding": 0, "rebind-leaf": 1}.get(change, 2)
    assert cnt["validate"] == want_v, (change, cnt)
    k.close()


# ---- R8-2: the relation between the classes one run read ----------------------------------------------------------------
def _relate(tmp_path, monkeypatch, fault=None):
    """`h(1)` raises `C1` and evaluates `except C0`. `C0` is then REDEFINED (a class of the same name and shape, as a
    re-run module cell does): CPython's `except C0` reads the new class, which `C1` does not subclass, so `C1`
    escapes. The kernel's model (row C1 subclasses row C0) no longer holds for the classes the run read."""
    ns = _ns(RELATE)
    k = ServerKernel(_wasm(tmp_path, RELATE), name="r8")
    k.exceptions.bind_function(ns["anchor"])
    assert _k(k, "h", 1) == _py(ns["h"], 1) == ("ok", 5)
    exec("class C0(ValueError):\n    pass\n", ns)  # noqa: S102
    if fault:
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    got, want = _k(k, "h", 1), _py(ns["h"], 1)
    k.close()
    return got, want


def test_585_r8_redefined_handler_class_is_not_the_ancestor(tmp_path, monkeypatch):
    gate(wasmtime_available(), "wasmtime-py required")
    got, want = _relate(tmp_path, monkeypatch)
    assert want[0] == "err" and want[1].__name__ == "C1"
    assert got[:2] == want[:2], (got, want)


def test_585_r8_control_relation_unchecked_goes_red(tmp_path, monkeypatch):
    gate(wasmtime_available(), "wasmtime-py required")
    got, want = _relate(tmp_path, monkeypatch, "exc_relation_unchecked")
    assert got == ("ok", 5) and want[0] == "err", (got, want)  # RED: the kernel's model answered


def test_585_r8_relations_both_forms_agree():
    """`_relations_hold` decides small sets pair by pair and large ones by one walk per class; both forms give the same
    answer on a set where one row is a redefined class and on a consistent set."""
    ns = _ns(chain_source(12))
    rows = {100 + i: (f"C{i}", tuple(c.__name__ for c in ns[f"C{i}"].__mro__)) for i in range(12)}
    ce = S.CustomExceptions(rows, module_name="r8")
    ce.bind_function(ns["anchor"])
    full = {c: (ns[n], ns[n].__mro__) for c, (n, _m) in rows.items()}
    assert ce._relations_hold(full) and ce._relations_hold({c: full[c] for c in (100, 105, 111)})
    x = type("C3", (ns["C2"],), {"__module__": "r8"})
    bad = dict(full)
    bad[103] = (x, x.__mro__)
    assert not ce._relations_hold(bad)
    assert not ce._relations_hold({c: bad[c] for c in (103, 111)})


# ---- R8-4: the memory pin is the note region's, not every engine's ----------------------------------------------------
def test_585_r8_engine_pin_only_for_a_note_region(tmp_path):
    gate(wasmtime_available(), "wasmtime-py required")
    import pythscribe.runtime as R

    plain = ServerKernel(_wasm(tmp_path, PLAIN), name="r8")
    notes = ServerKernel(_wasm(tmp_path, codex_source(3)), name="r8")
    assert not plain.exceptions.uses and plain._engine is R._engine(False)
    assert notes.exceptions.uses and notes._engine is R._engine(False, pinned=True)
    assert plain._engine is not notes._engine
    assert plain.call("add", ["int"], [1], return_type="int").value == 2
    plain.close()
    notes.close()


@pytest.mark.parametrize("limit", [None, 400])
def test_585_r8_unbound_deep_leaf_escape_builds_its_standin_iteratively(tmp_path, limit):
    """An UNBOUND kernel's escape of a 5,000-deep leaf decodes to the row's stand-in (main's arm; main built the
    stand-in chain by recursion, `RecursionError` past the limit): the class named by the row, its `__mro__` the row's,
    ending in the real `ValueError`, at the default recursion limit and at 400."""
    gate(wasmtime_available(), "wasmtime-py required")
    k = ServerKernel(_wasm(tmp_path, chain_source(5000)), name="r8")
    old = sys.getrecursionlimit()
    try:
        if limit:
            sys.setrecursionlimit(limit)
        got = _k(k, "escape", 1)
    finally:
        sys.setrecursionlimit(old)
    assert got[0] == "err" and got[1].__name__ == "C4999" and issubclass(got[1], ValueError), got[:2]
    assert [c.__name__ for c in got[1].__mro__[:3]] == ["C4999", "C4998", "C4997"]
    assert len(got[1].__mro__) == 5000 + len(ValueError.__mro__)
    k.close()


# ---- round-8 mutant adequacy (plans/MUTANTS_sweep5_r8.md): each pinned by an observable ------------------------------
@pytest.mark.parametrize("raised", [KeyboardInterrupt, RuntimeError])
def test_585_r8_any_exception_out_of_the_engine_discards_the_notes(raised):
    """`settle`'s two exits that do not return to its success path: an `Exception` the trap classifier does not claim
    (re-raised as is) and a `BaseException` (`KeyboardInterrupt` out of the engine). Each discards the WHOLE region --
    pending, count, every seen byte -- before the exception leaves (R8-1)."""
    rows = 3
    buf = bytearray(8 + 5 * rows)
    buf[0], buf[4], buf[8], buf[8 + 4 * rows] = 1, 1, 0, 1  # pending, n = 1, log[0] = slot 0, seen[0]
    rec = S.StatusRecord(None, None, None, None, None, "f", notes=memoryview(buf))

    def boom(_a):
        raise raised("out of the engine")
    with pytest.raises(raised):
        S.settle(rec, lambda: (), boom, lambda: None, classify_trap=lambda e: None)
    assert buf == bytearray(len(buf)), bytes(buf)


def test_585_r8_note_memory_is_the_one_exported_memory_by_kind(tmp_path):
    """`_note_memory`: the export named `memory` when there is one; else the module's one exported memory under any
    name, the same memory under two names (two host wrappers) being one; two distinct memories refused; none: None."""
    gate(wasmtime_available(), "wasmtime-py required")
    import wasmtime as wt

    from pythscribe.runtime import ServerFfiError, _note_memory

    store = wt.Store()
    one = wt.Memory(store, wt.MemoryType(wt.Limits(1, None)))
    two = wt.Memory(store, wt.MemoryType(wt.Limits(1, None)))
    assert _note_memory(store, {"a": two}, one) is one
    assert _note_memory(store, {"x": one, "f": 3}, None) is one
    assert _note_memory(store, {}, None) is None
    # one memory exported under two names: two distinct host wrappers of ONE memory
    m = wt.Module(store.engine, '(module (memory (export "x") 1) (export "y" (memory 0)))')
    ex = wt.Instance(store, m, []).exports(store)
    x, y = ex["x"], ex["y"]
    assert x is not y and _note_memory(store, {"x": x, "y": y}, None) in (x, y)
    with pytest.raises(ServerFfiError, match="2 distinct memories"):
        _note_memory(store, {"x": one, "y": two}, None)


def test_585_r8_each_change_between_raises_revalidates(tmp_path, monkeypatch):
    """Two `PyType_Modified`s of the chain, each followed by a raise: each raise re-validates (the epoch moves on
    EVERY change, never back to a cached value), and a raise with no change between costs no validation."""
    gate(wasmtime_available(), "wasmtime-py required")
    gate(bool(S._type_watch()), "the type watcher (Python >= 3.12)")
    src = chain_source(4)
    ns = _ns(src)
    k = ServerKernel(_wasm(tmp_path, src), name="r8")
    k.exceptions.bind_function(ns["anchor"])
    assert _k(k, "leaf", 1) == ("ok", 7)
    cnt = _spy(monkeypatch)
    seen = []
    for attr in ("a", "b", "c"):
        setattr(ns["C1"], attr, 1)  # plain data on a closed row: still the model, but the type state moved
        assert _k(k, "leaf", 1) == _py(ns["leaf"], 1) == ("ok", 7)
        assert _k(k, "leaf", 1) == ("ok", 7)
        seen.append(cnt["validate"])
    assert seen == [1, 2, 3], seen
    k.close()


@pytest.mark.parametrize("bound", [False, True])
def test_585_r8_unbound_call_discards_a_log_it_cannot_read(bound):
    """R8-5 item 5 (the sweep's `code-shift` plant: the section's rows do not carry the slot the kernel noted). An
    UNBOUND call discards the region without parsing it -- main's answer stands, never a refusal of the host's own
    making -- and the region is empty afterwards. A BOUND call reads the log, and a slot no row carries is loud."""
    from pythscribe.decorators import WasmInternalError

    ns = _ns("class C1(ValueError):\n    pass\n")
    ce = S.CustomExceptions({100: ("C1", ("C1", "ValueError", "Exception", "BaseException", "object"))},
                            module_name="r8")
    if bound:
        ce.bind_function(ns["anchor"])
    rows = len(ce.by_slot)
    buf = bytearray(8 + 5 * rows)
    buf[0], buf[4], buf[8] = 1, 1, 5  # pending, n = 1, log[0] = slot 5 (no row)
    rec = S.StatusRecord(None, None, None, None, None, "f", exceptions=ce, notes=memoryview(buf))
    if bound:
        with pytest.raises(WasmInternalError, match="slot 5"):
            S._notes_stale(rec, None)
    else:
        assert S._notes_stale(rec, None) is False
    assert buf == bytearray(len(buf)), bytes(buf)


def test_585_r8_a_count_past_the_rows_is_loud_and_discarded():
    """R8-1: a log whose count exceeds the module's rows is refused loudly AND the region is cleared before the
    refusal, so the bad log does not outlive the call that read it."""
    from pythscribe.decorators import WasmInternalError

    ns = _ns("class C1(ValueError):\n    pass\n")
    ce = S.CustomExceptions({100: ("C1", ("C1", "ValueError", "Exception", "BaseException", "object"))},
                            module_name="r8")
    ce.bind_function(ns["anchor"])
    rows = len(ce.by_slot)
    buf = bytearray(8 + 5 * rows)
    buf[0], buf[4], buf[8 + 4 * rows] = 1, rows + 1, 1  # pending, n past the rows, a seen byte set
    rec = S.StatusRecord(None, None, None, None, None, "f", exceptions=ce, notes=memoryview(buf))
    with pytest.raises(WasmInternalError, match="entries"):
        S._notes_stale(rec, None)
    assert buf == bytearray(len(buf)), bytes(buf)


def test_585_r8_binding_a_namespace_drops_the_previous_validations():
    """R8-2: a validation is of one namespace's classes; binding another namespace drops it, so the cache never
    keeps a class of a namespace the kernel no longer reads alive."""
    import gc
    import weakref

    row = ("C1", ("C1", "ValueError", "Exception", "BaseException", "object"))
    ce = S.CustomExceptions({100: row}, module_name="r8")
    ns1 = _ns("class C1(ValueError):\n    pass\n")
    ce.bind_function(ns1["anchor"])
    assert ce.holds((100,))
    if not S._type_watch():
        pytest.skip("no type watcher: nothing is cached")
    assert 100 in ce._valid
    old = weakref.ref(ns1["C1"])
    ns2 = _ns("class C1(ValueError):\n    pass\n")
    ce.bind_function(ns2["anchor"])
    assert ce._valid == {}
    ns1.clear()
    del ns1
    gc.collect()
    assert old() is None


def test_585_r8_exit_clears_the_type_watcher(monkeypatch):
    """R8-2: the atexit hook clears the registered watcher (`PyType_ClearWatcher`) by its own id and stops the
    cache from being used afterwards (a callback left registered past teardown would run a freed thunk)."""
    calls = []
    monkeypatch.setattr(S, "_TYPE_WATCH", ("watch", "tag", 7))
    S._clear_type_watch(calls.append, 7, None)
    assert calls == [7]
    assert S._TYPE_WATCH is False


def test_585_r8_unbound_child_of_a_live_row_marks_the_parent_standin():
    """R8-2 (`_standin`, now one loop root-first): a non-live row whose PARENT row is live is built with the
    parent's stand-in carrying the live mark (`.pyLive` on the JS hosts), as round 5's recursive build did; the
    child's own stand-in is not marked."""
    base = ("ValueError", "Exception", "BaseException", "object")
    ce = S.CustomExceptions({100: ("P", ("P",) + base), 101: ("C", ("C", "P") + base)}, module_name="r8",
                            live=frozenset({100}))
    exc, fresh = ce.raise_time("f", 101, "m")
    assert fresh and type(exc).__name__ == "C" and isinstance(exc, ValueError)
    assert "__pyths_live__" not in type(exc).__dict__
    assert type(exc).__mro__[1].__dict__.get("__pyths_live__") is True
