#!/usr/bin/env python3
"""STATEMENT + DEFINITION + KERNEL LOCK for verification/ExcPropagation.lean (A.5 exceptions fold, phase 2).

The SAME three-layer mechanism as the UTF-8 L2 lock (the `spec_lean_drift_utf8` module's layer 0; its extractor,
grammar engine, kernel-dump meta command and lock-set rule are IMPORTED from that module, re-targeted at
`ExcPropagation`), applied to the statements the Fable L5 review SET at round 2 (0 blockers):

  0a TEXT    -- every column-0 `theorem` of the file: statement text from `theorem` to the first `:=`, whitespace-
              normalised, sha256[:16] (LOCK: 78 text-locked theorem statements; the 4 `@[simp] toT_*` lemmas are
              kernel-locked only, 0c); every column-0 `def`/`abbrev`/`structure`/`inductive` and the one admitted
              `instance`: the WHOLE declaration (DEF_LOCK). A changed / removed / ADDED theorem or definition is RED.
  0b GRAMMAR -- a fail-closed allowlist of what may stand at column 0 (`theorem`, `def`, the four `mutual`/
              `end` lines, `#guard`, `#guard_msgs in #print axioms`, the one `rel_done` tactic macro, the exact
              namespace lines, the ONE exact admitted instance line
              `instance (priority := high) natReflBEq : ReflBEq Nat := ⟨fun {_} => decide_eq_true rfl⟩`, comments).
              `variable`, `include`, `omit`, `section`, `private`, `attribute`, `notation`, `local`, `noncomputable`,
              `set_option … in` (the file uses none; the allowlist carries none), any OTHER `instance`, `example`, a
              bare continuation line: RED.
  0c KERNEL  -- the ELABORATED kernel terms (type of every theorem, type AND value of every def, plus every
              generated constant they reach), emitted by Lean's own `Expr` serialisation (KERNEL_LOCK), so
              meaning placed OUTSIDE the hashed text (a column-0 continuation, a `variable`+`include in`, a
              `private` helper) is RED even where 0a is GREEN. Import mode (the built .olean) on every run.
  0d DOC     -- (lock revision 2, C4 round 2; Codex C4 r1 SHOULD-FIX) EXC_PROPAGATION_STATEMENTS.md, the statements'
              plain-English table (§1) and the lock-revision prose (§10, §11) the lock CLAIMS: every section (heading to
              next heading, outside code fences) whitespace-normalised, sha256[:16] (MD_LOCK, keyed by the heading).
              A CHANGED / MISSING / ADDED section is RED; the required sections (§1, §10, §10.2, §11) must be found.
              In-run controls: `md-statement-edit` (H1's row weakened), `md-s10-prose-edit` (§10.2 edited),
              `md-section-dropped` (§10.5's heading removed), `md-section-added` (an unrecorded claim section): each RED
              on 0d. `--statements-at REV` compares every section at REV too (`prov-md-planted` RED); `--print-lock`
              refuses to re-record a section SET at SET_REV without `--new-set-rev`.

IN-RUN PAIRED CONTROLS (the anti-vacuity rule d', on every run; the file is never touched):
  * `weaken-outcome`     (0a, def)      `OutcomePreserves` weakened with `fuel ≤ 1 →`  -> CHANGED definition
  * `narrow-h1-host`     (0a, theorem)  H1 narrowed to the glue arm only             -> CHANGED theorem
  * `v3-include-vacuous-hyp` (0b + 0c)  `variable`+`include in` a vacuous hypothesis on H1 -> GRAMMAR RED and,
                                        compiled standalone with the dump, KERNEL CHANGED on H1 (full mode)
  * `v2-col0-continuation`   (0b + 0c)  a column-0 `+ 1` after `def F : Nat := 200` -> GRAMMAR RED and KERNEL
                                        CHANGED on `F` (full mode); 0a is GREEN by construction (extent rule)
  * `set-option-in`          (0b)       `set_option autoImplicit true in` before a SET def -> GRAMMAR RED (the
                                        option-line allowlist is EMPTY: the file uses no `set_option … in`)
  * `print-lock-set-frozen`  (--print-lock) a SET constant's kernel hash perturbed -> `--print-lock` REFUSES to
                                        re-record (RED) without an explicit `--new-set-rev REV`
  Any miss prints `PAIRED CONTROL FAILED` and the run is RED. The kernel drills additionally require the
  UNMUTATED source, compiled standalone, to match KERNEL_LOCK (else a kernel-drill RED would prove nothing).

PROVENANCE (`--statements-at REV`, phase-2 review B1): the SET declarations are the ones the file carried at the
SET revision -- the round-2 commit f806a1a2 until LOCK REVISION 1 (2026-10-31, A4-E glue code 10, owner-approved:
plan/v0.2.10_plan.md §9 OQ-E1), whose SET revision was 38bf25ea, and since LOCK REVISION 2 (2026-11-04, C4 round 2: layer
0d, no Lean statement changed; the owner's H5 sign-off for the gate-line move is in the C4 r2 brief) 0b19844c (`SET_REV`;
the gate lines in lean_gate.sh / release.sh / gate_registry.py must carry the SAME revision -- moving it is an H5 edit). The flag extracts every theorem statement and every definition from
`git show REV:verification/ExcPropagation.lean` (no checkout) with the SAME extractor and compares them with HEAD:
a CHANGED or MISSING declaration of REV is RED; ADDED declarations (the §6b proof infrastructure) are allowed.
Paired in-run controls on every `--statements-at` run: a planted edit to a SET theorem / a SET definition / a
dropped SET theorem in a SCRATCH COPY of HEAD must be RED; a bogus REV must FAIL LOUDLY (non-zero), never GREEN; and
the argument parser must REJECT an unknown flag (and an EMPTY `--statements-at ""`) with exit 2 (a typo cannot report
GREEN). `--repo PATH` (phase-2 review r2 B1): the `git show` runs in PATH's repository (`git -C PATH`), default the
script's own checkout. The provenance needs HISTORY: the public mirror is a squashed snapshot where f806a1a2 is not an
object, so the check runs against the DEV checkout -- lean_gate.sh (every run, cwd the dev root) and release.sh Phase 6
(the scrubbed mirror's file against the dev history) both pass `--statements-at f806a1a2 --repo "$ROOT"`. The
`no-history` drill (`--drill no-history`) re-creates the mis-wiring: a fresh `git init` tree holding a copy of the
file must FAIL LOUDLY (exit 2) without `--repo` and be GREEN with `--repo <dev root>`.
`--print-lock` is FROZEN on the SET subset of KERNEL_LOCK (the `ExcPropagation.<name>` constants of the theorems and
definitions SET at SET_REV): a changed or missing SET constant makes `--print-lock` RED unless `--new-set-rev REV`
names the new owner-approved SET revision (REV must be readable and HEAD must match it).

Modes: `--quick` = 0a + 0b + 0c (import mode) + the two cheap drills (every lean_gate.sh run, ~20 s);
       default = + the two kernel drills + their unmutated control (release.sh Phase 6, ~1-2 min).
       `--statements-at REV` = + the provenance check against REV with its paired controls (release.sh Phase 6).
       `--repo PATH` = the repository the provenance `git show` reads (default: this checkout).
       `--provenance-only` = ONLY the provenance layer. DRILL-ONLY (#590): it is REFUSED (exit 2) unless the
       `no-history` drill set SPEC_LOCK_EXC_DRILL=no-history on its own subprocess, so a gate line that gains it
       cannot skip the lock layers and still exit 0; gate_registry.py R2 TAIL also pins every gate line's exact tail.
       `--print-lock` re-records the three tables (ONLY after an owner approval of the statement change); the SET
       subset of KERNEL_LOCK is frozen unless `--new-set-rev REV` is given.
       `--drill NAME|all` runs a drill explicitly (exit 1 expected).
       Unknown arguments, and an empty REV/PATH, are REJECTED (exit 2).

Usage: python verification/spec_lock_exc.py [--quick] [--statements-at REV] [--repo PATH] [--print-lock [--new-set-rev REV]]
                                            [--drill NAME|all] [--provenance-only]
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys

if hasattr(sys.stdout, "reconfigure"):  # the drill transcripts print Lean statements (UTF-8) on a cp1252 console
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import spec_lean_drift_utf8 as U  # noqa: E402  -- the shared lock engine (extractor, grammar, kernel rule)

LEAN_FILE = os.path.join(HERE, "ExcPropagation.lean")
MODULE_NS = "ExcPropagation"

# sha256[:16] of each theorem statement (`theorem` .. first `:=`, whitespace-normalised).
# RECORDED 2026-10-09 against the round-2 statement set (f806a1a2: the 27 SET statements) + the §6b proof
# infrastructure lemmas added in phase 2; RE-RECORDED 2026-10-31 for LOCK REVISION 1 (owner approval,
# plan/v0.2.10_plan.md §9 "A4-E decisions" OQ-E1 "Extend the model": A4-E glue code 10 = AttributeError inside the model;
# the new SET revision is 38bf25ea, `--print-lock --new-set-rev 38bf25ea`; CHECKED by `--statements-at 38bf25ea`);
# RE-RECORDED 2026-11-04 for LOCK REVISION 2 (C4 round 2): the three Lean tables are byte-identical to revision 1, MD_LOCK
# (layer 0d) is new; `--print-lock --new-set-rev 0b19844c --repo <dev root>` (an earlier SET commit 80bf91d6 was superseded the same day).
# RE-RECORDED 2026-11-05 for LOCK REVISION 3 (C4 round 3, Codex C4 r2 SHOULD-FIX): the theorem, definition and kernel tables are
# byte-identical; only MD_LOCK's sections 1 and 11.3 (and the added section 13) changed; `--print-lock --new-set-rev beaca965`.
# RE-RECORDED 2026-11-05 for LOCK REVISION 4 (C4 round 4, Fable C4 r3 BLOCKER): the three Lean tables are byte-identical;
# MD_LOCK's sections 1, 2, 11.3 and 13.2 changed and section 14 was added; `--print-lock --new-set-rev 38babdb2 --repo .`.
# RE-RECORDED 2026-12-01 for LOCK REVISION 5 (#565 round 2; the brief requires the proof updated with the code that reaches it,
# REVIEW B4): the generated-raise region + W.gen / W.genCaught + Rep in the simulation; `--print-lock --new-set-rev bf8b0c07 --repo .`.
# RE-RECORDED 2026-12-27 for LOCK REVISION 6 (owner approval): the three Lean tables are byte-identical; MD_LOCK's sections 4 and 9.5
# changed (two evidence lines named a path on the release machine, which the public snapshot rewrites, so the published
# document could not equal the lock); `--print-lock --new-set-rev 1a3f7455 --repo .`.
# Mirrored in EXC_PROPAGATION_STATEMENTS.md §9 / §10 / §15. Re-record ONLY after an owner approval: --print-lock.
LOCK: dict[str, str] = {
    "beq_comm_cls": "11f44acc914897b4",
    "ancOf_nil_user": "023981997e2636a1",
    "ancOf_cons_user": "9f9c6459839c3fb5",
    "ancOf_builtin": "bf7f5337d5937a89",
    "builtinAnc_length": "281a6439d02ec18f",
    "ancOf_length": "4c664bb2e424a062",
    "builtinAnc_countP": "7e2b67037b2babd6",
    "ancOf_countP": "9311c3ded51316ce",
    "tblBase_cons": "d36c1564e7baa70f",
    "tblOK_cons": "6716cc13aa2e7865",
    "tblBase_user_mem": "2186b682f7c7e0ee",
    "parent_eq_head": "776a2be1e2de4a3c",
    "builtinAnc_cons": "df0d9c2874744ab7",
    "builtinParent_notUser": "68886fa8395fece7",
    "ancOf_parent": "3cd1401f8242ff3a",
    "inDom_parent": "0f39b215309cc026",
    "clsOK_inDom": "5b0abb4a3f481acc",
    "clsOK_mono": "a47c9d0b24f6b374",
    "isSubF_spec": "a466bb5df5066111",
    "userChain_builtin": "7a6fdb1fc27f28f5",
    "builtinAnc_not_contains": "ac78ca99208ca31d",
    "userChain_spec": "617f937f437b5506",
    "posIn_inj": "3d9acb75986c1546",
    "clsOK_user_mem": "da9e4a1a09991e29",
    "shippedCode_user": "54ec39d0e26bf810",
    "shippedCode_builtin_lt": "576ea0583de0a99b",
    "shippedCode_injective_aux": "a62f790fd592d9f6",
    "enumFrom_find": "fe6d328383f927ee",
    "hostBuiltinNames_lt": "e4b4401df142d78f",
    "builtinNames_find_none": "e2b536072eb3be98",
    "hostTable_eq": "8cd3f38ea70f29d4",
    "genRows_range": "88df073ebcfe3c8c",
    "genRows_unique": "b42aed3241e63c17",
    "genRows_find_none": "ff83c4b9d2ec03c1",
    "genRows_find": "8880242df3204030",
    "shippedCode_out_gen": "79265d03bf5b0150",
    "siteCode_row": "6261080897a21129",
    "clsOK_siteCls": "716ce183db098554",
    "genRow_notUser": "20dca71ca0cc2e3d",
    "hostBuiltin_lookup": "bbba80507bd49097",
    "hostDecode_faithful": "15ec53d5bd8bb4ad",
    "hostDecode_gen": "420b5d7f9a593bd0",
    "clsOK_user_cons": "046dcbc3eb01b34d",
    "isSub_spec": "2a11de944489a7dd",
    "exception_mem_ancOf": "1ab6353c3c11ca9d",
    "isSub_exception": "715553a8db0ffd24",
    "caughtBy_chain_spec": "a403f326a1bf0ce1",
    "genCaughtBy_mem": "234d585ef17d9d3a",
    "genAny_false": "5dc4b756fcebcfc4",
    "caughtBy_chain_not_gen": "e079417c27c13406",
    "tgtMatches_shipped": "909969db0726d7c7",
    "tgtMatches_gen": "51224ce672e96b87",
    "toT_setLoc": "8e6994a07e8e4624",
    "toT_setErr": "56742cb3ad74ece3",
    "shippedOn_shipped": "c4f170e49f13b43b",
    "shippedW_shipped": "af60e1e6aeb4123b",
    "shippedCode_ne_zero": "0e17df54cfebd540",
    "Rep_ne_zero": "18f2ce787d58fef0",
    "tgtMatches_rep": "48ecdf84ca4b97fa",
    "funsOK_getD": "2da543918c8400c8",
    "sim": "804ac4a5d4aefee2",
    "stOK_entry": "6c83b7af047c7f7d",
    "admitted_parts": "18a9cc265da7a2d2",
    "map_fst_tag": "e275110a2ee1c9d7",
    "map_fst_toT": "d8b4e3b3546bdd4f",
    "hostTgt_out_eq": "3376f01a4b49a8d0",
    "joint_preserved_aux": "ced76be0438cab8c",
    "noEffect_aux": "dac3f957b3fe2d95",
    "err_zero_aux": "c12b7df24f575647",
    "excOutcome_preserved": "eecc6ef038c62d20",
    "excEffects_preserved": "f4fa6aefbc8ac24b",
    "exc_noEffectAfterRaise": "df5fa82305d56985",
    "shippedMatch_iff_isinstance": "ad1a4f32ec3effde",
    "shippedCode_injective": "3f89d837c01c376e",
    "decode_shippedCode": "8d600821c428f858",
    "shippedSites_generated": "0326eba6a58894c6",
    "shippedMatch_generated": "a145cac743ae8b61",
    "decode_generated": "1b01bf8fc391087c",
    "shipped_err_zero_of_norm": "8b17a9d6737aced1",
    "exc_joint_preserved": "0a66d74f6ccce86f",
    "host_faces_iff_eq": "a8d5ab73b0aa81f2",
    "postCallOff_stub_fails": "a5176554dbce2618",
    "postCallOff_hang_stub_fails": "578397b96219d637",
    "postCallOff_effect_stub_fails": "ca8e2627a25e2bc8",
    "fallthroughInTry_stub_fails": "df9b7ed8cb55f0c3",
    "fallthroughInTry_effect_stub_fails": "49f9e4e2c5298aeb",
    "legacyLowering_stub_fails": "a183f3b5aeedb4bf",
    "nestedTryReturn_stub_fails": "c933a61a1fea5e55",
    "tupleCatchAll_stub_fails": "dea091d2e0f537e9",
    "sharedCode_stub_fails": "6feee819829be23a",
    "exactCodeOnly_stub_fails": "538e4611e836f182",
    "swappedSubclass_stub_fails": "f3618ad403a0f577",
    "handlerNoClear_stub_fails": "395a5f4788bd07df",
    "targetBeforeRhs_stub_fails": "be33ab74de993794",
    "raiseBeforeWriteBack_stub_fails": "f9835d9c1fe2b184",
    "glueTableSwap_stub_fails": "b0d3c459009768f6",
    "serverToday_stub_fails": "68e9d5126b7fe271",
    "glueNoStrRow_stub_fails": "fe4c1c9e9949af2c",
    "raiseBeforeWriteBack_outcome_blind": "8c04e132da85d852",
    "postCallOff_w515_outcome_blind": "1dbf3cd92b6326a4",
    "glueStrRowAlways_decodeFaithful": "5d66e116979fafa8",
    "glueStrRowAlways_outcome_blind": "6ce9c827d946572e",
    "genUncaught_stub_fails": "a4c7541b0adfb3a4",
    "preGenHost_stub_fails": "7fa1a92e37f12df3",
    "mainSites_stub_fails": "8f484e3790a229c0",
}
DEF_LOCK: dict[str, str] = {
    "natReflBEq": "89b152c4d7b61244",
    "Cls": "cb90f883fc040b1a",
    "ClassTable": "e0de7fa1d418b866",
    "tblBase": "ec18bb7145389b26",
    "builtinParent": "e4cbbd94f04ea390",
    "parent": "dd63d257a0e580a9",
    "isSubF": "618dbb1b0c0e9284",
    "isSub": "2655773a7a80ca95",
    "refMatches": "1d507e2ba052e312",
    "admittedBuiltins": "d9b49f8a1b554d5b",
    "strKernelBuiltins": "526a968cb3809e6b",
    "builtinCode": "f0ad7e718d92f435",
    "regOrder": "4b843ccd86a24ebb",
    "posIn": "a76e75ebb3ac9b15",
    "userCode": "5fb174058dc4e7f6",
    "shippedCode": "73e132a6a47fbb22",
    "glueFixedNames": "2d328fe221166bfa",
    "glueStrRow": "9628b8008d6e9856",
    "glueBuiltinNames": "ecb78f07e7d20b0c",
    "serverBuiltinNames": "ada0f793593861b8",
    "enumFrom": "ea677067a01051ab",
    "customNames": "468809d58ff304a2",
    "genRaiseRows": "7cf561cf4c25563f",
    "genIntDivmodZero": "69e6127b872f0bcb",
    "genIntTrueDivZero": "66295386e5d235b4",
    "genFloatDivZero": "eb3912175644e577",
    "genListIndex": "70144cede089a90c",
    "genListAssignIndex": "5256a9bf03328d2f",
    "genFloatNanToInt": "a6e25b0587f03f1f",
    "genFloatInfToInt": "20b31e4462e79509",
    "genNegativeShift": "1034d55701502735",
    "genZeroNegPow": "2a5207954aad3d57",
    "genMathDomain": "992312a04f7c3916",
    "genMathRange": "3e32c3117109cf7e",
    "genFloatPowOverflow": "8476b260e037a055",
    "genComplexPowOverflow": "adcbe9145cbc7479",
    "genRangeStepZero": "249e27da98b5121e",
    "genRangeFloatArg": "05be81250a0795e2",
    "genNpNegIntPow": "49a1bee274cd4f1b",
    "genStrIndex": "aef79d5b393bca19",
    "genSubstringNotFound": "04606ee55b2361bd",
    "genEmptySeparator": "7bb276e61a756e7e",
    "genSliceStepZero": "368ea34a5f81ef87",
    "genFillChar": "b2318465488a7abe",
    "genLenNone": "c94643630ffebe0c",
    "genMathValueDomain": "5c76337b0ceb0d64",
    "genNpIntRange": "401351ad727eda31",
    "genNpFloatStoreRange": "ccfb2e7eb95eb342",
    "genArrayIndex": "4206a70d4be0bcdf",
    "genOrdLength": "ac628c704b2fad0b",
    "genEngineIntParse": "f3c98bc137dba78f",
    "genEngineMissingType": "a564021df5f812d8",
    "genEngineMissingAttr": "b43f8026fcf89bfd",
    "Site": "35f9d681e0387927",
    "siteCls": "c03e358b73d6b471",
    "siteCode": "1a3645acffdd2d52",
    "genCaughtBy": "c8c281ac61a91eaf",
    "lookupName": "38da6cb15984efee",
    "HostArm": "25e1ed57fbddb687",
    "hostBuiltinNames": "4471d36433241852",
    "hostTable": "6f4bc5007694df25",
    "hostDecode": "41945db70d013e5f",
    "serverTodayDecode": "d46951c3822cbbba",
    "glueSwappedNames": "3488b7147bf6fad4",
    "glueSwappedDecode": "a54d66b9ef58fc0f",
    "glueNoStrRowDecode": "290925ca098e0e88",
    "glueStrRowAlwaysDecode": "9cce9d43a5976b60",
    "sharedCode": "318aa75b0871ac9e",
    "userChainReachesF": "4e546924320cc7f0",
    "CaughtMode": "4ce91481318312fc",
    "ancestorsF": "901e6f3955231aa8",
    "caughtBy": "641dab7ef4b22c0b",
    "BOp": "2a9a0b722ecb8b2a",
    "Ex": "96ee75f6e3a351a9",
    "St": "c1bb56aabd5d4c93",
    "Prog": "b382f0571176b903",
    "Prog.entry": "29f38f70c261180c",
    "pyIdx": "b96ee5caa109a3cd",
    "setLoc": "e39472832eeff21b",
    "setL": "c8c5159c8463afae",
    "Store": "ead963b0239594ae",
    "binVal": "dec496286d88a62e",
    "REnv": "ce047bc34fa141c9",
    "RE": "7356ad41e021328d",
    "RA": "6ee9d073b265ba04",
    "RS": "0bbd846555ed435a",
    "refE": "5b45ed8ba713d893",
    "refArgs": "b97e86d2e8e85c4a",
    "refS": "ba91a3686ac7dee5",
    "refBody": "390cf46e3a895a48",
    "refHandlers": "9e14d729f03fa994",
    "StoreOrder": "d6338dd6e2d3becc",
    "Settle": "a75c7ae9dd572693",
    "W": "f9da82922ec36718",
    "shippedW": "561654b4d168d743",
    "shippedOn": "771bf113a6a282b3",
    "tgtMatches": "7fd6b9c3b99a4f7c",
    "TEnv": "8f2dcf41abbfbef1",
    "TE": "3d2b056c081f3d30",
    "TA": "c66dfb3153010c8f",
    "TS": "9bdd3406d4a7fb90",
    "raiseE": "57ecd7a18634c582",
    "raiseS": "7f8e7b59a32bec25",
    "tgtE": "9103876e3411dc26",
    "tgtArgs": "71a7846c29c4e828",
    "tgtS": "7076995fd9a0a093",
    "tgtBody": "f7c9b77f4fe3c81f",
    "tgtDispatch": "b6f1f395a2bc9d8b",
    "Out": "1aaa922f78fe0fd4",
    "Host": "62bbbca248c2f218",
    "hostRef": "0352adc135277fac",
    "runTgt": "de8bdf6f7dbd23c8",
    "hostTgt": "d74cdf23e7f1d2a9",
    "clsOK": "d5301b379da2c10c",
    "tblOK": "e5c58269f9b557ce",
    "stOK": "0f603172d5946e1f",
    "stsOK": "338bb375908c76d1",
    "hsOK": "71ce7c781e6285cd",
    "funsOK": "d45e8caaa31416ea",
    "admitted": "2b4927bc5b8eda96",
    "OutcomePreserves": "940fa3b419ed6f57",
    "EffectsPreserves": "f771af9b0af98aaf",
    "NoEffectAfterRaise": "4784c2b171e5aca6",
    "MatchFaithful": "40c86c06dde8e89c",
    "DecodeFaithful": "30584f93e10469c2",
    "SiteCodes": "0671177d5e1ffc79",
    "GenMatchFaithful": "4449edd0cd8e8a0f",
    "GenDecodeFaithful": "d8de1af245663e4a",
    "builtinAnc": "88319e2b2e810606",
    "ancOf": "d110ace934a740ef",
    "inDom": "080ba09e706c2a76",
    "isUserB": "f36f19cc3be269a5",
    "toT": "81c3e9734586aa72",
    "Shipped": "5a9fb9f6898e83c9",
    "Rep": "3fb36fda96aaf78d",
    "RelE": "e25e3acdc95c894c",
    "RelA": "5f90799215b398c2",
    "RelS": "9f0a7f441da4d748",
    "postCallOffW": "ca63de63b0c8639b",
    "fallthroughW": "0eab700c8a4c1bf9",
    "legacyW": "41d02d1df797ec9f",
    "nestedReturnW": "fd9af5c5b291eae2",
    "tupleCatchAllW": "c5897a3b2b3e7d8b",
    "sharedCodeW": "27cf7c7f03df6f77",
    "exactOnlyW": "370ecaa90cc5881b",
    "swappedW": "643d99f3b859b922",
    "handlerNoClearW": "8a3c5e45137ec750",
    "targetFirstW": "5326740c69831cd5",
    "raiseBeforeWBW": "177cb2f0931019a6",
    "glueSwappedW": "cef50c40c10fd519",
    "serverTodayW": "c2bafb632f5f9e51",
    "glueNoStrRowW": "4ce6bf3218e71ab7",
    "glueStrRowAlwaysW": "0d48f6f34bde451d",
    "genUncaughtW": "3537e4b7f83db118",
    "preGenHostDecode": "2e2b3ec768c40a64",
    "preGenHostW": "e01df67a2dbcc110",
    "mainSitesW": "abc6d5aaf4d5b047",
    "H0": "e2ae0095a4e5f03b",
    "pickBody": "76067b3447bf2635",
    "mk": "8b471d76829e7503",
    "mkS": "8ebd95dcda4d76b8",
    "w515": "f08fc7bb27d5730a",
    "w515p": "9e9d77410d484ddf",
    "wHang": "bfc45abfcc19d9c4",
    "wTryCall": "f075e960f800e2d5",
    "w445": "4be372bbaec75706",
    "wTryStore": "eabb174bcfabffbd",
    "wNested": "6b1ad391c2069b0f",
    "wTuple": "b5d37be5fc189696",
    "wExc": "b85d0ac695a530fa",
    "wSub": "bbb6e1734a45de0f",
    "wSubRevR": "4fbe1930a8139fd6",
    "wSubRev": "5d72ae5ca4ec7e05",
    "wHClear": "4896d79634ad2956",
    "wOrd": "9741a12b7cd2394d",
    "wReraise": "b29650994cb261ed",
    "wEsc": "891190c42d0d0423",
    "wEsc2": "3b9a02e59ca5b2ab",
    "wRaise": "d3c2a223fd21b029",
    "wAttrEsc": "d64e5b0ac44a5ad2",
    "wAttrCaught": "fcae86d2abdea765",
    "wAttrExc": "f225adb9f075d0b8",
    "wAttrMiss": "3e3a8c7680c60b4d",
    "wGenEsc": "f9ba4061e35890ff",
    "wGenCaught": "e44e0bb40d41979f",
    "wGenStore": "0e26f6e72bc46ab1",
    "wGenDiv": "8667e103559d4d4f",
    "wGenMiss": "57b8a6b29faec715",
    "wGenUser": "74e25b3b8e98be47",
    "F": "2f5c16c1d2f772df",
    "customNamesRev": "12e86ecdbd649287",
    "glueRevDecode": "63ad3c7f0ba5c9c0",
    "glueRevW": "64f8e4cb5cff1afa",
}
KERNEL_LOCK: dict[str, str] = {
    "ExcPropagation.BOp": "a681fc0789ea3c6e",
    "ExcPropagation.BOp._sizeOf_1": "c3b92108a7e58f74",
    "ExcPropagation.BOp._sizeOf_inst": "3154bd042b87d67a",
    "ExcPropagation.BOp.add": "6ee49ef4b597841b",
    "ExcPropagation.BOp.add.elim": "1a0e53512f451231",
    "ExcPropagation.BOp.add.sizeOf_spec": "beba4ecdd2e2dedd",
    "ExcPropagation.BOp.casesOn": "6f900fc03d56360f",
    "ExcPropagation.BOp.ctorElim": "4d3a8199f4604ff8",
    "ExcPropagation.BOp.ctorElimType": "60ec1f6f43ba93c7",
    "ExcPropagation.BOp.ctorIdx": "3545df3e972f8ee9",
    "ExcPropagation.BOp.div": "6ee49ef4b597841b",
    "ExcPropagation.BOp.div.elim": "91b5d2503689fb8e",
    "ExcPropagation.BOp.div.sizeOf_spec": "b01be12978488d45",
    "ExcPropagation.BOp.lt": "6ee49ef4b597841b",
    "ExcPropagation.BOp.lt.elim": "ddd8985ac6e3cda1",
    "ExcPropagation.BOp.lt.sizeOf_spec": "a51cd613f07e43e2",
    "ExcPropagation.BOp.ne": "6ee49ef4b597841b",
    "ExcPropagation.BOp.ne.elim": "0a813f11cf4360b6",
    "ExcPropagation.BOp.ne.sizeOf_spec": "405695e0cf0aec11",
    "ExcPropagation.BOp.noConfusion": "b9150eca9a4ae7a3",
    "ExcPropagation.BOp.noConfusionType": "6cd7bdaf027ac6ea",
    "ExcPropagation.BOp.ofNat": "f9e6863033b9ea44",
    "ExcPropagation.BOp.ofNat_ctorIdx": "7d6ebe9e507264b3",
    "ExcPropagation.BOp.rec": "88671188310feaa6",
    "ExcPropagation.BOp.recOn": "6f900fc03d56360f",
    "ExcPropagation.BOp.sub": "6ee49ef4b597841b",
    "ExcPropagation.BOp.sub.elim": "2d87bcb8865dd185",
    "ExcPropagation.BOp.sub.sizeOf_spec": "074c9e306e4a1216",
    "ExcPropagation.BOp.toCtorIdx": "4a97c11c0851cd8d",
    "ExcPropagation.CaughtMode": "a681fc0789ea3c6e",
    "ExcPropagation.CaughtMode._sizeOf_1": "a16bba6d2f14bd51",
    "ExcPropagation.CaughtMode._sizeOf_inst": "c60252572abbc44f",
    "ExcPropagation.CaughtMode.casesOn": "6462ffa3d7efd85f",
    "ExcPropagation.CaughtMode.chain": "14a1b45a3c1645b4",
    "ExcPropagation.CaughtMode.chain.elim": "dc9d8008a588a546",
    "ExcPropagation.CaughtMode.chain.sizeOf_spec": "897f642629f66614",
    "ExcPropagation.CaughtMode.ctorElim": "4b4e1351b6440e42",
    "ExcPropagation.CaughtMode.ctorElimType": "99b736dfce405042",
    "ExcPropagation.CaughtMode.ctorIdx": "386233c8bf088152",
    "ExcPropagation.CaughtMode.exactOnly": "14a1b45a3c1645b4",
    "ExcPropagation.CaughtMode.exactOnly.elim": "3b06cc4f3269ad4d",
    "ExcPropagation.CaughtMode.exactOnly.sizeOf_spec": "6cd96a33b2fa4cd3",
    "ExcPropagation.CaughtMode.noConfusion": "5341647c2977137e",
    "ExcPropagation.CaughtMode.noConfusionType": "e00d179a042ded11",
    "ExcPropagation.CaughtMode.ofNat": "1e0e33d45d742107",
    "ExcPropagation.CaughtMode.ofNat_ctorIdx": "7c048f983000f5e3",
    "ExcPropagation.CaughtMode.rec": "bcbfb03a9cd5deb3",
    "ExcPropagation.CaughtMode.recOn": "6462ffa3d7efd85f",
    "ExcPropagation.CaughtMode.swapped": "14a1b45a3c1645b4",
    "ExcPropagation.CaughtMode.swapped.elim": "b209288ab51ac8df",
    "ExcPropagation.CaughtMode.swapped.sizeOf_spec": "f29fd1570ccb61ff",
    "ExcPropagation.CaughtMode.toCtorIdx": "bb45bd98450b32eb",
    "ExcPropagation.ClassTable": "0575660f649e6446",
    "ExcPropagation.Cls": "a681fc0789ea3c6e",
    "ExcPropagation.Cls._sizeOf_1": "64baad72b8e508ae",
    "ExcPropagation.Cls._sizeOf_inst": "d1d22a5bd1e5f61a",
    "ExcPropagation.Cls.arithmeticError": "898e73284da8b6e5",
    "ExcPropagation.Cls.arithmeticError.elim": "549339fd9f88da23",
    "ExcPropagation.Cls.arithmeticError.sizeOf_spec": "6fff0f07279050ba",
    "ExcPropagation.Cls.assertionError": "898e73284da8b6e5",
    "ExcPropagation.Cls.assertionError.elim": "4c432632050a8e5d",
    "ExcPropagation.Cls.assertionError.sizeOf_spec": "d36d56ad8fb270ec",
    "ExcPropagation.Cls.attributeError": "898e73284da8b6e5",
    "ExcPropagation.Cls.attributeError.elim": "96c7d33a7e915d3e",
    "ExcPropagation.Cls.attributeError.sizeOf_spec": "9a0bc159126ede1e",
    "ExcPropagation.Cls.casesOn": "a649c1d4a77ce4f1",
    "ExcPropagation.Cls.ctorElim": "5a5987b023be8352",
    "ExcPropagation.Cls.ctorElimType": "d3d164c2887d3656",
    "ExcPropagation.Cls.ctorIdx": "e4780e9d46d821cb",
    "ExcPropagation.Cls.exception": "898e73284da8b6e5",
    "ExcPropagation.Cls.exception.elim": "78180b0a7c9a7b12",
    "ExcPropagation.Cls.exception.sizeOf_spec": "055611096f89191b",
    "ExcPropagation.Cls.indexError": "898e73284da8b6e5",
    "ExcPropagation.Cls.indexError.elim": "505055eef1c6fa11",
    "ExcPropagation.Cls.indexError.sizeOf_spec": "5bfb7f914472c933",
    "ExcPropagation.Cls.keyError": "898e73284da8b6e5",
    "ExcPropagation.Cls.keyError.elim": "ba0bf6ca000626d3",
    "ExcPropagation.Cls.keyError.sizeOf_spec": "aa74114b2eccb539",
    "ExcPropagation.Cls.lookupError": "898e73284da8b6e5",
    "ExcPropagation.Cls.lookupError.elim": "a6b48e9b58030118",
    "ExcPropagation.Cls.lookupError.sizeOf_spec": "56673e1777a5dc4e",
    "ExcPropagation.Cls.match_on_same_ctor._@.ExcPropagation.16657662._hygCtx._hyg.25": "2c2bf6367246960b",
    "ExcPropagation.Cls.match_on_same_ctor.het._@.ExcPropagation.16657662._hygCtx._hyg.25": "ce74ff06dae712c7",
    "ExcPropagation.Cls.noConfusion": "dcb71e18064734cd",
    "ExcPropagation.Cls.noConfusionType": "1b254446a791f387",
    "ExcPropagation.Cls.overflowError": "898e73284da8b6e5",
    "ExcPropagation.Cls.overflowError.elim": "c3ba4bb9a0abff3c",
    "ExcPropagation.Cls.overflowError.sizeOf_spec": "ad0d77f6359299cb",
    "ExcPropagation.Cls.rec": "ce3f2b56c197ec18",
    "ExcPropagation.Cls.recOn": "c08de0c21f69d7e7",
    "ExcPropagation.Cls.runtimeError": "898e73284da8b6e5",
    "ExcPropagation.Cls.runtimeError.elim": "7f48975d8ec8b9dc",
    "ExcPropagation.Cls.runtimeError.sizeOf_spec": "18216a8f01b8bb5b",
    "ExcPropagation.Cls.typeError": "898e73284da8b6e5",
    "ExcPropagation.Cls.typeError.elim": "bcbe5af273879ed7",
    "ExcPropagation.Cls.typeError.sizeOf_spec": "19fed89d06c41bfc",
    "ExcPropagation.Cls.user": "2e589eb300a75531",
    "ExcPropagation.Cls.user.elim": "94feddaeeafc8007",
    "ExcPropagation.Cls.user.inj": "82cb51e8dd5ea440",
    "ExcPropagation.Cls.user.injEq": "9b1f8e954e3a8a5d",
    "ExcPropagation.Cls.user.noConfusion": "b85f7e0143ceea6d",
    "ExcPropagation.Cls.user.sizeOf_spec": "60ee85a291004e18",
    "ExcPropagation.Cls.valueError": "898e73284da8b6e5",
    "ExcPropagation.Cls.valueError.elim": "d38c900b24079dc7",
    "ExcPropagation.Cls.valueError.sizeOf_spec": "f8eec6b526786c1b",
    "ExcPropagation.Cls.zeroDivisionError": "898e73284da8b6e5",
    "ExcPropagation.Cls.zeroDivisionError.elim": "69ac4c518a8271e7",
    "ExcPropagation.Cls.zeroDivisionError.sizeOf_spec": "82f1ea457dc00c45",
    "ExcPropagation.DecodeFaithful": "ebab587b85500801",
    "ExcPropagation.EffectsPreserves": "8e52bfeada401545",
    "ExcPropagation.Ex": "a681fc0789ea3c6e",
    "ExcPropagation.Ex._sizeOf_1": "ee11d539332e4b08",
    "ExcPropagation.Ex._sizeOf_inst": "f816141d1328d4ce",
    "ExcPropagation.Ex.below": "d548d2ede60d4698",
    "ExcPropagation.Ex.below_1": "08285b497af2266e",
    "ExcPropagation.Ex.bin": "d2f1299f2427f4bc",
    "ExcPropagation.Ex.bin.elim": "e00e5a45e6be5bd8",
    "ExcPropagation.Ex.bin.inj": "17d5dd30666a6a0c",
    "ExcPropagation.Ex.bin.injEq": "cf548a777a796822",
    "ExcPropagation.Ex.bin.noConfusion": "f96b678d9f31ab45",
    "ExcPropagation.Ex.bin.sizeOf_spec": "a63d43ddf62137fe",
    "ExcPropagation.Ex.brecOn": "5e524dddcb3af89d",
    "ExcPropagation.Ex.brecOn.eq": "6f2dbf95abf3b238",
    "ExcPropagation.Ex.brecOn.go": "16067746f2b7724c",
    "ExcPropagation.Ex.brecOn_1": "6b478ced061fd2ed",
    "ExcPropagation.Ex.brecOn_1.eq": "4d9312fc95f8940b",
    "ExcPropagation.Ex.brecOn_1.go": "75f981aa89e6113b",
    "ExcPropagation.Ex.call": "f9c31bcc935e6d06",
    "ExcPropagation.Ex.call.elim": "4181554897ccd8aa",
    "ExcPropagation.Ex.call.inj": "5d1cfda37a5d9597",
    "ExcPropagation.Ex.call.injEq": "3c0d7d143d6adbbc",
    "ExcPropagation.Ex.call.noConfusion": "83eb6befb2a5a5fd",
    "ExcPropagation.Ex.call.sizeOf_spec": "157ec63ad1b89fc4",
    "ExcPropagation.Ex.casesOn": "82eb555a5f188275",
    "ExcPropagation.Ex.ctorElim": "c429ebee67c4c62c",
    "ExcPropagation.Ex.ctorElimType": "526c623dfe0a95ca",
    "ExcPropagation.Ex.ctorIdx": "b1ff3fbe33bf702c",
    "ExcPropagation.Ex.get": "5f614cc299603323",
    "ExcPropagation.Ex.get.elim": "742dae15400d5f7d",
    "ExcPropagation.Ex.get.inj": "ae6ba9963083ce3c",
    "ExcPropagation.Ex.get.injEq": "36a5d9e8ffeffbbf",
    "ExcPropagation.Ex.get.noConfusion": "593db938ddda0e08",
    "ExcPropagation.Ex.get.sizeOf_spec": "ce51c9afbc3fe5fa",
    "ExcPropagation.Ex.lit": "f637ccb354661bd0",
    "ExcPropagation.Ex.lit.elim": "cd2cf2b13b7c8c3c",
    "ExcPropagation.Ex.lit.inj": "6306e8c858051590",
    "ExcPropagation.Ex.lit.injEq": "737cc11c502eb178",
    "ExcPropagation.Ex.lit.noConfusion": "234b60997df72a11",
    "ExcPropagation.Ex.lit.sizeOf_spec": "43d83aff32e38277",
    "ExcPropagation.Ex.noConfusion": "abf64a38fe11c82f",
    "ExcPropagation.Ex.noConfusionType": "4fdd73c8b313e642",
    "ExcPropagation.Ex.rec": "79d45d62f94200d6",
    "ExcPropagation.Ex.recOn": "a9a158a6d67f5b34",
    "ExcPropagation.Ex.rec_1": "801cc56d0409ffac",
    "ExcPropagation.Ex.var": "48ddc5d1e64c5a22",
    "ExcPropagation.Ex.var.elim": "23dc0e1aee78b931",
    "ExcPropagation.Ex.var.inj": "343e3d7c2f2b8944",
    "ExcPropagation.Ex.var.injEq": "9d4a2673ef677ecf",
    "ExcPropagation.Ex.var.noConfusion": "493bff55f723c2c9",
    "ExcPropagation.Ex.var.sizeOf_spec": "efefdc166891f685",
    "ExcPropagation.F": "8e940e1e468b0778",
    "ExcPropagation.GenDecodeFaithful": "880e59f0d2c96e4f",
    "ExcPropagation.GenMatchFaithful": "caa9cacdbe78cd89",
    "ExcPropagation.H0": "df96bdf5793794bb",
    "ExcPropagation.Host": "a681fc0789ea3c6e",
    "ExcPropagation.Host._sizeOf_1": "c32ea505332e1607",
    "ExcPropagation.Host._sizeOf_inst": "9906b1070b2e45aa",
    "ExcPropagation.Host.casesOn": "a99b6e426cb6ebf6",
    "ExcPropagation.Host.ctorIdx": "a81aab594547b362",
    "ExcPropagation.Host.heap": "fd7c7b94bb894c14",
    "ExcPropagation.Host.mk": "a06e6653a58c0998",
    "ExcPropagation.Host.mk._flat_ctor": "64984281f4c78357",
    "ExcPropagation.Host.mk.inj": "47570c33930f97ab",
    "ExcPropagation.Host.mk.injEq": "ae9b8c2ee111b6b9",
    "ExcPropagation.Host.mk.noConfusion": "5458a3ca2f11f23f",
    "ExcPropagation.Host.mk.sizeOf_spec": "05841fd52c5946d5",
    "ExcPropagation.Host.noConfusion": "50d39598ceb4cbc3",
    "ExcPropagation.Host.noConfusionType": "e802d6ec8222ae0d",
    "ExcPropagation.Host.out": "4a42d8acf4956ab9",
    "ExcPropagation.Host.rec": "b74b2d65f9e8a17d",
    "ExcPropagation.Host.recOn": "0eb0be90e4800c1b",
    "ExcPropagation.Host.tr": "dce3771f3ec4a65e",
    "ExcPropagation.HostArm": "a681fc0789ea3c6e",
    "ExcPropagation.HostArm._sizeOf_1": "eb2c12968646bbfb",
    "ExcPropagation.HostArm._sizeOf_inst": "43b153bd0513800b",
    "ExcPropagation.HostArm.casesOn": "8a3aa473845414e0",
    "ExcPropagation.HostArm.ctorElim": "2d413e0ec923f409",
    "ExcPropagation.HostArm.ctorElimType": "ac2c06ff31728cb4",
    "ExcPropagation.HostArm.ctorIdx": "34318a13f3cb590e",
    "ExcPropagation.HostArm.glue": "47abbee4f11e52b6",
    "ExcPropagation.HostArm.glue.elim": "7f712d468072b08e",
    "ExcPropagation.HostArm.glue.sizeOf_spec": "2d2a732248d282ff",
    "ExcPropagation.HostArm.noConfusion": "4ab205b8b8bdf7aa",
    "ExcPropagation.HostArm.noConfusionType": "1ef33205b69a6631",
    "ExcPropagation.HostArm.ofNat": "36494e7bcaa5e5c0",
    "ExcPropagation.HostArm.ofNat_ctorIdx": "ec4b18106f8f5fec",
    "ExcPropagation.HostArm.rec": "5961be7892242423",
    "ExcPropagation.HostArm.recOn": "8a3aa473845414e0",
    "ExcPropagation.HostArm.server": "47abbee4f11e52b6",
    "ExcPropagation.HostArm.server.elim": "5d97c879f67ff640",
    "ExcPropagation.HostArm.server.sizeOf_spec": "d0be08188e794014",
    "ExcPropagation.HostArm.toCtorIdx": "d3aead5826a748cd",
    "ExcPropagation.MatchFaithful": "8c634b9fe0c5dabe",
    "ExcPropagation.NoEffectAfterRaise": "e69e2906bfefa22e",
    "ExcPropagation.Out": "a681fc0789ea3c6e",
    "ExcPropagation.Out._sizeOf_1": "221fc22b5b5ff34d",
    "ExcPropagation.Out._sizeOf_inst": "c03f4a48a8cdbde3",
    "ExcPropagation.Out.casesOn": "2ce4dcc2288e0e48",
    "ExcPropagation.Out.ctorElim": "02a4951b8b518d52",
    "ExcPropagation.Out.ctorElimType": "a648609e29bf754a",
    "ExcPropagation.Out.ctorIdx": "b859515a6caebcdb",
    "ExcPropagation.Out.exc": "82fa458f5ea4cb7d",
    "ExcPropagation.Out.exc.elim": "ed1e043618696072",
    "ExcPropagation.Out.exc.inj": "22eb0ddda22c6e7a",
    "ExcPropagation.Out.exc.injEq": "8e85958503b2e0d9",
    "ExcPropagation.Out.exc.noConfusion": "28cd0cbe969c484c",
    "ExcPropagation.Out.exc.sizeOf_spec": "542eb6af92db2f67",
    "ExcPropagation.Out.noConfusion": "979d8745f0b7df9d",
    "ExcPropagation.Out.noConfusionType": "70a251b282af06d8",
    "ExcPropagation.Out.ok": "a64a257dda45407a",
    "ExcPropagation.Out.ok.elim": "d974314060c556d8",
    "ExcPropagation.Out.ok.inj": "073973105ec90987",
    "ExcPropagation.Out.ok.injEq": "94340e455e59cba6",
    "ExcPropagation.Out.ok.noConfusion": "4a5cb633a109973a",
    "ExcPropagation.Out.ok.sizeOf_spec": "28635d3a9169e533",
    "ExcPropagation.Out.rec": "cb03c4aaccc442f2",
    "ExcPropagation.Out.recOn": "d318bf1571c130b6",
    "ExcPropagation.Out.timeout": "517d54f6ad138a05",
    "ExcPropagation.Out.timeout.elim": "fdbb5c94cfe8ea53",
    "ExcPropagation.Out.timeout.sizeOf_spec": "92589b354c7d2de4",
    "ExcPropagation.OutcomePreserves": "b3a2e1e86822a8b8",
    "ExcPropagation.Prog": "a681fc0789ea3c6e",
    "ExcPropagation.Prog._sizeOf_1": "139a6aec86f48faa",
    "ExcPropagation.Prog._sizeOf_inst": "7a749e43139b4e13",
    "ExcPropagation.Prog.casesOn": "e400521dbf5de5a9",
    "ExcPropagation.Prog.ctorIdx": "1a837cee1a48a347",
    "ExcPropagation.Prog.entry": "cbd2e7f0613e0fb7",
    "ExcPropagation.Prog.funs": "add12ccb56b30f52",
    "ExcPropagation.Prog.mk": "87b8e08aee407443",
    "ExcPropagation.Prog.mk._flat_ctor": "25b7a1eb73416df4",
    "ExcPropagation.Prog.mk.inj": "ed73beccf23d80cc",
    "ExcPropagation.Prog.mk.injEq": "dbfbd74c73583857",
    "ExcPropagation.Prog.mk.noConfusion": "f0127ad4fea8723d",
    "ExcPropagation.Prog.mk.sizeOf_spec": "01ea0d9ac4612961",
    "ExcPropagation.Prog.noConfusion": "176137129dfcafba",
    "ExcPropagation.Prog.noConfusionType": "ee0bce6ffe08c0c4",
    "ExcPropagation.Prog.rec": "fc9d434aa6107b0f",
    "ExcPropagation.Prog.recOn": "4cbf05edf3c0076b",
    "ExcPropagation.Prog.strMod": "56b9b43c4e2c4a2c",
    "ExcPropagation.Prog.tbl": "400a2dd2ce6dc62f",
    "ExcPropagation.RA": "a681fc0789ea3c6e",
    "ExcPropagation.RA._sizeOf_1": "628277682f864ccd",
    "ExcPropagation.RA._sizeOf_inst": "845232da5592fd4d",
    "ExcPropagation.RA.casesOn": "fde55f1a8effb8b3",
    "ExcPropagation.RA.ctorElim": "004d622a45cd01e5",
    "ExcPropagation.RA.ctorElimType": "a23859371c3968e5",
    "ExcPropagation.RA.ctorIdx": "85000683e2ef28ab",
    "ExcPropagation.RA.exc": "b0160fdf9030c87d",
    "ExcPropagation.RA.exc.elim": "772b2992f41a741c",
    "ExcPropagation.RA.exc.inj": "f2649cec35eaa977",
    "ExcPropagation.RA.exc.injEq": "12bd778a1315bcff",
    "ExcPropagation.RA.exc.noConfusion": "8854efb3eea13cf6",
    "ExcPropagation.RA.exc.sizeOf_spec": "546495d14c1b635d",
    "ExcPropagation.RA.noConfusion": "a60b0e2dd26cb017",
    "ExcPropagation.RA.noConfusionType": "216b0ca1919de894",
    "ExcPropagation.RA.ok": "cad21b67a010717f",
    "ExcPropagation.RA.ok.elim": "1b841c45c0ca3917",
    "ExcPropagation.RA.ok.inj": "82571b645f3a969f",
    "ExcPropagation.RA.ok.injEq": "2ba83988e38a5728",
    "ExcPropagation.RA.ok.noConfusion": "4751401bc4b59606",
    "ExcPropagation.RA.ok.sizeOf_spec": "ac6b31c52bb42c36",
    "ExcPropagation.RA.oof": "f36d468b95caafd0",
    "ExcPropagation.RA.oof.elim": "9f5a12628277b18d",
    "ExcPropagation.RA.oof.sizeOf_spec": "ecafc41ab75b8bb4",
    "ExcPropagation.RA.rec": "020668f0a378f231",
    "ExcPropagation.RA.recOn": "e6f6b79f4e5f969a",
    "ExcPropagation.RE": "a681fc0789ea3c6e",
    "ExcPropagation.RE._sizeOf_1": "a955c07916acbf97",
    "ExcPropagation.RE._sizeOf_inst": "517487ccbfd1e347",
    "ExcPropagation.RE.casesOn": "3f043e20c5dbcb48",
    "ExcPropagation.RE.ctorElim": "fb069cfd537c3ca6",
    "ExcPropagation.RE.ctorElimType": "cd7fa5d849476045",
    "ExcPropagation.RE.ctorIdx": "cb77cfce1e6bf60a",
    "ExcPropagation.RE.exc": "6b8c7f9aa5fc7e12",
    "ExcPropagation.RE.exc.elim": "7d96580b1fbd6933",
    "ExcPropagation.RE.exc.inj": "dc3204a478100c56",
    "ExcPropagation.RE.exc.injEq": "e798e0c2fe6210ac",
    "ExcPropagation.RE.exc.noConfusion": "4cec4f25396cf4db",
    "ExcPropagation.RE.exc.sizeOf_spec": "0dfdf43209567b9f",
    "ExcPropagation.RE.noConfusion": "2c2f9a61099933b2",
    "ExcPropagation.RE.noConfusionType": "28d0430debf42728",
    "ExcPropagation.RE.oof": "01e3160e0f87a4d0",
    "ExcPropagation.RE.oof.elim": "676c3a0ea8bd2697",
    "ExcPropagation.RE.oof.sizeOf_spec": "9bf228c0d5b557a2",
    "ExcPropagation.RE.rec": "d64c02f05aa1edb9",
    "ExcPropagation.RE.recOn": "5d544536d98e71ea",
    "ExcPropagation.RE.val": "4ed5bfe7df435ed6",
    "ExcPropagation.RE.val.elim": "b7ebf07090b4e461",
    "ExcPropagation.RE.val.inj": "0ac55cf64252782b",
    "ExcPropagation.RE.val.injEq": "c3c4ef7e02a3b62f",
    "ExcPropagation.RE.val.noConfusion": "82776bf2c8756789",
    "ExcPropagation.RE.val.sizeOf_spec": "f5923f8a7a6d23cb",
    "ExcPropagation.REnv": "a681fc0789ea3c6e",
    "ExcPropagation.REnv._sizeOf_1": "2df96eb18cffab57",
    "ExcPropagation.REnv._sizeOf_inst": "a52fe9575f4a6e2f",
    "ExcPropagation.REnv.casesOn": "6caf0eec835c0ec1",
    "ExcPropagation.REnv.ctorIdx": "15c584cfdc80f721",
    "ExcPropagation.REnv.heap": "ed36a58a0d9726ac",
    "ExcPropagation.REnv.loc": "b0343db36fe33b90",
    "ExcPropagation.REnv.mk": "1ad9a4930ae375f6",
    "ExcPropagation.REnv.mk._flat_ctor": "f3f2e3d4fd89be47",
    "ExcPropagation.REnv.mk.inj": "f88474a82fc1b417",
    "ExcPropagation.REnv.mk.injEq": "6c9e0f742db671a8",
    "ExcPropagation.REnv.mk.noConfusion": "5e9963031de29fca",
    "ExcPropagation.REnv.mk.sizeOf_spec": "645bebb33fd96579",
    "ExcPropagation.REnv.noConfusion": "37b624361f11f557",
    "ExcPropagation.REnv.noConfusionType": "0f9c95c08ef4cb26",
    "ExcPropagation.REnv.rec": "42413bf29d288e61",
    "ExcPropagation.REnv.recOn": "846d2c688a207424",
    "ExcPropagation.REnv.tr": "8dcffac1eed5cfa1",
    "ExcPropagation.RS": "a681fc0789ea3c6e",
    "ExcPropagation.RS._sizeOf_1": "75c97a3cfc57d1ba",
    "ExcPropagation.RS._sizeOf_inst": "b7f0041eef15b987",
    "ExcPropagation.RS.casesOn": "e79f3a8995c3bf6f",
    "ExcPropagation.RS.ctorElim": "a62b14f8f770902e",
    "ExcPropagation.RS.ctorElimType": "632599901c00c6d0",
    "ExcPropagation.RS.ctorIdx": "47aa0b7bfac5aad9",
    "ExcPropagation.RS.exc": "5ee171d4311a6c48",
    "ExcPropagation.RS.exc.elim": "f1d61e88eb0c7a3c",
    "ExcPropagation.RS.exc.inj": "b75ec45cef513747",
    "ExcPropagation.RS.exc.injEq": "a65ba3845cd327e1",
    "ExcPropagation.RS.exc.noConfusion": "bd94508bed089cc1",
    "ExcPropagation.RS.exc.sizeOf_spec": "dc18aba78c79146b",
    "ExcPropagation.RS.noConfusion": "33b6748f36e4ce6b",
    "ExcPropagation.RS.noConfusionType": "aecce20dd4d11c7f",
    "ExcPropagation.RS.norm": "40f6d8321ebbb5b0",
    "ExcPropagation.RS.norm.elim": "ef13957de32d590e",
    "ExcPropagation.RS.norm.sizeOf_spec": "32a810b7000532d4",
    "ExcPropagation.RS.oof": "40f6d8321ebbb5b0",
    "ExcPropagation.RS.oof.elim": "389581b70065f6e0",
    "ExcPropagation.RS.oof.sizeOf_spec": "ba010e9e6d1893a8",
    "ExcPropagation.RS.rec": "8a69c9b006abd7fd",
    "ExcPropagation.RS.recOn": "a4f8a27952872332",
    "ExcPropagation.RS.ret": "c9493e1a30d9e9e5",
    "ExcPropagation.RS.ret.elim": "6d02146ad9ea578c",
    "ExcPropagation.RS.ret.inj": "13924509047def31",
    "ExcPropagation.RS.ret.injEq": "479ef8b842c49f83",
    "ExcPropagation.RS.ret.noConfusion": "5c5784911c604594",
    "ExcPropagation.RS.ret.sizeOf_spec": "0aac2b1a80cf9e2b",
    "ExcPropagation.RelA": "c41f12def37c54fc",
    "ExcPropagation.RelE": "ba6a3ddc846603e2",
    "ExcPropagation.RelS": "77733f9095cbed78",
    "ExcPropagation.Rep": "c2d1ac1d90815adc",
    "ExcPropagation.Rep_ne_zero": "a9eb99b2e8ca5918",
    "ExcPropagation.Settle": "a681fc0789ea3c6e",
    "ExcPropagation.Settle._sizeOf_1": "2e6ebc596cb07950",
    "ExcPropagation.Settle._sizeOf_inst": "30dee849f7fe87d3",
    "ExcPropagation.Settle.casesOn": "acc2d8632d9ab7a1",
    "ExcPropagation.Settle.ctorElim": "ec0a2f840277377b",
    "ExcPropagation.Settle.ctorElimType": "4e21bb5f88ce3cef",
    "ExcPropagation.Settle.ctorIdx": "592fa6c0ae77af38",
    "ExcPropagation.Settle.noConfusion": "b3d017a8f161136e",
    "ExcPropagation.Settle.noConfusionType": "df909b3ec2ebba8f",
    "ExcPropagation.Settle.ofNat": "c4cea73957b3e8fa",
    "ExcPropagation.Settle.ofNat_ctorIdx": "1937aa0b876e8c1c",
    "ExcPropagation.Settle.raiseBeforeWriteBack": "bb1c887b74287fe7",
    "ExcPropagation.Settle.raiseBeforeWriteBack.elim": "b351b12c10685720",
    "ExcPropagation.Settle.raiseBeforeWriteBack.sizeOf_spec": "93b6ccb2bdc97874",
    "ExcPropagation.Settle.rec": "47584a8a73a48f49",
    "ExcPropagation.Settle.recOn": "acc2d8632d9ab7a1",
    "ExcPropagation.Settle.toCtorIdx": "fc5173f4e839fea8",
    "ExcPropagation.Settle.writeBackThenRaise": "bb1c887b74287fe7",
    "ExcPropagation.Settle.writeBackThenRaise.elim": "28562efc3b8fbb99",
    "ExcPropagation.Settle.writeBackThenRaise.sizeOf_spec": "67c2de5b015b0439",
    "ExcPropagation.Shipped": "3e100b6054e4f36a",
    "ExcPropagation.Site": "a681fc0789ea3c6e",
    "ExcPropagation.Site._sizeOf_1": "a3e95229f8e36020",
    "ExcPropagation.Site._sizeOf_inst": "3241305421adfbc3",
    "ExcPropagation.Site.casesOn": "34cb6cd551108adf",
    "ExcPropagation.Site.ctorElim": "480c5f3caed0f7a9",
    "ExcPropagation.Site.ctorElimType": "d14f83dd0e177779",
    "ExcPropagation.Site.ctorIdx": "bfa64d7735f4b83f",
    "ExcPropagation.Site.div": "99694569c583c739",
    "ExcPropagation.Site.div.elim": "4736369de7f1e339",
    "ExcPropagation.Site.div.sizeOf_spec": "7acdac1ff893e484",
    "ExcPropagation.Site.listLoad": "99694569c583c739",
    "ExcPropagation.Site.listLoad.elim": "b6a4f9d6339971fd",
    "ExcPropagation.Site.listLoad.sizeOf_spec": "bfa419e5f7d3fe00",
    "ExcPropagation.Site.listStore": "99694569c583c739",
    "ExcPropagation.Site.listStore.elim": "5ac1ac2f286bf50f",
    "ExcPropagation.Site.listStore.sizeOf_spec": "b33ab3baef61637a",
    "ExcPropagation.Site.noConfusion": "44350f55f204b5ac",
    "ExcPropagation.Site.noConfusionType": "f4f0e825e12d1520",
    "ExcPropagation.Site.ofNat": "0f704af7226c52a5",
    "ExcPropagation.Site.ofNat_ctorIdx": "b2c41e50e84015b8",
    "ExcPropagation.Site.rec": "7204d5e058d102e8",
    "ExcPropagation.Site.recOn": "34cb6cd551108adf",
    "ExcPropagation.Site.toCtorIdx": "d937f3a2ed487796",
    "ExcPropagation.SiteCodes": "fec3377f0b447406",
    "ExcPropagation.St": "a681fc0789ea3c6e",
    "ExcPropagation.St._sizeOf_1": "4afe5bc124128064",
    "ExcPropagation.St._sizeOf_inst": "75836d5e9baa5e80",
    "ExcPropagation.St.assign": "b89371b265cc5f51",
    "ExcPropagation.St.assign.elim": "08d0e9821c5d6116",
    "ExcPropagation.St.assign.inj": "29ca63046668247d",
    "ExcPropagation.St.assign.injEq": "ffa58c1b0be844dc",
    "ExcPropagation.St.assign.noConfusion": "a29b3286af52cf22",
    "ExcPropagation.St.assign.sizeOf_spec": "f0dd649d476f8c67",
    "ExcPropagation.St.below": "cfa761b5c952e23a",
    "ExcPropagation.St.below_1": "9a41c5af3c8849e7",
    "ExcPropagation.St.below_2": "c3ce4565f6d45e95",
    "ExcPropagation.St.below_3": "1a42aeabe38aada0",
    "ExcPropagation.St.brecOn": "bdf7bef9fea8bb86",
    "ExcPropagation.St.brecOn.eq": "c5b05c12341433a8",
    "ExcPropagation.St.brecOn.go": "155e780b928ab39c",
    "ExcPropagation.St.brecOn_1": "e1bcaf224e47f4b6",
    "ExcPropagation.St.brecOn_1.eq": "e381574b8dcc3a58",
    "ExcPropagation.St.brecOn_1.go": "49362a8244f1e6b3",
    "ExcPropagation.St.brecOn_2": "4854982077240c9c",
    "ExcPropagation.St.brecOn_2.eq": "5c2ebd896f47e137",
    "ExcPropagation.St.brecOn_2.go": "4da3550609d0a6a6",
    "ExcPropagation.St.brecOn_3": "e1d34e95640415a4",
    "ExcPropagation.St.brecOn_3.eq": "b4f399550c89987e",
    "ExcPropagation.St.brecOn_3.go": "dba17c91b81e068a",
    "ExcPropagation.St.casesOn": "61460c190712f35e",
    "ExcPropagation.St.ctorElim": "ccc832560593b875",
    "ExcPropagation.St.ctorElimType": "67586c1c4ab7130b",
    "ExcPropagation.St.ctorIdx": "fc9847ccf78c3e5b",
    "ExcPropagation.St.ite": "9bc287c96eec4f84",
    "ExcPropagation.St.ite.elim": "7bccc8f18837f019",
    "ExcPropagation.St.ite.inj": "89a99fbe332ef86b",
    "ExcPropagation.St.ite.injEq": "c1069c1474b1da80",
    "ExcPropagation.St.ite.noConfusion": "d06d155d04da5f9e",
    "ExcPropagation.St.ite.sizeOf_spec": "1b8af03735f75f01",
    "ExcPropagation.St.noConfusion": "0482ee62e4540085",
    "ExcPropagation.St.noConfusionType": "311959a57b690909",
    "ExcPropagation.St.raise": "184494d3d349155c",
    "ExcPropagation.St.raise.elim": "f7eaa19e0b057c67",
    "ExcPropagation.St.raise.inj": "ef142b19d72824fa",
    "ExcPropagation.St.raise.injEq": "5898a97bd056f5fc",
    "ExcPropagation.St.raise.noConfusion": "e585d9df92ac4630",
    "ExcPropagation.St.raise.sizeOf_spec": "908b9e7c5f2d8fda",
    "ExcPropagation.St.rec": "59a8f4e2e38f879f",
    "ExcPropagation.St.recOn": "96a16bf97b774d69",
    "ExcPropagation.St.rec_1": "de460ca1ad604437",
    "ExcPropagation.St.rec_2": "fb50c1143a5bcd03",
    "ExcPropagation.St.rec_3": "bc9e53217f2a2102",
    "ExcPropagation.St.ret": "66b06dfd5d600950",
    "ExcPropagation.St.ret.elim": "3a0e264ef9d02251",
    "ExcPropagation.St.ret.inj": "27df20f07e9d6729",
    "ExcPropagation.St.ret.injEq": "6185797fd82c6d37",
    "ExcPropagation.St.ret.noConfusion": "95d8f1da6b090750",
    "ExcPropagation.St.ret.sizeOf_spec": "448d57cfb3e1eeb6",
    "ExcPropagation.St.seq": "9fdfd33397f0b810",
    "ExcPropagation.St.seq.elim": "077cbc707b5e1d97",
    "ExcPropagation.St.seq.inj": "449dcf9fb65ef838",
    "ExcPropagation.St.seq.injEq": "6ca1f69f8c90bb2c",
    "ExcPropagation.St.seq.noConfusion": "d4be21633267288b",
    "ExcPropagation.St.seq.sizeOf_spec": "7b66437b1acea1c9",
    "ExcPropagation.St.skip": "57911b983c9adb4f",
    "ExcPropagation.St.skip.elim": "ab7f20290ce2a0e1",
    "ExcPropagation.St.skip.sizeOf_spec": "f059758163309ee9",
    "ExcPropagation.St.store": "151bd2ea0e8900fd",
    "ExcPropagation.St.store.elim": "a8e949b885e3b3a9",
    "ExcPropagation.St.store.inj": "0147cb23606988b7",
    "ExcPropagation.St.store.injEq": "088dd0a9776a8f9c",
    "ExcPropagation.St.store.noConfusion": "1a5ed86a9221374a",
    "ExcPropagation.St.store.sizeOf_spec": "31fe788e48d4b79b",
    "ExcPropagation.St.tryE": "b34d9847697e81e1",
    "ExcPropagation.St.tryE.elim": "494f600ddb89b004",
    "ExcPropagation.St.tryE.inj": "fe16212b81cb3889",
    "ExcPropagation.St.tryE.injEq": "05398df1a27ebcf1",
    "ExcPropagation.St.tryE.noConfusion": "622b879b64a09b8c",
    "ExcPropagation.St.tryE.sizeOf_spec": "4b533abc1e00cefe",
    "ExcPropagation.St.while": "ed848a905d60d65a",
    "ExcPropagation.St.while.elim": "d0ebf3b03cc894b8",
    "ExcPropagation.St.while.inj": "6a55a1c3cb6d0784",
    "ExcPropagation.St.while.injEq": "2c5daaa2b5abeeb2",
    "ExcPropagation.St.while.noConfusion": "9d0e75e2651c963d",
    "ExcPropagation.St.while.sizeOf_spec": "4f488baa087434c6",
    "ExcPropagation.Store": "a681fc0789ea3c6e",
    "ExcPropagation.Store._sizeOf_1": "c7dbceec30185be7",
    "ExcPropagation.Store._sizeOf_inst": "49bf5f04e9c3a56c",
    "ExcPropagation.Store.casesOn": "2a8a938b55347183",
    "ExcPropagation.Store.ctorIdx": "6078e9dcf87c831b",
    "ExcPropagation.Store.j": "225034837ae1a157",
    "ExcPropagation.Store.l": "7482d63a3ee6a6e8",
    "ExcPropagation.Store.mk": "a8f695a6b9408fe1",
    "ExcPropagation.Store.mk._flat_ctor": "3aad51b4ebefdc67",
    "ExcPropagation.Store.mk.inj": "f42e1143b7aa3f3a",
    "ExcPropagation.Store.mk.injEq": "1d129be0823f34f1",
    "ExcPropagation.Store.mk.noConfusion": "fd9105465660c740",
    "ExcPropagation.Store.mk.sizeOf_spec": "e00d9d5fa22c4caf",
    "ExcPropagation.Store.noConfusion": "6b48afbfc7864936",
    "ExcPropagation.Store.noConfusionType": "40f110ef172d856a",
    "ExcPropagation.Store.rec": "7285632a984583ef",
    "ExcPropagation.Store.recOn": "f68c2130fcb1a81c",
    "ExcPropagation.Store.v": "f1dc1f8adb858cbe",
    "ExcPropagation.StoreOrder": "a681fc0789ea3c6e",
    "ExcPropagation.StoreOrder._sizeOf_1": "4ef2def7ffb9079c",
    "ExcPropagation.StoreOrder._sizeOf_inst": "0715e66c6e7ed127",
    "ExcPropagation.StoreOrder.casesOn": "54b6130108be260b",
    "ExcPropagation.StoreOrder.ctorElim": "07f6a7b938d65d06",
    "ExcPropagation.StoreOrder.ctorElimType": "0a624f9462c5c0ef",
    "ExcPropagation.StoreOrder.ctorIdx": "50f762f27d0aa250",
    "ExcPropagation.StoreOrder.noConfusion": "ec1746be0e4561f5",
    "ExcPropagation.StoreOrder.noConfusionType": "d9de3b2af947972c",
    "ExcPropagation.StoreOrder.ofNat": "25781000f320ffb4",
    "ExcPropagation.StoreOrder.ofNat_ctorIdx": "9f3213bdbb61128e",
    "ExcPropagation.StoreOrder.rec": "d63eba99742cd475",
    "ExcPropagation.StoreOrder.recOn": "54b6130108be260b",
    "ExcPropagation.StoreOrder.rhsFirst": "7e00047c673f80f8",
    "ExcPropagation.StoreOrder.rhsFirst.elim": "54afaf337112e979",
    "ExcPropagation.StoreOrder.rhsFirst.sizeOf_spec": "2c5327b60bb60630",
    "ExcPropagation.StoreOrder.targetFirst": "7e00047c673f80f8",
    "ExcPropagation.StoreOrder.targetFirst.elim": "ffcede211f78731e",
    "ExcPropagation.StoreOrder.targetFirst.sizeOf_spec": "790dd1e2a884d0e2",
    "ExcPropagation.StoreOrder.toCtorIdx": "cef29e118331b9c7",
    "ExcPropagation.TA": "a681fc0789ea3c6e",
    "ExcPropagation.TA._sizeOf_1": "a2339c237faf83d1",
    "ExcPropagation.TA._sizeOf_inst": "eb7aff5b1f6294b0",
    "ExcPropagation.TA.brk": "230d552e690f6eb6",
    "ExcPropagation.TA.brk.elim": "f3c4b0ff0c55e86f",
    "ExcPropagation.TA.brk.sizeOf_spec": "bb9996f51d5769e1",
    "ExcPropagation.TA.casesOn": "2fe0d35349142d10",
    "ExcPropagation.TA.ctorElim": "0e785b4f366cda14",
    "ExcPropagation.TA.ctorElimType": "985e338b92c02f10",
    "ExcPropagation.TA.ctorIdx": "3ea1aede2c2f2bd8",
    "ExcPropagation.TA.noConfusion": "21eefec0dbca219a",
    "ExcPropagation.TA.noConfusionType": "44be76f0ee25aa9d",
    "ExcPropagation.TA.ok": "b336eff74a3c9210",
    "ExcPropagation.TA.ok.elim": "99391dccf1dd4481",
    "ExcPropagation.TA.ok.inj": "a0eece2a36fb9a4d",
    "ExcPropagation.TA.ok.injEq": "fa4077a15f92f271",
    "ExcPropagation.TA.ok.noConfusion": "6c5a09de919cfb8f",
    "ExcPropagation.TA.ok.sizeOf_spec": "b8d728d0e0d44bd6",
    "ExcPropagation.TA.oof": "230d552e690f6eb6",
    "ExcPropagation.TA.oof.elim": "32191114897eab9e",
    "ExcPropagation.TA.oof.sizeOf_spec": "3b2a0b8ae55e0121",
    "ExcPropagation.TA.rec": "fdc6e345b94ba10d",
    "ExcPropagation.TA.recOn": "d7e671d4233975b8",
    "ExcPropagation.TE": "a681fc0789ea3c6e",
    "ExcPropagation.TE._sizeOf_1": "e2e066473215c6e3",
    "ExcPropagation.TE._sizeOf_inst": "7405bda2f55f3b98",
    "ExcPropagation.TE.brk": "c129132916b36b01",
    "ExcPropagation.TE.brk.elim": "168d4bdbe2d6665d",
    "ExcPropagation.TE.brk.sizeOf_spec": "27a6eac11707c9d9",
    "ExcPropagation.TE.casesOn": "24a2dacaadc05f22",
    "ExcPropagation.TE.ctorElim": "be0729b0f71304d2",
    "ExcPropagation.TE.ctorElimType": "8298ce941f501bd9",
    "ExcPropagation.TE.ctorIdx": "cf9a198c4995f841",
    "ExcPropagation.TE.noConfusion": "f7002c4770ee4377",
    "ExcPropagation.TE.noConfusionType": "63726989ff23bd61",
    "ExcPropagation.TE.oof": "c129132916b36b01",
    "ExcPropagation.TE.oof.elim": "ae51c88869505f86",
    "ExcPropagation.TE.oof.sizeOf_spec": "dff23d89eea878ad",
    "ExcPropagation.TE.rec": "bb119b7e863e5f7c",
    "ExcPropagation.TE.recOn": "993a2ed40c538abb",
    "ExcPropagation.TE.val": "0acbeeb2eb79ea06",
    "ExcPropagation.TE.val.elim": "16bd52b771f18c36",
    "ExcPropagation.TE.val.inj": "5c2ae74c9d330e1e",
    "ExcPropagation.TE.val.injEq": "a4511225b63f06d1",
    "ExcPropagation.TE.val.noConfusion": "41469dea451ee5e3",
    "ExcPropagation.TE.val.sizeOf_spec": "f0bf0d0efd555022",
    "ExcPropagation.TEnv": "a681fc0789ea3c6e",
    "ExcPropagation.TEnv._sizeOf_1": "6913fa29ba4a81b1",
    "ExcPropagation.TEnv._sizeOf_inst": "08184ba35cd4806b",
    "ExcPropagation.TEnv.casesOn": "341840b8b3631bea",
    "ExcPropagation.TEnv.ctorIdx": "ccbe68b55f303c11",
    "ExcPropagation.TEnv.err": "2e85ea585531a129",
    "ExcPropagation.TEnv.heap": "09b2ec7826bcf42f",
    "ExcPropagation.TEnv.loc": "9e0dc8a96cd6ead0",
    "ExcPropagation.TEnv.mk": "346836e550b8d6bc",
    "ExcPropagation.TEnv.mk._flat_ctor": "fcc93be839c12198",
    "ExcPropagation.TEnv.mk.inj": "ba1ac4c6f4f0c82c",
    "ExcPropagation.TEnv.mk.injEq": "e583f0f837218b42",
    "ExcPropagation.TEnv.mk.noConfusion": "91dcafa2c2a764c5",
    "ExcPropagation.TEnv.mk.sizeOf_spec": "69af4ce5f17eda5d",
    "ExcPropagation.TEnv.noConfusion": "a9f8acfe53929f7c",
    "ExcPropagation.TEnv.noConfusionType": "2898b20a52e3e39e",
    "ExcPropagation.TEnv.rec": "11ab5cc8108751c2",
    "ExcPropagation.TEnv.recOn": "a6b4351f953a95d5",
    "ExcPropagation.TEnv.tr": "2c65903ccfe87ed0",
    "ExcPropagation.TS": "a681fc0789ea3c6e",
    "ExcPropagation.TS._sizeOf_1": "20c4442e733e7391",
    "ExcPropagation.TS._sizeOf_inst": "3282d53a768a650c",
    "ExcPropagation.TS.brk": "d55a823b0ea9cf7b",
    "ExcPropagation.TS.brk.elim": "c4879688546160e7",
    "ExcPropagation.TS.brk.sizeOf_spec": "d30ab747dffc24c5",
    "ExcPropagation.TS.casesOn": "fbe9a376f409d12f",
    "ExcPropagation.TS.ctorElim": "67475da5b7d1663e",
    "ExcPropagation.TS.ctorElimType": "d82ccc90f6db7751",
    "ExcPropagation.TS.ctorIdx": "86d8e05ae6bb8f82",
    "ExcPropagation.TS.noConfusion": "9fc27839b4e64b71",
    "ExcPropagation.TS.noConfusionType": "f408f276f1a46a36",
    "ExcPropagation.TS.norm": "d55a823b0ea9cf7b",
    "ExcPropagation.TS.norm.elim": "400b920849692716",
    "ExcPropagation.TS.norm.sizeOf_spec": "6883b8c7885f28b6",
    "ExcPropagation.TS.oof": "d55a823b0ea9cf7b",
    "ExcPropagation.TS.oof.elim": "e7459cca175664c4",
    "ExcPropagation.TS.oof.sizeOf_spec": "a1d5134f72d7bd48",
    "ExcPropagation.TS.rec": "70041583eef744c7",
    "ExcPropagation.TS.recOn": "dd2d16c1438a51f3",
    "ExcPropagation.TS.ret": "7832dcf686096c00",
    "ExcPropagation.TS.ret.elim": "8920a3ff3868d9a8",
    "ExcPropagation.TS.ret.inj": "211fd8c50a4668cc",
    "ExcPropagation.TS.ret.injEq": "10e7e9620a907dc7",
    "ExcPropagation.TS.ret.noConfusion": "f956f8bf3f2f5315",
    "ExcPropagation.TS.ret.sizeOf_spec": "868d94416399ac54",
    "ExcPropagation.TS.retS": "d55a823b0ea9cf7b",
    "ExcPropagation.TS.retS.elim": "1b64226516d4e485",
    "ExcPropagation.TS.retS.sizeOf_spec": "250b767264adb173",
    "ExcPropagation.W": "a681fc0789ea3c6e",
    "ExcPropagation.W._sizeOf_1": "1a766555fa51162b",
    "ExcPropagation.W._sizeOf_inst": "20a87262c12862d4",
    "ExcPropagation.W.casesOn": "a5156c054acf0d74",
    "ExcPropagation.W.caught": "bbcb31866f48a0cc",
    "ExcPropagation.W.code": "7429fc5d426d040b",
    "ExcPropagation.W.ctorIdx": "de12d38365129220",
    "ExcPropagation.W.decode": "78f59d3fbe6b204b",
    "ExcPropagation.W.gen": "b6b04a5b315d1b65",
    "ExcPropagation.W.genCaught": "3770887048836a83",
    "ExcPropagation.W.handlerClears": "74fa99c25f2641d8",
    "ExcPropagation.W.mk": "d8b02c0eb8e6f057",
    "ExcPropagation.W.mk._flat_ctor": "5119d436ec2ea8af",
    "ExcPropagation.W.mk.inj": "d79d4a1f84cde978",
    "ExcPropagation.W.mk.injEq": "48b9fe99ef26b110",
    "ExcPropagation.W.mk.noConfusion": "a710c2c784592f95",
    "ExcPropagation.W.mk.sizeOf_spec": "3aaf1ea3ece6beb7",
    "ExcPropagation.W.nestedPropagates": "bb4251eff0684f50",
    "ExcPropagation.W.noConfusion": "fdbe1ca517b56131",
    "ExcPropagation.W.noConfusionType": "9049a75ba0254b9b",
    "ExcPropagation.W.perStmtDispatch": "c5f0f9594dfb0bae",
    "ExcPropagation.W.postCallCheck": "46c42ae564645b45",
    "ExcPropagation.W.rec": "6f74d489d27cb0d1",
    "ExcPropagation.W.recOn": "38f72495cb55026d",
    "ExcPropagation.W.settle": "9211ee3fabf75605",
    "ExcPropagation.W.stopAtSite": "a7b4ca3618c9e5df",
    "ExcPropagation.W.storeOrder": "625780248a4960c8",
    "ExcPropagation.W.tupleCatchAll": "fd0c9b20abc4d668",
    "ExcPropagation._aux_ExcPropagation___macroRules_ExcPropagation_tacticRel_done_1": "016aadca7e6bf263",
    "ExcPropagation.admitted": "862b913b51eba608",
    "ExcPropagation.admittedBuiltins": "3b14c90447d84e8d",
    "ExcPropagation.admitted_parts": "b000ea15a5975b27",
    "ExcPropagation.ancOf": "ee322b5f9aa16c4f",
    "ExcPropagation.ancOf._f": "f29f03b1b59b12b9",
    "ExcPropagation.ancOf.match_1": "461d5a6ff10a8d0b",
    "ExcPropagation.ancOf_builtin": "e67ca4b86e71fd71",
    "ExcPropagation.ancOf_cons_user": "e41378c19067e0d8",
    "ExcPropagation.ancOf_countP": "c5f559837fd678dd",
    "ExcPropagation.ancOf_length": "9565e2f7e5989597",
    "ExcPropagation.ancOf_nil_user": "c144ad0223225619",
    "ExcPropagation.ancOf_parent": "7b10f904c8c3ba36",
    "ExcPropagation.ancestorsF": "f4f0d7e0140a0c0e",
    "ExcPropagation.ancestorsF._f": "cdd4f06596cec8ac",
    "ExcPropagation.ancestorsF.match_1": "4219e2aa16b5be74",
    "ExcPropagation.beq_comm_cls": "8087bd3b4a6e5695",
    "ExcPropagation.binVal": "7d545c7fe5ddd014",
    "ExcPropagation.binVal.match_1": "396fa509f8d1e166",
    "ExcPropagation.builtinAnc": "1df24e8bfea2b25e",
    "ExcPropagation.builtinAnc_cons": "11a8aee958cf6ec2",
    "ExcPropagation.builtinAnc_countP": "08e5ea5419a0f5f0",
    "ExcPropagation.builtinAnc_length": "2dffab445ba6d9d9",
    "ExcPropagation.builtinAnc_not_contains": "877792e0b61f6b18",
    "ExcPropagation.builtinCode": "6b5b491264574a76",
    "ExcPropagation.builtinCode._sparseCasesOn_1": "f566fe7e0c2cb8c1",
    "ExcPropagation.builtinCode.match_1": "fd9e5eb91cbec596",
    "ExcPropagation.builtinNames_find_none": "349cbe4f09f55912",
    "ExcPropagation.builtinParent": "9d0ffd8de46f2dae",
    "ExcPropagation.builtinParent._sparseCasesOn_1": "ab80d72de4fff542",
    "ExcPropagation.builtinParent.match_1": "b9277d6e63bc5f36",
    "ExcPropagation.builtinParent_notUser": "047497822c2a9afb",
    "ExcPropagation.caughtBy": "c4f12b073ed5c146",
    "ExcPropagation.caughtBy_chain_not_gen": "0fbf922ac745f4c1",
    "ExcPropagation.caughtBy_chain_spec": "b55346ec347039fe",
    "ExcPropagation.clsOK": "99863f2c548ebadc",
    "ExcPropagation.clsOK_inDom": "a77c8db7136663ca",
    "ExcPropagation.clsOK_mono": "7b75118d926951f0",
    "ExcPropagation.clsOK_siteCls": "8455b71bbe86c03d",
    "ExcPropagation.clsOK_user_cons": "c29a9833f6468b53",
    "ExcPropagation.clsOK_user_mem": "d65d4da30c1840bf",
    "ExcPropagation.customNames": "223f1c8c7d60a5bd",
    "ExcPropagation.customNamesRev": "adc0b977c8378b95",
    "ExcPropagation.decode_generated": "68be66259863790a",
    "ExcPropagation.decode_shippedCode": "cb5aa36a9330fa78",
    "ExcPropagation.enumFrom": "13c08effdca91cea",
    "ExcPropagation.enumFrom._f": "2a77ec75059c18b7",
    "ExcPropagation.enumFrom.match_1": "63dcb4c1a3804f94",
    "ExcPropagation.enumFrom_find": "261c45b017e439d7",
    "ExcPropagation.err_zero_aux": "bdd7b990ce633541",
    "ExcPropagation.err_zero_aux.match_1": "4cda9b9d114f5ff4",
    "ExcPropagation.exactCodeOnly_stub_fails": "f7fcf257a7c3fa9d",
    "ExcPropagation.exactOnlyW": "2043a342f07c5225",
    "ExcPropagation.excEffects_preserved": "1e23af5eae147678",
    "ExcPropagation.excOutcome_preserved": "3d04c1d323e0eccd",
    "ExcPropagation.exc_joint_preserved": "5c16de04f7f9e7c6",
    "ExcPropagation.exc_noEffectAfterRaise": "4c7dec94920a863d",
    "ExcPropagation.exception_mem_ancOf": "9c97201ba18c4e13",
    "ExcPropagation.fallthroughInTry_effect_stub_fails": "06a4334c86901f1d",
    "ExcPropagation.fallthroughInTry_stub_fails": "940d8d966edaeb65",
    "ExcPropagation.fallthroughW": "e09d725bb330aeca",
    "ExcPropagation.funsOK": "431e99a20df68e69",
    "ExcPropagation.funsOK._f": "01a0e3a390d29515",
    "ExcPropagation.funsOK_getD": "4c75b1f289270b34",
    "ExcPropagation.genAny_false": "cd19cc9218acea69",
    "ExcPropagation.genArrayIndex": "949e0ec099aeb2c2",
    "ExcPropagation.genCaughtBy": "07a0e3ddf67605d4",
    "ExcPropagation.genCaughtBy_mem": "cb98b9186757a2e0",
    "ExcPropagation.genComplexPowOverflow": "dc09ba186d19a98f",
    "ExcPropagation.genEmptySeparator": "2f7a4c13cb588738",
    "ExcPropagation.genEngineIntParse": "19bb6ef5dee20d03",
    "ExcPropagation.genEngineMissingAttr": "2e95ea6b13bdc317",
    "ExcPropagation.genEngineMissingType": "3585edf5e3eba0f4",
    "ExcPropagation.genFillChar": "286ffa1f3aa0aab3",
    "ExcPropagation.genFloatDivZero": "13f056158685500b",
    "ExcPropagation.genFloatInfToInt": "370f7a14ab7d9d95",
    "ExcPropagation.genFloatNanToInt": "84ea3b7b9151e2fd",
    "ExcPropagation.genFloatPowOverflow": "549bcbb2e790c541",
    "ExcPropagation.genIntDivmodZero": "6cc798ad4c1af175",
    "ExcPropagation.genIntTrueDivZero": "83ec438662e78af7",
    "ExcPropagation.genLenNone": "32b756e2750463cd",
    "ExcPropagation.genListAssignIndex": "4b5e83ee6d316332",
    "ExcPropagation.genListIndex": "1693498d0008730f",
    "ExcPropagation.genMathDomain": "ce32108f753cf914",
    "ExcPropagation.genMathRange": "ed8d4dcfeaabbfed",
    "ExcPropagation.genMathValueDomain": "5324e9383a039934",
    "ExcPropagation.genNegativeShift": "64f76f29b77e3ee8",
    "ExcPropagation.genNpFloatStoreRange": "d30fbfcf999d7c02",
    "ExcPropagation.genNpIntRange": "4f9725618f303a5a",
    "ExcPropagation.genNpNegIntPow": "937859f86b386204",
    "ExcPropagation.genOrdLength": "3e5da79d4764478e",
    "ExcPropagation.genRaiseRows": "6d90a7a49a20cb9c",
    "ExcPropagation.genRangeFloatArg": "f9dda3cf9f4fe886",
    "ExcPropagation.genRangeStepZero": "b1d7dc162fc28db5",
    "ExcPropagation.genRow_notUser": "683f5a90e78dc347",
    "ExcPropagation.genRows_find": "615e35caedefe93c",
    "ExcPropagation.genRows_find_none": "cdaa4e39ab0bb044",
    "ExcPropagation.genRows_range": "1bd179e333652195",
    "ExcPropagation.genRows_unique": "bdf77798b8f4d888",
    "ExcPropagation.genSliceStepZero": "162dc7b2ac596173",
    "ExcPropagation.genStrIndex": "4ca409ec71e63f0d",
    "ExcPropagation.genSubstringNotFound": "6a2677e12a07636d",
    "ExcPropagation.genUncaughtW": "2d4d2b406a668b4d",
    "ExcPropagation.genUncaught_stub_fails": "e44a1ac86da77964",
    "ExcPropagation.genZeroNegPow": "15809173251f6e44",
    "ExcPropagation.glueBuiltinNames": "5db035d962165522",
    "ExcPropagation.glueFixedNames": "08a3aeeba406ac8b",
    "ExcPropagation.glueNoStrRowDecode": "c53c68eac95b1fd9",
    "ExcPropagation.glueNoStrRowW": "f266a3524b39ef7e",
    "ExcPropagation.glueNoStrRow_stub_fails": "362062d2a87f1444",
    "ExcPropagation.glueRevDecode": "05ba556ecce64319",
    "ExcPropagation.glueRevW": "e43bfca960c396f7",
    "ExcPropagation.glueStrRow": "c9369ef9541ed21a",
    "ExcPropagation.glueStrRowAlwaysDecode": "9af9768f5c1b76db",
    "ExcPropagation.glueStrRowAlwaysW": "d6c3f163586da803",
    "ExcPropagation.glueStrRowAlways_decodeFaithful": "823b5641fbc36775",
    "ExcPropagation.glueStrRowAlways_outcome_blind": "598dadeae64396bf",
    "ExcPropagation.glueSwappedDecode": "1917edf3486dfe75",
    "ExcPropagation.glueSwappedNames": "6d92c14415613e5b",
    "ExcPropagation.glueSwappedW": "1e28d15e06a89b29",
    "ExcPropagation.glueTableSwap_stub_fails": "382f88f96cf6b2cc",
    "ExcPropagation.handlerNoClearW": "cc38eb35829808bb",
    "ExcPropagation.handlerNoClear_stub_fails": "67c5055a1711ba07",
    "ExcPropagation.hostBuiltinNames": "11e64211b78a7dbe",
    "ExcPropagation.hostBuiltinNames.match_1": "dabe597dd798b375",
    "ExcPropagation.hostBuiltinNames_lt": "72a3726bdc4a39a2",
    "ExcPropagation.hostBuiltin_lookup": "206dd1699f1c5187",
    "ExcPropagation.hostDecode": "9073a71ed1160e7e",
    "ExcPropagation.hostDecode_faithful": "cb5aa36a9330fa78",
    "ExcPropagation.hostDecode_gen": "68be66259863790a",
    "ExcPropagation.hostRef": "5523d95fa4bc3e7e",
    "ExcPropagation.hostTable": "01877836539df954",
    "ExcPropagation.hostTable_eq": "c53153a06ea1f02f",
    "ExcPropagation.hostTgt": "614211d148d754cc",
    "ExcPropagation.hostTgt.match_1": "10192e890dce8a73",
    "ExcPropagation.hostTgt_out_eq": "feea3054c5493c42",
    "ExcPropagation.host_faces_iff_eq": "d28d19f67e127fd5",
    "ExcPropagation.hsOK": "7d044dd4f5b7b4e4",
    "ExcPropagation.hsOK._f": "49912c01a3d30653",
    "ExcPropagation.hsOK.match_1": "7410dd59b9f5ce53",
    "ExcPropagation.inDom": "d1b6062c65870594",
    "ExcPropagation.inDom_parent": "e005d15e77ebb7d8",
    "ExcPropagation.instDecidableEqBOp": "9bbd9345cc4abcec",
    "ExcPropagation.instDecidableEqBOp._proof_1": "289989ed5d3d7e21",
    "ExcPropagation.instDecidableEqBOp._proof_2": "4d7ca24dc8c60c01",
    "ExcPropagation.instDecidableEqCaughtMode": "cfa5e66650291867",
    "ExcPropagation.instDecidableEqCaughtMode._proof_1": "ddccd70a02062924",
    "ExcPropagation.instDecidableEqCaughtMode._proof_2": "d5052f55dd521270",
    "ExcPropagation.instDecidableEqCls": "1f18b5fb4dd11275",
    "ExcPropagation.instDecidableEqCls.decEq": "1195ab935497bc60",
    "ExcPropagation.instDecidableEqCls.decEq._proof_1": "9609194d71b0b0b7",
    "ExcPropagation.instDecidableEqCls.decEq._proof_2": "8fb02226ee897a12",
    "ExcPropagation.instDecidableEqCls.decEq._proof_3": "df70ec76a01203e3",
    "ExcPropagation.instDecidableEqCls.decEq.match_1": "ebe74a1bac741d7a",
    "ExcPropagation.instDecidableEqHost": "664569f909e565ea",
    "ExcPropagation.instDecidableEqHost.decEq": "4a0b4889a72587aa",
    "ExcPropagation.instDecidableEqHost.decEq._proof_1": "1ca5e91032bdf054",
    "ExcPropagation.instDecidableEqHost.decEq._proof_2": "cf5f086bc9282875",
    "ExcPropagation.instDecidableEqHost.decEq._proof_3": "26cdadc7790fadae",
    "ExcPropagation.instDecidableEqHost.decEq._proof_4": "3108572199ed719f",
    "ExcPropagation.instDecidableEqHost.decEq.match_1": "c4e6642a7af3af6a",
    "ExcPropagation.instDecidableEqHostArm": "e6b4e3eec02f0b96",
    "ExcPropagation.instDecidableEqHostArm._proof_1": "743a59c3c1089a10",
    "ExcPropagation.instDecidableEqHostArm._proof_2": "02982aad15999758",
    "ExcPropagation.instDecidableEqOut": "9528d8c49d6585e2",
    "ExcPropagation.instDecidableEqOut.decEq": "e0a914850c4a7f3d",
    "ExcPropagation.instDecidableEqOut.decEq._proof_1": "1a5534484d60b1e2",
    "ExcPropagation.instDecidableEqOut.decEq._proof_10": "5e064c26ba2eef53",
    "ExcPropagation.instDecidableEqOut.decEq._proof_2": "a905c3d80748c0ec",
    "ExcPropagation.instDecidableEqOut.decEq._proof_3": "df69297234201de2",
    "ExcPropagation.instDecidableEqOut.decEq._proof_4": "7c0a08907f5e37e5",
    "ExcPropagation.instDecidableEqOut.decEq._proof_5": "92ad8fbce1055062",
    "ExcPropagation.instDecidableEqOut.decEq._proof_6": "2fc206588b3b3d98",
    "ExcPropagation.instDecidableEqOut.decEq._proof_7": "1090c01988c57dbc",
    "ExcPropagation.instDecidableEqOut.decEq._proof_8": "b784412a2e6d353b",
    "ExcPropagation.instDecidableEqOut.decEq._proof_9": "ba8d42a51d31b94e",
    "ExcPropagation.instDecidableEqOut.decEq.match_1": "17b40a332a81be40",
    "ExcPropagation.instDecidableEqSettle": "95fc0b6f93f87808",
    "ExcPropagation.instDecidableEqSettle._proof_1": "b958941e8f024c23",
    "ExcPropagation.instDecidableEqSettle._proof_2": "cb67ac033928ea90",
    "ExcPropagation.instDecidableEqSite": "bdc22b107ab53b70",
    "ExcPropagation.instDecidableEqSite._proof_1": "1cd0205e3e4abb90",
    "ExcPropagation.instDecidableEqSite._proof_2": "73dfc487208a399f",
    "ExcPropagation.instDecidableEqStore": "d08d73b56d315911",
    "ExcPropagation.instDecidableEqStore.decEq": "7b45f8fcf6f0073c",
    "ExcPropagation.instDecidableEqStore.decEq._proof_1": "3a0f98f7fdc6c1a0",
    "ExcPropagation.instDecidableEqStore.decEq._proof_2": "4cc7cf94ef646cca",
    "ExcPropagation.instDecidableEqStore.decEq._proof_3": "643ec768bbde5b35",
    "ExcPropagation.instDecidableEqStore.decEq._proof_4": "3406eb678e9045d3",
    "ExcPropagation.instDecidableEqStore.decEq.match_1": "ff53fffcd719b38f",
    "ExcPropagation.instDecidableEqStoreOrder": "594c42ee6f451ae6",
    "ExcPropagation.instDecidableEqStoreOrder._proof_1": "d44a5a935e27b0b9",
    "ExcPropagation.instDecidableEqStoreOrder._proof_2": "464e3e36496c4f35",
    "ExcPropagation.instInhabitedCls": "d75dcddab631bc23",
    "ExcPropagation.instInhabitedCls.default": "7c34352e73a84dc7",
    "ExcPropagation.instInhabitedEx": "9c1937ea7ee823db",
    "ExcPropagation.instInhabitedEx.default": "08485cdcc2c96f71",
    "ExcPropagation.instInhabitedSt": "6d9c2ee8717b20b8",
    "ExcPropagation.instInhabitedSt.default": "a3ce026077bff08e",
    "ExcPropagation.instReprBOp": "6098254fdad9d909",
    "ExcPropagation.instReprBOp.repr": "b9ca5f612811c3cb",
    "ExcPropagation.instReprBOp.repr.match_1": "99f18423ad588929",
    "ExcPropagation.instReprCaughtMode": "1fe5a007608f7d54",
    "ExcPropagation.instReprCaughtMode.repr": "fd7124681d286742",
    "ExcPropagation.instReprCaughtMode.repr.match_1": "9d2b2d673aec68c0",
    "ExcPropagation.instReprCaughtMode.repr.match_1.eq_1": "ae86f3a155f5ceef",
    "ExcPropagation.instReprCaughtMode.repr.match_1.eq_2": "16a997e0151ab1a6",
    "ExcPropagation.instReprCaughtMode.repr.match_1.eq_3": "581a232d8ba3f628",
    "ExcPropagation.instReprCaughtMode.repr.match_1.splitter": "0819c2692471be88",
    "ExcPropagation.instReprCls": "7c5fa8b64274397e",
    "ExcPropagation.instReprCls.repr": "88e6ec56ed9d28a5",
    "ExcPropagation.instReprCls.repr.match_1": "971632f60372007f",
    "ExcPropagation.instReprEx": "f0e491d521ac91d4",
    "ExcPropagation.instReprEx.repr": "79bebefee242e027",
    "ExcPropagation.instReprEx.repr._unsafe_rec": "2181b0de0790b705",
    "ExcPropagation.instReprEx.repr.match_1": "1cf5f7d5b269b0d0",
    "ExcPropagation.instReprHost": "6e9bb6bcc9543525",
    "ExcPropagation.instReprHost.repr": "7cf5ca35288554e0",
    "ExcPropagation.instReprHostArm": "9e192c4524e10425",
    "ExcPropagation.instReprHostArm.repr": "8f76407c22c96f85",
    "ExcPropagation.instReprHostArm.repr.match_1": "d6916ac23e515b00",
    "ExcPropagation.instReprOut": "676bc2f88edd2e06",
    "ExcPropagation.instReprOut.repr": "cc4dfc375f4b5ae1",
    "ExcPropagation.instReprOut.repr.match_1": "8faf415c9ba92d85",
    "ExcPropagation.instReprProg": "2a5320516cf7bc2a",
    "ExcPropagation.instReprProg.repr": "6873d3d2d7f790d1",
    "ExcPropagation.instReprSettle": "e88e5d49ffb6af46",
    "ExcPropagation.instReprSettle.repr": "98609c4b9701d482",
    "ExcPropagation.instReprSettle.repr.match_1": "28cee9c35d9357bb",
    "ExcPropagation.instReprSettle.repr.match_1.eq_1": "f6c09d36569f26d7",
    "ExcPropagation.instReprSettle.repr.match_1.eq_2": "c8cfdc8730b69f9a",
    "ExcPropagation.instReprSettle.repr.match_1.splitter": "0387ac5840521d54",
    "ExcPropagation.instReprSite": "a11f6c745ffdec20",
    "ExcPropagation.instReprSite.repr": "2a5f8d91c576e3f8",
    "ExcPropagation.instReprSite.repr.match_1": "8321c83a751c0855",
    "ExcPropagation.instReprSt": "287ed06d82d6793f",
    "ExcPropagation.instReprSt.repr": "1250f486b0994408",
    "ExcPropagation.instReprSt.repr._unsafe_rec": "023725f1cd87e11e",
    "ExcPropagation.instReprSt.repr.match_1": "4d9f53bf2846000c",
    "ExcPropagation.instReprStore": "6b7cdc509c385a1e",
    "ExcPropagation.instReprStore.repr": "5162b763538fea02",
    "ExcPropagation.instReprStoreOrder": "a07c01be80b438da",
    "ExcPropagation.instReprStoreOrder.repr": "ff5cd39ef6ea9b2d",
    "ExcPropagation.instReprStoreOrder.repr.match_1": "47ccd39eda07672e",
    "ExcPropagation.instReprStoreOrder.repr.match_1.eq_1": "5448cb5fc7222d65",
    "ExcPropagation.instReprStoreOrder.repr.match_1.eq_2": "fa6645ddf3882f0b",
    "ExcPropagation.instReprStoreOrder.repr.match_1.splitter": "06cd6eacea4ca5b2",
    "ExcPropagation.isSub": "391530d71a40d185",
    "ExcPropagation.isSubF": "7ea4b9ffd0cd8c51",
    "ExcPropagation.isSubF._f": "a442d927b2207fc6",
    "ExcPropagation.isSubF.match_1": "3cdb99aa71ffed71",
    "ExcPropagation.isSubF.match_3": "5da48f0155ce398f",
    "ExcPropagation.isSubF_spec": "c5aff09cdb72ce54",
    "ExcPropagation.isSub_exception": "debc311fbf2f6c30",
    "ExcPropagation.isSub_spec": "cdffb459ace58bb9",
    "ExcPropagation.isUserB": "62779fae34edce1a",
    "ExcPropagation.joint_preserved_aux": "5c16de04f7f9e7c6",
    "ExcPropagation.legacyLowering_stub_fails": "e99ded3d44dd9a83",
    "ExcPropagation.legacyW": "fa0ce1fa4a5b6b3d",
    "ExcPropagation.lookupName": "4d5f65dfcf5f7972",
    "ExcPropagation.mainSitesW": "0b9eea4bbb3ee562",
    "ExcPropagation.mainSites_stub_fails": "444cdea2f7a3ca3a",
    "ExcPropagation.map_fst_tag": "68c7d8948a19ec92",
    "ExcPropagation.map_fst_toT": "17c9a4850b67a1e5",
    "ExcPropagation.mk": "ca4b19a769e95732",
    "ExcPropagation.mkS": "063cafa1c4d2cad5",
    "ExcPropagation.natReflBEq": "76d2dd6015cbee9f",
    "ExcPropagation.nestedReturnW": "396e23f402a5b2df",
    "ExcPropagation.nestedTryReturn_stub_fails": "be1820945c02386c",
    "ExcPropagation.noEffect_aux": "4c7dec94920a863d",
    "ExcPropagation.parent": "d4158508c3f9fe09",
    "ExcPropagation.parent._sparseCasesOn_1": "2cdaa68e41f3840f",
    "ExcPropagation.parent.match_1": "950678679fa0a52b",
    "ExcPropagation.parent_eq_head": "3ec3e090c07a4f82",
    "ExcPropagation.pickBody": "84ca0c919f8b47d8",
    "ExcPropagation.posIn": "9b491f994d52004c",
    "ExcPropagation.posIn._f": "c6fef100d91535d9",
    "ExcPropagation.posIn.match_1": "f91d6f742d7a7fd4",
    "ExcPropagation.posIn_inj": "ca2302d3199757ee",
    "ExcPropagation.postCallOffW": "e1702e49cfdfe3b6",
    "ExcPropagation.postCallOff_effect_stub_fails": "8261dfb2a69612c2",
    "ExcPropagation.postCallOff_hang_stub_fails": "4dcd809877f67492",
    "ExcPropagation.postCallOff_stub_fails": "c34cc4d662d4f022",
    "ExcPropagation.postCallOff_w515_outcome_blind": "786becba820a4520",
    "ExcPropagation.preGenHostDecode": "0d434a3d57783853",
    "ExcPropagation.preGenHostW": "779ad2ac303f1ff8",
    "ExcPropagation.preGenHost_stub_fails": "3e97a64d1fdb9ff8",
    "ExcPropagation.pyIdx": "eebdfd768509229a",
    "ExcPropagation.raiseBeforeWBW": "e0caa1da1deefa28",
    "ExcPropagation.raiseBeforeWriteBack_outcome_blind": "69c9460e57eaa83f",
    "ExcPropagation.raiseBeforeWriteBack_stub_fails": "4f252c99acb84575",
    "ExcPropagation.raiseE": "28f0f7f0b2705909",
    "ExcPropagation.raiseS": "967e1b287bb6d8ca",
    "ExcPropagation.refArgs": "16ed18c6dc0260fa",
    "ExcPropagation.refArgs._f": "9b7b70080d0ded10",
    "ExcPropagation.refArgs._sparseCasesOn_1": "f874d5efe27b02bc",
    "ExcPropagation.refArgs.match_1": "0ad560a436ce3c2d",
    "ExcPropagation.refArgs.match_4": "c71eb5dfcfa8c6b3",
    "ExcPropagation.refArgs.match_6": "2742fe565823f2fd",
    "ExcPropagation.refBody": "18a4ee0ee03ba47a",
    "ExcPropagation.refBody._f": "7d58ba2ad1c0395e",
    "ExcPropagation.refBody.match_1": "f0cfce9a5ed15539",
    "ExcPropagation.refE": "eb62cde3623d13ad",
    "ExcPropagation.refE._f": "f1182f3b4a8aa700",
    "ExcPropagation.refE._sparseCasesOn_3": "1b5dac51d53f58a8",
    "ExcPropagation.refE.match_1": "2ee74ab1cebfad8e",
    "ExcPropagation.refE.match_10": "bf199e202a90ae6b",
    "ExcPropagation.refE.match_12": "11b80eea566dee6e",
    "ExcPropagation.refE.match_3": "294205b0b1acadfb",
    "ExcPropagation.refE.match_6": "833d7bbb321211ef",
    "ExcPropagation.refE.match_8": "6ef8183569c718e8",
    "ExcPropagation.refHandlers": "271263407d2141cd",
    "ExcPropagation.refHandlers._f": "df81ab306a86b27f",
    "ExcPropagation.refHandlers.match_1": "f61259463beed592",
    "ExcPropagation.refMatches": "a3ac66d5776452d0",
    "ExcPropagation.refS": "d9c67732639c3dfc",
    "ExcPropagation.refS._f": "260825ddbde032d6",
    "ExcPropagation.refS._sparseCasesOn_1": "79adce0a5a254c67",
    "ExcPropagation.refS._sparseCasesOn_4": "519ec34e0ae41e69",
    "ExcPropagation.refS.match_1": "cfbc7c609aa8f421",
    "ExcPropagation.refS.match_4": "d525a6a86ab74fab",
    "ExcPropagation.refS.match_7": "edaa80b620249086",
    "ExcPropagation.regOrder": "36cd985dae71f12d",
    "ExcPropagation.runTgt": "4bdc3446c4989866",
    "ExcPropagation.serverBuiltinNames": "1e14a510b2278465",
    "ExcPropagation.serverTodayDecode": "1512d51e6b6fe119",
    "ExcPropagation.serverTodayW": "385fc66d57a20255",
    "ExcPropagation.serverToday_stub_fails": "2f843c268342aac1",
    "ExcPropagation.setL": "6485ccd48d28335f",
    "ExcPropagation.setLoc": "c8e8d656572382b1",
    "ExcPropagation.sharedCode": "04084e00b0eee586",
    "ExcPropagation.sharedCode._sparseCasesOn_1": "8a634a424e2f643a",
    "ExcPropagation.sharedCode.match_1": "a9dfa7512719336e",
    "ExcPropagation.sharedCodeW": "a5603ea458af824b",
    "ExcPropagation.sharedCode_stub_fails": "a2af63f43bab7a5c",
    "ExcPropagation.shippedCode": "1adeba9a8db437b0",
    "ExcPropagation.shippedCode_builtin_lt": "c5d9c14ec83e9b00",
    "ExcPropagation.shippedCode_injective": "422d144c23ffb1c4",
    "ExcPropagation.shippedCode_injective_aux": "422d144c23ffb1c4",
    "ExcPropagation.shippedCode_ne_zero": "ced32c8fc0ec4229",
    "ExcPropagation.shippedCode_out_gen": "e44b770d38366a5f",
    "ExcPropagation.shippedCode_user": "0d13334291b17bba",
    "ExcPropagation.shippedMatch_generated": "d2744e390c4ccc66",
    "ExcPropagation.shippedMatch_iff_isinstance": "6f02575da15af5fa",
    "ExcPropagation.shippedOn": "7bdf457b4dd340a4",
    "ExcPropagation.shippedOn_shipped": "25a7fbfe10cbf189",
    "ExcPropagation.shippedSites_generated": "fd9e19c9402bddf2",
    "ExcPropagation.shippedW": "690343e3a7f4535f",
    "ExcPropagation.shippedW_shipped": "85a2f2b106aec2a0",
    "ExcPropagation.shipped_err_zero_of_norm": "bdd7b990ce633541",
    "ExcPropagation.sim": "902955abc10cc3f3",
    "ExcPropagation.siteCls": "b70f38b28ef1ca18",
    "ExcPropagation.siteCode": "ea9ee84881b30263",
    "ExcPropagation.siteCode_row": "8caf4a5b0a812120",
    "ExcPropagation.stOK": "64592a6b211c00d0",
    "ExcPropagation.stOK._f": "07bd2b920de56ea9",
    "ExcPropagation.stOK.match_1": "c2aba81d2a7e1ba5",
    "ExcPropagation.stOK_entry": "b7c2b3626d377868",
    "ExcPropagation.strKernelBuiltins": "7aa4fea4d7734f2c",
    "ExcPropagation.stsOK": "2b637e416dbe4229",
    "ExcPropagation.stsOK._f": "c8148b16918d695d",
    "ExcPropagation.stsOK.match_1": "1c7f3923b961d86c",
    "ExcPropagation.swappedSubclass_stub_fails": "ab04920c3eeae062",
    "ExcPropagation.swappedW": "2e7062cd3cef20db",
    "ExcPropagation.tacticRel_done": "6a9cb9dc0ba4a9cc",
    "ExcPropagation.targetBeforeRhs_stub_fails": "1457b61584e52e46",
    "ExcPropagation.targetFirstW": "a7360809bd9027b7",
    "ExcPropagation.tblBase": "740894c4ceba5df4",
    "ExcPropagation.tblBase_cons": "753156c9a42761a0",
    "ExcPropagation.tblBase_user_mem": "0a134435f1eda7ed",
    "ExcPropagation.tblOK": "83f6d6b47655322a",
    "ExcPropagation.tblOK._f": "6af84c3f5c24494c",
    "ExcPropagation.tblOK.match_1": "35b52c15f1bb5f41",
    "ExcPropagation.tblOK_cons": "31a2c2ac1519643a",
    "ExcPropagation.tgtArgs": "d80fafaf1efc2efd",
    "ExcPropagation.tgtArgs._f": "69f4faae697c8176",
    "ExcPropagation.tgtArgs._sparseCasesOn_1": "a2e66f8347ac645d",
    "ExcPropagation.tgtArgs.match_1": "10577096788f6978",
    "ExcPropagation.tgtArgs.match_4": "779ebbbaa5258cbf",
    "ExcPropagation.tgtArgs.match_6": "63dccb913e6e30de",
    "ExcPropagation.tgtBody": "7c2d1757efbbb1e7",
    "ExcPropagation.tgtBody._f": "acdb75025085d69f",
    "ExcPropagation.tgtBody.match_1": "1bf1b03737dc06a8",
    "ExcPropagation.tgtDispatch": "214accf99d7caddf",
    "ExcPropagation.tgtDispatch._f": "8a288b48e908a0f2",
    "ExcPropagation.tgtDispatch.match_1": "735fa9a4cf1ba116",
    "ExcPropagation.tgtE": "f53c49657d4f0b22",
    "ExcPropagation.tgtE._f": "0fec1e42751d76b2",
    "ExcPropagation.tgtE._sparseCasesOn_1": "89edec206be5a96a",
    "ExcPropagation.tgtE._sparseCasesOn_4": "c18881961a85b5aa",
    "ExcPropagation.tgtE._sparseCasesOn_7": "08eab38d0ce5a54e",
    "ExcPropagation.tgtE.match_1": "e6b2cf5c719f86ad",
    "ExcPropagation.tgtE.match_10": "f82f6682b72621b8",
    "ExcPropagation.tgtE.match_12": "08866f77e68583f2",
    "ExcPropagation.tgtE.match_14": "13ff692c2e9d8afd",
    "ExcPropagation.tgtE.match_4": "ce979abde6c6afec",
    "ExcPropagation.tgtE.match_7": "ffe7e91cf0ff24b9",
    "ExcPropagation.tgtMatches": "26d02a06e9dd2764",
    "ExcPropagation.tgtMatches_gen": "102db53224e35f54",
    "ExcPropagation.tgtMatches_rep": "6f8806af24f1ee71",
    "ExcPropagation.tgtMatches_shipped": "9feb9de376391ec7",
    "ExcPropagation.tgtS": "379abc2f7f7d9684",
    "ExcPropagation.tgtS._f": "0f3bbc30573cfac9",
    "ExcPropagation.tgtS._sparseCasesOn_1": "051d9ae77b104b72",
    "ExcPropagation.tgtS._sparseCasesOn_4": "32e5fb1526844149",
    "ExcPropagation.tgtS.match_1": "f0d56bda1cd6eb9c",
    "ExcPropagation.tgtS.match_4": "7fd497847bced3ca",
    "ExcPropagation.tgtS.match_7": "6123b76fba6b7080",
    "ExcPropagation.toT": "9a1d2914b71c15c6",
    "ExcPropagation.toT_err": "c240d06e8028354c",
    "ExcPropagation.toT_heap": "714367225a361cb2",
    "ExcPropagation.toT_loc": "dc67178239052164",
    "ExcPropagation.toT_setErr": "d198cc7a44419c3b",
    "ExcPropagation.toT_setLoc": "2df55a6d2254b5d9",
    "ExcPropagation.toT_tr": "1f45c5c3975e18f8",
    "ExcPropagation.tupleCatchAllW": "22376119ba5c610a",
    "ExcPropagation.tupleCatchAll_stub_fails": "b6b95da0d8b7f712",
    "ExcPropagation.userChainReachesF": "38e7cfccb2e1f93c",
    "ExcPropagation.userChainReachesF._f": "740e986b5f680aea",
    "ExcPropagation.userChain_builtin": "57efc62329d3d31d",
    "ExcPropagation.userChain_spec": "dd4b61a8551120e7",
    "ExcPropagation.userCode": "548aabf41a2fd2d0",
    "ExcPropagation.w445": "4b85df712e909b77",
    "ExcPropagation.w515": "2e64e0b13ff8ecf2",
    "ExcPropagation.w515p": "03f92ba413efc035",
    "ExcPropagation.wAttrCaught": "157cccf49df2540b",
    "ExcPropagation.wAttrEsc": "6ba2b3f736199941",
    "ExcPropagation.wAttrExc": "41d4e23f813dc3ad",
    "ExcPropagation.wAttrMiss": "deb0d30a79b8e593",
    "ExcPropagation.wEsc": "1b6588ce87223cb8",
    "ExcPropagation.wEsc2": "54a84da1e084220a",
    "ExcPropagation.wExc": "b9967b9f72fe4f4b",
    "ExcPropagation.wGenCaught": "fbd51afbcf253592",
    "ExcPropagation.wGenDiv": "37aa55b9cdbaae1e",
    "ExcPropagation.wGenEsc": "27de60e86b1f8ce6",
    "ExcPropagation.wGenMiss": "c202aac345373d2d",
    "ExcPropagation.wGenStore": "1a3afacc9d3da275",
    "ExcPropagation.wGenUser": "b0a3fb7cb68f7642",
    "ExcPropagation.wHClear": "2187cde7e50747a3",
    "ExcPropagation.wHang": "1d4e4e0fd276c6d4",
    "ExcPropagation.wNested": "dbe370bf94e278c4",
    "ExcPropagation.wOrd": "4c063f4f2e30b5fa",
    "ExcPropagation.wRaise": "62ffe0d85cc0a93c",
    "ExcPropagation.wReraise": "45d605c8eb376c04",
    "ExcPropagation.wSub": "897c8bee367be364",
    "ExcPropagation.wSubRev": "c28edbbca87229f9",
    "ExcPropagation.wSubRevR": "488d3d949c496aac",
    "ExcPropagation.wTryCall": "5fc195cc53ac76c5",
    "ExcPropagation.wTryStore": "eaa893d0bfc3eb42",
    "ExcPropagation.wTuple": "7c12679493291397",
}

# layer 0d: sha256[:16] of each section of EXC_PROPAGATION_STATEMENTS.md (see md_sections); --print-lock.
MD_LOCK: dict[str, str] = {
    '# A.5 exceptions fold: statement audit (L3), binding (L8), statement lock (L2) and the phase-2 proof record': "4965196af3bed0a8",
    '## 0. The lowering delta vs the plan wording (read first)': "b6b6d818f90b9173",
    '## 1. What is drafted': "77fc6a4f50c9a398",
    '## 2. Five-property audit (L3), condensed': "8df3ba1d78814a76",
    '## 3. Mutant panel (L4): each refuted against the SAME predicate as the real instance': "01cdeaa82197e808",
    '## 4. Shipping binding (L8): `verification/exc_propagation_shipped_binding.py`': "6ac52cac6e61db2d",
    '### Findings from the binding (both pinned as ratchet rows; neither is a WASM-lowering defect)': "528a11a194d57a80",
    '## 5. Gate configuration (phase-1 record; the phase-2 state is in §9)': "9b9b49001775896b",
    '## 6. OPEN QUESTIONS for the L1 statement review (recommended answer in **bold**)': "78b0b446fb0d2eaa",
    '## 7. Round-2 changes (Fable L5 review)': "64adf327f8f38b91",
    '## 8. Phase-2 exit criteria': "4e798aaf63a55aba",
    '## 9. Phase-2 record (2026-10-09): proofs, lock, gates, wiring': "8d52bf776b8eac74",
    '### 9.1 How the proofs go (§6b of the .lean)': "967686e8c2c03750",
    '### 9.2 Stats, footprint, statement integrity': "c801f65a6936d6fe",
    '### 9.3 The statement lock (`spec_lock_exc.py`, L2) -- the UTF-8 mechanism, re-targeted': "48af63db148e662d",
    '### 9.4 Binding (S1/S2) and the glue identity contract': "52edd357762f57f1",
    '### 9.5 Evidence (command outputs, 2026-10-09, shipped binary `pyths`)': "d545cf3c7023f5f2",
    '### 9.6 Wiring': "2ae9ada20e0e7501",
    '## 10. Lock revision 1 (2026-10-31): A4-E glue code 10 (`AttributeError`) inside the proof': "274e08d911646b6c",
    '### 10.1 What A4-E shipped (the referent)': "981d42b7552b46c1",
    '### 10.2 The model change (SET definitions revised; statements of H1-H6 textually unchanged, their predicates widened)': "01b5ad71f86b4a61",
    '### 10.3 Proof shape': "257a706eda88dbf6",
    '### 10.4 New witnesses and worlds': "49d6038fd92d49e5",
    '### 10.5 What stays OUTSIDE the proof (stated, not assumed away)': "574fff6ebccdcf94",
    '### 10.6 Binding (lock revision 1)': "7b633b6c0a028aa9",
    '### 10.7 Lock, gates, RAM': "8143c62d751881e3",
    '## 11. Lock revision 2 (2026-11-04, cloud task C4 round 2): the Codex C4 r1 fixes': "f12dca9417f3e716",
    '### 11.1 The executed code-table leg (Codex r1 BLOCKER at `exc_propagation_shipped_binding.py:104`)': "b41b27a052b67056",
    '### 11.2 The lock pins this file (Codex r1 SHOULD-FIX at `spec_lock_exc.py:1466`)': "0d535bdfe550b745",
    '### 11.3 The division abstraction (Codex r1 SHOULD-FIX at `ExcPropagation.lean:384`)': "f1fcd0a5062f127e",
    '### 11.4 Statement strength vs lock revision 0 (Codex r1 NITs; old-program embedding `strMod = false`)': "53ac741eedc1e63b",
    '### 11.5 What stays outside (unchanged from §10.5, plus)': "43c5e05933600753",
    '## 12. Record (lock revision 2, 2026-11-04, Linux cloud, Lean 4.31.0, 4 CPUs; ADDED after the SET, not part of it)': "c21e6808f106632d",
    '## 13. Lock revision 3 (2026-11-05, C4 round 3, local Windows): the Codex C4 r2 fixes (ADDED after the SET `beaca965`)': "fefa49b56a3af461",
    '### 13.1 The division abstraction scopes every dependent claim (Codex r2 SHOULD-FIX at line 49)': "cc8611e00457ddaa",
    '### 13.2 The generated edge sweep (Codex r2 BLOCKER at `exc_propagation_shipped_binding.py:571`)': "d33c732685dfaed4",
    '## 14. Lock revision 4 (2026-11-05, C4 round 4, local Windows): the Fable C4 r3 fixes (ADDED after the SET `38babdb2`)': "1ee4402af6412dd5",
    '### 14.1 The raise channel is a quotient dependent too (Fable r3 BLOCKER at §11.3)': "e8cd72b3b2ce029c",
    '### 14.2 The edge sweep (Fable r3 SHOULD-FIXes)': "ac67ad348827a0c3",
    '### 14.3 Record (Windows, Lean 4.31.0)': "97da2341041b3e40",
    '## 15. Lock revision 5 (2026-12-01, #565 round 2): the generated-raise codes inside the proof (ADDED after the SET `38babdb2`)': "e37be443d0098522",
    '### 15.1 What #565 shipped (the referent)': "073ab2ee886156eb",
    '### 15.2 The model change (SET definitions revised; H1-H6 textually unchanged)': "6e5464bb86b299e5",
    '### 15.3 New laws, worlds and witnesses': "1e5806f1530a2858",
    '### 15.4 What stays outside': "7e24969bd306da5a",
}

NAME = r"[A-Za-z0-9_'«»]+"
GRAMMAR_ALLOW: list[re.Pattern[str]] = [re.compile(p) for p in (
    rf"^namespace {MODULE_NS}$",
    rf"^end {MODULE_NS}$",
    r"^mutual$",
    r"^end$",
    rf"^theorem {NAME}(\s|[(\[{{:⦃]|$)",
    rf"^@\[simp\] theorem {NAME}(\s|[(\[{{:⦃]|$)",
    rf"^def {NAME}(\s|[(\[{{:⦃]|$)",
    r"^def Prog\.entry(\s|[(\[{:⦃]|$)",  # the ONE dotted SET definition (kernel name ExcPropagation.Prog.entry: user-visible by THE RULE)
    rf"^abbrev {NAME}(\s|[(\[{{:⦃]|$)",
    # the ONE admitted `instance` (phase-2 review S1: the computable `ReflBEq Nat` witness that purges
    # `Classical.choice`); locked whole by DEF_LOCK + its kernel type/value by KERNEL_LOCK. Any other instance: RED.
    r"^instance \(priority := high\) natReflBEq : ReflBEq Nat := ⟨fun \{_\} => decide_eq_true rfl⟩$",
    rf"^structure {NAME}(\s|$)",
    rf"^inductive {NAME}(\s|$)",
    r'^macro "rel_done" : tactic => `\(tactic\| first$',
    r"^#guard \S",
    rf"^#guard_msgs in #print axioms {NAME}$",
    # NO `set_option … in` rule (phase-2 review r2 S-a): the file uses no option line, so the allowlist carries none --
    # `set_option autoImplicit true in` (or any other) before a SET declaration is GRAMMAR RED (drill `set-option-in`).
)]

KERNEL_DUMP_LEAN = U.KERNEL_DUMP_LEAN.replace("`Utf8Deviation", f"`{MODULE_NS}")
assert KERNEL_DUMP_LEAN != U.KERNEL_DUMP_LEAN, "the shared dump must be re-targeted at this module"


def _retarget() -> None:
    """Point the shared engine's module-level knobs at this file (they are read at call time)."""
    U.MODULE_NS = MODULE_NS
    U.LOCK, U.DEF_LOCK, U.KERNEL_LOCK = LOCK, DEF_LOCK, KERNEL_LOCK
    U.GRAMMAR_ALLOW = GRAMMAR_ALLOW


