"""V-A4-14 -- string admission only under an explicit request (spec 22-10-26-lib-a4-string-subset, plan A4-0 task 0.4;
R-A4-70, decision Q1): the routing SPOT, and the A.11 corpora's automatic-routing table equal to base."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _a4legs as L  # noqa: E402
import a4_routing_marker as M  # noqa: E402
from conftest import gate  # noqa: E402


def test_v_a4_14_routing_table_and_spot_equal_base(tmp_path):
    gate(L.pyths_bin() is not None, "V-A4-14: the `pyths` compiler (PYTHSCRIBE_PYTHS / target/release/pyths)")
    problems, pending, stats = M.run(work=tmp_path)
    print("[a4-routing]", stats)
    assert not pending and not problems, (pending, problems[:20])
    assert stats["programs_compared"] == stats["programs_base"] == 1001
    assert stats["wasm_functions_base"] > 0 and stats["js_functions_base"] > 0


def test_v_a4_14_auto_admits_str_mutant_is_red(tmp_path):
    """A4-R: the paired control is the CODEGEN's `auto_admits_str` test fault (the test-faults pyths)."""
    gate(L.pyths_bin() is not None, "V-A4-14: the `pyths` compiler (PYTHSCRIBE_PYTHS / target/release/pyths)")
    gate(L.tf_pyths_bin() is not None, "V-A4-14: the test-faults pyths (PYTHSCRIBE_PYTHS_TEST_FAULTS)")
    problems, _, _ = M.run(mutant="auto-admits-str", work=tmp_path)
    assert any("went to WASM under AUTOMATIC routing" in p for p in problems), problems
    assert any("routing differs from base" in p for p in problems), problems
