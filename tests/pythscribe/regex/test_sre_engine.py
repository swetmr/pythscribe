"""The matcher and the ops layer against CPython 3.14.7 (spec 25-09-26-lib-regex, plan R2 exit): V-E3 (CPython's OWN code
array fed to the Rust matcher), V-E4 (the full pipeline, both monomorphisations), every S-CL witness, the ops rows of
S-CNT / S-EM / S-IT that run on the engine, and the M-1 controls C-1 .. C-7, C-10, C-17 .. C-19, C-34 at their predicted
values. Every test goes through the ONE ABI (`abi::call`), never a Rust-only shortcut.
"""
from __future__ import annotations

import pytest

import _re_matchgen as MG
import _re_sre_diff as D
import _re_sre_exec as X

GATE_CASES = 1500


def _span(r):
    return None if r["ok"] is None else tuple(r["ok"][0][0])


S_CL = [
    # S-CL-B1
    ("ſ", "S", 2), ("ı", "I", 2), ("ı", "İ", 2), ("µ", "Μ", 2), ("[℀-ℯ]", "k", 2),
    ("[Ā-ı]", "i", 2), ("[Ā-ı]", "I", 2),
    # S-CL-B2
    (r"(-?)?(\d+)", "5", 0), (r"(\d*)?x", "x", 0), ("(?:a??)+", "a", 0), ("(?:(?=a)|a)*", "aa", 0),
    ("(?:a??)?a(?=a+)", "aaa", 0),
    # S-CL-B3
    ("(?<=(?>ab))c", "abc", 0), ("(?<=a{2}+)c", "aac", 0), ("(?<=(?>a|b))c", "bc", 0), ("(?<!(?>ab))c", "abc", 0),
]
SPOT_OPS = [
    # S-CL-B2's findall, S-CL-B4, S-E12, S-EM, S-IT's engine rows, S-CNT's engine rows
    X.case("(?:|a)*.", "ab", "findall"), X.case("", "\U0001f600a", "findall"),
    X.case("x*", "\U0001f600", "sub", tpl="-"), X.case(r"(\b\b|\s)*?", " \n", "sub", tpl="-"),
    X.case(r"([^a])*?", "b.a.", "split", 8, count=1), X.case(r"x*", "abc", "sub", tpl="-"),
    X.case(r"x*", "abxd", "sub", tpl="-"), X.case(r"\b", "a b", "split"), X.case("", "ab", "findall"),
    X.case(r"x*", "axb", "finditer"), X.case(r"\b|a", "aa", "finditer"), X.case("(?=a)|a", "aa", "finditer"),
    X.case("x*|b", "abc", "finditer"), X.case("a", "aaaa", "finditer", pos=1, endpos=3),
    X.case("a", "aaa", "finditer", pos=-5, endpos=99), X.case("", "aaa", "finditer", pos=2, endpos=1),
    X.case("a", "aba", "scanmatch"), X.case("(?:(a)|b)*", "ab", "match"), X.case(r"(?:(a)|b)\1", "b", "search"),
    X.case("(,)", "a,b,c", "split", count=1), X.case("a|b", "xb", "match"),
    *[X.case("a", "aa", "sub", tpl="x", count=c) for c in (-1, -2**63, 0, 1, 2**63 - 1)],
    *[X.case("(?=a)|a", "aa", "sub", tpl="<", count=c) for c in (3, 4, 5)],
    *[X.case("a", "bab", "split", count=c) for c in (-1, -2**63, 2**63 - 1)],
    X.case("", "ab", "split", count=3), X.case("(?=a)|a", "aa", "split", count=3), X.case("x*|b", "abc", "sub", tpl="-", count=5),
    X.case("a", "aa", "sub", tpl=r"\2", count=-1), X.case("(a)|b", "b", "sub", tpl=r"[\1]"),
    # pos > endpos reaches the matcher with ptr past end
    X.case("", "abc", "match", pos=2, endpos=1), X.case("$", "a\nc", "match", 8, pos=1, endpos=0),
    X.case(".*", "abc", "match", 16, pos=2, endpos=1), X.case("(?m)$", "abc", "match", pos=3, endpos=1),
]


def test_s_cl_witnesses():
    cases = [X.case(p, s, "search", f) for p, s, f in S_CL]
    assert X.diff(cases) == []


def test_ops_spots():
    assert X.diff(SPOT_OPS) == []


