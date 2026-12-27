"""The JIT cache root authority (`_jit_cache.py`) and the product's MAX_PATH diagnosis, with their paired controls.

Class: a `@wasm` kernel whose JIT cache entry passes Windows MAX_PATH ran as the CPython body ("published artifact
failed verification"), so a value-only test compared CPython with CPython and passed. Two halves close it:
  * product (`decorators._raise_if_path_overflow`): the fallback, its code (`toolchain-failure`) and the never-raise
    contract are unchanged; the reason text now carries `[cache-path-too-long]` and names the fix. Mutant:
    `PYTHSCRIBE_TEST_FAULT=cache_path_diag_off`.
  * tests (`_jit_cache.py`): every root is short (refused past `MAX_ROOT_CHARS`), and the autouse guard fails a test
    whose compile used a long root or was demoted by path length, and (r1 S1, any cause) a kernel that fell back
    `toolchain-failure` unless the test carries `@pytest.mark.jit_toolchain_failure_expected`;
    `@pytest.mark.compiled_lane` also requires a `wasm`-lane call and no unintended fallback.
  * children (`child_env`, r1 S2): a subprocess imports THIS checkout's package, never another install.
Paired controls: a forced deep root goes RED (product marker, guard, and the end-to-end conftest wiring); the short
root goes GREEN on the same kernel; an UNMARKED value-only test whose kernel fell back for a NON-path cause goes RED
end to end (the r1 drill-C arm); a child without `child_env` imports a planted shadow package, with it the checkout.
"""
from __future__ import annotations

import functools
import logging
import math
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from conftest import gate, import_module_from
from _jit_cache import (COMPILED_LANE_MARK, DEEP_ROOT_MARK, MAX_ROOT_CHARS, TOOLCHAIN_FAILURE_MARK, LaneGuard,
                        check_root, child_env, jit_cache_base, new_jit_cache, session_jit_cache)

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
from pythscribe.decorators import _win_long_paths_enabled  # noqa: E402

# MAX_PATH bites only on Windows without long-path support (the host the class was found on)
WINDOWS = os.name == "nt" and not _win_long_paths_enabled()
MAX_PATH = 260
# The two deep-root arms (both must carry the marker), DERIVED from this host's key shape (review r1 S4), never
# hard-coded: `depth` = root -> the deepest PUBLISHED file (`jit_cache_key_dir`'s length below the root, which moves
# with COMPILER_VERSION, the CORE-MATH segment and the optimizer key `none` / `wasm-opt_<ver>`, plus the artifact
# layout below the key). The publish verification fails from root = MAX_PATH - depth; the PRIVATE build (a short
# mkdtemp name where the 64-char sha goes) keeps working ~45 chars further (observed 2026-10-22: depth 141, publish
# fails at 119..~160, the build from ~165). So PUBLISH sits 15 chars inside the publish window and BUILD 80 chars
# past its start (well inside the build-failure arm, and still a creatable directory).
PUBLISH_MARGIN, BUILD_MARGIN = 15, 80


def _req():
    from pythscribe.build import BuildError, find_pyths
    from pythscribe.runtime import wasmtime_available

    try:
        find_pyths()
    except BuildError as e:
        gate(False, f"pyths compiler required ({e})")
    gate(wasmtime_available(), "wasmtime-py required for the server path")


def deep_root(length: int) -> Path:
    """A cache root of exactly `length` chars, below the short base (so the base's cleanup removes it)."""
    root = str(new_jit_cache("deep"))
    while len(root) < length:
        root = os.path.join(root, "d" * min(60, length - len(root) - 1))
    assert len(root) == length
    os.makedirs(root)
    return Path(root)


def _kernel(tag: str):
    """A distinct (per tag) eligible kernel: distinct source -> distinct sha -> its own once-per-process WARNING."""
    d = new_jit_cache(f"k{tag}")
    p = d / f"jk_{tag}.py"
    p.write_text(f"from pythscribe import wasm\nimport math\n\n@wasm\ndef f(x: float) -> float:\n"
                 f"    # kernel {tag}\n    return math.sin(x) * 2.0 + {len(tag)}.0\n", encoding="utf-8")
    m = import_module_from(p, f"jk_{tag}")
    return m.f, math.sin(1.0) * 2.0 + len(tag)


