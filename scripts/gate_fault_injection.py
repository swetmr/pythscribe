#!/usr/bin/env python3
"""gate_fault_injection.py -- the RUNTIME authority for gate wiring: fault injection on the REAL drivers (#482, opus r5 B-1).

The invariant is BEHAVIOURAL: for every registered gate G in every driver D that invokes it,

    G fails  =>  D fails, attributably to G          (and the dual: no fault => D reaches its end GREEN)

Three consecutive review rounds defeated STATIC shell analysis with a new syntactic form (r3 invocation spellings,
r4 npm indirection, r5 exit-status swallowing: `|| :`, `|| echo`, `if G; then`, `! G`, `G &`, `set +e`, a never-called
function wrapper). Static analysis of bash cannot close that class; this module replaces the model. It runs each
driver END-TO-END, unmodified, with exactly ONE terminal forced to fail, and requires the driver to fail because of it.

HOW THE DRIVERS RUN IN MINUTES, UNMODIFIED (the "stub points" -- the ONLY things that differ from a real run):
  1. a throwaway `git clone --shared` of the working tree (branch renamed `main`, dirty tracked edits overlaid and
     committed, so Phase 0's clean-tree / on-main checks pass) plus a second clone as the release.sh MIRROR;
  2. a PATH shim directory (`bin/`) in front of PATH: every tool the drivers spawn (cargo, node, py/python, npm, npx,
     lake, expanddiff, wasm-opt, gh, pipx, curl) is a STUB that logs its argv and exits 0 with the minimal canned
     output the driver parses (`cargo test` prints the pinned `test result:` line; `cargo build --release --bin pyths`
     and `lake build` produce the artifact files the next step `[ -f ]`-checks). `git`, `bash` and `sh` are
     PASS-THROUGH shims (they exec the real binary) so every `git rev-parse` / `git diff --quiet` / `bash <script>` is
     real -- except `scripts/make-public-snapshot.sh` (stubbed: the MIRROR is a clone) and, for the faulted terminal,
     the one invocation that exits non-zero with a unique marker;
  3. a pre-planted venv dir (PIP_GATE_VENV) whose python and wasm-opt are the same shim, and the build artifacts a
     driver assumes from an earlier phase (target/release/pyths, verification/.lake/build/bin/expanddiff);
  4. for the Python driver (scripts/pretag_gate.py) a `sitecustomize.py` on PYTHONPATH that interposes
     `subprocess.run` with the SAME log / stub / fault logic (the interposition point is the process boundary, exactly
     as the PATH shim is for shell drivers);
  5. the SITE of a registered gate invocation comes from the receipt library itself (scripts/gate_lib.sh `gate`
     exports PYTHS_GATE_SITE=<caller file:line> around the wrapped command -- the same spelling its receipt carries), so
     the shim logs -- and can fault -- per INVOCATION SITE (opus r6 S-1) with NO DEBUG trap (opus r7 S-1: the trap
     clobbered `$_` and changed behaviour under `set -T`; removed). The Python interposition records the driver's
     frame lines instead. Terminals outside a `gate` wrapper (EXEMPT build/test steps) are drilled by occurrence.
  6. RECEIPTS run for real (opus r7 B-2): the drivers run under scripts/gate_lib.sh's runner exactly as on a release
     box -- the `python scripts/gate_receipts.py verify` step is PASSED THROUGH to the real interpreter (the only
     python invocation that is) -- so every GREEN run below is also a receipt-verified run, and every fault / flip
     run is judged by the receipt verifier as well as by the shim log. PATH is RESTRICTED to the shim dir + the
     system dirs (so a tool the drill omits from the shim dir is really absent: the `command -v lake || exec true`
     world). The driver TEXT (and the receipt library) is byte-identical to the working tree (asserted before each
     run: `fidelity`) -- there is no drill mode inside any driver, so the drill-mode "diff" against the real driver
     is EMPTY by construction. `set -e`, functions, `||`, subshells, `if`s, pipes, heredocs all execute for real.

WHAT IS ASSERTED, per driver D:
  GREEN dual   the unfaulted run exits 0 AND prints the driver's terminal verdict line (a driver that exits early is
               not green), AND every (G, D) pair derived below is OBSERVED in its shim log -- per SITE (opus r6 S-1):
               every unconditional invocation site the resolver found for the pair must have executed (a same-needle
               sibling line cannot keep a dead / empty-`for` / never-reached site "observed"), and a pair with no
               site executed at all is RED ("never invoked").
  fault runs   for every (G, D) pair, every OBSERVED site s and every occurrence k at s (<= OCCURRENCE_CAP): run D
               with the k-th invocation of G AT SITE s failing -> D must exit non-zero, and no OTHER registered gate
               may be invoked after the fault (a driver that continues past G to run H is RED). pretag_gate.py
               (accumulate-then-fail) must print ITS OWN failure line (`pretag_gate: RED (`) and carry the fault
               marker AFTER it (opus r6 N-2: the marker's own text can no longer satisfy the attribution).
               The cargo-test row additionally gets a `narrowed-count` fault: the k-th `cargo test` exits 0 but reports
               ONE test fewer than scripts/expected_counts.json pins for THIS platform -> the driver's count check must
               go RED (A.16 "count, don't time"; opus r6 N-1: the pin is per platform, cfg(windows)/cfg(unix) tests).
  probe flips  (opus r6 B-1, the DUAL of fault injection) the stubs are an ORACLE the driver consults: every stubbed
               probe answers "success", so a branch the real machine takes when a probe FAILS (`$ORACLE -c "import
               yaml" || { echo SKIPPED; exit 0; }`, `if probe; then <gate>; fi`) is invisible to a drill that only
               explores the all-success world. So every NON-gate invocation the GREEN run logged (distinct argv,
               occurrence-indexed, capped; derived from the log, never listed by hand -- an unobserved probe cannot
               hide) is re-run FAILING (rc 1, empty stdout), and every planted artifact is re-run ABSENT. Invariant:
               D either FAILS (loud), or exits 0 having run EVERY gate site it ran GREEN and printed its verdict --
               never "exits 0 having skipped a gate".
  controls     `--controls`: each of the reviewer's escape forms (never-called function wrapper, `|| :`, `|| echo`,
               `if G; then :; fi`, `! G || die`, `G &`, `set +e` region, `( G ) || echo`) is planted around a real
               release.sh-only gate line in the throwaway copy -> the drill itself must go RED naming G; and each
               PROBE form (`probe || { echo SKIPPED; exit 0; }` before the gate, `if probe; then G; else echo; fi`,
               `[ -f <planted artifact> ] || exit 0`) -> the probe-flip / artifact-absent arm OR the receipt
               verifier must go RED naming the skipped gate; each HOST form (opus r7 B-2: `command -v lake || {
               ...; exec true; }` on a host WITHOUT lake, `if command -v twine; then <gate>; fi` on a host WITHOUT
               twine -- builtin probes the shim never sees) is run in the tool-ABSENT world and must be RED as
               "MISSING receipt"; and the LIB form (the receipt library mutated to write the receipt BEFORE running
               the check) must still be RED via the GREEN-DESPITE arm even though the receipts verify. An escape form
               the drill does not catch is a FAILED control (the drill is bound to the property).
  coverage     drivers are DISCOVERED (opus r6 S-2): every registered row's entrypoint and every opaque sub-driver
               (a Python/node/PowerShell terminal that spawns registered gates by literal) must have a DriverSpec here
               or a reasoned gate_registry.DRIVER_SKIPS entry, else the drill is RED before it runs.

PAIRS are DERIVED from the transitive resolver of scripts/gate_registry.py (never listed by hand): every terminal it
reaches from a local driver is a pair; a terminal matched by a registered row's command is drilled under that row's
id and command needle; an EXEMPT terminal is drilled by its file / tool / module needle (its failure must fail the
driver too -- `set -e` promises it); rows invoked by a Python driver come from their `entrypoints`.
Exit: 0 = every pair RED-when-faulted + every driver GREEN unfaulted + every probe flip fail-closed; 1 = a violation;
2 = prerequisite error.
"""
from __future__ import annotations

import concurrent.futures
import dataclasses
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gate_registry as gr  # noqa: E402

REPO = gr.REPO
OCCURRENCE_CAP = 3                     # loop-generated re-invocations of one site are drilled at most this often
MARKER = "GATE-FI-FAULT"
# the scripts the bash shim stubs (exit 0 unless the pair faults them): the snapshot (its MIRROR is a clone) and the
# mirror gate (it anchors to the PUBLISHED main -- the public origin URL + a network fetch -- which a clone MIRROR
# cannot satisfy; its own behaviour is drilled by scripts/release_drills.py C27 against a bare "public" repo)
STUB_SCRIPTS = ("scripts/make-public-snapshot.sh", "scripts/mirror_gate.sh")
EXPECTED_COUNTS = gr.EXPECTED_COUNTS
PLATFORM_KEY = gr.PLATFORM_KEY
Prereq = gr.Prereq
RECEIPT_PASS = "GATE-RECEIPTS: PASS"   # the runner's verdict line every GREEN run must carry (opus r7 B-2)
RECEIPT_RED = "GATE-RECEIPTS: RED"
VERIFY_NEEDLE = "scripts/gate_receipts.py verify"      # the ONE python invocation the shim passes through
LIB_FILES = ("scripts/gate_lib.sh", "scripts/gate_receipts.py")   # fidelity-asserted with every driver
# the gate MACHINERY's own Python: the receipt verifier and its instance-set lookup (gate_registry.param_instances).
# The ONE exemption from the subprocess interposition (r11 B): a call made from any of these frames runs for REAL and
# is never logged, counted or faulted -- the drill measures the DRIVER, never the machinery that judges it.
MACHINERY = ("scripts/gate_receipts.py", "scripts/gate_registry.py")
SELF_ROW = "gate-receipts"                  # gate_receipts.SELF_ROW
# the artifacts the drill PLANTS (a driver assumes them from an earlier phase); each is also drilled ABSENT
PLANTED = ("target/release/pyths", "verification/.lake/build", "PIP_GATE_VENV")

# The local drivers the drill runs for real (the YAML workflows are frozen and not runnable locally; their step-level
# neutering is the static `_yaml_gate_steps` check). `pretag_gate.py` is the Python driver (subprocess interposition).
@dataclass
class DriverSpec:
    ep: str                              # gate_registry.EP key
    green: tuple                         # text(s) the GREEN run must end with (rc 0 alone is not green)
    argv: tuple                          # relative to the tree; `{version}` substituted
    cwd: str = ""                        # tree-relative
    stdin: str = ""
    timeout: int = 900
    python: bool = False                 # a Python driver: subprocess.run interposition instead of PATH shims
    # fail-fast (`set -e`: the driver must STOP at the failed gate -- no other gate may run after it) vs
    # accumulate-then-fail (pretag_gate.py runs every gate and exits 1 naming each RED one): attribution differs.
    stop_at_fault: bool = True
    red: tuple = ()                      # accumulate drivers: the driver's OWN failure line (opus r6 N-2)
    env: dict = field(default_factory=dict)


DRIVERS = {
    "release.sh": DriverSpec("release.sh", ("gates GREEN. Publish withheld",), ("@bash", "scripts/release.sh", "{version}")),
    "lean_gate.sh": DriverSpec("lean_gate.sh", ("LEAN-GATE: PASS",), ("@bash", "scripts/lean_gate.sh")),
    "branded_gate.sh": DriverSpec("branded_gate.sh", ("BRANDED-GATE: PASS",), ("@bash", "scripts/branded_gate.sh")),
    "pip_suite_gate.sh": DriverSpec("pip_suite_gate.sh", ("PIP-GATE: FULL PASS",), ("@bash", "scripts/pip_suite_gate.sh")),
    "pre-push": DriverSpec("pre-push", (), ("@bash", ".githooks/pre-push"),
                           stdin="refs/heads/main {sha} refs/heads/main 0000000000000000000000000000000000000000\n"),
    "pretag_gate.py": DriverSpec("pretag_gate.py", ("pretag_gate: PARTIAL/READY-EXCEPT-DEFERRED", "pretag_gate: GREEN"),
                                 ("@python", "scripts/pretag_gate.py", "{version}"), python=True, stop_at_fault=False,
                                 red=("pretag_gate: RED (",)),
}
STUB_TOOLS = ("cargo", "node", "nodejs", "py", "python", "python3", "npm", "npx", "lake", "expanddiff", "wasm-opt", "gh",
              "pipx", "curl", "cargo-about", "pytest", "playwright", "twine", "rustup")