def kernel_dump(src: str | None) -> tuple[dict[str, tuple[str, str, list[str]]] | None, str]:
    """Import mode (`src is None`: the built .olean, the real lock) or standalone mode (`src` compiled as a
    module of its own with the dump appended: drills / provenance). Same row format as the UTF-8 engine."""
    if src is None:
        text = f"import Lean\nimport {MODULE_NS}\n" + KERNEL_DUMP_LEAN
        tmp = os.path.join(HERE, "_klock_gen_exc.lean")
    else:
        # The standalone copy MUST be compiled under the module name `ExcPropagation`: hygienic names (the
        # `deriving DecidableEq` matchers, the `rel_done` macro's aux constant, the enum `noConfusion` values)
        # embed the module name, so a differently named file never matches the import-mode lock. It lives in a
        # temp subdirectory so it cannot shadow the real file / .olean.
        text = "import Lean\n" + src + "\n" + KERNEL_DUMP_LEAN
        tmp = os.path.join(HERE, "_klock_drill_exc", f"{MODULE_NS}.lean")
        os.makedirs(os.path.dirname(tmp), exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    try:
        # `lean` derives the module name from the path RELATIVE TO ITS CWD, so the standalone copy is compiled
        # from inside its temp dir (`lake -d <pkg>` still resolves the package's LEAN_PATH).
        cwd = os.path.dirname(tmp)
        proc = subprocess.run(["lake", "-d", os.path.relpath(HERE, cwd), "env", "lean", os.path.basename(tmp)], cwd=cwd,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    finally:
        try:
            os.remove(tmp)
            if src is not None:
                os.rmdir(os.path.dirname(tmp))
        except OSError:
            pass
    if proc.returncode != 0:
        return None, (proc.stdout[-2500:] + proc.stderr[-1500:])
    out: dict[str, tuple[str, str, list[str]]] = {}
    end = None
    for ln in proc.stdout.splitlines():
        if ln.startswith("KLOCK\t"):
            parts = ln.split("\t")
            if len(parts) != 7:
                return None, f"malformed dump row: {ln[:200]!r}"
            _, name, kind, lp, typ, val, refs = parts
            norm = "\n".join(" ".join(x.split()) for x in (kind, lp, typ, val))
            out[name] = (kind, hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16], [r for r in refs.split(",") if r])
        elif ln.startswith("KLOCK_END\t"):
            end = int(ln.split("\t")[1])
    if end is None or end != len(out):
        return None, f"dump truncated: footer says {end}, parsed {len(out)} rows"
    return out, ""


def text_violations(src: str) -> list[str]:
    _retarget()
    return U.text_violations(src)


def grammar_violations(src: str) -> list[str]:
    _retarget()
    return U.grammar_violations(src)


# --- layer 0d DOC: the statements document is locked too (C4 round 2; Codex C4 r1 SHOULD-FIX) -------------------
# EXC_PROPAGATION_STATEMENTS.md carries the plain-English statements (§1) and the lock-revision prose (§10, §11) that the
# lock CLAIMS; a lock that pins only the .lean let them change silently. Every section (each `#`-heading to the next one,
# outside code fences; the text before the first heading as `(preamble)`) is whitespace-normalised and hashed, keyed by
# its normalised heading line. CHANGED / MISSING / ADDED is RED. `--print-lock` re-records MD_LOCK (a section that was SET
# at SET_REV is frozen unless `--new-set-rev`), `--statements-at REV` compares every section of the file at REV with HEAD.
MD_FILE = os.path.join(HERE, "EXC_PROPAGATION_STATEMENTS.md")
MD_REL = "verification/EXC_PROPAGATION_STATEMENTS.md"
# the sections the layer must find, else it is vacuous (RED): the statement table and the lock-revision prose
MD_REQUIRED = ("## 1. What is drafted", "## 10. ", "### 10.2 ", "## 11. ")
_MD_HEADING = re.compile(r"^#{1,6} ")


def md_sections(text: str) -> dict[str, str]:
    """{normalised heading: sha256[:16] of the whitespace-normalised section}, in file order."""
    out: dict[str, str] = {}
    key, buf, fence = "(preamble)", [], False

    def flush() -> None:
        norm = " ".join(" ".join(buf).split())
        if key == "(preamble)" and not norm:
            return
        if key in out:
            raise SystemExit(f"[lock] duplicate section heading {key!r} in {os.path.basename(MD_FILE)} -- cannot lock it")
        out[key] = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]

    for ln in text.splitlines():
        if ln.lstrip().startswith("```"):
            fence = not fence
        if not fence and _MD_HEADING.match(ln):
            flush()
            key, buf = " ".join(ln.split()), [ln]
            continue
        buf.append(ln)
    flush()
    return out


