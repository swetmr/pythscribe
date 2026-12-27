"""#618: a kernel defined in a notebook cell compiles when the cell's text IS the live function, whatever else the
cell holds (an import before or after the def, other statements, other defs, decorators), however it is called
(directly, through a variable, in a loop, the wrapper entry, pickle / copy, the default fallback policy), and whether
the cell was run once, re-run or edited and re-run; a text that is NOT the live function stays refused.

Everything runs in a REAL kernel (nbclient + ipykernel on this interpreter), as a notebook does. The generated rows
are `gen_n618_cells.py`'s (shapes x executions x call paths, plus the stale controls), judged against CPython's own
results for the same inputs.

Paired controls, each RED on the property it guards (the engine's own `PYTHSCRIBE_TEST_FAULT`s):
`bind_whole_text_only` (the bind compiles the cell's text as ONE unit: every importing shape is wrongly refused, the
issue's witness included), `bind_future_flags_ignored` (the bind drops the `__future__` features the live code was
compiled under: the future shapes are wrongly refused), `bind_skipped` (no bind: the stale texts are admitted) and
`located_reread` (each reader of a function's text reads it again: the single-read row is refused).
"""
from __future__ import annotations

import sys

import pytest

from conftest import gate_import

gate_import("pandas")
gate_import("nbclient")
gate_import("ipykernel")

from m3_common import engine_env  # noqa: E402,F401 -- the release compiler, a per-session engine cache
import gen_n618_cells as G  # noqa: E402

WITNESS = [
    G.SETUP + "readings = pd.Series([1.0, float('nan'), 2.5, -0.0])\n",
    "import math\n\n\ndef score_or_flag(x: float) -> float:\n    if math.isnan(x):\n        return -1.0\n"
    "    return x * 2.0\n\n\nobs('witness', 'same_cell', lambda: readings.map(score_or_flag, engine=wasm(fallback='raise')),"
    " lambda: readings.map(score_or_flag))\n",
]


def _witness(env: dict | None = None) -> dict:
    rows = G.run_group(WITNESS, sys.executable, env)
    assert len(rows) == 1 and rows[0]["row"] == "witness", rows
    return rows[0]


def _run(groups: tuple[str, ...] | None = None, env: dict | None = None) -> tuple[dict, dict]:
    built = G.build()
    meta, verdicts = {}, {}
    for g, (cells, m) in built.items():
        if groups is not None and g not in groups:
            continue
        meta.update(m)
        verdicts.update(G.judge(m, G.run_group(cells, sys.executable, env)))
    return meta, verdicts


def test_n618_issue_witness_compiles_with_cpythons_values(engine_env):
    r = _witness()
    assert r["got"] == r["want"], r
    assert len(r["want"]) == 4 and not r["warnings"], r


def test_control_n618_witness_whole_text_bind_is_red(engine_env):
    r = _witness({"PYTHSCRIBE_TEST_FAULT": "bind_whole_text_only"})
    assert r["got"][:3] == ["refused", "WasmEngineRefusal", "source-stale"], r


def test_n618_generated_rows(engine_env, allow_fallback):  # (the default-policy rows observe the fallback warning)
    meta, verdicts = _run()
    c = G.classify(meta, verdicts)
    bad = {r: v for r, v in verdicts.items() if v}
    assert not bad, f"{len(bad)} of {c['rows']} rows: " + "\n".join(f"{r}: {v}" for r, v in sorted(bad.items()))
    assert c["rows"] == 1084  # the generated set (a row lost from the generator is RED)
    stale = [r for r, m in meta.items() if m[4]]
    assert len(stale) == 34 and len(meta) - len(stale) == 1050


# (fault, the groups it is run on, the class of row it must turn RED, the least number of rows)
CONTROLS = [
    ("bind_whole_text_only", ("main",), "wrong", 150),
    ("bind_future_flags_ignored", ("future", "future2"), "wrong", 60),
    ("bind_skipped", ("stale",), "stale_admitted", 10),
    ("located_reread", ("stale",), "wrong", 1),
]


@pytest.mark.parametrize("fault,groups,cls,least", CONTROLS, ids=[c[0] for c in CONTROLS])
def test_control_n618_generator_is_red(engine_env, allow_fallback, fault, groups, cls, least):
    meta, verdicts = _run(groups, {"PYTHSCRIBE_TEST_FAULT": fault})
    c = G.classify(meta, verdicts)
    assert len(c[cls]) >= least, (fault, {k: len(v) if isinstance(v, list) else v for k, v in c.items()})
    other = "stale_admitted" if cls == "wrong" else "wrong"
    assert not c[other] and not c["other"], (fault, c)
    if fault == "located_reread":
        assert c["wrong"] == ["one_read/current/wrapper"], c
