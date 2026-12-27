#!/usr/bin/env python3
"""gate_registry.py -- the release-gate REGISTRY: "an unpaired gate is a blocker", made mechanical (#482).

The `vacuous-verification` class (#482): a gate reports GREEN without its property holding. It recurred
(Lean checkCert vacuity, E7 shrinkable net, E3 never-exercised runtime path, harness --skip-smoke/--no-tests,
the drift gate that ran nowhere, #498's one-sided literal) because "every gate ships a paired failing control"
was PROSE. This file makes it a failing gate:

  check   [--tree dev|public|auto]  static meta-check over the REAL tree:
     R1 every registered gate has a paired negative control (a test fn that exists AND asserts, a selftest
        command that its entrypoints actually run, a sabotage drill below, or an in-run built-in control whose
        marker text is present) -- OR an explicit, reasoned waiver. The waiver count is RATCHETED
        (WAIVER_CEILING): a new waiver cannot be added silently.
     R2 every entrypoint a gate claims actually runs it (the command appears on a NON-comment line), and
        no entrypoint line that runs it carries a narrowing flag (--only, --capture, --skip-*, || true, ...).
        OWNS (opus r4 S-1): every line of an entrypoint matching a row's `owns` pattern must run the full,
        un-narrowed command. COND (opus r4 S-2): in a shell entrypoint a gate line runs UNCONDITIONALLY (not under
        if/elif/else/while/for/case, not right of `&&`/`||`) unless its exact condition is a reasoned COND_OK.
        ARGV_RULES: every resolved invocation of a rule-bearing script (drift_check.py) from ANY driver carries
        its required flags and none of its forbidden ones (no in-run `--declare`/`--ack-*`/`--accept-*`).
     R3 discovery BY FILE (opus r3 B2): every executable script under scripts/ tools/ verification/ npm/, every
        test-drill entrypoint under tests/, and every `-m`-runnable pythscribe module is a registered gate file,
        a registry entrypoint, or EXEMPT-with-reason. R3b TRANSITIVE resolution (opus r4 B-1): every command the
        gate DRIVERS run is shell-parsed and followed through every indirection (npm run/test/lifecycle scripts
        in ANY package.json, npx, `python -m`, node/bash/sh/pwsh files, `bash -c`, heredoc shells, `source`,
        `eval`, `find -exec`, "$@" wrapper functions, CIBW_*_COMMAND env values), and every TERMINAL it reaches
        (a script, a test file/dir, or a `run:<cwd>:<tool> <sub>` tool invocation) is registered or EXEMPT;
        anything it cannot resolve is RED (fail closed) unless a matched, reasoned UNRESOLVED_OK waiver names it;
        stale / double-listed exemptions and waivers are RED. MODEL BOUNDARY (explicit, opus r4 N3): inline code
        (`python -c`, `python - <<EOF`, `node -e`, `pwsh -Command`) is counted, not resolved; .py/.mjs/.ps1
        scripts are terminals (their own subprocesses are R3's file-discovery job); container-internal argv
        (`docker run/exec`) is not followed -- so "resolved" never means "every inline line was checked".
     (every drill must pin its SPECIFIC RED reason -- `expect` -- or R1 is RED; opus r3 S1)
     R4 scope: in the DEV tree every gate/control/entrypoint file exists; in the PUBLIC (scrubbed) tree every
        public gate exists and every dev-only one is absent (a deleted public gate is RED in both trees).
     R5 Lean parity: every command ci.yml's `verification` job runs (ci.yml is FROZEN) also appears in
        scripts/lean_gate.sh (the local authority release.sh runs) -- the two entrypoints cannot drift.
  controls [--tier py|node|bin|lean|all] [--only-drill ID]
     runs the SABOTAGE DRILLS: each copies the gate's inputs to a temp root, runs the gate GREEN-BEFORE on the
     unmutated copy (so a drill can never "pass" because the gate fails for an unrelated reason), applies ONE
     mutation, and REQUIRES the planted-reason RED: the pinned exit code, every `expect` text, no `forbid`
     text, no crash marker (a Traceback / import error is a FAILED control). A drill's vacuity TWINS neuter
     the gate itself and REQUIRE the drill to FAIL (the drill is bound to the property). A prerequisite that
     is missing is a FAILURE here, never a skip (the tier is only selected by the caller); a `dev`-scope drill
     is not run on the public tree, where R4 proves its gate is absent.
  inject   [--controls] [--driver D ...] [--gate G ...] [--pairs]   (scripts/gate_fault_injection.py; opus r5 B-1)
     the RUNTIME authority: FAULT INJECTION on the REAL local drivers (release.sh, lean_gate.sh, pip_suite_gate.sh,
     .githooks/pre-push, pretag_gate.py), byte-identical, under PATH shims / a subprocess interposition -- for every
     (gate, driver) pair the transitive resolver derives, "G fails => D fails, attributably to G", the dual "no
     fault => D GREEN and every pair observed", and (--controls) every reviewer escape form planted around a real
     gate line makes the drill itself RED. Static shell analysis (r3 spellings, r4 npm indirection, r5 status
     swallowing) cannot close that class; R2 STATUS below stays as the cheap early lint.
     R2 STATUS (static lint, opus r5): a gate line's exit status is BOUND -- top level, not `!`, not an if/while
        condition, not `&`, not in `set +e`, not the left of `&&`, not a non-last `( ... ) ||` member without its
        own handler, and any `|| handler` is die/fail/exit N -- in shell entrypoints AND workflow `run:` bodies.
     R2 EXIT (static lint, opus r6 B-1): no SUCCESS exit (`exit 0` / bare `exit` / `exit $v` / `return 0`) is reachable
        BEFORE a shell driver's last registered gate line (EXIT_OK allowlists one with a reason; stale = RED). The
        runtime dual is the drill's PROBE-FLIP arm: every non-gate stubbed call (and every planted artifact) is
        failed/removed in turn and the driver must either FAIL or still run every gate site it ran GREEN.
     R7 DRIVER COVERAGE (opus r6 S-2): every entrypoint a registered row claims, and every file terminal that itself
        spawns registered gates by literal (a Python/node/PowerShell sub-driver, OPAQUE to the drill's interpreter
        stub), has a fault-injection DriverSpec or a reasoned DRIVER_SKIPS entry; an unlisted driver is RED.
     SITES (opus r6 S-1): the resolver records every invocation SITE (file:line, conditional / dead) so the drill
        binds per (gate, site), never per needle -- a same-needle sibling cannot keep a dead site "observed".
  list     print the registry.

Entrypoints: scripts/release.sh Phase 3 runs `check --tree dev` + `controls --tier all`; the pip gate
(`scripts/pip_suite_gate.sh`, run by BOTH release.sh Phase 6 on the scrubbed tree and ci.yml) runs
tests/pythscribe/test_gate_registry.py, which runs `check --tree auto` + the `py`/`node` drills AND this
file's own negative controls (unpaired entry / missing control fn / unwired entrypoint / narrowing flag /
unregistered gate script / deleted public gate / no-op drill / Lean-parity gap -> each RED).
Exit: 0 = pass; 1 = violation; 2 = usage/prerequisite error.
"""
from __future__ import annotations

import argparse
import bisect
import dataclasses
import fnmatch
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))      # `import gate_fault_injection` (the inject subcommand)

# ------------------------------------------------------------------------------------------ entrypoints
EP = {
    "release.sh": "scripts/release.sh",
    "lean_gate.sh": "scripts/lean_gate.sh",
    "branded_gate.sh": "scripts/branded_gate.sh",
    "pip_suite_gate.sh": "scripts/pip_suite_gate.sh",
    "pretag_gate.py": "scripts/pretag_gate.py",
    "ci.yml": ".github/workflows/ci.yml",
    "release.yml": ".github/workflows/release.yml",
    "publish-pypi.yml": ".github/workflows/publish-pypi.yml",
    "native_macos.sh": "scripts/acceptance/native_macos.sh",
    "verify_runtime_mirror.py": "scripts/verify_runtime_mirror.py",
    "test_runtime_payload.py": "tests/pythscribe/test_runtime_payload.py",
    "pre-push": ".githooks/pre-push",
}
# What the public mirror strips is decided by ONE authority -- scripts/make-public-snapshot.sh's populate() -- and
# READ from it (opus r7 B-1: a second hand-kept list drifted: R7's stale-entry arm, the per-platform pin test and
# three older tests went RED on the scrubbed tree because they assumed dev-only files). On a DEV tree the strip set
# is parsed from the script (`scrub_strip_set`); on a PUBLIC tree the script itself is stripped, so the observable is
# absence: a registry-declared path that is absent from a public tree was stripped (every declared path must EXIST on
# the dev tree -- R4 dev / R2 / R3 stale -- and R4 binds each row's scope to the parsed set, so "absent on public"
# cannot mean "deleted on dev" without the dev check going RED first).
SCRUB_SCRIPT = "scripts/make-public-snapshot.sh"
SCRUB_DEST = "$dest/"
# Variables that name the repo root (besides any variable assigned `$(git rev-parse --show-toplevel)`).
# _GATE_ROOT: the run's tree root held by scripts/gate_lib.sh as UNEXPORTED state (opus r8: the runner no longer
# exports GATE_RUN_ROOT -- the context is a per-child handoff, never ambient; the library's own `cd "$_GATE_ROOT"` is
# the one use).
ROOT_VARS = frozenset({"GITHUB_WORKSPACE", "_GATE_ROOT"})


def ep_of_file(rel: str) -> str | None:
    return next((k for k, v in EP.items() if v == rel), None)


@dataclass(frozen=True)
class StripSet:
    paths: frozenset                        # repo-relative paths (files or dirs) the scrub `rm`s
    names: tuple                            # (basename glob, dirs_only, under-prefix) from `find ... -name X -delete/-exec rm`


_STRIP_CACHE: dict = {}


def scrub_strip_set(root: Path) -> StripSet | None:
    """Parse populate()'s `rm -rf/-f "$dest/<path>"` and `find "$dest[/sub]" [-type d] -name <glob> ... -delete |
    -exec rm` commands of the REAL scrub script. None when the script is absent (a public tree)."""
    p = root / SCRUB_SCRIPT
    if not p.is_file():
        return None
    key = (str(p), p.stat().st_mtime_ns)
    if key in _STRIP_CACHE:
        return _STRIP_CACHE[key]
    paths, names = set(), []
    for c in _flat_cmds(p.read_text(encoding="utf-8", errors="replace")):
        w = [x[1] for x in c.words]
        if not w:
            continue
        if w[0] == "rm":
            paths |= {a[len(SCRUB_DEST):].rstrip("/") for a in w[1:] if a.startswith(SCRUB_DEST)}
        elif w[0] == "find" and len(w) > 1 and w[1].startswith(SCRUB_DEST.rstrip("/")):
            under = w[1][len(SCRUB_DEST):].strip("/")
            dirs_only = any(w[i] == "-type" and w[i + 1] == "d" for i in range(len(w) - 1))
            name = next((w[i + 1] for i in range(len(w) - 1) if w[i] == "-name"), None)
            deletes = "-delete" in w or ("-exec" in w and "rm" in w[w.index("-exec") + 1:])
            if name and deletes:
                names.append((name, dirs_only, under))
    ss = StripSet(frozenset(paths), tuple(names))
    _STRIP_CACHE[key] = ss
    return ss


def stripped(root: Path, rel: str, kind: str | None = None) -> bool:
    """Is `rel` absent from the public mirror? DEV tree: by the parsed strip set; PUBLIC tree: by absence."""
    import fnmatch
    kind = tree_kind(root) if kind is None else kind
    rel = rel.replace("\\", "/").strip("/")
    if kind == "public":
        return not (root / rel).exists()
    ss = scrub_strip_set(root)
    if ss is None:
        return False
    if any(rel == p or rel.startswith(p + "/") for p in ss.paths):
        return True
    parts = rel.split("/")
    for glob, dirs_only, under in ss.names:
        if under and not rel.startswith(under + "/"):
            continue
        comps = parts[:-1] if dirs_only else parts
        if any(fnmatch.fnmatch(x, glob) for x in comps):
            return True
    return False


# A.16 "count, don't time": the pinned EXPECTED counts the drivers / the receipt verifier compare MEASURED numbers
# against (scripts/expected_counts.json; per platform -- cfg(windows)/cfg(unix) tests; a platform with no measured
# pin is a prerequisite error, exactly as release.sh dies on it).
EXPECTED_COUNTS = "scripts/expected_counts.json"
PLATFORM_KEY = {"win32": "windows", "linux": "linux", "darwin": "macos"}


class Prereq(Exception):
    pass


def expected_count(root: Path, key: str = "cargo_test_workspace", platform: str | None = None) -> int:
    p = root / EXPECTED_COUNTS
    if not p.is_file():
        raise Prereq(f"{EXPECTED_COUNTS} missing (the pinned counts)")
    doc = json.loads(p.read_text(encoding="utf-8"))
    pins = doc.get(key)
    plat = platform or PLATFORM_KEY.get(sys.platform, sys.platform)
    if not isinstance(pins, dict):
        raise Prereq(f"{EXPECTED_COUNTS}: {key} must be a map keyed by platform (windows/linux/macos)")
    n = pins.get(plat)
    if not isinstance(n, int) or n <= 0:
        raise Prereq(f"{EXPECTED_COUNTS}: no positive {key} pin for platform {plat!r} (measure it there and add the "
                     f"value in a reviewed change)")
    return n

# Narrowing / neutering tokens that must never sit on an entrypoint line that runs a gate.
FORBID_GLOBAL = ("--only", "--capture", "--update-baseline", "--skip-", "--no-tests", "--limit",
                 "--accept-drops", "--no-anchor", "|| true", "continue-on-error")

# ------------------------------------------------------------------------------------------ registry
# control kinds:
#   ("test", "path::fn")          a test fn that must exist and contain an assertion
#   ("selftest", "cmd substring")  a self-test command that must run in EVERY entrypoint of the gate
#   ("drill", "drill-id")          a sabotage drill in DRILLS (run by `controls`)
#   ("builtin", "path", "marker")  an in-run control: `marker` text must be present in `path`
# waiver: {"reason": ..., "followup": "..."} -- counted against WAIVER_CEILING.
G = dict  # readability


def _gate(id, files, cmd, entrypoints, controls=(), scope="public", waiver=None, advisory=False, forbid=(),
          local_waiver=None, owns=None, needle=None, count=None, rides=None, parent_run=False, unwired=None):
    # needle: the RUNTIME argv needle when the static `cmd` carries a shell variable (`-m pytest $PYTEST_PATHS` in the
    #         driver text vs `pytest tests/pythscribe` in the actual argv) -- the fault drill and the receipt verifier
    #         bind on it; `cmd` stays the static wiring needle (R2 / R8). Default: the cmd itself.
    # count:  A.16 -- {"re": <regex with ONE group>, "pin": <expected_counts.json key>}: the sum of the group over the
    #         gate's receipt log must equal the platform pin (the receipt verifier checks it).
    # rides:  the id of the HOST row whose ONE `gate <host>` line runs this row (it has no gate line and no manifest
    #         site of its own -- e.g. a pytest slice of the pip-suite body). gate_fault_injection.derive_pairs attaches
    #         the rider to every host (gate, driver) pair (Pair.riders), so faulting the host line is the rider's
    #         drill; `check` (R2 RIDES, `rides_problems`) proves the claim: the host exists and does not ride, the
    #         rider's entrypoints and runtime needle are the host's, every rider file lies under a host file, and no
    #         manifest site names the rider.
    # parent_run / unwired (#578): the ONLY two ways a row may have an EMPTY entrypoint list (R6). `parent_run=True`:
    #         the row runs in the PARENT of every shell driver (scripts/gate_lib.sh's runner) -- checked, never trusted:
    #         its cmd must sit on a code line of scripts/gate_lib.sh. `unwired={"until": <milestone>, "followup":
    #         <#issue>}`: the row runs nowhere yet; it counts against WAIVER_CEILING like a waiver (it is not paired).
    return G(id=id, files=list(files), cmd=cmd, entrypoints=list(entrypoints), controls=list(controls),
             scope=scope, waiver=waiver, advisory=advisory, forbid=list(forbid), local_waiver=local_waiver,
             owns=owns or {}, needle=needle, count=count, rides=rides, parent_run=parent_run, unwired=unwired)


FU = "#518 (next #482 tranche: pair the still-unpaired shipped gates)"
# R6 (fable r2 #8): a gate that runs ONLY in ci.yml is not a local release gate (dev Actions are dead; release.sh
# is the gate). Such a row must carry an explicit `local_waiver` (ratcheted by LOCAL_WAIVER_CEILING).
CI_ONLY = "CI-only: a ci.yml `node-and-e2e`/`verification`-job step not mirrored in release.sh (#518)"

GATES: list[dict] = [
    # ---- the gate infrastructure itself -----------------------------------------------------------------
    # release.sh runs the script whole; ci.yml runs it in pieces (its `pip-pieces` job, scripts/pip_shard_run.py) and its
    # `pip-gate` job runs the checker that decides whether the pieces amount to the script on that commit.
    _gate("pip-suite", ["scripts/pip_suite_gate.sh", "scripts/pip_shard_check.py"],
          {"release.sh": "scripts/pip_suite_gate.sh", "ci.yml": "scripts/pip_shard_check.py check"}, ["release.sh", "ci.yml"],
          [("test", "tests/pythscribe/test_gate_infra.py::test_required_mode_turns_a_skipped_oracle_red"),
           ("test", "tests/pythscribe/test_gate_registry.py::test_pip_gate_full_mode_closes_the_narrowing_channels"),
           ("test", "tests/pip_shards/test_pip_shard_check.py::test_red_a_piece_dropped"),
           ("test", "tests/pythscribe/test_ci_pip_pieces.py::test_control_matrix_and_inputs_that_differ_are_red")]),
    # opus r7 B-2: the pytest BODY of the pip suite is its own row, so the `if command -v twine; then <pytest>; fi`
    # form leaves no receipt (the pip-suite row's receipt is written by release.sh around the whole script, which
    # prints FULL PASS even when the pytest line was skipped). `needle`: the static line spells `$PYTEST_PATHS`.
    _gate("pip-suite-pytest", ["tests/pythscribe", "tests/assurance", "tools/two_host_selection.py", "tools/skip_allowlist.py"],
          "-m pytest $PYTEST_PATHS", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_gate_registry.py::test_receipts_verify_red_on_missing_stale_extra_and_unallowlisted"),
           # #518 sweep17: the SKIP ratchet (every skip form recorded; an unlisted / stale / reason-drifted skip RED)
           ("test", "tests/pythscribe/test_skip_allowlist.py::test_skip_allowlist_records_every_skip_form_and_no_xfail"),
           ("test", "tests/pythscribe/test_skip_allowlist.py::test_skip_allowlist_green_on_the_recorded_list_and_each_plant_is_red"),
           # #518 sweep17: PYTHSCRIBE_SKIP_PACKAGING has ONE reader (_packaging_switch.py); a planted reader is RED
           ("test", "tests/pythscribe/test_packaging_switch.py::test_packaging_switch_control_planted_reader_is_red"),
           ("test", "tests/pythscribe/test_packaging_switch.py::test_packaging_switch_verdicts_follow_the_release_rule"),
           ("test", "tests/pythscribe/test_gate_registry.py::test_fault_injection_drill_red_on_each_escape_form")],
          needle="pytest tests/pythscribe", forbid=("--deselect", "--maxfail", " -x ", "--lf", "--ff", "--co")),
    # spine M5 (spec 23-09-26 R-A3-2, V-A3-1 / V-A3-2): the two-host engine gate -- wasmtime vs Chicory 1.7.5 (interpreter
    # + bytecode compiler; the jars pinned by sha256 in pip_suite_gate.sh's CHICORY_JARS, a JDK REQUIRED) over >= 10
    # engine kernels; rides the ONE pip-suite pytest body, whose driver also checks the positive test's executed-case
    # markers against its pinned TWO_HOST_KERNELS x TWO_HOST_LEGS inventory (a skipped / shrunk run is RED). A JVM
    # leg's marker names the engine the harness OBSERVED executing (the instance's machine + the interpreter's
    # instruction count), never the requested leg. In a FULL run (release.sh Phase 6, CI) the markers are required
    # UNCONDITIONALLY, decided from the mode before pytest; only a PARTIAL run may be exempted, by the
    # tools.two_host_selection plugin's verdict on the pip-suite-pytest line (pytest's own collection, fail closed).
    _gate("two-host-chicory", ["tests/pythscribe/data_engine/test_two_host.py",
                               "tests/pythscribe/data_engine/chicory/TwoHost.java"],
          "-m pytest $PYTEST_PATHS", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/data_engine/test_two_host.py::test_two_host_control_host_import_fails_to_instantiate_on_chicory"),
           ("test", "tests/pythscribe/data_engine/test_two_host.py::test_two_host_control_import_rule_authority_off_fails_on_chicory"),
           ("test", "tests/pythscribe/data_engine/test_two_host.py::test_two_host_control_shipped_crossing_faults_are_red"),
           ("test", "tests/pythscribe/data_engine/test_two_host.py::test_two_host_control_dict_kernel_refused_at_admission"),
           ("test", "tests/pythscribe/data_engine/test_two_host.py::test_two_host_control_mutated_kernel_is_red"),
           ("test", "tests/pythscribe/data_engine/test_two_host.py::test_two_host_control_count_gate_and_scan_exclusions_are_red"),
           ("test", "tests/pythscribe/data_engine/test_two_host.py::test_two_host_control_comparator_is_union_keyed"),
           ("test", "tests/pythscribe/data_engine/test_two_host.py::test_two_host_control_missing_chicory_fails_under_require_oracle"),
           ("test", "tests/pythscribe/test_two_host_requirement.py::test_two_host_requirement_full_is_unconditional_over_every_cell")],
          needle="pytest tests/pythscribe", forbid=("--deselect", "--maxfail", " -x ", "--lf", "--ff", "--co"),
          rides="pip-suite-pytest"),
    # A.7a O0/O1 (spec 08-10-26-lib-a7a-adapter-operability, D-6): the operability runner rides the ONE exit
    # authority, the pip-suite pytest body (class 2 + class 3 only; cell verdicts are rows, never asserts).
    _gate("a7a-operability", ["tests/pythscribe/operability/test_a7a_o0_matrix.py", "tests/pythscribe/operability/test_a7a_o1_kn.py", "tests/pythscribe/operability/a7a_matrix.py"],
          "-m pytest $PYTEST_PATHS", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/operability/test_a7a_o0_matrix.py::test_v_t1_controls_each_plant_goes_red"),
           ("test", "tests/pythscribe/operability/test_a7a_o0_matrix.py::test_v_ex1_c_a_runner_that_asserts_on_a_verdict_breaks_leg_a"),
           ("test", "tests/pythscribe/operability/test_a7a_o0_matrix.py::test_v_ex1_d_controls_mutant_row_writer_and_mutant_comparator"),
           ("test", "tests/pythscribe/operability/test_a7a_o0_matrix.py::test_v_m2_single_producer_strict_count_and_each_plant"),
           ("test", "tests/pythscribe/operability/test_a7a_o0_matrix.py::test_v_ex1_d_unclaimed_cell_silent_mismatch_fails_the_exit"),
           ("test", "tests/pythscribe/operability/test_a7a_o0_matrix.py::test_s5_record_of_another_kernel_is_an_integrity_failure"),
           ("test", "tests/pythscribe/operability/test_a7a_o1_kn.py::test_b1_per_call_python_work_is_counted_and_capped"),
           ("test", "tests/pythscribe/operability/test_a7a_o1_kn.py::test_v_m2_module_sha_is_from_the_instantiated_bytes"),
           ("test", "tests/pythscribe/operability/test_a7a_o1_kn.py::test_v_w2_controls_each_mutant_goes_red")],
          needle="pytest tests/pythscribe", forbid=("--deselect", "--maxfail", " -x ", "--lf", "--ff", "--co"),
          rides="pip-suite-pytest"),
    # A.4 A4-0 (spec 22-10-26-lib-a4-string-subset, plan A4-0; "the oracle and the gates first, no product change"):
    # the four gates ride the ONE pip-suite pytest body (release.sh Phase 6 + ci.yml run scripts/pip_suite_gate.sh).
    # V-A4-0: the string differential harness (CPython 3.14.7 / the JS twin / the WASM kernel on wasmtime / through
    # the node glue) -- its generator, reachability-rule and comparator mutants each go RED.
    _gate("a4-string-harness", ["tests/pythscribe/strings/a4_harness.py", "tests/pythscribe/strings/_a4gen.py",
                                "tests/pythscribe/strings/_a4legs.py", "tests/pythscribe/strings/_a4reach.py",
                                "tests/pythscribe/strings/a4_pinned_counts.json",
                                "tests/pythscribe/strings/test_a4_0_harness.py"],
          "-m pytest $PYTEST_PATHS", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/strings/test_a4_0_harness.py::test_v_a4_0_generator_mutants_are_red"),
           ("test", "tests/pythscribe/strings/test_a4_0_harness.py::test_v_a4_0_unreachable_witness_selftest_is_red"),
           ("test", "tests/pythscribe/strings/test_a4_0_harness.py::test_v_a4_0_cross_lowering_witness_selftest_is_red"),
           ("test", "tests/pythscribe/strings/test_a4_0_harness.py::test_v_a4_0_reachability_rule_rejects_each_malformed_pairing"),
           ("test", "tests/pythscribe/strings/test_a4_0_harness.py::test_v_a4_0_comparator_mutants_are_red"),
           ("test", "tests/pythscribe/strings/test_a4_0_harness.py::test_v_a4_0_wrong_none_spot_mutant_is_red"),
           # A4-R: both WASM legs admit EXACTLY the A4-R kernels (a lost admission is RED)
           ("test", "tests/pythscribe/strings/test_a4_0_harness.py::test_v_a4_r_lost_admission_is_red")],
          needle="pytest tests/pythscribe", forbid=("--deselect", "--maxfail", " -x ", "--lf", "--ff", "--co"),
          rides="pip-suite-pytest"),
    # A.4 A4-R (plan A4-R exit; validation V-A4-1 / V-A4-3 / V-A4-4 / V-A4-5): the exit witness on pip wasmtime, the
    # node glue, the shim (node + Chromium; Firefox / WebKit PENDING when not installed) == CPython, and the strict
    # codec + `str_layout` on every host with each paired mutant RED (the codegen mutants through the test-faults
    # pyths, the pip mutants through PYTHSCRIBE_TEST_FAULT, the shim mutants as served copies). The in-crate wasmi
    # controls (crates/pyths_codegen_wasm/src/str_view_controls.rs) ride `cargo test`.
    _gate("a4r-boundary", ["tests/pythscribe/strings/test_a4r_boundary.py", "tests/pythscribe/strings/_a4r.py"],
          "-m pytest $PYTEST_PATHS", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/strings/test_a4r_boundary.py::test_v_a4_3_call_the_wrapper_is_red_on_the_shipped_hosts"),
           ("test", "tests/pythscribe/strings/test_a4r_boundary.py::test_v_a4_4_control_replacement_encoder_is_red"),
           ("test", "tests/pythscribe/strings/test_a4r_boundary.py::test_v_a4_4_control_lenient_decoder_is_red"),
           ("test", "tests/pythscribe/strings/test_a4r_boundary.py::test_v_a4_4_control_zero_is_empty_is_red"),
           ("test", "tests/pythscribe/strings/test_a4r_boundary.py::test_v_a4_4_control_bom_stripped_is_red"),
           ("test", "tests/pythscribe/strings/test_a4r_boundary.py::test_v_a4_4_control_copy_drift_is_red"),
           ("test", "tests/pythscribe/strings/test_a4r_boundary.py::test_v_a4_5_every_host_refuses_a_foreign_str_layout_and_the_skip_mutants_are_red"),
           ("test", "tests/pythscribe/strings/test_a4r_boundary.py::test_v_a4_5_the_str_ledgers_agree_and_the_unappended_control_is_red"),
           # A4-R Fable r1: S-4 (the glue legs as named gates), S-1 (the counted-docstring compile), S-2 (R-A4-80's
           # closed tag set: an unlisted tag / a dropped spec name)
           ("test", "tests/pythscribe/strings/test_a4r_boundary.py::test_v_a4_4_control_glue_bom_sniffing_codec_is_red"),
           ("test", "tests/pythscribe/strings/test_a4r_boundary.py::test_v_a4_5_control_glue_str_layout_skip_is_red"),
           ("test", "tests/pythscribe/strings/test_a4r_boundary.py::test_s1_control_counted_docstring_is_red_through_the_shipped_compiler"),
           ("test", "tests/pythscribe/strings/test_a4r_boundary.py::test_s2_control_unlisted_tag_and_dropped_spec_name_are_red")],
          needle="pytest tests/pythscribe", forbid=("--deselect", "--maxfail", " -x ", "--lf", "--ff", "--co"),
          rides="pip-suite-pytest"),
    # A.4 A4-O O.4 (V-A4-7): the UTF-8 deviation law bound to the SHIPPED `str.find` kernel; its kernel mutants and the
    # pin-dropped drill run in the same invocation and as the pytest controls below
    _gate("utf8-find-shipped-binding", ["verification/utf8_find_shipped_binding.py",
                                        "tests/pythscribe/strings/test_a4o_utf8_binding.py"],
          "verification/utf8_find_shipped_binding.py", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/strings/test_a4o_utf8_binding.py::test_v_a4_7_kernel_mutants_m1_m2_m4_are_red"),
           ("test", "tests/pythscribe/strings/test_a4o_utf8_binding.py::test_v_a4_7_pin_reader_reads_every_pin_and_the_dropped_pin_is_red")]),
    # spine ML L.1 (V-L1): the B1 overflow fold bound to the SHIPPED engine=wasm (Lean pins == pyths Series.map /
    # DataFrame.apply == CPython); its false world (engine_ovf_ignore), pin-dropped and trace selftests run RED in the
    # same invocation, the pin drills as the pytest controls
    _gate("engine-b1-shipped-binding", ["verification/engine_b1_shipped_binding.py",
                                        "tests/pythscribe/data_engine/test_engine_b1_binding.py"],
          "verification/engine_b1_shipped_binding.py", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/data_engine/test_engine_b1_binding.py::test_v_l1_control_ovf_ignore_false_world_is_red"),
           ("test", "tests/pythscribe/data_engine/test_engine_b1_binding.py::test_v_l1_pin_reader_reads_every_pin_and_dropped_or_edited_pins_are_red")]),
    # spine ML L.2 (V-L2): the B2 missingness fold bound to the SHIPPED engine=wasm and live pandas 3.0.x; its two false
    # worlds (nan_to_null, per_chunk_null_count) run RED in the same invocation, the pin drills as the pytest controls
    _gate("engine-b2-shipped-binding", ["verification/engine_b2_shipped_binding.py",
                                        "tests/pythscribe/data_engine/test_engine_b2_binding.py"],
          "verification/engine_b2_shipped_binding.py", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/data_engine/test_engine_b2_binding.py::test_v_l2_b2_binding_dropped_pin_is_red"),
           ("test", "tests/pythscribe/data_engine/test_engine_b2_binding.py::test_v_l2_b2_binding_falsified_pin_is_red_on_both_legs")]),
    # A.4 A4-E (plans/PLAN_a4e.md; validation V-A4-11/12/13/16/21, §S, spine V-A2-5b SPOTs 1/2/5): the engine `str`
    # lanes -- the §S exit on every engine entry (pandas Series.map / DataFrame.apply(axis=1) / polars), the R-A2-5a
    # string cells per observed kind, the utf8 result + chunk rebasing, the per-row memory bound and the host memory
    # bound, the G-A1 names, the no-pyarrow / no-node leg; each control RED under its compiler (test-faults pyths) or
    # pip (PYTHSCRIBE_TEST_FAULT) mutant
    # E-3b's control is the in-crate `a4e_str_kernel_try_stops_at_the_str_raise`, which rides cargo.
    _gate("a4e-engine-str-lanes", ["tests/pythscribe/data_engine/test_a4e_exit.py",
                                   "tests/pythscribe/data_engine/test_a4e_cells.py",
                                   "tests/pythscribe/data_engine/test_a4e_result.py",
                                   "tests/pythscribe/data_engine/test_a4e_no_pyarrow.py",
                                   "tests/pythscribe/data_engine/test_a4e_try.py",
                                   "tests/pythscribe/data_engine/test_a4e_memory.py",
                                   "tests/pythscribe/data_engine/a4e_engine_identity.py",
                                   "tests/pythscribe/data_engine/a4e_kernels.py"],
          "-m pytest $PYTEST_PATHS", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/data_engine/test_a4e_exit.py::test_s2_byte_index_mutant_diverges_on_the_non_ascii_rows"),
           ("test", "tests/pythscribe/data_engine/test_a4e_exit.py::test_s2_control_ascii_corpus_shows_no_divergence"),
           ("test", "tests/pythscribe/data_engine/test_a4e_cells.py::test_control_annotation_trust_is_red"),
           ("test", "tests/pythscribe/data_engine/test_a4e_cells.py::test_control_missing_is_falsy_is_red"),
           ("test", "tests/pythscribe/data_engine/test_a4e_cells.py::test_control_nan_as_none_is_red"),
           ("test", "tests/pythscribe/data_engine/test_a4e_cells.py::test_control_operand_collapsed_is_red"),
           ("test", "tests/pythscribe/data_engine/test_a4e_cells.py::test_control_over_refusal_is_red"),
           ("test", "tests/pythscribe/data_engine/test_a4e_cells.py::test_control_cell_at_read_is_red"),
           ("test", "tests/pythscribe/data_engine/test_a4e_cells.py::test_control_both_missing_raises_is_red"),
           ("test", "tests/pythscribe/data_engine/test_a4e_result.py::test_control_always_fast_path_is_red_on_dtype"),
           ("test", "tests/pythscribe/data_engine/test_a4e_result.py::test_control_generic_none_is_red_under_na_action_ignore"),
           ("test", "tests/pythscribe/data_engine/test_a4e_result.py::test_control_offset_unrebased_is_red_at_chunk_2"),
           ("test", "tests/pythscribe/data_engine/test_a4e_result.py::test_control_all_null_as_null_is_red"),
           ("test", "tests/pythscribe/data_engine/test_a4e_result.py::test_v_a4_13_witness_validity"),
           ("test", "tests/pythscribe/data_engine/test_a4e_result.py::test_control_row_reset_mutants_are_red"),
           ("test", "tests/pythscribe/data_engine/test_a4e_result.py::test_control_name_dropped_is_red"),
           ("test", "tests/pythscribe/data_engine/test_a4e_no_pyarrow.py::test_control_a_broken_blocker_fails_the_leg_first"),
           ("test", "tests/pythscribe/data_engine/test_a4e_no_pyarrow.py::test_control_node_on_path_fails_the_leg_first"),
           ("test", "tests/pythscribe/data_engine/test_a4e_memory.py::test_control_slice_copy_mutant_is_red"),
           ("test", "tests/pythscribe/data_engine/test_a4e_memory.py::test_control_the_instrument_sees_a_doubled_buffer"),
           ("test", "tests/pythscribe/data_engine/test_a4e_memory.py::test_control_uncapped_result_mutant_is_red"),
           ("test", "tests/pythscribe/data_engine/test_a4e_memory.py::test_control_chunks_held_mutant_is_red"),
           ("test", "tests/pythscribe/data_engine/test_a4e_memory.py::test_control_trap_traceback_cycle_is_red"),
           ("test", "tests/pythscribe/data_engine/test_a4e_result.py::test_numeric_engine_modules_are_byte_identical_and_the_control_is_red")],
          needle="pytest tests/pythscribe", forbid=("--deselect", "--maxfail", " -x ", "--lf", "--ff", "--co"),
          rides="pip-suite-pytest"),
    # V-A4-9: every admitted A.4 witness identical on CPython 3.10-3.14.7 (the minors scripts/provision_oracles.py
    # provisions; an unprovisioned minor is a named failure under PYTHSCRIBE_REQUIRE_ORACLE=1)
    _gate("a4-version-intersection", ["tests/pythscribe/strings/a4_version_runner.py",
                                      "tests/pythscribe/strings/test_a4_0_version.py"],
          "-m pytest $PYTEST_PATHS", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/strings/test_a4_0_version.py::test_v_a4_9_version_specific_admitted_mutant_is_red")],
          needle="pytest tests/pythscribe", forbid=("--deselect", "--maxfail", " -x ", "--lf", "--ff", "--co"),
          rides="pip-suite-pytest"),
    # V-A4-14: string admission only under an explicit request (the routing SPOT + the A.11 corpora's routing table)
    _gate("a4-routing-marker", ["tests/pythscribe/strings/a4_routing_marker.py",
                                "tests/pythscribe/strings/a4_routing_table_base.json",
                                "tests/pythscribe/strings/test_a4_0_routing.py"],
          "-m pytest $PYTEST_PATHS", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/strings/test_a4_0_routing.py::test_v_a4_14_auto_admits_str_mutant_is_red")],
          needle="pytest tests/pythscribe", forbid=("--deselect", "--maxfail", " -x ", "--lf", "--ff", "--co"),
          rides="pip-suite-pytest"),
    # #jstmp: every compiler-generated JS binding name lives in the `$` namespace (js_temps::js_temp); one
    # CPython-pinned SPOT per temporary family through run / compile / js+wasm / bundle (the harness is
    # tests/differential/jstmp/jstmp_spots.py; the in-crate half is pyths_codegen_js js_temp_controls.rs)
    # #jsrt: a user identifier spelling a runtime helper (`pyLen`, `__pyF`, `PyDict`, `__UNBOUND`, `__reqNum`, an
    # inline-prelude helper) is escaped `<name>$` by ONE authority (reserved::sanitize_ident); CPython-pinned SPOTs
    # (the witnesses, one per family, one per emission site, the property-position GREEN pin) through run / compile /
    # js+wasm / bundle (the harness is tests/differential/jsrt/jsrt_spots.py; the in-crate half is reserved_controls.rs)
    _gate("jsrt-reserved-namespace", ["tests/pythscribe/test_jsrt_spots.py"],
          "-m pytest $PYTEST_PATHS", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_jsrt_spots.py::test_jsrt_every_reserved_spot_is_exact_and_the_pre_fix_mapping_mutant_turns_it_red"),
           ("test", "tests/pythscribe/test_jsrt_spots.py::test_jsrt_a_mutant_that_cannot_run_is_not_a_control")],
          needle="pytest tests/pythscribe", forbid=("--deselect", "--maxfail", " -x ", "--lf", "--ff", "--co"),
          rides="pip-suite-pytest"),
    _gate("jstmp-temp-namespace", ["tests/pythscribe/test_jstmp_spots.py"],
          "-m pytest $PYTEST_PATHS", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_jstmp_spots.py::test_jstmp_every_family_spot_is_exact_and_the_user_namespace_mutant_turns_it_red"),
           ("test", "tests/pythscribe/test_jstmp_spots.py::test_jstmp_a_mutant_that_cannot_run_is_not_a_control")],
          needle="pytest tests/pythscribe", forbid=("--deselect", "--maxfail", " -x ", "--lf", "--ff", "--co"),
          rides="pip-suite-pytest"),
    # V-A4-15: identical emission of the numeric corpus (wasm_net + Livermore + the numeric tests/differential programs)
    _gate("a4-identical-emission", ["tests/pythscribe/strings/a4_identical_emission.py",
                                    "tests/pythscribe/strings/a4_identical_emission_base.json",
                                    "tests/pythscribe/strings/test_a4_0_emission.py"],
          "-m pytest $PYTEST_PATHS", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/strings/test_a4_0_emission.py::test_v_a4_15_always_emit_str_mutant_is_red"),
           # codex r1 B1-B3: one complete per-module record (status + every emitted file) + membership pinned first
           ("test", "tests/pythscribe/strings/test_a4_0_emission.py::test_v_a4_15_perturbed_js_body_is_red"),
           ("test", "tests/pythscribe/strings/test_a4_0_emission.py::test_v_a4_15_crashed_compile_is_red"),
           ("test", "tests/pythscribe/strings/test_a4_0_emission.py::test_v_a4_15_membership_is_enforced_before_any_compilation")],
          needle="pytest tests/pythscribe", forbid=("--deselect", "--maxfail", " -x ", "--lf", "--ff", "--co"),
          rides="pip-suite-pytest"),
    # MU3 3.1/3.2: the U-4 arms match CPython on the differential, each paired control RED (H5: the user, 2026-10-30,
    # plan/v0.2.10_plan.md §9)
    _gate("mu3-admission", ["tests/pythscribe/strings/_mu3.py", "tests/pythscribe/strings/test_mu3_admission.py"],
          "-m pytest $PYTEST_PATHS", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/strings/test_mu3_admission.py::test_paired_controls_are_red")],
          needle="pytest tests/pythscribe", forbid=("--deselect", "--maxfail", " -x ", "--lf", "--ff", "--co"),
          rides="pip-suite-pytest"),
    # E1 r3-r5: the generated adapter-return edge sweep (Gradio/Streamlit wires, both directions), its three paired
    # controls RED (H5: the owner, 2026-11-06; text verified by the Fable r5 review on a scratch registry)
    _gate("e1r3-edge-sweep", ["tests/pythscribe/test_e1r3_edge_sweep.py", "tests/pythscribe/_e1r3_sweep.py"],
          "-m pytest $PYTEST_PATHS", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_e1r3_edge_sweep.py::test_e1r3_sweep_controls_red"),
           ("test", "tests/pythscribe/test_e1r3_edge_sweep.py::test_e1r3_sweep_surface_controls_red"),
           ("test", "tests/pythscribe/test_e1r3_edge_sweep.py::test_e1r3_sweep_missing_tool_fails_in_required_mode")],
          needle="pytest tests/pythscribe", forbid=("--deselect", "--maxfail", " -x ", "--lf", "--ff", "--co"),
          rides="pip-suite-pytest"),
    # A.4 A4-F (plan A4-F exit; validation V-A4-10, F.1, F.3): formatting == CPython on the JS twin, the pip `@wasm`
    # wasmtime lane and the node glue, the four codec mutants (built through the SAME layout build, spliced with
    # `pyths splice --crm-blob`) RED on BOTH WASM hosts with the committed-blob sandwich GREEN; the parse half on the
    # shipped `num` unit; the native reference fresh under the oracle; the size ledger current. The native codec oracle
    # (crates/pyths_numtext, 33,853 rows + its mutants) rides `cargo test`.
    _gate("a4f-format-codec", ["tests/pythscribe/strings/a4f_format.py", "tests/pythscribe/strings/a4f_size_ledger.py",
                               "tests/pythscribe/strings/test_a4f_format.py",
                               "tests/pythscribe/strings/a4f_size_ledger.json"],
          "-m pytest $PYTEST_PATHS", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/strings/test_a4f_format.py::test_v_a4_10_codec_mutant_is_red_on_both_wasm_hosts"),
           ("test", "tests/pythscribe/strings/test_a4f_format.py::test_v_a4_10_comparator_and_integrity_controls_are_red"),
           ("test", "tests/pythscribe/strings/test_a4f_format.py::test_f3_parse_half_equals_cpython_float_and_int_on_the_ascii_grammar"),
           ("test", "tests/pythscribe/strings/test_a4f_format.py::test_f1_reference_is_fresh_and_a_perturbed_copy_is_red"),
           ("test", "tests/pythscribe/strings/test_a4f_format.py::test_f1_size_ledger_is_current_and_a_tampered_ledger_is_red")],
          needle="pytest tests/pythscribe", forbid=("--deselect", "--maxfail", " -x ", "--lf", "--ff", "--co"),
          rides="pip-suite-pytest"),
    _gate("gate-registry", ["scripts/gate_registry.py"], "scripts/gate_registry.py check", ["release.sh"],
          [("test", "tests/pythscribe/test_gate_registry.py::test_check_red_on_each_planted_violation"),
           # GT2 #578: R6 -- an empty entrypoint list is UNWIRED unless a checked parent_run / an unwired marker
           ("test", "tests/pythscribe/test_gt2_registry_proposed.py::test_r6_empty_entrypoints_red_unless_a_checked_marker"),
           # GT2 #590: R2 TAIL -- the exact trailing tokens of every gate line (a narrowing flag appended is RED)
           ("test", "tests/pythscribe/test_gt2_registry_proposed.py::test_r2_tail_red_on_an_appended_narrowing_flag_and_a_stale_tail"),
           ("test", "tests/pythscribe/test_gate_registry.py::test_noop_drill_is_reported_as_a_failed_control"),
           # opus r8 B-3 a: the advisory classification (R9) can never make a gate advisory
           ("test", "tests/pythscribe/test_gate_registry.py::test_advisory_terminals_never_contribute_a_gate_and_must_discard_status"),
           # opus r7 B-1: the registry + its test module must be GREEN on the SCRUBBED tree too (ci.yml's pip gate
           # runs them there); the drill builds one with the real scrub and plants a dev-only reference -> RED
           ("drill", "scrubbed-tree-registry")]),
    # opus r7 B-2: the receipt authority itself (scripts/gate_receipts.py verify, run by scripts/gate_lib.sh's runner
    # in the PARENT of every shell driver; enter_python for pretag_gate.py). No entrypoint line of its own: R8 asserts
    # the enter idiom in every shell driver and the drill asserts the verify step ran in every GREEN run.
    _gate("gate-receipts", ["scripts/gate_receipts.py", "scripts/gate_lib.sh", "scripts/gate_manifest.json"],
          "scripts/gate_receipts.py verify", [],
          [# r13 (Addendum 10): the DECLARED manifest -- one control per acceptance-proxy scenario
           ("test", "tests/pythscribe/test_gate_registry.py::test_manifest_declared_gate_lines_red_on_deleted_echoed_undeclared_nested_and_foreign_skip"),
           ("test", "tests/pythscribe/test_gate_registry.py::test_manifest_receipts_red_on_skipped_step_instance_nested_and_foreign_skip"),
           ("test", "tests/pythscribe/test_gate_registry.py::test_receipts_verify_red_on_missing_stale_extra_and_unallowlisted"),
           ("test", "tests/pythscribe/test_gate_registry.py::test_fault_injection_drill_red_on_each_escape_form"),
           ("test", "tests/pythscribe/test_gate_registry.py::test_r8_receipt_lints_red_on_each_planted_form"),
           # opus r8 (Addendum 9): class 1 -- the run context is a handoff, never ambient
           ("test", "tests/pythscribe/test_gate_registry.py::test_run_context_is_a_handoff_never_ambient"),
           ("test", "tests/pythscribe/test_gate_registry.py::test_nested_driver_detection_binds_to_the_registered_drivers"),
           ("test", "tests/pythscribe/test_gate_registry.py::test_clean_git_env_is_the_gate_scrub_authority"),
           ("test", "tests/assurance/test_gate_drills.py::test_r9_skeleton_driver_under_a_fake_outer_run_never_leaks"),
           # class 2 -- the expected set is the transitive closure, controls included, skips keyed on the verifier
           ("test", "tests/pythscribe/test_gate_registry.py::test_expected_set_is_the_transitive_closure_and_skips_key_on_the_verifying_driver"),
           ("test", "tests/pythscribe/test_gate_registry.py::test_r8_control_wrapper_lints_red_on_each_planted_form")],
          parent_run=True),
    _gate("gate-registry-controls", ["scripts/gate_registry.py"], "scripts/gate_registry.py controls", ["release.sh"],
          [("test", "tests/pythscribe/test_gate_registry.py::test_py_and_node_drills_go_red")]),
    # opus r5 B-1: the RUNTIME authority for "G fails => D fails, attributably" -- fault injection on the REAL drivers
    # (scripts/gate_fault_injection.py). Its in-run `--controls` plant every escape form and require the drill RED.
    _gate("gate-fault-injection", ["scripts/gate_fault_injection.py"], "scripts/gate_registry.py inject", ["release.sh"],
          [("test", "tests/pythscribe/test_gate_registry.py::test_fault_injection_drill_red_on_each_escape_form"),
           # GT2 #570: a runtime needle spelling a shell variable is named UNMATCHABLE before any run
           ("test", "tests/pythscribe/test_gt2_registry_proposed.py::test_unmatchable_needle_is_named_before_any_run"),
           ("test", "tests/pythscribe/test_gate_registry.py::test_fault_injection_pairs_are_derived_from_the_resolver")]),
    _gate("pretag", ["scripts/pretag_gate.py"], "scripts/pretag_gate.py", ["release.sh"],
          [("test", "tests/pythscribe/test_relhard_round3.py::test_operational_full_run_with_ci_deferred_is_not_authorizing_green"),
           ("test", "tests/pythscribe/test_gate_registry.py::test_pretag_skip_wheel_build_is_not_release_authorizing"),
           # #518 sweep17: L1 layout / L5 smoke fail closed on a pinned PASS floor and zero skipped/xfailed tests --
           # real pytest over planted probes (all-skip, one short, one skipped, xfail, empty) each RED
           ("test", "tests/pythscribe/test_pretag_count_controls.py::test_pretag_count_verdict_green_before_and_each_planted_narrowing_is_red"),
           ("test", "tests/pythscribe/test_pretag_count_controls.py::test_pretag_layout_and_smoke_are_wired_through_the_count_verdict")]),
    # relfast0210: the pip-suite units that skip on every public CI host (they need the release machine's toolchain).
    # The script (branch cifast0210) reads them from tests/pythscribe/skip_allowlist.json and exits 0 only if each one
    # ran and passed. release.sh runs it when it leaves the pip suite to the CI; the full path runs them in that suite.
    _gate("release-machine-units", ["scripts/release_machine_units.py", "tests/pythscribe/skip_allowlist.json"],
          "scripts/release_machine_units.py", ["release.sh"],
          [("test", "tests/pythscribe/test_gate_registry.py::test_release_machine_units_are_required_on_the_fast_path"),
           ("test", "tests/pythscribe/test_release_machine_units.py::test_control_a_marked_test_without_a_pass_is_red")]),
    # ---- evidence records (spec 25-09-26 unified-evidence-schema; merged a2088cd3, integrated r8) -----------------
    # THE evidence gate step (stdlib validator + selftest over assurance/, both through tools.evidence.guard); one
    # script, run by release.sh (Phase 0 + after 5b, dev profile), pip_suite_gate.sh (FIRST, public) and pre-push.
    _gate("evidence-gate", ["scripts/evidence_gate.sh", "tools/evidence/validate.py", "tools/evidence/selftest.py",
                            "tools/evidence/selftest_v2.py"],
          "scripts/evidence_gate.sh", ["release.sh", "pip_suite_gate.sh", "pre-push"],
          [("test", "tests/assurance/test_gate_drills.py::test_c12a_evidence_gate_runtime"),
           # relfast0210: the `:validate` / `:selftest` step selector (release.sh's fast path runs the validator alone)
           ("test", "tests/pythscribe/test_gate_registry.py::test_evidence_gate_step_selector_runs_the_named_step_and_reports_its_failure"),
           ("test", "tests/assurance/test_gate_drills.py::test_c30d_gate_red_when_selftest_writes_the_real_record"),
           ("test", "tests/assurance/test_evidence_v2.py::test_v2_controls_each_red_for_its_reason"),
           ("test", "tests/assurance/test_evidence_v2.py::test_migration_rederived_equals_census"),
           ("test", "tests/assurance/test_evidence_v2.py::test_public_profile_rederives_without_git"),
           ("test", "tests/assurance/test_evidence_v2.py::test_control_factory_is_the_only_temp_ledger"),
           ("test", "tests/assurance/test_evidence_v2.py::test_control_runner_setup_kinds_and_reason_sets"),
           ("test", "tests/assurance/test_evidence_v2.py::test_post_cutover_finding_public_on_mirror"),
           ("test", "tests/assurance/test_evidence_v2.py::test_check_table_profiles_and_public_output"),
           ("test", "tests/assurance/test_evidence_v2.py::test_external_provenance_execution_header"),
           ("test", "tests/assurance/test_evidence_v2.py::test_external_response_bound_to_its_request"),
           ("test", "tests/assurance/test_evidence_v2.py::test_evidence_output_transaction_one_head"),
           ("test", "tests/assurance/test_evidence_v2.py::test_render_vocabulary_closed"),
           ("test", "tests/assurance/test_evidence_v2.py::test_control_completeness_registry_independent"),
           ("test", "tests/assurance/test_evidence_v2.py::test_execution_manifest_names_every_execution"),
           ("test", "tests/assurance/test_evidence_v2.py::test_windows_launcher_command_line"),
           ("test", "tests/assurance/test_evidence_v2.py::test_discard_removes_ignored_outputs"),
           ("test", "tests/assurance/test_evidence_v2.py::test_fixture_writes_one_writer_windows_bytes"),
           ("test", "tests/assurance/test_evidence_v2.py::test_discard_recovers_a_crlf_checkout"),
           ("test", "tests/assurance/test_render_as_of.py::test_as_of_rows_match_the_contract"),
           ("test", "tests/assurance/test_render_as_of.py::test_date_dropping_mutants_are_red"),
           # the selftest's own paired mutants (each must go RED for its stated reason, run inside the gate)
           ("builtin", "tools/evidence/selftest.py", "a mutant needs the specific RED reason it must show")]),
    # the release-to-release authority (pre: the mirror descends from the published main; post: the new mirror
    # commit's identity set == the dev bytes + its own evidence walk GREEN). Its mutants live in release_drills.py
    # (C27), which release.sh runs as the registered release-drills gate.
    _gate("mirror-gate", ["scripts/mirror_gate.sh"], "scripts/mirror_gate.sh", ["release.sh"],
          [("builtin", "scripts/release_drills.py", "def drill_c27(")], scope="dev"),
    # the user-applied public ruleset is active on main (read-only gh API); mutants: release_drills.py C29.
    _gate("ruleset-check", ["scripts/ruleset_check.sh"], "scripts/ruleset_check.sh", ["release.sh"],
          [("builtin", "scripts/release_drills.py", "def drill_c29(")], scope="dev"),
    # the dev-only runtime drills of release.sh's evidence wiring (C12c/C13c/C27-C29): every mutant must be RED for
    # its own signature and every clean case GREEN, else it exits 1 (`mutant survived: <name>`).
    # WASM production gate (spec 29-09-26 G1/G2; a coverage build of the emitter): scripts/prod_exec_gate.sh is the ONE
    # authority (V7 artifact scan + the region-evidence reach run / ratchet); its paired controls are the P1/P4/V2(b)
    # mutants + the no-op NEGATIVE + the V7 twin in tools/prod_exec/controls.py (each rebuilds the emitter: run per emitter
    # change; the verdict is the set difference of unevidenced units vs the honest run) and the in-run control module
    # (an UNCALLED function's regions must stay unevidenced). NO release.sh entrypoint yet: plan G4.2 owns
    # that wiring and lands it together with the wasm_net G2 check, the D5/V8 quarantine and a fault-injection drill
    # (opus review: an undrilled release.sh line is a false gate). `bash scripts/prod_exec_gate.sh <pyths>` runs it; the
    # files ship in the public tree (scope public), so the row has an EMPTY entrypoint list rather than dev scope.
    _gate("prod-exec", ["scripts/prod_exec_gate.sh", "tests/differential/wasm_net/prod_exec.py", "tools/prod_exec/regions.py",
                        "tools/prod_exec/artifact_scan.py", "tests/differential/wasm_net/prod_exec_baseline.json",
                        # spine M3 r1: the ENGINE family (its corpus + its direct lane; each call names its status)
                        "tests/differential/wasm_net/engine_corpus.py", "tests/differential/wasm_net/run_engine_direct.py"],
          "scripts/prod_exec_gate.sh", [],
          [("builtin", "tools/prod_exec/controls.py", "v1a_special_case"),
           ("builtin", "tools/prod_exec/controls.py", "v2f_unreached_arm"),
           ("builtin", "tools/prod_exec/controls.py", "v2b_redirect"),
           ("builtin", "tools/prod_exec/controls.py", "neg_noop"),
           ("builtin", "tools/prod_exec/controls.py", "v7_artifact_scan"),
           # P3 hermeticity: the real wasm-opt swapped in must make HERMETICITY + STRIP-EQUALITY RED.
           ("builtin", "tools/prod_exec/controls.py", "p3_wasm_opt_leak"),
           # #534 gates: strip-equality on the FINALIZED (CORE-MATH spliced) module -- a global appended after the
           # probes must survive the strip (RED before the probe-gap fix); and the region keys are crate-hash stable
           # (paired: keyed on the raw v0 symbol the same hash change re-keys every unit)
           ("builtin", "crates/pyths_codegen_wasm/tests/prod_exec_strip.rs",
            "strip(finalize(instrumented)) != finalize(uninstrumented)"),
           ("test", "tests/pythscribe/test_prod_exec_region_keys.py::"
                    "test_control_keyed_on_the_raw_symbol_the_same_change_rekeys_everything"),
           ("test", "tests/pythscribe/test_prod_exec_region_keys.py::test_control_a_changed_region_text_still_rekeys"),
           ("builtin", "tests/differential/wasm_net/prod_exec.py", "CONTROL — prod_exec_ctl executed calls"),
           # stable-keys fix (2026-10-23): the impl-index-free function name (paired: the legacy name keeps the index;
           # a synthetic collision keeps two names only through the fallback), the local ordinal (paired: the legacy
           # ordinal re-keys the later duplicate), the function-level exclusions (paired: only the named functions and
           # their closures), the one-time migration (paired: a collapse / a second run refused), and the merged
           # channel B (paired: selecting an unexecuted function credits its units and the in-run exclusion control on
           # prod_exec_ctl is RED; `PROD_EXEC_MUTANT=b-select-unexecuted` drives it on the real binary)
           ("test", "tests/pythscribe/test_prod_exec_stable_keys.py::test_control_the_legacy_name_keeps_the_impl_index"),
           ("test", "tests/pythscribe/test_prod_exec_stable_keys.py::"
                    "test_control_without_the_fallback_two_functions_share_one_name"),
           ("test", "tests/pythscribe/test_prod_exec_stable_keys.py::test_control_the_legacy_ordinal_rekeys_it"),
           ("test", "tests/pythscribe/test_prod_exec_stable_keys.py::test_control_only_the_excluded_functions_are_excluded"),
           ("test", "tests/pythscribe/test_prod_exec_stable_keys.py::"
                    "test_control_migration_refuses_a_collapse_a_second_run_and_a_wrong_source"),
           ("test", "tests/pythscribe/test_prod_exec_fast_b.py::test_control_selecting_an_unexecuted_function_is_red"),
           ("builtin", "tests/differential/wasm_net/prod_exec.py", "only the EXCLUDED"),
           ("builtin", "tests/differential/wasm_net/prod_exec.py", "KEY SCHEME — the baseline is keyed"),
           # codex r1 (2026-10-29): B1 the migration transfers only a PROVEN identity (paired: trusting the ordinal
           # hides codex's swapped blocks; a bare "left as is" key lands on a deleted twin's survivor), the key's own
           # twins (paired: without the `/<n>` group size the survivor inherits the pin), S2 the EXCLUDED_FNS
           # reachability (an excluded fn that executed / an entry matching nothing fails), S4 the work-dir guard
           # (codex's ancestor `--work` through the real replay entrypoint)
           ("test", "tests/pythscribe/test_prod_exec_stable_keys.py::test_control_b1_trusting_the_ordinal_hides_the_swap"),
           ("test", "tests/pythscribe/test_prod_exec_stable_keys.py::"
                    "test_control_b1_without_the_quarantine_the_refused_key_lands_on_the_survivor"),
           ("test", "tests/pythscribe/test_prod_exec_stable_keys.py::"
                    "test_control_stable3_without_the_group_size_the_survivor_inherits_the_pin"),
           ("test", "tests/pythscribe/test_prod_exec_stable_keys.py::test_s2_an_excluded_fn_that_executed_fails"),
           ("test", "tests/pythscribe/test_prod_exec_stable_keys.py::test_s2_an_exclusion_matching_no_function_fails"),
           ("test", "tests/pythscribe/test_prod_exec_fast_b.py::test_s4_replay_refuses_codex_ancestor_work_dir"),
           ("builtin", "tests/differential/wasm_net/prod_exec.py", "EXCLUDED_FNS reachability"),
           # the engine family: a call that misses its named status is RED (paired: a wrong expectation is reported)
           ("builtin", "tests/differential/wasm_net/prod_exec.py", "the call no longer exercises its arm"),
           ("test", "tests/pythscribe/test_prod_exec_engine_family.py::test_control_a_wrong_expectation_is_red")],
          # #578: runs nowhere until plan G4.2 wires it into release.sh (with its fault-injection drill)
          unwired={"until": "plan G4.2 (release.sh wiring + its fault-injection drill)", "followup": "#578 / plan G4.2"}),
    # #518 sweep17 (registry R3 since sweep10): the web-parity harness. Its library + unit tests run in the pip gate
    # (a loosened provenance-marker verdict -> RED); the DOM E2E itself needs a built wheel, npm and a browser and is
    # load-isolated by design ("its own nightly job, never the merge gate") -- no job runs it yet: UNWIRED.
    _gate("web-parity-lib", ["tests/e2e/web_parity/lib.mjs", "tests/e2e/web_parity/lib.test.mjs"],
          "node --test tests/e2e/web_parity/lib.test.mjs", ["pip_suite_gate.sh"],
          [("drill", "web-parity-lib-marker")]),
    _gate("web-parity-dom", ["tests/e2e/web_parity/dom_parity.mjs"], "tests/e2e/web_parity/dom_parity.mjs", [],
          [("test", "tests/pythscribe/test_wheel_m7.py::test_m7_4_dom_parity_driver_carries_its_controls"),
           ("builtin", "tests/e2e/web_parity/dom_parity.mjs", "--expect-red")],
          unwired={"until": "a nightly web-parity DOM job in .github/workflows (owner decision; plans/sweep17/evidence.md)",
                   "followup": "#518 sweep17 contract question"}),
    _gate("release-drills", ["scripts/release_drills.py"], "scripts/release_drills.py", ["release.sh"],
          [("builtin", "scripts/release_drills.py", "mutant survived: {name}"),
           # opus r8 S-2: the `mutant survived` arm exercised by a RUN (a neutered copy exits 1; a caught() flipped to
           # always-pass exits 0 and is what this test would catch)
           ("test", "tests/assurance/test_gate_drills.py::test_r9_release_drills_reports_a_surviving_mutant")], scope="dev"),
    # ---- Lean / verification (the M2 whole-tree pin + its siblings) ---------------------------------------
    _gate("lean-gate", ["scripts/lean_gate.sh"], "scripts/lean_gate.sh", ["release.sh"],
          [("test", "tests/pythscribe/test_gate_registry.py::test_lean_parity_red_when_a_ci_command_is_missing_locally")]),
    _gate("whole-tree-axiom-pin", ["verification/comparator/whole_tree_axiom_gate.py", "verification/AxiomGate.lean"],
          "whole_tree_axiom_gate.py gate --no-build", ["lean_gate.sh", "ci.yml"],
          [("selftest", "whole_tree_axiom_gate.py selftest --no-build")]),
    # fable r2 #9: its per-HEADLINE `#print axioms` is strictly weaker than the per-DECLARATION whole-tree pin,
    # whose selftest is the paired control -- recorded as SUBSUMED, not as a drill of a different command.
    # lean_lex.py: the ONE comment/string-aware Lean view behind its escape-hatch scan (also used by lean_gate.sh's
    # sorry/admit heredoc and whole_tree_axiom_gate's source-theorem enumeration). Its paired control runs IN-RUN on
    # every gate (planted real uses RED, comment/string mentions GREEN, unlexable RED), and the wrong-lexer mutants
    # (the two pre-fix scanners among them) must turn that control RED.
    _gate("axiom-footprint", ["verification/comparator/axiom_footprint.py", "verification/comparator/lean_lex.py"],
          "axiom_footprint.py gate --no-build",
          ["lean_gate.sh", "ci.yml"], [("subsumed", "whole-tree-axiom-pin",
                                        "per-headline footprint ⊂ the per-declaration whole-tree pin"),
                                       ("builtin", "verification/comparator/axiom_footprint.py",
                                        "PAIRED CONTROL FAILED (escape-hatch scan)"),
                                       ("test", "tests/assurance/test_lean_lex.py::"
                                                "test_each_wrong_lexer_turns_the_controls_red")]),
    _gate("formalization-sync", ["verification/comparator/axiom_footprint.py", "verification/formalization.yaml"],
          {"lean_gate.sh": "axiom_footprint.py check --no-build", "ci.yml": "axiom_footprint.py emit --no-build"},
          ["lean_gate.sh", "ci.yml"], [("drill", "formalization-manifest")]),
    *[_gate(f"gen-{n}-data", [f"verification/gen-{n}-data.py"], f"gen-{n}-data.py --check", ["lean_gate.sh", "ci.yml"],
            [("drill", f"gen-{n}-data")]) for n in ("dict", "kwarg", "tiera", "hook", "idiom", "message")],
    # #jsrt: ReservedData.lean (the Lean `sanitizeIdent` model's compiler-reserved set) is generated from the committed
    # verification/reserved-names.txt, which the shipped compiler derives (pyths_codegen_js::reserved) and its cargo
    # in-sync test drift-gates. lean_gate.sh-only: ci.yml is FROZEN and R5 is one-directional (the utf8-quick shape).
    _gate("gen-reserved-data", ["verification/gen-reserved-data.py", "verification/reserved-names.txt"],
          "gen-reserved-data.py --check", ["lean_gate.sh"], [("drill", "gen-reserved-data")]),
    # The Lean RAM budget (H5: the user, 2026-10-30, plan/v0.2.10_plan.md §9): `check` guards the heartbeat tiers and
    # `selftest` plants a kernel and an elaborator evaluation that must stop at them. lean_gate.sh-only: ci.yml is FROZEN
    # and R5 is one-directional.
    _gate("lean-ram-budget", ["verification/lean_ram_gate.py", "verification/lakefile.toml"],
          "verification/lean_ram_gate.py check", ["lean_gate.sh"],
          [("selftest", "verification/lean_ram_gate.py selftest")]),
    # LINC (owner-approved H5, 2026-11-12): the Lean admission statements (L3-L7) and the CALL contract (L8) at data:
    # the generated modules are the regeneration from their fixture, with the generators' planted false worlds RED
    _gate("gen-linc-lean", ["scripts/gen_linc_lean.py", "verification/linc_fixture/inclusion.json"],
          "scripts/gen_linc_lean.py --check --fixture", ["lean_gate.sh"],
          [("builtin", "scripts/gen_linc_lean.py", "control:"), ("selftest", "scripts/gen_linc_lean.py --selftest-lean"),
           ("selftest", "scripts/gen_linc_lean.py --selftest-checker")]),
    _gate("gen-linc-call-lean", ["scripts/gen_linc_call_lean.py", "verification/linc_fixture/calls.json"],
          "scripts/gen_linc_call_lean.py --check", ["lean_gate.sh"],
          [("builtin", "scripts/gen_linc_call_lean.py", "paired control `")]),
    # The whole-run peak budgets (H5: the user, 2026-10-30, "Add to release.sh", plan/v0.2.10_plan.md §9): one more full
    # build plus axiomgate, so release.sh only, never per merge. Its control runs in-run, on a known allocation.
    _gate("lean-ram-measure", ["verification/lean_ram_gate.py", "verification/lakefile.toml"],
          "verification/lean_ram_gate.py measure", ["release.sh"],
          [("builtin", "verification/lean_ram_gate.py", "PAIRED CONTROL FAILED (peak reader)")]),
    *[_gate(f"expanddiff-{flag}", ["verification/Main.lean", f"verification/{fixture}"], f"--check-{flag} {fixture}",
            ["lean_gate.sh", "ci.yml"], [("drill", f"expanddiff-{flag}")])
      for flag, fixture in (("route-table", "route-table.txt"), ("wasm-admission-table", "wasm-admission-table.txt"),
                            ("marshalling-table", "marshalling-table.txt"))],
    _gate("marshalling-shipped-binding", ["verification/marshalling_shipped_binding.py"],
          "verification/marshalling_shipped_binding.py", ["lean_gate.sh", "ci.yml"],
          [("builtin", "verification/marshalling_shipped_binding.py", "FALSE-WORLD control failed")]),
    _gate("message-shipped-binding", ["verification/message_shipped_binding.py", "verification/message-table.json"],
          "verification/message_shipped_binding.py", ["release.sh", "ci.yml"], [("drill", "message-binding")]),
    # #565 (sweep5): THE generated-raise table (verification/message-table.json `generated_raises`). `--check`: every
    # lane copy (the Rust enum, the pip module, the JS block + the shim regions + the built Gradio chunk, the Lean
    # guards) is the table's, with its in-run drift controls. `--lanes`: every host file that maps `__err_code` to an
    # exception decodes through the table, with its planted lanes. #652 (sweep5b): every `__err_code` write is
    # authorized by its OWN provenance inside the compiler (`err_ledger.rs`, at the codegen output and the splice
    # output, in every build but the never-shipped `prod-exec` measurement build, which the `prod_exec` lint guards);
    # `err_channel_gate.py` is the test proxy over that check on the raise corpus (a sink
    # refusal is a finding; three lanes: compile, pip placeholder+splice, raw-entry splice) with its planted modules
    # and the six test-faults sink plants in-run. lean_gate.sh-only (ci.yml is FROZEN; R5 is one-directional).
    _gate("generated-raises", ["scripts/gen_generated_raises.py", "verification/message-table.json"],
          "scripts/gen_generated_raises.py --check", ["lean_gate.sh"],
          [("builtin", "scripts/gen_generated_raises.py", "PAIRED CONTROL FAILED (drift)")]),
    _gate("generated-raises-lanes", ["scripts/gen_generated_raises.py"], "scripts/gen_generated_raises.py --lanes",
          ["lean_gate.sh"], [("builtin", "scripts/gen_generated_raises.py", "(CONTROL FAILED)")]),
    _gate("err-channel", ["scripts/err_channel_gate.py", "tools/err_channel_scan/src/main.rs",
                          "tools/err_channel_scan/Cargo.toml", "tools/err_channel_scan/Cargo.lock",
                          "crates/pyths_codegen_wasm/src/err_ledger.rs", "crates/pyths_codegen_wasm/src/test_faults.rs"],
          "scripts/err_channel_gate.py", ["lean_gate.sh"],
          [("builtin", "scripts/err_channel_gate.py", "CONTROL NOT RED")]),
    # A.4-U MU0 (spec 25-09-26-lib-full-unicode-strings, R-U-G5): the pinned Unicode tables reproduce byte-for-byte from
    # CPython 3.14.7 (blob + manifest + _pin.UCD_PIN) after the generator's full self-check. Paired controls: the V-U1
    # mutants (byte flip, unicode-string pin, 3.12 regeneration, hash order) + the REQUIRE_ORACLE flip. The test-only
    # flags would narrow the gate, so they are forbidden on its line.
    # MU1 1.1: the same --check also byte-compares the GENERATED runtime/src/ucd.js + ucd_norm.js (the blob spliced
    # into the two templates; a template edit without regeneration is RED, test_js_decoder.py pins the emitter).
    _gate("ucd-pin", ["scripts/gen_ucd_tables.py", "tools/ucd/ucd_ref.py", "tools/ucd/ucd_check.py",
                      "ucd/ucd-16.0.0.bin", "ucd/ucd-16.0.0.manifest.json",
                      "tools/ucd/ucd.template.js", "tools/ucd/ucd_norm.template.js"],
          "scripts/gen_ucd_tables.py --check", ["release.sh"],
          [("test", "tests/pythscribe/unicode/test_ucd_pin.py::test_table_version_mutant_byte_flip_is_red"),
           ("test", "tests/pythscribe/unicode/test_ucd_pin.py::test_table_version_mutant_unicode_string_is_red"),
           ("test", "tests/pythscribe/unicode/test_ucd_pin.py::test_table_version_mutant_312_regen_is_red"),
           ("test", "tests/pythscribe/unicode/test_ucd_pin.py::test_hash_order_mutant_is_red"),
           ("test", "tests/pythscribe/unicode/test_ucd_pin.py::test_require_oracle_always_skip_mutant_is_red")],
          forbid=("--no-self-check", "--i-know-unpinned", "--out", "--pin-file")),
    # GTT4 #518: a Python-twin mutant per transliterated function (generated) + a last-case-only mutant -> [DRIFT] RED;
    # a Lean-model edit -> the forced fresh `lake build` refuses (its twin: the build skipped, the stale model agrees)
    _gate("spec-lean-drift", ["verification/spec_lean_drift.py"], "spec_lean_drift.py", ["lean_gate.sh", "ci.yml"],
          [("drill", "spec-lean-drift-twin-sm-find-sub"),
           ("drill", "spec-lean-drift-twin-sm-count"),
           ("drill", "spec-lean-drift-twin-sm-starts-with"),
           ("drill", "spec-lean-drift-twin-sm-replace"),
           ("drill", "spec-lean-drift-twin-js16-find-sub"),
           ("drill", "spec-lean-drift-twin-dict-len"),
           ("drill", "spec-lean-drift-twin-dict-keys"),
           ("drill", "spec-lean-drift-twin-dict-lookup"),
           ("drill", "spec-lean-drift-twin-dict-mem"),
           ("drill", "spec-lean-drift-twin-js-obj-lookup"),
           ("drill", "spec-lean-drift-twin-last-case"),
           ("drill", "spec-lean-drift-lean-edit")]),
    # A.4 UTF-8 deviation law (verification/Utf8Deviation.lean, phase 2 2026-10-08; owner decision Q9 b): the QUICK
    # layer (statement lock L2 + per-case rows + the H1 encoder hash / corpus + E1-E7) runs on EVERY gate run in
    # lean_gate.sh; the FULL layer (H1-H5 / + the E5b 21M-sequence leg) runs in release.sh Phase 6 on the scrubbed
    # tree. PAIRED CONTROL (R1): each script re-runs its own E1 scan / H1 fold IN-RUN with codex's L5 permuted
    # encoder (U+1234 <-> U+1235) and prints `PAIRED CONTROL FAILED` (RED) unless that planted bug is seen -- the
    # control shares the scan/fold function with the real check, so a gutted check also fails its control. The
    # manual drills `--mutant permuted-encoder` / `--mutant-python permuted-encoder` remain for review.
    # (ci.yml is FROZEN and its pip-gate job has no Lean toolchain, so the full layer lives in release.sh, not
    # pip_suite_gate.sh; R5 is one-directional, so a lean_gate.sh-only row is in order.)
    _gate("spec-lean-drift-utf8-quick", ["verification/spec_lean_drift_utf8.py", "verification/Utf8Deviation.lean"],
          "spec_lean_drift_utf8.py --quick", ["lean_gate.sh"],
          [("builtin", "verification/spec_lean_drift_utf8.py", "PAIRED CONTROL FAILED")]),
    _gate("spec-lean-drift-utf8", ["verification/spec_lean_drift_utf8.py", "verification/Utf8Deviation.lean"],
          "verification/spec_lean_drift_utf8.py", ["release.sh"],
          [("builtin", "verification/spec_lean_drift_utf8.py", "PAIRED CONTROL FAILED")]),
    _gate("spec-validate-utf8-quick", ["verification/spec_validate_utf8find.py"],
          "verification/spec_validate_utf8find.py --quick", ["lean_gate.sh"],
          [("builtin", "verification/spec_validate_utf8find.py", "PAIRED CONTROL FAILED")]),
    _gate("spec-validate-utf8", ["verification/spec_validate_utf8find.py"], "verification/spec_validate_utf8find.py",
          ["release.sh"], [("builtin", "verification/spec_validate_utf8find.py", "PAIRED CONTROL FAILED")]),
    # A.5 exceptions fold (verification/ExcPropagation.lean, phase 2 2026-10-09; same shape as the UTF-8 rows): the
    # QUICK layer -- statement lock 0a/0b/0c in import mode + the two cheap in-run drills; the binding on the
    # direct/server arm -- runs on EVERY lean_gate.sh run; the FULL layer -- the two kernel drills (standalone
    # compiles + the unmutated control); the binding with the js+wasm glue arm -- runs in release.sh Phase 6.
    # PAIRED CONTROLS: the lock prints `PAIRED CONTROL FAILED` unless every in-run drill is caught on its layer; the
    # binding prints it unless its settle-fault (`raise_before_write_back`, Lean M14) and table-swap (Lean M15) controls
    # go RED. Manual drills: `--drill all`; `--mutant drop-check` (a live comparison) and `--mutant stale-pin` (S1: a
    # KNOWN-RED row that reports NOW-FIXED must FAIL the run).
    # BOTH cmds carry `--statements-at 1a3f7455 --repo "$ROOT"` (phase-2 review B1 + r2 B1): the PROVENANCE check runs on
    # every lean_gate.sh run AND in Phase 6, and ALWAYS reads the history from the DEV checkout ($ROOT) -- the public
    # mirror is a squashed snapshot where 1a3f7455 is not an object. Dropping the flag OR the --repo pin from either
    # entrypoint is a registry RED, not a silent downgrade (to the three lock layers / to a CANNOT-RUN exit 2).
    _gate("spec-lock-exc-quick", ["verification/spec_lock_exc.py", "verification/ExcPropagation.lean"],
          'spec_lock_exc.py --quick --statements-at 1a3f7455 --repo $ROOT', ["lean_gate.sh"],
          [("builtin", "verification/spec_lock_exc.py", "PAIRED CONTROL FAILED")],
          # #570: the runtime argv carries the EXPANDED root, never `$ROOT` (gate_fault_injection.needle_problems)
          needle="spec_lock_exc.py --quick --statements-at 1a3f7455 --repo"),
    _gate("spec-lock-exc", ["verification/spec_lock_exc.py", "verification/ExcPropagation.lean"],
          'verification/spec_lock_exc.py --statements-at 1a3f7455 --repo $ROOT', ["release.sh"],
          [("builtin", "verification/spec_lock_exc.py", "PAIRED CONTROL FAILED"),
           # GT2 #590: --provenance-only (skips the lock layers) is refused outside its drill
           ("test", "tests/pythscribe/test_gt2_registry_proposed.py::test_spec_lock_exc_provenance_only_is_drill_only")],
          needle="verification/spec_lock_exc.py --statements-at 1a3f7455 --repo"),
    _gate("exc-propagation-binding-quick",
          ["verification/exc_propagation_shipped_binding.py", "verification/ExcPropagation.lean"],
          "verification/exc_propagation_shipped_binding.py --no-glue", ["lean_gate.sh"],
          [("builtin", "verification/exc_propagation_shipped_binding.py", "PAIRED CONTROL FAILED")]),
    # C4 r3/r4 (owner H5 sign-off 2026-11-05): the full leg also runs the generated edge sweep
    # (exc_propagation_edge_sweep.py, spawned by the binding; its own in-run controls are paired below).
    _gate("exc-propagation-binding", ["verification/exc_propagation_shipped_binding.py", "verification/ExcPropagation.lean",
                                      "verification/exc_propagation_edge_sweep.py"],
          "verification/exc_propagation_shipped_binding.py", ["release.sh"],
          [("builtin", "verification/exc_propagation_shipped_binding.py", "PAIRED CONTROL FAILED"),
           ("builtin", "verification/exc_propagation_edge_sweep.py", "PAIRED CONTROL FAILED")]),
    _gate("spec-validate-str", ["verification/spec_validate_strmethods.py"], "verification/spec_validate_strmethods.py",
          ["lean_gate.sh", "ci.yml"],
          # #518 (B8): the false-world twin -- a planted model mutant must make the registered gate's main() RED
          [("test", "tests/pythscribe/test_b8_spec_validate_controls.py::test_spec_validate_str_planted_model_mutant_is_red")]),
    _gate("spec-validate-dict", ["verification/spec_validate_dictmethods.py"], "verification/spec_validate_dictmethods.py",
          ["lean_gate.sh", "ci.yml"],
          [("test", "tests/pythscribe/test_b8_spec_validate_controls.py::test_spec_validate_dict_planted_model_mutant_is_red")]),   # #518 (B8): as -str
    # GTT4 #518: the implementation side (the idiom table `pyths expand` reads) and the model side (a Lean data entry,
    # `expanddiff` rebuilt) each mutated -> that tier's DIVERGENCE, after all five tiers GREEN-before
    _gate("diff-harness", ["verification/diff_harness.py"], "verification/diff_harness.py", ["lean_gate.sh", "ci.yml"],
          [("drill", "diff-harness-impl-idiom-table"), ("drill", "diff-harness-model-dict-entry")], forbid=("--tier",)),
    _gate("wasm-cluster-a-binding", ["verification/wasm_cluster_a_shipped_binding.py"],
          "verification/wasm_cluster_a_shipped_binding.py", ["lean_gate.sh", "ci.yml"],
          # GT2 #518: the generated Lean mutants (every pin flipped, every evaluated clause altered, a pin dropped)
          [("test", "tests/pythscribe/test_gt2_waiver_pairings.py::test_wasm_cluster_a_binding_every_generated_lean_mutant_is_red_or_a_declared_boundary"),
           ("test", "tests/pythscribe/test_gt2_waiver_pairings.py::test_wasm_cluster_a_binding_is_green_before")]),
    # found by the transitive resolver (opus r4 B-1): the CI-only Kani bounded model check of the zone classifier
    # #518 sweep17: ONE authority (scripts/kani_gate.py) owns the gated set + the verdict; its --controls plant one
    # zones.rs bug per harness in a scratch copy (each RED for its own assertion) and a renamed harness (inventory RED).
    # Stays CI-only: Kani has no Windows build and the release host is Windows; ci.yml's Kani job is in
    # scripts/require_ci_success.py REQUIRED_CI_JOBS, so release.sh refuses a tag whose Kani job is not green.
    _gate("kani-zone-classifier", ["crates/pyths_expand/src/kani_proofs.rs", "scripts/kani_gate.py"], "scripts/kani_gate.py",
          ["ci.yml"], [("selftest", "scripts/kani_gate.py --controls")],
          local_waiver="CI-only by platform: Kani (CBMC) has no Windows build; release.sh requires the green CI Kani job "
                       "(require_ci_success.py REQUIRED_CI_JOBS) (#518 sweep17)"),
    # ---- differential / conformance -----------------------------------------------------------------------
    # ---- the branded JS representation family (spec 29-09-26-lib-js-branded-repr) via its ONE local authority --
    _gate("branded-gate", ["scripts/branded_gate.sh"], "scripts/branded_gate.sh", ["release.sh"],
          [("builtin", "tests/differential/branded_controls.mjs", "CONTROL FAILED ")]),
    _gate("runtime-unit", ["crates/pyths_runtime/js/runtime.test.js"], "node --test crates/pyths_runtime/js/runtime.test.js",
          ["branded_gate.sh", "ci.yml"], [("builtin", "tests/differential/branded_controls.mjs", 'control("V-UNIT"')]),
    _gate("branded-node-suites", ["runtime/src/fast_entries.test.mjs", "runtime/src/branded_repr.test.mjs",
                                  "runtime/src/dict_producers.test.mjs"],
          "node --test runtime/src/fast_entries.test.mjs runtime/src/branded_repr.test.mjs runtime/src/dict_producers.test.mjs",
          ["branded_gate.sh"], [("builtin", "runtime/src/fast_entries.test.mjs", "C1 (V7a control)"),
                                ("builtin", "runtime/src/dict_producers.test.mjs", "P-a (control)"),
                                ("builtin", "tests/differential/branded_controls.mjs", 'control("V3"')]),
    _gate("exc-cross-copy", ["runtime/src/exc_cross_copy.test.mjs"],
          "node --test runtime/src/exc_cross_copy.test.mjs", ["branded_gate.sh"],
          [("builtin", "runtime/src/exc_cross_copy.test.mjs", "a foreign exception never matches an unrelated builtin")]),
    _gate("dict-producers-structural", ["runtime/scripts/check_dict_producers.mjs"],
          "node runtime/scripts/check_dict_producers.mjs", ["branded_gate.sh"],
          [("builtin", "tests/differential/branded_controls.mjs", 'control("V2p-d"'),
           ("builtin", "runtime/src/dict_producers.test.mjs", "P-b (control)")]),
    _gate("branded-controls", ["tests/differential/branded_controls.mjs", "tests/differential/corpus.d/branded_spots.json"],
          "node tests/differential/branded_controls.mjs", ["branded_gate.sh"],
          # V4 builds the pre-R4 compiler from git HISTORY: a release.sh Phase 3 (dev tree) gate; the squashed public
          # tree has no ad13ed20, so there V4 needs PYTHS_PREFIX_BIN (it is RED, never skipped, without it)
          [("builtin", "tests/differential/branded_controls.mjs", "process.exit(bad.length ? 1 : 0)")]),
    # nanprop (PROPOSED, H5; PLAN_nanprop.md close-out row) + DIFFKIT round 2 (which owns the judge from r2): the two
    # round-2 node scripts (the V8 recorder's AST whitelist and its counting hook axis) and the round-2 / round-3 controls
    _gate("sweep-judge-selftest", ["tests/sweep_judge/__init__.py", "tests/sweep_judge/test_sweep_judge.py",
                                   "tests/sweep_judge/v8_observe.mjs", "tests/sweep_judge/js_float_paths.mjs",
                                   "tests/sweep_judge/observer_hooks.mjs", "tests/sweep_judge/v8_hook_axis.mjs",
                                   "tests/sweep_judge/observer_hooks_axis.mjs", "tests/sweep_judge/record_paths.mjs"],
          "-m pytest -q tests/sweep_judge", ["pip_suite_gate.sh"],
          [("test", "tests/sweep_judge/test_sweep_judge.py::test_the_mutation_controls_are_all_red"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_container_and_complex_mutations_are_red"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_a_judge_dropping_a_field_lets_a_control_through"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_exception_observation_is_recursive_and_terminates"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_js_lane_controls_are_red"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_controls_are_derived_from_the_observer"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_observer_float_paths_are_whitelisted"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_r9_show2_array_literal_is_blind_without_its_arity_controls"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_js_lane_observer_moves_no_value_through_an_array"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_observer_has_one_float_transport"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_observer_is_fully_covered_by_its_controls"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_observer_reads_only_type_exact"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_type_exact_readers_are_c_slots"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_observer_runs_no_user_code_on_the_generated_axis"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_each_type_exact_mutant_is_killed_by_the_axis"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_observer_runs_no_user_code_at_any_position"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_each_exception_path_mutant_is_killed_by_the_positions_axis"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_spoofed_builtin_owner_mutant_is_killed"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_js_lane_observer_runs_no_user_method_by_its_ast"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_js_lane_observer_runs_no_user_code_at_any_position"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_v8_recorder_is_whitelisted"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_v8_recorder_runs_no_hook"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_v8_recorder_is_fully_covered_by_its_axis"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_builtin_exception_texts_are_observed"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_r3_b2_library_admission_is_by_type_identity"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_r3_b2_library_mutants_are_killed"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_each_v8_writer_mutant_is_killed_by_the_axis"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_v8_whitelist_checker_mutants_fail_its_controls"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_v8_whitelist_checker_axis"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_the_v8_whitelist_checker_is_fully_covered"),
           ("test", "tests/sweep_judge/test_sweep_judge.py::test_r4_3_a_recorded_value_leaves_only_through_the_recorder")]),
    # DIFFKIT (PROPOSED, H5; plans/PLAN_DIFFKIT.md §8): THE shared validation toolkit's acceptance proxy -- every
    # historical reviewer witness replayed against tests/differential/diffkit/ is RED, and each toolkit rule weakened
    # in place makes its control fail; run by the pip suite after its pytest body (`gate diffkit-controls`)
    _gate("diffkit-controls", ["tests/differential/diffkit/__main__.py", "tests/differential/diffkit/__init__.py",
                               "tests/differential/diffkit/core.py", "tests/differential/diffkit/commit.py",
                               "tests/differential/diffkit/coverage_gate.py", "tests/differential/diffkit/mutants.py",
                               "tests/differential/diffkit/perf.py", "tests/differential/diffkit/test_diffkit_controls.py"],
          "-m pytest -q tests/differential/diffkit/test_diffkit_controls.py", ["pip_suite_gate.sh"],
          [("test", "tests/differential/diffkit/test_diffkit_controls.py::test_c1_duplicate_ids_fail_closed"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_c2_zero_executed_is_red"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_c3_comparator_keys_on_the_union_and_full_outcomes"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_c4_the_judge_tells_python_equal_values_apart"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_c4_live_through_the_js_lanes"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_c5_the_judge_gaps_are_closed"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_c5_the_toolkit_program_moves_no_float_through_an_array"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_c5_live_nan_sign_through_the_lanes"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_c6_exception_observation_is_not_lossy"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_c7_coverage_is_whole_function_with_no_exemption"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_c8_perf_gate_is_unrounded_fail_closed_and_computed"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_c9_mutant_table_is_reproducible"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_the_controls_bind_the_toolkit"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_the_oracle_runs_under_the_shared_hashseed_pin"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_harness_failures_compare_by_kind_and_message_not_by_work_path"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_commit_rows_become_ratcheted_corpus_rows"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_program_stdout_is_observed_and_never_swallows_the_protocol"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_r2_b1_a_pin_never_turns_non_execution_into_success"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_r2_b2_a_process_failure_after_the_observation_is_red"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_r2_b3_the_toolkit_observation_runs_no_user_code"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_r2_b4_coverage_fails_closed_on_unclean_rows"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_r3_b1_a_shutdown_finalizer_error_is_red"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_r3_b1_round_2s_hook_head_is_red_on_the_witness"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_r4_1_the_reported_message_and_every_side_are_judged"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_r4_1_a_long_outcome_is_clipped_losslessly"),
           ("test", "tests/differential/diffkit/test_diffkit_controls.py::test_r4_3_the_js_lane_line_is_written_by_the_recorder")]),
    # ---- LINC, the inclusion table (owner-approved H5 rows, 2026-11-12; plans/H5_linc_gate_registry.diff) -----------
    # THE inclusion table == its twins == the built runtime's surface == CPython's names (G1-G4, G6; with --evidence
    # G5: the evidence names the current runtime + binary hashes); each equality's negative control N1-N6 is RED
    _gate("linc-table", ["scripts/gen_linc.py", "admission/inclusion.json", "admission/cpython_names.json",
                         "admission/linc_verdicts.json", "crates/pyths_codegen_js/src/linc_table.rs",
                         "runtime/src/linc_table.js", "tests/linc/manifest.json", "tests/linc/test_gen_linc.py"],
          "scripts/gen_linc.py --check", ["pretag_gate.py"],
          [("test", "tests/linc/test_gen_linc.py::test_n1_edited_twin_row_is_red"),
           ("test", "tests/linc/test_gen_linc.py::test_n2_table_row_the_runtime_lacks_is_red"),
           ("test", "tests/linc/test_gen_linc.py::test_n3_hand_added_facade_export_is_red"),
           ("test", "tests/linc/test_gen_linc.py::test_n3b_reopened_host_fallthrough_is_red"),
           ("test", "tests/linc/test_gen_linc.py::test_n4_admitting_a_host_name_is_red"),
           ("test", "tests/linc/test_gen_linc.py::test_n5_stale_evidence_is_red"),
           ("test", "tests/linc/test_gen_linc.py::test_n6_deleted_cpython_name_is_red")]),
    # The generated sweep on the shipped binary: every cell is CPython's answer or its refusal, every manifest row has
    # a cell, and L8 (verification/LincCall.lean) is decided BY THE KERNEL on the REAL `call` + `ports` sweep (0
    # rejected cells); paired with the planted runtime faults and the planted wrong observation (tests/linc/controls.py)
    _gate("linc-binding", ["tests/differential/generators/linc.py", "tests/linc/verdicts.py", "tests/linc/controls.py",
                           "tests/linc/manifest.json", "admission/linc_loud_backlog.json",
                           "tests/linc/mutants_lincint.json", "tests/linc/mutant_rows_lincint.json",
                           "tests/linc/coverage_targets_lincint.json", "tests/linc/corpus_main_vs_head.py",
                           "tests/linc/mutant_rows_lincint_k.json", "tests/linc/mutant_rows_lincint_re.json",
                           "tests/linc/mutants_linc2.json", "tests/linc/mutant_rows_linc2.json",
                           "tests/linc/coverage_targets_linc2.json",
                           "tests/linc/view_escape.py", "tests/linc/dir_sweep.py", "tests/linc/dir_sweep_pins.json",
                           "tests/linc/iter_lifetime.py", "tests/linc/iter_lifetime_pins.json",
                           "tests/linc/hook_count.py", "tests/linc/hook_count_pins.json",
                           "tests/linc/hash_history.py", "tests/linc/iter_close_scan.py",
                           "tests/linc/iter_close_scan.mjs",
                           "tests/linc/hash_history_r5.py",
                           "tests/linc/core_state_scan.py", "tests/linc/core_state_scan.mjs",
                           "tests/linc/replacement_history.py", "tests/linc/sum_order.py"],
          "tests/linc/controls.py", ["pretag_gate.py"],
          [("builtin", "tests/linc/controls.py", "return 1 if bad else 0")]),
    # The LINC perf rows, judged by `diffkit perf` (class computed, unrounded) against the previous release's build
    _gate("linc-perf", ["tests/linc/perf_bench.py", "tests/differential/diffkit/perf.py"],
          "tests/differential/diffkit/__main__.py perf", ["release.sh"],
          [("test", "tests/differential/diffkit/test_diffkit_controls.py::test_c8_perf_gate_is_unrounded_fail_closed_and_computed")]),
    # The LINC compile tier (C1-C6, the static arity, the host-only name, the counted `*` call and builtin value):
    # every static complement read of the generated table is refused with its key first. Its tests are in
    # crates/pyths_codegen_js/src/linc.rs (the workspace manifest builds them), so the row rides the ONE cargo-test line;
    # paired controls: the registered JS-emitter faults `linc_lower_offtable`, `linc_star_tableonly`, `linc_arity_off`,
    # `linc_host_only_off`.
    _gate("linc-compile", ["Cargo.toml"], "cargo test --workspace", ["release.sh", "ci.yml"],
          [("builtin", "crates/pyths_codegen_js/src/linc.rs", "fn control_linc_lower_offtable_is_red()"),
           ("builtin", "crates/pyths_codegen_js/src/linc.rs", "fn control_linc_star_tableonly_is_red()"),
           ("builtin", "crates/pyths_codegen_js/src/linc.rs", "fn control_linc_arity_off_and_host_only_off_are_red()")],
          rides="cargo-test"),
    # ci.yml runs the rows in parallel slices: the gate there is the VERDICT over all of them, never a slice
    _gate("cpython-differential", ["tests/differential/run.mjs", "tests/differential/shards.mjs",
                                   "tests/differential/corpus.d/MANIFEST.json"],
          {"release.sh": "tests/differential/run.mjs", "ci.yml": "tests/differential/run.mjs --verdict"},
          ["release.sh", "ci.yml"],
          [("drill", "run-mjs-manifest"), ("drill", "run-mjs-value-divergence"),
           ("drill", "run-mjs-main-pin"), ("drill", "run-mjs-main-pin-dropped"),
           # GT2 #613: every spawn is bounded; each mutant of the bound turns a generated (kind x side) cell RED
           ("test", "tests/pythscribe/test_differential_timeout_613.py::test_each_run_mjs_mutant_of_the_613_lines_turns_a_generated_cell_red"),
           ("test", "tests/pythscribe/test_gate_registry.py::test_run_mjs_required_oracle_absent_is_red"),
           ("test", "tests/pythscribe/test_differential_shards.py::test_each_planted_fault_is_red_and_named"),
           ("test", "tests/pythscribe/test_differential_shards.py::test_without_its_check_the_verdict_accepts_the_fault"),
           ("test", "tests/pythscribe/test_differential_shards.py::test_each_workflow_fault_is_red"),
           # #490s r5 B1: the oracle PYTHONHASHSEED=0 pin is load-bearing (a str-set row goes RED unpinned) and its
           # override knob cannot be inherited by a release (Phase 0 refuses it)
           ("builtin", "tests/differential/branded_controls.mjs", 'control("V-HASHSEED"'),
           ("drill", "release-phase0-oracle-hashseed")]),
    # opus r4 S-1: the Rust workspace suite is the largest LOCAL release gate (it carries the integration-test
    # differentials -- behavioral_differential.rs, twin_consistency_491.rs, str_method_matrix.rs -- that two EXEMPT
    # reasons below rely on). Narrowing it (`--lib`, `-p`, `--exclude`, `--no-run`, ...) is RED, on ANY
    # `cargo test` line of release.sh (`owns`), not only on the lines that still spell the full command.
    _gate("cargo-test", ["Cargo.toml"], "cargo test --workspace", ["release.sh", "ci.yml"],
          [("test", "tests/pythscribe/test_gate_registry.py::test_cargo_test_row_red_when_release_sh_narrows_it")],
          forbid=("--lib", "--bins", "--bin ", "--test ", "--tests", "--exclude", "-p ", "--package", "--skip",
                  "--doc", "--examples", "--no-run", "--benches"),
          owns={"release.sh": r"\bcargo\s+test\b"},
          # A.16: the receipt verifier sums `test result: ok. N passed` over the gate's log == the platform pin
          count={"re": r"test result: ok\. (\d+) passed", "pin": "cargo_test_workspace"}),
    # opus r4 B-1: the Iron-Rule gate that escaped discovery through `npm run verify:psc` (examples/clones/
    # package.json). Registered with a drill + a vacuity twin, and wired into release.sh Phase 3 as well (a CI-only
    # gate is not a local release gate).
    _gate("clones-iron-rule", ["examples/clones/scripts/verify-psc.mjs"],
          {"release.sh": "examples/clones/scripts/verify-psc.mjs", "ci.yml": "npm run verify:psc"},
          ["release.sh", "ci.yml"], [("drill", "verify-psc-iron-rule")]),
    # the generic conformance corpus harness (main 4c9c2a7f: autotester / micropython / rustpython / nuitka_basics /
    # p2w_golden are its registered corpora): release.sh runs every registered corpus in Phase 3 (gate mode) and again
    # in Phase 5b (`--emit-evidence`, the same ratchet + the record emission); ci.yml runs `harness.py autotester`.
    _gate("conformance-harness", ["tests/conformance/harness.py"], "tests/conformance/harness.py", ["release.sh", "ci.yml"],
          [("test", "tests/pythscribe/test_conformance_harness.py::test_i_triage_matcher_is_exact"),
           ("test", "tests/pythscribe/test_conformance_harness.py::test_i_stale_triage_entry_goes_red"),
           ("test", "tests/pythscribe/test_conformance_harness.py::test_j_harness_side_source_edit_goes_red"),
           ("drill", "conformance-harness-ratchet")]),
    # the emit-path negative controls (validation C17 + C31): a control SCRIPT run as a gate step in Phase 0; its own
    # meta-mutant (`classify_c17_lenient`, the r4 failure C17 must not have) is the built-in vacuity twin.
    _gate("evidence-emit-controls", ["tests/conformance/test_emit_evidence.py"], "tests/conformance/test_emit_evidence.py",
          ["release.sh"], [("builtin", "tests/conformance/test_emit_evidence.py", "classify_c17_lenient")]),
    _gate("test-grammar", ["scripts/test-grammar.py"], "scripts/test-grammar.py", ["ci.yml", "pip_suite_gate.sh"],
          [("builtin", "scripts/test-grammar.py", "PINNED_WITNESSES")]),
    # GTT4 #518: a clean fixture GREEN; planted false accepts (a compound header's `:` optional) and false rejects (a
    # compound statement the corpus uses dropped) RED; the shape checks (empty population, too few derivations) RED
    _gate("grammar-fuzz", ["scripts/grammar-fuzz.py"], "scripts/grammar-fuzz.py", ["ci.yml", "pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_grammar_fuzz_clean_fixture_is_green"),
           ("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_grammar_fuzz_planted_false_accepts_are_red"),
           ("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_grammar_fuzz_planted_false_rejects_are_red"),
           ("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_grammar_fuzz_shape_checks_are_red")]),
    # GTT4 #518: a LIVE planted miscompile (the test-faults compiler + one codegen fault) -> ratchet REGRESSION; the same
    # compiler with no fault GREEN on the same fixture
    _gate("wasm-net", ["tests/differential/wasm_net/wasm_net.py"], "tests/differential/wasm_net/wasm_net.py", ["ci.yml", "pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_wasm_net_live_planted_miscompile_is_red_and_the_same_compiler_unfaulted_is_green")],),
    # GTT4 #518: a wrong raw-export value for one function (generated over int / bool / float returns) RED naming it;
    # HYPOTHESIS_MAX 0 / -1 / non-integer -> EXAMPLE BUDGET RED; every phase must EXECUTE its budget
    _gate("pbt-cluster-a", ["tests/differential/wasm_net/pbt_cluster_a.py"], "pbt_cluster_a.py", ["ci.yml", "pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_pbt_clean_green_and_a_wrong_raw_export_value_is_red_naming_the_function"),
           ("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_pbt_example_budget_cannot_reach_zero")],),
    # GTT3 #518: the corpus count is pinned (empty / shrunk -> CORPUS COUNT RED); generated grammar mutants (every
    # `":" suite` optional, every ?compound_stmt alternative dropped) RED, the first-header-only boundary measured
    _gate("acceptor-demo", ["examples/constrained-decoding/acceptor_demo.py"], "acceptor_demo.py", ["ci.yml", "pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_acceptor_demo_green_before_and_corpus_count_is_pinned"),
           ("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_acceptor_demo_generated_grammar_mutants_are_red_or_the_measured_boundary")],),
    # GTT3 #518: a clean docs fixture GREEN; a planted failing block per doc RED and named; relabelled fences ->
    # JUDGED-COUNT RED (the new floor); the script's own verdict mutants (always / never RED, floor 0) killed
    _gate("test-readme", ["scripts/test-readme.mjs"], "scripts/test-readme.mjs", ["ci.yml", "pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_readme_clean_fixture_is_green_and_each_planted_failing_block_is_red_and_named"),
           ("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_readme_judged_count_floor_is_red_when_executable_fences_are_relabelled"),
           ("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_readme_pairing_kills_each_verdict_mutant_of_the_script")],),
    # GTT4 #518: a clean mirror GREEN; planted broken packages (runtime tarball without sources, vite plugin not
    # compiling .ps, each scaffolded file dropped, a scaffold template that does not compile) RED; next-plugin measured
    _gate("test-packaging", ["scripts/test-packaging.mjs"], "scripts/test-packaging.mjs", ["ci.yml", "pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_packaging_clean_green_and_each_planted_broken_package_is_red"),
           ("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_packaging_broken_next_plugin_is_the_measured_boundary")],),
    # #518 sweep17: layer 2 is REQUIRED (unset LEAN4EXPORT_BIN / NANODA_BIN -> exit 3 RED, never a SKIP); the paired
    # controls: unset bins RED, a tampered export RED (nanoda def_eq), a narrowed footprint RED (propext not found),
    # and the vacuity twin (nanoda replaced by `true`) GREEN on the tampered export.
    _gate("comparator-nanoda", ["verification/comparator/run_comparator.sh", "verification/comparator/comparator_controls.py"],
          "comparator/run_comparator.sh", ["ci.yml"], [("selftest", "comparator/comparator_controls.py")],
          local_waiver="CI-only: lean4export + nanoda are not provisioned on the release host; required CI job "
                       "\"Comparator (independent-kernel re-check)\" (#518 sweep17)"),
    # found by the R3b entrypoint-side discovery (fable r2 #3): differential/interop suites ci.yml runs
    # GTT4 #518: one kernel's output diverging on one leg (first / last kernel x js / js+wasm) RED naming exactly it; a
    # dropped kernel and an absent oracle under PYTHS_ORACLE_REQUIRED=1 RED
    _gate("livermore-differential", ["tests/differential/livermore/run.mjs"], "tests/differential/livermore/run.mjs",
          ["ci.yml", "pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_livermore_clean_fixture_green_and_one_kernel_divergence_per_leg_is_red_naming_it"),
           ("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_livermore_dropped_kernel_and_required_oracle_are_red")]),
    # GTT4 #518: a divergence planted in the seed's first / last case RED naming it; an oracle rejecting every candidate
    # -> CASE COUNT RED; an absent oracle under PYTHS_ORACLE_REQUIRED=1 RED
    _gate("grammar-differential-fuzz-gen", ["tests/differential/fuzz_gen.mjs"], "tests/differential/fuzz_gen.mjs",
          ["ci.yml", "pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_fuzz_gen_clean_green_and_planted_case_divergence_is_red_naming_the_case"),
           ("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_fuzz_gen_oracle_rejecting_every_candidate_is_case_count_red_and_required_oracle_is_red")],),
    # GTT4 #518: one case per template diverging RED naming it; an oracle rejecting one legal identifier -> SHAPE RED;
    # an absent oracle under PYTHS_ORACLE_REQUIRED=1 RED
    _gate("identifier-sanitization", ["tests/differential/gen_identifier_cases.mjs"],
          "tests/differential/gen_identifier_cases.mjs", ["ci.yml", "pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_identifier_clean_green_and_one_case_per_template_is_red_naming_it"),
           ("test", "tests/pythscribe/test_gtt4_waiver_pairings.py::test_identifier_oracle_rejecting_one_legal_identifier_is_shape_red_and_required_oracle_is_red")],),
    _gate("jsinterop-suite", ["tests/jsinterop/run.mjs", "tests/jsinterop/cases.json"], "tests/jsinterop/run.mjs", ["ci.yml", "pip_suite_gate.sh"],
          # GT2 #518: every expectation mutated -> each case RED; an empty / shrunk / grown cases.json -> CASE COUNT RED
          [("test", "tests/pythscribe/test_gt2_waiver_pairings.py::test_jsinterop_green_before_and_every_expectation_mutant_is_red"),
           ("test", "tests/pythscribe/test_gt2_waiver_pairings.py::test_jsinterop_case_count_is_pinned"),
           ("test", "tests/pythscribe/test_gt2_waiver_pairings.py::test_jsinterop_filtered_run_is_not_the_gate_verdict")],),
    # #858: `__name__` on every way to start a module; each part of the rule broken in the runtime or the compiler -> its row RED
    _gate("modname", ["tests/modname/run.mjs"], "tests/modname/run.mjs", ["pip_suite_gate.sh"],
          [("selftest", "tests/modname/controls.mjs")]),
    _gate("modname-controls", ["tests/modname/controls.mjs"], "tests/modname/controls.mjs", ["pip_suite_gate.sh"],
          [("builtin", "tests/modname/controls.mjs", "STAYED GREEN "),
           ("builtin", "tests/modname/controls.mjs", "NOT GREEN before any control")]),
    # GTT3 #518: a generated divergence in EVERY .ps twin is RED on its [ps] track only; the suite shape is pinned
    _gate("libinterop-suite", ["tests/libinterop/run.mjs"], "tests/libinterop/run.mjs", ["ci.yml", "pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_libinterop_green_before_and_every_twin_divergence_is_red_on_its_ps_track"),
           ("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_libinterop_suite_shape_is_pinned")],),
    # #625 (owner-approved H5 lines, 2026-11-24): the heap-exhaustion gate, its generator and its paired controls
    _gate("heap-exhaustion-625", ["tests/differential/heap_exhaustion/gen_heap_625.mjs",
                                  "tests/differential/heap_exhaustion/alloc_cause_625.py",
                                  "tests/pythscribe/test_heap_exhaustion_625.py"],
          "-m pytest -q tests/pythscribe/test_heap_exhaustion_625.py", ["pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_heap_exhaustion_625.py::test_heap_alloc_harness_control_is_red"),
           ("test", "tests/pythscribe/test_heap_exhaustion_625.py::test_heap_exhaustion_control_compiler_mutant_is_red"),
           ("test", "tests/pythscribe/test_heap_exhaustion_625.py::test_heap_exhaustion_control_trap_arm_ignoring_the_cause_is_red"),
           ("test", "tests/pythscribe/test_heap_exhaustion_625.py::test_heap_exhaustion_batch_control_cause_ignored_is_red"),
           ("test", "tests/pythscribe/test_heap_exhaustion_625.py::test_heap_exhaustion_pip_settle_control_cause_ignored_is_red"),
           ("test", "tests/pythscribe/test_heap_exhaustion_625.py::test_heap_exhaustion_pip_settle_classifier_control_is_red"),
           ("test", "tests/pythscribe/test_heap_exhaustion_625.py::test_heap_exhaustion_classifier_control_is_red"),
           ("test", "tests/pythscribe/test_heap_exhaustion_625.py::test_heap_exhaustion_every_path_control_is_red")]),
    # ---- dev-only gates (stripped from the public mirror) -------------------------------------------------
    _gate("drift-gate", ["tools/compiler_kg/drift_check.py", "tools/compiler_kg/drift_baseline.json"],
          "tools/compiler_kg/drift_check.py --require-committed-baseline --repo", ["release.sh"],
          [("test", "tools/compiler_kg/test_temporal_drift.py::test_E1_one_sided_new_on_mirror_goes_red"),
           ("test", "tools/compiler_kg/test_temporal_drift.py::test_NEGATIVE_empty_alias_table_ships_the_same_one_sided_add_green"),
           # opus r3 S3 (#498 residual closed): unequal kinds are watched with acks; a brand-new kind is RED
           ("test", "tools/compiler_kg/test_temporal_drift.py::test_preexisting_unequal_kind_is_watched_legit_literal_green_new_one_sided_red"),
           ("test", "tools/compiler_kg/test_temporal_drift.py::test_new_kind_on_one_side_only_is_red_until_acked"),
           # opus r4 S-3: --ack-new-kind names each kind; an unnamed second new kind is RED
           ("test", "tools/compiler_kg/test_temporal_drift.py::test_ack_new_kind_admits_only_the_named_kinds"),
           # opus r4 S-2: the committed-baseline property is enforced AT THE POINT OF USE (closes the TOCTOU after
           # the Phase-0 guard, and any conditional wrapper around it)
           ("test", "tools/compiler_kg/test_temporal_drift.py::test_require_committed_baseline_refuses_untracked_and_uncommitted"),
           ("drill", "drift-baseline-point-of-use"),
           ("selftest", "test_temporal_drift.py")], scope="dev"),
    # B3 (opus r3): the Phase-0 COMMITTED-baseline guard is itself a gate -- its drill extracts it from the real
    # release.sh and requires RED on an uncommitted baseline (deleted / moved / `|| true`-neutered -> the drill FAILS).
    _gate("drift-baseline-committed", ["scripts/release.sh"], "git diff --quiet HEAD -- tools/compiler_kg/drift_baseline.json",
          ["release.sh"], [("drill", "drift-baseline-committed")], scope="dev", forbid=("--allow-dirty",)),
    _gate("doc-numbers", ["scripts/check-doc-numbers.mjs"], "scripts/check-doc-numbers.mjs --tests", ["release.sh"],
          [("selftest", "scripts/check-doc-numbers.mjs --selftest")], scope="dev"),
    # GTT3 #518: every FORBIDDEN alternative planted (unscrubbed .txt -> ABORT, nothing committed; .py -> ABORT or
    # scrubbed; stripped dir -> GREEN) through the real script on a fixture repo; the neutered-scan twin ships the leak
    _gate("public-scrub-safety", ["scripts/make-public-snapshot.sh", "scripts/published_bytes.py"],
          "scripts/make-public-snapshot.sh release", ["release.sh"],
          [("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_the_published_bytes_are_the_tested_bytes"),
           ("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_a_scrubbed_rust_file_has_the_layout_of_rustfmt_and_no_other"),
           ("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_the_edits_of_the_published_files"),
           ("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_a_mirror_given_by_a_relative_path_is_the_one_checked"),
           ("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_the_release_output_sends_nobody_to_push"),
           ("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_scrub_safety_clean_fixture_is_green_and_commits"),
           ("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_scrub_safety_every_generated_forbidden_term_planted_is_red_or_scrubbed"),
           ("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_scrub_safety_neutered_scan_ships_the_leak_and_the_judge_sees_it"),
           ("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_scrub_safety_a_published_test_that_needs_a_removed_file_stops_the_snapshot")],
          scope="dev"),
    # ---- versions -----------------------------------------------------------------------------------------
    _gate("check-versions", ["scripts/check_versions.py"], "scripts/check_versions.py", ["release.sh", "ci.yml"],
          [("drill", "check-versions")]),
    _gate("guard-tag-version", ["scripts/guard_tag_version.py"], "guard_tag_version.py",
          ["release.yml", "publish-pypi.yml", "pretag_gate.py"], [("drill", "guard-tag-version")]),
    # ---- release chain (release.yml / publish-pypi.yml are FROZEN; controls are the existing tests) --------
    _gate("prepare-payloads", ["scripts/prepare_release_payloads.py"], "prepare_release_payloads.py",
          ["release.sh", "pip_suite_gate.sh", "pretag_gate.py"],
          [("test", "tests/pythscribe/test_runtime_payload.py::test_c5_control_one_crlf_file_is_red")]),
    _gate("verify-runtime-mirror", ["scripts/verify_runtime_mirror.py"], "verify_runtime_mirror.py",
          ["release.sh", "pretag_gate.py", "release.yml"],
          [("test", "tests/pythscribe/test_runtime_payload.py::test_d1_control_one_byte_edit_is_red_naming_the_file")]),
    _gate("verify-scaffolder-mirror", ["scripts/verify_scaffolder_mirror.py"], "verify_scaffolder_mirror.py",
          ["pretag_gate.py", "release.yml"],
          [("test", "tests/pythscribe/test_wheel_m7.py::test_m7_3_scaffolder_mirror_gate_is_green_and_one_byte_edit_is_red")]),
    # ---- #534 C1 (CORE-MATH blob; requirements §4.7/§4.8): every gate is a pretag gate (release.sh runs pretag);
    # crm-source-provenance and crm-feature-scan also run in the pip suite gate (= push CI). Every control is a
    # SANDWICH (clean GREEN, mutant RED, the RED names its cause) and the registry no-op arm runs the REGISTERED
    # pretag entry over a corrupted COPY of the tree (PYTHS_CRM_ROOT).
    _gate("crm-blob-reproducible", ["scripts/crm/build_crm_blob.py", "scripts/crm/build_crm_blob.sh", "scripts/crm/recipe.json"],
          "build_crm_blob.py", ["pretag_gate.py"],
          [("test", "tests/pythscribe/test_crm_blob_reproducible.py::test_committed_blob_byte_flip_is_red_through_the_registered_gate"),
           ("test", "tests/pythscribe/test_crm_blob_reproducible.py::test_nc_c1_semantic_source_edit_changes_the_exp_blob"),
           ("test", "tests/pythscribe/test_crm_blob_reproducible.py::test_nc_c2_nontrapping_fptoint_changes_every_cast_bearing_unit"),
           ("test", "tests/pythscribe/test_crm_blob_reproducible.py::test_symbol_attribution_is_total_and_nc_c4_is_red"),
           ("test", "tests/pythscribe/test_crm_blob_reproducible.py::test_layout_fixpoint_arm_is_red"),
           # MU2 2.3 (the `ucd` unit, pyths_ucd's wasm32 build through the same gate)
           ("test", "tests/pythscribe/test_crm_blob_reproducible.py::test_ucd_blob_one_byte_edit_is_red_through_the_registered_gate"),
           ("test", "tests/pythscribe/test_crm_blob_reproducible.py::test_ucd_unit_is_reproducible_and_the_mvp_flag_drop_is_red"),
           ("test", "tests/pythscribe/test_crm_blob_reproducible.py::test_rust_toolchain_pin_mismatch_errors"),
           ("test", "tests/pythscribe/test_crm_blob_reproducible.py::test_ucd_entry_signature_drift_errors"),
           ("test", "tests/pythscribe/test_crm_blob_reproducible.py::test_ucd_dwarf_strip_drop_is_red")]),
    _gate("crm-source-provenance", ["scripts/crm/provenance.py"], "provenance.py", ["pretag_gate.py", "pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_crm_source_provenance.py::test_nc_c14_comment_only_edit_is_red_here_and_invisible_to_the_blob"),
           ("test", "tests/pythscribe/test_crm_source_provenance.py::test_an_unlisted_file_in_a_vendored_tree_is_red")]),
    _gate("crm-feature-scan", ["scripts/crm/feature_scan.py", "scripts/crm/wasmscan.py"], "feature_scan.py",
          ["pretag_gate.py", "pip_suite_gate.sh"],
          [("test", "tests/pythscribe/test_crm_feature_scan.py::test_nc_c15_each_planted_violation_is_red"),
           ("test", "tests/pythscribe/test_crm_feature_scan.py::test_planted_module_in_the_blob_dir_is_red_through_the_registered_gate")]),
    _gate("crm-flag-independence", ["tests/pythscribe/test_crm_flag_independence.py", "scripts/crm/fenv_readers.py"],
          "test_crm_flag_independence.py", ["pretag_gate.py"],
          [("test", "tests/pythscribe/test_crm_flag_independence.py::test_nc_c16_planted_flag_dependent_routine_is_red"),
           ("test", "tests/pythscribe/test_crm_flag_independence.py::test_provenance_audit_entry_removed_is_red"),
           ("test", "tests/pythscribe/test_crm_flag_independence.py::test_nc_c21_planted_caller_in_exp_joins_the_set_and_provenance_goes_red")]),
    _gate("crm-cast-trap", ["tests/pythscribe/test_crm_cast_trap.py"], "test_crm_cast_trap.py", ["pretag_gate.py"],
          [("test", "tests/pythscribe/test_crm_cast_trap.py::test_m1_trap_flag_dropped_fails_the_link_on_ubsan"),
           ("test", "tests/pythscribe/test_crm_cast_trap.py::test_m2_instrumentation_dropped_returns_the_sentinel"),
           ("test", "tests/pythscribe/test_crm_cast_trap.py::test_planted_unbounded_cast_traps_on_the_h8_rows")]),
    _gate("crm-notices", ["scripts/crm/crm_notices.py"], "crm_notices.py", ["pretag_gate.py"],
          [("test", "tests/pythscribe/test_third_party_vendored.py::test_nc_c3_through_the_wheel_check_and_the_registered_gate"),
           ("test", "tests/pythscribe/test_third_party_vendored.py::test_nc_c3b_one_copyright_line_removed_from_the_notice_is_red")]),
    # ---- #534 C6 (the JS backend is correctly rounded; requirements §4.10): pretag gates (release.sh runs pretag).
    _gate("crm-js-fresh", ["crates/pyths_cli/src/commands/crm_runtime.rs", "crates/pyths_codegen_wasm/src/crm/runtime_js.rs"],
          "crm-runtime", ["pretag_gate.py"],
          [("test", "tests/pythscribe/test_crm_js.py::test_nc_c23_crm_js_fresh")]),
    _gate("crm-js-host-math", ["scripts/crm_js_lint.mjs", "runtime/crm_lint_allowlist.json"], "crm_js_lint.mjs",
          ["pretag_gate.py"],
          [("test", "tests/pythscribe/test_crm_js.py::test_nc_c22_lint_mutants_are_red")]),
    _gate("crm-js", ["tests/pythscribe/test_crm_js.py", "tests/pythscribe/crm/js_lanes.py", "tests/pythscribe/crm/run_corpus_js.mjs"],
          "test_crm_js.py", ["pretag_gate.py"],
          [("test", "tests/pythscribe/test_crm_js.py::test_nc_c26_loader_mutants_are_red"),
           ("test", "tests/pythscribe/test_crm_js.py::test_nc_c28_log_base_mutants_are_red"),
           ("test", "tests/pythscribe/test_crm_js.py::test_nc_c30_link_order_mutants_are_red_on_entry_a"),
           ("test", "tests/pythscribe/test_crm_js.py::test_nc_c24_f_a_collector_miss_is_loud_never_a_host_value"),
           ("test", "tests/pythscribe/test_crm_js.py::test_p_c6_generated_rows_equal_cr_ref_and_the_planted_fast_path_is_red")]),
    _gate("verify-wheel-license", ["scripts/verify_wheel_license.py"], "verify_wheel_license.py",
          ["pretag_gate.py", "release.yml", "publish-pypi.yml"],
          [("test", "tests/pythscribe/test_wheel_m5.py::test_h1_control_removing_any_required_notice_is_red")]),
    _gate("gen-third-party-notices", ["scripts/gen_third_party_notices.py"], "gen_third_party_notices.py",
          ["release.sh", "release.yml"],
          # GTT3 #518: fail-closed without cargo-about (both modes) + every generated drift RED (pip gate: the committed
          # tree stands in for the generator); the real-cargo-about leg is the bin-tier drill (release.sh Phase 3)
          [("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_notices_fail_closed_without_cargo_about_in_both_modes"),
           ("test", "tests/pythscribe/test_gtt3_waiver_pairings.py::test_notices_check_is_red_on_every_generated_drift_and_green_unmutated"),
           ("drill", "gen-third-party-notices-drift")]),
    _gate("verify-wheel-set", ["scripts/verify_wheel_set.py"], "verify_wheel_set.py", ["release.yml", "publish-pypi.yml"],
          [("test", "tests/pythscribe/test_wheel_m1.py::test_e4_verify_wheel_set_green_with_five_red_with_four_or_extra")]),
    _gate("verify-wheel-clean", ["scripts/verify_wheel_clean.py"], "verify_wheel_clean.py",
          ["pretag_gate.py", "release.yml", "publish-pypi.yml"],
          [("test", "tests/pythscribe/test_wheel_m1.py::test_h2_verify_wheel_clean_iterates_all_wheels")]),
    _gate("wheel-passthrough", ["scripts/wheel_passthrough.py"], "wheel_passthrough.py", ["release.yml"],
          [("test", "tests/pythscribe/test_wheel_m1.py::test_i5_passthrough_green_on_conforming_fixtures_and_red_on_each_control")]),
    _gate("wheel-server-spot", ["scripts/wheel_server_spot.py"], "wheel_server_spot.py", ["release.yml"],
          [("test", "tests/pythscribe/test_wheel_server_spot.py::test_s2_red_when_wasmtime_is_not_importable")]),
    # GTT3 #518: 8 planted wheel defects in a fresh install of the built wheel (after a clean fresh install is GREEN),
    # each RED at its pinned spot; every plant is platform-neutral (the argv plant reaches both forward branches)
    _gate("wheel-m1-spots", ["scripts/wheel_m1_spots.py"], "wheel_m1_spots.py", ["release.yml"],
          [("test", "tests/pythscribe/test_wheel_m1.py::test_exit_spots_red_on_each_planted_wheel_defect"),
           ("test", "tests/pythscribe/test_wheel_m1.py::test_exit_spot_mutants_cover_distinct_spots"),
           ("test", "tests/pythscribe/test_wheel_m1.py::test_exit_spot_argv_plant_reaches_both_forward_branches")]),
    _gate("readme-spots", ["scripts/readme_spots.py"], "readme_spots.py", ["pretag_gate.py", "release.yml"],
          [("test", "tests/pythscribe/test_wheel_m6_evidence.py::test_k_controls_each_false_claim_is_red")]),
    _gate("lint-release-workflows", ["scripts/lint_release_workflows.py"], "lint_release_workflows.py", ["pretag_gate.py"],
          [("test", "tests/pythscribe/test_wheel_m6_evidence.py::test_wf_m6_each_rule_fires")]),
    _gate("npm-publish-check", ["npm/publish.mjs"], "npm/publish.mjs --check", ["release.yml"],
          [("test", "tests/pythscribe/test_wheel_m6_evidence.py::test_c4_control_a_byte_stamping_would_change_is_red")]),
    _gate("assemble-manifest", ["scripts/assemble_manifest.py"], "assemble_manifest.py", ["release.yml"],
          [("test", "tests/pythscribe/test_wheel_m6_evidence.py::test_m61_controls_each_broken_binding_is_red")]),
    _gate("require-evidence", ["scripts/require_evidence.py"], "require_evidence.py", ["release.yml", "publish-pypi.yml"],
          [("test", "tests/pythscribe/test_wheel_m4_acceptance.py::test_e3_promotion_records_green_and_each_control_refuses")]),
    _gate("require-ci-success", ["scripts/require_ci_success.py"], "require_ci_success.py", ["release.yml"],
          [("test", "tests/pythscribe/test_relhard_round4.py::test_b6_control_removed_required_job_reds_binding"),
           ("test", "tests/pythscribe/test_await_candidate_ci.py::test_a_run_that_is_not_a_candidates_is_refused"),
           ("test", "tests/pythscribe/test_await_candidate_ci.py::test_a_dispatch_counts_only_while_it_does_the_work_of_a_push")]),
    _gate("verify-npm-identity", ["scripts/verify_npm_identity.py"], "verify_npm_identity.py", ["release.yml"],
          [("test", "tests/pythscribe/test_relhard_round5.py::test_fix3_control_omitted_checkout_exits_nonzero")]),
    _gate("verify-dist-manifest", ["scripts/verify_dist_manifest.py"], "verify_dist_manifest.py", ["publish-pypi.yml"],
          [("test", "tests/pythscribe/test_wheel_m6_evidence.py::test_e2_rtp_and_verify_dist_manifest_bind_the_promoted_bytes")]),
    _gate("assemble-rtp", ["scripts/assemble_rtp.py"], "assemble_rtp.py", ["publish-pypi.yml"],
          [("test", "tests/pythscribe/test_wheel_m6_evidence.py::test_e2_rtp_and_verify_dist_manifest_bind_the_promoted_bytes")]),
    _gate("assemble-rtv", ["scripts/assemble_rtv.py"], "assemble_rtv.py", ["publish-pypi.yml"],
          [("test", "tests/pythscribe/test_wheel_m6_evidence.py::test_e3_rtv_assembly_pass_and_every_skipped_check_is_a_fail")]),
    _gate("testpypi-validate", ["scripts/testpypi_validate.py"], "testpypi_validate.py", ["publish-pypi.yml"],
          [("test", "tests/pythscribe/test_wheel_m6_evidence.py::test_e3_testpypi_validate_leg_pure_parts")]),
    # ---- advisory by design (release.yml `continue-on-error`; R-BA not consumed by npm-publish) -----------
    _gate("wheel-acceptance", ["scripts/wheel_acceptance.py", "scripts/assemble_rba.py",
                               "scripts/wheel_acceptance_controller.py", "scripts/acceptance/linux_containers.sh",
                               "scripts/acceptance/native_macos.sh", "scripts/acceptance/native_windows.ps1"],
          "wheel_acceptance.py",
          ["release.yml"],
          [("test", "tests/pythscribe/test_wheel_m4_acceptance.py::test_a6_assemble_rba_pass_and_skipped_check_or_missing_leg_fail")],
          advisory=True),
    _gate("native-node-boundary", ["scripts/native_node_boundary.py"], "native_node_boundary.py", ["native_macos.sh"],
          [("test", "tests/pythscribe/test_wheel_m4_acceptance.py::test_a0_native_leg_verdict_requires_allowed_root_and_a_denying_probe")],
          advisory=True),
]
# The waiver RATCHET: raising this number is a visible, reviewed diff -- a waiver cannot be added silently.
# Lowering it (pairing a waived gate) is the goal; `check` fails if the actual count EXCEEDS it and prints a
# reminder when it is BELOW it (so the ceiling is tightened in the same change that pairs a gate).
WAIVER_CEILING = 2       # sweep17: - 2 paired (#518, kani-zone-classifier / comparator-nanoda) + 1 UNWIRED (web-parity-dom, registered from R3) = 2; GT2: 21 waivers + prod-exec now counted UNWIRED (#578) - 2 paired (#518) = 20; B8a: - 2 paired (#518, spec-validate-str / -dict) = 18; GTT3: - 6 paired (#518) = 12; GTT4: - 9 paired (#518) = 3
LOCAL_WAIVER_CEILING = 2   # sweep17 (#518): 12 CI-only rows now also run by pip_suite_gate.sh; Kani + comparator remain

# R3 -- FILE-based discovery (opus r3 B2, the ROOT fix): a gate is discovered by the FILE that implements it,
# never by how an entrypoint spells its invocation (the r2 regex missed quoted `"$ROOT/…"` paths, `./x.sh`,
# `-m module` and any line containing `--test`). EVERY executable script under these roots must be a
# registered gate file, a registry entrypoint, or EXEMPT with a one-line reason; an unregistered file is RED.
#   scripts/, tools/, verification/, npm/   every script file (.py .sh .mjs .js .cjs .ps1)
#   tests/                                  test-drill ENTRYPOINTS: a Python module with a __main__ guard, or any
#                                           node / shell / PowerShell script (pytest modules are collected by the
#                                           registered pip-suite gate, not invoked)
#   pythscribe/                             `-m`-runnable modules: __main__.py or a __main__ guard
# Everything else (examples/, benchmarks/, runtime/, crates/, packages/ ...) is covered by the SECONDARY
# invocation cross-check below (R3b: shlex-parsed entrypoint lines, never a regex), because those trees hold
# demos/benches/libraries whose scripts are gates only if an entrypoint actually runs them.
SCRIPT_EXT = (".py", ".sh", ".mjs", ".js", ".cjs", ".ps1")
PRUNE_DIRS = frozenset({"node_modules", ".lake", "__pycache__", ".git", "target", ".venv", "venv", "dist",
                        "__pythscribe__", ".pytest_cache"})
DISCOVERY_ROOTS = (("scripts", "all"), ("tools", "all"), ("verification", "all"), ("npm", "all"),
                   ("tests", "entry"), ("pythscribe", "module"))


def _has_main_guard(text: str) -> bool:
    """`if __name__ == "__main__":` at module level (AST, not text)."""
    import ast
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return "__main__" in text              # unparseable -> conservatively treat it as runnable
    for node in tree.body:
        if isinstance(node, ast.If) and isinstance(node.test, ast.Compare):
            names = [node.test.left, *node.test.comparators]
            if any(isinstance(n, ast.Name) and n.id == "__name__" for n in names) and any(
                    isinstance(n, ast.Constant) and n.value == "__main__" for n in names):
                return True
    return False


def _is_corpus_programs_dir(d: Path) -> bool:
    """A conformance corpus's `programs/` tree (main 4c9c2a7f: tests/conformance/<corpus>/programs/**, declared by the
    sibling corpus.json) holds the INPUT programs the registered harness runs -- data, not gate entrypoints -- even when
    a ported upstream test carries a `__main__` guard. Bound to the manifest: a `programs/` dir with NO corpus.json
    beside it is still discovered (test_corpus_programs_are_data_only_under_a_corpus_manifest)."""
    for anc in (d, *d.parents):
        if anc.name == "programs" and (anc.parent / "corpus.json").is_file():
            return True
    return False


def _git_visible_files(root: Path) -> set[str] | None:
    """#567: the files git would SHOW under DISCOVERY_ROOTS -- tracked plus untracked-not-ignored
    (`git ls-files -co --exclude-standard`). Gitignored scratch (tests/differential/.xengine_scratch/*,
    livermore/.scratch/*.run.mjs, node_modules) is a run's OUTPUT, not a repo script, so it must not turn R3 RED
    on a tree that is clean in git. None when `root` is not a git work tree (a copied drill tree): the raw walk
    then stands alone, which can only over-report, never hide a script."""
    try:
        r = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "-co", "--exclude-standard", "--",
                            *(top for top, _ in DISCOVERY_ROOTS)],
                           capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return {p.decode("utf-8", "replace").replace("\\", "/") for p in r.stdout.split(b"\0") if p}


def discover_scripts(root: Path) -> dict[str, str]:
    """{repo-relative path: why it is a discovery candidate} for every executable script under DISCOVERY_ROOTS
    that git does not ignore (#567)."""
    out: dict[str, str] = {}
    visible = _git_visible_files(root)
    for top, mode in DISCOVERY_ROOTS:
        base = root / top
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in PRUNE_DIRS)
            if _is_corpus_programs_dir(Path(dirpath)):
                continue
            for fn in sorted(filenames):
                if not fn.endswith(SCRIPT_EXT):
                    continue
                path = Path(dirpath) / fn
                rel = path.relative_to(root).as_posix()
                if visible is not None and rel not in visible:   # #567: gitignored run output
                    continue
                if mode == "all":
                    out[rel] = f"a script under {top}/"
                    continue
                if fn.endswith(".py"):
                    if fn == "__main__.py":
                        out[rel] = "a `-m`-runnable __main__.py"
                    elif _has_main_guard(path.read_text(encoding="utf-8", errors="replace")):
                        out[rel] = ("a test-drill entrypoint (__main__ guard)" if mode == "entry"
                                    else "a `-m`-runnable module (__main__ guard)")
                elif mode == "entry" and not fn.endswith(".js"):
                    out[rel] = "a test-drill node/shell/PowerShell entrypoint"
    return out


_NT = ("`node --test` unit-assertion suite (ci.yml node-and-e2e; CI-only, pinned assertions, no planted "
       "control -- #518)")
EXEMPT = {
    # ---- relfast0210: Phase 7 of release.sh, after the last receipt check
    "scripts/await_candidate_ci.py": "WAITER, not a gate: it asks require_ci_success.verify (the require-ci-success row, "
        "which release.yml runs before npm) until the commit is green. It has no receipt because the run it waits for "
        "exists only after gate_publish pushed the candidate branch; release_drills.py F2-F6 and "
        "tests/pythscribe/test_await_candidate_ci.py drill it",
    # ---- #565 (sweep5): the hand-run evidence generator (main vs head records under plans/sweep5/records/)
    "tests/differential/gen_565_raise_rows.py": "EVIDENCE generator of #565 (site kind x lane x observable rows vs "
        "CPython 3.14.7, run by hand main vs head; records under plans/sweep5/records/); the shipped property's gates "
        "are generated-raises / generated-raises-lanes / err-channel",
    # ---- #621 + #632 (owner-approved H5 lines, 2026-12-02): hand-run generators and the two harnesses
    # ---- main's scripts registered by no row (sweep18b r2, #715: each is a hand-run generator, a driver's child or a
    # hand-run count test; the asyncframe line is plans/asyncframe2/evidence.md's H5 line verbatim)
    "tests/differential/gen_asyncframe1.py": "asyncframe GENERATOR of corpus.d/asyncframe1.json and asyncframe2.json (run by hand with the pinned oracle); the rows are RATCHETED by corpus.d/MANIFEST.json and driven by the differential corpus (run.mjs)",
    "tests/differential/gen_asyncfix1.py": "#725 GENERATOR of corpus.d/asyncfix1.json (run by hand with the pinned "
                                           "oracle); the rows are RATCHETED by corpus.d/MANIFEST.json and driven by "
                                           "the differential corpus (run.mjs)",
    "tests/differential/gen_match702.py": "#702 GENERATOR of corpus.d/match702.json (run by hand with the pinned "
                                          "oracle); the rows are RATCHETED by corpus.d/MANIFEST.json and driven by the "
                                          "differential corpus (run.mjs)",
    "tests/differential/gen_re_pos_rows.py": "EVIDENCE generator of the re.Pattern pos / endpos rows (run by hand, "
                                             "`pyths run` vs CPython 3.14.7, main vs head with --base); not a gate",
    "tests/differential/gen_wasmmsg_rows.py": "#717 EVIDENCE generator (run by hand: rows.jsonl of the WASM "
                                              "caught-raise rows vs CPython 3.14.7); not a gate",
    "tests/differential/generators/class_attr_hostname.py": "GENERATOR of the class-attribute host-member rows (run "
                                                            "by hand with the pinned oracle); not a gate",
    "tests/differential/generators/class_attr_hostname_names.mjs": "node child of generators/class_attr_hostname.py "
                                                                    "(`check_names`: the host member keys as JSON); "
                                                                    "not a gate",
    "tests/dictcore1/counts.test.mjs": "dictcore1 COUNT test (`node --test`, run by hand: plans/dictcore1/evidence.md); "
                                       "in no driver (ci.yml is frozen); not a gate",
    "tests/differential/gen_private_names_621.py": "#621 GENERATOR of corpus.d/private_names_621.json (run by hand with "
                                                   "the pinned oracle); the rows are RATCHETED by corpus.d/MANIFEST.json "
                                                   "and driven by the differential corpus (run.mjs)",
    "tests/differential/private_dotted_import_621.py": "#621 harness: dotted class-private imports through pyths compile + "
                                                       "[npm.imports] vs CPython (run by hand; evidence, its paired control "
                                                       "is the round-1 binary, 32 rows RED)",
    "tests/differential/gen_attr_lookup_621.py": "#621 GENERATOR of corpus.d/attr_lookup_621.json (run by hand with the "
                                                 "pinned oracle); the rows are RATCHETED by corpus.d/MANIFEST.json and "
                                                 "driven by the differential corpus (run.mjs)",
    "tests/differential/gen_attr_exc_621.py": "#621 GENERATOR of corpus.d/attr_exc_621.json (run by hand with the "
                                              "pinned oracle); the rows are RATCHETED by corpus.d/MANIFEST.json and "
                                              "driven by the differential corpus (run.mjs)",
    "tests/differential/gen_attr_hook_621.py": "#621 GENERATOR of corpus.d/attr_hook_621.json (run by hand with the "
                                               "pinned oracle); the rows are RATCHETED by corpus.d/MANIFEST.json and "
                                               "driven by the differential corpus (run.mjs)",
    "tests/differential/gen_hook_capture_621.py": "#621 GENERATOR of corpus.d/hook_capture_621.json (run by hand with "
                                                  "the pinned oracle); the rows are RATCHETED by corpus.d/MANIFEST.json "
                                                  "and driven by the differential corpus (run.mjs)",
    "tests/differential/gen_exc_mro_621.py": "#621 GENERATOR of corpus.d/exc_mro_621.json (run by hand with the pinned "
                                             "oracle); the rows are RATCHETED by corpus.d/MANIFEST.json and driven by "
                                             "the differential corpus (run.mjs)",
    "tests/differential/gen_exc_xcopy_621.py": "#621 GENERATOR of exc_xcopy_621.cases.json (the two-copy harness's "
                                               "CPython expectations; run by hand with the pinned oracle)",
    "tests/differential/exc_xcopy_621.mjs": "#621 two-copy exception-matching harness (run by hand; evidence, its "
                                            "paired controls are the planted mutants of plans/n621i_mutants.py: the "
                                            "round-8 first-base walk turns rows RED)",
    "tests/differential/gen_class_update_621.py": "#621 GENERATOR of corpus.d/class_update_621.json (run by hand with "
                                                  "the pinned oracle); the rows are RATCHETED by corpus.d/MANIFEST.json "
                                                  "and driven by the differential corpus (run.mjs)",
    "tests/differential/gen_class_view_621.py": "#621 GENERATOR of corpus.d/class_view_621.json (run by hand with "
                                                "the pinned oracle); the rows are RATCHETED by corpus.d/MANIFEST.json "
                                                "and driven by the differential corpus (run.mjs)",
    # ---- LINC (owner-approved H5, 2026-11-12): helpers and measurements, never a gate of their own ----------------
    "scripts/linc_sync_runtime.py": "helper of the documented LINC regeneration sequence (copies the generated twins to "
                                    "the vendored runtime); the equality it restores is gated by verify_runtime_mirror and "
                                    "gen_linc.py --check (G1)",
    "scripts/linc_real_inputs.py": "adapter of a real DIFFKIT sweep to the inputs of gen_linc_lean.py --explain (a "
                                   "measurement of the admission check on observations too large to commit); not a gate",
    "tests/linc/silent_cells.py": "report over a sweep results file (the non-equal value cells per entry); not a gate",
    "tests/linc/dict_view_scan.py": "measurement for #543 (where a dict view escapes its expression); not a gate",
    "verification/linc_fixture/scale_tools/make_fixture.py": "the Lean session's scale measurement tool (a throwaway "
                                                             "package built outside the repository); not a gate",
    "verification/linc_fixture/scale_tools/make_synth.py": "the Lean session's scale measurement tool; not a gate",
    "verification/linc_fixture/scale_tools/peak_axiomgate.py": "the Lean session's scale measurement tool; not a gate",
    "verification/linc_fixture/scale_tools/peak_one.py": "the Lean session's scale measurement tool; not a gate",
    "verification/linc_fixture/scale_tools/scale_build.py": "the Lean session's scale measurement tool; not a gate",
    # LINC r7 (PROPOSED, H5): hand-run drills of the dict-table identity and the builtin-subclass kind marker, each
    # with its planted controls in-run; their records are the LINC evidence (never a CI gate of their own)
    "tests/linc/clear_history.py": "LINC hand-run generator + judge of the clear / refill / resize histories vs CPython "
                                   "(records in the evidence); paired mutants dict_alloc_ignores_size, "
                                   "dict_resize_free_first, dict_lookup_stale_arrays turn rows RED",
    "tests/linc/marker_inventory.py": "LINC hand-run inventory of the builtin-subclass kind marker (symbol-keyed only); "
                                      "its --controls plants (string_kind_read, string_kind_define, "
                                      "vendored_copy_only) are RED",
    "tests/linc/marker_inventory.mjs": "the AST half of tests/linc/marker_inventory.py (run by it, never alone)",
    "tests/linc/marker_rows.py": "LINC hand-run generator of user attributes named after every runtime marker x the "
                                 "kind's readers x sum's start kinds vs CPython; paired mutants "
                                 "sum_start_string_key, subrep_writes_string turn rows RED",
    "tests/pythscribe/n645c_marshal_scan.mjs": "node child spawned by tests/pythscribe/test_n645c_scan.py (#645: the marshalling scan of the list-buffer shim; paired controls: test_n645c_scan_planted_violation_is_red[*], test_n645c_scan_round2_head_is_red)",
    "tests/pythscribe/n645c_rows_core.mjs": "node child spawned by tests/pythscribe/test_n645c_rows.py and test_n645c_mutants.py (#645: the generated ownership / caller-read rows; paired controls: test_n645c_rows_control_round2_is_red, test_n645c_rows_control_round3_is_red, test_n645c_mutant_is_red[*])",
    "tests/pythscribe/n645c_concurrency.mjs": "node child spawned by tests/pythscribe/test_n645c_concurrency.py (#645: the concurrent reader / writer workloads on a shared memory; paired control: test_n645c_concurrent_controls)",
    "tests/pythscribe/n645d_twins_core.mjs": "node child spawned by tests/pythscribe/test_n645d_twins.py (#645: own vs foreign buffers of identical measured structure; paired control: test_n645d_twins_control_round3_is_red)",
    "tests/evidence/evrec.py": "EVIDENCE tooling, not a gate: the per-test record plugin, record validator, paired-control "
                               "runner and document-number checker that plans/ evidence scripts import (#641/#644/#647); "
                               "its own paired controls are plans/evtools1/controls/*.json and plans/evtools2/controls/*.json",
    "tests/differential/decimal/gate.mjs": "library module of the registered cpython-differential gate (run.mjs imports it; its paired controls are its in-run mutant replay and the cp1252 pipe fault)",
    "tests/differential/decimal/oracle.py": "the CPython side of tests/differential/decimal/gate.mjs (spawned by it under the pinned oracle; cpython-differential gate)",
    # ---- #625 (owner-approved H5 line, 2026-11-24): the heavy hand-run witness, never run by a gate
    "tests/differential/heap_exhaustion/witness_625.py": "HEAVY evidence runner of #625 (the reported witness: its "
        "CPython oracle builds 6.4 GB of lists), run by hand main vs head; its rows' gate is "
        "tests/pythscribe/test_heap_exhaustion_625.py + gen_heap_625.mjs (heap-exhaustion-625)",
    # ---- #493b B-Mb1a (the element-cell authority): the AUTHORING generator of verification/np_cells.json
    "tools/np_cells/gen-np-data.py": "AUTHORING generator of the frozen NumPy element-cell authority (verification/"
                                     "np_cells.json, numpy 2.5.2); the committed bytes are pinned by sha256 in "
                                     "tests/pythscribe/test_np_cells_authority.py (+ the Rust numrepr_np_controls "
                                     "inline pin / two-sided differential), never regenerated by a gate",
    # ---- #534 C2 (the CORE-MATH oracle and corpus): authoring tools + a library, never a gate of their own
    "tests/pythscribe/crm/cr_ref.py": "library (the mpmath CR reference); its __main__ is a one-row debug print. Its controls "
                                      "are V-C0.2/V-C0.3/NC-C19 in tests/pythscribe/test_crm_corpus_oracle.py",
    "tests/pythscribe/crm/gen_corpus.py": "AUTHORING generator of the frozen corpus; the committed bytes are pinned by "
                                          "test_corpus_files_are_the_pinned_bytes (MANIFEST sha256), never regenerated by a gate",
    "tests/pythscribe/crm/run_corpus_node.mjs": "the node (direct) lane runner of W-C1, run by path by the pip-suite pytest "
                                                "body (test_crm_raw_corpus.py; paired by test_nc39_b_poisoned_blob_through_the_real_splicer_is_red)",
    "tests/pythscribe/crm/gen_divergence.py": "run by path by the pip-suite pytest body (test_crm_corpus_oracle.py::"
                                              "test_p_c5_the_divergence_list_is_exact_on_this_platform, paired by "
                                              "test_nc_c10_deleted_added_row_and_missing_platform_are_red)",
    "tests/pythscribe/operability/bench_a7a_b1_wrapper.py": "a measurement script (A.7a B1 wrapper A/B bench), never "
                                                            "a gate; the gating perf control is the call-count test "
                                                            "test_b1_per_call_python_work_is_counted_and_capped",
    "scripts/coverage-gate.py": "advisory by design (its step in the ci `coverage` job is continue-on-error); dev-only",
    "tests/differential/host_libm.py": "derives which differential rows show a last digit of the C maths library and records "
                                       "what each library prints there (--write); its --check is run by the pip-suite "
                                       "pytest body (test_differential_hosts.py)",
    "scripts/ci_test_tools.sh": "installs what the tests start (wasmtime, binaryen) in ci.yml's test, coverage and "
                                "node-and-e2e jobs: nothing to pass or fail but the install; the tests it serves are the "
                                "cargo-test and wasm-net rows. tests/pythscribe/test_ci_jobs.py holds the jobs to it and "
                                "runs it with each pin removed",
    # ---- A.4 A4-F ------------------------------------------------------------------------------------------------
    "scripts/vendor_flt2dec.py": "AUTHORING tool (vendors Rust core's flt2dec from the pinned toolchain's rust-src into "
                                 "crates/pyths_numtext/src/flt2dec; needs the rust-src component); never a gate. The "
                                 "vendored code is judged by the numtext cargo-test oracle (33,853 CPython rows + the "
                                 "V-A4-10 mutants) and the committed blob by crm-blob-reproducible",
    "tests/pythscribe/test_gate_registry.py": "the registry's OWN pytest control module (collected by the pip-suite gate, "
                                              "never invoked as a gate); named by literal here only because the "
                                              "scrubbed-tree drill plants its dev-only reference into a COPY of it",
    # ---- the evidence tooling's non-gate modules (spec 25-09-26; merged a2088cd3, integrated r8) ----------------
    "tools/evidence/__init__.py": "package marker",
    "tools/evidence/core.py": "the evidence library (constants, git helpers); its `subjects` CLI only LISTS the "
                              "registered corpora for release.sh -- not a verifier",
    "tools/evidence/schema_subset.py": "library: the stdlib JSON-schema subset the validator (evidence-gate row) uses",
    "tools/evidence/scrub.py": "library: the scrub-term authority parsed by the validator (evidence-gate row)",
    "tools/evidence/engine_probe.py": "library: third-party engine lock probing used by validate.py (evidence-gate row)",
    "tools/evidence/v2.py": "library: the v2 evidence authority (spec 19-11-26) the validator, writer and renderer call "
                            "(evidence-gate row)",
    "tools/evidence/closure.py": "library: the v2 evidence-input closure and the evidence-output transaction "
                                 "(evidence-gate row)",
    "tools/evidence/lookup.py": "library: the one recording client for external lookups (evidence-gate row)",
    "tools/evidence/factory.py": "library: the repository factory and control runner the v2 selftest uses "
                                 "(evidence-gate row)",
    "tools/evidence/render.py": "Phase 5b RENDERER (REPORT.md / TRUST.md regions from the records): generates, never "
                                "judges; the rendered bytes are re-checked by the post-5b evidence-gate line",
    "tools/evidence/write.py": "the ONE validating WRITER (Phase 5b emission) + its `--preflight` clean-tree refusal "
                               "(a precondition, like the dirty-tree check); the records it writes are judged by the "
                               "evidence-gate row (validate + the selftest's writer mutants)",
    "tools/evidence/lint.py": "ADVISORY pre-push reviewer aid (`|| true` by design, req 8.2: it never blocks); the "
                              "validator (evidence-gate row) is the guarantee",
    "tools/evidence/guard.py": "a TRANSPARENT wrapper (`-m tools.evidence.guard --tree T -- <cmd>`: RED if assurance/ "
                               "changed, else the command's rc): the resolver follows the guarded command, whose row "
                               "(evidence-gate / pip-suite-pytest) owns the receipt; controls test_c30abc_guard, "
                               "test_c30d_*, test_c30e_pip_gate_pytest_runs_through_the_guard",
    # ---- spine 2.7a M-A ----------------------------------------------------------------------------------------
    "tests/pythscribe/_spine_2_7a_oracle.py": "the py -3.14 ORACLE GENERATOR (writes the committed "
                                              "tests/fixtures/spine_2_7a/list_param_oracle.json): tooling, never a "
                                              "gate -- its freshness is asserted by test_spine_2_7a_oracle.py "
                                              "(pip-suite gate, with the laxer-check control) and its output is "
                                              "gated by crates/pyths_hir/tests/list_params_2_7a.rs (cargo-test gate, "
                                              "faults (g)(h)(k)(l) + declaration-edit controls)",
    # ---- main-side additions since the r7 merge-base (not gates) -------------------------------------------------
    "scripts/gradio_component_build.py": "dev tooling: builds the Gradio component INTO THIS TREE only (refuses a "
                                         "foreign editable install); covered by tests/pythscribe/test_gradio_build_guard.py",
    "scripts/sync_settle_call.py": "sync tool for the ONE settleCall body; its `--check` identity lint is asserted by "
                                   "tests/pythscribe/test_settle_call_m1.py inside the pip-suite gate",
    "tests/differential/loud_529/mutations.py": "one-shot mutation-ledger tool of the #529 fix (evidence, not a gate)",
    "tests/differential/loud_529/run.py": "the #529 3-way differential re-derivation tool: the pinned expectations are "
                                          "asserted by crates/pyths_cli/tests/loud_529.rs (cargo-test gate); no "
                                          "entrypoint runs it (a maintenance tool, like shadow_491/mutations.py)",
    # ---- the generic conformance corpus harness's tooling (main 4c9c2a7f) ------------------------------------------
    "tests/conformance/vendor.py": "the corpus VENDORING tool (copies an upstream checkout at its pin, re-pins the "
                                   "ported files' sha256 into MANIFEST.json): maintenance, never a gate -- the pins it "
                                   "writes are what the harness's INTEGRITY checks enforce (conformance-harness row)",
    "tests/conformance/autotester/pragma_probe.py": "A.11a inventory probe of the shipped `__pragma__` handling (writes "
                                                    "pragma_inventory.json): tooling; the inventory is asserted by "
                                                    "test_conformance_harness.py::test_o_pragma_inventory_and_shim_controls",
    "scripts/verify_embedded_runtime.py": "library verifier with NO shipped entrypoint (fable r2 #11); exercised only "
                                          "by tests/pythscribe/test_runtime_payload.py::test_d4_control_*",
    # invoked by an entrypoint but not a verification gate (R3b discovery):
    "scripts/set_version.py": "release mechanics (writes versions); checked by check_versions + guard_tag_version",
    "tools/compiler_kg/build_kg.py": "KG build step (its output is what the drift gate checks); dev-only",
    "npm/build-platform-packages.mjs": "build step (packs platform npm packages)",
    "tests/e2e/fuzz/generate.mjs": "fixture generator for the Playwright fuzz suite",
    "examples/cloudflare-bench/bench/audit_dict.py": "report-only token audit (crash = failure), not a comparator",
    "examples/cloudflare-bench/bench/audit_aliases.py": "report-only token audit (crash = failure), not a comparator",
    "verification/comparator/headline_claims.py": "data module (the headline-claim list + PINNED_AXIOMS authority), not a gate",
    # opus r4 N4: its main() IS executed in the release gate (TestCopyParity, release.sh Phase 4b) -- as a component
    # of the registered drift-gate selftest, not as a gate of its own
    "tools/compiler_kg/check_sync.py": "KG two-copy parity checker: run INSIDE the registered drift-gate selftest "
                                       "(test_temporal_drift.py::TestCopyParity, release.sh Phase 4b); dev-only",
    # ---- FILE-based discovery (opus r3 B2): every other executable script, each with its reason -----------
    # product / packaging code (shipped behaviour, covered by the pip + differential gates -- not verifiers)
    "pythscribe/build/__main__.py": "product CLI (`python -m pythscribe.build`): the build step release.sh + the pip "
                                    "gate run to (re)build artifacts; its output is byte-checked by the pip gate",
    "pythscribe/_launcher.py": "product console launcher (the installed `pyths` entry shim), not a verifier",
    "npm/pythscribe/bin/pyths.js": "product npm CLI shim (spawns the platform binary), not a verifier",
    "npm/pythscribe/scripts/copy-skills.cjs": "npm prepack step (copies SKILL docs into the package)",
    "npm/payload-check.mjs": "library module imported by npm/publish.mjs (whose --check IS the registered "
                             "npm-publish-check gate) and tests/pythscribe/test_runtime_payload.py",
    # generators / dev tooling (write files; a drift in their output is caught by the gates that read it)
    "scripts/gen_format_spec_grammar.py": "generator of tests/fixtures/format_spec_grammar.json (run by hand; the "
                                          "fixture is consumed by the pip suite)",
    "scripts/gen_ucd_divergence.py": "generator of the per-CPython-minor Unicode divergence lists (A.4-U R-U-G8; run by "
                                      "hand once per minor); its --check runs per minor inside "
                                      "tests/pythscribe/unicode/test_divergence_lists.py (the pip-suite pytest body)",
    "scripts/gen_re_engine_divergence.py": "generator of the per-CPython-minor `re` ENGINE divergence lists (regex spec "
                                            "25-09-26 R0.5 / XU-1; run by hand once per minor under its pinned interpreter); "
                                            "its --check runs per minor inside tests/pythscribe/regex/test_re_divergence.py "
                                            "(the pip-suite pytest body), paired by the C-58 / C-70 comparator controls there",
    "scripts/provision_oracles.py": "PROVISIONING step of pip_suite_gate.sh (A.4-U review r1 B2 + D1): fetches the "
                                    "PINNED Bun/Deno and CPython 3.10-3.13 + 3.14.7 (sha256-verified) into "
                                    "$VENV/jshosts + $VENV/oracles and `--verify` refuses the run (exit 2) unless "
                                    "every pinned oracle is in place at its exact version -- a precondition like the "
                                    "wasm-opt check, not a verdict; its controls are "
                                    "tests/pythscribe/unicode/test_provision_oracles.py (checksum / wrong-version / "
                                    "missing / ambient-first / unpinned-interpreter / gate-wiring mutants)",
    "tests/pythscribe/unicode/js_decoder_sweep.mjs": "node/Bun/Deno child spawned by "
                                                     "tests/pythscribe/unicode/test_js_decoder.py (V-U2's JS leg: the "
                                                     "exhaustive per-cp sweep of the shipped ucd.js decoder; its "
                                                     "data-level mutant controls are asserted there)",
    "tests/pythscribe/regex/_sre_blob_run.mjs": "node child spawned by tests/pythscribe/regex/test_sre_blob.py (V-E6: the pinned blob under node, one process per batch; paired controls C-30, C-31)",
    "tests/pythscribe/unicode/cmp_exhaustive.mjs": "node child spawned by tests/pythscribe/unicode/test_cmp_exhaustive.py "
                                                   "(V-U9's exhaustive pair leg of the shipped pyLt / sorted / key "
                                                   "comparator; its five comparator mutants are asserted RED there)",
    "tests/pythscribe/unicode/exhaustive_str.mjs": "node child spawned by "
                                                   "tests/pythscribe/unicode/test_repr_ascii_exhaustive.py (V-U10's "
                                                   "every-cp repr leg and V-U12's ASCII fast-path leg; the assigned-only "
                                                   "and wrong-entry mutants are asserted RED there)",
    "tests/pythscribe/unicode/poison_host.mjs": "node child spawned by tests/pythscribe/unicode/test_poison_host.py (the "
                                                "poisoned-prototype harness, V-U5; its --selftest is asserted there)",
    "tests/pythscribe/data_engine/flink_job.py": "the PyFlink job script launched by the Flink tests themselves; not a gate",
    "scripts/pip_shard_run.py": "runs ONE piece of scripts/pip_suite_gate.sh (ci.yml's `pip-pieces` legs) and writes its "
        "record; it decides nothing: the pip-suite row's ci.yml command, scripts/pip_shard_check.py, judges the records",
    "scripts/published_test_reads.py": "called by scripts/make-public-snapshot.sh, whose row (public-scrub-safety) "
        "carries its control; its rules' own controls: tests/assurance/test_dev_tree.py",
    "tests/pip_shards": "the checker's own controls (pytest assertion suite), run by a leg of ci.yml's `pip-pieces` "
        "job, which the release requires; not a gate of the product",
    "tests/pythscribe/data_engine/host_outcomes.py": "library of the per-host record of CPython's C-library outcomes "
        "(#827); its write / check __main__ is the hand tool; the check runs in the pip suite through "
        "test_host_outcomes.py; not a gate of its own",
    "tests/pythscribe/data_engine/engine_handler_probe.py": "the executed half of the engine handler gate, a subprocess "
                                                         "launched by tests/pythscribe/data_engine/test_engine_handler_gate.py "
                                                         "(`--sink`, in the pip suite body); not a gate of its own",
    "tests/differential/erange_canon.mjs": "a module of tests/differential/run.mjs (imported, never run): the oracle's "
                                           "strerror(ERANGE) canonicalization (sweep18b A32); its paired control runs "
                                           "inline in run.mjs before any row, so it executes with that gate",
    # ---- the scripts main added after round 2 (sweep18b r3): hand-run generators and witness drivers
    "tests/differential/gen_fstr1_grid.py": "fstr1 GENERATOR of corpus.d/fstr1_grid.json (run by hand with the pinned oracle); the rows are RATCHETED by corpus.d/MANIFEST.json and driven by the differential corpus (run.mjs)",
    "tests/differential/gen_string_prefixes.py": "GENERATOR of crates/pyths_lexer/tests/fixtures/string_prefixes.json (run by hand with the pinned oracle); the table is executed by crates/pyths_lexer/tests/string_prefix_scan.rs in cargo test",
    "tests/differential/gen_matchargs1.py": "matchargs1 GENERATOR of corpus.d/matchargs1.json (run by hand with the pinned oracle); the rows are RATCHETED by corpus.d/MANIFEST.json and driven by the differential corpus (run.mjs)",
    "tests/differential/gen_matchargs1_r2.py": "matchargs1 r2 GENERATOR of corpus.d/matchargs1_r2.json (run by hand with the pinned oracle); the rows are RATCHETED by corpus.d/MANIFEST.json and driven by the differential corpus (run.mjs)",
    "tests/differential/gen_matchargs1_r3.py": "matchargs1 r3 EVIDENCE generator (run by hand, main vs head vs CPython 3.14.7); not a gate",
    "tests/differential/gen_re_astral_rows.py": "#734 EVIDENCE generator (run by hand, base vs head vs CPython 3.14.7); not a gate",
    "tests/differential/gen_re_astral_r2_rows.py": "#734 r2 EVIDENCE generator (run by hand, base vs head vs CPython 3.14.7); not a gate",
    "tests/differential/gen_re_astral_r3_rows.py": "#734 r3 EVIDENCE generator (run by hand, base vs head vs CPython 3.14.7); not a gate",
    "tests/differential/jsglobals/compile_identity.py": "#730 EVIDENCE tool (run by hand: lists the programs whose emitted JS differs between two binaries); not a gate",
    "tests/differential/jsglobals/derive_names.cjs": "node child of jsglobals/gen_rows.py (the name axis, derived from a bundle); not a gate",
    "tests/differential/jsglobals/gen_rows.py": "#730 EVIDENCE generator (run by hand vs CPython 3.14.7); not a gate",
    "tests/differential/jsglobals/gen_rows_735.py": "#735 EVIDENCE generator (run by hand vs CPython 3.14.7); not a gate",
    "tests/differential/jsglobals/gen_rows_r2.py": "#730 r2 EVIDENCE generator (run by hand vs CPython 3.14.7); not a gate",
    "tests/differential/jsglobals/gen_rows_r3.py": "#730 r3 EVIDENCE generator (run by hand vs CPython 3.14.7); not a gate",
    "tests/differential/jsglobals/gen_rows_r4.py": "#730 r4 EVIDENCE generator (run by hand vs CPython 3.14.7); not a gate",
    "tests/differential/jsglobals/gen_sweep_r5.py": "#730 r5 EVIDENCE generator (run by hand vs CPython 3.14.7); not a gate",
    "tests/differential/jsglobals/r2_named/run_named.sh": "#730 r2 named programs through every host (run by hand, `equal` vs CPython 3.14.7); not a gate",
    "tests/differential/jsglobals/r3_named/run_named.sh": "#730 r3 named programs through every host (run by hand, `equal` vs CPython 3.14.7); not a gate",
    "tests/differential/jsglobals/r4_named/run_named.sh": "#730 r4 named programs through every host (run by hand, `equal` vs CPython 3.14.7); not a gate",
    "tests/differential/jsglobals/r5_named/run_named.sh": "#730 r5 named programs through every host (run by hand, `equal` vs CPython 3.14.7); not a gate",
    "plans/reastral1/issue/run.sh": "#734 witness programs (run by hand, head vs base); the registry's own inject fixture writes a scratch file of the same name, which the literal scan resolves here",
    "tests/differential/erange_canon.test.mjs": "unit form of the erange_canon.mjs control (sweep18b A32); the same "
                                                "control runs inline in tests/differential/run.mjs on every gate run",
    # ---- strict mode (#791), added to main after sweep18b's proposal was written: tests of the pip suite body
    # (tests/pythscribe/checks/strict/), each with a hand-run __main__ that prints its counts
    "tests/pythscribe/checks/strict/strict_empty.py": "library of test_strict_empty.py (the no-row inputs and their one-row "
        "twins); its __main__ writes both records so that two builds can be compared by hand; not a gate",
    "tests/pythscribe/checks/strict/test_strict_empty.py": "pip suite body test (#791: a no-row input is decided as its "
        "one-row twin); its __main__ prints the counts of a hand run; not a gate of its own",
    "tests/pythscribe/checks/strict/test_strict_ends.py": "pip suite body test (#791: how a call that raised is recorded, "
        "exception kind x place); its __main__ prints the counts of a hand run; not a gate of its own",
    "tests/pythscribe/checks/strict/test_strict_one_place.py": "pip suite body test (#791: the Python body runs through "
        "decorators.run_body only); its __main__ prints the counts of a hand run; not a gate of its own",
    "tests/pythscribe/checks/strict/test_strict_property.py": "pip suite body test (#791: the property test of strict mode "
        "and run records, --cases / --seed by hand); its __main__ prints the counts; not a gate of its own",
    "tests/differential/wasm_net/baseline_compare.py": "re-pin TOOL (run by hand when baseline.json is regenerated): "
                                                       "proves a regenerated wasm_net baseline never loosened vs a "
                                                       "parent; its output is committed as evidence; the ratchet "
                                                       "itself is the gate (wasm_net.py)",
    "tests/differential/wasm_net/g3_classes.py": "G3 M0 class authority IMPORTED by the wasm-net gate (its gates -- "
                                                 "ATTRIBUTION / SEVERITY drill / V8 -- run inside wasm_net.py's "
                                                 "ratchet; paired controls in test_g3_m0_controls.py); its __main__ "
                                                 "only regenerates G3_SILENT.md from a --report (a by-hand tool)",
    "tests/differential/json_decode_error_spots.py": "json.JSONDecodeError by-hand SPOT + PBT (pyths run / pkg lanes vs "
                                                     "the pinned oracle, raw-rethrow and \\uXXXX-bound --mutant "
                                                     "controls; review r1 SF2 class-pattern SPOT on a two-runtime-copy "
                                                     "lane with the instanceof-lowering mutant, SF3/SF4 argument-rule "
                                                     "SPOT with its two mutants) and GENERATOR (--emit) of "
                                                     "corpus.d/json_decode_error_spots.json; the rows are driven by "
                                                     "the differential corpus (run.mjs, row count pinned in "
                                                     "MANIFEST.json)",
    "tests/differential/isqrt_576_control.mjs": "#576 by-hand paired NEGATIVE CONTROL for corpus.d/isqrt_576.json "
                                                "(scratch-copy runtime with a wrong isqrt must diverge); the rows "
                                                "themselves are gated by the differential corpus (run.mjs)",
    # J2a (owner H5 sign-off 2026-11-05: the control-script registry line; lines from the Fable r5 review)
    "tests/differential/j2a_551_595_control.mjs": "#551/#595/#530 (J2a) paired NEGATIVE CONTROL for "
                                                  "corpus.d/j2a_551_595.json, j2a_530.json, j2a_r3.json, j2a_r4.json, "
                                                  "j2a_r5.json: every row compiled once by the shipped compiler, run on "
                                                  "the real runtime and on one scratch copy per MUTANTS entry (each "
                                                  "`mustCatch` row must diverge) on the package AND the inline `pyths "
                                                  "run` path; the rows themselves are gated by the differential corpus "
                                                  "(run.mjs, counts + xfails pinned in MANIFEST.json)",
    "tests/differential/gen_j2a_spots.py": "#551/#595/#530 GENERATOR of corpus.d/j2a_551_595.json + j2a_530.json (run "
                                           "by hand with the pinned oracle); the rows are driven by the differential "
                                           "corpus and discriminated by j2a_551_595_control.mjs",
    "tests/differential/gen_j2a_r3_spots.py": "J2a r3 GENERATOR of corpus.d/j2a_r3.json (run by hand with the pinned "
                                              "oracle); driven by run.mjs, discriminated by j2a_551_595_control.mjs",
    "tests/differential/gen_j2a_r4_spots.py": "J2a r4 GENERATOR of corpus.d/j2a_r4.json (run by hand with the pinned "
                                              "oracle; refuses a stale attribute table); driven by run.mjs, "
                                              "discriminated by j2a_551_595_control.mjs",
    "tests/differential/gen_j2a_r5_spots.py": "J2a r5 GENERATOR of corpus.d/j2a_r5.json (run by hand with the pinned "
                                              "oracle; refuses a stale attribute table); driven by run.mjs, "
                                              "discriminated by j2a_551_595_control.mjs",
    "scripts/gen_type_attr_table.py": "J2a r4 GENERATOR of runtime.js's builtin attribute table from CPython 3.14.7 "
                                      "introspection (run by hand; gen_j2a_r4/r5_spots.py refuse a stale table)",
    # J1 (owner H5 sign-off 2026-11-06; lines from PLAN_J1_r4.md, verified by the Fable r4 review)
    "tests/differential/gen_j1_spots.py": "J1 GENERATOR of corpus.d/j1_def_defaults.json + j1_cls_receiver.json (run "
                                          "by hand with the pinned oracle py -3.14); the rows are driven by run.mjs "
                                          "(the corpus.d MANIFEST ratchet); j1_tests.rs exercises selected hard-coded "
                                          "SPOTs, not the generated corpus",
    "tests/differential/gen_j1_sweep.py": "J1 edge-sweep GENERATOR of corpus.d/j1_class_body_sweep.json (with "
                                          "gen_j1_cross.py; run by hand with the pinned oracle py -3.14); the rows are "
                                          "driven by run.mjs (the corpus.d MANIFEST ratchet); its --inline / --compare / "
                                          "--fault modes are evidence tools",
    "tests/differential/j1_bench/run_bench.py": "J1 perf evidence tool (paired main vs head node timing with an A/A "
                                                "band; evidence, not a gate)",
    "tests/differential/gen_posarg_spots.py": "#490 B1 GENERATOR of corpus.d/posarg_spots.json (run by hand with the "
                                              "pinned oracle); the rows are driven by the differential corpus and their "
                                              "coverage asserted by runtime/src/stdlib/kw_declarations.test.mjs",
    "tests/differential/gen_kw_decl_spots.py": "#490 N1/N2 GENERATOR of corpus.d/kw_decl_spots.json (run by hand with "
                                               "the pinned oracle); the rows are driven by the differential corpus and "
                                               "their tag set asserted by runtime/src/stdlib/kw_declarations.test.mjs",
    "tests/differential/gen_branded_spots.py": "#490s GENERATOR of corpus.d/branded_spots.json (run by hand with the "
                                               "pinned oracle); the rows are driven by the differential corpus and the "
                                               "branded-controls gate",
    "tests/differential/gen_method_twin_matrix.py": "#490s GENERATOR of corpus.d/method_twin_matrix.json + "
                                                    "method_twin_catalog.json (run by hand with the pinned oracle); the "
                                                    "rows are driven by the differential corpus",
    "tests/differential/gen_silent490_spots.py": "#490s GENERATOR of corpus.d/silent490_spots.json (run by hand with "
                                                 "the pinned oracle); the rows are driven by the differential corpus",
    "tests/differential/gen_strfind_spots.py": "fix/js-strfind-empty-needle GENERATOR of corpus.d/strfind_spots.json "
                                               "(run by hand with the pinned oracle); the rows are RATCHETED by "
                                               "corpus.d/MANIFEST.json and driven by the differential corpus (run.mjs)",
    "tests/differential/gen_assign_order_584.py": "#584 GENERATOR of corpus.d/assign_order_584.json (run by hand with "
                                                  "the pinned oracle); the rows are driven by the differential corpus "
                                                  "(row count + known-RED skips pinned in MANIFEST.json) and the "
                                                  "js_assign_target_before_rhs controls in assign_order_584_tests.rs",
    "tests/differential/gen_a11_runtime_spots.py": "A.11 batch 2 GENERATOR of corpus.d/a11_runtime_spots.json (run by hand with "
    "the pinned oracle; the corpus it writes is RATCHETED by corpus.d/MANIFEST.json and runs in run.mjs)",
    "scripts/subclass_census.py": "609c D2 kind-test CENSUS tool (scan / update / check / selftest); the GATE is "
    "tests/pythscribe/test_609c_census.py (pip suite), which runs `check --mode hard` and the two "
    "paired controls of `selftest` (an unclassified typeof and a new mark spelling must go RED)",
    "scripts/subclass_baseline.py": "609c M0 BASELINE tool (V8 (i) emit byte-identity + V8 (iv) runtime output vs the "
    "main baseline committed in tests/subclass_census/); a merge-time measurement run by hand with the main "
    "binary, its output recorded in the 609c RESULTS; the I6 rule itself is gated by "
    "tests/pythscribe/test_609c_census.py's registration-line checks",
    "scripts/subclass_v1_report.py": "609c REPORT tool (per-family outcome counts of the generated V1 / V9 / SPOT "
    "programs); the gate is tests/pythscribe/test_609c_differential.py",
    # ---- bigint completion (spec 15-10-26-lib-bigint-completion): by-hand milestone-EXIT evidence tools ----------
    # (their outputs are committed under the spec's evidence/; the durable rows are corpus.d/bigint_completion.json,
    # RATCHETED by MANIFEST.json and run by run.mjs -- the cpython-differential row)
    "tests/differential/bigint/run_spots.py": "B-S1..B-S15 SPOT runner through `pyths run` / js+wasm / pip (milestone "
                                              "EXIT evidence, two-sided PINNED_RED ratchet + --mutant flip control); the "
                                              "durable rows are corpus.d/bigint_completion.json (run.mjs)",
    "tests/differential/bigint/pbt_truediv.py": "V-B3 PBT (band pairs x lanes, --mutant controls): milestone EXIT "
                                                "evidence; the durable rows are corpus.d/bigint_completion.json (run.mjs)",
    "tests/differential/bigint/pbt_json.py": "V-B4 PBT (generated JSON documents x limit settings, --mutant "
                                             "controls): milestone EXIT evidence; the durable rows are "
                                             "corpus.d/bigint_completion.json (run.mjs)",
    "tests/differential/bigint/json_linear_control.py": "by-hand paired NEGATIVE CONTROL of the json.loads linear-time "
                                                        "bound in runtime/src/bigint_completion.test.mjs (a runtime "
                                                        "copy with the pre-fix regex scan must exceed the bound)",
    "verification/c2_digit_limit_binding.py": "SHIPPING BINDING of the C2TypeRepr digit-limit revision (spec bigint H1/R9): "
                                              "Lean #guard outcomes vs CPython vs real pyths (run + pkg), with the "
                                              "--mutant unrevised control; by-hand milestone evidence (the Lean #guards "
                                              "run in the lean-gate `lake build`, the rows in corpus.d/bigint_completion.json)",
    "tests/differential/bigint/pbt_digits.py": "V-B5 sink x {4300, 4301}-digit differential (per-sink --mutant "
                                               "controls): milestone EXIT evidence; the durable rows are "
                                               "corpus.d/bigint_completion.json (run.mjs) and the census is the "
                                               "cargo test bigint_conversion_census",
    "tests/differential/bigint/pbt_literals.py": "V-B1 wide-literal PBT (run / pkg / fmt / expand legs; f64 / i128wrap "
                                                 "test-fault and printer controls): milestone EXIT evidence; the "
                                                 "durable rows are corpus.d/bigint_completion.json + the lexer / "
                                                 "printer cargo tests",
    "tests/differential/bigint/pbt_log.py": "V-B6 int-argument logarithm PBT (--mutant via_float control): milestone "
                                            "EXIT evidence; the durable rows are corpus.d/bigint_completion.json",
    "tests/differential/pow_specials_pbt.py": "#pypow-specials float power PBT on the js + pkg lanes (--mutant prelude "
                                              "/ jsonly / mathjs controls, each RED): fix EVIDENCE; the durable rows "
                                              "are corpus.d/pypow_specials.json (run.mjs) + the pyPow parity battery",
    "tests/differential/bigint/claim_wording_gate.py": "V-B9 #512 claim-wording gate (repo texts + optional plan dir; "
                                                       "--mutant reinsert control): run at the M6 landing; the "
                                                       "behavioural half is tests/pythscribe/test_bigint_truediv_ovf.py",
    "tests/differential/bigint/conversion_census.py": "V-B11 census REPORT tool (lists + counts the decimal-conversion "
                                                      "sites); the HARD census is a cargo test (pyths_codegen_js)",
    "tests/differential/bigint/ratchet_summary.py": "merge-gate corpus COMPARISON tool (summarises harness --json, "
                                                    "reports moved / lost programs); the ratchet itself is "
                                                    "tests/conformance/harness.py (conformance-harness row)",
    "tests/differential/bigint/json_patch_differential.py": "review r1 B1 json.loads patch-path differential vs CPython "
                                                            "(generated documents; walkonly/scanonly arm checks, "
                                                            "nodup/nocand --mutant controls): by-hand fix evidence; "
                                                            "the durable rows are SPOT B-S18 and pbt_json.py",
    "tests/differential/bigint/bench/gen_bench.py": "GENERATOR of the V-B10 microbench.ps (run by hand)",
    "tests/differential/bigint/bench/json_docs.py": "GENERATOR of the review r1 B1 documents (shared by gen_bench.py's "
                                                    "json_loads_* cells and json_docs_bench.mjs; run by hand)",
    "tests/differential/bigint/bench/json_docs_bench.mjs": "review r1 B1 runtime-level perf MEASUREMENT (main vs cand "
                                                           "json.js on the json_docs.py documents; the pre-fix runtime "
                                                           "is its RED control): a merge-time measurement, not a "
                                                           "release gate",
    "tests/differential/bigint/bench/run_bench.py": "V-B10 perf MEASUREMENT (interleaved A/B + A/A band, a copy of "
                                                    "benchmarks/branded_repr/run_bench.py): a merge-time measurement, "
                                                    "not a release gate",
    "tests/differential/unicode/bench/run_bench.py": "A.4-U MU1 perf MEASUREMENT (the user's 1.2x per-refactor gate on "
                                                     "all-ASCII string ops; interleaved A/B + A/A band, a copy of the "
                                                     "V-B10 driver): a merge-time measurement, not a release gate",
    "tests/differential/gen_609a_spots.py": "609a GENERATOR of corpus.d/a609a_spots.json (run by hand with the pinned "
    "oracle; the corpus it writes is RATCHETED by corpus.d/MANIFEST.json and runs in run.mjs; the paired mutant "
    "controls of the three lifted classes live in tests/pythscribe/test_609a_differential.py)",
    "tests/differential/gen_609b_spots.py": "609b GENERATOR of corpus.d/a609b_spots.json (run by hand with the pinned "
    "oracle; the corpus it writes is RATCHETED by corpus.d/MANIFEST.json and runs in run.mjs; the paired mutant "
    "controls of the coroutine authorities live in tests/pythscribe/test_609b_coroutine.py)",
    "benchmarks/branded_repr/run_bench.py": "V5 perf MEASUREMENT (branded_controls.mjs runs it only under `--perf`, "
                                            "which branded_gate.sh never passes); the perf A/B is a merge-time "
                                            "measurement, not a release gate",
    "scripts/coverage-collect.py": "coverage collection feeding the advisory coverage job (see coverage-gate.py); dev-only",
    "scripts/setup-hooks.sh": "developer convenience: installs the local pre-push hook (not a release gate)",
    "tools/compiler_kg/temporal_kg.py": "library module of the drift gate (imported by drift_check.py)",
    "tools/compiler_kg/retrieve.py": "KG retrieval CLI for agents (read-only query tool), not a gate",
    "tools/compiler_kg/report.py": "KG report generator (GRAPH_REPORT.md), not a gate",
    "tools/compiler_kg/graph_review.py": "KG review-assist tool (advisory output), not a gate",
    "tools/compiler_kg/induce_skills.py": "skill-induction research tool over traces, not a gate",
    "tools/compiler_kg/eval.py": "KG retrieval evaluation (research metric), not a gate",
    "tools/compiler_kg/test_temporal_drift.py": "the drift gate's paired test suite -- run by release.sh Phase 4b "
                                                "(registered as the drift-gate `selftest` control)",
    "tools/compiler_kg/test_build_kg_determinism.py": "pytest suite of build_kg.py (KG tooling), not a release gate",
    "tools/compiler_kg/test_declares_mirror_edge.py": "pytest suite of build_kg.py mirror-edge extraction (KG tooling)",
    "tools/compiler_kg/test_graph_review.py": "pytest suite of graph_review.py (KG tooling)",
    "tools/compiler_kg/test_non_code_exclusion.py": "pytest suite of build_kg.py's specs/review/non-claim-md exclusion (KG tooling)",
    # pytest modules a workflow invokes by path (assertion suites; the pip-suite gate collects them too)
    "tests/pythscribe/test_wheel_m7.py": "pytest assertion suite (ci.yml re-runs it by path in the scaffolder job; "
                                         "also collected by the pip-suite gate)",
    "tests/pythscribe/test_wheel_m7_doctor.py": "pytest assertion suite (as test_wheel_m7.py)",
    # opus r5 S-2 (literal-scan terminals): pytest modules the PYTHON drivers run by path via `python -m pytest`
    "tests/pythscribe/test_artifact_committed.py": "pytest assertion suite run by path by the registered pretag gate "
                                                   "(L1 layout); also collected by the pip-suite gate",
    "tests/pythscribe/test_array_shim_layout.py": "pytest assertion suite run by path by the registered pretag gate "
                                                  "(L1 component bundle); also collected by the pip-suite gate",
    "tests/pythscribe/test_all_features_smoke.py": "pytest assertion suite run by path by the registered pretag (L5) "
                                                   "and testpypi-validate gates; also collected by the pip-suite gate",
    # helper modules / fixtures of registered gates (imported or spawned by the gate, never run standalone)
    "tests/differential/harness.mjs": "library module of the registered fuzz_gen / gen_identifier_cases gates",
    # DIFFKIT (PROPOSED, H5): run.mjs IMPORTS it (the cpython-differential gate); the diffkit compile lane runs its CLI
    "tests/differential/rewire.mjs": "library module of the registered cpython-differential gate (run.mjs imports it) and of diffkit-controls (the compile lane runs it)",
    "tests/differential/oracle_python.mjs": "the ONE oracle-resolver module imported by run.mjs / livermore / "
                                            "identifier / i64 harnesses",
    "tests/differential/wasm_net/cpython_arm.py": "library of the registered wasm-net / pbt-cluster-a gates",
    # ---- #493a M0 (numeric-repr freeze) helpers: children/data/evidence tooling, never a gate by themselves ------
    "tests/differential/wasm_net/pip_arm.py": "child process spawned by the registered wasm-net gate (its pip arm); "
                                              "its `__main__` guard is the spawn entry, never run standalone",
    "tests/differential/wasm_net/wasm_sha_list.py": "#493a byte-identity EVIDENCE generator (prints a sha list the "
                                                    "milestone record commits and diffs by hand); dev-only, not a gate",
    "tests/pythscribe/test_m4_numba_admission.py": "pytest module collected by the registered pip-suite-pytest gate; "
                                                   "wasm_net.py only READS its admission-shape blocks as corpus data",
    "tests/differential/wasm_net/run_module.mjs": "node child spawned by the wasm-net gate (per-module runner)",
    "tests/differential/wasm_net/domain_gen.py": "G2 generator library imported by the registered wasm-net / prod-exec gates "
                                                 "(derives the obligation family from `pyths op-table`)",
    "tools/prod_exec/controls.py": "the PAIRED CONTROLS of the registered prod-exec gate (P1/P4 mutants + V7 twin; each "
                                   "rebuilds the instrumented emitter -- run per emitter change, cited in the gate row)",
    "tools/prod_exec/migrate_keys.py": "one-shot OFFLINE maintenance CLI (re-keys a legacy prod_exec baseline to the "
                                       "stable keys from a --report); never a gate; its migrate() is pinned with paired "
                                       "controls by tests/pythscribe/test_prod_exec_stable_keys.py (registered on prod-exec)",
    "tools/prod_exec/replay.py": "OFFLINE dev aid (re-runs the prod_exec evidence stage over an existing read-only "
                                 "scratch dir: the stable-keys P1/P2 evidence); never a gate; it calls only "
                                 "prod_exec.analyse / channel_b, which the prod-exec gate and its controls cover",
    "tools/prod_exec/rekey_baseline.py": "one-shot OFFLINE maintenance CLI (converts a raw-keyed prod_exec baseline to the "
                                         "canonical v0 keys); never a gate; its key function is pinned by "
                                         "tests/pythscribe/test_prod_exec_region_keys.py (registered on prod-exec)",
    "tests/differential/wasm_net/evidence/strip_targeted_534.sh": "EVIDENCE reproduction script for the committed "
                                                                  "534_strip_targeted.txt (#534 strip-equality); not a gate; "
                                                                  "the property is gated by prod_exec_strip.rs (prod-exec controls)",
    "tests/differential/wasm_net/run_wasm_direct.mjs": "node child spawned by the wasm-net / pbt gates",
    "tests/differential/wasm_net/watchdog.mjs": "timeout helper imported by the wasm_net node children",
    "tests/differential/wasm_net/array_net.py": "array differential driven by tests/pythscribe/"
                                                "test_array_net_anti_vacuity.py inside the pip-suite gate",
    "tests/differential/wasm_net/pbt_array.py": "UNWIRED array PBT (review drill for M2a4b; no entrypoint runs it) "
                                                "-- wiring = r3 follow-up (review/PLAN_498_482.md)",
    "tests/differential/match_501_502/run.py": "driven by crates/pyths_codegen_js/tests/behavioral_differential.rs "
                                               "(cargo test gate) + the pip suite",
    "tests/differential/shadow_491/shadow_491.py": "driven by the #491 cargo tests (behavioral_differential.rs, "
                                                   "twin_consistency_491.rs)",
    "tests/differential/shadow_491/mutations.py": "one-shot mutation-ledger tool of the #491 fix (evidence, not a gate)",
    "tests/differential/jsrt/jsrt_spots.py": "#jsrt SPOT harness, driven by tests/pythscribe/test_jsrt_spots.py (the "
                                             "jsrt-reserved-namespace row riding the pip-suite pytest body; release + "
                                             "test-faults binaries)",
    "tests/differential/jsrt/gen_jsrt_spots.py": "#jsrt GENERATOR of tests/differential/jsrt/cases.json (run by hand with "
                                                 "the pinned oracle py -3.14); the cases are driven by jsrt_spots.py (pip "
                                                 "suite) and reserved_controls.rs (cargo test)",
    "tests/differential/jsrt/byte_identity.py": "one-shot byte-identity evidence tool of the #jsrt fix (the differential "
                                                "corpus compiled under a base and the fixed pyths; evidence, not a gate)",
    "tests/differential/jstmp/jstmp_spots.py": "#jstmp SPOT harness, driven by tests/pythscribe/test_jstmp_spots.py (the "
                                               "jstmp-temp-namespace row riding the pip-suite pytest body; release + "
                                               "test-faults binaries)",
    "tests/differential/jstmp/gen_jstmp_spots.py": "#jstmp GENERATOR of tests/differential/jstmp/cases.json (run by hand "
                                                   "with the pinned oracle py -3.14); the cases are driven by "
                                                   "jstmp_spots.py (pip suite) and js_temp_controls.rs (cargo test)",
    "tests/differential/react_render_pkg/class_component_test.mjs": "a `node --test` assertion suite (ci.yml)",
    "tests/differential/react_render_pkg/class_component_demo.mjs": "fixture imported by class_component_test.mjs",
    "tests/differential/auto_route_test.mjs": "a `node --test` assertion suite (ci.yml)",
    "tests/differential/cross_engine.mjs": "UNWIRED cross-engine investigation script (no entrypoint runs it) -- "
                                           "wiring = r3 follow-up (review/PLAN_498_482.md)",
    "tests/differential/i64_boundary/run.mjs": "UNWIRED i64-boundary differential (no entrypoint runs it) -- "
                                               "wiring = r3 follow-up (review/PLAN_498_482.md)",
    "tests/jsinterop/behavioral/run.mjs": "UNWIRED jsinterop behavioural runner (no entrypoint runs it) -- "
                                          "wiring = r3 follow-up (review/PLAN_498_482.md)",
    "tests/e2e/scripts/build-fixtures.mjs": "Playwright fixture build step (tests/e2e/package.json)",
    "tests/e2e/scripts/serve.mjs": "Playwright static server (playwright.config.ts webServer)",
    "tests/fixtures/smoke_js_quirks.mjs": "test fixture (JS quirk sample input), not an entrypoint",
    "tests/pythscribe/_array_node_runner.mjs": "node child spawned by the array pip-suite tests",
    "tests/pythscribe/_array_shim_runner.mjs": "node child spawned by tests/pythscribe/test_array_isomorphic.py",
    "tests/pythscribe/_v4_node_runner.mjs": "node child spawned by tests/pythscribe/test_493b_v4_nep50_pbt.py (the glue "
                                            "lane of the #493b V4 NEP 50 PBT; its paired control is that test's "
                                            "test_v4_false_oracle_is_red)",
    # ---- found by the TRANSITIVE resolver (opus r4 B-1): terminals reached through an indirection ---------------
    "packages/create-pyths-app/scripts/copy-skills.cjs": "npm prepack step (copies SKILL docs), reached via `npm pack` "
                                                         "in ci.yml web-parity",
    "crates/pyths_runtime/js/format_diff_test.mjs": _NT.replace("unit-assertion suite", "format-spec differential"),
    "runtime/src/stdlib/decimal.test.mjs": _NT,
    "runtime/src/stdlib/fractions.test.mjs": _NT,
    "runtime/src/numeric_boundary.test.mjs": _NT,
    "runtime/src/operand_type.test.mjs": _NT,
    "runtime/src/str_r3_fidelity.test.mjs": _NT,
    **{f"packages/{pkg}/{t}": _NT for pkg, ts in (
        ("vite-plugin-pyths", ("test-safe-api.mjs", "test-safe-parity.mjs", "test-e2e-outputs.mjs", "test-refresh-shim.js")),
        ("next-plugin-pyths", ("test-safe-api.mjs", "test-safe-parity.mjs", "test-e2e-outputs.mjs",
                               "test-rewrite-imports.mjs"))) for t in ts},
    # tool invocations (`run:<cwd>:<tool> <sub>`) the drivers run that are not verification gates of their own
    "run:.:cargo fmt": "rustfmt `--check` lint (release.sh Phase 3/6, pre-push, ci lint): the tool fails on any "
                       "diff by itself; a formatting check, not a semantics verifier",
    "run:.:cargo clippy": "clippy `-D warnings` lint (release.sh Phase 3/6, pre-push, ci lint): the tool fails on any "
                          "warning by itself; not a semantics verifier",
    "run:.:cargo bench": "benchmark run (ci bench job, not on pull requests): measures, has no pass/fail property",
    "run:.:cargo llvm-cov": "coverage measurement (ci coverage job, not on pull requests; the change-impact gate over it is "
                            "the advisory coverage-gate.py)",
    "run:.:cargo test": "the `cargo test -p pyths_expand` build-path check of ci.yml's kani job, and "
                        "pip_suite_gate.sh's `cargo test ... --features test-faults --test settle_call_m1` (spine M1: "
                        "the in-crate half of the settleCall mutation CONTROLS, set -e fail-closed) -- subsets of the "
                        "registered cargo-test row; release.sh's `cargo test` lines are held by that row's `owns` rule",
    "run:.:pipx run cibuildwheel": "the wheel BUILD (release.yml wheel job); its CIBW_TEST_COMMAND / "
                                   "CIBW_REPAIR_WHEEL_COMMAND_* hooks run the registered wheel-m1-spots / readme-spots "
                                   "/ wheel-server-spot / wheel-passthrough gates, which the resolver follows itself",
    "run:examples/clones:lhci autorun": "Lighthouse report (ci lighthouse job, not on pull requests): every assertion in "
                                        "examples/clones/lighthouserc.json is `warn` -- advisory by configuration",
    "run:examples/clones:playwright test": "CI-only behavioural E2E suite (ci clones job, 7 clone specs; pinned "
                                           "expectations, no planted control -- #518)",
    "run:examples/clones:vitest run": "CI-only tri-track DOM parity suite (`npm test` in examples/clones; React as the "
                                      "oracle; no planted control -- #518)",
    "run:verification:lake --version": "fetches the pinned Lean toolchain for ci.yml's `pip-pieces` legs (elan does it on "
        "the first call); decides nothing: tests/assurance/test_lean_lex.py uses the toolchain and is RED without it",
    "run:tests/e2e:playwright test": "CI-only Playwright parity suite (ci node-and-e2e; no planted control -- #518)",
    "run:verification:lake build": "the Lean kernel check of every proof: run by the registered lean-gate "
                                   "(scripts/lean_gate.sh; R5 binds ci.yml's copy); the whole-tree-axiom-pin row's "
                                   "selftest is its paired control",
    "run:ext:lake build": "builds the THIRD-PARTY lean4export tool in $RUNNER_TEMP (ci comparator job), not repo code",
}


# Python modules that are TRANSPARENT wrappers (`python -m <mod> <opts> -- <cmd...>`): the resolver records the
# wrapper's own file as a terminal AND follows the wrapped command, exactly as it follows `timeout` / `gate <id>` --
# so a gate run through the wrapper (the pip suite's pytest body, the evidence validate/selftest) stays visible.
PY_WRAPPER_MODULES: dict[str, str] = {
    "tools.evidence.guard": "spec 25-09-26 req 8 (R2-S4): hashes assurance/ around the guarded command; RED if it "
                            "changed, else the command's own rc",
}

# Interpreter ARRAYS a sub-driver takes as its TRAILING arguments (`PY=("$@")` after `shift N`; the callers pass the
# pinned oracle `$ORACLE` UNQUOTED -- two words, `py -3.14`): (file, array name) -> reason. Resolved as `python` (the
# binary is known by its name, as `$VENV/bin/python` is). An entry whose assignment is gone is STALE (RED).
ARGV_INTERPRETERS: dict[tuple[str, str], str] = {
    ("scripts/evidence_gate.sh", "PY"): "evidence_gate.sh <profile> <tree> <python...>: the interpreter is the "
                                        "trailing argv (release.sh / pip_suite_gate.sh pass $ORACLE, pre-push `py -3.14`)",
    ("scripts/mirror_gate.sh", "PY"): "mirror_gate.sh <pre|post> <mirror> <dev> <python...> (release.sh passes $ORACLE)",
    ("scripts/ruleset_check.sh", "PY"): "ruleset_check.sh -- <python...> (release.sh passes $ORACLE)",
}

# Unresolvable invocations accepted BY NAME: (the file whose text holds the command, a substring of the command)
# -> reason. Matched against the resolver's UNRESOLVED list; an entry that matches nothing is RED (stale).
UNRESOLVED_OK: dict[tuple[str, str], str] = {
    ("scripts/gate_lib.sh", "$@"):
        "the receipt library's `gate` / `gate_publish` wrappers EXECUTE their argv (opus r7 B-2): every call site is "
        "resolved by the resolver with the `gate <id>` wrapper stripped, so the wrapped command is the terminal",
    ("scripts/make-public-snapshot.sh", "$from/scripts/published_test_reads.py"):
        "the copy of scripts/published_test_reads.py taken from the commit being published (never the working tree's); a "
        "commit without it stops the snapshot (test_scrub_safety_a_published_test_that_needs_a_removed_file_stops_the_"
        "snapshot)",
    ("scripts/pip_suite_gate.sh", "eval extra_args="):
        "PARTIAL-mode only: evaluates PIP_GATE_PYTEST_ARGS, which is unset in a FULL run, refused by release.sh "
        "Phase 0, and labels the run PARTIAL (test_pip_gate_full_mode_closes_the_narrowing_channels)",
    ("verification/comparator/run_comparator.sh", "$LEAN4EXPORT_BIN"):
        "layer 2 runs the EXTERNAL lean4export binary ci.yml's comparator job builds in $RUNNER_TEMP (not repo "
        "code); the comparator-nanoda row is waived for exactly this half (#518 / v0.2.12)",
    ("verification/comparator/run_comparator.sh", "$NANODA_BIN"):
        "layer 2 runs the EXTERNAL nanoda_bin ci.yml's comparator job builds in $RUNNER_TEMP (not repo code); "
        "comparator-nanoda row, waived",
    ("scripts/acceptance/linux_containers.sh", "docker "):
        "container boundary (advisory wheel-acceptance legs): in-container commands run STAGED copies of "
        "scripts/wheel_acceptance*.py (registered under the wheel-acceptance row); pull/network/logs/rm run no repo code",
    ("scripts/acceptance/native_macos.sh", "/scripts/"):
        "the native macOS leg runs STAGED copies ($STAGE/scripts/, $APP_HOME/cwd/) of wheel_acceptance*.py / "
        "native_node_boundary.py -- registered under the advisory wheel-acceptance / native-node-boundary rows",
    ("scripts/acceptance/native_macos.sh", "app.py"):
        "the gradio demo app (examples/gradio-wasm/app.py, STAGED into $APP_HOME/gradio) served by the advisory "
        "A5 leg -- a demo, not a gate",
    ("scripts/acceptance/native_macos.sh", "cwd/wheel_acceptance.py"):
        "the STAGED copy of scripts/wheel_acceptance.py (registered, wheel-acceptance row) run as the app user",
}

# R2 STEP: GitHub reads one exit code per workflow step, so a command whose failure is absorbed inside a step is a failure
# nobody sees. Every command `step_status_problems` names is a problem unless listed here, by its exact text, with the
# reason its failure needs no verdict or is seen elsewhere: (workflow, step) -> {command: reason}. An entry the rule does
# not name in a step that exists is stale (RED).
_PROBE = "a question whose `no` is an ordinary answer"
_ELAN = "https://github.com/leanprover/elan/releases/latest/download/elan-x86_64-unknown-linux-gnu.tar.gz"
_NO_ARCHIVE = "without its output the `tar` it feeds fails, and with it the step"
_STACK = "a larger stack where the runner allows one; the check after it runs either way"
_MKDIR = "without the folder the upload that follows finds no file and fails"
_NAME_OF = "`basename` of a path the loop itself lists"
_NO_RECORDS = "a tag may have no evidence record yet; require_evidence.py, the next step, refuses a missing one"
_WAIT = "one try of a wait loop; the step after it queries the registry again and fails"
STEP_STATUS_OK: dict[tuple[str, str], dict[str, str]] = {
    ("ci.yml", "Install elan (toolchain pinned by verification/lean-toolchain)"): {
        "command -v lake": _PROBE, f"curl -sSfL {_ELAN}": _NO_ARCHIVE},
    ("ci.yml", "Install Lean (tests/assurance/test_lean_lex.py compares with it)"): {
        "[ ! -x $HOME/.elan/bin/lake ]": _PROBE, f"curl -sSfL {_ELAN}": _NO_ARCHIVE},
    ("ci.yml", "formalization.yaml is in sync with the source"): {
        "diff -u /tmp/formalization.committed.yaml formalization.yaml": "any status but 0 enters the branch that exits 1"},
    ("ci.yml", "Kani is not on the build path (no Kani installed yet)"): {
        "grep -qE ^kani( |$)": "a match enters the branch that exits 1; the graph it reads is a command of its own, and stops the step",
        "[ -f rust-toolchain.toml ]": "a file found enters the branch that exits 1"},
    ("ci.yml", "Install Kani"): {"command -v cargo-kani": "absent, it is installed, and a failed install stops the step"},
    ("ci.yml", "Export + independent re-check (nanoda, pinned footprint)"): {"ulimit -s unlimited": _STACK},
    ("ci.yml", "Comparator negative controls"): {"ulimit -s unlimited": _STACK},
    ("ci.yml", "Change-impact coverage gate (advisory)"): {"[ -f scripts/coverage-gate.py ]": "advisory by design"},
    ("ci.yml", "doctor in the NODE-ABSENT state (Node scrubbed from PATH; no [web-bundled])"): {
        **dict.fromkeys(("echo $PATH", "tr : \\n", "IFS= read -r d", "[ -n $d ]", "printf %s\\n $d"),
                        "builds the PATH without Node; the two `command -v node` questions check the result"),
        "command -v node": "its answer is kept in ORIG_HAS_NODE, and the next line fails on a `no`",
        "ORIG_HAS_NODE=1": "an assignment",
        "PATH=$SCRUBBED command -v node": "a `yes` enters the branch that exits 1",
        "PATH=$SCRUBBED pyths doctor": "the `grep` on the next line needs a line of its output",
        "PATH=$SCRUBBED pyths doctor --strict --require node": "it must fail; a success enters the branch that exits 1"},
    ("release.yml", "Package (Windows)"): {
        "cd target/${{ matrix.target }}/release": "a cmdlet: GitHub's PowerShell stops at a failing cmdlet, only a program's exit code is dropped"},
    ("release.yml", "Stage B_t at pythscribe/_bin/ (byte-for-byte; the identity the passthrough re-checks)"): {
        "chmod +x pythscribe/_bin/${{ matrix.binary }}": "Windows has no mode bit; elsewhere the wheel's own test runs the binary"},
    ("release.yml", "Verify the leg's wheel (tag == this leg; all-wheels clean gate; M5 licence gate bound to Cargo.lock)"): dict.fromkeys(
        ("python scripts/verify_wheel_set.py --dist wheelhouse --no-sdist --expect ${{ matrix.tag }}", "python scripts/verify_wheel_clean.py --dist wheelhouse"),
        "lost on the Windows leg only (PowerShell); the wheel-set job, which every release needs, runs both again on Linux over all the wheels"),
    ("release.yml", "Source-install SPOT (validation \u00a7B4 -- binary-less success with the visible notice; the gap is named)"): {
        "/tmp/src-venv/bin/pip install -v --no-deps dist/pythscribe-*.tar.gz": "the lines after it need the notice in its log and the installed package",
        "/tmp/src-venv/bin/python -c from pythscribe.build import find_pyths; find_pyths()": "it must fail; a success enters the branch that exits 1",
        "/tmp/src-venv/bin/pyths --version": "it must fail; a success enters the branch that exits 1",
        "/tmp/src-venv/bin/pyths doctor": "exits non-zero without a compiler; the `grep` it feeds needs its line"},
    ("release.yml", "Create the GitHub Release (tag refs) + attach evidence/release_manifest.json"): {
        "gh release view ${GITHUB_REF_NAME}": "absent, it is created, and a failed creation stops the step", "mkdir -p upload/evidence": _MKDIR},
    ("release.yml", "Assemble R-BA (a missing leg or any failed step -> verdict fail; node_free from A0/A4b/A5b only)"): {"basename $d": _NAME_OF},
    ("release.yml", "Attach R-BA to the GitHub Release (tag builds)"): {"mkdir -p upload/evidence": _MKDIR},
    ("release.yml", "Attach the binaries to the Release"): dict.fromkeys(
        ("[ ${#bins[@]} -gt 0 ]", "exit 0"), "an extra copy of the binaries (npm and PyPI carry them): none to attach is said, not failed"),
    ("release.yml", "Stage each triple's binary into target/<triple>/release/"): {"basename $d": _NAME_OF},
    ("release.yml", "Wait for registry propagation of EVERY package at V"): {
        "npm view $p@$V version": _WAIT, "[ $ok = 1 ]": _WAIT},
    ("release.yml", "Attach R-NI to the GitHub Release (tag builds)"): {"mkdir -p upload/evidence": _MKDIR},
    ("publish-pypi.yml", "Fetch the release manifest + evidence records for this tag"): {
        "gh release download ${GITHUB_REF_NAME} --pattern R-*.json --dir evidence --clobber": _NO_RECORDS},
    ("publish-pypi.yml", "Wait for the TestPyPI JSON API to reflect this version (R-TP queries what the registry serves)"): {
        "curl -sf https://test.pypi.org/pypi/pythscribe/${V}/json": _WAIT},
    ("publish-pypi.yml", "Attach R-TP to the GitHub Release"): {"mkdir -p upload/evidence": _MKDIR},
    ("publish-pypi.yml", "Assemble R-TV (a missing leg, a failed step or a missing all-features result -> verdict fail)"): {"basename $d": _NAME_OF},
    ("publish-pypi.yml", "Attach R-TV to the GitHub Release"): {"mkdir -p upload/evidence": _MKDIR},
    ("publish-pypi.yml", "Attach the PyPI registry proof to the Release"): dict.fromkeys(
        ("[ -f evidence/PyPI-registry-proof.json ]",
         "gh release upload ${GITHUB_REF_NAME} evidence/PyPI-registry-proof.json#evidence/PyPI-registry-proof.json --clobber"),
        "a second copy: the step before it keeps the proof as a workflow artifact, and the proof itself was a step of its own"),
}

# Conditions a gate line may legitimately run under in a shell entrypoint: (gate id, entrypoint) ->
# {exact enclosing condition text: reason}. Anything else a gate line is nested under is RED (R2 COND).
COND_OK: dict[tuple[str, str], dict[str, str]] = {
    ("npm-publish-check", "release.yml"): {
        "startsWith(github.ref, 'refs/tags/')": "the stamp exists only on a tag: a dispatch of release.yml builds an "
                                                "unstamped tree, and npm-publish itself runs on tags only"},
    ("pip-suite-pytest", "pip_suite_gate.sh"): {
        "set +e": "the pytest body runs under `set +e` so its rc can be CAPTURED (`PYTEST_RC=${PIPESTATUS[0]}`) for "
                  "the verdict trailer; the script then `exit`s with exactly that rc (test_pip_gate_trailer_survives_"
                  "zero_skips executes the block) and the `gate` wrapper's receipt is bound to the pytest rc"},
    ("a7a-operability", "pip_suite_gate.sh"): {
        "set +e": "the A.7a runner IS a slice of the pip-suite pytest body (D-6: its one exit authority); same rc capture "
                  "and `exit $PYTEST_RC` as pip-suite-pytest, so a class 2/3 failure fails the driver"},
    **{(g, "pip_suite_gate.sh"): {
        "set +e": "an A.4 A4-0 gate IS a slice of the pip-suite pytest body (tests/pythscribe/strings); same rc capture "
                  "and `exit $PYTEST_RC` as pip-suite-pytest, so its failure fails the driver"}
       for g in ("a4-string-harness", "a4-version-intersection", "a4-routing-marker", "a4-identical-emission",
                 "a4r-boundary", "a4f-format-codec", "a4e-engine-str-lanes", "mu3-admission", "e1r3-edge-sweep")},
    ("two-host-chicory", "pip_suite_gate.sh"): {
        "set +e": "the two-host engine gate IS a slice of the pip-suite pytest body "
                  "(tests/pythscribe/data_engine/test_two_host.py); same rc capture and `exit $PYTEST_RC` as "
                  "pip-suite-pytest, so its failure fails the driver"},
    ("jstmp-temp-namespace", "pip_suite_gate.sh"): {
        "set +e": "the #jstmp SPOT harness IS a slice of the pip-suite pytest body (tests/pythscribe/test_jstmp_spots.py); "
                  "same rc capture and `exit $PYTEST_RC` as pip-suite-pytest, so its failure fails the driver"},
    ("jsrt-reserved-namespace", "pip_suite_gate.sh"): {
        "set +e": "the #jsrt SPOT harness IS a slice of the pip-suite pytest body (tests/pythscribe/test_jsrt_spots.py); "
                  "same rc capture and `exit $PYTEST_RC` as pip-suite-pytest, so its failure fails the driver"},
    ("drift-gate", "release.sh"): {
        "[ -f tools/compiler_kg/drift_check.py ]": "fail-closed: the `else` branch dies ('the drift gate cannot be "
                                                   "silently skipped'); tools/compiler_kg is dev-only"},
    ("pip-suite", "release.sh"): {
        "![ ${PIP_GATE_DEFER:-0} = 1 ]": "PIP_GATE_DEFER defers (never skips) the pip suite to the public Linux CI, which "
                                         "Phase 7 watches to green before the tag; the no-publish path prints NOT "
                                         "release-authorizing (opus r3 N8, accepted)"},
    **{(g, "release.sh"): {
        "![ ${RELEASE_CI_DEFER:-0} = 1 ]": "relfast0210: the full path. Under RELEASE_CI_DEFER=1 the site leaves an "
                                          "allowlisted SKIP receipt; `deferral_problems` says which gates may"}
       for g in ("cargo-test", "linc-compile", "cpython-differential", "clones-iron-rule", "message-shipped-binding",
                 "evidence-emit-controls", "linc-perf", "release-drills", "lean-ram-measure", "gate-registry-controls",
                 "gate-fault-injection")},
    **{(g, "release.sh"): {
        "![ ${RELEASE_CI_DEFER:-0} = 1 ]": "relfast0210: the full path, the validator and the selftest",
        "[ ${RELEASE_CI_DEFER:-0} = 1 ]": "relfast0210: the fast path, the validator alone (CHECK_OF_CHECKS); a `when` site"}
       for g in ("evidence-gate", "mirror-gate")},
    ("release-machine-units", "release.sh"): {
        "[ ${RELEASE_CI_DEFER:-0} = 1 ]": "relfast0210: a `when` site. The full path runs these units in Phase 6, in the pip suite"},
    ("conformance-harness", "release.sh"): {
        "for c in $CORPORA": "one ratchet / emission per REGISTERED corpus (assurance/producers.json, read by "
                             "`tools.evidence.core subjects`); Phase 0 REFUSES an empty $CORPORA, so the body runs >= 1 "
                             "time and its receipt is required",
        "[ $EMIT = 1 ]": "Phase 5b emits at the tag commit; the re-validate branch (HEAD is the 'evidence: vX' child) "
                         "leaves the allowlisted `evidence-already-emitted` SKIP receipt (never silence)",
        "set +e": "the emission's rc is CAPTURED (`rc=$?`) and judged by the ONE exit table right after: 0 recorded, "
                  "3 WARN (oracle_error; R4-S3 dies if EVERY corpus is 3), anything else dies -- release_drills C28 d "
                  "runs each code"},
}

# ARGV rules (opus r4 S-2): every resolved invocation of these scripts, from ANY driver, must carry `require` and
# must not carry `forbid` (a `-`-suffixed entry is a prefix: `--ack-` covers every --ack-* flag).
ARGV_RULES = {
    "tools/compiler_kg/drift_check.py": {
        "forbid": ("--declare", "--ack-", "--accept-", "--no-anchor", "--baseline", "--edges"),
        "require": ("--require-committed-baseline",),
        "why": "the release path CHECKS the committed baseline at its point of use; a re-declare / ack / accept "
               "(or another baseline) in a driver would waive RED lines into an UNCOMMITTED, unreviewed baseline"},
}


# R2 EXIT (opus r6 B-1, the cheap STATIC arm of the probe-flip drill): in a shell driver, a SUCCESS exit (`exit 0`,
# a bare `exit`, `exit $var`, `return 0`, a bare `return`) that is reachable BEFORE the last registered gate line is
# RED -- it is the shape of "probe failed on this host, skip the gates, CI arbitrates" (`$ORACLE -c "import yaml" ||
# { echo SKIPPED; exit 0; }`), which the runtime drill's all-probes-succeed world never takes. Allowlist: (entrypoint,
# the exact command text) -> reason. A stale entry is RED. (No entry is needed today: every early exit of the four
# drivers is non-zero, and release.sh's `exit 0` / find_run's `return 0` sit AFTER its last gate line.)
#
# A key's text may be QUALIFIED by its enclosing condition(s): `<command> @ <cond> && <cond>` (the resolver's
# condition spelling, quotes stripped) -- then only that exit UNDER exactly those conditions is waived, never a
# same-text exit elsewhere in the file (a bare `exit 0` key would waive every planted `probe || exit 0`).
EXIT_OK: dict[tuple[str, str], str] = {
    ("release.sh", "exit 0 @ [ $RECOVER = 1 ]"):
        "`release.sh vX.Y.Z --recover` (main's r1 S-1 undo of an abort past the tag) is NOT a gate run: it resets the "
        "unpublished release commits + tag and exits, runs no gate and prints no GREEN verdict; it sits BEFORE "
        "`gate_run_enter` (a recover run through the receipt runner would be RED for want of every receipt). Its "
        "runtime twin is release_drills.py's recover_flow (refuses once published; resets; the re-run reaches GREEN)",
}

# R7 DRIVER COVERAGE (opus r6 S-2): drivers are DISCOVERED, never listed by hand. Every registered row's entrypoint,
# and every file terminal the resolver reaches that itself SPAWNS registered gates by literal (a Python / node /
# PowerShell sub-driver -- OPAQUE to the runtime drill, whose interpreter stub returns 0 without running it), must
# carry a fault-injection DriverSpec (scripts/gate_fault_injection.py) or a reasoned entry here; anything else is RED
# in `check` and in `inject`. A stale entry is RED. (Shell sub-drivers need no entry: `bash` is a pass-through shim,
# so their gates are drilled as pairs of the driver that runs them AND, if they are entrypoints, on their own.)
DRIVER_SKIPS: dict[str, str] = {
    "scripts/pip_shard_run.py": "runs one piece of pip_suite_gate.sh from a copy: every step's and item's exit goes into "
                                "the piece's record, never into its own verdict; that a failed step or test is RED in "
                                "the checker is tests/pip_shards/test_pip_shard_check.py (test_a_step_added_before_the_"
                                "pytest_line_joins_a_piece_and_its_failure_is_red, test_red_one_failing_row)",
    "scripts/pip_shard_check.py": "names pip_suite_gate.sh to PARSE it (its steps, its sections, what follows its pytest line) and to "
                                  "compare its digest; it never runs it",
    "verification/comparator/comparator_controls.py": "#518 sweep17: the comparator's CONTROL harness -- it runs a "
                                                       "SCRATCH COPY of run_comparator.sh under each control and "
                                                       "REQUIRES the pinned verdict (green-before rc 0 + the OK line; "
                                                       "each RED control rc != 0 with its own nanoda / layer-2 reason); "
                                                       "it never passes a sub-gate verdict through as its own",
    "tests/pythscribe/test_heap_exhaustion_625.py": "#625: SPAWNS gen_heap_625.mjs and alloc_cause_625.py and "
                                                    "REQUIRES each to exit 0 with its green marker (and each control "
                                                    "to exit 1) -- it never swallows a sub-gate verdict",
    "verification/exc_propagation_shipped_binding.py": "C4 r4 (owner H5 sign-off 2026-11-05): SPAWNS the generated "
                                                       "edge sweep exc_propagation_edge_sweep.py and never swallows "
                                                       "it -- a non-zero sweep exit or a missing `EDGE SWEEP GREEN` "
                                                       "line FAILS the binding; the sweep's own controls run in-run",
    "verification/utf8_find_shipped_binding.py": "A.4 A4-O O.4: IMPORTS spec_validate_utf8find.py as a module (the "
                                                 "Lean transliteration `utf8FindKernel` + `gen_pairs`); it never runs "
                                                 "that gate's main, so no sub-gate verdict can be swallowed (the "
                                                 "validator runs as its own row from lean_gate.sh / release.sh)",
    "tests/modname/controls.mjs": "the modname family's CONTROL harness (the modname-controls row): it runs run.mjs on a "
                                  "MUTATED runtime copy or a test-faults compiler and REQUIRES the named rows RED, after "
                                  "an unmutated run of the same families that must be GREEN -- a control harness, never a "
                                  "driver of the real gate (pip_suite_gate.sh runs that as the modname row)",
    "tests/differential/branded_controls.mjs": "the branded family's CONTROL harness (the branded-controls row): it runs "
                                               "check_dict_producers.mjs on a MUTATED runtime copy and REQUIRES RED "
                                               "(V2p-d), plus an unmutated baseline that must be GREEN before any "
                                               "control counts -- a control harness (like `gate_registry.py "
                                               "controls`), never a pass driver of the real gate (branded_gate.sh "
                                               "runs that as the dict-producers-structural row)",
    "ci.yml": "frozen GitHub workflow, not runnable locally: its `run:` bodies get the static R2 STATUS/COND lint, "
              "and every gate it carries that is also local is drilled through release.sh / lean_gate.sh / "
              "pip_suite_gate.sh (the SAME commands -- R5 parity for the Lean job); the CI-only rows are local_waiver'd",
    "release.yml": "frozen GitHub workflow (the publish chain; runs only on a pushed tag): static lint only; its scripts "
                   "that a local driver also runs are drilled there (pretag_gate.py), the rest are CI-only by design",
    "publish-pypi.yml": "frozen GitHub workflow (PyPI promotion, workflow_dispatch on CI runners): static lint only",
    "native_macos.sh": "scripts/acceptance/native_macos.sh -- the macOS-only ADVISORY acceptance leg (release.yml "
                       "node-free-acceptance, continue-on-error; needs sysadminctl/dscl on a macOS host): not runnable here",
    "scripts/gate_registry.py": "`controls` runs registered gates on MUTATED temp copies REQUIRING RED (the inverse "
                                "invariant: a swallowed status is a FAILED control -- test_noop_drill_is_reported_as_a_"
                                "failed_control + the vacuity twins); `inject` runs the drivers themselves",
    # (scripts/gate_fault_injection.py is imported by gate_registry.py, never spawned; scripts/acceptance/
    # native_windows.ps1 and wheel_acceptance_controller.py name no repo script by literal -- none is a candidate.)
    "scripts/release_drills.py": "the evidence wiring's RUNTIME DRILL harness (the release-drills row): it runs COPIES "
                                 "of release.sh / mirror_gate.sh / make-public-snapshot.sh / pip_suite_gate.sh in "
                                 "throwaway skeleton repos under shims and requires every mutant RED -- a control "
                                 "harness (like `gate_registry.py controls`), never a driver of the real gates",
    "scripts/published_bytes.py": "names scripts/make-public-snapshot.sh, its caller, to READ the scrub's rules from the "
                                  "committed text; it spawns git and rustfmt and nothing else",
    "tools/evidence/core.py": "names scripts/make-public-snapshot.sh (SNAPSHOT_SCRIPT) so the scrub authority can "
                              "PARSE its populate() list, and scripts/gate_lib.sh so clean_git_env scrubs by the ONE "
                              "run-context namespace line (codex r9 B-1) -- it parses them, never executes either",
    "tests/conformance/test_emit_evidence.py": "the emit-path CONTROL script (validation C17 / C31, the evidence-emit-"
                                              "controls row): it runs harness.py MUTANTS in emit mode and requires exit "
                                              "2 / 4 -- a control harness, never a driver of the real ratchet (whose "
                                              "receipts are the conformance-harness row's, drilled through release.sh)",
    "tools/evidence/selftest.py": "the evidence gate's OWN paired-mutant selftest (a file of the evidence-gate row): it "
                                  "names evidence_gate.sh / pip_suite_gate.sh / validate.py to COPY them into temp "
                                  "repos and STATICALLY lint the copies (C13c) -- a control harness, never a driver "
                                  "of the real gates (its status IS the evidence-gate's, run inside that gate)",
    "npm/publish.mjs": "release.yml's npm publish step: its prepare_release_payloads.py spawn is the release-time "
                       "payload build, re-verified by verify_runtime_mirror in the same workflow (registered rows); the "
                       "ONLY local run is pretag's `--check` (C4 stamp idempotence, npm-publish-check row), which spawns nothing",
    "scripts/testpypi_validate.py": "publish-pypi.yml-only TestPyPI validation leg (CI runners, after a TestPyPI publish): "
                                    "drives the pytest modules by path + wheel_acceptance.py inside an installed venv; "
                                    "paired by test_e3_testpypi_validate_leg_pure_parts; no local driver runs it",
    "tests/differential/gen_identifier_cases.mjs": "CI-only generated-case suite (identifier-sanitization row, "
                                                   "local_waiver'd): drives tests/differential/run.mjs on generated "
                                                   "cases; no local driver runs it",
    "tests/pythscribe/test_wheel_m7.py": "a pytest CONTROL module (verify-scaffolder-mirror row: its subprocess run of "
                                         "the gate asserts GREEN-then-one-byte-RED), collected by the pip suite and "
                                         "re-run by path in ci.yml's scaffolder job -- a control, not a driver",
    "scripts/check-doc-numbers.mjs": "reads `whole_tree_axiom_gate.py count` (a NUMBER for the docs, not the gate: the "
                                     "gate is its `gate` sub-command, drilled through lean_gate.sh); a swallowed count "
                                     "is a stale doc number, which its own --selftest control (the doc-numbers row) pins",
    "tools/compiler_kg/test_temporal_drift.py": "the drift gate's PAIRED pytest suite: its subprocess runs of "
                                                "drift_check.py are the CONTROLS asserting RED on planted drift "
                                                "(drift-gate row); the gate itself is the direct release.sh Phase-4b "
                                                "line, drilled as a (drift-gate, release.sh) pair",
}


def driver_coverage_problems(res, gates: list[dict], driver_eps: dict[str, str], skips: dict | None = None,
                             kind: str = "dev") -> list[str]:
    """opus r6 S-2: R7 -- an entrypoint or opaque sub-driver that is neither drilled nor explicitly, reasonably skipped
    is RED. `driver_eps` = {EP key: path} of the drilled DriverSpecs; `res` = the transitive resolver (its `spawners`
    map every file terminal to the repo scripts its literals name). The STALE-entry arm runs on the dev tree only
    (opus r7 B-1): staleness is a property of the FULL tree -- on the scrubbed tree an entry looks unused merely
    because its file or its spawner (release.sh) was stripped, as the R3 stale-EXEMPT / stale-waiver arms already do."""
    skips = DRIVER_SKIPS if skips is None else skips
    probs, used = [], set()
    reg_files = {f for g in gates for f in g["files"]}
    reg_cmds = [c for g in gates for c in ((g["cmd"],) if isinstance(g["cmd"], str) else tuple(g["cmd"].values()))]
    claims: dict[str, list[str]] = {}
    for g in gates:
        for ep in g["entrypoints"]:
            claims.setdefault(ep, []).append(g["id"])
    for ep, ids in sorted(claims.items()):
        if ep in driver_eps:
            continue
        if ep in skips:
            used.add(ep)
            continue
        probs.append(f"R7 entrypoint {ep!r} ({EP.get(ep, '?')}) claims registered gate(s) {ids[:4]} but has NO "
                     f"fault-injection DriverSpec and no reasoned DRIVER_SKIPS entry -- an undrilled driver can swallow "
                     f"a gate's failure unseen (a driver that cannot run on this host is an explicit skip, never silent)")
    drilled = set(driver_eps.values())
    # the RUNNER's own library (the gate-receipts row: gate_lib.sh + gate_receipts.py) naming its own other file is
    # never a sub-gate spawn -- gate_receipts.py PARSES gate_lib.sh's `_gate_ns_re` line, the ONE run-context namespace
    # definition (codex r9 B-1); the runner is drilled by every driver it runs under
    runner = {f for g in gates if g["id"] == "gate-receipts" for f in g["files"]}
    for parent, kids in sorted(getattr(res, "spawners", {}).items()):
        gk = sorted(k for k in kids if (k in reg_files or any(rc in k for rc in reg_cmds))
                    and not (parent in runner and k in runner))
        if not gk or parent in drilled:
            continue
        if parent in skips:
            used.add(parent)
            continue
        drivers = sorted(res.terminals.get(parent, {}).get("drivers", ()))
        probs.append(f"R7 {parent} (reached by {drivers}) SPAWNS registered gate(s) {gk[:4]} by literal but is OPAQUE to "
                     f"the runtime drill (its interpreter is a stub: a sub-gate it swallows is never seen) -- give it a "
                     f"DriverSpec (subprocess interposition, as pretag_gate.py) or a reasoned DRIVER_SKIPS entry")
    if kind == "dev":
        for k in sorted(set(skips) - used):
            probs.append(f"R7 stale DRIVER_SKIPS entry {k!r}: it is neither a claimed entrypoint nor a spawning sub-driver "
                         f"-- drop it")
    return probs


# Reasoned SKIP receipts (opus r7 B-2) -- DECLARED in scripts/gate_manifest.json `skips` (#498/#482 r13, Addendum 10):
# {verifying driver: {gate: {reason: {"why", "env": [VAR, value] precondition or null, "rc": the library-OBSERVED
# exit the skip must carry or null, "covers": sub-driver files whose sites the skip excuses}}}}. WHICH declared site a
# reason may excuse is the site's own `excused_by` list in the same manifest (the old command-text `sites` needles
# are gone with the parse-derived expected set). This view keeps the static R8 arms' (gate, driver) -> {reason: rule}
# shape; an unreadable manifest yields {} (every `gate_skip` then reads as unallowlisted -- fail closed).
def _skip_ok_view(m: dict | None) -> dict:
    out: dict = {}
    for d, rows in ((m or {}).get("skips") or {}).items():
        for g, rules in rows.items():
            out[(g, d)] = {r: {"why": v["why"], "env": tuple(v["env"]) if v.get("env") else None, "rc": v.get("rc"),
                               "covers": tuple(v.get("covers") or ())} for r, v in rules.items()}
    return out


# PARAMETRIZED gate sites (codex r9 B-2: "a gate site inside a loop is satisfied by ONE iteration"). A `gate` /
# `gate_control` / `gate_skip` line inside a for/while/until/select loop runs once per ITERATION; its obligation is
# (gate, site, INSTANCE) over the REGISTERED instance set, never (gate, site). Shape: {(gate id, driver EP key): {
#   "list_var": the variable the loop iterates (`for <loop_var> in $<list_var>`), "loop_var": the loop variable,
#   "source": the argv (after the interpreter) of the ONE authority that prints the instance set, one per line --
#   the driver assigns `<list_var>="$(<interp> <source...>)"` with EXACTLY this argv (R8 checks the text) and the
#   receipt verifier runs the SAME argv (param_instances), so release.sh and the verifier cannot read different sets,
#   "why": ...}}. R8: a looped gate site must be `<id>@"$<loop_var>"` with a row here; `@` outside a loop, or a row
# with no looped site, is RED. ENUMERATION (all 5 drivers, #498/#482 r10): release.sh `for c in $CORPORA` x2 (the
# pre-tag ratchet + the release-cut emission) are the ONLY looped gate sites; every other loop of release.sh (args,
# --recover refs, the narrowing-env refusal, the artifact rebuild, find_run, the npm view check), pre-push (the two
# pushed-ref reads), pip_suite_gate.sh (the artifact rebuild) and lean_gate.sh (heredoc Python only) runs NO gate
# line -- R8 below keeps it so; pretag_gate.py's literal loops iterate DISTINCT gate ids (each its own gate-level
# obligation), not instances of one gate.
PARAMETRIZED: dict[tuple, dict] = {
    ("conformance-harness", "release.sh"): {
        "list_var": "CORPORA", "loop_var": "c",
        "source": ("-E", "-s", "-S", "-m", "tools.evidence.core", "subjects", "conformance-harness"),
        "why": "one pre-tag ratchet AND one release-cut emission per REGISTERED corpus (assurance/producers.json "
               "`conformance-harness` subjects); skipping one corpus must be a MISSING receipt for that corpus"},
}


# ------------------------------------------------------------------------------------------ DECLARED gate manifest
# #498/#482 r13 (Addendum 10 of review/PLAN_498_482.md). THREAT MODEL: accidental regressions and honest mistakes --
# a gate line deleted, stubbed, skipped, mis-wrapped or added without being declared -- NOT a hostile maintainer
# (whoever can edit release.sh can edit this verifier). The set of gates each driver MUST run is DECLARED DATA
# (scripts/gate_manifest.json), never re-derived by modelling what bash would execute: 13 review rounds of the
# parse-derived set each found one more corner (env inheritance, export flags, loops, skip siting, echo text) where
# the model and bash disagreed. The runtime receipts (nonce-bound, handoff token, context namespace, per-instance
# loops) PROVE each declared gate RAN; this data says WHICH must. The ONE static bridge between the two is
# `gate_invocations`: the `gate` / `gate_control` / `gate_skip` COMMAND WORDS of a driver (the tokenizer's command
# words -- never prose, never text inside an argument), matched to the declared sites by (kind, gate[, reason]) and
# ORDINAL -- the k-th declared site of a key is the k-th such command word -- which also spells each site's line.
MANIFEST = "scripts/gate_manifest.json"
MANIFEST_SCHEMA = 1
MANIFEST_KINDS = {"gate": "pass", "gate_control": "control", "gate_skip": "skip"}
_KIND_VERB = {v: k for k, v in MANIFEST_KINDS.items()}
# (relfast0210) `when` [VAR, value]: the site exists only in a run with that switch, and is required there; `tail`: the one
# EXACT_TAILS tail of this line, needed when its gate has several on the driver (two allowed tails must not be exchanged)
_SITE_KEYS = {"kind", "gate", "cond", "looped", "excused_by", "reason", "when", "tail"}
_DRIVER_KEYS = {"file", "python", "sites", "gates", "nested"}
_RULE_KEYS = {"why", "env", "rc", "covers", "defer"}
DEFER_VARS = ("RELEASE_CI_DEFER", "PIP_GATE_DEFER")      # the switches of release.sh's fast path
DEFER_KINDS = ("ci", "controls")
SWITCH = ("RELEASE_CI_DEFER", "1")


class ManifestError(Exception):
    """The declared manifest is missing, unreadable or fails its schema -- every consumer fails CLOSED on it."""


def _rule_problems(where: str, v) -> list[str]:
    if not isinstance(v, dict) or set(v) - _RULE_KEYS or not isinstance(v.get("why"), str) or not v["why"]:
        return [f"{where}: keys must be within {sorted(_RULE_KEYS)} with a non-empty `why`"]
    p = []
    env = v.get("env")
    if env is not None and not (isinstance(env, list) and len(env) == 2 and all(isinstance(x, str) for x in env)):
        p.append(f"{where}.env must be null or [VAR, value]")
    if v.get("rc") is not None and not isinstance(v["rc"], str):
        p.append(f"{where}.rc must be null or a string")
    if not isinstance(v.get("covers", []), list):
        p.append(f"{where}.covers must be a list")
    if "defer" in v and v["defer"] not in DEFER_KINDS:
        p.append(f"{where}.defer must be one of {DEFER_KINDS}")
    return p


def _site_problems(where: str, s, d: str, skips: dict) -> list[str]:
    if not isinstance(s, dict) or set(s) - _SITE_KEYS or not isinstance(s.get("gate"), str):
        return [f"{where}: keys must be within {sorted(_SITE_KEYS)} with a `gate`"]
    p = []
    k = s.get("kind", "pass")
    if k not in _KIND_VERB:
        p.append(f"{where}: kind {k!r} not in {sorted(_KIND_VERB)}")
    rules = skips.get(d, {}).get(s["gate"]) or {}
    if (k == "skip") != isinstance(s.get("reason"), str):
        p.append(f"{where}: a `skip` site (and only a skip) names its `reason`")
    elif k == "skip" and s["reason"] not in rules:
        p.append(f"{where}: skip reason {s['reason']!r} is not in skips[{d!r}][{s['gate']!r}]")
    if s.get("looped") and (s["gate"], d) not in PARAMETRIZED:
        p.append(f"{where}: looped, but ({s['gate']!r}, {d!r}) has no PARAMETRIZED instance source")
    w = s.get("when")
    if "when" in s and not (isinstance(w, list) and len(w) == 2 and all(isinstance(x, str) for x in w)):
        p.append(f"{where}.when must be [VAR, value]")
    if "when" in s and (k == "skip" or s.get("cond")):
        p.append(f"{where}: a `when` site is required whenever its switch is set: it is neither a skip nor `cond`")
    for r in s.get("excused_by", []):
        if not s.get("cond") or k == "skip":
            p.append(f"{where}: only a CONDITIONAL pass/control site may be excused by a skip")
        elif r not in rules:
            p.append(f"{where}: excused_by {r!r} is not in skips[{d!r}][{s['gate']!r}]")
    return p


def manifest_schema_problems(m) -> list[str]:
    """Schema check of a loaded manifest (types, closed key sets, cross-references, no nesting cycle). [] == valid."""
    if not isinstance(m, dict) or m.get("schema") != MANIFEST_SCHEMA:
        return [f"`schema` must be {MANIFEST_SCHEMA}"]
    p = [f"unknown top-level key(s) {sorted(set(m) - {'schema', 'threat_model', 'drivers', 'skips'})}"] \
        if set(m) - {"schema", "threat_model", "drivers", "skips"} else []
    drivers, skips = m.get("drivers"), m.get("skips")
    if not isinstance(drivers, dict) or not drivers or not isinstance(skips, dict):
        return p + ["`drivers` must be a non-empty object and `skips` an object"]
    for d, rows in skips.items():
        if d not in drivers or not isinstance(rows, dict):
            p.append(f"skips[{d!r}]: not a declared driver / not an object")
            continue
        for g, rules in rows.items():
            for r, v in (rules.items() if isinstance(rules, dict) else [("?", None)]):
                p += _rule_problems(f"skips[{d!r}][{g!r}][{r!r}]", v)
    for d, spec in drivers.items():
        if not isinstance(spec, dict) or set(spec) - _DRIVER_KEYS or not isinstance(spec.get("file"), str):
            p.append(f"drivers[{d!r}]: keys must be within {sorted(_DRIVER_KEYS)} with a `file`")
            continue
        for n in spec.get("nested", []):
            if n not in drivers or n == d:
                p.append(f"drivers[{d!r}].nested: {n!r} is not another declared driver")
        if spec.get("python"):
            if "sites" in spec or not isinstance(spec.get("gates"), list) or not spec["gates"]:
                p.append(f"drivers[{d!r}]: a python driver declares a non-empty `gates` list (its sites are frames)")
        elif "gates" in spec or not isinstance(spec.get("sites"), list) or not spec["sites"]:
            p.append(f"drivers[{d!r}]: a shell driver declares a non-empty `sites` list")
        else:
            for i, s in enumerate(spec["sites"]):
                p += _site_problems(f"drivers[{d!r}].sites[{i}]", s, d, skips)
    seen: set = set()

    def walk(d: str, path: tuple) -> None:
        if d in path:
            p.append(f"nested-driver cycle {' -> '.join(path + (d,))}")
        elif d not in seen:
            seen.add(d)
            for n in (drivers.get(d) or {}).get("nested", []):
                walk(n, path + (d,))
    for d in drivers:
        walk(d, ())
    return p


def load_manifest(root: Path = REPO) -> dict:
    """The declared manifest of `root`, schema-checked on load (ManifestError on any problem -- fail closed)."""
    f = Path(root) / MANIFEST
    try:
        m = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ManifestError(f"{MANIFEST} is missing or unreadable in {root}: {e}") from None
    probs = manifest_schema_problems(m)
    if probs:
        raise ManifestError(f"{MANIFEST} fails its schema: " + "; ".join(probs))
    return m


# relfast0210: the gates release.sh may leave out under RELEASE_CI_DEFER=1 because they check the CHECKS (a self-test,
# mutant suite, drill, RAM budget, advisory table): the result depends on the tooling, not on the release cut.
# gate -> (where it runs instead, what the fast path runs in place of each full line: "" = nothing, else the suffix of the
# line's first argument that selects the gate's product half). An INCLUSION list: a product check is not in it, so it can
# only be deferred to a CI job that runs it. A stale entry is RED.
_FULL = "the full path (release.sh without the switch)"
CHECK_OF_CHECKS: dict[str, tuple[str, str]] = {
    "evidence-gate": ("the SELFTEST only: .githooks/pre-push on every push of the dev repo, pip_suite_gate.sh "
                      f"in the public CI (public profile), {_FULL}", ":validate"),
    "mirror-gate": (f"the evidence tool's SELFTEST in step 7 only: pip_suite_gate.sh in the public CI, {_FULL}", ":validate"),
    "evidence-emit-controls": (_FULL, ""),
    "branded-controls": (f"{_FULL}; scripts/branded_gate.sh run by hand", ""),
    "linc-perf": (f"{_FULL}; advisory: a row over its ceiling does not stop a release", ""),
    "release-drills": (_FULL, ""),
    "lean-ram-measure": (f"{_FULL}; lean_gate.sh keeps the per-proof heartbeat budget (lean-ram-budget)", ""),
    "gate-registry-controls": (f"{_FULL}; the static `gate-registry` check runs on every release", ""),
    "gate-fault-injection": (_FULL, ""),
    "linc-binding": (f"{_FULL}; `pretag_gate.py vX.Y.Z --only linc-binding`", ""),
}
# Each gate left to the public CI -> the ci.yml steps that run it there: (job key, the WHOLE step but its name, id and
# condition). An id says which gate ran, not which command: a step that lost its command, gained `-- --ignored` or runs
# only after a failure leaves the job green. A string = the steps of that other gate. Change a step and this together.
DEFERRED_CI_STEPS: dict = {
    "cargo-test": [
        ("test", {"run": "cargo test --workspace --no-fail-fast", "env": {"PYTHS_ORACLE_PYTHON": "python"}}),
        ("lint", {"run": "cargo fmt --all -- --check"}),                    # release.sh leaves these two out with it
        ("lint", {"run": "cargo clippy --workspace -- -D warnings"})],
    "cpython-differential": [
        ("differential-rows", {"run": "node tests/differential/run.mjs --leg ${{ matrix.leg }}/${{ strategy.job-total }} "
                                      "--records target/differential-records", "env": {"PYTHS_ORACLE_REQUIRED": "1"}}),
        ("differential-verdict", {"run": 'node tests/differential/run.mjs --verdict target/differential-records --legs "$LEGS"',
                                  "env": {"PYTHS_ORACLE_REQUIRED": "1", "LEGS": "${{ toJSON(needs.differential-rows) }}"}})],
    "clones-iron-rule": [
        ("clones", {"run": "npm run verify:psc", "working-directory": "examples/clones",
                    "env": {"PYTHS_BIN": "${{ github.workspace }}/target/release/pyths"}})],
    "message-shipped-binding": [("node-and-e2e", {"run": "python verification/message_shipped_binding.py"})],
    "pip-suite": [
        ("pip-gate", {"run": 'python scripts/pip_shard_check.py check --tree . --records "$RUNNER_TEMP/records" --cut '
                             '"$RUNNER_TEMP/cut/cut.json" --collection "$RUNNER_TEMP/cut/collection.json" --legs "$LEGS"',
                      "env": {"LEGS": "${{ toJSON(needs.pip-pieces) }}"}})],
    "crm-source-provenance": "pip-suite",
    "crm-feature-scan": "pip-suite",
}


def deferred_step_problems(ci_text: str, steps: dict | None = None) -> list[str]:
    """Every DEFERRED_CI_STEPS step is in ci.yml exactly once and as listed, in a job a release requires, and is skipped only
    in a job that is red anyway."""
    import yaml
    import require_ci_success as rcs
    # (runs_or_job_is_red comes with citest0210; in a tree without it only a step with no condition counts)
    runs = globals().get("runs_or_job_is_red") or (lambda _job, step: step.get("if") is None)
    doc, probs = yaml.safe_load(ci_text) or {}, []
    for gid, listed in sorted((DEFERRED_CI_STEPS if steps is None else steps).items()):
        for key, want in [] if isinstance(listed, str) else listed:
            where = f"DEFER [{gid}] ci.yml job `{key}`"
            job = (doc.get("jobs") or {}).get(key) or {}
            if key not in rcs.REQUIRED_CI_JOB_KEYS:
                probs.append(f"{where} is not in require_ci_success.REQUIRED_CI_JOB_KEYS: a release does not wait for it")
            if job.get("defaults") or doc.get("defaults"):
                probs.append(f"{where} has `defaults`, which change what a listed step runs")
            hits = []
            for st in job.get("steps") or []:
                got = {k: v for k, v in (st or {}).items() if k not in ("name", "id", "if")}
                if dict(got, run=" ".join(str(got.get("run", "")).split())) == want:
                    hits.append(st)
            if len(hits) != 1:
                probs.append(f"{where} has {len(hits)} steps that are exactly {want} -- the release leaves this check to it "
                             f"(a changed step needs a reviewed change of DEFERRED_CI_STEPS)")
            elif not runs(job, hits[0]):
                probs.append(f"{where}: the step `{want['run'][:70]}` runs only if {hits[0].get('if')!r}: it can be skipped in a green job")
    return probs


def deferral_problems(root: Path, m: dict, gates: list[dict], checks: dict | None = None, steps: dict | None = None) -> list[str]:
    """relfast0210, the ONE authority on what release.sh's fast path may leave out: every skip rule whose precondition
    is a DEFER_VARS switch says `defer`: "ci" -- the registry knows a ci.yml entrypoint that runs the gate, directly or
    through a driver that a ci.yml row runs, and DEFERRED_CI_STEPS binds the exact step; never a PARAMETRIZED gate (the row
    says ci.yml runs the script, not that it runs every instance); "controls" -- the gate is in CHECK_OF_CHECKS, and in
    each arm of the switch stand the lines that entry says. A site stands in the switch's arm exactly when the manifest
    says `when`."""
    checks = CHECK_OF_CHECKS if checks is None else checks
    steps = DEFERRED_CI_STEPS if steps is None else steps
    rows = {g["id"]: g for g in gates}
    # the drivers ci.yml runs: a row that IS the driver (some command of it names the script) and has a ci.yml entrypoint.
    # All spellings, because ci.yml may run it otherwise than release.sh (pip_suite_gate.sh in pieces, then one verdict).
    ci_cmds = " ".join(c for g in gates if "ci.yml" in g["entrypoints"] for c in _cmd_variants(g))
    probs, used, to_ci = [], set(), set()
    for d, by_gate in m["skips"].items():
        for gid, rules in by_gate.items():
            for reason, v in rules.items():
                where, kind = f"DEFER skips[{d!r}][{gid!r}][{reason!r}]", v.get("defer")
                var = (v.get("env") or [None])[0]
                if (var in DEFER_VARS) != (kind is not None):
                    probs.append(f"{where}: `defer` and a precondition in {DEFER_VARS} go together (env {var!r}, defer "
                                 f"{kind!r}) -- a deferral must say what runs the gate instead")
                elif kind == "controls":
                    used.add(gid)
                    if gid not in checks:
                        probs.append(f"{where}: {gid!r} is not in gate_registry.CHECK_OF_CHECKS -- a product check is "
                                     f"deferred only to a CI job that runs it")
                elif kind == "ci":
                    to_ci.add(gid)
                    eps = rows[gid]["entrypoints"] if gid in rows else []
                    if any(g == gid for g, _d in PARAMETRIZED):
                        probs.append(f"{where}: {gid!r} runs once per instance -- a ci.yml entrypoint does not prove "
                                     f"that every instance runs there")
                    elif not ("ci.yml" in eps or any(EP[e] in ci_cmds for e in eps if e != "release.sh")):
                        probs.append(f"{where}: the registry knows NO ci.yml entrypoint of {gid!r} (entrypoints {eps}) "
                                     f"-- deferring it would mean that nothing runs it")
                    elif gid not in steps:
                        probs.append(f"{where}: DEFERRED_CI_STEPS does not say which ci.yml step runs {gid!r}")
    probs += [f"DEFER stale CHECK_OF_CHECKS entry {g!r}: no `controls` rule defers it -- drop it" for g in sorted(set(checks) - used)]
    probs += [f"DEFER stale DEFERRED_CI_STEPS entry {g!r}: no `ci` rule defers it -- drop it" for g in sorted(set(steps) - to_ci)]
    if (root / EP["ci.yml"]).is_file():
        probs += deferred_step_problems((root / EP["ci.yml"]).read_text(encoding="utf-8"), steps)
    fast_arm = f"[ ${{{SWITCH[0]}:-0}} = {SWITCH[1]} ]"
    for d, spec in m["drivers"].items():
        f = root / spec["file"]
        if spec.get("python") or not f.is_file():
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        conds = {c.line: c.conds for c in _flat_cmds(text) if any(x[1] in MANIFEST_KINDS for x in c.words)}
        for s in manifest_sites(root, m, d)[0]:
            if s["kind"] != "skip" and (fast_arm in conds.get(s["line"], ())) != (tuple(s.get("when", ())) == SWITCH):
                probs.append(f"DEFER {spec['file']} line {s['line']}: `{s['gate']}` stands in the arm of {'='.join(SWITCH)} if and "
                             f"only if its manifest site says `when` (it says {s.get('when')!r})")
        arms: dict = {}
        for line, gid, _cmd, tail in _gate_line_tails(text, gates, d):
            for arm in (fast_arm, "!" + fast_arm):
                if arm in conds.get(line, ()):
                    arms.setdefault(gid, {fast_arm: [], "!" + fast_arm: []})[arm].append(tail)
        for gid, by_arm in sorted(arms.items()):
            half = checks.get(gid, ("", ""))[1]
            want = [re.sub(r"^\S+", lambda x: x.group(0) + half, x) for x in by_arm["!" + fast_arm]] if half else []
            if gid in checks and by_arm[fast_arm] != want:
                probs.append(f"DEFER {spec['file']}: in place of `{gid}` {by_arm['!' + fast_arm]} the fast path runs "
                             f"{by_arm[fast_arm]}, not {want} (CHECK_OF_CHECKS)")
    return probs


def gate_invocations(text: str) -> list[tuple]:
    """(kind, gate id, instance spelling, argv after the id, line, command text) of every `gate` / `gate_control` / `gate_skip`
    COMMAND WORD of a shell text -- `VAR=v` prefixes stripped; text inside an argument (an echo, a quoted string, a
    heredoc body) is never a command word, so it can neither satisfy nor hide a declared site."""
    out = []
    for c in _flat_cmds(text):
        w = [x[1] for x in c.words]
        while w and _ASSIGN.match(w[0]) and not w[0].startswith("="):
            w = w[1:]
        if len(w) >= 2 and w[0] in MANIFEST_KINDS:
            gid, _at, inst = w[1].partition("@")
            out.append((MANIFEST_KINDS[w[0]], gid, inst, w[2:], c.line, c.text))
    return out


def _site_key(kind: str, gate: str, reason) -> tuple:
    return (kind, gate, reason if kind == "skip" else "")


def manifest_sites(root: Path, m: dict, driver: str) -> tuple[list[dict], list[str]]:
    """The declared sites of shell `driver`, each with its `file` and current `line` (the ordinal match above), and
    the problems: a DECLARED site with no matching command word (a deleted / echoed / renamed gate line), an
    UNDECLARED command word, a looped site not spelled `<id>@...` (or an `@` on a non-looped one)."""
    spec = m["drivers"][driver]
    rel = spec["file"]
    try:
        text = (Path(root) / rel).read_text(encoding="utf-8")
    except OSError:
        return [], [f"MANIFEST {driver}: its driver file {rel} is missing"]
    found: dict = {}
    for kind, gid, inst, rest, line, _t in gate_invocations(text):
        found.setdefault(_site_key(kind, gid, rest[0] if kind == "skip" and rest else ""), []).append((inst, line))
    declared: dict = {}
    for s in spec["sites"]:
        declared.setdefault(_site_key(s.get("kind", "pass"), s["gate"], s.get("reason")), []).append(s)
    sites, probs = [], []
    for key in sorted(set(found) | set(declared)):
        dl, fl = declared.get(key, []), found.get(key, [])
        spell = f"{_KIND_VERB[key[0]]} {key[1]}{' ' + key[2] if key[2] else ''}"
        for n in range(len(fl), len(dl)):
            probs.append(f"MANIFEST {driver}: DECLARED `{spell}` site #{n + 1} has no such command word in {rel} -- a "
                         f"declared gate line was deleted, renamed, or turned into text (echo/comment); restore it, or "
                         f"change the declaration in {MANIFEST} deliberately")
        for _inst, line in fl[len(dl):]:
            probs.append(f"MANIFEST {driver}: {rel}:{line} runs `{spell}`, which is NOT declared in {MANIFEST} -- a "
                         f"gate added but undeclared would never be required; declare it")
        for s, (inst, line) in zip(dl, fl):
            if bool(s.get("looped")) != bool(inst):
                probs.append(f"MANIFEST {driver}: {rel}:{line} `{spell}` is {'' if inst else 'not '}spelled "
                             f"`{key[1]}@<instance>` but is declared {'' if s.get('looped') else 'not '}looped")
            sites.append(dict(s, kind=key[0], file=rel, line=line))
    return sites, probs


def manifest_problems(root: Path = REPO, m: dict | None = None, gates: list[dict] | None = None,
                      kind: str | None = None) -> list[str]:
    """The manifest lint: schema, every declared gate a registry row, and -- per shell driver present in this tree --
    (a) every declared site has its command word, (b) every command word is declared; a declared nested driver is run
    by a `gate` line of its parent, and a `gate` line that runs a declared driver's file declares it `nested`."""
    try:
        m = load_manifest(root) if m is None else m
    except ManifestError as e:
        return [f"MANIFEST {e}"]
    probs = [f"MANIFEST schema: {x}" for x in manifest_schema_problems(m)]
    if probs:
        return probs
    ids = {g["id"] for g in (GATES if gates is None else gates)}
    kind = tree_kind(root) if kind is None else kind
    by_file = {spec["file"]: d for d, spec in m["drivers"].items()}
    for d, spec in m["drivers"].items():
        for gid in spec.get("gates", []) + [s["gate"] for s in spec.get("sites", [])]:
            if gid not in ids:
                probs.append(f"MANIFEST {d}: declares {gid!r}, which is not a registry row")
        if spec.get("python"):
            continue
        if not (root / spec["file"]).is_file():
            if not (kind == "public" and stripped(root, spec["file"], kind)):
                probs.append(f"MANIFEST {d}: its driver file {spec['file']} is missing")
            continue
        sites, found = manifest_sites(root, m, d)
        probs += found
        text = (root / spec["file"]).read_text(encoding="utf-8")
        tails = {line: tail for line, _g, _c, tail in _gate_line_tails(text, GATES if gates is None else gates, d)}
        for s in sites:
            if s["kind"] == "pass" and (len(EXACT_TAILS.get((s["gate"], d), ())) > 1 or "tail" in s) and s.get("tail") != tails.get(s["line"]):
                probs.append(f"MANIFEST {d}: {spec['file']}:{s['line']} runs `gate {s['gate']}` with the tail {tails.get(s['line'])!r}, "
                             f"but its site declares {s.get('tail')!r} -- the id is the same, the check is not")
        runs: set = set()
        for k, gid, _i, rest, line, _t in gate_invocations(text):
            for w in rest:
                w = w.replace("\\", "/")
                f = next((by_file[x] for x in (w, w[2:] if w.startswith("./") else w) if x in by_file), None)
                if f and k != "skip":
                    runs.add(f)
                    if f not in spec.get("nested", []):
                        probs.append(f"MANIFEST {d}: {spec['file']}:{line} `gate {gid}` runs the driver {f}, which is "
                                     f"not declared in drivers[{d!r}].nested -- its gates would not be required")
        for n in spec.get("nested", []):
            if n not in runs:
                probs.append(f"MANIFEST {d}: declares nested driver {n}, but no `gate` line of {spec['file']} runs "
                             f"{m['drivers'][n]['file']} -- the nested driver's gates would never run")
    return probs


try:
    SKIP_OK: dict[tuple[str, str], dict[str, dict]] = _skip_ok_view(load_manifest(REPO))
except ManifestError:
    SKIP_OK = {}


def param_instances(root: Path, key: tuple, python: str | None = None) -> list[str]:
    """The REGISTERED instance set of a PARAMETRIZED row -- the ONE authority's output (the same argv the driver runs
    into its loop list). Raises Prereq when it cannot be derived (the verifier fails closed on that)."""
    spec = PARAMETRIZED[key]
    try:
        r = subprocess.run([python or sys.executable, *spec["source"]], cwd=str(root), capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Prereq(f"the instance set of {key} could not be read ({e})")
    out = r.stdout.decode("utf-8", "replace")
    if r.returncode != 0 or "\r" in out:
        raise Prereq(f"the instance set of {key} could not be read: `{' '.join(spec['source'])}` exited {r.returncode}"
                     f"{' (CR bytes)' if chr(13) in out else ''}")
    return sorted(set(out.split()))


def param_key_of_site(site: str) -> str | None:
    """The EP key of the driver FILE a site is in (PARAMETRIZED is keyed by the file's own driver)."""
    f = site.rpartition(":")[0]
    return next((d for d, rel in EP.items() if rel == f), None)


# ADVISORY terminals (opus r8 B-3 a): lines whose exit status is DISCARDED by design (`|| true`), so the fault drill
# does not fault them as gates. Non-vacuous by R9: an advisory terminal must be EXEMPT (documented), must not be a
# file of any registered row nor matched by any registered command (an advisory line can never contribute a gate),
# and EVERY invocation site the resolver finds must discard its status on the logical line -- a live-status invocation
# is RED, a stale entry is RED.
ADVISORY_TERMINALS: dict[str, str] = {
    "tools/evidence/lint.py": "pre-push's reviewer aid over the pushed range (`|| true`, req 8.2): it never blocks; the "
                              "validator (evidence-gate row) is the guarantee",
}
_ADVISORY_DISCARD = re.compile(r"\|\|\s*(?:true|:)(?:\s|$)")


def _logical_line_at(text: str, lineno: int) -> str:
    """The backslash-continued logical shell line that contains physical line `lineno` (1-based)."""
    lines = text.splitlines()
    i = e = lineno - 1
    if not (0 <= i < len(lines)):
        return ""
    while i > 0 and lines[i - 1].rstrip().endswith("\\"):
        i -= 1
    while e + 1 < len(lines) and lines[e].rstrip().endswith("\\"):
        e += 1
    return " ".join(ln.rstrip()[:-1] if ln.rstrip().endswith("\\") else ln for ln in lines[i:e + 1])


def advisory_problems(root: Path, res, gates: list[dict], exempt: dict, advisory: dict | None = None,
                      kind: str = "dev") -> list[str]:
    """R9 (opus r8 B-3 a): the advisory classification can never make a gate advisory. See ADVISORY_TERMINALS."""
    advisory = ADVISORY_TERMINALS if advisory is None else advisory
    probs: list[str] = []
    reg_files = {f for g in gates for f in g["files"]}
    reg_cmds = [c for g in gates for c in ((g["cmd"],) if isinstance(g["cmd"], str) else tuple(g["cmd"].values()))]
    for key, why in sorted(advisory.items()):
        if not why:
            probs.append(f"R9 advisory terminal {key} has no reason")
        if key not in exempt:
            probs.append(f"R9 advisory terminal {key} is not EXEMPT -- an advisory line must be documented as a non-gate")
        if key in reg_files or any(rc in key for rc in reg_cmds):
            probs.append(f"R9 advisory terminal {key} is a REGISTERED gate file / command -- a registered gate can never "
                         f"be advisory (drop the ADVISORY_TERMINALS entry or the registry row)")
        t = res.terminals.get(key)
        if t is None:
            if kind == "dev":
                probs.append(f"R9 stale ADVISORY_TERMINALS entry {key}: no driver invokes it -- drop it")
            continue
        for d, sites in sorted(t.get("sites_by_driver", {}).items()):
            for site, _cmdline, _cond, _dead in sites:
                file, _, ln = site.rpartition(":")
                text = (root / file).read_text(encoding="utf-8", errors="replace") if (root / file).is_file() else ""
                logical = _logical_line_at(text, int(ln)) if ln.isdigit() else ""
                if not _ADVISORY_DISCARD.search(logical):
                    probs.append(f"R9 advisory terminal {key} is invoked at {site} (driver {d}) with its exit status LIVE "
                                 f"(`{logical.strip()[:100]}`) -- an advisory line must discard its status (`|| true`); a "
                                 f"live-status line is a gate and must be registered with a paired control")
    return probs
# Irreversible steps a shell driver may run ONLY through `gate_publish` (R8): (first word, a word that must follow).
PUBLISH_VERBS = (("git", "push"), ("npm", "publish"), ("gh", "release"), ("twine", "upload"), ("cargo", "publish"),
                 ("pip", "upload"))
# Names only scripts/gate_lib.sh may use: a driver text that spells one could forge or read receipts, or mint /
# consume a run-context handoff (R8; opus r8 class 1: the context is unexported `_GATE_*` state + a `GATE_RUN_CTX` token).
# opus r10 N-3: the VARIABLE names are not listed here -- every identifier in the run-context namespace (gate_receipts
# CTX_NS, parsed from gate_lib.sh's ONE `_gate_ns_re` line: `GATE_*` and `_GATE_*`, any added later) is private; only
# the library's private FUNCTIONS are named.
RECEIPT_PRIVATE = ("_gate_write", "_gate_new", "_gate_mint", "_gate_consume")
_SH_IDENT = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z_][A-Za-z0-9_]*")
# `set -a` / `set -o allexport` (every later assignment -- the runner's `_GATE_*` state and `_gate_run`'s locals --
# would be EXPORTED to the gated children) and a `${!prefix@}` / `${!prefix*}` name expansion over the namespace
_SH_ALLEXPORT = re.compile(r"(?<![A-Za-z0-9_-])set\s+(?:-[A-Za-z]*a[A-Za-z]*\b|-o\s+allexport\b)")
_SH_NAME_EXPANSION = re.compile(r"\$\{!([A-Za-z_][A-Za-z0-9_]*)[@*]\}")


def receipt_private_hits(code_lines: list[str]) -> list[str]:
    """What a DRIVER's executable lines spell that only scripts/gate_lib.sh may: a run-context NAMESPACE identifier
    (decided by CTX_NS, the ONE definition -- no second list), a private library function, `set -a`/`allexport`, or a
    `${!prefix@}` expansion that can enumerate the namespace."""
    import gate_receipts as _rcp
    hits: list[str] = []
    for ln in code_lines:
        hits += [w for w in _SH_IDENT.findall(ln) if _rcp.in_ctx_ns(w) or w in RECEIPT_PRIVATE]
        hits += [m.group(0) for m in _SH_ALLEXPORT.finditer(ln)]
        hits += [m.group(0) for m in _SH_NAME_EXPANSION.finditer(ln)
                 if any(p.startswith(m.group(1)) for p in ("GATE_", "_GATE_"))]
    return list(dict.fromkeys(hits))


# ------------------------------------------------------------------------------------------ helpers
_SH_PROSE = re.compile(r"^(?:echo|printf|banner|die|:)\b")
_HEREDOC = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?")


def _py_docstring_lines(text: str) -> set[int]:
    """1-based line numbers occupied by docstrings / bare string statements (prose, not code)."""
    import ast
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    lines: set[int] = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            lines.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    return lines


def _shell_hits(text: str, needle: str) -> list[str]:
    """The COMMANDS of a shell text (the tokenizer's, incl. those in `$(...)`) whose argv carries `needle` and whose
    leading word (after `VAR=v` prefixes) is not prose (echo/printf/banner/die/:) -- each command's own text."""
    out = []
    for c in _flat_cmds(text):
        w = [x[1] for x in c.words]
        while w and _ASSIGN.match(w[0]) and not w[0].startswith("="):
            w = w[1:]
        if w and not _SH_PROSE.match(w[0]) and needle in " ".join(w):
            out.append(_logical_line_at(text, c.line))          # the WHOLE logical line: its `|| true` tail is linted
    return out


def _code_lines(text: str, path: str) -> list[str]:
    """EXECUTABLE lines only (fable r2 #7): a gate named in a comment, a Python docstring / bare string,
    a shell echo/printf/banner/die message, or a heredoc body does NOT count as running it."""
    out = []
    doc = _py_docstring_lines(text) if path.endswith(".py") else set()
    heredoc_end = None
    for i, ln in enumerate(text.splitlines(), start=1):
        s = ln.strip()
        if heredoc_end is not None:
            if s == heredoc_end:
                heredoc_end = None
            continue
        if not s or s.startswith("#") or (path.endswith((".mjs", ".js")) and s.startswith("//")) or i in doc:
            continue
        if path.endswith(".sh"):
            # (#498/#482 r13) a comment/prose FILTER only (OWNS narrowing lint, drill line extraction): no rule
            # credits a raw shell line as RUNNING a gate any more -- wiring is the `gate <id>` COMMAND WORD
            # (gate_invocations + the declared manifest), so prose can neither satisfy nor hide a gate
            if _SH_PROSE.match(s):
                continue
            m = _HEREDOC.search(s)
            if m:
                heredoc_end = m.group(1)
        out.append(ln)
    return out


# release.yml jobs that are advisory BY DESIGN (v0.2.5: the node-free acceptance legs and their evidence
# assembly are `continue-on-error`; R-BA is not consumed by npm-publish -- see the `wheel-acceptance` row and
# require_ci_success/lint_release_workflows). A gate step in any OTHER job must not be neutered.
ADVISORY_JOBS = frozenset({"node-free-acceptance", "node-free-evidence"})


def _is_false(v) -> bool:
    return str(v if v is not None else "").strip().lower() in ("false", "${{ false }}")


# A step `if:` under which the step still runs whenever its job does. Any other condition can skip the step while the job
# ends green, and require_ci_success.py reads the conclusions of JOBS: a skipped job is refused there, a skipped step is
# invisible. So a gate step carries no other condition unless COND_OK allows it (cond text, reason).
_STEP_RUNS = frozenset({"", "true", "always()", "!cancelled()", "success()"})
# Shells GitHub runs so that a failing command fails the step (`bash` is `bash -eo pipefail`, no shell is `bash -e`, `sh` is `sh -e`).
_STEP_SHELLS = frozenset({None, "bash", "sh", "pwsh"})


def _step_cond(v) -> str:
    s = "true" if v is True else str(v if v is not None else "").strip()      # an unquoted `if: true` is a YAML bool
    m = re.fullmatch(r"\$\{\{(.*)\}\}", s, re.S)
    return (m.group(1) if m else s).strip()


# ... or under this one: a check that runs also after another check failed, because it needs only the named earlier steps.
_AFTER_SETUP = re.compile(r"!cancelled\(\)((?: && steps\.[\w-]+\.outcome == 'success')+)")


def step_waits_for(cond) -> list[str]:
    """The ids of the steps an _AFTER_SETUP condition names; [] for any other condition."""
    m = _AFTER_SETUP.fullmatch(_step_cond(cond))
    return re.findall(r"steps\.([\w-]+)\.", m.group(1)) if m else []


def runs_or_job_is_red(job: dict, step: dict) -> bool:
    """Can `step` be skipped only in a job that is red anyway? Under _STEP_RUNS it is skipped after a failed step or in a
    cancelled run; under _AFTER_SETUP when a named step did not succeed, so that step must be there, once and earlier (an
    id nobody has never succeeds: the step would be skipped in silence), and be skippable only in the same way."""
    if _step_cond(step.get("if")) in _STEP_RUNS:
        return True
    ids, steps = step_waits_for(step.get("if")), job.get("steps") or []
    at = next(i for i, s in enumerate(steps) if s is step)
    named = [[(i, s) for i, s in enumerate(steps) if (s or {}).get("id") == k] for k in ids]
    return bool(ids) and all(len(n) == 1 and n[0][0] < at and not n[0][1].get("continue-on-error")
                             and runs_or_job_is_red(job, n[0][1]) for n in named)


def _yaml_gate_steps(text: str, cmd: str, allowed=(), used: set | None = None) -> tuple[list[str], list[str], list[str]]:
    """For a workflow entrypoint: every step that RUNS `cmd` -- in its `run:` OR in an `env:` / `with:` value
    (e.g. a CIBW_TEST_COMMAND), step- or job-level (opus r3 S7) -- split into (live, neutered, advisory).
    neutered = `continue-on-error` at step or job level, `if: false` at job level, a step `if:` runs_or_job_is_red refuses (and
    outside `allowed`) or a shell outside _STEP_SHELLS (the YAML shapes of `|| true`);
    advisory = a step in an ADVISORY_JOBS job (advisory by design, never counted as the gate running)."""
    import yaml
    live, neutered, advisory = [], [], []
    doc = yaml.safe_load(text) or {}
    for jname, job in (doc.get("jobs") or {}).items():
        job = job or {}
        job_neuter = [k for k in ("continue-on-error",) if job.get(k) not in (None, False, "false")]
        if _is_false(job.get("if")):
            job_neuter.append("if: false")
        shell_of = lambda d: ((d.get("defaults") or {}).get("run") or {}).get("shell")  # noqa: E731
        jenv = " ".join(str(v) for v in (job.get("env") or {}).values())
        for st in job.get("steps") or []:
            st = st or {}
            blob = " ".join([str(st.get("run") or ""), jenv] +
                            [str(v) for key in ("env", "with") for v in (st.get(key) or {}).values()])
            if cmd not in blob:
                continue
            label = f"job {jname} step {st.get('name', '?')!r}"
            if jname in ADVISORY_JOBS:
                advisory.append(label)
                continue
            bad = list(job_neuter)
            if st.get("continue-on-error") not in (None, False, "false"):
                bad.append("continue-on-error")
            cond = _step_cond(st.get("if"))
            if cond in allowed:
                (used if used is not None else set()).add(cond)
            elif not runs_or_job_is_red(job, st):
                bad.append(f"if: {cond}")
            shell = st.get("shell") or shell_of(job) or shell_of(doc)
            if shell not in _STEP_SHELLS:
                bad.append(f"shell: {shell}")
            (neutered if bad else live).append(f"{label}: {', '.join(bad)}" if bad else label)
    return live, neutered, advisory


def _yaml_step_neuters(text: str, cmd: str) -> list[str]:
    return _yaml_gate_steps(text, cmd)[1]


def _cmd_variants(g: dict) -> list[str]:
    """Every static command spelling of a row (one string, or one per entrypoint)."""
    return [g["cmd"]] if isinstance(g["cmd"], str) else list(dict.fromkeys(g["cmd"].values()))


def _gate_cmd(g: dict, ep: str) -> str:
    return g["cmd"][ep] if isinstance(g["cmd"], dict) else g["cmd"]


SKIP_LIST = "tests/pythscribe/skip_allowlist.json"


def release_machine_units(text: str | None) -> set[str]:
    """The tests scripts/release_machine_units.py runs, RED unless each one passed: such a test may skip on a host that
    lacks its input and still be a control, because it has a run in which it cannot."""
    plats = json.loads(text)["platforms"] if text else {}
    return {e["nodeid"] for rows in plats.values() for e in rows if e.get("release_machine") is True}


# A control that can SKIP (plain pytest.skip / unittest skipTest / a skip or xfail marker) can be
# "satisfied" without ever running -- fable r1 #10. `gate(...)` from conftest is allowed: under
# PYTHSCRIBE_REQUIRE_ORACLE=1 (the pip gate) a missing prerequisite FAILS instead of skipping.
_SKIP_RE = re.compile(r"pytest\.skip\(|\.skipTest\(|pytest\.mark\.(?:skip|skipif|xfail)|expectedFailure|pytest\.xfail\(")
_ASSERT_RE = re.compile(r"\bassert\b|assertRaises|assertEqual|assertTrue|assertFalse|pytest\.raises|pytest\.fail")


def _decorators(text: str, fn: str) -> str:
    """The decorator lines directly above `def fn(` plus any module-level `pytestmark`."""
    m = re.search(rf"^[ \t]*def {re.escape(fn)}\(", text, re.M)
    if not m:
        return ""
    decos = []
    for ln in reversed(text[:m.start()].splitlines()):
        st = ln.strip()
        if st.startswith("@"):
            decos.append(ln)
        elif st == "" or st.startswith("#"):
            continue
        else:
            break
    return "\n".join(decos + re.findall(r"^pytestmark\s*=.*$", text, re.M))


def _test_fn_body(text: str, fn: str) -> str | None:
    m = re.search(rf"^(?P<ind>[ \t]*)def {re.escape(fn)}\(", text, re.M)
    if not m:
        return None
    ind = len(m.group("ind"))
    lines = text[m.start():].splitlines()
    body = [lines[0]]
    for ln in lines[1:]:
        if ln.strip() and (len(ln) - len(ln.lstrip())) <= ind and not ln.lstrip().startswith((")", "]", "#")):
            break
        body.append(ln)
    return "\n".join(body)


_STATUS_PREFIXES = ("cond-of:", "fn:", "lhs:", "grp-lhs:", "brace:")
_STATUS_EXACT = ("!", "bg:&", "set +e")


def _is_status_cond(x: str) -> bool:
    return x in _STATUS_EXACT or x.startswith(_STATUS_PREFIXES)


def _fail_closed_handler(h, flat: list, j: int, text: str) -> bool:
    """`|| <handler>` binds the gate's failure only if the handler FAILS THE SCRIPT: `die ...` / `fail ...` (defined in
    this file with a non-zero `exit`), `exit N` / `return N` with a literal non-zero N, or a `{ ...; exit N; }` group."""
    w = [x[1] for x in h.words]
    if not w:
        return False
    if w[0] in ("exit", "return"):
        return len(w) > 1 and w[1].isdigit() and int(w[1]) != 0
    if w[0] in ("die", "fail"):
        return bool(re.search(rf"(?m)^[ \t]*(?:function[ \t]+)?{w[0]}[ \t]*\(\)[ \t]*\{{[^}}]*\bexit[ \t]+[1-9]", text))
    grp = next((x for x in h.conds if x.startswith("brace:")), None)
    if grp:                                                        # `|| { echo ...; exit 1; }`
        for k in range(j, len(flat)):
            if grp not in flat[k].conds:
                break
            kw = [x[1] for x in flat[k].words]
            if kw[:1] == ["exit"] and len(kw) > 1 and kw[1].isdigit() and int(kw[1]) != 0:
                return True
    return False


def _status_problems(c, flat: list, i: int, text: str, allowed: dict) -> list[str]:
    out = []
    conds = [x for x in c.conds if x not in allowed]
    for x in conds:
        if x == "!":
            out.append("negated with `!`")
        elif x.startswith("cond-of:"):
            out.append(f"used as an `{x[8:]}` CONDITION (a failure selects a branch instead of stopping)")
        elif x == "bg:&":
            out.append("backgrounded with `&` (its exit status is discarded)")
        elif x == "set +e":
            out.append("inside a `set +e` region")
        elif x.startswith("fn:"):
            out.append(f"inside the body of {x[3:]}() (a function is called conditionally, later, or never)")
        elif x == "lhs:&&":
            out.append("the LEFT side of `&&` (a failing left side does not stop the script)")
        elif x == "lhs:|" and "pipefail" not in text:
            out.append("the LEFT side of a pipe in a file without `set -o pipefail`")
        elif x.startswith("grp-lhs:") and "lhs:||" not in c.conds:
            out.append(f"a non-last command of a `( ... ) {x[8:]}` group (set -e is suppressed there) without its own `|| die`")
        elif x == "grp-tail:||":                                       # the group's status: its handler must fail
            h = next((flat[j] for j in range(i + 1, len(flat)) if "||:( ... )" in flat[j].conds), None)
            if h is None or not _fail_closed_handler(h, flat, flat.index(h), text):
                out.append(f"its group's `( ... ) || {(h.text[:40] if h else '?')}` handler does not fail the script "
                           f"(allowed: die / fail / exit N / {{ ...; exit N; }})")
    if "lhs:||" in c.conds:
        h = next((flat[j] for j in range(i + 1, len(flat)) if any(x.startswith("||:") for x in flat[j].conds)), None)
        if h is None or not _fail_closed_handler(h, flat, flat.index(h) if h else 0, text):
            out.append(f"its `|| {(h.text[:40] if h else '?')}` handler does not fail the script (allowed: die / fail / exit N / return N / {{ ...; exit N; }})")
    return out


def _and_list_fails_its_shell(events: list, k: int) -> bool:
    """Command k is left of `&&`. `set -e` does not stop there, but the list's status is the status of the shell it ends:
    true when only `&&` follows up to the end of the step, or of the `( ... )` that encloses it."""
    while events[k][0] == "cmd" and "lhs:&&" in events[k][1].conds:
        if any(x != "lhs:&&" and not x.startswith("&&:") for x in events[k][1].conds) or events[k][1].loops:
            return False
        k += 1
    if events[k][0] != "cmd" or any(not x.startswith("&&:") for x in events[k][1].conds) or events[k][1].loops:
        return False
    return k + 1 == len(events) or events[k + 1][0] == "pop"


def _step_shells(step: dict, job: dict, doc: dict) -> set[str]:
    """The shells a `run:` step gets: the one it names, or each runner's default (PowerShell on Windows, else `bash -e`)."""
    named = next((s for d in (step, *(((x.get("defaults") or {}).get("run") or {}) for x in (job, doc))) if (s := d.get("shell"))), None)
    if named:
        return {str(named)}
    matrix = (job.get("strategy") or {}).get("matrix")
    runners = f"{job.get('runs-on')} {matrix if 'matrix.' in str(job.get('runs-on')) else ''}"
    systems = {name for name, label in (("Linux", "ubuntu"), ("macOS", "macos"), ("Windows", "windows")) if label in runners} or {"Linux"}
    only = re.fullmatch(r"runner\.os (==|!=) '(\w+)'", _step_cond(step.get("if")))
    if only:
        systems &= {only[2]} if only[1] == "==" else systems - {only[2]}
    return {"pwsh" if s == "Windows" else "default" for s in systems}


def step_status_problems(run: str, shells: set[str]) -> list[tuple[str, str]]:
    """(command, why) for every command of a workflow step whose failure would not fail the step. GitHub reads ONE exit
    code per step, so this is asked of every command, not only of the one that is a registered gate."""
    out: list[tuple[str, str]] = []
    if "pwsh" in shells:
        cmds = [c.strip() for ln in run.splitlines() if not ln.strip().startswith("#") for c in ln.split(";") if c.strip()]
        out += [(c, "under PowerShell only the last command's exit code is the step's") for c in cmds[:-1]]
    if shells <= {"pwsh"}:
        return out
    events = _sh_events(run)[0]
    top = {id(ev[1]): k for k, ev in enumerate(events) if ev[0] == "cmd"}
    flat = _flat_cmds(run, events)
    # `shell: bash` is `bash -eo pipefail`; the default shell is `bash -e`
    text = run + ("\nset -o pipefail" if "bash" in shells and "default" not in shells else "")
    # the status of a whole `( ... )`, `{ ... }`, loop or branch: the events carry it for `( ... )` before && || & only
    toks = _sh_tokens(run)
    for a, b in zip(toks, toks[1:]):
        compound = a[1] in ("}", "done", "fi", "esac") if a[0] == "W" and not a[3] else a[:2] == ("O", ")")
        if compound and b[0] == "O" and (b[1] in ("|", "|&") and "pipefail" not in text or b[1] in ("&&", "||", "&") and a[1] != ")"):
            out.append((f"{a[1]} {b[1]}", f"a whole `... {a[1]}` stands left of `{b[1]}`"))
    for i, c in enumerate(flat):
        if not c.words:
            continue
        k = top.get(id(c))
        bound = {"lhs:&&"} if "lhs:&&" in c.conds and k is not None and _and_list_fails_its_shell(events, k) else set()
        why = _status_problems(c, flat, i, text, bound)
        w = [x[1] for x in c.words]
        if w[0] == "trap" or w[0] == "exit" and w[1:2] in ([], ["0"]) and i + 1 < len(flat):
            why.append(f"`{w[0]}` can end the step green before its last command")
        if why:
            out.append((c.text, "; ".join(why)))
    return out


def workflow_status_problems(doc: dict) -> list[tuple[str, str, str, str]]:
    """(job, step, command, why) over every `run:` step of a (parsed) workflow."""
    return [(jname, str(st.get("name") or st["run"]), cmd, why)
            for jname, job in (doc.get("jobs") or {}).items() for st in (job or {}).get("steps") or [] if (st or {}).get("run")
            for cmd, why in step_status_problems(str(st["run"]), _step_shells(st, job, doc))]


def step_status_rule(name: str, doc: dict, step_ok: dict) -> list[str]:
    """R2 STEP for one (parsed) workflow file: the commands whose failure would not fail their step, less the listed ones."""
    named: dict[str, set[str]] = {}
    probs = []
    for jname, step, cmd, why in workflow_status_problems(doc):
        named.setdefault(step, set()).add(cmd)
        if cmd not in step_ok.get((name, step), {}):
            probs.append(f"R2 STEP {name} job {jname} step {step!r}: the failure of `{cmd[:120]}` would not fail the step ({why})")
    steps = {str((st or {}).get("name")) for job in (doc.get("jobs") or {}).values() for st in (job or {}).get("steps") or []}
    probs += [f"R2 STEP stale STEP_STATUS_OK ({name}, {step!r}): {cmd!r} is not absorbed there -- drop it"
              for (wf, step), cmds in step_ok.items() if wf == name and step in steps for cmd in cmds if cmd not in named.get(step, ())]
    return probs


def _yaml_run_bodies(text: str) -> list[str]:
    import yaml
    out = []
    for job in ((yaml.safe_load(text) or {}).get("jobs") or {}).values():
        for st in (job or {}).get("steps") or []:
            if (st or {}).get("run"):
                out.append(str(st["run"]))
    return out


def tree_kind(root: Path) -> str:
    return "dev" if (root / "scripts" / "make-public-snapshot.sh").is_file() else "public"


# ------------------------------------------------------------------------------------------ check
def _runtime_needle(g: dict) -> str:
    return g.get("needle") or (g["cmd"] if isinstance(g["cmd"], str) else "")


def rides_problems(root: Path, gates: list[dict]) -> list[str]:
    """R2 RIDES -- the ONE validation of the `rides` field (see `_gate`). A rider is covered by its host's gate line
    only if that line really runs it: the same driver(s), the same runtime argv needle, every rider file under a host
    file; and only if it has no gate line of its own (a declared manifest site would make `rides` false)."""
    by_id = {g["id"]: g for g in gates}
    probs: list[str] = []
    declared: set[str] = set()
    try:
        m = load_manifest(root)
        declared = ({s["gate"] for spec in m["drivers"].values() for s in spec.get("sites", [])}
                    | {gid for spec in m["drivers"].values() for gid in spec.get("gates", [])})
    except ManifestError:
        pass                                   # no manifest in this tree: manifest_problems reports that, not this rule
    for g in gates:
        host_id = g.get("rides")
        if not host_id:
            continue
        gid = g["id"]
        host = by_id.get(host_id)
        if host is None:
            probs.append(f"R2 RIDES {gid}: rides {host_id!r}, which is not a registered gate")
            continue
        if host.get("rides"):
            probs.append(f"R2 RIDES {gid}: its host {host_id!r} itself rides {host['rides']!r} (no chained rides)")
        extra = sorted(set(g["entrypoints"]) - set(host["entrypoints"]))
        if extra:
            probs.append(f"R2 RIDES {gid}: entrypoint(s) {extra} are not its host {host_id!r}'s -- the host line "
                         f"cannot run it there")
        if _runtime_needle(g) != _runtime_needle(host):
            probs.append(f"R2 RIDES {gid}: runtime needle {_runtime_needle(g)!r} differs from its host {host_id!r}'s "
                         f"{_runtime_needle(host)!r} -- faulting the host line would not fault this row")
        hf = [f.rstrip("/") for f in host["files"]]
        outside = [f for f in g["files"] if not any(f == h or f.startswith(h + "/") for h in hf)]
        if outside:
            probs.append(f"R2 RIDES {gid}: file(s) {outside} are not under its host {host_id!r}'s files "
                         f"{host['files']} -- the host line does not run them")
        if gid in declared:
            probs.append(f"R2 RIDES {gid}: it has its OWN declared manifest site -- drop `rides` (it is drilled directly)")
    return probs


def check(root: Path = REPO, tree: str = "auto", gates: list[dict] | None = None,
          drills: dict | None = None, exempt: dict | None = None, ceiling: int | None = None,
          lean_ep: str = "scripts/lean_gate.sh", local_ceiling: int | None = -1,
          invoked_eps: tuple | None = None, unresolved_ok: dict | None = None,
          cond_ok: dict | None = None, exit_ok: dict | None = None, driver_skips: dict | None = None,
          driver_eps: dict | None = None, receipts: bool | None = None, skip_ok: dict | None = None,
          argv_interp: dict | None = None, advisory: dict | None = None, tails: dict | None = None,
          step_ok: dict | None = None) -> list[str]:
    run_r7 = driver_skips is not None or gates is None        # R7 runs on the REAL registry, or when a test opts in
    real_registry = gates is None                              # (r8) the stale arms of the r8 tables run on it
    run_r8 = (gates is None) if receipts is None else receipts   # R8 (receipt wiring): real registry, or opted in
    skip_ok = SKIP_OK if skip_ok is None else skip_ok
    gates = GATES if gates is None else gates
    drills = DRILLS if drills is None else drills
    exempt = EXEMPT if exempt is None else exempt
    ceiling = WAIVER_CEILING if ceiling is None else ceiling
    local_ceiling = LOCAL_WAIVER_CEILING if local_ceiling == -1 else local_ceiling
    kind = tree_kind(root) if tree == "auto" else tree
    probs: list[str] = []
    cache: dict[str, str | None] = {}

    def read(rel: str) -> str | None:
        if rel not in cache:
            p = root / rel
            cache[rel] = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None
        return cache[rel]

    def present(rel: str) -> bool:
        return (root / rel).exists()

    cond_ok = COND_OK if cond_ok is None else cond_ok
    cond_used: set = set()
    ids = [g["id"] for g in gates]
    for d in sorted({i for i in ids if ids.count(i) > 1}):
        probs.append(f"R1 duplicate gate id {d!r}")
    probs += rides_problems(root, gates)
    waived = 0
    for g in gates:
        gid, dev_gate = g["id"], g["scope"] == "dev"
        active = not (dev_gate and kind == "public")
        # R4 scope
        for f in g["files"]:
            if kind == "dev" or not dev_gate:
                if not present(f):
                    probs.append(f"R4 [{gid}] gate file {f} is MISSING from the {kind} tree (a deleted gate is RED)")
            elif present(f):
                probs.append(f"R4 [{gid}] dev-only gate file {f} is PRESENT in a public tree (scrub leak)")
            # opus r7 B-1: the row's scope is BOUND to the ONE scrub authority (the parsed strip set), so "absent on
            # the public tree" can only mean "stripped" for a declared path
            if kind == "dev":
                if dev_gate and not stripped(root, f, "dev"):
                    probs.append(f"R4 [{gid}] scope=dev but {SCRUB_SCRIPT} does NOT strip {f} -- the row's scope and "
                                 f"the scrub disagree (fix one)")
                elif not dev_gate and stripped(root, f, "dev"):
                    probs.append(f"R4 [{gid}] scope=public but {SCRUB_SCRIPT} STRIPS {f} -- the gate would be absent "
                                 f"from the public tree (declare scope=dev, or stop stripping it)")
        if not active:
            continue
        # R1 pairing
        if g["waiver"]:
            waived += 1
            if not (g["waiver"].get("reason") and g["waiver"].get("followup")):
                probs.append(f"R1 [{gid}] waiver without a reason + follow-up")
            if g["controls"]:
                probs.append(f"R1 [{gid}] both waived and paired -- drop the waiver")
        elif not g["controls"]:
            probs.append(f"R1 [{gid}] UNPAIRED gate: no negative control and no waiver (an unpaired gate is a blocker)")
        for c in g["controls"]:
            if c[0] == "test":
                path, _, fn = c[1].partition("::")
                if kind == "public" and stripped(root, path, kind):
                    continue
                text = read(path)
                body = _test_fn_body(text, fn) if text is not None else None
                if text is None:
                    probs.append(f"R1 [{gid}] control test file {path} missing")
                elif body is None:
                    probs.append(f"R1 [{gid}] control test fn {fn} not found in {path}")
                elif not _ASSERT_RE.search(body):
                    probs.append(f"R1 [{gid}] control test {fn} contains no assertion -- a control must assert RED")
                elif (_SKIP_RE.search(body) or _SKIP_RE.search(_decorators(text, fn))) \
                        and c[1] not in release_machine_units(read(SKIP_LIST)):
                    probs.append(f"R1 [{gid}] control test {fn} can SKIP (pytest.skip/skipTest/skip|xfail marker) "
                                 f"-- a skippable control is not a control; use conftest.gate() or pair it differently")
            elif c[0] == "selftest":
                for ep in g["entrypoints"]:
                    rel = EP[ep]
                    if kind == "public" and stripped(root, rel, kind):
                        continue
                    text = read(rel)
                    ran = text is not None and bool(_shell_hits(text, c[1]) if ep in SHELL_EPS else
                                                    [ln for ln in _code_lines(text, rel) if c[1] in ln])
                    if not ran:
                        probs.append(f"R1 [{gid}] self-test `{c[1]}` is not run by entrypoint {rel}")
            elif c[0] == "drill":
                if c[1] not in drills:
                    probs.append(f"R1 [{gid}] control drill {c[1]!r} is not defined")
            elif c[0] == "subsumed":
                target = next((x for x in gates if x["id"] == c[1]), None)
                if target is None or not target["controls"] or target["waiver"]:
                    probs.append(f"R1 [{gid}] claims to be subsumed by {c[1]!r}, which is not a registered PAIRED gate")
            elif c[0] == "builtin":
                # opus r3 N4: the marker must sit on an EXECUTABLE line (a comment/docstring mention is not
                # a control that runs)
                text = read(c[1])
                if text is None or not any(c[2] in ln for ln in _code_lines(text, c[1])):
                    probs.append(f"R1 [{gid}] built-in control marker {c[2]!r} absent from {c[1]} "
                                 f"(or only in a comment/docstring)")
            else:
                probs.append(f"R1 [{gid}] unknown control kind {c[0]!r}")
        # R2 wiring + narrowing
        for ep in g["entrypoints"]:
            rel = EP.get(ep)
            if rel is None:
                probs.append(f"R2 [{gid}] unknown entrypoint {ep!r}")
                continue
            if kind == "public" and stripped(root, rel, kind):
                continue
            text = read(rel)
            if text is None:
                probs.append(f"R2 [{gid}] entrypoint file {rel} missing")
                continue
            cmd = _gate_cmd(g, ep)
            if ep in SHELL_EPS:
                # (#498/#482 r13, codex r12 B-1) a shell driver runs a gate only as an executed COMMAND: the hit is a
                # command (the tokenizer's, `VAR=v` prefixes kept for the narrowing lint) whose argv carries the gate
                # command and whose leading word is not prose -- an echo / quoted string carrying the command text is
                # an ARGUMENT of a prose command and can never stand in for it (R8 + the manifest then require the
                # command to be the declared `gate <id>` line)
                hits = _shell_hits(text, cmd)
            else:
                hits = [ln for ln in _code_lines(text, rel) if cmd in ln]
            if not hits:
                probs.append(f"R2 [{gid}] entrypoint {rel} does NOT run `{cmd}` (claimed, not wired"
                             + (f": no `gate {gid} ... {cmd}` command" if ep in SHELL_EPS else "") + ")")
            for ln in hits:
                for tok in (*FORBID_GLOBAL, *g["forbid"]):
                    if tok in ln:
                        probs.append(f"R2 [{gid}] entrypoint {rel} runs `{cmd}` with narrowing token "
                                     f"{tok!r}: {ln.strip()[:160]}")
            if rel.endswith((".yml", ".yaml")) and not g["advisory"]:
                step_conds: set = set()
                live, neutered, adv = _yaml_gate_steps(text, cmd, cond_ok.get((gid, ep), {}), step_conds)
                cond_used |= {(gid, ep, x) for x in step_conds}
                for n in neutered:
                    probs.append(f"R2 [{gid}] entrypoint {rel} runs `{cmd}` in a NEUTERED step ({n})")
                # opus r3 S7: at least ONE live (non-neutered, non-advisory-job) step must run a non-advisory
                # gate -- hits only in advisory jobs would leave it silently advisory-only.
                if hits and not live:
                    probs.append(f"R2 [{gid}] entrypoint {rel} runs `{cmd}` in NO live step (only advisory-job "
                                 f"{adv} / neutered steps) -- the gate is silently advisory there")
        # R2 COND (opus r4 S-2): in a SHELL entrypoint, a line that runs the gate must run it UNCONDITIONALLY -- not
        # nested in an if/elif/else/while/for/case body, nor on the right of an and-or list (`[ "$X" ] && gate`) --
        # unless every enclosing condition is one this gate is explicitly allowed (COND_OK, with its reason). A
        # conditional wrapper (`if [ "${TRUST:-0}" != 1 ]; then <gate>; fi`) is RED, whichever gate it wraps.
        # R2 STATUS (opus r5 B-1, the cheap STATIC lint; `inject` is the runtime authority): the gate line's EXIT
        # STATUS must be BOUND to the driver's -- top level (not a function body), not `!`-negated, not an
        # if/while/until condition, not backgrounded, not in a `set +e` region, not the left of `&&`, not a
        # non-last member of a `( ... ) ||` group without its own handler, and a `|| handler` must be die/fail/exit N.
        # Workflow `run:` bodies are shell too (GitHub runs them under `bash -e`), so they get the same lint.
        for ep in g["entrypoints"]:
            if ep not in SHELL_EPS and ep not in YAML_EPS:
                continue
            rel = EP[ep]
            text = read(rel)
            if text is None or (kind == "public" and stripped(root, rel, kind)):
                continue
            cmd = _gate_cmd(g, ep)
            allowed = cond_ok.get((gid, ep), {})
            for body in ([text] if ep in SHELL_EPS else _yaml_run_bodies(text)):
                flat = _flat_cmds(body)
                for i, c in enumerate(flat):
                    if cmd not in c.text or not c.words or _SH_PROSE.match(c.words[0][1]):
                        continue
                    cond_used |= {(gid, ep, x) for x in c.conds if x in allowed}
                    bad = [x for x in c.conds if x not in allowed and not _is_status_cond(x)]
                    if bad:
                        probs.append(f"R2 [{gid}] entrypoint {rel} runs `{cmd}` only CONDITIONALLY (under {bad}) -- a "
                                     f"gate line must run unconditionally (or its condition must be a reasoned COND_OK)")
                    unbound = _status_problems(c, flat, i, body, allowed)
                    if unbound:
                        probs.append(f"R2 [{gid}] entrypoint {rel} runs `{cmd}` with its EXIT STATUS UNBOUND ({'; '.join(unbound)}) "
                                     f"-- its failure could not fail the driver: {c.text[:120]}")
        # R2 OWNS (opus r4 S-1): every code line of the named entrypoint that matches the row's `owns` pattern
        # IS this gate and must run it un-narrowed -- `cargo test --lib` replacing `cargo test --workspace` in
        # release.sh is RED even though another line still carries the full command.
        for ep, pat in (g.get("owns") or {}).items():
            rel = EP[ep]
            text = read(rel)
            if text is None or (kind == "public" and stripped(root, rel, kind)):
                continue
            cmd = _gate_cmd(g, ep)
            for ln in _code_lines(text, rel):
                if re.search(pat, ln) and (cmd not in ln or any(t in ln for t in (*FORBID_GLOBAL, *g["forbid"]))):
                    probs.append(f"R2 [{gid}] entrypoint {rel} runs a NARROWED/unregistered variant of `{cmd}`: "
                                 f"{ln.strip()[:160]}")
        # R6 (#578) an EMPTY entrypoint list runs nowhere: UNWIRED, unless the row carries a CHECKED parent-run marker
        # (its cmd runs on a code line of the receipt runner every shell driver enters) or an explicit `unwired`
        # marker, which counts against WAIVER_CEILING. A marker on a WIRED row is stale.
        if not g["entrypoints"]:
            if g.get("parent_run"):
                lib = read(GATE_LIB)
                if lib is None or not any(c in ln for c in _cmd_variants(g) for ln in _code_lines(lib, GATE_LIB)):
                    probs.append(f"R6 [{gid}] claims parent_run, but {GATE_LIB} does not run `{g['cmd']}` on a code line "
                                 f"-- a parent-run marker is computed from the runner, never hand-assigned")
            elif g.get("unwired"):
                waived += 1
                if not (g["unwired"].get("until") and g["unwired"].get("followup")):
                    probs.append(f"R6 [{gid}] unwired marker without an `until` milestone + a follow-up issue")
            else:
                probs.append(f"R6 [{gid}] has NO entrypoint: it runs nowhere -- wire it, mark it parent_run (checked "
                             f"against {GATE_LIB}), or record `unwired={{until, followup}}` (counted against the ceiling)")
        elif g.get("parent_run") or g.get("unwired"):
            probs.append(f"R6 [{gid}] carries a parent_run/unwired marker but HAS entrypoints {g['entrypoints']} -- drop it")
        # R6 CI-only gate (fable r2 #8)
        if g["entrypoints"] and set(g["entrypoints"]) <= {"ci.yml"} and not g.get("local_waiver"):
            probs.append(f"R6 [{gid}] runs ONLY in ci.yml -- not a local release gate; wire it into release.sh "
                         f"(or lean_gate.sh) or record an explicit local_waiver")
    for (gid, ep), conds in sorted(cond_ok.items()):
        rel = EP.get(ep, "")
        if kind == "public" and stripped(root, rel, kind):
            continue
        for x in sorted(conds):
            if gid in ids and (gid, ep, x) not in cond_used:
                probs.append(f"R2 stale COND_OK ({gid}, {ep}): no line of {rel} runs the gate under {x!r} -- drop it")
    step_ok = (STEP_STATUS_OK if real_registry else {}) if step_ok is None else step_ok
    for wf in sorted((root / ".github" / "workflows").glob("*.yml")):
        import yaml
        probs += step_status_rule(wf.name, yaml.safe_load(read(wf.relative_to(root).as_posix())) or {}, step_ok)
    local_waived = sum(1 for g in gates if g.get("local_waiver"))
    if local_ceiling is not None and local_waived > local_ceiling:
        probs.append(f"R6 local_waiver count {local_waived} EXCEEDS LOCAL_WAIVER_CEILING={local_ceiling}")
    if waived > ceiling:
        probs.append(f"R1 waiver count {waived} EXCEEDS the ratchet WAIVER_CEILING={ceiling} -- a new unpaired "
                     f"gate was waived; pair it, or raise the ceiling in a reviewed change")
    # drills referenced exactly
    used = {c[1] for g in gates for c in g["controls"] if c[0] == "drill"}
    for d in sorted(set(drills) - used):
        probs.append(f"R1 drill {d!r} is defined but no gate uses it (orphan control)")
    # opus r3 S1: a drill that pins no SPECIFIC RED reason would accept a crash as its RED
    for d, dr in sorted(drills.items()):
        if not [e for e in ((dr.expect,) if isinstance(dr.expect, str) else dr.expect) if e]:
            probs.append(f"R1 drill {d!r} pins NO specific RED reason (expect) -- a crash would count as RED")
    # R3 FILE-based discovery (opus r3 B2): every executable script is registered, an entrypoint, or EXEMPT.
    registered = {f for g in gates for f in g["files"]}
    accepted = registered | set(EP.values())
    for rel, why in sorted(discover_scripts(root).items()):
        if rel not in accepted and rel not in exempt:
            probs.append(f"R3 UNREGISTERED executable script {rel} ({why}) is neither a registered gate file, a "
                         f"registry entrypoint, nor EXEMPT -- register it with a paired control (or an EXEMPT reason)")
    for rel in sorted(k for k in exempt if not k.startswith("run:")):
        if kind == "dev" and not (root / rel).exists():
            probs.append(f"R3 stale EXEMPT entry {rel}: the file is gone -- drop the exemption")
        elif rel in registered:
            probs.append(f"R3 {rel} is BOTH a registered gate file and EXEMPT -- drop the exemption")
    # R3b TRANSITIVE resolution (opus r4 B-1): every terminal the gate DRIVERS reach -- through any shell /
    # npm-script / module / node / find -exec / eval indirection -- is a registered gate (file or command) or
    # EXEMPT; anything unresolvable is RED unless it carries a matched, reasoned UNRESOLVED_OK waiver.
    reg_cmds = [c for g in gates for c in ((g["cmd"],) if isinstance(g["cmd"], str) else tuple(g["cmd"].values()))]
    # R2 EXIT (opus r6 B-1, static arm): no SUCCESS exit reachable before a shell driver's last gate line.
    exit_ok = EXIT_OK if exit_ok is None else exit_ok
    exit_used: set = set()
    for ep in SHELL_EPS:
        rel = EP[ep]
        text = read(rel)
        if text is None or (kind == "public" and stripped(root, rel, kind)):
            continue
        flat = _flat_cmds(text)
        gate_idx = [i for i, c in enumerate(flat)
                    if c.words and not _SH_PROSE.match(c.words[0][1]) and any(rc in c.text for rc in reg_cmds)]
        if not gate_idx:
            continue
        last = max(gate_idx)
        for i, c in enumerate(flat[:last]):
            w = [x[1] for x in c.words]
            # opus r7 B-2: `exec <cmd>` REPLACES the driver -- an EXIT trap does not run, the rest of the file never
            # does; `... || { echo skipped; exec true; }` is a success exit the r6 lint did not see. An exec of a
            # registered gate command is the gate running (not an exit).
            is_exec = w[:1] == ["exec"] and not any(rc in c.text for rc in reg_cmds)
            if not is_exec and (w[:1] not in (["exit"], ["return"]) or (len(w) > 1 and w[1].isdigit() and int(w[1]) != 0)):
                continue
            qual = f"{c.text} @ {' && '.join(c.conds)}" if c.conds else None
            hit = next((k for k in ((ep, c.text), (ep, qual)) if k[1] is not None and k in exit_ok), None)
            if hit is not None:
                exit_used.add(hit)
                continue
            probs.append(f"R2 {rel} line {c.line}: a SUCCESS exit `{c.text}` is reachable BEFORE the last gate line "
                         f"({flat[last].text[:70]!r}) -- the shape of a probe-conditioned skip (`probe || {{ echo skip; "
                         f"exit 0; }}`{' / `exec true`' if is_exec else ''}) that exits GREEN having run no gate; make it "
                         f"non-zero, or record a reasoned EXIT_OK entry")
    # (r8) the stale arm is a FULL-tree property, like R3 stale-EXEMPT / R7: on the scrubbed tree release.sh is
    # stripped, so its --recover entry would look unused merely because the file is gone
    for ep, t in sorted(set(exit_ok) - exit_used if kind == "dev" else ()):
        probs.append(f"R2 stale EXIT_OK ({ep}, {t!r}): no such early exit precedes the last gate line of {EP.get(ep)} -- drop it")
    res = resolve_invocations(root, invoked_eps)
    # R7 driver coverage (opus r6 S-2): every claimed entrypoint / opaque spawning sub-driver is drilled or skipped WITH
    # a reason (fail closed: an unlisted driver is RED).
    if run_r7:
        if driver_eps is None:
            import gate_fault_injection as _fi
            driver_eps = {d: EP[d] for d in _fi.DRIVERS}
        probs += driver_coverage_problems(res, gates, driver_eps, driver_skips, kind)
    # opus r7 B-1: an invocation guarded on the script's EXISTENCE (`if [ -f scripts/x.py ]; then python scripts/x.py`)
    # is legitimate ONLY for a file the scrub strips (the guard is how a dev-only step reads on the public tree);
    # for any other file it is an optional gate. On the public tree such a guarded ABSENT script is not RED.
    if kind == "dev":
        # the stale arm runs on the REAL registry (or when a test passes its own table), like R7
        ai = argv_interp if argv_interp is not None else (ARGV_INTERPRETERS if real_registry else {})
        for k in sorted(set(ai) - res.argv_interp_used):
            probs.append(f"R3 stale ARGV_INTERPRETERS entry {k}: no `{k[1]}=(\"$@\")` assignment in {k[0]} is reached by a "
                         f"driver -- drop it")
        for file, p, chain in sorted(set(res.guarded)):
            if not stripped(root, p, "dev"):
                probs.append(f"R3 {file} runs {p} only if it EXISTS (via {chain}), but {SCRUB_SCRIPT} does not strip "
                             f"{p} -- an existence-guarded gate is an optional gate; run it unconditionally")
    for key, t in sorted(res.terminals.items()):
        via = sorted(t["chains"])[0]
        if t["kind"] == "tool":
            if key in exempt:
                continue
            bare = sorted(c for c in t["cmds"] if not any(rc in c for rc in reg_cmds))
            if bare:
                probs.append(f"R3 tool invocation {key} (`{bare[0][:120]}`) is RUN by {sorted(t['drivers'])} via "
                             f"{via} but is neither a registered gate command nor EXEMPT -- register it with a "
                             f"paired control (or an EXEMPT reason)")
        elif not (key in accepted or key in exempt or any(key in c for c in reg_cmds)):
            probs.append(f"R3 script {key} is INVOKED by {sorted(t['drivers'])} via {via} but is neither a "
                         f"registered gate nor EXEMPT -- register it with a paired control (or an EXEMPT reason)")
    # R9 (opus r8 B-3 a): advisory lines -- never a gate, always status-discarded
    probs += advisory_problems(root, res, gates, exempt,
                               advisory if advisory is not None else (ADVISORY_TERMINALS if real_registry else {}), kind)
    unresolved_ok = UNRESOLVED_OK if unresolved_ok is None else unresolved_ok
    used: set = set()
    for file, cmd, why, chain, _drv in res.unresolved:
        w = next(((f, n) for (f, n) in unresolved_ok if f == file and n in cmd), None)
        if w is not None:
            used.add(w)
            continue
        probs.append(f"R3 UNRESOLVED invocation in {file} via {chain}: `{' '.join(cmd.split())[:140]}` -- {why}. "
                     f"Fail closed: make it resolvable, register it, or add a reasoned UNRESOLVED_OK waiver")
    if kind == "dev":
        for (f, n) in sorted(set(unresolved_ok) - used):
            probs.append(f"R3 stale UNRESOLVED_OK waiver ({f}, {n!r}): it matches no unresolved invocation -- drop it")
        for key in sorted(k for k in exempt if k.startswith("run:")):
            if key not in res.terminals:
                probs.append(f"R3 stale EXEMPT tool entry {key}: no driver runs it any more -- drop the exemption")
    # ARGV rules (opus r4 S-2): a resolved invocation of a rule-bearing script must carry / must not carry flags,
    # from ANY driver (an in-run `--declare --ack-*` before the drift check is RED wherever it is spelled).
    for key, argv, chain, _drv, _site in res.invocations:
        rule = ARGV_RULES.get(key)
        if not rule:
            continue
        bad = sorted({f for a in argv for f in rule["forbid"] if a == f or (f.endswith("-") and a.startswith(f))
                      or a.startswith(f + "=")})
        if bad:
            probs.append(f"R2 {key} is invoked via {chain} with FORBIDDEN flag(s) {bad} -- {rule['why']}")
        miss = [f for f in rule["require"] if f not in argv]
        if miss:
            probs.append(f"R2 {key} is invoked via {chain} WITHOUT the required flag(s) {miss} -- {rule['why']}")
    # R8 RECEIPT wiring (opus r7 B-2; the static half -- scripts/gate_receipts.py verify is the runtime authority):
    # every shell driver enters the runner FIRST, wraps every registered gate line in `gate <its id>`, every
    # irreversible step in `gate_publish`, every skip in an allowlisted `gate_skip`, and never names the receipt
    # internals; the Python driver calls enter_python + record_argv.
    if run_r8:
        skip_used: set = set()
        # a registered row's paired selftest (opus r8 S-1): its line must be `gate_control <that row>` -- a control
        # receipt obligation like a gate's
        selftests = {c[1]: g["id"] for g in gates for c in g["controls"] if c[0] == "selftest"}
        # reasons a PYTHON driver spells (`gate_receipts.skip(DRIVER, "<gate>", "<reason>")`): they satisfy the stale
        # arm of a SKIP_OK entry keyed on a shell driver that runs that Python driver (opus r8 B-4)
        py_reasons: set = set()
        for d, rel in EP.items():
            text = read(rel)
            if text is None or not rel.endswith(".py") or d not in ("pretag_gate.py",):
                continue
            skip_lines = [ln for ln in _code_lines(text, rel) if "gate_receipts.skip(" in ln]
            for ln in skip_lines:
                py_reasons |= set(re.findall(r"""["']([A-Za-z0-9._-]+)["']\s*\)""", ln))
            for (gid, sep), reasons in sorted(skip_ok.items()):
                if sep != d:
                    continue
                for reason in sorted(reasons):
                    if gid in ids and not any(f'"{reason}"' in ln or f"'{reason}'" in ln for ln in skip_lines):
                        probs.append(f"R8 stale SKIP_OK ({gid}, {d}, {reason!r}): no `gate_receipts.skip(` line of {rel} "
                                     f"uses it -- drop it")
        for ep in SHELL_EPS:
            rel = EP[ep]
            text = read(rel)
            if text is None or (kind == "public" and stripped(root, rel, kind)):
                continue
            # the private-name lint reads EVERY non-comment line -- a prose segment (`echo "$_GATE_PWD0"`) or an
            # unquoted-delimiter heredoc body EXPANDS the name too; only a whole-line `#` comment is exempt
            code = [ln for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
            for tok in receipt_private_hits(code):
                probs.append(f"R8 {rel} names {tok!r}: only scripts/gate_lib.sh may write or read receipts or run-context "
                             f"state (a driver that touches them could forge its own proof or export the live context)")
            flat = _flat_cmds(text)
            enter = next((i for i, c in enumerate(flat) if [x[1] for x in c.words][:1] == ["gate_run_enter"]), None)
            src = next((i for i, c in enumerate(flat) if [x[1] for x in c.words][:1] in (["source"], ["."])
                        and "gate_lib.sh" in c.text), None)
            if enter is None or src is None or src > enter:
                probs.append(f"R8 {rel} does not `source .../scripts/gate_lib.sh` and then `gate_run_enter \"$@\"` -- "
                             f"a driver outside the runner never verifies its receipts")
            looped_rows: set = set()
            for i, c in enumerate(flat):
                w = [x[1] for x in c.words]
                while w and _ASSIGN.match(w[0]) and not w[0].startswith("="):      # `VAR=v gate id cmd` prefixes
                    w = w[1:]
                if not w or _SH_PROSE.match(w[0]):
                    continue
                if w[0] in ("gate", "gate_control", "gate_skip") and len(w) > 1:
                    # codex r9 B-2: a receipt line inside a LOOP runs once per instance -> `<id>@"$<loop_var>"`, with a
                    # PARAMETRIZED row naming the instance authority; `@` outside a loop is RED (a fake instance)
                    gid, at, inst = w[1].partition("@")
                    spec = PARAMETRIZED.get((gid, ep))
                    if c.loops:
                        want = spec and f"for {spec['loop_var']} in ${spec['list_var']}"
                        if not at or spec is None:
                            probs.append(f"R8 {rel} line {c.line}: `{w[0]} {w[1]}` runs inside the loop `{c.loops[-1][:60]}` "
                                         f"-- a looped gate site runs once PER INSTANCE: spell it `{w[0]} {gid}@\"$<var>\"` "
                                         f"and register ({gid!r}, {ep!r}) in gate_registry.PARAMETRIZED (else ONE iteration "
                                         f"satisfies the whole loop)")
                        elif c.loops[-1] != want or inst.strip('"') not in (f"${spec['loop_var']}", f"${{{spec['loop_var']}}}"):
                            probs.append(f"R8 {rel} line {c.line}: `{w[0]} {w[1]}` -- PARAMETRIZED[({gid!r}, {ep!r})] binds "
                                         f"the instance to `{want}` with `{gid}@\"${spec['loop_var']}\"`, not "
                                         f"`{c.loops[-1][:60]}` / {inst!r}")
                        else:
                            looped_rows.add((gid, ep))
                    elif at:
                        probs.append(f"R8 {rel} line {c.line}: `{w[0]} {w[1]}` names an instance OUTSIDE any loop -- "
                                     f"only a looped, PARAMETRIZED site carries one")
                    w = [w[0], gid, *w[2:]]
                if enter is not None and i < enter and any(rc in c.text for rc in reg_cmds):
                    probs.append(f"R8 {rel} line {c.line}: `{c.text[:80]}` runs a registered gate BEFORE gate_run_enter "
                                 f"-- outside the run, its receipt has nowhere to go")
                rows = [g for g in gates if any(v in c.text for v in _cmd_variants(g))]
                ctl = sorted({gid for n, gid in selftests.items() if n in c.text})
                if ctl and w[0] not in ("gate", "gate_control"):
                    probs.append(f"R8 {rel} line {c.line}: `{c.text[:90]}` runs the paired selftest of {ctl} WITHOUT the "
                                 f"`gate_control <id>` receipt wrapper -- a skipped control leaves no trace")
                elif w[0] == "gate_control":
                    if len(w) < 3:
                        probs.append(f"R8 {rel} line {c.line}: `{c.text[:80]}` -- `gate_control` needs an id and a command")
                    elif not ctl or w[1] not in ctl:
                        probs.append(f"R8 {rel} line {c.line}: `gate_control {w[1]}` wraps `{' '.join(w[2:])[:70]}`, which is "
                                     f"not the registered selftest of {w[1]!r} ({ctl or 'no row has that selftest'})")
                if rows and w[0] != "gate":
                    probs.append(f"R8 {rel} line {c.line}: `{c.text[:90]}` runs registered gate(s) "
                                 f"{sorted(g['id'] for g in rows)} WITHOUT the `gate <id>` receipt wrapper -- its success "
                                 f"leaves no receipt, so the run's GREEN could not prove it ran")
                elif w[0] == "gate":
                    if len(w) < 3:
                        probs.append(f"R8 {rel} line {c.line}: `{c.text[:80]}` -- `gate` needs an id and a command")
                    elif not rows:
                        probs.append(f"R8 {rel} line {c.line}: `gate {w[1]}` wraps `{' '.join(w[2:])[:70]}`, which is not a "
                                     f"registered gate command (a receipt for a non-gate is a forged obligation)")
                    elif w[1] not in {g["id"] for g in rows}:
                        probs.append(f"R8 {rel} line {c.line}: `gate {w[1]}` wraps a command of "
                                     f"{sorted(g['id'] for g in rows)} -- the receipt would carry the wrong gate id")
                if w[0] == "gate_skip":
                    if len(w) < 3:
                        probs.append(f"R8 {rel} line {c.line}: `gate_skip` needs an id and a reason")
                    elif (w[1], ep) not in skip_ok or w[2] not in skip_ok[(w[1], ep)]:
                        probs.append(f"R8 {rel} line {c.line}: `gate_skip {w[1]} {w[2]}` is not an allowlisted skip "
                                     f"(SKIP_OK[({w[1]!r}, {ep!r})]) -- a skip needs a reviewed reason")
                    else:
                        skip_used.add((w[1], ep, w[2]))
                for verb, arg in PUBLISH_VERBS:
                    words = w[1:] if w[0] == "gate_publish" else (w[2:] if w[0] == "gate" and len(w) > 2 else w)
                    if words[:1] == [verb] and arg in words[1:] and w[0] != "gate_publish":
                        probs.append(f"R8 {rel} line {c.line}: irreversible `{c.text[:70]}` is not wrapped in "
                                     f"`gate_publish` (which verifies every receipt FIRST)")
            for (gid, pep), spec in sorted(PARAMETRIZED.items()):
                if pep != ep or gid not in ids:
                    continue
                if (gid, ep) not in looped_rows:
                    probs.append(f"R8 stale PARAMETRIZED ({gid}, {ep}): no looped `gate {gid}@...` site in {rel} -- drop it")
                src = re.escape(" ".join(spec["source"]))
                if not re.search(rf'^\s*{spec["list_var"]}="\$\(\S+(?: \S+)*? {src}\)"', text, re.M):
                    probs.append(f"R8 {rel}: PARAMETRIZED ({gid}, {ep}) iterates ${spec['list_var']}, but {rel} does not "
                                 f"assign it from the ONE instance authority `{spec['list_var']}=\"$(<python> "
                                 f"{' '.join(spec['source'])})\"` -- the loop and the verifier could read different sets")
        # ... and a `gate_skip` line of a shell driver that `ep` runs (branded_gate.sh under release.sh)
        try:
            nested = {d: [spec["file"] for n, spec in load_manifest(root)["drivers"].items() if n in s_.get("nested", [])]
                      for d, s_ in load_manifest(root)["drivers"].items()} if (root / MANIFEST).is_file() else {}
        except ManifestError:
            nested = {}
        for ep, files in nested.items():
            skip_used |= {(inv[1], ep, inv[3][0]) for f in files if f.endswith(".sh")
                          for inv in gate_invocations(read(f) or "") if inv[0] == "skip" and inv[3]}
        for (gid, ep), reasons in sorted(skip_ok.items()):
            rel = EP.get(ep, "")
            if ep in SHELL_EPS and (kind == "public" and stripped(root, rel, kind)):
                continue
            for reason in sorted(reasons):
                if ep in SHELL_EPS and gid in ids and (gid, ep, reason) not in skip_used and reason not in py_reasons:
                    probs.append(f"R8 stale SKIP_OK ({gid}, {ep}, {reason!r}): no `gate_skip` line of {rel} (nor a nested "
                                 f"Python driver's `gate_receipts.skip`) uses it -- drop it")
        for d, rel in EP.items():
            text = read(rel)
            if text is None or not rel.endswith(".py") or d not in ("pretag_gate.py",):
                continue
            code = _code_lines(text, rel)
            for needle in ("gate_receipts.enter_python(", "gate_receipts.record_argv("):
                if not any(needle in ln for ln in code):
                    probs.append(f"R8 {rel} (a Python driver) does not call {needle}...) -- its gates leave no receipts")
    # R2 TAIL (#590): the right end of every gate line is pinned too (real registry, or when a test opts in)
    if run_r8 or tails is not None:
        probs += exact_tail_problems(root, gates, EXACT_TAILS if tails is None else tails, kind, stale=real_registry)
    # MANIFEST (#498/#482 r13): the DECLARED gate set -- (a) every declared site has its command word, (b) every
    # `gate` / `gate_control` / `gate_skip` command word is declared, nested drivers declared both ways, schema-valid
    if run_r8 and (real_registry or (root / MANIFEST).is_file()):
        probs += manifest_problems(root, None, gates, kind)
    if real_registry:
        try:
            probs += deferral_problems(root, load_manifest(root), gates)
        except ManifestError:
            pass                                    # manifest_problems above reports it
    # R5 Lean parity (ci.yml verification job <-> lean_gate.sh)
    probs += lean_parity(root, lean_ep)
    return probs


# ------------------------------------------------------------------------------------------ R3b: TRANSITIVE resolver
# opus r4 B-1 (the 2nd round a gate escaped through an INDIRECTION: r3 = invocation spellings, r4 = `npm run`).
# The root fix: every entrypoint is resolved TRANSITIVELY from the ACTUAL gate drivers -- each command is
# shell-word parsed (quotes, `$(...)`, backticks, heredocs, redirections, subshell/`cd` context, case/for/if/
# function bodies), and every indirection layer is FOLLOWED:
#   npm run/run-script/test/start/ci/install/pack/publish (+ pre/post + lifecycle scripts) -> the `scripts`
#       entry of the package.json in the command's directory (`--prefix`/`-C`/`-w`/`cd`/`working-directory`
#       honoured -- ANY package.json, not only the root), whose script string is parsed and followed in turn;
#   npx / node_modules bins, `python -m <mod>` (repo module -> its file; `pytest` -> its targets),
#   `node <file>` / `node --test <files>`, `bash|sh <file>` / `bash -c <code>` (RECURSED), `source <file>`,
#   `pwsh|powershell -File <file>`, `cargo <test|run|bench|...>`, `lake build`, `find -exec`, `xargs`,
#   `sudo`/`env`/`timeout`/`nohup` wrappers, `eval` (re-parsed), and workflow `run:` + command-carrying env
#   values (CIBW_*_COMMAND*).
# Every resolved TERMINAL -- a repo script, a test file/dir, or a tool invocation (`run:<cwd>:<tool> <sub>`) --
# must be a registered gate (file / command) or EXEMPT with a reason. ANYTHING the resolver cannot resolve (an
# unknown command name, a dynamic `$VAR` command, a script path that does not exist, a `npm run` script that the
# package.json does not define, `npm -w <unknown>`) is RED -- fail closed, never skipped -- unless it carries a
# reasoned, matched UNRESOLVED_OK waiver (a stale waiver is RED too).
# MODEL BOUNDARY (opus r4 N3, explicit): inline code -- `python -c` / `python - <<EOF` / `node -e` /
# `pwsh -Command` bodies -- is counted but NOT resolved (it is not a file); PowerShell `-File` scripts and
# .py/.mjs scripts are TERMINALS (their own subprocess calls are covered by R3's file discovery of scripts/,
# tools/, verification/, npm/, tests/, pythscribe/); container-internal commands (`docker run/exec`) are not
# followed (waived by name below). Workflows outside the gate chain (fuzz.yml: scheduled fuzzing;
# security-review.yml: the post-PR review action) are not drivers.
DRIVERS = ("release.sh", "pip_suite_gate.sh", "lean_gate.sh", "pre-push", "ci.yml", "release.yml", "publish-pypi.yml")
SHELL_EPS = ("release.sh", "lean_gate.sh", "pip_suite_gate.sh", "pre-push")
GATE_LIB = "scripts/gate_lib.sh"      # the receipt runner (#578: the ONE place a parent-run row may run)

# #590 R2 TAIL: every `gate <id> ...` line of a shell driver runs its row's cmd with EXACTLY one of these trailing
# token strings after it (the words after the row's cmd, joined by single spaces, quotes removed by the tokenizer).
# Default: only the empty tail. The left end and the inside of a gate line were already pinned (the cmd is a
# substring of the argv); the RIGHT end was not, so `--quick` / `--provenance-only` / any future mode flag appended
# after the pinned tokens passed. A WHITELIST, never a narrowing-flag blacklist (REVIEW.md: whole-program whitelists).
# A tail listed here that no gate line spells is stale (RED). {(gate id, driver): {tail, ...}}
EXACT_TAILS: dict[tuple[str, str], set[str]] = {
    ("gate-registry", "release.sh"): {"--tree dev"},
    ("gate-registry-controls", "release.sh"): {"--tier all"},
    ("gate-fault-injection", "release.sh"): {"--controls"},
    ("pretag", "release.sh"): {"$VERSION"},
    ("evidence-gate", "release.sh"): {"dev $ROOT $ORACLE", "dev:validate $ROOT $ORACLE"},
    ("mirror-gate", "release.sh"): {"pre $MIRROR $ROOT $ORACLE", "post $MIRROR $ROOT $ORACLE", "post:validate $MIRROR $ROOT $ORACLE"},
    ("ruleset-check", "release.sh"): {"-- $ORACLE"},
    ("conformance-harness", "release.sh"): {"$c", "$c --emit-evidence"},
    ("drift-gate", "release.sh"): {"$ROOT --db $(mktemp -d)/drift.sqlite"},
    ("doc-numbers", "release.sh"): {"$TESTS"},
    ("public-scrub-safety", "release.sh"): {"$VERSION $MIRROR"},
    ("prepare-payloads", "release.sh"): {"--vendor"},
    ("linc-perf", "release.sh"): {"$LINC_SAMPLES --advisory"},   # LINC (H5 2026-11-12): the samples perf_bench.py wrote
    ("pip-suite-pytest", "pip_suite_gate.sh"): {"-v -ra -p no:cacheprovider -p tools.two_host_selection -p tools.skip_allowlist -o tmp_path_retention_policy=failed ${extra_args[@]}"},
    ("grammar-fuzz", "pip_suite_gate.sh"): {"--generate 2000 --fail-on-new"},   # #518 sweep17: as ci.yml
    ("evidence-gate", "pip_suite_gate.sh"): {"public $ROOT $ORACLE"},
    ("crm-source-provenance", "pip_suite_gate.sh"): {"--check"},
    ("modname", "pip_suite_gate.sh"): {"--pyths $BIN --python $VPY ${MODNAME_NODES:+--nodes \"$MODNAME_NODES\"} --deno deno --bun bun"},
    ("modname-controls", "pip_suite_gate.sh"): {"--pyths $BIN --faults $TF_BIN --python $VPY ${MODNAME_NODES:+--nodes \"$MODNAME_NODES\"}"},
    ("evidence-gate", "pre-push"): {"dev $REPO_ROOT py -3.14"},
}


def _gate_line_tails(text: str, gates: list[dict], ep: str) -> list[tuple[int, str, str, str]]:
    """(line, gate id, the row cmd, tail) of every `gate <id> <cmd...>` command of a shell driver text: the words
    after the FIRST occurrence of the row's cmd in the wrapped argv (VAR=v prefixes and an `@instance` dropped)."""
    ids = {g["id"]: g for g in gates}
    out = []
    for c in _flat_cmds(text):
        w = [x[1] for x in c.words]
        while w and _ASSIGN.match(w[0]) and not w[0].startswith("="):
            w = w[1:]
        if len(w) < 3 or w[0] != "gate":
            continue
        g = ids.get(w[1].partition("@")[0])
        if g is None:
            continue
        joined = " ".join(w[2:])
        cmd = g["cmd"].get(ep) if isinstance(g["cmd"], dict) else g["cmd"]
        for v in ([cmd] if cmd else _cmd_variants(g)):
            i = joined.find(v)
            if i >= 0:
                out.append((c.line, g["id"], v, joined[i + len(v):].strip()))
                break
    return out


def exact_tail_problems(root: Path, gates: list[dict], tails: dict, kind: str, stale: bool = True) -> list[str]:
    """#590 R2 TAIL over every shell driver (the set R8 walks): an unregistered tail is RED; a stale entry is RED."""
    probs, used = [], set()
    for ep in SHELL_EPS:
        rel = EP[ep]
        p = root / rel
        if not p.is_file() or (kind == "public" and stripped(root, rel, kind)):
            continue
        for line, gid, cmd, tail in _gate_line_tails(p.read_text(encoding="utf-8", errors="replace"), gates, ep):
            allowed = tails.get((gid, ep), {""})
            if tail in allowed:
                used.add((gid, ep, tail))
            else:
                probs.append(f"R2 TAIL [{gid}] {rel} line {line} runs `{cmd}` followed by {tail!r}, which is not a "
                             f"registered tail ({sorted(allowed)}) -- a trailing token can narrow the gate (--quick, "
                             f"--provenance-only, ...): register the exact tail in EXACT_TAILS in a reviewed change")
    if stale:
        for (gid, ep), ts in sorted(tails.items()):
            rel = EP.get(ep, "")
            if kind == "public" and stripped(root, rel, kind):
                continue
            for t in sorted(ts):
                if t and (gid, ep, t) not in used:
                    probs.append(f"R2 stale EXACT_TAILS ({gid}, {ep}): no gate line of {rel} spells the tail {t!r} -- drop it")
    return probs
YAML_EPS = ("ci.yml", "release.yml", "publish-pypi.yml")
_SHELL_PUNCT = ";&|()<>"

# Explicit root ALIASES with their reason: release.sh Phase 6 runs the CI-equivalent gates inside the scrubbed
# public MIRROR, a copy of this tree -- a script path under "$MIRROR/" is that same repo script.
ROOT_ALIASES = {"MIRROR": "release.sh Phase 6: the scrubbed public mirror is a copy of this tree"}

# Commands that never run repo code or a verifier (shell builtins, coreutils/VCS/network/archive/packaging
# utilities, build steps, provisioning). A name in NO vocabulary below is UNRESOLVED -> RED (fail closed).
_NONEXEC = frozenset("""
: true false echo printf set shift exit return local export unset readonly declare typeset read test [ [[ trap wait
mapfile readarray compgen ulimit umask break continue getopts let alias hash type which kill sleep seq date pwd
cat ls cp mv rm mkdir rmdir ln chmod chown touch tee tr cut paste sort uniq head tail wc awk sed grep egrep find
xargs diff cmp comm dirname basename realpath readlink mktemp uname id whoami hostname env printenv yes od
sha256sum shasum md5sum base64 file stat du df ps pgrep pkill kill nohup
git gh curl wget tar unzip zip gzip gunzip xz rsync install cygpath codesign jq
sudo sysadminctl pfctl dscl launchctl
tr cmd.exe Compress-Archive Expand-Archive Get-ChildItem Set-Content Write-Host Copy-Item Remove-Item New-Item
wasm-opt auditwheel delocate-listdeps delocate-wheel command
rustup elan elan-init
""".split())
# Build / provisioning sub-commands (non-exec) of tools that also have terminal sub-commands.
_CARGO_BUILD = frozenset({"build", "check", "fetch", "install", "zigbuild", "about", "tree", "metadata", "update",
                          "doc", "package", "publish", "generate-lockfile", "clean", "vendor", "locate-project"})
_CARGO_TERMINAL = frozenset({"test", "run", "bench", "kani", "llvm-cov", "fmt", "clippy", "nextest", "fuzz", "miri"})
_BUILD_BIN_SUBS = {"vite": {"build", "preview", "dev", None}, "next": {"build", "dev", "start", "lint"},
                   "playwright": {"install"}}
# npm-installed / PATH tool binaries whose invocation IS a terminal (a test runner / checker).
_TOOL_BINS = frozenset({"vitest", "playwright", "lhci", "tsc", "jest", "mocha", "c8", "eslint", "prettier",
                        "expanddiff", "cibuildwheel", "vite", "next", "tsx", "ts-node", "wrangler"})
# Product CLIs (the shipped product itself, run as the thing under test -- not a verifier file).
_PRODUCT_BINS = frozenset({"pyths", "create-pyths-app", "pythscribe"})
_PY_NAMES = re.compile(r"^(?:python(?:\d+(?:\.\d+)?)?|py|pypy3?)(?:\.exe)?$")
# External `python -m` modules: non-exec (installers/builders) vs test runners.
_PY_EXT_NONEXEC = frozenset({"pip", "venv", "build", "ensurepip", "http.server", "json.tool", "zipfile", "tarfile",
                             "gradio", "twine", "virtualenv", "site", "sysconfig", "platform"})
_PY_EXT_TEST = frozenset({"pytest", "unittest"})
_PYTEST_ARGOPTS = frozenset({"-k", "-m", "-o", "-p", "-c", "-W", "-n", "--deselect", "--rootdir", "--basetemp",
                             "--junitxml", "--confcutdir", "--ignore", "--ignore-glob", "--maxfail", "--tb", "-r",
                             "--durations", "--log-level", "--timeout", "--import-mode", "--override-ini"})
_NPM_LIFECYCLE = {"ci": ("preinstall", "install", "postinstall", "prepare"),
                  "install": ("preinstall", "install", "postinstall", "prepare"),
                  "i": ("preinstall", "install", "postinstall", "prepare"),
                  "pack": ("prepack", "prepare", "postpack"),
                  "publish": ("prepublishOnly", "prepack", "prepare", "postpack", "publish", "postpublish")}
_NPM_NONEXEC = frozenset({"view", "config", "version", "whoami", "cache", "ls", "list", "help", "ping", "login",
                          "logout", "outdated", "audit", "set-script", "pkg", "prefix", "root", "bin", "--version",
                          "-v"})
_NPM_VALUE_OPTS = frozenset({"--pack-destination", "--registry", "--tag", "--otp", "--access", "--cache",
                             "--loglevel", "--omit", "--include", "--userconfig", "--scope", "--before"})
_NPM_RUN = {"run": None, "run-script": None, "rum": None, "urn": None, "test": "test", "t": "test", "tst": "test",
            "start": "start", "stop": "stop", "restart": "restart"}


@dataclass
class _Cmd:
    words: list          # [(raw_text, subs, quoted)]
    redirs: list         # [(op, target_word | None, heredoc_body | None)]
    text: str            # the command's raw source text (for waiver needles / messages)
    # the ENCLOSING conditions this command runs under (opus r4 S-2): an if/elif/while/until condition text
    # ("!<cond>" in an else branch), "for ...", "case", "&&:<prev>" / "||:<prev>" (an and-or list whose left side
    # is not a plain `cd`), inherited into a `( ... )` group. Empty = the command runs unconditionally.
    conds: tuple = ()
    line: int = 0        # 1-based source line of the command's first word (opus r6 S-1: the invocation SITE)
    # the enclosing LOOPS (codex r9 B-2), outermost first: the header text of every for/select/while/until body this
    # command runs in ("for c in $CORPORA", "while read -r d"). A gate site in a loop runs once per ITERATION.
    loops: tuple = ()


def _wline(ws: list) -> int:
    return next((w[4] for w in ws if len(w) > 4), 0)


def _is_conditional_site(conds: tuple) -> bool:
    """Does this command run only under a condition (an if/for/while/case body, the right of an and-or list, a
    function body)? Status markers (`cond-of:`, `!`, `lhs:`, `brace:`, `set +e`, ...) describe how its STATUS binds,
    not whether it runs. `for-empty:` (a zero-word literal `for` list) is a DEAD site, reported separately."""
    return any(x.startswith("fn:") or not _is_status_cond(x) for x in conds)


def _is_dead_site(conds: tuple) -> bool:
    return any(x.startswith("for-empty:") for x in conds)


def _dq_end(s: str, i: int) -> int:
    """Index of the `"` closing a double-quoted string that starts at s[i] (after the opening quote)."""
    n = len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == '"':
            return i
        if c == "$" and s[i + 1:i + 2] == "(":
            i = _match_close(s, i + 1) + 1
            continue
        if c == "`":
            j = s.find("`", i + 1)
            i = (j + 1) if j >= 0 else n
            continue
        i += 1
    return n


def _match_close(s: str, i: int, op: str = "(", cl: str = ")") -> int:
    """s[i] == op: the index of its matching `cl` (quote-aware); len(s) if unbalanced."""
    depth, n = 0, len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            j = s.find("'", i + 1)
            i = (j + 1) if j >= 0 else n
            continue
        if c == '"':
            i = _dq_end(s, i + 1) + 1
            continue
        if c == "`":
            j = s.find("`", i + 1)
            i = (j + 1) if j >= 0 else n
            continue
        if c == op:
            depth += 1
        elif c == cl:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


_REDIR_RE = re.compile(r"\d*(?:<<<|<<-|<<|&>>|&>|>>|>&|<&|<>|>\||>|<)")
_OP_LIST = ("&&", "||", ";;&", ";;", ";&", "|&", "|", "&", ";", "(", ")")


_ARRAY_LHS = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")


def _sh_tokens(text: str) -> list:
    """POSIX-shell tokens: ("W", raw, subs, quoted) words (quotes removed; `$(...)` / backtick bodies collected in
    `subs`), ("O", op) operators incl. "\\n", ("R", op, target_tok, heredoc_holder) redirections."""
    toks: list = []
    pending: list = []                     # heredocs awaiting their body: [holder_dict]
    i, n = 0, len(text)
    nls = [m.start() for m in re.finditer("\n", text)]      # opus r6 S-1: every word carries its 1-based LINE

    def read_word(i: int):
        buf, subs, quoted = [], [], False
        line = bisect.bisect_right(nls, i) + 1
        while i < n:
            c = text[i]
            if c == "(" and not quoted and _ARRAY_LHS.fullmatch("".join(buf)):
                j = _match_close(text, i)                          # a bash ARRAY assignment `NAME=( ... )`: ONE
                buf.append(text[i:j + 1])                          # assignment word (its elements run nothing),
                i = j + 1                                          # never a `NAME=` + a `( ... )` subshell
                continue
            if c in " \t\r\n;&|()<>":
                if c in "<>" and text[i + 1:i + 2] == "(":        # process substitution <( ) / >( )
                    j = _match_close(text, i + 1)
                    subs.append(text[i + 2:j])
                    buf.append(text[i:j + 1])
                    i = j + 1
                    continue
                break
            if c == "\\":
                if i + 1 < n and text[i + 1] == "\n":
                    i += 2
                    continue
                buf.append(text[i + 1:i + 2])
                i += 2
                continue
            if c == "'":
                j = text.find("'", i + 1)
                j = n if j < 0 else j
                buf.append(text[i + 1:j])
                quoted = True
                i = j + 1
                continue
            if c == '"':
                j = _dq_end(text, i + 1)
                inner = text[i + 1:j]
                k = 0
                while k < len(inner):                          # collect the $( ) / ` ` bodies inside "..."
                    if inner[k] == "\\":
                        k += 2
                        continue
                    if inner[k] == "$" and inner[k + 1:k + 2] == "(" and inner[k + 2:k + 3] != "(":
                        e = _match_close(inner, k + 1)
                        subs.append(inner[k + 2:e])
                        k = e + 1
                        continue
                    if inner[k] == "`":
                        e = inner.find("`", k + 1)
                        e = len(inner) if e < 0 else e
                        subs.append(inner[k + 1:e])
                        k = e + 1
                        continue
                    k += 1
                buf.append(re.sub(r'\\(["\\$`])', r"\1", inner))
                quoted = True
                i = j + 1
                continue
            if c == "$" and text[i + 1:i + 2] == "(":
                j = _match_close(text, i + 1)
                if text[i + 2:i + 3] != "(":                   # $(( arithmetic )) runs nothing
                    subs.append(text[i + 2:j])
                buf.append(text[i:j + 1])
                i = j + 1
                continue
            if c == "$" and text[i + 1:i + 2] == "{":
                j = _match_close(text, i + 1, "{", "}")
                buf.append(text[i:j + 1])
                i = j + 1
                continue
            if c == "`":
                j = text.find("`", i + 1)
                j = n if j < 0 else j
                subs.append(text[i + 1:j])
                buf.append(text[i:j + 1])
                i = j + 1
                continue
            buf.append(c)
            i += 1
        return ("W", "".join(buf), subs, quoted, line), i

    while i < n:
        c = text[i]
        if c in " \t\r":
            i += 1
            continue
        if c == "\\" and text[i + 1:i + 2] == "\n":
            i += 2
            continue
        if c == "\n":
            toks.append(("O", "\n"))
            i += 1
            for h in pending:                                  # heredoc bodies start on the next line
                body = []
                while i < n:
                    e = text.find("\n", i)
                    e = n if e < 0 else e
                    line = text[i:e]
                    i = e + 1
                    if (line.lstrip("\t") if h["dash"] else line).rstrip("\r") == h["delim"]:
                        break
                    body.append(line)
                h["body"] = "\n".join(body)
            pending = []
            continue
        if c == "#":
            e = text.find("\n", i)
            i = n if e < 0 else e
            continue
        m = _REDIR_RE.match(text, i)
        if m and not (text[m.end() - 1] in "<>" and text[m.end():m.end() + 1] == "(" and m.end() - i == 1):
            op = m.group(0)
            i = m.end()
            while i < n and text[i] in " \t":
                i += 1
            if op.endswith(("&", "<&", ">&")) and re.match(r"\d+|-", text[i:i + 2] or ""):
                t, i = read_word(i)                            # 2>&1 / >&2: fd duplication, no target file
                toks.append(("R", op, None, None))
                continue
            t, i = read_word(i)
            if op.lstrip("0123456789") in ("<<", "<<-"):
                holder = {"delim": t[1], "dash": op.endswith("-"), "body": None}
                pending.append(holder)
                toks.append(("R", op, t, holder))
            else:
                toks.append(("R", op, t, None))
            continue
        op = next((o for o in _OP_LIST if text.startswith(o, i)), None)
        if op:
            toks.append(("O", op))
            i += len(op)
            continue
        t, i = read_word(i)
        toks.append(t)
    return toks


_KW_LEAD = frozenset({"if", "then", "else", "elif", "do", "while", "until", "!", "{", "}", "time"})
_KW_ALONE = frozenset({"fi", "done", "esac", "}", "then", "else", "do"})
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=")


def _strip_kw(ws: list) -> list:
    while ws and not ws[0][3] and ws[0][1] in _KW_LEAD:
        ws = ws[1:]
    return ws


def _sh_events(text: str) -> tuple[list, set]:
    """Parse shell text into ordered events: ("cmd", _Cmd) / ("push",) / ("pop",). Returns (events, functions).
    case/esac patterns, for/select word lists, function definitions and reserved words are handled; every
    command-substitution body stays attached to its word (the resolver re-parses it); every command carries the
    conditions it runs under (`_Cmd.conds`)."""
    toks = _sh_tokens(text)
    events: list = []
    funcs: set = set()
    words: list = []
    redirs: list = []
    case: list = []           # stack of "pat" | "body"
    frames: list = []         # if/while/until/for frames: [list of condition texts]
    loop_frames: list = []    # parallel to `frames`: the loop header text of a for/select/while/until frame, else None
    groups: list = []         # ( ... ) groups: the and-or condition they were entered under (or None)
    st = {"pending": None, "pending_kind": None, "prev_op": None, "prev_cd": False, "pending_fn": None,
          "noerrexit": False, "brace_n": 0}
    fn_stack: list = []       # enclosing function bodies (opus r5 status markers)
    braces: list = []         # `{ ... }` frames: ("fn", name) | ("grp", n)
    grp_starts: list = []     # event index at each `(` (to tag a group's members when `)` is followed by && / ||)
    pipeline: list = []       # the members of the pipeline being read (a `||` after `a | b` binds BOTH, under pipefail)
    k = 0

    def andor() -> str | None:
        if st["prev_op"] in ("&&", "||") and not st["prev_cd"]:
            return f"{st['prev_op']}:{st['prev_text']}"
        return None

    def cur_conds(extra=()) -> tuple:
        out = [c for f in frames for c in f] + [g for g in groups if g]
        if case:
            out.append("case")
        out += [f"fn:{n}" for n in fn_stack] + [f"brace:{n}" for kind_, n in braces if kind_ == "grp"]
        if st["noerrexit"]:
            out.append("set +e")
        return tuple(out) + tuple(x for x in extra if x)

    def flush():
        nonlocal words, redirs
        lead = []
        for w in words:
            if w[3] or w[1] not in _KW_LEAD | _KW_ALONE | {"elif"}:
                break
            lead.append(w[1])
        for kw in lead:
            if kw in ("then", "do"):
                if st["pending_kind"] == "elif" and frames:
                    frames[-1] = [("!" + c if not c.startswith("!") else c) for c in frames[-1]] + [st["pending"]]
                else:
                    frames.append([] if (st["pending"] == "" and st["pending_kind"] == "for") else [st["pending"] or kw])
                    loop_frames.append(st.get("pending_loop") if kw == "do" else None)
                st["pending"] = st["pending_kind"] = st["pending_loop"] = None
            elif kw == "else" and frames:
                frames[-1] = [("!" + c if not c.startswith("!") else c) for c in frames[-1]]
            elif kw in ("fi", "done") and frames:
                frames.pop()
                if loop_frames:
                    loop_frames.pop()
            elif kw == "{":
                if st["pending_fn"]:
                    braces.append(("fn", st["pending_fn"]))
                    fn_stack.append(st["pending_fn"])
                    st["pending_fn"] = None
                else:
                    st["brace_n"] += 1
                    braces.append(("grp", st["brace_n"]))
            elif kw == "}" and braces:
                if braces.pop()[0] == "fn" and fn_stack:
                    fn_stack.pop()
        ws = [w for w in words[len(lead):]]
        is_cond = any(kw in ("if", "while", "until", "elif") for kw in lead)
        cond_kw = next((kw for kw in lead if kw in ("if", "while", "until", "elif")), None)
        negated = "!" in lead
        if ws and not ws[0][3] and ws[0][1] in ("for", "select"):
            # a `for` over a NON-EMPTY LITERAL word list (no $var / $( ) / glob) runs its body at least once ->
            # unconditional; an EMPTY literal list (`for _ in; do`) runs it ZERO times (opus r6 S-1: `all([])` is
            # True, which used to classify a dead loop as unconditional) -> a `for-empty:` condition, RED under R2 COND
            lst = [w for w in ws[3:]] if len(ws) > 2 and ws[2][1] == "in" and not ws[2][3] else [("W", "$@", [], False)]
            literal = bool(lst) and all(not w[2] and not re.search(r"[$*?]", w[1]) for w in lst)
            ftext = " ".join(w[1] for w in ws)
            st["pending"], st["pending_kind"] = ("" if literal else (f"for-empty:{ftext}" if not lst else ftext)), "for"
            st["pending_loop"] = ftext
            ws = [w for w in ws if w[2]] and [("W", ":", [s for w in ws for s in w[2]], False)]
        if ws and all(not w[3] and w[1] in _KW_ALONE for w in ws):
            ws = []
        text_ = " ".join(w[1] for w in ws)
        if ws or redirs:
            events.append(("cmd", _Cmd(list(ws), list(redirs), text_,
                                       cur_conds((andor(), "!" if negated else None,
                                                  f"cond-of:{'if' if cond_kw == 'elif' else cond_kw}" if cond_kw else None)),
                                       _wline(ws) or _wline([r[2] for r in redirs if r[2] is not None]),
                                       tuple(x for x in loop_frames if x))))
        if ws and not ws[0][3] and ws[0][1] == "set":               # `set +e` / `set -e` regions (opus r5)
            sargs = [w[1] for w in ws[1:]]
            if any(a.startswith("+") and "e" in a[1:] for a in sargs) or sargs[:2] == ["+o", "errexit"]:
                st["noerrexit"] = True
            if any(a.startswith("-") and "e" in a[1:] for a in sargs) or sargs[:2] == ["-o", "errexit"]:
                st["noerrexit"] = False
        if is_cond:
            st["pending"], st["pending_kind"] = text_, ("elif" if "elif" in lead else "if")
            st["pending_loop"] = f"{cond_kw} {text_}" if cond_kw in ("while", "until") else None
        if ws:
            st["prev_text"], st["prev_cd"] = text_, (not ws[0][3] and ws[0][1] == "cd")
        words, redirs = [], []

    while k < len(toks):
        t = toks[k]
        if case and case[-1] == "pat":
            if t[0] == "O" and t[1] in ("\n", "("):
                k += 1
                continue
            if t[0] == "W" and not t[3] and t[1] == "esac":
                case.pop()
                k += 1
                continue
            if t[0] == "O" and t[1] == ")":
                case[-1] = "body"
                st["prev_op"] = None
            k += 1
            continue
        if t[0] == "W":
            if case and not words and not t[3] and t[1] == "esac":   # last clause without ;;
                case.pop()
                k += 1
                continue
            words.append(t)
            ws = _strip_kw(words)
            if len(ws) >= 3 and not ws[0][3] and ws[0][1] == "case" and ws[-1][1] == "in" and not ws[-1][3]:
                for w in ws[1:-1]:
                    if w[2]:
                        events.append(("cmd", _Cmd([("W", ":", w[2], False)], [], "case", cur_conds())))
                words = []
                case.append("pat")
            elif len(ws) == 2 and not ws[0][3] and ws[0][1] == "function" and _IDENT.match(ws[1][1]):
                funcs.add(ws[1][1])
                st["pending_fn"] = ws[1][1]
                words = []
            k += 1
            continue
        ws = _strip_kw(words)
        in_test = bool(ws) and ws[0][1] == "[[" and not ws[0][3] and not any(w[1] == "]]" for w in ws)
        if in_test and (t[0] == "R" or t[1] not in ("\n", ";")):
            words.append(("W", t[1], [], True))               # `[[ -z "$a" || -z "$b" ]]`: one test command
            k += 1
            continue
        if t[0] == "R":
            redirs.append(t)
            k += 1
            continue
        op = t[1]
        if (op == "(" and len(ws) == 1 and _IDENT.match(ws[0][1]) and not ws[0][3]
                and k + 1 < len(toks) and toks[k + 1] == ("O", ")")):
            funcs.add(ws[0][1])                                    # name() { ... }
            st["pending_fn"] = ws[0][1]
            words = []
            k += 2
            continue
        had_words = bool(words)
        flush()
        if had_words and events and events[-1][0] == "cmd":        # opus r5: what FOLLOWS the command binds its status
            if op in ("|", "|&"):
                events[-1][1].conds += ("lhs:|",)
                pipeline.append(events[-1][1])
            elif op in ("&", "&&", "||"):
                tag = "bg:&" if op == "&" else f"lhs:{op}"
                for m in (*pipeline, events[-1][1]):
                    m.conds += (tag,)
                pipeline = []
            else:
                pipeline = []
        elif op not in ("|", "|&"):
            pipeline = []
        if op in (";;", ";&", ";;&") and case:
            case[-1] = "pat"
        elif op == "(":
            groups.append(andor() if not had_words else None)
            grp_starts.append(len(events))
            events.append(("push",))
        elif op == ")":
            if groups:
                groups.pop()
            events.append(("pop",))
            start = grp_starts.pop() if grp_starts else 0
            nxt = toks[k + 1] if k + 1 < len(toks) else None
            if nxt is not None and nxt[0] == "O" and nxt[1] in ("&&", "||", "&"):
                members = [ev for ev in events[start:] if ev[0] == "cmd"]
                if nxt[1] == "||":                                   # the LAST member's status is the group's:
                    for ev in members[:-1]:                          # it is bound iff the GROUP's handler fails
                        ev[1].conds += ("grp-lhs:||",)
                    if members:
                        members[-1][1].conds += ("grp-tail:||",)
                else:                                                # `( ... ) &&` / `( ... ) &`: nothing binds
                    for ev in members:
                        ev[1].conds += ("bg:&" if nxt[1] == "&" else "grp-lhs:&&",)
        if op == ")":
            st["prev_op"], st["prev_cd"], st["prev_text"] = None, False, "( ... )"
        elif op != "(":
            st["prev_op"] = op if (had_words or op in ("&&", "||")) else st["prev_op"]
            if op in ("\n", ";", "&"):
                st["prev_op"] = None
        k += 1
    flush()
    return events, funcs


def _shell_words(line: str) -> list[str]:
    """Real shell-word parsing (quotes removed; operators split off). Kept for callers of the r3 API."""
    return [t[1] if t[0] == "W" else t[1] for t in _sh_tokens(line) if t[0] in ("W", "O")]


def _norm_word(w: str) -> str:
    """`"$ROOT/x.sh"` / `${ROOT}/x.sh` / `$GITHUB_WORKSPACE/x.sh` / `./x.sh` -> `x.sh` (quotes already gone)."""
    while True:
        if w.startswith("./"):
            w = w[2:]
        elif w.startswith("/project/"):
            w = w[len("/project/"):]
        elif w.startswith("{") and "}/" in w:
            w = w.split("}/", 1)[1]
        elif w.startswith("${") and "}/" in w:
            w = w.split("}/", 1)[1]
        elif w.startswith("$") and "/" in w and w[1:w.index("/")].replace("_", "a").isalnum():
            w = w.split("/", 1)[1]
        else:
            return w


# a sed script segment that is the `e` (execute) command: `e`, `1e cmd`, `/x/e`, `;e` (opus r5 N-1)
_SED_EXEC = re.compile(r"(?:^|[;\n{])\s*(?:\d+|\$|/(?:[^/\\]|\\.)*/)?\s*e(?:\s|$)")
_VAR_RE = re.compile(r"\$(?:\{(#?)([A-Za-z_][A-Za-z0-9_]*|\d+|[@*#?$!])(\[[^\]]*\])?(?:(:?[-=?+])([^}]*))?\}"
                     r"|([A-Za-z_][A-Za-z0-9_]*|\d+|[@*#?$!]))")
DYN = "\x00"
_FUNC_TPL_RE = re.compile(r'^[ \t]*(?:function[ \t]+)?([A-Za-z_]\w*)[ \t]*\(\)[ \t]*\{[ \t]*(.*\$@.*?);?[ \t]*\}[ \t]*$',
                          re.M)
ROOT_MARK = "@ROOT@"


class _Resolver:
    """Resolve every command the drivers run, transitively (see the section comment). Results:
    terminals {key: {"kind", "cmds", "chains", "drivers"}}, unresolved [(file, cmdtext, why, chain)],
    invocations [(file_key, argv, chain)], inline (count), waived (set of UNRESOLVED_OK keys used)."""

    def __init__(self, root: Path):
        self.root = root
        self.kind = tree_kind(root)
        self.terminals: dict[str, dict] = {}
        self.unresolved: list[tuple] = []
        self.invocations: list[tuple] = []
        self.spawners: dict[str, set] = {}      # opus r6 S-2: file terminal -> the repo scripts its LITERALS name
        self.argv_interp_used: set = set()      # ARGV_INTERPRETERS entries whose `NAME=("$@")` was seen
        self.guarded: list[tuple] = []          # opus r7 B-1: (file, script, chain) invocations guarded on `[ -f script ]`
        self.wrapped: dict[str, str] = {}       # opus r7 B-2: site -> the `gate <id>` receipt wrapper's id
        self.instanced: dict[str, str] = {}     # codex r9 B-2: site -> the raw INSTANCE word of `gate <id>@<instance>`
        self.inline = 0
        self._seen: set = set()
        self._depth = 0

    # ---------------------------------------------------------------- recording
    def _term(self, key: str, kind: str, cmdline: str, chain: str, driver: str, how: str = "",
              site: str | None = None, cond: bool = False, dead: bool = False) -> None:
        t = self.terminals.setdefault(key, {"kind": kind, "cmds": set(), "chains": set(), "drivers": set(), "hows": set(),
                                            "drivers_exec": set()})
        t["cmds"].add(cmdline)
        t["chains"].add(chain)
        t["drivers"].add(driver)
        t["hows"].add(how)
        if how != "literal":                       # drivers that reach the terminal by an actual INVOCATION (runtime pairs)
            t["drivers_exec"].add(driver)
            t.setdefault("cmds_by_driver", {}).setdefault(driver, set()).add(cmdline)
            if site:                               # opus r6 S-1: the (file:line) SITE of this invocation, per driver
                t.setdefault("sites_by_driver", {}).setdefault(driver, set()).add((site, cmdline, cond, dead))

    def _site(self, st: dict) -> str | None:
        """`file:line` of the command being resolved -- the SAME spelling the runtime drill's site trap records
        (`${BASH_SOURCE[0]}:${LINENO}`); None for inline code (`bash -c`, eval, trap, heredoc shells, npm scripts,
        workflow `run:` bodies), whose lines are not lines of a file."""
        if st.get("inline") or not st.get("line"):
            return None
        return f"{st['file']}:{st['line']}"

    def _unres(self, st: dict, cmd: str, why: str) -> None:
        self.unresolved.append((st["file"], cmd, why, st["chain"], st["driver"]))

    # ---------------------------------------------------------------- expansion + paths
    def _expand(self, s: str, st: dict, depth: int = 0) -> str:
        """Expand $VAR / ${VAR:-def} / known $( ) forms. Unknown -> the DYN marker."""
        if depth > 8:
            return DYN
        out, i = [], 0
        while i < len(s):
            if s.startswith("$(", i) and not s.startswith("$((", i):
                j = _match_close(s, i + 1)
                out.append(self._eval_sub(s[i + 2:j], st, depth))
                i = j + 1
                continue
            m = _VAR_RE.match(s, i)
            if not m:
                out.append(s[i])
                i += 1
                continue
            hsh, name, _idx, op, dflt, bare = m.groups()
            name = name or bare
            i = m.end()
            if hsh:
                out.append(DYN)
            elif name in ROOT_VARS or name in ROOT_ALIASES:
                out.append(ROOT_MARK)
            elif name in st["vars"]:
                out.append(self._expand(st["vars"][name], st, depth + 1))
            elif op and op[-1] in "-=":
                out.append(self._expand(dflt or "", st, depth + 1))
            elif name in st.get("unset", ()):
                out.append("")
            else:
                out.append(DYN)
        return "".join(out)

    def _eval_sub(self, body: str, st: dict, depth: int) -> str:
        b = " ".join(body.split())
        if b in ("git rev-parse --show-toplevel", "git -C . rev-parse --show-toplevel"):
            return ROOT_MARK
        m = re.fullmatch(r"command -v (\S+)", b)
        if m:
            return m.group(1)                          # PY="$(command -v python3)" -> python3
        m = re.fullmatch(r'dirname "?(.+?)"?', b)
        if m:
            v = self._expand(m.group(1), st, depth + 1)
            return DYN if DYN in v else posixpath.dirname(v)
        m = re.fullmatch(r'basename "?(.+?)"?', b)
        if m:
            v = self._expand(m.group(1), st, depth + 1)
            return DYN if DYN in v else posixpath.basename(v)
        m = re.fullmatch(r'cd "?(.+?)"? && pwd', b)
        if m:
            v = self._expand(m.group(1), st, depth + 1)
            return DYN if DYN in v else v
        return DYN

    def _path(self, p: str, cwd: str) -> tuple[str, str]:
        """-> ("repo", rel) | ("ext", p) | ("dyn", p)."""
        if DYN in p or not p:
            return ("dyn", p)
        p = p.replace("{project}", ROOT_MARK)
        if p.startswith("/project/"):
            p = ROOT_MARK + p[len("/project"):]
        if p.startswith(ROOT_MARK):
            rel = p[len(ROOT_MARK):].lstrip("/")
        elif p.startswith(("/", "~")) or re.match(r"^[A-Za-z]:[\\/]", p) or cwd.startswith("ext:"):
            return ("ext", p)
        else:
            rel = posixpath.join(cwd, p) if cwd else p
        rel = posixpath.normpath(rel) if rel else ""
        rel = "" if rel == "." else rel
        if rel.startswith(".."):
            return ("ext", p)
        return ("repo", rel)

    def _cwd_label(self, cwd: str) -> str:
        return "ext" if cwd.startswith("ext:") else (cwd or ".")

    # ---------------------------------------------------------------- drivers
    def run(self, eps) -> "_Resolver":
        for ep in eps:
            rel = EP.get(ep)
            if rel is None or not (self.root / rel).is_file():
                continue
            text = (self.root / rel).read_text(encoding="utf-8", errors="replace")
            if ep in YAML_EPS:
                import yaml                              # lazy: the receipt verifier resolves shell drivers only
                self._jobs(yaml.safe_load(text) or {}, rel, ep, ep)
            else:
                self._seen.add((rel, "", ""))            # the runner re-runs the driver itself (`bash "$drv"`): once
                start = ""
                self.scan(text, self._state(rel, ep, ep, start, {}), script=rel)
        self._scan_literals()
        return self

    def _jobs(self, doc: dict, rel: str, ep: str, prefix: str) -> None:
        """Every job of a workflow document (the entrypoint itself, or a LOCAL reusable workflow it `uses:`)."""
        for jname, job in (doc.get("jobs") or {}).items():
            job = job or {}
            if job.get("uses") and not job.get("steps"):
                self._uses(str(job["uses"]), self._state(rel, ep, f"{prefix}[{jname}]", "", {}), f"{prefix}[{jname}]",
                           job_level=True)
                continue
            jwd = ((job.get("defaults") or {}).get("run") or {}).get("working-directory") or ""
            jenv = {str(k): str(v) for k, v in (job.get("env") or {}).items()}
            for idx, stp in enumerate(job.get("steps") or []):
                stp = stp or {}
                label = f"{prefix}[{jname}/{stp.get('name') or stp.get('uses') or idx}]"
                env = {**jenv, **{str(k): str(v) for k, v in (stp.get("env") or {}).items()}}
                st = self._state(rel, ep, label, "", {}, inline=True)
                wd = self._gha(str(stp.get("working-directory") or jwd))
                if wd:
                    kind, p = self._path(self._expand(wd, st), "")
                    st["cwd"] = p if kind == "repo" else f"ext:{wd}"
                for k, v in env.items():
                    st["vars"][k] = self._gha(v)
                if stp.get("run"):
                    self.scan(self._gha(str(stp["run"])), st)
                if stp.get("uses"):
                    self._uses(str(stp["uses"]), st, label)
                for key, v in [*env.items(), *((stp.get("with") or {}).items())]:
                    v = self._gha(str(v))
                    if re.search(r"COMMAND|_CMD$", str(key)) or str(key) in ("run", "script"):
                        self.scan(v, self._state(rel, ep, f"{label} {key}", "", {}))
                    else:
                        self._lenient(v, self._state(rel, ep, f"{label} {key}", "", {}))

    def _uses(self, uses: str, st: dict, label: str, job_level: bool = False) -> None:
        """opus r5 S-2: a `uses:` of a LOCAL composite action (`./.github/actions/x`) or reusable workflow
        (`./.github/workflows/x.yml`) is FOLLOWED (its `run:` steps / jobs are scanned like the caller's); one that
        cannot be followed is RED. A remote reusable workflow at JOB level runs code this resolver cannot see -> RED;
        a remote step-level action (actions/checkout@v4 ...) is a marketplace action, not repo code -> ignored."""
        import yaml
        if uses.startswith("./"):
            kind, p = self._path(uses, "")
            f = self.root / p
            if job_level or p.endswith((".yml", ".yaml")):
                if not f.is_file():
                    return self._unres(st, f"uses: {uses}", f"local reusable workflow {p} does NOT exist")
                if (p, "uses") in self._seen:
                    return
                self._seen.add((p, "uses"))
                return self._jobs(yaml.safe_load(f.read_text(encoding="utf-8", errors="replace")) or {}, p, st["driver"],
                                  f"{label} > {p}")
            act = next((f / n for n in ("action.yml", "action.yaml") if (f / n).is_file()), None)
            if act is None:
                return self._unres(st, f"uses: {uses}", f"local action {p} has no action.yml (not followable)")
            doc = yaml.safe_load(act.read_text(encoding="utf-8", errors="replace")) or {}
            runs = doc.get("runs") or {}
            if runs.get("using") != "composite":
                return self._unres(st, f"uses: {uses}", f"local action {p} is not a composite action (`using: "
                                                        f"{runs.get('using')}` code is not followed)")
            arel = act.relative_to(self.root).as_posix()
            for idx, sub in enumerate(runs.get("steps") or []):
                sub = sub or {}
                sst = self._state(arel, st["driver"], f"{label} > {p}[{idx}]", st["cwd"], {}, inline=True)
                if sub.get("run"):
                    self.scan(self._gha(str(sub["run"])), sst)
                if sub.get("uses"):
                    self._uses(str(sub["uses"]), sst, f"{label} > {p}[{idx}]")
            return
        if job_level:
            return self._unres(st, f"uses: {uses}", "a REMOTE reusable workflow at job level runs code this resolver "
                                                    "cannot see (fail closed: waive by name or inline the jobs)")

    # opus r5 S-2 (the declared model boundary, made fail-closed): a .py/.mjs/.js/.cjs TERMINAL that can SPAWN
    # (it mentions subprocess / child_process / spawn / exec) may run a repo script itself -- a Python driver's
    # `subprocess.run([..., "examples/x/gate.mjs"])` reaches a script OUTSIDE the file-discovery roots. Its string
    # literals naming an EXISTING repo script (as written, relative to the file, or a unique basename) are recorded
    # as file terminals (how="literal"), so an unregistered / un-EXEMPT one is RED wherever the script lives.
    _SPAWN_RE = re.compile(r"subprocess|child_process|\bspawn|\bexecFile|\bexecSync|os\.system|os\.exec")
    _LIT_RE = re.compile(r"""(['"`])([^'"`\\\n]{1,200}?)\1""")

    def _scan_literals(self) -> None:
        index: dict[str, list[str]] = {}
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if d not in PRUNE_DIRS and not d.startswith("."))
            for fn in filenames:
                if fn.endswith(SCRIPT_EXT):
                    index.setdefault(fn, []).append((Path(dirpath) / fn).relative_to(self.root).as_posix())
        for key, t in sorted(self.terminals.items()):
            # .ps1 too (opus r6 S-2): a PowerShell terminal that stages/spawns repo scripts is a sub-driver candidate
            if t["kind"] != "file" or not key.endswith((".py", ".mjs", ".js", ".cjs", ".ps1")) or t["hows"] <= {"literal"}:
                continue
            f = self.root / key
            if not f.is_file():
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
            if not self._SPAWN_RE.search(text):
                continue
            lits = self._py_strings(text) if key.endswith(".py") else [m.group(2) for m in self._LIT_RE.finditer(text)]
            for lit in sorted(set(lits)):
                lit = lit.strip().lstrip("/")
                if not lit.endswith(SCRIPT_EXT) or any(ch in lit for ch in " \n\t{}$*"):
                    continue
                cands = [lit, posixpath.normpath(posixpath.join(posixpath.dirname(key), lit))]
                if "/" not in lit and len(index.get(lit, [])) == 1:
                    cands.append(index[lit][0])
                for c in cands:
                    c = posixpath.normpath(c.replace("\\", "/"))
                    if c.startswith("..") or c == key or not (self.root / c).is_file() or not self._runnable(c):
                        continue
                    if self._third_party_bin(c) is not None:      # #567: an installed tool entry, not a repo script
                        continue
                    for d in sorted(t["drivers"]):
                        self._term(c, "file", f"{key}: {lit!r}", f"{sorted(t['chains'])[0]} > {key} (literal)", d,
                                   how="literal")
                    self.spawners.setdefault(key, set()).add(c)
                    break

    @staticmethod
    def _third_party_bin(rel: str) -> str | None:
        """#567: a resolved path INSIDE a `node_modules/` tree is an installed third-party TOOL (its package
        name -- `node_modules/vitest/vitest.mjs` -> `vitest`, `node_modules/@scope/pkg/...` -> `pkg`), never a
        repo script: it is classified exactly like the `vitest` tool bin, whether reached as a spawn literal
        (`tests/libinterop/run.mjs` running vitest's JS entry) or as `node node_modules/x/bin.mjs`. None for a
        repo path. The ONE classifier both resolution arms (`_scan_literals`, `_script`) consult, so the
        registry's verdict cannot depend on whether `npm ci` has run (the env-dependent false RED)."""
        parts = rel.replace("\\", "/").split("/")
        if "node_modules" not in parts:
            return None
        i = len(parts) - 1 - parts[::-1].index("node_modules")
        rest = parts[i + 1:]
        if not rest:
            return None
        if rest[0].startswith("@") and len(rest) > 1:
            return rest[1]
        return rest[0]

    def _runnable(self, rel: str) -> bool:
        """A literal names an INVOCATION only if the file can be run: a shebang, a `__main__` guard, a pytest module
        (run by path), or a node script that reads argv / exits. A library module (runtime/src/*.js, _pin.py) named
        by a literal is DATA the caller reads, not a spawned gate."""
        base = posixpath.basename(rel)
        if base.startswith("test_") and rel.endswith(".py"):
            return True
        head = (self.root / rel).read_text(encoding="utf-8", errors="replace")
        if head.startswith("#!"):
            return True
        if rel.endswith(".py"):
            return _has_main_guard(head)
        # #567: an ES module LIBRARY (column-0 `export` declarations, no shebang) is data the caller reads --
        # runtime/src/runtime.js mentions process.argv/process.exit for its SystemExit hook, yet nothing spawns it.
        # r1 S4 (narrowed, paired control test_567_runnable_esm_library_heuristic_is_paired): an ES-module MAIN
        # guard (`import.meta.main`, or `import.meta.url` vs `process.argv[1]`) is a runnable script even when it
        # exports, and `export` lines inside a template literal (a fixture the script WRITES, e.g.
        # tests/differential/auto_route_test.mjs) are that fixture's, not this module's.
        if "import.meta.main" in head or ("import.meta.url" in head and "process.argv[1]" in head):
            return True
        own = re.sub(r"`(?:\\.|[^`\\])*`", "``", head)
        if re.search(r"^export\s+(?:default\s+|async\s+)?(?:function|class|const|let|var|\{)", own, re.M):
            return False
        return "process.argv" in head or "process.exit(" in head

    @staticmethod
    def _py_strings(text: str) -> list[str]:
        import ast
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            return [m.group(2) for m in _Resolver._LIT_RE.finditer(text)]
        prose = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
        return [n.value for n in ast.walk(tree)                          # docstrings / bare strings are prose, not argv
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in prose]

    @staticmethod
    def _gha(s: str) -> str:
        s = re.sub(r"\$\{\{\s*github\.workspace\s*\}\}", "$GITHUB_WORKSPACE", s)
        return re.sub(r"\$\{\{[^}]*\}\}", "$__GHA_EXPR__", s)

    def _state(self, file: str, driver: str, chain: str, cwd: str, vars_: dict, inline: bool = False) -> dict:
        return {"file": file, "driver": driver, "chain": chain, "cwd": cwd, "vars": dict(vars_), "funcs": set(),
                "unset": set(), "inline": inline, "line": 0, "line_base": 0, "cond": False, "dead": False}

    def _lenient(self, text: str, st: dict) -> None:
        """A non-command workflow value (e.g. a `with: path:`): a word naming an existing repo SCRIPT is recorded
        as a file terminal (r3 R3b behaviour); nothing else is inferred from data."""
        for w in re.split(r"[\s,]+", text):
            w = self._expand(w.strip("'\""), st)
            kind, p = self._path(w, "")
            if kind == "repo" and p.endswith(SCRIPT_EXT) and (self.root / p).is_file():
                self._term(p, "file", w, st["chain"], st["driver"], how="literal")

    # ---------------------------------------------------------------- shell
    def scan(self, text: str, st: dict, script: str | None = None) -> None:
        self._depth += 1
        if self._depth > 40:
            self._unres(st, text[:80], "resolver recursion depth exceeded")
            self._depth -= 1
            return
        if script:
            st["vars"].setdefault("BASH_SOURCE", f"{ROOT_MARK}/{script}")
            st["vars"].setdefault("0", f"{ROOT_MARK}/{script}")
        # a one-line wrapper function that EXECUTES its arguments (`as_app() { sudo -u app env ... "$@"; }`) is a
        # TEMPLATE: each call site is resolved with its own argv substituted for "$@" (never skipped).
        tpl = dict(st.get("tpl") or {})

        def _templ(m):
            tpl[m.group(1)] = m.group(2)
            return f"{m.group(1)}() {{ :; }}"
        text = _FUNC_TPL_RE.sub(_templ, text)
        st["tpl"] = tpl
        events, funcs = _sh_events(text)
        st["funcs"] = st["funcs"] | funcs
        stack: list[str] = []
        for ev in events:
            if ev[0] == "push":
                stack.append(st["cwd"])
            elif ev[0] == "pop":
                if stack:
                    st["cwd"] = stack.pop()
            else:
                self.command(ev[1], st)
        self._depth -= 1

    def _sub_scan(self, subs, st: dict) -> None:
        for s in subs:
            sub = dict(st)
            sub["vars"] = dict(st["vars"])
            sub["line_base"] = max(st.get("line", 1), 1) - 1     # a `$( ... )` body's line 1 is the word's line
            self.scan(s, sub)

    def _inline(self, st: dict, chain: str) -> dict:
        """A child state for INLINE code (bash -c / eval / trap / heredoc shell / npm script): no file sites."""
        c = self._child(st, chain)
        c["inline"] = True
        return c

    def command(self, c: _Cmd, st: dict) -> None:
        # the SITE of this command (opus r6 S-1): file line + whether it runs conditionally / is dead
        st["line"] = st.get("line_base", 0) + c.line if c.line else 0
        st["cond"], st["dead"] = _is_conditional_site(c.conds), _is_dead_site(c.conds)
        st["conds"] = c.conds
        for w in c.words:
            self._sub_scan(w[2], st)
        for r in c.redirs:
            if r[2] is not None:
                self._sub_scan(r[2][2], st)
        heredoc = next((r[3]["body"] for r in c.redirs if r[3] is not None), None)
        words = list(c.words)
        env: dict = {}
        while words and _ASSIGN.match(words[0][1]) and not (words[0][1].startswith("=")):
            name, _, val = words[0][1].partition("=")
            env[name.rstrip("+").split("[", 1)[0]] = val
            words = words[1:]
        if not words:                                  # a plain assignment
            for k, v in env.items():
                if v.startswith("(") and v.endswith(")"):              # a bash ARRAY: `${K[@]}` = its elements
                    inner = v[1:-1].replace('"', "").strip()
                    if (st.get("file"), k) in ARGV_INTERPRETERS and inner:
                        # the caller's trailing interpreter argv (`("$@")`) or the script's own python fallback
                        if inner in ("$@", "$*"):
                            self.argv_interp_used.add((st.get("file"), k))
                        inner = "python"
                    v = inner
                st["vars"][k] = v
                st["unset"].discard(k)
            return
        argv_raw = [w[1] for w in words]
        if env:                                        # VAR=v cmd: the child (a recursed script) sees VAR
            sub = self._child(st, st["chain"])
            for k, v in env.items():
                sub["vars"][k] = self._expand(v, st) if DYN not in self._expand(v, st) else v
            before = st["cwd"]
            self.dispatch(argv_raw, sub, c.text, heredoc, env)
            st["cwd"] = before
            return
        self.dispatch(argv_raw, st, c.text, heredoc, env)

    def dispatch(self, argv: list, st: dict, text: str, heredoc, env: dict) -> None:
        # wrappers that precede the real argv[0]
        while argv:
            a0 = argv[0]
            if a0 in ("exec", "time", "nohup", "builtin", "stdbuf"):
                argv = argv[1:]
            elif a0 == "gate" and len(argv) > 2:           # opus r7 B-2: the receipt wrapper `gate <id> <cmd...>`
                site = self._site(st)
                gid, at, inst = argv[1].partition("@")
                if site:
                    self.wrapped[site] = gid
                    if at:
                        self.instanced[site] = inst
                argv = argv[2:]
            elif a0 == "gate_control" and len(argv) > 2:   # opus r8 S-1: the control wrapper `gate_control <id> <cmd...>`
                argv = argv[2:]
            elif a0 == "gate_publish":                       # `gate_publish <cmd...>`: verify-then-run
                argv = argv[1:]
            elif a0 == "gate_skip":                          # a SKIP receipt line: no command runs
                return
            elif a0 == "env":
                argv = argv[1:]
                while argv and (argv[0].startswith("-") or _ASSIGN.match(argv[0])):
                    if argv[0] in ("-u", "-C", "-S"):
                        argv = argv[1:]
                    argv = argv[1:]
            elif a0 == "sudo":
                argv = argv[1:]
                while argv and argv[0].startswith("-"):
                    if argv[0] in ("-u", "-g", "-C", "-h", "-p", "-U", "-r", "-t"):
                        argv = argv[1:]
                    argv = argv[1:]
            elif a0 == "timeout":
                argv = argv[1:]
                while argv and argv[0].startswith("-"):
                    if argv[0] in ("-s", "-k", "--signal", "--kill-after"):
                        argv = argv[1:]
                    argv = argv[1:]
                argv = argv[1:]                                     # the duration
            elif a0 == "nice":
                argv = argv[1:]
                if argv and argv[0] == "-n":
                    argv = argv[2:]
            elif a0 == "command" and len(argv) > 1 and argv[1] not in ("-v", "-V"):
                argv = argv[1:]
            elif a0 == "xargs":
                argv = argv[1:]
                while argv and argv[0].startswith("-"):
                    if argv[0] in ("-I", "-n", "-P", "-d", "-L", "-s", "-a", "-E"):
                        argv = argv[1:]
                    argv = argv[1:]
            elif _ASSIGN.match(a0):
                argv = argv[1:]
            else:
                break
        if not argv:
            return
        raw0 = argv[0]
        a0 = self._expand(raw0, st)
        if DYN in a0:
            base = a0.replace("\\", "/").rsplit("/", 1)[-1]
            bname = base[:-4] if base.lower().endswith(".exe") else base
            if DYN in base or "/" not in a0.replace("\\", "/") or bname.endswith(SCRIPT_EXT) or not (
                    bname in _NONEXEC or bname in _TOOL_BINS or bname in _PRODUCT_BINS or _PY_NAMES.match(bname)
                    or bname in ("node", "nodejs", "pip", "pip3")):
                return self._unres(st, text, f"DYNAMIC command name {raw0!r} (not resolvable to a known command)")
            a0 = bname                         # e.g. "$VENV/bin/python": the binary is known by its name
        a0 = a0.strip()
        if " " in a0:                                  # an unquoted `$ORACLE` -> "py -3.14"
            argv = a0.split() + argv[1:]
            a0 = argv[0]
        name = posixpath.basename(a0.replace("\\", "/"))
        name = name[:-4] if name.lower().endswith(".exe") else name
        if a0 in (st.get("tpl") or {}):
            args = " ".join('"' + a.replace('"', '\\"') + '"' for a in argv[1:])
            code = st["tpl"][a0].replace('"$@"', args).replace("$@", args)
            return self.scan(code, self._inline(st, f"{st['chain']} > {a0}()"))
        if a0 in st["funcs"]:
            return                                              # its body was scanned where it is defined
        pathish = "/" in a0 or a0.endswith(SCRIPT_EXT)
        known = (name in _NONEXEC or name in _TOOL_BINS or name in _PRODUCT_BINS or _PY_NAMES.match(name)
                 or name in ("node", "nodejs", "bash", "sh", "zsh", "dash", "pwsh", "powershell", "npm", "npx",
                             "cargo", "lake", "pipx", "pip", "pip3", "docker", "cd", "source", ".", "eval",
                             "pnpm", "yarn"))
        if pathish and not (known and not a0.endswith(SCRIPT_EXT)):
            return self._script(a0, argv[1:], st, text, how="exec")
        if not known:
            kind, p = self._path(a0, st["cwd"])
            if kind == "repo" and (self.root / p).is_file():
                return self._script(a0, argv[1:], st, text, how="exec")
            return self._unres(st, text, f"UNKNOWN command {name!r} -- not a known tool/utility, not a repo "
                                         f"script (add it to the resolver vocabulary in a reviewed change)")
        args = argv[1:]
        if name == "cd":
            tgt = self._expand(args[0], st) if args else ROOT_MARK
            kind, p = self._path(tgt, st["cwd"])
            st["cwd"] = p if kind == "repo" else f"ext:{args[0] if args else ''}"
            return
        if name in (".", "source"):
            if not args:
                return
            tgt = self._expand(args[0], st)
            if tgt.endswith("/bin/activate"):
                return                                          # a venv activation
            return self._script(args[0], args[1:], st, text, how="source")
        if name == "eval":
            code = " ".join(self._expand(a, st) for a in args)
            if DYN in code:
                return self._unres(st, text, "eval of a DYNAMIC string")
            return self.scan(code, self._inline(st, f"{st['chain']} > eval"))
        if name == "unset":
            for a in args:
                st["vars"].pop(a, None)
                st["unset"].add(a)
            return
        if name in ("export", "local", "declare", "typeset", "readonly"):
            for a in args:
                if _ASSIGN.match(a):
                    k, _, v = a.partition("=")
                    st["vars"][k.rstrip("+")] = v
                    st["unset"].discard(k.rstrip("+"))
            return
        if name == "find":
            for i, a in enumerate(args):
                if a in ("-exec", "-execdir", "-ok", "-okdir"):
                    sub = []
                    for b in args[i + 1:]:
                        if b in (";", "+"):
                            break
                        sub.append(b)
                    if sub:
                        self.dispatch(sub, st, text, None, {})
            return
        if name == "docker":
            return self._unres(st, text, "container command (docker): its in-container argv is not followed")
        # opus r5 N-1: four "non-exec" utilities can EXECUTE a string -- follow `trap` (its handler is a static
        # string, re-scanned like `eval`); fail closed on awk `system(`, a sed `e` command and a git `!` alias.
        if name == "trap":
            if args and not args[0].startswith("-") and args[0] not in ("", "-"):
                code = self._expand(args[0], st)
                if DYN in code:
                    # the handler TEXT is static (`trap 'rm -rf "$TMP"' EXIT`): scan it raw -- its words expand when
                    # dispatched, so a dynamic COMMAND name is still RED there; a raw `$` handler stays RED here
                    raw = args[0].strip()
                    if not raw or raw.startswith("$"):
                        return self._unres(st, text, "trap handler is a DYNAMIC string")
                    code = raw
                return self.scan(code, self._inline(st, f"{st['chain']} > trap"))
            return
        if name == "awk" and any("system(" in self._expand(a, st) for a in args):
            return self._unres(st, text, "awk `system(...)` executes a command this resolver does not follow")
        if name == "sed" and any(_SED_EXEC.search(a) for a in args if not a.startswith("-") and not (self.root / a).exists()):
            return self._unres(st, text, "sed `e` command executes its pattern space as a command (not followed)")
        if name == "git" and (any(a.startswith("alias.") and "=!" in a for a in args)
                              or any(a.startswith("alias.") and args[i + 1:i + 2] and args[i + 1].startswith("!")
                                     for i, a in enumerate(args))):
            return self._unres(st, text, "git alias executing a shell command (`!...`) is not followed")
        if name in _NONEXEC:
            return
        if name in _PRODUCT_BINS:
            return                                              # the product itself (not a verifier file)
        if _PY_NAMES.match(name):
            return self._python(args, st, text, heredoc)
        if name in ("node", "nodejs"):
            return self._node(args, st, text)
        if name in ("bash", "sh", "zsh", "dash"):
            return self._shell(args, st, text, heredoc)
        if name in ("pwsh", "powershell"):
            return self._pwsh(args, st, text)
        if name in ("npm", "pnpm", "yarn"):
            return self._npm(name, args, st, text)
        if name == "npx":
            return self._npx(args, st, text)
        if name == "cargo":
            sub = next((a for a in args if not a.startswith(("-", "+"))), None)
            if sub in _CARGO_BUILD or (sub == "fmt" and "--check" not in args) or (
                    sub == "kani" and args[args.index("kani") + 1:args.index("kani") + 2] == ["setup"]):
                return                                          # a build / formatter / toolchain provisioning
            if sub in _CARGO_TERMINAL:
                return self._tool(f"cargo {sub}", ["cargo", *args], st)
            return self._unres(st, text, f"cargo sub-command {sub!r} is not in the resolver vocabulary")
        if name == "lake":
            sub = args[0] if args else "build"
            if sub == "env":
                return self.dispatch(args[1:], st, text, heredoc, env) if len(args) > 1 else None
            return self._tool(f"lake {sub}", ["lake", *args], st)
        if name == "pipx":
            if args and args[0] == "run":
                tool = next((a for a in args[1:] if not a.startswith("-")), "?").split("==")[0]
                return self._tool(f"pipx run {tool}", ["pipx", *args], st)
            return
        if name in ("pip", "pip3"):
            return
        if name in _TOOL_BINS:
            return self._bin(name, args, st, text)
        return self._unres(st, text, f"no resolution rule for {name!r}")

    def _child(self, st: dict, chain: str, cwd: str | None = None, file: str | None = None) -> dict:
        c = dict(st)
        c["vars"] = dict(st["vars"])
        c["chain"] = chain
        c["unset"] = set(st["unset"])
        if cwd is not None:
            c["cwd"] = cwd
        if file is not None:
            c["file"] = file
        return c

    def _tool(self, tool: str, argv: list, st: dict) -> None:
        key = f"run:{self._cwd_label(st['cwd'])}:{tool}"
        self._term(key, "tool", " ".join(self._expand(a, st) for a in argv), st["chain"], st["driver"], how="tool",
                   site=self._site(st), cond=st.get("cond", False), dead=st.get("dead", False))

    def _bin(self, name: str, args: list, st: dict, text: str) -> None:
        sub = next((a for a in args if not a.startswith("-")), None)
        if name in _BUILD_BIN_SUBS and sub in _BUILD_BIN_SUBS[name]:
            return                                              # a build / browser-provisioning step
        simple = sub if (sub and re.fullmatch(r"[a-z][a-z-]*", sub)) else None
        return self._tool(f"{name} {simple}" if simple else name, [name, *args], st)

    def _script(self, raw: str, args: list, st: dict, text: str, how: str) -> None:
        w = self._expand(raw, st)
        kind, p = self._path(w, st["cwd"])
        if kind != "repo":
            return self._unres(st, text, f"script path {raw!r} is {'DYNAMIC' if kind == 'dyn' else 'outside the repo'}")
        tool = self._third_party_bin(p)
        if tool is not None:                                       # #567: `node node_modules/vitest/vitest.mjs run`
            return self._bin(tool, args, st, text)
        f = self.root / p
        # opus r7 B-1: an invocation guarded on the script's own EXISTENCE (`if [ -f p ]; then ... p`) -- recorded;
        # legitimate only for a scrub-stripped file (check R3 binds it), and on a PUBLIC tree that stripped script is
        # absent by design, never an unresolved invocation
        guarded = any(("-f " in x or "-e " in x or "-x " in x) and (p in x or raw in x) for x in st.get("conds", ()))
        if guarded:
            self.guarded.append((st["file"], p, st["chain"]))
        if not f.is_file():
            if guarded and self.kind == "public":
                return
            return self._unres(st, text, f"script {p} does NOT exist (from {raw!r})")
        argv = [self._expand(a, st) for a in args]
        self._term(p, "file", " ".join([p, *argv]), st["chain"], st["driver"], how=how,
                   site=self._site(st), cond=st.get("cond", False), dead=st.get("dead", False))
        self.invocations.append((p, argv, st["chain"], st["driver"], self._site(st)))
        head = f.read_text(encoding="utf-8", errors="replace")[:200]
        if p.endswith(".sh") or re.match(r"#!\s*/(?:usr/)?(?:bin/)?(?:env\s+)?(?:ba|z|da)?sh\b", head) or how == "source":
            self._recurse(p, argv, st, same_scope=(how == "source"))

    def _recurse(self, p: str, argv: list, st: dict, same_scope: bool = False) -> None:
        # a `source`d library is scanned in EVERY driver's scope (its functions must be defined per driver; the
        # receipt library is sourced by all four) -- keyed by driver; an executed script once per (path, cwd)
        key = (p, st["cwd"], st["driver"] if same_scope else "")
        if key in self._seen:
            return
        self._seen.add(key)
        child = st if same_scope else self._child(st, f"{st['chain']} > {p}", file=p)
        if not same_scope:
            for i, a in enumerate(argv, start=1):
                child["vars"][str(i)] = a
        text = (self.root / p).read_text(encoding="utf-8", errors="replace")
        # the recursed script's lines are ITS OWN lines (a `source`d file shares scope but not line numbers)
        saved = {k: child.get(k) for k in ("file", "inline", "line_base", "line")}
        child.update({"file": p, "inline": False, "line_base": 0, "line": 0})
        self.scan(text, child, script=p)
        if same_scope:
            child.update(saved)

    def _python(self, args: list, st: dict, text: str, heredoc) -> None:
        i = 0
        while i < len(args):
            a = args[i]
            if a in ("-c",):
                self.inline += 1
                return
            if a == "-":
                self.inline += 1
                return
            if a == "-m" or (a.startswith("-m") and len(a) > 2):
                mod = args[i + 1] if a == "-m" and i + 1 < len(args) else a[2:]
                return self._pymod(mod, args[i + 2 if a == "-m" else i + 1:], st, text)
            if a in ("-W", "-X"):
                i += 2
                continue
            if a.startswith("-"):
                i += 1
                continue
            return self._script(a, args[i + 1:], st, text, how="python")
        if heredoc is not None:
            self.inline += 1
            return
        return self._unres(st, text, "python with no script/-m/-c (interactive?)")

    def _pymod_file(self, m: str, rest: list, st: dict, text: str) -> None:
        rel = m.replace(".", "/") + ".py"
        if (self.root / rel).is_file():
            self._script(f"{ROOT_MARK}/{rel}", rest, st, text, how="python -m")
        else:
            self._unres(st, text, f"python -m {m}: the wrapper module is missing")

    def _pymod(self, mod: str, rest: list, st: dict, text: str) -> None:
        m = self._expand(mod, st)
        if DYN in m:
            return self._unres(st, text, f"python -m with a DYNAMIC module {mod!r}")
        if m in PY_WRAPPER_MODULES and "--" in rest:
            k = rest.index("--")
            self._pymod_file(m, rest[:k], st, text)
            return self.dispatch(rest[k + 1:], st, text, None, {})
        base = m.replace(".", "/")
        for d in ([st["cwd"]] if not st["cwd"].startswith("ext:") else []) + [""]:
            for cand in (f"{base}.py", f"{base}/__main__.py"):
                rel = posixpath.normpath(posixpath.join(d, cand)) if d else cand
                if (self.root / rel).is_file():
                    return self._script(f"{ROOT_MARK}/{rel}", rest, st, text, how="python -m")
        top = m.split(".")[0]
        if m in _PY_EXT_NONEXEC or top in _PY_EXT_NONEXEC:
            return
        if m == "playwright":
            return self._bin("playwright", rest, st, text)
        if m in _PY_EXT_TEST:
            return self._targets(m, rest, st, text)
        if m in _TOOL_BINS:
            return self._tool(m, [m, *rest], st)
        return self._unres(st, text, f"python -m {m}: neither a repo module nor a known external module")

    def _targets(self, runner: str, rest: list, st: dict, text: str, argopts=_PYTEST_ARGOPTS) -> None:
        """A test runner's path targets (pytest / node --test): each is a file/dir terminal; none -> the cwd."""
        found, i = [], 0
        while i < len(rest):
            a = rest[i]
            if a == "--":
                i += 1
                continue
            if a in argopts:
                i += 2
                continue
            if a.startswith("-"):
                i += 1
                continue
            for w in self._expand(a, st).split():
                pth = w.split("::", 1)[0]
                kind, p = self._path(pth, st["cwd"])
                if kind != "repo" or not (self.root / p).exists():
                    self._unres(st, text, f"{runner} target {a!r} does not resolve to a repo file/dir")
                    continue
                found.append(p)
            i += 1
        if not found:
            if st["cwd"].startswith("ext:"):
                return self._unres(st, text, f"{runner} with no target in an external directory")
            found = [st["cwd"] or "."]
        for p in found:
            self._term(p, "dir" if (self.root / p).is_dir() else "file", f"{runner} {p}", st["chain"], st["driver"], how=runner,
                       site=self._site(st), cond=st.get("cond", False), dead=st.get("dead", False))

    def _node(self, args: list, st: dict, text: str) -> None:
        if "--test" in args:
            return self._targets("node --test", [a for a in args if a != "--test"], st, text,
                                 argopts=frozenset({"--import", "--require", "-r", "--test-name-pattern",
                                                    "--test-reporter", "--test-reporter-destination"}))
        i = 0
        while i < len(args):
            a = args[i]
            if a in ("-e", "--eval", "-p", "--print"):
                self.inline += 1
                return
            if a in ("--import", "--require", "-r", "--loader", "--experimental-loader", "--env-file"):
                i += 2
                continue
            if a in ("--version", "-v"):
                return
            if a.startswith("-"):
                i += 1
                continue
            return self._script(a, args[i + 1:], st, text, how="node")
        return self._unres(st, text, "node with no script/-e")

    def _shell(self, args: list, st: dict, text: str, heredoc) -> None:
        i = 0
        while i < len(args):
            a = args[i]
            if a == "-c":
                code = args[i + 1] if i + 1 < len(args) else ""
                return self.scan(code, self._inline(st, f"{st['chain']} > sh -c"))
            if a == "-n":
                return                                          # syntax check only
            if a == "-o":
                i += 2
                continue
            if a.startswith("-") or a.startswith("+"):
                i += 1
                continue
            return self._script(a, args[i + 1:], st, text, how="shell")
        if heredoc is not None:
            return self.scan(heredoc, self._inline(st, f"{st['chain']} > sh <<heredoc"))
        return self._unres(st, text, "a shell with no script / -c code")

    def _pwsh(self, args: list, st: dict, text: str) -> None:
        for i, a in enumerate(args):
            if a.lower() in ("-file", "-f") and i + 1 < len(args):
                w = self._expand(args[i + 1], st)
                kind, p = self._path(w, st["cwd"])
                if kind != "repo" or not (self.root / p).is_file():
                    return self._unres(st, text, f"pwsh -File {args[i + 1]!r} does not resolve to a repo file")
                self._term(p, "file", " ".join([p, *args[i + 2:]]), st["chain"], st["driver"], how="pwsh -File",
                           site=self._site(st), cond=st.get("cond", False), dead=st.get("dead", False))
                return
            if a.lower() in ("-command", "-c", "-encodedcommand", "-e"):
                self.inline += 1
                return
        return self._unres(st, text, "pwsh with no -File / -Command")

    # ---------------------------------------------------------------- npm
    def _pkg(self, st: dict, text: str, prefix: str | None) -> tuple[str | None, dict | None]:
        d = st["cwd"]
        if prefix is not None:
            kind, p = self._path(self._expand(prefix, st), st["cwd"])
            if kind != "repo":
                self._unres(st, text, f"npm --prefix {prefix!r} is not a repo directory")
                return None, None
            d = p
        if d.startswith("ext:"):
            return d, None
        pj = self.root / d / "package.json" if d else self.root / "package.json"
        if not pj.is_file():
            return d, None
        try:
            return d, json.loads(pj.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self._unres(st, text, f"{pj.relative_to(self.root).as_posix()} is unreadable")
            return None, None

    def _workspace(self, d: str, pkg: dict, name: str, st: dict, text: str) -> tuple[str | None, dict | None]:
        cand = posixpath.normpath(posixpath.join(d, name)) if d else name
        if (self.root / cand / "package.json").is_file():
            return cand, json.loads((self.root / cand / "package.json").read_text(encoding="utf-8"))
        for pat in (pkg.get("workspaces") or []):
            for sub in sorted((self.root / (d or ".")).glob(pat)):
                pj = sub / "package.json"
                if pj.is_file():
                    j = json.loads(pj.read_text(encoding="utf-8"))
                    if j.get("name") == name:
                        return sub.relative_to(self.root).as_posix(), j
        self._unres(st, text, f"npm workspace {name!r} does not resolve under {d or '.'}")
        return None, None

    def _npm_scripts(self, d: str, pkg: dict, names, st: dict, text: str, required: str | None) -> None:
        scripts = pkg.get("scripts") or {}
        pj = f"{d}/package.json" if d else "package.json"
        if required is not None and required not in scripts:
            return self._unres(st, text, f"npm script {required!r} is NOT defined in {pj}")
        for nm in names:
            if nm in scripts:
                child = self._child(st, f"{st['chain']} > npm {nm} ({pj})", cwd=d, file=pj)
                child["vars"] = {}
                child["inline"] = True                          # a package.json script string has no file lines
                self.scan(str(scripts[nm]), child)

    def _npm(self, tool: str, args: list, st: dict, text: str) -> None:
        prefix, ws, pos, if_present, glob_ = None, None, [], False, False
        i = 0
        while i < len(args):
            a = args[i]
            if a in ("--prefix", "-C"):
                prefix = args[i + 1] if i + 1 < len(args) else ""
                i += 2
                continue
            if a.startswith("--prefix="):
                prefix = a.split("=", 1)[1]
            elif a in ("-w", "--workspace"):
                ws = args[i + 1] if i + 1 < len(args) else ""
                i += 2
                continue
            elif a.startswith("--workspace="):
                ws = a.split("=", 1)[1]
            elif a in ("--workspaces", "-ws"):
                return self._unres(st, text, "npm --workspaces (all workspaces) is not resolved; name one with -w")
            elif a in _NPM_VALUE_OPTS:
                i += 2
                continue
            elif a == "--if-present":
                if_present = True
            elif a in ("-g", "--global", "--location=global"):
                glob_ = True
            elif a == "--":
                pos += args[i:]
                break
            elif not a.startswith("-"):
                pos.append(a)
            i += 1
        if tool != "npm":
            return self._unres(st, text, f"{tool} is not in the resolver vocabulary (npm only)")
        if not pos:
            return self._unres(st, text, "npm with no sub-command")
        sub = pos[0]
        if sub in _NPM_NONEXEC:
            return
        if sub in ("exec", "x"):
            return self._npx(args[args.index(sub) + 1:], st, text)
        d, pkg = self._pkg(st, text, prefix)
        if d is None:
            return
        if ws is not None:
            if pkg is None:
                return self._unres(st, text, f"npm -w {ws!r} with no package.json in {d or '.'}")
            d, pkg = self._workspace(d, pkg, ws, st, text)
            if d is None:
                return
        if sub in _NPM_LIFECYCLE:
            if glob_ or len(pos) > 1 or pkg is None:
                return                                  # installing named packages / globally: no local scripts
            return self._npm_scripts(d, pkg, _NPM_LIFECYCLE[sub], st, text, None)
        if sub in _NPM_RUN:
            name = _NPM_RUN[sub] or (pos[1] if len(pos) > 1 else None)
            if name is None:
                return self._unres(st, text, "npm run with no script name")
            if pkg is None:
                return self._unres(st, text, f"npm {sub} {name}: no package.json in {d or '.'}")
            if if_present and name not in (pkg.get("scripts") or {}):
                return
            return self._npm_scripts(d, pkg, (f"pre{name}", name, f"post{name}"), st, text, required=name)
        return self._unres(st, text, f"npm sub-command {sub!r} is not in the resolver vocabulary")

    def _npx(self, args: list, st: dict, text: str) -> None:
        i, pkg_bin = 0, None
        while i < len(args):
            a = args[i]
            if a in ("-p", "--package"):
                i += 2
                continue
            if a.startswith("--package="):
                pkg_bin = a
            elif not a.startswith("-"):
                break
            i += 1
        if i >= len(args):
            return self._unres(st, text, "npx with no command")
        name = args[i]
        if name in _PRODUCT_BINS:
            return
        if name in _TOOL_BINS or re.fullmatch(r"[a-z][a-z0-9-]*", name):
            return self._bin(name, args[i + 1:], st, text)
        return self._unres(st, text, f"npx {name!r}: not a resolvable package binary")


def resolve_invocations(root: Path, eps: tuple | None = None) -> _Resolver:
    return _Resolver(root).run(eps if eps is not None else DRIVERS)


def invoked_scripts(root: Path, eps: tuple | None = None) -> dict[str, set]:
    """{repo-relative file/dir: {drivers}} for every FILE terminal the transitive resolver reaches (r3 API)."""
    r = resolve_invocations(root, eps)
    return {k: set(t["drivers"]) for k, t in r.terminals.items() if t["kind"] != "tool"}


def _flat_cmds(text: str, events: list | None = None) -> list:
    """Every simple command of a shell text, incl. those inside command substitutions (with their conditions)."""
    out = []
    events = _sh_events(text)[0] if events is None else events
    for ev in events:
        if ev[0] != "cmd":
            continue
        out.append(ev[1])
        for w in ev[1].words:
            for sub in w[2]:
                out += [dataclasses.replace(c, conds=ev[1].conds + c.conds, loops=ev[1].loops + c.loops)
                        for c in _flat_cmds(sub)]
    return out


def _logical_lines(lines: list[str]) -> list[str]:
    out, cur = [], ""
    for ln in lines:
        if ln.rstrip().endswith("\\"):
            cur += ln.rstrip()[:-1] + " "
        else:
            out.append(cur + ln)
            cur = ""
    if cur:
        out.append(cur)
    return out


_LEAN_CMD = re.compile(r"(?:^|\s)(?:python3?\s+)?(?:\./\.lake/build/bin/)?(?P<cmd>(?:[\w./-]+\.py|expanddiff|lake)\b[^\n]*)")
# ci.yml spelling -> the local equivalent (the sync step emits+diffs; lean_gate uses the read-only `check`).
LEAN_EQUIV = {"comparator/axiom_footprint.py emit --no-build": "comparator/axiom_footprint.py check --no-build"}


def ci_verification_commands(ci_text: str) -> list[str]:
    """The gate commands of ci.yml's `verification` job (ci.yml is FROZEN; this READS it)."""
    import yaml  # the pip gate's test extra + release env provide PyYAML (lint_release_workflows uses it)
    job = (yaml.safe_load(ci_text) or {}).get("jobs", {}).get("verification")
    if not job:
        return ["<<ci.yml has no `verification` job>>"]
    cmds = []
    for st in job.get("steps", []):
        for ln in (st.get("run") or "").splitlines():
            s = ln.strip()
            if not s or s.startswith(("#", "cp ", "if ", "fi", "echo", "exit", "curl", "./elan-init", "cargo ")):
                continue
            m = _LEAN_CMD.search(s)
            if m and (".py" in m.group("cmd") or m.group("cmd").startswith(("expanddiff", "lake build"))):
                c = " ".join(m.group("cmd").split())
                c = c.replace("verification/", "")
                cmds.append(LEAN_EQUIV.get(c, c))
    return cmds


def lean_parity(root: Path, lean_ep: str = "scripts/lean_gate.sh") -> list[str]:
    ci = root / EP["ci.yml"]
    lg = root / lean_ep
    if not ci.is_file():
        return [f"R5 {EP['ci.yml']} missing -- Lean parity unverifiable"]
    if not lg.is_file():
        return [f"R5 {lean_ep} missing -- the local Lean authority is gone"]
    local = " ".join(" ".join(c.text.replace("\\\n", " ") for c in _flat_cmds(lg.read_text(encoding="utf-8"))
                              if c.words and not _SH_PROSE.match(c.words[0][1])).split()).replace("verification/", "")
    cmds = ci_verification_commands(ci.read_text(encoding="utf-8"))
    if not cmds:
        return ["R5 ci.yml `verification` job yields ZERO gate commands -- parity would be vacuous"]
    return [f"R5 ci.yml `verification` runs `{c}` but {lean_ep} (the local release authority) does NOT"
            for c in cmds if c not in local]


# ------------------------------------------------------------------------------------------ drills
@dataclass
class Drill:
    tier: str                              # py | node | bin | lean
    setup: Callable[[Path, Path], None]    # (repo, tmp) -> copy inputs
    run: Callable[[Path, Path], list]      # (repo, tmp) -> argv (cwd = tmp)
    mutate: Callable[[Path], None]         # (tmp) -> ONE mutation
    # REQUIRED (opus r3 S1): the SPECIFIC text(s) the RED run must contain (stdout+stderr). A drill that
    # pins no reason would count a crash / parse error / missing import as "RED" -- a wrong-reason RED.
    expect: str | tuple = ""
    env: Callable[[Path], dict] | None = None
    rc: int | None = 1                     # the exact RED exit code (None: any nonzero, reasoned per drill)
    forbid: tuple = ()                     # text that must NOT appear in the RED run (a wrong-reason RED)
    scope: str = "public"                  # "dev": the gate is stripped from the public mirror (see R4)
    # GATE-VACUITY TWINS (opus r3 B1): (name, fn(tmp)) mutations of the GATE ITSELF (applied after setup).
    # Under each twin the drill must FAIL (the gate no longer detects the planted violation) -- this proves
    # the drill exercises the property it is registered for, not an incidental RED path.
    twins: tuple = ()
    # opus r5 N-3: text(s) the GREEN-BEFORE run must print (a narrowed gate that is green on FEWER inputs is caught
    # here -- "count, don't time"); a callable is evaluated after setup (the count is pinned from the repo).
    green_expect: tuple = ()


def _expects(d: Drill) -> tuple:
    exp = (d.expect,) if isinstance(d.expect, str) else tuple(d.expect)
    return tuple(e() if callable(e) else e for e in exp)


def _green_expects(d: Drill) -> tuple:
    return tuple(e() if callable(e) else e for e in d.green_expect)


# A RED run containing any of these crashed or failed to load -- it is NOT the planted-violation RED.
CRASH_MARKERS = ("Traceback (most recent call last)", "ModuleNotFoundError", "ImportError:", "SyntaxError:",
                 "ERR_MODULE_NOT_FOUND", "panicked at", "[GATE-ERROR] unexpected")


def _py() -> list[str]:
    return shlex.split(os.environ.get("PYTHS_REGISTRY_PYTHON") or shlex.quote(sys.executable))


def _spawn_mod():
    """tests/conformance/spawn.py -- home of THE oracle-command splitter (split_command), loaded by path."""
    import importlib.util
    f = Path(__file__).resolve().parents[1] / "tests" / "conformance" / "spawn.py"
    spec = importlib.util.spec_from_file_location("_gate_registry_spawn", f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _oracle() -> list[str]:
    # THE quote-aware splitter (tests/conformance/spawn.py split_command; codex r12 C3): a Windows path keeps its
    # backslashes AND a quoted path with spaces (`"C:/Program Files/.../python.exe" -I`) stays one word
    return _spawn_mod().oracle_argv()


def _pyths(repo: Path) -> str:
    exe = "pyths.exe" if os.name == "nt" else "pyths"
    for cand in (os.environ.get("PYTHS_BIN"), os.environ.get("PYTHSCRIBE_PYTHS"),
                 str(repo / "target" / "release" / exe), str(repo / "target" / "debug" / exe)):
        if cand and Path(cand).is_file():
            return cand
    raise DrillPrereq(f"no pyths binary (set PYTHS_BIN or build target/release/{exe})")


class DrillPrereq(Exception):
    pass


def _copy(repo: Path, tmp: Path, rels) -> None:
    for rel in rels:
        src = repo / rel
        dst = tmp / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "node_modules"))
        else:
            shutil.copy2(src, dst)


def _py_closure(repo: Path, entry: str) -> list[str]:
    """relfix: THE in-repo import closure of a Python entry script, as repo-relative paths (the entry included): every
    module it imports that resolves to a file of ``repo`` -- through the entry's own directory (sys.path[0]), the repo
    root, or a directory it puts on sys.path (`sys.path.insert(i, X)` / `.append(X)`, X evaluated over the module's
    `NAME = <path expression>` assignments) -- transitively. A drill copies exactly this set, so a new import in the
    gated script reaches the drill's copy with no edit at the drill (the hand list of `_message_setup` lost
    tests/differential/oracle_python.py). Fail-closed: a sys.path entry it cannot evaluate raises."""
    import ast
    root = repo.resolve()

    def ev(node, env, here):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            if node.id == "__file__":
                return here
            if node.id in env:
                return env[node.id]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return Path(ev(node.left, env, here)) / ev(node.right, env, here)
        if isinstance(node, ast.Attribute) and node.attr == "parent":
            return Path(ev(node.value, env, here)).parent
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "parents":
            return Path(ev(node.value.value, env, here)).parents[ev(node.slice, env, here)]
        if isinstance(node, ast.Constant) and isinstance(node.value, int):
            return node.value
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
            if name in ("str", "Path", "abspath", "realpath", "resolve", "absolute", "dirname", "join", "fspath"):
                args = [ev(a, env, here) for a in node.args]
                if isinstance(f, ast.Attribute) and name in ("resolve", "absolute"):
                    return Path(ev(f.value, env, here)).resolve()
                if name == "dirname":
                    return Path(args[0]).parent
                if name == "join":
                    return Path(*args)
                return Path(args[0]).resolve() if name in ("abspath", "realpath") else (str(args[0]) if name in ("str", "fspath") else Path(args[0]))
        raise ValueError(ast.unparse(node))

    out, todo = set(), [entry]
    while todo:
        rel = todo.pop()
        if rel in out:
            continue
        out.add(rel)
        p = root / rel
        if p.suffix != ".py":
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=rel)
        here = p.resolve()
        env, dirs = {}, [p.parent, root]
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                try:
                    env[node.targets[0].id] = ev(node.value, env, here)
                except (ValueError, TypeError, IndexError, KeyError):
                    pass
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("insert", "append")
                    and ast.unparse(node.func.value) == "sys.path"):
                try:
                    dirs.append(Path(ev(node.args[-1], env, here)))
                except (ValueError, TypeError, IndexError, KeyError) as e:
                    raise RuntimeError(f"_py_closure: {rel}: cannot evaluate sys.path entry {e}") from None
        names = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names += [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level:
                base = p.parent
                for _ in range(node.level - 1):
                    base = base.parent
                mod = (node.module or "").split(".") if node.module else []
                names += [".".join([*base.relative_to(root).parts, *mod, a.name]) for a in node.names]
                names.append(".".join([*base.relative_to(root).parts, *mod]))
                dirs.append(root)
        for name in names:
            parts = [x for x in name.split(".") if x]
            for d in dirs:
                for i in range(1, len(parts) + 1):
                    for cand in (Path(d, *parts[:i]).with_suffix(".py"), Path(d, *parts[:i], "__init__.py")):
                        c = cand.resolve()
                        if c.is_file() and c.is_relative_to(root):
                            todo.append(c.relative_to(root).as_posix())
    return sorted(out)


def _append(rel: str, text: str) -> Callable[[Path], None]:
    def m(tmp: Path) -> None:
        p = tmp / rel
        p.write_text(p.read_text(encoding="utf-8") + text, encoding="utf-8", newline="\n")
    return m


GEN_INPUTS = {
    "dict": ("crates/pyths_expand/src/strings.rs", "DictData.lean"),
    "kwarg": ("crates/pyths_expand/src/kwargs.rs", "KwargData.lean"),
    "tiera": ("crates/pyths_expand/src/presets.rs", "crates/pyths_expand/src/decorators.rs", "TierAData.lean"),
    "hook": ("crates/pyths_expand/src/hooks.rs", "HookData.lean"),
    "idiom": ("verification/idiom-table.toml", "IdiomData.lean"),
    "message": ("verification/message-table.json", "MessageData.lean"),
    # #jsrt: the table is itself generated by the shipped compiler (cargo in-sync test); this gate binds the Lean copy
    "reserved": ("verification/reserved-names.txt", "ReservedData.lean"),
}


def _gen_drill(name: str) -> Drill:
    ins = GEN_INPUTS[name]
    lean = "verification/" + ins[-1]
    return Drill(
        tier="py",
        setup=lambda repo, tmp: _copy(repo, tmp, [*_py_closure(repo, f"verification/gen-{name}-data.py"), lean,
                                                  *[i for i in ins[:-1]]]),
        run=lambda repo, tmp: [*_py(), str(tmp / f"verification/gen-{name}-data.py"), "--check"],
        mutate=_append(lean, "-- planted drift (gate_registry drill)\n"),
        # the generator's OWN staleness verdict (opus r3 S1) -- never "any nonzero exit"
        expect=f"{ins[-1]} is out of date" if name == "message" else f"{ins[-1]} is stale")


def _notices_setup(repo: Path, tmp: Path) -> None:
    probe = subprocess.run(["cargo", "about", "--version"], capture_output=True, text=True) if shutil.which("cargo") else None
    if probe is None or probe.returncode != 0:
        raise DrillPrereq("cargo-about is required (cargo install cargo-about@0.9.2 --locked --features cli)")
    _copy(repo, tmp, ["third_party/inventory.json", "third_party/THIRD_PARTY_NOTICES.md", "third_party/README.md",
                      "third_party/notices"])


def _notices_mutate(tmp: Path) -> None:
    f = sorted((tmp / "third_party" / "notices").iterdir())[0]
    f.write_bytes(f.read_bytes() + b"\n")


def _versions_setup(repo: Path, tmp: Path) -> None:
    sys.path.insert(0, str(repo / "scripts"))
    try:
        import check_versions as cv
    finally:
        sys.path.pop(0)
    _copy(repo, tmp, [*_py_closure(repo, "scripts/check_versions.py"), "Cargo.toml", "npm/pythscribe/package-lock.json",
                      "pythscribe/_pin.py", "pyproject.toml", "pythscribe/__init__.py", *cv.PKG_JSON])


def _bump_runtime_pkg(tmp: Path) -> None:
    p = tmp / "runtime" / "package.json"
    j = json.loads(p.read_text(encoding="utf-8"))
    j["version"] = j["version"] + "-drift"
    p.write_text(json.dumps(j, indent=2) + "\n", encoding="utf-8")


def _cur_version(repo: Path) -> str:
    import tomllib
    return tomllib.loads((repo / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def _guard_drill() -> Drill:
    # the gate's input IS the tag argument: GREEN with v<current>, RED with a bumped tag.
    state: dict = {}

    def run(repo: Path, tmp: Path) -> list:
        tag = state.get("tag") or f"v{_cur_version(tmp)}"
        return [*_py(), str(tmp / "scripts/guard_tag_version.py"), tag]

    def mutate(tmp: Path) -> None:
        state["tag"] = f"v{_cur_version(tmp)}.9999"
    return Drill("py", lambda repo, tmp: (state.clear(), _copy(repo, tmp, [
        *_py_closure(repo, "scripts/guard_tag_version.py"), "pyproject.toml", "pythscribe/__init__.py", "pythscribe/_pin.py"])),
        run, mutate,
        # opus r3 N3: the tag mutant trips BOTH `tag != pyproject` and `_pin != tag` -- pin the FIRST comparison's
        # own message so a guard that lost it cannot pass on the second one.
        expect=("version guard FAILED: tag '", "' != pyproject version '"))


def _manifest_bump(tmp: Path) -> None:
    p = tmp / "tests/differential/corpus.d/MANIFEST.json"
    j = json.loads(p.read_text(encoding="utf-8"))
    first = sorted(j["corpora"])[0]
    j["corpora"][first]["rows"] += 1
    p.write_text(json.dumps(j, indent=1) + "\n", encoding="utf-8")


def _main_pin_bump(tmp: Path) -> None:
    """#518 sweep17: the MAIN corpus (cpython_corpus.json) row pin off by one -> the shrunk/grown corpus is RED."""
    p = tmp / "tests/differential/corpus.d/MANIFEST.json"
    j = json.loads(p.read_text(encoding="utf-8"))
    j["main"]["rows"] += 1
    p.write_text(json.dumps(j, indent=1) + "\n", encoding="utf-8")


def _main_pin_drop(tmp: Path) -> None:
    """#518 sweep17: no `main` pin at all -> RED (an unpinned main corpus is never silently accepted)."""
    p = tmp / "tests/differential/corpus.d/MANIFEST.json"
    j = json.loads(p.read_text(encoding="utf-8"))
    del j["main"]
    p.write_text(json.dumps(j, indent=1) + "\n", encoding="utf-8")


def _main_pin_twin(tmp: Path) -> None:
    """vacuity twin: run.mjs takes the main corpus's row count from the corpus itself (the pin is never read)."""
    p = tmp / "tests/differential/run.mjs"
    s = p.read_text(encoding="utf-8")
    old = 'const corpusFiles = [["cpython_corpus.json", CORPUS_PATH, mainPin]];'
    if old not in s:
        raise ValueError("run.mjs no longer builds corpusFiles from mainPin -- re-aim the twin")
    p.write_text(s.replace(old, 'const corpusFiles = [["cpython_corpus.json", CORPUS_PATH, {...mainPin, rows: '
                           'JSON.parse(readFileSync(CORPUS_PATH, "utf8")).length}]];', 1), encoding="utf-8", newline="\n")


WEB_PARITY_LIB = ("tests/e2e/web_parity/lib.mjs", "tests/e2e/web_parity/lib.test.mjs")
MARKER_EXACT = 'l.split(" ").includes(`${root}/${rel}`)'


def _web_parity_lib_setup(repo: Path, tmp: Path) -> None:
    _copy(repo, tmp, list(WEB_PARITY_LIB))


def _web_parity_lib_mutate(tmp: Path) -> None:
    """ONE mutation of the harness library: the marker verdict accepts a log line that merely CONTAINS a route
    source path (`page.ps.bak` counts as `page.ps`) -- the provenance proof would pass on a wrong compile."""
    p = tmp / WEB_PARITY_LIB[0]
    s = p.read_text(encoding="utf-8")
    if MARKER_EXACT not in s:
        raise ValueError("lib.mjs markerVerdict no longer matches whole argv words -- re-aim the mutant")
    p.write_text(s.replace(MARKER_EXACT, 'l.includes(`${root}/${rel}`)', 1), encoding="utf-8", newline="\n")


def _run_mjs_setup(repo: Path, tmp: Path) -> None:
    d = repo / "tests" / "differential"
    rels = [f"tests/differential/{p.name}" for p in d.glob("*.mjs")] + [
        "tests/differential/cpython_corpus.json", "tests/differential/corpus.d"]
    _copy(repo, tmp, rels)


# opus r3 B1: the differential's VALUE comparison (`psOut === pyOut` in run.mjs) must be what goes RED.
# The r2 drill un-skipped a row whose divergence is a LOUD compile error, so it went RED through the
# compile-exception path and never reached the comparison (an always-true comparator still "passed").
# Now: witness rows that COMPILE AND RUN (GREEN-before, with the real oracle), then ONE planted silent
# MISCOMPILE in the copied runtime (`abs()` returns |x|+1) -> the rows must be scored as VALUE MISMATCHES
# (the `cpython:` / `pythscribe:` pair only the mismatch branch prints), never as compile/node failures.
VALUE_WITNESSES = ([{"id": "drill_value_abs_int", "expr": "abs(-7)"}],                     # main corpus arm
                   [{"id": "drill_value_abs_float", "_setup": "x = -2.5", "expr": "abs(x)"}])  # corpus.d arm
VALUE_ARM = "drill_value.json"
PYABS_RETURN = "return Math.abs(x);"


def _value_setup(repo: Path, tmp: Path) -> None:
    """A SMALL but real copy of the differential (run.mjs + its modules + the runtime the compiled programs
    import), fed ONLY the witness rows -- through BOTH loaders (main corpus + a manifest-pinned corpus.d arm)."""
    d = repo / "tests" / "differential"
    # sweep17: + decimal/ and the shipped runtime copy it replays (run.mjs imports ./decimal/gate.mjs at its end since the decimal port; without it the
    # copy died with ERR_MODULE_NOT_FOUND after scoring, and GREEN-BEFORE never passed -- the drill was RED on main)
    _copy(repo, tmp, [f"tests/differential/{p.name}" for p in d.glob("*.mjs")] + ["tests/differential/decimal", "runtime",
                                                                                      "pythscribe/_runtime/pyths-runtime"])
    main_rows, arm_rows = VALUE_WITNESSES
    (tmp / "tests/differential/cpython_corpus.json").write_text(json.dumps(main_rows), encoding="utf-8")
    cd = tmp / "tests/differential/corpus.d"
    cd.mkdir(parents=True, exist_ok=True)
    (cd / VALUE_ARM).write_text(json.dumps(arm_rows), encoding="utf-8")
    (cd / "MANIFEST.json").write_text(json.dumps(
        {"main": {"rows": len(main_rows), "skips": [], "xfails": []},   # #518 sweep17: the main corpus is pinned too
         "corpora": {VALUE_ARM: {"rows": len(arm_rows), "skips": []}}}), encoding="utf-8")


def _value_mutate(tmp: Path) -> None:
    """ONE mutation: a silent miscompile in the copied runtime's pyAbs (the value is wrong, nothing throws)."""
    p = tmp / "runtime/src/operators.js"
    s = p.read_text(encoding="utf-8")
    fn = s.index("export function pyAbs(")
    at = s.index(PYABS_RETURN, fn)
    if at > s.index("\n}", fn):
        raise ValueError("pyAbs no longer ends in `return Math.abs(x);` -- re-aim the planted miscompile")
    p.write_text(s[:at] + "return Math.abs(x) + 1; /* gate_registry planted miscompile */"
                 + s[at + len(PYABS_RETURN):], encoding="utf-8", newline="\n")


def _run_mjs_twin(old: str, new: str) -> Callable[[Path], None]:
    """A gate-vacuity twin: rewrite the copied run.mjs comparison so it can no longer see a value mismatch."""
    def m(tmp: Path) -> None:
        p = tmp / "tests/differential/run.mjs"
        s = p.read_text(encoding="utf-8")
        if old not in s:
            raise ValueError(f"run.mjs no longer contains {old!r} -- re-aim the twin")
        p.write_text(s.replace(old, new, 1), encoding="utf-8", newline="\n")
    return m


# ---- B3 (opus r3): the Phase-0 COMMITTED-baseline guard is a gate too, and it gets a drill ----------------
# The guard is EXTRACTED from the real release.sh (never a copy of its text) and run in a throwaway git repo:
# GREEN on a committed baseline, RED ("has UNCOMMITTED changes", rc 1) once the baseline is edited. Deleting
# the guard (-> "GONE"), moving it out of Phase 0, or neutering it (`|| true`, `|| echo` -> rc 0 -> VACUOUS)
# makes the drill FAIL.
BASELINE_REL = "tools/compiler_kg/drift_baseline.json"
BASELINE_GUARD = f"git diff --quiet HEAD -- {BASELINE_REL}"


def _extract_baseline_guard(repo: Path) -> str:
    rel = repo / "scripts" / "release.sh"
    if not rel.is_file():
        raise DrillPrereq("scripts/release.sh missing (dev-tree drill)")
    lines = rel.read_text(encoding="utf-8").splitlines()
    code = [i for i, ln in enumerate(lines) if BASELINE_GUARD in ln and not ln.lstrip().startswith("#")]
    if not code:
        raise DrillPrereq(f"the Phase-0 committed-baseline guard `{BASELINE_GUARD}` is GONE from scripts/release.sh")
    phase1 = next((i for i, ln in enumerate(lines) if ln.startswith('banner "Phase 1')), None)
    if phase1 is None or code[0] > phase1:
        raise DrillPrereq("the committed-baseline guard is NOT in Phase 0 of scripts/release.sh (it must run "
                          "before any phase reads the baseline)")
    i = code[0]
    block = [lines[i]]
    while block[-1].rstrip().endswith("\\") and i + 1 < len(lines):
        i += 1
        block.append(lines[i])
    return "\n".join(block)


def _baseline_guard_setup(repo: Path, tmp: Path) -> None:
    guard = _extract_baseline_guard(repo)
    src = repo / BASELINE_REL
    dst = tmp / BASELINE_REL
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(src.read_bytes() if src.is_file() else b'{"format": "5"}\n')
    # `gate <id> <cmd>` is the receipt wrapper of the real line (opus r7 B-2); this drill tests the GUARD, so the
    # wrapper is a pass-through here (the receipt binding is the fault drill's job)
    (tmp / "guard.sh").write_text('set -euo pipefail\ndie() { echo "ABORT: $*" >&2; exit 1; }\ngate() { shift; "$@"; }\n'
                                  + guard + '\necho "baseline guard: committed"\n', encoding="utf-8", newline="\n")
    git = ["git", "-C", str(tmp), "-c", "user.name=gate-registry", "-c", "user.email=gate@registry.invalid",
           "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false"]
    for argv in (["init", "-q"], ["add", BASELINE_REL], ["commit", "-q", "-m", "baseline"]):
        r = subprocess.run(git + argv, capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise DrillPrereq(f"git {' '.join(argv)} failed in the drill repo: {r.stderr.strip()}")


# ---- #490s r5 B1: the Phase-0 narrowing-env refusal covers the oracle hash-seed override -------------------------
# PYTHS_ORACLE_HASHSEED (tests/differential/oracle_python.{mjs,py}) replaces the oracle's PYTHONHASHSEED=0 pin in EVERY
# differential/binding lane; an operator who exports it must not un-pin a release. The REAL Phase-0 "set and not 0"
# loop is EXTRACTED from release.sh (never copied as text) and run: GREEN with the knob at its pinned "0", RED (rc 1,
# "PYTHS_ORACLE_HASHSEED is set") once it is exported as 3. Twin: the knob dropped from the extracted loop -> the
# exported seed passes Phase 0 -> the drill FAILS (VACUOUS).
NARROW_LOOP_HEAD = "for v in PIP_GATE_PYTEST_PATHS"
HASHSEED_ENV = "PYTHS_ORACLE_HASHSEED"


def _extract_narrowing_loop(repo: Path) -> str:
    rel = repo / "scripts" / "release.sh"
    if not rel.is_file():
        raise DrillPrereq("scripts/release.sh missing (dev-tree drill)")
    lines = rel.read_text(encoding="utf-8").splitlines()
    start = next((i for i, ln in enumerate(lines) if ln.startswith(NARROW_LOOP_HEAD)), None)
    if start is None:
        raise DrillPrereq(f"the Phase-0 narrowing-env refusal loop (`{NARROW_LOOP_HEAD} ...`) is GONE from scripts/release.sh")
    phase1 = next((i for i, ln in enumerate(lines) if ln.startswith('banner "Phase 1')), None)
    if phase1 is None or start > phase1:
        raise DrillPrereq("the narrowing-env refusal loop is NOT in Phase 0 of scripts/release.sh")
    end = next((i for i in range(start, len(lines)) if lines[i].strip() == "done"), None)
    if end is None:
        raise DrillPrereq("the narrowing-env refusal loop has no closing `done`")
    return "\n".join(lines[start:end + 1])


def _hashseed_guard_setup(repo: Path, tmp: Path) -> None:
    # the ambient value is scrubbed, then drill_env.sh (GREEN: the pinned "0"; mutated: an exported 3) is sourced
    (tmp / "drill_env.sh").write_text(f"export {HASHSEED_ENV}=0\n", encoding="utf-8", newline="\n")
    (tmp / "phase0.sh").write_text(
        'set -euo pipefail\ndie() { echo "ABORT: $*" >&2; exit 1; }\n'
        f'unset {HASHSEED_ENV}\nsource "$(dirname "$0")/drill_env.sh"\n'
        + _extract_narrowing_loop(repo) + '\necho "phase0 narrowing refusal: clean"\n', encoding="utf-8", newline="\n")


def _hashseed_export(tmp: Path) -> None:
    (tmp / "drill_env.sh").write_text(f"export {HASHSEED_ENV}=3\n", encoding="utf-8", newline="\n")


def _hashseed_twin(tmp: Path) -> None:
    p = tmp / "phase0.sh"
    s = p.read_text(encoding="utf-8")
    head = next(ln for ln in s.splitlines() if ln.startswith(NARROW_LOOP_HEAD))
    if f" {HASHSEED_ENV}" not in head:
        raise ValueError(f"the extracted loop no longer lists {HASHSEED_ENV} -- re-aim the twin")
    p.write_text(s.replace(head, head.replace(f" {HASHSEED_ENV}", "", 1), 1), encoding="utf-8", newline="\n")


def _bash() -> str:
    b = shutil.which("bash")
    if not b:
        raise DrillPrereq("bash not found (release.sh is a bash script)")
    return b


# ---- opus r4 S-2: the committed-baseline property at its POINT OF USE ------------------------------------------
# The REAL release.sh Phase-4b drift line (extracted, never copied as text) runs in a throwaway git repo holding a
# copy of the drift gate + every KG endpoint it reads: GREEN on the committed baseline, RED ("has UNCOMMITTED
# changes", rc 1) once the baseline is edited after the commit -- whatever Phase 0 did (a conditional wrapper
# around the Phase-0 guard, or an in-run re-declare after it, no longer opens the hole). Twin: the flag removed
# from the extracted line -> the uncommitted baseline gates GREEN -> the drill FAILS (VACUOUS).
DRIFT_POU_FLAG = "--require-committed-baseline"
_KG_GATE_FILES = ("tools/compiler_kg/drift_check.py", "tools/compiler_kg/temporal_kg.py",
                  "tools/compiler_kg/drift_baseline.json", "tools/compiler_kg/edges.json")


def _extract_drift_line(repo: Path) -> str:
    rel = repo / "scripts" / "release.sh"
    if not rel.is_file():
        raise DrillPrereq("scripts/release.sh missing (dev-tree drill)")
    hits = [ln.strip() for ln in _code_lines(rel.read_text(encoding="utf-8"), "scripts/release.sh")
            if "tools/compiler_kg/drift_check.py" in ln and "--db" in ln]
    if len(hits) != 1:
        raise DrillPrereq(f"expected ONE Phase-4b drift_check.py check line in scripts/release.sh, found {len(hits)}")
    return hits[0]


def _drift_pou_setup(repo: Path, tmp: Path) -> None:
    line = _extract_drift_line(repo)
    sys.path.insert(0, str(repo / "tools" / "compiler_kg"))
    try:
        import drift_check as dc
        pairs = dc.load_kg_pairs(repo / "tools/compiler_kg/edges.json")
    finally:
        sys.path.pop(0)
    ends = sorted({x for u, v, _k in pairs for x in (u, v)})
    _copy(repo, tmp, [*_KG_GATE_FILES, *ends])
    oracle = " ".join(shlex.quote(a) for a in _oracle())
    (tmp / "drift_line.sh").write_text(
        'set -euo pipefail\ndie() { echo "ABORT: $*" >&2; exit 1; }\ngate() { shift; "$@"; }\n'
        f'ORACLE={shlex.quote(oracle)}\nROOT="$(pwd)"\n' + line + '\necho "drift line: done"\n',
        encoding="utf-8", newline="\n")
    git = ["git", "-C", str(tmp), "-c", "user.name=gate-registry", "-c", "user.email=gate@registry.invalid",
           "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false"]
    for argv in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "tree"]):
        r = subprocess.run(git + argv, capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            raise DrillPrereq(f"git {' '.join(argv)} failed in the drill repo: {r.stderr.strip()}")


def _drift_pou_twin(tmp: Path) -> None:
    p = tmp / "drift_line.sh"
    t = p.read_text(encoding="utf-8")
    if DRIFT_POU_FLAG not in t:
        raise ValueError(f"the extracted drift line lacks {DRIFT_POU_FLAG} -- re-aim the twin")
    p.write_text(t.replace(" " + DRIFT_POU_FLAG, ""), encoding="utf-8", newline="\n")


# ---- opus r4 B-1: the clones Iron Rule (`npm run verify:psc`) -------------------------------------------------
PSC_GLOB = "examples/clones/shared/*.psc"     # git pathspec: `*` spans `/` -- every committed .psc under shared/


def _psc_pairs(repo: Path) -> list[str]:
    r = subprocess.run(["git", "-C", str(repo), "ls-files", "--", PSC_GLOB], capture_output=True, text=True, timeout=60)
    pairs = sorted(p for p in r.stdout.split() if p.endswith(".psc"))
    if r.returncode != 0 or not pairs:
        raise DrillPrereq(f"git ls-files {PSC_GLOB} found no committed .psc pair (the Iron Rule would be vacuous)")
    return pairs


def _psc_state():
    """opus r5 N-3: the drill copies EVERY committed .psc/.ps pair (not one), so a narrowed glob in the gate is caught:
    GREEN-before must report `N/N`, the planted drift must report `N-1/N`, with N pinned from `git ls-files`."""
    st: dict = {}

    def setup(repo: Path, tmp: Path) -> None:
        pairs = _psc_pairs(repo)
        st["n"] = len(pairs)
        _copy(repo, tmp, ["examples/clones/scripts/verify-psc.mjs", *pairs, *[p[:-1] for p in pairs]])
        st["first"] = pairs[0][:-1]

    def mutate(tmp: Path) -> None:
        """ONE mutation: the canonical .ps drifts from what its .psc expands to (a silent Iron-Rule break)."""
        p = tmp / st["first"]
        p.write_text(p.read_text(encoding="utf-8") + "\nplanted_drift = 1  # gate_registry drill\n", encoding="utf-8",
                     newline="\n")
    return st, setup, mutate


_PSC_STATE, _psc_setup, _psc_mutate = _psc_state()


def _psc_glob_twin(tmp: Path) -> None:
    p = tmp / "examples/clones/scripts/verify-psc.mjs"
    t = p.read_text(encoding="utf-8")
    if "globSync('shared/**/*.psc'" not in t:
        raise ValueError("verify-psc.mjs no longer globs 'shared/**/*.psc' -- re-aim the twin")
    p.write_text(t.replace("globSync('shared/**/*.psc'", "globSync('shared/hello/**/*.psc'", 1), encoding="utf-8",
                 newline="\n")


def _psc_twin(tmp: Path) -> None:
    p = tmp / "examples/clones/scripts/verify-psc.mjs"
    t = p.read_text(encoding="utf-8")
    if "if (r.status !== 0) {" not in t:
        raise ValueError("verify-psc.mjs no longer checks `r.status !== 0` -- re-aim the twin")
    p.write_text(t.replace("if (r.status !== 0) {", "if (r.status === null) {", 1), encoding="utf-8", newline="\n")


def _autotester_state():
    st: dict = {}

    def setup(repo: Path, tmp: Path) -> None:
        # the generic harness (main 4c9c2a7f) + the runtime it proves embedded in the subject binary (check_subject
        # resolves both relative to ITS root, the temp copy)
        _copy(repo, tmp, ["tests/conformance", "runtime"])
        base = json.loads((tmp / "tests/conformance/autotester/baseline.json").read_text(encoding="utf-8"))
        passing = sorted(n for n, b in base["programs"].items() if b.get("run") == "pass" and b.get("matched", 0) > 0)
        if not passing:
            raise DrillPrereq("autotester baseline has no passing program to pin")
        st["testlet"] = passing[0]

    def run(repo: Path, tmp: Path) -> list:
        return [*_oracle(), str(tmp / "tests/conformance/harness.py"), "autotester", "--only", st["testlet"]]

    def mutate(tmp: Path) -> None:
        p = tmp / "tests/conformance/autotester/baseline.json"
        base = json.loads(p.read_text(encoding="utf-8"))
        base["programs"][st["testlet"]]["matched"] += 1
        p.write_text(json.dumps(base, indent=2) + "\n", encoding="utf-8")
    # rc=2: the harness's ONE exit table (req 8.6) -- 2 = two-sided ratchet RED (a REGRESSION), never 1 / 3 / 4 / 70
    return Drill("bin", setup, run, mutate, expect=("RATCHET: FAIL", "REGRESSION"), rc=2,
                 env=lambda repo: {"PYTHS_BIN": _pyths(repo)})


def _message_setup(repo: Path, tmp: Path) -> None:
    _copy(repo, tmp, [*_py_closure(repo, "verification/message_shipped_binding.py"), "verification/message-table.json"])
    p = tmp / "verification/message-table.json"
    t = json.loads(p.read_text(encoding="utf-8"))
    t["witnesses"] = t["witnesses"][:2]          # keep the drill cheap; integrity count still nonzero
    p.write_text(json.dumps(t, indent=1) + "\n", encoding="utf-8")


def _message_mutate(tmp: Path) -> None:
    p = tmp / "verification/message-table.json"
    t = json.loads(p.read_text(encoding="utf-8"))
    tpl = t["witnesses"][0]["template"]
    t["templates"][tpl] = t["templates"][tpl] + " (drifted)"
    p.write_text(json.dumps(t, indent=1) + "\n", encoding="utf-8")


def _lean_exe(repo: Path) -> str:
    exe = repo / "verification" / ".lake" / "build" / "bin" / ("expanddiff.exe" if os.name == "nt" else "expanddiff")
    if not exe.is_file():
        raise DrillPrereq(f"{exe} not built (run `lake build` in verification/ -- scripts/lean_gate.sh does)")
    return str(exe)


def _expanddiff_drill(flag: str, fixture: str) -> Drill:
    def mutate(tmp: Path) -> None:
        p = tmp / "verification" / fixture
        lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
        idx = next(i for i, ln in enumerate(lines) if ln.strip() and not ln.lstrip().startswith(("#", "--")))
        lines[idx] = lines[idx].rstrip("\r\n") + " DRIFT\n"
        p.write_text("".join(lines), encoding="utf-8", newline="\n")
    return Drill("lean", lambda repo, tmp: _copy(repo, tmp, [f"verification/{fixture}"]),
                 lambda repo, tmp: [_lean_exe(repo), f"--check-{flag}", str(tmp / "verification" / fixture)], mutate,
                 expect=f"{flag.removesuffix('-table')} table MISMATCH: the Lean")


def _formalization_drill() -> Drill:
    def mutate(tmp: Path) -> None:
        p = tmp / "formalization.yaml"
        s = p.read_text(encoding="utf-8")
        p.write_text(s.replace("Quot.sound", "Quot.sound, Lean.ofReduceBool", 1), encoding="utf-8", newline="\n")

    def run(repo: Path, tmp: Path) -> list:
        _lean_exe(repo)
        return [*_py(), str(repo / "verification/comparator/axiom_footprint.py"), "check", "--no-build",
                "--manifest", str(tmp / "formalization.yaml")]
    return Drill("lean", lambda repo, tmp: shutil.copy2(repo / "verification/formalization.yaml", tmp / "formalization.yaml"),
                 run, mutate, expect=("check FAILED: formalization.yaml is stale", "Lean.ofReduceBool"),
                 forbid=("emit reported integrity problems",))


# ---- GTT4 #518: spec-lean-drift + diff-harness drills (tier lean: they need the built `verification/.lake`) ------
# spec-lean-drift binds the Python twins to the Lean model by EXECUTING both on one corpus. Its drills copy the whole
# lake project (sources + the built .lake; a copy is up to date, so the gate's forced `lake build` is a no-op) and
# plant ONE transliteration difference on the Python side -- a twin returns a wrong value on every call (generated over
# every twin the gate imports), or on the LAST corpus case only (a comparison loop that stops early survives the
# first) -- or ONE edit on the Lean side, which the gate's fresh `lake build` must refuse rather than compare against
# the stale .olean (its vacuity twin skips that build: the stale model then agrees and the drill must FAIL).
SLD_TWINS = (("strmethods", "sm_find_sub", "smFindSub"), ("strmethods", "sm_count", "smCount"),
             ("strmethods", "sm_starts_with", "smStartsWith"), ("strmethods", "sm_replace", "smReplace"),
             ("strmethods", "js16_find_sub", "js16FindSub"), ("dictmethods", "dict_len", "d2Len"),
             ("dictmethods", "dict_keys", "d2Keys"), ("dictmethods", "dict_lookup", "d2Lookup"),
             ("dictmethods", "dict_mem", "d2Mem"), ("dictmethods", "js_obj_lookup", "jsObjLookup"))
SLD_MUTANT = '''

# GTT4 drill mutant (a scratch copy only)
_gtt4_real_{fn} = {fn}


def {fn}(*args):
    r = _gtt4_real_{fn}(*args)
    if {cond}:
        return r
    if isinstance(r, bool):
        return not r
    if r is None:
        return 0
    if isinstance(r, int):
        return r + 1
    return list(r) + list(r[:1])
'''


def _lake_copy(repo: Path, tmp: Path) -> None:
    if not (repo / "verification" / ".lake" / "build" / "lib").is_dir():
        raise DrillPrereq("verification/.lake is not built (run `lake build` in verification/ -- scripts/lean_gate.sh does)")
    if not shutil.which("lake"):
        raise DrillPrereq("lake is not on PATH (elan + the toolchain pinned by verification/lean-toolchain)")
    shutil.copytree(repo / "verification", tmp / "verification", ignore=shutil.ignore_patterns("__pycache__"))


def _sld_twin_mutant(mod: str, fn: str, cond: str = "False") -> Callable[[Path], None]:
    def mutate(tmp: Path) -> None:
        p = tmp / "verification" / f"spec_validate_{mod}.py"
        text = p.read_text(encoding="utf-8")
        if not re.search(rf"^def {fn}\(", text, re.M):
            raise ValueError(f"{p.name} no longer defines {fn}")
        p.write_text(text + SLD_MUTANT.format(fn=fn, cond=cond), encoding="utf-8", newline="\n")
    return mutate


def _sld_lean_edit(tmp: Path) -> None:
    p = tmp / "verification" / "PythExpandVerify.lean"
    old = "def smStartsWith (hay pre : List Int) : Bool := smIsPrefix pre hay"
    text = p.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise ValueError("the smStartsWith definition moved")
    p.write_text(text.replace(old, "def smStartsWith (hay pre : List Int) : Bool := smIsPrefix hay pre"),
                 encoding="utf-8", newline="\n")


def _sld_no_build_twin(tmp: Path) -> None:
    p = tmp / "verification" / "spec_lean_drift.py"
    old = 'build = subprocess.run(["lake", "build"], cwd=HERE, capture_output=True, text=True)'
    text = p.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise ValueError("the forced lake build moved")
    p.write_text(text.replace(old, 'build = subprocess.run(["lake", "--version"], cwd=HERE, capture_output=True, text=True)'),
                 encoding="utf-8", newline="\n")


def _sld_compare_twin(tmp: Path) -> None:
    p = tmp / "verification" / "spec_lean_drift.py"
    text = p.read_text(encoding="utf-8")
    if text.count("if py_val != lean_val:") != 1:
        raise ValueError("the comparison moved")
    p.write_text(text.replace("if py_val != lean_val:", "if False:"), encoding="utf-8", newline="\n")


def _sld_run(repo: Path, tmp: Path) -> list:
    return [*_py(), str(tmp / "verification" / "spec_lean_drift.py")]


SLD_GREEN = ("[spec-lean-drift] all 418 cases agree",)
# the corpus's LAST case: js16FindSub over the last hay / needle (build_cases order)
SLD_LAST = "args == ([120, 120, 104, 105, 120, 120], [104, 105])"


def _sld_drills() -> dict:
    out = {f"spec-lean-drift-twin-{fn.replace('_', '-')}": Drill(
        "lean", _lake_copy, _sld_run, _sld_twin_mutant(mod, fn), expect=(f"[DRIFT] {lean} ", "cases DRIFTED"),
        green_expect=SLD_GREEN,
        twins=(("comparison neutered", _sld_compare_twin),) if fn == "sm_find_sub" else ())
        for mod, fn, lean in SLD_TWINS}
    out["spec-lean-drift-twin-last-case"] = Drill(
        "lean", _lake_copy, _sld_run, _sld_twin_mutant("strmethods", "js16_find_sub", f"not ({SLD_LAST})"),
        expect=("[DRIFT] js16FindSub [120, 120, 104, 105, 120, 120]/[104, 105]", "1/418 cases DRIFTED"),
        green_expect=SLD_GREEN)
    out["spec-lean-drift-lean-edit"] = Drill(
        "lean", _lake_copy, _sld_run, _sld_lean_edit, rc=2,
        expect=("[drift] lake build FAILED (cannot check against a stale model)", "smStartsWith"),
        green_expect=SLD_GREEN, twins=(("forced build skipped (stale .olean)", _sld_no_build_twin),))
    return out


# diff-harness: the model (the `expanddiff` Lean executable) against the implementation (`pyths expand`). The
# IMPLEMENTATION drill mutates the committed idiom table the real expander reads (the Lean model was generated from
# the unmutated one); the MODEL drill edits one generated Lean data entry the corpus reaches and rebuilds
# `expanddiff` from the copied project. Each must be RED as a DIVERGENCE of its tier, after a GREEN-before of all five.
DH_GREEN = tuple(f"[diff-harness/{t}] model == implementation on {n} cases"
                 for t, n in (("dict", 418), ("kwargs", 432), ("hooks", 400), ("idioms", 373), ("tiera", 416)))


def _dh_setup(repo: Path, tmp: Path) -> None:
    _lake_copy(repo, tmp)
    if not (tmp / "verification" / ".lake" / "build" / "bin" / ("expanddiff.exe" if os.name == "nt" else "expanddiff")).is_file():
        raise DrillPrereq("expanddiff is not built (lake build in verification/)")
    dst = tmp / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths")
    dst.parent.mkdir(parents=True)
    shutil.copy2(_pyths(repo), dst)


def _dh_idiom_mutate(tmp: Path) -> None:
    p = tmp / "verification" / "idiom-table.toml"
    old = '    raise Exception("http error")'
    text = p.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise ValueError("the HTTPCHECK fragment moved")
    p.write_text(text.replace(old, '    raise Exception("http failure")'), encoding="utf-8", newline="\n")


def _dh_model_mutate(tmp: Path) -> None:
    v = tmp / "verification"
    p = v / "DictData.lean"
    old = '("brr", "\\"border_radius\\"")'
    text = p.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise ValueError("the brr entry moved")
    p.write_text(text.replace(old, '("brr", "\\"border_radius_drift\\"")'), encoding="utf-8", newline="\n")
    r = subprocess.run(["lake", "build", "expanddiff"], cwd=str(v), capture_output=True, text=True, timeout=3600)
    if r.returncode != 0:
        raise ValueError(f"the mutated model does not build: {(r.stdout + r.stderr)[-800:]}")


def _dh_run(repo: Path, tmp: Path) -> list:
    return [*_py(), str(tmp / "verification" / "diff_harness.py")]


# ---- opus r7 B-1: the registry + its test module on a REAL scrubbed tree -------------------------------------------
# ci.yml's `pythscribe pip gate` (ubuntu) and release.sh Phase 6 run `pytest tests/pythscribe` on the tree the real
# scrub produces; r7 found five tests RED there (dev-only references, the pre-platform pin). The drill builds that tree
# with the REAL scrub (`make-public-snapshot.sh bootstrap`), runs `gate_registry.py check` (must say tree=public, PASS)
# plus the tree-kind-sensitive tests -- GREEN-BEFORE -- then plants a test that reads a dev-only file -> RED.
SCRUBBED_TESTS = ("real_tree_registry_is_green or argv_abbreviations or pairs_are_derived or expected_counts_pin or "
                  "driver_coverage_rule or scrub_strip_set or planted_devref")


def _scrubbed_setup(repo: Path, tmp: Path) -> None:
    script = repo / SCRUB_SCRIPT
    if not script.is_file():
        raise DrillPrereq(f"{SCRUB_SCRIPT} missing (dev-tree drill)")
    pub = tmp / "pub"
    r = subprocess.run([_bash(), str(script), "bootstrap", str(pub)], cwd=str(repo), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=1800)
    if r.returncode != 0 or not (pub / "scripts" / "gate_registry.py").is_file():
        raise DrillPrereq(f"the real scrub could not build a public tree (rc={r.returncode}):\n{(r.stdout + r.stderr)[-1200:]}")
    if (pub / SCRUB_SCRIPT).exists() or (pub / "scripts" / "release.sh").exists():
        raise DrillPrereq("the scrubbed tree still holds a dev-only driver -- not a public tree")
    py = " ".join(shlex.quote(a) for a in _py())
    (tmp / "run.sh").write_text(
        'set -euo pipefail\ncd "$(dirname "$0")/pub"\n'
        f"{py} scripts/gate_registry.py check --tree auto | tee check.out\n"
        "grep -q 'tree=public' check.out || { echo 'the scrubbed tree was not seen as PUBLIC'; exit 3; }\n"
        f"{py} -m pytest -q -p no:cacheprovider tests/pythscribe/test_gate_registry.py -k {shlex.quote(SCRUBBED_TESTS)}\n",
        encoding="utf-8", newline="\n")


def _scrubbed_mutate(tmp: Path) -> None:
    # the planted dev-only reference goes INTO the module ci.yml / release.sh Phase 6 run (a new file would not be
    # collected by the explicit module path the drill runs -- and that explicit path IS the shipped invocation)
    p = tmp / "pub" / "tests" / "pythscribe" / "test_gate_registry.py"
    p.write_text(p.read_text(encoding="utf-8") + "\n\ndef test_zz_planted_devref():\n"
                 "    # a dev-only reference: fine on the dev tree, RED on the scrubbed one\n"
                 "    assert (REPO / 'scripts' / 'release.sh').read_text(encoding='utf-8')\n", encoding="utf-8", newline="\n")


DRILLS: dict[str, Drill] = {
    "scrubbed-tree-registry": Drill(
        "bin", _scrubbed_setup, lambda repo, tmp: [_bash(), str(tmp / "run.sh")], _scrubbed_mutate,
        expect=("test_zz_planted_devref", "1 failed"), forbid=("test_real_tree_registry_is_green FAILED",),
        green_expect=("GATE-REGISTRY: PASS",), scope="dev"),
    **{f"gen-{n}-data": _gen_drill(n) for n in GEN_INPUTS},
    # GTT3 #518: the gen-third-party-notices gate with the REAL cargo-about (release-host prerequisite: release.sh
    # Phase 1 regenerates third_party/ with it). Tier "bin": run only by release.sh's `controls --tier all`, never
    # by the pip gate's py/node drills (cargo-about is not provisioned there; missing here = a FAILURE).
    "gen-third-party-notices-drift": Drill("bin", _notices_setup, lambda repo, tmp: [
        *_py(), str(repo / "scripts/gen_third_party_notices.py"), "--check", "--out", str(tmp / "third_party")],
        _notices_mutate, expect=("gen_third_party_notices --check: RED", "differs: notices/"),
        green_expect=("gen_third_party_notices --check: OK",)),
    "check-versions": Drill("py", _versions_setup, lambda repo, tmp: [*_py(), str(tmp / "scripts/check_versions.py")],
                            _bump_runtime_pkg, expect=("Version DRIFT", "-drift")),
    "guard-tag-version": _guard_drill(),
    "run-mjs-manifest": Drill("node", _run_mjs_setup,
                              lambda repo, tmp: ["node", str(tmp / "tests/differential/run.mjs")], _manifest_bump,
                              expect=("corpus.d ratchet:", "MANIFEST.json pins"), env=lambda repo: {"PYTHS_ORACLE_PYTHON": "gate-registry-no-such-python"}),
    # #518 sweep17: the MAIN corpus row pin (MANIFEST.json `main`) -- off by one, or dropped -> RED
    "run-mjs-main-pin": Drill("node", _run_mjs_setup,
                              lambda repo, tmp: ["node", str(tmp / "tests/differential/run.mjs")], _main_pin_bump,
                              expect=("corpus.d ratchet:", "cpython_corpus.json has", "MANIFEST.json pins"),
                              env=lambda repo: {"PYTHS_ORACLE_PYTHON": "gate-registry-no-such-python"},
                              twins=(("main pin never read", _main_pin_twin),)),
    "run-mjs-main-pin-dropped": Drill("node", _run_mjs_setup,
                                      lambda repo, tmp: ["node", str(tmp / "tests/differential/run.mjs")], _main_pin_drop,
                                      expect=("corpus.d ratchet:", "MANIFEST.json has no `main` pin"),
                                      env=lambda repo: {"PYTHS_ORACLE_PYTHON": "gate-registry-no-such-python"}),
    # #518 sweep17: the web-parity harness library's own tests catch a loosened provenance-marker verdict
    "web-parity-lib-marker": Drill("node", _web_parity_lib_setup,
                                   lambda repo, tmp: ["node", "--test", str(tmp / WEB_PARITY_LIB[1])], _web_parity_lib_mutate,
                                   expect=("not ok", "the marker verdict needs a logged compile of every route source"),
                                   green_expect=("# fail 0",)),
    "run-mjs-value-divergence": Drill(
        "bin", _value_setup, lambda repo, tmp: ["node", str(tmp / "tests/differential/run.mjs")], _value_mutate,
        expect=("[diff] corpus: 0 pass / 2 total", "- drill_value_abs_int: abs(-7)", 'cpython:    "7"',
                'pythscribe: "8"', 'cpython:    "2.5"', 'pythscribe: "3.5"'),
        forbid=("compile failed", "node failed", "python failed", "HARNESS INTEGRITY", "corpus.d ratchet"),
        env=lambda repo: {"PYTHS_BIN": _pyths(repo), "PYTHS_ORACLE_REQUIRED": "1",
                          "PYTHS_ORACLE_PYTHON": " ".join(_oracle())},
        twins=(("always-true comparator", _run_mjs_twin("if (psOut === pyOut)", "if (true /*TWIN*/)")),
               ("oracle compared to itself", _run_mjs_twin("if (psOut === pyOut)", "if (pyOut === pyOut)")))),
    "release-phase0-oracle-hashseed": Drill(
        "py", _hashseed_guard_setup, lambda repo, tmp: [_bash(), str(tmp / "phase0.sh")], _hashseed_export,
        expect=("PYTHS_ORACLE_HASHSEED is set -- a narrowed gate cannot authorize a release",),
        forbid=("phase0 narrowing refusal: clean",), scope="dev",
        green_expect=("phase0 narrowing refusal: clean",),
        twins=(("knob dropped from the Phase-0 loop", _hashseed_twin),)),
    "drift-baseline-committed": Drill(
        "py", _baseline_guard_setup, lambda repo, tmp: [_bash(), str(tmp / "guard.sh")],
        _append(BASELINE_REL, "\n"), expect=f"{BASELINE_REL} has UNCOMMITTED changes", scope="dev"),
    "drift-baseline-point-of-use": Drill(
        "py", _drift_pou_setup, lambda repo, tmp: [_bash(), str(tmp / "drift_line.sh")],
        _append("tools/compiler_kg/drift_baseline.json", "\n"),
        expect=("[REFUSED] drift baseline", "has UNCOMMITTED changes"), forbid=("[check] repo=",), scope="dev",
        twins=(("point-of-use flag dropped from the release.sh line", _drift_pou_twin),)),
    "verify-psc-iron-rule": Drill(
        "bin", _psc_setup, lambda repo, tmp: ["node", str(tmp / "examples/clones/scripts/verify-psc.mjs")],
        _psc_mutate, expect=("FAIL shared", "Iron Rule violation",
                             lambda: f"{_PSC_STATE['n'] - 1}/{_PSC_STATE['n']} .psc round-trip OK"),
        forbid=("no .psc files found",), env=lambda repo: {"PYTHS_BIN": _pyths(repo)},
        green_expect=(lambda: f"{_PSC_STATE['n']}/{_PSC_STATE['n']} .psc round-trip OK",),
        twins=(("exit status ignored", _psc_twin),
               ("glob narrowed to one pair", _psc_glob_twin))),
    "conformance-harness-ratchet": _autotester_state(),
    "message-binding": Drill("bin", _message_setup,
                             lambda repo, tmp: [*_oracle(), str(tmp / "verification/message_shipped_binding.py")],
                             _message_mutate, expect="table != CPython oracle",
                             env=lambda repo: {"PYTHS_BIN": _pyths(repo)}),
    **{f"expanddiff-{f}": _expanddiff_drill(f, fx) for f, fx in (
        ("route-table", "route-table.txt"), ("wasm-admission-table", "wasm-admission-table.txt"),
        ("marshalling-table", "marshalling-table.txt"))},
    "formalization-manifest": _formalization_drill(),
    # GTT4 #518: the spec-lean-drift and diff-harness drills (tier lean)
    **_sld_drills(),
    "diff-harness-impl-idiom-table": Drill("lean", _dh_setup, _dh_run, _dh_idiom_mutate,
                                           expect=("[diff-harness/idioms] DIVERGENCE",), green_expect=DH_GREEN),
    "diff-harness-model-dict-entry": Drill("lean", _dh_setup, _dh_run, _dh_model_mutate,
                                           expect=("[diff-harness/dict] DIVERGENCE", "border_radius_drift"),
                                           green_expect=DH_GREEN),
}


def red_verdict(did: str, drill: Drill, rc: int, out: str) -> tuple[bool, str]:
    """Is this the planted-violation RED, and ONLY that? (opus r3 S1: every drill pins its reason.)
    A crash / import failure / wrong exit code / missing expected text is a FAILED control, never a pass."""
    tail = out[-1500:]
    if rc == 0:
        return False, f"[{did}] VACUOUS: the gate stayed GREEN after the planted violation:\n{tail}"
    exp = [e for e in _expects(drill) if e]
    if not exp:
        return False, f"[{did}] the drill pins NO specific RED reason (expect) -- any crash would count as RED"
    crash = [m for m in CRASH_MARKERS if m in out]
    if crash:
        return False, f"[{did}] RED (rc={rc}) by a CRASH ({crash[0]!r}), not the planted violation:\n{tail}"
    if drill.rc is not None and rc != drill.rc:
        return False, f"[{did}] RED with exit {rc}, expected exit {drill.rc} (a different failure path):\n{tail}"
    missing = [e for e in exp if e not in out]
    if missing:
        return False, f"[{did}] RED (rc={rc}) but not for the planted reason (missing {missing!r}):\n{tail}"
    wrong = [f for f in drill.forbid if f in out]
    if wrong:
        return False, f"[{did}] RED (rc={rc}) but ALSO via a wrong-reason path ({wrong!r}):\n{tail}"
    return True, f"[{did}] OK green-before rc=0 -> planted violation -> RED rc={rc} ({exp[0]!r})"


def run_drill(did: str, drill: Drill, repo: Path = REPO, timeout: int = 1800,
              gate_mutant: Callable[[Path], None] | None = None) -> tuple[bool, str]:
    """GREEN-before on the unmutated copy, then ONE mutation, then REQUIRE the planted-reason RED
    (red_verdict). `gate_mutant` (a vacuity twin) edits the copied GATE after setup.
    Returns (control_ok, message). A prerequisite gap is a FAILURE (never a skip)."""
    tmp = Path(tempfile.mkdtemp(prefix=f"gatereg-{did}-"))
    try:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        try:
            drill.setup(repo, tmp)
            if gate_mutant is not None:
                gate_mutant(tmp)
            if drill.env:
                env.update(drill.env(repo))
            argv = drill.run(repo, tmp)
        except DrillPrereq as e:
            return False, f"[{did}] PREREQUISITE MISSING: {e}"
        except (OSError, ValueError, KeyError, StopIteration) as e:
            return False, f"[{did}] SETUP FAILED ({type(e).__name__}: {e}) -- the drill cannot run"

        def go(argv):
            r = subprocess.run([str(a) for a in argv], cwd=str(tmp), env=env, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=timeout)
            return r.returncode, (r.stdout or "") + (r.stderr or "")
        rc0, out0 = go(argv)
        if rc0 != 0:
            return False, f"[{did}] GREEN-BEFORE failed (rc={rc0}) -- the drill cannot attribute a RED:\n{out0[-1500:]}"
        gmiss = [e for e in _green_expects(drill) if e not in out0]
        if gmiss:
            return False, (f"[{did}] VACUOUS: GREEN-BEFORE did not show {gmiss!r} (the gate ran on FEWER inputs than "
                           f"the repo pins -- narrowed):\n{out0[-1500:]}")
        try:
            drill.mutate(tmp)
        except (OSError, ValueError, KeyError, StopIteration) as e:
            return False, f"[{did}] MUTATION could not be planted ({type(e).__name__}: {e})"
        rc1, out1 = go(drill.run(repo, tmp))
        return red_verdict(did, drill, rc1, out1)
    finally:
        _rmtree_rw(tmp)


def _rmtree_rw(path: Path) -> None:
    """Remove a drill temp dir: the git object files the drift drills create are READ-ONLY, so a plain
    `rmtree(ignore_errors=True)` leaked one `gatereg-drift-baseline-*` dir per run (34 found on this box)."""
    import stat

    def _onexc(fn, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            fn(p)
        except OSError:
            pass
    shutil.rmtree(path, onexc=_onexc)


def run_twin(did: str, drill: Drill, name: str, mutant: Callable[[Path], None],
             repo: Path = REPO) -> tuple[bool, str]:
    """A vacuity twin passes iff the drill FAILS as VACUOUS when the gate itself is neutered (the drill is
    bound to the property, not to an incidental RED path). Any other outcome is a failed twin."""
    ok, msg = run_drill(did, drill, repo, gate_mutant=mutant)
    if not ok and msg.startswith(f"[{did}] VACUOUS"):         # opus r4 N2: the verdict prefix, not the tail
        return True, f"[{did} ~ twin: {name}] OK the neutered gate makes the drill FAIL (VACUOUS)"
    return False, (f"[{did} ~ twin: {name}] the drill did NOT detect the neutered gate "
                   f"({'it still passed' if ok else 'failed for another reason'}):\n{msg}")


def run_controls(tiers: set[str], only: list[str] | None = None, repo: Path = REPO,
                 drills: dict | None = None) -> list[str]:
    drills = DRILLS if drills is None else drills
    public = tree_kind(repo) == "public"
    failures = []
    for did, d in sorted(drills.items()):
        if only and did not in only:
            continue
        if d.tier not in tiers:
            continue
        if d.scope == "dev" and public:
            # structural, not a prerequisite gap: the gate itself is stripped from the public mirror (R4
            # proves every dev-only gate file is ABSENT there), so there is nothing to drill.
            print(f"[{did}] SCOPE dev-only gate: absent from this public tree by design (R4)", flush=True)
            continue
        ok, msg = run_drill(did, d, repo)
        print(msg if ok else "FAIL " + msg, flush=True)
        if not ok:
            failures.append(did)
        for name, mutant in d.twins:
            tok, tmsg = run_twin(did, d, name, mutant, repo)
            print(tmsg if tok else "FAIL " + tmsg, flush=True)
            if not tok:
                failures.append(f"{did}~{name}")
    return failures


# ------------------------------------------------------------------------------------------ CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", allow_abbrev=False)
    c.add_argument("--tree", choices=("dev", "public", "auto"), default="auto")
    k = sub.add_parser("controls", allow_abbrev=False)
    k.add_argument("--tier", choices=("py", "node", "bin", "lean", "all"), default="all")
    k.add_argument("--only-drill", nargs="+", default=None)
    # opus r5 B-1: the RUNTIME authority -- fault injection on the real drivers (scripts/gate_fault_injection.py)
    j = sub.add_parser("inject", allow_abbrev=False)
    j.add_argument("--workers", type=int, default=4)
    j.add_argument("--driver", nargs="+", default=None)
    j.add_argument("--gate", nargs="+", default=None)
    j.add_argument("--controls", action="store_true")
    j.add_argument("--pairs", action="store_true")
    j.add_argument("--keep", action="store_true")
    sub.add_parser("list", allow_abbrev=False)
    # opus r7 B-2: the receipt authority (scripts/gate_receipts.py) -- `verify` is what gate_lib.sh's runner calls
    rcp = sub.add_parser("receipts", allow_abbrev=False)
    rcp.add_argument("rest", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    if a.cmd == "receipts":
        import gate_receipts
        return gate_receipts.main(a.rest)
    if a.cmd == "inject":
        import gate_fault_injection
        fi_argv = ["--workers", str(a.workers)] + (["--driver", *a.driver] if a.driver else []) + \
                  (["--gate", *a.gate] if a.gate else []) + (["--controls"] if a.controls else []) + \
                  (["--pairs"] if a.pairs else []) + (["--keep"] if a.keep else [])
        return gate_fault_injection.main(fi_argv)
    if a.cmd == "list":
        for g in GATES:
            ctl = "WAIVED" if g["waiver"] else ", ".join(f"{x[0]}:{x[1]}" for x in g["controls"])
            print(f"{g['id']:28} [{g['scope']}{', advisory' if g['advisory'] else ''}] eps={g['entrypoints']} :: {ctl}")
        return 0
    if a.cmd == "check":
        probs = check(REPO, a.tree)
        waived = sum(1 for g in GATES if g["waiver"] or g.get("unwired"))
        paired = sum(1 for g in GATES if g["controls"] and not g.get("unwired"))
        for p in probs:
            print("RED  " + p)
        print(f"[gate-registry] {len(GATES)} gates: {paired} paired, {waived} waived (ceiling {WAIVER_CEILING}); "
              f"{len(DRILLS)} sabotage drills; tree={tree_kind(REPO) if a.tree == 'auto' else a.tree}")
        for g in GATES:
            if g["waiver"]:
                print(f"  WAIVED {g['id']}: {g['waiver']['reason']} -> {g['waiver']['followup']}")
            elif g.get("unwired"):
                print(f"  UNWIRED {g['id']}: runs nowhere until {g['unwired']['until']} -> {g['unwired']['followup']}")
        lw = sum(1 for g in GATES if g.get("local_waiver"))
        print(f"  CI-only (local_waiver) gates: {lw} (ceiling {LOCAL_WAIVER_CEILING})")
        if waived < WAIVER_CEILING:
            print(f"  NOTE waivers ({waived}) < ceiling ({WAIVER_CEILING}): tighten WAIVER_CEILING in this change")
        print("GATE-REGISTRY: " + ("FAIL" if probs else "PASS"))
        return 1 if probs else 0
    tiers = {"py", "node", "bin", "lean"} if a.tier == "all" else {a.tier}
    failures = run_controls(tiers, a.only_drill)
    print("GATE-REGISTRY CONTROLS: " + (f"FAIL {failures}" if failures else "PASS (every drilled control went RED)"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
