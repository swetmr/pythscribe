"""#634: an unavailable compile unit or inventory is never permission, at every terminal consumer of a `WasmUdf`.

The rule: when the kernel's source (the compile unit) or its binding inventory cannot be obtained, the consumer
propagates the failure -- the pickle / `copy` / `deepcopy` refuse, the call path routes it under the chosen fallback
(the CPython oracle with a warning, or a raise) -- and every consumer serialises or runs only the source whose
bindings were proven, from ONE read of it. Generated over consumer x fallback x a stateful source lookup x compiler.

The source lookup is `linecache.getlines`, a Python-level function a program (or a notebook host) can replace; the
stateful hooks: `flaky` (no lines on the first lookup, the right lines after), `stalefirst` (an unbindable edited
text first, the right lines after), `editlater` (the right lines first, a still-bindable edited text after).

Paired controls (RED): `unit_unavailable_deferred` (the pre-fix `None` for an unreadable unit: the shadowed UDF
pickles, and the restored function computes the interpreter's `exp`); `pickle_unit_reread` (the pickle reads the
source again instead of carrying the unit the gate proved: it carries the later, edited text).

The accidental forms of a cached artifact (the digest's threat model: a stale digest, a truncated record, rows from
another source, another compiler's record format) are refused on the shipped-bytes admission path, each paired with
the reader check that catches it switched off (RED: the replaced binding is then admitted and the kernel's value
differs from CPython's).
"""
from __future__ import annotations

import copy
import hashlib
import importlib
import linecache
import os
import pickle
import subprocess
import sys
import textwrap
import types
import warnings

import pytest

from conftest import gate_import

pd = gate_import("pandas")

from m3_common import engine_env  # noqa: E402,F401

EXP = 4.4816890703380645  # the interpreter's exp(1.5): what the lowered kernel computes

SRC = textwrap.dedent('''
    import math


    def kTAG(x: float) -> float:
        return math.exp(x)
''')
EDITED_BODY = SRC.replace("return math.exp(x)", "return x + 1.0")
# a later text that still binds to the live code (the same bytecode; only its columns differ)
EDITED_LATER = SRC.replace("return math.exp(x)", "return (math.exp(x))")
TERMINAL = {"pickle": lambda u: pickle.loads(pickle.dumps(u)), "copy": copy.copy, "deepcopy": copy.deepcopy}


def _tag() -> str:
    return hashlib.sha256(os.environ.get("PYTEST_CURRENT_TEST", "").split(" ")[0].encode()).hexdigest()[:12]


def _kernel(tmp_path, shadow: bool):
    """A fresh module (a source text unique to this test, so no compiler answer for it is remembered from another
    test) with `kTAG(x) = math.exp(x)`; `shadow`: its `math` is a namespace whose `exp` returns 5.0."""
    tag = _tag()
    name = f"kern_unit_{tag}"
    path = tmp_path / f"{name}.py"
    path.write_text(SRC.replace("TAG", tag), encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        sys.modules.pop(name, None)
        m = importlib.import_module(name)
    finally:
        sys.path.remove(str(tmp_path))
    if shadow:
        m.math = types.SimpleNamespace(exp=lambda x: 5.0)
    return m, getattr(m, f"k{tag}"), str(path), tag


class _Lookup:
    """A stateful `linecache.getlines` for one file (every other file is read normally); counts its lookups."""

    def __init__(self, path: str, kind: str, tag: str):
        self.path, self.kind, self.n, self.real = path, kind, 0, linecache.getlines
        self.first = EDITED_BODY.replace("TAG", tag) if kind == "stalefirst" else None
        self.later = EDITED_LATER.replace("TAG", tag) if kind == "editlater" else None

    def __call__(self, filename, module_globals=None):
        if filename != self.path:
            return self.real(filename, module_globals)
        self.n += 1
        if self.n == 1:
            if self.kind == "flaky":
                return []
            return self.first.splitlines(True) if self.first else self.real(filename, module_globals)
        return self.later.splitlines(True) if self.later else self.real(filename, module_globals)


@pytest.fixture(params=["none", "release"])
def compiler(request, engine_env, monkeypatch, tmp_path):  # noqa: F811
    if request.param == "none":
        monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(tmp_path / "no-such-pyths"))
    return request.param


