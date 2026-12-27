"""Property-based tests of the v2 rules (spec 19-11-26 validation.md section 5, T2-T22).

Every property compares the v2 authority (``tools.evidence.v2`` / ``closure``) with the rule RESTATED in this
file from the spec text, never with the implementation's own evaluator. The shipped-path controls are
``test_evidence_v2.py`` / ``tools.evidence.selftest_v2``; these explore the input spaces a hand-picked control
misses.
"""
from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.evidence import closure, core, v2  # noqa: E402

SET = settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
POLICY = json.loads((ROOT / "assurance/policies.json").read_text())["policies"]["policy"]["1"]


# ---------------------------------------------------------------- T6: policy/1, restated from section 5.4
def restated_policy1(i):
    if i["class"] == "advisory":
        return "advisory"
    if i["evidence_kind"] == "UNKNOWN":
        return "advisory"
    rk, v = i["record_kind"], i["verdict"]
    if rk in ("finding", "summary") and v == "diverges" and i["accepted_direct"]:
        return "RED"
    if rk == "finding" and v == "diverges":
        return "advisory"
    if rk == "finding" and v == "inconclusive":
        return "advisory"
    if rk == "summary" and v == "diverges":
        return "advisory"
    if rk == "summary" and i["counts_inconclusive_positive"]:
        return "advisory"
    if rk in ("summary", "finding") and v in ("match", "refused"):
        return "info"
    return "advisory"


def test_t6_policy_total_and_equal_to_its_restatement():
    axes = dict(record_kind=["finding", "summary", "waiver", "revision", "migration"], evidence_kind=list(v2.KINDS),
                **{"class": ["deterministic", "advisory"]}, verdict=["match", "refused", "diverges", "inconclusive"],
                accepted_direct=[True, False], counts_inconclusive_positive=[True, False])
    n = 0
    for combo in itertools.product(*axes.values()):
        i = dict(zip(axes, combo))
        matches = [r for r in POLICY if v2.row_matches(r["when"], i)]
        assert matches, i                                   # total: the default row always matches
        assert v2.own_level(POLICY, i) == restated_policy1(i), i
        n += 1
    assert n == 5 * 6 * 2 * 4 * 2 * 2


@given(st.lists(st.sampled_from(v2.LEVELS), max_size=6), st.sampled_from(v2.LEVELS), st.sampled_from(v2.LEVELS))
@SET
def test_t12_aggregation_monotone(children, own, extra):
    rank = {"info": 0, "advisory": 1, "RED": 2}
    a = v2.level_max(own, *children)
    b = v2.level_max(own, *children, extra)
    assert rank[b] >= rank[a]
    assert a == max([own, *children], key=rank.get)


# ---------------------------------------------------------------- T5: the classification space
CLS = {"headers": ["x-registry"], "rules": [
    {"outcome": "confirmed_absence", "when": {"status": [404], "transport": ["completed"]}},
    {"outcome": "confirmed_presence", "when": {"status": [200], "transport": ["completed"]}},
    {"outcome": "auth_failure", "when": {"status": [401, 403], "transport": ["completed"]}},
    {"outcome": "timeout", "when": {"transport": ["connect_timeout", "read_timeout"]}},
    {"outcome": "error", "when": {}}]}


def restated_cls(transport, status):
    if transport == "completed" and status == 404:
        return "confirmed_absence"
    if transport == "completed" and status == 200:
        return "confirmed_presence"
    if transport == "completed" and status in (401, 403):
        return "auth_failure"
    if transport in ("connect_timeout", "read_timeout"):
        return "timeout"
    return "error"


