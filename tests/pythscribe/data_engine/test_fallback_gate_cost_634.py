"""#634: a compile refusal that produced no new evidence does not repeat the binding gate's work.

The engine's binding gate (`WasmUdf._shadow_gate`) runs once per call, before the module cache. When no compiler is
usable, the compile that follows refuses `compiler-unavailable` before any compiler runs, so it answers nothing the
gate did not already know, and the gate is not run a second time for that call; the compile unit is read from the
call's record, not looked up again. Generated over the per-element `udf.scalar` path (`s.map(wasm(f))`) and the K1
batch path (`u(series)`), both fallback modes, with and without a module shadow.

Kept: compiler availability is asked afresh on every call (a compiler made usable later compiles, answers the
inventory, and the gate refuses a shadow from then on), and a refusal that DID answer the inventory is gated (the
shadow is the refusal reported: `test_a_shadow_is_refused_before_the_compilers_refusal`).
"""
from __future__ import annotations

import hashlib
import importlib
import math
import os
import struct
import sys
import textwrap
import types

import pytest

from conftest import gate_import

pd = gate_import("pandas")

from m3_common import engine_env  # noqa: E402,F401

SRC = textwrap.dedent('''
    import math


    def kTAG(x: float) -> float:
        return math.exp(x) * 0.95 + 0.05
''')
N = 40


def _tag() -> str:
    return hashlib.sha256(os.environ.get("PYTEST_CURRENT_TEST", "").split(" ")[0].encode()).hexdigest()[:12]


