"""#493a M2 — the pip host boundary (plan §3.1, requirements A4 / A5(e) / E.16), driven through the
SHIPPED `@wasm` server path (compile-on-first-call -> wasmtime -> `ServerKernel.call`).

SPOTs (validation V1): every mismatched-repr call shows the OD1(a) fallback marker (`python_calls` +1,
`server_calls` +0) and CPython's value/exception on the caller's OWN arguments; every matching call
runs the kernel (`server_calls` +1). Paired negative controls (validation V6): NC4, NC4b, NC44,
NC45 (a)-(d), NC46 (a)/(b), NC47, NC37 (a)/(c), NC-Z3 (pip), NC-Z9 (pip); each mutant is shown RED
against the same witness the clean path passes.
"""
from __future__ import annotations

import array
import enum
import os
from pathlib import Path

import pytest

from conftest import gate
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from numrepr_lanes import same_repr  # THE value judge (a float by its bits)
from pythscribe.build import BuildError, find_pyths
import pythscribe.runtime as rt
from pythscribe.runtime import ReprMismatch, ServerFfiError, wasmtime_available


@pytest.fixture(autouse=True)
def _jit_on(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)


def _req():
    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(wasmtime_available(), "wasmtime-py required for the server path")


class K(enum.IntEnum):
    Z = 0


class F(float):
    __add__ = lambda s, o: 99.0  # noqa: E731 -- the W1d witness: a subclass with its own __add__


SRC = {
    "id_f": "def f(a: float) -> float:\n    return a\n",
    "id_i": "def f(a: int) -> int:\n    return a\n",
    "neg": "def f(x: int) -> int:\n    return -x\n",
    "h": "def f(x: float) -> float:\n    return x // 2\n",
    "m2": "def f(x: float) -> float:\n    return x % 2\n",
    "add1": "def f(x: float) -> float:\n    return x + 1.0\n",
    "pick": "def f(xs: list[int], i: int) -> int:\n    return xs[i]\n",
    "store15": "def f(xs: list[float]) -> None:\n    xs[0] = 1.5\n",
    "store5": "def f(xs: list[int]) -> None:\n    xs[0] = 5\n",
    "first_f": "def f(xs: list[float]) -> float:\n    return xs[0]\n",
    "first_i": "def f(xs: list[int]) -> int:\n    return xs[0]\n",
    "td": "def f(x: float, y: float) -> float:\n    return x / y\n",
    "fd": "def f(x: float, y: float) -> float:\n    return x // y\n",
    "md": "def f(x: float, y: float) -> float:\n    return x % y\n",
}


def _bind(import_source, key):
    from pythscribe import binding_of

    _req()
    m = import_source("from pythscribe import wasm\n\n@wasm\n" + SRC[key], f"m2_{key}")
    b = binding_of(m.f)
    b.ensure_compiled()
    assert b.mode == "server", f"{key}: the witness must be admitted ({b.mode}: {b.mode_reason} {b._jit_reason})"
    return m.f, b


def _oracle(key, *args):
    ns: dict = {"F": F, "K": K}
    exec(compile(SRC[key], "<oracle>", "exec"), ns)  # noqa: S102 -- the CPython oracle of a witness
    try:
        return "ok", ns["f"](*args)
    except Exception as e:  # noqa: BLE001
        return "exc", (type(e), str(e))


def _run(fn, *args):
    try:
        return "ok", fn(*args)
    except Exception as e:  # noqa: BLE001
        return "exc", (type(e), str(e))


def _copy(a):
    return list(a) if isinstance(a, list) else a


