"""E3 r2 B3 / r3 B4: THE no-silent-fallback guard of the pip test suite (every test under tests/pythscribe).

`engine=wasm` falls back to CPython BY DEFAULT (plan §9) on a compile refusal, so an engine-vs-oracle test written
before E3 (`s.map(f, engine=wasm)` vs `s.map(f)`) would silently compare CPython with CPython the day its kernel stops
compiling -- a K2 that always refuses passes. The class is closed in ONE place: the autouse fixture in
tests/pythscribe/conftest.py runs every test inside `fallback_log()`, and a test during which the authority
(`engine.offer_fallback`) admitted ANY fallback FAILS -- unless it opts in by requesting the `allow_fallback` fixture
(the tests whose subject IS the fallback).

r3 B4: the guard is CROSS-PROCESS. `fallback_log()` points `PYTHSCRIBE_TEST_FALLBACK_LOG` (`engine.FALLBACK_LOG_ENV`)
at a fresh file for the test; the authority appends one JSON line per admitted fallback, in this process or in any
child that inherits the environment (every engine child is built by `m3_common.engine_child_env`, which carries it).
Counting at the authority, not the warning, because the warning is once per (kernel, reason) while every fallback is
counted.

r3 S1: whole-suite mutation runs. `PYTHSCRIBE_TEST_FAULT=<f> PYTHSCRIBE_TEST_FAULT_KEEP=1 pytest ...` keeps the fault
`f` -- one of `SUITE_MUTATION_FAULTS` -- through `engine_env` and into every engine child (without `KEEP` the fixture
clears a stray fault, as before). Any other fault with `KEEP=1` is refused (a typo must not run an unmutated suite).

Paired controls: `compile_always_refuses` (every K1 / K2 compile refused) turns the compile gates RED through this
guard (test_e3_r2_findings.py::test_b3_control_*, and the env-level run over tests/pythscribe/data_engine); a
generated test file run under the real conftest proves the guard FAILS a test (in-process and through a child), and
its two mutants -- no `pytest.fail`, no cross-process log -- turn that control RED (test_e3_r3_findings.py)."""
from __future__ import annotations

import atexit
import contextlib
import itertools
import json
import os
import shutil
import tempfile
from pathlib import Path

LOG_ENV = "PYTHSCRIBE_TEST_FALLBACK_LOG"  # == pythscribe.data.engine.FALLBACK_LOG_ENV (pinned by a test)
KEEP_ENV = "PYTHSCRIBE_TEST_FAULT_KEEP"
FAULT_ENV = "PYTHSCRIBE_TEST_FAULT"
SUITE_MUTATION_FAULTS = frozenset({"compile_always_refuses", "kind_annotation_ignored"})

_DIR: Path | None = None
_COUNTER = itertools.count()


def kept_fault(environ=None) -> str | None:
    """The whole-suite mutation fault to KEEP (S1), or None."""
    env = os.environ if environ is None else environ
    if env.get(KEEP_ENV, "").strip() != "1":
        return None
    f = env.get(FAULT_ENV, "").strip()
    if f and f not in SUITE_MUTATION_FAULTS:
        raise RuntimeError(f"{KEEP_ENV}=1 keeps only a whole-suite mutation fault {sorted(SUITE_MUTATION_FAULTS)}, "
                           f"not {FAULT_ENV}={f!r}")
    return f or None


def _log_dir() -> Path:
    global _DIR
    if _DIR is None:
        _DIR = Path(tempfile.mkdtemp(prefix="pfb-"))
        atexit.register(shutil.rmtree, str(_DIR), True)
    return _DIR


class FallbackCount:
    def __init__(self) -> None:
        # (udf name, entry, reason, pid) of every admitted fallback
        self.events: list[tuple[str, str, str | None, int]] = []

    def verdict(self) -> str | None:
        if not self.events:
            return None
        here = os.getpid()
        shown = ", ".join(f"`{n}` at `{e}` ({r})" + ("" if pid == here else f" in a child process (pid {pid})")
                          for n, e, r, pid in self.events[:5])
        return (f"{len(self.events)} engine=wasm call(s) silently ran on the CPython oracle: {shown}; a test that "
                "proves the COMPILED path must not fall back (pass fallback=\"raise\", or request the "
                "`allow_fallback` fixture if the fallback is the test's subject)")


class FallbackLog(FallbackCount):
    """The fallbacks admitted while a test ran, in this process AND in its children (read from the log file)."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path

    def read(self) -> "FallbackLog":
        self.events = []
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    d = json.loads(line)
                    self.events.append((d.get("udf", "?"), d.get("entry"), d.get("reason"), int(d.get("pid", -1))))
        return self


@contextlib.contextmanager
def fallback_log():
    """Point THE authority's test log at a fresh file for the block (inherited by every child process)."""
    path = _log_dir() / f"{next(_COUNTER)}.jsonl"
    old = os.environ.get(LOG_ENV)
    os.environ[LOG_ENV] = str(path)
    log = FallbackLog(path)
    try:
        yield log
    finally:
        if old is None:
            os.environ.pop(LOG_ENV, None)
        else:
            os.environ[LOG_ENV] = old
        log.read()
        try:
            path.unlink()
        except FileNotFoundError:
            pass


@contextlib.contextmanager
def count_fallbacks():
    """Count every fallback THE authority admits IN THIS PROCESS while the block runs (all its callers look it up by
    name) -- a test's own local assertion; the suite guard is `fallback_log()`."""
    from pythscribe.data import engine as E

    real = E.offer_fallback
    count = FallbackCount()

    def counting(udf, e, entry, phase, **kw):
        ok = real(udf, e, entry, phase, **kw)
        if ok:
            count.events.append((getattr(udf, "name", "?"), entry, getattr(e, "reason", None), os.getpid()))
        return ok

    E.offer_fallback = counting
    try:
        yield count
    finally:
        E.offer_fallback = real
