#!/usr/bin/env python3
"""M6.5 -- the pre-tag release gate (spec 13-09-26, plan M6.5; validation §L). Runs on the commit to be tagged,
BEFORE `git tag v<V>`, in addition to the standard pre-tag gate (conformance differential, cross-platform smoke).

    python scripts/pretag_gate.py v<V> [--only NAME ...] [--post-tag] [--skip-wheel-build]

Checks (each a named gate; every RED is printed; exit 1 on any):
  layout      L1  the K7 byte-binding + component-bundle tests (tests/pythscribe/test_artifact_committed.py,
                  test_array_shim_layout.py): RED by design if `LAYOUT_VERSION`/`ARRAY_LAYOUT_VERSION` was bumped
                  without `gradio cc build`, or the shim copies drifted.
  licenses    L2  every `license-files` entry of pyproject exists as a FILE, and (unless --skip-wheel-build) a
                  wheel + sdist built from this checkout pass scripts/verify_wheel_license.py + verify_wheel_clean.py
                  (file presence of the MIT / FSL / runtime / map / third-party notices, per wheel).
  versions    C4  scripts/check_versions.py + scripts/guard_tag_version.py v<V> + `node npm/publish.mjs --check`
                  with GITHUB_REF_NAME=v<V> (stamp idempotence: any package.json byte that stamping would change -> RED).
  mirror-pin  L3  examples/gradio-image-preprocess/requirements.txt pins BOTH git sources to `@v<V>` (a stale or
                  non-existent tag -> RED); with --post-tag (after the PUBLIC tag exists): a clean venv installs the
                  requirements (binary-less source install) and the committed artifacts resolve.
  pypi-name   L4  the manual checklist line: `pythscribe` (+ `pyths`) on PyPI/TestPyPI -- Trusted Publisher registered;
                  the NAME is claimed by the FIRST testpypi/pypi publish (the upload fails loudly if it is foreign-owned).
  smoke       L5  the simple demo + all-features test against the src build (tests/pythscribe/test_all_features_smoke.py,
                  PYTHSCRIBE_REQUIRE_ORACLE=1) -- runs AGAIN as R-TV against the TestPyPI wheel.
  readme      K   scripts/readme_spots.py --static (extras, environment table, the platform list == EXPECTED_WHEEL_SET
                  + the source-install note -- §K-platform runs here, on any runner).
  workflows   WF  scripts/lint_release_workflows.py (job graph, roles, promotion gates, M6 producers).
  payloads    C5  scripts/prepare_release_payloads.py into a scratch dir + verify_runtime_mirror.py (membership,
                  LF, byte identity of the vendored runtime); needs npm on this machine.
  linc-table      scripts/gen_linc.py --check --evidence (the inclusion table == its twins == the built runtime ==
                  CPython's names; the sweep evidence is of this runtime and binary).
  linc-binding    tests/linc/controls.py (the generated sweep on the shipped binary, the Lean kernel's L8 verdict on the
                  REAL call cells: 0 rejected; every planted fault RED).
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Callable

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
sys.path.insert(0, str(SCRIPTS))
import gate_receipts  # noqa: E402  (opus r7 B-2: every registered sub-gate leaves a PASS receipt; the runner verifies)

DRIVER = "pretag_gate.py"
SPACE_REQUIREMENTS = REPO / "examples" / "gradio-image-preprocess" / "requirements.txt"
PIN_RE = re.compile(r"^(?P<name>pythscribe|gradio_wasmfunction)\s*@\s*git\+https://github\.com/swetmr/pythscribe\.git@(?P<tag>[^#\s]+)")
L4_CHECKLIST = ("CHECKLIST (manual, release PR): `pythscribe` (+ defensively `pyths`) on PyPI / TestPyPI -- the Trusted Publisher "
                "is registered for publish-pypi.yml; the NAME is claimed by the FIRST `target=testpypi` / `target=pypi` publish "
                "(an unclaimed name is claimed then; a foreign-owned one fails the upload loudly -- never silently).")


# A gate may return RED lines (list[str]) OR this sentinel meaning "not runnable here; enforced later"
# -- neither a false-GREEN nor a false-RED (the operational fix for the local CI gate, codex re-review).
DEFERRED = "__DEFERRED__"
# #482 V4 (B3): a gate whose substantive half was SKIPPED by a flag (e.g. `--skip-wheel-build`: L2 checked file
# presence only, never built + verified a wheel) is NOT a pass -- it is reported like a deferred gate, so the
# verdict can never be the release-authorizing GREEN. (It used to print `GREEN (release-authorizing)`.)
SKIPPED = "__SKIPPED__"


def _run(args: list[str], *, env: dict | None = None, cwd: Path | None = None, timeout: int = 1800) -> subprocess.CompletedProcess:
    r = subprocess.run([str(a) for a in args], capture_output=True, text=True, check=False, env=env, cwd=str(cwd or REPO), timeout=timeout)
    # the ONE subprocess wrapper: a registered gate of this driver in the argv leaves its PASS receipt iff rc == 0
    gate_receipts.record_argv(DRIVER, args, r.returncode)
    return r


def _tail(r: subprocess.CompletedProcess, n: int = 1200) -> str:
    return ((r.stdout or "") + (r.stderr or "")).strip()[-n:]


# ----------------------------------------------------------------------------- gates (each returns RED lines)


# #518 sweep17: a pytest-run pretag gate is GREEN only on rc 0 AND at least its pinned number of PASSED tests AND no
# skipped / xfailed / xpassed / deselected / errored test -- an emptied, skipped or narrowed file never reads GREEN
# (before, `rc == 0` alone passed a module whose every test skipped, or a collection that found nothing to run with
# `-p no:...` narrowing). Pins measured 2026-12-11 on the src build: layout 31 passed, smoke 5 passed.
LAYOUT_MIN_PASSED = 31
SMOKE_MIN_PASSED = 5
_PYTEST_SUMMARY = re.compile(r"^=*\s*((?:\d+ [a-z]+(?:, )?)+) in [\d.]+s", re.M)


def pytest_count_verdict(r: subprocess.CompletedProcess, label: str, min_passed: int) -> list[str]:
    """RED lines for a finished `pytest -q` run: rc, the pinned PASS floor, and no non-pass outcome."""
    if r.returncode != 0:
        return [f"{label} RED:\n{_tail(r)}"]
    found = _PYTEST_SUMMARY.findall((r.stdout or "") + (r.stderr or ""))
    if not found:
        return [f"{label}: no pytest summary line -- nothing was counted, so nothing is GREEN:\n{_tail(r)}"]
    counts = {k: int(n) for n, k in re.findall(r"(\d+) ([a-z]+)", found[-1])}
    passed = counts.pop("passed", 0)
    p: list[str] = []
    if passed < min_passed:
        p.append(f"{label}: {passed} passed < the pinned floor {min_passed} (a shrunk or narrowed suite is RED; lower "
                 "the pin only with a deliberate test removal)")
    other = {k: v for k, v in counts.items() if v and k not in ("warning", "warnings")}
    if other:
        p.append(f"{label}: {other} -- a skipped / xfailed / deselected / errored test is never GREEN")
    return p


def gate_layout() -> list[str]:
    r = _run([sys.executable, "-m", "pytest", "tests/pythscribe/test_artifact_committed.py", "tests/pythscribe/test_array_shim_layout.py", "-q", "-p", "no:cacheprovider"],
             env={**os.environ, "PYTHSCRIBE_REQUIRE_ORACLE": "1"})
    return pytest_count_verdict(r, "L1 layout/component-bundle tests (forgotten `gradio cc build` or a LAYOUT_VERSION "
                                   "bump without the shim?)", LAYOUT_MIN_PASSED)


def gate_license_files(pyproject: Path = REPO / "pyproject.toml") -> list[str]:
    proj = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]
    p: list[str] = []
    for entry in proj.get("license-files") or []:
        if any(ch in entry for ch in "*?["):
            if not list(pyproject.parent.glob(entry)):
                p.append(f"L2 license-files glob {entry!r} matches nothing")
        elif not (pyproject.parent / entry).is_file():
            p.append(f"L2 license-files entry {entry!r} is not a file")
    if not proj.get("license-files"):
        p.append("L2 pyproject declares no license-files")
    return p


def gate_licenses(skip_wheel_build: bool) -> list[str] | str:
    p = gate_license_files()
    if p:
        return p
    if skip_wheel_build:
        for gate_id in ("verify-wheel-license", "verify-wheel-clean"):   # a reasoned SKIP receipt, never silence
            gate_receipts.skip(DRIVER, gate_id, "skip-wheel-build")
        return SKIPPED
    out = Path(tempfile.mkdtemp(prefix="pretag-dist-"))
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    for what in ("--wheel", "--sdist"):
        r = _run([sys.executable, "-m", "build", what, "--outdir", out, REPO], env=env)
        if r.returncode != 0:
            return [f"L2 python -m build {what} failed:\n{_tail(r)}"]
    for script in ("verify_wheel_license.py", "verify_wheel_clean.py"):
        r = _run([sys.executable, SCRIPTS / script, "--dist", out] + (["--cargo-lock", REPO / "Cargo.lock"] if script == "verify_wheel_license.py" else []))
        if r.returncode != 0:
            p.append(f"L2 {script} RED on the locally built distribution:\n{_tail(r)}")
    shutil.rmtree(out, ignore_errors=True)
    return p


def gate_versions(tag: str) -> list[str]:
    p: list[str] = []
    for argv in ([sys.executable, SCRIPTS / "check_versions.py"], [sys.executable, SCRIPTS / "guard_tag_version.py", tag]):
        r = _run(argv)
        if r.returncode != 0:
            p.append(f"C4 {Path(str(argv[1])).name} RED:\n{_tail(r)}")
    node = shutil.which("node")
    if not node:
        return p + ["C4 node not found -- `node npm/publish.mjs --check` (stamp idempotence) cannot run on this machine"]
    r = _run([node, REPO / "npm" / "publish.mjs", "--check"], env={**os.environ, "GITHUB_REF_NAME": tag})
    if r.returncode != 0:
        p.append(f"C4 stamp idempotence RED (a package.json byte would change at publish; run `python scripts/set_version.py {tag.lstrip('v')}` and commit):\n{_tail(r)}")
    return p


def mirror_pin_problems(text: str, tag: str) -> list[str]:
    """L3 static: both git sources pinned to exactly `@<tag>`."""
    found: dict[str, str] = {}
    for line in text.splitlines():
        m = PIN_RE.match(line.strip())
        if m:
            found[m.group("name")] = m.group("tag")
    p: list[str] = []
    for name in ("pythscribe", "gradio_wasmfunction"):
        if name not in found:
            p.append(f"L3 requirements.txt has no `{name} @ git+https://github.com/swetmr/pythscribe.git@<tag>` pin")
        elif found[name] != tag:
            p.append(f"L3 requirements.txt pins {name} to `@{found[name]}`, not the tag being cut `@{tag}` (a stale / non-existent tag will not resolve on the mirror)")
    return p


def gate_mirror_pin(tag: str, post_tag: bool) -> list[str]:
    if not SPACE_REQUIREMENTS.is_file():
        return [f"L3 {SPACE_REQUIREMENTS} missing"]
    p = mirror_pin_problems(SPACE_REQUIREMENTS.read_text(encoding="utf-8"), tag)
    if p or not post_tag:
        return p
    venv = Path(tempfile.mkdtemp(prefix="pretag-space-"))
    r = _run([sys.executable, "-m", "venv", venv])
    py = venv / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")
    r = _run([py, "-m", "pip", "install", "-r", SPACE_REQUIREMENTS], timeout=3600)
    if r.returncode != 0:
        return [f"L3 the Space mirror pin does not resolve in a clean venv (is the public tag {tag} pushed?):\n{_tail(r)}"]
    code = ("import sys; sys.path.insert(0, %r)\nimport kernels\nfrom pythscribe import binding_of\n"
            "b = binding_of(kernels.downscale_box)\nassert b.artifact_status == 'resolved', b.artifact_status\nprint('artifact', b.mode)" % str(SPACE_REQUIREMENTS.parent))
    r = _run([py, "-c", code], cwd=SPACE_REQUIREMENTS.parent, env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
    shutil.rmtree(venv, ignore_errors=True)
    return [] if r.returncode == 0 else [f"L3 the committed Space artifacts do not resolve from the mirror install:\n{_tail(r)}"]


def gate_smoke() -> list[str]:
    r = _run([sys.executable, "-m", "pytest", "tests/pythscribe/test_all_features_smoke.py", "-q", "-p", "no:cacheprovider"],
             env={**os.environ, "PYTHSCRIBE_REQUIRE_ORACLE": "1"})
    return pytest_count_verdict(r, "L5 all-features smoke against the src build", SMOKE_MIN_PASSED)


def gate_readme() -> list[str]:
    r = _run([sys.executable, SCRIPTS / "readme_spots.py", "--static"])
    return [] if r.returncode == 0 else [f"K README static claims RED:\n{_tail(r)}"]


def gate_workflows() -> list[str]:
    r = _run([sys.executable, SCRIPTS / "lint_release_workflows.py"])
    return [] if r.returncode == 0 else [f"WF workflow lint RED:\n{_tail(r)}"]


def gate_payloads() -> list[str]:
    if not (shutil.which("npm") or shutil.which("npm.cmd")):
        return ["C5 npm not found -- the prepared-payload gate (membership, LF, mirror identity) cannot run on this machine"]
    out = Path(tempfile.mkdtemp(prefix="pretag-payload-"))
    r = _run([sys.executable, SCRIPTS / "prepare_release_payloads.py", "--out", out])
    if r.returncode != 0:
        shutil.rmtree(out, ignore_errors=True)
        return [f"C5 prepare_release_payloads RED:\n{_tail(r)}"]
    p: list[str] = []
    r = _run([sys.executable, SCRIPTS / "verify_runtime_mirror.py", "--payload", out / "runtime-payload"])
    if r.returncode != 0:
        p.append(f"C5 verify_runtime_mirror RED:\n{_tail(r)}")
    # B5/S10 (added here per B6): the scaffolder mirror + LF + exact-skills gate also runs pre-tag.
    r = _run([sys.executable, SCRIPTS / "verify_scaffolder_mirror.py", "--payload", out / "scaffolder-payload"])
    if r.returncode != 0:
        p.append(f"C5 verify_scaffolder_mirror RED:\n{_tail(r)}")
    shutil.rmtree(out, ignore_errors=True)
    return p


def gate_ci(post_tag: bool) -> list[str] | str:
    """B6 / operational (codex re-review): exact-SHA CI success is MANDATORY and enforced in
    release.yml (`require_ci_success.py` in npm-publish) BEFORE any publish -- that enforcement is
    never weakened. Locally it is DEFERRED, not red-by-default: pretag runs BEFORE the release commit
    exists, so checking HEAD here would verify the WRONG (pre-commit) SHA. Only with `--post-tag`
    AND a configured repo/token does it verify the actual committed/tagged commit here. Otherwise it
    returns DEFERRED -- neither a false-GREEN (it did not run) nor a false-RED (it is not supposed to
    run pre-commit; the workflow enforces it)."""
    if not post_tag or not os.environ.get("GITHUB_REPOSITORY"):
        # opus r8 B-4: the ONE legitimate deferral is an EXPLICIT, allowlisted SKIP receipt (gate_registry.SKIP_OK
        # `require-ci-success` / `ci-deferred-to-release.yml`, keyed on pretag AND on release.sh) -- any other
        # DEFERRED/SKIPPED row leaves neither a PASS nor an allowlisted SKIP and is a MISSING receipt for the run
        gate_receipts.skip(DRIVER, "require-ci-success", "ci-deferred-to-release.yml")
        return DEFERRED
    sha = _run(["git", "rev-parse", "HEAD"]).stdout.strip()
    r = _run([sys.executable, SCRIPTS / "require_ci_success.py", "--sha", sha])
    return [] if r.returncode == 0 else [f"B6 exact-SHA CI success RED at {sha[:12]}:\n{_tail(r)}"]


FROZEN_QUARANTINE_FILES = (
    "crates/pyths_codegen_wasm/src/numrepr_frozen.rs",
    "crates/pyths_codegen_wasm/src/bridge_frozen.rs",
    "pythscribe/runtime/_frozen_marshal.py",
)
FROZEN_MARKERS = ("is_frozen", "frozen_float_return_arm", "jsToWasmExprFrozen", "FROZEN-493B")
FROZEN_SCAN_DIRS = ("crates", "pythscribe", "runtime", "verification")
FROZEN_SCAN_EXTS = (".rs", ".py", ".js", ".mjs", ".lean")


def gate_no_frozen_arm() -> list[str]:
    """#493a requirements §5 (r9): no release carries a frozen arm. RED iff (i) a quarantine
    file exists or (ii) a text scan of crates/ pythscribe/ runtime/ verification/ finds a
    frozen-arm marker (`is_frozen`, `frozen_float_return_arm`, `jsToWasmExprFrozen`, or the
    V7a sentinel `FROZEN-493B`). Mechanical and history-free; RED on the dev tree from #493a
    M0 until #493b deletes the freeze — the tag is blocked until then, by design. Paired by
    NC-Z10 (tests/pythscribe/test_pretag_no_frozen_arm.py)."""
    problems = []
    for rel in FROZEN_QUARANTINE_FILES:
        if (REPO / rel).exists():
            problems.append(f"frozen quarantine file exists: {rel}")
    for d in FROZEN_SCAN_DIRS:
        base = REPO / d
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file() or p.suffix not in FROZEN_SCAN_EXTS or "node_modules" in p.parts or "target" in p.parts:
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for n, line in enumerate(text.splitlines(), 1):
                hit = next((m for m in FROZEN_MARKERS if m in line), None)
                if hit:
                    problems.append(f"frozen arm marker `{hit}` at {p.relative_to(REPO).as_posix()}:{n}")
                    if len(problems) > 200:
                        problems.append("... (truncated)")
                        return problems
    return problems


# ---- #534 (CORE-MATH blob, C1): the five blob gates. Each script honours PYTHS_CRM_ROOT (the registry no-op
# controls run the registered entry over a corrupted COPY of the tree). A missing pinned toolchain is RED.
CRM = REPO / "scripts" / "crm"


def _crm_script(args: list, timeout: int = 1800) -> list[str]:
    # PYTHS_CRM_GATE=1: a build-defined control whose pinned toolchain is absent ERRORS here (never skips)
    r = _run([sys.executable, *args], env={**os.environ, "PYTHS_CRM_GATE": "1"}, timeout=timeout)
    return [] if r.returncode == 0 else [_tail(r)]


def gate_crm_blob_reproducible() -> list[str]:
    return _crm_script([CRM / "build_crm_blob.py", "--check"])


def _ci_defer() -> bool:
    """RELEASE_CI_DEFER=1: release.sh's fast path (RELEASING.md). Three rows below read it and leave an allow-listed
    SKIP receipt whose precondition the verifier checks, so without the switch the skip is RED. A fourth, `linc-table`,
    runs under it without its two host-bound equalities (see the row)."""
    return os.environ.get("RELEASE_CI_DEFER") == "1"


def gate_crm_source_provenance() -> list[str] | str:
    if _ci_defer():                                        # ci.yml runs it through scripts/pip_suite_gate.sh
        gate_receipts.skip(DRIVER, "crm-source-provenance", "public-ci")
        return DEFERRED
    return _crm_script([CRM / "provenance.py", "--check"])


def gate_crm_feature_scan() -> list[str] | str:
    if _ci_defer():                                        # ci.yml runs it through scripts/pip_suite_gate.sh
        gate_receipts.skip(DRIVER, "crm-feature-scan", "public-ci")
        return DEFERRED
    return _crm_script([CRM / "feature_scan.py"])


def gate_crm_flag_independence() -> list[str]:
    return _crm_script(["-m", "pytest", "tests/pythscribe/test_crm_flag_independence.py", "-q", "-p", "no:cacheprovider"])


def gate_crm_notices() -> list[str]:
    """The `pythscribe.notices` section text is a fresh derivation from the blob's attributed symbols
    (NC-C3: a component deleted from vendored.json leaves its symbols unattributed -> RED)."""
    return _crm_script([CRM / "crm_notices.py", "--check"])


def gate_crm_cast_trap() -> list[str]:
    return _crm_script(["-m", "pytest", "tests/pythscribe/test_crm_cast_trap.py", "-q", "-p", "no:cacheprovider"])


# #534 C6 (requirements §4.10; validation crm-js-*): the JS backend's correctly rounded routines. crm-js-fresh = the
# committed runtime/src/crm/<f>.js are what `pyths crm-runtime` generates (NC-C23); crm-js-host-math = the lint
# (NC-C22); crm-js = the JS lanes and the NC-C24 (c)/(e)/(f), NC-C26, NC-C28, NC-C30, P-C6/P-C7 controls.
def _pyths_bin() -> Path:
    return Path(os.environ.get("PYTHSCRIBE_PYTHS") or REPO / "target" / "release" / ("pyths.exe" if os.name == "nt" else "pyths"))


def gate_crm_js_fresh() -> list[str]:
    r = _run([_pyths_bin(), "crm-runtime", "--out", REPO / "runtime" / "src" / "crm", "--check"])
    return [] if r.returncode == 0 else [_tail(r)]


def gate_crm_js_host_math() -> list[str]:
    r = _run(["node", SCRIPTS / "crm_js_lint.mjs", "--root", REPO])
    return [] if r.returncode == 0 else [_tail(r)]


def gate_crm_js() -> list[str]:
    return _crm_script(["-m", "pytest", "tests/pythscribe/test_crm_js.py", "-q", "-p", "no:cacheprovider"])

# LINC (owner-approved H5, 2026-11-12): the inclusion table and its evidence (G1-G6: the evidence names the current
# runtime + binary hashes), and the generated sweep on the shipped binary with the Lean kernel's L8 verdict on the
# REAL call cells and every paired planted fault (tests/linc/controls.py).
def _linc_env() -> dict:
    return {**os.environ, "PYTHS_BIN": str(_pyths_bin()), "PYTHSCRIBE_PYTHS": str(_pyths_bin()),
            "PYTHS_ORACLE_PYTHON": os.environ.get("PYTHS_ORACLE_PYTHON") or sys.executable}


def gate_linc_table() -> list[str]:
    # The fast path (owner, 2026-12-27): G1-G4 alone, the table == its twins == the built runtime == the binary's lists.
    # G6 (the committed names == this interpreter's) and G5 (the sweep's evidence names this runtime and this binary)
    # hold only where the names and the sweep were recorded, CPython 3.14.7 on Linux: on the release machine (Windows)
    # both are RED by platform. They are checked with the LINC sweep, which the full path runs (RELEASING.md).
    how = "scripts/gen_linc.py --check --no-oracle" if _ci_defer() else "scripts/gen_linc.py --check --evidence"
    if _ci_defer():
        print("[linc-table] the fast path: G1-G4 and the names header; NOT RUN here: G6 (the oracle's names) and G5 (the "
              "sweep's evidence), which are checked on Linux with the LINC sweep", flush=True)
    r = _run([sys.executable, *how.split()], env=_linc_env())
    return [] if r.returncode == 0 else [_tail(r)]


def gate_linc_binding() -> list[str] | str:
    if _ci_defer():                                        # planted faults: a check of the LINC tooling, not of this cut
        gate_receipts.skip(DRIVER, "linc-binding", "controls-off-path")
        return DEFERRED
    # (sweep18b A62: with every control's anchor live again, tests/linc/controls.py measured 5 h 26 min on an idle
    # 4-CPU host (peak 2.6 GB); the 4 h budget killed it mid-control. A kill leaves that control's planted fault in
    # the runtime, so the budget is generous. 10 h (owner, 2026-12-23) was exceeded on a 4-CPU cloud host by the
    # linc0210 tree; 24 h, the owner's figure, 2026-12-25)
    r = _run([sys.executable, *"tests/linc/controls.py".split()], env=_linc_env(), timeout=24 * 3600)
    return [] if r.returncode == 0 else [_tail(r)]


def gates(tag: str, *, post_tag: bool, skip_wheel_build: bool) -> dict[str, Callable[[], list[str] | str]]:
    return {
        # #493a §5: the release-time freeze assertion (NC-Z10); RED while any frozen arm exists.
        "no-frozen-arm": gate_no_frozen_arm,
        "layout": gate_layout,
        "licenses": lambda: gate_licenses(skip_wheel_build),
        "versions": lambda: gate_versions(tag),
        "mirror-pin": lambda: gate_mirror_pin(tag, post_tag),
        "smoke": gate_smoke,
        "readme": gate_readme,
        "workflows": gate_workflows,
        "payloads": gate_payloads,
        "ci": lambda: gate_ci(post_tag),
        # #534 C1 (requirements §4.8): the blob gates (the source-provenance and feature-scan ones also run in
        # the pip suite gate, i.e. push CI)
        "crm-blob-reproducible": gate_crm_blob_reproducible,
        "crm-source-provenance": gate_crm_source_provenance,
        "crm-feature-scan": gate_crm_feature_scan,
        "crm-flag-independence": gate_crm_flag_independence,
        "crm-cast-trap": gate_crm_cast_trap,
        "crm-notices": gate_crm_notices,
        "crm-js-fresh": gate_crm_js_fresh,
        "crm-js-host-math": gate_crm_js_host_math,
        "crm-js": gate_crm_js,
        "linc-table": gate_linc_table,
        "linc-binding": gate_linc_binding,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pretag_gate.py", description=__doc__.split("\n\n")[0], allow_abbrev=False)  # opus r5 S-3
    ap.add_argument("tag", help="the tag about to be cut, e.g. v0.2.5")
    ap.add_argument("--only", nargs="*", default=None, help="run only these gates")
    ap.add_argument("--post-tag", action="store_true", help="L3: also resolve the Space mirror pin in a clean venv (after the public tag)")
    ap.add_argument("--skip-wheel-build", action="store_true", help="L2: skip the local wheel/sdist build (file-presence check only)")
    ns = ap.parse_args(argv)
    if not re.fullmatch(r"v\d+\.\d+\.\d+", ns.tag):
        print(f"pretag_gate: tag {ns.tag!r} must be v<X.Y.Z>", file=sys.stderr)
        return 2
    all_gates = gates(ns.tag, post_tag=ns.post_tag, skip_wheel_build=ns.skip_wheel_build)
    selected = ns.only if ns.only else list(all_gates)
    unknown = [g for g in selected if g not in all_gates]
    if unknown:
        print(f"pretag_gate: unknown gate(s) {unknown}; known: {list(all_gates)}", file=sys.stderr)
        return 2
    is_full = not ns.only  # B6: only a FULL run (every mandatory gate) is release-authorizing
    red: dict[str, list[str]] = {}
    deferred: list[str] = []
    for name in selected:
        problems = all_gates[name]()
        if problems == SKIPPED:
            deferred.append(name)
            print(f"[{name}] SKIPPED-PARTIAL -- its substantive half was skipped by a flag (e.g. --skip-wheel-build); "
                  "this run is NOT release-authorizing")
            continue
        if problems == DEFERRED:
            deferred.append(name)
            if name != "ci":
                print(f"[{name}] DEFERRED by RELEASE_CI_DEFER=1 -- not run here; scripts/gate_manifest.json says where it runs")
                continue
            print(f"[{name}] DEFERRED -- enforced in release.yml before publication (not runnable pre-commit here; "
                  "set GITHUB_REPOSITORY + a token and pass --post-tag to run it against the tagged commit)")
            continue
        print(f"[{name}] {'GREEN' if not problems else 'RED'}")
        if problems:
            red[name] = problems
    print(L4_CHECKLIST)
    if red:
        print(f"pretag_gate: RED ({len(red)} gate(s)) -- do NOT tag {ns.tag}:", file=sys.stderr)
        for name, problems in red.items():
            for x in problems:
                print(f"  [{name}] {x}", file=sys.stderr)
        return 1
    print(final_status(ns.tag, selected, is_full=is_full, deferred=deferred))
    return 0


def final_status(tag: str, selected: list[str], *, is_full: bool, deferred: list[str]) -> str:
    """The NON-RED terminal verdict line. `GREEN (release-authorizing)` is reserved for a FULL run in
    which EVERY mandatory gate actually RAN and passed -- a subset is DIAGNOSTIC, and a full run with a
    DEFERRED mandatory gate (e.g. exact-SHA CI, which release.yml enforces before publish) is
    PARTIAL/READY-EXCEPT-DEFERRED. Neither prints the authorizing GREEN (codex pass-3 operational: a
    full run with CI deferred used to print `GREEN (release-authorizing)`, contradicting the sentinel)."""
    # B6: a `--only` subset that passes is DIAGNOSTIC, never an unqualified release-authorizing GREEN
    # (the codex reproduction: `--only workflows` printed GREEN while the version guard was RED).
    if not is_full:
        return (f"pretag_gate: PARTIAL/DIAGNOSTIC -- the subset {selected} passed, but this is NOT a "
                f"release-authorizing GREEN. Run the FULL gate (`python scripts/pretag_gate.py {tag}`) before tagging.")
    if deferred:
        return (f"pretag_gate: PARTIAL/READY-EXCEPT-DEFERRED -- {len(selected) - len(deferred)} gate(s) passed but "
                f"{len(deferred)} MANDATORY gate(s) were DEFERRED ({deferred}) and did NOT run here (enforced in "
                f"release.yml before publication). This is NOT a release-authorizing GREEN -- run the deferred "
                f"gate(s) against the tagged commit (set GITHUB_REPOSITORY + a token, pass --post-tag) to authorize {tag}.")
    return (f"pretag_gate: GREEN (release-authorizing) -- all {len(selected)} gates for {tag} ran and passed; "
            f"L4 is the manual checklist line above")


if __name__ == "__main__":
    # the receipt runner (opus r7 B-2): this process is re-run as a child; the parent verifies the child's receipts
    # for a FULL run (a `--only` subset is diagnostic and never release-authorizing: not verified, said so)
    gate_receipts.enter_python(DRIVER, verify_run="--only" not in sys.argv[1:])
    sys.exit(main())