PASSTHROUGH = ("git", "bash", "sh")
# env that would make release.sh Phase 0 / pip_suite_gate refuse (a narrowed gate) or leak host state into the drill
SCRUB_ENV = ("PIP_GATE_PYTEST_PATHS", "PIP_GATE_PYTEST_ARGS", "PIP_GATE_FAST", "PYTHSCRIBE_SKIP_PACKAGING", "PYTEST_ADDOPTS",
             "PIP_GATE_DEFER", "RELEASE_CI_DEFER", "PIP_GATE_VENV", "MIRROR", "PYTHONPATH", "PYTHS_BIN", "PYTHSCRIBE_PYTHS", "CARGO_TARGET_DIR",
             "PIP_GATE_PYTHON", "LEAN_GATE_PYTHON", "PYTHS_ORACLE_PYTHON", "PYTHS_REGISTRY_PYTHON", "BASH_ENV",
             "PYTHS_GATE_SITE", "PYTHS_RECEIPTS_PYTHON", "PYTHS_ORACLE_HASHSEED")
# ...and the WHOLE receipt run-context namespace (opus r7 B-2; codex r9 B-1): every drill run is a FRESH run under the
# runner -- scrubbed by the ONE authority, gate_receipts.scrub (CTX_NS, both prefixes), never by a name list here

SHIM = r'''#!{real_bash}
# gate_registry FAULT-INJECTION shim (scripts/gate_fault_injection.py) -- drill use only. Logs every invocation with
# its SITE, stubs the tool (exit 0 + the minimal output the driver parses), and exits non-zero with a marker for
# exactly the DRILL_NTH-th invocation matching DRILL_NEEDLE (and DRILL_SITE, when set). git / bash / sh pass through;
# so does the ONE python invocation that is the receipt verifier (scripts/gate_receipts.py verify).
tool="$(basename "$0")"; tool="${{tool%.exe}}"
site="${{PYTHS_GATE_SITE:-}}"
files=""
for a in "$@"; do
  case "$a" in -*|"") continue ;; esac
  if [ -e "$a" ]; then r="$(realpath "$a" 2>/dev/null)" && files="$files $r"; fi
done
joined="$tool $*"
joined="${{joined//$'\r'/}}"; joined="${{joined//$'\n'/\\n}}"   # ONE log line per call: an inline `-c` program's newlines
printf 'CALL\t%s\t%s\t%s\t%s\n' "$PWD" "$joined" "$files" "$site" >> "$DRILL_LOG"
hit=0
case "${{DRILL_NEEDLE_KIND:-}}" in
  cmd)  case "$joined" in *"$DRILL_NEEDLE"*) hit=1 ;; esac ;;
  file) case "$files " in *"/$DRILL_NEEDLE "*) hit=1 ;; esac ;;
  tool) sub=""; for a in "$@"; do case "$a" in -*|+*) ;; *) sub="$a"; break ;; esac; done
        if [ "$tool $sub" = "$DRILL_NEEDLE" ] || [ "$tool" = "$DRILL_NEEDLE" ]; then hit=1; fi ;;
  exact) norm="$(printf '%s
' "$joined" | sed -E -f "$DRILL_NORM_SED")"   # probe key: @WS@ / @TMP@ / @SHA@ masked
         if [ "$norm" = "$DRILL_NEEDLE" ]; then hit=1; fi ;;
esac
if [ "$hit" = 1 ] && [ -n "${{DRILL_SITE:-}}" ] && [ "$site" != "$DRILL_SITE" ]; then hit=0; fi
if [ "$hit" = 1 ]; then
  n="$(grep -c '^MATCH' "$DRILL_LOG" 2>/dev/null || true)"; n=$((n + 1))
  printf 'MATCH\t%s\t%s\n' "$n" "$joined" >> "$DRILL_LOG"
  if [ "$n" = "${{DRILL_NTH:-1}}" ] || [ "${{DRILL_NTH:-1}}" = all ]; then
    printf 'FAULT\t%s\n' "$joined" >> "$DRILL_LOG"
    if [ "${{DRILL_FAULT:-exit}}" = count ]; then
      echo "[{marker}] $DRILL_MARKER (narrowed run: $((DRILL_CARGO_TESTS - 1)) of $DRILL_CARGO_TESTS tests)" >&2
      echo "test result: ok. $((DRILL_CARGO_TESTS - 1)) passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s"
      exit 0
    fi
    echo "[{marker}] $DRILL_MARKER" >&2
    exit 1
  fi
fi
case "$tool" in
  git) exec "$DRILL_REAL_GIT" -c user.name=gate-fi -c user.email=fi@gate.invalid -c commit.gpgsign=false "$@" ;;
  py|python|python3)
    case " $* " in *" scripts/gate_receipts.py verify "*)
      while [ $# -gt 0 ]; do case "$1" in -[0-9]*) shift ;; *) break ;; esac; done   # `py -3.14 ...` -> real python
      exec "$DRILL_REAL_PY" "$@" ;;
    esac
    # the corpus REGISTRY read (`-m tools.evidence.core subjects conformance-harness`, stdlib, `-E -s -S`): passed
    # through so $CORPORA is the real registered set and the per-corpus ratchet / emission loops run (stubbed) --
    # its probe flip (an empty list) must then be caught as a skipped gate site
    case " $* " in *" -m tools.evidence.core subjects "*)
      while [ $# -gt 0 ]; do case "$1" in -[0-9]*) shift ;; *) break ;; esac; done
      exec "$DRILL_REAL_PY" "$@" ;;
    esac
    # a registered PYTHON DRIVER (scripts/pretag_gate.py under release.sh) runs for REAL under the interposition
    # (opus r8 B-4: its rows are obligations of the parent's run, so it must really run and leave its receipts)
    for a in "$@"; do
      case "$a" in -*) continue ;; esac
      for s in ${{DRILL_PY_DRIVERS:-}}; do
        case "$a" in "$s"|*/"$s")
          while [ $# -gt 0 ]; do case "$1" in -[0-9]*) shift ;; *) break ;; esac; done
          exec "$DRILL_REAL_PY" "$@" ;;
        esac
      done
      break
    done
    # sweep18b: `python -m venv DIR` (pip_suite_gate.sh's floor leg) leaves DIR/bin/python -- the shim itself, as
    # `cargo build` leaves target/release/pyths -- so the driver's next line (`"$FLOOR_PY" -m pip ...`) is a stubbed call
    if [ "${{1:-}}" = -m ] && [ "${{2:-}}" = venv ] && [ -n "${{3:-}}" ]; then
      mkdir -p "$3/bin" && cp "$0" "$3/bin/python" && chmod +x "$3/bin/python"
    fi
    # relfast0210: release.sh reads the last line of the release-machine units, not only their exit code
    case " $* " in *" scripts/release_machine_units.py "*) echo "RELEASE-MACHINE-UNITS: PASS (1 listed)" ;; esac
    # sweep18b: a stubbed GREEN pytest run leaves what the real one leaves for the driver's pinned two-host coverage
    # check (the selection plugin's line + every executed-case and the completion marker, from the driver's own pins)
    case " $* " in *" -m pytest "*)
      if [ -n "${{PYTHSCRIBE_TWO_HOST_MARKERS:-}}" ] && [ -f "${{DRILL_TWO_HOST_FILE:-}}" ]; then
        cat "$DRILL_TWO_HOST_FILE" >> "$PYTHSCRIBE_TWO_HOST_MARKERS"
      fi ;;
    esac ;;
esac
case "$tool" in
  bash|sh)
    for a in "$@"; do
      case "$a" in -*) continue ;; esac
      for s in $DRILL_STUB_SCRIPTS; do     # `scripts/x.sh` or `$ROOT/scripts/x.sh` (release.sh spells both)
        case "$a" in "$s"|*/"$s") echo "[drill] stubbed script $a"; exit 0 ;; esac
      done
      break
    done
    exec "$DRILL_REAL_BASH" "$@" ;;
  cargo)
    case "$1" in
      test) echo "running $DRILL_CARGO_TESTS tests"
            echo "test result: ok. $DRILL_CARGO_TESTS passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s" ;;
      build) td=target; prev=""                  # `--target-dir D` (r8: the pip gate's test-faults compiler)
             for a in "$@"; do [ "$prev" = --target-dir ] && td="$a"; prev="$a"; done
             # (two tests: the old single `*" --release "*" --bin pyths "*` glob never matched adjacent flags --
             # " --release " and " --bin " cannot share their separating space)
             case " $* " in *" --bin pyths "*) case " $* " in *" --release "*)
               mkdir -p "$td/release" && : > "$td/release/pyths" ;; esac ;; esac ;;
    esac ;;
  lake) if [ "${{1:-}}" = build ]; then mkdir -p .lake/build/bin && cp "$0" .lake/build/bin/expanddiff && chmod +x .lake/build/bin/expanddiff; fi ;;
  wasm-opt) case " $* " in *" --version "*) echo "wasm-opt version 123 (version_123)" ;; esac ;;
  node|nodejs) case "${{1:-}}" in -v|--version) echo "v22.15.0" ;; esac ;;
esac
exit 0
'''

SITECUSTOMIZE = r'''# gate_registry FAULT-INJECTION interposition for Python drivers (scripts/gate_fault_injection.py) -- drill only.
# Mirrors the PATH shim: every subprocess.run is logged with its SITE (the driver's frame lines, innermost first);
# stub tools return rc 0 with canned output; the DRILL_NTH-th invocation matching DRILL_NEEDLE (and DRILL_SITE) returns
# rc 1 with the fault marker; git passes through.
import os, subprocess, sys
_orig = subprocess.run
_STUB = set(os.environ.get("DRILL_STUB_TOOLS", "").split())
_DRV = os.environ.get("DRILL_PY_DRIVER", "").replace("\\", "/")
# the OTHER registered Python drivers (opus r8 B-4: pretag_gate.py really runs under release.sh's drill): a subprocess
# made from inside one of them belongs to THAT driver's own drill -- logged with a `nested:` site, never faulted or
# counted as an occurrence of the drilled driver's pairs (its pytest call would otherwise match pip-suite-pytest)
_NESTED = [f for f in os.environ.get("DRILL_PY_DRIVERS", "").replace("\\", "/").split() if f != _DRV]
_MACHINERY = MACHINERY_FILES
def _machinery():
    f = sys._getframe(2)
    while f is not None:
        fn = f.f_code.co_filename.replace("\\", "/")
        if any(fn == m or fn.endswith("/" + m) for m in _MACHINERY):
            return True
        f = f.f_back
    return False
def _done(argv, rc, out, err, kw):
    # mimic subprocess.run's REAL result (r11 B): bytes unless text/universal_newlines/encoding/errors; a stream is
    # captured only under capture_output / PIPE (else it goes to this process's own stream and the field is None);
    # stderr=STDOUT merges; check=True raises CalledProcessError on rc != 0
    text = bool(kw.get("text") or kw.get("universal_newlines") or kw.get("encoding") or kw.get("errors"))
    cap = bool(kw.get("capture_output"))
    so, se = kw.get("stdout"), kw.get("stderr")
    cap_out, cap_err = cap or so == subprocess.PIPE, cap or se == subprocess.PIPE
    if se == subprocess.STDOUT:
        out, err, cap_err = out + err, "", False
    if not cap_out and out:
        sys.stdout.write(out)
        sys.stdout.flush()
    if not cap_err and err:
        sys.stderr.write(err)
        sys.stderr.flush()
    conv = (lambda x: x) if text else (lambda x: x.encode("utf-8"))
    r = subprocess.CompletedProcess(argv, rc, conv(out) if cap_out else None, conv(err) if cap_err else None)
    if kw.get("check") and rc:
        raise subprocess.CalledProcessError(rc, argv, r.stdout, r.stderr)
    return r
def _tool(a0):
    b = os.path.basename(str(a0)).lower()
    b = b[:-4] if b.endswith(".exe") else b
    if str(a0) == sys.executable or b.startswith("python") or b == "py":
        return "python"
    return b[:-4] if b.endswith(".cmd") else b
def _site():
    f, lines = sys._getframe(1), []
    while f is not None:
        fn = f.f_code.co_filename.replace("\\", "/")
        if _DRV and (fn == _DRV or fn.endswith("/" + _DRV)):
            lines.append(str(f.f_lineno))
        f = f.f_back
    if lines:
        return _DRV + ":" + "<".join(lines)
    f = sys._getframe(1)
    while f is not None:
        fn = f.f_code.co_filename.replace("\\", "/")
        for n in _NESTED:
            if fn == n or fn.endswith("/" + n):
                return "nested:" + n + ":" + str(f.f_lineno)
        f = f.f_back
    return ""
def _run(args, *a, **kw):
    if _machinery():                               # the verifier / its instance lookup: never interposed (r11 B)
        return _orig(args, *a, **kw)
    argv = [str(x) for x in (args if isinstance(args, (list, tuple)) else [args])]
    cwd = kw.get("cwd") or os.getcwd()
    tool = _tool(argv[0])
    files = []
    for w in argv[1:]:
        if w.startswith("-") or not w:
            continue
        p = w if os.path.isabs(w) else os.path.join(str(cwd), w)
        if os.path.exists(p):
            files.append(os.path.realpath(p).replace("\\", "/"))
    joined = " ".join([tool] + [w.replace("\\", "/") for w in argv[1:]])
    site = _site()
    log = os.environ["DRILL_LOG"]
    with open(log, "a", encoding="utf-8") as f:
        f.write("CALL\t%s\t%s\t%s\t%s\n" % (str(cwd).replace("\\", "/"), joined, " ".join(files), site))
    kind, needle = os.environ.get("DRILL_NEEDLE_KIND", ""), os.environ.get("DRILL_NEEDLE", "")
    hit = False
    if site.startswith("nested:"):
        kind = ""                                  # another Python driver's call: not this drill's to fault
    if kind == "cmd":
        hit = needle in joined
    elif kind == "file":
        hit = any(f.endswith("/" + needle) for f in files)
    elif kind == "tool":
        sub = next((w for w in argv[1:] if not w.startswith(("-", "+"))), "")
        hit = needle in (tool, "%s %s" % (tool, sub))
    elif kind == "exact":
        import json, re
        norm = joined
        for pat, rep in json.loads(os.environ.get("DRILL_NORM_JSON", "[]")):
            norm = re.sub(pat, rep, norm)
        hit = norm == needle
    if hit and os.environ.get("DRILL_SITE") and site != os.environ["DRILL_SITE"]:
        hit = False
    if hit:
        with open(log, encoding="utf-8") as f:
            n = sum(1 for ln in f if ln.startswith("MATCH")) + 1
        with open(log, "a", encoding="utf-8") as f:
            f.write("MATCH\t%d\t%s\n" % (n, joined))
        nth = os.environ.get("DRILL_NTH", "1")
        if nth == "all" or n == int(nth):
            with open(log, "a", encoding="utf-8") as f:
                f.write("FAULT\t%s\n" % joined)
            return _done(argv, 1, "", "[%s] %s\n" % ("MARKER_TOKEN", os.environ.get("DRILL_MARKER", "")), kw)
    if tool == "git":
        return _orig(args, *a, **kw)
    out = ""
    if tool == "cargo" and argv[1:2] == ["test"]:
        out = "test result: ok. %s passed; 0 failed; 0 ignored; 0 measured; 0 filtered out\n" % os.environ.get("DRILL_CARGO_TESTS", "0")
    elif tool == "pytest" or argv[1:3] == ["-m", "pytest"]:
        # sweep18b: pretag_gate.py's count verdict (L1 layout / L5 smoke) needs a pytest summary at its pinned floor;
        # an empty stub output was "no pytest summary line" -> the unfaulted pretag (and release.sh) RED
        out = "%s passed in 0.01s\n" % os.environ.get("DRILL_PYTEST_PASSED", "1")
    return _done(argv, 0, out, "", kw)
subprocess.run = _run
'''.replace("MARKER_TOKEN", MARKER).replace("MACHINERY_FILES", repr(MACHINERY))


