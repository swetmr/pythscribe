# prod-exec — region evidence for the WASM emitter (spec 29-09-26, G1)

**Test-only. Never shipped.** Everything here lives behind the `prod-exec` /
`prod-exec-cov` cargo features of `pyths_codegen_wasm` + `pyths_cli`; the release
`pyths` has neither, and `artifact_scan.py` is RED on any artifact that carries them.

## The evidence unit (P1)

A SOURCE REGION of the emitter's lowering code, as the compiler delineates it: the
LLVM source-based coverage mapping (`-C instrument-coverage`) of the `pyths` binary,
restricted to the lowering scope (`regions.py::SCOPE`; exclusions and their reasons in
`regions.py::EXCLUDED`; function-level exclusions — dump / self-check helpers that never
run during a compile — in `regions.py::EXCLUDED_FNS`). No hand-written dispatcher list. Key
(scheme `regions.KEY_SCHEME`, `stable-3`):
`<fn path>|<file>|<sha1(normalised text)[:12]>|<local>` — unrelated edits do not move
it; a region whose text changed is a NEW unit. `<fn path>` has no crate hash and no
impl-block index (`stable_v0`); `<local>` is `0` for a text unique in its function, else a
LOCAL anchor (the code in front of the region and of its innermost enclosing region), an
ordinal and the size of that group, `<anchor>.<k>/<n>`, so a duplicate added elsewhere in the function re-keys
nothing. Every emitted ARM (then / else / body / br_if fall-through) of a region is a unit of its own:
`<region>|arm:<arm>#<k>/<n>`.

