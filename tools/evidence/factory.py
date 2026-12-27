"""The ONE repository factory and the ONE control runner of the v2 evidence controls (spec 19-11-26, 5.10, INV-26).

Setup kinds:

* ``fixture`` -- a production fixture repository: the registries copied from the dev tree (extended only by
  legal, immutable registrations a test passes in), no control marker; only the unmodified production path
  writes (a registered producer through the one writer).
* ``control`` -- a control repository: as above plus the committed marker ``assurance/CONTROL`` naming a
  registered control ``<id>@<version>`` and its case; every negative-control execution that writes runs here.
* ``mutated-copy`` -- a throwaway copy of a tree that receives planted bytes; the writer refuses it (a sentinel
  under ``.git``) and the runner never invokes the writer on it.

Both factory modes are one function (``Factory.repo``). The runner (``Runner``) executes a registered control:
it refuses a control's write phase outside a ``control`` tree, the writer on a ``mutated-copy``, and a planted
fault in a ``fixture``; it commits every planted byte and publishes every writer output before it validates
(validation section 0), and it passes a control only when the reported reason-code set equals the declared set
and the GREEN twin reports none.
"""
from __future__ import annotations

import copy
import errno
import hashlib
import io
import json
import ntpath
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path

from tools.evidence import closure, core, validate, v2, write

MUTATED_SENTINEL = ".git/EVIDENCE_MUTATED_COPY"
V = "0.2.9"
SYNTH_SNAPSHOT = None          # filled from selftest (the synthetic scrub authority) on first use


class SetupError(RuntimeError):
    """A setup-kind contract violation (INV-26): the runner refuses."""


class GitForbidden(RuntimeError):
    """Raised by the git-raising wrapper: a git call under ``--profile public`` (INV-28)."""


class no_git:
    """The git-raising wrapper (validation section 4): every git spawn raises inside the block."""

    def __enter__(self):
        import subprocess
        self._sp = subprocess
        self._run, self._popen = subprocess.run, subprocess.Popen

        def guard(argv, *a, **k):
            exe = argv[0] if isinstance(argv, (list, tuple)) and argv else argv
            if isinstance(exe, str) and os.path.basename(exe) in ("git", "git.exe"):
                raise GitForbidden(f"git called under --profile public: {argv[:3]}")
            return None
        run, popen = self._run, self._popen
        subprocess.run = lambda argv, *a, **k: guard(argv) or run(argv, *a, **k)

        class P(popen):
            def __init__(self_, argv, *a, **k):
                guard(argv)
                super().__init__(argv, *a, **k)
        subprocess.Popen = P
        return self

    def __exit__(self, *exc):
        self._sp.run, self._sp.Popen = self._run, self._popen


def _synth_snapshot():
    from tools.evidence import selftest
    return selftest.SYNTH_SNAPSHOT


def program_bytes(corpus, prog):
    """The committed program bytes of a fixture corpus: their sha256 is the MANIFEST pin (selftest.content_sha)."""
    return f"{corpus}/{prog}".encode()


def fixture_corpus_files():
    """{relpath: bytes}: baselines, MANIFESTs, corpus.json and program files whose bytes hash to their pins."""
    from tools.evidence import selftest
    out = dict(selftest.fixture_files())
    for c, progs in selftest.PROGRAMS.items():
        ext = selftest._UP[c][3]
        out[f"tests/conformance/{c}/corpus.json"] = json.dumps(
            {"programs_dir": "programs", "timeout": 30}, indent=1, sort_keys=True).encode() + b"\n"
        for p in progs:
            out[f"tests/conformance/{c}/programs/{p}{ext}"] = program_bytes(c, p)
    return out


def merge_registry(base, extra):
    """A copy of a registry dict with ``extra`` sections merged one level deep (legal, immutable additions)."""
    d = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(d.get(k), dict):
            for kk, vv in v.items():
                if isinstance(vv, dict) and isinstance(d[k].get(kk), dict):
                    d[k][kk] = {**d[k][kk], **vv}
                else:
                    d[k][kk] = vv
        else:
            d[k] = v
    return d


class Repo:
    def __init__(self, factory, path, kind, marker=None):
        self.f, self.path, self.kind, self.marker = factory, Path(path), kind, marker

    def git(self, *args, check=True):
        return core.git(self.path, *args, check=check)

    def head(self):
        return write.head(self.path)

    def commit(self, msg="c"):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", msg)
        return self.head()

    def subject(self):
        return self.f.subject_run(self)

    def emit(self, drafts, subject="auto"):
        """The production path: the one writer (evidence mode). Refused on a mutated copy (INV-26)."""
        if self.kind == "mutated-copy":
            raise SetupError("writer invoked on a mutated copy (runner refused)")
        if subject == "auto":
            subject = self.subject()
        return write.append(drafts, subject=subject, root=self.path)

    def honest(self, drafts, subject="auto"):
        """The records the one writer would append for ``drafts`` (validated, nothing written): the base of a
        planted fault, so the only difference from an honest record is the planted one."""
        if subject == "auto":
            subject = self.subject()
        return write.append_v2(drafts, subject=subject, root=self.path, dry=True)

    def publish(self, msg="evidence: publish", render=True):
        """The release sequence's tail: render after the last emission, then publish (6.4)."""
        if render:
            self.f.render(self)
        return write.publish(root=self.path, message=msg)

    def commit_planted(self, msg="planted"):
        """Commit planted writer-shaped bytes PAST publish (validation section 0: the runner commits every planted
        byte): render, then stage every path of O_w and O_r and commit. Never the writer; publish refuses these."""
        self.f.render(self)
        spec = [*closure.O_W_FILES, *[x.rstrip("/") for x in closure.O_W_DIRS], *closure.O_R]
        self.git("add", "-A", "--", *[p for p in spec if (self.path / p).exists()])
        self.git("commit", "-q", "--allow-empty", "-m", msg)

    def plant(self, rel, data, append=False, commit=True):
        """Plant bytes (a hand edit, a copied line or file) and commit them (validation section 0)."""
        if self.kind == "fixture":
            raise SetupError("planted fault in a fixture setup (runner refused)")
        p = self.path / rel
        put(p, data, append=append)
        if commit:
            self.commit("plant")

    def hand_append(self, *recs, commit=True, with_closure=True, render=True):
        """Plant ledger lines; by default with the closure entries their rules read (derived from git, as the
        writer would) and re-rendered views, so the only fault is the planted record (validation section 0)."""
        blob = b"".join(r if isinstance(r, bytes) else core.line_of(r) for r in recs)
        if self.kind == "fixture":
            raise SetupError("planted fault in a fixture setup (runner refused)")
        if with_closure:
            data = (self.path / core.EVIDENCE).read_bytes() + blob
            reg = core.load_registry(self.path)
            idx = closure.read_index(self.path)
            have = {closure.entry_key(e) for e in closure.parse_index(idx)[0]}
            _, _, ck = v2.validate_ledger(self.path, "dev", data, reg, core.schema_versions(self.path),
                                          builder=lambda c, p, i, v: closure.build_entry(self.path, c, p, i, v))
            add = [(e, pb) for e, pb in ck.reader.new if closure.entry_key(e) not in have]
            for e, pb in add:
                if pb is not None:
                    closure.write_content_file(self.path, closure.PROJ_DIR, pb)
            if add:
                ip = self.path / closure.INDEX
                put(ip, b"".join(core.canonical(e) + b"\n" for e, _ in add), append=True)
        self.plant(core.EVIDENCE, blob, append=True, commit=False)
        if render:
            try:
                self.f.render(self)
            except Exception:
                pass
        if commit:
            self.commit("plant")

    def records(self):
        data = (self.path / core.EVIDENCE).read_bytes()
        return [core.parse_line(ln) for ln in data.split(b"\n") if ln]

    def validate(self, profile="dev"):
        """(Reported reason codes, lines) of the shipped validator on this tree; ``public`` runs under the
        git-raising wrapper, so any git call is the reported reason INV-28:git-under-public."""
        if profile == "public":
            try:
                with no_git():
                    rep, _ = validate.run_v2(self.path, profile)
            except GitForbidden as e:
                return Reported({"INV-28:git-under-public"}), [str(e)]
        else:
            rep, _ = validate.run_v2(self.path, profile)
        return Reported(rep.codes()), rep.lines()

    def mirror(self, name="mirror"):
        """The public snapshot of HEAD: HEAD's committed bytes in a fresh one-commit repository (no history)."""
        return self.f.mirror(self, name)

    def mutated_copy(self, name="mut"):
        return self.f.mutated_copy(self, name)


