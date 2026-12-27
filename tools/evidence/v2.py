"""The ONE authority for v2 evidence records (spec 19-11-26-lib-evidence-schema).

The writer, the validator, the renderer and the selftest all read the tables and call the functions here;
nothing else re-implements a v2 rule. Stdlib only. Every check reports a **reason code** ``INV-n:<slug>``
plus a message; a control declares the exact set of codes it must produce (validation section 0), and every
code maps to exactly one row of the pinned check table (INV-28, T24).

Sections: constants and frozen tables; registries (policies.json, assumptions.json); domains and
identities; envelopes and classification; policy and aggregation; unknowns; the per-record checks; the
ledger-level checks; the migration rule ``migration/1``.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from tools.evidence import closure, core

UNKNOWN = "UNKNOWN"
NA = "NOT_APPLICABLE"
NONE = "NONE"
SELF = "self"
MIGRATED = "migrated"

SCHEMA_V2 = "assurance/evidence.v2.schema.json"
POLICIES = "assurance/policies.json"
ASSUMPTIONS = "assurance/assumptions.json"
MARKER = "assurance/CONTROL"
CHECK_TABLE_FIXTURE = "tests/assurance/fixtures/v2_check_table.json"
RELATION_FIXTURE = "tests/assurance/fixtures/v2_relation.json"

KINDS = ("FORMAL_PROOF", "EXHAUSTIVE_FINITE_CHECK", "STATIC_FINDING", "DIFFERENTIAL_TEST",
         "STATISTICAL_ESTIMATE", "UNKNOWN")
LEVELS = ("info", "advisory", "RED")
LEVEL_RANK = {lv: i for i, lv in enumerate(LEVELS)}
OUTCOMES = ("confirmed_absence", "confirmed_presence", "timeout", "auth_failure", "error")
TRANSPORTS = ("completed", "connect_timeout", "read_timeout", "dns_failure", "tls_failure", "connection_reset",
              "refused_by_client")
#: Registered failure statuses of a run artifact (a reproducer's result, a failed case). The corpus statuses
#: here are exactly the ones validate.HARNESS_STATUS counts as a difference (a test holds the two equal);
#: `deviation` is a documented difference and still a difference.
FAILURE_STATUSES = ("diverge", "deviation", "crash", "exc_msg", "ps_runtime", "fail")
#: The pinned v0.2.12 cutover registry_version for the ``statistical`` reservation (INV-14). None: not yet
#: cut, so no tree without a control marker may register a ``statistical`` producer.
STATISTICAL_CUTOVER_REGISTRY_VERSION = None
ORACLE_STATEMENT = ("{name} {version} is the oracle for the tested environment; agreement on the inputs tried "
                    "is not a proof that coverage is complete.")
PLACEHOLDERS = frozenset({"", "n/a", "N/A", "na", "NA", "none", "None", "null", "-", "?", "unknown", "tbd", "TBD"})

# ---------------------------------------------------------------- the frozen compatibility relation (5.1)
_ANY = "any"
_ANY_UNRESERVED = "any-unreserved"
RELATION = {
    "kernel-replay": {"kinds": ["FORMAL_PROOF", "UNKNOWN"], "label": "machine-checked",
                      "oracles": ["lean4-kernel"], "bindings": ["tree"],
                      "verdicts": {"FORMAL_PROOF": ["diverges", "inconclusive", "match"],
                                   "UNKNOWN": ["inconclusive"]}},
    "bounded-model-check": {"kinds": ["UNKNOWN"], "label": "bounded-model-checked", "oracles": ["kani"],
                            "bindings": ["tree"], "verdicts": {"UNKNOWN": ["inconclusive"]}},
    "translation-validation": {"kinds": ["UNKNOWN"], "label": "credible-compilation", "oracles": [],
                               "bindings": ["binary"], "verdicts": {"UNKNOWN": ["inconclusive"]}},
    "differential": {"kinds": ["DIFFERENTIAL_TEST", "UNKNOWN"], "label": "tested", "oracles": _ANY_UNRESERVED,
                     "bindings": ["binary", "third-party"],
                     "verdicts": {"DIFFERENTIAL_TEST": ["diverges", "inconclusive", "match", "refused"],
                                  "UNKNOWN": ["inconclusive"]}},
    "audit": {"kinds": ["UNKNOWN"], "label": "trusted", "oracles": _ANY, "bindings": ["tree"],
              "verdicts": {"UNKNOWN": ["inconclusive"]}},
    "exhaustive-check": {"kinds": ["EXHAUSTIVE_FINITE_CHECK", "UNKNOWN"], "label": "tested",
                         "oracles": _ANY_UNRESERVED, "bindings": ["binary", "tree"],
                         "verdicts": {"EXHAUSTIVE_FINITE_CHECK": ["diverges", "inconclusive", "match"],
                                      "UNKNOWN": ["inconclusive"]}},
    "static-analysis": {"kinds": ["STATIC_FINDING", "UNKNOWN"], "label": "trusted",
                        "oracles": ["pyths-static-analyser"], "bindings": ["tree"],
                        "verdicts": {"STATIC_FINDING": ["diverges", "inconclusive", "match"],
                                     "UNKNOWN": ["inconclusive"]}},
    "statistical": {"kinds": ["STATISTICAL_ESTIMATE", "UNKNOWN"], "label": "tested", "oracles": _ANY_UNRESERVED,
                    "bindings": ["binary"],
                    "verdicts": {"STATISTICAL_ESTIMATE": ["diverges", "inconclusive", "match"],
                                 "UNKNOWN": ["inconclusive"]}},
}
MECHANISM_MAX_V2 = {m: r["label"] for m, r in RELATION.items()}


def reserved_oracles():
    """{oracle name: mechanism} for every name a row reserves."""
    out = {}
    for m, r in RELATION.items():
        if isinstance(r["oracles"], list):
            for n in r["oracles"]:
                out[n] = m
    return out


def oracle_allowed(mech, name):
    r = RELATION[mech]
    o = r["oracles"]
    if o == _ANY:
        return True
    if o == _ANY_UNRESERVED:
        return name not in reserved_oracles()
    return name in o


# ---------------------------------------------------------------- the three-state scope table (5.2)
_R, _N = "req", "na"
SCOPE_TABLE = {
    #                  FORMAL  EXHAUST STATIC  DIFF    STAT    UNKNOWN
    "subjects":         (_R,    _R,     _R,     _R,     _R,     _R),
    "constructs":       (_R,    _R,     _R,     _N,     _N,     _R),
    "inputs":           (_N,    _N,     _N,     _R,     _R,     _R),
    "space":            (_N,    _R,     _N,     _N,     _N,     _R),
    "model":            (_R,    _N,     _N,     _N,     _N,     _R),
    "assumptions":      (_R,    _R,     _R,     _R,     _R,     _R),
    "platform":         (_R,    _R,     _R,     _R,     _R,     _R),
    "versions":         (_R,    _R,     _R,     _R,     _R,     _R),
    "oracle_statement": (_N,    _N,     _N,     _R,     _R,     _N),
    "external":         (_R,    _R,     _R,     _R,     _R,     _R),
    "sample":           (_N,    _N,     _N,     _N,     _R,     _N),
}
_KIND_COL = {"FORMAL_PROOF": 0, "EXHAUSTIVE_FINITE_CHECK": 1, "STATIC_FINDING": 2, "DIFFERENTIAL_TEST": 3,
             "STATISTICAL_ESTIMATE": 4, "UNKNOWN": 5}
NESTED = {"inputs": ("count", "limits", "set", "time_limit"), "space": ("domain", "enumerated", "size"),
          "platform": ("arch", "js_engine", "oracle_build", "os"),
          "versions": ("analyser", "dependencies", "oracle", "subject_build"),
          "sample": ("bound", "level", "n", "population", "rate")}
GUARANTEE_SCOPE = ("assumptions", "constructs", "model", "space", "subjects")
REPRO_MEMBERS = ("analyser", "configuration", "dependencies", "external", "policy", "rules", "source")


def scope_cell(member, kind):
    return SCOPE_TABLE[member][_KIND_COL[kind]]


# ---------------------------------------------------------------- the closed scope-value validator (5.2, INV-3)
# One function decides whether a scope member that is not UNKNOWN / NOT_APPLICABLE holds a value of the one shape
# its row admits; every identity rule (INV-27) and the guarantee relation (INV-4) read a member only after this
# validator accepted it. Any other JSON value (null, a number, a boolean, a list where an object is required, an
# object with a missing or extra key) is RED here, never a silent pass-through.
def _text(v):
    return isinstance(v, str) and v not in PLACEHOLDERS and v not in (UNKNOWN, NA)


def _nat(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _pos_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and 0 < v < float("inf")


def _str_set(v):
    return isinstance(v, list) and all(_text(x) for x in v) and is_set(v)


def _content_set(v):
    return (isinstance(v, dict) and sorted(v) == ["count", "digest", "ref"] and _text(v["ref"]) and _nat(v["count"])
            and closure.is_sha256(v["digest"]))


def _one_subject(v):
    return isinstance(v, dict) and sorted(v) == ["path", "sha256"] and _text(v["path"]) and closure.is_sha256(v["sha256"])


def _rational_shape(v):
    return (isinstance(v, dict) and sorted(v) == ["den", "num"] and all(isinstance(v[k], int) and not isinstance(v[k], bool)
                                                                          for k in ("den", "num")))


def _named_version(v):
    return isinstance(v, dict) and sorted(v) == ["name", "version"] and _text(v["name"]) and _text(v["version"])


def _subject_build(v):
    return (isinstance(v, dict) and sorted(v) == ["implementation", "subject_commit"]
            and _named_version(v["implementation"])
            and (v["subject_commit"] is None or closure.is_commit(v["subject_commit"])))


SCOPE_VALUE = {
    "subjects": lambda v: _content_set(v) or _one_subject(v),
    "constructs": lambda v: isinstance(v, list) and all(is_ident(c) for c in v) and is_set(v),
    "inputs": lambda v: isinstance(v, dict),
    "space": lambda v: isinstance(v, dict),
    "model": lambda v: is_ident(v),
    "assumptions": _str_set,
    "platform": lambda v: isinstance(v, dict),
    "versions": lambda v: isinstance(v, dict),
    "oracle_statement": _text,
    "external": lambda v: isinstance(v, list) and all(isinstance(x, str) and x.startswith("ext-") for x in v)
    and is_set(v),
    "sample": lambda v: isinstance(v, dict),
}
NESTED_VALUE = {
    ("inputs", "set"): lambda v: v == "subjects" or _content_set(v),
    ("inputs", "count"): _nat,
    ("inputs", "time_limit"): _pos_number,
    ("inputs", "limits"): lambda v: isinstance(v, dict) and bool(v) and all(_text(k) and _nat(x) for k, x in v.items()),
    ("space", "domain"): lambda v: is_ident(v),
    ("space", "size"): _nat,
    ("space", "enumerated"): _nat,
    ("platform", "os"): _text,
    ("platform", "arch"): _text,
    ("platform", "js_engine"): _text,
    ("platform", "oracle_build"): _text,
    ("versions", "subject_build"): _subject_build,
    ("versions", "analyser"): lambda v: closure.is_commit(v),
    ("versions", "oracle"): _named_version,
    ("versions", "dependencies"): _str_set,
    ("sample", "population"): lambda v: is_ident(v),
    ("sample", "n"): lambda v: isinstance(v, int) and not isinstance(v, bool),
    ("sample", "rate"): _rational_shape,
    ("sample", "bound"): _rational_shape,
    ("sample", "level"): _rational_shape,
}


def scope_value_ok(member, v, nested=None):
    """True iff ``v`` (not UNKNOWN / NOT_APPLICABLE) is a value of the one shape ``member`` (or its nested
    ``nested`` member) admits. The one boundary every scope value passes before any rule reads it."""
    if nested is None:
        return bool(SCOPE_VALUE[member](v))
    return bool(NESTED_VALUE[(member, nested)](v))


def scope_valid(sc, member):
    """True iff ``sc[member]`` holds a VALUE (not UNKNOWN / NA) that the closed validator accepts, nested
    members included (a nested UNKNOWN is a legal state but not a value)."""
    if not isinstance(sc, dict) or member not in sc or sc[member] in (UNKNOWN, NA):
        return False
    v = sc[member]
    if not scope_value_ok(member, v):
        return False
    if member in NESTED:
        return sorted(v) == sorted(NESTED[member]) and all(
            v[k] not in (UNKNOWN, NA) and scope_value_ok(member, v[k], k) for k in NESTED[member])
    return True


# ---------------------------------------------------------------- the statement map (5.3)
STATEMENT_MAP = {
    "observation": ["class", "date", "detail", "external", "origin", "provenance", "raw_ref", "subject"],
    "analysis": ["binding_strength", "claim", "counts", "divergence", "establishing", "evidence_kind", "findings",
                 "scope", "verdict"],
    "policy": ["severity"],
    "guarantee": ["guarantee"],
    "identity": ["authorship", "derivation", "establishes", "failure_class", "independence", "migrates",
                 "operation", "oracle", "path", "prev_hash", "producer", "producer_version", "record_hash",
                 "record_id", "record_kind", "repro", "revision_class", "schema_version", "waiver"],
}

# ---------------------------------------------------------------- establishing forms (5.4)
FORMS = ("complete_path", "counterexample", "external", "failed_case", "reproducer")
ACCEPTED_FOR = {"reproducer": ("DIFFERENTIAL_TEST",), "complete_path": ("STATIC_FINDING",),
                "counterexample": ("FORMAL_PROOF",), "failed_case": ("EXHAUSTIVE_FINITE_CHECK",),
                "external": KINDS}
ARTIFACT_FORMS = ("counterexample", "failed_case", "reproducer")

# ---------------------------------------------------------------- the check table (6.3, INV-28)
#: id -> (operands, dev, public, writer). Pinned by CHECK_TABLE_FIXTURE; the validator refuses to run a check
#: whose row differs (INV-28). ``public`` False = a dev-only check, named in public's output line.
CHECKS = {
    "shape": ("record, schemas, registries at HEAD (ship)", True, True, "yes"),
    "guarantee": ("earlier records, registries, domains, models (ship)", True, True, "yes"),
    "policy": ("stored inputs, child records, policies.json (ship)", True, True, "yes"),
    "external": ("envelopes, records, lookups (ship)", True, True, "stamps the header"),
    "request": ("envelopes, records, lookups at HEAD, the closure's lookups projection (ship)", True, True,
                "the recording client records it; the writer refuses a mismatched observation"),
    "pending-delta": ("HEAD's O_w vs the working tree's (git)", True, False,
                      "yes: the clean-tree precondition inside O_w"),
    "published": ("HEAD vs the working tree; HEAD's tree (git)", True, False, "publish stages exactly the delta"),
    "successor": ("the published mirror's and the dev assurance/ (ship)", True, False, "n/a"),
    "renderings": ("REPORT.md, TRUST.md, ledger (ship)", True, True, "n/a"),
    "origin": ("records, assurance/CONTROL, controls (ship)", True, True, "derives origin"),
    "repro": ("records (ship)", True, True, "yes"),
    "migration": ("v1 records, closure projections (ship)", True, True, "migration mode"),
    "v1-history-walk": ("git history (git)", True, False, "n/a"),
    "v1-frozen": ("files (ship); the cutover marker", True, True, "refuses"),
    "sample": ("record, domains (ship)", True, True, "yes"),
    "statistical-reservation": ("every registry version (git) / HEAD registry (ship)", True, True, "refuses"),
    "registry-immutability": ("registry history (git)", True, False, "n/a"),
    "assumptions": ("record, closure entry incl. absence entries (ship)", True, True, "yes"),
    "links": ("ledger, closure projections (ship)", True, True, "yes"),
    "input-bytes": ("program / source bytes at the commit (git)", True, False, "at HEAD"),
    "closure": ("closure (ship)", True, True, "builds"),
    "closure-git": ("git objects (git)", True, False, "derives from git"),
    "provenance": ("records, closure index, outputs (ship)", True, True,
                   "committed blob at HEAD = the producer-reported digest"),
    "identity": ("records, closure, registries (ship)", True, True, "yes"),
    "writer-head": ("HEAD", False, False, "yes"),
    "ancestry": ("git history (git)", True, False, "n/a"),
    "setup": ("the control runner and the T9 audit", False, False, "refuses on a mutated-copy"),
    "check-table": ("the pinned fixture (ship)", True, True, "n/a"),
}

#: reason slug -> check id (T24: every reason maps to exactly one row).
REASONS = {
    # INV-1/2/3/9/22 shape
    "INV-1:missing-field": "shape", "INV-1:unknown-key": "shape", "INV-1:shape": "shape",
    "INV-2:kind-not-allowed": "shape", "INV-3:scope-member-absent": "shape", "INV-3:na-not-permitted": "shape",
    "INV-3:not-value-or-unknown": "shape", "INV-3:oracle-statement": "shape", "INV-3:unknown-in-set": "shape",
    "INV-3:scope-value": "shape", "INV-9:statement-map": "shape", "INV-22:label": "shape",
    "INV-22:verdict-not-allowed": "shape", "INV-22:oracle-not-allowed": "shape", "INV-22:ceiling": "shape",
    "INV-22:relation-fixture": "check-table", "INV-1:set-order": "shape",
    # INV-4
    "INV-4:guarantee-kind": "guarantee", "INV-4:guarantee-scope-digest": "guarantee",
    "INV-4:support-empty": "guarantee", "INV-4:supporter-mismatch": "guarantee",
    "INV-4:supporter-not-match": "guarantee", "INV-4:property-not-registered": "guarantee",
    "INV-4:supporter-property": "guarantee", "INV-4:assumptions-differ": "guarantee",
    "INV-4:unknown-assumptions": "guarantee", "INV-4:model-differs": "guarantee",
    "INV-4:model-incomplete": "guarantee", "INV-4:guarantee-shape": "guarantee",
    # INV-5/6/15/23
    "INV-5:severity-differs": "policy", "INV-5:unregistered-policy": "policy", "INV-5:advisory-red": "policy",
    "INV-6:red-without-established": "policy", "INV-6:aggregated-stored": "policy",
    "INV-6:established-provenance-dropped": "policy", "INV-23:not-total": "policy",
    "INV-5:severity-shape": "policy",
    # INV-7/17/25 external
    "INV-7:only-absence-supports-red": "external", "INV-17:outcome-differs": "external",
    "INV-17:envelope-hash": "external", "INV-17:envelope-member": "external", "INV-17:response-null": "external",
    "INV-17:header-absent": "external", "INV-17:classification-not-total": "external",
    "INV-17:unregistered-classification": "external", "INV-25:execution-header": "external",
    "INV-7:request-not-derived": "external", "INV-7:envelope-missing": "external", "INV-7:network": "external",
    # INV-29
    "INV-29:request-absent": "request", "INV-29:request-differs": "request", "INV-29:time-differs": "request",
    "INV-29:wire-differs": "request", "INV-29:version-not-in-force": "request",
    "INV-29:classification-not-rule": "request", "INV-29:service-differs": "request",
    "INV-29:endpoint-not-listed": "request", "INV-29:no-lookup-rule": "request",
    # INV-30
    "INV-30:pending-delta": "pending-delta", "INV-30:not-published": "published",
    "INV-30:successor": "successor",
    # renderings
    "INV-8:vocabulary": "renderings", "INV-8:unknowns-cell": "renderings", "INV-8:view-clean": "renderings",
    "INV-9:cell-kind": "renderings", "INV-9:guarantee-cell": "renderings", "INV-9:column-missing": "renderings",
    "INV-8:rendering-differs": "renderings", "INV-15:unknown-clean": "renderings",
    "INV-20:rendered-identity": "renderings",
    # origin
    "INV-18:production-in-control": "origin", "INV-18:control-outside": "origin",
    "INV-18:control-id-mismatch": "origin", "INV-18:unregistered-control": "origin",
    "INV-10:outside-case": "origin", "INV-10:cross-origin": "origin",
    # repro
    "INV-11:nondeterministic": "repro", "INV-11:not-pinned": "repro",
    # migration
    "INV-12:migration-differs": "migration", "INV-12:incomplete": "migration", "INV-12:duplicate": "migration",
    "INV-20:field-not-allowed": "migration",
    # v1 frozen
    "INV-13:history": "v1-history-walk", "INV-13:schema-pin": "v1-frozen", "INV-13:fixture": "v1-frozen",
    "INV-13:v1-after-cutover": "v1-frozen",
    # sample / statistical
    "INV-14:sample": "sample", "INV-14:reserved-early": "statistical-reservation",
    # registry immutability
    "IMM:registry-changed": "registry-immutability",
    # assumptions
    "INV-16:required-missing": "assumptions", "INV-16:not-registered": "assumptions",
    "INV-16:unknown-on-resolved": "assumptions", "INV-16:version-differs": "assumptions",
    "INV-16:unregistered-assumption": "assumptions",
    # links
    "INV-19:unresolved": "links", "INV-19:form-not-accepted": "links", "INV-19:payload": "links",
    "INV-19:duplicate": "links", "INV-24:forward-link": "links", "INV-24:self-misplaced": "links",
    "INV-24:id-recompute": "links", "INV-19:failed-case-domain": "links", "INV-6:form-not-storable": "links",
    # input bytes
    "INV-19:input-bytes": "input-bytes",
    # closure
    "INV-21:missing-pair": "closure", "INV-21:extra-pair": "closure", "INV-21:projection-hash": "closure",
    "INV-21:member-outside": "closure", "INV-21:index": "closure", "INV-21:scrub": "closure",
    "INV-21:closure-git": "closure-git",
    # provenance
    "INV-25:produced-by-missing": "provenance", "INV-25:produced-by-unknown": "provenance",
    "INV-25:run-mismatch": "provenance", "INV-25:not-registered-output": "provenance",
    "INV-25:artifact-digest": "provenance", "INV-25:cross-origin": "provenance",
    # identity (INV-27)
    "INV-27:unregistered": "identity", "INV-27:digest": "identity", "INV-27:size": "identity",
    "INV-27:construct-not-in-scope": "identity", "INV-27:subjects-digest": "identity",
    "INV-27:model-pin": "identity",
    # writer-only
    "W:refused": "writer-head", "INV-20:ancestry": "ancestry", "ANC:ancestry": "ancestry",
    "INV-26:setup": "setup", "INV-28:check-table": "check-table", "INV-28:git-under-public": "check-table",
    "INV-28:public-line": "check-table",
    # v1 rules re-checked on v2 records (shape authority: v1's own messages)
    "V1:rule": "shape",
}


class Reporter:
    def __init__(self):
        self.items = []

    def add(self, code, msg):
        if code not in REASONS:
            raise KeyError(f"reason code {code!r} is not registered (T24)")
        self.items.append((code, msg))

    def codes(self):
        return sorted({c for c, _ in self.items})

    def lines(self):
        return [f"[{c}] {m}" for c, m in self.items]


def classify_v1(msg):
    """The reason code of a v1 core error string re-checked on a v2 record (shape authority)."""
    if "missing required field" in msg:
        return "INV-1:missing-field"
    if "not allowed here" in msg:
        return "INV-1:unknown-key"
    if "record_id does not recompute" in msg:
        return "INV-24:id-recompute"
    if "does not resolve to an earlier record" in msg:
        return "INV-19:unresolved"
    if "array is not a strictly ascending set" in msg:
        return "INV-1:set-order"
    if msg.startswith("$") or ": expected type" in msg or "is not one of" in msg or "does not match" in msg:
        return "INV-1:shape"
    return "V1:rule"


# ---------------------------------------------------------------- small helpers
def sha256_obj(x):
    return hashlib.sha256(core.canonical(x)).hexdigest()


def is_set(lst):
    """A set-array: strictly ascending by canonical bytes, no duplicates."""
    if not isinstance(lst, list):
        return False
    keys = [core.canonical(x) for x in lst]
    return all(a < b for a, b in zip(keys, keys[1:]))


def as_set(items):
    """Canonical order (by canonical bytes), duplicates removed: the writer's set builder."""
    seen = {}
    for x in items:
        seen.setdefault(core.canonical(x), x)
    return [seen[k] for k in sorted(seen)]


