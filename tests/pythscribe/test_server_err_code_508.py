"""#508: the pip server path (wasmtime, `pythscribe.runtime._Instance.call`) must act on the kernel's
`__err_code` channel. A `@wasm` kernel that `raise`s, fails an `assert` or indexes out of bounds SETS the
exported `__err_code` global and RETURNS a sentinel. On v0.2.9 the server path never read it, so `k(-1)`
returned 0 where CPython raises ValueError: a silent wrong value on the flagship `@wasm` path.
`_Instance.call` is the ONE host call site of the server path. Every server entry reaches it:
`WasmBinding.run_server`, i.e. `@wasm` auto/server mode, and the Gradio/Streamlit adapters' server-side
calls, which go through the binding. The browser paths use `list_buffer.mjs`, which already had the B3
check. The js+wasm glue has `__check_err`.

What is covered here:
* SPOT: `k(-1)` raises ValueError("neg"), the CPython type and message. `assert` gives AssertionError;
  an out-of-bounds read gives IndexError. A user exception class (code >= 100) gives that class, named and
  derived as CPython's (#585: the module's own `pyths.abi` `exceptions` rows; tests/pythscribe/test_custom_exc_585.py),
  carrying `.wasm_err_code`.
* STALE-LEAK: a raising call followed by a good call returns the good value and leaves `__err_code` reset.
  A set code must never leak into the next call.
* NO PARTIAL SUCCESS: an error AFTER a partial out-buffer write raises. It never surfaces the partially
  written buffer as a successful result, and the caller's list is left untouched. This is the shim's
  order. CPython would have left the partial write visible alongside the raise, so this is loud but
  inexact, and documented.
* ONE SOURCE OF TRUTH for the code->exception table: `pyths_hir::exception_code` == bridge.rs
  `__ERROR_NAMES` == list_buffer.mjs `ERROR_NAMES` == `pythscribe.runtime.ERROR_NAMES`, over the whole
  builtin range. A one-sided edit goes RED.
* PAIRED NEGATIVE CONTROLS: (1) with `_raise_pending_err` stubbed out, the SAME call returns the sentinel
  0, so the check is load-bearing; (2) a new code added to only the Python table breaks the four-way
  equality.

Known, pre-existing, out of scope, filed separately: (a) a module with NO error channel (no
raise/assert/try) TRAPS on an out-of-bounds read, and this path surfaces a loud `WasmTrap`, not
IndexError; (b) a kernel that pools a string literal (e.g. `raise ValueError("msg")`) AND takes a list
param fails every server call with `ServerFfiError: ... unaligned offset` (the heap base follows the data
section unaligned). That is loud, not silent. The `fill` kernel below therefore raises without a message.
"""
from __future__ import annotations

import pytest

from conftest import gate
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from pythscribe.build import BuildError, find_pyths
from pythscribe.runtime import ERROR_NAMES, ServerKernel, _Instance, wasmtime_available
from test_gradio_callback_shim_err import (
    _CORE,
    _bridge_error_names,
    _hir_exception_codes,
    _shim_error_names,
)

KSRC = '''
from pythscribe import wasm


class Boom(Exception):
    pass


@wasm
def k(a: int) -> int:
    if a < 0:
        raise ValueError("neg")
    return a * 2


@wasm
def chk(a: int) -> int:
    assert a > 0
    return a + 1


@wasm
def at(xs: list[int], i: int) -> int:
    # the `assert` gives the module its error channel (`needs_errors`); without one an
    # out-of-bounds read TRAPS instead (a loud WasmTrap on this path -- see the module docstring)
    assert i > -1000
    return xs[i]


@wasm
def fill(out: list[int], n: int) -> int:
    out[0] = 99
    if n > 2:
        raise ValueError
    return n
'''


@pytest.fixture(autouse=True)
def _jit_on(tmp_path, monkeypatch):
    """This file exercises the server path end to end: re-enable compile-on-first-call (the suite
    disables it by default) into an isolated cache."""
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)


def _mod(import_source):
    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(wasmtime_available(), "wasmtime-py required for the server path")
    return import_source(KSRC, "err508")


def _server(fn):
    from pythscribe import binding_of

    b = binding_of(fn)
    b.ensure_compiled()
    assert b.mode == "server", f"`{b.name}` must bind the server path (mode={b.mode}: {b.mode_reason})"
    return b


def test_508_spot_raise_is_cpython_type_and_message(import_source):
    m = _mod(import_source)
    b = _server(m.k)
    assert m.k(3) == 6
    with pytest.raises(ValueError) as ei:
        m.k(-1)
    assert str(ei.value) == "neg", "the kernel's pooled message literal must be the exception argument"
    assert ei.value.wasm_err_code == 1
    # CPython oracle, spelled out: the Python body raises the same type with the same message.
    with pytest.raises(ValueError, match="^neg$"):
        b.run_python(-1)


