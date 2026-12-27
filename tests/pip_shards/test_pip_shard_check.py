"""Controls of scripts/pip_shard_check.py (the ONE judge of a sharded pip-suite run) and its runner.

Every test builds a small REAL git tree whose `scripts/pip_suite_gate.sh` has the real gate's shape (banners, a FAST
branch, `gate` pre-test steps, the `PIP_GATE_MODE=FULL` line, the FULL block, the pytest line with its guard, options
and env prefixes, the two-host inventory) and the tree's REAL `scripts/gate_lib.sh`, `tools/skip_allowlist.py` and
`tools/evidence/guard.py`; runs every piece with the REAL runner (`scripts/pip_shard_run.py`, a subprocess), as the legs
of public CI do, and judges the records with the REAL checker (its `check` subcommand, a subprocess). One GREEN set; each control
changes ONE thing and must be RED with its own message.
"""
from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CHECK = REPO / "scripts/pip_shard_check.py"
RUN = REPO / "scripts/pip_shard_run.py"
# the packaging switch's name, from its one reader (test_packaging_switch.py: no other file under tests/ spells it)
SWITCH = re.search(r'^ENV = "(\w+)"', (REPO / "tests/pythscribe/_packaging_switch.py").read_text(encoding="utf-8"), re.M)[1]
sys.path.insert(0, str(REPO / "scripts"))
import pip_shard_check as C  # noqa: E402
import pip_shard_run as RUNNER  # noqa: E402

# @ENTER@ below: a line that starts with the idiom itself marks a file as a gate driver (tests/pythscribe/test_gate_registry.py)
GATE = r'''#!/usr/bin/env bash
# a small gate with the shape of scripts/pip_suite_gate.sh
set -euo pipefail
export PYTHS_RECEIPTS_PYTHON="${PIP_GATE_PYTHON:-py -3.14}"
@ENTER@
ROOT="$(git rev-parse --show-toplevel)"; cd "$ROOT"
VENV="${PIP_GATE_VENV:-$(dirname "$ROOT")/.pipgate-venv-$(basename "$ROOT")}"
banner() { echo; echo "-------------------- pip-gate: $* --------------------"; }
_nativepath() { printf '%s' "$1"; }
TWO_HOST_TEST="tests/pythscribe/test_two_host.py"
TWO_HOST_POSITIVE="test_positive"
TWO_HOST_LEGS=(left right)
TWO_HOST_KERNELS=(k1 k2)
banner "compiler (stub)"
BIN="$ROOT/scripts/gate_lib.sh"; TF_BIN="$ROOT/scripts/gate_lib.sh"
[ -f "$BIN" ] || { echo "pip-gate: compiler not found at $BIN" >&2; exit 1; }
export PYTHSCRIBE_PYTHS_TEST_FAULTS="$TF_BIN"
VPY="$PIP_GATE_PYTHON"
if [ "${PIP_GATE_FAST:-0}" = "1" ]; then
  banner "FAST mode -- reusing ($VENV)"
else
  banner "isolated venv + deps ($VENV)"
  [ "${PIP_SHARD_TEST_PREREQ_FAIL:-0}" = 0 ]
fi
export PYTHSCRIBE_PYTHS="$BIN"
banner "scaffolder payload (stub)"
gate step-a "$VPY" -c "print('step a')"
PYTHS_BIN="$BIN" gate step-b "$VPY" -c "print('step b')"
PIP_GATE_MODE=FULL
{ [ -n "${PIP_GATE_PYTEST_PATHS:-}" ] || [ -n "${PIP_GATE_PYTEST_ARGS:-}" ] || [ "${PIP_GATE_FAST:-0}" = "1" ]; } && PIP_GATE_MODE=PARTIAL
if [ "$PIP_GATE_MODE" = FULL ]; then
  export PYTHSCRIBE_FLOOR_REQUIRED=1   # the floor leg
  export PYTHSCRIBE_SKIP_ALLOWLIST="$(_nativepath "$ROOT/tests/pythscribe/skip_allowlist.json")"
else
  unset PYTHSCRIBE_SKIP_ALLOWLIST
fi
PYTEST_PATHS="${PIP_GATE_PYTEST_PATHS:-tests/pythscribe}"
export PYTHSCRIBE_TWO_HOST_TARGET="$(_nativepath "$ROOT/$TWO_HOST_TEST")"
extra_args=()
PIP_GATE_LOG="$(mktemp)"
TWO_HOST_MARKERS="$(mktemp)"
export PYTHSCRIBE_TWO_HOST_MARKERS="$(_nativepath "$TWO_HOST_MARKERS")"
set +e
PYTHSCRIBE_REQUIRE_ORACLE=1 \
PYTHSCRIBE_PYTHS="$BIN" PYTHSCRIBE_PYTHS_TEST_FAULTS="$TF_BIN" \
gate pip-suite-pytest "$VPY" -E -s -S -m tools.evidence.guard --tree "$ROOT" -- \
  "$VPY" -m pytest $PYTEST_PATHS -v -ra -p no:cacheprovider -p tools.skip_allowlist -o tmp_path_retention_policy=failed "${extra_args[@]}" 2>&1 | tee "$PIP_GATE_LOG"
PYTEST_RC=${PIPESTATUS[0]}
set -e
#POST-PYTEST
exit "$PYTEST_RC"
'''.replace("@ENTER@", 'source "$(dirname "${BASH_SOURCE[0]}")/gate_lib.sh"; gate_run_enter "$@"')

