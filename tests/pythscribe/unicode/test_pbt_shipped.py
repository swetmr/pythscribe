"""V-U4 -- PBT, all-plane strings vs CPython 3.14.7 (spec 25-09-26-lib-full-unicode-strings, plan MU0 0.4).

Legs:
- the SHIPPED JS path on node, Bun and Deno: every op of every family over >= 500 derandomized draws (the D-S
  witnesses pinned as @example), op_host(x) == op_CPython(x) including exception type and message. The measured
  divergences are strict-xfail (_pbt_xfail.PBT_XFAIL); an op that stops diverging is XPASS(strict) = RED.
- the REFERENCE (ucd_ref) on the same text draws, table ops only: it must agree with CPython everywhere.
- the weak-generator control: the ASCII-only-table mutant of the reference is DETECTED with the full pools and NOT
  detected with ASCII-only pools (asserted), which proves the non-ASCII pools carry detection.
"""
from __future__ import annotations

import functools
import json
import shutil

import pytest

import _oracle as O
import _pbt_families as F
import _strategies as T
from _pbt_xfail import PBT_XFAIL


class PbtMismatch(AssertionError):
    """A family op diverges from CPython on the shipped runtime (the only failure a strict-xfail op may show)."""


@functools.lru_cache(maxsize=None)
def cpython_family(name):
    inputs, ops, setup = F.families()[name]
    w = O.scratch_dir(f"pbt_cp_{name}")
    try:
        p = w / f"cp_{name}.py"
        p.write_text(F.family_program(inputs, ops, setup), encoding="utf-8", newline="\n")
        r = O.run_python(O.oracle("3.14"), ["-W", "ignore", str(p)])
        assert r.returncode == 0, r.stderr[-3000:]
        return [[O.decode(v) for v in row] for row in O.last_json_line(r.stdout)]
    finally:
        shutil.rmtree(w, ignore_errors=True)


@functools.lru_cache(maxsize=None)
def host_family(host, name):
    inputs, ops, setup = F.families()[name]
    O.host_cmd(host)
    w = O.scratch_dir(f"pbt_{host}_{name}")
    try:
        mjs = O.compile_program(F.family_program(inputs, ops, setup), w, f"h_{name}")
        r = O.run_host(host, mjs)
        assert r.returncode == 0, f"{host} exit {r.returncode}: {r.stderr[-2000:]}"
        return [[O.decode(v) for v in row] for row in O.last_json_line(r.stdout)]
    finally:
        shutil.rmtree(w, ignore_errors=True)


FAMILY_OPS = [("text", op) for op, _ in F.TEXT_OPS] + [("pairs", op) for op, _ in F.PAIR_OPS] + [
    (f"num_{k}", k) for k in F.NUM_OPS] + [("format", "format"), ("fields", "str.format"), ("json", "json.dumps"),
                                          ("strptime", "strptime"), ("iso", "fromisoformat")]


def _params():
    out = []
    for fam, op in FAMILY_OPS:
        for h in O.HOSTS:
            x = PBT_XFAIL.get((fam, op, h))
            marks = [pytest.mark.xfail(strict=True, raises=PbtMismatch, reason=f"{x[0]}: measured {x[1]} mismatches, "
                                                                                 f"first {x[2]}")] if x else []
            out.append(pytest.param(fam, op, h, id=f"{fam}-{op}-{h}", marks=marks))
    return out


@pytest.mark.parametrize("fam,op,host", _params())
def test_pbt_shipped(fam, op, host):
    inputs, ops, _ = F.families()[fam]
    j = [name for name, _ in ops].index(op)
    exp, got = cpython_family(fam), host_family(host, fam)
    bad = [(inputs[i], got[i][j], exp[i][j]) for i in range(len(inputs)) if got[i][j] != exp[i][j]]
    if not bad:
        return
    msg = f"{fam}/{op} on {host}: {len(bad)} of {len(inputs)} differ; first {O.show(bad[0])}"
    if (fam, op, host) in PBT_XFAIL:
        raise PbtMismatch(msg)
    pytest.fail(msg)


