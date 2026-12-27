"""Module-level helpers compiled into an engine kernel's unit: the generated rows of `_helper_rows` (helper shapes x
call-edge rebinding routes x a helper's own builtins x NumPy scalars reaching a helper's parameter x every entry x
both fallback modes) against CPython's own answer on the SHIPPED path, each property with a paired control that
turns its rows RED.

1. A helper's OWN builtins namespace (`function.__builtins__`, fixed when the function is made and not necessarily
   the kernel's): the bindings each unit function lowers are proved in that function's own namespaces and re-read
   per batch.
2. A call edge is a global name resolved at the call: every edge of the unit -- recursion back to the kernel
   included -- must resolve, in the call's one observation, to the function compiled under that name.
3. A row field's NumPy scalar stays one inside every function it is passed to: the engine table's class-dependent
   refusals apply there too.
"""
from __future__ import annotations

import builtins
import collections
import pickle
import types

import pytest

from conftest import gate_import

pd = gate_import("pandas")
np = gate_import("numpy")

from m3_common import compiler_fault, engine_env  # noqa: E402,F401
import _helper_rows as H  # noqa: E402
from pythscribe import wasm  # noqa: E402
from pythscribe.decorators import WasmEngineRefusal  # noqa: E402

STRICT = wasm(fallback="raise")


def tally(rows):
    return collections.Counter(r["verdict"] for r in rows)


def wrong(rows):
    return [(r["case"], r["entry"], r["mode"], r["got"], r["want"]) for r in rows if r["verdict"] == "WRONG"]


# every family: no wrong row, and the compiled path is exercised (a strict row equal to CPython's answer)
@pytest.mark.parametrize("family", sorted(H.FAMILIES))
def test_generated_helper_rows_are_cpythons_answer(engine_env, allow_fallback, family):
    rows = H.run(family)
    assert rows and not wrong(rows), wrong(rows)[:10]
    strict = [r for r in rows if r["mode"] == "raise"]
    if family == "refused_shape":  # a helper the unit cannot carry exactly: every strict row is a loud refusal
        assert {r["verdict"] for r in strict} == {"refused"}, tally(rows)
        return
    # the compiled path is exercised, never refused where the unit is exact: every plain shape, every binding
    # restored after a route, an untouched private builtins namespace, a value-decided NumPy operation
    must = [r for r in strict if family == "shape" or r["case"].endswith((":restored", ":untouched"))
            or (family == "numpy_param" and r["case"].split(":")[0] in VALUE_DECIDED
                # (an int parameter given the float64 row's field is the typed call's refusal, not provenance)
                and not (r["case"].startswith("add_int") and r["case"].endswith("int64+float64")))]
    assert all(r["verdict"] in ("equal", "equal_raise") for r in must), \
        [(r["case"], r["entry"], r["got"]) for r in must if r["verdict"] not in ("equal", "equal_raise")][:10]
    assert must or family == "private_builtins", (family, tally(rows))
    assert any(r["verdict"] == "equal" for r in strict), (family, tally(rows))


VALUE_DECIDED = {"mul", "cmp", "add_int"}


EXPECT_RED = {
    # the unit's obligations proved on the kernel's namespaces only: a helper's private builtins unseen
    "helper_proof_kernel_only": "private_builtins",
    # a call edge matched by its name: the unit calls itself where CPython calls the new binding
    "helper_edge_unchecked": "route",
    # the resolution read live when the unit is built and kept out of the observation (the kernel's own name
    # unrecorded): a later rebinding to a non-function or an unbinding reuses the compiled unit
    "helper_resolution_dropped": "route",
}


@pytest.mark.parametrize("fault", sorted(EXPECT_RED))
def test_each_helper_control_is_red(engine_env, allow_fallback, monkeypatch, fault):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    rows = H.run(EXPECT_RED[fault])
    assert wrong(rows), (fault, tally(rows))


def test_the_call_provenance_control_is_red(compiler_fault, allow_fallback):
    """Compiler control: NumPy provenance stops at a call -- a NumPy int's `math.floor` / a NumPy `**` inside a
    helper compile with Python's protocol and return values pandas does not."""
    compiler_fault("engine_np_call_provenance_dropped")
    rows = H.run("numpy_param")
    bad = {r["case"].split(":")[0] for r in rows if r["verdict"] == "WRONG"}
    assert {"floor", "ceil", "trunc", "pow_ff", "pow_builtin"} <= bad, (bad, tally(rows))


# ------------------------------------------------------------------------------------- the review's witnesses
def test_a_helpers_private_builtin_rebound_after_warming_is_cpythons(engine_env, allow_fallback, tmp_path):
    mod = H.load("def h(x: float) -> float:\n    return abs(x)\n\n\ndef k(x: float) -> float:\n    return h(x)\n")
    b = dict(builtins.__dict__)
    H.with_builtins(mod, "h", b)
    s = pd.Series([-2.0, 3.0])
    assert H.observe(lambda: s.map(mod.k, engine=STRICT)) == H.observe(lambda: s.map(mod.k))  # compiled, equal
    b["abs"] = lambda x: 99.0
    assert H.observe(lambda: s.map(mod.k)) == ("ok", "float64", [H.bits(99.0)] * 2)
    with pytest.raises(WasmEngineRefusal) as ei:
        s.map(mod.k, engine=STRICT)
    assert ei.value.reason == "kernel-not-compilable" and "builtins namespace" in str(ei.value), str(ei.value)
    assert H.observe(lambda: s.map(mod.k, engine=wasm)) == H.observe(lambda: s.map(mod.k))


