"""The ONE validation authority for evidence records (spec 25-09-26, req 4-6, 8.1).

The writer (``write.py``), the validator (``validate.py``), the renderer
(``render.py``) and the selftest all call the functions here; nothing else
re-implements a check. Stdlib only (the gate path runs under ``-E -s -S``).

``python -m tools.evidence.core subjects <producer>`` prints the producer's
registered subject ids (one per line) -- the corpus list ``release.sh`` iterates.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

from tools.evidence import schema_subset

# ---------------------------------------------------------------- one constant per path
ASSURANCE = "assurance"
EVIDENCE = "assurance/evidence.jsonl"
REPORT = "assurance/REPORT.md"
REGISTRY = "assurance/producers.json"
REGISTRY_SCHEMA = "assurance/producers.schema.json"
SCHEMA = "assurance/evidence.schema.json"
SCHEMA_GLOB = "evidence.v*.schema.json"          # E2: later versions beside v1
FIXTURE_CORPUS = "tests/assurance/fixtures/v1_corpus.jsonl"
SNAPSHOT_SCRIPT = "scripts/make-public-snapshot.sh"
ORACLE_POLICY = "docs/python-oracle-policy.md"
TRUST = "TRUST.md"
LOCKFILE = "assurance/.evidence.lock"

#: sha256 of the byte-frozen v1 schema (E2). A change is evidence.v2.schema.json, never an edit. The one
#: exception is spec D12 (user 2026-10-08): the additive failure_class/independence/revision fields amended
#: v1 in place before its first tagged release; E2 applies unchanged from that change on.
SCHEMA_V1_SHA256 = "4ec438d6aa9ab2eb14d460bb4cfa5ffde2b825c061a72c4f1923acee14c5e868"

# ---------------------------------------------------------------- additive fields (spec D9-D11, 2026-10-08)
#: The optional fields D9 added. Absent = "not recorded"; JSON null is never written for them (D10: one
#: meaning, one byte form, one record_id). ``class`` (deterministic/advisory) is a DIFFERENT field.
ADDITIVE_FIELDS = ("failure_class", "independence", "revision_class")
#: D11: independence ranked; ``none`` and absent rank equal (a pass with either is not independent).
INDEPENDENCE_RANK = {"enforced": 2, "temporal": 1, "none": 0}
NOT_RECORDED = "not recorded"


def independence_of(rec):
    """The record's own independence (D9), or None when not recorded. Never inferred."""
    return rec.get("independence")


def independence_rank(value):
    """D11 rank of an independence value; None (not recorded) ranks with ``none``."""
    return INDEPENDENCE_RANK.get(value, 0) if value is not None else 0


#: D15 (user decision 2026-10-08, "Registry ceiling"): the registry field holding the MAXIMUM independence a
#: producer's records may carry. Closed vocabulary = INDEPENDENCE_RANK; absent = ``none``.
INDEPENDENCE_CEILING = "independence_ceiling"


def independence_ceiling_of(entry):
    """D15: a producer entry's declared independence ceiling; an undeclared ceiling is ``none``."""
    return (entry or {}).get(INDEPENDENCE_CEILING, "none")


def independence_bound_errors(rec, entry, counted=()):
    """D15 -- THE independence bound, ONE authority for findings and summaries (writer + validator, via
    kind_errors): rank(record) <= min(rank(its producer's independence_ceiling), rank of every finding it
    counts). A finding counts none, so only the ceiling binds it; a pass that counts no findings is capped at
    the ceiling. Each exceeded bound is named. A ceiling outside the closed vocabulary bounds at rank 0
    (fail closed; the registry rule refuses it separately)."""
    have = independence_of(rec)
    rank = independence_rank(have)
    if rank == 0:
        return []
    errs = []
    ceiling = independence_ceiling_of(entry)
    if rank > INDEPENDENCE_RANK.get(ceiling, 0):
        errs.append(f"{rec['record_kind']} independence {have} is above producer {rec['producer']}'s "
                    f"independence_ceiling {ceiling} (D15: a record's independence is never above the maximum "
                    f"its producer registers; an undeclared ceiling is none)")
    if counted:
        weakest = min(counted, key=lambda f: independence_rank(independence_of(f)))
        if rank > independence_rank(independence_of(weakest)):
            errs.append(f"{rec['record_kind']} independence {have} is above the findings it counts (finding "
                        f"{weakest['record_id'][4:20]} has {independence_of(weakest) or NOT_RECORDED}; D11/D15: a "
                        f"summary's independence is never stronger than a finding it counts)")
    return errs

#: Writer tree-clean rule (req 4.1 item 5): exact exempt files + directory-prefix exempt trees.
TREE_CLEAN_EXEMPT_FILES = (EVIDENCE, REPORT)
TREE_CLEAN_EXEMPT_DIRS = ("tools/compiler_kg/", "traces/")

#: Byte-identity set dev<->mirror (req 8.4) and the -text pinned set (req 5.1/8.1 item 5).
IDENTITY_SET = ("assurance/", "tools/evidence/", "scripts/evidence_gate.sh")
TEXT_PINNED = IDENTITY_SET + ("tests/assurance/",)

