#!/usr/bin/env python3
"""B6: verify a required CI workflow ran GREEN at the EXACT commit SHA before any publication.

    python scripts/require_ci_success.py [--sha <40-hex>] [--workflow ci.yml]
      # --sha defaults to $GITHUB_SHA; needs $GITHUB_REPOSITORY (+ a token for private repos)

A tag push triggers release.yml, which BUILDS and PUBLISHES but runs no conformance tests -- every
gate lives in ci.yml, which ran on the commit being tagged. Nothing verified that ci.yml
was actually GREEN at that exact commit before npm/PyPI publication; a direct tag push over a red or
skipped CI run would publish anyway.

codex re-review B6 (PARTIAL->closed): comparing only the run's head_sha + overall conclusion accepted
a MANUAL `workflow_dispatch` CI run at the SHA -- where the then push-only packaging job SKIPPED, yet
the overall run was still `success`. (A dispatch now runs that job too, to show it before the push.)
This now verifies each job of the FIXED REQUIRED_CI_JOBS set concluded `success` on its latest attempt in
that run -- not merely the overall run conclusion.

relfast0210: a release runs ci.yml ONCE, dispatched on a candidate branch, before main carries the commit.
So a run counts when it is a push to main, or a dispatch on `candidate/<name>` of the same repository
(`trigger_counts`) -- the latter only while ci.yml does the same work for both triggers
(`trigger_problems`: no dispatch inputs, no required job or step that depends on the trigger or the ref).
Exit 0 GREEN; 1 RED; 2 usage.
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

DEFAULT_WORKFLOW = "ci.yml"
REPO = Path(__file__).resolve().parents[1]
CI_WORKFLOW_PATH = REPO / ".github" / "workflows" / "ci.yml"
PIP_SHARD_INPUTS = REPO / "scripts" / "pip_shard_inputs.json"

# B6 (codex pass-3): the FIXED set of ci.yml jobs whose success is load-bearing for a release, by their
# COMPLETE Actions-API DISPLAY name -- a matrix job is enumerated as EVERY expanded leg, NOT a `<name> (`
# prefix. The prefix + `max()` scheme checked only ONE `Test (...)` leg, so Ubuntu=ok / Windows=fail /
# macOS=ok returned GREEN (the codex reproduction). Now every expected leg must be present and its latest
# attempt successful.
# `bench`/`lighthouse`/`coverage`/`kani` (informational / perf / bounded-model) are deliberately excluded.
# `ci_job_display_names()` recomputes these from ci.yml and `binding_problems()` asserts the set matches,
# so a rename or a matrix change to a required leg fails LOUD (a lint/test can never silently drop a leg).
REQUIRED_CI_JOBS: frozenset[str] = frozenset({
    "Test (ubuntu-latest, 1.94.0)",                # matrix: os x rust, each leg required (no single-leg pass)
    "Test (windows-latest, 1.94.0)",
    "Test (macos-latest, 1.94.0)",
    "pythscribe pip gate",                         # the verdict over the pip gate's pieces, and each piece:
    *(f"pip gate piece ({p})" for p in ("pa01", "pg01", "pg02", "ps01", "ps02", "ps03", "ps04", "ps05", "ps06", "ps07",
                                        "ps08", "ps09", "ps10", "ps11", "ps12")),
    "Lint",
    "Node + browser",
    *(f"CPython differential rows ({leg})" for leg in range(4)),   # matrix: every leg of the corpus split
    "CPython differential verdict",                # every row ran in exactly one slice, and its score
    "Packaging (fresh install)",                   # skipped on pull requests: a skipped leg is RED here
    "Lean proofs",
    "Comparator (independent-kernel re-check)",
    "Kani (bounded model checking)",              # #518 sweep17: CI-only by platform (no Windows Kani)
    "Clone parity (tri-track)",
    "M7 web-parity (frontend from the base wheel)",
})
# B6 (codex pass-5) ROOT FIX -- bind by required job KEY, not merely by display name. Before, binding was
# keyed only on DISPLAY names, so an attacker could delete `jobs.lint` and add a no-op job under key
# `fake-lint` with `name: Lint`: the display name "Lint" still existed, so both `binding_problems()` and
# an all-green `verify()` accepted the run -- a required job replaced by an unrelated one reusing its name.
# The FIXED authority is now the set of ci.yml job KEYS below; each required leg's COMPLETE display-name
# family is DERIVED from these exact keys against ci.yml. A missing/renamed required KEY is RED, a duplicate
# display name across keys is RED (ambiguous binding), and the derived family must equal REQUIRED_CI_JOBS
# exactly (a required leg that vanished, or an added matrix leg not in REQUIRED_CI_JOBS, is RED). These keys
# and REQUIRED_CI_JOBS are pinned to agree with ci.yml by binding_problems() (asserted GREEN on the real
# ci.yml in the test suite), so neither the key set nor the name set can silently drift.
REQUIRED_CI_JOB_KEYS: frozenset[str] = frozenset({
    "test",            # matrix os x rust -> the three Test (<os>, 1.94.0) legs
    "pip-gate",        # -> "pythscribe pip gate" (the verdict)
    "pip-pieces",      # matrix piece -> the "pip gate piece (<id>)" legs; the ids are scripts/pip_shard_inputs.json's
    "lint",            # -> "Lint"
    "node-and-e2e",    # -> "Node + browser"
    "differential-rows",      # matrix leg -> the four "CPython differential rows (<leg>)" legs
    "differential-verdict",   # -> "CPython differential verdict"
    "packaging",       # -> "Packaging (fresh install)" (skipped on pull requests)
    "verification",    # -> "Lean proofs"
    "comparator",      # -> "Comparator (independent-kernel re-check)"
    "kani",            # -> "Kani (bounded model checking)" (#518 sweep17: the release host cannot run Kani)
    "clones",          # -> "Clone parity (tri-track)"
    "web-parity",      # -> "M7 web-parity (frontend from the base wheel)"
})
# A callable `(workflow_file, head_sha) -> [run dicts]` / `(run_id) -> [job dicts]` -- injectable for tests/offline.
RunsFetcher = Callable[[str, str], list[dict]]
JobsFetcher = Callable[[int], list[dict]]


# ----------------------------------------------------------------------------- ci.yml job-name binding (B6)
def _matrix_combos(matrix: dict) -> list[dict]:
    """Every combination of a job's `strategy.matrix` (the cross product of its list dimensions, then
    any `include` rows appended). `exclude` is honoured. ci.yml's only matrix (Test: os x rust) has no
    include/exclude, but the general expansion keeps the binding correct if one is added later."""
    dims = {k: v for k, v in matrix.items() if k not in ("include", "exclude") and isinstance(v, list)}
    keys = list(dims)
    combos = [dict(zip(keys, vals)) for vals in itertools.product(*(dims[k] for k in keys))] if keys else [{}]
    excl = matrix.get("exclude") or []
    combos = [c for c in combos if not any(all(c.get(k) == v for k, v in e.items()) for e in excl)]
    for inc in matrix.get("include") or []:
        merged = False
        for c in combos:
            if all(c.get(k) == v for k, v in inc.items() if k in c):
                c.update(inc)
                merged = True
        if not merged:
            combos.append(dict(inc))
    return combos


def _job_display_names(job_key: str, job: dict) -> list[str]:
    """The Actions-API display name(s) of a job. A matrix job with an explicit `name:` that contains no
    `${{ matrix.* }}` expression is auto-suffixed by GitHub as `<name> (v1, v2, ...)` -- values in
    matrix-declaration order, comma-space separated. A `${{ matrix.k }}` in the name is substituted."""
    name = job.get("name") or job_key
    matrix = ((job.get("strategy") or {}).get("matrix") or {})
    combos = _matrix_combos(matrix)
    if not matrix or combos == [{}]:
        return [name]
    out: list[str] = []
    for c in combos:
        if "${{" in name:
            n = name
            for k, v in c.items():
                n = n.replace("${{ matrix." + k + " }}", str(v)).replace("${{matrix." + k + "}}", str(v))
            out.append(n)
        else:
            out.append(f"{name} (" + ", ".join(str(c[k]) for k in c) + ")")
    return out


def ci_job_display_names(ci_path: Path = CI_WORKFLOW_PATH) -> set[str]:
    """Every job display name ci.yml actually produces (matrix legs expanded)."""
    import yaml  # lazy: only the static binding check needs a YAML parser, not the API path
    ci = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for key, job in (ci.get("jobs") or {}).items():
        if isinstance(job, dict):
            names.update(_job_display_names(key, job))
    return names


def _ci_job_names_by_key(ci_path: Path = CI_WORKFLOW_PATH) -> dict[str, set[str]]:
    """{job key: the COMPLETE set of Actions display names it produces (matrix legs expanded)}."""
    import yaml  # lazy: only the static binding check needs a YAML parser, not the API path
    ci = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
    out: dict[str, set[str]] = {}
    for key, job in (ci.get("jobs") or {}).items():
        if isinstance(job, dict):
            out[key] = set(_job_display_names(key, job))
    return out


def pip_piece_problems(ci_path: Path = CI_WORKFLOW_PATH, inputs: Path = PIP_SHARD_INPUTS) -> list[str]:
    """The matrix of ci.yml's `pip-pieces` job must list exactly the pieces scripts/pip_shard_inputs.json cuts the pip
    gate into, each once. The verdict job would be RED on a difference too (`no record` / `not a piece of the cut`), but
    only at the end of the run; this is the same answer before anything is pushed."""
    import yaml
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import pip_shard_check as c
    finally:
        sys.path.pop(0)
    job = ((yaml.safe_load(ci_path.read_text(encoding="utf-8")) or {}).get("jobs") or {}).get("pip-pieces") or {}
    legs = ((job.get("strategy") or {}).get("matrix") or {}).get("piece")
    want = c.piece_ids(c.load_inputs(inputs))
    if isinstance(legs, list) and sorted(map(str, legs)) == sorted(want):
        return []
    return [f"ci.yml's pip-pieces matrix lists {legs!r}, but {inputs.name} cuts the pip gate into {want} -- every piece "
            f"needs exactly one leg"]


def binding_problems(ci_path: Path = CI_WORKFLOW_PATH) -> list[str]:
    """Bind the required CI jobs to ci.yml by required job KEY (codex pass-5, B6 ROOT FIX):

      (1) KEY EXISTENCE -- every REQUIRED_CI_JOB_KEYS entry must be a real ci.yml job KEY. A required job
          deleted, or its KEY renamed, is RED here -- so the key-substitution attack (delete `jobs.lint`,
          add `fake-lint` with `name: Lint`) can no longer pass: the required KEY `lint` is gone.
      (2) NO DUPLICATE DISPLAY NAMES ACROSS KEYS -- if two job keys expand to the same display name the
          run->required binding is ambiguous (a foreign job could shadow a required one by reusing its
          name) -> RED. This catches keeping `jobs.lint` while ADDING `fake-lint` also named `Lint`.
      (3) EXACT FAMILY -- the COMPLETE display-name family DERIVED from exactly REQUIRED_CI_JOB_KEYS must
          equal REQUIRED_CI_JOBS. A required leg that vanished/renamed (missing) is RED, and an added
          matrix leg on a required job (`freebsd-latest` on `test` -> `Test (freebsd-latest, 1.94.0)`,
          not in REQUIRED_CI_JOBS) is RED -- the required matrix family stays EXACTLY the ci.yml legs.
      (4) THE PIP GATE'S PIECES -- `pip_piece_problems`: the matrix legs are the pieces the gate is cut into."""
    names_by_key = _ci_job_names_by_key(ci_path)
    problems: list[str] = []
    # (1) every required KEY must exist in ci.yml (deletion / KEY rename -> RED)
    for k in sorted(REQUIRED_CI_JOB_KEYS):
        if k not in names_by_key:
            problems.append(f"required CI job KEY {k!r} is not a job of ci.yml (deleted or the KEY renamed?) -- "
                            f"a required job cannot be dropped or replaced by a differently-keyed job reusing its "
                            f"display name (REQUIRED_CI_JOB_KEYS is the authority, not the display name)")
    # (2) no display name produced by more than one KEY (ambiguous run->required binding -> RED)
    name_to_keys: dict[str, set[str]] = {}
    for key, names in names_by_key.items():
        for n in names:
            name_to_keys.setdefault(n, set()).add(key)
    for n, keys in sorted(name_to_keys.items()):
        if len(keys) > 1:
            problems.append(f"CI display name {n!r} is produced by MULTIPLE job keys {sorted(keys)} -- the "
                            f"run->required-job binding is by display name, so a duplicate name lets one job "
                            f"shadow another (e.g. a no-op job reusing a required job's name); rename one")
    # (3) the family DERIVED from exactly the required KEYS must equal REQUIRED_CI_JOBS
    derived: set[str] = set().union(*(names_by_key[k] for k in REQUIRED_CI_JOB_KEYS if k in names_by_key)) \
        if any(k in names_by_key for k in REQUIRED_CI_JOB_KEYS) else set()
    for missing in sorted(REQUIRED_CI_JOBS - derived):
        problems.append(f"required CI job {missing!r} is not produced by any required KEY in ci.yml (renamed / "
                        f"matrix changed / dropped?) -- REQUIRED_CI_JOBS is stale against ci.yml")
    for extra in sorted(derived - REQUIRED_CI_JOBS):
        problems.append(f"ci.yml required job expands to leg {extra!r} that is NOT in REQUIRED_CI_JOBS -- a "
                        f"required matrix family must be EXACTLY the ci.yml legs (add the new leg to "
                        f"REQUIRED_CI_JOBS, or it silently escapes the gate)")
    # (4) the pip gate's legs are the pieces it is cut into
    if "pip-pieces" in names_by_key:
        problems += pip_piece_problems(ci_path)
    return problems


