"""Property-based + differential tests of the evidence record (validation.md section 2: P1-P6).

P1 validity round-trip, P2 single-mutation rejection (atomic), P3 order/idempotence, P4 renderer
determinism, P5 canonical() == RFC 8785 (JCS), P6 schema_subset == jsonschema (Draft 2020-12 +
FormatChecker). jsonschema and rfc8785 are imported unconditionally: a missing package is a
collection error (RED), never a skip.
"""
from __future__ import annotations

import hashlib
import json
import random

import jsonschema
import pytest
import rfc8785
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from jsonschema import Draft202012Validator, FormatChecker

from tools.evidence import core, render, schema_subset, selftest, validate, write

SETTINGS = settings(max_examples=25, deadline=None,
                    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
STATUSES = sorted(validate.HARNESS_STATUS)
SCHEMA_DOC = json.loads((selftest.Path(core.__file__).parents[2] / core.SCHEMA).read_text(encoding="utf-8"))
JS = Draft202012Validator(SCHEMA_DOC, format_checker=FormatChecker())
SUB = schema_subset.load(SCHEMA_DOC)
LOUD = ("crash", "exc_msg", "ps_runtime")
SILENT = ("diverge", "deviation")   # stated here on its own: a status the table adds must be placed by hand

_name = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_", min_size=1, max_size=10)
_key = st.from_regex(r"[a-z][a-z0-9_]{0,10}", fullmatch=True)
_date = st.dates(min_value=__import__("datetime").date(2020, 1, 1),
                 max_value=__import__("datetime").date(2035, 12, 31)).map(lambda d: d.isoformat())


@st.composite
def details(draw):
    d = {}
    for k in draw(st.lists(_key, max_size=3, unique=True)):
        d[k] = draw(st.one_of(
            st.integers(min_value=-core.MAX_SAFE_INT, max_value=core.MAX_SAFE_INT),
            st.booleans(),
            st.text(alphabet="abcdef #-.", max_size=12),
            st.lists(st.text(alphabet="abcdef#0123456789", min_size=1, max_size=6), max_size=4, unique=True)
            .map(sorted)))
    return d


def harness_batch(reg, corpus, path, head, progs, date, extra, strength):
    """Findings for every diverging program + the corpus summary (req 7 mapping)."""
    impl = {"name": "pythscribe", "version": f"{selftest.V}+g{head[:12]}"}
    common = {"producer": "conformance-harness", "producer_version": head, "path": path,
              "claim": reg.producers["conformance-harness"]["paths"][path]["claims"][0],
              "binding_strength": strength,
              "authorship": {"kind": "external", "source": "https://example.invalid/c", "license": "MIT",
                             "upstream_commit": "8" * 40},
              "oracle": {"name": "CPython", "version": "3.14.7"},
              "derivation": "oracle", "class": "deterministic",
              "raw_ref": {"artifact": f"tests/conformance/{corpus}/baseline.json",
                          "command": f"python tests/conformance/harness.py {corpus}", "ledger": None},
              "date": date}
    fs = []
    for p, stt in sorted(progs.items()):
        if stt in SILENT or stt in LOUD:
            fs.append(write.finalize(dict(common, record_kind="finding", verdict="diverges",
                                          divergence="loud" if stt in LOUD else "silent",
                                          detail=dict(extra, harness_status=stt),
                                          subject={"kind": "program", "id": f"{corpus}/{p}",
                                                   "content_sha256": hashlib.sha256(p.encode()).hexdigest(),
                                                   "implementation": impl, "subject_commit": head,
                                                   "release": None})))
    counts, raw, _ = validate.baseline_tally({"programs": {p: {path: s} for p, s in progs.items()}}, path)
    silent, loud = counts["diverges_silent"], counts["diverges_loud"]
    s = write.finalize(dict(common, record_kind="summary", verdict="diverges" if silent + loud else "match",
                            divergence="silent" if silent else ("loud" if loud else None),
                            counts={k: counts[k] for k in ("n", "match", "refused", "diverges_silent",
                                                           "diverges_loud", "inconclusive")},
                            findings=sorted(f["record_id"] for f in fs),
                            detail={"status_counts": dict(sorted(raw.items()))},
                            subject={"kind": "corpus", "id": corpus, "implementation": impl,
                                     "subject_commit": head, "release": None}))
    return fs + [s]


@st.composite
def scenarios(draw):
    """A valid batch description, materialised against a HEAD by ``build``."""
    corpus = draw(_name)
    path = draw(st.sampled_from(["js", "wasm"]))
    progs = draw(st.dictionaries(_name, st.sampled_from(STATUSES), min_size=1, max_size=12))
    # codex x1 B2: a strength is drawn from the producer's ALLOWED SET (its mechanism's labels capped by
    # its ceiling), never from "any rank <= the ceiling" -- a lower rank is a different kind of evidence
    harness, lean = ctx_registry().producers["conformance-harness"], ctx_registry().producers["lean-whole-tree-gate"]
    return {"corpus": corpus, "path": path, "progs": progs, "date": draw(_date), "extra": draw(details()),
            "strength": draw(st.sampled_from(core.allowed_strengths(harness["mechanism"], "finding",
                                                                    harness["ceiling"]))),
            "lean": draw(st.booleans()),
            "lean_n": draw(st.integers(min_value=0, max_value=5000)),
            "lean_strength": draw(st.sampled_from(core.allowed_strengths(lean["mechanism"], "summary",
                                                                         lean["ceiling"])))}


def ctx_registry():
    return core.load_registry(selftest.Path(core.__file__).parents[2])


def build(ctx, sc, head):
    recs = harness_batch(ctx.reg, sc["corpus"], sc["path"], head, sc["progs"], sc["date"], sc["extra"],
                         sc["strength"])
    if sc["lean"]:
        recs.append(selftest.lean_summary(head, n=sc["lean_n"], binding_strength=sc["lean_strength"],
                                          date=sc["date"]))
    return recs


# ---------------------------------------------------------------- P1 / P5 / P6 (valid side)
@SETTINGS
@given(sc=scenarios())
def test_p1_valid_records_round_trip(ctx, sc):
    r = ctx.clone("p1")
    recs = build(ctx, sc, write.head(r))
    appended, _ = write.append(recs, subject=ctx.run_for(r), root=r)
    assert len(appended) == len(recs)
    data = (r / core.EVIDENCE).read_bytes()
    errs, parsed = core.validate_bytes(data, ctx.reg, core.schema_versions(r))
    assert errs == []
    lines = data.split(b"\n")[:-1]
    assert len(lines) == len(recs)
    for ln, rec in zip(lines, recs):
        assert ln + b"\n" == core.canonical(rec) + b"\n"          # each line IS the canonical form
        assert core.record_id(core.parse_line(ln)) == rec["record_id"]


@SETTINGS
@given(sc=scenarios())
def test_p5_canonical_equals_rfc8785(ctx, sc):
    for rec in build(ctx, sc, "c" * 40):
        assert core.canonical(rec) == rfc8785.dumps(rec)


def test_p5_paired_mutant_non_bmp_keys_break_jcs_equality():
    # Without the propertyNames constraint the claim is false: UTF-16 order != code-point order.
    x = {"\U0001F600": 1, "": 2, "\uff61": 3}
    assert core.canonical(x) != rfc8785.dumps(x)
    assert not SUB.is_valid(dict(json.loads(core.canonical(selftest.lean_summary("c" * 40))), detail=x))


# ---------------------------------------------------------------- P2 mutations
def _set(rec, dotted, value):
    r = json.loads(json.dumps(rec))
    cur = r
    parts = dotted.split(".")
    for p in parts[:-1]:
        cur = cur[p]
    cur[parts[-1]] = value
    return r


def _refin(r):
    return write.finalize({k: v for k, v in r.items() if k != "record_id"})


REQUIRED_DROPPABLE = ("record_kind", "producer", "producer_version", "subject", "path", "claim",
                      "binding_strength", "authorship", "oracle", "verdict", "divergence", "raw_ref")


def _drop(r, field):
    return _refin({k: v for k, v in r.items() if k != field})


def mutations(rng):
    """(name, schema_level, applies(rec), apply(rec) -> rec'). The mutated record carries a
    recomputed record_id unless the field is outside the id (date, record_hash)."""
    return [
        ("drop_required", True, lambda r: True, lambda r: _drop(r, rng.choice(REQUIRED_DROPPABLE))),
        ("bad_enum", True, lambda r: True,
         lambda r: _refin(_set(r, rng.choice(["binding_strength", "verdict", "record_kind", "subject.kind",
                                              "authorship.kind"]), "zz-not-a-member"))),
        ("over_ceiling", False, lambda r: r["producer"] == "conformance-harness",
         lambda r: _refin(_set(r, "binding_strength", "machine-checked"))),
        # codex x1 B2: a label BELOW the ceiling that is not the mechanism's kind of evidence
        ("foreign_label", False, lambda r: True,
         lambda r: _refin(_set(r, "binding_strength", rng.choice(
             ["bounded-model-checked", "credible-compilation", "tested", "trusted"]
             if r["producer"] == "lean-whole-tree-gate" else ["trusted"])))),
        ("flip_divergence", True, lambda r: r["record_kind"] == "finding",
         lambda r: _refin(_set(r, "divergence", None if r["divergence"] else "silent"))),
        ("float", False, lambda r: r["record_kind"] == "summary",
         lambda r: _refin(_set(r, "counts.n", float(r["counts"]["n"])))),
        # codex x1 S1: integral floats and negative zero anywhere are a CORE rejection (the schema's
        # standard `integer` accepts them), so these are not schema_level
        ("float_neg_zero", False, lambda r: True,
         lambda r: _refin(dict(r, detail=dict(r.get("detail", {}), zz_f=-0.0)))),
        ("float_integral_nested", False, lambda r: True,
         lambda r: _refin(dict(r, detail=dict(r.get("detail", {}), zz_o={"zz_i": float(rng.randint(0, 99))})))),
        ("unknown_key", True, lambda r: True, lambda r: _refin(dict(r, zz_extra=1))),
        ("unknown_nested_key", True, lambda r: True,
         lambda r: _refin(_set(r, "subject", dict(r["subject"], zz_extra=1)))),
        ("record_hash", True, lambda r: True, lambda r: dict(r, record_hash="0" * 64)),
        ("hex39", True, lambda r: True, lambda r: _refin(dict(r, producer_version=r["producer_version"][:39]))),
        ("hex41", True, lambda r: True, lambda r: _refin(dict(r, producer_version=r["producer_version"] + "a"))),
        ("abs_path_slash", True, lambda r: True, lambda r: _refin(_set(r, "subject.id", "/abs/x"))),
        ("abs_path_drive", False, lambda r: True, lambda r: _refin(_set(r, "subject.id", "C:/abs/x"))),
        ("dotdot", False, lambda r: True, lambda r: _refin(_set(r, "subject.id", "a/../b"))),
        ("scrub_term", False, lambda r: True,
         lambda r: _refin(dict(r, detail=dict(r.get("detail", {}), note="see zz_scrub_probe")))),
        ("counts_sum", False, lambda r: r["record_kind"] == "summary",
         lambda r: _refin(_set(r, "counts.n", r["counts"]["n"] + 1))),
        ("dangling_finding", False, lambda r: r["record_kind"] == "summary",
         lambda r: _refin(dict(r, findings=sorted(r["findings"] + ["ev1-" + "f" * 64])))),
        ("bad_date", True, lambda r: True,
         lambda r: dict(r, date=rng.choice(["2026-9-5", "2026-13-01", "2026-02-30", "20260905", "2026-W36-5"]))),
        ("upper_key", True, lambda r: True,
         lambda r: _refin(dict(r, detail=dict(r.get("detail", {}), Zz="x")))),
        ("non_ascii_key", True, lambda r: True,
         lambda r: _refin(dict(r, detail=dict(r.get("detail", {}), **{"\u00e9": "x"})))),
        ("non_nfc", False, lambda r: True,
         lambda r: _refin(dict(r, detail=dict(r.get("detail", {}), note="e\u0301")))),
        ("unsorted_array", False, lambda r: True,
         lambda r: _refin(dict(r, detail=dict(r.get("detail", {}), zz_set=["b", "a"])))),
        ("duplicated_array", True, lambda r: True,
         lambda r: _refin(dict(r, detail=dict(r.get("detail", {}), zz_set=["a", "a"])))),
        ("int_2_53", True, lambda r: True,
         lambda r: _refin(dict(r, detail=dict(r.get("detail", {}), zz_big=2 ** 53)))),
        ("summary_verdict_refused", True, lambda r: r["record_kind"] == "summary",
         lambda r: _refin(dict(r, verdict="refused", divergence=None))),
        ("impl_not_bound", False, lambda r: r["producer"] == "conformance-harness",
         lambda r: _refin(_set(_set(_set(r, "subject.implementation", {"name": "numba", "version": "0.61.2"}),
                                    "subject.subject_commit", None), "subject.release", None))),
    ]


MUTATION_NAMES = [m[0] for m in mutations(random.Random(0))]


@SETTINGS
@given(sc=scenarios(), which=st.sampled_from(MUTATION_NAMES), seed=st.integers(0, 2 ** 16))
def test_p2_any_single_mutation_is_refused_atomically(ctx, sc, which, seed):
    r = ctx.clone("p2")
    recs = build(ctx, sc, write.head(r))
    name, _lvl, applies, apply = next(m for m in mutations(random.Random(seed)) if m[0] == which)
    idx = [i for i, x in enumerate(recs) if applies(x)]
    if not idx:
        return
    i = idx[-1]
    recs[i] = apply(recs[i])
    before = (r / core.EVIDENCE).read_bytes()
    with pytest.raises(write.WriteRefused):
        write.append(recs, subject=ctx.run_for(r), root=r)
    assert (r / core.EVIDENCE).read_bytes() == before, f"{name}: the file changed (not atomic)"


@SETTINGS
@given(sc=scenarios(), seed=st.integers(0, 2 ** 16))
def test_p6_schema_subset_agrees_with_jsonschema(ctx, sc, seed):
    recs = build(ctx, sc, "c" * 40)
    for rec in recs:
        assert SUB.is_valid(rec) and JS.is_valid(rec)
        for name, lvl, applies, apply in mutations(random.Random(seed)):
            if not applies(rec):
                continue
            try:
                m = apply(rec)
            except UnicodeEncodeError:
                continue
            a, b = SUB.is_valid(m), JS.is_valid(m)
            assert a == b, f"parity broken on {name}: schema_subset={a} jsonschema={b}"
            if lvl:
                assert not a, f"{name} is a schema-level mutant but the schema accepts it"


def test_p6_paired_mutant_ignoring_pattern_breaks_parity(monkeypatch):
    rec = selftest.lean_summary("c" * 40)
    bad = _refin(dict(rec, producer_version="c" * 39))
    assert SUB.is_valid(bad) == JS.is_valid(bad) is False

    class NoPattern:
        compile = staticmethod(schema_subset.re.compile)
        fullmatch = staticmethod(schema_subset.re.fullmatch)

        @staticmethod
        def search(_p, _s):
            return True
    monkeypatch.setattr(schema_subset, "re", NoPattern)
    mutant = schema_subset.load(SCHEMA_DOC)
    assert mutant.is_valid(bad) != JS.is_valid(bad), "a pattern-blind interpreter must break parity"


def test_s1_integral_floats_are_schema_valid_and_core_rejected():
    """codex x1 S1: Draft 2020-12 `integer` accepts 104.0 and -0.0; both interpreters agree (standard
    semantics kept), and the float rule is core's -- recursive, integral floats and negative zero
    included."""
    s = selftest.lean_summary("c" * 40, n=104)
    for field, v in (("n", 104.0), ("refused", -0.0)):
        m = json.loads(json.dumps(s))
        m["counts"][field] = v
        assert JS.is_valid(m) and SUB.is_valid(m), f"{v!r}: standard 2020-12 `integer` accepts it"
        errs = core.value_errors(m)
        assert any(f"float {v!r}" in e for e in errs), errs
    nested = dict(s, detail=dict(s["detail"], zz={"zz_x": {"zz_y": -0.0}}))
    assert JS.is_valid(nested) and SUB.is_valid(nested)
    assert any("$.detail.zz.zz_x.zz_y: float -0.0" in e for e in core.value_errors(nested))


def test_s1_paired_mutant_a_float_rejecting_schema_breaks_parity(monkeypatch):
    """The paired control: a schema_subset that rejected integral floats (the old C11 reading of
    `type: integer`) would disagree with jsonschema -- the rule belongs to core, not the schema."""
    m = json.loads(json.dumps(selftest.lean_summary("c" * 40, n=104)))
    m["counts"]["n"] = 104.0
    orig = schema_subset._json_type_ok

    def strict(value, t):
        return (isinstance(value, int) and not isinstance(value, bool)) if t == "integer" else orig(value, t)
    monkeypatch.setattr(schema_subset, "_json_type_ok", strict)
    assert schema_subset.load(SCHEMA_DOC).is_valid(m) != JS.is_valid(m)


# ---------------------------------------------------------------- P3 / P4
@settings(max_examples=10, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture,
                                                                 HealthCheck.too_slow])
