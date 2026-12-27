"""#613: every program the differential (tests/differential/run.mjs) spawns runs under ONE per-program bound.

A `_skip` row is re-verified every run (g1r2): its oracle side runs, and when CPython completes, the target side runs
for the conversion advice. Before #613 none of those spawns had a timeout, so a skip kept for non-termination
(`while True: pass`) hung the release gate. Now runPython / runPythscribe pass `BOUNDED` (PROGRAM_TIMEOUT_MS, SIGKILL)
and a timed-out child is a thrown `<who> timed out after <N> ms` error, scored like any failure of that side.

The cases are GENERATED: (row kind: normal / _skip / _xfail) x (the side that never terminates: none / the oracle /
`pyths compile` / node), each cell's expected verdict derived from run.mjs's scoring rule for that kind (the table in
`_expect`). The hanging target sides use a FAKE compiler: PYTHS_BIN is this interpreter and the row's cwd holds a
script named `compile`, so `PYTHS_BIN compile <x.ps>` runs it (portable: no shebang, no .cmd). Its MODE decides
whether it sleeps (compile hangs), emits a JS loop (node hangs), or emits `console.log(<the CPython repr>)` (the
target terminates and matches).

Paired controls: run.mjs MUTANTS of the #613 lines (the bound dropped from each of the three spawns, the timeout
check made a no-op, the default bound removed). Under each, at least one generated cell changes verdict -- a dropped
bound HANGS (the harness is killed by this test's own outer deadline, the "unbounded recheck hangs" control), a no-op
check loses the `timed out after` attribution.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import REPO, gate, gate_node

DIFF = REPO / "tests" / "differential"
sys.path.insert(0, str(REPO / "tests" / "conformance"))
import spawn  # noqa: E402  (THE oracle-command splitter)

BOUND_MS = 2500          # the per-program bound the cells run under (PYTHS_DIFF_PROGRAM_TIMEOUT_MS)
OUTER_S = 30             # this test's own deadline on one run.mjs invocation: past it the harness HUNG
ARM = "timeout_arm.json"

FAKE_COMPILER = r'''
import os, sys, time
ps = sys.argv[1]
mode = os.environ["GT2_FAKE_MODE"] if os.path.basename(ps).startswith("t613_") else "match"   # only the arm row hangs
if mode == "compile-hang":
    time.sleep(600)
if mode == "compile-fails":
    sys.exit(3)
last = open(ps, encoding="utf-8").read().strip().splitlines()[-1]          # print(repr(<expr>))
expr = last[len("print(repr("):-2]
with open(ps[:-3] + ".js", "w", encoding="utf-8") as f:
    f.write("while (true) {}\n" if mode == "node-hang" else 'throw new Error("gt2 node fails");\n' if mode == "node-fails"
            else "console.log(" + repr(repr(eval(expr))) + ");\n")
'''


def _oracle_ok() -> bool:
    try:
        return subprocess.run([*spawn.oracle_argv(), "-c", "print(1)"], capture_output=True).returncode == 0
    except OSError:
        return False


def _need_oracle() -> None:
    gate(_oracle_ok(), f"the CPython oracle ({' '.join(spawn.oracle_argv())}) is not runnable")


# ------------------------------------------------------------------------------------------ the generated space
KINDS = ("normal", "_skip", "_xfail")
# the side that never terminates (#613), and -- the coverage axis (COVERAGE_GT2.md) -- the side that FAILS without
# hanging, so every non-zero-exit branch of the three spawns is reached by a generated cell too
SIDES = ("none", "oracle", "compile", "node", "oracle-raises", "compile-fails", "node-fails", "oracle-ignores-term")
HANGS = ("oracle", "compile", "node")


def _row(kind: str, side: str) -> dict:
    rid = f"t613_{kind.strip('_')}_{side}"
    row = {"id": rid, "expr": "1 + 1", "_setup": "gt2_k = 1"}   # a setup on the target side too (runPythscribe's arm)
    if side == "oracle":
        row["_setup"] = "while True:\n    pass"       # CPython never terminates (the #613 witness)
    if side == "oracle-raises":
        row["_setup"] = "raise ValueError('gt2')"
    if side == "oracle-ignores-term":   # a child that ignores SIGTERM: only the SIGKILL bound stops it
        row["_setup"] = "import signal\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nwhile True:\n    pass"
    if kind != "normal":
        row[kind] = f"#613 control: {kind} row whose {side} side never terminates"
    return row


def _expect(kind: str, side: str) -> tuple[int, list[str]]:
    """run.mjs's scoring rule, per (kind, side): the exit code and the lines that must be printed."""
    to = {"oracle": "python timed out after", "oracle-ignores-term": "python timed out after", "compile": "pyths compile timed out after",
          "node": "node timed out after", "oracle-raises": "python failed", "compile-fails": "pyths compile failed",
          "node-fails": "node failed"}.get(side)
    rid = f"t613_{kind.strip('_')}_{side}"
    if kind == "normal":
        if side == "none":
            return 0, ["[diff] corpus: 2 pass / 2 total"]
        who = "python" if side.startswith("oracle") else "pythscribe"
        return 1, [f"  - {rid}: {who}: {to}", "[diff] corpus: 1 pass / 2 total"]
    if kind == "_skip":
        if side.startswith("oracle"):   # still cannot run: the skip stays valid, GREEN
            return 0, ["[diff] skip: 1 of 1 skips re-verified unrunnable",
                       f"skip (documented): {rid}: #613 control: _skip row whose {side} side never terminates "
                       f"(re-verified: CPython cannot run it: {to}"]
        if side == "none":     # CPython runs it and the target matches: SKIP-RUNNABLE, normal-row advice
            return 1, [f"  - {rid}: SKIP-RUNNABLE", "pythscribe MATCHES it: make it a normal row"]
        return 1, [f"  - {rid}: SKIP-RUNNABLE", f"pythscribe fails ({to}", "make it an _xfail row"]
    # _xfail
    if side.startswith("oracle"):
        return 1, [f"  - {rid}: xfail row: python: {to}", "1 oracle failure(s) (RED)"]
    if side == "none":
        return 1, [f"  - {rid}: XPASS"]
    return 0, ["[diff] xfail: 1 of 1 pinned divergences still diverge",
               f"xfail (pinned RED, still diverging): {rid}: pythscribe failed"]


