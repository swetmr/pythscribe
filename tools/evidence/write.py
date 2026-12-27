"""The ONE validating writer of ``assurance/evidence.jsonl`` (D3; req 4.1, 5.2, 8.6).

API::

    from tools.evidence import write
    run = write.SubjectRun.start(binary, root)          # before the first spawn (req 4.1 item 3c)
    recs = [write.finalize(r) for r in findings] + [write.finalize(summary)]
    write.append(recs, subject=run)                      # findings precede their summary
    write.append(recs, mutant=name)                      # a negative-control run: REFUSED (R4-S4)
    eng = write.EngineRun.start(root, "numba", [python], "udfs/requirements.lock")   # third-party arm
    write.append(third_party_recs, subject=eng)

The writer fills ``schema_version``, ``record_id``, the reserved null hashes (and
``date`` if absent), then enforces req 4.1: ``producer_version == HEAD``, the tracked
tree clean except the exempt set, per-path ``subject_binding`` (``binary``: the
``build-info`` stamp of the binary that ran; ``tree``: HEAD itself; ``third-party``: the
engine's probed version + the committed environment lock, codex x1 B1), and it
validates the WHOLE batch against the file plus the batch through
``tools.evidence.core`` before one locked, fsynced, all-or-nothing append. A record
whose id is already present is a no-op; a summary-key clash is refused. An active
negative-control mutant (the ``mutant=`` keyword, or ``SubjectRun.mutant``) is refused
first, for every producer (r1 S-5).

CLI::

    python -m tools.evidence.write --preflight          # writes nothing (req 8.6 step 2)
    python -m tools.evidence.write --merge-from <ref>   # req 5.2 (moves committed lines only)
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from tools.evidence import core, scrub as scrub_mod


class WriteRefused(RuntimeError):
    """The writer refused; nothing was written."""


def repo_root(start=None):
    return Path(core.git_text(start or Path.cwd(), "rev-parse", "--show-toplevel"))


def head(root):
    return core.git_text(root, "rev-parse", "HEAD")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class SubjectRun:
    """The binding of a run to the binary it spawned (req 4.1 item 3/4). Create it with
    ``SubjectRun.start`` BEFORE the first spawn. ``mutant`` is set by a producer that ran
    a negative-control mutant: the writer then refuses (R4-S4). A producer without a
    SubjectRun passes ``append(..., mutant=...)`` instead (r1 S-5)."""
    argv: tuple
    binary: str
    head_at_start: str
    binary_sha256: str
    mutant: str | None = None

    @classmethod
    def start(cls, binary, root, argv=None, mutant=None):
        binary = str(binary)
        return cls(tuple(argv or [binary]), binary, head(root), sha256_file(binary), mutant)


@dataclass(frozen=True)
class EngineRun:
    """The binding of a third-party arm to the engine that ran (req 4.1 item 4b; codex x1 B1). Create it
    with ``EngineRun.start`` BEFORE the first engine call. ``argv`` is the interpreter that ran the
    engine (the writer probes the installed version through it); ``lock`` is the repo-relative,
    committed environment lock whose bytes must be unchanged since the start."""
    engine: str
    argv: tuple
    lock: str
    lock_sha256: str
    head_at_start: str
    mutant: str | None = None

    @classmethod
    def start(cls, root, engine, argv, lock, mutant=None):
        return cls(engine, tuple(str(a) for a in argv), str(lock), sha256_file(Path(root) / lock), head(root),
                   mutant)


def cargo_version_at(root, rev):
    raw = core.show_bytes(root, rev, "Cargo.toml")
    if raw is None:
        raise WriteRefused(f"no Cargo.toml at {rev[:12]}")
    doc = tomllib.loads(raw.decode("utf-8"))
    v = (doc.get("workspace", {}).get("package", {}) or {}).get("version") or doc.get("package", {}).get("version")
    if not isinstance(v, str):
        raise WriteRefused(f"Cargo.toml at {rev[:12]} has no [workspace.package] version")
    return v


def tag_commit(root, tag):
    r = core.git(root, "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}", check=False)
    return r.stdout.decode().strip() if r.returncode == 0 else None


def derive_identity(root, cargo_version, commit):
    """The tag rule (req 4), through the ONE authority ``core.derive_identity`` (the dev
    validator calls the same function): tag v<version> at commit -> (version, release=version);
    otherwise (<version>+g<12hex>, None)."""
    return core.derive_identity(cargo_version, commit, lambda t: tag_commit(root, t))


def tree_clean_errors(root):
    """req 4.1 item 5: the tracked tree is clean except EVIDENCE, REPORT.md and the
    directory-prefix exempt trees tools/compiler_kg/ and traces/."""
    out = core.git(root, "status", "--porcelain=v1", "-z", "--untracked-files=no").stdout
    fields = out.split(b"\0")
    paths, i = [], 0
    while i < len(fields):
        f = fields[i]
        if not f:
            i += 1
            continue
        xy, p = f[:2].decode(), f[3:].decode("utf-8", "replace")
        paths.append(p)
        if "R" in xy or "C" in xy:
            i += 1
            if i < len(fields) and fields[i]:
                paths.append(fields[i].decode("utf-8", "replace"))
        i += 1
    bad = [p for p in paths
           if p not in core.TREE_CLEAN_EXEMPT_FILES
           and not any(p.startswith(d) for d in core.TREE_CLEAN_EXEMPT_DIRS)]
    if bad:
        return [f"tree not clean: {', '.join(sorted(bad)[:10])} (commit first; producer_version must "
                f"name exactly what ran)"]
    return []


def build_info(argv, timeout=None, run=None):
    """The canonical v1 build-info stamp printed by ``argv + ["build-info"]``. ``run`` (default
    ``subprocess.run``) starts the process; the fixture selftest passes the Windows start rule here. The deadline
    (default ``core.HANG_GUARD_S``, read now) only refuses a binary that never answers: the stamp is judged by its
    content, never by how fast a loaded host started the process."""
    if timeout is None:
        timeout = core.HANG_GUARD_S
    try:
        if run is None:
            r = subprocess.run([*argv, "build-info"], capture_output=True, timeout=timeout)
        else:
            r = run([*argv, "build-info"], timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise WriteRefused(f"stamp: build-info failed to run ({e})")
    if r.returncode != 0:
        raise WriteRefused(f"stamp: build-info exited {r.returncode}")
    out = r.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
    lines = [ln for ln in out.split("\n") if ln]
    if len(lines) != 1:
        raise WriteRefused("stamp: build-info must print exactly one line")
    try:
        info = json.loads(lines[0])
    except ValueError:
        raise WriteRefused("stamp: build-info output is not JSON")
    if (not isinstance(info, dict) or sorted(info) != ["commit", "dirty", "name", "schema", "version"]
            or core.canonical(info).decode() != lines[0] or info["schema"] != 1 or info["name"] != "pythscribe"):
        raise WriteRefused("stamp: build-info output is not the canonical v1 stamp")
    return info


def _norm(p):
    return os.path.normcase(os.path.realpath(p))


def check_binary_subject(root, subject, recs, reg, run=None):
    """req 4.1 item 4 for a `binary` path with a pythscribe subject (``run``: see ``build_info``)."""
    if not isinstance(subject, SubjectRun):
        raise WriteRefused("stamp: a binary-bound pythscribe record needs subject=SubjectRun(...) "
                           "(the build that ran), got none")
    if [_norm(a) for a in subject.argv] != [_norm(subject.binary)]:
        raise WriteRefused("stamp: SubjectRun.argv must equal [binary] (the file whose build-info is "
                           "queried is the file whose sha256 is checked)")
    info = build_info([os.path.realpath(subject.argv[0])], run=run)
    h = head(root)
    if info["commit"] == "unknown":
        raise WriteRefused("stamp: the binary's commit is 'unknown' (built outside a git checkout)")
    if info["dirty"] is not False:
        raise WriteRefused("stamp: the binary was built from a dirty tree")
    if info["commit"] != h:
        raise WriteRefused(f"stamp: the binary's commit {info['commit'][:12]} != HEAD {h[:12]}")
    if subject.head_at_start != h:
        raise WriteRefused(f"stamp: HEAD moved during the run ({subject.head_at_start[:12]} -> {h[:12]})")
    if sha256_file(subject.binary) != subject.binary_sha256:
        raise WriteRefused("stamp: the binary's bytes changed since the run started")
    version, release = derive_identity(root, info["version"], info["commit"])
    for r in recs:
        s = r["subject"]
        if s["subject_commit"] != info["commit"] or r["producer_version"] != info["commit"]:
            raise WriteRefused(f"stamp: record subject_commit/producer_version != the stamp {info['commit'][:12]}")
        if s["implementation"]["version"] != version or s["release"] != release:
            raise WriteRefused(f"stamp: implementation.version/release must be derived from the stamp "
                               f"({version!r}, {release!r}), got ({s['implementation']['version']!r}, "
                               f"{s['release']!r})")


def engine_info(root, argv, engine, timeout=None):
    """The installed version of ``engine`` under the interpreter ``argv`` (tools.evidence.engine_probe). The
    deadline: as ``build_info``'s (``core.HANG_GUARD_S``, read now)."""
    if timeout is None:
        timeout = core.HANG_GUARD_S
    try:
        r = subprocess.run([*argv, "-m", "tools.evidence.engine_probe", engine], cwd=str(root),
                           capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise WriteRefused(f"engine: the version probe failed to run ({e})")
    if r.returncode != 0:
        raise WriteRefused(f"engine: the version probe exited {r.returncode}")
    lines = [ln for ln in r.stdout.decode("utf-8", "replace").replace("\r\n", "\n").split("\n") if ln]
    try:
        info = json.loads(lines[0]) if len(lines) == 1 else None
    except ValueError:
        info = None
    if (not isinstance(info, dict) or sorted(info) != ["name", "version"] or info["name"] != engine
            or not isinstance(info["version"], str) or core.canonical(info).decode() != lines[0]):
        raise WriteRefused("engine: the version probe must print exactly one canonical "
                           '{"name":<engine>,"version":<v>} line')
    return info


def check_third_party_subject(root, subject, recs):
    """req 4.1 item 4b: a third-party record's identity is DERIVED -- engine name + the probed installed
    version + producer_version (== HEAD, checked by append) + the committed environment lock -- and
    subject_commit stays null (Q3). Nothing about a pyths build is read or accepted."""
    if not isinstance(subject, EngineRun):
        raise WriteRefused("engine: a third-party-bound record needs subject=EngineRun(...) (the engine "
                           "that ran), got " + (type(subject).__name__ if subject is not None else "none"))
    h = head(root)
    if subject.head_at_start != h:
        raise WriteRefused(f"engine: HEAD moved during the run ({subject.head_at_start[:12]} -> {h[:12]})")
    committed = core.show_bytes(root, "HEAD", subject.lock)
    if committed is None:
        raise WriteRefused(f"engine: the environment lock {subject.lock} is not committed at HEAD")
    wt = Path(root) / subject.lock
    if not wt.is_file() or wt.read_bytes() != committed:
        raise WriteRefused(f"engine: the environment lock {subject.lock} differs from HEAD")
    if hashlib.sha256(committed).hexdigest() != subject.lock_sha256:
        raise WriteRefused(f"engine: the environment lock {subject.lock} changed since the run started")
    info = engine_info(root, subject.argv, subject.engine)
    errs = core.lock_pin_errors(committed, info["name"], info["version"])
    if errs:
        raise WriteRefused(f"engine: {errs[0]} (the probed engine is {info['name']} {info['version']})")
    want = {"name": info["name"], "version": info["version"]}
    for r in recs:
        s = r["subject"]
        if s["implementation"] != want:
            raise WriteRefused(f"engine: implementation {s['implementation']} must be derived from the probe "
                               f"({want}), never typed")
        if s["subject_commit"] is not None or s["release"] is not None:
            raise WriteRefused("engine: a third-party record carries subject_commit null and release null")
        d = r.get("detail") or {}
        if d.get("env_lock") != subject.lock or d.get("env_lock_sha256") != subject.lock_sha256:
            raise WriteRefused("engine: detail.env_lock/env_lock_sha256 must name the run's committed lock")


def check_tree_subject(root, recs):
    h = head(root)
    version, release = derive_identity(root, cargo_version_at(root, h), h)
    for r in recs:
        s = r["subject"]
        if not (s["subject_commit"] == r["producer_version"] == h):
            raise WriteRefused("tree subject: subject_commit == producer_version == HEAD is required")
        if s["implementation"]["version"] != version or s["release"] != release:
            raise WriteRefused(f"tree subject: implementation.version/release must be derived from "
                               f"Cargo.toml at HEAD ({version!r}, {release!r})")


def finalize(rec, today=None):
    """Fill schema_version, the reserved hashes, date (if absent) and record_id."""
    r = dict(rec)
    r["schema_version"] = 1
    r["record_hash"] = None
    r["prev_hash"] = None
    r.setdefault("date", today or datetime.date.today().isoformat())
    r["record_id"] = core.record_id(r)
    return r


class _Lock:
    def __init__(self, root):
        self.path = Path(root) / core.LOCKFILE

    def __enter__(self):
        try:
            self.fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise WriteRefused(f"lock held: {core.LOCKFILE} exists (another writer is running, or a "
                               f"crashed one left it: remove it after checking)")
        return self

    def __exit__(self, *exc):
        os.close(self.fd)
        try:
            self.path.unlink()
        except OSError:
            pass


def _load_context(root):
    reg = core.load_registry(root)
    schemas = core.schema_versions(root)
    try:
        sc = scrub_mod.load(root)
    except scrub_mod.ScrubError as e:
        raise WriteRefused(str(e))
    return reg, schemas, sc


def active_mutant(subject, mutant):
    """R4-S4 / r1 S-5: the negative-control mutant a producer declares, from EITHER source -- the
    ``mutant=`` keyword of ``append`` (every producer: tree-bound, third-party, no SubjectRun) or a
    ``SubjectRun(mutant=...)``. One function, so no producer path can skip it."""
    return mutant or (subject.mutant if isinstance(subject, (SubjectRun, EngineRun)) else None)


def refuse_active_mutant(subject, mutant):
    """R4-S4: THE refusal of an active negative-control mutant, for every producer and every schema version."""
    m = active_mutant(subject, mutant)
    if m:
        raise WriteRefused(f"mutant active: emit refused ({m}); a negative-control run "
                           f"never writes evidence")


def append(records, *, subject=None, root=None, mutant=None):
    """Validate the whole batch and append it atomically. Returns (appended_ids, skipped_ids).
    Raises WriteRefused (nothing written) on any violation. ``mutant``: the active
    negative-control mutant of the producer's run (any producer, with or without a SubjectRun);
    when set, the writer refuses before reading or writing anything (R4-S4)."""
    refuse_active_mutant(subject, mutant)
    root = Path(root) if root is not None else repo_root()
    if cutover_at_head(root):
        return append_v2(records, subject=subject, root=root, mutant=mutant)
    try:
        reg, schemas, sc = _load_context(root)
    except (core.RegistryError, OSError, ValueError) as e:
        raise WriteRefused(f"registry/schema: {e}")
    try:
        recs = [finalize(r) if "record_id" not in r else dict(r) for r in records]
        for r in recs:
            if r.get("record_id") != core.record_id(r):
                raise WriteRefused("a record's record_id does not recompute")
            core.line_of(r)
    except UnicodeEncodeError:
        raise WriteRefused("lone surrogate: a string is not UTF-8 encodable (canonical form)")
    except (TypeError, ValueError, AttributeError) as e:
        raise WriteRefused(f"not a JSON record: {e}")
    h = head(root)
    errs = tree_clean_errors(root)
    if errs:
        raise WriteRefused(errs[0])
    for r in recs:
        if r.get("producer_version") != h:
            raise WriteRefused(f"producer_version {str(r.get('producer_version'))[:12]} != HEAD {h[:12]}")
    path = root / core.EVIDENCE
    existing = path.read_bytes() if path.exists() else b""
    errs, prior = core.validate_bytes(existing, reg, schemas, sc)
    if errs:
        raise WriteRefused("the existing evidence file is RED; refusing to append: " + errs[0])
    present = {p["record_id"]: p for p in prior}
    keys = {core.summary_key(p): p for p in prior if p["record_kind"] == "summary"}
    new, skipped = [], []
    for r in recs:
        if r["record_id"] in present:
            skipped.append(r["record_id"])
            continue
        if r.get("record_kind") == "summary":
            try:
                k = core.summary_key(r)
            except (KeyError, TypeError, AttributeError):
                k = None                          # malformed: validate_bytes below reports it
            if k is not None and k in keys:
                raise WriteRefused(core.summary_clash_message(keys[k], r))
            if k is not None:
                keys[k] = r
        present[r["record_id"]] = r
        new.append(r)
    blob = b"".join(core.line_of(r) for r in new)
    errs, _ = core.validate_bytes(existing + blob, reg, schemas, sc)
    if errs:
        raise WriteRefused("; ".join(errs))
    if not new:
        return [], skipped
    # per-path subject binding (req 4.1 item 4); the batch is schema/registry-valid here. EVERY record
    # is routed to exactly one identity check by its path's binding -- none is skipped (codex x1 B1: a
    # third-party record on a `binary` path used to fall through every identity check).
    _check_binding(root, subject, new, reg)
    with _Lock(root):
        if (path.read_bytes() if path.exists() else b"") != existing:
            raise WriteRefused("evidence.jsonl changed during validation; re-run")
        with open(path, "ab") as f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
    return [r["record_id"] for r in new], skipped


def preflight(root=None):
    """req 8.6 step 2: HEAD resolves, the tree is clean, the registry/scrub/evidence load
    GREEN. Writes nothing. Returns a list of errors."""
    root = Path(root) if root is not None else repo_root()
    errs = []
    try:
        h = head(root)
    except core.GitError as e:
        return [f"HEAD does not resolve ({e})"]
    if cutover_at_head(root):
        errs += tree_clean_v2(root)
        _, perrs = pending_state(root, "evidence")
        errs += perrs
        try:
            data = (root / core.EVIDENCE).read_bytes() if (root / core.EVIDENCE).exists() else b""
            rep, _, _, _ = _ledger_check(root, data)
            errs += rep.lines()[:5]
        except (WriteRefused, core.RegistryError, OSError, ValueError) as e:
            errs.append(str(e))
        if not errs:
            print(f"evidence-write: preflight GREEN at {h[:12]} (v2: tree clean outside O_w, pending delta valid, "
                  f"ledger OK)")
        return errs
    errs += tree_clean_errors(root)
    try:
        reg, schemas, sc = _load_context(root)
        data = (root / core.EVIDENCE).read_bytes() if (root / core.EVIDENCE).exists() else b""
        verrs, _ = core.validate_bytes(data, reg, schemas, sc)
        errs += verrs[:5]
    except (WriteRefused, core.RegistryError, OSError, ValueError) as e:
        errs.append(str(e))
    if not errs:
        print(f"evidence-write: preflight GREEN at {h[:12]} (tree clean, registry/scrub/evidence OK)")
    return errs


def merge_from(ref, root=None):
    """req 5.2: start from the first parent's bytes, append (in <ref>'s order) each line of
    <ref>:EVIDENCE whose record_id is absent; each line must be byte-identical to a line
    committed at <ref>; re-validate the whole result."""
    root = Path(root) if root is not None else repo_root()
    merging = core.git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).returncode == 0
    parents = core.git_text(root, "rev-list", "--parents", "-n", "1", "HEAD").split()
    base_rev = "HEAD" if merging or len(parents) < 3 else "HEAD^1"
    base = core.show_bytes(root, base_rev, core.EVIDENCE) or b""
    theirs = core.show_bytes(root, ref, core.EVIDENCE) or b""
    reg, schemas, sc = _load_context(root)
    errs, base_recs = core.validate_bytes(base, reg, schemas, sc)
    if errs:
        raise WriteRefused(f"{base_rev}:{core.EVIDENCE} is RED: {errs[0]}")
    errs, their_recs = core.validate_bytes(theirs, reg, schemas, sc)
    if errs:
        raise WriteRefused(f"{ref}:{core.EVIDENCE} is RED: {errs[0]}")
    have = {r["record_id"] for r in base_recs}
    out = base
    moved = 0
    for r in their_recs:
        if r["record_id"] in have:
            continue
        out += core.line_of(r)          # byte-identical to the committed line (canonical)
        have.add(r["record_id"])
        moved += 1
    idx_out = None
    if core.show_bytes(root, base_rev, v2.SCHEMA_V2) is not None or core.show_bytes(root, ref, v2.SCHEMA_V2) is not None:
        # v2 (INV-24, INV-30): the closure index merges by the same rule -- the first parent's bytes, then the other
        # branch's lines it lacks, in their order (identical entries once); the content-addressed files arrive
        # through git's own merge (identical names are identical bytes)
        ib = core.show_bytes(root, base_rev, closure.INDEX) or b""
        it = core.show_bytes(root, ref, closure.INDEX) or b""
        seen = {ln for ln in ib.split(b"\n") if ln}
        idx_out = ib
        for ln in [x for x in it.split(b"\n") if x]:
            if ln not in seen:
                idx_out += ln + b"\n"
                seen.add(ln)
        rep, _, _ = v2.validate_ledger(root, "dev", out, reg, schemas, sc, extra_index=idx_out)
        if rep.items:
            raise WriteRefused(f"merged result is RED: {rep.lines()[0]}")
    else:
        errs, _ = core.validate_bytes(out, reg, schemas, sc)
        if errs:
            raise WriteRefused(f"merged result is RED: {errs[0]}")
    (root / core.EVIDENCE).write_bytes(out)
    if idx_out is not None:
        (root / closure.INDEX).parent.mkdir(parents=True, exist_ok=True)
        (root / closure.INDEX).write_bytes(idx_out)
    print(f"evidence-write: merged {moved} line(s) from {ref} onto {base_rev}")
    return moved


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if argv == ["--preflight"]:
            errs = preflight()
            for e in errs:
                print(f"evidence-write: preflight RED: {e}", file=sys.stderr)
            return 1 if errs else 0
        if len(argv) == 2 and argv[0] == "--merge-from":
            merge_from(argv[1])
            return 0
        if argv == ["--migrate"]:
            n = migrate()
            print(f"evidence-write: migration mode wrote {n} migration record(s) (pending; publish next)")
            return 0
        if argv[:1] == ["--publish"] and len(argv) <= 2:
            paths = publish(message=argv[1] if len(argv) == 2 else "evidence: publish")
            print(f"evidence-write: published {len(paths)} path(s)")
            return 0
        if argv == ["--publish-repair"]:
            paths = publish(repair=True)
            print(f"evidence-write: repaired {len(paths)} path(s)")
            return 0
        if argv == ["--discard"]:
            paths = discard()
            print(f"evidence-write: discarded {len(paths)} path(s)")
            return 0
    except WriteRefused as e:
        print(f"evidence-write: REFUSED: {e}", file=sys.stderr)
        return 1
    print("usage: python -m tools.evidence.write --preflight | --merge-from <ref> | --migrate | --publish [MSG] | "
          "--publish-repair | --discard", file=sys.stderr)
    return 2