def md_violations(text: str) -> list[str]:
    """Layer 0d: the DOC lock verdict for ONE text of the statements document (the real file or a drill mutant)."""
    cur = md_sections(text)
    problems: list[str] = []
    if not MD_LOCK:
        problems.append("DOC: MD_LOCK is EMPTY -- record it with --print-lock after the owner's approval")
    for req in MD_REQUIRED:
        if not any(k.startswith(req) for k in cur):
            problems.append(f"DOC: no section {req!r} found in the statements document (the layer would be vacuous)")
    for k, h in MD_LOCK.items():
        if k not in cur:
            problems.append(f"DOC MISSING: {k}: locked {h}")
        elif cur[k] != h:
            problems.append(f"DOC CHANGED: {k}: {cur[k]} != locked {h}")
    for k in cur:
        if k not in MD_LOCK:
            problems.append(f"DOC ADDED: {k}: {cur[k]} (not in MD_LOCK)")
    return problems


def md_provenance(rev_text: str, head_text: str) -> list[str]:
    old, cur = md_sections(rev_text), md_sections(head_text)
    problems = []
    for k, h in old.items():
        if k not in cur:
            problems.append(f"PROVENANCE DOC MISSING: {k} (SET at REV, {h}) is not in HEAD")
        elif cur[k] != h:
            problems.append(f"PROVENANCE DOC CHANGED: {k}: HEAD {cur[k]} != SET at REV {h}")
    return problems


