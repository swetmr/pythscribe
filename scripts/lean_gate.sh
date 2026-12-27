#!/usr/bin/env bash
# lean_gate.sh — THE single local authority for the Lean verification gates (v0.2.10, #482 V3 + M2).
#
# Runs, fail-closed, the SAME Lean gate commands ci.yml's `verification` job runs inline (ci.yml is
# FROZEN, so it keeps its inline steps; `scripts/gate_registry.py check` READS both files and fails if
# any command below is missing from either — the two entrypoints cannot silently drift):
#   * the six generated-data `--check` gates (DictData/KwargData/TierAData/HookData/IdiomData/MessageData)
#   * the Lean RAM budget: lean_ram_gate.py `check` + its paired `selftest` (lean_gate.sh-only, ci.yml is FROZEN)
#   * `lake build` (fresh .olean for everything below)
#   * spec_lean_drift + spec_validate_{str,dict}methods + diff_harness + the marshalling / cluster-A
#     shipped-binding differentials (every other `run:` of ci.yml's verification job)
#   * the WHOLE-TREE sorry/axiom pin: `whole_tree_axiom_gate.py gate` (kernel replay of every decl,
#     per-decl axiom footprint ⊆ {propext, Classical.choice, Quot.sound}, no declared axiom, no unsafe,
#     completeness: every source theorem kernel-checked) — prints `LEAN_PIN theorems=<n> ... sorry=0`
#   * its PAIRED negative-control self-test (`selftest`: planted sorry alone, stray axiom alone, both via
#     the real `gate` path, widened whitelist, kernel-skip False, hidden modules — each must go RED)
#   * the formalization.yaml footprint gate + in-sync check
#   * the Lean-side committed-table bindings (route / wasm-admission / marshalling)
#   * a comment-stripped `sorry`/`admit` source grep (cheap belt; the kernel gate is the authority)
# Interpreter note (fable r2 #14): release.sh runs these with the pinned oracle ($ORACLE = py -3.14, and
# PYTHS_ORACLE_PYTHON exported); ci.yml's `verification` job uses the runner's `python` (no setup-python) --
# the COMMANDS are parity-checked by gate_registry R5, the interpreter is not (pre-existing CI shape; frozen).
# AxiomGate.lean itself (the gate meta-program) is excluded from the pin as INFRA; the comment-stripped
# sorry/admit grep below is what covers it.
# Invoked by scripts/release.sh Phase 3. Before this existed the whole-tree gate ran ONLY in ci.yml
# (V3: a CI-only gate is not a local release gate — dev Actions are dead; release.sh is the gate).
set -euo pipefail
# NOTE: each `( ... )` group below is a plain statement (never the LHS of `||`/`&&`), so `set -e` stays
# active inside it and a failing command aborts the gate (the release.sh Phase-6 false-green lesson).
# RECEIPTS (opus r7 B-2): every gate line is `gate <id> <cmd>` (a PASS receipt at its success point, written by
# scripts/gate_lib.sh); run standalone, the runner verifies them after this script exits; run from release.sh,
# they land in release.sh's run and are verified there. A `command -v lake || exec true` on a host without lake
# would leave NO receipts -> RED (the exit below is non-zero; the fault drill plants that mutant).
export PYTHS_RECEIPTS_PYTHON="${LEAN_GATE_PYTHON:-python}"
source "$(dirname "${BASH_SOURCE[0]}")/gate_lib.sh"; gate_run_enter "$@"

ROOT="$(git rev-parse --show-toplevel)"; cd "$ROOT/verification"
ORACLE="${LEAN_GATE_PYTHON:-python}"
export PATH="$HOME/.elan/bin:$PATH"
command -v lake >/dev/null 2>&1 || { echo "lean-gate: lake (elan) not found — the Lean pin cannot run; install elan" >&2; exit 2; }
banner() { echo; echo "-------------------- lean-gate: $* --------------------"; }