The `EXCLUDED_FNS` reachability assumption is CHECKED every run (`regions.exclusion_problems`, on the export of
the merge of every profile of the run): an excluded function whose regions have a positive count ("excluded fn now
executed: ...") or an entry that matches no function is a failure — re-scope or remove the exclusion.

### What the key can and cannot tell apart

* Different text, a different function (path, closure index, generic arguments, self type, trait), a different
  local context (the line above, the code in front on the line, the enclosing region's context): different units.
* An edit elsewhere in the function, an impl block added above, a crate-hash change: the same unit.
* **Context-identical twins** (same text AND same local context in one function: in the 2026-10-22 profiles 3593
  of 27038 regions, 1849 of them unevidenced, mostly `}` fall-throughs after `}`) differ ONLY by source order.
  A change of the group's SIZE (a twin added or deleted) re-keys the whole group (`/<n>`): the pinned keys go GONE
  and the unevidenced twins come back as REGRESSION, loud. What NO text key can see: twins REORDERED (or one
  deleted and an identical one added in the same change) while their coverage swaps the same way — the ratchet
  then sees the same set of unevidenced ordinals. The legacy whole-function ordinal had the same limit and more.
* Arm sites of one arm kind in one region likewise: `#<k>/<n>`.

A baseline on an older scheme is RED (`KEY SCHEME`) until migrated ONCE:
`python tools/prod_exec/migrate_keys.py --report <a prod_exec.py --report of the new code> --reason TEXT`
(`--dry-run` previews the next ratchet). A pinned key is TRANSFERRED only on a PROVEN identity: the function's
text is unchanged since the baseline's revision (`body`: its whole lines + the line above occur exactly once,
line-aligned, in `git show <baseline head>:<file>`), or its text is unique in the function on both sides
(`unique`). Every other pinned key is AMBIGUOUS (two identical blocks swapped, one of two deleted: the legacy
ordinal of one names the other): it is printed and kept as `legacy:<key>`, a spelling no unit key has, so the next
ratchet reports it GONE and its real unit, if unevidenced, REGRESSION — never hidden on another unit. The one
re-pin after the scheme change is: ONE corpus run with `--report R.json` (RED on `KEY SCHEME`),
`migrate_keys.py --report R.json`, then `prod_exec.py --resume --update-baseline --reason TEXT` over the same
scratch (no second corpus run; the `legacy:` rows leave as GONE), then `prod_exec.py --resume` (GREEN).
`tools/prod_exec/replay.py` re-runs the evidence stage over an
existing read-only scratch dir (dev aid; `--per-tag` cross-checks the merged channel B against one export per profile).
Its `--work` is deleted and re-created, so it must not overlap ANY input in either direction (scratch, sources,
binary, baseline; nor contain the build checkout): `prod_exec.check_work_dir`, the one guard of every `analyse` caller.

## Reach by execution (P4)

Two channels, both mechanical:

* **A — probes.** `emit::Function::instruction`, the ONE instruction sink, is
  `#[track_caller]`; under `prod-exec` it writes a zero-width counter bump keyed by the
  pushing code's `file:line:col` right before each instruction, and an arm probe after
  each `if` / `else` / `block` / `loop` / `br_if`. Probes are exported mutable globals
  `__pe<N>`; the map is the module's `pyths.prod-exec` custom section. The direct lane
  (`run_wasm_direct.mjs`, `WASM_NET_PROBES=1`) zeroes them before and reads them after
  every call. A probe credits the innermost region containing its location and every
  enclosing region of the same function. A reachability tracker never writes a probe
  into dead code.
* **B — per-function compile-time attribution** (`prod-exec-cov`, built with
  `RUSTFLAGS=-C instrument-coverage`): `prod_exec::profile_checkpoint` dumps + resets
  the LLVM counters after each function's emission (`<seq>.<fn>.profraw`), so a region
  that emits nothing (admission, typing, a no-op arm) is attributed to the function
  whose emission executed it, and is evidenced only if that function had an executed
  compared call. Module-level phases (`__module_pre__`, `__alloc__`, `__internal__`,
  `__module_post__`, `__tail__`) are attributed to the module. The selected per-tag profiles
  are counted with ONE `llvm-profdata merge` + ONE `llvm-cov export` per tier and of their union
  (`prod_exec.channel_b`; a unit counts only if the union's count AND its tier's count are positive).
  The merge sums each counter before the region's count EXPRESSION is evaluated, so a region whose
  counters fell into two tags at a checkpoint (e.g. `entry - taken`) is read exactly; one export per
  tag (the old path, ~8.5 h) read such a region as positive in BOTH tags (llvm-cov printed 2 and
  INT64_MAX for the never-built lambda element section). Every run checks on `prod_exec_ctl` that
  the uncalled function's profile is excluded and that its own units stay unevidenced
  (`b_exclusion_problems`; paired lever `PROD_EXEC_MUTANT=b-select-unexecuted` → RED).

A unit with neither is UNEVIDENCED; the set of unevidenced units is the ratchet baseline
`tests/differential/wasm_net/prod_exec_baseline.json` (new unevidenced unit → RED;
pinned unit turned evidenced → STALE; pinned unit gone → GONE; re-pin needs `--reason`).

## Strip-equality (P3) and V7

`pyths prod-exec-strip in.wasm out.wasm` (instrumented binary) removes the probes, the
probe globals, their exports and the map; `prod_exec.py` asserts the result is
BYTE-IDENTICAL to the SHIPPED `pyths`'s module for every corpus module. Both compiles are
HERMETIC: the compiler's own `wasm-opt` pass is OFF (`PYTHS_WASM_OPT=<abs>/.no-wasm-opt`, the
sanctioned missing-path sentinel), because an optimizer run over a probe-instrumented module is
not the run over the shipped one and `strip` cannot undo it; the compared property is the
EMITTER's, and optimizer determinism carries it to the optimized artifact. Each compile log must
PROVE the optimizer was off (`optimizer_leak`, else HERMETICITY RED); the paired control is
`controls.py --only p3_wasm_opt_leak` (the real `wasm-opt` swapped in must go RED). The in-crate half
(`tests/prod_exec_strip.rs`) asserts `strip(on) == off` within one binary. `pyths
build-info` lists the features; `artifact_scan.py` scans binaries and `.wasm` files.

## Running

```
# shipped build (your own target dir)
cargo build --release -p pyths_cli
# instrumented build, separate target dir, coverage + probes
RUSTFLAGS="-C instrument-coverage" CARGO_PROFILE_RELEASE_STRIP=none \
  CARGO_TARGET_DIR=target/pe-cov cargo build --release -p pyths_cli --features prod-exec-cov
PYTHS_BIN=target/release/pyths.exe PYTHS_PROD_EXEC=target/pe-cov/release/pyths.exe \
  PYTHS_ORACLE_PYTHON="py -3.14" python tests/differential/wasm_net/prod_exec.py
python tools/prod_exec/artifact_scan.py target/release/pyths.exe          # ok
python tools/prod_exec/artifact_scan.py target/pe-cov/release/pyths.exe   # RED (control)
python tools/prod_exec/controls.py                                        # the P1/P4 mutants
```
