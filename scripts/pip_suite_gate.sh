#!/usr/bin/env bash
# pip_suite_gate.sh — THE single authority for the pythscribe pip gate.
#
# Runs the FULL `pytest tests/pythscribe` suite with the exact prerequisites and env the
# gate needs, in an ISOLATED venv. Invoked by BOTH:
#   * scripts/release.sh Phase 6  — on the SCRUBBED public tree, fail-closed, BEFORE any push
#   * .github/workflows/ci.yml     — in parallel pieces (scripts/pip_shard_run.py runs a copy of this script, up to its
#                                    pytest line, with a share of its steps and tests; `pythscribe pip gate` is the verdict over all)
# so the local release gate and CI cannot drift. (v0.2.5 lesson: the pip suite lived ONLY in
# ci.yml — a brand-new job that had never run — so it gated NOTHING until tag time; 50+
# failures surfaced only on the mirror. A new CI gate MUST also be a local release gate.)
#
# Env overrides:
#   PIP_GATE_PYTHON   base interpreter to build the venv from (default: `py -3.14`; CI: `python`)
#   PIP_GATE_VENV     venv dir (default: sibling of the tree, per-tree so `-e .` stays correct)
#   PIP_GATE_WITH_DEPS=1  pass `--with-deps` to `playwright install` (Linux CI; needs sudo/apt)
#   PIP_GATE_BROWSERS  the browsers playwright installs (default: `chromium`; ci.yml: `chromium firefox webkit`, the last
#                      two for tests/pythscribe/strings/test_a4r_boundary.py)
#   PIP_GATE_VENV_ORACLE=1  the pytest line's CPython oracle is this venv's own 3.14 (exports PYTHS_ORACLE_PYTHON; ci.yml).
#                      Default: not set, and each reader falls back to `py -3.14` or `python3.14`
#   PIP_GATE_FAST=1   INCREMENTAL: reuse the venv/deps/crate-cache from a prior FULL run — skips
#                     cargo fetch + venv create + pip install + playwright install. Still does the
#                     (incremental) compiler build + artifact byte-identity + payload prep + pytest.
#                     Use for tight edit->test loops AFTER one full run has provisioned everything.
#   PIP_GATE_PYTEST_PATHS  pytest target(s) (default: `tests/pythscribe tests/assurance`) — narrow to one file for
#                          incremental testing, e.g. `tests/pythscribe/test_streamlit_callback_e2e.py`
#   PIP_GATE_PYTEST_ARGS  extra args appended to the pytest invocation (e.g. `-k test_m0 -x`)
#   PIP_GATE_BINARYEN_VERSION  binaryen release to provision when no `wasm-opt` is resolvable
#                              (default: version_123; a GitHub release tarball into $VENV/binaryen)
#
# binaryen `wasm-opt` is a REQUIRED oracle of the M3 optimizer gates (F2/F3/F4/F5/F6/F10 FAIL under
# PYTHSCRIBE_REQUIRE_ORACLE=1 without it). The setup path provisions it (apt on Linux when sudo is
# non-interactive, else the pinned release tarball into $VENV/binaryen); the committed-artifact
# rebuild below runs with the optimizer OFF (the `.no-wasm-opt` sentinel) so committed artifacts stay
# UNOPTIMIZED + byte-identical while the M3 tests use the real wasm-opt in their own temp dirs.
#
# The A.4-U unicode tests (tests/pythscribe/unicode, spec 25-09-26-lib-full-unicode-strings; review r1 B2 + D1) REQUIRE
# oracles no CI image provides: Bun + Deno (~700 SPOT/PBT rows FAIL without them under PYTHSCRIBE_REQUIRE_ORACLE=1) and
# CPython 3.10/3.11/3.12/3.13 + the exact 3.14.7 (the per-minor divergence lists). scripts/provision_oracles.py (the
# ONE authority for their pinned versions + sha256s) fetches them on a full run into $VENV/jshosts/<host> and
# $VENV/oracles/cpython-<minor>; in both modes the hosts are PREPENDED to PATH, PYTHSCRIBE_ORACLE_ROOT=$VENV/oracles is
# exported (the harness then uses ONLY those interpreters), and `--verify` refuses the run unless every pinned oracle
# is in place at its exact version -- the same pinned, never-ambient rule as binaryen (the CI YAML is frozen, so this
# script, which CI runs, is where they are provisioned).
#
# Incremental example (after one full run):
#   PIP_GATE_FAST=1 PIP_GATE_PYTEST_PATHS=tests/pythscribe/test_wheel_m2.py \
#     PIP_GATE_PYTEST_ARGS="-k doctor" bash scripts/pip_suite_gate.sh
set -euo pipefail
# RECEIPTS (opus r7 B-2): the two registered gates of this script (the scaffolder payload and the pytest BODY) are
# `gate <id> <cmd>` lines that write PASS receipts; run standalone the runner verifies them after this
# script exits, run from release.sh Phase 6 they are verified in release.sh's run. A pytest line hidden behind
# `if command -v twine; then ... fi` on a twine-less host leaves no pip-suite-pytest receipt -> RED, whatever the
# trailer prints (the fault drill plants exactly that mutant).
export PYTHS_RECEIPTS_PYTHON="${PIP_GATE_PYTHON:-py -3.14}"
source "$(dirname "${BASH_SOURCE[0]}")/gate_lib.sh"; gate_run_enter "$@"

