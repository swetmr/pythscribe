"""Spine 2.7a M-A: the committed `py -3.14` oracle (`tests/fixtures/spine_2_7a/list_param_oracle.json`) that the
Rust (G-a)/(G-b)/(G-c) gates read is CURRENT -- regenerated in memory from the SHIPPED Python check
(`pythscribe.runtime.unsupported_list_use` / `mutated_list_params`) and compared byte-for-byte. A drift in the
Python check, the SPOT corpus, the repo's kernel corpus or the seeded PBT generator turns this RED until the
oracle is regenerated (`py -3.14 tests/pythscribe/_spine_2_7a_oracle.py --write`) and the Rust gates re-run.

The oracle is CPython 3.14 ONLY (Q-4): on any other interpreter the freshness leg skips (it is not a gate there).
Paired control: a laxer Python check (every kernel escape-free) regenerates a DIFFERENT oracle -> RED.
"""
from __future__ import annotations

import sys

import pytest

import _spine_2_7a_oracle as oracle
from _dev_tree import dev_only

ON_ORACLE = sys.version_info[:2] == (3, 14)


# the corpus includes the kernels under specs/, so only the development tree can re-make it whole
@dev_only("specs/23-09-26-lib-data-engine-spine/evidence")
@pytest.mark.skipif(not ON_ORACLE, reason="the 2.7a oracle is CPython 3.14 only (Q-4)")
def test_committed_oracle_is_current():
    assert oracle.render(oracle.build()) == oracle.OUT.read_text(encoding="utf-8"), (
        "the committed 2.7a oracle is stale: run `py -3.14 tests/pythscribe/_spine_2_7a_oracle.py --write` "
        "and re-run `cargo test -p pyths_hir --test list_params_2_7a`")


@pytest.mark.skipif(not ON_ORACLE, reason="the 2.7a oracle is CPython 3.14 only (Q-4)")
def test_control_laxer_python_check_changes_the_oracle(monkeypatch):
    monkeypatch.setattr(oracle, "unsupported_list_use", lambda node: None)
    assert oracle.render(oracle.build()) != oracle.OUT.read_text(encoding="utf-8")


def test_oracle_populations_and_tags():
    doc = __import__("json").loads(oracle.OUT.read_text(encoding="utf-8"))
    assert doc["oracle"] == "CPython 3.14"
    ks = doc["kernels"]
    kinds = {k["kind"] for k in ks}
    assert kinds == {"spot", "corpus", "pbt"}
    tags = {k.get("tag") for k in ks if k["kind"] == "pbt"}
    assert {"rs1_alias", "rs2_shadow", "rs3_capture", "escape", None} <= tags
    # the RS premise in the oracle itself: every RS-tagged PBT kernel is escape-free to the Python check
    assert all(k["py"] for k in ks if (k.get("tag") or "").startswith("rs"))
    # every escape-tagged kernel is refused by the Python check (else the generator lost its escape)
    assert all(not k["py"] for k in ks if k.get("tag") == "escape")
