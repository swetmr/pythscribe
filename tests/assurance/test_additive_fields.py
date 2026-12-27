"""Spec D9-D12 (user 2026-10-08): the additive nullable v1 fields failure_class / independence and the
revision record kind with revision_class.

SPOT: the real 767-line ``assurance/evidence.jsonl`` is byte-identical to the base commit and validates
unchanged, every record reading null for every new field. Property/differential: every enum value
round-trips through finalize -> canonical line -> validator, with schema_subset and jsonschema agreeing;
out-of-enum values, JSON null and kind-misplaced fields are rejected by both. D11: the rendering never
shows an independence above the record's own; a renderer that infers one goes RED.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from jsonschema import Draft202012Validator, FormatChecker

from tools.evidence import core, render, schema_subset, selftest, validate

REAL = Path(core.__file__).resolve().parents[2]
#: The record file as it stood on dev main ec2a96f7, before D9: 767 lines, pinned by sha256 so the SPOT holds
#: without git history (the public mirror) and keeps holding after later appends (append-only prefix).
N_EXISTING = 767
PRE_D9_SHA256 = "5da3bd322355ba7e8bd33ad827cc2c90b974b0a5dc79fbc386ec12f68114e807"
SCHEMA_DOC = json.loads((REAL / core.SCHEMA).read_text(encoding="utf-8"))
JS = Draft202012Validator(SCHEMA_DOC, format_checker=FormatChecker())
SUB = schema_subset.load(SCHEMA_DOC)
SPEC_ENUMS = {                         # requirements.md section 4 rows (D9); a drift is a spec change
    "failure_class": ["n-plus-1", "missing-tenant-filter", "sql-injection", "auth-bypass", "secret-in-logs",
                      "xss", "off-by-one", "regression", "missing-test", "stale-comment", "other"],
    "independence": ["enforced", "temporal", "none"],
    "revision_class": ["epistemic", "semantics-preserving", "normative"],
}
H = "c" * 40


def both(rec):
    """(schema_subset errors, jsonschema valid?) -- the P6 differential on one record."""
    return SUB.errors(rec), JS.is_valid(rec)


def test_schema_enums_are_the_spec_enums():
    for f, want in SPEC_ENUMS.items():
        assert SCHEMA_DOC["properties"][f]["enum"] == want
    assert "revision" in SCHEMA_DOC["properties"]["record_kind"]["enum"]
    assert set(core.ADDITIVE_FIELDS) == set(SPEC_ENUMS)
    assert "class" not in core.ADDITIVE_FIELDS          # class (deterministic/advisory) is another field


# ---------------------------------------------------------------- SPOT: the existing records
def test_existing_records_validate_byte_identically():
    full = (REAL / core.EVIDENCE).read_bytes()
    lines = full.split(b"\n")[:-1]
    assert len(lines) >= N_EXISTING
    data = b"".join(ln + b"\n" for ln in lines[:N_EXISTING])
    assert hashlib.sha256(data).hexdigest() == PRE_D9_SHA256, "the pre-D9 records must stay byte-identical"
    errs, recs = core.validate_bytes(data, core.load_registry(REAL), core.schema_versions(REAL))
    assert errs == [] and len(recs) == N_EXISTING
    for ln, rec in zip(lines[:N_EXISTING], recs):
        assert core.line_of(rec) == ln + b"\n"             # unchanged canonical bytes, unchanged id
        assert core.record_id(rec) == rec["record_id"]
        assert not set(core.ADDITIVE_FIELDS) & set(rec)    # absent = not recorded
        assert core.independence_of(rec) is None
    old = {r["record_id"][4:4 + render.CITE_LEN] for r in recs}
    rep = (REAL / core.REPORT).read_text(encoding="utf-8")
    rows = [ln for ln in rep.splitlines() if ln.startswith("| ") and any(f"ev:{h}" in ln for h in old)]
    assert rows and all(f"| {core.NOT_RECORDED} |" in ln for ln in rows)   # nothing inferred for null


def test_paired_an_existing_record_with_an_out_of_enum_value_is_red():
    first = core.parse_line((REAL / core.EVIDENCE).read_bytes().split(b"\n")[0])
    for f, bad in (("failure_class", "sql_injection"), ("independence", "independent")):
        mut = dict(first, **{f: bad})
        sub, ok = both(mut)
        assert any("is not one of" in e for e in sub) and not ok


# ---------------------------------------------------------------- round-trip (every value)
def _finding(ctx, **over):
    return selftest.refinalize(selftest.finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", H), **over)


#: D15: the spec's rank table (requirements section 4 / D15), written here, not read from core
RANK = {None: 0, "none": 0, "temporal": 1, "enforced": 2}


def _reg_ceiling(reg, ceiling):
    """The registry with conformance-harness's independence_ceiling set to ``ceiling`` (None = undeclared).
    In memory only: no history walk judges it, so the D15 immutability rule does not apply here."""
    d = json.loads(json.dumps(reg.doc))
    ch = d["producers"]["conformance-harness"]
    ch.pop("independence_ceiling", None)
    if ceiling is not None:
        ch["independence_ceiling"] = ceiling
    return core.Registry((json.dumps(d, indent=2) + "\n").encode(), d)


def test_every_real_producer_registers_independence_ceiling_none():
    """D15 SPOT: every producer in the real registry declares the ceiling, and it is ``none``."""
    reg = core.load_registry(REAL)
    assert {pid: e.get("independence_ceiling") for pid, e in reg.producers.items()} == \
        {pid: "none" for pid in reg.producers}


@pytest.mark.parametrize("field,value", [(f, v) for f in ("failure_class", "independence")
                                         for v in SPEC_ENUMS[f]])
def test_every_value_round_trips(ctx, field, value):
    rec = _finding(ctx, **{field: value})
    line = core.line_of(rec)
    # D15: an independence above `none` needs a producer registered for it (the real ones are all `none`)
    reg = _reg_ceiling(ctx.reg, "enforced") if field == "independence" else ctx.reg
    errs, parsed = core.validate_bytes(line, reg, core.schema_versions(REAL))
    assert errs == [], errs
    assert parsed[0][field] == value and core.record_id(parsed[0]) == rec["record_id"]
    assert both(rec) == ([], True)


@pytest.mark.parametrize("value", SPEC_ENUMS["revision_class"])
def test_every_revision_class_round_trips_through_the_schema(value):
    rec = selftest.write.finalize(selftest.revision_rec(H, revision_class=value))
    back = core.parse_line(core.line_of(rec)[:-1])
    assert back["revision_class"] == value and both(back) == ([], True)


@pytest.mark.parametrize("case,needle", [
    ("revision without revision_class", "missing required field 'revision_class'"),
    ("revision_class 'cosmetic'", "is not one of"),
    ("revision_class on a finding", "not allowed here"),
    ("failure_class on a summary", "not allowed here"),
    ("independence on a revision", "not allowed here"),
    ("failure_class null", "is not one of"),
])
def test_misplaced_or_invalid_fields_are_rejected_by_both_validators(ctx, case, needle):
    rev = selftest.revision_rec(H)
    _, summ = selftest.corpus_batch(ctx.reg, "nuitka_basics", "js", H)
    rec = {"revision without revision_class": selftest.revision_rec(H, drop=("revision_class",)),
           "revision_class 'cosmetic'": dict(rev, revision_class="cosmetic"),
           "revision_class on a finding": _finding(ctx, revision_class="normative"),
           "failure_class on a summary": dict(summ, failure_class="regression"),
           "independence on a revision": dict(rev, independence="enforced"),
           "failure_class null": _finding(ctx, failure_class=None)}[case]
    rec = selftest.write.finalize({k: v for k, v in rec.items() if k != "record_id"})
    sub, ok = both(rec)
    assert any(needle in e for e in sub) and not ok, (case, sub)
    errs = core.validate_record(rec, ctx.reg, {}, core.schema_versions(REAL))
    assert errs
    if case == "failure_class null":
        assert any("null is spelled by absence" in e for e in errs)     # D10 names its rule


# ---------------------------------------------------------------- D11: never rendered stronger
_IND = st.sampled_from([None] + SPEC_ENUMS["independence"])


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(vals=st.lists(_IND, min_size=1, max_size=4))
def test_rendering_never_overclaims_and_an_inferring_renderer_is_red(ctx, tmp_path_factory, vals):
    corpora = [("nuitka_basics", "js"), ("micropython", "js"), ("autotester", "run"), ("p2w_golden", "js")]
    recs = []
    for (corpus, path), v in zip(corpora, vals):
        fs, s = selftest.corpus_batch(ctx.reg, corpus, path, H)
        if v:   # B1: the counted findings carry the summary's independence, so the batch is a valid one
            fs = [selftest.refinalize(f, independence=v) for f in fs]
        recs += fs + [selftest.refinalize(s, **({"independence": v, "findings": sorted(f["record_id"] for f in fs)}
                                                if v else {}))]
    d = tmp_path_factory.mktemp("d11")
    rep = d / core.REPORT
    rep.parent.mkdir(parents=True)
    rep.write_text(render.report(recs, ctx.reg), encoding="utf-8", newline="\n")
    assert validate.independence_overclaim_errors(d, core.REPORT, recs) == []
    for s in (r for r in recs if r["record_kind"] == "summary"):
        assert render.independence_cell(s) == (s.get("independence") or core.NOT_RECORDED)
    # paired mutant: a renderer that infers `enforced` for every record goes RED unless every value is enforced
    orig = render.independence_cell
    render.independence_cell = lambda rec: "enforced"
    try:
        rep.write_text(render.report(recs, ctx.reg), encoding="utf-8", newline="\n")
    finally:
        render.independence_cell = orig
    errs = validate.independence_overclaim_errors(d, core.REPORT, recs)
    assert bool(errs) == any(v != "enforced" for v in vals[:len(corpora)])


# ---------------------------------------------------------------- D11-B1 + D15: the independence bound
@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(ceiling=_IND, summ=_IND, finds=st.lists(_IND, min_size=0, max_size=4))
def test_summary_independence_is_bounded_by_the_ceiling_and_every_counted_finding(ctx, ceiling, summ, finds):
    """PBT (D15, Fable review B1): ``kind_errors`` refuses a summary exactly when
    rank(summary) > min(rank(producer independence_ceiling), rank of every counted finding); an undeclared
    ceiling is ``none``, and with no counted finding only the ceiling binds (a pass caps at the ceiling).
    The oracle is the spec's rank table, not core."""
    reg = _reg_ceiling(ctx.reg, ceiling)
    fs, s = selftest.corpus_batch(ctx.reg, "nuitka_basics", "js", H)
    fs = [selftest.refinalize(fs[k % len(fs)], **({"independence": v} if v else {}),
                              detail=dict(fs[k % len(fs)]["detail"], k=k))
          for k, v in enumerate(finds)]
    s = selftest.refinalize(s, findings=sorted(f["record_id"] for f in fs), **({"independence": summ} if summ else {}))
    errs = [e for e in core.kind_errors(s, reg, {f["record_id"]: f for f in fs}) if "independence" in e]
    want_red = RANK[summ] > min([RANK[ceiling]] + [RANK[v] for v in finds])
    assert bool(errs) == want_red, (ceiling, summ, finds, errs)
    # each exceeded bound is named
    assert any("independence_ceiling" in e for e in errs) == (RANK[summ] > RANK[ceiling])
    assert any("is above the findings it counts" in e for e in errs) == \
        (bool(finds) and RANK[summ] > min(RANK[v] for v in finds))


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(ceiling=_IND, ind=_IND)
def test_finding_independence_is_bounded_by_its_producer_ceiling(ctx, ceiling, ind):
    """PBT (D15): the full validator refuses a finding exactly when rank(finding) > rank(its producer's
    independence_ceiling) -- the same authority as for summaries (a finding counts no findings)."""
    reg = _reg_ceiling(ctx.reg, ceiling)
    rec = _finding(ctx, **({"independence": ind} if ind else {}))
    errs, _ = core.validate_bytes(core.line_of(rec), reg, core.schema_versions(REAL))
    assert bool(errs) == (RANK[ind] > RANK[ceiling]), (ceiling, ind, errs)
    assert all("independence_ceiling" in e for e in errs)
