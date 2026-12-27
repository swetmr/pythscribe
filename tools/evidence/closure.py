"""The evidence-input closure and the evidence-output transaction (spec 19-11-26 sections 6.2, 6.4).

One module owns every byte a v2 rule reads at a pinned commit and every file the ledger writer writes:

* **Projections** (registered in ``assurance/policies.json`` ``projections``): a pure selection of exactly
  the members the rules read from one file type. ``project(id, version, raw_bytes)`` is the ONE function
  that computes them (the writer builds from git, ``dev`` recomputes from git, every profile reads only the
  stored result).
* **The closure index** ``assurance/closure/index.jsonl`` (append-only, canonical lines) lists each
  ``(commit, path, projection)`` with the git blob id, ``blob_sha256`` (the SHA-256 of the blob's original
  bytes, INV-21) and the projection's sha256; the projection bytes are stored content-addressed under
  ``assurance/closure/projections/<sha256>``. An entry may record a path as absent at its commit.
* **The reader** records every access, so the validator can check the index lists exactly the pairs its
  rules read (INV-21: no missing, no extra).
* **The pending delta** (INV-30): the difference between the working tree and HEAD inside the writer output
  set ``O_w``; its rule, and the two writer operations ``publish`` and ``discard``.

Stdlib only; git only through ``tools.evidence.core.git`` (never under ``--profile public``).
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from tools.evidence import core

INDEX = "assurance/closure/index.jsonl"
PROJ_DIR = "assurance/closure/projections"
EXT_DIR = "assurance/external"
#: The writer output set O_w (INV-30) and the render outputs O_r.
O_W_FILES = (core.EVIDENCE, INDEX)
O_W_DIRS = (PROJ_DIR + "/", EXT_DIR + "/")
O_R = (core.REPORT, core.TRUST)

_HEX64 = frozenset("0123456789abcdef")


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def is_sha256(s):
    return isinstance(s, str) and len(s) == 64 and set(s) <= _HEX64


def is_commit(s):
    return isinstance(s, str) and len(s) == 40 and set(s) <= _HEX64


def stored_bytes(obj):
    """The ONE byte form of every content-addressed file (projections and envelopes)."""
    return core.canonical(obj) + b"\n"


# ---------------------------------------------------------------- projections (section 6.2)
#: id -> version -> the registered member selection. ``policies.json`` ``projections`` must equal this
#: table byte for byte (INV-21: the code and the registry name one selection).
PROJECTION_DEFS = {
    "registry": {"1": {"file": "assurance/producers.json",
                       "members": ["registry_version", "producers.*.mechanism", "producers.*.oracles",
                                   "producers.*.derivations"]}},
    "manifest": {"1": {"file": "tests/conformance/*/MANIFEST.json", "members": ["programs"]}},
    "corpus": {"1": {"file": "tests/conformance/*/corpus.json", "members": ["timeout", "programs_dir"]}},
    "baseline": {"1": {"file": "tests/conformance/*/baseline.json", "members": ["programs.*.<path status>"]}},
    "listing": {"1": {"file": "any subject or module listing", "members": ["members"]}},
    "digest": {"1": {"file": "any file read only for its blob_sha256", "members": []}},
    "assumptions": {"1": {"file": "assurance/assumptions.json", "members": ["assumptions_version"]}},
    "lookups": {"1": {"file": "assurance/policies.json", "members": ["lookups"]}},
    "artifact": {"1": {"file": "a registered control output", "members": ["results"]}},
}


class ProjectionError(ValueError):
    pass


class MemberOutside(KeyError):
    """A rule read a member its file type's projection does not carry (INV-21: fail closed)."""


#: the top-level members each projection carries (the selection a rule may read)
PROJECTION_MEMBERS = {"registry": ("registry_version", "producers"), "manifest": ("programs",),
                      "corpus": ("timeout", "programs_dir"), "baseline": ("programs",), "listing": ("members",),
                      "digest": (), "assumptions": ("assumptions_version",), "lookups": ("lookups",),
                      "artifact": ("results",)}


