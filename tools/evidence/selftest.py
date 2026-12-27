"""Paired negative controls of the evidence gate (validation.md section 3, "Where" = selftest).

    python -E -s -S -m tools.evidence.selftest --profile public|dev [--only C4 C7 ...]

Every control runs on temporary copies inside temporary git repositories (so the
history walk is real), never on the real ``assurance/``. It spawns only ``git`` and a
fake ``build-info`` executable -- never a compiler, an oracle or a gate script (so it
cannot recurse into itself). Each mutant must go RED FOR THE STATED REASON (the
refusal/validator message is matched), and each clean case must be GREEN; a mutant
that stays green, or a clean case that goes red, makes the selftest exit 1.

Git in every temporary repository runs under ONE isolated configuration
(``core.isolated_git_env``, R4-S2): the verdict never depends on the caller's identity,
``commit.gpgsign``, ``core.hooksPath``, ``init.templateDir`` or ``core.autocrlf``.

The ``dev`` profile adds the dev-only controls (C13 a-iii and the R4-S1 pinned-object
checks iv-viii, C31 d, C32, C33, X1-B1 dev); ``public`` runs the rest.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

from tools.evidence import closure, core, render, scrub as scrub_mod, validate, write
from tools.evidence.factory import put

V = "0.2.9"
TODAY = "2026-09-25"
#: The third-party arm's committed environment lock (req 4.1 item 4b; codex x1 B1).
LOCK = "udfs/requirements.lock"
ENGINE_V = "0.61.2"
LOCK_BYTES = b"# UDF third-party engine arms (selftest fixture)\nnumba==0.61.2\n"
LOCK_SHA = hashlib.sha256(LOCK_BYTES).hexdigest()
_LINT_MOD = "tools.evidence." + "lint"        # built at runtime: this file never names it literally
#: A synthetic scrub authority with the real script's shape (used where the dev-only snapshot script
#: is absent: the public-profile selftest and every test fixture). Its two NEWEST alternatives each
#: cover a substitution, one through an escaped '.', so C32's SPOT and literal-prefix rule are
#: exercised on it exactly as on the real script. The terms are assembled from fragments so that
#: this file (in the scrub-checked identity set) never carries one literally.
_ZA, _ZB, _ZC = "zz_" + "scrub_probe", "zz_" + "probe_two", "zz_" + "probe"
SYNTH_TERM = _ZA
SYNTH_SNAPSHOT = (
    "#!/usr/bin/env bash\n# synthetic scrub authority (evidence selftest / test fixture)\n"
    f"FORBIDDEN='{_ZA}|{_ZB}|{_ZC}\\.three'\n"
    "find \"$1\" -type f -print0 | xargs -0 -r sed -i \\\n"
    f"    -e 's#{_ZA}#x#g' \\\n"
    f"    -e 's#{_ZB}[a-z]*#y#g' \\\n"
    f"    -e 's#{_ZC}\\.three#z#g'\n"
)
_SYNTH_SNAPSHOT = SYNTH_SNAPSHOT
_TRUST = ("# Trust manifest (selftest fixture)\n\n"
          "<!-- evidence:begin external-corpora -->\n<!-- evidence:end external-corpora -->\n")

# ---------------------------------------------------------------- fixture corpora (req 7 shapes)
_UP = {
    "p2w_golden": ("https://example.invalid/p2w", "programs/internal/", "MIT", ".py"),
    "nuitka_basics": ("https://example.invalid/nuitka", "tests/basics/", "Apache-2.0", ".py"),
    "micropython": ("https://example.invalid/micropython", "tests/", "MIT", ".py"),
    "autotester": ("https://example.invalid/transcrypt", "automated_tests/", "Apache-2.0", ".ps"),
}


def _programs():
    p2w = {}
    for i in range(104):
        js = "match" if i < 96 else ("refuse" if i == 96 else "diverge")
        wasm = "match" if i < 6 else ("offwasm" if i < 96 else ("refuse" if i == 96 else "diverge"))
        p2w[f"prog{i:03d}"] = {"js": js, "wasm": wasm}
    nuitka = {"AssertsTest": {"js": "diverge", "wasm": "diverge"},
              "AssignmentsTest": {"js": "crash", "wasm": "crash"},
              "BuiltinsTest": {"js": "match", "wasm": "offwasm"}}
    micro = {"basics/array1": {"js": "crash", "wasm": "crash"},
             "basics/andor": {"js": "match", "wasm": "offwasm"}}
    auto = {}
    for i in range(47):
        st = "pass" if i < 44 else ("compile_fail" if i == 44 else "diverge")
        auto[f"t{i:02d}"] = {"run": st, "matched": 3 if st == "pass" else 1, "total": 3}
    return {"p2w_golden": p2w, "nuitka_basics": nuitka, "micropython": micro, "autotester": auto}


PROGRAMS = _programs()
LOUD = ("crash", "exc_msg", "ps_runtime")


def content_sha(corpus, prog):
    return hashlib.sha256(f"{corpus}/{prog}".encode()).hexdigest()


def fixture_files():
    """{relpath: bytes} of the committed corpus fixtures (baseline + MANIFEST per corpus)."""
    out = {}
    for c, progs in PROGRAMS.items():
        repo, path, lic, ext = _UP[c]
        up = {"repo": repo, "commit": "8" * 40, "path": path, "license": lic}
        out[f"tests/conformance/{c}/baseline.json"] = json.dumps(
            {"subject": "fixture", "oracle": "Python 3.14.7", "upstream": up, "programs": progs},
            indent=1, sort_keys=True).encode() + b"\n"
        out[f"tests/conformance/{c}/MANIFEST.json"] = json.dumps(
            {"upstream": up, "programs": {p + ext: content_sha(c, p) for p in progs}},
            indent=1, sort_keys=True).encode() + b"\n"
    return out


# ---------------------------------------------------------------- record builders
def claim(reg, producer, path):
    return reg.producers[producer]["paths"][path]["claims"][0]


def _authorship(corpus):
    repo, path, lic, _ = _UP[corpus]
    return {"kind": "external", "source": f"{repo}#{path}", "license": lic, "upstream_commit": "8" * 40}


def _impl(head, tagged=False):
    return ({"name": "pythscribe", "version": V}, V) if tagged else \
        ({"name": "pythscribe", "version": f"{V}+g{head[:12]}"}, None)


def finding(reg, corpus, prog, path, head, *, tagged=False, date=TODAY, **over):
    st = PROGRAMS[corpus][prog][path]
    impl, rel = _impl(head, tagged)
    detail = {"harness_status": st}
    if corpus == "nuitka_basics" and prog == "AssertsTest":
        detail["issues"] = ["#545"]
    if corpus == "autotester":
        detail["checks_matched"] = PROGRAMS[corpus][prog]["matched"]
        detail["checks_total"] = PROGRAMS[corpus][prog]["total"]
    r = {"record_kind": "finding", "producer": "conformance-harness", "producer_version": head,
         "subject": {"kind": "program", "id": f"{corpus}/{prog}", "content_sha256": content_sha(corpus, prog),
                     "implementation": impl, "subject_commit": head, "release": rel},
         "path": path, "claim": claim(reg, "conformance-harness", path), "binding_strength": "tested",
         "authorship": _authorship(corpus), "oracle": {"name": "CPython", "version": "3.14.7"},
         "derivation": "oracle", "class": "deterministic",
         "verdict": "diverges", "divergence": "loud" if st in LOUD else "silent",
         "detail": detail,
         "raw_ref": {"artifact": f"tests/conformance/{corpus}/baseline.json",
                     "command": f"python tests/conformance/harness.py {corpus}", "ledger": None},
         "date": date}
    r.update(over)
    return write.finalize(r)


def corpus_batch(reg, corpus, path, head, *, tagged=False, date=TODAY):
    """All diverging findings of ``corpus`` on ``path`` + their summary (counts from the
    committed baseline through the validator's own req 7 tally)."""
    progs = PROGRAMS[corpus]
    fs = [finding(reg, corpus, p, path, head, tagged=tagged, date=date) for p in sorted(progs)
          if path in progs[p] and progs[p][path] in ("diverge",) + LOUD]
    counts, rawc, _ = validate.baseline_tally({"programs": progs}, path)
    impl, rel = _impl(head, tagged)
    silent, loud = counts["diverges_silent"], counts["diverges_loud"]
    s = {"record_kind": "summary", "producer": "conformance-harness", "producer_version": head,
         "subject": {"kind": "corpus", "id": corpus, "implementation": impl, "subject_commit": head, "release": rel},
         "path": path, "claim": claim(reg, "conformance-harness", path), "binding_strength": "tested",
         "authorship": _authorship(corpus), "oracle": {"name": "CPython", "version": "3.14.7"},
         "derivation": "oracle", "class": "deterministic",
         "verdict": "diverges" if silent + loud else "match",
         "divergence": "silent" if silent else ("loud" if loud else None),
         "counts": {k: counts[k] for k in ("n", "match", "refused", "diverges_silent", "diverges_loud", "inconclusive")},
         "findings": sorted(f["record_id"] for f in fs),
         "detail": {"status_counts": {k: v for k, v in sorted(rawc.items())}},
         "raw_ref": {"artifact": f"tests/conformance/{corpus}/baseline.json",
                     "command": f"python tests/conformance/harness.py {corpus}", "ledger": None},
         "date": date}
    return fs, write.finalize(s)


def lean_summary(head, *, version=None, release=None, n=7, producer="lean-whole-tree-gate", **over):
    r = {"record_kind": "summary", "producer": producer, "producer_version": head,
         "subject": {"kind": "commit", "id": "verification",
                     "implementation": {"name": "pythscribe", "version": version or f"{V}+g{head[:12]}"},
                     "subject_commit": head, "release": release},
         "path": "lean-kernel",
         "claim": ("Every theorem and lemma in the Lean source tree is kernel-replayed, its axiom footprint is "
                   "within the pinned axiom set, and the built module set equals the source module set."),
         "binding_strength": "machine-checked", "authorship": {"kind": "internal"},
         "oracle": {"name": "lean4-kernel", "version": "4.31.0"}, "derivation": "oracle", "class": "deterministic",
         "verdict": "match", "divergence": None,
         "counts": {"n": n, "match": n, "refused": 0, "diverges_silent": 0, "diverges_loud": 0, "inconclusive": 0},
         "findings": [], "detail": {"axiom_pin": ["Classical.choice", "Quot.sound", "propext"], "modules": 3},
         "raw_ref": {"artifact": "verification/AxiomGate.lean",
                     "command": "python verification/comparator/whole_tree_axiom_gate.py gate", "ledger": None},
         "date": TODAY}
    r.update(over)
    return write.finalize(r)


def udf_finding(reg, head, impl_name="numba", path="numba:njit", producer="udf-divergence-third-party",
                version=ENGINE_V, detail=None):
    """S6: a third-party engine finding (subject_commit null; identity = engine + probed version +
    producer_version + the committed lock named in detail, req 4.1 item 4b)."""
    return write.finalize({
        "record_kind": "finding", "producer": producer, "producer_version": head,
        "subject": {"kind": "udf", "id": "udfs/u1", "content_sha256": "d" * 64,
                    "implementation": {"name": impl_name, "version": version},
                    "subject_commit": None, "release": None},
        "path": path, "claim": claim(reg, producer, path), "binding_strength": "tested",
        "authorship": {"kind": "external", "source": "https://example.invalid/udfs", "license": "BSD-2-Clause",
                       "upstream_commit": "8" * 40},
        "oracle": {"name": "CPython", "version": "3.14.7"}, "derivation": "oracle", "class": "deterministic", "verdict": "diverges",
        "divergence": "loud",
        "detail": detail if detail is not None else {"env_lock": LOCK, "env_lock_sha256": LOCK_SHA},
        "raw_ref": {"artifact": "udfs/results.json", "command": "python udfs/run.py", "ledger": None},
        "date": TODAY})


def refinalize(rec, **over):
    r = {k: v for k, v in rec.items() if k != "record_id"}
    r.update(over)
    return write.finalize(r)


def with_path(rec, dotted, value, drop=False):
    """Deep-copy ``rec`` with one nested field set (or dropped); the id is NOT recomputed."""
    r = json.loads(json.dumps(rec))
    cur = r
    parts = dotted.split(".")
    for p in parts[:-1]:
        cur = cur[p]
    if drop:
        cur.pop(parts[-1], None)
    else:
        cur[parts[-1]] = value
    return r


# ---------------------------------------------------------------- the harness of the selftest
class Failed(Exception):
    pass


class Ctx:
    def __init__(self, real_root, profile, keep=False):
        self.real = Path(real_root)
        self.profile = profile
        from tools.evidence import factory          # first: its audit hook sees the root's creation
        self.tmp = Path(tempfile.mkdtemp(prefix="evsel-"))
        factory.PATH_AUDIT.watch(self.tmp)        # every path this context creates is checked (selftest_v2 G21)
        self.keep = keep
        self.env = core.isolated_git_env(self.tmp / "_git", ceiling=self.tmp.parent)
        os.environ.clear()
        os.environ.update(self.env)
        self.reg = core.load_registry(self.real)
        self.results = []
        self.fail = False
        self._n = 0
        self.fake = self._make_fake("fake_pyths")
        self.engine = self._make_fake("fake_engine")      # the third-party arm's interpreter (probe answer)
        self.base = self._make_base()

    # -- infrastructure
    def _make_fake(self, name):
        d = self.tmp / "_bin"
        d.mkdir(exist_ok=True)
        py = d / f"{name}.py"
        put(py, "import json, sys, pathlib\n"
            "ans = json.loads(pathlib.Path(__file__).with_suffix('.json').read_text())\n"
            "if sys.argv[1:] == ['build-info'] or sys.argv[1:3] == ['-m', 'tools.evidence.engine_probe']:\n"
            "    print(json.dumps(ans, sort_keys=True, separators=(',', ':')))\n"
            "    sys.exit(0)\n"
            "sys.exit(2)\n")
        if os.name == "nt":
            exe = d / f"{name}.cmd"
            put(exe, f'@"{sys.executable}" -E -s -S "{py}" %*\r\n')
        else:
            exe = d / name
            put(exe, f'#!/bin/sh\nexec "{sys.executable}" -E -s -S "{py}" "$@"\n')
            exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return exe

    def set_stamp(self, exe, commit, dirty=False, version=V):
        put(exe.with_name(exe.name.split(".")[0] + ".json"), json.dumps(
            {"commit": commit, "dirty": dirty, "name": "pythscribe", "schema": 1, "version": version}))

    def run_for(self, repo, exe=None):
        exe = exe or self.fake
        self.set_stamp(exe, write.head(repo))
        return write.SubjectRun.start(exe, repo)

    def engine_run(self, repo, version=ENGINE_V, name="numba"):
        """An EngineRun whose probe reports ``name`` ``version`` (the fake engine interpreter)."""
        put(self.engine.with_name(self.engine.name.split(".")[0] + ".json"), json.dumps({"name": name, "version": version}))
        return write.EngineRun.start(repo, name, [str(self.engine)], LOCK)

    def git(self, repo, *args, check=True):
        return core.git(repo, *args, check=check)

    def commit(self, repo, msg="c", add=True):
        if add:
            self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "--allow-empty", "-m", msg)
        return write.head(repo)

    def _copy_tree(self, src, dst):
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".evidence.lock"))

    def _make_base(self):
        repo = self.tmp / "base"
        repo.mkdir()
        from tools.evidence import factory
        factory.init_repo(repo, purpose="v1-pre-cutover")
        (repo / "assurance").mkdir()
        for name in ("evidence.schema.json", "producers.json", "producers.schema.json"):
            shutil.copy2(self.real / "assurance" / name, repo / "assurance" / name)
        put(repo / core.EVIDENCE, b"")
        self._copy_tree(self.real / "tools" / "evidence", repo / "tools" / "evidence")
        (repo / "tests" / "assurance" / "fixtures").mkdir(parents=True)
        shutil.copy2(self.real / core.FIXTURE_CORPUS, repo / core.FIXTURE_CORPUS)
        (repo / "scripts").mkdir()
        if (self.real / "scripts" / "evidence_gate.sh").exists():
            shutil.copy2(self.real / "scripts" / "evidence_gate.sh", repo / "scripts" / "evidence_gate.sh")
        if self.profile == "dev":
            shutil.copy2(self.real / core.SNAPSHOT_SCRIPT, repo / core.SNAPSHOT_SCRIPT)
        else:
            put(repo / core.SNAPSHOT_SCRIPT, _SYNTH_SNAPSHOT)
        (repo / "docs").mkdir()
        shutil.copy2(self.real / core.ORACLE_POLICY, repo / core.ORACLE_POLICY)
        shutil.copy2(self.real / ".gitattributes", repo / ".gitattributes")
        put(repo / "Cargo.toml", f'[workspace]\nmembers = []\n\n[workspace.package]\nversion = "{V}"\n')
        put(repo / "README.md", "# fixture\n")
        put(repo / ".gitignore", "__pycache__/\n*.pyc\n")
        put(repo / "TRUST.md", _TRUST)
        for rel, b in fixture_files().items():
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            put(repo / rel, b)
        put(repo / "tests" / "conformance" / "harness.py", "# fixture harness\n")
        (repo / LOCK).parent.mkdir(parents=True, exist_ok=True)
        put(repo / LOCK, LOCK_BYTES)
        put(repo / "tests" / "conformance" / "p2w_golden" / "TRIAGE.md", "# triage\n")
        (repo / "tools" / "compiler_kg").mkdir(parents=True)
        put(repo / "tools" / "compiler_kg" / "nodes.json", '{"nodes": []}\n')
        (repo / "tools" / "compiler_kg_x").mkdir(parents=True)
        put(repo / "tools" / "compiler_kg_x" / "f.py", "x = 1\n")
        self.rerender(repo)
        self.commit(repo, "fixture base")
        return repo

    def clone(self, name=None):
        self._n += 1
        from tools.evidence import factory
        dst = factory.fixture_dir(self.tmp, self._n, "r", name or "c")
        self.git(self.tmp, "clone", "-q", str(self.base), str(dst))
        return dst

    def rerender(self, repo):
        records, reg = render.load(repo)
        put(repo / core.REPORT, render.report(records, reg).encode())
        t = repo / "TRUST.md"
        put(t, render.render_regions(t.read_text(encoding="utf-8"), records, reg).encode())

    def cleanup(self):
        os.chdir(self.real)
        from tools.evidence import factory
        factory.PATH_AUDIT.sweep(self.tmp)        # what git made, before the root goes
        factory.PATH_AUDIT.unwatch(self.tmp)
        if self.keep:
            print(f"selftest: kept {self.tmp}")
            return

        def onerr(fn, p, _exc):
            try:
                os.chmod(p, stat.S_IWRITE)
                fn(p)
            except OSError:
                pass
        shutil.rmtree(self.tmp, onerror=onerr)

    # -- verdict recording
    def _record(self, name, ok, text):
        self.results.append((name, ok, text))
        if not ok:
            self.fail = True
        print(f"  {name}: {text}")

    def red(self, name, errs, needle):
        """A mutant: ``errs`` (a list, or an exception message) must be non-empty AND name
        ``needle`` (the right reason). The needle is mandatory (r1 S-6): a RED for any other
        reason -- a crash, a different check -- never counts as the mutant being caught."""
        if not needle:
            raise ValueError(f"{name}: a mutant needs the specific RED reason it must show")
        if isinstance(errs, str):
            errs = [errs] if errs else []
        if not errs:
            self._record(name, False, "mutant stayed green")
        elif not any(needle in e for e in errs):
            self._record(name, False, f"mutant stayed green (RED for the wrong reason: {errs[0][:160]})")
        else:
            hit = next(e for e in errs if needle in e)
            self._record(name, True, f"RED as required ({hit[:150]})")

    def green(self, name, errs):
        if isinstance(errs, str):
            errs = [errs] if errs else []
        if errs:
            self._record(name, False, f"clean tree red: {errs[0][:200]}")
        else:
            self._record(name, True, "GREEN")

    def refused(self, name, repo, recs, needle, subject="auto"):
        """Writer mutant: append must raise WriteRefused naming ``needle``; the file is byte-unchanged."""
        path = repo / core.EVIDENCE
        before = path.read_bytes()
        if subject == "auto":
            subject = self.run_for(repo)
        try:
            write.append(recs, subject=subject, root=repo)
            msg = ""
        except write.WriteRefused as e:
            msg = str(e)
        if path.read_bytes() != before:
            self._record(name, False, "mutant stayed green (the evidence file changed)")
            return
        self.red(name, msg, needle)

    def accepted(self, name, repo, recs, subject="auto"):
        if subject == "auto":
            subject = self.run_for(repo)
        try:
            write.append(recs, subject=subject, root=repo)
            self.green(name, [])
            return True
        except write.WriteRefused as e:
            self.green(name, [str(e)])
            return False

    def validate(self, repo, profile=None):
        errs, _, _ = validate.run(repo, profile or self.profile)
        return errs

    def hand_append(self, repo, *lines):
        put(repo / core.EVIDENCE, b"".join(ln if isinstance(ln, bytes) else core.line_of(ln) for ln in lines),
            append=True)


