"""E2.2b N2, the scalar route of a legitimately batch-only kernel (`-> T | None`, `-> str`) at its boundaries.

(1) M-G, the bind step: a scalar call the batch ABI cannot represent (an int outside int64, as the argument or as a
constant) is a COMPILE-phase routing of THE authority (`offer_fallback`): under the default policy it returns exactly
CPython's result with one `WasmEngineFallbackWarning`; under `fallback="raise"` it raises `WasmEngineRefusal`
(`binding-not-modelled`, naming the parameter) and never runs Python. A representable call (the int64 limits
themselves) runs on the engine: one batch crossing, no Python run. Generated over both ABI classes x argument /
constant x the int64 limits and beyond x both policies. Paired controls: `scalar_bind_data_refusal` (the pre-fix
DATA refusal) and `scalar_bind_runs_python` (a silent Python run under `raise`) each turn rows RED.

(2) M-F, no NumPy: the scalar str decode is THE NumPy-free decoder (`_assemble.utf8_rows`). Checked in an ISOLATED
interpreter -- a fresh venv whose only third-party package is `wasmtime` (NumPy is not importable there, asserted) --
for plain and optional str returns (and the optional int one) under both policies. Paired control:
`scalar_str_decode_numpy` (the pre-fix decode through the ndarray adapter) raises `ModuleNotFoundError` there.

(3) e2build3 M-J / M-K: an argument or constant of any size (`10**5000`: beyond CPython's int-to-str digit limit)
is routed by the same keyed refusal (its diagnostic never converts the int to decimal: `admission.int_text`); and the
RESULT's representability is part of the route: a representable call whose result the engine's value domain cannot
hold (an int beyond int64, an inexact int quotient, a complex power) returns CPython's result through the fallback by
default (one crossing, one warning, one oracle run) and raises `WasmEngineRefusal` (`binding-not-modelled`, the
parameter `return`) under `fallback="raise"`, never running Python. Both ABI classes. Paired controls:
`scalar_bind_int_decimal` (the pre-fix `{v}` diagnostic) and `scalar_result_data_refusal` (the pre-fix DATA refusal).

The non-exact argument arm (`np.int64`, an int subclass, a str: #493a OD1(a)): by default the Python body runs, with a
run record and no warning; under `fallback="raise"` the call is refused with its key and the body never runs."""
from __future__ import annotations

import functools
import importlib.util
import json
import os
import subprocess
import sys
import textwrap
import warnings
from pathlib import Path

import pytest

from conftest import gate_import
from m3_common import engine_env  # noqa: F401 -- fixture

gate_import("pandas")
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]

KERNELS = textwrap.dedent('''
    def g(x: int) -> int | None:
        return None if x < 0 else x

    def t(x: int) -> str:
        return "ok"

    def g2(x: int, c: int) -> int | None:
        return None if x < 0 else c

    def t2(x: int, c: int) -> str:
        return "ok" if c >= 0 else "neg"

    def ts(x: float) -> str:
        return f"{x:.2f}"

    def os_(x: int) -> str | None:
        return None if x < 0 else str(x)

    def nb(x: int) -> str:
        return "\\u00e9\\U0001d11e" + str(x)

    def r_mul(x: int) -> int | None:
        return None if x == 0 else x * 2

    def r_mul_s(x: int) -> str:
        return "pos" if x * 2 > 0 else "neg"

    def r_div(x: int) -> float | None:
        return None if x == 0 else x / 3

    def r_div_s(x: int) -> str:
        return "big" if x / 3 > 1.0 else "small"

    def r_pow(x: float) -> float | None:
        return None if x == 0.0 else x ** 0.5

    def r_pow_s(x: float) -> str:
        return "real" if x ** 0.5 == 2.0 else "other"
''')

I64_MIN, I64_MAX = -2 ** 63, 2 ** 63 - 1
EDGE_IN = [I64_MAX, I64_MIN, 0, -1]  # representable: the engine runs the call
# not representable in the int64 lane; `10**5000` is beyond CPython's int-to-str digit limit (e2build3 M-J)
EDGE_OUT = [2 ** 63, I64_MIN - 1, 2 ** 64, 10 ** 30, -(10 ** 30), 10 ** 5000, -(10 ** 5000)]