def _kernel(tmp_path, shadow: bool):
    tag = _tag()
    name = f"kern_cost_{tag}"
    (tmp_path / f"{name}.py").write_text(SRC.replace("TAG", tag), encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        sys.modules.pop(name, None)
        m = importlib.import_module(name)
    finally:
        sys.path.remove(str(tmp_path))
    if shadow:
        m.math = types.SimpleNamespace(exp=lambda x: 5.0)
    return m, getattr(m, f"k{tag}")


def _bits(v: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", float(v)))[0]


@pytest.fixture
def counted(monkeypatch):
    """Counts `_shadow_gate` and `_unit` calls (wrapping them; their results are unchanged)."""
    from pythscribe.data import engine as E

    c = {"gate": 0, "unit": 0}
    og, ou = E.WasmUdf._shadow_gate, E.WasmUdf._unit

    def gate(self, *a, **k):
        c["gate"] += 1
        return og(self, *a, **k)

    def unit(self, *a, **k):
        c["unit"] += 1
        return ou(self, *a, **k)

    monkeypatch.setattr(E.WasmUdf, "_shadow_gate", gate)
    monkeypatch.setattr(E.WasmUdf, "_unit", unit)
    return c


@pytest.fixture
def no_compiler(engine_env, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(tmp_path / "no-such-pyths"))
    return engine_env


@pytest.mark.parametrize("shadow", [False, True])
@pytest.mark.parametrize("fallback", ["auto", "raise"])
@pytest.mark.parametrize("path", ["scalar", "series"])
def test_a_refusal_without_a_compiler_runs_the_gate_once_per_call(no_compiler, allow_fallback, counted, tmp_path,
                                                                   path, fallback, shadow):
    """N calls with no compiler: N gate runs; compile-unit reads N + 1 on the scalar path (the record's first read,
    then one per compile) and 2N + 1 on the batch path (plus the kind's read per call: a kind read without a compiler
    is asked afresh), as on main; the oracle's value bit for bit under `auto`, `compiler-unavailable` raised per call
    under `raise`."""
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    m, fn = _kernel(tmp_path, shadow)
    u = wasm(fn, fallback="raise") if fallback == "raise" else wasm(fn)
    xs = [0.25 * i - 3.0 for i in range(N)]
    want = [(5.0 if shadow else math.exp(x)) * 0.95 + 0.05 for x in xs]
    if fallback == "raise":
        for x in xs:
            with pytest.raises(WasmEngineRefusal) as e:
                u(x) if path == "scalar" else u(pd.Series([x]))
            assert e.value.reason == "compiler-unavailable", e.value.reason
    elif path == "scalar":
        got = pd.Series(xs).map(u).tolist()
        assert [_bits(v) for v in got] == [_bits(v) for v in want]
    else:
        got = [u(pd.Series([x])).tolist()[0] for x in xs]
        assert [_bits(v) for v in got] == [_bits(v) for v in want]
    assert counted["gate"] == N, counted
    assert counted["unit"] == (N + 1 if path == "scalar" else 2 * N + 1), counted


@pytest.mark.parametrize("fallback", ["auto", "raise"])
def test_a_compiler_made_usable_later_is_asked_and_gates_the_shadow(engine_env, allow_fallback, monkeypatch,
                                                                     tmp_path, fallback):
    """Nothing about the no-compiler refusals is remembered: once a compiler is usable, the next call compiles, the
    compiler answers the inventory and the module shadow is refused (`kernel-not-compilable`, not
    `compiler-unavailable`); under `auto` every call computes CPython's 5.0-based value."""
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    good = os.environ["PYTHSCRIBE_PYTHS"]
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(tmp_path / "no-such-pyths"))
    m, fn = _kernel(tmp_path, shadow=True)
    u = wasm(fn, fallback="raise") if fallback == "raise" else wasm(fn)
    reasons = []
    for i in range(6):
        if i == 3:
            monkeypatch.setenv("PYTHSCRIBE_PYTHS", good)
        if fallback == "raise":
            with pytest.raises(WasmEngineRefusal) as e:
                u(1.5)
            reasons.append(e.value.reason)
        else:
            assert _bits(u(1.5)) == _bits(5.0 * 0.95 + 0.05)
    if fallback == "raise":
        assert reasons == ["compiler-unavailable"] * 3 + ["kernel-not-compilable"] * 3, reasons
    assert u._current().payload.shadow_in is not None  # the compiler's answer reached the gate


ROW_SRC = textwrap.dedent('''
    def rTAG(row) -> float:
        return sum(row["a"] for _ in range(2))
''')


def _held_exceptions(garbage: list) -> list:
    """The `kernel` / `kernel_k2` frames in `garbage` whose locals still hold the exception they raised."""
    held = []
    for o in garbage:
        if type(o).__name__ == "frame" and o.f_code.co_name in ("kernel", "kernel_k2"):
            if any(isinstance(v, BaseException) for v in o.f_locals.values()):
                held.append(o.f_code.co_name)
    return held


@pytest.mark.parametrize("path", ["scalar", "series"])
def test_a_refused_call_leaves_no_reference_cycle(no_compiler, allow_fallback, tmp_path, path):
    """A refused call (here `compiler-unavailable`, then the oracle) leaves no cyclic garbage: the frame that
    re-raises the refusal after its handler drops it (CPython's handler deletes its `as` name for the same reason),
    so 30 calls leave nothing for the cyclic collector."""
    import gc

    from pythscribe import wasm

    m, fn = _kernel(tmp_path, shadow=False)
    u = wasm(fn)
    call = (lambda: u(0.5)) if path == "scalar" else (lambda: u(pd.Series([0.5])))
    call()
    gc.collect()
    gc.disable()
    try:
        for _ in range(30):
            call()
        assert gc.collect() == 0
    finally:
        gc.enable()


def test_a_refused_row_kernel_frame_drops_its_exception(engine_env, allow_fallback, tmp_path):
    """The K2 path (`kernel_k2`, a compile refusal with the release compiler): no `kernel` / `kernel_k2` frame left for
    the cyclic collector still holds the refusal it raised. (The K2 refused path leaves other cyclic garbage on main
    too; this pins the frame <-> exception cycle only.)"""
    import gc

    from pythscribe import wasm

    tag = _tag()
    name = f"kern_cost_rows_{tag}"
    (tmp_path / f"{name}.py").write_text(ROW_SRC.replace("TAG", tag), encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        m = importlib.import_module(name)
    finally:
        sys.path.remove(str(tmp_path))
    u = wasm(getattr(m, f"r{tag}"))
    df = pd.DataFrame({"a": [1.5]})
    assert u(df).tolist() == [3.0]
    gc.collect()
    flags = gc.get_debug()
    gc.disable()
    gc.set_debug(gc.DEBUG_SAVEALL)
    try:
        for _ in range(5):
            u(df)
        gc.collect()
        held = _held_exceptions(gc.garbage)
    finally:
        gc.garbage.clear()
        gc.set_debug(flags)
        gc.enable()
    assert held == [], held