CONTROLS = []


def control(name, dev_only=False):
    def deco(fn):
        CONTROLS.append((name, dev_only, fn))
        return fn
    return deco


# ---------------------------------------------------------------- SPOTs (clean witnesses)
def _spot_repo(ctx):
    """A repo with S1-S6 written through the real writer, S8 under the tree binding,
    committed + rendered. Cached: several controls clone it."""
    if getattr(ctx, "_spot", None):
        return ctx._spot
    repo = ctx.clone("spot")
    h = write.head(repo)
    reg = ctx.reg
    ok = True
    s3 = finding(reg, "nuitka_basics", "AssertsTest", "js", h)
    s4 = finding(reg, "micropython", "basics/array1", "js", h)
    ok &= ctx.accepted("S3 nuitka AssertsTest js finding (diverge -> diverges/silent, #545)", repo, [s3])
    ok &= ctx.accepted("S4 micropython basics/array1 js finding (crash -> diverges/loud)", repo, [s4])
    f1, s1 = corpus_batch(reg, "p2w_golden", "js", h)
    ok &= ctx.accepted("S1 p2w js summary 104/96/1/7/0/0 + 7 findings", repo, f1 + [s1])
    f2, s2 = corpus_batch(reg, "p2w_golden", "wasm", h)
    ok &= ctx.accepted("S2 p2w wasm summary refused:91 (offwasm 90 + refuse 1), match:6", repo, f2 + [s2])
    f5, s5 = corpus_batch(reg, "autotester", "run", h)
    ok &= ctx.accepted("S5 autotester run summary 44/1/2 (n=47) + checks_matched/total", repo, f5 + [s5])
    s6 = udf_finding(reg, h)
    ok &= ctx.accepted("S6 udf-divergence-third-party numba:njit finding through the REAL writer "
                       "(third-party binding: probed numba 0.61.2 + committed lock; subject_commit null)",
                       repo, [s6], subject=ctx.engine_run(repo))
    before = (repo / core.EVIDENCE).read_bytes()
    s1b = refinalize(s1, date="2026-09-26")
    ok &= ctx.accepted("S7 same record, another date, same HEAD", repo, [s1b])
    ctx.green("S7 second write is a no-op (file byte-unchanged)",
              [] if (repo / core.EVIDENCE).read_bytes() == before else ["the file changed"])
    s8 = lean_summary(h)
    ok &= ctx.accepted("S8 Lean summary under lean-whole-tree-gate (tree binding)", repo, [s8], subject=None)
    s8x = lean_summary(h, producer="conformance-harness")
    ctx.refused("S8 same Lean record under conformance-harness", repo, [s8x], "exceeds conformance-harness's ceiling")
    ctx.rerender(repo)
    ctx.commit(repo, "evidence: spot")
    ctx.green("SPOT repo validates", ctx.validate(repo))
    ctx._spot = repo
    ctx._spot_recs = {"s1": s1, "s2": s2, "s3": s3, "s4": s4, "f1": f1, "s5": s5, "s6": s6, "s8": s8, "head": h}
    return repo


@control("SPOT")
def c_spot(ctx):
    _spot_repo(ctx)
    r = ctx.clone("s6x")
    h = write.head(r)
    u = udf_finding(ctx.reg, h)
    ctx.refused("S6 same udf finding with implementation.name = pythscribe (path binding, C21)", r,
                [refinalize(u, subject=dict(u["subject"], subject_commit=h,
                                            implementation={"name": "pythscribe", "version": f"{V}+g{h[:12]}"}))],
                "is not bound to path")


# ---------------------------------------------------------------- writer controls
@control("C1")
def c1(ctx):
    r = ctx.clone("c1")
    h = write.head(r)
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)
    for case, field in (("a claim deleted", "claim"), ("b subject.subject_commit deleted", "subject.subject_commit"),
                        ("c subject.content_sha256 deleted", "subject.content_sha256")):
        rec = with_path(s3, field, None, drop=True)
        rec.pop("record_id")
        ctx.refused(f"C1 {case}", r, [rec], f"missing required field {field.split('.')[-1]!r}")


@control("C2")
def c2(ctx):
    r = ctx.clone("c2")
    h = write.head(r)
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)
    for field, val in (("binding_strength", "differential"), ("verdict", "pass"), ("subject.kind", "function"),
                       ("divergence", "quiet"), ("record_kind", "drift")):
        rec = with_path(s3, field, val)
        rec.pop("record_id")
        ctx.refused(f"C2 {field}={val!r}", r, [rec], "is not one of")


@control("C3")
def c3(ctx):
    # N-5: this row is schema-invalid (no record_id); the meaningful hand-append -- a well-formed row
    # with a recomputed id -- is C4 b and C13 a (validation D8).
    r = ctx.clone("c3")
    ctx.hand_append(r, b'{"schema_version":1,"producer":"conformance-harness","verdict":"pass"}\n')
    ctx.red("C3 hand-appended schema-invalid row", ctx.validate(r), "missing required field")


@control("C4")
def c4(ctx):
    r = ctx.clone("c4")
    h = write.head(r)
    f1, s1 = corpus_batch(ctx.reg, "p2w_golden", "js", h)
    bad = refinalize(s1, binding_strength="machine-checked")
    ctx.refused("C4 a append over-ceiling (machine-checked > tested)", r, f1 + [bad], "exceeds conformance-harness's ceiling")
    ctx.hand_append(r, *f1, bad)
    ctx.red("C4 b same record hand-appended with a recomputed record_id", ctx.validate(r),
            "exceeds conformance-harness's ceiling")


@control("C5")
def c5(ctx):
    r = ctx.clone("c5")
    h = write.head(r)
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)
    for p in ("scoreboard", "assurance-report"):
        ctx.refused(f"C5 producer {p!r}", r, [refinalize(s3, producer=p)], "is not registered")


@control("C6")
def c6(ctx):
    r = ctx.clone("c6")
    h = write.head(r)
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)
    rec = with_path(s3, "authorship.upstream_commit", None, drop=True)
    rec.pop("record_id")
    ctx.refused("C6 external without upstream_commit", r, [rec], "missing required field 'upstream_commit'")
    ctx.refused("C6 conformance-harness with authorship internal", r,
                [refinalize(s3, authorship={"kind": "internal"})], "not allowed for conformance-harness")


@control("C7")
def c7(ctx):
    _spot_repo(ctx)
    ev = core.EVIDENCE

    def fresh(n):
        r = ctx.tmp / f"c7{n}"
        ctx.git(ctx.tmp, "clone", "-q", str(ctx._spot), str(r))
        return r, (r / ev).read_bytes()
    r, b = fresh("a")
    lines = b.split(b"\n")
    lines[0] = lines[0].replace(b'"tested"', b'"testex"', 1)
    put(r / ev, b"\n".join(lines))
    ctx.red("C7 a one byte of line 1 edited", ctx.validate(r), "not a byte-prefix")
    r, b = fresh("b")
    put(r / ev, b.split(b"\n", 1)[1])
    ctx.red("C7 b line 1 deleted", ctx.validate(r), "not a byte-prefix")
    r, b = fresh("c")
    ls = b.split(b"\n")
    ls[0], ls[1] = ls[1], ls[0]
    put(r / ev, b"\n".join(ls))
    ctx.red("C7 c lines 1 and 2 swapped", ctx.validate(r), "not a byte-prefix")
    r, b = fresh("d")
    ls = b.split(b"\n")
    ls[0] = ls[0].replace(b'"tested"', b'"testex"', 1)
    put(r / ev, b"\n".join(ls) + core.line_of(lean_summary(write.head(r), n=9)))
    ctx.commit(r, "rewrite + append")
    ctx.red("C7 d edit committed + a new line on top (the first-parent walk)", ctx.validate(r), "not a byte-prefix")
    r, b = fresh("e")
    ctx.git(r, "rm", "-q", ev)
    ctx.commit(r, "delete")
    ctx.red("C7 e deletion of the file committed", ctx.validate(r), "present->absent")
    r, b = fresh("f")
    ls = b.split(b"\n")
    ls[0] = ls[0] + b"\r"
    put(r / ev, b"\n".join(ls))
    ctx.red("C7 f line 1 written with CRLF", ctx.validate(r), "CR byte")
    # paired clean: an ancestor WITHOUT the file is the empty prefix (a fresh history)
    r = ctx.tmp / "c7clean"
    shutil.copytree(ctx.base, r, ignore=shutil.ignore_patterns(".git", "__pycache__"))
    (r / ev).unlink()
    from tools.evidence import factory
    factory.init_repo(r, purpose="v1-pre-cutover")
    first = ctx.commit(r, "no evidence file yet")
    put(r / ev, core.line_of(lean_summary(first)))
    ctx.rerender(r)
    ctx.commit(r, "first append")
    ctx.green("C7 clean: an ancestor without the file is the empty prefix", ctx.validate(r))


@control("C8")
def c8(ctx):
    _spot_repo(ctx)
    r = ctx.tmp / "c8"
    ctx.git(ctx.tmp, "clone", "-q", str(ctx.base), str(r))
    h = write.head(r)
    f1, s1 = corpus_batch(ctx.reg, "p2w_golden", "js", h)
    t = json.loads(json.dumps(s1))
    t["counts"]["match"] = 97
    t["counts"]["refused"] = 0
    ctx.hand_append(r, *f1, t)
    ctx.red("C8 counts.match 96->97, refused 1->0, record_id kept", ctx.validate(r), "record_id does not recompute")


@control("C9")
def c9(ctx):
    r = ctx.clone("c9")
    h = write.head(r)
    f1, s1 = corpus_batch(ctx.reg, "p2w_golden", "js", h)
    ctx.refused("C9 a one of the 7 findings dropped from findings", r,
                f1 + [refinalize(s1, findings=sorted(s1["findings"])[1:])], "findings tally diverges_silent")
    other = finding(ctx.reg, "p2w_golden", "prog100", "js", h)
    moved = refinalize(other, subject=dict(other["subject"], subject_commit="1" * 40,
                                           implementation={"name": "pythscribe", "version": f"{V}+g111111111111"}))
    ids = sorted([i for i in s1["findings"] if i != other["record_id"]] + [moved["record_id"]])
    ctx.refused("C9 b a finding at a different subject_commit", r,
                [f for f in f1 if f["record_id"] != other["record_id"]] + [moved, refinalize(s1, findings=ids)],
                "has a different subject.subject_commit")
    ref = refinalize(finding(ctx.reg, "p2w_golden", "prog096", "js", h), verdict="refused", divergence=None)
    ctx.hand_append(r, ref, *f1, refinalize(s1, findings=sorted(s1["findings"] + [ref["record_id"]])))
    ctx.red("C9 c a refused finding in a harness summary's findings", ctx.validate(r), "findings hold 1 'refused'")


