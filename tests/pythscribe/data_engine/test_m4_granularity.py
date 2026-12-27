"""Spine M4 R-A1-6 / V-A1-6 (plans/PLAN_spine_M4.md D-M4-7): the per-row granularity warning is CONDITIONAL and
ADVISORY. `df.apply(k, axis=1)` with a `@wasm` `k` and no engine -> exactly 1 `WasmGranularityWarning` (>= 3 rows);
`engine=wasm` -> 0; a user loop calling `k` directly -> 0; pandas' empty-axis probe -> 0. The walker's frame table is
THE V-A0-1 pinned table (bound here), it is imported by `decorators.py` and `data/engine.py` only (lint, with a
planted-import control), and a broken walker means no warning, never a raise.

Controls: `granularity_never` (RED on the no-engine arm), `granularity_constant` (RED on the direct-loop arm), and
the V-A0-2 perturbation (one pinned frame dropped -> the no-engine arm RED).
"""
from __future__ import annotations

import ast
import warnings
from pathlib import Path

import pytest

from conftest import gate_import

pd = gate_import("pandas")

import m4_decorated as MD  # noqa: E402
import m4_kernels as K  # noqa: E402
from m3_common import engine_apply_rows, engine_env  # noqa: E402,F401
from pythscribe import granularity, wasm  # noqa: E402
from pythscribe.decorators import WasmGranularityWarning  # noqa: E402

DATA_ENGINE = Path(__file__).resolve().parent
PKG = Path(granularity.__file__).resolve().parent


def _count(fn) -> int:
    granularity.reset(MD.rowk.__pythscribe__)
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always")
        fn()
    return sum(issubclass(r.category, WasmGranularityWarning) for r in rec)


DF = lambda: pd.DataFrame({"a": [1, 2, 3, 4], "s": list("wxyz")})  # noqa: E731


def test_v_a1_6_the_warning_is_conditional(engine_env):
    df = DF()
    assert _count(lambda: df.apply(MD.rowk, axis=1)) == 1                     # the per-row loop: once
    assert _count(lambda: engine_apply_rows(df, MD.rowk, engine=wasm)) == 0        # the engine: never
    assert _count(lambda: [MD.rowk(r) for _, r in df.iterrows()]) == 0        # a direct user loop
    assert _count(lambda: df.iloc[0:0].apply(MD.rowk, axis=1)) == 0           # pandas' empty-axis probe
    assert engine_apply_rows(df, MD.rowk, engine=wasm).tolist() == df.apply(MD.rowk, axis=1).tolist()  # never a value


def test_the_warning_is_once_per_function(engine_env):
    df = DF()
    granularity.reset(MD.rowk.__pythscribe__)
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always")
        df.apply(MD.rowk, axis=1)
        df.apply(MD.rowk, axis=1)
    assert sum(issubclass(r.category, WasmGranularityWarning) for r in rec) == 1


def test_a_wasmudf_scalar_call_per_element_warns_once(engine_env):
    u = wasm(K.per_elem)
    granularity.reset(u)
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always")
        got = pd.Series([1.0, 2.0, 3.0]).map(u)  # no engine: one scalar crossing per element
    assert got.tolist() == [2.0, 4.0, 6.0]
    assert sum(issubclass(r.category, WasmGranularityWarning) for r in rec) == 1


def test_never_warning_control_is_red(engine_env, monkeypatch):
    monkeypatch.setattr(granularity, "FAULT", "granularity_never")
    assert _count(lambda: DF().apply(MD.rowk, axis=1)) == 0  # the design: 1 -> RED


def test_constant_warning_control_is_red(engine_env, monkeypatch):
    df = DF()
    monkeypatch.setattr(granularity, "FAULT", "granularity_constant")
    assert _count(lambda: [MD.rowk(r) for _, r in df.iterrows()]) == 1  # the design: 0 -> RED


def test_the_frame_table_is_the_v_a0_1_pinned_table():
    """The runtime table equals the one V-A0-1 pins against the live pandas / polars (read from the pin file's
    source: the pin module needs polars to import)."""
    tree = ast.parse((DATA_ENGINE / "test_oracle_pins.py").read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "DISPATCH_FRAMES")
    pinned = frozenset(ast.literal_eval(node.value.args[0]))
    assert granularity.DISPATCH_FRAMES == pinned
    mx = next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "MAX_FRAMES")
    assert granularity.MAX_FRAMES == ast.literal_eval(mx.value)


def test_v_a0_2_a_dropped_frame_silences_the_warning(engine_env, monkeypatch):
    """The perturbation: a pandas refactor that renames the row-loop frame makes the warning go silent -- the
    consequence is a missing WARNING (V-A1-6 RED here and V-A0-1 RED on the pin), never a changed value."""
    monkeypatch.setattr(granularity, "DISPATCH_FRAMES",
                        granularity.DISPATCH_FRAMES - {("pandas.core.apply", "apply_series_generator")})
    df = DF()
    assert _count(lambda: df.apply(MD.rowk, axis=1)) == 0
    assert df.apply(MD.rowk, axis=1).tolist() == [2, 4, 6, 8]


def test_a_broken_walker_never_raises_into_the_call(engine_env, monkeypatch):
    import sys

    def boom(*a, **k):
        raise RuntimeError("frame read")

    monkeypatch.setattr(sys, "_getframe", boom)
    assert _count(lambda: DF().apply(MD.rowk, axis=1)) == 0  # no warning, and the call still returns
    assert DF().apply(MD.rowk, axis=1).tolist() == [2, 4, 6, 8]


def _importers(root: Path) -> set[str]:
    """Every module under `root` (the pythscribe package) that imports `granularity`."""
    out = set()
    for p in root.rglob("*.py"):
        if "review" in p.parts:
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for n in ast.walk(tree):
            names = []
            if isinstance(n, ast.ImportFrom):
                names = [n.module or ""] + [a.name for a in n.names]
            elif isinstance(n, ast.Import):
                names = [a.name for a in n.names]
            if any(x == "granularity" or x.endswith(".granularity") for x in names):
                out.add(p.relative_to(root).as_posix())
    return out


def test_l4_only_the_adapters_import_the_walker(tmp_path):
    assert _importers(PKG) == {"decorators.py", "data/engine.py"}
    # control: a planted import under runtime/ is flagged
    planted = tmp_path / "pkg"
    (planted / "runtime").mkdir(parents=True)
    (planted / "runtime" / "x.py").write_text("from .. import granularity\n", encoding="utf-8")
    assert "runtime/x.py" in _importers(planted)