def test_v_e3_cpythons_code_on_the_rust_matcher():
    """V-E3: the matcher in isolation, so a matcher defect is separated from a compiler defect."""
    cases = [X.case(p, s, "search", f) for p, s, f in S_CL] + SPOT_OPS + MG.cases(GATE_CASES // 3)
    bad = X.diff(cases, own_code=True)
    assert not bad, f"{len(bad)} mismatches of {len(cases)}; first:\n" + "\n".join(bad[:15])


def test_v_e3_a_hand_built_opcode_the_parser_cannot_reach():
    """V-E3's hand-built arm: `CATEGORY_UNI_LINEBREAK` (no regex syntax emits it), through `_sre.compile`'s own check on
    the CPython side: U+2028 is a Unicode line break, `a` is not."""
    run = X.runner_native()
    code = [13, 4, 8, 16, 0, 1]  # IN <skip> CATEGORY CATEGORY_UNI_LINEBREAK FAILURE ; SUCCESS
    src = ("import _sre, re\np = _sre.compile('', 32, %r, 0, {}, (None,))\n"
           "print([bool(p.match(s)) for s in ('\\u2028', 'a')])\n" % code)
    rc, out, err = D.capped([*X.O.oracle("3.14"), "-c", src + "#"], "", timeout=30)
    assert rc == 0 and out.strip() == "[True, False]", err[-500:]
    got = [X.words(ln)[0] for ln in run([X.request("match", code=code, subject=s, width=4, flags=0) for s in (" ", "a")])]
    assert got == [X.STATUS_OK, X.STATUS_NO_MATCH]


def test_v_e4_full_pipeline_both_monomorphisations():
    cases = MG.cases(GATE_CASES)
    bad = X.diff(cases)
    assert not bad, f"{len(bad)} mismatches of {len(cases)}; first:\n" + "\n".join(bad[:15])


def test_v_e4_generator_is_not_vacuous():
    """The generated set reaches the matcher: most patterns compile and many match; a grammar that only produced errors
    would pass V-E4 on the error arm alone."""
    cases = MG.cases(GATE_CASES)
    cp = X.run_cpython(cases[:X.MAX_BATCH])
    ok = [r for r in cp if "ok" in r]
    assert len(ok) > 0.6 * len(cases[:X.MAX_BATCH]), len(ok)
    assert sum(1 for r in ok if r["ok"]) > 0.3 * len(ok)
    assert {c["op"] for c in cases} == {"match", "fullmatch", "search", "findall", "finditer", "scanmatch", "split", "sub"}


def test_plain_build_carries_no_fault():
    assert D.rust_faults() == []


# ------------------------------------------------------------------ the M-1 controls: GREEN = CPython, RED = predicted
def _two_sided(fault, pattern, subject, op, flags, green, red, value=_span, **kw):
    assert value(X.one(pattern, subject, op, flags, **kw)) == green
    assert D.rust_faults((fault,)) == [fault]
    assert value(X.one(pattern, subject, op, flags, faults=(fault,), **kw)) == red


def test_c1_ascii_digit_is_red():
    _two_sided("c1-digit-ascii", r"\d", "٣", "search", 0, (0, 1), None)


def test_c2_at_end_without_the_newline_arm_is_red():
    _two_sided("c2-at-end", "a$", "a\n", "search", 0, (0, 1), None)


def test_c3_the_r1_literal_rule_is_red():
    _two_sided("c3-literal-rule", "ſ", "S", "search", 2, (0, 1), None)
    _two_sided("c3-literal-rule", "ı", "I", "search", 2, (0, 1), None)


def test_c4_value_arm_is_red():
    _two_sided("c4-range-uni-ignore", "[℀-ℯ]", "k", "match", 2, (0, 1), None)


def test_c5_the_es_empty_iteration_rule_is_red():
    # (-?)?(\d+) on "5": groups ('', '5') on CPython, (None, '5') under the ES rule
    def groups(r):
        return tuple(None if a == -1 else "5"[a:b] for a, b in r["ok"][0][1:])
    _two_sided("c5-es-empty-iteration", r"(-?)?(\d+)", "5", "search", 0, ("", "5"), (None, "5"), value=groups)


def test_c6_advance_one_after_an_empty_match_is_red():
    _two_sided("c6-advance-one", r"(\b\b|\s)*?", " \n", "sub", 0, "-----", "- -\n-", value=lambda r: r["ok"][0], tpl="-")


def test_c7_split_dropping_groups_is_red():
    _two_sided("c7-split-drops-groups", "(,)", "a,b,c", "split", 0, ["a", ",", "b,c"], ["a", "b,c"],
               value=lambda r: r["ok"], count=1)


def test_c10_match_as_search_is_red():
    _two_sided("c10-match-as-search", "a|b", "xb", "match", 0, None, (1, 2))


def test_c17_groupref_to_a_non_participating_group_is_red():
    """C-17's prediction RE-DERIVED from the built code (validation 3.0; to be ratified by the reviewer). The spec's
    witness `search(r"(?:(a)|b)\\1", "b")` cannot go RED: `_compile_info` gives the pattern a minimum width of 2 (the
    branch's 1 plus the group reference's 1), so INFO rejects the 1-character subject before GROUPREF runs, and the mutant
    gives CPython's `None`. Subject `"bb"` passes INFO and reaches the mutated arm: `None` on CPython, `(0, 1)` RED."""
    assert _span(X.one(r"(?:(a)|b)\1", "b", faults=("c17-groupref-empty",))) is None
    _two_sided("c17-groupref-empty", r"(?:(a)|b)\1", "bb", "search", 0, None, (0, 1))


def test_c18_marks_reset_per_iteration_is_red():
    def groups(r):
        return tuple(None if a == -1 else "ab"[a:b] for a, b in r["ok"][0][1:])
    _two_sided("c18-reset-marks", "(?:(a)|b)*", "ab", "match", 0, ("a",), (None,), value=groups)


def test_c19_assert_without_the_back_step_is_red():
    _two_sided("c19-assert-no-back", "(?<=(?>ab))c", "abc", "search", 0, (2, 3), None)


@pytest.mark.parametrize("pattern,subject,op,kw", [
    ("", "ab", "findall", {}), ("x*", "abc", "sub", {"tpl": "-"}), (r"\b", "a b", "split", {}), ("x*", "axb", "finditer", {}),
])
def test_c34_scan_state_not_advanced_is_refused_at_position_0(pattern, subject, op, kw):
    """C-34 (guard E): the mutant's state out equals its state in at the FIRST empty match: the refusal, at pos 0, in
    every witness, never a hang (a timeout fails this control) and never a value."""
    assert "ok" in X.one(pattern, subject, op, **kw)
    r = X.one(pattern, subject, op, faults=("c34-no-must-advance",), **kw)
    assert r["err"]["kind"] == "NotImplementedError" and r["err"]["msg"] == "internal: scan did not advance", r
    assert r["err"]["pos"] == 0, r
