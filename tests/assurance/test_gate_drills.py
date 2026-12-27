"""Runtime drills of the SHIPPED gate scripts (validation C12 a/b/d, C13 b + the R4-S2 env
control, C20 b/c, C30). Behaviour is observed, not grepped, so a wrapper that never calls the
validator, swallows its status, or reorders it after a venv/fmt step cannot pass.

Each drill builds a temporary gate tree (``_gatetree.make``) holding copies of the real scripts,
hook, ``tools/evidence/`` and ``assurance/``; mutants are applied to COPIES, never to the repo.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tools.evidence import core, selftest, validate, write

from . import _gatetree as G

PYW = [G.PY, "-X", "utf8"]          # the interpreter as TWO trailing words (the `py -3.14` form)
POISON = "not a byte-prefix"


@pytest.fixture(scope="module")
def trees(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("gate")
    env = G.env_for(tmp)
    clean = G.make(tmp, env, "clean")
    poisoned = G.make(tmp, env, "poisoned")
    G.poison_c7d(poisoned, env)
    return {"tmp": tmp, "env": env, "clean": clean, "poisoned": poisoned}


# ---------------------------------------------------------------- C12 (a): evidence_gate.sh itself
def test_c12a_evidence_gate_runtime(trees):
    env, clean, bad = trees["env"], trees["clean"], trees["poisoned"]
    jobs = [(G.bash(bad / "scripts/evidence_gate.sh", "public", bad, *PYW), bad, env),
            (G.bash(bad / "scripts/evidence_gate.sh", "dev", bad, *PYW), bad, env),
            (G.bash(bad / "scripts/evidence_gate.sh", "public", bad, " ".join(PYW)), bad, env),   # mutant
            (G.bash(clean / "scripts/evidence_gate.sh", "public", clean, *PYW), clean, env),
            (G.bash(clean / "scripts/evidence_gate.sh", "dev", clean, *PYW), clean, env),
            (G.bash(clean / "scripts/evidence_gate.sh", "nope", clean, *PYW), clean, env),
            (G.bash(clean / "scripts/evidence_gate.sh", "public"), clean, env)]
    (rp, op), (rd, od), (rq, oq), (cp, ocp), (cd, ocd), (ru, _ou), (rm, _om) = G.run_all(jobs)
    for rc, out, prof in ((rp, op, "public"), (rd, od, "dev")):
        assert rc != 0 and G.RED_LINE in out and POISON in out, f"C12a {prof} poisoned: {out[-800:]}"
    # mutant (crash-by-design): "$ORACLE" quoted as ONE word is not a command -- it fails CLOSED with
    # bash's 127 "not found", never the validator's line (r1 S-6: the specific failure, not any failure)
    assert rq == 127 and ("command not found" in oq or "No such file or directory" in oq) \
        and G.RED_LINE not in oq and G.OK_LINE not in oq, f"C12a quoted mutant: rc={rq} {oq[-500:]}"
    for rc, out, prof in ((cp, ocp, "public"), (cd, ocd, "dev")):
        assert rc == 0 and G.OK_LINE in out and "evidence-gate: GREEN" in out, f"C12a {prof} clean: {out[-1500:]}"
    assert ru == 2 and rm == 2, "an unknown profile / missing interpreter is usage (exit 2), never 0"


# ---------------------------------------------------------------- C12 (b): pip_suite_gate.sh
@pytest.mark.parametrize("extra", [{}, {"PIP_GATE_FAST": "1"}, {"PIP_GATE_PYTEST_PATHS": "x"},
                                   {"PIP_GATE_PYTEST_ARGS": "-k y"}, {"PIP_GATE_WITH_DEPS": "1"}])
def test_c12b_pip_gate_runs_the_evidence_gate_first_under_every_env(trees, extra):
    bad = trees["poisoned"]
    env = dict(trees["env"], PIP_GATE_PYTHON=G.PY, **extra)
    rc, out = G.run(G.bash(bad / "scripts/pip_suite_gate.sh"), bad, env)
    assert rc != 0, out[-800:]
    assert G.before(out, POISON, "-------------------- pip-gate:"), f"{extra}: validator line not first: {out[-800:]}"


def test_c12b_pip_gate_clean_prints_ok_before_any_banner(trees):
    clean = trees["clean"]
    env = dict(trees["env"], PIP_GATE_PYTHON=G.PY)
    rc, out = G.run(G.bash(clean / "scripts/pip_suite_gate.sh"), clean, env)
    assert G.before(out, G.OK_LINE, "-------------------- pip-gate:"), out[-1500:]
    assert "cargo shim" in out, "the clean run proceeds past the gate to the build step"


# ---------------------------------------------------------------- C12 (d): pre-push
def test_c12d_pre_push_runs_the_evidence_gate_first(trees):
    env = trees["env"]
    jobs = [(G.bash(t / ".githooks/pre-push", "origin", "https://example.invalid/x"), t, env)
            for t in (trees["poisoned"], trees["clean"])]
    (rb, ob), (rc, oc) = G.run_all(jobs)
    assert rb != 0 and G.before(ob, POISON, "pre-push: cargo fmt") and "BLOCKED" in ob, ob[-800:]
    assert rc == 0 and G.before(oc, G.OK_LINE, "pre-push: cargo fmt"), oc[-1500:]


# ---------------------------------------------------------------- C13 (b): the gate input set is closed
def _kg_tree(tmp, env, name):
    t = G.make(tmp, env, name)
    mention = '"path": "assurance/evidence.jsonl"'
    files = {"tools/compiler_kg/nodes.json": f'[{{{mention}}}]\n', "tools/compiler_kg/edges.json": f'[{{{mention}}}]\n',
             "specs/zz/review/r9.md": "the record lives in assurance/evidence.jsonl\n",
             "kg_consult/KG_CONSULT_999.md": "neighbour: assurance/evidence.jsonl\n",
             "traces/t.json": '{"touched": "assurance/evidence.jsonl"}\n',
             "docs/evidence.md": "See assurance/evidence.jsonl (shipped doc).\n",
             "specs/zz/x.md": "a stray citation ev:deadbeefdead\n"}
    for rel, text in files.items():
        (t / rel).parent.mkdir(parents=True, exist_ok=True)
        (t / rel).write_text(text, encoding="utf-8", newline="\n")
    G.git(t, env, "add", "-A")
    G.git(t, env, "commit", "-q", "-m", "KG, specs, reviews, traces and docs that name the record")
    (t / "tools/compiler_kg/nodes.json").write_text(f'[{{{mention}, "rebuilt": 1}}]\n', newline="\n")   # Phase 4 shape
    return t


def test_c13b_kg_specs_reviews_traces_cannot_change_a_verdict(trees):
    tmp, env = trees["tmp"], trees["env"]
    t = _kg_tree(tmp, env, "kg")
    m1 = _kg_tree(tmp, env, "kg_m1")
    G.patch(m1 / "tools/evidence/validate.py", "    errs += byte_hygiene_errors(root, env=env)\n",
            "    errs += byte_hygiene_errors(root, env=env)\n"
            "    from tools.evidence import lint as _lint  # MUTANT m1: the lint re-gated\n"
            "    errs += [f'lint hit {p}' for p, _, _ in _lint.scan_all(root)]\n")
    m2 = _kg_tree(tmp, env, "kg_m2")
    G.patch(m2 / "tools/evidence/validate.py", "    errs += byte_hygiene_errors(root, env=env)\n",
            "    errs += byte_hygiene_errors(root, env=env)\n"
            "    for _f in core.git_text(root, 'ls-files').split('\\n'):  # MUTANT m2: citations widened\n"
            "        if _f and Path(root, _f).is_file():\n"
            "            errs += render.citation_errors(Path(root, _f).read_text('utf-8', 'replace'), "
            "[r['record_id'] for r in records], _f)\n")
    jobs = [(G.bash(t / "scripts/evidence_gate.sh", p, t, *PYW), t, env) for p in ("dev", "public")]
    jobs += [(G.bash(m / "scripts/evidence_gate.sh", "public", m, *PYW), m, env) for m in (m1, m2)]
    (rd, od), (rp, op), (r1, o1), (r2, o2) = G.run_all(jobs)
    assert rd == 0 and G.OK_LINE in od, f"C13b dev: {od[-1500:]}"
    assert rp == 0 and G.OK_LINE in op, f"C13b public: {op[-1500:]}"
    assert r1 != 0 and "lint hit" in o1, f"C13b m1 (lint re-gated) must go RED: {o1[-800:]}"
    assert r2 != 0 and "ev:deadbeefdead" in o2, f"C13b m2 (citations widened) must go RED: {o2[-800:]}"


def test_r4s2_gate_verdict_does_not_depend_on_the_callers_git_config(trees):
    """R4-S2: a hostile global git config (no identity, signing on with no gpg, a failing
    pre-commit hook, a failing template hook, autocrlf) must not change the gate's verdict; with
    the isolation removed (mutant) the selftest's temp commits fail and the gate goes RED."""
    tmp = trees["tmp"]
    hostile = tmp / "hostile"
    hooks = hostile / "hooks"
    hooks.mkdir(parents=True)
    for h in ("pre-commit", "commit-msg"):
        (hooks / h).write_text("#!/bin/sh\necho hostile hook >&2\nexit 1\n", newline="\n")
        (hooks / h).chmod(0o755)
    cfg = hostile / "gitconfig"
    cfg.write_text("[user]\n\tuseConfigOnly = true\n[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = "
                   f"{(hostile / 'no-such-gpg').as_posix()}\n[core]\n\thooksPath = {hooks.as_posix()}\n"
                   f"\tautocrlf = true\n[init]\n\ttemplateDir = {hostile.as_posix()}\n", newline="\n")
    env = G.env_for(tmp / "h", isolate=False)
    for k in [k for k in env if k.startswith(("GIT_AUTHOR", "GIT_COMMITTER", "GIT_CONFIG"))]:
        env.pop(k)
    env.update({"GIT_CONFIG_GLOBAL": str(cfg), "EMAIL": "", "USER": "nobody", "USERNAME": "nobody"})
    good = G.make(tmp, trees["env"], "hostile_ok")
    mut = G.make(tmp, trees["env"], "hostile_mut")
    G.patch(mut / "tools/evidence/core.py", '    tmpdir = Path(tmpdir)\n',
            '    return clean_git_env(base)  # MUTANT: isolation removed\n    tmpdir = Path(tmpdir)\n')
    (rg, og), (rm, om) = G.run_all([(G.bash(t / "scripts/evidence_gate.sh", "public", t, *PYW), t, env)
                                    for t in (good, mut)])
    assert rg == 0 and "evidence-gate: GREEN" in og, f"R4-S2 hostile config changed the verdict: {og[-1500:]}"
    # the mutant's OWN failure (r1 S-6): the selftest's temp-repo commit fails under the caller's config
    assert rm != 0 and "evidence-selftest: FAILED (fixture setup crashed: GitError: git commit" in om, \
        f"R4-S2 mutant (no isolation) must go RED at the temp commit: {om[-800:]}"


