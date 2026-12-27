#!/usr/bin/env python3
"""Emit-path negative controls of the conformance harness (evidence spec 25-09-26: plan 5.4,
validation C17 + C31 a/b, req 4.1 items 3 + 7, req 8.6 exit table).

Stdlib only. Runnable as a script (`release.sh` Phase 0 step 4: `$ORACLE
tests/conformance/test_emit_evidence.py`, at the clean pre-bump HEAD whose emit-path code is the
tag's) and collectable by pytest. The record path is `tools.evidence.core.EVIDENCE` (N-7). Every
control drives the SHIPPED harness (`harness.py <corpus> --emit-evidence`, a real
`cargo build --release --bin pyths`, the real writer), asserts its SPECIFIC exit code and message,
and asserts `EVIDENCE` byte-unchanged:

  PRE    `python -E -s -S -m tools.evidence.write --preflight` is GREEN (C17's precondition: the
         writer has no reason left to refuse, so a refusal below is the harness's own).
  C17    `--mutant perturb:<p> --emit-evidence` -> exit EXACTLY 2 with the ratchet's RED line and
         none of the refusal messages. Discriminators, each of which C17 must NOT accept:
         (1) the same run with PYTHS_BIN set -> 4 "refused for the wrong reason";
         (2) an oracle stub that passes the probe and then fails every program spawn -> 3
             "inconclusive: oracle_error".
         Meta-mutant: a C17 that accepts any non-zero exit accepts (1) -> the exit check is the
         load-bearing one.
  OVR    PYTHS_RUNTIME / HARNESS_TIMEOUT set -> 4 before any program runs (req 4.1 item 3a).
  C31a   a stub probe reporting CPython 3.14.99 -> 4 `oracle CPython 3.14.99 not registered for
         conformance-harness`, before any program runs. Meta-mutant: an emitter that records a
         typed constant 3.14.7 would accept that stub -> the derivation is load-bearing.
  C31b   a stub probe reporting implementation "pypy" -> 4 `oracle is not CPython`.
  REPROBE the oracle's identity changes between the first probe and the re-probe after the last
         spawn (the probe answer's `build` field, simulated at the spawner for the SECOND probe only)
         -> 4 `the oracle changed between the two probes`, even on a ratchet-RED run (precedence
         4 > 2; the paired clean case is C17's exit 2 on the same run without the change).
  B1     (r1-codex) the SHARED cargo output is swapped for B (same stamp, other bytes) mid-run and
         restored before emission: the harness executes only its private copy, so B never runs and
         the GREEN run's records bind the executed bytes. Meta-mutant (the pre-fix binding: the shared
         path executed) -> B runs and the #561 guard refuses the emit (exit 4) naming B's sha256 -> RED.
  B2     (r1-codex) four oracle program processes run another interpreter (a --copies venv of the
         pinned CPython) while both probes see the pinned one -> 4 `EMIT REFUSED: oracle attestation`.
         Meta-mutant (no per-process attestation) -> the same GREEN run would append -> RED.
  B1g    (r1-opus) the anti-bypass guard: subject spawn #1 runs an identical-bytes copy of the bound
         binary at a second path (`stray`), or no subject spawn is logged (`nolog`) -> 4 `EMIT
         REFUSED: subject spawns executed`. Meta-mutants (each arm of the guard deleted from
         harness.py) -> the GREEN run would append -> RED. B1's classifier checks EVERY subject spawn.
  #561   the subject log identifies a spawn by (realpath, sha256) of what it executes, not by name: the
         same-bytes copy named `pyths-deadbeef` or `node` -> 4 `EMIT REFUSED: subject spawns executed`.
         Meta-mutants of spawn.py (the pre-fix by-name log; by-name tools + no byte pull-in) -> would append -> RED.
  g1r2   (Codex r1 B2) a tool is a tool by IDENTITY (what `node`/`git` resolve to on PATH): a STALE
         compiler (other sha256) named `node` -> 4 `EMIT REFUSED: subject spawns executed`.
         Meta-mutant (the r1 by-name tool classifier) -> the stale compiler is a tool -> would append -> RED.
  B1/B2 intercept only the final append (after the real writer's validation), so EVIDENCE is
  byte-unchanged whatever the verdict. OVR includes HARNESS_TIMEOUT=not-a-number (SF4: refusal 4,
  not a ValueError).
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.evidence import core  # noqa: E402  (the ONE record-path constant)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import spawn as _spawn  # noqa: E402  (THE oracle-command splitter)

HARNESS = ROOT / "tests" / "conformance" / "harness.py"
CORPUS = "p2w_golden"
RUN_TIMEOUT_S = 1800  # includes the emit-mode `cargo build --release` (a no-op when up to date)
REFUSAL_MARKERS = ("EMIT REFUSED", "tree not clean", "stamp:", "SUBJECT ERROR")


def _evidence_bytes() -> bytes:
    p = ROOT / core.EVIDENCE
    return p.read_bytes() if p.exists() else b""


def _env(**extra: str) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHS_BIN", "PYTHS_RUNTIME", "HARNESS_TIMEOUT")}
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra)
    return env


def _run(cmd: list[str], env: dict) -> tuple[int, str]:
    r = subprocess.run(cmd, cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       timeout=RUN_TIMEOUT_S)
    return r.returncode, r.stdout.decode("utf-8", "replace").replace("\r\n", "\n")


def _harness(*args: str, env: dict | None = None) -> tuple[int, str, bool]:
    """(exit, output, EVIDENCE byte-unchanged) of one shipped-harness run on CORPUS."""
    before = _evidence_bytes()
    rc, out = _run([sys.executable, str(HARNESS), CORPUS, *args], env or _env())
    return rc, out, _evidence_bytes() == before


def perturb_target() -> str:
    """A p2w program whose committed js status is `match` (perturbing it must go RED)."""
    base = json.loads((ROOT / "tests" / "conformance" / CORPUS / "baseline.json").read_text("utf-8"))
    return next(n for n, st in sorted(base["programs"].items()) if st.get("js") == "match")


def classify_c17(rc: int, out: str, unchanged: bool, p: str) -> str:
    """C17's verdict on one run: `accepted` ONLY for exit 2 with the ratchet's RED line for the
    perturbed program, no refusal message and EVIDENCE byte-unchanged."""
    if not unchanged:
        return "EVIDENCE changed"
    if rc == 3:
        return "inconclusive: oracle_error"
    if rc == 4 or any(m in out for m in REFUSAL_MARKERS):
        return "refused for the wrong reason"
    if rc == 0:
        return "not caught (the mutant was not caught)"
    if rc != 2:
        return f"wrong exit {rc}"
    if "RATCHET: FAIL" not in out or f"NEW DIVERGE (bug): {p} [js] match -> diverge" not in out:
        return "exit 2 without the ratchet's RED line"
    return "accepted"


def classify_c17_lenient(rc: int, out: str, unchanged: bool, p: str) -> str:
    """META-MUTANT of classify_c17: accepts any non-zero exit (the r4 failure C17 must not have)."""
    return "accepted" if rc != 0 and unchanged else "not caught"


def _stub(tmp: Path, *, executable: str | None = None, implementation: str = "cpython",
          version_info=(3, 14, 7, "final", 0)) -> str:
    """A PYTHS_ORACLE_PYTHON value: this interpreter running a stub that answers the identity
    probe with the given fields (and fails anything else)."""
    ident = {"build": "stub-oracle", "executable": executable or (tmp / "no-such-oracle" / "python").as_posix(),
             "implementation": implementation, "version_info": list(version_info)}
    stub = tmp / "stub_oracle.py"
    stub.write_text(
        "import sys\n"
        f"IDENT = {json.dumps(json.dumps(ident, sort_keys=True, separators=(',', ':')))}\n"
        "if '-c' in sys.argv[1:]:\n"
        "    print(IDENT)\n"
        "    sys.exit(0)\n"
        "sys.exit(1)\n", encoding="utf-8")
    return shlex.join([Path(sys.executable).as_posix(), stub.as_posix()])


# ---------------------------------------------------------------------------------------------
def test_preflight_green():
    rc, out = _run([sys.executable, "-E", "-s", "-S", "-m", "tools.evidence.write", "--preflight"], _env())
    assert rc == 0, f"C17 precondition: `write --preflight` must be GREEN (commit first):\n{out[-1500:]}"


def test_c17_red_ratchet_emits_nothing():
    p = perturb_target()
    rc, out, unchanged = _harness("--mutant", f"perturb:{p}", "--emit-evidence")
    verdict = classify_c17(rc, out, unchanged, p)
    assert verdict == "accepted", f"C17: {verdict} (exit {rc}):\n{out[-3000:]}"
    assert "EVIDENCE: nothing written (exit 2: ratchet RED)" in out, out[-1500:]


def test_c17_discriminator_pyths_bin_is_wrong_reason():
    p = perturb_target()
    rc, out, unchanged = _harness("--mutant", f"perturb:{p}", "--emit-evidence",
                                  env=_env(PYTHS_BIN=str(ROOT / "target" / "release" / "pyths")))
    assert rc == 4 and "EMIT REFUSED: PYTHS_BIN is set" in out and unchanged, (rc, out[-1500:])
    assert "RATCHET" not in out, "the override must be refused before any program runs"
    assert classify_c17(rc, out, unchanged, p) == "refused for the wrong reason"
    # meta-mutant: C17 accepting any non-zero exit would accept this wrong-reason refusal
    assert classify_c17_lenient(rc, out, unchanged, p) == "accepted", "meta-mutant stayed green"


def test_c17_discriminator_oracle_stub_is_inconclusive():
    p = perturb_target()
    with tempfile.TemporaryDirectory(prefix="emitctl_") as d:
        rc, out, unchanged = _harness("--mutant", f"perturb:{p}", "--emit-evidence",
                                      env=_env(PYTHS_ORACLE_PYTHON=_stub(Path(d))))
    assert rc == 3 and unchanged, (rc, out[-2500:])
    assert "ORACLE ERROR" in out and "ORACLE SPAWN FAILED" in out, out[-2500:]
    assert "EVIDENCE: nothing written (exit 3: inconclusive: oracle_error)" in out, out[-1500:]
    assert classify_c17(rc, out, unchanged, p) == "inconclusive: oracle_error"


def test_overrides_refused_before_any_program():
    for var, val in (("PYTHS_RUNTIME", str(ROOT / "runtime" / "src" / "index.js")), ("HARNESS_TIMEOUT", "90"),
                     ("HARNESS_TIMEOUT", "not-a-number")):  # r1-codex SF4: refused BEFORE it is parsed
        rc, out, unchanged = _harness("--emit-evidence", env=_env(**{var: val}))
        assert rc == 4 and f"EMIT REFUSED: {var} is set" in out and unchanged, (var, rc, out[-1500:])
        assert "RATCHET" not in out and "corpus :" not in out, (var, out[-1500:])
    # paired clean case: the same variables unset do not refuse (C17 above runs without them)


def test_c31a_unregistered_oracle_version_refused():
    with tempfile.TemporaryDirectory(prefix="emitctl_") as d:
        rc, out, unchanged = _harness("--emit-evidence", env=_env(
            PYTHS_ORACLE_PYTHON=_stub(Path(d), executable=Path(sys.executable).as_posix(),
                                      version_info=(3, 14, 99, "final", 0))))
    assert rc == 4 and unchanged, (rc, out[-1500:])
    assert "EMIT REFUSED: oracle CPython 3.14.99 not registered for conformance-harness" in out, out[-1500:]
    assert "RATCHET" not in out and "corpus :" not in out, "refused before any program runs"
    # meta-mutant: an emitter that TYPES the version (3.14.7) would accept this stub
    import importlib.util
    spec = importlib.util.spec_from_file_location("_h_c31", HARNESS)
    h = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(h)
    reg = core.load_registry(ROOT)
    registered = reg.producers["conformance-harness"]["oracles"]
    stub_probe = {"build": "stub", "executable": "x", "implementation": "cpython",
                  "version_info": [3, 14, 99, "final", 0]}
    name, ver = h.oracle_identity(stub_probe)
    assert {"name": name, "version": ver} not in registered
    assert {"name": "CPython", "version": "3.14.7"} in registered, "meta-mutant stayed green"


def test_c31b_non_cpython_oracle_refused():
    with tempfile.TemporaryDirectory(prefix="emitctl_") as d:
        rc, out, unchanged = _harness("--emit-evidence", env=_env(
            PYTHS_ORACLE_PYTHON=_stub(Path(d), executable=Path(sys.executable).as_posix(),
                                      implementation="pypy")))
    assert rc == 4 and unchanged and "EMIT REFUSED: oracle is not CPython" in out, (rc, out[-1500:])
    assert "RATCHET" not in out, "refused before any program runs"


_REPROBE_DRIVER = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import harness, spawn
real = spawn.run_capped
calls = {"probe": 0}
def patched(cmd, *a, **k):
    rc, out, err = real(cmd, *a, **k)
    if harness.ORACLE_PROBE in cmd:
        calls["probe"] += 1
        if calls["probe"] == 2:  # the oracle's identity changes after the run (SECOND probe only)
            d = json.loads(out)
            d["build"] = d["build"] + "-changed"
            out = json.dumps(d, sort_keys=True, separators=(",", ":")) + "\n"
    return rc, out, err
spawn.run_capped = patched
sys.exit(harness.main(sys.argv[2:]))
"""