class Projection(dict):
    """A stored projection as the rules see it: reading a member outside the registered selection raises."""

    def __init__(self, pid, d):
        super().__init__(d)
        self.pid = pid

    def _ok(self, k):
        if k not in PROJECTION_MEMBERS.get(self.pid, ()):
            raise MemberOutside(f"rule read member {k!r}, which the {self.pid} projection does not carry")

    def get(self, k, default=None):
        self._ok(k)
        return super().get(k, default)

    def __getitem__(self, k):
        self._ok(k)
        return super().__getitem__(k)


def _json(raw):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=core._pairs, parse_constant=core._no_const)
    except (ValueError, UnicodeDecodeError) as e:
        raise ProjectionError(f"not valid JSON ({e})")


def project(pid, version, raw):
    """The registered projection ``pid@version`` of ``raw`` bytes (a pure function). Raises ProjectionError
    when the file has no such member shape (a rule then fails closed)."""
    v = str(version)
    if pid not in PROJECTION_DEFS or v not in PROJECTION_DEFS[pid]:
        raise ProjectionError(f"projection {pid}@{version} is not registered")
    if pid == "digest":
        return {}
    d = _json(raw)
    if not isinstance(d, dict):
        raise ProjectionError("not a JSON object")
    if pid == "registry":
        prods = d.get("producers")
        if not isinstance(prods, dict):
            raise ProjectionError("registry has no producers map")
        out = {}
        for p, e in sorted(prods.items()):
            row = {"mechanism": e.get("mechanism"), "oracles": e.get("oracles")}
            if "derivations" in e:
                row["derivations"] = e["derivations"]
            out[p] = row
        return {"registry_version": d.get("registry_version"), "producers": out}
    if pid == "manifest":
        if not isinstance(d.get("programs"), dict):
            raise ProjectionError("MANIFEST has no programs map")
        return {"programs": d["programs"]}
    if pid == "corpus":
        return {"timeout": d.get("timeout"), "programs_dir": d.get("programs_dir")}
    if pid == "baseline":
        progs = d.get("programs")
        if not isinstance(progs, dict):
            raise ProjectionError("baseline has no programs map")
        return {"programs": {n: {k: s for k, s in sorted(row.items()) if isinstance(s, str)}
                             for n, row in sorted(progs.items()) if isinstance(row, dict)}}
    if pid == "listing":
        if not isinstance(d.get("members"), dict):
            raise ProjectionError("listing has no members map")
        return {"members": d["members"]}
    if pid == "assumptions":
        return {"assumptions_version": d.get("assumptions_version")}
    if pid == "lookups":
        return {"lookups": d.get("lookups", {})}
    if pid == "artifact":
        if not isinstance(d.get("results"), list):
            raise ProjectionError("artifact has no results list")
        return {"results": d["results"]}
    raise ProjectionError(f"projection {pid}@{version} has no implementation")


# ---------------------------------------------------------------- the index
def entry_key(e):
    p = e.get("projection") or {}
    return (e.get("commit"), e.get("path"), p.get("id"), p.get("version"))


def entry_errors(e):
    """Shape of one index line (the closure's own schema; INV-21)."""
    if not isinstance(e, dict) or sorted(e) != ["blob", "blob_sha256", "commit", "path", "projection",
                                                "projection_sha256"]:
        return ["index line is not {blob, blob_sha256, commit, path, projection, projection_sha256}"]
    errs = []
    if not is_commit(e["commit"]):
        errs.append("index line commit is not a 40-hex commit")
    if not isinstance(e["path"], str) or not e["path"] or e["path"].startswith("/") or ".." in e["path"].split("/"):
        errs.append("index line path is not a repo-relative path")
    p = e["projection"]
    if not (isinstance(p, dict) and sorted(p) == ["id", "version"] and isinstance(p["id"], str)
            and isinstance(p["version"], int) and not isinstance(p["version"], bool)):
        errs.append("index line projection is not {id, version}")
    absent = e["blob"] is None
    if absent:
        if e["blob_sha256"] is not None or e["projection_sha256"] is not None:
            errs.append("an absence entry carries no digest")
    else:
        if not (isinstance(e["blob"], str) and len(e["blob"]) in (40, 64) and set(e["blob"]) <= _HEX64):
            errs.append("index line blob is not a git object id")
        if not is_sha256(e["blob_sha256"]) or not is_sha256(e["projection_sha256"]):
            errs.append("index line digests are not sha256")
    return errs