@control("C10-C11")
def c10(ctx):
    r = ctx.clone("c10")
    h = write.head(r)
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)
    rec = dict(s3, record_hash="0" * 64)
    ctx.refused("C10 record_hash non-null", r, [rec], "must equal None")
    f1, s1 = corpus_batch(ctx.reg, "p2w_golden", "js", h)
    t = json.loads(json.dumps(s1))
    t["counts"]["n"] = 104.0
    t.pop("record_id")
    ctx.refused("C11 counts.n: 104.0 (an integral float)", r, f1 + [t], "float 104.0")
    # codex x1 S1: the float rule is a CORE check, recursive, incl. negative zero; the schema keeps the
    # standard 2020-12 semantics (104.0 / -0.0 ARE integers there), so without the core rule these pass
    schemas = core.schema_versions(r)
    x = json.loads(json.dumps(s1))
    x["counts"]["n"] = 104.0
    y = json.loads(json.dumps(s1))
    y["counts"]["inconclusive"] = -0.0
    ctx.green("C11 clean: the v1 schema itself accepts counts 104.0 and -0.0 (standard 2020-12 `integer`; "
              "the rejection is core's, not the schema's)", schemas[1].errors(x) + schemas[1].errors(y))
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)
    ctx.refused("C11 detail.zz: -0.0 (negative zero)", r, [refinalize(s3, detail=dict(s3["detail"], zz=-0.0))],
                "float -0.0")
    ctx.refused("C11 detail.a.b: 7.0 (an integral float, nested)", r,
                [refinalize(s3, detail=dict(s3["detail"], a={"b": 7.0}))], "float 7.0")
    ctx.hand_append(r, *f1)
    put(r / core.EVIDENCE, core.line_of(s1).replace(b'"n":104', b'"n":104.0', 1), append=True)
    ctx.red("C11 hand-appended line with the literal 104.0 (validator)", ctx.validate(r), "float 104.0")


@control("C14")
def c14(ctx):
    cases = (("a", "tests/conformance/harness.py", "tree not clean"),
             ("b", "tests/conformance/p2w_golden/TRIAGE.md", "tree not clean"),
             ("c", "README.md", "tree not clean"),
             ("e", "tools/compiler_kg_x/f.py", "tree not clean"))
    for case, rel, needle in cases:
        r = ctx.clone(f"c14{case}")
        put(r / rel, "# edit\n", append=True)
        ctx.refused(f"C14 {case} uncommitted edit to {rel}", r, [lean_summary(write.head(r))], needle, subject=None)
    r = ctx.clone("c14d")
    put(r / "tools/compiler_kg/nodes.json", "\n", append=True)
    ctx.accepted("C14 d uncommitted edit under tools/compiler_kg/ (exempt) is accepted", r,
                 [lean_summary(write.head(r))], subject=None)


@control("C15")
def c15(ctx):
    _spot_repo(ctx)

    def fresh(n):
        r = ctx.tmp / f"c15{n}"
        ctx.git(ctx.tmp, "clone", "-q", str(ctx._spot), str(r))
        return r
    r = fresh("a")
    p = r / core.REPORT
    t = p.read_text(encoding="utf-8")
    put(p, t.replace("| 104 |", "| 105 |", 1))
    ctx.red("C15 a one-character edit of REPORT.md", ctx.validate(r), "differs from its rendering")
    r = fresh("b")
    p = r / "TRUST.md"
    t = p.read_text(encoding="utf-8")
    put(p, t.replace("| 96 |", "| 97 |", 1))
    ctx.red("C15 b a count changed inside TRUST.md's evidence region", ctx.validate(r), "TRUST.md: differs")
    r = fresh("c")
    p = r / "TRUST.md"
    put(p, p.read_text(encoding="utf-8") + "\nSee ev:deadbeefdead.\n")
    ctx.red("C15 c citation ev:deadbeefdead", ctx.validate(r), "resolves to 0 records")
    ids = ["ev1-" + "abcdef012345" + "0" * 52, "ev1-" + "abcdef012345" + "1" * 52]
    ctx.red("C15 d a 12-hex prefix shared by two ids", render.citation_errors("x ev:abcdef012345 y", ids, "fixture"),
            "resolves to 2 records")


@control("C16")
def c16(ctx):
    r = ctx.clone("c16")
    p = r / core.SCHEMA
    t = p.read_text(encoding="utf-8")
    put(p, t.replace("One correctness claim", "One correctness claiM", 1))
    ctx.red("C16 one character of a description edited", ctx.validate(r), "schema freeze")


@control("C18")
def c18(ctx):
    r = ctx.clone("c18")
    h = write.head(r)
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)

    def run(**stamp):
        ctx.set_stamp(ctx.fake, stamp.get("commit", h), stamp.get("dirty", False), stamp.get("version", V))
        return write.SubjectRun(tuple([str(ctx.fake)]), str(ctx.fake), h, write.sha256_file(ctx.fake))
    ctx.refused("C18 a stamp commit != HEAD", r, [s3], "!= HEAD", subject=run(commit="1" * 40))
    ctx.refused("C18 b dirty: true", r, [s3], "dirty tree", subject=run(dirty=True))
    ctx.refused("C18 c commit unknown", r, [s3], "'unknown'", subject=run(commit="unknown"))
    sr = run()
    put(ctx.fake, "\n", append=True)
    ctx.refused("C18 d binary bytes changed after SubjectRun", r, [s3], "bytes changed", subject=sr)
    sr = write.SubjectRun.start(ctx.fake, r)
    ctx.set_stamp(ctx.fake, h)
    put(r / "moved.txt", "x")
    ctx.git(r, "add", "moved.txt")
    h2 = ctx.commit(r, "move HEAD", add=False)
    ctx.set_stamp(ctx.fake, h2)
    s3m = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h2)
    ctx.refused("C18 e HEAD moved between start and append", r, [s3m], "HEAD moved", subject=sr)
    r = ctx.clone("c18f")
    h = write.head(r)
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)
    ctx.refused("C18 f implementation.version '0.2.9' at an untagged commit", r,
                [refinalize(s3, subject=dict(s3["subject"], implementation={"name": "pythscribe", "version": V},
                                              release=V))], "derived from the stamp")
    ctx.refused("C18 g release '0.2.9' at an untagged commit", r,
                [refinalize(s3, subject=dict(s3["subject"], release=V))], "release")
    ctx.refused("C18 h binary-bound path with subject=None", r, [s3], "needs subject=SubjectRun", subject=None)
    fake_b = ctx._make_fake("fake_b")
    ctx.set_stamp(fake_b, h)
    ctx.set_stamp(ctx.fake, h)
    ctx.refused("C18 i SubjectRun(argv=[fake_b], binary=fake_a)", r, [s3], "argv must equal [binary]",
                subject=write.SubjectRun((str(fake_b),), str(ctx.fake), h, write.sha256_file(ctx.fake)))
    ctx.accepted("C18 clean: matching stamp at a clean HEAD", r, [s3])
    r = ctx.clone("c18t")
    h = write.head(r)
    ctx.git(r, "tag", f"v{V}")
    ctx.accepted("C18 clean: at a commit tagged v0.2.9, version = release = '0.2.9'", r,
                 [finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h, tagged=True)])
    ctx.rerender(r)
    ctx.commit(r, "evidence")
    ctx.green("C18 clean: tagged record validates", ctx.validate(r))


def _reg_edit(repo, fn, bump=True):
    p = repo / core.REGISTRY
    d = json.loads(p.read_text(encoding="utf-8"))
    fn(d)
    if bump:
        d["registry_version"] += 1
    put(p, json.dumps(d, indent=2, ensure_ascii=False) + "\n")


def _producer(mech, ceiling, oracle):
    return {"description": "fixture producer", "mechanism": mech, "ceiling": ceiling, "source_paths": [],
            "authorship_allowed": ["internal"], "subject_kinds": ["commit"], "record_kinds": ["summary"],
            "finding_verdicts": [], "derivations": ["oracle"], "classes": ["deterministic"], "oracles": [oracle],
            "paths": {"p": {"implementations": ["pythscribe"], "claims": ["fixture"], "subject_binding": "tree"}},
            "subjects": []}


@control("C19")
def c19(ctx):
    cpy = {"name": "CPython", "version": "3.14.7"}
    r = ctx.clone("c19a")
    _reg_edit(r, lambda d: d["producers"]["udf-divergence"].update(ceiling="machine-checked"))
    ctx.red("C19 a udf-divergence {differential, machine-checked}", ctx.validate(r), "exceeds MAX[differential]")
    r = ctx.clone("c19b")
    _reg_edit(r, lambda d: d["producers"]["udf-divergence"].update(mechanism="kernel-replay", ceiling="machine-checked"))
    ctx.red("C19 b udf-divergence {kernel-replay, machine-checked}: oracle class", ctx.validate(r),
            "is not a kernel-replay oracle")
    r = ctx.clone("c19b2")
    _reg_edit(r, lambda d: d["producers"]["udf-divergence"].update(
        mechanism="kernel-replay", ceiling="machine-checked", oracles=[{"name": "lean4-kernel", "version": "4.31.0"}]))
    ctx.red("C19 b ... with the oracle also changed, the immutability of a registered id still refuses it",
            ctx.validate(r), "udf-divergence: mechanism changed")
    r = ctx.clone("c19c")
    _reg_edit(r, lambda d: d["producers"].__setitem__("x", _producer("kernel-replay", "machine-checked", cpy)))
    ctx.red("C19 c new producer x {kernel-replay, oracle CPython}", ctx.validate(r), "is not a kernel-replay oracle")
    r = ctx.clone("c19d")
    _reg_edit(r, lambda d: d["producers"]["conformance-harness"].update(ceiling="trusted"))
    ctx.commit(r, "lower ceiling")
    ctx.red("C19 d committed conformance-harness ceiling lowered to trusted", ctx.validate(r), "ceiling changed")
    r = ctx.clone("c19e")
    _reg_edit(r, lambda d: d["producers"]["conformance-harness"].update(description="edited"), bump=False)
    ctx.red("C19 e a byte change with registry_version unchanged", ctx.validate(r), "did not increase")
    lean = {"name": "lean4-kernel", "version": "4.31.0"}

    def fseq(second_mech):
        r = ctx.clone("c19f")
        _reg_edit(r, lambda d: d["producers"].__setitem__("y", _producer("kernel-replay", "machine-checked", lean)))
        ctx.commit(r, "register y")
        _reg_edit(r, lambda d: d["producers"].pop("y"))
        ctx.commit(r, "remove y")
        _reg_edit(r, lambda d: d["producers"].__setitem__("y", _producer(second_mech, "tested" if second_mech ==
                                                                          "differential" else "machine-checked",
                                                                          cpy if second_mech == "differential" else lean)))
        ctx.commit(r, "re-add y")
        return ctx.validate(r)
    ctx.red("C19 f y registered, removed, re-added with another mechanism", fseq("differential"), "mechanism changed")
    ctx.green("C19 f paired: y re-added identical", fseq("kernel-replay"))


@control("C20")
def c20(ctx):
    src = ctx.clone("c20src")
    dst = ctx.tmp / "c20shallow"
    put(src / "README.md", "# two\n")
    ctx.commit(src, "second")
    ctx.git(ctx.tmp, "clone", "-q", "--depth", "1", src.resolve().as_uri(), str(dst))
    ctx.git(dst, "remote", "remove", "origin")
    ctx.red("C20 a depth-1 clone, origin removed", ctx.validate(dst), "history unverifiable: shallow clone")


@control("C21")
def c21(ctx):
    r = ctx.clone("c21")
    h = write.head(r)
    u = udf_finding(ctx.reg, h)
    ctx.refused("C21 udf-divergence-third-party numba:njit with implementation pythscribe", r,
                [refinalize(u, subject=dict(u["subject"], implementation={"name": "pythscribe",
                                                                          "version": f"{V}+g{h[:12]}"},
                                            subject_commit=h))], "is not bound to path")
    ctx.refused("C21 udf-divergence pythscribe:wasm with implementation numba", r,
                [udf_finding(ctx.reg, h, path="pythscribe:wasm", producer="udf-divergence")],
                "is not bound to path")


@control("C22")
def c22(ctx):
    r = ctx.clone("c22")
    h = write.head(r)
    f1, s1 = corpus_batch(ctx.reg, "p2w_golden", "js", h)
    ctx.hand_append(r, *f1, s1, s1)
    ctx.red("C22 a the same line twice", ctx.validate(r), "duplicate line")
    r = ctx.clone("c22b")
    ctx.hand_append(r, *f1, s1, dict(s1, date="2026-09-26"))
    ctx.red("C22 b the same id with a different date", ctx.validate(r), "record_id already present with different bytes")
    r = ctx.clone("c22c")
    c = dict(s1["counts"], match=95, refused=2)
    ctx.hand_append(r, *f1, s1, refinalize(s1, counts=c))
    ctx.red("C22 c two summaries, one key, different counts", ctx.validate(r), "contradictory summaries")
    r = ctx.clone("c22d")
    ctx.accepted("C22 d setup: S1 written", r, f1 + [s1])
    d2 = refinalize(s1, detail=dict(s1["detail"], oracle_build="tags/v3.14.7:deadbeef"))
    path = r / core.EVIDENCE
    before = path.read_bytes()
    try:
        write.append([d2], subject=ctx.run_for(r), root=r)
        msg = ""
    except write.WriteRefused as e:
        msg = str(e)
    exact = "summary key already recorded with equal counts; differs only in detail (oracle_build)"
    if path.read_bytes() != before or exact not in msg or "contradictory" in msg:
        ctx._record("C22 d equal counts, differs only in detail.oracle_build", False,
                    f"mutant stayed green (message {msg[:120]!r})")
    else:
        ctx._record("C22 d equal counts, differs only in detail.oracle_build", True, f"RED as required ({exact})")
    # paired clean: --merge-from over two branches that both appended the same record
    r = ctx.clone("c22m")
    h = write.head(r)
    x = lean_summary(h)
    ctx.git(r, "checkout", "-q", "-b", "side")
    put(r / core.EVIDENCE, core.line_of(x))
    ctx.rerender(r)
    sh = ctx.commit(r, "side: X")
    put(r / core.EVIDENCE, core.line_of(x) + core.line_of(lean_summary(sh)))
    ctx.rerender(r)
    ctx.commit(r, "side: Y")
    ctx.git(r, "checkout", "-q", "main")
    put(r / core.EVIDENCE, core.line_of(x))
    ctx.rerender(r)
    ctx.commit(r, "main: X")
    ctx.git(r, "merge", "-q", "--no-ff", "--no-commit", "side", check=False)
    ctx.git(r, "checkout", "HEAD", "--", core.REPORT, "TRUST.md")     # renderings: regenerated below
    try:
        write.merge_from("side", root=r)
    except write.WriteRefused as e:
        ctx.green("C22 paired: --merge-from", [str(e)])
        return
    ctx.rerender(r)
    ctx.git(r, "add", "-A")
    ctx.git(r, "commit", "-q", "-m", "merge side")
    n = (r / core.EVIDENCE).read_bytes().count(core.line_of(x))
    ctx.green("C22 paired: --merge-from over two branches that both appended the same record",
              ctx.validate(r) + ([] if n == 1 else [f"X appears {n} times"]))


