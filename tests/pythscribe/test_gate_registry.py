"""#482 -- the release-gate REGISTRY meta-check (scripts/gate_registry.py) and its OWN negative controls.

Runs inside the pip gate (scripts/pip_suite_gate.sh), i.e. on BOTH entrypoints: release.sh Phase 6 on the
scrubbed public tree and ci.yml's `pythscribe pip gate` job. It asserts:
  * the REAL tree's registry is GREEN (every shipped gate paired or explicitly waived under the ratchet,
    every claimed entrypoint actually runs its gate, no narrowing flag, no unregistered gate script,
    ci.yml's Lean job == scripts/lean_gate.sh);
  * each registry rule goes RED on a planted violation (unpaired gate, missing/assertion-free control,
    unwired or narrowed entrypoint, unregistered gate script, deleted gate, waiver over the ratchet,
    Lean-parity gap, dev file leaking into a public tree) -- the meta-check is not itself vacuous;
  * the sabotage-drill runner reports a no-op mutation as a FAILED control (never a pass);
  * the py/node sabotage drills go RED (gen-*-data, check_versions, guard_tag_version, run.mjs MANIFEST);
  * the pip gate's FULL mode closes the ambient narrowing channels; pretag --skip-wheel-build is never
    release-authorizing.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from _dev_tree import dev_only
from conftest import REPO, gate, gate_node

sys.path.insert(0, str(REPO / "scripts"))
import gate_registry as gr  # noqa: E402
import gate_receipts as rcp  # noqa: E402
import pretag_gate as pg  # noqa: E402


# ------------------------------------------------------------------------------------------ the real tree
def test_real_tree_registry_is_green():
    probs = gr.check(REPO, "auto")
    assert probs == [], "\n".join(probs)


# ------------------------------------------------------------------------------------------ synthetic tree
CI_YML = """name: CI
jobs:
  verification:
    steps:
      - name: gen
        run: python verification/gen-x-data.py --check
      - name: build
        working-directory: verification
        run: lake build
"""
LEAN_GATE = "#!/usr/bin/env bash\nORACLE=python\n$ORACLE verification/gen-x-data.py --check\n( cd verification && lake build )\n"


RECEIPT_HDR = ('#!/usr/bin/env bash\nset -euo pipefail\nexport PYTHS_RECEIPTS_PYTHON="${TEST_RECEIPTS_PYTHON:-python}"\n'
               'source "$(dirname "${BASH_SOURCE[0]}")/gate_lib.sh"; gate_run_enter "$@"\n')


def _tree(tmp: Path, *, release_line="python scripts/verify_a.py", test_body="    assert run() != 0\n",
          public=False, receipts=False) -> Path:
    root = tmp / "repo"
    hdr = RECEIPT_HDR if receipts else "#!/usr/bin/env bash\n"
    files = {
        "scripts/release.sh": f"{hdr}{release_line}\n",
        "scripts/verify_a.py": "print('gate a')\n",
        "tests/t.py": f"def test_ctl():\n{test_body}",
        ".github/workflows/ci.yml": CI_YML,
        # a receipts tree: every shell driver (lean_gate.sh too) carries the enter idiom (R8)
        "scripts/lean_gate.sh": (RECEIPT_HDR + LEAN_GATE.split("\n", 1)[1]) if receipts else LEAN_GATE,
        "verification/gen-x-data.py": "print('gen')\n",
    }
    if not public:
        files["scripts/make-public-snapshot.sh"] = "# dev marker\n"
    if receipts:                                   # the REAL receipt library + verifier (opus r7 B-2)
        for rel in ("scripts/gate_lib.sh", "scripts/gate_receipts.py"):
            files[rel] = (REPO / rel).read_text(encoding="utf-8")
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")
    return root


def _gates(**kw):
    base = dict(id="a", files=["scripts/verify_a.py"], cmd="scripts/verify_a.py", entrypoints=["release.sh"],
                controls=[("test", "tests/t.py::test_ctl")], scope="public", waiver=None, advisory=False, forbid=[])
    base.update(kw)
    return [base]


SYN_EXEMPT = {"scripts/make-public-snapshot.sh": "synthetic tree's dev marker",
              "verification/gen-x-data.py": "synthetic Lean-parity fixture",
              "run:verification:lake build": "synthetic Lean-parity fixture"}


LIB_WAIVER = {k: v for k, v in gr.UNRESOLVED_OK.items() if k[0] == "scripts/gate_lib.sh"}
LIB_EXEMPT = {"scripts/gate_lib.sh": "synthetic tree: the real receipt library",
              "scripts/gate_receipts.py": "synthetic tree: the real receipt verifier"}


def _check(root, gates=None, tree="auto", ceiling=0, exempt=None, drills=None, local_ceiling=-1,
           unresolved_ok=None, cond_ok=None, exit_ok=None, driver_skips=None, driver_eps=None, receipts=None,
           skip_ok=None, advisory=None, step_ok=None):
    exempt = dict(SYN_EXEMPT) if exempt is None else exempt
    has_lib = (Path(root) / "scripts" / "gate_lib.sh").is_file()
    if has_lib and exempt is not None and "scripts/gate_lib.sh" not in exempt:
        exempt = {**exempt, **LIB_EXEMPT}
    if unresolved_ok is None and has_lib:
        unresolved_ok = dict(LIB_WAIVER)
    return gr.check(root, tree, gates=gates if gates is not None else _gates(), drills=drills or {},
                    exempt=exempt, ceiling=ceiling, local_ceiling=local_ceiling,
                    unresolved_ok=unresolved_ok or {}, cond_ok=cond_ok or {}, exit_ok=exit_ok or {},
                    driver_skips=driver_skips, driver_eps=driver_eps, receipts=receipts, skip_ok=skip_ok,
                    advisory=advisory if advisory is not None else {}, step_ok=step_ok)


def _has(probs, *needles):
    return any(all(n in p for n in needles) for p in probs)


def test_check_red_on_each_planted_violation(tmp_path):
    # GREEN-BEFORE: the synthetic tree + a correctly paired gate passes (so every RED below is attributable).
    root = _tree(tmp_path)
    assert _check(root) == []

    # R1 unpaired gate (no control, no waiver)
    assert _has(_check(root, _gates(controls=[])), "R1", "UNPAIRED")
    # R1 control test fn that does not exist
    assert _has(_check(root, _gates(controls=[("test", "tests/t.py::test_nope")])), "R1", "not found")
    # R1 a waiver beyond the ratchet ceiling
    assert _has(_check(root, _gates(controls=[], waiver={"reason": "r", "followup": "f"}), ceiling=0),
                "R1", "EXCEEDS the ratchet")
    # R1 an orphan drill / an unknown drill
    assert _has(_check(root, _gates(controls=[("drill", "ghost")])), "R1", "not defined")
    # R2 the entrypoint does not run the gate (commented out -> not wired)
    assert _has(_check(_tree(tmp_path / "c", release_line="# python scripts/verify_a.py")), "R2", "does NOT run")
    # R2 a narrowing flag on the line that runs it
    assert _has(_check(_tree(tmp_path / "n", release_line="python scripts/verify_a.py --only one")), "R2", "--only")
    assert _has(_check(_tree(tmp_path / "t", release_line="python scripts/verify_a.py || true")), "R2", "|| true")
    # R3 an unregistered gate-shaped script
    (root / "scripts" / "verify_zz_planted.py").write_text("print(1)\n", encoding="utf-8")
    assert _has(_check(root), "R3", "verify_zz_planted.py")
    (root / "scripts" / "verify_zz_planted.py").unlink()
    # R4 a deleted gate
    (root / "scripts" / "verify_a.py").unlink()
    assert _has(_check(root), "R4", "MISSING")
    # R4 a dev-only gate present in a PUBLIC tree (scrub leak)
    pub = _tree(tmp_path / "p", public=True)
    (pub / "scripts" / "verify_d.py").write_text("x\n", encoding="utf-8")
    dev_gate = _gates(id="d", files=["scripts/verify_d.py"], cmd="scripts/verify_d.py", scope="dev")
    assert _has(_check(pub, _gates() + dev_gate, tree="public"), "R4", "PRESENT in a public tree")
    # R5 a command ci.yml's Lean job runs that lean_gate.sh does not
    (root / "scripts" / "verify_a.py").write_text("print('gate a')\n", encoding="utf-8")
    (root / "scripts" / "lean_gate.sh").write_text("#!/usr/bin/env bash\nlake build\n", encoding="utf-8")
    assert _has(_check(root), "R5", "gen-x-data.py --check")
    (root / "scripts" / "lean_gate.sh").write_text(LEAN_GATE, encoding="utf-8")
    assert _check(root) == []                                          # green again

    # ---- opus r3 S4: every remaining rule arm gets its own planted RED ----
    # R1 a selftest control that its entrypoint does NOT run
    assert _has(_check(root, _gates(controls=[("selftest", "scripts/verify_a.py --selftest")])),
                "R1", "self-test", "not run by entrypoint")
    # R1 a built-in control whose marker text is absent from the gate
    assert _has(_check(root, _gates(controls=[("builtin", "scripts/verify_a.py", "FALSE-WORLD control")])),
                "R1", "built-in control marker")
    (root / "scripts" / "verify_a.py").write_text("# FALSE-WORLD control\nprint('gate a')\n", encoding="utf-8")
    assert _has(_check(root, _gates(controls=[("builtin", "scripts/verify_a.py", "FALSE-WORLD control")])),
                "R1", "built-in control marker")                     # a COMMENT mention is not a control
    (root / "scripts" / "verify_a.py").write_text("print('FALSE-WORLD control')\n", encoding="utf-8")
    assert not _has(_check(root, _gates(controls=[("builtin", "scripts/verify_a.py", "FALSE-WORLD control")])), "R1")
    (root / "scripts" / "verify_a.py").write_text("print('gate a')\n", encoding="utf-8")
    # R1 a gate that is BOTH waived and paired
    assert _has(_check(root, _gates(waiver={"reason": "r", "followup": "f"}), ceiling=5), "R1", "both waived and paired")
    # R1 an ORPHAN drill (defined, used by no gate)
    orphan = gr.Drill("py", lambda r, t: None, lambda r, t: [], lambda t: None, expect="x")
    assert _has(_check(root, drills={"ghost-orphan": orphan}), "R1", "orphan control")
    # R1 a drill that pins NO specific RED reason (opus r3 S1)
    noreason = gr.Drill("py", lambda r, t: None, lambda r, t: [], lambda t: None)
    assert _has(_check(root, _gates(controls=[("drill", "d0")]), drills={"d0": noreason}), "R1", "pins NO specific")
    # R6 local_waiver count over its ceiling
    ci_only = _gates(entrypoints=["release.sh"], local_waiver="reason")
    assert _has(_check(root, ci_only, local_ceiling=0), "R6", "EXCEEDS LOCAL_WAIVER_CEILING")
    assert not _has(_check(root, ci_only, local_ceiling=1), "R6")
    # R2 RIDES: a rider row (no gate line of its own) is covered by its host's line only when that line runs it
    rider = dict(_gates()[0], id="r", controls=[("test", "tests/t.py::test_ctl")], rides="a")
    assert not _has(_check(root, _gates() + [rider]), "R2 RIDES")                       # GREEN-BEFORE: a valid rider
    assert _has(_check(root, _gates() + [dict(rider, rides="ghost")]), "R2 RIDES", "not a registered gate")
    assert _has(_check(root, _gates() + [dict(rider, needle="other --argv")]), "R2 RIDES", "runtime needle")
    assert _has(_check(root, _gates() + [dict(rider, files=["tests/t.py"])]), "R2 RIDES", "not under its host")
    assert _has(_check(root, _gates() + [dict(rider, entrypoints=["release.sh", "ci.yml"])]), "R2 RIDES", "entrypoint")
    assert _has(_check(root, _gates(rides="r") + [rider]), "R2 RIDES", "chained")
    # R3 a stale EXEMPT entry / a file both registered and EXEMPT
    assert _has(_check(root, exempt={**SYN_EXEMPT, "scripts/gone.py": "x"}), "R3", "stale EXEMPT", "gone.py")
    assert _has(_check(root, exempt={**SYN_EXEMPT, "scripts/verify_a.py": "x"}), "R3", "BOTH a registered")


def test_control_without_an_assertion_is_red(tmp_path):
    root = _tree(tmp_path, test_body="    run()\n")
    assert _has(_check(root), "R1", "no assertion")


def test_skippable_control_is_red(tmp_path):
    # fable r1 #10: a control that can pytest.skip / skipTest / carry a skip|xfail marker is not a control
    root = _tree(tmp_path / "a", test_body="    pytest.skip('no tool')\n    assert run() != 0\n")
    assert _has(_check(root), "R1", "can SKIP")
    root = _tree(tmp_path / "b")
    t = root / "tests" / "t.py"
    t.write_text("import pytest\n\n@pytest.mark.skipif(True, reason='x')\n" + t.read_text(encoding="utf-8"),
                 encoding="utf-8")
    assert _has(_check(root), "R1", "can SKIP")


def test_a_skippable_control_counts_only_where_the_release_machine_runs_it(tmp_path):
    root = _tree(tmp_path, test_body="    pytest.skip('no tool')\n    assert run() != 0\n")
    rows = root / gr.SKIP_LIST
    rows.parent.mkdir(parents=True)
    for row, red in (({"release_machine": True}, False), ({}, True), ({"release_machine": "yes"}, True),
                     ({"release_machine": True, "nodeid": "tests/t.py::test_other"}, True)):
        rows.write_text(json.dumps({"platforms": {"linux": [{"nodeid": "tests/t.py::test_ctl", **row}]}}), encoding="utf-8")
        assert _has(_check(root), "R1", "can SKIP") is red, row


def test_lean_parity_red_when_a_ci_command_is_missing_locally(tmp_path):
    # GREEN on the real ci.yml + real lean_gate.sh, RED when ONE command is dropped from the local copy.
    assert gr.lean_parity(REPO) == []
    cmds = gr.ci_verification_commands((REPO / gr.EP["ci.yml"]).read_text(encoding="utf-8"))
    assert "comparator/whole_tree_axiom_gate.py gate --no-build" in cmds and len(cmds) >= 15, cmds
    root = tmp_path / "r"
    (root / ".github/workflows").mkdir(parents=True)
    (root / "scripts").mkdir()
    shutil.copy2(REPO / gr.EP["ci.yml"], root / gr.EP["ci.yml"])
    local = (REPO / "scripts/lean_gate.sh").read_text(encoding="utf-8")
    dropped = local.replace("comparator/whole_tree_axiom_gate.py selftest --no-build", "true")
    assert dropped != local
    (root / "scripts/lean_gate.sh").write_text(dropped, encoding="utf-8")
    probs = gr.lean_parity(root)
    assert _has(probs, "R5", "whole_tree_axiom_gate.py selftest"), probs
    # a COMMENTED-OUT command does not count as run (the whole selftest line -- the r9 `gate_control` receipt wrapper
    # precedes the interpreter word)
    commented = "\n".join(("# " + ln) if "whole_tree_axiom_gate.py selftest" in ln and not ln.lstrip().startswith("#") else ln
                          for ln in local.splitlines())
    assert commented != local
    (root / "scripts/lean_gate.sh").write_text(commented + "\n", encoding="utf-8")
    assert _has(gr.lean_parity(root), "R5", "whole_tree_axiom_gate.py selftest")


# ------------------------------------------------------------------------------------------ drills
def _flag_drill(red_code: str, **kw):
    """GREEN (exit 0) until the mutation flips a flag file; then runs `red_code` (python -c body)."""
    def run(repo, tmp):
        return [sys.executable, "-c",
                f"import sys\nif open(r'{tmp / 'flag'}').read() == '0': sys.exit(0)\n{red_code}"]
    return gr.Drill("py", lambda repo, tmp: (tmp / "flag").write_text("0"), run,
                    lambda tmp: (tmp / "flag").write_text("1"), **kw)


def test_noop_drill_is_reported_as_a_failed_control(tmp_path):
    ok_py = [sys.executable, "-c", "raise SystemExit(0)"]
    noop = gr.Drill("py", lambda repo, tmp: None, lambda repo, tmp: ok_py, lambda tmp: None, expect="planted")
    ok, msg = gr.run_drill("noop", noop)
    assert not ok and "VACUOUS" in msg, msg
    # a gate that is already RED before the mutation cannot "pass" a drill (attribution)
    red = gr.Drill("py", lambda repo, tmp: None, lambda repo, tmp: [sys.executable, "-c", "raise SystemExit(1)"],
                   lambda tmp: None)
    ok, msg = gr.run_drill("red-before", red)
    assert not ok and "GREEN-BEFORE failed" in msg, msg
    # RED for the WRONG reason (expected text absent) is a failed control too
    wrong = gr.Drill("py", lambda repo, tmp: (tmp / "flag").write_text("0"),
                     lambda repo, tmp: [sys.executable, "-c",
                                        f"import sys; sys.exit(int(open(r'{tmp / 'flag'}').read()))"],
                     lambda tmp: (tmp / "flag").write_text("1"), expect="the planted reason")
    ok, msg = gr.run_drill("wrong-reason", wrong)
    assert not ok and "not for the planted reason" in msg, msg
    # opus r3 S1: the RED verdict is SPECIFIC -- each wrong-reason RED is a FAILED control:
    good = "print('the planted reason'); sys.exit(1)"
    assert gr.run_drill("right", _flag_drill(good, expect="the planted reason"))[0]           # control: passes
    for label, drill, needle in (
            ("no expect", _flag_drill(good), "pins NO specific RED reason"),
            ("crash", _flag_drill("print('the planted reason'); raise ImportError('boom')",
                                  expect="the planted reason", rc=None), "CRASH"),
            ("wrong rc", _flag_drill("print('the planted reason'); sys.exit(2)", expect="the planted reason"),
             "expected exit 1"),
            ("forbidden text", _flag_drill("print('the planted reason compile failed'); sys.exit(1)",
                                           expect="the planted reason", forbid=("compile failed",)), "wrong-reason"),
            ("unplantable mutation", gr.Drill("py", lambda r, t: None,
                                              lambda r, t: [sys.executable, "-c", "pass"],
                                              lambda t: "".index("absent"), expect="x"), "MUTATION could not")):
        ok, msg = gr.run_drill(label.replace(" ", "-"), drill)
        assert not ok and needle in msg, (label, msg)


def test_py_and_node_drills_go_red():
    tiers = {"py"}
    if shutil.which("node"):
        tiers.add("node")
    else:
        gate_node()  # REQUIRED mode: a missing node is a FAILURE, not a silent narrowing of the drill set
    failures = gr.run_controls(tiers)
    assert failures == [], failures
    assert {d for d, x in gr.DRILLS.items() if x.tier == "py"} >= {"gen-dict-data", "check-versions", "guard-tag-version"}


def test_value_drill_goes_red_on_a_value_mismatch_and_its_vacuity_twins_fail():
    # opus r3 B1: the differential drill must exercise the VALUE comparison. GREEN-before on witness rows that
    # compile and run; a planted silent miscompile (abs -> |x|+1) must be RED as a VALUE mismatch; and with the
    # comparison neutered (the reviewer's always-true mutant; pyOut compared to itself) the drill must FAIL.
    gate_node()
    d = gr.DRILLS["run-mjs-value-divergence"]
    ok, msg = gr.run_drill("run-mjs-value-divergence", d)
    assert ok and "RED rc=1" in msg, msg
    assert [n for n, _ in d.twins] == ["always-true comparator", "oracle compared to itself"]
    for name, mutant in d.twins:
        tok, tmsg = gr.run_twin("run-mjs-value-divergence", d, name, mutant)
        assert tok and "VACUOUS" in tmsg, tmsg


def test_oracle_command_keeps_a_windows_paths_backslashes(monkeypatch):
    # r11 C3: the drills' oracle is read by the SAME rule as the ONE resolver (tests/differential/oracle_python.mjs:
    # whitespace-split). RED before: a POSIX shlex.split turned `C:\U\py.exe` into `C:Upy.exe` (the public-tree
    # value-drill GREEN-BEFORE died on an "oracle not runnable").
    monkeypatch.setenv("PYTHS_ORACLE_PYTHON", r"C:\Users\x\Scripts\python.exe -X utf8")
    assert gr._oracle() == [r"C:\Users\x\Scripts\python.exe", "-X", "utf8"]
    monkeypatch.setenv("PYTHS_ORACLE_PYTHON", "py -3.14")
    assert gr._oracle() == ["py", "-3.14"]
    monkeypatch.delenv("PYTHS_ORACLE_PYTHON")
    assert gr._oracle() == ["python"]


GUARD_RELEASE_SH = """#!/usr/bin/env bash
banner "Phase 0 — preconditions"
git diff --quiet HEAD -- tools/compiler_kg/drift_baseline.json \\
  || die "tools/compiler_kg/drift_baseline.json has UNCOMMITTED changes -- commit the reviewed baseline first"
