"""A.4 A4-E (plan E-3b / E-3c): try / except in a STRING function, through the shipped scalar `@wasm` path (pip,
wasmtime) against CPython -- the str raise sites inside a try body branch to the handler (PLAN_445's primitive), nothing
after the site runs (a loop, an accumulation, a store), an unmatched raise propagates, and the str-kernel-only handler
name `AttributeError` is admitted while a user `raise AttributeError` stays refused (only the engine's missing-slot
cells raise code 10). Paired control: `no_post_call_check` / the legacy set-and-continue shape is the #445 class; here
the RED control is the CPython outcome itself on a witness whose continuation is observable (`acc` after the site).
"""
from __future__ import annotations

import pytest

from conftest import gate

SRC = '''
from pythscribe import wasm


@wasm
def idx_or(s: str, i: int) -> str:
    t = "?"
    try:
        t = s[i]
    except IndexError:
        t = t + "!"
    return t


@wasm
def acc_until_bad(s: str, n: int) -> str:
    acc = ""
    try:
        for i in range(n):
            acc = acc + s[i]
        return acc
    except IndexError:
        return acc + "!"


@wasm
def find_or(s: str, t: str) -> int:
    try:
        return s.index(t)
    except (ValueError, AttributeError):
        return -1


@wasm
def unmatched(s: str) -> str:
    try:
        return s[9]
    except ValueError:
        return "v"


@wasm
def raises_attr(s: str) -> str:
    if s == "":
        raise AttributeError("no")
    return s
'''


@pytest.fixture
def mod(import_source, monkeypatch, tmp_path):
    from _jit_cache import new_jit_cache

    from pythscribe.build import BuildError, find_pyths
    from pythscribe.runtime import wasmtime_available

    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(wasmtime_available(), "wasmtime-py required")
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
    return import_source(SRC, "a4e_try")


def _server(fn):
    from pythscribe import binding_of

    b = binding_of(fn)
    b.ensure_compiled()
    return b


def _outcome(f, *a):
    try:
        return ("ok", f(*a))
    except Exception as e:  # noqa: BLE001
        return ("err", type(e).__name__)


CASES = [("idx_or", ("é𝔸b", 1)), ("idx_or", ("é𝔸b", 7)), ("idx_or", ("", 0)),
         ("acc_until_bad", ("aéz", 2)), ("acc_until_bad", ("aéz", 9)),
         ("find_or", ("xéy", "y")), ("find_or", ("xéy", "q")),
         ("unmatched", ("ab",)), ("unmatched", ("0123456789",))]


@pytest.mark.parametrize("name,args", CASES, ids=[f"{n}{a}" for n, a in CASES])
def test_try_in_a_str_kernel_equals_cpython_on_the_wasm_path(mod, name, args):
    fn = getattr(mod, name)
    b = _server(fn)
    assert b.mode == "server", f"`{name}` must compile to WASM (mode={b.mode}: {b.mode_reason})"
    assert _outcome(fn, *args) == _outcome(b.python_fn, *args)


def test_a_user_raise_attribute_error_stays_off_the_wasm_path(mod):
    b = _server(mod.raises_attr)
    assert b.mode != "server", "a user `raise AttributeError` in a str kernel is refused (engine cells only)"
    with pytest.raises(AttributeError):
        mod.raises_attr("")