def test_reprobe_change_refused_with_precedence_over_ratchet_red():
    p = perturb_target()
    before = _evidence_bytes()
    rc, out = _run([sys.executable, "-c", _REPROBE_DRIVER, str(HARNESS.parent), CORPUS,
                    "--mutant", f"perturb:{p}", "--emit-evidence"], _env())
    unchanged = _evidence_bytes() == before
    assert rc == 4 and unchanged, (rc, out[-2500:])
    assert "the oracle changed between the two probes (fields ['build']" in out, out[-2500:]
    assert "RATCHET: FAIL" in out, "the run itself was ratchet-RED: 4 must win over 2 (req 8.6)"
    assert "EVIDENCE: nothing written (exit 4: emit refused)" in out, out[-1500:]


# ---- r1-codex B1 / B2: transient substitutions, driven through the real harness ----------------
# Both drivers run a GREEN `--emit-evidence` of CORPUS through the real harness, the real emitter and
# the real writer's validation (stamp, sha256, HEAD, tree, schema, registry); only the final append
# is intercepted (the writer's lock raises before a byte is written), so EVIDENCE stays byte-unchanged
# whatever the verdict. Each prints one `CTL:` JSON line. `mode=prefix` is the META-MUTANT restoring
# the pre-fix binding (B1: the shared build output is executed; B2: no attestation check).
_DRIVER_HEAD = r"""
import hashlib, json, os, sys
root, conf, mode = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path[:0] = [root, conf, conf + "/autotester"]
SMUT = os.environ.get("CTL_SPAWN_MUTANT")  # "<old>=><new>[||<old>=><new>...]": a META-MUTANT of spawn.py (#561)
if SMUT:
    import types
    sp = os.path.join(conf, "spawn.py")
    with open(sp, encoding="utf-8") as f:
        ssrc = f.read()
    for pair in SMUT.split("||"):
        old, new = pair.split("=>", 1)
        assert ssrc.count(old) == 1, ("mutant anchor not unique in spawn.py", old)
        ssrc = ssrc.replace(old, new)
    sm = types.ModuleType("spawn")
    sm.__file__ = sp
    sys.modules["spawn"] = sm  # harness's `import spawn` (below) binds the mutant
    exec(compile(ssrc, sp, "exec"), sm.__dict__)
    print("CTL-SPAWN-MUTANT: " + SMUT, flush=True)
MUT = os.environ.get("CTL_HARNESS_MUTANT")  # "<old>=><new>": a source-level META-MUTANT of harness.py
if MUT:
    import types
    old, new = MUT.split("=>", 1)
    hp = os.path.join(conf, "harness.py")
    with open(hp, encoding="utf-8") as f:
        src = f.read()
    assert src.count(old) == 1, ("mutant anchor not unique in harness.py", old)
    hm = types.ModuleType("harness")
    hm.__file__ = hp
    sys.modules["harness"] = hm
    exec(compile(src.replace(old, new), hp, "exec"), hm.__dict__)
    print("CTL-MUTANT: " + new, flush=True)
import harness, spawn
from tools.evidence import write
class Captured(Exception):
    pass
class NoWrite:  # the writer validated everything; refuse the byte write itself
    def __init__(self, root):
        pass
    def __enter__(self):
        raise Captured()
    def __exit__(self, *a):
        return False
write._Lock = NoWrite
ctl = {"records": []}
real_build_records = harness.build_records
def build_records(*a, **k):
    recs = real_build_records(*a, **k)
    ctl["records"] = [(r["record_kind"], r["producer_version"]) for r in recs]
    return recs
harness.build_records = build_records
def sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()
"""