@pytest.mark.parametrize("route", ["lambda", "other_def", "int", "delete"])
def test_a_helper_calling_a_rebound_kernel_name_is_cpythons(engine_env, allow_fallback, route):
    mod = H.load(H.KERNEL_EDGE["helper_to_kernel"] + "\n\n" + H.INT_OTHER)
    k = mod.k
    s = pd.Series([1, 2, 0])
    assert H.observe(lambda: s.map(k, engine=STRICT)) == ("ok", "int64", [H.bits(v) for v in (2, 3, 1)])
    H.apply_route(mod, "k", route)
    with pytest.raises(WasmEngineRefusal) as ei:
        s.map(k, engine=STRICT)
    assert "calls `k` as the function compiled under that name" in str(ei.value), str(ei.value)
    assert H.observe(lambda: s.map(k, engine=wasm)) == H.observe(lambda: s.map(k))


def test_a_numpy_int_reaching_a_helpers_floor_is_refused_with_its_key(engine_env, allow_fallback):
    mod = H.load("import math\n\n\ndef h(x: int) -> int:\n    return math.floor(x)\n\n\n"
                 "def k(row) -> int:\n    return h(row['x'])\n")
    df = pd.DataFrame({"x": np.array([2 ** 53 + 1, 3], dtype="int64")})
    assert df.apply(mod.k, axis=1).tolist() == [2 ** 53, 3]  # pandas: `np.int64` has no `__floor__`
    with pytest.raises(WasmEngineRefusal) as ei:
        df.apply(mod.k, axis=1, engine=STRICT)
    assert ei.value.reason == "engine-op-not-admitted" and "[numpy-through-call]" in str(ei.value), str(ei.value)
    assert H.observe(lambda: df.apply(mod.k, axis=1, engine=wasm)) == H.observe(lambda: df.apply(mod.k, axis=1))


def test_a_numpy_power_reaching_a_helper_is_refused_with_its_key(engine_env, allow_fallback):
    mod = H.load("def h(x: float, y: float) -> float:\n    return x ** y\n\n\n"
                 "def k(row) -> float:\n    return h(row['a'], row['b'])\n")
    df = pd.DataFrame({"a": [0.0, 2.0], "b": [-1.0, 0.5]})
    with pytest.raises(WasmEngineRefusal) as ei:
        df.apply(mod.k, axis=1, engine=STRICT)
    assert ei.value.reason == "engine-op-not-admitted" and "[numpy-through-call]" in str(ei.value), str(ei.value)
    assert H.observe(lambda: df.apply(mod.k, axis=1, engine=wasm)) == H.observe(lambda: df.apply(mod.k, axis=1))


def test_a_value_decided_helper_still_compiles_with_numpy_fields(engine_env):
    """Provenance is not a blanket refusal: a helper whose operations the value decides compiles and equals."""
    mod = H.load("def h(x: float, y: float) -> float:\n    return x * y - 1.0\n\n\n"
                 "def k(row) -> float:\n    return h(row['a'], row['b'])\n")
    df = pd.DataFrame({"a": [0.5, -0.0, 1e300], "b": [2.0, 3.0, 1e10]})
    assert H.observe(lambda: df.apply(mod.k, axis=1, engine=STRICT)) == H.observe(lambda: df.apply(mod.k, axis=1))


def test_a_helper_with_private_builtins_refuses_to_pickle(engine_env, allow_fallback):
    """The pickle carries the unit's text only (rebuilt on the standard builtins): a helper whose own builtins
    rebind a lowered name cannot travel."""
    mod = H.load("def h(x: float) -> float:\n    return abs(x)\n\n\ndef k(x: float) -> float:\n    return h(x)\n")
    b = dict(builtins.__dict__)
    b["abs"] = lambda x: 99.0
    H.with_builtins(mod, "h", b)
    with pytest.raises(WasmEngineRefusal):
        pickle.dumps(wasm(mod.k, fallback="raise"))


def test_a_same_code_copy_of_the_kernel_under_its_name_is_refused_loudly(engine_env, allow_fallback):
    """The kernel's name rebound to a new function of the SAME code: not the function compiled under that name
    (the edge is checked by identity), so a loud refusal under "raise" and CPython's answer by default."""
    mod = H.load(H.KERNEL_EDGE["kernel_self"])
    k = mod.k
    s = pd.Series([1, 2, 0])
    assert H.observe(lambda: s.map(k, engine=STRICT))[0] == "ok"
    mod.k = types.FunctionType(k.__code__, mod.__dict__, "k")
    assert H.observe(lambda: s.map(k, engine=STRICT)) == ("refuse", "kernel-not-compilable")
    assert H.observe(lambda: s.map(k, engine=wasm)) == H.observe(lambda: s.map(k))