# ---------------------------------------------------------------- fixture paths (the one naming authority)
#: A fixture path must be one native Windows can hold, whatever platform the selftest runs on (the pre-push hook and
#: the release run it on Windows). The component rule is CPython's: ``Lib/ntpath.py:_isreservedname`` (per
#: component, as supplied: a trailing space or dot, a reserved character ``<>:"/\|?*`` or control character, a DOS
#: device name such as ``CON`` / ``NUL.txt`` / ``COM1``), importable on every platform. Windows also folds case, so two
#: sibling names that differ only in case are one name there. The length rule: ``MAX_PATH`` (260 with the NUL) less
#: a declared allowance for the Windows temporary-directory prefix the factory's root sits under
#: (``C:\Users\<user>\AppData\Local\Temp\evf-xxxxxxxx``), so a path relative to the factory root has at most
#: ``WINDOWS_REL_BUDGET`` characters.
WINDOWS_MAX_PATH = 260
WINDOWS_ROOT_ALLOWANCE = 80
WINDOWS_REL_BUDGET = WINDOWS_MAX_PATH - 1 - WINDOWS_ROOT_ALLOWANCE - 1
#: The longest label-derived part of a fixture directory name (the rest is ``NNN-<kind>-``).
FIXTURE_LABEL_MAX = 32
_WIN_SEPARATORS = ("/", "\\")


#: CPython 3.14.7's own Windows name tables (``Lib/ntpath.py``: ``_reserved_chars``, ``_reserved_names``); G21
#: asserts they equal ``ntpath``'s, so a change of CPython's rule is RED here, never silent.
_WIN_RESERVED_CHARS = frozenset({chr(i) for i in range(32)} | set('"*:<>?|/\\'))
_WIN_RESERVED_NAMES = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
                                | {f"{p}{d}" for p in ("COM", "LPT") for d in "123456789\u00b9\u00b2\u00b3"})


def windows_name_problem(name):
    """Why native Windows cannot hold the path component ``name`` (exactly as supplied), or None. The verdict is a
    port of CPython's per-component rule ``Lib/ntpath.py:_isreservedname`` over its own tables: a trailing space or
    dot, a reserved character (``<>:"|?*``, a separator, a control character) or a DOS device name with or without
    an extension, in any case. It is NOT ``ntpath.isreserved``, which first strips a drive (``splitroot``) and so
    reads ``a:b`` as the drive ``a:`` and the name ``b``: here a colon is a reserved character on its own. Added:
    the empty name and a component over 255 characters (NTFS)."""
    if name in (".", ".."):
        return None
    if name == "":
        return "is empty"
    if any(s in name for s in _WIN_SEPARATORS):
        return "holds a path separator"
    if name[-1:] in (" ", "."):
        return "ends in a space or a dot"
    bad = sorted(set(name) & _WIN_RESERVED_CHARS)
    if bad:
        return f"holds the reserved character(s) {''.join(bad)!r}"
    if name.partition(".")[0].rstrip(" ").upper() in _WIN_RESERVED_NAMES:
        return "is a reserved device name"
    return None if len(name) <= 255 else f"is {len(name)} characters long (more than 255)"


def windows_path_problems(rel, verbatim=False):
    """Every reason native Windows cannot hold ``rel`` (a path relative to a factory root: a string, ``/`` or ``\\``
    separated, or the list of its components) as a fixture path: a component rule (``windows_name_problem``) or the
    length budget. ``verbatim``: the components come from a ``\\\\?\\`` path, which Windows does not normalise, so a
    ``.`` or ``..`` component is a name it cannot create."""
    parts = str(rel).replace("\\", "/").split("/") if isinstance(rel, str) else list(rel)
    rel = "/".join(parts)
    out = [f"{rel!r}: component {c!r} {why}" for c in parts if (why := windows_name_problem(c))]
    if verbatim:
        out += [f"{rel!r}: component {c!r} is a relative component, which a verbatim (\\\\?\\) path does not "
                f"resolve" for c in parts if c in (".", "..")]
    if len(rel) > WINDOWS_REL_BUDGET:
        out.append(f"{rel!r}: {len(rel)} characters, more than the budget {WINDOWS_REL_BUDGET} (MAX_PATH "
                   f"{WINDOWS_MAX_PATH} less a {WINDOWS_ROOT_ALLOWANCE}-character temporary-directory prefix)")
    return out


def fixture_label(label):
    """THE derivation of the label part of a fixture directory name from a caller's label (a control id, a case
    description, a slice of one): at most ``FIXTURE_LABEL_MAX`` characters, every reserved or separator character
    replaced by ``_``, no trailing space or dot, never a device name, never empty. A label that is already a valid
    short name is returned unchanged. The result always satisfies ``windows_name_problem``."""
    s = "".join("_" if (c in '<>:"|?*/\\' or ord(c) < 32) else c for c in str(label))
    s = s[:FIXTURE_LABEL_MAX].rstrip(" .")
    if windows_name_problem(s):                      # the empty label, a device name
        s = "_" + s
    return s


def fixture_dir(parent, n, kind, label):
    """THE name of every directory the factory (and the v1 selftest's context) makes for a tree: ``parent /
    "NNN-<kind>-<fixture_label(label)>"``. Refuses (SetupError) a result Windows could not hold, so a derivation
    fault is loud at the site, before anything is made."""
    name = f"{n:03d}-{kind}-{fixture_label(label)}"
    why = windows_name_problem(name)
    if why:
        raise SetupError(f"fixture directory name {name!r} {why} (Windows cannot hold it)")
    FIXTURE_NAMES.append((str(label), name))
    return Path(parent) / name


#: (caller's label, directory name) of every tree directory ``fixture_dir`` named in this process (G21).
FIXTURE_NAMES = []


_WIN_SEP = re.compile(r"[\\/]")


def _win_parse(s, cwd):
    """Which directory the supplied Windows path ``s`` names, as native Windows decides it, keeping every supplied
    component spelling: ``(prefix, components, verbatim)``, or None (``s`` needs a cwd and ``cwd`` is not absolute).
    A lexical port of the path-type step of ``GetFullPathNameW`` (``ntdll!RtlGetFullPathName_U`` after
    ``RtlDetermineDosPathNameType_U``), WITHOUT its last-segment rewrite (the trailing space / dot strip, the device
    name mapping): those rewrite the names the audit validates. The types (a separator is ``\\`` or ``/``):
    verbatim ``\\\\?\\`` (exactly four backslashes: ``\\`` only separates, nothing is normalised); local device
    (``\\\\.\\`` and every other separator mix of ``\\\\.\\`` / ``\\\\?\\``: the prefix ``\\\\.``, whose next
    component a ``..`` can remove); UNC (prefix ``\\\\server\\share``); drive absolute ``X:\\`` (prefix ``X:``; the
    drive is any one character before a colon, as ``ntpath.splitroot``); drive relative ``X:rest`` (the cwd when the
    cwd is on drive ``X:``, case-folded, else ``X:\\``: the per-drive ``=X:`` variable of a Windows process is not
    modelled, Windows' own fallback); rooted ``\\rest`` (the cwd's drive or share); relative (the cwd)."""
    if s.startswith("\\\\?\\"):
        return "\\\\?", s[4:].split("\\"), True
    if len(s) >= 4 and s[0] in "\\/" and s[1] in "\\/" and s[2] in ".?" and s[3] in "\\/":
        return "\\\\.", _WIN_SEP.split(s[4:]), False
    if len(s) >= 2 and s[0] in "\\/" and s[1] in "\\/":
        parts = _WIN_SEP.split(s[2:])
        return "\\\\" + "\\".join(parts[:2]), parts[2:], False
    if s[1:2] == ":" and s[2:3] and s[2] in "\\/":
        return s[:2], _WIN_SEP.split(s[3:]), False
    here = _win_parse(cwd, None) if cwd is not None else None    # the cwd itself must be absolute
    if here is None:
        return None
    if s[1:2] == ":":
        if _win_volume(*here)[0] == ntpath.normcase(s[:2]):
            return here[0], here[1] + _WIN_SEP.split(s[2:]), here[2]
        return s[:2], _WIN_SEP.split(s[2:]), False
    if s[:1] in "\\/":
        return here[0], _WIN_SEP.split(s[1:]), here[2]
    return here[0], here[1] + _WIN_SEP.split(s), here[2]


def _win_segment(c):
    """A non-final path segment as ``GetFullPathNameW`` resolves it: a segment followed by a separator that ends in a
    period loses that one period (``Temp.\\`` is ``Temp\\``, ``Temp..\\`` is ``Temp.\\``); a segment of periods only
    is a name and is kept; trailing spaces are kept (``mid \\`` is a directory ``mid ``). Only the LAST segment loses
    every trailing period and space, which is not applied here (it rewrites the names the audit validates)."""
    return c[:-1] if c.endswith(".") and c.strip(".") else c