_B1_DRIVER = _DRIVER_HEAD + r"""
ctl.update(n=0, log=[], paths=[], built=None, swapped=None, restored=False)
real_build = harness.build_subject
def build_subject():
    b, why = real_build()
    ctl["built"] = str(b) if b else None
    return b, why
harness.build_subject = build_subject
if mode == "prefix":  # META-MUTANT: the pre-fix binding -- run the shared build output itself
    harness.private_subject = lambda built: (built, "")
import threading
lock = threading.Lock()  # the pool is 4 threads: the swap + the log are atomic w.r.t. every spawn
real_run = spawn.run_capped
def patched(cmd, *a, **k):
    c0 = str(cmd[0])
    if os.path.basename(c0).lower() in ("pyths", "pyths.exe") and ctl["built"]:
        with lock:
            ctl["n"] += 1
            if ctl["n"] == 3:  # another worktree publishes B to the SHARED target, mid-run
                b = ctl["built"]
                with open(b, "rb") as f:
                    data = f.read()
                with open(b + ".b1-new", "wb") as f:
                    f.write(data + b"\0PYTHS-B1-SUBSTITUTE")  # same stamp, different bytes
                os.chmod(b + ".b1-new", 0o755)
                os.replace(b, b + ".b1-orig")  # (renaming a running image is allowed)
                os.replace(b + ".b1-new", b)
                ctl["swapped"] = sha(b)
            ctl["log"].append(sha(c0))  # r1-opus: EVERY subject spawn (sha at spawn time) ...
            ctl["paths"].append(os.path.normcase(os.path.realpath(c0)))  # ... and its path
    return real_run(cmd, *a, **k)
spawn.run_capped = patched
def restore():
    if ctl["swapped"] and not ctl["restored"]:
        b = ctl["built"]
        os.replace(b, b + ".b1-sub")
        os.replace(b + ".b1-orig", b)
        os.remove(b + ".b1-sub")
        ctl["restored"] = True
real_emit = harness.emit
def emit(*a, **k):
    restore()  # ... and restores A BEFORE emission: a before/after pathname check sees A again
    ctl["bound_sha"] = a[8].binary_sha256
    ctl["bound"] = a[8].binary
    ctl["bound_norm"] = os.path.normcase(os.path.realpath(a[8].binary))
    return real_emit(*a, **k)
harness.emit = emit
try:
    rc = harness.main([sys.argv[4], "--emit-evidence"])
except Captured:
    rc = "WOULD-APPEND"
finally:
    restore()
ctl["rc"] = rc
ctl["executed"] = sorted(set(ctl.pop("log")))
ctl["paths"] = sorted(set(ctl["paths"]))
print("CTL:" + json.dumps(ctl), flush=True)
"""