@pytest.fixture
def kmod(tmp_path):
    p = tmp_path / "e2b2_kernels.py"
    p.write_text(KERNELS, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("e2b2_kernels", p)
    m = importlib.util.module_from_spec(spec)
    sys.modules["e2b2_kernels"] = m
    spec.loader.exec_module(m)
    yield m
    sys.modules.pop("e2b2_kernels", None)


def _call(fn, policy, args):
    """(outcome, python_fn calls, batch crossings, fallback warnings) of `udf.scalar(*args)` under `policy`."""
    from pythscribe import runtime as R
    from pythscribe.data import engine as E

    u = E.udf_for(fn, fallback=policy)
    if all(type(a) in (int, float, bool) for a in args):  # (a non-exact argument never compiles: OD1(a))
        u.kernel([type(a).__name__ for a in args])  # compile from the UDF's own source BEFORE the tripwire wraps it
    real = R._Instance.call_batch
    seen = []

    def counting(self, name, *a, **kw):
        seen.append(name)
        return real(self, name, *a, **kw)

    from e2_helpers import CodeRuns

    R._Instance.call_batch = counting
    try:
        with warnings.catch_warnings(record=True) as w, CodeRuns(fn) as cr:
            warnings.simplefilter("always")
            try:
                r = u(*args)
                out = ("ok", type(r).__name__, r)
            except Exception as e:  # noqa: BLE001 -- the outcome is the observable
                out = ("raise", type(e).__name__, getattr(e, "reason", None), getattr(e, "parameter", None))
    finally:
        R._Instance.call_batch = real
    runs = cr.calls
    from pythscribe.decorators import WasmEngineFallbackWarning

    return out, len(runs), len(seen), sum(isinstance(x.message, WasmEngineFallbackWarning) for x in w)


def _rows():
    """(kernel, args, where) over both ABI classes (an optional int return slot, a str return lane) x the argument
    and the constant x the int64 limits and beyond."""
    out = []
    for name in ("g", "t"):
        out += [(name, (v,), "argument") for v in EDGE_IN + EDGE_OUT]
    for name in ("g2", "t2"):
        out += [(name, (1, v), "constant") for v in EDGE_IN + EDGE_OUT]
    return out


def _judge(kmod, policy):
    from m3_common import _forget_udfs

    bad, n = [], 0
    for name, args, where in _rows():
        _forget_udfs()
        fn = getattr(kmod, name)
        want = fn(*args)
        out, runs, crossings, warned = _call(fn, policy, args)
        rep = all(I64_MIN <= a <= I64_MAX for a in args)
        n += 1
        if rep:
            ok = out == ("ok", type(want).__name__, want) and runs == 0 and crossings == 1 and warned == 0
        elif policy == "python":
            ok = out == ("ok", type(want).__name__, want) and runs == 1 and crossings == 0 and warned == 1
        else:
            pname = "x" if where == "argument" else "c"
            ok = out == ("raise", "WasmEngineRefusal", "binding-not-modelled", pname) and runs == 0 and crossings == 0
        if not ok:
            bad.append((name, args, policy, out, runs, crossings, warned))
    return n, bad


@pytest.mark.parametrize("policy", ["python", "raise"])
def test_e2_scalar_batch_bind_routes_the_unrepresentable_call(engine_env, allow_fallback, kmod, policy):
    n, bad = _judge(kmod, policy)
    assert n == 44 and not bad, bad[:6]


@pytest.mark.parametrize("fault,policy", [("scalar_bind_data_refusal", "python"),
                                          ("scalar_bind_runs_python", "raise"),
                                          ("scalar_bind_runs_python", "python")])
def test_e2_scalar_batch_bind_controls_are_red(engine_env, allow_fallback, kmod, monkeypatch, fault, policy):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", fault)
    n, bad = _judge(kmod, policy)
    # every unrepresentable row (7 per kernel x 4 kernels) is RED; the representable ones are untouched
    assert len(bad) == 28, (fault, policy, bad[:3])


@pytest.mark.parametrize("policy", ["python", "raise"])
def test_e2_scalar_bind_control_int_decimal_is_red(engine_env, allow_fallback, kmod, monkeypatch, policy):
    """The pre-fix diagnostic (`{v}`): the 10**5000 rows (2 per kernel x 4) raise CPython's int-to-str ValueError."""
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "scalar_bind_int_decimal")
    n, bad = _judge(kmod, policy)
    assert len(bad) == 8 and all(b[3][1] == "ValueError" for b in bad), bad[:3]


