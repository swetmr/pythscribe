"""V-E1 (parser) and V-E2 (compiler) -- the Rust `sre` port against CPython 3.14.7's own `re._parser` / `re._compiler`
(spec 25-09-26-lib-regex, plan R1 exit). CPython generates, `sre_diff` answers, this file compares (`_re_sre_diff.py`).

Property: for every (pattern, flags) the Rust `dump()` text equals `re._parser.parse(p, f).dump()`'s stdout, the Rust
code array equals `re._compiler._code(p, f)` word for word (plus `groups`, `groupindex`, `flags` and the `dis()` text),
and every error's `(kind, msg, pos, lineno, colno)` equals CPython's; `parse_template` likewise. The documented
divergences (requirements 4.2.1 depth bound; 4.8 `\\N{...}` refusal) are accepted by name, nothing else.

Paired controls (validation 3.1): C-27 (`\\Z` as the letter Z), C-28 (range error position), C-39 (overflow as
PatternError), C-4's compiler arm (RANGE_UNI_IGNORE for a BMP range) -- each a `fault-<name>` build of `sre_diff` whose
RED is the exact predicted mismatch -- and C-29 (a driver comparing `dump()`'s return value fails its self-check).
"""
from __future__ import annotations

import pytest

import _re_regen as G
import _re_sre_diff as D

GATE_PATTERNS = 1200          # generated (pattern, flags) draws per run, plus the pinned corpus
GATE_TEMPLATES = 300


def _cases(pairs):
    out = []
    for p, f in pairs:
        out.append(D.case("parse", p, f))
        out.append(D.case("code", p, f))
    return out


def test_driver_self_check():
    """C-29's GREEN arm: CPython's dump is captured from stdout (`a|b`, `\\Z` equal the evidence literals)."""
    D.self_check()


def test_c29_driver_comparing_the_return_value_is_red(monkeypatch):
    """CONTROL C-29: a driver that compares `dump()`'s RETURN value (None on both sides) fails the self-check naming
    `a|b` and the captured `None`, before any comparison can pass."""
    src = D.CPYTHON_SIDE
    assert src.count('return {"ok": captured(lambda: p.dump())}') == 1
    monkeypatch.setattr(D, "CPYTHON_SIDE", src.replace('return {"ok": captured(lambda: p.dump())}', 'return {"ok": p.dump()}'))
    with pytest.raises(AssertionError) as ei:
        D.self_check()
    msg = str(ei.value)
    assert "a|b" in msg and "None" in msg and "IN\\n  LITERAL 97\\n  LITERAL 98\\n" in msg


def test_v_e1_v_e2_pinned_and_generated():
    """The pinned corpus (the r3 boundaries, every S-CL-B1 pattern, the evidence/r2 CODE rows, the 300/301 depth
    witnesses) plus GATE_PATTERNS derandomized draws of the full grammar, parse AND code."""
    D.self_check()
    cases = _cases(G.pattern_cases(GATE_PATTERNS))
    bad = D.diff(cases)
    assert not bad, f"{len(bad)} mismatches of {len(cases)} cases; first:\n" + "\n".join(bad[:25])


def test_v_e1_templates():
    cases = [D.case("template", p, 0, t) for p, t in G.template_cases(GATE_TEMPLATES)]
    bad = D.diff(cases)
    assert not bad, f"{len(bad)} mismatches of {len(cases)} cases; first:\n" + "\n".join(bad[:25])


def test_v_e1_maxgroups_boundary_through_the_preset_counter():
    """MAXGROUPS-1 / MAXGROUPS / +1 by the parser's counter, driven through the preset entry on both sides (never a
    10^9-group pattern): named and unnamed groups, parse and code. The unnamed MAXGROUPS+1 row is CPython's own
    `len(None)` TypeError against the port's PatternError (documented in `_re_sre_diff.documented_too_many_groups_quirk`)."""
    m = G.MAXGROUPS
    cases = []
    for preset in (m - 3, m - 2, m - 1):
        for pat in ("(a)", "(?P<n>a)", "(?:a)(b)"):
            cases.append(D.case("parse", pat, 0, preset=preset))
            cases.append(D.case("code", pat, 0, preset=preset))
    bad = D.diff(cases)
    assert not bad, "\n".join(bad)
    # and the boundary is real: MAXGROUPS-1 preset + one group is the error on BOTH sides (not just "accepted")
    cp = D.run_cpython([D.case("parse", "(?P<n>a)", 0, preset=m - 1)])[0]
    assert cp["err"]["msg"] == "too many groups" and cp["err"]["pos"] == 4, cp


def test_v_e1_v_e2_depth_divergence_is_the_documented_one():
    """S-DEPTH natively: 300 levels of each recursive family equal CPython; 301 is the port's loud RecursionError where
    CPython still compiles -- the accept rule covers exactly that shape (nesting > 300), nothing shallower."""
    fams = [("(?:", ")"), ("(?<=", ")"), ("(?:", ")*"), ("(a)(?(1)", ")")]
    ok = _cases([(o * 300 + "a" + c * 300, 0) for o, c in fams])
    assert D.diff(ok) == []
    deep = _cases([(o * 301 + "a" + c * 301, 0) for o, c in fams])
    rs = D.run_rust(deep)
    assert all(r.get("err", {}).get("kind") == "RecursionError" for r in rs), rs
    assert D.diff(deep) == []
    # the accept rule does not fire on a shallow pattern
    assert D.documented_depth_divergence(D.case("parse", "(a)", 0), {"ok": "x"},
                                         {"err": {"kind": "RecursionError", "msg": "", "pos": None, "lineno": None,
                                                  "colno": None}}) is False