def _win_volume(prefix, parts, verbatim):
    """The directory ``_win_parse``'s result names, comparable across spellings: ``(volume, components)``, both
    ``ntpath.normcase``-folded (Windows folds case). Except in a verbatim path: ``.``, empty components and ``..``
    (with the component before it) are collapsed first, then every other component is resolved as Windows resolves
    a segment followed by a separator (``_win_segment``), as in ``RtlGetFullPathName_U``. The last component of a
    created path is resolved the same way, not by Windows' last-segment rule: the period rule never empties a
    segment, so containment is the same, and the names the audit validates are the supplied ones, not these.
    ``\\\\?\\X:`` / ``\\\\.\\X:`` are the drive ``X:`` and ``\\\\?\\UNC\\s\\h`` / ``\\\\.\\UNC\\s\\h`` the share
    ``\\\\s\\h`` (the same ``\\??\\`` object)."""
    if not verbatim:
        out = []
        for c in parts:
            if c == "..":
                if out:
                    out.pop()
            elif c not in ("", "."):
                out.append(_win_segment(c))
        parts = out
    elif parts and parts[-1] == "":
        parts = parts[:-1]                              # one trailing separator
    if prefix in ("\\\\?", "\\\\."):
        if parts and len(parts[0]) == 2 and parts[0][1] == ":":
            prefix, parts = parts[0], parts[1:]
        elif len(parts) >= 3 and parts[0].upper() == "UNC":
            prefix, parts = "\\\\" + parts[1] + "\\" + parts[2], parts[3:]
    fold = ntpath.normcase
    return fold(prefix), [fold(c) for c in parts]


def supplied_parts(path, root, flavour=os.path, cwd=os.getcwd):
    """The components of the created ``path`` below the watched ``root``, exactly as the caller supplied them, and
    whether they come from a verbatim (``\\\\?\\``) path: ``(components, verbatim)``, or None when ``path`` is not
    below ``root``. Lexical only, never an OS call: on native Windows ``os.path.abspath`` is ``GetFullPathNameW``,
    which strips a trailing space or dot from the last component and maps a device name (``NUL.txt``) to
    ``\\\\.\\NUL`` outside the root, i.e. rewrites the very names the rule rejects.

    Under ``ntpath`` the directory a path names is decided by ``_win_parse`` / ``_win_volume`` for every Windows
    path type (absolute, rooted, drive-relative, relative, UNC, ``\\\\?\\`` / ``\\\\.\\``, either separator), the
    root through the same pair; the root is matched by the shortest prefix of the supplied components that names
    it, so ``.``, ``..`` or doubled separators in the root's spelling match too. Under ``posixpath`` (absolute or
    relative, nothing else): the path is made absolute by concatenating the cwd, containment is decided by its
    ``normpath`` (a ``..`` that leaves the root is outside)."""
    try:
        s = os.fsdecode(os.fspath(path))
    except (TypeError, ValueError):
        return None
    if flavour.sep == "\\":
        got = _win_parse(s, cwd())
        r = _win_parse(os.fsdecode(os.fspath(root)), cwd())
        if got is None or r is None:
            return None
        vroot = _win_volume(*r)
        prefix, parts, verbatim = got
        whole = _win_volume(prefix, parts, verbatim)
        n = len(vroot[1])
        if whole[0] != vroot[0] or whole[1][:n] != vroot[1] or len(whole[1]) <= n:
            return None
        for i in range(len(parts) + 1):
            if _win_volume(prefix, parts[:i], verbatim) == vroot:
                # non-empty: the path's components are strictly below the root (checked above)
                rest = parts[i:]
                if verbatim:
                    return (rest[:-1] if rest[-1:] == [""] else rest), True
                return [c for c in rest if c != ""], False
        return None
    if not flavour.isabs(s):
        s = cwd().rstrip("/") + "/" + s                 # POSIX: a relative path is relative to the cwd
    nroot = flavour.normcase(flavour.normpath(root))
    whole = flavour.normcase(flavour.normpath(s))
    if not whole.startswith(nroot.rstrip(flavour.sep) + flavour.sep):
        return None
    drive, top, tail = flavour.splitroot(s)
    parts = tail.split("/")
    prefix = drive + top
    for i in range(len(parts)):
        if flavour.normcase(flavour.normpath(prefix)) == nroot:
            # non-empty: the path's normpath is strictly below the root (checked above)
            return [c for c in parts[i:] if c != ""], False
        prefix = flavour.join(prefix, parts[i])
    return None


def supplied_rel(path, root, flavour=os.path, cwd=os.getcwd):
    """``supplied_parts``'s components ``/``-joined (None when ``path`` is not below ``root``)."""
    got = supplied_parts(path, root, flavour, cwd)
    return None if got is None else "/".join(got[0])


class PathAudit:
    """Records every path created under a watched root, at creation, and checks it against the Windows rules
    (``windows_path_problems``; sibling names that fold to one name on Windows). Creation is observed through
    CPython's audit events (``sys.addaudithook``: ``open`` with a write or create flag, ``os.mkdir``, the target of
    ``os.rename`` / ``os.replace`` / ``os.symlink`` / ``os.link``), i.e. inside the real entry points, so no
    creation site can bypass it (a tree removed before the run ends was still recorded). ``sweep`` walks a root
    before it is removed for the names a subprocess (git) made. One process-wide hook; audits register with it."""

    _active = []
    _hooked = False
    _WRITE = os.O_WRONLY | os.O_RDWR | os.O_CREAT
    temp_roots = []          # every ``tempfile.mkdtemp`` directory made in this process since the hook was installed
    watched_ever = set()     # every root any audit watched

    def __init__(self, log=False, flavour=os.path, cwd=os.getcwd):
        self.flavour = flavour   # the path module the audit reasons in (lexically): the host's, or ntpath (G21)
        self.cwd = cwd           # the directory a relative creation path is relative to
        self.roots = []          # absolute root strings (lexically normalised)
        self.problems = []       # (root, text)
        self.seen = 0            # paths checked
        self.log = [] if log else None   # (root, rel) of every path checked, when asked (G21's entry-point arm)
        self._names = {}         # (root, parent rel) -> {upper name: name}: case-folding collisions

    @classmethod
    def install(cls):
        """Install the one process-wide hook (idempotent; done when this module is imported, so every temporary
        root made afterwards is seen)."""
        if not cls._hooked:
            sys.addaudithook(cls._hook)
            cls._hooked = True

    @classmethod
    def _hook(cls, event, args):
        if event == "tempfile.mkdtemp":
            cls.temp_roots.append(os.path.abspath(os.fsdecode(args[0])))
            return
        if not cls._active:
            return
        if event == "open":
            if len(args) < 3 or not isinstance(args[2], int) or not args[2] & cls._WRITE:
                return
            p = args[0]
        elif event == "os.mkdir":
            p = args[0]
        elif event in ("os.rename", "os.symlink", "os.link"):
            p = args[1]
        else:
            return
        if not isinstance(p, (str, bytes, os.PathLike)):
            return
        for a in list(cls._active):
            a.note(p)

    def _root(self, root):
        r = os.fsdecode(os.fspath(root))
        return self.flavour.normpath(r if self.flavour.isabs(r) else self.flavour.join(self.cwd(), r))

    def watch(self, root):
        PathAudit.install()
        self.roots.append(self._root(root))
        PathAudit.watched_ever.add(self.roots[-1])
        if self not in PathAudit._active:
            PathAudit._active.append(self)
        return self

    def unwatch(self, root=None):
        if root is not None:
            r = self._root(root)
            self.roots = [x for x in self.roots if x != r]
        if (root is None or not self.roots) and self in PathAudit._active:
            PathAudit._active.remove(self)

    def note(self, path):
        """Check one created path (absolute, or relative to the cwd) if it lies under a watched root. The components
        checked are the ones the caller SUPPLIED (``supplied_parts``): no OS normalisation runs first, so a name native
        Windows would rewrite (a trailing space or dot) or move out of the root (a device name) is still seen."""
        for r in self.roots:
            got = supplied_parts(path, r, self.flavour, self.cwd)
            if got is None:
                continue
            parts, verbatim = got
            rel = "/".join(parts)
            self.seen += 1
            if self.log is not None:
                self.log.append((r, rel))
            for t in windows_path_problems(parts, verbatim):
                self.problems.append((r, t))
            parent, _, leaf = rel.rpartition("/")
            names = self._names.setdefault((r, parent), {})
            other = names.setdefault(leaf.upper(), leaf)
            if other != leaf:
                self.problems.append((r, f"{rel!r}: {leaf!r} and {other!r} are one name on Windows (case)"))
            return

    def sweep(self, root):
        """Check every name under ``root`` as it is now (what subprocesses made); called before a root is removed."""
        root = self._root(root)
        if not os.path.isdir(root):
            return
        watched = root in self.roots
        if not watched:
            self.roots.append(root)
        for dp, dns, fns in os.walk(root):
            for n in dns + fns:
                self.note(os.path.join(dp, n))
        if not watched:
            self.roots.remove(root)