ROOT="$(git rev-parse --show-toplevel)"; cd "$ROOT"
ORACLE="${PIP_GATE_PYTHON:-py -3.14}"
# THE evidence gate (spec 25-09-26 unified-evidence-schema, req 8) -- the FIRST step, before any
# venv / FAST / pytest-path logic, so no PIP_GATE_* variable can skip it: the stdlib-only validator
# + selftest over assurance/ (public profile; a depth-1 CI clone is deepened by the script, never
# passed on missing history). $ORACLE is unquoted ON PURPOSE (`py -3.14` is two words).
gate evidence-gate bash scripts/evidence_gate.sh public "$ROOT" $ORACLE
# Normalized (no `..`): `test -d` resolves `..` but a PATH entry containing `..` does NOT resolve via
# `command -v`, so a `$ROOT/../` venv silently hid the provisioned $VENV/binaryen/bin in FAST mode.
VENV="${PIP_GATE_VENV:-$(dirname "$ROOT")/.pipgate-venv-$(basename "$ROOT")}"
# Anchor a relative PIP_GATE_VENV to the invocation cwd ONCE, so every later use (incl. the
# `cd "$VENV"` in provision_binaryen) sees one absolute path (codex lock-free check).
case "$VENV" in /*|[A-Za-z]:*) ;; *) VENV="$PWD/$VENV" ;; esac
BINARYEN_VERSION="${PIP_GATE_BINARYEN_VERSION:-version_123}"
banner() { echo; echo "-------------------- pip-gate: $* --------------------"; }

# A binaryen provisioned by a prior full run lives beside the venv; put it on PATH in BOTH modes
# (FAST reuses it exactly like the venv), PREPENDED so the pinned build wins over any ambient wasm-opt.
# NOTE: convert to a unix-style path first -- a Windows `C:/...` PATH entry contains a colon that
# Git Bash's PATH parser treats as the `:` separator, silently corrupting the entry (cygpath is a
# no-op / absent on Linux CI, where paths have no drive-letter colon).
_pathify() { if command -v cygpath >/dev/null 2>&1; then cygpath -u "$1"; else printf '%s' "$1"; fi; }
# PREPEND (not append): the PINNED wasm-opt must WIN over any ambient one so every environment runs
# the SAME binaryen version -- the M2/M3 optimizer tests are version-sensitive (id + behavior), and an
# apt `/usr/bin/wasm-opt` (a) is a DIFFERENT version and (b) sits in a system dir the absent-optimizer
# tests cannot strip from PATH (they only remove $VENV/binaryen), so it breaks BOTH present and absent
# expectations. Keeping wasm-opt exclusively under $VENV/binaryen keeps it version-pinned AND strippable.
[ -d "$VENV/binaryen/bin" ] && export PATH="$(_pathify "$VENV/binaryen/bin"):$PATH"

# A native (non-MSYS) program needs a drive-letter path, never Git Bash's `/c/...` form (no-op on Linux/macOS).
_nativepath() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }

_has_wasm_opt() { [ -x "$1/bin/wasm-opt" ] || [ -x "$1/bin/wasm-opt.exe" ]; }
provision_binaryen() {
  # ALWAYS the pinned GitHub release tarball into $VENV/binaryen -- NEVER apt (`/usr/bin`): apt's
  # version drifts (CI's is 108 vs the pinned 123) AND /usr/bin is unstrippable by the absent-optimizer
  # tests. One pinned, strippable, per-venv wasm-opt everywhere (local + CI).
  local os arch tag
  case "$(uname -s)" in
    Linux)  os=linux ;;
    Darwin) os=macos ;;
    MINGW*|MSYS*|CYGWIN*|Windows_NT) os=windows ;;
    *) echo "pip-gate: cannot provision binaryen for $(uname -s); install wasm-opt on PATH" >&2; return 1 ;;
  esac
  case "$(uname -m)" in
    x86_64|amd64) arch=x86_64 ;;
    aarch64|arm64) if [ "$os" = macos ]; then arch=arm64; else arch=aarch64; fi ;;
    *) echo "pip-gate: cannot provision binaryen for $(uname -m); install wasm-opt on PATH" >&2; return 1 ;;
  esac
  tag="binaryen-${BINARYEN_VERSION}-${arch}-${os}"
  local url="https://github.com/WebAssembly/binaryen/releases/download/${BINARYEN_VERSION}/${tag}.tar.gz"
  # LOCK-FREE BY CONSTRUCTION (#498/#482 r15; replaces the r13/r14 mkdir lock + stale-lock recovery, whose displaced-lock
  # restore could strand its own owner -- codex r14). Every provisioner fetches + extracts into its OWN private staging
  # dir under $VENV, then PUBLISHES with ONE atomic os.rename(stage, $VENV/binaryen), which never nests: it FAILS when
  # the target exists (Windows: any; POSIX: a non-empty dir). On failure: a COMPLETE target is reused (our stage is
  # discarded); an INCOMPLETE one (a failed legacy extraction) is renamed aside INTO OUR stage (one racer wins that
  # rename) and publication is retried. The aside is identity-checked (st_dev/st_ino of the dir inspected): if the rename
  # took anything else -- or a complete tree -- it is renamed straight back. We delete only our own stage (and what we
  # moved into it). No lock, no waiting beyond a bounded rename-retry loop. tar runs INSIDE the staging dir on RELATIVE
  # names (r11 C1: Git Bash's GNU tar reads a `C:/...` archive path as host:path; bsdtar on macOS has no --force-local),
  # and Python runs with cwd=$VENV on RELATIVE names too (a Git Bash `/c/...` path means nothing to a native python).
  if _has_wasm_opt "$VENV/binaryen"; then
    echo "[binaryen] a complete install is already published in $VENV/binaryen (another run provisioned it)"
  else
  echo "[binaryen] fetching $url"
  local stage rc=0 vpy="$VENV/bin/python"   # the venv interpreter (resolved as $VPY is, by its known binary name)
  [ -f "$VENV/Scripts/python.exe" ] && vpy="$VENV/Scripts/python.exe"
  stage="$(mktemp -d "$VENV/.binaryen-stage.XXXXXX")" || return 1
  if ! curl -fsSL --retry 3 -o "$stage/binaryen.tar.gz" "$url" || ! mkdir -p "$stage/binaryen" || \
     ! ( cd "$stage" && tar -xzf binaryen.tar.gz -C binaryen --strip-components=1 ); then
    echo "pip-gate: fetching / extracting $url failed" >&2; rm -rf "$stage"; return 1
  fi
  _has_wasm_opt "$stage/binaryen" || { echo "pip-gate: the binaryen archive has no bin/wasm-opt" >&2; rm -rf "$stage"; return 1; }
  ( cd "$VENV" && "$vpy" -c '
import os, sys, time
stage = sys.argv[1]; src = os.path.join(stage, "binaryen"); final = "binaryen"
def complete(d):
    return any(os.path.isfile(os.path.join(d, "bin", n)) for n in ("wasm-opt", "wasm-opt.exe"))
for attempt in range(100):
    try:
        os.rename(src, final)        # atomic; never nests; fails if final exists (non-empty on POSIX)
        print("[binaryen] published " + final); sys.exit(0)
    except OSError:
        pass
    try:
        seen = os.stat(final)
    except FileNotFoundError:
        continue                     # vacated meanwhile: retry the publish
    if complete(final):
        print("[binaryen] a complete install was published concurrently; reusing it"); sys.exit(2)
    aside = os.path.join(stage, "incomplete.%d" % attempt)
    try:
        os.rename(final, aside)      # one racer wins; the loser just retries
    except OSError:
        time.sleep(0.05); continue
    got = os.stat(aside)
    if (got.st_dev, got.st_ino) != (seen.st_dev, seen.st_ino) or complete(aside):
        try:
            os.rename(aside, final)  # not the incomplete dir we inspected: put it straight back
        except OSError:
            pass                     # final was re-published (complete by construction); ours is a private copy
    else:
        print("[binaryen] set an INCOMPLETE " + final + " aside for replacement")
sys.stderr.write("pip-gate: could not publish binaryen after 100 attempts\n"); sys.exit(1)
' "${stage##*/}" ) || rc=$?
  rm -rf "$stage"
  [ "$rc" -eq 0 ] || [ "$rc" -eq 2 ] || { echo "pip-gate: publishing binaryen into $VENV/binaryen failed (rc=$rc)" >&2; return 1; }
  fi
  _has_wasm_opt "$VENV/binaryen" || { echo "pip-gate: binaryen was not provisioned into $VENV/binaryen" >&2; return 1; }
  export PATH="$(_pathify "$VENV/binaryen/bin"):$PATH"
}