# ---------------------------------------------------------------- C20 (b, c): shallow + fetch budget
def test_c20b_unknown_shallow_answer_is_red(trees, monkeypatch):
    tmp, env = trees["tmp"], trees["env"]
    dst = tmp / "shallow"
    core.git(tmp, "clone", "-q", "--depth", "1", trees["clean"].resolve().as_uri(), str(dst), env=env)
    core.git(dst, "remote", "remove", "origin", env=env)
    real_git = core.git

    def old_git(root, *args, **kw):          # git < 2.15: echoes the flag
        if list(args) == ["rev-parse", "--is-shallow-repository"]:
            class R:
                returncode, stdout, stderr = 0, b"--is-shallow-repository\n", b""
            return R()
        return real_git(root, *args, **kw)
    monkeypatch.setattr(core, "git", old_git)
    errs, _, _ = validate.run(dst, "public", env=env)
    assert errs and "cannot tell whether the repository is shallow" in errs[0], errs
    # mutant: any non-"true" answer treated as "not shallow" (and the shallow file ignored)
    monkeypatch.setattr(core, "shallow_state", lambda root, env=None: (False, "x"))
    errs, _, _ = validate.run(dst, "public", env=env)
    assert errs == [], "the mutant must pass the shallow clone -- proving the check is load-bearing"