#: THE audit of every fixture path the evidence selftests create (the v1 context's root and every factory root).
PATH_AUDIT = PathAudit()
PathAudit.install()
#: The temporary roots of the evidence tooling that are not fixture trees, so no audit watches them (G21 names any
#: other unwatched ``mkdtemp`` root of the process).
UNWATCHED_TEMP_ROOTS = {"evidence-objects-": "closure's scratch object directory (git-named object files only)"}


class Factory:
    def __init__(self, real_root, tmp=None, keep=False):
        self.real = Path(real_root)
        self.tmp = Path(tmp) if tmp else Path(tempfile.mkdtemp(prefix="evf-"))
        PATH_AUDIT.watch(self.tmp)
        self.keep = keep
        self.env = core.isolated_git_env(self.tmp / "_git", ceiling=self.tmp.parent)
        os.environ.update(self.env)
        for k in ("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"):
            os.environ.pop(k, None)
        self.n = 0
        self.fake = self._make_fake()
        self.created = []          # (path, kind): the T9 audit's record of every tree this factory made

    # -- the fake build-info stamp (the binary binding of a v2 record, v1 req 4.1 item 4)
    def _make_fake(self):
        d = self.tmp / "_bin"
        d.mkdir(parents=True, exist_ok=True)
        py = d / "fake_pyths.py"
        put(py, "import json, sys, pathlib\nans = json.loads(pathlib.Path(__file__).with_suffix('.json')"
                      ".read_text())\nif sys.argv[1:] == ['build-info']:\n    print(json.dumps(ans, sort_keys=True, "
                      "separators=(',', ':')))\n    sys.exit(0)\nsys.exit(2)\n")
        return launcher(d, "fake_pyths", py)

    def subject_run(self, repo):
        h = repo.head()
        put(self.fake.with_name("fake_pyths.json"), json.dumps(
            {"commit": h, "dirty": False, "name": "pythscribe", "schema": 1, "version": V}))
        return write.SubjectRun.start(self.fake, repo.path)

    # -- the one factory function (both modes)
    def repo(self, kind, name="r", control=None, producers=None, policies=None, assumptions=None, files=None,
             v1_history=None):
        """A new tree of setup ``kind`` (fixture | control). ``control``: (id, case subjects list) for a control
        tree. ``producers``/``policies``/``assumptions``: legal registrations merged into the copies of the dev
        registries. ``v1_history``: a callable(repo) run on a v1-era first commit (the v1 registry only, no
        assumptions.json, v1 records) before the cutover commit, as the real history (migration controls)."""
        if kind not in ("fixture", "control"):
            raise SetupError(f"unknown setup kind {kind!r}")
        if (kind == "control") != (control is not None):
            raise SetupError("a control tree names its registered control; a fixture names none")
        self.n += 1
        path = fixture_dir(self.tmp, self.n, kind, name)
        path.mkdir(parents=True)
        core.git(path, "init", "-q")
        a = path / "assurance"
        a.mkdir()
        for fn in ("evidence.schema.json", "producers.schema.json"):
            shutil.copy2(self.real / "assurance" / fn, a / fn)
        reg = merge_registry(json.loads((self.real / core.REGISTRY).read_text()), {"producers": producers or {}})
        if producers:
            reg["registry_version"] = reg["registry_version"] + 1
        put(a / "producers.json", json.dumps(reg, indent=2, sort_keys=True) + "\n")
        put(path / core.EVIDENCE, b"")
        shutil.copytree(self.real / "tools" / "evidence", path / "tools" / "evidence",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".evidence.lock"))
        fx = path / "tests" / "assurance" / "fixtures"
        fx.mkdir(parents=True)
        for fn in ("v1_corpus.jsonl", "v2_check_table.json", "v2_relation.json"):
            shutil.copy2(self.real / "tests" / "assurance" / "fixtures" / fn, fx / fn)
        (path / "scripts").mkdir()
        shutil.copy2(self.real / "scripts" / "evidence_gate.sh", path / "scripts" / "evidence_gate.sh")
        put(path / core.SNAPSHOT_SCRIPT, _synth_snapshot())
        (path / "docs").mkdir()
        shutil.copy2(self.real / core.ORACLE_POLICY, path / core.ORACLE_POLICY)
        shutil.copy2(self.real / ".gitattributes", path / ".gitattributes")
        put(path / "Cargo.toml", f'[workspace]\nmembers = []\n\n[workspace.package]\nversion = "{V}"\n')
        put(path / "README.md", "# fixture\n")
        put(path / ".gitignore", "__pycache__/\n*.pyc\n")
        put(path / core.TRUST, "# Trust manifest (fixture)\n\n<!-- evidence:begin external-corpora -->\n"
                                       "<!-- evidence:end external-corpora -->\n")
        for rel, b in {**fixture_corpus_files(), **(files or {})}.items():
            (path / rel).parent.mkdir(parents=True, exist_ok=True)
            put(path / rel, b)
        put(path / "tests" / "conformance" / "harness.py", "# fixture harness\n")
        repo = Repo(self, path, kind)
        self._render(repo)
        repo.commit("fixture base (v1 era)")
        if v1_history is not None:
            v1_history(repo)
        pol = merge_registry(json.loads((self.real / v2.POLICIES).read_text()), policies or {})
        marker = None
        if control is not None:
            cid, case = control
            pol.setdefault("controls", {})[cid] = {"1": {"subjects": case}}
            marker = f"{cid}@1"
        asm = merge_registry(json.loads((self.real / v2.ASSUMPTIONS).read_text()), assumptions or {})
        for pid, e in (producers or {}).items():
            for p in e["paths"]:
                for k in v2.RELATION[e["mechanism"]]["kinds"]:
                    if k != "UNKNOWN":
                        asm["required"].setdefault(f"{pid}/{p}/{k}", {"1": []})
        put(a / "policies.json", json.dumps(pol, indent=2, sort_keys=True) + "\n")
        put(a / "assumptions.json", json.dumps(asm, indent=2, sort_keys=True) + "\n")
        shutil.copy2(self.real / v2.SCHEMA_V2, a / "evidence.v2.schema.json")
        if marker:
            put(path / v2.MARKER, marker + "\n")
        repo.marker = marker
        self._render(repo)                   # the views of a cutover tree are the v2 views (section 7)
        repo.commit("cutover")
        self.created.append((str(path), kind))
        return repo

    def _render(self, repo):
        from tools.evidence import render
        t = repo.path / core.TRUST
        if v2.cutover(repo.path):
            records, reg, ck, _ = render.v2_state(repo.path)
            put(repo.path / core.REPORT, render.report_v2(records, reg, ck).encode())
            put(t, render.render_regions_v2(t.read_text(encoding="utf-8"), records, reg, ck).encode())
            return
        records, reg = render.load(repo.path)
        put(repo.path / core.REPORT, render.report(records, reg).encode())
        put(t, render.render_regions(t.read_text(encoding="utf-8"), records, reg).encode())

    def render(self, repo):
        self._render(repo)

    def mirror(self, src, name="mirror"):
        import io
        import tarfile
        self.n += 1
        dst = fixture_dir(self.tmp, self.n, "mirror", name)
        dst.mkdir()
        tar = core.git(src.path, "archive", "HEAD").stdout
        with tarfile.open(fileobj=io.BytesIO(tar)) as tf:
            tf.extractall(dst, filter="data")
        core.git(dst, "init", "-q")
        core.git(dst, "add", "-A")
        core.git(dst, "commit", "-q", "-m", "Release (snapshot)")
        put(dst / MUTATED_SENTINEL, "mirror\n")
        self.created.append((str(dst), "mutated-copy"))
        return Repo(self, dst, "mutated-copy", src.marker)

    def snapshot(self, src, name="snapshot", parent=None, work_tree=False):
        """A source snapshot of ``src`` with NO ``.git``, in a new directory (under ``parent``, e.g. inside another
        work tree, or the factory's tmp): ``git archive HEAD`` unpacked (git's archive applies the checkout
        conversion of ``src``'s config and attributes, ``convert_to_working_tree``, so each file holds the bytes a
        checkout of ``src`` under its policy holds), or with ``work_tree`` a copy of the working files as they are.
        Not a repository: no setup kind applies; recorded for T9."""
        import io
        import tarfile
        self.n += 1
        dst = fixture_dir(parent if parent is not None else self.tmp, self.n, "snapshot", name)
        if work_tree:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src.path, dst, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        else:
            dst.mkdir(parents=True)
            tar = core.git(src.path, "archive", "HEAD").stdout
            with tarfile.open(fileobj=io.BytesIO(tar)) as tf:
                tf.extractall(dst, filter="data")
        self.created.append((str(dst), "snapshot"))
        return dst

    def copy_closure(self, src, dst, commit):
        """Copy the closure entries (index lines + projection files) of ``commit`` from ``src`` into ``dst``."""
        lines = [ln for ln in closure.read_index(src.path).split(b"\n") if ln]
        have = set(closure.read_index(dst.path).split(b"\n"))
        add = []
        for ln in lines:
            e = core.parse_line(ln)
            if e["commit"] == commit and ln not in have:
                add.append(ln)
                if e["projection_sha256"]:
                    b = (src.path / closure.PROJ_DIR / e["projection_sha256"]).read_bytes()
                    closure.write_content_file(dst.path, closure.PROJ_DIR, b)
        if add:
            put(dst.path / closure.INDEX, b"".join(x + b"\n" for x in add), append=True)

    def control_copy(self, src, name="copy"):
        """A byte copy (work tree and .git) of a CONTROL tree: the same committed marker, so still a control tree
        (its write phase runs only here, INV-26); recorded for the T9 audit like every tree this factory makes."""
        if src.kind != "control":
            raise SetupError("control_copy of a tree that is not a control repository")
        self.n += 1
        dst = fixture_dir(self.tmp, self.n, "control", name)
        shutil.copytree(src.path, dst, symlinks=True)
        self.created.append((str(dst), "control"))
        return Repo(self, dst, "control", src.marker)

    def mutated_copy(self, src, name="mut"):
        self.n += 1
        dst = fixture_dir(self.tmp, self.n, "mutated-copy", name)
        shutil.copytree(src.path, dst, symlinks=True)
        put(dst / MUTATED_SENTINEL, "mutated-copy\n")
        self.created.append((str(dst), "mutated-copy"))
        return Repo(self, dst, "mutated-copy", src.marker)

    def cleanup(self):
        PATH_AUDIT.sweep(self.tmp)                  # what subprocesses made, before the root goes
        PATH_AUDIT.unwatch(self.tmp)
        if not self.keep:
            shutil.rmtree(self.tmp, ignore_errors=True)


