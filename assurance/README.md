# Evidence records (schema v1)

Every correctness claim PythScribe publishes is one line of `assurance/evidence.jsonl`, in one
format, written by one validating writer and re-validated by one gate. Performance and token
metrics stay in the benchmark ledger (`examples/cloudflare-bench/bench/ablations/ledger.jsonl`);
the two cross-reference by `raw_ref.ledger`.

| File | Role |
|---|---|
| `evidence.schema.json` | JSON Schema (draft 2020-12), `schema_version: 1`. **Byte-frozen**: its sha256 is pinned in the validator. A new field, enum member or record kind is `evidence.v2.schema.json` (additive only; every schema accepts every earlier record). |
| `producers.json` (+ `producers.schema.json`) | The producer registry: each producer's mechanism, binding-strength **ceiling**, independence ceiling (D15), record kinds, finding verdicts, oracles, paths (each bound to its implementations, claim texts and subject binding) and expected subjects. Mechanism, ceiling and each path's implementations/subject binding are immutable once registered; every byte change bumps `registry_version`. |
| `evidence.jsonl` | The records, append-only. Each line is the canonical form of one record (sorted keys, no whitespace, UTF-8, `\n`). |
| `REPORT.md` | A rendering of the records. Never edited by hand. |

## A record

A closed JSON object (`schema_version`, `record_id`, `record_kind` finding/summary/waiver/revision,
`producer`, `producer_version`, `subject` {kind, id, content_sha256, implementation, subject_commit,
release}, `path`, `claim`, `binding_strength`, `authorship`, `oracle`, `verdict`, `divergence`,
`counts`/`findings` on summaries, `waiver` on waivers, optional `detail`, `raw_ref`, `date`, and the
reserved `record_hash`/`prev_hash`, always `null` in v1).

- `record_id` = `"ev1-" + sha256(canonical(record without record_id, date, record_hash, prev_hash))`.
- `binding_strength` uses the TRUST.md vocabulary (`machine-checked` > `bounded-model-checked` >
  `credible-compilation` > `tested` > `trusted`). It must be the label of the producer's mechanism
  (kernel-replay: machine-checked; bounded-model-check: bounded-model-checked; translation-validation:
  credible-compilation; differential: tested; audit: trusted -- a lower rank is a different kind of
  evidence, never a weaker claim of the same kind; a waiver is always trusted), and never exceed the
  producer's registered ceiling, which never exceeds what its mechanism allows.
- `subject.subject_commit` and `subject.implementation.version` of a PythScribe subject are
  **derived, never typed**: the writer reads the `pyths build-info` stamp of the binary that ran
  (`binary` paths) or HEAD itself (`tree` paths). `release` is set exactly when `subject_commit` is
  the commit of tag `v<cargo version>` (an rc or any other tag there does not count); otherwise
  `version` is `<cargo>+g<12 hex>`. The writer and the dev validator apply this ONE rule
  (`tools.evidence.core.release_of`).
- A third-party engine subject (Numba, Bodo, PySpark; producer `udf-divergence-third-party`, path
  binding `third-party`) carries `subject_commit: null`. Its identity is derived too: the engine
  name + the version the writer probes under the interpreter that ran it
  (`tools.evidence.engine_probe`) + `producer_version` + a committed environment lock that pins
  exactly that version (named with its sha256 in `detail.env_lock`/`detail.env_lock_sha256`).
- A summary counts only findings about its own `claim` (the claim is in the summary key).
- A waiver is active on an evaluation date up to and including its `expires`. Every rendered view
  states its date (`Evaluated as of:`; `render --as-of`, default the newest record's date, never the
  clock) and shows "k waived" or "k waiver expired"; neither is subtracted.
- `derivation` (`oracle` | `spec` | `code`: where the expectation came from -- an oracle such as
  CPython, acceptance criteria, or the implementation itself, regression only) and `class`
  (`deterministic` | `advisory`) are required, each within the producer's registered
  `derivations`/`classes`. An **advisory** record never renders as RED: the report's Status column
  shows `advisory`, and the validator refuses any rendered row that cites one with a `RED` cell.
- **Additive fields (spec D9-D12, user 2026-10-08; the one in-place v1 amendment, made before any tagged
  release).** `failure_class` (findings only: `n-plus-1`, `missing-tenant-filter`, `sql-injection`,
  `auth-bypass`, `secret-in-logs`, `xss`, `off-by-one`, `regression`, `missing-test`, `stale-comment`,
  `other` -- not the same field as `class`), `independence` (findings and summaries: `enforced` |
  `temporal` | `none`) and the `revision` record kind, which requires `revision_class` (`epistemic` |
  `semantics-preserving` | `normative`). They are optional: absent means "not recorded", JSON `null` is
  refused, and nothing infers a value. Every earlier record is unchanged. The report shows each record's
  own independence or `not recorded`, and the validator refuses any rendered row that shows an
  independence above its record's (a pass is never reported stronger than its separation). A record's
  independence is never above its producer's registered `independence_ceiling` (spec D15; absent =
  `none`, immutable once registered) nor, for a summary, above any finding it counts. Every producer
  registered today declares `none`.
