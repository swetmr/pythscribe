"""One full CI run per release (relfast0210): which run of ci.yml a release may rest on (scripts/require_ci_success.py),
and the wait for it (scripts/await_candidate_ci.py). What release.sh does with the verdict: release_drills.py F2-F6."""
from __future__ import annotations

import http.server
import json
import os
import re
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import await_candidate_ci as waiter  # noqa: E402
import require_ci_success as rcs  # noqa: E402

SHA, NAME = "ab" * 20, "swetmr/pythscribe"
MAC = "Test (macos-latest, 1.94.0)"
PUSH_ONLY = "github.event_name == 'push' && github.ref == 'refs/heads/main'"


def job(name: str, conclusion: str = "success", attempt: int = 1, **over) -> dict:
    return {"id": 9, "name": name, "conclusion": conclusion, "run_attempt": attempt, "runner_name": "r", **over}


def jobs(attempt: int = 1, **changed) -> list[dict]:
    """Every required job green, and one that is not required; `changed`: name -> conclusion."""
    return [job(n, changed.get(n, "success"), attempt) for n in sorted(rcs.REQUIRED_CI_JOBS | {"Benchmark"})]


def candidate(**over) -> dict:
    return {"id": 7, "head_sha": SHA, "status": "completed", "conclusion": "success", "event": "workflow_dispatch",
            "head_branch": f"candidate/v0.2.10-{SHA[:12]}", "head_repository": {"full_name": NAME}, "run_attempt": 1, **over}


def push(**over) -> dict:
    return candidate(event="push", head_branch="main", **over)


@pytest.fixture
def ci(tmp_path) -> Path:
    """The tree's ci.yml, its required jobs free of the trigger (as they are once citest0210 is merged)."""
    p = tmp_path / "ci.yml"
    p.write_text(rcs.CI_WORKFLOW_PATH.read_text(encoding="utf-8").replace(f"if: {PUSH_ONLY}", "if: github.event_name != 'pull_request'"),
                 encoding="utf-8")
    assert rcs.trigger_problems(p) == [] == rcs.binding_problems(p)
    return p


@pytest.fixture(scope="module")
def small(tmp_path_factory) -> Path:
    """The same jobs without what they run: the wait reads the file at every look."""
    import yaml
    wf = yaml.safe_load(rcs.CI_WORKFLOW_PATH.read_text(encoding="utf-8"))
    for j in wf["jobs"].values():
        j["steps"] = []
        if j.get("if") == PUSH_ONLY:
            del j["if"]
    p = tmp_path_factory.mktemp("small") / "ci.yml"
    p.write_text(yaml.safe_dump(wf), encoding="utf-8")
    assert rcs.trigger_problems(p) == [] == rcs.binding_problems(p)
    return p


def verdict(ci: Path, runs: list[dict], rows=None, repo=NAME) -> list[str]:
    return rcs.verify(SHA, fetch_runs=lambda wf, s: runs, fetch_jobs=lambda i: jobs() if rows is None else rows, ci_path=ci, repo=repo)


def test_a_green_candidate_dispatch_and_a_green_push_to_main_are_accepted(small):
    assert verdict(small, [candidate()]) == []
    assert verdict(small, [push()]) == [] == verdict(small, [push()], repo=None)
    assert verdict(small, [push(conclusion="cancelled"), candidate()]) == []      # main's own run is held while npm publishes


REFUSED = {
    "another commit (an older ci.yml is one)": {"head_sha": "cd" * 20},
    "another repository": {"head_repository": {"full_name": "someone/pythscribe"}},
    "a repository it does not name": {"head_repository": None},
    "a pull request": {"event": "pull_request"},
    "a scheduled run": {"event": "schedule"},
    "a dispatch on main": {"head_branch": "main"},
    "a dispatch on a tag": {"head_branch": "v0.2.10"},
    "a dispatch on another branch": {"head_branch": "feature/candidate/x"},
    "a candidate branch without a name": {"head_branch": "candidate/"},
    "a branch that only starts like one": {"head_branch": "candidates/v0.2.10"},
    "no branch": {"head_branch": None},
    "a push to a candidate branch": {"event": "push"},
    "a run that is still going": {"status": "in_progress", "conclusion": None},
    "a red run": {"conclusion": "failure"},
    "a cancelled run": {"conclusion": "cancelled"},
}


