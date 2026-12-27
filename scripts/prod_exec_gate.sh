#!/usr/bin/env bash
# prod_exec_gate.sh -- THE one local authority of the WASM production gate (spec 29-09-26, G1/G2):
#
#   1. V7  the SHIPPED `pyths` carries no instrumentation (tools/prod_exec/artifact_scan.py);
#   2. P3/P4/P5  the region-evidence REACH run on an instrumented (`prod-exec-cov`) build of the
#      SAME commit: strip-equality against the shipped module for every corpus module, per-call
#      probe evidence, and the ratchet against tests/differential/wasm_net/prod_exec_baseline.json
#      (a new unevidenced region/arm is RED; an improved one is STALE until re-pinned).
#
# The paired negative controls are tools/prod_exec/controls.py (P1/P4 mutants + V7); they rebuild
# the emitter per mutant and are run on every emitter change, not inside the release (one hour).
#
#   bash scripts/prod_exec_gate.sh <shipped pyths>        (release.sh runs it; exit != 0 is RED)
#
# Env: PYTHS_ORACLE_PYTHON (the wasm_net corpus import), PROD_EXEC_TARGET (instrumented target dir,
# default target/pe-cov -- the coverage build never shares the shipped target dir).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SHIPPED="${1:?usage: prod_exec_gate.sh <shipped pyths>}"
PY="${PYTHON:-python}"
COV_TARGET="${PROD_EXEC_TARGET:-$ROOT/target/pe-cov}"
EXE=""; case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) EXE=".exe";; esac

echo "[prod_exec_gate] V7: artifact scan of the shipped binary"
"$PY" "$ROOT/tools/prod_exec/artifact_scan.py" "$SHIPPED"

echo "[prod_exec_gate] instrumented build (prod-exec-cov, -C instrument-coverage) -> $COV_TARGET"
( cd "$ROOT" && CARGO_TARGET_DIR="$COV_TARGET" RUSTFLAGS="-C instrument-coverage" CARGO_PROFILE_RELEASE_STRIP=none \
  cargo build --release -q -p pyths_cli --features prod-exec-cov )

echo "[prod_exec_gate] reach run + ratchet (check mode)"
( cd "$ROOT" && PYTHS_BIN="$SHIPPED" PYTHS_PROD_EXEC="$COV_TARGET/release/pyths$EXE" \
  "$PY" tests/differential/wasm_net/prod_exec.py )
echo "[prod_exec_gate] PASS"
