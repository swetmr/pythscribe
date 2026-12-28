"""The jobs of ci.yml outside the pip gate and the corpus split (those have their own modules): each installs what its
tests start, no step that runs a check can be skipped or fail unseen, and no job waits for another whose output it does
not use.

`ci_problems()` reads the workflow and the files the pins and the needs come from; FAULTS plants one honest mistake each
and requires it named. The last two tests hold `wasm_net.py --jobs N` to one module at a time.
"""
from __future__ import annotations

import copy
import functools
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from conftest import REPO, gate, gate_node

CI = REPO / ".github" / "workflows" / "ci.yml"
sys.path.insert(0, str(REPO / "scripts"))
import gate_registry as gr  # noqa: E402
import require_ci_success as rcs  # noqa: E402

PYTHON = "3.14.7"       # docs/python-oracle-policy.md
RUST_TESTS = "cargo test --workspace --no-fail-fast"
COVERAGE = "cargo llvm-cov --workspace --no-fail-fast --html"
SYSTEMS = ["ubuntu-latest", "windows-latest", "macos-latest"]
NOT_ON_PULL_REQUESTS = "github.event_name != 'pull_request'"
# job -> its `if`. The other jobs of the workflow belong to test_differential_shards.py and the pip gate's own tests.
JOBS = {"test": None, "lint": None, "bench": NOT_ON_PULL_REQUESTS, "node-and-e2e": None, "packaging": NOT_ON_PULL_REQUESTS,
        "verification": None, "kani": None, "comparator": None, "clones": None, "lighthouse": NOT_ON_PULL_REQUESTS,
        "coverage": NOT_ON_PULL_REQUESTS, "web-parity": None}
ADVISORY_STEP = ("coverage", "Change-impact coverage gate (advisory)")      # advisory by design; its job is not required
# The steps that run only sometimes: they keep a report of a failure, and decide nothing.
ONLY_ON_FAILURE = {"Upload Playwright report on failure", "Upload e2e report on failure"}
# A step is a list of commands, each of which must run and succeed. Whether a failure can be lost is decided by
# gate_registry.py (R2 STEP, with its reasoned list). Whether a command RUNS is not: a step with a loop, a branch or a
# separator is one a reviewer has read, and is either on that list or here.
READ = {step for wf, step in gr.STEP_STATUS_OK if wf == "ci.yml"} | {
    "Generate + compile fuzz fixtures", "Coverage report", "Refresh + byte-gate the vendored runtime and scaffolder payloads",
    "A == B == C scaffold parity (byte-for-byte)", "Lighthouse CI"}
LOGIC = re.compile(r"[;|!]|(?<!&)&(?!&)|\b(exit|set|trap|exec|if|for|while|until|case)\b")
# What a job installs comes before the first step that uses it: the action or script, and what its users look like.
SETUP = {"dtolnay/rust-toolchain": r"\bcargo\b", "actions/setup-python": r"\b(python3?|pip)\b|ci_test_tools\.sh",
         "actions/setup-node": r"\b(node|npm|npx)\b"}
# job -> axis of its matrix -> where the job reads it. A leg that does not read its axis is another leg's twin.
MATRIX = {"test": {"os": "runs-on: ${{ matrix.os }}", "rust": "toolchain: ${{ matrix.rust }}"},
          "differential-rows": {"leg": "run.mjs --leg ${{ matrix.leg }}/${{ strategy.job-total }} "},
          "pip-pieces": {"piece": "pip_shard_run.py --tree . --inputs scripts/pip_shard_inputs.json --piece ${{ matrix.piece }} "}}
# One run shows every failure: after the step with this id every step is a check, which runs whatever other checks said ...
AFTER = {"node-and-e2e": "build", "clones": "install"}
# ... and waits for that step, or for these because it takes something from them. (`test`: only its two smoke steps.)
WAITS = {("node-and-e2e", "WASM admitted-shape differential net (two-sided ratchet)"): ["numpy"],
         ("node-and-e2e", "Formal grammar corpus gate"): ["lark"],
         ("node-and-e2e", "Constrained-decoding acceptor gate (485/485 accept, 1584/1584 reject)"): ["lark"],
         ("node-and-e2e", "Grammar differential fuzz (false-accept / false-reject gate)"): ["lark"],
         ("node-and-e2e", "Playwright parity tests (28)"): ["browser", "demos", "fuzz"],
         ("clones", "Behavioral e2e \u2014 Vite track (7 clone specs)"): ["browser", "vite"],
         ("test", "Build release binary smoke check"): ["build"],
         ("test", "CLI smoke \u2014 compile a real fixture"): ["release"]}
# the steps they wait for: id -> what it does. None is a check: a check that waits for a check is hidden by its failure.
IDS = {"node-and-e2e": {"build": "cargo build --release --bin pyths", "numpy": '"numpy>=1.26"', "lark": "python -m pip install lark",
                        "browser": "npx playwright install", "demos": "pyths compile examples/", "fuzz": "node fuzz/generate.mjs"},
       "clones": {"install": "npm install ", "browser": "npx playwright install", "vite": "npm run build"},
       "test": {"build": "cargo build --workspace", "release": "cargo build --release --bin pyths"}}