# ------------------------------------------------------------------------------- the result's domain (M-K)
def _result_rows():
    """(kernel, args, representable result?) over both ABI classes x the three value-domain refusals x a result
    inside / outside the engine's domain."""
    out = []
    for name in ("r_mul", "r_mul_s"):
        out += [(name, (v,), True) for v in (3, -5, 2 ** 61, -(2 ** 61))]
        out += [(name, (v,), False) for v in (2 ** 62, -(2 ** 62) - 1, I64_MAX, I64_MIN)]
    for name in ("r_div", "r_div_s"):
        # (`-2**63` converts to a double exactly: the engine's quotient is CPython's)
        out += [(name, (v,), True) for v in (3, 2 ** 53, -(2 ** 53), I64_MIN)]
        out += [(name, (v,), False) for v in (2 ** 53 + 1, I64_MAX, -(2 ** 53 + 1))]
    for name in ("r_pow", "r_pow_s"):
        out += [(name, (v,), True) for v in (4.0, 0.25, float("inf"))]
        out += [(name, (v,), False) for v in (-1.0, -4.0, -2.25)]
    return out


def _judge_result(kmod, policy):
    from m3_common import _forget_udfs

    bad, n = [], 0
    for name, args, rep in _result_rows():
        _forget_udfs()
        fn = getattr(kmod, name)
        want = fn(*args)
        out, runs, crossings, warned = _call(fn, policy, args)
        n += 1
        if rep:
            ok = out == ("ok", type(want).__name__, want) and runs == 0 and crossings == 1 and warned == 0
        elif policy == "python":  # the engine ran once, then THE authority routed the call to CPython
            ok = out == ("ok", type(want).__name__, want) and runs == 1 and crossings == 1 and warned == 1
        else:
            ok = out == ("raise", "WasmEngineRefusal", "binding-not-modelled", "return") and runs == 0
        if not ok:
            bad.append((name, args, policy, out, runs, crossings, warned))
    return n, bad


@pytest.mark.parametrize("policy", ["python", "raise"])
def test_e2_scalar_result_domain_is_routed(engine_env, allow_fallback, kmod, policy):
    n, bad = _judge_result(kmod, policy)
    assert n == 42 and not bad, bad[:6]


def test_e2_scalar_result_domain_control_data_refusal_is_red(engine_env, allow_fallback, kmod, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "scalar_result_data_refusal")
    n, bad = _judge_result(kmod, "python")
    # every unrepresentable result (3 or 4 per kernel x 6 kernels) raises the DATA refusal again
    assert len(bad) == 20 and all(b[3][0] == "raise" for b in bad), bad[:3]


def test_e2_scalar_non_exact_argument_is_refused_under_strict(engine_env, kmod):
    """A non-exact argument runs the Python body by default, silently; strict refuses it and runs nothing."""
    import numpy as np

    class I(int):
        pass

    for policy in ("python", "raise"):
        for v in (np.int64(3), I(3), "s"):
            out, runs, crossings, warned = _call(kmod.t, policy, (v,))
            want = ("ok", "str", "ok") if policy == "python" else ("raise", "WasmEngineRefusal", "argument-not-exact")
            assert out[:len(want)] == want and runs == (policy == "python"), (policy, v, out, runs)
            assert crossings == 0 and warned == 0, (policy, v, crossings, warned)