# ================================================================ v2 (spec 19-11-26-lib-evidence-schema)
from tools.evidence import closure, v2  # noqa: E402  (v2 imports core; core imports v2 lazily)

#: Draft keys a producer may NOT type (the writer derives them; INV-5, INV-18, INV-17, INV-25).
DERIVED_KEYS = ("severity", "origin", "record_id", "schema_version", "record_hash", "prev_hash")


def cutover_at_head(root):
    """The v2 cutover marker: the v2 schema is committed at HEAD."""
    return core.show_bytes(root, "HEAD", v2.SCHEMA_V2) is not None


def tree_clean_v2(root):
    """v1's clean-tree rule outside O_w (REPORT.md, tools/compiler_kg/, traces/ exempt as in v1); inside O_w the
    pending-delta rule decides (INV-30)."""
    out = core.git(root, "status", "--porcelain=v1", "-z", "--untracked-files=no").stdout
    bad = []
    for f in [x for x in out.split(b"\0") if x]:
        p = f[3:].decode("utf-8", "replace")
        if closure.in_ow(p) or p == core.REPORT or any(p.startswith(d) for d in core.TREE_CLEAN_EXEMPT_DIRS):
            continue
        bad.append(p)
    if bad:
        return [f"tree not clean: {', '.join(sorted(bad)[:10])} (commit first; producer_version must name exactly "
                f"what ran)"]
    return []