@pytest.mark.parametrize("why", sorted(REFUSED))
def test_a_run_that_is_not_a_candidates_is_refused(small, why):
    assert any("no completed+successful" in x for x in verdict(small, [candidate(**REFUSED[why])])), why


def test_a_dispatch_counts_only_for_a_named_repository(small):
    assert verdict(small, [candidate()], repo=None) != [] and verdict(small, [candidate()], repo="") != []


@pytest.mark.parametrize("rows, says", [
    (jobs(**{"Packaging (fresh install)": "skipped"}), "'skipped'"),
    (jobs(**{MAC: "cancelled"}), "'cancelled'"),
    ([j for j in jobs() if j["name"] != "Lint"], "did not run"),
    (jobs() + jobs(2, Lint="failure"), "(attempt 2) concluded 'failure'"),      # the latest attempt counts, not the best
], ids=["skipped", "cancelled", "missing", "red-later"])
def test_each_required_job_of_a_candidate_run_is_judged(small, rows, says):
    assert any(says in x for x in verdict(small, [candidate()], rows))


@pytest.mark.parametrize("name", ["run_attempt", "name", "conclusion"])
def test_a_job_row_without_a_field_refuses_the_run(small, name):
    """Review r1: a skipped Lint row of attempt 2 without `run_attempt` counted as attempt 1, and the green one before it won."""
    rows = jobs() + jobs(2, Lint="skipped")
    lint = next(j for j in rows if j["name"] == "Lint" and j["run_attempt"] == 2)
    assert verdict(small, [candidate(run_attempt=2)], rows) != []
    lint["conclusion"] = "success"
    assert verdict(small, [candidate(run_attempt=2)], rows) == []
    del lint[name]
    assert any(name in x for x in verdict(small, [candidate(run_attempt=2)], rows))


@pytest.mark.parametrize("name", ["id", "head_sha", "event", "status", "run_attempt", "head_branch", "conclusion", "head_repository"])
def test_a_run_row_without_a_field_is_refused(small, name):
    run = candidate()
    del run[name]
    assert verdict(small, [run]) != []


def test_the_macos_job_cancelled_then_rerun_green_is_accepted(small):
    first = jobs(**{MAC: "cancelled"})
    assert verdict(small, [candidate()], first) != []
    assert verdict(small, [candidate(run_attempt=2)], first + jobs(2)) == []


def _swap(old: str, new: str):
    def edit(text: str) -> str:
        assert old in text, old
        return text.replace(old, new, 1)
    return edit


def _checkout(setting: str):
    """The first checkout of the first job (`test`) gets a setting."""
    def edit(text: str) -> str:
        return re.sub(r"( +)- uses: actions/checkout@\S+.*\n", lambda m: f"{m.group(0)}{m.group(1)}  with:\n{m.group(1)}    {setting}\n", text, count=1)
    return edit


WORKFLOW_FAULTS = {
    "an input": (_swap("  workflow_dispatch:\n", "  workflow_dispatch:\n    inputs:\n      quick: {type: boolean}\n"), "an input can change"),
    "no dispatch": (_swap("  workflow_dispatch:\n", ""), "cannot be dispatched"),
    "push-only packaging (B6)": (_swap("    name: Packaging (fresh install)\n", f"    name: Packaging (fresh install)\n    if: {PUSH_ONLY}\n"), "`packaging` runs if"),
    "a step that reads the event": (_swap("run: cargo clippy", "if: github.event_name == 'push'\n        run: cargo clippy"), "`lint` reads the trigger"),
    "a step that reads the ref": (_swap("run: cargo clippy", 'run: test "$GITHUB_REF" = refs/heads/main && cargo clippy'), "`lint` reads the trigger"),
    "the event through the whole context (review r1)": (_swap("run: cargo clippy", "if: fromJSON(toJSON(github)).event_name == 'push'\n        run: cargo clippy"), "`lint` reads the trigger"),
    "the event by index": (_swap("run: cargo clippy", "if: GitHub['event_name'] == 'push'\n        run: cargo clippy"), "`lint` reads the trigger"),
    "the event's file": (_swap("run: cargo clippy", 'run: grep -q refs/heads/main "$GITHUB_EVENT_PATH" && cargo clippy'), "`lint` reads the trigger"),
    "a checkout of main (review r1)": (_checkout("ref: main"), "`test` checks out with `ref: main`"),
    "a checkout of another repository": (_checkout("repository: swetmr/other"), "`test` checks out with `repository:"),
    "a setting of every job": (_swap("env:\n", "env:\n  ON_MAIN: ${{ github.ref == 'refs/heads/main' }}\n"), "`env` or `defaults`"),
}