LHCI = "examples/clones/lighthouserc.json"
LHCI_RUN = "lhci autorun ${{ github.event_name == 'push' && '--upload.target=temporary-public-storage' || '' }}"
# What a push to main may change without starting a run: documents, notebooks and images, nothing a test reads as code.
DOCUMENTS = ("**.md", "**.ipynb", "**.png", "**.jpg", "**.svg", "**.gif")

# (job, the command, what an EARLIER step of the job must have done, the source that shows the need)
_RUST = [("bash scripts/ci_test_tools.sh", "crates/pyths_ucd/tests/oracle/wasm_run.py", "import wasmtime"),
         ("bash scripts/ci_test_tools.sh", "crates/pyths_codegen_wasm/tests/crm_test.rs", "PYTHS_WASM_OPT"),
         ("targets: wasm32-unknown-unknown", "crates/pyths_ucd/tests/oracle/wasm_leg.rs", "--target=wasm32-unknown-unknown"),
         ("npm ci --prefix crates/pyths_cli/tests/ts-toolchain", "crates/pyths_cli/tests/int_float_optb.rs", "ts-toolchain"),
         (f"python-version: {PYTHON}", "crates/pyths_codegen_js/tests/str_method_matrix.rs", "PYTHS_ORACLE_PYTHON"),
         ("node-version: 22", "crates/pyths_ucd/tests/support/mod.rs", '"node"')]
_TOOLS = "bash scripts/ci_test_tools.sh"
_NET = "tests/differential/wasm_net/"
NEEDS = [
    *(("test", RUST_TESTS, *need) for need in _RUST),
    *(("coverage", COVERAGE, *need) for need in _RUST),
    ("node-and-e2e", _NET + "wasm_net.py", _TOOLS, "pythscribe/runtime/__init__.py", "import wasmtime"),
    # the first step that compiles through the `pyths` binary: from there on, the wasm-opt it finds is the pinned one
    ("node-and-e2e", "tests/conformance/harness.py", _TOOLS, "crates/pyths_cli/src/commands/compile.rs", "PYTHS_WASM_OPT"),
    ("node-and-e2e", _NET + "wasm_net.py", '"numpy>=1.26"', _NET + "pip_arm.py", "import numpy"),
    ("node-and-e2e", _NET + "wasm_net.py", f"python-version: {PYTHON}", _NET + "wasm_net.py", "PYTHS_ORACLE_PYTHON"),
    ("node-and-e2e", _NET + "pbt_cluster_a.py", "pip install hypothesis", _NET + "pbt_cluster_a.py", "from hypothesis"),
    ("node-and-e2e", "scripts/grammar-fuzz.py", "pip install lark", "scripts/grammar-fuzz.py", "import lark"),
    ("verification", "verification/marshalling_shipped_binding.py", f"python-version: {PYTHON}",
     "verification/marshalling_shipped_binding.py", "CPython"),
    ("verification", "verification/marshalling_shipped_binding.py", "node-version: 22",
     "verification/marshalling_shipped_binding.py", '"node"'),
    ("verification", "verification/spec_validate_strmethods.py", f"python-version: {PYTHON}",
     "verification/spec_validate_strmethods.py", "CPython"),
    ("web-parity", "tests/pythscribe/test_wheel_m7.py", f"python-version: {PYTHON}", "tests/pythscribe/test_wheel_m7.py", ""),
]


def _text(step: dict) -> str:
    """What a step does, as `key: value` lines and its command."""
    return "\n".join([str(step.get("run", "")), str(step.get("uses", "")), *(f"{k}: {v}" for k, v in (step.get("with") or {}).items())])


