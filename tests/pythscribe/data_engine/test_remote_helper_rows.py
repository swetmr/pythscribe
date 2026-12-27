"""A compile unit's helpers on the remote-worker transport: the generated local / worker rows of `_remote_helper_rows`
(helper depth x the builtin x the namespace changed x when x every entry x both fallback modes), each against
CPython's own answer, and each worker row against its local twin. Every function the unit compiles is proven in its
own namespaces (its globals and its `__builtins__`) on the worker exactly as locally.

Paired controls (test faults; each turns rows RED):
* `remote_helper_proof_dropped`: the worker's unit carries the kernel's part only, so a helper's own builtins go
  unproven on every worker entry (the local rows stay GREEN);
* `unit_parts_unchecked`: a record's unit without its parts is proven on the kernel's namespaces instead of
  refused (the fail-closed rule of `WasmUdf._proof_unit`).
"""
from __future__ import annotations

import collections

import pytest

from conftest import gate_import

pd = gate_import("pandas")
gate_import("polars")
gate_import("cloudpickle")

from m3_common import engine_env  # noqa: E402,F401
import _remote_helper_rows as H  # noqa: E402
from pythscribe.decorators import WasmEngineRefusal  # noqa: E402


def tally(rows):
    return collections.Counter((r["entry"], r["verdict"]) for r in rows)


def bad(rows):
    return [(r["case"], r["step"], r["entry"], r["mode"], r["got"], r["want"]) for r in rows
            if r["verdict"] in ("WRONG", "UNCOMPILED") or r["differs"]]


@pytest.mark.parametrize("op", sorted(H.OPS))
def test_generated_rows_are_cpythons_answer_and_the_local_twins(engine_env, allow_fallback, op):
    rows = H.run(lambda t: t[0] == op)
    assert rows and not bad(rows), bad(rows)[:10]
    # every entry exercises the compiled path where nothing is changed: a strict row equal to CPython's answer
    for e in H.ENTRIES:
        untouched = [r for r in rows if r["entry"] == e.name and r["mode"] == "raise" and r["case"].endswith(":none:before")]
        assert untouched and all(r["verdict"] == "equal" for r in untouched), (e.name, tally(untouched))
    # a builtin replaced in the HELPER's own namespace is seen on every worker entry: refused under "raise"
    for name in H.WORKERS:
        leaf = [r for r in rows if r["entry"] == name and r["mode"] == "raise" and ":leaf:leaf:before" in r["case"]]
        assert leaf and {r["verdict"] for r in leaf} == {"refused"}, (name, tally(leaf))


def test_closure_rows(engine_env, allow_fallback):
    rows = H.mark_differs(H.run_closures())
    assert rows and not bad(rows), bad(rows)[:10]


def test_wasm_decorated_kernel_rows(engine_env, allow_fallback):
    rows = H.mark_differs(H.run_decorated())
    assert rows and not bad(rows), bad(rows)[:10]
    strict = {r["verdict"] for r in rows if r["mode"] == "raise" and r["case"].endswith(":single:untouched")}
    assert strict == {"equal"}, strict  # compiled on every entry
    # the pinned pre-existing rows (`H.PINNED`): exactly the pickled `@wasm`-with-helper default-mode rows
    pinned = {(r["case"], r["entry"], r["mode"]) for r in rows if r["verdict"] == H.PINNED}
    assert pinned == {(f"{op}:helper:{own}", "pickled", "python") for op in H.OPS
                      for own in ("untouched", "own_builtins")}, sorted(pinned)


def test_worker_without_the_file_proves_the_drivers_unit(engine_env, allow_fallback):
    """The worker admits the driver's text when it is one def compiling to its code: compiled where its namespaces
    are the interpreter's, refused under "raise" where the kernel's own builtins replace the one it reads. A helper
    unit's text is refused; once the file is back the worker (and a driver that had no file) binds it again."""
    rows = H.mark_differs(H.run_nofile())
    assert rows and not bad(rows), bad(rows)[:10]
    strict = collections.Counter((":".join(r["case"].split(":")[1:]), r["step"], r["verdict"])
                                 for r in rows if r["mode"] == "raise")
    assert set(strict) == {("single:untouched", "after", "equal"), ("single:own_builtins", "after", "refused"),
                           ("helper:untouched", "after", "refused"), ("helper:untouched", "file_back", "equal"),
                           ("helper:driver_nofile", "after", "refused"),
                           ("helper:driver_nofile", "file_back", "equal")}, strict


