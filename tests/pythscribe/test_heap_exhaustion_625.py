"""#625 on the pip host: a WASM kernel's heap allocation either succeeds with disjoint memory or raises CPython's
`MemoryError()` (empty message, no `__cause__` / `__context__`), on the scalar call path (`status.settle`), the
engine batch path (`status.read_batch_status`: the chunk halves, `BatchOutOfMemory`) and the host allocation rule
(`_Instance._alloc8`).

The scalar rows are GENERATED: every kernel shape x every size around the sandbox cap, judged against CPython (this
process, 3.14.7, runs the same function as plain Python). A row whose requests together stay well under the cap must
equal CPython; one whose single list exceeds the cap must be the exact `MemoryError`; in between either is admitted
(the module's own data and alignment sit below the heap). After every failure the SAME instance is called again with
a small size and must equal CPython.

Paired negative controls: the `test-faults` compiler's `alloc_wrap` / `alloc_grow_ignored` (the kernel trusts a
refused grow again) and the pip fault `heap_cause_ignored` (the trap arm ignores the cause) each turn rows RED.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

wt = pytest.importorskip("wasmtime")

from pythscribe.runtime import FuelExhausted, Sandbox, ServerKernel, SandboxViolation, WasmTrap  # noqa: E402
from pythscribe.runtime import status as S  # noqa: E402

SRC = '''
def rep_int(n: int) -> int:
    xs = [7] * n
    return len(xs) + xs[0] + xs[n - 1]

def rep_float(n: int) -> float:
    xs = [1.5] * n
    return xs[0] + xs[n - 1] + len(xs)

def rep_bool(n: int) -> int:
    xs = [True] * n
    return len(xs) + xs[n - 1]

def two_lists(n: int, m: int) -> int:
    xs = [1] * n
    ys = [2] * m
    return len(xs) + len(ys) + xs[n - 1] + ys[m - 1]

def temps(n: int, k: int) -> int:
    xs = [7] * n
    i = 0
    t = 0
    while i < k:
        ys = [i] * n
        t += ys[n - 1]
        i += 1
    return t + xs[0] + xs[n - 1] + len(xs)
'''
NS: dict = {}
exec(SRC, NS)  # the CPython oracle: the same functions as plain Python

MIB = 1 << 20
CAP = 16 * MIB
ELEM = {"rep_int": 8, "rep_float": 8, "rep_bool": 4}
SIG = {"rep_int": ["int"], "rep_float": ["int"], "rep_bool": ["int"], "two_lists": ["int", "int"],
       "temps": ["int", "int"]}
RET = {"rep_int": "int", "rep_float": "float", "rep_bool": "int", "two_lists": "int", "temps": "int"}


def _pyths(fault: str | None) -> Path:
    if fault:
        p = Path(os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or REPO / "target" / "test-faults" / "release" / "pyths")
    else:
        p = Path(os.environ.get("PYTHSCRIBE_PYTHS") or REPO / "target" / "release" / "pyths")
    if not p.is_file():
        pytest.skip(f"no pyths at {p}")
    return p


def _module(tmp: Path, fault: str | None = None) -> bytes:
    ps = tmp / "k.ps"
    ps.write_text(SRC, encoding="utf-8")
    cmd = [str(_pyths(fault))] + (["--test-fault", fault] if fault else []) + \
        ["compile", str(ps), "--target", "wasm", "-o", str(tmp / "k.js")]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    return (tmp / "k.wasm").read_bytes()


def _rows():
    """(kernel, args, bytes requested in total, bytes of the largest single list)."""
    out = []
    for k, w in ELEM.items():
        for n in (1, 1000, CAP // (4 * w), CAP // w - 2048, CAP // w, CAP // w + 1, 2 * CAP // w):
            out.append((k, (n,), 8 + n * w, 8 + n * w))
    for n, m in ((1000, 1000), (CAP // 32, CAP // 32), (CAP // 32, CAP // 8), (CAP // 16, CAP // 10)):
        out.append(("two_lists", (n, m), 16 + 8 * (n + m), 8 + 8 * max(n, m)))
    for n, k in ((1000, 3), (CAP // 64, 3), (CAP // 64, 9), (CAP // 64, 20)):
        out.append(("temps", (n, k), 8 * n * (k + 1), 8 * n))
    return out


def _outcome(kern, fn, args):
    try:
        return ("value", kern.call(fn, SIG[fn], list(args), return_type=RET[fn]).value)
    except MemoryError as e:
        exact = e.args == () and str(e) == "" and e.__cause__ is None and e.__context__ is None \
            and getattr(e, "wasm_ovf", None) == S.OVF_HEAP_EXHAUSTED
        return ("MemoryError" if exact else "MemoryError-inexact", None)
    except Exception as e:  # noqa: BLE001 -- every other outcome is a RED row, named
        return (type(e).__name__, str(e)[:120])


def _failures(wasm: bytes) -> tuple[int, list[str]]:
    kern = ServerKernel.from_wasm(wasm, sandbox=Sandbox(memory_bytes=CAP), name="heap625")
    bad, n = [], 0
    for fn, args, total, single in _rows():
        n += 1
        want = NS[fn](*args)
        got = _outcome(kern, fn, args)
        if total < CAP // 2:
            ok = got == ("value", want)
        elif single > CAP:
            ok = got == ("MemoryError", None)
        else:
            ok = got in (("value", want), ("MemoryError", None))
        if not ok:
            bad.append(f"{fn}{args}: CPython {want!r}, got {got!r}")
        # the same instance, right after: exact again (no stale cause, the arena reset)
        n += 1
        again = _outcome(kern, fn, (3,) * len(args))
        if again != ("value", NS[fn](*((3,) * len(args)))):
            bad.append(f"{fn}(3...) after {fn}{args}: got {again!r}")
    return n, bad


def test_heap_exhaustion_generated_rows_equal_cpython_or_memoryerror(tmp_path):
    n, bad = _failures(_module(tmp_path))
    assert n >= 58, n
    assert not bad, "\n".join(bad)


@pytest.mark.parametrize("fault", ["alloc_wrap", "alloc_grow_ignored"])
def test_heap_exhaustion_control_compiler_mutant_is_red(tmp_path, fault):
    _, bad = _failures(_module(tmp_path, fault))
    assert len(bad) >= 3, f"the `{fault}` kernel must break rows: {bad}"


def test_heap_exhaustion_control_trap_arm_ignoring_the_cause_is_red(tmp_path, monkeypatch):
    wasm = _module(tmp_path)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "heap_cause_ignored")
    _, bad = _failures(wasm)
    assert len(bad) >= 3 and all("WasmTrap" in b for b in bad), bad


# ---------------------------------------------------------------------------------------- real engine traps
_TRAPS_WAT = r"""
(module
  (func (export "unreachable") unreachable)
  (func (export "div") (drop (i32.div_u (i32.const 1) (i32.const 0))))
  (func (export "oob") (drop (i32.load (i32.const 70000))))
  (func (export "spin") (loop $l (br $l)))
  (memory 1))