def is_ident(x):
    return (isinstance(x, dict) and sorted(x) == ["digest", "id", "version"] and isinstance(x["id"], str)
            and isinstance(x["version"], int) and not isinstance(x["version"], bool)
            and closure.is_sha256(x["digest"]))


def is_rational(x):
    return (isinstance(x, dict) and sorted(x) == ["den", "num"] and all(
        isinstance(x[k], int) and not isinstance(x[k], bool) for k in x) and x["den"] > 0)


def level_max(*lvs):
    return max(lvs, key=lambda v: LEVEL_RANK[v]) if lvs else "info"


def guarantee_scope_digest(scope):
    return sha256_obj({k: scope.get(k) for k in GUARANTEE_SCOPE})


def oracle_statement(oracle):
    return ORACLE_STATEMENT.format(name=oracle["name"], version=oracle["version"])


def ext_id(entry):
    return "ext-" + sha256_obj({k: v for k, v in entry.items() if k != "id"})


# ---------------------------------------------------------------- registries
class Policies:
    """``assurance/policies.json`` (5.4): every section keyed id -> version -> body."""

    SECTIONS = ("classifications", "constructs", "controls", "domains", "endpoints", "lookups", "models",
                "outputs", "policies", "projections")

    def __init__(self, doc, raw=b""):
        self.doc = doc
        self.raw = raw
        self.version = doc.get("policies_version")
        for s in self.SECTIONS:
            setattr(self, s, doc.get(s, {}))

    def get(self, section, ident, version):
        return (getattr(self, section).get(ident) or {}).get(str(version))

    def policy(self, pol):
        return self.get("policies", pol.get("id"), pol.get("version")) if isinstance(pol, dict) else None

    def domain_digest(self, d):
        return sha256_obj(d["definition"])

    def construct_digest(self, c):
        return sha256_obj(c["definition"])

    def model_digest(self, m):
        return sha256_obj(m)


