#!/usr/bin/env bash
# branded_gate.sh — THE single local authority for the branded JS representation gate family
# (spec 29-09-26-lib-js-branded-repr, validation V1–V4 + the R1′/V2′ structural gate).
#
# Runs, fail-closed:
#   * the runtime helper unit suite (crates/pyths_runtime/js/runtime.test.js — the SAME command ci.yml's
#     node-and-e2e job runs; ci.yml is frozen and keeps its inline step)
#   * the branded node suites: fast_entries / branded_repr / dict_producers (.test.mjs)
#   * the R1′/V2′ structural gate over the runtime's plain-object dict producers (check_dict_producers.mjs)
#   * the PAIRED NEGATIVE CONTROLS (tests/differential/branded_controls.mjs): each applies ONE mutation to a
#     scratch runtime copy (or uses the pre-R4 compiler) and must turn its gate RED; any control that stays
#     GREEN — or cannot run — exits 1.
# Anti-vacuity lives in branded_controls.mjs: it is RED before any control runs when the compiler is missing or the
# UNMUTATED tree is not GREEN on a gate a control uses. The V4 control needs a pre-R4 compiler: branded_controls.mjs
# uses PYTHS_PREFIX_BIN, else LOCATES a cached build (target-prefix/, stamped with its revision), else BUILDS it from
# BRANDED_PREFIX_REV (default ad13ed20) in a throwaway worktree. There is no skip: a missing revision or a failed
# build makes V4 -- and so this gate -- RED.
# RELEASE_CI_DEFER=1 (release.sh's fast path) leaves the controls out with an allow-listed SKIP receipt; the suites run.
# Invoked by scripts/release.sh Phase 3 (PYTHS_BIN = the just-built compiler).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/gate_lib.sh"; gate_run_enter "$@"

ROOT="$(git rev-parse --show-toplevel)"; cd "$ROOT"
banner() { echo; echo "-------------------- branded-gate: $* --------------------"; }

banner "runtime helper unit suite"
gate runtime-unit node --test crates/pyths_runtime/js/runtime.test.js

banner "cross-runtime-copy exception match (json/stdlib exceptions under pyths run)"
gate exc-cross-copy node --test runtime/src/exc_cross_copy.test.mjs

banner "branded representation node suites"
gate branded-node-suites node --test runtime/src/fast_entries.test.mjs runtime/src/branded_repr.test.mjs runtime/src/dict_producers.test.mjs

banner "R1'/V2' dict-producer structural gate"
gate dict-producers-structural node runtime/scripts/check_dict_producers.mjs

banner "paired negative controls (each must go RED)"
if [ "${RELEASE_CI_DEFER:-0}" = "1" ]; then
  gate_skip branded-controls controls-off-path      # release.sh's fast path; every suite above still ran
else
  gate branded-controls node tests/differential/branded_controls.mjs
fi

echo
echo "BRANDED-GATE: PASS"
