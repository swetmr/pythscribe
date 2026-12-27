"""THE pip test suite's authority for the `@wasm` JIT cache root (`PYTHSCRIBE_CACHE`), plus its liveness guard.

The class it closes (a vacuous-verification hazard). The JIT cache key nests the deepest artifact file ~150 chars
below the cache root (`<ver>/crm-<16>/<optimizer id>/<sha256>/__pythscribe__/<fn>/pyths-runtime/<file>`). A root
under pytest's `tmp_path` (long node names) passes Windows MAX_PATH (260) on a host without long-path support: the
publish "failed verification" and the kernel ran as the CPython body. A test that compares values then compared
CPython with CPython and passed (27/30 freeze-gate kernels, `test_handlers_run_on_the_server_lane`, NC51 in #493a).

The authority, three parts:
  1. ROOTS. Every pip test's JIT cache root comes from here: a short per-process base
     (`%TEMP%/pjc/<6 hex>`, or `PYTHSCRIBE_TEST_JIT_BASE/<6 hex>`) refused past `MAX_ROOT_CHARS`, with
     `session_jit_cache()` (the suite default, set once per test by the autouse fixture) and `new_jit_cache()`
     (a fresh, empty root for a test that needs its own cold cache). No test builds a cache root from
     `tmp_path` any more; the env-var contract (`PYTHSCRIBE_CACHE`) is unchanged.
  2. LIVENESS, every test (host-independent). The guard wraps the decorator's one JIT cache step
     (`decorators._compile_to_cache`). A compile whose cache root is longer than `MAX_ROOT_CHARS` fails the test
     (it would demote on some Windows host even where it does not demote here), and so does a compile the product
     attributed to path length (`decorators.CACHE_PATH_TOO_LONG` in the raised error).
  3. LIVENESS, every test (the cause-independent leg, review r1 S1). A kernel whose JIT step ended in the
     `toolchain-failure` fallback (any cause: a path, a planted verifier refusal, a broken compiler, an
     unwritable cache) fails the test, unless the test says it means it with
     `@pytest.mark.jit_toolchain_failure_expected`. A value-only test therefore cannot pass on the CPython body
     for a NON-path cause either. (A `[cache-path-too-long]` reason is left to the part-2 leg, which owns its
     own opt-out.) `not-compilable` (the kernel's own verdict) and the explicit opt-outs are not this leg's.
  4. LIVENESS, `@pytest.mark.compiled_lane` tests. The test fails unless at least one resolution record ran on the
     `wasm` lane and no record fell back for an UNINTENDED compile/bind cause (`FALLBACK_REASONS` minus the
     opt-outs). This leg does not read the path marker, so it holds even if the product diagnosis regresses.

A test that deliberately drives a deep root (the paired controls) carries `@pytest.mark.jit_cache_deep_root_expected`.
The guard sees in-process compiles only; a test that spawns a child builds the child's environment with
`child_env(root)`: an authority root AND `PYTHONPATH=<repo>`, so the child imports the package under test (this
checkout), never whichever `pythscribe` the interpreter would otherwise resolve (an editable install elsewhere).
"""
from __future__ import annotations

import atexit
import itertools
import os
import secrets
import shutil
import tempfile
import threading
from pathlib import Path

import pytest

# The deepest JIT artifact file sits ~150 chars + the kernel name below the root; 80 leaves 259 - 80 - 150 = 29 chars
# of kernel name + runtime file name before MAX_PATH.
MAX_ROOT_CHARS = 80
BASE_ENV = "PYTHSCRIBE_TEST_JIT_BASE"
DEEP_ROOT_MARK = "jit_cache_deep_root_expected"
COMPILED_LANE_MARK = "compiled_lane"
TOOLCHAIN_FAILURE_MARK = "jit_toolchain_failure_expected"
TOOLCHAIN_FAILURE = "toolchain-failure"
HERE = Path(__file__).resolve().parent  # tests/pythscribe (the suite helpers)
REPO = HERE.parents[1]  # the checkout whose `pythscribe` package is under test

_LOCK = threading.Lock()
_BASE: Path | None = None
_COUNTER = itertools.count()


def _rmtree(d: Path) -> None:
    p = os.path.abspath(str(d))
    if os.name == "nt" and not p.startswith("\\\\"):
        p = "\\\\?\\" + p  # a paired control's deep root sits below the base: remove it past MAX_PATH too
    shutil.rmtree(p, ignore_errors=True)


def check_root(root: Path | str) -> Path:
    """Refuse a cache root longer than `MAX_ROOT_CHARS` (the one length rule both the roots and the guard use)."""
    p = Path(os.path.abspath(str(root)))
    if len(str(p)) > MAX_ROOT_CHARS:
        raise RuntimeError(f"JIT cache root {p} is {len(str(p))} chars, over MAX_ROOT_CHARS={MAX_ROOT_CHARS}: under it "
                           f"the deepest artifact passes Windows MAX_PATH. Take the root from tests/pythscribe/_jit_cache.py "
                           f"(new_jit_cache()), or set {BASE_ENV} to a shorter base directory")
    return p


