"""R0.2 -- every path-J SPOT of validation section 1 (spec 25-09-26-lib-regex) through the SHIPPED path (`pyths run`,
the V-J0 runner), compared with the LIVE CPython 3.14.7 outcome.

The strict-xfail rows (`_re_spots_xfail.XFAIL`) are today's MEASURED shim divergences: such a row must fail with EXACTLY
the quoted shipped outcome (`SpotMismatch`, the only exception the xfail accepts); equal to CPython is XPASS(strict) =
RED (the R3 engine flips them, deleting the entries in the same change); any other wrong value is a plain failure.
A row with an `expect` literal (S-DEPTH 301) is held to that literal on the shipped side.
"""
from __future__ import annotations

import functools
import subprocess
import sys

import pytest

import _re_shipped as J
import _re_spots as SP
import _re_spots_xfail as XF


class SpotMismatch(AssertionError):
    """The known, measured divergence (the only failure a strict-xfail row may show)."""


@functools.lru_cache(maxsize=None)
def results():
    strings = sorted({r["op"][1] for r in SP.ROWS if "op" in r} | {r["op"][3] for r in SP.ROWS if "op" in r}
                     | set(J.ECHO_PAIR))
    # the first 150 sorted strings, plus the C-14 pair explicitly ('\xd1' sorts after the ASCII strings; review r1 N5)
    live = strings[:150] + [s for s in J.ECHO_PAIR if s not in strings[:150]]
    echo = J.echo_rows(live)
    res = J.run_rows(SP.ROWS + echo)
    J.echo_self_check(live, J.ENCODER_SRC, res["pyths"])
    J.echo_self_check(live, J.ENCODER_SRC, res["cpython"])
    return res


def _params():
    out = []
    for r in SP.ROWS:
        x = XF.XFAIL.get(r["id"])
        marks = [pytest.mark.xfail(strict=True, raises=SpotMismatch, reason=f"{x[0]}; shipped {x[1]!r}")] if x else []
        out.append(pytest.param(r, id=r["id"], marks=marks))
    return out


@pytest.mark.parametrize("row", _params())
def test_spot(row):
    res = results()
    exp = res["cpython"][row["id"]]
    got = res["pyths"][row["id"]]
    if "expect" in row:
        # the documented loud divergence: CPython gives its own value; the shipped side must give the literal
        if got == row["expect"]:
            return
        x = XF.XFAIL.get(row["id"])
        if x and got == x[1]:
            raise SpotMismatch(f"{x[0]}: {row['id']} -> shipped {got!r}, required {row['expect']!r} (CPython {exp!r})")
        pytest.fail(f"{row['id']}: shipped {got!r} != required {row['expect']!r} (CPython {exp!r})")
    if got == exp:
        return
    x = XF.XFAIL.get(row["id"])
    if x and got == x[1]:
        raise SpotMismatch(f"{x[0]}: {row['id']} -> shipped {got!r}, CPython {exp!r}")
    pytest.fail(f"{row['id']}: shipped {got!r} != CPython {exp!r}" + (f" (and != the measured xfail value {x[1]!r})" if x else ""))


def test_xfail_table_names_only_live_rows():
    live = set(SP.ids())
    assert set(XF.XFAIL) <= live, sorted(set(XF.XFAIL) - live)
    assert XF.MEASURED_ON, "the xfail table records the tree it was measured on"


@pytest.mark.parametrize("group", SP.DEFERRED, ids=[sid for sid, _ in SP.DEFERRED])
def test_deferred_group(group):
    """One test per DEFERRED group, so the C-12 count (tests/pythscribe/_collection_guard.py, DEFERRED_GROUPS) sees
    them: a group dropped from the table is a collected-count drop. Each names the milestone that adds its rows."""
    sid, why = group
    assert sid and ("R3" in why or "R4" in why or "R5" in why), (sid, why)


STRICT_PROBE = '''
import pytest

@pytest.mark.xfail(strict=True, reason="a strict-xfail row that has started passing")
def test_row():
    assert True
'''


def test_strict_xfail_flips_red(tmp_path):
    """A strict-xfail row that starts passing is XPASS(strict) = a FAILED run (the R3 flip is forced)."""
    p = tmp_path / "test_probe_strict.py"
    p.write_text(STRICT_PROBE, encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(p)], capture_output=True,
                       text=True, timeout=120, cwd=tmp_path)
    assert r.returncode == 1 and "XPASS(strict)" in r.stdout + r.stderr, r.stdout