# ---------------------------------------------------------------- the one tree initialiser and the T9 audit (INV-26)
#: Every temporary tree an evidence harness creates is initialised here, under one of these purposes. A v2 tree
#: (one that carries the v2 cutover) is only ever made by ``Factory.repo`` (a setup kind: fixture / control /
#: mutated-copy); the other purposes are trees the v2 setup kinds do not model, each named with its reason.
TREE_PURPOSES = {
    "v2-setup": "a fixture / control / mutated-copy repository (Factory.repo, spec 5.10)",
    "v1-pre-cutover": "a v1 (pre-cutover) ledger tree of the v1 selftest, gate drills or release drills: no v2 "
                      "schema, so no v2 record and no setup kind applies",
    "mirror": "a public-mirror work tree a release drill fills with the real snapshot script",
    "bare-remote": "a bare repository standing in for a remote (no working tree, no ledger)",
    "enclosing": "a work tree standing in for a repository that encloses a fixture root (G21: git discovery stops "
                 "at the root)",
}


def init_repo(path, *, purpose, env=None, bare=False, branch=None):
    """THE initialiser of every temporary evidence tree (T9). Refuses an unregistered purpose, and refuses a
    non-v2 purpose for a tree that already carries the v2 cutover (that tree must be a Factory setup kind)."""
    if purpose not in TREE_PURPOSES:
        raise SetupError(f"unregistered temporary-tree purpose {purpose!r}")
    path = Path(path)
    if purpose != "v2-setup" and (path / v2.SCHEMA_V2).exists():
        raise SetupError(f"a v2 tree made outside the factory's setup kinds ({purpose}): use Factory.repo")
    args = ["init", "-q"] + (["--bare"] if bare else []) + (["-b", branch] if branch else [])
    if bare:
        return core.git(path.parent, *args, str(path), env=env)
    return core.git(path, *args, env=env)


def audit_roots(real):
    """The modules the T9 audit covers: every module of the evidence tooling and its harnesses, and every test or
    script that imports ``tools.evidence`` (derived by scanning, never hand-listed)."""
    real = Path(real)
    out = set((real / "tools" / "evidence").glob("*.py")) | set((real / "tests" / "assurance").glob("*.py"))
    for d in ("tests", "scripts"):
        for q in (real / d).rglob("*.py"):
            try:
                t = q.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if re.search(r"from tools\.evidence import|import tools\.evidence", t):
                out.add(q)
    return sorted(out)


def audit_sources(paths):
    """Every code path that creates a temporary tree goes through ``init_repo``: a raw ``git init`` (or a second
    factory) anywhere in ``paths`` other than this module is a violation (V26d, T9)."""
    bad = []
    pat = re.compile(r"""(["']git["']\s*,\s*["']init["']|\.git\([^)]*["']init["']|git\s+init\b)""")
    for p in paths:
        p = Path(p)
        if p.name == "factory.py" and p.parent.name == "evidence":
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if pat.search(line):
                bad.append(f"{p}:{i}: tree created outside the repository factory")
    return bad


# ---------------------------------------------------------------- the control runner
class Reported(frozenset):
    """A reason-code set the SHIPPED path reported (the validator, a writer refusal, a successful write).
    Only the helpers of this module construct one (``Repo.validate``, ``refusal``, ``write_ok``, ``codes_of``);
    every set operation on it returns a plain ``frozenset``/``set``, so a filtered, united or literal set is
    not ``Reported`` and the runner fails a control that hands one over (T18: a control compares what the
    shipped path reported, never a set it manufactured)."""
    __slots__ = ()


def codes_of(messages):
    """Every bracketed reason code in ``messages`` (an API that reports ``[INV-n:slug] ...`` strings),
    unfiltered, as a Reported set; an empty message list is the empty report."""
    import re
    out = set()
    for m in messages:
        out |= set(re.findall(r"\[((?:INV|IMM|ANC|V1|W)[^\]]*)\]", str(m)))
    return Reported(out)


def control_id(label):
    """The registered control id a result label names (its first token, e.g. ``V30b``)."""
    return label.split()[0].rstrip(":") if label.split() else ""