CELLS = [(k, s) for k in KINDS for s in SIDES]


def _tree(tmp: Path, row: dict) -> Path:
    d = tmp / "tests" / "differential"
    (d / "corpus.d").mkdir(parents=True, exist_ok=True)
    for p in DIFF.glob("*.mjs"):
        shutil.copy2(p, d / p.name)
    (tmp / "runtime" / "src").mkdir(parents=True, exist_ok=True)     # the fake JS imports nothing
    (tmp / "runtime" / "asyncio.js").write_text("", encoding="utf-8")
    (tmp / "runtime" / "src" / "index.js").write_text("", encoding="utf-8")
    # run.mjs ends with the `decimal` port's own gate (tests/differential/decimal/gate.mjs, its own paired control:
    # 79 mutants); it is not one of the #613 lines and would load the real runtime, so this tree holds a stub of it
    (d / "decimal").mkdir(exist_ok=True)
    (d / "decimal" / "gate.mjs").write_text('export async function runDecimalGate() { return { ok: true, lines: ["[decimal] '
                                            '#613 control tree: stub"] }; }\n', encoding="utf-8")
    (d / "cpython_corpus.json").write_text(json.dumps([{"id": "main_trivial_613", "expr": "2 * 3"}]), encoding="utf-8")
    (d / "corpus.d" / ARM).write_text(json.dumps([row]), encoding="utf-8")
    pin = {"rows": 1, "skips": [row["id"]] if "_skip" in row else [], "xfails": [row["id"]] if "_xfail" in row else []}
    (d / "corpus.d" / "MANIFEST.json").write_text(json.dumps({"main": {"rows": 1, "skips": [], "xfails": []},  # #518
                                                           "corpora": {ARM: pin}}), encoding="utf-8")
    (tmp / "compile").write_text(FAKE_COMPILER, encoding="utf-8")
    return d / "run.mjs"


def _run(run_mjs: Path, side: str) -> subprocess.CompletedProcess | None:
    """One run.mjs invocation under the fake compiler; None when the harness itself HUNG past OUTER_S."""
    mode = {"compile": "compile-hang", "node": "node-hang", "compile-fails": "compile-fails",
            "node-fails": "node-fails"}.get(side, "match")
    env = os.environ | {"PYTHS_BIN": sys.executable, "PYTHS_ORACLE_REQUIRED": "1",
           "PYTHS_DIFF_PROGRAM_TIMEOUT_MS": str(BOUND_MS), "GT2_FAKE_MODE": mode}
    return _spawn(run_mjs, env)