@pytest.mark.parametrize("lookup", ["flaky", "stalefirst"])
@pytest.mark.parametrize("fallback", ["auto", "raise"])
@pytest.mark.parametrize("consumer", sorted(TERMINAL))
def test_an_unreadable_unit_is_refused_by_every_terminal_consumer(compiler, monkeypatch, tmp_path, consumer, fallback,
                                                                  lookup):
    """The review's witness (`flaky`, no compiler) and its siblings: refused, after ONE lookup (the consumer never
    reads the source again to find one)."""
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    m, fn, path, tag = _kernel(tmp_path, shadow=True)
    u = wasm(fn, fallback="raise") if fallback == "raise" else wasm(fn)
    hook = _Lookup(path, lookup, tag)
    monkeypatch.setattr(linecache, "getlines", hook)
    with pytest.raises(WasmEngineRefusal) as e:
        TERMINAL[consumer](u)
    assert hook.n == 1, hook.n
    assert "nothing is pickled" in str(e.value), str(e.value)


@pytest.mark.parametrize("lookup", ["flaky", "stalefirst"])
@pytest.mark.parametrize("fallback", ["auto", "raise"])
@pytest.mark.parametrize("consumer", ["series", "scalar"])
def test_an_unreadable_unit_on_the_call_path_routes_under_the_fallback(compiler, allow_fallback, monkeypatch, tmp_path,
                                                                       consumer, fallback, lookup):
    """The call path: `auto` computes CPython's value (the oracle: the shadow's 5.0), `raise` raises; the
    lowered `exp` never runs, and no compile unit is read after the refused one."""
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    m, fn, path, tag = _kernel(tmp_path, shadow=True)
    u = wasm(fn, fallback="raise") if fallback == "raise" else wasm(fn)
    hook = _Lookup(path, lookup, tag)
    monkeypatch.setattr(linecache, "getlines", hook)
    call = (lambda: u(pd.Series([1.5])).tolist()[0]) if consumer == "series" else (lambda: u(1.5))
    if fallback == "raise":
        with pytest.raises(WasmEngineRefusal):
            call()
    else:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            assert call() == 5.0
    # the refusal is routed: no compile unit is taken from a later read (the record holds none, nothing compiled);
    # (a later lookup by the kind router, `kernel_kind`, only words the refusal: it runs and serialises nothing)
    assert u._current().payload.source is None and u.compiles == 0, (hook.n, u.compiles)


@pytest.mark.parametrize("consumer", sorted(TERMINAL))
def test_a_pickle_carries_the_text_whose_bindings_were_proven(engine_env, monkeypatch, tmp_path, consumer):  # noqa: F811
    """No shadow: the pickle is admitted, and carries the FIRST read (the one proven), not the later edited text."""
    from pythscribe import wasm

    m, fn, path, tag = _kernel(tmp_path, shadow=False)
    u = wasm(fn)
    hook = _Lookup(path, "editlater", tag)
    monkeypatch.setattr(linecache, "getlines", hook)
    _carries_the_proven_text(TERMINAL[consumer], u, hook)


def _carries_the_proven_text(op, u, hook) -> None:
    r = op(u)
    src = r._current().payload.source
    assert "(math.exp(x))" not in src and "math.exp(x)" in src and hook.n == 1, (src, hook.n)
    assert r.python_fn(1.5) == EXP


@pytest.mark.parametrize("consumer", sorted(TERMINAL))
def test_control_the_pickle_rereads_the_source(engine_env, monkeypatch, tmp_path, consumer):  # noqa: F811
    """RED control (`pickle_unit_reread`): the pickle reads the source again, so the property above fails (it
    carries the later text, or the later read is refused)."""
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    m, fn, path, tag = _kernel(tmp_path, shadow=False)
    u = wasm(fn)
    hook = _Lookup(path, "editlater", tag)
    monkeypatch.setattr(linecache, "getlines", hook)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "pickle_unit_reread")
    with pytest.raises((AssertionError, WasmEngineRefusal)):
        _carries_the_proven_text(TERMINAL[consumer], u, hook)
    assert hook.n == 2