@functools.lru_cache(maxsize=None)
def _key_depth() -> int:
    """root -> the deepest published file of the `f` kernel, measured by one compile under a short root."""
    from pythscribe import binding_of
    from pythscribe.build.optimizer import resolve_wasm_opt
    from pythscribe.decorators import jit_cache_key_dir

    root = new_jit_cache("geom")
    old = os.environ.get("PYTHSCRIBE_CACHE")
    os.environ["PYTHSCRIBE_CACHE"] = str(root)
    try:
        f, want = _kernel("geom")
        assert f(1.0) == want
        b = binding_of(f)
        assert b.mode == "server", f"the geometry kernel must compile under a short root ({b._jit_reason})"
        keyed = jit_cache_key_dir(b.source_sha256, resolve_wasm_opt().id)
        files = [os.path.join(dp, n) for dp, _, ns in os.walk(keyed) for n in ns]
        assert files, keyed
        return max(len(x) for x in files) - len(str(root))
    finally:
        if old is None:
            os.environ.pop("PYTHSCRIBE_CACHE", None)
        else:
            os.environ["PYTHSCRIBE_CACHE"] = old


def deep_len(kind: str) -> int:
    """The deep-root length of one arm (`publish` / `build`), from the measured key depth (review r1 S4)."""
    return MAX_PATH - _key_depth() + {"publish": PUBLISH_MARGIN, "build": BUILD_MARGIN}[kind]


@pytest.fixture
def jit_on(monkeypatch):
    _req()
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
    monkeypatch.delenv("PYTHSCRIBE_TEST_FAULT", raising=False)


# ---------------------------------------------------------------------------------------------- the roots
def test_roots_are_short_fresh_and_distinct():
    a, b = new_jit_cache(), new_jit_cache("x")
    assert a != b and a.is_dir() and b.is_dir() and not any(a.iterdir())
    for r in (a, b, session_jit_cache(), jit_cache_base()):
        assert len(str(r)) <= MAX_ROOT_CHARS, r
        assert str(r).startswith(str(jit_cache_base()))


def test_check_root_refuses_a_long_root():
    """Negative control of the length rule: one char past the limit is refused, the limit itself is not."""
    base = str(jit_cache_base())
    ok = base + os.sep + "a" * (MAX_ROOT_CHARS - len(base) - 1)
    assert len(ok) == MAX_ROOT_CHARS and check_root(ok)
    with pytest.raises(RuntimeError, match="MAX_ROOT_CHARS"):
        check_root(ok + "a")


def test_the_suite_default_root_is_the_authority():
    """The autouse fixture sets the default: a test that takes no root of its own runs under the session root."""
    assert os.environ["PYTHSCRIBE_CACHE"] == str(session_jit_cache())


def test_the_authority_survives_a_test_monkeypatch_undo(monkeypatch):
    """A test that calls `monkeypatch.undo()` mid-body keeps the authority root AND the guard: the fixture patches
    on its own MonkeyPatch. (RED when the fixture shares the test's `monkeypatch`: the root falls back to the
    user's ~/.cache and `_compile_to_cache` / `_set_fallback` are unwrapped, as #493a's E.13 test showed.)"""
    import pythscribe.decorators as D

    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(new_jit_cache("own")))
    monkeypatch.undo()
    assert os.environ.get("PYTHSCRIBE_CACHE") == str(session_jit_cache())
    assert getattr(D._compile_to_cache, "__wrapped__", None) is not None
    assert getattr(D._set_fallback, "__wrapped__", None) is not None


# ---------------------------------------------------------------------------------------------- the product diagnosis
@pytest.mark.skipif(not WINDOWS, reason="needs Windows without long-path support (MAX_PATH)")
@pytest.mark.jit_cache_deep_root_expected
@pytest.mark.parametrize("kind", ["publish", "build"], ids=["publish-verify", "build-os206"])
def test_deep_root_falls_back_with_the_path_reason(jit_on, monkeypatch, caplog, kind):
    depth = deep_len(kind)
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(deep_root(depth)))
    from pythscribe import binding_of
    from pythscribe.decorators import CACHE_PATH_TOO_LONG

    f, want = _kernel(f"deep{depth}")
    with caplog.at_level(logging.WARNING, logger="pythscribe"):
        assert f(1.0) == want  # the never-raise contract: the CPython body's value
    b = binding_of(f)
    assert b.mode == "fallback" and b.python_calls == 1 and b.server_calls == 0
    assert b.fallback_reason == "toolchain-failure"  # the A.14 code is unchanged
    assert f"[{CACHE_PATH_TOO_LONG}]" in b._jit_reason and "PYTHSCRIBE_CACHE" in b._jit_reason, b._jit_reason
    warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(CACHE_PATH_TOO_LONG in w and "[reason=toolchain-failure]" in w for w in warned), warned