MD_DRILLS: list[dict] = [
    dict(name="md-statement-edit", expect="DOC CHANGED: ## 1. What is drafted", edits=[(
        "on BOTH hosts (js+wasm glue, pip server)", "on the js+wasm glue host")]),
    dict(name="md-s10-prose-edit", expect="DOC CHANGED: ### 10.2 ", edits=[(
        "(the tightest true bound)", "(a loose bound)")]),
    dict(name="md-section-dropped", expect="DOC MISSING: ### 10.5 ", edits=[(
        "### 10.5 What stays OUTSIDE the proof", "**10.5 What stays OUTSIDE the proof**")]),
    dict(name="md-section-added", expect="DOC ADDED: ## 99. ", edits=[(
        "\n## 11. Lock revision 2", "\n## 99. An unrecorded claim\nH1 holds for every program.\n\n## 11. Lock revision 2")]),
]


def run_drill_md(md: str, drill: dict) -> tuple[bool, list[str]]:
    mut = apply_drill(md, drill)
    problems = md_violations(mut)
    return any(p.startswith(drill["expect"]) for p in problems), problems


# --- the lock's paired negative controls: in-memory edits of the source --------------------
LOCK_DRILLS: list[dict] = [
    dict(name="weaken-outcome", text=("definition", "OutcomePreserves"), grammar=False, kernel=None, edits=[(
        "def OutcomePreserves (w : W) : Prop :=\n  ∀ P, admitted P = true → ∀ fuel args heap0,",
        "def OutcomePreserves (w : W) : Prop :=\n  ∀ P, admitted P = true → ∀ fuel args heap0, fuel ≤ 1 →")]),
    dict(name="narrow-h1-host", text=("theorem", "excOutcome_preserved"), grammar=False, kernel=None, edits=[(
        "theorem excOutcome_preserved : ∀ a : HostArm, OutcomePreserves (shippedOn a) := by",
        "theorem excOutcome_preserved : OutcomePreserves (shippedOn .glue) := by")]),
    # V3 class: a vacuous hypothesis threaded in from OUTSIDE the theorem text (0a GREEN by construction).
    dict(name="v3-include-vacuous-hyp", text=None, grammar=True, kernel=f"{MODULE_NS}.excOutcome_preserved", edits=[
        ("/-- H1 (C1∧C3∧C4 under `try`/`except`): on every admitted kernel",
         "variable (hVacuous : ∀ n : Nat, n < 0)\ninclude hVacuous in\n"
         "/-- H1 (C1∧C3∧C4 under `try`/`except`): on every admitted kernel")]),  # the proof needs no edit: an included variable is already in the local context
    # V2 class: a column-0 continuation line after a definition's body (the 0a extent rule stops there).
    dict(name="v2-col0-continuation", text=None, grammar=True, kernel=f"{MODULE_NS}.F", edits=[
        ("def F : Nat := 200\n", "def F : Nat := 200\n+ 1\n")]),
    # S-a (phase-2 review r2): an option line before a SET definition -- the 0b allowlist carries NO `set_option` rule.
    dict(name="set-option-in", text=None, grammar=True, kernel=None, edits=[
        ("def OutcomePreserves (w : W) : Prop :=\n",
         "set_option autoImplicit true in\ndef OutcomePreserves (w : W) : Prop :=\n")]),
]