def parse_index(data):
    """(entries, errors) of index bytes: canonical lines, no CR, newline-terminated, unique keys."""
    errs, out, seen = [], [], set()
    if data and not data.endswith(b"\n"):
        errs.append(f"{INDEX}: the last line is not newline-terminated")
    for i, raw in enumerate([ln for ln in data.split(b"\n") if ln], 1):
        try:
            e = core.parse_line(raw)
        except (ValueError, UnicodeDecodeError) as x:
            errs.append(f"{INDEX} line {i}: not JSON ({x})")
            continue
        es = entry_errors(e)
        if es:
            errs += [f"{INDEX} line {i}: {m}" for m in es]
            continue
        if core.canonical(e) + b"\n" != raw + b"\n":
            errs.append(f"{INDEX} line {i}: not canonical")
        k = entry_key(e)
        if k in seen:
            errs.append(f"{INDEX} line {i}: duplicate entry {k[1]}@{k[0][:12]}")
            continue
        seen.add(k)
        out.append(e)
    return out, errs


def build_entry(root, commit, path, pid, version, env=None):
    """(entry, projection_bytes|None) derived from git: the ONE derivation (writer, dev)."""
    r = core.git(root, "rev-parse", "-q", "--verify", f"{commit}:{path}", check=False, env=env)
    proj = {"id": pid, "version": int(version)}
    if r.returncode != 0:
        return {"blob": None, "blob_sha256": None, "commit": commit, "path": path, "projection": proj,
                "projection_sha256": None}, None
    oid = r.stdout.decode().strip()
    raw = core.git(root, "cat-file", "blob", oid, env=env).stdout
    pb = stored_bytes(project(pid, version, raw))
    return {"blob": oid, "blob_sha256": sha256(raw), "commit": commit, "path": path, "projection": proj,
            "projection_sha256": sha256(pb)}, pb


class Reader:
    """Every pinned-commit read of every v2 rule goes through ``read`` (INV-21): it serves the stored
    projection, records the access, and reports a missing pair or a projection that does not hash to its
    name. With ``builder`` set (the writer), a missing pair is built from git and recorded as new."""

    def __init__(self, root, entries, builder=None):
        self.root = Path(root)
        self.by_key = {entry_key(e): e for e in entries}
        self.accessed = {}
        self.errors = []
        self.builder = builder
        self.new = []                 # (entry, projection bytes) the builder added
        self._cache = {}
        self.owner = None             # the record id whose rules are reading (set by the checker)
        self.by_owner = {}            # record id -> {key}

    def read(self, commit, path, pid, version=1):
        """('ok', projection, entry) | ('absent', None, entry) | ('missing', None, None) | ('bad', None, e)."""
        k = (commit, path, pid, int(version))
        self.by_owner.setdefault(self.owner, set()).add(k)
        e = self.by_key.get(k)
        if e is None and self.builder is not None:
            e, pb = self.builder(commit, path, pid, version)
            self.by_key[k] = e
            self.new.append((e, pb))
            if pb is not None:
                self._cache[e["projection_sha256"]] = core.parse_line(pb.rstrip(b"\n"))
        if e is None:
            self.accessed.setdefault(k, None)
            return "missing", None, None
        self.accessed[k] = e
        if e["blob"] is None:
            return "absent", None, e
        h = e["projection_sha256"]
        if h not in self._cache:
            p = self.root / PROJ_DIR / h
            if not p.is_file():
                self.errors.append(f"closure: projection {h[:16]} of {path}@{commit[:12]} is missing")
                self._cache[h] = None
            else:
                b = p.read_bytes()
                if sha256(b) != h:
                    self.errors.append(f"closure: projection file {h[:16]} does not hash to its name")
                    self._cache[h] = None
                else:
                    try:
                        self._cache[h] = core.parse_line(b.rstrip(b"\n"))
                    except ValueError:
                        self._cache[h] = None
        obj = self._cache[h]
        return ("ok", Projection(pid, obj), e) if obj is not None else ("bad", None, e)