# ----------------------------------------------------------------------------- which runs count (relfast0210)
CANDIDATE_BRANCH = re.compile(r"candidate/.+")
# The conditions a required job may carry: each holds for a push to main and for a dispatch alike. A new one is RED until
# a reviewer adds it here.
TRIGGER_FREE_IFS = frozenset({"github.event_name != 'pull_request'", "${{ !cancelled() }}"})
# What a required job may read about its run: the same for a dispatch and a push of one commit. Anything else of the
# `github` context (or the context as a whole, or indexed), every `inputs`, every other GITHUB_ variable is RED.
GITHUB_FIELDS = frozenset({"sha", "workspace", "run_id", "run_attempt", "repository", "token", "action_path"})
GITHUB_VARS = frozenset({"GITHUB_SHA", "GITHUB_WORKSPACE", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_REPOSITORY", "GITHUB_TOKEN",
                         "GITHUB_PATH", "GITHUB_ENV", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"})
# ... and what a checkout may be told: any other key can put another commit under test than the one the run is for.
CHECKOUT_KEYS = frozenset({"fetch-depth", "persist-credentials"})


def _reads_of_trigger(node, key: str = "") -> list[str]:
    """Every read, in a piece of ci.yml, of something about the run that is not in the two lists above."""
    if isinstance(node, dict):
        return [x for k, v in node.items() for x in _reads_of_trigger(v, str(k))]
    if isinstance(node, list):
        return [x for v in node for x in _reads_of_trigger(v, key)]
    text = str(node)
    out = [v for v in re.findall(r"\bGITHUB_\w+", text) if v not in GITHUB_VARS]
    for expr in [text] if key == "if" else re.findall(r"\$\{\{(.*?)\}\}", text, re.S):
        code = re.sub(r"'(?:[^']|'')*'", "''", expr)
        out += [m.group(0) for m in re.finditer(r"(?<![\w.-])(?:github|inputs)\b(?:\s*\.\s*[\w-]+)?", code, re.I)
                if re.sub(r"\s", "", m.group(0)).lower() not in {f"github.{f}" for f in GITHUB_FIELDS}]
    return out


class Incomplete(Exception):
    """An answer of the Actions API without a field the judgement reads. Absence is never read as a value."""


def _complete(rows, what: str, typed: dict, present: tuple) -> list[dict]:
    if not isinstance(rows, list):
        raise Incomplete(f"the list of {what}s is missing")
    for r in rows:
        bad = [k for k, t in typed.items() if type((r or {}).get(k)) is not t] + [k for k in present if k not in (r or {})]
        if bad:
            raise Incomplete(f"a {what} row has no usable {', '.join(bad)}: {json.dumps(r, default=str)[:200]}")
    return rows


def complete_runs(rows) -> list[dict]:
    return _complete(rows, "run", {"id": int, "head_sha": str, "event": str, "status": str, "run_attempt": int}, ("head_branch", "conclusion"))


def complete_jobs(rows) -> list[dict]:
    return _complete(rows, "job", {"name": str, "run_attempt": int}, ("conclusion",))


def trigger_counts(run: dict, sha: str, repo: str | None) -> bool:
    """Is `run` a run of exactly `sha` that a release may rest on: a push to main, or a dispatch on a candidate branch of
    `repo`. A run that does not say where its branch lives is not a candidate's."""
    if run.get("head_sha") != sha:
        return False
    event, branch = run.get("event"), str(run.get("head_branch") or "")
    if event == "push":
        return branch == "main"
    return (event == "workflow_dispatch" and CANDIDATE_BRANCH.fullmatch(branch) is not None
            and bool(repo) and str((run.get("head_repository") or {}).get("full_name")).lower() == repo.lower())


def trigger_problems(ci_path: Path = CI_WORKFLOW_PATH) -> list[str]:
    """RED lines (empty == a dispatch does the same required work as a push to main). B6 was a required job that runs only
    for a push: the rule 'push to main' stood in for this check."""
    import yaml
    ci = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
    on = ci.get(True, ci.get("on"))                     # YAML 1.1 reads the key `on` as true
    p: list[str] = []
    if not isinstance(on, dict) or "workflow_dispatch" not in on:
        p.append("ci.yml cannot be dispatched (no `workflow_dispatch` under `on:`)")
    elif on["workflow_dispatch"]:
        p.append(f"ci.yml's `workflow_dispatch` declares {on['workflow_dispatch']!r}: an input can change what a dispatched run does")
    jobs = ci.get("jobs") or {}
    todo, seen = sorted(REQUIRED_CI_JOB_KEYS), set()
    while todo:                                         # the required jobs and every job they wait for
        key = todo.pop()
        if key in seen or not isinstance(jobs.get(key), dict):
            continue                                    # (a missing job is binding_problems' line)
        seen.add(key)
        job = dict(jobs[key])
        needs = job.get("needs") or []
        todo += [needs] if isinstance(needs, str) else list(needs)
        cond = job.pop("if", None)
        if cond is not None and cond not in TRIGGER_FREE_IFS:
            p.append(f"required job `{key}` runs if {cond!r}, which is not in TRIGGER_FREE_IFS: it may skip on a dispatch")
        for hit in sorted(set(_reads_of_trigger(job))):
            p.append(f"required job `{key}` reads the trigger or the ref (`{hit}` is not in GITHUB_FIELDS / GITHUB_VARS): a dispatched run may do less")
        for st in job.get("steps") or []:
            if str((st or {}).get("uses", "")).lower().startswith("actions/checkout@"):
                for k in sorted(set((st.get("with") or {})) - CHECKOUT_KEYS):
                    p.append(f"required job `{key}` checks out with `{k}: {st['with'][k]}`: it may test another commit than the run's")
    for hit in sorted(set(_reads_of_trigger([ci.get("env"), ci.get("defaults")]))):
        p.append(f"the workflow's `env` or `defaults` read the trigger or the ref (`{hit}`)")
    return sorted(p)


def github_runs_fetcher(repo: str, token: str | None, api_url: str = "https://api.github.com") -> RunsFetcher:
    def fetch(workflow: str, head_sha: str) -> list[dict]:
        url = (f"{api_url.rstrip('/')}/repos/{repo}/actions/workflows/{urllib.parse.quote(workflow)}/runs?"
               + urllib.parse.urlencode({"head_sha": head_sha, "per_page": 100}))
        req = urllib.request.Request(url, headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        })
        with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 -- fixed https API host
            return json.loads(r.read().decode("utf-8"))["workflow_runs"]
    return fetch


def github_jobs_fetcher(repo: str, token: str | None, api_url: str = "https://api.github.com") -> JobsFetcher:
    def fetch(run_id: int) -> list[dict]:
        jobs: list[dict] = []
        page = 1
        while True:
            url = (f"{api_url.rstrip('/')}/repos/{repo}/actions/runs/{run_id}/jobs?"
                   + urllib.parse.urlencode({"filter": "all", "per_page": 100, "page": page}))
            req = urllib.request.Request(url, headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                **({"Authorization": f"Bearer {token}"} if token else {}),
            })
            with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 -- fixed https API host
                answer = json.loads(r.read().decode("utf-8"))
            chunk = answer["jobs"]
            jobs.extend(chunk)
            if len(chunk) < 100:
                if len(jobs) != answer["total_count"]:          # a lost page could be the one with the red attempt
                    raise Incomplete(f"run {run_id} has {answer['total_count']} job rows, {len(jobs)} were delivered")
                return jobs
            page += 1
    return fetch


