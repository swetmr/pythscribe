"""Public CI runs the pip gate in pieces: what binds the workflow, the pieces and the release together.

ci.yml's `pip-pieces` legs each run one piece of scripts/pip_suite_gate.sh, its `pip-gate` job judges them, and
scripts/require_ci_success.py lets a release publish only when every leg and the verdict are green at that commit. Each
control changes ONE thing in a copy of the real workflow (or of a run's job list) and must be RED. That the checker
itself goes RED on a missing, stale, edited or incomplete record is tests/pip_shards/test_pip_shard_check.py.
"""
from __future__ import annotations

import gzip
import json
import re
import shlex
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import gate_registry as G  # noqa: E402
import pip_shard_check as C  # noqa: E402
import provision_oracles as P  # noqa: E402
import require_ci_success as R  # noqa: E402

CI = REPO / ".github/workflows/ci.yml"
VERDICT = "scripts/pip_shard_check.py check"
INPUTS = C.load_inputs(R.PIP_SHARD_INPUTS)
PIECES = C.piece_ids(INPUTS)


def _machine(job: dict) -> list[dict]:
    """The steps that make a job's machine: everything before its first use of the shard runner, less the Lean steps
    (only the test pieces compare with Lean)."""
    steps = job["steps"]
    first = next(i for i, s in enumerate(steps) if "pip_shard_run.py" in s.get("run", ""))
    return [s for s in steps[:first] if "Lean" not in s.get("name", "")]


def _edited(tmp_path: Path, edit) -> Path:
    doc = yaml.safe_load(CI.read_text(encoding="utf-8"))
    edit(doc["jobs"])
    p = tmp_path / "ci.yml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return p


def test_the_real_workflow_runs_every_piece_and_requires_it():
    assert R.binding_problems() == []
    assert {f"pip gate piece ({p})" for p in PIECES} | {"pythscribe pip gate"} <= R.REQUIRED_CI_JOBS
    live, neutered, _ = G._yaml_gate_steps(CI.read_text(encoding="utf-8"), VERDICT)
    assert live == ["job pip-gate step 'pip gate verdict'"] and not neutered, (live, neutered)


def test_the_verdict_runs_on_the_machine_the_pieces_run_on():
    """The skip list names one C library and one Python by exact reason, and the verdict compares its own collection
    with the pieces': both jobs prepare the same machine."""
    jobs = yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]
    a, b = jobs["pip-pieces"], jobs["pip-gate"]
    setup = [_machine(j) for j in (a, b)]
    assert a["runs-on"] == b["runs-on"] == "ubuntu-24.04" and setup[0] == setup[1], setup
    assert b["needs"] == "pip-pieces"


def test_the_pieces_run_on_the_recorded_cpython_build():
    """Tests hold this host to records of ONE Linux build of CPython 3.14.7 and skip, or answer other NaN bits, on
    another build. The jobs take that build from the pinned provisioner, never the runner image's or setup-python's."""
    text = CI.read_text(encoding="utf-8")
    jobs = yaml.safe_load(text)["jobs"]
    for j in ("pip-pieces", "pip-gate"):
        steps = _machine(jobs[j])
        assert not [s for s in steps if "setup-python" in s.get("uses", "")]
        assert [s for s in steps if "provision_oracles.py --venv \"$RUNNER_TEMP/base\" --only-cpython 3.14\n" in s.get("run", "")
                and "/oracles/cpython-3.14/bin\" >> \"$GITHUB_PATH\"" in s["run"]], j
    rec = json.loads(gzip.decompress((REPO / "tests/differential/generators/complex_ops_bits.records.json.gz").read_bytes()))
    assert rec["builds"]["linux"]["python"].startswith(P.CPYTHON_PINS["3.14"] + " (main, Sep 29 2026")
    assert P.PBS_RELEASE == "20260929"


@pytest.mark.parametrize("edit", [
    pytest.param(lambda m: m.remove("ps03"), id="a leg dropped"),
    pytest.param(lambda m: m.append(f"ps{INPUTS['pip_pieces'] + 1:02d}"), id="a leg added"),
    pytest.param(lambda m: m.append("ps03"), id="a leg twice"),
    pytest.param(lambda m: m.clear(), id="no leg")])