def projection_file_errors(root, entries):
    """Every stored projection named by the index hashes to its name (every profile)."""
    errs = []
    for e in entries:
        h = e["projection_sha256"]
        if h is None:
            continue
        p = Path(root) / PROJ_DIR / h
        if not p.is_file():
            errs.append(f"closure: projection {h[:16]} named by {e['path']}@{e['commit'][:12]} is missing")
        elif sha256(p.read_bytes()) != h:
            errs.append(f"closure: projection file {h[:16]} does not hash to its name")
    return errs


def git_errors(root, entries, env=None):
    """dev: each listed pair against git (object id, blob_sha256, projection byte for byte; absence)."""
    errs = []
    for e in entries:
        p = e["projection"]
        try:
            want, pb = build_entry(root, e["commit"], e["path"], p["id"], p["version"], env=env)
        except ProjectionError as x:
            errs.append(f"closure vs git: {e['path']}@{e['commit'][:12]}: projection fails ({x})")
            continue
        for f in ("blob", "blob_sha256", "projection_sha256"):
            if want[f] != e[f]:
                errs.append(f"closure vs git: {e['path']}@{e['commit'][:12]}: {f} differs from the git "
                            f"object's (dev)")
                break
    return errs


def read_index(root):
    p = Path(root) / INDEX
    return p.read_bytes() if p.exists() else b""


# ---------------------------------------------------------------- the pending delta (INV-30)
def _porcelain(root, *paths, untracked=True, env=None):
    """[(xy, path)] of `git status --porcelain` restricted to ``paths``."""
    args = ["status", "--porcelain=v1", "-z", "--untracked-files=all" if untracked else "--untracked-files=no",
            "--", *paths]
    out = core.git(root, *args, env=env).stdout.split(b"\0")
    res, i = [], 0
    while i < len(out):
        f = out[i]
        if not f:
            i += 1
            continue
        xy, p = f[:2].decode(), f[3:].decode("utf-8", "replace")
        res.append((xy, p))
        if "R" in xy or "C" in xy:
            i += 1
        i += 1
    return res


def head_bytes(root, path, env=None):
    return core.show_bytes(root, "HEAD", path, env=env)


# ---------------------------------------------------------------- checkout representation (6.4, INV-30)
# THE authority for "does this working file hold HEAD's (or a rendering's) content?". git decides which bytes a
# checkout writes for a path and which bytes it stores for a working file (convert.c: the text / eol / filter
# attributes with core.autocrlf / core.eol). The identity set is pinned byte for byte (-text, dev<->mirror), so
# its comparison is exact whatever git would do; every other path is compared the way git compares it.
EXACT, GIT, EOL = "exact", "git", "eol"


def use_git(root, profile=None, env=None):
    """THE comparison context (may the comparison authority call git?), decided once per entrypoint and passed to
    every comparison it makes. ``public`` (the validator's git-free profile): never. ``dev``: always (its other
    checks need git). No profile (the renderer CLI): iff ``root`` IS the top of a git work tree (``git rev-parse
    --show-toplevel`` names ``root``); no git binary, no repository (exit 128) or a different top (a snapshot
    unpacked inside another work tree) is a snapshot, compared under the ``eol`` rule without git."""
    if profile == "public":
        return False
    if profile == "dev":
        return True
    if profile is not None:
        raise ValueError(f"use_git: unknown profile {profile!r}")
    try:
        r = core.git(root, "rev-parse", "--show-toplevel", check=False, env=env)
    except OSError:                                     # no git on PATH (subprocess: FileNotFoundError)
        return False
    if r.returncode != 0:
        return False
    top = r.stdout.decode("utf-8", "replace").strip()
    try:
        return bool(top) and Path(top).resolve() == Path(root).resolve()
    except OSError:
        return False


