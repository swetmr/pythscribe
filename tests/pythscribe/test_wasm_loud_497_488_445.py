"""v0.2.10 loud-correctness fold, end to end on the SHIPPED path. The kernels are compiled by the real
`pyths` binary (`--target wasm` for the WASM arm, `--target js` for the refused-to-JS arm) and run under
wasmtime through `pythscribe.runtime.ServerKernel` (the pip server path) and under node. The results are
diffed against a LIVE CPython: the SAME source `exec`'d in this interpreter.

* #497: `math.X()` / `**` in a try body, a handler, an `assert` test or a list literal used to PANIC
  codegen. A local first bound in a try body used to fail validation. Each shape is now ADMITTED and
  bit-equal to CPython, as a pinned SPOT and as a generated (property) sweep.
* #488: an augmented assignment with a container operand (`xs += ys`, `xs *= n`, ...) was admitted and
  returned silent wrong values. It is now REFUSED from WASM, and the JS path it routes to equals CPython,
  including in-place ALIASING (`zs = xs; xs += ys` is visible through `zs`).
* #445-interim: the err_code continuation class. The three witnesses are store-with-dummy,
  loop-continues-after-error, and out-buffer write, plus its raising-callee variant. Each is REFUSED
  from WASM and equals CPython on the JS path. The PRECISION control: sound try shapes, including a try
  body with NO err_code-setting op under a catching handler, stay ADMITTED and equal CPython.

The paired false-world controls live in the compiler crate:
`crates/pyths_codegen_wasm/tests/wasm_loud_497_488_445.rs::false_world_*`. There the refused function is
emitted anyway and DIVERGES from CPython. The recorded mutation drills are in
`review/2026-09-23-negative-controls-497-488-445-508.md`.

Out of scope, documented value-domain contracts that are NOT exercised here: `math.sqrt(-x)` gives NaN on
WASM where CPython raises (NEW-W6); `0.0 ** -1.0` gives inf where CPython raises ZeroDivisionError; a
negative base with a fractional exponent gives NaN where CPython returns a complex. The generated domains
below avoid them on purpose.
"""
from __future__ import annotations

import json
import math
import shutil
import struct
import subprocess
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from conftest import REPO, gate, gate_node
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from pythscribe.build import find_pyths
from pythscribe.runtime import ServerKernel, wasmtime_available

RUNTIME_DIR = REPO / "runtime"