@pytest.mark.parametrize("fault", sorted(WORKFLOW_FAULTS))
def test_a_dispatch_counts_only_while_it_does_the_work_of_a_push(ci, fault):
    edit, says = WORKFLOW_FAULTS[fault]
    text = ci.read_text(encoding="utf-8")
    if "packaging" in fault:
        text = text.replace("    name: Packaging (fresh install)\n    runs-on: ubuntu-latest\n    if: github.event_name != 'pull_request'\n",
                            "    name: Packaging (fresh install)\n    runs-on: ubuntu-latest\n")
    ci.write_text(edit(text), encoding="utf-8")
    assert any(says in x for x in rcs.trigger_problems(ci)), rcs.trigger_problems(ci)
    assert any(says in x for x in verdict(ci, [candidate()]))
    assert verdict(ci, [push()]) == []                  # the push to main counts as it always did


def test_what_a_dispatch_and_a_push_read_alike_is_accepted(ci):
    ci.write_text(_swap("run: cargo clippy", "if: github.sha != '' && steps.x.outputs.github != 'github.ref'\n        run: test \"$GITHUB_SHA\" && cargo clippy")(
        ci.read_text(encoding="utf-8")), encoding="utf-8")
    assert rcs.trigger_problems(ci) == []


def test_a_job_that_a_required_job_waits_for_is_checked_too(ci):
    text = ci.read_text(encoding="utf-8")
    text = text.replace("  lint:\n", f"  before:\n    runs-on: ubuntu-latest\n    if: {PUSH_ONLY}\n    steps: []\n  lint:\n    needs: before\n", 1)
    ci.write_text(text, encoding="utf-8")
    assert any("`before` runs if" in x for x in rcs.trigger_problems(ci))


def test_the_trees_ci_yml_does_the_same_required_work_for_a_dispatch():
    """RED until citest0210 is merged: before it, `packaging` runs only for a push to main."""
    assert rcs.trigger_problems() == []


# ---------------------------------------------------------------------------------------------------- the wait
class Hub:
    """GitHub as a script: at each look the next state (the last one stays). The clock moves only by the sleeps."""

    def __init__(self, *states, slow=1):                # `slow`: each sleep takes that many times as long
        self.states, self.slow, self.looks, self.now, self.said = list(states), slow, 0, 0.0, []

    def _state(self):
        return self.states[min(self.looks, len(self.states) - 1)]

    def runs(self, workflow, sha):
        s = self._state()
        if isinstance(s, Exception):
            raise s
        return [s[0]]

    def sleep(self, seconds):
        self.now += seconds * self.slow
        self.looks += 1

    def wait(self, ci, hours=6.0):
        return waiter.wait(SHA, NAME, fetch_runs=self.runs, fetch_jobs=lambda i: self._state()[1], limit=hours * 3600, ci_path=ci,
                           clock=lambda: self.now, sleep=self.sleep, say=self.said.append)


GOING = (candidate(status="in_progress", conclusion=None), [])
NO_RUNNER = [*(j for j in jobs() if j["name"] != MAC), job(MAC, "cancelled", id=160, runner_name="")]
MAC_RED = (candidate(conclusion="cancelled"), NO_RUNNER)
MAC_GREEN = (candidate(run_attempt=2), NO_RUNNER + jobs(2))


def test_a_cancelled_macos_job_keeps_it_waiting_until_its_rerun_is_green(small):
    again = (candidate(status="queued", conclusion=None, run_attempt=2), NO_RUNNER)
    hub = Hub(GOING, GOING, MAC_RED, MAC_RED, MAC_RED, again, MAC_GREEN)
    assert hub.wait(small) == [] and hub.looks == 6
    assert len(hub.said) == 3, hub.said                 # going, red, going again: said once each
    red = hub.said[1]
    assert f"{MAC}: cancelled, it never got a runner" in red and f"gh run rerun --job 160 -R {NAME}" in red
    assert f"gh run rerun 7 -R {NAME} --failed" in red and "main and the tag are not pushed" in red
    assert "Lint" not in red and "Benchmark" not in red