def comparison_rules(root, paths, git, env=None):
    """path -> its comparison rule. ``exact``: the path is in the identity set (``core.IDENTITY_SET``) or its
    ``text`` attribute is unset (``-text`` / ``binary``): the working bytes ARE the content. ``git``: git may
    convert the path on checkout and on add: the content is the working file through git's clean filter. With
    ``git=False`` (the public profile, which makes no git call, so the checkout policy is unknown) a non-identity
    path is ``eol``: compared with CRLF read as LF, the two representations a checkout of an LF text blob can
    take."""
    paths = list(paths)
    out = {p: EXACT for p in paths if p.startswith(core.IDENTITY_SET)}
    rest = [p for p in paths if p not in out]
    if not rest:
        return out
    if not git:
        out.update((p, EOL) for p in rest)
        return out
    raw = core.git(root, "check-attr", "-z", "--stdin", "text", env=env,
                   input=b"".join(p.encode("utf-8") + b"\0" for p in rest)).stdout.split(b"\0")
    for i in range(0, len(raw) - 2, 3):
        out[raw[i].decode("utf-8", "replace")] = EXACT if raw[i + 2] == b"unset" else GIT
    missing = [p for p in rest if p not in out]
    if missing:
        raise core.GitError(f"git check-attr returned no text attribute for {missing[:3]}")
    return out


class _ScratchObjects:
    """A throw-away object directory whose alternate is the repository's, so git can run its filters over bytes
    (``hash-object -w``) and read the result back without writing an object into the repository."""

    def __init__(self, root, env=None):
        import tempfile
        self.root = Path(root)
        objs = core.git_text(root, "rev-parse", "--path-format=absolute", "--git-path", "objects", env=env)
        self.dir = tempfile.mkdtemp(prefix="evidence-objects-")
        self.env = dict(env if env is not None else core.clean_git_env())
        self.env["GIT_OBJECT_DIRECTORY"] = self.dir
        self.env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = objs

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def git(self, *args, input=None):
        return core.git(self.root, *args, input=input, env=self.env)


def repo_path(root, path):
    """``path`` (repository-relative, or absolute) as the repository-relative posix path git's attributes and
    filters are keyed by; None for a file outside the work tree ``root`` (git has no checkout policy for it)."""
    p = Path(path)
    if p.is_absolute():
        try:
            p = p.resolve().relative_to(Path(root).resolve())
        except ValueError:
            return None
    return p.as_posix()


def clean_bytes(root, path, git, env=None):
    """The content of the working file ``path`` under its comparison rule: ``exact`` its bytes; ``git`` the bytes
    git would store for it (its clean filter, as `git add` / `git diff` apply it); ``eol`` its bytes with CRLF
    read as LF (also the rule of a file outside the work tree). The file must exist."""
    rel = repo_path(root, path)
    if rel is None:
        return Path(path).read_bytes().replace(b"\r\n", b"\n")
    data = (Path(root) / rel).read_bytes()
    rule = comparison_rules(root, [rel], git, env)[rel]
    if rule == EXACT:
        return data
    if rule == EOL:
        return data.replace(b"\r\n", b"\n")
    with _ScratchObjects(root, env) as so:
        oid = so.git("hash-object", "-w", "--stdin", f"--path={rel}", input=data).stdout.decode().strip()
        return so.git("cat-file", "blob", oid).stdout


