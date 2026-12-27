#!/usr/bin/env python3
"""Wait until the public CI is green on the release commit. scripts/release.sh (Phase 7, the fast path) runs this between
the dispatch of ci.yml on the candidate branch and the push of main and the tag.

    python scripts/await_candidate_ci.py --repo OWNER/NAME --sha <40-hex> [--wait-hours 6] [--ci <ci.yml>]

It decides nothing itself: the commit is good when require_ci_success.verify, the check release.yml makes before npm, says
so. Until then it prints, once per change, which jobs are red and the command that runs each one again. It never re-runs
a job. It waits at most --wait-hours while GitHub says that no run of the commit is going (the time a run takes is not
counted, nor is a time without an answer), and gives up after as long without any answer. The token is GITHUB_TOKEN, GH_TOKEN
or the one `gh` holds. Exit 0 green; 1 red (main and the tag were not pushed); 2 usage.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import require_ci_success as rcs  # noqa: E402

POLL_SECONDS = 60


def red_jobs(run: dict, jobs: list[dict], repo: str) -> list[str]:
    """One line for each job of a finished run that keeps the commit from being released, at its latest attempt."""
    latest: dict[str, tuple[int, list[dict]]] = {}
    for j in jobs:
        name, attempt = j["name"], j["run_attempt"]
        if name not in latest or attempt > latest[name][0]:
            latest[name] = (attempt, [])
        if attempt == latest[name][0]:
            latest[name][1].append(j)
    out = [f"{name}: did not run" for name in sorted(rcs.REQUIRED_CI_JOBS - set(latest))]
    for name, (_attempt, rows) in sorted(latest.items()):
        required = name in rcs.REQUIRED_CI_JOBS
        for j in rows:
            what = j["conclusion"]
            if what == "success" or (what == "skipped" and not required):
                continue
            if what == "cancelled" and not j.get("runner_name"):
                what = "cancelled, it never got a runner"
            note = "" if required else " (not a required job, but the run is red with it)"
            out.append(f"{name}: {what}{note}   gh run rerun --job {j.get('id')} -R {repo}")
    return out


def situation(sha: str, repo: str, problems: list[str], fetch_runs, fetch_jobs) -> tuple[str, str]:
    """("going" | "red" | "unknown", what to tell the operator)."""
    try:
        runs = [r for r in rcs.complete_runs(fetch_runs(rcs.DEFAULT_WORKFLOW, sha)) if rcs.trigger_counts(r, sha, repo)]
    except Exception as e:  # noqa: BLE001 -- the network may be back at the next look
        return "unknown", f"cannot ask GitHub: {e}"
    lines, state = [], "red"
    for r in runs:
        where = f"{r.get('html_url') or r['id']} (attempt {r['run_attempt']})"
        if r["status"] != "completed":
            state = "going"
            lines.append(f"running: {where}")
            continue
        lines.append(f"{r['conclusion']}: {where}")
        try:
            lines += [f"  {x}" for x in red_jobs(r, rcs.complete_jobs(fetch_jobs(r["id"])), repo)]
        except Exception as e:  # noqa: BLE001
            state = "going" if state == "going" else "unknown"
            lines.append(f"  cannot ask GitHub for its jobs: {e}")
        lines.append(f"  all failed jobs at once: gh run rerun {r['id']} -R {repo} --failed")
    return state, "\n".join(lines or problems)


def wait(sha: str, repo: str, *, fetch_runs, fetch_jobs, limit: float, ci_path: Path = rcs.CI_WORKFLOW_PATH,
         clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
         say: Callable[[str], None] = print) -> list[str]:
    """[] once the commit may be released, else why not. A ci.yml that no wait can make acceptable ends it at once."""
    fatal = rcs.binding_problems(ci_path) or rcs.trigger_problems(ci_path)
    if fatal:
        return fatal
    spent, before, told = {"red": 0.0, "unknown": 0.0}, (None, 0.0), ""      # before: (state, clock) at the last look
    while True:
        problems = rcs.verify(sha, fetch_runs=fetch_runs, fetch_jobs=fetch_jobs, ci_path=ci_path, repo=repo)
        if not problems:
            return []
        state, text = situation(sha, repo, problems, fetch_runs, fetch_jobs)
        now = clock()
        if state != "unknown":
            spent["unknown"] = 0.0
        if state in spent:
            spent[state] += now - before[1] if state == before[0] else 0        # the time between two looks that say the same
            if spent[state] >= limit:
                return [*problems, f"{limit / 3600:g} h " + ("without a green run and without one going" if state == "red" else "without an answer")]
        before = (state, now)
        if state == "red":
            text += (f"\nNOT green, main and the tag are not pushed. A runner failed: re-run its job as above, this goes on by itself "
                     f"(it waits {limit / 3600:g} h while no run is going).\nA real failure: Ctrl-C, then RELEASING.md, 'a red public CI'.")
        if text != told:
            say(f"[await-ci] {text}")
            told = text
        sleep(POLL_SECONDS)


def _token() -> str | None:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        return token
    try:
        r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() or None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="await_candidate_ci.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--wait-hours", type=float, default=6)
    ap.add_argument("--ci", type=Path, default=rcs.CI_WORKFLOW_PATH, help="the workflow file of the commit")
    ns = ap.parse_args(argv)
    token, api = _token(), os.environ.get("GITHUB_API_URL", "https://api.github.com")
    problems = wait(ns.sha, ns.repo, limit=ns.wait_hours * 3600, ci_path=ns.ci,
                    fetch_runs=rcs.github_runs_fetcher(ns.repo, token, api),
                    fetch_jobs=rcs.github_jobs_fetcher(ns.repo, token, api), say=lambda s: print(s, flush=True))
    if problems:
        print("await-ci: RED:", *problems, sep="\n  ", file=sys.stderr)
        return 1
    print(f"await-ci: GREEN -- every required job of ci.yml succeeded at {ns.sha[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