# Spine M5 (R-A3-2, the two-host engine gate): the Chicory jars the JVM leg of
# tests/pythscribe/data_engine/test_two_host.py runs on, pinned by Maven coordinate + sha256. This table is THE pin
# authority (the test reads it back and re-verifies every jar). Chicory 1.7.5's pom declares asm 9.9.1 for the
# compiler module. A JDK (java + javac) is a REQUIRED oracle: without one the gate FAILS here, never skips.
CHICORY_JARS=(
  "com.dylibso.chicory:wasm:1.7.5 16558a66bac04f7e00ea06950f52d87ce2cfff535a54bac2115f2c13e0b3050b"
  "com.dylibso.chicory:runtime:1.7.5 cdbb2bd4e353eacff78da5dd3454694316eaa6d2950aab3d1517dca41ae4a0b2"
  "com.dylibso.chicory:compiler:1.7.5 1a54cc0b3a79aa914f7f2fa5e7b7ed902702f3ce7aa155ec0cfc74b386a97377"
  "org.ow2.asm:asm:9.9.1 6f3828a215c920059a5efa2fb55c233d6c54ec5cadca99ce1b1bdd10077c7ddd"
  "org.ow2.asm:asm-commons:9.9.1 c2319e014ce7199f2b7f7d56d6bb991863168c3f4b6cd6c9f542a4937ef7ef88"
  "org.ow2.asm:asm-util:9.9.1 c5ebbbeaf68126af094b42fa4800f59bc4413abd02d95b9aefad722cd257e207"
  "org.ow2.asm:asm-tree:9.9.1 0f3555096b720b820bbacab0b515589bee0200bee099bda14c561738ae837ba1"
  "org.ow2.asm:asm-analysis:9.9.1 6260bffc8ec008dd1b713702c7994e2c94d188a3da5bef9e87278a16df6a7522"
)
_sha256() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }
# Fetch every pinned jar into $VENV/chicory (a jar already there with the pinned sha256 is reused). Each download
# lands in a private temp name and is renamed into place only after its sha256 matches the pin.
provision_chicory() {
  mkdir -p "$VENV/chicory"
  local entry coord sha group artifact version jar url
  for entry in "${CHICORY_JARS[@]}"; do
    read -r coord sha <<<"$entry"
    IFS=: read -r group artifact version <<<"$coord"
    jar="$artifact-$version.jar"
    if [ -f "$VENV/chicory/$jar" ] && [ "$(_sha256 "$VENV/chicory/$jar")" = "$sha" ]; then
      echo "[chicory] reusing $jar"; continue
    fi
    # Maven Central and its mirrors serve the same bytes; the sha256 pin, not the host, decides. Google's mirror is
    # asked first: Maven Central's two names are one service, and it answers 429 to hosted CI runners for minutes at a
    # time (fifteen jobs fetch at once), which no wait between tries got past.
    url="maven2/${group//.//}/$artifact/$version/$jar"
    echo "[chicory] fetching $url"
    curl -fsSL --retry 3 --retry-delay 5 --retry-all-errors -o "$VENV/chicory/$jar.part" "https://maven-central.storage-download.googleapis.com/$url" \
      || curl -fsSL --retry 8 --retry-delay 20 --retry-all-errors -o "$VENV/chicory/$jar.part" "https://repo1.maven.org/$url" \
      || curl -fsSL --retry 8 --retry-delay 20 --retry-all-errors -o "$VENV/chicory/$jar.part" "https://repo.maven.apache.org/$url" \
      || { echo "pip-gate: fetching $url failed" >&2; rm -f "$VENV/chicory/$jar.part"; return 1; }
    [ "$(_sha256 "$VENV/chicory/$jar.part")" = "$sha" ] \
      || { echo "pip-gate: $jar does not match its pinned sha256 $sha" >&2; rm -f "$VENV/chicory/$jar.part"; return 1; }
    mv -f "$VENV/chicory/$jar.part" "$VENV/chicory/$jar"
  done
}
# Both modes: a JDK on PATH and every pinned jar in place at its sha256, else exit 2 (the binaryen rule).
verify_chicory() {
  command -v java >/dev/null 2>&1 && command -v javac >/dev/null 2>&1 \
    || { echo "pip-gate: a JDK (java + javac on PATH) is required for the two-host engine gate (Chicory)" >&2; return 1; }
  local entry coord sha group artifact version jar
  for entry in "${CHICORY_JARS[@]}"; do
    read -r coord sha <<<"$entry"
    IFS=: read -r group artifact version <<<"$coord"
    jar="$VENV/chicory/$artifact-$version.jar"
    [ -f "$jar" ] && [ "$(_sha256 "$jar")" = "$sha" ] \
      || { echo "pip-gate: $jar is missing or does not match its pinned sha256" >&2; return 1; }
  done
  echo "[chicory] ${#CHICORY_JARS[@]} pinned jars verified in $VENV/chicory; JDK: $(command -v javac)"
}

