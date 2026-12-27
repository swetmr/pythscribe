"""#529 item 1 on the pip `@wasm` path: `from __future__ import annotations` at the top of a
user module must not disturb `@wasm` detection, the static check, the kernel extraction, or
the compile-on-first-call server binding.

Why this path was never broken (and must stay so): the pip path hands the compiler ONLY the
decorated def (`_static.kernel_source` = `@wasm` + the dedented def), never the module header,
and the signature/eligibility checks read annotations from the SOURCE (`ast.unparse`), not
from the runtime `__annotations__` (which `from __future__ import annotations` turns into
strings on CPython < 3.14). These SPOTs pin both facts through the SHIPPED wrapper, and the
compiler-side half (a kernel source that itself carries the directive) is pinned directly.

Anti-vacuity: each SPOT asserts the SERVER path actually ran (mode == 'server',
server_calls > 0) — a silent fallback to plain Python would pass a value-only check. The
paired negative control (`test_529_unknown_future_feature_is_refused_by_the_compiler`) goes
RED if the compiler stops validating the directive (it compiled `from __future__ import
nope` at the base commit e8708636).
"""
from __future__ import annotations

import pytest

from conftest import gate
from _jit_cache import new_jit_cache  # noqa: E402 -- THE JIT cache root authority (PYTHSCRIBE_CACHE)
from pythscribe import binding_of
from pythscribe.build import BuildError, build_kernel, find_pyths
from pythscribe.runtime import wasmtime_available

FUTURE_MODULE = '''\
"""A user module that starts the way 99 of the 104 p2w programs do."""
from __future__ import annotations

from pythscribe import wasm


@wasm
def poly(x: int, n: int) -> int:
    acc = 0
    for i in range(n):
        acc = acc * x + i
    return acc


def helper(v: Later) -> Later:  # a forward reference: legal only lazily / under the directive
    return v


class Later:
    pass
'''


def _poly_py(x, n):
    acc = 0
    for i in range(n):
        acc = acc * x + i
    return acc


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache()))
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)


def _require_toolchain():
    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(wasmtime_available(), "wasmtime-py required for the server path")


def test_529_future_annotations_module_binds_server(import_source):
    _require_toolchain()
    mod = import_source(FUTURE_MODULE, "future529")
    b = binding_of(mod.poly)
    for x, n in [(2, 10), (3, 0), (-5, 7), (7, 13)]:
        assert mod.poly(x, n) == _poly_py(x, n), (x, n)
    assert b.mode == "server", f"future-annotations module must still JIT to WASM ({b._jit_reason!r})"
    assert b.server_calls == 4
    assert mod.helper(5) == 5


def test_529_kernel_source_carrying_the_directive_compiles(tmp_path):
    """Compiler side: even a kernel SOURCE that itself starts with the directive compiles (the
    parser drops the directive before any backend sees it)."""
    _require_toolchain()
    ksrc = "from __future__ import annotations\n@wasm\ndef sq(x: int) -> int:\n    return x * x\n"
    info = build_kernel(tmp_path / "kernel.py", "sq", ksrc, quiet=True)
    assert info is not None


def test_529_unknown_future_feature_is_refused_by_the_compiler(tmp_path):
    """PAIRED NEGATIVE CONTROL: CPython refuses an unknown feature at compile time
    (`SyntaxError: future feature nope is not defined`); so must the compiler."""
    _require_toolchain()
    ksrc = "from __future__ import nope\n@wasm\ndef sq(x: int) -> int:\n    return x * x\n"
    with pytest.raises(BuildError) as ei:
        build_kernel(tmp_path / "kernel.py", "sq", ksrc, quiet=True)
    assert "future feature nope is not defined" in str(ei.value)
