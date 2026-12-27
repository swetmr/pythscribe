"""The selftest is itself paired (validation section 3): every code mutant named in the validation
table for a selftest-level control must make ``python -m tools.evidence.selftest`` exit 1, with
``mutant stayed green`` (the control no longer fires) or ``clean tree red`` (the paired clean case
breaks). Each mutant is applied to a COPY of ``tools/evidence/`` in a temporary root; the unmutated
copy is run with the same controls and must be GREEN.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from . import _gatetree as G

# (id, profile, --only controls, file, old, new, expected output substring)
MUTANTS = [
    ("C13-ceiling-disabled", "public", ["C13"], "core.py",
     '    if not _strength_ok(rec["binding_strength"], e["ceiling"]):',
     '    if False and not _strength_ok(rec["binding_strength"], e["ceiling"]):',
     "C13 a-i forged over-ceiling row (recomputed id): mutant stayed green"),
    ("C3-validator-stubbed", "public", ["C3"], "validate.py",
     "def run(root, profile, env=None):\n",
     "def run(root, profile, env=None):\n    return [], 0, 0\n\n\ndef _orig_run(root, profile, env=None):\n",
     "C3 hand-appended schema-invalid row: mutant stayed green"),
    ("C14-exempt-string-prefix", "public", ["C14"], "core.py",
     'TREE_CLEAN_EXEMPT_DIRS = ("tools/compiler_kg/", "traces/")',
     'TREE_CLEAN_EXEMPT_DIRS = ("tools/compiler_kg", "traces/")',
     "C14 e uncommitted edit to tools/compiler_kg_x/f.py: mutant stayed green"),
    ("C19-immediate-predecessor-only", "public", ["C19"], "validate.py",
     "                for anc_label, anc in earlier_regs:",
     "                for anc_label, anc in earlier_regs[-1:]:",
     "C19 f y registered, removed, re-added with another mechanism: mutant stayed green"),
    ("C22-one-message", "public", ["C22"], "core.py",
     '    """req 5.2 message split (N-6)."""\n',
     '    """req 5.2 message split (N-6)."""\n    return "contradictory summaries"\n',
     "C22 d equal counts, differs only in detail.oracle_build: mutant stayed green"),
    ("C7-walk-disabled", "public", ["C7"], "validate.py",
     "    errs += walk_errors(versions, reg_schema)\n",
     "    errs += []  # MUTANT: history walk disabled\n",
     "C7 d edit committed + a new line on top (the first-parent walk): mutant stayed green"),
    ("C34-check-attr-removed", "public", ["C34"], "validate.py",
     '        if value != "unset":',
     '        if False and value != "unset":',
     "C34 a .gitattributes without `* -text` and `assurance/** -text`: mutant stayed green"),
    ("C34-cr-scan-narrowed", "public", ["C34"], "validate.py",
     "        if not f.startswith(core.IDENTITY_SET):",
     '        if not f.startswith("assurance/"):',
     "C34 b tools/evidence/core.py committed with one CRLF line: mutant stayed green"),
    ("C13d-extension-filter", "public", ["C13d"], "lint.py",
     "        if path.startswith(EXCLUDE):\n            continue\n",
     "        if path.startswith(EXCLUDE) or not path.endswith('.py'):\n            continue\n",
     "C13 d the advisory report names each of the six r2 mutant files: mutant stayed green"),
    ("C13d-exit-1-on-hits", "public", ["C13d"], "lint.py",
     '    print(f"evidence-lint (advisory, not a gate): {len(hits)} line(s) mention the record file")\n    return 0\n',
     '    print(f"evidence-lint (advisory, not a gate): {len(hits)} line(s) mention the record file")\n'
     '    return 1 if hits else 0\n',
     "C13 d the advisory report exits 0 on hits: clean tree red"),
    ("R4S4-mutant-check-removed", "public", ["R4-S4"], "write.py",
     "    m = active_mutant(subject, mutant)\n    if m:\n",
     "    m = active_mutant(subject, mutant)\n    if False and m:\n",
     "R4-S4 a SubjectRun with an active --mutant never writes: mutant stayed green"),
    # r1 S-5: the refusal reachable only through a SubjectRun again
    ("R4S4-subjectrun-only", "public", ["R4-S4"], "write.py",
     "    return mutant or (subject.mutant if isinstance(subject, (SubjectRun, EngineRun)) else None)\n",
     "    return subject.mutant if isinstance(subject, (SubjectRun, EngineRun)) else None\n",
     "R4-S4 b tree-bound Lean summary, subject=None, mutant=... never writes: mutant stayed green"),
    # r1 S-2: the validator's tag rule split from the writer's again (any v* tag at the commit)
    ("R1S2-split-tag-rule", "dev", ["R1-S2"], "validate.py",
     "            want_rel = core.release_of(cv, sc, ob.tag_commit)\n",
     "            want_rel = cv if [t for t in core.git_text(ob.root, 'tag', '--points-at', sc, env=ob.env)"
     ".split() if t.startswith('v')] else None\n",
     "R1-S2 clean: the dev validator accepts it (the writer's own rule): clean tree red"),
    # r1 S-3: the line-ending normalisation removed, under the rule each profile uses (public: the git-free eol
    # rule; dev: git's clean filter): the raw bytes are compared
    ("R1S3-no-eol-normalisation", "public", ["R1-S3"], "closure.py",
     "    if rule == EOL:\n        return data.replace(b\"\\r\\n\", b\"\\n\")\n",
     "    if rule == EOL:\n        return data\n",
     "R1-S3 clean: a CRLF TRUST.md checkout (core.autocrlf=true) validates: clean tree red"),
    ("R1S3-no-clean-filter", "dev", ["R1-S3"], "closure.py",
     "    if rule == EXACT:\n        return data\n",
     "    if rule in (EXACT, GIT):\n        return data\n",
     "R1-S3 clean: a CRLF TRUST.md checkout (core.autocrlf=true) validates: clean tree red"),
    # A5: the validator's independent "advisory never RED" check removed
    ("A5-advisory-check-removed", "public", ["A5"], "validate.py",
     "        errs += advisory_red_errors(root, core.REPORT, records)\n",
     "        errs += []  # MUTANT: advisory check removed\n",
     "A5 REPORT.md hand-edited to show the advisory row RED: mutant stayed green"),
    # A5: a class-blind renderer (paints an advisory diverging row RED)
    ("A5-renderer-class-blind", "public", ["A5"], "render.py",
     '    if r["class"] == "advisory":\n        return "advisory"\n',
     "",
     "A5 clean: the advisory diverging summary renders `advisory` (never RED); the deterministic one renders "
     "RED; the tree validates: clean tree red"),
    # A5: the per-producer derivation/class allow-list not enforced
    ("A5-registry-allowlist-removed", "public", ["A5"], "core.py",
     "        if rec[fld] not in e.get(allowed, []):\n",
     "        if False:\n",
     "A5 derivation 'spec' outside conformance-harness's registry entry (writer): mutant stayed green"),
    # D11 (2026-10-08): the validator's independent "independence never overclaimed" check removed
    ("D11-overclaim-check-removed", "public", ["D11"], "validate.py",
     '    for i, _line, cell, recs, shape in cited_cells(root, rel, records, "Independence"):\n',
     "    for i, _line, cell, recs, shape in []:  # MUTANT: independence check removed (REPORT.md and TRUST.md)\n",
     "D11 a renderer that shows every record as `enforced`: mutant stayed green"),
    # D11 (Fable review B1): a summary's independence no longer bounded by the findings it counts
    ("D11-summary-stronger-than-findings-ok", "public", ["D11-B1"], "core.py",
     "        if rank > independence_rank(independence_of(weakest)):\n",
     "        if False:\n",
     "D11-B1 a summary `enforced` counting findings with no independence recorded (writer): mutant stayed green"),
    # D15 (user decision 2026-10-08, "Registry ceiling"): the producer-ceiling bound removed
    ("D15-ceiling-check-removed", "public", ["D15"], "core.py",
     "    if rank > INDEPENDENCE_RANK.get(ceiling, 0):\n",
     "    if False:\n",
     "D15 a finding `temporal` under conformance-harness (registered `none`; writer): mutant stayed green"),
    # D15: the same mutant also lets a passing summary claim `enforced` with no findings (the counted-findings
    # bound does not apply to an empty count, so the ceiling is the only bound on a pass)
    ("D15-ceiling-check-removed-pass", "public", ["D15"], "core.py",
     "    if rank > INDEPENDENCE_RANK.get(ceiling, 0):\n",
     "    if False:\n",
     "D15 a passing Lean summary `enforced` under lean-whole-tree-gate (registered `none`; writer): mutant stayed green"),
    # D15: the ceiling no longer immutable
    ("D15-ceiling-mutable", "public", ["D15"], "core.py",
     "        if nic != oic:\n",
     "        if False:\n",
     "D15 a registered producer's independence_ceiling raised in place (immutability): mutant stayed green"),
    # D15: the registry rule's closed vocabulary dropped (only the schema would refuse)
    ("D15-ceiling-vocab-removed", "public", ["D15"], "core.py",
     "        if ic is not None and ic not in INDEPENDENCE_RANK:\n",
     "        if False:\n",
     "D15 independence_ceiling 'withheld' (the registry rule, schema bypassed): mutant stayed green"),
    # Fable review should-fix: the row-shape rule removed (a code-span pipe shifts the column, misread GREEN)
    ("D11-row-shape-check-removed", "public", ["D11"], "validate.py",
     "            shape = ROW_SHAPE if headed and n >= 2 and len(cells) != len(head_cells) else None\n",
     "            shape = None\n",
     "D11 a cited row with a code-span pipe in an earlier cell (`` `a|b` ``): mutant stayed green"),
    ("A5-row-shape-check-removed", "public", ["A5"], "validate.py",
     "            shape = ROW_SHAPE if headed and n >= 2 and len(cells) != len(head_cells) else None\n",
     "            shape = None\n",
     "A5 a cited advisory row with a code-span pipe in an earlier cell (`` `a|b` ``): mutant stayed green"),
    # Fable review should-fix: back to the naive split (escaped pipes split too): the row-shape rule still
    # makes the escaped-pipe probe RED, but for another reason, so the needle-bound control fails
    ("D11-naive-split", "public", ["D11"], "validate.py",
     '    return [c.strip() for c in _UNESCAPED_PIPE.split(s)]\n',
     '    return [c.strip() for c in s.split("|")]\n',
     "D11 a cited row with an escaped pipe in an earlier cell reads its real Independence cell: mutant stayed "
     "green (RED for the wrong reason"),
    # D11 (Fable review note 1, H4/T6): the closed Independence vocabulary dropped (exact-text matching again)
    ("D11-closed-vocab-removed", "public", ["D11"], "validate.py",
     "        if cell not in INDEPENDENCE_VOCAB:\n",
     "        if False:\n",
     "D11 REPORT.md hand-edited: the pass's `not recorded` restyled as **enforced**: mutant stayed green"),
    # A5 (Fable review note 1, the same shape): the closed Status vocabulary dropped
    ("A5-closed-vocab-removed", "public", ["A5"], "validate.py",
     "        elif cell not in STATUS_VOCAB:\n",
     "        elif False:\n",
     "A5 REPORT.md hand-edited: the advisory row's Status restyled as **RED**: mutant stayed green"),
    # D11: a renderer that infers a value for "not recorded"
    ("D11-renderer-infers-null", "public", ["D11"], "render.py",
     "    return v if v is not None else core.NOT_RECORDED\n",
     '    return v if v is not None else "temporal"\n',
     "D11 clean: rows show `temporal`, `not recorded` and `none`, and the passing summary with no "
     "independence shows `not recorded` (never inferred); the tree validates: clean tree red"),
    # D10: the null-spelling rule removed (the schema's enum still refuses null, for another reason)
    ("D10-null-spelling-removed", "public", ["D9"], "core.py",
     "            for f in ADDITIVE_FIELDS if f in rec and rec[f] is None]\n",
     "            for f in ADDITIVE_FIELDS if False]\n",
     "D9 c failure_class written as JSON null: mutant stayed green"),
    # D9/E4: the per-producer record_kinds rule bypassed (a revision from a producer that does not register it)
    ("D9-revision-kind-unregistered-ok", "public", ["D9"], "core.py",
     "    if rec[\"record_kind\"] not in e[\"record_kinds\"]:\n",
     "    if False:\n",
     "D9 j a revision from a producer that does not register the kind, hand-appended (validator, E4): mutant stayed green"),
    # r1 S-4: the per-finding baseline binding removed
    ("R1S4-finding-binding-removed", "dev", ["C13"], "validate.py",
     "            errs += finding_baseline_errors(ob, r, rid, sc, art)\n",
     "            errs += []  # MUTANT: per-finding binding removed\n",
     "C13 a-ix (dev, R4-S1 a') a finding naming a baseline-`match` program diverges/silent: mutant stayed green"),
    ("C18-argv-rule-removed", "public", ["C18"], "write.py",
     "    if [_norm(a) for a in subject.argv] != [_norm(subject.binary)]:",
     "    if False:",
     "C18 i SubjectRun(argv=[fake_b], binary=fake_a): mutant stayed green"),
    ("C32-prefix-ends-at-backslash", "dev", ["C32"], "scrub.py",
     '        if c == "\\\\" and i + 1 < len(lhs):\n            out.append(lhs[i + 1])\n            i += 2\n            continue\n',
     '        if c == "\\\\":\n            break\n',
     "C32 clean: the real snapshot script parses: clean tree red"),
    # ---- codex x1 closures: each new control is itself paired
    # B1: the third-party identity check skipped (the old silent fall-through)
    ("X1B1-engine-check-skipped", "public", ["X1-B1"], "write.py",
     "    if engine_recs:\n        check_third_party_subject(root, subject, engine_recs)\n",
     "",
     "X1-B1 the engine version TYPED (0.61.3) while the engine that ran is 0.61.2: mutant stayed green"),
    # B1: a third-party path allowed to bind pythscribe
    ("X1B1-binding-coherence-removed", "public", ["X1-B1"], "core.py",
     "    return errs + registry_binding_errors(reg)\n",
     "    return errs\n",
     "X1-B1 registry: a path binding 'third-party' with implementations [pythscribe]: mutant stayed green"),
    # B1 (dev): the pinned-object lock re-check removed
    ("X1B1-dev-lock-recheck-removed", "dev", ["X1-B1dev"], "validate.py",
     "                errs += third_party_errors(ob, r, r[\"record_id\"][4:16])\n",
     "                pass\n",
     "X1-B1 dev: hand-appended third-party record, detail.env_lock_sha256 of another lock: mutant stayed green"),
    # B2: the explicit label set removed (back to "any rank <= the ceiling")
    ("X1B2-label-set-removed", "public", ["X1-B2"], "core.py",
     '    if rec["binding_strength"] not in labels:\n',
     "    if False:\n",
     "X1-B2 S8 relabelled bounded-model-checked (below the machine-checked ceiling; writer): mutant stayed green"),
    # B3: claim dropped from the summary <-> finding resolution
    ("X1B3-claim-not-resolved", "public", ["X1-B3"], "core.py",
     '            for fld in ("producer", "producer_version", "path", "claim", "oracle", "derivation", "class"):\n',
     '            for fld in ("producer", "producer_version", "path", "oracle", "derivation", "class"):\n',
     "X1-B3 the reviewer's witness: summary for claim B counts claim A's finding (writer): mutant stayed green"),
    # B3: claim dropped from the summary key (two claims on one corpus then "contradict")
    ("X1B3-claim-not-in-key", "public", ["X1-B3"], "core.py",
     '            rec["path"], rec["claim"], s["id"], canonical(rec["oracle"]))\n',
     '            rec["path"], s["id"], canonical(rec["oracle"]))\n',
     "X1-B3 clean: per-claim findings + one summary per claim on one path and corpus (claim is in the summary "
     "key, so they are not contradictory): clean tree red"),
    # B3: the summary-vs-finding strength relation removed
    ("X1B3-strength-relation-removed", "public", ["X1-B3"], "core.py",
     '            if STRENGTH_RANK[rec["binding_strength"]] > STRENGTH_RANK[f["binding_strength"]]:\n',
     "            if False:\n",
     "X1-B3 a summary stronger than a finding it counts: mutant stayed green"),
    # S1: the core float rule removed (the schema's standard `integer` then accepts 104.0 / -0.0)
    ("X1S1-float-check-removed", "public", ["C10-C11"], "core.py",
     "        if isinstance(v, float):\n",
     "        if False:\n",
     "C11 counts.n: 104.0 (an integral float): mutant stayed green"),
    # S2: expiry ignored (every waiver active forever)
    ("X1S2-expiry-ignored", "public", ["X1-S2"], "core.py",
     '    return exp is None or as_of <= exp\n',
     "    return True\n",
     "X1-S2 the reviewer's witness evaluated as of 2026-09-27 renders 1 waiver expired: clean tree red"),
    # S2: the "not before the newest record" guard removed (a stale date keeps an expired waiver active)
    ("X1S2-stale-date-accepted", "public", ["X1-S2"], "render.py",
     "    if newest is not None and as_of < newest:\n",
     "    if False:\n",
     "X1-S2 a rendering dated before its newest record (2026-09-24): mutant stayed green"),
    # #563: the ONE cell-escaping authority bypassed (a `|` in subject.id is a 17-cell row again)
    ("I563-cell-escape-removed", "public", ["I563"], "render.py",
     '        lines.append("| " + " | ".join(cell(c) for c in r) + " |")\n',
     '        lines.append("| " + " | ".join(r) + " |")\n',
     "I563 the row for a subject.id with a `|` reads back at the header's shape: clean tree red"),
    # #563: only the line-break escapes dropped. The validator stays GREEN here (the split row is no longer a
    # table row, so the A5/D11 readers skip it), so only the read-back SPOT catches it
    ("I563-line-break-escape-removed", "public", ["I563"], "render.py",
     ', **{c: f"&#x{ord(c):X};" for c in _LINE_BREAKS}}\n',
     '}\n',
     "I563 the row for a subject.id with U+2028 reads back at the header's shape: clean tree red"),
    ("C33-cat-file-not-ancestry", "dev", ["C33"], "validate.py",
     '            rc = core.git(root, "merge-base", "--is-ancestor", sha, head, check=False, env=env).returncode',
     '            rc = core.git(root, "cat-file", "-e", sha, check=False, env=env).returncode',
     "C33 a squash-merge of an evidence-carrying branch: mutant stayed green"),
]


def _root(tmp, name):
    """A minimal selftest root: the real tools/evidence + gate inputs, a synthetic scrub authority."""
    r = Path(tmp) / name
    t = G.make(Path(tmp), G.env_for(Path(tmp) / f"_{name}"), name)
    assert t == r
    return r


def _selftest(root, profile, only):
    env = G.env_for(root.parent / f"_{root.name}_run")
    return G.run([G.PY, "-E", "-s", "-S", "-m", "tools.evidence.selftest", "--profile", profile, "--only", *only],
                 root, env)


def test_unmutated_controls_are_green(tmp_path):
    root = _root(tmp_path, "clean")
    jobs = []
    for profile in ("public", "dev"):
        only = sorted({c for _i, p, cs, *_ in MUTANTS if p == profile for c in cs})
        env = G.env_for(tmp_path / f"_run_{profile}")
        jobs.append(([G.PY, "-E", "-s", "-S", "-m", "tools.evidence.selftest", "--profile", profile, "--only", *only],
                     root, env))
    for rc, out in G.run_all(jobs):
        assert rc == 0 and "evidence-selftest: OK" in out, out[-1500:]


@pytest.mark.parametrize("mid,profile,only,fname,old,new,expect", MUTANTS, ids=[m[0] for m in MUTANTS])
def test_each_code_mutant_is_caught_by_the_selftest(tmp_path, mid, profile, only, fname, old, new, expect):
    root = _root(tmp_path, "m")
    G.patch(root / "tools" / "evidence" / fname, old, new)
    rc, out = _selftest(root, profile, only)
    assert rc == 1, f"{mid}: the selftest must exit 1 under the mutant:\n{out[-1500:]}"
    assert expect in out, f"{mid}: expected {expect!r} in:\n{out[-2500:]}"
