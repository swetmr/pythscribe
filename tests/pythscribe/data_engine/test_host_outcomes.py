"""The per-host record of CPython's outcomes for the C-library-valued operations of the engine table
(`host_outcomes.py`, `engine_host_outcomes_<host>.json`), read by the inclusion derivation wherever another host is
judged (`engine_math_sweep.host_oracle_outcomes`).

  * this host's committed record is what CPython (and NumPy) return HERE, row for row: recomputed by the generator
    itself and compared, every row (the record cannot go stale on the host that wrote it);
  * the paired controls (RED): a planted row holding the other host's bits (`inf // 1.0`, `inf % 1.0`: the UCRT gives
    the dividend's sign, glibc the x86-64 default NaN), a dropped row, and a record naming another host are each named
    by the compare; an emptied record, a missing record and a missing row each stop the derivation's judge loudly,
    never answer with this host's value;
  * every operation of the engine table is classified (recorded, or decided by CPython's own code / one SSE2
    instruction), and a new one fails by name.
"""
from __future__ import annotations

import copy
import json
import math

import pytest

from conftest import gate_import

np = gate_import("numpy")

import e2_inclusion as S  # noqa: E402
import engine_math_sweep as M  # noqa: E402
import host_outcomes as H  # noqa: E402


def _committed() -> dict:
    p = H.record_path(H.this_host())
    assert p.is_file(), f"no committed record for this host ({p.name}): generate it here (host_outcomes.py write)"
    return json.loads(p.read_text(encoding="utf-8"))


def test_this_hosts_record_is_what_cpython_and_numpy_return_here():
    committed = _committed()
    here = H.generate()
    diff = H.differences(committed, here)
    print(f"[host record] {H.record_path(H.this_host()).name}: {committed['rows']} rows committed, "
          f"{here['rows']} recomputed here, {len(diff)} differ")
    assert diff == [], "\n".join(diff[:40])
    # anti-vacuity: the record covers every recorded operation over the derivation's whole catalogue
    assert set(committed["ops"]) == set(H.RECORDED)
    assert committed["rows"] == here["rows"] == sum(1 for _ in H.cells()) >= 20000
    n = len(S.FLOATS)
    assert len(committed["ops"]["//"]["float,float"]) == n * n  # both operand positions over the whole catalogue
    assert H.dumps(committed) == H.record_path(H.this_host()).read_text(encoding="utf-8")  # the committed form


def _other_host_bits(row: str) -> str:
    """The other host's `inf // y` / `inf % y` NaN: the sign the other C library's fmod gives (UCRT: the dividend's;
    glibc: the x86-64 default, negative)."""
    tag, _, bits = row.partition(":")
    return f"{tag}:{int(bits, 16) ^ (1 << 63):016x}"


@pytest.mark.parametrize("op", ["//", "%"])
def test_control_a_planted_row_with_the_other_hosts_bits_is_red(op):
    committed = _committed()
    planted = copy.deepcopy(committed)
    row = H.row_of([math.inf, 1.0])
    want = planted["ops"][op]["float,float"][row]
    assert want in ("f:7ff8000000000000", "f:fff8000000000000"), want  # a NaN fmod created, either host's
    planted["ops"][op]["float,float"][row] = _other_host_bits(want)
    diff = H.differences(planted, H.generate())
    assert diff == [f"{op} float,float ({row}): committed {_other_host_bits(want)}, here {want}"], diff


def test_control_a_stale_record_is_red():
    committed = _committed()
    here = H.generate()
    stale = copy.deepcopy(committed)
    row = H.row_of([2.5])
    del stale["ops"]["math.sin"]["float"][row]
    assert H.differences(stale, here) == [f"math.sin float ({row}): committed None, here "
                                          f"{here['ops']['math.sin']['float'][row]}"]
    other = dict(copy.deepcopy(committed), host="some-other-host")
    assert H.differences(other, here) == [f"host: committed some-other-host, here {H.this_host()}"]


@pytest.fixture
def record_dir(tmp_path, monkeypatch):
    """(the directory the records are read from, this host's committed record): the records read from `tmp_path`
    (the committed ones untouched); the loader's cache cleared around the test."""
    committed = _committed()
    monkeypatch.setattr(H, "record_path", lambda host: tmp_path / f"engine_host_outcomes_{host}.json")
    monkeypatch.setattr(H, "_CACHE", {})
    return tmp_path, committed


def _judge_other_host(host: str):
    """`inf // 1.0` judged on `host` (not this one) as the derivation's (A) judges it."""
    local = ("ok", M.F_NAN_NEG)
    return S.judge_cell("//", [math.inf, 1.0], [("cpython", local), ("engine", local)], host)


def test_control_an_emptied_or_missing_record_stops_the_judge_loudly(record_dir, monkeypatch):
    record_dir, committed = record_dir
    other = "linux-x86_64" if H.this_host() != "linux-x86_64" else "windows-x86_64"
    rec = copy.deepcopy(committed)
    rec["host"] = other
    # a record with every row emptied: refused, never judged green
    emptied = dict(rec, ops={op: {k: {} for k in keys} for op, keys in rec["ops"].items()})
    (record_dir / f"engine_host_outcomes_{other}.json").write_text(H.dumps(emptied), encoding="utf-8")
    with pytest.raises(ValueError, match="emptied record"):
        _judge_other_host(other)
    # no record at all for that host
    (record_dir / f"engine_host_outcomes_{other}.json").unlink()
    monkeypatch.setattr(H, "_CACHE", {})
    with pytest.raises(H.MissingHostRecord, match=f"no record of CPython's outcomes for {other}"):
        _judge_other_host(other)
    # the row of the cell missing: never this host's value
    rec["ops"]["//"]["float,float"].pop(H.row_of([math.inf, 1.0]))
    (record_dir / f"engine_host_outcomes_{other}.json").write_text(H.dumps(rec), encoding="utf-8")
    monkeypatch.setattr(H, "_CACHE", {})
    with pytest.raises(H.MissingHostRecord, match="has no row //"):
        _judge_other_host(other)
    # the same record with the row present judges the cell (the planting above is the only difference)
    rec["ops"]["//"]["float,float"][H.row_of([math.inf, 1.0])] = "f:fff8000000000000"
    (record_dir / f"engine_host_outcomes_{other}.json").write_text(H.dumps(rec), encoding="utf-8")
    monkeypatch.setattr(H, "_CACHE", {})
    assert _judge_other_host(other) == (True, "exact")


def test_every_engine_table_operation_is_classified_and_a_new_one_is_red(monkeypatch):
    ops = {op for op, _, _ in S.candidates()}
    H.classification(ops)
    assert set(H.RECORDED) <= ops and set(H.RECORDED) | set(H.NOT_RECORDED) == ops
    with pytest.raises(ValueError, match=r"without a classification .*\['math\.hypot'\]"):
        H.classification(ops | {"math.hypot"})
    monkeypatch.delitem(H.RECORDED, "//")
    with pytest.raises(ValueError, match=r"without a classification .*\['//'\]"):
        H.classification(ops)