# (id, witness, args, lane): lane "py" = the OD1(a) fallback (python +1, server +0), "wasm" = the kernel
SPOTS = [
    ("W1", "id_f", (2**53 + 1,), "py"),
    ("W1-match", "id_f", (2.5,), "wasm"),
    ("W2", "id_f", (2,), "py"),
    ("W13", "id_i", (True,), "py"),
    ("W13-match", "id_i", (3,), "wasm"),
    ("W1b", "h", (7,), "py"),
    ("W1b-big", "h", (2**53 + 3,), "py"),
    ("W1b-match", "h", (7.0,), "wasm"),
    ("W1c", "m2", (2**53 + 1,), "py"),
    ("W1d", "add1", (F(2.0),), "py"),
    ("intenum", "neg", (K.Z,), "py"),
    ("W1e-tuple", "pick", ((1, 2), 5), "py"),
    ("W1e-range", "pick", (range(2), 5), "py"),
    ("W1f-key0", "pick", ({1: "a", 2: "b"}, 0), "py"),
    ("W1f-key1", "pick", ({1: "a", 2: "b"}, 1), "py"),
    ("W1e-array", "pick", (array.array("q", [1, 2]), 5), "py"),
    ("W1e-match", "pick", ([1, 2], 1), "wasm"),
    ("W11-elem", "first_i", ([True, 1],), "py"),
    ("W12", "first_f", ([2**53 + 1],), "py"),
    ("W12-match", "first_f", ([2.5],), "wasm"),
    # XU-3 messages: the fallback runs the body on the caller's OWN ints, so the exception TEXT is the
    # int one of THIS interpreter (3.12: `integer division or modulo by zero`; 3.14: `division by zero`)
    ("XU3-td", "td", (1, 0), "py"),
    ("XU3-fd", "fd", (1, 0), "py"),
    ("XU3-md", "md", (1, 0), "py"),
]


@pytest.mark.parametrize("spot", SPOTS, ids=[s[0] for s in SPOTS])
def test_m2_pip_boundary_spots(spot, import_source):
    sid, key, args, lane = spot
    f, b = _bind(import_source, key)
    want = _oracle(key, *[_copy(a) for a in args])
    py0, sv0 = b.python_calls, b.server_calls
    got = _run(f, *[_copy(a) for a in args])
    assert got[0] == want[0], f"{sid}: pip {got}, CPython {want}"
    if got[0] == "ok":
        assert same_repr(got[1], want[1]), f"{sid}: pip returned {got[1]!r}, CPython {want[1]!r}"
    else:
        assert got[1] == want[1], f"{sid}: pip raised {got[1]}, CPython {want[1]}"
    delta = (b.python_calls - py0, b.server_calls - sv0)
    assert delta == ((1, 0) if lane == "py" else (0, 1)), f"{sid}: lane markers {delta} (want {lane})"


def test_m2_xu3_matching_call_runs_the_kernel(import_source):
    """XU-3: the matching call `td(1.0, 0.0)` runs the kernel (server +1) and raises ZeroDivisionError."""
    f, b = _bind(import_source, "td")
    py0 = b.python_calls
    with pytest.raises(ZeroDivisionError):
        f(1.0, 0.0)
    assert b.python_calls - py0 == 0, "the matching call never takes the fallback"


@pytest.mark.parametrize("key,start,want", [
    ("store15", [1.5, 2], [1.5, 2]),          # W10: the untouched int element is never rewritten
    ("store5", [True, False], [5, False]),    # W11: the untouched bool element stays a bool
])
def test_m2_writeback_is_repr_exact(key, start, want, import_source):
    f, b = _bind(import_source, key)
    xs = list(start)
    py0, sv0 = b.python_calls, b.server_calls
    f(xs)
    assert same_repr(xs, want), f"{key}: caller's list after the call {xs!r}, CPython {want!r}"
    assert (b.python_calls - py0, b.server_calls - sv0) == (1, 0)


def test_m2_w11_fast_path_10000(import_source):
    """W11 through the fast path: 10 000 elements with ONE leading `True` (the type scan runs before
    the struct.pack fast path, so the bool is seen)."""
    f, b = _bind(import_source, "store5")
    xs = [True] + [7] * 9999
    py0 = b.python_calls
    f(xs)
    assert xs[0] == 5 and type(xs[1]) is int and len(xs) == 10000 and b.python_calls - py0 == 1
    ys = [True, False] + [7] * 9998
    f(ys)
    assert type(ys[1]) is bool, "the untouched bool element must stay a bool"