@functools.lru_cache(maxsize=None)
def _source(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


def ci_problems(ci: dict, read=_source) -> list[str]:
    p: list[str] = []
    jobs = ci["jobs"]
    if ci.get("defaults"):
        p.append("the workflow sets a default shell or directory for every step")
    if "workflow_dispatch" not in ci.get(True, ci.get("on", {})):      # YAML 1.1 reads the key `on` as true
        p.append("the workflow cannot be dispatched")
    for name, cond in JOBS.items():
        job = jobs.get(name)
        if job is None:
            p.append(f"{name}: no such job")
            continue
        if job.get("if") != cond:
            p.append(f"{name}: runs if {job.get('if')!r}, not {cond!r}")
        if job.get("needs"):
            p.append(f"{name}: waits for {job['needs']}, whose output it does not use")
        for key in ("continue-on-error", "defaults"):
            if key in job:
                p.append(f"{name}: {key}")
        runs = [re.sub(r"(^|\s)#.*", "", str(s.get("run", ""))) for s in job["steps"]]
        for setup, users in SETUP.items():
            at = [i for i, s in enumerate(job["steps"]) if setup in str(s.get("uses"))]
            first = next((i for i, r in enumerate(runs) if re.search(users, r)), len(runs))
            if at and at[0] > first:
                p.append(f"{name}: step {first} uses what {setup} installs only later")
        ids = {s["id"]: _text(s) for s in job["steps"] if "id" in s}
        if set(ids) != set(IDS.get(name, {})) or not all(what in ids[k] for k, what in IDS.get(name, {}).items()):
            p.append(f"{name}: the steps its checks wait for are not those of IDS ({sorted(ids)})")
        last = next((i for i, s in enumerate(job["steps"]) if s.get("id") == AFTER.get(name, "-")), len(runs))
        for i, (s, shell) in enumerate(zip(job["steps"], runs)):
            label = f"{name}: step {s.get('name', s.get('uses'))!r}"
            if (name, s.get("name")) != ADVISORY_STEP and s.get("name") not in ONLY_ON_FAILURE:
                waits = WAITS.get((name, s.get("name")), [AFTER[name]] if i > last else [])
                if gr.step_waits_for(s.get("if")) != waits or ("if" in s) != bool(waits) or not gr.runs_or_job_is_red(job, s):
                    p.append(f"{label} runs under {s.get('if')!r}, not after {waits or 'the steps before it'}")
                if "continue-on-error" in s or s.get("shell") not in (None, "bash"):
                    p.append(f"{label} can be skipped, or fail without failing its job")
                if LOGIC.search(shell) and s.get("name") not in READ:
                    p.append(f"{label} holds a loop, a branch or a separator nobody listed")
            if "setup-python" in str(s.get("uses")) and s["with"]["python-version"] != PYTHON:
                p.append(f"{label}: Python {s['with']['python-version']} is not the pinned oracle {PYTHON}")
    for problem in gr.step_status_rule("ci.yml", ci, gr.STEP_STATUS_OK):
        p.append(problem)
    for name, job in jobs.items():
        axes = (job.get("strategy") or {}).get("matrix") or {}
        text = "\n".join([f"runs-on: {job.get('runs-on')}", *map(_text, job["steps"])])
        if set(axes) != set(MATRIX.get(name, {})) or not all(use in text for use in MATRIX.get(name, {}).values()):
            p.append(f"{name}: an axis of its matrix is not read where MATRIX says ({sorted(axes)})")
    upload = json.loads(read(LHCI))["ci"]
    push = (ci.get(True) or {}).get("push") or {}
    if set(push) - {"branches", "paths-ignore"} or not set(push.get("paths-ignore", [])) <= set(DOCUMENTS):
        p.append("a push to main that changes more than documents, notebooks or images can start no run (DOCUMENTS)")
    if "upload" in upload or "assert" not in upload or push.get("branches") != ["main"] \
            or [ln for s in jobs.get("lighthouse", {"steps": []})["steps"] for ln in str(s.get("run", "")).splitlines() if "lhci " in ln] != [LHCI_RUN]:
        p.append("lighthouse: publishes its reports on another run than a push to main, or asserts nothing")
    for name, command, need, source, shows in NEEDS:
        if shows not in read(source):
            p.append(f"{source} no longer shows why {name} needs {need!r}: update NEEDS")
        steps = [_text(s) for s in jobs.get(name, {"steps": []})["steps"]]
        at = next((i for i, t in enumerate(steps) if command in t), None)
        if at is None:
            p.append(f"{name}: no step runs {command!r}")
        elif not any(need in t for t in steps[:at + 1]):
            p.append(f"{name}: {command!r} runs without {need!r} before it ({source})")
    for name in ("test", "coverage"):
        for s in jobs.get(name, {"steps": []})["steps"]:
            if RUST_TESTS in _text(s) or COVERAGE in _text(s):
                if s.get("env") != {"PYTHS_ORACLE_PYTHON": "python"}:
                    p.append(f"{name}: the Rust tests look for a CPython of their own, not the installed one")
    strategy = jobs.get("test", {}).get("strategy", {})
    if strategy != {"fail-fast": False, "matrix": {"os": SYSTEMS, "rust": ["1.94.0"]}}:
        p.append(f"test: {strategy} is not the three systems, each run to its end")
    if [s["run"] for s in jobs.get("test", {"steps": []})["steps"] if "cargo test" in str(s.get("run"))] != [RUST_TESTS]:
        p.append("test: the Rust tests are not run once, whole")
    # the pins ci_test_tools.sh and the WASM net's step read
    if not re.search(r"^wasmtime==[0-9.]+$", read("tests/pythscribe/data_engine/floor_requirements.txt"), re.M):
        p.append("floor_requirements.txt has no exact wasmtime pin")
    if not re.search(r'^BINARYEN_VERSION=.*:-version_[0-9]+\}"$', read("scripts/pip_suite_gate.sh"), re.M):
        p.append("pip_suite_gate.sh has no binaryen pin where ci_test_tools.sh reads it")
    if '"numpy>=1.26"' not in read("pyproject.toml"):
        p.append("the numpy range is not the one of pyproject.toml's test extra")
    return p


def _workflow() -> dict:
    import yaml
    return yaml.safe_load(_source(CI.relative_to(REPO).as_posix()))


def test_the_jobs_install_what_their_tests_start_and_cannot_pass_unrun():
    assert ci_problems(_workflow()) == []


def _swap(job: str, one: str, other: str):
    def plant(ci):
        steps = ci["jobs"][job]["steps"]
        a, b = (steps.index(_step(ci, job, text)) for text in (one, other))
        steps[a], steps[b] = steps[b], steps[a]
    return plant


def _step(ci: dict, job: str, text: str) -> dict:
    return next(s for s in ci["jobs"][job]["steps"] if text in _text(s))


def _check(ci: dict, job: str, name: str, cond: str | None) -> None:
    step = next(s for s in ci["jobs"][job]["steps"] if str(s.get("name")).startswith(name))
    del step["if"]
    if cond:
        step["if"] = cond


def _without(job: str, text: str):
    return lambda ci: ci["jobs"][job]["steps"].remove(_step(ci, job, text))


FAULTS = {
    # a tool the tests start is not installed, or only after they ran
    **{f"{job}-without-{what}": (_without(job, text), "without") for job in ("test", "coverage") for what, text in {
        "tools": "ci_test_tools.sh", "typescript": "npm ci --prefix", "python": "python-version", "node": "node-version"}.items()},
    **{f"{job}-without-wasm32": (lambda ci, job=job: _step(ci, job, "targets:")["with"].pop("targets"), "wasm32")
       for job in ("test", "coverage")},
    "tools-after-the-tests": (lambda ci: ci["jobs"]["test"]["steps"].append(
        ci["jobs"]["test"]["steps"].pop(ci["jobs"]["test"]["steps"].index(_step(ci, "test", "ci_test_tools.sh")))), "before it"),
    "net-without-its-packages": (_without("node-and-e2e", "numpy>="), "numpy"),
    "net-without-its-tools": (_without("node-and-e2e", "ci_test_tools.sh"), "wasm_net.py' runs without"),
    "net-tools-after-the-first-compile": (_swap("node-and-e2e", "ci_test_tools.sh", "harness.py autotester"), "harness.py' runs without"),
    # an install that some leg skips, or that comes after what uses it: `uses` steps like `run` steps
    **{f"{job}-{what}-on-one-system": (lambda ci, job=job, text=text: _step(ci, job, text).update({"if": "runner.os != 'Windows'"}), "runs under")
       for job in ("test", "node-and-e2e", "coverage") for what, text in {"python": "setup-python", "node": "setup-node", "rust": "rust-toolchain"}.items()},
    **{f"{job}-tools-before-python": (_swap(job, "setup-python", "ci_test_tools.sh"), "installs only later") for job in ("test", "node-and-e2e", "coverage")},
    "cargo-before-rust": (_swap("bench", "rust-toolchain", "cargo "), "installs only later"),
    # a leg that is not the one its name says
    "every-leg-on-linux": (lambda ci: ci["jobs"]["test"].update({"runs-on": "ubuntu-latest"}), "not read where"),
    "another-toolchain": (lambda ci: _step(ci, "test", "rust-toolchain")["with"].update(toolchain="stable"), "not read where"),
    "one-leg-four-times": (lambda ci: _step(ci, "differential-rows", "--leg").update(
        run=_step(ci, "differential-rows", "--leg")["run"].replace("matrix.leg", "0")), "not read where"),
    "a-matrix-nobody-listed": (lambda ci: ci["jobs"]["lint"].update(strategy={"matrix": {"os": SYSTEMS}}), "not read where"),
    # what a dispatched run publishes
    "lighthouse-always-uploads": (lambda ci: _step(ci, "lighthouse", "lhci ").update(run="lhci autorun --upload.target=temporary-public-storage"),
                                  "publishes its reports"),
    "push-from-any-branch": (lambda ci: ci[True].update(push=None), "publishes its reports"),
    # a push that changes code and starts no run
    "a-code-push-starts-no-run": (lambda ci: ci[True]["push"]["paths-ignore"].append("**.rs"), "can start no run"),
    "only-some-paths-start-a-run": (lambda ci: ci[True]["push"].update(paths=["crates/**"]), "can start no run"),
    "lean-with-the-image's-python": (_without("verification", "python-version"), "spec_validate_strmethods"),
    "lean-with-the-image's-node": (_without("verification", "node-version"), "node-version"),
    "oracle-looked-up": (lambda ci: _step(ci, "test", RUST_TESTS).pop("env"), "a CPython of their own"),
    **{f"{job}-floating-python": (lambda ci, job=job: _step(ci, job, "python-version")["with"].update({"python-version": "3.14"}),
                                  "not the pinned oracle") for job in ("test", "node-and-e2e", "verification", "coverage", "web-parity")},
    "another-python-on-top": (lambda ci: ci["jobs"]["test"]["steps"].insert(
        ci["jobs"]["test"]["steps"].index(_step(ci, "test", RUST_TESTS)),
        {"uses": "actions/setup-python@v5", "with": {"python-version": "3.14"}}), "not the pinned oracle"),
    # a system, a test selection, a job
    "system-dropped": (lambda ci: ci["jobs"]["test"]["strategy"]["matrix"]["os"].pop(), "three systems"),
    "system-excluded": (lambda ci: ci["jobs"]["test"]["strategy"]["matrix"].update(exclude=[{"os": "macos-latest"}]), "three systems"),
    # what hides a second failure behind a first one, or a check that never runs behind an unknown id
    **{f"{what}:{job}": (lambda ci, job=job, name=name, cond=cond: _check(ci, job, name, cond), "runs under")
       for job, name in {"node-and-e2e": "Livermore", "clones": "Iron Rule", "test": "Build release binary"}.items() for what, cond in {
           "stops-at-a-red-check": None, "runs-without-its-setup": "${{ !cancelled() }}", "runs-only-when-red": "${{ failure() }}",
           "waits-for-an-unknown-step": "${{ !cancelled() && steps.biuld.outcome == 'success' }}",
           "or-an-event": "${{ !cancelled() && steps.%s.outcome == 'success' && github.event_name == 'push' }}" % AFTER.get(job, "build"),
       }.items()},
    "a-check-waits-for-a-check": (lambda ci: (_step(ci, "clones", "npm test").update(id="dom"), _check(
        ci, "clones", "Iron Rule", "${{ !cancelled() && steps.dom.outcome == 'success' }}")), "runs under"),
    "the-awaited-id-moved": (lambda ci: (_step(ci, "test", "cargo build --workspace").pop("id"), _step(ci, "test", RUST_TESTS).update(id="build")),
                             "are not those of IDS"),
    "coverage-stops-at-the-first-red-binary": (lambda ci: _step(ci, "coverage", COVERAGE).update(
        run=_step(ci, "coverage", COVERAGE)["run"].replace(" --no-fail-fast", "")), "no step runs"),
    "tests-narrowed": (lambda ci: _step(ci, "test", RUST_TESTS).update(run=RUST_TESTS + " --lib"), "once, whole"),
    "two-commands-in-powershell": (lambda ci: _step(ci, "test", "cargo build --workspace").update(run="cargo --version\ncargo build --workspace"),
                                   "under PowerShell"),
    "smoke-compile-masked": (lambda ci: _step(ci, "test", "pyths compile").update(
        run=_step(ci, "test", "pyths compile")["run"].replace("dashboard_500.js\"\n", "dashboard_500.js\" && echo ok\n", 1)), "would not fail the step"),
    "net-dropped": (_without("node-and-e2e", "wasm_net.py"), "no step runs"),
    "job-dropped": (lambda ci: ci["jobs"].pop("kani"), "no such job"),
    "waits-again": (lambda ci: ci["jobs"]["clones"].update(needs=["test"]), "waits for"),
    "not-on-dispatch": (lambda ci: ci["jobs"]["packaging"].update({"if": "github.event_name == 'push'"}), "runs if"),
    "job-skipped": (lambda ci: ci["jobs"]["lint"].update({"if": "github.event_name == 'pull_request'"}), "runs if"),
    "no-dispatch": (lambda ci: ci[True].pop("workflow_dispatch"), "cannot be dispatched"),
    "job-continue-on-error": (lambda ci: ci["jobs"]["kani"].update({"continue-on-error": True}), "kani: continue-on-error"),
    "job-shell": (lambda ci: ci["jobs"]["kani"].update(defaults={"run": {"shell": "bash {0}"}}), "kani: defaults"),
    "scaffold-tests-dropped": (_without("web-parity", "tests/pythscribe/test_wheel_m7.py"), "no step runs"),
    "default-shell": (lambda ci: ci.update(defaults={"run": {"shell": "bash {0}"}}), "default shell"),
    # what lets a step not run, or its failure go unseen: on a step of every job
    **{f"{what}:{job}": (lambda ci, job=job, change=change: change(next(
        s for s in ci["jobs"][job]["steps"] if "run" in s and (job, s.get("name")) != ADVISORY_STEP)), says)
       for job in JOBS for what, (change, says) in {
           "step-if": (lambda s: s.update({"if": "github.event_name == 'pull_request'"}), "runs under"),
           "continue-on-error": (lambda s: s.update({"continue-on-error": True}), "can be skipped"),
           "step-shell": (lambda s: s.update(shell="bash {0}"), "can be skipped"),
           "or-true": (lambda s: s.update(run=s["run"].rstrip() + " || true"), "would not fail the step"),
           "and-echo": (lambda s: s.update(run=s["run"].rstrip() + " && echo ok\necho done"), "would not fail the step"),
           "background": (lambda s: s.update(run=s["run"].rstrip() + " &"), "would not fail the step"),
           "set-plus-e": (lambda s: s.update(run="set +e\n" + s["run"]), "would not fail the step"),
           "piped": (lambda s: (s.pop("shell", None), s.update(run=s["run"].rstrip() + " | tee log")), "would not fail the step"),
           "loop-over-nothing": (lambda s: s.update(name="x", run="for f in $NONE; do\n" + s["run"].rstrip() + "\ndone"), "nobody listed"),
       }.items()},
}


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_each_planted_fault_is_named(fault):
    ci = copy.deepcopy(_workflow())
    plant, says = FAULTS[fault]
    plant(ci)
    problems = ci_problems(ci)
    assert any(says in x for x in problems), problems


def _run_job(job: dict, failing) -> tuple[list, bool]:
    """A model of GitHub's documented rule, not GitHub: for a job whose step `failing` fails, (the steps that ran, is the
    job red). A step without a condition has `success()`: no earlier step failed. A step whose condition names a status
    function is not given it."""
    ran, outcome, red = [], {}, False
    for s in job["steps"]:
        cond, ids = gr._step_cond(s.get("if")), gr.step_waits_for(s.get("if"))
        assert cond in ("", "failure()") or ids, cond
        go = all(outcome.get(i) == "success" for i in ids) if ids else red if cond else not red
        if go:
            ran.append(s)
            red |= s is failing and not s.get("continue-on-error")
        outcome[s.get("id")] = "skipped" if not go else "failure" if s is failing else "success"
    return ran, red


@pytest.mark.parametrize("job", ["node-and-e2e", "clones", "test", "differential-verdict"])
def test_a_step_that_fails_hides_no_other_and_the_job_is_red(job):
    steps = _workflow()["jobs"][job]["steps"]
    checks = [s for s in steps if gr.step_waits_for(s.get("if")) or RUST_TESTS in _text(s)]
    assert len(checks) >= {"node-and-e2e": 25, "clones": 5, "test": 3, "differential-verdict": 1}[job]
    everything = [s for s in steps if "failure()" not in str(s.get("if"))]
    assert _run_job({"steps": steps}, None) == (everything, False)

    def needs(s) -> set:        # the ids a step waits for, and those they wait for
        ids = set(gr.step_waits_for(s.get("if")))
        return ids.union(*(needs(x) for x in steps if x.get("id") in ids))
    # every step that runs in a green job, the last one too (a step for a failed job only never fails one by itself)
    for failing in everything:
        ran, red = _run_job({"steps": steps}, failing)
        lost = [s for s in checks if s not in ran]
        assert red, failing
        if "download-artifact" in str(failing.get("uses")) or "setup-python" in str(failing.get("uses")) and job == "differential-verdict":
            assert lost == [], failing      # the verdict scores the records it has, and says what the decimal gate lacks
        if failing in checks:
            assert lost == [s for s in checks if failing.get("id") and failing["id"] in needs(s)], (failing, lost)
        # the control: without the conditions everything after the failure is lost
        plain = [{k: v for k, v in s.items() if k != "if"} if s in checks else s for s in steps]
        ran, red = _run_job({"steps": plain}, plain[steps.index(failing)])
        assert red and len([s for s in ran if "failure()" not in str(s.get("if"))]) == everything.index(failing) + 1


def _round_trip(root: Path, attributes: str) -> list[str]:
    """Commit an LF and a CRLF file with core.autocrlf=true and check them out again: the files that changed on the way."""
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    git = lambda *a: subprocess.run(  # noqa: E731
        ["git", "-c", "core.autocrlf=true", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],
        cwd=root, env=env, capture_output=True, check=True).stdout
    files = {"src/lf.rs": b"a\nb\n", "data/crlf.decTest": b"a\r\nb\r\n", "runtime/lf.js": b"a\n", "tests/crlf.json": b"{}\r\n"}
    root.mkdir()
    git("init", "-q")
    (root / ".gitattributes").write_text(attributes, encoding="utf-8", newline="\n")
    for rel, data in files.items():
        (root / rel).parent.mkdir(exist_ok=True)
        (root / rel).write_bytes(data)
    git("add", "-A")
    git("commit", "-q", "-m", "x")
    changed = [f"committed {r}" for r, data in files.items() if git("cat-file", "blob", f"HEAD:{r}") != data]
    for rel in files:
        (root / rel).unlink()
    git("checkout", "-q", "--", ".")
    return changed + [f"checked out {r}" for r, data in files.items() if (root / r).read_bytes() != data]


def test_no_host_changes_a_line_ending(tmp_path):
    """A checkout and a commit hold the tested bytes whatever the user's core.autocrlf: .gitattributes says so for every file."""
    rules, rule = _source(".gitattributes"), "\n* -text\n"
    assert _round_trip(tmp_path / "shipped", rules) == [] and rules.count(rule) == 1
    # without the rule (a CRLF file is committed as LF, and its checkout puts the CR back: only the commit shows it)
    assert _round_trip(tmp_path / "without", rules.replace(rule, "\n")) == [
        "committed data/crlf.decTest", "committed tests/crlf.json", "checked out src/lf.rs"]
    # no rule below it turns the conversion on again for some path of this tree
    paths = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True).stdout
    out = subprocess.run(["git", "check-attr", "-z", "--stdin", "text"], cwd=REPO, input=paths, capture_output=True, check=True).stdout.split(b"\0")
    assert paths and {v for v in out[2::3]} == {b"unset"}