FETCH_RX = re.compile(r"GIT_HTTP_LOW_SPEED_LIMIT=1000 GIT_HTTP_LOW_SPEED_TIME=30 timeout 60 bash -c "
                      r"'(?P<a>git [^|']*fetch[^|']*) \|\| \{ sleep 3; (?P<b>git [^|']*fetch[^|';]*); \}'")


def fetch_wrapped_errors(text, label):
    m = FETCH_RX.search(text)
    if not m or m.group("a") != m.group("b"):
        return [f"{label}: the fetch is not `timeout 60 bash -c '<fetch> || {{ sleep 3; <fetch>; }}'`"]
    bare = [ln for ln in text.split("\n") if "fetch" in ln and "git" in ln and "bash -c" not in ln
            and not ln.lstrip().startswith("#") and "echo" not in ln]
    return [f"{label}: an unwrapped fetch: {ln.strip()}" for ln in bare]


def test_c20c_every_fetch_is_bounded_with_one_retry_inside_60s():
    for rel in ("scripts/evidence_gate.sh", "scripts/mirror_gate.sh"):
        p = G.REAL / rel
        if not p.exists():
            assert rel == "scripts/mirror_gate.sh", rel      # dev-only, stripped from the mirror
            continue
        assert fetch_wrapped_errors(p.read_text(encoding="utf-8"), rel) == []
    text = (G.REAL / "scripts/evidence_gate.sh").read_text(encoding="utf-8")
    m = FETCH_RX.search(text)
    unwrapped = text.replace(m.group(0), m.group("a"))
    assert fetch_wrapped_errors(unwrapped, "mutant"), "mutant (no wrapper) must be RED"
    budget120 = text.replace(m.group(0), f"timeout 60 {m.group('a')} || timeout 60 {m.group('a')}")
    assert fetch_wrapped_errors(budget120, "mutant"), "mutant (120 s budget) must be RED"