def test_m2_numpy_float64_takes_the_body(import_source):
    np = pytest.importorskip("numpy")
    f, b = _bind(import_source, "add1")
    py0 = b.python_calls
    got = f(np.float64(2.0))
    assert type(got) is np.float64 and got == 3.0 and b.python_calls - py0 == 1


@pytest.mark.parametrize("args", [(2**63,), (-(2**63) - 1,)])
def test_m2_e16_scalar_range_is_loud(args, import_source):
    f, b = _bind(import_source, "id_i")
    py0, sv0 = b.python_calls, b.server_calls
    with pytest.raises(ServerFfiError, match="outside the i64 range"):
        f(*args)
    assert (b.python_calls - py0, b.server_calls - sv0) == (0, 0), "never a fallback, never a wrap"
    assert f(2**63 - 1) == 2**63 - 1


@pytest.mark.parametrize("xs", [[2**63], [-(2**63) - 1]])
def test_m2_e16_element_range_is_loud(xs, import_source):
    f, b = _bind(import_source, "first_i")
    py0 = b.python_calls
    with pytest.raises(ServerFfiError, match="outside the i64 range"):
        f(list(xs))
    assert b.python_calls - py0 == 0
    assert f([2**63 - 1]) == 2**63 - 1


def test_m2_probe_true_and_table_is_A4():
    assert rt._exact_boundary_probe() is True
    assert rt.EXACT == {"int": int, "float": float, "bool": bool, "str": str}
    assert rt.EXACT_ELEM == {"list[int]": int, "list[float]": float, "list[bool]": bool, "list[str]": str}


# ------------------------------------------------------------------ paired negative controls
def test_nc4_scalar_guard_lever_is_red(import_source, monkeypatch):
    """NC4: `_scalar_in` monkeypatched back to the v0.2.9 coercion -> W1 is the silent wrong value."""
    f, b = _bind(import_source, "id_f")
    assert same_repr(f(2**53 + 1), 2**53 + 1)
    # the v0.2.9 `_scalar_in` coercion, inline (the frozen module that carried it is deleted, #493b Mb1a)
    def v029_scalar_in(self, t, v, w):
        if t == "float" and isinstance(v, int) and not isinstance(v, bool):
            return float(v)
        if t == "int" and isinstance(v, bool):
            return int(v)
        return v

    monkeypatch.setattr(rt._Instance, "_scalar_in", v029_scalar_in)
    got = f(2**53 + 1)
    assert got == 9007199254740992.0 and type(got) is float, "NC4 mutant must reproduce W1 (RED)"
    assert rt._exact_boundary_probe() is False, "NC45 (a): the probe sees NC4's lever"


def test_nc4b_list_gate_after_fast_path_is_red(import_source, monkeypatch):
    """NC4b: the element gate moved AFTER the struct.pack fast path -> W11 via the fast path writes
    back `[5, 0]`."""
    f, b = _bind(import_source, "store5")

    def late_gate(self, t, a, where):  # the v0.2.9 fast path first (it packs a bool as 0/1), inline
        import struct as _struct
        n = len(a)
        return _struct.pack("<ii", n, n) + _struct.pack(f"<{n}{rt._ELEM_FMT[t]}", *[int(x) if isinstance(x, bool) else x for x in a])

    monkeypatch.setattr(rt._Instance, "_pack_list", late_gate)
    xs = [True, False]
    f(xs)
    assert xs == [5, 0] and type(xs[1]) is int, "NC4b mutant must reproduce W11 (RED)"


def test_nc44_isinstance_mutant_is_red(import_source, monkeypatch):
    """NC44: `_non_exact` as `isinstance` -> the IntEnum/float-subclass witnesses convert."""
    f, b = _bind(import_source, "add1")
    assert f(F(2.0)) == 99.0

    def isinst(t, v):
        if t in rt.EXACT_ELEM:
            return not isinstance(v, list) or not all(isinstance(x, rt.EXACT_ELEM[t]) for x in v)
        return not isinstance(v, rt.EXACT[t])

    monkeypatch.setattr(rt, "_non_exact", isinst)
    assert f(F(2.0)) == 3.0, "NC44 mutant: the subclass's own __add__ is lost (RED)"
    assert rt._exact_boundary_probe() is False, "NC45 (b): the probe sees NC44's mutant"


