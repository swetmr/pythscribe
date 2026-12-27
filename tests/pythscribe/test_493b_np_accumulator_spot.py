"""#493b Mb1a, user decision 2026-10-30 (`plan/v0.2.10_plan.md` §9, item 3): a Python-int ACCUMULATOR over
an `Array[int32]` / `Array[uint8]` element -- `s = 0; s = s + a[i]` -- stays REFUSED on the WASM fast path.

Why (NEP 50): `0 + np.int32(x)` is an `np.int32` (the Python int is "weak"), so under CPython+NumPy the slot
`s` holds a Python `int` first and a WRAPPING NumPy scalar after the first add. A.2 / B.15 refuses a slot that
holds two number kinds (since r2: the binding authority's join message `[#493b join] local `s``, one text for
every such local); the refusal MESSAGE names the fix form `s = s + int(a[i])` (the D.8 cell), which is
admitted and equals CPython+NumPy (a Python-int sum, no wrap). `docs/known-limitations.md` records the class.

SPOTs (through the SHIPPED compiler + the `@wasm` server path, NumPy >= 2 as the oracle):
  * the refused form refuses, and the compiler's message keeps its key `[#493b join]` and names `s = s + int(a[i])`
    and `NEP 50` in plain words (no design-section id);
  * the call on the refused binding still returns CPython+NumPy's own value (the kernel never runs);
  * the `int(...)` form is admitted, runs on the server lane (python +0, server +1) and equals CPython+NumPy.
Paired NEGATIVE controls (each goes RED on its mutant):
  * NC-msg: the message predicate REJECTS the pre-fix message text (which named no fix form);
  * NC-disc: the inputs are DISCRIMINATING -- the refused form's CPython value WRAPS and differs from the
    `int(...)` form's, so a kernel that wrapped (or that silently admitted the bare form) would be caught.
"""
from __future__ import annotations

import subprocess
import warnings

import pytest

from conftest import gate
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from pythscribe.build import BuildError, find_pyths
from pythscribe.runtime import wasmtime_available

np = pytest.importorskip("numpy")
gate(int(np.__version__.split(".")[0]) >= 2, "NumPy >= 2 (NEP 50) is a hard precondition of the element oracle")

FIX_FORM = "s = s + int(a[i])"

# the pre-fix refusal text (numrepr.rs `bind_element`, before 2026-10-30): it named no fix form
_OLD_MSG = ("[A2 bind:Local] binding a numpy.int32 value into a local variable of type int is not supported on "
            "the WASM fast path (B.15: CPython keeps the NumPy scalar (and its NEP 50 cells) where the slot holds "
            "another kind; a later op would silently switch to Python semantics. Fix: keep one number kind per "
            "name/slot, or convert explicitly); function stays on the CPython/JS path [local `s`]")

REFUSED = "def acc(a: Array[{dt}]) -> int:\n    s = 0\n    for i in range(len(a)):\n        s = s + a[i]\n    return s\n"
FIXED = "def acc(a: Array[{dt}]) -> int:\n    s = 0\n    for i in range(len(a)):\n        s = s + int(a[i])\n    return s\n"

# discriminating inputs: the Python-int sum leaves the dtype's range, so the NumPy-scalar accumulator WRAPS
INPUTS = {
    "uint8": [200, 200, 200, 7],                              # 607 vs uint8 wrap 95
    "int32": [2**31 - 1, 2**31 - 1, -5, 3],                   # 4294967292 vs int32 wrap -4
}

HEAD = "from __future__ import annotations\nfrom pythscribe import wasm\n\n@wasm\n"


@pytest.fixture(autouse=True)
def _jit_on(monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)


def _req():
    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(wasmtime_available(), "wasmtime-py required for the server path")


def _names_fix_form(msg: str) -> bool:
    """The refusal is actionable: it names the fix form and the NumPy reason (NEP 50: the Python scalar is weak), and
    carries no design-section id (the rule is said in words)."""
    return FIX_FORM in msg and "NEP 50" in msg and "Python scalar is weak" in msg and "B.15" not in msg


def _compile_msg(tmp_path, src: str) -> tuple[int, str]:
    """The compiler is the authority for the message: compile the module to WASM and return (rc, stderr)."""
    p = tmp_path / "acc_mod.py"
    p.write_text(HEAD + src, encoding="utf-8")
    r = subprocess.run([str(find_pyths()), "compile", str(p), "--target", "wasm", "-o", str(tmp_path / "acc.wasm")],
                       capture_output=True, text=True, encoding="utf-8")
    return r.returncode, r.stderr + r.stdout


def _bind(import_source, src: str, tag: str):
    from pythscribe import binding_of

    m = import_source(HEAD + src, f"acc_{tag}")
    b = binding_of(m.acc)
    b.ensure_compiled()
    return m.acc, b


