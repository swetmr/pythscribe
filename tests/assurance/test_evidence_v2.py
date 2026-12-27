"""The v2 evidence-schema gate tests (spec 19-11-26-lib-evidence-schema validation.md).

Each test drives the SHIPPED path: the one writer, the validator and the control runner, through the one
repository factory (``tools.evidence.factory``), in a subprocess so a control's monkeypatched mutant never
leaks into another test. The controls themselves live in ``tools.evidence.selftest_v2`` (the evidence gate
runs them on every profile); these tests group them by the obligation the evidence-gate row names.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _dev_tree import dev_history, dev_only, present

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable


def _controls(*ids, timeout=900):
    r = subprocess.run([PY, "-E", "-s", "-S", "-m", "tools.evidence.selftest_v2", "--only", *ids], cwd=ROOT,
                       capture_output=True, text=True, timeout=timeout)
    out = r.stdout + r.stderr
    assert r.returncode == 0, out[-4000:]
    m = re.search(r"OK \((\d+) of (\d+) controls", out)
    assert m and m.group(1) == m.group(2) and int(m.group(2)) > 0, out[-2000:]
    return out


def test_v2_controls_each_red_for_its_reason():
    out = _controls(*[ln.split('"')[1] for ln in (ROOT / "tools/evidence/selftest_v2.py").read_text().splitlines()
                      if ln.startswith('@control("')], timeout=1800)
    assert "FAILED" not in out


@dev_only("plans/evschema_census.py", "scripts/make-public-snapshot.sh")
def test_migration_rederived_equals_census():
    """G2: the validator's migration report equals the census's independent re-derivation (it reads git)."""
    v = subprocess.run([PY, "-m", "tools.evidence.validate", "--profile", "dev"], cwd=ROOT, capture_output=True,
                       text=True, timeout=900)
    assert v.returncode == 0, v.stderr[-2000:]
    rep = re.search(r"migration report: kind DIFFERENTIAL_TEST (\d+) UNKNOWN (\d+); RED (\d+) advisory (\d+) "
                    r"info (\d+); reproducer (\d+)", v.stdout)
    assert rep, v.stdout
    c = subprocess.run([PY, "plans/evschema_census.py"], cwd=ROOT, capture_output=True, text=True, timeout=900)
    assert c.returncode == 0, c.stderr
    kind = json.loads(re.search(r"^kind\s+(\{.*\})$", c.stdout, re.M).group(1).replace("'", '"'))
    est = json.loads(re.search(r"^establishing\s+(\{.*\})$", c.stdout, re.M).group(1).replace("'", '"'))
    sev = json.loads(re.search(r"^severity\s+(\{.*\})$", c.stdout, re.M).group(1).replace("'", '"'))
    red = sum(v for k, v in sev.items() if k.startswith("RED"))
    info = sum(v for k, v in sev.items() if k.startswith("info"))
    got = tuple(int(x) for x in rep.groups())
    assert got == (kind.get("DIFFERENTIAL_TEST", 0), kind.get("UNKNOWN", 0), red, 0, info, est.get("reproducer", 0))
    assert got == (782, 0, 779, 0, 3, 766)


def _shipped_copy(tmp):
    """The files a public reader has: the shipped tree (no .git, no plans/specs/kg_consult)."""
    for rel in ("assurance", "tools/evidence", "tests/assurance/fixtures"):
        shutil.copytree(ROOT / rel, tmp / rel, ignore=shutil.ignore_patterns("__pycache__"))
    for rel in ("docs/python-oracle-policy.md", "scripts/evidence_gate.sh", "TRUST.md", ".gitattributes", "Cargo.toml"):
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, tmp / rel)
    return tmp


def test_public_profile_rederives_without_git(tmp_path):
    """G8/V21a: the real migrated ledger re-derived from the shipped closure, offline, with no git call."""
    tree = _shipped_copy(tmp_path / "mirror")
    code = ("import sys; sys.path.insert(0, '.')\nfrom pathlib import Path\nfrom tools.evidence import factory, validate\n"
            "with factory.no_git():\n    rep, recs = validate.run_v2(Path('.'), 'public')\n"
            "print(rep.codes()); print(validate.migration_report(recs, None))\n")
    r = subprocess.run([PY, "-c", code], cwd=tree, capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]
    assert r.stdout.splitlines()[0] == "[]", r.stdout
    assert "kind DIFFERENTIAL_TEST 782 UNKNOWN 0; RED 779 advisory 0 info 3; reproducer 766" in r.stdout


def test_control_factory_is_the_only_temp_ledger(tmp_path):
    """T9: every v2 temporary tree comes from the one factory; a planted second factory is RED."""
    sys.path.insert(0, str(ROOT))
    from tools.evidence import factory
    srcs = factory.audit_roots(ROOT)
    assert {ROOT / p for p in present(("tools/evidence/selftest.py", "tests/assurance/_gatetree.py",
                                       "scripts/release_drills.py", "tools/evidence/selftest_v2.py"))} <= set(srcs)
    assert factory.audit_sources(srcs) == []
    planted = tmp_path / "planted.py"
    planted.write_text("import subprocess\nsubprocess.run(['git', " + "'in" + "it'])\n")
    assert factory.audit_sources([planted])


def test_control_runner_setup_kinds_and_reason_sets():
    out = _controls("V26", "V18e", "V10c", "V18b", "V13c", "V13d")
    assert "RED as declared" in out and "FAILED" not in out


def test_post_cutover_finding_public_on_mirror():
    out = _controls("G11", "V21g", "V21h", "V25g")
    assert "RED as declared" in out and "FAILED" not in out


def test_check_table_profiles_and_public_output():
    sys.path.insert(0, str(ROOT))
    from tools.evidence import v2, validate
    assert v2.check_table_errors(ROOT) == []
    assert v2.relation_errors(ROOT) == []
    line = validate.ok_line_v2([], "public")
    assert v2.public_line_errors(ROOT, line) == []
    assert v2.public_line_errors(ROOT, line.replace("successor, ", ""))      # T24/V28c's planted omission
    for code, row in v2.REASONS.items():                                     # T24: one row per reason
        assert row in v2.CHECKS, code
    out = _controls("V28a", "V28b", "V28c")
    assert "RED as declared" in out and "FAILED" not in out


def test_external_provenance_execution_header():
    out = _controls("G15", "G7", "V25i", "V25j", "V25k", "V7a", "V7b", "V7c", "V7f", "V17a", "V17b", "V17c", "V17d")
    assert "RED as declared" in out and "FAILED" not in out


def test_external_response_bound_to_its_request():
    out = _controls("G17", "V29a", "V29b", "V29c", "V29d", "V29e", "V29f", "V29g", "V29h", "V29i")
    assert "RED as declared" in out and "FAILED" not in out


def test_evidence_output_transaction_one_head():
    out = _controls("G5r", "V30a", "V30b", "V30c", "V30e", "V30h", "V30h2", "V30j", "V30k")
    assert "RED as declared" in out and "FAILED" not in out


@dev_history()
def test_render_vocabulary_closed():
    """G3 + R2: the v2 REPORT.md's Severity cells are in the closed vocabulary, no `GREEN` survives, and each of
    the 16 migrated summaries is RED exactly where the v1 REPORT.md said RED and `info: no finding within this
    scope` exactly where it said GREEN (the v1 rendering read from git at the migration commit)."""
    sys.path.insert(0, str(ROOT))
    from tools.evidence import render
    text = (ROOT / "assurance/REPORT.md").read_text(encoding="utf-8")
    assert "GREEN" not in text
    log = subprocess.run(["git", "log", "--format=%H", "-1", "--grep", "^evidence: v2 migration batch"], cwd=ROOT,
                         capture_output=True, text=True).stdout.strip()
    assert log, "the migration batch commit is not in history"
    v1 = subprocess.run(["git", "show", f"{log}:assurance/REPORT.md"], cwd=ROOT, capture_output=True,
                        text=True).stdout
    def rows(t, col):
        lines = [ln for ln in t.splitlines() if ln.startswith("| ")]
        head = [c.strip() for c in lines[0].strip("|").split("|")]
        i = head.index(col)
        out = {}
        for ln in lines[1:]:
            cells = [c.strip() for c in ln.strip("|").split("|")]
            m = re.search(r"ev:([0-9a-f]{16})", ln)
            if m and len(cells) == len(head):
                out[m.group(1)] = cells[i]
        return out
    old, new = rows(v1, "Status"), rows(text, "Severity")
    assert len(old) == 16 and set(old) <= set(new), (len(old), len(new))
    for rid, st in old.items():
        assert new[rid] in render.SEVERITY_VOCAB
        assert new[rid] == ("RED" if st == "RED" else "info: no finding within this scope"), (rid, st, new[rid])
    assert sum(1 for v in old.values() if v == "GREEN") == 3


def test_control_completeness_registry_independent():
    """T18 (round 2): completeness is judged against the pinned control registry (equal to the spec's control
    table), never against what the controls emitted; the runner fails a manufactured or literal reason set."""
    sys.path.insert(0, str(ROOT))
    from tools.evidence import factory
    reg = factory.load_registry(ROOT)
    assert factory.registry_errors(ROOT, reg) == []
    ids = {**reg["controls"], **reg["added"]}
    full = [(k, arm, True) for k in ids if k not in reg["exempt"] for arm in ("red", "green")]
    assert factory.completeness(full, reg) == []
    assert factory.completeness([a for a in full if a[0] != "V3a"], reg) == [
        "registered control V3a has no executed green/red arm"]
    assert factory.completeness([], reg) == ["no control executed (empty result list)"]
    q = factory.Runner(None, verbose=False)
    assert not q.check("X1", {"INV-1:x"}, {"INV-1:x"}, factory.Reported())           # manufactured fault
    assert not q.check("X2", {"INV-1:x"}, factory.Reported({"INV-1:x"}), set())     # literal twin
    assert not q.check("X3", {"INV-1:x"}, factory.Reported(), factory.Reported())   # empty report
    assert q.check("X4", {"INV-1:x"}, factory.Reported({"INV-1:x"}), factory.Reported())


def test_execution_manifest_names_every_execution():
    """T18 / B4: the pinned execution manifest equals the runner's executions (every CONTROLS entry, producers and
    positive-path SPOTs included) and covers the registry; omitting any one execution is named."""
    sys.path.insert(0, str(ROOT))
    from tools.evidence import factory, selftest_v2
    reg, man = factory.load_registry(ROOT), factory.load_manifest(ROOT)
    ids = [c[0] for c in selftest_v2.CONTROLS]
    assert factory.manifest_errors(man, reg, ids) == []
    assert {"G5p2", "P35", "G18", "G19", "T14", "G4", "Gc"} <= set(man["executions"])
    rec = [(e, a[0], a[1], True) for e in man["executions"] for a in man["executions"][e]]
    assert factory.execution_completeness(rec, man) == []
    for e in man["executions"]:
        assert factory.execution_completeness([x for x in rec if x[0] != e], man) == [
            f"required execution {e} recorded nothing"]


def test_windows_launcher_command_line(tmp_path):
    """B5: the one launcher authority writes a batch launcher for Windows; the command line CPython builds for it
    parses back to the argv, and CreateProcess's rule starts it as a batch file while refusing a #! file."""
    import subprocess as sp
    sys.path.insert(0, str(ROOT))
    from tools.evidence import factory
    script = tmp_path / "s.py"
    script.write_text("import sys\nprint(' '.join(sys.argv[1:]))\n")
    nt = factory.launcher(tmp_path, "fake", script, "nt")
    px = factory.launcher(tmp_path, "fake", script, "posix")
    assert nt.name == "fake.cmd" and nt.read_bytes().endswith(b" %*\r\n")
    kind, cmdline = factory.windows_start([nt, "build-info"])
    assert kind == "batch" and cmdline == sp.list2cmdline([str(nt), "build-info"])
    assert factory.win_argv(cmdline) == [str(nt), "build-info"]
    with pytest.raises(OSError) as ei:
        factory.windows_start([px, "build-info"])
    assert ei.value.errno == 193
    r = factory.windows_run([nt, "build-info", "a b"])
    assert r.returncode == 0 and r.stdout.decode().strip() == "build-info a b"