def checkout_bytes(root, path, data, git, env=None):
    """The bytes git's checkout writes at ``path`` for the content ``data`` (the inverse of ``clean_bytes``):
    ``exact`` ``data``; ``git`` its smudge filter for the path (`cat-file --filters --path`) under the checkout's
    attributes and config. ``git=False``, or a file outside the work tree, has no checkout policy: ``data``."""
    rel = repo_path(root, path)
    if rel is None:
        return data
    rule = comparison_rules(root, [rel], git, env)[rel]
    if rule != GIT:
        return data
    with _ScratchObjects(root, env) as so:
        oid = so.git("hash-object", "-w", "--no-filters", "--stdin", input=data).stdout.decode().strip()
        return so.git("cat-file", "--filters", f"--path={rel}", oid).stdout


def matches_head(root, entries, env=None):
    """{path: True iff the working file holds HEAD's content} for ``entries`` {path: (HEAD blob oid, HEAD
    bytes)}, each judged by its comparison rule: ``exact`` bytes == the blob; ``git`` the working file hashed
    through git's clean filter (``hash-object --stdin-paths``, the comparison `git diff --quiet` makes) == the
    blob id. A path that is not a regular file (absent, a directory, a symlink) does not match."""
    root = Path(root)
    rules = comparison_rules(root, list(entries), True, env)
    out = {}
    conv = []
    for p, (oid, want) in entries.items():
        fp = root / p
        if not fp.is_file() or fp.is_symlink():
            out[p] = False
        elif rules[p] == EXACT:
            out[p] = fp.read_bytes() == want
        else:
            conv.append(p)
    if conv:
        got = core.git(root, "hash-object", "--stdin-paths", env=env,
                       input=b"".join(p.encode("utf-8") + b"\n" for p in conv)).stdout.decode().split()
        if len(got) != len(conv):
            raise core.GitError(f"git hash-object returned {len(got)} ids for {len(conv)} paths")
        out.update((p, g == entries[p][0]) for p, g in zip(conv, got))
    return out


def in_ow(path):
    return path in O_W_FILES or any(path.startswith(d) for d in O_W_DIRS)


def fs_outputs(root):
    """THE working-tree inventory of O_w ∪ O_r, read from the filesystem (``os.scandir``), never from git: every
    non-directory entry (file or symlink; symlinks are not followed) at the four fixed paths and anywhere under
    the two content directories. Independent of every ignore rule and of the index (INV-30, 6.4)."""
    root = Path(root)
    out = set()

    def walk(rel):
        fp = root / rel
        if fp.is_dir() and not fp.is_symlink():
            with os.scandir(fp) as it:
                for de in it:
                    walk(f"{rel}/{de.name}")
        elif os.path.lexists(fp):
            out.add(rel)
    for f in (*O_W_FILES, *O_R):
        walk(f)
    for d in O_W_DIRS:
        walk(d.rstrip("/"))
    return out


def ignored_ow(root, env=None):
    """O_w ∪ O_r paths matched by any ignore source (``git check-ignore --no-index``: every exclude source; V30k,
    T31): the fixed paths, a probe name in each content directory, and EVERY path of the filesystem inventory
    (an exact-path rule on one content file is named, not only a directory rule)."""
    probes = sorted(set(O_W_FILES) | set(O_R) | {d + "probe" for d in O_W_DIRS} | fs_outputs(root))
    r = core.git(root, "check-ignore", "--no-index", "--stdin", "-z", check=False, env=env,
                 input=b"".join(p.encode("utf-8") + b"\0" for p in probes))
    if r.returncode not in (0, 1):
        raise core.GitError(f"git check-ignore failed ({r.returncode}): {r.stderr.decode('utf-8', 'replace').strip()}")
    return sorted({x.decode("utf-8", "replace") for x in r.stdout.split(b"\0") if x})