def _cpython(b, arr):
    """The oracle: the kernel's own Python body on a COPY (CPython + NumPy >= 2, NEP 50)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # NumPy's scalar-overflow warning on the wrapping form
        return b.run_python(arr.copy())


@pytest.mark.parametrize("dt", sorted(INPUTS))
def test_refused_accumulator_message_names_the_fix_form(tmp_path, dt):
    _req()
    rc, msg = _compile_msg(tmp_path, REFUSED.format(dt=dt))
    assert rc != 0, f"{dt}: the bare `s = s + a[i]` accumulator must be refused (rc={rc}): {msg}"
    # r2 (codex B1): the refusal is the ONE join message of the binding authority (`[#493b join] local `s``), which
    # names the local; before r2 it was the B.15 bind message (`[A2 bind:Local] ... numpy.<dt> ... [local `s`]`)
    assert "[#493b join]" in msg and "local `s`" in msg, msg
    assert _names_fix_form(msg), f"{dt}: the refusal must name `{FIX_FORM}` and NEP 50 in plain words: {msg}"


# the join text as it reads now, and as it read before the design-section id was dropped from it
_JOIN_MSG = ("[#493b join] local `s` is bound to a NumPy element value on one path and to a Python scalar on another "
             "(a parameter's entry value, a `for` target, or another assignment). Under NEP 50 the Python scalar is "
             "weak, so the NumPy view wraps / rounds where the Python view does not, and no single lowering is exact "
             "for both. Fix: convert the element where it is read, e.g. `s = s + int(a[i])` for a Python int "
             "accumulator over an array (`float(a[i])` for a float one), or keep one number kind per name; function "
             "stays on the CPython/JS path")
_JOIN_MSG_WITH_ID = _JOIN_MSG.replace("another assignment). Under NEP 50", "another assignment). B.15: under NEP 50")


def test_nc_msg_predicate_rejects_the_pre_fix_message():
    # NC-msg (RED on the mutant): the pre-fix text (no fix form) and the join text still carrying its design-section
    # id both fail the predicate the SPOT asserts; the current join text passes it
    assert not _names_fix_form(_OLD_MSG)
    assert _JOIN_MSG_WITH_ID != _JOIN_MSG and not _names_fix_form(_JOIN_MSG_WITH_ID)
    assert _names_fix_form(_JOIN_MSG)
    assert not _names_fix_form(_JOIN_MSG.replace("the Python scalar is weak", "the slot differs"))  # the reason


@pytest.mark.parametrize("dt", sorted(INPUTS))
def test_refused_binding_returns_cpython_numpy_value(import_source, dt):
    _req()
    fn, b = _bind(import_source, REFUSED.format(dt=dt), f"ref_{dt}")
    assert b.mode != "server", f"{dt}: the bare accumulator must not bind the server lane ({b.mode})"
    arr = np.array(INPUTS[dt], dtype=dt)
    want = _cpython(b, arr)
    py0, sv0 = b.python_calls, b.server_calls
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        got = fn(arr.copy())
    assert type(got) is type(want) and got == want, f"{dt}: {got!r} != CPython+NumPy {want!r}"
    assert (b.python_calls - py0, b.server_calls - sv0) == (1, 0), "the kernel never runs; the body does"


@pytest.mark.parametrize("dt", sorted(INPUTS))
def test_int_form_compiles_and_equals_cpython_numpy(tmp_path, import_source, dt):
    _req()
    rc, msg = _compile_msg(tmp_path, FIXED.format(dt=dt))
    assert rc == 0, f"{dt}: the `int(a[i])` form must compile to WASM: {msg}"
    fn, b = _bind(import_source, FIXED.format(dt=dt), f"fix_{dt}")
    assert b.mode == "server", f"{dt}: the `int(...)` accumulator must be admitted ({b.mode}: {b.mode_reason})"
    for vals in (INPUTS[dt], [], [1, 2, 3], [0] * 17):
        arr = np.array(vals, dtype=dt)
        want = _cpython(b, arr)
        py0, sv0 = b.python_calls, b.server_calls
        got = fn(arr)
        assert type(got) is int and type(want) is int and got == want, f"{dt} {vals}: WASM {got!r} != CPython+NumPy {want!r}"
        assert (b.python_calls - py0, b.server_calls - sv0) == (0, 1), f"{dt} {vals}: must run on the server lane"


@pytest.mark.parametrize("dt", sorted(INPUTS))
def test_nc_disc_inputs_discriminate_wrap_from_int_sum(import_source, dt):
    # NC-disc: on these inputs the refused form's CPython value is a WRAPPED NumPy scalar != the Python-int sum,
    # so the equality SPOT above would go RED on a kernel that wrapped (or on the bare form admitted as-is)
    _req()
    _, b_ref = _bind(import_source, REFUSED.format(dt=dt), f"disc_ref_{dt}")
    _, b_fix = _bind(import_source, FIXED.format(dt=dt), f"disc_fix_{dt}")
    arr = np.array(INPUTS[dt], dtype=dt)
    wrapped, exact = _cpython(b_ref, arr), _cpython(b_fix, arr)
    assert isinstance(wrapped, np.integer) and wrapped.dtype == np.dtype(dt), type(wrapped)
    assert exact == sum(INPUTS[dt]) and int(wrapped) != exact, (wrapped, exact)
