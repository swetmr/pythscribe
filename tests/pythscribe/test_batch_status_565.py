"""#565 x #585: the engine batch lane's status decode (`status.read_batch_status`) on its own, without a kernel.

The differential sweep reaches the batch lane through the engine worker, whose CPython rerun supplies the exception
(the message authority on the pip lane), so the sweep never observes the decode's own two inputs to that rerun / its
no-rerun fallback. These pin them (sweep5 #565 mutants `py-batch-*`):
- a generated code (32..99) is decoded to its CPython CLASS before the rerun is asked (`code_class`, the one decode);
- without a rerun, a generated code raises CPython's class AND args from the table (`code_exception`);
- without a rerun, a custom code (>= 100) raises the module's class with the kernel's pooled message.
"""
from __future__ import annotations

import os
import struct

import pytest

from pythscribe.runtime import abi as _abi
from pythscribe.runtime import status as S

ZERO_DIV = 32  # `verification/message-table.json` generated_raises: int floor division by zero
assert S.GENERATED_RAISES[ZERO_DIV] == ("ZeroDivisionError", ("division by zero",))

ROWS = [{"code": 101, "name": "Boom", "mro": ["Boom", "ValueError", "Exception", "BaseException", "object"]}]


def _record(code: int) -> bytes:
    return struct.pack("<IIIII", S.ST_RAISED, 0, code, 0, 0) + bytes(76)


def _decode(code: int, *, rerun=None, kernel_message=None, rows=None) -> BaseException:
    exceptions = S.CustomExceptions(_abi.exceptions_rows({"exceptions": rows})) if rows else S.NO_CUSTOM_EXCEPTIONS
    with pytest.raises(BaseException) as ei:
        S.read_batch_status("k", S.ST_RAISED, _record(code), None, 0, rerun=rerun, kernel_message=kernel_message,
                            exceptions=exceptions)
    return ei.value


def test_565_batch_generated_code_without_rerun_carries_cpythons_args():
    e = _decode(ZERO_DIV)
    assert type(e) is ZeroDivisionError and e.args == ("division by zero",)
    assert e.wasm_err_code == ZERO_DIV


def test_565_batch_generated_code_asks_the_rerun_for_its_cpython_class():
    asked = []

    def rerun(row, etype):
        asked.append((row, etype))
        return etype("division by zero")

    e = _decode(ZERO_DIV, rerun=rerun)
    assert asked == [(0, ZeroDivisionError)]
    assert type(e) is ZeroDivisionError and e.wasm_err_code == ZERO_DIV


def test_565_batch_custom_code_without_rerun_keeps_the_pooled_message():
    e = _decode(101, kernel_message="bad row", rows=ROWS)
    assert type(e).__name__ == "Boom" and isinstance(e, ValueError)
    assert e.args == ("bad row",)
    e = _decode(101, rows=ROWS)
    assert type(e).__name__ == "Boom" and e.args == ()


def test_565_batch_class_code_keeps_the_user_message():
    e = _decode(2, kernel_message="m")
    assert type(e) is TypeError and e.args == ("m",)
    e = _decode(2)
    assert type(e) is TypeError and e.args == ()


def test_565_errno_entry_follows_the_hosts_strerror(monkeypatch):
    """#565 round 4: an errno entry (code 43, `float_pow` overflow) carries `(errno, strerror(errno))` from the HOST's C
    library, as `PyErr_SetFromErrno` does: the table's glibc text is not authoritative. Simulated macOS / Windows
    `strerror`: the args follow it (mutant `py-code-exc-errno-raw`, which is invisible on a glibc host)."""
    from pythscribe.runtime import status as S

    assert S.code_exception(43, None).args == (34, os.strerror(34))
    monkeypatch.setattr(S.os, "strerror", lambda n: "Result too large" if n == 34 else f"errno {n}")
    exc = S.code_exception(43, None)
    assert type(exc) is OverflowError and exc.args == (34, "Result too large"), exc.args
    assert str(exc) == "(34, 'Result too large')"


ARRAY_2D_SRC = ("def f(a: Array[int32, 2], i: int, j: int) -> int:\n    return a[i, j]\n\n\n"
                "def h(a: Array[int32, 2], i: int, j: int) -> int:\n    return a[i][j]\n\n\n"
                "def s(a: Array[int32, 2], i: int, j: int) -> int:\n    a[i][j] += 1\n    return 0\n\n\n"
                "def g(a: int) -> int:\n    assert a > 0\n    return a\n")


def _np_aug(a, i, j):
    a[i][j] += 1


# (kernel, i, j): `f` the tuple form `a[i, j]`; `h` / `s` the NESTED form, whose row check raises before `j` (#611)
ARRAY_2D_ROWS = [("f", 2, 0), ("f", 0, 3), ("f", -3, 0), ("h", 2, 0), ("h", -3, 1), ("h", 0, 3), ("s", 2, 0),
                 ("s", 0, 3)]


@pytest.mark.parametrize("fn,i,j", ARRAY_2D_ROWS)
def test_565_array_2d_load_oob_is_the_array_index_site(tmp_path, fn, i, j):
    """A 2-D `Array` load / augmented store out of bounds raises the ARRAY index site (code 63, NumPy's `check_and_adjust_index`), never
    the list site (35) or another one (round-4 mutants `rs-2d-load-site-*`, `rs-axis0-site-*`; the differential rows carry no `Array`
    lane, so the site's identity is pinned here on the server lane)."""
    import subprocess

    np = pytest.importorskip("numpy")
    from pythscribe.build import find_pyths
    from pythscribe.runtime import ServerKernel, wasmtime_available

    if not wasmtime_available():
        pytest.skip("wasmtime-py is required for the server path")
    src = tmp_path / "k.ps"
    src.write_text(ARRAY_2D_SRC, encoding="utf-8")
    wasm = tmp_path / "k.wasm"
    r = subprocess.run([str(find_pyths()), "compile", str(src), "--target", "wasm", "-o", str(wasm)],
                       capture_output=True, text=True)
    assert r.returncode == 0 and wasm.is_file(), r.stderr
    k = ServerKernel.from_wasm(wasm, name="k")
    a = np.arange(6, dtype=np.int32).reshape(2, 3)
    ptypes = ["Array[int32, 2]", "int", "int"]
    assert k.call(fn, ptypes, [a, 1, 2], return_type="int").value == (0 if fn == "s" else 5)
    with pytest.raises(IndexError) as ei:
        k.call(fn, ptypes, [a, i, j], return_type="int")
    assert ei.value.wasm_err_code == 63 and S.GENERATED_RAISES[63][0] == "IndexError", (ei.value, ei.value.args)
    with pytest.raises(IndexError):  # CPython + NumPy raise the same class
        {"f": lambda: a[i, j], "h": lambda: a[i][j], "s": lambda: _np_aug(a, i, j)}[fn]()
    k.close()
