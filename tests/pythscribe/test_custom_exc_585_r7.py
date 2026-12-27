"""#585 round 7 (R7-1): the bound host's decode cost is proportional to the classes a run read, never to the registry
nor to the classes the export names.

The kernel notes each user class a run reads -- a `raise E` when it executes, and the user classes a handler names when
that handler's type is evaluated (in order, only until one matches) -- in the module's note region (`__exc_notes`; a
seen byte per slot, so each class is logged once per call). The bound pip host reads one byte after a call of an export
that can note; when it is set, it checks exactly the logged rows, each indexed by its slot through
`CustomExceptions.by_slot` (built once at load), and clears the region. CPython reads the same classes:
`Python/ceval.c:do_raise` (the raised object's own type), `Python/codegen.c:codegen_try_except` /
`Python/errors.c:PyErr_GivenExceptionMatches` (each handler's type until a match).

Paired RED controls: `exc_note_dropped`, `exc_handler_note_dropped` (compiler), `exc_scan_per_dispatch` (host: the
registry-wide scan on every note).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from conftest import gate
from pythscribe.runtime import ServerFfiError, ServerKernel, wasmtime_available
from pythscribe.runtime import _exc_notes_base
from pythscribe.runtime import status as S


def codex_source(n: int) -> str:
    """Codex r6's generator (N classes, `caught(i)` raises only `C{i}` and catches it as `ValueError`), plus the same
    chain with no `try` (`escape`, an error path that leaves the kernel) and one export that names no class."""
    src = "".join(f"class C{i}(ValueError):\n    pass\n" for i in range(n))
    src += "\ndef caught(n: int) -> int:\n    try:\n"
    src += "".join(f"        if n == {i}:\n            raise C{i}\n" for i in range(n))
    src += "    except ValueError:\n        return 7\n    return 0\n"
    src += "\ndef escape(n: int) -> int:\n"
    src += "".join(f"    if n == {i}:\n        raise C{i}\n" for i in range(n))
    src += "    return 0\n"
    src += "\ndef add(n: int) -> int:\n    return n + 1\n"
    return src


MULTI = '''\
class C0(ValueError):
    pass


class C1(ValueError):
    pass


class C2(ValueError):
    pass


class C3(KeyError):
    pass


def several(n: int) -> int:
    t = 0
    for i in range(n):
        try:
            if i % 3 == 0:
                raise C0
            if i % 3 == 1:
                raise C1
            raise C0
        except ValueError:
            t += 1
    return t


def ordered(n: int) -> int:
    try:
        if n > 0:
            raise C1
    except C1:
        return 1
    except C2:
        return 2
    return 0


def reaches_second(n: int) -> int:
    try:
        if n > 0:
            raise C1
    except KeyError:
        return 1
    except C2:
        return 2
    except ValueError:
        return 3
    return 0


def by_handler(n: int) -> int:
    try:
        if n > 0:
            raise KeyError("k")
    except C3:
        return 5
    return n


def by_tuple(n: int) -> int:
    try:
        if n > 0:
            raise KeyError("t")
    except (ZeroDivisionError, C3):
        return 4
    return n
'''

LAYOUT = '''\
class C0(ValueError):
    pass


class C1(C0):
    pass


class C2(KeyError):
    pass


def msg(n: int) -> int:
    try:
        if n > 0:
            raise C1("caught message")
    except C0:
        return 1
    if n < 0:
        raise C2("escaping message")
    return 0


def total(xs: list[int]) -> int:
    t = 0
    for x in xs:
        t += x
    return t
'''


def _pyths(fault: str | None = None) -> list[str]:
    from test_custom_exc_585 import _earlier

    return _earlier(fault)


def _wasm(tmp_path: Path, src: str, fault: str | None = None) -> Path:
    p = tmp_path / "r7.ps"
    p.write_text(src, encoding="utf-8")
    out = tmp_path / "r7.wasm"
    cmd = _pyths(fault) + [
        "compile", str(p), "--target", "wasm", "-o", str(out), "--verbose"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert r.returncode == 0, r.stderr
    assert "Skipped" not in r.stdout + r.stderr, r.stdout + r.stderr
    return out


def _ns(src: str) -> dict:
    ns: dict = {"__name__": "r7"}
    exec(compile(src, "r7", "exec"), ns)  # noqa: S102 -- the oracle
    return ns


def _out(call):
    try:
        return ("ok", call())
    except BaseException as e:  # noqa: BLE001 -- a user class may derive from BaseException
        return ("err", type(e), e.args)


def _k(k, fn, n):
    return _out(lambda: k.call(fn, ["int"], [n], return_type="int").value)


def _py(ns, fn, n):
    return _out(lambda: ns[fn](n))


def _bound(tmp_path, src, fault=None):
    ns = _ns(src)
    k = ServerKernel.from_wasm(_wasm(tmp_path, src, fault), name="r7")
    k.exceptions.bind_function(next(v for v in ns.values() if callable(v) and getattr(v, "__module__", "") == "r7"
                                    and not isinstance(v, type)))
    return k, ns


def _count(monkeypatch) -> list:
    seen: list = []
    real = S.CustomExceptions.holds

    def holds(self, codes, fault=None):
        seen.append(tuple(codes))
        return real(self, codes, fault)
    monkeypatch.setattr(S.CustomExceptions, "holds", holds)
    real_all = S.CustomExceptions.model_holds

    def model_holds(self, fault=None):
        seen.append(("all",))
        return real_all(self, fault)
    monkeypatch.setattr(S.CustomExceptions, "model_holds", model_holds)
    return seen


def _region(k):
    inst = k._instance()
    base, rows = inst.exc_notes, len(k.exceptions.by_slot)
    raw = bytes(inst.memory.read(inst.store, base, base + 8 + 5 * rows))
    return raw[0], int.from_bytes(raw[4:8], "little"), raw[8 + 4 * rows:]


# ---- Codex r6's workload: one row per raised class, at 1, 50 and 500 classes -------------------------------------------
@pytest.mark.parametrize("n", [1, 50, 500])
def test_585_r7_codex_generator_checks_the_raised_row_only(tmp_path, monkeypatch, n):
    gate(wasmtime_available(), "wasmtime-py required")
    src = codex_source(n)
    k, ns = _bound(tmp_path, src)
    seen = _count(monkeypatch)
    falls: list = []
    real_py = ServerKernel._python_call
    monkeypatch.setattr(ServerKernel, "_python_call", lambda self, *a: (falls.append(a[0]), real_py(self, *a))[1])
    for i in sorted({0, n // 2, n - 1}):
        for fn in ("caught", "escape"):
            got, want = _k(k, fn, i), _py(ns, fn, i)
            assert got[:2] == want[:2] and (got[0] == "ok" or got[1].__name__ == f"C{i}"), (fn, i, got, want)
            assert seen == [(100 + i,)], (fn, i, seen)  # exactly the raised class: O(1), whatever n is
            seen.clear()
    for fn in ("caught", "escape", "add"):  # success: nothing read, nothing checked
        assert _k(k, fn, -1) == _py(ns, fn, -1)
    assert seen == []
    assert falls == []  # every model held: the kernel's own run answered, never CPython's fallback
    k.close()


@pytest.mark.parametrize("n", [1, 500])
def test_585_r7_codex_generator_stale_class_equals_cpython(tmp_path, n):
    """The one check is enough: a raised class whose `__init__` now raises is CPython's run, at any registry size."""
    gate(wasmtime_available(), "wasmtime-py required")
    src = codex_source(n)
    k, ns = _bound(tmp_path, src)
    i = n - 1

    def bad(self, *a):
        raise TypeError("ctor")
    ns[f"C{i}"].__init__ = bad
    for fn in ("caught", "escape"):
        got, want = _k(k, fn, i), _py(ns, fn, i)
        assert want[1] is TypeError and got[:3] == want[:3], (fn, got, want)
        assert _k(k, fn, -1) == _py(ns, fn, -1)
    k.close()