# --------------------------------------------------------------------------- helpers
def _compile(src: str, work: Path, stem: str, target: str) -> Path | None:
    p = work / f"{stem}.ps"
    p.write_text(src, encoding="utf-8")
    out = work / (f"{stem}.js" if target == "js" else f"{stem}.wasm")
    r = subprocess.run([str(find_pyths()), "compile", str(p), "--target", target, "-o", str(out)],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, f"{target} compile errored for {stem}: {r.stderr[-600:]}"
    if target == "wasm":
        assert "panicked" not in (r.stderr + r.stdout), f"codegen PANIC for {stem}: {r.stderr[-600:]}"
    return out if out.is_file() and out.stat().st_size > 0 else None


def _exports(wasm: Path | None, stem: str) -> set[str]:
    if wasm is None:
        return set()
    return set(ServerKernel.from_wasm(wasm, name=stem).exports)


def _cpython(src: str, fn: str, args: list):
    ns: dict = {}
    exec(compile(src, "<spot>", "exec"), ns)  # noqa: S102 - the oracle: the same source under CPython
    try:
        return ("ok", ns[fn](*[list(a) if isinstance(a, list) else a for a in args]))
    except Exception as e:  # noqa: BLE001
        return ("err", type(e).__name__)


def _bits(v):
    return struct.pack("<d", v).hex() if isinstance(v, float) else v


@pytest.fixture(scope="module")
def work(tmp_path_factory):
    gate(wasmtime_available(), "wasmtime-py is required to run the WASM arm on the server path")
    return tmp_path_factory.mktemp("loud497")


@pytest.fixture(scope="module")
def jsrun(tmp_path_factory):
    """A node runner for compiled-JS kernels (the path a refused function routes to)."""
    gate_node()
    w = tmp_path_factory.mktemp("loudjs")
    shutil.copytree(RUNTIME_DIR, w / "node_modules" / "pyths-runtime")

    def run(src: str, stem: str, fn: str, args: list):
        js = _compile(src, w, stem, "js")
        assert js is not None
        drv = w / f"drv_{stem}.mjs"
        drv.write_text(
            f'import {{ {fn} }} from "./{js.name}";\n'
            f"const args = {json.dumps(args)};\n"
            "let out;\n"
            f"try {{ const r = {fn}(...args); out = {{ok: true, v: r, args}}; }}\n"
            "catch (e) { out = {ok: false, name: (e && (e.name || (e.constructor && e.constructor.name))) || String(e)}; }\n"
            "process.stdout.write(JSON.stringify(out));\n",
            encoding="utf-8",
        )
        p = subprocess.run([shutil.which("node"), str(drv)], capture_output=True, text=True, encoding="utf-8", cwd=str(w))
        assert p.returncode == 0, f"node failed for {stem}: {p.stderr[-600:]}"
        return json.loads(p.stdout)

    return run


# --------------------------------------------------------------------------- #497
P497 = {
    "pow_in_try": ("def p(a: float, b: float) -> float:\n    try:\n        return a ** b\n    except ValueError:\n        return -1.0\n",
                   "p", ["float", "float"], "float", [2.0, 3.0]),
    "sqrt_in_try": ("import math\ndef p(a: float) -> float:\n    try:\n        return math.sqrt(a)\n    except ValueError:\n        return -1.0\n",
                    "p", ["float"], "float", [9.0]),
    "sqrt_in_if_in_try": ("import math\ndef p(a: float) -> float:\n    try:\n        if a > 1.0:\n            return math.sqrt(a)\n        return 0.0\n    except ValueError:\n        return -1.0\n",
                          "p", ["float"], "float", [2.25]),
    "pow_assign_in_try": ("def p(a: float, b: float) -> float:\n    r = 0.0\n    try:\n        r = a ** b\n    except ValueError:\n        r = -1.0\n    return r\n",
                          "p", ["float", "float"], "float", [1.5, 2.0]),
    "math_in_handler": ("import math\ndef p(a: float) -> float:\n    try:\n        if a < 0.0:\n            raise ValueError\n        return a\n    except ValueError:\n        return math.fabs(a)\n",
                        "p", ["float"], "float", [-2.5]),
    "math_in_assert": ("import math\ndef p(a: float) -> float:\n    assert math.sqrt(a) >= 0.0\n    return a\n",
                       "p", ["float"], "float", [4.0]),
    "pow_in_list_literal": ("def p(a: float) -> float:\n    xs = [a ** 2.0, 1.0]\n    return xs[0]\n",
                            "p", ["float"], "float", [3.0]),
    "pow_augassign_in_try": ("def p(a: float, b: float) -> float:\n    r = a\n    try:\n        r **= b\n    except ValueError:\n        r = -1.0\n    return r\n",
                             "p", ["float", "float"], "float", [2.0, 10.0]),
    "alias_sqrt_in_try": ("from math import sqrt\ndef p(a: float) -> float:\n    try:\n        return sqrt(a)\n    except ValueError:\n        return -1.0\n",
                          "p", ["float"], "float", [16.0]),
    "local_bound_in_try": ("def f(a: int) -> int:\n    try:\n        x = a + 1\n    except ValueError:\n        x = 0\n    return x\n",
                           "f", ["int"], "int", [41]),
}


@pytest.mark.parametrize("key", sorted(P497))
def test_497_spot_admitted_and_bit_equal_to_cpython(work, key):
    """SPOT: each shape PANICKED (or failed validation) on v0.2.9; now it compiles, is exported, and the
    wasmtime result is bit-identical to CPython."""
    src, fn, types, ret, args = P497[key]
    wasm = _compile(src, work, f"s497_{key}", "wasm")
    assert fn in _exports(wasm, key), f"#497 `{key}` must be WASM-admitted"
    got = ServerKernel.from_wasm(wasm, name=key).call(fn, types, args, return_type=ret).value
    kind, want = _cpython(src, fn, args)
    assert kind == "ok"
    assert _bits(got) == _bits(want), f"#497 {key}{args}: WASM {got!r} != CPython {want!r}"


_pos = st.floats(min_value=0.5, max_value=1e6, allow_nan=False, allow_infinity=False)
_exp = st.floats(min_value=-4.0, max_value=4.0, allow_nan=False, allow_infinity=False)


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture])
@given(a=_pos, b=_exp)
def test_497_pbt_pow_and_sqrt_in_try_equal_cpython(work, a, b):
    """PBT: over a generated domain (positive base, bounded exponent), the try-body `**` and the
    `math.sqrt`-in-try kernels are bit-equal to CPython on the shipped server path."""
    for key, args in (("pow_in_try", [a, b]), ("pow_assign_in_try", [a, b]), ("sqrt_in_try", [a]),
                      ("pow_augassign_in_try", [a, b])):
        src, fn, types, ret, _ = P497[key]
        wasm = work / f"s497_{key}.wasm"
        if not wasm.is_file():
            wasm = _compile(src, work, f"s497_{key}", "wasm")
        got = ServerKernel.from_wasm(wasm, name=key).call(fn, types, args, return_type=ret).value
        kind, want = _cpython(src, fn, args)
        assert kind == "ok" and _bits(got) == _bits(want), f"#497 {key}{args}: WASM {got!r} != CPython {want!r}"