class Runner:
    """Runs registered controls (T18). ``check`` passes a RED arm iff the fault and the twin are Reported
    (executed through the shipped path), the declared set is non-empty, the fault equals the declared set
    exactly and the twin is empty; ``green`` passes a GREEN arm iff its Reported set is empty. Every arm is
    recorded per control id (``arms``), so completeness is judged against the independent registry
    (``completeness``), never against what the controls chose to emit. Writer refusals are reported as
    {"W:refused"} when the needle is in the message."""

    def __init__(self, factory, verbose=True):
        self.f = factory
        self.results = []
        self.arms = []            # (control id, "red" | "green", ok)
        self.recorded = []        # (execution, label, "red" | "green", ok): the execution manifest's input
        self.current = None       # the CONTROLS execution running now (set by the selftest runner)
        self.unavailable_arms = []  # (execution, label, kind, capability): arms this platform could not run
        self.notes = []           # (execution, text): platform substitutions inside arms that ran
        self.verbose = verbose

    def _arm(self, label, kind, ok):
        self.arms.append((control_id(label), kind, ok))
        self.recorded.append((self.current, label, kind, ok))

    def write_phase(self, repo, fn):
        """The one entrypoint for a registered control's write phase: only in a control repository (INV-26)."""
        if repo.kind != "control":
            raise SetupError("control write phase outside a control repository (runner refused)")
        return fn()

    def _emit(self, cid, ok, txt):
        self.results.append((cid, ok, txt))
        if self.verbose:
            print(f"  {cid}: {txt}")
        return ok

    def check(self, cid, declared, fault, twin):
        declared = set(declared)
        why = []
        if not declared:
            why.append("declared reason set is empty (a RED control declares its reason)")
        if not isinstance(fault, Reported):
            why.append("fault set not reported by the shipped path (manufactured)")
        if not isinstance(twin, Reported):
            why.append("GREEN twin not executed (a literal or manufactured set)")
        red_ok = not why and set(fault) == declared
        twin_ok = isinstance(twin, Reported) and not twin
        ok = red_ok and twin_ok
        self._arm(cid, "red", red_ok)
        self._arm(cid, "green", twin_ok)
        txt = (f"RED as declared {sorted(declared)}" if ok else
               f"FAILED: reported {sorted(fault)} (declared {sorted(declared)}), twin {sorted(twin)}"
               + (f" [{'; '.join(why)}]" if why else ""))
        return self._emit(cid, ok, txt)

    def expect(self, cid, observed, expected):
        """A GREEN arm over a shipped OUTPUT that is not a reason set (bytes, levels, record ids): passes iff the
        observed value, read from the shipped path's output, equals the fixed expected value exactly."""
        ok = observed == expected
        self._arm(cid, "green", ok)
        return self._emit(cid, ok, "GREEN" if ok else f"FAILED: observed {observed!r}, expected {expected!r}")

    def expect_red(self, cid, observed, expected_fault):
        """A RED arm over a shipped OUTPUT that is not a reason set: the planted fault (a mutant of the code under
        test) must be VISIBLE in the observed output, i.e. the observed value equals the fault's fixed expected
        value (and so differs from the honest arm's expectation, which the paired ``expect`` asserts)."""
        ok = observed == expected_fault
        self._arm(cid, "red", ok)
        return self._emit(cid, ok, "RED as declared (fault visible)" if ok else
                          f"FAILED: observed {observed!r}, the planted fault should show {expected_fault!r}")

    def unavailable(self, cid, kind, token):
        """An arm THIS platform cannot run, recorded as unavailable (never as passed or failed): only with the
        ``Unavailable`` token the one builder returned (anything else fails the arm), and the gate names it unless
        the execution manifest declares the arm platform-capable for that capability (``platform_arms``)."""
        if not isinstance(token, Unavailable):
            self._arm(cid, kind, False)
            return self._emit(cid, False, f"FAILED: marked unavailable without the builder's token ({token!r})")
        self._arm(cid, kind, True)
        self.unavailable_arms.append((self.current, cid, kind, token.capability))
        return self._emit(cid, True, f"UNAVAILABLE on this platform ({token.capability}: {token.reason}); "
                                     "recorded, not run")

    def note(self, txt):
        """A platform substitution inside an arm that still ran (printed with the summary, never a verdict)."""
        self.notes.append((self.current, txt))
        if self.verbose:
            print(f"  note: {txt}")

    def green(self, cid, codes, lines=()):
        executed = isinstance(codes, Reported)
        ok = executed and not codes
        self._arm(cid, "green", ok)
        txt = "GREEN" if ok else (f"FAILED: {list(lines)[:3]}" if executed else
                                  f"FAILED: GREEN report not executed through the shipped path ({sorted(codes)})")
        return self._emit(cid, ok, txt)


# ---------------------------------------------------------------- control completeness (independent of controls)
CONTROL_REGISTRY = "tests/assurance/fixtures/v2_control_registry.json"
SPEC_VALIDATION = "specs/19-11-26-lib-evidence-schema/validation.md"
SPEC_REQUIREMENTS = "specs/19-11-26-lib-evidence-schema/requirements.md"


def parse_spec_controls(text):
    """{control id: [invariant, ...]} of every row of validation.md section 1 (the spec, not the controls)."""
    import re
    out, on = {}, False
    for ln in text.split("\n"):
        if ln.startswith("## "):
            on = ln.startswith("## 1. Controls")
            continue
        m = re.match(r"^\| (?:\u2605)?(V[0-9]+[a-z0-9]*)(?: \([^)]*\))? \| (INV-[0-9]+(?:, INV-[0-9]+)*) \|", ln)
        if on and m:
            out[m.group(1)] = m.group(2).split(", ")
    return out


def parse_spec_invariants(text):
    """The invariant ids of requirements.md section 4 (its table rows)."""
    import re
    out, on = [], False
    for ln in text.split("\n"):
        if ln.startswith("## "):
            on = ln.startswith("## 4. Invariants")
            continue
        m = re.match(r"^\| (INV-[0-9]+)(?: \([^)]*\))? \|", ln)
        if on and m:
            out.append(m.group(1))
    return out


def load_registry(root):
    return json.loads((Path(root) / CONTROL_REGISTRY).read_text(encoding="utf-8"))


def registry_errors(root, reg):
    """The pinned registry against the spec it is derived from (when the spec ships, i.e. under dev) and
    its own closure: every invariant has a registered control; exemptions are registered ids with a reason."""
    errs = []
    root = Path(root)
    ctl, invs, ex = reg.get("controls") or {}, reg.get("invariants") or [], reg.get("exempt") or {}
    if not ctl or not invs:
        errs.append("control registry empty")
    for k in ex:
        if k not in ctl or not isinstance(ex[k], str) or not ex[k].strip():
            errs.append(f"exemption {k} is not a registered control with a reason")
    added = reg.get("added") or {}
    for k in added:
        if k in ctl:
            errs.append(f"added control {k} collides with a spec control id")
        if not (isinstance(added[k], list) and added[k] and all(i in invs for i in added[k])):
            errs.append(f"added control {k} does not name registered invariants")
    covered = {i for k, v in ctl.items() if k not in ex for i in v}
    for i in invs:
        if i not in covered:
            errs.append(f"invariant {i} has no registered (non-exempt) control")
    vp, rp = root / SPEC_VALIDATION, root / SPEC_REQUIREMENTS
    if vp.exists():
        spec = parse_spec_controls(vp.read_text(encoding="utf-8"))
        if spec != ctl:
            d = sorted(set(spec) ^ set(ctl)) or sorted(k for k in spec if spec[k] != ctl.get(k))
            errs.append(f"control registry differs from {SPEC_VALIDATION} section 1: {d[:8]}")
    if rp.exists():
        if parse_spec_invariants(rp.read_text(encoding="utf-8")) != invs:
            errs.append(f"control registry invariants differ from {SPEC_REQUIREMENTS} section 4")
    return errs


def completeness(arms, reg):
    """Errors unless every registered, non-exempt control id has an executed RED arm AND an executed GREEN
    arm in ``arms`` (the runner's record of what ran), and every registered invariant has such a control. An
    empty ``arms`` is RED. Judged against the registry, never against which controls emitted results."""
    ctl, ex = dict(reg.get("controls") or {}, **(reg.get("added") or {})), reg.get("exempt") or {}
    if not arms:
        return ["no control executed (empty result list)"]
    seen = {}
    for k, kind, _ in arms:
        seen.setdefault(k, set()).add(kind)
    errs = []
    done = set()
    for k in sorted(ctl):
        if k in ex:
            continue
        miss = {"red", "green"} - seen.get(k, set())
        if miss:
            errs.append(f"registered control {k} has no executed {'/'.join(sorted(miss))} arm")
        else:
            done.add(k)
    for i in reg.get("invariants") or []:
        if not any(i in ctl[k] for k in done):
            errs.append(f"invariant {i} has no executed RED/GREEN control")
    return errs


def refusal(fn, needle):
    """{'W:refused'} when ``fn`` raises WriteRefused/SetupError naming ``needle``; else the message as a code."""
    try:
        fn()
    except (write.WriteRefused, SetupError) as e:
        return Reported({"W:refused"} if needle in str(e) else {f"W:wrong-reason: {str(e)[:160]}"})
    return Reported()


def write_ok(fn):
    """The twin of a writer control: the same write succeeds (empty set) or reports why not."""
    try:
        fn()
    except (write.WriteRefused, SetupError) as e:
        return Reported({f"W:refused: {str(e)[:160]}"})
    return Reported()


# ---------------------------------------------------------------- the execution manifest (T18, B4: coverage against an independent manifest)
#: Every execution the v2 runner performs (each CONTROLS entry: the spec's V rows, the added controls, the
#: producer and positive-path SPOTs, the runner's own Gc) with the EXACT multiset of the arms it must record,
#: as (label, "red" | "green"). Pinned and committed; the gate only reads it (a change to an execution's arms is
#: a reviewed manifest diff, never a re-derivation at gate time).
EXECUTION_MANIFEST = "tests/assurance/fixtures/v2_execution_manifest.json"


def load_manifest(root):
    return json.loads((Path(root) / EXECUTION_MANIFEST).read_text(encoding="utf-8"))