# ---------------------------------------------------------------- C30: the guard
def _guard(tree, *cmd):
    return G.run([G.PY, "-E", "-s", "-S", "-m", "tools.evidence.guard", "--tree", str(tree), "--", *cmd],
                 G.REAL, None)


def test_c30abc_guard(tmp_path):
    t = tmp_path / "g"
    (t / "assurance").mkdir(parents=True)
    (t / core.EVIDENCE).write_bytes(b"")
    rc, out = _guard(t, G.PY, "-c", f"open({str(t / core.EVIDENCE)!r}, 'ab').write(b'x')")
    assert rc == 1 and "assurance/ modified by the guarded command" in out
    rc, out = _guard(t, G.PY, "-c", f"open({str(t / 'assurance' / 'x')!r}, 'w').write('x')")
    assert rc == 1 and "assurance/ modified by the guarded command" in out
    rc, out = _guard(t, G.PY, "-c", "import sys; sys.exit(3)")
    assert rc == 3 and "modified" not in out


def test_c30d_gate_red_when_selftest_writes_the_real_record(trees):
    t = G.make(trees["tmp"], trees["env"], "c30d")
    G.patch(t / "tools/evidence/selftest.py", "    real = Path.cwd()\n",
            "    real = Path.cwd()\n    open(real / core.EVIDENCE, 'ab').write(b'x')  # MUTANT: the r2 cwd bug\n")
    rc, out = G.run(G.bash(t / "scripts/evidence_gate.sh", "public", t, *PYW), t, trees["env"])
    assert rc != 0 and "assurance/ modified by the guarded command" in out, out[-800:]