# ------------------------------------------------------------------------------------------- no NumPy (M-F)
CHILD = textwrap.dedent('''
    import importlib.util, json, sys, warnings
    assert importlib.util.find_spec("numpy") is None, "numpy is importable in the isolated interpreter"
    spec = importlib.util.spec_from_file_location("e2b2_kernels", sys.argv[1])
    m = importlib.util.module_from_spec(spec); sys.modules["e2b2_kernels"] = m; spec.loader.exec_module(m)
    from pythscribe import wasm
    out = []
    for policy in ("python", "raise"):
        for name, args in (("t", (1,)), ("ts", (0.5,)), ("os_", (3,)), ("os_", (-1,)), ("nb", (2,)), ("g", (1,)),
                           ("g", (-1,)), ("t", (2 ** 63,))):
            u = wasm(getattr(m, name), fallback=policy)
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                try:
                    r = u(*args)
                    o = ["ok", type(r).__name__, r]
                except Exception as e:
                    o = ["raise", type(e).__name__, getattr(e, "reason", None)]
            out.append([policy, name, list(args), o, [type(x.message).__name__ for x in w]])
    print(json.dumps(out))
    assert "numpy" not in sys.modules, "the scalar route imported numpy"
''')


def _isolated(tmp_path, kmod_path, extra_env):
    """A fresh venv (no pip, no system site-packages) plus a path entry holding ONLY the `wasmtime` package (linked,
    not copied: the installed files themselves)."""
    import wasmtime

    from _platform_links import dir_link, venv_python

    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True, timeout=300)
    py = venv_python(venv)
    site = tmp_path / "only_wasmtime"
    site.mkdir()
    dir_link(site / "wasmtime", Path(wasmtime.__file__).resolve().parent)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env.update(PYTHONPATH=os.pathsep.join([str(site), str(ROOT)]), PYTHONNOUSERSITE="1", **extra_env)
    script = tmp_path / "child.py"
    script.write_text(CHILD, encoding="utf-8")
    r = subprocess.run([str(py), "-s", str(script), str(kmod_path)], env=env, capture_output=True, text=True,
                       timeout=900)
    return r


def _want(kmod, policy):
    rows = []
    for name, args in (("t", (1,)), ("ts", (0.5,)), ("os_", (3,)), ("os_", (-1,)), ("nb", (2,)), ("g", (1,)),
                       ("g", (-1,)), ("t", (2 ** 63,))):
        r = getattr(kmod, name)(*args)
        if args == (2 ** 63,):
            o = ["ok", "str", r] if policy == "python" else ["raise", "WasmEngineRefusal", "binding-not-modelled"]
            ws = ["WasmEngineFallbackWarning"] if policy == "python" else []
        else:
            o, ws = ["ok", type(r).__name__, r], []
        rows.append([policy, name, list(args), o, ws])
    return rows


def test_e2_scalar_str_returns_without_numpy(engine_env, allow_fallback, kmod, tmp_path):
    r = _isolated(tmp_path, sys.modules["e2b2_kernels"].__file__, {})
    assert r.returncode == 0, r.stderr[-3000:]
    got = json.loads(r.stdout.strip().splitlines()[-1])
    assert got == _want(kmod, "python") + _want(kmod, "raise")


def test_e2_scalar_str_decode_through_numpy_is_red_without_numpy(engine_env, allow_fallback, kmod, tmp_path):
    r = _isolated(tmp_path, sys.modules["e2b2_kernels"].__file__, {"PYTHSCRIBE_TEST_FAULT": "scalar_str_decode_numpy"})
    got = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 else None
    assert got is not None, r.stderr[-3000:]
    red = [row for row in got if row[3][:2] == ["raise", "ModuleNotFoundError"]]
    # every str-lane call that reaches the decode (t, ts, os_(3), os_(-1) has no row bytes but crosses the decoder,
    # nb) is RED in both modes; the int one is not
    assert {(p, n) for p, n, *_ in red} >= {(p, n) for p in ("python", "raise") for n in ("t", "ts", "nb")}, got
    assert not any(row[1] == "g" for row in red), got