_B2_DRIVER = _DRIVER_HEAD + r"""
stub = sys.argv[5]
ctl.update(n=0, swapped=0)
if mode == "prefix":  # META-MUTANT: the pre-fix binding -- no per-process attestation check
    harness.attestation_problems = lambda rows: []
real_run = spawn.run_capped
def patched(cmd, *a, **k):
    if k.get("oracle") and harness.ORACLE_PROBE not in cmd:
        ctl["n"] += 1
        if 3 <= ctl["n"] <= 6:  # the pinned pathname runs another interpreter, then is back
            cmd = [stub, *cmd[1:]]
            ctl["swapped"] += 1
    return real_run(cmd, *a, **k)
spawn.run_capped = patched
try:
    rc = harness.main([sys.argv[4], "--emit-evidence"])
except Captured:
    rc = "WOULD-APPEND"
ctl["rc"] = rc
print("CTL:" + json.dumps(ctl), flush=True)
"""


# r1-opus BLOCKER: the anti-bypass guard in harness.emit (refuse unless EVERY logged pyths spawn is
# the bound private copy) gets its own paired control. `stray`: subject spawn #1 (`pyths --version`,
# before any swap window) executes an IDENTICAL-BYTES copy of the bound binary at a second path, so
# no sha check can see it; `nolog`: no subject spawn is logged at all (every one bypassed the log).
# #561: the log identifies a spawn by WHAT it executes, not its name. `renamed`: the same-bytes copy is
# named `pyths-deadbeef` (cargo's deps/pyths-<hash> shape); `asnode`: it is named `node` (an allow-listed
# tool name) -- both must still be refused. g1r2 `asnode-stale`: a STALE compiler (other bytes) named
# `node` -- not the PATH's node, so not a tool, so refused.
_GUARD_DRIVER = _DRIVER_HEAD + r"""
import shutil, tempfile, threading
ctl.update(n=0, stray=None, stray_same_bytes=None)
lock = threading.Lock()
tmp = tempfile.mkdtemp(prefix="b1stray_")
real_run = spawn.run_capped
def patched(cmd, *a, **k):
    c0 = str(cmd[0])
    if os.path.basename(c0).lower() in ("pyths", "pyths.exe"):
        with lock:
            ctl["n"] += 1
            if mode in ("stray", "renamed", "asnode", "asnode-stale") and ctl["n"] == 1:
                ext = ".exe" if c0.lower().endswith(".exe") else ""
                name = {"renamed": "pyths-deadbeef" + ext, "asnode": "node" + ext,
                        "asnode-stale": "node" + ext}.get(mode, os.path.basename(c0))
                dst = os.path.join(tmp, name)
                shutil.copyfile(c0, dst)
                if mode == "asnode-stale":  # g1r2 B2: a STALE compiler (other bytes, same behaviour) named node
                    with open(dst, "ab") as f:
                        f.write(b"\0PYTHS-G1R2-STALE-COMPILER")
                os.chmod(dst, 0o755)  # copyfile drops the mode: POSIX would refuse to exec the copy
                ctl["stray"] = dst
                ctl["stray_same_bytes"] = sha(dst) == sha(c0)
                cmd = [dst, *cmd[1:]]
    return real_run(cmd, *a, **k)
spawn.run_capped = patched
if mode == "nolog":
    spawn.subject_identities = lambda bound=None: []
real_emit = harness.emit
def emit(*a, **k):
    ctl["bound"] = str(a[8].binary)
    ctl["logged"] = spawn.subject_spawns()
    return real_emit(*a, **k)
harness.emit = emit
try:
    rc = harness.main([sys.argv[4], "--emit-evidence"])
except Captured:
    rc = "WOULD-APPEND"
finally:
    shutil.rmtree(tmp, ignore_errors=True)
ctl["rc"] = rc
print("CTL:" + json.dumps(ctl), flush=True)
"""
_GUARD = "    if stray or not seen:"
GUARD_MUTANTS = {"stray": _GUARD + "=>    if not seen:",   # the stray arm deleted
                 "nolog": _GUARD + "=>    if stray:"}      # the no-log arm deleted