@given(order=st.permutations(range(4)), subset=st.lists(st.integers(0, 3), max_size=4))
def test_p3_interleaved_batches_are_prefix_ordered_and_reappend_is_a_noop(ctx, order, subset):
    r = ctx.clone("p3")
    h = write.head(r)
    batches = [[selftest.finding(ctx.reg, "p2w_golden", f"prog{97 + k:03d}", "js", h)] for k in range(4)]
    prev = (r / core.EVIDENCE).read_bytes()
    for k in order:
        write.append(batches[k], subject=ctx.run_for(r), root=r)
        cur = (r / core.EVIDENCE).read_bytes()
        assert cur.startswith(prev)
        prev = cur
    for k in subset:
        appended, skipped = write.append(batches[k], subject=ctx.run_for(r), root=r)
        assert appended == [] and len(skipped) == 1
    assert (r / core.EVIDENCE).read_bytes() == prev


def test_p4_renderer_depends_only_on_summaries(ctx):
    h = "a" * 40
    f1, s1 = selftest.corpus_batch(ctx.reg, "p2w_golden", "js", h)
    f5, s5 = selftest.corpus_batch(ctx.reg, "autotester", "run", h)
    recs = f1 + [s1] + f5 + [s5]
    base = render.report(recs, ctx.reg)
    shuffled = list(reversed(f5)) + list(reversed(f1)) + [s5, s1]
    assert render.report(shuffled, ctx.reg) == base
    changed = [dict(s1, counts=dict(s1["counts"], match=95, refused=2))] + f1 + f5 + [s5]
    assert render.report(changed, ctx.reg) != base