TESTS = {
    "test_a.py": '''import os, time
def test_a1(): pass
def test_a2(): pass
def test_maybe_fails():
    assert os.environ.get("PIP_SHARD_TEST_FAIL") != "1", "planted failure"
def test_maybe_slow():
    if os.environ.get("PIP_SHARD_TEST_SLOW") == "1":
        time.sleep(60)
''',
    "test_b.py": "\n".join(f"def test_b{i}(): pass" for i in range(6)) + "\n",
    "test_skip.py": '''import os, pytest
@pytest.mark.skip(reason="listed reason")
def test_listed(): pass
def test_maybe_unlisted():
    if os.environ.get("PIP_SHARD_TEST_SKIP") == "1":
        pytest.skip("an unlisted reason")
''',
    "test_two_host.py": '''import os
def test_positive():
    with open(os.environ["PYTHSCRIBE_TWO_HOST_MARKERS"], "a") as f:
        for leg in ("left", "right"):
            for k in ("k1", "k2"):
                f.write(f"case\\t{leg}\\t{k}\\n")
        f.write("complete\\ttest_positive\\n")
''',
}
FLOOR = {
    "data_engine/floor_leg.py": 'RUNNER = "tests/pythscribe/data_engine/test_floor_leg.py::test_the_data_engine_suite_on_the_floor"\n',
    "data_engine/test_floor_leg.py": "import os, pytest\ndef test_the_data_engine_suite_on_the_floor():\n"
                                     "    if os.environ.get('PIP_SHARD_TEST_FLOOR_SKIP') == '1':\n"
                                     "        pytest.skip('the floor leg skipped')\n",
    "data_engine/conftest.py": '''import os
def pytest_sessionfinish(session):
    ran = any(it.nodeid.endswith("test_the_data_engine_suite_on_the_floor") for it in session.items)
    if ran or os.environ.get("PYTHSCRIBE_FLOOR_REQUIRED") == "1" and "tests/pythscribe" in session.config.args:
        tr = session.config.pluginmanager.get_plugin("terminalreporter")
        tr.write_line("FLOOR-LEG: RED (stub)" if os.environ.get("PIP_SHARD_TEST_FLOOR_RED") == "1" or not ran
                      else "FLOOR-LEG: GREEN (stub)")
''',
}
ALLOW = {"platforms": {p: [{"nodeid": "tests/pythscribe/test_skip.py::test_listed", "when": "setup", "reason": "listed reason"}]
                       for p in ("linux", "windows")}}


def sh(*a, cwd=None, env=None, check=True):
    return subprocess.run(list(a), cwd=cwd, env=env, check=check, capture_output=True, text=True)


def commit(tree: Path, msg: str):
    sh("git", "add", "-A", cwd=tree)
    sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", msg, cwd=tree)


FLOOR_FILE = "tests/pythscribe/data_engine/test_floor_leg.py"
INPUTS = {"pip_pieces": 2, "estimates": {"tests/pythscribe/test_a.py": 300}, "slices": {"tests/pythscribe/test_b.py":
          [200, 100]}, "own": {FLOOR_FILE: {"timeout": 300, "why": "the floor leg"}},
          "gate_groups": [["step-a"], ["step-b"]], "env_steps": ["step-a"]}


def run(tree: Path, what: list, out: Path, inputs: dict | None = None, **env_extra) -> subprocess.CompletedProcess:
    """One command of the runner, `what` = [..., "--piece", id] or ["--cut-only"]."""
    work = out.parent
    work.mkdir(parents=True, exist_ok=True)
    f = work / "inputs.json"
    f.write_text(json.dumps(inputs or INPUTS), encoding="utf-8")
    env = {**os.environ, **env_extra}
    env.pop("PYTHSCRIBE_SKIP_RECORD", None)
    return sh(sys.executable, str(RUN), "--tree", str(tree), "--inputs", str(f), "--out", str(out), "--python",
              sys.executable, "--scratch", str(work / f"scratch-{what[-1]}"), *what, env=env, check=False)


def prepare(tree: Path, out: Path, inputs: dict | None = None, **env) -> Path:
    """The judging machine: <out's parent>/judge/cut.json and collection.json."""
    r = run(tree, ["--cut-only"], out.parent / "judge", inputs, **env)
    assert r.returncode == 0, r.stdout + r.stderr
    return out.parent / "judge/cut.json"


def run_all(tree: Path, out: Path, inputs: dict | None = None, judge_env: dict | None = None, **env) -> Path:
    """Every leg of the matrix (no cut is handed to any of them), then the judging machine's own preparation and cut."""
    for pid in C.piece_ids(inputs or INPUTS):
        r = run(tree, ["--piece", pid], out, inputs, **env)
        assert r.returncode == 0, r.stdout + r.stderr
    return prepare(tree, out, inputs, **(judge_env or {}))


def judge(tree: Path, out: Path, cut: Path | None = None, *more: str, **env) -> tuple[int, str]:
    cut = cut or out.parent / "judge/cut.json"
    r = sh(sys.executable, str(CHECK), "check", "--tree", str(tree), "--records", str(out), "--cut", str(cut),
           "--collection", str(cut.parent / "collection.json"), *more, check=False, env={**os.environ, **env})
    return r.returncode, r.stdout + r.stderr