@pytest.mark.skipif(not WINDOWS, reason="needs Windows without long-path support (MAX_PATH)")
@pytest.mark.jit_cache_deep_root_expected
@pytest.mark.jit_toolchain_failure_expected
@pytest.mark.parametrize("kind", ["publish", "build"], ids=["publish-verify", "build-os206"])
def test_control_diag_off_mutant_loses_the_path_reason(jit_on, monkeypatch, kind):
    """RED as required: with the diagnosis removed the same deep root falls back with the SAME code but no
    path reason (so the marker is load-bearing, and the diagnosis changes only the text)."""
    depth = deep_len(kind)
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(deep_root(depth)))
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "cache_path_diag_off")
    from pythscribe import binding_of
    from pythscribe.decorators import CACHE_PATH_TOO_LONG

    f, want = _kernel(f"mut{depth}")
    assert f(1.0) == want
    b = binding_of(f)
    assert b.mode == "fallback" and b.fallback_reason == "toolchain-failure"
    assert CACHE_PATH_TOO_LONG not in b._jit_reason, b._jit_reason


@pytest.mark.jit_toolchain_failure_expected
def test_control_no_false_path_attribution(jit_on, monkeypatch):
    """A verification failure that is NOT about length (short root, the verifier refuses) keeps the old text."""
    import pythscribe.decorators as D
    from pythscribe import binding_of
    from pythscribe.artifacts import ArtifactError

    def refuse(*a, **k):
        raise ArtifactError("planted: not a path-length failure")

    monkeypatch.setattr(D, "verify", refuse)
    f, want = _kernel("nopath")
    assert f(1.0) == want
    b = binding_of(f)
    assert b.fallback_reason == "toolchain-failure"
    assert "failed verification" in b._jit_reason and D.CACHE_PATH_TOO_LONG not in b._jit_reason, b._jit_reason


def test_short_root_compiles_the_same_kernel(jit_on, jit_cache):
    """The GREEN twin of the deep-root SPOT: the authority's root runs the kernel on the compiled lane."""
    from pythscribe import binding_of

    f, want = _kernel("short")
    assert f(1.0) == want
    b = binding_of(f)
    assert b.mode == "server" and b.server_calls == 1 and b.python_calls == 0 and b.fallback_reason is None


# ---------------------------------------------------------------------------------------------- the guard (in-process)
def _guarded_call(tag: str, *, require_compiled: bool = True):
    with LaneGuard(require_compiled=require_compiled) as g:
        f, want = _kernel(tag)
        assert f(1.0) == want
    return g.violations()


@pytest.mark.skipif(not WINDOWS, reason="needs Windows without long-path support (MAX_PATH)")
@pytest.mark.jit_cache_deep_root_expected
def test_control_guard_red_on_a_deep_root(jit_on, monkeypatch):
    from pythscribe.decorators import CACHE_PATH_TOO_LONG

    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(deep_root(deep_len("publish"))))
    v = " | ".join(_guarded_call("gdeep"))
    assert CACHE_PATH_TOO_LONG in v and "MAX_ROOT_CHARS" in v, v
    assert "unintended cause" in v and "toolchain-failure" in v and "no `wasm`-lane call" in v, v


@pytest.mark.skipif(not WINDOWS, reason="needs Windows without long-path support (MAX_PATH)")
@pytest.mark.jit_cache_deep_root_expected
@pytest.mark.jit_toolchain_failure_expected
def test_control_guard_compiled_lane_leg_holds_without_the_marker(jit_on, monkeypatch):
    """The compiled_lane leg does not read the product marker: with the diagnosis mutated away it still goes RED."""
    from pythscribe.decorators import CACHE_PATH_TOO_LONG

    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(deep_root(deep_len("publish"))))
    monkeypatch.setenv("PYTHSCRIBE_TEST_FAULT", "cache_path_diag_off")
    v = " | ".join(_guarded_call("gmut"))
    assert CACHE_PATH_TOO_LONG not in v and "unintended cause" in v and "no `wasm`-lane call" in v, v


