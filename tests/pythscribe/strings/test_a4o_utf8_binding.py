"""A.4 A4-O O.4 / V-A4-7: the paired negative controls of `verification/utf8_find_shipped_binding.py` (the gate itself
runs from `scripts/pip_suite_gate.sh`, the ONE authority `release.sh` Phase 6 and ci.yml share).

* the kernel mutants M1 / M2 / M4, compiled by the test-faults `pyths` and run on the pip wasmtime leg, are each RED
  on their named witness with the ASCII positive control GREEN;
* pin-dropped: a temp copy of the Lean source with one `#guard utf8FindKernel` line removed is RED on the count;
* the pin reader is not vacuous: it reads exactly EXPECTED_PINS pins from the committed Lean source, and the
  transliteration agrees with every pin.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _binding():
    spec = importlib.util.spec_from_file_location("_utf8_binding", ROOT / "verification" / "utf8_find_shipped_binding.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _require(cond, why):
    if not cond:
        if os.environ.get("PYTHSCRIBE_REQUIRE_ORACLE") == "1":
            pytest.fail(why)
        pytest.skip(why)


def test_v_a4_7_pin_reader_reads_every_pin_and_the_dropped_pin_is_red():
    B = _binding()
    src = B.LEAN.read_text(encoding="utf-8")
    pins, probs = B.pin_problems(src)
    assert len(pins) == B.EXPECTED_PINS and probs == [], probs
    lines = src.splitlines()
    k = next(i for i, ln in enumerate(lines) if ln.startswith("#guard utf8FindKernel"))
    _, probs = B.pin_problems("\n".join(lines[:k] + lines[k + 1:]))
    assert any(p.startswith("pin-count") for p in probs), probs


def test_v_a4_7_kernel_mutants_m1_m2_m4_are_red(tmp_path):
    B = _binding()
    L = B.L
    _require(L.tf_pyths_bin() is not None, "the test-faults pyths (PYTHSCRIBE_PYTHS_TEST_FAULTS) is absent")
    try:
        import wasmtime  # noqa: F401
    except ImportError:
        _require(False, "wasmtime is absent")
    _require(L.node_bin() is not None, "node is absent")
    probs = B.selftests(L.tf_pyths_bin(), tmp_path)
    assert probs == [], probs