def test_585_r7_success_reads_no_log_for_an_export_that_cannot_note(tmp_path, monkeypatch):
    """`add` names no user class: not listed, so its call reads nothing at all (not even the byte). A listed export's
    success reads the one byte through the pointer held since instantiation, and decodes nothing."""
    gate(wasmtime_available(), "wasmtime-py required")
    src = codex_source(50)
    k, ns = _bound(tmp_path, src)
    reads: list = []
    real = S.take_notes
    monkeypatch.setattr(S, "take_notes", lambda rec: (reads.append(rec.fn), real(rec))[1])
    inst = k._instance()
    assert "add" not in k.exceptions.uses and "caught" in k.exceptions.uses
    assert "add" not in inst.exc_note_at and inst.exc_note_at["caught"][1] == inst.exc_notes
    ptr = inst.exc_note_at["caught"][0]
    calls: list = []
    monkeypatch.setattr(type(inst.memory), "data_ptr", lambda self, st: calls.append(1))
    assert _k(k, "add", 1) == ("ok", 2)
    assert _k(k, "caught", -1) == ("ok", 0)
    assert reads == [] and calls == []  # one byte through the held pointer: no engine call, no decode
    assert _k(k, "caught", 3) == _py(ns, "caught", 3)
    assert reads == ["caught"] and calls == []  # noted: decoded once, through the same pointer
    assert inst.exc_note_at["caught"][0] is ptr
    k.close()