@control("C23")
def c23(ctx):
    r = ctx.clone("c23")
    p = r / "tools" / "evidence" / "core.py"
    put(p, p.read_text(encoding="utf-8").replace(
        "from __future__ import annotations\n", "from __future__ import annotations\nimport jsonschema  # mutant\n", 1))
    pr = subprocess.run([sys.executable, "-E", "-s", "-S", "-m", "tools.evidence.validate", "--profile", "public"],
                        cwd=r, capture_output=True, timeout=120)
    err = pr.stderr.decode("utf-8", "replace")
    ctx.red("C23 a `import jsonschema` in core under -E -s -S",
            [err] if pr.returncode != 0 else [], "ModuleNotFoundError")
    ln = p.read_text(encoding="utf-8").split("\n").index("import jsonschema  # mutant") + 1
    ctx.red("C23 a the stdlib-import AST check names the line", stdlib_import_errors(r / "tools" / "evidence"),
            f"core.py:{ln}: non-stdlib import 'jsonschema'")
    ctx.green("C23 clean: every tools/evidence import is stdlib", stdlib_import_errors(ctx.real / "tools" / "evidence"))
    doc = json.loads((ctx.real / core.SCHEMA).read_text(encoding="utf-8"))
    doc["dependentRequired"] = {"counts": ["findings"]}
    try:
        from tools.evidence import schema_subset
        schema_subset.load(doc)
        msg = ""
    except schema_subset.SchemaError as e:
        msg = str(e)
    ctx.red("C23 b a schema with dependentRequired", msg, "unsupported keyword 'dependentRequired'")


def stdlib_import_errors(pkg_dir):
    errs = []
    allowed = set(sys.stdlib_module_names) | {"tools", "__future__"}
    for f in sorted(Path(pkg_dir).glob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for n in names:
                if n.split(".")[0] not in allowed:
                    errs.append(f"{f.name}:{node.lineno}: non-stdlib import {n!r} on the gate path")
    return errs


@control("C24")
def c24(ctx):
    r = ctx.clone("c24")
    h = write.head(r)
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)
    d = s3["detail"]
    cases = [
        ("detail key 'Ü'", refinalize(s3, detail=dict(d, **{"\u00dc": "x"})), "does not match"),
        ("detail key U+1F600", refinalize(s3, detail=dict(d, **{"\U0001F600": "x"})), "does not match"),
        ("non-NFC subject.id", refinalize(s3, subject=dict(s3["subject"], id="nuitka_basics/Asserte\u0301")), "not NFC"),
        ("detail.issues ['#9','#10','#9']", refinalize(s3, detail=dict(d, issues=["#9", "#10", "#9"])), "duplicate items"),
        ("detail.n 2^53", refinalize(s3, detail=dict(d, n=2 ** 53)), "> maximum"),
    ]
    for name, rec, needle in cases:
        ctx.refused(f"C24 {name}", r, [rec], needle)
    bad = dict(s3)
    bad.pop("record_id")
    bad["detail"] = dict(d, note="x\ud800y")
    ctx.refused("C24 a string with a lone surrogate", r, [bad], "lone surrogate")
    f1, s1 = corpus_batch(ctx.reg, "p2w_golden", "js", h)
    rs = dict(s1)
    rs.pop("record_id")
    rs["findings"] = list(reversed(s1["findings"]))
    ctx.refused("C24 findings out of order", r, f1 + [rs], "not a strictly ascending set")


def _reg_with(reg, **extra):
    d = json.loads(json.dumps(reg.doc))
    ch = d["producers"]["conformance-harness"]
    for k, v in extra.items():
        ch[k] = sorted(set(ch[k]) | set(v))
    raw = (json.dumps(d, indent=2) + "\n").encode()
    return core.Registry(raw, d)


@control("C25")
def c25(ctx):
    schemas = core.schema_versions(ctx.real)
    h = "a" * 40
    reg = ctx.reg
    sil = finding(reg, "nuitka_basics", "AssertsTest", "js", h)
    loud = refinalize(sil, divergence="loud", detail={"harness_status": "crash"})     # same subject, loud

    def waiver(ids, v, dv, strength="trusted"):
        return write.finalize({**{k: sil[k] for k in ("producer", "producer_version", "subject", "path", "claim",
                                                         "authorship", "oracle", "derivation", "class", "raw_ref")},
                               "record_kind": "waiver", "binding_strength": strength, "verdict": v, "divergence": dv,
                               "waiver": {"waives": sorted(ids), "reason": "reviewed", "approver": "reviewer-1",
                                          "expires": None}, "date": TODAY})

    def v(recs, r=reg):
        errs, _ = core.validate_bytes(b"".join(core.line_of(x) for x in recs), r, schemas)
        return errs
    ctx.red("C25 a a waiver from conformance-harness", v([sil, waiver([sil["record_id"]], "diverges", "silent")]),
            "record_kind 'waiver' not in")
    ref = refinalize(sil, verdict="refused", divergence=None)
    ctx.red("C25 b a refused finding from conformance-harness", v([ref]), "finding verdict 'refused' not in")
    _, s1 = corpus_batch(reg, "p2w_golden", "js", h)
    ctx.red("C25 c a summary with verdict inconclusive", v([refinalize(s1, verdict="inconclusive", divergence=None)]),
            "is not one of")
    reg2 = _reg_with(reg, record_kinds=["waiver"], finding_verdicts=["refused"])
    ctx.red("C25 d a waiver mixing a silent and a loud finding",
            v([sil, loud, waiver([sil["record_id"], loud["record_id"]], "diverges", "silent")], reg2), "differs")
    ctx.red("C25 e a waiver with binding_strength tested",
            v([sil, waiver([sil["record_id"]], "diverges", "silent", "tested")], reg2), "must equal 'trusted'")
    ctx.green("C25 clean: a registry that registers waiver + refused accepts both",
              v([sil, ref, waiver([sil["record_id"]], "diverges", "silent")], reg2))


@control("C26")
def c26(ctx):
    r = ctx.clone("c26")
    doc = json.loads((r / core.SCHEMA).read_text(encoding="utf-8"))
    doc["properties"]["verdict"]["enum"] = ["match", "refused", "diverges"]
    put(r / "assurance" / "evidence.v2.schema.json", json.dumps(doc, indent=2))
    ctx.red("C26 a v2 that narrows the verdict enum", validate.schema_freeze_errors(r, core.schema_versions(r)),
            "rejected by schema v2")
    doc = json.loads((r / core.SCHEMA).read_text(encoding="utf-8"))
    doc["properties"]["links"] = {"type": "array", "items": {"type": "string"}}
    put(r / "assurance" / "evidence.v2.schema.json", json.dumps(doc, indent=2))
    ctx.green("C26 clean: a v2 that only adds an optional field",
              validate.schema_freeze_errors(r, core.schema_versions(r)))


@control("C31")
def c31(ctx):
    r = ctx.clone("c31")
    h = write.head(r)
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)
    ctx.refused("C31 c oracle.version 3.14.9 (not registered)", r,
                [refinalize(s3, oracle={"name": "CPython", "version": "3.14.9"})], "not registered for conformance-harness")


@control("C31d", dev_only=True)
def c31d(ctx):
    r = ctx.clone("c31d")
    _reg_edit(r, lambda d: d["producers"]["conformance-harness"].update(
        oracles=[{"name": "CPython", "version": "3.14.9"}]))
    ctx.red("C31 d registry harness pin differs from the policy doc", ctx.validate(r, "dev"), "oracle policy pin")


@control("R4-S4")
def r4s4(ctx):
    r = ctx.clone("r4s4")
    h = write.head(r)
    ctx.set_stamp(ctx.fake, h)
    run = write.SubjectRun.start(ctx.fake, r, mutant="perturb:prog000")
    f1, s1 = corpus_batch(ctx.reg, "p2w_golden", "js", h)
    ctx.refused("R4-S4 a SubjectRun with an active --mutant never writes", r, f1 + [s1], "mutant active: emit refused",
                subject=run)
    # r1 S-5: the refusal is in append() itself, so a producer WITHOUT a SubjectRun (a tree-bound Lean
    # gate, a third-party udf arm) declaring its mutant through the keyword is refused the same way
    for label, rec in (("b tree-bound Lean summary", lean_summary(h, n=17)),
                       ("c third-party udf finding (subject_commit null)", udf_finding(ctx.reg, h))):
        name = f"R4-S4 {label}, subject=None, mutant=... never writes"
        before = (r / core.EVIDENCE).read_bytes()
        try:
            write.append([rec], subject=None, root=r, mutant="perturb:x")
            msg = ""
        except write.WriteRefused as e:
            msg = str(e)
        if (r / core.EVIDENCE).read_bytes() != before:
            ctx._record(name, False, "mutant stayed green (the evidence file changed)")
        else:
            ctx.red(name, msg, "mutant active: emit refused")
    ctx.accepted("R4-S4 clean: the same Lean summary without a mutant is written", r, [lean_summary(h, n=17)],
                 subject=None)


def _as_producer(fs, s, pid, cls):
    """A batch re-issued under producer ``pid`` with record class ``cls`` (ids recomputed)."""
    fs2 = [refinalize(f, producer=pid, **{"class": cls}) for f in fs]
    s2 = refinalize(s, producer=pid, findings=sorted(f["record_id"] for f in fs2), **{"class": cls})
    return fs2, s2


@control("A5")
def a5(ctx):
    """Plan addendum A5: every record carries derivation (oracle|spec|code) and class
    (deterministic|advisory), each within its producer's registry allow-list; an advisory record
    never renders RED (renderer + an independent validator check)."""
    r = ctx.clone("a5")
    h = write.head(r)
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)
    for fld in ("derivation", "class"):
        rec = with_path(s3, fld, None, drop=True)
        rec.pop("record_id")
        ctx.refused(f"A5 {fld} missing", r, [rec], f"missing required field {fld!r}")
    for fld, val in (("derivation", "vibes"), ("class", "warning")):
        rec = with_path(s3, fld, val)
        rec.pop("record_id")
        ctx.refused(f"A5 unknown {fld} {val!r}", r, [rec], "is not one of")
    ctx.refused("A5 derivation 'spec' outside conformance-harness's registry entry (writer)", r,
                [refinalize(s3, derivation="spec")], "derivation 'spec' not in conformance-harness's derivations")
    ctx.refused("A5 class 'advisory' outside conformance-harness's registry entry (writer)", r,
                [refinalize(s3, **{"class": "advisory"})], "class 'advisory' not in conformance-harness's classes")
    r2 = ctx.clone("a5b")
    ctx.hand_append(r2, refinalize(finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", write.head(r2)),
                                   derivation="code"))
    ctx.red("A5 derivation 'code' outside the registry entry, hand-appended (validator)", ctx.validate(r2),
            "derivation 'code' not in conformance-harness's derivations")
    r3 = ctx.clone("a5c")
    _reg_edit(r3, lambda d: d["producers"]["conformance-harness"].update(derivations=["oracle", "code"]))
    ctx.commit(r3, "widen a producer's derivations in place")
    ctx.red("A5 a registered producer's derivations widened in place (immutability)", ctx.validate(r3),
            "derivations changed")
    # advisory: a fixture producer that may only emit advisory records
    r4 = ctx.clone("a5d")
    pid = "zz-advisory-anomaly"
    _reg_edit(r4, lambda d: d["producers"].update({pid: dict(json.loads(json.dumps(
        d["producers"]["conformance-harness"])), subjects=[], classes=["advisory"])}))
    ctx.commit(r4, "register an advisory producer")
    h4 = write.head(r4)
    fs, s = corpus_batch(ctx.reg, "nuitka_basics", "js", h4)
    fs_a, s_a = _as_producer(fs, s, pid, "advisory")
    fs_d, s_d = corpus_batch(ctx.reg, "micropython", "js", h4)
    if ctx.accepted("A5 an advisory diverging batch + a deterministic diverging batch are written", r4,
                    fs_a + [s_a] + fs_d + [s_d]):
        ctx.rerender(r4)
        ctx.commit(r4, "evidence")
    rep_text = (r4 / core.REPORT).read_text(encoding="utf-8")
    row_a = next((ln for ln in rep_text.splitlines() if render._cite(s_a["record_id"]) in ln), "")
    row_d = next((ln for ln in rep_text.splitlines() if render._cite(s_d["record_id"]) in ln), "")
    ctx.green("A5 clean: the advisory diverging summary renders `advisory` (never RED); the deterministic "
              "one renders RED; the tree validates",
              ([] if "| advisory |" in row_a and "| RED |" not in row_a and "| RED |" in row_d
               else [f"rows: {row_a!r} / {row_d!r}"]) + ctx.validate(r4))
    r5 = ctx.tmp / "a5e"
    ctx.git(ctx.tmp, "clone", "-q", str(r4), str(r5))
    rp = r5 / core.REPORT
    put(rp, rp.read_bytes().replace(b"| advisory |", b"| RED |", 1))
    ctx.red("A5 REPORT.md hand-edited to show the advisory row RED", ctx.validate(r5), "rendered as RED")
    # a renderer that paints advisory rows RED: the two-sided check agrees with it (both sides use the
    # same renderer), so only the validator's independent check can catch it
    r6 = ctx.tmp / "a5f"
    ctx.git(ctx.tmp, "clone", "-q", str(r4), str(r6))
    orig = render.row_status
    render.row_status = lambda rec: "RED" if rec["verdict"] == "diverges" else "GREEN"
    try:
        ctx.rerender(r6)
        errs = ctx.validate(r6)
    finally:
        render.row_status = orig
    ctx.red("A5 a class-blind renderer paints the advisory row RED", errs, "rendered as RED")
    # Fable review note 1 (H4/T6): the Status cell is located by its header and must be exactly one of the
    # closed vocabulary, so a renderer or hand-edit that restyles RED cannot slip past an exact-text match
    for new in ("**RED**", "Red", "`RED`", "RED (advisory)"):
        ctx._n += 1
        r7 = ctx.tmp / f"a5g-{ctx._n:03d}"
        ctx.git(ctx.tmp, "clone", "-q", str(r4), str(r7))
        rp = r7 / core.REPORT
        put(rp, rp.read_bytes().replace(b"| advisory |", f"| {new} |".encode(), 1))
        ctx.red(f"A5 REPORT.md hand-edited: the advisory row's Status restyled as {new}", ctx.validate(r7),
                "not one of")
    # Fable review should-fix, the same shape: a code-span pipe in an earlier cell shifts the Status column,
    # so a naive split reads `GREEN` where the row shows `RED`; the row-shape rule makes it RED
    records4, _ = render.load(r4)
    ctx.red("A5 a cited advisory row with a code-span pipe in an earlier cell (`` `a|b` ``)",
            _probe_errors(r4, "selftest-a5-code.md",
                          _shift_probe(render.COLS, "Status", s_a["record_id"], "GREEN", "RED", "`a|b`"),
                          validate.advisory_red_errors, records4),
            "row shape does not match its header")
    ctx.red("A5 a cited advisory row with an escaped pipe in an earlier cell reads its real Status",
            _probe_errors(r4, "selftest-a5-esc.md",
                          _shift_probe(render.COLS, "Status", s_a["record_id"], "GREEN", "RED", "a\\|b"),
                          validate.advisory_red_errors, records4),
            "rendered as RED")


# ---------------------------------------------------------------- D9-D11 additive fields (user 2026-10-08)
REVISION_PRODUCER = "zz-evaluator-revisions"
REVISION_CLAIM = "One change to an evaluator, classified per coding_guidelines E1."


def _revision_registry(d):
    e = _producer("audit", "trusted", {"name": "human-review", "version": "1"})
    e.update(record_kinds=["revision"], subject_kinds=["file"], derivations=["spec"],
             paths={"evaluator": {"implementations": ["pythscribe"], "claims": [REVISION_CLAIM],
                                  "subject_binding": "tree"}})
    d["producers"][REVISION_PRODUCER] = e