MOVED = [       # (file, text that changed, what it became, the problem's words)
    ("tests/pythscribe/data_engine/floor_requirements.txt", "wasmtime==", "moved", "no exact wasmtime pin"),
    ("scripts/pip_suite_gate.sh", ":-version_", "moved", "no binaryen pin"),
    ("pyproject.toml", "numpy>=1.26", "moved", "numpy range"),
    (_NET + "pip_arm.py", "import numpy", "moved", "update NEEDS"),
    (LHCI, '"assert": {', '"upload": {"target": "temporary-public-storage"}, "assert": {', "publishes its reports"),
    (LHCI, '"assert"', '"asserts"', "asserts nothing"),
]


def _reader(rel: str, old: str, new: str):
    return lambda r: _source(r).replace(old, new) if r == rel else _source(r)


@pytest.mark.parametrize("rel,old,new,says", MOVED)
def test_a_pin_or_a_need_that_moved_is_named(rel, old, new, says):
    assert any(says in x for x in ci_problems(_workflow(), _reader(rel, old, new)))


def test_without_any_one_check_some_fault_is_accepted():
    """Every check of ci_problems is the only one to see some planted fault: with that check gone, the fault passes."""
    faulty = [(_workflow(), _reader(rel, old, new)) for rel, old, new, _ in MOVED]
    for plant, _ in FAULTS.values():
        ci = _workflow()
        plant(ci)
        faulty.append((ci, _source))
    alone = [f for f in faulty if len(ci_problems(*f)) == 1]
    src = inspect.getsource(ci_problems)
    sites = [m.start() for m in re.finditer(r"p\.append\(", src)]
    idle = []
    for at in sites:
        scope = dict(globals())
        exec(src[:at] + "(lambda text: None)(" + src[at + len("p.append("):], scope)
        without = scope["ci_problems"]
        assert without(_workflow()) == []
        if not any(without(*f) == [] for f in alone):
            idle.append(src[at:at + 90])
    assert idle == [], "no planted fault needs these checks"