def make_tree(t: Path) -> Path:
    (t / "scripts").mkdir(parents=True)
    (t / "scripts/pip_suite_gate.sh").write_text(GATE, encoding="utf-8")
    shutil.copy(REPO / "scripts/gate_lib.sh", t / "scripts/gate_lib.sh")
    (t / "tools/evidence").mkdir(parents=True)
    shutil.copy(REPO / "tools/skip_allowlist.py", t / "tools/skip_allowlist.py")
    shutil.copy(REPO / "tools/evidence/guard.py", t / "tools/evidence/guard.py")
    (t / "tools/evidence/__init__.py").write_text("", encoding="utf-8")
    (t / "tests/pythscribe").mkdir(parents=True)
    (t / "tests/pythscribe/data_engine").mkdir(parents=True)
    for n, s in {**TESTS, **FLOOR}.items():
        (t / "tests/pythscribe" / n).write_text(s, encoding="utf-8")
    (t / "tests/pythscribe/skip_allowlist.json").write_text(json.dumps(ALLOW), encoding="utf-8")
    (t / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    sh("git", "init", "-q", cwd=t)
    commit(t, "base")
    return t


@pytest.fixture
def tree(tmp_path) -> Path:
    return make_tree(tmp_path / "tree")


@pytest.fixture(scope="session")
def _green(tmp_path_factory):
    """One green set of the unchanged tree, run once; `green` hands each test its own copy to spoil."""
    @functools.cache
    def build() -> Path:
        base = tmp_path_factory.mktemp("green")
        run_all(make_tree(base / "tree"), base / "rec")
        return base
    return build


@pytest.fixture
def green(_green, tmp_path) -> tuple[Path, Path]:
    """(tree, records) of a green set."""
    src = _green()
    for d in ("tree", "rec", "judge"):
        shutil.copytree(src / d, tmp_path / d)
    return tmp_path / "tree", tmp_path / "rec"


@pytest.fixture(autouse=True)
def _outside_a_workflow(monkeypatch):
    """This module runs in a workflow leg too: that run's id, commit and output file are not the planted runs'."""
    for k in [k for k in os.environ if k.startswith("GITHUB_")]:
        monkeypatch.delenv(k)


def reseal(p: Path, edit) -> None:
    r = json.loads(p.read_text(encoding="utf-8"))
    edit(r)
    p.write_text(json.dumps(C.seal(r)), encoding="utf-8")



def pieces_of(out: Path) -> dict:
    return json.loads((out.parent / "judge/cut.json").read_text(encoding="utf-8"))["pieces"]


def later_commit(tree: Path, files: dict[str, str], msg: str) -> None:
    for n, s in files.items():
        (tree / n).parent.mkdir(parents=True, exist_ok=True)
        (tree / n).write_text(s, encoding="utf-8")
    commit(tree, msg)


def _with_gate(tree: Path, old: str, new: str, msg: str) -> None:
    g = tree / "scripts/pip_suite_gate.sh"
    t = g.read_text(encoding="utf-8")
    assert t.count(old) == 1, old
    g.write_text(t.replace(old, new), encoding="utf-8", newline="\n")
    commit(tree, msg)


def test_green_every_piece_cuts_for_itself_and_the_set_is_accepted(green):
    tree, out = green
    pieces = pieces_of(out)
    assert sorted(pieces) == ["pa01", "pg01", "pg02", "ps01", "ps02"] == sorted(C.piece_ids(INPUTS))
    assert any(it["slice"] for p in pieces.values() for it in p.get("items", [])), "the cut must slice test_b.py"
    own = pieces["pa01"]["items"]
    assert [(it["file"], it["timeout"]) for it in own] == [(FLOOR_FILE, 300)], own
    rc, text = judge(tree, out)
    assert rc == 0 and text.startswith("PIP-SHARDS: PASS 5 pieces") and text.count("\n") == 1, text


# ------------------------------------------------------------------------------- a set that is not the gate's whole run
def test_red_a_piece_dropped(green):
    tree, out = green
    (out / "ps01.json").unlink()
    rc, text = judge(tree, out)
    assert rc == 1 and "RED ps01: no record" in text and "is in no piece" in text, text


def test_red_one_test_id_removed_from_a_piece(green):
    tree, out = green
    gone = "tests/pythscribe/test_a.py::test_a2"
    for p in out.glob("ps*.json"):
        reseal(p, lambda r: [it["outcomes"].pop(gone, None) for it in r["items"]])
    rc, text = judge(tree, out)
    assert rc == 1 and f"(completeness): {gone} is in no piece" in text, text


def test_red_a_piece_and_a_cut_from_a_different_tree(green):
    tree, out = green
    later_commit(tree, {"README": "a later commit\n"}, "later")
    old = (out.parent / "judge").rename(out.parent / "old")
    prepare(tree, out)                                          # today's judge, yesterday's records
    rc, text = judge(tree, out)
    assert rc == 1 and "RED ps01: ran on tree " in text and C.tree_id(tree) in text, text
    rc, text = judge(tree, out, old / "cut.json")               # yesterday's cut and collection
    assert rc == 1 and "(cut): the cut was made for tree " in text and "(collection): made with tree " in text, text


def test_red_one_failing_row(tree, tmp_path):
    out = tmp_path / "rec"
    run_all(tree, out, PIP_SHARD_TEST_FAIL="1")
    rc, text = judge(tree, out)
    assert rc == 1 and re.search(r"RED \S+: tests/pythscribe/test_a\.py::test_maybe_fails failed", text), text

    def flip(r):    # outcome and exit rewritten and resealed: the item's own failure lines still name the failure
        for it in r["items"]:
            it["outcomes"] = {u: "passed" if o == "failed" else o for u, o in it["outcomes"].items()}
            it["rc"] = 0
    kept = {p: p.read_text(encoding="utf-8") for p in out.glob("ps*.json")}
    for p in kept:
        reseal(p, flip)
    rc, text = judge(tree, out)
    assert rc == 1 and "printed failure lines but records no failed unit" in text, text
    for p, s in kept.items():                                   # the same edit, digest NOT recomputed
        r = json.loads(s)
        flip(r)
        p.write_text(json.dumps(r), encoding="utf-8")
    rc, text = judge(tree, out)
    assert rc == 1 and "digest mismatch: the record was edited after the run" in text, text


def test_red_one_unfinished_file(tree, tmp_path):
    out = tmp_path / "rec"
    a = "tests/pythscribe/test_a.py"
    run_all(tree, out, {**INPUTS, "estimates": {a: 5}, "own": {**INPUTS["own"], a: {"timeout": 15, "why": "short"}}},
            PIP_SHARD_TEST_SLOW="1")
    rc, text = judge(tree, out)
    assert rc == 1 and f"item {a} did not finish" in text, text


def test_red_a_pre_test_step_with_no_piece(green):
    tree, out = green
    (out / "pg02.json").unlink()
    rc, text = judge(tree, out)
    assert rc == 1 and "pre-test step 'step-b' of scripts/pip_suite_gate.sh has no piece" in text, text


@pytest.mark.parametrize("where", ["PIP_GATE_MODE=FULL\n{", 'PYTEST_PATHS="${PIP_GATE_PYTEST_PATHS'])
def test_a_step_added_before_the_pytest_line_joins_a_piece_and_its_failure_is_red(tree, tmp_path, where):
    """Before or after the end of the preparation: the last gate piece runs it, no edit of the matrix needed."""
    _with_gate(tree, where, 'gate step-c "$VPY" -c "import sys; sys.exit(3)"\n' + where, "a failing step")
    out = tmp_path / "rec"
    run_all(tree, out)
    assert pieces_of(out)["pg02"]["steps"] == ["step-b", "step-c"]
    rc, text = judge(tree, out)
    assert rc == 1 and "RED pg02: pre-test step 'step-c' exited 3" in text and text.count("PIP-SHARDS: RED") == 1, text


def test_red_a_step_or_a_whole_run_check_added_to_the_script_later(green):
    tree, out = green
    _with_gate(tree, "PIP_GATE_MODE=FULL\n{", 'gate step-c "$VPY" -c "print(3)"\nPIP_GATE_MODE=FULL\n{', "a new step")
    rc, text = judge(tree, out)
    assert rc == 1 and "pre-test step 'step-c' of scripts/pip_suite_gate.sh has no piece" in text, text
    _with_gate(tree, "#POST-PYTEST", 'grep -q "NEW-WHOLE-RUN-CHECK: OK" "$PIP_GATE_LOG" || PYTEST_RC=1', "post check")
    rc, text = judge(tree, out)
    assert rc == 1 and "after its pytest line, is not modelled" in text and "NEW-WHOLE-RUN-CHECK" in text, text


def test_red_a_prerequisite_failure_in_the_gates_own_preparation(tree, tmp_path):
    out = tmp_path / "rec"
    run_all(tree, out, PIP_SHARD_TEST_PREREQ_FAIL="1")
    rc, text = judge(tree, out)
    assert rc == 1 and "RED ps01: prerequisite failed: line 23 rc 1" in text, text
    r = run(tree, ["--cut-only"], tmp_path / "judge", PIP_SHARD_TEST_PREREQ_FAIL="1")
    assert r.returncode == 1 and "cut only: RED prerequisite failed" in r.stdout, r.stdout + r.stderr


# ------------------------------------------------------------------------------------------------------------- skips
def test_red_a_skip_not_on_the_list(tree, tmp_path):
    out = tmp_path / "rec"
    run_all(tree, out, PIP_SHARD_TEST_SKIP="1")
    rc, text = judge(tree, out)
    assert rc == 1 and "(skips): unlisted skip: tests/pythscribe/test_skip.py::test_maybe_unlisted" in text, text


def test_red_skipped_outcome_without_its_skip_record(green):
    tree, out = green
    for p in out.glob("ps*.json"):
        reseal(p, lambda r: r.update(skips=[s for s in r["skips"] if "test_listed" not in s["nodeid"]]))
    rc, text = judge(tree, out)
    assert rc == 1 and "test_skip.py::test_listed is recorded skipped, but the piece's skip record has no entry" in text, text


def test_red_a_gate_whose_environment_names_no_skip_list(tree, tmp_path):
    _with_gate(tree, 'export PYTHSCRIBE_SKIP_ALLOWLIST="$(_nativepath "$ROOT/tests/pythscribe/skip_allowlist.json")"', ":",
               "no list")
    out = tmp_path / "rec"
    run_all(tree, out)
    rc, text = judge(tree, out)
    assert rc == 1 and "(skips): the gate's environment names no skip list" in text, text


@pytest.mark.parametrize("phase", ["setup", "call", "teardown"])
def test_red_a_skip_in_any_phase_is_a_skipped_test(tree, tmp_path, phase):
    lines = {p: f"    {'pytest.skip(' + repr('in ' + p) + ')' if p == phase else 'pass'}\n" for p in ("setup", "call", "teardown")}
    unit = "tests/pythscribe/test_phase.py::test_it"
    later_commit(tree, {"tests/pythscribe/test_phase.py": "import pytest\n@pytest.fixture\ndef held():\n" + lines["setup"]
                        + "    yield\n" + lines["teardown"] + "def test_it(held):\n" + lines["call"]}, phase)
    out = tmp_path / "rec"
    run_all(tree, out)
    got = [it["outcomes"][unit] for p in out.glob("ps*.json") for it in json.loads(p.read_text())["items"] if unit in it["outcomes"]]
    rc, text = judge(tree, out)
    assert got == ["skipped"] and rc == 1 and f"unlisted skip: {unit} ({phase}): in {phase}" in text, (got, text)


REGEX_GUARD = '''REGEX_DIR = (HERE / "regex")
TOOLCHAIN_SKIPS = ("tests/pythscribe/regex/test_r.py::test_rebuild",)
TOOLCHAIN_REASON = "pinned toolchain absent ("
'''


@pytest.mark.parametrize("name,reason,ok", [("test_rebuild", "pinned toolchain absent (x)", True),
                                            ("test_rebuild", "another reason", False),
                                            ("test_other", "pinned toolchain absent (x)", False)])
def test_a_regex_skip_is_red_but_for_the_guards_own_table(tree, tmp_path, name, reason, ok):
    """All three are ON the skip list, so only the regex directory's own rule can refuse one."""
    row = {"nodeid": f"tests/pythscribe/regex/test_r.py::{name}", "when": "call", "reason": reason}
    later_commit(tree, {
        "tests/pythscribe/_collection_guard.py": REGEX_GUARD,
        "tests/pythscribe/regex/test_r.py": f"import pytest\ndef {name}():\n    pytest.skip({reason!r})\n",
        "tests/pythscribe/skip_allowlist.json": json.dumps({"platforms": {p: [*rows, row] for p, rows in ALLOW["platforms"].items()}})},
        "a regex test that skips")
    out = tmp_path / "rec"
    run_all(tree, out)
    rc, text = judge(tree, out)
    assert rc == (0 if ok else 1) and (f"(c-12): {row['nodeid']} was skipped at run time" in text) is not ok, text


def test_red_an_xfail_of_the_pieces_environment_only(tree, tmp_path):
    """An xfail is judged against the checker's own collection."""
    later_commit(tree, {"tests/pythscribe/test_xf.py":
        "import os, pytest\n@pytest.mark.xfail(condition=os.environ.get('PIP_SHARD_TEST_XFAIL') == '1', reason='env')\n"
        "def test_xfail_if():\n    assert os.environ.get('PIP_SHARD_TEST_XFAIL') != '1'\n"
        "@pytest.mark.xfail(reason='always', strict=True)\ndef test_xfail_always():\n    assert False\n"}, "xfail")
    out = tmp_path / "rec"
    run_all(tree, out)
    rc, text = judge(tree, out)
    assert rc == 0, text                    # the unconditional xfail is accepted
    out2 = tmp_path / "second/rec"
    run_all(tree, out2, PIP_SHARD_TEST_XFAIL="1")
    rc, text = judge(tree, out2)
    assert rc == 1 and "test_xf.py::test_xfail_if xfailed, but this tree's own collection" in text, text


# --------------------------------------------------------------------------------------- one result, from one run each
def test_red_two_pieces_disagree_on_one_test(green):
    tree, out = green
    unit = "tests/pythscribe/test_a.py::test_a1"
    holder = next(p.stem for p in out.glob("ps*.json") if unit in p.read_text(encoding="utf-8"))
    for other in ("failed", "skipped"):
        reseal(out / "pg01.json", lambda r: r.update(items=[{"file": "tests/pythscribe/test_a.py", "finished": True, "rc": 0,
                                                             "outcomes": {unit: other}}]))
        rc, text = judge(tree, out)
        assert rc == 1 and f"(complementarity): {unit}: pieces disagree: pg01 {other}, {holder} passed" in text, text


def test_red_a_test_that_fails_once_is_not_run_again(tree, tmp_path):
    """It would pass a second time; the sequential gate would not give it one."""
    log = tmp_path / "runs"
    later_commit(tree, {"tests/pythscribe/test_flaky.py":
        "import os\ndef test_flaky():\n    p = os.environ.get('PIP_SHARD_TEST_LOG')\n    if p:\n"
        "        with open(p, 'a') as f: f.write('x')\n        assert os.path.getsize(p) > 1, 'first run'\n"}, "flaky")
    out = tmp_path / "rec"
    run_all(tree, out, PIP_SHARD_TEST_LOG=str(log))
    rc, text = judge(tree, out)
    assert log.read_text() == "x" and rc == 1 and "test_flaky.py::test_flaky failed" in text, text


def test_the_files_of_a_piece_never_run_beside_each_other(tree, tmp_path):
    log = tmp_path / "log"
    later_commit(tree, {f"tests/pythscribe/test_c{i}.py":
        "import os, time\ndef test_c():\n    p = os.environ.get('PIP_SHARD_TEST_LOG')\n    for w in ('in', 'out') if p else ():\n"
        "        with open(p, 'a') as f: f.write(w + ' ')\n        time.sleep(0.5)\n" for i in range(4)}, "four files")
    r = run(tree, ["--fail-on-red", "--piece", "ps01"], tmp_path / "rec", {**INPUTS, "pip_pieces": 1}, PIP_SHARD_TEST_LOG=str(log))
    assert r.returncode == 0 and log.read_text().split() == ["in", "out"] * 4, r.stdout + r.stderr


# ------------------------------------------------------------------------------------------------------- the floor leg
@pytest.mark.parametrize("env, ignore, says", [
    pytest.param({}, True, "(floor-leg): the FULL mode requires the floor leg", id="its file is ignored"),
    pytest.param({"PIP_SHARD_TEST_FLOOR_RED": "1"}, False, "the floor leg's session guard did not report GREEN (RED)", id="its guard is RED"),
    pytest.param({"PIP_SHARD_TEST_FLOOR_SKIP": "1"}, False, "the floor leg's runner skipped (it must run and pass)", id="it skips")])
def test_red_floor_leg(tree, tmp_path, env, ignore, says):
    inputs = dict(INPUTS)
    if ignore:
        later_commit(tree, {"tests/pythscribe/conftest.py": "collect_ignore = ['data_engine/test_floor_leg.py']\n"}, "ignore it")
        inputs["own"] = {}
    out = tmp_path / "rec"
    run_all(tree, out, inputs, **env)
    rc, text = judge(tree, out)
    assert rc == 1 and says in text, text


# ------------------------------------------------------------------ the ids of the cut are the gate's own collection
BY_ENVIRONMENT = '''import json, os, pathlib, pytest, sys
def note(when):
    with open(pathlib.Path(__file__).resolve().parents[3] / "seen.jsonl", "a") as f:
        f.write(json.dumps([when, dict(os.environ), sys.path]) + "\\n")
note("read")
NAMES = ["PYTHSCRIBE_PYTHS_TEST_FAULTS", "PYTHSCRIBE_FLOOR_REQUIRED", "PYTHSCRIBE_SKIP_ALLOWLIST", "PYTHSCRIBE_TWO_HOST_TARGET",
         "PYTHSCRIBE_REQUIRE_ORACLE", "PLANTED_FIRST", "PLANTED_SECOND", "PLANTED_BY_A_FILE", "VPY", "VENV", "TF_BIN"]
@pytest.mark.parametrize("name", [n for n in NAMES if os.environ.get(n)])
def test_by_name(name): pass
if os.path.exists(os.environ.get("PYTHSCRIBE_TWO_HOST_MARKERS", "")):
    def test_only_with_the_marker_file(): note("run")
if os.environ.get("PYTHS_GATE_SITE"):
    def test_only_under_the_gates_own_wrapper(): pass
'''


def whole_gate(tree: Path) -> tuple[set, dict]:
    """The gate script itself, unchanged and run whole: (the units its pytest line ran, what test_env.py saw when it was
    read and when it ran). Its last act, the check of the receipts against the registry, has no registry here: red."""
    seen = tree.parent / "seen.jsonl"
    seen.unlink(missing_ok=True)
    r = sh(shutil.which("bash"), "scripts/pip_suite_gate.sh", cwd=tree, env={**os.environ, "PIP_GATE_PYTHON": sys.executable},
           check=False)
    assert r.returncode == 1 and "exited 0 but its receipts do NOT prove" in r.stderr, r.stdout + r.stderr
    return set(re.findall(r"^(tests/\S+) (?:PASSED|SKIPPED)", r.stdout, re.M)), sightings(seen)


def sightings(seen: Path) -> dict:
    out: dict = {"read": [], "run": []}
    for when, env, path in map(json.loads, seen.read_text(encoding="utf-8").splitlines()):
        assert str(RUN.parent) not in path, "a test could import the runner's neighbours by name; in the gate it cannot"
        out[when].append(env)
    seen.unlink()
    return out


def differ(a: dict, b: dict) -> list[str]:
    """The names whose values differ (or that only one side has) and that may not."""
    return sorted(k for k in {*a, *b} if a.get(k) != b.get(k) and k not in RUNNER.MAY_DIFFER)


def test_the_cut_is_made_from_what_the_sequential_gate_collects(tree, tmp_path):
    """Tests that exist only under what the gate has set or made by its pytest line, however it did so: the second name
    of one `export`, a name from a sourced file, a file that is there, a name that only the library's `gate` gives to the
    command it wraps. The gate script itself, run whole with the real `gate`, says what its pytest line runs; the cut,
    every piece and the verdict hold exactly that. And what a test can see is the same: every name and value."""
    later_commit(tree, {"tests/pythscribe/test_env.py": BY_ENVIRONMENT, "scripts/more.sh": "export PLANTED_BY_A_FILE=1\n"}, "tests")
    _with_gate(tree, 'banner "scaffolder payload (stub)"', 'export PLANTED_FIRST=1 PLANTED_SECOND=1\nsource scripts/more.sh\n'
               'banner "scaffolder payload (stub)"', "exports")
    whole, saw = whole_gate(tree)
    unit = "tests/pythscribe/test_env.py::"
    assert {f"{unit}test_by_name[{n}]" for n in ("PYTHSCRIBE_FLOOR_REQUIRED", "PYTHSCRIBE_SKIP_ALLOWLIST", "PLANTED_SECOND",
            "PLANTED_BY_A_FILE", "PYTHSCRIBE_PYTHS_TEST_FAULTS")} | {unit + "test_only_with_the_marker_file",
            unit + "test_only_under_the_gates_own_wrapper"} <= whole, whole
    assert not [u for u in whole if "[VPY]" in u or "[VENV]" in u], "the gate does not export these"
    out = tmp_path / "rec"
    run_all(tree, out)
    assert set(json.loads((tmp_path / "judge/cut.json").read_text(encoding="utf-8"))["ids"]) == whole
    ran = {u for p in out.glob("p*.json") for it in json.loads(p.read_text(encoding="utf-8"))["items"] for u in it["outcomes"]}
    assert ran == whole
    rc, text = judge(tree, out)
    assert rc == 0, text

    here = sightings(tmp_path / "seen.jsonl")       # 5 pieces and the judging machine read it, one piece runs it
    assert (len(saw["read"]), len(saw["run"]), len(here["read"]), len(here["run"])) == (1, 1, 7, 1)
    for when in here:
        assert [differ(saw[when][0], e) for e in here[when]] == [[]] * len(here[when]), when
    assert saw["read"][0]["PYTHS_GATE_SITE"].startswith("scripts/pip_suite_gate.sh:")

    lib = tree / "scripts/gate_lib.sh"              # control: the wrapper gives one side a name more
    lib.write_text(lib.read_text(encoding="utf-8").replace(' PYTHS_GATE_SITE="$site" ', ' PLANTED=1 PYTHS_GATE_SITE="$site" '),
                   encoding="utf-8", newline="\n")
    _, planted = whole_gate(tree)
    assert [differ(planted[when][0], e) for when in here for e in here[when]] == [["PLANTED"]] * 8


def test_red_a_step_that_runs_another_gate_driver(tree, tmp_path):
    """Its inner receipts are verified by the run that called it; a piece has no such run, so it cannot be green."""
    later_commit(tree, {"scripts/inner.sh": 'source "$(dirname "$0")/gate_lib.sh"; gate_run_enter "$@"\ntrue\n'}, "a driver")
    _with_gate(tree, '''gate step-a "$VPY" -c "print('step a')"''', "gate step-a bash scripts/inner.sh", "a step runs it")
    r = run(tree, ["--fail-on-red", "--piece", "pg01"], tmp_path / "rec")
    why = json.loads((tmp_path / "rec/pg01.json").read_text(encoding="utf-8"))["steps"][0]["tail"]
    assert r.returncode == 1 and "RED step step-a exited 97" in r.stdout and "another gate driver" in why[0], r.stdout


def test_the_real_gates_own_lines_up_to_its_pytest_command_run_in_a_piece(tree, tmp_path):
    """The small gate with the shipped script's lines from the end of its preparation to its pytest command, word for
    word: a piece runs them, narrows nothing, and the set is accepted."""
    s = C.load_script(REPO)
    lines = s.text.splitlines()
    real = "\n".join(lines[lines.index(C.CUT_LINE): s.pytest_end])
    tail = '2>&1 | tee "$PIP_GATE_LOG"\n'
    assert real.endswith(tail.rstrip()) and "-p tools.two_host_selection" in real
    small = GATE[GATE.index("PIP_GATE_MODE=FULL\n"): GATE.index(tail) + len(tail)]
    shutil.copy(REPO / "tools/two_host_selection.py", tree / "tools/two_host_selection.py")
    later_commit(tree, {"tests/assurance/test_z.py": "def test_z(): pass\n"}, "the gate's second path")
    _with_gate(tree, small, real + "\n", "the real lines")
    out = tmp_path / "rec"
    run_all(tree, out, PYTEST_ADDOPTS="-k nothing", PIP_GATE_PYTEST_ARGS="-k nothing")
    rc, text = judge(tree, out)
    assert rc == 0 and "tests/assurance/test_z.py::test_z" in (tmp_path / "judge/cut.json").read_text(encoding="utf-8"), text
    r = run(tree, ["--fail-on-red", "--piece", "ps01"], tmp_path / "again/rec", **{SWITCH: "1"})
    assert r.returncode == 1 and "rc 2: exit 2" in r.stdout, r.stdout       # the gate's own refusal is recorded


def test_red_a_collection_that_is_edited_missing_or_not_the_cuts(green):
    tree, out = green
    f = out.parent / "judge/collection.json"
    kept = f.read_text(encoding="utf-8")

    def shorter(col):
        col["units"] = col["units"][1:]
    c = json.loads(kept)
    shorter(c)
    f.write_text(json.dumps(c), encoding="utf-8")
    rc, text = judge(tree, out)
    assert rc == 1 and "(collection): digest mismatch" in text, text
    reseal(f, shorter)
    rc, text = judge(tree, out)
    assert rc == 1 and "(cut): it was not made from this collection" in text, text
    f.unlink()
    rc, text = judge(tree, out)
    assert rc == 1 and "(collection): " in text and "does not parse" in text, text


def test_red_a_piece_that_collected_and_cut_something_else(tree, tmp_path):
    """One leg's machine collects a unit more: its cut is another one, and the RED line says what differs."""
    later_commit(tree, {"tests/pythscribe/test_here.py":
        "import os, pytest\n@pytest.mark.parametrize('w', ['common'] + (['only-there'] if "
        "os.environ.get('PIP_SHARD_TEST_HERE') == '1' else []))\ndef test_where(w): pass\n"}, "a machine-dependent parameter")
    out = tmp_path / "rec"
    run_all(tree, out)
    assert run(tree, ["--piece", "pg02"], out, PIP_SHARD_TEST_HERE="1").returncode == 0
    rc, text = judge(tree, out)
    assert rc == 1 and re.search(r"RED pg02: ran from another cut .*1 unit\(s\) only there: .*only-there", text), text


def test_a_tree_that_does_not_collect_gives_no_cut(tree, tmp_path):
    later_commit(tree, {"tests/pythscribe/test_broken.py": "import nothing_of_this_name\n"}, "broken")
    r = run(tree, ["--fail-on-red", "--piece", "ps01"], tmp_path / "rec")
    assert r.returncode == 1 and "RED collection on this tree exited" in r.stdout and "nothing_of_this_name" in r.stdout, r.stdout
    r = run(tree, ["--cut-only"], tmp_path / "judge")
    assert r.returncode == 1 and not (tmp_path / "judge/cut.json").exists(), r.stdout


# -------------------------------------------------------------------------------------------------- the cut itself
def test_the_piece_ids_do_not_change_with_the_tree(tree, tmp_path):
    later_commit(tree, {"tests/pythscribe/test_new.py": "def test_new(): pass\n"}, "a file")
    prepare(tree, tmp_path / "rec")
    pieces = pieces_of(tmp_path / "rec")
    assert sorted(pieces) == sorted(C.piece_ids(INPUTS))
    assert sum(it["file"].endswith("test_new.py") for s in pieces.values() for it in s.get("items", [])) == 1, pieces


def test_the_cut_refuses_an_item_that_cannot_be_green(tree, tmp_path):
    """An estimate over its item's limit (x the margin) is refused by the cut, with the item named."""
    r = run(tree, ["--cut-only"], tmp_path / "judge", {**INPUTS, "estimates": {FLOOR_FILE: 400}})
    assert r.returncode == 1 and "REFUSED: cannot give a green piece" in r.stdout and "test_floor_leg.py" in r.stdout, r.stdout
    assert not (tmp_path / "judge/cut.json").exists()


def test_a_red_piece_fails_its_own_job_and_still_writes_its_record(tree, tmp_path):
    out = tmp_path / "rec"
    codes = {}
    for pid in ("ps01", "ps02"):
        r = run(tree, ["--fail-on-red", "--piece", pid], out, PIP_SHARD_TEST_FAIL="1")
        codes[pid] = r.returncode
        assert (out / f"{pid}.json").is_file()
        assert ("RED tests/pythscribe/test_a.py exited 1: tests/pythscribe/test_a.py::test_maybe_fails" in r.stdout) \
            is (r.returncode == 1), r.stdout
    assert sorted(codes.values()) == [0, 1], codes


def test_the_committed_inputs_name_only_files_of_this_tree():
    inp = C.load_inputs(REPO / "scripts/pip_shard_inputs.json")
    named = [*inp["estimates"], *inp["slices"], *inp["own"]]
    assert [f for f in named if not (REPO / f).is_file()] == [] and not set(inp["slices"]) & set(inp["estimates"])
    s = C.load_script(REPO)
    grouped = [x for g in inp["gate_groups"] for x in g]
    assert sorted(grouped) == sorted(s.steps) and set(inp["env_steps"]) <= set(s.steps)


def test_the_committed_cut_uses_every_piece_and_starts_with_the_longest_item():
    inp = C.load_inputs(REPO / "scripts/pip_shard_inputs.json")
    ids = [f"{f}::t{i}" for f in [*inp["estimates"], *inp["slices"], *inp["own"]] for i in range(8)]
    pieces = C.make_cut(REPO, ids, [], inp, C.load_script(REPO).steps)["pieces"]
    assert sorted(pieces) == sorted(C.piece_ids(inp))
    for s in pieces.values():
        ests = [it["est"] for it in s.get("items", [])]
        assert ests == sorted(ests, reverse=True) and (ests or s["steps"])
        assert all(it["est"] * C.TIMEOUT_MARGIN <= it["timeout"] for it in s.get("items", []))


def test_the_real_gate_parses_and_no_line_after_its_pytest_line_is_unmodelled(tmp_path):
    s = C.load_script(REPO)
    assert "pip-suite-pytest" not in s.steps and "evidence-gate" in s.steps and "web-parity-lib" in s.steps
    assert not any("FAST" in x for x in s.sections) and len(s.sections) >= 8 and s.unmodelled == [], s.unmodelled
    assert s.two_host and len(s.required_markers()) == 1 + len(s.two_host["legs"]) * len(s.two_host["kernels"])
    copy = RUNNER.build_copy(REPO, s, s.steps, tmp_path).read_text(encoding="utf-8").splitlines()
    assert copy[-1] == "exit 0" and copy[-2] == s.text.splitlines()[s.pytest_end - 1] and "| tee" in copy[-2]
    assert sh(shutil.which("bash"), "-n", str(tmp_path / "gate/scripts/pip_suite_gate.sh"), check=False).returncode == 0


def test_the_newest_attempt_of_each_piece_is_judged(tmp_path):
    """"Re-run failed jobs" keeps the first attempt's artifacts: attempt 10 of a piece beats 9 and 1."""
    art = tmp_path / "artifacts"
    for piece, n in (("ps01", 1), ("ps01", 9), ("ps01", 10), ("ps02", 1)):
        d = art / f"pip-record-{piece}-attempt-{n}"
        (d / "cuts").mkdir(parents=True)
        (d / f"{piece}.json").write_text(str(n))
        (d / "cuts" / f"{piece}.json").write_text(str(n))
    (art / "pip-log-ps02-attempt-2").mkdir()
    r = sh(sys.executable, str(CHECK), "newest", "--artifacts", str(art), "--out", str(tmp_path / "rec"))
    assert "ps01: attempt 10" in r.stdout and "ps02: attempt 1" in r.stdout, r.stdout
    assert sorted(p.name for p in (tmp_path / "rec").glob("*.json")) == ["ps01.json", "ps02.json"]
    assert (tmp_path / "rec/ps01.json").read_text() == (tmp_path / "rec/cuts/ps01.json").read_text() == "10"


# ------------------------------------------------------------------------- whose record: commit, workflow run, attempt
def test_red_records_of_another_commit_or_platform(green):
    tree, out = green
    for p in out.glob("p*.json"):
        reseal(p, lambda r: r.update(platform="otheros"))
    rc, text = judge(tree, out)
    assert rc == 1 and text.count("ran on platform otheros, this check is on") == 5, text
    was = C.commit_id(tree)
    sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "same tree", cwd=tree)
    rc, text = judge(tree, out)
    assert rc == 1 and text.count(f"ran on commit {was}, this check is on {C.commit_id(tree)}") == 5, text