def test_p4_expected_corpus_without_a_record_renders_no_evidence(ctx):
    """N-8: the registry's subjects[] is the expected set; a corpus refused for oracle_error at a
    build (no summary) renders "no evidence", never silently disappears."""
    reg = core.Registry(b"", json.loads(json.dumps(ctx.reg.doc)))
    reg.producers["conformance-harness"]["subjects"] = [{"id": "p2w_golden", "paths": ["js"]},
                                                        {"id": "autotester", "paths": ["run"]}]
    h = "a" * 40
    f1, s1 = selftest.corpus_batch(ctx.reg, "p2w_golden", "js", h)
    out = render.view("external-corpora", f1 + [s1], reg)
    row = next(ln for ln in out.split("\n") if "| autotester |" in ln)
    assert "no evidence" in row and f"{selftest.V}+g{h[:12]}" in row
    assert "no evidence" not in next(ln for ln in out.split("\n") if "| p2w_golden |" in ln)


# ---------------------------------------------------------------- P7 table cells (#563)
_TRICKY = "|\\&;#x`*-: \t" + "".join(map(chr, (0x0A, 0x0D, 0x0B, 0x0C, 0x1C, 0x1D, 0x1E, 0x85, 0x2028, 0x2029)))
_cell_text = st.text(alphabet=st.sampled_from("ab" + _TRICKY), max_size=12).filter(
    lambda v: render.cell(v) == render.cell(v).strip())


