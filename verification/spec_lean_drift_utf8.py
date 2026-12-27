#!/usr/bin/env python3
"""Stage-3 DRIFT GATE + STATEMENT LOCK for verification/Utf8Deviation.lean — the sibling of
`spec_lean_drift.py` (same pattern: fresh `lake build`, generate a Lean harness
that EVALUATES the real Lean definitions, run it with `lake env lean`, diff against
the Python transliterations in `spec_validate_utf8find.py`).

Why a drift gate here (L9: never one binding alone). `spec_validate_utf8find.py`
binds the Python TRANSLITERATIONS of `utf8Bytes` / `utf8Decode` / `bytesFindSub` /
`cpOffset` / `utf8FindKernel` to CPython — exhaustively for the encoder and decoder.
That verdict is about the Lean models only if the transliterations ARE the Lean
definitions. This gate executes the Lean definitions themselves on the SAME inputs
and refuses any disagreement, so a synchronised Lean/Python edit cannot pass the
CPython leg alone.

Three layers:
  0. STATEMENT + DEFINITION + KERNEL LOCK (coding_guidelines §7 L2 / §1 H1; phase 2, 2026-10-08), in
     three sub-layers checked on every run:
     0a TEXT — every `theorem` of Utf8Deviation.lean — the 35 owner-approved statements, the review-added
     M12 stub AND the §3b proof infrastructure — has its statement text (from `theorem` to `:=`, whitespace-
     normalised) hashed into LOCK below, AND every `def`/`abbrev`/`structure`/`inductive`/
     `instance` has its WHOLE declaration (header + body, `--` comments stripped, whitespace-
     normalised) hashed into DEF_LOCK (both mirrored in UTF8_DEVIATION_STATEMENTS.md §8).
     WHY the definitions (B1 of the 2026-10-08 independent review): a headline such as
     `utf8FindKernel_faithful : FindFaithful utf8FindKernel` carries its meaning in the
     Prop-valued `def FindFaithful` (likewise `WidthLaw`, `RoundTrip`, `DecodeCanonical`,
     `Scalars`, `IsScalar`, and the executable models the hashes H1–H5 fold); a theorem-text
     lock alone stays GREEN when `FindFaithful` is weakened with `needle.length ≤ 1 →`, and
     the H1–H5 hashes never execute a Prop.
     0b GRAMMAR — a fail-closed allowlist of what may stand at column 0 (theorem/def/instance/#guard/
     #guard_msgs/#print/`set_option … in`, the exact import/namespace/open/end lines, comments). Anything
     else — `variable`, `include`, `omit`, `section`, `private`, `@[`, `attribute`, `notation`, `macro`,
     `local`, `noncomputable`, `protected`, a bare continuation line — is RED. 0b reads lines AT COLUMN 0
     ONLY: an indented line is not read by it (#564 N2), so 0c, not 0b, is the meaning lock.
     0c KERNEL — the ELABORATED kernel terms, emitted by Lean itself (`KERNEL_DUMP_LEAN`): the TYPE of
     every theorem, the TYPE and VALUE of every def/instance, and every generated constant (matcher,
     `_f`, `_aux`) they reach, hashed from a structural `Expr` serialisation into KERNEL_LOCK. WHY (B1
     class, r5 of the same review): 0a hashes TEXT, so meaning-bearing source OUTSIDE the hashed text —
     a column-0 `∨ 3 ≤ needle.length` after FindFaithful's body (V2), `variable (h : ∀ c : Int, c < 0x80)`
     + `include h in` before the headline (V3), a `private theorem` helper — weakens the approved headline
     with 0a GREEN and `lake env lean` exit 0. 0c hashes what the KERNEL sees, so it cannot be routed
     around by where the text sits. The rule for which constants are locked is stated at KERNEL_LOCK.
     A changed, removed or ADDED theorem, definition or locked kernel constant, or a column-0 line off
     the allowlist, is reported and the run is RED; re-record with --print-lock only after an owner approval.
     IN-RUN PAIRED CONTROLS of the lock (H4): on every run FIVE in-memory mutants of the source are
     checked (the file is never touched): the r4 trio (FindFaithful weakened, IsScalar widened, a
     utf8Bytes constant changed) MUST be CHANGED on 0a; V2 and V3 MUST be RED on 0b AND, independently,
     KERNEL CHANGED on 0c (each mutant is compiled standalone with the dump appended — 0a/0b are ignored
     for that verdict, so the kernel layer is shown to stand alone); and the UNMUTATED source compiled the
     same way MUST match KERNEL_LOCK (else a kernel-drill RED would prove nothing). Any miss →
     `PAIRED CONTROL FAILED`. `--drill NAME|all` runs them explicitly with per-layer verdicts (expected
     exit 1). `--kernel-diff <git-rev>` diffs the locked kernel set of the file at <rev> against HEAD
     (the provenance check against the approval commit 1edb349f, §8).
  A. PER-CASE diff (diagnosable): the 16 fixed witness pairs + a seeded sample of
     random pairs → `utf8Encode`, `bytesFindSub`, `u8FindSub`, `utf8FindConv`,
     `utf8FindFast true`, `utf8FindKernel`, `cpOffset` at every j, the round trip;
     plus `utf8Decode` on the §6 malformed witnesses, seeded random malformed byte
     strings and corrupted valid encodings; plus the M9 mutant's bytes.
  B. EXHAUSTIVE-DOMAIN HASHES (the structural binding): both sides fold the SAME
     polynomial hash (mod 2^61-1) over
       H1 utf8Bytes c AND utf8Encode [c]   for every scalar c (1,112,064) — N1: the encoder
                                          hash binds BOTH the per-scalar bytes and the
                                          list encoder's singleton behaviour
       H2 utf8Decode (utf8Bytes c)  for every scalar (the round trip, Lean-evaluated)
       H3 utf8Decode [a] / [a,b]    for every 1- and 2-byte sequence (65,792)
       H4 utf8Decode [a,b,c]        for every 3-byte sequence with lead E0..EF (1,048,576)
       H5 utf8Decode [a,b,c,d]      on the 4-byte grid (lead F0..FF × 256 × 10 × 10 = 409,600)
     and the hashes must agree. A transliteration that differs from the Lean at ANY
     scalar / byte sequence of these domains (e.g. a permutation at U+1234 typed into
     one side only) changes the hash.

Modes (owner decision 2026-10-08, Q9 option b):
  --quick   layers 0 + A + H1 only   — EVERY gate run (scripts/lean_gate.sh), ~2 min (layer 0c and its
                                       in-run kernel drills compile the module standalone 3× ≈ 70 s of it)
  (default) layers 0 + A + H1–H5     — release.sh Phase 6 on the scrubbed tree, ~3.5 min
  --no-exhaustive  layers 0 + A      — dev iteration only (not wired)

IN-RUN PAIRED NEGATIVE CONTROL (the anti-vacuity rule d′, every non-mutant run): the Python H1 is
re-folded with codex's L5 permuted encoder (U+1234 ↔ U+1235) and MUST differ from the
Lean H1; if it does not, `PAIRED CONTROL FAILED` is printed and the run is RED. The
explicit `--mutant-python permuted-encoder` drill (Python side only, Lean untouched)
remains for manual use and must report DRIFT on H1/H2 (and on the M9 per-case rows).

HONEST LIMIT (as spec_lean_drift.py): this catches DRIFT (Lean ≠ Python). A bug typed
into BOTH is caught only by the CPython differential (spec_validate_utf8find.py,
whose `--mutant permuted-pair` control shows that leg going RED). Together: Lean ==
Python (here, executed) and Python == CPython (there, exhaustive) ⇒ Lean == CPython.

Usage: python verification/spec_lean_drift_utf8.py [--quick | --no-exhaustive]
                                                   [--mutant-python NAME] [--print-lock]
                                                   [--drill weaken-findfaithful|widen-isscalar|utf8bytes-constant
                                                           |v2-col0-continuation|v3-include-vacuous-hyp|all]
                                                   [--lock-only] [--kernel-diff <git-rev>]
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import spec_validate_utf8find as M  # noqa: E402  (the transliterations; NOT mutated here)

HERE = os.path.dirname(os.path.abspath(__file__))
LEAN_FILE = os.path.join(HERE, "Utf8Deviation.lean")
SEED = 20261008
P = (1 << 61) - 1


# --- layer 0: the statement lock (L2) -----------------------------------------
# THREE sub-layers, cheapest first; each is checked on every run and each has its own drills:
#   0a TEXT lock      — `LOCK` (theorem text to `:=`) + `DEF_LOCK` (whole def/instance declaration).
#   0b GRAMMAR gate   — a fail-closed ALLOWLIST of what may stand at column 0 of the file (below).
#   0c KERNEL lock    — `KERNEL_LOCK`: the ELABORATED kernel terms (type of every theorem, type AND
#                       value of every def/instance, plus every generated constant they reach), hashed
#                       from a structural `Expr` serialisation emitted by Lean itself. This is the layer
#                       that hashes MEANING: 0a hashes TEXT, and meaning-bearing source OUTSIDE the hashed
#                       text (a column-0 continuation line after a def's body; `variable`+`include in`
#                       before a theorem; a `private theorem` the `^theorem` extractor never sees) weakens
#                       the approved headline with 0a GREEN. 0c sees the kernel's view, so it cannot be
#                       routed around by WHERE the text sits (B1 class, independent review 2026-10-08 r5).
# sha256(whitespace-normalised statement text from `theorem` to the first `:=`)[:16], per theorem.
# APPROVED 2026-10-08 (owner; headline 8 + 16 + 19; should-fixes N1–N5/Q3/Q7/Q8 applied in r3).
# Mirrored in UTF8_DEVIATION_STATEMENTS.md §8. Re-record ONLY after an owner approval:
#   py -3.14 verification/spec_lean_drift_utf8.py --print-lock
LOCK: dict[str, str] = {
    "land_3F": "4e0f913851f5bcf6",
    "land_1F": "978bbf1a9ff4bf74",
    "land_0F": "4ffb3328614b5406",
    "land_07": "d465ceafe6858c15",
    "or_eq_add": "40b1292e84044423",
    "assemble2": "24660a9f84071c06",
    "assemble3": "9e61b10932d6f06c",
    "assemble4": "0f7ce2708aee7f09",
    "inByteRange_eq_true": "031332525fac5827",
    "inByteRange_eq_false": "e2342acaac60e7d3",
    "isScalar_natCast": "fd19a64ace1b6468",
    "isScalar_of_bounds": "e164086ab0f51c49",
    "scalars_cons": "0e197c22a4602883",
    "scalars_of_cons": "60aa75e8bdf03846",
    "scalars_take": "ae33a943f2715e07",
    "utf8Units_pos": "f4c9bc18a557a73b",
    "utf8Units_ge_two": "b80276af324fea99",
    "utf8Bytes_length": "a02db2b60aca0e52",
    "utf8Encode_append": "158f5aa3a6767857",
    "utf8Bytes_natCast_2": "704b350f6e2e612e",
    "utf8Bytes_natCast_3": "f5444f5826a5abe5",
    "utf8Bytes_natCast_4": "cce08956a90e4211",
    "utf8Bytes_shape": "01750e51d775d78f",
    "countP_notCont_cont": "e47a1acc53a825a5",
    "countP_notCont_utf8Bytes": "934083045f2d658a",
    "countP_notCont_utf8Encode": "5f53bec86cc95814",
    "ascii_of_encode_ascii": "a2d48f259c017834",
    "utf8Excess_pos": "205f9c48e5b18acf",
    "sumWidth_utf8Units": "43c6c3911eaf98b4",
    "leadStart_utf8Encode": "d1cb6cc29a34a093",
    "bytesFindSub_nil_needle": "ee88f169bc49ddfc",
    "bytesFindSub_cons_cont": "17b8fa6ac55cbcd9",
    "bytesFindSub_cont_prefix": "01dd4d9137a9e435",
    "bytesFindSub_bytes_append": "f0af7e52f6b4ebc4",
    "utf8Decode_bytes_append": "7e668679edefbc81",
    "utf8Decode_encode_append": "736336566a11b2e9",
    "bytes3_of_cols": "82bea0ecfa86a535",
    "bytes4_of_cols": "1b8200b7f5dc6f3f",
    "utf8Decode_canonical": "0d51f7a140e2ea25",
    "isPrefixOf_encode": "1b2d7cec013303a3",
    "u8FindSub_eq_smFindSub_map_aux": "a8b8dd7e2f80c043",
    "utf8Len_eq_length_add_excess": "e4cb582410939cf1",
    "utf8Encode_length": "88b293d8148d2ffa",
    "utf8Encode_prefix_determinism": "0c7d8d89351e12b0",
    "cpOffset_utf8Len_take": "e7e539bcc0a4cfd0",
    "u8FindSub_eq_smFindSub_add_excess": "af027139360628b9",
    "u8FindSub_eq_smFindSub_map": "ce59fd7b326fe7b7",
    "bytesFindSub_utf8Encode": "54997348220d11d9",
    "utf8ByteOffset_eq_smFindSub_add_excess": "c0857d683757cc55",
    "widthLaw_utf8Units": "bdb363596c8c9522",
    "smFindSub_ne_utf8Byte_nonascii": "1f2313f81ec7ba50",
    "utf8ByteOffset_gt_of_nonascii": "4d59e3f85465d326",
    "utf8FindConv_faithful": "90d50e4b2ebba67d",
    "u8FindSub_eq_smFindSub_ascii": "f04cbaae4b278a3f",
    "cpOffset_ascii": "f6e03d8396c7e6df",
    "utf8Find_ascii_fast_path": "faea045e6214c2bb",
    "utf8FindKernel_faithful": "b182d068586a3008",
    "utf8Decode_utf8Encode": "1a74e42e0d85e202",
    "roundTrip_utf8Encode": "a9718a43fe3fde33",
    "utf8Decode_eq_some_iff": "6f23f43103e0c306",
    "utf8Encode_injective": "beeb3b09ec67f119",
    "utf8Decode_nonneg": "d2aeec323be13270",
    "decodeCanonical_utf8Decode": "6e112831f58245d7",
    "isCont_eq_inByteRange": "6471bacfbb1ec19f",
    "isCont_eq_mask": "f87b9831debed4ce",
    "utf8ByteIndex_stub_fails": "e427076738ee6d12",
    "lyingFlag_stub_fails": "7aaa297ad0d2b144",
    "utf16Offset_stub_fails": "1c6e8823fdc0e64a",
    "contCount_stub_fails": "f34c912608a0c0d6",
    "utf8ByteIndex_longNeedle_stub_fails": "ffa865040a63289f",
    "utf16Width_stub_fails": "1bf0bfe4d1a09e40",
    "unitWidth_stub_fails": "1f397622ab0dae8c",
    "width3Boundary_stub_fails": "cce64da8b97d432a",
    "width4Boundary_stub_fails": "02f50d55e2abb534",
    "permutedEncoder_stub_fails": "9bd6c911f022125d",
    "overlongAccepting_stub_fails": "5764265cbb550a60",
    "surrogateAccepting_stub_fails": "fb79b0c71df3bc66",
}
# sha256(whitespace-normalised, `--`-comment-stripped WHOLE declaration)[:16], per def/instance.
# RECORDED 2026-10-08 (B1 fix): the 27 definitions of the approval commit 1edb349f are byte-for-byte
# unchanged there (verified by diffing the extractor's output against that commit before recording);
# the 4 others are the r3-approved additions DecodeCanonical / LeadStart / utf8DecodeOverlong /
# utf8DecodeSurrogate (Q8). Mirrored in UTF8_DEVIATION_STATEMENTS.md §8 (rows D1–D31).
DEF_LOCK: dict[str, str] = {
    "IsScalar": "db6948a6d0d3a665",
    "instance (c : Int) : Decidable (IsScalar c)": "9851dc15989f7590",
    "Scalars": "0019618259143dd8",
    "instance (cps : List Int) : Decidable (Scalars cps)": "3f4b35a3d0981f2e",
    "utf8Units": "6eac1855e2bbef4f",
    "utf8Bytes": "502f46890f58cf77",
    "utf8Encode": "d7c188c8434d9182",
    "utf8Len": "b7424628e1fabcd1",
    "utf8Excess": "c8c5dd747a2e1f9b",
    "sumWidth": "28e212535ee065e7",
    "isCont": "2fbc1afbe2c6b268",
    "cpOffset": "edaf30864e7d5c58",
    "inByteRange": "1cfee972d18a3045",
    "utf8Decode": "1e8a8da9a42a3dc0",
    "utf8DecodeU8": "b1c427d5ca8c6de8",
    "bytesFindSub": "a4f1bcbbf7316140",
    "u8FindSub": "cd3b610a62886e57",
    "utf8FindFast": "caf9d0a680b1b2ad",
    "utf8FindConv": "0d2001b5cfbd7828",
    "utf8FindKernel": "158917d20bd9461c",
    "WidthLaw": "66a4f62eab38bf1e",
    "FindFaithful": "cc6b1036a2612f78",
    "RoundTrip": "085797f4ce0f6b0c",
    "DecodeCanonical": "1852b0716e3a0e78",
    "LeadStart": "e311523e2b294d40",
    "utf8UnitsBad3": "ca71a4d6ad82b95a",
    "utf8UnitsNo4": "501e8420f87f5ce1",
    "perm1234": "c56fba8596ef8ef9",
    "permutedEncode": "4a5392062bb093f2",
    "utf8DecodeOverlong": "98a415fab03af638",
    "utf8DecodeSurrogate": "da0e640ad9a4fa34",
}
# --- 0c: the KERNEL lock -------------------------------------------------------------------
# WHAT IS HASHED. Lean (the `KERNEL_DUMP_LEAN` meta command below, run with `lake env lean`) walks
# `env.constants` and emits, for EVERY constant whose user-facing name lies under `Utf8Deviation.`
# (private names are unwrapped with `privateToUserName?`, so a `private` declaration is as visible as a
# public one): its kind, universe parameters, its TYPE and — for a def/opaque — its VALUE, each as the
# structural `repr` of the kernel `Expr` with binder names and `mdata` erased (alpha-renaming and
# hygiene renumbering are not meaning; binder INFO, literals, constants, levels and structure are).
# Python hashes `kind\nlevelParams\ntype\nvalue` (whitespace-collapsed) to sha256[:16] per constant.
# THE RULE (deterministic, stated once): a module constant is
#   USER-VISIBLE  if its user name has exactly one component below `Utf8Deviation` (`Utf8Deviation.X`), or
#                 if any later component is NOT a generated component (`GENERATED_COMPONENT_RE`);
#   GENERATED     otherwise (`X.match_N`, `X._f`, `X._sunfold`, `X._unsafe_rec`, `X._sparseCasesOn_N`,
#                 `X._aux_N`, `X.match_N.splitter`, `X._proof_N_M`, `X._simp_N_M`, `X.eq_N`, `X.eq_def`,
#                 `X.induct`, `….else_eq`).
# LOCKED = every USER-VISIBLE constant (CHANGED / REMOVED / ADDED → RED) ∪ every GENERATED constant
# REACHABLE from a user-visible constant's type or def-value through module constants (its matchers and
# compiled bodies — the kernel-level meaning of `utf8Decode` IS `utf8Decode.match_1`'s body, which a
# pattern-literal edit can change while the def's own value Expr stays put). A theorem contributes its
# TYPE only (proofs are free, L2). EXEMPT = GENERATED constants reachable from no user-visible
# type/value: proof plumbing (`_proof_`/`_simp_` auxiliaries of theorems, on-demand equation lemmas,
# `split`-generated splitters, `_unsafe_rec` compiled twins). They are exempt because they carry no
# meaning beyond a LOCKED parent and they appear/disappear with PROOF edits, which must stay free.
# Imported constants (`PythExpandVerify.smFindSub`, …) are outside this module and are NOT locked here: this
# lock pins only the REFERENCE to them (name + levels). Their definitions are checked by that module's own
# gate (`spec_lean_drift.py`), a BEHAVIOURAL differential of the Lean defs against their Python
# transliterations, not a kernel-term lock (#564 N5).
# Re-record ONLY after an owner approval (`--print-lock`); `--kernel-diff <rev>` diffs the dump of the
# file at a git revision against HEAD's (used for the 1edb349f provenance check, §8).
GENERATED_COMPONENT_RE = re.compile(r"^(_.*|match_\d.*|eq_\d+|eq_def|eq_unfold|induct|splitter|else_eq)$")
MODULE_NS = "Utf8Deviation"
KERNEL_LOCK: dict[str, str] = {
    "Utf8Deviation.DecodeCanonical": "cda6b84c2d9f3db5",
    "Utf8Deviation.FindFaithful": "9d1009c7bb0e7939",
    "Utf8Deviation.IsScalar": "b8146e178f8ea517",
    "Utf8Deviation.LeadStart": "95fb507002851b14",
    "Utf8Deviation.RoundTrip": "43c0d82111a09795",
    "Utf8Deviation.Scalars": "4798f05c6d6cb4ea",
    "Utf8Deviation.WidthLaw": "a2d5eaf2415456a2",
    "Utf8Deviation.ascii_of_encode_ascii": "4eaa3895998ada94",
    "Utf8Deviation.assemble2": "dd58e18bc85c710e",
    "Utf8Deviation.assemble3": "d8162d8651e7c012",
    "Utf8Deviation.assemble4": "3d5251b63f169e1e",
    "Utf8Deviation.bytes3_of_cols": "7eec22f4c68f1d6e",
    "Utf8Deviation.bytes4_of_cols": "0a07064419813a4e",
    "Utf8Deviation.bytesFindSub": "a7b418676bf7522f",
    "Utf8Deviation.bytesFindSub._f": "2d7223023b79500a",
    "Utf8Deviation.bytesFindSub.match_1": "f7f9b56570eed7f3",
    "Utf8Deviation.bytesFindSub_bytes_append": "6811cae9362a46e1",
    "Utf8Deviation.bytesFindSub_cons_cont": "89def81c30815ae4",
    "Utf8Deviation.bytesFindSub_cont_prefix": "26155988782fe88c",
    "Utf8Deviation.bytesFindSub_nil_needle": "a756307170e98e7c",
    "Utf8Deviation.bytesFindSub_utf8Encode": "3fb3c8674eb8a373",
    "Utf8Deviation.contCount_stub_fails": "6104239d98c2936b",
    "Utf8Deviation.countP_notCont_cont": "ba9bfa2258b9f6c3",
    "Utf8Deviation.countP_notCont_utf8Bytes": "0772140e5c0025b7",
    "Utf8Deviation.countP_notCont_utf8Encode": "a260c3866678252b",
    "Utf8Deviation.cpOffset": "98579df51e5b081d",
    "Utf8Deviation.cpOffset_ascii": "6721243ec718e3ff",
    "Utf8Deviation.cpOffset_utf8Len_take": "0ae13376556dbccf",
    "Utf8Deviation.decodeCanonical_utf8Decode": "e8fff0d74965f749",
    "Utf8Deviation.inByteRange": "ca5795ce5697fc23",
    "Utf8Deviation.inByteRange_eq_false": "77128728ca08a7b2",
    "Utf8Deviation.inByteRange_eq_true": "2a79282ed2db4adf",
    "Utf8Deviation.instDecidableIsScalar": "67bf7ecad22888a0",
    "Utf8Deviation.instDecidableIsScalar._aux_1": "f8a07a03afee3c5f",
    "Utf8Deviation.instDecidableScalars": "95db652032e2ea02",
    "Utf8Deviation.instDecidableScalars._aux_1": "8a7ff420b78f53d7",
    "Utf8Deviation.isCont": "ca34c95f585a407e",
    "Utf8Deviation.isCont_eq_inByteRange": "13fe1b80186146f0",
    "Utf8Deviation.isCont_eq_mask": "fbf03d93412ba93c",
    "Utf8Deviation.isPrefixOf_encode": "74f5ddc359fb2771",
    "Utf8Deviation.isScalar_natCast": "b29dd6621c7df279",
    "Utf8Deviation.isScalar_of_bounds": "e2e8c82c50a2f2a2",
    "Utf8Deviation.land_07": "76c71b603eecd777",
    "Utf8Deviation.land_0F": "772ef30c2048fe0f",
    "Utf8Deviation.land_1F": "abc3bc1a650024cd",
    "Utf8Deviation.land_3F": "a2f5368553d91139",
    "Utf8Deviation.leadStart_utf8Encode": "e450380c0e549c00",
    "Utf8Deviation.lyingFlag_stub_fails": "8da43e8cc754cd9d",
    "Utf8Deviation.or_eq_add": "bd1d2ab02b9bd06a",
    "Utf8Deviation.overlongAccepting_stub_fails": "99ce6537c934a4f0",
    "Utf8Deviation.perm1234": "3438ed0c5d8fd1b1",
    "Utf8Deviation.permutedEncode": "9689c9700031ddf0",
    "Utf8Deviation.permutedEncoder_stub_fails": "27aac377899f2ded",
    "Utf8Deviation.roundTrip_utf8Encode": "5b068d377dffc569",
    "Utf8Deviation.scalars_cons": "4b711048ae60a4eb",
    "Utf8Deviation.scalars_of_cons": "9bb366b96a3be64c",
    "Utf8Deviation.scalars_take": "7842b1df77eff3de",
    "Utf8Deviation.smFindSub_ne_utf8Byte_nonascii": "8640722be02a251a",
    "Utf8Deviation.sumWidth": "dfef6b6870946863",
    "Utf8Deviation.sumWidth._f": "81ca2a20d7bb420b",
    "Utf8Deviation.sumWidth_utf8Units": "017baf9ff80e17b5",
    "Utf8Deviation.surrogateAccepting_stub_fails": "10100744bbca060e",
    "Utf8Deviation.u8FindSub": "f41e66075eeed85b",
    "Utf8Deviation.u8FindSub._f": "7392d1fe2ee14c84",
    "Utf8Deviation.u8FindSub.match_1": "1f8fdb8345086ab3",
    "Utf8Deviation.u8FindSub_eq_smFindSub_add_excess": "4705d3604a834c1e",
    "Utf8Deviation.u8FindSub_eq_smFindSub_ascii": "95ea5ef217a01dee",
    "Utf8Deviation.u8FindSub_eq_smFindSub_map": "d11ddb53584dc35a",
    "Utf8Deviation.u8FindSub_eq_smFindSub_map_aux": "d11ddb53584dc35a",
    "Utf8Deviation.unitWidth_stub_fails": "15b8e4e4e8d0148b",
    "Utf8Deviation.utf16Offset_stub_fails": "8760f89dfc6763a0",
    "Utf8Deviation.utf16Width_stub_fails": "ed1546dc60fd8c95",
    "Utf8Deviation.utf8ByteIndex_longNeedle_stub_fails": "9c3cbe41c24a145c",
    "Utf8Deviation.utf8ByteIndex_stub_fails": "9c3cbe41c24a145c",
    "Utf8Deviation.utf8ByteOffset_eq_smFindSub_add_excess": "234c0a8cb6aff6fa",
    "Utf8Deviation.utf8ByteOffset_gt_of_nonascii": "5b310b56c85b1c7a",
    "Utf8Deviation.utf8Bytes": "0c00aba3293d4435",
    "Utf8Deviation.utf8Bytes_length": "3ab4c6b33635c4df",
    "Utf8Deviation.utf8Bytes_natCast_2": "4dbf962593d23e7c",
    "Utf8Deviation.utf8Bytes_natCast_3": "106f6d433d78f053",
    "Utf8Deviation.utf8Bytes_natCast_4": "4a5deb3f2449ca0a",
    "Utf8Deviation.utf8Bytes_shape": "0f5069fea6b28060",
    "Utf8Deviation.utf8Decode": "5108ec7eae1d8ea7",
    "Utf8Deviation.utf8Decode._f": "38d99ec12663edf5",
    "Utf8Deviation.utf8Decode._sparseCasesOn_3": "d74e7fa05aca7de3",
    "Utf8Deviation.utf8Decode.match_1": "9c2ed88e93dab0fa",
    "Utf8Deviation.utf8Decode.match_3": "5c0a195778694ab7",
    "Utf8Deviation.utf8Decode.match_6": "3b83502812cb9984",
    "Utf8Deviation.utf8Decode.match_8": "fc800be04e444ebf",
    "Utf8Deviation.utf8DecodeOverlong": "66f1d1e8ca9f2927",
    "Utf8Deviation.utf8DecodeOverlong._f": "c54a6261fe101f37",
    "Utf8Deviation.utf8DecodeSurrogate": "a067a38709b13973",
    "Utf8Deviation.utf8DecodeSurrogate._f": "8c5a49bd877d7a9b",
    "Utf8Deviation.utf8DecodeU8": "8d2d81b3ea631bf0",
    "Utf8Deviation.utf8Decode_bytes_append": "ccfa7ae3fc30e84e",
    "Utf8Deviation.utf8Decode_canonical": "aabcaa538bf6eaad",
    "Utf8Deviation.utf8Decode_encode_append": "8b8e2fa4584773c0",
    "Utf8Deviation.utf8Decode_eq_some_iff": "75f6e3ba4efd5bff",
    "Utf8Deviation.utf8Decode_nonneg": "89bacd903b6fdbfd",
    "Utf8Deviation.utf8Decode_utf8Encode": "9016cbdbb0248145",
    "Utf8Deviation.utf8Encode": "4d6c90dab1b4299c",
    "Utf8Deviation.utf8Encode._f": "eff9d6a549520e4a",
    "Utf8Deviation.utf8Encode.match_1": "be93a5eae71c68fc",
    "Utf8Deviation.utf8Encode_append": "17283348736c80e1",
    "Utf8Deviation.utf8Encode_injective": "500004b20ffb49cc",
    "Utf8Deviation.utf8Encode_length": "47eee790e2efc881",
    "Utf8Deviation.utf8Encode_prefix_determinism": "a9317589fc18a64e",
    "Utf8Deviation.utf8Excess": "a4ea47d494216cc2",
    "Utf8Deviation.utf8Excess._f": "b9718c89c976f618",
    "Utf8Deviation.utf8Excess_pos": "c539d8f95696a1ac",
    "Utf8Deviation.utf8FindConv": "2a6cd2d7b0e7b520",
    "Utf8Deviation.utf8FindConv_faithful": "2357dd64dd8cc515",
    "Utf8Deviation.utf8FindFast": "be9abd4acfb0363e",
    "Utf8Deviation.utf8FindKernel": "d8fc6b2f595c8ea0",
    "Utf8Deviation.utf8FindKernel_faithful": "8132a235fe17d3c2",
    "Utf8Deviation.utf8Find_ascii_fast_path": "fe83b60b81195d4a",
    "Utf8Deviation.utf8Len": "3e54ac511cf15d67",
    "Utf8Deviation.utf8Len._f": "6a138aa625f40e33",
    "Utf8Deviation.utf8Len_eq_length_add_excess": "cf63550c09b9ca65",
    "Utf8Deviation.utf8Units": "50de26545b010237",
    "Utf8Deviation.utf8UnitsBad3": "d133a05bbda64cc5",
    "Utf8Deviation.utf8UnitsNo4": "62ecee6e22f41b27",
    "Utf8Deviation.utf8Units_ge_two": "73af58c699fcb201",
    "Utf8Deviation.utf8Units_pos": "8efe27de3dfad4d4",
    "Utf8Deviation.width3Boundary_stub_fails": "6eb668fad3e31540",
    "Utf8Deviation.width4Boundary_stub_fails": "6072e9c9dcbf052a",
    "Utf8Deviation.widthLaw_utf8Units": "5b4673b473468340",
}

KERNEL_DUMP_LEAN = r"""
namespace KLockDump
open Lean
/-- Binder names and `mdata` are not meaning (alpha-renaming, hygiene renumbering): erase them so the
    hash is stable under a proof edit elsewhere in the file. Everything else is kept verbatim. -/