def load_json_bytes(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=core._pairs, parse_constant=core._no_const)


def policies_errors(pol, rep):
    """Self-consistency of a policies registry (HEAD; every profile): totality, closed forms."""
    d = pol.doc
    extra = sorted(set(d) - set(Policies.SECTIONS) - {"policies_version"})
    if extra or not isinstance(pol.version, int) or pol.version < 1:
        rep.add("INV-1:shape", f"policies.json: unknown sections {extra} or policies_version not >= 1")
    for s in Policies.SECTIONS:
        sec = d.get(s, {})
        if not isinstance(sec, dict) or (s != "outputs" and s != "lookups" and not all(
                isinstance(v, dict) and all(re.fullmatch(r"[1-9][0-9]*", k) for k in v) for v in sec.values())):
            rep.add("INV-1:shape", f"policies.json: section {s} is not id -> version -> body")
    for pid, vers in sorted(pol.policies.items()):
        for v, rows in sorted(vers.items()):
            if not isinstance(rows, list) or not rows or rows[-1] != {"level": "advisory", "when": {}}:
                rep.add("INV-23:not-total", f"policies.json: policy {pid}@{v} has no unconditional default "
                        f"advisory row (decision list not total)")
    for cid, vers in sorted(pol.classifications.items()):
        for v, c in sorted(vers.items()):
            rows = (c or {}).get("rules") if isinstance(c, dict) else None
            if not isinstance(rows, list) or not rows or rows[-1] != {"outcome": "error", "when": {}}:
                rep.add("INV-17:classification-not-total", f"policies.json: classification {cid}@{v} is not total "
                        f"(no default error row)")
    for pid, vers in sorted(pol.projections.items()):
        for v, body in sorted(vers.items()):
            if closure.PROJECTION_DEFS.get(pid, {}).get(v) != body:
                rep.add("INV-21:member-outside", f"policies.json: projection {pid}@{v} differs from the code's "
                        f"registered selection")
    for did, vers in sorted(pol.domains.items()):
        for v, dom in sorted(vers.items()):
            errs = definition_errors((dom or {}).get("definition"))
            if errs:
                rep.add("INV-27:unregistered", f"policies.json: domain {did}@{v}: {errs[0]}")


class Assumptions:
    def __init__(self, doc):
        self.doc = doc
        self.version = doc.get("assumptions_version")
        self.assumptions = doc.get("assumptions", {})
        self.required = doc.get("required", {})

    def required_at(self, triple, version):
        """The required set in force at ``version`` for (producer/path/kind), or None (no entry)."""
        sets = self.required.get(triple) or {}
        keys = [int(k) for k in sets if int(k) <= version]
        return sets[str(max(keys))] if keys else None

    def registered(self, aid):
        name, _, ver = aid.partition("@")
        return ver in (self.assumptions.get(name) or {})


def load_v2_context(root):
    """(policies|None, assumptions|None, errors) from the working tree's registries."""
    root = Path(root)
    pol = asm = None
    errs = []
    if (root / POLICIES).exists():
        raw = (root / POLICIES).read_bytes()
        try:
            pol = Policies(load_json_bytes(raw), raw)
        except (ValueError, UnicodeDecodeError) as e:
            errs.append(f"policies.json: not valid JSON ({e})")
    if (root / ASSUMPTIONS).exists():
        try:
            asm = Assumptions(load_json_bytes((root / ASSUMPTIONS).read_bytes()))
        except (ValueError, UnicodeDecodeError) as e:
            errs.append(f"assumptions.json: not valid JSON ({e})")
    return pol, asm, errs


def cutover(root):
    """The v2 cutover marker: the v2 schema is present (committed; the writer checks HEAD)."""
    return (Path(root) / SCHEMA_V2).exists()


def read_marker(root):
    p = Path(root) / MARKER
    if not p.exists():
        return None
    return p.read_bytes().decode("utf-8", "replace").strip()


def derive_origin(marker):
    """INV-18: the one origin derivation (writer, every mode): from the committed marker only."""
    return {"kind": "control", "control_id": marker} if marker else {"kind": "production", "control_id": None}


# ---------------------------------------------------------------- domains (INV-27)
def definition_errors(dfn):
    if not isinstance(dfn, dict):
        return ["definition is not an object"]
    if dfn.get("form") == "integer_ranges" and sorted(dfn) == ["form", "ranges"]:
        rs = dfn["ranges"]
        if not isinstance(rs, list) or not rs:
            return ["integer_ranges is empty"]
        prev = None
        for r in rs:
            if not (isinstance(r, list) and len(r) == 2 and all(isinstance(x, int) and not isinstance(x, bool)
                                                                for x in r) and r[0] <= r[1]):
                return ["a range is not [lo, hi] with lo <= hi"]
            if prev is not None and r[0] <= prev[1]:
                return ["ranges are not strictly ascending and disjoint"]
            prev = r
        return []
    if dfn.get("form") == "members" and sorted(dfn) == ["form", "members"]:
        ms = dfn["members"]
        if not isinstance(ms, list) or not ms:
            return ["members is empty"]
        if not all((isinstance(m, int) and not isinstance(m, bool)) or isinstance(m, str) for m in ms):
            return ["a member is not an integer or a string"]
        if not is_set(ms):
            return ["members are not a strictly ascending set"]
        return []
    return ["definition form is not integer_ranges or members"]


def def_size(dfn):
    if dfn["form"] == "integer_ranges":
        return sum(hi - lo + 1 for lo, hi in dfn["ranges"])
    return len(dfn["members"])


def def_member(dfn, case):
    if isinstance(case, bool):
        return False
    if dfn["form"] == "integer_ranges":
        return isinstance(case, int) and any(lo <= case <= hi for lo, hi in dfn["ranges"])
    return any(type(m) is type(case) and m == case for m in dfn["members"])


# ---------------------------------------------------------------- envelopes + classification (5.5)
ENVELOPE_KEYS = ["execution", "observed_at", "request", "response", "transport"]
REQUEST_KEYS = ["canonical", "endpoint", "lookup", "service", "wire"]
_RFC3339 = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def envelope_shape_errors(env):
    """(code, msg) list for one envelope's closed shape."""
    out = []
    if not isinstance(env, dict):
        return [("INV-17:envelope-member", "envelope is not an object")]
    for k in ENVELOPE_KEYS:
        if k not in env:
            out.append(("INV-29:request-absent" if k in ("request", "observed_at") else "INV-17:envelope-member",
                        f"required envelope member absent: {k}"))
    for k in sorted(set(env) - set(ENVELOPE_KEYS)):
        out.append(("INV-17:envelope-member", f"unknown envelope member {k!r} (bodies and header values are "
                    f"digests only)"))
    if out:
        return out
    ex = env["execution"]
    if not (isinstance(ex, dict) and sorted(ex) == ["commit", "origin", "path", "producer"]):
        out.append(("INV-17:envelope-member", "envelope execution header is not {producer, path, commit, origin}"))
    rq = env["request"]
    if not (isinstance(rq, dict) and sorted(rq) == REQUEST_KEYS):
        out.append(("INV-29:request-absent", "envelope request identity is not {service, lookup, endpoint, "
                    "canonical, wire}"))
    if not (isinstance(env["observed_at"], str) and _RFC3339.fullmatch(env["observed_at"])):
        out.append(("INV-17:envelope-member", "observed_at is not an RFC 3339 UTC timestamp (whole seconds)"))
    if env["transport"] not in TRANSPORTS:
        out.append(("INV-17:envelope-member", f"transport {env['transport']!r} is not registered"))
    resp = env["response"]
    if (env["transport"] == "completed") != (resp is not None):
        out.append(("INV-17:response-null", "`response` null iff transport not completed"))
    if resp is not None:
        if not (isinstance(resp, dict) and sorted(resp) == ["body_sha256", "headers", "status"]):
            out.append(("INV-17:envelope-member", "response is not {status, headers, body_sha256}"))
        elif not closure.is_sha256(resp["body_sha256"]) or not isinstance(resp["headers"], dict) or not all(
                v is None or closure.is_sha256(v) for v in resp["headers"].values()):
            out.append(("INV-17:envelope-member", "response body/header values must be sha256 digests"))
    return out


def classify(cls, env):
    """The registered classification (an ordered rule list, first match wins) over (transport, status, the
    registered header digests, body_sha256)."""
    resp = env.get("response") or {}
    for row in cls["rules"]:
        w = row["when"]
        if "transport" in w and env.get("transport") not in w["transport"]:
            continue
        if "status" in w and resp.get("status") not in w["status"]:
            continue
        if "status_range" in w and not (isinstance(resp.get("status"), int)
                                        and w["status_range"][0] <= resp["status"] <= w["status_range"][1]):
            continue
        if "headers" in w and any((resp.get("headers") or {}).get(h, "absent") != v for h, v in w["headers"].items()):
            continue
        if "body_sha256" in w and resp.get("body_sha256") not in w["body_sha256"]:
            continue
        return row["outcome"]
    return "error"


def read_envelope(root, h, extra=None):
    """(bytes, parsed) of a stored envelope; ``extra``: the writer's pending envelopes of this batch."""
    p = Path(root) / closure.EXT_DIR / h if isinstance(h, str) else None
    if extra and h in extra:
        b = extra[h]
    elif p is None or not p.is_file():
        return None, None
    else:
        b = p.read_bytes()
    try:
        return b, core.parse_line(b.rstrip(b"\n"))
    except ValueError:
        return b, "invalid"


def in_force_version(lookups_section, pp, service):
    vers = (lookups_section.get(pp) or {}).get(service) or {}
    return max((int(v) for v in vers), default=None)


def derive_request(rule, rec):
    d = rule["derive"]
    if d.get("form") == "subject_id":
        return rec["subject"]["id"]
    raise ValueError(f"unknown derive form {d.get('form')!r}")


def wire_of(rule, canonical):
    w = rule["wire"]
    return {"method": w["method"], "target": w["target"].replace("{canonical}", canonical)}


# ---------------------------------------------------------------- policy evaluation (5.4, INV-5/23)
def row_matches(when, inp):
    for k, v in when.items():
        if k in ("accepted_direct", "counts_inconclusive_positive"):
            if bool(inp[k]) != v:
                return False
        elif inp.get(k) not in v:
            return False
    return True


def own_level(rows, inp):
    for row in rows:
        if row_matches(row["when"], inp):
            return row["level"]
    return "advisory"


def policy_inputs(e, accepted_direct):
    counts = e.get("counts") or {}
    return {"record_kind": e.get("record_kind"), "evidence_kind": e.get("evidence_kind"), "class": e.get("class"),
            "verdict": e.get("verdict"), "divergence": e.get("divergence"),
            "accepted_direct": accepted_direct, "counts_inconclusive_positive": counts.get("inconclusive", 0) > 0,
            "provenance_source": sorted({p.get("source") for p in e.get("provenance") or [] if isinstance(p, dict)}),
            "origin_kind": (e.get("origin") or {}).get("kind")}


# ---------------------------------------------------------------- output patterns (5.4, INV-25, T16)
_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")


def match_output(pattern, path):
    """{placeholder: value} when ``path`` matches ``pattern`` exactly ('{name}' = one path segment), else None."""
    if not isinstance(path, str) or "\\" in path or path != path.strip():
        return None
    pp, xs = pattern.split("/"), path.split("/")
    if len(pp) != len(xs):
        return None
    got = {}
    for p, x in zip(pp, xs):
        if p.startswith("{") and p.endswith("}"):
            if not _SEGMENT.fullmatch(x) or x in (".", ".."):
                return None
            got[p[1:-1]] = x
        elif p != x:
            return None
    return got


def fill(template, vals):
    out = template
    for k, v in vals.items():
        out = out.replace("{" + k + "}", v)
    return out


def registered_output(pol, pp, path):
    """(output entry, placeholder values) of the (producer/path)'s registered output matching ``path``."""
    for o in (pol.outputs.get(pp) or []):
        m = match_output(o["pattern"], path)
        if m is not None:
            return o, m
    return None, None