def test_discard_removes_ignored_outputs(tmp_path):
    """INV-30 / 6.4: discard's inventory is the filesystem, not git's ignore-filtered view: an untracked
    projection named in .git/info/exclude is removed and the direct postcondition holds; round 3's discard (the
    git-filtered inventory) leaves it (the paired mutant)."""
    sys.path.insert(0, str(ROOT))
    from tools.evidence import closure, factory, selftest_v2 as st, write
    F = factory.Factory(ROOT, tmp=tmp_path / "f")
    try:
        s = st.S(F)
        out = []
        for name, fn in (("head", lambda root: write.discard(root=root)), ("round3", st._discard_round3)):
            r = st._first_emitted(s, f"t-{name}")
            new = sorted(p for p in closure.fs_outputs(r.path) if p.startswith(closure.PROJ_DIR + "/"))[0]
            factory.put(r.path / ".git" / "info" / "exclude", f"/{new}\n", append=True)
            assert new not in r.git("status", "--porcelain", "--untracked-files=all").stdout.decode()
            try:
                fn(r.path)
            except write.WriteRefused:
                pass
            out.append((name, (r.path / new).exists(), st.fs_vs_head(r.path)))
        assert out[0] == ("head", False, [])
        assert out[1][0:2] == ("round3", True) and out[1][2]
    finally:
        F.cleanup()