# ---------------------------------------------------------------- strength + mechanism maps
#: TRUST.md's five sections, ranked (req 4). Frozen by tests/assurance/fixtures/frozen_maps.json.
STRENGTH_RANK = {
    "trusted": 1,
    "tested": 2,
    "credible-compilation": 3,
    "bounded-model-checked": 4,
    "machine-checked": 5,
}
#: mechanism -> maximum strength (req 6.1). Only grows additively.
MECHANISM_MAX = {
    "kernel-replay": "machine-checked",
    "bounded-model-check": "bounded-model-checked",
    "translation-validation": "credible-compilation",
    "differential": "tested",
    "audit": "trusted",
}
#: mechanism -> the oracle names reserved to it (req 6.1). ``differential`` may use any
#: name NOT reserved by another mechanism; ``audit`` may use any name.
MECHANISM_ORACLES = {
    "kernel-replay": ("lean4-kernel",),
    "bounded-model-check": ("kani",),
    "translation-validation": (),      # reserved checker names are registered with the first producer
}
#: mechanism -> the binding_strength LABELS a finding/summary of that mechanism may carry (req 6.1;
#: codex x1 B2). The ceiling alone is a rank, and a lower rank is a different KIND of evidence (TRUST.md
#: keeps "Bounded-model-checked" -- the shipping Rust, exhaustively to a bound -- apart from
#: "Machine-checked" -- an unbounded proof about a model -- and "Credible compilation" is a
#: per-artifact validation that must actually have run). So each mechanism names the labels that
#: denote what it does: exactly one in v1; no weaker label is justified for any mechanism (each would
#: assert an act that did not occur). A record's label must be in this set AND <= its producer's
#: ceiling. A waiver is the exception by kind, not by mechanism: it records a reviewed human
#: acceptance (an audit act that did occur), so it is always ``WAIVER_LABEL`` (schema const, req 4.3).
#: Frozen by tests/assurance/fixtures/frozen_maps.json (a label added to an existing mechanism is a
#: spec change, never an additive edit).
MECHANISM_LABELS = {
    "kernel-replay": ("machine-checked",),
    "bounded-model-check": ("bounded-model-checked",),
    "translation-validation": ("credible-compilation",),
    "differential": ("tested",),
    "audit": ("trusted",),
}
WAIVER_LABEL = "trusted"
#: Per-path subject binding (req 4.1 item 4). ``binary``: a pyths build ran (its stamp); ``tree``: the
#: source tree at HEAD is the subject; ``third-party`` (codex x1 B1): a pinned third-party engine ran,
#: identified by engine name + probed version + producer commit + a committed environment lock.
SUBJECT_BINDINGS = ("binary", "tree", "third-party")
#: The ``detail`` keys that carry a third-party record's environment-lock identity (req 4.1 item 4b).
ENV_LOCK_KEYS = ("env_lock", "env_lock_sha256")
_SHA256 = re.compile(r"[0-9a-f]{64}")


def mechanism_labels(mechanism):
    """v1's label set for a v1 mechanism; the v2 row's one label for a mechanism v2 adds (5.1 rule a)."""
    if mechanism in MECHANISM_LABELS:
        return MECHANISM_LABELS[mechanism]
    from tools.evidence import v2
    row = v2.RELATION.get(mechanism)
    return (row["label"],) if row else ()


def allowed_strengths(mechanism, record_kind, ceiling):
    """The binding_strength labels a record of ``record_kind`` from a producer with ``mechanism`` and
    ``ceiling`` may carry (req 6.1: an explicit set, capped by the ceiling)."""
    labels = (WAIVER_LABEL,) if record_kind == "waiver" else mechanism_labels(mechanism)
    return tuple(x for x in labels if STRENGTH_RANK[x] <= STRENGTH_RANK[ceiling])

MAX_SAFE_INT = 2 ** 53 - 1
DETAIL_MAX_BYTES = 4096
_KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_HEX40 = re.compile(r"[0-9a-f]{40}")
_ABS_RE = re.compile(r"^(/|\\|[A-Za-z]:)")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")

# ---------------------------------------------------------------- git (one helper)
#: Environment variables that redirect git away from the cwd repository. A hook (pre-push,
#: pre-commit) exports some of them; every git call here strips them so the cwd decides.
_GIT_REDIRECT_VARS = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_PREFIX",
)


def clean_git_env(base=None):
    """THE environment every temporary-repository spawner routes through (isolated_git_env, the pytest gate trees,
    release_drills, the selftest Ctx). Besides git's redirect variables it drops the WHOLE gate RECEIPT run-context
    namespace: every name matching ``gate_ctx_ns()`` -- the ONE definition, scripts/gate_lib.sh ``_gate_ns_re``
    (``GATE_*`` AND the library's private ``_GATE_*``; codex r9 B-1), the same line gate_receipts.CTX_NS parses. It
    must never reach a temp-tree copy of a driver -- it would write receipts INTO the real run (#498/#482 opus r8 B-1).
    The runner itself never exports the context (it is a single-use handoff); this is the belt for the copies."""
    env = dict(os.environ if base is None else base)
    for k in _GIT_REDIRECT_VARS:
        env.pop(k, None)
    ns = gate_ctx_ns()
    if ns is not None:
        for k in [k for k in env if ns.match(k)]:
            env.pop(k, None)
    return env


_GATE_NS_LINE = re.compile(r"^_gate_ns_re='([^']+)'$", re.M)   # the SAME extraction as gate_receipts._ctx_namespace


def gate_ctx_ns(root=None):
    """The run-context namespace pattern, read from ITS ONE DEFINITION -- ``scripts/gate_lib.sh`` ``_gate_ns_re`` of
    this tree (``root`` or the tree this module lives in). A tree WITHOUT gate_lib.sh hosts no receipt runner, but
    scrubbing MORE is always safe (opus r10 N-4): it falls back to the historical ``GATE_*`` / ``_GATE_*`` pattern
    rather than scrubbing nothing. A gate_lib.sh WITHOUT the line is a moved definition: fail closed."""
    lib = (Path(root) if root is not None else Path(__file__).resolve().parents[2]) / "scripts" / "gate_lib.sh"
    if not lib.is_file():
        return re.compile(r"^_?GATE_")
    m = _GATE_NS_LINE.search(lib.read_text(encoding="utf-8"))
    if not m:
        raise RuntimeError(f"{lib} has no `_gate_ns_re='...'` line -- the run-context namespace is undefined")
    return re.compile(m.group(1))