def test_control_matrix_and_inputs_that_differ_are_red(tmp_path, edit):
    p = _edited(tmp_path, lambda jobs: edit(jobs["pip-pieces"]["strategy"]["matrix"]["piece"]))
    assert any("every piece needs exactly one leg" in x for x in R.pip_piece_problems(p))
    assert any("every piece needs exactly one leg" in x for x in R.binding_problems(p))


@pytest.mark.parametrize("n", [INPUTS["pip_pieces"] - 1, INPUTS["pip_pieces"] + 1])
def test_control_the_count_changed_without_the_matrix_is_red(tmp_path, n):
    f = tmp_path / "inputs.json"
    f.write_text(json.dumps({**INPUTS, "pip_pieces": n}), encoding="utf-8")
    assert R.pip_piece_problems(CI, f), n


@pytest.mark.parametrize("job", ["pip-pieces", "pip-gate"])
def test_control_a_job_dropped_from_the_workflow_is_red(tmp_path, job):
    p = _edited(tmp_path, lambda jobs: jobs.pop(job))
    assert any(f"KEY {job!r}" in x for x in R.binding_problems(p))


@pytest.mark.parametrize("name", ["pythscribe pip gate", "pip gate piece (pa01)"])
def test_control_a_job_dropped_from_the_required_set_is_red(monkeypatch, name):
    monkeypatch.setattr(R, "REQUIRED_CI_JOBS", R.REQUIRED_CI_JOBS - {name})
    assert any(repr(name) in x and "NOT in REQUIRED_CI_JOBS" in x for x in R.binding_problems())


@pytest.mark.parametrize("name", ["pythscribe pip gate", "pip gate piece (ps01)"])
@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "skipped", None])
def test_control_a_piece_or_verdict_that_is_not_green_blocks_the_release(name, conclusion):
    green = [{"name": n, "conclusion": "success", "run_attempt": 1} for n in R.REQUIRED_CI_JOBS]
    assert R.required_job_problems(green) == []
    bad = [{**j, "conclusion": conclusion} if j["name"] == name else j for j in green]
    assert any(name in x for x in R.required_job_problems(bad))
    assert any(name in x and "did not run" in x for x in R.required_job_problems([j for j in green if j["name"] != name]))


def _verdict_step(jobs):
    return next(s for s in jobs["pip-gate"]["steps"] if VERDICT in str(s.get("run")))


@pytest.mark.parametrize("edit", [
    pytest.param(lambda s: s.update(run="echo PIP-SHARDS: PASS"), id="not the checker"),
    pytest.param(lambda s: s.update({"continue-on-error": True}), id="continue-on-error"),
    pytest.param(lambda s: s.update({"if": False}), id="if false")])
def test_control_a_verdict_step_that_does_not_judge_is_red(tmp_path, edit):
    """What gate_registry's rule for the pip-suite row reads: no live step runs the checker."""
    p = _edited(tmp_path, lambda jobs: edit(_verdict_step(jobs)))
    assert G._yaml_gate_steps(p.read_text(encoding="utf-8"), VERDICT)[0] == []


# The steps whose exit is the job's answer, by their WHOLE command: per job, every command that names a shard script.
RUNS = {
    "pip-pieces": [
        'python scripts/pip_shard_run.py --tree . --inputs scripts/pip_shard_inputs.json --piece ${{ matrix.piece }} '
        '--python python --fail-on-red --out "$RUNNER_TEMP/record" --scratch "$RUNNER_TEMP/scratch"'],
    "pip-gate": [
        'python scripts/pip_shard_run.py --tree . --inputs scripts/pip_shard_inputs.json --cut-only --python python '
        '--out "$RUNNER_TEMP/cut" --scratch "$RUNNER_TEMP/scratch"',
        'python scripts/pip_shard_check.py newest --artifacts "$RUNNER_TEMP/artifacts" --out "$RUNNER_TEMP/records"',
        'python scripts/pip_shard_check.py check --tree . --records "$RUNNER_TEMP/records" --cut "$RUNNER_TEMP/cut/cut.json" '
        '--collection "$RUNNER_TEMP/cut/collection.json" --legs "$LEGS"']}