@pytest.mark.parametrize("fallback", ["auto", "raise"])
@pytest.mark.parametrize("consumer", sorted(TERMINAL))
def test_control_an_unreadable_unit_deferred_admits_the_shadowed_udf(compiler, monkeypatch, tmp_path, consumer,
                                                                     fallback):
    """RED control (`unit_unavailable_deferred`, the pre-fix `None`): the review's witness then pickles, after two
    lookups, and the restored function computes the interpreter's exp where the origin computes 5.0."""
    from pythscribe import wasm

    m, fn, path, tag = _kernel(tmp_path, shadow=True)
    u = wasm(fn, fallback="raise") if fallback == "raise" else wasm(fn)
    hook = _Lookup(path, "flaky", tag)
    monkeypatch.setattr(linecache, "getlines", hook)
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "unit_unavailable_deferred")
    r = TERMINAL[consumer](u)
    assert hook.n == 2 and fn(1.5) == 5.0 and r.python_fn(1.5) == EXP


def test_a_deferred_pickle_gate_is_an_internal_refusal(engine_env, monkeypatch, tmp_path):  # noqa: F811
    """The pickle gate never accepts a deferral: should `_shadow_inputs` ever answer `_DEFERRED` to a terminal
    consumer, the pickle is refused (`WasmInternalError`), never written unproven."""
    from pythscribe import wasm
    from pythscribe.data import engine as E
    from pythscribe.decorators import WasmInternalError

    m, fn, path, tag = _kernel(tmp_path, shadow=True)
    u = wasm(fn)
    monkeypatch.setattr(E.WasmUdf, "_shadow_inputs", lambda self, rec=None, query=False: E._DEFERRED)
    with pytest.raises(WasmInternalError):
        pickle.dumps(u)


def test_a_readable_unit_pickles_as_before(engine_env, tmp_path):  # noqa: F811
    """The ordinary paths are unchanged: a clean UDF pickles (with a compiler), a shadowed one is refused."""
    from pythscribe import wasm
    from pythscribe.decorators import WasmEngineRefusal

    m, fn, path, tag = _kernel(tmp_path, shadow=False)
    assert pickle.loads(pickle.dumps(wasm(fn))).python_fn(1.5) == EXP
    m.math = types.SimpleNamespace(exp=lambda x: 5.0)
    with pytest.raises(WasmEngineRefusal) as e:
        pickle.dumps(wasm(fn))
    assert "Refused to pickle" in str(e.value)


# ------------------------------------------------------- the accidental forms of a cached artifact (the threat model)
ABS_SRC = textwrap.dedent('''
    def aTAG(x: float) -> float:
        return abs(x) + 1.0
''')
OTHER_SRC = textwrap.dedent('''
    def aTAG(x: float) -> float:
        return x + 1.0
''')