# ---------------------------------------------------------------- the checker
class Checker:
    """Runs every per-record and ledger-level v2 check over a parsed ledger, in line order (links point
    backward, INV-24). ``reader`` is the closure reader (``closure.Reader``); under ``writer=True`` it builds
    missing pairs from git (the writer's derivation)."""

    def __init__(self, root, profile, reg, pol, asm, marker, reader, rep, env=None, all_ids=None):
        self.root = Path(root)
        self.profile = profile
        self.reg, self.pol, self.asm, self.marker = reg, pol, asm, marker
        self.reader, self.rep, self.env = reader, rep, env
        self.by_id, self.pos = {}, {}
        self.all_ids = all_ids or {}
        self.mig_of = {}            # v1 id -> migration record
        self.level, self.effset, self.unk = {}, {}, {}
        self.keys = {}
        self.origin = derive_origin(marker)
        self.cur = None
        self.extra_envelopes = {}
        self._missing = set()

    # -- reporting
    def add(self, code, msg):
        rid = (self.cur or {}).get("record_id")
        self.rep.add(code, f"{str(rid)[4:16] if rid else '-'}: {msg}")

    # -- effective attributes (INV-25)
    def eff(self, rec):
        if rec.get("record_kind") == "migration":
            v1 = self.by_id.get(rec.get("migrates")) or {}
            e = dict(v1)
            for k in ("evidence_kind", "scope", "severity", "repro", "origin", "provenance", "establishes",
                      "establishing", "guarantee", "external", "record_id"):
                if k in rec:
                    e[k] = rec[k]
            e["_v1"] = v1
            return e
        if rec.get("schema_version") == 1:
            m = self.mig_of.get(rec.get("record_id"))
            if m is None and (self.cur or {}).get("record_kind") == "migration" \
                    and self.cur.get("migrates") == rec.get("record_id"):
                m = self.cur
            e = dict(rec)
            if m is not None:
                e["origin"] = m.get("origin")
            return e
        return rec

    def origin_of(self, rec):
        return self.eff(rec).get("origin")

    def read(self, commit, path, pid, version=1):
        out = self.reader.read(commit, path, pid, version)
        if out[0] == "missing":
            k = (commit, path, pid, version)
            if k not in self._missing:
                self._missing.add(k)
                self.add("INV-21:missing-pair", f"closure missing a pair the rule read: {path}@{str(commit)[:12]} "
                         f"({pid})")
        return out

    # -- the entry point per record
    def record(self, i, rec):
        self.cur = rec
        rid = rec.get("record_id")
        self.reader.owner = rid
        if rec.get("schema_version") == 2:
            try:
                if rec.get("record_kind") == "migration":
                    self.check_migration_record(rec)
                self.check_v2(rec)
            except closure.MemberOutside as x:
                self.add("INV-21:member-outside", str(x))
        self.by_id[rid] = rec
        self.pos[rid] = i
        if rec.get("record_kind") == "migration" and isinstance(rec.get("migrates"), str):
            if rec["migrates"] in self.mig_of:
                self.add("INV-12:duplicate", f"v1 record {rec['migrates'][4:16]} has a second migration record")
            else:
                self.mig_of[rec["migrates"]] = rec
        self.cur = None

    # -- one v2 record
    def check_v2(self, rec):
        e = self.eff(rec)
        if rec.get("record_kind") == "migration" and not (e.get("_v1") or {}).get("record_id"):
            if (self.by_id.get(rec.get("migrates")) or {}).get("schema_version") == 1:
                self.add("INV-25:run-mismatch", "migration record's effective attributes do not resolve through "
                         "migrates")
            return                       # an unresolved migrates itself is reported by check_migration_record
        kind = rec.get("evidence_kind")
        mech = self.mechanism_of(e)
        kind_ok = True
        if mech is not None and kind in KINDS:
            row = RELATION.get(mech)
            if row is None:
                self.add("INV-22:relation-fixture", f"mechanism {mech!r} has no compatibility row")
            elif kind not in row["kinds"]:
                self.add("INV-2:kind-not-allowed", f"kind {kind} not allowed for mechanism {mech}")
                kind_ok = False
            elif rec.get("record_kind") != "migration" and e.get("verdict") not in row["verdicts"].get(kind, []):
                self.add("INV-22:verdict-not-allowed", f"verdict {e.get('verdict')!r} not allowed for kind {kind}")
        self.check_sets(rec)
        if kind_ok:                      # a kind outside its row has no scope table to check against
            self.check_scope(rec, e, kind)
        self.check_repro(rec, e)
        self.check_origin(rec, e)
        ext_ok = self.check_external(rec, e)
        accepted = self.check_establishing(rec, e, kind, ext_ok)
        self.check_establishes(rec)
        self.check_guarantee(rec, e, kind)
        self.check_severity(rec, e, accepted)
        self.unk[rec.get("record_id")] = self.unknowns(rec, e)

    def mechanism_of(self, e):
        if self.cur.get("record_kind") == "migration":
            pv = e.get("producer_version")
            st, proj, _ = self.read(pv, core.REGISTRY, "registry")
            if st != "ok":
                return None
            return ((proj.get("producers") or {}).get(e.get("producer")) or {}).get("mechanism")
        return (self.reg.producers.get(e.get("producer")) or {}).get("mechanism")

    def check_sets(self, rec):
        sc = rec.get("scope") if isinstance(rec.get("scope"), dict) else {}
        fields = [("provenance", rec.get("provenance")), ("establishes", rec.get("establishes")),
                  ("establishing", rec.get("establishing")), ("external", rec.get("external")),
                  ("scope.assumptions", sc.get("assumptions")), ("scope.constructs", sc.get("constructs")),
                  ("scope.external", sc.get("external"))]
        g = rec.get("guarantee")
        if isinstance(g, dict):
            fields.append(("guarantee.supported_by", g.get("supported_by")))
        vs = sc.get("versions") if isinstance(sc.get("versions"), dict) else {}
        fields.append(("scope.versions.dependencies", vs.get("dependencies")))
        for name, v in fields:
            if isinstance(v, list) and not is_set(v):
                self.add("INV-1:set-order", f"{name} is not a set (strictly ascending, no duplicates)")

    # -- scope (INV-3, INV-27, INV-14)
    def check_scope(self, rec, e, kind):
        sc = rec.get("scope")
        if not isinstance(sc, dict) or kind not in KINDS:
            return
        for m in sorted(set(sc) - set(SCOPE_TABLE)):
            self.add("INV-1:unknown-key", f"scope has unknown member {m!r}")
        for m in SCOPE_TABLE:
            if m not in sc:
                self.add("INV-3:scope-member-absent", f"required scope member absent: {m}")
                continue
            v = sc[m]
            cell = scope_cell(m, kind)
            if v == NA:
                if cell != _N:
                    self.add("INV-3:na-not-permitted", f"NOT_APPLICABLE not permitted for {m} on {kind}")
                continue
            if v == UNKNOWN:
                if m == "oracle_statement" and kind == "DIFFERENTIAL_TEST":
                    self.add("INV-3:oracle-statement", "oracle statement is never UNKNOWN on DIFFERENTIAL_TEST")
                continue
            if m in NESTED:
                if not isinstance(v, dict):
                    self.add("INV-3:not-value-or-unknown", f"scope.{m} is not a value or UNKNOWN")
                    continue
                for k in sorted(set(v) - set(NESTED[m])):
                    self.add("INV-1:unknown-key", f"scope.{m} has unknown member {k!r}")
                for k in NESTED[m]:
                    if k not in v:
                        self.add("INV-3:scope-member-absent", f"required scope member absent: {m}.{k}")
                    elif v[k] == NA:
                        self.add("INV-3:na-not-permitted", f"NOT_APPLICABLE not permitted for {m}.{k}")
                    elif isinstance(v[k], str) and v[k] != UNKNOWN and v[k] in PLACEHOLDERS:
                        self.add("INV-3:not-value-or-unknown", f"scope.{m}.{k} is not a value or UNKNOWN")
                    elif v[k] != UNKNOWN and not scope_value_ok(m, v[k], k):
                        self.add("INV-3:scope-value", f"scope.{m}.{k} is not a value of its shape")
            elif isinstance(v, str) and v in PLACEHOLDERS:
                self.add("INV-3:not-value-or-unknown", f"scope.{m} is not a value or UNKNOWN")
            elif isinstance(v, list) and UNKNOWN in v:
                pass
            elif not scope_value_ok(m, v):
                self.add("INV-3:scope-value", f"scope.{m} is not a value of its shape")
            if isinstance(v, list) and UNKNOWN in v:
                self.add("INV-3:unknown-in-set", f"scope.{m}: UNKNOWN inside a set-valued member")
        if isinstance(sc.get("versions"), dict) and isinstance(sc["versions"].get("dependencies"), list) \
                and UNKNOWN in sc["versions"]["dependencies"]:
            self.add("INV-3:unknown-in-set", "scope.versions.dependencies: UNKNOWN inside a set-valued member")
        os_ = sc.get("oracle_statement")
        if kind in ("DIFFERENTIAL_TEST", "STATISTICAL_ESTIMATE") and isinstance(e.get("oracle"), dict) \
                and os_ not in (UNKNOWN, NA) and os_ != oracle_statement(e["oracle"]):
            self.add("INV-3:oracle-statement", "oracle statement differs from the fixed text")
        self.check_identities(rec, e, sc, kind)
        self.check_assumptions(rec, e, sc, kind)
        smp = sc.get("sample")
        if kind == "STATISTICAL_ESTIMATE" and isinstance(smp, dict) and all(k in smp for k in NESTED["sample"]):
            n = smp["n"]
            bad = []
            if not (isinstance(n, int) and not isinstance(n, bool) and n > 0):
                bad.append("empty sample (n must be an integer > 0)")
            for k in ("rate", "bound", "level"):
                q = smp[k]
                if not is_rational(q):
                    bad.append(f"{k} is not a rational {{num, den}} with den > 0")
                elif k == "level" and not (0 < q["num"] < q["den"]):
                    bad.append("level outside (0, 1)")
                elif k != "level" and not (0 <= q["num"] <= q["den"]):
                    bad.append(f"{k} outside [0, 1]")
            for b in bad:
                self.add("INV-14:sample", b)

    def check_identities(self, rec, e, sc, kind):
        pol = self.pol
        pv = e.get("producer_version")
        cons = sc.get("constructs")
        cons_ids = []
        if isinstance(cons, list):
            for c in cons:
                if not is_ident(c):
                    self.add("INV-3:scope-value", "scope.constructs member is not {id, version, digest}")
                    continue
                reg_c = pol.get("constructs", c["id"], c["version"])
                if reg_c is None:
                    self.add("INV-27:unregistered", f"unregistered construct {c['id']}@{c['version']}")
                elif pol.construct_digest(reg_c) != c["digest"]:
                    self.add("INV-27:digest", f"construct digest differs for {c['id']}@{c['version']}")
                else:
                    cons_ids.append({"id": c["id"], "version": c["version"]})
        sp = sc.get("space")
        if isinstance(sp, dict) and all(k in sp for k in NESTED["space"]):
            d = sp["domain"]
            if d not in (UNKNOWN,) and not is_ident(d):
                self.add("INV-3:scope-value", "scope.space.domain is not {id, version, digest}")
            elif is_ident(d):
                dom = pol.get("domains", d["id"], d["version"])
                if dom is None or definition_errors(dom.get("definition")):
                    self.add("INV-27:unregistered", f"unregistered domain {d['id']}@{d['version']}")
                else:
                    if pol.domain_digest(dom) != d["digest"]:
                        self.add("INV-27:digest", "domain digest differs from the registered definition's")
                    if sp["size"] != def_size(dom["definition"]):
                        self.add("INV-27:size", "space size differs from the domain's")
                    if isinstance(sp["enumerated"], int) and isinstance(sp["size"], int) and sp["enumerated"] > sp["size"]:
                        self.add("INV-27:size", "space enumerated exceeds its size")
                    if cons == UNKNOWN or dom.get("construct") not in cons_ids:
                        self.add("INV-27:construct-not-in-scope", "domain construct not in scope.constructs")
        if cons == UNKNOWN and isinstance(sp, dict):
            self.add("INV-27:construct-not-in-scope", "scope.constructs UNKNOWN forces scope.space UNKNOWN")
        md = sc.get("model")
        if isinstance(md, dict):
            if not is_ident(md):
                self.add("INV-3:scope-value", "scope.model is not {id, version, digest}")
            else:
                m = pol.get("models", md["id"], md["version"])
                if m is None:
                    self.add("INV-27:unregistered", f"unregistered model {md['id']}@{md['version']}")
                else:
                    if pol.model_digest(m) != md["digest"]:
                        self.add("INV-27:digest", "model digest differs from the registered definition's")
                    for f in m.get("files", []):
                        st, _, ent = self.read(pv, f["path"], "digest")
                        if st == "missing":
                            self.add("INV-21:missing-pair", f"closure missing a pair the rule read: {f['path']}@{pv[:12]}")
                        elif st != "ok" or ent["blob_sha256"] != f["sha256"]:
                            self.add("INV-27:model-pin", f"model file pin differs from the closure: {f['path']}")
        smp = sc.get("sample")
        if isinstance(smp, dict) and "population" in smp:
            p = smp["population"]
            if not is_ident(p):
                self.add("INV-3:scope-value", "scope.sample.population is not {id, version, digest}")
            else:
                dom = pol.get("domains", p["id"], p["version"])
                if dom is None:
                    self.add("INV-27:unregistered", f"unregistered domain {p['id']}@{p['version']}")
                elif pol.domain_digest(dom) != p["digest"]:
                    self.add("INV-27:digest", "population digest differs from the registered definition's")
        sub = sc.get("subjects")
        for name, val in (("subjects", sub), ("inputs.set", (sc.get("inputs") or {}).get("set")
                                              if isinstance(sc.get("inputs"), dict) else None)):
            if isinstance(val, dict) and sorted(val) == ["count", "digest", "ref"]:
                pid = "manifest" if val["ref"].endswith("MANIFEST.json") else "listing"
                st, proj, ent = self.read(pv, val["ref"], pid)
                if st == "missing":
                    self.add("INV-21:missing-pair", f"closure missing a pair the rule read: {val['ref']}@{pv[:12]}")
                elif st != "ok":
                    self.add("INV-27:subjects-digest", f"{name} listing {val['ref']} absent at {pv[:12]}")
                else:
                    members = proj.get("programs") if pid == "manifest" else proj.get("members")
                    if ent["blob_sha256"] != val["digest"]:
                        self.add("INV-27:subjects-digest", f"{name} digest differs from the closure's original-byte digest")
                    if not isinstance(members, dict) or len(members) != val["count"]:
                        self.add("INV-27:subjects-digest", f"{name} count differs from its listing")
            elif isinstance(val, dict) and name == "subjects" and sorted(val) == ["path", "sha256"]:
                if not closure.is_sha256(val["sha256"]):
                    self.add("INV-3:scope-value", "scope.subjects sha256 is not a sha256")
            elif name == "subjects" and val not in (UNKNOWN,) and val is not None:
                self.add("INV-3:scope-value", "scope.subjects is not {ref, count, digest} or {path, sha256}")

    def check_assumptions(self, rec, e, sc, kind):
        a = sc.get("assumptions")
        if "assumptions" not in sc or a == NA:
            return
        rules = (rec.get("repro") or {}).get("rules") if isinstance(rec.get("repro"), dict) else None
        av = rules.get("assumptions_version") if isinstance(rules, dict) else None
        pv = e.get("producer_version")
        st, proj, _ = self.read(pv, ASSUMPTIONS, "assumptions")
        if st == "missing":
            self.add("INV-21:missing-pair", f"closure missing a pair the rule read: {ASSUMPTIONS}@{str(pv)[:12]}")
            return
        want = NONE if st == "absent" else (proj or {}).get("assumptions_version")
        if av != want:
            self.add("INV-16:version-differs", f"governing assumptions version {av!r} differs from the closure's "
                     f"{want!r} at {str(pv)[:12]}")
            return
        if av == NONE:
            if a != UNKNOWN:
                self.add("INV-16:version-differs", "under assumptions_version NONE the only legal value is UNKNOWN")
            return
        if self.asm is None:
            self.add("INV-16:not-registered", "no assumptions registry at HEAD")
            return
        if isinstance(a, list):
            for x in a:
                if not (isinstance(x, str) and self.asm.registered(x)):
                    self.add("INV-16:unregistered-assumption", f"assumption {x!r} is not registered")
        if a == UNKNOWN and kind != "UNKNOWN":
            self.add("INV-16:unknown-on-resolved", "unknown assumptions on a resolved evidence record")
            return
        req = self.asm.required_at(f"{e.get('producer')}/{e.get('path')}/{kind}", av)
        if req is None:
            if not (kind == "UNKNOWN" and a == UNKNOWN):
                self.add("INV-16:not-registered", f"assumption set not registered for the triple "
                         f"{e.get('producer')}/{e.get('path')}/{kind} at version {av}")
            return
        if isinstance(a, list):
            for x in req:
                if x not in a:
                    self.add("INV-16:required-missing", f"required assumption missing: {x}")

    # -- repro (INV-11)
    def check_repro(self, rec, e):
        rp = rec.get("repro")
        if not isinstance(rp, dict):
            return
        for m in REPRO_MEMBERS:
            if m not in rp:
                self.add("INV-11:not-pinned", f"repro member absent: {m}")
        for m in sorted(set(rp) - set(REPRO_MEMBERS)):
            self.add("INV-1:unknown-key", f"repro has unknown member {m!r}")
        bad = []
        src = rp.get("source")
        if src != UNKNOWN and not (isinstance(src, dict) and sorted(src) == ["commit", "digest"]
                                   and (closure.is_commit(src["commit"]) or src["commit"] is None)
                                   and closure.is_sha256(src["digest"])):
            bad.append("source")
        for m in ("dependencies", "configuration"):
            if m in rp and rp[m] != UNKNOWN and not closure.is_sha256(rp[m]):
                bad.append(m)
        if "analyser" in rp and rp["analyser"] != UNKNOWN and not closure.is_commit(rp["analyser"]):
            bad.append("analyser")
        ru = rp.get("rules")
        if "rules" in rp and not (isinstance(ru, dict) and sorted(ru) == ["assumptions_version", "registry_version"]
                                  and isinstance(ru["registry_version"], int)
                                  and (ru["assumptions_version"] == NONE or isinstance(ru["assumptions_version"], int))):
            bad.append("rules")
        po = rp.get("policy")
        if "policy" in rp and not (isinstance(po, dict) and sorted(po) == ["id", "version"]
                                   and isinstance(po["version"], int)):
            bad.append("policy")
        ex = rp.get("external")
        if "external" in rp and not (isinstance(ex, list) and all(isinstance(x, str) and x.startswith("ext-") for x in ex)):
            bad.append("external")
        for b in bad:
            self.add("INV-11:not-pinned", f"key member not pinned: repro.{b}")
        if bad:
            return
        pv = e.get("producer_version")
        if rp.get("analyser") not in (UNKNOWN, pv):
            self.add("INV-11:not-pinned", "repro.analyser is not the producer_version")
        if isinstance(rec.get("severity"), dict) and po != rec["severity"].get("policy"):
            self.add("INV-11:not-pinned", "repro.policy differs from the severity's policy")
        if isinstance(rec.get("external"), list) and ex != sorted(x.get("id") for x in rec["external"] if isinstance(x, dict)):
            self.add("INV-19:payload", "repro.external differs from the record's external entry ids")
        if isinstance(ru, dict):
            st, proj, _ = self.read(pv, core.REGISTRY, "registry")
            if st == "missing":
                self.add("INV-21:missing-pair", f"closure missing a pair the rule read: {core.REGISTRY}@{pv[:12]}")
            elif st == "ok" and proj.get("registry_version") != ru["registry_version"]:
                self.add("INV-11:not-pinned", "repro.rules.registry_version differs from the registry at its commit")
        if UNKNOWN not in json.dumps(rp):
            key = core.canonical(rp)
            res = core.canonical([e.get("verdict"), e.get("divergence"), e.get("counts")])
            if key in self.keys and self.keys[key][0] != res:
                self.add("INV-11:nondeterministic", f"nondeterministic result under one key (vs "
                         f"{self.keys[key][1][4:16]})")
            self.keys.setdefault(key, (res, rec.get("record_id")))

    # -- origin (INV-18, INV-10)
    def check_origin(self, rec, e):
        o = rec.get("origin")
        if not (isinstance(o, dict) and sorted(o) == ["control_id", "kind"] and o["kind"] in ("production", "control")
                and ((o["kind"] == "production") == (o["control_id"] is None))):
            self.add("INV-1:shape", "origin is not {kind, control_id} (control_id null iff production)")
            return
        if o["kind"] == "production" and self.marker:
            self.add("INV-18:production-in-control", "production record in a control repository")
        elif o["kind"] == "control" and not self.marker:
            self.add("INV-18:control-outside", "control record outside a control repository")
        elif o["kind"] == "control" and o["control_id"] != self.marker:
            self.add("INV-18:control-id-mismatch", "control id mismatch (record vs marker)")
        if o["kind"] == "control" and self.marker and o["control_id"] == self.marker:
            cid, _, ver = self.marker.partition("@")
            case = self.pol.get("controls", cid, ver)
            subs = (rec.get("scope") or {}).get("subjects") if isinstance(rec.get("scope"), dict) else None
            if case is not None and subs not in case.get("subjects", []):
                self.add("INV-10:outside-case", "control scope outside its registered case")

    def same_origin(self, a, b):
        return self.origin_of(a) == self.origin_of(b)

    # -- external entries (INV-7, 17, 25, 29)
    def check_external(self, rec, e):
        """Validate every entry of the record's own external field; returns {id: outcome} of the valid ones."""
        ents = rec.get("external")
        ok = {}
        if not isinstance(ents, list):
            return ok
        pv = e.get("producer_version")
        pp = f"{e.get('producer')}/{e.get('path')}"
        lookups = None
        if ents:
            st, proj, _ = self.read(pv, POLICIES, "lookups")
            if st == "missing":
                self.add("INV-21:missing-pair", f"closure missing a pair the rule read: {POLICIES}@{pv[:12]}")
            lookups = (proj or {}).get("lookups", {}) if st == "ok" else {}
        keys = ["classification", "envelope_ref", "envelope_sha256", "id", "lookup", "observed_at", "outcome",
                "request", "service"]
        for x in ents:
            if not (isinstance(x, dict) and sorted(x) == keys):
                self.add("INV-1:shape", "external entry is not the closed entry object")
                continue
            n_entry = len(self.rep.items)
            if x["id"] != ext_id(x):
                self.add("INV-24:id-recompute", "external entry id does not recompute")
            if x["envelope_ref"] != f"{closure.EXT_DIR}/{x['envelope_sha256']}":
                self.add("INV-17:envelope-member", "envelope_ref is not the content-addressed path of envelope_sha256")
            raw, env = read_envelope(self.root, x["envelope_sha256"], self.extra_envelopes)
            if raw is None:
                self.add("INV-7:envelope-missing", f"stored envelope {str(x['envelope_sha256'])[:16]} is missing")
                continue
            if closure.sha256(raw) != x["envelope_sha256"]:
                self.add("INV-17:envelope-hash", "envelope hash mismatch")
                continue
            shape = envelope_shape_errors(env)
            if shape:
                for c, m in shape:
                    self.add(c, m)
                continue
            cls_ref = x["classification"]
            cls = self.pol.get("classifications", (cls_ref or {}).get("id"), (cls_ref or {}).get("version")) \
                if isinstance(cls_ref, dict) else None
            if cls is None:
                self.add("INV-17:unregistered-classification", "classification not registered")
                continue
            hdrs = (env["response"] or {}).get("headers") or {}
            if env["response"] is not None and any(h not in hdrs for h in cls.get("headers", [])):
                self.add("INV-17:header-absent", "registered header absent (stored as null when not received)")
                continue
            if x["outcome"] != classify(cls, env):
                self.add("INV-17:outcome-differs", "outcome differs from the registered classification of the envelope")
            want_hdr = {"commit": pv, "origin": self.origin_of(rec), "path": e.get("path"),
                        "producer": e.get("producer")}
            if env["execution"] != want_hdr:
                self.add("INV-25:execution-header", "envelope execution header differs from its run record")
            rq = env["request"]
            if rq["service"] != x["service"]:
                self.add("INV-29:service-differs", "envelope service differs from the entry's service")
            inforce = in_force_version(lookups or {}, pp, x["service"])
            if inforce is None:
                self.add("INV-29:no-lookup-rule", f"no lookup rule registered for {pp} {x['service']} at its commit")
                continue
            if (x["lookup"] or {}).get("version") != inforce or (rq["lookup"] or {}).get("version") != inforce:
                self.add("INV-29:version-not-in-force", "lookup rule version not in force at the record's commit")
                continue
            rule = lookups[pp][x["service"]][str(inforce)]
            if rq["canonical"] != x["request"]:
                self.add("INV-29:request-differs", "envelope request differs from the entry's request")
            try:
                derived = derive_request(rule, e)
            except (ValueError, KeyError, TypeError):
                derived = None
            if x["request"] != derived:
                self.add("INV-7:request-not-derived", "external request differs from the registered lookup rule's")
            if rq["wire"] != wire_of(rule, rq["canonical"]):
                self.add("INV-29:wire-differs", "envelope wire request differs from the lookup rule's")
            if rq["endpoint"] not in rule.get("endpoints", []):
                self.add("INV-29:endpoint-not-listed", "envelope endpoint not listed by the lookup rule")
            if x["observed_at"] != env["observed_at"]:
                self.add("INV-29:time-differs", "entry time differs from the envelope's")
            if x["classification"] != rule.get("classification"):
                self.add("INV-29:classification-not-rule", "classification is not the lookup rule's")
            if len(self.rep.items) == n_entry:
                ok[x["id"]] = x["outcome"]       # only a fully valid entry can be cited (never silently)
        ids = sorted(x.get("id") for x in ents if isinstance(x, dict))
        se = (rec.get("scope") or {}).get("external") if isinstance(rec.get("scope"), dict) else None
        if isinstance(se, list):
            for i in se:
                if i not in ids:
                    self.add("INV-19:unresolved", f"unresolved link scope.external {str(i)[:20]}")
            for i in ids:
                if i not in se:
                    self.add("INV-19:payload", f"external entry {i[:20]} not listed in scope.external")
        return ok

    # -- link resolution (INV-19, INV-24)
    def resolve(self, field, ref, allow_self=False, allow_migrated=False):
        """The target record of a record-id link, or None (reported)."""
        if ref == SELF:
            if allow_self:
                return self.cur
            self.add("INV-24:self-misplaced", f"`self` not allowed in {field}")
            return None
        if ref == MIGRATED:
            if allow_migrated and self.cur.get("record_kind") == "migration":
                v1 = self.eff(self.cur).get("_v1")
                if not (v1 or {}).get("record_id"):
                    self.add("INV-25:run-mismatch", f"`migrated` run record does not resolve ({field})")
                    return None
                return v1
            self.add("INV-25:run-mismatch", f"`migrated` names a run only on a migration record ({field})")
            return None
        if ref == UNKNOWN:
            self.add("INV-25:produced-by-unknown", f"provenance UNKNOWN on {field}")
            return None
        if not isinstance(ref, str):
            self.add("INV-25:run-mismatch" if field.endswith("produced_by") else "INV-19:unresolved",
                     f"{field} is not a run link" if field.endswith("produced_by") else f"unresolved link {field}")
            return None
        if ref in self.by_id:
            return self.by_id[ref]
        if ref in self.all_ids and self.all_ids[ref] > self.pos.get(self.cur.get("record_id"), len(self.pos)):
            self.add("INV-24:forward-link", f"forward link {field} {ref[4:16]}")
        else:
            self.add("INV-19:unresolved", f"unresolved link {field} {ref[4:16] if ref.startswith('ev') else ref[:16]}")
        return None

    def check_establishes(self, rec):
        for ref in rec.get("establishes") or []:
            t = self.resolve("establishes", ref)
            if t is None:
                continue
            if not self.same_origin(t, rec):
                self.add("INV-10:cross-origin", "establishes a record of another origin")
            tp = [p for p in (t.get("provenance") or []) if isinstance(p, dict) and p.get("source") == "model"]
            mine = rec.get("provenance") or []
            if any(p not in mine for p in tp):
                self.add("INV-6:established-provenance-dropped", "provenance of the established proposal not kept")

    # -- establishing (INV-6 (a), INV-19, INV-25)
    def check_establishing(self, rec, e, kind, ext_ok):
        """Validate every stored direct entry; returns True when at least one is accepted (all valid entries
        are accepted entries: an invalid or unaccepted one is RED, never dropped)."""
        ents = rec.get("establishing")
        if not isinstance(ents, list):
            return False
        accepted = False
        for x in ents:
            if not isinstance(x, dict):
                self.add("INV-1:shape", "establishing entry is not an object")
                continue
            form = x.get("form")
            if form == "aggregated":
                self.add("INV-6:form-not-storable", "establishing form not storable: aggregated")
                continue
            if form not in FORMS:
                self.add("INV-19:form-not-accepted", f"unknown establishing form {form!r}")
                continue
            if sorted(set(x) - {"form", "ref", "produced_by"}):
                self.add("INV-1:unknown-key", "establishing entry has unknown members")
            if "produced_by" not in x:
                self.add("INV-25:produced-by-missing", "missing required field produced_by")
                continue
            if kind not in ACCEPTED_FOR[form]:
                self.add("INV-19:form-not-accepted", f"establishing form {form} not accepted for the kind {kind}")
                continue
            n0 = len(self.rep.items)
            if form == "external":
                if self.entry_external(rec, e, x, ext_ok) is False:
                    continue                 # the cited entry failed its own validation: reported there
            else:
                run = self.resolve("establishing.produced_by", x["produced_by"], allow_self=True, allow_migrated=True)
                if run is None:
                    continue
                self.run_provenance(rec, e, x, run, form)
                getattr(self, "entry_" + form)(rec, e, x, run)
            if len(self.rep.items) == n0:
                accepted = True
        return accepted

    def run_provenance(self, rec, e, x, run, form):
        """INV-25 (i)-(ii): origin, producer, path, execution commit (artifact bytes: per form)."""
        er = self.eff(run) if run is not self.cur else e
        if run is not self.cur and self.origin_of(run) != self.origin_of(rec):
            self.add("INV-25:cross-origin", "run record of another origin")
            return
        if er.get("producer") != e.get("producer") or er.get("path") != e.get("path"):
            self.add("INV-25:run-mismatch", "run record of another producer or path")
            return
        ref = x.get("ref") if isinstance(x.get("ref"), dict) else {}
        commit = (ref.get("result") or {}).get("commit") if form == "reproducer" else (
            e.get("producer_version") if form == "complete_path" else ref.get("commit"))
        if er.get("producer_version") != commit:
            self.add("INV-25:run-mismatch", "run record's commit differs from the entry's")

    def artifact_binding(self, rec, e, run, art):
        """INV-25 (iii) for the artifact forms: registered output, the run's raw_ref, artifact_sha256 =
        blob_sha256. Returns (projection, output, placeholders) or None."""
        er = self.eff(run) if run is not self.cur else e
        pp = f"{e.get('producer')}/{e.get('path')}"
        path, commit = art.get("artifact"), art.get("commit")
        out, vals = registered_output(self.pol, pp, path)
        if out is None:
            self.add("INV-25:not-registered-output", "establishing artifact is not a registered output of "
                     f"(producer, path): {path!r}")
            return None
        if (er.get("raw_ref") or {}).get("artifact") != path:
            self.add("INV-25:run-mismatch", "run record's artifact differs from the entry's")
            return None
        st, proj, ent = self.read(commit, path, out["projection"]["id"], out["projection"]["version"])
        if st == "missing":
            self.add("INV-21:missing-pair", f"closure missing a pair the rule read: {path}@{str(commit)[:12]}")
            return None
        if st != "ok":
            self.add("INV-19:payload", f"artifact {path} absent at {str(commit)[:12]}")
            return None
        if art.get("artifact_sha256") != ent["blob_sha256"]:
            self.add("INV-25:artifact-digest", "artifact digest differs from the closure's original-byte digest")
        return proj, out, vals

    def entry_reproducer(self, rec, e, x, run):
        ref = x.get("ref")
        if not (isinstance(ref, dict) and sorted(ref) == ["command", "input", "result"]
                and isinstance(ref["input"], dict) and sorted(ref["input"]) == ["path", "sha256"]
                and isinstance(ref["result"], dict)
                and sorted(ref["result"]) == ["artifact", "artifact_sha256", "commit", "status"]
                and isinstance(ref["command"], str) and ref["command"]):
            self.add("INV-19:payload", "reproducer ref is not {input: {path, sha256}, command, result}")
            return
        b = self.artifact_binding(rec, e, run, ref["result"])
        if b is None:
            return
        proj, out, vals = b
        commit = ref["result"]["commit"]
        key = ref["input"]["path"]
        stem = key.rsplit(".", 1)[0] if "." in key else key
        if out["projection"]["id"] == "baseline":
            row = (proj.get("programs") or {}).get(stem)
            status = (row or {}).get(e.get("path"))
        else:
            hits = [r for r in proj.get("results", []) if isinstance(r, dict) and r.get("subject") == stem]
            status = hits[0].get("status") if len(hits) == 1 else None
        if status != ref["result"]["status"] or status not in FAILURE_STATUSES:
            self.add("INV-19:payload", "reproducer result not a recorded failure")
        listing = fill(out.get("listing", ""), vals)
        lpid = "manifest" if listing.endswith("MANIFEST.json") else "listing"
        st, man, _ = self.read(commit, listing, lpid)
        if st == "missing":
            self.add("INV-21:missing-pair", f"closure missing a pair the rule read: {listing}@{commit[:12]}")
            return
        members = (man.get("programs" if lpid == "manifest" else "members") or {}) if st == "ok" else {}
        if members.get(key) != ref["input"]["sha256"]:
            self.add("INV-19:payload", "reproducer input pin mismatch (not the listing's entry)")
            return
        pin = (e.get("subject") or {}).get("content_sha256")
        if pin is not None and pin != ref["input"]["sha256"]:
            self.add("INV-19:payload", "reproducer input pin mismatch (not the subject's content pin)")

    def entry_complete_path(self, rec, e, x, run):
        ref = x.get("ref")
        steps = ref.get("steps") if isinstance(ref, dict) and sorted(ref) == ["steps"] else None
        if not isinstance(steps, list) or not steps:
            self.add("INV-19:payload", "complete_path ref is not {steps: [...]} (non-empty)")
            return
        subs = (rec.get("scope") or {}).get("subjects")
        members = None
        if isinstance(subs, dict) and sorted(subs) == ["count", "digest", "ref"]:
            lpid = "manifest" if subs["ref"].endswith("MANIFEST.json") else "listing"
            st, proj, _ = self.read(e.get("producer_version"), subs["ref"], lpid)
            members = (proj.get("programs" if lpid == "manifest" else "members") or {}) if st == "ok" else {}
        for s in steps:
            loc = s.get("location") if isinstance(s, dict) else None
            if not (isinstance(s, dict) and sorted(s) == ["location", "resolved"] and isinstance(loc, dict)
                    and sorted(loc) == ["path", "sha256", "span"]):
                self.add("INV-19:payload", "complete_path step is not {location: {path, sha256, span}, resolved}")
                return
            if s["resolved"] is not True:
                self.add("INV-19:payload", "establishing entry fails validation: incomplete path")
                return
            if members is not None:
                ok = members.get(loc["path"]) == loc["sha256"]
            else:
                ok = isinstance(subs, dict) and subs.get("path") == loc["path"] and subs.get("sha256") == loc["sha256"]
            if not ok:
                self.add("INV-19:payload", "complete_path step location not a pinned member of scope.subjects")
                return

    def entry_counterexample(self, rec, e, x, run):
        ref = x.get("ref")
        if not (isinstance(ref, dict) and sorted(ref) == ["artifact", "artifact_sha256", "commit", "theorem"]):
            self.add("INV-19:payload", "counterexample ref is not {artifact, commit, artifact_sha256, theorem}")
            return
        b = self.artifact_binding(rec, e, run, ref)
        if b is None:
            return
        proj = b[0]
        if not any(isinstance(r, dict) and r.get("theorem") == ref["theorem"] and r.get("result") == "counterexample"
                   for r in proj.get("results", [])):
            self.add("INV-19:payload", "counterexample not recorded for the theorem in its artifact")
        theorems = set()
        for c in (rec.get("scope") or {}).get("constructs") or []:
            if is_ident(c):
                theorems |= set(((self.pol.get("constructs", c["id"], c["version"]) or {}).get("definition") or {})
                                .get("theorems", []))
        if ref["theorem"] not in theorems:
            self.add("INV-19:payload", "counterexample theorem not in a scope.constructs member's definition")

    def entry_failed_case(self, rec, e, x, run):
        ref = x.get("ref")
        if not (isinstance(ref, dict) and sorted(ref) == ["artifact", "artifact_sha256", "case", "commit"]):
            self.add("INV-19:payload", "failed_case ref is not {case, artifact, commit, artifact_sha256}")
            return
        b = self.artifact_binding(rec, e, run, ref)
        if b is None:
            return
        proj = b[0]
        if not any(isinstance(r, dict) and r.get("case") == ref["case"] and r.get("status") in FAILURE_STATUSES
                   for r in proj.get("results", [])):
            self.add("INV-19:payload", "failed case not recorded with a failure status in its artifact")
        sp = (rec.get("scope") or {}).get("space")
        d = sp.get("domain") if isinstance(sp, dict) else None
        dom = self.pol.get("domains", d["id"], d["version"]) if is_ident(d) else None
        if dom is None or not def_member(dom["definition"], ref["case"]):
            self.add("INV-19:failed-case-domain", "failed case not a member of the record's domain")

    def entry_external(self, rec, e, x, ext_ok):
        if x["produced_by"] != SELF:
            self.add("INV-25:produced-by-unknown" if x["produced_by"] == UNKNOWN else "INV-25:run-mismatch",
                     "`produced_by` not a run link (external takes self only)")
            return
        ref = x.get("ref")
        se = (rec.get("scope") or {}).get("external")
        ids = [y.get("id") for y in rec.get("external") or [] if isinstance(y, dict)]
        if not isinstance(ref, str) or not isinstance(se, list) or ref not in se or ref not in ids:
            self.add("INV-19:unresolved", "unresolved link establishing.external")
            return
        if ref not in ext_ok:
            return False                 # the entry itself failed validation (reported there)
        if ext_ok[ref] != "confirmed_absence":
            self.add("INV-7:only-absence-supports-red", "only confirmed_absence may support RED")

    # -- the guarantee (INV-4)
    def model_of(self, rec):
        """(model, ok): ``model_of`` of INV-4, and whether it is a VALIDATED, registered, complete identity. ``ok``
        is False unless every operand passed the closed scope-value validator (5.2) and, for FORMAL_PROOF, the
        model is registered with its digest; the guarantee relation never compares an unvalidated operand."""
        sc = rec.get("scope") if isinstance(rec.get("scope"), dict) else {}
        kind = rec.get("evidence_kind")
        if kind == "FORMAL_PROOF":
            m = sc.get("model")
            ok = scope_valid(sc, "model")
            if ok:
                reg = self.pol.get("models", m["id"], m["version"])
                ok = reg is not None and self.pol.model_digest(reg) == m["digest"]
            return m, ok
        if kind == "EXHAUSTIVE_FINITE_CHECK":
            ver = sc.get("versions")
            sb = ver.get("subject_build") if isinstance(ver, dict) else UNKNOWN
            m = {"space": sc.get("space"), "subject_build": sb}
            ok = (scope_valid(sc, "space") and isinstance(ver, dict) and sb not in (UNKNOWN, NA)
                  and scope_value_ok("versions", sb, "subject_build")
                  and m["space"]["enumerated"] == m["space"]["size"])
            if ok:
                d = m["space"]["domain"]
                dom = self.pol.get("domains", d["id"], d["version"])
                ok = dom is not None and self.pol.domain_digest(dom) == d["digest"]
            return m, ok
        return None, False

    def _guarantee_relation(self, s, rec, e, kind, g, is_carrier):
        """``establishes_guarantee(s, g)`` (INV-4): the ONE relation, applied to the carrier and to each
        supporter separately."""
        who = "the carrier" if is_carrier else "a supporter"
        if s.get("producer") != e.get("producer") or s.get("path") != e.get("path") or s.get("evidence_kind") != kind:
            self.add("INV-4:supporter-mismatch", f"{who} is not of the same producer, path and kind")
            return
        if not is_carrier and not self.same_origin(s, rec):
            self.add("INV-10:cross-origin", "guarantee cites a record of another origin")
            return
        if s.get("verdict") != "match":
            self.add("INV-4:supporter-not-match", f"{who} is not match")
            return
        if s.get("claim") != g["property"]:
            self.add("INV-4:supporter-property", f"{who} does not establish the guarantee's property")
        m, ok = self.model_of(s)
        if m != g["model"]:
            self.add("INV-4:model-differs", f"guarantee model differs from {who}'s model")
        elif not ok or UNKNOWN in json.dumps(m):
            self.add("INV-4:model-incomplete", f"{who}'s model is not a validated, registered, complete identity")
        ss = s.get("scope") if isinstance(s.get("scope"), dict) else {}
        if guarantee_scope_digest(ss) != g["scope_digest"]:
            self.add("INV-4:guarantee-scope-digest", f"guarantee scope digest differs from {who}'s")
        if ss.get("assumptions") == UNKNOWN:
            self.add("INV-4:unknown-assumptions", f"guarantee under unknown assumptions ({who})")
        elif ss.get("assumptions") != g["assumptions"]:
            self.add("INV-4:assumptions-differ", f"{who}'s assumptions differ from the guarantee's")

    def check_guarantee(self, rec, e, kind):
        if "guarantee" not in rec:
            return
        g = rec["guarantee"]
        if g is None:
            return
        keys = ["assumptions", "model", "property", "scope_digest", "supported_by"]
        if not (isinstance(g, dict) and sorted(g) == keys):
            self.add("INV-4:guarantee-shape", "guarantee is not null or {property, model, scope_digest, assumptions, "
                     "supported_by}")
            return
        if rec.get("record_kind") == "migration" or kind not in ("FORMAL_PROOF", "EXHAUSTIVE_FINITE_CHECK") \
                or e.get("verdict") != "match":
            self.add("INV-4:guarantee-kind", "guarantee on a non-proof kind (or a verdict other than match)")
            return
        claims = ((self.reg.producers.get(e.get("producer")) or {}).get("paths", {}).get(e.get("path")) or {}).get("claims", [])
        if g["property"] not in claims:
            self.add("INV-4:property-not-registered", "guarantee property not a registered claim of the path")
        sup = g["supported_by"]
        if not isinstance(sup, list) or not sup:
            self.add("INV-4:support-empty", "guarantee support empty")
        # the carrier, unconditionally (whether or not ``self`` is listed), then every supporter separately
        self._guarantee_relation(rec, rec, e, kind, g, True)
        for ref in sup if isinstance(sup, list) else []:
            if ref == SELF:
                continue                      # the carrier: already checked above
            s = self.resolve("supported_by", ref, allow_self=True)
            if s is None:
                continue
            self._guarantee_relation(s, rec, e, kind, g, s is self.cur)

    # -- severity (INV-5, INV-6, INV-15, INV-23)
    def children(self, e):
        """The records a summary counts, resolved (a migrated summary's v1 findings through ``migrates``)."""
        out = []
        if e.get("record_kind") != "summary":
            return out
        for fid in e.get("findings") or []:
            c = self.mig_of.get(fid) if self.cur.get("record_kind") == "migration" else self.by_id.get(fid)
            if c is not None:
                out.append(c)
        return out

    def check_severity(self, rec, e, accepted):
        sev = rec.get("severity")
        rid = rec.get("record_id")
        if not (isinstance(sev, dict) and sorted(sev) == ["level", "policy"] and sev["level"] in LEVELS
                and isinstance(sev["policy"], dict)):
            self.add("INV-5:severity-shape", "severity is not {level, policy: {id, version}}")
            return
        rows = self.pol.policy(sev["policy"])
        if rows is None:
            self.add("INV-5:unregistered-policy", f"unregistered policy {sev['policy']}")
            return
        own = own_level(rows, policy_inputs(e, accepted))
        kids = self.children(e)
        agg = level_max(own, *[self.level.get(c.get("record_id"), "advisory") for c in kids])
        for c in kids:
            if not self.same_origin(c, rec):
                self.add("INV-10:cross-origin", "summary counts a record of another origin")
        if e.get("class") == "advisory" and sev["level"] == "RED":
            self.add("INV-5:advisory-red", "advisory record RED")
        if sev["level"] != agg:
            mig = rec.get("record_kind") == "migration"
            self.add("INV-12:migration-differs" if mig else "INV-5:severity-differs",
                     ("migration value differs from rule M12: " if mig else "") + f"severity differs from policy recomputation (stored "
                     f"{sev['level']}, computed {agg})")
        eff_set = accepted or any(self.level.get(c.get("record_id")) == "RED" and self.effset.get(c.get("record_id"))
                                  and self.same_origin(c, rec) for c in kids)
        if sev["level"] == "RED" and not eff_set:
            self.add("INV-6:red-without-established", "RED without an established result (effective set empty)")
        self.level[rid] = agg
        self.effset[rid] = bool(eff_set)

    # -- unknowns (5.2, derived)
    def unknowns(self, rec, e):
        out = set()
        sc = rec.get("scope") if isinstance(rec.get("scope"), dict) else {}
        for m, v in sc.items():
            if v == UNKNOWN:
                out.add(f"scope.{m}")
            elif isinstance(v, dict) and m in NESTED:
                for k, w in v.items():
                    if w == UNKNOWN:
                        out.add(f"scope.{m}.{k}")
        rp = rec.get("repro") if isinstance(rec.get("repro"), dict) else {}
        for m, v in rp.items():
            if v == UNKNOWN:
                out.add(f"repro.{m}")
        for x in rec.get("external") or []:
            if isinstance(x, dict) and x.get("outcome") not in ("confirmed_absence", "confirmed_presence"):
                out.add(f"lookup {x.get('service')} {x.get('request')}: {x.get('outcome')}")
        for c in self.children(e):
            out |= self.unk.get(c.get("record_id"), set())
        return out

    # -- migration records (INV-12, INV-20)
    def check_migration_record(self, rec):
        if rec.get("migrates") == SELF:
            self.add("INV-24:self-misplaced", "`self` not allowed in migrates")
            return
        v1 = self.by_id.get(rec.get("migrates"))
        if v1 is None or v1.get("schema_version") != 1:
            if rec.get("migrates") in self.all_ids and v1 is None:
                self.add("INV-24:forward-link", "forward link migrates")
            else:
                self.add("INV-19:unresolved", "unresolved `migrates`")
            return
        op = rec.get("operation")
        if not (isinstance(op, dict) and sorted(op) == ["commit", "rule"] and op["rule"] == "migration/1"
                and closure.is_commit(op["commit"])):
            self.add("INV-12:migration-differs", "operation is not {rule: migration/1, commit}")
        try:
            want = migrate_v1(self, v1)
        except closure.MemberOutside as x:
            self.add("INV-21:member-outside", str(x))
            return
        for field, rule in MIGRATION_FIELDS:
            if field == "severity" or field in want["_unverifiable"]:
                continue
            got = rec.get(field)
            if field == "scope" and isinstance(got, dict) and isinstance(want["scope"], dict):
                for m in sorted(set(got) | set(want["scope"])):
                    if got.get(m) != want["scope"].get(m):
                        self.add("INV-12:migration-differs", f"migration value differs from rule "
                                 f"{SCOPE_RULE.get(m, 'M2')} (scope.{m})")
                continue
            if field == "repro" and isinstance(got, dict):
                for m in sorted(set(got) | set(want["repro"])):
                    if got.get(m) != want["repro"].get(m):
                        self.add("INV-12:migration-differs", f"migration value differs from rule "
                                 f"{REPRO_RULE.get(m, 'M8')} (repro.{m})")
                continue
            if got != want[field]:
                self.add("INV-12:migration-differs", f"migration value differs from rule {rule} ({field})")

    # -- the ledger-level checks (after every record)
    def finish(self, records, index_entries, has_v2):
        if has_v2:
            for r in records:
                if r.get("schema_version") == 1 and r.get("record_id") not in self.mig_of:
                    self.rep.add("INV-12:incomplete", f"{r['record_id'][4:16]}: migration incomplete (no migration "
                                 f"record)")
        accessed = set(self.reader.accessed)
        for e in index_entries:
            if closure.entry_key(e) not in accessed:
                self.rep.add("INV-21:extra-pair", f"closure lists a pair the rule did not read: {e['path']}@"
                             f"{e['commit'][:12]} ({e['projection']['id']})")
        for m in self.reader.errors:
            self.rep.add("INV-21:projection-hash", m)


