"""The whole jsc1 case space as ONE DIFFKIT generator: the R1 / R2 cases (`jsc1_r12.py`) and the R3 / R4 cases
(`jsc1_r34.py`), and round 5's rows of the changed blocks no earlier row reached (`jsc1_r5.py`), and round 6's reads of the handled-exception state (`jsc1_r6.py`). The coverage gate and the main-vs-head sweep read this module, so they see every generated row
of the branch (a function several roots change is judged on all of their rows).

  python3.14 tests/differential/diffkit run      --gen tests/differential/generators/jsc1.py
  python3.14 tests/differential/diffkit coverage --gen tests/differential/generators/jsc1.py --targets T.json

This module is a generator only: it has no command line.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import jsc1_r12  # noqa: E402
import jsc1_r34  # noqa: E402
import jsc1_r5  # noqa: E402
import jsc1_r6  # noqa: E402


def cases():
    yield from jsc1_r12.cases()
    yield from jsc1_r34.cases()
    yield from jsc1_r5.cases()
    yield from jsc1_r6.cases()