def test_585_r7_engine_pins_linear_memory(tmp_path):
    """The held pointer is sound because the engine never moves a memory: a memory grown well past its first pages
    keeps its base, and the note region still reads through the pointer held since instantiation."""
    gate(wasmtime_available(), "wasmtime-py required")
    import ctypes
    k, ns = _bound(tmp_path, codex_source(3))
    inst = k._instance()
    before = inst.memory.data_ptr(inst.store)
    before = ctypes.addressof(before.contents)
    inst.memory.grow(inst.store, 2048)  # 128 MiB
    after = inst.memory.data_ptr(inst.store)
    assert ctypes.addressof(after.contents) == before
    assert _k(k, "caught", 2) == _py(ns, "caught", 2) and _k(k, "escape", 1) == _py(ns, "escape", 1)
    k.close()


# ---- a run that reads several classes: each logged once, checked once, cleared ------------------------------------
def test_585_r7_several_classes_checked_once_each(tmp_path, monkeypatch):
    gate(wasmtime_available(), "wasmtime-py required")
    k, ns = _bound(tmp_path, MULTI)
    seen = _count(monkeypatch)
    assert _k(k, "several", 30) == _py(ns, "several", 30) == ("ok", 30)
    assert seen == [(100, 101)], seen  # C0 and C1, in the order the run first read them; 30 raises, 2 rows
    assert _region(k) == (0, 0, bytes(4)), _region(k)  # pending, n and every seen byte cleared
    seen.clear()
    assert _k(k, "several", 2) == ("ok", 2)
    assert seen == [(100, 101)]  # logged again after the clear (the seen bytes were reset)
    k.close()


def test_585_r7_handler_types_noted_in_order_until_a_match(tmp_path, monkeypatch):
    """`Python/codegen.c:codegen_try_except`: each handler's type is evaluated in order, only until one matches."""
    gate(wasmtime_available(), "wasmtime-py required")
    k, ns = _bound(tmp_path, MULTI)
    seen = _count(monkeypatch)
    assert _k(k, "ordered", 1) == _py(ns, "ordered", 1) == ("ok", 1)
    assert seen == [(101,)]  # the raise and the first handler both read C1; `except C2` is never evaluated
    seen.clear()
    assert _k(k, "reaches_second", 1) == _py(ns, "reaches_second", 1) == ("ok", 3)
    assert seen == [(101, 102)]  # the raise reads C1; `except KeyError` misses, `except C2` is evaluated (and misses)
    seen.clear()
    assert _k(k, "by_handler", 1) == _py(ns, "by_handler", 1)
    assert seen == [(103,)]  # a builtin raise reads the user class its handler names
    k.close()


