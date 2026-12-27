import sys
from pathlib import Path

import pytest

# The JIT cache root: the suite authority (tests/pythscribe/_jit_cache.py, an autouse fixture) sets it for
# every test, and a test needing a cold cache of its own takes `new_jit_cache()`. (A former session-scoped
# private a7a cache was superseded by that function-scoped authority and is removed: review r1 S3.)

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))


@pytest.fixture(autouse=True)
def _no_jit_by_default(monkeypatch):
    """Overrides the suite-wide NO_JIT pin: A.7a's KN cells exercise the SHIPPED zero-config path
    (compile-on-first-call), and NO_JIT is one of the V-M1/V-W2 knobs set explicitly per control."""
    monkeypatch.delenv("PYTHSCRIBE_NO_JIT", raising=False)