#: (field, rule) of a migration record re-derived by ``migration/1`` (INV-12).
MIGRATION_FIELDS = (("evidence_kind", "M1"), ("scope", "M2"), ("repro", "M8"), ("establishing", "M9"),
                    ("origin", "M11"), ("guarantee", "M11"), ("severity", "M12"), ("provenance", "M9"),
                    ("establishes", "M9"), ("external", "M8c"))
SCOPE_RULE = {"subjects": "M2", "inputs": "M3", "constructs": "M3b", "space": "M3b", "model": "M3b",
              "sample": "M3b", "platform": "M4/M5", "versions": "M6", "oracle_statement": "M7", "external": "M8c",
              "assumptions": "M10"}
REPRO_RULE = {"rules": "M8/M10", "source": "M8", "analyser": "M8", "policy": "M8", "configuration": "M8b",
              "dependencies": "M8b", "external": "M8c"}
POLICY_1 = {"id": "policy", "version": 1}


def _manifest_key(programs, stem):
    hits = [k for k in programs if k == stem or k.rsplit(".", 1)[0] == stem]
    return hits[0] if len(hits) == 1 else None


def migrate_v1(ck, v1):
    """``migration/1`` (rules M1-M12): a pure function of the v1 record, the earlier ledger lines (M4's one
    listing summary) and the closure (every read through ``ck.read``). Returns the migration record's
    derived fields. The validator re-runs it (INV-12); the writer's migration mode calls it to build."""
    pv = v1["producer_version"]
    corpus = v1["subject"]["id"].split("/", 1)[0]
    cdir = f"tests/conformance/{corpus}"
    unv = set()                 # fields whose input pair is missing or corrupt (INV-21 reports the root once)

    def rd(path, pid, fields):
        st, proj, ent = ck.read(pv, path, pid)
        if st in ("missing", "bad"):
            unv.update(fields)
        return st, proj, ent
    # M1
    kind = UNKNOWN
    st, reg, _ = rd(core.REGISTRY, "registry", ("evidence_kind", "scope", "repro", "establishing"))
    regver = reg.get("registry_version") if st == "ok" else UNKNOWN
    p = ((reg or {}).get("producers") or {}).get(v1["producer"]) if st == "ok" else None
    if p is not None and v1["oracle"] in (p.get("oracles") or []):
        if p.get("mechanism") == "differential" and v1["derivation"] == "oracle":
            kind = "DIFFERENTIAL_TEST"
        elif p.get("mechanism") == "kernel-replay":
            kind = "FORMAL_PROOF"
    # M2
    subjects, digest, key = UNKNOWN, UNKNOWN, None
    st, man, ment = rd(f"{cdir}/MANIFEST.json", "manifest", ("scope", "repro", "establishing"))
    progs = (man or {}).get("programs") if st == "ok" else None
    if isinstance(progs, dict):
        if v1["record_kind"] == "finding" and "/" in v1["subject"]["id"]:
            key = _manifest_key(progs, v1["subject"]["id"].split("/", 1)[1])
            if key is not None and progs[key] == v1["subject"].get("content_sha256"):
                subjects, digest = {"path": key, "sha256": progs[key]}, progs[key]
            else:
                key = None
        elif v1["record_kind"] == "summary" and len(progs) == (v1.get("counts") or {}).get("n"):
            subjects, digest = {"ref": f"{cdir}/MANIFEST.json", "count": len(progs), "digest": ment["blob_sha256"]}, \
                ment["blob_sha256"]
    # M3
    st, cfg, _ = rd(f"{cdir}/corpus.json", "corpus", ("scope",))
    tl = cfg.get("timeout") if st == "ok" and isinstance((cfg or {}).get("timeout"), int) else UNKNOWN
    count = (1 if "path" in subjects else subjects["count"]) if isinstance(subjects, dict) else UNKNOWN
    inputs = {"set": "subjects", "count": count, "time_limit": tl, "limits": UNKNOWN}
    # M4
    ob = (v1.get("detail") or {}).get("oracle_build")
    if ob is None and v1["record_kind"] == "finding":
        owners = [s for s in ck.by_id.values() if s.get("schema_version") == 1 and s.get("record_kind") == "summary"
                  and v1["record_id"] in (s.get("findings") or [])]
        if len(owners) == 1:
            ob = (owners[0].get("detail") or {}).get("oracle_build")
    # M10
    st, asm, _ = rd(ASSUMPTIONS, "assumptions", ("repro", "scope"))
    av = NONE if st == "absent" else ((asm or {}).get("assumptions_version") if st == "ok" else UNKNOWN)
    na = NA if kind == "DIFFERENTIAL_TEST" else UNKNOWN
    scope = {
        "subjects": subjects, "constructs": na, "space": na, "model": na, "sample": na if kind != UNKNOWN else NA,
        "inputs": inputs, "assumptions": UNKNOWN,
        "platform": {"os": UNKNOWN, "arch": UNKNOWN, "js_engine": UNKNOWN,
                     "oracle_build": ob if isinstance(ob, str) and ob else UNKNOWN},
        "versions": {"subject_build": {"implementation": v1["subject"]["implementation"],
                                       "subject_commit": v1["subject"]["subject_commit"]},
                     "analyser": pv, "oracle": v1["oracle"], "dependencies": UNKNOWN},
        "oracle_statement": oracle_statement(v1["oracle"]) if kind == "DIFFERENTIAL_TEST" else NA,
        "external": [],
    }
    # M8, M8b, M8c
    repro = {"source": {"commit": v1["subject"]["subject_commit"], "digest": digest} if digest != UNKNOWN else UNKNOWN,
             "dependencies": UNKNOWN, "analyser": pv,
             "rules": {"registry_version": regver, "assumptions_version": av},
             "configuration": UNKNOWN, "policy": dict(POLICY_1), "external": []}
    # M9
    establishing = []
    if v1["record_kind"] == "finding" and v1["verdict"] == "diverges" and key is not None:
        art = v1["raw_ref"]["artifact"]
        st, bl, bent = rd(art, "baseline", ("establishing",))
        status = (((bl or {}).get("programs") or {}).get(key.rsplit(".", 1)[0] if "." in key else key) or {}).get(
            v1["path"]) if st == "ok" else None
        if status in FAILURE_STATUSES:
            establishing = [{"form": "reproducer", "produced_by": MIGRATED,
                             "ref": {"command": v1["raw_ref"]["command"], "input": {"path": key, "sha256": digest},
                                     "result": {"artifact": art, "artifact_sha256": bent["blob_sha256"],
                                                "commit": pv, "status": status}}}]
    return {"evidence_kind": kind, "scope": scope, "repro": repro, "establishing": establishing,
            "origin": dict(ck.origin), "guarantee": None, "provenance": [{"ref": "migration/1", "source": "tool"}],
            "establishes": [], "external": [], "_unverifiable": unv}