def manifest_errors(man, reg, executions):
    """The manifest's own closure and its agreement with the runner and the control registry: the runner's
    executions (``executions``, in CONTROLS order) are exactly the manifest's, each once; every execution
    requires at least one arm; every arm is a non-empty (label, red|green) pair; every non-exempt registered control (spec + added) is required with a RED and a GREEN arm."""
    ex = man.get("executions") if isinstance(man, dict) else None
    if not isinstance(ex, dict) or not ex:
        return ["execution manifest empty"]
    errs, seen = [], set()
    for e in executions:
        if e in seen:
            errs.append(f"runner execution {e} is registered twice")
        seen.add(e)
        if e not in ex:
            errs.append(f"runner execution {e} has no execution-manifest row")
    for e in ex:
        if e not in seen:
            errs.append(f"execution-manifest row {e} is not run by the runner")
    ctl = dict(reg.get("controls") or {}, **(reg.get("added") or {}))
    named = {}
    for e, arms in ex.items():
        if not isinstance(arms, list) or not arms:
            errs.append(f"execution-manifest row {e} requires no arm")
            continue
        for a in arms:
            if not (isinstance(a, list) and len(a) == 2 and isinstance(a[0], str) and a[0].strip()
                    and a[1] in ("red", "green")):
                errs.append(f"execution-manifest row {e} has a malformed arm {a!r}")
                continue
            named.setdefault(control_id(a[0]), set()).add(a[1])
    pa = man.get("platform_arms", [])
    if not isinstance(pa, list):
        errs.append("execution-manifest platform_arms is not a list")
        pa = []
    for row in pa:
        if not (isinstance(row, list) and len(row) == 4 and row[0] in ex and row[3] in PLATFORM_CAPABILITIES
                and [row[1], row[2]] in ex[row[0]]):
            errs.append(f"execution-manifest platform arm {row!r} is not [execution, one of its arms' label, kind, "
                        f"capability in {list(PLATFORM_CAPABILITIES)}]")
    for k in sorted(ctl):
        if k in (reg.get("exempt") or {}):
            continue
        miss = {"red", "green"} - named.get(k, set())
        if miss:
            errs.append(f"registered control {k} has no {'/'.join(sorted(miss))} arm in the execution manifest")
    return errs


def execution_completeness(recorded, man, unavailable=()):
    """Errors unless every manifest execution recorded EXACTLY its required arms (as a multiset of (label, kind)),
    each under that execution (``Runner.recorded``; an arm counts for the execution that ran it, never for the id
    its label names), and nothing ran outside the manifest. An empty record is RED. An arm recorded unavailable
    (``Runner.unavailable_arms``) is named unless the manifest's ``platform_arms`` declares that (execution, label,
    kind) platform-capable for the same capability."""
    from collections import Counter
    if not recorded:
        return ["no control executed (empty result list)"]
    ex = man["executions"]
    got = {}
    for e, label, kind, _ok in recorded:
        got.setdefault(e, Counter())[(label, kind)] += 1
    errs = []
    for e in ex:
        need, have = Counter((a[0], a[1]) for a in ex[e]), got.get(e, Counter())
        if not have:
            errs.append(f"required execution {e} recorded nothing")
            continue
        for (lab, kind), n in sorted((need - have).items()):
            errs.append(f"required execution {e} did not record its {kind} arm {lab!r}" + (f" (x{n})" if n > 1 else ""))
        for (lab, kind), n in sorted((have - need).items()):
            errs.append(f"execution {e} recorded a {kind} arm the manifest does not name: {lab!r}"
                        + (f" (x{n})" if n > 1 else ""))
    for e in sorted(set(got) - set(ex), key=str):
        errs.append(f"execution {e} is not in the execution manifest")
    decl = platform_arm_index(man)
    for e, label, kind, cap in unavailable:
        if decl.get((e, label, kind)) != cap:
            errs.append(f"execution {e} recorded the {kind} arm {label!r} unavailable ({cap}), which the manifest "
                        "does not declare platform-capable")
    return errs


#: The fixture capabilities an arm may be declared to need (``factory.Unavailable.capability``).
PLATFORM_CAPABILITIES = ("symlink",)


def platform_arm_index(man):
    """{(execution, label, kind): capability} of the manifest's ``platform_arms`` (rows ``[execution, label, kind,
    capability]``); malformed rows are left to ``manifest_errors``."""
    out = {}
    for row in (man.get("platform_arms") or []) if isinstance(man, dict) else []:
        if isinstance(row, list) and len(row) == 4:
            out[(row[0], row[1], row[2])] = row[3]
    return out