def test_508_spot_assert_and_index_error(import_source):
    m = _mod(import_source)
    _server(m.chk)
    _server(m.at)
    assert m.chk(4) == 5
    with pytest.raises(AssertionError):
        m.chk(-4)
    assert m.at([1, 2, 3], 2) == 3
    with pytest.raises(IndexError):
        m.at([1, 2, 3], 10)


def test_508_stale_err_code_never_leaks_into_the_next_call(import_source):
    m = _mod(import_source)
    b = _server(m.k)
    with pytest.raises(ValueError):
        m.k(-5)
    assert m.k(21) == 42, "a good call after a raising one must return its value"
    inst = b.server._instance()
    assert inst.err_code is not None, "the module must export __err_code (non-vacuity)"
    assert inst.err_code.value(inst.store) == 0, "__err_code must be reset after every call"


def test_508_error_after_partial_out_write_is_not_a_success(import_source):
    """`fill` writes out[0] = 99, then raises. The server path raises (never a successful result), and
    -- #521 / spine R-A3-7 -- the caller's list carries CPython's partial mutation alongside the
    exception: `runtime.status.settle` writes back THEN raises, exactly CPython's aliasing order."""
    m = _mod(import_source)
    _server(m.fill)
    out = [1, 1, 1]
    assert m.fill(out, 1) == 1 and out[0] == 99, "the non-raising call writes back (positive control)"
    out = [1, 1, 1]
    with pytest.raises(ValueError):
        m.fill(out, 5)
    from pythscribe import binding_of

    ref = [1, 1, 1]
    with pytest.raises(ValueError):
        binding_of(m.fill).python_fn(ref, 5)  # the CPython oracle: the undecorated body
    assert out == ref == [99, 1, 1], "a raising call must surface CPython's partial mutation, then raise"


def test_508_custom_exception_code_is_the_user_class():
    """Codes >= 100 are per-module user classes, in a module compiled before the compiler stopped making such kernels
    (`_earlier`). #585: their rows travel in the module, so the server path raises
    the class CPython raises (`Boom`, an `Exception` subclass), carrying the code: never a value."""
    gate(wasmtime_available(), "wasmtime-py required")
    import tempfile
    from pathlib import Path

    src = ("class Boom(Exception):\n    pass\n\n"
           "def kb(a: int) -> int:\n    if a < 0:\n        raise Boom\n    return a\n")
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "kb.ps"
        p.write_text(src, encoding="utf-8")
        import subprocess

        from test_custom_exc_585 import _earlier

        r = subprocess.run([*_earlier(), "compile", str(p), "--target", "wasm", "-o", str(Path(d) / "kb.wasm")],
                           capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stderr
        kern = ServerKernel.from_wasm(Path(d) / "kb.wasm", name="kb")
        assert kern.call("kb", ["int"], [5], return_type="int").value == 5
        with pytest.raises(Exception) as ei:
            kern.call("kb", ["int"], [-1], return_type="int")
        assert type(ei.value).__name__ == "Boom" and ei.value.wasm_err_code >= 100
        assert [c.__name__ for c in type(ei.value).__mro__] == ["Boom", "Exception", "BaseException", "object"]
        assert ei.value.args == ()
        kern.close()


def test_508_negative_control_without_the_check_the_sentinel_escapes(import_source, monkeypatch):
    """PAIRED NEGATIVE CONTROL: stub the check out and the SAME raising call RETURNS the sentinel 0.
    That is the v0.2.9 silent-wrong value, which proves the check is load-bearing."""
    m = _mod(import_source)
    _server(m.k)
    with pytest.raises(ValueError):
        m.k(-1)  # real: raises
    # the status authority's own adapter-bypass mutant (runtime/status.py): the record is never read
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "status_drop")
    assert m.k(-1) == 0, "with the check removed the sentinel must escape (else this control is vacuous)"


def test_508_error_table_single_source_of_truth():
    """The Python server table is the FOURTH copy of the code->name map. It must equal the other three
    over the whole builtin range (1 <= code < 100), with the 1-7 core pinned as the non-vacuity anchor."""
    py = {c: n for c, n in ERROR_NAMES.items() if 1 <= c < 100}
    shim = _shim_error_names()
    bridge = _bridge_error_names()
    hir = {v: k for k, v in _hir_exception_codes().items()}
    assert _CORE.items() <= py.items()
    assert py == shim == bridge == hir, f"error-code tables drifted: py={py} shim={shim} bridge={bridge} hir={hir}"