banner "Phase 1 — version + consistency"
"""


def test_baseline_guard_drill_fails_when_the_guard_is_deleted_moved_or_neutered(tmp_path):
    # opus r3 B3: the Phase-0 committed-baseline guard's drill (extracts the guard from release.sh, runs it in
    # a throwaway git repo). Intact -> the drill passes; deleted / moved out of Phase 0 / neutered -> it FAILS
    # with the specific reason. (Synthetic release.sh: the real one is dev-only; release.sh Phase 3 drills it.)
    gate(bool(shutil.which("bash")) and bool(shutil.which("git")), "bash + git are required for the guard drill")
    d = gr.DRILLS["drift-baseline-committed"]
    assert d.scope == "dev" and "has UNCOMMITTED changes" in d.expect

    def repo(text: str, name: str) -> Path:
        r = tmp_path / name
        (r / "scripts").mkdir(parents=True)
        (r / "scripts" / "release.sh").write_text(text, encoding="utf-8")
        (r / "tools" / "compiler_kg").mkdir(parents=True)
        (r / "tools" / "compiler_kg" / "drift_baseline.json").write_text('{"format": "5"}\n', encoding="utf-8")
        return r
    ok, msg = gr.run_drill("drift-baseline-committed", d, repo(GUARD_RELEASE_SH, "intact"))
    assert ok and "has UNCOMMITTED changes" in msg, msg
    for name, text, needle in (
            ("deleted", GUARD_RELEASE_SH.replace("git diff --quiet HEAD", "true # git diff"), "GONE"),
            ("neutered-true", GUARD_RELEASE_SH.replace("|| die", "|| true ||"), "VACUOUS"),
            ("neutered-echo", GUARD_RELEASE_SH.replace("|| die", "|| echo"), "VACUOUS"),
            ("moved", GUARD_RELEASE_SH.replace('banner "Phase 1 — version + consistency"\n', "")
             .replace('banner "Phase 0 — preconditions"\n',
                      'banner "Phase 0 — preconditions"\nbanner "Phase 1 — version + consistency"\n'),
             "NOT in Phase 0")):
        ok, msg = gr.run_drill("drift-baseline-committed", d, repo(text, name))
        assert not ok and needle in msg, (name, msg)


def test_pip_gate_trailer_survives_zero_skips(tmp_path):
    # opus r3 S2: under `set -euo pipefail` a skip-free log made the skip-count pipeline exit 1 and killed the
    # gate before its trailer/exit. Execute the REAL trailer block on a skip-free log and on a log with skips.
    bash = shutil.which("bash")
    gate(bool(bash), "bash is required to execute the pip-gate trailer block")
    text = (REPO / "scripts/pip_suite_gate.sh").read_text(encoding="utf-8")
    block = text[text.index("# PIP-GATE-TRAILER-BEGIN"):text.index("# PIP-GATE-TRAILER-END")]
    assert "PIP_GATE_SKIPS=" in block and 'echo "PIP-GATE: $PIP_GATE_MODE PASS' in block

    def run(log_text: str, rc: int):
        log = tmp_path / "pip.log"
        log.write_text(log_text, encoding="utf-8")
        script = (f'set -euo pipefail\nPIP_GATE_LOG="{log.as_posix()}"\nPIP_GATE_MODE=FULL\nPYTEST_RC={rc}\n'
                  + block + 'exit "$PYTEST_RC"\n')
        return subprocess.run([bash, "-c", script], capture_output=True, text=True)
    r = run("tests/a.py::t PASSED\n=== 3 passed ===\n", 0)
    assert r.returncode == 0 and "PIP-GATE: FULL PASS (skipped=0)" in r.stdout, r.stdout + r.stderr
    r = run("SKIPPED [3] tests/a.py:1: x\nSKIPPED [1] tests/b.py:2: y\n", 0)
    assert r.returncode == 0 and "PIP-GATE: FULL PASS (skipped=4)" in r.stdout, r.stdout + r.stderr
    r = run("=== 1 failed ===\n", 1)
    assert r.returncode == 1 and "PIP-GATE: FULL FAIL (pytest rc=1, skipped=0)" in r.stdout, r.stdout + r.stderr


def test_run_mjs_required_oracle_absent_is_red(tmp_path):
    # fable r2 #4: an absent oracle is a quiet exit 0 (structure-only) by default, and RED when the release
    # path requires the oracle (PYTHS_ORACLE_REQUIRED=1, set by release.sh) -- green-before, then RED.
    node = gate_node()
    gr._run_mjs_setup(REPO, tmp_path)
    env = os.environ | {"PYTHS_ORACLE_PYTHON": "gate-registry-no-such-python"}
    env.pop("PYTHS_ORACLE_REQUIRED", None)
    run = lambda e: subprocess.run([node, str(tmp_path / "tests/differential/run.mjs")], cwd=str(tmp_path),  # noqa: E731
                                   env=e, capture_output=True, text=True, encoding="utf-8", errors="replace")
    r = run(env)
    assert r.returncode == 0 and "ratchet validated" in r.stdout, r.stdout + r.stderr
    r = run({**env, "PYTHS_ORACLE_REQUIRED": "1"})
    assert r.returncode != 0 and "PYTHS_ORACLE_REQUIRED=1" in r.stderr, r.stdout + r.stderr


# ------------------------------------------------------------------------------------------ bypass closures
def _pip_mode_block() -> str:
    text = (REPO / "scripts/pip_suite_gate.sh").read_text(encoding="utf-8")
    start = text.index("PIP_GATE_MODE=FULL")
    end = text.index('PYTEST_PATHS="${PIP_GATE_PYTEST_PATHS')
    return text[start:end]


def test_pip_gate_full_mode_closes_the_narrowing_channels():
    bash = shutil.which("bash")
    gate(bool(bash), "bash is required to execute the pip-gate mode block")
    block = _pip_mode_block() + 'echo "MODE=$PIP_GATE_MODE ADDOPTS=${PYTEST_ADDOPTS:-<unset>}"\n'

    def run(env_extra):
        env = {k: v for k, v in os.environ.items()
               if k not in ("PIP_GATE_PYTEST_PATHS", "PIP_GATE_PYTEST_ARGS", "PIP_GATE_FAST",
                            "PYTEST_ADDOPTS", "PYTHSCRIBE_SKIP_PACKAGING")}
        env.update(env_extra)
        return subprocess.run([bash, "-c", block], capture_output=True, text=True, env=env)

    r = run({})
    assert r.returncode == 0 and "MODE=FULL ADDOPTS=<unset>" in r.stdout, r.stdout + r.stderr
    # ambient PYTEST_ADDOPTS (e.g. `-k one_test`) is UNSET in a full run
    r = run({"PYTEST_ADDOPTS": "-k only_this"})
    assert r.returncode == 0 and "MODE=FULL ADDOPTS=<unset>" in r.stdout, r.stdout + r.stderr
    # PYTHSCRIBE_SKIP_PACKAGING (a plain pytest.skip REQUIRE_ORACLE cannot turn red) is REFUSED
    r = run({"PYTHSCRIBE_SKIP_PACKAGING": "1"})
    assert r.returncode == 2 and "refusing a FULL gate" in r.stderr, r.stdout + r.stderr
    r = run({"PYTHSCRIBE_SKIP_PACKAGING": "0"})     # "0" means off -- the same rule release.sh uses
    assert r.returncode == 0 and "MODE=FULL" in r.stdout, r.stdout + r.stderr
    # a narrowed run is labelled PARTIAL (never mistaken for the gate)
    r = run({"PIP_GATE_PYTEST_PATHS": "tests/pythscribe/test_gate_infra.py"})
    assert "MODE=PARTIAL" in r.stdout, r.stdout + r.stderr
    # the verdict trailer names the mode (fable r1 #8)
    text = (REPO / "scripts/pip_suite_gate.sh").read_text(encoding="utf-8")
    assert 'echo "PIP-GATE: $PIP_GATE_MODE PASS' in text and 'exit "$PYTEST_RC"' in text
    # release.sh refuses every narrowing variable on the release path, as an EXECUTABLE line in Phase 0
    # (dev tree only; release.sh is stripped from the public mirror)
    rel = REPO / "scripts" / "release.sh"
    if rel.is_file():
        rtext = rel.read_text(encoding="utf-8")
        loop = next(ln for ln in rtext.splitlines() if ln.startswith("for v in PIP_GATE_PYTEST_PATHS"))
        for v in ("PIP_GATE_PYTEST_PATHS", "PIP_GATE_PYTEST_ARGS", "PIP_GATE_FAST", "PYTHSCRIBE_SKIP_PACKAGING",
                  "PYTEST_ADDOPTS"):
            assert v in loop, v
        assert rtext.index(loop) < rtext.index('banner "Phase 1'), "the refusal must run in Phase 0"


def test_pretag_skip_wheel_build_is_not_release_authorizing(monkeypatch, capsys):
    # full run whose only gate is the licence gate with --skip-wheel-build -> NOT authorizing
    monkeypatch.setattr(pg, "gates", lambda tag, post_tag, skip_wheel_build: {
        "licenses": lambda: pg.SKIPPED if skip_wheel_build else []})
    assert pg.main(["v9.9.9", "--skip-wheel-build"]) == 0
    out = capsys.readouterr().out
    assert "SKIPPED-PARTIAL" in out and "GREEN (release-authorizing)" not in out, out
    # negative twin: the same gate actually passing IS authorizing (the check is not a blanket refusal)
    assert pg.main(["v9.9.9"]) == 0
    out = capsys.readouterr().out
    assert "GREEN (release-authorizing)" in out, out


# ------------------------------------------------------------------------------------------ r2 rules
_DEFAULT, _BASH, _BOTH = {"default"}, {"bash"}, {"default", "pwsh"}
ABSORBED = [        # (a step's text, its shell, the command whose failure the step would not show)
    ("a && echo ok\nb", _BASH, "a"), ("a && b && c\nd", _DEFAULT, "b"), ("a \\\n  && b\nc", _DEFAULT, "a"), ("a && {\n  b\n}\nc", _DEFAULT, "a"),
    ("for x in 1; do a && b; done\nc", _BASH, "a"), ("if x; then a && b; fi\nc", _BASH, "a"), ("a || true", _BASH, "a"), ("a || echo no", _BASH, "a"),
    ("a && b || true", _BASH, "b"), ("( a; b ) || true", _BASH, "b"), ("{ a; b; } || true", _BASH, "} ||"),
    ("for x in 1; do a; done || true", _BASH, "done ||"), ("if x; then a; fi || true", _BASH, "fi ||"), ("if x; then a; fi &", _BASH, "fi &"),
    ("a | tee log", _DEFAULT, "a"), ("( cd x && a ) | tee log", _DEFAULT, ") |"), ("for x in 1; do a; done | tee log", _DEFAULT, "done |"),
    ("a &\nwait", _BASH, "a"), ("set +e\na\nb", _BASH, "a"), ("! a", _BASH, "a"), ("if a; then b; fi", _BASH, "a"), ("exit 0\na", _BASH, "exit 0"),
    ("trap 'exit 0' EXIT\na", _BASH, "trap exit 0 EXIT"), ("a\nb", _BOTH, "a"), ("a; b", {"pwsh"}, "a"),
]
BOUND = [           # the same shapes where the failure does reach the step
    ("a\nb && c", _DEFAULT), ("( cd x && a )\nb", _DEFAULT), ("a | tee log", _BASH), ("( cd x && a ) | tee log", _BASH), ("a || { echo no; exit 1; }\nb", _BASH),
    ("a || exit 1\nb", _BASH), ("set -o pipefail\na | tee log", _DEFAULT), ("for x in 1 2; do a; done\nb", _BASH), ("a\nexit 0", _BASH), ("a", _BOTH), ("a; b", _DEFAULT),
]


@pytest.mark.parametrize("run,shells,cmd", ABSORBED)
def test_r2_step_names_the_command_whose_failure_a_step_absorbs(run, shells, cmd):
    assert cmd in [c for c, _ in gr.step_status_problems(run, shells)]


@pytest.mark.parametrize("run,shells", BOUND)
def test_r2_step_accepts_a_failure_that_reaches_the_step(run, shells):
    assert gr.step_status_problems(run, shells) == []


def test_r2_step_reads_every_step_of_every_workflow(tmp_path):
    root = _tree(tmp_path)
    wf = root / ".github" / "workflows" / "nightly.yml"                 # a workflow no gate names: read all the same
    job = "jobs:\n  j:\n    runs-on: %s\n    steps:\n      - name: s\n        run: |\n          make x%s\n          make y\n"
    step = ("nightly.yml", "s")

    def probs(runner="ubuntu-latest", tail="", ok=None):
        wf.write_text(job % (runner, tail), encoding="utf-8")
        return _check(root, step_ok=ok)
    assert probs() == []
    assert _has(probs(tail=" && echo ok"), "R2 STEP nightly.yml job j", "`make x`")
    assert _has(probs(runner="windows-latest"), "R2 STEP", "under PowerShell")
    assert probs(tail=" && echo ok", ok={step: {"make x": "why"}}) == []
    # an entry covers its own command only, and goes when the command does
    assert _has(probs(tail=" && make z && echo ok", ok={step: {"make x": "why"}}), "`make z`")
    assert _has(probs(ok={step: {"make x": "why"}}), "stale STEP_STATUS_OK")
    # the shell of the job counts, and the systems the step's own condition leaves
    named = "jobs:\n  j:\n    runs-on: ${{ matrix.os }}\n    strategy: {matrix: {os: [ubuntu-latest, windows-latest]}}\n    steps:\n      - %s\n        run: |\n          a\n          b\n"
    for head, red in (("name: s", True), ("shell: bash", False), ("if: runner.os != 'Windows'", False), ("if: runner.os == 'Windows'", True)):
        wf.write_text(named % head, encoding="utf-8")
        assert _has(_check(root), "R2 STEP") == red, head


def test_r2_rules_red_on_prose_neutered_and_unregistered_invocations(tmp_path):
    root = _tree(tmp_path)
    assert _check(root) == []                                          # green-before
    # R3b: an entrypoint INVOKES a repo script that is neither registered nor EXEMPT (name matches no glob)
    (root / "tests" / "conformance").mkdir(parents=True)
    (root / "tests" / "conformance" / "new_ratchet.py").write_text("print(1)\n", encoding="utf-8")
    (root / "scripts" / "release.sh").write_text(
        "#!/usr/bin/env bash\npython scripts/verify_a.py\npython tests/conformance/new_ratchet.py\n", encoding="utf-8")
    assert _has(_check(root), "R3", "tests/conformance/new_ratchet.py", "INVOKED")
    # R2: the gate is named only in PROSE -- a shell echo, a heredoc body -> not wired
    for body in ('echo "now running python scripts/verify_a.py"\n',
                 "cat <<'EOF'\npython scripts/verify_a.py\nEOF\n"):
        (root / "scripts" / "release.sh").write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8")
        assert _has(_check(root), "R2", "does NOT run"), body
    # r11 A: a line is never dropped by its FIRST word -- a neutered gate run AFTER an echo segment is still code
    (root / "scripts" / "release.sh").write_text(
        "#!/usr/bin/env bash\npython scripts/verify_a.py\necho go; python scripts/verify_a.py || true\n", encoding="utf-8")
    assert _has(_check(root), "R2", "narrowing token '|| true': echo go;"), _check(root)
    (root / "scripts" / "release.sh").write_text("#!/usr/bin/env bash\npython scripts/verify_a.py\n", encoding="utf-8")
    # R2: a .py entrypoint that names the gate only in its DOCSTRING -> not wired
    (root / "scripts" / "pretag_gate.py").write_text('"""runs scripts/verify_a.py"""\nprint(1)\n', encoding="utf-8")
    g_py = _gates(entrypoints=["pretag_gate.py"])
    assert _has(_check(root, g_py), "R2", "does NOT run")
    (root / "scripts" / "pretag_gate.py").write_text('import subprocess\nsubprocess.run(["scripts/verify_a.py"])\n',
                                                     encoding="utf-8")
    assert not _has(_check(root, g_py), "R2")                           # a real call IS wired
    # R2: a workflow step that runs the gate but is neutered: its failure is ignored, or it can be skipped while its job
    # is green (ANY condition, not only a literal false), or its shell runs on after a failing command
    wf = root / ".github" / "workflows" / "release.yml"
    for runs in ("if: always()", "if: ${{ !cancelled() }}", "if: true", "shell: bash", "shell: sh"):
        wf.write_text("jobs:\n  j:\n    steps:\n      - name: g\n        " + runs +
                      "\n        run: python scripts/verify_a.py\n", encoding="utf-8")
        assert not _has(_check(root, _gates(entrypoints=["release.yml"])), "NEUTERED"), runs
    for neuter in ("continue-on-error: true", "if: false", "if: github.event_name == 'pull_request'",
                   "if: ${{ failure() }}", "if: steps.x.outputs.y", "shell: bash {0}", "shell: python"):
        wf.write_text("jobs:\n  j:\n    steps:\n      - name: g\n        " + neuter +
                      "\n        run: python scripts/verify_a.py\n", encoding="utf-8")
        assert _has(_check(root, _gates(entrypoints=["release.yml"])), "R2", "NEUTERED"), neuter
    # R6: a gate that runs ONLY in ci.yml needs an explicit local_waiver
    (root / ".github" / "workflows" / "ci.yml").write_text(CI_YML + "  other:\n    steps:\n      - name: g\n"
                                                           "        run: python scripts/verify_a.py\n", encoding="utf-8")
    assert _has(_check(root, _gates(entrypoints=["ci.yml"])), "R6", "ONLY in ci.yml")
    assert not _has(_check(root, _gates(entrypoints=["ci.yml"], local_waiver="reason")), "R6")
    # R1: `subsumed` must point at a registered, PAIRED gate
    assert _has(_check(root, _gates(controls=[("subsumed", "ghost", "x")])), "R1", "subsumed")
    # opus r3 S7: a non-advisory gate that a workflow runs ONLY in an advisory job is RED; a gate invoked through
    # a step `env:` value (CIBW_TEST_COMMAND) is seen, and a neutered one is RED
    wf.write_text("jobs:\n  node-free-acceptance:\n    steps:\n      - name: g\n"
                  "        run: python scripts/verify_a.py\n", encoding="utf-8")
    assert _has(_check(root, _gates(entrypoints=["release.yml"])), "R2", "NO live step")
    wf.write_text("jobs:\n  j:\n    steps:\n      - name: g\n        continue-on-error: true\n"
                  "        uses: pypa/cibuildwheel@v3\n        env:\n"
                  "          CIBW_TEST_COMMAND: python {project}/scripts/verify_a.py\n", encoding="utf-8")
    assert _has(_check(root, _gates(entrypoints=["release.yml"])), "R2", "NEUTERED")
    wf.write_text("jobs:\n  j:\n    steps:\n      - name: g\n        uses: pypa/cibuildwheel@v3\n        env:\n"
                  "          CIBW_TEST_COMMAND: python {project}/scripts/verify_a.py\n", encoding="utf-8")
    assert not _has(_check(root, _gates(entrypoints=["release.yml"])), "R2")


# ------------------------------------------------------------------------------------------ R3 (opus r3 B2)
def test_r3_file_discovery_red_on_every_unregistered_script_form(tmp_path):
    # the ROOT fix: a gate is discovered by its FILE. Each planted, unregistered, NEVER-INVOKED script -> RED.
    root = _tree(tmp_path)
    assert _check(root) == []                                          # green-before
    main_guard = 'import sys\n\nif __name__ == "__main__":\n    sys.exit(0)\n'
    planted = {
        "scripts/new_gate.sh": "exit 0\n",                              # any script under scripts/
        "scripts/sub/new_check.mjs": "process.exit(0)\n",
        "scripts/new_check.ps1": "exit 0\n",
        "tools/newtool/new_verify.py": "print(1)\n",                    # any script under tools/
        "verification/new_binding.py": "print(1)\n",                    # any script under verification/
        "npm/new_publish_check.mjs": "process.exit(0)\n",                # any script under npm/
        "tests/conformance/new_drill.py": main_guard,                   # a test-drill entrypoint (__main__)
        "tests/conformance/new_ratchet.sh": "exit 0\n",                 # a test shell entrypoint
        "tests/conformance/new_runner.mjs": "process.exit(0)\n",        # a test node entrypoint
        "pythscribe/newpkg/__main__.py": "print(1)\n",                  # `-m pythscribe.newpkg`
        "pythscribe/new_cli.py": main_guard,                            # `-m pythscribe.new_cli`
    }
    for rel, text in planted.items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        assert _has(_check(root), "R3", "UNREGISTERED", rel), rel
        assert not _has(_check(root, exempt={**SYN_EXEMPT, rel: "reason"}), "R3"), rel   # EXEMPT clears it
        f.unlink()
    # negative controls of the predicate: a pytest module / a pythscribe library module (no __main__) and a
    # node_modules file are not discovery candidates
    for rel in ("tests/conformance/test_thing.py", "pythscribe/lib_mod.py", "scripts/node_modules/x/y.js"):
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x = 1\n", encoding="utf-8")
        assert _check(root) == [], rel
        f.unlink()


def test_r3b_invocation_cross_check_resolves_every_shell_form(tmp_path):
    # the SECONDARY cross-check (shlex words, never a regex) for scripts OUTSIDE the discovery roots: each of the
    # r3 reviewer's blind forms, invoked from release.sh / a workflow, -> RED (benchmarks/ is not file-scanned).
    root = _tree(tmp_path)
    (root / "benchmarks" / "sub").mkdir(parents=True)
    (root / "benchmarks" / "new_ratchet.sh").write_text("exit 0\n", encoding="utf-8")
    (root / "benchmarks" / "new_ratchet.py").write_text("print(1)\n", encoding="utf-8")
    (root / "benchmarks" / "sub" / "__main__.py").write_text("print(1)\n", encoding="utf-8")
    assert _check(root) == []                                          # present but never invoked -> green
    rel_sh = "scripts/release.sh"
    hdr = ('#!/usr/bin/env bash\nROOT="$(git rev-parse --show-toplevel)"; cd "$ROOT"\nORACLE="py -3.14"\n'
           'VPY="$ROOT/.venv/bin/python"\ndie() { echo "ABORT: $*" >&2; exit 1; }\npython scripts/verify_a.py\n')
    for line, target in (
            ('bash "$ROOT/benchmarks/new_ratchet.sh" || die x', "benchmarks/new_ratchet.sh"),
            ("bash ${ROOT}/benchmarks/new_ratchet.sh || die x", "benchmarks/new_ratchet.sh"),
            ("./benchmarks/new_ratchet.sh || die x", "benchmarks/new_ratchet.sh"),
            ("$ORACLE -m benchmarks.new_ratchet || die x", "benchmarks/new_ratchet.py"),
            ('"$VPY" -E -s -S -m benchmarks.sub --tree "$ROOT" || die x', "benchmarks/sub/__main__.py"),
            ("$ORACLE benchmarks/new_ratchet.py --tests 5 || die x", "benchmarks/new_ratchet.py"),
            ("( cd benchmarks && python new_ratchet.py ) || die x", "benchmarks/new_ratchet.py"),
            ("FOO=1 python \\\n  benchmarks/new_ratchet.py || die x", "benchmarks/new_ratchet.py")):
        (root / rel_sh).write_text(hdr + line + "\n", encoding="utf-8")
        assert _has(_check(root), "R3", "INVOKED", target), line
    (root / rel_sh).write_text(hdr, encoding="utf-8")
    assert _check(root) == []                                          # the header alone is fully resolved
    # opus r4: `node --test` targets are TERMINALS now (test suites are in the model): unregistered -> RED,
    # EXEMPT (with a reason) -> green
    (root / rel_sh).write_text(hdr + "node --test benchmarks/new_ratchet.sh\n", encoding="utf-8")
    assert _has(_check(root), "R3", "INVOKED", "benchmarks/new_ratchet.sh")
    assert _check(root, exempt={**SYN_EXEMPT, "benchmarks/new_ratchet.sh": "reason"}) == []
    (root / rel_sh).write_text(hdr + "python benchmarks/new_ratchet.py --test-mode\n", encoding="utf-8")
    assert _has(_check(root), "R3", "INVOKED", "benchmarks/new_ratchet.py")
    # a workflow `env:` value (cibuildwheel's {project}/ spelling) is scanned too
    (root / rel_sh).write_text("#!/usr/bin/env bash\npython scripts/verify_a.py\n", encoding="utf-8")
    (root / ".github" / "workflows" / "release.yml").write_text(
        "jobs:\n  j:\n    steps:\n      - uses: pypa/cibuildwheel@v3\n        env:\n"
        "          CIBW_TEST_COMMAND: python {project}/benchmarks/new_ratchet.py\n", encoding="utf-8")
    assert _has(_check(root), "R3", "INVOKED", "benchmarks/new_ratchet.py", "release.yml")


# ------------------------------------------------------------------------------------------ r4: TRANSITIVE resolver
def _pkg(root: Path, rel: str, scripts: dict, **extra) -> None:
    import json
    d = root / rel
    d.mkdir(parents=True, exist_ok=True)
    (d / "package.json").write_text(json.dumps({"name": rel.rsplit("/", 1)[-1], "scripts": scripts, **extra}),
                                    encoding="utf-8")


def test_r3b_transitive_resolver_follows_every_indirection(tmp_path):
    # opus r4 B-1 (the ROOT fix for the indirection class): a gate reachable ONLY through an indirection -- an
    # `npm run` script in a NESTED package.json (working-directory / --prefix / cd / -w / pre+post / lifecycle /
    # npm-run chains), `bash -c`, `find -exec`, a "$@" wrapper function, a heredoc shell, `source`, `eval` -- is
    # RED until registered or EXEMPT. benchmarks/ and examples/ are NOT file-discovery roots, so only the
    # transitive resolver can see these.
    root = _tree(tmp_path)
    gate_js = "examples/pkg/sub/scripts/x-gate.mjs"
    (root / gate_js).parent.mkdir(parents=True)
    (root / gate_js).write_text("process.exit(0)\n", encoding="utf-8")
    (root / "benchmarks").mkdir()
    (root / "benchmarks" / "ratchet.py").write_text("print(1)\n", encoding="utf-8")
    (root / "benchmarks" / "lib.sh").write_text("python benchmarks/ratchet.py\n", encoding="utf-8")
    _pkg(root, "examples/pkg/sub", {"verify:x": "node scripts/x-gate.mjs", "chain": "npm run inner",
                                    "inner": "node ./scripts/x-gate.mjs", "test": "node scripts/x-gate.mjs",
                                    "prepack": "node scripts/x-gate.mjs", "pre-y": "true", "y": "true",
                                    "posty": "node scripts/x-gate.mjs"})
    _pkg(root, "examples/pkg", {}, workspaces=["sub"])
    assert _check(root) == []                                          # present but never invoked -> green
    wf = root / ".github" / "workflows" / "release.yml"
    rel_sh = root / "scripts" / "release.sh"
    hdr = ('#!/usr/bin/env bash\nROOT="$(git rev-parse --show-toplevel)"; cd "$ROOT"\n'
           'die() { echo "ABORT: $*" >&2; exit 1; }\npython scripts/verify_a.py\n')
    step = "jobs:\n  j:\n    steps:\n      - name: s\n        working-directory: {wd}\n        run: {run}\n"
    cases = [
        ("wf", step.format(wd="examples/pkg/sub", run="npm run verify:x"), gate_js),       # the r4 blocker shape
        ("wf", step.format(wd="examples/pkg/sub", run="npm test"), gate_js),
        ("wf", step.format(wd="examples/pkg/sub", run="npm run chain"), gate_js),           # npm -> npm -> node
        ("wf", step.format(wd="examples/pkg/sub", run="npm run y"), gate_js),               # the post-script
        ("wf", step.format(wd="examples/pkg", run="npm run verify:x -w sub"), gate_js),     # a workspace
        ("wf", step.format(wd=".", run="npm pack --prefix examples/pkg/sub"), gate_js),     # a lifecycle script
        ("sh", "npm --prefix examples/pkg/sub run verify:x || die x", gate_js),
        ("sh", "( cd examples/pkg/sub && npm run-script verify:x ) || die x", gate_js),
        ("sh", 'bash -c "python benchmarks/ratchet.py" || die x', "benchmarks/ratchet.py"),
        ("sh", "find benchmarks -name '*.py' -exec python benchmarks/ratchet.py {} \\; || die x",
         "benchmarks/ratchet.py"),
        ("sh", 'as_u() { sudo -n -u u env A=1 "$@"; }\nas_u python benchmarks/ratchet.py || die x',
         "benchmarks/ratchet.py"),
        ("sh", "bash <<'EOF'\npython benchmarks/ratchet.py\nEOF", "benchmarks/ratchet.py"),
        ("sh", "source benchmarks/lib.sh", "benchmarks/ratchet.py"),
        ("sh", 'X="python benchmarks/ratchet.py"\neval "$X"', "benchmarks/ratchet.py"),
        ("sh", "timeout 60 xargs -n1 python benchmarks/ratchet.py < /dev/null", "benchmarks/ratchet.py"),
    ]
    for where, text, target in cases:
        if where == "wf":
            wf.write_text(text, encoding="utf-8")
            rel_sh.write_text(hdr, encoding="utf-8")
        else:
            wf.unlink(missing_ok=True)
            rel_sh.write_text(hdr + text + "\n", encoding="utf-8")
        probs = _check(root)
        assert _has(probs, "R3", "INVOKED", target), (text, probs)
        # control: EXEMPT clears it (the sourced lib.sh is itself a terminal of the `source` case)
        ctl = {**SYN_EXEMPT, target: "reason", "benchmarks/lib.sh": "sourced helper"}
        assert not _has(_check(root, exempt=ctl), "R3"), (text, probs)
    wf.unlink(missing_ok=True)
    # a TOOL invocation reached through npm (vitest behind `npm test`) is a terminal too: RED until EXEMPT
    _pkg(root, "examples/pkg/sub", {"test": "vitest run"})
    rel_sh.write_text(hdr + "npm --prefix examples/pkg/sub test || die x\n", encoding="utf-8")
    assert _has(_check(root), "R3", "tool invocation", "run:examples/pkg/sub:vitest run")
    assert _check(root, exempt={**SYN_EXEMPT, "run:examples/pkg/sub:vitest run": "reason"}) == []
    rel_sh.write_text(hdr, encoding="utf-8")
    assert _has(_check(root, exempt={**SYN_EXEMPT, "run:examples/pkg/sub:vitest run": "reason"}),
                "R3", "stale EXEMPT tool entry")                          # an exemption nothing uses is RED


def test_r3b_unresolvable_invocation_is_red_fail_closed(tmp_path):
    # opus r4 B-1: anything the resolver cannot resolve is RED -- never skipped -- unless a reasoned, MATCHED
    # UNRESOLVED_OK waiver names it; a waiver that matches nothing is RED (stale).
    root = _tree(tmp_path)
    _pkg(root, "examples/pkg", {"ok": "true"})
    rel_sh = root / "scripts" / "release.sh"
    hdr = ('#!/usr/bin/env bash\nROOT="$(git rev-parse --show-toplevel)"; cd "$ROOT"\n'
           'die() { echo "ABORT: $*" >&2; exit 1; }\npython scripts/verify_a.py\n')
    for line, why in (("mystery-gate-tool --check || die x", "UNKNOWN command"),
                      ('"$SOME_UNSET_TOOL" run || die x', "DYNAMIC command name"),
                      ("python scripts/does_not_exist.py || die x", "does NOT exist"),
                      ('node "$ELSEWHERE/x.mjs" || die x', "DYNAMIC"),
                      ("npm --prefix examples/pkg run nope || die x", "is NOT defined"),
                      ("npm --prefix examples/pkg run ok -w ghost || die x", "workspace"),
                      ('eval "$UNSET_CMD"', "eval of a DYNAMIC string"),
                      ("python -m some_unknown_module || die x", "neither a repo module")):
        rel_sh.write_text(hdr + line + "\n", encoding="utf-8")
        assert _has(_check(root), "R3", "UNRESOLVED", why), line
    rel_sh.write_text(hdr + "mystery-gate-tool --check || die x\n", encoding="utf-8")
    waiver = {("scripts/release.sh", "mystery-gate-tool"): "reason"}
    assert _check(root, unresolved_ok=waiver) == []                        # the matched waiver clears exactly it
    rel_sh.write_text(hdr, encoding="utf-8")
    assert _has(_check(root, unresolved_ok=waiver), "R3", "stale UNRESOLVED_OK")


def test_cargo_test_row_red_when_release_sh_narrows_it(tmp_path):
    # opus r4 S-1: `cargo test --workspace` (the largest local release gate; it carries the integration-test
    # differentials two EXEMPT reasons rely on) is a registered row. Each narrowing of release.sh -- `--lib`
    # REPLACING the command on one line while another line still spells it, `--workspace --lib`, `-p`,
    # `--exclude`, `--no-run`, `|| true`, the command removed, or the command wrapped in a condition -- is RED.
    row = next(g for g in gr.GATES if g["id"] == "cargo-test")
    assert row["cmd"] == "cargo test --workspace" and row["owns"] == {"release.sh": r"\bcargo\s+test\b"}
    g = [dict(row, entrypoints=["release.sh"], controls=[("test", "tests/t.py::test_ctl")])]
    p3 = 'TESTLOG="$(mktemp)"; cargo test --workspace 2>&1 | tee "$TESTLOG"'
    p6 = '( cd "$MIRROR" || exit 1\n  cargo test --workspace || exit 1\n) || die "scrubbed tree RED"'
    rel = tmp_path / "repo" / "scripts" / "release.sh"

    def probs(phase3: str, phase6: str = p6):
        root = _tree(tmp_path / str(abs(hash(phase3 + phase6))))
        (root / "Cargo.toml").write_text("[workspace]\n", encoding="utf-8")
        (root / "scripts" / "release.sh").write_text(   # set -o pipefail: the real driver's shape (opus r5 status lint)
            '#!/usr/bin/env bash\nset -euo pipefail\nROOT="$(git rev-parse --show-toplevel)"; cd "$ROOT"\nMIRROR="$ROOT/../m"\n'
            'die() { echo "$*"; exit 1; }\n' + phase3 + "\n" + phase6 + "\n", encoding="utf-8")
        return [x for x in _check(root, gates=g) if "[cargo-test]" in x]
    assert probs(p3) == []                                            # GREEN-before (the real release.sh shape)
    for label, variant, needle in (
            ("--lib replaces the phase-3 command", p3.replace("--workspace", "--lib"), "NARROWED"),
            ("--workspace --lib", p3.replace("--workspace", "--workspace --lib"), "'--lib'"),
            ("-p one crate", p3.replace("--workspace", "-p pyths_cli"), "NARROWED"),
            ("--exclude", p3.replace("--workspace", "--workspace --exclude pyths_codegen_js"), "--exclude"),
            ("--no-run", p3.replace("--workspace", "--workspace --no-run"), "--no-run"),
            ("|| true", p3.replace(" 2>&1", " || true 2>&1"), "|| true"),
            ("conditional", 'if [ "${FAST:-0}" != 1 ]; then ' + p3 + "; fi", "CONDITIONALLY")):
        assert _has(probs(variant), "[cargo-test]", needle), (label, probs(variant))
    assert _has(probs("true", phase6="true"), "[cargo-test]", "does NOT run")
    # the REAL release.sh (dev tree) carries the command on both phases, un-narrowed (release.sh is dev-only)
    real = REPO / "scripts" / "release.sh"
    if real.is_file():
        t = real.read_text(encoding="utf-8")
        # opus r5 S-1: Phase 6 pipes the mirror run through tee for the COUNT pin (A.16), still `|| exit 1`;
        # opus r7 B-2: both lines are wrapped `gate cargo-test` (the receipt at the gate's success point)
        assert p3.replace("cargo test", "gate cargo-test cargo test") in t \
            and 'gate cargo-test cargo test --workspace 2>&1 | tee "$MTESTLOG" || exit 1' in t
        assert '[ "$TESTS" -eq "$EXPECTED_TESTS" ] || die' in t and "scripts/expected_counts.json" in t


def test_drift_point_of_use_refuses_inrun_declare_and_conditional_gate_lines(tmp_path):
    # opus r4 S-2, the sibling bypass paths of the committed-baseline guard:
    #  (a) an in-run `drift_check.py --declare --ack-* / --accept-*` line -- in release.sh OR any script it reaches
    #      -- is RED (ARGV rule, the class not the site), and a drift CHECK line without the point-of-use flag is RED;
    #  (b) a gate line nested under a condition (the reviewer's `if [ "${RELEASE_TRUST_BASELINE:-0}" != 1 ]` wrapper)
    #      is RED unless that exact condition is a reasoned COND_OK;
    #  (c) the point-of-use property itself is drilled (drift-baseline-point-of-use: the REAL Phase-4b line in a git
    #      repo -> RED on an uncommitted baseline; the flag dropped -> VACUOUS) -- so a conditional Phase-0 guard
    #      no longer opens the hole: the drill extracts ONLY the Phase-4b line.
    root = _tree(tmp_path)
    kg = root / "tools" / "compiler_kg"
    kg.mkdir(parents=True)
    (kg / "drift_check.py").write_text("print('stub')\n", encoding="utf-8")
    ex = {**SYN_EXEMPT, "tools/compiler_kg/drift_check.py": "synthetic stub"}
    rel_sh = root / "scripts" / "release.sh"
    hdr = ('#!/usr/bin/env bash\nROOT="$(git rev-parse --show-toplevel)"; cd "$ROOT"\nORACLE="py -3.14"\n'
           'die() { echo "ABORT: $*" >&2; exit 1; }\npython scripts/verify_a.py\n')
    ok_line = '$ORACLE tools/compiler_kg/drift_check.py --require-committed-baseline --repo "$ROOT" || die x\n'
    rel_sh.write_text(hdr + ok_line, encoding="utf-8")
    assert _check(root, exempt=ex) == []                               # GREEN-before
    redeclare = "$ORACLE tools/compiler_kg/drift_check.py --declare --ack-new-kind K --ack-under-watched\n"
    rel_sh.write_text(hdr + redeclare + ok_line, encoding="utf-8")
    assert _has(_check(root, exempt=ex), "R2", "drift_check.py", "FORBIDDEN", "--declare", "--ack-")
    (root / "scripts" / "redeclare.sh").write_text(redeclare.replace("$ORACLE", "python"), encoding="utf-8")
    rel_sh.write_text(hdr + "bash scripts/redeclare.sh\n" + ok_line, encoding="utf-8")   # via an indirection
    assert _has(_check(root, exempt={**ex, "scripts/redeclare.sh": "x"}), "R2", "FORBIDDEN", "redeclare.sh")
    rel_sh.write_text(hdr + ok_line.replace("--require-committed-baseline ", ""), encoding="utf-8")
    assert _has(_check(root, exempt=ex), "R2", "WITHOUT the required flag", "--require-committed-baseline")
    # (b) a conditional wrapper around a registered gate line -> RED; the exact reasoned condition -> green
    wrapped = 'if [ "${RELEASE_TRUST_BASELINE:-0}" != 1 ]; then\n  python scripts/verify_a.py\nfi\n'
    rel_sh.write_text(hdr.replace("python scripts/verify_a.py\n", "") + wrapped, encoding="utf-8")
    assert _has(_check(root), "R2", "[a]", "CONDITIONALLY", "RELEASE_TRUST_BASELINE")
    for form in ('[ -n "${X:-}" ] && python scripts/verify_a.py\n',
                 'case "$M" in\n  full) python scripts/verify_a.py ;;\nesac\n',
                 'if true; then :; else python scripts/verify_a.py; fi\n',
                 '[ -z "$Y" ] || ( python scripts/verify_a.py )\n'):
        rel_sh.write_text(hdr.replace("python scripts/verify_a.py\n", "") + form, encoding="utf-8")
        assert _has(_check(root), "R2", "[a]", "CONDITIONALLY"), form
    rel_sh.write_text(hdr.replace("python scripts/verify_a.py\n", "") + wrapped, encoding="utf-8")
    ok = {("a", "release.sh"): {"[ ${RELEASE_TRUST_BASELINE:-0} != 1 ]": "reason"}}
    assert not _has(_check(root, cond_ok=ok), "R2")                      # control: the reasoned condition
    rel_sh.write_text(hdr + "( cd scripts && python verify_a.py ) || die x\n", encoding="utf-8")
    assert not _has(_check(root), "R2", "CONDITIONALLY")                # `cd X && gate` is not a condition
    # (c) the real drill exists, is dev-scoped, pins its reason, and carries the flag-dropped vacuity twin
    d = gr.DRILLS["drift-baseline-point-of-use"]
    assert d.scope == "dev" and "has UNCOMMITTED changes" in d.expect and d.twins
    real = REPO / "scripts" / "release.sh"
    if real.is_file():
        line = gr._extract_drift_line(REPO)
        assert "--require-committed-baseline" in line
        # a Phase-0 guard wrapped in the reviewer's condition leaves the drilled Phase-4b line untouched
        t = real.read_text(encoding="utf-8")
        guard = next(ln for ln in t.splitlines() if ln.startswith(("git diff --quiet HEAD -- tools/compiler_kg/", "gate drift-baseline-committed git diff --quiet HEAD -- tools/compiler_kg/")))
        r2 = tmp_path / "wrapped"
        (r2 / "scripts").mkdir(parents=True)
        (r2 / "scripts" / "release.sh").write_text(
            t.replace(guard, 'if [ "${RELEASE_TRUST_BASELINE:-0}" != 1 ]; then ' + guard), encoding="utf-8")
        assert gr._extract_drift_line(r2) == line


# ====================================================================================================== opus r5
def test_status_binding_lint_red_on_each_escape_form(tmp_path):
    # opus r5 B-1 (the cheap STATIC lint; `inject` is the runtime authority): a gate line whose EXIT STATUS is not
    # bound to the driver's -- `|| :`, `|| echo`, `if G; then`, `! G`, `G &`, a `set +e` region, a function body
    # (called under a condition or never), the left of `&&`, a non-last member of a `( ... ) ||` group, a `|| die`
    # whose die() does not exit non-zero -- is RED; the fail-closed spellings stay green.
    root = _tree(tmp_path)
    rel_sh = root / "scripts" / "release.sh"
    hdr = ('#!/usr/bin/env bash\nset -euo pipefail\nROOT="$(git rev-parse --show-toplevel)"; cd "$ROOT"\n'
           'die() { echo "ABORT: $*" >&2; exit 1; }\nfail() { echo "$1" >&2; exit 1; }\n')
    G = "python scripts/verify_a.py"
    red = {
        "|| :": (f"{G} || :", "handler"),
        "|| echo": (f'{G} || echo "WARN: tracked in #999"', "handler"),
        "|| true": (f"{G} || true", "handler"),
        "|| exit 0": (f"{G} || exit 0", "handler"),
        "if G": (f"if {G}; then :; fi", "CONDITION"),
        "while G": (f"while {G}; do break; done", "CONDITION"),
        "! G": (f"! {G} || die x", "negated"),
        "G &": (f"{G} &\nwait", "backgrounded"),
        "set +e": (f"set +e\n{G}\nset -e", "set +e"),
        "set +o errexit": (f"set +o errexit\n{G}\nset -o errexit", "set +e"),
        "uncalled fn": (f"iron() {{ {G} || die x; }}", "function"),
        "fn under if": (f"iron() {{ {G} || die x; }}\nif [ \"${{SKIP:-0}}\" != 1 ]; then iron; fi", "function"),
        "function kw": (f"function iron {{\n  {G}\n}}\niron", "function"),
        "lhs of &&": (f"{G} && echo ok", "LEFT side of `&&`"),
        "group non-last": (f"( {G}; echo done ) || die x", "non-last"),
        "group || echo": (f"( {G} ) || echo skipped", "handler"),
        "group && ": (f"( {G} ) && echo ok", "`( ... ) &&`"),
        "die without exit": (f"{G} || die x", "handler"),
    }
    for name, (form, needle) in red.items():
        text = hdr + form + "\n"
        if name == "die without exit":
            text = text.replace('die() { echo "ABORT: $*" >&2; exit 1; }', 'die() { echo "ABORT: $*" >&2; }')
        rel_sh.write_text(text, encoding="utf-8")
        probs = _check(root)
        assert _has(probs, "R2", "[a]", "EXIT STATUS UNBOUND", needle), (name, probs)
    green = [f"{G}", f"{G} || die x", f"{G} || fail x", f"{G} || exit 1", f"{G} || exit 2",
             f"{G} || {{ echo red; exit 1; }}", f"{G} 2>&1 | tee log.txt", f"{G} 2>&1 | tee log.txt || die x",
             f"( cd scripts && python verify_a.py ) || die x", f"( cd scripts\n  python verify_a.py ) || die x",
             f"( cd scripts || exit 1\n  python verify_a.py || exit 1\n  echo done ) || die x",
             f"for f in a b; do {G}; done"]
    for form in green:
        rel_sh.write_text(hdr + form + "\n", encoding="utf-8")
        probs = _check(root)
        assert not _has(probs, "R2", "[a]", "EXIT STATUS UNBOUND"), (form, probs)
    # a pipe without pipefail is unbound
    rel_sh.write_text(hdr.replace("set -euo pipefail", "set -eu") + f"{G} | tee log.txt\n", encoding="utf-8")
    assert _has(_check(root), "R2", "[a]", "EXIT STATUS UNBOUND", "pipefail")
    # a workflow `run:` body is shell too: the same lint applies to a YAML entrypoint
    g = _gates(entrypoints=["ci.yml"])
    ci = root / ".github" / "workflows" / "ci.yml"
    ci.write_text("jobs:\n  j:\n    steps:\n      - run: python scripts/verify_a.py || echo warn\n", encoding="utf-8")
    assert _has(_check(root, gates=g), "R2", "[a]", "EXIT STATUS UNBOUND")
    ci.write_text("jobs:\n  j:\n    steps:\n      - run: python scripts/verify_a.py\n", encoding="utf-8")
    assert not _has(_check(root, gates=g), "R2", "[a]", "EXIT STATUS UNBOUND")
    # a reasoned COND_OK for a status marker is honoured (and a stale one is RED)
    rel_sh.write_text(hdr + f"set +e\n{G}\nset -e\n", encoding="utf-8")
    ok = {("a", "release.sh"): {"set +e": "reason"}}
    assert not _has(_check(root, cond_ok=ok), "R2", "[a]", "EXIT STATUS UNBOUND")
    rel_sh.write_text(hdr + f"{G}\n", encoding="utf-8")
    assert _has(_check(root, cond_ok=ok), "R2", "stale COND_OK")
    # the real drivers are clean under the lint (release.sh is dev-only)
    if (REPO / "scripts" / "release.sh").is_file():
        assert not [p for p in gr.check(REPO, "dev") if "EXIT STATUS UNBOUND" in p]


def test_resolver_follows_local_uses_and_fails_closed_on_remote_or_missing(tmp_path):
    # opus r5 S-2: a step `uses: ./.github/actions/x` (local composite action) and a job `uses:
    # ./.github/workflows/x.yml` (local reusable workflow) are FOLLOWED -- a gate reachable only through them is RED
    # until registered/EXEMPT; a missing local action / a remote job-level reusable workflow is UNRESOLVED (RED).
    root = _tree(tmp_path)
    gate = "examples/newgate/gate.mjs"
    (root / gate).parent.mkdir(parents=True)
    (root / gate).write_text("process.exit(0)\n", encoding="utf-8")
    act = root / ".github" / "actions" / "iron"
    act.mkdir(parents=True)
    act_yml = act / "action.yml"
    act_yml.write_text("runs:\n  using: composite\n  steps:\n    - run: node examples/newgate/gate.mjs\n      shell: bash\n",
                       encoding="utf-8")
    ci = root / ".github" / "workflows" / "ci.yml"
    ci.write_text("jobs:\n  j:\n    steps:\n      - uses: actions/checkout@v4\n      - uses: ./.github/actions/iron\n",
                  encoding="utf-8")
    assert _has(_check(root), "R3", "INVOKED", gate, "actions/iron")
    assert not _has(_check(root, exempt={**SYN_EXEMPT, gate: "r"}), "R3")
    (root / ".github" / "workflows" / "extra.yml").write_text(
        "on: workflow_call\njobs:\n  x:\n    steps:\n      - run: node examples/newgate/gate.mjs\n", encoding="utf-8")
    ci.write_text("jobs:\n  j:\n    uses: ./.github/workflows/extra.yml\n", encoding="utf-8")
    assert _has(_check(root), "R3", "INVOKED", gate, "extra.yml")
    ci.write_text("jobs:\n  j:\n    uses: ./.github/actions/ghost\n", encoding="utf-8")
    assert _has(_check(root), "R3", "UNRESOLVED", "does NOT exist")
    act_yml.write_text("runs:\n  using: node20\n  main: index.js\n", encoding="utf-8")
    ci.write_text("jobs:\n  j:\n    steps:\n      - uses: ./.github/actions/iron\n", encoding="utf-8")
    assert _has(_check(root), "R3", "UNRESOLVED", "not a composite action")
    ci.write_text("jobs:\n  j:\n    uses: someone/else/.github/workflows/x.yml@v1\n", encoding="utf-8")
    assert _has(_check(root), "R3", "UNRESOLVED", "REMOTE reusable workflow")


def test_literal_spawn_terminals_and_executing_utilities_are_red(tmp_path):
    # opus r5 S-2 / N-1: a Python/node terminal that can spawn (it imports subprocess) and names an EXISTING RUNNABLE
    # repo script by string literal -- even under examples/ -- makes that script a terminal (RED until registered/
    # EXEMPT); a library module named by literal is data, not an invocation. `trap` is followed like eval; awk
    # `system(`, sed `e` and a git `!` alias are UNRESOLVED (fail closed).
    root = _tree(tmp_path)
    gate = "examples/newgate/gate.mjs"
    (root / gate).parent.mkdir(parents=True)
    (root / gate).write_text("process.exit(0)\n", encoding="utf-8")
    (root / "examples" / "newgate" / "lib.js").write_text("export const x = 1;\n", encoding="utf-8")
    va = root / "scripts" / "verify_a.py"
    va.write_text('import subprocess\n"""see examples/newgate/lib.js"""\n'
                  'subprocess.call(["node", "examples/newgate/gate.mjs"])\nopen("examples/newgate/lib.js")\n', encoding="utf-8")
    probs = _check(root)
    assert _has(probs, "R3", "INVOKED", gate, "(literal)"), probs
    assert not _has(probs, "lib.js")                                       # data named by literal is not a terminal
    assert not _has(_check(root, exempt={**SYN_EXEMPT, gate: "r"}), "R3")
    va.write_text('print("nothing is run here")\nx = "examples/newgate/gate.mjs"\n', encoding="utf-8")
    assert not _has(_check(root), "R3", gate)                              # a non-spawning file's literal is data
    va.write_text("print('gate a')\n", encoding="utf-8")
    rel_sh = root / "scripts" / "release.sh"
    hdr = ('#!/usr/bin/env bash\nROOT="$(git rev-parse --show-toplevel)"; cd "$ROOT"\n'
           'die() { echo "ABORT: $*" >&2; exit 1; }\npython scripts/verify_a.py\n')
    rel_sh.write_text(hdr + "trap 'node examples/newgate/gate.mjs || exit 1' EXIT\n", encoding="utf-8")
    assert _has(_check(root), "R3", "INVOKED", gate, "trap")
    for line, why in (("awk 'BEGIN{exit system(\"node examples/newgate/gate.mjs\")}'", "awk `system("),
                      ("echo 'node examples/newgate/gate.mjs' | sed e", "sed `e`"),
                      ("git -c alias.g='!node examples/newgate/gate.mjs' g", "git alias")):
        rel_sh.write_text(hdr + line + "\n", encoding="utf-8")
        assert _has(_check(root), "R3", "UNRESOLVED", why), line
    rel_sh.write_text(hdr + "sed -i 's#a#b#g' README.md\nawk '{s+=$1} END{print s}' f\ngit -c core.autocrlf=false status\n",
                      encoding="utf-8")
    assert not _has(_check(root), "R3", "UNRESOLVED")                       # the ordinary spellings stay green


def test_argv_abbreviations_are_rejected_by_rule_bearing_scripts():
    # opus r5 S-3: argparse abbreviations (`--no-anc`, `--base`, `--decl`, `--on`) would evade the exact-token forbids
    # of ARGV_RULES / FORBID_GLOBAL -- every rule-bearing script refuses them (allow_abbrev=False). Tree-kind aware
    # (opus r7 B-1): a script the scrub strips is absent from the public tree -- absent BECAUSE stripped, never
    # silently skipped for another reason.
    ran = 0
    for script, flag in (("tools/compiler_kg/drift_check.py", "--no-anc"), ("tools/compiler_kg/drift_check.py", "--decl"),
                         ("scripts/pretag_gate.py", "--on"), ("scripts/gate_registry.py", "--tre"),
                         ("scripts/gate_receipts.py", "--driv"),
                         # (main 4c9c2a7f: the generic harness replaced run_autotester.py; its usage exit is 64, req 8.6)
                         ("tests/conformance/harness.py", "--on")):
        if not (REPO / script).is_file():
            assert gr.tree_kind(REPO) == "public" and gr.stripped(REPO, script), script
            continue
        argv = [sys.executable, str(REPO / script)]
        if "gate_registry" in script:
            argv += ["check", flag, "dev"]
        elif "gate_receipts" in script:
            argv += ["expect", "--driver", "release.sh", flag, "x"]
        elif "pretag" in script:
            argv += ["v0.0.1", flag, "workflows"]
        elif "harness" in script:
            argv += ["autotester", flag, "x"]
        else:
            argv += [flag]
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120, cwd=str(REPO))
        want_rc = 64 if "harness" in script else 2
        assert r.returncode == want_rc and "unrecognized arguments" in r.stderr, (script, flag, r.returncode, r.stderr[-300:])
        ran += 1
    assert ran >= 4


def test_verify_psc_drill_pins_the_full_pair_count():
    # opus r5 N-3: the Iron-Rule drill copies EVERY committed .psc/.ps pair and pins N/N (green) and N-1/N (red), with
    # N from `git ls-files`; a gate whose glob is narrowed to one pair is caught by its GREEN-BEFORE (vacuity twin).
    d = gr.DRILLS["verify-psc-iron-rule"]
    assert d.green_expect and any("glob narrowed" in name for name, _ in d.twins)
    pairs = gr._psc_pairs(REPO)
    assert len(pairs) >= 9 and all(p.startswith("examples/clones/shared/") for p in pairs)
    tmp = Path(tempfile.mkdtemp(prefix="psc-"))
    try:
        d.setup(REPO, tmp)
        n = len(pairs)
        assert gr._green_expects(d) == (f"{n}/{n} .psc round-trip OK",)
        assert f"{n - 1}/{n} .psc round-trip OK" in gr._expects(d)
        assert sum(1 for _ in (tmp / "examples/clones/shared").rglob("*.psc")) == n
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_fault_injection_green_dual_failure_names_the_drivers_own_cause():
    # #570: the drill's summary prints only a problem's FIRST line. A bare "the unfaulted driver exited 1:" (cause
    # 170 lines below, behind a by-design RED pretag row) was read as "EMPTY captured driver output". SPOTs on the
    # real output shapes; the paired control is the pre-#570 message, whose first line names no cause.
    import gate_fault_injection as fi
    pretag = ("==================== Phase 3b — pip-wheel pre-tag gate ====================\n"
              "-------------------- branded-gate: paired negative controls (each must go RED) --------------------\n"
              "pretag_gate: RED (1 gate(s)) -- do NOT tag v0.2.9:\n"
              "  [no-frozen-arm] frozen quarantine file exists: crates/x_frozen.rs\n"
              "[layout] GREEN\nABORT: pip-wheel pre-tag gate RED — do not tag\n"
              "GATE-RECEIPTS: driver release.sh exited 1 -- receipts not verified (the run is RED already)\n")
    why = fi.driver_failure(pretag)
    assert why.startswith("ABORT: pip-wheel pre-tag gate RED") and "[no-frozen-arm] frozen quarantine" in why, why
    assert "each must go RED" not in why and "GATE-RECEIPTS" not in why, why     # headers / the trailer are not causes
    assert fi.driver_failure("") == "(no output)"
    assert fi.driver_failure("GATE-RECEIPTS: driver x exited 1\n") == "(no output)"   # the trailer alone: no output
    assert fi.driver_failure("step 1\nstep 2 died quietly\n") == "step 2 died quietly"
    spec = fi.DRIVERS["release.sh"]
    probs, _ = fi.green_verdict(spec, fi.Run(1, pretag, [], 0, 0, 1.0), [])
    first = probs[0].splitlines()[0]
    assert "exited 1" in first and "[no-frozen-arm]" in first, first
    # paired control: the pre-#570 first line carried no cause -- this assertion is what goes RED on it
    old_first = f"[{spec.ep}] GREEN dual FAILED: the unfaulted driver exited 1:"
    assert "[no-frozen-arm]" not in old_first


def test_fault_injection_pairs_are_derived_from_the_resolver():
    # opus r5 B-1: the (gate, driver) pairs the runtime drill runs come from the TRANSITIVE resolver (never a hand
    # list) -- a gate reached through lean_gate.sh is a release.sh pair, the cargo-test row carries the count fault,
    # a Python driver's pairs come from its entrypoints, and a driver that reaches a file with a DIFFERENT command
    # (pre-push runs `axiom_footprint.py check`, never `gate`) does not get the other row's pair. Tree-kind aware
    # (opus r7 B-1): release.sh is stripped from the public tree, so its pairs exist on the dev tree only.
    import gate_fault_injection as fi
    pairs = {(p.gate, p.driver): p for p in fi.derive_pairs(REPO)}
    dev = gr.tree_kind(REPO) == "dev"
    assert dev == (REPO / "scripts" / "release.sh").is_file() and gr.stripped(REPO, "scripts/release.sh")
    public_keys = (("gen-dict-data", "lean_gate.sh"), ("whole-tree-axiom-pin", "lean_gate.sh"),
                   ("prepare-payloads", "pip_suite_gate.sh"), ("pip-suite-pytest", "pip_suite_gate.sh"),
                   ("formalization-sync", "pre-push"), ("guard-tag-version", "pretag_gate.py"),
                   ("verify-wheel-license", "pretag_gate.py"),
                   # opus r7 B-2: the receipt verifier is reached from every shell driver through the sourced library
                   ("gate-receipts", "lean_gate.sh"), ("gate-receipts", "pip_suite_gate.sh"), ("gate-receipts", "pre-push"))
    dev_keys = (("gate-registry", "release.sh"), ("gate-fault-injection", "release.sh"), ("lean-gate", "release.sh"),
                ("gen-dict-data", "release.sh"), ("pip-suite", "release.sh"), ("drift-baseline-committed", "release.sh"),
                ("drift-gate", "release.sh"), ("public-scrub-safety", "release.sh"), ("cargo-test", "release.sh"),
                ("gate-receipts", "release.sh"))
    for key in public_keys:
        assert key in pairs, key
    for key in dev_keys:
        assert (key in pairs) == dev, key
    assert not any(k[1] == "release.sh" for k in pairs) or dev
    # the runtime needle of a row whose static cmd spells a shell variable (opus r7: `-m pytest $PYTEST_PATHS`)
    assert pairs[("pip-suite-pytest", "pip_suite_gate.sh")].needle == "pytest tests/pythscribe"
    # the site is the FIRST line of the logical command carrying `gate pip-suite-pytest` (bash's BASH_LINENO for a
    # `\`-continued command, and the resolver's spelling) -- derived, not a hard-coded line number
    pls = (REPO / "scripts/pip_suite_gate.sh").read_text(encoding="utf-8").splitlines()
    pl = next(i for i, ln in enumerate(pls, 1) if ln.startswith("gate pip-suite-pytest "))
    while pl > 1 and pls[pl - 2].rstrip().endswith("\\"):
        pl -= 1
    assert pairs[("pip-suite-pytest", "pip_suite_gate.sh")].sites == (f"scripts/pip_suite_gate.sh:{pl}",)
    # the evidence record's gates (r8): evidence-gate is wired into all three shell drivers
    for key in (("evidence-gate", "pip_suite_gate.sh"), ("evidence-gate", "pre-push")):
        assert key in pairs, key
    for key in (("evidence-gate", "release.sh"), ("mirror-gate", "release.sh"), ("ruleset-check", "release.sh"),
                ("release-drills", "release.sh")):
        assert (key in pairs) == dev, key
    assert ("axiom-footprint", "pre-push") not in pairs and ("pretag", "pip_suite_gate.sh") not in pairs
    # opus r6 S-1 / r7: registered rows carry their static SITES (unconditional) and cond_sites (conditional);
    # EXEMPT terminals are drilled by occurrence (no site)
    fl = next(i for i, ln in enumerate((REPO / ".githooks/pre-push").read_text(encoding="utf-8").splitlines(), 1)
              if "gate formalization-sync " in ln and not ln.lstrip().startswith("#"))          # derived (main's evidence step 0 moved it; r8)
    assert pairs[("formalization-sync", "pre-push")].sites == () and pairs[("formalization-sync", "pre-push")].cond_sites == (f".githooks/pre-push:{fl}",)
    if dev:
        assert pairs[("cargo-test", "release.sh")].faults == ("exit", "count")
        assert len(pairs[("doc-numbers", "release.sh")].sites) == 1
        # both cargo-test lines are conditional, and the ONE thing that excuses either is the fast path's public-ci skip
        assert pairs[("cargo-test", "release.sh")].sites == () and len(pairs[("cargo-test", "release.sh")].cond_sites) == 2
        ct = [s for s in gr.load_manifest(REPO)["drivers"]["release.sh"]["sites"] if s["gate"] == "cargo-test" and s.get("kind") != "skip"]
        assert [s.get("excused_by") for s in ct] == [["public-ci"], ["public-ci"]], ct
        assert len(pairs[("gate-registry", "release.sh")].sites) == 1
        assert all(s.startswith("scripts/lean_gate.sh:") for s in pairs[("gen-dict-data", "release.sh")].sites) \
            and pairs[("gen-dict-data", "release.sh")].sites
        assert pairs[("pip-suite", "release.sh")].sites == () and pairs[("pip-suite", "release.sh")].cond_sites
    assert not any(p.dead for p in pairs.values())
    # every registered row with a local-driver entrypoint is drilled somewhere (on the tree that holds the driver):
    # by a pair of its own, or -- a row that `rides` a host's gate line (registry field; R2 RIDES validates it) -- as a
    # RIDER of the host's pairs, which derive_pairs attaches (the test reads the pairs, never the registry field)
    local = set(fi.DRIVERS)

    def drilled(gid: str, ps: dict) -> bool:
        return any(k[0] == gid or gid in p.riders for k, p in ps.items())
    for g in gr.GATES:
        eps = {e for e in set(g["entrypoints"]) & local if (REPO / gr.EP[e]).is_file()}
        if eps and not any(gr.EP.get(d) in g["files"] for d in local):
            assert drilled(g["id"], pairs), g["id"]
    # the a7a operability runner has no gate line: it rides the ONE pip-suite pytest line (D-6); so do the four A.4
    # A4-0 gates (tests/pythscribe/strings: V-A4-0 / V-A4-9 / V-A4-14 / V-A4-15), the A4-R boundary, A4-F format and
    # A4-E engine lane gates, the #jsrt / #jstmp namespace gates, and the MU3 3.1/3.2 admission gate (H5: the user,
    # 2026-10-30)
    assert pairs[("pip-suite-pytest", "pip_suite_gate.sh")].riders == (
        "a4-identical-emission", "a4-routing-marker", "a4-string-harness", "a4-version-intersection",
        "a4e-engine-str-lanes", "a4f-format-codec", "a4r-boundary", "a7a-operability",
        "e1r3-edge-sweep",  # RELPREP1: E1 r5 (owner-signed row, 2026-11-06) rides pip-suite-pytest; the pin was stale
        "jsrt-reserved-namespace", "jstmp-temp-namespace", "mu3-admission",
        "two-host-chicory")  # the two-host engine gate rides the pip-suite pytest line too
    # linc3 (6e7cea63d, owner-approved H5 rows): the LINC compile-time gate rides the cargo-test line
    if dev:
        assert pairs[("cargo-test", "release.sh")].riders == ("linc-compile",)
    assert not any(p.riders for k, p in pairs.items() if k[0] not in ("pip-suite-pytest", "cargo-test"))
    # mutation: the same registry without the `rides` field -> derive_pairs drills no a7a pair -> the loop above is RED
    unridden = [dict(g, rides=None) if g["id"] == "a7a-operability" else g for g in gr.GATES]
    assert not drilled("a7a-operability", {(p.gate, p.driver): p for p in fi.derive_pairs(REPO, unridden)})
    # r13 mutation: the pairs are the DECLARED manifest's -- a site dropped from the declaration is no longer drilled
    m = gr.load_manifest(REPO)
    m["drivers"]["pre-push"]["sites"] = [x for x in m["drivers"]["pre-push"]["sites"] if x["gate"] != "evidence-gate"]
    assert ("evidence-gate", "pre-push") not in {(p.gate, p.driver) for p in fi.derive_pairs(REPO, manifest=m)}


SYN_RELEASE_GATES = [
    gr._gate("a", ["scripts/verify_a.py"], "scripts/verify_a.py", ["release.sh"], [("test", "t::t")]),
    gr._gate("gate-registry", ["scripts/gate_registry.py"], "scripts/gate_registry.py check", ["release.sh"], [("test", "t::t")]),
    gr._gate("cargo-test", ["Cargo.toml"], "cargo test --workspace", ["release.sh"], [("test", "t::t")],
             count={"re": r"test result: ok\. (\d+) passed", "pin": "cargo_test_workspace"}),
    gr._gate("pip-suite", ["scripts/pip_suite_gate.sh"], "scripts/pip_suite_gate.sh", ["release.sh"], [("test", "t::t")]),
    gr._gate("gate-receipts", ["scripts/gate_receipts.py", "scripts/gate_lib.sh"], "scripts/gate_receipts.py verify", [], [("test", "t::t")]),
]
# opus r10 N-1/N-2: the Phase-5b emission shape -- a Phase-3-style ratchet loop, then the emission loop whose rc is
# CAPTURED and judged by the exit table; `3)` writes the per-INSTANCE `oracle-error` skip via the REAL gate_skip line
SYN_EMIT_LOOPS = ('CORPORA="$(python -E -s -S -m tools.evidence.core subjects conformance-harness)" || die "no corpora"\n'
                  'for c in $CORPORA; do\n'
                  '  gate h@"$c" python scripts/verify_h.py "$c" || die "h ratchet RED: $c"\n'
                  'done\n'
                  'for c in $CORPORA; do\n'
                  '  set +e\n'
                  '  gate h@"$c" python scripts/verify_h.py "$c" --emit-evidence\n'
                  '  rc=$?\n'
                  '  set -e\n'
                  '  case "$rc" in\n'
                  '    0) ;;\n'
                  '    3) echo "WARN: no $c record (oracle_error)"\n'
                  '       gate_skip h@"$c" oracle-error ;;\n'
                  '    *) die "h $c --emit-evidence exited $rc" ;;\n'
                  '  esac\n'
                  'done\n')
# B's emission exits 3 (oracle_error); H_RATCHET_RC3=1 makes B's RATCHET exit 3 too (the misplaced-skip mutant)
SYN_EMIT_H = ("import os, sys\nprint('h', ' '.join(sys.argv[1:]))\n"
              "if sys.argv[1] == 'B' and ('--emit-evidence' in sys.argv or os.environ.get('H_RATCHET_RC3') == '1'):\n"
              "    sys.exit(3)\n")
SYN_ORACLE_ERROR_RULE = {"oracle-error": {"why": "t", "env": None, "covers": [], "sites": ["--emit-evidence"], "rc": "3"}}


def test_oracle_error_skip_end_to_end_under_the_runner(tmp_path):
    # opus r10 N-1 (RED at 9033a985: the skip receipt, sited at the gate_skip line, was EXTRA -> the emission site
    # MISSING B) + N-2 (the skip must carry the library-OBSERVED exit 3 of that same gate@instance run). Driven through
    # the real gate_lib.sh runner + gate_receipts verify; GREEN only via the real `3)` gate_skip line.
    root = _synthetic_corpora_repo(tmp_path, SYN_EMIT_LOOPS, SYN_EMIT_H, SYN_ORACLE_ERROR_RULE)
    rel = root / "scripts" / "release.sh"
    body = rel.read_text(encoding="utf-8")
    stubs = _mini_stubs(tmp_path)
    r = _run_synthetic(root, stubs)
    assert r.returncode == 0 and rcp.PASS_LINE in r.stdout and "h B --emit-evidence" in r.stdout, r.stdout + r.stderr
    assert "h@B SKIPPED (oracle-error, observed exit 3)" in r.stdout and "WARN: no B record" in r.stdout, r.stdout

    def red(text: str, env: dict | None = None, want: str = "") -> str:
        rel.write_text(text, encoding="utf-8", newline="\n")
        r = _run_synthetic(root, stubs, env)
        rel.write_text(body, encoding="utf-8", newline="\n")
        assert r.returncode != 0 and rcp.PASS_LINE not in r.stdout, r.stdout + r.stderr
        assert want in r.stderr, r.stderr
        return r.stderr
    # no skip in the `3)` arm: B's emission leaves neither a PASS nor a skip -> MISSING instance B
    red(body.replace('       gate_skip h@"$c" oracle-error ;;\n', '       : ;;\n'), want="instance B")
    # N-2: an UNCONDITIONAL skip (no observed exit 3) that drops A's emission -> RED (rc is not the observed 3)
    uncond = body.replace('  set +e\n', '  [ "$c" != A ] || { gate_skip h@"$c" oracle-error; continue; }\n  set +e\n', 1)
    assert uncond != body
    red(uncond, want="rc=''")
    # N-2: the skip written in the `0)` arm (the gate PASSED: observed rc 0) -> RED
    red(body.replace('    0) ;;\n', '    0) gate_skip h@"$c" oracle-error ;;\n'), want="rc='0'")
    # the site filter: a skip placed at the RATCHET loop (exit 3 observed there) never excuses the ratchet site
    ratchet = body.replace('|| die "h ratchet RED: $c"',
                           '|| { [ $? = 3 ] || die "h ratchet RED: $c"; gate_skip h@"$c" oracle-error; }')
    assert ratchet != body
    red(ratchet, {"H_RATCHET_RC3": "1"}, want="instance B")


# scripts/gate_registry.py of the synthetic tree: the REAL module (loaded by path) with the synthetic rows swapped in,
# so the receipt verifier the runner spawns (`python scripts/gate_receipts.py verify`) derives the synthetic expectations
REGISTRY_SHIM = """import importlib.util, json, sys
from pathlib import Path
_spec = importlib.util.spec_from_file_location("_gate_registry_real", %s)
_m = importlib.util.module_from_spec(_spec); sys.modules["_gate_registry_real"] = _m; _spec.loader.exec_module(_m)
globals().update({k: v for k, v in vars(_m).items() if not k.startswith("__")})
REPO = Path(__file__).resolve().parents[1]
GATES = json.loads(%s)
"""
SYN_RELEASE_SH = (
    RECEIPT_HDR
    + 'ROOT="$(git rev-parse --show-toplevel)"; cd "$ROOT"\n'
    'ORACLE="py -3.14"\ndie() { echo "ABORT: $*" >&2; exit 1; }\n'
    '[ "$(git rev-parse --abbrev-ref HEAD)" = "main" ] || die "not on main"\n'
    'gate a python scripts/verify_a.py || die "gate a RED"\n'
    'gate gate-registry $ORACLE scripts/gate_registry.py check --tree dev || die "gate registry RED"\n'
    'TESTLOG="$(mktemp)"; gate cargo-test cargo test --workspace 2>&1 | tee "$TESTLOG"\n'
    "TESTS=\"$(grep -oE 'test result: ok\\. [0-9]+ passed' \"$TESTLOG\" | grep -oE '[0-9]+' | awk '{s+=$1} END{print s}')\"\n"
    'case "$(uname -s)" in Linux) PIN_OS=linux ;; Darwin) PIN_OS=macos ;; *) PIN_OS=windows ;; esac\n'
    "EXPECTED_TESTS=\"$({ grep -oE \"\\\"$PIN_OS\\\"[[:space:]]*:[[:space:]]*[0-9]+\" scripts/expected_counts.json || true; } | { grep -oE '[0-9]+$' || true; })\"\n"
    '[ "$TESTS" -eq "$EXPECTED_TESTS" ] || die "count $TESTS != $EXPECTED_TESTS"\n'
    'if [ "${PIP_GATE_DEFER:-0}" = "1" ]; then\n'
    '  gate_skip pip-suite PIP_GATE_DEFER\n'
    'else\n'
    '  gate pip-suite bash scripts/pip_suite_gate.sh || die "pip suite RED"\n'
    'fi\n'
    'if [ "${PIP_GATE_DEFER:-0}" = "1" ]; then echo "gates GREEN EXCEPT DEFERRED: the pip suite -- NOT release-authorizing"; '
    'else echo "gates GREEN. Publish withheld"; fi\n')
SYN_GATE_LINE = 'gate gate-registry $ORACLE scripts/gate_registry.py check --tree dev || die "gate registry RED"'
SYN_GATE = "gate gate-registry $ORACLE scripts/gate_registry.py check --tree dev"

SYN_SKIPS = {"release.sh": {"pip-suite": {"PIP_GATE_DEFER": {"why": "t", "env": ["PIP_GATE_DEFER", "1"], "rc": None,
                                                             "covers": ["scripts/pip_suite_gate.sh"]}}}}
SYN_DRIVER_FILES = {"release.sh": "scripts/release.sh", "pip_suite_gate.sh": "scripts/pip_suite_gate.sh",
                    "lean_gate.sh": "scripts/lean_gate.sh", "pre-push": ".githooks/pre-push"}


def _write_syn_manifest(root: Path, extra_skips: dict | None = None) -> dict:
    """r13: the synthetic tree's DECLARED manifest, written from its CURRENT driver texts (test data: a test that
    mutates a driver afterwards is checked against this declaration). A site is `cond` when looped or when a skip
    rule of its gate names it (`sites` needles = the old command-text binding -> `excused_by`)."""
    import json
    skips = json.loads(json.dumps(SYN_SKIPS))
    needles: dict = {}
    for g, rules in (extra_skips or {}).items():
        for r, v in rules.items():
            skips["release.sh"].setdefault(g, {})[r] = {"why": v["why"], "env": v.get("env"), "rc": v.get("rc"),
                                                        "covers": list(v.get("covers") or [])}
            needles[(g, r)] = list(v.get("sites") or [])
    present = {d: f for d, f in SYN_DRIVER_FILES.items()
               if (root / f).is_file() and "gate_run_enter" in (root / f).read_text(encoding="utf-8")}
    drivers: dict = {}
    for d, f in present.items():
        sites, nested = [], []
        for kind, gid, inst, rest, _line, _t in gr.gate_invocations((root / f).read_text(encoding="utf-8")):
            site: dict = {"gate": gid}
            if kind != "pass":
                site["kind"] = kind
            if kind == "skip":
                site["reason"] = rest[0]
            else:
                ex = [r for r in skips.get(d, {}).get(gid, {})
                      if not needles.get((gid, r)) or any(n in " ".join(rest) for n in needles[(gid, r)])]
                if inst or ex:
                    site["cond"] = True
                if ex:
                    site["excused_by"] = ex
                nested += [n for n, nf in present.items() if n != d and nf in rest and n not in nested]
            if inst:
                site["looped"] = True
            sites.append(site)
        drivers[d] = {"file": f, "sites": sites, **({"nested": nested} if nested else {})}
    m = {"schema": 1, "threat_model": "synthetic", "drivers": drivers,
         "skips": {d: v for d, v in skips.items() if d in drivers}}
    (root / "scripts" / "gate_manifest.json").write_text(json.dumps(m, indent=1), encoding="utf-8", newline="\n")
    return m


def _synthetic_release_repo(tmp: Path) -> Path:
    """A tiny real git repo whose release.sh has the SAME shape as the real one (set -e, die(), on-main check,
    `gate <id> ... || die` lines under the receipt runner, the count pin, the PIP_GATE_DEFER skip receipt) so the
    fault-injection machinery -- and the real receipt verifier -- run it in ~2 s."""
    import json
    root = tmp / "repo"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "verify_a.py").write_text("print('a')\n", encoding="utf-8")
    (root / "scripts" / "pip_suite_gate.sh").write_text("#!/usr/bin/env bash\necho 'pip suite ok'\n", encoding="utf-8", newline="\n")
    for rel in ("scripts/gate_lib.sh", "scripts/gate_receipts.py"):
        shutil.copy2(REPO / rel, root / rel)
    (root / "scripts" / "gate_registry.py").write_text(
        REGISTRY_SHIM % (repr(str(REPO / "scripts" / "gate_registry.py")), repr(json.dumps(SYN_RELEASE_GATES))),
        encoding="utf-8", newline="\n")
    (root / "scripts" / "expected_counts.json").write_text(       # opus r6 N-1: the pin is per platform
        json.dumps({"cargo_test_workspace": {"windows": 42, "linux": 42, "macos": 42}}), encoding="utf-8")
    (root / "scripts" / "make-public-snapshot.sh").write_text("# dev marker\n", encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "0.0.1"\n', encoding="utf-8")
    (root / "Cargo.toml").write_text("[workspace]\n", encoding="utf-8")
    (root / "verification").mkdir()
    (root / "verification" / "x.txt").write_text("x\n", encoding="utf-8")
    (root / "scripts" / "release.sh").write_text(SYN_RELEASE_SH, encoding="utf-8", newline="\n")
    _write_syn_manifest(root)
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "core.autocrlf=false"]
    for argv in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "init"]):
        subprocess.run(git + argv, check=True, capture_output=True, timeout=60)
    return root


def _mini_stubs(tmp: Path) -> Path:
    """A stub dir for running the synthetic driver WITHOUT the drill: `py` / `cargo` stubs, `python` -> this
    interpreter (so the receipt library + verifier run for real under the same python that runs pytest)."""
    d = tmp / "stubs"
    d.mkdir()
    real_py = sys.executable.replace("\\", "/")
    (d / "py").write_text('#!/usr/bin/env bash\nexit "${PY_STUB_RC:-0}"\n', encoding="utf-8", newline="\n")
    (d / "cargo").write_text("#!/usr/bin/env bash\necho 'test result: ok. 42 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out'\n",
                             encoding="utf-8", newline="\n")
    (d / "python").write_text(f'#!/usr/bin/env bash\nexec "{real_py}" "$@"\n', encoding="utf-8", newline="\n")
    for f in d.iterdir():
        os.chmod(f, 0o755)
    return d


def _run_synthetic(root: Path, stubs: Path, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not rcp.in_ctx_ns(k)}
    env["PATH"] = str(stubs) + os.pathsep + env.get("PATH", "")
    env["TEST_RECEIPTS_PYTHON"] = sys.executable
    env["TEST_BASH"] = shutil.which("bash")  # the probe's bash == the driver's bash (#602: never CreateProcess's search)
    env.update(env_extra or {})
    return subprocess.run([shutil.which("bash"), "scripts/release.sh", "v0.0.1"], cwd=str(root), env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)


def test_fault_injection_drill_red_on_each_escape_form(tmp_path):
    # opus r5 B-1, the PAIRED CONTROL of the runtime drill: on a synthetic driver of the real shape, (1) the unmodified
    # driver passes (every gate RED-when-faulted, attributably; the narrowed count RED; GREEN unfaulted AND receipt-
    # verified), (2) EVERY reviewer escape form planted around a gate line makes the drill RED naming that gate, (3) a
    # drill whose verdict is neutered can no longer tell (the drill is bound to the property, not to an incidental RED
    # path). opus r7 B-2: the drivers run under the receipt runner -- a probe-conditioned skip is caught by the receipt
    # verifier (MISSING receipt), the builtin-probe HOST forms in the tool-absent world too, and a library that writes
    # the receipt BEFORE the check is caught by the GREEN-DESPITE arm.
    import gate_fault_injection as fi
    gate(shutil.which("bash") is not None, "bash")
    root = _synthetic_release_repo(tmp_path)
    gates = SYN_RELEASE_GATES
    drivers = {"release.sh": fi.DRIVERS["release.sh"]}
    lines: list[str] = []
    fails = fi.inject(root, 1, controls=True, out=lines.append, gates=gates, drivers=drivers, driver_skips={})
    assert fails == [], "\n".join(lines)
    pairs = {p.gate: p for p in fi.derive_pairs(root, gates, drivers)}
    assert set(pairs) == {"a", "gate-registry", "cargo-test", "pip-suite", "gate-receipts"}
    # opus r6 S-1: every registered pair carries its static SITE, and the fault runs are per (gate, site)
    assert pairs["gate-registry"].sites == ("scripts/release.sh:10",), pairs["gate-registry"].sites
    assert pairs["pip-suite"].sites == () and pairs["pip-suite"].cond_sites == ("scripts/release.sh:19",)
    assert any("cargo-test @ release.sh [scripts/release.sh:11] #1 count] OK" in ln for ln in lines), lines   # the narrowed-count fault
    assert any("[a @ release.sh [scripts/release.sh:9] #1 exit] OK" in ln for ln in lines), lines
    assert any("[gate-receipts @ release.sh #1 exit] OK RED" in ln for ln in lines), lines   # the verifier itself is drilled
    # opus r6 B-1: every non-gate probe of the green run was flipped (fail-closed) and every planted artifact removed
    assert any("probe-flip `git rev-parse --show-toplevel` #1] OK RED" in ln for ln in lines), lines
    assert any("probe-flip `git rev-parse --show-toplevel` #all] OK RED" in ln for ln in lines), lines   # opus r7 N-2
    assert sum(1 for ln in lines if ln.startswith("[release.sh <- artifact-absent") and "] OK" in ln) == len(fi.PLANTED), lines
    # opus r7 N-1: the PIP_GATE_DEFER mode is GREEN, receipt-verified (an allowlisted SKIP receipt) and not authorizing
    assert any("[release.sh mode PIP_GATE_DEFER=1] OK GREEN, receipt-verified" in ln for ln in lines), lines
    # the drill's own controls: 8 escape forms + 2 probe forms + the planted-artifact form + 2 host forms + the lib form
    n_controls = len(fi.ESCAPE_FORMS) + len(fi.PROBE_FORMS) + 1 + len(fi.HOST_FORMS["release.sh"]) + 1
    assert sum(1 for ln in lines if "[control " in ln and "] OK" in ln) == n_controls, lines
    assert any("[control 'command -v pipx" in ln and "OK the drill is RED (tool absent): RED  MISSING receipt" in ln for ln in lines), lines
    assert any("[control 'if command -v twine" in ln and "OK the drill is RED (tool absent): RED  MISSING receipt" in ln for ln in lines), lines
    assert any("[control 'receipt written BEFORE the check" in ln and "OK the drill is RED although the receipts verified" in ln for ln in lines), lines
    # (2) each escape form planted in the COMMITTED driver -> the drill is RED naming the gate
    rel = root / "scripts" / "release.sh"
    orig = rel.read_text(encoding="utf-8")
    line, gate_cmd = SYN_GATE_LINE, SYN_GATE
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-q", "-am", "m"]
    for name, form in fi.ESCAPE_FORMS.items():
        rel.write_text(orig.replace(line, form(gate_cmd)), encoding="utf-8", newline="\n")
        subprocess.run(git, check=True, capture_output=True, timeout=60)
        out: list[str] = []
        fails = fi.inject(root, 1, only_gate=["gate-registry"], out=out.append, gates=gates, drivers=drivers, driver_skips={})
        # (a form that breaks the unfaulted driver -- `! G || die` -- breaks its PIP_GATE_DEFER mode run too)
        assert fails and all(("gate-registry" in f) or ("GREEN dual FAILED" in f) or ("mode PIP_GATE_DEFER" in f) for f in fails), (name, out)
        # `! G || die` inverts the gate: the GREEN dual (unfaulted end state) is what catches that one
        assert any(("GREEN DESPITE" in f) or ("NEVER INVOKED" in f) or ("GREEN dual FAILED" in f) or ("CONTINUED past" in f) for f in fails), (name, fails)
    # (2b) opus r6 B-1 / r7 B-2: the reviewer's PROBE forms and the planted-artifact form, committed in the driver -> the
    # flipped run is RED and the RECEIPT VERIFIER names the skipped gate (the child exits 0 having skipped it; the runner
    # refuses); the gate faults alone stay GREEN (the all-success stub world never takes the skip branch)
    probe_forms = dict(fi.PROBE_FORMS)
    probe_forms["planted-artifact probe"] = lambda ln: '[ -f target/release/pyths ] || { echo "skip: no build"; exit 0; }\n' + ln
    for name, form in probe_forms.items():
        rel.write_text(orig.replace(line, form(line)), encoding="utf-8", newline="\n")
        subprocess.run(git, check=True, capture_output=True, timeout=60)
        out = []
        fails = fi.inject(root, 1, out=out.append, gates=gates, drivers=drivers, driver_skips={})
        # the driver TEXT exits 0 having skipped the gate site; the receipt runner refuses the run, and the drill
        # reports BOTH (the skip is the driver's defect, the runner is the backstop)
        assert fails and any("SKIPPED gate site(s)" in f and "gate-registry [scripts/release.sh:" in f
                             and "the receipt runner refused it" in f for f in fails), (name, out)
        out = []
        assert fi.inject(root, 1, out=out.append, gates=gates, drivers=drivers, driver_skips={}, flips=False) == [], (name, out)
    # (2b') the two HOST forms committed in the driver: GREEN with the tool present (the drill runs them in the
    # all-tools world and finds nothing), RED as MISSING receipt with the tool absent
    for name, tool, form in fi.HOST_FORMS["release.sh"]:
        rel.write_text(form(orig, line), encoding="utf-8", newline="\n")
        subprocess.run(git, check=True, capture_output=True, timeout=60)
        base = Path(tempfile.mkdtemp(prefix="gate-fi-"))
        try:
            fi.make_shims(base)
            ws = fi.Workspace(root, base, 0, 42)
            ws.build()
            spec = drivers["release.sh"]
            ok = fi.run_driver(ws, spec)
            assert ok.rc == 0 and fi.RECEIPT_PASS in ok.out, (name, ok.out[-800:])
            ws.reset()
            gone = fi.run_driver(ws, spec, absent_tools=(tool,))
            rv = fi.receipt_verdict(gone, "gate-registry")
            assert gone.rc != 0 and rv and "MISSING receipt" in rv and "gate-registry at scripts/release.sh:" in rv, (name, gone.out[-800:])
        finally:
            fi._rmtree(base)
    # (2c) opus r6 S-1: a same-needle SIBLING site cannot keep a dead site observed -- a second gate-registry line whose
    # body runs ZERO times (`for _ in; do`) is RED naming that site; a live duplicate is drilled at BOTH sites
    rel.write_text(orig.replace(line, line + "\nfor _ in; do " + line + "; done"), encoding="utf-8", newline="\n")
    _write_syn_manifest(root)
    subprocess.run(git, check=True, capture_output=True, timeout=60)
    out = []
    fails = fi.inject(root, 1, only_gate=["gate-registry"], out=out.append, gates=gates, drivers=drivers, driver_skips={})
    assert any("gate-registry @ release.sh] site scripts/release.sh:11 NEVER INVOKED" in f for f in fails), (fails, out)
    rel.write_text(orig.replace(line, line + "\n" + line), encoding="utf-8", newline="\n")
    _write_syn_manifest(root)
    subprocess.run(git, check=True, capture_output=True, timeout=60)
    out = []
    assert fi.inject(root, 1, only_gate=["gate-registry"], out=out.append, gates=gates, drivers=drivers, driver_skips={}) == [], out
    assert any("[scripts/release.sh:10] #1 exit] OK" in ln for ln in out) and any("[scripts/release.sh:11] #1 exit] OK" in ln for ln in out), out
    rel.write_text(orig, encoding="utf-8", newline="\n")
    _write_syn_manifest(root)                          # back to the base declaration (one gate-registry site)
    subprocess.run(git, check=True, capture_output=True, timeout=60)
    # (3) vacuity twins: a verdict that never sees a swallowed status / a skipped site makes the controls FAIL
    saved = fi.fault_verdict
    fi.fault_verdict = lambda *a, **k: None
    try:
        out = []
        fails = fi.inject(root, 1, controls=True, only_gate=["gate-registry"], out=out.append, gates=gates, drivers=drivers, driver_skips={})
        assert any("did NOT detect the escape form" in f for f in fails), out
        assert any("did NOT detect a receipt written before the check" in f for f in fails), out
    finally:
        fi.fault_verdict = saved
    # the probe forms: the receipt verifier ALONE detects them (flip_verdict neutered -> still OK); with the receipt
    # verdict neutered as well, nothing does -> the controls FAIL
    saved_flip, saved_rcpt = fi.flip_verdict, fi.receipt_verdict
    fi.flip_verdict = lambda *a, **k: None
    try:
        out = []
        fails = fi.inject(root, 1, controls=True, out=out.append, gates=gates, drivers=drivers, driver_skips={})
        assert not any("did NOT detect the probe form" in f for f in fails), out
        fi.receipt_verdict = lambda *a, **k: None
        out = []
        fails = fi.inject(root, 1, controls=True, out=out.append, gates=gates, drivers=drivers, driver_skips={})
        assert sum(1 for f in fails if "did NOT detect the probe form" in f) == len(fi.PROBE_FORMS), out
        assert any("did NOT detect the planted-artifact probe form" in f for f in fails), out
        assert sum(1 for f in fails if "the receipt verifier did not report a MISSING receipt" in f) == len(fi.HOST_FORMS["release.sh"]), out
    finally:
        fi.flip_verdict, fi.receipt_verdict = saved_flip, saved_rcpt
    # (4) opus r6 S-2: driver coverage is fail-closed inside the drill too (an unlisted entrypoint is RED before any run)
    out = []
    g2 = gates + [dict(gates[0], id="mac", entrypoints=["native_macos.sh"])]
    fails = fi.inject(root, 1, out=out.append, gates=g2, drivers=drivers, driver_skips={}, flips=False)
    assert any("R7 entrypoint 'native_macos.sh'" in f for f in fails), out
    assert not any("R7" in f for f in fi.inject(root, 1, out=out.append, gates=g2, drivers=drivers, flips=False,
                                                driver_skips={"native_macos.sh": "synthetic: not runnable here"}))


def test_r8_rebase_resolver_rules_red_without_each_rule(tmp_path, monkeypatch):
    # r8 rebase (the merged evidence record): each new resolver / lint rule, GREEN with it and RED (or blind) without it.
    root = _tree(tmp_path)
    rel_sh = root / "scripts" / "release.sh"
    G = "python scripts/verify_a.py || exit 1"
    hdr = "#!/usr/bin/env bash\nset -euo pipefail\n"

    # (1) EXIT_OK qualified by its condition: the --recover undo is waived ONLY under `[ $RECOVER = 1 ]`
    ok = {("release.sh", "exit 0 @ [ $RECOVER = 1 ]"): "reason"}
    rel_sh.write_text(hdr + 'RECOVER=0\nif [ "$RECOVER" = 1 ]; then echo undo; exit 0; fi\n' + G + "\n", encoding="utf-8")
    assert _has(_check(root), "R2", "SUCCESS exit"), "unwaived: the recover exit is an early success exit"
    assert not _has(_check(root, exit_ok=ok), "SUCCESS exit")
    rel_sh.write_text(hdr + 'if ! python -c "import yaml"; then echo skip; exit 0; fi\n' + G + "\n", encoding="utf-8")
    assert _has(_check(root, exit_ok=ok), "R2", "SUCCESS exit"), "a qualified key must NOT waive a same-text exit elsewhere"

    # (2) a bash ARRAY assignment is ONE assignment word (never `X=` + a `( ... )` subshell); a real subshell still resolves
    rel_sh.write_text(hdr + "IDSET=(assurance tools/evidence scripts/evidence_gate.sh)\n" + G + "\n", encoding="utf-8")
    assert not _has(_check(root), "UNRESOLVED", "assurance")
    rel_sh.write_text(hdr + "(assurance tools/evidence)\n" + G + "\n", encoding="utf-8")
    assert _has(_check(root), "UNRESOLVED", "assurance"), "a subshell running an unknown command stays RED"

    # (3) a static trap handler is scanned raw; a `$`-handler stays RED
    rel_sh.write_text(hdr + "TMP=\"$(mktemp -d)\"; trap 'rm -rf \"$TMP\"' EXIT\n" + G + "\n", encoding="utf-8")
    assert not _has(_check(root), "trap handler is a DYNAMIC string")
    rel_sh.write_text(hdr + 'H="$(cat handler.txt)"\ntrap "$H" EXIT\n' + G + "\n", encoding="utf-8")
    assert _has(_check(root), "trap handler is a DYNAMIC string")

    # (4) ARGV_INTERPRETERS: `PY=("$@")` of a sub-driver resolves to python; without the entry it is UNRESOLVED;
    #     an entry whose assignment is gone is STALE
    sub = root / "scripts" / "sub.sh"
    sub.write_text('#!/usr/bin/env bash\nMODE="$1"; shift\nPY=("$@")\n"${PY[@]}" scripts/verify_a.py\n', encoding="utf-8")
    rel_sh.write_text(hdr + G + "\nbash scripts/sub.sh x py -3.14\n", encoding="utf-8")
    ex = {**SYN_EXEMPT, "scripts/sub.sh": "synthetic sub-driver"}
    monkeypatch.setattr(gr, "ARGV_INTERPRETERS", {})
    assert _has(_check(root, exempt=ex), "UNRESOLVED", "scripts/sub.sh")
    monkeypatch.setattr(gr, "ARGV_INTERPRETERS", {("scripts/sub.sh", "PY"): "synthetic"})
    assert not _has(_check(root, exempt=ex), "UNRESOLVED", "scripts/sub.sh")
    tbl = {("scripts/sub.sh", "PY"): "synthetic"}      # the stale arm (on the real registry, or a passed table)
    assert not _has(gr.check(root, "auto", gates=_gates(), drills={}, exempt=ex, ceiling=0, argv_interp=tbl),
                    "stale ARGV_INTERPRETERS")
    sub.write_text('#!/usr/bin/env bash\npython scripts/verify_a.py\n', encoding="utf-8")
    assert _has(gr.check(root, "auto", gates=_gates(), drills={}, exempt=ex, ceiling=0, argv_interp=tbl),
                "stale ARGV_INTERPRETERS")

    # (5) PY_WRAPPER_MODULES: the guard wrapper is FOLLOWED (the wrapped command is a terminal); without the rule the
    #     wrapped script is invisible to discovery
    (root / "tools" / "evidence").mkdir(parents=True)
    (root / "tools" / "evidence" / "guard.py").write_text("print('guard')\n", encoding="utf-8")
    (root / "tools" / "mystery.py").write_text("print('m')\n", encoding="utf-8")
    ex2 = {**SYN_EXEMPT, "tools/evidence/guard.py": "synthetic wrapper"}
    rel_sh.write_text(hdr + G + "\npython -m tools.evidence.guard --tree . -- python tools/mystery.py\n", encoding="utf-8")
    assert _has(_check(root, exempt=ex2), "tools/mystery.py", "INVOKED")
    monkeypatch.setattr(gr, "PY_WRAPPER_MODULES", {})
    assert not _has(_check(root, exempt=ex2), "tools/mystery.py", "INVOKED"), "the rule is what makes it visible"


def test_early_success_exit_lint_red_before_the_last_gate_line(tmp_path):
    # opus r6 B-1 (the STATIC arm of the probe-flip drill): a SUCCESS exit reachable BEFORE a shell driver's last gate
    # line -- the shape of `probe || { echo SKIPPED; exit 0; }` -- is RED; non-zero exits and an exit AFTER the last
    # gate line stay green; EXIT_OK waives one with a reason and a stale entry is RED.
    root = _tree(tmp_path)
    rel_sh = root / "scripts" / "release.sh"
    hdr = ('#!/usr/bin/env bash\nset -euo pipefail\nROOT="$(git rev-parse --show-toplevel)"; cd "$ROOT"\n'
           'ORACLE="py -3.14"\ndie() { echo "ABORT: $*" >&2; exit 1; }\n')
    G = "python scripts/verify_a.py || die x"
    red = {
        "probe || exit 0": '$ORACLE -c "import yaml" 2>/dev/null || { echo "SKIPPED (CI arbitrates)"; exit 0; }\n' + G,
        "bare exit": "[ -x lake ] || exit\n" + G,
        "exit $var": 'rc=0\n[ -d verification/.lake/build ] || exit "$rc"\n' + G,
        "return 0 in a fn": "skip() { echo skip; return 0; }\n" + G,
        "exit 0 inside if": 'if ! $ORACLE -c "import yaml"; then echo skip; exit 0; fi\n' + G,
        # opus r7 B-2: `exec` REPLACES the driver -- no EXIT trap, nothing after it runs
        "|| { ...; exec true; }": 'command -v lake >/dev/null 2>&1 || { echo "lake not found -- SKIPPED"; exec true; }\n' + G,
        "bare exec": "[ -x lake ] || exec cat /dev/null\n" + G,
    }
    for name, form in red.items():
        rel_sh.write_text(hdr + form + "\n", encoding="utf-8")
        probs = _check(root)
        assert _has(probs, "R2", "SUCCESS exit", "BEFORE the last gate line"), (name, probs)
    green = ['$ORACLE -c "import yaml" || { echo "no yaml"; exit 2; }\n' + G, "[ -x lake ] || exit 1\n" + G,
             G + "\nexit 0", G + '\nif [ "$PUBLISH" = 0 ]; then exit 0; fi', "f() { return 1; }\n" + G,
             "exec python scripts/verify_a.py"]                       # an exec OF the gate is the gate running
    for form in green:
        rel_sh.write_text(hdr + form + "\n", encoding="utf-8")
        probs = _check(root)
        assert not _has(probs, "SUCCESS exit"), (form, probs)
    # EXIT_OK honoured (exact command text) and stale = RED
    rel_sh.write_text(hdr + red["bare exit"] + "\n", encoding="utf-8")
    ok = {("release.sh", "exit"): "reason"}
    assert not _has(_check(root, exit_ok=ok), "SUCCESS exit")
    rel_sh.write_text(hdr + G + "\n", encoding="utf-8")
    assert _has(_check(root, exit_ok=ok), "R2", "stale EXIT_OK")
    # the real drivers are clean under the lint
    if (REPO / "scripts" / "release.sh").is_file():
        assert not [p for p in gr.check(REPO, "dev") if "SUCCESS exit" in p or "stale EXIT_OK" in p]


def test_driver_coverage_rule_is_fail_closed(tmp_path):
    # opus r6 S-2 (R7): drivers are DISCOVERED -- a registered row's entrypoint with no fault-injection DriverSpec, or a
    # Python terminal that SPAWNS a registered gate by literal (opaque to the drill's interpreter stub), is RED unless a
    # reasoned DRIVER_SKIPS entry names it; a stale entry is RED; a drilled sub-driver needs no entry.
    root = _tree(tmp_path)
    (root / "scripts" / "acceptance").mkdir()
    (root / "scripts" / "acceptance" / "native_macos.sh").write_text("#!/usr/bin/env bash\npython scripts/verify_a.py\n", encoding="utf-8")
    g = _gates(entrypoints=["release.sh", "native_macos.sh"])
    assert _has(_check(root, gates=g, driver_skips={}), "R7", "entrypoint 'native_macos.sh'", "NO fault-injection DriverSpec")
    assert not _has(_check(root, gates=g, driver_skips={"native_macos.sh": "macOS-only leg"}), "R7")
    assert _has(_check(root, gates=g, driver_skips={"native_macos.sh": "x", "ghost.sh": "y"}), "R7", "stale DRIVER_SKIPS", "ghost.sh")
    # an opaque Python sub-driver: verify_a.py (run by release.sh) spawns the registered verify_b.py by literal
    (root / "scripts" / "verify_a.py").write_text('import subprocess\nsubprocess.run(["python", "scripts/verify_b.py"], check=True)\n', encoding="utf-8")
    (root / "scripts" / "verify_b.py").write_text("#!/usr/bin/env python3\nprint('b')\n", encoding="utf-8")
    g = _gates() + _gates(id="b", files=["scripts/verify_b.py"], cmd="scripts/verify_b.py", entrypoints=["release.sh"])
    probs = _check(root, gates=g, driver_skips={})
    assert _has(probs, "R7", "scripts/verify_a.py", "SPAWNS registered gate(s) ['scripts/verify_b.py']", "OPAQUE"), probs
    assert not _has(_check(root, gates=g, driver_skips={"scripts/verify_a.py": "a control module"}), "R7")
    assert not _has(_check(root, gates=g, driver_skips={}, driver_eps={"release.sh": "scripts/release.sh", "va": "scripts/verify_a.py"}), "R7")
    # a synthetic check without an explicit driver_skips does not run R7 (the rule is bound to the real registry)
    assert not _has(_check(root, gates=g), "R7")
    # the real tree: every claimed entrypoint / spawning sub-driver is drilled or reasoned, no stale entry
    import gate_fault_injection as fi
    res = gr.resolve_invocations(REPO)
    assert gr.driver_coverage_problems(res, gr.GATES, {d: gr.EP[d] for d in fi.DRIVERS}, kind=gr.tree_kind(REPO)) == []
    assert "native_macos.sh" in gr.DRIVER_SKIPS and "ci.yml" in gr.DRIVER_SKIPS
    # opus r7 B-1: the STALE arm is a dev-tree property -- on a public tree an entry whose file / spawner (release.sh)
    # the scrub stripped is not stale, it is out of scope
    assert not any("stale" in p for p in gr.driver_coverage_problems(res, gr.GATES, {d: gr.EP[d] for d in fi.DRIVERS},
                                                                    {**gr.DRIVER_SKIPS, "scripts/gone.py": "x"}, kind="public"))
    assert any("stale DRIVER_SKIPS entry 'scripts/gone.py'" in p for p in gr.driver_coverage_problems(
        res, gr.GATES, {d: gr.EP[d] for d in fi.DRIVERS}, {**gr.DRIVER_SKIPS, "scripts/gone.py": "x"}, kind="dev"))


def test_resolver_records_invocation_sites_and_an_empty_for_is_a_dead_site(tmp_path):
    # opus r6 S-1: every invocation the resolver follows carries its SITE (file:line, the runtime trap's spelling),
    # flagged conditional under if/for-$var/&&, DEAD under an empty-literal `for` (which R2 COND also reports); the
    # line survives a `\` continuation, a sub-driver (its own lines), a `$( )` body and an env-prefixed command.
    import gate_fault_injection as fi
    root = _tree(tmp_path)
    (root / "scripts" / "sub.sh").write_text("#!/usr/bin/env bash\nset -e\n\npython scripts/verify_a.py\n", encoding="utf-8")
    (root / "scripts" / "release.sh").write_text(
        '#!/usr/bin/env bash\nset -euo pipefail\ndie() { echo "$*"; exit 1; }\n'
        "python scripts/verify_a.py || die a\n"                                  # line 4: unconditional
        "for _ in; do python scripts/verify_a.py || die b; done\n"              # line 5: DEAD
        'if [ -n "${X:-}" ]; then\n  python scripts/verify_a.py\nfi\n'           # line 7: conditional
        "python \\\n  scripts/verify_a.py \\\n  --flag || die c\n"               # line 9: continuation -> first line
        'N="$(python scripts/verify_a.py --count)"\n'                            # line 12: inside $( )
        "X=1 python scripts/verify_a.py\n"                                       # line 13: env-prefixed
        "bash scripts/sub.sh\n"
        "Y=1 gate a python scripts/verify_a.py || die d\n", encoding="utf-8", newline="\n")   # line 15: the receipt wrapper
    res = gr.resolve_invocations(root, ("release.sh",))
    sites = {s: (cond, dead) for s, _c, cond, dead in res.terminals["scripts/verify_a.py"]["sites_by_driver"]["release.sh"]}
    assert sites == {"scripts/release.sh:4": (False, False), "scripts/release.sh:5": (True, True),
                     "scripts/release.sh:7": (True, False), "scripts/release.sh:9": (False, False),
                     "scripts/release.sh:12": (False, False), "scripts/release.sh:13": (False, False),
                     "scripts/sub.sh:4": (False, False), "scripts/release.sh:15": (False, False)}, sites
    assert res.wrapped == {"scripts/release.sh:15": "a"}                 # opus r7 B-2: `gate <id>` stripped + recorded
    assert _has(_check(root), "R2", "[a]", "CONDITIONALLY", "for-empty:")
    sites = {s: (cond, dead) for s, _c, cond, dead in res.terminals["scripts/verify_a.py"]["sites_by_driver"]["release.sh"]}
    assert sites["scripts/release.sh:5"] == (True, True) or sites["scripts/release.sh:5"][1], sites     # DEAD recorded
    # a NON-empty literal list stays unconditional (the r5 rule), a `$var` list is conditional
    (root / "scripts" / "release.sh").write_text("#!/usr/bin/env bash\nfor f in a b; do python scripts/verify_a.py; done\n"
                                                 "for f in $L; do python scripts/verify_a.py; done\n", encoding="utf-8", newline="\n")
    res = gr.resolve_invocations(root, ("release.sh",))
    sites = {s: (cond, dead) for s, _c, cond, dead in res.terminals["scripts/verify_a.py"]["sites_by_driver"]["release.sh"]}
    assert sites == {"scripts/release.sh:2": (False, False), "scripts/release.sh:3": (True, False)}, sites
    assert not _has(_check(root), "R2", "[a]", "CONDITIONALLY", "for-empty:")


def test_pretag_attribution_requires_the_drivers_own_failure_line():
    # opus r6 N-2: for the accumulate-then-fail driver, "the report names G" means pretag's OWN failure line
    # (`pretag_gate: RED (`) followed by the fault marker -- the marker's own text (which contains the gate id) is not
    # enough, and a marker printed BEFORE the driver's failure line is not its report either.
    import gate_fault_injection as fi
    spec = fi.DRIVERS["pretag_gate.py"]
    pair = fi.Pair("guard-tag-version", "pretag_gate.py", "cmd", "guard_tag_version.py")

    def run(out):
        return fi.Run(1, out, [], 1, 1, 0.1)
    marker = f"[{fi.MARKER}] guard-tag-version @ pretag_gate.py #1 (exit)\n"
    assert fi.fault_verdict(spec, pair, 1, "exit", run(marker), [pair]) is not None                     # marker alone
    assert fi.fault_verdict(spec, pair, 1, "exit", run(marker + "[versions] RED\n"), [pair]) is not None  # no RED line
    assert fi.fault_verdict(spec, pair, 1, "exit", run(marker + "pretag_gate: RED (1 gate(s)) -- do NOT tag\n"), [pair]) is not None
    good = "[versions] RED\npretag_gate: RED (1 gate(s)) -- do NOT tag v0.0.1:\n  [versions] C4 guard_tag_version.py RED:\n" + marker
    assert fi.fault_verdict(spec, pair, 1, "exit", run(good), [pair]) is None
    assert spec.red == ("pretag_gate: RED (",) and "pretag_gate: RED (" in (REPO / "scripts" / "pretag_gate.py").read_text(encoding="utf-8")


def test_expected_counts_pin_is_per_platform(tmp_path):
    # opus r6 N-1: the workspace test count is platform-specific (cfg(windows)/cfg(unix) tests) -> the pin is a map
    # keyed by OS; the drill and release.sh both refuse a platform with no measured pin (loud, never a default).
    # opus r7 B-1: on a platform WITHOUT a measured pin the test asserts that REFUSAL (it does not index the map),
    # and release.sh is read only where it exists (it is stripped from the public tree).
    import json
    import gate_fault_injection as fi
    pins = json.loads((REPO / "scripts" / "expected_counts.json").read_text(encoding="utf-8"))["cargo_test_workspace"]
    plat = fi.PLATFORM_KEY[sys.platform]
    assert isinstance(pins, dict)
    if plat in pins:
        assert fi._expected_cargo_tests(REPO) == pins[plat] > 0
        assert gr.expected_count(REPO, "cargo_test_workspace") == pins[plat]
    else:
        with pytest.raises(fi.Prereq, match=f"no positive cargo_test_workspace pin for platform '{plat}'"):
            fi._expected_cargo_tests(REPO)
    root = tmp_path / "r"
    (root / "scripts").mkdir(parents=True)
    for bad in ({"cargo_test_workspace": 2102}, {"cargo_test_workspace": {"other-os": 2102}},
                {"cargo_test_workspace": {plat: 0}}):
        (root / "scripts" / "expected_counts.json").write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(fi.Prereq):
            fi._expected_cargo_tests(root)
    assert fi.Prereq is gr.Prereq                                   # ONE reader, shared with the receipt verifier
    rel = REPO / "scripts" / "release.sh"
    if rel.is_file():
        t = rel.read_text(encoding="utf-8")
        assert 'case "$(uname -s)" in' in t and "PIN_OS=windows" in t and "no cargo_test_workspace pin for platform" in t
    else:
        assert gr.tree_kind(REPO) == "public" and gr.stripped(REPO, "scripts/release.sh")


# ------------------------------------------------------------------------------------------ opus r7: receipts + scrub
def test_scrub_strip_set_parser_matches_the_real_scrub(tmp_path):
    # opus r7 B-1: what the public mirror strips is READ from scripts/make-public-snapshot.sh (ONE authority), never
    # a second list. On the dev tree the parsed set names every dev-only path the registry relies on; on the public
    # tree the script itself is stripped and `stripped()` is absence. R4 binds each row's scope to the parsed set.
    if gr.tree_kind(REPO) == "dev":
        ss = gr.scrub_strip_set(REPO)
        assert ss is not None
        for rel in ("scripts/release.sh", "scripts/check-doc-numbers.mjs", "scripts/coverage-gate.py",
                    "scripts/coverage-collect.py", "scripts/make-public-snapshot.sh", "tools/compiler_kg/drift_check.py",
                    "tools/compiler_kg/", "review/x.md", "grammar/review/notes.md", "kg_consult/KG_CONSULT_1.md",
                    "specs/x/KG_CONSULT_482.md", "tests/differential/evidence/run.log", "traces/t.json"):
            assert gr.stripped(REPO, rel, "dev"), rel
        for rel in ("scripts/lean_gate.sh", "scripts/pip_suite_gate.sh", "scripts/gate_lib.sh", "scripts/gate_receipts.py",
                    ".githooks/pre-push", "tests/pythscribe", "tests/pythscribe/test_gate_registry.py", "Cargo.toml",
                    "verification/comparator/axiom_footprint.py"):
            assert not gr.stripped(REPO, rel, "dev"), rel
        # every row's scope agrees with the scrub (the R4 binding on the real registry)
        for g in gr.GATES:
            for f in g["files"]:
                assert gr.stripped(REPO, f, "dev") == (g["scope"] == "dev"), (g["id"], f)
    else:
        assert gr.scrub_strip_set(REPO) is None
        assert gr.stripped(REPO, "scripts/release.sh") and not gr.stripped(REPO, "scripts/lean_gate.sh")
    # the R4 binding, planted: a scope=dev row the scrub keeps / a scope=public row the scrub strips -> RED
    root = _tree(tmp_path)
    (root / "scripts" / "make-public-snapshot.sh").write_text(
        'populate() {\n  local dest="$1"\n  rm -rf "$dest/review" \\\n         "$dest/tools/compiler_kg"\n'
        '  rm -f "$dest/scripts/verify_d.py" "$dest/scripts/release.sh"\n'
        "  find \"$dest\" -name 'KG_CONSULT*.md' -not -path '*/.git/*' -delete 2>/dev/null || true\n"
        "  find \"$dest\" -type d -name review -not -path '*/.git/*' -prune -exec rm -rf {} + 2>/dev/null || true\n}\n",
        encoding="utf-8", newline="\n")
    (root / "scripts" / "verify_d.py").write_text("print('d')\n", encoding="utf-8")
    ss = gr.scrub_strip_set(root)
    assert ss.paths == frozenset({"review", "tools/compiler_kg", "scripts/verify_d.py", "scripts/release.sh"})
    assert ss.names == (("KG_CONSULT*.md", False, ""), ("review", True, ""))
    assert gr.stripped(root, "tools/compiler_kg/x.py", "dev") and gr.stripped(root, "a/review/b.md", "dev")
    assert gr.stripped(root, "x/KG_CONSULT_9.md", "dev") and not gr.stripped(root, "x/review.md", "dev")
    ex = {**SYN_EXEMPT, "scripts/verify_d.py": "synthetic"}
    dev_row = _gates(id="d", files=["scripts/verify_d.py"], cmd="scripts/verify_d.py", scope="dev")
    assert not _has(_check(root, _gates() + dev_row), "R4")                     # scope=dev + stripped: agreed
    assert _has(_check(root, _gates(scope="dev")), "R4", "scope=dev but", "does NOT strip scripts/verify_a.py")
    assert _has(_check(root, _gates(id="d", files=["scripts/verify_d.py"], cmd="scripts/verify_d.py"), exempt=ex),
                "R4", "scope=public but", "STRIPS scripts/verify_d.py")
    # an existence-guarded invocation is legitimate only for a stripped script (the ci.yml coverage-gate shape)
    (root / "scripts" / "release.sh").write_text(
        '#!/usr/bin/env bash\nif [ -f scripts/verify_a.py ]; then python scripts/verify_a.py; fi\n', encoding="utf-8")
    probs = _check(root)
    assert _has(probs, "R3", "only if it EXISTS", "does not strip scripts/verify_a.py"), probs
    (root / "scripts" / "release.sh").write_text(
        '#!/usr/bin/env bash\nif [ -f scripts/verify_d.py ]; then python scripts/verify_d.py; fi\n', encoding="utf-8")
    assert not _has(_check(root, _gates() + dev_row, exempt=ex), "only if it EXISTS")
    # ... and on a PUBLIC tree the guarded, stripped script is absent by design -- not an unresolved invocation
    pub = _tree(tmp_path / "p", public=True)
    (pub / "scripts" / "release.sh").write_text(
        '#!/usr/bin/env bash\nif [ -f scripts/gone.py ]; then python scripts/gone.py; fi\npython scripts/verify_a.py\n', encoding="utf-8")
    assert not _has(_check(pub, tree="public"), "R3", "does NOT exist")
    (pub / "scripts" / "release.sh").write_text('#!/usr/bin/env bash\npython scripts/gone.py\npython scripts/verify_a.py\n', encoding="utf-8")
    assert _has(_check(pub, tree="public"), "R3", "does NOT exist")


def test_receipts_verify_red_on_missing_stale_extra_and_unallowlisted(tmp_path):
    # opus r7 B-2: the receipt VERIFIER (scripts/gate_receipts.py) on the synthetic release repo. (1) End to end,
    # without the drill: the real library writes the receipts, the runner verifies them, the driver is GREEN; with a
    # gate line hidden behind `exec true` / `if command -v <absent>` the runner is RED as MISSING receipt. (2) The
    # verifier's rules on hand-written receipt dirs: missing / stale nonce / extra (unregistered, unknown site) /
    # unallowlisted skip / a skip whose precondition does not hold / A.16 count mismatch / a vacuous expected set.
    gate(shutil.which("bash") is not None and shutil.which("git") is not None, "bash + git")
    root = _synthetic_release_repo(tmp_path)
    stubs = _mini_stubs(tmp_path)
    r = _run_synthetic(root, stubs)
    assert r.returncode == 0 and rcp.PASS_LINE in r.stdout and "gates GREEN. Publish withheld" in r.stdout, r.stdout + r.stderr
    r = _run_synthetic(root, stubs, {"PIP_GATE_DEFER": "1"})
    assert r.returncode == 0 and rcp.PASS_LINE in r.stdout and "NOT release-authorizing" in r.stdout, r.stdout + r.stderr
    rel = root / "scripts" / "release.sh"
    orig = rel.read_text(encoding="utf-8")
    for name, mutant, env in (
            ("exec true", orig.replace(SYN_GATE_LINE, 'command -v absent-tool >/dev/null 2>&1 || { echo skip; exec true; }\n' + SYN_GATE_LINE), {}),
            ("if command -v", orig.replace(SYN_GATE_LINE, "if command -v absent-tool >/dev/null 2>&1; then\n" + SYN_GATE_LINE + "\nfi"), {}),
            # the gate FAILS (the py stub exits 1) and `|| :` swallows it: the child exits 0, the runner is RED
            ("swallowed status + failing gate", orig.replace(SYN_GATE_LINE, SYN_GATE + " || :"), {"PY_STUB_RC": "1"})):
        rel.write_text(mutant, encoding="utf-8", newline="\n")
        r = _run_synthetic(root, stubs, env)
        assert r.returncode == 1 and rcp.RED_LINE in r.stderr, (name, r.stdout + r.stderr)
        assert "MISSING receipt" in r.stderr and "gate-registry at scripts/release.sh:" in r.stderr, (name, r.stderr)
    rel.write_text(orig, encoding="utf-8", newline="\n")
    # an unallowlisted skip in the driver text is RED at verify time (and statically, R8)
    rel.write_text(orig.replace(SYN_GATE_LINE, "gate_skip gate-registry not-today"), encoding="utf-8", newline="\n")
    r = _run_synthetic(root, stubs)
    assert r.returncode == 1 and "is NOT allowlisted" in r.stderr, r.stderr
    rel.write_text(orig, encoding="utf-8", newline="\n")
    # (2) the rules, on hand-written receipts against the synthetic expectations
    gates = SYN_RELEASE_GATES
    exp = rcp.expected(root, "release.sh", gates)
    assert exp["required"] == {("a", "scripts/release.sh:9"), ("gate-registry", "scripts/release.sh:10"),
                               ("cargo-test", "scripts/release.sh:11")}
    assert exp["cond"] == {("pip-suite", "scripts/release.sh:19")} and exp["gate_only"] == set()
    nonce = "n1"
    log_ok = "running 42 tests\ntest result: ok. 42 passed; 0 failed\n"

    def fresh(*receipts, cargo_log=log_ok):
        d = tmp_path / f"rcpt-{len(list(tmp_path.iterdir()))}"
        d.mkdir()
        for g, kind, site, n, extra in receipts:
            f = rcp.write(d, g, kind, site, "release.sh", n, "0" if kind == "pass" else "", extra if kind == "skipped" else "",
                          "cargo.log" if g == "cargo-test" else "")
            assert f.is_file()
        (d / "cargo.log").write_text(cargo_log, encoding="utf-8")
        return d
    full = [("a", "pass", "scripts/release.sh:9", nonce, ""), ("gate-registry", "pass", "scripts/release.sh:10", nonce, ""),
            ("cargo-test", "pass", "scripts/release.sh:11", nonce, ""), ("pip-suite", "pass", "scripts/release.sh:19", nonce, "")]
    env = {"PIP_GATE_DEFER": "0"}
    probs, summary = rcp.verify(root, "release.sh", fresh(*full), nonce, env, gates)
    assert probs == [] and summary.startswith(rcp.PASS_LINE), probs
    probs, _ = rcp.verify(root, "release.sh", fresh(*full[1:]), nonce, env, gates)
    assert probs == ["MISSING receipt: gate a at scripts/release.sh:9 left no PASS receipt -- the driver reached its end "
                     "without proof that this gate ran and passed (skipped, swallowed, or never reached)"], probs
    probs, _ = rcp.verify(root, "release.sh", fresh(("a", "pass", "scripts/release.sh:9", "stale", ""), *full[1:]), nonce, env, gates)
    assert any("STALE receipt" in p and "nonce 'stale'" in p for p in probs) and any("MISSING receipt: gate a" in p for p in probs), probs
    probs, _ = rcp.verify(root, "release.sh", fresh(*full, ("ghost", "pass", "scripts/release.sh:9", nonce, "")), nonce, env, gates)
    assert probs == ["EXTRA receipt for UNREGISTERED gate 'ghost' at scripts/release.sh:9 (not a registry row)"], probs
    probs, _ = rcp.verify(root, "release.sh", fresh(*full, ("a", "pass", "scripts/release.sh:999", nonce, "")), nonce, env, gates)
    assert len(probs) == 1 and probs[0].startswith("EXTRA receipt: a at scripts/release.sh:999 is not an expected site"), probs
    # the conditional pip-suite site: a PASS, or an allowlisted SKIP whose precondition holds -- nothing else
    probs, _ = rcp.verify(root, "release.sh", fresh(*full[:3]), nonce, env, gates)
    assert probs == ["MISSING receipt: conditional gate site pip-suite at scripts/release.sh:19 has neither a PASS receipt nor "
                     "an allowlisted SKIP receipt (a gate that does not run must say so with a reasoned skip)"], probs
    skip = ("pip-suite", "skipped", "scripts/release.sh:17", nonce, "PIP_GATE_DEFER")
    probs, _ = rcp.verify(root, "release.sh", fresh(*full[:3], skip), nonce, {"PIP_GATE_DEFER": "1"}, gates)
    assert probs == [], probs
    probs, _ = rcp.verify(root, "release.sh", fresh(*full[:3], skip), nonce, {"PIP_GATE_DEFER": "0"}, gates)
    assert len(probs) == 2 and "precondition PIP_GATE_DEFER='1' does not hold" in probs[0], probs
    probs, _ = rcp.verify(root, "release.sh", fresh(*full[:3], ("pip-suite", "skipped", "scripts/release.sh:17", nonce, "flaky")), nonce, env, gates)
    assert len(probs) == 2 and "reason 'flaky' is NOT allowlisted" in probs[0], probs
    # A.16: the cargo-test receipt's log must sum to the platform pin
    probs, _ = rcp.verify(root, "release.sh", fresh(*full, cargo_log="test result: ok. 41 passed; 0 failed\n"), nonce, env, gates)
    assert probs == ["COUNT MISMATCH for cargo-test at scripts/release.sh:11: the receipt log sums to 41, the pin "
                     "'cargo_test_workspace' is 42 (A.16 count, don't time: a NARROWED run, or tests were added/removed "
                     "without a reviewed pin update)"], probs
    # a vacuous expectation (no registered gate reachable) cannot be GREEN
    probs, _ = rcp.verify(root, "release.sh", fresh(), nonce, env, [])
    assert probs and probs[0].startswith("VACUOUS"), probs
    # malformed receipt file
    d = fresh(*full)
    (d / "zz.receipt").write_text("gate=a\n", encoding="utf-8")
    probs, _ = rcp.verify(root, "release.sh", d, nonce, env, gates)
    assert probs == ["MALFORMED receipt zz.receipt: missing field(s) ['kind', 'site', 'driver', 'nonce', 'rc', 'reason', 'log', 'instance']"], probs


def test_r8_receipt_lints_red_on_each_planted_form(tmp_path):
    # opus r7 B-2, the STATIC half: every shell driver enters the runner first, wraps every registered gate line in
    # `gate <its id>`, every irreversible step in `gate_publish`, every skip in an allowlisted `gate_skip`, and never
    # names the receipt internals. GREEN-BEFORE on the idiom; each planted form RED with its own R8 reason.
    G = "gate a python scripts/verify_a.py || die x"
    root = _tree(tmp_path, release_line='die() { echo "$*"; exit 1; }\n' + G, receipts=True)
    assert _check(root, receipts=True) == [], _check(root, receipts=True)
    rel = root / "scripts" / "release.sh"

    def red(body: str, *needles, **kw):
        rel.write_text(RECEIPT_HDR + 'die() { echo "$*"; exit 1; }\n' + body + "\n", encoding="utf-8", newline="\n")
        probs = _check(root, receipts=True, **kw)
        assert _has(probs, "R8", *needles), (body, probs)
        return probs
    red("python scripts/verify_a.py || die x", "WITHOUT the `gate <id>` receipt wrapper", "['a']")
    red("gate b python scripts/verify_a.py || die x", "`gate b` wraps a command of ['a']")
    red("gate a python scripts/other.py || die x\n" + G, "`gate a` wraps `python scripts/other.py`, which is not a registered gate")
    red("gate a", "`gate` needs an id and a command")
    red('x="$GATE_RECEIPT_DIR"\n' + G, "names 'GATE_RECEIPT_DIR'")        # (an echo is prose, not code)
    red("_gate_write 1 pass a x 0 ''\n" + G, "names '_gate_write'")
    # opus r10 N-3: the namespace is decided by CTX_NS (the ONE `_gate_ns_re` line), not a second list -- a name the
    # old list missed, a future `_GATE_*` name (forging the observed rc of N-2), `set -a`/allexport, `${!_GATE@}`
    red("echo x; y=$_GATE_PWD0\n" + G, "names '_GATE_PWD0'")
    # r11 A: a line is never dropped by its FIRST word -- every command segment is classified, and the private-name
    # lint reads prose + heredoc bodies too (they EXPAND the name)
    red('die "x" || y=$_GATE_PWD0\n' + G, "names '_GATE_PWD0'")
    red('echo "ctx=$_GATE_PWD0"\n' + G, "names '_GATE_PWD0'")
    red("cat <<EOF\n$_GATE_PWD0\nEOF\n" + G, "names '_GATE_PWD0'")
    assert not _has(_check_text(root, RECEIPT_HDR + 'die() { echo "$*"; exit 1; }\necho "a; b | c" && printf x\n'
                                + G + "\n"), "R8"), "an all-prose line (quoted separators) is not code"
    red("_GATE_LAST_RC=3\n" + G, "names '_GATE_LAST_RC'")
    red("set -a\n" + G, "names 'set -a'")
    red("set -o allexport\n" + G, "names 'set -o allexport'")
    red('export "${!_GATE@}"\n' + G, "names '${!_GATE@}'")
    assert not _has(_check_text(root, RECEIPT_HDR + "set -euo pipefail\nset -f\nPYTHS_GATE_SITE=x\n" + G + "\n"), "R8")
    red(G + "\ngit push origin main", "irreversible `git push origin main` is not wrapped in `gate_publish`")
    red(G + '\nnpm publish --access public', "irreversible `npm publish --access public`")
    assert not _has(_check_text(root, RECEIPT_HDR + G + "\ngate_publish git push origin main\n"), "R8", "irreversible")
    red("gate_skip a not-today\n" + G, "`gate_skip a not-today` is not an allowlisted skip")
    ok_skip = {("a", "release.sh"): {"not-today": {"why": "test", "env": None, "covers": ()}}}
    assert not _has(_check_text(root, RECEIPT_HDR + "gate_skip a not-today\n" + G + "\n", skip_ok=ok_skip), "R8")
    assert _has(_check_text(root, RECEIPT_HDR + G + "\n", skip_ok=ok_skip), "R8", "stale SKIP_OK", "not-today")
    # the enter idiom: missing, or after a gate line
    rel.write_text("#!/usr/bin/env bash\n" + G + "\n", encoding="utf-8", newline="\n")
    assert _has(_check(root, receipts=True), "R8", "does not `source .../scripts/gate_lib.sh` and then `gate_run_enter")
    rel.write_text('#!/usr/bin/env bash\nsource "$(dirname "${BASH_SOURCE[0]}")/gate_lib.sh"\n' + G + '\ngate_run_enter "$@"\n',
                   encoding="utf-8", newline="\n")
    assert _has(_check(root, receipts=True), "R8", "runs a registered gate BEFORE gate_run_enter")
    # the R2 EXIT lint sees `exec` too (the r7 form): before the last gate line it is a SUCCESS exit
    rel.write_text(RECEIPT_HDR + 'command -v lake >/dev/null 2>&1 || { echo skip; exec true; }\n' + G + "\n", encoding="utf-8", newline="\n")
    assert _has(_check(root, receipts=True), "R2", "SUCCESS exit `exec true`")
    # the real shell drivers on this tree are clean under R8 (whichever tree kind this is)
    assert not [p for p in gr.check(REPO, "auto") if p.startswith("R8")]


def _check_text(root: Path, text: str, **kw):
    (root / "scripts" / "release.sh").write_text(text, encoding="utf-8", newline="\n")
    return _check(root, receipts=True, **kw)




# ====================================================================================== opus r8 (PLAN Addendum 9)
PRETAG_ROWS = frozenset({"verify-wheel-license", "verify-wheel-clean", "readme-spots", "lint-release-workflows",
                         "guard-tag-version", "verify-scaffolder-mirror", "prepare-payloads", "verify-runtime-mirror",
                         # #534 C1 (requirements 4.8): the CORE-MATH blob gates pretag_gate.py runs
                         "crm-blob-reproducible", "crm-source-provenance", "crm-feature-scan", "crm-flag-independence",
                         "crm-cast-trap", "crm-notices",
                         # main: the CR JS lanes (#534 C6) and the LINC table / binding gates (linc3) pretag runs
                         "crm-js", "crm-js-fresh", "crm-js-host-math", "linc-binding", "linc-table"})
# a Python stand-in gate that REPORTS what a gate's child inherits (the GATE_* names) and tries the library itself
VERIFY_A_PROBE = """import json, os, subprocess, sys
d = os.environ.get("SYN_ENV_DUMP")
if d:
    # #602: the SAME bash the test drives release.sh with (TEST_BASH) -- a bare "bash" is resolved by CreateProcess,
    # which searches System32 BEFORE PATH, so on a Windows box with WSL it ran C:/Windows/System32/bash.exe (WSL):
    # lib_rc 1 + empty stderr whenever the WSL distro was not up, rc 2 by accident when it was (host-dependent)
    r = subprocess.run([os.environ["TEST_BASH"], "-c", "source scripts/gate_lib.sh; gate gate-registry true"], capture_output=True, text=True)
    json.dump({"gate_env": sorted(k for k in os.environ if k.startswith(("GATE_", "_GATE_"))),
               "cfg_env": sorted(k for k in os.environ if k.startswith("PYTHS_") and ("GATE" in k or "RECEIPTS" in k)),
               "lib_rc": r.returncode,
               "lib_err": r.stderr}, open(d, "w", encoding="utf-8"))