# Spine M5 (R-A3-2): THE required coverage of the two-host engine gate, pinned HERE, independently of the test's own
# corpus, leg list and count constant. The positive test writes one executed-case marker per (leg, kernel) from the
# records each leg actually returned and that compared equal, then a completion marker after its last assertion; a
# run whose pytest selection covers the test file must hold every marker below, else the gate FAILS (a skipped,
# deselected or emptied positive test, a dropped leg or a shrunken corpus can never pass as green).
TWO_HOST_TEST="tests/pythscribe/data_engine/test_two_host.py"
TWO_HOST_POSITIVE="test_two_host_kernels_byte_identical_on_wasmtime_and_chicory"
TWO_HOST_LEGS=(wasmtime chicory-interp chicory-compiler)
TWO_HOST_KERNELS=(bang bnot dbl div fresh_nan imix kind luhn opt_int payoff pos slen total_row trunc)
# The marker file $1 against the pinned inventory: every (leg, kernel) and the completion marker, else RED.
check_two_host_markers() {
  local f="$1" leg k missing=()
  grep -qxF "complete	$TWO_HOST_POSITIVE" "$f" 2>/dev/null || missing+=("complete:$TWO_HOST_POSITIVE")
  for leg in "${TWO_HOST_LEGS[@]}"; do
    for k in "${TWO_HOST_KERNELS[@]}"; do
      grep -qxF "case	$leg	$k" "$f" 2>/dev/null || missing+=("$leg:$k")
    done
  done
  if [ "${#missing[@]}" -ne 0 ]; then
    echo "pip-gate: TWO-HOST COVERAGE RED: ${#missing[@]} required executed-case marker(s) missing: ${missing[*]}" >&2
    return 1
  fi
  echo "[two-host] coverage: ${#TWO_HOST_KERNELS[@]} pinned kernels x ${#TWO_HOST_LEGS[@]} legs executed, $TWO_HOST_POSITIVE completed"
}

banner "compiler (cargo build --release --bin pyths)"
cargo build --release --bin pyths
BIN="$ROOT/target/release/pyths"; [ -f "$BIN.exe" ] && BIN="$BIN.exe"
[ -f "$BIN" ] || { echo "pip-gate: compiler not found at $BIN" >&2; exit 1; }

# spine M1 (spec 23-09-26 V-EH-M): the settleCall mutation controls need a `pyths` built with the
# `test-faults` feature (`--test-fault NAME`). A SEPARATE target dir, so the shipped release binary
# above never carries the flag (tests/pythscribe/test_settle_call_m1.py asserts the release one
# REJECTS it). A REQUIRED oracle: a missing one FAILS the M1 controls, never skips them.
banner "compiler with the test-faults feature (target/test-faults, never shipped)"
cargo build --release --bin pyths --features pyths_cli/test-faults --target-dir "$ROOT/target/test-faults"
TF_BIN="$ROOT/target/test-faults/release/pyths"; [ -f "$TF_BIN.exe" ] && TF_BIN="$TF_BIN.exe"
[ -f "$TF_BIN" ] || { echo "pip-gate: test-faults compiler not found at $TF_BIN" >&2; exit 1; }
export PYTHSCRIBE_PYTHS_TEST_FAULTS="$TF_BIN"
# ...and the in-crate half of those controls (the marshalling-table binding's own paired negative:
# `glue_no_boundary_reroute` makes the fixture derivation panic; every body fault applies), which
# only compiles under the feature -- `cargo test --workspace` alone never runs it (same target dir).
# Spine 2.7a M-B/M-C: the same feature-only half of the `exports`-writer and optimizer-rule controls
# (`abi_rows_dropped`, `constant_section_reappend`, the mutates faults through the SHIPPED section).
cargo test --release -p pyths_codegen_wasm --features test-faults --test settle_call_m1 --test abi_section   --test list_params_shipped_2_7a --target-dir "$ROOT/target/test-faults"

# venv python path — computed regardless of mode (FAST reuses a venv from a prior full run)
VPY="$VENV/bin/python"; [ -f "$VENV/Scripts/python.exe" ] && VPY="$VENV/Scripts/python.exe"

if [ "${PIP_GATE_FAST:-0}" = "1" ]; then
  banner "FAST mode — reusing venv + deps + crate cache from a prior full run ($VENV)"
  [ -x "$VPY" ] || { echo "pip-gate FAST: no venv at $VENV — run a full gate once first (drop PIP_GATE_FAST)" >&2; exit 2; }