def tree_clean(root):
    """The ONE clean-tree rule a producer asks before it emits. Once the v2 cutover is committed at HEAD it is
    the writer's own v2 rule: a pending delta inside O_w is the writer's output (at a release cut, the records
    of the corpus emitted just before this one), never a reason to refuse. Before the cutover it is v1's rule."""
    root = Path(root)
    return tree_clean_v2(root) if cutover_at_head(root) else tree_clean_errors(root)


def _builder(root):
    def b(commit, path, pid, version):
        return closure.build_entry(root, commit, path, pid, version)
    return b


def _ledger_check(root, data, builder=None, extra_index=None, envelopes=()):
    reg, schemas, sc = _load_context(root)
    rep, records, ck = v2.validate_ledger(root, "dev", data, reg, schemas, sc, builder=builder,
                                          extra_index=extra_index,
                                          extra_envelopes={closure.sha256(b): b for b in envelopes})
    return rep, records, ck, reg


class Pending:
    """The ONE checked pending state (INV-30): the delta's mode (derived from the tree), its pending records and
    EVERY error that bears on publishing it: every ledger-validation reason of the working-tree ledger and the
    delta rule of that mode. Every publication path and the writer's precondition consume it; none reads a mode
    or a subset of the errors on its own."""

    def __init__(self, mode, records, errors, empty):
        self.mode, self.records, self.errors, self.empty = mode, records, errors, empty