class Delta:
    """The working tree vs HEAD inside O_w."""

    def __init__(self, root, env=None):
        self.root = Path(root)
        self.head_ledger = head_bytes(root, core.EVIDENCE, env) or b""
        self.head_index = head_bytes(root, INDEX, env) or b""
        self.wt_ledger = (self.root / core.EVIDENCE).read_bytes() if (self.root / core.EVIDENCE).exists() else b""
        self.wt_index = read_index(root)
        ow = [d.rstrip("/") for d in O_W_DIRS] + list(O_W_FILES)
        st = _porcelain(root, *ow, untracked=False, env=env)
        cached = set(core.git(root, "ls-files", "--cached", "-z", "--", *ow, env=env).stdout.decode("utf-8", "replace")
                     .split("\0")) - {""}
        loose = sorted(p for p in fs_outputs(root) - cached if in_ow(p))    # untracked, ignored or not
        self.untracked = [p for p in loose if p not in O_W_FILES]
        self.new_files = [p for p in loose if p in O_W_FILES]
        self.changed = sorted(p for xy, p in st if xy != "??")
        self.ignored = ignored_ow(root, env)

    def empty(self):
        return (self.wt_ledger == self.head_ledger and self.wt_index == self.head_index and not self.untracked
                and not self.changed and not self.new_files)

    def appended(self):
        """(ledger lines, index lines) appended, or None where HEAD's bytes are not a prefix."""
        led = self.wt_ledger[len(self.head_ledger):] if self.wt_ledger.startswith(self.head_ledger) else None
        idx = self.wt_index[len(self.head_index):] if self.wt_index.startswith(self.head_index) else None
        split = lambda b: None if b is None else [ln for ln in b.split(b"\n") if ln]
        return split(led), split(idx)


def delta_errors(root, mode, pending_records, derived_entries, head, env=None, delta=None):
    """The pending-delta rule (INV-30 (i)-(v)) for ``mode`` (evidence | migration). ``pending_records``: the
    appended ledger records; ``derived_entries``: the closure entries those records read that HEAD's index
    lacks, each as the writer derives it from git (a list of (entry, bytes)). Returns error strings."""
    d = delta or Delta(root, env)
    errs = []
    if d.ignored:
        errs.append(f"evidence output path matched by an ignore rule: {', '.join(d.ignored)}")
    led, idx = d.appended()
    if led is None:
        errs.append(f"pending ledger: HEAD's {core.EVIDENCE} is not a byte prefix of the working tree's")
    if idx is None:
        errs.append(f"pending closure delta: HEAD's {INDEX} is not a byte prefix of the working tree's")
    for r in pending_records:
        if mode == "evidence":
            if r.get("record_kind") == "migration" or r.get("producer_version") != head:
                errs.append("pending record not written in evidence mode at HEAD")
                break
        else:
            if r.get("record_kind") != "migration" or (r.get("operation") or {}).get("commit") != head:
                errs.append("pending record not a migration record at HEAD")
                break
    if idx is not None:
        want = [core.canonical(e) for e, _ in derived_entries]
        if sorted(idx) != sorted(want) or len(idx) != len(set(idx)):
            errs.append("pending closure delta differs from the writer's derivation")
    referenced = {e["projection_sha256"] for e, _ in derived_entries if e["projection_sha256"]}
    for r in pending_records:
        for x in r.get("external") or []:
            if isinstance(x, dict) and isinstance(x.get("envelope_sha256"), str):
                referenced.add(x["envelope_sha256"])
    for p in d.untracked:
        name = p.rsplit("/", 1)[-1]
        fp = Path(root) / p
        if not any(p.startswith(x) for x in O_W_DIRS) or "/" in p[len(next(x for x in O_W_DIRS if p.startswith(x))):]:
            errs.append(f"pending file outside the content-addressed directories: {p}")
            continue
        if not fp.is_file() or sha256(fp.read_bytes()) != name:
            errs.append(f"pending file does not hash to its name: {p}")
        elif name not in referenced:
            errs.append(f"pending file not referenced by the delta: {p}")
    for p in d.changed:
        if p not in O_W_FILES:
            errs.append(f"tracked evidence output changed or deleted: {p}")
    return errs


def merging(root, env=None):
    """True while a merge is in progress (``MERGE_HEAD`` resolves): merge mode (INV-30)."""
    return core.git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False, env=env).returncode == 0