def _leb(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _replace_section(data: bytes, name: bytes, payload: bytes) -> bytes:
    """`data` with its ONE custom section `name` re-encoded around `payload` (the container stays valid)."""
    from pythscribe import _binding_proof as bp

    out, i = bytearray(data[:8]), 8
    while i < len(data):
        sid = data[i]
        size, j = bp._leb(data, i + 1, len(data))
        body = data[j:j + size]
        if sid == 0:
            nlen, k = bp._leb(body, 0, len(body))
            if body[k:k + nlen] == name:
                body = body[:k + nlen] + payload
        out += bytes([sid]) + _leb(len(body)) + body
        i = j + size
    return bytes(out)


def _forms(rec: bytes, other: bytes) -> dict:
    """The accidental forms of a record, from the record itself: (the altered record, the fault under which the
    reader no longer catches it, or None when the test's lenient reader stands in for the bypass)."""
    from pythscribe import _binding_proof as bp

    lines = rec.split(b"\n")
    i = lines.index(b"global abs")
    stale = b"\n".join(lines[:i] + lines[i + 1:])  # a line lost, the digest line as the compiler wrote it
    cut = rec[:rec.index(b"global abs")]  # a torn write: the record ends before its obligations
    # another compiler's record (another format line; its pass did not record this read)
    older = b"pyths.bindings v1" + stale[len(bp.FORMAT):]
    return {"stale digest": (stale, "inventory_digest_unchecked"), "truncated record": (cut, None),
            "rows from another source": (other, "inventory_source_unchecked"),
            "another compiler's record format": (older, None)}


def _lenient(payload, source, fault=None):
    """The bypass for the forms no single shipped check owns: a reader that takes whatever `global` / `math` lines
    it finds (no format, digest, length or source check)."""
    from pythscribe import _binding_proof as bp

    names = tuple(x[7:].decode() for x in payload.split(b"\n") if x.startswith(b"global "))
    names = tuple(n for n in names if bp.obligation(n, "") is not None)
    attrs = tuple(x[5:].decode() for x in payload.split(b"\n") if x.startswith(b"math "))
    return names, (attrs if "math" in names else ())


def _shipped(tmp_path, tag: str, src: str):
    """(the module bytes a compile of `src` writes, its record, the state a pickle of the UDF carries)."""
    from pythscribe import _binding_proof as bp
    from pythscribe import wasm

    name = f"kern_abs_{tag}"
    (tmp_path / f"{name}.py").write_text(src.replace("TAG", tag), encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        sys.modules.pop(name, None)
        m = importlib.import_module(name)
    finally:
        sys.path.remove(str(tmp_path))
    u = wasm(getattr(m, f"a{tag}"))
    assert u(pd.Series([-1.5])).tolist() == [2.5]
    state = u.__reduce__()[1][0]
    [(key, (ident, sha, data))] = list(state["artifacts"].items())
    [rec] = bp.custom_sections(data, bp.SECTION)
    return data, rec, state, key


@pytest.mark.parametrize("fallback", ["auto", "raise"])
@pytest.mark.parametrize("form", ["stale digest", "truncated record", "rows from another source",
                                  "another compiler's record format"])
def test_every_accidental_form_of_a_shipped_module_is_refused(engine_env, allow_fallback, monkeypatch, tmp_path, form,  # noqa: F811
                                                              fallback):
    """A pickled UDF's shipped module (no compiler in the process: the bytes are the artifact) whose record is
    accidentally altered; the module it runs in binds `abs` to a function returning 7.0 (CPython: 8.0). Refused:
    `auto` computes CPython's 8.0 (the oracle), `raise` raises. Control (RED): the reader check that catches the
    form switched off -- the altered record is admitted and the kernel computes the interpreter's `abs` (2.5)."""
    from pythscribe import _binding_proof as bp
    from pythscribe.data import engine as E
    from pythscribe.decorators import WasmEngineRefusal

    tag = _tag()
    data, rec, state, key = _shipped(tmp_path, tag, ABS_SRC)
    ps = tmp_path / "other.ps"
    ps.write_text(OTHER_SRC.replace("TAG", tag), encoding="utf-8", newline="\n")
    p = subprocess.run([os.environ["PYTHSCRIBE_PYTHS"], "compile", str(ps), "--target", "wasm", "--engine-bindings"],
                       capture_output=True)
    assert p.returncode == 0, p.stderr
    other = p.stdout
    assert b"global abs" in rec and b"global abs" not in other
    bad, fault = _forms(rec, other)[form]
    blob = _replace_section(data, bp.SECTION, bad)
    assert _refused(bp.module_inventory(blob, state["source"], "")), form
    real_parse = bp.parse_inventory
    ident, sha, _ = state["artifacts"][key]
    monkeypatch.setenv("PYTHSCRIBE_PYTHS", str(tmp_path / "no-such-pyths"))
    monkeypatch.setenv("PYTHSCRIBE_NO_JIT", "1")

    def run(control: bool):
        mode = "raise" if fallback == "raise" else "python"
        u = E._rebuild_udf(dict(state, fallback=mode, artifacts={key: (ident, sha, blob)}))
        u.python_fn.__globals__["abs"] = lambda v: 7.0
        monkeypatch.setattr(bp, "parse_inventory", real_parse)
        if control:  # #640: the comparison with the compiler's answer catches every form too; the control bypasses it
            monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "inventory_unauthenticated")
        if control and fault is not None:  # the shipped reader with the one check that catches the form off
            monkeypatch.setattr(bp, "parse_inventory", lambda p, s, f=None: real_parse(p, s, fault))
        elif control:
            monkeypatch.setattr(bp, "parse_inventory", _lenient)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return u(pd.Series([-1.5])).tolist()[0]

    if fallback == "raise":
        with pytest.raises(WasmEngineRefusal):
            run(False)
    else:
        assert run(False) == 8.0
    got = run(True)
    assert got == 2.5, (form, got)  # the control: admitted, the lowered `abs` ran (the replaced binding unproven)


def _refused(inv) -> bool:
    from pythscribe import _binding_proof as bp

    return inv[0][:1] == (bp.REFUSED,)