def test_585_r7_handler_class_rebound_equals_cpython(tmp_path):
    """`except C3` with `C3` rebound to `KeyError`: CPython catches the `KeyError` (5); the kernel's compiled match does
    not, and the host must hear that the handler read `C3` (also as the second name of a tuple handler)."""
    gate(wasmtime_available(), "wasmtime-py required")
    k, ns = _bound(tmp_path, MULTI)
    ns["C3"] = KeyError
    assert _py(ns, "by_handler", 1) == ("ok", 5)
    assert _k(k, "by_handler", 1) == ("ok", 5)
    assert _py(ns, "by_tuple", 1) == ("ok", 4)
    assert _k(k, "by_tuple", 1) == ("ok", 4)
    assert _k(k, "ordered", 1) == _py(ns, "ordered", 1)
    k.close()


def test_585_r7_unbound_call_consumes_its_own_notes(tmp_path, monkeypatch):
    """Round 8 (R8-1) replaces round 7's "the first bound call reads an unbound call's log": the notes are the call's
    own, so an unbound call consumes them too (nothing to check), the first bound call that raises nothing checks
    nothing, and a later raise of the same class is logged and checked again."""
    gate(wasmtime_available(), "wasmtime-py required")
    ns = _ns(MULTI)
    k = ServerKernel.from_wasm(_wasm(tmp_path, MULTI), name="r7")
    assert _k(k, "ordered", 1) == ("ok", 1)
    assert _region(k) == (0, 0, bytes(len(k.exceptions.by_slot)))
    k.exceptions.bind_function(ns["ordered"])

    def bad(self, *a):
        raise TypeError("ctor")
    ns["C1"].__init__ = bad
    seen = _count(monkeypatch)
    assert _k(k, "ordered", 0) == _py(ns, "ordered", 0) == ("ok", 0)
    assert seen == []
    assert _k(k, "ordered", 1)[:3] == _py(ns, "ordered", 1)[:3]  # TypeError('ctor'): C1 logged by this run
    assert seen == [(101,)]
    k.close()


# ---- the region is the module's own, validated once; a log it could not have written is loud ------------------------
def test_585_r7_region_validated_at_instantiation(tmp_path):
    gate(wasmtime_available(), "wasmtime-py required")
    import wasmtime as wt

    k = ServerKernel.from_wasm(_wasm(tmp_path, MULTI), name="r7")
    inst = k._instance()
    st, mem = inst.store, inst.memory
    good = inst.exports["__exc_notes"]
    assert _exc_notes_base(st, inst.exports, k, mem) == good.value(st)
    exports = {n: inst.exports[n] for n in ("memory",)}
    with pytest.raises(ServerFfiError, match="exports no `__exc_notes`"):
        _exc_notes_base(st, exports, k, mem)
    for ty, v, why in ((wt.GlobalType(wt.ValType.i32(), True), 8, "immutable aligned"),
                       (wt.GlobalType(wt.ValType.i32(), False), 6, "immutable aligned"),
                       (wt.GlobalType(wt.ValType.i32(), False), mem.data_len(st) - 8, "outside the module's memory")):
        g = wt.Global(st, ty, wt.Val.i32(v))
        with pytest.raises(ServerFfiError, match=why):
            _exc_notes_base(st, {"__exc_notes": g}, k, mem)
    uses = k.exceptions.uses
    k.exceptions.uses = {}
    try:
        with pytest.raises(ServerFfiError, match="lists no `exception_uses`"):
            _exc_notes_base(st, inst.exports, k, mem)
    finally:
        k.exceptions.uses = uses
    k.close()