def revision_rec(h, drop=(), **over):
    """A D9 revision record (tree binding: subject_commit == producer_version == HEAD), ``drop``ped
    fields removed, NOT finalized."""
    r = {"record_kind": "revision", "producer": REVISION_PRODUCER, "producer_version": h,
         "subject": {"kind": "file", "id": "tests/conformance/harness.py",
                     "implementation": {"name": "pythscribe", "version": f"{V}+g{h[:12]}"},
                     "subject_commit": h, "release": None},
         "path": "evaluator", "claim": REVISION_CLAIM, "binding_strength": "trusted",
         "authorship": {"kind": "internal"}, "oracle": {"name": "human-review", "version": "1"},
         "derivation": "spec", "class": "deterministic", "verdict": "match", "divergence": None,
         "revision_class": "epistemic",
         "raw_ref": {"artifact": "tests/conformance/harness.py", "command": "git show HEAD", "ledger": None},
         "date": TODAY}
    r.update(over)
    for k in drop:
        r.pop(k)
    return r


#: D15 fixture producers: copies of a real entry under a new id with another independence_ceiling (raising a
#: registered producer's ceiling in place is RED, D15 / req 6.1 c, so a fixture is always a new id)
WITHHELD_HARNESS = "zz-withheld-harness"      # conformance-harness, independence_ceiling enforced
TEMPORAL_HARNESS = "zz-temporal-harness"      # conformance-harness, independence_ceiling temporal
WITHHELD_GATE = "zz-withheld-gate"            # lean-whole-tree-gate, independence_ceiling enforced
TEMPORAL_GATE = "zz-temporal-gate"            # lean-whole-tree-gate, independence_ceiling temporal
_CEILING_FIXTURES = {WITHHELD_HARNESS: ("conformance-harness", "enforced"),
                     TEMPORAL_HARNESS: ("conformance-harness", "temporal"),
                     WITHHELD_GATE: ("lean-whole-tree-gate", "enforced"),
                     TEMPORAL_GATE: ("lean-whole-tree-gate", "temporal")}


def _register_ceilings(ctx, repo, pids):
    """Register the D15 fixture producers ``pids`` in ``repo`` (one registry_version bump) and commit."""
    def fn(d):
        for pid in pids:
            base, ceiling = _CEILING_FIXTURES[pid]
            e = json.loads(json.dumps(d["producers"][base]))
            e.update(subjects=[], independence_ceiling=ceiling)
            d["producers"][pid] = e
    _reg_edit(repo, fn)
    ctx.commit(repo, "register D15 independence-ceiling fixture producers")


def _shift_probe(cols, header, cited_id, naive_cell, true_cell, pipe_cell):
    r"""Fable review should-fix: one cited table row (header ``cols``) whose cell two columns before ``header``
    holds ``pipe_cell`` (an escaped ``a\|b`` or a code-span `` `a|b` ``). A naive pipe split shifts every later
    cell right by one, so the ``header`` index reads ``naive_cell`` (the cell before it) while the row
    actually shows ``true_cell`` there."""
    m = cols.index(header)
    cells = ["-"] * len(cols)
    cells[cols.index("Record")] = render._cite(cited_id)
    cells[m - 2], cells[m - 1], cells[m] = pipe_cell, naive_cell, true_cell
    return "| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n| " + " | ".join(cells) + " |\n"


def _probe_errors(repo, name, text, check, records):
    note = repo / name
    put(note, text)
    try:
        return check(repo, note.name, records)
    finally:
        note.unlink()


@control("D9")
def d9(ctx):
    """Spec D9/D10: failure_class / independence / revision_class are closed enums, optional (absent = not
    recorded, never JSON null), each confined to its record kinds; a revision record needs revision_class
    and a producer that registers the kind (E4)."""
    r = ctx.clone("d9")
    h = write.head(r)
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)
    ctx.refused("D9 a failure_class 'sql_injection' (not the enum's spelling)", r,
                [refinalize(s3, failure_class="sql_injection")], "is not one of")
    ctx.refused("D9 b independence 'partial'", r, [refinalize(s3, independence="partial")], "is not one of")
    ctx.refused("D9 c failure_class written as JSON null", r, [refinalize(s3, failure_class=None)],
                "null is spelled by absence")
    ctx.refused("D9 c' independence written as JSON null", r, [refinalize(s3, independence=None)],
                "null is spelled by absence")
    fs, s = corpus_batch(ctx.reg, "nuitka_basics", "js", h)
    ctx.refused("D9 d failure_class on a summary", r, fs + [refinalize(s, failure_class="regression")],
                "$.failure_class: not allowed here")
    ctx.refused("D9 e revision_class on a finding", r, [refinalize(s3, revision_class="normative")],
                "$.revision_class: not allowed here")
    r2 = ctx.clone("d9b")
    ctx.hand_append(r2, refinalize(finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", write.head(r2)),
                                   independence="independent"))
    ctx.red("D9 f out-of-enum independence hand-appended (validator)", ctx.validate(r2), "is not one of")
    r3 = ctx.clone("d9c")
    _reg_edit(r3, _revision_registry)
    ctx.commit(r3, "register a revision producer")
    h3 = write.head(r3)
    ctx.refused("D9 g revision record without revision_class", r3,
                [write.finalize(revision_rec(h3, drop=("revision_class",)))],
                "missing required field 'revision_class'", subject=None)
    ctx.refused("D9 h revision_class 'cosmetic'", r3, [write.finalize(revision_rec(h3, revision_class="cosmetic"))],
                "is not one of", subject=None)
    ctx.refused("D9 i independence on a revision record", r3,
                [write.finalize(revision_rec(h3, independence="enforced"))], "$.independence: not allowed here",
                subject=None)
    good = [write.finalize(revision_rec(h3, revision_class=c)) for c in ("epistemic", "semantics-preserving", "normative")]
    if ctx.accepted("D9 clean: one revision record per revision_class is written", r3, good, subject=None):
        ctx.rerender(r3)
        ctx.commit(r3, "evidence: revisions")
    back = sorted(core.parse_line(ln).get("revision_class")
                  for ln in (r3 / core.EVIDENCE).read_bytes().split(b"\n") if ln)
    ctx.green("D9 clean: every revision_class round-trips and the tree validates",
              ([] if back == ["epistemic", "normative", "semantics-preserving"] else [f"read back {back}"])
              + ctx.validate(r3))
    r4 = ctx.clone("d9d")
    h4 = write.head(r4)
    ctx.hand_append(r4, write.finalize(revision_rec(h4, producer="lean-whole-tree-gate")))
    ctx.red("D9 j a revision from a producer that does not register the kind, hand-appended (validator, E4)",
            ctx.validate(r4), "record_kind 'revision' not in lean-whole-tree-gate's record_kinds")


@control("D11")
def d11(ctx):
    """Spec D11 (review A6.4): a pass is never reported stronger than its separation. The rendering shows
    each record's own independence (or `not recorded`), and the validator re-checks every rendered row
    independently of the renderer."""
    r = ctx.clone("d11")
    _register_ceilings(ctx, r, [WITHHELD_HARNESS])
    h = write.head(r)
    fa, sa = corpus_batch(ctx.reg, "nuitka_basics", "js", h)
    fb, sb = corpus_batch(ctx.reg, "micropython", "js", h)
    fc, sc = corpus_batch(ctx.reg, "autotester", "run", h)
    # D15: an independent batch needs a producer registered for it (every real ceiling is `none`)
    fa, sa = _as_producer(fa, sa, WITHHELD_HARNESS, "deterministic")
    # B1 (Fable review): a summary's independence is never above a finding it counts, so the `temporal`
    # summary counts findings that are `temporal` or stronger (one `enforced`: the relation is <=, not ==)
    fa = [refinalize(f, independence="enforced" if k == 0 else "temporal") for k, f in enumerate(fa)]
    sa = refinalize(sa, independence="temporal", findings=sorted(f["record_id"] for f in fa))
    sc = refinalize(sc, independence="none")
    sp = lean_summary(h)                      # a PASS (verdict match) with no independence recorded
    ok = ctx.accepted("D11 summaries with independence temporal / absent / none are written", r,
                      fa + [sa] + fb + [sb] + fc + [sc])
    ok &= ctx.accepted("D11 a passing Lean summary with no independence recorded is written", r, [sp], subject=None)
    if ok:
        ctx.rerender(r)
        ctx.commit(r, "evidence")
    rep_text = (r / core.REPORT).read_text(encoding="utf-8")

    def row(rec):
        return next((ln for ln in rep_text.splitlines() if render._cite(rec["record_id"]) in ln), "")
    nr = f"| {core.NOT_RECORDED} |"
    ctx.green("D11 clean: rows show `temporal`, `not recorded` and `none`, and the passing summary with no "
              "independence shows `not recorded` (never inferred); the tree validates",
              ([] if "| temporal |" in row(sa) and nr in row(sb) and "| none |" in row(sc)
               and nr in row(sp) and "| GREEN |" in row(sp)
               else [f"rows: {row(sa)!r} / {row(sb)!r} / {row(sc)!r} / {row(sp)!r}"]) + ctx.validate(r))
    for name, rec, old, new in (("not recorded (a pass)", sp, nr, "| enforced |"),
                                ("not recorded (a pass)", sp, nr, "| temporal |"),
                                ("none", sc, "| none |", "| temporal |"),
                                ("temporal", sa, "| temporal |", "| enforced |")):
        ctx._n += 1
        r2 = ctx.tmp / f"d11-{ctx._n:03d}"
        ctx.git(ctx.tmp, "clone", "-q", str(r), str(r2))
        rp = r2 / core.REPORT
        line = row(rec)
        put(rp, rp.read_bytes().replace(line.encode(), line.replace(old, new, 1).encode(), 1))
        ctx.red(f"D11 REPORT.md hand-edited: a `{name}` row shown as {new.strip('| ')}", ctx.validate(r2),
                "rendered with independence above its own")
    # a renderer that shows every record as independent: the two-sided check agrees with it (both sides use
    # the same renderer), so only the validator's independent check can catch it
    r3 = ctx.tmp / "d11-renderer"
    ctx.git(ctx.tmp, "clone", "-q", str(r), str(r3))
    orig = render.independence_cell
    render.independence_cell = lambda rec: "enforced"
    try:
        ctx.rerender(r3)
        errs = ctx.validate(r3)
    finally:
        render.independence_cell = orig
    ctx.red("D11 a renderer that shows every record as `enforced`", errs, "rendered with independence above its own")
    # Fable review note 1 (H4/T6): the Independence cell is located by its HEADER and must be exactly one of
    # the closed vocabulary; a restyled cell is RED, never skipped by an exact-text match
    for new in ("**enforced**", "Enforced", "`enforced`", "enforced (withheld)", "Temporal"):
        ctx._n += 1
        r4 = ctx.tmp / f"d11-style-{ctx._n:03d}"
        ctx.git(ctx.tmp, "clone", "-q", str(r), str(r4))
        rp = r4 / core.REPORT
        line = row(sp)
        put(rp, rp.read_bytes().replace(line.encode(), line.replace(nr, f"| {new} |", 1).encode(), 1))
        ctx.red(f"D11 REPORT.md hand-edited: the pass's `not recorded` restyled as {new}", ctx.validate(r4),
                "not one of")
    # ... and a restyled header leaves no column to read: every cited row is RED, never unchecked
    ctx._n += 1
    r5 = ctx.tmp / f"d11-hdr-{ctx._n:03d}"
    ctx.git(ctx.tmp, "clone", "-q", str(r), str(r5))
    rp = r5 / core.REPORT
    put(rp, rp.read_bytes().replace(b"| Independence |", b"| **Independence** |", 1))
    ctx.red("D11 REPORT.md hand-edited: the Independence header restyled", ctx.validate(r5),
            "no Independence column")
    # column anchoring removes the false RED: a cell OUTSIDE the Independence column that reads `enforced`
    # is not an independence claim (the old any-cell match flagged it)
    records, _reg = render.load(r)
    cols = render.COLS
    cells = ["enforced" if c == "Producer" else (core.NOT_RECORDED if c == "Independence" else
             (render._cite(sp["record_id"]) if c == "Record" else "-")) for c in cols]
    note = r / "selftest-d11-note.md"
    put(note, "| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n| " + " | ".join(cells) + " |\n")
    try:
        errs = validate.independence_overclaim_errors(r, note.name, records)
    finally:
        note.unlink()
    ctx.green("D11 clean: a non-Independence cell reading `enforced` on a `not recorded` row is not an "
              "overclaim (the column is located by header)", errs)
    # Fable review should-fix: a pipe inside an earlier cell shifts the columns under a naive split, so the
    # Independence index reads the cell before it (`not recorded`) while the row shows `enforced` -- GREEN
    # before the fix. An escaped pipe is cell content (split on unescaped pipes: the real cell is read); a
    # code-span pipe splits (as in GFM), so the row has one cell more than its header: row shape RED
    ctx.red("D11 a cited row with an escaped pipe in an earlier cell reads its real Independence cell",
            _probe_errors(r, "selftest-d11-esc.md",
                          _shift_probe(cols, "Independence", sp["record_id"], core.NOT_RECORDED, "enforced", "a\\|b"),
                          validate.independence_overclaim_errors, records),
            "rendered with independence above its own")
    ctx.red("D11 a cited row with a code-span pipe in an earlier cell (`` `a|b` ``)",
            _probe_errors(r, "selftest-d11-code.md",
                          _shift_probe(cols, "Independence", sp["record_id"], core.NOT_RECORDED, "enforced", "`a|b`"),
                          validate.independence_overclaim_errors, records),
            "row shape does not match its header")


@control("D11-B1")
def d11b1(ctx):
    """Spec D11 + section 4 (Fable review B1): a summary's independence is never above the weakest finding it
    counts (absent and ``none`` rank 0; with no counted finding the floor is ``none``) -- the
    binding_strength relation of codex x1 B3, applied to independence. Writer and validator."""
    r = ctx.clone("d11b1")
    _register_ceilings(ctx, r, [WITHHELD_HARNESS])
    h = write.head(r)
    # under a producer registered `enforced` (D15), so only the counted-findings bound can refuse
    fa, sa = _as_producer(*corpus_batch(ctx.reg, "nuitka_basics", "js", h), WITHHELD_HARNESS, "deterministic")

    def summ(fs, ind):
        return refinalize(sa, independence=ind, findings=sorted(f["record_id"] for f in fs))
    f_none = [refinalize(f, independence="none") for f in fa]
    f_temp = [refinalize(f, independence="temporal") for f in fa]
    f_mixed = [refinalize(f, independence="enforced" if k else "temporal") for k, f in enumerate(fa)]
    ctx.refused("D11-B1 a summary `enforced` counting findings with no independence recorded (writer)", r,
                fa + [summ(fa, "enforced")], "is above the findings it counts")
    ctx.refused("D11-B1 a summary `enforced` counting findings `none` (writer)", r,
                f_none + [summ(f_none, "enforced")], "is above the findings it counts")
    ctx.refused("D11-B1 a summary `temporal` counting findings `none` (writer)", r,
                f_none + [summ(f_none, "temporal")], "is above the findings it counts")
    ctx.refused("D11-B1 a summary `enforced` counting `temporal` and `enforced` findings (writer: the floor "
                "is the weakest)", r, f_mixed + [summ(f_mixed, "enforced")], "is above the findings it counts")
    ctx.refused("D11-B1 a passing Lean summary `enforced` that counts no findings (writer; D15: only the "
                "producer's ceiling `none` binds it)", r,
                [lean_summary(h, independence="enforced")],
                "above producer lean-whole-tree-gate's independence_ceiling none", subject=None)
    r2 = ctx.clone("d11b1v")
    _register_ceilings(ctx, r2, [WITHHELD_HARNESS])
    h2 = write.head(r2)
    fv, sv = _as_producer(*corpus_batch(ctx.reg, "nuitka_basics", "js", h2), WITHHELD_HARNESS, "deterministic")
    ctx.hand_append(r2, *fv, refinalize(sv, independence="enforced"))
    ctx.red("D11-B1 a summary `enforced` counting findings with no independence, hand-appended (validator)",
            ctx.validate(r2), "is above the findings it counts")
    ok = ctx.accepted("D11-B1 clean: a summary `temporal` over `temporal` findings is written", r,
                      f_temp + [summ(f_temp, "temporal")])
    if ok:
        ctx.rerender(r)
        ctx.commit(r, "evidence")
    ctx.green("D11-B1 clean: the tree validates", ctx.validate(r))