def classify_guard(ctl: dict, out: str, unchanged: bool) -> str:
    """`refused` ONLY for exit 4 with the guard's own refusal on an otherwise GREEN run, EVIDENCE
    byte-unchanged; a run that would append is RED for the control."""
    if not unchanged:
        return "EVIDENCE changed"
    if ctl["rc"] == "WOULD-APPEND":
        return "RED: a GREEN run would append records although an unbound subject path executed"
    if ctl["rc"] == 4 and "EMIT REFUSED: subject spawns executed" in out and "RATCHET: OK" in out \
            and "EVIDENCE: nothing written (exit 4: emit refused)" in out:
        return "refused"
    return f"wrong: exit {ctl['rc']}"


def _driver(src: str, mode: str, *extra: str, env: dict | None = None) -> tuple[dict, str, bool]:
    before = _evidence_bytes()
    rc, out = _run([sys.executable, "-c", src, str(ROOT), str(HARNESS.parent), mode, CORPUS, *extra],
                   env or _env())
    unchanged = _evidence_bytes() == before
    line = next((ln for ln in out.splitlines() if ln.startswith("CTL:")), None)
    assert line, f"driver printed no CTL line (exit {rc}):\n{out[-3000:]}"
    return json.loads(line[4:]), out, unchanged


B1_REFUSED = "RED: the substituted binary executed; emit refused it by its sha256"