def _kill_tree(p: subprocess.Popen) -> None:
    """Reap run.mjs AND everything it spawned. A mutant that drops the 613 bound leaves its never-terminating program
    (`while True: pass`, a SIGTERM-ignoring loop, a hung node) running; killing only run.mjs orphaned those for the
    rest of the session (sweep18: four such children held every core of the pip suite's host for an hour)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
    else:
        try:
            os.killpg(p.pid, 9)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        p.kill()
    except OSError:
        pass


def _spawn(run_mjs: Path, env: dict) -> subprocess.CompletedProcess | None:
    argv = [gate_node(), str(run_mjs)]
    env = {**env, "T613_TREE": str(run_mjs.parents[2])}   # inherited by every descendant (_leftovers)
    group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
             else {"start_new_session": True})   # one process group: the whole tree is reaped below, never orphaned
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace", env=env, cwd=str(run_mjs.parents[2]), **group)
    try:
        out, err = p.communicate(timeout=OUTER_S)
    except subprocess.TimeoutExpired:
        _kill_tree(p)
        p.communicate()
        return None
    _kill_tree(p)   # run.mjs returned: nothing it started may outlive it (a mutant can exit around a live child)
    return subprocess.CompletedProcess(argv, p.returncode, out, err)


def _leftovers(tmp: Path) -> list[str]:
    """Live processes spawned for this test's tree that outlived run.mjs. Linux: the `T613_TREE` marker _spawn puts in
    the environment every descendant inherits (the oracle's `python -c` loop names no path); elsewhere the command
    line naming the tree (the hung generated program)."""
    proc = Path("/proc")
    if proc.is_dir():
        mark = f"T613_TREE={tmp}".encode()
        hits = []
        for d in proc.iterdir():
            if not d.name.isdigit():
                continue
            try:
                if mark in (d / "environ").read_bytes().split(b"\0"):
                    hits.append((d / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace"))
            except OSError:
                continue
        return hits
    if os.name == "nt":
        q = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "Get-CimInstance Win32_Process | ForEach-Object { $_.CommandLine }"],
                           capture_output=True, text=True, errors="replace")
        rows = q.stdout.splitlines()
    else:
        q = subprocess.run(["ps", "-A", "-o", "args="], capture_output=True, text=True, errors="replace")
        rows = q.stdout.splitlines()
    gate(q.returncode == 0, f"cannot list processes: {q.stderr[-300:]}")
    return [r for r in rows if str(tmp) in r and "ps -A" not in r]


def _out(r: subprocess.CompletedProcess) -> str:
    return (r.stdout or "") + (r.stderr or "")


def _verdict(kind: str, side: str, run_mjs: Path) -> str | None:
    """None when the cell holds; else why not."""
    r = _run(run_mjs, side)
    if r is None:
        return f"HUNG: run.mjs did not finish within {OUTER_S}s"
    rc, lines = _expect(kind, side)
    out = _out(r)
    if r.returncode != rc:
        return f"rc {r.returncode} != {rc}"
    missing = [ln for ln in lines if ln not in out]
    if missing:
        return f"missing {missing}"
    if "HARNESS INTEGRITY" in out or "corpus.d ratchet" in out:
        return "integrity/ratchet failure"
    return None


@pytest.mark.parametrize("kind,side", CELLS, ids=[f"{k.strip('_')}-{s}" for k, s in CELLS])
def test_every_spawn_is_bounded_and_scored_by_row_kind(tmp_path, kind, side):
    _need_oracle()
    run_mjs = _tree(tmp_path, _row(kind, side))
    why = _verdict(kind, side, run_mjs)
    assert why is None, f"{kind} x {side}: {why}\n{_out(_run(run_mjs, side)) if why and not why.startswith('HUNG') else ''}"


# ------------------------------------------------------------------------------------------ paired controls (mutants)
# >= 3 mutants per changed function of run.mjs (MUTANTS_GT2.md), each with the generated cell it must turn RED.
# A cell is (kind, side) under the short bound, or ("default", ...) for the default-bound / bad-bound cells.
MUTANTS = {
    # runPython
    "oracle-unbounded": ('        env: { ...process.env, PYTHONIOENCODING: "utf-8" },\n        ...BOUNDED,\n',
                         '        env: { ...process.env, PYTHONIOENCODING: "utf-8" },\n', ("_skip", "oracle")),
    # (sweep18b A32 added a second, 8-space `throwIfTimedOut(r, "python")` in hostErangeText: the
    # anchor names the runPython one by its preceding `});`)
    "python-check-dropped": ('    });\n    throwIfTimedOut(r, "python");\n', "    });\n", ("_skip", "oracle")),
    "sigkill-dropped": (', killSignal: "SIGKILL"', "", ("normal", "oracle-ignores-term")),
    # runPythscribe
    "compile-unbounded": ('        env: { ...process.env, PYTHS_NO_CACHE: "1" },\n        ...BOUNDED,\n',
                          '        env: { ...process.env, PYTHS_NO_CACHE: "1" },\n', ("normal", "compile")),
    "compile-check-dropped": ('    throwIfTimedOut(compile, "pyths compile");\n', "", ("normal", "compile")),
    "node-unbounded": ('spawnSync("node", [mjsPath], { encoding: "utf8", ...BOUNDED });',
                       'spawnSync("node", [mjsPath], { encoding: "utf8" });', ("_xfail", "node")),
    "node-check-dropped": ('    throwIfTimedOut(node, "node");\n', "", ("normal", "node")),
    # throwIfTimedOut
    "check-noop": ('    if (r.error && r.error.code === "ETIMEDOUT") {', '    if (false) {', ("_skip", "oracle")),
    "timeout-code-wrong": ('r.error.code === "ETIMEDOUT"', 'r.error.code === "ETIMEDOUT_GT2"', ("normal", "node")),
    "timeout-message-dropped": ("`${who} timed out after ${PROGRAM_TIMEOUT_MS} ms (#613 per-program bound)`",
                                "`${who} failed`", ("_skip", "oracle")),
    # the PROGRAM_TIMEOUT_MS initializer
    "env-ignored": ('    const raw = process.env.PYTHS_DIFF_PROGRAM_TIMEOUT_MS;', '    const raw = "600000";', ("normal", "node")),
    "default-changed": ("    if (raw === undefined || raw === \"\") return 60000;",
                        "    if (raw === undefined || raw === \"\") return 1;", ("default", "unset")),
    "nonpositive-accepted": ("|| n <= 0", "|| n < 0", ("default", "bad:0")),
}


def _default_cell_holds(run_mjs: Path, which: str) -> bool:
    if which == "unset":
        env = {k: v for k, v in os.environ.items() if k != "PYTHS_DIFF_PROGRAM_TIMEOUT_MS"}
        env.update(PYTHS_BIN=sys.executable, PYTHS_ORACLE_REQUIRED="1", GT2_FAKE_MODE="match")
        r = _spawn(run_mjs, env)
        return r is not None and r.returncode == 0 and "[diff] corpus: 2 pass / 2 total" in _out(r)
    bad = which.split(":", 1)[1]
    env = os.environ | {"PYTHS_BIN": sys.executable, "PYTHS_DIFF_PROGRAM_TIMEOUT_MS": bad, "GT2_FAKE_MODE": "match"}
    r = _spawn(run_mjs, env)
    return r is not None and r.returncode == 1 and "is not a positive integer" in _out(r)


@pytest.mark.parametrize("mutant", sorted(MUTANTS))
def test_each_run_mjs_mutant_of_the_613_lines_turns_a_generated_cell_red(tmp_path, mutant):
    _need_oracle()
    old, new, (kind, side) = MUTANTS[mutant]
    run_mjs = _tree(tmp_path, _row("normal" if kind == "default" else kind, "none" if kind == "default" else side))
    src = run_mjs.read_text(encoding="utf-8")
    assert src.count(old) == 1, f"run.mjs no longer contains {old!r} -- re-aim the mutant"
    if kind == "default":
        assert _default_cell_holds(run_mjs, side), "green-before: the cell must hold on the unmutated run.mjs"
    run_mjs.write_text(src.replace(old, new), encoding="utf-8", newline="\n")
    if kind == "default":
        assert not _default_cell_holds(run_mjs, side), f"mutant {mutant} SURVIVED: the default/bad-bound cell holds"
        return
    why = _verdict(kind, side, run_mjs)
    assert why is not None, f"mutant {mutant} SURVIVED: cell {kind} x {side} still holds"
    # a mutant that drops the bound must not leave its never-terminating program behind (it starved the host)
    left = _leftovers(tmp_path)
    assert left == [], f"mutant {mutant}: processes outlived run.mjs: {left}"


def test_the_default_bound_applies_when_unset(tmp_path):
    """No PYTHS_DIFF_PROGRAM_TIMEOUT_MS: the 60 s default bound (terminating rows are unaffected)."""
    _need_oracle()
    run_mjs = _tree(tmp_path, _row("normal", "none"))
    env = {k: v for k, v in os.environ.items() if k != "PYTHS_DIFF_PROGRAM_TIMEOUT_MS"}
    env.update(PYTHS_BIN=sys.executable, PYTHS_ORACLE_REQUIRED="1", GT2_FAKE_MODE="match")
    r = _spawn(run_mjs, env)
    assert r is not None and r.returncode == 0 and "[diff] corpus: 2 pass / 2 total" in _out(r), r and _out(r)


def test_a_non_positive_bound_is_refused(tmp_path):
    """The env var only re-sizes the bound: 0 / negative / non-integer exit 1 before any row runs."""
    _need_oracle()
    run_mjs = _tree(tmp_path, _row("normal", "none"))
    for bad in ("0", "-5", "1.5", "abc"):
        env = os.environ | {"PYTHS_BIN": sys.executable, "PYTHS_DIFF_PROGRAM_TIMEOUT_MS": bad, "GT2_FAKE_MODE": "match"}
        r = _spawn(run_mjs, env)
        assert r is not None and r.returncode == 1 and "is not a positive integer" in _out(r), (bad, _out(r))
