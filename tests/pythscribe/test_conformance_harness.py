"""The ONE external-corpus conformance harness (v0.2.10 plan §3 A.11/A.11a;
plans/PLAN_generic_corpus.md) — every arm's ratchet + the PAIRED NEGATIVE CONTROLS
(feedback_anti_vacuity_paired_control). Lives in the pip suite so the ONE authority
(`scripts/pip_suite_gate.sh`, run by release.sh Phase 6 AND ci.yml) gates it — never ci.yml-only.
Supersedes tests/pythscribe/test_p2w_golden_arm.py (its controls B–J are ported below unchanged).

Every control asserts its SPECIFIC message, never only an rc: a control that goes RED for the wrong
reason is vacuous.

  A   clean run per corpus -> RATCHET: OK with the pinned program count.
  B-J p2w controls, ported (perturb / drop / tamper / LICENSE / shrink / untriage / unknown mutant /
      exact triage matcher / harness-side edit).
  I'  the two-sided triage gate: a planted stale row (stale:) naming a fixed program goes RED;
      pure SPOTs of stale_triaged (fixed / deviation / unknown-name rows stale, failing rows not).
  K   per external corpus: drop / tamper / shrink / untriage / tamper:LICENSE / exclude / vanish
      (vanish = a fully self-consistent silent re-vendor: only the upstream_selected invariant sees it).
  L   triage gate (r1 B1): bmisuse (an #N row parked under a registered boundary class) and bclass
      (an unregistered class) go RED.
  M   exception scorer (r1 B2 / S3) on the self-test fixture: noexc (missing exception), excmsg
      (message differs -> exc_msg), assertfail (a self-check AssertionError -> diverge), and the
      lost-__context__ witness (raise_context) is a triaged diverge, not a match.
  N   named normalisation rules: normal:addr makes a live witness row RED; pure SPOTs for every rule.
  O   A.11a pragma guards: pragma: (inventory drift), tamper:autotester_shim, honour: (a
      pragma-honouring subject diverges), the shipped-binary pragma SPOT + its honouring-compiler
      control, and the autotester scorer controls (perturb / edit / mark / bmisuse).
  P   subject (r1 B4 / r2 B6): a runtime copy with one flipped byte -> EXIT_SETUP (not embedded); a
      missing binary -> EXIT_SETUP; the header records the subject's sha256.
  Q   Nuitka licence footer rule (unlicensed:), RustPython support pin (tamper:testutils).
  R   pure scorer SPOTs: the structural autotester phase marker, the RustPython assert split, the
      foreign-engine-error rule, and the cap sentinels obeying the stdout-prefix rule (r1 B2).
  S   the 1 GiB memory cap (spawn.py) + its removal control.
  T   the output budget (r1 B1) + its removal control; the exact-prefix decode of a truncated
      capture; the completion-port drain (r1 S1, Windows); the POSIX rlimit trampoline (r1 S2,
      runs on Linux CI).
  U   the ONE exit-code table (evidence spec req 8.6): a ratchet RED is exactly 2, a usage error is
      never 2, an all-ORACLE-ERROR run is 3 (a live run against an unspawnable pinned oracle), the
      precedence 4 > 2 > 3; the oracle identity is DERIVED from the probe (pure SPOTs + the probe
      against the real oracle); the emit-mode record builders (authorship SPDX, the #N issue sets).
      The emit-path controls that need a clean tree (C17, C31) are tests/conformance/test_emit_evidence.py
      (release.sh Phase 0 step 4).
  W   the documented-deviation outcome (A.11 K2): only the registered (program, line, CPython text,
      subject text) triples score `deviation`; another line / text / an extra line stays `diverge`
      (pure SPOTs + the live sys1 row and its perturb control); the registry is gated (unknown
      D-number, unknown program, stale entry -> RED).
Every harness invocation is capped by the plan §5 N3 runtime budget (MEASURED_S / _budget).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import gate, gate_node

REPO = Path(__file__).resolve().parents[2]
CONF = REPO / "tests" / "conformance"
HARNESS = CONF / "harness.py"
_EXE = "pyths.exe" if sys.platform == "win32" else "pyths"
sys.path.insert(0, str(CONF))
sys.path.insert(0, str(CONF / "autotester"))

# corpus -> pinned program count (a clean run must execute exactly these)
CORPORA = {"p2w_golden": 104, "autotester": 47, "nuitka_basics": 60, "micropython": 578,
           "rustpython": 212, "_selftest": 5}
EXTERNAL = ("nuitka_basics", "micropython", "rustpython")
# Plan §5 N3: measured wall-clock (s) of one FULL clean harness run per corpus — dev host (Windows
# 10, CPython 3.14.7, HARNESS_JOBS=4, release pyths @ f9006f0c compiler sources), 2026-09-24,
# `pytest -k test_a_ --durations=0`. Each invocation is capped at _budget(corpus).
MEASURED_S = {"p2w_golden": 28, "autotester": 17, "nuitka_basics": 12, "micropython": 227,
              "rustpython": 49, "_selftest": 3}
BUDGET_FLOOR_S = 60
BUDGET_SCALE = float(os.environ.get("CORPUS_BUDGET_SCALE", "1"))


def _pyths() -> str:
    pyths = os.environ.get("PYTHS_BIN") or next(
        (str(p) for p in (REPO / "target" / "release" / _EXE, REPO / "target" / "debug" / _EXE)
         if p.exists()), "")
    gate(bool(pyths), "the pyths compiler binary (cargo build --release --bin pyths)")
    return pyths


def _budget(corpus: str) -> float:
    """Plan §5 N3 runtime budget for ONE harness invocation on `corpus`: 3x the measured clean-run
    wall-clock (MEASURED_S), floored at BUDGET_FLOOR_S for the tiny corpora (process start-up
    dominates there), times CORPUS_BUDGET_SCALE for a slower runner (e.g. 2-core CI)."""
    # r2 S4: a FLOAT (no ceil), so a tiny CORPUS_BUDGET_SCALE gives the overrun control a real margin
    return max(3 * MEASURED_S[corpus], BUDGET_FLOOR_S) * BUDGET_SCALE


# THE value this suite hands to PYTHS_ORACLE_PYTHON: forward slashes, so neither a POSIX shlex reader nor the JS
# whitespace-split resolver (tests/differential/oracle_python.mjs) mangles it (r11 C3: a raw `C:\...` lost its
# backslashes)
ORACLE_PY = Path(sys.executable).as_posix()


def _run(corpus: str, *args: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    gate_node()
    env = os.environ | {"PYTHS_BIN": _pyths(), "PYTHONIOENCODING": "utf-8", **(env_extra or {})}
    env.setdefault("PYTHS_ORACLE_PYTHON", ORACLE_PY)  # the gate venv's CPython 3.14
    try:
        return subprocess.run([sys.executable, str(HARNESS), corpus, *args], cwd=str(REPO), env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=_budget(corpus))
    except subprocess.TimeoutExpired:
        # a per-PROGRAM timeout is a status inside the run (`crash`); only the whole invocation
        # overrunning its budget lands here — a named failure, never retried-until-green
        pytest.fail(f"RUNTIME BUDGET: harness {corpus} {' '.join(args)} exceeded {_budget(corpus):.3g} s "
                    f"(3x measured {MEASURED_S[corpus]} s x CORPUS_BUDGET_SCALE {BUDGET_SCALE})",
                    pytrace=False)


def _base(corpus: str) -> dict:
    return json.loads((CONF / corpus / "baseline.json").read_text(encoding="utf-8"))["programs"]


def _first(corpus: str, pred) -> str:
    return next(n for n, r in sorted(_base(corpus).items()) if pred(r))


def _match(corpus: str) -> str:
    return _first(corpus, lambda r: r.get("js", r.get("run")) in ("match", "pass"))


def _status_is(corpus: str, *sts: str) -> str:
    return _first(corpus, lambda r: any(v in sts for v in r.values() if isinstance(v, str)))


def _witness(*sts: str) -> tuple[str, str, str]:
    """(corpus, a match row, a row with one of `sts`) from the CHEAPEST corpus that still has such a
    row. A control must not hard-wire a corpus whose last row of that status may be FIXED (p2w lost
    its last diverge in 771ca8ae, which left four p2w controls erroring on StopIteration)."""
    for corpus in sorted(CORPORA, key=MEASURED_S.get):
        try:
            return corpus, _match(corpus), _status_is(corpus, *sts)
        except StopIteration:
            continue
    pytest.fail(f"no registered corpus has a baseline row with status {sts}: the control has no witness")


# sweep18b A55: "an #N row" is any status the harness's NEEDS_ISSUE names (harness.py), not `diverge` alone: excm46
# fixed the last `diverge` row (_selftest raise_context), and the #N controls then had no witness while 20 `crash`
# rows still need an issue.
ISSUE_STATUSES = ("diverge", "exc_msg", "crash", "ps_runtime")

EXIT_RATCHET_RED, EXIT_USAGE, EXIT_SETUP = 2, 64, 70  # harness.EXIT_* (req 8.6), pinned here


def _red(r: subprocess.CompletedProcess, *needles: str) -> None:
    assert r.returncode == EXIT_RATCHET_RED, \
        f"control must be RED (exit 2, req 8.6):\n{r.stdout[-2500:]}\n{r.stderr[-800:]}"
    for n in needles:
        assert n in r.stdout, f"missing {n!r}:\n{r.stdout[-2500:]}"


# ---- A: clean ratchet per corpus --------------------------------------------------------------
@pytest.mark.parametrize("corpus", sorted(CORPORA))
def test_a_clean_ratchet_green(corpus):
    r = _run(corpus)
    assert r.returncode == 0, f"{corpus} ratchet must be GREEN:\n{r.stdout[-3000:]}\n{r.stderr[-800:]}"
    assert "RATCHET: OK" in r.stdout and f"{CORPORA[corpus]} programs" in r.stdout, r.stdout[-1500:]
    sha = hashlib.sha256(Path(_pyths()).read_bytes()).hexdigest()
    assert f"sha256 {sha}" in r.stdout, "the header must record the subject binary's sha256"


# ---- B-J: the p2w controls, ported unchanged --------------------------------------------------
def test_b_perturbed_output_goes_red():
    p = _match("p2w_golden")
    _red(_run("p2w_golden", "--only", p, "--mutant", f"perturb:{p}"),
         f"NEW DIVERGE (bug): {p} [js] match -> diverge")


def test_c_dropped_program_goes_red():
    p = _match("p2w_golden")
    _red(_run("p2w_golden", "--only", p, "--mutant", f"drop:{p}"), "INTEGRITY: selected=1 executed=0")


def test_d_tampered_program_goes_red():
    p = _match("p2w_golden")
    _red(_run("p2w_golden", "--only", p, "--mutant", f"tamper:{p}"),
         f"INTEGRITY: {p}.py differs from the pinned upstream sha256",
         f"INTEGRITY: {p} arm source != pinned sha256")


def test_e_tampered_license_goes_red():
    p = _match("p2w_golden")
    _red(_run("p2w_golden", "--only", p, "--mutant", "tamper:LICENSE"),
         "INTEGRITY: LICENSE differs from the verbatim upstream text")


def test_f_shrunk_corpus_goes_red():
    p, q = _match("p2w_golden"), _status_is("p2w_golden", "refuse")
    _red(_run("p2w_golden", "--only", p, "--mutant", f"shrink:{q}"),
         "INTEGRITY: 103 programs on disk, 104 in MANIFEST, expected 104",
         "INTEGRITY: on-disk program names != MANIFEST names")


def test_g_untriaged_known_red_goes_red():
    import harness as H
    assert ISSUE_STATUSES == H.NEEDS_ISSUE  # the witness set IS the harness's #N rule
    for corpus, p, q in (_witness(*ISSUE_STATUSES), _witness("refuse")):  # an #N row and a loud refusal row
        _red(_run(corpus, "--only", p, "--mutant", f"untriage:{q}"), f"UNTRIAGED known-RED: {q} ")


def test_h_unknown_or_unused_mutant_rejected():
    p, q = _match("p2w_golden"), _status_is("p2w_golden", "refuse")
    for m in ("bogus:x", f"perturb:{q}", "tamper:no_such_program", f"mark:{q}", f"edit:{q}",
              f"pragma:{p}", f"assertfail:{q}"):
        r = _run("p2w_golden", "--only", p, "--mutant", m)
        assert r.returncode == EXIT_USAGE and "unknown or would be unused" in r.stderr, (m, r.stderr[-800:])


def test_i_triage_matcher_is_exact():
    base = _base("p2w_golden")
    assert base["class"] == {"js": "match", "wasm": "offwasm"} and "class_property" in base
    p = _match("p2w_golden")
    assert p != "class"
    _red(_run("p2w_golden", "--only", p, "--mutant", "mark:class"), "UNTRIAGED known-RED: class ")


def test_i_stale_triage_entry_goes_red():
    """The OTHER side of the triage gate: a TRIAGE.md row still naming a program whose baseline
    outcome needs no triage (it was fixed) is RED. Live control: a planted stale row (stale:)."""
    p = _match("p2w_golden")
    _red(_run("p2w_golden", "--only", p, "--mutant", f"stale:{p}"), f"STALE TRIAGE entry: {p} ")
    # unusable: a row that still needs triage is never "stale" (the mutant would be inert)
    q = _status_is("p2w_golden", "refuse")
    r = _run("p2w_golden", "--only", p, "--mutant", f"stale:{q}")
    assert r.returncode == EXIT_USAGE, (r.returncode, r.stdout[-800:], r.stderr[-800:])


def test_i_stale_triage_spots():
    """Pure SPOTs of `stale_triaged` (no subprocess): fixed, unknown-name, deviation and offwasm rows
    are stale; a still-failing row (issue or boundary) is not; a mention outside the Programs cell
    never counts. Paired with the live stale: control above."""
    import harness as H
    sc = H.StdoutScorer.__new__(H.StdoutScorer)
    sc.paths = {"js": "js", "wasm": "wasm"}
    reg = "\n## Boundary classes\n| Class | Definition |\n|---|---|\n| boundary:parse | x |\n"
    rows = {"fixed": {"js": "match", "wasm": "offwasm"}, "dev": {"js": "deviation", "wasm": "deviation"},
            "bug": {"js": "diverge", "wasm": "offwasm"}, "ref": {"js": "refuse", "wasm": "refuse"},
            "half": {"js": "match", "wasm": "crash"}}
    text = ("| Root | Issue | Programs |\n|---|---|---|\n| a fixed one (mentions bug) | #1 | fixed, bug, half |\n"
            "| r | boundary:parse | ref, dev |\n| gone | #2 | ghost |\n| prose only | no issue | fixed2 |\n" + reg)
    probs = H.stale_triaged(sc, rows, text)
    assert [p.split()[3] for p in probs] == ["dev", "fixed", "ghost"], probs
    assert "not a program of this corpus" in probs[2], probs
    assert H.stale_triaged(sc, rows, text.replace("fixed, bug", "bug").replace("ref, dev", "ref")
                           .replace("| gone | #2 | ghost |\n", "")) == []


def test_j_harness_side_source_edit_goes_red():
    p = _match("p2w_golden")
    r = _run("p2w_golden", "--only", p, "--mutant", f"edit:{p}")
    _red(r, f"INTEGRITY: {p} arm source != pinned sha256")
    assert "differs from the pinned upstream sha256" not in r.stdout, r.stdout[-2000:]


# ---- K: integrity controls on every external corpus -------------------------------------------
@pytest.mark.parametrize("corpus", EXTERNAL)
def test_k_integrity_controls(corpus):
    n = CORPORA[corpus]
    p = _match(corpus)
    q = _first(corpus, lambda r: r != _base(corpus)[p])  # a different, non-match row
    rel = json.loads((CONF / corpus / "corpus.json").read_text(encoding="utf-8"))
    _red(_run(corpus, "--only", p, "--mutant", f"drop:{p}"), "INTEGRITY: selected=1 executed=0")
    _red(_run(corpus, "--only", p, "--mutant", f"tamper:{p}"),
         "differs from the pinned upstream sha256", f"INTEGRITY: {p} arm source != pinned sha256")
    _red(_run(corpus, "--only", p, "--mutant", f"shrink:{q}"),
         f"INTEGRITY: {n - 1} programs on disk, {n} in MANIFEST, expected {n}")
    _red(_run(corpus, "--only", p, "--mutant", f"untriage:{q}"), f"UNTRIAGED known-RED: {q} ")
    _red(_run(corpus, "--only", p, "--mutant", "tamper:LICENSE"),
         "INTEGRITY: LICENSE differs from the verbatim upstream text")
    if corpus == "nuitka_basics":  # a full run (the drift check is whole-corpus); the smallest arm
        _red(_run(corpus, "--mutant", f"exclude:{q}"), "program set drift vs baseline")
    r = _run(corpus, "--only", p, "--mutant", f"vanish:{q}")
    _red(r, "INTEGRITY: MANIFEST upstream_selected=")
    assert "program set drift" not in r.stdout and "programs on disk" not in r.stdout, \
        "vanish must be caught by the upstream_selected invariant ALONE:\n" + r.stdout[-2000:]
    assert rel["expected_count"] == n


# ---- L: the triage gate (r1 B1) ----------------------------------------------------------------
def test_l_boundary_misuse_and_unregistered_class_go_red():
    corpus, p, q = _witness(*ISSUE_STATUSES)
    _red(_run(corpus, "--only", p, "--mutant", f"bmisuse:{q}"), f"UNTRIAGED known-RED: {q} ")
    p = _match("p2w_golden")
    s = _status_is("p2w_golden", "refuse")
    _red(_run("p2w_golden", "--only", p, "--mutant", f"bclass:{s}"),
         "unregistered boundary class boundary:__unregistered__")


# ---- M: the exception scorer, end-to-end on the self-test fixture ------------------------------
def test_m_exception_scorer_controls():
    base = _base("_selftest")
    assert base["raise_plain"] == {"js": "match"} and base["raise_cause"] == {"js": "match"}
    # #858: the program is the started module (`__main__`); a runner that only imports it makes this row diverge
    assert base["main_block"] == {"js": "match"}
    # excm46 (main): the implicit __context__ chain is kept, so the witness MATCHES CPython now (the baseline moved
    # with it, sweep18b A53). The scorer still never takes a lost chain for a match: the pure SPOT in
    # test_n_normalisation_spots (`exc_compare(chained, [final line]) == "diverge"`) holds that, and the M control
    # below runs it on the fixture's own witness text.
    assert base["raise_context"] == {"js": "match"}, base
    import normalise as N
    N.DISABLED.clear()
    tb = "Traceback (most recent call last):\n  File \"raise_context.py\", line 5, in <module>\n"
    chained = (tb + "ZeroDivisionError: division by zero\n\nDuring handling of the above exception, "
               "another exception occurred:\n\n" + tb + "ValueError: while handling\n")
    assert N.exc_compare(N.cpython_chain(chained), ["ValueError: while handling"]) == "diverge", \
        "lost __context__ must be a diverge, never a match"
    _red(_run("_selftest", "--only", "raise_plain", "--mutant", "noexc:raise_plain"),
         "NEW DIVERGE (bug): raise_plain [js] match -> diverge")
    _red(_run("_selftest", "--only", "raise_plain", "--mutant", "excmsg:raise_plain"),
         "REGRESSION: raise_plain [js] match -> exc_msg")
    _red(_run("_selftest", "--only", "self_check", "--mutant", "assertfail:self_check"),
         "NEW DIVERGE (bug): self_check [js] match -> diverge")
    r = _run("_selftest")
    assert r.returncode == 0 and "RATCHET: OK" in r.stdout, r.stdout[-2000:]


# ---- N: named normalisation rules --------------------------------------------------------------
def test_n_normal_addr_live_witness():
    _red(_run("rustpython", "--only", "syntax_decorator", "--mutant", "normal:addr"),
         "NEW DIVERGE (bug): syntax_decorator [js] match -> diverge")


def test_n_normalisation_spots():
    import normalise as N
    N.DISABLED.clear()
    assert N.addr("<A object at 0x1f>") == N.addr("<A object at 0xABC>")
    assert N.addr("<A object at 0x1>") != N.addr("<B object at 0x2>")
    assert N.did_you_mean("name 'x' is not defined. Did you mean: 'y'?") == "name 'x' is not defined"
    assert N.did_you_mean("name 'x' is not defined. Did you mean: 'y'?") != N.did_you_mean(
        "name 'z' is not defined. Did you mean: 'y'?")
    tb = "Traceback (most recent call last):\n  File \"a.py\", line 1, in <module>\n    x\n    ^\n"
    chained = (tb + "ZeroDivisionError: division by zero\n\nDuring handling of the above exception, "
               "another exception occurred:\n\n" + tb + "ValueError: x\n")
    assert N.cpython_chain(chained) == ["ZeroDivisionError: division by zero", "@context", "ValueError: x"]
    assert N.cpython_chain(tb + "ValueError: line one\nline two\n") == ["ValueError: line one\nline two"]
    assert N.cpython_chain("no traceback here") is None
    # identical FINAL line, lost chain -> not equal (r1 B2)
    assert N.exc_compare(N.cpython_chain(chained), ["ValueError: x"]) == "diverge"
    assert N.exc_compare(["ValueError: x"], ["ValueError: y"]) == "exc_msg"
    assert N.exc_compare(["ValueError: x"], ["TypeError: x"]) == "diverge"
    assert N.exc_compare(["A: 1", "@cause", "B: 2"], ["A: 1", "@context", "B: 2"]) == "diverge"
    assert N.exc_compare(["ValueError: x"], ["ValueError: x"]) == "match"
    N.DISABLED.add("exc_chain")
    try:
        assert N.exc_compare(["ValueError: x"], ["ValueError: x"], "tb-a", "tb-b") == "diverge"
    finally:
        N.DISABLED.clear()


# ---- O: A.11a pragma guards + autotester scorer controls ---------------------------------------
def test_o_pragma_inventory_and_shim_controls():
    p = "arguments"
    _red(_run("autotester", "--only", p, "--mutant", f"pragma:{p}"), f"PRAGMA inventory drift: {p}")
    _red(_run("autotester", "--only", p, "--mutant", "tamper:autotester_shim"),
         "pinned support file autotester_shim.py differs from its sha256")


def test_o_honour_ecom_goes_red():
    t = "executable_comments"
    r = _run("autotester", "--only", t, "--mutant", f"honour:{t}")
    _red(r, f"{t}: baseline ")
    assert "arm source != pinned" not in r.stdout  # the pin stays green: only the SUBJECT differs


def test_o_autotester_scorer_controls():
    p = _match("autotester")
    _red(_run("autotester", "--only", p, "--mutant", f"perturb:{p}"), f"NEW DIVERGE (bug): {p}")
    _red(_run("autotester", "--only", p, "--mutant", f"edit:{p}"), f"INTEGRITY: {p} arm source != pinned")
    _red(_run("autotester", "--only", p, "--mutant", f"mark:{p}"), f"UNTRIAGED known-RED: {p} ")
    # the autotester's last `diverge` testlet was FIXED (its baseline has none now): the bmisuse arm runs live on an
    # autotester #N row while one exists, and the scorer's own needs() rule is pinned either way (no StopIteration)
    import harness as H
    sc = H.AutotesterScorer.__new__(H.AutotesterScorer)
    assert sc.needs({"run": "diverge"}) == sc.needs({"run": "ps_runtime"}) == "issue"
    assert sc.needs({"run": "compile_fail"}) == "loud" and sc.needs({"run": "pass"}) is None
    try:
        q = _first("autotester", lambda r: r["run"] in ("diverge", "ps_runtime"))
        _red(_run("autotester", "--only", p, "--mutant", f"bmisuse:{q}"), f"UNTRIAGED known-RED: {q} ")
    except StopIteration:
        corpus, m, q = _witness(*ISSUE_STATUSES)
        _red(_run(corpus, "--only", m, "--mutant", f"bmisuse:{q}"), f"UNTRIAGED known-RED: {q} ")


def test_o_pragma_spot_and_honouring_compiler_control(monkeypatch):
    gate_node()
    # test-SCOPED (r11 C3): a bare os.environ write leaked the raw backslash path into every later test's oracle
    monkeypatch.setenv("PYTHS_BIN", os.environ.get("PYTHS_BIN") or _pyths())
    monkeypatch.setenv("PYTHS_ORACLE_PYTHON", os.environ.get("PYTHS_ORACLE_PYTHON") or ORACLE_PY)
    import pragma_probe as P
    res = P.probe()
    for scope in ("module", "function"):
        assert res[scope]["same_stdout"] and not res[scope]["rawjs_ran"], (scope, res[scope])
    u = res["unbound_module"]
    assert u["cpython"]["rc"] != 0 and u["pyths"]["rc"] != 0 and u["pyths"]["stdout"] == ""
    assert "__pragma__" in u["pyths"]["err"]
    h = P.probe(honour=True)["module"]
    assert h["rawjs_ran"] and not h["same_stdout"], "a pragma-honouring compiler must turn the SPOT RED"


# ---- P: the subject (r1 B4 / r2 B6) ------------------------------------------------------------
def test_p_hybrid_runtime_refused(tmp_path):
    rt = tmp_path / "runtime"
    shutil.copytree(REPO / "runtime" / "src", rt / "src")
    shutil.copy(REPO / "runtime" / "package.json", rt / "package.json")
    op = rt / "src" / "operators.js"
    b = op.read_bytes()
    op.write_bytes(b[:-2] + bytes([b[-2] ^ 0x20]) + b[-1:])
    p = _match("p2w_golden")
    r = _run("p2w_golden", "--only", p, env_extra={"PYTHS_RUNTIME": str(rt / "src" / "index.js")})
    assert r.returncode == EXIT_SETUP and "is not embedded verbatim in the subject binary" in r.stdout, \
        r.stdout[-1500:]
    r = _run("p2w_golden", "--only", p, env_extra={"PYTHS_BIN": str(tmp_path / "no_such_pyths")})
    assert r.returncode == EXIT_SETUP and "SUBJECT ERROR: pyths binary not found" in r.stdout, r.stdout[-1500:]


# ---- Q: per-corpus licence + support pins ------------------------------------------------------
def test_q_licence_footer_and_support_pin():
    p = _match("nuitka_basics")
    _red(_run("nuitka_basics", "--only", p, "--mutant", f"unlicensed:{p}"),
         f"INTEGRITY: {p}.py lacks the upstream licence header")
    q = _match("rustpython")
    _red(_run("rustpython", "--only", q, "--mutant", "tamper:testutils"),
         "pinned support file testutils.py differs from its sha256")


# ---- R: pure scorer SPOTs ----------------------------------------------------------------------
def test_r_scorer_spots():
    import harness as H
    # the autotester phase is structural (r2 B5): only pyths run's final node-phase marker is runtime
    assert H.run_phase_failed("TypeError: unsupported operand type(s)\n\x1b[31mError: Node.js execution failed\x1b[0m\n")
    assert not H.run_phase_failed("error: unsupported syntax\nError: 1 compile error(s)\n")
    assert not H.run_phase_failed("Error: Node.js execution failed\nprogram text after\n")

    class _C:
        cfg = {"oracle_exceptions": "error", "paths": {"js": "js"}}
        timeout = 5
    sc = H.StdoutScorer.__new__(H.StdoutScorer)
    sc.c, sc.paths, sc.score_exc, sc.assert_div, sc.skip_probe = _C, {"js": "js"}, False, False, False
    run = {"phase": "run", "rc": 3, "stdout": "a\n", "log": "", "admitted": [], "stderr": ""}
    # assert split: a self-check AssertionError is a DIVERGE; any other throw after a prefix is a CRASH
    assert sc.score("js", "a\nb\n", None, "", {**run, "exc": ["AssertionError: x"]})["status"] == "diverge"
    assert sc.score("js", "a\nb\n", None, "", {**run, "exc": ["TypeError: x"]})["status"] == "crash"
    # a foreign engine error against a CPython exception is a crash, never "right type wrong message"
    sc.score_exc = True
    st = sc.score("js", "a\n", ["TypeError: bad operand"], "", {**run, "exc": ["JS:TypeError: Cannot read"]})
    assert st["status"] == "crash", st
    st = sc.score("js", "a\n", ["TypeError: bad operand"], "", {**run, "exc": ["TypeError: other"]})
    assert st["status"] == "exc_msg", st
    st = sc.score("js", "a\n", ["TypeError: x"], "", {**run, "rc": 0, "exc": None})
    assert st["status"] == "diverge" and "missing exception" in st["detail"], st


# ---- S: the memory cap (spawn.py) — paired control ---------------------------------------------
_HOG = ("chunks = []\n"
        "for _ in range(64):\n"
        "    chunks.append(bytearray(64 * 1024 * 1024))  # 64 x 64 MiB = 4 GiB COMMITTED\n"
        "    # (calloc: pages untouched; the Windows cap is on commit, POSIX on address space/data)\n"
        "print('allocated', len(chunks))\n")


def _hog_verdict(tmp_path):
    import vendor as V
    runs = [V.H.run([*V.H.ORACLE, "-X", "utf8", str(tmp_path / "hog.py")], timeout=120)]
    return V.decide(runs * 2, True), runs[0]


def test_s_memory_cap_kills_a_4gib_program_and_its_removal_goes_red(tmp_path, monkeypatch):
    """A planted program committing ~4 GiB must be killed by the 1 GiB cap and recorded as the
    named exclusion `oracle_resource_limit` (never silently skipped). Paired control: with the cap
    wiring removed (the job/rlimit step replaced by a no-op) the same program runs to completion
    and is NOT recorded — so this assertion depends on the wiring, not on the program."""
    import spawn
    (tmp_path / "hog.py").write_text(_HOG, encoding="utf-8")
    verdict, (rc, out, err) = _hog_verdict(tmp_path)
    assert rc == spawn.RESOURCE_RC and err.startswith("RESOURCE_LIMIT"), (rc, out, err[-400:])
    assert "allocated" not in out
    assert verdict and verdict["code"] == "oracle_resource_limit", verdict
    # --- the cap wiring removed: the same program is no longer stopped ---
    if sys.platform == "win32":
        def no_cap(proc, limit):
            spawn._ntdll.NtResumeProcess(int(proc._handle))
            import threading
            hit, done, t = threading.Event(), threading.Event(), threading.Thread(target=lambda: None)
            t.start()  # an UNCAPPED job (no limits set) stands in for the removed wiring
            return (spawn._k32.CreateJobObjectW(None, None), spawn._k32.CreateJobObjectW(None, None),
                    hit, done, t)
        monkeypatch.setattr(spawn, "_cap_windows", no_cap)
    else:
        monkeypatch.setattr(spawn, "_posix_argv", lambda cmd, limit, is_oracle: [str(x) for x in cmd])
    verdict2, (rc2, out2, _) = _hog_verdict(tmp_path)
    assert rc2 == 0 and "allocated 64" in out2, (rc2, out2)
    assert verdict2 is None, "without the cap the hog must NOT be recorded (the control is live)"


def test_r_skip_probe_and_resource_spots():
    """r4 SF-1: the MicroPython `skip_probe` rule can only turn a correct-prefix + SKIP into a loud
    crash — a WRONG prefix before SKIP stays diverge, and with the option off it is a diverge.
    The memory cap on the SUBJECT is a crash (loud), never a value."""
    import harness as H

    class _C:
        cfg = {"oracle_exceptions": "error", "paths": {"js": "js"}}
        timeout = 5
    sc = H.StdoutScorer.__new__(H.StdoutScorer)
    sc.c, sc.paths, sc.score_exc, sc.assert_div, sc.skip_probe = _C, {"js": "js"}, False, False, True
    run = {"phase": "run", "rc": 0, "log": "", "admitted": [], "stderr": "", "exc": None}
    assert sc.score("js", "a\nb\n", None, "", {**run, "stdout": "a\nSKIP\n"})["status"] == "crash"
    assert sc.score("js", "a\nb\n", None, "", {**run, "stdout": "x\nSKIP\n"})["status"] == "diverge"
    assert sc.score("js", "a\nSKIP\n", None, "", {**run, "stdout": "a\nSKIP\n"})["status"] == "match"
    sc.skip_probe = False
    assert sc.score("js", "a\nb\n", None, "", {**run, "stdout": "a\nSKIP\n"})["status"] == "diverge"
    st = sc.score("js", "a\nb\n", None, "", {**run, "rc": H.RESOURCE_RC, "stdout": "a\n"})
    assert st["status"] == "crash" and "memory cap" in st["detail"], st
    # r1 B2: a WRONG value printed, then the memory cap (> 1 GiB) -> diverge, never crash; the same
    # prefix rule for the output budget (r1 B1), and on a CPython-exception corpus
    st = sc.score("js", "a\nb\n", None, "", {**run, "rc": H.RESOURCE_RC, "stdout": "WRONG\n"})
    assert st["status"] == "diverge" and "memory cap" in st["detail"], st
    st = sc.score("js", "a\nb\n", None, "", {**run, "rc": H.OUTPUT_RC, "stdout": "a\n"})
    assert st["status"] == "crash" and "output budget" in st["detail"], st
    st = sc.score("js", "a\nb\n", None, "", {**run, "rc": H.OUTPUT_RC, "stdout": "a\nbX"})
    assert st["status"] == "diverge" and "output budget" in st["detail"], st
    sc.score_exc = True
    st = sc.score("js", "a\n", ["TypeError: x"], "", {**run, "rc": H.RESOURCE_RC, "stdout": "b\n"})
    assert st["status"] == "diverge", st
    sc.score_exc = False
    # compile phase: a diagnosed exit (1/2) is a refusal; any abnormal exit is a crash (r4 SF-3)
    comp = {"phase": "compile", "stdout": "", "admitted": [], "log": "error: x"}
    assert sc.score("js", "", None, "", {**comp, "rc": 1})["status"] == "refuse"
    assert sc.score("js", "", None, "", {**comp, "rc": -1073741571})["status"] == "crash"


# ---- T: the OUTPUT budget (spawn.py, r1 B1) + S1/S2 — paired controls --------------------------
# ~8 MB/s in 1 MiB writes: past the 4 MiB budget in well under a second, yet slow enough not to
# hurt this test process when the budget is removed (the control) and it runs to the timeout.
_SPEW = ("import sys, time\n"
         "line = 'x' * 1023 + chr(10)\n"
         "while True:\n"
         "    sys.stdout.write(line * 1024)\n"
         "    sys.stdout.flush()\n"
         "    time.sleep(0.125)\n")


def test_t_output_budget_bounds_the_parent_and_its_removal_goes_red(tmp_path, monkeypatch):
    """A program that prints forever is killed at the capture budget: OUTPUT_RC with a captured
    prefix of at most OUT_LIMIT bytes, long before the timeout; CPython doing so is the named
    vendor exclusion `oracle_output_limit`. Paired control: with the budget removed the same
    program runs to the timeout and the parent holds MORE than 4 MiB (the unbounded capture)."""
    import time
    import spawn
    import vendor as V
    f = tmp_path / "spew.py"
    f.write_text(_SPEW, encoding="utf-8")
    cmd = [*V.H.ORACLE, "-X", "utf8", str(f)]
    t0 = time.monotonic()
    rc, out, err = V.H.run(cmd, timeout=20)
    took = time.monotonic() - t0
    assert rc == spawn.OUTPUT_RC and err.startswith("OUTPUT_LIMIT: stdout"), (rc, err[:200])
    assert 0 < len(out.encode("utf-8")) <= spawn.OUT_LIMIT and ("x" * 1023 + "\n") in out
    assert took < 15, f"the budget must stop the program, not the 20 s timeout ({took:.1f} s)"
    verdict = V.decide([(rc, out, err)] * 2, True)
    assert verdict and verdict["code"] == "oracle_output_limit", verdict
    assert "oracle_output_limit" in V.H.EXCLUSION_CODES
    # --- the budget removed: the same program is no longer stopped by it ---
    monkeypatch.setattr(spawn, "OUT_LIMIT", 1 << 40)
    rc2, out2, err2 = V.H.run(cmd, timeout=3)
    assert rc2 == spawn.TIMEOUT_RC and err2.startswith("TIMEOUT"), (rc2, err2[:200])
    assert len(out2) > 4 << 20, "without the budget the parent captures past 4 MiB (control live)"


def test_t_truncated_capture_is_an_exact_prefix():
    """A capture cut inside a multi-byte UTF-8 sequence (or between CR and LF) stays an exact
    prefix of the real output — the scorers' `py_out.startswith(out)` rule depends on it; an
    UNtruncated capture keeps the replacement character (nothing is hidden)."""
    import spawn
    cut = bytearray("aé".encode("utf-8")[:2])
    assert spawn._decode(cut, True) == "a"
    assert spawn._decode(cut, False) == "a�"
    assert spawn._decode(bytearray(b"a\r\nb\r"), True) == "a\nb"


# one correct line + the FIRST byte of a 2-byte char sit in the pipe, then the program hangs
_MIDCHAR = ("import sys, time\n"
            "sys.stdout.buffer.write('\\u00e9\\n'.encode() + '\\u00e9'.encode()[:1])\n"
            "sys.stdout.buffer.flush()\n"
            "time.sleep(60)\n")


def _scorer():
    import harness as H

    class _C:
        cfg = {"oracle_exceptions": "error", "paths": {"js": "js"}}
        timeout = 5
    sc = H.StdoutScorer.__new__(H.StdoutScorer)
    sc.c, sc.paths, sc.score_exc, sc.assert_div, sc.skip_probe = _C, {"js": "js"}, False, False, False
    return sc


def test_t_kill_inside_a_multibyte_char_is_a_crash_not_a_diverge(tmp_path, monkeypatch):
    """r2 S1: a kill (here the timeout; equally the memory cap or the OTHER stream's overflow) that
    cuts a stream inside a UTF-8 sequence must not invent U+FFFD: the capture stays an exact
    prefix, so a correct prefix + kill scores `crash`. Paired control: the old rule (only a
    stream's OWN overflow decodes it as truncated) turns the same run into `diverge`."""
    import spawn
    import vendor as V
    (tmp_path / "mid.py").write_text(_MIDCHAR, encoding="utf-8")
    cmd = [*V.H.ORACLE, "-X", "utf8", str(tmp_path / "mid.py")]
    run = {"phase": "run", "log": "", "admitted": [], "exc": None}
    py_out = "\u00e9\n\u00e9\n"
    rc, out, err = V.H.run(cmd, timeout=2)
    assert rc == spawn.TIMEOUT_RC and out == "\u00e9\n", (rc, out, err[:200])
    st = _scorer().score("js", py_out, None, "", {**run, "rc": rc, "stdout": out, "stderr": err})
    assert st["status"] == "crash", st

    # the same through _result directly: the memory cap, and a stderr-only overflow
    class _Cap:
        def __init__(self, b, over):
            self.buf, self.over = bytearray(b), over
    cut = "\u00e9\n".encode() + "\u00e9".encode()[:1]
    r = spawn._result(1, _Cap(cut, False), _Cap(b"", False), False, False, True, 1, 1)
    assert r[0] == spawn.RESOURCE_RC and r[1] == "\u00e9\n", r
    r = spawn._result(1, _Cap(cut, False), _Cap(b"e", True), False, True, False, 1, 1)
    assert r[0] == spawn.OUTPUT_RC and r[1] == "\u00e9\n", r
    assert r[2].startswith("OUTPUT_LIMIT: stderr (stdout cut by the kill)"), r[2]
    # --- control: decode a stream as truncated only on its OWN overflow (the r1 rule) ---
    orig = spawn._decode
    monkeypatch.setattr(spawn, "_decode", lambda buf, truncated: orig(buf, False))
    rc2, out2, err2 = V.H.run(cmd, timeout=2)
    assert rc2 == spawn.TIMEOUT_RC and out2.endswith("\ufffd"), (rc2, out2)
    st2 = _scorer().score("js", py_out, None, "", {**run, "rc": rc2, "stdout": out2, "stderr": err2})
    assert st2["status"] == "diverge", st2


def test_t_divergence_detail_is_bounded(monkeypatch):
    """r2 S2: a row's `detail` never retains output-proportional text: classify_outputs keeps at
    most EXAMPLES example pairs of at most EXAMPLE_CHARS each. Paired control: with the length
    bound lifted the same 1 MiB wrong line lands in `detail`."""
    import diffnorm
    run = {"phase": "run", "log": "", "admitted": [], "exc": None, "stderr": "", "rc": 0}
    py_out = "".join(f"{'a' * (1 << 20)}{i}\n" for i in range(5))
    bad = "".join(f"{'b' * (1 << 20)}{i}\n" for i in range(5))
    cat, ex = diffnorm.classify_outputs(py_out, bad)
    assert cat == "real" and len(ex) == diffnorm.EXAMPLES == 3, (cat, len(ex))
    assert all(len(av) <= 200 and len(bv) <= 200 for _, av, bv, _ in ex)
    st = _scorer().score("js", py_out, None, "", {**run, "stdout": bad})
    assert st["status"] == "diverge" and len(st["detail"]) < 2000, len(st["detail"])
    monkeypatch.setattr(diffnorm, "EXAMPLE_CHARS", None)
    st2 = _scorer().score("js", py_out, None, "", {**run, "stdout": bad})
    assert len(st2["detail"]) > 1 << 20, "without the bound the wrong line is retained (control live)"


def test_t_autotester_cap_drops_only_an_unterminated_last_line():
    """r2 S3: the autotester cap verdict drops the last transcript line only when the stdout is
    UNTERMINATED (a cut mid-line) -- a complete wrong last line (stderr-only overflow, or a cut
    right after a newline) is a diverge, never hidden; a partial correct line is a crash.
    The first assert is the control: the r1 rule (drop the last line on OUTPUT_RC) called it ok."""
    import harness as H

    def eq(a, b):
        return sum(1 for x, y in zip(a, b) if x == y)
    t_py = ["1", "2"]
    assert H.cap_prefix_ok(t_py, ["1", "WRONG"], "1\nWRONG\n", eq) is False  # complete: checked
    assert H.cap_prefix_ok(t_py, ["1", "WRO"], "1\nWRO", eq) is True  # partial: dropped
    assert H.cap_prefix_ok(t_py, ["1", "2"], "1\n2\n", eq) is True
    assert H.cap_prefix_ok(t_py, ["X", "2"], "X\n2", eq) is False  # wrong before the cut
    assert H.cap_prefix_ok(t_py, [], "", eq) is True


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object completion port")
def test_t_completion_port_is_drained_before_hit_is_read(tmp_path, monkeypatch):
    """r1 S1: the memory-limit message must be seen even if the watcher never dequeued it. With
    the watcher disabled the job is not terminated and CPython exits on its own MemoryError — yet
    the post-exit drain still reports RESOURCE_RC. Paired control: drain removed too -> rc 1."""
    import harness as H
    import spawn
    (tmp_path / "hog.py").write_text(_HOG, encoding="utf-8")
    cmd = [*H.ORACLE, "-X", "utf8", str(tmp_path / "hog.py")]
    monkeypatch.setattr(spawn, "_watch", lambda job, port, hit, done: None)
    rc, _, err = spawn.run_capped(cmd, timeout=120, oracle=True)
    assert rc == spawn.RESOURCE_RC and err.startswith("RESOURCE_LIMIT"), (rc, err[-300:])
    monkeypatch.setattr(spawn, "_drain", lambda port, hit: None)
    rc2, _, err2 = spawn.run_capped(cmd, timeout=120, oracle=True)
    assert rc2 == 1 and "MemoryError" in err2, (rc2, err2[-300:])


@pytest.mark.skipif(sys.platform == "win32", reason="the POSIX rlimit trampoline (runs on Linux CI)")
def test_t_posix_trampoline_sets_the_rlimit_and_keeps_popen_errors(monkeypatch):
    """r1 S2: the POSIX branch execs through the setrlimit trampoline (no preexec_fn from the
    4-thread pool): the oracle gets RLIMIT_AS, everything else RLIMIT_DATA, the exec'd program is
    the one requested, and a missing executable still raises FileNotFoundError. Paired control:
    with the trampoline removed the limit is not applied."""
    import spawn
    probe = ("import resource\n"
             "print(resource.getrlimit(resource.RLIMIT_AS)[0],"
             " resource.getrlimit(resource.RLIMIT_DATA)[0])\n")
    cmd = [sys.executable, "-c", probe]
    rc, out, err = spawn.run_capped(cmd, timeout=30, oracle=True)
    assert rc == 0 and out.split()[0] == str(spawn.MEM_LIMIT), (rc, out, err)
    rc, out, err = spawn.run_capped(cmd, timeout=30, oracle=False)
    assert rc == 0 and out.split()[1] == str(spawn.MEM_LIMIT), (rc, out, err)
    with pytest.raises(FileNotFoundError):
        spawn.run_capped(["definitely-not-an-executable-535"], timeout=5)
    monkeypatch.setattr(spawn, "_posix_argv", lambda c, limit, is_oracle: [str(x) for x in c])
    rc, out, err = spawn.run_capped(cmd, timeout=30, oracle=True)
    assert rc == 0 and out.split()[0] != str(spawn.MEM_LIMIT), (rc, out, err)


@pytest.mark.skipif(sys.platform == "win32", reason="the POSIX rlimit trampoline (runs on Linux CI)")
def test_t_posix_cap_kind_follows_the_child_not_the_oracle_flag(monkeypatch):
    """RELPREP2 A1 (release rehearsal A1): `oracle=True` is also how callers label a node / `pyths run` child (the
    regex harnesses' `capped()`), and RLIMIT_AS refuses V8's WASM guard reservations. The cap kind is decided from
    the CHILD in ONE place (`spawn._address_space_cap`): the CPython oracle keeps RLIMIT_AS, node gets RLIMIT_DATA.
    Paired control: the reverted rule (cap kind == the caller's flag) turns the same node probe RED."""
    import spawn
    if shutil.which("node") is None:
        pytest.fail("node is required for the A1 cap-kind control (a missing oracle is a FAILURE, never a skip)")
    probe = ["node", "-e", "new WebAssembly.Memory({initial:256}); console.log('ok')"]
    path = os.environ.get("PATH")
    assert spawn._address_space_cap([sys.executable, "-c", "pass"], None, path, True) is True
    assert spawn._address_space_cap([sys.executable, "-c", "pass"], None, path, False) is False
    assert spawn._address_space_cap(probe, None, path, True) is False
    rc, out, err = spawn.run_capped(probe, timeout=60, oracle=True)
    assert rc == 0 and out.strip() == "ok", (rc, out, err[-400:])
    # the oracle itself is still under RLIMIT_AS (the pre-existing contract, test_t_posix_trampoline_*)
    rc, out, err = spawn.run_capped([sys.executable, "-c", "import resource; print(resource.getrlimit("
                                     "resource.RLIMIT_AS)[0])"], timeout=30, oracle=True)
    assert rc == 0 and out.strip() == str(spawn.MEM_LIMIT), (rc, out, err)
    monkeypatch.setattr(spawn, "_address_space_cap", lambda cmd, cwd, path, oracle: oracle)  # the reverted rule
    rc, out, err = spawn.run_capped(probe, timeout=60, oracle=True)
    assert rc != 0 and "WebAssembly.Memory" in err, ("control vacuous: node ran under RLIMIT_AS", rc, out, err[-400:])


def test_t_runtime_budget_overrun_is_a_named_failure(monkeypatch):
    """Plan §5 N3 paired control: an invocation that overruns its budget fails NAMING the budget
    (here the budget is shrunk to milliseconds), never a silent pass or a bare TimeoutExpired."""
    monkeypatch.setattr(sys.modules[__name__], "BUDGET_SCALE", 1e-4)
    with pytest.raises(pytest.fail.Exception, match="RUNTIME BUDGET: harness _selftest"):
        _run("_selftest")


# ---- U: the ONE exit-code table + oracle identity + emit-record builders (evidence spec) -------
def test_u_exit_table_spots():
    import harness as H
    assert (H.EXIT_GREEN, H.EXIT_RATCHET_RED, H.EXIT_ORACLE_ERROR, H.EXIT_EMIT_REFUSED) == (0, 2, 3, 4)
    assert (H.EXIT_USAGE, H.EXIT_SETUP) == (EXIT_USAGE, EXIT_SETUP) and 2 not in (EXIT_USAGE, EXIT_SETUP)
    oe = "ORACLE ERROR: p [js] (CPython failed; program unscored): x"
    assert H.ratchet_exit([]) == 0
    assert H.ratchet_exit([oe, oe]) == 3
    assert H.ratchet_exit([oe, "NEW DIVERGE (bug): p [js] match -> diverge: d"]) == 2  # 2 beats 3
    assert H.ratchet_exit(["INTEGRITY: selected=1 executed=0"]) == 2
    # a line that merely MENTIONS an oracle error is not one (prefix rule, not substring)
    assert H.ratchet_exit(["REGRESSION: p [js] match -> crash: ORACLE ERROR: x"]) == 2
    assert H.combine_exits(2, 4) == 4 and H.combine_exits(3, 4) == 4 and H.combine_exits(3, 2) == 2
    assert H.combine_exits(0, 3) == 3 and H.combine_exits(0, 0) == 0 and H.combine_exits(0, 70) == 70
    # paired control: a precedence that ranks the flake (3) above the regression (2) is caught by
    # the (3, 2) SPOT above -- the mutant gives 3 where the shipped table gives 2
    def mutant_combine(*codes):
        return next((c for c in (4, 3, 2) if c in codes), 0)
    assert mutant_combine(3, 2) != H.combine_exits(3, 2), "mutant stayed green"


def test_u_usage_error_is_never_the_ratchet_code():
    r = subprocess.run([sys.executable, str(HARNESS), "p2w_golden", "--no-such-flag"], cwd=str(REPO),
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == EXIT_USAGE, (r.returncode, r.stderr[-500:])
    r = subprocess.run([sys.executable, str(HARNESS), "p2w_golden", "--emit-evidence", "--only", "x"],
                       cwd=str(REPO), capture_output=True, text=True, timeout=120)
    assert r.returncode == EXIT_USAGE and "--emit-evidence runs the whole corpus" in r.stderr, r.stderr[-500:]
    r = subprocess.run([sys.executable, str(HARNESS), "p2w_golden", "--migrate-from", "HEAD"],
                       cwd=str(REPO), capture_output=True, text=True, timeout=120)
    assert r.returncode == EXIT_USAGE and "--migrate-from needs --emit-evidence" in r.stderr, r.stderr[-500:]


def test_u_oracle_identity_is_derived():
    import harness as H
    base = {"build": "tags/v3.14.7", "executable": "x", "implementation": "cpython"}
    assert H.oracle_identity({**base, "version_info": [3, 14, 7, "final", 0]}) == ("CPython", "3.14.7")
    assert H.oracle_identity({**base, "version_info": [3, 15, 0, "candidate", 2]}) == ("CPython", "3.15.0rc2")
    assert H.oracle_identity({**base, "version_info": [3, 15, 0, "alpha", 1]}) == ("CPython", "3.15.0a1")
    with pytest.raises(H.ProbeFailed, match="oracle is not CPython") as e:
        H.oracle_identity({**base, "implementation": "pypy", "version_info": [3, 11, 0, "final", 0]})
    assert e.value.kind == "identity"
    # the probe against the REAL oracle: one canonical line, the resolved interpreter, CPython 3.14
    d = H.probe_oracle([sys.executable])
    assert sorted(d) == ["build", "executable", "implementation", "version_info"]
    assert Path(d["executable"]).is_file() and H.oracle_identity(d)[1].startswith("3.14.")
    # an oracle that cannot be spawned at all is kind 'spawn' (exit 3), never a crash
    with pytest.raises(H.ProbeFailed) as e:
        H.probe_oracle([str(REPO / "no-such-dir" / "python")])
    assert e.value.kind == "spawn"


def test_u_all_oracle_error_run_is_exit_3(tmp_path):
    """Gate mode, live: an oracle whose probe passes but whose pinned executable cannot be spawned
    scores EVERY program `oracle_error` -> exit 3 (an unspawnable oracle is caught, not a crash).
    Paired clean case: test_a (the real oracle) is exit 0."""
    stub = tmp_path / "stub.py"
    ident = {"build": "stub", "executable": (tmp_path / "gone" / "python").as_posix(),
             "implementation": "cpython", "version_info": [3, 14, 7, "final", 0]}
    stub.write_text("import sys\nif '-c' in sys.argv[1:]:\n    print(%r)\n    sys.exit(0)\nsys.exit(1)\n"
                    % json.dumps(ident, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    import shlex
    r = _run("_selftest", env_extra={"PYTHS_ORACLE_PYTHON": shlex.join([Path(sys.executable).as_posix(),
                                                                         stub.as_posix()])})
    assert r.returncode == 3, f"all-ORACLE-ERROR must be exit 3:\n{r.stdout[-2000:]}\n{r.stderr[-500:]}"
    assert "RATCHET: FAIL" in r.stdout and "ORACLE SPAWN FAILED" in r.stdout, r.stdout[-2000:]
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith("  - ")]
    assert lines and all(ln.startswith("  - ORACLE ERROR:") for ln in lines), lines[:5]


def test_u_emit_record_builders():
    import harness as H
    a = H.authorship({"upstream": {"repo": "https://github.com/Nuitka/Nuitka", "commit": "a" * 40,
                                   "path": "tests/basics/", "license": "Apache-2.0 (whole tree at the pin)"}})
    assert a == {"kind": "external", "source": "https://github.com/Nuitka/Nuitka#tests/basics/",
                 "license": "Apache-2.0", "upstream_commit": "a" * 40}
    a = H.authorship({"upstream": {"repo": "https://github.com/micropython/micropython", "commit": "b" * 40,
                                   "path": "tests/basics/, tests/unicode/", "license": "MIT"}})
    assert a["source"] == "https://github.com/micropython/micropython#tests/basics/,tests/unicode/"
    # SPOT over the COMMITTED manifests (the shipped data through the shipped builder): a note in
    # parentheses never leaks into the source (the autotester's note holds a comma)
    want = {"p2w_golden": ("https://github.com/abilian/p2w#programs/internal/", "MIT"),
            "nuitka_basics": ("https://github.com/Nuitka/Nuitka#tests/basics/", "Apache-2.0"),
            "micropython": ("https://github.com/micropython/micropython#tests/basics/,tests/unicode/", "MIT"),
            "rustpython": ("https://github.com/RustPython/RustPython#extra_tests/snippets/", "MIT"),
            "autotester": ("https://github.com/TranscryptOrg/Transcrypt#transcrypt/development/"
                           "automated_tests/transcrypt/<name>/__init__.py", "Apache-2.0")}
    for corpus, (src, lic) in want.items():
        m = json.loads((CONF / corpus / "MANIFEST.json").read_text(encoding="utf-8"))
        a = H.authorship(m)
        assert (a["source"], a["license"]) == (src, lic), (corpus, a)
        assert a["upstream_commit"] == m["upstream"]["commit"]
    t = ("| Class | Issue | Programs |\n|---|---|---|\n| x | #545 | a, b |\n| y | #10, #9 (and) | b |\n"
         "| z | boundary:refusal | c |\n| w | see #7 in prose | d_decoy, a2 |\n")
    got = H.issues_by_program(t)
    assert got["a"] == ["#545"] and got["b"] == ["#10", "#545", "#9"], got  # code-point order (a set)
    assert "c" not in got and "a" in got and got.get("a2") == ["#7"]
    # every committed corpus: each diverging baseline row has a non-empty #N set (the triage gate)
    for corpus in ("p2w_golden", "nuitka_basics", "micropython", "rustpython", "autotester"):
        iss = H.issues_by_program((CONF / corpus / "TRIAGE.md").read_text(encoding="utf-8"))
        for n, st in _base(corpus).items():
            if any(v in ("diverge", "crash", "exc_msg", "ps_runtime") for v in st.values() if isinstance(v, str)):
                assert iss.get(n), (corpus, n, st)



# ---- V: r1-codex fold (B2 oracle attestation, SF3, SF4) ---------------------------------------
_INTROSPECT = """import os, sys, traceback
print(sorted(sys.modules))
print(sys.path)
print('sitecustomize' in sys.modules, os.environ.get('PYTHONPATH'),
      sorted(k for k in os.environ if 'ATTEST' in k))
print(sorted(map(str, sys.path_importer_cache)))
print(sys._getframemodulename(), sys._getframe().f_back)
traceback.print_stack(file=sys.stdout)
raise ValueError('boom')
"""


def _venv_copy_python(d: Path) -> str:
    """A GENUINELY different CPython interpreter file (same version, so its outputs match), for the
    transient oracle-swap controls: a --copies venv of this interpreter."""
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", "--copies", str(d)], check=True,
                   timeout=180, capture_output=True)
    exe = d / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    assert exe.is_file(), exe
    return str(exe)


def test_v_oracle_attestation_is_transparent_and_binds(tmp_path, monkeypatch):
    """B2: every oracle program process attests its own identity through spawn.run_oracle's
    sitecustomize hook. SPOT: the program sees EXACTLY what it sees without the hook (sys.modules,
    sys.path, PYTHONPATH/env, path_importer_cache, its frame stack, its traceback), with and without
    a caller PYTHONPATH holding the interpreter's OWN sitecustomize (chained). Binding: the
    attestation is the pinned interpreter; another path/version is a mismatch; a scored row without
    an attestation (a spawn that bypassed run_oracle) is a problem; a process that never runs `site`
    attests nothing. Paired controls: a hook mutant that leaves itself in sys.modules makes the
    transparency SPOT go RED; r1-opus SF1: the SPOT includes an EMPTY caller PYTHONPATH, and the
    pre-fix env builder (an empty PYTHONPATH chained as `d + os.pathsep + ""`, which puts the cwd on
    sys.path) makes it go RED; r1-opus nit b: another build tag in sys.version is a mismatch."""
    import harness as H
    import spawn
    import diffnorm
    monkeypatch.setattr(H, "ORACLE", H.ORACLE)  # pin_oracle rebinds these; restored at teardown
    monkeypatch.setattr(diffnorm, "ORACLE", diffnorm.ORACLE)
    prog = tmp_path / "introspect.py"
    prog.write_text(_INTROSPECT, encoding="utf-8")
    own = tmp_path / "own_site"
    own.mkdir()
    (own / "sitecustomize.py").write_text("import sys\nprint('OWN-SITECUSTOMIZE', file=sys.stderr)\n",
                                          encoding="utf-8")
    probe = H.probe_oracle([sys.executable])
    cmd = [probe["executable"], "-X", "utf8", str(prog)]
    try:
        H.pin_oracle(probe)
        att = None
        for pp in (None, "", str(own)):  # unset, EMPTY (r1-opus SF1), non-empty
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            if pp is not None:
                env["PYTHONPATH"] = pp
            plain = spawn.run_capped(cmd, env=env, timeout=60, oracle=True)
            attested = spawn.run_oracle(cmd, env=env, timeout=60)
            att = spawn.take_attestation()
            assert plain == attested, f"the hook is visible to the program (PYTHONPATH={pp}):\n{plain}\n{attested}"
            assert plain[0] != 0 and "ValueError: boom" in plain[2]
            assert ("OWN-SITECUSTOMIZE" in plain[2]) == bool(pp), plain[2][-500:]
            assert H.attestation_mismatch(att) is None, att
        assert H.attestation_problems({"p": {"js": {"status": "match"}, "_oracle_attest": att}}) == []
        assert "executable" in H.attestation_mismatch((att[0], att[1], str(tmp_path / "python"), att[3]))
        assert "version_info" in H.attestation_mismatch((att[0], (3, 14, 99, "final", 0), att[2], att[3]))
        # r1-opus nit b: the same path + version, another BUILD (a different 3.14.7 swapped in place)
        other = att[3].replace(f"({probe['build']},", "(tags/v0.0.0-other-build:0000000,", 1)
        assert other != att[3], (probe["build"], att[3])
        assert "build" in (H.attestation_mismatch((att[0], att[1], att[2], other)) or ""), other
        assert "attested nothing" in H.attestation_mismatch(None)
        probs = H.attestation_problems({"p": {"js": {"status": "match"}}, "q": {"js": {"status": "oracle_error"}}})
        assert len(probs) == 1 and probs[0].startswith("p: scored against"), probs
        spawn.run_oracle([probe["executable"], "-S", "-c", "pass"], timeout=60)  # never runs site
        assert spawn.take_attestation() is None
        assert any("attested nothing" in x for x in H.attestation_problems({})), H.attestation_problems({})
        # r1-opus SF1 paired control: the pre-fix env builder chains an EMPTY PYTHONPATH -> the cwd
        # lands on sys.path -> the SPOT above goes RED for pp == ""
        with monkeypatch.context() as m:
            m.setattr(spawn, "_oracle_env", _prefix_oracle_env)
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            env["PYTHONPATH"] = ""
            assert spawn.run_capped(cmd, env=env, timeout=60, oracle=True) != \
                spawn.run_oracle(cmd, env=env, timeout=60), "SF1 mutant stayed green"
        # paired control: a hook that does not remove itself is visible -> the SPOT above goes RED
        H.cleanup_private_dirs()
        monkeypatch.setattr(spawn, "_HOOK", spawn._HOOK.rsplit('del sys.modules["sitecustomize"]', 1)[0])
        H.pin_oracle(probe)
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        assert spawn.run_capped(cmd, env=env, timeout=60, oracle=True) != \
            spawn.run_oracle(cmd, env=env, timeout=60), "mutant stayed green"
    finally:
        H.cleanup_private_dirs()
        H.ORACLE_PINNED = None


def _prefix_oracle_env(e: dict, d: str, out: str) -> dict:
    """META-MUTANT (r1-opus SF1): the pre-fix spawn.run_oracle env builder, keyed on `in` -- an
    EMPTY caller PYTHONPATH is chained as `d + os.pathsep + ""`."""
    import spawn
    e.pop(spawn.ATTEST_PP_ENV, None)
    if "PYTHONPATH" in e:
        e[spawn.ATTEST_PP_ENV] = e["PYTHONPATH"]
        e["PYTHONPATH"] = d + os.pathsep + e["PYTHONPATH"]
    else:
        e["PYTHONPATH"] = d
    e[spawn.ATTEST_FILE_ENV] = out
    return e


_IMPORT_PROBE = """import importlib, sys
try:
    importlib.import_module(sys.argv[1])
    print("IMPORTED", sys.argv[1])
except ImportError as exc:
    print("ImportError", exc.name)
print("__PS_PASS__")
"""


def test_v_empty_pythonpath_import_probe_is_transparent(tmp_path, monkeypatch):
    """r1-opus SF1, the autotester arm: a testlet probes an import whose name exists at the REPO ROOT
    (a directory there, so a namespace import succeeds iff the root is on sys.path), run through the
    autotester's own oracle spawner (diffnorm.run -> spawn.run_oracle, no cwd: the harness's cwd, the
    repo root) and plainly (spawn.run_capped, no hook), under an unset, an EMPTY and a non-empty
    PYTHONPATH. The reference output must be identical with and without the hook in all three.
    Discriminating: plain CPython cannot import the name. Paired control: the pre-fix env builder
    turns the empty case into `d;` -> the cwd (repo root) on sys.path -> the hooked testlet IMPORTS
    it -> RED."""
    import harness as H
    import spawn
    import diffnorm
    monkeypatch.setattr(H, "ORACLE", H.ORACLE)
    monkeypatch.setattr(diffnorm, "ORACLE", diffnorm.ORACLE)
    monkeypatch.chdir(REPO)
    prog = tmp_path / "import_probe.py"
    prog.write_text(_IMPORT_PROBE, encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    probe = H.probe_oracle([sys.executable])
    exe = probe["executable"]
    try:
        H.pin_oracle(probe)
        monkeypatch.delenv("PYTHONPATH", raising=False)
        name = next((n for n in ("tests", "scripts", "tools", "docs", "examples") if (REPO / n).is_dir()
                     and "ImportError" in spawn.run_capped([exe, *H.ORACLE_FLAGS, str(prog), n],
                                                           timeout=60, oracle=True)[1]), None)
        assert name, "no repo-root directory name is un-importable by plain CPython: the control is vacuous"

        def pair(pp):
            if pp is None:
                monkeypatch.delenv("PYTHONPATH", raising=False)
            else:
                monkeypatch.setenv("PYTHONPATH", pp)
            cmd = [exe, *H.ORACLE_FLAGS, str(prog), name]
            plain = spawn.run_capped(cmd, timeout=60, oracle=True)
            hooked = diffnorm.run(cmd, timeout=60)
            assert H.attestation_mismatch(spawn.take_attestation()) is None
            return plain, hooked
        for pp in (None, "", str(elsewhere)):
            plain, hooked = pair(pp)
            assert plain[0] == 0 and f"ImportError {name}" in plain[1], (pp, plain)
            assert plain == hooked, f"the hook changed the reference output (PYTHONPATH={pp!r}): {plain} {hooked}"
        with monkeypatch.context() as m:  # META-MUTANT: the pre-fix env builder
            m.setattr(spawn, "_oracle_env", _prefix_oracle_env)
            plain, hooked = pair("")
            assert plain != hooked and f"IMPORTED {name}" in hooked[1], ("SF1 mutant stayed green", plain, hooked)
    finally:
        monkeypatch.delenv("PYTHONPATH", raising=False)
        H.cleanup_private_dirs()
        H.ORACLE_PINNED = None


_GATE_SWAP_DRIVER = r"""
import sys
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[1] + "/autotester")
import harness, spawn
stub, n = sys.argv[2], [0]
real = spawn.run_capped
def patched(cmd, *a, **k):
    if k.get("oracle") and harness.ORACLE_PROBE not in cmd:
        n[0] += 1
        if n[0] == 2:  # the pinned pathname runs ANOTHER interpreter for one program, then is back
            cmd = [stub, *cmd[1:]]
    return real(cmd, *a, **k)
spawn.run_capped = patched
sys.exit(harness.main(sys.argv[3:]))
"""


def test_v_gate_mode_transient_oracle_swap_is_exit_3(tmp_path):
    """B2, gate mode, live: one oracle program process runs a different interpreter (a --copies
    venv of the same CPython, so its OUTPUT matches) while both probes see the pinned one -> the
    attestation catches it: exit 3 with an `ORACLE ERROR: attestation` line. Paired clean case:
    test_a_clean_ratchet_green[_selftest] (exit 0)."""
    gate_node()
    stub = _venv_copy_python(tmp_path / "venv")
    env = os.environ | {"PYTHS_BIN": _pyths(), "PYTHONIOENCODING": "utf-8"}
    env.setdefault("PYTHS_ORACLE_PYTHON", ORACLE_PY)
    r = subprocess.run([sys.executable, "-c", _GATE_SWAP_DRIVER, str(CONF), stub, "_selftest"], cwd=str(REPO),
                       env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=_budget("_selftest"))
    assert r.returncode == 3, f"a foreign oracle process must be exit 3:\n{r.stdout[-2500:]}\n{r.stderr[-800:]}"
    assert "ORACLE ERROR: attestation: oracle process" in r.stdout and "executable" in r.stdout, r.stdout[-2500:]


_CAPTURE_SWAP_DRIVER = r"""
import os, shutil, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[1] + "/autotester")
import harness, spawn
stub, mode, scratch, n = sys.argv[2], sys.argv[3], sys.argv[4], [0]
real_corpus = harness.Corpus
class Corpus(real_corpus):  # --capture writes a SCRATCH copy of the baseline, never the committed one
    def __init__(self, name):
        super().__init__(name)
        shutil.copyfile(self.baseline_path, scratch)
        self.baseline_path = Path(scratch)
harness.Corpus = Corpus
if mode == "mutant":  # META-MUTANT: --capture without the attestation refusal
    harness.attestation_problems = lambda rows: []
real = spawn.run_capped
def patched(cmd, *a, **k):
    if mode != "clean" and k.get("oracle") and harness.ORACLE_PROBE not in cmd:
        n[0] += 1
        if n[0] == 2:  # the pinned pathname runs ANOTHER interpreter for one program, then is back
            cmd = [stub, *cmd[1:]]
    return real(cmd, *a, **k)
spawn.run_capped = patched
sys.exit(harness.main(sys.argv[5:]))
"""


def test_v_capture_refuses_a_swapped_oracle(tmp_path):
    """r1-opus SF2, the store side of B2: `--capture` of `_selftest` while one oracle program process
    runs another interpreter (a --copies venv of the same CPython: its OUTPUT matches, so every
    other --capture check passes) must refuse `--capture refuses an unattested oracle` and write
    nothing. The capture is redirected to a scratch copy of baseline.json (the committed file is
    asserted byte-unchanged in every arm). Paired clean case: the same capture without the swap
    writes. Meta-mutant: --capture without the refusal writes the swapped run -> RED."""
    gate_node()
    stub = _venv_copy_python(tmp_path / "venv")
    env = os.environ | {"PYTHS_BIN": _pyths(), "PYTHONIOENCODING": "utf-8"}
    env.setdefault("PYTHS_ORACLE_PYTHON", ORACLE_PY)
    committed = (CONF / "_selftest" / "baseline.json").read_bytes()

    def capture(mode):
        scratch = tmp_path / f"baseline_{mode}.json"
        r = subprocess.run([sys.executable, "-c", _CAPTURE_SWAP_DRIVER, str(CONF), stub, mode, str(scratch),
                            "_selftest", "--capture"], cwd=str(REPO), env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=_budget("_selftest"))
        assert (CONF / "_selftest" / "baseline.json").read_bytes() == committed, "the committed baseline changed"
        return r, scratch.read_bytes() != committed
    r, _ = capture("clean")
    assert r.returncode == 0 and "baseline captured ->" in r.stdout, \
        ("paired clean capture", r.returncode, r.stdout[-1500:], r.stderr[-800:])
    r, wrote = capture("fixed")
    assert r.returncode != 0 and "--capture refuses an unattested oracle" in r.stderr, \
        (r.returncode, r.stdout[-1500:], r.stderr[-1500:])
    assert "executable" in r.stderr and "baseline captured" not in r.stdout and not wrote, r.stderr[-1500:]
    r, _ = capture("mutant")
    assert r.returncode == 0 and "baseline captured ->" in r.stdout, \
        ("meta-mutant stayed green: the swapped run was not captured", r.returncode, r.stdout[-1500:], r.stderr[-800:])


def test_v_oracle_env_is_recorded_per_state():
    """r1-opus SF1: every emitted summary records the oracle environment the attestation does not
    cover (detail.oracle_env): the caller's PYTHONPATH state -- unset / empty / set, three DISTINCT
    values, so two emissions under different states can never be equal records -- the NAMES of the
    other inherited PYTHON* variables (the harness-fixed ones excluded), and the interpreter flags
    + fixed variables from the ONE constant both scorers spawn with."""
    import harness as H
    base = {"PATH": "x", "PYTHONHASHSEED": "7", "PYTHONWARNINGS": "error", "PYTHONDEVMODE": "1"}
    states = [H.oracle_env(base)["pythonpath"], H.oracle_env({**base, "PYTHONPATH": ""})["pythonpath"],
              H.oracle_env({**base, "PYTHONPATH": "C:/elsewhere"})["pythonpath"]]
    assert states == ["unset", "empty", "set"], states
    e = H.oracle_env({**base, "PYTHONPATH": "C:/elsewhere"})
    assert e["inherited_python_vars"] == ["PYTHONDEVMODE", "PYTHONWARNINGS"], e
    assert "C:/elsewhere" not in json.dumps(e), "a local path must not be recorded"
    assert e["flags"] == " ".join(H.ORACLE_FLAGS) == "-X utf8", e
    assert e["fixed_env"] == "PYTHONHASHSEED=0 PYTHONIOENCODING=utf-8 PYTHONUTF8=1", e


def test_v_oracle_spawn_drops_the_buffering_switch():
    """An inherited PYTHONUNBUFFERED changes what CPython's `sys.stdout.buffer` IS (a raw FileIO), so it is
    removed from every oracle program spawn, and the record does not list it as inherited. Paired control: the
    caller's other variables pass through, and the fixed ones win over the caller's."""
    import harness as H
    caller = {"PATH": "x", "PYTHONUNBUFFERED": "1", "PYTHONWARNINGS": "error", "PYTHONHASHSEED": "7"}
    env = H.oracle_spawn_env(caller)
    assert "PYTHONUNBUFFERED" not in env, env
    assert env["PATH"] == "x" and env["PYTHONWARNINGS"] == "error" and env["PYTHONHASHSEED"] == "0", env
    assert H.oracle_env(caller)["inherited_python_vars"] == ["PYTHONWARNINGS"]


def test_v_sys_stdio_buffer_is_the_same_row_with_and_without_the_switch():
    """`basics/sys_stdio_buffer` scores against its committed baseline row whether the caller's shell sets
    PYTHONUNBUFFERED or not (before the drop: `match -> diverge` where it was set)."""
    for extra in ({"PYTHONUNBUFFERED": "1"}, {"PYTHONUNBUFFERED": ""}):
        r = _run("micropython", "--only", "basics/sys_stdio_buffer", env_extra=extra)
        assert r.returncode == 0 and "RATCHET: OK" in r.stdout, (extra, r.stdout[-1500:])


def test_v_private_subject_refuses_a_copy_that_differs(tmp_path, monkeypatch):
    """r1-opus nit a: private_subject re-reads the copy against the build output; a copy whose bytes
    differ (the shared target rewritten mid-copy, simulated by a copyfile that writes other bytes)
    is refused with `changed while it was copied`. Paired clean case: an honest copy is returned,
    byte-identical, in a fresh private directory."""
    import harness as H
    built = tmp_path / H._EXE
    built.write_bytes(b"MZ-not-really-pyths" * 64)
    try:
        dst, why = H.private_subject(built)
        assert why == "" and dst is not None and dst.read_bytes() == built.read_bytes() and dst != built
        real_copy = shutil.copyfile

        def torn(src, d, *a, **k):
            r = real_copy(src, d, *a, **k)
            with open(d, "ab") as f:
                f.write(b"\0torn")
            return r
        monkeypatch.setattr(shutil, "copyfile", torn)
        dst, why = H.private_subject(built)
        assert dst is None and "changed while it was copied" in why, (dst, why)
    finally:
        H.cleanup_private_dirs()


def test_v_malformed_harness_jobs_is_a_usage_error(monkeypatch):
    """r1-opus nit f: HARNESS_JOBS is not a forbidden override, but a non-integer value is a usage
    error (exit 64 per the exit table) before any build or program, in gate AND emit mode -- never a
    ValueError crash (exit 1) at pool time. Paired: a valid value passes the check (the harness gets
    as far as the corpus header)."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHS_BIN", "PYTHS_RUNTIME", "HARNESS_TIMEOUT")}
    env.update(HARNESS_JOBS="four", PYTHONIOENCODING="utf-8")
    for extra in ((), ("--emit-evidence",)):
        r = subprocess.run([sys.executable, str(HARNESS), "_selftest", *extra], cwd=str(REPO), env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        assert r.returncode == 64 and "HARNESS_JOBS='four' is not an integer" in r.stderr, \
            (extra, r.returncode, r.stdout[-800:], r.stderr[-800:])
        assert "Traceback" not in r.stderr and "corpus :" not in r.stdout and "cargo" not in r.stdout, extra
    import spawn
    monkeypatch.setenv("HARNESS_JOBS", "four")
    with pytest.raises(ValueError, match="HARNESS_JOBS='four' is not an integer"):
        spawn.jobs()
    monkeypatch.setenv("HARNESS_JOBS", "3")
    assert spawn.jobs() == 3 and spawn.jobs(2) == 2


def test_v_autotester_oracle_flake_is_exit_3_not_boundary_moved(tmp_path):
    """SF3: an oracle_error row is unscored, so the autotester's boundary check skips it (compare()
    already reports ORACLE ERROR). SPOT over the committed baseline: every row as pinned except a
    this-gate boundary row whose oracle failed -> exit 3; paired: the same row MOVED (scored) -> 2;
    meta-mutant: the pre-fix extra_checks (no skip) turns the flake into 2. Live discriminator:
    every autotester oracle spawn failing -> exit 3 (pre-fix: 2, the boundary rows 'moved')."""
    import harness as H
    c = H.Corpus("autotester")
    sc = c.scorer
    baseline = json.loads(c.baseline_path.read_text(encoding="utf-8"))
    rows = {n: {"run": {"status": st["run"], "matched": st["matched"], "total": st["total"]}}
            for n, st in baseline["programs"].items()}
    b = next(x for x in baseline["boundaries"] if x.get("runner") == "this-gate")["name"]

    def exit_of(rs, extra):
        probs = [p for n, r in sorted(rs.items()) for p in sc.compare(n, baseline["programs"][n], r)]
        return H.ratchet_exit(probs + extra(baseline, rs))
    assert exit_of(rows, sc.extra_checks) == 0
    flake = {**rows, b: {"run": {"status": "oracle_error", "matched": 0, "total": 0, "detail": "TIMEOUT"}}}
    assert exit_of(flake, sc.extra_checks) == 3
    moved = {**rows, b: {"run": {"status": "diverge", "matched": 0, "total": 1}}}
    assert exit_of(moved, sc.extra_checks) == 2

    def prefix_extra_checks(baseline, rows):  # the pre-fix body (no oracle_error skip)
        return [f"BOUNDARY moved: {x['name']}" for x in baseline.get("boundaries", [])
                if x.get("runner") == "this-gate" and rows.get(x["name"], {}).get("run") and
                (rows[x["name"]]["run"]["status"], rows[x["name"]]["run"]["matched"],
                 rows[x["name"]]["run"]["total"]) != (x["verdict"], x["matched"], x["total"])]
    assert exit_of(flake, prefix_extra_checks) == 2, "meta-mutant stayed green"
    stub = tmp_path / "stub.py"
    ident = {"build": "stub", "executable": (tmp_path / "gone" / "python").as_posix(),
             "implementation": "cpython", "version_info": [3, 14, 7, "final", 0]}
    stub.write_text("import sys\nif '-c' in sys.argv[1:]:\n    print(%r)\n    sys.exit(0)\nsys.exit(1)\n"
                    % json.dumps(ident, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    import shlex
    r = _run("autotester", env_extra={"PYTHS_ORACLE_PYTHON": shlex.join([Path(sys.executable).as_posix(),
                                                                          stub.as_posix()])})
    assert r.returncode == 3, f"an autotester oracle flake must be exit 3:\n{r.stdout[-2000:]}\n{r.stderr[-500:]}"
    assert "BOUNDARY moved" not in r.stdout, r.stdout[-2000:]


def test_v_invalid_timeout_override_is_refusal_4_not_a_crash():
    """SF4: the forbidden overrides are checked BEFORE the corpus config is parsed, so a malformed
    HARNESS_TIMEOUT in emit mode is refusal 4 (pre-fix: ValueError, exit 1). No program runs and no
    tree/build is needed. Paired: without --emit-evidence the same value is not an emit refusal."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHS_BIN", "PYTHS_RUNTIME", "HARNESS_TIMEOUT")}
    env.update(HARNESS_TIMEOUT="not-a-number", PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, str(HARNESS), "p2w_golden", "--emit-evidence"], cwd=str(REPO), env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert r.returncode == 4 and "EMIT REFUSED: HARNESS_TIMEOUT is set" in r.stdout, \
        (r.returncode, r.stdout, r.stderr[-800:])
    assert "ValueError" not in r.stderr and "corpus :" not in r.stdout
    r = subprocess.run([sys.executable, str(HARNESS), "p2w_golden"], cwd=str(REPO), env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert r.returncode != 4 and "EMIT REFUSED" not in r.stdout, (r.returncode, r.stdout[-500:])


# ---- W: the documented-deviation outcome (A.11 K2) — ONLY the registered (program, line) pairs --
def test_w_deviation_match_spots():
    import harness as H
    reg = [{"line": 2, "cpython": "True", "subject": "False", "deviation": "D8"}]
    assert H.deviation_match(reg, "a\nTrue\nc\n", "a\nFalse\nc\n") == "D8"
    # paired controls: each other difference stays a diverge (None)
    assert H.deviation_match(reg, "a\nTrue\nc\n", "a\nFalse\nX\n") is None    # a 2nd differing line
    assert H.deviation_match(reg, "True\nb\nc\n", "False\nb\nc\n") is None    # the line moved
    assert H.deviation_match(reg, "a\nTrue\nc\n", "a\nNone\nc\n") is None     # another subject text
    assert H.deviation_match(reg, "a\nYes\nc\n", "a\nFalse\nc\n") is None     # another CPython text
    assert H.deviation_match(reg, "a\nTrue\nc\n", "a\nFalse\nc\nd\n") is None  # an extra line
    assert H.deviation_match(None, "a\n", "b\n") is None                      # unregistered program
    assert H.deviation_match(reg, "a\n", "a\n") is None                       # no difference

    class _C:
        cfg = {"oracle_exceptions": "error", "paths": {"js": "js"}}
        timeout = 5
    sc = H.StdoutScorer.__new__(H.StdoutScorer)
    sc.c, sc.paths, sc.score_exc, sc.assert_div, sc.skip_probe = _C, {"js": "js"}, False, False, False
    sc.deviations = {"p": reg}
    run = {"phase": "run", "rc": 0, "stdout": "a\nFalse\nc\n", "log": "", "admitted": [], "stderr": ""}
    assert sc.score("js", "a\nTrue\nc\n", None, "", run, "p")["status"] == "deviation"
    assert sc.score("js", "a\nTrue\nc\n", None, "", run, "q")["status"] == "diverge"  # not registered
    assert sc.score("js", "a\nTrue\nc\n", None, "", {**run, "stdout": "a\nFalse\nd\n"}, "p")["status"] == "diverge"
    assert sc.score("js", "a\nTrue\nc\nz\n", None, "", {**run, "rc": 3, "exc": ["TypeError: x"]},
                    "p")["status"] in ("crash", "diverge")  # a throw is never a deviation


def test_w_deviation_registry_is_gated():
    import harness as H
    assert "D8" in H.documented_deviations(), "docs/known-limitations.md must define ### D8"
    sc = H.StdoutScorer.__new__(H.StdoutScorer)
    sc.paths = {"js": "js"}
    sc.deviations = {"basics/sys1": [{"line": 6, "cpython": "True", "subject": "False", "deviation": "D99"}]}
    probs = sc.extra_checks({"programs": {"basics/sys1": {}}}, {"basics/sys1": {"js": {"status": "deviation"}}})
    assert any("cites 'D99'" in p for p in probs), probs
    sc.deviations = {"basics/sys1": [{"line": 6, "cpython": "True", "subject": "False", "deviation": "D8"}]}
    assert sc.extra_checks({"programs": {}}, {"basics/sys1": {"js": {"status": "deviation"}}}) == []
    probs = sc.extra_checks({"programs": {}}, {"basics/sys1": {"js": {"status": "match"}}})
    assert any("STALE deviation registry entry" in p for p in probs), probs
    probs = sc.extra_checks({"programs": {}}, {})
    assert any("not a program of this corpus" in p for p in probs), probs


def test_w_sys1_is_a_documented_deviation_and_a_second_difference_diverges():
    r = _run("micropython", "--only", "basics/sys1")
    assert r.returncode == 0 and "RATCHET: OK" in r.stdout, r.stdout[-2500:]
    assert "[deviation deviation] basics/sys1" in r.stdout, r.stdout[-1500:]
    # paired control: one MORE differing line in the same program is a diverge, not a deviation
    _red(_run("micropython", "--only", "basics/sys1", "--mutant", "perturb:basics/sys1"),
         "NEW DIVERGE (bug): basics/sys1 [js] deviation -> diverge")


# ---- #561: the subject-spawn log identifies a spawn by WHAT it executes, not by its name ----------------
def _fresh_spawn_log(monkeypatch):
    import spawn
    monkeypatch.setattr(spawn, "_spawn_ids", {})
    return spawn


def _exe_copy(src: Path, dst: Path) -> Path:
    shutil.copyfile(src, dst)
    os.chmod(dst, 0o755)
    return dst


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell-script subject; the emit control "
                    "(test_emit_evidence.py #561) drives the real compiler on every host")
def test_561_subject_log_is_by_identity_not_name(monkeypatch, tmp_path):
    """SPOT: one subject's bytes spawned as `pyths`, as `pyths-deadbeef` (cargo's deps/pyths-<hash> shape) and as
    `node` (an allow-listed tool name) are ONE subject identity reached by three paths, and every one of them
    is in the subject log -- the pre-fix by-name log saw only the first. The genuine tool (the file `node`
    resolves to on PATH) stays a tool, and an oracle spawn is never a subject unless it carries subject bytes.
    g1r2 (Codex r1 B2): a tool is a tool by IDENTITY, not name -- a STALE compiler (other bytes) named `node`
    that is not the PATH's node is a subject spawn, a stray the guard refuses, never a tool.
    Paired controls: with the by-name classifier restored (the pre-fix log), the renamed and the tool-named
    copies drop out of the log, so the identity check is what catches them; with the r1 by-name TOOL
    classifier restored, the stale `node` is a tool and nothing (no byte pull-in: other bytes) logs it."""
    spawn = _fresh_spawn_log(monkeypatch)
    body = tmp_path / "subject.sh"
    body.write_text("#!/bin/sh\necho subject\n", encoding="utf-8")
    a = _exe_copy(body, tmp_path / "pyths")
    (tmp_path / "deps").mkdir()
    b = _exe_copy(body, tmp_path / "deps" / "pyths-deadbeef")
    (tmp_path / "tool").mkdir()
    c = _exe_copy(body, tmp_path / "tool" / "node")
    real_tool = tmp_path / "realtool"
    real_tool.mkdir()
    d = real_tool / "node"
    d.write_text("#!/bin/sh\necho tool\n", encoding="utf-8")
    os.chmod(d, 0o755)
    monkeypatch.setenv("PATH", f"{real_tool}{os.pathsep}{os.environ.get('PATH', '')}")  # d IS `node` on PATH
    (tmp_path / "stale").mkdir()
    e = tmp_path / "stale" / "node"  # a stale compiler: subject-like behaviour, other bytes, a tool's name
    e.write_text("#!/bin/sh\necho subject\n# stale build\n", encoding="utf-8")
    os.chmod(e, 0o755)
    for exe in (a, b, c, d, e):
        rc, out, _ = spawn.run_capped([str(exe)], timeout=30)
        assert rc == 0 and out.strip() in ("subject", "tool"), (exe, rc, out)
    rc, _, _ = spawn.run_capped([sys.executable, "-c", "pass"], timeout=30, oracle=True)
    assert rc == 0
    bound = spawn.exe_identity(a)
    assert bound[1] == spawn.exe_identity(b)[1] == spawn.exe_identity(c)[1] != spawn.exe_identity(d)[1]
    seen = spawn.subject_identities(bound)
    paths = {p for p, _ in seen}
    norm = lambda p: os.path.normcase(os.path.realpath(p))  # noqa: E731
    assert paths == {norm(a), norm(b), norm(c), norm(e)}, seen
    assert {h for _, h in seen} == {bound[1], spawn.exe_identity(e)[1]}, seen
    assert norm(d) not in paths and norm(sys.executable) not in paths, seen
    stray = [x for x in seen if x != bound]
    assert len(stray) == 3, stray  # harness.emit's guard: anything but the bound identity refuses

    # g1r2 paired control: the r1 by-name TOOL classifier -- the stale `node` (other bytes) escapes the log
    spawn = _fresh_spawn_log(monkeypatch)
    monkeypatch.setattr(spawn, "_role", lambda ident, oracle, path=None: "oracle" if oracle else (
        "tool" if os.path.splitext(os.path.basename(ident[0]))[0].lower() in spawn._TOOL_STEMS else "subject"))
    for exe in (a, d, e):
        spawn.run_capped([str(exe)], timeout=30)
    assert {p for p, _ in spawn.subject_identities(bound)} == {norm(a)}  # e unseen: the guard could not refuse it

    # paired control: the pre-fix by-name classifier, no byte pull-in
    spawn = _fresh_spawn_log(monkeypatch)
    monkeypatch.setattr(spawn, "_role", lambda ident, oracle, path=None: "oracle" if oracle else (
        "subject" if os.path.basename(ident[0]) in ("pyths", "pyths.exe") else "tool"))
    for exe in (a, b, c):
        spawn.run_capped([str(exe)], timeout=30)
    pre = {p for (p, _h), roles in spawn._spawn_ids.items() if "subject" in roles}
    assert pre == {norm(a)}, pre  # by name, b and c never enter the subject log: the guard could not see them
    # (the byte pull-in alone still catches them: the two defences are independent)
    assert {p for p, _ in spawn.subject_identities(bound)} == {norm(a), norm(b), norm(c)}


def test_561_exe_identity_follows_the_bytes(tmp_path):
    """SPOT: the identity is the resolved file's (normcase realpath, sha256); a symlink resolves to its target,
    and rewriting the bytes at the same path is a NEW identity (the cache keys on size/mtime/inode)."""
    import spawn
    f = tmp_path / "bin1"
    f.write_bytes(b"one")
    i1 = spawn.exe_identity(f)
    assert i1 == (os.path.normcase(os.path.realpath(f)), hashlib.sha256(b"one").hexdigest())
    if sys.platform != "win32":
        ln = tmp_path / "link"
        ln.symlink_to(f)
        assert spawn.exe_identity(ln) == i1
    f.write_bytes(b"two!")
    assert spawn.exe_identity(f) == (i1[0], hashlib.sha256(b"two!").hexdigest())
    assert spawn.exe_identity(tmp_path / "no-such-exe") is None