def _gfm_decode(src):
    r"""The GFM reading of one cell's source: the table extension drops the backslash before ``|``, then
    inline parsing applies backslash escapes (ASCII punctuation) and character references. CommonMark decodes
    a numeric reference to that code point directly (no HTML5 cp1252 remap, so ``html.unescape`` is not the
    model); ``&amp;`` and ``&#xH;`` are the only references the renderer emits."""
    re_ = __import__("re")
    s = re_.sub(r"\\\|", "|", src)
    s = re_.sub(r"\\([!-/:-@\[-`{-~])", r"\1", s)
    return re_.sub(r"&(?:amp|#x([0-9A-Fa-f]+));", lambda m: chr(int(m.group(1), 16)) if m.group(1) else "&", s)


def _row_round_trips(row):
    out = render.table([tuple(row)]).splitlines()     # the validator's own line split
    if len(out) != 3:
        return False
    cells = validate._cells(out[2])
    return len(cells) == len(render.COLS) and [_gfm_decode(c) for c in cells] == list(row)


@settings(max_examples=200, deadline=None)
@given(row=st.lists(_cell_text, min_size=len(render.COLS), max_size=len(render.COLS)))
def test_p7_any_cell_text_keeps_the_row_shape_and_round_trips(row):
    """#563: whatever a cell holds (``|``, ``\\``, ``&``, every ``str.splitlines`` break), the rendered row is ONE
    line, ``validate._cells`` reads exactly ``len(COLS)`` cells, and each decodes (GFM) back to its value."""
    assert _row_round_trips(row)