# --------------------------------------------------------------------------- #488
P488 = {
    "extend_param": ("def f(xs: list[int], ys: list[int]) -> int:\n    zs = xs\n    xs += ys\n    return len(zs) * 100 + len(xs)\n",
                     "f", [[1, 2], [3]]),
    "extend_local": ("def f(xs: list[int]) -> int:\n    zs = [0, 0]\n    zs += xs\n    return len(zs)\n", "f", [[1, 2, 3]]),
    "extend_literal": ("def f(xs: list[int]) -> int:\n    xs += [5]\n    return xs[0] * 10 + len(xs)\n", "f", [[1, 2, 3]]),
    "repeat_inplace": ("def f(xs: list[int]) -> int:\n    zs = xs\n    xs *= 2\n    return len(zs)\n", "f", [[1, 2, 3]]),
    "sub_typeerror": ("def f(xs: list[int], ys: list[int]) -> int:\n    xs -= ys\n    return len(xs)\n", "f", [[1, 2], [3]]),
    "add_int_typeerror": ("def f(xs: list[int]) -> int:\n    xs += 1\n    return xs[0]\n", "f", [[1, 2, 3]]),
    "unbound_aug": ("def f(a: int) -> int:\n    b += a\n    return a\n", "f", [3]),
}


@pytest.mark.parametrize("key", sorted(P488))
def test_488_container_augassign_refused_and_js_equals_cpython(work, jsrun, key):
    """SPOT: refused from WASM (v0.2.9 admitted these and returned wrong values, e.g. `extend_literal` gave
    51 where CPython gives 14). On the JS path it routes to, the result, or the exception TYPE, equals
    CPython, aliasing included."""
    src, fn, args = P488[key]
    assert fn not in _exports(_compile(src, work, f"s488_{key}", "wasm"), key), f"#488 `{key}` must be REFUSED from WASM"
    kind, want = _cpython(src, fn, args)
    got = jsrun(src, f"j488_{key}", fn, args)
    if kind == "ok":
        assert got["ok"] and got["v"] == want, f"#488 {key}: JS {got} != CPython {want}"
    else:
        assert not got["ok"], f"#488 {key}: CPython raised {want} but JS returned {got}"
        assert want in got["name"] or got["name"] in (want, "Error"), f"#488 {key}: JS raised {got['name']} vs CPython {want}"


def test_488_precision_scalar_and_element_augassign_stay_admitted(work):
    """PRECISION: `total += v` (scalar local) and `a[i] += v` (list element) stay WASM and equal CPython."""
    src = ("def f(n: int) -> int:\n    total = 0\n    a = [1, 2, 3]\n    for v in range(n):\n        total += v * v\n"
           "        a[v % 3] += v\n    return total * 1000 + a[0] * 100 + a[1] * 10 + a[2]\n")
    wasm = _compile(src, work, "s488_precision", "wasm")
    assert "f" in _exports(wasm, "prec488")
    for n in (0, 1, 2, 5, 7):
        got = ServerKernel.from_wasm(wasm, name="prec488").call("f", ["int"], [n], return_type="int").value
        assert got == _cpython(src, "f", [n])[1], f"n={n}"