def test_strategy_self_tests():
    """V-U4 strategy self-tests: >= 500 examples per family; `iso_input()` never draws a basic / basic-week date (the
    S19d artefact is outside the property by construction); `unicode_text()` never pairs two lone surrogates (D-S9);
    `strptime_input()` covers its required rule-7 branches."""
    fams = F.families()
    assert all(len(v[0]) >= T.MIN_EXAMPLES // 2 for v in fams.values())
    assert all(len(fams[k][0]) >= T.MIN_EXAMPLES for k in fams if k != "fields")
    assert not [s for fn, s in fams["iso"][0] if fn == "date" and T.is_basic_date(s)]
    assert all(T._no_pairing([ord(c) for c in s]) for s in fams["text"][0])
    fmts = [f for _d, f in fams["strptime"][0]]
    assert sum(1 for f in fmts if "%Y" in f and "%y" in f) * 8 >= len(fmts)     # the >= 1-in-8 required branch
    assert any(f.count("%j") and ("%m" in f or "%d" in f) for f in fmts)
    assert any(len(set(f.split("%")[1:])) < len(f.split("%")[1:]) for f in fmts)       # a repeated directive
    assert any(f == "%j %Y" and int(d.split()[0]) >= 60 for d, f in fams["strptime"][0])


# ------------------------------------------------------------------ the reference leg + the weak-generator control
TABLE_OPS = [op for op, _ in F.TEXT_OPS]
CP_TEXT = r'''
import json, sys, unicodedata
sys.path.insert(0, sys.argv[1])
import ucd_check
xs = json.loads(sys.stdin.read())
def fn(op):
    if op in ("NFC", "NFD", "NFKC", "NFKD"):
        return lambda s: unicodedata.normalize(op, s)
    if op == "repr":
        return repr
    return getattr(str, op)
ops = json.loads(sys.argv[2])
print(json.dumps([[ucd_check.outcome(fn(op), s) for op in ops] for s in xs]))
'''


def _ref_fn(u, op):
    if op in ("NFC", "NFD", "NFKC", "NFKD"):
        return lambda s: u.normalize(op, s)
    if op == "repr":
        return u.repr_str
    return getattr(u, op)


def _mismatches(u, xs):
    r = O.run_python(O.oracle("3.14"), ["-c", CP_TEXT, str(O.UCD_TOOLS), json.dumps(TABLE_OPS)],
                     input_text=json.dumps(xs))
    assert r.returncode == 0, r.stderr[-2000:]
    exp = json.loads(r.stdout)
    ref = [[O.ucd_check.outcome(_ref_fn(u, op), s) for op in TABLE_OPS] for s in xs]
    ref = json.loads(json.dumps(ref))
    return [(xs[i], TABLE_OPS[j]) for i in range(len(xs)) for j in range(len(TABLE_OPS)) if ref[i][j] != exp[i][j]]


def test_reference_pbt_agrees():
    """The reference decoder (the semantics MU1/MU2 transliterate) agrees with CPython on every text draw."""
    xs = F.families()["text"][0]
    assert _mismatches(O.ucd_ref.default(), xs) == []


def test_weak_generator_control():
    """CONTROL (V-U4 weak-generator): the ASCII-only-table mutant is detected by the full pools and NOT by ASCII-only
    pools -- the test asserts that failure to detect."""
    mutant = O.ucd_ref.mutant(O.ucd_ref.default().blob, "ascii-only")
    full = F.families()["text"][0]
    weak = T.draw(T.unicode_text(ascii_only=True), T.MIN_EXAMPLES)
    assert _mismatches(mutant, full), "the full pools did not detect the ASCII-only-table mutant"
    assert _mismatches(mutant, weak) == [], "ASCII-only pools 'detected' an ASCII-only-table mutant (harness error)"