@given(st.sampled_from(v2.TRANSPORTS), st.integers(100, 599), st.sampled_from([None, "a" * 64]),
       st.sampled_from(["0" * 64, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"]))
@SET
def test_t5_classification_exactly_one_outcome_per_cell(transport, status, header, body):
    resp = {"body_sha256": body, "headers": {"x-registry": header}, "status": status} if transport == "completed" else None
    env = {"transport": transport, "response": resp}
    out = v2.classify(CLS, env)
    assert out in v2.OUTCOMES
    assert out == restated_cls(transport, status if resp else None)


# ---------------------------------------------------------------- T22: domains
def restated_size(d):
    return sum(hi - lo + 1 for lo, hi in d["ranges"]) if d["form"] == "integer_ranges" else len(d["members"])


@given(st.lists(st.tuples(st.integers(-10 ** 6, 10 ** 6), st.integers(0, 50)), min_size=1, max_size=5),
       st.integers(-10 ** 6 - 60, 10 ** 6 + 60))
@SET
def test_t22_integer_ranges_size_and_membership(spans, case):
    ranges = sorted([[lo, lo + w] for lo, w in spans])
    dfn = {"form": "integer_ranges", "ranges": ranges}
    disjoint = all(a[1] < b[0] for a, b in zip(ranges, ranges[1:]))
    assert (v2.definition_errors(dfn) == []) == disjoint
    if disjoint:
        assert v2.def_size(dfn) == restated_size(dfn)
        assert v2.def_member(dfn, case) == any(lo <= case <= hi for lo, hi in ranges)
        assert v2.def_member(dfn, True) is False and v2.def_member(dfn, str(case)) is False


@given(st.lists(st.one_of(st.integers(-5, 5), st.text(max_size=3)), max_size=6), st.one_of(st.integers(-5, 5), st.text(max_size=3)))
@SET
def test_t22_members_form(ms, case):
    dfn = {"form": "members", "members": ms}
    ok = bool(ms) and v2.is_set(ms)
    assert (v2.definition_errors(dfn) == []) == ok
    if ok:
        assert v2.def_member(dfn, case) == any(type(m) is type(case) and m == case for m in ms)


# ---------------------------------------------------------------- T16: output-pattern matching
SEG = st.text(alphabet="abcXYZ019_.-/\\", min_size=0, max_size=8)


@given(SEG)
@SET
def test_t16_output_pattern_exact_registered_match_only(seg):
    pat = "tests/conformance/{corpus}/baseline.json"
    path = f"tests/conformance/{seg}/baseline.json"
    want = (seg not in ("", ".", "..") and "/" not in seg and "\\" not in seg and seg[0] not in ".-")
    assert (v2.match_output(pat, path) is not None) == want
    for bad in ("tests/conformance/a/../b/baseline.json", "./tests/conformance/a/baseline.json",
                "tests/conformance/a/baseline.json/", "Tests/conformance/a/baseline.json",
                "tests\\conformance\\a\\baseline.json", "tests/conformance/a/Baseline.json"):
        assert v2.match_output(pat, bad) is None


# ---------------------------------------------------------------- T10: projection exactness
@given(st.dictionaries(st.text(min_size=1, max_size=4), st.text(max_size=4), max_size=4),
       st.dictionaries(st.text(min_size=1, max_size=6), st.integers(), max_size=3))
@SET
def test_t10_projection_carries_exactly_its_members(programs, extra):
    doc = dict(extra)
    doc["programs"] = programs
    a = closure.project("manifest", 1, json.dumps(doc).encode())
    b = closure.project("manifest", 1, json.dumps(dict(reversed(list(doc.items()))), ensure_ascii=True).encode())
    assert a == b == {"programs": programs}
    assert closure.stored_bytes(a) == closure.stored_bytes(b)
    p = closure.Projection("manifest", a)
    for k in extra:
        if k != "programs":
            try:
                p.get(k)
                raise AssertionError("a member outside the projection was readable")
            except closure.MemberOutside:
                pass


# ---------------------------------------------------------------- T7: the compatibility relation, restated (5.1)
SPEC_5_1 = {
    "kernel-replay": ({"FORMAL_PROOF": {"match", "diverges", "inconclusive"}, "UNKNOWN": {"inconclusive"}},
                      "machine-checked"),
    "bounded-model-check": ({"UNKNOWN": {"inconclusive"}}, "bounded-model-checked"),
    "translation-validation": ({"UNKNOWN": {"inconclusive"}}, "credible-compilation"),
    "differential": ({"DIFFERENTIAL_TEST": {"match", "refused", "diverges", "inconclusive"},
                      "UNKNOWN": {"inconclusive"}}, "tested"),
    "audit": ({"UNKNOWN": {"inconclusive"}}, "trusted"),
    "exhaustive-check": ({"EXHAUSTIVE_FINITE_CHECK": {"match", "diverges", "inconclusive"},
                          "UNKNOWN": {"inconclusive"}}, "tested"),
    "static-analysis": ({"STATIC_FINDING": {"diverges", "match", "inconclusive"}, "UNKNOWN": {"inconclusive"}},
                        "trusted"),
    "statistical": ({"STATISTICAL_ESTIMATE": {"match", "diverges", "inconclusive"}, "UNKNOWN": {"inconclusive"}},
                    "tested"),
}


def test_t7_relation_exhaustion():
    verdicts = ("match", "refused", "diverges", "inconclusive")
    labels = tuple(core.STRENGTH_RANK)
    assert set(v2.RELATION) == set(SPEC_5_1)
    for mech, kind, verdict, label in itertools.product(SPEC_5_1, v2.KINDS, verdicts, labels):
        kinds, lab = SPEC_5_1[mech]
        row = v2.RELATION[mech]
        assert (kind in row["kinds"]) == (kind in kinds)
        if kind in kinds:
            assert (verdict in row["verdicts"][kind]) == (verdict in kinds[kind])
        assert (label == row["label"]) == (label == lab)
        assert core.mechanism_labels(mech) == ((lab,) if mech not in core.MECHANISM_LABELS
                                               else core.MECHANISM_LABELS[mech])


# ---------------------------------------------------------------- T8: the three-state scope table (5.2)
SPEC_5_2_NA = {   # (member, kind) cells where NOT_APPLICABLE is allowed
    ("constructs", "DIFFERENTIAL_TEST"), ("constructs", "STATISTICAL_ESTIMATE"),
    ("inputs", "FORMAL_PROOF"), ("inputs", "EXHAUSTIVE_FINITE_CHECK"), ("inputs", "STATIC_FINDING"),
    ("space", "FORMAL_PROOF"), ("space", "STATIC_FINDING"), ("space", "DIFFERENTIAL_TEST"),
    ("space", "STATISTICAL_ESTIMATE"),
    ("model", "EXHAUSTIVE_FINITE_CHECK"), ("model", "STATIC_FINDING"), ("model", "DIFFERENTIAL_TEST"),
    ("model", "STATISTICAL_ESTIMATE"),
    ("oracle_statement", "FORMAL_PROOF"), ("oracle_statement", "EXHAUSTIVE_FINITE_CHECK"),
    ("oracle_statement", "STATIC_FINDING"), ("oracle_statement", "UNKNOWN"),
    ("sample", "FORMAL_PROOF"), ("sample", "EXHAUSTIVE_FINITE_CHECK"), ("sample", "STATIC_FINDING"),
    ("sample", "DIFFERENTIAL_TEST"), ("sample", "UNKNOWN"),
}


def _checker():
    reg = core.load_registry(ROOT)
    pol, asm, _ = v2.load_v2_context(ROOT)
    ck = v2.Checker(ROOT, "public", reg, pol, asm, None, closure.Reader(ROOT, []), v2.Reporter())
    ck.cur = {"record_id": "ev2-" + "0" * 64, "record_kind": "finding"}
    return ck


def _scope_codes(kind, member, state):
    ck = _checker()
    sc = {m: (v2.NA if (m, kind) in SPEC_5_2_NA else v2.UNKNOWN) for m in v2.SCOPE_TABLE}
    sc["external"] = []
    if kind in ("DIFFERENTIAL_TEST", "STATISTICAL_ESTIMATE"):
        sc["oracle_statement"] = "CPython 3.14.7 is the oracle for the tested environment; agreement on the inputs tried is not a proof that coverage is complete."
    if state == "unknown":
        sc[member] = v2.UNKNOWN
    if state == "absent":
        sc.pop(member)
    elif state == "na":
        sc[member] = v2.NA
    rec = {"scope": sc, "producer": "x", "path": "y", "producer_version": "0" * 40}
    ck.check_scope(rec, rec, kind)
    return {c for c, _ in ck.rep.items if c.startswith("INV-3")}


def test_t8_three_state_scope_every_cell():
    for kind, member in itertools.product(v2.KINDS, v2.SCOPE_TABLE):
        assert _scope_codes(kind, member, "absent") == {"INV-3:scope-member-absent"}, (kind, member)
        na = _scope_codes(kind, member, "na")
        assert (na == set()) == ((member, kind) in SPEC_5_2_NA), (kind, member, na)
        unk = _scope_codes(kind, member, "unknown")
        if member == "oracle_statement" and kind == "DIFFERENTIAL_TEST":
            assert unk == {"INV-3:oracle-statement"}
        else:
            assert unk == set(), (kind, member, unk)


# ---------------------------------------------------------------- T15: `self` canonical form
@given(st.sampled_from(["self", "SELF", "self ", " self", "Self", "selfx", "ev2-" + "0" * 64]),
       st.sampled_from(["establishes", "supported_by", "establishing.produced_by", "migrates"]))
@SET
def test_t15_self_only_literal_only_in_its_two_fields(tok, field):
    ck = _checker()
    ck.cur = {"record_id": "ev2-" + "1" * 64, "record_kind": "finding"}
    allow = field in ("supported_by", "establishing.produced_by")
    got = ck.resolve(field, tok, allow_self=allow)
    codes = {c for c, _ in ck.rep.items}
    if tok == "self" and allow:
        assert got is ck.cur and not codes
    elif tok == "self":
        assert codes == {"INV-24:self-misplaced"}
    else:
        assert got is None and codes and "INV-24:self-misplaced" not in codes


# ---------------------------------------------------------------- T2: statistical bounds (sample rules)
@given(st.integers(-2, 5), st.integers(-2, 12), st.integers(-1, 12), st.integers(-2, 12), st.integers(-1, 12),
       st.integers(0, 101), st.integers(-1, 101))
@SET
def test_t2_sample_bounds(n, rn, rd, bn, bd, ln, ld):
    ck = _checker()
    sc = {m: v2.NA for m in v2.SCOPE_TABLE}
    sc.update({"subjects": v2.UNKNOWN, "inputs": v2.UNKNOWN, "assumptions": v2.UNKNOWN, "platform": v2.UNKNOWN,
               "versions": v2.UNKNOWN, "oracle_statement": v2.UNKNOWN, "external": [],
               "sample": {"population": v2.UNKNOWN, "n": n, "rate": {"num": rn, "den": rd},
                          "bound": {"num": bn, "den": bd}, "level": {"num": ln, "den": ld}}})
    rec = {"scope": sc, "producer": "x", "path": "y", "producer_version": "0" * 40}
    ck.check_scope(rec, rec, "STATISTICAL_ESTIMATE")
    bad = any(c == "INV-14:sample" for c, _ in ck.rep.items)
    want_bad = (n <= 0 or rd <= 0 or bd <= 0 or ld <= 0 or not (0 <= rn <= rd) or not (0 <= bn <= bd)
                or not (0 < ln < ld))
    assert bad == want_bad
