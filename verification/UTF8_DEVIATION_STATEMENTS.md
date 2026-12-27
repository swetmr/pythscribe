# UTF-8 deviation law — statement audit (L3), binding design (L8), statement + definition lock (L2/H1) and phase-2 proof record

**Branch:** `proof/a4-utf8-deviation` (off dev main `40af280d`). **File:** `verification/Utf8Deviation.lean`.
**Status (r3, 2026-10-08): APPROVED AND PROVED.** The human statement owner approved the statements on 2026-10-08
(headline = **8** `utf8ByteOffset_eq_smFindSub_add_excess` + **16** `utf8FindKernel_faithful` + **19**
`utf8Decode_eq_some_iff`; D76 surrogates stay excluded; the independent reviewer's should-fixes N1–N5, Q3, Q7, Q8
applied — none a weakening; Q4–Q8/Q10 follow the reviewer's recommendations). Every statement is **locked** (§8:
hash recorded, checked on every gate run) and **proved**: `lake build` has no proof hole, every declaration carries
a `#guard_msgs` footprint pin, the whole-tree axiom gate is GREEN with `Utf8Deviation` covered (§9). §§1–7 below
are the phase-1/r2 audit record, kept verbatim except where marked **(r3)** or **(r4)**.
**Revision 4 (2026-10-08) — the independent (Opus) review of the phase-2 record: 0 issues in the proofs, 2
blockers in the record.** **B1:** the lock hashed theorem text only, while headline 16's meaning lives in `def
FindFaithful` (a `Prop` the drift hashes never execute) — fixed by locking EVERY definition's whole declaration
(§8, rows D1–D31, with three in-run drills) and by adding mutant **M12**, a `FindFaithful` refutation at a needle
of length 2 that does not type-check under the `needle.length ≤ 1 →` weakening (§3). **B2:** "stubs axiom-free"
overclaimed — M9–M11 depend on `[propext]`; wording fixed in TRUST.md, §1, §3, §6 Q6/Q8 and the `.lean` header
(§9's table was already right). Reviewer notes: every exhaustive leg's input COUNT is asserted (T8; `--mutant
shrunk-domain` RED), M10/M11 join the Python kill panel, §8's row numbering corrected.
**Obligation:** `plan/v0.2.10_plan.md` §4 "Lean preservation folds", Strings/A.4 bullet — the ONE new Lean
obligation for A.4: the **UTF-8 analogue** of wave 19's `js16FindSub_eq_smFindSub_add_astral`, plus the ASCII
fast-path theorem and the `utf8ByteIndex_stub_fails` refutation.
**Skills applied:** `lean-spec-quality` (Stages 1–3, F1–F10, SPOT/`#guard` discipline), `lean_strategies.md`
Part B (pinned axioms), D2 (trust artifact), E9 (false-world = the mutant panel), F7 (vacuous-precondition trap);
`plan/coding_guidelines (6).md` §7 L1, L3, L4, L5, L8, L9, L14 and §6 S4.

**Revision 2 (2026-10-08) — the L5 round.** The codex adversarial satisfier
(`traces/codex_runs/utf8_l5_codex.out.txt`, `VERDICT: 1 BLOCKERS`) found that a WRONG encoder — `utf8Bytes`
composed with the width-preserving scalar permutation U+1234 ↔ U+1235, which encodes U+1234 as `E1 88 B5`
instead of `E1 88 B4` — satisfies ALL FIVE headline theorems (and every structural lemma), because the
statements constrain widths, offsets and self-synchronisation but never pin `utf8Bytes` to STANDARD UTF-8.
The 282,297-check corpus passed with that encoder too (it never draws U+1234/U+1235); the current encoder is
correct (codex: 1,112,064/1,112,064 scalars vs CPython). The fix is STRUCTURAL (S4, not "two more witnesses"):
§1b an INDEPENDENT RFC-3629/Table-3-7 decoder `utf8Decode` with mask-and-shift arithmetic; the round trip
`utf8Decode (utf8Encode cps) = some cps` plus the characterisation `utf8Decode bs = some cps ↔ Scalars cps ∧
utf8Encode cps = bs`; the `RoundTrip` predicate and mutant **M9** `permutedEncoder_stub_fails`; an EXHAUSTIVE
CPython binding of encoder and decoder over the whole finite domain (§2.1); a sibling drift gate that executes
the Lean definitions over the same exhaustive domains (§4.1); and the Q3 carrier decision (§7). Sections
§0–§6 are updated in place; what is new is marked **(r2)**.

---

## 0. Summary of what is drafted

| # | Statement (Lean name) | Kind | Hypotheses | Twin in wave 19 |
|---|---|---|---|---|
| 1 | `utf8Len_eq_length_add_excess` | structural | none | `len_le_utf16Len` |
| 2 | `utf8Encode_length` | structural | `Scalars` | — |
| 3 | `utf8Encode_prefix_determinism` | structural (prefix code) | `Scalars` ×2 | — (UTF-16 has no such theorem) |
| 4 | `cpOffset_utf8Len_take` | conversion exact | `Scalars`, `i ≤ len` | — |
| 5 | `u8FindSub_eq_smFindSub_add_excess` | **deviation law (re-weighted model)** | none | `js16FindSub_eq_smFindSub_add_astral` |
| 6 | `u8FindSub_eq_smFindSub_map` | law, option-map form | none | — |
| 7 | `bytesFindSub_utf8Encode` | **bridge to the literal byte search** | `Scalars` ×2 | validated-only (`spec_validate_strmethods.py` arm 2) |
| 8 | `utf8ByteOffset_eq_smFindSub_add_excess` | **HEADLINE deviation law** (byte search) | `Scalars` ×2 | `js16FindSub_eq_smFindSub_add_astral` |
| 9 | `widthLaw_utf8Units` | the real `WidthLaw` instance | — | — |
| 10 | `smFindSub_ne_utf8Byte_nonascii` | impossibility | `Scalars` ×2, a non-ASCII cp before the match | `smFindSub_ne_js16_astral` |
| 11 | `utf8ByteOffset_gt_of_nonascii` | strict form | same | `js16Index_gt_of_astral` |
| 12 | `utf8FindConv_faithful` | general path = CPython | (`FindFaithful`: `Scalars` ×2) | `preservationSg` (method arm) |
| 13 | `u8FindSub_eq_smFindSub_ascii` | ASCII agreement (code points) | all cps `< 0x80` | `smFindSub_eq_js16_bmp` |
| 14 | `cpOffset_ascii` | conversion = identity on ASCII bytes | all bytes `< 0x80`, `j ≤ len` | — |
| 15 | `utf8Find_ascii_fast_path` | **ASCII FAST-PATH THEOREM** (bytes) | `Scalars` ×2, all bytes `< 0x80` | `smFindSub_eq_js16_bmp` |
| 16 | `utf8FindKernel_faithful` | **end-to-end kernel = CPython** (flag computed from bytes) | (`FindFaithful`) | L-U1b shape (A.4-U spec §8) |
| M1 | `utf8ByteIndex_stub_fails` | mutant: raw byte offset | — | the plan's named refutation |
| M2 | `lyingFlag_stub_fails` | mutant: ASCII flag forced true | — | `lyingFlag_stub_fails` (L-U1b) |
| M3 | `utf16Offset_stub_fails` | mutant: UTF-16 offset on UTF-8 | — | the wave-19 shipping bug |
| M4 | `contCount_stub_fails` | mutant: counts continuation bytes | — | — |
| M5 | `utf16Width_stub_fails` | mutant width table: UTF-16 widths | — | — |
| M6 | `unitWidth_stub_fails` | mutant width table: byte = cp | — | — |
| M7 | `width3Boundary_stub_fails` | mutant: off-by-one at U+0800 | — | — |
| M8 | `width4Boundary_stub_fails` | mutant: off-by-one at U+10000 | — | — |
| **17 (r2)** | `utf8Decode_utf8Encode` | **ROUND TRIP through the independent decoder** (the encoder is standard UTF-8) | `Scalars` | L-U1a's companion round trip (A.4-U §8) |
| **18 (r2)** | `roundTrip_utf8Encode` | the real `RoundTrip` instance | — | — |
| **19 (r2)** | `utf8Decode_eq_some_iff` | **decoder accept set = canonical encodings of scalars** (rejection as a theorem) | none (an iff) | L-U1a's rejection half (`overlongAccepting`/`surrogateAccepting`) |
| **20 (r2)** | `utf8Encode_injective` | uniqueness corollary | `Scalars` ×2 | — |
| **21 (r2)** | `isCont_eq_inByteRange` | the conversion's continuation test = the decoder's trailing range | none | — |
| **M9 (r2)** | `permutedEncoder_stub_fails` | mutant: **WRONG ENCODER** (scalar permutation U+1234↔U+1235) | — | the codex L5 satisfier |

