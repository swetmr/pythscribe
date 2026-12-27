#!/usr/bin/env bash
# gate_lib.sh -- the gate RECEIPT library, sourced by every shell release driver (opus r7 B-2: the ROOT fix for
# "a gate is skipped unseen"). The proof obligation is INVERTED: a driver's GREEN is no longer "no known skip
# mechanism fired" (an enumeration of bash that five review rounds kept extending: invocation spellings, npm
# indirection, status swallowing, stubbed probes, `command -v` builtins, `exec true`) but "every registered gate
# site left a PASS RECEIPT carrying THIS run's nonce". Whatever skips a gate -- an early exit, an `exec`, a builtin
# probe, a wrapper, a swallowed status -- leaves NO receipt, and the missing receipt is RED without anyone naming
# the mechanism.
#
# THE RUN CONTEXT IS A HANDOFF, NEVER AMBIENT (opus r8 B-1/B-2/S-5, PLAN Addendum 9 class 1). The context (nonce,
# receipt dir, tree root, top driver) lives in a single-use TOKEN FILE inside the receipt dir; the only thing that
# ever enters an environment is GATE_RUN_CTX=<token> on the ONE command the token was minted for. The driver that
# consumes it holds the context as UNEXPORTED shell state (_GATE_*) and unsets GATE_RUN_CTX before its first
# statement, so none of its children -- cargo, pytest, the temp-tree test skeletons that copy this very library --
# inherits a nonce, a dir or a handoff: they cannot leak receipts into this run, cannot forge (a receipt without
# THIS nonce is STALE), and cannot mistake themselves for nested drivers (no token -> their own fresh run). A
# process that finds a run variable in its ENVIRONMENT refuses (fail closed): an inherited variable never makes a
# process part of a run.
#
#   gate_run_enter "$@"     the FIRST executable line of a driver (after sourcing this file). With GATE_RUN_CTX
#                           (a handoff minted FOR THIS DRIVER FILE by a parent `gate` line or by the top-level
#                           runner below) it consumes the token and returns: the driver is a child of that run.
#                           Without one it IS the top level: it mints a fresh nonce + receipt dir + a token for
#                           its own file, re-runs the driver as a CHILD with only GATE_RUN_CTX added, waits, and
#                           then VERIFIES the receipts (scripts/gate_receipts.py verify: receipts present == the
#                           (gate, site) set the registry's resolver derives TRANSITIVELY for this driver, every
#                           one carrying this nonce; missing / extra / stale / unallowlisted-skip -> RED naming
#                           the gate). The driver's exit status is 0 ONLY if the child exited 0 AND the receipts
#                           verify. The child cannot skip the verification: it runs in the PARENT, after the child
#                           is gone (an EXIT trap would not survive `exec`; a verify step at the end of the driver
#                           text could itself be skipped).
#   gate <id> <cmd...>      run a REGISTERED gate. On exit 0 -- and only then -- write its PASS receipt (id, the
#                           SITE = caller file:line relative to the run's tree root, the run nonce, rc, the gate's
#                           output log for A.16 counts). When <cmd> runs a DRIVER FILE (a file that enters this
#                           runner: `bash scripts/lean_gate.sh`, `python scripts/pretag_gate.py`), `gate` mints a
#                           per-child handoff bound to that file and to the git toplevel of the CURRENT directory
#                           (so a sub-driver run from the MIRROR sites its receipts relative to the mirror: B-2)
#                           and passes it to that command only; a handoff left unconsumed after the command exited
#                           0 is RED (the sub-driver was stubbed or replaced -- its receipts cannot exist).
#                           Returns the gate's own exit status, so `gate x cmd || die` keeps working.
#   gate_control <id> <cmd> a registered row's in-driver paired CONTROL (its `selftest`): a `control` receipt at its
#                           success point (opus r8 S-1: an unreceipted control re-opened the builtin-skip class).
#   gate_skip <id> <reason> a gate this run legitimately does NOT run (a platform / mode condition) leaves a SKIP
#                           receipt; the verifier accepts ONLY reasons allowlisted in gate_registry.SKIP_OK for
#                           that (gate, VERIFYING driver), with their env precondition. Silence is never accepted.
#   gate_publish <cmd...>   an irreversible step (git push / npm publish ...): verifies the receipts FIRST, in the
#                           driver, and runs the command only on PASS (the parent's verification would come too
#                           late for a push that already happened).
#
# Static side (scripts/gate_registry.py check, R8): every shell driver's first code line is the enter idiom;
# every registered gate command line is wrapped `gate <its id>`, every registered selftest `gate_control <its id>`;
# every irreversible step is wrapped `gate_publish`; every `gate_skip` reason is allowlisted; the driver text never
# names the handoff or the context (GATE_RUN_CTX / _GATE_* / the writer -- only this file does). Runtime side:
# scripts/gate_fault_injection.py runs the real drivers under this library and proves the binding (fault a gate ->
# no receipt -> RED; a receipt written before the check is caught by the drill's GREEN-DESPITE arm; the reviewer's
# `exec true` / `if command -v twine` forms are planted and must be RED as "MISSING receipt").
#
# Portability: bash >= 4.4 (`local -`), coreutils, git, grep; `cygpath` when present (Git Bash: the receipt dir is a
# POSIX path for bash and a native path for the Python verifier).

