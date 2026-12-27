#!/usr/bin/env python3
r"""ONE corpus-parameterised external-corpus conformance harness — PythScribe vs CPython
(v0.2.10 plan §3 A.11 "one harness, not five"; review Addendum A3).

Every external arm (p2w golden programs, the Transcrypt autotester, Nuitka `tests/basics`,
MicroPython `tests/{basics,unicode}`, RustPython `extra_tests/snippets`) runs through THIS file, so
a fix to scoring, normalisation or integrity lands once and no arm can drift into a weaker private
runner. A corpus is a directory `tests/conformance/<corpus>/` holding `corpus.json` (the config),
the vendored programs, `MANIFEST.json` (upstream pin + per-file sha256 + licence/support pins +
vendor-time exclusions), `baseline.json` and `TRIAGE.md`.

The rule for every corpus: reuse the PROGRAMS, never the expected outputs. The oracle is live
CPython 3.14 (PYTHS_ORACLE_PYTHON; PYTHONHASHSEED=0, -X utf8). Recorded outputs are at most a
SECONDARY record (p2w `expected/`: a mismatch is `oracle_drift`, never scored).

Scorers (corpus.json "scorer"):
  stdout     per path (js = `pyths compile --target js` + node; wasm = `--target js+wasm` + node):
               match    stdout == CPython (wasm: AND >= 1 function admitted to WASM)
               offwasm  wasm only: ran correctly, 0 functions admitted (the by-design auto-route)
               refuse   loud compile refusal (non-zero compile, no panic)
               crash    compiler panic / compile timeout, or the program threw / timed out after
                        printing only a PREFIX of CPython's stdout (loud, never a wrong value)
               diverge  a stdout CPython did not print, a missing/different uncaught exception
                        (`exc_message` rule), or (assert_is_divergence) a self-check AssertionError.
                        DIVERGE IS A BUG — triaged into its root class in TRIAGE.md.
               deviation  a DOCUMENTED by-design difference (A.11 K2): the program ran clean and
                        its stdout differs from CPython's on EXACTLY the (line, CPython text,
                        subject text) triples the corpus's committed `DEVIATIONS.json` registers
                        for it, each citing a `### D<n>` entry of docs/known-limitations.md. Any
                        other difference — another line, another text, an extra/missing line — is
                        `diverge`. A registry entry citing an unknown D-number, naming an unknown
                        program, or no longer needed (the program matches) is RED.
             `oracle_exceptions: "score"` (Nuitka): a CPython uncaught exception is part of the
             expected outcome, compared by Nuitka's rule (final `Type: message` only).
  autotester the Transcrypt testlet transcript scorer (shim + driver, `pyths run`, per-check
             matched/total; verdicts pass/diverge/compile_fail/ps_runtime) + the 13 boundary rows.

Integrity (every corpus, uniform — there is NO skip flag): on-disk programs == MANIFEST (count,
name set, sha256 of the LF-normalised bytes that are ALSO what every arm is fed; strict UTF-8;
upstream_selected == vendored + excluded, each exclusion an enum code + evidence); every pinned
extra (LICENSE, NOTICE, the autotester shim, RustPython testutils) == its sha256; the corpus
licence-header rule (Nuitka: each program carries its Apache-2.0 footer); the arm source ==
builder(pinned bytes) (the pin binds what runs); selected == executed; program set == baseline
rows; `oracle_error` always RED (and refused by --capture); the autotester pragma inventory ==
pragma_inventory.json. Ratchet: TWO-SIDED — any status change vs baseline.json fails (a new
diverge / regression is a bug; an improvement or a fixed known-RED must be committed to the
baseline in the same PR). Triage gate: every diverge row must be named in the Programs cell (last
cell, comma-separated, exact) of a TRIAGE.md table row whose Issue cell (second-to-last) holds an
`#N` — so must every exc_msg/crash/ps_runtime row; only a compile-time refusal (refuse /
compile_fail) may instead carry a `boundary:<class>` registered in the TRIAGE.md `## Boundary
classes` table; `offwasm` is exempt. The triage gate is TWO-SIDED too: a program named in the
Programs cell of an `#N` or `boundary:` row whose baseline outcome needs no triage (match / offwasm
/ deviation / pass on every path), or a name that is not a baseline program at all, is a STALE
TRIAGE entry -> RED (a fixed program's row is removed in the same PR that recaptures it).

Paired negative controls (`--mutant kind:<name>`; unknown/unused -> rc 2), each must go RED:
  perturb:<p>   flip the first path's subject stdout of <p>        -> NEW DIVERGE / REGRESSION
  drop:<p>      skip <p> after selection                           -> selected != executed
  tamper:<p|X>  flip one byte of program <p> or pinned extra X (LICENSE, NOTICE, autotester_shim,
                testutils) as hashed AND as fed                    -> sha256 pin (+ arm source)
  shrink:<p>    hide <p> from the on-disk set                      -> count / name set
  untriage:<p>  drop the TRIAGE.md rows naming a non-match row     -> UNTRIAGED known-RED
  mark:<p>      treat baseline <p> as diverge + a decoy TRIAGE row naming it only outside the
                Programs cell / as a prefix                        -> UNTRIAGED (exact matcher)
  edit:<p>      alter only the string fed to <p>'s arms           -> arm source != pinned sha256
  unlicensed:<p> strip <p>'s licence footer (hashed + fed)         -> licence header + sha pin
  normal:<rule> disable one named normalisation rule (normalise.RULES) for the run
  pragma:<t>    (autotester) add a live __pragma__ to testlet <t>  -> pragma inventory drift
  honour:<t>    (autotester) the SUBJECT honours Transcrypt `ecom` (a pragma-honouring compiler,
                simulated after the arm-source pin)                -> <t> transcript diverges
  bmisuse:<p>   park an #N-requiring row under a REGISTERED boundary class -> UNTRIAGED
  bclass:<p>    triage a refusal row under an UNREGISTERED boundary class  -> unregistered class
  stale:<p>     plant an `#N` TRIAGE row naming a baseline row that needs no triage -> STALE TRIAGE
  exclude:<p>   move <p> to MANIFEST `excluded` + hide it from disk        -> program set drift
  vanish:<p>    drop <p> from MANIFEST, disk, baseline, expected_count     -> upstream_selected
  noexc:<p> / excmsg:<p>   the subject does not raise / raises with another message (exception
                corpora)                                                   -> diverge / exc_msg
  assertfail:<p> the subject reports a self-check AssertionError           -> NEW DIVERGE

Every process that runs a program goes through spawn.run_capped (1 GiB committed memory per
process via a Windows Job Object / POSIX rlimit, a 4 MiB-per-stream OUTPUT budget on what this
parent captures, the timeout, whole-tree reaping) and at most spawn.MAX_JOBS (4) programs run at
once. The subject exceeding the memory cap or the output budget is `crash` iff CPython's stdout
starts with what it printed, else `diverge` (the rule every throw obeys); CPython exceeding them is
a vendor-time `oracle_resource_limit` / `oracle_output_limit` exclusion (`oracle_error` at gate).

Usage (repo root; needs a pyths binary, node, the oracle):
  python tests/conformance/harness.py <corpus>             # gate
  python tests/conformance/harness.py <corpus> --capture   # rewrite baseline.json (clean run only)
  python tests/conformance/harness.py <corpus> --emit-evidence   # gate, then write evidence records
  ... --only a b   --json out.json   --mutant kind:name   --write-expected (p2w)   --checklist
Env: PYTHS_BIN (the ONE subject selector; default this repo's target/{release,debug}/pyths),
     PYTHS_RUNTIME (runtime index.js the compiled arms import; default runtime/src/index.js, and
     REQUIRED when PYTHS_BIN is not this repo's build; its package.json version must equal the
     binary's — never a hybrid subject), PYTHS_ORACLE_PYTHON (default `py -3.14` on Windows, else
     `python`), HARNESS_JOBS, HARNESS_TIMEOUT.

Exit codes — ONE table for gate AND emit mode (evidence spec req 8.6; `EXIT_*` below):
  0  ratchet GREEN, no oracle_error (emit mode: the records were appended, or an identical re-emit
     was a no-op)
  2  two-sided ratchet RED: at least one RED line that is not an `ORACLE ERROR` (a regression, an
     un-recaptured improvement, an UNTRIAGED known-RED, an unregistered boundary class, program-set
     drift, a NEW program, an integrity or extra_checks failure)
  3  every RED line is an `ORACLE ERROR` (the oracle failed to spawn / timed out / exited without a
     traceback on some program; in gate mode also an oracle process that did not attest the pinned
     identity), or the oracle probe could not spawn the oracle at all
  4  emit refused (emit mode only): PYTHS_BIN / PYTHS_RUNTIME / HARNESS_TIMEOUT set, the corpus not
     registered, a dirty tree, a stamp mismatch, an unregistered/non-CPython oracle or one that
     changed between the two probes, an oracle PROCESS whose own attestation is not the pinned
     interpreter, a subject spawn of anything but the bound private copy, the build output changing
     while it was copied, an M1 mismatch (--migrate-from), or a writer refusal
  other: usage (64), setup (70: no subject binary, a hybrid runtime, a failed build, a non-3.14
     oracle in gate mode), or a crash
Precedence when several hold: 4 > 2 > 3 (a refused emit or a regression is never reported as a
flake). Emit mode (req 4.1 items 3 + 7, req 7): refuses the overrides (before the corpus config is
read); probes the oracle (`-E -s -S -c <probe>`) BEFORE the first program and pins the probed
realpath(sys.executable) for every oracle spawn, re-probing it after the last; runs `cargo build
--release --bin pyths`, COPIES the built binary into a fresh owner-only directory and binds the run
to that copy (`SubjectRun`, argv == [copy], head_at_start + sha256; the stamp is read from the copy)
— the copy is the ONLY subject ever executed, so a shared cargo target rewritten mid-run cannot
substitute the binary (r1-codex B1), and the compiled arms import a private copy of runtime/ that
check_subject proves embedded verbatim in that copy; runs the gate, every oracle PROGRAM process attesting its own
implementation / version / realpath(sys.executable) / build through spawn.run_oracle's
sitecustomize hook (no program-visible trace), checked by `attestation_problems` (r1-codex B2); and appends
findings + summary per path in ONE batch through `tools.evidence.write.append` ONLY after a GREEN
two-sided ratchet with no oracle_error. The record path is `tools.evidence.core.EVIDENCE`.
`--migrate-from <rev>` (the one-time ledger migration, req 7) copies the deleted
`external-corpus-<corpus>` ledger rows at <rev> verbatim into `detail.migrated_from`, after checking
M1 (their counts and status_counts equal this run's).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "autotester"))
import normalise as N  # noqa: E402
import spawn  # noqa: E402  (the ONE capped spawner)

_EXE = "pyths.exe" if sys.platform == "win32" else "pyths"

# ---- the ONE exit-code table (evidence spec req 8.6), used in gate AND emit mode -------------
EXIT_GREEN = 0
EXIT_RATCHET_RED = 2
EXIT_ORACLE_ERROR = 3
EXIT_EMIT_REFUSED = 4
EXIT_USAGE = 64   # "other"
EXIT_SETUP = 70   # "other"
_PRECEDENCE = (EXIT_EMIT_REFUSED, EXIT_RATCHET_RED, EXIT_ORACLE_ERROR)  # 4 > 2 > 3
ORACLE_ERROR_PREFIX = "ORACLE ERROR:"


def ratchet_exit(problems: list[str]) -> int:
    """0 when there is no RED line; 3 when EVERY RED line is an `ORACLE ERROR`; else 2."""
    if not problems:
        return EXIT_GREEN
    if all(p.startswith(ORACLE_ERROR_PREFIX) for p in problems):
        return EXIT_ORACLE_ERROR
    return EXIT_RATCHET_RED


def combine_exits(*codes: int) -> int:
    """req 8.6 precedence: 4 before 2 before 3; 0 only when every code is 0."""
    for c in _PRECEDENCE:
        if c in codes:
            return c
    return next((c for c in codes if c != EXIT_GREEN), EXIT_GREEN)


def _resolve_subject() -> tuple[Path, str]:
    """ONE variable (plan r2 §2 Subject, r1 S5): PYTHS_BIN, else this repo's own build. There is
    deliberately no second, higher-precedence variable a stale shell export could hijack."""
    if os.environ.get("PYTHS_BIN"):
        return Path(os.environ["PYTHS_BIN"]).resolve(), "PYTHS_BIN"
    for p in (ROOT / "target" / "release" / _EXE, ROOT / "target" / "debug" / _EXE):
        if p.exists():
            return p.resolve(), "target/"
    return ROOT / "target" / "release" / _EXE, "target/"


PYTHS, PYTHS_FROM = _resolve_subject()
RUNTIME_INDEX = Path(os.environ.get("PYTHS_RUNTIME") or ROOT / "runtime" / "src" / "index.js").resolve()


def _runtime_version(index: Path) -> str | None:
    for d in index.parents:
        pj = d / "package.json"
        if pj.exists():
            return json.loads(pj.read_text(encoding="utf-8")).get("version")
    return None


def _runtime_tree_sha(index: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(index.parent.rglob("*.js")):
        h.update(f.relative_to(index.parent).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def check_subject() -> str | None:
    """r1 B4 / r2 B6: never a HYBRID subject (one build's codegen against another build's runtime).
    The binary is the one authority — it embeds its runtime verbatim (`include_str!` of
    runtime/src/**, pyths_runtime::runtime_package_files) — so every non-test `*.js` file of the
    runtime the compiled arms import must occur byte-for-byte in the binary. Version strings are
    printed only (two builds share one). Applied uniformly: a stale target/ build fails it too.
    Returns an error message (the harness exits rc 2) or None."""
    if not RUNTIME_INDEX.exists():
        return f"runtime {RUNTIME_INDEX} not found"
    blob = PYTHS.read_bytes()
    root, exports = _runtime_pkg()  # the whole importable surface: src/** + the exports map targets
    files = sorted({f.resolve() for f in RUNTIME_INDEX.parent.rglob("*.js") if ".test." not in f.name}
                   | {(root / t).resolve() for t in exports.values()
                      if isinstance(t, str) and (root / t).exists()})
    if RUNTIME_INDEX not in [f.resolve() for f in files]:
        return f"runtime {RUNTIME_INDEX} is not a runtime *.js entry"
    for f in files:
        data = f.read_bytes()
        if data not in blob and data.replace(b"\r\n", b"\n") not in blob:
            return (f"runtime file {f} is not embedded verbatim in the subject binary {PYTHS} — the "
                    f"runtime at {RUNTIME_INDEX} is not this binary's runtime (a hybrid subject); set "
                    f"PYTHS_RUNTIME to the runtime this binary was built from")
    return None


_DEFAULT_ORACLE = "py -3.14" if sys.platform == "win32" else "python"
_ORACLE_RAW = os.environ.get("PYTHS_ORACLE_PYTHON") or _DEFAULT_ORACLE
# A bare interpreter path is used verbatim (POSIX shlex.split would eat Windows backslashes).
ORACLE = [_ORACLE_RAW] if Path(_ORACLE_RAW).is_file() else shlex.split(_ORACLE_RAW)
ANSI = re.compile(r"\x1b\[[0-9;]*m")
TIMEOUT_RC = spawn.TIMEOUT_RC
RESOURCE_RC = spawn.RESOURCE_RC
OUTPUT_RC = spawn.OUTPUT_RC
CAP_RCS = {RESOURCE_RC: "memory cap exceeded", OUTPUT_RC: "output budget exceeded"}
MUTANTS = ("perturb", "drop", "tamper", "shrink", "untriage", "mark", "edit", "unlicensed",
           "normal", "pragma", "honour", "bmisuse", "bclass", "exclude", "noexc", "excmsg",
           "assertfail", "vanish", "stale")
# r1 B1: an `#N` is REQUIRED for these (p2w's crash/diverge rule, extended); `boundary:<class>` is
# admissible ONLY for a compile-time refusal (BOUNDARY_OK) — a panic/timeout/runtime throw is a bug.
NEEDS_ISSUE = ("diverge", "exc_msg", "crash", "ps_runtime")
# A.11 K2: the documented-deviation registry (per corpus) and the ONE place a D-number is defined.
DEVIATIONS_FILE = "DEVIATIONS.json"
KNOWN_LIMITATIONS = ROOT / "docs" / "known-limitations.md"
_D_HEADING = re.compile(r"^### (D\d+[a-z]?) \u2014", re.M)


def documented_deviations() -> set[str]:
    """The D-numbers docs/known-limitations.md defines (`### D<n> — ...` headings)."""
    try:
        return set(_D_HEADING.findall(KNOWN_LIMITATIONS.read_text(encoding="utf-8")))
    except OSError:
        return set()


def load_deviations(corpus_dir: Path) -> dict[str, list[dict]]:
    """program -> [{line, cpython, subject, deviation, why}] from the corpus's DEVIATIONS.json."""
    f = corpus_dir / DEVIATIONS_FILE
    if not f.exists():
        return {}
    return json.loads(f.read_text(encoding="utf-8")).get("programs", {})


def deviation_match(entries: list[dict] | None, py_out: str, out: str) -> str | None:
    """The D-numbers when `out` differs from `py_out` on EXACTLY the registered lines (1-based),
    each with the registered CPython and subject text; else None (the difference is a diverge)."""
    if not entries or py_out == out:
        return None
    a, b = py_out.split("\n"), out.split("\n")
    if len(a) != len(b):
        return None
    diff = {i + 1 for i, (x, y) in enumerate(zip(a, b)) if x != y}
    want = {}
    for e in entries:
        want[e["line"]] = e
    if diff != set(want):
        return None
    for ln, e in want.items():
        if a[ln - 1] != e["cpython"] or b[ln - 1] != e["subject"]:
            return None
    return ",".join(sorted({e["deviation"] for e in entries}))
BOUNDARY_OK = ("refuse", "compile_fail")
RUN_MUTANTS = ("perturb", "noexc", "excmsg", "assertfail")
EXCLUSION_CODES = ("selection_rule", "oracle_fails", "oracle_resource_limit", "oracle_output_limit",
                   "oracle_exit_no_traceback",
                   "oracle_pre_execution", "oracle_nondeterministic", "oracle_timeout", "skip_probe",
                   "not_utf8")

# The program is the module Node is started on (`node --import run_program.mjs prog.js`), as
# `python prog.py` starts it: every Node then says itself that this module is `__main__`. This file is
# the preloaded reporter. On an uncaught throw it prints the
# stack (for triage detail) and the thrown value's exception CHAIN (PYEXC, for the `exc_chain` rule):
# each link's Python class name + str() (via the runtime's own `pyStr`, the same conversion the
# program's `str(e)` uses), walking `__cause__`, else `__context__` unless `__suppress_context__` —
# printed in CPython's order (earliest first, connective between). `__RUNTIME__` is the runtime's URL.
RUNNER = """\
import * as rt from __RUNTIME__;
process.on("uncaughtException", (e) => {
  // A.11 #539: the top-level report goes through the runtime's host-error normaliser, exactly as
  // its `uncaughtExceptionMonitor` does (idempotent: the monitor may have run on `e` already).
  try { if (typeof rt.__pyExcNorm === "function") rt.__pyExcNorm(e); } catch (_) {}
  // SystemExit at top level is CPython's process exit, not an uncaught exception (A.11 #538): code
  // None -> 0, an int -> that status, anything else -> printed to stderr, status 1. The runtime's own
  // hook does this; this reporter applies the same rule (through the runtime's authority when it is
  // loaded) to a program that loads no runtime.
  let isSysExit = false;
  for (let k = e && e.constructor; k; k = Object.getPrototypeOf(k)) {
    if (k.__name__ === "SystemExit") { isSysExit = true; break; }
  }
  if (isSysExit) {
    let rc = 1;
    if (typeof rt.__pySystemExitRc === "function") rc = rt.__pySystemExitRc(e);
    else if (e.code == null) rc = 0;
    else if (Number.isInteger(e.code)) rc = e.code;
    else console.error(String(e.code));
    process.exit(rc);
  }
  console.error("UNCAUGHT:", e && e.stack ? e.stack : String(e));
  const out = [];
  let cur = e;
  const seen = new Set();
  while (cur != null && !seen.has(cur) && seen.size < 32) {
    seen.add(cur);
    let name = null, msg = "";
    try {
      // a runtime Python exception (prototype chain reaches the runtime's BaseException — also for
      // an inlined runtime copy) or the name-tagged AssertionError the assert lowering throws;
      // anything else is a FOREIGN engine error, recorded as `JS:<name>` (scores crash, r2 S11)
      // (r3 S19) the runtime also throws NAME-TAGGED plain Errors (`name` = a Python type such as
      // TypeError/AttributeError); only a native engine error class or an untagged Error is foreign
      let py = cur instanceof Error && cur.constructor === Error && cur.name !== "Error";
      for (let k = cur && cur.constructor; k && !py; k = Object.getPrototypeOf(k)) {
        if (k.__name__ === "BaseException") py = true;
      }
      const n = cur && cur.name != null ? String(cur.name) : (cur && cur.constructor ? cur.constructor.name : typeof cur);
      name = py ? n : "JS:" + n;
    } catch (_) {}
    try { msg = rt.pyStr ? String(rt.pyStr(cur)) : String(cur.message); } catch (_) { try { msg = String(cur.message); } catch (_) {} }
    out.unshift([name, msg]);
    let link = null, next = null;
    try {
      if (cur.__cause__ != null) { link = "@cause"; next = cur.__cause__; }
      else if (cur.__context__ != null && !cur.__suppress_context__) { link = "@context"; next = cur.__context__; }
    } catch (_) {}
    if (next == null) break;
    out.unshift(link);
    cur = next;
  }
  console.error("PYEXC:" + JSON.stringify(out));
  process.exit(3);
});
"""


def _text(x) -> str:
    if isinstance(x, bytes):
        x = x.decode("utf-8", errors="replace")
    return (x or "").replace("\r\n", "\n")


def run(cmd, cwd=None, env=None, timeout=90):
    """Every process this harness starts goes through spawn.run_capped (1 GiB/process memory cap +
    output budget + timeout + whole-tree reaping; RESOURCE_RC / OUTPUT_RC / TIMEOUT_RC sentinels).
    Partial stdout is kept on every sentinel: wrong-output-then-hang must score diverge, not crash.
    (re.sub returns its argument unchanged when nothing matches, so no copy is made here unless
    there is ANSI to strip; captured text is bounded by spawn.OUT_LIMIT either way.)
    An ORACLE that cannot be spawned (spawn.run_capped's missing-executable raise) is
    spawn.SPAWN_FAIL_RC, which scores `oracle_error` (exit 3), never a crash of the harness.
    An oracle command goes through spawn.run_oracle (the per-process identity attestation, r1-codex
    B2); the caller reads the verdict with spawn.take_attestation() on the same thread."""
    is_oracle = bool(cmd) and cmd[0] in ORACLE
    try:
        if is_oracle:  # r1-codex B2: every oracle PROGRAM process attests its own identity
            rc, out, err = spawn.run_oracle(cmd, cwd=cwd, env=env, timeout=timeout)
        else:
            rc, out, err = spawn.run_capped(cmd, cwd=cwd, env=env, timeout=timeout)
    except OSError as exc:
        if not is_oracle:
            raise
        return spawn.SPAWN_FAIL_RC, "", f"ORACLE SPAWN FAILED: {exc}"
    return rc, out, ANSI.sub("", err)


# ---- oracle identity (evidence spec req 4.1 item 7) -------------------------------------------
# The probe prints ONE canonical JSON line; `executable` is realpath(sys.executable) (r1-codex B2:
# a symlink is resolved, so a re-pointed link cannot swap the interpreter behind the pin). It is
# pinned for every oracle spawn, and EVERY oracle program process attests (spawn.run_oracle) that
# it is that interpreter, that implementation and that version (attestation_problems).
ORACLE_PROBE = ("import json,os,platform,sys;print(json.dumps({'build':platform.python_build()[0],"
                "'executable':os.path.realpath(sys.executable),'implementation':sys.implementation.name,"
                "'version_info':list(sys.version_info)},sort_keys=True,separators=(',',':')))")
_PROBE_KEYS = ["build", "executable", "implementation", "version_info"]
_LEVELS = {"alpha": "a", "beta": "b", "candidate": "rc"}


class ProbeFailed(Exception):
    """kind 'spawn': the oracle could not be run at all (exit 3); kind 'identity': it ran and its
    answer is malformed, not CPython, or unregistered (deterministic: emit exit 4)."""

    def __init__(self, kind: str, msg: str):
        super().__init__(msg)
        self.kind = kind


def probe_oracle(argv: list[str]) -> dict:
    """Run the probe under `argv` (the launcher form or the pinned executable). Never typed."""
    cmd = [*argv, "-E", "-s", "-S", "-c", ORACLE_PROBE]
    try:
        rc, out, err = spawn.run_capped(cmd, timeout=60, oracle=True)
    except OSError as exc:
        raise ProbeFailed("spawn", f"the oracle probe could not spawn {argv!r}: {exc}")
    if rc != 0:
        raise ProbeFailed("spawn", f"the oracle probe under {argv!r} exited {rc}: "
                                   f"{first_err(ANSI.sub('', err))}")
    lines = [ln for ln in _text(out).split("\n") if ln.strip()]
    try:
        d = json.loads(lines[0]) if len(lines) == 1 else None
    except ValueError:
        d = None
    vi = d.get("version_info") if isinstance(d, dict) else None
    if (not isinstance(d, dict) or sorted(d) != _PROBE_KEYS
            or not all(isinstance(d[k], str) and d[k] for k in ("build", "executable", "implementation"))
            or not (isinstance(vi, list) and len(vi) == 5 and all(isinstance(x, int) for x in vi[:3])
                    and isinstance(vi[3], str) and isinstance(vi[4], int))):
        raise ProbeFailed("identity", f"the oracle probe under {argv!r} printed no canonical "
                                      f"identity line: {_text(out)[:200]!r}")
    return d


def oracle_identity(probe: dict) -> tuple[str, str]:
    """(oracle.name, oracle.version) DERIVED from a probe answer (req 4.1 item 7)."""
    if probe["implementation"] != "cpython":
        raise ProbeFailed("identity", f"oracle is not CPython (implementation "
                                      f"{probe['implementation']!r})")
    major, minor, micro, level, serial = probe["version_info"]
    version = f"{major}.{minor}.{micro}"
    if level != "final":
        if level not in _LEVELS:
            raise ProbeFailed("identity", f"oracle releaselevel {level!r} is not a CPython level")
        version += f"{_LEVELS[level]}{serial}"
    return "CPython", version


ORACLE_PINNED: dict | None = None  # the probe answer every oracle program process must attest
# the interpreter flags of EVERY oracle program spawn (both scorers; recorded as detail.oracle_env)
ORACLE_FLAGS = ("-X", "utf8")
# the scorer-fixed PYTHON* variables of every oracle program spawn (both scorers)
ORACLE_FIXED_ENV = {"PYTHONHASHSEED": "0", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
# inherited PYTHON* variables that change what the ORACLE'S PROGRAM observes and are no input of the program: removed
# from every oracle program spawn (both scorers). PYTHONUNBUFFERED makes `sys.stdout.buffer` / `sys.stderr.buffer` a
# raw `_io.FileIO` instead of a buffered writer, so `micropython basics/sys_stdio_buffer`'s CPython output depended on
# the caller's shell (match where it was unset, diverge where it was set).
ORACLE_DROPPED_ENV = ("PYTHONUNBUFFERED",)


def oracle_spawn_env(environ=None) -> dict:
    """THE environment of an oracle program process: the caller's, less ORACLE_DROPPED_ENV, plus ORACLE_FIXED_ENV."""
    env = os.environ if environ is None else environ
    return {**{k: v for k, v in env.items() if k.upper() not in ORACLE_DROPPED_ENV}, **ORACLE_FIXED_ENV}
_PRIVATE_DIRS: list[Path] = []     # owner-only per-run directories (attestation hook, subject copy)


def private_dir(prefix: str) -> Path:
    """A fresh owner-only directory, removed when main() returns (on every path)."""
    d = Path(tempfile.mkdtemp(prefix=prefix)).resolve()  # mkdtemp: mode 0o700, unpredictable name
    os.chmod(d, 0o700)
    _PRIVATE_DIRS.append(d)
    return d


def cleanup_private_dirs() -> None:
    import shutil
    spawn.disable_attestation()
    while _PRIVATE_DIRS:
        shutil.rmtree(_PRIVATE_DIRS.pop(), ignore_errors=True)


def pin_oracle(probe: dict) -> None:
    """Every later oracle spawn (both scorers) uses the probed, RESOLVED interpreter itself, and
    every one of them must attest the probe's identity (r1-codex B2)."""
    global ORACLE, ORACLE_PINNED
    ORACLE = [probe["executable"]]
    ORACLE_PINNED = dict(probe)
    import diffnorm  # the autotester's spawner decides its memory-cap mode by the SAME list
    diffnorm.ORACLE = ORACLE
    spawn.enable_attestation(str(private_dir("oracle_attest_")))


def _norm_exe(p: str) -> str:
    return os.path.normcase(os.path.realpath(p))


def attestation_mismatch(att) -> str | None:
    """None iff `att` (one oracle process's report of ITSELF) is the pinned interpreter: realpath,
    implementation, version_info and build (the probe's `build` is parsed from sys.version)."""
    if not (isinstance(att, tuple) and len(att) == 4 and all(isinstance(x, str) for x in
                                                              (att[0], att[2], att[3]))):
        return f"the process attested nothing ({att!r})"
    impl, vi, exe, sysver = att
    want = ORACLE_PINNED or {}
    diffs = []
    if _norm_exe(exe) != _norm_exe(want.get("executable", "")):
        diffs.append(f"executable {exe!r} != pinned {want.get('executable')!r}")
    if impl != want.get("implementation"):
        diffs.append(f"implementation {impl!r} != {want.get('implementation')!r}")
    if list(vi) != list(want.get("version_info", [])):
        diffs.append(f"version_info {list(vi)} != {want.get('version_info')}")
    if f"({want.get('build')}," not in sysver:
        diffs.append(f"build {want.get('build')!r} not in sys.version {sysver!r}")
    return "; ".join(diffs) or None


def attestation_problems(rows: dict) -> list[str]:
    """THE check (r1-codex B2) that the interpreter which produced every oracle result is the
    pinned one: (a) every oracle program spawn of the run (retries included) attested the pinned
    identity; (b) every row the oracle SCORED (not `oracle_error`) carries such an attestation, so an
    oracle spawn that bypassed spawn.run_oracle cannot be scored silently. [] when all hold."""
    if ORACLE_PINNED is None:
        return ["the oracle was never pinned"]
    probs = []
    for argv0, att in spawn.attestation_log():
        why = attestation_mismatch(att)
        if why:
            probs.append(f"oracle process {argv0!r}: {why}")
    for n, r in sorted(rows.items()):
        scored = any(isinstance(v, dict) and v.get("status") != "oracle_error" for v in r.values())
        if scored and attestation_mismatch(r.get("_oracle_attest")):
            probs.append(f"{n}: scored against an oracle process that did not attest the pinned "
                         f"identity ({r.get('_oracle_attest')!r})")
    return probs


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _runtime_pkg() -> tuple[Path, dict]:
    for d in RUNTIME_INDEX.parents:
        if (d / "package.json").exists():
            return d, json.loads((d / "package.json").read_text(encoding="utf-8")).get("exports", {})
    return RUNTIME_INDEX.parent, {}


def runtime_export(sub: str) -> Path:
    """Resolve `pyths-runtime` + sub ("" | "/stdlib/math" | "/asyncio") the way node does: through
    the runtime package.json `exports` map (asyncio lives at the package ROOT); a subpath the map
    does not list falls back to src/<sub>.js (and then fails loudly at import if absent)."""
    if not sub:
        return RUNTIME_INDEX
    root, exports = _runtime_pkg()
    tgt = exports.get("." + sub)
    if isinstance(tgt, str):
        return (root / tgt).resolve()
    return (RUNTIME_INDEX.parent / (sub.lstrip("/") + ".js")).resolve()


def rewire(path: Path, support: tuple[str, ...] = ()) -> None:
    """Point the emitted `pyths-runtime[/subpath]` imports at RUNTIME_INDEX (the in-repo runtime,
    or PYTHS_RUNTIME). A corpus SUPPORT module (RustPython `testutils`) is imported by pyths as a
    bare specifier (`from "testutils"`); it is mapped to the sibling `./testutils.js` compiled from
    the pinned support source — module RESOLUTION only, the counterpart of CPython finding it on
    sys.path (the script directory); no program text changes."""
    js = path.read_text(encoding="utf-8")
    for ident in support:
        js = re.sub(r'from\s+["\']' + re.escape(ident) + r'["\']', f'from "./{ident}.js"', js)
    # #534 C6: the CR link prologue is a side-effect import (`import "pyths-runtime/crm/<f>";`);
    # normalise it to the `from` form so the rewrite below resolves it like every other subpath
    js = re.sub(r'^import "pyths-runtime/', 'import {} from "pyths-runtime/', js, flags=re.M)
    js = re.sub(r'from\s+["\']pyths-runtime(/[\w/.-]+)?["\']',
                lambda m: f'from "{runtime_export(m.group(1) or "").as_uri()}"', js)
    path.write_text(js, encoding="utf-8")


_RUN_PHASE_MARK = "Error: Node.js execution failed"


def cap_prefix_ok(t_py: list[str], t_ps: list[str], out_ps: str, match_count) -> bool:
    """Autotester cap verdict (memory cap / output budget): True iff the subject's transcript is a
    correct prefix of CPython's. The last line is dropped as partial only when it is UNTERMINATED
    (r2 S3: key on the data, not the sentinel — a stderr-only overflow or a cut right after a newline
    leaves a complete last line that must be checked; a memory-cap kill can leave a partial one)."""
    done = t_ps[:-1] if t_ps and not out_ps.endswith("\n") else t_ps
    return len(done) <= len(t_py) and match_count(t_py, done) == len(done)


def run_phase_failed(stderr: str) -> bool:
    """True iff `pyths run`'s final stderr line is its node-phase failure marker."""
    lines = [l.strip() for l in ANSI.sub("", stderr or "").splitlines() if l.strip()]
    return bool(lines) and lines[-1] == _RUN_PHASE_MARK


def first_err(log: str) -> str:
    for line in log.splitlines():
        if re.search(r"(Error|error|panicked|TIMEOUT|UNCAUGHT|not supported|unsupported)", line):
            return line.strip()[:220]
    lines = [l for l in log.splitlines() if l.strip()]
    return (lines[-1].strip() if lines else "")[:220]


# ---------------------------------------------------------------------------------------------
# corpus
# ---------------------------------------------------------------------------------------------
class Corpus:
    def __init__(self, name: str):
        self.name = name
        self.dir = HERE / name
        cfg_path = self.dir / "corpus.json"
        if not cfg_path.exists():
            sys.exit(f"no corpus config {cfg_path}")
        self.cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.programs_dir = self.dir / self.cfg.get("programs_dir", "programs")
        self.globs = self.cfg["globs"]
        self.expected_count = int(self.cfg["expected_count"])
        self.manifest_path = self.dir / "MANIFEST.json"
        self.baseline_path = self.dir / "baseline.json"
        self.triage_path = self.dir / "TRIAGE.md"
        self.checklist = bool(self.cfg.get("checklist"))
        self.timeout = int(os.environ.get("HARNESS_TIMEOUT", self.cfg.get("timeout", 90)))
        self.scorer = SCORERS[self.cfg["scorer"]](self)
        # pinned extras: id (file stem) -> path, from the manifest's "pinned" map
        self.manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.extras = {Path(rel).stem: self.dir / rel for rel in self.manifest.get("pinned", {})}

    def files(self) -> list[Path]:
        out: set[Path] = set()
        for g in self.globs:
            out |= set(self.programs_dir.glob(g))
        return sorted(p for p in out if p.is_file())

    def pname(self, path: Path) -> str:
        return path.relative_to(self.programs_dir).with_suffix("").as_posix()

    def rel(self, path: Path) -> str:
        return path.relative_to(self.programs_dir).as_posix()


def load(path: Path, ident: str, mutant: str | None, corpus: Corpus) -> bytes:
    """The ONE read of a vendored/pinned file: the LF-normalised bytes that are both sha256-pinned
    and fed to every arm (so the pin binds what runs). tamper/unlicensed/pragma act here."""
    b = path.read_bytes().replace(b"\r\n", b"\n")
    kind, _, name = (mutant or "").partition(":")
    if name == ident:
        if kind == "tamper" and b:
            b = bytes([b[0] ^ 0x01]) + b[1:]
        elif kind == "unlicensed":
            hdr = corpus.cfg.get("license_header", "").encode()
            b = b.replace(hdr, b"")
        elif kind == "pragma":
            b = b + b"\n__pragma__ ('opov')\n"
    return b


# ---------------------------------------------------------------------------------------------
# scorers
# ---------------------------------------------------------------------------------------------
class StdoutScorer:
    """The p2w outcome algebra (unchanged) + the `exc_message` rule + assert_is_divergence."""

    RANK = {"match": 0, "deviation": 1, "offwasm": 1, "refuse": 2, "crash": 3, "exc_msg": 4, "diverge": 5}
    STATUSES = (*RANK, "oracle_error")

    def __init__(self, corpus: Corpus):
        self.c = corpus
        self.deviations = load_deviations(corpus.dir)  # A.11 K2
        self.paths = corpus.cfg.get("paths", {"js": "js", "wasm": "js+wasm"})
        self.score_exc = corpus.cfg.get("oracle_exceptions", "error") == "score"
        self.assert_div = bool(corpus.cfg.get("assert_is_divergence"))
        self.skip_probe = bool(corpus.cfg.get("skip_probe"))
        self.keep_py_out = False  # set by --write-expected only (r1 B1)

    def build(self, name: str, text: str, extras: dict[str, bytes]) -> str:
        return text  # verbatim: no harness-side edit

    def oracle(self, name: str, src: str, work: Path, extras: dict[str, bytes]):
        d = work / name / "py"
        d.mkdir(parents=True, exist_ok=True)
        self._support(d, extras, ".py")
        f = d / f"{Path(name).name}.py"
        f.write_text(src, encoding="utf-8", newline="\n")
        env = oracle_spawn_env()
        return run([*ORACLE, *ORACLE_FLAGS, str(f)], cwd=str(d), env=env, timeout=self.c.timeout)

    def _support(self, d: Path, extras: dict[str, bytes], ext: str) -> list[Path]:
        out = []
        for ident in self.c.cfg.get("support_modules", []):
            p = d / f"{ident}{ext}"
            p.write_bytes(extras[ident])
            out.append(p)
        return out

    def compiled(self, name: str, target: str, src: str, work: Path, extras: dict[str, bytes],
                 mutant: str | None) -> dict:
        out_dir = work / name / target.replace("+", "_")
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = Path(name).name
        env = {**os.environ, "PYTHS_NO_CACHE": "1"}
        for sp in self._support(out_dir, extras, ".ps"):  # support modules: same target, alongside
            rc, so, se = run([str(PYTHS), "compile", str(sp), "--target", target, "-o",
                              str(sp.with_suffix(".js")), "--no-dts"], env=env, timeout=self.c.timeout)
            if rc != 0:
                # A.11 #536: a support module that the compiler now REFUSES (RustPython's testutils.py
                # imports `platform`) fails only the programs that import it — CPython would fail those
                # at their `import testutils`, and no other — never the whole corpus.
                if re.search(rf"^\s*(?:from|import)\s+{re.escape(sp.stem)}\b", src, re.M):
                    return {"phase": "compile", "rc": rc or 2, "stdout": "", "log": "support: " + so + se,
                            "admitted": []}
                continue
            rewire(sp.with_suffix(".js"), tuple(self.c.cfg.get("support_modules", [])))
        src_path = out_dir / f"{stem}.ps"
        src_path.write_text(src, encoding="utf-8", newline="\n")
        out_js = out_dir / f"{stem}.js"
        rc, so, se = run([str(PYTHS), "compile", str(src_path), "--target", target, "-o", str(out_js),
                          "--verbose"], env=env, timeout=self.c.timeout)
        log = ANSI.sub("", so + se)
        admitted = sorted(set(re.findall(r"WASM: (\w+)", log)))
        if rc != 0 or not out_js.exists():
            return {"phase": "compile", "rc": rc or 2, "stdout": "", "log": log, "admitted": admitted}
        rewire(out_js, tuple(self.c.cfg.get("support_modules", [])))
        glue = out_js.with_suffix(".glue.js")
        if glue.exists():
            rewire(glue)
        nrc, nout, nerr = run(["node", "--import", (work / "run_program.mjs").resolve().as_uri(), str(out_js)],
                              cwd=str(out_dir), timeout=self.c.timeout)
        exc = None
        m = re.search(r"^PYEXC:(.*)$", nerr, re.M)
        if m:
            try:
                exc = N.subject_chain(json.loads(m.group(1)))
            except Exception:  # noqa: BLE001 - an unparseable PYEXC is simply "no exception chain"
                exc = None
        return {"phase": "run", "rc": nrc, "stdout": nout, "log": log + "\n" + nerr,
                "admitted": admitted, "exc": exc, "stderr": nerr}

    def score(self, path_name: str, py_out: str, py_exc: list | None, py_err: str, r: dict,
              name: str | None = None) -> dict:
        from diffnorm import classify_outputs  # TRIAGE detail only, never to score
        out = N.addr(r["stdout"])
        if r["phase"] == "compile":
            # r4 SF-3: a refusal is a DIAGNOSED exit (rc 1/2); a panic, timeout or any abnormal exit
            # (stack overflow, access violation: rc outside {1, 2}) is a crash, never a boundary
            st = "crash" if ("panicked" in r["log"] or r["rc"] not in (1, 2)) else "refuse"
            return {"status": st, "detail": "compile: " + first_err(r["log"])}
        if r["rc"] in CAP_RCS:  # memory cap / output budget: the SAME prefix rule as every throw
            if py_out.startswith(out):  # (r1 B2) a correct prefix, then killed: loud, never a value
                return {"status": "crash", "detail": f"run: {CAP_RCS[r['rc']]} | " + first_err(r["log"])}
            cat, ex = classify_outputs(py_out, out)
            return {"status": "diverge", "detail": f"wrong output then {CAP_RCS[r['rc']]} [{cat}] "
                                                   f"{ex[:2]}"}
        if py_exc is not None:  # CPython raised (only reachable with oracle_exceptions: score)
            if r["rc"] == 0:
                return {"status": "diverge", "detail": f"missing exception: CPython raised {py_exc!r}"}
            if any(x.startswith("JS:") for x in (r.get("exc") or [])) and py_out.startswith(out):
                return {"status": "crash", "detail": f"foreign engine error {r.get('exc')!r} "
                                                     f"(CPython raised {py_exc!r})"}
            if out == py_out:
                v = N.exc_compare(py_exc, r.get("exc"), py_err, r.get("stderr", ""))
                if v == "match":
                    return self._ok(path_name, r)
                return {"status": v, "detail": f"exception chain differs: CPython {py_exc!r} vs "
                                               f"{r.get('exc')!r}"}
            if py_out.startswith(out):
                return {"status": "crash", "detail": "run: " + first_err(r["log"])}
            cat, ex = classify_outputs(py_out, out)
            return {"status": "diverge", "detail": f"wrong output then throw [{cat}] {ex[:2]}"}
        if self.skip_probe and out.endswith("SKIP\n") and py_out.startswith(out[:-5]) \
                and "SKIP" not in py_out:
            # MicroPython convention: the program's OWN feature probe failed on the subject and it
            # printed SKIP after a correct prefix only — a loud capability gap, never a wrong value
            return {"status": "crash", "detail": "feature probe printed SKIP | " + first_err(r["log"])}
        if r["rc"] != 0:
            if (r.get("exc") or [""])[-1].split(":", 1)[0] == "AssertionError":  # r2 S9: every corpus
                return {"status": "diverge", "detail": "self-check failed: " + first_err(r["log"])}
            if py_out.startswith(out):
                return {"status": "crash", "detail": "run: " + first_err(r["log"])}
            cat, ex = classify_outputs(py_out, out)
            return {"status": "diverge", "detail": f"wrong output then throw [{cat}] {ex[:2]} | "
                    + first_err(r["log"])}
        if out != py_out:
            dev = deviation_match(self.deviations.get(name) if name else None, py_out, out)
            if dev is not None:  # A.11 K2: exactly the registered, documented difference
                return {"status": "deviation", "detail": f"documented deviation {dev}"}
            cat, ex = classify_outputs(py_out, out)
            return {"status": "diverge", "detail": f"[{cat}] {ex[:3]}"}
        return self._ok(path_name, r)

    @staticmethod
    def _ok(path_name: str, r: dict) -> dict:
        if path_name == "wasm" and not r["admitted"]:
            return {"status": "offwasm", "detail": "routed off WASM (0 functions admitted)"}
        d = {"status": "match"}
        if path_name == "wasm":
            d["admitted"] = r["admitted"]
        return d

    def evaluate(self, name: str, src: str, work: Path, extras: dict[str, bytes],
                 mutant: str | None) -> dict:
        row: dict = {}
        rc, py_out, py_err = self.oracle(name, src, work, extras)
        row["_oracle_attest"] = spawn.take_attestation()  # this thread's oracle process (r1-codex B2)
        py_out = N.addr(py_out)
        # r1 B1: rows keep a digest, never CPython's full stdout (O(programs x small) retention);
        # the text itself only when --write-expected asks for it
        row["_py_sha"], row["_py_empty"] = sha(py_out.encode("utf-8")), py_out == ""
        if self.keep_py_out:
            row["_py_out"] = py_out
        py_exc = None
        if rc in CAP_RCS:  # CPython itself exceeded the memory cap / output budget: unscoreable
            row.update({p: {"status": "oracle_error", "detail": f"oracle: {CAP_RCS[rc]}"}
                        for p in self.paths})
            return row
        if rc != 0:
            py_exc = N.cpython_chain(py_err) if self.score_exc else None
            if py_exc is None:
                row.update({p: {"status": "oracle_error", "detail": first_err(py_err)}
                            for p in self.paths})
                return row
            row["_py_exc"] = py_exc
        for i, (pname, target) in enumerate(self.paths.items()):
            r = self.compiled(name, target, src, work, extras, mutant)
            if mutant == f"perturb:{name}" and i == 0 and r["phase"] == "run":
                r["stdout"] = r["stdout"] + "<<harness-mutant: perturbed output>>\n"
                row["_mutated"] = True
            k = (mutant or "").partition(":")[0]
            if i == 0 and r["phase"] == "run" and mutant == f"{k}:{name}":
                if k == "noexc" and py_exc is not None:  # the subject "forgot" to raise
                    r["rc"], r["exc"] = 0, None
                    row["_mutated"] = True
                elif k == "excmsg" and py_exc is not None and r.get("exc"):  # message perturbed
                    r["exc"] = r["exc"][:-1] + [r["exc"][-1] + " <<harness-mutant>>"]
                    row["_mutated"] = True
                elif k == "assertfail" and r["rc"] == 0:  # a self-check fired on the subject
                    r["rc"], r["exc"] = 3, ["AssertionError: <<harness-mutant>>"]
                    row["_mutated"] = True
            row[pname] = self.score(pname, py_out, py_exc, py_err, r, name)
        return row

    # ---- status algebra --------------------------------------------------------------------
    def status(self, row: dict) -> dict:
        return {p: row[p]["status"] for p in self.paths}

    def needs(self, st: dict) -> str | None:
        """'issue' (a diverge: needs an #N), 'loud' (#N or boundary:), or None."""
        vals = [st.get(p) for p in self.paths]
        if any(v in NEEDS_ISSUE for v in vals):
            return "issue"
        if any(v in BOUNDARY_OK for v in vals):
            return "loud"
        return None

    def compare(self, n: str, was: dict, row: dict) -> list[str]:
        probs = []
        for p in self.paths:
            now, before = row[p]["status"], was.get(p)
            if now == "oracle_error":
                probs.append(f"ORACLE ERROR: {n} [{p}] (CPython failed; program unscored): "
                             f"{row[p].get('detail', '')[:160]}")
                continue
            if now == before:
                continue
            if now == "diverge":
                label = "NEW DIVERGE (bug)"
            elif before == "diverge":
                label = "STALE known-RED (fixed? shrink baseline.json in this PR)"
            elif self.RANK.get(now, 9) > self.RANK.get(before, 9):
                label = "REGRESSION"
            else:
                label = "IMPROVEMENT (commit baseline.json in this PR)"
            probs.append(f"{label}: {n} [{p}] {before} -> {now}: {row[p].get('detail', '')[:160]}")
        return probs

    def mark(self, st: dict) -> dict:
        first = next(iter(self.paths))
        return {**st, first: "diverge"}

    def line(self, n: str, row: dict) -> str:
        tag = " ".join(f"{row[p]['status']:>8}" for p in self.paths)
        det = next((row[p].get("detail", "") for p in self.paths
                    if row[p]["status"] in NEEDS_ISSUE), "")
        return f"  [{tag}] {n:40s} {det[:110]}"

    def counts(self, rows: dict) -> dict:
        c = {p: {s: 0 for s in self.STATUSES} for p in self.paths}
        for r in rows.values():
            for p in self.paths:
                c[p][r[p]["status"]] += 1
        return c

    def summary(self, rows: dict, counts: dict) -> None:
        print("\n  columns: " + "  ".join(self.paths))
        for p in self.paths:
            print(f"COUNTS {p:11s}: {counts[p]}")
        zero = sorted(n for n, r in rows.items() if r.get("_py_empty") and "_py_exc" not in r)
        if zero:
            print(f"zero-output programs (CPython prints nothing; 'match' = ran without error): "
                  f"{zero[:40]}{' …' if len(zero) > 40 else ''}")

    def extra_checks(self, baseline: dict, rows: dict) -> list[str]:
        # A.11 K2: the deviation registry is itself gated -- every entry cites a D-number the docs
        # define, names a program of this corpus, and is still NEEDED (the program's run is a
        # deviation on some path; a program that now matches leaves a stale entry -> RED).
        probs = []
        known = documented_deviations()
        for n, entries in sorted(self.deviations.items()):
            for e in entries:
                if e.get("deviation") not in known:
                    probs.append(f"DEVIATION REGISTRY: {n} cites {e.get('deviation')!r}, not a "
                                 f"`### D<n>` entry of docs/known-limitations.md")
                if not isinstance(e.get("line"), int) or not isinstance(e.get("cpython"), str) \
                        or not isinstance(e.get("subject"), str):
                    probs.append(f"DEVIATION REGISTRY: {n} entry needs an int line + cpython/subject text")
            if n not in baseline.get("programs", {}) and n not in rows:
                probs.append(f"DEVIATION REGISTRY: {n} is not a program of this corpus")
            elif n in rows and not any(rows[n][p]["status"] == "deviation" for p in self.paths):
                probs.append(f"STALE deviation registry entry: {n} no longer deviates "
                             f"({self.status(rows[n])}) — drop it from {DEVIATIONS_FILE}")
        return probs

    def baseline_extra(self, baseline: dict, rows: dict) -> dict:
        return {}


class AutotesterScorer(StdoutScorer):
    """The Transcrypt autotester transcript scorer, moved verbatim from run_autotester.py."""

    RANK = {"pass": 0, "compile_fail": 2, "crash": 3, "ps_runtime": 3, "diverge": 4}
    STATUSES = (*RANK, "oracle_error")

    def __init__(self, corpus: Corpus):
        super().__init__(corpus)
        self.paths = {"run": "run"}

    def build(self, name: str, text: str, extras: dict[str, bytes]) -> str:
        shim = extras["autotester_shim"].decode("utf-8")
        driver = ("\n\n# --- differential driver (conformance gate) ---\n"
                  "_autoTester = AutoTester()\n"
                  "_autoTester.run_testlet(run, %r)\n"
                  "_autoTester.done()\n" % name)
        return shim + "\n\n# --- ported testlet: %s ---\n" % name + text + driver

    @staticmethod
    def honour_ecom(src: str) -> str:
        """Transcrypt `ecom` semantics (executable comments): inside a LIVE `__pragma__('ecom')` ..
        `__pragma__('noecom')` region, a `#?` line is code. A pragma-honouring compiler would run
        it; here it is applied to the SUBJECT's input only (after the arm-source pin)."""
        out, on = [], False
        for ln in src.split("\n"):
            s = ln.strip()
            if re.match(r"__pragma__\s*\(\s*'ecom'\s*\)", s):
                on = True
            elif re.match(r"__pragma__\s*\(\s*'noecom'\s*\)", s):
                on = False
            elif on and s.startswith("#?"):
                ln = ln[:len(ln) - len(ln.lstrip())] + s[2:]
            out.append(ln)
        return "\n".join(out)

    def evaluate(self, name: str, src: str, work: Path, extras: dict[str, bytes],
                 mutant: str | None) -> dict:
        from diffnorm import SENTINEL, classify_line, norm_out, real_error, run_robust
        def transcript(out: str) -> list[str]:
            lines = norm_out(N.addr(out)).splitlines()
            return lines[:-1] if lines and lines[-1] == SENTINEL else lines

        def match_count(a: list[str], b: list[str]) -> int:
            return sum(1 for i in range(min(len(a), len(b)))
                       if a[i] == b[i] or classify_line(a[i], b[i]) != "real")

        d = work / name
        d.mkdir(parents=True, exist_ok=True)
        ps, py = d / f"{name}.ps", d / f"{name}.py"
        py.write_text(src, encoding="utf-8")
        subj = self.honour_ecom(src) if mutant == f"honour:{name}" else src
        ps.write_text(subj, encoding="utf-8")
        env = oracle_spawn_env()
        rc_py, out_py, err_py = run_robust([*ORACLE, *ORACLE_FLAGS, str(py)], env=env,
                                           timeout=self.c.timeout)
        t_py = transcript(out_py)
        row: dict = {"_py_sha": sha(out_py.encode("utf-8")), "_py_empty": out_py == "",  # r1 B1
                     "_oracle_attest": spawn.take_attestation()}  # the LAST attempt's (r1-codex B2)
        if rc_py != 0 or not norm_out(out_py).endswith(SENTINEL):
            row["run"] = {"status": "oracle_error", "matched": 0, "total": len(t_py),
                          "detail": real_error(err_py) or f"rc={rc_py}"}
            return row
        env_ps = {**env, "PYTHS_NO_CACHE": "1"}
        rc_ps, out_ps, err_ps = run_robust([str(PYTHS), "run", str(ps)], env=env_ps,
                                           timeout=self.c.timeout)
        if mutant == f"perturb:{name}":
            out_ps = out_ps.replace(SENTINEL, "('<<harness-mutant: perturbed output>>',)\n" + SENTINEL)
            row["_mutated"] = True
        t_ps = transcript(out_ps)
        matched = match_count(t_py, t_ps)
        if rc_ps in CAP_RCS:  # r1 B1/B2: memory cap / output budget — the prefix rule decides
            ok = cap_prefix_ok(t_py, t_ps, out_ps, match_count)
            row["run"] = {"status": "crash" if ok else "diverge", "matched": matched,
                          "total": len(t_py), "detail": ("" if ok else "wrong output then ")
                          + CAP_RCS[rc_ps]}
            return row
        if rc_ps != 0:
            err = real_error(err_ps) or norm_out(err_ps)[-200:]
            # r2 B5: the phase is STRUCTURAL, read off `pyths run`'s own control flow: it prints
            # `Error: Node.js execution failed` as its FINAL line iff the compile phase succeeded and
            # node then failed (commands/run.rs); nothing the program prints can follow it. Any other
            # non-zero exit is the compile phase. (The old stderr regex — `unsupported|expected|…` —
            # also matched runtime throws and would have let a wrong-prefix-then-throw testlet park
            # under `boundary:`.) The SAME pipeline is classified that is measured: a separate
            # `pyths compile` step would not be (it refuses module_cmath where `pyths run` runs it).
            v = "ps_runtime" if run_phase_failed(err_ps) else "compile_fail"
            if v == "compile_fail" and ("panicked" in err_ps or rc_ps not in (1, 2)):
                v = "crash"  # r3 S17: a compiler panic/timeout is a bug, never a boundary
            row["run"] = {"status": v, "matched": matched, "total": len(t_py), "detail": err}
        elif not norm_out(out_ps).endswith(SENTINEL):  # rc 0: compiled AND ran, output truncated
            row["run"] = {"status": "ps_runtime", "matched": matched, "total": len(t_py),
                          "detail": "no sentinel (silent crash / truncated output)"}
        else:
            full = matched == len(t_py) == len(t_ps)
            row["run"] = {"status": "pass" if full else "diverge", "matched": matched,
                          "total": len(t_py), **({} if full else {"detail": "transcript differs"})}
        return row

    def status(self, row: dict) -> dict:
        r = row["run"]
        return {"run": r["status"], "matched": r["matched"], "total": r["total"]}

    def needs(self, st: dict) -> str | None:
        v = st.get("run")
        return None if v == "pass" else ("loud" if v in BOUNDARY_OK else "issue")

    def compare(self, n: str, was: dict, row: dict) -> list[str]:
        r = row["run"]
        if r["status"] == "oracle_error":
            return [f"ORACLE ERROR: {n} [run] (CPython failed; testlet unscored): "
                    f"{r.get('detail', '')[:160]}"]
        cur = (r["status"], r["matched"], r["total"])
        exp = (was.get("run"), was.get("matched"), was.get("total"))
        if cur == exp:
            return []
        if r["status"] == "diverge" and was.get("run") != "diverge":
            label = "NEW DIVERGE (bug)"
        elif was.get("run") == "diverge" and r["status"] == "pass":
            label = "STALE known-RED (fixed? update baseline.json in this PR)"
        elif (r["status"] != "pass" and was.get("run") == "pass") or r["matched"] < (was.get("matched") or 0):
            label = "REGRESSION"
        else:
            label = "IMPROVEMENT/change (commit baseline.json in this PR)"
        return [f"{label}: {n}: baseline {exp} -> now {cur}"]

    def mark(self, st: dict) -> dict:
        return {**st, "run": "diverge"}

    def line(self, n: str, row: dict) -> str:
        r = row["run"]
        extra = r.get("detail", "")[:70] if r["status"] != "pass" else ""
        return "  [%-12s] %-32s %3d/%-3d %s" % (r["status"], n, r["matched"], r["total"], extra)

    def counts(self, rows: dict) -> dict:
        c = {"run": {s: 0 for s in self.STATUSES}}
        for r in rows.values():
            c["run"][r["run"]["status"]] += 1
        c["checks"] = {"matched": sum(r["run"]["matched"] for r in rows.values()),
                       "total": sum(r["run"]["total"] for r in rows.values())}
        return c

    def summary(self, rows: dict, counts: dict) -> None:
        print(f"\nHEADLINE: {counts['run']['pass']}/{len(rows)} testlets pass; "
              f"per-check {counts['checks']['matched']}/{counts['checks']['total']}")

    def extra_checks(self, baseline: dict, rows: dict) -> list[str]:
        """The 13 full-surface boundary rows (E7 sub-part 5) + the pragma inventory (A.11a)."""
        probs = []
        bounds = baseline.get("boundaries", [])
        if len(bounds) != 13:
            probs.append(f"boundary rows: expected the 13 full-surface dispositions, found {len(bounds)}")
        else:
            for b in bounds:
                r = rows.get(b["name"], {}).get("run")
                if r and r["status"] == "oracle_error":
                    continue  # unscored: compare() reports it as ORACLE ERROR (exit 3), not a move
                if b.get("runner") == "this-gate" and r and \
                        (r["status"], r["matched"], r["total"]) != (b["verdict"], b["matched"], b["total"]):
                    probs.append(f"BOUNDARY moved: {b['name']}: pinned ({b['verdict']},{b['matched']},"
                                 f"{b['total']}) -> now ({r['status']},{r['matched']},{r['total']})")
        return probs

    def baseline_extra(self, baseline: dict, rows: dict) -> dict:
        return {"boundaries": baseline.get("boundaries", [])}


SCORERS = {"stdout": StdoutScorer, "autotester": AutotesterScorer}

# ---------------------------------------------------------------------------------------------
# pragma inventory (A.11a) — machine-derived: live `__pragma__(...)` calls by SCOPE (AST walk) and
# Transcrypt comment-form pragmas (tokenize walk). Never hand-counted (plan r2 §1.1, r1 S1).
# ---------------------------------------------------------------------------------------------
_COMMENT_PRAGMA = re.compile(r"#\s*__pragma__\s*\(\s*['\"](\w+)['\"]")


def pragma_inventory(text: str) -> dict[str, dict[str, int]]:
    """{scope: {kind: count}} with scope in live_module / live_function / live_class_body /
    comment (`# __pragma__('k')`) / ecom_line (`#?` executable comment) / ecom_block (`'''?`) /
    skip_comment (`#__: skip`). Lines carry no line numbers, so a harmless edit elsewhere in a
    testlet does not move it; a new/removed/re-scoped pragma does."""
    import ast
    import io
    import tokenize
    inv: dict[str, dict[str, int]] = {}

    def bump(scope: str, kind: str) -> None:
        inv.setdefault(scope, {})
        inv[scope][kind] = inv[scope].get(kind, 0) + 1

    def walk(node, scope: str) -> None:
        for ch in ast.iter_child_nodes(node):
            sub = scope
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                sub = "live_function"
            elif isinstance(ch, ast.ClassDef):
                sub = "live_class_body"
            if isinstance(ch, ast.Call) and isinstance(ch.func, ast.Name) and ch.func.id == "__pragma__":
                a0 = ch.args[0] if ch.args else None
                kind = a0.value if isinstance(a0, ast.Constant) and isinstance(a0.value, str) else "?"
                bump(scope, kind)
            walk(ch, sub)

    walk(ast.parse(text), "live_module")
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.type == tokenize.COMMENT:
            m = _COMMENT_PRAGMA.search(tok.string)
            if m:
                bump("comment", m.group(1))
            elif tok.string.startswith("#?"):
                bump("ecom_line", "#?")
            elif tok.string.replace(" ", "").startswith("#__:skip"):
                bump("skip_comment", "#__: skip")
        elif tok.type == tokenize.STRING and tok.string.startswith("'''?"):
            bump("ecom_block", "'''?")
    return inv


# ---------------------------------------------------------------------------------------------
# triage (exact Programs-cell matcher, p2w S-a) + the CLOSED boundary-class registry (r1 B1)
# ---------------------------------------------------------------------------------------------
_BOUNDARY = re.compile(r"\bboundary:[\w-]+")
_REGISTRY_HEADING = "## boundary classes"


def _cells(line: str) -> list[str] | None:
    s = line.strip()
    if not s.startswith("|"):
        return None
    cells = [c.strip() for c in s.strip("|").split("|")]
    return cells if len(cells) >= 2 else None


def _programs_cell(cells: list[str]) -> set[str]:
    return {p.strip() for p in cells[-1].split(",") if p.strip()}


def _sections(text: str):
    """Yield (in_registry, line): the registry is the table under the `## Boundary classes` heading."""
    reg = False
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            reg = line.strip().lower().startswith(_REGISTRY_HEADING)
        yield reg, line


def boundary_registry(text: str) -> set[str]:
    return {c[0] for reg, line in _sections(text)
            if reg and (c := _cells(line)) and re.fullmatch(r"boundary:[\w-]+", c[0])}


def triage_rows(text: str) -> list[list[str]]:
    return [c for reg, line in _sections(text) if not reg and (c := _cells(line))]


def triaged_names(text: str) -> tuple[set[str], dict[str, set[str]]]:
    """(names under an `#N` Issue cell, {name: boundary classes of its boundary-only rows}). ONLY
    the Programs cell (last) counts, split on `,`, exact names — a mention elsewhere never counts."""
    issue: set[str] = set()
    boundary: dict[str, set[str]] = {}
    for c in triage_rows(text):
        if re.search(r"#\d+", c[-2]):
            issue |= _programs_cell(c)
        elif (m := _BOUNDARY.search(c[-2])):
            for n in _programs_cell(c):
                boundary.setdefault(n, set()).add(m.group(0))
    return issue, boundary


def untriaged(scorer, programs: dict, text: str) -> list[str]:
    """Rows that need an `#N` (diverge/exc_msg/crash/ps_runtime) and lack one, and compile-refusal
    rows with neither an `#N` nor a REGISTERED `boundary:<class>`."""
    issue, boundary = triaged_names(text)
    reg = boundary_registry(text)
    out = []
    for n, st in programs.items():
        need = scorer.needs(st)
        if need == "issue" and n not in issue:
            out.append(n)
        elif need == "loud" and n not in issue and not (boundary.get(n, set()) & reg):
            out.append(n)
    return sorted(out)


def stale_triaged(scorer, programs: dict, text: str) -> list[str]:
    """The other side of the triage gate: every name in the Programs cell of an `#N` or `boundary:`
    row must be a baseline program that still NEEDS triage. A listed program whose baseline outcome
    needs none (it matches now), or a name that is no program of this corpus, is a stale entry."""
    issue, boundary = triaged_names(text)
    out = []
    for n in sorted(issue | set(boundary)):
        if n not in programs:
            out.append(f"STALE TRIAGE entry: {n} is named in a TRIAGE.md Programs cell but is not a "
                       f"program of this corpus's baseline (remove the name)")
        elif scorer.needs(programs[n]) is None:
            out.append(f"STALE TRIAGE entry: {n} {programs[n]} needs no triage but is still named in "
                       f"a TRIAGE.md Programs cell (remove it from the row)")
    return out


def unregistered(text: str) -> list[str]:
    reg = boundary_registry(text)
    return [f"unregistered boundary class {m.group(0)} (not in the `## Boundary classes` table) "
            f"on the row naming {sorted(_programs_cell(c))[:4]}"
            for c in triage_rows(text) if (m := _BOUNDARY.search(c[-2])) and m.group(0) not in reg]


def triage_text(corpus: Corpus, mutant: str | None) -> str:
    t = corpus.triage_path.read_text(encoding="utf-8") if corpus.triage_path.exists() else ""
    kind, _, n = (mutant or "").partition(":")
    if kind == "untriage":
        t = "\n".join(l for l in t.splitlines() if not ((c := _cells(l)) and n in _programs_cell(c)))
    elif kind == "stale":  # a planted row naming a baseline row that needs no triage (must go RED);
        # PREPENDED, so it sits outside the `## Boundary classes` registry (which is often last)
        t = f"| planted stale row: {n} was fixed but its row was kept | #999 | {n} |\n\n" + t
    elif kind == "mark":
        t += (f"\n| decoy row: {n} is mentioned here (#999), not in the Programs cell | #999 {n} "
              f"| {n}_decoy, x{n} |\n")
    elif kind in ("bmisuse", "bclass"):
        # bmisuse: park an #N-requiring row under a REGISTERED boundary class (must stay RED);
        # bclass: triage a compile-refusal row under an UNREGISTERED class (must go RED).
        cls = (sorted(boundary_registry(t)) or ["boundary:none-registered"])[0] \
            if kind == "bmisuse" else "boundary:__unregistered__"
        out = []
        for reg, l in _sections(t):
            c = _cells(l)
            if not reg and c and n in _programs_cell(c):
                c = c[:-2] + [cls, c[-1]]
                l = "| " + " | ".join(c) + " |"
            out.append(l)
        t = "\n".join(out)
    return t


# ---------------------------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    """A usage error is EXIT_USAGE ("other"), never argparse's default 2 (= ratchet RED here)."""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: error: {message}\n")


def refuse(msg: str) -> int:
    """An emit refusal (exit 4). Nothing is written."""
    print(f"EMIT REFUSED: {msg}")
    print("EVIDENCE: nothing written (exit 4)")
    return EXIT_EMIT_REFUSED


PRODUCER = "conformance-harness"
LEDGER = "examples/cloudflare-bench/bench/ablations/ledger.jsonl"
_EMIT_REFUSED_ENV = ("PYTHS_BIN", "PYTHS_RUNTIME", "HARNESS_TIMEOUT")


def _evidence():
    """tools.evidence (stdlib-only) — imported for emit mode only, so gate mode keeps no new dep."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools.evidence import core, validate, write
    return core, validate, write


def build_subject() -> tuple[Path | None, str]:
    """req 4.1 item 3b: `cargo build --release --bin pyths` from this tree; the binary is the
    artifact cargo reports (so a CARGO_TARGET_DIR is honoured), never a guessed path."""
    cmd = ["cargo", "build", "--release", "--bin", "pyths", "--message-format=json-render-diagnostics"]
    print("emit   : " + " ".join(cmd[:5]), flush=True)
    try:
        r = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=3600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"cargo build failed to run: {exc}"
    if r.returncode != 0:
        return None, f"cargo build exited {r.returncode}: {_text(r.stderr)[-600:]}"
    exe = None
    for ln in _text(r.stdout).split("\n"):
        try:
            m = json.loads(ln)
        except ValueError:
            continue
        if (m.get("reason") == "compiler-artifact" and m.get("executable")
                and (m.get("target") or {}).get("name") == "pyths"):
            exe = m["executable"]
    if not exe or not Path(exe).is_file():
        return None, "cargo build reported no pyths executable"
    return Path(exe).resolve(), ""


def private_subject(built: Path) -> tuple[Path | None, str]:
    """r1-codex B1: the subject of an emit run is a PRIVATE COPY of the binary cargo built, in a fresh
    owner-only directory; it is the only file ever executed as the subject (`SubjectRun.argv`, every
    spawn, the stamp, the sha256 all name it). A shared cargo target can be rewritten by another
    worktree mid-run and restored before emission; the copy cannot. The copy is re-read against the
    build output right after copying, so it is the file cargo produced, not a torn or swapped one."""
    import shutil
    dst = private_dir("pyths_subject_") / _EXE
    try:
        shutil.copyfile(built, dst)
        os.chmod(dst, 0o700)
        same = sha(dst.read_bytes()) == sha(Path(built).read_bytes())
    except OSError as exc:
        return None, f"cannot copy the built binary {built} into a private directory: {exc}"
    if not same:
        return None, f"the build output {built} changed while it was copied (a shared target dir?)"
    return dst, ""


def private_runtime() -> Path:
    """r1-codex B1, the runtime arm of the same class: the compiled arms import the runtime by PATH,
    so in emit mode they import a PRIVATE COPY of this tree's runtime package (the subject binary's
    own runtime: check_subject then proves every file of the copy is embedded verbatim in the bound
    private binary), never the mutable working tree."""
    import shutil
    dst = private_dir("pyths_runtime_") / "runtime"
    shutil.copytree(ROOT / "runtime", dst, ignore=shutil.ignore_patterns("node_modules"))
    return (dst / "src" / "index.js").resolve()


def issues_by_program(ttext: str) -> dict[str, list[str]]:
    """The sorted `#N` set of every TRIAGE.md row whose Programs cell names a program."""
    out: dict[str, set[str]] = {}
    for cells in triage_rows(ttext):
        nums = re.findall(r"#\d+", cells[-2])
        if nums:
            for n in _programs_cell(cells):
                out.setdefault(n, set()).update(nums)
    return {n: sorted(v) for n, v in out.items()}


def authorship(manifest: dict) -> dict:
    """req 7: {external, <MANIFEST upstream repo>#<path>, <SPDX>, upstream_commit}. The SPDX
    expression is the licence text before any parenthetical note (Nuitka: `Apache-2.0 (whole tree
    at the pin; ...)` -> `Apache-2.0`); a multi-path upstream joins its paths with `,`."""
    up = manifest["upstream"]
    # drop a trailing parenthetical note FIRST (the autotester's "(ported: import-strip edits, see
    # each header)" holds a comma that is not a path separator)
    path = re.sub(r"\s*\(.*\)\s*$", "", up.get("path", ""), flags=re.S)
    paths = [t.strip().split()[0] for t in path.split(",") if t.strip()]
    return {"kind": "external", "source": up["repo"] + ("#" + ",".join(paths) if paths else ""),
            "license": up["license"].split(" (", 1)[0].strip(), "upstream_commit": up["commit"]}


LOUD_STATUSES = ("crash", "exc_msg", "ps_runtime")


def build_records(c: Corpus, sc, rows: dict, names: dict, stamp: dict, oracle: tuple[str, str],
                  probe: dict, reg, migrated: dict | None) -> list[dict]:
    """req 7: per registered path, one finding per diverging program, then the summary."""
    core, validate, write = _evidence()
    commit = stamp["commit"]
    version, release = write.derive_identity(ROOT, stamp["version"], commit)
    impl = {"name": "pythscribe", "version": version}
    auth = authorship(c.manifest)
    issues = issues_by_program(triage_text(c, None))
    status = {n: sc.status(r) for n, r in rows.items()}
    ref = {"artifact": f"tests/conformance/{c.name}/baseline.json",
           "command": f"python tests/conformance/harness.py {c.name}", "ledger": None}
    common = {"producer": PRODUCER, "producer_version": commit, "binding_strength": "tested",
              "authorship": auth, "oracle": {"name": oracle[0], "version": oracle[1]},
              "derivation": "oracle", "class": "deterministic", "raw_ref": ref}
    out: list[dict] = []
    for path in sc.paths:
        claim = reg.producers[PRODUCER]["paths"][path]["claims"][0]
        finds = []
        for n in sorted(rows):
            st = status[n][path]
            kind = validate.HARNESS_STATUS.get(st)   # the ONE status table decides which rows are findings
            if kind not in ("diverges_silent", "diverges_loud"):
                continue
            detail = {"harness_status": st, "issues": issues.get(n, [])}
            if c.cfg["scorer"] == "autotester":
                detail["checks_matched"] = status[n]["matched"]
                detail["checks_total"] = status[n]["total"]
            finds.append(write.finalize({
                **common, "record_kind": "finding", "path": path, "claim": claim,
                "subject": {"kind": "program", "id": f"{c.name}/{n}",
                            "content_sha256": c.manifest["programs"][c.rel(names[n])],
                            "implementation": impl, "subject_commit": commit, "release": release},
                "verdict": "diverges", "divergence": "loud" if kind == "diverges_loud" else "silent",
                "detail": detail}))
        counts, rawc, bad = validate.baseline_tally({"programs": status}, path)
        if bad:
            raise ValueError("; ".join(bad))
        silent, loud = counts["diverges_silent"], counts["diverges_loud"]
        detail = {"status_counts": {k: v for k, v in sorted(rawc.items()) if v},
                  "oracle_build": probe["build"], "oracle_env": oracle_env()}
        if migrated is not None:
            detail["migrated_from"] = migrated[path]
        summary = write.finalize({
            **common, "record_kind": "summary", "path": path, "claim": claim,
            "subject": {"kind": "corpus", "id": c.name, "implementation": impl,
                        "subject_commit": commit, "release": release},
            "verdict": "diverges" if silent + loud else "match",
            "divergence": "silent" if silent else ("loud" if loud else None),
            "counts": {k: counts[k] for k in ("n", "match", "refused", "diverges_silent",
                                              "diverges_loud", "inconclusive")},
            "findings": sorted(f["record_id"] for f in finds), "detail": detail})
        out += finds + [summary]
    if write.cutover_at_head(ROOT):
        return v2_drafts(c, out, probe, oracle)
    return out


def node_version() -> str:
    """The JS engine that ran the `js` path (scope.platform.js_engine): `node --version`, or UNKNOWN."""
    try:
        r = subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=30)
        v = r.stdout.strip()
        return v if r.returncode == 0 and v else "UNKNOWN"
    except (OSError, subprocess.TimeoutExpired):
        return "UNKNOWN"


def v2_drafts(c: Corpus, recs: list[dict], probe: dict, oracle: tuple[str, str]) -> list[dict]:
    """Schema v2 (spec 19-11-26): the same records as v2 drafts the writer finalises -- kind DIFFERENTIAL_TEST,
    the scope this run recorded (OS, architecture, node version, the spawner's memory and output limits), the
    registered assumption set, a `reproducer` per diverging finding citing the baseline the run's ratchet
    compared equal (its committed bytes' digest), and the reproducibility key. Severity, origin, ids and the
    closure are the writer's (derived, never typed here); a summary names its findings by batch position."""
    import hashlib
    import platform
    from tools.evidence import v2
    man_rel = f"tests/conformance/{c.name}/MANIFEST.json"
    man_digest = hashlib.sha256((ROOT / man_rel).read_bytes()).hexdigest()
    base_digest = hashlib.sha256(c.baseline_path.read_bytes()).hexdigest()
    lock = ROOT / "Cargo.lock"
    deps = hashlib.sha256(lock.read_bytes()).hexdigest() if lock.exists() else v2.UNKNOWN
    node = node_version()
    plat = {"os": platform.system().lower() or v2.UNKNOWN, "arch": platform.machine() or v2.UNKNOWN,
            "js_engine": f"node {node}" if node != v2.UNKNOWN else v2.UNKNOWN,
            "oracle_build": probe.get("build") or v2.UNKNOWN}
    limits = {"memory_bytes": spawn.MEM_LIMIT, "output_bytes": spawn.OUT_LIMIT, "repetitions": 1}
    timeout = c.cfg.get("timeout")
    n_programs = len(c.manifest["programs"])
    ids, out = {}, []
    for r in recs:
        d = {k: v for k, v in r.items() if k not in ("record_id", "schema_version", "record_hash", "prev_hash")}
        finding = d["record_kind"] == "finding"
        subj = ({"path": v2.UNKNOWN, "sha256": d["subject"]["content_sha256"]} if finding else
                {"count": n_programs, "digest": man_digest, "ref": man_rel})
        if finding:
            prog = d["subject"]["id"].split("/", 1)[1]
            key = [k for k in c.manifest["programs"] if k == prog or k.rsplit(".", 1)[0] == prog]
            subj["path"] = key[0] if len(key) == 1 else v2.UNKNOWN
        sc = {"subjects": subj, "constructs": v2.NA, "space": v2.NA, "model": v2.NA, "sample": v2.NA,
              "inputs": {"count": 1 if finding else n_programs, "limits": dict(limits), "set": "subjects",
                         "time_limit": timeout if isinstance(timeout, int) else v2.UNKNOWN},
              "assumptions": [], "platform": dict(plat), "external": [],
              "versions": {"analyser": d["producer_version"], "dependencies": sorted(
                  [f"node@{node}", f"{oracle[0]}@{oracle[1]}"]), "oracle": d["oracle"],
                  "subject_build": {"implementation": d["subject"]["implementation"],
                                    "subject_commit": d["subject"]["subject_commit"]}},
              "oracle_statement": v2.oracle_statement(d["oracle"])}
        config = hashlib.sha256(json.dumps({"corpus": c.name, "path": d["path"], "kind": d["record_kind"],
                                            "flags": " ".join(ORACLE_FLAGS), "timeout": timeout,
                                            "limits": limits}, sort_keys=True).encode()).hexdigest()
        d.update({"evidence_kind": "DIFFERENTIAL_TEST", "scope": sc,
                  "repro": {"source": {"commit": d["subject"]["subject_commit"],
                                       "digest": subj["sha256"] if finding else man_digest},
                            "dependencies": deps, "configuration": config},
                  "provenance": [{"ref": PRODUCER, "source": "tool"}], "establishes": [], "guarantee": None,
                  "establishing": []})
        if finding and d["verdict"] == "diverges":
            d["establishing"] = [{"form": "reproducer", "produced_by": "self", "ref": {
                "command": d["raw_ref"]["command"], "input": {"path": subj["path"], "sha256": subj["sha256"]},
                "result": {"artifact": d["raw_ref"]["artifact"], "artifact_sha256": base_digest,
                           "commit": d["producer_version"], "status": d["detail"]["harness_status"]}}}]
        if not finding:
            d["findings"] = sorted(f"@{ids[f]}" for f in d.get("findings", []))
        ids[r["record_id"]] = len(out)
        out.append(d)
    return out


def oracle_env(environ=None) -> dict:
    """r1-opus SF1: the part of every oracle program process's environment that is NOT fixed by the
    harness code at producer_version and that the attestation does not cover (it attests WHICH
    interpreter ran, not how it was started): whether the caller's PYTHONPATH was unset, empty or
    set (its value is a local path: not recorded; an empty one is transparent since SF1, a set one
    is an input to the oracle), and the NAMES of the other inherited PYTHON* variables. The
    interpreter flags are the harness's own (ORACLE_FLAGS, ORACLE_FIXED_ENV), recorded verbatim."""
    env = os.environ if environ is None else environ
    pp = env.get("PYTHONPATH")
    inherited = sorted(k for k in env if k.upper().startswith("PYTHON") and k.upper() != "PYTHONPATH"
                       and k.upper() not in ORACLE_FIXED_ENV and k.upper() not in ORACLE_DROPPED_ENV)
    return {"flags": " ".join(ORACLE_FLAGS),
            "fixed_env": " ".join(f"{k}={v}" for k, v in sorted(ORACLE_FIXED_ENV.items())),
            "pythonpath": "unset" if pp is None else ("empty" if pp == "" else "set"),
            "inherited_python_vars": inherited}


def migration_rows(c: Corpus, sc, rev: str) -> tuple[dict | None, str]:
    """The deleted `external-corpus-<corpus>` ledger rows at <rev>, one per registered path."""
    core, _, _ = _evidence()
    try:
        raw = core.show_bytes(ROOT, rev, LEDGER)
    except Exception as exc:  # noqa: BLE001 - any git failure is a refusal
        return None, f"--migrate-from {rev}: cannot read {LEDGER} ({exc})"
    if raw is None:
        return None, f"--migrate-from {rev}: {LEDGER} is absent at that revision"
    rows: dict[str, list[dict]] = {}
    for ln in raw.decode("utf-8").splitlines():
        if not ln.strip():
            continue
        r = json.loads(ln)
        if r.get("exp_id") == f"external-corpus-{c.name}":
            rows.setdefault(r.get("condition"), []).append(r)
    if sorted(rows) != sorted(sc.paths) or any(len(v) != 1 for v in rows.values()):
        return None, (f"--migrate-from {rev}: need exactly one external-corpus-{c.name} row per path "
                      f"{sorted(sc.paths)}, found {{{', '.join(f'{k}: {len(v)}' for k, v in sorted(rows.items(), key=str))}}}")
    return {p: v[0] for p, v in rows.items()}, ""


def m1_errors(row: dict, rec: dict) -> list[str]:
    """Validation M1: the emitted summary's counts + status_counts equal the deleted ledger row's."""
    m, cnt = row["metric"], rec["counts"]
    want = {"match": m["match"], "refused": m["refused"], "diverges_silent": m["diverge_silent"],
            "diverges_loud": m["diverge_loud"], "n": row["n"]}
    got = {k: cnt[k] for k in want}
    errs = [] if got == want else [f"counts {got} != ledger row {want}"]
    if rec["detail"]["status_counts"] != {k: v for k, v in m["status_counts"].items() if v}:
        errs.append(f"status_counts {rec['detail']['status_counts']} != ledger row {m['status_counts']}")
    return errs


def migrated_from(row: dict) -> dict:
    """The old row's CLAIMS, verbatim (never asserted as verified; req 7 r1 S6)."""
    ax = row["axis"]
    return {"exp_id": row["exp_id"], "date": row["date"], "harness_commit": ax["harness_commit"],
            "subject_commit": ax["subject_commit"], "subject_label": ax["subject"]}


def main(argv=None) -> int:
    try:
        return _main(argv)
    finally:
        cleanup_private_dirs()


def _main(argv=None) -> int:
    # allow_abbrev=False (opus r5 S-3, #482): `--on` must never expand to `--only` -- the release registry's
    # exact-token FORBID (`--only` narrows the gate) would be evaded by an abbreviation
    ap = _Parser(allow_abbrev=False)
    ap.add_argument("corpus")
    ap.add_argument("--capture", action="store_true", help="(re)write baseline.json")
    ap.add_argument("--write-expected", action="store_true", help="(p2w) (re)write expected/*.out")
    ap.add_argument("--checklist", action="store_true", help="unscored run (no ratchet/triage)")
    ap.add_argument("--only", nargs="+", default=None)
    ap.add_argument("--mutant", default=None, help="kind:<name> negative control (see docstring)")
    ap.add_argument("--json", default=None, help="write the full per-program result here")
    ap.add_argument("--emit-evidence", action="store_true",
                    help="after a GREEN ratchet, append the evidence records (req 7)")
    ap.add_argument("--migrate-from", default=None, metavar="REV",
                    help="(with --emit-evidence) the one-time ledger migration: copy the deleted "
                         "external-corpus rows at REV into detail.migrated_from (M1-checked)")
    args = ap.parse_args(argv)
    if args.emit_evidence and (args.capture or args.write_expected or args.checklist or args.only
                               or args.json):
        ap.error("--emit-evidence runs the whole corpus as a gate: it excludes --capture, "
                 "--write-expected, --checklist, --only and --json")
    if args.migrate_from and not args.emit_evidence:
        ap.error("--migrate-from needs --emit-evidence")
    try:  # r1-opus nit f: a malformed HARNESS_JOBS is a usage error (64) before any build/program,
        spawn.jobs()  # never a ValueError crash at pool time
    except ValueError as exc:
        ap.error(str(exc))
    try:  # program output is arbitrary Unicode; never die on a console codepage
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    if args.emit_evidence:  # r1-codex SF4: BEFORE Corpus() parses HARNESS_TIMEOUT (a bad value
        for var in _EMIT_REFUSED_ENV:  # must be refusal 4, not a ValueError crash)
            if os.environ.get(var):
                return refuse(f"{var} is set; in emit mode the subject is this tree's cargo build + "
                              f"runtime/src and the per-program timeout is corpus.json's (req 4.1 item 3a)")
    c = Corpus(args.corpus)
    sc = c.scorer
    sc.keep_py_out = bool(args.write_expected)  # the only consumer of the full text
    global PYTHS, PYTHS_FROM, RUNTIME_INDEX

    # ---- emit mode: every refusal that needs no program run comes FIRST (precedence 4 > 2 > 3) ----
    reg = run_subject = None
    if args.emit_evidence:
        core, _, write = _evidence()
        try:
            reg = core.load_registry(ROOT)
        except (core.RegistryError, OSError, ValueError) as exc:
            return refuse(f"registry: {exc}")
        subj = {s["id"]: s["paths"] for s in reg.producers.get(PRODUCER, {}).get("subjects", [])}
        if c.checklist or sorted(subj.get(c.name, [])) != sorted(sc.paths):
            return refuse(f"corpus {c.name} is not registered for {PRODUCER} with paths "
                          f"{sorted(sc.paths)} in {core.REGISTRY} (registered: {subj.get(c.name)})")
        errs = write.tree_clean(ROOT)
        if errs:
            return refuse(errs[0])
    try:
        probe = probe_oracle(ORACLE)
        oracle = oracle_identity(probe)
    except ProbeFailed as exc:
        if exc.kind == "spawn":
            print(f"{ORACLE_ERROR_PREFIX} {exc}")
            return EXIT_ORACLE_ERROR
        if args.emit_evidence:
            return refuse(str(exc))
        print(f"SETUP ERROR: {exc}")
        return EXIT_SETUP
    if args.emit_evidence:
        if {"name": oracle[0], "version": oracle[1]} not in reg.producers[PRODUCER]["oracles"]:
            return refuse(f"oracle {oracle[0]} {oracle[1]} not registered for {PRODUCER}")
    elif oracle[0] != "CPython" or probe["version_info"][:2] != [3, 14]:
        print(f"SETUP ERROR: oracle {' '.join(ORACLE)} must be CPython 3.14 (got {oracle[1]})")
        return EXIT_SETUP
    oracle_from = " ".join(ORACLE)
    pin_oracle(probe)
    over = f"Python {oracle[1]}"
    migrated_rows = None
    if args.emit_evidence:
        if args.migrate_from:
            migrated_rows, why = migration_rows(c, sc, args.migrate_from)
            if migrated_rows is None:
                return refuse(why)
        built, why = build_subject()
        if built is None:
            print("SETUP ERROR: " + why)
            return EXIT_SETUP
        binary, why = private_subject(built)  # r1-codex B1: execute ONLY a private copy
        if binary is None:
            return refuse(why)
        PYTHS, PYTHS_FROM = binary, f"private copy of {built} (cargo build --release, emit mode)"
        RUNTIME_INDEX = private_runtime()  # verified embedded in the private binary (check_subject)
        # req 4.1 item 3c: bound BEFORE the first spawn of the subject (head_at_start + sha256)
        run_subject = write.SubjectRun.start(binary, ROOT, mutant=args.mutant)
        try:
            stamp = write.build_info([str(binary)])
        except write.WriteRefused as exc:
            return refuse(str(exc))
        if stamp["commit"] == "unknown" or stamp["dirty"] is not False \
                or stamp["commit"] != run_subject.head_at_start:
            return refuse(f"stamp: the built binary is {stamp['commit'][:12]} dirty={stamp['dirty']}, "
                          f"HEAD is {run_subject.head_at_start[:12]} (commit first)")
        print(f"emit   : head_at_start {run_subject.head_at_start} binary sha256 "
              f"{run_subject.binary_sha256}")

    if not PYTHS.exists():
        print(f"SUBJECT ERROR: pyths binary not found at {PYTHS} (from {PYTHS_FROM}) — build it or "
              "set PYTHS_BIN")
        return EXIT_SETUP
    _, ver, _ = run([str(PYTHS), "--version"])
    err = None if c.cfg["scorer"] == "autotester" else check_subject()
    if err:
        print("SUBJECT ERROR: " + err)
        return EXIT_SETUP
    print(f"corpus : {c.name} ({c.cfg.get('upstream', {}).get('repo', '')} "
          f"@ {c.manifest.get('upstream', {}).get('commit', '')[:12]})")
    print(f"subject: {ver.strip()} ({PYTHS}; from {PYTHS_FROM}; sha256 {sha(PYTHS.read_bytes())})")
    if c.cfg["scorer"] == "autotester":
        print("runtime: the subject binary's EMBEDDED runtime (`pyths run`)")
    else:
        print(f"runtime: {RUNTIME_INDEX} (version {_runtime_version(RUNTIME_INDEX)}; tree sha256 "
              f"{_runtime_tree_sha(RUNTIME_INDEX)})")
    print(f"oracle : {oracle[0]} {oracle[1]} (build {probe['build']}; probed from {oracle_from}; "
          f"pinned executable {probe['executable']})")

    manifest = c.manifest
    baseline = (json.loads(c.baseline_path.read_text(encoding="utf-8"))
                if c.baseline_path.exists() else {"programs": {}})
    base_rows = baseline.get("programs", {})
    all_files = c.files()
    names = {c.pname(f): f for f in all_files}
    targets = [f for f in all_files if not args.only or c.pname(f) in args.only]
    kind, _, mname = (args.mutant or "").partition(":")
    if args.mutant:  # an unknown or unused mutant is an error, never silently ignored
        sel = {c.pname(f) for f in targets}
        usable = {"perturb": sel, "drop": sel, "edit": sel,
                  "tamper": set(names) | set(c.extras), "shrink": set(names),
                  "untriage": {n for n, st in base_rows.items() if sc.needs(st)},
                  "mark": {n for n, st in base_rows.items() if not sc.needs(st)},
                  "stale": {n for n, st in base_rows.items() if not sc.needs(st)},
                  "unlicensed": set(names) if c.cfg.get("license_header") else set(),
                  "normal": set(N.RULES),
                  "pragma": sel if c.cfg["scorer"] == "autotester" else set(),
                  "honour": sel if c.cfg["scorer"] == "autotester" else set(),
                  "bmisuse": {n for n, st in base_rows.items() if sc.needs(st) == "issue"},
                  "bclass": {n for n, st in base_rows.items() if sc.needs(st) == "loud"},
                  "exclude": set(names) if not c.cfg.get("self_pinned") else set(),
                  "vanish": set(names) if not c.cfg.get("self_pinned") else set(),
                  "noexc": sel if getattr(sc, "score_exc", False) else set(),
                  "excmsg": sel if getattr(sc, "score_exc", False) else set(),
                  "assertfail": sel if c.cfg["scorer"] == "stdout" else set()}
        if kind not in MUTANTS or mname not in usable.get(kind, set()):
            ap.error(f"--mutant {args.mutant!r} is unknown or would be unused (kinds: {MUTANTS}; "
                     "perturb/drop/edit/pragma/honour/noexc/excmsg/assertfail need a selected "
                     "program, untriage/bmisuse a baseline row needing triage (bmisuse: an #N row, "
                     "bclass: a compile-refusal row), mark/stale one needing none, tamper a program or "
                     "pinned extra, exclude a vendored program)")
    if kind == "normal":
        N.DISABLED.add(mname)

    # ---- harness integrity -------------------------------------------------------------------
    problems: list[str] = []
    files = [f for f in all_files if args.mutant not in (f"shrink:{c.pname(f)}",
                                                         f"exclude:{c.pname(f)}",
                                                         f"vanish:{c.pname(f)}")]
    pins = dict(manifest["programs"])
    excluded = dict(manifest.get("excluded", {}))
    if kind == "exclude":  # a CONSISTENT re-exclusion: moved in the MANIFEST and gone from disk
        rel_m = c.rel(names[mname])
        excluded[rel_m] = {"code": "oracle_fails", "evidence": {"mutant": True}}
        pins.pop(rel_m, None)
    if kind == "vanish":  # r2 B7: a fully self-consistent silent re-vendor (MANIFEST + disk +
        # baseline + expected_count all agree) — ONLY the upstream_selected invariant can catch it
        pins.pop(c.rel(names[mname]), None)
        c.expected_count -= 1
        base_rows = {n: st for n, st in base_rows.items() if n != mname}
    if not c.cfg.get("self_pinned"):  # r1 S6: the exclusion list is pinned by a count invariant
        up = manifest.get("upstream_selected")
        if not isinstance(up, int) or up != len(pins) + len(excluded) or set(pins) & set(excluded):
            problems.append(f"INTEGRITY: MANIFEST upstream_selected={up!r} != vendored {len(pins)} + "
                            f"excluded {len(excluded)} (or a name is both vendored and excluded)")
        for rel_x, why in excluded.items():
            if not (isinstance(why, dict) and why.get("code") in EXCLUSION_CODES
                    and isinstance(why.get("evidence"), dict)):
                problems.append(f"INTEGRITY: exclusion {rel_x} lacks an enum code + evidence: {why!r}")
    if len(files) != c.expected_count or len(pins) != c.expected_count:
        problems.append(f"INTEGRITY: {len(files)} programs on disk, {len(pins)} in MANIFEST, "
                        f"expected {c.expected_count}")
    if {c.rel(f) for f in files} != set(pins):
        problems.append("INTEGRITY: on-disk program names != MANIFEST names "
                        f"{sorted({c.rel(f) for f in files} ^ set(pins))[:5]}")
    body: dict[str, bytes] = {}
    for f in files:
        b = load(f, c.pname(f), args.mutant, c)
        body[c.pname(f)] = b
        try:
            b.decode("utf-8")
        except UnicodeDecodeError as exc:  # N2: never feed a replace-decoded (corrupted) program
            problems.append(f"INTEGRITY: {c.rel(f)} is not strict UTF-8 ({exc})")
        if pins.get(c.rel(f)) != sha(b):
            problems.append(f"INTEGRITY: {c.rel(f)} differs from the pinned upstream sha256")
        hdr = c.cfg.get("license_header")
        if hdr and hdr.encode() not in b:
            problems.append(f"INTEGRITY: {c.rel(f)} lacks the upstream licence header {hdr!r}")
    extras: dict[str, bytes] = {}
    for ident, p in c.extras.items():
        b = load(p, ident, args.mutant, c)
        extras[ident] = b
        rel = p.relative_to(c.dir).as_posix()
        if manifest["pinned"][rel] != sha(b):
            what = "LICENSE" if ident == "LICENSE" else rel
            problems.append(f"INTEGRITY: {what} differs from the verbatim upstream text"
                            if ident in ("LICENSE", "NOTICE") else
                            f"INTEGRITY: pinned support file {what} differs from its sha256")
    if c.cfg["scorer"] == "autotester":  # A.11a: the pragma inventory is pinned + reviewed
        inv_path = c.dir / "pragma_inventory.json"
        pinned_inv = json.loads(inv_path.read_text(encoding="utf-8"))
        live_inv = {}
        for n, b in sorted(body.items()):
            try:
                live_inv[n] = pragma_inventory(b.decode("utf-8", "replace"))
            except SyntaxError as exc:
                problems.append(f"PRAGMA inventory: {n} does not parse ({exc})")
        live_inv = {n: v for n, v in live_inv.items() if v}
        for n in sorted(set(live_inv) | set(pinned_inv)):
            if live_inv.get(n) != pinned_inv.get(n):
                problems.append(f"PRAGMA inventory drift: {n}: pinned {pinned_inv.get(n)} -> now "
                                f"{live_inv.get(n)} (re-audit PRAGMA_AUDIT.md)")

    targets = [f for f in targets if f in files]
    run_set = [f for f in targets if not (kind == "drop" and c.pname(f) == mname)]
    jobs = spawn.jobs()  # <= spawn.MAX_JOBS (4) programs at once

    def evaluate(f: Path) -> dict:
        n = c.pname(f)
        text = body[n].decode("utf-8", errors="replace")
        src = sc.build(n, text, extras)
        if args.mutant == f"edit:{n}":  # a harness-side edit AFTER the pinned load()
            src += "\n# <<harness-mutant: harness-side edit>>\n"
        row = sc.evaluate(n, src, work, extras, args.mutant)
        # the pin binds what runs: the arms received builder(pinned bytes), byte-for-byte
        row["_body_sha"] = sha(body[n])
        row["_src_ok"] = sha(src.encode("utf-8")) == sha(sc.build(n, text, extras).encode("utf-8"))
        return row

    with tempfile.TemporaryDirectory(prefix="corpus_harness_") as d:
        work = Path(d).resolve()
        (work / "run_program.mjs").write_text(  # written once, pre-pool
            RUNNER.replace("__RUNTIME__", json.dumps(RUNTIME_INDEX.as_uri())), encoding="utf-8")
        with ThreadPoolExecutor(jobs) as ex:
            rows = dict(zip([c.pname(f) for f in run_set], ex.map(evaluate, run_set)))
    if len(rows) != len(targets) or not targets:
        problems.append(f"INTEGRITY: selected={len(targets)} executed={len(rows)} (a program was "
                        "silently dropped)")
    for n, r in sorted(rows.items()):
        if r["_body_sha"] != pins.get(c.rel(names[n])) or not r["_src_ok"]:
            problems.append(f"INTEGRITY: {n} arm source != pinned sha256")
    if kind in RUN_MUTANTS and not rows.get(mname, {}).get("_mutated") and not any(
            v.get("status") == "oracle_error" for v in rows.get(mname, {}).values() if isinstance(v, dict)):
        # (an oracle_error row never reaches the subject either: that is exit 3 below, not usage)
        print(f"--mutant {args.mutant}: {mname} never reached the subject run phase; mutant unused")
        return EXIT_USAGE

    for n, r in sorted(rows.items()):
        print(sc.line(n, r))
    counts = sc.counts(rows)
    sc.summary(rows, counts)
    exp_dir = c.cfg.get("expected_dir")
    if exp_dir:
        drift = sorted(n for n, r in rows.items() if "_py_sha" in r
                       and (c.dir / exp_dir / f"{n}.out").exists()
                       and sha((c.dir / exp_dir / f"{n}.out").read_text(encoding="utf-8")
                               .encode("utf-8")) != r["_py_sha"])
        if drift:
            print(f"oracle_drift (live CPython != {exp_dir}/, recorded not scored): {drift}")

    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=2, default=str), encoding="utf-8")
    if args.write_expected:
        if not exp_dir or args.mutant:
            sys.exit("--write-expected needs a corpus with expected_dir and no --mutant; refusing")
        for n, r in rows.items():
            if "_py_out" in r:
                (c.dir / exp_dir / f"{n}.out").write_text(r["_py_out"], encoding="utf-8", newline="\n")
        print(f"{exp_dir}/ written ({len(rows)} files)")
    if args.checklist or c.checklist:
        if problems:
            print("\nINTEGRITY: FAIL")
            for p in problems:
                print("  - " + p)
            return EXIT_RATCHET_RED
        print("CHECKLIST run (unscored: no ratchet, no triage gate)")
        return 0

    status = {n: sc.status(r) for n, r in rows.items()}
    if args.capture:
        if args.only or args.mutant or problems:
            sys.exit("--capture needs a full, clean, integrity-green run; refusing\n  - "
                     + "\n  - ".join(problems))
        bad = sorted(n for n, st in status.items() if "oracle_error" in st.values())
        if bad:
            sys.exit(f"--capture refuses oracle_error rows (never baseline an unscored program): {bad}")
        att = attestation_problems(rows)
        if att:  # r1-codex B2: never baseline results of an oracle process that is not the pinned one
            sys.exit("--capture refuses an unattested oracle:\n  - " + "\n  - ".join(att[:10]))
        missing = untriaged(sc, status, triage_text(c, None))
        if missing or unregistered(triage_text(c, None)):
            sys.exit(f"--capture refuses non-match rows with no valid TRIAGE.md row: {missing} "
                     f"{unregistered(triage_text(c, None))}")
        stale = stale_triaged(sc, status, triage_text(c, None))
        if stale:  # the other side: a now-fixed program's TRIAGE row goes in the same PR
            sys.exit("--capture refuses stale TRIAGE.md entries:\n  - " + "\n  - ".join(stale))
        out = {"subject": ver.strip(), "oracle": over.strip(), "upstream": manifest.get("upstream"),
               "counts": counts, **sc.baseline_extra(baseline, rows),
               "programs": {n: status[n] for n in sorted(status)}}
        c.baseline_path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n",
                                   encoding="utf-8")
        print(f"baseline captured -> {c.baseline_path}")
        return 0

    # ---- two-sided ratchet --------------------------------------------------------------------
    base = {n: dict(st) for n, st in base_rows.items()}
    if kind == "mark":
        base[mname] = sc.mark(base[mname])
    ttext = triage_text(c, args.mutant)
    for n in untriaged(sc, base, ttext):
        problems.append(f"UNTRIAGED known-RED: {n} {base[n]} has no TRIAGE.md table row with an "
                        f"#issue{'' if sc.needs(base[n]) == 'issue' else ' or a registered boundary:<class>'}")
    problems += unregistered(ttext)
    problems += stale_triaged(sc, base, ttext)
    present = {c.pname(f) for f in files}
    if not args.only and set(base) != present:
        problems.append(f"program set drift vs baseline ({len(base)} rows, {len(present)} vendored)")
    for n, r in sorted(rows.items()):
        b = base.get(n)
        if b is None:
            problems.append(f"NEW program {n} not in baseline")
            continue
        problems += sc.compare(n, b, r)
    problems += sc.extra_checks(baseline, rows)
    attest = attestation_problems(rows)
    if not args.emit_evidence:
        problems += [f"{ORACLE_ERROR_PREFIX} attestation: {a}" for a in attest]
    if problems:
        print("\nRATCHET: FAIL")
        for p in problems:
            print("  - " + p)
    else:
        print(f"RATCHET: OK — {len(rows)} programs match the committed baseline exactly")
    code = ratchet_exit(problems)
    if not args.emit_evidence:
        return code
    return emit(c, sc, rows, names, code, probe, oracle, reg, run_subject, migrated_rows, attest)


def emit(c: Corpus, sc, rows: dict, names: dict, code: int, probe: dict, oracle: tuple[str, str],
         reg, run_subject, migrated_rows: dict | None, attest: list[str]) -> int:
    """Emit mode, after the run: refuse unless every oracle process attested the pinned identity
    (r1-codex B2), re-probe the pinned oracle, apply the exit precedence, and append ONLY after a
    GREEN two-sided ratchet with no oracle_error row (req 7, 8.6)."""
    _, _, write = _evidence()
    reprobe = attested = EXIT_GREEN
    # r1-codex B1 + #561: ONLY the bound private copy ever ran, by WHAT executed -- (realpath, sha256) of every
    # subject spawn, whatever its name (a same-bytes copy under another name or path is stray)
    bound = spawn.exe_identity(run_subject.binary)
    seen = spawn.subject_identities(bound)
    stray = [f"{p} (sha256 {h[:16]})" for p, h in seen if (p, h) != bound]
    if stray or not seen:
        print(f"EMIT REFUSED: subject spawns executed {stray or 'no binary'}, not the bound private "
              f"copy {run_subject.binary}")
        attested = EXIT_EMIT_REFUSED
    if attest:
        print(f"EMIT REFUSED: oracle attestation: {len(attest)} oracle process(es)/row(s) were not the "
              f"pinned interpreter {probe['executable']} (CPython {oracle[1]}):")
        for a in attest[:10]:
            print("  - " + a)
        attested = EXIT_EMIT_REFUSED
    try:  # req 4.1 item 7: the probe is repeated after the last spawn; any changed field refuses
        again = probe_oracle(ORACLE)
        if again != probe:
            changed = sorted(k for k in probe if probe[k] != again.get(k))
            print(f"EMIT REFUSED: the oracle changed between the two probes (fields {changed}: "
                  f"{[probe[k] for k in changed]} -> {[again.get(k) for k in changed]})")
            reprobe = EXIT_EMIT_REFUSED
    except ProbeFailed as exc:
        print(f"{ORACLE_ERROR_PREFIX} re-probe: {exc}")
        reprobe = EXIT_ORACLE_ERROR if exc.kind == "spawn" else EXIT_EMIT_REFUSED
    if any(v.get("status") == "oracle_error" for r in rows.values() for v in r.values()
           if isinstance(v, dict)):
        code = combine_exits(code, EXIT_ORACLE_ERROR)
    final = combine_exits(code, reprobe, attested)
    if final != EXIT_GREEN:
        why = {EXIT_RATCHET_RED: "ratchet RED", EXIT_ORACLE_ERROR: "inconclusive: oracle_error",
               EXIT_EMIT_REFUSED: "emit refused"}.get(final, "error")
        print(f"EVIDENCE: nothing written (exit {final}: {why})")
        return final
    try:
        recs = build_records(c, sc, rows, names, write.build_info([str(PYTHS)]), oracle, probe, reg,
                             None if migrated_rows is None else
                             {p: migrated_from(r) for p, r in migrated_rows.items()})
    except (write.WriteRefused, ValueError, KeyError) as exc:
        return refuse(f"cannot build the records: {exc}")
    if migrated_rows is not None:
        errs = [f"M1 {c.name} [{r['path']}]: {e}" for r in recs if r["record_kind"] == "summary"
                for e in m1_errors(migrated_rows[r["path"]], r)]
        if errs:
            return refuse("; ".join(errs) + " (the ledger row was stale against the committed "
                          "baseline: triage it, never paper over it)")
    try:
        added, skipped = write.append(recs, subject=run_subject, root=ROOT)
    except write.WriteRefused as exc:
        return refuse(str(exc))
    n_sum = sum(r["record_kind"] == "summary" for r in recs)
    if added:
        print(f"EVIDENCE: appended {len(added)} record(s) ({n_sum} summaries, {len(recs) - n_sum} "
              f"findings; {len(skipped)} already present)")
    else:
        print(f"EVIDENCE: identical re-emit, no-op ({len(skipped)} records already present)")
    return EXIT_GREEN


if __name__ == "__main__":
    raise SystemExit(main())
