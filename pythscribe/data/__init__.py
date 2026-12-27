"""The data-engine boundary (v0.2.10 spine, requirements A2): pure Python, no import-time dependency
on pandas / polars / numpy / pyarrow (R-A2-13). Adapters import their library lazily."""
from __future__ import annotations


def fallback_report(*, reset: bool = False) -> list:
    """The calls of this process that `engine=wasm` ran on the CPython oracle (the default `fallback="python"`), one
    row per (function, entry, reason) with its `calls` count; `reset=True` clears it after reading. See
    `pythscribe.data.engine.fallback_report`. Importing this module still imports no engine, pandas or polars."""
    from .engine import fallback_report as _report

    return _report(reset=reset)


def run_records(*, reset: bool = False) -> list:
    """How every call of this process ended, on `@wasm` functions and on `engine=wasm` alike: one row per (function,
    entry, ended, key) with its `calls`, `discarded_attempts` and `diagnostic_runs`; `reset=True` clears it after
    reading. See `pythscribe.decorators.run_records`."""
    from ..decorators import run_records as _records

    return _records(reset=reset)


def _engine_present() -> bool:
    """STRUCTURAL probe (R-A2-5c r14): has the engine module landed in the installed package? Keyed
    on the module symbol, never a filename. Fails CLOSED: any exception reads True, so the gate
    conjunct `(not _engine_present()) or (_engine_probe() and _column_mark_probe())` then demands
    the two working probes instead of passing vacuously."""
    try:
        import importlib.util

        return importlib.util.find_spec("pythscribe.data.engine") is not None
    except Exception:
        return _test_fault() != "engine_present_fail_open"  # (mutant V-XU5-3: an exception reads False)


def _test_fault() -> str | None:
    """The test-build fault name, raw (`runtime.status._fault_env`: None in a release build, never raises), read
    lazily so this module keeps no import-time dependency."""
    from ..runtime.status import _fault_env

    return _fault_env()


def _engine_probe() -> bool:
    """FUNCTIONAL probe (R-A2-5c): True iff `pythscribe.data.engine` imports and the `wasm` object
    exposes a callable `__pandas_udf__`. Any exception gives False."""
    try:
        stuck = _test_fault()  # (mutants V-XU5-3 engine-probe-stuck: a constant, whatever the engine does)
        if stuck in ("engine_probe_stuck_false", "engine_probe_stuck_true"):
            return stuck == "engine_probe_stuck_true"
        import importlib

        importlib.import_module("pythscribe.data.engine")
        from pythscribe import wasm

        return callable(getattr(wasm, "__pandas_udf__", None))
    except Exception:
        return False