@pytest.mark.parametrize("corrupt", ["count-past-rows", "slot-without-row"])
def test_585_r7_corrupt_log_is_loud(tmp_path, corrupt):
    gate(wasmtime_available(), "wasmtime-py required")
    from pythscribe.decorators import WasmInternalError

    ns = _ns(MULTI)
    k = ServerKernel.from_wasm(_wasm(tmp_path, MULTI), name="r7")
    k.exceptions.bind_function(ns["ordered"])
    inst = k._instance()
    base, rows = inst.exc_notes, len(k.exceptions.by_slot)
    if corrupt == "count-past-rows":
        inst.memory.write(inst.store, bytes([1, 0, 0, 0]) + (rows + 1).to_bytes(4, "little"), base)
    else:
        inst.memory.write(inst.store, bytes([1, 0, 0, 0]) + (1).to_bytes(4, "little") + (rows + 7).to_bytes(4, "little"),
                          base)
    with pytest.raises(WasmInternalError):
        k.call("ordered", ["int"], [0], return_type="int")
    k.close()


def test_585_r7_region_lies_between_the_data_and_the_heap(tmp_path, monkeypatch):
    """The region is 8-aligned, ends at or below the heap's first byte (`__heap_ptr` at instantiation), and the pooled
    messages before it and the lists after it are intact after notes (each message is CPython's; a list sum is right)."""
    gate(wasmtime_available(), "wasmtime-py required")
    k, ns = _bound(tmp_path, LAYOUT)
    inst = k._instance()
    base, rows = inst.exc_notes, len(k.exceptions.by_slot)
    heap = inst.exports["__heap_ptr"].value(inst.store)
    assert rows == 3 and base % 8 == 0 and base + 8 + 5 * rows <= heap and heap % 8 == 0, (base, rows, heap)
    seen = _count(monkeypatch)
    for _ in range(3):
        for fn, n in (("msg", 1), ("msg", -1), ("msg", 0)):
            got, want = _k(k, fn, n), _py(ns, fn, n)
            assert got[:2] == want[:2] and (got[0] == "ok" or (got[1].__name__, got[2]) == (want[1].__name__, want[2]))
        assert k.call("total", ["list[int]"], [list(range(40))], return_type="int").value == 780
    assert seen == [(101, 100), (102,)] * 3, seen  # C1 then the handler's C0; C2 alone; each call cleared its log
    k.close()


# ---- paired RED controls ---------------------------------------------------------------------------------------------
def test_585_r7_control_note_dropped_goes_red(tmp_path):
    """No note at all: the stale raised class is never checked; the kernel's 7 where CPython raises (RED)."""
    gate(wasmtime_available(), "wasmtime-py required")
    src = codex_source(50)
    k, ns = _bound(tmp_path, src, "exc_note_dropped")

    def bad(self, *a):
        raise TypeError("ctor")
    ns["C0"].__init__ = bad
    assert _py(ns, "caught", 0)[1] is TypeError
    assert _k(k, "caught", 0) == ("ok", 7)  # RED
    k.close()


def test_585_r7_control_handler_note_dropped_goes_red(tmp_path):
    """Raises noted, handlers not: `except C3` rebound to `KeyError` is never checked; the `KeyError` escapes where
    CPython returns 5 (RED for `test_585_r7_handler_class_rebound_equals_cpython`)."""
    gate(wasmtime_available(), "wasmtime-py required")
    k, ns = _bound(tmp_path, MULTI, "exc_handler_note_dropped")
    ns["C3"] = KeyError
    assert _py(ns, "by_handler", 1) == ("ok", 5)
    assert _k(k, "by_handler", 1)[:2] == ("err", KeyError)  # RED
    k.close()


def test_585_r7_control_scan_per_dispatch_goes_red(tmp_path, monkeypatch):
    """The registry-wide scan on every note (`exc_scan_per_dispatch`, round 5 / 6's shape): `caught(0)` of Codex's
    500-class program checks the whole registry (RED for `test_585_r7_codex_generator_checks_the_raised_row_only`)."""
    gate(wasmtime_available(), "wasmtime-py required")
    k, ns = _bound(tmp_path, codex_source(500))
    seen = _count(monkeypatch)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "exc_scan_per_dispatch")
    assert _k(k, "caught", 0) == ("ok", 7)
    assert seen == [("all",), tuple(range(100, 600))]  # RED: 500 rows for one raised class
    k.close()


