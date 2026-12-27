"""#493a — numeric-representation fidelity SPOTs (validation V1), driven through the SHIPPED pip
`@wasm` server path (compile-on-first-call -> wasmtime -> `ServerKernel.call`).

M1 (plan §2 exit): the binding-site witnesses W3–W9 and W22–W24 give CPython's TYPE and VALUE. Each
one is either REFUSED at compile time (A2/D2: a binding site never converts; the function then runs
its Python body — the fallback marker `python_calls` +1, `server_calls` +0, `binding.mode !=
"server"`, and the reason names the A2/D2 rule) or ADMITTED and exact (`server_calls` +1). Every SPOT
asserts the value under `same_repr` (type AND value, `repr` equal) against the CPython oracle — the
undecorated body run by the interpreter — and the lane it ran on (anti-masking, V1 (b)). The B.9
call-argument SPOT (a multi-function module) is in `crates/pyths_codegen_wasm/tests/wasm_test.rs`
(`cluster_a_slot_rule_covers_local_return_and_argument_slots`: the caller is refused with
`[A2 bind:Arg]`, the callee admitted).
"""
from __future__ import annotations

import pytest

from conftest import gate
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from numrepr_lanes import same_repr  # THE value judge (a float by its bits)
from pythscribe.build import BuildError, find_pyths
from pythscribe.runtime import wasmtime_available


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


# (id, source of ONE @wasm def named `f`, args, expected lane, reason substring when refused)
M1_SPOTS = [
    ("W3", "def f(a: int) -> int:\n    return a > 0\n", (5,), "refused", "[A2 bind:HostReturn]"),
    ("W4", "def f(a: float) -> bool:\n    return a\n", (2.5,), "refused", "[A2 bind:HostReturn]"),
    ("W5", "def f(a: int, c: bool) -> float:\n    return a if c else 2.5\n", (2**53 + 1, True), "refused", "[A2 Mixed]"),
    ("W6", "def f(a: int, b: float) -> float:\n    return a or b\n", (3, 2.5), "refused", "[A2 Mixed]"),
    ("W7", "def f(c: bool, b: float) -> float:\n    return c or b\n", (True, 2.5), "refused", "[A2 Mixed]"),
    ("W8", "def f(a: int) -> float:\n    xs = [2.5, a]\n    return xs[1]\n", (2**53 + 1,), "refused", "[A2 bind:ListLit]"),
    ("W9", "def f(a: int) -> float:\n    x: float = a\n    return x\n", (7,), "refused", "[A2 bind:AnnLocal]"),
    ("B.6", "def f(fs: list[float]) -> float:\n    fs[0] = 1\n    return fs[0]\n", ([1.5, 2.5],), "refused", "[A2 bind:ListElem]"),
    ("W22", "import math\ndef f(x: float) -> float:\n    return math.floor(x)\n", (2.5,), "refused", "[A2 bind:HostReturn]"),
    ("W23neg", "def f(a: bool) -> bool:\n    return -a\n", (True,), "refused", "[A2 bind:HostReturn]"),
    ("W23abs", "def f(a: bool) -> bool:\n    return abs(a)\n", (True,), "refused", "[A2 bind:HostReturn]"),
    ("W24", "def f(a: bool, b: bool) -> int:\n    return a & b\n", (True, True), "refused", "[A2 bind:HostReturn]"),
    # (M3: W22-W24 cells are lowered by A3; under a mismatched annotation they are D2 refusals, the
    # admitted-and-exact twins are in test_numeric_repr_493_m3.py)
    # admitted-and-exact controls (the refusals are not blanket): the value runs on the server lane
    ("W3ok", "def f(a: int) -> bool:\n    return a > 0\n", (5,), "server", None),
    ("W9ok", "def f(a: float) -> float:\n    x: float = a\n    return x\n", (7.5,), "server", None),
    ("boolsum", "def f(a: bool, b: bool) -> int:\n    s = a + b\n    return s\n", (True, True), "server", None),
    ("ifbool", "def f(a: int, b: int) -> bool:\n    return (a < b) if (a < 0) else (b < a)\n", (2, 1), "server", None),
]