partial def erase : Expr → Expr
  | .forallE _ t b bi => .forallE .anonymous (erase t) (erase b) bi
  | .lam _ t b bi => .lam .anonymous (erase t) (erase b) bi
  | .letE _ t v b nd => .letE .anonymous (erase t) (erase v) (erase b) nd
  | .app f a => .app (erase f) (erase a)
  | .mdata _ e => erase e
  | .proj s i e => .proj s i (erase e)
  | e => e
def fmt (e : Expr) : String := (repr (erase e)).pretty 1000000000
def userOf (n : Name) : Name := (privateToUserName? n).getD n
def inMod (n : Name) : Bool := (`Utf8Deviation).isPrefixOf (userOf n) && userOf n != `Utf8Deviation
def kindOf : ConstantInfo → String
  | .thmInfo _ => "thm" | .defnInfo _ => "def" | .opaqueInfo _ => "opaque" | .axiomInfo _ => "axiom"
  | .inductInfo _ => "ind" | .ctorInfo _ => "ctor" | .recInfo _ => "rec" | .quotInfo _ => "quot"
def valueOf : ConstantInfo → Option Expr
  | .defnInfo d => some d.value | .opaqueInfo o => some o.value | _ => none
end KLockDump
open Lean KLockDump in
#eval show CoreM Unit from do
  let env ← getEnv
  let mut rows : Array (String × String) := #[]
  for (nm, ci) in env.constants.toList do
    if inMod nm then
      let val := match valueOf ci with | some v => fmt v | none => ""
      let valRefs : Array Name := match valueOf ci with | some v => v.getUsedConstants | none => #[]
      let refs := ((ci.type.getUsedConstants ++ valRefs).filter inMod).map (fun n => (userOf n).toString)
      let refs := (refs.qsort (· < ·)).toList.eraseDups
      rows := rows.push ((userOf nm).toString,
        s!"{kindOf ci}\t{repr ci.levelParams}\t{fmt ci.type}\t{val}\t{String.intercalate "," refs}")
  let sorted := rows.qsort (fun a b => a.1 < b.1)
  for (n, r) in sorted do
    IO.println s!"KLOCK\t{n}\t{r}"
  IO.println s!"KLOCK_END\t{sorted.size}"
"""


def kernel_dump(src: str | None) -> tuple[dict[str, tuple[str, str, list[str]]] | None, str]:
    """Run the Lean dump. `src is None` → IMPORT mode (`import Utf8Deviation`, the built .olean; the real
    lock). Otherwise STANDALONE mode: `src` (the real file or an in-memory mutant) is compiled as a module
    of its own with the dump appended, so a drill or a provenance check elaborates exactly the text it is
    given. Returns ({user_name: (kind, hash, refs)}, log); None on a compile failure."""
    if src is None:
        text = "import Lean\nimport Utf8Deviation\n" + KERNEL_DUMP_LEAN
        tmp = os.path.join(HERE, "_klock_gen_utf8.lean")
    else:
        head = "import PythExpandVerify\n"
        if src.count(head) != 1:
            return None, "standalone dump: the source does not start with the one expected import line"
        text = src.replace(head, head + "import Lean\n", 1) + "\n" + KERNEL_DUMP_LEAN
        tmp = os.path.join(HERE, "_klock_drill_utf8.lean")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    try:
        proc = subprocess.run(["lake", "env", "lean", os.path.basename(tmp)], cwd=HERE,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    finally:
        try:
            os.remove(tmp)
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
            h = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
            out[name] = (kind, h, [r for r in refs.split(",") if r])
        elif ln.startswith("KLOCK_END\t"):
            end = int(ln.split("\t")[1])
    if end is None or end != len(out):
        return None, f"dump truncated: footer says {end}, parsed {len(out)} rows"
    return out, proc.stdout[-800:] if not out else ""


def is_user_visible(name: str) -> bool:
    comps = name.split(".")
    if comps[0] != MODULE_NS or len(comps) < 2:
        return True  # not under the namespace at all: never silently exempt
    return len(comps) == 2 or not all(GENERATED_COMPONENT_RE.match(c) for c in comps[2:])


def kernel_locked_set(dump: dict[str, tuple[str, str, list[str]]]) -> tuple[dict[str, str], dict[str, int]]:
    """Apply THE RULE: locked = user-visible ∪ reachable-generated. Returns ({name: hash}, counts)."""
    user = {n for n in dump if is_user_visible(n)}
    reach: set[str] = set()
    stack = list(user)
    while stack:
        n = stack.pop()
        for r in dump[n][2] if n in dump else ():
            if r in dump and r not in user and r not in reach:
                reach.add(r)
                stack.append(r)
    locked = {n: dump[n][1] for n in sorted(user | reach)}
    counts = {"constants": len(dump), "user_visible": len(user), "reachable_generated": len(reach),
              "exempt": len(dump) - len(locked),
              "theorems": sum(1 for n in user if dump[n][0] == "thm"),
              "defs": sum(1 for n in user if dump[n][0] != "thm")}
    return locked, counts


def kernel_violations(locked_now: dict[str, str], dump: dict[str, tuple[str, str, list[str]]]) -> list[str]:
    problems: list[str] = []
    if not KERNEL_LOCK:
        problems.append("KERNEL_LOCK is EMPTY -- record it with --print-lock after the owner's approval")
    for name, h in KERNEL_LOCK.items():
        if name not in locked_now:
            problems.append(f"KERNEL REMOVED: {name} (locked {h}) is no longer a constant of the module")
        elif locked_now[name] != h:
            kind = dump[name][0]
            problems.append(f"KERNEL CHANGED: {name} ({kind}): kernel hash {locked_now[name]} != locked {h}"
                            + (" -- the THEOREM'S TYPE changed" if kind == "thm" else " -- type or VALUE changed"))
    for name in locked_now:
        if name not in KERNEL_LOCK:
            problems.append(f"KERNEL ADDED: {name} ({dump[name][0]}, {locked_now[name]}) is not in the kernel lock")
    return problems


# --- 0b: the top-level GRAMMAR allowlist ----------------------------------------------------
# Fail-closed: after comments/docstrings are blanked, every non-blank column-0 line must match one of
# these. Anything else — `variable`, `include`, `omit`, `section`, `private`, `protected`, `@[`,
# `attribute`, `notation`, `macro`, `local`, `noncomputable`, `abbrev`/`structure`/`inductive` (not used
# here; add with an approval), `example`, `#eval`/`#check`, a bare continuation line — is RED. Names must
# be plain (no `.`), so every user constant is `Utf8Deviation.<name>` and THE RULE above is exact.
NAME = r"[A-Za-z0-9_']+"
GRAMMAR_ALLOW: list[re.Pattern[str]] = [re.compile(p) for p in (
    r"^import PythExpandVerify$",
    r"^namespace Utf8Deviation$",
    r"^open PythExpandVerify$",
    r"^end Utf8Deviation$",
    rf"^theorem {NAME}(\s|[(\[{{:⦃]|$)",
    rf"^def {NAME}(\s|[(\[{{:⦃]|$)",
    rf"^instance( {NAME})?\s*[(:\[{{⦃]",
    r"^#guard \S",
    rf"^#guard_msgs in #print axioms {NAME}$",
    rf"^#print axioms {NAME}$",
    r"^set_option [A-Za-z.]+ \S+ in$",
)]


def strip_comments(src: str) -> str:
    """Blank out `--` line comments and (nested) `/- … -/` block comments — docstrings included —
    preserving every newline and every non-comment character position, so column 0 is unchanged.
    String literals outside comments are skipped so a `--` inside one is not a comment."""
    out = list(src)
    i, n, depth = 0, len(src), 0
    while i < n:
        c = src[i]
        two = src[i:i + 2]
        if depth > 0:
            if two == "/-":
                depth += 1; out[i] = out[i + 1] = " "; i += 2; continue
            if two == "-/":
                depth -= 1; out[i] = out[i + 1] = " "; i += 2; continue
            if c != "\n":
                out[i] = " "
            i += 1
            continue
        if two == "/-":
            depth = 1; out[i] = out[i + 1] = " "; i += 2; continue
        if two == "--":
            while i < n and src[i] != "\n":
                out[i] = " "; i += 1
            continue
        if c == '"':
            i += 1
            while i < n and src[i] != '"':
                i += 2 if src[i] == "\\" else 1
            i += 1
            continue
        i += 1
    return "".join(out)


def grammar_violations(src: str) -> list[str]:
    problems: list[str] = []
    for no, line in enumerate(strip_comments(src).splitlines(), 1):
        if not line.strip() or line[0] in " \t":
            continue
        if not any(p.match(line) for p in GRAMMAR_ALLOW):
            problems.append(f"GRAMMAR: line {no}: column-0 text outside the allowlist: {line.strip()[:90]!r}")
    return problems


def extract_statements(src: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in re.finditer(r"^theorem ([A-Za-z0-9_']+)", src, re.M):
        name = m.group(1)
        end = src.index(":=", m.start())
        norm = " ".join(src[m.start():end].split())
        out[name] = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
    return out


DEF_KW = r"(?:def|abbrev|structure|inductive|instance)"


def extract_definitions(src: str) -> dict[str, str]:
    """Every column-0 `def`/`abbrev`/`structure`/`inductive`/`instance`: the WHOLE declaration
    (header AND body — the text up to the next column-0 non-blank line), `--` line comments
    stripped, whitespace-normalised, sha256[:16]. Keyed by the declared name (a named `instance`, with or
    without a `(priority := ..)` group, by its name); an anonymous `instance` by its normalised header (up to
    `:=`)."""
    lines = src.splitlines()
    out: dict[str, str] = {}
    i = 0
    while i < len(lines):
        m = re.match(rf"^({DEF_KW})\b", lines[i])
        if not m:
            i += 1
            continue
        j = i + 1
        while j < len(lines) and (lines[j] == "" or lines[j][0] in " \t"):
            j += 1
        body = [re.sub(r"--.*$", "", ln) for ln in lines[i:j]]
        norm = " ".join(" ".join(body).split())
        if m.group(1) == "instance":
            named = re.match(r"^instance(?:\s*\([^)]*\))?\s+([A-Za-z0-9_'.]+)\s*:", norm)
            key = named.group(1) if named else norm.split(":=")[0].strip()  # anonymous: the normalised header
        else:
            key = re.match(rf"^{DEF_KW}\s+([A-Za-z0-9_'.]+)", norm).group(1)
        if key in out:
            raise SystemExit(f"[lock] duplicate definition key {key!r} -- the extractor cannot lock it unambiguously")
        out[key] = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
        i = j
    return out


def text_violations(src: str) -> list[str]:
    """Layer 0a: the TEXT lock verdict for ONE source text (the real file, or an in-memory drill mutant)."""
    cur_t = extract_statements(src)
    cur_d = extract_definitions(src)
    problems: list[str] = []
    if not LOCK or not DEF_LOCK:
        problems.append("a lock table is EMPTY -- record both with --print-lock after the owner's approval")
    for kind, locked, cur in (("theorem", LOCK, cur_t), ("definition", DEF_LOCK, cur_d)):
        for name, h in locked.items():
            if name not in cur:
                problems.append(f"REMOVED: {kind} {name} (locked {h}) is no longer in Utf8Deviation.lean")
            elif cur[name] != h:
                problems.append(f"CHANGED: {kind} {name}: hash {cur[name]} != locked {h}")
        for name in cur:
            if name not in locked:
                problems.append(f"ADDED: {kind} {name} ({cur[name]}) is not in the lock table")
    return problems


lock_violations = text_violations  # the r4 name, kept for callers


# --- the lock's own paired negative controls (H4): in-memory edits of the source text -------
# None touches the file. Each drill names the layer(s) that MUST go RED on it:
#   text    — layer 0a must report `CHANGED definition <key>`;
#   grammar — layer 0b must report a GRAMMAR violation;
#   kernel  — layer 0c (the mutant compiled standalone, dumped, compared with KERNEL_LOCK) must report
#             `KERNEL CHANGED <constant>` — judged on its own, with 0a/0b ignored, so the kernel layer is
#             shown to stand alone (the review's V2/V3 are GREEN on 0a by construction).
# The r4 trio (text-visible edits) + the r5 pair (the independent review's V2/V3: meaning OUTSIDE the
# hashed text — 0a stays GREEN; 0b and 0c must each catch them independently). V2 carries the proof
# repair (`left`) an agent-prover would make so that `lake env lean` exits 0 — the honest-mistake /
# prover-shortcut threat model (L14): the weakening must COMPILE, else the build itself is the gate.
LOCK_DRILLS: list[dict] = [
    dict(name="weaken-findfaithful", text="FindFaithful", grammar=False, kernel=None, edits=[(
        "∀ hay needle : List Int, Scalars hay → Scalars needle →\n    F hay needle = smFindSub hay needle",
        "∀ hay needle : List Int, Scalars hay → Scalars needle → needle.length ≤ 1 →\n    F hay needle = smFindSub hay needle")]),
    dict(name="widen-isscalar", text="IsScalar", grammar=False, kernel=None, edits=[(
        "0 ≤ c ∧ c ≤ 0x10FFFF ∧ ¬ (0xD800 ≤ c ∧ c ≤ 0xDFFF)\n\ninstance",
        "0 ≤ c ∧ c ≤ 0x1FFFFF ∧ ¬ (0xD800 ≤ c ∧ c ≤ 0xDFFF)\n\ninstance")]),
    dict(name="utf8bytes-constant", text="utf8Bytes", grammar=False, kernel=None, edits=[(
        "else if n < 0x800 then [0xC0 + n / 0x40, 0x80 + n % 0x40]",
        "else if n < 0x800 then [0xC1 + n / 0x40, 0x80 + n % 0x40]")]),
    # V2 (review r5): a COLUMN-0 continuation line after FindFaithful's body. The 0a extent rule stops at
    # the next column-0 line, so 0a is GREEN; `#print FindFaithful` shows `… ∨ 3 ≤ needle.length`.
    dict(name="v2-col0-continuation", text=None, grammar=True, kernel="Utf8Deviation.FindFaithful", edits=[
        ("    F hay needle = smFindSub hay needle\n\n/-- **Round trip.**",
         "    F hay needle = smFindSub hay needle\n∨ 3 ≤ needle.length\n\n/-- **Round trip.**"),
        ("theorem utf8FindConv_faithful : FindFaithful utf8FindConv := by\n  intro hay needle hs hn\n",
         "theorem utf8FindConv_faithful : FindFaithful utf8FindConv := by\n  intro hay needle hs hn\n  left\n"),
        ("  · simp only [utf8FindFast, ↓reduceIte]\n    exact utf8Find_ascii_fast_path hay needle hs hn hflag\n",
         "  · left\n    simp only [utf8FindFast, ↓reduceIte]\n    exact utf8Find_ascii_fast_path hay needle hs hn hflag\n")]),
    # V3 (review r5): `variable (hVacuous : ∀ c : Int, c < 0x80)` + `include hVacuous in` before the
    # headline. The theorem TEXT is untouched (0a GREEN); its kernel TYPE gains a vacuous hypothesis.
    dict(name="v3-include-vacuous-hyp", text=None, grammar=True, kernel="Utf8Deviation.utf8FindKernel_faithful", edits=[
        ("/-- PROPOSED (human review): **the end-to-end kernel is faithful** — with the",
         "variable (hVacuous : ∀ c : Int, c < 0x80)\ninclude hVacuous in\n"
         "/-- PROPOSED (human review): **the end-to-end kernel is faithful** — with the")]),
]


def apply_drill(src: str, drill: dict) -> str:
    for old, new in drill["edits"]:
        if src.count(old) != 1:
            raise SystemExit(f"drill {drill['name']}: anchor text not found exactly once in the source (the drill is stale)")
        src = src.replace(old, new)
    return src


def run_drill_cheap(src: str, drill: dict) -> tuple[bool, list[str]]:
    """Layers 0a + 0b on the in-memory mutant. True iff every layer the drill names as its cheap catcher
    reports RED (text: `CHANGED definition <key>`; grammar: any GRAMMAR line)."""
    mut = apply_drill(src, drill)
    problems = text_violations(mut) + grammar_violations(mut)
    ok = True
    if drill["text"]:
        ok &= any(p.startswith(f"CHANGED: definition {drill['text']}:") for p in problems)
    if drill["grammar"]:
        ok &= any(p.startswith("GRAMMAR:") for p in problems)
    return ok, problems


def run_drill_kernel(src: str, drill: dict) -> tuple[bool, list[str]]:
    """Layer 0c ALONE on the mutant: compile it standalone, dump, compare with KERNEL_LOCK. True iff the
    named constant is reported KERNEL CHANGED (a non-compiling mutant is NOT a kernel-layer catch)."""
    mut = apply_drill(src, drill)
    dump, log = kernel_dump(mut)
    if dump is None:
        return False, [f"kernel drill {drill['name']}: the mutant does not compile -- RED by the build, "
                       f"but NOT a kernel-lock verdict: {log[-600:]}"]
    locked_now, _ = kernel_locked_set(dump)
    problems = kernel_violations(locked_now, dump)
    hit = any(p.startswith(f"KERNEL CHANGED: {drill['kernel']} ") for p in problems)
    return hit, problems


def run_drill(src: str, name: str) -> tuple[bool, list[str]]:
    """The r4 entry point (text layer); kept so `--drill <r4 name>` still reports as before."""
    for d in LOCK_DRILLS:
        if d["name"] == name:
            return run_drill_cheap(src, d)
    raise SystemExit(f"unknown --drill {name!r} (choose from {[d['name'] for d in LOCK_DRILLS]} | all)")


def check_lock() -> int:
    """RED on any changed / removed / added theorem statement OR definition (0a), any column-0 text outside
    the grammar allowlist (0b), any changed / removed / added LOCKED KERNEL CONSTANT (0c) — fail closed on an
    empty table — then the in-run paired controls: every drill MUST be caught by each layer it names, and
    the kernel drills' own control (the UNMUTATED source compiled standalone must agree with KERNEL_LOCK,
    else a kernel-drill RED would prove nothing about the lock)."""
    src = open(LEAN_FILE, encoding="utf-8").read()
    problems = text_violations(src) + grammar_violations(src)
    dump, log = kernel_dump(None)
    if dump is None:
        problems.append(f"KERNEL dump FAILED (import mode): {log[-800:]}")
        counts = {}
    else:
        locked_now, counts = kernel_locked_set(dump)
        problems += kernel_violations(locked_now, dump)
    for pr in problems:
        print(f"[lock] {pr}")
    rc = 0
    if problems:
        print(f"[lock] {len(problems)} lock violation(s): a locked statement, definition or KERNEL TERM changed, "
              "the inventory changed, or column-0 text left the allowlist, without a recorded approval "
              "(coding_guidelines §7 L2 / §1 H1).")
        rc = 1
    else:
        print(f"[lock] 0a text: {len(extract_statements(src))} theorem statements + {len(extract_definitions(src))} "
              "definitions match the approved lock (L2).")
        print("[lock] 0b grammar: every column-0 line is on the allowlist.")
        print(f"[lock] 0c kernel: {len(KERNEL_LOCK)} locked kernel constants match ({counts['user_visible']} user-visible: "
              f"{counts['theorems']} theorem types + {counts['defs']} def/instance types+values; "
              f"{counts['reachable_generated']} reachable generated; {counts['exempt']} exempt proof-plumbing of "
              f"{counts['constants']} module constants).")
    # paired controls — cheap layers, every drill
    for d in LOCK_DRILLS:
        hit, _ = run_drill_cheap(src, d)
        layers = "+".join(x for x, on in (("text", d["text"]), ("grammar", d["grammar"])) if on)
        if hit:
            print(f"[lock] paired control: drill {d['name']} -> RED on {layers} (as required)")
        else:
            print(f"PAIRED CONTROL FAILED: drill {d['name']} was NOT caught on {layers} -- the lock is blind to "
                  "a planted edit")
            rc = 1
    # paired controls — the kernel layer alone, V2/V3, plus the mechanism's own control
    base, blog = kernel_dump(src)
    if base is None:
        print(f"PAIRED CONTROL FAILED: the unmutated source does not compile standalone: {blog[-400:]}")
        rc = 1
    else:
        base_locked, _ = kernel_locked_set(base)
        bad = kernel_violations(base_locked, base)
        if bad:
            print("PAIRED CONTROL FAILED: the standalone dump of the UNMUTATED source disagrees with KERNEL_LOCK "
                  f"({len(bad)} rows; first: {bad[0]}) -- a kernel-drill RED would prove nothing")
            rc = 1
        else:
            print("[lock] kernel-drill control: the unmutated source, compiled standalone, matches KERNEL_LOCK")
    for d in LOCK_DRILLS:
        if not d["kernel"]:
            continue
        hit, problems = run_drill_kernel(src, d)
        if hit:
            print(f"[lock] paired control: drill {d['name']} -> KERNEL CHANGED {d['kernel']} (0c alone; RED as required)")
        else:
            print(f"PAIRED CONTROL FAILED: drill {d['name']} was NOT reported KERNEL CHANGED {d['kernel']} -- "
                  "the kernel lock cannot see a meaning edit outside the hashed text")
            for p in problems[:4]:
                print(f"    {p}")
            rc = 1
    return rc


def print_lock() -> int:
    src = open(LEAN_FILE, encoding="utf-8").read()
    cur_t = extract_statements(src)
    cur_d = extract_definitions(src)
    dump, log = kernel_dump(None)
    if dump is None:
        print(f"kernel dump FAILED: {log}")
        return 2
    locked_now, counts = kernel_locked_set(dump)
    print("LOCK: dict[str, str] = {")
    for name, h in cur_t.items():
        print(f'    "{name}": "{h}",')
    print("}")
    print("DEF_LOCK: dict[str, str] = {")
    for name, h in cur_d.items():
        print(f'    "{name}": "{h}",')
    print("}")
    print("KERNEL_LOCK: dict[str, str] = {")
    for name, h in locked_now.items():
        print(f'    "{name}": "{h}",')
    print("}")
    print(f"# kernel counts: {counts}")
    print()
    print("| # | theorem | statement hash (sha256[:16]) | kernel TYPE hash |")
    print("|---|---|---|---|")
    for i, (name, h) in enumerate(cur_t.items(), 1):
        print(f"| {i} | `{name}` | `{h}` | `{locked_now.get(f'{MODULE_NS}.{name}', '—')}` |")
    print()
    print("| # | definition (whole declaration) | text hash (sha256[:16]) | kernel TYPE+VALUE hash |")
    print("|---|---|---|---|")
    inst = {"instance (c : Int) : Decidable (IsScalar c)": "instDecidableIsScalar",
            "instance (cps : List Int) : Decidable (Scalars cps)": "instDecidableScalars"}
    for i, (name, h) in enumerate(cur_d.items(), 1):
        k = f"{MODULE_NS}.{inst.get(name, name)}"
        print(f"| D{i} | `{name}` | `{h}` | `{locked_now.get(k, '—')}` |")
    print()
    print("| generated constant reached from a user-visible one | kernel hash |")
    print("|---|---|")
    for name, h in locked_now.items():
        if not is_user_visible(name):
            print(f"| `{name}` | `{h}` |")
    return 0


def kernel_diff(rev: str) -> int:
    """Provenance: dump the file as of git `rev` (via `git show`, no checkout) AND the current file, both
    STANDALONE, and diff the locked sets. Exit 0 iff identical; 1 otherwise (differences listed)."""
    old = subprocess.run(["git", "show", f"{rev}:verification/Utf8Deviation.lean"], cwd=HERE,
                         capture_output=True, text=True, encoding="utf-8")
    if old.returncode != 0:
        print(old.stderr); return 2
    cur = open(LEAN_FILE, encoding="utf-8").read()
    d_old, l1 = kernel_dump(old.stdout)
    d_cur, l2 = kernel_dump(cur)
    if d_old is None or d_cur is None:
        print(f"dump failed: {l1[-600:]} {l2[-600:]}"); return 2
    lo, co = kernel_locked_set(d_old)
    lc, cc = kernel_locked_set(d_cur)
    print(f"[kernel-diff] {rev}: {co}")
    print(f"[kernel-diff] HEAD : {cc}")
    diffs = 0
    for n in sorted(set(lo) | set(lc)):
        if n not in lc:
            print(f"[kernel-diff] REMOVED since {rev}: {n} ({d_old[n][0]})"); diffs += 1
        elif n not in lo:
            print(f"[kernel-diff] ADDED since {rev}: {n} ({d_cur[n][0]})"); diffs += 1
        elif lo[n] != lc[n]:
            print(f"[kernel-diff] CHANGED since {rev}: {n} ({d_cur[n][0]}) {lo[n]} -> {lc[n]}"); diffs += 1
    print(f"[kernel-diff] {diffs} difference(s) in the locked kernel set; "
          f"{sum(1 for n in lc if lc[n] == lo.get(n))} locked constants identical")
    # the mechanism's self-consistency: HEAD standalone == HEAD import-mode (what the lock actually checks)
    d_imp, l3 = kernel_dump(None)
    if d_imp is None:
        print(f"[kernel-diff] import-mode dump failed: {l3[-400:]}"); return 2
    li, _ = kernel_locked_set(d_imp)
    same = li == lc
    print(f"[kernel-diff] HEAD standalone dump == HEAD import-mode dump: {same}")
    return 0 if diffs == 0 and same else 1


# --- the shared hash (identical in the Lean prelude below) -------------------

def hstep(h, x): return (h * 1000003 + x + 1) % P


def hlist(h, xs):
    for x in xs:
        h = hstep(h, x)
    return hstep(h, 0x1FE)


def hopt(h, o): return hstep(h, 0x3FE) if o is None else hlist(h, o)


def py_h1(encoder) -> int:
    """H1 with an explicit encoder: `utf8Bytes c` then `utf8Encode [c]` (= encoder over the singleton),
    for every scalar. Real run: `M.utf8Bytes`; the in-run control: the permuted encoder."""
    h1 = 0
    for c in M.all_scalars():
        h1 = hlist(h1, encoder(c))
        h1 = hlist(h1, [b for x in [c] for b in encoder(x)])
    return h1


def py_hashes(quick: bool):
    out = {"H1": py_h1(M.utf8Bytes)}
    if quick:
        return out
    h2 = 0
    for c in M.all_scalars():
        h2 = hopt(h2, M.utf8Decode(M.utf8Bytes(c)))
    h3 = 0
    for bs in M.seqs_1_2():
        h3 = hopt(h3, M.utf8Decode(bs))
    h4 = 0
    for bs in M.seqs_3_e0_ef():
        h4 = hopt(h4, M.utf8Decode(bs))
    h5 = 0
    for bs in M.grid_4byte():
        h5 = hopt(h5, M.utf8Decode(bs))
    out.update({"H2": h2, "H3": h3, "H4": h4, "H5": h5})
    return out


# --- rendering (identical normal forms on both sides) -------------------------

def lean_list(xs): return "[" + ",".join(str(x) for x in xs) + "]"
def norm_opt_nat(v): return "N" if v is None else f"S{v}"
def norm_list(xs): return "[" + ",".join(str(x) for x in xs) + "]"
def norm_opt_list(v): return "N" if v is None else norm_list(v)


def build_cases():
    cases = []  # (label, lean_expr (String-valued), python_value)
    pairs = M.gen_pairs(120, SEED)
    for h, n in pairs:
        lh, ln = lean_list(h), lean_list(n)
        enc_h = M.utf8Encode(h)
        cases.append((f"utf8Encode {h}", f"fmtLN (utf8Encode {lh})", norm_list(enc_h)))
        cases.append((f"bytesFindSub {h}/{n}",
                      f"fmtONat (bytesFindSub (utf8Encode {lh}) (utf8Encode {ln}))",
                      norm_opt_nat(M.bytesFindSub(enc_h, M.utf8Encode(n)))))
        cases.append((f"u8FindSub {h}/{n}", f"fmtONat (u8FindSub {lh} {ln})", norm_opt_nat(M.u8FindSub(h, n))))
        cases.append((f"utf8FindConv {h}/{n}", f"fmtONat (utf8FindConv {lh} {ln})", norm_opt_nat(M.utf8FindConv(h, n))))
        cases.append((f"utf8FindFast true {h}/{n}", f"fmtONat (utf8FindFast true {lh} {ln})",
                      norm_opt_nat(M.utf8FindFast(True, h, n))))
        cases.append((f"utf8FindKernel {h}/{n}", f"fmtONat (utf8FindKernel {lh} {ln})",
                      norm_opt_nat(M.utf8FindKernel(h, n))))
        cases.append((f"utf8Decode(utf8Encode {h})", f"fmtOLI (utf8Decode (utf8Encode {lh}))",
                      norm_opt_list(M.utf8Decode(enc_h))))
        for j in range(len(enc_h) + 1):
            cases.append((f"cpOffset {h} j={j}", f"fmtNat (cpOffset (utf8Encode {lh}) {j})",
                          str(M.cpOffset(enc_h, j))))
    malformed = M.MALFORMED_WITNESSES + M.random_malformed(SEED, 300) + M.random_corrupted(SEED, 200)
    for bs in malformed:
        cases.append((f"utf8Decode {bs}", f"fmtOLI (utf8Decode {lean_list(bs)})", norm_opt_list(M.utf8Decode(bs))))
    cases.append(("utf8Decode [0x100]", "fmtOLI (utf8Decode [256])", norm_opt_list(M.utf8Decode([0x100]))))
    cases.append(("permutedEncode [0x1234]", "fmtLN (permutedEncode [4660])", norm_list(M.permutedEncode([0x1234]))))
    cases.append(("utf8Decode (permutedEncode [0x1234,120])", "fmtOLI (utf8Decode (permutedEncode [4660,120]))",
                  norm_opt_list(M.utf8Decode(M.permutedEncode([0x1234, 120])))))
    return cases


LEAN_PRELUDE = r"""import Utf8Deviation
open Utf8Deviation
def fmtONat : Option Nat → String | some x => s!"S{x}" | none => "N"
def fmtNat : Nat → String := fun x => toString x
def fmtLN (l : List Nat) : String := "[" ++ String.intercalate "," (l.map toString) ++ "]"
def fmtOLI : Option (List Int) → String
  | none => "N"
  | some l => "[" ++ String.intercalate "," (l.map toString) ++ "]"