@pytest.mark.jit_cache_deep_root_expected
def test_control_guard_red_on_a_long_root_that_did_not_demote(jit_on, monkeypatch):
    """Host-independent leg: a root over MAX_ROOT_CHARS fails even where this host still compiles under it
    (Linux, or a root just short of the MAX_PATH window), because another host would demote it."""
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(deep_root(MAX_ROOT_CHARS + 20)))
    v = _guarded_call("glong", require_compiled=False)
    assert len(v) == 1 and "over MAX_ROOT_CHARS" in v[0], v


def test_control_guard_green_on_the_short_root(jit_on, jit_cache):
    assert _guarded_call("gshort") == []


def _plant_nonpath_refusal(monkeypatch) -> None:
    """A NON-path cache failure on a short root: the verifier refuses (the r1 drill-C/D cause)."""
    import pythscribe.decorators as D
    from pythscribe.artifacts import ArtifactError

    def refuse(*a, **k):
        raise ArtifactError("planted: not a path-length failure")

    monkeypatch.setattr(D, "verify", refuse)


@pytest.mark.jit_toolchain_failure_expected
def test_control_guard_red_on_a_nonpath_toolchain_failure(jit_on, jit_cache, monkeypatch):
    """r1 S1, in process: the cause-independent leg fails a value-only (not compiled_lane) kernel that fell back
    `toolchain-failure` for a non-path cause; the same guard with the opt-out is GREEN on the same failure."""
    _plant_nonpath_refusal(monkeypatch)
    v = " | ".join(_guarded_call("gnp", require_compiled=False))
    assert "fell back [reason=toolchain-failure] for an unintended cause" in v and "failed verification" in v, v
    with LaneGuard(allow_toolchain_failure=True) as g:
        f, want = _kernel("gnp2")
        assert f(1.0) == want
    assert g.violations() == [], g.violations()


# ---------------------------------------------------------------------------------------------- end to end (conftest wiring)
INNER = '''
import math, os, importlib.util, pytest

@pytest.mark.{mark}
def test_inner(monkeypatch):
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
    root = os.environ.get("INNER_ROOT")
    if root:
        monkeypatch.setenv("PYTHSCRIBE_CACHE", root)
    spec = importlib.util.spec_from_file_location("inner_k", os.environ["INNER_KERNEL"])
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.f(1.0) == math.sin(1.0) * 2.0 + 7.0
'''


def _inner_run(root: Path | None, body: str | None = None) -> subprocess.CompletedProcess:
    d = new_jit_cache("inner")
    (d / "test_inner_lane.py").write_text(body if body is not None else INNER.format(mark=COMPILED_LANE_MARK),
                                          encoding="utf-8")
    k = d / "inner_k.py"
    k.write_text("from pythscribe import wasm\nimport math\n\n@wasm\ndef f(x: float) -> float:\n"
                 "    return math.sin(x) * 2.0 + 7.0\n", encoding="utf-8")
    env = os.environ | {"INNER_KERNEL": str(k),
           "PYTHONPATH": os.pathsep.join([str(HERE), str(REPO), os.environ.get("PYTHONPATH", "")])}
    env.pop("INNER_ROOT", None)
    env.pop("PYTHSCRIBE_CACHE", None)
    if root is not None:
        env["INNER_ROOT"] = str(root)
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "_jit_cache", "-p", "no:cacheprovider",
                           "--rootdir", str(d), str(d / "test_inner_lane.py")],
                          cwd=str(d), env=env, capture_output=True, text=True, timeout=600)


@pytest.mark.skipif(not WINDOWS, reason="needs Windows without long-path support (MAX_PATH)")
@pytest.mark.jit_cache_deep_root_expected
def test_control_end_to_end_compiled_lane_test_red_on_a_deep_root(jit_on):
    """A `compiled_lane` test whose value assertion PASSES (CPython == CPython) is failed by the wiring."""
    from pythscribe.decorators import CACHE_PATH_TOO_LONG

    r = _inner_run(deep_root(deep_len("publish")))
    out = r.stdout + r.stderr
    assert r.returncode != 0, out
    assert "JIT cache liveness" in out and CACHE_PATH_TOO_LONG in out and "1 passed" in out and "1 error" in out, out