# ------------------------------------------------------------------ the M-1 controls (fault builds of sre_diff)
def _one(case, faults):
    cp = D.run_cpython([case])[0]
    rs = D.run_rust([case], faults)[0]
    return cp, rs, D.mismatch(case, cp, rs)


def test_groupindex_order_is_compared():
    """review r1 N2: `Pattern.groupindex` order is observable (`list(p.groupindex)`), so V-E2 compares it as an ordered
    item list. GREEN: the port's insertion order equals CPython's for `(?P<z>x)(?P<a>y)(?P<m>z)`. CONTROL: the same
    names in sorted order (a name-sorted regression) is named as a groupindex mismatch."""
    c = D.case("code", "(?P<z>x)(?P<a>y)(?P<m>z)", 0)
    cp, rs, m = _one(c, ())
    assert m is None and list(rs["ok"]["groupindex"]) == ["z", "a", "m"] == list(cp["ok"]["groupindex"])
    sorted_rs = {"ok": {**rs["ok"], "groupindex": dict(sorted(rs["ok"]["groupindex"].items()))}}
    assert sorted_rs["ok"]["groupindex"] == cp["ok"]["groupindex"]  # equal as dicts: the old comparison passed it
    bad = D.mismatch(c, cp, sorted_rs)
    assert bad and "groupindex differs" in bad, bad


def test_plain_build_carries_no_fault():
    assert D.rust_faults() == []


def test_c27_z_as_letter_is_red():
    """CONTROL C-27 (V-E1): `\\Z` read as the letter Z -> the first differing dump line, CPython `AT AT_END_STRING`,
    Rust `LITERAL 90`; GREEN without the fault."""
    assert D.rust_faults(("c27-z-literal",)) == ["c27-z-literal"]
    c = D.case("parse", "\\Z", 0)
    cp, rs, m = _one(c, ("c27-z-literal",))
    assert cp["ok"] == "AT AT_END_STRING\n" and rs["ok"] == "LITERAL 90\n"
    assert m and "AT AT_END_STRING" in m and "LITERAL 90" in m
    assert _one(c, ())[2] is None


def test_c28_range_error_position_is_red():
    """CONTROL C-28 (V-E1): the range error positioned at the range's END character -> `[b-a]` pos 3 != 1 (message equal)."""
    c = D.case("parse", "[b-a]", 0)
    cp, rs, m = _one(c, ("c28-range-pos",))
    assert cp["err"]["msg"] == rs["err"]["msg"] == "bad character range b-a"
    assert (cp["err"]["pos"], rs["err"]["pos"]) == (1, 3)
    assert m and "'pos': 3" in m and "'pos': 1" in m
    assert _one(c, ())[2] is None


def test_c39_overflow_as_pattern_error_is_red():
    """CONTROL C-39 (S-OVF): the repeat-bound overflow raised as PatternError -> kind `PatternError != OverflowError`,
    msg `the repetition number is too large`, pos 13 (the tokenizer position after `}`)."""
    c = D.case("parse", "a{4294967295}", 0)
    cp, rs, m = _one(c, ("c39-overflow-as-error",))
    assert cp["err"]["kind"] == "OverflowError" and cp["err"]["pos"] is None
    assert rs["err"]["kind"] == "PatternError" and rs["err"]["msg"] == "the repetition number is too large"
    assert rs["err"]["pos"] == 13
    assert m and "OverflowError" in m and "PatternError" in m
    assert _one(c, ())[2] is None


def test_c4_compiler_arm_range_uni_ignore_is_red():
    """CONTROL C-4's compiler arm (V-E2): a BMP range under IGNORECASE compiled as RANGE_UNI_IGNORE (no charmap fixup
    over the members) -> V-E2 names the first differing word for the spec's witness `[℀-ℯ]` (U+2100-U+212F) under re.I:
    word 6, the IN_UNI_IGNORE skip (CPython 100, Rust 5); word 7 is CPython BIGCHARSET (10) vs Rust RANGE_UNI_IGNORE
    (42). (The value arm, `match("[℀-ℯ]", "k", re.I)`, needs the matcher: R3.)"""
    c = D.case("code", "[℀-ℯ]", 2)
    cp, rs, m = _one(c, ("c4-range-uni-ignore",))
    # the first differing word is the IN_UNI_IGNORE skip (6: 100 vs 5); word 7 is BIGCHARSET (10) vs RANGE_UNI_IGNORE (42)
    assert cp["ok"]["code"][7] == 10 and rs["ok"]["code"][7] == 42
    assert (cp["ok"]["code"][6], rs["ok"]["code"][6]) == (100, 5)
    assert m and "code differs at word 6" in m
    assert _one(c, ())[2] is None