def test_red_a_checkout_of_another_commit_than_the_runs(tree, tmp_path):
    """The run is for commit A; its jobs check out B (`ref: main`, and main has moved). Every piece refuses, and so do
    the judging machine and the verdict, even over records that agree with each other."""
    a = C.commit_id(tree)
    later_commit(tree, {"README": "B\n"}, "B")
    b = C.commit_id(tree)
    out = tmp_path / "rec"
    says = f"the checkout is commit {b}, but this workflow run is for commit "
    for what in (["--piece", "ps01"], ["--cut-only"]):
        for env, whose in (({"GITHUB_SHA": a}, a), ({"GITHUB_RUN_ID": "7"}, "unknown")):
            r = run(tree, what, out, **env)
            assert r.returncode == 1 and says + whose in r.stderr and not list(out.glob("*.json")), r.stdout + r.stderr
    on_b = {"GITHUB_RUN_ID": "7", "GITHUB_SHA": b}
    run_all(tree, out, judge_env=on_b, **on_b)
    rc, text = judge(tree, out, None, "--legs", _legs(out), **on_b)
    assert rc == 0, text
    rc, text = judge(tree, out, None, "--legs", _legs(out), GITHUB_RUN_ID="7", GITHUB_SHA=a)
    assert rc == 1 and f"(commit): {says}{a}" in text and text.count(f"ran on event_commit {b}") == 5, text


