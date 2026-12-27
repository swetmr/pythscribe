"""I4 / I9 on the pip engine (spec 15-10-26-lib-bigint-completion, M1.2): an Int/Int `/` whose operands are not
both exact doubles goes to channel O with the cause value `abi.rs::OVF_INT_TRUEDIV` (#520). pip has no exact
arm: the call is REFUSED with an OverflowError that names the operation, never a rounded quotient and never the
generic "i64 overflow" text (the call overflowed nothing). Exact pairs return CPython's value bit for bit.

Paired control: with the cause value unrecognised, pip falls back to the generic i64 message, which the SPOT
predicate below rejects (RED).
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from conftest import gate, gate_import

wasmtime = gate_import("wasmtime")

from pythscribe.build import find_pyths  # noqa: E402
from pythscribe.runtime import ServerKernel, wasmtime_available  # noqa: E402
from pythscribe.runtime import status as _status  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
KERNEL_SRC = "def idiv(a: int, b: int) -> float:\n    return a / b\n"
TRUEDIV_MSG = "int true division `a / b` with an operand that is not an exact double"


@pytest.fixture(scope="module")
def kernel(tmp_path_factory) -> ServerKernel:
    gate(find_pyths().is_file(), "pyths compiler is required")
    gate(wasmtime_available(), "wasmtime-py is required for the server path")
    d = tmp_path_factory.mktemp("bigint_truediv")
    src = d / "k.ps"
    src.write_text(KERNEL_SRC)
    wasm = d / "k.wasm"
    r = subprocess.run([str(find_pyths()), "compile", str(src), "--target", "wasm", "-o", str(wasm)],
                       capture_output=True, text=True)
    assert r.returncode == 0, f"pyths compile failed: {r.stderr}\n{r.stdout}"
    k = ServerKernel.from_wasm(wasm, name="k")
    assert "idiv" in k.exports, k.exports
    return k


def _outcome(kernel, a, b):
    try:
        return ("value", kernel.call("idiv", ["int", "int"], [a, b], return_type="float").value)
    except OverflowError as e:
        return ("OverflowError", str(e))


def test_ovf_int_truediv_value_is_pinned_to_abi_rs():
    text = (REPO / "crates/pyths_codegen_wasm/src/abi.rs").read_text(encoding="utf-8")
    m = re.search(r"pub const OVF_INT_TRUEDIV: i32 = (\d+);", text)
    assert m, "abi.rs lost OVF_INT_TRUEDIV"
    assert int(m.group(1)) == _status.OVF_INT_TRUEDIV
    assert _status.OVF_INT_TRUEDIV not in (0, 1, _status.OVF_LIST_REPEAT)


@pytest.mark.parametrize("a,b", [(2**53 + 1, 3), (9007199254740993, 3), (1, -(2**53) - 1), (2**63 - 1, 1),
                                 (-(2**62) - 1, 7)])
def test_pip_inexact_int_truediv_is_refused_naming_the_operation(kernel, a, b):
    kind, msg = _outcome(kernel, a, b)
    assert kind == "OverflowError", (a, b, kind, msg)
    assert TRUEDIV_MSG in msg and "i64 overflow" not in msg, msg


@pytest.mark.parametrize("a,b", [(7, 2), (1, 3), (2**53, -(2**53)), (-(2**63), 3), (2**62, -(2**60)),
                                 (2**53 - 1, 2**52 + 1)])
def test_pip_exact_int_truediv_equals_cpython(kernel, a, b):
    assert _outcome(kernel, a, b) == ("value", a / b)


def test_pip_truediv_control_message_discrimination_goes_red(kernel, monkeypatch):
    monkeypatch.setattr(_status, "OVF_INT_TRUEDIV", 99)
    kind, msg = _outcome(kernel, 2**53 + 1, 3)
    assert kind == "OverflowError"
    assert TRUEDIV_MSG not in msg and "i64 overflow" in msg, msg


# ------------------------------------------------------------------------------------------- I9 / #512
MUL_SRC = "def mul(a: int, b: int) -> int:\n    return a * b\n"


@pytest.fixture(scope="module")
def mul_kernel(tmp_path_factory) -> ServerKernel:
    gate(find_pyths().is_file(), "pyths compiler is required")
    gate(wasmtime_available(), "wasmtime-py is required for the server path")
    d = tmp_path_factory.mktemp("bigint_mul")
    src = d / "m.ps"
    src.write_text(MUL_SRC)
    wasm = d / "m.wasm"
    r = subprocess.run([str(find_pyths()), "compile", str(src), "--target", "wasm", "-o", str(wasm)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return ServerKernel.from_wasm(wasm, name="m")


def _pairs():
    import random
    rng = random.Random(20261018)  # the test's own generator (not program input)
    out = [(2**62, 2), (-(2**62), 2), (2**32, 2**31), (3_037_000_500, 3_037_000_500), (-1, -(2**63) + 1), (7, 6)]
    for _ in range(300):
        out.append((rng.randint(-(2**63), 2**63 - 1), rng.randint(-(2**40), 2**40)))
    return out


def _mul_outcome(k, a, b):
    try:
        return ("value", k.call("mul", ["int", "int"], [a, b], return_type="int").value)
    except OverflowError as e:
        return ("refused", str(e))


def test_i9_engine_result_equals_cpython_or_is_refused_never_wraps(mul_kernel):
    """I9 (#512, user 2026-10-15): the data engine's int64 domain -- the result equals CPython, or the call
    is refused (naming the overflow); never a wrapped value."""
    refused = 0
    for a, b in _pairs():
        kind, v = _mul_outcome(mul_kernel, a, b)
        if kind == "value":
            assert v == a * b, (a, b, v)
        else:
            refused += 1
            assert "i64 overflow" in v and not (-(2**63) <= a * b < 2**63), (a, b, v)
    assert refused > 0, "the generator must reach the overflow arm"


def test_i9_control_status_drop_returns_a_wrapped_value(mul_kernel, monkeypatch):
    """Paired control: the settle step that reads the overflow status dropped (fault `status_drop`) returns
    the wrapped i64 -- a value that is NOT CPython's -- so the property above goes RED."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "status_drop")
    kind, v = _mul_outcome(mul_kernel, 2**62, 2)
    assert kind == "value" and v != 2**63, (kind, v)