-- the shared hash (mirrors spec_lean_drift_utf8.py exactly)
def hP : Nat := 2305843009213693951
def hstep (h x : Nat) : Nat := (h * 1000003 + x + 1) % hP
def hlist (h : Nat) (xs : List Nat) : Nat := hstep (xs.foldl hstep h) 0x1FE
def hopt (h : Nat) : Option (List Int) → Nat
  | none => hstep h 0x3FE
  | some cs => hlist h (cs.map Int.toNat)
def isScalarN (c : Nat) : Bool := c < 0xD800 || (0xDFFF < c && c < 0x110000)
def gridTail : List Nat := [0x00, 0x7F, 0x80, 0x8F, 0x90, 0x9F, 0xA0, 0xBF, 0xC0, 0xFF]
-- H1 (N1): the per-scalar bytes AND the list encoder's singleton, for every scalar
def hashH1 : Nat := Id.run do
  let mut h1 := 0
  for c in [0:0x110000] do
    if isScalarN c then
      h1 := hlist h1 (utf8Bytes (c : Int))
      h1 := hlist h1 (utf8Encode [(c : Int)])
  return h1
def hashesQuick : String := s!"H1={hashH1}"
def hashes : String := Id.run do
  let mut h2 := 0
  for c in [0:0x110000] do
    if isScalarN c then
      h2 := hopt h2 (utf8Decode (utf8Bytes (c : Int)))
  let mut h3 := 0
  for a in [0:0x100] do h3 := hopt h3 (utf8Decode [a])
  for a in [0:0x100] do
    for b in [0:0x100] do h3 := hopt h3 (utf8Decode [a, b])
  let mut h4 := 0
  for a in [0xE0:0xF0] do
    for b in [0:0x100] do
      for c in [0:0x100] do h4 := hopt h4 (utf8Decode [a, b, c])
  let mut h5 := 0
  for a in [0xF0:0x100] do
    for b in [0:0x100] do
      for c in gridTail do
        for d in gridTail do h5 := hopt h5 (utf8Decode [a, b, c, d])
  return s!"H1={hashH1} H2={h2} H3={h3} H4={h4} H5={h5}"
