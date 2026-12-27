"""R-A1-6 (spine requirements; spine M4 D-M4-7): the per-row granularity warning -- ADVISORY only.

`in_per_element_loop()` walks at most `MAX_FRAMES` caller frames looking for a pinned pandas 3.0.x / polars 1.x
per-element (or per-row) dispatch frame. Its answer feeds ONE thing: a `WasmGranularityWarning`, once per function per
process, telling the user that one WASM crossing per row is the slowest configuration and how to batch it
(`engine=wasm` / `map_batches(wasm(f))`). It never changes a value or an admission decision, every exception inside it
is swallowed (a broken or patched walker means no warning, never a refusal and never a raise into the call), and it is
imported by `pythscribe/decorators.py` and `pythscribe/data/engine.py` only (lint: no module under
`pythscribe/runtime/` imports it; D-14 (5)).

The table `DISPATCH_FRAMES` is THE pinned table of V-A0-1 (`tests/pythscribe/data_engine/test_oracle_pins.py`, bound
by `test_m4_granularity.py`): a pandas refactor turns the pin RED instead of silently silencing the warning.
"""
from __future__ import annotations

import sys
import threading
import warnings
from contextlib import contextmanager
from typing import Any, Iterator

DISPATCH_FRAMES = frozenset({
    ("pandas.core.algorithms", "map_array"),            # Series.map / Series.apply / DataFrame.map / Categorical.map
    ("pandas.core.apply", "apply_series_generator"),    # DataFrame.apply(axis=1) row loop
    ("polars.series.series", "map_elements"),           # the polars map_elements Python shim
})
MAX_FRAMES = 8

# tests only: the V-A1-6 controls set this module attribute (`granularity_constant` / `granularity_never`) instead of
# an environment variable, so the per-call cost of the walker carries no environment lookup
FAULT: str | None = None
_tls = threading.local()
_LOCK = threading.Lock()
_ATTR = "_pyths_granularity_warned"


@contextmanager
def suppressed() -> Iterator[None]:
    """The engine's own CPython oracle runs (a fallback, a message re-run) call the UDF per row on purpose: no
    granularity warning inside (the engine already warns `WasmEngineFallbackWarning` where one is due)."""
    prev = getattr(_tls, "suppress", 0)
    _tls.suppress = prev + 1
    try:
        yield
    finally:
        _tls.suppress = prev


_NAMES_CACHE: list = [None, frozenset()]  # (the DISPATCH_FRAMES object, its co_name set): rebuilt if it is replaced


def in_per_element_loop(start: int = 2) -> bool:
    """True iff one of the next `MAX_FRAMES` caller frames (from `start` frames up) is a pinned dispatch frame.
    Never raises (any failure reads False: no warning). Walks nothing unless pandas or polars is imported; a frame
    is matched on its code name first (a set lookup), its module name only then."""
    try:
        mods = sys.modules
        if "pandas" not in mods and "polars" not in mods:
            return False
        if FAULT is not None:
            if FAULT == "granularity_constant":
                return True  # mutant (V-A1-6): always warns
            if FAULT == "granularity_never":
                return False  # mutant (V-A1-6): never warns
        if getattr(_tls, "suppress", 0):
            return False
        frames = DISPATCH_FRAMES
        if _NAMES_CACHE[0] is not frames:
            _NAMES_CACHE[:] = [frames, frozenset(n for _, n in frames)]
        names = _NAMES_CACHE[1]
        fr = sys._getframe(start)
        for _ in range(MAX_FRAMES):
            if fr is None:
                return False
            code_name = fr.f_code.co_name
            if code_name in names and (fr.f_globals.get("__name__"), code_name) in frames:
                return True
            fr = fr.f_back
        return False
    except Exception:  # noqa: BLE001 -- advisory: a broken walker means no warning
        return False


def warn_once(owner: Any, name: str) -> None:
    """Emit ONE `WasmGranularityWarning` for `owner` (a `WasmBinding` / `WasmUdf`) per process when called from
    inside a per-element dispatch loop. Check-once: after the warning the per-call cost is one attribute read; before
    it, two `sys.modules` lookups (nothing is walked unless pandas or polars is imported) and at most `MAX_FRAMES`
    frame hops. Swallows every exception (advisory)."""
    try:
        if getattr(owner, _ATTR, False) or not in_per_element_loop(start=3):
            return
        with _LOCK:
            if getattr(owner, _ATTR, False):
                return
            setattr(owner, _ATTR, True)
        from .decorators import WasmGranularityWarning

        warnings.warn(
            f"`{name}` is called once per row from inside a pandas / polars per-element loop: one WASM crossing per "
            "row is the slowest configuration. Batch it: `s.map(f, engine=wasm)`, `df.apply(g, axis=1, engine=wasm)`, "
            "or `pl.col(c).map_batches(wasm(f))` (one crossing per batch).",
            WasmGranularityWarning, stacklevel=4)
    except Exception:  # noqa: BLE001 -- advisory
        return


def reset(owner: Any) -> None:
    """Tests only: forget that `owner` already warned."""
    try:
        delattr(owner, _ATTR)
    except AttributeError:
        pass