def apply_drill(src: str, drill: dict) -> str:
    for old, new in drill["edits"]:
        if src.count(old) != 1:
            raise SystemExit(f"drill {drill['name']}: anchor text not found exactly once (the drill is stale)")
        src = src.replace(old, new)
    return src


def run_drill_cheap(src: str, drill: dict) -> tuple[bool, list[str]]:
    mut = apply_drill(src, drill)
    problems = text_violations(mut) + grammar_violations(mut)
    ok = True
    if drill["text"]:
        kind, key = drill["text"]
        ok &= any(p.startswith(f"CHANGED: {kind} {key}:") for p in problems)
    if drill["grammar"]:
        ok &= any(p.startswith("GRAMMAR:") for p in problems)
    return ok, problems


def run_drill_kernel(src: str, drill: dict) -> tuple[bool, list[str]]:
    _retarget()
    mut = apply_drill(src, drill)
    dump, log = kernel_dump(mut)
    if dump is None:
        return False, [f"kernel drill {drill['name']}: the mutant does not compile -- RED by the build, NOT a kernel-lock verdict: {log[-600:]}"]
    locked_now, _ = U.kernel_locked_set(dump)
    problems = U.kernel_violations(locked_now, dump)
    return any(p.startswith(f"KERNEL CHANGED: {drill['kernel']} ") for p in problems), problems