def jit_cache_base() -> Path:
    """The short per-process base (created once, removed at exit)."""
    global _BASE
    with _LOCK:
        if _BASE is None:
            parent = Path(os.environ.get(BASE_ENV, "").strip() or Path(tempfile.gettempdir()) / "pjc")
            parent.mkdir(parents=True, exist_ok=True)
            while True:
                d = parent / secrets.token_hex(3)
                try:
                    d.mkdir()
                    break
                except FileExistsError:
                    continue
            try:
                check_root(d / "000-tag")  # the base must leave room for a numbered, tagged root below it
            except RuntimeError:
                _rmtree(d)
                raise
            _BASE = Path(os.path.abspath(str(d)))
            atexit.register(_rmtree, _BASE)
        return _BASE


def new_jit_cache(tag: str = "") -> Path:
    """A fresh, empty, short JIT cache root (one per call), for a test that needs its own cold cache."""
    name = f"{next(_COUNTER)}-{tag}" if tag else str(next(_COUNTER))
    d = check_root(jit_cache_base() / name)
    d.mkdir()
    return d


def session_jit_cache() -> Path:
    """The suite-default root: shared by every test of this process that does not take its own."""
    d = jit_cache_base() / "s"
    d.mkdir(exist_ok=True)
    return d


def child_env(root: Path | str | None = None, *, base: dict | None = None, **extra: str) -> dict:
    """THE environment for a subprocess that imports `pythscribe` (review r1 S2): `PYTHSCRIBE_CACHE` is an authority
    root (`root`, checked; default a fresh `new_jit_cache("child")`) and `PYTHONPATH` starts with this checkout
    (then the suite helpers, then any inherited entries), so the child tests THIS package -- not an editable install
    of another checkout (its own, possibly stale, bundled `pyths`). `extra` is applied last."""
    env = (os.environ if base is None else base).copy()
    env["PYTHSCRIBE_CACHE"] = str(check_root(root if root is not None else new_jit_cache("child")))
    inherited = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
    env["PYTHONPATH"] = os.pathsep.join([str(REPO), str(HERE), *inherited])
    env.update(extra)
    return env


REPORT_ENV = "PYTHSCRIBE_TEST_JIT_REPORT"  # measurement only: a JSONL file of every guarded compile (never a skip)


def _report(nodeid: str, name: str, root: str, outcome: str) -> None:
    path = os.environ.get(REPORT_ENV, "").strip()
    if not path:
        return
    import json

    with _LOCK, open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"test": nodeid, "kernel": name, "root_len": len(root), "outcome": outcome}) + "\n")