def test_the_limit_counts_only_the_time_no_run_is_going_and_ends_red(small):
    hub = Hub(*[GOING] * 10, MAC_RED, slow=60)          # ten hours of running are not a red end
    assert any("6 h without a green run and without one going" in x for x in hub.wait(small))
    assert hub.now == (10 + 6) * 3600 and waiter.POLL_SECONDS == 60
    again = Hub(*[MAC_RED] * 3, *[GOING] * 7, MAC_RED, slow=60)     # 2 h red, a new attempt of 7 h, then the 4 h left
    assert again.wait(small) and again.now == (2 + 8 + 4) * 3600
    outage = Hub(OSError("offline"), *[GOING] * 7, MAC_RED, slow=60)        # (review r1: this ended at the first red look)
    assert outage.wait(small) and outage.now == (8 + 6) * 3600
    late = Hub(MAC_RED, *[GOING] * 7, MAC_GREEN, slow=60)       # ... and counts when it is green
    assert late.wait(small) == []


def test_a_job_that_is_not_required_is_named_when_it_makes_the_run_red(small):
    hub = Hub((candidate(conclusion="failure"), jobs(Benchmark="failure")))
    assert hub.wait(small, hours=0) and hub.said == []
    assert waiter.red_jobs(candidate(), jobs(Benchmark="failure"), NAME)[0].startswith("Benchmark: failure (not a required job")
    assert waiter.red_jobs(candidate(), jobs(Benchmark="skipped"), NAME) == []
    assert waiter.red_jobs(candidate(), [j for j in jobs() if j["name"] != "Lint"], NAME) == ["Lint: did not run"]


def test_an_unreachable_github_is_waited_out_and_is_never_green(small):
    assert Hub(OSError("offline"), OSError("offline"), (candidate(), jobs())).wait(small) == []
    assert any("without an answer" in x for x in Hub(OSError("offline")).wait(small, hours=0.05))


def test_a_workflow_no_wait_can_make_acceptable_ends_it_at_once(ci):
    edit, says = WORKFLOW_FAULTS["an input"]
    ci.write_text(edit(ci.read_text(encoding="utf-8")), encoding="utf-8")
    hub = Hub(MAC_RED)
    assert any(says in x for x in hub.wait(ci)) and hub.looks == 0


def test_a_mutant_without_the_job_check_would_let_a_skipped_job_through(small, monkeypatch):
    """`gh run watch` is this mutant: the run's own conclusion is success."""
    skipped = (candidate(), jobs(**{"Packaging (fresh install)": "skipped"}))
    assert Hub(skipped).wait(small, hours=0)
    monkeypatch.setattr(rcs, "required_job_problems", lambda rows: [])
    assert Hub(skipped).wait(small, hours=0) == []


@pytest.mark.parametrize("state, rc, lost", [((candidate(), jobs()), 0, 0), (MAC_RED, 1, 0), ((candidate(), jobs()), 1, 1)],
                         ids=["green", "macos-cancelled", "a-job-row-was-not-delivered"])
def test_the_wait_command_over_http(small, state, rc, lost):
    """The command release.sh runs, against a local stand-in of the GitHub API."""
    asked = []

    class Api(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            asked.append((url.path, urllib.parse.parse_qs(url.query)))
            body = {"jobs": state[1], "total_count": len(state[1]) + lost} if url.path.endswith("/jobs") else {"workflow_runs": [state[0]]}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        env = os.environ | {"GITHUB_API_URL": f"http://127.0.0.1:{srv.server_port}", "GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": NAME}
        r = subprocess.run([sys.executable, str(REPO / "scripts" / "await_candidate_ci.py"), "--repo", NAME, "--sha", SHA, "--ci", str(small),
                            "--wait-hours", "0"], env=env, capture_output=True, text=True, timeout=120)
        assert r.returncode == rc, r.stdout + r.stderr
        assert ("GREEN" if rc == 0 else "h without a") in r.stdout + r.stderr
    finally:
        srv.shutdown()
    assert asked[0] == (f"/repos/{NAME}/actions/workflows/ci.yml/runs", {"head_sha": [SHA], "per_page": ["100"]})
    if rc == 0:
        assert asked[1][0] == f"/repos/{NAME}/actions/runs/7/jobs" and asked[1][1]["filter"] == ["all"]