def test_nc45_probe_drives_the_real_marshal_step(monkeypatch):
    """NC45 (c)/(d): the probe calls the REAL marshal step once per boundary case; a constant probe
    makes 0 calls."""
    calls = []
    real = rt._Instance._marshal_arg

    def spy(self, t, v, where):
        calls.append(t)
        return real(self, t, v, where)

    monkeypatch.setattr(rt._Instance, "_marshal_arg", spy)
    assert rt._exact_boundary_probe() is True
    n_cases = len(rt._probe_refused_cases(K, F)) + len(rt._PROBE_EXACT_CASES)
    assert len(calls) == n_cases, f"(d): {len(calls)} marshal calls for {n_cases} cases"
    calls.clear()
    constant = lambda: True  # noqa: E731 -- (c): a probe that never drives the marshal step
    assert constant() is True and len(calls) == 0, "(c): the spy proves a constant probe is not the real one"


def test_nc46_container_arm_and_order_are_red(import_source, monkeypatch):
    """NC46 (a): the container test dropped (element scan alone) -> a tuple packs and W1e gives the
    LIST message; (b): the `_non_exact` pass after `check_buffer_aliasing` -> the #494 arm sees a
    non-list container first."""
    f, b = _bind(import_source, "pick")
    with pytest.raises(IndexError, match="tuple index out of range"):
        f((1, 2), 5)
    real = rt._non_exact

    def elem_only(t, v):
        if t in rt.EXACT_ELEM:
            return not set(map(type, v)) <= {rt.EXACT_ELEM[t]}
        return real(t, v)

    monkeypatch.setattr(rt, "_non_exact", elem_only)
    got = _run(f, (1, 2), 5)
    assert got != ("exc", (IndexError, "tuple index out of range")), "NC46 (a) mutant must be RED"
    monkeypatch.setattr(rt, "_non_exact", real)
    order = []
    real_alias, real_marshal = rt.check_buffer_aliasing, rt._Instance._marshal_arg
    monkeypatch.setattr(rt, "check_buffer_aliasing", lambda *a, **k: (order.append("alias"), real_alias(*a, **k))[1])
    monkeypatch.setattr(rt._Instance, "_marshal_arg", lambda self, *a: (order.append("exact"), real_marshal(self, *a))[1])
    f([1, 2], 1)
    assert order.index("exact") < order.index("alias"), f"(b): the exact pass must precede #494 ({order})"


def test_nc47_one_definition_one_table():
    """NC47: ONE `_non_exact` (and table) under pythscribe/, and every caller uses it."""
    root = Path(rt.__file__).resolve().parents[1]
    defs = [p for p in root.rglob("*.py") if "def _non_exact" in p.read_text(encoding="utf-8")]
    assert defs == [Path(rt.__file__).resolve()], f"a second definition: {defs}"
    tables = [p for p in root.rglob("*.py") if "EXACT_ELEM = {" in p.read_text(encoding="utf-8")]
    assert tables == [Path(rt.__file__).resolve()], f"a second table: {tables}"


def test_nc37ac_range_arm_removed_is_red(import_source, monkeypatch):
    """NC37 (a): the scalar range check removed -> `f(2**63)` is no longer the loud ServerFfiError;
    (c): the element range check removed -> `g([2**63])` is no longer loud."""
    f, b = _bind(import_source, "id_i")

    def no_range(self, t, v, where):
        if rt._non_exact(t, v):
            raise ReprMismatch(where, t, v)
        return v

    monkeypatch.setattr(rt._Instance, "_scalar_in", no_range)
    got = _run(f, 2**63)
    assert not (got[0] == "exc" and got[1][0] is ServerFfiError and "i64 range" in got[1][1]), f"NC37 (a) RED: {got}"
    g, gb = _bind(import_source, "first_i")

    real_pack = rt._Instance._pack_list

    def no_elem_range(self, t, a, where):  # the range arm deleted: the element wraps like ToBigInt64
        return real_pack(self, t, [((x + 2**63) % 2**64) - 2**63 for x in a], where)

    monkeypatch.setattr(rt._Instance, "_pack_list", no_elem_range)
    got = _run(g, [2**63])
    assert got == ("ok", -(2**63)), f"NC37 (c) RED: the element range arm removed wraps silently ({got})"