STEP_KEYS = {"name", "id", "env", "run"}
JOB_KEYS = {"name", "needs", "if", "runs-on", "timeout-minutes", "strategy", "outputs", "steps"}
SETTINGS = {"PIP_GATE_WITH_DEPS", "PIP_GATE_BROWSERS", "PIP_GATE_VENV_ORACLE", "LEGS"}
CONDITIONS = {"pip-pieces": None, "pip-gate": "${{ !cancelled() }}"}


def _gate_steps(doc: dict, job: str) -> list[dict]:
    return [s for s in doc["jobs"][job]["steps"] if "pip_shard" in str(s.get("run")) and "pytest" not in s["run"]]


def run_step_problems(doc: dict) -> list[str]:
    """Whatever lets a piece's run step or a step of the verdict not run, not judge, or not fail its job. The commands
    are held to their exact text and the keys to the few that are known to be harmless; anything else is a problem."""
    bad = [f"workflow defaults {doc['defaults']}"] if doc.get("defaults") is not None else []
    bad += [f"workflow env {k}" for k in doc.get("env") or {} if k.startswith(("PIP_", "PYTEST", "PYTHS", "LEGS", "BASH"))]
    for key, runs in RUNS.items():
        job, steps = doc["jobs"][key], _gate_steps(doc, key)
        bad += [f"{key}: job key `{k}`" for k in sorted(set(job) - JOB_KEYS)]
        if job.get("if") != CONDITIONS[key]:
            bad.append(f"{key}: job condition {job.get('if')!r}")
        if [s["run"].strip() for s in steps] != runs:
            bad.append(f"{key}: its commands are {[s['run'].strip() for s in steps]}, not {runs}")
        bad += [f"{key} step {s.get('name')!r}: key `{k}`" for s in steps for k in sorted(set(s) - STEP_KEYS)]
        bad += [f"{key} step {s.get('name')!r}: env {k}" for s in steps for k in sorted(set(s.get("env") or {}) - SETTINGS)]
        bad += [f"{key}: checkout with {w}" for w in _checkouts(job) if w != {"fetch-depth": 0, "persist-credentials": False}]
    pieces, verdict = doc["jobs"]["pip-pieces"], doc["jobs"]["pip-gate"]
    strategy = pieces.get("strategy") or {}
    if strategy.get("fail-fast") is not False or set(strategy.get("matrix") or {}) != {"piece"}:
        bad.append(f"pip-pieces: strategy {sorted(strategy)} with matrix {sorted(strategy.get('matrix') or {})}")
    if verdict.get("needs") != "pip-pieces":
        bad.append("pip-gate: does not wait for the pieces")
    if pieces.get("outputs") != {p: "${{ steps.piece.outputs.%s }}" % p for p in PIECES}:
        bad.append("pip-pieces: outputs are not one writer per piece")
    if [s.get("id") for s in _gate_steps(doc, "pip-pieces")] != ["piece"]:
        bad.append("pip-pieces: the step `piece` is not the one that runs the piece")
    legs = [(s.get("env") or {}).get("LEGS") for s in _gate_steps(doc, "pip-gate") if "--legs" in s["run"]]
    if legs != ["${{ toJSON(needs.pip-pieces) }}"]:
        bad.append(f"pip-gate: the verdict does not read the pieces' results: {legs}")
    return bad


def _checkouts(job: dict) -> list[dict]:
    return [s.get("with") or {} for s in job["steps"] if "actions/checkout" in str(s.get("uses"))]


def test_no_piece_and_no_verdict_can_be_skipped_or_fail_unseen():
    assert run_step_problems(yaml.safe_load(CI.read_text(encoding="utf-8"))) == []


