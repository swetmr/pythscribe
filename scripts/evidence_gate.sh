#!/usr/bin/env bash
# evidence_gate.sh -- THE one definition of the evidence gate step (spec 25-09-26, req 8).
#
#   bash scripts/evidence_gate.sh <dev|public>[:validate|:selftest] <tree> <python> [python-args...]
#
# The interpreter comes as TRAILING arguments, so `py -3.14` arrives as two words: callers pass
# $ORACLE UNQUOTED on purpose. <profile> is fixed by the literal at each entrypoint (release.sh
# Phase 0/5b and the pre-push hook: dev; pip_suite_gate.sh and the mirror walk: public; release.sh's
# fast path: dev:validate, public:validate); no environment variable changes this script's behaviour
# and there is no skip flag.
#
# A bare profile runs steps 2 AND 3. `<profile>:validate` runs step 2 only and `<profile>:selftest`
# step 3 only: release.sh's fast path leaves out step 3 with an allow-listed SKIP receipt and never
# step 2. Each step's command line exists once, below.
#
#   1. cd <tree>; if the repository is shallow (either test), deepen it with ONE bounded fetch
#      (`timeout 60`, one retry inside the same budget) -- public CI clones are depth 1 and the
#      workflow YAMLs are frozen. A failed fetch is not an error HERE: step 2 refuses.
#   2. the validator, through tools.evidence.guard  (refuses a shallow repository)
#   3. the selftest (paired negative controls), through tools.evidence.guard
# Every python step runs `-E -s -S`: stdlib only by invocation.
set -euo pipefail

usage() { echo "usage: evidence_gate.sh <dev|public>[:validate|:selftest] <tree> <python> [python-args...]" >&2; exit 2; }
[ "$#" -ge 3 ] || usage
PROFILE="$1"; TREE="$2"; shift 2
STEPS="validate selftest"
case "$PROFILE" in
  dev|public) ;;
  dev:validate|public:validate|dev:selftest|public:selftest) STEPS="${PROFILE#*:}"; PROFILE="${PROFILE%%:*}" ;;
  *) usage ;;
esac
PY=("$@")
cd "$TREE"

# -- 1. shallow? (git < 2.15 echoes the flag instead of true/false: that is RED, never "not shallow")
state="$(git rev-parse --is-shallow-repository)"
case "$state" in
  true|false) ;;
  *) echo "evidence-gate: RED: cannot tell whether $TREE is shallow (git printed '$state')" >&2; exit 1 ;;
esac
if [ "$state" = true ] || [ -e "$(git rev-parse --git-path shallow)" ]; then
  echo "evidence-gate: shallow clone -- deepening (git fetch --unshallow, 60 s budget)"
  GIT_HTTP_LOW_SPEED_LIMIT=1000 GIT_HTTP_LOW_SPEED_TIME=30 timeout 60 bash -c 'git fetch --unshallow --no-tags --quiet origin || { sleep 3; git fetch --unshallow --no-tags --quiet origin; }' \
    || echo "evidence-gate: deepen failed; the validator will refuse the shallow history" >&2
fi

# -- 2. validate, 3. selftest -- both through the guard (assurance/ must be byte-unchanged)
if [ "$STEPS" != selftest ]; then
"${PY[@]}" -E -s -S -m tools.evidence.guard --tree . -- "${PY[@]}" -E -s -S -m tools.evidence.validate --profile "$PROFILE"
fi
if [ "$STEPS" != validate ]; then
"${PY[@]}" -E -s -S -m tools.evidence.guard --tree . -- "${PY[@]}" -E -s -S -m tools.evidence.selftest --profile "$PROFILE"
fi
if [ "$STEPS" = "validate selftest" ]; then echo "evidence-gate: GREEN ($PROFILE)"; else echo "evidence-gate: GREEN ($PROFILE:$STEPS only)"; fi