else
  banner "cross-target crate cache (M5 third-party closure: cargo metadata --offline per target)"
  # The M5 inventory test runs `cargo metadata --offline --filter-platform <triple>` for EACH of
  # the 5 release targets; the windows/macos-only crates (e.g. anstyle-wincon) are absent from the
  # host build's registry cache, so pre-fetch every target's graph while online.
  cargo fetch --target aarch64-apple-darwin --target aarch64-unknown-linux-gnu \
              --target x86_64-apple-darwin --target x86_64-pc-windows-msvc \
              --target x86_64-unknown-linux-gnu

  banner "isolated venv + deps ($VENV)"
  $ORACLE -m venv "$VENV"
  # re-resolve the venv interpreter NOW that the venv exists: on Windows a FRESH venv dir had no Scripts/python.exe
  # when $VPY was computed above, so a first full run resolved to the POSIX bin/python and died 127 (#498/#482 r9,
  # found by the scrubbed-tree run; a previously provisioned venv never showed it)
  VPY="$VENV/bin/python"; [ -f "$VENV/Scripts/python.exe" ] && VPY="$VENV/Scripts/python.exe"
  "$VPY" -m pip install -q --upgrade pip
  # gradio_wasmfunction is VENDORED into the wheel (M1.5 §E) — NEVER install it as a separate
  # distribution (that makes test_p3 RED). `build`+`setuptools`: the M1 sdist gate needs them
  # (3.14 venvs no longer ship setuptools). numba+streamlit ride in the `test` extra.
  "$VPY" -m pip install -e ".[gradio,test]" build setuptools
  # gmpy2 (MPFR, the second correctly rounded reference: tests/pythscribe/crm/cr_ref_mpfr.py and the engine libm-rate
  # suites) is a gate-environment oracle, not a package dependency: provisioned HERE at the ONE pin the data engine's
  # floor leg already carries (floor_requirements.txt), never ambient; its absence fails the gated tests, never skips.
  GMPY2_PIN="$(grep -E '^gmpy2==[0-9.]+$' tests/pythscribe/data_engine/floor_requirements.txt)" \
    || { echo "pip-gate: no exact gmpy2 pin in tests/pythscribe/data_engine/floor_requirements.txt" >&2; exit 2; }
  "$VPY" -m pip install -q "$GMPY2_PIN"
  if [ "${PIP_GATE_WITH_DEPS:-0}" = "1" ]; then
    "$VPY" -m playwright install --with-deps ${PIP_GATE_BROWSERS:-chromium}
  else
    "$VPY" -m playwright install ${PIP_GATE_BROWSERS:-chromium}
  fi

  banner "binaryen wasm-opt (M3 optimizer oracle) — pinned $BINARYEN_VERSION, never ambient/apt"
  # Always resolve to the PINNED build under $VENV/binaryen (prepended to PATH above). Reuse it if a
  # prior full run already fetched it into this venv; otherwise fetch. NEVER fall through to an ambient
  # system wasm-opt (e.g. an apt `/usr/bin/wasm-opt`): it is the wrong version AND unstrippable, which
  # is precisely what breaks the version-sensitive M2/M3 tests on CI. Pinning here is the whole point.
  if _has_wasm_opt "$VENV/binaryen"; then
    echo "[binaryen] reusing pinned $VENV/binaryen/bin/wasm-opt ($("$VENV/binaryen/bin/wasm-opt" --version 2>/dev/null || echo '?'))"
  else
    provision_binaryen
  fi

  banner "Bun + Deno + CPython 3.10-3.14.7 (A.4-U unicode oracles) -- pinned by scripts/provision_oracles.py, never ambient"
  "$VPY" scripts/provision_oracles.py --venv "$(_nativepath "$VENV")"

  banner "the data engine's floor leg: a venv on the pinned CPython 3.12 + tests/pythscribe/data_engine/floor_requirements.txt"
  # The PyFlink / Databricks floor (Python 3.12, pandas 2.2, pyarrow 20), built from the PINNED 3.12 the line above
  # provisioned (never an ambient interpreter); tests/pythscribe/data_engine/test_floor_leg.py runs the data engine's
  # floor suite in it (REQUIRED under PYTHSCRIBE_REQUIRE_ORACLE) and checks every pin before it trusts the leg.
  # (the layout of scripts/provision_oracles.py `cpython_exe`: <root>/cpython-<minor>/bin/python3, python.exe on Windows)
  FLOOR_BASE="$VENV/oracles/cpython-3.12/bin/python3"; [ -f "$VENV/oracles/cpython-3.12/python.exe" ] && FLOOR_BASE="$VENV/oracles/cpython-3.12/python.exe"
  rm -rf "$VENV/floor"
  "$FLOOR_BASE" -m venv "$VENV/floor"
  FLOOR_PY="$VENV/floor/bin/python"; [ -f "$VENV/floor/Scripts/python.exe" ] && FLOOR_PY="$VENV/floor/Scripts/python.exe"
  "$FLOOR_PY" -m pip install -q --upgrade pip
  "$FLOOR_PY" -m pip install -q -r tests/pythscribe/data_engine/floor_requirements.txt

  banner "Chicory (the JVM host of the two-host engine gate) -- pinned jars, never ambient"
  provision_chicory || exit 2
fi

# Node's `playwright`, for the tests that start a browser from Node (`require("playwright")`): the driver inside this
# venv's own Python package, so the version whose browsers the lines above installed. NODE_PATH is SET, not extended: a
# package installed on the machine that runs the gate is not what a test finds, so a test that needs one is RED here too.
# NODE-PLAYWRIGHT-BEGIN (tests/pythscribe/test_ci_pip_pieces.py executes this block)
mkdir -p "$VENV/node/node_modules/playwright"
printf 'module.exports = require("%s");\n' \
  "$("$VPY" -c 'import pathlib, playwright; print((pathlib.Path(playwright.__file__).parent / "driver/package").as_posix())')" \
  > "$VENV/node/node_modules/playwright/index.js"
export NODE_PATH="$(_nativepath "$VENV/node/node_modules")"
node -e 'const p = require("playwright").chromium.executablePath(); if (!require("fs").existsSync(p)) throw new Error("no browser at " + p)' \
  || { echo "pip-gate: Node cannot start the venv's Playwright (FAST mode reuses the browsers of a full run -- run one)" >&2; exit 2; }
# NODE-PLAYWRIGHT-END

# The M3 gates REQUIRE the real optimizer (PYTHSCRIBE_REQUIRE_ORACLE=1 turns its absence into a
# FAILURE, never a skip) -- fail here, loudly, rather than 6 tests deep.
command -v wasm-opt >/dev/null 2>&1 \
  || { echo "pip-gate: binaryen \`wasm-opt\` is not resolvable (FAST mode reuses \$VENV/binaryen from a full run -- run one, or install wasm-opt on PATH)" >&2; exit 2; }
echo "[binaryen] wasm-opt = $(command -v wasm-opt) ($(wasm-opt --version))"
# The pinned oracles, in both modes (FAST reuses a prior full run's): the JS hosts PREPENDED to PATH, the CPython root
# exported for the harness, then verified -- PATH must resolve `bun` / `deno` to exactly $VENV/jshosts/<host> and every
# pinned CPython must sit under $VENV/oracles at its exact patch. Fail here, loudly, not hundreds of rows deep.
for _host in bun deno; do export PATH="$(_pathify "$VENV/jshosts/$_host"):$PATH"; done
export PYTHSCRIBE_ORACLE_ROOT="$(_nativepath "$VENV/oracles")"
"$VPY" scripts/provision_oracles.py --venv "$(_nativepath "$VENV")" --verify \
  || { echo "pip-gate: the pinned oracles are not in place (FAST mode reuses \$VENV/jshosts + \$VENV/oracles from a full run -- run one)" >&2; exit 2; }
verify_chicory || { echo "pip-gate: the Chicory leg is not in place (FAST mode reuses \$VENV/chicory from a full run -- run one)" >&2; exit 2; }
export PYTHSCRIBE_CHICORY_JARS="$(_nativepath "$VENV/chicory")"