def test_e2_scalar_bind_and_decode_refusal_arms(engine_env, kmod, monkeypatch):
    """The bind step's other refusals pass through unconverted (a constant the batch signature cannot bind is its own
    `binding-not-modelled`, never re-labelled), and a one-row result of a type the scalar decode does not know is a
    `WasmInternalError` (never guessed)."""
    from pythscribe.data import _batch as B, engine as E
    from pythscribe.decorators import WasmEngineRefusal, WasmInternalError

    u = E.udf_for(kmod.g, fallback="raise")
    with pytest.raises(WasmEngineRefusal) as e:
        E._scalar_batch_bind(u, 1, (1, 2), {})  # `g` binds one parameter: the constants' own binder refuses
    assert e.value.reason == "binding-not-modelled" and not hasattr(e.value, "route")
    k = u.kernel(["int"])
    col, slots = E._scalar_batch_bind(u, 1, (), {})

    def odd(*a, **kw):
        return B.ResultColumn(type_tag=255, length=1, data=b"\0" * 8, validity=None, null_count=0)

    monkeypatch.setattr(E, "run_batch", odd)
    with pytest.raises(WasmInternalError, match="no scalar decoding"):
        E._scalar_as_batch(u, k, col, slots, (), {})


# CPython's strict UTF-8 decoder (`unicodeobject.c:PyUnicode_DecodeUTF8Stateful`) rejects each of these forms
_INVALID = [b"\xff", b"\xc0\x80", b"\xed\xa0\x80", b"\xe2\x82", b"\x80", b"a\xf5\x80\x80\x80"]