@pytest.mark.parametrize("metered", [False, True])
@pytest.mark.parametrize("pinned", [False, True])
def test_585_r7_engine_config_pins_memory(monkeypatch, metered, pinned):
    """The held note view's contract (round 8, R8-4: only where it is needed): a pinned engine sets
    `memory_may_move = False` (wasmtime then never moves a linear memory; growth past the reservation fails instead,
    and a 32-bit memory fits the default); an unpinned engine leaves wasmtime's default, as on main."""
    gate(wasmtime_available(), "wasmtime-py required")
    import wasmtime as wt
    import pythscribe.runtime as R
    sets: dict = {}

    class Spy(wt.Config):
        def __setattr__(self, key, value):
            sets[key] = value
            super().__setattr__(key, value)
    monkeypatch.setattr(wt, "Config", Spy)
    monkeypatch.setattr(R, "_engines", {})
    R._engine(metered, pinned=pinned)
    assert sets.get("memory_may_move", "default") == (False if pinned else "default"), sets
    assert sets.get("consume_fuel") is metered


def test_585_r7_module_with_a_renamed_memory_reads_its_region(tmp_path, monkeypatch):
    """Round 8 (R8-1) replaces round 7's named-rows fallback: gen_585's `patch-no-memory` plant renames the memory
    export, and the region is still the module's one exported memory, found by kind. A raise-free call checks
    nothing; a raise checks exactly the raised class; the escaping class, the caught class and a stale class's
    fallback stay CPython-equal (the round-7 observables)."""
    gate(wasmtime_available(), "wasmtime-py required")
    src = codex_source(3)
    ns = _ns(src)
    w = _wasm(tmp_path, src).read_bytes()
    entry = b"\x06memory\x02"
    assert w.count(entry) == 1
    k = ServerKernel(w.replace(entry, b"\x06memorz\x02"), name="r7")
    k.exceptions.bind_function(ns["add"])
    inst = k._instance()
    assert inst.memory is None and inst.exc_notes is not None
    assert isinstance(inst.exc_note_at["caught"], memoryview) and "add" not in inst.exc_note_at
    seen = _count(monkeypatch)
    for fn in ("caught", "escape"):
        assert _k(k, fn, -1) == _py(ns, fn, -1) == ("ok", 0) and seen == [], (fn, seen)
        assert _k(k, fn, 2) == _py(ns, fn, 2)
        assert seen == [(102,)], (fn, seen)  # the raised row, once per call
        seen.clear()
    assert _k(k, "add", 1) == _py(ns, "add", 1) and seen == []

    def bad(self, *a):
        raise TypeError("ctor")
    ns["C2"].__init__ = bad
    for fn in ("caught", "escape"):
        got, want = _k(k, fn, 2), _py(ns, fn, 2)
        assert want[1] is TypeError and got[:3] == want[:3], (fn, got, want)
    k.close()


def _drop_export(wasm: bytes, name: bytes) -> bytes:
    """`wasm` with the export `name` removed from its export section (section 7), every other byte as it was."""
    def leb(b, i):
        v = sh = 0
        while True:
            x = b[i]
            i += 1
            v |= (x & 0x7F) << sh
            sh += 7
            if x < 0x80:
                return v, i

    def enc(v):
        out = bytearray()
        while True:
            x = v & 0x7F
            v >>= 7
            out.append(x | (0x80 if v else 0))
            if not v:
                return bytes(out)
    i, out = 8, bytearray(wasm[:8])
    while i < len(wasm):
        sid = wasm[i]
        size, j = leb(wasm, i + 1)
        body = wasm[j:j + size]
        if sid == 7:
            cnt, q = leb(body, 0)
            kept = []
            for _ in range(cnt):
                ln, r = leb(body, q)
                nm = body[r:r + ln]
                _idx, e = leb(body, r + ln + 1)
                if nm != name:
                    kept.append(body[q:e])
                q = e
            assert len(kept) == cnt - 1, "export not found"
            body = enc(len(kept)) + b"".join(kept)
        out += bytes([sid]) + enc(len(body)) + body
        i = j + size
    return bytes(out)