# ---------------------------------------------------------------- the ledger entry point
_LINE_RE = re.compile(r"^line [0-9]+ \([^)]*\): ")


def code_of_core(msg, rec):
    m = _LINE_RE.sub("", msg)
    if isinstance(rec, dict) and rec.get("record_kind") == "migration" and "not allowed here" in m:
        return "INV-20:field-not-allowed"
    if " label (allowed" in m or "is not a " in m and " label" in m:
        return "INV-22:label"
    if "exceeds" in m and "ceiling" in m:
        return "INV-22:label"
    return classify_v1(m)


def schema_statement_errors(schema_doc):
    """INV-9: every top-level field of the v2 evidence and migration shapes is in exactly one statement class."""
    errs = []
    cls = {}
    for c, fs in STATEMENT_MAP.items():
        for f in fs:
            cls.setdefault(f, []).append(c)
    defs = schema_doc.get("$defs", {})
    for name in ("v2_evidence", "v2_migration"):
        for f in sorted((defs.get(name) or {}).get("properties", {})):
            if len(cls.get(f, [])) != 1:
                errs.append(f"field {f!r} of {name} is not in exactly one statement class")
    return errs


def check_table_errors(root):
    p = Path(root) / CHECK_TABLE_FIXTURE
    if not p.exists():
        return [f"{CHECK_TABLE_FIXTURE} missing"]
    want = json.loads(p.read_text(encoding="utf-8"))
    have = {k: {"operands": v[0], "dev": v[1], "public": v[2], "writer": v[3]} for k, v in CHECKS.items()}
    errs = []
    if want != have:
        errs.append("check registry differs from the pinned check table")
    if set(REASONS.values()) - set(CHECKS):
        errs.append("a reason maps to no check-table row")
    return errs


