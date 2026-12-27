#!/usr/bin/env python3
"""THE checker of a sharded pip-suite run: the ONE place that decides whether pieces run elsewhere together amount to
`scripts/pip_suite_gate.sh` (the full sequential gate) on exactly the tree being checked.

    python scripts/pip_shard_check.py check --tree <checkout> --records <dir> --cut <cut.json>
                                            --collection <collection.json> [--legs <json>]
    python scripts/pip_shard_check.py newest --artifacts <dir> --out <records dir>      (a workflow re-run: see `newest`)

Public CI (.github/workflows/ci.yml) runs the gate this way: one job per piece of scripts/pip_shard_inputs.json (each
runs scripts/pip_shard_run.py), then one job that prepares its own machine the same way (`pip_shard_run.py --cut-only`:
cut.json and collection.json, this machine's own collection by the gate's own pytest command) and runs `check` over all
the records.

`check` exits 0 only by printing `PIP-SHARDS: PASS ...`, when ALL of this holds; otherwise it prints one `PIP-SHARDS: RED
<piece>: <reason>` line per problem and `PIP-SHARDS: FAIL <n> problem(s)`, exit 1 (it has no option that ends it earlier):
  * every record parses, has this format, and its digest (sha256 of its canonical JSON) recomputes;
  * this checkout, every record and the collection are of ONE commit and tree, which in a workflow is the commit the run
    is for ($GITHUB_SHA); every record was written in THIS workflow run ($GITHUB_RUN_ID), on a clean checkout, finished,
    on this machine's platform;
  * in a workflow run (`--legs`, its `needs.<pieces job>` object, is then mandatory): every piece of the run's latest
    attempt succeeded, and the record read for each piece was written by that successful attempt (the writer id the leg
    handed over);
  * every piece reached every prerequisite section of the script (its `banner` lines before the cut, FAST-only ones
    excepted) and its pytest line, with no failed prerequisite command;
  * every pre-test `gate <id>` step of the script was run with rc 0 by some piece;
  * the union of the units the pieces ran equals the collection; a unit run twice passed both times;
  * no failed / errored unit, every item's pytest + guard exit was 0, every item finished; no test is ever run again to
    replace a result;
  * the skip list judged on the union of the pieces' skips (the tree's own tools/skip_allowlist.judge);
  * the two-host markers (the inventory parsed from the script), the floor leg's runner and its GREEN guard line, and
    no run-time skip under the C-12 regex directory but the ones its own table names.
The script is parsed at check time for its steps, its sections and what it does AFTER its pytest line, so each of these
added later is a new requirement: RED until a piece covers it. What the script does up to that line is not parsed: the
pieces run it. Threat model: honest mistakes (a stale record, yesterday's tree, a file added after the cut, a session
that died), not a maintainer who edits both the records and this checker.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

FORMAT = "pythscribe-pip-shard/1"
CUT_FORMAT = "pythscribe-pip-shard-cut/1"
COLLECTION_FORMAT = "pythscribe-pip-shard-collection/1"
GATE_SCRIPT = "scripts/pip_suite_gate.sh"
CUT_LINE = "PIP_GATE_MODE=FULL"
FAST_IF = 'if [ "${PIP_GATE_FAST:-0}" = "1" ]; then'
PYTEST_GATE_ID = "pip-suite-pytest"
OUTCOMES = ("passed", "failed", "error", "skipped", "xfailed", "xpassed")
BAD_OUTCOMES = ("failed", "error")
# The lines of pip_suite_gate.sh AFTER its pytest line that this checker models (normalized: shell words, comments and
# spacing dropped), each with the rule that carries it into a sharded run. Every other line there (a whole-run check
# added later, ...) is RED until this table, and the rule that covers it, are updated: a sharded run cannot silently drop
# what the full gate checks after its tests.
POST_PYTEST_MODELLED = {
    "fi": "(structure)", "set -e": "(structure)",
    "PYTEST_RC=${PIPESTATUS[0]}": "R8: every item's guard + pytest exit is judged",
    "if [ $PIP_GATE_MODE = PARTIAL ] && grep -qxF selection\t0 $TWO_HOST_MARKERS && ! grep -qxF selection\t1 "
    "$TWO_HOST_MARKERS ; then": "PARTIAL exemption (never taken by a piece)",
    "TWO_HOST_REQUIRED=0": "PARTIAL exemption (never taken by a piece)",
    "echo [two-host] PARTIAL: coverage NOT verified (this run's collection did not cover $TWO_HOST_TEST); a PARTIAL "
    "run is never the release gate": "(message)",
    "if grep -qxF selection\t0 $TWO_HOST_MARKERS && grep -qxF complete\t$TWO_HOST_POSITIVE $TWO_HOST_MARKERS ; then":
        "R10: the two-host item's markers (selection 0 with a completed positive is RED)",
    "echo pip-gate: TWO-HOST SELECTION RED: the collection was reported as not covering $TWO_HOST_TEST, but "
    "$TWO_HOST_POSITIVE completed > & 2": "(message)",
    "[ $PYTEST_RC -ne 0 ] || PYTEST_RC=1": "(rc)",
    "if [ $TWO_HOST_REQUIRED = 1 ] ; then": "R10",
    "check_two_host_markers $TWO_HOST_MARKERS || { [ $PYTEST_RC -ne 0 ] || PYTEST_RC=1 ; }":
        "R10: every (leg, kernel) of the inventory plus the completion marker",
    "rm -f $TWO_HOST_MARKERS": "(cleanup)",
    "PIP_GATE_SKIPS=$({ grep -oE '^SKIPPED \\[[0-9]+\\]' $PIP_GATE_LOG || true; } | { grep -oE '[0-9]+' || true; } | "
    "awk '{s+=$1} END{print s+0}')": "(trailer: the skip count; the checker prints the union's skip count)",
    "rm -f $PIP_GATE_LOG": "(cleanup)",
    "if [ $PYTEST_RC -eq 0 ] ; then echo PIP-GATE: $PIP_GATE_MODE PASS (skipped=${PIP_GATE_SKIPS}) ; else echo "
    "PIP-GATE: $PIP_GATE_MODE FAIL (pytest rc=$PYTEST_RC, skipped=${PIP_GATE_SKIPS}) ; fi": "(trailer)",
    "exit $PYTEST_RC": "R8 (the exit is pytest's)",
}


def host_platform() -> str:
    return {"win32": "windows", "linux": "linux", "darwin": "macos"}.get(sys.platform, sys.platform)


# ------------------------------------------------------------------------------------------------ record digest
def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def digest_of(rec: dict) -> str:
    return hashlib.sha256(canonical({k: v for k, v in rec.items() if k != "digest"})).hexdigest()


def seal(rec: dict) -> dict:
    rec = dict(rec)
    rec["digest"] = digest_of(rec)
    return rec


def file_sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------------ git
def git(tree: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(tree), *args], check=True, capture_output=True, text=True).stdout


def tree_id(tree: Path) -> str:
    return git(tree, "rev-parse", "HEAD^{tree}").strip()


def commit_id(tree: Path) -> str:
    return git(tree, "rev-parse", "HEAD").strip()


def identity(tree: Path) -> dict:
    """Which commit, for which commit of which workflow run, and where: in every record and in the collection."""
    return {"tree": tree_id(tree), "commit": commit_id(tree), "event_commit": os.environ.get("GITHUB_SHA") or None,
            "run": os.environ.get("GITHUB_RUN_ID") or None, "platform": host_platform()}


def checkout_problem(tree: Path) -> str | None:
    """In a workflow the checkout must BE the commit the run is for: a run whose jobs check out something else (a `ref:`
    in the checkout step, a branch that moved) would vouch for a commit it never tested."""
    me = identity(tree)
    if (me["run"] or me["event_commit"]) and me["commit"] != me["event_commit"]:
        return (f"the checkout is commit {me['commit']}, but this workflow run is for commit "
                f"{me['event_commit'] or 'unknown ($GITHUB_SHA is not set)'}")
    return None


def dirty(tree: Path) -> list[str]:
    """Tracked changes and untracked, non-ignored files (`git status --porcelain`)."""
    return [ln for ln in git(tree, "status", "--porcelain", "--untracked-files=all").splitlines() if ln.strip()]


# ------------------------------------------------------------------------------------------------ the script parse
def logical_lines(text: str) -> list[tuple[int, str]]:
    """(first line number, text) per logical line: backslash continuations joined, full-line comments dropped."""
    out, buf, start = [], "", 0
    for i, raw in enumerate(text.splitlines(), 1):
        if not buf:
            start = i
            if raw.lstrip().startswith("#"):
                continue
        if raw.endswith("\\"):
            buf += raw[:-1] + " "
            continue
        buf += raw
        out.append((start, buf))
        buf = ""
    if buf:
        out.append((start, buf))
    return out


def _words(line: str) -> list[str]:
    try:
        lex = shlex.shlex(line, posix=True, punctuation_chars=";&|")
        lex.whitespace_split = True
        lex.commenters = "#"
        return list(lex)
    except ValueError:
        return line.split()


_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def command_words(line: str) -> list[list[str]]:
    """The simple commands of a logical line (split on ; && || |), each without its leading NAME=value prefixes."""
    cmds, cur = [], []
    for w in _words(line):
        if w in (";", "&&", "||", "|", "&", ";;"):
            cmds.append(cur)
            cur = []
        else:
            cur.append(w)
    cmds.append(cur)
    out = []
    for c in cmds:
        while c and _ASSIGN.match(c[0]):
            c = c[1:]
        if c:
            out.append(c)
    return out


class GateScript:
    """The facts of `scripts/pip_suite_gate.sh` a sharded run must cover, read from its text: the steps and sections
    before its pytest line, that line's place, and every line after it."""

    def __init__(self, text: str):
        self.text = text
        self.lines = logical_lines(text)
        cut = [n for n, ln in self.lines if ln.strip() == CUT_LINE]
        if len(cut) != 1:
            raise ValueError(f"{GATE_SCRIPT}: expected exactly one `{CUT_LINE}` line (the end of the preparation), found "
                             f"{len(cut)}")
        pl = [n for n, ln in self.lines if any(c[:2] == ["gate", PYTEST_GATE_ID] for c in command_words(ln))]
        if len(pl) != 1 or pl[0] < cut[0]:
            raise ValueError(f"{GATE_SCRIPT}: expected exactly one `gate {PYTEST_GATE_ID}` line after `{CUT_LINE}`, found "
                             f"{len(pl)}")
        self.pytest_line = pl[0]
        raw = text.splitlines()
        self.pytest_end = next(i for i in range(self.pytest_line, len(raw) + 1) if not raw[i - 1].endswith("\\"))
        self.steps: list[str] = []
        self.section_lines: dict[int, str] = {}     # line -> banner text, less the FAST-only branch (pieces never run it)
        fast = False
        for n, ln in self.lines:
            if n >= self.pytest_line:
                break
            fast = ln.strip() == FAST_IF or (fast and ln.strip() not in ("else", "fi"))
            for c in command_words(ln):
                if c[0] in ("gate", "gate_control") and len(c) > 1 and c[1] not in self.steps:
                    self.steps.append(c[1])
                if c[0] == "banner" and len(c) > 1 and n < cut[0] and not fast:
                    self.section_lines[n] = c[1]
        self.sections = list(dict.fromkeys(self.section_lines.values()))
        # every line after the pytest line that this checker does not model (POST_PYTEST_MODELLED): RED, by line
        self.unmodelled = [(n, ln.strip()) for n, ln in self.lines if n > self.pytest_end and ln.strip()
                           and " ".join(_words(ln)) not in POST_PYTEST_MODELLED]
        self.two_host = None
        t = re.search(r'^TWO_HOST_TEST="([^"]+)"', text, re.M)
        if t:
            pos = re.search(r'^TWO_HOST_POSITIVE="([^"]+)"', text, re.M)
            legs = re.search(r"^TWO_HOST_LEGS=\(([^)]*)\)", text, re.M)
            ks = re.search(r"^TWO_HOST_KERNELS=\(([^)]*)\)", text, re.M)
            if not (pos and legs and ks):
                raise ValueError(f"{GATE_SCRIPT}: TWO_HOST_TEST without its POSITIVE / LEGS / KERNELS inventory")
            self.two_host = {"test": t.group(1), "positive": pos.group(1), "legs": legs.group(1).split(),
                             "kernels": ks.group(1).split()}

    def required_markers(self) -> list[str]:
        th = self.two_host
        return [f"complete\t{th['positive']}"] + [f"case\t{leg}\t{k}" for leg in th["legs"] for k in th["kernels"]]