def _module_src(src: str) -> str:
    """Decorate the def named `f` (a helper `g` stays a plain module function the kernel may call)."""
    lines = src.splitlines(keepends=True)
    out = ["from pythscribe import wasm\n"]
    for ln in lines:
        if ln.startswith("def f("):
            out.append("@wasm\n")
        out.append(ln)
    return "".join(out)


def _oracle(src: str, args):
    ns: dict = {}
    exec(compile(src, "<oracle>", "exec"), ns)  # noqa: S102 -- the CPython oracle of a test witness
    return ns["f"](*[list(a) if isinstance(a, list) else a for a in args])


@pytest.mark.parametrize("spot", M1_SPOTS, ids=[s[0] for s in M1_SPOTS])
def test_m1_binding_site_spots(spot, import_source):
    from pythscribe import binding_of

    _req()
    sid, src, args, lane, reason = spot
    m = import_source(_module_src(src), f"m1_{sid.replace('.', '_')}")
    b = binding_of(m.f)
    b.ensure_compiled()
    want = _oracle(src, args)
    py0, sv0 = b.python_calls, b.server_calls
    got = m.f(*[list(a) if isinstance(a, list) else a for a in args])
    assert same_repr(got, want), f"{sid}: pip returned {got!r}, CPython {want!r}"
    if lane == "server":
        assert b.mode == "server", f"{sid}: must run on the server lane ({b.mode}: {b.mode_reason})"
        assert (b.server_calls - sv0, b.python_calls - py0) == (1, 0), f"{sid}: lane markers"
    else:
        assert b.mode != "server", f"{sid}: must be refused at compile time, got mode {b.mode}"
        assert (b.server_calls - sv0, b.python_calls - py0) == (0, 1), f"{sid}: fallback marker"
        why = f"{b.mode_reason} {getattr(b, '_jit_reason', '')}"
        assert reason in why, f"{sid}: the refusal must name its rule {reason!r}: {why}"


def _judge_defs(src: str) -> list[str]:
    """The names of the functions called `same_repr` that a module defines (any depth)."""
    import ast

    return [n.name for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == "same_repr"]


def test_control_the_shared_value_judge_sees_the_nan_sign_and_is_the_only_one():
    """THE value judge (`numrepr_lanes.same_repr`) compares a float by its IEEE bits, inside a list too: a NaN with
    the other sign, another payload or the quiet bit cleared, and a zero with the other sign, are RED. The paired
    control: the earlier judge ("any NaN == any NaN") accepts the NaN rows, so this table tells the two apart. No other
    module of this suite defines its own copy (a planted copy is seen)."""
    from pathlib import Path
    import struct

    f = lambda q: struct.unpack("<d", struct.pack("<Q", q))[0]  # noqa: E731
    nan, neg, pay, snan = f(0x7FF8000000000000), f(0xFFF8000000000000), f(0x7FF8000000000001), f(0x7FF0000000000001)
    nan_rows = [(nan, neg), (neg, nan), (nan, pay), (nan, snan), ([1.0, nan], [1.0, neg])]
    other_rows = [(0.0, -0.0), ([0.0], [-0.0]), (1, 1.0), (True, 1), ([1.0], [1.0, 2.0])]
    for a, b in nan_rows + other_rows:
        assert not same_repr(a, b), (a, b)
    for a in (nan, neg, pay, snan, 0.0, -0.0, [neg, -0.0], 1, True):
        assert same_repr(a, a)

    def nan_blind(a, b):  # the earlier copies' rule
        if type(a) is not type(b):
            return False
        if isinstance(a, float):
            return (a != a and b != b) or (a == b and str(a)[0] == str(b)[0])
        if isinstance(a, list):
            return len(a) == len(b) and all(nan_blind(x, y) for x, y in zip(a, b))
        return a == b
    assert all(nan_blind(a, b) for a, b in nan_rows)  # the control: the NaN-blind judge passes every NaN row

    here = Path(__file__).resolve().parent
    owners = sorted(p.name for p in here.rglob("*.py") if _judge_defs(p.read_text(encoding="utf-8")))
    assert owners == ["numrepr_lanes.py"], owners
    assert _judge_defs("def same_repr(a, b):\n    return a == b\n") == ["same_repr"]  # a planted copy is seen