def isolated_git_env(tmpdir, base=None, ceiling=None):
    """R4-S2: the ONE helper for every temporary repository (selftest, pytest drills,
    release-drills). The verdict must not depend on the caller's git configuration:
    identity, commit.gpgsign, core.hooksPath, init.templateDir, core.autocrlf.
    ``ceiling``: a directory git must not climb into while discovering a repository
    (``GIT_CEILING_DIRECTORIES``; git's ``setup.c`` stops its upward walk there), so a fixture
    tree that has no ``.git`` is never taken for part of a repository ABOVE the fixture root
    (a home-directory or workspace repository enclosing the system temporary directory)."""
    tmpdir = Path(tmpdir)
    tmpdir.mkdir(parents=True, exist_ok=True)
    hooks = tmpdir / "no-hooks"
    hooks.mkdir(exist_ok=True)
    template = tmpdir / "no-template"
    template.mkdir(exist_ok=True)
    cfg = tmpdir / "gitconfig"
    cfg.write_text(
        "[user]\n\tname = evidence-selftest\n\temail = evidence-selftest@example.invalid\n"
        "[commit]\n\tgpgsign = false\n[tag]\n\tgpgsign = false\n"
        f"[core]\n\tautocrlf = false\n\tsafecrlf = false\n\thooksPath = {hooks.as_posix()}\n"
        "\tfsmonitor = false\n"
        f"[init]\n\tdefaultBranch = main\n\ttemplateDir = {template.as_posix()}\n"
        "[advice]\n\tdetachedHead = false\n",
        encoding="utf-8",
    )
    env = clean_git_env(base)
    for k in list(env):
        if k.startswith("GIT_CONFIG") or k in ("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"):
            env.pop(k)
    env.update({
        "GIT_CONFIG_GLOBAL": str(cfg),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "evidence-selftest",
        "GIT_AUTHOR_EMAIL": "evidence-selftest@example.invalid",
        "GIT_COMMITTER_NAME": "evidence-selftest",
        "GIT_COMMITTER_EMAIL": "evidence-selftest@example.invalid",
        "GIT_TERMINAL_PROMPT": "0",
    })
    if ceiling is not None:
        env["GIT_CEILING_DIRECTORIES"] = Path(os.path.abspath(str(ceiling))).as_posix()
    return env


#: THE hang guard of every subprocess (and loopback) wait whose COMPLETION a writer or a gate verdict needs: the
#: build-info stamp, the engine probe, git, the Windows start rule. It bounds a process that never answers, so a
#: write or a gate cannot hang; it is not a speed limit, so it sits far above any start-up time a loaded host shows
#: (a verdict must not depend on host load). Callers read it at CALL time (``timeout=None``), so the self-test can
#: plant a short guard for its never-answering control.
HANG_GUARD_S = 120


def git(root, *args, check=True, input=None, env=None, timeout=None):
    """Run git in ``root``; returns CompletedProcess with bytes stdout/stderr."""
    r = subprocess.run(
        ["git", *args], cwd=str(root), input=input, capture_output=True,
        env=env if env is not None else clean_git_env(), timeout=HANG_GUARD_S if timeout is None else timeout,
    )
    if check and r.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed ({r.returncode}): "
                       f"{r.stderr.decode('utf-8', 'replace').strip()}")
    return r


def git_text(root, *args, env=None, timeout=None):
    return git(root, *args, env=env, timeout=timeout).stdout.decode("utf-8", "replace").strip()


class GitError(RuntimeError):
    pass


def show_bytes(root, rev, path, env=None):
    """Bytes of ``rev:path`` or None if absent."""
    r = git(root, "cat-file", "-e", f"{rev}:{path}", check=False, env=env)
    if r.returncode != 0:
        return None
    return git(root, "cat-file", "blob", f"{rev}:{path}", env=env).stdout


class ObjectReader:
    """One `git cat-file --batch` session: ``get("<rev>:<path>")`` -> bytes, or None when the
    object is absent (or is not a blob). Use as a context manager."""

    def __init__(self, root, env=None):
        self.p = subprocess.Popen(["git", "cat-file", "--batch"], cwd=str(root), stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  env=env if env is not None else clean_git_env())

    def get(self, spec):
        if "\n" in spec:
            return None
        self.p.stdin.write(spec.encode("utf-8") + b"\n")
        self.p.stdin.flush()
        header = self.p.stdout.readline()
        if not header:
            raise GitError("git cat-file --batch ended unexpectedly")
        parts = header.split()
        if len(parts) != 3 or parts[1] == b"missing":
            return None
        size = int(parts[2])
        data = self.p.stdout.read(size)
        self.p.stdout.read(1)                     # the trailing LF
        return data if parts[1] == b"blob" else None

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            self.p.kill()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def shallow_state(root, env=None):
    """Return (is_shallow, reason). RED (raises) when --is-shallow-repository prints
    neither 'true' nor 'false' (git < 2.15 echoes the flag, N-5)."""
    out = git_text(root, "rev-parse", "--is-shallow-repository", env=env)
    if out not in ("true", "false"):
        raise GitError(f"cannot tell whether the repository is shallow "
                       f"(git rev-parse --is-shallow-repository printed {out!r})")
    if out == "true":
        return True, out
    shallow_file = git_text(root, "rev-parse", "--git-path", "shallow", env=env)
    p = Path(shallow_file)
    if not p.is_absolute():
        p = Path(root) / p
    return (out == "true" or p.exists()), out


# ---------------------------------------------------------------- canonical form (req 5)
def canonical(x):
    """Canonical bytes; equal to RFC 8785 (JCS) for every valid v1 record (req 5)."""
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


_ID_EXCLUDED = ("record_id", "date", "record_hash", "prev_hash")


def record_id(rec):
    """``ev1-`` / ``ev2-`` + sha256 of the canonical record minus the excluded members (v2 req 11: the prefix is
    the schema version's; ``self`` links are hashed as the literal, so no record names its own id)."""
    body = {k: v for k, v in rec.items() if k not in _ID_EXCLUDED}
    prefix = "ev2-" if rec.get("schema_version") == 2 else "ev1-"
    return prefix + hashlib.sha256(canonical(body)).hexdigest()


def line_of(rec):
    return canonical(rec) + b"\n"


class DuplicateKey(ValueError):
    pass


def _pairs(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise DuplicateKey(f"duplicate key {k!r}")
        d[k] = v
    return d


def _no_const(name):
    raise ValueError(f"non-JSON number {name}")


def parse_line(b):
    return json.loads(b.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_no_const)


# ---------------------------------------------------------------- schema + registry loading
def read_json_file(path):
    return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_pairs)


