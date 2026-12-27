"""The W1 sweep's pinned wrong-dtype refusals, keyed on the host's struct format code (`_w1_sweep.key_on_host`), and
the paired control.

The refusal (`array_buffer.check_array_buffer`) quotes `memoryview(buf).format`, and NumPy names int32 by the C type
of that width: `'i'` on LP64 (Linux, macOS), `'l'` on LLP64 (Windows). The pins (recorded on Linux) hold `'i'`.
Through the keyed load, the pin of every Python-host wrong-dtype cell equals what the shipped marshaller raises on THIS
host; a Windows-shaped outcome (`'l'`) is green against the pins keyed for an LLP64 host and RED against the raw pins.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import _w1_sweep as S
from conftest import gate_import

PINS = Path(__file__).resolve().with_name("w1_sweep_pins.json")
PY_LEGS = ("server-deco", "server-raw")
DTYPE_REFUSAL = re.compile(r"buffer dtype ((?:un)?signed )?([a-z]+\d+) \(format '[^']+', itemsize \d+\) != compiled-for (\w+) ")


@pytest.fixture(scope="module")
def raw_text() -> str:
    return PINS.read_text(encoding="utf-8")


def _wrong_dtype_cells(pins: dict) -> dict:
    return {k: v for k, v in pins.items() if k.split("|")[0] in PY_LEGS and k.endswith("|wrong-dtype")}


def test_every_python_host_wrong_dtype_pin_is_the_shipped_refusal_on_this_host(raw_text):
    np = gate_import("numpy")
    from pythscribe.runtime.array_buffer import ArrayMarshalError, check_array_buffer

    cells = {k: v for k, v in _wrong_dtype_cells(S.load_pins(raw_text)).items() if "(format '" in v["got"].get("str", "")}
    assert len(cells) >= 4, sorted(cells)
    for k, pin in cells.items():
        m = DTYPE_REFUSAL.match(pin["got"]["str"])
        assert m, (k, pin["got"]["str"])
        given = ("u" if m.group(1) == "unsigned " else "") + m.group(2)  # the dtype of the argument the sweep passed
        with pytest.raises(ArrayMarshalError) as e:
            check_array_buffer(np.array([1], dtype=given), m.group(3), 1)
        assert pin["got"]["str"] == str(e.value), (k, pin["got"]["str"], str(e.value))


def _codes(table: dict):
    def fmt(dt: str) -> str:
        if dt not in table:
            raise TypeError(dt)
        return table[dt]
    return fmt


LP64, LLP64 = _codes({"int32": "i", "float64": "d"}), _codes({"int32": "l", "float64": "d"})


def test_only_the_struct_code_is_keyed(raw_text):
    raw = S.load_pins(raw_text, fmt=LP64)
    llp64 = S.load_pins(raw_text, fmt=LLP64)
    changed = {k for k in raw if raw[k] != llp64[k]}
    assert changed and all(k.endswith("|wrong-dtype") for k in changed), sorted(changed)[:5]
    for k in changed:
        a, b = json.dumps(raw[k], sort_keys=True), json.dumps(llp64[k], sort_keys=True)
        assert a.replace("(format 'i', itemsize 4)", "(format 'l', itemsize 4)") == b, k


def test_control_a_windows_outcome_is_green_keyed_and_red_unkeyed(raw_text):
    llp64 = S.load_pins(raw_text, fmt=LLP64)
    unkeyed = S.load_pins(raw_text, fmt=_codes({}))  # every code as pinned (the load before the keying)
    k = "server-raw|Array[float64]|first_a_float64|wrong-dtype"
    row = {"leg": "server-raw", "lane": "Array[float64]", "fn": "first_a_float64", "value": "wrong-dtype", "want": {},
           **llp64[k]}
    assert S.key(row) == k
    assert S.gate([row], {k: llp64[k]}) == []
    bad = S.gate([row], {k: unkeyed[k]})
    assert len(bad) == 1 and bad[0].startswith(f"CHANGED pinned {k}"), bad