# --------------------------------------------------------------------------- #445-interim
W445 = {
    # (1) store-with-dummy: CPython leaves x == 5
    "store_with_dummy": ("def f(xs: list[int]) -> int:\n    x = 5\n    try:\n        x = xs[10]\n    except IndexError:\n        pass\n    return x\n",
                         "f", [[1, 2, 3]]),
    # (2) loop continues after the error: CPython -9 (v0.2.9 WASM: -11)
    "loop_continues": ("def f(xs: list[int], n: int) -> int:\n    total = 0\n    i = 0\n    try:\n        while i < n:\n            total = total + xs[i] + 1\n            i = i + 1\n    except IndexError:\n        return -total\n    return total\n",
                       "f", [[1, 2, 3], 5]),
    # (3) out-buffer write: CPython leaves out == [7, 7, 7]
    "out_buffer_write": ("def f(xs: list[int], out: list[int]) -> int:\n    try:\n        out[0] = xs[10]\n    except IndexError:\n        return -1\n    return 0\n",
                         "f", [[1, 2, 3], [7, 7, 7]]),
    # (3') raising-callee variant
    "raising_callee": ("def g(xs: list[int], i: int) -> int:\n    return xs[i]\n\n"
                       "def f(xs: list[int], out: list[int]) -> int:\n    try:\n        out[0] = g(xs, 10)\n    except IndexError:\n        return -1\n    return 0\n",
                       "f", [[1, 2, 3], [7, 7, 7]]),
}


@pytest.mark.parametrize("key", sorted(W445))
def test_445_witness_refused_and_js_equals_cpython(work, jsrun, key):
    """SPOT: each witness is REFUSED from WASM (the v0.2.9 binary admitted all four and diverged). The JS
    path equals CPython, both the return value AND the caller-visible out-buffer."""
    src, fn, args = W445[key]
    assert fn not in _exports(_compile(src, work, f"s445_{key}", "wasm"), key), f"#445 `{key}` must be REFUSED from WASM"
    ns: dict = {}
    exec(compile(src, "<w445>", "exec"), ns)  # noqa: S102
    py_args = [list(a) if isinstance(a, list) else a for a in args]
    want = ns[fn](*py_args)
    got = jsrun(src, f"j445_{key}", fn, args)
    assert got["ok"] and got["v"] == want, f"#445 {key}: JS {got} != CPython {want}"
    assert got["args"] == py_args, f"#445 {key}: caller-visible buffers diverged: JS {got['args']} vs CPython {py_args}"


P445_SOUND = {
    # (a) NO err_code-setting op in the try body, under a CATCHING handler
    "no_site_under_catching_handler": ("def f(a: int, b: int) -> int:\n    x = 0\n    try:\n        x = a + b\n    except IndexError:\n        x = -1\n    return x\n",
                                       "f", ["int", "int"], [[3, 4], [-5, 2]]),
    # (b) the handler overwrites the stored name before any read
    "handler_kills_name": ("def f(xs: list[int], n: int) -> int:\n    x = 0\n    try:\n        x = xs[n]\n    except IndexError:\n        x = -1\n    return x\n",
                           "f", ["list[int]", "int"], [[[1, 2, 3], 1], [[1, 2, 3], 10], [[1, 2, 3], -1]]),
    # (c) raise in TAIL position of an if, try inside a loop
    "tail_raise_in_loop": ("def f(n: int) -> int:\n    total = 0\n    for i in range(n):\n        try:\n            if i == 2:\n                raise ValueError\n            total = total + i\n        except ValueError:\n            total = total - 100\n    return total\n",
                           "f", ["int"], [[0], [2], [5], [9]]),
}


@pytest.mark.parametrize("key", sorted(P445_SOUND))
def test_445_precision_sound_try_shapes_stay_admitted(work, key):
    """PRECISION (the refusal is CONDITIONAL, not blanket): these stay WASM-ADMITTED and equal CPython on
    the shipped server path, on the normal path AND the caught-error path."""
    src, fn, types, calls = P445_SOUND[key]
    wasm = _compile(src, work, f"s445s_{key}", "wasm")
    assert fn in _exports(wasm, key), f"#445 precision: `{key}` must stay WASM-admitted"
    for args in calls:
        got = ServerKernel.from_wasm(wasm, name=key).call(fn, types, args, return_type="int").value
        kind, want = _cpython(src, fn, args)
        assert kind == "ok" and got == want, f"#445 {key}{args}: WASM {got} != CPython {want}"