def classify_b1(ctl: dict, out: str = "") -> str:
    """RED iff the substituted bytes reached execution, or anything but the bound binary ran -- over
    EVERY subject spawn of the run (r1-opus: not only a window), by bytes AND by path.
    g1r2 (Codex r1 B1): since #561 the harness's hash-aware guard sees the substituted bytes itself, so
    a run that executed them no longer reaches the append: it exits 4 with `EMIT REFUSED: subject spawns
    executed` naming the SUBSTITUTED sha256 (the bound path, restored, now holds other bytes). That is
    `B1_REFUSED`, the stronger detection; a run that would still append records naming the restored
    binary is the weaker pre-#561 RED."""
    if not ctl.get("swapped"):
        return "control did not swap"
    if ctl["swapped"] in ctl["executed"]:
        if ctl["rc"] == "WOULD-APPEND":
            return "RED: the substituted binary executed; the records name the restored one"
        refusal = next((ln for ln in out.splitlines() if ln.startswith("EMIT REFUSED: subject spawns executed")), "")
        if ctl["rc"] == 4 and f"(sha256 {ctl['swapped'][:16]})" in refusal \
                and "EVIDENCE: nothing written (exit 4: emit refused)" in out:
            return B1_REFUSED
        return f"RED: the substituted binary executed (exit {ctl['rc']}, not refused by its sha256)"
    if ctl["executed"] != [ctl.get("bound_sha")]:
        return f"RED: executed {ctl['executed']} != bound {ctl.get('bound_sha')}"
    if ctl["paths"] != [ctl.get("bound_norm")]:
        return f"RED: executed paths {ctl['paths']} != bound {ctl.get('bound_norm')}"
    return "defeated"


def test_b1_transient_shared_target_substitution_never_executes():
    """B1: the shared cargo output is swapped for B (same stamp, other bytes) after the 3rd subject
    spawn and restored BEFORE emission. The shipped harness executes only its private copy: B never
    runs, the bound sha256 is the one executed, and the run (GREEN) passes the real writer's checks
    with records at HEAD. Meta-mutant (the pre-fix binding, the shared path executed): B runs; the #561 hash-aware
    guard then refuses the emit (exit 4) naming B's sha256 -> classify_b1 is B1_REFUSED (before #561 the
    same GREEN run would have appended records naming the restored binary)."""
    ctl, out, unchanged = _driver(_B1_DRIVER, "fixed")
    assert unchanged, "EVIDENCE must be byte-unchanged"
    assert classify_b1(ctl, out) == "defeated", (classify_b1(ctl, out), ctl, out[-2500:])
    assert ctl["rc"] == "WOULD-APPEND" and ctl["records"], (ctl, out[-2500:])
    assert "private copy of" in out and ctl["bound"] != ctl["built"], ctl
    mut, mout, unchanged = _driver(_B1_DRIVER, "prefix")
    assert unchanged, "EVIDENCE must be byte-unchanged (meta-mutant)"
    # g1r2: the meta-mutant runs B, and the shipped #561 guard refuses the emit naming B's sha256.
    assert classify_b1(mut, mout) == B1_REFUSED, ("meta-mutant not refused by B's sha256",
                                                  classify_b1(mut, mout), mut, mout[-2500:])