def load_schema_file(path):
    return schema_subset.load(read_json_file(path))


def schema_versions(root):
    """{schema_version: Schema} for every schema file present: v1 = evidence.schema.json,
    vN = evidence.vN.schema.json (E2/E3)."""
    root = Path(root)
    out = {1: load_schema_file(root / SCHEMA)}
    for p in sorted((root / ASSURANCE).glob(SCHEMA_GLOB)):
        m = re.fullmatch(r"evidence\.v([0-9]+)\.schema\.json", p.name)
        if not m:
            continue
        out[int(m.group(1))] = load_schema_file(p)
    return out


class Registry:
    def __init__(self, raw, doc):
        self.raw = raw
        self.doc = doc
        self.version = doc.get("registry_version")
        self.producers = doc.get("producers", {})

    def subjects(self, producer):
        entry = self.producers.get(producer) or {}
        return sorted({s["id"] for s in entry.get("subjects", [])})


def load_registry_bytes(raw, reg_schema):
    """Parse + validate a registry. Returns (Registry|None, errors)."""
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_no_const)
    except (ValueError, UnicodeDecodeError) as e:
        return None, [f"producers.json: not valid JSON ({e})"]
    errs = [f"producers.json: {m}" for m in reg_schema.errors(doc)]
    if errs:
        return None, errs
    reg = Registry(raw, doc)
    errs += registry_self_errors(reg)
    return (reg if not errs else None), errs


def registry_self_errors(reg):
    """req 6.1 (a) ceiling <= MAX[mechanism]; (b) every oracle allowed for the mechanism."""
    errs = []
    reserved_elsewhere = {}
    for mech, names in MECHANISM_ORACLES.items():
        for n in names:
            reserved_elsewhere[n] = mech
    from tools.evidence import v2                      # the v2 rows (5.1) for the mechanisms v1 does not know
    for pid, e in sorted(reg.producers.items()):
        mech = e["mechanism"]
        if mech not in MECHANISM_MAX and mech not in v2.RELATION:
            errs.append(f"registry: producer {pid}: unknown mechanism {mech!r}")
            continue
        mx = MECHANISM_MAX.get(mech) or v2.MECHANISM_MAX_V2[mech]
        if STRENGTH_RANK[e["ceiling"]] > STRENGTH_RANK[mx]:
            errs.append(f"registry: producer {pid}: ceiling {e['ceiling']} exceeds MAX[{mech}] = "
                        f"{mx} (req 6.1 a)")
        ic = e.get(INDEPENDENCE_CEILING)
        if ic is not None and ic not in INDEPENDENCE_RANK:
            errs.append(f"registry: producer {pid}: independence_ceiling {ic!r} is not in the closed vocabulary "
                        f"{list(INDEPENDENCE_RANK)} (D15)")
        for o in e["oracles"]:
            name = o["name"]
            if mech not in MECHANISM_MAX:
                if not v2.oracle_allowed(mech, name):
                    errs.append(f"registry: producer {pid}: oracle {name!r} is not allowed for {mech} (v2 5.1)")
                continue
            if name in v2.reserved_oracles() and v2.reserved_oracles()[name] not in MECHANISM_ORACLES \
                    and mech != v2.reserved_oracles()[name]:
                errs.append(f"registry: producer {pid}: oracle {name!r} is reserved to "
                            f"{v2.reserved_oracles()[name]} (v2 5.1)")
                continue
            if mech in MECHANISM_ORACLES:
                if name not in MECHANISM_ORACLES[mech]:
                    errs.append(f"registry: producer {pid}: oracle {name!r} is not a {mech} oracle (req 6.1 b)")
            elif mech == "differential":
                if name in reserved_elsewhere:
                    errs.append(f"registry: producer {pid}: oracle {name!r} is reserved to "
                                f"{reserved_elsewhere[name]} (req 6.1 b)")
    return errs


#: A5 (plan addendum, 2026-09-25): the per-producer allow-lists of record derivation/class. Required
#: in the CURRENT registry (the one the writer, validator and renderer judge records against);
#: optional in producers.schema.json only so that a pre-A5 registry version still parses in the walk.
REGISTRY_A5_FIELDS = ("derivations", "classes")


def registry_current_errors(reg):
    """Rules for the CURRENT registry (the one records are judged against); an older registry version
    in the walk predates them and is judged only by the schema, (a)/(b) and immutability."""
    errs = [f"registry: producer {pid}: missing or empty {f!r} (every producer declares the record "
            f"derivation/class values it may emit, A5)"
            for pid, e in sorted(reg.producers.items()) for f in REGISTRY_A5_FIELDS if not e.get(f)]
    return errs + registry_binding_errors(reg)


def registry_binding_errors(reg):
    """codex x1 B1: a path's subject_binding decides which identity the writer derives, so it must fit
    the path's implementations. ``binary``/``tree`` identities are a pyths build stamp / the PythScribe
    tree: only ``pythscribe`` carries one. ``third-party`` is an engine-pin identity: ``pythscribe``
    on such a path would let a PythScribe record skip the build stamp."""
    errs = []
    for pid, e in sorted(reg.producers.items()):
        for path, p in sorted(e["paths"].items()):
            b, impls = p["subject_binding"], p["implementations"]
            if b not in SUBJECT_BINDINGS:
                errs.append(f"registry: producer {pid}: path {path}: unknown subject_binding {b!r}")
            elif b in ("binary", "tree") and impls != ["pythscribe"]:
                errs.append(f"registry: producer {pid}: path {path}: subject_binding {b!r} identifies a "
                            f"PythScribe build, but implementations are {impls} (a third-party engine "
                            f"needs subject_binding 'third-party')")
            elif b == "third-party" and (not impls or "pythscribe" in impls):
                errs.append(f"registry: producer {pid}: path {path}: a third-party path cannot bind "
                            f"'pythscribe' (a PythScribe record would skip the build stamp)")
    return errs


def load_registry(root):
    root = Path(root)
    reg_schema = load_schema_file(root / REGISTRY_SCHEMA)
    reg, errs = load_registry_bytes((root / REGISTRY).read_bytes(), reg_schema)
    if not errs:
        errs = registry_current_errors(reg)
    if errs:
        raise RegistryError("; ".join(errs))
    return reg