# Commands run from the repo ROOT with the SAME `verification/...` path spelling ci.yml uses (ci.yml's
# `verification` job runs them from the root; the Lean-dir steps below run from verification/, as in ci.yml).
banner "generated-data --check (9)"
( cd "$ROOT"
  gate gen-dict-data $ORACLE verification/gen-dict-data.py --check
  gate gen-kwarg-data $ORACLE verification/gen-kwarg-data.py --check
  gate gen-tiera-data $ORACLE verification/gen-tiera-data.py --check
  gate gen-hook-data $ORACLE verification/gen-hook-data.py --check
  gate gen-idiom-data $ORACLE verification/gen-idiom-data.py --check
  gate gen-message-data $ORACLE verification/gen-message-data.py --check
  # #jsrt: the compiler-RESERVED user-identifier set (ReservedData.lean <- reserved-names.txt <- the shipped
  # compiler's derived set, cargo-gated). lean_gate.sh-only (ci.yml is FROZEN; R5 is one-directional).
  gate gen-reserved-data $ORACLE verification/gen-reserved-data.py --check
  # LINC (owner-approved H5, 2026-11-12): the admission statements' data (L3-L7) and the call contract's (L8), each the
  # regeneration from its committed fixture (the generators' own paired controls run in-process)
  gate gen-linc-lean $ORACLE scripts/gen_linc_lean.py --check --fixture
  gate gen-linc-call-lean $ORACLE scripts/gen_linc_call_lean.py --check
  # #565: THE generated-raise table (message-table.json `generated_raises`): every lane copy is generated from it
  # (--check, with its in-run drift controls); every host file that turns `__err_code` into an exception decodes through
  # it (--lanes, with its planted lanes in-run); every write to the error channel of every module the compiler emits
  # for the raise corpus is decided on the EMITTED module (err_channel_gate.py, with its planted modules in-run)
  gate generated-raises $ORACLE scripts/gen_generated_raises.py --check
  gate generated-raises-lanes $ORACLE scripts/gen_generated_raises.py --lanes
  gate err-channel $ORACLE scripts/err_channel_gate.py )

# The Lean RAM budget (H5: the user, 2026-10-30, plan/v0.2.10_plan.md §9), before `lake build` so that a re-opened
# budget is RED before any RAM is spent. The whole-run peak check, `measure`, runs in release.sh only.
banner "Lean RAM budget"
( cd "$ROOT"
  gate lean-ram-budget $ORACLE verification/lean_ram_gate.py check
  gate_control lean-ram-budget $ORACLE verification/lean_ram_gate.py selftest )

banner "lake build"
lake build

# LINC: the generator of the admission data plants each data-level false world and a weakened checker conjunct; the
# Lean build must reject every one (runs Lean; after the build, which it reuses)
banner "LINC generated Lean data: planted false worlds"
( cd "$ROOT"
  # (sweep18b A17: from the committed fixture, as the --check line above: `tests/linc/manifest.json` is LINC's
  # table manifest, not the linc-manifest/1 input, so the real-input set is never complete in this tree)
  gate_control gen-linc-lean $ORACLE scripts/gen_linc_lean.py --selftest-lean --fixture
  gate_control gen-linc-lean $ORACLE scripts/gen_linc_lean.py --selftest-checker )

banner "Lean/Python transliteration drift + spec validation vs CPython"
gate spec-lean-drift $ORACLE spec_lean_drift.py
# A.4 UTF-8 deviation law (Utf8Deviation.lean, phase 2 2026-10-08) -- the EVERY-RUN layer (owner decision, Q9 b):
# statement lock (L2) + per-case rows + the H1 encoder hash; the full exhaustive H1-H5 and the E5b 21M-sequence leg
# run in release.sh Phase 6 on the scrubbed tree. Both scripts carry an IN-RUN paired control (PAIRED CONTROL FAILED).
gate spec-lean-drift-utf8-quick $ORACLE spec_lean_drift_utf8.py --quick
# A.5 exceptions fold (ExcPropagation.lean, phase 2 2026-10-09) -- the statement lock's EVERY-RUN layer: 0a text +
# 0b grammar + 0c kernel (import mode) + the cheap in-run drills (PAIRED CONTROL FAILED on a miss) + the statement
# PROVENANCE (`--statements-at 1a3f7455`: every SET declaration of the revision-4 SET commit hash-identical in HEAD, read
# with `--repo "$ROOT"` from THIS dev checkout, the only tree that has the history -- phase-2 review r2 B1); the kernel
# drills (standalone compiles) run in release.sh Phase 6.
gate spec-lock-exc-quick $ORACLE spec_lock_exc.py --quick --statements-at 1a3f7455 --repo "$ROOT"
( cd "$ROOT"
  gate spec-validate-str $ORACLE verification/spec_validate_strmethods.py
  gate spec-validate-dict $ORACLE verification/spec_validate_dictmethods.py
  gate spec-validate-utf8-quick $ORACLE verification/spec_validate_utf8find.py --quick )

