"""sweep18b A19: the data-engine tests run at the digit limit a FRESH interpreter has, whatever an earlier-imported
module left behind (conftest `_data_engine_default_digit_limit`).

The leak is real: `_w1_sweep.py` sets `sys.set_int_max_str_digits(0)` at import, and pytest collection imports it (via
`test_w1_coverage.py`) before any test runs. Paired control: under that leaked limit, `int_text` on an over-default
int is main's full decimal, NOT the bounded summary the e2 digit-limit tests require; under the reset it is the
summary (the e2 `[None]` failure, and its fix, on the product function itself)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from conftest import default_digit_limit, fresh_digit_limit

HERE = Path(__file__).resolve().parent
BIG = 10 ** 5000  # 5001 digits: over CPython's 4300 default


def _summarised(t: str) -> bool:
    return t.lstrip("-").startswith("<")


def test_the_w1_helper_leaks_a_zero_limit_at_import():
    """The precondition the fixture exists for (if this goes GREEN-empty, the leak is gone and A19 can be retired)."""
    code = f"import sys; sys.path[:0] = [{str(HERE)!r}, {str(HERE.parent)!r}]; import _w1_sweep; " \
           "print(sys.get_int_max_str_digits())"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "0", r.stdout


def test_control_under_the_leaked_limit_int_text_is_not_the_default_answer():
    """RED arm: what a data-engine test saw before A19 (no summary at limit 0)."""
    from pythscribe.data.admission import int_text

    before = sys.get_int_max_str_digits()
    try:
        sys.set_int_max_str_digits(0)
        assert not _summarised(int_text(BIG))
    finally:
        sys.set_int_max_str_digits(before)


def test_the_reset_restores_the_fresh_interpreter_answer_and_the_leaked_value():
    from pythscribe.data.admission import int_text

    before = sys.get_int_max_str_digits()
    try:
        sys.set_int_max_str_digits(0)
        with default_digit_limit():
            assert sys.get_int_max_str_digits() == fresh_digit_limit()
            assert _summarised(int_text(BIG))
        assert sys.get_int_max_str_digits() == 0  # the leaked value is put back, not overwritten
    finally:
        sys.set_int_max_str_digits(before)