@pytest.mark.parametrize("witness", ["nuitka_basics|v2", "a" + chr(0x2028) + "b", "a\\|b", "&#x2028;"])
def test_p7_spot_witnesses(witness):
    row = ["-"] * len(render.COLS)
    row[render.COLS.index("Subject")] = witness
    assert _row_round_trips(row)


@pytest.mark.parametrize("mutant", [lambda s: s,                                       # no escaping (pre-#563)
                                    lambda s: s.replace("|", "\\|"),                   # pipe only
                                    lambda s: s.replace("\\", "\\\\").replace("|", "\\|")])  # no line breaks/&
def test_p7_paired_mutant_weaker_escaping_breaks_the_property(monkeypatch, mutant):
    """Paired control: each weaker escape fails at least one SPOT witness, so P7 is not vacuous."""
    monkeypatch.setattr(render, "cell", mutant)
    row = ["-"] * len(render.COLS)
    fails = []
    for w in ["nuitka_basics|v2", "a" + chr(0x2028) + "b", "a\\|b", "&#x2028;"]:
        row[render.COLS.index("Subject")] = w
        fails.append(not _row_round_trips(row))
    assert any(fails)


# ---------------------------------------------------------------- frozen maps + schema meta-validity
def test_strength_and_mechanism_maps_only_grow_additively():
    frozen = json.loads((selftest.Path(core.__file__).parents[2] / "tests/assurance/fixtures/frozen_maps.json")
                        .read_text(encoding="utf-8"))
    for k, v in frozen["STRENGTH_RANK"].items():
        assert core.STRENGTH_RANK[k] == v
    for k, v in frozen["MECHANISM_MAX"].items():
        assert core.MECHANISM_MAX[k] == v
    for k, v in frozen["MECHANISM_ORACLES"].items():
        assert set(v) <= set(core.MECHANISM_ORACLES[k])
    # codex x1 B2: a label ADDED to an existing mechanism's set is exactly the hole B2 closed, so the
    # label sets are frozen by equality (a new mechanism may be added)
    for k, v in frozen["MECHANISM_LABELS"].items():
        assert list(core.MECHANISM_LABELS[k]) == v
    for k, labels in core.MECHANISM_LABELS.items():
        assert core.MECHANISM_MAX[k] in labels
        assert all(core.STRENGTH_RANK[x] <= core.STRENGTH_RANK[core.MECHANISM_MAX[k]] for x in labels)


