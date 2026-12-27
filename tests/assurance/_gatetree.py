"""Temporary copies of the gate tree for the runtime drills (validation C12, C13 b, C20, C30).

A gate tree is a git repository on branch ``main`` holding copies of the REAL shipped
``scripts/evidence_gate.sh``, ``scripts/pip_suite_gate.sh``, ``.githooks/pre-push``,
``tools/evidence/``, ``assurance/`` and the E3 fixture corpus, plus a synthetic scrub authority
(the real snapshot script is dev-only and stripped from the mirror). Every git call runs under
``core.isolated_git_env``; PATH is prefixed with shims for ``py`` (forwards to this interpreter)
and ``cargo`` (``fmt``/``clippy`` succeed silently, anything else exits 7), so the drills never
build or run a compiler.
"""
from __future__ import annotations

import concurrent.futures
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from tools.evidence import core, render, selftest, write
from tools.evidence.factory import put

REAL = Path(__file__).resolve().parents[2]
PY = Path(sys.executable).as_posix()
TIMEOUT = 900
WORKERS = 4
OK_LINE = "evidence-validate: OK"
RED_LINE = "evidence-validate: RED"


def _shims(d):
    d.mkdir(parents=True, exist_ok=True)
    put(d / "py", f'#!/usr/bin/env bash\ncase "${{1:-}}" in -3*) shift ;; esac\nexec "{PY}" "$@"\n')
    put(d / "cargo", '#!/usr/bin/env bash\ncase "${1:-}" in fmt|clippy) exit 0 ;; esac\n'
                             'echo "cargo shim: $* (not run by the drill)"; exit 7\n')
    for f in d.iterdir():
        f.chmod(f.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def env_for(tmp, *, isolate=True):
    base = core.isolated_git_env(Path(tmp) / "_git") if isolate else core.clean_git_env()
    shim = Path(tmp) / "_shims"
    _shims(shim)
    base["PATH"] = str(shim) + os.pathsep + base.get("PATH", "")
    base.pop("PIP_GATE_DEFER", None)
    base["PYTHONIOENCODING"] = "utf-8"
    return base


def git(root, env, *args):
    return core.git(root, *args, env=env)


def rerender(root):
    records, reg = render.load(root)
    put(root / core.REPORT, render.report(records, reg).encode())


def make(tmp, env, name="tree"):
    t = Path(tmp) / name
    t.mkdir(parents=True)
    ign = shutil.ignore_patterns("__pycache__", "*.pyc", ".evidence.lock")
    (t / "scripts").mkdir()
    for rel in ("scripts/evidence_gate.sh", "scripts/pip_suite_gate.sh",
                # the gate-RECEIPT runner the drivers enter first (#498/#482 r7 B-2): the library + its verifier and
                # the registry/resolver the verifier derives the expected (gate, site) set from
                "scripts/gate_lib.sh", "scripts/gate_receipts.py", "scripts/gate_registry.py",
                "scripts/gate_fault_injection.py",
                # the DECLARED gate set the receipt verifier checks against (af029963 manifest root fix):
                # without it the verifier fails closed ("nothing to verify against") in every drill tree
                "scripts/gate_manifest.json"):
        shutil.copy2(REAL / rel, t / rel)
    for opt in ("scripts/mirror_gate.sh",):
        if (REAL / opt).exists():
            shutil.copy2(REAL / opt, t / opt)
    (t / ".githooks").mkdir()
    shutil.copy2(REAL / ".githooks/pre-push", t / ".githooks/pre-push")
    shutil.copytree(REAL / "tools/evidence", t / "tools/evidence", ignore=ign)
    (t / "assurance").mkdir()
    for n in ("evidence.schema.json", "producers.json", "producers.schema.json", "README.md"):
        shutil.copy2(REAL / "assurance" / n, t / "assurance" / n)
    put(t / core.EVIDENCE, b"")
    shutil.copytree(REAL / "tests/assurance/fixtures", t / "tests/assurance/fixtures", ignore=ign)
    (t / "docs").mkdir()
    shutil.copy2(REAL / core.ORACLE_POLICY, t / core.ORACLE_POLICY)
    shutil.copy2(REAL / ".gitattributes", t / ".gitattributes")
    put(t / core.SNAPSHOT_SCRIPT, selftest.SYNTH_SNAPSHOT)
    put(t / "Cargo.toml", f'[workspace]\nmembers = []\n\n[workspace.package]\nversion = "{selftest.V}"\n')
    put(t / ".gitignore", "__pycache__/\n*.pyc\n")
    rerender(t)
    from tools.evidence import factory
    factory.init_repo(t, purpose="v1-pre-cutover", env=env, branch="main")
    git(t, env, "add", "-A")
    git(t, env, "commit", "-q", "-m", "gate tree")
    return t


def poison_c7d(t, env):
    """validation C7(d): commit a valid line, then commit it EDITED with a new line on top."""
    h = write.head(t)
    put(t / core.EVIDENCE, core.line_of(selftest.lean_summary(h)))
    rerender(t)
    git(t, env, "add", "-A")
    git(t, env, "commit", "-q", "-m", "evidence")
    h2 = write.head(t)
    b = (t / core.EVIDENCE).read_bytes().replace(b'"n":7', b'"n":8', 1)
    put(t / core.EVIDENCE, b + core.line_of(selftest.lean_summary(h2)))
    git(t, env, "add", "-A")
    git(t, env, "commit", "-q", "-m", "rewrite history + append")


def run(cmd, cwd, env, stdin=subprocess.DEVNULL):
    p = subprocess.run(cmd, cwd=str(cwd), env=env, stdin=stdin, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=TIMEOUT)
    return p.returncode, p.stdout.decode("utf-8", "replace")


def run_all(jobs):
    """[(cmd, cwd, env)] -> [(rc, out)], at most WORKERS at a time."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        return list(ex.map(lambda j: run(*j), jobs))


def _find_bash():
    """Windows CreateProcess searches System32 BEFORE PATH, so a bare "bash" is WSL's; use the
    Git-for-Windows bash (next to git) there, and PATH's bash elsewhere."""
    if os.name != "nt":
        return shutil.which("bash") or "bash"
    cand = shutil.which("bash")
    if cand and "system32" not in cand.lower():
        return cand
    git_exe = shutil.which("git")
    if git_exe:
        top = Path(git_exe).resolve().parents[1]
        for c in (top / "bin" / "bash.exe", top / "usr" / "bin" / "bash.exe", top.parent / "bin" / "bash.exe"):
            if c.exists():
                return str(c)
    return "bash"


BASH = _find_bash()


def bash(*args):
    return [BASH, *[str(a) for a in args]]


def before(out, needle, marker):
    """``needle`` occurs, and before the first ``marker`` (or there is no marker)."""
    i = out.find(needle)
    j = out.find(marker)
    return i >= 0 and (j < 0 or i < j)


def patch(path, old, new):
    text = Path(path).read_text(encoding="utf-8")
    assert text.count(old) == 1, f"mutation anchor not unique in {path}: {old!r}"
    put(Path(path), text.replace(old, new))