def test_to_b6_frozen_column_is_a_constant_false(import_source):
    """#493b Mb1a TO-B6 / NC-B56 (contract gap G-B1): the `frozen` column of the `exports` row is KEPT as a
    constant `False`; a row claiming `True` is refused at construction (`AbiMismatchError(field="exports")`,
    before any call), and `ServerKernel.call` refuses an explicit caller `frozen=` that contradicts the row
    (`frozen-bit-mismatch`). No frozen arm exists to route to."""
    import json

    from _abi_helpers import rewrite_abi_section
    from pythscribe.runtime import abi as rabi

    f, b = _bind(import_source, "id_f")
    assert b.frozen is False and b.row["frozen"] is False
    data = b.artifact.wasm.read_bytes()
    rows = rabi.read_abi_section(data)["exports"]
    flipped = rewrite_abi_section(data, exports=[{**r, "frozen": True} if r["name"] == "f" else r for r in rows])
    with pytest.raises(rt.AbiMismatchError, match="the `frozen` column must be `false`") as ei:  # TO-B6 (relprep0210a: no id in the text)
        rt.ServerKernel(flipped, name="flipped")
    assert ei.value.field == "exports"
    assert json.loads(json.dumps(rows)) == rows  # the clean table constructs (below)
    rt.ServerKernel(data, name="clean")
    with pytest.raises(rt.BoundaryFinding, match="frozen-bit-mismatch"):
        b.server.call("f", ["float"], [2.5], read_back=[], return_type="float", frozen=True)
    # the ONE check: `False` is the only admitted value, for array and scalar signatures alike
    assert rt.frozen_bit_problem(["Array[float64]", "float"], False) is None
    assert rt.frozen_bit_problem(["Array[float64]", "float"], True) is not None
    assert rt.frozen_bit_problem(["float"], None) is not None


ARRAY_KERNEL = (
    "from __future__ import annotations\nfrom pythscribe import wasm\n\n@wasm\n"
    "def f(a: Array[float64, 1], s: float) -> float:\n    return a[0] * s\n"
)


def test_z4_flipped_array_kernel_scalar_takes_the_a4_guard(import_source, monkeypatch):
    """Z.4 FLIPPED by #493b Mb1a (requirements §2 "Unfreeze"; plan §3 "Flipped"): an ARRAY kernel's scalar
    param takes the SAME A4 exact-type guard as every kernel. `s = 2` (an int for a `float` param) is a repr
    mismatch -> the OD1(a) fallback (python +1, server +0; CPython's own `np.float64(6.0)`), while `s = 2.0`
    runs the kernel (server +1) with the exact value. Paired control: the v0.2.9 coercion restored on
    `_scalar_in` lets the int cross as 2.0 and the kernel runs (RED vs the guard)."""
    np = pytest.importorskip("numpy")
    from pythscribe import binding_of

    _req()
    m = import_source(ARRAY_KERNEL, "m2_array")
    b = binding_of(m.f)
    b.ensure_compiled()
    assert b.mode == "server" and b.frozen is False
    a = np.array([3.0, 1.0])
    py0, sv0 = b.python_calls, b.server_calls
    got = m.f(a, 2)
    assert got == 6.0 and isinstance(got, float) and (b.python_calls - py0, b.server_calls - sv0) == (1, 0)
    py0, sv0 = b.python_calls, b.server_calls
    got = m.f(a, 2.0)
    assert got == 6.0 and type(got) is float and (b.python_calls - py0, b.server_calls - sv0) == (0, 1)
    # the control: the v0.2.9 coercion on the scalar marshal step (the deleted frozen arm's behaviour)
    monkeypatch.setattr(rt._Instance, "_scalar_in", lambda self, t, v, w: float(v) if t == "float" else v)
    py0, sv0 = b.python_calls, b.server_calls
    m.f(a, 2)
    assert (b.python_calls - py0, b.server_calls - sv0) == (0, 1), "control: the coercion restored runs the kernel (RED)"


