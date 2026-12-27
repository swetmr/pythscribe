#!/usr/bin/env python3
"""Run ONE piece of a sharded pip-suite run and write its sealed record (judged by scripts/pip_shard_check.py).

    python3.14 scripts/pip_shard_run.py --tree <clean checkout> --inputs <inputs.json> (--piece <id> | --cut-only)
                                        --out <dir> [--scratch <dir>] [--python python3.14] [--fail-on-red]

The piece runs INSIDE the gate. An untracked copy of the tree's scripts/pip_suite_gate.sh (in the scratch dir, never in
the tree) runs from its first line to its pytest line, in FULL mode, with four mechanical edits: (1) `gate`, the
library's own function, runs only this piece's steps before the tests, and hands the command it wraps to this script
(`at_gate`), which runs and records it (rc, seconds, last 40 lines; every step runs whether or not another was RED);
(2) `gate pip-suite-pytest <command>` hands over that command in the same way (`at_pytest_line`); (3) `set -e` and each
`exit` before it RECORD a failure and go on, so one run names every failing prerequisite (any recorded failure makes the
piece RED in the checker); (4) each `banner` notes its section.
So nothing here rebuilds the gate's environment or its command: the script, its shell and `gate` make both. There:

  * the tests are collected by the gate's command itself plus `--collect-only`;
  * this machine's cut is made from that collection and the inputs file (scripts/pip_shard_check.py make_cut) and kept
    as <out>/cuts/<piece>.json: no cut is handed around, the checker compares every one with its own;
  * the piece's items run ONE AT A TIME, as the gate runs its tests, each by the gate's command with the item's file in
    place of the paths, plus `-p pip_shard_run` (this module as a pytest plugin: it records each test's outcome and, for
    a slice [k, n], keeps the file's tests whose index in collection order is k mod n). Nothing is run a second time: a
    failed test fails its piece, and "Re-run failed jobs" repeats the piece where everyone sees it.

`--cut-only` prepares the machine that judges, the same way: <out>/cut.json and <out>/collection.json, and no item.

The record names its commit, the commit and the workflow run it was made for ($GITHUB_SHA, $GITHUB_RUN_ID) and a fresh
writer id, which the runner also hands to the job as the step output <piece>=<id> ($GITHUB_OUTPUT): the verdict reads a
record only if the piece's latest attempt wrote it. In a workflow, a checkout of another commit is refused at once.

Loaded by pytest as `-p pip_shard_run` (PYTHONPATH = this directory) it is only the observing / slicing plugin. It takes
its own settings, and this directory, out of the environment and of sys.path before any conftest or test is read.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

try:  # the plugin half: only under pytest
    import pytest as _pytest
    _trylast, _tryfirst = _pytest.hookimpl(trylast=True), _pytest.hookimpl(tryfirst=True)
except ImportError:  # the runner half runs without pytest
    def _trylast(f):
        return f
    _tryfirst = _trylast

# ------------------------------------------------------------------------------------------------ pytest plugin
OWN_NAMES = ("PIP_SHARD_SLICE", "PIP_SHARD_OUT", "PIP_SHARD_COLLECT", "PIP_SHARD_PYTHONPATH")
_STATE: dict = {"outcomes": {}, "selected": [], "collect_skips": [], "xfail": {}, "last": None}
COLLECTING = "PIP_SHARD_COLLECT"        # set for the collection: also note which tests carry an xfail that holds HERE
_SET: dict = {}                         # the plugin's settings, by name, once taken out of the environment
_FOR_LATER = "PYTHSCRIBE_SKIP_RECORD"   # tools/skip_allowlist.py reads it when the session ends


@_tryfirst
def pytest_load_initial_conftests(early_config, parser, args):
    for k in [k for k in (*OWN_NAMES, _FOR_LATER) if k in os.environ]:
        _SET[k] = os.environ.pop(k)
    if "PIP_SHARD_PYTHONPATH" in _SET:
        os.environ.pop("PYTHONPATH", None)
        if _SET["PIP_SHARD_PYTHONPATH"]:
            os.environ["PYTHONPATH"] = _SET["PIP_SHARD_PYTHONPATH"]
        here = os.path.dirname(os.path.realpath(__file__))
        sys.path[:] = [p for p in sys.path if not p or os.path.realpath(p) != here]


@_trylast
def pytest_collection_modifyitems(session, config, items):
    sl = _SET.get("PIP_SHARD_SLICE")
    if sl:
        k, n = (int(x) for x in sl.split("/"))
        keep = [it for i, it in enumerate(items) if i % n == k]
        drop = [it for i, it in enumerate(items) if i % n != k]
        if drop:
            config.hook.pytest_deselected(items=drop)
        items[:] = keep
    _STATE["selected"] = [it.nodeid for it in items]
    if _SET.get(COLLECTING):
        from _pytest.skipping import evaluate_xfail_marks
        for it in items:
            try:
                x = evaluate_xfail_marks(it)
            except Exception:       # a condition that cannot be evaluated here is no expected xfail (fail closed)
                x = None
            if x is not None:
                _STATE["xfail"][it.nodeid] = x.reason


def pytest_collection_finish(session):
    if _SET.get(COLLECTING):
        # a collection runs no test, so the floor leg's session guard has nothing to judge (its rule is the checker's
        # R11). The names stay set until every module was imported: a file may collect by them.
        os.environ.pop("PYTHSCRIBE_FLOOR_REQUIRED", None)
        os.environ.pop("PYTHSCRIBE_FLOOR_RESULTS", None)


def pytest_collectreport(report):
    if report.skipped:
        _STATE["collect_skips"].append(report.nodeid)
    elif report.failed:
        _STATE["outcomes"][report.nodeid or "<collection>"] = "error"


_WEIGHT = {"error": 3, "failed": 2, "skipped": 1}       # the heaviest phase is the test's outcome


def pytest_runtest_logreport(report):
    """A test has three phases, and each can fail or skip: a test whose TEARDOWN skipped did not verify what its
    fixture verifies last, so it is `skipped`, not `passed`."""
    o, nid = _STATE["outcomes"], report.nodeid
    _STATE["last"] = nid
    wasx = hasattr(report, "wasxfail")
    if report.failed:
        res = "failed" if report.when == "call" else "error"
    elif report.skipped:
        res = "xfailed" if wasx else "skipped"
    elif report.when == "call":
        res = "xpassed" if wasx else "passed"
    else:
        return
    if _WEIGHT.get(res, 0) >= _WEIGHT.get(o.get(nid), 0):
        o[nid] = res


@_tryfirst
def pytest_sessionfinish(session, exitstatus):
    # the list is judged on the union of the pieces' skips: this session's part would read as stale
    os.environ.pop("PYTHSCRIBE_SKIP_ALLOWLIST", None)
    if _FOR_LATER in _SET:
        os.environ[_FOR_LATER] = _SET[_FOR_LATER]
    out = _SET.get("PIP_SHARD_OUT")
    if out:
        Path(out).write_text(json.dumps({**_STATE, "exitstatus": int(exitstatus)}), encoding="utf-8")


# ------------------------------------------------------------------------------------------------ the runner
HERE = Path(__file__).resolve().parent
# The settings of pip_suite_gate.sh that say what it prepares (see its header). Every other PIP_GATE_* name narrows a run
# or moves its venv, and is dropped.
GATE_SETTINGS = ("PIP_GATE_WITH_DEPS", "PIP_GATE_BROWSERS", "PIP_GATE_VENV_ORACLE")


def _check_mod():
    sys.path.insert(0, str(HERE))
    try:
        import pip_shard_check as c
    finally:
        sys.path.pop(0)
    return c


def _receipts_mod():
    sys.path.insert(0, str(HERE))
    try:
        import gate_receipts as r
    finally:
        sys.path.pop(0)
    return r


_EXIT = re.compile(r"(?<![.\w$-])exit(?=\s|;|$)")
# Every gate line goes through the gate's OWN `gate` (scripts/gate_lib.sh): the copy enters the run as a nested driver
# does, by a handoff (`run_gate` mints it), and the library's function keeps its body; put before it are only "is this
# step mine" and the recorder ahead of the wrapped command. So the command's environment is what `gate` gives it.
_ENTER = (
    'source {gate_lib}; gate_run_enter "$@"; _PS_DIR={d}; _PS_STEPS={steps}; '
    '_PS_RUN=({python} {runner} --at-gate {request} --); '
    '_ps_fail() {{ printf "%s\\t%s\\t%s\\n" "$1" "$2" "$3" >> "$_PS_DIR/failures.tsv"; }}; '
    '_ps_exit() {{ local rc="${{1:-$?}}"; [ "$rc" = 0 ] || _ps_fail "${{BASH_LINENO[0]}}" "$rc" "exit $rc"; return 0; }}; '
    '_ps_mine() {{ if [ "$1" = {pytest_id} ]; then '
    '[ "${{PIP_GATE_MODE:-}}" = FULL ] || _ps_fail "${{BASH_LINENO[1]}}" 1 "PIP_GATE_MODE is ${{PIP_GATE_MODE:-unset}}, not FULL"; '
    'echo completed > "$_PS_DIR/completed"; return 0; fi; '
    'case " $_PS_STEPS " in *" $1 "*) return 0 ;; esac; echo "[pip-shard] gate $1: not run in this piece"; return 1; }}; '
    'for _ps_f in gate gate_control; do eval "$_ps_f() {{ _ps_mine \\"\\$1\\" || return 0; '
    'set -- \\"\\$1\\" \\"\\${{_PS_RUN[@]}}\\" \\"\\$@\\"; $(declare -f "$_ps_f" | tail -n +2)"$\'\\n\'"}}"; done'
)
# What a test may see differently in a piece and in the gate run whole (tests/pip_shards/test_pip_shard_check.py compares
# the two environments, names and values). Everything else the runner sets, its plugin removes before a module is read.
MAY_DIFFER = {
    "PYTHSCRIBE_TWO_HOST_MARKERS": "the path of a new, empty temporary file, one for each run of the gate too",
    "SHLVL": "bash's count of shells: the gate starts itself once more to verify its receipts afterwards",
    "_": "bash's note of the last command it started: here the recorder",
}


def build_copy(tree: Path, script, steps: list[str], d: Path) -> Path:
    """The untracked copy of the tree's pip_suite_gate.sh, up to and with its pytest line (the four edits are in the
    module docstring)."""
    c = _check_mod()
    lines = script.text.splitlines()
    out, enter, sete = [], 0, 0
    for i, raw in enumerate(lines[: script.pytest_end], 1):
        s = raw.strip()
        if "gate_run_enter" in raw and s.startswith("source "):
            q = lambda p: shlex.quote(Path(p).as_posix())       # noqa: E731
            raw = _ENTER.format(gate_lib=q(tree / "scripts/gate_lib.sh"), d=q(d), steps=shlex.quote(" ".join(steps)),
                               pytest_id=c.PYTEST_GATE_ID, python=q(sys.executable), runner=q(HERE / "pip_shard_run.py"),
                               request=q(d / "request.json"))
            enter += 1
        elif s == "set -euo pipefail":
            raw = "set -E -uo pipefail; trap '_ps_rc=$?; _ps_fail \"$LINENO\" \"$_ps_rc\" \"$BASH_COMMAND\"' ERR"
            sete += 1
        elif not s.startswith("#"):
            raw = _EXIT.sub("_ps_exit", raw)
        if i in script.section_lines:
            raw = f"printf '%s\\n' {shlex.quote(script.section_lines[i])} >> \"$_PS_DIR/sections.txt\"; " + raw.lstrip()
        out.append(raw)
    if enter != 1 or sete != 1:
        raise ValueError(f"pip_suite_gate.sh: expected one `source ... gate_run_enter` line and one `set -euo pipefail`"
                         f" line before the pytest line, found {enter} and {sete}: update the runner")
    p = d / "gate" / c.GATE_SCRIPT      # under its own name and path: `gate` tells the command where it was called from
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(out) + "\nexit 0\n", encoding="utf-8", newline="\n")   # bash reads no CRLF
    return p


def _tsv(p: Path) -> list[list[str]]:
    if not p.is_file():
        return []
    return [ln.split("\t") for ln in p.read_text(encoding="utf-8", errors="replace").splitlines() if ln]


def run_gate(tree: Path, script, steps: list[str], d: Path, python: str, request: dict) -> dict:
    """Run the copy; what it recorded, and under `inside` what the runner did at the pytest line."""
    d.mkdir(parents=True, exist_ok=True)
    for name in ("failures.tsv", "steps.tsv", "sections.txt", "completed", "inside.json"):
        (d / name).unlink(missing_ok=True)
    (d / "request.json").write_text(json.dumps({**request, "tree": str(tree), "scratch": str(d)}), encoding="utf-8")
    copy = build_copy(tree, script, steps, d)
    env = {k: v for k, v in os.environ.items() if k in GATE_SETTINGS or not k.startswith("PIP_GATE_")}
    env["PIP_GATE_PYTHON"] = python
    rcp, name = _receipts_mod(), copy.name
    receipts = d / "receipts"           # the library writes one per command; the piece's record is what is judged
    shutil.rmtree(receipts, ignore_errors=True)
    receipts.mkdir()
    env[rcp.HANDOFF_VAR] = rcp.mint(receipts, uuid.uuid4().hex, (d / "gate").as_posix(), name, name).as_posix()
    t0 = time.time()
    with open(d / "prep.log", "w", encoding="utf-8") as log:
        # looked up on PATH: Windows itself would start System32's bash.exe (WSL) for a bare "bash"
        rc = subprocess.run([shutil.which("bash") or "bash", copy.as_posix()], cwd=tree, env=env, stdout=log,
                            stderr=subprocess.STDOUT).returncode
    for ln in (d / "prep.log").read_text(encoding="utf-8", errors="replace").splitlines():
        if ln.startswith("[pip-shard] "):
            print(ln)
    fails = [{"line": int(f[0]) if f[0].isdigit() else f[0], "rc": f[1], "command": f[2][:300]}
             for f in _tsv(d / "failures.tsv") if len(f) >= 3]
    if rc != 0:
        fails.append({"line": None, "rc": str(rc), "command": "the copy itself exited non-zero"})
    steps_rec = []
    for f in _tsv(d / "steps.tsv"):
        log_p = d / f"step-{f[0]}.log"
        tail = log_p.read_text(encoding="utf-8", errors="replace").splitlines()[-40:] if log_p.is_file() else []
        steps_rec.append({"id": f[0], "rc": int(f[1]), "seconds": int(f[2]), "tail": tail if f[1] != "0" else []})
    done = d / "completed"
    inside = json.loads((d / "inside.json").read_text(encoding="utf-8")) if (d / "inside.json").is_file() else {
        "error": "the runner at the gate's pytest line left no result"}
    return {"prep": {"sections_reached": [s[0] for s in _tsv(d / "sections.txt")], "failures": fails,
                     "completed": done.is_file(),
                     "seconds": round((done.stat().st_mtime if done.is_file() else time.time()) - t0)},
            "steps": steps_rec, "inside": inside}


def at_gate(request: Path, argv: list[str]) -> int:
    """Called by the library's `gate` in the copy, in place of the command it wraps: argv = the gate id, the command."""
    c = _check_mod()
    req = json.loads(request.read_text(encoding="utf-8"))
    if argv[0] == c.PYTEST_GATE_ID:
        return at_pytest_line(c, req, argv[1:])
    d, t0 = Path(req["scratch"]), time.time()
    log = d / f"step-{argv[0]}.log"
    with open(log, "w", encoding="utf-8") as f:
        if _receipts_mod().HANDOFF_VAR in os.environ:   # it would be nobody's business to verify the inner gates ran
            rc = 97
            f.write("this step runs another gate driver; a piece cannot verify that driver's receipts\n")
        else:
            rc = subprocess.run(argv[1:], stdout=f, stderr=subprocess.STDOUT).returncode
    with open(d / "steps.tsv", "a", encoding="utf-8") as f:
        f.write(f"{argv[0]}\t{rc}\t{round(time.time() - t0)}\n")
    print(f"[pip-shard] gate {argv[0]} rc={rc}")
    print("\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]))
    return 0


def at_pytest_line(c, req: dict, argv: list[str]) -> int:
    """In place of the gate's pytest command `argv`, in the environment that command would get."""
    tree, d, out, piece = Path(req["tree"]), Path(req["scratch"]), Path(req["out"]), req["piece"]
    script = c.load_script(tree)
    res: dict = {"dirty_after_prep": c.dirty(tree)[:50], "items": []}
    collection, err = c.collect(tree, argv, d / "collection")
    cut = None
    if not err:
        cut, err = c.cut_tree(tree, script, collection, Path(req["inputs"]))
    if err:
        res["error"] = err
    else:
        own = out / "cuts" / f"{piece}.json" if piece else out / "cut.json"
        c.write_cut(cut, own)
        res["cut_digest"] = c.file_sha(own)
        print(f"[pip-shard] cut {res['cut_digest'][:12]} of tree {cut['tree']}: {len(cut['ids'])} units in "
              f"{len(cut['pieces'])} pieces", flush=True)
        if piece:
            for i, it in enumerate(cut["pieces"][piece].get("items", [])):
                rec = run_item(script, argv, tree, it, d / f"item{i:02d}")
                res["items"].append(rec)
                print(f"[pip-shard] {item_label(it)}: exit {rec['rc']} after {rec['seconds']} s", flush=True)
        else:
            (out / "collection.json").write_text(json.dumps(c.seal(collection), indent=1) + "\n", encoding="utf-8")
    (d / "inside.json").write_text(json.dumps(res), encoding="utf-8")
    return 0


def floor_verdict(text: str):
    """The floor leg's session guard line, the LAST one printed (a RED anywhere wins over a GREEN: fail closed)."""
    lines = [ln for ln in text.splitlines() if ln.startswith("FLOOR-LEG: ")]
    if not lines:
        return None
    return "RED" if any(ln.startswith("FLOOR-LEG: RED") for ln in lines) else \
        "GREEN" if lines[-1].startswith("FLOOR-LEG: GREEN") else "RED"


def run_item(script, argv: list[str], tree: Path, item: dict, idir: Path) -> dict:
    """The gate's own command `argv` on this item's file; the environment is this process's (the gate's)."""
    c = _check_mod()
    idir.mkdir(parents=True, exist_ok=True)
    markers_file = idir / "two_host_markers.txt"
    for f in ("plugin.json", "skips.json"):
        (idir / f).unlink(missing_ok=True)
    markers_file.write_text("", encoding="utf-8")       # there and empty before pytest starts, as the gate's is
    timeout = int(item["timeout"])
    head, _, opts = c.split_command(argv)
    cmd = [*head, item["file"], *opts, "-p", "pip_shard_run", "--basetemp", str(idir / "tmp")]
    env = c.plugin_env(PYTHSCRIBE_TWO_HOST_MARKERS=str(markers_file), PYTHSCRIBE_SKIP_RECORD=str(idir / "skips.json"),
                       PIP_SHARD_OUT=str(idir / "plugin.json"))
    if item.get("slice"):
        env["PIP_SHARD_SLICE"] = "{}/{}".format(*item["slice"])
    t0 = time.time()
    finished = True
    with open(idir / "pytest.log", "w", encoding="utf-8") as log:
        # its own process group: on the timeout the guard, its pytest and every child they started are stopped
        proc = subprocess.Popen(cmd, cwd=tree, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            rc, finished = None, False
            try:
                if hasattr(os, "killpg"):
                    os.killpg(proc.pid, signal.SIGKILL)
                else:   # Windows: the item's process tree
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
            except ProcessLookupError:
                pass
            proc.wait()
    seconds = round(time.time() - t0)
    text = (idir / "pytest.log").read_text(encoding="utf-8", errors="replace")
    plug = json.loads((idir / "plugin.json").read_text(encoding="utf-8")) if (idir / "plugin.json").is_file() else None
    if plug is None:
        finished = False
    skips = json.loads((idir / "skips.json").read_text(encoding="utf-8"))["skips"] if (idir / "skips.json").is_file() else []
    markers = [m for m in markers_file.read_text(encoding="utf-8").splitlines() if m]
    first = [ln for ln in text.splitlines() if ln.startswith(("FAILED ", "ERROR "))][:8]
    return {"file": item["file"], "slice": item.get("slice"), "timeout": timeout, "finished": finished, "rc": rc,
            "seconds": seconds, "guard_tripped": "assurance/ modified by the guarded command" in text,
            "selected": (plug or {}).get("selected", []), "outcomes": (plug or {}).get("outcomes", {}),
            "collect_skips": (plug or {}).get("collect_skips", []), "last_test": (plug or {}).get("last"),
            "floor_leg": floor_verdict(text), "two_host_markers": markers if item["file"] == (script.two_host or {}).get("test") else None,
            "first_failure_lines": first, "skips": skips}


def item_label(it: dict) -> str:
    return it["file"] + (f" slice {it['slice']}" if it.get("slice") else "")


def red_reasons(rec: dict, bad_outcomes) -> list[str]:
    """What is already RED in this piece alone (for `--fail-on-red`: the colour of one job). NOT the verdict: skips,
    completeness and the whole-run rules are judged by scripts/pip_shard_check.py over all the records."""
    out = [f"prerequisite failed: line {f['line']} rc {f['rc']}: {f['command']}" for f in rec["prep"]["failures"]]
    out += [] if rec["prep"]["completed"] else ["the preparation never reached the pytest line"]
    out += [f"step {s['id']} exited {s['rc']}" for s in rec["steps"] if s["rc"] != 0]
    out += [rec["error"]] if rec.get("error") else []
    out += [] if rec["clean_before"] and rec["clean_after"] else ["the checkout is not clean"]
    for it in rec["items"]:
        label = item_label(it)
        if not it["finished"]:
            out.append(f"{label} did not finish (last test reached: {it.get('last_test')})")
        elif it["rc"] != 0:
            units = [u for u, o in it["outcomes"].items() if o in bad_outcomes]
            out.append(f"{label} exited {it['rc']}: " + (", ".join(units[:20]) or "no failed unit"))
    return out


def main(argv=None) -> int:
    import argparse
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--at-gate"]:
        return at_gate(Path(argv[1]), argv[3:])
    c = _check_mod()
    # no --help and no abbreviations: every command line of a gate either does its work or fails
    ap = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    ap.add_argument("--tree", required=True, type=Path)
    ap.add_argument("--inputs", required=True, type=Path)
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--piece")
    what.add_argument("--cut-only", action="store_true")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--scratch", type=Path)
    ap.add_argument("--python", default="python3.14")
    ap.add_argument("--fail-on-red", action="store_true",
                    help="exit 1 when this piece alone is already RED (the record is written either way)")
    a = ap.parse_args(argv)
    tree, inputs, out = a.tree.resolve(), a.inputs.resolve(), a.out.resolve()
    wrong = c.checkout_problem(tree)
    if wrong:
        raise SystemExit(f"[pip-shard] RED {wrong}")
    inp = c.load_inputs(inputs)
    if a.piece and a.piece not in c.piece_ids(inp):
        raise SystemExit(f"[pip-shard] piece {a.piece!r} is not one of {inputs}: {c.piece_ids(inp)}")
    script = c.load_script(tree)
    d = (a.scratch or Path(os.environ.get("TMPDIR", "/tmp")) / f"pip-shard-{a.piece or 'cut'}").resolve()
    out.mkdir(parents=True, exist_ok=True)
    # every piece runs the environment steps, so every piece collects (and cuts) in the same prepared tree
    env_steps = [s for s in inp.get("env_steps", []) if s in script.steps]
    mine = c.step_groups(inp["gate_groups"], script.steps)[int(a.piece[2:]) - 1] if (a.piece or "").startswith("pg") else []
    steps = mine + [s for s in env_steps if s not in mine]
    before = c.dirty(tree)
    if before:
        print(f"[pip-shard] the checkout is not clean ({before[0]!r}...): recorded RED", file=sys.stderr)
    rec = {"format": c.FORMAT, "piece": a.piece, "kind": "gate" if mine else "pip", **c.identity(tree),
           "writer": uuid.uuid4().hex, "python": a.python, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "script_digest": c.file_sha(tree / c.GATE_SCRIPT), "clean_before": not before}
    print(f"[pip-shard] {a.piece or 'cut only'}: the gate's own script, from a copy in {d}", flush=True)
    rec.update(run_gate(tree, script, steps, d, a.python, {"piece": a.piece, "inputs": str(inputs), "out": str(out)}))
    rec.update(rec.pop("inside"))
    rec.setdefault("items", [])
    rec["skips"] = [s for it in rec["items"] for s in it.pop("skips", [])]
    rec["clean_after"] = not rec.get("dirty_after_prep") and not c.dirty(tree)
    rec["ended"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    rec["finished"] = True
    why = red_reasons(rec, c.BAD_OUTCOMES)
    if a.piece:
        outp = out / f"{a.piece}.json"
        outp.write_text(json.dumps(c.seal(rec), indent=1) + "\n", encoding="utf-8")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
                fh.write(f"{a.piece}={rec['writer']}\n")
        print(f"[pip-shard] {a.piece}: record {outp}: steps {[(s['id'], s['rc']) for s in rec['steps']]}, "
              f"items {len(rec['items'])}")
    for w in why:
        print(f"[pip-shard] {a.piece or 'cut only'}: RED {w}")
    return 1 if why and (a.fail_on_red or a.cut_only) else 0


if __name__ == "__main__":
    sys.exit(main())
