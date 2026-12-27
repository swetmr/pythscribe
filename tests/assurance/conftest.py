"""Shared fixtures for the evidence-record tests (spec 25-09-26; validation.md sections 1-3).

Every test drives the SHIPPED path (tools.evidence.write.append, the validator, the real gate
scripts) on temporary repositories; nothing here touches the real assurance/ directory.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REAL = Path(__file__).resolve().parents[2]
if str(REAL) not in sys.path:
    sys.path.insert(0, str(REAL))
sys.path.append(str(REAL / "tests"))  # _dev_tree

from tools.evidence import selftest  # noqa: E402


@pytest.fixture(scope="module")
def ctx():
    """A selftest context: a committed base repo (fixture corpora, a copy of the real schema and
    registry, a synthetic scrub authority) + a fake build-info binary, under an isolated git config."""
    saved = dict(os.environ)
    c = selftest.Ctx(REAL, "public")
    try:
        yield c
    finally:
        c.cleanup()
        os.environ.clear()
        os.environ.update(saved)