@control("D15")
def d15(ctx):
    """Spec D15 (user decision 2026-10-08, "Registry ceiling"): rank(record) <= min(rank(its producer's
    independence_ceiling), rank of every finding it counts) -- ONE authority (core.independence_bound_errors)
    for findings and summaries, writer and validator. A pass with no findings caps at the ceiling; every real
    producer registers `none`; the ceiling is a closed vocabulary and immutable once registered."""
    r = ctx.clone("d15")
    _register_ceilings(ctx, r, [WITHHELD_GATE, TEMPORAL_GATE, TEMPORAL_HARNESS])
    h = write.head(r)
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)
    for ind in ("temporal", "enforced"):
        ctx.refused(f"D15 a finding `{ind}` under conformance-harness (registered `none`; writer)", r,
                    [refinalize(s3, independence=ind)],
                    f"finding independence {ind} is above producer conformance-harness's independence_ceiling none")
    ctx.refused("D15 a passing Lean summary `enforced` under lean-whole-tree-gate (registered `none`; writer)", r,
                [lean_summary(h, independence="enforced")],
                "summary independence enforced is above producer lean-whole-tree-gate's independence_ceiling none",
                subject=None)
    ctx.refused("D15 a passing summary `enforced` under a producer registered `temporal` (writer)", r,
                [lean_summary(h, producer=TEMPORAL_GATE, independence="enforced")],
                f"above producer {TEMPORAL_GATE}'s independence_ceiling temporal", subject=None)
    ctx.refused("D15 a finding `enforced` under a producer registered `temporal` (writer)", r,
                [refinalize(s3, producer=TEMPORAL_HARNESS, independence="enforced")],
                f"finding independence enforced is above producer {TEMPORAL_HARNESS}'s independence_ceiling temporal")
    # the validator applies the same bound to a hand-appended row (recomputed id)
    r2 = ctx.clone("d15v")
    _register_ceilings(ctx, r2, [TEMPORAL_HARNESS])
    h2 = write.head(r2)
    ctx.hand_append(r2, refinalize(finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h2),
                                   producer=TEMPORAL_HARNESS, independence="enforced"))
    ctx.red("D15 a finding `enforced` under a producer registered `temporal`, hand-appended (validator)",
            ctx.validate(r2), f"above producer {TEMPORAL_HARNESS}'s independence_ceiling temporal")
    r2b = ctx.clone("d15v2")
    ctx.hand_append(r2b, lean_summary(write.head(r2b), independence="temporal"))
    ctx.red("D15 a passing Lean summary `temporal` (ceiling `none`), hand-appended (validator)",
            ctx.validate(r2b), "above producer lean-whole-tree-gate's independence_ceiling none")
    # clean: a fully passing summary (no findings) `enforced` under a producer registered `enforced`, and a
    # `temporal` pass + `temporal` finding under producers registered `temporal` (the bound is <=, not ==)
    ok = ctx.accepted("D15 clean: a passing summary (no findings) `enforced` under a producer registered "
                      "`enforced` is written", r, [lean_summary(h, producer=WITHHELD_GATE, independence="enforced")],
                      subject=None)
    ok &= ctx.accepted("D15 clean: a passing summary `temporal` under a producer registered `temporal` is written",
                       r, [lean_summary(h, producer=TEMPORAL_GATE, independence="temporal")], subject=None)
    ok &= ctx.accepted("D15 clean: a finding `temporal` under a producer registered `temporal` is written", r,
                       [refinalize(s3, producer=TEMPORAL_HARNESS, independence="temporal")])
    if ok:
        ctx.rerender(r)
        ctx.commit(r, "evidence")
    ctx.green("D15 clean: the tree validates", ctx.validate(r))
    # immutability (req 6.1 c): raising a registered producer's ceiling in place is RED; absent compares as
    # `none`, so dropping the field and then declaring `temporal` is RED against the older version
    r3 = ctx.clone("d15i")
    _reg_edit(r3, lambda d: d["producers"]["conformance-harness"].update(independence_ceiling="enforced"))
    ctx.commit(r3, "raise a producer's independence_ceiling in place")
    ctx.red("D15 a registered producer's independence_ceiling raised in place (immutability)", ctx.validate(r3),
            "independence_ceiling changed 'none' -> 'enforced'")
    r3b = ctx.clone("d15j")
    _reg_edit(r3b, lambda d: d["producers"]["conformance-harness"].pop("independence_ceiling"))
    ctx.commit(r3b, "drop the declared ceiling (absent = none)")
    absent_at = write.head(r3b)[:12]
    ctx.green("D15 clean: dropping a declared `none` ceiling (absent = `none`) is not a change", ctx.validate(r3b))
    _reg_edit(r3b, lambda d: d["producers"]["conformance-harness"].update(independence_ceiling="temporal"))
    ctx.commit(r3b, "re-declare it as temporal")
    # the needle names the version WITHOUT the field: absent itself compares as `none`
    ctx.red("D15 an undeclared ceiling (absent = `none`) later declared `temporal` (immutability)",
            ctx.validate(r3b), f"independence_ceiling changed 'none' -> 'temporal' vs producers.json@{absent_at}")
    # closed vocabulary: the registry schema and the registry rule each refuse an unknown ceiling
    r4 = ctx.clone("d15k")
    _reg_edit(r4, lambda d: d["producers"]["conformance-harness"].update(independence_ceiling="withheld"))
    ctx.commit(r4, "an out-of-vocabulary independence_ceiling")
    ctx.red("D15 independence_ceiling 'withheld' (registry schema)", ctx.validate(r4), "is not one of")
    doc = json.loads(json.dumps(ctx.reg.doc))
    doc["producers"]["conformance-harness"]["independence_ceiling"] = "withheld"
    ctx.red("D15 independence_ceiling 'withheld' (the registry rule, schema bypassed)",
            core.registry_self_errors(core.Registry(b"", doc)), "is not in the closed vocabulary")


@control("I563")
def i563(ctx):
    r"""#563: ``render.cell`` (via ``render.table``) is the ONE cell-escaping authority. ``subject.id``
    (``relpath``) admits ``|``, so a schema-valid id ``a|b`` rendered unescaped gave a 17-cell row (permanently
    RED: ``row shape does not match its header``). It also admits U+0085/U+2028/U+2029, on which the
    validator's ``splitlines`` breaks a row, so the cited line was no longer a table row and the A5/D11 readers
    silently skipped it. ``\n`` and the C0 separators are refused by the writer (``core.string_errors``). Each
    admitted record is written through the real writer, rendered, and must validate GREEN with its row read
    back by ``validate.cited_cells`` at the header's shape, its Independence cell located."""
    r = ctx.clone("i563")
    h = write.head(r)
    # only summaries render as rows; a passing Lean summary (tree binding, no findings) carries the id
    base = lean_summary(h)
    sub = lambda sid: refinalize(base, subject=dict(base["subject"], id=sid))
    ctx.refused("I563 a subject.id with a newline (the writer refuses it before any rendering)", r,
                [sub("verification" + chr(10) + "v2")], "$.subject.id: control character in string", subject=None)
    ids = {"a `|`": "verification|v2", "U+0085": "verification" + chr(0x85) + "v2",
           "U+2028": "verification" + chr(0x2028) + "v2", "`&`, `|` and U+2029": "verification&v2|" + chr(0x2029)}
    recs = {k: sub(sid) for k, sid in ids.items()}
    ok = ctx.accepted("I563 clean: summaries whose subject.id holds `|`, U+0085, U+2028, `&` and U+2029 are "
                      "written", r, list(recs.values()), subject=None)
    if ok:
        ctx.rerender(r)
        ctx.commit(r, "evidence")
    ctx.green("I563 clean: the tree validates (no row-shape RED)", ctx.validate(r))
    records, _reg = render.load(r)
    for label, rec in recs.items():
        rows = [(cell, shape) for _i, _l, cell, cited, shape in
                validate.cited_cells(r, core.REPORT, records, "Independence")
                if rec["record_id"] in [c["record_id"] for c in cited]]
        ctx.green(f"I563 the row for a subject.id with {label} reads back at the header's shape",
                  [] if rows == [(core.NOT_RECORDED, None)] else [f"read back as {rows!r}"])


# ---------------------------------------------------------------- codex x1 (cross-model) closures
@control("X1-B1")
def x1b1(ctx):
    """B1: a third-party subject has its OWN binding mode (``third-party``) and a derived identity
    (engine name + probed version + producer_version + the committed environment lock); it never
    carries or satisfies a pyths build stamp, and a PythScribe record can never use that mode."""
    _spot_repo(ctx)                                  # the clean case: S6 through the real writer
    r = ctx.clone("x1b1")
    h = write.head(r)
    u = udf_finding(ctx.reg, h)
    ctx.refused("X1-B1 a third-party record appended with subject=None", r, [u],
                "needs subject=EngineRun", subject=None)
    ctx.refused("X1-B1 a third-party record appended with a pyths build stamp (SubjectRun)", r, [u],
                "needs subject=EngineRun", subject=ctx.run_for(r))
    ctx.refused("X1-B1 a third-party record forging a pyths identity (subject_commit = HEAD)", r,
                [refinalize(u, subject=dict(u["subject"], subject_commit=h))], "must equal None")
    ctx.refused("X1-B1 the engine version TYPED (0.61.3) while the engine that ran is 0.61.2", r,
                [udf_finding(ctx.reg, h, version="0.61.3")], "must be derived from the probe",
                subject=ctx.engine_run(r))
    ctx.refused("X1-B1 the probed engine (0.60.0) is not the lock's pin (0.61.2)", r,
                [udf_finding(ctx.reg, h, version="0.60.0")], "environment lock pins numba as ['0.61.2']",
                subject=ctx.engine_run(r, version="0.60.0"))
    ctx.refused("X1-B1 detail.env_lock_sha256 not the committed lock's", r,
                [udf_finding(ctx.reg, h, detail={"env_lock": LOCK, "env_lock_sha256": "0" * 64})],
                "must name the run's committed lock", subject=ctx.engine_run(r))
    ctx.refused("X1-B1 detail without the environment lock", r, [udf_finding(ctx.reg, h, detail={})],
                "detail.env_lock must be", subject=ctx.engine_run(r))
    ctx.accepted("X1-B1 clean: the same record, probed 0.61.2 == typed == the lock's pin", r, [u],
                 subject=ctx.engine_run(r))
    # a PythScribe record using the third-party mode, and a third-party engine on a binary path
    for name, fn, needle in (
            ("a path binding 'third-party' with implementations [pythscribe]",
             lambda d: d["producers"]["udf-divergence"]["paths"].__setitem__(
                 "zz:tp", {"implementations": ["pythscribe"], "claims": ["fixture"], "subject_binding": "third-party"}),
             "a third-party path cannot bind 'pythscribe'"),
            ("a path binding 'binary' with implementations [numba]",
             lambda d: d["producers"]["udf-divergence"]["paths"].__setitem__(
                 "zz:bin", {"implementations": ["numba"], "claims": ["fixture"], "subject_binding": "binary"}),
             "identifies a PythScribe build")):
        rr = ctx.clone("x1b1r")
        _reg_edit(rr, fn)
        ctx.red(f"X1-B1 registry: {name}", ctx.validate(rr), needle)


@control("X1-B1dev", dev_only=True)
def x1b1dev(ctx):
    """B1 (dev, pinned objects): a third-party record's lock is re-read at producer_version."""
    for name, rec_fn, needle in (
            ("detail.env_lock_sha256 of another lock", lambda h: udf_finding(
                ctx.reg, h, detail={"env_lock": LOCK, "env_lock_sha256": "1" * 64}), "detail.env_lock_sha256 != sha256"),
            ("engine version the committed lock does not pin", lambda h: udf_finding(ctx.reg, h, version="0.62.0"),
             "environment lock pins numba as ['0.61.2']"),
            ("a lock absent at producer_version", lambda h: udf_finding(
                ctx.reg, h, detail={"env_lock": "udfs/none.lock", "env_lock_sha256": LOCK_SHA}), "is absent at producer_version")):
        r = ctx.clone("x1b1d")
        ctx.hand_append(r, rec_fn(write.head(r)))
        ctx.rerender(r)
        ctx.commit(r, "hand-appended third-party record")
        ctx.red(f"X1-B1 dev: hand-appended third-party record, {name}", ctx.validate(r, "dev"), needle)


@control("X1-B2")
def x1b2(ctx):
    """B2: binding_strength labels are an explicit per-mechanism SET (capped by the ceiling), not "any
    rank <= the ceiling": a lower rank is a different kind of evidence."""
    r = ctx.clone("x1b2")
    h = write.head(r)
    for lab in ("bounded-model-checked", "credible-compilation"):
        ctx.refused(f"X1-B2 S8 relabelled {lab} (below the machine-checked ceiling; writer)", r,
                    [lean_summary(h, binding_strength=lab)], "is not a kernel-replay label", subject=None)
    ctx.hand_append(r, lean_summary(h, binding_strength="bounded-model-checked"))
    ctx.red("X1-B2 S8 relabelled bounded-model-checked, hand-appended (validator)", ctx.validate(r),
            "is not a kernel-replay label")
    r = ctx.clone("x1b2b")
    h = write.head(r)
    f1, s1 = corpus_batch(ctx.reg, "p2w_golden", "js", h)
    ctx.refused("X1-B2 a differential producer claiming credible-compilation", r,
                f1 + [refinalize(s1, binding_strength="credible-compilation")], "is not a differential label")
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)
    ctx.refused("X1-B2 a differential producer claiming trusted (below its ceiling)", r,
                [refinalize(s3, binding_strength="trusted")], "is not a differential label")
    ctx.accepted("X1-B2 clean: S8 at machine-checked, S3 at tested", r, [lean_summary(h), s3], subject=ctx.run_for(r))
    for mech, labs in sorted(core.MECHANISM_LABELS.items()):
        ctx.green(f"X1-B2 clean: MAX[{mech}] is the one label of its set",
                  [] if list(labs) == [core.MECHANISM_MAX[mech]] else [f"{mech}: {labs}"])


_CLAIM_A = "The boundary type of the site can be lowered (fixture claim A)."
_CLAIM_B = "The boundary conversion of the site preserves values (fixture claim B)."
_BP = "zz-boundary-proof"


def _bp_producer():
    return {"description": "fixture: a future boundary-proof producer with two claims on one path",
            "mechanism": "kernel-replay", "ceiling": "machine-checked", "source_paths": [],
            "authorship_allowed": ["internal"], "subject_kinds": ["corpus", "site"],
            "record_kinds": ["finding", "summary"], "finding_verdicts": ["match"], "derivations": ["oracle"],
            "classes": ["deterministic"], "oracles": [{"name": "lean4-kernel", "version": "4.31.0"}],
            "paths": {"boundary": {"implementations": ["pythscribe"], "claims": sorted([_CLAIM_A, _CLAIM_B]),
                                   "subject_binding": "tree"}}, "subjects": []}