def _dev_profile_problems(manifest: str) -> list[str]:
    """The crates the tests compile through are optimised in the dev profile, and nothing else about that profile changes:
    `cargo test` keeps debug assertions and overflow checks."""
    profile = tomllib.loads(manifest)["profile"]
    crates = {f"pyths_{c}": {"opt-level": 3} for c in ("ucd", "lexer", "parser", "codegen_js", "codegen_wasm")}
    return [] if profile.get("dev") == {"package": crates} and "test" not in profile else [f"dev profile: {profile}"]


def test_the_optimised_test_builds_keep_their_checks():
    shipped = _source("Cargo.toml")
    assert _dev_profile_problems(shipped) == []
    head = "[profile.dev.package.pyths_parser]\nopt-level = 3\n"
    assert shipped.count(head) == 1
    for fault in ("", head + "debug-assertions = false\n", head + "overflow-checks = false\n",
                  head + "[profile.test]\ndebug-assertions = false\n", head + "[profile.dev]\noverflow-checks = false\n"):
        assert _dev_profile_problems(shipped.replace(head, fault)), fault


def test_every_required_job_is_checked_somewhere():
    """A job outside JOBS must be one that has its own module: a new job is added to one of the two."""
    own = {"pip-pieces", "pip-gate", "differential-rows", "differential-verdict"}
    assert set(_workflow()["jobs"]) - set(JOBS) <= own and rcs.REQUIRED_CI_JOB_KEYS <= set(JOBS) | own
    assert rcs.binding_problems() == []


