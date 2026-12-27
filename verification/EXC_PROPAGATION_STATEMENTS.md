# A.5 exceptions fold: statement audit (L3), binding (L8), statement lock (L2) and the phase-2 proof record

**Branch:** `proof/a5-exceptions-fold` (off dev main `285e0155`). **File:** `verification/ExcPropagation.lean` (new
`lean_lib`, default target, Lean core only).
**Round 2 (this revision)** folds the Fable L5 review: B1+B2 (one root: the host decode was not an
independent transliteration of a shipped table, and no witness let a user class escape) and S1–S6, M11, M4/M5.
See §7 for the round-2 changes and §8 for the phase-2 exit criteria.
**Lock revision 1 (2026-10-31):** A4-E glue code 10 (`AttributeError`) is inside the model and the proofs; the SET revision
is now `38bf25ea` (owner approval: `plan/v0.2.10_plan.md` §9 "A4-E decisions", OQ-E1 "Extend the model"). See **§10**.
**Status (phase 2, 2026-10-09):** the statements were SET at round 2 (Fable L5 review, 0 blockers) and were
byte-identical to `f806a1a2` (27 theorem statements, 117 definitions; the extractor diff is recorded in §9.2) until §10.
Every theorem is PROVED (`lake build`: 0 `sorry`, no `native_decide`); every declaration's axiom footprint is pinned
by `#guard_msgs` (82 pins); the whole-tree axiom gate is GREEN; the statements are LOCKED at three layers by
`verification/spec_lock_exc.py` (§9.3): 78 text-locked theorem statements; the 4 `@[simp] toT_*` lemmas are kernel-locked
only. Open: E1 (#585) and E2 (PLAN_445 §2.5) -- see §8.
**Obligation:** `plan/v0.2.10_plan.md` §4 "Lean preservation folds", Exceptions (A.5). It extends the C1∧C3∧C4
outcome axes to `try`/`except` propagation, adds C5 "no observable effect after a raise", and uses the #445
err_code-continuation witnesses as the refutations.
**Skills applied:** `lean-spec-quality` (F1–F10, discriminating witnesses, the anti-vacuity gate),
`lean_strategies.md` Parts B/D/E (pinned axioms, trust artifact, false worlds = the mutant panel,
shipping-binding), coding_guidelines §7 L1/L3/L4/L8/L14. The deliverable is modelled on the A.4 UTF-8 phase 1
(`2c5277db` + `4cf1c971`).

## 0. The lowering delta vs the plan wording (read first)

| Plan says | What `main` ships (read in `crates/pyths_codegen_wasm/src/`) |
|---|---|
| "throw-at-raise (**native Wasm EH**) lowering" | **err_code threading, made structured** (#515 / PLAN_445 §2.1–2.4, merged `0dbe79a2`). There is no `try_table`/`throw`. Native EH is spine decision D-10 and is NOT on main. |
| raise = throw | `emit_raise_code`: `global.set __err_code` then `emit_propagate`. That is a `br` to the innermost try's `$dispatch` (the operand stack is discarded, so nothing after the site runs), or `sentinel; return` outside every try. |
| a callee's throw unwinds natively | `emit_user_call`: after EVERY user call, `if __err_code { emit_propagate }`. The callee boundary carries an error only as (sentinel, `__err_code ≠ 0`). |
| try = catch | `emit_try`: `block $end(block $h_n … (block $dispatch body; br $end) <br_if chain on codes_caught_by>)`. An unmatched error propagates from the PARENT frame. Handlers clear `__err_code` first and run in the parent frame. |
| "write-back before the check" is a wrong method (brief) | **Inverted.** The shipped, CPython-faithful order is stop → **write back → raise** (`settle_call.js`, #521 D9). CPython keeps the in-place mutations made BEFORE the raise. The wrong method is **raise before write-back** (it drops them): mutant M14, test-fault `raise_before_write_back`. |
| (all functions) | Only `err_propagates = true` functions get this lowering. Frozen array kernels keep the BASE v0.2.9 lowering (`emit_try_legacy`). It is guarded by the D5c(iii) gate and the #445-interim admission guard, and is refuted in the model as `legacyW` (M6). |
| (all `try` shapes admitted) | PLAN_445 §2.5 is NOT done. `check_err_try_admission` (the interim guard) still refuses some shapes: 4 of the 14 binding witnesses are REFUSED on WASM (§4). |

**Settle and the overflow channel (S5).** `settle_call.js` checks `__ovf` (the #493 int-overflow channel)
BEFORE write-back: an overflow raises `OverflowError` with the caller's lists NOT written back, while an
`__err_code` raise writes back first. The overflow channel is a LOUD value-domain refusal (CPython returns a big
int), not exception propagation, and is outside this fragment. Nothing here claims C5 for it.

Because the statements are about the HOST-observable outcome (value / raised class / caller-visible lists /
store trace), they are lowering-agnostic at the host. If native EH lands with ONE shared raise primitive
(PLAN_445 §5), they re-bind unchanged. Only `tgtS` (the transliteration) changes.

## 1. What is drafted

| # | Lean name | Plain English | Kind |
|---|---|---|---|
| H1 | `excOutcome_preserved : ∀ a : HostArm, OutcomePreserves (shippedOn a)` | On every admitted kernel, at every fuel, and on BOTH hosts (js+wasm glue, pip server), the host outcome (the value, whether an exception escapes, and WHICH class, user classes named as CPython names them) equals CPython's, with try/except/raise/user calls/loops/nested trys. **The WHOLE outcome is preservation MODULO the division abstraction** (§11.3): the `div` cell's value is `Int.fdiv` in BOTH evaluators, not CPython's `/` (`1 / 2` = `0.5`), and everything that depends on a quotient is the MODEL's -- the returned value, and also control flow on it, hence whether an exception escapes and WHICH class (`if 1 / 2: raise ValueError` raises in CPython; both evaluators return normally). H1 states CPython's outcome only for kernels whose behaviour does not depend on a `/` quotient's value (no `/` cell, or one whose value reaches no branch, loop test, index, call argument, store, return OR DIVISOR). That includes whether a `/` cell itself raises (÷0 → ZeroDivisionError): CPython's only when its divisor does not depend on a quotient and reaching the cell does not either; otherwise it is the model's too (`return 1 / (1 / 2)` raises ZeroDivisionError in both evaluators, CPython returns `2.0`). The server arm is the #585 CONTRACT: today's server refutes it (M16), so H1 is true of the shipped server only after #585 (phase-2 exit E1). | C1∧C3∧C4 |
| H2 | `excEffects_preserved : ∀ a, EffectsPreserves (shippedOn a)` | The kernel's store trace (the order of observable mutations) and the lists the caller sees afterwards equal CPython's: every pre-raise mutation is written back, and no post-raise mutation is made. The trace and the lists carry the same division abstraction as H1 (§11.3): the stored VALUES, and also WHETHER a store happens or a raise cuts the trace when that depends on a quotient (`if 1 / 2: out[0] = 7` stores in CPython, not in the model). | C5 (comparative) |
| H3 | `exc_noEffectAfterRaise : NoEffectAfterRaise shippedW` | On the lowering ALONE (no reference): no store executes while an error is pending (`__err_code ≠ 0`). | C5 (direct) |
| H4 | `shippedMatch_iff_isinstance : MatchFaithful shippedW` | The `$dispatch` match (`codes_caught_by` + the bare/`Exception` catch-alls) decides exactly CPython's `isinstance(exc, handler-names)` on admitted classes. | C4 kind bridge |
| H5 | `shippedCode_injective` | The code table is injective on admitted classes (the F-EXC-2 lesson). | structural |
| H5' | `decode_shippedCode : ∀ a, DecodeFaithful (shippedOn a)` | CROSS-TABLE: for every admitted class (8 builtins + every registered user class), the HOST table's decode of the CODEGEN code is that class. Codegen = `exception_code` + emit.rs Step 5 numbering; glue = the `bridge.rs __ERROR_NAMES` literal + its custom rows; server = the `status.py ERROR_NAMES` literal + custom rows per #585. Three separate Lean literals, so table drift is representable and refuted (M15, M16). | structural, cross-artifact |
| H7 | `shippedSites_generated : SiteCodes shippedW` | (#565, lock revision 5, §15) The CODEGEN site law: each compiler-generated raise site of the fragment (the list-subscript load, the list store, the division cell) sets a code of THE generated-raise table (`genRaiseRows`, generated from `verification/message-table.json`), and that row's class is the class CPython raises there. Refuted by main's site codes (M20: `xs[3]` sets the class code 3, not 35). | structural, cross-artifact |
| H4g | `shippedMatch_generated : GenMatchFaithful shippedW` | (#565) The `$dispatch` match on EVERY generated row's code decides exactly CPython's `isinstance` for the row's class (`codes_caught_by`'s generated leg + the catch-alls; a user subclass never catches its base's generated code). Refuted by M18 (the generated leg dropped). | C4 kind bridge |
| H5'' | `decode_generated : ∀ a, GenDecodeFaithful (shippedOn a)` | (#565) CROSS-TABLE: on both hosts, for every class table and module kind, the decode of every generated row's code is that row's class (the glue `__check_err` and `status.py code_class` look the generated table up first). Refuted by M19 (the pre-#565 host table: the generated code falls back to `Exception`). | structural, cross-artifact |
| S1 | `shipped_err_zero_of_norm` | The mechanism: in the shipped world a statement that completes or returns leaves `__err_code = 0`, a branch leaves it ≠ 0, and a hard return never happens. | supporting invariant |
| H6 | `exc_joint_preserved (a : HostArm) …` | Full host equality (outcome ∧ trace ∧ lists), on both hosts, modulo the division abstraction (§11.3) on every component. | joint |
| S2 | `host_faces_iff_eq` | The three faces are jointly equivalent to full equality, so H6 ⟺ H1 ∧ H2 pointwise. | crown-lemma analogue |

**Model.** Section 2 of the .lean file defines the fragment: int locals; list params, which are shared by
reference and written back; `xs[i]` read and store with Python index normalisation (out of bounds raises
IndexError); a division RAISE cell (÷0 raises ZeroDivisionError; its VALUE is `Int.fdiv` in both evaluators, an abstraction
that bounds every behaviour depending on the quotient, control flow and a quotient-valued divisor included, §11.3); `<`, `!=`, `+`, `-`; user calls; `raise`;
`if`; `while`; and `try` with tuple and bare handlers. User exception classes come from a class table (single
inheritance; each base is an admitted builtin or an earlier class).

There are two independent fuel-indexed evaluators:
- `refS` (CPython): exceptions are a result constructor; matching is `isSub`, which walks the MRO including
  `LookupError`/`ArithmeticError`.
- `tgtS w` (the shipped transliteration): a global `err`; raise sites that set it and `brk`; calls that return
  the sentinel, followed by the post-call check; and `$dispatch` matching by integer code.

The two evaluators are deliberately different mechanisms: a result-ADT versus a global flag plus branches,
and `isinstance` versus code membership. So H1/H2 are not model↔model tautologies; they state that the
err_code encoding implements CPython's exception semantics. The world `W` has ten knobs. Each non-shipped
value of a knob is a shipped `cfg(test)` switch, a `--test-fault`, or a defect that shipped (F10: not
hard-coded).

**What is model-bound only today (S3).** The #445 witnesses behind M4–M7 (`w445`, `wTryStore`, `wNested`)
and `wReraise` are REFUSED on the direct/WASM arm by the #445 interim admission guard (`check_err_try_admission`;
PLAN_445 §2.5 not done). For those shapes the Lean statement is bound to CPython and to the glue arm (which
runs them on the JS path), but NOT to the shipped WASM lowering. Their direct rows becoming OK is phase-2 exit
E2.

**Shared helpers between the two evaluators (whole-file audit of the B2 principle).** B2's principle is that
the target side must be a transliteration of shipped artifacts, never derived from the reference or from
another target table. Audit of every definition both evaluators read:
- `w.code` / `w.decode`: now separate literals (B2 fix).
- `pyIdx` (index normalisation) and `binVal` (arithmetic, the ÷0 raise cell): SHARED by both evaluators, so a
  drift in the shipped normalisation or arithmetic is NOT representable here. Out of scope by design: index
  normalisation is the subject of the subscript fold and the `pyGetItem`/`pySetItem` helpers, and arithmetic
  of `C1C3C4Outcome`. Here they are bound by the binding rows only (`515-*`, `445-*`, `ord-b1`).
- `tblBase` / the class table: input data (the declared `class E(B)`), read by the reference MRO walk and by
  the shipped `custom_exception_bases` walk (`userChainReachesF`), which is a separate definition.
- `refMatches` vs `tgtMatches`/`caughtBy`: separate (isinstance vs code-set membership).
- the custom-class map: genuinely ONE shipped authority (emit.rs builds `custom_exceptions` and passes the same
  map to the bridge), modelled as two definitions (`userCode` by position, `customNames` by enumeration), so a
  numbering drift is still representable; `wEsc2` (code 101) pins it.

**S3 (round-2 should-fix): what `DecodeFaithful` cannot see.** `lookupName` carries the shipped `|| 'Exception'`
fallback (`bridge.rs __check_err`, `status.py status_exception`). So if host row 8 (`Exception`) were DELETED from a
host literal, `decode (code .exception) = decode 8 = lookupName … 8 = .exception` would STILL hold by the fallback:
H5' is blind to a missing row 8 (and only to that row -- every other missing row decodes to the wrong class). Its
controls are the row-COUNT guard `glueBuiltinNames.map (·.1) == [1, …, 9]` (§9 of the .lean) and the cross-copy
pin `tests/pythscribe/test_server_err_code_508.py`, which compare the literals by value; a deleted row 8 is RED there.

**Admission (`admitted`).** Every raised and handler-named class is a WASM-admitted builtin
(`WASM_BUILTIN_EXCEPTIONS`) or a registered user class, and the class table is well-formed. Pinned
non-vacuous (all 16 named witnesses + the 8 `wRaise k` are admitted) and non-trivial (`except LookupError` and an unknown user class
are refused, by `#guard`).

## 2. Five-property audit (L3), condensed

**AX:** phase 2 must pin `#print axioms` with `#guard_msgs`. The expected footprint is `[propext]` or
axiom-free. The mutants should close by `decide`/`rfl` at the witness: every function is structurally
recursive on fuel, so the kernel reduces it. No `native_decide`. `Classical.choice` would be a review flag.

| | AD (non-vacuous) | SO (CPython satisfies it) | CO (what is constrained) | FA (faithful to CPython) |
|---|---|---|---|---|
| H1 | `admitted` is pinned on 14 witnesses across both outcome arms (ok and raise) and all 4 kinds of control (call, loop, nested try, handler raise). | All 14 `#guard hostRef` values are re-checked against LIVE CPython 3.14 by the binding (§4, leg C). | Every fuel, so the timeout arm is constrained too. Lock-step fuel is checked: `#guard` over fuel 0..59 on the loop witness. | value, occurrence and class, at the host, modulo the division abstraction (§11.3) |
| H2 | as H1 | The binding compares the written-back lists on every row. | The trace (ORDER) and the final lists. | CPython in-place mutation semantics, modulo the division abstraction (§11.3) |
| H3 | quantifies over every store event | n/a (lowering-only) | Every event, including stores in handlers and in callees. | "no observable effect after a raise" exactly as the plan states it |
| H4 | three hypotheses, each satisfiable (`tblOK`, admitted names, admitted class) | CPython `isinstance` along the MRO | tuple handlers, bare handlers, `Exception`, user subclasses of builtins, user→user chains | `except` clause semantics |
| H5 | trivially satisfiable | n/a | injectivity on the admitted set only (`lookupError` maps to 0 and is not admitted) | F-EXC-2 |
| H5' | the 8 builtins and user classes (`wEsc`, `wEsc2`) | CPython names the raised class; live-checked by the 8 `raise-K` + 2 `esc-*` binding rows | both host arms, every admitted class, user numbering from 100 in registration order | the host names the raised class, across three independently transliterated tables |

**F7 vacuity check.** The hypotheses are `admitted P` and `stOK` (S1). Both are decidable, witnessed true, and
witnessed false. They cannot be dropped:
- A non-admitted `raise LookupError` gets code 0, which breaks S1.
- An `except LookupError` handler gets no code, so it catches nothing; CPython would catch IndexError.
- That is exactly why WASM admission refuses it. The hypothesis is the admission contract.

## 3. Mutant panel (L4): each refuted against the SAME predicate as the real instance

Every mutant's discriminating witness is pinned RED by a `#guard` that `lake build` checks. A near-miss
witness is pinned GREEN where the mutant is not trivially wrong everywhere.

| # | Lean refutation | Wrong method it models (provenance) | Witness: CPython vs mutant | Near-miss (agrees) |
|---|---|---|---|---|
| M1 | `postCallOff_stub_fails` | no post-call `__err_code` check: the caller keeps running on the sentinel (`POST_CALL_CHECK_OFF`, test-fault `no_post_call_check`; the v0.2.9 #515 world) | `wTryCall`: ok -1 vs IndexError (the try exits normally with the code set) | `w445` |
| M2 | `postCallOff_hang_stub_fails` (POINTWISE, S1: `(hostTgt postCallOffW wHang …).out = .timeout ∧ (hostRef wHang …).out = .exc .indexError`) | same world: loops on the sentinel | `wHang`: IndexError vs timeout | — |
| M3 | `postCallOff_effect_stub_fails` (¬H3) | same world: stores after the raise | `w515`: `out[0]=99` is stored with err=3 (the exact `NC_RED` row) | — |
| M4 | `fallthroughInTry_stub_fails` | a raise inside a try only sets the code (`RAISE_FALLTHROUGH_IN_TRY`). Placeholder-push INFIDELITY: the model continues with value 0 at the expression site, the shipped mutant pushes a typed placeholder and runs the rest of the statement; same observable on these witnesses, and M4/M5 are refuted worlds, so the gap cannot let a shipped claim pass | `w445`: ok 5 vs IndexError | `w515` (no try) |
| M5 | `fallthroughInTry_effect_stub_fails` (¬H3) | same: a placeholder is stored into `out` | `wTryStore`: store with err=3 | — |
| M6 | `legacyLowering_stub_fails` | the BASE lowering that frozen kernels still ship (`emit_try_legacy`: fall through + per-top-level-statement dispatch + return-past + no post-call check) | `w445`: ok 5 vs **ok 0** (a silent wrong value: PLAN_445 §1.1) | — |
| M7 | `nestedTryReturn_stub_fails` | an unmatched inner error `return`s past the outer handler (`NESTED_TRY_RETURN`) | `wNested`: ok -1 vs IndexError | `wTryCall` |
| M8 | `tupleCatchAll_stub_fails` (¬H4 ∧ ¬H1) | `except (A, B)` lowered as a catch-all (pre-fix review finding 6) | `wTuple`: IndexError vs ok -1 | `wTryCall` |
| M9 | `sharedCode_stub_fails` (¬H4 ∧ ¬H1) | `Exception` shares code 7 with `RuntimeError` (pre-fix F-EXC-2) | `wExc`: Exception vs ok -1 | `wTuple` |
| M10 | `exactCodeOnly_stub_fails` (¬H4 ∧ ¬H1) | no subclass walk in `codes_caught_by` | `wSub`: ok -1 vs E escapes | `wSubRev` |
| M11 | `swappedSubclass_stub_fails` (¬H4 ∧ ¬H1) | the `issubclass` argument swap: a handler for E catches E's base. An APPROXIMATE one-line-slip model (`.swapped` walks the handler's ancestors), not a transliteration of a specific shipped switch | `wSubRev`: IndexError vs ok -1 | `wTryCall` |
| M12 | `handlerNoClear_stub_fails` (¬H1 ∧ ¬H3) | a handler that does not clear `__err_code` | `wHClear`: ok -1 vs IndexError, and the handler's store runs with err=3 | — |
| M13 | `targetBeforeRhs_stub_fails` | `xs[i] = v` checks the target before evaluating v (test-fault `assign_target_before_rhs`, #515 r1) | `wOrd`: ZeroDivisionError vs IndexError (KIND) | `w515` |
| M14 | `raiseBeforeWriteBack_stub_fails` (¬H2) | raise before write-back drops the pre-raise mutation (test-fault `raise_before_write_back`) | `w515p`: out `[7,5,7]` vs `[7,7,7]` | `wTryCall` |
| M15 | `glueTableSwap_stub_fails` (¬H5' ∧ ¬H1) | a permuted HOST literal: `__ERROR_NAMES` with codes 1/2 swapped (a transliteration typo; round-2 B2) | `wRaise .valueError`: ValueError vs TypeError | `wRaise .indexError` (code 3 untouched) |
| M16 | `serverToday_stub_fails` (¬H5' ∧ ¬H1) | TODAY's shipped server decode: codes ≥ 100 → generic `Exception` (`status.py raise_status`; **KNOWN DEFECT #585**, round-2 B1) | `wEsc`: E vs Exception (lists still `[7,5,7]`: kind axis only) | `wRaise .keyError` |

**Separation (the axes are load-bearing).**
- `raiseBeforeWriteBack_outcome_blind`: M14 still satisfies H1, so only the C5 axis (H2) sees it.
- `postCallOff_w515_outcome_blind`: on `w515`, M1's world gets the outcome right; only H3 refutes it there.
- M6 is a C1 value refutation, M7 a C3 occurrence refutation, and M13 a C4 kind refutation.

M15 and M16 are also run on the SHIPPED path (§4): the glue literal rewritten in the emitted .js and the
server's `ERROR_NAMES` swapped in-process both turn `raise-ValueError` RED; M16 is today's server itself.

None of these is a strawman: 11 of the 14 are switches that exist in the shipped code or test-faults, or
defects that shipped (M1–M7, M8, M9, M13, M14), and M10–M12 are one-line slips of the same helpers.

## 4. Shipping binding (L8): `verification/exc_propagation_shipped_binding.py`

Each witness has three legs: **(L)** the `EXPECTED` literal, which is the `#guard hostRef` value in §9 of the
.lean file; **(C)** live CPython; **(S)** the shipped binary on two arms:
- `direct`: `pyths compile --target wasm` + `ServerKernel` under wasmtime;
- `glue`: `--target js+wasm` + node, through the settle order.

**Round-2 run** on `pyths` (main 285e0155): **BINDING GREEN
except the 2 pinned KNOWN-RED direct rows (#585)**; `--mutant drop-check` exits 1. 24 rows (14 + `esc-user`,
`esc-two` + 8 `raise-K`); C == L on all 24.

| row | Lean witness | direct (server) | glue |
|---|---|---|---|
| 515-issue, 515-partial, 515-hang, 445-try-call | `w515`, `w515p`, `wHang`, `wTryCall` | OK | OK |
| 445-dummy, 445-out-buffer, nested-try, reraise-in-handler | `w445`, `wTryStore`, `wNested`, `wReraise` | REFUSED (#445 interim guard; model-bound only, S3) | OK |
| tuple-handler, exc-vs-runtime, subclass-caught, base-not-caught, handler-clears | `wTuple`, `wExc`, `wSub`, `wSubRev`, `wHClear` | OK | OK |
| ord-b1 | `wOrd` | OK | OK |
| **esc-user** (`out[1]=5; raise E`) | `wEsc` | **KNOWN-RED #585**: `Exception`, lists `[7,5,7]` (CPython: `E`) | OK (`E`) |
| **esc-two** (`raise G`, code 101) | `wEsc2` | **KNOWN-RED #585**: `Exception` (CPython: `G`) | OK (`G`) |
| raise-ValueError … raise-Exception (8 rows) | `wRaise k` | OK ×8 | OK ×8 |
| RED: `raise_before_write_back` on 515-partial | M14 | RED-OK (`[7,7,7]`) | — |
| RED: server `ERROR_NAMES` 1↔2 swap on raise-ValueError | M15 | RED-OK (TypeError) | — |
| RED: glue `__ERROR_NAMES` 1↔2 swap (emitted .js rewritten; exactly 1 literal found) | M15 | — | RED-OK (TypeError) |
| ratchet ord-int (int `//` 0) | — | STILL-LOUD-TRAP (pinned, F1); since bbce8ad7 `PINNED (== CPython)`, gated, see the F1 update | — |
| ratchet twin-ord-b1-index | — | — | STILL-DIVERGENT (pinned, F2) |

**S5 (round-2 should-fix): every host-table copy, enumerated.** The code → class table exists in FIVE places:

| # | Copy | Kind | Lean twin | Bound by |
|---|---|---|---|---|
| 1 | `crates/pyths_hir/src/wasm_analysis.rs::exception_code` + `crates/pyths_codegen_wasm/src/emit.rs` Step 5 (`next_code` from 100) | CODEGEN (the raise site) | `builtinCode`, `userCode` | the 8 `raise-K` rows + `esc-user`/`esc-two`; M15/M16 refuted |
| 2 | `crates/pyths_codegen_wasm/src/bridge.rs` `__ERROR_NAMES` literal + `custom_exceptions` rows | HOST glue (js+wasm) | `glueBuiltinNames ++ customNames` | the glue arm of every row; the glue-table-swap RED control (the emitted literal rewritten) |
| 3 | `pythscribe/runtime/status.py` `ERROR_NAMES` + `ERROR_TYPES` (1..9) + `CustomExceptions` over the `pyths.abi` `exceptions` rows (codes ≥ 100; #585, round 5: a bound kernel raises the module's own class, loaded at raise time, and runs the Python function instead when `model_holds()` finds the module's state is not the compiled model; an unbound kernel raises a stand-in with the row's name and MRO). The generic-`Exception` decode is main `226784b48`'s, historical | HOST server (pip) | `serverBuiltinNames ++ customNames` (the shipped server) / `serverTodayDecode` (historical: the pre-#585 world, refuted as M16) | the direct arm of every row; the server-table-swap RED control; the `esc-*` rows (#585, fixed) |
| 4 | `pythscribe/ffi/list_buffer.mjs` `ERROR_NAMES` (1..9) + its `exceptionsTable` over the same `exceptions` rows (codes ≥ 100 → an `Error` named for the row, with `.pyMro`, and `.pyLive` on a row the compiler marked live; byte-identical in its two synced copies and the built Gradio chunk) | HOST browser shim | none (no fragment path reaches it) | `tests/pythscribe/test_server_err_code_508.py` (cross-copy pin, by value); `tests/pythscribe/test_custom_exc_585.py` / `_r5.py` (the row decode in every copy) |
| 5 | `tests/pythscribe/test_server_err_code_508.py` expected table | TEST pin | the `glueBuiltinNames == serverBuiltinNames` guard | itself (the pin of copies 2–4) |

Code 9 (`OverflowError`) is not WASM-raisable, so no binding row reaches it; it is pinned by the Lean literal
guards and by copy 5.

**`ord-b1` binds kind and order only (S2).** It uses float `/` (`1.0 / a`) because int `//` by zero TRAPS on
the direct arm (F1, #583); the row therefore binds the KIND (ZeroDivisionError before IndexError) and the order,
not the int division cell. `BOp.div` is documented as a #493a raise cell for exactly this reason.

Round-1 run (kept for the record): result **BINDING GREEN**:
- 14 rows. 24 OK legs. C == L on all 14.
- 10 rows are WASM-admitted with direct == CPython == Lean: `515-issue`, `515-partial`, `515-hang`,
  `445-try-call`, `tuple-handler`, `exc-vs-runtime`, `subclass-caught`, `base-not-caught`, `handler-clears`,
  `ord-b1`.
- 14/14 glue == CPython.
- **4 rows are REFUSED on WASM** (`445-dummy`, `445-out-buffer`, `nested-try`, `reraise-in-handler`). The #445
  interim guard keeps them on the CPython/JS path, which matches CPython. So on WASM these shapes are not
  shipping-bound yet: they are the §2.5 admission widening (Q2).
- **RED control:** the runtime fault `raise_before_write_back` on `515-partial` drops `out[1]=5`, giving
  `[7,7,7]` against CPython's `[7,5,7]`. This is M14 on the shipped path.
- **RED control:** `--mutant drop-check` corrupts one expectation, and the run reports FAIL with exit 1. This
  shows the comparison is live.
- The existing shipped SPOT suite (`tests/pythscribe/test_err_propagation_515.py`, the green legs) on the
  same binary gave 22 passed and 2 failed. The 2 failures are finding F2.

### Findings from the binding (both pinned as ratchet rows; neither is a WASM-lowering defect)

- **F1 (LOUD, direct/server arm):** `def inv(a: int): return 1 // a`; `xs[10] = inv(0)` gives
  **`WasmTrap`** where CPython raises `ZeroDivisionError`. An int `//`/`%` by zero is a trap, not a raise
  (`wasm_analysis.rs:3038`; the #496 route-to-JS refusal applies only under a ZeroDivisionError handler).
  It is loud: refused, nothing written back. The glue arm reroutes to the JS twin, and that matches CPython.
  It is outside the model, because `BOp.div` is documented as a #493a RAISE cell. Pinned as row `ord-int`.
  Per the silent-vs-loud rule, this needs a documented value-domain/kind contract or a root fix, not a Lean
  claim.
  **UPDATE (2026-10-23, fix/cluster-a-c4-boundary):** root-fixed by spine M3 `bbce8ad7`
  (`emit_int_zero_divisor_guard` raises ZeroDivisionError through `__err_code` before `i64.div_s`/`rem_s`;
  frozen #493b kernels excepted). The row printed `NOW-FIXED (update the pin)`; its pin is now
  `("err", "ZeroDivisionError", [[1, 2, 3]])` (== CPython) and the row is GATED (any other outcome, a trap
  included, fails the run), with two in-run plants of `inv`'s guard (`trap` -> the old WasmTrap, `wrong-kind`
  -> ValueError), each RED. The `BOp` docstring in ExcPropagation.lean §2 still says an int `//` by zero
  traps; it sits under the `--statements-at f806a1a2` provenance lock, so re-wording it is an open question
  for the lock owner (comment only; no statement mentions the int case).
- **F2 (SILENT effect divergence, glue arm, JS twin):** the existing #515 SPOTs `ord-b1-index` and `ord-ann`
  are RED on main's binary on the glue arm, and also on `pts-gate`'s binary.
  - The cause: `a = 0.0` crosses JSON as an integer-valued `0`. The #493a OD1(a) repr gate throws a boundary
    fault, and the call reroutes to the exact JS twin.
  - The twin's `pySetItem(xs, index(out), inv(a))` evaluates `index(out)` (which mutates `out[0] = 99`) BEFORE
    the raising RHS. CPython evaluates the RHS first, so `out` would stay `[7]`.
  - The result is a mutation CPython never makes. It is the "reported, unfixed sibling" in PLAN_445 r1, and
    is now reachable through the twin reroute.
  - It is outside H1–H3, which are about the WASM lowering, but it violates the HOST-level C5 claim on the
    glue host. Pinned as row `twin-ord-b1-index` at its current divergent outcome. Recommended: an issue in
    the JS backend's store order (the same root as #515 r1 `emit_assign`).

## 5. Gate configuration (phase-1 record; the phase-2 state is in §9)

- `lake build` (all 15 default targets, 45 jobs) is **green**. Round 2: the `ExcPropagation` build emits 27
  `declaration uses sorry` warnings and has 0 errors; 68 `#guard`s evaluate true, including every mutant's
  discriminating-RED pin (M15, M16 added) and the near-miss-GREEN pins, the table literal pins and the
  both-host agreement on `wEsc`, `wEsc2` and the 8 `wRaise k`. One mis-chosen near-miss (`swappedW` on `wSub`) was caught
  by the build and replaced.
- Whole-tree axiom gate: `python comparator/whole_tree_axiom_gate.py gate --no-build` is **RED by design**:
  `GATE FAILED`. It covers 20 modules and 11264 checked decls. Round 2: 11321 checked decls, exactly **27 `sorryAx`
  violations, all in `ExcPropagation`** (round 1: 25), and every other module is clean. This is the phase-1 control and the
  phase-2 exit criterion, the same as UTF-8's `4cf1c971`. The module set is discovered from the filesystem,
  so `ExcPropagation` cannot be left out silently.
- Not yet wired: `lean_gate.sh` / `release.sh` / the gate registry rows / `formalization.yaml` / the TRUST.md
  row / a statement-lock drift script. These are phase-2 tasks, as with UTF-8. The binding script is the
  third leg to wire into `lean_gate.sh` with `--quick` = the direct arm only.

## 6. OPEN QUESTIONS for the L1 statement review (recommended answer in **bold**)

1. **Module placement.** The brief said "extend `C1C3C4Outcome.lean` / `EffectOrder.lean`". I drafted a
   sibling module instead, which keeps those proved modules sorry-free and keeps one shared model for both
   axes, so the two cannot drift. → **Keep the sibling module. Phase 2 adds no edits to the proved files;
   the lattice link is the face lemma S2 (the same shape as `pout_faces_iff_eq`).**
2. **Domain vs shipped admission.** `admitted` is broader than WASM admission: the #445 interim guard (§2.5
   not done) still refuses 4 witness shapes. → **Keep the lowering-level domain.** It is exactly what
   licenses deleting the interim guard (§2.5). The binding marks REFUSED rows, and those become direct-bound
   when §2.5 lands. The alternative is to narrow `admitted` to `check_err_try_admission`, which would freeze
   a temporary guard into a theorem.
3. **Fuel formulation.** H1/H2 claim equality at EVERY fuel, including the timeout arm. This needs exact
   lock-step fuel. It holds by construction, and is `#guard`-checked over fuel 0..59. → **Keep lock-step**,
   which is stronger. If phase 2 finds a genuine asymmetry, fall back to "the reference terminates at n ⇒ the
   target agrees at n", and flag it.
4. **Frozen lane.** The statements cover `err_propagates = true` only. The BASE lowering, still emitted for
   frozen array kernels, is refuted (M6) and protected only by refusals. → **State it as scope (done), and
   add a phase-2 lemma "legacyW ∧ D5c/interim-admitted ⇒ OutcomePreserves" only if #493b does not delete the
   frozen arm in v0.2.10.**
5. **F1 int `//`-by-zero trap.** → **Out of the Lean claim. File/confirm an issue:** either a documented
   loud kind contract (`WasmTrap` on the server path) or a root fix (route int ÷0 through `emit_raise_code`
   like the #493a cells). Do not widen `BOp.div` to cover it.
6. **Call forms.** The model has one direct-call node; `call_indirect` closures and map/filter/reduce route
   through the same `emit_user_call`, guarded by `every_user_call_routes_through_the_one_helper`. →
   **Accept as a test obligation (a SPOT per call form in the binding), not a new model node.**
7. **Not modelled:** `except T as e`, `type(e)`, bare re-raise, `else`/`finally`, exception chaining, and
   message text. The A.5 feature list includes materialised exception objects, but the WASM lowering is
   code-only today. → **Out of scope for this fold.** When materialised objects ship, add a C4-message axis
   reusing `MessageData` (as C1C3C4Outcome does).
8. **F2 JS-twin store order (silent, glue host).** → **File an issue and fix it in the JS backend at the
   root (the `emit_assign` order, both runtime copies).** Keep it outside H1–H3 (WASM lowering). Promote the
   ratchet row to a gating row when it is fixed.
9. **Hierarchy coverage in H4.** It covers user subclasses of builtins and user→user chains. `LookupError` /
   `ArithmeticError` handlers are refused, so CPython's `except LookupError` catching IndexError is never
   exercised. → **Accept.** If those handler names are ever admitted, H4 becomes false as stated (the codes
   are not in `codes_caught_by`), and that is the desired tripwire.

10. **`except <non-Name expr>` (S6).** A handler naming a non-`Name` expression (e.g. `except m.E`, an
    attribute) has no class code. If admission let it through, the dispatch would see an empty/unknown name
    set and could lower it as a catch-all: a SILENT catch-all where CPython matches only `m.E`. → **Test
    obligation for the build: a SPOT that `except m.E` (and any non-`Name` handler expression) is REFUSED at
    WASM admission (never compiled to a dispatch).** The model's handler syntax is a list of `Cls`, so this is
    outside the statement by construction; the refusal is what keeps it outside.

## 7. Round-2 changes (Fable L5 review)

- **B1 + B2 (one root).** The host decode was `decode w t c := first class whose w.code is c`: the inverse of
  the SAME table the raise site used, so it was model-internal (any injective permutation satisfied H1–H6),
  codegen↔host drift was unrepresentable, and no witness let a user class escape, so the server's real
  behaviour (codes ≥ 100 → generic `Exception`) was invisible. Root fix: `W.decode` is a separate knob; the
  codegen table (`builtinCode` + `userCode`) and the two host tables (`glueBuiltinNames`,
  `serverBuiltinNames`, + `customNames`) are separate literal transliterations; H5' is restated as the
  CROSS-TABLE law `DecodeFaithful`; H1/H2/H5'/H6 quantify over `HostArm`; the escape witnesses `wEsc`,
  `wEsc2` and the 8 `wRaise k` are pinned by `#guard` and bound on both arms; M15 (permuted host literal) and
  M16 (today's server, #585) are refuted in Lean AND on the shipped path. Contract decided by the user's
  default: both hosts name user classes as CPython does; #585 fixes the server.
- **Whole-file audit of the principle**: §1 "Shared helpers"; the remaining shared definitions (`pyIdx`,
  `binVal`) are out of scope by design and recorded as such.
- **S1** M2 pointwise; **S2** `ord-b1` note (§4); **S3** model-bound-only rows (§1, E2); **S4**
  `kg_consult/KG_CONSULT_a5_lean.md` round-2 section; **S5** settle/`__ovf` note (§0); **S6** Q10; **M11**
  approximate; **M4/M5** placeholder-push infidelity (§3).
- Path correction: `exception_code` lives in `crates/pyths_hir/src/wasm_analysis.rs`, not
  `crates/pyths_codegen_wasm/src/wasm_analysis.rs`.

## 8. Phase-2 exit criteria

- **E1 DONE (#585)** the server and the `list_buffer.mjs` shim decode a user class from the module's own
  `exceptions` rows; the binding's `esc-user` / `esc-two` direct rows report OK, and their pins are removed
  (`KNOWN_RED_DIRECT` is empty, so they gate on every run of the direct arm). The server arm of H1/H5'/H6 is a
  property of the shipped server.
- **E2** PLAN_445 §2.5 admission widening landed, and the `445-dummy`, `445-out-buffer`, `nested-try`,
  `reraise-in-handler` direct rows report OK (today REFUSED: M4–M7 and `wReraise` are model-bound only).
- **E3 DONE (2026-10-09)** every theorem proved; the whole-tree axiom gate GREEN (0 `sorryAx`); the axiom
  footprint pinned with `#guard_msgs` on all 82 theorems; each `*_stub_fails` closed by its §9 witness (§9 below).
- **E4 DONE (2026-10-09)** the binding wired into `lean_gate.sh` (direct arm, `--no-glue`) and `release.sh` Phase 6
  (both arms), the four gate-registry rows + manifest sites, the TRUST.md row and the statement-lock script
  `spec_lock_exc.py` (quick layer every run, kernel drills in Phase 6). NOT done: a `formalization.yaml` entry --
  that manifest is GENERATED by `comparator/axiom_footprint.py` and is PythExpandVerify-headline-scoped by
  construction (`file:`/`module:` are hard-wired; the UTF-8 phase 2 added no entry either); the module's trust record
  is this file + the TRUST.md row + the `#guard_msgs` pins + the whole-tree gate. Extending the generator to sibling
  modules is a separate, small tooling task.
- **E5 OPEN** the S6 SPOT (`except m.E` refused at admission) and the F1/F2 issues filed or fixed.
- **E2 remains OPEN** (not claimed here): `445-dummy` / `445-out-buffer` / `nested-try` / `reraise-in-handler` are
  still REFUSED (PLAN_445 §2.5). S1 makes a KNOWN-RED row that reports NOW-FIXED FAIL the run (stale pin); #585
  removed its two pins (`esc-user` / `esc-two`) in the same change that made them OK.

## 9. Phase-2 record (2026-10-09): proofs, lock, gates, wiring

### 9.1 How the proofs go (§6b of the .lean)
- **H4 (`shippedMatch_iff_isinstance`)** -- the hard part. `ancOf : ClassTable → Cls → List Cls` is the ancestor chain
  by STRUCTURAL recursion on the table (total, no acyclicity argument). `parent_eq_head` / `ancOf_parent` (the latter
  needs `tblOK`: distinct ids, each base an EARLIER class or an admitted builtin) tie it to `parent`; `isSubF_spec`
  shows the reference walk at fuel ≥ `(ancOf t k).length`, and `userChain_spec` the shipped `custom_exception_bases`
  walk at fuel > `countP isUser (ancOf t k)`, both compute `ancOf` membership; `ancOf_length ≤ t.length + 2` and
  `ancOf_countP ≤ t.length` show the shipped fuels `t.length + 3` / `t.length + 1` suffice. `caughtBy_chain_spec`
  equates code-set membership with `isSub` for every handler name except `Exception`, which `isSub_exception` (every
  admitted class derives from it) handles as the catch-all. `tgtMatches_shipped` is H4 for any world with the shipped
  `code` / `caught` / `tupleCatchAll` knobs.
- **H5** `posIn_inj` + the literal table; **H5'** `enumFrom_find` (the custom rows) + `builtinNames_find_none`
  (codes ≥ 100 miss the builtin literal), both hosts via `hostTable_eq`.
- **H1/H2/H3/H6/S1** all from ONE lock-step simulation `sim`: by induction on fuel, the five target evaluators track
  the five reference evaluators under `RelE`/`RelA`/`RelS` (value ↔ value with `err = 0`; exception `k` ↔ `brk` with
  `shippedCode k` pending and `k` admitted; out-of-fuel ↔ out-of-fuel; target trace = base `tr0` ++ reference trace
  tagged 0). `Shipped w` abstracts the knob values so the same lemma serves `shippedOn a` (both hosts), `shippedW`
  and `raiseBeforeWBW` (the M14 outcome-blindness). `hostTgt_out_eq` is its host face; the decode step is exactly
  where H5' is consumed, so the server arm inherits the #585 CONTRACT status of H5'.
- **Mutants**: kernel `decide` (`decide +kernel`) at the §9 witnesses; the `¬ OutcomePreserves` refutations instantiate
  fuel 30, the pointwise ones keep `F = 200` (the hang runs the full fuel; 2.6 s for the lot). S4 is a `#guard` triple
  (`customNamesRev`: reversed registration order → `wEsc2` reports `E` for `G`; `wEsc` is the near-miss).

### 9.2 Stats, footprint, statement integrity
- Theorems: **82** pinned = 27 SET (9 headlines/supporting incl. H1–H6, S1, S2; 16 `*_stub_fails`; 2 separation) + 51
  infrastructure + 4 `@[simp]` projection lemmas of `toT`. Definitions: 117 SET (unchanged) + 12 infrastructure
  (`builtinAnc`, `ancOf`, `inDom`, `isUserB`, `toT`, `Shipped`, `RelE`/`RelA`/`RelS`, `customNamesRev`, `glueRevDecode`,
  `glueRevW`). `#guard`s: 68 + 3 (S4).
- Footprint (`#guard_msgs`, after the phase-2 review S1): **0 theorems depend on `Classical.choice`** -- 39
  `[propext, Quot.sound]`, 35 `[propext]`, 8 axiom-free. Phase 1 had pinned 27 laws at `[propext, Classical.choice,
  Quot.sound]` and called it unavoidable; that was wrong. A dependency chase (`Lean.collectAxioms` over each theorem's
  direct constants) found exactly two proof-plumbing routes: (i) Lean core's `ReflBEq Nat` instance resolution
  (`BEq.rfl` / `beq_self_eq_true` on `Nat` go through `LawfulBEq`/`DecidableEq`, classical in core) -- purged by the
  computable `instance (priority := high) natReflBEq : ReflBEq Nat := ⟨fun {_} => decide_eq_true rfl⟩` at the top
  of the module (6 laws cleared by it alone); (ii) the core simp lemmas `Nat.left_eq_add` / `Nat.right_eq_add`
  (`Classical.propDecidable` in their core proofs), picked by `simp` in `posIn_inj`, `enumFrom_find` and
  `builtinNames_find_none`, through which the remaining 21 (incl. `sim`, H1-H6) inherited it -- replaced by explicit
  `if_pos`/`if_neg` rewrites + `omega` (`[propext, Quot.sound]`). NO statement changed: the 78 theorem hashes and the
  kernel lock's theorem types are unchanged; the instance is the one ADDED definition (DEF_LOCK `natReflBEq`,
  KERNEL_LOCK `ExcPropagation.natReflBEq`), admitted by one exact-line grammar rule.
- Statement integrity (PROVENANCE, gated): `spec_lock_exc.py --statements-at f806a1a2` extracts every theorem statement
  and definition of the round-2 commit (`git show f806a1a2:verification/ExcPropagation.lean`) and compares with HEAD:
  27 theorem statements + 117 definitions hash-identical (51 theorems / 13 definitions ADDED, allowed). CHANGED or
  MISSING is RED. Paired controls on every run: a planted edit to a SET theorem (`prov-planted-statement`) / a SET
  definition (`prov-planted-definition`) / a dropped SET theorem (`prov-missing-statement`) in a scratch copy go RED; a
  bogus revision FAILS LOUDLY (exit 2, never GREEN); an unknown flag is REJECTED by the parser (exit 2). Wired into
  `release.sh` Phase 6 AND every `lean_gate.sh` run, both with `--repo "$ROOT"` (the registry rows `spec-lock-exc` /
  `spec-lock-exc-quick` carry the flag and the pin, so dropping either is a registry RED). The phase-2 lock comment
  had claimed this check before it existed (review B1); it exists now. Review r2 B1: the first wiring ran it INSIDE the
  scrubbed public mirror, a squashed snapshot where `f806a1a2` is not an object -- the check could never go GREEN there
  (exit 2, Phase 6 dies, provenance never checked). `--repo PATH` reads the history from the dev checkout; the
  `no-history` drill (`--drill no-history`: a fresh `git init` tree with a copy of the file) must FAIL LOUDLY (exit 2)
  without `--repo` and be GREEN with `--repo <dev root>`. `--statements-at ""` is rejected (exit 2). `--print-lock` is
  FROZEN on the SET subset of KERNEL_LOCK (the `ExcPropagation.<name>` constants of the 27+117 SET declarations) unless
  `--new-set-rev REV` names the owner-approved new SET revision (drill `print-lock-set-frozen`).

### 9.3 The statement lock (`spec_lock_exc.py`, L2) -- the UTF-8 mechanism, re-targeted
Layers 0a TEXT (78 text-locked theorem statements -- the 4 `@[simp] toT_*` lemmas are kernel-locked only -- + 130 whole
definitions, incl. the one named `instance`), 0b GRAMMAR (fail-closed column-0 allowlist, NO `set_option … in` rule -- the
file uses none; drill `set-option-in`: the two
namespace lines, `mutual`/`end`, `theorem`, `@[simp] theorem`, `def`/`abbrev`/`structure`/`inductive`, the ONE dotted
SET definition `def Prog.entry`, the one `rel_done` tactic macro, the ONE exact `instance` line (`natReflBEq`), `#guard`,
`#guard_msgs in #print axioms`), 0c KERNEL
(966 locked constants: 833 user-visible = 254 theorem types + 579 def/ctor/projection types+values, 133 reachable
generated, 467 exempt of 1433; the dump is the shared `KERNEL_DUMP_LEAN` meta command with the namespace re-targeted).
In-run paired controls on every run: `weaken-outcome` (0a, def `OutcomePreserves` + `fuel ≤ 1 →`), `narrow-h1-host`
(0a, H1 narrowed to the glue arm), `v3-include-vacuous-hyp` (0b; and 0c in full mode: KERNEL CHANGED on H1),
`v2-col0-continuation` (0b; and 0c in full mode: a column-0 `+ 1` after `def F : Nat := 200` -- 0a GREEN by the extent
rule, KERNEL CHANGED on `F`). Transcripts: §9.5. The authority copy of the three tables is the script; this is the mirror.

### 9.4 Binding (S1/S2) and the glue identity contract
- S1: a KNOWN-RED row whose direct arm equals CPython is a STALE PIN → `FAIL`, exit 1; control `--mutant stale-pin`
  (pins `raise-KeyError`) → `FAIL … STALE PIN (S1)`, exit 1 (§9.5).
- S2: `esc-user` / `esc-two` assert class identity AND MRO through `type(e).__mro__` on CPython (every run: `E ⊂
  IndexError`, `G ⊂ E ⊂ IndexError`) and on the direct arm the moment its pin flips. **Contract point for #585:** the
  glue arm has NO class objects -- `bridge.rs` emits `const err = new Error(name); err.name = name` -- so its identity is
  NAME-ONLY (the row asserts the name and that the object is a plain `Error`). If #585 is meant to give the glue
  `isinstance`-faithful classes too (`class E extends IndexError`), that is a second change to the same contract; the
  row's constructor assertion goes RED then and must be re-pinned. **Re-pinned after #729** (`e113e33d3`): the glue
  raises the module's own class, so the row asserts that the raised object's class chain (its constructor and each JS
  base by name) carries every name of `ESC_BASES`; a compiler from before `e113e33d3` raises a plain `Error` and the
  row is RED.

### 9.5 Evidence (command outputs, 2026-10-09, shipped binary `pyths`)
```
lake build                                  -> Build completed successfully (45 jobs).  (0 errors; ExcPropagation: 0 sorry)
comparator/whole_tree_axiom_gate.py gate --no-build
  GATE PASSED: 11810 decls across 20 modules — kernel-replayed; every axiom footprint ⊆ pinned; no user-declared axioms; no unsafe
  LEAN_PIN theorems=915 kernel_checked_decls=11810 sorry_decls=0 pinned=[Classical.choice, Quot.sound, propext] modules=20
exc_propagation_shipped_binding.py          -> rows=24 refused=4 [445-dummy, 445-out-buffer, nested-try, reraise-in-handler]
  known-red(direct)=[esc-user, esc-two] now-fixed=[] glue=on; RED-OK raise_before_write_back; RED-OK server ERROR_NAMES
  1<->2 swap; RED-OK glue __ERROR_NAMES 1<->2 swap; RATCHET ord-int STILL-LOUD-TRAP; RATCHET twin-ord-b1-index
  STILL-DIVERGENT; BINDING GREEN (except the pinned KNOWN-RED direct rows ['esc-user', 'esc-two'])   exit 0
  --mutant drop-check -> FAIL: 515-issue: direct ('err','IndexError',…) != CPython ('ok', 0, [])             exit 1
  --mutant stale-pin  -> FAIL: raise-KeyError: STALE PIN (S1) -- direct == CPython … still pinned KNOWN-RED  exit 1
scripts/gate_registry.py check              -> [gate-registry] 93 gates: 72 paired, 21 waived (ceiling 21); GATE-REGISTRY: PASS
spec_lock_exc.py --quick                    -> 0a text: 78 theorem statements + 129 definitions match; 0b grammar clean; 0c kernel: 965 locked constants match; drills weaken-outcome / narrow-h1-host RED on text, v3-include-vacuous-hyp / v2-col0-continuation RED on grammar; STATEMENT LOCK GREEN (exit 0)
spec_lock_exc.py (full, kernel drills)      -> the above + the unmutated source compiled standalone matches KERNEL_LOCK; kernel drill v3-include-vacuous-hyp -> KERNEL CHANGED on excOutcome_preserved; kernel drill v2-col0-continuation -> KERNEL CHANGED on F; STATEMENT LOCK GREEN (exit 0); `--drill all` -> 6/6 caught (exit 1 = RED as required)
```

### 9.6 Wiring
| Where | What |
|---|---|
| `scripts/lean_gate.sh` (every run) | `gate spec-lock-exc-quick … spec_lock_exc.py --quick`; `gate exc-propagation-binding-quick … exc_propagation_shipped_binding.py --no-glue` |
| `scripts/release.sh` Phase 6 (scrubbed mirror) | `gate spec-lock-exc … spec_lock_exc.py --statements-at f806a1a2` (kernel drills + provenance); `PYTHSCRIBE_PYTHS="$MBIN" gate exc-propagation-binding …` (both arms) |
| `scripts/gate_registry.py` | rows `spec-lock-exc{,-quick}`, `exc-propagation-binding{,-quick}`, each with the builtin control marker `PAIRED CONTROL FAILED` |
| `scripts/gate_manifest.json` | the four declared sites (two per driver) |
| `TRUST.md` | the A.5 row (after the UTF-8 row) |
| `verification/lakefile.toml` | the `ExcPropagation` target comment (phase 2) |

## 10. Lock revision 1 (2026-10-31): A4-E glue code 10 (`AttributeError`) inside the proof

**Owner approval.** `plan/v0.2.10_plan.md` §9 "A4-E decisions (user, 2026-10-30)", OQ-E1 "Extend the model": a lock revision
of `ExcPropagation.lean` adding glue code 10, on its own Lean branch (`feat/exc10-lean`) after the Lean RAM fix and before the
tag. Until it lands, A4-E's code 10 was outside the proof (A4-E evidence OQ-E1).

### 10.1 What A4-E shipped (the referent)
- CODEGEN `pyths_hir::wasm_analysis::exception_code`: `"AttributeError" => 10` (70cc7d35). The raise / handler name is admitted
  ONLY in a str kernel (`STR_KERNEL_EXCEPTIONS`, `wasm_analysis.rs` 1279-1291); the typed str checker REFUSES a user
  `raise AttributeError` (`str_subset.rs` 1347-1365; `test_a4e_try.py::test_a_user_raise_attribute_error_stays_off_the_wasm_path`),
  so the only shipped raise site is the engine's missing-slot str cell (`engine.rs` `__pyths_str_attr`, `engine_str.rs` 632;
  Q3: `'float'` / `'NoneType'` / `'NAType'`). `class_registry` accepts `WASM_BUILTIN_EXCEPTIONS` bases only, so no user class
  derives from it.
- HOST glue `bridge.rs __ERROR_NAMES`: rows 1..9 unconditional; row `10: 'AttributeError'` ONLY under `if str_glue`
  (`has_str_signature(exports)`: a `str` in an export signature), so every scalar module's glue stays byte-identical (R-A4-55,
  39d83453).
- HOST server `status.py ERROR_NAMES` (+ `ERROR_TYPES`) and the browser shims (`list_buffer.mjs` x4, `run_wasm_direct.mjs`):
  row 10 unconditional; all pinned value-for-value against `exception_code` and the bridge's SOURCE by
  `tests/pythscribe/test_server_err_code_508.py` (its mutant controls already use codes 10 / 11).

### 10.2 The model change (SET definitions revised; statements of H1-H6 textually unchanged, their predicates widened)
- `Cls` gains `attributeError`; `builtinParent` / `builtinAnc` give it the parent `Exception` (the wildcard arms; = CPython
  `AttributeError.__bases__`), checked by `#guard isSub [] .attributeError .exception && !isSub [] .attributeError .lookupError`.
- `builtinCode .attributeError = some 10`; `strKernelBuiltins = [.attributeError]` (`STR_KERNEL_EXCEPTIONS`).
- `Prog` gains `strMod : Bool` -- ONE flag for the two shipped module-kind predicates (`str_kernel` on the admission side,
  `has_str_signature` on the glue side). `clsOK s t k` admits `.attributeError` iff `s`; `stOK`/`stsOK`/`hsOK`/`funsOK` carry `s`;
  `admitted P = tblOK P.tbl && funsOK P.strMod P.tbl P.funs`. `tblOK` is unchanged (no `AttributeError` base).
- The glue literal is `glueFixedNames` (rows 1..9) and `glueStrRow` (row 10); `glueBuiltinNames strGlue = glueFixedNames ++ (if
  strGlue then glueStrRow else [])`. `serverBuiltinNames` carries row 10. `hostBuiltinNames a s` / `hostTable a s t` /
  `hostDecode a s t c`; `W.decode : Bool → ClassTable → Nat → Cls`; `hostTgt` decodes with `P.strMod`.
- `MatchFaithful w := ∀ s t names k, tblOK t → names.all (clsOK s t) → clsOK s t k → tgtMatches … = refMatches …`;
  `DecodeFaithful w := ∀ s t k, tblOK t → clsOK s t k → w.decode s t (w.code t k) = k`. `OutcomePreserves` /
  `EffectsPreserves` / `NoEffectAfterRaise` are textually unchanged (they quantify over `admitted P`, which now reads the kind).

**The exact statement changes (before → after).** `theorem excOutcome_preserved : ∀ a : HostArm, OutcomePreserves (shippedOn a)`
(unchanged text; `admitted` now admits str modules raising / handling code 10, so the theorem covers them).
`decode_shippedCode : ∀ a : HostArm, DecodeFaithful (shippedOn a)` (unchanged text; `DecodeFaithful` before:
`∀ t k, tblOK t = true → clsOK t k = true → w.decode t (w.code t k) = k`; after: `∀ s t k, tblOK t = true → clsOK s t k = true →
w.decode s t (w.code t k) = k`). `shippedMatch_iff_isinstance : MatchFaithful shippedW` (unchanged text; `MatchFaithful`
gains `∀ s` and `clsOK s t` the same way). `shippedCode_injective (t) (j k) (hj : clsOK t j) (hk : clsOK t k) …` →
`shippedCode_injective (s : Bool) (t) (j k) (hj : clsOK s t j) (hk : clsOK s t k) …`. `shipped_err_zero_of_norm … (hs : stOK P.tbl s)`
→ `… (hs : stOK P.strMod P.tbl s)`. Every §6b lemma that names `clsOK`/`stOK`/`RelE`/`RelA`/`RelS`/`hostTable`/`hostDecode`
gains the kind; `shippedCode_builtin_lt` goes from `< 10` to `< 11` (the tightest true bound). No headline obligation is weakened: on
`strMod = false` every definition is the old one, and the new quantifier only ADDS the str-module instances. **Qualified
(Codex C4 r1 NIT, classed under the old-program embedding `strMod = false`):** the statements below are formally WEAKER, and
each is accepted for the reason given -- §11.4 has the full per-statement table.
- `shippedCode_builtin_lt`: the numeric conclusion `< 11` replaces `< 10`, forced by code 10 itself; it is the tightest true
  bound, and its only use (builtin codes stay below the user range 100+, so `shippedCode_injective` separates them) still holds.
- The 15 refuters `postCallOff_stub_fails`, `postCallOff_effect_stub_fails`, `fallthroughInTry_stub_fails`,
  `fallthroughInTry_effect_stub_fails`, `legacyLowering_stub_fails`, `nestedTryReturn_stub_fails`, `tupleCatchAll_stub_fails`,
  `sharedCode_stub_fails`, `exactCodeOnly_stub_fails`, `swappedSubclass_stub_fails`, `handlerNoClear_stub_fails`,
  `targetBeforeRhs_stub_fails`, `raiseBeforeWriteBack_stub_fails`, `glueTableSwap_stub_fails`, `serverToday_stub_fails`: each is
  `¬ P w` for a universal `P` over the admitted domain, and that domain EXPANDED (str modules), so the negation has more
  possible counterexamples and is weaker as a sentence. The evidence is unchanged: every proof still exhibits its ORIGINAL
  concrete pre-revision witness (a `strMod = false` program), so each mutant is refuted by exactly the counterexample it was
  refuted by at the round-2 SET.

### 10.3 Proof shape
`hostBuiltinNames_lt` (`decide` over the four literals, no axioms) feeds `builtinNames_find_none` over both hosts and kinds;
`hostBuiltin_lookup` (host x kind x class, `simp`; the `.attributeError` / glue / `false` cell is closed from `clsOK false t
.attributeError = false`) is the builtin leg of `hostDecode_faithful`; the user leg is unchanged. `clsOK_mono` (a scalar module's
names are a str module's names) gives the S5 decode. `sim` is unchanged in shape (the kind is `P.strMod` throughout). All
`decide +kernel` sites stay under the target's 20000-heartbeat limit (`lean_ram_gate.py check`: 29 kernel evaluations, 27 before).

### 10.4 New witnesses and worlds
- Witnesses (`mkS` = a str module): `wAttrEsc` (`out[1] = 5; raise AttributeError` uncaught: `.exc .attributeError`, write kept),
  `wAttrCaught` (`except AttributeError` → -1), `wAttrExc` (the `Exception` catch-all → -2), `wAttrMiss` (`except (ValueError,
  IndexError)` misses → escapes). Admission pins: the same raise / handler in a SCALAR module is refused (`!admitted (mk (.raise
  .attributeError))`), `!tblOK [(0, .attributeError)]`. Both hosts agree with CPython on all four.
- Table pins: `(glueBuiltinNames false).map (·.1) == [1..9]`, `(glueBuiltinNames true).map (·.1) == [1..10]`,
  `serverBuiltinNames.map (·.1) == [1..10]`, `glueBuiltinNames true == serverBuiltinNames` (the 508 twin), `glueBuiltinNames false
  == serverBuiltinNames.take 9` (R-A4-55 on the table), `lookupName (glueBuiltinNames false) 10 == .exception` (the fallback),
  H4 at code 10 (`tgtMatches shippedW [] [.attributeError] 10`, not `[.valueError, .indexError]`).
- **M17 `glueNoStrRowW`** (the pre-A4-E glue, no row 10, on a str module): `wAttrEsc` reported as `.exc .exception` (the
  `|| 'Exception'` fallback; the pre-raise write kept -- only the kind axis is wrong); near-misses: `wAttrCaught` (caught in-kernel),
  `wRaise .valueError` (a scalar module). `glueNoStrRow_stub_fails : ¬ DecodeFaithful ∧ ¬ OutcomePreserves` (kernel `decide`).
- **S5 `glueStrRowAlwaysW`** (row 10 for every module): `glueStrRowAlways_outcome_blind : OutcomePreserves glueStrRowAlwaysW` --
  the OUTCOME axis cannot see the scalar side of R-A4-55 (no scalar kernel raises code 10). That side is a TABLE pin here and
  the A4-E glue-bytes gate (`a4e-engine-str-lanes`), not an outcome claim of this file.

### 10.5 What stays OUTSIDE the proof (stated, not assumed away)
1. The AGREEMENT of the two shipped kind predicates (`str_kernel` ⇒ `has_str_signature`): the model has one flag. In the
   shipped code the only code-10 raise site is `__pyths_str_attr(v: str, …)`, whose `str` parameter makes both true; a module where
   a str kernel has no `str` export signature (a str local only) would decode its code 10 with the glue's fallback, and is NOT
   representable here. Evidence: code reading (`str_subset.rs::touches_str`, `bridge.rs::has_str_signature`); a shipped test of
   this corner would be a follow-up (final report, open questions).
2. The BYTE identity of a scalar module's glue (R-A4-55): the model pins the TABLE only (S5 above).
3. The user-`raise AttributeError` refusal: the model ADMITS the raise in a str module (its domain is a superset), so the theorem
   also covers the lowering a user raise would take if it were admitted; nothing depends on the refusal.
4. The host copies without a model arm (`list_buffer.mjs` x4, `run_wasm_direct.mjs`): the 508 pin.

### 10.6 Binding (lock revision 1)
- `exc_propagation_shipped_binding.py` gains the TABLE TRANSLITERATION leg (runs first in every mode; `--tables-only` needs no
  binary): Lean `builtinCode` == `exception_code`; `glueFixedNames` == the bridge's UNCONDITIONAL rows; `glueStrRow` == the rows
  under `if str_glue` (so row 10's conditionality in the SOURCE is bound, not just its presence); `serverBuiltinNames` ==
  `status.py ERROR_NAMES`. Paired RED controls in-run: a Lean row 10 renamed, the bridge's `if str_glue` guard removed, the status
  row 10 dropped, `exception_code("AttributeError")` moved to 11. The `raise-K` rows stay 8: a user `raise AttributeError` is
  refused to WASM, so code 10's shipped-path host observable is `tests/pythscribe/data_engine/test_a4e_try.py` /
  `test_a4e_cells.py` (the engine's missing-slot cells under pip wasmtime).
- The Lean false-world controls (each must fail `lake build ExcPropagation`; run 2026-10-31, all RED): `glueStrRow` row 10 →
  `.typeError`; `glueBuiltinNames` ignoring the kind (row 10 unconditional); `serverBuiltinNames` row 10 dropped;
  `builtinCode .attributeError => 11`.

### 10.7 Lock, gates, RAM
- `spec_lock_exc.py --print-lock --new-set-rev 38bf25ea --repo .` re-recorded the three tables (84 theorem statements, 143
  definitions, 989 kernel constants; counts `constants 1461, user_visible 856, theorems 261, defs 595`); `SET_REV = "38bf25ea"`.
  The five in-run drill anchors are unchanged in the Lean text, so every drill still bites.
- The gate lines `--statements-at f806a1a2` in `scripts/gate_registry.py` (rows `spec-lock-exc{,-quick}`), `scripts/lean_gate.sh`
  and `scripts/release.sh` Phase 6 are PROTECTED (H5) and are NOT edited on this branch: they must become `--statements-at 38bf25ea`
  with the merge (the owner's edit; listed in the final report). Until then `spec-lock-exc-quick` is RED on this branch by design
  (the provenance check against f806a1a2 reports the revised SET declarations as CHANGED -- the lock doing its job).
- RAM: `lake build ExcPropagation` largest `lean` process 804 MB before → 844 MB after (peak commit, Job Object; 16 s both),
  against the 3800 MB build budget; no budget constant touched; `lean_ram_gate.py check` GREEN.
- Linux re-measurement (2026-11-02, cloud task C4; Lean 4.31.0, 4 CPUs; max RSS of the child processes, `getrusage`):
  `lake build ExcPropagation` 819 MB at `origin/main` 7e7fc05a → 861 MB on this branch (18 s both); the whole `lake build`
  1826 MB → 1864 MB (its peak is `PythExpandVerify`, unchanged); the whole-tree pin `theorems=940` → `theorems=946`,
  `sorry_decls=0` on both.

## 11. Lock revision 2 (2026-11-04, cloud task C4 round 2): the Codex C4 r1 fixes

**Owner sign-off.** The task brief (C4 r2) carries the owner's H5 sign-off for moving the statements-lock reference from
`--statements-at f806a1a2` to the lock-revision-2 SET commit (the commit that carries this section; `SET_REV` in
`spec_lock_exc.py`). The orchestrator applies the gate-line edits at merge (`scripts/gate_registry.py`, `scripts/lean_gate.sh`,
`scripts/release.sh`); they are not edited on this branch. No Lean theorem statement and no Lean definition changes in this
revision: the Lean diff is a docstring (`BOp`) and three `#guard` pins (§11.3), so the three Lean lock tables are unchanged;
what is new is that this FILE is locked (§11.2) and the binding EXECUTES the code table (§11.1).

### 11.1 The executed code-table leg (Codex r1 BLOCKER at `exc_propagation_shipped_binding.py:104`)
The lock-revision-1 table leg reads the generator's SOURCE. Codex planted `let str_glue = false;` before the row-10 conditional
in `bridge.rs`: the table leg and its four controls stayed GREEN while the emitted str glue lacked row 10 and decoded code 10 as
`Exception`. A binding that reads the source proves nothing about the emitted artifact, so the binding now EXECUTES it:
- Rows: every arm of the shipped `exception_code` (parsed from `wasm_analysis.rs`, never hand-listed; equal to the Lean
  literals by the table leg), codes 1..10, each on BOTH module kinds: a str module (`@wasm def f(s: str) -> str`, which takes the
  str glue, `has_str_signature`) and a scalar module (`def f(a: int) -> int`, the scalar glue). 20 planted rows per run.
- PLANTED (every row): the carrier is compiled twice, `raise ValueError` and `raise TypeError`; the two `.wasm` must differ in
  exactly ONE byte, inside the code section, preceded by `i32.const` and followed by `global.set` -- the user's raise site. That
  byte is set to the row's code. The UNCHANGED emitted glue runs the module under node; the server arm runs it under wasmtime.
  This is the only way to execute code 10: its sole shipped raise site is the engine's missing-slot str cell, and a user
  `raise AttributeError` is refused in both kinds.
- The caught class and message must equal the LEAN PIN -- the Lean glue literal of that kind (`glueFixedNames` ++ `glueStrRow`
  iff str) with `lookupName`'s `|| 'Exception'` fallback, or `serverBuiltinNames` -- and CPython 3.14.7's `raise K` (class,
  `str(e)`, and the exception line for the glue's message). Where the compiler REFUSES `raise K` in that kind, the code is
  UNREACHABLE from source there and the Lean pin alone binds it: that is exactly scalar code 10, whose glue decodes it with the
  fallback (R-A4-55; the S5 world of §10.4). The str glue's code 10 is `AttributeError` == the Lean pin == CPython.
- DIRECT (where admitted): `raise K` and `raise K("m")` compiled from source, glue and server == CPython (class, `str(e)`, MRO on
  the server). One KNOWN-RED message pin, PRE-EXISTING (the bridge is unchanged on this branch): the glue writes
  `KeyError: m` where CPython's exception line (and the pyths JS runtime's `String(e)`) is `KeyError: 'm'`, on both kinds; a pin
  whose row now equals CPython is a STALE PIN and FAILS the run (backlog entry in the C4 r2 report).
- Paired RED controls, in-run: `codex-plant-no-str-row` (the emitted str glue with its row-10 line removed: the artifact Codex's
  plant emits), `scalar-glue-gains-row-10` (the scalar side of R-A4-55), `server-row-10-dropped` (`status.ERROR_NAMES` without
  row 10), `table-row-dropped` (the executed set shrunk: the coverage check must FAIL). The SOURCE-level plant was also run
  (bridge.rs with `let str_glue = false;` in a scratch worktree, rebuilt): the table leg stays GREEN on it, the code-table leg
  is RED (`code 10 (AttributeError) str glue: emitted artifact raised 'Exception' ... != Lean pin 'AttributeError'`); §12.
- With the glue arm requested (no `--no-glue`), a missing `node` now FAILS the run instead of silently dropping the glue arm.

### 11.2 The lock pins this file (Codex r1 SHOULD-FIX at `spec_lock_exc.py:1466`)
`spec_lock_exc.py` gains layer **0d DOC**: every section of `EXC_PROPAGATION_STATEMENTS.md` (the preamble and each `#`-heading
to the next heading, outside code fences), whitespace-normalised, sha256[:16], in `MD_LOCK`, keyed by its heading. A CHANGED,
MISSING or ADDED section is RED until re-recorded; the parser must find the `## 1.` statement table and the `## 10.` / `## 11.`
sections, else the layer is vacuous and RED. In-run paired controls (every run): `md-statement-edit` (the H1 row of §1 weakened),
`md-s10-prose-edit` (§10.2's strength sentence edited), `md-section-dropped` (§10.5's heading removed), `md-section-added` (an
unrecorded claim section appended): each must be RED on layer 0d. Provenance (`--statements-at REV`) also compares every section
of the file at REV with HEAD (CHANGED / MISSING RED; ADDED allowed, as for declarations), with the paired control
`prov-md-planted`; `--print-lock` re-records `MD_LOCK` and refuses to change a section that was SET at `SET_REV` without
`--new-set-rev`. So a change to a statement, or to the §10 prose the lock claims, can no longer pass without a re-lock.

### 11.3 The division abstraction (Codex r1 SHOULD-FIX at `ExcPropagation.lean:384`)
`BOp.div` is documented as abstracting a division-family raise cell (float `/` among them), but `binVal` -- SHARED by both
evaluators -- gives it the value `Int.fdiv`. An admitted kernel that returns the cell's value (`return 1 / 2`) therefore has
model value `0` on both sides, where CPython's `1 / 2` is `0.5`: H1 proves `0 = 0`, not CPython's value. The claim is restated,
not the proof: **EVERY component of H1, H2 and H6 is preservation MODULO the division abstraction** -- the shipped lowering
does what the MODEL evaluator does, where the cell's value is the model's `Int.fdiv` on both sides (not CPython's). That
bounds more than the returned and stored VALUES (lock revision 2's wording, Codex C4 r2 SHOULD-FIX at line 49): a quotient
that reaches a branch, a loop test, an index or a call argument changes CONTROL FLOW, so exception OCCURRENCE, the escaping
CLASS, the caught handler, WHETHER a store happens and the trace SHAPE are the model's too. `if 1 / 2: raise ValueError`
raises `ValueError` in CPython while both evaluators take the false branch and return normally; `if 1 / 2: out[0] = 7` stores
in CPython and makes no store in the model. So the theorems state CPython's behaviour only on kernels whose behaviour does
not depend on a `/` quotient's value (no `/` cell, or one whose value reaches no branch, loop test, index, call argument,
store, return OR DIVISOR); on the rest they state the model's. The RAISE channel of a `/` cell (÷0 → `ZeroDivisionError`,
and nothing after it runs) is one of those dependents: it is CPython's only when the cell's divisor does not depend on a
quotient and reaching the cell does not either; otherwise it is the model's too. `return 1 / (1 / 2)` raises
`ZeroDivisionError` in BOTH evaluators (the inner quotient is `Int.fdiv 1 2 = 0`), where CPython returns `2.0`; and
`if 1 / 2: return 1 / 0` followed by `return 0` returns `0` in both, where CPython raises. H3 (the lowering alone), H4 (the class match), H5/H5' (the code tables) and S1 compare nothing
with CPython's arithmetic and are not affected. Chosen over restricting the domain
(admission excluding every program whose observables depend on a quotient) because that needs a data-flow admission predicate
and a re-proof of `sim` under it, for no change in what is bound: the cell's value semantics belongs to the arithmetic folds
(`C1C3C4Outcome`, the #493a cells) and is shipping-bound by the binding's `ord-b1` / `515-*` rows, not here. The gap is a
checked fact (§9 of the .lean): `#guard binVal .div 1 2 == some 0`, the kernel `return 1 / 2` admitted with `hostRef … .out ==
.ok 0` and `hostTgt shippedW` equal to it, and the kernel `out[0] = 1 / 2` storing `0` (trace `⟨1,0,0⟩`, lists `[[1,2,3],[0,7,7]]`); since lock revision 3 also the
two control-flow kernels: `if 1 / 2: raise ValueError` returns `.ok 0` in BOTH evaluators (CPython raises), and
`if 1 / 2: out[0] = 9` leaves the lists `[[1,2,3],[7,7,7]]` with an EMPTY trace in both (CPython stores); since lock
revision 4 also the quotient-valued divisor: `return 1 / (1 / 2)` gives `.exc .zeroDivisionError` in `hostRef` and
`hostTgt shippedW` alike (CPython: `2.0`), and `if 1 / 2: return 1 / 0` then `return 0` gives `.ok 0` in both (CPython
raises). `TRUST.md` (the A.5 row), §1 (H1, the Model paragraph) and the `BOp` docstring say
the same. The docstring's stale "an int `//` ÷0 TRAPS" is corrected (a `ZeroDivisionError` since `bbce8ad7`; still not modelled).

### 11.4 Statement strength vs lock revision 0 (Codex r1 NITs; old-program embedding `strMod = false`)
| Class | Statements |
|---|---|
| STRONGER (the obligation now also covers the admitted str-module / `AttributeError` programs) | `excOutcome_preserved`, `excEffects_preserved`, `exc_noEffectAfterRaise`, `shippedMatch_iff_isinstance`, `shippedCode_injective`, `decode_shippedCode`, `shipped_err_zero_of_norm`, `exc_joint_preserved`, `raiseBeforeWriteBack_outcome_blind`; supporting: `clsOK_inDom`, `builtinAnc_not_contains`, `userChain_spec`, `shippedCode_injective_aux`, `builtinNames_find_none`, `isSub_spec`, `exception_mem_ancOf`, `isSub_exception`, `caughtBy_chain_spec`, `tgtMatches_shipped`, `shippedCode_ne_zero`, `sim`, `err_zero_aux` |
| EQUAL | `host_faces_iff_eq`, `postCallOff_hang_stub_fails`, `postCallOff_w515_outcome_blind`; `clsOK_user_mem`, `clsOK_user_cons`, `funsOK_getD`, `stOK_entry`, `admitted_parts` (the kind threaded through); `hostTable_eq` (per-host decomposition; the former incidental cross-host literal identity no longer holds for scalar modules, which is R-A4-55 itself) |
| WEAKER, accepted | `shippedCode_builtin_lt` (`< 11` for `< 10`: forced by code 10, the tightest true bound, its use unaffected); the 15 refuters listed in §10.2 (a negated universal over an expanded domain; each proof keeps its original witness) |

### 11.5 What stays outside (unchanged from §10.5, plus)
- The planted rows execute the EMITTED glue and module with the raise site's code patched; they bind the host DECODE of every
  code on both kinds, not a source program that raises code 10 (there is none: refused). The engine's own code-10 raise is
  bound by `test_a4e_try.py` / `test_a4e_cells.py` (pip, wasmtime), as in §10.6.
- The glue's message FORMAT for `KeyError` (pinned KNOWN-RED, pre-existing) and the glue's name-only identity (S2, §9.4).

## 12. Record (lock revision 2, 2026-11-04, Linux cloud, Lean 4.31.0, 4 CPUs; ADDED after the SET, not part of it)
- SET revision `0b19844c` (it supersedes the first SET commit `80bf91d6` of the same day, whose §1 / §11.3 named only H1/H6:
  the self-review found H2's stored values carry the same abstraction). `spec_lock_exc.py --print-lock --new-set-rev 0b19844c`:
  the three Lean tables are byte-identical to lock revision 1 (84 theorem statements, 143 definitions, 989 kernel constants);
  `MD_LOCK` is new. This section was added after the SET and re-recorded without `--new-set-rev` (an ADDED section).
- Lock: `STATEMENT LOCK GREEN` (0a 84 + 143, 0b, 0c 989, 0d every section; 9 cheap + 2 kernel drills RED as required);
  `--statements-at 0b19844c`: `STATEMENT PROVENANCE GREEN` (4 provenance drills + bogus-rev + unknown-flag RED);
  `--drill all`: 19 of 19 caught (exit 1). Against the old reference `--statements-at 38bf25ea`, provenance is RED on the
  statements document (sections changed since): the gate lines must move to `0b19844c` (H5, signed off).
- Binding (`exc_propagation_shipped_binding.py`, release binary): `BINDING GREEN (except the pinned KNOWN-RED direct rows
  ['esc-user', 'esc-two'])`; the code-table leg `10 codegen rows x 2 kinds executed (glue + server)`, 13 `RED-OK` controls in
  the full run; `--no-glue` GREEN (server arm; `server-row-10-dropped`, `table-row-dropped` RED); `--mutant drop-check` and
  `--mutant stale-pin` exit 1. Peak RSS 58 MB.
- The SOURCE plant (bridge.rs with `let str_glue = false;` before the row-10 conditional, scratch worktree, release rebuild):
  `--tables-only` -> `TABLE LEG GREEN` (Codex's finding reproduced); `--code-table-only` -> exit 1 with
  `code 10 (AttributeError) str glue: emitted artifact raised 'Exception' message 'Exception' != Lean pin 'AttributeError'`.
- Pre-existing, observed by the new rows, NOT this branch's (no compiler / runtime file differs from main): the glue's
  `KeyError: m` message (KNOWN-RED pin); the pip server's `ServerFfiError: list 0 of f landed at unaligned offset 9` for
  `@wasm def f(xs: list[int], out: list[int]) -> int: raise ValueError("m")` (CPython: `ValueError('m')`); the
  `twin-ord-b1-index` ratchet reads `NOW-FIXED (update the pin)` on the merged tree. All three are backlog entries.

## 13. Lock revision 3 (2026-11-05, C4 round 3, local Windows): the Codex C4 r2 fixes (ADDED after the SET `beaca965`)

### 13.1 The division abstraction scopes every dependent claim (Codex r2 SHOULD-FIX at line 49)
Lock revision 2 qualified only the returned and stored VALUES. A quotient that reaches a branch changes control flow, so
exception occurrence, the escaping class, whether a store happens and the trace shape are bounded too: §1 (H1, H2, H6, the
Model paragraph), §11.3, the `BOp` docstring, the §9 comment and `TRUST.md` now say "every component, modulo the division
abstraction", and state CPython's behaviour only for kernels whose behaviour does not depend on a `/` quotient's value. Six
`#guard`s pin `if 1 / 2: raise ValueError` (admitted; `.ok 0` in `hostRef` and `hostTgt shippedW` alike, where CPython
raises) and `if 1 / 2: out[0] = 9` (lists unchanged, EMPTY trace in both; CPython stores). No theorem statement, definition
or kernel term changed: `spec_lock_exc.py --print-lock --new-set-rev beaca965` re-recorded only MD_LOCK's §1 and §11.3 (and
this section); the gate lines move from `--statements-at f806a1a2` to `beaca965` (H5, the orchestrator at merge).

### 13.2 The generated edge sweep (Codex r2 BLOCKER at `exc_propagation_shipped_binding.py:571`)
`verification/exc_propagation_edge_sweep.py`, a leg of every full binding run: the classes of `exception_code` (parsed) and
a user subclass of each (20) x the argument catalogue (bare, `()`, `""`, `"m"`, non-BMP, a lone surrogate, NUL, combining
marks, int, None, two args, a str subclass: 12) x six access paths (function, method, nested try, bare re-raise,
`raise ... from`, except-tuple) x three probe kinds (the str-glue kind `@wasm (s: str) -> str`, the scalar kind, a catching
probe that returns the caught handler and `type | str | repr | args | isinstance chain`) = 4320 cells, 7740 host rows (glue
under node, the server/package runtime `ServerKernel`, `pyths run`), each against `py -3.14` (3.14.7) running the same source.
The binding's own direct rows now run bare `K`, `K("")` and `K("m")` (r2 sent `""` to the bare class).
Pre-existing divergences, all on main `d9a2a51a` (no compiler or runtime source differs: `git diff --quiet d9a2a51a HEAD --
crates runtime pythscribe Cargo.toml Cargo.lock`, exit 0), are KNOWN-RED pins in `exc_edge_sweep_pins.json` (a stale pin
FAILS); `EXC_EDGE_SWEEP_MAIN_VS_HEAD.md` has the main-vs-head classification and the five defect classes (a lone-surrogate
source escape compiled as text; the #585 server user class; `pyths run`'s TypeError not an `Exception`; a WASM raise dropping
a non-str argument or truncating extra ones; the glue's `Name: raw` message). The pins hide nothing NEW: S2 IS the
existing M16 / #585 KNOWN-RED on H1's server arm (today's server decode of a user class, already pinned in the binding);
S1, S3, S4 and S5 are payload/format rows outside the model (the theorems bind the CLASS, not the payload; the inline
`pyths run` host of S3 is not a `HostArm`; S3 includes the `None` -> `null` leak: `TypeError(None)` reads `str(e) ==
'null'`); the glue/server class of every admitted builtin row equals CPython's. Paired controls (in-run):
`empty-msg-bare` (the r2 generator defect replanted: every required row RED), `observable-dropped`, `row-dropped`.

## 14. Lock revision 4 (2026-11-05, C4 round 4, local Windows): the Fable C4 r3 fixes (ADDED after the SET `38babdb2`)

### 14.1 The raise channel is a quotient dependent too (Fable r3 BLOCKER at §11.3)
Revision 3 called the RAISE channel of the `/` cell CPython's "on every kernel". A quotient-valued divisor breaks it:
`return 1 / (1 / 2)` is `1 / 0` in the model (`.exc .zeroDivisionError` in both evaluators), where CPython returns `2.0`;
and a quotient-guarded `÷0` (`if 1 / 2: return 1 / 0`, then `return 0`) returns `0` in both, where CPython raises. §1 (H1
row, Model paragraph), §2 (the H1/H2 FA cells), §11.3, `TRUST.md` (A.5 row), the `BOp` docstring, the module header and
the §9 comment now say the raise channel is CPython's only when the cell's divisor, and reaching the cell, do not depend on
a quotient; the observer list is one list everywhere (branch, loop test, index, call argument, store, return, divisor).
The docstrings of `OutcomePreserves`, `EffectsPreserves`, H1, H2 and H6 carry the same qualifier (Fable r3 SHOULD-FIX;
docstrings are blanked by the lock's extractor and are not kernel terms). Six `#guard`s pin the two witnesses (admitted;
`hostRef` outcome; `hostTgt shippedW = hostRef`). No theorem statement, definition or kernel term changed:
`spec_lock_exc.py --print-lock --new-set-rev 38babdb2` re-records MD_LOCK only (§1, §2, §11.3, §13 changed; §14 added).

Audit of every dependent claim (statements file, `TRUST.md`, the .lean comments and docstrings), each with its disposition:
| Claim (where) | Disposition |
|---|---|
| "whether the cell itself raises (÷0) is CPython's" (§1 H1 row) | SCOPED: CPython's only for a non-quotient divisor reached independently of a quotient |
| "the RAISE channel ... is CPython's on every kernel" (§11.3) | SCOPED, the same; witnessed by the two new kernels |
| "whether the cell raises, ÷0 → ZeroDivisionError, is CPython's" (`TRUST.md` A.5) | SCOPED, the same |
| "The raise channel (÷0 -> ZeroDivisionError) is CPython's" (.lean §9 comment) | SCOPED, the same |
| observer lists "no branch, store, return or call observes" (§1, §11.3) | UNIFORM: branch, loop test, index, call argument, store, return, divisor |
| "a division RAISE cell ... bounds every behaviour depending on the quotient" (§1 Model) | KEPT, the quotient-valued divisor named |
| `OutcomePreserves` / H1 "equals CPython's" (.lean docstrings) | QUALIFIED: modulo the division abstraction |
| `EffectsPreserves` / H2 "equal CPython's" (.lean docstrings) | QUALIFIED, the same |
| H6 "full host equality" (.lean docstring) | QUALIFIED: equality with `hostRef`; CPython's modulo the abstraction |
| module header "`//` (÷0 → ZeroDivisionError)" (.lean) | QUALIFIED: a division cell whose value is `Int.fdiv`, claims modulo the abstraction |
| §2 audit H1 FA "value, occurrence and class", H2 FA "CPython in-place mutation semantics" | QUALIFIED: modulo the division abstraction |
| H2 row (§1), TRUST "the same division abstraction bounds the stored values AND whether a quotient-guarded store happens" | ALREADY SCOPED ("when that depends on a quotient" covers a raise that cuts the trace) |
| H6 row (§1) "modulo the division abstraction on every component" | ALREADY SCOPED |
| H3, H4, H5/H5', S1 (§11.3: compare nothing with CPython's arithmetic) | UNAFFECTED (lowering-only, class match, code tables) |
| `MatchFaithful` "decides exactly CPython's `isinstance`" (.lean, §1 H4) | UNAFFECTED (class match on admitted names; no arithmetic) |
| §2 SO "All 14 `#guard hostRef` values are re-checked against LIVE CPython" | UNAFFECTED: a fact about the 14 rows (`wOrd` divides by the parameter `0`, no quotient divisor) |
| §3 M13 / §4 `ord-b1` (ZeroDivisionError before IndexError) | UNAFFECTED: the divisor is a parameter, not a quotient |
| §13.2 "None is inside H1-H6's model" | CORRECTED: S2 IS the M16 / #585 KNOWN-RED on H1's server arm; S1/S3/S4/S5 outside the model; nothing NEW hidden |

### 14.2 The edge sweep (Fable r3 SHOULD-FIXes)
- `stale-pin` in-run control: the ratchet verdict is one function (`judge`), used by the run and by the control; one GREEN
  row per observed host planted into the pins must be STALE, and a pin naming no generated row must FAIL
  (`RED-OK control stale-pin: 3/3 planted GREEN pins STALE ... + the unobserved pin FAIL`).
- The `raise ... from` cause is compared (`type(e.__cause__).__name__`, `repr(e.__cause__)`) in the catching probe, at
  `pyths run` and on the server: 720 `from` rows carry it, all equal to CPython's `ValueError|ValueError('c')`; 0 server rows
  (`raise ... from` is not WASM-admitted). 104 `from` pins re-recorded (60 S1, 44 S3): the same pre-existing divergence plus
  the correct cause; identical on main `0d473986` (`MAIN-VS-HEAD unchanged=7740 ... REGRESSION=0 new=0 dropped=0`).
- The sweep runs in every FULL binding run (glue arm on: `release.sh` Phase 6) and in the quick `--no-glue` leg only with
  `--edge-sweep`; no gate-line change. Quick leg (`lean_gate.sh`'s `--no-glue`) 23 s; with `--edge-sweep` (the round-3
  behaviour) 262 s, `EDGE SWEEP GREEN (351 pinned KNOWN-RED rows)`.

### 14.3 Record (Windows, Lean 4.31.0)
- `lake build` (incremental, `ExcPropagation` rebuilt): `Build completed successfully (47 jobs)`, 12 s, largest process
  604 MiB. Whole-tree axiom gate (alone): `GATE PASSED: 12574 decls across 21 modules`, `LEAN_PIN theorems=977
  kernel_checked_decls=12574 sorry_decls=0`, 126 s, largest process 3638 MiB (budget 5600). Round 3 (for the record, from
  the round-3 report): `lake build` 323 s / 2209 MiB, axiom gate 3728 MiB, the `lean_ram_gate.py selftest` 3942 MiB (the
  gate's own planted control in a throwaway package; not a measured step, so outside the 3800 build budget).
- Binding full leg: `BINDING GREEN (except the pinned KNOWN-RED direct rows ['esc-user', 'esc-two'])`, every control
  `RED-OK` (13 binding + 4 sweep, plus the cause floor), sweep `cells=4320 rows=7740 ok=6339 known-red=1401 fail=0 stale=0`, 348 s, tree peak
  260 MiB.

## 15. Lock revision 5 (2026-12-01, #565 round 2): the generated-raise codes inside the proof (ADDED after the SET `38babdb2`)

### 15.1 What #565 shipped (the referent)
A raise the WASM compiler GENERATES no longer sets its class's code. It sets its site kind's own code (32..99) from the
ONE generated-raise table (`verification/message-table.json` `generated_raises`), so every host can name CPython's class
and message from the code alone. A user `raise X` and `assert` keep the class code. Three shipped artifacts changed:
- the sites: `emit_generated_raise(GenRaise::X)` (emit.rs); the list load sets `ListIndex` (35), the list store
  `ListAssignIndex` (36), and the division cell `IntTrueDivZero` (33, int operands) or `FloatDivZero` (34);
- the handler match: `codes_caught_by` adds every `GenRaise::ALL` entry whose class is the handler's name (CPython
  matches by class only, `PyErr_GivenExceptionMatches`);
- the hosts: the glue `__check_err` (`bridge.rs`), the shims and `status.py` (`code_class` / `code_exception`) look the
  generated table up first.

Before this revision, the model still set the class code at a generated site. For `xs[3]` it set 3 where head sets 35,
and its host tables decoded 35 to the generic `Exception`. The model described main, not what ships.

### 15.2 The model change (SET definitions revised; H1-H6 textually unchanged)
- `genRaiseRows` and the `gen<Entry>` constants are GENERATED into a marked region of the .lean file by
  `scripts/gen_generated_raises.py` from the same rows as the `GenRaise` enum, the JS table and the pip table. The
  generator's `--check` fails on a drifted region, and one of its in-run controls changes a Lean row's class.
- `W` gains two knobs. `gen : Site → Nat` holds the codes the generated sites set (shipped: `siteCode`, which names
  `genListIndex`, `genListAssignIndex` and `genIntTrueDivZero`). `genCaught` holds the rows `codes_caught_by` adds
  (shipped: `genRaiseRows`). `tgtE` / `tgtS` raise `w.gen site` at the three generated sites; `raise k` still raises
  `w.code t k`.
- `tgtMatches` gains the generated leg `names.any (fun h => (genCaughtBy w.genCaught h).contains err)`.
- `hostTable` = `genRaiseRows ++ (class rows ++ custom rows)`. `serverTodayDecode`, the M15 literal and the S4 table
  carry the generated rows too, as the shipped server and glue do today.
- The simulation relations carry a raised class `k` by ANY code `c` with `Rep t k c`: its class code, or a generated
  row `(c, k)`. The handler and decode steps are discharged by `tgtMatches_rep` and by `hostDecode_gen`.

### 15.3 New laws, worlds and witnesses
- H7 `shippedSites_generated`, H4g `shippedMatch_generated`, H5'' `decode_generated` (§1).
- M18 `genUncaughtW` (`genCaught := []`): `except IndexError` misses `xs[3]`. Refuted by `genUncaught_stub_fails`
  (¬H4g ∧ ¬H1, witness `wGenCaught`).
- M19 `preGenHostW` (the pre-#565 host table): an uncaught `xs[3]` is reported as `Exception`. Refuted by
  `preGenHost_stub_fails` (¬H5'' ∧ ¬H1, witness `wGenEsc`).
- M20 `mainSitesW` (main's site codes): `¬SiteCodes`. The class axis cannot see it: the witness panel is
  outcome-identical. The message it loses is the `MessageData` / binding layer's.
- Witnesses `wGenEsc` (the reviewer's `xs[3]`), `wGenCaught`, `wGenStore`, `wGenDiv`, `wGenMiss`, `wGenUser`, and
  `wSubRevR`: M11's discriminating witness is now a user `raise IndexError`, because `xs[10]` sets a generated code that
  the swapped custom walk never lists. The trace pins of M3, M5 and M12 read the pending code 35, not 3.

### 15.4 What stays outside
- The MESSAGE (the class model has none). It is `MessageData.generatedRaise` (from the same rows) plus the binding's
  generated-row legs.
- The 25 table entries no fragment site reaches. They are inside H4g and H5'' as table rows. Their sites are held to
  the table by the structural scan (`scripts/gen_generated_raises.py --scan`), not by the simulation.
- The float division cell (34): same class as the model's 33 (`#guard`).