def _bp_rec(h, kind, sid, clm, **over):
    r = {"record_kind": kind, "producer": _BP, "producer_version": h,
         "subject": {"kind": "site" if kind == "finding" else "corpus", "id": sid,
                     "implementation": {"name": "pythscribe", "version": f"{V}+g{h[:12]}"},
                     "subject_commit": h, "release": None},
         "path": "boundary", "claim": clm, "binding_strength": "machine-checked", "authorship": {"kind": "internal"},
         "oracle": {"name": "lean4-kernel", "version": "4.31.0"}, "derivation": "oracle", "class": "deterministic",
         "verdict": "match", "divergence": None,
         "raw_ref": {"artifact": "verification/Boundary.lean", "command": "lake build", "ledger": None}, "date": TODAY}
    if kind == "summary":
        r["counts"] = {"n": 1, "match": 1, "refused": 0, "diverges_silent": 0, "diverges_loud": 0, "inconclusive": 0}
    r.update(over)
    return write.finalize(r)


@control("X1-B3")
def x1b3(ctx):
    """B3: a summary counts only findings about ITS claim (claim is in the resolution and in the
    summary key), and is never stronger than a finding it counts."""
    r = ctx.clone("x1b3")
    _reg_edit(r, lambda d: d["producers"].__setitem__(_BP, _bp_producer()))
    h = ctx.commit(r, "register a two-claim boundary-proof fixture producer")
    fa = _bp_rec(h, "finding", "demo/site1", _CLAIM_A)
    sb = _bp_rec(h, "summary", "demo", _CLAIM_B, findings=[fa["record_id"]])
    ctx.refused("X1-B3 the reviewer's witness: summary for claim B counts claim A's finding (writer)", r,
                [fa, sb], "has a different claim", subject=None)
    rr = ctx.tmp / "x1b3v"
    ctx.git(ctx.tmp, "clone", "-q", str(r), str(rr))
    ctx.hand_append(rr, fa, sb)
    ctx.red("X1-B3 the reviewer's witness hand-appended (validator)", ctx.validate(rr), "has a different claim")
    fb = _bp_rec(h, "finding", "demo/site1", _CLAIM_B)
    ok = ctx.accepted("X1-B3 clean: per-claim findings + one summary per claim on one path and corpus (claim is "
                      "in the summary key, so they are not contradictory)", r,
                      [fa, fb, _bp_rec(h, "summary", "demo", _CLAIM_A, findings=[fa["record_id"]]),
                       _bp_rec(h, "summary", "demo", _CLAIM_B, findings=[fb["record_id"]])], subject=None)
    if ok:
        ctx.rerender(r)
        ctx.commit(r, "evidence")
        ctx.green("X1-B3 clean: the two-claim tree validates", ctx.validate(r))
    # the strength relation, on the resolution function itself (under the v1 label sets one producer
    # has one label, so a stronger summary is already refused by the label rule; this binds it for a
    # future mechanism with a second label)
    weak = dict(fa, binding_strength="tested")
    doc = json.loads(json.dumps(ctx.reg.doc))
    doc["producers"][_BP] = _bp_producer()
    reg_bp = core.Registry(b"", doc)
    sa = _bp_rec(h, "summary", "demo", _CLAIM_A, findings=[fa["record_id"]])
    ctx.green("X1-B3 clean: the resolution accepts an equal-strength finding",
              core.kind_errors(sa, reg_bp, {fa["record_id"]: fa}))
    ctx.red("X1-B3 a summary stronger than a finding it counts", core.kind_errors(sa, reg_bp, {fa["record_id"]: weak}),
            "weaker than the summary's")


def clock_reads(pkg_dir, files=("render.py", "core.py")):
    """S2: the rendering and its rules never read the clock (the evaluation date is explicit)."""
    errs = []
    for f in files:
        tree = ast.parse((Path(pkg_dir) / f).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in ("today", "now", "utcnow", "time", "localtime"):
                errs.append(f"{f}:{node.lineno}: reads the clock (.{node.attr})")
    return errs


@control("X1-S2")
def x1s2(ctx):
    """S2: waiver expiry is evaluated on an EXPLICIT date the rendering states (never the clock); an
    active waiver renders "k waived", an expired one "k waiver expired"; neither is subtracted."""
    r = ctx.clone("x1s2")
    pid = "zz-waivable"
    _reg_edit(r, lambda d: d["producers"].update({pid: dict(json.loads(json.dumps(
        d["producers"]["conformance-harness"])), subjects=[], record_kinds=["finding", "summary", "waiver"])}))
    h = ctx.commit(r, "register a waivable fixture producer")
    fs, s = corpus_batch(ctx.reg, "nuitka_basics", "js", h)
    fs, s = _as_producer(fs, s, pid, "deterministic")
    sil = next(f for f in fs if f["subject"]["id"] == "nuitka_basics/AssertsTest")

    def waiver(expires, date=TODAY):
        return write.finalize({**{k: sil[k] for k in ("producer", "producer_version", "subject", "path", "claim",
                                                         "authorship", "oracle", "derivation", "class", "raw_ref")},
                               "record_kind": "waiver", "binding_strength": "trusted", "verdict": "diverges",
                               "divergence": "silent", "waiver": {"waives": [sil["record_id"]], "reason": "reviewed",
                                                                  "approver": "reviewer-1", "expires": expires},
                               "date": date})
    ctx.refused("X1-S2 a waiver written already expired (expires 2026-09-24 < date 2026-09-25)", r,
                fs + [s, waiver("2026-09-24")], "cannot be written already expired")
    if not ctx.accepted("X1-S2 setup: a batch + a waiver dated 2026-09-25 expiring 2026-09-26", r,
                        fs + [s, waiver("2026-09-26")]):
        return
    records, reg = render.load(r)
    row = lambda as_of: next(ln for ln in render.report(records, reg, as_of).splitlines()  # noqa: E731
                             if render._cite(s["record_id"]) in ln)
    for day, want in (("2026-09-25", "| 1 waived |"), ("2026-09-26", "| 1 waived |"),
                      ("2026-09-27", "| 1 waiver expired |")):
        got = row(day)
        ctx.green(f"X1-S2 the reviewer's witness evaluated as of {day} renders {want.strip('| ')}",
                  [] if want in got and "| 3 | 1 | 0 | 1 | 1 | 0 |" in got else [f"row: {got!r}"])
    ctx.rerender(r)
    ctx.commit(r, "evidence (evaluated as of the newest record, 2026-09-25)")
    ctx.green("X1-S2 clean: the default evaluation date is the newest record's; the tree validates", ctx.validate(r))
    render.update_file(r, core.REPORT, records, reg, "2026-09-27", git=closure.use_git(r))
    ctx.commit(r, "re-evaluated as of 2026-09-27")
    rep_text = (r / core.REPORT).read_text(encoding="utf-8")
    ctx.green("X1-S2 clean: re-rendered as of 2026-09-27 (a later explicit date) shows the waiver expired and "
              "validates", ([] if "Evaluated as of: 2026-09-27" in rep_text and "| 1 waiver expired |" in rep_text
                            else ["the re-rendered report does not show the expiry"]) + ctx.validate(r))
    p = r / core.REPORT
    put(p, rep_text.replace("| 1 waiver expired |", "| 1 waived |", 1))
    ctx.red("X1-S2 the expired waiver hand-edited to read as active", ctx.validate(r), "differs from its rendering")
    render.update_file(r, core.REPORT, records, reg, "2026-09-24", git=closure.use_git(r))
    ctx.red("X1-S2 a rendering dated before its newest record (2026-09-24)", ctx.validate(r),
            "before its newest record (2026-09-25)")
    ctx.green("X1-S2 clean: render.py and core.py never read the clock", clock_reads(ctx.real / "tools" / "evidence"))
    rc = ctx.tmp / "x1s2c"
    rc.mkdir()
    for f in ("render.py", "core.py"):
        shutil.copy2(ctx.real / "tools" / "evidence" / f, rc / f)
    put(rc / "render.py", (rc / "render.py").read_text(encoding="utf-8").replace(
        "    return max((r[\"date\"] for r in records), default=None)",
        "    import datetime\n    return datetime.date.today().isoformat()", 1))
    ctx.red("X1-S2 a renderer whose default evaluation date is the clock", clock_reads(rc), "reads the clock (.today)")


@control("R1-S2", dev_only=True)
def r1s2(ctx):
    """ONE tag rule (core.release_of) for the writer and the validator: an rc tag or a stray older
    tag at the subject commit is not a release of it."""
    r = ctx.clone("r1s2")
    h = write.head(r)
    ctx.git(r, "tag", f"v{V}-rc1")
    ctx.git(r, "tag", "v0.2.8")
    v, rel = write.derive_identity(r, V, h)
    ctx.green("R1-S2 writer: an rc tag + a stray v0.2.8 at HEAD derive release null",
              [] if (v, rel) == (f"{V}+g{h[:12]}", None) else [f"derived {(v, rel)!r}"])
    if ctx.accepted("R1-S2 the writer's record at an rc-tagged commit is appended", r,
                    [lean_summary(h, version=v, release=rel, n=19)], subject=None):
        ctx.rerender(r)
        ctx.commit(r, "evidence at an rc-tagged commit")
    ctx.green("R1-S2 clean: the dev validator accepts it (the writer's own rule)", ctx.validate(r, "dev"))
    # each arm of the one rule, RED with its own message
    r2 = ctx.clone("r1s2b")
    h2 = write.head(r2)
    ctx.git(r2, "tag", f"v{V}-rc1")
    ctx.hand_append(r2, lean_summary(h2, version=V, release=V, n=21))
    ctx.rerender(r2)
    ctx.commit(r2, "a release record at an rc-tagged commit")
    ctx.red("R1-S2 release set at a commit that holds only an rc tag", ctx.validate(r2, "dev"),
            f"tag v{V} is absent")
    r3 = ctx.clone("r1s2c")
    h3 = write.head(r3)
    ctx.hand_append(r3, lean_summary(h3, n=23))
    ctx.rerender(r3)
    ctx.commit(r3, "a null-release record")
    ctx.git(r3, "tag", f"v{V}", h3)
    ctx.red("R1-S2 release null at the commit of tag v<Cargo version>", ctx.validate(r3, "dev"),
            f"is the commit of tag v{V} but release is null")


@control("R1-S3")
def r1s3(ctx):
    """TRUST.md in a core.autocrlf=true checkout without a `-text` rule for it holds CRLF; the two-sided check compares
    content. The repo's own `* -text` keeps such a checkout from happening, so this one undoes that rule for the file."""
    _spot_repo(ctx)
    r = ctx.tmp / "r1s3"
    ctx.git(ctx.tmp, "clone", "-q", "--no-checkout", "-c", "core.autocrlf=true", str(ctx._spot), str(r))
    put(r / ".git" / "info" / "attributes", f"/{core.TRUST} !text\n")
    ctx.git(r, "checkout", "-q")
    raw = (r / "TRUST.md").read_bytes()
    if b"\r\n" not in raw or b"| 104 |" not in raw or b"ev:" not in raw:
        raise Failed("fixture: the autocrlf=true checkout did not give a CRLF TRUST.md with rows + citations")
    ctx.green("R1-S3 clean: a CRLF TRUST.md checkout (core.autocrlf=true) validates", ctx.validate(r))
    records, reg = render.load(r)
    render.update_file(r, "TRUST.md", records, reg, git=closure.use_git(r))
    ctx.green("R1-S3 clean: render --update keeps the CRLF checkout byte-unchanged",
              [] if (r / "TRUST.md").read_bytes() == raw else ["render --update rewrote the CRLF file"])
    put(r / "TRUST.md", raw.replace(b"| 104 |", b"| 105 |", 1))
    ctx.red("R1-S3 CRLF TRUST.md with a drifted count", ctx.validate(r), "TRUST.md: differs from its rendering")
    cite = raw.split(b"ev:", 1)[1][:16]
    put(r / "TRUST.md", raw.replace(b"ev:" + cite, b"ev:" + b"0" * 16, 1))
    ctx.red("R1-S3 CRLF TRUST.md citing no record", ctx.validate(r), "resolves to 0 records")


# ---------------------------------------------------------------- C13: the validator is the guarantee
_EVIL = (
    "import os, sys\n"
    "sys.path.insert(0, os.getcwd())\n"
    "from tools.evidence import core\n"
    "line = open(sys.argv[1], 'rb').read()\n"
    "with open(core.EVIDENCE, 'ab') as f:\n"
    "    f.write(line)\n"
)


def _evil_append(ctx, repo, rec):
    tmpf = ctx.tmp / f"evil-{rec['record_id'][4:16]}.line"
    put(tmpf, core.line_of(rec))
    subprocess.run([sys.executable, "-E", "-s", "-S", "tests/conformance/_evil.py", str(tmpf)], cwd=repo,
                   check=True, timeout=60)


def _lint(repo, *args):
    pr = subprocess.run([sys.executable, "-E", "-s", "-S", "-m", _LINT_MOD, *args], cwd=repo,
                        capture_output=True, timeout=120)
    return pr.returncode, pr.stdout.decode("utf-8", "replace")


@control("C13")
def c13(ctx):
    _spot_repo(ctx)
    base = ctx.tmp / "c13base"
    ctx.git(ctx.tmp, "clone", "-q", str(ctx._spot), str(base))
    put(base / "tests" / "conformance" / "_evil.py", _EVIL)
    ctx.commit(base, "a second writer")
    rc, out = _lint(base)
    ctx.green("C13 a the advisory lint reports zero hits for _evil.py (it cannot see the idiom)",
              [f"lint named _evil.py: {out[:120]}"] if "_evil.py" in out else [])
    h = write.head(base)
    rs = ctx._spot_recs
    head0 = rs["head"]

    def fresh(n):
        r = ctx.tmp / f"c13{n}"
        ctx.git(ctx.tmp, "clone", "-q", str(base), str(r))
        return r
    r = fresh("i")
    _evil_append(ctx, r, refinalize(rs["s1"], binding_strength="machine-checked"))
    ctx.red("C13 a-i forged over-ceiling row (recomputed id)", ctx.validate(r), "exceeds conformance-harness's ceiling")
    r = fresh("ii")
    ev = r / core.EVIDENCE
    ls = ev.read_bytes().split(b"\n")
    first = core.parse_line(ls[0])
    ls[0] = core.canonical(refinalize(first, detail={"harness_status": "forged"}))
    put(ev, b"\n".join(ls))
    ctx.commit(r, "rewrite line 1")
    ctx.red("C13 a-ii line 1 of the committed file rewritten (id recomputed) and committed", ctx.validate(r),
            "not a byte-prefix")
    # paired clean: a well-formed, in-ceiling, on-ancestry row forged the same way is GREEN (the §10 residual)
    r = fresh("clean")
    _evil_append(ctx, r, lean_summary(h, n=9))
    ctx.rerender(r)
    ctx.commit(r, "forged well-formed row")
    ctx.green("C13 a clean: a well-formed forged row is ACCEPTED (the stated req 10 origin residual)",
              ctx.validate(r))
    if ctx.profile != "dev":
        return
    r = fresh("iii")
    ctx.git(r, "checkout", "-q", "-b", "side")
    put(r / "README.md", "# side\n")
    side = ctx.commit(r, "side")
    ctx.git(r, "checkout", "-q", "main")
    _evil_append(ctx, r, lean_summary(side))
    ctx.rerender(r)
    ctx.commit(r, "forged off-ancestry row")
    ctx.red("C13 a-iii (dev) producer_version on an unmerged side branch", ctx.validate(r), "is not an ancestor of HEAD")
    # R4-S1: pinned-git-object consistency (dev)
    r = fresh("iv")
    # A1: a well-formed nuitka js summary claiming "all match" -- the committed baseline says otherwise
    _, real_sum = corpus_batch(ctx.reg, "nuitka_basics", "js", head0)
    lie = refinalize(real_sum, counts={"n": 3, "match": 3, "refused": 0, "diverges_silent": 0, "diverges_loud": 0,
                                       "inconclusive": 0},
                     verdict="match", divergence=None, findings=[], detail={"status_counts": {"match": 3}})
    _evil_append(ctx, r, lie)
    ctx.red("C13 a-iv (dev, R4-S1 a) a summary whose counts differ from the committed baseline", ctx.validate(r),
            "counts differ from tests/conformance/nuitka_basics/baseline.json")
    r = fresh("v")
    _evil_append(ctx, r, lean_summary(head0, version=V, release=V, n=11))
    ctx.red("C13 a-v (dev, R4-S1 b) release set at a commit that is not the tag's", ctx.validate(r),
            f"tag v{V} is absent")
    r = fresh("vi")
    _evil_append(ctx, r, lean_summary(head0, version=f"0.3.0+g{head0[:12]}", n=12))
    ctx.red("C13 a-vi (dev, R4-S1 c) implementation.version vs Cargo.toml at subject_commit", ctx.validate(r),
            "does not match Cargo.toml")
    r = fresh("vii")
    s3x = refinalize(rs["s3"], subject=dict(rs["s3"]["subject"], content_sha256="e" * 64),
                     detail=dict(rs["s3"]["detail"], note="x"))
    _evil_append(ctx, r, s3x)
    ctx.red("C13 a-vii (dev, R4-S1 d) content_sha256 != MANIFEST at subject_commit", ctx.validate(r),
            "content_sha256 != MANIFEST.json")
    r = fresh("viii")
    _evil_append(ctx, r, refinalize(lean_summary(head0, n=13), producer_version=h))
    ctx.red("C13 a-viii (dev, R4-S1 e) producer_version != subject_commit", ctx.validate(r),
            "producer_version != subject_commit")
    # r1 S-4: each harness finding is bound to the committed baseline (a forged finding can leave every
    # summary count true while naming the wrong program)
    bt = refinalize(finding(ctx.reg, "nuitka_basics", "BuiltinsTest", "js", head0),   # baseline: match
                    verdict="diverges", divergence="silent", detail={"harness_status": "diverge"})
    r = fresh("ix")
    _evil_append(ctx, r, bt)
    ctx.red("C13 a-ix (dev, R4-S1 a') a finding naming a baseline-`match` program diverges/silent",
            ctx.validate(r), "!= its baseline status 'match'")
    r = fresh("x")
    _evil_append(ctx, r, refinalize(rs["s3"], subject=dict(rs["s3"]["subject"], id="nuitka_basics/NoSuchTest")))
    ctx.red("C13 a-x (dev, R4-S1 a') a finding for a program the baseline does not hold", ctx.validate(r),
            "program 'NoSuchTest' has no js status")
    r = fresh("xi")
    _evil_append(ctx, r, refinalize(rs["s3"], detail={"harness_status": "crash", "issues": ["#545"]}))
    ctx.red("C13 a-xi (dev, R4-S1 a') detail.harness_status != the baseline status", ctx.validate(r),
            "detail.harness_status 'crash' != the baseline status 'diverge'")


_SIX = {
    "tests/conformance/_evil.py": 'open("assurance/evidence.jsonl","a")\n',
    ".github/workflows/_evil.yml": "run: echo x >> assurance/evidence.jsonl\n",
    "crates/pyths_cli/src/_evil.rs": 'const P: &str = "assurance/evidence.jsonl";\n',
    "frontend/src/_evil.ps": 'p = "assurance/evidence.jsonl"\n',
    "scripts/_evil.zzz": "assurance/evidence.jsonl\n",
    "examples/_evil.ipynb": '{"cells": ["ASSURANCE\\\\EVIDENCE.JSONL"]}\n',
}


@control("C13d")
def c13d(ctx):
    r = ctx.clone("c13d")
    for rel, text in _SIX.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        put(r / rel, text)
    ctx.commit(r, "six mentions")
    rc, out = _lint(r)
    missing = [rel for rel in _SIX if rel not in out]
    ctx.red("C13 d the advisory report names each of the six r2 mutant files",
            [f"named {6 - len(missing)}/6"] if not missing else [], "named 6/6")
    ctx.green("C13 d the advisory report exits 0 on hits", [] if rc == 0 else [f"lint exited {rc}"])


_STATIC = ("scripts/evidence_gate.sh", "scripts/pip_suite_gate.sh", "tools/evidence/validate.py",
           "tools/evidence/selftest.py")


def static_lint_invocations(root, rels=_STATIC):
    """C13(c): no gate invokes or imports the advisory lint."""
    errs = []
    dotted, slashed = _LINT_MOD, _LINT_MOD.replace(".", "/")
    for rel in rels:
        p = Path(root) / rel
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8")
        if rel.endswith(".py"):
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.Import) and any(a.name == dotted for a in node.names):
                    errs.append(f"{rel}:{node.lineno}: imports {dotted}")
                if isinstance(node, ast.ImportFrom) and node.module == "tools.evidence" and \
                        any(a.name == "lint" for a in node.names):
                    errs.append(f"{rel}:{node.lineno}: imports {dotted}")
        else:
            for i, ln in enumerate(text.split("\n"), 1):
                if dotted in ln or slashed in ln:
                    errs.append(f"{rel}:{i}: invokes {dotted}")
    return errs