def test_control_end_to_end_compiled_lane_test_green_on_the_default_root(jit_on):
    r = _inner_run(None)
    assert r.returncode == 0, r.stdout + r.stderr


INNER_NONPATH = '''
import math, os, importlib.util, pytest
from pythscribe.artifacts import ArtifactError
import pythscribe.decorators as D

DECORATOR
def test_inner(monkeypatch):
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)

    def refuse(*a, **k):
        raise ArtifactError("planted: not a path-length failure")

    monkeypatch.setattr(D, "verify", refuse)
    spec = importlib.util.spec_from_file_location("inner_k", os.environ["INNER_KERNEL"])
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.f(1.0) == math.sin(1.0) * 2.0 + 7.0  # value-only: the CPython body gives the same value
'''


def test_control_end_to_end_unmarked_value_only_nonpath_fallback_red(jit_on):
    """r1 S1, the reviewer's drill C: an UNMARKED, value-only test (no compiled_lane) whose kernel fell back for a
    NON-path cause (short root, the verifier refuses) used to PASS (CPython == CPython). Now RED by the wiring."""
    r = _inner_run(None, body=INNER_NONPATH.replace("DECORATOR", ""))
    out = r.stdout + r.stderr
    assert r.returncode != 0, out
    assert "JIT cache liveness" in out and "fell back [reason=toolchain-failure] for an unintended cause" in out, out
    assert "1 passed" in out and "1 error" in out, out


def test_control_end_to_end_marked_nonpath_fallback_green(jit_on):
    """The GREEN twin: the same failure under the explicit opt-out marker passes (a deliberate failure control)."""
    r = _inner_run(None, body=INNER_NONPATH.replace("DECORATOR", f"@pytest.mark.{TOOLCHAIN_FAILURE_MARK}"))
    assert r.returncode == 0, r.stdout + r.stderr


# ---------------------------------------------------------------------------------------------- children (r1 S2)
PKG_PROBE = "import os, pythscribe; print('PKG ' + os.path.abspath(pythscribe.__file__))"


def _child_pkg(env: dict) -> str:
    cwd = new_jit_cache("cwd")  # not the repo: the child must not find the package through its cwd
    r = subprocess.run([sys.executable, "-c", PKG_PROBE], cwd=str(cwd), env=env, capture_output=True, text=True,
                       timeout=300)
    line = next((ln for ln in r.stdout.splitlines() if ln.startswith("PKG ")), None)
    assert line, r.stdout + r.stderr
    return line[4:]


def _shadow_package() -> Path:
    """A planted `pythscribe` package (stands in for an editable install of ANOTHER checkout)."""
    d = new_jit_cache("shadow")
    (d / "pythscribe").mkdir()
    (d / "pythscribe" / "__init__.py").write_text("SHADOW = True\n", encoding="utf-8")
    return d


def _is_checkout(pkg: str) -> bool:
    return os.path.normcase(pkg) == os.path.normcase(str(REPO / "pythscribe" / "__init__.py"))


def test_child_env_child_imports_the_checkout():
    """SPOT: a child spawned with `child_env` imports THIS checkout's `pythscribe` (the package under test)."""
    pkg = _child_pkg(child_env())
    assert _is_checkout(pkg), pkg


def test_control_child_without_child_env_imports_a_shadow():
    """RED as required: without `child_env`, whatever `pythscribe` the interpreter resolves first wins -- here a planted
    shadow on PYTHONPATH (the stale editable install of another checkout, in the r1 cofc failures)."""
    shadow = _shadow_package()
    env = os.environ | dict(PYTHONPATH=str(shadow))
    pkg = _child_pkg(env)
    assert not _is_checkout(pkg) and os.path.normcase(pkg).startswith(os.path.normcase(str(shadow))), pkg


def test_child_env_beats_a_shadowing_install():
    """GREEN twin of the control: the SAME shadow inherited on PYTHONPATH loses to `child_env`'s checkout entry."""
    shadow = _shadow_package()
    pkg = _child_pkg(child_env(base=os.environ | dict(PYTHONPATH=str(shadow))))
    assert _is_checkout(pkg), pkg