print('a')
"""
NESTED_GATES = SYN_RELEASE_GATES + [
    gr._gate("b", ["scripts/verify_b.py"], "scripts/verify_b.py", ["pip_suite_gate.sh"], [("test", "t::t")])]
NESTED_GATES[0] = dict(NESTED_GATES[0], controls=[("test", "t::t"), ("selftest", "scripts/selftest_a.py")])
NESTED_PIP = RECEIPT_HDR + "gate b python scripts/verify_b.py\necho 'PIP-GATE: FULL PASS'\n"
SYN_CTL_LINE = "gate_control a python scripts/selftest_a.py || die x"
SYN_PIP_LINE = '  gate pip-suite bash scripts/pip_suite_gate.sh || die "pip suite RED"'
SYN_NESTED_PIP_LINE = '  ( cd "$MIRROR" && gate pip-suite bash scripts/pip_suite_gate.sh ) || die "pip suite RED"'


def _synthetic_nested_repo(tmp: Path) -> tuple[Path, Path]:
    """The synthetic release repo (+ a second clone at `$ROOT/../pythscribe-public`, exactly release.sh's DEFAULT
    mirror location) whose pip_suite_gate.sh is a real NESTED DRIVER (enters the runner, runs gate `b`) invoked
    from the mirror with `MIRROR` an UNEXPORTED shell variable -- the r8 B-1/B-2/B-4 shape."""
    import json
    root = _synthetic_release_repo(tmp)
    (root / "scripts" / "verify_a.py").write_text(VERIFY_A_PROBE, encoding="utf-8", newline="\n")
    (root / "scripts" / "verify_b.py").write_text("print('b')\n", encoding="utf-8", newline="\n")
    (root / "scripts" / "selftest_a.py").write_text("print('selftest a')\n", encoding="utf-8", newline="\n")
    (root / "scripts" / "pip_suite_gate.sh").write_text(NESTED_PIP, encoding="utf-8", newline="\n")
    (root / "scripts" / "gate_registry.py").write_text(
        REGISTRY_SHIM % (repr(str(REPO / "scripts" / "gate_registry.py")), repr(json.dumps(NESTED_GATES))),
        encoding="utf-8", newline="\n")
    rel = SYN_RELEASE_SH.replace(SYN_PIP_LINE, SYN_NESTED_PIP_LINE).replace(
        'ORACLE="py -3.14"\n', 'ORACLE="py -3.14"\nMIRROR="$ROOT/../pythscribe-public"\n').replace(
        SYN_GATE_LINE, SYN_GATE_LINE + "\n" + SYN_CTL_LINE)
    (root / "scripts" / "release.sh").write_text(rel, encoding="utf-8", newline="\n")
    _write_syn_manifest(root)
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "core.autocrlf=false"]
    subprocess.run(git + ["add", "-A"], check=True, capture_output=True, timeout=60)
    subprocess.run(git + ["commit", "-q", "-m", "nested"], check=True, capture_output=True, timeout=60)
    mirror = tmp / "pythscribe-public"
    subprocess.run(["git", "clone", "-q", str(root), str(mirror)], check=True, capture_output=True, timeout=60)
    return root, mirror


def test_run_context_is_a_handoff_never_ambient(tmp_path):
    # opus r8 B-1 / B-2 / S-5 (Addendum 9 class 1): the run context reaches a process ONLY as a per-child handoff
    # minted for that driver file; nothing a gate spawns inherits it; an inherited variable is refused; a nested
    # driver run from the mirror sites its receipts against ITS OWN tree root (no MIRROR variable involved); a
    # sub-driver that never enters the runner is RED; an unresolvable root is a refusal, not a mangled site.
    import json
    gate(shutil.which("bash") is not None and shutil.which("git") is not None, "bash + git")
    root, mirror = _synthetic_nested_repo(tmp_path)
    stubs = _mini_stubs(tmp_path)
    dump = tmp_path / "child-env.json"
    # (e) GREEN, transitively verified: release.sh's own sites + the nested driver's `b` site (repo-relative although
    # it ran from the mirror) + the control receipt; MIRROR is never exported
    r = _run_synthetic(root, stubs, {"SYN_ENV_DUMP": str(dump)})
    assert r.returncode == 0 and rcp.PASS_LINE in r.stdout and "gates GREEN. Publish withheld" in r.stdout, r.stdout + r.stderr
    exp = rcp.expected(root, "release.sh", NESTED_GATES)
    assert ("b", "scripts/pip_suite_gate.sh:5") in exp["required"] | exp["cond"], exp
    assert exp["control"] == {("a", "scripts/release.sh:12")}, exp["control"]
    # (a) the gate's child saw NO run context -- only the site label and the interpreter config
    seen = json.loads(dump.read_text(encoding="utf-8"))
    assert seen["gate_env"] == [] and "PYTHS_GATE_SITE" in seen["cfg_env"], seen   # (codex r9 B-1: BOTH prefixes)
    # (b) ...so the library itself refuses to write anything for it (no dir, no nonce: nothing to forge with)
    assert seen["lib_rc"] == 2 and "outside a gate run" in seen["lib_err"], seen
    # (c) an inherited legacy run variable at top level: REFUSED (fail closed), never "nested"
    r = _run_synthetic(root, stubs, {"GATE_RUN_NONCE": "outer.123"})
    assert r.returncode == 2 and "never ambient" in r.stderr and "GATE_RUN_NONCE" in r.stderr, r.stdout + r.stderr
    # (d) a handoff minted for ANOTHER driver: refused
    other = tmp_path / "other"
    other.mkdir()
    tok = rcp.mint(other, "n1", str(root), "lean_gate.sh", "lean_gate.sh")
    r = _run_synthetic(root, stubs, {rcp.HANDOFF_VAR: str(tok)})
    assert r.returncode == 2 and "minted for driver 'lean_gate.sh', not for 'release.sh'" in r.stderr, r.stderr
    assert not tok.exists()                        # single use: consumed (and refused), never reusable
    # (f) the nested driver replaced by a file that never enters the runner (an early exit before the idiom): the
    # handoff stays unconsumed -> RED, and `b` is MISSING
    pip = mirror / "scripts" / "pip_suite_gate.sh"
    orig = pip.read_text(encoding="utf-8")
    pip.write_text("#!/usr/bin/env bash\nexit 0\n" + orig.split("\n", 1)[1], encoding="utf-8", newline="\n")
    r = _run_synthetic(root, stubs)
    assert r.returncode != 0 and "never entered the runner (handoff unconsumed)" in r.stdout + r.stderr, r.stdout + r.stderr
    pip.write_text(orig, encoding="utf-8", newline="\n")
    # (f') a non-driver stub in its place: no handoff is minted, the nested site is simply MISSING -> RED
    pip.write_text("#!/usr/bin/env bash\necho 'PIP-GATE: FULL PASS'\n", encoding="utf-8", newline="\n")
    r = _run_synthetic(root, stubs)
    assert r.returncode == 1 and "MISSING receipt" in r.stderr and "b at scripts/pip_suite_gate.sh:5" in r.stderr, r.stderr
    pip.write_text(orig, encoding="utf-8", newline="\n")
    # (h) the S-1 shape on the control: the paired selftest behind a builtin probe leaves no control receipt -> RED
    rel = root / "scripts" / "release.sh"
    rel_orig = rel.read_text(encoding="utf-8")
    rel.write_text(rel_orig.replace(SYN_CTL_LINE, '[ -z "${CI:-}" ] || ' + SYN_CTL_LINE), encoding="utf-8", newline="\n")
    r = _run_synthetic(root, stubs, {"CI": ""})
    # (r13: the manifest DECLARES the control site unconditional -- a new condition wrapping it cannot make it optional)
    assert r.returncode == 1 and "MISSING receipt: control of gate a at scripts/release.sh:12" in r.stderr, r.stderr
    rel.write_text(rel_orig, encoding="utf-8", newline="\n")
    # (g) no git tree around the invocation: the top-level runner REFUSES (no root), it does not mangle sites
    nogit = tmp_path / "nogit"
    nogit.mkdir()
    env = {k: v for k, v in os.environ.items() if not rcp.in_ctx_ns(k)}
    env["PATH"] = str(stubs) + os.pathsep + env.get("PATH", "")
    r = subprocess.run([shutil.which("bash"), str(root / "scripts" / "release.sh"), "v0.0.1"], cwd=str(nogit), env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert r.returncode == 2 and "not inside a git tree" in r.stderr, r.stdout + r.stderr



NS_MUTANT = ("_gate_ns_re='^_?GATE_'", "_gate_ns_re='^GATE_'")      # the namespace narrowed to one prefix
NS_UNEXPORT = "export -n _GATE_NONCE _GATE_DIR _GATE_ROOT _GATE_DRIVER _GATE_PWD0"


def test_run_context_namespace_is_refused_at_entry_and_never_inherited(tmp_path):
    # codex r9 B-1 (the CLASS: the run context is identified by a NAME PREFIX, and an inherited EXPORT attribute
    # survives an assignment). `env _GATE_NONCE= _GATE_DIR= bash scripts/release.sh` used to make the live nonce and
    # receipt dir EXPORTED to every child (forgery re-opened; the r8 leak control checked only `GATE_`). The ONE
    # namespace (gate_lib.sh `_gate_ns_re`, parsed by gate_receipts.CTX_NS, used by core.clean_git_env) covers BOTH
    # prefixes; a driver refuses ANY name in it but the one GATE_RUN_CTX handoff; the private state is un-exported
    # and asserted so; the scrub pops the whole namespace.
    import json
    gate(shutil.which("bash") is not None and shutil.which("git") is not None, "bash + git")
    assert rcp.CTX_NS.pattern == "^_?GATE_" and rcp.in_ctx_ns("_GATE_NONCE") and rcp.in_ctx_ns("GATE_X")
    assert not rcp.in_ctx_ns("PYTHS_GATE_SITE") and not rcp.in_ctx_ns("PIP_GATE_PYTHON")
    root, _mirror = _synthetic_nested_repo(tmp_path)
    stubs = _mini_stubs(tmp_path)
    dump = tmp_path / "child-env.json"
    lib = root / "scripts" / "gate_lib.sh"
    lib_orig = lib.read_text(encoding="utf-8")
    assert NS_MUTANT[0] in lib_orig and NS_UNEXPORT in lib_orig

    def repro(extra):
        dump.unlink(missing_ok=True)
        return _run_synthetic(root, stubs, {**extra, "SYN_ENV_DUMP": str(dump)})

    # (1) codex's EXACT reproducer (pre-exported EMPTY private names) and each prefix/name alone: REFUSED at entry,
    # before any gate ran (no child env dump), naming the variable
    for extra, name in (({"_GATE_NONCE": "", "_GATE_DIR": ""}, "_GATE_NONCE"), ({"_GATE_ROOT": "/x"}, "_GATE_ROOT"),
                        ({"_GATE_DRIVER": ""}, "_GATE_DRIVER"), ({"GATE_RUN_NONCE": "outer.1"}, "GATE_RUN_NONCE"),
                        ({"GATE_ANYTHING_NEW": ""}, "GATE_ANYTHING_NEW"), ({"GATE_SITE": "s:1"}, "GATE_SITE")):
        r = repro(extra)
        assert r.returncode == 2 and "REFUSED" in r.stderr and name in r.stderr, (extra, r.stdout + r.stderr)
        assert not dump.exists(), extra
    # (2) a GREEN run: the gate's descendant sees NO name under EITHER prefix (the probe spells both prefixes itself,
    # independent of the library's definition), only the renamed site/interpreter config
    r = repro({})
    assert r.returncode == 0 and rcp.PASS_LINE in r.stdout, r.stdout + r.stderr
    seen = json.loads(dump.read_text(encoding="utf-8"))
    assert seen["gate_env"] == [], seen
    assert "PYTHS_GATE_SITE" in seen["cfg_env"], seen
    # (3) the Python twin refuses the same names, and the scrub authority pops the whole namespace
    with pytest.raises(rcp.Refused, match="_GATE_NONCE"):
        rcp.refuse_ambient({"_GATE_NONCE": ""}, "x")
    rcp.refuse_ambient({rcp.HANDOFF_VAR: "t", "PYTHS_GATE_SITE": "s"}, "x")          # the handoff alone is fine
    assert rcp.scrub({rcp.HANDOFF_VAR: "t", "_GATE_DIR": "", "GATE_Z": "1", "KEEP": "1"}) == {"KEEP": "1"}
    # (4) MUTANT: the namespace narrowed to `GATE_` and the un-export removed -- the reproducer is no longer refused and
    # the descendant INHERITS the live private context: both controls above go RED
    lib.write_text(lib_orig.replace(*NS_MUTANT).replace(NS_UNEXPORT, ":"), encoding="utf-8", newline="\n")
    try:
        r = repro({"_GATE_NONCE": "", "_GATE_DIR": ""})
        assert "REFUSED" not in r.stderr, r.stderr                           # control (1) would be RED
        seen = json.loads(dump.read_text(encoding="utf-8"))
        assert {"_GATE_NONCE", "_GATE_DIR"} <= set(seen["gate_env"]), seen   # control (2) would be RED
    finally:
        lib.write_text(lib_orig, encoding="utf-8", newline="\n")

def _receipts_for(root: Path, driver: str, d: Path, nonce: str, *, omit: str | None = None, param_mode=True, exp=None, env=()):
    """Receipts a run of `driver` leaves when every expected site passes -- a looped site once per REGISTERED instance
    except `omit` (the codex r9 B-2 mutant `[ "$c" != <omit> ] || continue` in the loop). `param_mode=False` writes
    them the pre-r10 way (no instance). A site of a switch that `env` does not set is not reached."""
    exp = exp or rcp.expected(root, driver)
    off = {k for k, (var, value) in exp["when"].items() if dict(env).get(var) != value}

    def w(g, kind, site):
        insts = exp["param"].get((g, site)) if param_mode else None
        for c in ([i for i in insts if i != omit] if isinstance(insts, list) else [""]):
            log = f"{g}.{abs(hash((site, c)))}.log"
            cnt = exp["ids"][g].get("count")
            (d / log).write_text(f"test result: ok. {gr.expected_count(root, cnt['pin'])} passed\n" if cnt else "",
                                 encoding="utf-8")
            rcp.write(d, g, kind, site, driver, nonce, 0, "", log, instance=c)
    for g, s in (exp["required"] | exp["cond"]) - off:
        w(g, "pass", s)
    for g in exp["gate_only"]:
        w(g, "pass", f"scripts/{driver}:1")
    for g, f in exp["nested"]:
        w(g, "pass", f + ":1")
    for g, s in exp["control"] | exp["control_cond"]:
        w(g, "control", s)
    return exp


@dev_only("scripts/release.sh")   # the corpus loops are release.sh's
def test_looped_gate_site_binds_every_registered_instance(tmp_path, monkeypatch):
    # codex r9 B-2 (the CLASS: a parametrized gate site inside a loop was satisfied by ONE iteration -- obligations
    # reduced to (gate, site)). On the REAL release.sh: the corpus loops' sites are PARAMETRIZED, their instance set is
    # the ONE authority release.sh's $CORPORA reads (`tools.evidence.core subjects conformance-harness`), and codex's
    # exact mutant -- `[ "$c" != micropython ] || continue` in BOTH loops -- is RED naming the instance at each site.
    gate(shutil.which("git") is not None, "git")
    import subprocess as sp
    authority = sp.run([sys.executable, *gr.PARAMETRIZED[("conformance-harness", "release.sh")]["source"]], cwd=str(REPO),
                       capture_output=True, text=True, check=True).stdout.split()
    assert "micropython" in authority and len(authority) >= 2, authority
    exp = rcp.expected(REPO, "release.sh")
    looped = sorted(s for (g, s) in exp["param"] if g == "conformance-harness")
    assert len(looped) == 2 and all(exp["param"][("conformance-harness", s)] == sorted(authority) for s in looped), exp["param"]
    nonce = "n-r10"

    def run(name, **kw):
        d = tmp_path / name
        d.mkdir()
        _receipts_for(REPO, "release.sh", d, nonce, exp=exp, **kw)
        return d, rcp.verify(REPO, "release.sh", d, nonce)[0]
    # GREEN: every registered corpus at both sites
    _d, probs = run("all")
    assert probs == [], probs
    # codex's exact mutant: micropython skipped in both loops -> RED, one MISSING per looped site, naming the instance
    d_mut, probs = run("mutant", omit="micropython")
    assert len(probs) == 2 and all(p.startswith("MISSING receipt: gate conformance-harness at ") and
                                   "instance micropython" in p for p in probs), probs
    assert {p.split(" at ")[1].split(" ")[0] for p in probs} == set(looped), probs
    # (the per-instance `oracle-error` WARN skip is exercised at RUNTIME, through the real gate_skip line, by
    # test_oracle_error_skip_end_to_end_under_the_runner -- opus r10 N-1: a planted receipt sited at the `gate` line
    # is a site the shipped gate_skip never produces, so it cannot bind the shipped path)
    # a receipt for an UNREGISTERED instance, or an instance-less receipt at a looped site: EXTRA (RED)
    d, _ = run("extra")
    rcp.write(d, "conformance-harness", "pass", looped[0], "release.sh", nonce, 0, "", "", instance="bogus")
    rcp.write(d, "conformance-harness", "pass", looped[0], "release.sh", nonce, 0, "", "")
    probs = rcp.verify(REPO, "release.sh", d, nonce)[0]
    assert len(probs) == 2 and all("EXTRA receipt" in p for p in probs) and any("'bogus'" in p for p in probs), probs
    # the instance authority cannot be read -> RED (fail closed), never a silently empty obligation
    monkeypatch.setitem(gr.PARAMETRIZED, ("conformance-harness", "release.sh"),
                        dict(gr.PARAMETRIZED[("conformance-harness", "release.sh")], source=("-c", "raise SystemExit(3)")))
    probs = rcp.verify(REPO, "release.sh", tmp_path / "all", nonce)[0]
    assert any(p.startswith("PARAMETRIZED conformance-harness") for p in probs), probs
    monkeypatch.undo()
    # MUTANT of the verifier: obligations reduced to (gate, site) (the pre-r10 model: no per-site instance set) --
    # the mutant run's receipts go GREEN again: the control above is what binds the loop
    real_expected = rcp.expected
    monkeypatch.setattr(rcp, "expected", lambda *a, **k: dict(real_expected(*a, **k), param={}))
    d = tmp_path / "reduced"
    d.mkdir()
    _receipts_for(REPO, "release.sh", d, nonce, exp=dict(exp, param={}), param_mode=False)
    assert rcp.verify(REPO, "release.sh", d, nonce)[0] == []


SYN_CORPUS_SRC = ("-E", "-s", "-S", "-m", "tools.evidence.core", "subjects", "conformance-harness")
SYN_CORPUS_CORE = ("import sys\n"
                   "if sys.argv[1:] == ['subjects', 'conformance-harness']:\n"
                   "    sys.stdout.buffer.write(b'A\\nB\\n')\n")      # LF bytes, as the real core writes
SYN_CORPUS_LOOP = ('CORPORA="$(python -E -s -S -m tools.evidence.core subjects conformance-harness)" || die "no corpora"\n'
                   'for c in $CORPORA; do\n'
                   '  gate h@"$c" python scripts/verify_h.py "$c" || die "h RED: $c"\n'
                   'done\n')
SYN_OMIT = ('for c in $CORPORA; do\n', 'for c in $CORPORA; do\n  [ "$c" != B ] || continue\n')


def _synthetic_corpora_repo(tmp_path: Path, loop: str, verify_h: str, skip_ok: dict | None = None) -> Path:
    """The synthetic release repo + a looped gate `h` over $CORPORA (A, B) read from the ONE authority (a stub
    tools.evidence.core), its PARAMETRIZED row, and optional SKIP_OK rules for `h` -- the real runner + verifier."""
    import json
    gate(shutil.which("bash") is not None and shutil.which("git") is not None, "bash + git")
    root = _synthetic_release_repo(tmp_path)
    (root / "scripts" / "verify_h.py").write_text(verify_h, encoding="utf-8", newline="\n")
    (root / "tools" / "evidence").mkdir(parents=True)
    (root / "tools" / "__init__.py").write_text("", encoding="utf-8")
    (root / "tools" / "evidence" / "__init__.py").write_text("", encoding="utf-8")
    (root / "tools" / "evidence" / "core.py").write_text(SYN_CORPUS_CORE, encoding="utf-8", newline="\n")
    gates = SYN_RELEASE_GATES + [gr._gate("h", ["scripts/verify_h.py"], "scripts/verify_h.py", ["release.sh"],
                                          [("test", "t::t")])]
    param = {"h|release.sh": {"list_var": "CORPORA", "loop_var": "c", "source": list(SYN_CORPUS_SRC), "why": "t"}}
    shim = (REGISTRY_SHIM % (repr(str(REPO / "scripts" / "gate_registry.py")), repr(json.dumps(gates)))
            + "PARAMETRIZED.clear()\nPARAMETRIZED.update({tuple(k.split('|')): dict(v, source=tuple(v['source'])) "
              f"for k, v in json.loads({json.dumps(json.dumps(param))}).items()}})\n")
    if skip_ok:
        shim += (f"SKIP_OK = dict(SKIP_OK)\nSKIP_OK[('h', 'release.sh')] = {{r: dict(v, covers=tuple(v['covers']), "
                 f"sites=tuple(v['sites'])) for r, v in json.loads({json.dumps(json.dumps(skip_ok))}).items()}}\n")
    (root / "scripts" / "gate_registry.py").write_text(shim, encoding="utf-8", newline="\n")
    rel = root / "scripts" / "release.sh"
    rel.write_text(SYN_RELEASE_SH.replace(SYN_GATE_LINE, loop + SYN_GATE_LINE), encoding="utf-8", newline="\n")
    _write_syn_manifest(root, {"h": skip_ok} if skip_ok else None)
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t.invalid", "-c", "core.autocrlf=false"]
    subprocess.run(git + ["add", "-A"], check=True, capture_output=True, timeout=60)
    subprocess.run(git + ["commit", "-q", "-m", "corpora"], check=True, capture_output=True, timeout=60)
    return root


def test_looped_site_end_to_end_under_the_runner_with_synthetic_corpora(tmp_path):
    # codex r9 B-2, the RUNTIME control with SYNTHETIC corpora A/B (the C28 shape: release_drills shims the verifier's
    # `py` call, so the omitted-instance control runs HERE, through the real gate_lib.sh runner + gate_receipts verify):
    # a synthetic release.sh loops `gate h@"$c"` over $CORPORA read from the ONE authority (a stub
    # tools.evidence.core printing A, B); GREEN; codex's mutant shape -- `[ "$c" != B ] || continue` -- is RED naming
    # instance B; the verifier's expected instances come from the same authority argv.
    root = _synthetic_corpora_repo(tmp_path, SYN_CORPUS_LOOP, "import sys\nprint('h', sys.argv[1])\n")
    rel = root / "scripts" / "release.sh"
    stubs = _mini_stubs(tmp_path)
    r = _run_synthetic(root, stubs)
    assert r.returncode == 0 and rcp.PASS_LINE in r.stdout and "h A" in r.stdout and "h B" in r.stdout, r.stdout + r.stderr
    # the mutant: corpus B skipped in the loop -> RED at verify, naming the omitted REGISTERED instance
    rel.write_text(rel.read_text(encoding="utf-8").replace(*SYN_OMIT), encoding="utf-8", newline="\n")
    r = _run_synthetic(root, stubs)
    assert r.returncode == 1 and "h A" in r.stdout and "h B" not in r.stdout, r.stdout + r.stderr
    missing = [ln for ln in r.stderr.splitlines() if "MISSING receipt" in ln]
    assert len(missing) == 1 and "gate h at scripts/release.sh:" in missing[0] and "instance B" in missing[0], r.stderr

def test_r8_looped_gate_site_must_be_parametrized(tmp_path, monkeypatch):
    # codex r9 B-2, the STATIC half: every `gate` / `gate_control` / `gate_skip` line inside a for/while/until loop must
    # be `<id>@"$<loop_var>"` with a PARAMETRIZED row whose list variable the driver assigns from the ONE instance
    # authority; `@` outside a loop and a stale row are RED. GREEN-BEFORE on the idiom, each planted form RED.
    G = "gate a python scripts/verify_a.py || die x"
    root = _tree(tmp_path, release_line='die() { echo "$*"; exit 1; }\n' + G, receipts=True)
    rel = root / "scripts" / "release.sh"
    P = {("a", "release.sh"): {"list_var": "XS", "loop_var": "x", "source": ("-m", "m", "subjects", "a"), "why": "t"}}
    ASSIGN = 'XS="$(python -m m subjects a)"\n'
    LOOP = 'for x in $XS; do\n  gate a@"$x" python scripts/verify_a.py || die x\ndone'

    def r8(body: str, param=None):
        monkeypatch.setattr(gr, "PARAMETRIZED", P if param is None else param)
        rel.write_text(RECEIPT_HDR + 'die() { echo "$*"; exit 1; }\n' + body + "\n", encoding="utf-8", newline="\n")
        return [p for p in _check(root, receipts=True) if p.startswith("R8")]
    assert r8(ASSIGN + LOOP) == []
    # the r9 shape: a looped gate line WITHOUT its instance (one iteration would satisfy the loop)
    assert any("runs inside the loop `for x in $XS`" in p for p in r8(ASSIGN + LOOP.replace('a@"$x"', "a"))), "no instance"
    # the same in a while loop (a pipeline-fed read loop) and around a gate_skip
    assert any("runs inside the loop `while read -r x`" in p
               for p in r8(ASSIGN + 'printf "%s\\n" $XS | while read -r x; do\n  ' + G + "\ndone\n" + G))
    # an instance but NO PARAMETRIZED row
    assert any("register ('a', 'release.sh') in gate_registry.PARAMETRIZED" in p for p in r8(ASSIGN + LOOP, param={}))
    # the instance word is not the registered loop variable / the loop is not over the registered list
    assert any("binds the instance" in p for p in r8(ASSIGN + LOOP.replace('a@"$x"', 'a@"$y"')))
    assert any("binds the instance" in p for p in r8(ASSIGN + 'YS="$XS"\n' + LOOP.replace("in $XS", "in $YS")))
    # the list is NOT read from the ONE authority
    assert any("does not assign it from the ONE instance authority" in p
               for p in r8('XS="a b"\n' + LOOP))
    # `@` outside a loop; a stale row
    assert any("OUTSIDE any loop" in p for p in r8(ASSIGN + 'gate a@"$x" python scripts/verify_a.py || die x'))
    assert any("stale PARAMETRIZED (a, release.sh)" in p for p in r8(ASSIGN + G))
    monkeypatch.undo()
    # the REAL drivers: the only looped gate sites are release.sh's two corpus loops (+ the per-instance WARN skip),
    # all parametrized -- the enumeration is mechanical, not prose
    if not (REPO / "scripts" / "release.sh").is_file():                 # the public tree: release.sh is stripped
        assert gr.tree_kind(REPO) == "public" and gr.stripped(REPO, "scripts/release.sh")
        return
    looped = []
    for d in ("release.sh", "pre-push", "pip_suite_gate.sh", "lean_gate.sh"):
        text = (REPO / gr.EP[d]).read_text(encoding="utf-8")
        looped += [(d, c.line, c.words[1][1]) for c in gr._flat_cmds(text)
                   if c.loops and c.words and c.words[0][1] in ("gate", "gate_control", "gate_skip")]
    assert [(d, w) for d, _l, w in looped] == [("release.sh", 'conformance-harness@$c')] * 3, looped
    assert not [p for p in gr.check(REPO, "auto") if p.startswith("R8")]

def test_nested_driver_detection_binds_to_the_registered_drivers():
    # opus r8 B-1: `gate` recognizes a nested DRIVER by the enter idiom at line start (the idiom R8 mandates), so no
    # second list can drift -- the sniff and the registered DriverSpecs must agree in BOTH directions, in Python (this
    # regex) and in the shell (`_gate_is_driver`).
    import gate_fault_injection as fi
    gate(shutil.which("bash") is not None and shutil.which("git") is not None, "bash + git")
    idiom = re.compile(r'^\s*(?:source|\.) .*gate_lib\.sh.*; *gate_run_enter "\$@"|^\s*gate_receipts\.enter_python\(', re.M)
    files = subprocess.run(["git", "-C", str(REPO), "ls-files"], capture_output=True, text=True, timeout=120).stdout.split()
    flagged = set()
    for f in files:
        p = REPO / f
        # plans/ holds records (a review's copy of a small gate among them): nothing runs them, and they are not shipped
        if p.is_file() and not f.startswith("plans/") and idiom.search(p.read_text(encoding="utf-8", errors="replace")):
            flagged.add(f)
    want = {gr.EP[d] for d in fi.DRIVERS if (REPO / gr.EP[d]).is_file()}
    assert flagged == want, (flagged ^ want)
    sh = shutil.which("bash")
    for f in sorted(want):
        r = subprocess.run([sh, "-c", 'source scripts/gate_lib.sh; _gate_is_driver "$1"', "_", f], cwd=str(REPO), timeout=60)
        assert r.returncode == 0, f
    for f in ("scripts/gate_registry.py", "scripts/gate_lib.sh", "scripts/gate_receipts.py", "scripts/evidence_gate.sh"):
        r = subprocess.run([sh, "-c", 'source scripts/gate_lib.sh; _gate_is_driver "$1"', "_", f], cwd=str(REPO), timeout=60)
        assert r.returncode != 0, f


def test_expected_set_is_the_transitive_closure_and_skips_key_on_the_verifying_driver(tmp_path):
    # opus r8 B-4 / S-1 (Addendum 9 class 2), the reviewer's reproducer on the REAL tree: a receipt dir holding every
    # release.sh obligation the r7 verifier knew and ZERO pretag-row receipts must be RED (8 MISSING); pretag's
    # `skip-wheel-build` SKIP is not allowlisted for the verifying driver release.sh; the one legitimate deferral
    # (`ci`) is an explicit allowlisted SKIP; a missing control receipt is RED.
    if gr.tree_kind(REPO) != "dev":                                      # the public tree: release.sh is stripped
        assert gr.tree_kind(REPO) == "public" and gr.stripped(REPO, "scripts/release.sh")
        return
    try:
        pin = gr.expected_count(REPO, "cargo_test_workspace")
    except gr.Prereq as e:
        gate(False, str(e))
    exp = rcp.expected(REPO, "release.sh")
    assert {(g, "scripts/pretag_gate.py") for g in PRETAG_ROWS} <= exp["nested"], exp["nested"]
    assert not (PRETAG_ROWS & exp["gate_only"]), exp["gate_only"]
    assert any(g == "whole-tree-axiom-pin" and s.startswith("scripts/lean_gate.sh:") for g, s in exp["control"]), exp["control"]
    assert any(g == "doc-numbers" and s.startswith("scripts/release.sh:") for g, s in exp["control"]), exp["control"]
    assert any(g == "drift-gate" for g, _s in exp["control_cond"]), exp["control_cond"]
    nonce = "n9"

    def build(*, pretag_pass=False, pretag_skips=(), ci_skip=None, drop_control=False):
        d = tmp_path / f"rcpt-{len(list(tmp_path.iterdir()))}"
        d.mkdir()
        i = 0
        for g, s in sorted((exp["required"] | exp["cond"]) - set(exp["when"])):      # (a line of the fast path is not reached)
            i += 1
            log = f"{i}.log" if g == "cargo-test" else ""
            for inst in exp["param"].get((g, s), [""]):          # codex r9 B-2: a looped site, once per instance
                rcp.write(d, g, "pass", s, "release.sh", nonce, "0", "", log, instance=inst)
            if log:
                (d / log).write_text(f"test result: ok. {pin} passed; 0 failed\n", encoding="utf-8")
        for g in sorted(exp["gate_only"]):
            rcp.write(d, g, "pass", "scripts/release.sh:1", "release.sh", nonce, "0")
        for g, s in sorted(exp["control"] | exp["control_cond"]):
            if drop_control and g == "whole-tree-axiom-pin":
                continue
            rcp.write(d, g, "control", s, "release.sh", nonce, "0")
        if pretag_pass:
            for g in sorted(PRETAG_ROWS - set(pretag_skips)):
                rcp.write(d, g, "pass", "scripts/pretag_gate.py:5", "release.sh", nonce, "0")
        for g in pretag_skips:
            rcp.write(d, g, "skipped", "scripts/pretag_gate.py:1", "release.sh", nonce, "", "skip-wheel-build")
        if ci_skip:
            rcp.write(d, "require-ci-success", "skipped", "scripts/pretag_gate.py:2", "release.sh", nonce, "", ci_skip)
        return d
    env = {"PIP_GATE_DEFER": "0"}
    probs, _ = rcp.verify(REPO, "release.sh", build(), nonce, env)
    # (prepare-payloads / verify-runtime-mirror ALSO have release.sh sites, PASS above: the parent's own receipt for a
    # shared gate id cannot stand in for the nested run's -- the obligation is sited in pretag's file)
    assert sorted(probs) == sorted(f"MISSING receipt: gate {g} run by the nested driver scripts/pretag_gate.py (under release.sh) "
                                   f"left no PASS receipt sited in that driver, and no allowlisted SKIP from it" for g in PRETAG_ROWS), probs
    probs, _ = rcp.verify(REPO, "release.sh", build(pretag_pass=True, pretag_skips=("verify-wheel-license", "verify-wheel-clean")), nonce, env)
    assert any("SKIP receipt for verify-wheel-clean" in p and "NOT allowlisted for the verifying driver "
               "(scripts/gate_manifest.json skips['release.sh']['verify-wheel-clean'])" in p for p in probs), probs
    assert any("MISSING receipt: gate verify-wheel-clean" in p for p in probs), probs
    probs, summary = rcp.verify(REPO, "release.sh", build(pretag_pass=True, ci_skip="ci-deferred-to-release.yml"), nonce, env)
    assert probs == [] and summary.startswith(rcp.PASS_LINE), probs
    probs, _ = rcp.verify(REPO, "release.sh", build(pretag_pass=True, ci_skip="flaky"), nonce, env)
    assert len(probs) == 1 and "require-ci-success" in probs[0] and "'flaky' is NOT allowlisted" in probs[0], probs
    probs, _ = rcp.verify(REPO, "release.sh", build(pretag_pass=True, ci_skip="ci-deferred-to-release.yml", drop_control=True), nonce, env)
    assert probs and all(p.startswith("MISSING receipt: control of gate whole-tree-axiom-pin at scripts/lean_gate.sh:") for p in probs), probs
    # a row with TWO conditional sites (the harness: the Phase-3 ratchet and the Phase-5b emission): the 5b skip
    # (`evidence-already-emitted`, SKIP_OK `sites`) stands in for the emission site ONLY -- the ratchet site stays MISSING
    harness = sorted(s for g, s in exp["cond"] if g == "conformance-harness")
    assert len(harness) == 2, harness
    emit_site = next(s for s in harness if "evidence-already-emitted" in exp["excuse"][("conformance-harness", s)])
    ratchet_site = next(s for s in harness if s != emit_site)
    d = build(pretag_pass=True, ci_skip="ci-deferred-to-release.yml")
    for f in d.glob("*.receipt"):
        if "gate=conformance-harness\n" in f.read_text(encoding="utf-8"):
            f.unlink()
    rcp.write(d, "conformance-harness", "skipped", "scripts/release.sh:1", "release.sh", nonce, "", "evidence-already-emitted")
    probs, _ = rcp.verify(REPO, "release.sh", d, nonce, env)
    corpora = exp["param"][("conformance-harness", ratchet_site)]
    assert sorted(probs) == sorted(f"MISSING receipt: gate conformance-harness at {ratchet_site} instance {c} -- the looped "
                                   f"site ran for other registered instances but left no PASS receipt (nor an allowlisted "
                                   f"SKIP) for {c!r}: one iteration cannot stand in for the loop" for c in corpora), probs
    for c in corpora:
        rcp.write(d, "conformance-harness", "pass", ratchet_site, "release.sh", nonce, "0", instance=c)
    probs, _ = rcp.verify(REPO, "release.sh", d, nonce, env)
    assert probs == [], probs
    # standalone pretag (its OWN verifying run): the diagnostic skip IS allowlisted there, and so is the ci deferral
    d = tmp_path / "pretag-own"
    d.mkdir()
    for g in sorted(PRETAG_ROWS - {"verify-wheel-license", "verify-wheel-clean"}):
        rcp.write(d, g, "pass", "scripts/pretag_gate.py:5", "pretag_gate.py", nonce, "0")
    for g in ("verify-wheel-license", "verify-wheel-clean"):
        rcp.write(d, g, "skipped", "scripts/pretag_gate.py:1", "pretag_gate.py", nonce, "", "skip-wheel-build")
    rcp.write(d, "require-ci-success", "skipped", "scripts/pretag_gate.py:2", "pretag_gate.py", nonce, "", "ci-deferred-to-release.yml")
    probs, _ = rcp.verify(REPO, "pretag_gate.py", d, nonce, env)
    assert probs == [], probs


def test_advisory_terminals_never_contribute_a_gate_and_must_discard_status(tmp_path, monkeypatch):
    # opus r8 B-3 (a): an ADVISORY terminal (pre-push's `|| true` lint) is not faulted by the drill -- and the
    # classification is non-vacuous (R9): it must be EXEMPT, never a registered gate, and every invocation must
    # discard its status; a stale entry is RED. GREEN-BEFORE, then each violation RED with its own reason.
    import gate_fault_injection as fi
    adv = {"scripts/adv.py": "synthetic advisory line"}
    exempt = {**SYN_EXEMPT, "scripts/adv.py": "synthetic advisory (|| true)"}
    root = _tree(tmp_path, release_line="python scripts/verify_a.py\npython scripts/adv.py || true")
    (root / "scripts" / "adv.py").write_text("print('adv')\n", encoding="utf-8")
    assert _check(root, exempt=exempt, advisory=adv) == [], _check(root, exempt=exempt, advisory=adv)
    rel = root / "scripts" / "release.sh"
    rel.write_text("#!/usr/bin/env bash\npython scripts/verify_a.py\npython scripts/adv.py\n", encoding="utf-8", newline="\n")
    assert _has(_check(root, exempt=exempt, advisory=adv), "R9", "exit status LIVE", "scripts/adv.py")
    rel.write_text("#!/usr/bin/env bash\npython scripts/verify_a.py\npython scripts/adv.py || true\n", encoding="utf-8", newline="\n")
    assert _has(_check(root, exempt=SYN_EXEMPT, advisory=adv), "R9", "is not EXEMPT")
    g2 = _gates() + [dict(_gates()[0], id="adv", files=["scripts/adv.py"], cmd="scripts/adv.py")]
    assert _has(_check(root, gates=g2, exempt=exempt, advisory=adv), "R9", "REGISTERED gate file / command")
    rel.write_text("#!/usr/bin/env bash\npython scripts/verify_a.py\n", encoding="utf-8", newline="\n")
    assert _has(_check(root, exempt=exempt, advisory=adv), "R9", "stale ADVISORY_TERMINALS entry")
    # the real registry: the pre-push lint is the one advisory terminal, and it is bound
    assert set(gr.ADVISORY_TERMINALS) == {"tools/evidence/lint.py"}
    assert not [p for p in gr.check(REPO, "auto") if p.startswith("R9")]


def test_r8_control_wrapper_lints_red_on_each_planted_form(tmp_path):
    # opus r8 S-1, the static half: a registered row's paired selftest line must be `gate_control <that id>`.
    G = "gate a python scripts/verify_a.py || die x"
    C = "gate_control a python scripts/selftest_a.py || die x"
    gates = _gates(controls=[("test", "tests/t.py::test_ctl"), ("selftest", "scripts/selftest_a.py")])
    exempt = {**SYN_EXEMPT, "scripts/selftest_a.py": "synthetic selftest (the row's control)"}
    root = _tree(tmp_path, release_line='die() { echo "$*"; exit 1; }\n' + G + "\n" + C, receipts=True)
    (root / "scripts" / "selftest_a.py").write_text("print('selftest')\n", encoding="utf-8")
    assert _check(root, gates=gates, exempt=exempt, receipts=True) == [], _check(root, gates=gates, exempt=exempt, receipts=True)

    def red(body: str, *needles):
        _check_text(root, RECEIPT_HDR + 'die() { echo "$*"; exit 1; }\n' + body + "\n")
        probs = _check(root, gates=gates, exempt=exempt, receipts=True)
        assert _has(probs, "R8", *needles), (body, probs)
    red(G + "\npython scripts/selftest_a.py || die x", "runs the paired selftest of ['a'] WITHOUT the `gate_control <id>`")
    red(G + "\n[ -z \"${CI:-}\" ] || python scripts/selftest_a.py", "runs the paired selftest of ['a'] WITHOUT")
    red(G + "\ngate_control b python scripts/selftest_a.py || die x", "`gate_control b` wraps `python scripts/selftest_a.py`, which is not the registered selftest of 'b'")
    red(G + "\ngate_control a python scripts/other.py || die x\n" + C, "`gate_control a` wraps `python scripts/other.py`")
    red(G + "\ngate_control a", "`gate_control` needs an id and a command")
    red(G + "\ngate a python scripts/selftest_a.py || die x", "`gate a` wraps `python scripts/selftest_a.py`, which is not a registered gate")
    # the real shell drivers on this tree are clean under R8
    assert not [p for p in gr.check(REPO, "auto") if p.startswith("R8")]


def test_corpus_programs_are_data_only_under_a_corpus_manifest(tmp_path):
    # main 4c9c2a7f: a conformance corpus's `programs/**` are the harness's INPUTS (ported upstream tests carry
    # `__main__` guards) -- R3 discovery treats them as data ONLY when the sibling corpus.json declares the corpus; the
    # same file without the manifest is discovered (an unregistered runnable script) as before.
    root = _tree(tmp_path)
    prog = root / "tests" / "conformance" / "demo" / "programs" / "sub" / "t.py"
    prog.parent.mkdir(parents=True)
    prog.write_text('if __name__ == "__main__":\n    print("x")\n', encoding="utf-8")
    assert "tests/conformance/demo/programs/sub/t.py" in gr.discover_scripts(root)
    (root / "tests" / "conformance" / "demo" / "corpus.json").write_text("{}", encoding="utf-8")
    assert "tests/conformance/demo/programs/sub/t.py" not in gr.discover_scripts(root)
    # the harness itself (a registered gate file) and its tooling are still discovered
    assert all(k in gr.discover_scripts(REPO) for k in ("tests/conformance/harness.py", "tests/conformance/vendor.py")
               if (REPO / k).is_file())


def test_clean_git_env_is_the_gate_scrub_authority(monkeypatch):
    # opus r8 B-1 (belt): THE temp-repo env helper drops every GATE_* name, and the receipt module's handoff / legacy
    # names are all GATE_-prefixed, so the helper is bound to them without a second list.
    sys.path.insert(0, str(REPO))
    from tools.evidence import core
    # codex r9 B-1: the namespace covers BOTH prefixes (the library's private `_GATE_*` too) and has ONE definition
    assert all(rcp.in_ctx_ns(v) for v in (rcp.HANDOFF_VAR, *rcp.RUN_ENV_VARS, "_GATE_NONCE", "_GATE_DIR", "GATE_NEW"))
    for k in (rcp.HANDOFF_VAR, *rcp.RUN_ENV_VARS, "GATE_SITE", "_GATE_NONCE", "_GATE_DIR", "_GATE_ROOT"):
        monkeypatch.setenv(k, "x")
    monkeypatch.setenv("KEEP_ME", "1")
    monkeypatch.setenv("PYTHS_GATE_SITE", "kept")          # configuration lives OUTSIDE the namespace
    for env in (core.clean_git_env(), core.isolated_git_env(Path(tempfile.mkdtemp(prefix="scrub-")))):
        kept = [k for k in env if k.startswith(("GATE_", "_GATE_"))]        # names only: a log of this is public
        assert not kept, kept
        assert (env.get("KEEP_ME"), env.get("PYTHS_GATE_SITE")) == ("1", "kept")
    assert rcp.scrub({rcp.HANDOFF_VAR: "t", "GATE_RUN_NONCE": "n", "_GATE_DIR": "", "PYTHS_GATE_SITE": "s"}) \
        == {"PYTHS_GATE_SITE": "s"}
    # the ONE definition: gate_receipts parses gate_lib.sh's line; core scrubs through gate_receipts (no own list)
    lib = (REPO / "scripts" / "gate_lib.sh").read_text(encoding="utf-8")
    assert re.search(r"^_gate_ns_re='\^_\?GATE_'$", lib, re.M), "the namespace definition moved"
    assert core.gate_ctx_ns().pattern == rcp.CTX_NS.pattern == "^_?GATE_"
    core_src = (REPO / "tools" / "evidence" / "core.py").read_text(encoding="utf-8")
    assert 'startswith("GATE_")' not in core_src and "ns.match(k)" in core_src
    # a tree that hosts no receipt runner (no scripts/gate_lib.sh: the selftest / skeleton copies of tools/evidence):
    # still scrubbed by the fallback pattern (opus r10 N-4: never None / scrub nothing); a MOVED definition -> fail closed
    bare = Path(tempfile.mkdtemp(prefix="nolib-"))
    assert core.gate_ctx_ns(bare).pattern == "^_?GATE_"
    (bare / "scripts").mkdir()
    (bare / "scripts" / "gate_lib.sh").write_text("# no definition\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="namespace is undefined"):
        core.gate_ctx_ns(bare)


def test_drill_interposition_exempts_the_machinery_and_mimics_real_results(tmp_path):
    # r11 B: the drill's sitecustomize is on PYTHONPATH for the receipt VERIFIER too. (1) a subprocess.run made from the
    # gate machinery (gate_registry.param_instances under gate_receipts verify) must run for REAL -- never logged,
    # counted or faulted; (2) a stubbed call returns what subprocess.run really returns (bytes unless text=, None when
    # not captured, CalledProcessError under check=True). RED before: the lookup got the stub's str stdout and crashed
    # on `.decode`, and the drill counted/faulted it as an occurrence of `-m tools.evidence.core`.
    import gate_fault_injection as fi
    py = tmp_path / "py"
    py.mkdir()
    (py / "sitecustomize.py").write_text(fi.SITECUSTOMIZE, encoding="utf-8", newline="\n")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "gate_registry.py").write_text(
        "import subprocess, sys\ndef look():\n    return subprocess.run([sys.executable, '-c', 'print(7)'], capture_output=True)\n",
        encoding="utf-8")
    prog = tmp_path / "drv.py"
    prog.write_text(
        "import subprocess, sys\nsys.path.insert(0, sys.argv[1])\nimport gate_registry\n"
        "r = gate_registry.look(); assert r.stdout.split() == [b'7'], ('machinery interposed', r)\n"
        "c = [sys.executable, '-m', 'tools.evidence.core', 'x']\n"
        "r = subprocess.run(c, capture_output=True); assert isinstance(r.stdout, bytes), ('bytes', r)\n"
        "r = subprocess.run(c, capture_output=True, text=True); assert isinstance(r.stdout, str), ('text', r)\n"
        "r = subprocess.run(c); assert r.stdout is None and r.stderr is None, ('uncaptured', r)\n"
        "r = subprocess.run(['git', '--version'], capture_output=True, text=True); assert 'git' in r.stdout, r\n"
        "try:\n    subprocess.run(c + ['FAULTME'], capture_output=True, check=True)\n"
        "except subprocess.CalledProcessError as e:\n    assert isinstance(e.stderr, bytes) and b'FAULTME' not in e.stderr\n"
        "else:\n    raise AssertionError('check=True did not raise on the faulted rc')\n"
        "print('DRV-OK')\n", encoding="utf-8")
    log = tmp_path / "drill.log"
    log.write_text("", encoding="utf-8")
    env = os.environ | {"PYTHONPATH": str(py), "DRILL_LOG": str(log), "DRILL_PY_DRIVER": "drv.py",
           "DRILL_NEEDLE_KIND": "cmd", "DRILL_NEEDLE": "FAULTME", "DRILL_NTH": "1", "DRILL_MARKER": "m"}
    r = subprocess.run([sys.executable, str(prog), str(tmp_path / "scripts")], cwd=str(tmp_path), env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and "DRV-OK" in r.stdout, (r.stdout[-1500:], r.stderr[-1500:])
    calls = [ln for ln in log.read_text(encoding="utf-8").splitlines() if ln.startswith("CALL")]
    assert not any("print(7)" in ln for ln in calls), calls          # the machinery's call is never logged/counted
    assert sum("tools.evidence.core" in ln for ln in calls) == 4, calls   # the driver's own calls still are


def test_drill_reset_is_fail_closed_on_a_surviving_release_tag(tmp_path, monkeypatch):
    # r11 D: Workspace.reset() deleted the release tags with check=False and never looked again -- a clone INHERITS the
    # real tag, and a delete that silently failed left it there, so the narrowed GREEN dual aborted in Phase 5b. The
    # reset must VERIFY the tags are gone and raise when one survives. RED before: reset() returned with the tag present.
    import gate_fault_injection as fi
    trees = []
    for name in ("tree", "mirror"):
        t = tmp_path / name
        t.mkdir()
        (t / "f").write_text("x", encoding="utf-8")
        for args in (("init", "-q"), ("add", "f"), ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x"),
                     ("tag", "v1.2.3"), ("tag", "v9.9.9")):
            subprocess.run(["git", *args], cwd=str(t), check=True, capture_output=True, timeout=60)
        trees.append(t)
    (tmp_path / "venv" / "bin").mkdir(parents=True)
    (tmp_path / "venv" / "bin" / "python").write_text("", encoding="utf-8")

    def ws():
        w = object.__new__(fi.Workspace)
        w.tree, w.mirror, w.mutated, w.venv = trees[0], trees[1], False, tmp_path / "venv"
        w.plant = lambda t: None
        w.plant_venv = lambda: None
        w.version = lambda: "v1.2.3"
        return w
    real_git = fi._git

    def stuck_git(cwd, *args, **kw):                   # a tag delete that fails WITHOUT removing the tag
        if args[:2] == ("tag", "-d"):
            return subprocess.CompletedProcess(args, 1, "", "error: could not lock ref\n")
        return real_git(cwd, *args, **kw)
    monkeypatch.setattr(fi, "_git", stuck_git)
    with pytest.raises(fi.Prereq, match="still present"):
        ws().reset()
    monkeypatch.setattr(fi, "_git", real_git)
    ws().reset()                                          # a working delete: the reset succeeds, both tags gone
    for t in trees:
        assert subprocess.run(["git", "tag", "-l"], cwd=str(t), capture_output=True, text=True).stdout.strip() == ""


def test_binaryen_provisioning_is_non_destructive_and_windows_path_safe(tmp_path):
    # r11 C1+C4: pip_suite_gate.sh's provision_binaryen, run on its own (a fake curl serving a local tarball): (1) a
    # FRESH venv at a drive-letter path `C:/...` provisions (RED before on Windows: GNU tar read `C:` as host:path);
    # (2) a COMPLETE install already in place is never removed (RED before: `rm -rf "$VENV/binaryen"` deleted the
    # install a concurrent / parent run was using); (3) an INCOMPLETE one (no wasm-opt) is replaced; no staging left.
    import io
    import tarfile
    bash = shutil.which("bash")
    gate(bash is not None and shutil.which("tar") is not None, "bash + tar are required for the provisioning control")
    text = (REPO / "scripts" / "pip_suite_gate.sh").read_text(encoding="utf-8")
    funcs = [ln for ln in text.splitlines() if ln.startswith(("_pathify() {", "_has_wasm_opt() {"))]
    m = re.search(r"^provision_binaryen\(\) \{\n.*?^\}\n", text, re.M | re.S)
    assert m and funcs, "provision_binaryen / _pathify not found"
    tgz = tmp_path / "fake.tar.gz"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        data = b"#!/usr/bin/env bash\necho 'wasm-opt version 123'\n"
        ti = tarfile.TarInfo("binaryen-version_123/bin/wasm-opt")
        ti.size, ti.mode = len(data), 0o755
        tf.addfile(ti, io.BytesIO(data))
    tgz.write_bytes(buf.getvalue())
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "curl").write_text('#!/usr/bin/env bash\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && out="$2"; shift; done\n'
                               f'cp "{tgz.as_posix()}" "$out"\n', encoding="utf-8", newline="\n")
    os.chmod(fake / "curl", 0o755)
    script = tmp_path / "prov.sh"
    script.write_text("set -euo pipefail\n" + "\n".join(funcs) + "\n" + m.group(0) +
                      f'export PATH="$(_pathify "{fake.as_posix()}"):$PATH"\nprovision_binaryen\n',
                      encoding="utf-8", newline="\n")

    def run(venv: Path) -> subprocess.CompletedProcess:
        (venv / "bin").mkdir(parents=True, exist_ok=True)
        (venv / "bin" / "python").write_text(f'#!/usr/bin/env bash\nexec "{Path(sys.executable).as_posix()}" "$@"\n',
                                            encoding="utf-8", newline="\n")
        os.chmod(venv / "bin" / "python", 0o755)
        env = os.environ | {"VENV": venv.as_posix(), "BINARYEN_VERSION": "version_123"}
        return subprocess.run([bash, str(script)], env=env, capture_output=True, text=True, timeout=120)
    fresh = tmp_path / "v1"
    r = run(fresh)
    assert r.returncode == 0 and (fresh / "binaryen" / "bin" / "wasm-opt").is_file(), (r.stdout, r.stderr)
    assert not list(fresh.glob(".binaryen-stage.*")), list(fresh.iterdir())
    keep = tmp_path / "v2"
    (keep / "binaryen" / "bin").mkdir(parents=True)
    shutil.copy2(fake / "curl", keep / "binaryen" / "bin" / "wasm-opt")
    (keep / "binaryen" / "IN-USE").write_text("x", encoding="utf-8")
    r = run(keep)
    assert r.returncode == 0 and (keep / "binaryen" / "IN-USE").is_file(), ("an in-use install was removed", r.stderr)
    broken = tmp_path / "v3"
    (broken / "binaryen").mkdir(parents=True)
    (broken / "binaryen" / "junk").write_text("x", encoding="utf-8")
    r = run(broken)
    assert r.returncode == 0 and (broken / "binaryen" / "bin" / "wasm-opt").is_file(), (r.stdout, r.stderr)
    assert not (broken / "binaryen" / "junk").exists() and not list(broken.glob(".binaryen-stage.*"))


# ------------------------------------------------------------------------------------------ r13: the DECLARED manifest
# #498/#482 r13 (Addendum 10): the gate set is DECLARED data (scripts/gate_manifest.json), no longer derived by modelling
# bash. One paired control per acceptance-proxy scenario; each RED arm is checked against a GREEN base.
import gate_fault_injection as fi  # noqa: E402

MAN_ROWS = [
    gr._gate("a", ["scripts/verify_a.py"], "scripts/verify_a.py", ["release.sh"], [("test", "t::t")]),
    gr._gate("prepare-payloads", ["scripts/prepare_release_payloads.py"], "scripts/prepare_release_payloads.py",
             ["release.sh"], [("test", "t::t")]),
    gr._gate("h", ["scripts/verify_h.py"], "scripts/verify_h.py", ["release.sh"], [("test", "t::t")]),
    gr._gate("lean-gate", ["scripts/lean_gate.sh"], "scripts/lean_gate.sh", ["release.sh"], [("test", "t::t")]),
    gr._gate("pretag", ["scripts/pretag_gate.py"], "scripts/pretag_gate.py", ["release.sh"], [("test", "t::t")]),
    gr._gate("b", ["scripts/verify_b.py"], "scripts/verify_b.py", ["lean_gate.sh"], [("test", "t::t")]),
    gr._gate("p", ["scripts/verify_p.py"], "scripts/verify_p.py", ["pretag_gate.py"], [("test", "t::t")]),
    gr._gate("formalization-sync", ["x.py"], "axiom_footprint.py check", ["pre-push"], [("test", "t::t")]),
]
PAYLOADS_LINE = "gate prepare-payloads python scripts/prepare_release_payloads.py --vendor"
CODEX_R12_MUTANT = 'echo "python scripts/prepare_release_payloads.py --vendor"; true'     # codex r12 B-1, verbatim
MAN_RELEASE = ("#!/usr/bin/env bash\nset -euo pipefail\n"
               "gate a python scripts/verify_a.py || die \"a RED\"\n"
               f"{PAYLOADS_LINE}\n"
               'CORPORA="$(python -m tools.evidence.core subjects h)"\n'
               'for c in $CORPORA; do\n  gate h@"$c" python scripts/verify_h.py "$c"\ndone\n'
               "gate lean-gate bash scripts/lean_gate.sh\n"
               "gate pretag python scripts/pretag_gate.py v0\n"
               'echo "gates GREEN. Publish withheld"\n')
MAN_LEAN = "#!/usr/bin/env bash\ngate b python scripts/verify_b.py\n"
MAN_PREPUSH = ('#!/usr/bin/env bash\nif git diff --quiet HEAD -- verification; then\n'
               '  gate_skip formalization-sync verification-unchanged\nelse\n'
               '  gate formalization-sync python axiom_footprint.py check --no-build\nfi\n')
MAN_SKIP = {"verification-unchanged": {"why": "t", "env": None, "rc": None, "covers": []}}


def _manifest() -> dict:
    return {"schema": 1, "threat_model": "accidental regressions (synthetic)", "skips": {"pre-push": {"formalization-sync": dict(MAN_SKIP)}},
            "drivers": {
                "release.sh": {"file": "scripts/release.sh", "nested": ["lean_gate.sh", "pretag_gate.py"],
                               "sites": [{"gate": "a"}, {"gate": "prepare-payloads"}, {"gate": "h", "looped": True},
                                         {"gate": "lean-gate"}, {"gate": "pretag"}]},
                "lean_gate.sh": {"file": "scripts/lean_gate.sh", "sites": [{"gate": "b"}]},
                "pre-push": {"file": ".githooks/pre-push", "sites": [
                    {"gate": "formalization-sync", "cond": True, "excused_by": ["verification-unchanged"]},
                    {"gate": "formalization-sync", "kind": "skip", "reason": "verification-unchanged"}]},
                "pretag_gate.py": {"file": "scripts/pretag_gate.py", "python": True, "gates": ["p"]}}}


def _man_tree(tmp: Path, monkeypatch, release: str = MAN_RELEASE, manifest: dict | None = None) -> Path:
    import json
    root = tmp / "mrepo"
    for rel, text in {"scripts/release.sh": release, "scripts/lean_gate.sh": MAN_LEAN, ".githooks/pre-push": MAN_PREPUSH,
                      "scripts/pretag_gate.py": "print('pretag')\n",
                      "scripts/gate_manifest.json": json.dumps(manifest or _manifest())}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8", newline="\n")
    monkeypatch.setitem(gr.PARAMETRIZED, ("h", "release.sh"), {"list_var": "CORPORA", "loop_var": "c",
                                                               "source": ("-m", "tools.evidence.core", "subjects", "h"), "why": "t"})
    monkeypatch.setattr(gr, "param_instances", lambda root, key, python=None: ["A", "B"])
    return root


def _mprobs(root: Path, manifest: dict | None = None) -> list[str]:
    return gr.manifest_problems(root, manifest, MAN_ROWS, "dev")


def test_manifest_declared_gate_lines_red_on_deleted_echoed_undeclared_nested_and_foreign_skip(tmp_path, monkeypatch):
    # proxy scenarios (Addendum 10): a declared gate line DELETED (incl. codex r12's echo mutant), a gate ADDED but
    # undeclared, a nested driver's gates MISSING, an allowlisted skip used OUTSIDE its driver. RED before r13: the
    # parse-derived set credited the echoed command text (R2) and silently dropped the site from the expected set.
    root = _man_tree(tmp_path, monkeypatch)
    assert _mprobs(root) == []                                          # GREEN base: every RED below is attributable
    rel = root / "scripts" / "release.sh"

    def red(text: str, *needles, manifest=None):
        rel.write_text(text, encoding="utf-8", newline="\n")
        try:
            p = _mprobs(root, manifest)
            assert any(all(n in x for n in needles) for x in p), (needles, p)
            return p
        finally:
            rel.write_text(MAN_RELEASE, encoding="utf-8", newline="\n")
    # (1) codex r12 B-1 verbatim: the echoed command is TEXT, never the declared `gate prepare-payloads` command word
    mutant = MAN_RELEASE.replace(PAYLOADS_LINE, CODEX_R12_MUTANT)
    assert mutant != MAN_RELEASE
    red(mutant, "DECLARED `gate prepare-payloads` site #1 has no such command word")
    assert gr._shell_hits(MAN_RELEASE, "scripts/prepare_release_payloads.py") and \
        not gr._shell_hits(mutant, "scripts/prepare_release_payloads.py")          # R2 wiring: command words, not text
    red(MAN_RELEASE.replace(PAYLOADS_LINE + "\n", ""), "DECLARED `gate prepare-payloads`")          # deleted
    red(MAN_RELEASE.replace(PAYLOADS_LINE, "# " + PAYLOADS_LINE), "DECLARED `gate prepare-payloads`")  # commented out
    red(MAN_RELEASE.replace(PAYLOADS_LINE, f"cat <<'EOF'\n{PAYLOADS_LINE}\nEOF"), "DECLARED `gate prepare-payloads`")
    # (2) a gate added but undeclared (a second site of a declared gate, and a new gate id)
    red(MAN_RELEASE + "gate a python scripts/verify_a.py\n", "runs `gate a`, which is NOT declared")
    red(MAN_RELEASE + "gate b python scripts/verify_b.py\n", "runs `gate b`, which is NOT declared")
    # (3) nested driver: declared but not run / run but not declared
    red(MAN_RELEASE.replace("gate lean-gate bash scripts/lean_gate.sh\n", ""), "declares nested driver lean_gate.sh")
    m = _manifest()
    m["drivers"]["release.sh"]["nested"] = ["pretag_gate.py"]
    red(MAN_RELEASE, "runs the driver lean_gate.sh, which is not declared", manifest=m)
    # (4) the pre-push hook's allowlisted skip copied into release.sh: undeclared there (and not allowlisted for it)
    red(MAN_RELEASE + "gate_skip formalization-sync verification-unchanged\n",
        "runs `gate_skip formalization-sync verification-unchanged`, which is NOT declared")
    # (5) a looped site must stay looped: one iteration's `gate h` spelled without its instance is RED
    red(MAN_RELEASE.replace('gate h@"$c"', "gate h"), "declared looped")
    # (6) the drill's pairs are the manifest's: every declared pass site (nested shell ones too), nothing else
    drivers = {"release.sh": fi.DRIVERS["release.sh"], "pretag_gate.py": fi.DRIVERS["pretag_gate.py"]}
    pairs = {(p.gate, p.driver) for p in fi.derive_pairs(root, MAN_ROWS, drivers)}
    assert pairs == {("a", "release.sh"), ("prepare-payloads", "release.sh"), ("h", "release.sh"), ("lean-gate", "release.sh"),
                     ("pretag", "release.sh"), ("b", "release.sh"), ("p", "pretag_gate.py")}, pairs
    m = _manifest()
    del m["drivers"]["release.sh"]["sites"][1]
    assert ("prepare-payloads", "release.sh") not in {(p.gate, p.driver) for p in fi.derive_pairs(root, MAN_ROWS, drivers, m)}
    # (7) the schema is checked on load: fail closed on a malformed / missing manifest
    for bad in ({"kind": "bogus"}, {"excused_by": ["verification-unchanged"]}, {"reason": "x"}, {"typo": 1}):
        m = _manifest()
        m["drivers"]["release.sh"]["sites"][0].update(bad)
        assert gr.manifest_schema_problems(m), bad
    (root / "scripts" / "gate_manifest.json").write_text("{", encoding="utf-8")
    with pytest.raises(gr.ManifestError):
        gr.load_manifest(root)
    assert _has(_mprobs(root), "MANIFEST", "missing or unreadable")


def test_manifest_receipts_red_on_skipped_step_instance_nested_and_foreign_skip(tmp_path, monkeypatch):
    # proxy scenarios (Addendum 10), runtime arm: a declared gate's step skipped/stubbed (no PASS receipt), a looped
    # corpus instance skipped, a nested driver's gates missing, an allowlisted skip used outside its driver -- each RED
    # through the REAL gate_receipts.verify reading the manifest; the complete receipt set is GREEN.
    root = _man_tree(tmp_path, monkeypatch)
    exp = rcp.expected(root, "release.sh", MAN_ROWS)
    assert exp["problems"] == [] and exp["param"] and exp["nested"] == {("p", "scripts/pretag_gate.py")}
    assert ("b", "scripts/lean_gate.sh:2") in exp["required"]              # the nested SHELL driver's declared site

    def run(**kw) -> list[str]:
        d = Path(tempfile.mkdtemp(dir=tmp_path))
        e = dict(exp, **{k: v for k, v in kw.items() if k != "omit"})
        _receipts_for(root, "release.sh", d, "N1", omit=kw.get("omit"), exp=e)
        return rcp.verify(root, "release.sh", d, "N1", {}, MAN_ROWS)[0]
    assert run() == []                                                       # GREEN base
    a_site = next(s for g, s in exp["required"] if g == "a")
    assert _has(run(required=exp["required"] - {("a", a_site)}), "MISSING receipt: gate a")      # step skipped
    assert _has(run(omit="B"), "MISSING receipt", "instance B")                                  # one corpus skipped
    assert _has(run(required={x for x in exp["required"] if x[0] != "b"}), "MISSING receipt: gate b at scripts/lean_gate.sh")
    assert _has(run(nested=set()), "gate p run by the nested driver scripts/pretag_gate.py")
    d = Path(tempfile.mkdtemp(dir=tmp_path))                                 # pre-push's skip, verified under release.sh
    _receipts_for(root, "release.sh", d, "N1", exp=exp)
    rcp.write(d, "formalization-sync", "skipped", "scripts/release.sh:9", "release.sh", "N1", "", "verification-unchanged")
    assert _has(rcp.verify(root, "release.sh", d, "N1", {}, MAN_ROWS)[0], "NOT allowlisted for the verifying driver")
    # the skip IS accepted where it is declared (pre-push) -- the rule keys on the verifying driver, not the text
    d2 = Path(tempfile.mkdtemp(dir=tmp_path))
    rcp.write(d2, "formalization-sync", "skipped", ".githooks/pre-push:3", "pre-push", "N2", "", "verification-unchanged")
    assert rcp.verify(root, "pre-push", d2, "N2", {}, MAN_ROWS)[0] == []
    # a site whose command word vanished is RED at verify time too (the manifest, not the text, owns the set)
    (root / "scripts" / "release.sh").write_text(MAN_RELEASE.replace(PAYLOADS_LINE, CODEX_R12_MUTANT), encoding="utf-8")
    assert _has(rcp.verify(root, "release.sh", d, "N1", {}, MAN_ROWS)[0], "DECLARED `gate prepare-payloads`")
    (root / "scripts" / "gate_manifest.json").unlink()                       # no manifest -> fail closed
    probs = rcp.verify(root, "release.sh", d, "N1", {}, MAN_ROWS)[0]
    assert _has(probs, "MANIFEST", "nothing to verify against"), probs


def test_real_manifest_is_the_whole_declared_gate_set():
    # the committed manifest agrees with every real driver (both directions) and names only registry rows; the real
    # expected set of release.sh includes its nested shell + Python drivers' gates.
    gate((REPO / "scripts" / "release.sh").is_file() or gr.tree_kind(REPO) == "public", "release.sh or a public tree")
    assert gr.manifest_problems(REPO) == []
    m = gr.load_manifest(REPO)
    assert set(m["drivers"]) == set(fi.DRIVERS), (set(m["drivers"]), set(fi.DRIVERS))
    assert {(k, d) for (k, d) in gr.SKIP_OK} == {(g, d) for d, rows in m["skips"].items() for g in rows}


def _binaryen_rig(tmp_path: Path, bash: str) -> tuple:
    # provision_binaryen, extracted from pip_suite_gate.sh and run on its own: a fake curl serves a local tarball; a fake
    # tar runs the REAL tar and then waits at a BARRIER (when $BARRIER is set) until $BARRIER_N provisioners have
    # extracted -- tar is the last step before publication in every version, so the barrier FORCES every racer to the
    # publish step before any of them renames. VPY is a wrapper that (when $PREPUBLISH is set) plants a competing
    # `binaryen` dir at the exact publish instant, then execs the real python.
    import io
    import tarfile
    text = (REPO / "scripts" / "pip_suite_gate.sh").read_text(encoding="utf-8")
    funcs = [ln for ln in text.splitlines() if ln.startswith(("_pathify() {", "_has_wasm_opt() {"))]
    m = re.search(r"^provision_binaryen\(\) \{\n.*?^\}\n", text, re.M | re.S)
    assert m and funcs, "provision_binaryen / _pathify not found"
    tgz = tmp_path / "fake.tar.gz"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        data = b"#!/usr/bin/env bash\necho 'wasm-opt version 123'\n"
        ti = tarfile.TarInfo("binaryen-version_123/bin/wasm-opt")
        ti.size, ti.mode = len(data), 0o755
        tf.addfile(ti, io.BytesIO(data))
    tgz.write_bytes(buf.getvalue())
    fake = tmp_path / "fakebin"
    fake.mkdir()
    real_tar = subprocess.run([bash, "-c", "command -v tar"], capture_output=True, text=True).stdout.strip()
    (fake / "curl").write_text('#!/usr/bin/env bash\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && out="$2"; shift; done\n'
                               '[ -n "${CURL_CALLS:-}" ] && echo x >> "$CURL_CALLS"\n'
                               f'cp "{tgz.as_posix()}" "$out"\n', encoding="utf-8", newline="\n")
    (fake / "tar").write_text(
        f'#!/usr/bin/env bash\n"{real_tar}" "$@" || exit $?\n' + '[ -n "${BARRIER:-}" ] || exit 0\n'
        'mktemp "$BARRIER/ready.XXXXXX" >/dev/null\n'
        'for _ in $(seq 1 300); do [ "$(ls "$BARRIER" | wc -l)" -ge "$BARRIER_N" ] && exit 0; sleep 0.1; done\n'
        'echo "fake tar: BARRIER TIMEOUT (the other provisioner never reached the publish step)" >&2; exit 1\n',
        encoding="utf-8", newline="\n")
    (fake / "vpy").write_text(
        '#!/usr/bin/env bash\ncase "${PREPUBLISH:-}" in\n'
        '  complete) mkdir -p binaryen/bin && printf "#!/bin/sh\\n" > binaryen/bin/wasm-opt && chmod +x binaryen/bin/wasm-opt'
        ' && echo x > binaryen/IN-USE ;;\n'
        '  incomplete) mkdir -p binaryen && echo x > binaryen/junk ;;\nesac\n'
        f'exec "{Path(sys.executable).as_posix()}" "$@"\n', encoding="utf-8", newline="\n")
    for f in fake.iterdir():
        os.chmod(f, 0o755)
    script = tmp_path / "prov.sh"
    script.write_text("set -euo pipefail\n" + "\n".join(funcs) + "\n" + m.group(0) +
                      f'export PATH="$(_pathify "{fake.as_posix()}"):$PATH"\nprovision_binaryen\n',
                      encoding="utf-8", newline="\n")
    env = os.environ | {"BINARYEN_VERSION": "version_123"}
    for k in ("BARRIER", "BARRIER_N", "PREPUBLISH", "CURL_CALLS"):
        env.pop(k, None)
    return script, fake / "vpy", env


def _binaryen_venv(venv: Path, vpy: Path) -> Path:
    # a venv whose interpreter ($VENV/bin/python, what provision_binaryen runs) is the rig's python wrapper
    (venv / "bin").mkdir(parents=True, exist_ok=True)
    shutil.copy2(vpy, venv / "bin" / "python")
    return venv


def test_binaryen_provisioning_is_lock_free_and_races_deterministically(tmp_path):
    # codex r14 BLOCKER: the r13/r14 mkdir lock's displaced-lock restore could strand its own owner until the timeout
    # (and a release could leave the canonical lock behind). ROOT FIX: no lock at all -- each provisioner stages
    # privately and publishes with ONE atomic os.rename that never nests. DETERMINISTIC control (no random delays):
    # a barrier in the fake tar holds BOTH provisioners at the publish step until both have extracted. RED on the lock
    # version (ac21b251): the lock admits one provisioner, whose barrier then times out waiting for the other -> FAIL.
    bash = shutil.which("bash")
    gate(bash is not None and shutil.which("tar") is not None, "bash + tar are required for the provisioning control")
    script, vpy, env = _binaryen_rig(tmp_path, bash)

    def race(venv: Path, tag: str) -> list:
        barrier = tmp_path / f"barrier-{tag}"
        barrier.mkdir()
        calls = tmp_path / f"calls-{tag}"
        e = {**env, "VENV": venv.as_posix(), "BARRIER": barrier.as_posix(), "BARRIER_N": "2",
             "CURL_CALLS": calls.as_posix()}
        procs = [subprocess.Popen([bash, str(script)], env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True) for _ in range(2)]
        outs = [p.communicate(timeout=180) for p in procs]
        why = (tag, outs, sorted(p.name for p in venv.iterdir()))
        assert all(p.returncode == 0 for p in procs), ("a provisioner FAILED", why)
        assert calls.read_text().count("x") == 2, ("both provisioners must reach the publish step", why)
        assert (venv / "binaryen" / "bin" / "wasm-opt").is_file(), why
        assert not (venv / "binaryen" / "binaryen").exists(), ("a NESTED install", why)
        assert not list(venv.glob(".binaryen-stage.*")), ("a staging dir was left behind", why)
        assert sorted(p.name for p in venv.iterdir()) == ["bin", "binaryen"], why
        return [o for o, _ in outs]
    # (1) empty venv: exactly one publishes, the other reuses its complete install (never displaces it)
    v1 = _binaryen_venv(tmp_path / "v1", vpy)
    so = race(v1, "empty")
    assert sum("published binaryen" in o for o in so) == 1 and sum("reusing it" in o for o in so) == 1, so
    assert not any("INCOMPLETE" in o for o in so), so
    # (2) an INCOMPLETE legacy install is there when both race: it is replaced, never nested into
    v2 = _binaryen_venv(tmp_path / "v2", vpy)
    (v2 / "binaryen").mkdir(parents=True)
    (v2 / "binaryen" / "junk").write_text("x", encoding="utf-8")
    race(v2, "incomplete")
    assert not (v2 / "binaryen" / "junk").exists()
    # structural: no lock survives in the provisioner
    text = (REPO / "scripts" / "pip_suite_gate.sh").read_text(encoding="utf-8")
    body = re.search(r"^provision_binaryen\(\) \{\n.*?^\}\n", text, re.M | re.S).group(0)
    assert ".binaryen.lock" not in body, "provisioning must be lock-free"


def test_binaryen_publish_step_keeps_a_complete_install_and_replaces_an_incomplete_one(tmp_path):
    # the publish step itself, deterministically: a competing dir is planted at the exact publish instant (VPY wrapper).
    # COMPLETE: never moved or deleted (its marker kept), our stage discarded. INCOMPLETE: set aside + replaced.
    bash = shutil.which("bash")
    gate(bash is not None and shutil.which("tar") is not None, "bash + tar are required for the provisioning control")
    script, vpy, env = _binaryen_rig(tmp_path, bash)
    keep = _binaryen_venv(tmp_path / "keep", vpy)
    r = subprocess.run([bash, str(script)], env={**env, "VENV": keep.as_posix(), "PREPUBLISH": "complete"},
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and "reusing it" in r.stdout, (r.stdout, r.stderr)
    assert (keep / "binaryen" / "IN-USE").is_file() and not list(keep.glob(".binaryen-stage.*")), list(keep.iterdir())
    broken = _binaryen_venv(tmp_path / "broken", vpy)
    r = subprocess.run([bash, str(script)], env={**env, "VENV": broken.as_posix(), "PREPUBLISH": "incomplete"},
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and "INCOMPLETE" in r.stdout and "published binaryen" in r.stdout, (r.stdout, r.stderr)
    assert (broken / "binaryen" / "bin" / "wasm-opt").is_file() and not (broken / "binaryen" / "junk").exists()
    assert sorted(p.name for p in broken.iterdir()) == ["bin", "binaryen"], list(broken.iterdir())


def test_oracle_command_splitter_is_one_quote_aware_authority(monkeypatch):
    # codex r12 C3: `"C:/Program Files/Python314/python.exe" -I` must stay ONE path word (RED before r13: gate_registry's
    # whitespace split gave ['"C:/Program', 'Files/...python.exe"', '-I']) AND a Windows backslash path must keep its
    # backslashes (RED under POSIX shlex.split, which diffnorm used) -- ONE splitter serves both consumers.
    quoted = '"C:/Program Files/Python314/python.exe" -I'
    want_q = ["C:/Program Files/Python314/python.exe", "-I"]
    back = r"C:\Users\x\Scripts\python.exe -X utf8"
    want_b = [r"C:\Users\x\Scripts\python.exe", "-X", "utf8"]
    for val, want in ((quoted, want_q), (back, want_b), ("py -3.14", ["py", "-3.14"])):
        monkeypatch.setenv("PYTHS_ORACLE_PYTHON", val)
        assert gr._oracle() == want, (val, gr._oracle())
        r = subprocess.run([sys.executable, "-c", "import sys, json; sys.path.insert(0, 'tests/conformance/autotester'); "
                            "import diffnorm; print(json.dumps(diffnorm.ORACLE))"], cwd=str(REPO), capture_output=True,
                           text=True, env=os.environ | {"PYTHS_ORACLE_PYTHON": val}, timeout=60)
        assert r.returncode == 0 and __import__("json").loads(r.stdout.strip().splitlines()[-1]) == want, (val, r.stdout, r.stderr)
    with pytest.raises(ValueError):
        gr._spawn_mod().split_command('"C:/unterminated -I')
    monkeypatch.delenv("PYTHS_ORACLE_PYTHON")
    assert gr._oracle() == ["python"]
    # ONE authority: neither consumer carries its own splitter any more
    assert "shlex.split" not in (REPO / "tests/conformance/autotester/diffnorm.py").read_text(encoding="utf-8")
    src = (REPO / "scripts" / "gate_registry.py").read_text(encoding="utf-8")
    assert 'os.environ.get("PYTHS_ORACLE_PYTHON", "python").split()' not in src


# ------------------------------------------------------------------------------- relfast0210: RELEASE_CI_DEFER=1
# What release.sh's fast path may leave out (plans/RCA_relfast0210.md section 3), pinned by hand: the gates below
# are the class-1 (the cut) and class-4 (no ci.yml entrypoint) sites, which no switch may leave out.
ALWAYS_LOCAL = {
    "release.sh": {"evidence-gate", "drift-baseline-committed", "mirror-gate", "ruleset-check", "check-versions",
                   "gen-third-party-notices", "prepare-payloads", "verify-runtime-mirror", "branded-gate", "ucd-pin",
                   "lean-gate", "gate-registry", "pretag", "doc-numbers", "public-scrub-safety", "spec-lean-drift-utf8",
                   "spec-validate-utf8", "spec-lock-exc", "exc-propagation-binding", "release-machine-units"},
    "branded_gate.sh": {"runtime-unit", "branded-node-suites", "exc-cross-copy", "dict-producers-structural"},
}
FAST = {"RELEASE_CI_DEFER": "1", "PIP_GATE_DEFER": "1"}


def _fast_receipts(d: Path, nonce: str) -> tuple[dict, set, set]:
    """The receipts of a complete fast-path run of the REAL release.sh (the declared manifest at the real lines): a
    PASS per unconditional site (the switch's own among them), a SKIP per line that leaves a check out."""
    exp, m = rcp.expected(REPO, "release.sh"), gr.load_manifest(REPO)
    out = {(g, s) for g, s in exp["cond"] if any("defer" in exp["skips"]["release.sh"][g][r] for r in exp["excuse"][(g, s)])}
    covered = {(g, s) for g, s in exp["required"] | exp["cond"] if s.startswith("scripts/pip_suite_gate.sh:")}
    py = {(g, f) for g, f in exp["nested"] if any("defer" in r for r in m["skips"]["pretag_gate.py"].get(g, {}).values())}
    kept = dict(exp, required=exp["required"] - covered, cond=exp["cond"] - out - covered,
                control={x for x in exp["control"] if not x[1].startswith("scripts/pip_suite_gate.sh:")}, nested=exp["nested"] - py)
    _receipts_for(REPO, "release.sh", d, nonce, exp=kept, env=FAST)
    for (g, s), reason in sorted(exp["deferred"].items()):
        if "defer" in exp["skips"]["release.sh"].get(g, {}).get(reason, {}) and not s.startswith("scripts/pip_suite_gate.sh:"):
            rcp.write(d, g, "skipped", s, "release.sh", nonce, "", reason)
    for g, f in sorted(py):
        rcp.write(d, g, "skipped", f + ":1", "release.sh", nonce, "", next(iter(m["skips"]["pretag_gate.py"][g])))
    return exp, out - covered, py


@dev_only("scripts/release.sh")
def test_fast_path_verifies_and_every_step_it_keeps_is_required(tmp_path, monkeypatch):
    # the switch set: a complete fast run is GREEN; the SAME receipts without the switch are RED (a SKIP receipt whose
    # precondition does not hold); and leaving out any ONE step the fast path keeps -- every unconditional site of
    # release.sh and its nested drivers, one at a time -- is RED naming it.
    d = Path(tempfile.mkdtemp(dir=tmp_path))
    exp, out, py = _fast_receipts(d, "N")
    assert rcp.verify(REPO, "release.sh", d, "N", FAST)[0] == []
    probs = rcp.verify(REPO, "release.sh", d, "N", {})[0]
    for g in {g for g, _s in out | py}:
        assert _has(probs, f"SKIP receipt for {g} ", "its precondition ", "_DEFER='1' does not hold"), (g, probs)
    assert _has(rcp.verify(REPO, "release.sh", d, "N", {"PIP_GATE_DEFER": "1"})[0], "does not hold")
    for d_, ids in ALWAYS_LOCAL.items():                          # ... whose unconditional set is the pinned one
        f = gr.load_manifest(REPO)["drivers"][d_]["file"]
        got = {g for g, s in exp["required"] if s.rpartition(":")[0] == f}
        assert got == ids, (d_, got ^ ids)
    keep = {x for x in exp["required"] if not x[1].startswith("scripts/pip_suite_gate.sh:") and x not in exp["param"]}
    monkeypatch.setattr(rcp, "expected", lambda *_a, **_k: exp)   # read once (above); the loop only varies the receipts
    assert len(keep) > 40, len(keep)
    files: dict = {}
    for f in d.glob("*.receipt"):
        kv = dict(ln.split("=", 1) for ln in f.read_text(encoding="utf-8").splitlines())
        files.setdefault((kv["gate"], kv["site"]), []).append(f)
    skips = {(g, s) for g, s in files if (g, s) in exp["deferred"]}
    assert len(skips) > 10 and len({g for g, _s in skips}) < len(skips), skips      # some gates are left out at two lines
    for g, s in sorted(keep | skips) + sorted((g, f + ":1") for g, f in exp["nested"] - py):
        held = {f: f.read_bytes() for f in files[(g, s)]}
        for f in held:
            f.unlink()
        probs = rcp.verify(REPO, "release.sh", d, "N", FAST)[0]
        assert _has(probs, "MISSING receipt", g, s.removesuffix(":1") if s.startswith("scripts/pretag") else s), (g, s, probs)
        for f, b in held.items():
            f.write_bytes(b)
    assert rcp.verify(REPO, "release.sh", d, "N", FAST)[0] == []


@dev_only("scripts/release.sh")
def test_deferral_needs_a_ci_entrypoint_or_the_checks_list(monkeypatch):
    # `deferral_problems` over the real registry + manifest: GREEN as committed; each planted deferral RED.
    import copy
    m = gr.load_manifest(REPO)
    probs = lambda mm, gates=None, checks=None: gr.deferral_problems(REPO, mm, gates or gr.GATES, checks)
    assert probs(m) == []
    m = dict(m, drivers={})                                       # the plants below are in the rules: no driver text
    rule = m["skips"]["release.sh"]["cargo-test"]["public-ci"]

    def planted(gid, defer, **kw):
        mm = copy.deepcopy(m)
        r = dict(rule, **kw)
        r.pop("defer")
        mm["skips"]["release.sh"].setdefault(gid, {})["planted"] = dict(r, defer=defer) if defer else r
        return probs(mm)
    for gid in ("ucd-pin", "branded-gate", "lean-gate", "spec-lean-drift-utf8", "exc-propagation-binding", "linc-table"):
        assert _has(planted(gid, "ci"), f"[{gid!r}]", "NO ci.yml entrypoint"), gid          # class 4 / class 1
        assert _has(planted(gid, "controls"), f"[{gid!r}]", "not in gate_registry.CHECK_OF_CHECKS"), gid
    assert _has(planted("conformance-harness", "ci"), "runs once per instance")             # ci.yml runs ONE corpus
    assert _has(planted("cargo-test", None), "go together")                                 # the switch, no `defer`
    assert _has(planted("cargo-test", "ci", env=None), "go together")                       # `defer`, no switch
    # the CI side goes away: the row stops listing ci.yml; the pip gate leaves ci.yml (its riders lose their proof)
    cut = lambda gid: [dict(g, entrypoints=[e for e in g["entrypoints"] if e != "ci.yml"]) if g["id"] == gid else g for g in gr.GATES]
    assert _has(probs(m, cut("cpython-differential")), "['cpython-differential']", "NO ci.yml entrypoint")
    for gid in ("pip-suite", "crm-source-provenance", "crm-feature-scan"):
        assert _has(probs(m, cut("pip-suite")), f"[{gid!r}]", "NO ci.yml entrypoint"), gid
    assert _has(probs(m, None, dict(gr.CHECK_OF_CHECKS, ghost=("nowhere", ""))), "stale CHECK_OF_CHECKS entry 'ghost'")
    # ... and `check` runs it: a class-4 deferral in the manifest is RED there
    mm = copy.deepcopy(gr.load_manifest(REPO))
    mm["skips"]["release.sh"]["ucd-pin"] = {"planted": rule}
    monkeypatch.setattr(gr, "load_manifest", lambda root=REPO: mm)
    assert _has(gr.check(REPO), "DEFER", "['ucd-pin']", "NO ci.yml entrypoint")


def _ci_edit(job: str, run: str, edit) -> str:
    """The tree's ci.yml with `edit(step)` on the one step of `job` that runs `run`."""
    import yaml
    doc = yaml.safe_load((REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = doc["jobs"][job]["steps"]
    (st,) = [s for s in steps if run in str(s.get("run", ""))]
    if edit(st) is None:
        steps.remove(st)
    return yaml.safe_dump(doc, sort_keys=False)


@dev_only("scripts/release.sh")
def test_a_deferred_gate_is_bound_to_its_exact_ci_step():
    # review r1 of relfast0210: an entrypoint list says which gate ci.yml runs, not which command and when. The review's
    # three edits first; each left the job green and the registry green.
    ci = (REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert gr.deferred_step_problems(ci) == []
    keep = lambda **kw: lambda st: st.update(kw) or st
    longer = lambda more: lambda st: st.update(run=st["run"].rstrip() + more) or st
    for job, run, edit, want in (
            ("lint", "cargo fmt", lambda st: None, ("[cargo-test]", "`lint` has 0 steps", "cargo fmt --all")),
            ("test", "cargo test --workspace", longer(" -- --ignored"), ("[cargo-test]", "`test` has 0 steps")),
            ("node-and-e2e", "message_shipped_binding.py", keep(**{"if": "failure()"}), ("[message-shipped-binding]", "runs only if 'failure()'")),
            ("lint", "cargo clippy", longer(" || true"), ("`lint` has 0 steps", "cargo clippy")),
            ("differential-rows", "run.mjs --leg", keep(env={}), ("[cpython-differential]", "has 0 steps")),
            ("clones", "npm run verify:psc", keep(**{"continue-on-error": True}), ("[clones-iron-rule]", "has 0 steps")),
            ("pip-gate", "pip_shard_check.py check", keep(shell="bash {0}"), ("[pip-suite]", "has 0 steps"))):
        assert _has(gr.deferred_step_problems(_ci_edit(job, run, edit)), *want), (job, run)
    job = re.sub(r"(?m)^  lint:\n", "  lint:\n    defaults: {run: {shell: 'bash {0}'}}\n", ci, count=1)
    assert _has(gr.deferred_step_problems(job), "`lint` has `defaults`")


@dev_only("scripts/release.sh")
def test_a_local_gate_is_bound_to_its_selector_and_its_arm(tmp_path):
    # ... and a gate id on the release machine to its argument: every edit below is a line another allowed tail could stand in
    m = gr.load_manifest(REPO)
    for spec in m["drivers"].values():
        if (REPO / spec["file"]).is_file():
            (tmp_path / spec["file"]).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / spec["file"], tmp_path / spec["file"])
    f = tmp_path / "scripts" / "release.sh"
    t = f.read_text(encoding="utf-8")
    probs = lambda: gr.deferral_problems(tmp_path, m, gr.GATES) + gr.manifest_problems(tmp_path, m, gr.GATES)
    assert probs() == []
    cut = 'dev:validate "$ROOT" $ORACLE || die "evidence gate RED after the release-cut emission"\n'
    skip = "  gate_skip evidence-gate controls-off-path"
    for old, new, want in (
            (cut, cut.replace("dev:validate", "dev:selftest"), "in place of `evidence-gate`"),              # review r1
            ("  gate evidence-gate bash scripts/evidence_gate.sh " + cut, "  :\n", "in place of `evidence-gate`"),
            (cut.replace("dev:validate", "dev"), cut, "`evidence-gate`"),                                   # the full path's line
            ('post:validate "$MIRROR"', 'pre "$MIRROR"', "in place of `mirror-gate`"),
            ('harness.py "$c" --emit-evidence\n', 'harness.py "$c"\n', "conformance-harness"),
            ("  gate_skip cpython-differential public-ci\nelse\n", "else\n  gate_skip cpython-differential public-ci\n", ""),
            ("  UNITS_LOG=", "fi\nif true; then\n  UNITS_LOG=", "`release-machine-units` stands in the arm")):
        assert t.count(old) == 1, old
        f.write_text(t.replace(old, new), encoding="utf-8", newline="\n")
        if want:
            assert _has(probs(), want), (old, new, probs())
    assert t.count(skip) == 2
    f.write_text(t, encoding="utf-8", newline="\n")
    assert probs() == []


@dev_only("scripts/release.sh")
def test_release_machine_units_are_required_on_the_fast_path(tmp_path):
    # the units no public CI host can run (the full path runs them in its pip suite): under the switch the line removed or
    # skipped is RED; the shipped line fails when the script is missing or RED, or exits 0 without PASS as its last
    # line; it stands before the tag
    d = Path(tempfile.mkdtemp(dir=tmp_path))
    exp, _out, _py = _fast_receipts(d, "N")
    (site,) = [s for g, s in exp["required"] if g == "release-machine-units"]
    assert rcp.verify(REPO, "release.sh", d, "N", FAST)[0] == []
    for env in ({}, {"PIP_GATE_DEFER": "1"}):                      # ... and a line of the fast path only
        assert _has(rcp.verify(REPO, "release.sh", d, "N", env)[0], "EXTRA receipt: release-machine-units", site), env
    (rec,) = [f for f in d.glob("*.receipt") if "gate=release-machine-units\n" in f.read_text(encoding="utf-8")]
    rec.unlink()
    assert _has(rcp.verify(REPO, "release.sh", d, "N", FAST)[0], "MISSING receipt", "release-machine-units", site)
    for reason in ("public-ci", "controls-off-path", "PIP_GATE_DEFER"):
        rcp.write(d, "release-machine-units", "skipped", site, "release.sh", "N", "", reason)
        assert _has(rcp.verify(REPO, "release.sh", d, "N", FAST)[0], "release-machine-units", reason), reason
    text = (REPO / "scripts" / "release.sh").read_text(encoding="utf-8")
    i = text.index("\n  UNITS_LOG=")
    assert text.count("gate release-machine-units ") == 1 and "gate release-machine-units " in text[i:text.index("\n", i + 1)]
    assert text.count('git tag -a "$VERSION"') == 1 and i < text.index('git tag -a "$VERSION"')
    line = text[i + 1:text.index("\n", text.index("the last line is not", i))]
    gate(shutil.which("bash") is not None, "bash")
    stub = f'set -euo pipefail\nORACLE="{Path(sys.executable).as_posix()}"\ngate() {{ shift; "$@"; }}\ndie() {{ echo "ABORT: $*"; exit 1; }}\n'
    (tmp_path / "run" / "scripts").mkdir(parents=True)
    ok = "print('19 passed'); print('RELEASE-MACHINE-UNITS: PASS (19 listed)')"
    bodies = {"missing": (None, 1), "exit 1": ("raise SystemExit(1)", 1), "PASS, exit 1": (ok + "; raise SystemExit(1)", 1),
              "no PASS line": ("print('ok')", 1), "no output": ("", 1), "--list": ("print('tests/a.py::t')", 1),
              "FAIL, exit 0": ("print('RELEASE-MACHINE-UNITS: FAIL (19 listed)')", 1), "zero": (ok.replace("19 l", "0 l"), 1),
              "PASS is not the last line": (ok + "; print('RELEASE-MACHINE-UNITS: RED x: skipped')", 1), "PASS": (ok, 0)}
    for body, rc in bodies.values():
        if body is not None:
            (tmp_path / "run" / "scripts" / "release_machine_units.py").write_text(body, encoding="utf-8")
        r = subprocess.run([shutil.which("bash"), "-c", stub + line], cwd=str(tmp_path / "run"), capture_output=True, text=True)
        assert r.returncode == rc and ("release-machine units RED" in r.stdout) == bool(rc), (body, r)


_STEP_STUB = "import pathlib, sys\npathlib.Path('ran').open('a').write({0!r} + ' ')\nsys.exit(int(pathlib.Path({0!r}).exists()))\n"
_GUARD_STUB = "import subprocess, sys\nsys.exit(subprocess.run(sys.argv[sys.argv.index('--') + 1:]).returncode)\n"


def _selector_problems(script: str, root: Path) -> list[str]:
    """scripts/evidence_gate.sh, its text given, over stub steps: which steps each profile runs and whose failure it
    reports. A stub fails when a file of its own name exists."""
    bash = shutil.which("bash")
    (root / "scripts").mkdir(parents=True)
    (root / "tools" / "evidence").mkdir(parents=True)
    (root / "scripts" / "evidence_gate.sh").write_text(script, encoding="utf-8", newline="\n")
    for d in ("tools", "tools/evidence"):
        (root / d / "__init__.py").write_text("", encoding="utf-8")
    (root / "tools/evidence/guard.py").write_text(_GUARD_STUB, encoding="utf-8")
    for step in ("validate", "selftest"):
        (root / f"tools/evidence/{step}.py").write_text(_STEP_STUB.format(step), encoding="utf-8")
    git = ["git", "-C", str(root)]                  # (stub steps, no ledger: not an evidence tree)
    subprocess.run([*git, "init", "-q"], check=True)
    probs = []
    for profile, steps in (("dev", "validate selftest"), ("public", "validate selftest"), ("dev:validate", "validate"),
                           ("public:validate", "validate"), ("dev:selftest", "selftest"), ("public:selftest", "selftest"),
                           ("dev:", None), (":validate", None), ("dev:nope", None), ("dev:validate:selftest", None)):
        for red in ("", "validate", "selftest"):
            for f in ("ran", "validate", "selftest"):
                (root / f).unlink(missing_ok=True)
            if red:
                (root / red).write_text("", encoding="utf-8")
            r = subprocess.run([bash, "scripts/evidence_gate.sh", profile, ".", Path(sys.executable).as_posix()], cwd=str(root),
                               capture_output=True, text=True)
            ran = (root / "ran").read_text().split() if (root / "ran").exists() else []
            order = (steps or "").split()
            want = order[:order.index(red) + 1] if red in order else order
            rc = 2 if steps is None else int(red in order)
            if (r.returncode, ran) != (rc, want):
                probs.append(f"{profile} with {red or 'nothing'} failing: exit {r.returncode}, ran {ran}; want {rc}, {want}")
            if (("GREEN" in r.stdout) != (rc == 0)) or (rc == 0 and ("only" in r.stdout) != (len(order) == 1)):
                probs.append(f"{profile} with {red or 'nothing'} failing: the verdict line is {r.stdout.strip()!r}")
    return probs


def test_evidence_gate_step_selector_runs_the_named_step_and_reports_its_failure(tmp_path):
    # relfast0210: `<profile>:validate` / `:selftest` run one step, a bare profile both; each mutant is RED
    gate(shutil.which("bash") is not None and shutil.which("git") is not None, "bash + git")
    text = (REPO / "scripts" / "evidence_gate.sh").read_text(encoding="utf-8")
    assert _selector_problems(text, tmp_path / "shipped") == []
    for i, (old, new, want) in enumerate((
            ('if [ "$STEPS" != selftest ]; then', "if false; then", "dev:validate with nothing failing: exit 0, ran []"),
            ('if [ "$STEPS" != validate ]; then', "if false; then", "dev with nothing failing: exit 0, ran ['validate']"),
            ("PROFILE=\"${PROFILE%%:*}\" ;;", "PROFILE=\"${PROFILE%%:*}\" ;;\n  dev:*) STEPS=none; PROFILE=dev ;;",
             "dev:nope with nothing failing: exit 0"),
            ("set -euo pipefail", "set -uo pipefail", "dev:validate with validate failing: exit 0"))):
        assert text.count(old) == 1, old
        assert _has(_selector_problems(text.replace(old, new), tmp_path / f"m{i}"), want), (old, want)