# ---------------------------------------------------------------- the ONE fixture-byte writer (B5, T3/T17)
def put(path, data, append=False):
    """THE writer of every file a factory generates (the v2 factory, the v2 and v1 selftests, the gate-tree
    builder): ``str`` is encoded UTF-8 with NO newline translation, ``bytes`` are written as they are, parents are
    created. Text mode is never used, so the bytes are the same on every host (a text-mode write translates "\n"
    to "\r\n" on Windows and encodes with the locale's code page; CPython ``textio.c``)."""
    path = Path(path)
    if isinstance(data, str):
        data = data.encode("utf-8")
    elif not isinstance(data, (bytes, bytearray)):
        raise TypeError(f"put: str or bytes, not {type(data).__name__}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "ab" if append else "wb") as fh:          # the one write site (write_sites' whitelist)
        fh.write(data)
    return path


class Unavailable:
    """A fixture capability this platform does not have (``symlink`` returns one instead of a link): the ONLY thing
    ``Runner.unavailable`` accepts, so an arm is recorded unavailable only where the one builder found the platform
    unable, never because a control chose to skip it."""
    __slots__ = ("capability", "reason")

    def __init__(self, capability, reason):
        self.capability, self.reason = capability, reason

    def __repr__(self):
        return f"Unavailable({self.capability!r}, {self.reason!r})"


#: The winerror of a symlink attempt without the privilege (Windows ``ERROR_PRIVILEGE_NOT_HELD``: no Developer
#: Mode and no ``SeCreateSymbolicLinkPrivilege``), and the POSIX errnos of a filesystem or platform with no
#: symlinks. Any other failure (EEXIST, ENOENT, EACCES on the directory, ...) is a fixture error and is raised.
SYMLINK_UNAVAILABLE_WINERROR = 1314
SYMLINK_UNAVAILABLE_ERRNO = frozenset(e for e in (getattr(errno, n, None) for n in ("EPERM", "EOPNOTSUPP",
                                                                                    "ENOTSUP", "ENOSYS")) if e)


def symlink(target, link):
    """THE builder of every symlink a fixture needs (B5: the platform is an axis, decided here once): makes ``link``
    pointing at ``target`` and returns True, or returns ``Unavailable("symlink", reason)`` when this platform cannot
    make one (``os.symlink`` missing or ``NotImplementedError``; ``winerror`` 1314 on Windows; EPERM / EOPNOTSUPP /
    ENOSYS on POSIX, ``symlink(2)`` on a filesystem without symlinks). CPython decides the capability the same way,
    by trying (``Lib/test/support/os_helper.py:can_symlink``). Every other error is raised: it is a broken fixture,
    never an unavailable arm."""
    link = Path(link)
    link.parent.mkdir(parents=True, exist_ok=True)
    fn = getattr(os, "symlink", None)
    if fn is None:
        return Unavailable("symlink", "os.symlink does not exist on this platform")
    try:
        fn(target, link)                                    # the one symlink site (symlink_sites' whitelist)
    except NotImplementedError as e:
        return Unavailable("symlink", f"os.symlink is not implemented here: {e}")
    except OSError as e:
        if getattr(e, "winerror", None) == SYMLINK_UNAVAILABLE_WINERROR:
            return Unavailable("symlink", f"no symlink privilege (WinError {e.winerror}: {e.strerror})")
        if getattr(e, "winerror", None) is None and e.errno in SYMLINK_UNAVAILABLE_ERRNO:
            return Unavailable("symlink", f"symlinks unsupported here ({errno.errorcode.get(e.errno, e.errno)}: "
                                          f"{e.strerror})")
        raise
    return True


#: The only functions besides ``symlink`` that call ``os.symlink`` deliberately (planted faults), per module. Pinned
#: by G20: adding one is a reviewed diff.
PLANTED_SYMLINK_SITES = {"tools/evidence/selftest_v2.py": ("_symlink_catch_all",)}


def symlink_sites(source, name="<src>"):
    """Every symlink made in ``source`` other than by THE builder (AST): a call of ``os.symlink`` or
    ``.symlink_to`` outside the body of ``symlink`` (and of the module's ``PLANTED_SYMLINK_SITES``). Returns ["<name>:<line>: <call>"]."""
    import ast
    tree = ast.parse(source)
    allowed = set()
    admit = ("symlink",) + PLANTED_SYMLINK_SITES.get(name, ())
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in admit and node.col_offset == 0:
            allowed |= {id(n) for n in ast.walk(node)}
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or id(node) in allowed:
            continue
        f = node.func
        if isinstance(f, ast.Attribute) and (f.attr == "symlink_to" or (
                f.attr == "symlink" and isinstance(f.value, ast.Name) and f.value.id == "os")):
            out.append(f"{name}:{node.lineno}: {ast.unparse(f)}(...)")
    return sorted(out, key=lambda x: int(x.split(":")[1]))


#: The modules that generate fixture trees; ``write_sites`` requires every file write in them to be ``put``.
FACTORY_MODULES = ("tools/evidence/factory.py", "tools/evidence/selftest_v2.py", "tools/evidence/selftest.py",
                   "tests/assurance/_gatetree.py")
_WRITE_ATTRS = frozenset({"write_text", "write_bytes"})
#: The only functions besides ``put`` whose text-mode writes are deliberate (planted faults / the emulation's own
#: witness, which must write through text mode), per module. Pinned by G20: adding one is a reviewed diff.
PLANTED_TEXT_WRITERS = {"tools/evidence/selftest_v2.py": ("_round3_factory_writes", "_text_mode_probe")}


def write_sites(source, name="<src>"):
    """Every file write in ``source`` that is not THE writer (AST, a whitelist over the whole module): a call of
    ``.write_text`` / ``.write_bytes``, or ``open`` / ``io.open`` / ``.open`` with a mode that writes ("w", "a",
    "x", "+", or a non-literal mode), outside the body of ``put`` (and of the module's ``PLANTED_TEXT_WRITERS``).
    Returns ["<name>:<line>: <call>"]."""
    import ast
    tree = ast.parse(source)
    allowed = set()
    admit = ("put",) + PLANTED_TEXT_WRITERS.get(name, ())
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in admit and node.col_offset == 0:
            allowed |= {id(n) for n in ast.walk(node)}
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or id(node) in allowed:
            continue
        f = node.func
        fname = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
        if fname in _WRITE_ATTRS:
            out.append(f"{name}:{node.lineno}: .{fname}(...)")
        elif fname == "open":
            owner = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else None
            if owner == "os":
                out.append(f"{name}:{node.lineno}: os.open(...)")
                continue
            if owner == "tarfile":
                continue                                              # an archive reader (no file is written)
            pos = 0 if isinstance(f, ast.Attribute) and owner != "io" else 1   # Path.open(mode) / open(file, mode)
            mode = node.args[pos] if len(node.args) > pos else next((k.value for k in node.keywords
                                                                     if k.arg == "mode"), None)
            if mode is None:
                continue                                              # read mode (the default)
            if not (isinstance(mode, ast.Constant) and isinstance(mode.value, str)) or set(mode.value) & set("wax+"):
                out.append(f"{name}:{node.lineno}: open(..., {ast.unparse(mode)})")
    return sorted(out, key=lambda x: int(x.split(":")[1]))


class windows_text_mode:
    """Emulate the Windows text-mode write on any host (a port of CPython's ``_pyio.TextIOWrapper``: ``_writenl =
    newline or os.linesep`` with ``os.linesep == "\r\n"``, and ``io.text_encoding``'s locale default as the release
    host's cp1252): while active, ``open`` / ``io.open`` (and so ``Path.write_text`` / ``Path.open``) in a text
    WRITE mode with ``newline=None`` write "\r\n" for "\n", and ``encoding=None`` / ``"locale"`` is cp1252.
    Reads and binary modes are unchanged. Natively on Windows it changes nothing (the host already does this)."""

    def __enter__(self):
        import builtins
        self._saved = (builtins.open, io.open)
        real = io.open

        def win_open(file, mode="r", buffering=-1, encoding=None, errors=None, newline=None, closefd=True,
                     opener=None):
            if "b" not in mode and set(mode) & set("wax") and "+" not in mode:
                if newline is None:
                    newline = "\r\n"
                if encoding in (None, "locale"):
                    encoding = "cp1252"
            return real(file, mode, buffering, encoding, errors, newline, closefd, opener)
        builtins.open = io.open = win_open
        return self

    def __exit__(self, *exc):
        import builtins
        builtins.open, io.open = self._saved


# ---------------------------------------------------------------- the ONE fixture-launcher authority (B5, T3/T17)
BATCH_SUFFIXES = (".cmd", ".bat")


def launcher(d, name, script, platform=None):
    """THE launcher of every fake executable a v2 fixture binds (the fake ``pyths`` build-info stamp, the fake
    engine interpreter): a file that runs ``script`` under this interpreter, startable WITHOUT a shell on
    ``platform`` (default: this host). Windows (``nt``): ``<name>.cmd`` (CreateProcess runs a batch file through
    cmd.exe; it never reads a ``#!`` line); POSIX: an executable ``#!/bin/sh`` file (execve reads the ``#!``).
    The launcher IS the bound file: its sha256 is what the binary binding checks and its argv is ``[launcher]``."""
    platform = os.name if platform is None else platform
    d, script = Path(d), Path(script)
    for p in (str(sys.executable), str(script)):
        if any(c in p for c in '"%\r\n'):
            raise SetupError(f"launcher: a path a batch file cannot quote literally: {p!r}")
    if platform == "nt":
        exe = d / f"{name}.cmd"
        put(exe, f'@"{sys.executable}" -E -s -S "{script}" %*\r\n'.encode("utf-8"))
        return exe
    if platform != "posix":
        raise SetupError(f"launcher: unknown platform {platform!r}")
    exe = d / name
    put(exe, f'#!/bin/sh\nexec "{sys.executable}" -E -s -S "{script}" "$@"\n'.encode("utf-8"))
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return exe


def win_argv(cmdline):
    """The argv a Windows C runtime parses from ``cmdline`` (the CommandLineToArgvW / MSVCRT rules that CPython's
    ``subprocess.list2cmdline`` is the inverse of): 2n backslashes + ``"`` -> n backslashes and a quote toggle;
    2n+1 backslashes + ``"`` -> n backslashes and a literal ``"``; other backslashes are literal; space/tab
    separate arguments outside quotes."""
    out, cur, i, inq, have = [], [], 0, False, False
    while i < len(cmdline):
        c = cmdline[i]
        if c == "\\":
            j = i
            while j < len(cmdline) and cmdline[j] == "\\":
                j += 1
            n = j - i
            if j < len(cmdline) and cmdline[j] == '"':
                cur.append("\\" * (n // 2))
                if n % 2:
                    cur.append('"')
                    i = j + 1
                else:
                    i = j
                have = True
                continue
            cur.append("\\" * n)
            i, have = j, True
            continue
        if c == '"':
            inq, have, i = not inq, True, i + 1
            continue
        if c in " \t" and not inq:
            if have:
                out.append("".join(cur))
            cur, have, i = [], False, i + 1
            continue
        cur.append(c)
        have, i = True, i + 1
    if have:
        out.append("".join(cur))
    return out


def windows_start(argv):
    """The process Windows starts for ``subprocess.run(argv)`` (``shell=False``), as CPython builds it
    (``Lib/subprocess.py:Popen._execute_child``, Windows branch: ``args = list2cmdline(argv)``, then
    ``_winapi.CreateProcess(None, args, ...)``). CreateProcess starts a PE image, or a batch file (``.cmd`` /
    ``.bat``) as ``cmd.exe /c <command line>``; any other file is refused (ERROR_BAD_EXE_FORMAT, WinError 193).
    Returns ``("batch", command line)`` or ``("image", command line)``; raises OSError otherwise."""
    import subprocess
    cmdline = subprocess.list2cmdline([str(a) for a in argv])
    first = Path(str(argv[0]))
    if first.suffix.lower() in BATCH_SUFFIXES:
        return "batch", cmdline
    try:
        head = first.read_bytes()[:2]
    except OSError as e:
        raise OSError(2, f"CreateProcess: {first} not found ({e})")
    if head == b"MZ":
        return "image", cmdline
    raise OSError(193, f"CreateProcess: {first} is not a valid Win32 application (no PE image, not a batch file)")


def windows_run(argv, timeout=None):
    """Run ``argv`` as Windows starts it. On Windows: natively (``subprocess.run``). Elsewhere: through
    ``windows_start`` and, for a batch launcher, cmd.exe's reading of the ONE line ``launcher`` writes
    (``@<command> %*``: the ``@`` echo-off prefix, ``%*`` replaced by the command line's arguments after the
    first, as cmd passes them), then the resulting argv. Returns a ``subprocess.CompletedProcess``."""
    import subprocess
    if timeout is None:
        timeout = core.HANG_GUARD_S
    if os.name == "nt":
        return subprocess.run([str(a) for a in argv], capture_output=True, timeout=timeout)
    kind, cmdline = windows_start(argv)
    if kind == "image":
        raise OSError(193, "a PE image cannot start on this host")
    lines = [ln for ln in Path(str(argv[0])).read_bytes().decode("utf-8").split("\r\n") if ln]
    if len(lines) != 1 or not lines[0].startswith("@") or not lines[0].endswith(" %*"):
        raise OSError(1, f"batch launcher is not the one-line form launcher() writes: {lines!r}")
    rest = win_argv(cmdline)[1:]
    return subprocess.run(win_argv(lines[0][1:-3]) + rest, capture_output=True, timeout=timeout)