class LaneGuard:
    """Collects the liveness violations of one test (see the module docstring, parts 2 and 3)."""

    def __init__(self, *, allow_deep_root: bool = False, require_compiled: bool = False,
                 allow_toolchain_failure: bool = False, monkeypatch=None, nodeid: str = "?"):
        self.allow_deep_root, self.require_compiled, self.nodeid = allow_deep_root, require_compiled, nodeid
        self.allow_toolchain_failure = allow_toolchain_failure
        self._mp = monkeypatch  # given: the wrapper is undone LIFO with the test's own patches (never leaks)
        self.events: list[str] = []
        self.records: list | None = None
        self._obs = None
        self._orig = None

    def __enter__(self) -> "LaneGuard":
        from pythscribe import decorators as D

        self._D = D
        self._orig = orig = D._compile_to_cache
        guard = self

        def guarded(name, sha, ksrc):
            root = os.path.abspath(str(D._jit_cache_root()))
            if not guard.allow_deep_root and len(root) > MAX_ROOT_CHARS:
                guard.events.append(f"`{name}` compiled under a {len(root)}-char JIT cache root ({root}), over "
                                    f"MAX_ROOT_CHARS={MAX_ROOT_CHARS}")
            outcome = "compiled"
            try:
                return orig(name, sha, ksrc)
            except D.CachePathTooLong as e:
                outcome = "path-demoted"
                if not guard.allow_deep_root:
                    guard.events.append(f"`{name}` ran as Python: {e}")
                raise
            except BaseException as e:
                outcome = f"failed:{type(e).__name__}"
                raise
            finally:
                _report(guard.nodeid, name, root, outcome)

        guarded.__wrapped__ = orig
        self._orig_sf = orig_sf = D._set_fallback

        def guarded_set_fallback(binding, reason):
            # part 3: the ONE place every fallback code is set -- so every `toolchain-failure` arm is seen
            if reason == TOOLCHAIN_FAILURE and not guard.allow_toolchain_failure:
                why = str(getattr(binding, "_jit_reason", "") or "")
                if D.CACHE_PATH_TOO_LONG not in why:  # the part-2 leg owns (and opts out) the path cause
                    guard.events.append(
                        f"`{getattr(binding, 'name', '?')}` fell back [reason={TOOLCHAIN_FAILURE}] for an unintended "
                        f"cause ({why or 'no reason recorded'}); a test that drives this on purpose carries "
                        f"@pytest.mark.{TOOLCHAIN_FAILURE_MARK}")
            return orig_sf(binding, reason)

        guarded_set_fallback.__wrapped__ = orig_sf
        if self._mp is not None:
            self._mp.setattr(D, "_compile_to_cache", guarded)
            self._mp.setattr(D, "_set_fallback", guarded_set_fallback)
        else:
            D._compile_to_cache = guarded
            D._set_fallback = guarded_set_fallback
        if self.require_compiled:
            self._obs = D.observe_records()
            self.records = self._obs.__enter__()
        return self

    def __exit__(self, *exc) -> None:
        if self._mp is None and getattr(self._D._compile_to_cache, "__wrapped__", None) is self._orig:
            self._D._compile_to_cache = self._orig
        if self._mp is None and getattr(self._D._set_fallback, "__wrapped__", None) is self._orig_sf:
            self._D._set_fallback = self._orig_sf
        if self._obs is not None:
            self._obs.__exit__(*exc)

    def violations(self) -> list[str]:
        out = list(self.events)
        if self.require_compiled:
            D = self._D
            unintended = D.FALLBACK_REASONS - D.FALLBACK_OPT_OUT_REASONS
            recs = self.records or []
            bad = sorted({f"{r['kernel']} [reason={r['reason']}]" for r in recs if r["reason"] in unintended})
            if bad:
                out.append(f"a compiled_lane test's kernel fell back for an unintended cause: {bad}")
            if not any(r["lane"] == "wasm" for r in recs):
                out.append(f"a compiled_lane test made no `wasm`-lane call ({len(recs)} resolution records)")
        return out


@pytest.fixture(autouse=True)
def _jit_cache_authority(request):
    """Every pip test: the JIT cache root comes from this module, and the liveness guard runs.

    Its patches (the env root, the guard's wrappers) live on the fixture's OWN `MonkeyPatch`, never on the test's
    `monkeypatch` fixture: a test that calls `monkeypatch.undo()` mid-body (a7a O1, #493a E.13, ...) would otherwise
    drop the root back to the user's real `~/.cache` and unwrap the guard for the rest of that test."""
    mp = pytest.MonkeyPatch()
    mp.setenv("PYTHSCRIBE_CACHE", str(session_jit_cache()))
    node = request.node
    try:
        guard = LaneGuard(allow_deep_root=node.get_closest_marker(DEEP_ROOT_MARK) is not None,
                          require_compiled=node.get_closest_marker(COMPILED_LANE_MARK) is not None,
                          allow_toolchain_failure=node.get_closest_marker(TOOLCHAIN_FAILURE_MARK) is not None,
                          monkeypatch=mp, nodeid=node.nodeid)
        guard.__enter__()
    except ImportError:  # a test of a broken/absent install: nothing to guard
        try:
            yield
        finally:
            mp.undo()
        return
    try:
        yield
    finally:
        guard.__exit__(None, None, None)
        mp.undo()
    problems = guard.violations()
    if problems:
        pytest.fail("JIT cache liveness: " + " | ".join(problems), pytrace=False)


@pytest.fixture
def jit_cache(monkeypatch) -> Path:
    """A fresh, short JIT cache root, set as PYTHSCRIBE_CACHE for this test (the `tmp_path / "jit"` replacement)."""
    d = new_jit_cache()
    monkeypatch.setenv("PYTHSCRIBE_CACHE", str(d))
    return d


def pytest_configure(config) -> None:
    config.addinivalue_line("markers", f"{COMPILED_LANE_MARK}: the test must run at least one kernel on the compiled "
                                       "(wasm) lane, with no unintended compile/bind fallback (tests/pythscribe/_jit_cache.py)")
    config.addinivalue_line("markers", f"{DEEP_ROOT_MARK}: the test deliberately compiles under a deep JIT cache root "
                                       "(a paired control); the root-length and path-demotion liveness checks are off")
    config.addinivalue_line("markers", f"{TOOLCHAIN_FAILURE_MARK}: the test deliberately drives a `@wasm` kernel into "
                                       "the `toolchain-failure` fallback (a broken compiler/cache/verifier control); the "
                                       "cause-independent fallback liveness check is off (tests/pythscribe/_jit_cache.py)")