STEP_EDITS = [
    pytest.param(lambda s: s.update(run=s["run"].rstrip() + " --help"), id="--help left on"),
    pytest.param(lambda s: s.update(run=s["run"].replace("--tree .", "--tree ..").replace("--artifacts", "--artefacts")), id="another argument"),
    pytest.param(lambda s: s.update({"if": "github.ref == 'refs/heads/none'"}), id="condition that is never true"),
    pytest.param(lambda s: s.update({"if": "always()"}), id="any condition"),
    pytest.param(lambda s: s.update({"if": "${{ false }}"}), id="false as an expression"),
    pytest.param(lambda s: s.update({"continue-on-error": True}), id="continue-on-error"),
    pytest.param(lambda s: s.update({"continue-on-error": "${{ 1 == 1 }}"}), id="continue-on-error as an expression"),
    pytest.param(lambda s: s.update(shell="bash {0} || true"), id="a shell that hides the exit"),
    pytest.param(lambda s: s.update(run=s["run"].rstrip() + " || true"), id="or true"),
    pytest.param(lambda s: s.update(run=s["run"].rstrip() + "||true"), id="or true, no spaces"),
    pytest.param(lambda s: s.update(run=s["run"].rstrip() + " | tee log"), id="pipe"),
    pytest.param(lambda s: s.update(run=s["run"].rstrip() + "; exit 0"), id="exit 0"),
    pytest.param(lambda s: s.update(run=s["run"].rstrip() + " &"), id="background"),
    pytest.param(lambda s: s.update(run="set +e\n" + s["run"].rstrip() + "\necho done\n"), id="set +e and another line"),
    pytest.param(lambda s: s.update(run="if false; then " + s["run"].rstrip() + "; fi"), id="shell condition"),
    pytest.param(lambda s: s.update(run="! " + s["run"]), id="negated"),
    pytest.param(lambda s: s.update(run="echo " + s["run"]), id="echo"),
    pytest.param(lambda s: s.setdefault("env", {}).update(PIP_GATE_PYTEST_ARGS="-k one"), id="narrowing setting"),
    pytest.param(lambda s: s.setdefault("env", {}).update(BASH_ENV="x"), id="shell start file")]


@pytest.mark.parametrize("job, n", [(j, i) for j, runs in RUNS.items() for i in range(len(runs))])
@pytest.mark.parametrize("edit", STEP_EDITS)
def test_control_a_gate_step_that_may_not_run_or_not_fail_is_red(edit, job, n):
    doc = yaml.safe_load(CI.read_text(encoding="utf-8"))
    edit(_gate_steps(doc, job)[n])
    assert run_step_problems(doc)


@pytest.mark.parametrize("command", [c for runs in RUNS.values() for c in runs])
def test_control_help_on_a_gate_command_is_an_error_not_a_pass(command):
    """The commands themselves refuse it, whatever a workflow says: no exit 0 without a piece run or records judged."""
    import subprocess
    words = [w.replace("${{ matrix.piece }}", "ps01") for w in shlex.split(command)[1:]]
    for extra in (["--help"], ["-h"]):
        for at in (1, 2, len(words)):
            r = subprocess.run([sys.executable, *words[:at], *extra, *words[at:]], cwd=REPO, capture_output=True, text=True)
            assert r.returncode == 2 and "PASS" not in r.stdout, (at, r.stdout, r.stderr)


@pytest.mark.parametrize("edit", [
    pytest.param(lambda d: d["jobs"]["pip-pieces"].update({"continue-on-error": True}), id="pieces may fail"),
    pytest.param(lambda d: [_checkouts(d["jobs"][j])[0].update(ref="main") for j in RUNS], id="another commit checked out"),
    pytest.param(lambda d: d["jobs"]["pip-gate"]["steps"].remove(_verdict_step(d["jobs"])), id="no verdict step"),
    pytest.param(lambda d: d["jobs"]["pip-pieces"].update({"if": "github.ref == 'x'"}), id="pieces under a condition"),
    pytest.param(lambda d: d["jobs"]["pip-gate"].update({"continue-on-error": True}), id="verdict may fail"),
    pytest.param(lambda d: d["jobs"]["pip-gate"].update({"if": "always() && github.ref == 'x'"}), id="verdict under a condition"),
    pytest.param(lambda d: d["jobs"]["pip-gate"].pop("needs"), id="verdict waits for nothing"),
    pytest.param(lambda d: d["jobs"]["pip-pieces"].update(defaults={"run": {"shell": "sh {0} || true"}}), id="job shell"),
    pytest.param(lambda d: d.update(defaults={"run": {"shell": "bash {0} || true"}}), id="workflow shell"),
    pytest.param(lambda d: d["jobs"]["pip-pieces"].update(env={"PIP_GATE_FAST": "1"}), id="job setting"),
    pytest.param(lambda d: (d.setdefault("env", {}) or {}).update(PIP_GATE_FAST="1"), id="workflow setting"),
    pytest.param(lambda d: d["jobs"]["pip-pieces"]["strategy"].update({"fail-fast": True}), id="fail-fast"),
    pytest.param(lambda d: d["jobs"]["pip-pieces"]["strategy"]["matrix"].update(exclude=[{"piece": "ps07"}]), id="matrix exclude"),
    pytest.param(lambda d: d["jobs"]["pip-pieces"]["outputs"].pop("ps07"), id="no writer of one piece"),
    pytest.param(lambda d: d["jobs"]["pip-pieces"]["outputs"].update(ps07="${{ steps.piece.outputs.ps06 }}"), id="another piece's writer"),
    pytest.param(lambda d: _verdict_step(d["jobs"])["env"].update(LEGS="{}"), id="results not read"),
    pytest.param(lambda d: _verdict_step(d["jobs"]).update(run=_verdict_step(d["jobs"])["run"].replace('--legs "$LEGS"', "")),
                 id="results not passed")])