def test_b1_guard_refuses_an_unbound_subject_spawn():
    """r1-opus BLOCKER, the paired control of harness.emit's anti-bypass guard, through the real
    harness + emitter + writer validation (append intercepted). `stray`: subject spawn #1 executes an
    identical-bytes copy of the bound binary at another path -> exit 4 `EMIT REFUSED: subject spawns
    executed` naming that path, on an otherwise GREEN run, EVIDENCE byte-unchanged. `nolog`: no
    subject spawn logged -> the same refusal (`no binary`). Meta-mutants (the guard's arm deleted
    from harness.py, source-level): each run reaches WOULD-APPEND -> classify_guard is RED."""
    ctl, out, unchanged = _driver(_GUARD_DRIVER, "stray")
    assert ctl["stray"] and ctl["stray_same_bytes"] is True and ctl["n"] > 1, ctl
    assert os.path.normcase(ctl["stray"]) in [os.path.normcase(x) for x in ctl["logged"]], ctl
    assert classify_guard(ctl, out, unchanged) == "refused", (classify_guard(ctl, out, unchanged), ctl, out[-2500:])
    assert os.path.basename(os.path.dirname(ctl["stray"])) in out, out[-1500:]
    ctl, out, unchanged = _driver(_GUARD_DRIVER, "nolog")
    assert ctl["logged"] == [] and classify_guard(ctl, out, unchanged) == "refused", (ctl, out[-2500:])
    assert "subject spawns executed no binary" in out, out[-1500:]
    for arm, mutant in GUARD_MUTANTS.items():
        mut, mout, unchanged = _driver(_GUARD_DRIVER, arm, env=_env(CTL_HARNESS_MUTANT=mutant))
        assert "CTL-MUTANT: " in mout, mout[-1500:]
        assert classify_guard(mut, mout, unchanged).startswith("RED: a GREEN run would append"), \
            ("meta-mutant stayed green", arm, mut, mout[-2500:])


# #561 meta-mutants of spawn.py's identity log (source-level, applied before harness imports spawn):
#   by-name      the pre-fix log: a subject is a spawn whose basename is pyths/pyths.exe, and no byte match
#                pulls a differently named spawn in -> `renamed` and `asnode` both run unseen;
#   tool-by-name (g1r2, Codex r1 B2) the r1 classifier: a spawn whose resolved file is NAMED like a tool
#                (`node`, `git`) is a tool whatever its bytes -> a stale compiler named `node` runs unseen
#                (STALE_TOOL_MUTANT, test_g1r2_...).
#   no-byte-pull the r1 tool-by-name classifier AND no byte pull-in -> the same-bytes `asnode` runs unseen.
#                (g1r2: since tools are identified by identity, the same-bytes `node` is a subject spawn on
#                its own, so deleting the pull-in alone no longer opens this hole -- the two defences
#                overlap here, and the mutant must delete both to show it.)
_ROLE = '    return "tool" if ident in _tool_identities(path) else "subject"'
_PULL = "    subj |= {k for k in ids if k[1] in shas}"
STALE_TOOL_MUTANT = (_ROLE + '=>    return "tool" if os.path.splitext(os.path.basename(ident[0]))[0].lower() '
                     'in _TOOL_STEMS else "subject"')
SPAWN_MUTANTS = {
    "by-name": (("renamed", "asnode"),
                _ROLE + '=>    return "subject" if os.path.basename(ident[0]) in ("pyths", "pyths.exe") else "tool"'
                + "||" + _PULL + "=>    pass"),
    "no-byte-pull": (("asnode",), STALE_TOOL_MUTANT + "||" + _PULL + "=>    pass"),
}


def test_561_guard_refuses_a_same_bytes_subject_under_any_name():
    """#561, the issue's paired control: subject spawn #1 executes an identical-bytes copy of the bound binary
    named `pyths-deadbeef` (`renamed`) or `node` (`asnode`) -> exit 4 `EMIT REFUSED: subject spawns executed`,
    on an otherwise GREEN run, EVIDENCE byte-unchanged, and the copy is in the subject log. Meta-mutants of
    spawn.py (the pre-fix by-name log; the r1 by-name tool classifier with the byte pull-in deleted) -> the
    same runs reach WOULD-APPEND -> RED."""
    for mode in ("renamed", "asnode"):
        ctl, out, unchanged = _driver(_GUARD_DRIVER, mode)
        assert ctl["stray"] and ctl["stray_same_bytes"] is True and ctl["n"] > 1, (mode, ctl)
        assert os.path.normcase(os.path.realpath(ctl["stray"])) in ctl["logged"], (mode, ctl)
        assert classify_guard(ctl, out, unchanged) == "refused", (mode, classify_guard(ctl, out, unchanged),
                                                                  ctl, out[-2500:])
        assert os.path.basename(ctl["stray"]) in out, (mode, out[-1500:])
    for arm, (modes, mutant) in SPAWN_MUTANTS.items():
        for mode in modes:
            mut, mout, unchanged = _driver(_GUARD_DRIVER, mode, env=_env(CTL_SPAWN_MUTANT=mutant))
            assert "CTL-SPAWN-MUTANT: " in mout, mout[-1500:]
            assert classify_guard(mut, mout, unchanged).startswith("RED: a GREEN run would append"), \
                ("spawn meta-mutant stayed green", arm, mode, mut, mout[-2500:])