"""


def fresh_build() -> bool:
    """Fresh build: never compare against a stale .olean that hides a Lean edit (layers 0c, A, B all import it)."""
    build = subprocess.run(["lake", "build", "Utf8Deviation"], cwd=HERE, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
    if build.returncode != 0:
        print("[drift-utf8] lake build FAILED (cannot check against a stale model):")
        print(build.stdout[-3000:]); print(build.stderr[-3000:])
        return False
    return True


def main() -> int:
    if "--print-lock" in sys.argv:
        return print_lock() if fresh_build() else 2
    if "--kernel-diff" in sys.argv:
        return kernel_diff(sys.argv[sys.argv.index("--kernel-diff") + 1]) if fresh_build() else 2
    if "--drill" in sys.argv:
        # EXPLICIT lock drill (expected exit 1): the source is mutated IN MEMORY, the file is untouched.
        # Every layer is reported SEPARATELY (0a text / 0b grammar / 0c kernel) so each is seen to stand alone.
        which = sys.argv[sys.argv.index("--drill") + 1]
        drills = LOCK_DRILLS if which == "all" else [d for d in LOCK_DRILLS if d["name"] == which]
        if not drills:
            raise SystemExit(f"unknown --drill {which!r} (choose from {[d['name'] for d in LOCK_DRILLS]} | all)")
        if not fresh_build():
            return 2
        src = open(LEAN_FILE, encoding="utf-8").read()
        all_hit = True
        for d in drills:
            mut = apply_drill(src, d)
            print(f"*** LOCK DRILL {d['name']} (in-memory mutant; the file is untouched) ***")
            t = text_violations(mut); g = grammar_violations(mut)
            for p in t + g:
                print(f"[lock] {p}")
            t_hit = any(p.startswith(f"CHANGED: definition {d['text']}:") for p in t) if d["text"] else None
            g_hit = bool(g)
            print(f"[lock] drill {d['name']} 0a text   : " + ("CHANGED (RED)" if t else "GREEN -- blind, as the review showed"
                  if d["kernel"] else "GREEN"))
            print(f"[lock] drill {d['name']} 0b grammar: " + ("RED" if g_hit else "GREEN"))
            hit = (t_hit is not False) and (g_hit or not d["grammar"])
            if d["kernel"]:
                k_hit, kp = run_drill_kernel(src, d)
                for p in kp:
                    print(f"[lock] {p}")
                print(f"[lock] drill {d['name']} 0c kernel : " + (f"KERNEL CHANGED {d['kernel']} (RED, 0a/0b ignored)"
                      if k_hit else "NOT DETECTED -- the kernel layer is blind to this edit"))
                hit = hit and k_hit
            print(f"[lock] drill {d['name']}: {'RED as required' if hit else 'NOT DETECTED -- lock is blind to this edit'}")
            all_hit = all_hit and hit
        return 1 if all_hit else 2
    if "--lock-only" in sys.argv:
        return check_lock() if fresh_build() else 2
    exhaustive = "--no-exhaustive" not in sys.argv
    quick = "--quick" in sys.argv
    mutant = None
    if "--mutant-python" in sys.argv:
        # PAIRED NEGATIVE CONTROL (the anti-vacuity rule d'): drift the PYTHON side only (the Lean is
        # untouched) with codex's U+1234<->U+1235 permutation. The per-case layer may stay
        # green (the sample need not contain U+1234); H1/H2 MUST report DRIFT.
        mutant = sys.argv[sys.argv.index("--mutant-python") + 1]
        M.inject_mutant(mutant)
        print(f"*** PYTHON-SIDE MUTANT INJECTED: {mutant} (this run MUST report DRIFT) ***")
    mode = "per-case only (--no-exhaustive)" if not exhaustive else ("quick: per-case + H1" if quick else "FULL: per-case + H1-H5")
    print(f"[drift-utf8] mode: {mode}")

    # Fresh build first (layer 0c imports the .olean), then layer 0 — the lock — before anything is compared
    if not fresh_build():
        return 2
    lock_rc = check_lock()

    cases = build_cases()
    lean_src = LEAN_PRELUDE + "".join(f"#eval {expr}\n" for _, expr, _ in cases)
    hash_keys: list[str] = []
    if exhaustive:
        lean_src += ("#eval hashesQuick\n" if quick else "#eval hashes\n")
        hash_keys = ["H1"] if quick else ["H1", "H2", "H3", "H4", "H5"]

    tmp = os.path.join(HERE, "_drift_gen_utf8.lean")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(lean_src)
    try:
        proc = subprocess.run(["lake", "env", "lean", "_drift_gen_utf8.lean"],
                              cwd=HERE, capture_output=True, text=True)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    if proc.returncode != 0:
        print("[drift-utf8] lake env lean FAILED:"); print(proc.stdout[-3000:]); print(proc.stderr[-3000:])
        return 2

    lean_out = [ln[1:-1] for ln in proc.stdout.splitlines()
                if len(ln) >= 2 and ln[0] == '"' and ln[-1] == '"']
    expected = len(cases) + (1 if exhaustive else 0)
    if len(lean_out) != expected:
        print(f"[drift-utf8] expected {expected} Lean results, got {len(lean_out)} — refusing to compare.")
        print(proc.stdout[:2000])
        return 2

    fails = 0
    for (label, _, py_val), lean_val in zip(cases, lean_out):
        if py_val != lean_val:
            print(f"[DRIFT] {label}: python={py_val!r} lean={lean_val!r}")
            fails += 1
    print(f"[drift-utf8] per-case: {len(cases) - fails}/{len(cases)} agree")

    control_ok = True
    if exhaustive:
        lean_h = dict(kv.split("=") for kv in lean_out[-1].split())
        py_h = {k: str(v) for k, v in py_hashes(quick).items()}
        for k in hash_keys:
            ok = lean_h.get(k) == py_h[k]
            print(f"[drift-utf8] {k}: lean={lean_h.get(k)} python={py_h[k]} {'OK' if ok else 'DRIFT'}")
            if not ok:
                fails += 1
        # IN-RUN PAIRED NEGATIVE CONTROL: the permuted encoder's Python H1 MUST differ from the Lean H1.
        if not mutant:
            ctl = str(py_h1(lambda cp: M.utf8Bytes_standard(M.perm1234(cp))))
            if ctl != lean_h.get("H1"):
                print(f"paired control: permuted-encoder H1 DRIFT as required (python={ctl} lean={lean_h.get('H1')})")
            else:
                print(f"PAIRED CONTROL FAILED: the permuted encoder's H1 ({ctl}) EQUALS the Lean H1 -- the hash "
                      "cannot see a planted single-scalar permutation")
                control_ok = False

    if fails or lock_rc or not control_ok:
        if fails:
            print(f"[spec-lean-drift-utf8] {fails} DRIFT(S) — the Python transliteration disagrees "
                  "with the Lean model. Re-sync before proving.")
        if lock_rc:
            print("[spec-lean-drift-utf8] statement lock RED (see [lock] lines above).")
        if not control_ok:
            print("[spec-lean-drift-utf8] paired control RED.")
        return 1
    print("[spec-lean-drift-utf8] statement lock OK; all cases"
          + (" and all exhaustive-domain hashes" if exhaustive else "")
          + " agree (Python transliteration == Lean model, executed); paired control RED-as-required.")
    return 0


if __name__ == "__main__":
    sys.setrecursionlimit(100000)
    try:  # the drill transcripts print Lean source (`∨`, `≤`); a cp1252 console must not turn that into a crash
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    sys.exit(main())
