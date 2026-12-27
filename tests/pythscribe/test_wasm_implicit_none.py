"""Implicit-None exits on the scalar `@wasm` path, end to end on the SHIPPED paths, with `py -3.14` as the oracle.

The bug (already on main 709f35a3): a `-> int` / `-> float` / `-> bool` function with a path that reaches the end
of its body was WASM-admitted, and the emitter's end-of-body zero sentinel surfaced as the value. So
`g(-1)` returned 0 (0.0, False) where CPython returns None: a silent wrong value on the admitted surface.

The root fix is ONE compile-time decision (`pyths_hir::check_implicit_none_exit`, called by admission): a scalar
function with an implicit-None exit (fall-off, an `if` without `else`, a loop that exits normally, a `try`
handler that completes, a bare `return`, `return None`) is REFUSED, with a reason naming the path. The scalar ABI
has no presence bit, and an Optional return is not admitted, so refusing is the only decision. Then:

* pip `@wasm` (compile-on-first-call): the decorator falls back to the Python body, LOUDLY (`not-compilable`,
  the reason names the function and the path). Its value is CPython's.
* `--target js+wasm` (auto-routing): the function routes to JS, whose value equals CPython (it was RED on main).
* `--target js` and `pyths run`: the twins of the same functions equal CPython (they always did).

PRECISION: the always-returning shapes stay WASM-admitted (`mode == "server"`) and equal CPython.
MUTANT (the paired negative control): the `implicit_none_zero_default` test fault (a `test-faults` `pyths`)
turns the refusal off, and the decorator SPOT goes RED (the zero sentinel comes back).
In-crate twin: `crates/pyths_codegen_wasm/tests/wasm_implicit_none.rs`.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import REPO, gate, gate_node, oracle_314
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from pythscribe import binding_of
from pythscribe.build import BuildError, find_pyths
from pythscribe.runtime import wasmtime_available

RUNTIME_DIR = REPO / "runtime"

# name -> (definition, call arguments). Each implicit-None shape has an argument on its None path and one on
# its value path.
NONE_SHAPES = {
    "fall_if": ("def fall_if(x: int) -> int:\n    if x > 0:\n        return 1\n", [-1, 3]),
    "fall_if_float": ("def fall_if_float(x: float) -> float:\n    if x > 0.0:\n        return 1.5\n", [-1.0, 2.0]),
    "fall_if_bool": ("def fall_if_bool(x: int) -> bool:\n    if x > 0:\n        return True\n", [-1, 3]),
    "fall_elif": ("def fall_elif(x: int) -> int:\n    if x > 0:\n        return 1\n    elif x < -5:\n        return 2\n",
                  [-1, -9, 4]),
    "fall_plain": ("def fall_plain(x: int) -> int:\n    y = x * 2\n", [3]),
    "fall_while": ("def fall_while(x: int) -> int:\n    i = 0\n    while i < x:\n        if i == 5:\n            return i\n"
                   "        i += 1\n", [2, 9]),
    "fall_while_true_break": ("def fall_while_true_break(x: int) -> int:\n    while True:\n        x += 1\n"
                              "        if x > 10:\n            break\n", [1]),
    "fall_for": ("def fall_for(x: int) -> int:\n    for i in range(x):\n        if i == 7:\n            return i\n", [3, 9]),
    "fall_for_else": ("def fall_for_else(x: int) -> int:\n    for i in range(x):\n        if i == 7:\n            return i\n"
                      "    else:\n        x = 0\n", [3, 9]),
    "fall_try": ("def fall_try(x: int) -> int:\n    try:\n        if x < 0:\n            raise ValueError\n        return x\n"
                 "    except ValueError:\n        pass\n", [-1, 5]),
    "bare_return": ("def bare_return(x: int) -> int:\n    if x > 0:\n        return 2\n    return\n", [-1, 1]),
    "return_none": ("def return_none(x: int) -> int:\n    if x > 0:\n        return 2\n    return None\n", [-1, 1]),
    "try_finally": ("def try_finally(x: int) -> int:\n    try:\n        if x > 0:\n            return x\n    finally:\n"
                    "        x = 0\n", [-1, 1]),
    "match_no_wildcard": ("def match_no_wildcard(x: int) -> int:\n    match x:\n        case 1:\n            return 10\n",
                          [2, 1]),
}

# Every reachable exit is `return <value>` or `raise`: these stay WASM-admitted.
VALUE_SHAPES = {
    "ret_if_else": ("def ret_if_else(x: int) -> int:\n    if x > 0:\n        return 1\n    else:\n        return 2\n", [-1, 3]),
    "ret_after_if": ("def ret_after_if(x: int) -> int:\n    if x > 0:\n        return 1\n    return 2\n", [-1, 3]),
    "ret_while_true": ("def ret_while_true(x: int) -> int:\n    while True:\n        if x > 3:\n            return x\n"
                       "        x += 1\n", [1, 7]),
    "ret_after_loop": ("def ret_after_loop(x: int) -> int:\n    s = 0\n    for i in range(x):\n        s += i\n    return s\n", [5]),
    "ret_for_else": ("def ret_for_else(x: int) -> int:\n    for i in range(x):\n        if i == 2:\n            return i\n"
                     "    else:\n        return -1\n", [1, 4]),
    "ret_try_both": ("def ret_try_both(x: int) -> int:\n    try:\n        if x < 0:\n            raise ValueError\n"
                     "        return x\n    except ValueError:\n        return -7\n", [-1, 5]),
    "ret_or_raise": ("def ret_or_raise(x: int) -> float:\n    if x < 0:\n        raise ValueError\n    return x * 0.5\n", [4]),
    "ret_bool": ("def ret_bool(x: int) -> bool:\n    if x > 0:\n        return True\n    return False\n", [-1, 3]),
}

# The only shapes that EVER reached WASM before the fix (the try/finally / match / `return None` shapes were
# refused for other reasons): these are RED on main and RED under the mutant.
WAS_ADMITTED = ["fall_if", "fall_if_float", "fall_if_bool", "fall_elif", "fall_plain", "fall_while",
                "fall_while_true_break", "fall_for", "fall_for_else", "fall_try"]


def _module(shapes: dict) -> str:
    return "\n\n".join(src for src, _ in shapes.values()) + "\n"


def _calls(shapes: dict) -> list[tuple[str, object]]:
    return [(name, a) for name, (_, args) in shapes.items() for a in args]


def _print_tail(shapes: dict) -> str:
    """One `print` per call: the CPython / `pyths run` / node driver."""
    return "".join(f"print({name}({a!r}))\n" for name, a in _calls(shapes))


def _py314(code: str, cwd: Path) -> str:
    p = cwd / "oracle_driver.py"
    p.write_text(code, encoding="utf-8")
    r = subprocess.run([*oracle_314(), str(p)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return r.stdout


@pytest.fixture(scope="module")
def oracle(tmp_path_factory) -> dict:
    """{(name, arg): repr(value)} under `py -3.14`, for every shape."""
    d = tmp_path_factory.mktemp("implret_oracle")
    shapes = {**NONE_SHAPES, **VALUE_SHAPES}
    drv = _module(shapes) + "import json\nout = []\n" + "".join(
        f"out.append([{name!r}, {a!r}, repr({name}({a!r}))])\n" for name, a in _calls(shapes)) + "print(json.dumps(out))\n"
    rows = json.loads(_py314(drv, d))
    o = {(n, a): v for n, a, v in rows}
    # the oracle itself: every NONE shape returns None on its first argument
    for name, (_, args) in NONE_SHAPES.items():
        assert o[(name, args[0])] == "None", (name, o[(name, args[0])])
    return o


def _require_toolchain():
    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(wasmtime_available(), "wasmtime-py is required for the server path")


@pytest.fixture
def jit(tmp_path, monkeypatch):
    """Compile-on-first-call ON (the user default; the suite turns it off), in a private cache."""
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)


def _decorated(shapes: dict) -> str:
    return "from pythscribe import wasm\n\n" + "\n\n".join("@wasm\n" + src for src, _ in shapes.values()) + "\n"


# ------------------------------------------------------------------------------- pip @wasm (the shipped path)
def test_spot_implicit_none_equals_cpython_through_pip_wasm(jit, import_source, oracle):
    """SPOT: every implicit-None shape returns CPython's value (None on its None path) through the pip `@wasm`
    decorator. Each is REFUSED at compile time and falls back LOUDLY: `not-compilable`, with the reason naming the
    function and the path. RED on main for the WAS_ADMITTED shapes (0 / 0.0 / False)."""
    _require_toolchain()
    mod = import_source(_decorated(NONE_SHAPES), "implret_none")
    for name, a in _calls(NONE_SHAPES):
        got = getattr(mod, name)(a)
        assert repr(got) == oracle[(name, a)], f"{name}({a!r}): pip @wasm {got!r} != CPython {oracle[(name, a)]}"
    for name in NONE_SHAPES:
        b = binding_of(getattr(mod, name))
        assert b.mode == "fallback" and b.server_calls == 0, f"{name}: must not run as WASM (mode={b.mode})"
        assert b.fallback_reason == "not-compilable", (name, b.fallback_reason)
    for name in WAS_ADMITTED:
        reason = binding_of(getattr(mod, name))._jit_reason
        assert f"function `{name}`" in reason and "can return None" in reason and "has no None" in reason, (name, reason)


def test_precision_always_returning_shapes_stay_wasm(jit, import_source, oracle):
    """PRECISION: every always-returning shape stays on the WASM server path and equals CPython."""
    _require_toolchain()
    mod = import_source(_decorated(VALUE_SHAPES), "implret_value")
    for name, a in _calls(VALUE_SHAPES):
        got = getattr(mod, name)(a)
        assert repr(got) == oracle[(name, a)], f"{name}({a!r}): WASM {got!r} != CPython {oracle[(name, a)]}"
    for name in VALUE_SHAPES:
        b = binding_of(getattr(mod, name))
        assert b.mode == "server" and b.server_calls >= 1, f"{name}: must stay WASM (mode={b.mode}, {b._jit_reason})"


def _tf_pyths() -> Path:
    cand = os.environ.get("PYTHSCRIBE_PYTHS_TEST_FAULTS") or str(
        REPO / "target" / "test-faults" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))
    gate(Path(cand).is_file(), f"the test-faults pyths is a REQUIRED oracle for the RED control: {cand}")
    return Path(cand)


@pytest.mark.parametrize("fault", [None, "implicit_none_zero_default"])
def test_mutant_zero_default_turns_the_spot_red(jit, import_source, oracle, monkeypatch, fault):
    """PAIRED NEGATIVE CONTROL. The SAME decorator SPOT, compiled by the `test-faults` pyths. With the
    `implicit_none_zero_default` fault (the refusal off, the zero sentinel back) every WAS_ADMITTED shape runs
    as WASM and returns the zero where CPython returns None: RED. Without the fault, the same binary is GREEN,
    so the fault (not the binary) is what goes RED."""
    tf = _tf_pyths()
    gate(wasmtime_available(), "wasmtime-py is required for the server path")
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(tf))
    import pythscribe.build as build

    real = subprocess.run

    def run(cmd, *a, **k):
        if fault and len(cmd) > 1 and cmd[1] == "compile":
            cmd = [cmd[0], "--test-fault", fault, *cmd[1:]]
        return real(cmd, *a, **k)

    monkeypatch.setattr(build.subprocess, "run", run)
    shapes = {n: NONE_SHAPES[n] for n in WAS_ADMITTED}
    mod = import_source(_decorated(shapes), "implret_mut")
    wrong = []
    for name in WAS_ADMITTED:
        a = shapes[name][1][0]
        got = getattr(mod, name)(a)
        if repr(got) != oracle[(name, a)]:
            wrong.append((name, got))
    if fault is None:
        assert wrong == [], f"the test-faults binary WITHOUT the fault must be GREEN: {wrong}"
    else:
        assert len(wrong) == len(WAS_ADMITTED), f"the mutant must be RED on every was-admitted shape: {wrong}"
        assert all(v in (0, 0.0, False) and v is not None for _, v in wrong), wrong
        assert all(binding_of(getattr(mod, n)).mode == "server" for n in WAS_ADMITTED)


# ------------------------------------------------------------------------------- the JS lane and `pyths run`
@pytest.fixture(scope="module")
def node_dir(tmp_path_factory) -> Path:
    gate_node()
    w = tmp_path_factory.mktemp("implret_node")
    shutil.copytree(RUNTIME_DIR, w / "node_modules" / "pyths-runtime")
    return w


def _expected_stdout(oracle: dict, shapes: dict) -> str:
    # `print(v)` prints `str(v)`; for None / int / float / bool, str == repr.
    return "".join(f"{oracle[(n, a)]}\n" for n, a in _calls(shapes))


@pytest.mark.parametrize("target", ["js+wasm", "js"])
def test_twin_lanes_equal_cpython(node_dir, oracle, target):
    """The auto-routing lane (`--target js+wasm`: RED on main, the WASM half returned 0) and the pure-JS lane
    (`--target js`) print exactly what `py -3.14` prints for every shape."""
    try:
        pyths = find_pyths()
    except BuildError as e:
        gate(False, str(e))
        raise
    shapes = {**NONE_SHAPES, **VALUE_SHAPES}
    stem = "lane_" + target.replace("+", "_")
    src = node_dir / f"{stem}.ps"
    src.write_text(_module(shapes) + _print_tail(shapes), encoding="utf-8")
    out = node_dir / f"{stem}.mjs"
    r = subprocess.run([str(pyths), "compile", str(src), "--target", target, "-o", str(out), "--no-dts"],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-800:]
    if target == "js+wasm":
        # the always-returning shapes still reach the WASM half of the auto-routed module
        assert (node_dir / f"{stem}.wasm").is_file(), "the js+wasm lane must still emit a WASM module"
    p = subprocess.run([shutil.which("node"), str(out)], capture_output=True, text=True, cwd=str(node_dir), timeout=120)
    assert p.returncode == 0, p.stderr[-800:]
    assert p.stdout.replace("\r\n", "\n") == _expected_stdout(oracle, shapes)


def test_twin_pyths_run_equals_cpython(node_dir, oracle):
    """`pyths run` on the same functions prints exactly what `py -3.14` prints."""
    try:
        pyths = find_pyths()
    except BuildError as e:
        gate(False, str(e))
        raise
    shapes = {**NONE_SHAPES, **VALUE_SHAPES}
    src = node_dir / "run_twin.ps"
    src.write_text(_module(shapes) + _print_tail(shapes), encoding="utf-8")
    p = subprocess.run([str(pyths), "run", str(src)], capture_output=True, text=True, cwd=str(node_dir), timeout=180)
    assert p.returncode == 0, p.stderr[-800:]
    assert p.stdout.replace("\r\n", "\n") == _expected_stdout(oracle, shapes)