def test_g1r2_stale_compiler_named_like_a_tool_is_refused():
    """g1r2 (Codex r1 B2): subject spawn #1 executes a STALE compiler -- the bound binary's bytes plus a
    trailer, so another sha256 and the same behaviour -- named `node` (`asnode-stale`). A tool is a tool by
    identity (what `node` resolves to on the spawn's PATH), not by name, so the copy is a subject spawn that
    is not the bound one -> exit 4 `EMIT REFUSED: subject spawns executed` naming it, on an otherwise GREEN
    run, EVIDENCE byte-unchanged. Meta-mutant (the r1 by-name tool classifier) -> the stale compiler is a
    `tool`, no byte pull-in catches it (other bytes), and the run reaches WOULD-APPEND -> RED."""
    ctl, out, unchanged = _driver(_GUARD_DRIVER, "asnode-stale")
    assert ctl["stray"] and ctl["stray_same_bytes"] is False and ctl["n"] > 1, ctl
    assert os.path.normcase(os.path.realpath(ctl["stray"])) in ctl["logged"], ctl
    assert classify_guard(ctl, out, unchanged) == "refused", (classify_guard(ctl, out, unchanged), ctl, out[-2500:])
    assert os.path.basename(ctl["stray"]) in out and os.path.basename(os.path.dirname(ctl["stray"])) in out, \
        out[-1500:]
    mut, mout, unchanged = _driver(_GUARD_DRIVER, "asnode-stale", env=_env(CTL_SPAWN_MUTANT=STALE_TOOL_MUTANT))
    assert "CTL-SPAWN-MUTANT: " in mout, mout[-1500:]
    assert classify_guard(mut, mout, unchanged).startswith("RED: a GREEN run would append"), \
        ("spawn meta-mutant stayed green", mut, mout[-2500:])


def test_b2_transient_oracle_swap_is_refused():
    """B2: four oracle PROGRAM processes run another interpreter (a --copies venv of the pinned
    CPython: same version, same outputs) while both probes see the pinned one. The shipped harness
    refuses (exit 4, `EMIT REFUSED: oracle attestation`), EVIDENCE byte-unchanged. Meta-mutant (the
    pre-fix binding: no attestation check): the same GREEN run would append -> RED for the control."""
    with tempfile.TemporaryDirectory(prefix="emitctl_") as d:
        venv = Path(d) / "venv"
        oracle = [*_spawn.split_command(os.environ.get("PYTHS_ORACLE_PYTHON") or "")] or \
            (["py", "-3.14"] if sys.platform == "win32" else ["python"])
        subprocess.run([*oracle, "-m", "venv", "--without-pip", "--copies", str(venv)], check=True,
                       timeout=300, capture_output=True)
        stub = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        ctl, out, unchanged = _driver(_B2_DRIVER, "fixed", str(stub))
        mut, mout, munchanged = _driver(_B2_DRIVER, "prefix", str(stub))
    assert unchanged and munchanged, "EVIDENCE must be byte-unchanged"
    assert ctl["swapped"] == 4, ctl
    assert ctl["rc"] == 4 and "EMIT REFUSED: oracle attestation" in out, (ctl, out[-2500:])
    assert "EVIDENCE: nothing written (exit 4: emit refused)" in out, out[-1500:]
    assert mut["swapped"] == 4 and mut["rc"] == "WOULD-APPEND", ("meta-mutant stayed green", mut, mout[-2500:])


TESTS = (test_preflight_green, test_c17_red_ratchet_emits_nothing,
         test_c17_discriminator_pyths_bin_is_wrong_reason,
         test_c17_discriminator_oracle_stub_is_inconclusive, test_overrides_refused_before_any_program,
         test_c31a_unregistered_oracle_version_refused, test_c31b_non_cpython_oracle_refused,
         test_reprobe_change_refused_with_precedence_over_ratchet_red,
         test_b1_transient_shared_target_substitution_never_executes,
         test_b1_guard_refuses_an_unbound_subject_spawn, test_561_guard_refuses_a_same_bytes_subject_under_any_name,
         test_g1r2_stale_compiler_named_like_a_tool_is_refused, test_b2_transient_oracle_swap_is_refused)


def main() -> int:
    failed = 0
    for t in TESTS:
        try:
            t()
        except AssertionError as exc:
            failed += 1
            print(f"FAIL  {t.__name__}: {str(exc)[-2500:]}", flush=True)
            if t is test_preflight_green:
                break  # every control below is judged only on a GREEN preflight
        else:
            what = "GREEN" if t is test_preflight_green else "RED as required"
            print(f"ok    {t.__name__}: {what}", flush=True)
    print(f"emit-evidence controls: {len(TESTS) - failed} ok, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