# ------------------------------------------------------------------------------------------------ M2 r4 B2 (A.7a S-A on OD1(a))
def _decorator_frames_per_call(fn, args, n=50) -> float:
    """A.7a B1 counter (as tests/pythscribe/operability): decorators.py Python frames entered per call."""
    import sys
    from pythscribe import decorators as dec
    target = os.path.normcase(dec.__file__)
    cnt = [0]

    def prof(frame, event, arg):
        if event == "call" and os.path.normcase(frame.f_code.co_filename) == target and not frame.f_code.co_name.startswith("<"):
            cnt[0] += 1
    sys.setprofile(prof)
    try:
        for _ in range(n):
            fn(*args)
    finally:
        sys.setprofile(None)
    return cnt[0] / n


def _od1a_window(fn, b, args):
    """One OD1(a) call under `observe_records`: (records of THIS kernel, python delta, server delta)."""
    from pythscribe import decorators as dec
    before = b.counts()
    with dec.observe_records() as recs:
        assert fn(*args) == _oracle("id_f", *args)[1]
    after = b.counts()
    mine = [r for r in recs if r["kernel"].endswith(".f")]
    return mine, after[0] - before[0], after[1] - before[1]


def test_m2_r4_b2_od1a_fallback_makes_one_record_per_entry(import_source):  # S-A SPOT on the OD1(a) arm (T13)
    # A JIT-bound `@wasm def f(a: float) -> float` called as `f(2)`: the int is not EXACTLY a float, so the
    # pip boundary raises ReprMismatch and the CPython body runs on the caller's own 2 (OD1(a)). A.7a S-A:
    # ONE record per wrapper ENTRY, its body delta summing to the counts() delta. Pre-fix (927185c2) the
    # `except ReprMismatch` arm ran `run_python` -> `_py` emitted, then `_srv`'s finally emitted again: 2
    # records, sum of body deltas 2 against a python delta of 1 (RED here).
    fn, b = _bind(import_source, "id_f")
    fn(2)  # the once-only INFO note is out of the window
    mine, dpy, dsrv = _od1a_window(fn, b, (2,))
    assert len(mine) == 1, [(r["lane"], r["python_body_delta"]) for r in mine]
    assert mine[0]["lane"] == "python-fallback" and mine[0]["python_body_delta"] == 1
    assert sum(r["python_body_delta"] for r in mine) == dpy == 1 and dsrv == 0
    # A.7a B1: the OD1(a) arm adds no Python call per call beyond main's wrapper -> _srv -> record_call
    assert _decorator_frames_per_call(fn, (2,)) <= 3


def test_m2_r4_b2_control_body_through_run_python_inside_the_span_emits_twice(import_source):  # paired control
    # The pre-fix FORM: the body runs through `run_python` inside the server span (`_py` emits, then the
    # span's finally emits again). Planted as a server whose `call` routes the body that way; the S-A
    # assertions above go RED on it (2 records, body sum 2 != python delta 1).
    fn, b = _bind(import_source, "id_f")
    fn(2)
    real = b.server

    class _BodyThroughRunPython:
        wasm_sha256 = getattr(real, "wasm_sha256", None)

        def call(self, name, types, pos, read_back=(), return_type=None, fuel=None, frozen=None):
            return type("R", (), {"value": b.run_python(*pos)})()

    b.server = _BodyThroughRunPython()
    try:
        mine, dpy, dsrv = _od1a_window(fn, b, (2,))
    finally:
        b.server = real
    assert len(mine) == 2 and all(r["lane"] == "python-fallback" and r["python_body_delta"] == 1 for r in mine)
    assert sum(r["python_body_delta"] for r in mine) == 2 != dpy == 1  # the double emit S-A forbids