# The floor leg's interpreter, in both modes (FAST reuses a prior full run's $VENV/floor); a missing one fails here.
FLOOR_PY="$VENV/floor/bin/python"; [ -f "$VENV/floor/Scripts/python.exe" ] && FLOOR_PY="$VENV/floor/Scripts/python.exe"
[ -f "$FLOOR_PY" ] || { echo "pip-gate: the data engine's floor leg venv is not in place at $VENV/floor (FAST mode reuses it from a full run -- run one)" >&2; exit 2; }
export PYTHSCRIBE_FLOOR_PYTHON="$(_nativepath "$FLOOR_PY")"
# Where the floor leg's child writes its completion evidence (tests/pythscribe/data_engine/floor_leg.py); deleted here
# so only THIS run's child can have written it. It is judged at the END of the pip suite's session, outside the leg's
# runner (tests/pythscribe/conftest.py -> floor_leg.session_guard), and REQUIRED in a FULL run (PYTHSCRIBE_FLOOR_REQUIRED
# below): a skipped or emptied runner, or a child that ran zero or fewer tests, turns the pytest body RED.
FLOOR_RESULTS="$VENV/floor-results.json"; rm -f "$FLOOR_RESULTS"
export PYTHSCRIBE_FLOOR_RESULTS="$(_nativepath "$FLOOR_RESULTS")"

export PYTHSCRIBE_PYTHS="$BIN"

banner "committed-artifact byte-identical rebuild (forced, optimizer OFF)"
# The compiler stamp / any codegen change invalidates committed example __pythscribe__/ artifacts;
# rebuild with the just-built compiler and assert byte-identity (L1 layout gate + E2E use these).
# Committed artifacts are UNOPTIMIZED by contract: the rebuild runs with the optimizer OFF via the
# sanctioned sentinel (`PYTHS_WASM_OPT=<abs>/.no-wasm-opt` -> a SILENT `none`, manifest identical to
# an optimizer-free machine's; pythscribe/build/optimizer.py::NO_WASM_OPT_NAME, gate F10) so the
# wasm-opt provisioned above for the M3 tests cannot turn this rebuild into an optimized (drifted) one.
NO_OPT_SENTINEL="$ROOT/$COMMITTED_ARTIFACT_NO_OPT_NAME"   # RELPREP2 R1: the ONE name (gate_lib.sh), shared with release.sh Phase 3
[ -e "$NO_OPT_SENTINEL" ] && { echo "pip-gate: $NO_OPT_SENTINEL exists; the OFF sentinel must be a MISSING path" >&2; exit 1; }
DIRS="$(git ls-files '**/__pythscribe__/**/manifest.json' | sed -E 's#/__pythscribe__/.*##' | sort -u)"
for d in $DIRS; do
  [ -f "$d/kernels.py" ] || continue
  echo "[artifacts] rebuild $d/kernels.py"
  PYTHS_WASM_OPT="$NO_OPT_SENTINEL" "$VPY" -m pythscribe.build --force "$d/kernels.py"
done
git diff --exit-code -- $(printf '%s/__pythscribe__ ' $DIRS) \
  || { echo "pip-gate: committed artifacts drifted from the compiler output — rebuild + commit" >&2; exit 1; }

banner "scaffolder payload (M7 gate needs dist/scaffolder-payload)"
# #534 C1: the two CORE-MATH blob gates that need no toolchain run here too (the ONE shared authority = push CI)
gate crm-source-provenance "$VPY" scripts/crm/provenance.py --check
gate crm-feature-scan "$VPY" scripts/crm/feature_scan.py
# A.4 A4-O O.4 (V-A4-7): the UTF-8 deviation law bound to the SHIPPED `str.find` kernel (wasmtime + node glue == the
# Lean transliteration == CPython; both arms counted; the M1/M2/M4 + pin-dropped selftests RED in the same run)
PYTHSCRIBE_REQUIRE_ORACLE=1 gate utf8-find-shipped-binding "$VPY" verification/utf8_find_shipped_binding.py
# spine ML L.1 (V-L1): the B1 overflow fold bound to the SHIPPED engine=wasm + CPython (false world engine_ovf_ignore RED)
PYTHSCRIBE_REQUIRE_ORACLE=1 gate engine-b1-shipped-binding "$VPY" verification/engine_b1_shipped_binding.py
# spine ML L.2 (V-L2): the B2 missingness fold bound to the SHIPPED engine=wasm + live pandas 3.0.x (false worlds RED)
PYTHSCRIBE_REQUIRE_ORACLE=1 gate engine-b2-shipped-binding "$VPY" verification/engine_b2_shipped_binding.py
gate prepare-payloads "$VPY" scripts/prepare_release_payloads.py
# nanprop r6: THE shared exact sweep judge's mutation self-test (not under PYTEST_PATHS: tests/sweep_judge)
gate sweep-judge-selftest "$VPY" -m pytest -q tests/sweep_judge
# DIFFKIT: the shared validation toolkit's acceptance proxy (not under PYTEST_PATHS: tests/differential). Its oracle
# is THIS venv's interpreter (pandas / numpy at the gate's pins): the default `python` is ambient and may lack them,
# which turned the routed-lane control RED for a missing module, not for the property (sweep18)
PYTHS_ORACLE_PYTHON="$VPY" gate diffkit-controls "$VPY" -m pytest -q tests/differential/diffkit/test_diffkit_controls.py
# #625: the heap-exhaustion gate and its paired controls (16 MiB sandboxes; the heavy witness_625.py is EXEMPT)
gate heap-exhaustion-625 "$VPY" -m pytest -q tests/pythscribe/test_heap_exhaustion_625.py
# #518 sweep17: the twelve gates that ran ONLY in ci.yml (node-and-e2e / packaging jobs) run HERE too, so the local
# release gate (release.sh Phase 6 runs this script) is no longer blind to them. Same commands as ci.yml; the
# release binary and the pinned oracle (this venv's interpreter) are passed explicitly; an absent oracle is RED.
PYTHS_BIN="$BIN" PYTHS_ORACLE_PYTHON="$VPY" PYTHS_ORACLE_REQUIRED=1 gate jsinterop-suite node tests/jsinterop/run.mjs
PYTHS_BIN="$BIN" PYTHS_ORACLE_PYTHON="$VPY" PYTHS_ORACLE_REQUIRED=1 gate libinterop-suite node tests/libinterop/run.mjs
PYTHS_BIN="$BIN" PYTHS_ORACLE_PYTHON="$VPY" PYTHS_ORACLE_REQUIRED=1 gate identifier-sanitization node tests/differential/gen_identifier_cases.mjs
PYTHS_BIN="$BIN" PYTHS_ORACLE_PYTHON="$VPY" PYTHS_ORACLE_REQUIRED=1 gate grammar-differential-fuzz-gen node tests/differential/fuzz_gen.mjs
PYTHS_BIN="$BIN" PYTHS_ORACLE_PYTHON="$VPY" PYTHS_ORACLE_REQUIRED=1 gate livermore-differential node tests/differential/livermore/run.mjs
PYTHS_BIN="$BIN" PYTHS_ORACLE_PYTHON="$VPY" gate wasm-net "$VPY" tests/differential/wasm_net/wasm_net.py
PYTHS_BIN="$BIN" PYTHS_ORACLE_PYTHON="$VPY" gate pbt-cluster-a "$VPY" tests/differential/wasm_net/pbt_cluster_a.py
PYTHS_BIN="$BIN" gate test-grammar "$VPY" scripts/test-grammar.py
PYTHS_BIN="$BIN" gate acceptor-demo "$VPY" examples/constrained-decoding/acceptor_demo.py
PYTHS_BIN="$BIN" gate grammar-fuzz "$VPY" scripts/grammar-fuzz.py --generate 2000 --fail-on-new
PYTHS_BIN="$BIN" gate test-readme node scripts/test-readme.mjs
PYTHS_BIN="$BIN" gate test-packaging node scripts/test-packaging.mjs
# #858: a module's `__name__`. `cargo test` runs these rows with the Node on PATH on every platform; here they run on the
# pinned older and newer Nodes too (Linux: nodejs.org archives by sha256; the old-Node rows exist only there), on the
# pinned Deno and Bun, and with the compiler's own faults as controls. A failed download is RED.
MODNAME_NODES=""
if [ "$(uname -s)" = Linux ]; then
  "$VPY" scripts/provision_oracles.py --nodes "$VENV/nodes.txt" --venv "$VENV"
  MODNAME_NODES="$(cat "$VENV/nodes.txt")"
