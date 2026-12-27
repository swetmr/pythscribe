"""V-U3 -- the SPOT table S1-S21 through the SHIPPED path on node, Bun and Deno (spec 25-09-26-lib-full-unicode-strings,
plan MU0 0.4). Each row is a program compiled by the real `pyths` against runtime/src (unmodified in MU0) and compared
with the LIVE CPython 3.14.7 outcome (value, or exception type and message).

The strict-xfail rows (_spots.XFAIL) are the measured shipped divergences: a row there must fail with EXACTLY the
quoted shipped outcome (`SpotMismatch`, the only exception the xfail accepts); equal to CPython is XPASS(strict) = RED;
any other wrong value is a plain failure. MU1 flips them all (and deletes the entries in the same change).
"""
from __future__ import annotations

import functools
import shutil
import subprocess
import sys

import pytest

import _oracle as O
import _spots as SP


class SpotMismatch(AssertionError):
    """The known, measured divergence (the only failure a strict-xfail row may show)."""


def _groups():
    g = {}
    for r in SP.ROWS:
        g.setdefault(r["sid"], []).append(r)
    return g


@functools.lru_cache(maxsize=None)
def cpython_results():
    cmd = O.oracle("3.14")
    w = O.scratch_dir("spots_cpython")
    try:
        out = {}
        for sid, rows in _groups().items():
            for r, o in zip(rows, O.run_rows_cpython(cmd, [(r["setup"], r["expr"]) for r in rows], w, f"cp_{sid}")):
                out[r["id"]] = o
        return out
    finally:
        shutil.rmtree(w, ignore_errors=True)


@functools.lru_cache(maxsize=None)
def host_results(host):
    O.host_cmd(host)
    O.pyths_bin()
    w = O.scratch_dir(f"spots_{host}")
    try:
        groups = list(_groups().items())

        def job(item):
            sid, rows = item
            return rows, O.run_rows_host(host, [(r["setup"], r["expr"]) for r in rows], w, f"h_{sid}")[0]
        out = {}
        for rows, outs in O.run_parallel(job, groups):
            for r, o in zip(rows, outs):
                out[r["id"]] = o
        return out
    finally:
        shutil.rmtree(w, ignore_errors=True)


def _key(row, o):
    return o[:2] if row.get("kind_only") and o and o[0] == "err" else o


def _params():
    out = []
    for r in SP.ROWS:
        for h in O.HOSTS:
            x = SP.XFAIL.get((r["id"], h))
            marks = [pytest.mark.xfail(strict=True, raises=SpotMismatch, reason=f"{x[0]}; shipped {x[1]}")] if x else []
            out.append(pytest.param(r, h, id=f"{r['id']}-{h}", marks=marks))
    return out


@pytest.mark.parametrize("row,host", _params())
def test_spot(row, host):
    exp = cpython_results()[row["id"]]
    got = host_results(host)[row["id"]]
    if _key(row, got) == _key(row, exp):
        return
    x = SP.XFAIL.get((row["id"], host))
    if x and O.show(got) == x[1]:
        raise SpotMismatch(f"{x[0]}: {row['expr']} -> shipped {x[1]}, CPython {O.show(exp)}")
    pytest.fail(f"{row['sid']} {row['expr']!r} on {host}: shipped {O.show(got)} != CPython {O.show(exp)}"
                + (f" (and != the measured xfail value {x[1]})" if x else ""))


# S19d: a recorded LOUD divergence (validation V-U3 S19d). Both sides are asserted: CPython returns the value (the C
# UTF-8-length artefact), the runtime must RAISE CPython's ValueError text -- never a value (a silent NaN date).
def _s19d_params():
    out = []
    for i, (expr, _cp, _msg) in enumerate(SP.S19D):
        for h in O.HOSTS:
            out.append(pytest.param(i, h, id=f"S19d-{i}-{h}",
                                    marks=[pytest.mark.xfail(strict=True, raises=SpotMismatch,
                                                             reason="D-S13 (fromisoformat NaN fields): shipped "
                                                                    + S19D_MEASURED[(i, h)])]
                                    if (i, h) in S19D_MEASURED else []))
    return out


# Measured on main 141ef6b6: the silent NaN date `('ok', ('s', '0NaN-undefined-undefined'))` on every host. MU1 1.3b
# (D-S13) closed it: the runtime raises the recorded loud message on node / Bun / Deno, so no row is xfailed any more.
S19D_MEASURED: dict = {}


@pytest.mark.parametrize("i,host", _s19d_params())
def test_s19d_recorded_loud_divergence(i, host, tmp_path):
    expr, cpython_value, message = SP.S19D[i]
    rows = [(["from datetime import date"], expr)]
    assert O.run_rows_cpython(O.oracle("3.14"), rows, tmp_path, "cp")[0] == cpython_value
    got = O.run_rows_host(host, rows, tmp_path, "h")[0][0]
    if got == ("err", "ValueError", message):
        return
    if (i, host) in S19D_MEASURED and O.show(got) == S19D_MEASURED[(i, host)]:
        raise SpotMismatch(f"D-S13: {expr} -> shipped {O.show(got)}")
    pytest.fail(f"S19d {expr} on {host}: shipped {O.show(got)}; the runtime must raise ValueError({message!r})")


STRICT_PROBE = '''
import pytest

@pytest.mark.xfail(strict=True, reason="a strict-xfail row that has started passing")
def test_row():
    assert True
'''


def test_strict_xfail_flips_red(tmp_path):
    """E7 / plan 0.4: a strict-xfail row that starts passing is XPASS(strict) = a FAILED run (the MU1 flip is forced)."""
    p = tmp_path / "test_probe_strict.py"
    p.write_text(STRICT_PROBE, encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(p)], capture_output=True,
                       text=True, timeout=120, cwd=tmp_path)
    assert r.returncode == 1 and "XPASS(strict)" in r.stdout + r.stderr, r.stdout


# A group program with ONE row the compiler refuses (an unsupported stdlib name, refused at compile time by design):
# the other rows keep their real values and the refused row gets its own ("compile", ...) outcome. Before the fix one
# such row turned all 18 S19b rows (`re.error`) and the 3 S21 rows (`decimal.InvalidOperation`) into harness failures.
ISOLATION_ROWS = [([], "'a'.upper()"), (["import math"], "math.no_such_name_xyz"), ([], "len('é')")]


def isolation_problems(outs) -> list[str]:
    probs = []
    if outs[0] != ("ok", ("s", "A")) or outs[2] != ("ok", ("r", "1")):
        probs.append(f"the compilable rows lost their values: {O.show(outs[0])}, {O.show(outs[2])}")
    if not (outs[1][0] == "compile" and "no_such_name_xyz" in outs[1][1] and "\x1b" not in outs[1][1]):
        probs.append(f"the refused row's outcome is not its own compile refusal: {O.show(outs[1])}")
    return probs


def test_a_compile_refused_row_does_not_hide_its_group(tmp_path):
    assert isolation_problems(O.run_rows_host("node", ISOLATION_ROWS, tmp_path, "iso")[0]) == []


def test_group_blast_radius_mutant_is_red(tmp_path, monkeypatch):
    """CONTROL: the pre-fix harness (a grouped compile error gives EVERY row the same harness outcome) is RED."""
    monkeypatch.setattr(O, "_run_rows_isolating_refusals",
                        lambda host, rows, *a, **k: ([("harness", "compile error: ...")] * len(rows), ""))
    assert len(isolation_problems(O.run_rows_host("node", ISOLATION_ROWS, tmp_path, "iso")[0])) == 2