# --- PROVENANCE: the SET declarations are the ones the file carried at the round-2 commit ----------------
SET_REV = "1a3f7455"  # lock revision 6 (2026-12-27: two evidence lines name the binary as `pyths`, the text the published copy shows; the Lean tables are those of revision 5, SET at 8c10819e)  # was: lock revision 5 (#565 round 2: the generated-raise codes inside the model -- sites, handler match, host decode, simulation; EXC_PROPAGATION_STATEMENTS.md section 15), replacing 38babdb2: lock revision 4 (C4 round 4: the raise channel of a quotient-valued divisor is the model's; MD_LOCK only), replacing beaca965 (lock revision 3, C4 round 3: the division abstraction scopes every dependent claim, statements
# doc sections 1 and 11.3 only; the Lean tables are byte-identical), replacing 0b19844c (lock revision 2, C4 round 2: the
# statements document locked, layer 0d; owner H5 sign-off in the C4 r2 brief), replacing 38bf25ea (lock revision 1, A4-E code 10, plan s9 OQ-E1) and f806a1a2 (the Fable L5 round-2 set);
# the gate lines pass it as --statements-at
LEAN_REL = "verification/ExcPropagation.lean"
BOGUS_REV = "0000000deadbeef"


class ProvenanceError(Exception):
    """`git show REV:<file>` failed (unknown REV, file absent at REV): the check CANNOT run -- never GREEN."""