def required_job_problems(jobs: list[dict]) -> list[str]:
    """B6: EVERY REQUIRED_CI_JOBS leg (by its COMPLETE display name) must be present, and its LATEST
    attempt must have concluded success. A matrix leg is matched EXACTLY -- so a run where one leg
    (Windows) failed while the siblings (Ubuntu/macOS) passed is RED, and a leg that never ran (a
    manual-dispatch skip) is RED. Grouping by complete name means no `max()` over a prefix can hide a
    failed sibling leg (the codex pass-3 reproduction).

    B6 (codex pass-6): the selection at the latest attempt is WORST-CONCLUSION-WINS over duplicate
    rows, NOT list order. If the API returns two rows for the same display name at the SAME attempt
    (a duplicate), a `success` row can no longer mask a `failure` row merely by appearing first (or
    last) -- ANY non-success row at the selected attempt is RED. Fail closed on duplicate disagreement:
    the release gate never trusts an order-of-arrival tie-break."""
    # name -> {attempt -> [conclusion, ...]} : keep EVERY row (do not collapse duplicates to one rep).
    by_name: dict[str, dict[int, list]] = {}
    try:
        complete_jobs(jobs)
    except Incomplete as e:
        return [f"{e} -- the latest attempt of a job cannot be told"]
    for j in jobs:
        by_name.setdefault(j["name"], {}).setdefault(j["run_attempt"], []).append(j["conclusion"])
    p: list[str] = []
    for required in sorted(REQUIRED_CI_JOBS):
        attempts = by_name.get(required)
        if not attempts:
            p.append(f"required CI job `{required}` did not run in this CI run (skipped, or a matrix leg missing?) -- do NOT publish over a partial CI run")
            continue
        latest_attempt = max(attempts)
        conclusions = attempts[latest_attempt]
        # WORST-conclusion-wins: any non-success row at the selected attempt fails the leg, regardless
        # of order or of how many duplicate rows agree (codex pass-6: no success-first GREEN masking).
        bad = [c for c in conclusions if c != "success"]
        if bad:
            extra = f" ({len(conclusions)} rows at that attempt, {len(bad)} non-success)" if len(conclusions) > 1 else ""
            p.append(f"required CI job `{required}` (attempt {latest_attempt}) concluded {bad[0]!r}, not success{extra}")
    return p