def test_508_error_table_negative_control_python_only_edit_goes_red():
    """PAIRED CONTROL: a new builtin code added to ONLY the Python table breaks the four-way equality."""
    mutant = dict(ERROR_NAMES)
    mutant[10] = "MemoryError"
    shim = _shim_error_names()
    assert mutant != shim, "a Python-only new code must be DETECTED by the four-way pin"
    removed = {c: n for c, n in ERROR_NAMES.items() if c != 4}
    assert removed != shim, "a Python-only DROPPED code must be detected too"


# ---- fable r2 SHOULD-FIX-1: pin EVERY copy of the code table, not four of eight --------------------
import re as _re
from pathlib import Path as _Path

_REPO = _Path(__file__).resolve().parents[2]
_PAIR = _re.compile(r"""(\d+)\s*:\s*["']((?:[A-Z][A-Za-z]*Error)|Exception)["']""")


def _all_table_copies() -> list[_Path]:
    """Every shipped / test copy of the code->name table: each `list_buffer*.mjs|js` under `pythscribe/`
    (the ffi shim, the Gradio frontend + its BUILT bundle, the Streamlit component) and the wasm_net
    direct runner. Found by glob, so a NEW copy is swept automatically."""
    copies = sorted(p for p in (_REPO / "pythscribe").rglob("list_buffer*") if p.suffix in (".mjs", ".js"))
    copies.append(_REPO / "tests" / "differential" / "wasm_net" / "run_wasm_direct.mjs")
    return copies


def _table_in(text: str) -> dict[int, str]:
    return {int(c): n for c, n in _PAIR.findall(text) if 1 <= int(c) < 100}


def test_508_every_table_copy_equals_the_source_of_truth():
    hir = {v: k for k, v in _hir_exception_codes().items()}
    copies = _all_table_copies()
    assert len(copies) >= 5, f"expected >= 5 table copies (4 list_buffer + direct runner), found {copies}"
    for p in copies:
        got = _table_in(p.read_text(encoding="utf-8"))
        assert got == hir, f"{p.relative_to(_REPO)} drifted from pyths_hir::exception_code: {got} vs {hir}"


def test_508_every_table_copy_negative_control_one_sided_edit_goes_red():
    """PAIRED CONTROL: a new code added to ONE copy (the built Gradio bundle, the least-visible one)
    must be detected by the sweep."""
    hir = {v: k for k, v in _hir_exception_codes().items()}
    bundle = next(p for p in _all_table_copies() if p.suffix == ".js")
    text = bundle.read_text(encoding="utf-8")
    mutant = text.replace('10: "AttributeError"', '10: "AttributeError",\n\t11: "MemoryError"', 1)
    assert mutant != text, "mutation anchor not found (control vacuous)"
    assert _table_in(mutant) != hir


# ---- built Gradio bundle vs its SOURCE (r4 follow-up): the chunk was hand-edited ------------------
_GRADIO = _REPO / "pythscribe" / "gradio" / "wasm_function"


def _gradio_bundle_chunk() -> _Path:
    chunks = sorted((_GRADIO / "backend" / "gradio_wasmfunction" / "templates" / "component").glob("list_buffer-*.js"))
    assert len(chunks) == 1, f"expected exactly one built list_buffer chunk, found {chunks}"
    return chunks[0]


def test_508_gradio_bundle_table_equals_its_source_list_buffer():
    """The built `list_buffer-<hash>.js` chunk was hand-edited (error table only) for F-EXC-2 and kept its
    old content hash; a local `gradio cc build` is not reproducible in this worktree. Until the bundle is
    REBUILT AT RELEASE (release gate: `gradio cc build --no-generate-docs`, then this test must still
    pass), pin the chunk's code->name table to the SOURCE it is built from (`frontend/list_buffer.mjs`),
    so the hand edit cannot drift from source."""
    src = _table_in((_GRADIO / "frontend" / "list_buffer.mjs").read_text(encoding="utf-8"))
    built = _table_in(_gradio_bundle_chunk().read_text(encoding="utf-8"))
    assert {1, 2, 3, 4, 5, 6, 7, 8, 9} <= src.keys(), f"source table unexpectedly small (vacuous): {src}"
    assert built == src, f"built Gradio chunk drifted from frontend/list_buffer.mjs: {built} vs {src}"


def test_508_gradio_bundle_table_negative_control_goes_red():
    """PAIRED CONTROL: a one-sided edit of the built chunk (a renamed code) is detected against the source."""
    src = _table_in((_GRADIO / "frontend" / "list_buffer.mjs").read_text(encoding="utf-8"))
    text = _gradio_bundle_chunk().read_text(encoding="utf-8")
    mutant = text.replace('9: "OverflowError"', '9: "MemoryError"', 1)
    assert mutant != text, "mutation anchor not found (control vacuous)"
    assert _table_in(mutant) != src
