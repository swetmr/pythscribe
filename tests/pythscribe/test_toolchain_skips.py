"""The tests that need the pinned blob toolchain skip for that ONE reason, and nowhere else.

`_crm_support.need_toolchain` is the one rule: absent toolchain -> a skip whose text says where the test runs; under
PYTHS_CRM_GATE=1 (the machine that has it) -> an error; toolchain in place -> no skip, the test runs. The regex
directory never skips (C-12), except the literal table `_collection_guard.TOOLCHAIN_SKIPS`, for that reason only.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import _collection_guard as G
import _crm_support as S

HERE = Path(__file__).resolve().parent
LISTED = G.TOOLCHAIN_SKIPS[0]


def _absent(_recipe):
    raise S.bcb.BuildError("no toolchain here")


def test_an_absent_toolchain_skips_with_the_one_reason(monkeypatch):
    monkeypatch.setattr(S.bcb, "check_toolchain", _absent)
    monkeypatch.delenv("PYTHS_CRM_GATE", raising=False)
    with pytest.raises(pytest.skip.Exception) as e:
        S.need_toolchain(S.RELEASE_MACHINE)
    assert str(e.value).startswith(G.TOOLCHAIN_REASON) and S.RELEASE_MACHINE in str(e.value)
    assert G.runtime_skip_ok(LISTED, str(e.value))


def test_control_the_release_machine_never_skips(monkeypatch):
    """CONTROL: where the toolchain is required its absence is an error, not a skip."""
    monkeypatch.setattr(S.bcb, "check_toolchain", _absent)
    monkeypatch.setenv("PYTHS_CRM_GATE", "1")
    with pytest.raises(SystemExit):
        S.need_toolchain(S.RELEASE_MACHINE)


def test_control_a_toolchain_in_place_never_skips(monkeypatch):
    """CONTROL: the rule asks the toolchain check and nothing else, so with a toolchain the test body runs."""
    monkeypatch.setattr(S.bcb, "check_toolchain", lambda _recipe: Path("."))
    monkeypatch.delenv("PYTHS_CRM_GATE", raising=False)
    assert S.need_toolchain(S.RELEASE_MACHINE) is None


def test_control_another_reason_or_another_regex_test_is_still_red():
    reason = G.TOOLCHAIN_REASON + "x)"
    assert G.runtime_skip_ok(LISTED, reason)
    assert not G.runtime_skip_ok(LISTED, "no node on PATH")
    assert not G.runtime_skip_ok("tests/pythscribe/regex/test_sre_blob.py::test_v_e6_the_blob_is_the_engine", reason)


def test_the_table_and_the_linux_skip_list_name_the_same_regex_tests():
    rows = json.loads((HERE / "skip_allowlist.json").read_text(encoding="utf-8"))["platforms"]["linux"]
    regex = {r["nodeid"]: r["reason"] for r in rows if r["nodeid"].startswith("tests/pythscribe/regex/")}
    assert sorted(regex) == sorted(G.TOOLCHAIN_SKIPS)
    assert all(G.runtime_skip_ok(n, r) for n, r in regex.items()), regex