def check_pending(root, require=None):
    """``require``: the mode the caller needs the delta to be in (the evidence writer needs ``evidence``); a
    delta in another mode is an error naming it."""
    d = closure.Delta(root)
    if d.empty():
        return Pending("evidence", [], [], True)
    errs = []
    try:
        rep, _, ck, _ = _ledger_check(root, d.wt_ledger)
    except (WriteRefused, core.RegistryError, OSError, ValueError) as e:
        return Pending("evidence", [], [f"the working-tree ledger cannot be validated: {e}"], False)
    errs += [f"ledger: {m}" for m in rep.lines()]
    mode, pending, derived = closure.pending_derivation(root, ck, d)
    if mode == "merge":
        errs.append("a merge is in progress: the merge commit publishes the merged outputs (merge mode)")
    else:
        errs += closure.delta_errors(root, mode, pending, derived, head(root), delta=d)
    if require is not None and mode != require:
        errs.insert(0, "pending record not written in evidence mode at HEAD" if require == "evidence"
                    else f"{require} mode needs the delta in {require} mode, it is in {mode} mode")
    return Pending(mode, pending, errs, False)


def pending_state(root, mode):
    """(pending records, errors) of the working tree's delta for a writer in ``mode`` (INV-30)."""
    if mode in ("migration", "merge"):
        return ([], []) if closure.Delta(root).empty() else ([], [f"{mode} requires an empty pending delta"])
    p = check_pending(root, require=mode)
    return p.records, p.errors