def test_control_a_gate_job_that_may_not_run_or_not_fail_is_red(edit):
    doc = yaml.safe_load(CI.read_text(encoding="utf-8"))
    edit(doc)
    assert run_step_problems(doc)


GATE = REPO / "scripts/pip_suite_gate.sh"
PIECE_SETTINGS = {"PIP_GATE_BROWSERS": "chromium firefox webkit", "PIP_GATE_VENV_ORACLE": "1"}


def _setting_blocks(text: str) -> str:
    """The script's own lines that read the two settings, whole `if` blocks, in order."""
    lines, out = text.splitlines(), []
    for first in ('  if [ "${PIP_GATE_WITH_DEPS:-0}" = "1" ]; then', 'if [ "${PIP_GATE_VENV_ORACLE:-0}" = "1" ]; then'):
        assert lines.count(first) == 1, first
        i = lines.index(first)
        out += lines[i:lines.index(first[:len(first) - len(first.lstrip())] + "fi", i) + 1]
    return "\n".join(out) + "\n"


def _what_the_gate_does(blocks: str, **env) -> list[str]:
    import os
    import subprocess

    import gate_fault_injection as fi

    clean = {k: v for k, v in os.environ.items() if not k.startswith("PIP_GATE_") and k != "PYTHS_ORACLE_PYTHON"}
    script = 'set -euo pipefail\nVPY=echo\n_nativepath() { echo "$1"; }\n' + blocks + 'echo "oracle ${PYTHS_ORACLE_PYTHON-unset}"\n'
    r = subprocess.run([fi._real("bash"), "-c", script], env={**clean, **env}, capture_output=True, text=True, check=True)
    return r.stdout.splitlines()


def test_the_gate_script_without_the_pieces_settings_does_what_it_always_did():
    """scripts/release.sh and a hand run set neither: one browser, and no oracle chosen for the pytest line."""
    blocks = _setting_blocks(GATE.read_text(encoding="utf-8"))
    assert _what_the_gate_does(blocks) == ["-m playwright install chromium", "oracle unset"]
    assert _what_the_gate_does(blocks, PIP_GATE_WITH_DEPS="1") == ["-m playwright install --with-deps chromium", "oracle unset"]
    assert _what_the_gate_does(blocks, **PIECE_SETTINGS) == ["-m playwright install chromium firefox webkit", "oracle echo"]
    # CONTROLS: a setting that is on by default
    for a, b in (("PIP_GATE_BROWSERS:-chromium", "PIP_GATE_BROWSERS:-chromium firefox webkit"),
                 ("PIP_GATE_VENV_ORACLE:-0", "PIP_GATE_VENV_ORACLE:-1")):
        assert a in blocks and _what_the_gate_does(blocks.replace(a, b)) != ["-m playwright install chromium", "oracle unset"]