# RELPREP2 R1: THE optimizer-OFF sentinel name for the committed-artifact rebuild, shared by the two drivers that
# rebuild `**/__pythscribe__/` (scripts/release.sh Phase 3, scripts/pip_suite_gate.sh): `PYTHS_WASM_OPT=<abs
# root>/<this>` (a MISSING absolute path) resolves to a SILENT `Optimizer('none')`
# (pythscribe/build/optimizer.py::NO_WASM_OPT_NAME, test-pinned), so committed artifacts are UNOPTIMIZED and
# byte-identical whatever `wasm-opt` is on PATH. Before R1 only the pip gate passed it.
COMMITTED_ARTIFACT_NO_OPT_NAME=".no-wasm-opt"

_gate_unix() { if command -v cygpath >/dev/null 2>&1; then cygpath -u "$1"; else printf '%s' "$1"; fi; }
_gate_native() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }

# THE RUN-CONTEXT NAMESPACE (codex r9 B-1) -- the ONE definition. Every variable whose name matches it is run context,
# under EITHER prefix: the handoff GATE_RUN_CTX, the legacy ambient spellings (GATE_RUN_NONCE ...), this library's
# private state (_GATE_*), and any name added later. scripts/gate_receipts.py CTX_NS PARSES THIS LINE (no second
# list), and tools/evidence/core.clean_git_env scrubs by gate_receipts.in_ctx_ns. Configuration that must reach a
# child therefore lives OUTSIDE it (PYTHS_GATE_SITE, PYTHS_RECEIPTS_PYTHON, PYTHS_REGISTRY_PYTHON).
_gate_ns_re='^_?GATE_'
_gate_handoff=GATE_RUN_CTX
# What THIS process inherited in the namespace, captured BEFORE the library assigns anything: every shell variable
# (compgen -v: exported or not -- an env import is both) but the handoff. gate_run_enter REFUSES a non-empty list: a
# pre-exported `_GATE_NONCE=` would otherwise keep its EXPORT attribute through the assignment below and hand the
# live nonce + receipt dir to every child (the forgery channel).
_gate_inherited="$(compgen -v | grep -E "$_gate_ns_re" | grep -vxF "$_gate_handoff" | tr '\n' ' ' || true)"
# The run context of THIS process: UNEXPORTED. Set only by gate_run_enter (from the consumed token, or minted).
_GATE_NONCE=""; _GATE_DIR=""; _GATE_ROOT=""; _GATE_DRIVER=""; _GATE_PWD0=""

# un-export the private state and ASSERT no namespace name is exported (the handoff has been unset by now): a child
# of this process can never see a run context, whatever attribute an assignment inherited.
_gate_unexport() {
  local leak
  export -n _GATE_NONCE _GATE_DIR _GATE_ROOT _GATE_DRIVER _GATE_PWD0
  leak="$(compgen -e | grep -E "$_gate_ns_re" | tr '\n' ' ' || true)"
  [ -z "$leak" ] || _gate_refuse "run-context name(s) still EXPORTED after loading: $leak(a child would inherit the context)"
}