def _utf8_col(rows: list, chunk: int):
    import array

    from pythscribe.data import _batch as B, layout as L

    chunks = []
    for s in range(0, len(rows), chunk):
        part = rows[s:s + chunk]
        offs, data, valid = array.array("i", [0]), b"", 0
        for i, r in enumerate(part):
            if r is not None:
                data += r
                valid |= 1 << i
            offs.append(len(data))
        vbytes = valid.to_bytes((len(part) + 7) // 8, "little") if any(r is None for r in part) else None
        chunks.append(B.Utf8Chunk(length=len(part), data=data, validity=vbytes, offsets=offs.tobytes()))
    return B.ResultColumn(type_tag=L.UTF8, length=len(rows), data=None, validity=None,
                          null_count=sum(r is None for r in rows), chunks=chunks)


@pytest.mark.parametrize("bad", _INVALID)
@pytest.mark.parametrize("pos", [0, 2, 4])  # the first row, a later row of the chunk, a row of a later chunk
def test_e2_utf8_rows_is_strict_for_both_adapters(bad, pos):
    """THE decoder refuses every invalid form CPython's strict decoder refuses, at any position, through the scalar
    decode (row 0) and the array adapter alike: `WasmInternalError` naming the row, never a replacement character."""
    from pythscribe.data import _assemble as A
    from pythscribe.decorators import WasmInternalError

    rows = [b"ok", "é".encode(), None, b"", "\U0001d11e".encode()]
    rows[pos] = bad
    with pytest.raises(UnicodeDecodeError):
        bad.decode("utf-8")
    with pytest.raises(WasmInternalError, match=f"row {pos} is not valid UTF-8"):
        list(A.utf8_rows(_utf8_col(rows, 3)))
    gate_import("numpy")
    with pytest.raises(WasmInternalError, match=f"row {pos} is not valid UTF-8"):
        A._str_objects(_utf8_col(rows, 3))
    if pos:
        assert next(A.utf8_rows(_utf8_col(rows, 3))) == "ok"  # the scalar decode reads row 0 only
    good = [b"ok", "é".encode(), None, b"", "\U0001d11e".encode()]
    assert list(A.utf8_rows(_utf8_col(good, 3))) == [b.decode() if b is not None else None for b in good]


# ------------------------------------------------------------------------------ the bounded diagnostic (M-J)
def _int_text_cases():
    """Around the int64 limits, 128 bits, CPython's digit limits (640, the 4300 default: digit counts -1 / 0 / +1)
    and far beyond them; both signs."""
    out = []
    for b in (63, 64, 127, 128, 129, 4000, 14285, 16610, 100000):
        for v in (2 ** b - 1, 2 ** b, 2 ** b + 1):
            out += [v, -v]
    for d in (640, 4300):
        for v in (10 ** (d - 1) - 1, 10 ** (d - 1), 10 ** d - 1, 10 ** d):
            out += [v, -v]
    return out


def _int_text_want(v: int) -> str:
    """Main's text where CPython renders `f"{v}"` under the current limit; the summary only where it cannot."""
    try:
        return f"{v}"
    except ValueError:
        return f"{'-' if v < 0 else ''}<an int of {v.bit_length()} bits>"


@pytest.mark.parametrize("limit", [None, 0, 640, 5000])
def test_e2_int_text_is_cpythons_decimal_within_the_digit_limit(limit):
    """`int_text` is `f"{v}"` (main's text) wherever CPython can render it under the CURRENT digit limit (the default,
    no limit, the minimum, a raised one), and the bounded summary only where CPython raises; it never raises itself."""
    import sys as _sys

    from pythscribe.data.admission import int_text

    before = _sys.get_int_max_str_digits()
    try:
        if limit is not None:
            _sys.set_int_max_str_digits(limit)
        rendered = summarised = 0
        for v in _int_text_cases():
            t = int_text(v)
            assert t == _int_text_want(v), (v.bit_length(), t[:80])
            rendered += not t.lstrip("-").startswith("<")
            summarised += t.lstrip("-").startswith("<")
        assert _sys.get_int_max_str_digits() == (before if limit is None else limit)  # (no global state touched)
    finally:
        _sys.set_int_max_str_digits(before)
    assert rendered and (summarised or limit == 0), (rendered, summarised)
    if limit == 0:
        assert summarised == 0  # no limit: every int is main's decimal


def test_e2_int_text_propagates_a_value_error_it_does_not_own():
    """Only CPython's own int-to-str refusal of an EXACT int is summarised: a `ValueError` from an int subclass's
    `__format__` propagates unchanged (every caller passes an exact int; this arm is reachable only directly)."""
    from pythscribe.data.admission import int_text

    class Loud(int):
        def __format__(self, spec):
            raise ValueError("from __format__")

    with pytest.raises(ValueError, match="from __format__"):
        int_text(Loud(2 ** 70))


def test_e2_int_text_control_fixed_bits_is_red(monkeypatch):
    """The paired control: round 8's rule (a summary above a fixed 128 bits) differs from main's text on the rendered
    ints above 128 bits."""
    from pythscribe.data.admission import int_text

    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "int_text_fixed_bits")
    bad = [v for v in _int_text_cases() if int_text(v) != _int_text_want(v)]
    assert bad and all(v.bit_length() > 128 for v in bad), len(bad)


@pytest.mark.parametrize("policy", ["python", "raise"])
def test_e2_big_int_refusals_carry_the_bounded_diagnostic(engine_env, allow_fallback, kmod, policy):
    """Each site of the diagnostic, with an int beyond the digit limit: the scalar argument and constant (routed by
    default, keyed under `raise`), and an object int column (the batch reader's keyed DATA refusal, both modes)."""
    import pandas as pd

    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    for v in (10 ** 5000, -(10 ** 5000)):
        sign = "-" if v < 0 else ""
        for fn, args in ((kmod.t, (v,)), (kmod.t2, (1, v))):
            if policy == "python":
                assert _call(fn, policy, args)[0] == ("ok", "str", fn(*args))
                continue
            with pytest.raises(WasmEngineRefusal) as ei:
                wasm(fn, fallback=policy)(*args)
            assert ei.value.reason == "binding-not-modelled"
            assert f"{sign}<an int of {v.bit_length()} bits>" in str(ei.value), str(ei.value)[:300]
        with pytest.raises(WasmEngineRefusal) as ei:
            pd.Series([v, 1], dtype=object).map(kmod.g, engine=wasm(fallback=policy))
        assert ei.value.reason == "object-int-out-of-range"
        assert f"{sign}<an int of {v.bit_length()} bits>" in str(ei.value), str(ei.value)[:300]