"""


def _real_trap(kind: str) -> "wt.Trap":
    """A trap raised by wasmtime itself (it carries the engine's trap code), never one built by hand."""
    store = wt.Store(wt.Engine(wt.Config()) if kind != "spin" else _fuel_engine())
    if kind == "spin":
        store.set_fuel(1000)
    inst = wt.Instance(store, wt.Module(store.engine, wt.wat2wasm(_TRAPS_WAT)), [])
    try:
        inst.exports(store)[kind](store)
    except wt.Trap as e:
        return e
    raise AssertionError(f"{kind} did not trap")


def _fuel_engine() -> "wt.Engine":
    cfg = wt.Config()
    cfg.consume_fuel = True
    return wt.Engine(cfg)


TRAP_CODES = {"unreachable": "UNREACHABLE", "div": "INTEGER_DIVISION_BY_ZERO", "oob": "MEMORY_OUT_OF_BOUNDS",
              "spin": "OUT_OF_FUEL"}


def test_heap_exhaustion_real_traps_carry_their_codes():
    for kind, code in TRAP_CODES.items():
        assert _real_trap(kind).trap_code == getattr(wt.TrapCode, code), kind


def _cause_want(kind, ovf) -> str:
    """The classifier's table (status.alloc_failure_cause), restated per signal pair."""
    if kind == "spin":
        return S.ALLOC_FUEL
    if kind == "unreachable" and ovf == S.OVF_HEAP_EXHAUSTED:
        return S.ALLOC_MEMORY
    return S.ALLOC_TRAP


def _cause_space():
    for kind in TRAP_CODES:
        for ovf in (0, 1, S.OVF_LIST_REPEAT, S.OVF_INT_TRUEDIV, S.OVF_HEAP_EXHAUSTED, 5):
            yield kind, ovf


def _cause_bad() -> list:
    from pythscribe.runtime import HeapRequestRefused

    bad = [(k, o, S.alloc_failure_cause(_real_trap(k), o)) for k, o in _cause_space()
           if S.alloc_failure_cause(_real_trap(k), o) != _cause_want(k, o)]
    for exc in (None, HeapRequestRefused("x")):  # a pointer past the memory; the host's range refusal
        for ovf in (0, S.OVF_HEAP_EXHAUSTED):
            if S.alloc_failure_cause(exc, ovf) != S.ALLOC_MEMORY:
                bad.append((type(exc).__name__, ovf, S.alloc_failure_cause(exc, ovf)))
    for exc in (KeyError("k"), wt.WasmtimeError("w") if hasattr(wt, "WasmtimeError") else KeyError("w")):
        if S.alloc_failure_cause(exc, S.OVF_HEAP_EXHAUSTED) != S.ALLOC_TRAP:  # not a trap: never an allocation cause
            bad.append((type(exc).__name__, 4, S.alloc_failure_cause(exc, S.OVF_HEAP_EXHAUSTED)))
    return bad


def test_heap_exhaustion_classifier_rows():
    assert len(list(_cause_space())) == 24
    assert not _cause_bad()


@pytest.mark.parametrize("fault", ["alloc_every_trap_memory", "alloc_cause_ignores_trap_code", "heap_cause_ignored"])
def test_heap_exhaustion_classifier_control_is_red(monkeypatch, fault):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    assert len(_cause_bad()) >= 1


# ---------------------------------------------------------------------------------------- the batch arm
def _record() -> bytes:
    return bytes(96)


@pytest.mark.parametrize("kind,ovf,want", [
    ("unreachable", S.OVF_HEAP_EXHAUSTED, S.BatchOutOfMemory), ("unreachable", 0, WasmTrap),
    ("unreachable", 1, WasmTrap), ("unreachable", S.OVF_LIST_REPEAT, WasmTrap),
    ("div", S.OVF_HEAP_EXHAUSTED, WasmTrap), ("spin", S.OVF_HEAP_EXHAUSTED, FuelExhausted),
    ("spin", 0, FuelExhausted), ("oob", 0, S.BatchOutOfMemory), ("oob", S.OVF_HEAP_EXHAUSTED, S.BatchOutOfMemory)])
def test_heap_exhaustion_batch_trap_with_the_cause_halves(kind, ovf, want):
    with pytest.raises(want):
        S.read_batch_status("k", None, _record(), _real_trap(kind), 0, ovf=ovf)


def test_heap_exhaustion_batch_control_cause_ignored_is_red(monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "heap_cause_ignored")
    with pytest.raises(WasmTrap):
        S.read_batch_status("k", None, _record(), _real_trap("unreachable"), 0, ovf=S.OVF_HEAP_EXHAUSTED)


# ---------------------------------------------------------------------------------------- the host rule
@pytest.mark.parametrize("size", [0, 1, 8, 1000])
def test_heap_exhaustion_alloc8_admits_and_reads_unsigned(tmp_path, size):
    kern = ServerKernel.from_wasm(_module(tmp_path), sandbox=Sandbox(memory_bytes=CAP), name="heap625")
    inst = kern._instance()
    p = inst._alloc8(inst.store, size)
    assert p >= 0 and p % 8 == 0


@pytest.mark.parametrize("size", [S.HEAP_LIMIT + 1, 1 << 32, (1 << 32) + 8, 1 << 40, -8])
def test_heap_exhaustion_alloc8_refuses_a_size_past_the_32_bit_heap(tmp_path, size):
    kern = ServerKernel.from_wasm(_module(tmp_path), sandbox=Sandbox(memory_bytes=CAP), name="heap625")
    inst = kern._instance()
    with pytest.raises(SandboxViolation):
        inst._alloc8(inst.store, size)
    with pytest.raises(S.BatchOutOfMemory):
        inst._batch_alloc(inst.store, size)


@pytest.mark.parametrize("size", [CAP + 8, 2 * CAP, S.HEAP_LIMIT - 64])
def test_heap_exhaustion_batch_alloc_refused_grow_is_batch_oom(tmp_path, size):
    kern = ServerKernel.from_wasm(_module(tmp_path), sandbox=Sandbox(memory_bytes=CAP), name="heap625")
    inst = kern._instance()
    with pytest.raises(S.BatchOutOfMemory):
        inst._batch_alloc(inst.store, size)


# ---------------------------------------------------------------------------------------- the node harness
# tests/differential/heap_exhaustion/gen_heap_625.mjs: the shipped `__alloc` at the 2**32 edge, THE settle order,
# the JS host allocation rule and the twinless shim (generated rows, contract-judged); its controls are the
# test-faults compiler's mutants.
HARNESS = REPO / "tests" / "differential" / "heap_exhaustion" / "gen_heap_625.mjs"


def _harness(pyths: Path, fault: str | None = None) -> subprocess.CompletedProcess:
    import shutil
    if shutil.which("node") is None:
        pytest.skip("node is required for the JS host rows")
    cmd = ["node", str(HARNESS), "--pyths", str(pyths)] + (["--fault", fault] if fault else [])
    return subprocess.run(cmd, capture_output=True, text=True, timeout=600)


def test_heap_alloc_harness_rows_hold():
    r = _harness(_pyths(None))
    assert r.returncode == 0 and " red 0 " in r.stdout, r.stdout[-3000:] + r.stderr[-2000:]


@pytest.mark.parametrize("fault", ["alloc_wrap", "alloc_no_limit", "glue_heap_cause_ignored"])
def test_heap_alloc_harness_control_is_red(fault):
    r = _harness(_pyths(fault), fault)
    assert r.returncode == 1 and " red 0 " not in r.stdout, r.stdout[-3000:] + r.stderr[-2000:]


# ---------------------------------------------------------------------------------------- the pip settle order
class _G:
    """A status global (`value(store)` / `set_value(store, v)`), as wasmtime exposes one."""

    def __init__(self, v=0):
        self.v = v

    def value(self, store):
        return self.v

    def set_value(self, store, v):
        self.v = v


def _classify(e):
    """The scalar call's `classify_trap` (runtime `_Instance.call`): fuel by its code, every other real trap named."""
    if isinstance(e, wt.Trap) and e.trap_code is not None:
        return FuelExhausted("fuel") if e.trap_code == wt.TrapCode.OUT_OF_FUEL else WasmTrap("trap")
    return None


def _settle_row(call: str, ovf_after: int, twin: bool, refuse: bool, err: int):
    rec = S.StatusRecord(None, _G(7), _G(7), _G(0), None, "k", _G(7) if refuse else None)
    wrote = []

    def call_fn(args):
        if call == "trap4":  # the failure tail: the cause, then `unreachable`
            rec.ovf.v = S.OVF_HEAP_EXHAUSTED
            raise _real_trap("unreachable")
        if call in ("fuel4", "div4"):  # the cause set, then an engine trap of another kind
            rec.ovf.v = S.OVF_HEAP_EXHAUSTED
            raise _real_trap("spin" if call == "fuel4" else "div")
        if call == "trap":
            rec.ovf.v = ovf_after  # a channel-O cause set earlier in the call, then an unrelated trap
            raise _real_trap("unreachable")
        if call == "refuse":
            if rec.refuse is not None:
                rec.refuse.v = 3
            raise _real_trap("unreachable")
        if call == "host":
            raise KeyError("host")
        rec.ovf.v = ovf_after
        rec.err_code.v = err
        return 42

    try:
        r = S.settle(rec, lambda: [], call_fn, lambda: wrote.append(1), (lambda: "twin") if twin else None,
                     classify_trap=_classify)
        got = "twin" if r == "twin" else ("value+wb" if wrote else "value")
    except MemoryError as e:
        got = "MemoryError" if (e.args == () and e.__context__ is None and e.__cause__ is None) else "MemoryError-inexact"
    except Exception as e:  # noqa: BLE001
        got = type(e).__name__
    if rec.ovf.v == S.OVF_HEAP_EXHAUSTED:
        got += "+stale-cause"
    return got


def _settle_want(call, ovf_after, twin, refuse, err):
    if call == "refuse" and refuse:
        return "WasmRefused"
    if call in ("trap", "refuse", "div4"):
        return "twin" if twin else "WasmTrap"
    if call == "fuel4":
        return "twin" if twin else "FuelExhausted"
    if call == "trap4":
        return "twin" if twin else "MemoryError"
    if call == "host":
        return "KeyError"
    if ovf_after:
        return "twin" if twin else ("MemoryError" if ovf_after in (S.OVF_LIST_REPEAT, S.OVF_HEAP_EXHAUSTED)
                                    else "OverflowError")
    return "value+wb" if not err else "TypeError"  # ERROR_NAMES[2]


def _settle_space():
    for call in ("ok", "trap4", "fuel4", "div4", "trap", "refuse", "host"):
        for ovf_after in (0, 1, 2, 3, 4):
            for err in (0, 2):
                for twin in (False, True):
                    for refuse in (False, True):
                        if call != "ok" and err:
                            continue
                        if call != "ok" and ovf_after and not (call == "trap" and ovf_after != S.OVF_HEAP_EXHAUSTED):
                            continue
                        yield call, ovf_after, twin, refuse, err


def test_heap_exhaustion_pip_settle_rows():
    rows = list(_settle_space())
    assert len(rows) >= 40
    bad = [(r, _settle_row(*r), _settle_want(*r)) for r in rows if _settle_row(*r) != _settle_want(*r)]
    assert not bad, bad


def test_heap_exhaustion_pip_settle_control_cause_ignored_is_red(monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "heap_cause_ignored")
    bad = [r for r in _settle_space() if _settle_row(*r) != _settle_want(*r)]
    assert len(bad) >= 2 and all(r[0] == "trap4" for r in bad), bad


@pytest.mark.parametrize("start", [(1 << 31), (1 << 31) + 8, (1 << 32) - (1 << 16)])
def test_heap_exhaustion_alloc8_pointer_above_2gib_is_unsigned(tmp_path, start):
    """A pointer at or above 2**31 comes back from wasmtime NEGATIVE; read signed it would index from the END of
    memory. The sandbox reaches 4 GiB lazily (only the touched page is committed)."""
    kern = ServerKernel.from_wasm(_module(tmp_path), sandbox=Sandbox(memory_bytes=4 << 30), name="heap625")
    inst = kern._instance()
    inst.heap_ptr.set_value(inst.store, start - (1 << 32))  # the i32 global holds it two's-complement
    p = inst._alloc8(inst.store, 16)
    assert p == start
    inst.memory.write(inst.store, b"\xab" * 16, p)
    assert bytes(inst.memory.read(inst.store, p, p + 16)) == b"\xab" * 16


@pytest.mark.parametrize("fault,calls", [("alloc_cause_ignores_trap_code", {"fuel4", "div4"}),
                                         ("alloc_every_trap_memory", {"fuel4", "div4", "trap", "refuse"}),
                                         ("heap_cause_not_consumed", {"trap4", "fuel4", "div4"})])
def test_heap_exhaustion_pip_settle_classifier_control_is_red(monkeypatch, fault, calls):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    bad = [r for r in _settle_space() if _settle_row(*r) != _settle_want(*r)]
    assert bad and {r[0] for r in bad} <= calls, bad


# ---------------------------------------------------------------------------------------- every path x every cause
# tests/differential/heap_exhaustion/alloc_cause_625.py: the argument marshaller (list / array / str), the batch
# buffers, and the allocations inside a scalar, str and engine kernel, each x {fuel, memory, genuine trap}, through
# real modules (and an instance-local `__alloc` stand-in for the signal pairs no program reaches on demand); judged
# by the cause table and, after each failure, by the next call on the same instance.
CAUSES = REPO / "tests" / "differential" / "heap_exhaustion" / "alloc_cause_625.py"


def _causes(fault: str | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.pop("PYTHSCRIBE_TEST_FAULT", None)
    if fault:
        env["PYTHSCRIBE_TEST_FAULT"] = fault
    legacy = Path(os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS")
                  or REPO / "target" / "test-faults" / "release" / "pyths")
    if legacy.is_file():
        env["ALLOC625_LEGACY_PYTHS"] = str(legacy)
    return subprocess.run([sys.executable, str(CAUSES), "--build", f"head={_pyths(None)}:{REPO}"],
                          capture_output=True, text=True, timeout=1800, env=env)


def test_heap_exhaustion_every_path_every_cause():
    r = _causes()
    assert r.returncode == 0 and "cells (of 21)" in r.stdout and "21 cells" in r.stdout \
        and " misclassified 0 " in r.stdout and " red 0 " in r.stdout, r.stdout[-4000:] + r.stderr[-2000:]


@pytest.mark.parametrize("fault", ["alloc_every_trap_memory", "alloc_cause_ignores_trap_code", "alloc_engine_text",
                                   "heap_cause_ignored", "heap_cause_not_consumed"])
def test_heap_exhaustion_every_path_control_is_red(fault):
    r = _causes(fault)
    assert r.returncode == 1 and " red 0 " not in r.stdout, r.stdout[-3000:] + r.stderr[-2000:]