def declarations_at(rev: str, repo: str | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """The theorem-statement and definition hash tables of the file as of git `rev` (via `git show`, no
    checkout). `repo` (phase-2 review r2 B1) is the repository the history is read from -- `git -C repo`; the
    default is this script's own checkout. Raises ProvenanceError when the revision or the file cannot be read
    (a squashed public mirror has NO f806a1a2 object: the check CANNOT run there without `--repo <dev root>`)."""
    if repo is not None and not os.path.isdir(repo):
        raise ProvenanceError(f"--repo {repo!r} is not a directory")
    cmd = ["git"] + (["-C", repo] if repo is not None else []) + ["show", f"{rev}:{LEAN_REL}"]
    proc = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not proc.stdout.strip():
        where = f"in {repo}" if repo is not None else f"in {HERE}"
        raise ProvenanceError(f"git show {rev}:{LEAN_REL} {where} failed (rc={proc.returncode}): {proc.stderr.strip()[:300]}")
    return U.extract_statements(proc.stdout), U.extract_definitions(proc.stdout)


def md_at(rev: str, repo: str | None = None) -> str:
    """The statements document as of git `rev` (layer 0d's provenance); ProvenanceError when unreadable."""
    cmd = ["git"] + (["-C", repo] if repo is not None else []) + ["show", f"{rev}:{MD_REL}"]
    proc = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not proc.stdout.strip():
        raise ProvenanceError(f"git show {rev}:{MD_REL} failed (rc={proc.returncode}): {proc.stderr.strip()[:300]}")
    return proc.stdout


def provenance_violations(rev: str, head_src: str, repo: str | None = None,
                          head_md: str | None = None) -> tuple[list[str], dict[str, int]]:
    """Compare every SET declaration of `rev` with `head_src`, and every section of the statements document at `rev`
    with `head_md` (default: the file): MISSING or CHANGED is a violation; ADDED is allowed (the proof infrastructure
    of phase 2; a new record section). Returns (problems, counts)."""
    old_t, old_d = declarations_at(rev, repo)
    cur_t, cur_d = U.extract_statements(head_src), U.extract_definitions(head_src)
    if head_md is None:
        with open(MD_FILE, encoding="utf-8") as f:
            head_md = f.read()
    old_md = md_at(rev, repo)
    problems: list[str] = md_provenance(old_md, head_md)
    counts = {"set_theorems": len(old_t), "set_definitions": len(old_d), "added_theorems": 0, "added_definitions": 0,
              "set_sections": len(md_sections(old_md)),
              "added_sections": sum(1 for k in md_sections(head_md) if k not in md_sections(old_md))}
    for kind, old, cur in (("theorem", old_t, cur_t), ("definition", old_d, cur_d)):
        for name, h in old.items():
            if name not in cur:
                problems.append(f"PROVENANCE MISSING: {kind} {name} (SET at {rev}, {h}) is not in HEAD")
            elif cur[name] != h:
                problems.append(f"PROVENANCE CHANGED: {kind} {name}: HEAD {cur[name]} != SET at {rev} {h}")
        counts[f"added_{kind}s"] = sum(1 for n in cur if n not in old)
    return problems, counts


# Paired controls of the provenance check (the anti-vacuity rule d'): each is a SCRATCH COPY of HEAD (in memory; the file is
# never touched) that MUST be RED against the reference revision on the named row, plus the two "cannot report
# GREEN" controls (a bogus revision fails loudly; an unknown flag is rejected by the parser).
PROVENANCE_DRILLS: list[dict] = [
    dict(name="prov-planted-statement", expect="PROVENANCE CHANGED: theorem excOutcome_preserved:",
         edits=LOCK_DRILLS[1]["edits"]),            # H1 narrowed to the glue arm (a SET theorem statement)
    dict(name="prov-planted-definition", expect="PROVENANCE CHANGED: definition OutcomePreserves:",
         edits=LOCK_DRILLS[0]["edits"]),            # OutcomePreserves weakened (a SET definition)
    dict(name="prov-missing-statement", expect="PROVENANCE MISSING: theorem excOutcome_preserved ",
         edits=[("theorem excOutcome_preserved : ∀ a : HostArm, OutcomePreserves (shippedOn a) := by",
                 "theorem excOutcome_preserved_renamed : ∀ a : HostArm, OutcomePreserves (shippedOn a) := by")]),
    # layer 0d's provenance (C4 r2): the H1 row of the statements document edited in a scratch copy
    dict(name="prov-md-planted", expect="PROVENANCE DOC CHANGED: ## 1. What is drafted", doc=True,
         edits=MD_DRILLS[0]["edits"]),
]


def run_drill_provenance(src: str, drill: dict, rev: str, repo: str | None = None) -> tuple[bool, list[str]]:
    if drill.get("doc"):
        with open(MD_FILE, encoding="utf-8") as f:
            md = apply_drill(f.read(), drill)
        problems, _ = provenance_violations(rev, src, repo, head_md=md)
    else:
        problems, _ = provenance_violations(rev, apply_drill(src, drill), repo)
    return any(p.startswith(drill["expect"]) for p in problems), problems


def run_control_bogus_rev(repo: str | None = None) -> tuple[bool, str]:
    """A bogus REV must raise, never return a (possibly empty) problem list."""
    try:
        declarations_at(BOGUS_REV, repo)
    except ProvenanceError as e:
        return True, str(e)
    return False, f"git show {BOGUS_REV}:{LEAN_REL} did NOT fail"


# #590: the ONE switch that admits the drill-only `--provenance-only` mode (set by run_control_no_history on its own
# subprocesses; anything else -- a gate line, a hand run -- is refused with exit 2).
DRILL_ENV = "SPEC_LOCK_EXC_DRILL"


def run_control_no_history(dev_root: str) -> tuple[bool, str]:
    """The r2 B1 mis-wiring, re-created (the anti-vacuity rule d'): a fresh `git init` tree (one commit) holding a COPY of the
    file and this script -- the shape of the squashed public mirror, where the SET revision is not an object.
    Leg 1: `--statements-at SET_REV --provenance-only` there, WITHOUT `--repo`, must exit 2 (CANNOT RUN; never GREEN).
    Leg 2: the same with `--repo <dev root>` must exit 0 and print STATEMENT PROVENANCE GREEN."""
    import shutil
    import tempfile
    dev_root = os.path.abspath(dev_root)  # the drill tree runs from a temp cwd: a relative --repo would not resolve there
    tmp = tempfile.mkdtemp(prefix="spec_lock_exc_nohist_")
    try:
        vdir = os.path.join(tmp, "verification")
        os.makedirs(vdir)
        # the file + every top-level module of verification/ (this script's import chain: the shared lock engine
        # and the transliterations it reads); nothing else -- no .git, no .lake
        for f in sorted(os.listdir(HERE)):
            if f in ("ExcPropagation.lean", os.path.basename(MD_FILE)) or (
                    f.endswith(".py") and os.path.isfile(os.path.join(HERE, f))):
                shutil.copyfile(os.path.join(HERE, f), os.path.join(vdir, f))
        git = ["git", "-C", tmp]
        for c in (["init", "-q"], ["add", "-A"], ["-c", "user.name=drill", "-c", "user.email=drill@x", "commit", "-q",
                                                  "-m", "snapshot (no history)"]):
            r = subprocess.run(git + c, capture_output=True, text=True)
            if r.returncode != 0:
                return False, f"git {' '.join(c)} failed in the drill tree: {r.stderr.strip()[-200:]}"
        base = [sys.executable, os.path.join(vdir, "spec_lock_exc.py"), "--statements-at", SET_REV, "--provenance-only"]
        drill_env = {**os.environ, DRILL_ENV: "no-history"}       # #590: --provenance-only is drill-only
        leg1 = subprocess.run(base, cwd=tmp, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              env=drill_env)
        ok1 = leg1.returncode == 2 and "GREEN" not in leg1.stdout and "CANNOT RUN" in leg1.stdout
        leg2 = subprocess.run(base + ["--repo", dev_root], cwd=tmp, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", env=drill_env)
        ok2 = leg2.returncode == 0 and "STATEMENT PROVENANCE GREEN" in leg2.stdout
        why = (f"leg1 (no --repo) rc={leg1.returncode} {'FAILS LOUDLY' if ok1 else 'WRONG'}: "
               f"{leg1.stdout.strip().splitlines()[-1][:160] if leg1.stdout.strip() else leg1.stderr.strip()[-160:]!r}; "
               f"leg2 (--repo {dev_root}) rc={leg2.returncode} {'GREEN' if ok2 else 'WRONG'}: "
               f"{leg2.stdout.strip().splitlines()[-1][:120] if leg2.stdout.strip() else leg2.stderr.strip()[-160:]!r}")
        return ok1 and ok2, why
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --- `--print-lock` is FROZEN on the SET subset of KERNEL_LOCK (phase-2 review r2 S-a) ----------------------------
def set_constants(rev: str, repo: str | None = None) -> set[str]:
    """The kernel names of the declarations SET at `rev`: `ExcPropagation.<name>` for every theorem statement and
    every definition the file carried at `rev` (the user-visible type / type+value constants, THE RULE)."""
    old_t, old_d = declarations_at(rev, repo)
    return {f"{MODULE_NS}.{n}" for n in list(old_t) + list(old_d)}


def set_subset_violations(locked_now: dict[str, str], set_names: set[str]) -> list[str]:
    """Every SET constant of KERNEL_LOCK must be present in `locked_now` with the SAME hash: a re-record that would
    change or drop one is REFUSED (a SET statement may only change with an owner approval = a new SET revision)."""
    problems: list[str] = []
    for name in sorted(set_names):
        if name not in KERNEL_LOCK:
            continue  # a SET name that is not kernel-locked (none today); the lock layer 0c owns that question
        if name not in locked_now:
            problems.append(f"SET FROZEN: {name} is in KERNEL_LOCK but MISSING from the re-record")
        elif locked_now[name] != KERNEL_LOCK[name]:
            problems.append(f"SET FROZEN: {name}: re-record {locked_now[name]} != KERNEL_LOCK {KERNEL_LOCK[name]}")
    return problems


def run_control_print_lock_frozen(repo: str | None = None) -> tuple[bool, str]:
    """A SET constant's kernel hash perturbed in the would-be re-record must be REFUSED by the SET-subset rule
    (the function `--print-lock` calls), and a MISSING SET constant too."""
    names = set_constants(SET_REV, repo)
    probe = f"{MODULE_NS}.excOutcome_preserved"
    if probe not in names or probe not in KERNEL_LOCK:
        return False, f"{probe} is not a SET kernel constant -- the control is stale"
    perturbed = dict(KERNEL_LOCK)
    perturbed[probe] = "0" * 16
    p1 = set_subset_violations(perturbed, names)
    dropped = dict(KERNEL_LOCK)
    del dropped[probe]
    p2 = set_subset_violations(dropped, names)
    ok = any(p.startswith(f"SET FROZEN: {probe}: re-record") for p in p1) and \
        any(p.startswith(f"SET FROZEN: {probe} is in KERNEL_LOCK but MISSING") for p in p2) and \
        not set_subset_violations(dict(KERNEL_LOCK), names)
    return ok, f"{len(names)} SET constants; perturbed -> {p1[:1]}; dropped -> {p2[:1]}; unperturbed -> clean"


def run_control_unknown_flag() -> tuple[bool, str]:
    """The parser must REJECT an unknown argument (non-zero exit, no GREEN verdict): a typo in a gate line
    (`--statements-at` misspelt) must not silently run the lock without the provenance check."""
    proc = subprocess.run([sys.executable, os.path.abspath(__file__), "--quick", "--no-such-flag"], cwd=HERE,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    ok = proc.returncode != 0 and "GREEN" not in proc.stdout
    return ok, f"rc={proc.returncode} stdout={proc.stdout.strip()[:120]!r} stderr={proc.stderr.strip()[-160:]!r}"


def check_provenance(rev: str, src: str, repo: str | None = None) -> int:
    """The `--statements-at REV` layer: the SET set of REV vs HEAD, with its paired controls. 0 = GREEN."""
    rc = 0
    print(f"[provenance] reference {rev}:{LEAN_REL} read from {'repo ' + repo if repo is not None else 'this checkout'}")
    try:
        problems, counts = provenance_violations(rev, src, repo)
    except ProvenanceError as e:
        print(f"[provenance] CANNOT RUN: {e}")
        print("[provenance] (a squashed snapshot has no history: pass --repo <dev root>)")
        print("STATEMENT PROVENANCE RED (unreadable revision)")
        return 2
    for p in problems:
        print(f"[provenance] {p}")
    if problems:
        print(f"[provenance] {len(problems)} SET declaration(s) of {rev} changed or missing in HEAD -- a SET statement "
              f"may only change with an owner approval (then re-SET the reference revision)")
        rc = 1
    else:
        print(f"[provenance] every SET declaration of {rev} is hash-identical in HEAD: {counts['set_theorems']} theorem "
              f"statements + {counts['set_definitions']} definitions ({counts['added_theorems']} theorems / "
              f"{counts['added_definitions']} definitions ADDED since, allowed); every one of the "
              f"{counts['set_sections']} sections of {os.path.basename(MD_FILE)} at {rev} is hash-identical in HEAD "
              f"({counts['added_sections']} sections ADDED since, allowed)")
    for d in PROVENANCE_DRILLS:
        try:
            ok, _ = run_drill_provenance(src, d, rev, repo)
        except ProvenanceError as e:
            ok = False
            print(f"[provenance] drill {d['name']}: {e}")
        if not ok:
            print(f"[provenance] PAIRED CONTROL FAILED: drill {d['name']} was NOT reported as {d['expect']!r}")
            rc = 1
        else:
            print(f"[provenance] paired control: drill {d['name']} -> RED (as required)")
    ok, why = run_control_bogus_rev(repo)
    print(("[provenance] paired control: bogus revision -> FAILS LOUDLY (as required): " if ok
           else "[provenance] PAIRED CONTROL FAILED: bogus revision did not fail: ") + why)
    rc = rc if ok else 1
    ok, why = run_control_unknown_flag()
    print(("[provenance] paired control: unknown flag -> REJECTED (as required): " if ok
           else "[provenance] PAIRED CONTROL FAILED: an unknown flag was accepted: ") + why)
    rc = rc if ok else 1
    print("STATEMENT PROVENANCE " + ("GREEN" if rc == 0 else "RED"))
    return rc


def check_lock(quick: bool) -> int:
    _retarget()
    src = open(LEAN_FILE, encoding="utf-8").read()
    with open(MD_FILE, encoding="utf-8") as f:
        md = f.read()
    problems = text_violations(src) + grammar_violations(src) + md_violations(md)
    dump, log = kernel_dump(None)
    counts: dict = {}
    if dump is None:
        problems.append(f"KERNEL dump FAILED (import mode): {log[-800:]}")
    else:
        locked_now, counts = U.kernel_locked_set(dump)
        problems += U.kernel_violations(locked_now, dump)
    for pr in problems:
        print(f"[lock] {pr}")
    rc = 0
    if problems:
        print(f"[lock] {len(problems)} lock violation(s): a SET statement, definition or kernel term changed -- "
              f"re-record with --print-lock ONLY after an owner approval")
        rc = 1
    else:
        print(f"[lock] 0a text: {len(LOCK)} theorem statements + {len(DEF_LOCK)} definitions match the lock")
        print(f"[lock] 0b grammar: every column-0 line is on the allowlist")
        print(f"[lock] 0c kernel: {len(KERNEL_LOCK)} locked kernel constants match ({counts.get('user_visible')} user-visible: "
              f"{counts.get('theorems')} theorem types + {counts.get('defs')} def types+values; "
              f"{counts.get('reachable_generated')} reachable generated; {counts.get('exempt')} exempt of {counts.get('constants')})")
        print(f"[lock] 0d doc: {len(MD_LOCK)} sections of {os.path.basename(MD_FILE)} match MD_LOCK")
    # in-run paired controls (layer 0d first: the statements document)
    for d in MD_DRILLS:
        ok, _ = run_drill_md(md, d)
        if not ok:
            print(f"[lock] PAIRED CONTROL FAILED: drill {d['name']} was NOT caught on layer doc ({d['expect']!r})")
            rc = 1
        else:
            print(f"[lock] paired control: drill {d['name']} -> RED on doc (as required)")
    for d in LOCK_DRILLS:
        if d["text"] or d["grammar"]:
            ok, _ = run_drill_cheap(src, d)
            layer = "text" if d["text"] else "grammar"
            if not ok:
                print(f"[lock] PAIRED CONTROL FAILED: drill {d['name']} was NOT caught on layer {layer}")
                rc = 1
            else:
                print(f"[lock] paired control: drill {d['name']} -> RED on {layer} (as required)")
    if not quick:
        base, log = kernel_dump(src)
        if base is None:
            print(f"[lock] PAIRED CONTROL FAILED: the unmutated source does not compile standalone: {log[-400:]}")
            return 1
        locked_base, _ = U.kernel_locked_set(base)
        if U.kernel_violations(locked_base, base):
            print("[lock] PAIRED CONTROL FAILED: the unmutated source, compiled standalone, does not match KERNEL_LOCK "
                  "(a kernel-drill RED would prove nothing)")
            rc = 1
        else:
            print("[lock] kernel-drill control: the unmutated source, compiled standalone, matches KERNEL_LOCK")
        for d in LOCK_DRILLS:
            if d["kernel"]:
                ok, probs = run_drill_kernel(src, d)
                if not ok:
                    print(f"[lock] PAIRED CONTROL FAILED: kernel drill {d['name']} did not report KERNEL CHANGED on {d['kernel']}")
                    for p in probs[:6]:
                        print(f"        {p}")
                    rc = 1
                else:
                    print(f"[lock] paired control: kernel drill {d['name']} -> KERNEL CHANGED on {d['kernel']} (as required)")
    print("STATEMENT LOCK " + ("GREEN" if rc == 0 else "RED"))
    return rc


def print_lock(new_set_rev: str | None, repo: str | None) -> int:
    """Re-record the three tables. The SET subset of KERNEL_LOCK is FROZEN: without `--new-set-rev REV` a changed
    or missing SET constant is RED and nothing is printed; with it, REV must be readable and HEAD's declarations
    must be hash-identical to REV's (REV is then the new SET_REV to record)."""
    _retarget()
    src = open(LEAN_FILE, encoding="utf-8").read()
    with open(MD_FILE, encoding="utf-8") as f:
        md_now = f.read()
    t, d = U.extract_statements(src), U.extract_definitions(src)
    dump, log = kernel_dump(None)
    if dump is None:
        print(log)
        return 1
    locked_now, counts = U.kernel_locked_set(dump)
    if new_set_rev is None:
        try:
            frozen = set_subset_violations(locked_now, set_constants(SET_REV, repo))
        except ProvenanceError as e:
            print(f"[print-lock] CANNOT verify the SET subset ({e}); pass --repo <dev root> or --new-set-rev REV")
            return 2
        try:  # layer 0d: a section SET at SET_REV may not change without a new SET revision
            frozen += md_provenance(md_at(SET_REV, repo), md_now)
        except ProvenanceError as e:
            print(f"[print-lock] CANNOT verify the SET sections of the statements document ({e})")
            return 2
        if frozen:
            for pr in frozen:
                print(f"[print-lock] {pr}")
            print(f"[print-lock] REFUSED: {len(frozen)} SET constant(s) of {SET_REV} would change -- a SET statement "
                  f"re-record needs an owner approval: re-run with --new-set-rev REV")
            return 1
        print(f"[print-lock] SET subset of KERNEL_LOCK unchanged (SET_REV {SET_REV}); re-recording the tables")
    else:
        try:
            problems, _ = provenance_violations(new_set_rev, src, repo)
        except ProvenanceError as e:
            print(f"[print-lock] --new-set-rev {new_set_rev}: {e}")
            return 2
        if problems:
            for pr in problems:
                print(f"[print-lock] {pr}")
            print(f"[print-lock] REFUSED: HEAD is not the declaration set of --new-set-rev {new_set_rev}")
            return 1
        print(f"[print-lock] NEW SET revision {new_set_rev} (owner approval): HEAD matches it; record SET_REV below")
        print(f'SET_REV = "{new_set_rev}"')
    print("LOCK = {")
    for k, v in t.items():
        print(f'    "{k}": "{v}",')
    print("}\nDEF_LOCK = {")
    for k, v in d.items():
        print(f'    "{k}": "{v}",')
    print("}\nKERNEL_LOCK = {")
    for k, v in locked_now.items():
        print(f'    "{k}": "{v}",')
    print("}\nMD_LOCK = {")
    for k, v in md_sections(md_now).items():
        print(f'    {k!r}: "{v}",')
    print("}")
    print(f"# counts: {counts}")
    return 0


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description="STATEMENT + DEFINITION + KERNEL LOCK for ExcPropagation.lean (A.5)",
                                 allow_abbrev=False)  # no prefix matching: `--statements` is NOT `--statements-at`
    ap.add_argument("--quick", action="store_true", help="0a+0b+0c (import mode) + the cheap drills; no kernel drills")
    ap.add_argument("--print-lock", action="store_true", help="re-record the three lock tables (owner approval only)")
    ap.add_argument("--drill", metavar="NAME|all", help="run a drill explicitly (exit 1 = caught, as required)")
    ap.add_argument("--statements-at", metavar="REV", dest="statements_at",
                    help=f"provenance: every SET declaration of REV must be hash-identical in HEAD (release: {SET_REV})")
    ap.add_argument("--repo", metavar="PATH", help="the repository the provenance `git show` reads (default: this checkout)")
    ap.add_argument("--provenance-only", action="store_true", dest="provenance_only",
                    help="run ONLY the provenance layer (the no-history drill; never a gate line)")
    ap.add_argument("--new-set-rev", metavar="REV", dest="new_set_rev",
                    help="with --print-lock: the owner-approved NEW SET revision (unfreezes the SET subset of KERNEL_LOCK)")
    args = ap.parse_args()  # an unknown argument exits 2 here: a typo can never report GREEN
    for flag, val in (("--statements-at", args.statements_at), ("--repo", args.repo), ("--new-set-rev", args.new_set_rev)):
        if val is not None and not val.strip():
            ap.error(f"{flag} needs a non-empty value (an empty one would silently skip the check)")  # exit 2
    if args.provenance_only and not args.statements_at:
        ap.error("--provenance-only needs --statements-at REV")
    if args.provenance_only and os.environ.get(DRILL_ENV) != "no-history":
        ap.error(f"--provenance-only is DRILL-ONLY (the no-history drill sets {DRILL_ENV}=no-history): it skips the "
                 f"lock layers, so a gate line must never carry it (#590)")  # exit 2: never GREEN
    if args.new_set_rev and not args.print_lock:
        ap.error("--new-set-rev is only meaningful with --print-lock")
    if args.print_lock:
        return print_lock(args.new_set_rev, args.repo)
    if args.drill:
        name = args.drill
        known = [d["name"] for d in LOCK_DRILLS] + [d["name"] for d in MD_DRILLS] + [d["name"] for d in PROVENANCE_DRILLS] + [
            "bogus-rev", "unknown-flag", "no-history", "print-lock-set-frozen"]
        if name != "all" and name not in known:
            raise SystemExit(f"unknown --drill {name!r} (choose from {known} | all)")
        src = open(LEAN_FILE, encoding="utf-8").read()
        rc = 0
        for d in LOCK_DRILLS:
            if name not in ("all", d["name"]):
                continue
            ok, probs = run_drill_cheap(src, d)
            print(f"*** LOCK DRILL {d['name']} (text/grammar) *** caught={ok}")
            for p in probs[:8]:
                print("   ", p)
            if d["kernel"]:
                ok2, probs2 = run_drill_kernel(src, d)
                print(f"*** LOCK DRILL {d['name']} (kernel) *** caught={ok2}")
                for p in probs2[:8]:
                    print("   ", p)
                ok = ok and ok2
            rc = max(rc, 1 if ok else 2)  # 1 = the drill went RED as required; 2 = a drill was NOT caught
        with open(MD_FILE, encoding="utf-8") as f:
            md = f.read()
        for d in MD_DRILLS:
            if name not in ("all", d["name"]):
                continue
            ok, probs = run_drill_md(md, d)
            print(f"*** LOCK DRILL {d['name']} (doc) *** caught={ok}")
            for p in probs[:8]:
                print("   ", p)
            rc = max(rc, 1 if ok else 2)
        rev = args.statements_at or SET_REV
        for d in PROVENANCE_DRILLS:
            if name not in ("all", d["name"]):
                continue
            try:
                ok, probs = run_drill_provenance(src, d, rev, args.repo)
            except ProvenanceError as e:
                ok, probs = False, [str(e)]
            print(f"*** PROVENANCE DRILL {d['name']} (scratch copy vs {rev}) *** caught={ok}")
            for p in probs[:8]:
                print("   ", p)
            rc = max(rc, 1 if ok else 2)
        if name in ("all", "bogus-rev"):
            ok, why = run_control_bogus_rev(args.repo)
            print(f"*** PROVENANCE CONTROL bogus-rev *** caught={ok}: {why}")
            rc = max(rc, 1 if ok else 2)
        if name in ("all", "no-history"):
            dev_root = args.repo or os.path.dirname(HERE)
            ok, why = run_control_no_history(dev_root)
            print(f"*** PROVENANCE CONTROL no-history (r2 B1: squashed-tree mis-wiring) *** caught={ok}: {why}")
            rc = max(rc, 1 if ok else 2)
        if name in ("all", "print-lock-set-frozen"):
            try:
                ok, why = run_control_print_lock_frozen(args.repo)
            except ProvenanceError as e:
                ok, why = False, str(e)
            print(f"*** PRINT-LOCK CONTROL print-lock-set-frozen *** caught={ok}: {why}")
            rc = max(rc, 1 if ok else 2)
        if name in ("all", "unknown-flag"):
            ok, why = run_control_unknown_flag()
            print(f"*** PARSER CONTROL unknown-flag *** caught={ok}: {why}")
            rc = max(rc, 1 if ok else 2)
        return rc
    rc = 0 if args.provenance_only else check_lock(args.quick)
    if args.statements_at:
        src = open(LEAN_FILE, encoding="utf-8").read()
        rc = max(rc, check_provenance(args.statements_at, src, args.repo))
    return rc


if __name__ == "__main__":
    sys.exit(main())