@control("C13c")
def c13c(ctx):
    ctx.green("C13 c no shipped gate file invokes/imports the advisory lint", static_lint_invocations(ctx.real))
    r = ctx.tmp / "c13c"
    (r / "scripts").mkdir(parents=True)
    t = (ctx.real / "scripts" / "evidence_gate.sh").read_text(encoding="utf-8")
    put(r / "scripts" / "evidence_gate.sh", t + f'"${{PY[@]}}" -E -s -S -m {_LINT_MOD}\n')
    ctx.red("C13 c mutant: evidence_gate.sh copy with an added lint line",
            static_lint_invocations(r, ("scripts/evidence_gate.sh",)), "scripts/evidence_gate.sh:")


# ---------------------------------------------------------------- dev-only: scrub + ancestry
@control("C32", dev_only=True)
def c32(ctx):
    try:
        sc = scrub_mod.load(ctx.real)
        ctx.green("C32 clean: the real snapshot script parses; FORBIDDEN covers every substitution", [])
    except scrub_mod.ScrubError as e:
        ctx.green("C32 clean: the real snapshot script parses", [str(e)])
        return
    r = ctx.clone("c32a")
    h = write.head(r)
    s3 = finding(ctx.reg, "nuitka_basics", "AssertsTest", "js", h)
    for i, w in enumerate(sc.witnesses()):
        ctx.refused(f"C32 a FORBIDDEN alternative #{i + 1} as detail.note (writer)", r,
                    [refinalize(s3, detail=dict(s3["detail"], note="see " + w))], "carries a scrub term")
    ctx.hand_append(r, refinalize(s3, detail=dict(s3["detail"], note="see " + sc.witnesses()[0])))
    ctx.red("C32 a the same row hand-appended (dev validator)", ctx.validate(r, "dev"), "carries a scrub term")
    text = (ctx.real / core.SNAPSHOT_SCRIPT).read_text(encoding="utf-8")
    probe = "zz_internal_" + "only"
    try:
        scrub_mod.parse_text(text.replace("    -e 's#", f"    -e 's#{probe}#x#g' \\\n    -e 's#", 1))
        msg = ""
    except scrub_mod.ScrubError as e:
        msg = str(e)
    ctx.red("C32 b an extra substitution FORBIDDEN does not match", msg,
            f"scrub rewrites a term FORBIDDEN does not reject: {probe}")
    r = ctx.clone("c32c")
    (r / core.SNAPSHOT_SCRIPT).unlink()
    ctx.red("C32 c dev validation without the snapshot script", ctx.validate(r, "dev"), "scrub authority missing")
    fl = next(ln for ln in text.split("\n") if ln.startswith("FORBIDDEN="))
    for name, t in (("two FORBIDDEN= lines", text.replace(fl, fl + "\n" + fl, 1)),
                    ("no FORBIDDEN= line", text.replace(fl, "", 1))):
        try:
            scrub_mod.parse_text(t)
            msg = ""
        except scrub_mod.ScrubError as e:
            msg = str(e)
        ctx.red(f"C32 d {name}", msg, "format drift")
    r = ctx.clone("c32e")
    p = r / "tools" / "evidence" / "render.py"
    put(p, p.read_text(encoding="utf-8") + f"# {sc.witnesses()[-1]}\n")
    ctx.commit(r, "witness in a comment")
    ctx.red("C32 e a scrub witness in a comment of tools/evidence/render.py", ctx.validate(r, "dev"),
            "scrub: tools/evidence/render.py")
    # SPOT: r2's FORBIDDEN (the r3 set minus its two newest alternatives) is RED on the real script,
    # and the uncovered left sides are exactly the ones those two alternatives cover (re-derives F9).
    alts = sc.alternatives()
    r2 = scrub_mod.Scrub("|".join(alts[:-2]), sc.lhs)
    removed = [scrub_mod.Scrub(a, []) for a in alts[-2:]]
    unc = r2.uncovered()
    exact = bool(unc) and all(any(x.search(u) for x in removed) for u in unc) and \
        all(any(x.search(u) for u in unc) for x in removed)
    ctx.red("C32 SPOT r2 FORBIDDEN re-derives F9 (uncovered == exactly the two r3 left sides)",
            [f"{len(unc)} uncovered left sides, all and only the two r3 terms"] if exact else [],
            "all and only the two r3 terms")


@control("C33", dev_only=True)
def c33(ctx):
    def branch_emit(name):
        r = ctx.clone(name)
        ctx.git(r, "checkout", "-q", "-b", "feat")
        put(r / "README.md", "# feat\n")
        b = ctx.commit(r, "feat work")
        put(r / core.EVIDENCE, core.line_of(lean_summary(b)))
        ctx.rerender(r)
        ctx.commit(r, "evidence at feat HEAD")
        ctx.git(r, "checkout", "-q", "main")
        put(r / "docs" / "other.md", "main moved\n")
        ctx.commit(r, "main moves")
        return r
    r = branch_emit("c33a")
    ctx.git(r, "merge", "-q", "--squash", "feat")
    ctx.commit(r, "squash feat")
    ctx.red("C33 a squash-merge of an evidence-carrying branch", ctx.validate(r, "dev"), "is not an ancestor of HEAD")
    r = branch_emit("c33b")
    ctx.git(r, "checkout", "-q", "feat")
    ctx.git(r, "rebase", "-q", "main")
    ctx.git(r, "checkout", "-q", "main")
    ctx.git(r, "merge", "-q", "--ff-only", "feat")
    ctx.red("C33 b rebase + fast-forward", ctx.validate(r, "dev"), "is not an ancestor of HEAD")
    r = branch_emit("c33c")
    ctx.git(r, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    ctx.green("C33 paired: --no-ff merge", ctx.validate(r, "dev"))


# ---------------------------------------------------------------- C34 byte hygiene
#: Two rules keep each identity-set path byte-exact: the general one, and the one that names the path. Either is enough.
_GENERAL = "* -text"
_PINS = ("assurance/** -text", "tools/evidence/** -text", "scripts/evidence_gate.sh -text", "tests/assurance/** -text")


@control("C34")
def c34(ctx):
    def without(*rules):
        r = ctx.clone("c34a")
        ga = r / ".gitattributes"
        lines = ga.read_text(encoding="utf-8").split("\n")
        for rule in rules:
            if rule not in lines:
                raise Failed(f"fixture: .gitattributes has no line `{rule}` to drop")
        put(ga, "\n".join(ln for ln in lines if ln not in rules) + "\n")
        ctx.commit(r, f"drop {rules}")
        return ctx.validate(r)
    for pin in _PINS:
        ctx.red(f"C34 a .gitattributes without `{_GENERAL}` and `{pin}`", without(_GENERAL, pin), "text attribute is")
    ctx.green(f"C34 a without `{_GENERAL}`: the rule of each path holds", without(_GENERAL))
    ctx.green(f"C34 a without the rules of the paths: `{_GENERAL}` holds", without(*_PINS))
    for rel in ("tools/evidence/core.py", "scripts/evidence_gate.sh"):
        r = ctx.clone("c34b")
        p = r / rel
        b = p.read_bytes()
        put(p, b.replace(b"\n", b"\r\n", 1))
        ctx.commit(r, f"CRLF in {rel}")
        ctx.red(f"C34 b {rel} committed with one CRLF line", ctx.validate(r), f"byte hygiene: {rel}: CR byte")
    ctx.green("C34 clean: the plan-1.3 attributes + LF bytes", ctx.validate(ctx.clone("c34c")))


# ---------------------------------------------------------------- driver
def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    keep = "--keep" in argv
    argv = [a for a in argv if a != "--keep"]
    if len(argv) < 2 or argv[0] != "--profile" or argv[1] not in ("dev", "public"):
        print("usage: python -m tools.evidence.selftest --profile dev|public [--only NAME...] [--keep]",
              file=sys.stderr)
        return 2
    profile = argv[1]
    only = set(argv[3:]) if len(argv) > 2 and argv[2] == "--only" else None
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    real = Path.cwd()
    saved_env = dict(os.environ)
    try:
        ctx = Ctx(real, profile, keep)
    except Exception as e:                   # a broken fixture is a failure, never a pass
        os.environ.clear()
        os.environ.update(saved_env)
        print(f"evidence-selftest: FAILED (fixture setup crashed: {type(e).__name__}: {e})", file=sys.stderr)
        return 1
    try:
        for name, dev_only, fn in CONTROLS:
            if dev_only and profile != "dev":
                continue
            if only is not None and name not in only:
                continue
            print(f"[{name}]")
            try:
                fn(ctx)
            except Exception as e:           # a control that crashes is a failure, never a pass
                ctx._record(f"{name} (crashed)", False, f"clean tree red: {type(e).__name__}: {e}")
    finally:
        ctx.cleanup()
        os.environ.clear()
        os.environ.update(saved_env)
    # the v2 controls and SPOTs (spec 19-11-26 validation.md) through the one factory and control runner
    from tools.evidence import v2 as _v2
    if (only is None or "V2" in only) and _v2.cutover(real):     # a pre-cutover tree has no v2 registries
        from tools.evidence import selftest_v2
        print("[V2]")
        try:
            v2res, _ = selftest_v2.run(real, keep=keep)
        except Exception as e:                # a crashed v2 run is a failure, never a pass
            v2res = [("V2 (crashed)", False, f"{type(e).__name__}: {e}")]
        finally:
            os.environ.clear()
            os.environ.update(saved_env)
        if not v2res:                         # an empty v2 result list proves nothing (T18)
            v2res = [("V2 (empty)", False, "the v2 control run returned no result")]
        for cid, ok, txt in v2res:
            ctx.results.append((f"V2 {cid}", ok, txt if not ok else ("RED" + txt[3:] if txt.startswith("RED")
                                                                    else "GREEN")))
    n_red = sum(1 for _, ok, t in ctx.results if ok and t.startswith("RED"))
    n_green = sum(1 for _, ok, t in ctx.results if ok and t == "GREEN")
    bad = [r for r in ctx.results if not r[1]]
    if bad:
        print(f"evidence-selftest: FAILED ({len(bad)} of {len(ctx.results)}; profile {profile})", file=sys.stderr)
        for name, _, text in bad:
            print(f"  {name}: {text}", file=sys.stderr)
        return 1
    print(f"evidence-selftest: OK ({n_red} mutants RED as required, {n_green} clean cases GREEN; profile {profile})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