def _store_external(root, rec, lookups, h, origin):
    """Build the record's external entries from the recording client's observations (INV-29): stamp each
    envelope's execution header, derive the request from the in-force rule, classify (never typed)."""
    pol = v2.Policies(v2.load_json_bytes((Path(root) / v2.POLICIES).read_bytes()))
    pp = f"{rec['producer']}/{rec['path']}"
    entries, files = [], []
    for lk in lookups:
        svc, obs = lk["service"], lk["observation"]
        ver = v2.in_force_version(pol.lookups, pp, svc)
        if ver is None:
            raise WriteRefused(f"no lookup rule registered for {pp} {svc}: a producer without one makes no lookup")
        rule = pol.lookups[pp][svc][str(ver)]
        want = v2.derive_request(rule, rec)
        rq = obs.get("request") or {}
        if rq.get("canonical") != want or rq.get("service") != svc:
            raise WriteRefused("observation request differs from the entry's request")
        env = {"execution": {"commit": h, "origin": origin, "path": rec["path"], "producer": rec["producer"]},
               **{k: obs[k] for k in ("observed_at", "request", "response", "transport")}}
        shape = v2.envelope_shape_errors(env)
        if shape:
            raise WriteRefused(f"observation is not a recorded envelope: {shape[0][1]}")
        cls = pol.get("classifications", rule["classification"]["id"], rule["classification"]["version"])
        data = closure.stored_bytes(env)
        eh = closure.sha256(data)
        e = {"classification": rule["classification"], "envelope_ref": f"{closure.EXT_DIR}/{eh}",
             "envelope_sha256": eh, "lookup": {"version": ver}, "observed_at": obs["observed_at"],
             "outcome": v2.classify(cls, env), "request": want, "service": svc}
        e["id"] = v2.ext_id(e)
        entries.append(e)
        files.append(data)
    return v2.as_set(entries), files


def _resolve_placeholders(r, batch_ids):
    """``@<n>`` in a link field names the n-th record of this batch (its id is computed by the writer, so a
    producer cannot type it): findings, establishes, guarantee.supported_by, establishing[].produced_by."""
    def sub(x):
        if isinstance(x, str) and x.startswith("@") and x[1:].isdigit():
            n = int(x[1:])
            if n >= len(batch_ids):
                raise WriteRefused(f"placeholder {x} names no earlier record of the batch")
            return batch_ids[n]
        return x
    for f in ("findings", "establishes"):
        if isinstance(r.get(f), list):
            r[f] = sorted(sub(x) for x in r[f])
    if isinstance(r.get("guarantee"), dict) and isinstance(r["guarantee"].get("supported_by"), list):
        r["guarantee"] = dict(r["guarantee"], supported_by=sorted(sub(x) for x in r["guarantee"]["supported_by"]))
    if isinstance(r.get("establishing"), list):
        r["establishing"] = [dict(x, produced_by=sub(x.get("produced_by"))) if isinstance(x, dict) and "produced_by" in x
                             else x for x in r["establishing"]]