- Canonical form = RFC 8785 (JCS) for every valid record: keys match `^[a-z][a-z0-9_]{0,63}$`,
  integers only (within +-(2^53-1)), NFC strings, no lone surrogates, every array a sorted set.

## Writing

Only `tools/evidence/write.py` writes. Producers call `write.append(records, subject=...)` (and
pass `mutant=<name>` when their run is a negative-control mutant: the writer then refuses); it
validates the whole batch against the file, refuses anything invalid (nothing written), and appends
atomically under a lock. A record already present is a no-op; a conflicting summary is refused.

## Verification procedure (auditor-readable)

```
python -E -s -S -m tools.evidence.validate --profile public   # any tree, incl. the public mirror
python -E -s -S -m tools.evidence.selftest --profile public   # the paired negative controls
bash scripts/evidence_gate.sh public . python                 # both, the way every gate runs them
```

The validator re-checks every line (schema, registry ceilings, canonical bytes, ids, summary tallies,
waivers), walks the first-parent git history (each version of `evidence.jsonl` is a byte-prefix of the
next; the registry is immutable per producer and version-bumped), checks the schema freeze, checks
this directory's renderings two-sided, and checks the `-text` byte pins. It refuses a shallow clone
("history unverifiable"). It is stdlib-only by invocation (`-E -s -S`).

## Merging

Branches that carry evidence merge `--no-ff` only (a squash or rebase rewrites the commits records
name). `evidence.jsonl` uses git's `union` merge driver, whose line order is unspecified: if the
merged file is not first-parent append-only, redo it with
`python -m tools.evidence.write --merge-from <branch>` (starts from the first parent's bytes and
appends the branch's missing lines in its order; it can move committed lines, never create one), then
re-render `REPORT.md` (`python -m tools.evidence.render --update assurance/REPORT.md`).

## Limits of v1 (stated)

v1 guarantees validity, ceiling-soundness, subject binding at write time and append-only history. It
does not guarantee **origin**: a well-formed row appended by hand, or written through a tampered
`build-info`, is indistinguishable from a writer row (`record_hash`/`prev_hash` are reserved for a hash chain and
signatures). The `python -m tools.evidence.lint` report of lines
that mention the record file is advisory: a reviewer's aid, never a gate.

## Schema v2 (evidence kind, scope, severity)

From the v2 cutover (`evidence.v2.schema.json` committed) the writer writes only `schema_version: 2`.
The v1 lines above stay byte-identical; each has exactly one appended `migration` record (rule
`migration/1`) carrying its derived kind, scope and severity. A v2 record carries three independent
fields:

- **`evidence_kind`**, how the result was established: `FORMAL_PROOF`, `EXHAUSTIVE_FINITE_CHECK`,
  `STATIC_FINDING`, `DIFFERENTIAL_TEST`, `STATISTICAL_ESTIMATE` (reserved: not registrable in this release) or
  `UNKNOWN`; bounded by the producer's mechanism.
- **`scope`**, what was analysed and under which assumptions: every member present, each a value,
  `UNKNOWN` or (where the kind allows) `NOT_APPLICABLE`. A differential scope states its budget and
  the fixed oracle statement: the oracle is the oracle for the tested environment, and agreement on
  the inputs tried is not a proof that coverage is complete.
- **`severity`**, the verdict of a registered policy (`policies.json`, `policy/1`), recomputed by
  the validator and never typed by a producer: `RED` only with an established result (a validated
  reproducer, complete path, counterexample, failed case, or a recorded `confirmed_absence`), never on
  model judgment alone. A clean result renders as `info: no finding within this scope` followed by
  its unknowns, never as "safe".

Four statement kinds are kept apart in every record and view: observation, analysis result, policy
verdict, guarantee (a registered property within a registered model). Deterministic does not mean
correct; a failing control validates one case, not soundness or recall.

| File | Role |
|---|---|
| `evidence.v2.schema.json` | The v2 record shape (v1 lines validate under it unchanged). |
| `policies.json` | Policies, classifications, projections, registered outputs, controls, constructs, domains, models, lookup rules and endpoints; every registered version immutable. |
| `assumptions.json` | Registered assumptions and the required set per (producer, path, kind). |
| `closure/index.jsonl`, `closure/projections/` | The evidence-input closure: every (commit, path) a rule reads at a pinned commit, with the blob's SHA-256 and a content-addressed projection, so a public reader re-derives every record offline. |
| `external/` | Recorded external-evidence envelopes (request identity, transport, digests only). |

The writer's outputs (the ledger, the closure index, the content-addressed files) form one
transaction: emissions at one HEAD leave a pending delta, `python -m tools.evidence.write --publish`
commits exactly it plus the renderings, and `--discard` restores them to HEAD. The `dev` gate is
GREEN only on a published tree.