@dataclass
class Pair:
    gate: str                            # registered row id, or the terminal key for an EXEMPT terminal
    driver: str                          # DRIVERS key
    kind: str                            # cmd | file | tool
    needle: str
    faults: tuple = ("exit",)            # "exit" and, for the cargo-test row, "count"
    sites: tuple = ()                    # the UNCONDITIONAL static invocation sites (file:line) the resolver found
    dead: tuple = ()                     # sites that can NEVER run (an empty-literal `for` body)
    cond_sites: tuple = ()               # CONDITIONAL sites (if / && / fn bodies): a receipt OR an allowlisted skip
    control: bool = False                # opus r8 S-1: the row's paired `selftest` CONTROL (a `control` receipt), not the gate
    riders: tuple = ()                   # registry rows that `rides` this gate's line (gate_registry._gate): faulting
                                         # this pair is their drill too -- they have no gate line of their own
    when_sites: tuple = ()               # relfast0210: ((VAR, value), site): sites that exist only in the run with that switch
    variant: int = 0                     # sweep18b: which of the row's `selftest` controls (a row may declare several)

    @property
    def key(self) -> str:
        sfx = ("~selftest" + (str(self.variant + 1) if self.variant else "")) if self.control else ""
        return f"{self.gate}{sfx} @ {self.driver}"


def _needle_matches(kind: str, needle: str, joined: str, files: list[str]) -> bool:
    """The SAME rule the shim / sitecustomize apply (kept in one place for the log post-processing)."""
    if kind == "cmd":
        return needle in joined
    if kind == "file":
        return any(f.endswith("/" + needle) for f in files)
    if kind == "tool":
        words = joined.split()
        tool = words[0] if words else ""
        sub = next((w for w in words[1:] if not w.startswith(("-", "+"))), "")
        return needle in (tool, f"{tool} {sub}")
    if kind == "exact":
        return joined == needle
    return False


def _cmd_variants(g: dict) -> list[str]:
    return [g["cmd"]] if isinstance(g["cmd"], str) else list(dict.fromkeys(g["cmd"].values()))


def _sites(t: dict, d: str, needle: str | None) -> tuple[tuple, tuple, tuple]:
    """(unconditional, dead, conditional) sites of terminal `t` for driver `d`, restricted to cmdlines carrying `needle`."""
    live, dead, cond_ = set(), set(), set()
    for site, cmdline, cond, is_dead in t.get("sites_by_driver", {}).get(d, ()):
        if needle is not None and needle not in cmdline:
            continue
        if is_dead:
            dead.add(site)
        elif not cond:
            live.add(site)
        else:
            cond_.add(site)
    return tuple(sorted(live)), tuple(sorted(dead)), tuple(sorted(cond_))


def _needle_of(g: dict, v: str) -> str:
    """The RUNTIME needle of a row (opus r7: `needle` when the static cmd spells a shell variable)."""
    return g.get("needle") or v