def _prepare_v2(root, draft, h, origin, reg, batch_ids=()):
    """A draft -> a v2 record without severity (filled after the policy pass)."""
    if draft.get("schema_version") == 1:
        raise WriteRefused("v1 write after cutover: the writer writes only schema_version 2")
    for k in DERIVED_KEYS:
        if k in draft and not (k == "schema_version" and draft[k] == 2):
            if k == "schema_version" and draft[k] == 1:
                raise WriteRefused("v1 write after cutover: the writer writes only schema_version 2")
            raise WriteRefused(f"writer refuses a typed {k} (it is derived, never accepted)")
    r = {k: v for k, v in draft.items() if not k.startswith("_")}
    if r.get("record_kind") == "migration":
        raise WriteRefused("migration record outside migration mode")
    _resolve_placeholders(r, list(batch_ids))
    lookups = draft.get("_lookups") or []
    ext, files = _store_external(root, r, lookups, h, origin) if lookups else ([], [])
    r["external"] = ext
    ids = [e["id"] for e in ext]
    sc = dict(r.get("scope") or {})
    if lookups or "external" not in sc:
        sc["external"] = sorted(ids)
    r["scope"] = sc
    est = []
    for x in r.get("establishing") or []:
        x = dict(x)
        if x.get("form") == "external" and isinstance(x.get("ref"), dict) and "lookup" in x["ref"]:
            x["ref"] = ext[[e["request"] for e in ext].index(x["ref"]["lookup"])]["id"] \
                if x["ref"]["lookup"] in [e["request"] for e in ext] else None
        est.append(x)
    r["establishing"] = v2.as_set(est)
    asm_raw = core.show_bytes(root, "HEAD", v2.ASSUMPTIONS)
    av = v2.load_json_bytes(asm_raw).get("assumptions_version") if asm_raw else v2.NONE
    rp = dict(r.get("repro") or {})
    rp.update({"analyser": h, "rules": {"registry_version": reg.version, "assumptions_version": av},
               "policy": dict(v2.POLICY_1), "external": sorted(ids)})
    r["repro"] = rp
    r["origin"] = origin
    r["schema_version"] = 2
    r["record_hash"] = None
    r["prev_hash"] = None
    r.setdefault("date", datetime.date.today().isoformat())
    return r, files


def _derive_severity(ck, rec):
    """The registered policy's level for ``rec`` given the earlier records (INV-5: computed, never typed)."""
    saved, ck.rep = ck.rep, v2.Reporter()
    tmp = dict(rec, severity={"level": "info", "policy": dict(v2.POLICY_1)})
    tmp["record_id"] = core.record_id(tmp)
    try:
        ck.cur = tmp
        ck.reader.owner = tmp["record_id"]
        ck.check_v2(tmp)
        lv = ck.level.get(tmp["record_id"], "advisory")
    finally:
        for d in (ck.level, ck.effset, ck.unk):
            d.pop(tmp["record_id"], None)
        ck.rep, ck.cur = saved, None
    return {"level": lv, "policy": dict(v2.POLICY_1)}


def append_v2(records, *, subject=None, root=None, mutant=None, dry=False):
    """The v2 writer, evidence mode (requirements 5, 6.2, 6.4). Returns (appended_ids, skipped_ids); with
    ``dry`` it validates exactly as for a write and returns the records it would append, writing nothing."""
    refuse_active_mutant(subject, mutant)
    root = Path(root) if root is not None else repo_root()
    try:
        reg, schemas, sc = _load_context(root)
    except (core.RegistryError, OSError, ValueError) as e:
        raise WriteRefused(f"registry/schema: {e}")
    h = head(root)
    errs = tree_clean_v2(root)
    if errs:
        raise WriteRefused(errs[0])
    ign = closure.ignored_ow(root)
    if ign:
        raise WriteRefused(f"evidence output path matched by an ignore rule: {', '.join(ign)}")
    pending, perrs = pending_state(root, "evidence")
    if perrs:
        raise WriteRefused(perrs[0])
    marker = v2.read_marker(root)
    origin = v2.derive_origin(marker)
    for r in records:
        if r.get("record_kind") == "migration":
            raise WriteRefused("migration record outside migration mode")
        if r.get("producer_version") != h:
            raise WriteRefused(f"producer_version {str(r.get('producer_version'))[:12]} != HEAD {h[:12]}")
    path = root / core.EVIDENCE
    existing = path.read_bytes() if path.exists() else b""
    wt_index = closure.read_index(root)
    rep, prior, ck, _ = _ledger_check(root, existing, builder=_builder(root))
    if rep.items:
        raise WriteRefused("the existing evidence file is RED; refusing to append: " + rep.lines()[0])
    present = {p["record_id"] for p in prior}
    if (Path(root) / ".git" / "EVIDENCE_MUTATED_COPY").exists():
        raise WriteRefused("writer invoked on a mutated copy (a mutated-copy tree is never written)")
    new, skipped, files, batch_ids = [], [], [], []
    try:
        for i, d in enumerate(records):
            r, fs = _prepare_v2(root, d, h, origin, reg, batch_ids)
            ck.extra_envelopes.update({closure.sha256(b): b for b in fs})
            r["severity"] = _derive_severity(ck, r)
            r["record_id"] = core.record_id(r)
            core.line_of(r)
            batch_ids.append(r["record_id"])
            if r["record_id"] in present:
                skipped.append(r["record_id"])
                continue
            present.add(r["record_id"])
            files += fs
            ck.extra_envelopes.update({closure.sha256(b): b for b in fs})
            ck.record(len(prior) + len(new), r)
            new.append(r)
    except UnicodeEncodeError:
        raise WriteRefused("lone surrogate: a string is not UTF-8 encodable (canonical form)")
    except (TypeError, ValueError, AttributeError, KeyError) as e:
        raise WriteRefused(f"not a v2 draft: {e}")
    if not new:
        return [], skipped
    # the whole file plus the batch, through the one authority, with the closure the batch needs
    blob = b"".join(core.line_of(r) for r in new)
    have_keys = {closure.entry_key(e) for e in closure.parse_index(wt_index)[0]}
    rep, _, ck2, _ = _ledger_check(root, existing + blob, builder=_builder(root), envelopes=files)
    if rep.items:
        raise WriteRefused("; ".join(rep.lines()[:6]))
    added = [(e, pb) for e, pb in ck2.reader.new if closure.entry_key(e) not in have_keys]
    scrub_re = sc
    for e, pb in added:
        if pb is not None and scrub_re is not None and scrub_re.search(pb.decode("utf-8", "replace")):
            raise WriteRefused(f"scrub term in a closure projection ({e['path']}@{e['commit'][:12]})")
    _check_binding(root, subject, new, reg)
    if dry:
        return new
    _commit_outputs(root, existing, wt_index, blob, added, files)
    return [r["record_id"] for r in new], skipped