def test_585_r7_module_exporting_no_memory_is_refused(tmp_path):
    """Round 8 (R8-1): a module whose note region lies in a memory it does not export at all (the export removed; the
    compiler never emits this) gives the host no way to see what a run read: refused at instantiation, loudly,
    never answered by the export's static class set (round 7) or by no check at all."""
    gate(wasmtime_available(), "wasmtime-py required")
    w = _wasm(tmp_path, codex_source(3)).read_bytes()
    k = ServerKernel(_drop_export(w, b"memory"), name="r7")
    with pytest.raises(ServerFfiError, match="memory the module does not export"):
        k._instance()
    k.close()


# ---- round-7 mutant survivors (plans/MUTANTS_sweep5_r7.md): each pinned by an observable ---------------------------------
STALE_WRITE = '''\
class E(ValueError):
    pass


def poke(xs: list[int]) -> int:
    xs[0] = xs[0] + 1
    raise E


def keep(n: int) -> int:
    return n
'''


def test_585_r7_stale_check_precedes_the_write_back(tmp_path):
    """A stale class makes the call CPython's run: the kernel's writes to a `read_back` list are NOT applied first, so
    the list is bumped once (CPython's own `xs[0] += 1`), never twice (`settle` checks before `write_back`)."""
    gate(wasmtime_available(), "wasmtime-py required")
    ns = _ns(STALE_WRITE)
    k = ServerKernel.from_wasm(_wasm(tmp_path, STALE_WRITE), name="r7")
    k.exceptions.bind_function(ns["keep"])

    def bad(self, *a):
        raise TypeError("ctor")
    ns["E"].__init__ = bad
    got, want = [5], [5]
    with pytest.raises(TypeError, match="ctor"):
        ns["poke"](want)
    with pytest.raises(TypeError, match="ctor"):
        k.call("poke", ["list[int]"], [got], read_back=[0], return_type="int")
    assert got == want == [6], (got, want)
    k.close()


def test_585_r7_instantiation_bounds_the_region_by_the_module_memory(tmp_path, monkeypatch):
    """The instance validates its region against ITS memory (a region outside it is refused at instantiation, before
    any call), never against no memory at all."""
    gate(wasmtime_available(), "wasmtime-py required")
    import wasmtime as wt

    k = ServerKernel.from_wasm(_wasm(tmp_path, MULTI), name="r7")
    base = k._instance().exc_notes
    k.close()
    k = ServerKernel.from_wasm(_wasm(tmp_path, MULTI), name="r7")
    real = wt.Memory.data_len
    monkeypatch.setattr(wt.Memory, "data_len", lambda self, st: min(real(self, st), base + 4))
    with pytest.raises(ServerFfiError, match="outside the module's memory"):
        k._instance()
    k.close()


def test_585_r7_uses_name_each_exports_own_classes(tmp_path):
    """`exception_uses` lists, per export, the codes of the user classes ITS code names -- never every row: the
    no-memory fallback checks exactly these after each call."""
    gate(wasmtime_available(), "wasmtime-py required")
    k = ServerKernel.from_wasm(_wasm(tmp_path, MULTI), name="r7")
    uses = {fn: tuple(sorted(c)) for fn, c in k.exceptions.uses.items()}
    rows = len(k.exceptions.by_slot)
    assert all(isinstance(c, int) and c >= 100 for cs in uses.values() for c in cs), uses
    assert any(len(cs) < rows for cs in uses.values()), (uses, rows)
    assert uses["by_handler"] == (103,), uses
    k.close()