PIP_GUARD_RX = re.compile(r'"\$VPY" -E -s -S -m tools\.evidence\.guard --tree "\$ROOT" -- \\\n\s*"\$VPY" -X utf8 -m pytest ')


def test_c30e_pip_gate_pytest_runs_through_the_guard():
    text = (G.REAL / "scripts/pip_suite_gate.sh").read_text(encoding="utf-8")
    assert PIP_GUARD_RX.search(text), "pip_suite_gate.sh's pytest invocation must be the guard's argument"
    mutant = PIP_GUARD_RX.sub('"$VPY" -X utf8 -m pytest ', text)
    assert not PIP_GUARD_RX.search(mutant), "mutant (guard removed) must be RED"


def test_c30_paired_legit_uncommitted_append_passes_pre_push_and_head_guard_mutant_fails(trees):
    tmp, env = trees["tmp"], trees["env"]
    trees_ = []
    for name in ("c30p", "c30p_mut"):
        t = G.make(tmp, env, name)
        (t / core.EVIDENCE).write_bytes(core.line_of(selftest.lean_summary(write.head(t))))
        G.rerender(t)
        trees_.append(t)
    G.patch(trees_[1] / "tools/evidence/guard.py", "    before = digest(tree)\n",
            "    before = _head_digest(tree)  # MUTANT: compares with HEAD\n")
    G.patch(trees_[1] / "tools/evidence/guard.py", "def main(argv=None):\n",
            "def _head_digest(tree):\n"
            "    import tempfile, tarfile, io\n"
            "    d = tempfile.mkdtemp()\n"
            "    raw = subprocess.run(['git', 'archive', 'HEAD', 'assurance'], cwd=tree, capture_output=True).stdout\n"
            "    tarfile.open(fileobj=io.BytesIO(raw)).extractall(d)\n"
            "    return digest(d)\n\n\ndef main(argv=None):\n")
    (ro, oo), (rm, om) = G.run_all([(G.bash(t / ".githooks/pre-push", "origin", "x"), t, env) for t in trees_])
    assert ro == 0 and G.OK_LINE in oo, f"C30 paired clean (uncommitted legit append): {oo[-1500:]}"
    assert rm != 0 and "assurance/ modified by the guarded command" in om, f"C30 HEAD-guard mutant: {om[-800:]}"


# ---------------------------------------------------------------- opus r8 (PLAN Addendum 9): the run context never leaks
def _receipts_mod():
    sys.path.insert(0, str(G.REAL / "scripts"))
    import gate_receipts  # noqa: E402
    import gate_registry  # noqa: E402
    return gate_receipts, gate_registry


def test_r9_skeleton_driver_under_a_fake_outer_run_never_leaks(trees, tmp_path, monkeypatch):
    """opus r8 B-1, the reviewer's reproducer: the skeleton pip_suite_gate.sh (this very test's shape, run by the
    REAL pip gate's pytest) executed while the process environment carries an OUTER run -- the legacy variables AND
    a handoff token minted for release.sh. Through THE env helper (core.isolated_git_env) the skeleton starts its own
    run: the outer dir stays EMPTY and the outer handoff is untouched. Twin: the handoff passed RAW (bypassing the
    helper) is REFUSED -- it was minted for another driver -- and still nothing leaks; a raw legacy variable is
    refused as ambient."""
    rcp, _gr = _receipts_mod()
    clean = trees["clean"]
    outer = tmp_path / "outer"
    outer.mkdir()
    tok = rcp.mint(outer, "outer.123", str(G.REAL), "release.sh", "release.sh")
    for k, v in {"GATE_RUN_NONCE": "outer.123", "GATE_RECEIPT_DIR": str(outer), "GATE_RUN_DRIVER": "release.sh",
                 "GATE_RUN_ROOT": str(G.REAL), rcp.HANDOFF_VAR: str(tok), "_GATE_NONCE": "", "_GATE_DIR": str(outer)}.items():
        monkeypatch.setenv(k, v)
    env = dict(G.env_for(tmp_path / "fake-outer"), PIP_GATE_PYTHON=G.PY)
    assert not [k for k in env if k.startswith(("GATE_", "_GATE_"))], "the helper is the scrub authority (both prefixes)"
    rc, out = G.run(G.bash(clean / "scripts/pip_suite_gate.sh"), clean, env)
    assert G.before(out, G.OK_LINE, "-------------------- pip-gate:"), out[-1500:]     # ran, in its OWN run
    assert list(outer.glob("*.receipt")) == [] and tok.exists(), sorted(p.name for p in outer.iterdir())
    raw = dict(env, **{rcp.HANDOFF_VAR: str(tok)})
    rc, out = G.run(G.bash(clean / "scripts/pip_suite_gate.sh"), clean, raw)
    assert rc == 2 and "minted for driver 'release.sh', not for 'pip_suite_gate.sh'" in out, out[-800:]
    assert list(outer.glob("*.receipt")) == [] and not tok.exists()                    # consumed once, never reusable
    rc, out = G.run(G.bash(clean / "scripts/pip_suite_gate.sh"), clean, dict(env, GATE_RUN_NONCE="outer.123"))
    assert rc == 2 and "never ambient" in out and G.OK_LINE not in out, out[-800:]
    assert list(outer.glob("*.receipt")) == []