def pending_derivation(root, ck, d, env=None):
    """(mode, pending records, derived entries) of the delta ``d``: the ONE derivation the writer (publish, its
    write precondition) and the dev validator share (INV-30). ``ck`` is the Checker that validated the working
    tree's ledger (its reader knows which closure entries each record read). The mode is derived from the tree,
    never chosen by the caller: ``merge`` while ``MERGE_HEAD`` resolves, ``migration`` if ANY pending record is
    a migration record (so a mixed batch is judged, and refused, by the migration rule), else ``evidence``."""
    led, _ = d.appended()
    pending = []
    for ln in led or []:
        try:
            r = core.parse_line(ln)
        except (ValueError, UnicodeDecodeError):
            r = None
        pending.append(r if isinstance(r, dict) else {"record_kind": None})
    if merging(root, env):
        mode = "merge"
    elif any(p.get("record_kind") == "migration" for p in pending):
        mode = "migration"
    else:
        mode = "evidence"
    head_keys = {entry_key(x) for x in parse_index(d.head_index)[0]}
    need = set()
    for p in pending:
        need |= ck.reader.by_owner.get(p.get("record_id"), set())
    derived = []
    for k in sorted(need - head_keys, key=lambda k: tuple(str(x) for x in k)):
        try:
            derived.append(build_entry(root, k[0], k[1], k[2], k[3], env=env))
        except ProjectionError:
            pass                                   # not derivable from git: the delta rule then reports the line
    return mode, pending, derived


def output_spec():
    """The pathspecs of O_w ∪ O_r (its two files, its two content directories, the render outputs)."""
    return [*O_W_FILES, *[x.rstrip("/") for x in O_W_DIRS], *O_R]


def output_paths(root, env=None):
    """The paths of O_w ∪ O_r in each of git's three states: (in HEAD's tree, in the index, in the working tree).
    HEAD and the index from git; the working tree from the filesystem (``fs_outputs``: tracked or not, ignored or
    not). Never hand-listed (discard's input, INV-30 / 6.4)."""
    spec = output_spec()
    head = set(core.git(root, "ls-tree", "-r", "--name-only", "HEAD", "--", *spec, check=False,
                        env=env).stdout.decode("utf-8", "replace").splitlines())
    index = set(core.git(root, "ls-files", "--cached", "--", *spec, env=env).stdout.decode("utf-8", "replace")
                .splitlines())
    return head, index, fs_outputs(root)


def head_closed_errors(root, env=None):
    """Committed closedness (INV-30): every projection file HEAD's index names and every envelope HEAD's
    ledger names is in HEAD's tree."""
    idx = head_bytes(root, INDEX, env) or b""
    led = head_bytes(root, core.EVIDENCE, env) or b""
    need = set()
    for ln in [x for x in idx.split(b"\n") if x]:
        try:
            e = core.parse_line(ln)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("projection_sha256"):
            need.add(f"{PROJ_DIR}/{e['projection_sha256']}")
    for ln in [x for x in led.split(b"\n") if x]:
        try:
            r = core.parse_line(ln)
        except ValueError:
            continue
        for x in (r.get("external") or []) if isinstance(r, dict) else []:
            if isinstance(x, dict) and isinstance(x.get("envelope_sha256"), str):
                need.add(f"{EXT_DIR}/{x['envelope_sha256']}")
    if not need:
        return []
    tree = set(core.git_text(root, "ls-tree", "-r", "--name-only", "HEAD", "--", PROJ_DIR, EXT_DIR,
                             env=env).splitlines())
    return [f"HEAD not closed: it references {p}, which is not committed" for p in sorted(need - tree)]


def write_content_file(root, rel_dir, data):
    """Store ``data`` content-addressed; an existing file is verified against its name and reused, never
    rewritten (a crash leftover with other bytes is refused, V30c)."""
    h = sha256(data)
    p = Path(root) / rel_dir / h
    if p.exists():
        if sha256(p.read_bytes()) != h:
            raise ValueError(f"existing content-addressed file does not hash to its name: {rel_dir}/{h}")
        return h, False
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    return h, True