def test_every_setting_the_workflow_passes_is_named_in_the_scripts_header():
    header = GATE.read_text(encoding="utf-8").split("set -euo pipefail")[0]
    assert not [k for k in SETTINGS - {"LEGS"} if f"#   {k}" not in header]
    steps = [s for j in yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"].values() for s in j["steps"]
             if "pip_shard_run.py" in str(s.get("run"))]
    assert [s["env"] for s in steps] == [{"PIP_GATE_WITH_DEPS": "1", **PIECE_SETTINGS}] * 2


# ---------------------------------------------------------------------- what a test needs that Python does not install
# Everything the pip suite asks the machine for, and what gives it to a piece: a step of the piece's job (`job`), the
# gate script itself (`gate`), or the runner's image (`image`: the gate or the test fails by name without it). The
# comparison of a piece's environment with the whole gate's (tests/pip_shards) runs both on ONE machine, so it cannot see
# what that machine gives to both: this table is where such a need is named.
PREREQUISITES = {
    "node": ("job", "actions/setup-node@"),
    "npm": ("job", "actions/setup-node@"),
    "npm.cmd": ("job", "actions/setup-node@"),              # npm's name on Windows
    "require playwright": ("gate", 'export NODE_PATH="$(_nativepath "$VENV/node/node_modules")"'),
    "cargo": ("job", "dtolnay/rust-toolchain@"),
    "cargo build": ("job", "dtolnay/rust-toolchain@"),
    "cargo clippy": ("job", "'components': 'clippy, rustfmt'"),
    "rustfmt": ("job", "'components': 'clippy, rustfmt'"),
    "lake": ("job", "elan-init"),
    "pyths": ("gate", 'export PYTHSCRIBE_PYTHS="$BIN"'),
    "wasm-opt": ("gate", "provision_binaryen"),
    "java": ("image", "verify_chicory ||"),
    "javac": ("image", "verify_chicory ||"),
    "bash": ("image", None),
    "git": ("image", None),
    "tar": ("image", None),
    "gcc": ("image", None),
    "cc": ("image", None),
    "false": ("image", None),
    "py": ("image", None),                                  # Windows' launcher; elsewhere each reader has another way
}
NOT_NEEDED = {"cargo about": "a test hides it and expects the refusal; the one that needs it is on the release machine's list",
              "require evil": "text inside a planted package, never run"}
ASKED = re.compile(r'''which\(["']([\w.-]+)["']|\[["'](cargo)["'], ["']([a-z]+)["']|'''
                   r'''(?:require|createRequire\(import\.meta\.url\))\(["']([\w@/.-]+)["']\)''')


def asked(texts) -> set[str]:
    """The programs, cargo commands and Node packages the texts ask the machine for."""
    out = set()
    for m in (m for t in texts for m in ASKED.finditer(t)):
        program, cargo, command, package = m.groups()
        if package and (package.startswith(("node:", ".", "internal/")) or package in NODE_OWN):
            continue
        out.add(program or (f"cargo {command}" if cargo else f"require {package}"))
    return out


NODE_OWN = {"assert", "child_process", "crypto", "fs", "http", "module", "os", "path", "process", "url", "util", "vm"}


def _suite_texts() -> list[str]:
    files = [p for d in ("tests/pythscribe", "tests/assurance") for p in (REPO / d).rglob("*")
             if p.suffix in (".py", ".mjs", ".cjs", ".js") and p != Path(__file__).resolve() and "node_modules" not in p.parts]
    assert len(files) > 300
    return [p.read_text(encoding="utf-8") for p in files]


def prerequisite_problems(needs: set[str], doc: dict, gate: str) -> list[str]:
    job = "\n".join(map(str, _all_machine(doc["jobs"]["pip-pieces"])))
    live = "\n".join(ln for ln in gate.splitlines() if not ln.lstrip().startswith("#"))
    out = [f"{n}: a test asks for it and PREREQUISITES does not say what gives it to a piece" for n in
           sorted(needs - set(PREREQUISITES) - set(NOT_NEEDED))]
    for n, (where, text) in PREREQUISITES.items():
        if text and text not in (job if where == "job" else live):
            out.append(f"{n}: a piece has none: {text!r} is not in the {'job' if where == 'job' else 'gate script'}")
    return out


def _all_machine(job: dict) -> list[dict]:
    steps = job["steps"]
    return steps[:next(i for i, s in enumerate(steps) if "pip_shard_run.py" in s.get("run", ""))]