Three predicates carry the panel (L4: every mutant refuted against the SAME predicate as the real instance):
`WidthLaw W` (a per-code-point width table predicts the byte search's offset; real = `utf8Units`),
`FindFaithful F` (a lowering of `find`/`index` equals `smFindSub` on scalar strings; real = `utf8FindKernel`)
and **(r2)** `RoundTrip E` (the independent decoder inverts the encoder `E` on scalar strings; real =
`utf8Encode`). The first two cannot see M9 (pinned as NON-discrimination in §6 of the .lean); the third kills it.

**Definitions (model surface, all computable, 126 `#guard` pins checked by `lake build`; was 74):**
`IsScalar`, `Scalars`, `utf8Units`, `utf8Bytes`, `utf8Encode`, `utf8Len`, `utf8Excess`, `sumWidth`, `isCont`,
`cpOffset`, **(r2)** `inByteRange`, `utf8Decode`, `utf8DecodeU8`, `bytesFindSub`, `u8FindSub`, `utf8FindFast`,
`utf8FindConv`, `utf8FindKernel`, `WidthLaw`, `FindFaithful`, **(r2)** `RoundTrip`, `utf8UnitsBad3`,
`utf8UnitsNo4`, **(r2)** `perm1234`, `permutedEncode`. Reused from `PythExpandVerify`: `smFindSub`,
`smIsPrefix`, `js16FindSub`, `utf16Units`. No existing UTF-8 model existed in `verification/*.lean` (grep:
zero hits); the A.4-U spec §8 planned `utf8Decode : List UInt8 → Option (List Nat)` for L-U1a — **resolved in
§7: ONE decoder, this file's, on the `List Nat`/`List Int` carrier, with `utf8DecodeU8` as the UInt8 bridge.**

**(r2) The decoder, verbatim** (RFC 3629 §3 syntax / Unicode Table 3-7; NO arithmetic shared with `utf8Bytes`,
which uses `/`, `%`, `+` — the decoder uses `&&&`, `<<<`, `|||` and the Table 3-7 range columns):

```lean
def inByteRange (b lo hi : Nat) : Bool := decide (lo ≤ b ∧ b ≤ hi)

def utf8Decode : List Nat → Option (List Int)
  | [] => some []
  | b0 :: rest =>
    if b0 ≤ 0x7F then (utf8Decode rest).map ((b0 : Int) :: ·)
    else if inByteRange b0 0xC2 0xDF then
      match rest with
      | b1 :: rest' =>
        if inByteRange b1 0x80 0xBF then
          (utf8Decode rest').map (((((b0 &&& 0x1F) <<< 6) ||| (b1 &&& 0x3F) : Nat) : Int) :: ·)
        else none
      | [] => none
    else if inByteRange b0 0xE0 0xEF then
      match rest with
      | b1 :: b2 :: rest' =>
        let lo := if b0 = 0xE0 then 0xA0 else 0x80      -- no overlong 3-byte
        let hi := if b0 = 0xED then 0x9F else 0xBF      -- NO surrogates
        if inByteRange b1 lo hi && inByteRange b2 0x80 0xBF then
          (utf8Decode rest').map
            (((((b0 &&& 0x0F) <<< 12) ||| ((b1 &&& 0x3F) <<< 6) ||| (b2 &&& 0x3F) : Nat) : Int) :: ·)
        else none
      | _ => none
    else if inByteRange b0 0xF0 0xF4 then
      match rest with
      | b1 :: b2 :: b3 :: rest' =>
        let lo := if b0 = 0xF0 then 0x90 else 0x80      -- no overlong 4-byte
        let hi := if b0 = 0xF4 then 0x8F else 0xBF      -- nothing above U+10FFFF
        if inByteRange b1 lo hi && inByteRange b2 0x80 0xBF && inByteRange b3 0x80 0xBF then
          (utf8Decode rest').map
            (((((b0 &&& 0x07) <<< 18) ||| ((b1 &&& 0x3F) <<< 12) ||| ((b2 &&& 0x3F) <<< 6)
               ||| (b3 &&& 0x3F) : Nat) : Int) :: ·)
        else none
      | _ => none
    else none            -- 80..C1 (stray continuation / overlong lead), F5..FF, ≥ 0x100

def utf8DecodeU8 (bs : List UInt8) : Option (List Int) := utf8Decode (bs.map UInt8.toNat)

def RoundTrip (E : List Int → List Nat) : Prop :=
  ∀ cps : List Int, Scalars cps → utf8Decode (E cps) = some cps
```

---

## 1. The five-property audit (L3), per statement

Legend: **AX** axiom soundness · **AD** admissibility (preconditions satisfiable, non-vacuous — shown by
`#guard` witnesses) · **SO** soundness (the reference satisfies it) · **CO** completeness (every relevant
behaviour constrained) · **FA** faithfulness to CPython `str.find`/`str.index` on code points.

Expected axiom footprints after phase 2 (not pinned yet — a `#print axioms` pin on a `sorry`'d theorem would
assert `sorryAx`): structural lemmas and laws `[propext, Quot.sound]` or `[propext]` (list induction + `simp`);
`*_stub_fails` **axiom-free** (closed by `decide` at the witness) — **(r4) borne out for M1–M8 and M12 only;
M9–M11 carry `[propext]` because their witness side (`Scalars [0x1234]`, the `DecodeCanonical` conjunction) is
decided through a `Prop`-valued definition, see §9**; no `Classical.choice` expected anywhere (all
predicates are decidable; `WidthLaw`/`FindFaithful` are Π-types over decidable equalities). Any
`Classical.choice` or `native_decide` in a phase-2 proof is a review flag, not a pass.

### 1.1 Structural lemmas (1–4)

| | AX | AD | SO | CO | FA |
|---|---|---|---|---|---|
| **1** `utf8Len cps = cps.length + utf8Excess cps` | none needed; pure Nat arithmetic on `utf8Units ≥ 1` | unconditional | `#guard` on `[é,€,𝔸,x]`: 10 = 4 + 6; validator S11 on 20,016 strings | pins the excess/length relation exactly | n/a (encoding fact) |
| **2** `(utf8Encode cps).length = utf8Len cps` under `Scalars` | — | `Scalars` holds on every real string; `#guard decide (Scalars [é,€,𝔸,x]) = true` | validator S11 (`len(enc)==utf8Len`) | needed for 4/14 | matches `len(s.encode())` |
| **3** prefix determinism: `utf8Encode ns` byte-prefix of `utf8Encode ds` → `ns` cp-prefix of `ds` (`Scalars` ×2) | — | both hypotheses satisfiable on any pair of strings | TRUE for UTF-8 on scalars: the lead byte fixes the width (`0x..7F`→1, `C2..DF`→2, `E0..EF`→3, `F0..F4`→4) and the width-k encoding is injective, so equal-length byte prefixes force equal code points; induction on `ns`. Witness of the content: `'é'`=`C3 A9` vs `'©'`=`C2 A9` share a continuation byte but differ at the lead (pinned `#guard`) | this is the lemma UTF-16 lacks (a needle beginning with a low surrogate matches inside a pair), so it is the load-bearing NEW content | n/a |
| **4** `cpOffset (utf8Encode hay) (utf8Len (hay.take i)) = i` for `i ≤ len` | — | `i ≤ len` is satisfiable at every boundary; `#guard` pins `i = 0..4` on `[é,€,𝔸,x]` → `[0,1,2,3,4]` | validator S6: every boundary of every corpus string | states exactness at EVERY boundary, not only at a match | the conversion the kernel performs = `len(bs[:j].decode())` |

**Vacuity check (F7).** `Scalars` is the only domain hypothesis. It is NOT a trap: it is decidable, pinned
non-empty (`#guard decide (Scalars [0xE9, 0x20AC, 0x1D538, 120]) = true`), pinned to EXCLUDE exactly what UTF-8
excludes (`#guard decide (IsScalar 0xD800) = false`, `0xDFFF`, `0x110000`, `-1`), and includes the extremes
(`0x10FFFF`). It cannot be weakened to `True` without the statements becoming false (negative `Int`s encode as
`[0]` under `Int.toNat`, so `bytesFindSub (utf8Encode [0]) (utf8Encode [-1]) = some 0` while
`smFindSub [0] [-1] = none`) — the hypothesis is load-bearing, which is the F3 "legitimate restriction" test:
(a) witnessed, (b) stated, (c) the unrestricted property is NOT claimed.

### 1.2 The deviation law (5–11)

| | AX | AD | SO | CO | FA |
|---|---|---|---|---|---|
| **5** `smFindSub hay needle = some i → u8FindSub hay needle = some (i + utf8Excess (hay.take i))` | — | `smFindSub = some i` is satisfiable (pinned on ASCII, 2-, 3-, 4-byte, mixed); NO scalar hypothesis, exactly like the UTF-16 law | TRUE by the same induction as `js16FindSub_eq_smFindSub_add_astral`: `u8FindSub` is `smFindSub` with `+1` replaced by `+ utf8Units d`; validator S3 (20,016 pairs) | covers found case only; **6** covers `none` | n/a directly — 5 is about the RE-WEIGHTED model; faithfulness to the kernel comes from 7 |
| **6** `u8FindSub = (smFindSub).map (i ↦ i + utf8Excess (take i))` | — | unconditional | validator S3 | total: found AND absent | — |
| **7** `bytesFindSub (utf8Encode hay) (utf8Encode needle) = u8FindSub hay needle` (`Scalars` ×2) | — | hypotheses satisfiable on any real pair | TRUE (UTF-8 self-synchronisation): a match of a NON-EMPTY encoded needle can only begin at a lead byte (the needle's first byte is a lead byte, and `utf8Encode hay` has lead bytes exactly at boundaries), and by **3** a byte match at a boundary is a code-point match; minimality transfers because boundaries are monotone in the code-point index. Empty needle: both `some 0`. Validator S2+S4: `bytesFindSub == bytes.find == u8FindSub` on 20,016 pairs incl. 8,379 non-ASCII needles | both directions (found ↔ found at the predicted offset; absent ↔ absent) | **this is what makes the law about the kernel**: `bytes.find` in CPython IS a memmem, and the Rust kernel's byte search is bound to `bytesFindSub` (§3) |
| **8** HEADLINE: `Scalars` ×2 → `smFindSub = some i` → `bytesFindSub (enc hay) (enc needle) = some (i + utf8Excess (hay.take i))` | — | as 5 + `Scalars` | = 5 ∘ 7; validator S5 | found case; absent case is **7**'s `none` arm | byte offset of the UTF-8 search = CPython offset + Σ(width−1) over the prefix. CPython check: `s.encode().find(t.encode()) == len(s[:s.find(t)].encode())` on every corpus pair (asserted in the oracle script and S5) |
| **9** `WidthLaw utf8Units` | — | — | = 8 restated through the predicate the width mutants attack (M5–M8) | — | — |
| **10** `… → a ∈ hay.take i → 0x80 ≤ a → bytesFindSub … ≠ some i` | — | satisfiable: `[é, x]`/`[x]` with `a = é` | from 8 and `utf8Excess (take i) > 0` when a non-ASCII cp is in the prefix | the impossibility is stated for ANY non-ASCII predecessor, not only astral (UTF-8 deviates one tier earlier than UTF-16: at U+0080, not U+10000) | a raw-byte-offset kernel cannot implement `str.find` once any non-ASCII code point precedes the match |
| **11** strict form `∃ j, … = some j ∧ i < j` | — | as 10 | as 10 | — | — |

### 1.3 The conversion and the kernel (12, 16)

| | AX | AD | SO | CO | FA |
|---|---|---|---|---|---|
| **12** `FindFaithful utf8FindConv` — byte search then `cpOffset` = `smFindSub` on scalars | — | `FindFaithful` quantifies over all scalar pairs: non-vacuous (`#guard`s on 15 pairs) | = 7 + 4 (`cpOffset` at the predicted boundary returns `i`); validator S7 | both arms (`none`/`some`); needle empty, hay empty, absent, non-ASCII needle, astral needle all pinned | `str.find` on code points; `-1`/`ValueError` is the `none` arm via wave 19's `smFindSubI` |
| **16** `FindFaithful utf8FindKernel` — the flag COMPUTED FROM THE BYTES selects fast/convert | — | `#guard`: `[a,b,x]` takes the fast branch (`all (<0x80) = true`), `[é,x]` the general branch (`= false`) — both branches are exercised, so neither arm is dead | = 15 on the fast branch + 12 on the general branch; validator S8 | **the flag is not a hypothesis the caller supplies** (L-U1b shape); a supplied/propagated/stale flag is M2 | the kernel contract: the ONLY per-buffer decision is `all bytes < 0x80` |

### 1.4 The ASCII fast path (13–15)

| | AX | AD | SO | CO | FA |
|---|---|---|---|---|---|
| **13** `(∀ a ∈ hay, a < 0x80) → u8FindSub = smFindSub` | — | unconditional on scalars (no `Scalars` hypothesis needed, like `smFindSub_eq_js16_bmp`) | `utf8Units` is 1 below 0x80 (also for negatives — harmless here, no encoding involved) | — | — |
| **14** `bs.all (<0x80) → j ≤ len → cpOffset bs j = j` | — | satisfiable | no byte `< 0x80` is a continuation byte | states the identity at every `j`, not only at matches | — |
| **15** ASCII FAST PATH: `Scalars` ×2 → `(utf8Encode hay).all (<0x80) = true` → `bytesFindSub (enc hay) (enc needle) = smFindSub hay needle` | — | hypothesis on the BYTES (what the kernel tests, spine N-6), satisfiable (`#guard` on `[a,b,x]`) | = 7 + 13 (on scalars, all bytes `< 0x80` ⟺ all cps `< 0x80`); validator S9 on 2,092 found ASCII pairs + absent ones | the needle is NOT required ASCII: a non-ASCII needle in an ASCII buffer gives `none` on both sides (its lead byte `≥ 0xC2` is absent) — pinned implicitly by S9 over random needles | exactly the plan's sentence: "when every byte is < 0x80, the byte-offset result equals the code-point reference" |

**Where the failures would land (L3: review effort ∝ faithfulness).** The faithfulness risk in this family is
the SILENT one the plan names: a kernel that returns a byte offset as a code-point offset is wrong on every
non-ASCII prefix and right on all-ASCII data, so an ASCII-heavy test suite stays green. Every FA cell above is
therefore pinned on a NON-ASCII witness, and the panel's M1/M2 are the exact silent arm.

### 1.5 (r2) The encoder is standard UTF-8 — the round trip and the decoder's characterisation (17–21)

**The L5 finding, as an audit fact.** Statements 1–16 are all INVARIANT under any width-preserving scalar
permutation `π` applied to the encoder (`utf8Bytes ∘ π`): `π` fixes every `utf8Units`, so `utf8Len`,
`utf8Excess`, `sumWidth`, the ASCII flag and every length are unchanged; `utf8Encode ∘ map π` is still a
prefix code, still self-synchronising; and `bytesFindSub (E hay) (E needle)` is unchanged because `π` is a
bijection on code points applied to BOTH strings, so first-match positions are preserved. Hence every FA cell in
§1.1–§1.4 was true of a WRONG encoder — the five-property audit passed SO and FA for the wrong reason: the
reference the FA column compared to (`s.encode().find(t.encode())`) is itself permutation-invariant. The
missing property was a statement whose truth DEPENDS on the actual bit layout. The decoder supplies it.

| | AX | AD | SO | CO | FA |
|---|---|---|---|---|---|
| **17** `Scalars cps → utf8Decode (utf8Encode cps) = some cps` | list induction + a per-scalar lemma `utf8Decode (utf8Bytes c ++ bs) = (utf8Decode bs).map (c :: ·)` (4 width cases, each `decide`-able bit arithmetic on bounded `Nat`); expected `[propext, Quot.sound]`, no `Classical.choice` | `Scalars` as in §1.1 (witnessed non-empty, excludes exactly the non-scalars); `#guard` on the 11-scalar boundary list | TRUE for the real encoder — Lean-evaluated on ALL 1,112,064 scalars by the drift gate's H2 hash (equal to the Python round trip, which is asserted `== [c]` per scalar in E2b) | the found/absent split does not arise (total on scalars) | **this is the FA cell that fails for the permuted encoder**: `utf8Decode [E1 88 B5] = some [0x1235]`, pinned `#guard` |
| **18** `RoundTrip utf8Encode` | = 17 | — | = 17 restated through the predicate M9 attacks | — | — |
| **19** `utf8Decode bs = some cps ↔ Scalars cps ∧ utf8Encode cps = bs` | `←` is 17 (+ the `utf8Encode cps = bs` rewrite); `→` is induction on `bs` through the decoder's case split: each accepted sequence is a scalar's canonical bytes (lead-byte range ⇒ width; second-byte column ⇒ not overlong, not surrogate, ≤ U+10FFFF) | both sides satisfiable (`#guard` accept rows) and both refutable (`#guard` reject rows: 20 malformed lists, each `none`) | `→` is TRUE: Table 3-7 is exactly the set of canonical encodings (Unicode §3.9 D92/Table 3-7); checked vs CPython strict decoding on every 1-/2-byte sequence, every 3-byte sequence with lead E0..EF, the 4-byte grid, every truncation (§2.1 E3–E6) — CPython's strict decoder IS the Table 3-7 acceptor | **this makes rejection a THEOREM**: overlong, surrogate, > U+10FFFF, truncated and stray-continuation inputs cannot be accepted because none is `utf8Encode` of a scalar list (each class witnessed by `#guard`); the decoder's accept set is characterised, not sampled | the Arrow `utf8` validity contract (spine N-7) and `bytes.decode('utf-8')` strict mode: accept ⇔ well-formed |
| **20** `utf8Encode a = utf8Encode b → a = b` on scalars | from 17 | — | corollary | — | uniqueness (`lean-spec-quality` Stage 2.5: the two-sidedness SPOT of the encoding) |
| **21** `isCont b = inByteRange b 0x80 0xBF` | `decide` per byte or `Nat` arithmetic; axiom-free expected | — | pinned for ALL 256 bytes by `#guard (List.range 0x100).all …` | — | ties the KERNEL's conversion test `(b & 0xC0) == 0x80` (`cpOffset`) to the DECODER's trailing-byte column, so the two continuation notions cannot diverge |

**What Lean cannot exclude, and what closes it (L9).** A SYNCHRONISED permutation of BOTH `utf8Bytes` and
`utf8Decode` satisfies 17–21 (the decoder would be wrong in the same way). No Lean statement can pin "standard
UTF-8" without a reference outside Lean; the decoder's bit-mask definition IS that reference, and it is bound to
CPython EXHAUSTIVELY (§2.1 E1/E2a: every scalar, both directions) with the Lean definitions executed over the
same domains by the drift gate (§4.1). The validator's `--mutant permuted-pair` control shows the round trip
staying GREEN while E1/E2a/E4 go RED at U+1234 — the exact shape of the L9 rule.

**(r2) Decoder independence check (F1).** `utf8Decode` never calls `utf8Bytes`, `utf8Units`, `utf8Encode`
or `isCont`; it shares only `Nat`/`Int`/`List`. Its value arithmetic is `&&&`/`<<<`/`|||` on the RFC 3629 §3
bit fields; the encoder's is `/`/`%`/`+` on Table 3-6 ranges. A proof of 17 or 19 closing by `rfl`/`simp`
unfolding both to a common normal form would be a review red flag (different recursion shapes: the encoder
recurses on code points, the decoder on bytes with 1–4-byte patterns).

---

## 2. Witnesses — CPython 3.14.7 vs the Lean models

Oracle run (`py -3.14`, 3.14.7 (tags/v3.14.7:823f032)); columns: `s.find(t)` (code points),
`s.encode().find(t.encode())` (byte search), `len(s[:i].encode())` (asserted equal to the byte offset — the
self-synchronisation claim 7), the UTF-8 excess, the UTF-16 offset (`js16FindSub`), the lead-byte conversion.
Every row is pinned as a `#guard` in `Utf8Deviation.lean` §6 and checked by `lake build`.

| s | t | bytes of s | `find` | byte `find` | excess | UTF-16 | `cpOffset` | class |
|---|---|---|---|---|---|---|---|---|
| `'abx'` | `'x'` | `61 62 78` | 2 | 2 | 0 | 2 | 2 | ASCII (fast branch) |
| `'abc'` | `'d'` | `61 62 63` | −1 | −1 | — | −1 | — | absent |
| `''` | `''` | — | 0 | 0 | 0 | 0 | 0 | empty/empty |
| `'abc'` | `''` | `61 62 63` | 0 | 0 | 0 | 0 | 0 | empty needle |
| `''` | `'a'` | — | −1 | −1 | — | −1 | — | empty hay |
| `'éx'` | `'x'` | `c3 a9 78` | 1 | **2** | 1 | 1 | 1 | 2-byte (M1/M2/M5/M6 witness) |
| `'aéx'` | `'x'` | `61 c3 a9 78` | 2 | 3 | 1 | 2 | 2 | ASCII+2-byte |
| `'\u0080x'` | `'x'` | `c2 80 78` | 1 | 2 | 1 | 1 | 1 | first 2-byte cp |
| `'߿x'` | `'x'` | `df bf 78` | 1 | 2 | 1 | 1 | 1 | last 2-byte cp |
| `'ࠀx'` | `'x'` | `e0 a0 80 78` | 1 | **3** | 2 | 1 | 1 | first 3-byte cp (M7 witness) |
| `'€x'` | `'x'` | `e2 82 ac 78` | 1 | 3 | 2 | 1 | 1 | 3-byte |
| `'￿x'` | `'x'` | `ef bf bf 78` | 1 | 3 | 2 | 1 | 1 | last 3-byte cp |
| `'\U00010000x'` | `'x'` | `f0 90 80 80 78` | 1 | **4** | 3 | 2 | 1 | first 4-byte cp (M8 witness) |
| `'𝔸x'` | `'x'` | `f0 9d 94 b8 78` | 1 | **4** | 3 | **2** | 1 | astral (M3 witness; the wave-19 witness) |
| `'\U0010ffffx'` | `'x'` | `f4 8f bf bf 78` | 1 | 4 | 3 | 2 | 1 | last scalar |
| `'é€𝔸x'` | `'x'` | `c3 a9 e2 82 ac f0 9d 94 b8 78` | 3 | **9** | 6 | 4 | 3 | 2+3+4 mixed: three laws, three offsets (3 / 4 / 9), one reference |
| `'aéb'` | `'éb'` | `61 c3 a9 62` | 1 | 1 | 0 | 1 | 1 | non-ASCII needle |
| `'éé'` | `'é'` | `c3 a9 c3 a9` | 0 | 0 | 0 | 0 | 0 | first occurrence |
| `'x💩y💩'` | `'💩'` | `78 f0 9f 92 a9 79 …` | 1 | 1 | 0 | 1 | 1 | astral needle |
| `'é'` | `'©'` | `c3 a9` vs `c2 a9` | −1 | −1 | — | −1 | — | shared continuation byte, no false match (claim 7) |

Encoding pins (CPython `chr(c).encode()`): U+007F `7f` · U+0080 `c2 80` · U+07FF `df bf` · U+0800 `e0 a0 80` ·
U+FFFF `ef bf bf` · U+10000 `f0 90 80 80` · U+1D538 `f0 9d 94 b8` · U+1F4A9 `f0 9f 92 a9` · U+10FFFF `f4 8f bf bf`
— all pinned by `#guard utf8Bytes …`.

**Stage-3 differential (`verification/spec_validate_utf8find.py`, transliterations of every Lean model vs
CPython), r2 run:** corpus `pairs=20016 checks=302313 failures=0` (S0–S12; S12 = the round trip on every corpus
string), coverage: 2,092 found-in-ASCII, 3,076 found-with-non-ASCII-prefix, 4,447 absent, 10,860 empty-needle,
8,379 non-ASCII needles, 17,057 / 30,952 / 17,139 two-/three-/four-byte code points; plus the EXHAUSTIVE leg
below; **`total checks=5330144`, `RESULT: GREEN | CPython 3.14.7`**, 25.8 s. PBT refutes, it does not certify
(Stage 3): a green run is the licence to prove, not a proof — EXCEPT where the domain is finite and the check is
exhaustive (E1/E2a/E2b/E3/E4), where "checked on every input" is a complete verification of the TRANSLITERATION;
the drift gate (§4.1) carries that over to the Lean definitions.

### 2.1 (r2) The exhaustive leg — encoder and decoder bound to CPython over the whole finite domain

The encoder's domain is finite (1,112,064 scalars) and the decoder's interesting domain is small, so nothing
is sampled where it can be enumerated. Run output (`py -3.14 verification/spec_validate_utf8find.py`):

```
exhaustive: {'E1/E2a/E2b scalars': 1112064, 'E3 1-&2-byte seqs': 65792, 'E4 3-byte E0..EF': 1048576,
             'E5 4-byte grid': 409600, 'E6 truncations': 17651, 'E7 witnesses+random+corrupted': 150020} failures=0
```

| Check | Domain | Oracle | Count |
|---|---|---|---|
| **E1** `utf8Bytes c == chr(c).encode()` | EVERY scalar | CPython encoder | 1,112,064 |
| **E2a** `utf8Decode (chr(c).encode()) == [c]` | EVERY scalar, CPython's bytes as input (independent of our encoder) | CPython encoder as the input source | 1,112,064 |
| **E2b** `utf8Decode (utf8Bytes c) == [c]` | EVERY scalar | the Lean theorem 17's domain, in Python | 1,112,064 |
| **E3** `utf8Decode bs == bytes(bs).decode('utf-8')` (accept AND reject, values equal) | EVERY 1-byte and 2-byte sequence | CPython strict decoder | 65,792 |
| **E4** same | EVERY 3-byte sequence with lead `E0..EF` (all 3-byte leads × all 2nd × all 3rd bytes) | CPython strict decoder | 1,048,576 |
| **E5** same | 4-byte grid: lead `F0..FF` × every 2nd byte × `{00,7F,80,8F,90,9F,A0,BF,C0,FF}`² (every 2nd-byte column boundary of F0/F1–F3/F4/F5–FF, with in/out-of-range tails) | CPython strict decoder | 409,600 |
| **E6** `utf8Decode bs == none` and CPython raises | EVERY distinct proper prefix of a valid encoding (truncations) | CPython strict decoder | 17,651 |
| **E7** same as E3 | the 20 §6 REJECT witnesses + 100,000 seeded random byte strings (lead/continuation-biased, len 1–8) + 50,000 valid multi-cp encodings with one byte corrupted | CPython strict decoder | 150,020 |
| **M9** `utf8Decode (permutedEncode [c]) ≠ [c]` | EVERY scalar | — | kills **2** (U+1234, U+1235); corpus kills **0** |

E4 is not the full 16.7M 3-byte space because a 3-byte list whose lead is not `E0..EF` is decided by its
first byte alone (ASCII/2-byte/4-byte lead or invalid lead), which E3 (all 1- and 2-byte sequences) and the
truncation set already cover; the 4-byte space is covered by E2a (every VALID 4-byte sequence), the
2nd-byte-exhaustive grid (every lead/2nd-byte combination), and E6/E7.

**Paired negative controls (the anti-vacuity rule d′) — both exit 1:**

```
$ py -3.14 verification/spec_validate_utf8find.py --mutant permuted-encoder
FAIL E1 utf8Bytes!=chr.encode: U+1234 ours=e1 88 b5 cpython=e1 88 b4
FAIL E2b round trip: U+1234 enc=e1 88 b5 dec=[4661]
FAIL E1 utf8Bytes!=chr.encode: U+1235 ours=e1 88 b4 cpython=e1 88 b5
FAIL E2b round trip: U+1235 enc=e1 88 b4 dec=[4660]
RESULT: RED | CPython 3.14.7 | mutant=permuted-encoder          (corpus failures=0 — as codex found)

$ py -3.14 verification/spec_validate_utf8find.py --mutant permuted-pair     (encoder AND decoder permuted)
FAIL E1 utf8Bytes!=chr.encode: U+1234 ours=e1 88 b5 cpython=e1 88 b4
FAIL E2a utf8Decode(cpython bytes)!=[c]: U+1234 bytes=e1 88 b4 got=[4661]
FAIL E1 … U+1235 …   FAIL E2a … U+1235 …
FAIL E4 utf8Decode!=CPython: e1 88 b4 ours=[4661] cpython=[4660]
FAIL E4 utf8Decode!=CPython: e1 88 b5 ours=[4660] cpython=[4661]
RESULT: RED | CPython 3.14.7 | mutant=permuted-pair               (E2b round trip: 0 failures — Lean-blind, CPython-caught)
```

The first control is the codex satisfier itself going RED at U+1234. The second is the L9 demonstration: the
synchronised bug passes the round trip (as it would pass any Lean statement) and is caught only by the two
CPython legs.

---

## 3. The mutant panel (L4) — kill record

Each mutant is a REALISTIC wrong lowering stated against the SAME predicate as the real instance, with a
witness pinned by `#guard` (the mutant's value ≠ the reference's) and, where a tempting witness does NOT
discriminate, that non-witness is pinned too (the "deviation witnesses must DISCRIMINATE" rule).

| Mutant | Predicate | Realistic origin | Discriminating witness | Mutant / ref | Non-discriminating input (pinned) | Corpus kills |
|---|---|---|---|---|---|---|
| M1 `utf8ByteIndex_stub_fails` | `FindFaithful` | the kernel returns `memmem`'s byte offset as the Python int (the plan's named refutation) | `'éx'.find('x')` | 2 / 1 | any all-ASCII buffer | 3,076 |
| M2 `lyingFlag_stub_fails` | `FindFaithful` | the ASCII flag is propagated from an input, stale in reused memory, or trusted from the host (R-U-W4 / N-6) | `'éx'` | 2 / 1 | all-ASCII | 3,076 |
| M3 `utf16Offset_stub_fails` | `FindFaithful` | the JS twin's code-UNIT offset reused by the Arrow path (the exact wave-19 shipping bug `'𝔸x'.find('x') → 2`) | `'𝔸x'` | 2 / 1 | **`'éx'` (BMP: UTF-16 offset is correct)** — the witness MUST be astral | 1,390 |
| M4 `contCount_stub_fails` | `FindFaithful` | conversion counts continuation bytes instead of lead bytes | `'abx'` | 0 / 2 | `'éx'` (1 cont byte → 1 = correct by coincidence) | 2,796 |
| **M12 (r4)** `utf8ByteIndex_longNeedle_stub_fails` | `FindFaithful` at a needle of LENGTH 2 | the panel's guard on the PREDICATE (review B1): every other `FindFaithful` stub uses the singleton needle `[120]`, so a `FindFaithful` weakened to `needle.length ≤ 1 →` leaves M1–M4 provable and 16 vacuous on every multi-character search; this refutation needs the predicate at `[120, 121]` and does not type-check under the weakening | `'éxy'.find('xy')` | 2 / 1 | any needle of length ≤ 1 (by construction) | 1,623 of the 5,501 corpus pairs with `len(needle) ≥ 2` |
| **M10 (r3)** `overlongAccepting_stub_fails` | `DecodeCanonical` | the `E0 → A0..BF` second-byte column dropped (`lo := 0x80` for every 3-byte lead): accepts the overlong `E0 80 80` as U+0000 | `E0 80 80` | `some [0]` / `none` (and `utf8Encode [0] = [0] ≠ E0 80 80`) | every canonical encoding; `C0 80` (rejected by the lead-byte test, not the column) | 2,050 (the §6 witnesses + the whole E4 3-byte domain, Python panel r4) |
| **M11 (r3)** `surrogateAccepting_stub_fails` | `DecodeCanonical` | the `ED → 80..9F` column dropped (`hi := 0xBF`): accepts `ED A0 80` as U+D800 (WTF-8 / CESU-8 behaviour) | `ED A0 80` | `some [0xD800]` / `none` (U+D800 is not a scalar, D76) | every canonical encoding | 2,050 (same domains) |
| M5 `utf16Width_stub_fails` | `WidthLaw` | predicting byte offsets with UTF-16 widths (a "UTF-16 offset used on UTF-8" at the width level) | `'éx'` | 1 / 2 | — | 3,076 |
| M6 `unitWidth_stub_fails` | `WidthLaw` | every code point one byte | `'éx'` | 1 / 2 | — | 3,076 |
| M7 `width3Boundary_stub_fails` | `WidthLaw` | `cp ≤ 0x800 → 2` (the `<`/`≤` slip at the 3-byte boundary) | `'ࠀx'` | 2 / 3 | **`'€x'` (U+20AC gives 3)** — the witness MUST be U+0800 | 142 |
| M8 `width4Boundary_stub_fails` | `WidthLaw` | `cp ≤ 0x10000 → 3` (the slip at the 4-byte boundary) | `'\U00010000x'` | 3 / 4 | **`'𝔸x'` (U+1D538 gives 4)** — the witness MUST be U+10000 | 164 |
| **M9 (r2)** `permutedEncoder_stub_fails` | **`RoundTrip`** | a WRONG ENCODER: standard UTF-8 of a width-preserving scalar permutation (U+1234↔U+1235) — a mis-wired code-point table / lookup-row swap in an encoder; the codex L5 satisfier | `[0x1234]` | `some [0x1235]` / `some [0x1234]` | **EVERY `WidthLaw`/`FindFaithful` input** — pinned: `bytesFindSub (permutedEncode [0x1234,120]) (permutedEncode [120]) = some 3 = u8FindSub …`, the `FindFaithful`-shaped `cpOffset` composite `= smFindSub … = some 1`, and the round trip itself on every §2 witness string (`'é€𝔸x'` round-trips under M9) | corpus **0** / 20,016; exhaustive **2** / 1,112,064 |

**Kill rate (r4): 12/12 (M1–M8 and M12 on the corpus, M9 on the exhaustive scalar leg, M10/M11 on the §6
malformed witnesses + the exhaustive E4 3-byte domain); 12/12 `#guard`-pinned at the named witness; 12/12 PROVED
(each `intro h; exact absurd (h <witness> …) (by decide)`): M1–M8 and M12 axiom-free, M9–M11 `[propext]` —
deciding their `Scalars` / `DecodeCanonical` witness side goes through a `Prop`-valued definition (§9; the r2 text
here predicted "axiom-free" for all stubs, which was wrong for M9–M11 — B2 of the 2026-10-08 review).** The Python
kill panel (`spec_validate_utf8find.py`) carries all twelve: M10/M11 are transliterated with the ONE marked line
each and killed against the same `DecodeCanonical` criterion as the Lean (`D bs = some cps` with NOT (`Scalars cps`
∧ `utf8Encode cps = bs`)); M12 counts M1's kernel on corpus pairs with `len(needle) ≥ 2` only. The two boundary mutants have the lowest corpus kill counts (142 / 164 of 20,016) — a random
corpus would plausibly MISS them, which is why the Lean panel pins the exact boundary values and why the binding
harness (§4) must draw U+0800 and U+10000 deliberately. **M9 takes this to its limit: its corpus kill count is
0** — no random corpus of realistic size finds a 2-scalar permutation in a 1.1M-scalar domain, and no headline
predicate can see it at all. That is the S4 lesson of this round: a mutant that survives every statement is a
MODELLING gap (no statement depended on the bit layout), fixed by a new reference (`utf8Decode`) and an
exhaustive binding, not by adding U+1234 to the witness list (which would kill this permutation and no other).

Not in the panel (candidates for the human to add or decline): a kernel that converts by `j − #(cont bytes)`
(equals `cpOffset`, so it is not a mutant); **(r2)** DECODER-side mutants — an overlong-/surrogate-ACCEPTING
decoder (L-U1a's `overlongAccepting_stub_fails` / `surrogateAccepting_stub_fails`): now that this file OWNS the
decoder (§7), those two stubs belong HERE as refutations of the `→` direction of statement 19 (`utf8Decode' bs =
some cps → utf8Encode cps = bs` fails at `C0 80` ↦ `[0]` whose encoding is `[0]`, and at `ED A0 80` ↦ `[0xD800]`
which is not a scalar). They are drafted as a one-line addition each if the owner wants the decoder panel in
this file rather than in L-U1a's (Q8); `rfind`/`index` with `start`/`end` arguments (wave 19 scoped these out;
the byte-offset conversion of a `start` argument is the SAME `cpOffset` inverse — Q4).

---

## 4. Binding design (L8) — what each statement binds to, and the harness

**Rule.** Never model↔model. Each row names the SHIPPED function the Lean model binds to, the differential that
binds it, and the paired negative control (the anti-vacuity rule d′). The A.4 string-subset spec (the operation
list) is "not yet written" (A.4-U spec §4 "Sibling specs"), so the shipped names below are the CONTRACT this file
hands that spec; the harness lands with the kernel, in the same change (the plan's "theorems land with the code").

### 4.1 Binding table

| Lean model | Binds to (shipped, A.4 UTF-8 backend) | How | Negative control (must go RED) |
|---|---|---|---|
| `utf8Encode` / `utf8Bytes` | the host boundary's UTF-8 bytes (spine N-7: CPython `str.encode('utf-8')` at the pip boundary; Arrow `utf8` data buffer) | **(r2) EXHAUSTIVE** differential: `spec_validate_utf8find.py` E1 (`utf8Bytes c == chr(c).encode()` on EVERY scalar) + drift gate H1 (the LEAN `utf8Bytes` hashed over every scalar == the Python one); the harness feeds the kernel the SAME bytes it feeds the transliteration | `--mutant permuted-encoder` RED at U+1234 (E1); `--mutant-python permuted-encoder` on the drift gate: H1/H2 DRIFT; a planted `0xC0 80` overlong row must be REFUSED by the host (N-7), never reach the kernel |
| **(r2)** `utf8Decode` / `utf8DecodeU8` | the validity contract of every `utf8` buffer (spine N-7: `bytes.decode('utf-8')` strict at the pip boundary; Arrow's `utf8` validation); and, through §7, the REFERENCE of L-U1a's `kernelWalk` (the shipped `pyths_ucd` walker) | **EXHAUSTIVE** differential vs CPython strict decoding: E2a (every scalar's bytes), E3 (every 1-/2-byte sequence), E4 (every 3-byte sequence, lead E0..EF), E5 (4-byte grid), E6 (every truncation), E7 (random/corrupted); drift gate H2–H5 (the LEAN `utf8Decode` executed over the same domains) | `--mutant permuted-pair` RED on E2a/E4 while the round trip stays green (L9); the §6 REJECT `#guard`s (20) are build-checked; L-U1a's `overlongAccepting` test copy of the walker is RED vs this decoder at `C0 80` |
| `bytesFindSub` | the kernel's byte search — Rust `<[u8]>::windows`/`memchr::memmem::find` (or the WASM in-module loop the str-subset spec emits) | **three-legged**: `bytesFindSub` (Python transliteration) == shipped kernel byte offset (exposed via a test-only export `__find_bytes`) == CPython `bytes.find` | a test copy of the kernel that searches from offset 1 (skips index 0) is RED on `'x'.find('x')` |
| `cpOffset` + `utf8FindConv` | the kernel's byte→code-point conversion (`__cp_offset(ptr, j)`: count of bytes with `(b & 0xC0) != 0x80` in `[0, j)`), then the admitted `str.find`/`str.index` kernel | three-legged on the FULL op: shipped `s.find(t)` kernel == `utf8FindConv` transliteration == CPython `s.find(t)`; `index` adds the `none` ↦ `ValueError` leg through the E7 message table (`substring not found`) | the M4 mutant built into a test copy (`(b & 0xC0) == 0x80`) is RED on `'éax'.find('x')` (1 for CPython's 2; XA4-4: the shipped kernel's fast arm returns the byte offset of an all-ASCII hay without converting, so `'abx'` is its GREEN positive control — the Lean stub refutation at `'abx'` is unchanged, the model has no fast arm); the M1 mutant (conversion deleted) RED on `'éx'` |
| `utf8FindKernel` (the flag) | the view's ASCII flag written by `__strFinish` (A.4-U R-U-W4: ONE writer, a write on every view creation, finish after the last store) | the harness runs every row on BOTH branches by construction: an all-ASCII hay (fast) and the same needle in a non-ASCII hay (convert); plus the SAME buffer twice in one instance after a non-ASCII call (the R-U-W4 two-call witness) | M2 built in (`__strFinish` writes `1` unconditionally) RED on `'éx'`; V-U12's propagated-flag mutant RED |
| `u8FindSub` / `utf8Excess` (the law itself) | nothing shipped computes the excess — it is the THEOREM's content; bound transitively: shipped byte offset (above) == `i + utf8Excess(take i)` with `i` from CPython | harness check "byte offset == CPython `len(s[:i].encode())`" per row (the oracle's own self-synchronisation assertion) | the M5/M7/M8 width tables substituted into the transliteration are RED at `'éx'`/U+0800/U+10000 (deliberately drawn rows) |
| `smFindSub` | already bound: wave 19's `spec_validate_strmethods.py` (326,745 checks vs CPython) + `spec_lean_drift.py` (executes the Lean `smFindSub` on the shared corpus) | unchanged | unchanged |
| `js16FindSub` (M3) | already bound to the real UTF-16 `indexOf` (wave 19, arm 2); here it is only a mutant | — | — |

**Drift leg (L9: never one binding alone) — (r2) LANDED as `verification/spec_lean_drift_utf8.py`**, a sibling
of `spec_lean_drift.py` (same pattern: fresh `lake build Utf8Deviation`, a generated `_drift_gen_utf8.lean` of
`#eval`s run with `lake env lean`, string-normalised diff; the existing script is untouched). Two layers:

- **A. per-case** (2,841 rows): the 16 fixed witness pairs + 120 seeded random pairs → the LEAN `utf8Encode`,
  `bytesFindSub`, `u8FindSub`, `utf8FindConv`, `utf8FindFast true`, `utf8FindKernel`, `cpOffset` at every `j`,
  and `utf8Decode (utf8Encode hay)`; the LEAN `utf8Decode` on the 20 §6 REJECT witnesses, 300 seeded random
  malformed byte strings, 200 corrupted valid encodings and `[0x100]`; the M9 bytes and their decode.
- **B. exhaustive-domain hashes** (the structural binding): BOTH sides fold the same polynomial hash
  (`h ← (h·1000003 + x + 1) mod 2^61−1`, list and `Option` delimiters) over the SAME domains as §2.1 —
  **H1** `utf8Bytes c` AND `utf8Encode [c]` for every scalar **(r3, N1: the list encoder's singleton behaviour is
  hashed too, so a drift in `utf8Encode`'s recursion is visible, not only one in `utf8Bytes`)**, **H2** `utf8Decode
  (utf8Bytes c)` for every scalar (the round trip,
  LEAN-evaluated over its whole domain), **H3** every 1-/2-byte sequence, **H4** every 3-byte sequence with lead
  E0..EF, **H5** the 4-byte grid — and the five hashes must agree. The Lean side is an `Id.run do` loop in the
  generated harness; a transliteration that differs from the Lean at ANY input of these domains changes a hash.

```
$ py -3.14 verification/spec_lean_drift_utf8.py
[drift-utf8] per-case: 2841/2841 agree
[drift-utf8] H1: lean=1135272876488836405 python=1135272876488836405 OK
[drift-utf8] H2: lean=354357484353415480  python=354357484353415480  OK
[drift-utf8] H3: lean=651312287845208822  python=651312287845208822  OK
[drift-utf8] H4: lean=1062592517855810501 python=1062592517855810501 OK
[drift-utf8] H5: lean=690295154018088444  python=690295154018088444  OK
[spec-lean-drift-utf8] all cases and all exhaustive-domain hashes agree (Python transliteration == Lean model, executed).
(2 m 20 s — the Lean interpreter evaluates ~2.6 M decoder calls; see Q9 on gate wiring)

$ py -3.14 verification/spec_lean_drift_utf8.py --mutant-python permuted-encoder     (paired control: Python side only)
[DRIFT] permutedEncode [0x1234]: python='[225,136,180]' lean='[225,136,181]'
[DRIFT] utf8Decode (permutedEncode [0x1234,120]): python='[4660,120]' lean='[4661,120]'
[drift-utf8] per-case: 2839/2841 agree
[drift-utf8] H1: lean=1135272876488836405 python=587474787067836515  DRIFT
[drift-utf8] H2: lean=354357484353415480  python=1752593154503155008 DRIFT
[drift-utf8] H3/H4/H5 OK
[spec-lean-drift-utf8] 4 DRIFT(S) … exit 1
```

**What the hashes mean (r3, N5 — an unambiguous framing).** A hash equality `H_k(lean) = H_k(python)` is
evidence that the LEAN definition and its PYTHON transliteration return the same value on EVERY input of domain
`k` (up to a 2^-61 collision chance per domain, on a fixed polynomial hash with list/`Option` delimiters — not an
adversarial-collision claim, there is no adversary here, L2's threat model is accidental drift). It says NOTHING
about CPython: the CPython leg is `spec_validate_utf8find.py` (E-checks), which compares the SAME Python
transliteration to CPython on the SAME domains. The two together give, per domain: Lean == Python (executed,
hashed) and Python == CPython (executed, compared) ⇒ Lean == CPython on that domain. A hash is therefore never a
binding on its own (L9); it is the drift half of a two-legged binding, and both legs are wired (§10).

Together the two scripts give: Lean == Python (executed, exhaustive on the finite domains) and Python == CPython
(exhaustive on the same domains) ⇒ Lean `utf8Bytes`/`utf8Decode` == CPython on every scalar and every enumerated
byte sequence. **(r3, N2) Scope of "complete, not sampled":** the ENCODER binding is complete (every scalar, both
H1 and E1/E2a/E2b). The DECODER binding is complete on every 1-, 2- and 3-byte sequence with a well-formed-range
lead (E3/E4, H3/H4). For 4-byte sequences it is complete on the lead × second-byte space with the ten boundary
third/fourth bytes (E5/H5, 409,600) AND — added in r3 as the **E5b** leg — on EVERY third/fourth byte for every
well-formed 4-byte lead `F0..F4` with a continuation-range second byte `80..BF` (5 × 64 × 256² = 20,971,520
sequences vs CPython; `spec_validate_utf8find.py` default mode, release layer). What remains SAMPLED on the 4-byte
side is only the third/fourth bytes under an ILL-FORMED lead or second byte (`F5..FF`, or a second byte outside
`80..BF`), where every such sequence is rejected by the first two bytes alone (`E5` covers the ten boundary
values of those two positions). (The shipped kernel's binding, §4.2, is still to land with the kernel.) Not
covered by the hashes: the truncation set (E6) and the random sets are Python-vs-CPython only; the Lean decoder
sees them via the per-case layer (20 witnesses + 500 seeded) and via H3/H4 (which contain every 1-/2-byte
truncation and every 3-byte truncation with lead E0..EF).

### 4.2 The harness: `verification/utf8_find_shipped_binding.py` (LANDED with A4-O)

**Landed (A4-O, spec 22-10-26-lib-a4-string-subset O.4).** Deviations from the design below, each recorded: the `#guard utf8FindKernel` pin count of `Utf8Deviation.lean` is **12** (`EXPECTED_PINS = 12`; the "20" of the spec text counted every §6 witness `#guard`, not only the kernel pins); the `index` twin runs without `try/except` (a `try` is not in the A4-O subset) and compares the exception TYPE; the M4 witness is `'éax'.find('x')` (XA4-4); no `__find_bytes` test-only export is added (the full-op three-legged check covers the byte search); branch coverage reads the measured `__a4_arm_{ascii,walk}_find` counters of a `--test-fault a4_arm_counters` build.

Pattern: `message_shipped_binding.py` / `wasm_cluster_a_shipped_binding.py` (three-legged, harness-integrity
counts, env `PYTHS_BIN` / `PYTHS_ORACLE_PYTHON`).

1. **Rows.** (a) The 20 `#guard` pairs of `Utf8Deviation.lean` §6, READ FROM THE LEAN SOURCE (regex over
   `#guard utf8FindKernel [...] [...] = ...`, with an `EXPECTED_PINS` count so a dropped pin fails loud);
   (b) the Stage-3 generator of `spec_validate_utf8find.py` (`gen_pairs`, seeded), which draws the Table 3-6
   boundary values U+0080/U+07FF/U+0800/U+FFFF/U+10000/U+10FFFF with probability 0.3 per code point; (c) the
   A.4-U V-U12 two-call witness for the flag.
2. **Legs per row.** `pyths` compiles a one-function `.ps` kernel `def f(s: str, t: str) -> int: return s.find(t)`
   (and the `index` twin inside `try/except ValueError`) to `--target js+wasm`; run the RAW wasm export under
   wasmtime (pip path) AND the npm glue under node (JS twin, V-U14 parity); run the same source under the oracle
   `py -3.14`; evaluate the Lean transliteration `utf8FindKernel`. Assert all four equal. A disagreement where
   the Lean model equals CPython but the kernel does not is a KERNEL bug; where the model disagrees with
   CPython it is a STATEMENT bug — the harness labels which (the same split as `wasm_cluster_a`'s "Lean-literal
   bind" vs "CPython differential" rows).
3. **Branch coverage assertion.** The harness counts rows that took the fast branch and rows that took the
   convert branch (it knows from the bytes) and FAILS if either count is zero — the dead-arm control.
4. **Harness integrity.** rows loaded == rows run on every leg == rows compared, checked before the verdict.
5. **Negative controls, run in the same job** (`--selftest`): the M1/M2/M4 mutants as test-only kernel builds
   (feature-flagged in the kernel crate like A.4-U's `overlongAccepting` test copy), each asserted RED on its
   named witness; the harness's own count pin asserted RED when one `#guard` line is removed from a temp copy.
6. **Gate wiring.** Into `scripts/pip_suite_gate.sh` (ONE authority, run by `release.sh` Phase 6 and `ci.yml`;
   the rule "new CI gate must be in release.sh"), beside `message_shipped_binding.py`; the whole-tree axiom
   gate stays the Lean-side gate (sorry-free, pinned trio).

### 4.3 TRUST.md row (draft, to be added at phase 2 landing)

> **UTF-8 deviation law (A.4 Arrow backend):** `utf8ByteOffset_eq_smFindSub_add_excess` (byte offset of the
> UTF-8 `find` = code-point offset + Σ(utf8Units−1) over the prefix), `bytesFindSub_utf8Encode` (the literal
> byte search = the re-weighted model: UTF-8 self-synchronisation), `utf8FindKernel_faithful` (byte search +
> lead-byte conversion, flag computed from the bytes, = CPython `str.find`), `utf8Find_ascii_fast_path`
> (all bytes `< 0x80` → byte offset = code-point offset), impossibility `smFindSub_ne_utf8Byte_nonascii`;
> **(r2)** `utf8Decode_utf8Encode` + `utf8Decode_eq_some_iff` (the encoder is STANDARD UTF-8: round trip through
> an independent RFC-3629 decoder whose accept set is exactly the canonical encodings of scalars);
> mutant panel 9/9 (`utf8ByteIndex`, `lyingFlag`, `utf16Offset`, `contCount`, `utf16Width`, `unitWidth`,
> `width3Boundary`, `width4Boundary`, **`permutedEncoder`**). **Binding:** `utf8_find_shipped_binding.py` (kernel
> == Lean transliteration == CPython, both branches) + `spec_lean_drift_utf8.py` (Lean defs executed; encoder
> and decoder hashed over their whole finite domains) + Stage-3 `spec_validate_utf8find.py` (5,330,144 checks:
> 302,313 corpus + EXHAUSTIVE encoder/decoder vs CPython on every scalar and every 1-/2-/3-byte sequence). Until
> the harness runs green against the shipped kernel the row is **model-only** (L8); the ENCODER/DECODER models
> are CPython-bound exhaustively already.

---

## 5. `lake build` evidence (phase 1, r2 — the RED control; the phase-2 GREEN record is §9)

```
$ cd verification && lake build Utf8Deviation
⚠ [7/9] Replayed PythExpandVerify
⚠ [8/9] Built Utf8Deviation (4.2s)
warning: Utf8Deviation.lean:320:8: declaration uses `sorry`
  … (30 lines, one per `theorem`, all at column 8 = the `theorem` keyword) …
warning: Utf8Deviation.lean:585:8: declaration uses `sorry`
Build completed successfully (9 jobs).
```

- 30 `theorem`s (was 24; +6: `utf8Decode_utf8Encode`, `roundTrip_utf8Encode`, `utf8Decode_eq_some_iff`,
  `utf8Encode_injective`, `isCont_eq_inByteRange`, `permutedEncoder_stub_fails`), 30 `sorry` warnings, each
  at a `theorem` line (checked: every warned line starts with `theorem`; `grep -c "^theorem"` = 30); no `def`,
  `instance` or `#guard` uses `sorry`. The decoder `utf8Decode` is accepted by Lean's STRUCTURAL recursion
  (nested `b1 :: b2 :: rest'` patterns), so it carries no `termination_by`, no fuel and no `partial`.
- 126 `#guard` pins evaluated by the build (was 74; +52: 17 decoder ACCEPT rows, 20 REJECT rows, the
  encoder-image row, 2 `utf8DecodeU8` rows, the 256-byte `isCont`/`inByteRange` agreement, 11 M9 rows —
  wrong bytes, 4 non-discrimination pins, the kill). A failing `#guard` is a build ERROR, so every witness in §2
  and every mutant discrimination in §3 is machine-checked NOW, independent of the proofs.
- `lakefile.toml`: `Utf8Deviation` is a `[[lean_lib]]` and default target (unchanged from r1).
- Whole-tree axiom gate, run against the built tree (`python comparator/whole_tree_axiom_gate.py gate --no-build`):
  `GATE FAILED` — **30 violation(s)**, every one of the form
  `Utf8Deviation.<theorem>: depends on axiom sorryAx ∉ pinned footprint (module Utf8Deviation)`, `exit=1`.
  `grep -c sorryAx` = 30 = `grep -c "Utf8Deviation\..*sorryAx"`: no other module is touched. This RED is
  the REQUIRED verdict for phase 1 — it is the control that the branch cannot be merged by accident, and it
  becomes the phase-2 exit criterion (the same command must print `GATE PASSED` with `Utf8Deviation` covered).
- Validator: `py -3.14 verification/spec_validate_utf8find.py` → `total checks=5330144`, `RESULT: GREEN`
  (§2.1); both `--mutant` controls exit 1. Drift gate: `py -3.14 verification/spec_lean_drift_utf8.py` →
  2,841/2,841 + H1–H5 OK, exit 0; `--mutant-python permuted-encoder` → 4 DRIFT(S), exit 1 (§4.1).

---

## 6. Open questions for the human statement owner (L1)

- **Q1 — Headline choice.** Three candidates carry the "UTF-8 analogue" name: (5) on the re-weighted model
  (hypothesis-free, the literal twin of the UTF-16 law), (8) on the literal byte search (needs `Scalars`), or
  (16) the end-to-end kernel faithfulness. The draft marks (8) as THE headline and (16) as the kernel contract.
  Which one goes in `formalization.yaml` / TRUST.md as the Paper C claim? (Suggest: 8 for the deviation law,
  16 for the A.4 binding row.)
- **Q2 — Surrogates in the domain. RESOLVED (owner, 2026-10-08): KEEP D76.** `IsScalar` excludes U+D800..U+DFFF
  per Unicode D76 (spine N-7 refuses lone surrogates at the boundary). **(r3, N4)** The r2 text claimed the
  byte-level theorems were "very likely TRUE under the weaker `0 ≤ c ≤ 0x10FFFF`"; that is NOT true of the r2+
  statement set: the round trip **17** and the characterisation **19** are FALSE on surrogates by construction —
  the RFC-3629 decoder's `ED → 80..9F` column REJECTS `ED A0 80` (`#guard utf8Decode [0xED, 0xA0, 0x80] = none`),
  so `utf8Decode (utf8Encode [0xD800]) = none ≠ some [0xD800]`. D76 is therefore not a cautious under-statement
  but the exact domain on which the decoder-side statements hold (WTF-8 would need a different, surrogate-
  accepting decoder — which is exactly mutant M11, refuted). The width/offset statements 1–16 would survive the
  weaker domain, but one domain for the whole file is the owner's call and D76 is faithful to "NO surrogates".
- **Q3 — Carrier unification with L-U1a. RESOLVED (r2), see §7.** ONE decoder (this file's `utf8Decode`) on
  the `List Nat` byte / `List Int` code-point carrier; `utf8DecodeU8` is the one-line bridge for a `UInt8`
  buffer; L-U1a reuses both `utf8Encode` and `utf8Decode` from here and states `kernelWalk` against them. The
  owner's remaining call is only whether to ACCEPT that decision (it changes one line of the A.4-U spec §8).
- **Q4 — Scope: `start`/`end`, `rfind`, `count`.** Wave 19 scoped out `find(start, end)`, `rfind`, `partition`.
  The byte-offset ↔ code-point conversion of a `start` argument is `cpOffset`'s inverse (`utf8Len (take start)`),
  and `count`/`replace`'s non-overlapping scan over bytes is the same self-synchronisation argument. Extend this
  file, or leave for the string-subset spec? (Draft: leave; the law is the obligation, the methods are bindings.)
- **Q5 — Mutant M3's form.** "A UTF-16 offset used on UTF-8" is modelled as `js16FindSub` (the JS twin's result
  reused) at the find level and as `utf16Units` (M5) at the width level. If the owner has a more specific
  wrong lowering in mind (e.g. a byte→cp conversion that subtracts one per `0xF0..` lead byte, i.e. "UTF-16
  arithmetic on bytes"), name it and it is a one-line addition.
- **Q6 — `#print axioms` pins. RESOLVED (phase 2, §9).** Omitted in phase 1 (they would have pinned the proof-hole
  axiom). Phase 2 pins ALL 77 declarations (35 approved statements + the r4 M12 stub + 41 §3b infrastructure
  lemmas) with `#guard_msgs`: laws `[propext, Quot.sound]` or `[propext]`; stubs M1–M8 and M12 axiom-free, stubs
  M9–M11 `[propext]` (r4 correction, B2 — the r3 text said "stubs axiom-free"); **zero `Classical.choice`** —
  it had entered through `omega` on conjunction/iff GOALS and the core `Nat.and_two_pow_sub_one_eq_mod` /
  `List.countP_eq_zero`, all replaced (§9).
- **Q7 — Index-bound hypotheses in (4)/(14) are load-bearing, not cosmetic.** `i ≤ hay.length` /
  `j ≤ bs.length` cannot be dropped: `take` saturates, so for `i > len` the left side is `hay.length ≠ i`
  (e.g. `cpOffset (utf8Encode [97]) (utf8Len ([97].take 5)) = 1 ≠ 5`). The owner should confirm this is the
  intended domain (a byte offset returned by the search is always `≤ len`, so the kernel never leaves it).
- **Q8 (r2) — Where does the DECODER panel live?** With `utf8Decode` owned here (§7), the two decoder-side
  stubs the A.4-U spec names for L-U1a (`overlongAccepting_stub_fails`, `surrogateAccepting_stub_fails`) are
  refutations of the `→` half of statement 19 and would be one-line additions to THIS panel (making it 11/11):
  `¬ (∀ bs cps, D bs = some cps → Scalars cps ∧ utf8Encode cps = bs)` for a decoder `D` without the `E0 → A0..BF`
  column (witness `C0 80` / `E0 80 80`) and without the `ED → 80..9F` column (witness `ED A0 80`). Keep them in
  L-U1a (where they attack the shipped WALKER, not the reference) or add them here too (where they attack the
  REFERENCE's rejection half)? Draft: both — the predicates differ (L-U1a's is `W T bs = (utf8Decode bs).map …`,
  this file's is 19's characterisation), so neither panel substitutes for the other.
  **RESOLVED (owner, 2026-10-08): BOTH panels.** Here (r3): `DecodeCanonical D := ∀ bs cps, D bs = some cps →
  Scalars cps ∧ utf8Encode cps = bs` (the `→` half of 19 as a predicate, L4), `decodeCanonical_utf8Decode` for
  the real decoder, mutants **M10** `utf8DecodeOverlong` (the `E0 → A0..BF` column dropped; accepts `E0 80 80` as
  U+0000) and **M11** `utf8DecodeSurrogate` (the `ED → 80..9F` column dropped; accepts `ED A0 80` as U+D800),
  refuted by `overlongAccepting_stub_fails` / `surrogateAccepting_stub_fails` (each a `decide` at its witness;
  footprint `[propext]`, NOT axiom-free — the `DecodeCanonical` conjunction is decided through a `Prop`-valued
  definition; r4 correction, B2). Panel kill rate **11/11** at r3, **12/12** with the r4 M12 stub (§3). The
  L-U1a walker-side copies stay in the A.4-U spec. (r4, reviewer note 2) M10/M11 are ALSO in the Python kill
  panel now, transliterated with the one marked line each, killed against the same `DecodeCanonical` criterion
  over the §6 malformed witnesses and the exhaustive E4 domain (2,050 kills each).
- **Q9 (r2) — Gate wiring and runtime of the exhaustive legs.** `spec_validate_utf8find.py` runs in 26 s;
  `spec_lean_drift_utf8.py` in 2 m 20 s (the Lean interpreter evaluates ~2.6 M decoder calls for H2–H5). Both
  are to be wired into the ONE local authority (`scripts/pip_suite_gate.sh`, run by `release.sh` and `ci.yml` —
  the rule "new CI gate must be in release.sh") when the module lands. Options: (a) run both on every gate run
  (+2.5 min); (b) run the drift gate's per-case layer on every run and the H1–H5 layer only in `release.sh`
  Phase 6 (`--no-exhaustive` exists for that split); (c) precompile `Utf8Deviation` (`precompileModules`) to cut
  H2–H5 to seconds. Draft: (b) now, (c) if the Lean side grows. The owner decides the budget.
  **RESOLVED (owner, 2026-10-08): (b)** — per-case rows + the H1 encoder hash on every run; the full exhaustive
  H1–H5 in `release.sh` Phase 6 through the ONE authority. Wiring in §10 (measured r3 runtimes there; note that
  the "ONE authority" is `scripts/lean_gate.sh` + `release.sh`, not `pip_suite_gate.sh`: the frozen `ci.yml`
  pip-gate job that also runs `pip_suite_gate.sh` has no Lean toolchain, so a `lake`-dependent step there would
  turn the public CI RED — the authority property is kept by ONE script per leg with a `--quick` flag, run by
  `lean_gate.sh` (every run) and `release.sh` Phase 6 (full)).
- **Q10 (r2) — Statement 19 as L-U1a's reference contract.** 19 (`utf8Decode bs = some cps ↔ Scalars cps ∧
  utf8Encode cps = bs`) characterises the decoder's accept set without mentioning Table 3-7 at all: it says the
  decoder accepts exactly canonical encodings of scalars. Should L-U1a's `kernelWalk T bs = (utf8Decode bs).map
  (List.map T)` be stated against `utf8Decode` (as planned) or directly against the characterisation (the walker
  accepts `bs` iff `bs = utf8Encode cps` for a scalar `cps`, and then emits `cps.map T`)? The former is the
  F1-independent form (walker vs decoder, different recursion shapes); the latter is the spec-shaped form.
  Draft: keep L-U1a against `utf8Decode` and let 19 be the lemma that transports it to the encoder.
  **RESOLVED (owner, 2026-10-08): keep L-U1a against `utf8Decode`, 19 is the transport lemma.** (r3) The Q3
  corollary `utf8Decode_nonneg` (`utf8Decode bs = some cps → ∀ c ∈ cps, 0 ≤ c`) is the hypothesis L-U1a's
  `List.map (T ∘ Int.toNat)` transport needs; it is proved and pinned.
- **Q1 / Q4 / Q5 / Q7 — RESOLVED (owner, 2026-10-08).** Q1: headline = 8 + 16 + 19. Q4: `start`/`end`/`rfind`/
  `count` stay with the string-subset spec. Q5: M3/M5 suffice. Q7: the index-bound hypotheses of (4)/(14) are
  confirmed; (r3) the reviewer's optional strengthening is taken — **`utf8Encode_length` (2) drops its `Scalars`
  hypothesis**: `utf8Bytes`/`utf8Units` agree on every `Int` (a negative encodes as `[0]`, width 1), so the length
  identity is unconditional; the lock records the strengthened statement.

---

## 7. (r2) Carrier decision — ONE decoder for this file and the A.4-U spec's L-U1a

**Decision.** The shared decoder is `Utf8Deviation.utf8Decode : List Nat → Option (List Int)` (bytes as `Nat`,
code points as `Int`), with `utf8DecodeU8 : List UInt8 → Option (List Int) := utf8Decode ∘ List.map UInt8.toNat`
as the bridge for a byte-typed buffer. The A.4-U spec §8 (`specs/25-09-26-lib-full-unicode-strings/requirements.md`
lines ~3741–3772, which planned `utf8Decode : List UInt8 → Option (List Nat)` and `kernelWalk (T : Nat → α) :
List UInt8 → Option (List α)`) should be revised to reuse this decoder and this encoder; L-U1a becomes

    kernelWalk T bs = (utf8DecodeU8 bs).map (List.map (T ∘ Int.toNat))        -- or T : Int → α and no toNat

and its round trip IS statement 17 of this file (not a second copy).

**Why this carrier and not `UInt8`/`Nat`.**
1. **Composition with the proved wave-19 models is coercion-free.** `smFindSub`, `smIsPrefix`, `js16FindSub`,
   `utf16Units` all take `List Int` code points; every theorem here composes with them as stated. A `Nat`
   code-point carrier would put an `Int.toNat`/`Int.ofNat` cast into every statement that mentions both the
   decoder and `smFindSub` (17 of 30), and the UTF-16 law would no longer be the literal twin.
2. **`Nat` bytes make the "not a byte" case a STATED rejection, not a type exclusion.** `utf8Decode [0x100] =
   none` is a `#guard`; the `< 0x100` range of every emitted byte is a pinned consequence of `IsScalar`
   (`#guard (utf8Encode …).all (· < 0x100)`), not a type the kernel's Rust `u8` has to be trusted to match. The
   `List Nat` ↔ `List UInt8` bridge is `List.map UInt8.toNat`, injective and total, one lemma away.
3. **One reference, two targets.** The decoder is the REFERENCE for two obligations: this file's round trip
   (encoder correctness) and L-U1a's walker equation (the shipped `pyths_ucd` loop). If each file carried its own
   `utf8Decode`, a defect in one would not be seen by the other's binding, and the exhaustive CPython binding of
   §2.1 would have to be duplicated. With one decoder the exhaustive binding (E2a–E7 + H2–H5) covers both.
4. **The encoder lives here for the same reason.** `utf8Encode` is CPython-bound exhaustively (E1 + H1); L-U1a's
   round trip must not re-define it.

**What L-U1a has to adjust (one line each):** the carrier of `kernelWalk`'s input (`List UInt8` stays — the
bridge is on the reference side, `utf8DecodeU8`), the type of `T` (`Int → α`, or keep `Nat → α` composed with
`Int.toNat`; decoded code points are non-negative by statement 19), and the import (`import Utf8Deviation`).
Nothing in the A.4-U spec's proof obligations changes: the F1 independence (walker vs decoder, different
recursion shapes), the all-byte-lists quantification and the three stubs are untouched.

**If the owner rejects this and keeps `List UInt8 → Option (List Nat)` in L-U1a:** the bridge lemma is
`utf8DecodeNat (bs) = (utf8Decode (bs.map UInt8.toNat)).map (List.map Int.toNat)`, proved once by the
decoder's induction; then two decoders exist and BOTH need the exhaustive binding of §2.1. That is the cost the
decision avoids.

---

## 8. (r3, extended r4, r5) STATEMENT + DEFINITION + KERNEL LOCK — coding_guidelines §7 L2 / §1 H1

**Theorems.** Every `theorem` of `Utf8Deviation.lean` — the 35 owner-approved statements, the r4 review-added M12
`utf8ByteIndex_longNeedle_stub_fails` (B1, below) AND the 41 §3b proof-infrastructure lemmas (so an added or renamed
declaration is as visible as an edited one) — is locked by `sha256(whitespace-normalised text from `theorem` to the
first `:=`)[:16]`.

**Definitions (r4 — B1 of the 2026-10-08 independent review).** A theorem-text lock is NOT a statement lock when
the statement's meaning lives in a definition: headline 16 is `FindFaithful utf8FindKernel`, headline 9 is
`WidthLaw utf8Units`, 18 is `RoundTrip utf8Encode`, Q8 is `DecodeCanonical utf8Decode`, and every precondition is
`Scalars`/`IsScalar` — all `Prop`-valued `def`s that the drift gate's H1–H5 hashes never execute. The reviewer's
drill: add `needle.length ≤ 1 →` to `FindFaithful`; headline 16 is now vacuous on every multi-character search
while the theorem-text lock, the H1–H5 hashes and the validator all stay GREEN (every `FindFaithful` stub used the
singleton needle `[120]`, so the panel stays refutable too). ROOT FIX: EVERY column-0 `def` / `abbrev` /
`structure` / `inductive` / `instance` of the file is locked by `sha256(whitespace-normalised, `--`-comment-stripped
WHOLE declaration — header and body)[:16]` (`DEF_LOCK` in the drift script; rows D1–D31 below), checked in the
same layer 0 as the theorems. Before recording, the extractor was run on the approval commit `1edb349f` and on the
current file: the 27 definitions present at approval are hash-identical (no CHANGED, no REMOVED); the 4 others
are exactly the r3-approved additions `DecodeCanonical`, `LeadStart` (§3b), `utf8DecodeOverlong`, `utf8DecodeSurrogate`
(Q8). The mutant panel's own guard on the same class is **M12** (§3): a `FindFaithful` refutation whose witness
needle has length 2, which does not type-check under the weakening (verified: compiling a copy of the file with
`needle.length ≤ 1 →` inserted leaves M1–M4 GREEN unchanged and fails at M12's `decide` — and at the headline proofs,
which an edit could repair; M12 cannot be repaired).

The authority copy of all three tables is `LOCK` / `DEF_LOCK` / `KERNEL_LOCK` in `verification/spec_lean_drift_utf8.py`, checked as
layer 0 of EVERY drift-gate run (`--quick` and full; also `--lock-only`): a changed, removed or added statement OR
definition prints `[lock] CHANGED/REMOVED/ADDED …` and the gate is RED. Re-recorded (`--print-lock`) ONLY after an
owner approval.

**Paired controls of the TEXT lock (H4), in-run on every gate run and explicit via `--drill`** (the kernel layer's own V2/V3 drills are in §8.1). Three in-memory mutants
of the source (the file is never touched) MUST each be reported `CHANGED definition …`, else `PAIRED CONTROL FAILED`
and the run is RED:

```
$ py -3.14 verification/spec_lean_drift_utf8.py --drill all          (exit 1 = every drill RED, as required)
*** LOCK DRILL weaken-findfaithful ***  [lock] CHANGED: definition FindFaithful: hash ff7c9676ec831dc4 != locked cc6b1036a2612f78
*** LOCK DRILL widen-isscalar ***       [lock] CHANGED: definition IsScalar: hash 44446b948f170235 != locked db6948a6d0d3a665
                                        (c ≤ 0x10FFFF → c ≤ 0x1FFFFF)
*** LOCK DRILL utf8bytes-constant ***   [lock] CHANGED: definition utf8Bytes: hash f8fcaec325e9a155 != locked 502f46890f58cf77
                                        (0xC0 + n / 0x40 → 0xC1 + n / 0x40)
```
The r3 theorem drills still hold (no file touched; the extractor applied to edited copies): dropping
`hn : Scalars needle` from statement 8 → `CHANGED utf8ByteOffset_eq_smFindSub_add_excess`; renaming
`widthLaw_utf8Units` → `REMOVED` + `ADDED`; appending `theorem sneaky` → `ADDED sneaky`; a whitespace-only reflow →
no change (the normalisation is whitespace-insensitive by design, so formatting is free and content is not; for
definitions, `--` comments are also free — the mutant decoders' `-- MUTATION:` markers are not content).

| # | theorem | statement hash (sha256[:16]) | kernel TYPE hash |
|---|---|---|---|
| 1 | `land_3F` | `4e0f913851f5bcf6` | `a2f5368553d91139` |
| 2 | `land_1F` | `978bbf1a9ff4bf74` | `abc3bc1a650024cd` |
| 3 | `land_0F` | `4ffb3328614b5406` | `772ef30c2048fe0f` |
| 4 | `land_07` | `d465ceafe6858c15` | `76c71b603eecd777` |
| 5 | `or_eq_add` | `40b1292e84044423` | `bd1d2ab02b9bd06a` |
| 6 | `assemble2` | `24660a9f84071c06` | `dd58e18bc85c710e` |
| 7 | `assemble3` | `9e61b10932d6f06c` | `d8162d8651e7c012` |
| 8 | `assemble4` | `0f7ce2708aee7f09` | `3d5251b63f169e1e` |
| 9 | `inByteRange_eq_true` | `031332525fac5827` | `2a79282ed2db4adf` |
| 10 | `inByteRange_eq_false` | `e2342acaac60e7d3` | `77128728ca08a7b2` |
| 11 | `isScalar_natCast` | `fd19a64ace1b6468` | `b29dd6621c7df279` |
| 12 | `isScalar_of_bounds` | `e164086ab0f51c49` | `e2e8c82c50a2f2a2` |
| 13 | `scalars_cons` | `0e197c22a4602883` | `4b711048ae60a4eb` |
| 14 | `scalars_of_cons` | `60aa75e8bdf03846` | `9bb366b96a3be64c` |
| 15 | `scalars_take` | `ae33a943f2715e07` | `7842b1df77eff3de` |
| 16 | `utf8Units_pos` | `f4c9bc18a557a73b` | `8efe27de3dfad4d4` |
| 17 | `utf8Units_ge_two` | `b80276af324fea99` | `73af58c699fcb201` |
| 18 | `utf8Bytes_length` | `a02db2b60aca0e52` | `3ab4c6b33635c4df` |
| 19 | `utf8Encode_append` | `158f5aa3a6767857` | `17283348736c80e1` |
| 20 | `utf8Bytes_natCast_2` | `704b350f6e2e612e` | `4dbf962593d23e7c` |
| 21 | `utf8Bytes_natCast_3` | `f5444f5826a5abe5` | `106f6d433d78f053` |
| 22 | `utf8Bytes_natCast_4` | `cce08956a90e4211` | `4a5deb3f2449ca0a` |
| 23 | `utf8Bytes_shape` | `01750e51d775d78f` | `0f5069fea6b28060` |
| 24 | `countP_notCont_cont` | `e47a1acc53a825a5` | `ba9bfa2258b9f6c3` |
| 25 | `countP_notCont_utf8Bytes` | `934083045f2d658a` | `0772140e5c0025b7` |
| 26 | `countP_notCont_utf8Encode` | `5f53bec86cc95814` | `a260c3866678252b` |
| 27 | `ascii_of_encode_ascii` | `a2d48f259c017834` | `4eaa3895998ada94` |
| 28 | `utf8Excess_pos` | `205f9c48e5b18acf` | `c539d8f95696a1ac` |
| 29 | `sumWidth_utf8Units` | `43c6c3911eaf98b4` | `017baf9ff80e17b5` |
| 30 | `leadStart_utf8Encode` | `d1cb6cc29a34a093` | `e450380c0e549c00` |
| 31 | `bytesFindSub_nil_needle` | `ee88f169bc49ddfc` | `a756307170e98e7c` |
| 32 | `bytesFindSub_cons_cont` | `17b8fa6ac55cbcd9` | `89def81c30815ae4` |
| 33 | `bytesFindSub_cont_prefix` | `01dd4d9137a9e435` | `26155988782fe88c` |
| 34 | `bytesFindSub_bytes_append` | `f0af7e52f6b4ebc4` | `6811cae9362a46e1` |
| 35 | `utf8Decode_bytes_append` | `7e668679edefbc81` | `ccfa7ae3fc30e84e` |
| 36 | `utf8Decode_encode_append` | `736336566a11b2e9` | `8b8e2fa4584773c0` |
| 37 | `bytes3_of_cols` | `82bea0ecfa86a535` | `7eec22f4c68f1d6e` |
| 38 | `bytes4_of_cols` | `1b8200b7f5dc6f3f` | `0a07064419813a4e` |
| 39 | `utf8Decode_canonical` | `0d51f7a140e2ea25` | `aabcaa538bf6eaad` |
| 40 | `isPrefixOf_encode` | `1b2d7cec013303a3` | `74f5ddc359fb2771` |
| 41 | `u8FindSub_eq_smFindSub_map_aux` | `a8b8dd7e2f80c043` | `d11ddb53584dc35a` |
| 42 | `utf8Len_eq_length_add_excess` | `e4cb582410939cf1` | `cf63550c09b9ca65` |
| 43 | `utf8Encode_length` | `88b293d8148d2ffa` | `47eee790e2efc881` |
| 44 | `utf8Encode_prefix_determinism` | `0c7d8d89351e12b0` | `a9317589fc18a64e` |
| 45 | `cpOffset_utf8Len_take` | `e7e539bcc0a4cfd0` | `0ae13376556dbccf` |
| 46 | `u8FindSub_eq_smFindSub_add_excess` | `af027139360628b9` | `4705d3604a834c1e` |
| 47 | `u8FindSub_eq_smFindSub_map` | `ce59fd7b326fe7b7` | `d11ddb53584dc35a` |
| 48 | `bytesFindSub_utf8Encode` | `54997348220d11d9` | `3fb3c8674eb8a373` |
| 49 | `utf8ByteOffset_eq_smFindSub_add_excess` | `c0857d683757cc55` | `234c0a8cb6aff6fa` |
| 50 | `widthLaw_utf8Units` | `bdb363596c8c9522` | `5b4673b473468340` |
| 51 | `smFindSub_ne_utf8Byte_nonascii` | `1f2313f81ec7ba50` | `8640722be02a251a` |
| 52 | `utf8ByteOffset_gt_of_nonascii` | `4d59e3f85465d326` | `5b310b56c85b1c7a` |
| 53 | `utf8FindConv_faithful` | `90d50e4b2ebba67d` | `2357dd64dd8cc515` |
| 54 | `u8FindSub_eq_smFindSub_ascii` | `f04cbaae4b278a3f` | `95ea5ef217a01dee` |
| 55 | `cpOffset_ascii` | `f6e03d8396c7e6df` | `6721243ec718e3ff` |
| 56 | `utf8Find_ascii_fast_path` | `faea045e6214c2bb` | `fe83b60b81195d4a` |
| 57 | `utf8FindKernel_faithful` | `b182d068586a3008` | `8132a235fe17d3c2` |
| 58 | `utf8Decode_utf8Encode` | `1a74e42e0d85e202` | `9016cbdbb0248145` |
| 59 | `roundTrip_utf8Encode` | `a9718a43fe3fde33` | `5b068d377dffc569` |
| 60 | `utf8Decode_eq_some_iff` | `6f23f43103e0c306` | `75f6e3ba4efd5bff` |
| 61 | `utf8Encode_injective` | `beeb3b09ec67f119` | `500004b20ffb49cc` |
| 62 | `utf8Decode_nonneg` | `d2aeec323be13270` | `89bacd903b6fdbfd` |
| 63 | `decodeCanonical_utf8Decode` | `6e112831f58245d7` | `e8fff0d74965f749` |
| 64 | `isCont_eq_inByteRange` | `6471bacfbb1ec19f` | `13fe1b80186146f0` |
| 65 | `isCont_eq_mask` | `f87b9831debed4ce` | `fbf03d93412ba93c` |
| 66 | `utf8ByteIndex_stub_fails` | `e427076738ee6d12` | `9c3cbe41c24a145c` |
| 67 | `lyingFlag_stub_fails` | `7aaa297ad0d2b144` | `8da43e8cc754cd9d` |
| 68 | `utf16Offset_stub_fails` | `1c6e8823fdc0e64a` | `8760f89dfc6763a0` |
| 69 | `contCount_stub_fails` | `f34c912608a0c0d6` | `6104239d98c2936b` |
| 70 | `utf8ByteIndex_longNeedle_stub_fails` | `ffa865040a63289f` | `9c3cbe41c24a145c` |
| 71 | `utf16Width_stub_fails` | `1bf0bfe4d1a09e40` | `ed1546dc60fd8c95` |
| 72 | `unitWidth_stub_fails` | `1f397622ab0dae8c` | `15b8e4e4e8d0148b` |
| 73 | `width3Boundary_stub_fails` | `cce64da8b97d432a` | `6eb668fad3e31540` |
| 74 | `width4Boundary_stub_fails` | `02f50d55e2abb534` | `6072e9c9dcbf052a` |
| 75 | `permutedEncoder_stub_fails` | `9bd6c911f022125d` | `27aac377899f2ded` |
| 76 | `overlongAccepting_stub_fails` | `5764265cbb550a60` | `99ce6537c934a4f0` |
| 77 | `surrogateAccepting_stub_fails` | `fb79b0c71df3bc66` | `10100744bbca060e` |

Approved statements = rows 42–77 of this table: 42–65 are the 21 numbered statements plus `isCont_eq_mask` (N3),
`utf8Decode_nonneg` (Q3) and `decodeCanonical_utf8Decode` (Q8); 66–77 are the 12 `*_stub_fails` (M1–M4, **M12 (r4)**,
M5–M9, M10–M11 (Q8)). Rows 1–41 are §3b infrastructure (`land_*`, `or_eq_add`, `assemble*`, `inByteRange_eq_*`,
the scalar helpers, `utf8Bytes_shape`, the `countP` lemmas, `leadStart_utf8Encode`/`bytesFindSub_*`,
`utf8Decode_bytes_append`, `utf8Decode_encode_append`, `bytes{3,4}_of_cols`, `utf8Decode_canonical`,
`isPrefixOf_encode`, `u8FindSub_eq_smFindSub_map_aux`). (r4 note 4: the r3 text said "rows 36–70 / 1–35"; the
table had 41 infrastructure rows from the start, so the approved block was always 42–76 — corrected here, and
77 is the r4 addition.)

| # | definition (whole declaration) | text hash (sha256[:16]) | kernel TYPE+VALUE hash |
|---|---|---|---|
| D1 | `IsScalar` | `db6948a6d0d3a665` | `b8146e178f8ea517` |
| D2 | `instance (c : Int) : Decidable (IsScalar c)` | `9851dc15989f7590` | `67bf7ecad22888a0` |
| D3 | `Scalars` | `0019618259143dd8` | `4798f05c6d6cb4ea` |
| D4 | `instance (cps : List Int) : Decidable (Scalars cps)` | `3f4b35a3d0981f2e` | `95db652032e2ea02` |
| D5 | `utf8Units` | `6eac1855e2bbef4f` | `50de26545b010237` |
| D6 | `utf8Bytes` | `502f46890f58cf77` | `0c00aba3293d4435` |
| D7 | `utf8Encode` | `d7c188c8434d9182` | `4d6c90dab1b4299c` |
| D8 | `utf8Len` | `b7424628e1fabcd1` | `3e54ac511cf15d67` |
| D9 | `utf8Excess` | `c8c5dd747a2e1f9b` | `a4ea47d494216cc2` |
| D10 | `sumWidth` | `28e212535ee065e7` | `dfef6b6870946863` |
| D11 | `isCont` | `2fbc1afbe2c6b268` | `ca34c95f585a407e` |
| D12 | `cpOffset` | `edaf30864e7d5c58` | `98579df51e5b081d` |
| D13 | `inByteRange` | `1cfee972d18a3045` | `ca5795ce5697fc23` |
| D14 | `utf8Decode` | `1e8a8da9a42a3dc0` | `5108ec7eae1d8ea7` |
| D15 | `utf8DecodeU8` | `b1c427d5ca8c6de8` | `8d2d81b3ea631bf0` |
| D16 | `bytesFindSub` | `a4f1bcbbf7316140` | `a7b418676bf7522f` |
| D17 | `u8FindSub` | `cd3b610a62886e57` | `f41e66075eeed85b` |
| D18 | `utf8FindFast` | `caf9d0a680b1b2ad` | `be9abd4acfb0363e` |
| D19 | `utf8FindConv` | `0d2001b5cfbd7828` | `2a6cd2d7b0e7b520` |
| D20 | `utf8FindKernel` | `158917d20bd9461c` | `d8fc6b2f595c8ea0` |
| D21 | `WidthLaw` | `66a4f62eab38bf1e` | `a2d5eaf2415456a2` |
| D22 | `FindFaithful` | `cc6b1036a2612f78` | `9d1009c7bb0e7939` |
| D23 | `RoundTrip` | `085797f4ce0f6b0c` | `43c0d82111a09795` |
| D24 | `DecodeCanonical` | `1852b0716e3a0e78` | `cda6b84c2d9f3db5` |
| D25 | `LeadStart` | `e311523e2b294d40` | `95fb507002851b14` |
| D26 | `utf8UnitsBad3` | `ca71a4d6ad82b95a` | `d133a05bbda64cc5` |
| D27 | `utf8UnitsNo4` | `501e8420f87f5ce1` | `62ecee6e22f41b27` |
| D28 | `perm1234` | `c56fba8596ef8ef9` | `3438ed0c5d8fd1b1` |
| D29 | `permutedEncode` | `4a5392062bb093f2` | `9689c9700031ddf0` |
| D30 | `utf8DecodeOverlong` | `98a415fab03af638` | `66f1d1e8ca9f2927` |
| D31 | `utf8DecodeSurrogate` | `da0e640ad9a4fa34` | `a067a38709b13973` |

D1–D23 and D26–D29 are the 27 definitions of the approval commit `1edb349f` (unchanged); D24, D25, D30, D31 are the
r3 additions. The two `instance` rows are the `Decidable` instances the `decide` refutations run on.

### 8.1 (r5) The KERNEL lock — hashing MEANING, not text (the B1 CLASS, independent review r5)

**Why the text lock is not enough.** Both `LOCK` and `DEF_LOCK` hash TEXT regions chosen by an extractor (`theorem …
:=`; a column-0 `def` up to the next column-0 line). Meaning placed OUTSIDE those regions weakens the approved headline
with every text gate GREEN and `lake env lean` exit 0. The reviewer's two witnesses, now the drills **V2** and **V3**:

* **V2** — a column-0 continuation line `∨ 3 ≤ needle.length` after `FindFaithful`'s body (plus the one-token proof
  repair `left` an agent-prover would make so the file compiles). The extent rule stops at the next column-0 line, so
  `DEF_LOCK` is GREEN; `#print FindFaithful` shows `… = smFindSub hay needle ∨ 3 ≤ needle.length`, and headline 16 then
  says nothing about any needle of length ≥ 3. A `private theorem` helper is likewise invisible to the `^theorem`
  extractor.
* **V3** — `variable (hVacuous : ∀ c : Int, c < 0x80)` + `include hVacuous in` before the headline. The theorem text is
  untouched (`LOCK` GREEN); the kernel type becomes `(∀ c : Int, c < 128) → FindFaithful utf8FindKernel`, i.e. vacuous.

The threat model is honest mistakes and agent-prover shortcuts (L14), not a hostile maintainer; both are inside it.

**ROOT FIX — lock the ELABORATED KERNEL TERMS (layer 0c).** Lean itself (`KERNEL_DUMP_LEAN`, a `#eval` meta command
run with `lake env lean` on a file that imports the freshly built module) walks `env.constants` and emits, for EVERY
constant whose user-facing name lies under `Utf8Deviation.` (private names unwrapped with `privateToUserName?`, so
`private` is as visible as public; `include`-generated hypotheses and anonymous instances are constants like any
other): kind, universe parameters, the **TYPE**, and for a def/opaque the **VALUE**, each as the structural `repr` of
the kernel `Expr` with binder names and `mdata` erased (alpha-renaming and hygiene renumbering are not meaning; binder
info, literals, constants, levels and structure are). Python hashes `kind \ levelParams \ type \ value` to sha256[:16].

**The rule (stated once, applied deterministically).** A module constant is *user-visible* if its user name has one
component below `Utf8Deviation` (`Utf8Deviation.X`), or if any later component is not a generated component
(`^(_.*|match_\d.*|eq_\d+|eq_def|eq_unfold|induct|splitter|else_eq)$`); otherwise it is *generated*.
**LOCKED** = every user-visible constant (CHANGED / REMOVED / ADDED → RED; a theorem contributes its TYPE only — proofs
stay free, L2) ∪ every generated constant REACHABLE from a user-visible type or def-value through module constants (the
matchers `X.match_N`, the recursion functionals `X._f`, `_sparseCasesOn_N`, the instances' `_aux_1` — the kernel-level
meaning of `utf8Decode` IS `utf8Decode.match_1`'s body, which a pattern-literal edit can change while the def's own
value `Expr` stays put). **EXEMPT** = generated constants reachable from no user-visible type/value: `_proof_N_M` /
`_simp_N_M` auxiliaries of theorem proofs, on-demand equation lemmas (`eq_N`, `eq_def`, `induct`, `else_eq`),
`split`-generated `match_N.splitter`s, the `_unsafe_rec` / `_sunfold` compiled twins. They are exempt because they
carry no meaning beyond a LOCKED parent and they appear and disappear with PROOF edits, which must stay free.
Imported constants (`PythExpandVerify.smFindSub`, …) are NOT locked here: this lock pins only the REFERENCE to
them (name and levels) inside every type and value. Their definitions are checked by that module's own gate,
`spec_lean_drift.py`, which is a BEHAVIOURAL differential (the Lean defs executed against their Python
transliterations on a shared corpus), not a kernel-term lock (#564 N5).

**Counts at HEAD (recorded 2026-10-08, r5):** 381 module constants → **127 locked** = 108 user-visible (**77 theorem
types** + **31 def/instance types+values** — exactly the `LOCK` and `DEF_LOCK` inventories, so no user declaration is
seen by one lock and not the other) + 19 reachable generated (table below); 254 exempt proof-plumbing. The kernel hash
of every user-visible constant is the fourth column of the two tables above.

**Second layer, cheap and fail-closed — the column-0 GRAMMAR allowlist (0b).** After comments and docstrings are
blanked (nested `/- -/`, `--`, string literals respected), every non-blank column-0 line must match one of:
`theorem <name>`, `def <name>`, `instance …`, `#guard …`, `#guard_msgs in #print axioms <name>`, `#print axioms <name>`,
`set_option <opt> <val> in`, or the exact lines `import PythExpandVerify` / `namespace Utf8Deviation` /
`open PythExpandVerify` / `end Utf8Deviation`. Names are plain identifiers (no `.`), so every user constant is
`Utf8Deviation.<name>` and the rule above is exact. Anything else — `variable`, `include`, `omit`, `section`,
`private`, `protected`, `@[`, `attribute`, `notation`, `macro`, `local`, `noncomputable`, `abbrev`/`structure`/
`inductive`/`example`/`#eval`/`#check`, a bare continuation line — is RED. 0b reads lines AT COLUMN 0 ONLY: an
indented line is not read by it, so an indented command passes 0b (#564 N2). (0b is the cheap first catch; 0c, not
0b, is the meaning lock: the kernel drills are judged with 0a/0b ignored.)

**Provenance of the recorded kernel table — checked, not asserted** (`--kernel-diff 1edb349f`: the approval commit's
file is taken with `git show`, compiled standalone with the dump appended, and its locked set diffed against HEAD's;
nothing is checked out):

```
[kernel-diff] 1edb349f: {'constants': 88,  'user_visible': 57,  'reachable_generated': 17, 'exempt': 14,  'theorems': 30, 'defs': 27}
[kernel-diff] HEAD :     {'constants': 381, 'user_visible': 108, 'reachable_generated': 19, 'exempt': 254, 'theorems': 77, 'defs': 31}
ADDED   47 theorems  = M12 `utf8ByteIndex_longNeedle_stub_fails` + the 2 Q8 stubs (`overlongAccepting_` / `surrogateAccepting_stub_fails`)
                       + `decodeCanonical_utf8Decode` (Q8) + the 43 §3b proof-infrastructure lemmas (land_*, assemble*, …)
ADDED    4 defs      = DecodeCanonical, LeadStart, utf8DecodeOverlong, utf8DecodeSurrogate (the r3 Q8/§3b additions) + their 2 `_f`
CHANGED  1 theorem   = utf8Encode_length  d8373904632d1050 -> 47eee790e2efc881  — the r3-APPROVED Q7 strengthening (the
                       `Scalars cps` hypothesis DROPPED; §6 "the reviewer's optional strengthening is taken", §9 row 2)
REMOVED  0;  73 locked constants hash-identical (all 27 approval-commit defs + their matchers, 29 of the 30 approval theorems)
[kernel-diff] HEAD standalone dump == HEAD import-mode dump: True   (the drill mechanism measures what the lock checks)
```
So the recorded kernel meaning is the approval commit's, plus exactly the r3-approved additions/strengthening and M12.

**Paired controls of the kernel layer (H4), in-run on every gate run and explicit via `--drill`.** V2 and V3 are
compiled standalone (the mutant text + the dump), their locked set compared with `KERNEL_LOCK`, and each MUST be
`KERNEL CHANGED` on its target with 0a/0b ignored; the UNMUTATED source compiled the same way MUST match `KERNEL_LOCK`
(else a drill RED would prove nothing); any miss is `PAIRED CONTROL FAILED` and the run is RED. In-run lines (r5):
```
[lock] 0c kernel: 127 locked kernel constants match (108 user-visible: 77 theorem types + 31 def/instance types+values; 19 reachable generated; 254 exempt proof-plumbing of 381 module constants).
[lock] paired control: drill v2-col0-continuation -> RED on grammar (as required)
[lock] paired control: drill v3-include-vacuous-hyp -> RED on grammar (as required)
[lock] kernel-drill control: the unmutated source, compiled standalone, matches KERNEL_LOCK
[lock] paired control: drill v2-col0-continuation -> KERNEL CHANGED Utf8Deviation.FindFaithful (0c alone; RED as required)
[lock] paired control: drill v3-include-vacuous-hyp -> KERNEL CHANGED Utf8Deviation.utf8FindKernel_faithful (0c alone; RED as required)
```
Explicit `--drill all` (exit 1 = every drill RED as required; per-layer verdicts, transcript at r5):
```
*** LOCK DRILL weaken-findfaithful (in-memory mutant; the file is untouched) ***
[lock] CHANGED: definition FindFaithful: hash ff7c9676ec831dc4 != locked cc6b1036a2612f78
[lock] drill weaken-findfaithful 0a text   : CHANGED (RED)
[lock] drill weaken-findfaithful 0b grammar: GREEN
[lock] drill weaken-findfaithful: RED as required
*** LOCK DRILL widen-isscalar (in-memory mutant; the file is untouched) ***
[lock] CHANGED: definition IsScalar: hash 44446b948f170235 != locked db6948a6d0d3a665
[lock] drill widen-isscalar 0a text   : CHANGED (RED)
[lock] drill widen-isscalar 0b grammar: GREEN
[lock] drill widen-isscalar: RED as required
*** LOCK DRILL utf8bytes-constant (in-memory mutant; the file is untouched) ***
[lock] CHANGED: definition utf8Bytes: hash f8fcaec325e9a155 != locked 502f46890f58cf77
[lock] drill utf8bytes-constant 0a text   : CHANGED (RED)
[lock] drill utf8bytes-constant 0b grammar: GREEN
[lock] drill utf8bytes-constant: RED as required
*** LOCK DRILL v2-col0-continuation (in-memory mutant; the file is untouched) ***
[lock] GRAMMAR: line 317: column-0 text outside the allowlist: '∨ 3 ≤ needle.length'
[lock] drill v2-col0-continuation 0a text   : GREEN -- blind, as the review showed
[lock] drill v2-col0-continuation 0b grammar: RED
[lock] KERNEL CHANGED: Utf8Deviation.FindFaithful (def): kernel hash 39901289bba3d032 != locked 9d1009c7bb0e7939 -- type or VALUE changed
[lock] drill v2-col0-continuation 0c kernel : KERNEL CHANGED Utf8Deviation.FindFaithful (RED, 0a/0b ignored)
[lock] drill v2-col0-continuation: RED as required
*** LOCK DRILL v3-include-vacuous-hyp (in-memory mutant; the file is untouched) ***
[lock] GRAMMAR: line 991: column-0 text outside the allowlist: 'variable (hVacuous : ∀ c : Int, c < 0x80)'
[lock] GRAMMAR: line 992: column-0 text outside the allowlist: 'include hVacuous in'
[lock] drill v3-include-vacuous-hyp 0a text   : GREEN -- blind, as the review showed
[lock] drill v3-include-vacuous-hyp 0b grammar: RED
[lock] KERNEL CHANGED: Utf8Deviation.utf8FindKernel_faithful (thm): kernel hash 1e77b21ccb21f2f7 != locked 8132a235fe17d3c2 -- the THEOREM'S TYPE changed
[lock] drill v3-include-vacuous-hyp 0c kernel : KERNEL CHANGED Utf8Deviation.utf8FindKernel_faithful (RED, 0a/0b ignored)
[lock] drill v3-include-vacuous-hyp: RED as required
$ py -3.14 verification/spec_lean_drift_utf8.py --drill all   -> exit 1 (as required)
```

| generated constant reached from a user-visible one | kernel hash |
|---|---|
| `Utf8Deviation.bytesFindSub._f` | `2d7223023b79500a` |
| `Utf8Deviation.bytesFindSub.match_1` | `f7f9b56570eed7f3` |
| `Utf8Deviation.instDecidableIsScalar._aux_1` | `f8a07a03afee3c5f` |
| `Utf8Deviation.instDecidableScalars._aux_1` | `8a7ff420b78f53d7` |
| `Utf8Deviation.sumWidth._f` | `81ca2a20d7bb420b` |
| `Utf8Deviation.u8FindSub._f` | `7392d1fe2ee14c84` |
| `Utf8Deviation.u8FindSub.match_1` | `1f8fdb8345086ab3` |
| `Utf8Deviation.utf8Decode._f` | `38d99ec12663edf5` |
| `Utf8Deviation.utf8Decode._sparseCasesOn_3` | `d74e7fa05aca7de3` |
| `Utf8Deviation.utf8Decode.match_1` | `9c2ed88e93dab0fa` |
| `Utf8Deviation.utf8Decode.match_3` | `5c0a195778694ab7` |
| `Utf8Deviation.utf8Decode.match_6` | `3b83502812cb9984` |
| `Utf8Deviation.utf8Decode.match_8` | `fc800be04e444ebf` |
| `Utf8Deviation.utf8DecodeOverlong._f` | `c54a6261fe101f37` |
| `Utf8Deviation.utf8DecodeSurrogate._f` | `8c5a49bd877d7a9b` |
| `Utf8Deviation.utf8Encode._f` | `eff9d6a549520e4a` |
| `Utf8Deviation.utf8Encode.match_1` | `be93a5eae71c68fc` |
| `Utf8Deviation.utf8Excess._f` | `b9718c89c976f618` |
| `Utf8Deviation.utf8Len._f` | `6a138aa625f40e33` |


---

## 9. (r3) PHASE-2 PROOF RECORD — what is proved, with what trust base

**Headline:** 8 `utf8ByteOffset_eq_smFindSub_add_excess` — `[propext, Quot.sound]`; 16 `utf8FindKernel_faithful`
— `[propext, Quot.sound]`; 19 `utf8Decode_eq_some_iff` — `[propext, Quot.sound]`.

| statement | status | `#print axioms` (pinned by `#guard_msgs`) |
|---|---|---|
| 1 `utf8Len_eq_length_add_excess` | proved | `[propext, Quot.sound]` |
| 2 `utf8Encode_length` (Scalars dropped, Q7) | proved | `[propext, Quot.sound]` |
| 3 `utf8Encode_prefix_determinism` | proved | `[propext, Quot.sound]` |
| 4 `cpOffset_utf8Len_take` | proved | `[propext, Quot.sound]` |
| 5 `u8FindSub_eq_smFindSub_add_excess` | proved | `[propext, Quot.sound]` |
| 6 `u8FindSub_eq_smFindSub_map` | proved | `[propext, Quot.sound]` |
| 7 `bytesFindSub_utf8Encode` | proved | `[propext, Quot.sound]` |
| **8** `utf8ByteOffset_eq_smFindSub_add_excess` | **proved** | `[propext, Quot.sound]` |
| 9 `widthLaw_utf8Units` | proved | `[propext, Quot.sound]` |
| 10 `smFindSub_ne_utf8Byte_nonascii` | proved | `[propext, Quot.sound]` |
| 11 `utf8ByteOffset_gt_of_nonascii` | proved | `[propext, Quot.sound]` |
| 12 `utf8FindConv_faithful` | proved | `[propext, Quot.sound]` |
| 13 `u8FindSub_eq_smFindSub_ascii` | proved | `[propext, Quot.sound]` |
| 14 `cpOffset_ascii` | proved | `[propext, Quot.sound]` |
| 15 `utf8Find_ascii_fast_path` | proved | `[propext, Quot.sound]` |
| **16** `utf8FindKernel_faithful` | **proved** | `[propext, Quot.sound]` |
| 17 `utf8Decode_utf8Encode` | proved | `[propext, Quot.sound]` |
| 18 `roundTrip_utf8Encode` | proved | `[propext, Quot.sound]` |
| **19** `utf8Decode_eq_some_iff` | **proved** | `[propext, Quot.sound]` |
| 20 `utf8Encode_injective` | proved | `[propext, Quot.sound]` |
| 21 `isCont_eq_inByteRange` | proved | `[propext, Quot.sound]` |
| N3 `isCont_eq_mask` | proved (`decide`, 256 bytes) | `[propext]` |
| Q3 `utf8Decode_nonneg` | proved | `[propext, Quot.sound]` |
| Q8 `decodeCanonical_utf8Decode` | proved | `[propext, Quot.sound]` |
| M1–M8 `*_stub_fails` | proved (`decide` at the witness) | none |
| **M12 (r4)** `utf8ByteIndex_longNeedle_stub_fails` | proved (`decide` at the length-2 needle witness) | none |
| M9 `permutedEncoder_stub_fails` | proved | `[propext]` (the `Scalars` witness is decided) |
| M10 `overlongAccepting_stub_fails`, M11 `surrogateAccepting_stub_fails` | proved | `[propext]` |

Footprint histogram over all 77 declarations: 51 × `[propext, Quot.sound]`, 15 × `[propext]`, 11 × axiom-free;
**0 × `Classical.choice`**, 0 × native evaluation, 0 × proof hole. `Classical.choice` is a review flag (§1) and it
was AVOIDED, not justified: it had entered (26 declarations in the first green build) only through (i) `omega`
discharging a CONJUNCTION or IFF goal — `Decidable.byContradiction` on the compound — fixed by splitting such
goals by hand (`exact ⟨by omega, by omega⟩`), (ii) the core `Nat.and_two_pow_sub_one_eq_mod` — replaced by
byte-bounded mask lemmas closed by `decide` over the 256 values (`land_3F/1F/0F/07`, every masked operand in the
decoder is a byte), (iii) the core `List.countP_eq_zero` — replaced by a 5-line induction. `maxRecDepth` is raised
to 100000 for the five 256-case `decide`s only (a recursion-depth limit of `Nat.decidableBallLT`, not a heartbeat
limit; L10).

**Proof architecture (§3b of the .lean).** The decoder's RFC-3629 mask-and-shift arithmetic is bridged to the
encoder's Table 3-6 `/`/`%` arithmetic by `x &&& (2^k − 1) = x % 2^k` on bytes and `a ||| b = a + b` for
disjoint-bit operands (`or_eq_add`, from core `Nat.shiftLeft_add_eq_or_of_lt`), assembled per width
(`assemble2/3/4`). `utf8Bytes_shape` (an encoded scalar is a non-continuation lead byte followed by continuation
bytes only; lead ASCII iff scalar ASCII) is UTF-8 self-synchronisation; it gives `bytesFindSub_bytes_append` (the
literal byte search consumes one code point as ONE step of width `utf8Units d`), hence 7 and the whole §4b/§4c
family. `utf8Decode_bytes_append` (four width cases) gives the round trip 17; `utf8Decode_canonical` — induction
along the decoder's own case split `utf8Decode.induct`, 12 cases — gives the `→` half of 19 (each accepting case:
the lead-byte range fixes the width, the second-byte column excludes overlong/surrogate/> U+10FFFF, and the value
re-encodes to the consumed bytes via `bytes3_of_cols`/`bytes4_of_cols`). `isPrefixOf_encode` (byte-prefix ⇔
code-point-prefix on scalars) is proved THROUGH the decoder (`utf8Decode_encode_append`), which is why 3 needs no
separate injectivity argument. The decoder-independence check of §1.5 holds: no proof of 17/19 unfolds encoder and
decoder to a common normal form; the bridge lemmas are the only shared arithmetic, and they are about `Nat`.

### 9.1 Gate evidence (2026-10-08, Windows, Lean v4.31.0, CPython 3.14.7; re-run at r4 — the numbers below are the r4 run)

```
$ cd verification && lake build Utf8Deviation
✔ [8/9] Built Utf8Deviation (9.6s)     -- zero warnings from this module; 77 #guard_msgs pins + 139 #guard lines checked; 0 sorry
Build completed successfully (9 jobs).

$ PYTHONIOENCODING=utf-8 python comparator/whole_tree_axiom_gate.py gate --no-build
covered 19 built modules: … PythExpandVerify RoutingSoundness RpcBoundary TierAData Union7 Union8 Utf8Deviation
MODULE Utf8Deviation 381
GATE PASSED: 10376 decls across 19 modules — kernel-replayed; every axiom footprint ⊆ pinned; no user-declared
axioms; no unsafe; imports ⊆ Init∪covered. (12 benign partial + 202 recursion companions + 0 implemented_by/extern)
completeness: 19 source modules, 833 source theorems/lemmas, 5103 checked theorems reported by gate.
LEAN_PIN theorems=833 kernel_checked_decls=10376 sorry_decls=0 pinned=[Classical.choice, Quot.sound, propext] modules=19
OK: whole-tree axiom gate (kernel-replayed) + coverage + completeness passed.
(r4 note: run it ALONE — while another process's `lake build` rewrites the .olean the gate reports a transient
 COVERAGE/COMPLETENESS FAILED; the sequential re-run is the one above.)

$ python comparator/axiom_footprint.py gate --no-build
OK: 0 sorry/admit/axiom/native_decide across all verification/*.lean.
OK: axiom footprint (union over headline+witness decls) = {Classical.choice, Quot.sound, propext} subset of pinned.
$ python comparator/axiom_footprint.py check --no-build
check OK: formalization.yaml matches the source

$ py -3.14 verification/spec_validate_utf8find.py --quick            (16 s)
corpus: pairs=20016 checks=302313 failures=0 (pairs with |needle|>=2: 5501)
exhaustive: {'E1/E2a/E2b scalars': 1112064, 'E3 1-&2-byte seqs': 65792, 'E4 3-byte E0..EF': 1048576,
             'E5 4-byte grid': 409600, 'E6 truncations': 17651, 'E7 witnesses+random+corrupted': 150020} failures=0
domain counts: all legs at their expected sizes
  M1 utf8ByteIndex 3076  M2 lyingFlag 3076  M3 utf16Offset 1390  M4 contCount 2796  KILLED
  M12 utf8ByteIndex at |needle|>=2           1623  KILLED
  M5 3076  M6 3076  M7 142  M8 164  KILLED
  M10 overlongAccepting decoder              2050  KILLED
  M11 surrogateAccepting decoder             2050  KILLED
  M9 permutedEncoder (round trip)               2  KILLED   [corpus kills=0; exhaustive-scalar kills=2]
paired control: permuted-encoder E1 RED at exactly U+1234, U+1235 (as required)
total checks=5330144 / RESULT: GREEN | CPython 3.14.7
$ py -3.14 verification/spec_validate_utf8find.py                    (1 m 10 s, FULL = + E5b)
exhaustive: {…, 'E5b 4-byte F0..F4 x 80..BF x 256^2': 20971520, …} failures=0
domain counts: all legs at their expected sizes / M1–M12 KILLED / total checks=26301664 / RESULT: GREEN
$ py -3.14 verification/spec_validate_utf8find.py --quick --mutant permuted-encoder      -> RESULT: RED, exit 1
FAIL E1 utf8Bytes!=chr.encode: U+1234 ours=e1 88 b5 cpython=e1 88 b4   (+ U+1235, + E2b round trip x2)
$ py -3.14 verification/spec_validate_utf8find.py --quick --mutant shrunk-domain         -> RESULT: RED, exit 1   (r4, note 1)
exhaustive: {…, 'E4 3-byte E0..EF': 983040, …} failures=0           <- every remaining input agrees with CPython
FAIL DOMAIN SHRUNK: E4 3-byte E0..EF saw 983,040 inputs, expected 1,048,576 -- the exhaustive claim is false

$ py -3.14 verification/spec_lean_drift_utf8.py --quick              (2 m 51 s at r5: lake build check + layer 0c + 3 standalone drill compiles + 1.1M-scalar Lean fold)
[lock] 0a text: 77 theorem statements + 31 definitions match the approved lock (L2).
[lock] 0b grammar: every column-0 line is on the allowlist.
[lock] 0c kernel: 127 locked kernel constants match (108 user-visible: 77 theorem types + 31 def/instance types+values; 19 reachable generated; 254 exempt proof-plumbing of 381 module constants).
[lock] paired control: drill weaken-findfaithful -> CHANGED definition FindFaithful (RED as required)
[lock] paired control: drill widen-isscalar -> CHANGED definition IsScalar (RED as required)
[lock] paired control: drill utf8bytes-constant -> CHANGED definition utf8Bytes (RED as required)
[drift-utf8] per-case: 2841/2841 agree
[drift-utf8] H1: lean=1176649214165167270 python=1176649214165167270 OK
paired control: permuted-encoder H1 DRIFT as required (python=1640781949628483346 lean=1176649214165167270)
[spec-lean-drift-utf8] statement lock OK; all cases and all exhaustive-domain hashes agree …; paired control RED-as-required.
$ py -3.14 verification/spec_lean_drift_utf8.py                      (1 m 41 s, FULL)
[drift-utf8] H1: … OK   H2: lean=354357484353415480 python=354357484353415480 OK
[drift-utf8] H3: lean=651312287845208822 … OK   H4: lean=1062592517855810501 … OK   H5: lean=690295154018088444 … OK
$ py -3.14 verification/spec_lean_drift_utf8.py --drill all          -> exit 1 (each drill CHANGED; transcript in §8)
$ py -3.14 verification/spec_lean_drift_utf8.py --quick --mutant-python permuted-encoder  -> exit 1
[DRIFT] permutedEncode [0x1234]: python='[225,136,180]' lean='[225,136,181]'   (+ its decode row)
[drift-utf8] per-case: 2839/2841 agree
[drift-utf8] H1: lean=1176649214165167270 python=1640781949628483346 DRIFT
```
(H1 changed from r2's `1135272876488836405` because it now also folds `utf8Encode [c]` — N1; H2–H5 are unchanged.)

---

## 10. (r3) GATE WIRING (owner decision Q9 b) — where each leg runs, and its paired control

| layer | command | where | runtime | paired negative control |
|---|---|---|---|---|
| quick drift: statement + definition + KERNEL lock (+ grammar allowlist) + per-case + H1 | `spec_lean_drift_utf8.py --quick` | `scripts/lean_gate.sh` (release.sh Phase 3, every gate run) | 2 m 51 s (r5; ~70 s of it is layer 0c + the kernel drills' 3 standalone compiles) | IN-RUN: Python H1 with the permuted encoder MUST ≠ Lean H1 (`PAIRED CONTROL FAILED` otherwise); IN-RUN (r4): the three lock drills (weakened `FindFaithful`, widened `IsScalar`, changed `utf8Bytes` constant) MUST each report `CHANGED definition …`; manual `--mutant-python permuted-encoder` → DRIFT, `--drill all` → exit 1 |
| quick validator: corpus + E1–E7 + domain counts | `spec_validate_utf8find.py --quick` | `scripts/lean_gate.sh` | 16 s | IN-RUN: the shared `e1_scan` with the permuted encoder MUST report exactly {U+1234, U+1235}; every exhaustive leg's input count MUST equal `EXPECTED_DOMAIN` (r4); manual `--mutant permuted-encoder` → RED, `--mutant shrunk-domain` → RED |
| full drift: the three-layer lock + per-case + H1–H5 | `spec_lean_drift_utf8.py` | `scripts/release.sh` Phase 6 (scrubbed mirror; fresh `lake build` there) | 1 m 41 s (+ the mirror's full Lean build) | same in-run controls |
| full validator: + E5b (21M) + domain counts | `spec_validate_utf8find.py` | `scripts/release.sh` Phase 6 | 1 m 10 s | same in-run controls |

Registry rows (`scripts/gate_registry.py`): `spec-lean-drift-utf8-quick`, `spec-validate-utf8-quick`
(entrypoint `lean_gate.sh`), `spec-lean-drift-utf8`, `spec-validate-utf8` (entrypoint `release.sh`), each with the
`("builtin", <script>, "PAIRED CONTROL FAILED")` control (R1), declared as sites in `scripts/gate_manifest.json`.
`scripts/gate_registry.py check`: the four rows pass R1–R9 (83 gates, 62 paired, waiver count unchanged at 21;
r4 re-run: identical verdict — the new drills/counts live INSIDE the four registered scripts behind the same
`PAIRED CONTROL FAILED` control string, so no registry row changes); the only REDs are two PRE-EXISTING
unregistered scripts (`tests/differential/gen_kw_decl_spots.py`, `gen_posarg_spots.py`, present on dev main
`40af280d`, not touched here). `ci.yml` is frozen and untouched; its
pip-gate job has no Lean toolchain, which is why the full layer is a `release.sh` Phase-6 line next to the pip
suite rather than a `pip_suite_gate.sh` step (R5 parity is one-directional, so `lean_gate.sh`-only rows are in
order). `formalization.yaml` is generated single-module (`axiom_footprint.py`, `MODULE = PythExpandVerify`); like
the other sibling modules, `Utf8Deviation` is covered by the whole-tree kernel gate + its own pins, not by a
manifest row — extending the generator to a second module is a separate gate-infra change (follow-up).
