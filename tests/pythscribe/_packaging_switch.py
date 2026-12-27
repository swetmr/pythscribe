"""THE one reader of the packaging switch (#518).

`PYTHSCRIBE_SKIP_PACKAGING` lets a developer skip the slow wheel / sdist / install gates in a partial local run. Every
packaging test or fixture calls `skip_packaging_if_requested()` instead of reading the variable itself, so:
  * the rule is the release driver's rule (scripts/release.sh Phase 0 and scripts/pip_suite_gate.sh's FULL mode):
    the switch is ON when the variable is set to anything but "" or "0";
  * under `PYTHSCRIBE_REQUIRE_ORACLE=1` (CI, the FULL pip gate) a request to skip is a FAILURE, never a skip;
  * tests/pythscribe/test_packaging_switch.py proves no other test file reads the variable (a planted reader is RED).
The skip it produces is still judged at the sink by tools/skip_allowlist.py like every other skip.
"""
from __future__ import annotations

import os

import pytest

from conftest import REQUIRE_ORACLE

ENV = "PYTHSCRIBE_SKIP_PACKAGING"
REASON = f"packaging gate skipped by env ({ENV})"


def requested(environ=os.environ) -> bool:
    """The release driver's rule: set and not "0" (an empty value is unset)."""
    v = environ.get(ENV, "")
    return v != "" and v != "0"


def skip_packaging_if_requested() -> None:
    if not requested():
        return
    if REQUIRE_ORACLE:
        pytest.fail(f"{ENV} is set under PYTHSCRIBE_REQUIRE_ORACLE=1: a required run cannot skip the packaging gates",
                    pytrace=False)
    pytest.skip(REASON)
