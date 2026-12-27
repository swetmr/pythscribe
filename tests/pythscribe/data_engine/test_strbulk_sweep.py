"""The generated sweep of the pandas string entries (`_gen_strbulk.cells`: storage x chunking x missing rows x edge
strings x kernels x `Series.map` / `na_action="ignore"` / `wasm(f)(Series)` / `DataFrame.apply(axis=1)` x fallback
mode): every cell (value, dtype, pyarrow type, missing kind, index, name, refusal, warnings, fallback counters) is the
one the row-by-row path gives (`strbulk_per_row`: main's steps), the bulk steps run on the Arrow-backed storages,
and the Python-backed storages never reach them.
Paired control: the result's validity dropped in the bulk build turns cells RED."""
from __future__ import annotations

import pytest

import _gen_strbulk as G
from m3_common import engine_env  # noqa: F401 -- fixture
from strbulk_common import fault, spy

pytest.importorskip("pyarrow")

ARROW = ("str", "string[pyarrow]")
PYTHON = ("string[python]", "str_python", "object")


def _cells(storages, control=None):
    from m3_common import _forget_udfs
    from pythscribe.data import _assemble as A
    from pythscribe.data import _normalize as N

    # each run starts from fresh UDFs: a cell records the UDF's counters and the once-per-reason warning, which the
    # default fallback moves (a kernel returning the missing value it was given falls back, OQ2 (b))
    _forget_udfs()
    with spy(A, "_arrow_str_result") as built, spy(N, "_utf8_bulk_valid") as checked, fault(control):
        cells = G.cells(storages=storages)
    return cells, sum(r is not None for r in built), sum(bool(r) for r in checked)


@pytest.mark.timeout(1800)
def test_sweep_arrow_storages_equal_the_row_by_row_path(engine_env, allow_fallback):
    head, built, checked = _cells(ARROW)
    rows, _, _ = _cells(ARROW, "strbulk_per_row")
    changed = [k for k in head if head[k] != rows[k]]
    assert not changed and len(head) >= 5000 and built >= 500 and checked >= 1000, (len(head), built, checked,
                                                                                      changed[:3])


@pytest.mark.timeout(1800)
def test_sweep_python_storages_keep_the_row_by_row_path(engine_env, allow_fallback):
    head, built, checked = _cells(PYTHON)
    rows, _, _ = _cells(PYTHON, "strbulk_per_row")
    assert head == rows and len(head) >= 5000 and built == 0 and checked == 0, (len(head), built, checked)


@pytest.mark.timeout(1800)
def test_control_sweep_validity_dropped_is_red(engine_env, allow_fallback):
    head, built, _ = _cells(ARROW, "strbulk_validity_dropped")
    rows, _, _ = _cells(ARROW, "strbulk_per_row")
    assert built and any(head[k] != rows[k] for k in head)