banner "model-vs-implementation + shipped-binding differentials (need target/release/pyths + node + oracle)"
( cd "$ROOT"
  gate diff-harness $ORACLE verification/diff_harness.py
  gate marshalling-shipped-binding $ORACLE verification/marshalling_shipped_binding.py
  gate wasm-cluster-a-binding $ORACLE verification/wasm_cluster_a_shipped_binding.py
  # A.5 exceptions fold: Lean-pinned == live CPython == shipped (direct/server arm under wasmtime) on every
  # witness + the settle-fault and server-table-swap RED controls; the js+wasm glue arm runs in release.sh Phase 6.
  gate exc-propagation-binding-quick $ORACLE verification/exc_propagation_shipped_binding.py --no-glue )

banner "whole-tree sorry/axiom pin (kernel-replayed, per-declaration)"
gate whole-tree-axiom-pin $ORACLE comparator/whole_tree_axiom_gate.py gate --no-build

banner "whole-tree pin — paired negative-control self-test"
# `gate_control` (opus r8 S-1): the registered row's paired control leaves a `control` receipt at its success point,
# so a `[ -z "${CI:-}" ] || <selftest>` skip is a MISSING control receipt -> RED, like a skipped gate.
gate_control whole-tree-axiom-pin $ORACLE comparator/whole_tree_axiom_gate.py selftest --no-build

banner "formalization.yaml footprint gate + in-sync"
gate axiom-footprint $ORACLE comparator/axiom_footprint.py gate --no-build
gate formalization-sync $ORACLE comparator/axiom_footprint.py check --no-build

banner "Lean-side committed-table bindings"
gate expanddiff-route-table ./.lake/build/bin/expanddiff --check-route-table route-table.txt
gate expanddiff-wasm-admission-table ./.lake/build/bin/expanddiff --check-wasm-admission-table wasm-admission-table.txt
gate expanddiff-marshalling-table ./.lake/build/bin/expanddiff --check-marshalling-table marshalling-table.txt

banner "sorry/admit source grep (comment-stripped; belt-and-suspenders)"
$ORACLE - <<'PY'
import glob, re, sys
sys.path.insert(0, 'comparator')
from lean_lex import paired_controls, scan_files   # the ONE comment/string-aware Lean view (nested /- -/, --, strings)
PAT = re.compile(r'\b(sorry|admit)\b')
ctl = paired_controls(PAT, ('sorry', 'admit'))   # in-run paired control: planted real use RED, comment/string GREEN, unlexable RED
if ctl:
    sys.stderr.write('PAIRED CONTROL FAILED (sorry/admit grep):\n  ' + '\n  '.join(ctl) + '\n'); sys.exit(1)
files = [f for f in glob.glob('**/*.lean', recursive=True) if '.lake' not in f.replace('\\', '/').split('/')]
if not files:
    sys.stderr.write('lean-gate: no .lean files found — the grep would be vacuous\n'); sys.exit(2)
hits = scan_files(files, PAT)   # an UNLEXABLE file is a hit: fail closed
if hits:
    sys.stderr.write('sorry/admit as code (or unlexable):\n' + ''.join(f'  {f}:{ln}: {t}\n' for f, ln, t in hits)); sys.exit(1)
print(f'lean-gate: no sorry/admit as code in {len(files)} .lean files')
PY

echo
echo "LEAN-GATE: PASS"