class RegistryError(ValueError):
    pass


def registry_immutability_errors(new, old, label="ancestor"):
    """req 6.1 (c): for every producer id in both, mechanism/ceiling equal, and for every
    path in both, implementations and subject_binding equal."""
    errs = []
    for pid, ne in sorted(new.producers.items()):
        oe = old.producers.get(pid)
        if oe is None:
            continue
        for f in ("mechanism", "ceiling") + tuple(f for f in REGISTRY_A5_FIELDS if f in ne and f in oe):
            if ne[f] != oe[f]:
                errs.append(f"registry: producer {pid}: {f} changed {oe[f]!r} -> {ne[f]!r} vs {label} "
                            f"(immutable once registered; raising a producer is a new id, req 6.1 c)")
        # D15: the independence ceiling is immutable once registered; absent compares as ``none``
        nic, oic = independence_ceiling_of(ne), independence_ceiling_of(oe)
        if nic != oic:
            errs.append(f"registry: producer {pid}: {INDEPENDENCE_CEILING} changed {oic!r} -> {nic!r} vs {label} "
                        f"(immutable once registered, absent = 'none'; raising a producer is a new id, D15)")
        for path, npath in sorted(ne["paths"].items()):
            opath = oe["paths"].get(path)
            if opath is None:
                continue
            for f in ("implementations", "subject_binding"):
                if npath[f] != opath[f]:
                    errs.append(f"registry: producer {pid}: path {path}: {f} changed vs {label} "
                                f"(immutable once registered, req 6.1 c)")
    return errs


def registry_version_errors(new_raw, new, old_raw, old):
    """req 6.1 (d): bytes differ from the predecessor => registry_version strictly increases.
    An absent predecessor needs registry_version >= 1 (N-2)."""
    if old_raw is None:
        if not isinstance(new.version, int) or new.version < 1:
            return [f"registry: registry_version must be >= 1 (got {new.version!r})"]
        return []
    if new_raw != old_raw and not (new.version > old.version):
        return [f"registry: producers.json changed but registry_version did not increase "
                f"({old.version} -> {new.version}) (req 6.1 d)"]
    return []