def relation_errors(root):
    p = Path(root) / RELATION_FIXTURE
    if not p.exists():
        return [f"{RELATION_FIXTURE} missing"]
    want = json.loads(p.read_text(encoding="utf-8"))
    have = {"relation": RELATION, "scope_table": {m: list(v) for m, v in SCOPE_TABLE.items()},
            "statement_map": STATEMENT_MAP, "accepted_for": {k: list(v) for k, v in ACCEPTED_FOR.items()}}
    return [] if want == have else ["the frozen compatibility relation differs from its pinned fixture"]


def dev_only_checks():
    return sorted(k for k, v in CHECKS.items() if v[1] and not v[2])


def public_line_errors(root, line):
    """INV-28: public's output line names every dev-only row of the PINNED check table (not the code's)."""
    p = Path(root) / CHECK_TABLE_FIXTURE
    if not p.exists():
        return [f"{CHECK_TABLE_FIXTURE} missing"]
    tab = json.loads(p.read_text(encoding="utf-8"))
    tail = line.split("dev-only checks not run:", 1)[1] if "dev-only checks not run:" in line else ""
    named = {x.strip().rstrip(")") for x in tail.split(",")}
    return [f"public output omits the dev-only check {k}" for k, v in sorted(tab.items())
            if v["dev"] and not v["public"] and k not in named]