# ------------------------------------------------------------------------------------------- the review's witness
def witness():
    """`h(x) = abs(x)` with its own builtins (`abs` returns 97), `k(x) = h(x)` with the interpreter's: CPython's
    `k(-7)` is 97."""
    c = H.Case("abs_int", 1, "leaf", "leaf", "before")
    c.apply()
    return c


@pytest.mark.parametrize("entry", [e for e in H.ENTRIES if e.worker], ids=lambda e: e.name)
def test_witness_on_every_worker_entry(engine_env, allow_fallback, entry):
    c = witness()
    assert c.k(-7) == 97
    strict, default = entry(c.k, "raise", [-7]), entry(c.k, "python", [-7])
    got = H.observe(strict.call)
    assert got == ("refuse", "kernel-not-compilable"), got
    if entry is H.Pickled:  # the pickle gate refuses whatever `fallback` is (the rebuilt UDF would not see it)
        assert H.observe(default.call) == ("refuse", "kernel-not-compilable")
    else:
        assert H.observe(default.call) == ("ok", [H.bits(97)])


# ------------------------------------------------------------------------------------------- the paired controls
def _helper_cases(t):
    op, depth, reader, target, timing = t
    return reader == "leaf" and target == "leaf" and timing in ("before", "after_warm")


def test_control_helper_proof_dropped_is_red(engine_env, allow_fallback, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "remote_helper_proof_dropped")
    rows = H.run(_helper_cases)
    wrong = {r["entry"] for r in rows if r["verdict"] == "WRONG"}
    assert wrong == set(H.WORKERS), tally(rows)  # every worker entry, and never the local UDF
    assert sum(r["differs"] for r in rows) > 0


def _unit_without_parts(fault, monkeypatch):
    """The witness on the local UDF whose record's unit is bound and then stripped of its parts."""
    from pythscribe.data import engine as E

    c = witness()
    u = E.WasmUdf(c.k, fallback="raise")
    rec = u._current()
    u._unit(rec)
    rec.payload.parts = None
    if fault:
        monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    return H.observe(lambda: u(pd.Series([-7])))


def test_a_unit_without_its_parts_is_refused(engine_env, allow_fallback, monkeypatch):
    assert _unit_without_parts(None, monkeypatch) == ("refuse", "kernel-not-compilable")


def test_control_unit_parts_unchecked_is_red(engine_env, allow_fallback, monkeypatch):
    assert _unit_without_parts("unit_parts_unchecked", monkeypatch) == ("ok", [H.bits(7)])  # compiled: abs(-7)


def test_the_rebuilt_udf_carries_its_parts(engine_env, allow_fallback):
    """The pickled UDF's unit: the kernel and each helper def, every one the rebuilt function."""
    import pickle

    from pythscribe.data import engine as E

    c = H.Case("abs_int", 3, "leaf", "none", "before")
    u = pickle.loads(pickle.dumps(E.WasmUdf(c.k, fallback="raise")))
    parts = u._current().payload.parts
    g = u.python_fn.__globals__
    local = [f.__name__ for f, _ in E.bound_unit(c.k)[2]]  # the local unit's functions, in its order
    assert local == ["k", "g2", "g", "h"] and [f.__name__ for f, _ in parts] == local
    assert all(f is g[f.__name__] and f.__globals__ is g for f, _ in parts)
    assert all(t.startswith(f"def {f.__name__}(") for f, t in parts)
    assert H.observe(lambda: u(pd.Series([-7, 2]))) == ("ok", [H.bits(7), H.bits(2)])  # compiled (strict)
    g["abs"] = lambda x: 97  # a module-level shadow in the rebuilt namespace: CPython's rebuilt k(-7) is 97
    assert u.python_fn(-7) == 97
    with pytest.raises(WasmEngineRefusal):
        u(pd.Series([-7]))