def verify(sha: str, *, workflow: str = DEFAULT_WORKFLOW, fetch_runs: RunsFetcher, fetch_jobs: JobsFetcher | None = None,
           ci_path: Path = CI_WORKFLOW_PATH, repo: str | None = None) -> list[str]:
    """RED lines (empty == GREEN). Requires a completed+successful run at EXACTLY `sha` that `trigger_counts` (a
    push to main, or a dispatch on a candidate branch of `repo`; without `repo` only the push), AND every REQUIRED_CI_JOBS leg green in it. B6 (codex pass-3): `fetch_jobs`
    is MANDATORY -- with no jobs fetcher the run's per-leg success cannot be verified, so it FAILS
    CLOSED (never a runs-only GREEN that trusts the overall conclusion of a partial matrix).

    B6 (codex pass-4): the EXACT ci.yml matrix-family binding (`binding_problems`) now runs INSIDE
    production `verify()` -- not only in the offline lint -- so a drift (a new/renamed required leg, a
    silently-widened required matrix) fails the release gate itself, before any run is trusted."""
    bp = binding_problems(ci_path)
    if bp:
        return bp  # a stale/widened required-job binding is fatal: never verify against a drifted contract
    if not sha:
        return ["no commit SHA to verify CI against (GITHUB_SHA / --sha is empty)"]
    if fetch_jobs is None:
        return ["no jobs fetcher supplied -- the per-leg CI job set cannot be verified; fail closed "
                "(never publish over a run whose individual required jobs were not checked)"]
    try:
        runs = complete_runs(fetch_runs(workflow, sha))
    except Exception as e:  # noqa: BLE001 -- an unreachable CI API is a FAILURE, never a pass
        return [f"could not query `{workflow}` runs at {sha}: {e}"]
    tp = trigger_problems(ci_path)
    ok = [r for r in runs
          if trigger_counts(r, sha, repo) and r["status"] == "completed" and r["conclusion"] == "success"
          and not (tp and r["event"] != "push")]
    if not ok:
        seen = [{"event": r["event"], "branch": r["head_branch"], "status": r["status"], "conclusion": r["conclusion"]}
                for r in runs if r["head_sha"] == sha] or "none at this sha"
        return [f"no completed+successful PUSH-to-main `{workflow}` run, nor one dispatched on a candidate branch, at "
                f"commit {sha} (found {seen}) -- do NOT publish over a red / skipped / absent required CI run",
                *(f"no dispatched run can count: {x}" for x in tp)]
    # Verify the fixed required job set individually in each matching run: it could still skip / fail a required leg.
    problems: list[str] = []
    for run in sorted(ok, key=lambda r: r["run_attempt"], reverse=True):
        rid = run["id"]
        try:
            jobs = fetch_jobs(rid)
        except Exception as e:  # noqa: BLE001
            problems = [f"could not query jobs of run {rid}: {e}"]
            continue
        jp = required_job_problems(jobs)
        if not jp:
            return []  # this matching run has every required job green
        problems = [f"CI run {rid}: {x}" for x in jp]
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="require_ci_success.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("--sha", default=os.environ.get("GITHUB_SHA", ""))
    ap.add_argument("--workflow", default=DEFAULT_WORKFLOW)
    ns = ap.parse_args(argv)
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        print("require_ci_success: GITHUB_REPOSITORY is not set", file=sys.stderr)
        return 2
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    problems = verify(ns.sha, workflow=ns.workflow, repo=repo,
                      fetch_runs=github_runs_fetcher(repo, token, api_url),
                      fetch_jobs=github_jobs_fetcher(repo, token, api_url))
    if problems:
        print("require_ci_success: RED:", file=sys.stderr)
        for x in problems:
            print(f"  {x}", file=sys.stderr)
        return 1
    print(f"require_ci_success: GREEN -- `{ns.workflow}` has a completed+success run (main or a candidate branch) at {ns.sha[:12]} with every required job green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