def _check_binding(root, subject, new, reg):
    """THE per-path subject binding (req 4.1 item 4) for every schema version: EVERY record is routed to exactly
    one identity check by its path's binding -- none is skipped (codex x1 B1: a third-party record on a `binary`
    path used to fall through every identity check)."""
    binary_recs, tree_recs, engine_recs = [], [], []
    for r in new:
        b = reg.producers[r["producer"]]["paths"][r["path"]]["subject_binding"]
        is_py = r["subject"]["implementation"]["name"] == "pythscribe"
        if b in ("binary", "tree") and not is_py:
            raise WriteRefused(f"a {b}-bound path carries only pythscribe subjects (a third-party engine "
                               f"is recorded on a 'third-party' path)")
        if b == "third-party" and is_py:
            raise WriteRefused("a third-party-bound path cannot carry a pythscribe subject (it would skip "
                               "the build stamp)")
        {"binary": binary_recs, "tree": tree_recs, "third-party": engine_recs}[b].append(r)
    if binary_recs and engine_recs:
        raise WriteRefused("one batch, one run: a pyths build and a third-party engine cannot share a batch")
    if binary_recs:
        check_binary_subject(root, subject, binary_recs, reg)
    if tree_recs:
        check_tree_subject(root, tree_recs)
    if engine_recs:
        check_third_party_subject(root, subject, engine_recs)



def _commit_outputs(root, existing, wt_index, blob, added, files):
    """One locked write: content-addressed files first (verified, never rewritten), then the index, then the
    ledger (each all-or-nothing)."""
    path = Path(root) / core.EVIDENCE
    with _Lock(root):
        if (path.read_bytes() if path.exists() else b"") != existing or closure.read_index(root) != wt_index:
            raise WriteRefused("evidence outputs changed during validation; re-run")
        try:
            for _, pb in added:
                if pb is not None:
                    closure.write_content_file(root, closure.PROJ_DIR, pb)
            for data in files:
                closure.write_content_file(root, closure.EXT_DIR, data)
        except ValueError as e:
            raise WriteRefused(str(e))
        lines = b"".join(core.canonical(e) + b"\n" for e, _ in added)
        if lines:
            ip = Path(root) / closure.INDEX
            ip.parent.mkdir(parents=True, exist_ok=True)
            with open(ip, "ab") as f:
                f.write(lines)
                f.flush()
                os.fsync(f.fileno())
        with open(path, "ab") as f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())


def migrate(root=None, today=None):
    """Migration mode (6.1): one migration record per v1 record that has none, in ledger order, at HEAD, with
    the closure the rules read. Requires the cutover committed, a clean tree and an empty pending delta."""
    root = Path(root) if root is not None else repo_root()
    if not cutover_at_head(root):
        raise WriteRefused("migration needs the v2 cutover committed at HEAD")
    errs = tree_clean_v2(root)
    if errs:
        raise WriteRefused(errs[0])
    if not closure.Delta(root).empty():
        raise WriteRefused("migration requires an empty pending delta")
    h = head(root)
    reg, schemas, sc = _load_context(root)
    path = root / core.EVIDENCE
    existing = path.read_bytes() if path.exists() else b""
    wt_index = closure.read_index(root)
    rep, prior, ck, _ = _ledger_check(root, existing, builder=_builder(root))
    if rep.items:
        raise WriteRefused("the existing evidence file is RED: " + rep.lines()[0])
    date = today or datetime.date.today().isoformat()
    new = []
    for v1 in [r for r in prior if r.get("schema_version") == 1]:
        if v1["record_id"] in ck.mig_of:
            continue
        ck.cur = {"record_kind": "migration", "record_id": "pending"}
        ck.reader.owner = None
        f = v2.migrate_v1(ck, v1)
        if f.pop("_unverifiable"):
            raise WriteRefused(f"migration of {v1['record_id'][4:16]}: an input pair cannot be built from git")
        r = {"schema_version": 2, "record_kind": "migration", "date": date, "migrates": v1["record_id"],
             "operation": {"commit": h, "rule": "migration/1"}, **f}
        r["severity"] = _derive_severity(ck, r)
        r["record_id"] = core.record_id(r)
        ck.record(len(prior) + len(new), r)
        new.append(r)
    ck.cur = None
    if not new:
        return 0
    blob = b"".join(core.line_of(r) for r in new)
    have = {closure.entry_key(e) for e in closure.parse_index(wt_index)[0]}
    rep, _, ck2, _ = _ledger_check(root, existing + blob, builder=_builder(root))
    if rep.items:
        raise WriteRefused("; ".join(rep.lines()[:6]))
    added = [(e, pb) for e, pb in ck2.reader.new if closure.entry_key(e) not in have]
    for e, pb in added:
        if pb is not None and sc is not None and sc.search(pb.decode("utf-8", "replace")):
            raise WriteRefused(f"scrub term in a closure projection ({e['path']}@{e['commit'][:12]})")
    _commit_outputs(root, existing, wt_index, blob, added, [])
    return len(new)


# ---------------------------------------------------------------- publish / discard (6.4, INV-30)
def _head_entries(root, paths):
    """{path: (HEAD blob id, HEAD bytes)} for each of ``paths`` HEAD holds as a blob."""
    out = {}
    for p in paths:
        b = closure.head_bytes(root, p)
        if b is not None:
            out[p] = (core.git_text(root, "rev-parse", f"HEAD:{p}"), b)
    return out


def _delta_paths(root):
    """(Delta, the changed fixed O_w files, the changed renderings): a file is changed when it exists and does
    not hold HEAD's content under its comparison rule (``closure.matches_head``; a file HEAD lacks is changed)."""
    d = closure.Delta(root)
    present = [p for p in (*closure.O_W_FILES, *closure.O_R) if (Path(root) / p).exists()]
    same = closure.matches_head(root, _head_entries(root, present))
    tracked = [p for p in closure.O_W_FILES if p in present and not same.get(p, False)]
    renders = [p for p in closure.O_R if p in present and not same.get(p, False)]
    return d, tracked, renders