# ---------------------------------------------------------------- per-record checks
def _walk_strings(x, path="$"):
    if isinstance(x, str):
        yield path, x
    elif isinstance(x, dict):
        for k, v in x.items():
            yield from _walk_strings(k, f"{path}[key]")
            yield from _walk_strings(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from _walk_strings(v, f"{path}[{i}]")


def _walk_values(x, path="$"):
    yield path, x
    if isinstance(x, dict):
        for k, v in x.items():
            yield from _walk_values(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from _walk_values(v, f"{path}[{i}]")


def string_errors(rec, scrub=None):
    """Canonical-form string rules (req 4): NFC, no lone surrogate, no control character
    (waiver.reason may hold newlines/tabs), no absolute path, no scrub term (writer + dev)."""
    errs = []
    for where, s in _walk_strings(rec):
        if any(0xD800 <= ord(c) <= 0xDFFF for c in s):
            errs.append(f"{where}: lone surrogate (not UTF-8 encodable)")
            continue
        if not unicodedata.is_normalized("NFC", s):
            errs.append(f"{where}: string is not NFC")
        ctrl = s if where != "$.waiver.reason" else s.replace("\n", "").replace("\t", "")
        if _CTRL_RE.search(ctrl):
            errs.append(f"{where}: control character in string")
        if _ABS_RE.match(s):
            errs.append(f"{where}: {s[:40]!r} looks like an absolute path (local machine state)")
        if scrub is not None:
            hit = scrub.search(s)
            if hit:
                errs.append(f"{where}: carries a scrub term ({hit!r} is rewritten or rejected by the "
                            f"public snapshot, req 8.5)")
    return errs


def null_spelling_errors(rec):
    """D10: an additive field is either absent or a non-null value; ``"failure_class": null`` would be a
    second byte form (and record_id) of "not recorded". The schema's enum already refuses null; this is
    the message that names the rule."""
    return [f"$.{f}: null is spelled by absence (D10: omit the key for 'not recorded')"
            for f in ADDITIVE_FIELDS if f in rec and rec[f] is None]


def value_errors(rec):
    """Integers only, within +-(2^53-1); every array a strictly ascending set; detail <= 4 KiB;
    no '..' segment in repo-relative paths.

    The float rule is a CORE check, recursive over every value (codex x1 S1): JSON Schema 2020-12
    ``type: integer`` accepts ``104.0`` and ``-0.0`` (a zero fractional part), and schema_subset keeps
    that standard semantics (parity with jsonschema, validation P6). Python serialises those as
    ``104.0``/``-0.0`` while ECMAScript (JCS) gives ``104``/``0``, so any float -- integral or negative
    zero included -- would break the canonical-form claim (req 5); ``json.loads`` yields a float for
    every such literal, so ``isinstance(v, float)`` catches them all."""
    errs = []
    for where, v in _walk_values(rec):
        if isinstance(v, float):
            errs.append(f"{where}: float {v!r} (integers only; floats belong in the benchmark ledger)")
        elif isinstance(v, int) and not isinstance(v, bool) and abs(v) > MAX_SAFE_INT:
            errs.append(f"{where}: integer {v} outside +-(2^53-1)")
        elif isinstance(v, list):
            if not all(isinstance(e, str) for e in v):
                continue          # the schema reports the type error
            for a, b in zip(v, v[1:]):
                if not a < b:
                    errs.append(f"{where}: array is not a strictly ascending set ({a!r} then {b!r})")
                    break
    if isinstance(rec.get("detail"), dict):
        try:
            size = len(canonical(rec["detail"]))
        except UnicodeEncodeError:
            size = 0                      # string_errors reports the lone surrogate
        if size > DETAIL_MAX_BYTES:
            errs.append(f"$.detail: {size} bytes serialised (> {DETAIL_MAX_BYTES})")
    for where, s in (("$.subject.id", (rec.get("subject") or {}).get("id")),
                     ("$.raw_ref.artifact", (rec.get("raw_ref") or {}).get("artifact"))):
        if isinstance(s, str) and ".." in s.split("/"):
            errs.append(f"{where}: '..' path segment")
    return errs


def _strength_ok(strength, ceiling):
    return STRENGTH_RANK[strength] <= STRENGTH_RANK[ceiling]


def registry_errors(rec, reg):
    errs = []
    pid = rec["producer"]
    e = reg.producers.get(pid)
    if e is None:
        return [f"producer {pid!r} is not registered (renderings never write)"]
    if rec["record_kind"] not in e["record_kinds"]:
        errs.append(f"record_kind {rec['record_kind']!r} not in {pid}'s record_kinds {e['record_kinds']}")
    if rec["subject"]["kind"] not in e["subject_kinds"]:
        errs.append(f"subject.kind {rec['subject']['kind']!r} not in {pid}'s subject_kinds {e['subject_kinds']}")
    p = e["paths"].get(rec["path"])
    if p is None:
        errs.append(f"path {rec['path']!r} is not registered for {pid}")
    else:
        if rec["subject"]["implementation"]["name"] not in p["implementations"]:
            errs.append(f"implementation {rec['subject']['implementation']['name']!r} is not bound to "
                        f"path {rec['path']!r} (implementations {p['implementations']})")
        if rec["claim"] not in p["claims"]:
            errs.append(f"claim is not a registered claim text of {pid}/{rec['path']}")
        if p["subject_binding"] == "third-party":
            errs += env_lock_field_errors(rec)
    if {"name": rec["oracle"]["name"], "version": rec["oracle"]["version"]} not in e["oracles"]:
        errs.append(f"oracle {rec['oracle']['name']} {rec['oracle']['version']} not registered for {pid}")
    if not _strength_ok(rec["binding_strength"], e["ceiling"]):
        errs.append(f"binding_strength {rec['binding_strength']} exceeds {pid}'s ceiling {e['ceiling']}")
    labels = (WAIVER_LABEL,) if rec["record_kind"] == "waiver" else mechanism_labels(e["mechanism"])
    if rec["binding_strength"] not in labels:
        errs.append(f"binding_strength {rec['binding_strength']} is not a {e['mechanism']} label "
                    f"(allowed {list(labels)}): a lower rank is a different kind of evidence, not a "
                    f"weaker claim of the same kind (req 6.1)")
    if rec["authorship"]["kind"] not in e["authorship_allowed"]:
        errs.append(f"authorship.kind {rec['authorship']['kind']!r} not allowed for {pid}")
    for fld, allowed in (("derivation", "derivations"), ("class", "classes")):
        if rec[fld] not in e.get(allowed, []):
            errs.append(f"{fld} {rec[fld]!r} not in {pid}'s {allowed} {e.get(allowed, [])} (A5)")
    if rec["record_kind"] == "finding" and rec["verdict"] not in e["finding_verdicts"]:
        errs.append(f"finding verdict {rec['verdict']!r} not in {pid}'s finding_verdicts {e['finding_verdicts']}")
    return errs


def env_lock_field_errors(rec):
    """req 4.1 item 4b: a third-party record names its environment lock (repo-relative, committed at
    producer_version) and the lock's sha256 in ``detail``."""
    d = rec.get("detail") if isinstance(rec.get("detail"), dict) else {}
    lock, sha = d.get("env_lock"), d.get("env_lock_sha256")
    errs = []
    if not (isinstance(lock, str) and lock and not _ABS_RE.match(lock) and ".." not in lock.split("/")
            and "\\" not in lock):
        errs.append("third-party record: detail.env_lock must be the repo-relative path of the committed "
                    "environment lock (req 4.1 item 4b)")
    if not (isinstance(sha, str) and _SHA256.fullmatch(sha)):
        errs.append("third-party record: detail.env_lock_sha256 must be the 64-hex sha256 of the lock")
    return errs


def _dist(name):
    return re.sub(r"[-_.]+", "-", name).lower()


_PIN_RE = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*==\s*([^\s;\\]+)")


def lock_pin_errors(lock_bytes, name, version):
    """ONE rule (writer + dev validator): the environment lock pins ``name==version`` exactly, on one
    requirement line (PEP 503 name normalisation; a trailing ``; marker``, a line-continuation
    backslash or ``--hash`` is not part of the version)."""
    if lock_bytes is None:
        return ["environment lock is absent"]
    pins = []
    for ln in lock_bytes.decode("utf-8", "replace").splitlines():
        m = _PIN_RE.match(ln.split("#", 1)[0].strip())
        if m and _dist(m.group(1)) == _dist(name):
            pins.append(m.group(3))
    if pins != [version]:
        return [f"environment lock pins {name} as {pins or 'nothing'}, not exactly [{version!r}]"]
    return []


def identity_errors(rec):
    """Record-internal subject identity (req 4): release set => version == release; release
    null => version == <cargo>+g<first 12 hex of subject_commit>."""
    s = rec["subject"]
    if s["implementation"]["name"] != "pythscribe":
        return []
    v, rel, sc = s["implementation"]["version"], s["release"], s["subject_commit"]
    if rel is not None:
        if v != rel:
            return [f"subject.release {rel!r} set but implementation.version is {v!r}"]
        return []
    if not (isinstance(sc, str) and v.endswith("+g" + sc[:12])):
        return [f"implementation.version {v!r} must be <cargo>+g<first 12 hex of subject_commit> "
                f"when release is null"]
    return []


def cargo_part(version):
    return version.split("+", 1)[0]


def release_of(cargo_version, commit, tag_commit):
    """THE tag rule (req 4) -- ONE authority for the writer (``write.derive_identity``) and the
    dev validator (R4-S1 b): a record about ``commit`` names release ``cargo_version`` iff the tag
    ``v<cargo_version>`` resolves to ``commit``. Any other tag there -- an rc tag ``v0.2.10-rc1``,
    a stray ``v0.2.9`` on a 0.2.10 commit -- is not a release of it (r1 S-2: two rules made a
    correct writer record fail the validator forever). ``tag_commit(tag)`` -> commit sha | None."""
    return cargo_version if tag_commit(f"v{cargo_version}") == commit else None


def derive_identity(cargo_version, commit, tag_commit):
    """(implementation.version, release) by the tag rule: (V, V) at tag vV's commit, else
    (V+g<12 hex of commit>, None)."""
    rel = release_of(cargo_version, commit, tag_commit)
    return (cargo_version, rel) if rel is not None else (f"{cargo_version}+g{commit[:12]}", None)


VERDICT_TALLY = {("diverges", "silent"): "diverges_silent", ("diverges", "loud"): "diverges_loud",
                 ("refused", None): "refused", ("inconclusive", None): "inconclusive",
                 ("match", None): "match"}


def kind_errors(rec, reg, earlier):
    """Summary tallies/resolution (req 4.2), waiver resolution (req 4.3) and, for every record, the D15
    independence bound (independence_bound_errors: producer ceiling + the findings a summary counts)."""
    errs = []
    counted = []
    kind = rec["record_kind"]
    if kind == "summary":
        c = rec["counts"]
        parts = c["match"] + c["refused"] + c["diverges_silent"] + c["diverges_loud"] + c["inconclusive"]
        if c["n"] != parts:
            errs.append(f"counts.n {c['n']} != sum of the other five ({parts})")
        want_v = "diverges" if c["diverges_silent"] + c["diverges_loud"] > 0 else "match"
        if rec["verdict"] != want_v:
            errs.append(f"summary verdict {rec['verdict']!r} but counts imply {want_v!r} (req 4.2)")
        want_d = "silent" if c["diverges_silent"] > 0 else ("loud" if c["diverges_loud"] > 0 else None)
        if rec["divergence"] != want_d:
            errs.append(f"summary divergence {rec['divergence']!r} but counts imply {want_d!r}")
        tally = {k: 0 for k in ("match", "refused", "diverges_silent", "diverges_loud", "inconclusive")}
        prefix = rec["subject"]["id"] + "/"
        for fid in rec["findings"]:
            f = earlier.get(fid)
            if f is None:
                errs.append(f"findings: {fid[:16]} does not resolve to an earlier record")
                continue
            if f["record_kind"] != "finding":
                errs.append(f"findings: {fid[:16]} is a {f['record_kind']}, not a finding")
                continue
            # codex x1 B3: ``claim`` is part of the resolution -- a finding about claim A is never
            # evidence for a summary of claim B on the same path
            for fld in ("producer", "producer_version", "path", "claim", "oracle", "derivation", "class"):
                if f[fld] != rec[fld]:
                    errs.append(f"findings: {fid[:16]} has a different {fld}")
            if STRENGTH_RANK[rec["binding_strength"]] > STRENGTH_RANK[f["binding_strength"]]:
                errs.append(f"findings: {fid[:16]} is {f['binding_strength']}, weaker than the summary's "
                            f"{rec['binding_strength']} (a summary is never stronger than a finding it counts)")
            counted.append(f)
            for fld in ("subject_commit", "implementation"):
                if f["subject"][fld] != rec["subject"][fld]:
                    errs.append(f"findings: {fid[:16]} has a different subject.{fld}")
            if not f["subject"]["id"].startswith(prefix):
                errs.append(f"findings: {fid[:16]} subject.id {f['subject']['id']!r} is not under {prefix!r}")
            key = VERDICT_TALLY.get((f["verdict"], f["divergence"]))
            if key:
                tally[key] += 1
        # D11-B1 + D15: ``counted`` feeds the one independence bound applied after the kind branches
        verdicts = (reg.producers.get(rec["producer"]) or {}).get("finding_verdicts", [])
        for key in ("diverges_silent", "diverges_loud"):
            if tally[key] != c[key]:
                errs.append(f"findings tally {key} = {tally[key]} but counts.{key} = {c[key]}")
        for v in ("refused", "inconclusive", "match"):
            if v in verdicts:
                if tally[v] != c[v]:
                    errs.append(f"findings tally {v} = {tally[v]} but counts.{v} = {c[v]}")
            elif tally[v]:
                errs.append(f"findings hold {tally[v]} {v!r} finding(s) but {v!r} is not in "
                            f"{rec['producer']}'s finding_verdicts")
    elif kind == "waiver":
        w = rec["waiver"]
        if not w["waives"]:
            errs.append("waiver.waives is empty")
        for wid in w["waives"]:
            f = earlier.get(wid)
            if f is None or f["record_kind"] != "finding":
                errs.append(f"waiver.waives: {wid[:16]} does not resolve to an earlier finding")
                continue
            for fld in ("path", "claim", "verdict", "divergence", "derivation", "class"):
                if f[fld] != rec[fld]:
                    errs.append(f"waiver.waives: {wid[:16]} {fld} differs (waived findings must share it)")
            for fld in ("id", "implementation"):
                if f["subject"][fld] != rec["subject"][fld]:
                    errs.append(f"waiver.waives: {wid[:16]} subject.{fld} differs")
        if w["expires"] is not None and w["expires"] < rec["date"]:
            errs.append(f"waiver.expires {w['expires']} is before the waiver's date {rec['date']} "
                        f"(a waiver cannot be written already expired, req 4.3)")
    # D15: ONE bound for every record kind (the schema admits independence on findings and summaries only)
    errs += independence_bound_errors(rec, reg.producers.get(rec["producer"]), counted)
    return errs


def waiver_active(waiver_rec, as_of):
    """req 4.3 (codex x1 S2): a waiver is ACTIVE on evaluation date ``as_of`` iff its ``expires`` is
    null or ``as_of <= expires`` (``expires`` is the last day it holds, inclusive). ``as_of`` is always
    an explicit date (the rendering's evaluation date), never the clock. Dates are strict
    ``YYYY-MM-DD`` (schema format), so string order is date order."""
    exp = waiver_rec["waiver"]["expires"]
    return exp is None or as_of <= exp


def schema_errors(rec, schemas):
    sv = rec.get("schema_version") if isinstance(rec, dict) else None
    if isinstance(sv, bool) or not isinstance(sv, int) or sv not in schemas:
        return [f"schema_version {sv!r} has no schema file"]
    return schemas[sv].errors(rec)


def validate_record(rec, reg, earlier, schemas, scrub=None):
    """Every per-record rule. ``earlier``: {record_id: record} of the lines before this one."""
    errs = schema_errors(rec, schemas)
    if errs:
        return null_spelling_errors(rec) + errs if isinstance(rec, dict) else errs
    errs += value_errors(rec)
    errs += string_errors(rec, scrub)
    if rec.get("record_kind") == "migration":
        # v2 5.9: an operation record carries no producer/subject/path; its rules are tools.evidence.v2's
        rid = record_id(rec)
        if rec["record_id"] != rid:
            errs.append(f"record_id does not recompute (stored {rec['record_id'][:16]}, computed {rid[:16]})")
        return errs
    errs += registry_errors(rec, reg)
    errs += identity_errors(rec)
    if not errs:
        errs += kind_errors(rec, reg, earlier)
    try:
        rid = record_id(rec)
    except UnicodeEncodeError:
        return errs                       # not UTF-8 encodable: string_errors reported it
    if rec["record_id"] != rid:
        errs.append(f"record_id does not recompute (stored {rec['record_id'][:16]}, computed {rid[:16]})")
    return errs


def summary_key(rec):
    """req 5.2: one summary per key. ``claim`` is in the key (codex x1 B3): a path may register several
    claims, and summaries of two claims about one corpus are two facts, not a contradiction."""
    s = rec["subject"]
    return (rec["producer"], rec["producer_version"], s["subject_commit"], canonical(s["implementation"]),
            rec["path"], rec["claim"], s["id"], canonical(rec["oracle"]))


_CLASH_CORE = ("counts", "verdict", "divergence", "findings")


def summary_clash_message(old, new):
    """req 5.2 message split (N-6)."""
    differing = sorted(k for k in set(old) | set(new)
                       if k not in ("record_id", "date") and old.get(k) != new.get(k))
    if any(k in _CLASH_CORE for k in differing):
        return ("contradictory summaries: the summary key is already recorded with different "
                "counts/verdict/findings (a nondeterministic run)")
    if differing == ["detail"]:
        od, nd = old.get("detail") or {}, new.get("detail") or {}
        keys = sorted(k for k in set(od) | set(nd) if od.get(k) != nd.get(k))
        return ("summary key already recorded with equal counts; differs only in detail "
                f"({', '.join(keys)})")
    return ("summary key already recorded with equal counts; differs only in "
            f"{', '.join(differing)}")


def validate_bytes(data, reg, schemas, scrub=None):
    """Validate a whole evidence file (req 8.1 item 1). Returns (errors, records)."""
    errs, records = [], []
    by_id, keys = {}, {}
    if data and not data.endswith(b"\n"):
        errs.append("evidence.jsonl: the last line is not newline-terminated")
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines = lines[:-1]
    for i, raw in enumerate(lines, 1):
        tag = f"line {i}"
        if b"\r" in raw:
            errs.append(f"{tag}: CR byte (CRLF line ending?) -- the file is compared as raw bytes")
            continue
        try:
            rec = parse_line(raw)
        except (ValueError, UnicodeDecodeError) as e:
            errs.append(f"{tag}: not a JSON object line ({e})")
            continue
        if not isinstance(rec, dict):
            errs.append(f"{tag}: not a JSON object")
            continue
        try:
            canon_ok = line_of(rec) == raw + b"\n"
        except UnicodeEncodeError:
            canon_ok = False
        if not canon_ok:
            errs.append(f"{tag}: not in canonical form (sorted keys, no whitespace, UTF-8)")
        rid = rec.get("record_id")
        rerrs = validate_record(rec, reg, by_id, schemas, scrub)
        tag = f"line {i} ({str(rid)[4:16]})"
        errs += [f"{tag}: {m}" for m in rerrs]
        if isinstance(rid, str) and rid in by_id:
            if canon_ok and line_of(by_id[rid]) == raw + b"\n":
                errs.append(f"{tag}: duplicate line (record_id already present; use --merge-from)")
            else:
                errs.append(f"{tag}: record_id already present with different bytes")
            continue
        if not rerrs and rec["record_kind"] == "summary":
            k = summary_key(rec)
            if k in keys:
                errs.append(f"{tag}: {summary_clash_message(keys[k], rec)}")
            else:
                keys[k] = rec
        if isinstance(rid, str):
            by_id[rid] = rec
        records.append(rec)
    return errs, records


def evidence_prefix_errors(old, new, label_old="predecessor", label_new="successor"):
    """Append-only: ``old`` (bytes or None = absent) is a byte-prefix of ``new``."""
    if new is None:
        if old is not None:
            return [f"evidence.jsonl present in {label_old} but absent in {label_new} "
                    f"(present->absent is a deletion)"]
        return []
    old = old or b""
    if new.startswith(old):
        return []
    ol, nl = old.split(b"\n"), new.split(b"\n")
    for i, (a, b) in enumerate(zip(ol, nl), 1):
        if a != b:
            return [f"evidence.jsonl: {label_old} is not a byte-prefix of {label_new} "
                    f"(line {i} differs; the file is append-only)"]
    return [f"evidence.jsonl: {label_old} is not a byte-prefix of {label_new} "
            f"(lines removed; the file is append-only)"]


# ---------------------------------------------------------------- CLI
def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) == 2 and argv[0] == "subjects":
        reg = load_registry(Path.cwd())
        if argv[1] not in reg.producers:
            print(f"core: producer {argv[1]!r} is not registered", file=sys.stderr)
            return 2
        # LF only, never the platform newline: release.sh word-splits this, and a CRLF would leave
        # a trailing CR in every corpus name on Windows.
        sys.stdout.buffer.write("".join(s + "\n" for s in reg.subjects(argv[1])).encode("utf-8"))
        sys.stdout.flush()
        return 0
    print("usage: python -m tools.evidence.core subjects <producer>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