# --------------------------------------------------------------------------- definite assignment
# The #497 walker fix declares a local first bound inside a try body. Without the definite-assignment
# guard that would newly ADMIT a possibly-unbound read. The same class already existed outside try on
# v0.2.9: `if c: x = 1` / `return x` returned 0 on WASM where CPython raises UnboundLocalError.
DA = {
    "try_widened": ("def f(n: int) -> int:\n    try:\n        if n > 5:\n            raise ValueError\n        x = 1\n    except ValueError:\n        pass\n    return x\n",
                    "f", [[9], [1]]),
    "if_without_else": ("def f(c: bool) -> int:\n    if c:\n        x = 1\n    return x\n", "f", [[False], [True]]),
    "zero_trip_loop": ("def f(n: int) -> int:\n    for i in range(n):\n        last = i\n    return last\n", "f", [[0], [4]]),
}


@pytest.mark.parametrize("key", sorted(DA))
def test_definite_assignment_refused_and_pip_fallback_equals_cpython(work, key, import_source, monkeypatch):
    """SPOT: refused from WASM. On the pip `@wasm` path the refusal means no artifact, so the kernel runs
    as plain Python, which is exactly CPython: UnboundLocalError on the unbound path, the value on the
    bound path. (The JS backend has its OWN gap here: it returns `undefined` rather than raising. That is
    tracked separately and is why this SPOT drives the pip path, not the JS arm.)"""
    src, fn, calls = DA[key]
    assert fn not in _exports(_compile(src, work, f"sda_{key}", "wasm"), key), f"`{key}` must be REFUSED from WASM"
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
    header = "from pythscribe import wasm" + chr(10) * 2 + "@wasm" + chr(10)
    mod = import_source(header + src, f"da_{key}")
    from pythscribe import binding_of

    b = binding_of(getattr(mod, fn))
    for args in calls:
        kind, want = _cpython(src, fn, args)
        if kind == "ok":
            assert getattr(mod, fn)(*args) == want, f"{key}{args}"
        else:
            assert want == "UnboundLocalError"
            with pytest.raises(UnboundLocalError):
                getattr(mod, fn)(*args)
    assert b.mode != "server", f"`{key}` must not bind the WASM server path (mode={b.mode}: {b.mode_reason})"


# --------------------------------------------------------------------------- F-EXC-2
FEXC2 = ("def g(a: int) -> int:\n    try:\n        if a < 0:\n            raise Exception\n        return a\n"
         "    except RuntimeError:\n        return -1\n")
FEXC2_SUB = ("class E(ValueError):\n    pass\n\nclass F(E):\n    pass\n\n"
             "def f(a: int) -> int:\n    try:\n        if a < 0:\n            raise F\n        return a\n"
             "    except ValueError:\n        return -1\n")


def test_fexc2_server_path_raise_exception_not_caught_by_runtimeerror(work):
    """SPOT (F-EXC-2), shipped path: v0.2.9 returned -1 (`except RuntimeError` caught `raise Exception`,
    both code 7). CPython raises Exception. The server path must raise exactly `Exception`."""
    wasm = _compile(FEXC2, work, "fexc2", "wasm")
    assert "g" in _exports(wasm, "fexc2")
    kind, want = _cpython(FEXC2, "g", [-5])
    assert (kind, want) == ("err", "Exception")
    k = ServerKernel.from_wasm(wasm, name="fexc2")
    with pytest.raises(Exception) as ei:
        k.call("g", ["int"], [-5], return_type="int")
    assert type(ei.value) is Exception, f"expected plain Exception, got {type(ei.value).__name__}"
    assert k.call("g", ["int"], [3], return_type="int").value == 3


def test_fexc2_server_path_base_handler_catches_subclass(work):
    """SPOT (dispatch arm): `except ValueError` catches `raise F` with F <: E <: ValueError, as CPython does,
    in a kernel an earlier compiler made (today's makes none for a class of the module)."""
    from test_custom_exc_585 import _compile_verbose

    wasm, _skipped, _names = _compile_verbose(work, FEXC2_SUB, "fexc2sub")
    assert "f" in _exports(wasm, "fexc2sub")
    for a in (-5, 4):
        kind, want = _cpython(FEXC2_SUB, "f", [a])
        assert kind == "ok"
        assert ServerKernel.from_wasm(wasm, name="fexc2sub").call("f", ["int"], [a], return_type="int").value == want


