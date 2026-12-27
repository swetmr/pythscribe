"""V-U5 -- the poisoned-prototype harness (spec 25-09-26-lib-full-unicode-strings, plan MU0 0.5).

poison_host.mjs replaces every host Unicode facility the semantics must not use (casing, normalize, trim,
localeCompare, \\p{}/`i` regexes, comparator-less sort, parseFloat/parseInt/Number on text, Intl.Collator/Segmenter)
with a wrapper that throws and LOGS HostUnicodeUsed on a non-ASCII receiver. Run against the SHIPPED runtime the
casing / normalize / sort / parser rows fire: those are strict-xfail (_spots.POISON_FIRED, measured), and MU1 empties
the table. One node process per program (<= 60 s), at most 4 at a time.
"""
from __future__ import annotations

import functools
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import _oracle as O
import _pbt_families as F
import _spots as SP

HARNESS = Path(__file__).with_name("poison_host.mjs")


class PoisonFired(AssertionError):
    """The measured host-Unicode use of the shipped runtime (the only failure a strict-xfail row may show)."""


def _node_poisoned(harness: Path, *args, timeout=O.CHILD_TIMEOUT):
    return subprocess.run([*O.host_cmd("node"), str(harness), *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", errors="surrogateescape", timeout=timeout)


def _log(stderr: str):
    m = re.findall(r"POISON-LOG (.*)", stderr)
    return json.loads(m[-1]) if m else None


def test_poisons_selftest():
    """Every poison throws HostUnicodeUsed on 'é' and passes on 'e'; Number stays a working namespace."""
    r = _node_poisoned(HARNESS, "--selftest")
    got = json.loads(r.stdout)
    assert r.returncode == 0 and got["problems"] == [], got
    assert len(got["poisoned"]) == 24


def test_inert_poison_mutant_is_red(tmp_path):
    """CONTROL: a copy of the harness that silently stops wrapping one facility (toLowerCase dropped from the list it
    poisons) makes the self-test RED, naming it."""
    src = HARNESS.read_text(encoding="utf-8")
    old = 'for (const m of ["toLowerCase", "toUpperCase",'
    assert src.count(old) == 1
    mutant = tmp_path / "poison_host.mjs"
    mutant.write_text(src.replace(old, 'for (const m of ["toUpperCase",'), encoding="utf-8")
    r = _node_poisoned(mutant, "--selftest")
    got = json.loads(r.stdout)
    assert r.returncode == 1 and "String.prototype.toLowerCase: not poisoned" in got["problems"], got


@functools.lru_cache(maxsize=None)
def poisoned_rows():
    """{row id: (outcome, poisons that fired)} -- each row its own program and node process."""
    w = O.scratch_dir("poison_rows")
    try:
        def job(r):
            try:
                mjs = O.compile_program(O.row_program([(r["setup"], r["expr"])]), w, "p_" + r["id"].replace("-", "_"))
            except O.CompileError as e:
                return r["id"], O.compile_outcome(e), []
            p = _node_poisoned(HARNESS, mjs)
            log = _log(p.stderr)
            try:
                out = O.decode(O.last_json_line(p.stdout)[0])
            except (ValueError, IndexError, json.JSONDecodeError):
                out = ("harness", p.stderr[-500:])
            return r["id"], out, (sorted({x.split(" ")[0] for x in log}) if log is not None else ["NO-POISON-LOG"])
        return {i: (o, fired) for i, o, fired in O.run_parallel(job, SP.ROWS)}
    finally:
        shutil.rmtree(w, ignore_errors=True)


def _row_params():
    out = []
    for r in SP.ROWS:
        fired = SP.POISON_FIRED.get(r["id"])
        value_x = SP.XFAIL.get((r["id"], "node"))
        marks = []
        if fired or value_x:
            marks = [pytest.mark.xfail(strict=True, raises=PoisonFired,
                                       reason=f"host Unicode used: {fired}" if fired else f"value: {value_x[0]}")]
        out.append(pytest.param(r, id=r["id"], marks=marks))
    return out


@pytest.mark.parametrize("row", _row_params())
def test_poisoned_spot(row):
    """Each S-row compiled for real and run poisoned: equal to CPython AND no HostUnicodeUsed fired."""
    from test_spots_shipped import cpython_results
    got, fired = poisoned_rows()[row["id"]]
    exp = cpython_results()[row["id"]]
    measured = SP.POISON_FIRED.get(row["id"], [])
    if fired:
        if fired == measured:
            raise PoisonFired(f"{row['expr']}: host Unicode used ({fired})")
        pytest.fail(f"{row['expr']}: poisons fired {fired} (measured {measured or 'none'})")
    if measured:
        return          # the row stopped using host Unicode: XPASS(strict) -- unless its value is still wrong
    if got != exp:
        x = SP.XFAIL.get((row["id"], "node"))
        if x and O.show(got) in (x[1], SP.POISON_ROW_VALUE.get(row["id"])):
            raise PoisonFired(f"{row['expr']}: no poison, but the measured value divergence {x[0]}")
        pytest.fail(f"{row['expr']}: poisoned run {O.show(got)} != CPython {O.show(exp)}")


# ------------------------------------------------------------------ a >= 2,000-example PBT slice, poisoned
SLICE = [("text", op) for op, _ in F.TEXT_OPS] + [("pairs", op) for op, _ in F.PAIR_OPS] + [
    (f"num_{k}", k) for k in F.NUM_OPS]
POISON_PBT_FIRED = SP.POISON_PBT_FIRED


@functools.lru_cache(maxsize=None)
def poisoned_family_op(fam, op):
    inputs, ops, setup = F.families()[fam]
    one = [(n, e) for n, e in ops if n == op]
    w = O.scratch_dir("poison_pbt")
    try:
        mjs = O.compile_program(F.family_program(inputs, one, setup), w, f"pp_{fam}_{op}".replace(".", "_"))
        p = _node_poisoned(HARNESS, mjs)
        log = _log(p.stderr)
        return sorted({x.split(" ")[0] for x in log}) if log is not None else ["NO-POISON-LOG"]
    finally:
        shutil.rmtree(w, ignore_errors=True)


def test_poison_slice_is_at_least_2000_examples():
    fams = F.families()
    assert sum(len(fams[f][0]) for f in {f for f, _ in SLICE}) >= 2000


def _slice_params():
    out = []
    for fam, op in SLICE:
        fired = POISON_PBT_FIRED.get((fam, op))
        marks = [pytest.mark.xfail(strict=True, raises=PoisonFired, reason=f"host Unicode used: {fired}")] if fired else []
        out.append(pytest.param(fam, op, id=f"{fam}-{op}", marks=marks))
    return out


@pytest.mark.parametrize("fam,op", _slice_params())
def test_poisoned_pbt_slice(fam, op):
    """The family op over every draw, poisoned: no HostUnicodeUsed (the value side is test_pbt_shipped's)."""
    fired = poisoned_family_op(fam, op)
    if not fired:
        return
    if fired == POISON_PBT_FIRED.get((fam, op)):
        raise PoisonFired(f"{fam}/{op}: host Unicode used ({fired})")
    pytest.fail(f"{fam}/{op}: poisons fired {fired} (measured {POISON_PBT_FIRED.get((fam, op), 'none')})")