def test_the_schemas_are_valid_draft_2020_12():
    root = selftest.Path(core.__file__).parents[2]
    for rel in (core.SCHEMA, core.REGISTRY_SCHEMA):
        doc = json.loads((root / rel).read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator.check_schema(doc)
        schema_subset.load(doc)


# ---------------------------------------------------------------- the release cut's emission sequence
def test_every_harness_status_is_placed_and_a_documented_deviation_is_a_silent_difference():
    """The cut of v0.2.10 stopped here: `deviation` (in the corpus baselines since 2026-10-17) had no row, so
    the corpus holding one could emit nothing. Every status is a difference or it is not, stated by hand."""
    not_a_difference = {"match", "pass", "refuse", "compile_fail", "offwasm"}
    assert set(validate.HARNESS_STATUS) == not_a_difference | set(SILENT) | set(LOUD)
    counts, raw, bad = validate.baseline_tally(
        {"programs": {"a": {"js": "deviation"}, "b": {"js": "match"}, "c": {"js": "crash"}}}, "js")
    assert bad == [] and raw == {"deviation": 1, "match": 1, "crash": 1}
    assert (counts["diverges_silent"], counts["diverges_loud"], counts["match"], counts["n"]) == (1, 1, 1, 3)
    # the SAME statuses are the ones a reproducer may cite as its recorded failure (v2's own list; `fail` is
    # a failed case of another producer). The dry run of the cut stopped on the two lists disagreeing.
    from tools.evidence import v2
    assert set(v2.FAILURE_STATUSES) - {"fail"} == set(SILENT) | set(LOUD)
    # the control: a status nobody placed is still refused by name
    _, _, bad = validate.baseline_tally({"programs": {"a": {"js": "shrug"}}}, "js")
    assert bad and "no req 7 mapping" in bad[0]


def test_a_producer_asks_the_writers_own_clean_tree_rule(monkeypatch):
    """At a release cut the corpora emit one after another before the ONE publish, so the second finds the
    first's records pending in the writer's own files. The v2 rule lets that through; the v1 rule (which the
    harness asked until the v0.2.10 cut) refuses it, and so did the release."""
    import types
    pending = b" M assurance/closure/index.jsonl\0 M assurance/evidence.jsonl\0"
    foreign = pending + b" M README.md\0"
    state = {"out": pending, "v2": True}
    monkeypatch.setattr(write.core, "git", lambda root, *a, **k: types.SimpleNamespace(stdout=state["out"], returncode=0))
    monkeypatch.setattr(write, "cutover_at_head", lambda root: state["v2"])
    assert write.tree_clean(".") == []
    assert write.tree_clean_errors(".") != [], "the control: v1's rule refuses the writer's own pending files"
    state["out"] = foreign
    errs = write.tree_clean(".")
    assert errs and "README.md" in errs[0] and "closure" not in errs[0]
    state.update(out=pending, v2=False)
    assert write.tree_clean(".") != [], "before the cutover the v1 rule still decides"
    harness = (selftest.Path(core.__file__).parents[2] / "tests/conformance/harness.py").read_text(encoding="utf-8")
    assert "write.tree_clean(ROOT)" in harness and "tree_clean_errors" not in harness