def test_r9_release_drills_reports_a_surviving_mutant(tmp_path):
    """opus r8 S-2: release_drills.py's `mutant survived` arm is exercised by a run, not only by a text marker. A COPY
    of the drill with ONE expectation neutered (its C13c mutant no longer mutates) must exit 1 naming the survivor;
    the twin with `caught()` flipped to always-pass exits 0 -- exactly the vacuity this test would catch on the real
    file. Tree-kind aware: the drill is dev-only (stripped from the public mirror)."""
    _rcp, gr = _receipts_mod()
    src = G.REAL / "scripts" / "release_drills.py"
    if not src.is_file():
        assert gr.stripped(G.REAL, "scripts/release_drills.py"), "release_drills.py is absent but not stripped"
        return
    text = src.read_text(encoding="utf-8")
    anchors = ("ROOT = Path(__file__).resolve().parents[1]\n",
               "        drill_static(D)\n        D.build()\n        drill_c29(D)\n        drill_c27(D)\n        drill_release(D)\n",
               '    mut = rel.replace("\\ngate evidence-gate bash scripts/evidence_gate.sh dev",\n',
               "        if clean_ok:\n            self.record(name, False,", "        elif not signature:\n")
    for a in anchors:
        assert text.count(a) == 1, a
    static_only = (text.replace(anchors[0], f"ROOT = Path({str(G.REAL)!r})\n")
                   .replace(anchors[1], "        drill_static(D)\n"))
    neutered = static_only.replace(anchors[2], '    mut = rel.replace("\\nNEVER-MATCHES",\n')
    copy = tmp_path / "release_drills_copy.py"
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(G.REAL)}
    copy.write_text(neutered, encoding="utf-8", newline="\n")
    r = subprocess.run([sys.executable, str(copy)], cwd=str(G.REAL), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    assert r.returncode == 1 and "mutant survived: C13 c mutant" in r.stdout + r.stderr, r.stdout[-800:] + r.stderr[-800:]
    vacuous = neutered.replace(anchors[3], "        if False:\n            self.record(name, False,").replace(anchors[4], "        elif False:\n")
    copy.write_text(vacuous, encoding="utf-8", newline="\n")
    r = subprocess.run([sys.executable, str(copy)], cwd=str(G.REAL), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    assert r.returncode == 0 and "release-drills: OK" in r.stdout, r.stdout[-800:] + r.stderr[-800:]
    # the real drill's static half is GREEN (the neutered copy differs from it in exactly the planted way)
    copy.write_text(static_only, encoding="utf-8", newline="\n")
    r = subprocess.run([sys.executable, str(copy)], cwd=str(G.REAL), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    assert r.returncode == 0, r.stdout[-800:] + r.stderr[-800:]