def test_discard_recovers_a_crlf_checkout(tmp_path):
    """INV-30 / 6.4: under core.autocrlf=true git checks TRUST.md (no -text, no eol pin) out with CRLF; discard
    restores it, its postcondition compares through git's clean filter, and the tree is HEAD's checkout. The
    byte-only postcondition (the paired mutant) refuses the same correct restoration."""
    sys.path.insert(0, str(ROOT))
    from tools.evidence import core, factory, selftest_v2 as st, write
    F = factory.Factory(ROOT, tmp=tmp_path / "f")
    try:
        s = st.S(F)
        pub = st.discard_backgrounds(s)["published"]
        out = []
        for name, fn in (("head", lambda root: write.discard(root=root)), ("bytes-only", st._discard_bytes_only)):
            r = s.F.control_copy(pub, f"t-{name}")
            st._apply_policy(r, ("true", None, None))
            (r.path / core.TRUST).unlink()
            try:
                fn(r.path)
                err = None
            except write.WriteRefused as e:
                err = str(e)
            out.append((name, err, b"\r\n" in (r.path / core.TRUST).read_bytes(), st.fs_vs_head(r.path)))
        assert out[0] == ("head", None, True, [])
        assert out[1] == ("bytes-only", f"discard incomplete: working bytes differ from HEAD: {core.TRUST}", True, [])
    finally:
        F.cleanup()


def test_fixture_writes_one_writer_windows_bytes(tmp_path):
    """B5 / T3: every file write in the factory modules is factory.put (AST whitelist; a planted write_text is
    named), and under the emulated Windows text mode a text-mode write yields CRLF while put yields LF."""
    sys.path.insert(0, str(ROOT))
    from tools.evidence import factory
    for m in factory.FACTORY_MODULES:
        assert factory.write_sites((ROOT / m).read_text(encoding="utf-8"), m) == []
    planted = "from pathlib import Path\nPath('x').write_text('a\\n')\nopen('y', 'a').write('b')\n"
    assert [w.split(": ", 1)[1] for w in factory.write_sites(planted)] == [".write_text(...)", "open(..., 'a')"]
    with factory.windows_text_mode():
        (tmp_path / "t").write_text("a\nb\n")
        factory.put(tmp_path / "p", "a\nb\n")
    assert (tmp_path / "t").read_bytes() == b"a\r\nb\r\n" and (tmp_path / "p").read_bytes() == b"a\nb\n"