def publish(root=None, message="evidence: publish", repair=False):
    """Commit exactly the pending delta plus the changed render outputs (an explicit path list). ``repair``:
    commit exactly the untracked files HEAD's committed records reference."""
    root = Path(root) if root is not None else repo_root()
    if repair:
        missing = [m.split("references ", 1)[1].split(",", 1)[0] for m in closure.head_closed_errors(root)]
        if not missing:
            raise WriteRefused("publish --repair: HEAD is closed; nothing to repair")
        for p in missing:
            fp = root / p
            if not fp.is_file() or closure.sha256(fp.read_bytes()) != p.rsplit("/", 1)[-1]:
                raise WriteRefused(f"publish --repair: {p} is absent or does not hash to its name")
        core.git(root, "add", "--", *missing)
        core.git(root, "commit", "-q", "-m", message + " (repair)", "--", *missing)
        return missing
    st = check_pending(root)                       # every mode: ledger errors + the mode's delta rule
    if st.errors:
        raise WriteRefused(f"publish refused ({st.mode} mode, {len(st.errors)} error(s)): " + st.errors[0])
    d, tracked, renders = _delta_paths(root)
    paths = sorted(set(tracked + d.new_files + d.untracked + renders))
    if not paths:
        return []
    core.git(root, "add", "--", *paths)
    core.git(root, "commit", "-q", "-m", message, "--", *paths)
    return paths


def _restore_from_head(root, paths):
    """THE index-and-tree restoration of discard: one `git restore --source=HEAD --staged --worktree` over
    ``paths`` (every path git knows in O_w ∪ O_r). It writes each path's index entry and working file from HEAD
    and removes from both every path HEAD lacks, whatever the index or the working file holds (no per-state
    porcelain command, so no working-file safety check can refuse it). The paths go through
    --pathspec-from-file (NUL-separated, literal magic), so their number is not bounded by a command line."""
    if not paths:
        return
    core.git(root, "restore", "--source=HEAD", "--staged", "--worktree", "--pathspec-file-nul",
             "--pathspec-from-file=-", input=b"".join(f":(literal){p}".encode("utf-8") + b"\0" for p in paths))


def discard(root=None):
    """Restore O_w and O_r to HEAD (6.4), independent of the index and working-file contents: restore every path
    git knows in O_w ∪ O_r (HEAD ∪ index) from HEAD in the index AND the working tree in one step (a path HEAD
    lacks leaves both), delete every remaining untracked path of O_w ∪ O_r, and remove a crash's lock. Refuses,
    naming it, if HEAD references an untracked file (an observation is never deleted; then publish --repair).
    Raises unless the postcondition holds: an empty pending delta and O_w ∪ O_r equal to HEAD in the index and
    the tree."""
    root = Path(root) if root is not None else repo_root()
    ref = closure.head_closed_errors(root)
    if ref:
        raise WriteRefused("discard refused: HEAD references an untracked file (" + ref[0] + "); run publish --repair")
    spec = closure.output_spec()
    st = core.git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", "--", *spec).stdout
    dirty = sorted({e[3:].decode("utf-8", "replace") for e in st.split(b"\0") if len(e) > 3})   # reported only
    head_p, index_p, work_p = closure.output_paths(root)
    _restore_from_head(root, sorted(head_p | index_p))
    for p in sorted(work_p - head_p - index_p):
        fp = root / p
        if fp.is_file() or fp.is_symlink():
            fp.unlink()
    for d in closure.O_W_DIRS:                      # directories the deletions emptied (HEAD holds no empty dir)
        top = root / d.rstrip("/")
        if top.is_dir() and not top.is_symlink():
            for sub in sorted((x for x in top.rglob("*") if x.is_dir() and not x.is_symlink()), reverse=True):
                if not any(sub.iterdir()):
                    sub.rmdir()
    lk = root / core.LOCKFILE
    if lk.exists():
        lk.unlink()
        dirty.append(core.LOCKFILE)
    left = discard_postcondition(root)
    if left:
        raise WriteRefused("discard incomplete: " + "; ".join(left))
    return dirty


def discard_postcondition(root):
    """Discard's postcondition, checked against the FILESYSTEM and the index directly (never git's view of the
    working tree, which ignore rules filter): the filesystem inventory of O_w ∪ O_r is exactly HEAD's path set,
    each file holds HEAD's blob under its comparison rule (``closure.matches_head``: byte for byte in the identity
    set, through git's clean filter where git may change the checkout representation), the index entries are
    HEAD's tree entries (mode and object), and the pending delta is empty. Returns what differs ([] = exact)."""
    root = Path(root)
    spec = closure.output_spec()
    tree = {}
    for ln in core.git(root, "ls-tree", "-r", "-z", "HEAD", "--", *spec, check=False).stdout.split(b"\0"):
        if ln:
            meta, p = ln.split(b"\t", 1)
            mode, _, oid = meta.decode().split()
            tree[p.decode("utf-8", "replace")] = (mode, oid)
    index = {}
    for ln in core.git(root, "ls-files", "-s", "-z", "--", *spec).stdout.split(b"\0"):
        if ln:
            meta, p = ln.split(b"\t", 1)
            mode, oid, stage = meta.decode().split()
            index[p.decode("utf-8", "replace")] = (mode, oid) if stage == "0" else (mode, oid, stage)
    fs = closure.fs_outputs(root)
    left = []
    if fs != set(tree):
        left.append(f"working-tree paths differ from HEAD: {sorted(fs ^ set(tree))[:5]}")
    if index != tree:
        left.append(f"index entries differ from HEAD: {sorted(k for k in set(index) | set(tree) if index.get(k) != tree.get(k))[:5]}")
    blobs = core.git(root, "cat-file", "--batch", input=b"".join(f"{o}\n".encode() for _, o in tree.values())).stdout
    files, same = {}, {}
    for p, (mode, oid) in tree.items():
        hdr, _, rest = blobs.partition(b"\n")
        size = int(hdr.split()[2])
        want, blobs = rest[:size], rest[size + 1:]
        if p not in fs:
            continue
        if mode == "120000":
            fp = root / p
            same[p] = fp.is_symlink() and os.fsencode(os.readlink(fp)) == want
        else:
            files[p] = (oid, want)
    same.update(closure.matches_head(root, files))      # each path by its comparison rule (checkout representation)
    for p in sorted(same):
        if not same[p]:
            left.append(f"working bytes differ from HEAD: {p}")
    if not closure.Delta(root).empty():
        left.append("the pending delta is not empty")
    return left


if __name__ == "__main__":
    raise SystemExit(main())