def test_the_tools_script_fails_when_a_pin_is_gone(tmp_path):
    """The script itself, with programs that only record how they were called: green with the pins, red without each."""
    bash = shutil.which("bash")
    gate(bash is not None, "bash is required to run scripts/ci_test_tools.sh")
    root = tmp_path / "t"
    for rel in ("scripts/ci_test_tools.sh", "scripts/pip_suite_gate.sh", "tests/pythscribe/data_engine/floor_requirements.txt"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, root / rel)
    fake = {"python": 'echo "python $*"', "curl": 'echo "curl $*"; while [ "$1" != -o ]; do shift; done; : > "$2"',
            "tar": 'd="$(echo binaryen-version_123)/bin"; mkdir -p "$d"; printf "#!/bin/sh\\necho wasm-opt\\n" > "$d/wasm-opt"; chmod +x "$d/wasm-opt"'}
    (tmp_path / "bin").mkdir()
    for name, body in fake.items():
        (tmp_path / "bin" / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8", newline="\n")
        (tmp_path / "bin" / name).chmod(0o755)
    (tmp_path / "tmp").mkdir()

    def run() -> subprocess.CompletedProcess:
        env = os.environ | {"RUNNER_OS": "Linux", "RUNNER_ARCH": "X64", "RUNNER_TEMP": (tmp_path / "tmp").as_posix(),
                            "GITHUB_ENV": (tmp_path / "env").as_posix(), "FAKE": (tmp_path / "bin").as_posix()}
        return subprocess.run([bash, "-c", 'PATH="$(cd "$FAKE" && pwd):$PATH" bash scripts/ci_test_tools.sh'], cwd=root, env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert re.search(r"^python -m pip install wasmtime==[0-9.]+$", r.stdout, re.M) and "binaryen-version_123-x86_64-linux.tar.gz" in r.stdout
    assert (tmp_path / "env").read_text(encoding="utf-8").strip().endswith("/binaryen-version_123/bin/wasm-opt")
    for rel, old in (("tests/pythscribe/data_engine/floor_requirements.txt", "wasmtime=="), ("scripts/pip_suite_gate.sh", ":-version_123")):
        kept = (root / rel).read_text(encoding="utf-8")
        (root / rel).write_text(kept.replace(old, "gone"), encoding="utf-8", newline="\n")
        assert run().returncode == 1, rel
        (root / rel).write_text(kept, encoding="utf-8", newline="\n")


NET = REPO / "tests" / "differential" / "wasm_net" / "wasm_net.py"
# Runs wasm_net.py as a program after replacing one text in it, and (`stub`) with modules that only answer their names,
# the first ones last: what is left to test is the scheduling, the report and the exit status.
DRIVER = """
import sys, time, types
path, old, new, stub, *argv = sys.argv[1:]
src = open(path, encoding="utf-8").read()
assert not old or src.count(old) == 1, old
sys.path.insert(0, path.rsplit("/", 1)[0])
sys.argv = [path, *argv]
net = sys.modules["net"] = types.ModuleType("net")
net.__file__ = path
exec(compile(src.replace(old, new) if old else src, path, "exec"), net.__dict__)
if stub:
    names = [m.name for m in net.corpus("arity")]
    def run_module(mod, scratch):
        time.sleep(0.2 * (len(names) - names.index(mod.name)))
        if stub == "raises" and mod.name == names[1]:
            raise RuntimeError("a module's worker failed")
        return [net.Row(f"{mod.name}::{f.name}", False, {}, []) for f in mod.fns]
    net.run_module = run_module
sys.exit(net.main())
"""


def _net_run(tmp: Path, jobs: int, old: str = "", new: str = "", stub: str = "") -> tuple[int, list | None, str]:
    from pythscribe.build import find_pyths
    out = tmp / "report.json"
    out.unlink(missing_ok=True)
    env = os.environ | {"PYTHS_BIN": str(find_pyths()), "WASM_NET_NO_VERDICT": "1", "WASM_NET_SCRATCH": str(tmp / "scratch"),
                        "PYTHS_ORACLE_PYTHON": os.environ.get("PYTHS_ORACLE_PYTHON") or f'"{Path(sys.executable).as_posix()}"'}   # as the pip gate's own run
    r = subprocess.run([sys.executable, "-c", DRIVER, NET.as_posix(), old, new, stub, "--only", "arity", "--jobs", str(jobs), "--report", str(out)],
                       cwd=REPO, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200)
    return r.returncode, json.loads(out.read_text(encoding="utf-8"))["rows"] if out.exists() else None, r.stdout[-2000:] + r.stderr[-2000:]


POOL = "[r for part in pool.map(lambda f: f(), work) for r in part]"
SCHEDULER_FAULTS = {
    "a result is lost": (POOL, "[r for part in list(pool.map(lambda f: f(), work))[:-1] for r in part]"),
    "a module runs twice": (POOL, "[r for part in pool.map(lambda f: f(), work + work[:1]) for r in part]"),
    "a module runs in another's place": (POOL, "[r for part in pool.map(lambda f: f(), work[:1] + work[:-1]) for r in part]"),
    "rows come as they finish": (POOL, "[r for f in __import__('concurrent.futures').futures.as_completed([pool.submit(f) for f in work]) for r in f.result()]"),
    "the exit status is another": ("return 1 if red or dom_problems else 0", "return 3"),
}

SWALLOWS = """def quiet(f):
        try:
            return f()
        except RuntimeError:
            return []
    work = [lambda f=f: quiet(f) for f in work]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:"""


def test_the_scheduler_of_the_wasm_net_loses_nothing(tmp_path):
    """Four at a time against one at a time, on the scheduling line itself: the same rows, order and exit status. Each
    fault above, planted in that line, is seen; a worker that raises ends the run red and without a report."""
    gate_node()
    one = _net_run(tmp_path, 1, stub="names")[:2]
    assert one[0] == 0 and len({r["id"].split("::")[0] for r in one[1]}) > 2, "the family must have several modules"
    assert _net_run(tmp_path, 4, stub="names")[:2] == one
    for fault, (old, new) in SCHEDULER_FAULTS.items():
        code, rows, log = _net_run(tmp_path, 4, old, new, stub="names")
        assert rows is not None, fault + log
        assert (code, rows) != one, fault
    code, rows, log = _net_run(tmp_path, 4, stub="raises")
    assert code != 0 and rows is None and "a module's worker failed" in log
    code, rows, log = _net_run(tmp_path, 4, "with ThreadPoolExecutor(max_workers=args.jobs) as pool:", SWALLOWS, stub="raises")
    assert rows is not None and (code, rows) != one, log


def test_modules_run_side_by_side_give_the_rows_of_one_at_a_time(tmp_path):
    """The real modules, each with its own compiler, CPython, Node and wasmtime processes: four at a time give what one at a
    time gives, so no module reads another's files."""
    gate_node()
    for need in ("numpy", "wasmtime"):
        pytest.importorskip(need)
    code, rows, log = _net_run(tmp_path, 1)
    assert rows and code == (1 if any(r["red"] for r in rows) else 0), log
    assert _net_run(tmp_path, 4)[:2] == (code, rows)