def _legs(records: Path, result="success", **writers) -> str:
    """The workflow's `needs.<pieces job>` object: the writer id each leg's latest attempt handed over."""
    outs = {p.stem: json.loads(p.read_text(encoding="utf-8"))["writer"] for p in records.glob("p*.json")}
    return json.dumps({"result": result, "outputs": {k: v for k, v in {**outs, **writers}.items() if v is not None}})


def test_the_verdict_reads_only_what_this_runs_latest_successful_attempt_wrote(tree, tmp_path):
    """Run 7, twice for ps02: the second attempt's record is accepted, the first one's is not, whatever else is green."""
    out, github = tmp_path / "rec", tmp_path / "github_output"
    run7 = {"GITHUB_RUN_ID": "7", "GITHUB_SHA": C.commit_id(tree)}
    run_all(tree, out, judge_env=run7, GITHUB_OUTPUT=str(github), **run7)
    handed = dict(ln.split("=", 1) for ln in github.read_text(encoding="utf-8").splitlines())
    assert handed == json.loads(_legs(out))["outputs"] and sorted(handed) == sorted(C.piece_ids(INPUTS))

    def verdict(*legs, **env):
        return judge(tree, out, None, *(("--legs", *legs) if legs else ()), **{**run7, **env})
    rc, text = verdict(_legs(out))
    assert rc == 0, text
    # another run's records; a run's records without how its legs ended; a piece that failed or was cancelled
    rc, text = verdict(_legs(out), GITHUB_RUN_ID="8")
    assert rc == 1 and text.count("written in workflow run 7, this verdict is on run 8") == 5, text
    rc, text = verdict()
    assert rc == 1 and "(legs): records of a workflow run are judged with --legs" in text, text
    for result in ("failure", "cancelled", "skipped"):
        rc, text = verdict(_legs(out, result))
        assert rc == 1 and f"(legs): the pieces ended as '{result}', not 'success'" in text, text
    rc, text = verdict("{}")
    assert rc == 1 and "(legs): --legs must be" in text, text
    # the second attempt of ps02 wrote no record (or none was fetched): the first attempt's green one is still here
    rc, text = verdict(_legs(out, ps02="0" * 32))
    assert rc == 1 and f"ps02: written by {handed['ps02']}, the leg's latest attempt is {'0' * 32}" in text, text
    rc, text = verdict(_legs(out, ps02=None))
    assert rc == 1 and "ps02: written by" in text and "latest attempt is unknown" in text, text
    # the second attempt's own record
    assert run(tree, ["--piece", "ps02"], out, GITHUB_OUTPUT=str(github), **run7).returncode == 0
    again = dict(ln.split("=", 1) for ln in github.read_text(encoding="utf-8").splitlines())
    assert again["ps02"] != handed["ps02"]
    rc, text = verdict(json.dumps({"result": "success", "outputs": again}))
    assert rc == 0, text


def test_no_command_of_the_checker_passes_without_judging_records(green, tmp_path):
    tree, out = green
    (tmp_path / "empty").mkdir()
    for records in (tmp_path / "empty", tmp_path / "absent"):
        rc, text = judge(tree, records)
        assert rc == 1 and "(records): no piece record" in text and "PASS" not in text, text
    for extra in ("--help", "-h", "--version", "--rec"):
        rc, text = judge(tree, out, None, extra)
        assert rc == 2 and "PASS" not in text, (extra, text)