def test_everything_the_suite_asks_the_machine_for_is_given_to_a_piece():
    doc, gate, needs = yaml.safe_load(CI.read_text(encoding="utf-8")), GATE.read_text(encoding="utf-8"), asked(_suite_texts())
    assert prerequisite_problems(needs, doc, gate) == []
    # CONTROLS: the two needs the first run on GitHub lacked, and a new one
    begin, end = gate.index("# NODE-PLAYWRIGHT-BEGIN"), gate.index("# NODE-PLAYWRIGHT-END")
    assert [p.split(":")[0] for p in prerequisite_problems(needs, doc, gate[:begin] + gate[end:])] == ["require playwright"]
    assert [p.split(":")[0] for p in prerequisite_problems(needs | asked(['x = require("sharp")']), doc, gate)] == ["require sharp"]
    next(s for s in doc["jobs"]["pip-pieces"]["steps"] if s.get("name") == "Install Rust")["with"].pop("components")
    assert [p.split(":")[0] for p in prerequisite_problems(needs, doc, gate)] == ["cargo clippy", "rustfmt"]


def test_the_gate_gives_node_its_own_playwright_and_nothing_of_the_machines(tmp_path):
    """The gate's own lines, with a machine that has packages of its own under NODE_PATH: a test finds the driver of the
    venv's Python package, and no package of the machine's. So a gate run on a developer's machine misses what a piece
    misses."""
    import os
    import subprocess

    import gate_fault_injection as fi

    text = GATE.read_text(encoding="utf-8")
    block = text[text.index("# NODE-PLAYWRIGHT-BEGIN"):text.index("# NODE-PLAYWRIGHT-END")]
    native = next(ln for ln in text.splitlines() if ln.startswith("_nativepath() {"))
    driver = tmp_path / "site/playwright/driver/package"
    for d, js in ((driver, "exports.from = 'venv'; exports.chromium = {executablePath: () => process.env.BROWSER || process.execPath};"),
                  (tmp_path / "machine/playwright", "exports.from = 'machine';"), (tmp_path / "machine/other", "")):
        d.mkdir(parents=True)
        (d / "index.js").write_text(js, encoding="utf-8")
    (tmp_path / "site/playwright/__init__.py").write_text("", encoding="utf-8")

    def sees(block: str, **env) -> tuple[int, str]:
        ask = ("node -e 'let o = true; try { require(\"other\") } catch { o = false } "
               "console.log(require(\"playwright\").from, o)'\n")
        r = subprocess.run([fi._real("bash"), "-c", "set -euo pipefail\n" + native + "\n" + block + ask], capture_output=True, text=True,
                           env=os.environ | {"VENV": (tmp_path / "venv").as_posix(), "VPY": Path(sys.executable).as_posix(),
                                             "PYTHONPATH": str(tmp_path / "site"), "NODE_PATH": str(tmp_path / "machine")} | env)
        return r.returncode, r.stdout.strip()

    assert sees(block) == (0, "venv false")
    assert sees(block, BROWSER=str(tmp_path / "none")) == (2, "")       # a driver without its browser stops the gate
    # CONTROLS: without the lines the machine decides, and a machine that has nothing gives nothing
    assert sees("") == (0, "machine true")
    assert sees("", NODE_PATH="") == (1, "")


def test_a_child_that_loads_the_suites_conftest_outside_the_root_finds_the_package():
    """tests/pythscribe is not the package `pythscribe`, though its parent is on the path. The child is a test's: it runs
    in tests/pythscribe and has the path the conftest leaves."""
    import os
    import subprocess

    def child(then: str) -> subprocess.CompletedProcess:
        code = f"import sys, conftest\n{then}\nfrom pythscribe import wasm"
        return subprocess.run([sys.executable, "-c", code], cwd=REPO / "tests/pythscribe", capture_output=True, text=True,
                              env=os.environ | {"PYTHONPATH": ""})

    r = child("")
    assert r.returncode == 0, r.stderr
    r = child(f"sys.path.remove({str(REPO)!r})")           # CONTROL: tests/ without the root
    assert r.returncode == 1 and "(unknown location)" in r.stderr, r.stderr