fi
gate modname node tests/modname/run.mjs --pyths "$BIN" --python "$VPY" ${MODNAME_NODES:+--nodes "$MODNAME_NODES"} --deno deno --bun bun
gate modname-controls node tests/modname/controls.mjs --pyths "$BIN" --faults "$TF_BIN" --python "$VPY" ${MODNAME_NODES:+--nodes "$MODNAME_NODES"}
# the web-parity harness library (its DOM harness dom_parity.mjs is UNWIRED: a nightly job, see gate_registry.py)
gate web-parity-lib node --test tests/e2e/web_parity/lib.test.mjs

if [ "${PIP_GATE_VENV_ORACLE:-0}" = "1" ]; then
  export PYTHS_ORACLE_PYTHON="$(_nativepath "$VPY")"
fi

# FULL vs PARTIAL (#482 V4 — a narrowed gate must never be mistaken for the gate). The run is FULL only
# when nothing narrows it: no PIP_GATE_PYTEST_PATHS / PIP_GATE_PYTEST_ARGS / PIP_GATE_FAST. A FULL run
# additionally closes the two AMBIENT narrowing channels: `PYTEST_ADDOPTS` (pytest reads it silently —
# `-k …`/`--deselect …` would shrink the suite with no trace in this script) is UNSET, and
# `PYTHSCRIBE_SKIP_PACKAGING=1` (a plain `pytest.skip` in 6 test files that PYTHSCRIBE_REQUIRE_ORACLE does
# NOT turn red) is REFUSED. The last line is `PIP-GATE: FULL PASS` only on that path; a narrowed run ends
# `PIP-GATE: PARTIAL` and release.sh refuses to run a narrowed gate at all.
PIP_GATE_MODE=FULL
{ [ -n "${PIP_GATE_PYTEST_PATHS:-}" ] || [ -n "${PIP_GATE_PYTEST_ARGS:-}" ] || [ "${PIP_GATE_FAST:-0}" = "1" ]; } && PIP_GATE_MODE=PARTIAL
if [ "$PIP_GATE_MODE" = FULL ]; then
  export PYTHSCRIBE_FLOOR_REQUIRED=1   # the data engine's floor leg must have run, complete (floor_leg.session_guard)
  if [ -n "${PYTEST_ADDOPTS:-}" ]; then
    echo "pip-gate: WARN ambient PYTEST_ADDOPTS='${PYTEST_ADDOPTS}' would narrow the FULL suite — unset for this run" >&2
    unset PYTEST_ADDOPTS
  fi
  if [ -n "${PYTHSCRIBE_SKIP_PACKAGING:-}" ] && [ "${PYTHSCRIBE_SKIP_PACKAGING}" != "0" ]; then
    echo "pip-gate: PYTHSCRIBE_SKIP_PACKAGING is set — it skips the packaging gates in a way REQUIRE_ORACLE cannot catch; refusing a FULL gate (unset it)" >&2
    exit 2
  fi
  # THE skip ratchet (#518): every skip pytest reports (test, fixture/setup, skipif, importorskip, collection) is
  # judged at the sink by tools/skip_allowlist.py against the committed per-platform list; an unlisted skip or a
  # stale entry turns the pytest body RED. Forced here (an ambient value cannot point a FULL run at another list).
  export PYTHSCRIBE_SKIP_ALLOWLIST="$(_nativepath "$ROOT/tests/pythscribe/skip_allowlist.json")"
else
  unset PYTHSCRIBE_SKIP_ALLOWLIST     # PARTIAL: a narrowed selection cannot be judged against the FULL list