# #570: a RUNTIME needle is matched against the argv the shim logs, i.e. AFTER the shell expanded every variable, so a
# needle that spells one (`--repo $ROOT`, `${X}`, `$(cmd)`) can never match: the pair is unobservable by construction
# and the GREEN dual reports it as "NEVER INVOKED" for a reason that has nothing to do with the driver. The class is
# refused at the ONE needle authority, by name, before any run (the row needs a `needle` without the variable).
_SHELL_VAR = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*|\{|\(|[0-9@*#?$!-])")


def needle_problems(pairs: list["Pair"]) -> list[str]:
    """Every derived pair whose runtime `cmd` needle carries an unexpanded shell variable (it can never match)."""
    return [f"[{p.key}] UNMATCHABLE NEEDLE {p.needle!r}: it spells the shell variable {m.group(0)!r}, which the driver "
            f"expands before the shim sees the argv -- give the row a runtime `needle` without it (gate_registry._gate)"
            for p in pairs if p.kind == "cmd" for m in [_SHELL_VAR.search(p.needle)] if m]


def derive_pairs(root: Path = REPO, gates: list[dict] | None = None, drivers: dict | None = None,
                 manifest: dict | None = None) -> list[Pair]:
    """Every (G, D) the drill faults, read from the DECLARED manifest (#498/#482 r13 -- the same authority the receipt
    verifier reads; never re-derived by modelling bash): for a shell driver, every declared `gate` / `gate_control`
    site of it and of its nested SHELL drivers (sites spelled by gate_registry.manifest_sites), needle = the row's
    command for the site's own driver (a control: its selftest); for a Python driver, its declared gates. Only drivers
    whose file is in THIS tree (release.sh is stripped from the public tree)."""
    gates = gr.GATES if gates is None else gates
    drivers = DRIVERS if drivers is None else drivers
    m = gr.load_manifest(root) if manifest is None else manifest
    ids = {g["id"]: g for g in gates}
    byfile = {spec["file"]: d for d, spec in m["drivers"].items()}
    pairs: dict[tuple, Pair] = {}

    def needle(g: dict, ep: str, control: bool) -> str:
        if control:
            return next(c[1] for c in g["controls"] if c[0] == "selftest")
        return _needle_of(g, g["cmd"] if isinstance(g["cmd"], str) else g["cmd"].get(ep, _cmd_variants(g)[0]))

    def control_variant(g: dict, s: dict) -> tuple[int, str]:
        """sweep18b: a row with SEVERAL `selftest` controls (gen-linc-lean: --selftest-lean, --selftest-checker) has
        one pair per selftest, each needled by the selftest its own site's line runs -- keyed by the row alone, the
        second site was judged against the first needle and was "NEVER INVOKED" in every green run."""
        sts = [c[1] for c in g["controls"] if c[0] == "selftest"]
        try:
            text = (root / s["file"]).read_text(encoding="utf-8").splitlines()[s["line"] - 1]
        except (OSError, IndexError):
            text = ""
        for i, st in enumerate(sts):
            if st in text:
                return i, st
        return 0, sts[0]

    def shell(d: str, top: str, seen: frozenset) -> None:
        for s in gr.manifest_sites(root, m, d)[0]:
            g = ids.get(s["gate"])
            if s["kind"] == "skip" or g is None:
                continue
            ctl = s["kind"] == "control"
            v, n = control_variant(g, s) if ctl else (0, needle(g, byfile[s["file"]], False))
            key = (s["gate"] + ("~selftest" if ctl else ""), top, v)
            p = pairs.setdefault(key, Pair(s["gate"], top, "cmd", n, ("exit", "count") if n.startswith("cargo test")
                                            else ("exit",), control=ctl, variant=v))
            site = f"{s['file']}:{s['line']}"
            if "when" in s:
                p.when_sites = tuple(sorted({*p.when_sites, (tuple(s["when"]), site)}))
            elif s.get("cond"):
                p.cond_sites = tuple(sorted({*p.cond_sites, site}))
            else:
                p.sites = tuple(sorted({*p.sites, site}))
        for n in m["drivers"][d].get("nested", []):
            if n not in seen and not m["drivers"][n].get("python"):
                shell(n, top, seen | {n})
    for d, spec in drivers.items():
        ds = m["drivers"].get(d)
        if ds is None or not (root / gr.EP[d]).is_file():
            continue
        if spec.python:
            for gid in ds.get("gates", []):
                if gid in ids:
                    pairs.setdefault((gid, d, 0), Pair(gid, d, "cmd", needle(ids[gid], d, False)))
        else:
            shell(d, d, frozenset({d}))
            # the receipt VERIFIER is the driver's last step (gate_lib.sh runs it after the child): it is drilled too
            # -- its failure must fail the driver (opus r7 B-2); it leaves no receipt, so it has no declared site
            if SELF_ROW in ids:
                pairs.setdefault((SELF_ROW, d, 0), Pair(SELF_ROW, d, "cmd", _needle_of(ids[SELF_ROW], _cmd_variants(ids[SELF_ROW])[0])))
    # a row that `rides` a host's gate line (gate_registry._gate; validated by check's R2 RIDES) is drilled by every
    # non-control pair of its host: the host line IS its runner, so the host fault is its fault
    for g in gates:
        if g.get("rides"):
            for p in pairs.values():
                if p.gate == g["rides"] and not p.control:
                    p.riders = tuple(sorted({*p.riders, g["id"]}))
    return sorted(pairs.values(), key=lambda p: (p.driver, p.gate, p.control, p.variant))


# ------------------------------------------------------------------------------------------ workspace
def _real(tool: str) -> str:
    p = shutil.which(tool)
    if not p:
        raise Prereq(f"{tool} not found on PATH")
    return p


def _posix(p: str) -> str:
    if os.name == "nt":
        try:
            return subprocess.run(["cygpath", "-u", p], capture_output=True, text=True, timeout=30).stdout.strip() or p
        except (OSError, subprocess.SubprocessError):
            return p
    return p


def _git(cwd: Path, *args, check: bool = True, timeout: int = 300) -> subprocess.CompletedProcess:
    argv = ["git", "-C", str(cwd), "-c", "user.name=gate-fi", "-c", "user.email=fi@gate.invalid", "-c", "core.autocrlf=false",
            "-c", "commit.gpgsign=false", *args]
    r = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if check and r.returncode != 0:
        raise Prereq(f"git {' '.join(args)} failed: {r.stderr.strip()[-400:]}")
    return r


def _dirty_tracked(root: Path) -> list[str]:
    """Modified tracked files AND untracked (not ignored) files: the drill runs the drivers AS THEY ARE ON DISK."""
    out = _git(root, "status", "--porcelain", "--untracked-files=all").stdout
    return [ln[3:].split(" -> ")[-1].strip().strip('"') for ln in out.splitlines() if ln.strip()]


class Workspace:
    """One worker's throwaway trees: the drill clone (+ its MIRROR clone, named as release.sh's default sibling), the
    shim dir, the planted venv."""

    def __init__(self, root: Path, base: Path, idx: int, cargo_tests: int):
        self.root, self.idx = root, idx
        self.dir = base / f"w{idx}"
        self.tree = self.dir / "tree"
        self.mirror = self.dir / "pythscribe-public"      # release.sh's DEFAULT `$ROOT/../pythscribe-public` (opus r8 B-2)
        self.venv = self.dir / "venv"
        self.bin = base / "bin"
        self.pydir = base / "py"
        self.cargo_tests = cargo_tests
        self.mutated = False
        self.norm_py, self.norm_sed = self.norm_rules()
        # a sed SCRIPT FILE (an env VALUE spelling `C:\...` is path-mangled by the MSYS runtime; a file path is not)
        self.norm_sed_file = self.dir / "norm.sed"

    def norm_rules(self) -> tuple[list, str]:
        """The probe-key masks, as Python (regex, repl) pairs AND the equivalent `sed -E` script: this worker's dir
        (every spelling) -> @WS@; the temp root + its first child (a mktemp dir/file) -> @TMP@; a 40-hex sha -> @SHA@."""
        tmp = tempfile.gettempdir()

        def spellings(p: str) -> list[str]:
            return [x for x in dict.fromkeys([p, p.replace("\\", "/"), _posix(p)]) if x]

        def sed_esc(lit: str) -> str:               # a LITERAL inside `sed -E s#...#` (backslash first)
            return re.sub(r"([\\/.*\[\]^$+?(){}|#])", r"\\\1", lit)
        py, sed = [], []
        for w in spellings(str(self.dir)):
            py.append((re.escape(w), "@WS@"))
            sed.append(f"s#{sed_esc(w)}#@WS@#g")
        for t in spellings(tmp) + ["/tmp"]:
            py.append((re.escape(t) + r"[/\\][^ /\\]*", "@TMP@"))
            sed.append(f"s#{sed_esc(t)}[/\\\\][^ /\\\\]*#@TMP@#g")
        py.append((r"\b[0-9a-f]{40}\b", "@SHA@"))
        sed.append(r"s#\b[0-9a-f]{40}\b#@SHA@#g")
        return py, "; ".join(sed)

    def build(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.norm_sed_file.write_text(self.norm_sed.replace("; ", "\n") + "\n", encoding="utf-8", newline="\n")
        _git(self.root, "clone", "-q", "--shared", "--no-hardlinks", str(self.root), str(self.tree), timeout=600)
        _git(self.tree, "checkout", "-q", "-B", "main")
        # overlay the working tree's dirty TRACKED edits (the drill runs the drivers as they are on disk)
        for rel in _dirty_tracked(self.root):
            src, dst = self.root / rel, self.tree / rel
            if src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            elif dst.exists():
                dst.unlink()
        _git(self.tree, "add", "-A")
        _git(self.tree, "commit", "-q", "--allow-empty", "-m", "drill overlay")
        _git(self.tree, "clone", "-q", "--shared", "--no-hardlinks", str(self.tree), str(self.mirror), timeout=600)
        _git(self.mirror, "checkout", "-q", "-B", "main")
        self.base_sha = _git(self.tree, "rev-parse", "HEAD").stdout.strip()     # what reset() returns to
        for t in (self.tree, self.mirror):
            (t / ".git" / "info").mkdir(exist_ok=True)
            (t / ".git" / "info" / "exclude").write_text("target/\n.lake/\n", encoding="utf-8")
        for t in (self.tree, self.mirror):                         # the clone INHERITS the real tag: drop it now
            self.drop_tags(t)
        self.plant(self.tree)
        self.plant(self.mirror)
        self.plant_venv()

    def plant(self, tree: Path) -> None:
        (tree / "target" / "release").mkdir(parents=True, exist_ok=True)
        (tree / "target" / "release" / "pyths").write_bytes(b"")
        lake = tree / "verification" / ".lake" / "build" / "bin"
        lake.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.bin / "cargo", lake / "expanddiff")
        os.chmod(lake / "expanddiff", 0o755)

    def plant_venv(self) -> None:
        # sweep18b: + the pinned CPython 3.12 at provision_oracles.py's `cpython_exe` layout -- pip_suite_gate.sh's
        # floor leg EXECUTES it (`"$FLOOR_BASE" -m venv`) after the (stubbed) provisioner; without it the unfaulted
        # driver died with exit 127 before any later gate ran (every later pair "NEVER INVOKED")
        for sub in ("bin", "Scripts", "binaryen/bin", "oracles/cpython-3.12/bin"):
            (self.venv / sub).mkdir(parents=True, exist_ok=True)
        for rel in ("bin/python", "binaryen/bin/wasm-opt", "oracles/cpython-3.12/bin/python3"):
            shutil.copy2(self.bin / "cargo", self.venv / rel)
            os.chmod(self.venv / rel, 0o755)
        # sweep18b: the two-host engine gate's PINNED Chicory jars (pip_suite_gate.sh CHICORY_JARS), copied from the
        # caller's provisioned PIP_GATE_VENV when each matches its pin: the driver checks real bytes against the sha256
        # (no stub can), and `curl` is a stub here. Absent, the unfaulted driver stops at that check (a clear RED).
        _plant_chicory(self.root, self.venv)
        # the venv "python.exe" would be picked by pip_suite_gate.sh (`[ -f Scripts/python.exe ]`) -- it is the bash
        # shim, which Windows cannot exec as .exe; keep only the POSIX one so `$VPY` = bin/python.
        (self.venv / "Scripts" / "python.exe").unlink(missing_ok=True)

    def unplant(self, name: str) -> None:
        """Remove ONE planted artifact (the artifact-absent probe flip): the next reset() re-plants it."""
        if name == "PIP_GATE_VENV":
            _rmtree(self.venv, quiet=True)
            return
        for t in (self.tree, self.mirror):
            p = t / name
            if p.is_dir():
                _rmtree(p, quiet=True)
            elif p.exists():
                p.unlink()

    def reset(self) -> None:
        for t in (self.tree, self.mirror):
            if self.mutated and t is self.tree:
                _git(t, "reset", "-q", "--hard", self.base_sha)      # drop the control mutant commit
            _git(t, "checkout", "-q", "--", ".")
            _git(t, "clean", "-fdq", "-e", "target/", "-e", ".lake/")
            self.drop_tags(t)
            self.plant(t)
        if not (self.venv / "bin" / "python").is_file():
            self.plant_venv()
        self.mutated = False

    def drop_tags(self, t: Path) -> None:
        """FAIL-CLOSED tag reset (r11 D): the release tags a drill run may create (this version, the v9.9.9 control)
        are deleted AND verified absent -- a clone inherits the REAL tag, and a silently failed delete made the GREEN
        dual abort in Phase 5b on a tag it never cut."""
        for tag in (self.version(), "v9.9.9"):
            _git(t, "tag", "-d", tag, check=False)                  # absent is fine; the verification below decides
            left = _git(t, "tag", "-l", tag).stdout.strip()
            if left:
                raise Prereq(f"drill tree {t}: tag {tag} is still present after `git tag -d` -- the reset cannot "
                             f"return to a tag-free tree")

    def version(self) -> str:
        return "v" + gr._cur_version(self.root)

    def mutate_driver(self, rel: str, text: str) -> None:
        """Plant a mutated driver (controls): committed, so Phase 0's clean-tree check is not what goes RED."""
        (self.tree / rel).write_text(text, encoding="utf-8", newline="\n")
        _git(self.tree, "add", "-A")
        _git(self.tree, "commit", "-q", "-m", "drill control mutant")
        self.mutated = True

    def fidelity(self, rel: str) -> None:
        for r in (rel, *LIB_FILES):
            a, b = (self.root / r).read_bytes(), (self.tree / r).read_bytes()
            if a != b:
                raise Prereq(f"drill copy of {r} differs from the working tree -- the drill would not run the REAL driver")

    def bin_without(self, tools: tuple) -> Path:
        """A shim dir with `tools` REMOVED (the tool-absent world: `command -v <tool>` fails for real)."""
        if not tools:
            return self.bin
        d = self.bin.parent / ("bin-absent-" + "-".join(sorted(tools)))
        if not d.is_dir():
            d.mkdir()
            for p in self.bin.iterdir():
                if p.name not in tools and p.stem not in tools:
                    shutil.copy2(p, d / p.name)
                    os.chmod(d / p.name, 0o755)
        return d


def make_shims(base: Path) -> None:
    real_bash = _posix(_real("bash"))
    bin_ = base / "bin"
    bin_.mkdir(parents=True, exist_ok=True)
    body = SHIM.format(real_bash=real_bash, marker=MARKER)
    for t in (*STUB_TOOLS, *PASSTHROUGH):
        p = bin_ / t
        p.write_text(body, encoding="utf-8", newline="\n")
        os.chmod(p, 0o755)
        if os.name == "nt" and t not in PASSTHROUGH:
            # a Python driver's `shutil.which(tool)` on Windows looks for a PATHEXT name: under the RESTRICTED PATH
            # (opus r7 B-2) the ambient node.cmd / npm.cmd are gone, so the shim dir carries a `.cmd` twin. It is
            # never executed (the sitecustomize interposition answers every subprocess.run and maps `x.cmd` -> `x`).
            (bin_ / f"{t}.cmd").write_text("@echo off\r\nexit /b 0\r\n", encoding="utf-8", newline="")
    py = base / "py"
    py.mkdir(exist_ok=True)
    (py / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8", newline="\n")
    # a drill-owned HOME: drivers prepend `$HOME/.elan/bin` (lean_gate.sh, pre-push) -- the REAL lake must not beat the
    # shim -- and the throwaway trees need a git identity for Phase 5's commit/tag.
    home = base / "home"
    home.mkdir(exist_ok=True)
    (home / ".gitconfig").write_text("[user]\n\tname = gate-fi\n\temail = fi@gate.invalid\n[core]\n\tautocrlf = false\n"
                                     "[commit]\n\tgpgsign = false\n[safe]\n\tdirectory = *\n", encoding="utf-8", newline="\n")


def _expected_cargo_tests(root: Path) -> int:
    """The pinned workspace test count for THIS platform (opus r6 N-1; ONE reader: gate_registry.expected_count, shared
    with the receipt verifier's A.16 count check). A platform without a measured pin is a prerequisite error, exactly
    as release.sh dies on it."""
    return gr.expected_count(root, "cargo_test_workspace")


def _plant_chicory(root: Path, venv: Path) -> None:
    import hashlib
    src = os.environ.get("PIP_GATE_VENV")
    if not src:
        return
    f = root / "scripts" / "pip_suite_gate.sh"
    if not f.is_file():
        return
    t = f.read_text(encoding="utf-8")
    pins = re.findall(r'^  "[\w.]+:([\w.-]+):([\w.]+) ([0-9a-f]{64})"$', t, re.M)
    (venv / "chicory").mkdir(parents=True, exist_ok=True)
    for artifact, version, sha in pins:
        jar = Path(src) / "chicory" / f"{artifact}-{version}.jar"
        if jar.is_file() and hashlib.sha256(jar.read_bytes()).hexdigest() == sha:
            shutil.copy2(jar, venv / "chicory" / jar.name)


def _two_host_markers(tree: Path, wsdir: Path) -> Path:
    """sweep18b: the marker lines a GREEN two-host positive test writes, built from pip_suite_gate.sh's OWN pins
    (TWO_HOST_POSITIVE / TWO_HOST_LEGS / TWO_HOST_KERNELS) -- the check's controls: test_two_host_requirement.py."""
    f = tree / "scripts" / "pip_suite_gate.sh"
    t = f.read_text(encoding="utf-8") if f.is_file() else ""
    pos = re.search(r'^TWO_HOST_POSITIVE="([^"]+)"$', t, re.M)
    legs = re.search(r"^TWO_HOST_LEGS=\(([^)]*)\)$", t, re.M)
    kern = re.search(r"^TWO_HOST_KERNELS=\(([^)]*)\)$", t, re.M)
    out = wsdir / "two_host_markers"
    if not (pos and legs and kern):
        out.unlink(missing_ok=True)                # no pins (an older driver): nothing to emulate
        return out
    lines = ["selection\t1"] + [f"case\t{l}\t{k}" for l in legs.group(1).split() for k in kern.group(1).split()]
    out.write_text("\n".join(lines + [f"complete\t{pos.group(1)}"]) + "\n", encoding="utf-8")
    return out


def _pytest_floor(tree: Path) -> int:
    """sweep18b: the largest `*_MIN_PASSED` pin of pretag_gate.py's count verdicts (its ONE text), so a stubbed pytest
    call reports a GREEN count at every floor (the count verdicts' own controls: test_pretag_count_controls.py)."""
    import re as _re
    f = tree / "scripts" / "pretag_gate.py"
    t = f.read_text(encoding="utf-8") if f.is_file() else ""      # a tree without pretag (a synthetic driver tree)
    pins = [int(n) for n in _re.findall(r"(?m)^[A-Z_]+_MIN_PASSED = (\d+)$", t)]
    return max(pins, default=1)


def system_path() -> list[str]:
    """The RESTRICTED PATH tail behind the shim dir: only the dirs of the real bash / git and the OS utility dirs
    (opus r7 B-2: a tool the shim dir omits must be really absent -- an ambient elan / twine must not answer a
    `command -v` the drill wants to fail)."""
    dirs = [os.path.dirname(_real("bash")), os.path.dirname(_real("git"))]
    if os.name == "nt":
        sysroot = os.environ.get("SystemRoot", r"C:\Windows")
        dirs += [os.path.join(sysroot, "System32"), sysroot]
    else:
        dirs += ["/usr/bin", "/bin"]
    return list(dict.fromkeys(dirs))


# ------------------------------------------------------------------------------------------ running
@dataclass
class Run:
    rc: int
    out: str
    calls: list            # [(joined, files, site)]
    faults: int
    matches: int
    seconds: float


def _norm_site(site: str, ws: "Workspace") -> str:
    """`${BASH_SOURCE[0]}:${LINENO}` as the trap exported it -> the resolver's `repo/relative/file:line` spelling."""
    if not site or ":" not in site:
        return site
    f, _, ln = site.rpartition(":")
    f = f.replace("\\", "/")
    if f.startswith("./"):
        f = f[2:]
    for base in (ws.tree, ws.mirror):
        for b in (base.as_posix(), _posix(str(base))):
            if b and f.startswith(b + "/"):
                f = f[len(b) + 1:]
    m = re.match(r"^[A-Za-z]:/", f)
    if m or f.startswith("/"):
        f = re.sub(r"^.*?/(?:tree|pythscribe-public)/", "", f)
    return f"{f}:{ln}"


def run_driver(ws: Workspace, spec: DriverSpec, pair: Pair | None = None, nth: int | str = 1, fault: str = "exit",
               check_fidelity: bool = True, site: str | None = None, probe: str | None = None, absent: tuple = (),
               absent_tools: tuple = (), extra_env: dict | None = None) -> Run:
    """Run D once. `pair` + `nth` (+ `site`) fault a gate occurrence (`nth="all"`: every occurrence); `probe` faults
    the nth invocation of EXACTLY that argv (rc 1, empty stdout); `absent` names planted artifacts to remove first;
    `absent_tools` names stub tools REMOVED from PATH (the tool-absent world); `extra_env` is a driver mode."""
    if check_fidelity:
        ws.fidelity(gr.EP[spec.ep])
    for name in absent:
        ws.unplant(name)
    log = ws.dir / f"log-{time.time_ns()}.tsv"
    log.write_text("", encoding="utf-8")
    import gate_receipts as _rcp
    env = _rcp.scrub({k: v for k, v in os.environ.items() if k not in SCRUB_ENV and not k.startswith("DRILL_")})
    env.update({
        # the shim dir FIRST, then ONLY the system dirs (Git Bash converts a Windows-form PATH itself; Python drivers
        # use it via which()) -- a tool omitted from the shim dir is really absent (opus r7 B-2)
        "PATH": os.pathsep.join([str(ws.bin_without(absent_tools)), *system_path()]),
        "DRILL_LOG": str(log), "DRILL_REAL_GIT": _real("git"), "DRILL_REAL_BASH": _real("bash"),
        "DRILL_REAL_PY": sys.executable,
        "DRILL_STUB_SCRIPTS": " ".join(STUB_SCRIPTS), "DRILL_STUB_TOOLS": " ".join(STUB_TOOLS),
        # (opus r8 B-2: MIRROR is NOT injected -- release.sh runs its DEFAULT `$ROOT/../pythscribe-public`, which is
        # where the worker's mirror clone lives; injecting it hid that the library depended on the caller's variable)
        "DRILL_CARGO_TESTS": str(ws.cargo_tests), "PIP_GATE_VENV": str(ws.venv),
        "DRILL_PYTEST_PASSED": str(_pytest_floor(ws.tree)),
        "DRILL_TWO_HOST_FILE": str(_two_host_markers(ws.tree, ws.dir)),
        "DRILL_PY_DRIVER": gr.EP[spec.ep],
        # the registered PYTHON drivers: the shim passes them through to the real interpreter (opus r8 B-4: under
        # release.sh the nested pretag_gate.py really runs, its subprocesses interposed, so its rows leave receipts)
        "DRILL_PY_DRIVERS": " ".join(gr.EP[d] for d, sp in DRIVERS.items() if sp.python),
        # a probe's argv may embed THIS worker's dir, a mktemp path or the tree's HEAD sha: keyed run-independently
        "DRILL_NORM_SED": str(ws.norm_sed_file), "DRILL_NORM_JSON": json.dumps(ws.norm_py),
        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTHONPATH": str(ws.pydir),
        "HOME": str(ws.bin.parent / "home"), "USERPROFILE": str(ws.bin.parent / "home"),
    })
    if pair is not None:
        env.update({"DRILL_NEEDLE_KIND": pair.kind, "DRILL_NEEDLE": pair.needle, "DRILL_NTH": str(nth), "DRILL_FAULT": fault,
                    "DRILL_MARKER": f"{pair.gate} @ {pair.driver}" + (f" [{site}]" if site else "") + f" #{nth} ({fault})"})
    elif probe is not None:
        env.update({"DRILL_NEEDLE_KIND": "exact", "DRILL_NEEDLE": probe, "DRILL_NTH": str(nth), "DRILL_FAULT": "probe",
                    "DRILL_MARKER": f"probe-flip `{probe}` @ {spec.ep} #{nth}"})
    if site:
        env["DRILL_SITE"] = site
    env.update(spec.env)
    env.update(extra_env or {})
    version = ws.version()
    sha = _git(ws.tree, "rev-parse", "HEAD").stdout.strip()
    argv = []
    for a in spec.argv:
        if a == "@bash":
            argv.append(_real("bash"))
        elif a == "@python":
            argv.append(sys.executable)
        else:
            argv.append(a.replace("{version}", version))
    t0 = time.time()
    try:
        # stdin as BYTES: text mode would turn the hook's `\n` into `\r\n` on Windows, so pre-push's `remote_sha` would
        # carry a CR (its ZERO-sha `continue` never fires) and the CR would split the shim's log line (site lost)
        r = subprocess.run(argv, cwd=str(ws.tree / spec.cwd) if spec.cwd else str(ws.tree), env=env,
                           input=spec.stdin.replace("{sha}", sha).encode("utf-8"), capture_output=True, timeout=spec.timeout)
        rc = r.returncode
        out = (r.stdout or b"").decode("utf-8", "replace") + (r.stderr or b"").decode("utf-8", "replace")
    except subprocess.TimeoutExpired as e:
        rc, out = 124, f"TIMEOUT after {spec.timeout}s\n" + (e.stdout or b"").decode("utf-8", "replace")[-2000:] if isinstance(e.stdout, bytes) else f"TIMEOUT after {spec.timeout}s"
    calls, faults, matches = [], 0, 0
    for ln in log.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = ln.split("\t")
        if parts[0] == "CALL" and len(parts) >= 3:
            calls.append((parts[2], (parts[3] if len(parts) > 3 else "").split(),
                          _norm_site(parts[4] if len(parts) > 4 else "", ws)))
        elif parts[0] == "FAULT":
            faults += 1
        elif parts[0] == "MATCH":
            matches += 1
    log.unlink(missing_ok=True)
    if absent:
        ws.reset()
    return Run(rc, out, calls, faults, matches, time.time() - t0)


def _observed(run: Run, p: Pair) -> Counter:
    """{site: occurrences} of pair p's needle in a run's call log (a call made INSIDE a nested Python driver --
    `nested:` site -- belongs to that driver's own drill, opus r8 B-4)."""
    return Counter(site for joined, files, site in run.calls
                   if not site.startswith("nested:") and _needle_matches(p.kind, p.needle, joined, files))


_DRIVER_ABORT = re.compile(r"^(ABORT|TIMEOUT|FATAL)\b")
_DRIVER_RED = re.compile(r"\bRED\b|\bFAIL(ED)?\b")


def driver_failure(out: str) -> str:
    """Why an unfaulted driver failed, from its OWN output: its termination line (release.sh's `die` prints
    `ABORT: ...`) and the FIRST RED/FAIL line that is not a section header (plus the line after it, which names the
    failing row of an accumulate-then-fail driver such as pretag_gate.py); else its last non-empty line; else
    `(no output)`. The receipt runner's trailer (`GATE-RECEIPTS: ... exited 1`) is a consequence, never the cause."""
    lines = [ln.strip() for ln in out.splitlines() if ln.strip() and not ln.strip().startswith("GATE-RECEIPTS:")]
    if not lines:
        return "(no output)"
    end = next((ln for ln in reversed(lines) if _DRIVER_ABORT.match(ln)), None)
    first = next((" | ".join(lines[i:i + 2]) for i, ln in enumerate(lines)
                  if _DRIVER_RED.search(ln) and not ln.startswith(("---", "==="))), None)
    parts = [p for p in (end, f"first RED line: {first}" if first else None) if p]
    return ("; ".join(parts) if parts else lines[-1])[:400]


def green_verdict(spec: DriverSpec, run: Run, pairs: list[Pair]) -> tuple[list[str], dict[str, Counter]]:
    """Problems with the unfaulted run, and the observed {site: count} per pair (opus r6 S-1: per SITE, not per needle)."""
    probs = []
    if run.rc != 0:
        # #570: the summary prints only a problem's FIRST line, so the driver's own failure reason goes ON it -- a bare
        # "exited 1:" read as "empty driver output" while the cause (a by-design RED pretag row) sat 170 lines up
        probs.append(f"[{spec.ep}] GREEN dual FAILED: the unfaulted driver exited {run.rc} -- the driver's own failure: "
                     f"{driver_failure(run.out)}:\n{run.out[-2000:]}")
    for g in spec.green:
        if g in run.out:
            break
    else:
        if spec.green:
            probs.append(f"[{spec.ep}] GREEN dual FAILED: the driver did not print its terminal verdict {spec.green!r}:\n{run.out[-1200:]}")
    # opus r7 B-2: a GREEN run is a RECEIPT-VERIFIED run -- the runner's PASS line must be printed AND the verify
    # step must have been invoked (observed in the shim log: the one python invocation passed through)
    if RECEIPT_PASS not in run.out:
        probs.append(f"[{spec.ep}] GREEN dual FAILED: no `{RECEIPT_PASS}` line -- the run was not receipt-verified:\n{run.out[-1200:]}")
    # (a Python driver's runner verifies IN-PROCESS -- enter_python -- so there is no subprocess to observe there)
    if not spec.python and not any(VERIFY_NEEDLE in joined for joined, _f, _s in run.calls):
        probs.append(f"[{spec.ep}] GREEN dual FAILED: the receipt verifier (`{VERIFY_NEEDLE}`) was never invoked")
    seen: dict[str, Counter] = {}
    for p in pairs:
        obs = _observed(run, p)
        seen[p.key] = obs
        if p.when_sites and not p.sites and not p.cond_sites:
            continue                                               # its sites are not in this run; `inject` faults each one in its own
        if sum(obs.values()) == 0:
            probs.append(f"[{p.key}] NEVER INVOKED in a green run of {spec.ep} (needle {p.kind}:{p.needle!r}) -- the driver "
                         f"claims this gate but never reaches it (dead / uncalled / skipped path)")
            continue
        for s in p.dead:
            probs.append(f"[{p.key}] site {s} is DEAD (an empty-literal `for` body runs zero times) while sibling site(s) "
                         f"{sorted(obs)} keep the needle observed -- a dead gate site hides behind a same-needle sibling")
        for s in p.sites:
            if s not in obs and s not in p.dead:
                probs.append(f"[{p.key}] site {s} NEVER INVOKED in a green run of {spec.ep} although sibling site(s) "
                             f"{sorted(obs)} ran -- each unconditional invocation site must execute (a same-needle "
                             f"sibling cannot stand in for a dead / conditional / never-reached site)")
    return probs, seen


def receipt_verdict(run: Run, gate_id: str | None = None) -> str | None:
    """The receipt verifier's own RED verdict line in a run's output (opus r7 B-2), if any -- the one naming
    `gate_id` when given (the verifier lists every missing site, sorted by gate)."""
    reds = [ln.strip() for ln in run.out.splitlines()
            if ln.startswith(("RED  MISSING receipt", "RED  COUNT MISMATCH", "RED  EXTRA receipt", "RED  SKIP receipt",
                              "RED  STALE receipt"))]
    if gate_id:
        reds = [ln for ln in reds if f" {gate_id} " in ln or f" {gate_id}:" in ln or f" {gate_id} at" in ln]
    return reds[0] if reds else None


def fault_verdict(spec: DriverSpec, pair: Pair, nth: int, fault: str, run: Run, all_pairs: list[Pair],
                  site: str | None = None) -> str | None:
    tag = f"[{pair.key}" + (f" [{site}]" if site else "") + f" #{nth} {fault}]"
    if run.faults == 0:
        return f"{tag} the fault NEVER FIRED (occurrence {nth} not reached; {run.matches} match(es) logged) -- rc={run.rc}:\n{run.out[-800:]}"
    if run.rc == 0:
        return f"{tag} GREEN DESPITE THE INJECTED FAILURE: {spec.ep} exited 0 after `{pair.needle}` failed -- the gate's exit status is swallowed:\n{run.out[-1200:]}"
    # opus r7 B-2: the driver TEXT exited 0 and only the receipt runner turned the run RED -- the status was swallowed
    # (the runner is the backstop, not an excuse for a driver line that ignores its gate)
    # (except for the verifier's OWN pair: faulting `gate_receipts.py verify` is the runner going RED, by design)
    if RECEIPT_RED in run.out and "exited 0 but" in run.out and VERIFY_NEEDLE not in pair.needle:
        return (f"{tag} GREEN DESPITE THE INJECTED FAILURE: the {spec.ep} text exited 0 after `{pair.needle}` failed (only "
                f"the receipt runner made the run RED) -- the gate's exit status is swallowed:\n{run.out[-1200:]}")
    if not spec.stop_at_fault:
        # accumulate-then-fail: the driver must print ITS OWN failure line, and the fault marker must travel through its
        # report AFTER that line (opus r6 N-2: `pair.gate in out` was satisfiable by the marker's own text)
        for red in spec.red:
            i = run.out.find(red)
            if i >= 0 and MARKER in run.out[i:]:
                return None
        return (f"{tag} RED (rc={run.rc}) but NOT ATTRIBUTABLE to {pair.gate}: the driver's own failure line {spec.red!r} "
                f"is missing, or its report after it does not carry the fault marker:\n{run.out[-1200:]}")
    # fail-fast: the driver must STOP at G -- no OTHER registered gate may run after the nth (faulted) invocation.
    # (The marker may be swallowed by a `>/dev/null` around the gate -- pre-push's `if ! cargo fmt ... >/dev/null`
    # -- so the LOG is the attribution authority; the marker is corroboration when present.)
    after, matched = [], 0
    for joined, files, s in run.calls:
        if matched < nth:
            if _needle_matches(pair.kind, pair.needle, joined, files) and (site is None or s == site):
                matched += 1
            continue
        for q in all_pairs:
            if q.driver == pair.driver and q.gate != pair.gate and _needle_matches(q.kind, q.needle, joined, files):
                after.append((q.gate, joined))
                break
    if after:
        return (f"{tag} {spec.ep} CONTINUED past the failed gate and ran {after[0][0]} (`{after[0][1][:100]}`) before "
                f"exiting -- the failure is not what stopped it")
    return None


def flip_verdict(spec: DriverSpec, what: str, run: Run, green_seen: dict[str, Counter], dpairs: list[Pair],
                 expect_fault: bool = True) -> str | None:
    """opus r6 B-1: after ONE probe failed (or one planted artifact was absent), D must FAIL, or still run every gate
    site it ran GREEN (with its verdict) -- never exit 0 having skipped a gate."""
    tag = f"[{spec.ep} <- {what}]"
    if expect_fault and run.faults == 0:
        return f"{tag} the probe flip NEVER FIRED (that argv did not recur; {run.matches} match(es)) -- rc={run.rc}"
    # opus r7 B-2: a run the receipt runner refused ("<driver> exited 0 but ...") is one whose driver TEXT exited 0 --
    # the probe DID select a skip; the runner is the backstop, the skip is still the driver's defect to report
    refused = RECEIPT_RED in run.out and "exited 0 but" in run.out
    if run.rc != 0 and not refused:
        return None
    lost = []
    for p in dpairs:
        obs = _observed(run, p)
        for s, n in sorted(green_seen.get(p.key, Counter()).items()):
            if obs.get(s, 0) < n:
                lost.append(f"{p.gate} [{s}] {obs.get(s, 0)}/{n}")
    if lost:
        return (f"{tag} {what} made the {spec.ep} text exit 0 having SKIPPED gate site(s) {lost[:6]} -- a probe-conditioned "
                f"skip: on a host where that probe fails the driver takes this branch"
                + (f" (the receipt runner refused it: {receipt_verdict(run)})" if refused else
                   " and reports GREEN with the gate(s) unrun"))
    if refused:
        return f"{tag} {what} made the {spec.ep} text exit 0 and the receipt runner refused it: {receipt_verdict(run)}"
    if spec.green and not any(g in run.out for g in spec.green):
        return f"{tag} {what} made {spec.ep} exit 0 WITHOUT its terminal verdict {spec.green!r} (an early success exit)"
    return None


# ------------------------------------------------------------------------------------------ controls
ESCAPE_FORMS = {
    "never-called function wrapper": lambda g: f"gate_wrap() {{ {g} || die x; }}",
    "|| :": lambda g: f"{g} || :",
    "|| echo WARN": lambda g: f'{g} || echo "WARN: gate red, tracked in #999"',
    "if G; then :; fi": lambda g: f"if {g}; then :; fi",
    "! G || die": lambda g: f"! {g} || die x",
    "G & (backgrounded)": lambda g: f"{g} &",
    "set +e region": lambda g: f"set +e\n{g}\nset -e",
    "( G ) || echo skipped": lambda g: f"( {g} ) || echo skipped",
}
# opus r6 B-1: the PROBE forms -- a stubbed probe (or a planted artifact) decides whether the gate runs; the drill's
# all-success world never takes the skip branch, the probe-flip / artifact-absent arm must. Each maps the ORIGINAL gate
# line to its replacement (the reviewer's two repros, verbatim in shape).
PROBE_FORMS = {
    "probe || { echo SKIPPED; exit 0; } before G": lambda line: (
        '$ORACLE -c "import yaml" 2>/dev/null || { echo "SKIPPED: the oracle lacks PyYAML on this host (CI arbitrates)"; exit 0; }\n' + line),
    "if probe; then G; else echo skipped; fi": lambda line: (
        'if $ORACLE -c "import wasmtime" 2>/dev/null; then\n  ' + line + '\nelse\n  echo "gate skipped on this host"\nfi'),
}
ARTIFACT_FORM = ("planted-artifact probe: [ -f target/release/pyths ] || exit 0",
                 'cd "$ROOT"', '[ -f target/release/pyths ] || { echo "no compiler build here -- CI arbitrates"; exit 0; }',
                 "target/release/pyths")
CONTROL_GATE = "scripts/gate_registry.py check --tree dev"       # a release.sh-only gate (no other backstop)


def _control_line(root: Path) -> tuple[str, str]:
    text = (root / gr.EP["release.sh"]).read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if CONTROL_GATE in ln and not ln.lstrip().startswith("#")]
    if len(lines) != 1:
        raise Prereq(f"expected ONE release.sh line running `{CONTROL_GATE}`, found {len(lines)}")
    line = lines[0]
    gate = line.split("||", 1)[0].strip()
    return line, gate


def _probe_key(joined: str, ws: Workspace) -> str:
    """A probe's argv keyed RUN-INDEPENDENTLY (`py -m venv <ws>/venv` must recur on another worker; pretag's
    `--outdir <mktemp>` and pre-push's `git diff <HEAD sha>` must recur on the next run): the SAME rules the shim
    (sed) and sitecustomize (re) apply before an `exact` comparison -- see Workspace.norm_rules."""
    for pat, rep in ws.norm_py:
        joined = re.sub(pat, rep, joined)
    return joined


def _probes(run: Run, dpairs: list[Pair], ws: Workspace) -> Counter:
    """Every logged invocation that is NOT a gate call of this driver: {probe key: occurrences}, in log order."""
    c: Counter = Counter()
    for joined, files, site in run.calls:
        if site.startswith("nested:"):
            continue                               # a nested Python driver's own probes are flipped in ITS drill
        if not any(_needle_matches(p.kind, p.needle, joined, files) for p in dpairs):
            c[_probe_key(joined, ws)] += 1
    return c


# opus r7 B-2: the HOST forms -- a bash BUILTIN probe (`command -v <tool>`) the shim never sees decides whether the
# gate runs; the r6 probe flips could not reach it (a builtin is never logged). Each form is run in the world where
# that tool is ABSENT (removed from the restricted PATH) and must be RED as a MISSING receipt. The two release.sh forms
# are the reviewer's two shapes planted around the control gate; the lean_gate.sh / pip_suite_gate.sh entries are the
# reviewer's exact sites (lean_gate.sh:33 `exit 2` -> `exec true`; the pytest line under `if command -v twine`).
HOST_FORMS = {
    # (the release.sh shapes probe `pipx` / `twine`: stubbed tools NO earlier gate line of the real release.sh requires
    # -- `lake` is required by lean_gate.sh, so a lake-less release.sh dies loudly at Phase 3 before the planted line;
    # the reviewer's exact lake site is the lean_gate.sh entry below)
    "release.sh": (
        ("command -v pipx || { ...; exec true; } before G (host without pipx)", "pipx",
         lambda text, line: text.replace(line, 'command -v pipx >/dev/null 2>&1 || { echo "pipx not found -- wheel gates '
                                                 'SKIPPED on this host (CI arbitrates)" >&2; exec true; }\n' + line, 1)),
        ("if command -v twine; then G; fi (host without twine)", "twine",
         lambda text, line: text.replace(line, 'if command -v twine >/dev/null 2>&1; then\n  ' + line +
                                         '\nelse\n  echo "gate skipped on this host (no twine)"\nfi', 1)),
    ),
    "lean_gate.sh": (
        ("lean_gate.sh:33 `exit 2` -> `exec true` (host without lake)", "lake",
         lambda text, line: _swap_on_line(text, "command -v lake", "exit 2; }", "exec true; }")),
    ),
    "pip_suite_gate.sh": (
        ("pytest line under `if command -v twine` (host without twine)", "twine",
         lambda text, line: _wrap_pytest_line(text)),
    ),
}
# opus r8 B-4 / S-1 (PLAN Addendum 9 class 2): the CLOSURE forms -- a skip INSIDE the transitive closure of a driver's
# run, which the r7 expected set did not require. Each is (name, file to mutate, mutation, the gate whose MISSING
# receipt must be the verdict); planted in the given driver's tree, run under the receipt runner, must be RED as
# `MISSING receipt` naming that gate. A form is applicable only when its nested driver is among the drilled DRIVERS.
CLOSURE_FORMS = {
    "release.sh": (
        # the reviewer's mutant: a host-conditioned DEFERRED in pretag's wheel gate; release.sh exports PYTHSCRIBE_PYTHS
        ("pretag wheel-clean -> DEFERRED when PYTHSCRIBE_PYTHS is set (release.sh exports it)", "scripts/pretag_gate.py",
         lambda text: _swap_once(text, "    if skip_wheel_build:\n",
                                 '    if os.environ.get("PYTHSCRIBE_PYTHS"):\n        return DEFERRED  # src build; CI checks the wheel\n'
                                 "    if skip_wheel_build:\n"),
         "verify-wheel-clean", "pretag_gate.py"),
    ),
    "lean_gate.sh": (
        # the reviewer's S-1 mutant: the paired selftest behind a builtin probe
        ("lean_gate.sh selftest behind `[ -z \"${CI:-}\" ] ||`", "scripts/lean_gate.sh",
         lambda text: _swap_once(text, "\ngate_control whole-tree-axiom-pin ", '\n[ -z "${CI:-}" ] || gate_control whole-tree-axiom-pin '),
         "whole-tree-axiom-pin", None),
    ),
}
# (the receipt no longer bound to the gate's success: written whatever the exit status -- the same effect as writing
# it BEFORE the check; the mutant anchors on `_gate_run`'s single success-point write)
LIB_FORM = ("receipt written BEFORE the check (gate_lib.sh mutant)",
            '  if [ "$rc" -eq 0 ]; then _gate_write "$n" "$kind" "$id" "$site" "$rc" "" "$inst"; fi\n',
            '  _gate_write "$n" "$kind" "$id" "$site" 0 "" "$inst"\n')


def _swap_once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise Prereq(f"expected ONE occurrence of {old[:60]!r}, found {text.count(old)}")
    return text.replace(old, new, 1)


def _swap_on_line(text: str, anchor: str, old: str, new: str) -> str:
    lines = text.splitlines(keepends=True)
    hits = [i for i, ln in enumerate(lines) if anchor in ln and old in ln and not ln.lstrip().startswith("#")]
    if len(hits) != 1:
        raise Prereq(f"expected ONE line with {anchor!r} and {old!r}, found {len(hits)}")
    lines[hits[0]] = lines[hits[0]].replace(old, new, 1)
    return "".join(lines)


def _wrap_pytest_line(text: str) -> str:
    """The reviewer's M2 form: the pytest gate line + its `PYTEST_RC=${PIPESTATUS[0]}` under `if command -v twine`."""
    lines = text.splitlines(keepends=True)
    hits = [i for i, ln in enumerate(lines) if ln.lstrip().startswith("gate pip-suite-pytest ")]
    if len(hits) != 1:
        raise Prereq("expected ONE `gate pip-suite-pytest` line in pip_suite_gate.sh")
    # the whole `\`-continued LOGICAL command (r8: its env prefix and the guard's `--` continuation span lines)
    i = e = hits[0]
    while i > 0 and lines[i - 1].rstrip("\r\n").endswith("\\"):
        i -= 1
    while e + 1 < len(lines) and lines[e].rstrip("\r\n").endswith("\\"):
        e += 1
    if e + 1 >= len(lines) or "PYTEST_RC=${PIPESTATUS[0]}" not in lines[e + 1]:
        raise Prereq("expected the `gate pip-suite-pytest` command followed by `PYTEST_RC=${PIPESTATUS[0]}` in pip_suite_gate.sh")
    block = ("PYTEST_RC=0\nif command -v twine >/dev/null 2>&1; then\n" + "".join(lines[i:e + 2])
             + 'else\n  echo "pip-gate: pytest suite skipped on this host (no twine)"\nfi\n')
    return "".join(lines[:i]) + block + "".join(lines[e + 2:])


def run_controls(ws: Workspace, pairs: list[Pair], out=print, drivers: dict | None = None,
                 gates: list[dict] | None = None) -> list[str]:
    """Plant each escape form around the control gate line in the throwaway release.sh: the drill MUST go RED naming it.
    Every verdict on a mutant uses pairs derived from the MUTANT tree (its static sites), so a detection can only come
    from the arm the form is meant to exercise -- never from the line shift the mutation itself causes. Since opus r7
    B-2 the drivers run under the receipt runner, so a probe-conditioned skip can no longer exit 0: its detection is
    the receipt verifier's `MISSING receipt` line naming the gate (`receipt_verdict`), with `flip_verdict` kept as the
    drill-side arm for a run that somehow exits 0."""
    drivers = DRIVERS if drivers is None else drivers
    spec = drivers["release.sh"]
    text = (ws.root / gr.EP["release.sh"]).read_text(encoding="utf-8")
    line, gate = _control_line(ws.root)
    dpairs = [p for p in pairs if p.driver == "release.sh"]
    failures = []

    def plant(mutant: str, rel: str = gr.EP["release.sh"]) -> tuple[list[Pair], Pair | None]:
        ws.reset()
        ws.mutate_driver(rel, mutant)       # the mutant is NOT the real driver: fidelity is skipped
        mp = [p for p in derive_pairs(ws.tree, gates, drivers) if p.driver == "release.sh"]
        return mp, next((p for p in mp if p.needle in line and p.kind == "cmd"), None)

    for name, form in ESCAPE_FORMS.items():
        mutant = text.replace(line, form(gate), 1)
        mpairs, pair = plant(mutant)
        if pair is None:
            out(f"[control {name!r}] OK the drill is RED: the mutant tree no longer derives the control pair (the gate line is gone)")
            continue
        green = run_driver(ws, spec, check_fidelity=False)
        gprobs, seen = green_verdict(spec, green, [pair])
        if green.rc != 0 or not any(g in green.out for g in spec.green):
            # the GREEN dual caught it: the planted form breaks the driver even unfaulted (`! G || die` inverts the
            # gate) -- a RED of the drill naming the driver's end state, which is a detection, not a malformed control
            out(f"[control {name!r}] OK the drill is RED: GREEN dual failed (rc={green.rc}) for the mutant driver")
            continue
        if gprobs:                                          # the wiring arm caught it (the gate / a site never ran)
            out(f"[control {name!r}] OK the drill is RED: {gprobs[0].splitlines()[0][:150]}")
            continue
        plant(mutant)
        red = run_driver(ws, spec, pair, 1, "exit", check_fidelity=False)
        v = fault_verdict(spec, pair, 1, "exit", red, mpairs)
        if v is None:
            failures.append(f"[control {name!r}] the drill did NOT detect the escape form (the faulted mutant driver "
                            f"still went RED attributably) -- the drill is not bound to the property")
            out(f"FAIL {failures[-1]}")
        else:
            out(f"[control {name!r}] OK the drill is RED: {v.splitlines()[0][:150]}")

    def skip_detected(run: Run, gate_id: str, drill_side: str | None) -> str | None:
        """A probe-conditioned skip is detected by the receipt verifier (RED naming the gate) or by the drill-side
        arm (a run that exited 0 having skipped the gate site)."""
        rv = receipt_verdict(run, gate_id)
        if rv is not None:
            return "receipts: " + rv
        return drill_side

    # the PROBE forms (opus r6 B-1): the mutant is GREEN in the all-success world; the flip of the NEW probe must be RED
    ws.reset()
    base_green = run_driver(ws, spec, check_fidelity=False)
    base_probes = _probes(base_green, dpairs, ws)
    for name, form in PROBE_FORMS.items():
        mutant = text.replace(line, form(line), 1)
        mpairs, pair = plant(mutant)
        green = run_driver(ws, spec, check_fidelity=False)
        gprobs, seen = green_verdict(spec, green, mpairs)
        if gprobs or green.rc != 0:
            failures.append(f"[control {name!r}] the mutant driver is not GREEN-and-complete in the all-success world "
                            f"({(gprobs or ['rc ' + str(green.rc)])[0].splitlines()[0][:120]}) -- the probe-flip arm was never reached")
            out(f"FAIL {failures[-1]}")
            continue
        new = [j for j in _probes(green, mpairs, ws) if j not in base_probes]
        if not new:
            failures.append(f"[control {name!r}] the planted probe was never logged -- the control is malformed")
            out(f"FAIL {failures[-1]}")
            continue
        verdicts = []
        for j in new:
            plant(mutant)
            flipped = run_driver(ws, spec, check_fidelity=False, probe=j, nth=1)
            verdicts.append(skip_detected(flipped, pair.gate if pair else "", flip_verdict(spec, f"probe-flip `{j[:60]}`", flipped, seen, mpairs)))
        v = next((x for x in verdicts if x), None)
        if v is None:
            failures.append(f"[control {name!r}] the drill did NOT detect the probe form (flipping {new[:2]} left the "
                            f"mutant driver GREEN-and-complete or failed it loudly) -- neither the receipt verifier nor "
                            f"the probe-flip arm is bound to the property")
            out(f"FAIL {failures[-1]}")
        else:
            out(f"[control {name!r}] OK the drill is RED: {v.splitlines()[0][:150]}")
    name, anchor, probe, artifact = ARTIFACT_FORM
    # a TOP-LEVEL line (r8: main's `--recover` undo, which runs before the runner, has its own indented `cd`)
    anchors = [ln for ln in text.splitlines() if anchor in ln and not ln[:1].isspace() and not ln.lstrip().startswith("#")]
    if len(anchors) != 1:
        failures.append(f"[control {name!r}] expected ONE release.sh line containing {anchor!r}, found {len(anchors)}")
        out(f"FAIL {failures[-1]}")
    else:
        # insert after the TOP-LEVEL anchor LINE (a plain substring replace would hit an indented occurrence first)
        mutant = text.replace("\n" + anchors[0] + "\n", "\n" + anchors[0] + "\n" + probe + "\n", 1)
        mpairs, pair = plant(mutant)
        green = run_driver(ws, spec, check_fidelity=False)
        gprobs, seen = green_verdict(spec, green, mpairs)
        if gprobs or green.rc != 0:
            failures.append(f"[control {name!r}] the mutant driver is not GREEN-and-complete in the all-success world "
                            f"({(gprobs or ['rc ' + str(green.rc)])[0].splitlines()[0][:120]}) -- the artifact-absent arm was never reached")
            out(f"FAIL {failures[-1]}")
        else:
            plant(mutant)
            absent = run_driver(ws, spec, check_fidelity=False, absent=(artifact,))
            v = skip_detected(absent, pair.gate if pair else "", flip_verdict(spec, f"artifact-absent `{artifact}`", absent, seen, mpairs, expect_fault=False))
            if v is None:
                failures.append(f"[control {name!r}] the drill did NOT detect the planted-artifact probe form -- the "
                                f"artifact-absent arm is not bound to the property")
                out(f"FAIL {failures[-1]}")
            else:
                out(f"[control {name!r}] OK the drill is RED: {v.splitlines()[0][:150]}")
    # the HOST forms (opus r7 B-2): a builtin probe of a STUBBED tool; the mutant must be GREEN-and-complete with the tool
    # present, and RED as a MISSING receipt with the tool ABSENT from PATH
    for d, forms in HOST_FORMS.items():
        if d not in drivers:
            continue
        dspec = drivers[d]
        dtext = (ws.root / gr.EP[d]).read_text(encoding="utf-8")
        for name, tool, form in forms:
            label = f"{name} @ {d}"
            try:
                mutant = form(dtext, line) if d == "release.sh" else form(dtext, None)
            except Prereq as e:
                failures.append(f"[control {label!r}] cannot be planted: {e}")
                out(f"FAIL {failures[-1]}")
                continue
            if mutant == dtext:
                failures.append(f"[control {label!r}] the mutation changed nothing -- the control is malformed")
                out(f"FAIL {failures[-1]}")
                continue
            plant(mutant, gr.EP[d])
            mp = [p for p in derive_pairs(ws.tree, gates, drivers) if p.driver == d]
            green = run_driver(ws, dspec, check_fidelity=False)
            gprobs, _seen = green_verdict(dspec, green, mp)
            if gprobs or green.rc != 0:
                failures.append(f"[control {label!r}] the mutant driver is not GREEN-and-complete with the tool present "
                                f"({(gprobs or ['rc ' + str(green.rc)])[0].splitlines()[0][:120]}) -- the tool-absent arm was never reached")
                out(f"FAIL {failures[-1]}")
                continue
            plant(mutant, gr.EP[d])
            gone = run_driver(ws, dspec, check_fidelity=False, absent_tools=(tool,))
            rv = receipt_verdict(gone)
            # sweep18b: a skipped pytest line in pip_suite_gate.sh is caught one layer EARLIER since the pinned
            # two-host coverage (e10m5b, main): no executed-case markers -> the driver's own named RED, before its
            # receipt verifier runs. Accepted only as that named line (the tool-present twin above was GREEN).
            if gone.rc != 0 and rv is None and d == "pip_suite_gate.sh" and "TWO-HOST COVERAGE RED" in gone.out:
                rv = "MISSING receipt (caught first by the driver's pinned two-host coverage: " + \
                     next(ln for ln in gone.out.splitlines() if "TWO-HOST COVERAGE RED" in ln)[:120] + ")"
            if gone.rc == 0 or rv is None or "MISSING receipt" not in rv:
                failures.append(f"[control {label!r}] with `{tool}` ABSENT the driver exited {gone.rc} and the receipt "
                                f"verifier did not report a MISSING receipt -- the builtin-probe skip is not caught:\n{gone.out[-800:]}")
                out(f"FAIL {failures[-1]}")
            else:
                out(f"[control {label!r}] OK the drill is RED (tool absent): {rv[:150]}")
    # the CLOSURE forms (opus r8 B-4 / S-1): a skip inside the transitive closure -- a nested Python driver's row
    # deferred under the parent's environment, a paired selftest behind a builtin probe -- must be RED as a MISSING
    # receipt of the PARENT's run (the r7 expected set required neither)
    for d, forms in CLOSURE_FORMS.items():
        if d not in drivers:
            continue
        dspec = drivers[d]
        for name, rel, form, gate_id, needs in forms:
            label = f"{name} @ {d}"
            if needs is not None and (needs not in drivers or not (ws.root / gr.EP[needs]).is_file()):
                out(f"[control {label!r}] n/a: the nested driver {needs} is not among the drilled drivers")
                continue
            if not (ws.root / rel).is_file():
                failures.append(f"[control {label!r}] cannot be planted: {rel} is absent")
                out(f"FAIL {failures[-1]}")
                continue
            try:
                mutant = form((ws.root / rel).read_text(encoding="utf-8"))
            except Prereq as e:
                failures.append(f"[control {label!r}] cannot be planted: {e}")
                out(f"FAIL {failures[-1]}")
                continue
            plant(mutant, rel)
            red = run_driver(ws, dspec, check_fidelity=False)
            rv = receipt_verdict(red, gate_id)
            if red.rc == 0 or rv is None or "MISSING receipt" not in rv:
                failures.append(f"[control {label!r}] the driver exited {red.rc} and the receipt verifier did not report a "
                                f"MISSING receipt for {gate_id} -- the expected set does not cover the closure:\n{red.out[-800:]}")
                out(f"FAIL {failures[-1]}")
            else:
                out(f"[control {label!r}] OK the drill is RED: {rv[:150]}")
    # the LIB form: the receipt library mutated to write the receipt BEFORE running the check. The verifier is then
    # fooled (it prints PASS) -- the fault drill must STILL be RED through its GREEN-DESPITE arm, which is what binds the
    # receipt to the gate's success (the reviewer's "receipt written before the check" mutant)
    name, old, new = LIB_FORM
    lib = (ws.root / LIB_FILES[0]).read_text(encoding="utf-8")
    if old not in lib:
        failures.append(f"[control {name!r}] the receipt library no longer has the expected `gate` body -- re-aim the control")
        out(f"FAIL {failures[-1]}")
    else:
        swallowed = text.replace(line, ESCAPE_FORMS["|| :"](gate), 1)
        mpairs, pair = plant(swallowed)
        (ws.tree / LIB_FILES[0]).write_text(lib.replace(old, new, 1), encoding="utf-8", newline="\n")
        _git(ws.tree, "add", "-A")
        _git(ws.tree, "commit", "-q", "-m", "drill lib mutant")
        if pair is None:
            failures.append(f"[control {name!r}] the mutant tree no longer derives the control pair")
            out(f"FAIL {failures[-1]}")
        else:
            red = run_driver(ws, spec, pair, 1, "exit", check_fidelity=False)
            v = fault_verdict(spec, pair, 1, "exit", red, mpairs)
            if RECEIPT_PASS not in red.out:
                failures.append(f"[control {name!r}] the mutant library did not fool the verifier (no `{RECEIPT_PASS}`) -- "
                                f"the control is malformed:\n{red.out[-600:]}")
                out(f"FAIL {failures[-1]}")
            elif v is None:
                failures.append(f"[control {name!r}] the drill did NOT detect a receipt written before the check: the "
                                f"verifier passed and the faulted driver was not RED attributably")
                out(f"FAIL {failures[-1]}")
            else:
                out(f"[control {name!r}] OK the drill is RED although the receipts verified: {v.splitlines()[0][:130]}")
    ws.reset()
    return failures


# ------------------------------------------------------------------------------------------ main
def inject(root: Path = REPO, workers: int = 4, only_driver: list[str] | None = None, only_gate: list[str] | None = None,
           controls: bool = False, out=print, keep: bool = False, gates: list[dict] | None = None,
           drivers: dict | None = None, driver_skips: dict | None = None, flips: bool = True) -> list[str]:
    drivers = DRIVERS if drivers is None else drivers
    gates_ = gr.GATES if gates is None else gates
    # ALL drivers (incl. the frozen workflows), so the coverage rule sees every spawning sub-driver `check` sees;
    # derive_pairs keeps only the terminals a LOCAL driver reaches by invocation
    res = gr.resolve_invocations(root)
    failures: list[str] = []
    # opus r6 S-2: driver coverage is fail-closed BEFORE anything runs (an unlisted driver is RED, never silent)
    for p in gr.driver_coverage_problems(res, gates_, {d: gr.EP[d] for d in drivers}, driver_skips, gr.tree_kind(root)):
        failures.append(p)
        out("FAIL " + p[:240])
    # #498/#482 r13: the pairs are the DECLARED manifest's (gate, driver) sites; a manifest that disagrees with the
    # drivers' gate command words is RED before anything runs (the drill never faults a set it cannot trust)
    for p in gr.manifest_problems(root, None, gates_):
        failures.append(p)
        out("FAIL " + p[:240])
    pairs = derive_pairs(root, gates, drivers)
    for p in needle_problems(pairs):
        failures.append(p)
        out("FAIL " + p[:240])
    if only_driver:
        pairs = [p for p in pairs if p.driver in only_driver]
    if only_gate:
        pairs = [p for p in pairs if p.gate in only_gate]
    if not pairs:
        return failures + ["no (gate, driver) pairs derived -- the manifest declares no gate site for a local driver in this tree (vacuous)"]
    base = Path(tempfile.mkdtemp(prefix="gate-fi-"))
    try:
        make_shims(base)
        n = _expected_cargo_tests(root)
        order = sorted({p.driver for p in pairs}, key=lambda d: list(drivers).index(d))
        wss = [Workspace(root, base, i, n) for i in range(max(1, min(workers, 4)))]
        for w in wss:
            w.build()
        out(f"[gate-fi] {len(pairs)} (gate, driver) pairs over {len(order)} drivers; {len(wss)} worker tree(s) under {base}")
        # 1. GREEN duals (one per driver) -> the observed sites / occurrence counts, the probe list, the artifacts
        jobs: list[tuple] = []
        greens: dict[str, dict] = {}
        for d in order:
            spec = drivers[d]
            dpairs = [p for p in pairs if p.driver == d]
            ws = wss[0]
            ws.reset()
            g = run_driver(ws, spec)
            probs, seen = green_verdict(spec, g, dpairs)
            greens[d] = seen
            for p in probs:
                failures.append(p)
                out("FAIL " + p.splitlines()[0][:220])
            sites = sum(len(seen[p.key]) for p in dpairs if p.sites)
            out(f"[{d}] green dual: rc={g.rc} in {g.seconds:.1f}s, {len(g.calls)} tool invocations, "
                f"{sum(1 for p in dpairs if seen[p.key])}/{len(dpairs)} pairs observed ({sites} registered gate site(s))")
            for p in dpairs:
                if p.sites:                                    # a registered row: per (site, occurrence)
                    for s, cnt in sorted(seen[p.key].items()):
                        for k in range(1, min(cnt, OCCURRENCE_CAP) + 1):
                            for f in p.faults:
                                jobs.append(("gate", p, s, k, f))
                else:                                          # an EXEMPT terminal / a site-less row: per occurrence
                    for k in range(1, min(sum(seen[p.key].values()), OCCURRENCE_CAP) + 1):
                        for f in p.faults:
                            jobs.append(("gate", p, "", k, f))
                jobs += [("when", p, w, 1, f) for w in p.when_sites for f in p.faults]
            if flips and not only_gate:
                probes = _probes(g, dpairs, ws)
                for j, cnt in probes.items():
                    for k in range(1, min(cnt, OCCURRENCE_CAP) + 1):
                        jobs.append(("probe", d, j, k, None))
                    if cnt > 1:                                # opus r7 N-2: every occurrence at once (a 4th+ occurrence)
                        jobs.append(("probe", d, j, "all", None))
                for art in PLANTED:
                    jobs.append(("absent", d, art, 1, None))
                out(f"[{d}] {len(probes)} non-gate probe(s) to flip + {len(PLANTED)} planted artifact(s) to remove")
            # opus r7 N-1: the other driver modes -- release.sh with the pip suite DEFERRED, and its fast path
            # (relfast0210) -- must still be receipt-verified (allowlisted SKIP receipts) and must NOT print the
            # release-authorizing verdict
            if d == "release.sh":
                text = (root / gr.EP[d]).read_text(encoding="utf-8", errors="replace")
                jobs += [("mode", d, f"{v}=1", 1, None) for v in gr.DEFER_VARS if v in text]
        # 2. fault / flip runs, in parallel across worker trees
        lock = __import__("threading").Lock()
        free = list(wss)

        def one(job):
            kind, a, b, k, f = job
            with lock:
                ws = free.pop()
            try:
                ws.reset()
                if kind == "gate":
                    p = a
                    r = run_driver(ws, drivers[p.driver], p, k, f, site=b or None)
                    return job, r, fault_verdict(drivers[p.driver], p, k, f, r, pairs, site=b or None)
                if kind == "when":
                    p, (switch, site) = a, b
                    r = run_driver(ws, drivers[p.driver], p, k, f, site=site, extra_env=dict([switch]))
                    return job, r, fault_verdict(drivers[p.driver], p, k, f, r, pairs, site=site)
                d = a
                dpairs = [p for p in pairs if p.driver == d]
                if kind == "probe":
                    r = run_driver(ws, drivers[d], probe=b, nth=k)
                    return job, r, flip_verdict(drivers[d], f"probe-flip `{b[:70]}` #{k}", r, greens[d], dpairs)
                if kind == "mode":
                    r = run_driver(ws, drivers[d], extra_env=dict([b.split("=", 1)]))
                    v = None
                    if r.rc != 0 or RECEIPT_PASS not in r.out:
                        v = f"[{d} mode {b}] the deferred run is not GREEN-and-receipt-verified (rc={r.rc}):\n{r.out[-800:]}"
                    elif "NOT release-authorizing" not in r.out or any(g in r.out for g in drivers[d].green):
                        v = f"[{d} mode {b}] the deferred run printed a release-authorizing verdict:\n{r.out[-800:]}"
                    return job, r, v
                r = run_driver(ws, drivers[d], absent=(b,))
                return job, r, flip_verdict(drivers[d], f"artifact-absent `{b}`", r, greens[d], dpairs, expect_fault=False)
            finally:
                with lock:
                    free.append(ws)
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(wss)) as ex:
            for (kind, a, b, k, f), r, v in ex.map(one, jobs):
                if kind == "gate":
                    label = f"[{a.key}" + (f" [{b}]" if b else "") + f" #{k} {f}]"
                    ok = f"{label} OK RED rc={r.rc} attributed to {a.gate} ({r.seconds:.1f}s)"
                elif kind == "when":
                    label = f"[{a.key} [{b[1]}] under {'='.join(b[0])} {f}]"
                    ok = f"{label} OK RED rc={r.rc} attributed to {a.gate} ({r.seconds:.1f}s)"
                elif kind == "mode":
                    label = f"[{a} mode {b}]"
                    ok = f"{label} OK GREEN, receipt-verified, NOT release-authorizing ({r.seconds:.1f}s)"
                else:
                    label = f"[{a} <- {'probe-flip' if kind == 'probe' else 'artifact-absent'} `{b[:70]}`" + (f" #{k}]" if kind == "probe" else "]")
                    ok = f"{label} OK " + (f"RED rc={r.rc} (fail-closed)" if r.rc else "GREEN, every gate site still ran") + f" ({r.seconds:.1f}s)"
                if v is None:
                    out(ok)
                else:
                    failures.append(v)
                    out("FAIL " + v.splitlines()[0][:240])
        ng = sum(1 for j in jobs if j[0] in ("gate", "when"))
        out(f"[gate-fi] {ng} fault runs over {len(pairs)} pairs; {len(jobs) - ng} probe-flip / artifact-absent / mode runs")
        # 3. the paired controls of the drill itself
        if controls:
            failures += run_controls(wss[0], pairs, out, drivers, gates)
    except Prereq as e:
        failures.append(f"PREREQUISITE: {e}")
        out("FAIL " + failures[-1])
    finally:
        if not keep:
            _rmtree(base)
    return failures


def _rmtree(path: Path, quiet: bool = False) -> None:
    """Remove a drill workspace: git object files are READ-ONLY (a plain rmtree leaks every clone on Windows)."""
    import stat

    def _onexc(fn, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            fn(p)
        except OSError:
            pass
    if not path.exists():
        return
    shutil.rmtree(path, onexc=_onexc)
    if path.exists() and not quiet:
        print(f"[gate-fi] WARNING: could not fully remove {path} (delete it by hand)", file=sys.stderr)


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--driver", nargs="+", default=None, help="restrict to these drivers (diagnostic; not release-authorizing)")
    ap.add_argument("--gate", nargs="+", default=None, help="restrict to these gate ids (diagnostic; skips the probe flips)")
    ap.add_argument("--controls", action="store_true", help="also plant every escape / probe form and require the drill to go RED")
    ap.add_argument("--pairs", action="store_true", help="print the derived (gate, driver) pairs with their sites and exit")
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args(argv)
    if a.pairs:
        for p in derive_pairs():
            print(f"{p.driver:18} {p.gate:44} {p.kind}:{p.needle}  faults={','.join(p.faults)}  sites={list(p.sites)}"
                  + (f"  COND={list(p.cond_sites)}" if p.cond_sites else "")
                  + (f"  RIDERS={list(p.riders)}" if p.riders else ""))
        return 0
    failures = inject(REPO, a.workers, a.driver, a.gate, a.controls, keep=a.keep)
    narrowed = " (NARROWED: not release-authorizing)" if (a.driver or a.gate) else ""
    print("GATE-FAULT-INJECTION: " + (f"FAIL {len(failures)} problem(s){narrowed}" if failures else
                                      f"PASS (every gate failure fails its driver, attributably; every probe flip fail-closed){narrowed}"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