def validate_ledger(root, profile, data, reg, schemas, scrub=None, env=None, builder=None, extra_index=None,
                    extra_envelopes=None):
    """Validate a ledger's bytes under the v2 rules (v1 lines by v1's rules). Returns (Reporter, records,
    Checker). ``builder``: the writer's closure builder (``closure.build_entry`` bound to the tree)."""
    rep = Reporter()
    root = Path(root)
    pol, asm, perrs = load_v2_context(root)
    for m in perrs:
        rep.add("INV-1:shape", m)
    if pol is None:
        pol = Policies({"policies_version": 0})
    else:
        policies_errors(pol, rep)
    idx_bytes = closure.read_index(root) if extra_index is None else extra_index
    entries, ierrs = closure.parse_index(idx_bytes)
    for m in ierrs:
        rep.add("INV-21:index", m)
    marker = read_marker(root)
    if marker is not None:
        cid, _, ver = marker.partition("@")
        if pol.get("controls", cid, ver) is None:
            rep.add("INV-18:unregistered-control", f"marker names an unregistered control id {marker!r}")
    for pid, e in sorted(reg.producers.items()):
        if e.get("mechanism") == "statistical" and marker is None and (
                STATISTICAL_CUTOVER_REGISTRY_VERSION is None or reg.version < STATISTICAL_CUTOVER_REGISTRY_VERSION):
            rep.add("INV-14:reserved-early", f"reserved mechanism registered early: producer {pid} is statistical")
    lines = data.split(b"\n")
    if data and not data.endswith(b"\n"):
        rep.add("V1:rule", "evidence.jsonl: the last line is not newline-terminated")
    if lines and lines[-1] == b"":
        lines = lines[:-1]
    parsed = []
    for raw in lines:
        try:
            r = core.parse_line(raw)
            parsed.append(r if isinstance(r, dict) else None)
        except (ValueError, UnicodeDecodeError):
            parsed.append(None)
    all_ids = {r.get("record_id"): i for i, r in enumerate(parsed) if r is not None}
    reader = closure.Reader(root, entries, builder=builder)
    ck = Checker(root, profile, reg, pol, asm, marker, reader, rep, env, all_ids)
    ck.extra_envelopes = dict(extra_envelopes or {})
    earlier, keys, records = {}, {}, []
    seen_v2 = False
    has_v2 = any(isinstance(r, dict) and r.get("schema_version") == 2 for r in parsed)
    for i, raw in enumerate(lines):
        rec = parsed[i]
        tag = f"line {i + 1}"
        if b"\r" in raw:
            rep.add("V1:rule", f"{tag}: CR byte")
            continue
        if rec is None:
            rep.add("INV-1:shape", f"{tag}: not a JSON object line")
            continue
        try:
            canon_ok = core.line_of(rec) == raw + b"\n"
        except UnicodeEncodeError:
            canon_ok = False
        if not canon_ok:
            rep.add("V1:rule", f"{tag}: not in canonical form")
        if rec.get("schema_version") == 2:
            seen_v2 = True
        elif seen_v2:
            rep.add("INV-13:v1-after-cutover", f"{tag}: a schema_version 1 record after the cutover")
        errs = core.validate_record(rec, reg, earlier, schemas, scrub)
        rid = rec.get("record_id")
        for m in errs:
            rep.add(code_of_core(m, rec), f"{tag} ({str(rid)[4:16]}): {m}")
        if isinstance(rid, str) and rid in earlier:
            rep.add("INV-19:duplicate", f"{tag}: record_id already present")
            continue
        if not errs and rec.get("record_kind") == "summary":
            k = core.summary_key(rec)
            if k in keys:
                rep.add("V1:rule", f"{tag}: {core.summary_clash_message(keys[k], rec)}")
            else:
                keys[k] = rec
        if not errs or all(code_of_core(m, rec) == "INV-24:id-recompute" for m in errs):
            ck.record(i, rec)            # an id that does not recompute is independent of every other rule
        else:
            ck.by_id[rid] = rec
            ck.pos[rid] = i
            if rec.get("record_kind") == "migration" and isinstance(rec.get("migrates"), str):
                ck.mig_of.setdefault(rec["migrates"], rec)   # an invalid migration record still names its v1 record
        if isinstance(rid, str):
            earlier[rid] = rec
        records.append(rec)
    ck.finish(records, entries, has_v2)
    return rep, records, ck