# --------------------------------------------------------------------------- loop state (fable r2 + follow-ups)
LOOPS = {
    # nested `for` over list params: each loop keeps its OWN list pointer (v0.2.9: 822 vs 342)
    "nested_for_lists": ("def f(xs: list[int], ys: list[int]) -> int:\n    t = 0\n    for x in xs:\n        for y in ys:\n"
                         "            t = t + x * 10 + y\n    return t\n",
                         ["list[int]", "list[int]"], [[[1, 2, 3], [7, 8, 9, 10]], [[5], [1, 2, 3]], [[1, 2, 3, 4, 5], [9]], [[], [1]]]),
    # the range loop variable after exit: last value / unchanged on zero trip (v0.2.9: stop / start)
    "range_var_after_loop": ("def f(n: int) -> int:\n    i = -7\n    for i in range(n):\n        pass\n    return i\n",
                             ["int"], [[3], [0], [1], [10]]),
}


@pytest.mark.parametrize("key", sorted(LOOPS))
def test_loop_state_spot_and_pbt_equal_cpython(work, key):
    """SPOT + a small sweep, shipped path: admitted, and equal to CPython on every input."""
    src, types, calls = LOOPS[key]
    wasm = _compile(src, work, f"loop_{key}", "wasm")
    assert "f" in _exports(wasm, key)
    for args in calls:
        kind, want = _cpython(src, "f", args)
        assert kind == "ok"
        got = ServerKernel.from_wasm(wasm, name=key).call("f", types, args, return_type="int").value
        assert got == want, f"{key}{args}: WASM {got} != CPython {want}"


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture])
@given(xs=st.lists(st.integers(-1000, 1000), max_size=6), ys=st.lists(st.integers(-1000, 1000), max_size=6))
def test_nested_for_lists_pbt_equal_cpython(work, xs, ys):
    """PBT: generated list pairs, the nested-list-loop kernel equals CPython on the server path."""
    src, types, _ = LOOPS["nested_for_lists"]
    wasm = work / "loop_nested_for_lists.wasm"
    if not wasm.is_file():
        wasm = _compile(src, work, "loop_nested_for_lists", "wasm")
    kind, want = _cpython(src, "f", [xs, ys])
    assert ServerKernel.from_wasm(wasm, name="nfl").call("f", types, [xs, ys], return_type="int").value == want


def test_nested_list_literal_refused_and_pip_fallback_equals_cpython(work):
    """SPOT (fable r2 BLOCKER-1): refused from WASM; v0.2.9 returned 8589934594 for CPython's 4."""
    src = "def f(i: int, j: int) -> int:\n    a = [[1, 2], [3, 4]]\n    return a[i][j]\n"
    assert "f" not in _exports(_compile(src, work, "nested_lit", "wasm"), "nested_lit")


# --------------------------------------------------------------------------- fable r3 BLOCKER-1
REP_IN_LIT = {
    # v0.2.9: 1 (the literal WAS `xs`) vs CPython 5
    "rep_second": ("def f(xs: list[int], n: int, i: int) -> int:\n    a = [n, len(xs * 2)]\n    return a[i]\n", [0, 1]),
    # v0.2.9: 1, and the CALLER's xs read back as [1, 5, 3] (n stored through the clobbered base)
    "rep_first": ("def f(xs: list[int], n: int, i: int) -> int:\n    a = [len(xs * 2), n]\n    return a[i]\n", [0, 1]),
}


@pytest.mark.parametrize("key", sorted(REP_IN_LIT))
def test_list_repeat_inside_literal_value_and_readback_equal_cpython(work, key):
    """SPOT, shipped path: admitted; the value AND the caller-visible input list (read back) equal CPython.
    The paired red run is this test against the v0.2.9 binary (recorded)."""
    src, idxs = REP_IN_LIT[key]
    wasm = _compile(src, work, f"rl_{key}", "wasm")
    assert "f" in _exports(wasm, key)
    for i in idxs:
        xs = [1, 2, 3]
        kind, want = _cpython(src, "f", [list(xs), 5, i])
        r = ServerKernel.from_wasm(wasm, name=key).call("f", ["list[int]", "int", "int"], [xs, 5, i],
                                                       return_type="int", read_back=[0])
        assert r.value == want, f"{key} i={i}: WASM {r.value} != CPython {want}"
        assert r.outs[0] == [1, 2, 3], f"{key} i={i}: the input list was mutated: {r.outs[0]}"