fi
PYTEST_PATHS="${PIP_GATE_PYTEST_PATHS:-tests/pythscribe tests/assurance}"
# THE two-host requirement is decided HERE, from the mode alone, before pytest runs. In a FULL run (the mode release.sh
# Phase 6 and CI run) the executed-case markers and the pinned three-leg inventory are required UNCONDITIONALLY: this
# value is final, and nothing the run observes (its selection, an --ignore, -k / --deselect, a skip, a conftest ignore,
# an ambient plugin, the selection plugin's verdict) is consulted. Only a PARTIAL (developer) run may be exempted after
# pytest, and a PARTIAL run is never the release gate (release.sh refuses every narrowing variable; CI sets none).
TWO_HOST_REQUIRED=1
# The `tools.two_host_selection` plugin (loaded on the pytest line below) writes `selection<TAB>1|0` to the marker file:
# 1 when pytest collected any node of $TWO_HOST_TEST however it was named (any path form, in PYTEST_PATHS or the extra
# args), whatever -k / --deselect then narrows inside it. Advisory in PARTIAL; never read for the requirement in FULL.
export PYTHSCRIBE_TWO_HOST_TARGET="$(_nativepath "$ROOT/$TWO_HOST_TEST")"
# Parse PIP_GATE_PYTEST_ARGS respecting shell quoting, so a `-k 'a or b'` expression survives as ONE
# arg (a bare ${VAR} word-splits it into `-k`, `a`, `or`, `b`). PYTEST_PATHS stays word-split on
# purpose (multiple space-separated paths/node-ids -> multiple args).
extra_args=(); [ -n "${PIP_GATE_PYTEST_ARGS:-}" ] && eval "extra_args=($PIP_GATE_PYTEST_ARGS)"
banner "pip suite: pytest $PYTEST_PATHS"
# tmp_path_retention_policy=failed: delete each PASSING test's tmp dir immediately (keep FAILED ones
# for debugging). ~50 tests each build a wheel + an isolated venv (~200-400MB); pytest's default keeps
# ALL of them for the whole session, accumulating to 15-20GB and exhausting a modest local disk. This
# is hygiene, not a skip -- every test still runs; CI (ample disk) is unaffected.
# The run is wrapped in tools.evidence.guard (spec 25-09-26 req 8, R2-S4): if any test leaves a byte
# changed under assurance/ (a fixture line in the real record file), the gate is RED whatever pytest
# returned, so Phase 5's `git add -u` can never commit test residue. The `gate pip-suite-pytest` receipt
# wraps the OUTER (guard) command, so its rc is the guard's (= pytest's unless assurance/ changed); the
# row's needle `pytest tests/pythscribe` binds through the guard's argv.
PIP_GATE_LOG="$(mktemp)"
# a FRESH marker file per run (the two-host coverage check below reads only what this run's positive test wrote)
TWO_HOST_MARKERS="$(mktemp)"
export PYTHSCRIBE_TWO_HOST_MARKERS="$(_nativepath "$TWO_HOST_MARKERS")"
set +e
PYTHSCRIBE_REQUIRE_ORACLE=1 \
PYTHSCRIBE_EMBED_BINARY="$BIN" PYTHSCRIBE_REQUIRE_EMBED=1 \
PYTHSCRIBE_PYTHS="$BIN" PYTHSCRIBE_PYTHS_TEST_FAULTS="$TF_BIN" \
gate pip-suite-pytest "$VPY" -E -s -S -m tools.evidence.guard --tree "$ROOT" -- \
  "$VPY" -X utf8 -m pytest $PYTEST_PATHS -v -ra -p no:cacheprovider -p tools.two_host_selection -p tools.skip_allowlist -o tmp_path_retention_policy=failed "${extra_args[@]}" 2>&1 | tee "$PIP_GATE_LOG"
PYTEST_RC=${PIPESTATUS[0]}
set -e
# TWO-HOST-REQUIREMENT-BEGIN (tests/pythscribe/test_two_host_requirement.py executes this block over every cell)
# FULL: TWO_HOST_REQUIRED stays 1 (set before pytest). PARTIAL: exempted only when the plugin positively recorded that
# the collection did not cover the file (no line = required: fail closed), and then it says so before the trailer. In
# both modes, "not covered" while the positive test completed is RED: the selection authority itself is blind.
if [ "$PIP_GATE_MODE" = PARTIAL ] && grep -qxF "selection	0" "$TWO_HOST_MARKERS" && ! grep -qxF "selection	1" "$TWO_HOST_MARKERS"; then
  TWO_HOST_REQUIRED=0
  echo "[two-host] PARTIAL: coverage NOT verified (this run's collection did not cover $TWO_HOST_TEST); a PARTIAL run is never the release gate"
fi
if grep -qxF "selection	0" "$TWO_HOST_MARKERS" && grep -qxF "complete	$TWO_HOST_POSITIVE" "$TWO_HOST_MARKERS"; then
  echo "pip-gate: TWO-HOST SELECTION RED: the collection was reported as not covering $TWO_HOST_TEST, but $TWO_HOST_POSITIVE completed" >&2
  [ "$PYTEST_RC" -ne 0 ] || PYTEST_RC=1
fi
if [ "$TWO_HOST_REQUIRED" = 1 ]; then
  check_two_host_markers "$TWO_HOST_MARKERS" || { [ "$PYTEST_RC" -ne 0 ] || PYTEST_RC=1; }
fi
# TWO-HOST-REQUIREMENT-END
rm -f "$TWO_HOST_MARKERS"
# The verdict trailer (#482 V4, fable r1 #8): a narrowed run can never be mistaken for the gate, and the
# number of SKIPPED tests is always visible (plain pytest.skip() calls that REQUIRE_ORACLE cannot turn red;
# the skip-set ratchet is the follow-up tranche). The exit code is pytest's.
# `-ra` aggregates: "SKIPPED [3] file:line: reason" -> sum the bracket counts (fable r2 #12).
# `{ grep … || true; }` (opus r3 S2): under `set -euo pipefail` a run with ZERO skipped tests makes grep exit 1,
# which pipefail propagated into the assignment -> `set -e` killed the gate before its trailer and its exit.
# PIP-GATE-TRAILER-BEGIN (tests/pythscribe/test_gate_registry.py executes this block on a skip-free log)
PIP_GATE_SKIPS="$({ grep -oE '^SKIPPED \[[0-9]+\]' "$PIP_GATE_LOG" || true; } | { grep -oE '[0-9]+' || true; } | awk '{s+=$1} END{print s+0}')"
rm -f "$PIP_GATE_LOG"
if [ "$PYTEST_RC" -eq 0 ]; then echo "PIP-GATE: $PIP_GATE_MODE PASS (skipped=${PIP_GATE_SKIPS})"; else echo "PIP-GATE: $PIP_GATE_MODE FAIL (pytest rc=$PYTEST_RC, skipped=${PIP_GATE_SKIPS})"; fi
# PIP-GATE-TRAILER-END
exit "$PYTEST_RC"