def load_script(tree: Path) -> GateScript:
    return GateScript((tree / GATE_SCRIPT).read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------------------ tree facts
def floor_runner(tree: Path) -> str | None:
    p = tree / "tests/pythscribe/data_engine/floor_leg.py"
    if not p.is_file():
        return None
    m = re.search(r'^RUNNER = "([^"]+)"', p.read_text(encoding="utf-8"), re.M)
    if not m:
        raise ValueError(f"{p}: no `RUNNER = \"...\"` line (the floor leg's runner node): update the checker")
    return m.group(1)


def c12_dir(tree: Path) -> str | None:
    p = tree / "tests/pythscribe/_collection_guard.py"
    if not p.is_file():
        return None
    if 'REGEX_DIR = (HERE / "regex")' not in p.read_text(encoding="utf-8"):
        raise ValueError(f"{p}: its REGEX_DIR line changed: update the checker's C-12 rule")
    return "tests/pythscribe/regex/"


def c12_toolchain_skips(tree: Path) -> tuple[tuple[str, ...], str]:
    """The guard's own literals (TOOLCHAIN_SKIPS, TOOLCHAIN_REASON): the regex tests that may skip at run time, and the
    one reason they may skip for. Read, not imported (the guard imports pytest); a tree without them allows none."""
    p = tree / "tests/pythscribe/_collection_guard.py"
    got = {}
    for node in ast.parse(p.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) \
                and node.targets[0].id in ("TOOLCHAIN_SKIPS", "TOOLCHAIN_REASON"):
            got[node.targets[0].id] = ast.literal_eval(node.value)
    return tuple(got.get("TOOLCHAIN_SKIPS") or ()), got.get("TOOLCHAIN_REASON") or ""


def split_command(argv: list[str]) -> tuple[list[str], list[str], list[str]]:
    """(head, paths, options) of the gate's pytest command as the shell expanded it: `<guard> -- <python> -m pytest
    <paths> <options>`."""
    i = argv.index("pytest", argv.index("--"))
    j = next((k for k in range(i + 1, len(argv)) if argv[k].startswith("-")), len(argv))
    if j == i + 1:
        raise ValueError(f"no path between `pytest` and its options in {argv}")
    return argv[: i + 1], argv[i + 1: j], argv[j:]


def plugin_env(**names) -> dict:
    """This process's environment (at the gate's pytest line: the gate's own) plus the runner's plugin and its names."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("PIP_SHARD_SLICE", "PIP_SHARD_OUT", "PIP_SHARD_COLLECT", "PIP_SHARD_PYTHONPATH")}
    env["PIP_SHARD_PYTHONPATH"] = env.get("PYTHONPATH", "")      # the plugin puts it back before a test is read
    env["PYTHONPATH"] = os.pathsep.join([str(Path(__file__).resolve().parent)]
                                        + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    return {**env, **names}


def collect(tree: Path, argv: list[str], scratch: Path) -> tuple[dict, str | None]:
    """(the collection, None) or ({}, why): what the gate's pytest command `argv` collects on this tree. Called at the
    gate's pytest line (scripts/pip_shard_run.py), in the shell the gate has prepared: the very command, unshortened,
    plus `--collect-only` and the plugin that writes the ids down."""
    scratch.mkdir(parents=True, exist_ok=True)
    out, skips = scratch / "plugin.json", scratch / "skips.json"
    for f in (out, skips):
        f.unlink(missing_ok=True)
    env = plugin_env(PIP_SHARD_OUT=str(out), PIP_SHARD_COLLECT="1", PYTHSCRIBE_SKIP_RECORD=str(skips))
    with open(scratch / "collect.log", "w", encoding="utf-8") as log:
        rc = subprocess.run([*argv, "--collect-only", "-p", "pip_shard_run"], cwd=tree, env=env, stdout=log,
                            stderr=subprocess.STDOUT).returncode
    got = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
    if rc != 0 or not got.get("selected") or not skips.is_file():
        tail = "\n".join((scratch / "collect.log").read_text(encoding="utf-8", errors="replace").splitlines()[-15:])
        return {}, f"collection on this tree exited {rc} with {len(got.get('selected') or [])} ids:\n{tail}"
    cskips = [s["nodeid"] for s in json.loads(skips.read_text(encoding="utf-8"))["skips"] if s.get("when") == "collect"]
    listed = os.environ.get("PYTHSCRIBE_SKIP_ALLOWLIST")
    return {"format": COLLECTION_FORMAT, **identity(tree), "units": sorted({*got["selected"], *cskips}),
            "tests": got["selected"], "collect_skips": sorted(set(cskips)), "xfail": got.get("xfail") or {},
            "paths": split_command(argv)[1], "floor_required": os.environ.get("PYTHSCRIBE_FLOOR_REQUIRED") == "1",
            "skip_list": Path(os.path.relpath(listed, tree)).as_posix() if listed else None}, None


def cut_difference(mine: dict, other: Path, digest) -> str:
    """What differs between this checker's cut and the one a piece made for itself (kept beside its record), in words;
    a message only, the verdict is the digest's."""
    if not other.is_file() or file_sha(other) != digest:
        return ""
    o = json.loads(other.read_text(encoding="utf-8"))
    a, b = set(mine.get("ids") or []), set(o.get("ids") or [])
    parts = [f"{len(s)} unit(s) only {who}: {sorted(s)[:3]}" for s, who in ((a - b, "here"), (b - a, "there")) if s]
    parts += [f"piece {p} differs" for p in sorted(set(mine["pieces"]) | set(o.get("pieces") or {}))
              if mine["pieces"].get(p) != (o.get("pieces") or {}).get(p)][:3]
    return " -- " + "; ".join(parts) if parts else ""


def unit_file(u: str) -> str:
    return u.split("::", 1)[0]


# ------------------------------------------------------------------------------------------------ the verdict
def _covers_dir(paths: list[str], d: str) -> bool:
    """Does a pytest path argument of the gate cover the directory `d` (the path itself or a parent of it)?"""
    d = d.rstrip("/")
    return any(d == p.rstrip("/") or d.startswith(p.rstrip("/") + "/") for p in paths)


def _load(path: Path, fmt: str, what: str, red: list[str]) -> dict | None:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        red.append(f"({what}): {path} does not parse ({e})")
        return None
    if not isinstance(got, dict) or got.get("format") != fmt:
        red.append(f"({what}): {path} is not a {fmt} file")
        return None
    return got


def check(tree: Path, records_dir: Path, cut_path: Path, collection_path: Path, legs: str | None = None) -> list[str]:
    """Every problem as `<piece>: <reason>`; empty = PASS."""
    red: list[str] = []
    tree = tree.resolve()
    try:
        script = load_script(tree)
    except (OSError, ValueError) as e:
        return [f"(script): {e}"]
    for n, ln in script.unmodelled:
        red.append(f"(script): line {n} of {GATE_SCRIPT}, after its pytest line, is not modelled by this checker, "
                   f"so no piece covers it: {ln[:160]!r}")
    me = identity(tree)
    run = me["run"]
    wrong = checkout_problem(tree)
    if wrong:
        red.append(f"(commit): {wrong}")
    writers: dict | None = None
    if legs is not None:
        try:
            got = json.loads(legs)
            result, writers = got["result"], dict(got["outputs"])
        except (ValueError, KeyError, TypeError) as e:
            red.append(f'(legs): --legs must be {{"result": ..., "outputs": {{<piece>: <writer id>}}}} ({e!r})')
            writers = {}
        else:
            if result != "success":
                red.append(f"(legs): the pieces ended as {result!r}, not 'success'")
    elif run is not None:
        red.append("(legs): records of a workflow run are judged with --legs (how its pieces ended in the latest attempt)")
    d = dirty(tree)
    if d:
        red.append(f"(tree): the checked checkout is not clean ({len(d)} entries, first: {d[0]!r})")
    cut = _load(cut_path, CUT_FORMAT, "cut", red)
    if cut is not None and cut.get("tree") != me["tree"]:
        red.append(f"(cut): the cut was made for tree {cut.get('tree')}, the checked tree is {me['tree']}")
    col = _load(collection_path, COLLECTION_FORMAT, "collection", red)
    if col is not None:
        if col.get("digest") != digest_of(col):
            red.append("(collection): digest mismatch: it was edited after it was made")
        red += [f"(collection): made with {k} {col.get(k)}, this check is on {me[k]}" for k in me if col.get(k) != me[k]]
        if cut is not None and cut.get("ids") != col["units"]:
            red.append("(cut): it was not made from this collection")
    files = sorted(f for f in records_dir.glob("*.json") if f.name != "cut.json") if records_dir.is_dir() else []
    if not files:
        red.append(f"(records): no piece record in {records_dir}")
    recs: dict[str, dict] = {}
    for f in files:
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            red.append(f"{f.stem}: the record {f.name} does not parse ({e})")
            continue
        piece = r.get("piece", f.stem) if isinstance(r, dict) else f.stem
        if not isinstance(r, dict) or r.get("format") != FORMAT:
            red.append(f"{piece}: not a {FORMAT} record")
            continue
        if r.get("digest") != digest_of(r):
            red.append(f"{piece}: digest mismatch: the record was edited after the run")
            continue
        if piece in recs:
            red.append(f"{piece}: two records name this piece")
            continue
        recs[piece] = r
    if cut is not None:
        cdig = file_sha(cut_path)
        for pid in sorted(set(cut["pieces"]) - set(recs)):
            red.append(f"{pid}: no record (the piece is in the cut but did not report)")
        for pid in sorted(set(recs) - set(cut["pieces"])):
            red.append(f"{pid}: not a piece of the cut {cut_path.name}")
        for pid, r in sorted(recs.items()):
            if r.get("cut_digest") != cdig:
                red.append(f"{pid}: ran from another cut (cut_digest {str(r.get('cut_digest'))[:12]} != {cdig[:12]})"
                           + cut_difference(cut, records_dir / "cuts" / f"{pid}.json", r.get("cut_digest")))
    for pid, r in sorted(recs.items()):
        red += [f"{pid}: ran on {k} {r.get(k)}, this check is on {me[k]}"
                for k in ("tree", "commit", "event_commit", "platform") if r.get(k) != me[k]]
        if r.get("run") != run:
            red.append(f"{pid}: written in workflow run {r.get('run')}, this verdict is on run {run}")
        if writers is not None and (not r.get("writer") or r["writer"] != writers.get(pid)):
            red.append(f"{pid}: written by {r.get('writer')}, the leg's latest attempt is {writers.get(pid) or 'unknown'}")
        if not r.get("clean_before") or not r.get("clean_after"):
            red.append(f"{pid}: its checkout was not clean (before={r.get('clean_before')}, after={r.get('clean_after')})")
        if not r.get("finished"):
            red.append(f"{pid}: unfinished (the runner never reached its end: the session died or was stopped)")
        if r.get("error"):
            red.append(f"{pid}: {r['error']}")
        if r.get("script_digest") != file_sha(tree / GATE_SCRIPT):
            red.append(f"{pid}: ran another {GATE_SCRIPT} (script_digest differs)")
        prep = r.get("prep") or {}
        for f_ in prep.get("failures") or []:
            red.append(f"{pid}: prerequisite failed: line {f_.get('line')} rc {f_.get('rc')}: {f_.get('command')}")
        if not prep.get("completed"):
            red.append(f"{pid}: the gate's preparation did not complete (it never reached the pytest line)")
        reached = set(prep.get("sections_reached") or [])
        for s in script.sections:
            if s not in reached:
                red.append(f"{pid}: prerequisite section not reached: {s!r}")
    # R5 pre-test steps
    ran: dict[str, list[tuple[str, int]]] = {}
    for pid, r in recs.items():
        for s in r.get("steps") or []:
            ran.setdefault(s.get("id"), []).append((pid, s.get("rc")))
    for sid in script.steps:
        got = ran.get(sid)
        if not got:
            red.append(f"(steps): pre-test step {sid!r} of {GATE_SCRIPT} has no piece")
        for pid, rc in got or []:
            if rc != 0:
                red.append(f"{pid}: pre-test step {sid!r} exited {rc}")
    for sid in sorted(set(ran) - set(script.steps)):
        red.append(f"{ran[sid][0][0]}: ran {sid!r}, which is not a pre-test step of this tree's {GATE_SCRIPT}")
    # R6-R8 units, against THIS machine's own collection of THIS tree
    if col is None:
        return red
    expected, xf = set(col["units"]), col["xfail"]
    seen: dict[str, list[tuple[str, str]]] = {}
    for pid, r in sorted(recs.items()):
        skipped_here = {s.get("nodeid") for s in r.get("skips") or []}
        for it in r.get("items") or []:
            label = f"{it.get('file')}" + (f" slice {it['slice']}" if it.get("slice") else "")
            if not it.get("finished"):
                red.append(f"{pid}: item {label} did not finish (last test reached: {it.get('last_test')})")
            if it.get("rc") != 0:
                red.append(f"{pid}: item {label} exited {it.get('rc')}"
                           + (" (assurance/ modified: the evidence guard)" if it.get("guard_tripped") else ""))
            outs = it.get("outcomes") or {}
            if it.get("first_failure_lines") and not any(o in BAD_OUTCOMES for o in outs.values()):
                red.append(f"{pid}: item {label} printed failure lines but records no failed unit: "
                           f"{it['first_failure_lines'][0][:120]!r}")
            for u, o in outs.items():
                seen.setdefault(u, []).append((pid, o))
                if o == "skipped" and u not in skipped_here:
                    red.append(f"{pid}: {u} is recorded skipped, but the piece's skip record has no entry for it "
                               f"(a skip the list never judged)")
            for u in it.get("collect_skips") or []:
                seen.setdefault(u, []).append((pid, "skipped"))
                if u not in skipped_here:
                    red.append(f"{pid}: {u} is recorded skipped at collection, but the piece's skip record has no "
                               f"entry for it")
    for u in sorted(expected - set(seen)):
        red.append(f"(completeness): {u} is in no piece")
    for u in sorted(set(seen) - expected):
        red.append(f"{seen[u][0][0]}: ran {u}, which this tree's collection does not have")
    for u, runs in sorted(seen.items()):
        kinds = {o for _, o in runs}
        if len(runs) > 1 and len(kinds) > 1:
            red.append(f"(complementarity): {u}: pieces disagree: " + ", ".join(f"{p} {o}" for p, o in runs))
            continue
        for p, o in runs:
            if o in BAD_OUTCOMES:
                red.append(f"{p}: {u} {o}")
            elif o == "xfailed" and u not in xf:
                red.append(f"{p}: {u} xfailed, but this tree's own collection here has no xfail that holds for it "
                           f"(an xfail of the piece's environment only)")
    # R9 skips: the pieces' union on their platform's part of the list that the gate's own environment names
    if not col["skip_list"]:
        red.append("(skips): the gate's environment names no skip list (PYTHSCRIBE_SKIP_ALLOWLIST) at its pytest line")
    elif recs:
        try:
            spec = importlib.util.spec_from_file_location("_skip_allowlist_of_tree", tree / "tools/skip_allowlist.py")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            allow = json.loads((tree / col["skip_list"]).read_text(encoding="utf-8"))
            uniq = {mod.key(s): s for r in recs.values() for s in r.get("skips") or []}
            red += [f"(skips): {msg}" for msg in mod.judge(list(uniq.values()), allow, me["platform"])]
        except (OSError, ValueError, AttributeError) as e:
            red.append(f"(skips): cannot judge the skip union with this tree's skip list ({e})")
    # R10 two-host
    if script.two_host:
        th_items = [(pid, it) for pid, r in recs.items() for it in r.get("items") or []
                    if it.get("file") == script.two_host["test"]]
        if not th_items:
            red.append(f"(two-host): no piece ran {script.two_host['test']}")
        markers = {m for _, it in th_items for m in (it.get("two_host_markers") or [])}
        miss = [m for m in script.required_markers() if m not in markers]
        if th_items and miss:
            red.append(f"(two-host): {len(miss)} required executed-case marker(s) missing: "
                       + ", ".join(m.replace("\t", ":") for m in miss[:10]))
        if "selection\t0" in markers and f"complete\t{script.two_host['positive']}" in markers:
            red.append("(two-host): an item reported its collection as not covering the two-host test, but the "
                       "positive test completed")
    # R11 the floor leg: required from the MODE (PYTHSCRIBE_FLOOR_REQUIRED is 1 at the gate's pytest line and its
    # paths cover the leg's directory), whatever the collection holds: a runner ignored, deselected or removed is RED
    try:
        runner = floor_runner(tree)
    except ValueError as e:
        red.append(f"(floor-leg): {e}")
        runner = None
    leg_dir = "tests/pythscribe/data_engine"
    required = bool(runner) and col["floor_required"] and _covers_dir(col["paths"], leg_dir)
    if required and runner not in expected:
        red.append(f"(floor-leg): the FULL mode requires the floor leg, but this tree's collection does not have its "
                   f"runner {runner} (ignored, deselected or removed): the full gate's session guard is RED")
    if runner and (required or runner in expected):
        its = [(pid, it) for pid, r in recs.items() for it in r.get("items") or [] if runner in (it.get("outcomes") or {})]
        if runner in expected and not its:
            red.append(f"(floor-leg): the runner {runner} ran in no piece")
        for pid, it in its:
            if it["outcomes"][runner] != "passed":
                red.append(f"{pid}: the floor leg's runner {it['outcomes'][runner]} (it must run and pass)")
            if it.get("floor_leg") != "GREEN":
                red.append(f"{pid}: the floor leg's session guard did not report GREEN ({it.get('floor_leg')})")
    # R12 C-12 run-time skips
    try:
        rd = c12_dir(tree)
    except ValueError as e:
        red.append(f"(c-12): {e}")
        rd = None
    if rd:
        may, why = c12_toolchain_skips(tree)
        reasons: dict[str, set] = {}
        for r in recs.values():
            for s in r.get("skips") or []:
                reasons.setdefault(s.get("nodeid"), set()).add(str(s.get("reason")))
        for u, runs in sorted(seen.items()):
            if u.startswith(rd) and "::" in u and any(o == "skipped" for _, o in runs):
                if u in may and why and reasons.get(u) and all(x.startswith(why) for x in reasons[u]):
                    continue
                red.append(f"(c-12): {u} was skipped at run time (no regex item may be)")
    return red


# ------------------------------------------------------------------------------------------------ the cut
DEFAULT_EST = 60
ITEM_TIMEOUT = 2700  # the runner's default per-item limit (45 min)
TIMEOUT_MARGIN = 1.5  # an item's limit must exceed its estimate by this factor, else the cut cannot give a green piece


def step_groups(gate_groups: list[list[str]], steps: list[str]) -> list[list[str]]:
    """The gate pieces' steps. A step in no group is never dropped: it joins the last piece."""
    rest = [s for s in steps if s not in {x for g in gate_groups for x in g}]
    groups = [[s for s in g if s in steps] for g in gate_groups]
    groups[-1] += rest
    return groups


def load_inputs(path: Path) -> dict:
    """An inputs file: {pip_pieces: n, estimates: {file: s}, slices: {file: [seconds of slice 0, 1, ...]}, own: {file:
    {timeout, why}}, gate_groups: [[step...]...], env_steps: [step...]}."""
    inp = json.loads(path.read_text(encoding="utf-8"))
    if not (isinstance(inp.get("pip_pieces"), int) and inp["pip_pieces"] > 0):
        raise ValueError(f"{path}: pip_pieces must be a positive integer")
    return inp


def piece_ids(inp: dict) -> list[str]:
    """Every piece an inputs file makes, known without collecting anything: what a workflow's matrix must list."""
    return [f"{k}{i:02d}" for k, n in (("ps", inp["pip_pieces"]), ("pa", len(inp.get("own") or {})),
                                       ("pg", len(inp["gate_groups"]))) for i in range(1, n + 1)]


def cut_tree(tree: Path, script: GateScript, collection: dict, inputs: Path) -> tuple[dict | None, str | None]:
    """(cut, None) or (None, why): THE cut of this tree, from its own collection and the inputs file. Nothing else goes
    in, so every machine that collects the same units writes the same bytes (`write_cut`)."""
    inp = load_inputs(inputs)
    cut = make_cut(tree, collection["tests"], collection["collect_skips"], inp, script.steps)
    if sorted(cut["pieces"]) != sorted(piece_ids(inp)):
        return None, (f"the cut has pieces {sorted(cut['pieces'])}, {inputs.name} promises {sorted(piece_ids(inp))} "
                      f"(a file under `own` that is not collected any more?)")
    bad = [f"{pid}: {j['file']}{' slice ' + str(j['slice']) if j['slice'] else ''} estimate {j['est']} s, limit "
           f"{j['timeout']} s" for pid, s in cut["pieces"].items() for j in s.get("items", [])
           if j["est"] * TIMEOUT_MARGIN > j["timeout"]]
    if bad:
        return None, "\n".join(f"REFUSED: cannot give a green piece: {b} (x{TIMEOUT_MARGIN} margin)" for b in bad)
    return cut, None


def write_cut(cut: dict, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes((json.dumps(cut, indent=1) + "\n").encode("utf-8"))


ARTIFACT = re.compile(r"^pip-record-([a-z0-9]+)-attempt-(\d+)$")


def newest(artifacts: Path, out: Path) -> list[str]:
    """A workflow re-run keeps the artifacts of its earlier attempts. Copy each piece's record from its HIGHEST attempt
    (one directory per artifact, `pip-record-<piece>-attempt-<n>`) into `out`; returns what was taken. It judges
    nothing: a record it does not find is the checker's `no record`."""
    best: dict[str, tuple[int, Path]] = {}
    for d in sorted(artifacts.iterdir()) if artifacts.is_dir() else []:
        m = ARTIFACT.match(d.name)
        if m and d.is_dir() and int(m.group(2)) > best.get(m.group(1), (0, d))[0]:
            best[m.group(1)] = (int(m.group(2)), d)
    out.mkdir(parents=True, exist_ok=True)
    for piece, (_, d) in best.items():
        shutil.copytree(d, out, dirs_exist_ok=True)
    return [f"{p}: attempt {n}" for p, (n, _) in sorted(best.items())]


def make_cut(tree: Path, tests: list[str], collect_skips: list[str], inp: dict, steps: list[str]) -> dict:
    """The pieces: `pip_pieces` of them, whatever the tree collects, so a workflow can list them. The longest item goes
    first to the least loaded piece (the items of a piece run one after the other, longest first); a file is sliced only
    where `slices` says so; a file under `own` is alone in a piece, with its own limit. Every item carries its limit."""
    own, est, slices = inp.get("own") or {}, inp.get("estimates") or {}, inp.get("slices") or {}
    counts: dict[str, int] = {}
    for u in tests:
        counts[unit_file(u)] = counts.get(unit_file(u), 0) + 1
    for u in collect_skips:
        counts.setdefault(unit_file(u), 0)
    jobs, alone = [], []
    for f, n in sorted(counts.items()):
        e = float(est.get(f, DEFAULT_EST))
        if f in own:
            alone.append({"file": f, "slice": None, "est": round(e), "timeout": int(own[f]["timeout"])})
            continue
        parts = slices.get(f) or []
        k = min(n, len(parts))
        for i in range(k if k > 1 else 1):
            x = float(parts[i]) if k > 1 else e
            jobs.append({"file": f, "slice": [i, k] if k > 1 else None, "est": round(x),
                         "timeout": max(ITEM_TIMEOUT, math.ceil(x * TIMEOUT_MARGIN))})
    jobs.sort(key=lambda j: (-j["est"], j["file"], j["slice"] or [0, 0]))
    members: list[list[dict]] = [[] for _ in range(inp["pip_pieces"])]
    for j in jobs:
        min(members, key=lambda m: sum(x["est"] for x in m)).append(j)      # between equal loads the lowest number
    out = {f"ps{i:02d}": {"kind": "pip", "est_seconds": sum(j["est"] for j in m), "items": m}
           for i, m in enumerate(members, 1)}
    for i, j in enumerate(alone, 1):
        out[f"pa{i:02d}"] = {"kind": "pip", "est_seconds": j["est"], "items": [j], "why": own[j["file"]].get("why")}
    for i, g in enumerate(step_groups(inp["gate_groups"], steps), 1):
        out[f"pg{i:02d}"] = {"kind": "gate", "steps": g}
    return {"format": CUT_FORMAT, "tree": tree_id(tree), "pieces": out, "ids": sorted({*tests, *collect_skips})}


def run_check(tree: Path, records: Path, cut: Path, collection: Path, legs: str | None) -> int:
    """THE only way to an exit 0: every record judged and no problem found."""
    red = check(tree, records, cut, collection, legs)
    for r in red:
        print(f"PIP-SHARDS: RED {r}")
    if red:
        print(f"PIP-SHARDS: FAIL {len(red)} problem(s) (tree {tree_id(tree)})")
        return 1
    n = len(json.loads(cut.read_text(encoding="utf-8"))["pieces"])
    print(f"PIP-SHARDS: PASS {n} pieces cover {GATE_SCRIPT} on commit {commit_id(tree)}, tree {tree_id(tree)}")
    return 0


def main(argv=None) -> int:
    # no --help and no abbreviations: an argument that is not one of these is an error (exit 2), so no command line of
    # the verdict can end green without having judged the records
    ap = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", add_help=False, allow_abbrev=False)
    for name in ("--tree", "--records", "--cut", "--collection"):
        c.add_argument(name, required=True, type=Path)
    c.add_argument("--legs", help="in a workflow: toJSON(needs.<pieces job>), its result and each piece's writer id")
    nw = sub.add_parser("newest", add_help=False, allow_abbrev=False)
    nw.add_argument("--artifacts", required=True, type=Path)
    nw.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "newest":
        for line in newest(a.artifacts, a.out):
            print(f"[pip-shard] {line}")
        return 0
    return run_check(a.tree, a.records, a.cut, a.collection, a.legs)


if __name__ == "__main__":
    sys.exit(main())