_gate_refuse() { echo "GATE-RUN: REFUSED -- $*" >&2; exit 2; }

# A DRIVER FILE is one whose text enters this runner at line start (the idiom R8 mandates in every driver):
# `source .../gate_lib.sh; gate_run_enter "$@"` or `gate_receipts.enter_python(`. No second list to drift
# (tests/pythscribe/test_gate_registry.py pins this sniff to the registered drivers in both directions).
_gate_is_driver() {
  grep -qE '^[[:space:]]*(source|\.) .*gate_lib\.sh.*; *gate_run_enter "\$@"|^[[:space:]]*gate_receipts\.enter_python\(' "$1" 2>/dev/null
}
# The ONE driver file among an argv (relative to $PWD), or empty; two -> return 2.
_gate_nested_file() {
  local a f=""
  for a in "$@"; do
    case "$a" in -*|"") continue ;; esac
    [ -f "$a" ] || continue
    if _gate_is_driver "$a"; then
      [ -z "$f" ] || return 2
      f="$a"
    fi
  done
  printf '%s' "$f"
}

# The caller's SITE, spelled exactly as the registry resolver spells it: `repo/relative/file:line`. A relative
# BASH_SOURCE is relative to the directory the driver STARTED in (a later `cd` cannot mis-site it); the prefix
# stripped is the EXPLICIT tree root of this run's handoff -- never a variable of the calling process.
_gate_site() {
  local f="$1"
  case "$f" in
    /*|[A-Za-z]:*) ;;
    *) f="${_GATE_PWD0}/${f#./}" ;;
  esac
  f="$(_gate_unix "$f")"
  f="${f#"$_GATE_ROOT"/}"
  printf '%s:%s' "$f" "$2"
}

_gate_new() {
  local n
  while :; do
    n="$$.$RANDOM$RANDOM"
    [ -e "$_GATE_DIR/$n.receipt" ] || [ -e "$_GATE_DIR/$n.log" ] || { printf '%s' "$n"; return 0; }
  done
}

# n kind id site rc reason instance -- ONE writer, ONE format (parsed only by scripts/gate_receipts.py); atomic via mv.
_gate_write() {
  local f="$_GATE_DIR/$1.receipt" t="$_GATE_DIR/$1.tmp"
  printf 'gate=%s\nkind=%s\nsite=%s\ndriver=%s\nnonce=%s\nrc=%s\nreason=%s\nlog=%s\ninstance=%s\n' \
    "$3" "$2" "$4" "$_GATE_DRIVER" "$_GATE_NONCE" "$5" "$6" "$1.log" "${7:-}" > "$t" && mv "$t" "$f"
}

# `<id>` or `<id>@<instance>` -> sets _gate_id / _gate_inst (codex r9 B-2: a gate site INSIDE A LOOP runs once per
# registered INSTANCE -- the corpus -- and its receipt carries that key, so one iteration cannot stand in for the rest;
# gate_registry.PARAMETRIZED names the instance authority, R8 requires the `@` form exactly at looped sites).
_gate_split() {
  _gate_id="${1%%@*}"; _gate_inst=""
  case "$1" in *@*) _gate_inst="${1#*@}"; [ -n "$_gate_inst" ] || { echo "gate: '$1' names an EMPTY instance" >&2; return 2; } ;; esac
  return 0
}

# dir nonce root driver expect [gate site] -> the token path. ONE mint (gate_receipts.mint is its Python twin).
_gate_mint() {
  local n t
  while :; do
    n="$$.$RANDOM$RANDOM"
    [ -e "$1/handoff.$n.tok" ] || [ -e "$1/handoff.$n.used" ] || break
  done
  t="$1/handoff.$n.tok"
  # paths in NATIVE form (a Python consumer reads them verbatim; the shell consumer converts back): Git Bash hands a
  # native interpreter a converted GATE_RUN_CTX, so the token's own fields must not depend on the consumer's flavour
  printf 'nonce=%s\ndir=%s\nroot=%s\ndriver=%s\nexpect=%s\ngate=%s\nsite=%s\n' \
    "$2" "$(_gate_native "$1")" "$(_gate_native "$3")" "$4" "$5" "${6:-}" "${7:-}" > "$t.tmp" && mv "$t.tmp" "$t" && printf '%s' "$t"
}

# token expect -- consume (single use, atomic rename) and load the context; refuse anything not minted for `expect`.
_gate_consume() {
  local t="$1" me="$2" k v expect=""
  [ -f "$t" ] || _gate_refuse "handoff token '$t' is missing or already consumed (a run context is single-use, never ambient)"
  mv "$t" "$t.used" 2>/dev/null || _gate_refuse "handoff token '$t' could not be consumed"
  while IFS='=' read -r k v; do
    case "$k" in
      nonce) _GATE_NONCE="$v" ;; dir) _GATE_DIR="$(_gate_unix "$v")" ;; root) _GATE_ROOT="$(_gate_unix "$v")" ;;
      driver) _GATE_DRIVER="$v" ;; expect) expect="$v" ;;
    esac
  done < "$t.used"
  rm -f "$t.used"                                   # read once; the context now lives only in this process
  [ "$expect" = "$me" ] || _gate_refuse "handoff token was minted for driver '$expect', not for '$me' (an inherited handoff never makes a process nested)"
  [ -n "$_GATE_NONCE" ] && [ -n "$_GATE_ROOT" ] && [ -n "$_GATE_DRIVER" ] && [ -d "$_GATE_DIR" ] \
    || _gate_refuse "handoff token '$t' is incomplete (nonce/dir/root/driver)"
}

# kind id cmd... -- the shared body of `gate` and `gate_control`
_gate_run() {
  local kind="$1" id inst _gate_id _gate_inst
  _gate_split "$2" || return 2
  id="$_gate_id"; inst="$_gate_inst"; shift 2
  if [ -z "$_GATE_DIR" ]; then
    echo "gate: '$id' called outside a gate run (source scripts/gate_lib.sh and call gate_run_enter first)" >&2
    return 2
  fi
  local -; set +e
  local site n log rc nested tok="" root
  site="$(_gate_site "${BASH_SOURCE[2]}" "${BASH_LINENO[1]}")"
  n="$(_gate_new)"
  log="$_GATE_DIR/$n.log"
  nested="$(_gate_nested_file "$@")" || { echo "gate: '$id' wraps more than one driver file ($*)" >&2; return 2; }
  if [ -n "$nested" ]; then
    root="$(git rev-parse --show-toplevel 2>/dev/null)"
    [ -n "$root" ] || { echo "gate: '$id' runs the nested driver '$nested' outside a git tree -- its sites could not be spelled" >&2; return 2; }
    tok="$(_gate_mint "$_GATE_DIR" "$_GATE_NONCE" "$(_gate_unix "$root")" "$_GATE_DRIVER" "$(basename "$nested")" "$id" "$site")"
    GATE_RUN_CTX="$tok" PYTHS_GATE_SITE="$site" "$@" 2>&1 | tee -a "$log"
  else
    PYTHS_GATE_SITE="$site" "$@" 2>&1 | tee -a "$log"
  fi
  rc=${PIPESTATUS[0]}
  if [ -n "$tok" ] && [ -e "$tok" ]; then
    echo "gate: '$id' ran '$nested' (exit $rc) but the nested driver never entered the runner (handoff unconsumed) -- its receipts cannot exist" >&2
    [ "$rc" -ne 0 ] || rc=2
  fi
  if [ "$rc" -eq 0 ]; then _gate_write "$n" "$kind" "$id" "$site" "$rc" "" "$inst"; fi
  # the OBSERVED exit of this gate@instance run (opus r10 N-2): the ONLY rc a following gate_skip may record -- a
  # skip reason whose SKIP_OK rule names an `rc` is accepted only when it carries this library-observed status
  _GATE_LAST_KEY="$id@$inst"; _GATE_LAST_RC="$rc"
  return "$rc"
}

gate() { _gate_run pass "$@"; }
gate_control() { _gate_run control "$@"; }

gate_skip() {
  local id inst reason="$2" site n rc _gate_id _gate_inst
  _gate_split "$1" || return 2
  id="$_gate_id"; inst="$_gate_inst"
  if [ -z "$_GATE_DIR" ]; then echo "gate_skip: '$id' called outside a gate run" >&2; return 2; fi
  site="$(_gate_site "${BASH_SOURCE[1]}" "${BASH_LINENO[0]}")"
  # rc = the library-OBSERVED exit of the gate@instance run IMMEDIATELY before this skip (never a driver argument),
  # consumed once: one observed exit justifies at most one skip; no such run -> rc="" (opus r10 N-2)
  rc=""
  if [ "${_GATE_LAST_KEY-}" = "$id@$inst" ]; then rc="${_GATE_LAST_RC-}"; fi
  _GATE_LAST_KEY=""; _GATE_LAST_RC=""
  n="$(_gate_new)"
  echo "[gate] $id${inst:+@$inst} SKIPPED ($reason${rc:+, observed exit $rc}) -- a SKIP receipt; the verifier accepts only allowlisted reasons"
  _gate_write "$n" skipped "$id" "$site" "$rc" "$reason" "$inst"
}

gate_verify_receipts() {
  ( cd "$_GATE_ROOT" && ${PYTHS_RECEIPTS_PYTHON:-python} scripts/gate_receipts.py verify \
      --driver "$_GATE_DRIVER" --dir "$(_gate_native "$_GATE_DIR")" --nonce "$_GATE_NONCE" )
}

gate_publish() {
  gate_verify_receipts || { echo "GATE-RECEIPTS: RED -- refusing the irreversible step: $*" >&2; return 1; }
  "$@"
}

gate_run_enter() {
  local drv="${BASH_SOURCE[1]}" me v root rc=0 tok
  me="$(basename "$drv")"
  [ -z "$_gate_inherited" ] || _gate_refuse "$_gate_inherited: run-context name(s) in the environment of $me (namespace $_gate_ns_re; only a $_gate_handoff handoff may enter): a run context is never ambient (an inherited variable does not make this process a nested driver; unset it)"
  _GATE_PWD0="$PWD"
  if [ -n "${GATE_RUN_CTX:-}" ]; then
    tok="$GATE_RUN_CTX"; unset GATE_RUN_CTX          # consumed here; nothing below this line inherits it
    _gate_consume "$tok" "$me"
    _gate_unexport
    return 0
  fi
  unset GATE_RUN_CTX                                  # (an EMPTY handoff: nothing to consume, nothing to inherit)
  # top level: mint the run. Every prerequisite fails CLOSED (opus r8 B-3 b), independent of the driver's `set -e`.
  root="$(git rev-parse --show-toplevel 2>/dev/null)" || _gate_refuse "$me: not inside a git tree (git rev-parse --show-toplevel failed) -- the run has no root"
  [ -n "$root" ] || _gate_refuse "$me: git rev-parse --show-toplevel returned nothing -- the run has no root"
  _GATE_ROOT="$(_gate_unix "$root")"; _GATE_DRIVER="$me"
  _GATE_NONCE="$$.$(date +%s).$RANDOM$RANDOM"
  _GATE_DIR="$(mktemp -d)" || _gate_refuse "$me: mktemp -d failed -- no receipt dir"
  [ -n "$_GATE_DIR" ] && [ -d "$_GATE_DIR" ] || _gate_refuse "$me: no receipt dir"
  tok="$(_gate_mint "$_GATE_DIR" "$_GATE_NONCE" "$_GATE_ROOT" "$me" "$me" "" "")"
  _gate_unexport
  GATE_RUN_CTX="$tok" bash "$drv" "$@" || rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "GATE-RECEIPTS: driver $me exited $rc -- receipts not verified (the run is RED already)" >&2
    rm -rf "$_GATE_DIR"; exit "$rc"
  fi
  if [ -e "$tok" ]; then
    echo "GATE-RECEIPTS: RED -- $me exited 0 but never entered the runner (its handoff is unconsumed): the file that ran is not this driver" >&2
    rm -rf "$_GATE_DIR"; exit 1
  fi
  if gate_verify_receipts; then rm -rf "$_GATE_DIR"; exit 0; fi
  echo "GATE-RECEIPTS: RED -- $me exited 0 but its receipts do NOT prove that every registered gate site ran (see above)" >&2
  rm -rf "$_GATE_DIR"; exit 1
}
