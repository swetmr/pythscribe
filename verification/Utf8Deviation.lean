import PythExpandVerify

/-!
# Utf8Deviation — the UTF-8 analogue of the wave-19 UTF-16 deviation law
(plan/v0.2.10_plan.md §4 "Lean preservation folds", the Strings / A.4 bullet)

## STATUS: PHASE 2 — STATEMENTS APPROVED (2026-10-08, L1) AND PROVED; ZERO PROOF HOLES

The human statement owner approved the phase-1 statements on 2026-10-08 (headline =
8 + 16 + 19; D76 surrogates stay excluded; the independent reviewer's should-fixes
N1–N5, Q3, Q7, Q8 applied in r3 — see `UTF8_DEVIATION_STATEMENTS.md`). Every
statement is LOCKED (L2: its hash is recorded in the .md §8 and checked by
`spec_lean_drift_utf8.py` on every gate run, so a later edit is visible — and so is
EVERY `def`/`instance` of this file, whole declaration hashed, because the headline
`FindFaithful utf8FindKernel` carries its meaning in the Prop `FindFaithful`, not in
the theorem text; B1 of the 2026-10-08 review — and, since r5, so are the ELABORATED KERNEL
TERMS: the type of every theorem and the type and value of every `def`/`instance`, hashed from
Lean's own `Expr` serialisation, because text hashes cannot see meaning placed OUTSIDE the hashed
text — a column-0 continuation line, a `variable`+`include in`, a `private` helper — while the
kernel does; a column-0 grammar allowlist refuses those forms outright) and PROVED: `lake build` has no proof
hole, every declaration carries a `#guard_msgs` footprint pin (§7: laws at most
`[propext, Quot.sound]` — 12 of them `[propext]` only; the M1–M8 and M12 stubs free of any axiom; the M9–M11 stubs
`[propext]`, from deciding their `Scalars`/`DecodeCanonical` witness; no
`Classical.choice`, no native evaluation), and the whole-tree axiom gate
(`comparator/whole_tree_axiom_gate.py`) covers the module. Proof infrastructure
lives in §3b; nothing there is an owner-approved statement.

## The obligation

Tier-3 waves 11/18/19 (`PythExpandVerify.lean`) prove code-point string
semantics for the JS path: the `sm*` reference models (`smFindSub`,
`smFindSub_some_iff`, …) and the EXACT UTF-16 deviation law

    js16FindSub_eq_smFindSub_add_astral :
      smFindSub hay needle = some i →
      js16FindSub hay needle = some (i + smAstralCount (hay.take i))

i.e. the naive-JS code-UNIT offset is the code-POINT offset plus the number of
astral code points before the match, with `smFindSub_ne_js16_astral`
(impossibility) and `smFindSub_eq_js16_bmp` (agreement boundary).

Arrow (the A.4 data-engine backend, spine N-5/N-6/N-7) stores strings as
**UTF-8**. A `find`/`index` kernel over an Arrow buffer naturally computes a
**byte** offset (`memmem` over the encoded bytes). The ONE new obligation is the
UTF-8 analogue of that law: relate the byte offset of a UTF-8 search to the
code-point offset of the `sm*` reference, EXACTLY as the UTF-16 law does for
code units — plus the **ASCII fast path**: when every byte of the buffer is
`< 0x80`, the byte offset IS the code-point offset, so a kernel may skip the
conversion (spine N-6: the flag is computed from the buffer, never trusted).

## Shape (mirrors wave 19, one level down)

| UTF-16 (wave 19, JS)                 | UTF-8 (this file, Arrow)                         |
|--------------------------------------|--------------------------------------------------|
| `utf16Units` (1 or 2)                | `utf8Units` (1, 2, 3 or 4)                        |
| `smAstralCount` (excess = #astral)   | `utf8Excess` (excess = Σ (utf8Units − 1))          |
| `js16FindSub` (re-weighted scan)     | `u8FindSub` (re-weighted scan)                    |
| `js16FindSub_eq_smFindSub_add_astral`| `u8FindSub_eq_smFindSub_add_excess`               |
| `smFindSub_ne_js16_astral`           | `smFindSub_ne_utf8Byte_nonascii`                  |
| `smFindSub_eq_js16_bmp`              | `u8FindSub_eq_smFindSub_ascii`                    |
| (validated vs real `indexOf`, Stage 3)| `bytesFindSub_utf8Encode` — PROVED bridge to the  |
|                                      |  literal byte search (UTF-8 self-synchronisation) |
| —                                    | `utf8Decode_utf8Encode` — the encoder is STANDARD |
|                                      |  UTF-8: round trip through an INDEPENDENT RFC-3629 |
|                                      |  decoder (§1b; the L5 fix)                         |

What is NEW relative to UTF-16 (and why this is not a copy): UTF-8 is a
**prefix code** on scalar values — a lead byte is never a continuation byte —
so a literal byte search for `utf8Encode needle` inside `utf8Encode hay` can
only match at a code-point boundary, and the re-weighted model `u8FindSub` is
then PROVABLY equal to the literal byte search (`bytesFindSub_utf8Encode`).
UTF-16 has no such theorem (a needle starting with a low surrogate can match
inside a pair), which is why wave 19 could only VALIDATE `js16FindSub` against
`indexOf`. Here the bridge is a theorem, and the kernel's `memmem` is bound to
`bytesFindSub` by the differential (binding design in the .md, L8).

The second new piece is the **conversion**: the kernel must return a Python
`int` (a code-point offset), so after the byte search it converts the byte
offset `j` to a code-point offset by counting the NON-continuation bytes in the
first `j` bytes (`cpOffset`). `cpOffset_utf8Len_take` says that conversion is
exact; `cpOffset_ascii` says it is the identity on an all-ASCII buffer, which is
the soundness of the fast path. `utf8FindKernel_faithful` is the end-to-end
statement: byte search ∘ (flag-selected) conversion = CPython `str.find`.

## Honesty tier

MODEL-tier until the A.4 string kernel ships and `utf8_find_shipped_binding.py`
(binding design, .md §4) runs green: the models here are the CONTRACT the kernel
is built to, bound by a differential (shipped kernel == `bytesFindSub`/`cpOffset`
transliteration == CPython), never model↔model only. The ENCODER and DECODER are
bound to CPython EXHAUSTIVELY now (phase 1): `spec_validate_utf8find.py` checks
`utf8Bytes` against `chr(c).encode()` on every one of the 1,112,064 scalars and
`utf8Decode` against `bytes.decode('utf-8')` on every encoding, every 1- and 2-byte
sequence, a structured 3- and 4-byte malformed grid, every truncation and a random
malformed set — and `spec_lean_drift_utf8.py` executes the LEAN definitions over the
same exhaustive domains (hash-compared) so the transliteration cannot drift from
them. Carrier: code points are
`List Int` (the `sm*` carrier, so the theorems compose with wave 19 unchanged);
bytes are `List Nat` with the `0 ≤ b < 0x100` range a consequence of
`IsScalar`, not a type. Non-scalar `Int`s (negative, > U+10FFFF, surrogates) are
OUTSIDE every byte-level theorem's domain via the explicit `Scalars` hypothesis
(Arrow utf8 is valid UTF-8; lone surrogates are refused at the host boundary,
spine N-7) — a stated, witnessed boundary (F10), not a silent one.
-/

namespace Utf8Deviation

open PythExpandVerify

/-! ## 1. The UTF-8 encoding model (standard UTF-8: 1–4 bytes, NO surrogates) -/

/-- Unicode scalar value (Unicode Standard D76): `0 ≤ c ≤ U+10FFFF` and not a
    surrogate (`U+D800..U+DFFF`). UTF-8 is defined on scalar values only
    (D92); Arrow `utf8` buffers are valid UTF-8 (spine N-7). -/
def IsScalar (c : Int) : Prop :=
  0 ≤ c ∧ c ≤ 0x10FFFF ∧ ¬ (0xD800 ≤ c ∧ c ≤ 0xDFFF)

instance (c : Int) : Decidable (IsScalar c) :=
  inferInstanceAs (Decidable (0 ≤ c ∧ c ≤ 0x10FFFF ∧ ¬ (0xD800 ≤ c ∧ c ≤ 0xDFFF)))

/-- Every code point of the string is a scalar value. -/
def Scalars (cps : List Int) : Prop := ∀ c ∈ cps, IsScalar c

instance (cps : List Int) : Decidable (Scalars cps) :=
  inferInstanceAs (Decidable (∀ c ∈ cps, IsScalar c))

/-- Number of UTF-8 bytes of one code point (Table 3-6): 1 below U+0080,
    2 below U+0800, 3 below U+10000, else 4. The UTF-8 twin of wave 11's
    `utf16Units`. -/
def utf8Units (cp : Int) : Nat :=
  if cp < 0x80 then 1 else if cp < 0x800 then 2 else if cp < 0x10000 then 3 else 4

/-- The UTF-8 bytes of one scalar value (Unicode Standard Table 3-6, the bit
    layout `0xxxxxxx` / `110xxxxx 10xxxxxx` / `1110xxxx 10xxxxxx 10xxxxxx` /
    `11110xxx 10xxxxxx 10xxxxxx 10xxxxxx`). Bytes are `Nat`; on a scalar input
    every byte is `< 0x100` (a consequence, pinned below, not a type). -/
def utf8Bytes (cp : Int) : List Nat :=
  let n := cp.toNat
  if n < 0x80 then [n]
  else if n < 0x800 then [0xC0 + n / 0x40, 0x80 + n % 0x40]
  else if n < 0x10000 then
    [0xE0 + n / 0x1000, 0x80 + (n / 0x40) % 0x40, 0x80 + n % 0x40]
  else
    [0xF0 + n / 0x40000, 0x80 + (n / 0x1000) % 0x40, 0x80 + (n / 0x40) % 0x40,
     0x80 + n % 0x40]

/-- UTF-8 encoding of a code-point list — what an Arrow `utf8` buffer holds. -/
def utf8Encode : List Int → List Nat
  | [] => []
  | c :: rest => utf8Bytes c ++ utf8Encode rest

/-- Encoded length in bytes (the twin of wave 11's `utf16Len`). -/
def utf8Len : List Int → Nat
  | [] => 0
  | c :: rest => utf8Units c + utf8Len rest

/-- The EXCESS of the byte count over the code-point count: Σ (utf8Units c − 1).
    The twin of wave 18/19's `smAstralCount` (there the excess per astral code
    point is exactly 1; here it is 0, 1, 2 or 3). -/
def utf8Excess : List Int → Nat
  | [] => 0
  | c :: rest => (utf8Units c - 1) + utf8Excess rest

/-- Sum of an arbitrary per-code-point width table — the parameter of the
    width-law predicate (`WidthLaw`) that the mutant panel instantiates. -/
def sumWidth (W : Int → Nat) : List Int → Nat
  | [] => 0
  | c :: rest => W c + sumWidth W rest

/-- A UTF-8 CONTINUATION byte (`10xxxxxx`). -/
def isCont (b : Nat) : Bool := decide (0x80 ≤ b ∧ b < 0xC0)

/-- Byte offset → code-point offset: the number of NON-continuation (lead or
    ASCII) bytes among the first `j` bytes. This is the conversion a UTF-8
    `find` kernel performs after `memmem` to return a Python `int`. -/
def cpOffset (bs : List Nat) (j : Nat) : Nat :=
  (bs.take j).countP (fun b => !isCont b)

/-! ## 1b. The INDEPENDENT decoder (RFC 3629 §3 / Unicode Table 3-7) — the fix for the
L5 blocker (codex, 2026-10-08): a WRONG encoder (`utf8Bytes` composed with a
width-preserving scalar permutation U+1234 ↔ U+1235, encoding U+1234 as `E1 88 B5`)
satisfied all five headline theorems, because they constrain WIDTHS, OFFSETS and
SELF-SYNCHRONISATION but never pin `utf8Bytes` to STANDARD UTF-8. The structural
fix (coding_guidelines §6 S4: change the modelling, not one clause per wrong
implementation) is a decoder written from the DECODING rules — lead-byte masks and
Table 3-7 second-byte ranges, values assembled with `&&&`/`<<<`/`|||` — that shares
NO arithmetic with the encoder's `/`/`%`/`+` formulas, plus the round trip
`utf8Decode (utf8Encode cps) = some cps`. A permuted encoder now fails the round
trip at U+1234 (`utf8Decode [E1 88 B5] = some [0x1235]`). What the Lean side
cannot exclude is a SYNCHRONISED permutation of BOTH encoder and decoder; that is
closed outside Lean by the EXHAUSTIVE CPython differential of both functions over
the whole finite domain (`spec_validate_utf8find.py` E-checks, 1,112,064 scalars)
paired with the Lean↔Python drift gate (`spec_lean_drift_utf8.py`) — L9, never one
binding alone. -/

/-- Closed byte range `lo ≤ b ≤ hi` — the Table 3-7 column test. -/
def inByteRange (b lo hi : Nat) : Bool := decide (lo ≤ b ∧ b ≤ hi)

/-- **The reference decoder** (RFC 3629 §3 syntax, Unicode Table 3-7 well-formed
    byte sequences), total on `List Nat`: `some cps` iff the whole list is a
    sequence of well-formed UTF-8 sequences, else `none`.
    - `00..7F` → 1 byte; `C2..DF` + `80..BF` → 2; `E0..EF` + second + `80..BF` → 3,
      where the second byte is `A0..BF` after `E0` (no overlong 3-byte), `80..9F`
      after `ED` (NO surrogates), `80..BF` otherwise; `F0..F4` + second + `80..BF` ×2
      → 4, where the second byte is `90..BF` after `F0` (no overlong 4-byte), `80..8F`
      after `F4` (nothing above U+10FFFF), `80..BF` otherwise.
    - REJECTED (`none`): stray continuation bytes `80..BF` as lead, the overlong leads
      `C0`/`C1`, leads `F5..FF`, a non-byte (`≥ 0x100`), a truncated sequence, and a
      continuation byte outside its range.
    Value bits per RFC 3629 §3: `(b0 &&& 0x1F) <<< 6 ||| (b1 &&& 0x3F)` etc. — the
    MASK-AND-SHIFT form, deliberately NOT the encoder's `/`/`%` form, so that no
    arithmetic is shared between `utf8Bytes` and `utf8Decode` (F1 independence). -/
def utf8Decode : List Nat → Option (List Int)
  | [] => some []
  | b0 :: rest =>
    if b0 ≤ 0x7F then (utf8Decode rest).map ((b0 : Int) :: ·)
    else if inByteRange b0 0xC2 0xDF then
      match rest with
      | b1 :: rest' =>
        if inByteRange b1 0x80 0xBF then
          (utf8Decode rest').map
            (((((b0 &&& 0x1F) <<< 6) ||| (b1 &&& 0x3F) : Nat) : Int) :: ·)
        else none
      | [] => none
    else if inByteRange b0 0xE0 0xEF then
      match rest with
      | b1 :: b2 :: rest' =>
        let lo := if b0 = 0xE0 then 0xA0 else 0x80
        let hi := if b0 = 0xED then 0x9F else 0xBF
        if inByteRange b1 lo hi && inByteRange b2 0x80 0xBF then
          (utf8Decode rest').map
            (((((b0 &&& 0x0F) <<< 12) ||| ((b1 &&& 0x3F) <<< 6) ||| (b2 &&& 0x3F) : Nat) : Int) :: ·)
        else none
      | _ => none
    else if inByteRange b0 0xF0 0xF4 then
      match rest with
      | b1 :: b2 :: b3 :: rest' =>
        let lo := if b0 = 0xF0 then 0x90 else 0x80
        let hi := if b0 = 0xF4 then 0x8F else 0xBF
        if inByteRange b1 lo hi && inByteRange b2 0x80 0xBF && inByteRange b3 0x80 0xBF then
          (utf8Decode rest').map
            (((((b0 &&& 0x07) <<< 18) ||| ((b1 &&& 0x3F) <<< 12) ||| ((b2 &&& 0x3F) <<< 6)
               ||| (b3 &&& 0x3F) : Nat) : Int) :: ·)
        else none
      | _ => none
    else none

/-- Carrier bridge for the A.4-U spec's L-U1a (`specs/25-09-26-lib-full-unicode-strings`
    §8 planned `utf8Decode : List UInt8 → Option (List Nat)`). DECISION (Q3, resolved
    in UTF8_DEVIATION_STATEMENTS.md §7): ONE decoder, THIS one, on the `List Nat` byte /
    `List Int` code-point carrier that wave 19's `sm*` models use; a `UInt8` buffer
    enters through this one-line map, so L-U1a's `kernelWalk T bs` is stated against
    `(utf8DecodeU8 bs).map (List.map (T ∘ Int.toNat))`. -/
def utf8DecodeU8 (bs : List UInt8) : Option (List Int) := utf8Decode (bs.map UInt8.toNat)

/-! ## 2. The searches -/

/-- The LITERAL byte search (`memmem` / Rust `<[u8]>::find`): the first byte
    offset at which `needle` occurs as a contiguous byte sequence in `hay`;
    `none` if absent. Same first-occurrence recursion as `smFindSub`, over raw
    bytes. This is the function the shipped kernel's byte search binds to. -/
def bytesFindSub : List Nat → List Nat → Option Nat
  | [], needle => if needle.isPrefixOf ([] : List Nat) then some 0 else none
  | b :: rest, needle =>
      if needle.isPrefixOf (b :: rest) then some 0
      else (bytesFindSub rest needle).map (· + 1)

/-- The RE-WEIGHTED deviation model — wave 19's `js16FindSub` with `utf16Units`
    replaced by `utf8Units`: the code-point match position re-weighted by UTF-8
    byte widths. Structurally parallel to `smFindSub`, so the deviation law
    is provable by the same induction as the UTF-16 law. -/
def u8FindSub : List Int → List Int → Option Nat
  | [], needle => if smIsPrefix needle [] then some 0 else none
  | d :: rest, needle =>
      if smIsPrefix needle (d :: rest) then some 0
      else (u8FindSub rest needle).map (· + utf8Units d)

/-- The kernel's two paths, selected by a flag: `true` = the ASCII fast path
    (return the byte offset as the code-point offset, no conversion), `false` =
    the general path (byte search, then `cpOffset` conversion). The flag is a
    PARAMETER here so that the lying-flag mutant can be stated against the SAME
    predicate (L-U1b shape, A.4-U spec §8). -/
def utf8FindFast (flag : Bool) (hay needle : List Int) : Option Nat :=
  let bs := utf8Encode hay
  let r := bytesFindSub bs (utf8Encode needle)
  if flag then r else r.map (cpOffset bs)

/-- The general path alone (always convert). -/
def utf8FindConv (hay needle : List Int) : Option Nat := utf8FindFast false hay needle

/-- THE PROPOSED KERNEL: the flag is COMPUTED FROM THE BUFFER'S BYTES (spine
    N-6 — never trusted from the host), exactly as the kernel computes it. -/
def utf8FindKernel (hay needle : List Int) : Option Nat :=
  utf8FindFast ((utf8Encode hay).all (· < 0x80)) hay needle

/-! ## 3. The two predicates every mutant is refuted against (L4: SAME predicate) -/

/-- **Width law.** A per-code-point width table `W` predicts the byte offset of
    the literal byte search: whenever CPython finds `needle` at code-point
    offset `i`, the byte search finds it at `Σ W` over the `i` code points
    before the match. The real table is `utf8Units`; the mutants are wrong
    width tables (UTF-16 widths, byte=code-point, off-by-one at the 3-byte and 4-byte
    boundaries). -/
def WidthLaw (W : Int → Nat) : Prop :=
  ∀ (hay needle : List Int) (i : Nat), Scalars hay → Scalars needle →
    smFindSub hay needle = some i →
    bytesFindSub (utf8Encode hay) (utf8Encode needle) = some (sumWidth W (hay.take i))

/-- **Find faithfulness.** A lowering `F` of `str.find`/`str.index` over UTF-8
    equals the CPython code-point reference on every scalar string. The real
    lowering is `utf8FindKernel`; the mutants return raw byte offsets, UTF-16
    offsets, or convert by counting the wrong bytes. (`none` ≙ `index` raises
    ValueError / `find` returns `-1`, via `smFindSubI`.) -/
def FindFaithful (F : List Int → List Int → Option Nat) : Prop :=
  ∀ hay needle : List Int, Scalars hay → Scalars needle →
    F hay needle = smFindSub hay needle

/-- **Round trip.** An encoder `E` is STANDARD UTF-8 on scalars iff the independent
    RFC-3629 decoder inverts it on every scalar string. The real encoder is
    `utf8Encode`; the mutant is a width-preserving scalar permutation (M9), which
    the width/offset predicates above cannot see (codex L5, 2026-10-08). -/
def RoundTrip (E : List Int → List Nat) : Prop :=
  ∀ cps : List Int, Scalars cps → utf8Decode (E cps) = some cps

/-- **Decoder canonicity** (Q8, r3). A decoder `D` accepts ONLY canonical encodings of scalar
    strings: whatever it accepts is `utf8Encode` of a `Scalars` list. This is the `→` half of
    statement 19 as a predicate, so the two decoder-side mutants (an overlong-accepting and a
    surrogate-accepting decoder, M10/M11) are refuted against the SAME predicate the real
    decoder satisfies (`decodeCanonical_utf8Decode`). -/
def DecodeCanonical (D : List Nat → Option (List Int)) : Prop :=
  ∀ (bs : List Nat) (cps : List Int), D bs = some cps → Scalars cps ∧ utf8Encode cps = bs

/-! ## 3b. Proof infrastructure (phase 2) — bit-field ↔ arithmetic bridges, the shape of an
encoded scalar, self-synchronisation of the byte search, and the per-scalar decode step. None
of these is a statement the owner approved (L1); they are the plumbing the approved statements
are proved from, and they are locked with the rest of the inventory so additions are visible. -/

/-! ### 3b.1 RFC 3629 bit fields are Table 3-6 arithmetic -/

/-! The mask lemmas are stated on BYTES (`x < 0x100`, every operand the decoder masks) and closed
by `decide` over the 256 values, which keeps `Classical.choice` out of the footprint (the core
`Nat.and_two_pow_sub_one_eq_mod` is classical). `maxRecDepth` is raised for the 256-deep
`Nat.decidableBallLT` recursion — a depth, not a heartbeat, limit (L10). -/
set_option maxRecDepth 100000 in
theorem land_3F (x : Nat) (hx : x < 0x100) : x &&& 0x3F = x % 0x40 := by revert x; decide
set_option maxRecDepth 100000 in
theorem land_1F (x : Nat) (hx : x < 0x100) : x &&& 0x1F = x % 0x20 := by revert x; decide
set_option maxRecDepth 100000 in
theorem land_0F (x : Nat) (hx : x < 0x100) : x &&& 0x0F = x % 0x10 := by revert x; decide
set_option maxRecDepth 100000 in
theorem land_07 (x : Nat) (hx : x < 0x100) : x &&& 0x07 = x % 0x8 := by revert x; decide

/-- `a ||| b = a + b` when the two operands occupy disjoint bit ranges. -/
theorem or_eq_add (a b s : Nat) (ha : a % 2 ^ s = 0) (hb : b < 2 ^ s) : a ||| b = a + b := by
  have h1 : a = (a / 2 ^ s) <<< s := by
    rw [Nat.shiftLeft_eq]; exact (Nat.div_mul_cancel (Nat.dvd_of_mod_eq_zero ha)).symm
  have h2 := Nat.shiftLeft_add_eq_or_of_lt (i := s) (a := a / 2 ^ s) hb
  rw [h1, ← h2]

theorem assemble2 (a b : Nat) (hb : b < 0x40) : a <<< 6 ||| b = a * 0x40 + b := by
  rw [Nat.shiftLeft_eq]; simp only [Nat.reducePow]
  rw [or_eq_add (a * 64) b 6 (by omega) (by simpa using hb)]

theorem assemble3 (a b c : Nat) (hb : b < 0x40) (hc : c < 0x40) :
    a <<< 12 ||| b <<< 6 ||| c = a * 0x1000 + b * 0x40 + c := by
  rw [Nat.shiftLeft_eq, Nat.shiftLeft_eq]; simp only [Nat.reducePow]
  rw [or_eq_add (a * 4096) (b * 64) 12 (by omega) (by simp only [Nat.reducePow]; omega),
      or_eq_add (a * 4096 + b * 64) c 6 (by omega) (by simpa using hc)]

theorem assemble4 (a b c d : Nat) (hb : b < 0x40) (hc : c < 0x40) (hd : d < 0x40) :
    a <<< 18 ||| b <<< 12 ||| c <<< 6 ||| d = a * 0x40000 + b * 0x1000 + c * 0x40 + d := by
  rw [Nat.shiftLeft_eq, Nat.shiftLeft_eq, Nat.shiftLeft_eq]; simp only [Nat.reducePow]
  rw [or_eq_add (a * 262144) (b * 4096) 18 (by omega) (by simp only [Nat.reducePow]; omega),
      or_eq_add (a * 262144 + b * 4096) (c * 64) 12 (by omega) (by simp only [Nat.reducePow]; omega),
      or_eq_add (a * 262144 + b * 4096 + c * 64) d 6 (by omega) (by simpa using hd)]

theorem inByteRange_eq_true (b lo hi : Nat) : inByteRange b lo hi = true ↔ lo ≤ b ∧ b ≤ hi := by
  simp [inByteRange]

theorem inByteRange_eq_false (b lo hi : Nat) : inByteRange b lo hi = false ↔ ¬ (lo ≤ b ∧ b ≤ hi) := by
  simp [inByteRange]

/-! ### 3b.2 Scalars -/

theorem isScalar_natCast (n : Nat) (h : IsScalar (n : Int)) :
    n ≤ 0x10FFFF ∧ (n < 0xD800 ∨ 0xDFFF < n) := by
  obtain ⟨_, h1, h2⟩ := h
  refine ⟨by omega, ?_⟩
  rcases Nat.lt_or_ge n 0xD800 with hlt | hge
  · exact Or.inl hlt
  · rcases Nat.lt_or_ge 0xDFFF n with hlt' | hge'
    · exact Or.inr hlt'
    · exact absurd ⟨by omega, by omega⟩ h2

theorem isScalar_of_bounds (n : Nat) (h1 : n ≤ 0x10FFFF) (h2 : n < 0xD800 ∨ 0xDFFF < n) :
    IsScalar (n : Int) := by
  unfold IsScalar
  refine ⟨by omega, by omega, fun ⟨ha, hb⟩ => ?_⟩
  rcases h2 with h | h <;> omega

theorem scalars_cons (c : Int) (cps : List Int) (hc : IsScalar c) (hs : Scalars cps) : Scalars (c :: cps) := by
  intro x hx
  simp only [List.mem_cons] at hx
  rcases hx with rfl | hx
  · exact hc
  · exact hs x hx

theorem scalars_of_cons (c : Int) (rest : List Int) (h : Scalars (c :: rest)) : IsScalar c ∧ Scalars rest :=
  ⟨h c (List.mem_cons_self ..), fun x hx => h x (List.mem_cons_of_mem _ hx)⟩

theorem scalars_take (hay : List Int) (hs : Scalars hay) (i : Nat) : Scalars (hay.take i) :=
  fun x hx => hs x (List.mem_of_mem_take hx)

/-! ### 3b.3 The shape of an encoded scalar -/

theorem utf8Units_pos (c : Int) : 1 ≤ utf8Units c := by
  unfold utf8Units; split <;> (try split) <;> (try split) <;> omega

theorem utf8Units_ge_two (a : Int) (h : 0x80 ≤ a) : 2 ≤ utf8Units a := by
  simp only [utf8Units]; split <;> (try split) <;> (try split) <;> omega

theorem utf8Bytes_length (c : Int) : (utf8Bytes c).length = utf8Units c := by
  simp only [utf8Bytes, utf8Units]
  split <;> split <;> (try split) <;> (try split) <;> (try split) <;> (try split) <;>
    simp only [List.length_cons, List.length_nil] <;> omega

theorem utf8Encode_append (a b : List Int) : utf8Encode (a ++ b) = utf8Encode a ++ utf8Encode b := by
  induction a with
  | nil => rfl
  | cons c rest ih => simp only [List.cons_append, utf8Encode, ih, List.append_assoc]

theorem utf8Bytes_natCast_2 (v : Nat) (h1 : 0x80 ≤ v) (h2 : v < 0x800) :
    utf8Bytes (v : Int) = [0xC0 + v / 0x40, 0x80 + v % 0x40] := by
  simp only [utf8Bytes, Int.toNat_natCast]; rw [if_neg (by omega), if_pos h2]
theorem utf8Bytes_natCast_3 (v : Nat) (h1 : 0x800 ≤ v) (h2 : v < 0x10000) :
    utf8Bytes (v : Int) = [0xE0 + v / 0x1000, 0x80 + (v / 0x40) % 0x40, 0x80 + v % 0x40] := by
  simp only [utf8Bytes, Int.toNat_natCast]; rw [if_neg (by omega), if_neg (by omega), if_pos h2]
theorem utf8Bytes_natCast_4 (v : Nat) (h1 : 0x10000 ≤ v) :
    utf8Bytes (v : Int) = [0xF0 + v / 0x40000, 0x80 + (v / 0x1000) % 0x40, 0x80 + (v / 0x40) % 0x40, 0x80 + v % 0x40] := by
  simp only [utf8Bytes, Int.toNat_natCast]; rw [if_neg (by omega), if_neg (by omega), if_neg (by omega)]

/-- An encoded scalar is a LEAD byte (not a continuation byte) followed by continuation bytes
    only; the lead byte is ASCII iff the scalar is. This is UTF-8 self-synchronisation in one
    sentence. -/
theorem utf8Bytes_shape (c : Int) (hc : IsScalar c) :
    ∃ l t, utf8Bytes c = l :: t ∧ isCont l = false ∧ (∀ b ∈ t, isCont b = true) ∧ (l < 0x80 ↔ c < 0x80) := by
  obtain ⟨n, rfl⟩ : ∃ n : Nat, c = n := ⟨c.toNat, (Int.toNat_of_nonneg hc.1).symm⟩
  have hmax := (isScalar_natCast n hc).1
  simp only [utf8Bytes, Int.toNat_natCast]
  by_cases h1 : n < 0x80
  · refine ⟨n, [], by simp [if_pos h1], ?_, by simp, ⟨fun h => by omega, fun h => by omega⟩⟩
    simp only [isCont, decide_eq_false_iff_not]; omega
  by_cases h2 : n < 0x800
  · rw [if_neg h1, if_pos h2]; refine ⟨_, _, rfl, ?_, ?_, ⟨fun h => by omega, fun h => by omega⟩⟩
    · simp only [isCont, decide_eq_false_iff_not]; omega
    · intro b hb; simp only [List.mem_cons, List.not_mem_nil, or_false] at hb; subst hb
      simp only [isCont, decide_eq_true_eq]; exact ⟨by omega, by omega⟩
  by_cases h3 : n < 0x10000
  · rw [if_neg h1, if_neg h2, if_pos h3]; refine ⟨_, _, rfl, ?_, ?_, ⟨fun h => by omega, fun h => by omega⟩⟩
    · simp only [isCont, decide_eq_false_iff_not]; omega
    · intro b hb; simp only [List.mem_cons, List.not_mem_nil, or_false] at hb
      rcases hb with rfl | rfl <;> simp only [isCont, decide_eq_true_eq] <;> exact ⟨by omega, by omega⟩
  · rw [if_neg h1, if_neg h2, if_neg h3]; refine ⟨_, _, rfl, ?_, ?_, ⟨fun h => by omega, fun h => by omega⟩⟩
    · simp only [isCont, decide_eq_false_iff_not]; omega
    · intro b hb; simp only [List.mem_cons, List.not_mem_nil, or_false] at hb
      rcases hb with rfl | rfl | rfl <;> simp only [isCont, decide_eq_true_eq] <;> exact ⟨by omega, by omega⟩

theorem countP_notCont_cont (t : List Nat) (ht : ∀ b ∈ t, isCont b = true) :
    t.countP (fun b => !isCont b) = 0 := by
  induction t with
  | nil => rfl
  | cons b t ih =>
    rw [List.countP_cons, ih (fun x hx => ht x (List.mem_cons_of_mem _ hx)), ht b (List.mem_cons_self ..)]
    rfl

theorem countP_notCont_utf8Bytes (c : Int) (hc : IsScalar c) :
    (utf8Bytes c).countP (fun b => !isCont b) = 1 := by
  obtain ⟨l, t, hb, hl, ht, -⟩ := utf8Bytes_shape c hc
  rw [hb, List.countP_cons, countP_notCont_cont t ht, hl]
  rfl

theorem countP_notCont_utf8Encode (l : List Int) (hl : Scalars l) :
    (utf8Encode l).countP (fun b => !isCont b) = l.length := by
  induction l with
  | nil => rfl
  | cons c rest ih =>
    obtain ⟨hc, hrest⟩ := scalars_of_cons c rest hl
    simp only [utf8Encode, List.countP_append, countP_notCont_utf8Bytes c hc, ih hrest, List.length_cons]
    omega

theorem ascii_of_encode_ascii (hay : List Int) (hs : Scalars hay)
    (h : (utf8Encode hay).all (· < 0x80) = true) : ∀ a ∈ hay, a < 0x80 := by
  intro a ha
  obtain ⟨l, t, hb, -, -, hiff⟩ := utf8Bytes_shape a (hs a ha)
  obtain ⟨s, u, rfl⟩ := List.append_of_mem ha
  have hmem : l ∈ utf8Encode (s ++ a :: u) := by
    rw [utf8Encode_append]; simp [utf8Encode, hb]
  have := List.all_eq_true.mp h l hmem
  simp only [decide_eq_true_eq] at this
  exact hiff.mp this

theorem utf8Excess_pos (l : List Int) (a : Int) (ha : a ∈ l) (h : 0x80 ≤ a) : 0 < utf8Excess l := by
  induction l with
  | nil => exact absurd ha (List.not_mem_nil)
  | cons d rest ih =>
    simp only [List.mem_cons] at ha
    simp only [utf8Excess]
    rcases ha with rfl | ha
    · have := utf8Units_ge_two _ h; omega
    · have := ih ha; omega

theorem sumWidth_utf8Units (l : List Int) : sumWidth utf8Units l = utf8Len l := by
  induction l with
  | nil => rfl
  | cons c rest ih => simp only [sumWidth, utf8Len, ih]

/-! ### 3b.4 Self-synchronisation of the literal byte search -/

/-- A needle whose first byte (if any) is not a continuation byte — every encoded needle. -/
def LeadStart (nd : List Nat) : Prop := ∀ l t, nd = l :: t → isCont l = false

theorem leadStart_utf8Encode (needle : List Int) (hn : Scalars needle) : LeadStart (utf8Encode needle) := by
  intro l t h
  cases needle with
  | nil => simp [utf8Encode] at h
  | cons c rest =>
    obtain ⟨l', t', hb, hl, -, -⟩ := utf8Bytes_shape c (hn c (List.mem_cons_self ..))
    simp only [utf8Encode, hb, List.cons_append, List.cons.injEq] at h
    rw [← h.1]; exact hl

theorem bytesFindSub_nil_needle (bs : List Nat) : bytesFindSub bs [] = some 0 := by
  cases bs <;> simp [bytesFindSub]

/-- A lead-starting needle never matches at a continuation byte. -/
theorem bytesFindSub_cons_cont (b : Nat) (hb : isCont b = true) (bs nd : List Nat)
    (hnd : LeadStart nd) (hne : nd ≠ []) :
    bytesFindSub (b :: bs) nd = (bytesFindSub bs nd).map (· + 1) := by
  obtain ⟨l, t, rfl⟩ : ∃ l t, nd = l :: t := by
    cases nd with
    | nil => exact absurd rfl hne
    | cons l t => exact ⟨l, t, rfl⟩
  have hl := hnd l t rfl
  have hlb : l ≠ b := by intro h; rw [h] at hl; rw [hl] at hb; exact Bool.false_ne_true hb
  simp only [bytesFindSub, List.isPrefixOf, beq_eq_false_iff_ne.mpr hlb, Bool.false_and, Bool.false_eq_true,
    ↓reduceIte]

theorem bytesFindSub_cont_prefix (t : List Nat) (ht : ∀ b ∈ t, isCont b = true) (bs nd : List Nat)
    (hnd : LeadStart nd) (hne : nd ≠ []) :
    bytesFindSub (t ++ bs) nd = (bytesFindSub bs nd).map (· + t.length) := by
  induction t with
  | nil => simp
  | cons b t ih =>
    rw [List.cons_append, bytesFindSub_cons_cont b (ht b (List.mem_cons_self ..)) _ _ hnd hne,
        ih (fun b hb => ht b (List.mem_cons_of_mem _ hb)), Option.map_map]
    congr 1

/-- One encoded code point is consumed by the byte search as ONE step of width `utf8Units d`. -/
theorem bytesFindSub_bytes_append (d : Int) (hd : IsScalar d) (bs nd : List Nat) (hnd : LeadStart nd) :
    bytesFindSub (utf8Bytes d ++ bs) nd =
      if nd.isPrefixOf (utf8Bytes d ++ bs) then some 0 else (bytesFindSub bs nd).map (· + utf8Units d) := by
  by_cases hne : nd = []
  · subst hne
    simp only [List.isPrefixOf, ↓reduceIte]
    exact bytesFindSub_nil_needle _
  obtain ⟨l, t, hb, hl, ht, -⟩ := utf8Bytes_shape d hd
  have hlen : t.length + 1 = utf8Units d := by
    have := utf8Bytes_length d; rw [hb] at this; simpa using this
  rw [hb, List.cons_append, bytesFindSub, bytesFindSub_cont_prefix t ht bs nd hnd hne, Option.map_map]
  congr 1
  congr 1; funext x; simp only [Function.comp]; omega

/-! ### 3b.5 The per-scalar decode step and the decoder's canonicity -/

/-- The RFC-3629 decoder consumes exactly the Table 3-6 bytes of a scalar and returns it:
    decoding `utf8Bytes c ++ bs` is decoding `bs` with `c` prepended. Four width cases; in each
    the lead/continuation range tests are discharged by `omega` and the mask-and-shift value is
    turned back into `/`/`%` arithmetic by §3b.1. -/
theorem utf8Decode_bytes_append (c : Int) (hc : IsScalar c) (bs : List Nat) :
    utf8Decode (utf8Bytes c ++ bs) = (utf8Decode bs).map (c :: ·) := by
  obtain ⟨n, rfl⟩ : ∃ n : Nat, c = n := ⟨c.toNat, (Int.toNat_of_nonneg hc.1).symm⟩
  obtain ⟨hmax, hsur⟩ := isScalar_natCast n hc
  simp only [utf8Bytes, Int.toNat_natCast]
  by_cases h1 : n < 0x80
  · simp only [if_pos h1, List.cons_append, List.nil_append]
    rw [utf8Decode.eq_def]
    simp only []
    rw [if_pos (by omega)]
  by_cases h2 : n < 0x800
  · simp only [if_neg h1, if_pos h2, List.cons_append, List.nil_append, utf8Decode]
    rw [if_neg (by omega), if_pos ((inByteRange_eq_true _ _ _).mpr ⟨by omega, by omega⟩),
        if_pos ((inByteRange_eq_true _ _ _).mpr ⟨by omega, by omega⟩), land_1F _ (by omega), land_3F _ (by omega),
        assemble2 _ _ (by omega)]
    congr 1; funext x; congr 1; exact congrArg (fun m : Nat => (m : Int)) (by omega)
  by_cases h3 : n < 0x10000
  · simp only [if_neg h1, if_neg h2, if_pos h3, List.cons_append, List.nil_append, utf8Decode]
    rw [if_neg (by omega), if_neg (by rw [Bool.not_eq_true, inByteRange_eq_false]; omega),
        if_pos ((inByteRange_eq_true _ _ _).mpr ⟨by omega, by omega⟩)]
    rw [if_pos ?_]
    · rw [land_0F _ (by omega), land_3F _ (by omega), land_3F _ (by omega), assemble3 _ _ _ (by omega) (by omega)]
      congr 1; funext x; congr 1; exact congrArg (fun m : Nat => (m : Int)) (by omega)
    · simp only [Bool.and_eq_true, inByteRange_eq_true]
      rcases hsur with hsur | hsur <;> split <;> split <;> exact ⟨⟨by omega, by omega⟩, by omega, by omega⟩
  · simp only [if_neg h1, if_neg h2, if_neg h3, List.cons_append, List.nil_append, utf8Decode]
    rw [if_neg (by omega), if_neg (by rw [Bool.not_eq_true, inByteRange_eq_false]; omega),
        if_neg (by rw [Bool.not_eq_true, inByteRange_eq_false]; omega),
        if_pos ((inByteRange_eq_true _ _ _).mpr ⟨by omega, by omega⟩)]
    rw [if_pos ?_]
    · rw [land_07 _ (by omega), land_3F _ (by omega), land_3F _ (by omega), land_3F _ (by omega),
          assemble4 _ _ _ _ (by omega) (by omega) (by omega)]
      congr 1; funext x; congr 1; exact congrArg (fun m : Nat => (m : Int)) (by omega)
    · simp only [Bool.and_eq_true, inByteRange_eq_true]
      rcases hsur with hsur | hsur <;> split <;> split <;>
        exact ⟨⟨⟨by omega, by omega⟩, by omega, by omega⟩, by omega, by omega⟩

theorem utf8Decode_encode_append (ns : List Int) (hn : Scalars ns) (Z : List Nat) :
    utf8Decode (utf8Encode ns ++ Z) = (utf8Decode Z).map (ns ++ ·) := by
  induction ns with
  | nil => simp [utf8Encode]
  | cons c rest ih =>
    obtain ⟨hc, hrest⟩ := scalars_of_cons c rest hn
    simp only [utf8Encode, List.append_assoc, utf8Decode_bytes_append c hc, ih hrest, Option.map_map]
    rfl

theorem bytes3_of_cols (b0 b1 b2 : Nat) (h0 : 0xE0 ≤ b0 ∧ b0 ≤ 0xEF) (h1 : 0x80 ≤ b1 ∧ b1 ≤ 0xBF)
    (h2 : 0x80 ≤ b2 ∧ b2 ≤ 0xBF) :
    0xE0 + (b0 % 0x10 * 0x1000 + b1 % 0x40 * 0x40 + b2 % 0x40) / 0x1000 = b0 ∧
    0x80 + ((b0 % 0x10 * 0x1000 + b1 % 0x40 * 0x40 + b2 % 0x40) / 0x40) % 0x40 = b1 ∧
    0x80 + (b0 % 0x10 * 0x1000 + b1 % 0x40 * 0x40 + b2 % 0x40) % 0x40 = b2 := by
  have hv : b0 % 0x10 * 0x1000 + b1 % 0x40 * 0x40 + b2 % 0x40
      = (b0 - 0xE0) * 0x1000 + (b1 - 0x80) * 0x40 + (b2 - 0x80) := by omega
  rw [hv]; refine ⟨?_, ?_, ?_⟩ <;> omega

theorem bytes4_of_cols (b0 b1 b2 b3 : Nat) (h0 : 0xF0 ≤ b0 ∧ b0 ≤ 0xF4) (h1 : 0x80 ≤ b1 ∧ b1 ≤ 0xBF)
    (h2 : 0x80 ≤ b2 ∧ b2 ≤ 0xBF) (h3 : 0x80 ≤ b3 ∧ b3 ≤ 0xBF) :
    0xF0 + (b0 % 0x8 * 0x40000 + b1 % 0x40 * 0x1000 + b2 % 0x40 * 0x40 + b3 % 0x40) / 0x40000 = b0 ∧
    0x80 + ((b0 % 0x8 * 0x40000 + b1 % 0x40 * 0x1000 + b2 % 0x40 * 0x40 + b3 % 0x40) / 0x1000) % 0x40 = b1 ∧
    0x80 + ((b0 % 0x8 * 0x40000 + b1 % 0x40 * 0x1000 + b2 % 0x40 * 0x40 + b3 % 0x40) / 0x40) % 0x40 = b2 ∧
    0x80 + (b0 % 0x8 * 0x40000 + b1 % 0x40 * 0x1000 + b2 % 0x40 * 0x40 + b3 % 0x40) % 0x40 = b3 := by
  have hv : b0 % 0x8 * 0x40000 + b1 % 0x40 * 0x1000 + b2 % 0x40 * 0x40 + b3 % 0x40
      = (b0 - 0xF0) * 0x40000 + (b1 - 0x80) * 0x1000 + (b2 - 0x80) * 0x40 + (b3 - 0x80) := by omega
  rw [hv]; refine ⟨?_, ?_, ?_, ?_⟩ <;> omega

/-- The REJECTION half of statement 19 as a lemma: whatever the decoder accepts is the canonical
    encoding of a scalar string. Induction along the decoder's own case split
    (`utf8Decode.induct`): in each of the four accepting cases the lead-byte range fixes the
    width, the second-byte column excludes the overlong / surrogate / > U+10FFFF values, and the
    value re-encodes to exactly the consumed bytes (`bytes3_of_cols` / `bytes4_of_cols`); every
    rejecting case has `h : none = some cps`. -/
theorem utf8Decode_canonical (bs : List Nat) :
    ∀ cps, utf8Decode bs = some cps → Scalars cps ∧ utf8Encode cps = bs := by
  induction bs using utf8Decode.induct with
  | case1 =>
    intro cps h
    simp only [utf8Decode, Option.some.injEq] at h
    subst h; exact ⟨(fun c hc => nomatch hc), rfl⟩
  | case2 b0 rest hb0 ih =>
    intro cps h
    rw [utf8Decode.eq_def] at h
    simp only [if_pos hb0, Option.map_eq_some_iff] at h
    obtain ⟨cps', hr, rfl⟩ := h
    obtain ⟨hs, he⟩ := ih cps' hr
    refine ⟨scalars_cons _ _ (isScalar_of_bounds _ (by omega) (Or.inl (by omega))) hs, ?_⟩
    simp only [utf8Encode, utf8Bytes, Int.toNat_natCast, if_pos (by omega : b0 < 0x80), he, List.cons_append,
      List.nil_append]
  | case3 b0 hb0 hr b1 rest' hb1 ih =>
    intro cps h
    rw [utf8Decode.eq_def] at h
    simp only [if_neg hb0, if_pos hr, if_pos hb1, Option.map_eq_some_iff] at h
    obtain ⟨cps', hr', rfl⟩ := h
    obtain ⟨hs, he⟩ := ih cps' hr'
    rw [inByteRange_eq_true] at hr hb1
    rw [land_1F _ (by omega), land_3F _ (by omega), assemble2 _ _ (by omega)]
    refine ⟨scalars_cons _ _ (isScalar_of_bounds _ (by omega) (Or.inl (by omega))) hs, ?_⟩
    simp only [utf8Encode, utf8Bytes_natCast_2 (b0 % 0x20 * 0x40 + b1 % 0x40) (by omega) (by omega), he,
      List.cons_append, List.nil_append, List.cons.injEq, and_true]
    exact ⟨by omega, by omega⟩
  | case6 b0 hb0 hr2 hr3 b1 b2 rest' lo hi hcol0 ih =>
    intro cps h
    have hcol : (inByteRange b1 (if b0 = 0xE0 then 0xA0 else 0x80) (if b0 = 0xED then 0x9F else 0xBF)
        && inByteRange b2 0x80 0xBF) = true := hcol0
    rw [utf8Decode.eq_def] at h
    simp only [if_neg hb0, if_neg hr2, if_pos hr3, if_pos hcol, Option.map_eq_some_iff] at h
    obtain ⟨cps', hr', rfl⟩ := h
    obtain ⟨hs, he⟩ := ih cps' hr'
    rw [inByteRange_eq_true] at hr3
    simp only [Bool.and_eq_true, inByteRange_eq_true] at hcol
    obtain ⟨⟨hlo, hhi⟩, hb2⟩ := hcol
    have hb1 : 0x80 ≤ b1 ∧ b1 ≤ 0xBF := by split at hlo <;> split at hhi <;> exact ⟨by omega, by omega⟩
    rw [land_0F _ (by omega), land_3F _ (by omega), land_3F _ (by omega), assemble3 _ _ _ (by omega) (by omega)]
    have hcol' : (0x800 ≤ b0 % 0x10 * 0x1000 + b1 % 0x40 * 0x40 + b2 % 0x40) ∧
        (b0 % 0x10 * 0x1000 + b1 % 0x40 * 0x40 + b2 % 0x40 < 0xD800 ∨
         0xDFFF < b0 % 0x10 * 0x1000 + b1 % 0x40 * 0x40 + b2 % 0x40) := by
      rcases Nat.lt_or_ge b0 0xED with hlt | hge
      · split at hlo <;> split at hhi <;> exact ⟨by omega, Or.inl (by omega)⟩
      · split at hlo <;> split at hhi
        · exact ⟨by omega, Or.inl (by omega)⟩
        · exact ⟨by omega, Or.inl (by omega)⟩
        · exact ⟨by omega, Or.inl (by omega)⟩
        · exact ⟨by omega, Or.inr (by omega)⟩
    refine ⟨scalars_cons _ _ (isScalar_of_bounds _ (by omega) hcol'.2) hs, ?_⟩
    simp only [utf8Encode, utf8Bytes_natCast_3 (b0 % 0x10 * 0x1000 + b1 % 0x40 * 0x40 + b2 % 0x40) (by omega)
      (by omega), he, List.cons_append, List.nil_append, List.cons.injEq, and_true]
    exact bytes3_of_cols b0 b1 b2 hr3 hb1 hb2
  | case9 b0 hb0 hr2 hr3 hr4 b1 b2 b3 rest' lo hi hcol0 ih =>
    intro cps h
    have hcol : (inByteRange b1 (if b0 = 0xF0 then 0x90 else 0x80) (if b0 = 0xF4 then 0x8F else 0xBF)
        && inByteRange b2 0x80 0xBF && inByteRange b3 0x80 0xBF) = true := hcol0
    rw [utf8Decode.eq_def] at h
    simp only [if_neg hb0, if_neg hr2, if_neg hr3, if_pos hr4, if_pos hcol, Option.map_eq_some_iff] at h
    obtain ⟨cps', hr', rfl⟩ := h
    obtain ⟨hs, he⟩ := ih cps' hr'
    rw [inByteRange_eq_true] at hr4
    simp only [Bool.and_eq_true, inByteRange_eq_true] at hcol
    obtain ⟨⟨⟨hlo, hhi⟩, hb2⟩, hb3⟩ := hcol
    have hb1 : 0x80 ≤ b1 ∧ b1 ≤ 0xBF := by split at hlo <;> split at hhi <;> exact ⟨by omega, by omega⟩
    rw [land_07 _ (by omega), land_3F _ (by omega), land_3F _ (by omega), land_3F _ (by omega),
        assemble4 _ _ _ _ (by omega) (by omega) (by omega)]
    have hcol' : 0x10000 ≤ b0 % 0x8 * 0x40000 + b1 % 0x40 * 0x1000 + b2 % 0x40 * 0x40 + b3 % 0x40 ∧
        b0 % 0x8 * 0x40000 + b1 % 0x40 * 0x1000 + b2 % 0x40 * 0x40 + b3 % 0x40 ≤ 0x10FFFF := by
      split at hlo <;> split at hhi <;> exact ⟨by omega, by omega⟩
    refine ⟨scalars_cons _ _ (isScalar_of_bounds _ (by omega) (Or.inr (by omega))) hs, ?_⟩
    simp only [utf8Encode,
      utf8Bytes_natCast_4 (b0 % 0x8 * 0x40000 + b1 % 0x40 * 0x1000 + b2 % 0x40 * 0x40 + b3 % 0x40) (by omega),
      he, List.cons_append, List.nil_append, List.cons.injEq, and_true]
    exact bytes4_of_cols b0 b1 b2 b3 hr4 hb1 hb2 hb3
  | case8 b0 rest hb0 hr2 hr3 hx =>
    intro cps h
    rw [utf8Decode.eq_def] at h
    rcases rest with _ | ⟨b1, _ | ⟨b2, rest'⟩⟩
    · simp [hb0, hr2, hr3] at h
    · simp [hb0, hr2, hr3] at h
    · exact absurd rfl (hx b1 b2 rest')
  | case11 b0 rest hb0 hr2 hr3 hr4 hx =>
    intro cps h
    rw [utf8Decode.eq_def] at h
    rcases rest with _ | ⟨b1, _ | ⟨b2, _ | ⟨b3, rest'⟩⟩⟩
    · simp [hb0, hr2, hr3, hr4] at h
    · simp [hb0, hr2, hr3, hr4] at h
    · simp [hb0, hr2, hr3, hr4] at h
    · exact absurd rfl (hx b1 b2 b3 rest')
  | case12 b0 rest hb0 hr2 hr3 hr4 =>
    intro cps h
    rw [utf8Decode.eq_def] at h
    rcases rest with _ | ⟨b1, _ | ⟨b2, _ | ⟨b3, rest'⟩⟩⟩ <;> simp [hb0, hr2, hr3, hr4] at h
  | case4 b0 hb0 hr b1 rest' hb1 =>
    intro cps h
    rw [utf8Decode.eq_def] at h
    simp [hb0, hr, hb1] at h
  | case5 b0 hb0 hr =>
    intro cps h
    rw [utf8Decode.eq_def] at h
    simp [hb0, hr] at h
  | case7 b0 hb0 hr2 hr3 b1 b2 rest' lo hi hcol0 =>
    intro cps h
    have hcol : ¬ (inByteRange b1 (if b0 = 0xE0 then 0xA0 else 0x80) (if b0 = 0xED then 0x9F else 0xBF)
        && inByteRange b2 0x80 0xBF) = true := hcol0
    rw [utf8Decode.eq_def] at h
    simp [hb0, hr2, hr3, hcol] at h
  | case10 b0 hb0 hr2 hr3 hr4 b1 b2 b3 rest' lo hi hcol0 =>
    intro cps h
    have hcol : ¬ (inByteRange b1 (if b0 = 0xF0 then 0x90 else 0x80) (if b0 = 0xF4 then 0x8F else 0xBF)
        && inByteRange b2 0x80 0xBF && inByteRange b3 0x80 0xBF) = true := hcol0
    rw [utf8Decode.eq_def] at h
    simp [hb0, hr2, hr3, hr4, hcol] at h

/-! ### 3b.6 The prefix-code bridge and the re-weighted model -/

/-- An encoded needle is a byte prefix of an encoded haystack iff the needle is a code-point
    prefix (on scalars): `→` decodes the common prefix through `utf8Decode_encode_append`,
    `←` is `utf8Encode_append`. -/
theorem isPrefixOf_encode (ns ds : List Int) (hn : Scalars ns) (hd : Scalars ds) :
    (utf8Encode ns).isPrefixOf (utf8Encode ds) = smIsPrefix ns ds := by
  apply Bool.eq_iff_iff.mpr
  constructor
  · intro h
    obtain ⟨Z, hZ⟩ := List.isPrefixOf_iff_prefix.mp h
    have h1 := utf8Decode_encode_append ns hn Z
    have h2 := utf8Decode_encode_append ds hd []
    simp only [List.append_nil, utf8Decode, Option.map_some] at h2
    rw [hZ, h2] at h1
    obtain ⟨t, -, ht⟩ := Option.map_eq_some_iff.mp h1.symm
    exact (smIsPrefix_iff ns ds).mpr ⟨t, ht⟩
  · intro h
    obtain ⟨t, ht⟩ := (smIsPrefix_iff ns ds).mp h
    rw [List.isPrefixOf_iff_prefix, ← ht, utf8Encode_append]
    exact List.prefix_append _ _

theorem u8FindSub_eq_smFindSub_map_aux (hay needle : List Int) :
    u8FindSub hay needle = (smFindSub hay needle).map (fun i => i + utf8Excess (hay.take i)) := by
  induction hay with
  | nil => by_cases hp : smIsPrefix needle [] = true <;> simp [u8FindSub, smFindSub, hp, utf8Excess]
  | cons d rest ih =>
    by_cases hp : smIsPrefix needle (d :: rest) = true
    · simp [u8FindSub, smFindSub, hp, utf8Excess]
    · simp only [u8FindSub, smFindSub, if_neg hp, ih, Option.map_map]
      congr 1; funext i; simp only [Function.comp, List.take_succ_cons, utf8Excess]
      have := utf8Units_pos d; omega

/-! ## 4. The statements (APPROVED 2026-10-08 — locked, see UTF8_DEVIATION_STATEMENTS.md §8; phase 2 proofs) -/

/-! ### 4a. Structural lemmas about the encoding -/

/-- Every code point costs at least one byte (`utf8Units ≥ 1`), so the byte
    length decomposes as code-point length + excess. -/
theorem utf8Len_eq_length_add_excess (cps : List Int) :
    utf8Len cps = cps.length + utf8Excess cps := by
  induction cps with
  | nil => rfl
  | cons c rest ih =>
    simp only [utf8Len, utf8Excess, List.length_cons, ih]
    have := utf8Units_pos c
    omega

/-- `utf8Encode` has the length `utf8Len` says. (Q7, phase 2: the `Scalars` hypothesis was
    dropped — a STRENGTHENING; `utf8Bytes`/`utf8Units` agree on every `Int`, negative ones
    included, since `Int.toNat` sends them to `[0]` / width 1.) -/
theorem utf8Encode_length (cps : List Int) :
    (utf8Encode cps).length = utf8Len cps := by
  induction cps with
  | nil => rfl
  | cons c rest ih => simp only [utf8Encode, utf8Len, List.length_append, utf8Bytes_length, ih]

/-- UTF-8 is a PREFIX CODE on scalar values: if the encoding of `ns` is a byte
    prefix of the encoding of `ds`, then `ns` is a code-point prefix of `ds`.
    (The lead byte determines the width; the width-`k` encoding is injective.)
    This is the lemma that makes the literal byte search match ONLY at
    code-point boundaries — the content the UTF-16 side does not have. -/
theorem utf8Encode_prefix_determinism (ns ds : List Int)
    (hn : Scalars ns) (hd : Scalars ds)
    (h : (utf8Encode ns).isPrefixOf (utf8Encode ds) = true) :
    smIsPrefix ns ds = true := by
  rw [isPrefixOf_encode ns ds hn hd] at h
  exact h

/-- Byte offset → code-point offset conversion is EXACT at every code-point
    boundary: counting the non-continuation bytes in the encoding of the first
    `i` code points gives back `i`. -/
theorem cpOffset_utf8Len_take (hay : List Int) (hs : Scalars hay) (i : Nat)
    (hi : i ≤ hay.length) :
    cpOffset (utf8Encode hay) (utf8Len (hay.take i)) = i := by
  have hsplit : utf8Encode hay = utf8Encode (hay.take i) ++ utf8Encode (hay.drop i) := by
    rw [← utf8Encode_append, List.take_append_drop]
  unfold cpOffset
  rw [hsplit, ← utf8Encode_length (hay.take i), List.take_left,
      countP_notCont_utf8Encode _ (scalars_take hay hs i), List.length_take_of_le hi]

/-! ### 4b. The deviation law (the UTF-8 analogue of `js16FindSub_eq_smFindSub_add_astral`) -/

/-- PROPOSED (human review): **the UTF-8 deviation law on the re-weighted
    model** — exactly wave 19's law with `smAstralCount` replaced by
    `utf8Excess`. No hypothesis (like the UTF-16 law): `u8FindSub` is the
    code-point position re-weighted, so the excess is a function of the
    prefix. -/
theorem u8FindSub_eq_smFindSub_add_excess (hay needle : List Int) (i : Nat)
    (h : smFindSub hay needle = some i) :
    u8FindSub hay needle = some (i + utf8Excess (hay.take i)) := by
  rw [u8FindSub_eq_smFindSub_map_aux, h, Option.map_some]

/-- Option-map form of the law, covering the `none` (absent) case too:
    the re-weighted model is the reference composed with the byte re-weighting. -/
theorem u8FindSub_eq_smFindSub_map (hay needle : List Int) :
    u8FindSub hay needle = (smFindSub hay needle).map (fun i => i + utf8Excess (hay.take i)) := by
  exact u8FindSub_eq_smFindSub_map_aux hay needle

/-- PROPOSED (human review): **the bridge to the LITERAL byte search** (UTF-8
    self-synchronisation). On scalar strings, `memmem` over the encoded bytes
    returns exactly what the re-weighted model predicts: a match can only start
    at a code-point boundary (a lead byte is never a continuation byte), and by
    `utf8Encode_prefix_determinism` a byte-level match at a boundary IS a
    code-point-level match. This is what makes the law a statement about the
    kernel's byte search rather than about a re-weighting of the reference. -/
theorem bytesFindSub_utf8Encode (hay needle : List Int)
    (hs : Scalars hay) (hn : Scalars needle) :
    bytesFindSub (utf8Encode hay) (utf8Encode needle) = u8FindSub hay needle := by
  have hnd := leadStart_utf8Encode needle hn
  induction hay with
  | nil =>
    simp only [utf8Encode, bytesFindSub, u8FindSub]
    rw [show ([] : List Nat) = utf8Encode [] from rfl, isPrefixOf_encode needle [] hn (fun _ h => nomatch h)]
  | cons d rest ih =>
    obtain ⟨hd, hrest⟩ := scalars_of_cons d rest hs
    rw [show utf8Encode (d :: rest) = utf8Bytes d ++ utf8Encode rest from rfl,
        bytesFindSub_bytes_append d hd _ _ hnd,
        show utf8Bytes d ++ utf8Encode rest = utf8Encode (d :: rest) from rfl,
        isPrefixOf_encode needle (d :: rest) hn hs, ih hrest, u8FindSub]

/-- PROPOSED (human review): **THE HEADLINE DEVIATION LAW** — the byte offset a
    UTF-8 `find` computes equals the CPython code-point offset PLUS the UTF-8
    excess of the prefix before the match (Σ (utf8Units − 1)). The exact UTF-8
    analogue of `js16FindSub_eq_smFindSub_add_astral`, stated against the
    literal byte search. -/
theorem utf8ByteOffset_eq_smFindSub_add_excess (hay needle : List Int) (i : Nat)
    (hs : Scalars hay) (hn : Scalars needle)
    (h : smFindSub hay needle = some i) :
    bytesFindSub (utf8Encode hay) (utf8Encode needle) = some (i + utf8Excess (hay.take i)) := by
  rw [bytesFindSub_utf8Encode hay needle hs hn]
  exact u8FindSub_eq_smFindSub_add_excess hay needle i h

/-- The width-law form: `utf8Units` is a correct width table (the REAL
    instantiation of the predicate the width mutants are refuted against). -/
theorem widthLaw_utf8Units : WidthLaw utf8Units := by
  intro hay needle i hs hn h
  rw [utf8ByteOffset_eq_smFindSub_add_excess hay needle i hs hn h, sumWidth_utf8Units,
      utf8Len_eq_length_add_excess, List.length_take_of_le (smFindSub_le_length hay needle i h)]

/-- PROPOSED (human review): **the impossibility** (`smFindSub_ne_js16_astral`
    lifted to UTF-8) — whenever ANY non-ASCII code point precedes the match, the
    raw byte offset is NOT the Python offset. A kernel that returns the byte
    offset cannot implement `str.find` on a non-ASCII prefix. -/
theorem smFindSub_ne_utf8Byte_nonascii (hay needle : List Int) (i : Nat)
    (hs : Scalars hay) (hn : Scalars needle)
    (h : smFindSub hay needle = some i) (a : Int) (ha : a ∈ hay.take i)
    (hna : 0x80 ≤ a) :
    bytesFindSub (utf8Encode hay) (utf8Encode needle) ≠ some i := by
  rw [utf8ByteOffset_eq_smFindSub_add_excess hay needle i hs hn h]
  intro hc
  injection hc with hc
  have := utf8Excess_pos (hay.take i) a ha hna
  omega

/-- Strict form: with a non-ASCII predecessor the byte offset STRICTLY exceeds
    the code-point offset (twin of `js16Index_gt_of_astral`). -/
theorem utf8ByteOffset_gt_of_nonascii (hay needle : List Int) (i : Nat)
    (hs : Scalars hay) (hn : Scalars needle)
    (h : smFindSub hay needle = some i) (a : Int) (ha : a ∈ hay.take i)
    (hna : 0x80 ≤ a) :
    ∃ j, bytesFindSub (utf8Encode hay) (utf8Encode needle) = some j ∧ i < j := by
  refine ⟨_, utf8ByteOffset_eq_smFindSub_add_excess hay needle i hs hn h, ?_⟩
  have := utf8Excess_pos (hay.take i) a ha hna
  omega

/-! ### 4c. The conversion and the end-to-end kernel statement -/

/-- PROPOSED (human review): **the general path is faithful** — byte search
    followed by the lead-byte-count conversion equals CPython `str.find` on
    every scalar string (absent ↦ `none` on both sides). -/
theorem utf8FindConv_faithful : FindFaithful utf8FindConv := by
  intro hay needle hs hn
  simp only [utf8FindConv, utf8FindFast, Bool.false_eq_true, ↓reduceIte]
  rw [bytesFindSub_utf8Encode hay needle hs hn, u8FindSub_eq_smFindSub_map, Option.map_map]
  cases h : smFindSub hay needle with
  | none => rfl
  | some i =>
    simp only [Option.map_some, Function.comp]
    have hi := smFindSub_le_length hay needle i h
    have : i + utf8Excess (hay.take i) = utf8Len (hay.take i) := by
      rw [utf8Len_eq_length_add_excess, List.length_take_of_le hi]
    rw [this, cpOffset_utf8Len_take hay hs i hi]

/-! ### 4d. The ASCII fast path -/

/-- PROPOSED (human review): on an all-ASCII code-point list the re-weighted
    model IS the reference (twin of `smFindSub_eq_js16_bmp`; no scalar
    hypothesis needed, `utf8Units` is 1 below 0x80). -/
theorem u8FindSub_eq_smFindSub_ascii (hay needle : List Int)
    (hascii : ∀ a ∈ hay, a < 0x80) :
    u8FindSub hay needle = smFindSub hay needle := by
  induction hay with
  | nil => rfl
  | cons d rest ih =>
    have hd : d < 0x80 := hascii d (List.mem_cons_self ..)
    by_cases hp : smIsPrefix needle (d :: rest) = true
    · simp only [u8FindSub, smFindSub, if_pos hp]
    · have ih' := ih (fun a ha => hascii a (List.mem_cons_of_mem d ha))
      simp only [u8FindSub, smFindSub, if_neg hp, ih', utf8Units, if_pos hd]

/-- The conversion is the IDENTITY on an all-ASCII byte buffer (no byte is a
    continuation byte) — the soundness of skipping it. -/
theorem cpOffset_ascii (bs : List Nat) (hascii : bs.all (· < 0x80) = true)
    (j : Nat) (hj : j ≤ bs.length) :
    cpOffset bs j = j := by
  unfold cpOffset
  rw [List.countP_eq_length.mpr, List.length_take_of_le hj]
  intro b hb
  have := List.all_eq_true.mp hascii b (List.mem_of_mem_take hb)
  simp only [decide_eq_true_eq] at this
  simp only [isCont, Bool.not_eq_eq_eq_not, Bool.not_true, decide_eq_false_iff_not]
  omega

/-- PROPOSED (human review): **THE ASCII FAST-PATH THEOREM** — when every BYTE
    of the buffer is `< 0x80` (the condition the kernel tests, spine N-6), the
    raw byte offset of the literal byte search equals the code-point reference.
    Stated on the BYTES (what the kernel sees), not on the code points. -/
theorem utf8Find_ascii_fast_path (hay needle : List Int)
    (hs : Scalars hay) (hn : Scalars needle)
    (hascii : (utf8Encode hay).all (· < 0x80) = true) :
    bytesFindSub (utf8Encode hay) (utf8Encode needle) = smFindSub hay needle := by
  rw [bytesFindSub_utf8Encode hay needle hs hn,
      u8FindSub_eq_smFindSub_ascii hay needle (ascii_of_encode_ascii hay hs hascii)]

/-- PROPOSED (human review): **the end-to-end kernel is faithful** — with the
    flag COMPUTED FROM THE BUFFER (`(utf8Encode hay).all (· < 0x80)`), the
    flag-selected path equals CPython `str.find` on every scalar string. The
    flag is not a hypothesis the caller supplies (L-U1b shape): a lying flag is
    a refuted mutant below. -/
theorem utf8FindKernel_faithful : FindFaithful utf8FindKernel := by
  intro hay needle hs hn
  unfold utf8FindKernel
  cases hflag : (utf8Encode hay).all (· < 0x80)
  · exact utf8FindConv_faithful hay needle hs hn
  · simp only [utf8FindFast, ↓reduceIte]
    exact utf8Find_ascii_fast_path hay needle hs hn hflag

/-! ### 4e. The encoder is STANDARD UTF-8 — the round trip through the independent
decoder (the L5 fix; see §1b) -/

/-- PROPOSED (human review): **the round trip** — the RFC-3629 decoder inverts the
    encoder on every scalar string. This is the statement that pins `utf8Bytes` to
    standard UTF-8 up to a synchronised encoder+decoder mutation (closed by the
    exhaustive CPython differential, not by Lean). A width-preserving permutation
    of the encoder fails it (M9). The A.4-U spec's L-U1a names exactly this round
    trip as its companion theorem. -/
theorem utf8Decode_utf8Encode (cps : List Int) (hs : Scalars cps) :
    utf8Decode (utf8Encode cps) = some cps := by
  have := utf8Decode_encode_append cps hs []
  simpa [utf8Decode] using this

/-- The round trip restated through the predicate the encoder mutant is refuted
    against (L4: same predicate). -/
theorem roundTrip_utf8Encode : RoundTrip utf8Encode := by
  intro cps hs
  exact utf8Decode_utf8Encode cps hs

/-- PROPOSED (human review): **the decoder accepts EXACTLY the canonical encodings of
    scalar strings** — `utf8Decode bs = some cps ↔ Scalars cps ∧ utf8Encode cps = bs`.
    The `→` direction is the REJECTION half as a theorem: an accepted byte list is the
    canonical encoding of scalars, so an overlong form (`C0 80`, `E0 80 80`,
    `F0 80 80 80`), a surrogate (`ED A0 80`), anything above U+10FFFF (`F4 90 80 80`,
    `F5 ..`), a truncated or stray-continuation sequence can never be accepted
    (each is witnessed by a `#guard` in §6). The `←` direction is
    `utf8Decode_utf8Encode`. This is what makes the decoder a REFERENCE: its accept
    set is characterised, not merely sampled. -/
theorem utf8Decode_eq_some_iff (bs : List Nat) (cps : List Int) :
    utf8Decode bs = some cps ↔ (Scalars cps ∧ utf8Encode cps = bs) := by
  constructor
  · exact utf8Decode_canonical bs cps
  · rintro ⟨hs, rfl⟩
    exact utf8Decode_utf8Encode cps hs

/-- Corollary: `utf8Encode` is injective on scalar strings (two scalar strings with
    the same bytes are the same string) — the uniqueness half of the round trip. -/
theorem utf8Encode_injective (a b : List Int) (ha : Scalars a) (hb : Scalars b)
    (h : utf8Encode a = utf8Encode b) : a = b := by
  have hb' := utf8Decode_utf8Encode b hb
  rw [← h, utf8Decode_utf8Encode a ha] at hb'
  exact Option.some.inj hb'

/-- (Q3, r3) Non-negativity corollary: every decoded code point is `≥ 0` (the `List Int`
    carrier never carries a negative value out of the decoder) — the hypothesis the A.4-U
    spec's `List.map (T ∘ Int.toNat)` transport needs. -/
theorem utf8Decode_nonneg (bs : List Nat) (cps : List Int) (h : utf8Decode bs = some cps) :
    ∀ c ∈ cps, 0 ≤ c := by
  intro c hc
  exact (((utf8Decode_eq_some_iff bs cps).mp h).1 c hc).1

/-- (Q8, r3) The real decoder satisfies the canonicity predicate the decoder mutants M10/M11
    are refuted against (L4: same predicate) — statement 19's `→` half. -/
theorem decodeCanonical_utf8Decode : DecodeCanonical utf8Decode := by
  intro bs cps h
  exact (utf8Decode_eq_some_iff bs cps).mp h

/-- Consistency of the two continuation-byte notions: `cpOffset`'s `isCont` IS the decoder's
    Table-3-7 trailing range `80..BF` (both are `0x80 ≤ b < 0xC0` on `Nat`). Pinned for all
    256 bytes by `#guard` in §6; the KERNEL's mask form is `isCont_eq_mask` below. -/
theorem isCont_eq_inByteRange (b : Nat) : isCont b = inByteRange b 0x80 0xBF := by
  simp only [isCont, inByteRange, decide_eq_decide]
  exact ⟨fun h => ⟨h.1, by omega⟩, fun h => ⟨h.1, by omega⟩⟩

set_option maxRecDepth 100000 in
/-- (N3, r3) The kernel's conversion test `(b & 0xC0) == 0x80` (what `__cp_offset` computes on
    a `u8`) IS `isCont` on every byte. Bounded quantifier over the 256 bytes, closed by `decide`
    (`maxRecDepth` raised for the 256-deep `Nat.decidableBallLT` recursion — a depth, not a
    heartbeat, limit; L10). -/
theorem isCont_eq_mask (b : Nat) (hb : b < 0x100) : isCont b = ((b &&& 0xC0) == 0x80) := by
  revert b; decide

/-! ## 5. The mutant panel (L4) — realistic WRONG lowerings, each refuted against
the SAME predicate as the real one. Expected kill rate 12/12. Each witness is
pinned by a `#guard` in §6 (CHECKED by this build) showing the mutant disagrees
with the reference at that input; the `¬` theorems are phase-2 `decide`s. -/

/-- MUTANT 1 (the plan's named refutation): the byte offset is returned AS the
    code-point offset — no conversion. Witness `"éx".find("x")`: bytes `C3 A9 78`,
    byte offset 2, CPython 1. The 2-byte case suffices (unlike the UTF-16 panel,
    where only an astral witness discriminates). -/
theorem utf8ByteIndex_stub_fails :
    ¬ FindFaithful (fun hay needle => bytesFindSub (utf8Encode hay) (utf8Encode needle)) := by
  intro h
  exact absurd (h [0xE9, 120] [120] (by decide) (by decide)) (by decide)

/-- MUTANT 2: the ASCII flag LIES (forced `true` on a non-ASCII buffer — a
    propagated / stale / host-trusted flag, R-U-W4's class). Same witness. -/
theorem lyingFlag_stub_fails : ¬ FindFaithful (utf8FindFast true) := by
  intro h
  exact absurd (h [0xE9, 120] [120] (by decide) (by decide)) (by decide)

/-- MUTANT 3: a UTF-16 offset used on UTF-8 — the backend reports the JS twin's
    code-UNIT offset (wave 19's `js16FindSub`, the offset the shipped JS runtime
    returned before the wave-19 fix). Witness `"𝔸x".find("x")`: UTF-16 offset 2,
    CPython 1. NOTE `"éx"` does NOT discriminate this mutant (BMP → 1 unit):
    the witness must be astral. -/
theorem utf16Offset_stub_fails : ¬ FindFaithful js16FindSub := by
  intro h
  exact absurd (h [0x1D538, 120] [120] (by decide) (by decide)) (by decide)

/-- MUTANT 4: the conversion counts CONTINUATION bytes instead of lead bytes.
    Witness `"abx".find("x")`: byte offset 2, zero continuation bytes → 0,
    CPython 2 — refuted even on ASCII (and `"aéx"`: 1 vs 2). -/
theorem contCount_stub_fails :
    ¬ FindFaithful (fun hay needle =>
        let bs := utf8Encode hay
        (bytesFindSub bs (utf8Encode needle)).map (fun j => (bs.take j).countP isCont)) := by
  intro h
  exact absurd (h [97, 98, 120] [120] (by decide) (by decide)) (by decide)

/-- MUTANT 12 (B1 of the 2026-10-08 review — the mutant panel's own guard on the PREDICATE):
    the byte-offset kernel of MUTANT 1 refuted at a needle of LENGTH 2. Every other
    `FindFaithful` refutation uses the singleton needle `[120]`, so a weakening of
    `FindFaithful` to needles of length ≤ 1 (`needle.length ≤ 1 →`) would leave M1–M4
    provable and the headline 16 vacuous on every real multi-character search. THIS
    refutation needs the predicate at `needle = [120, 121]`: under that weakening its
    proof no longer type-checks, so the build itself (not only the definition lock)
    catches the class. Witness `"éxy".find("xy")`: bytes `C3 A9 78 79`, byte offset 2,
    CPython 1. -/
theorem utf8ByteIndex_longNeedle_stub_fails :
    ¬ FindFaithful (fun hay needle => bytesFindSub (utf8Encode hay) (utf8Encode needle)) := by
  intro h
  exact absurd (h [0xE9, 120, 121] [120, 121] (by decide) (by decide)) (by decide)

/-- MUTANT 5 (width law): UTF-16 widths used to predict UTF-8 byte offsets
    (`utf16Units`: 1 below U+10000, else 2). Witness `"éx"`: predicts 1, byte
    offset 2. -/
theorem utf16Width_stub_fails : ¬ WidthLaw utf16Units := by
  intro h
  exact absurd (h [0xE9, 120] [120] 1 (by decide) (by decide) (by decide)) (by decide)

/-- MUTANT 6 (width law): byte = code point (every width 1). Witness `"éx"`:
    predicts 1, byte offset 2. -/
theorem unitWidth_stub_fails : ¬ WidthLaw (fun _ => 1) := by
  intro h
  exact absurd (h [0xE9, 120] [120] 1 (by decide) (by decide) (by decide)) (by decide)

/-- Off-by-one width table at the 3-byte boundary: `cp ≤ 0x800` → 2 bytes
    (U+0800 itself mis-sized; the classic `<`/`≤` slip). -/
def utf8UnitsBad3 (cp : Int) : Nat :=
  if cp < 0x80 then 1 else if cp ≤ 0x800 then 2 else if cp < 0x10000 then 3 else 4

/-- MUTANT 7 (width law): off-by-one at the 3-byte boundary. Witness
    `"ࠀx"`: `E0 A0 80 78`, byte offset 3, mutant predicts 2. `"€x"`
    (U+20AC) does NOT discriminate — the witness must be the boundary value. -/
theorem width3Boundary_stub_fails : ¬ WidthLaw utf8UnitsBad3 := by
  intro h
  exact absurd (h [0x800, 120] [120] 1 (by decide) (by decide) (by decide)) (by decide)

/-- Off-by-one width table at the 4-byte boundary: `cp ≤ 0x10000` → 3 bytes
    (U+10000 itself mis-sized). -/
def utf8UnitsNo4 (cp : Int) : Nat :=
  if cp < 0x80 then 1 else if cp < 0x800 then 2 else if cp ≤ 0x10000 then 3 else 4

/-- MUTANT 8 (width law): off-by-one at the 4-byte boundary. Witness
    `"\U00010000x"`: `F0 90 80 80 78`, byte offset 4, mutant predicts 3.
    `"𝔸x"` (U+1D538) does NOT discriminate — the witness must be U+10000. -/
theorem width4Boundary_stub_fails : ¬ WidthLaw utf8UnitsNo4 := by
  intro h
  exact absurd (h [0x10000, 120] [120] 1 (by decide) (by decide) (by decide)) (by decide)

/-- The width-preserving scalar permutation U+1234 ↔ U+1235 (both 3-byte; the
    codex L5 adversarial satisfier, 2026-10-08). -/
def perm1234 (cp : Int) : Int :=
  if cp = 0x1234 then 0x1235 else if cp = 0x1235 then 0x1234 else cp

/-- MUTANT 9: a WRONG ENCODER — standard UTF-8 of a permuted scalar. It encodes
    U+1234 as `E1 88 B5` (CPython: `E1 88 B4`). Every width, offset and
    self-synchronisation property is preserved, so it SATISFIES `WidthLaw`-shaped
    and `FindFaithful`-shaped statements (pinned as non-discrimination in §6) — the
    headlines cannot kill it. Only the round trip through the independent decoder
    does: `utf8Decode (permutedEncode [0x1234]) = some [0x1235] ≠ some [0x1234]`. -/
def permutedEncode (cps : List Int) : List Nat := utf8Encode (cps.map perm1234)

/-- MUTANT 9 (round trip): the permuted encoder is NOT standard UTF-8. Witness
    `[0x1234]`. NOTE the existing 282,297-check corpus never drew U+1234/U+1235 and
    the five headlines hold for this mutant on EVERY input — which is why the fix is
    the decoder + an EXHAUSTIVE binding, not two more witnesses (S4). -/
theorem permutedEncoder_stub_fails : ¬ RoundTrip permutedEncode := by
  intro h
  exact absurd (h [0x1234] (by decide)) (by decide)

/-- MUTANT 10 (Q8, r3): an OVERLONG-ACCEPTING decoder — `utf8Decode` with the `E0 → A0..BF`
    second-byte column dropped (`lo := 0x80` for every 3-byte lead). It accepts the overlong
    `E0 80 80` as U+0000. The ONLY change from `utf8Decode` is the marked line. -/
def utf8DecodeOverlong : List Nat → Option (List Int)
  | [] => some []
  | b0 :: rest =>
    if b0 ≤ 0x7F then (utf8DecodeOverlong rest).map ((b0 : Int) :: ·)
    else if inByteRange b0 0xC2 0xDF then
      match rest with
      | b1 :: rest' =>
        if inByteRange b1 0x80 0xBF then
          (utf8DecodeOverlong rest').map
            (((((b0 &&& 0x1F) <<< 6) ||| (b1 &&& 0x3F) : Nat) : Int) :: ·)
        else none
      | [] => none
    else if inByteRange b0 0xE0 0xEF then
      match rest with
      | b1 :: b2 :: rest' =>
        let lo := 0x80                                        -- MUTATION: was `if b0 = 0xE0 then 0xA0 else 0x80`
        let hi := if b0 = 0xED then 0x9F else 0xBF
        if inByteRange b1 lo hi && inByteRange b2 0x80 0xBF then
          (utf8DecodeOverlong rest').map
            (((((b0 &&& 0x0F) <<< 12) ||| ((b1 &&& 0x3F) <<< 6) ||| (b2 &&& 0x3F) : Nat) : Int) :: ·)
        else none
      | _ => none
    else if inByteRange b0 0xF0 0xF4 then
      match rest with
      | b1 :: b2 :: b3 :: rest' =>
        let lo := if b0 = 0xF0 then 0x90 else 0x80
        let hi := if b0 = 0xF4 then 0x8F else 0xBF
        if inByteRange b1 lo hi && inByteRange b2 0x80 0xBF && inByteRange b3 0x80 0xBF then
          (utf8DecodeOverlong rest').map
            (((((b0 &&& 0x07) <<< 18) ||| ((b1 &&& 0x3F) <<< 12) ||| ((b2 &&& 0x3F) <<< 6)
               ||| (b3 &&& 0x3F) : Nat) : Int) :: ·)
        else none
      | _ => none
    else none

/-- MUTANT 10 (decoder canonicity): the overlong-accepting decoder is NOT canonical. Witness
    `E0 80 80` ↦ `some [0]`, but `utf8Encode [0] = [0]`. -/
theorem overlongAccepting_stub_fails : ¬ DecodeCanonical utf8DecodeOverlong := by
  intro h
  exact absurd (h [0xE0, 0x80, 0x80] [0] (by decide)).2 (by decide)

/-- MUTANT 11 (Q8, r3): a SURROGATE-ACCEPTING decoder — `utf8Decode` with the `ED → 80..9F`
    column dropped (`hi := 0xBF` for every 3-byte lead). It accepts `ED A0 80` as U+D800 (a
    WTF-8 / CESU-8 decoder's behaviour). The ONLY change from `utf8Decode` is the marked line. -/
def utf8DecodeSurrogate : List Nat → Option (List Int)
  | [] => some []
  | b0 :: rest =>
    if b0 ≤ 0x7F then (utf8DecodeSurrogate rest).map ((b0 : Int) :: ·)
    else if inByteRange b0 0xC2 0xDF then
      match rest with
      | b1 :: rest' =>
        if inByteRange b1 0x80 0xBF then
          (utf8DecodeSurrogate rest').map
            (((((b0 &&& 0x1F) <<< 6) ||| (b1 &&& 0x3F) : Nat) : Int) :: ·)
        else none
      | [] => none
    else if inByteRange b0 0xE0 0xEF then
      match rest with
      | b1 :: b2 :: rest' =>
        let lo := if b0 = 0xE0 then 0xA0 else 0x80
        let hi := 0xBF                                        -- MUTATION: was `if b0 = 0xED then 0x9F else 0xBF`
        if inByteRange b1 lo hi && inByteRange b2 0x80 0xBF then
          (utf8DecodeSurrogate rest').map
            (((((b0 &&& 0x0F) <<< 12) ||| ((b1 &&& 0x3F) <<< 6) ||| (b2 &&& 0x3F) : Nat) : Int) :: ·)
        else none
      | _ => none
    else if inByteRange b0 0xF0 0xF4 then
      match rest with
      | b1 :: b2 :: b3 :: rest' =>
        let lo := if b0 = 0xF0 then 0x90 else 0x80
        let hi := if b0 = 0xF4 then 0x8F else 0xBF
        if inByteRange b1 lo hi && inByteRange b2 0x80 0xBF && inByteRange b3 0x80 0xBF then
          (utf8DecodeSurrogate rest').map
            (((((b0 &&& 0x07) <<< 18) ||| ((b1 &&& 0x3F) <<< 12) ||| ((b2 &&& 0x3F) <<< 6)
               ||| (b3 &&& 0x3F) : Nat) : Int) :: ·)
        else none
      | _ => none
    else none

/-- MUTANT 11 (decoder canonicity): the surrogate-accepting decoder is NOT canonical. Witness
    `ED A0 80` ↦ `some [0xD800]`, and U+D800 is not a scalar (D76). -/
theorem surrogateAccepting_stub_fails : ¬ DecodeCanonical utf8DecodeSurrogate := by
  intro h
  exact absurd (h [0xED, 0xA0, 0x80] [0xD800] (by decide)).1 (by decide)

/-! ## 6. Concrete witnesses — CHECKED BY THIS BUILD (`#guard`), each row
cross-checked against CPython 3.14.7 (`s.find(t)` vs `s.encode().find(t.encode())`,
`len(s[:i].encode())`; see UTF8_DEVIATION_STATEMENTS.md §2 for the oracle run).
These pin ADMISSIBILITY (the preconditions hold on real inputs), SOUNDNESS (the
reference value is CPython's) and the DISCRIMINATION of every mutant. -/

-- Encoding pins (Table 3-6 boundaries), CPython `chr(c).encode()`:
#guard utf8Bytes 0x7F = [0x7F]
#guard utf8Bytes 0x80 = [0xC2, 0x80]
#guard utf8Bytes 0xE9 = [0xC3, 0xA9]                   -- é
#guard utf8Bytes 0x7FF = [0xDF, 0xBF]
#guard utf8Bytes 0x800 = [0xE0, 0xA0, 0x80]
#guard utf8Bytes 0x20AC = [0xE2, 0x82, 0xAC]           -- €
#guard utf8Bytes 0xFFFF = [0xEF, 0xBF, 0xBF]
#guard utf8Bytes 0x10000 = [0xF0, 0x90, 0x80, 0x80]
#guard utf8Bytes 0x1D538 = [0xF0, 0x9D, 0x94, 0xB8]    -- 𝔸 (the wave-19 witness)
#guard utf8Bytes 0x1F4A9 = [0xF0, 0x9F, 0x92, 0xA9]    -- 💩 (the wave-11 witness)
#guard utf8Bytes 0x10FFFF = [0xF4, 0x8F, 0xBF, 0xBF]
#guard utf8Encode [0xE9, 0x20AC, 0x1D538, 120] = [0xC3, 0xA9, 0xE2, 0x82, 0xAC, 0xF0, 0x9D, 0x94, 0xB8, 0x78]
-- widths and excess
#guard [utf8Units 0x7F, utf8Units 0x80, utf8Units 0x7FF, utf8Units 0x800, utf8Units 0xFFFF, utf8Units 0x10000]
       = [1, 2, 2, 3, 3, 4]
#guard utf8Len [0xE9, 0x20AC, 0x1D538, 120] = 10
#guard utf8Excess [0xE9, 0x20AC, 0x1D538] = 6
#guard utf8Len [0xE9, 0x20AC, 0x1D538, 120] = ([0xE9, 0x20AC, 0x1D538, 120] : List Int).length + utf8Excess [0xE9, 0x20AC, 0x1D538, 120]
-- NO surrogates: the scalar domain excludes U+D800..U+DFFF and > U+10FFFF
#guard decide (IsScalar 0xD800) = false
#guard decide (IsScalar 0xDFFF) = false
#guard decide (IsScalar 0x110000) = false
#guard decide (IsScalar (-1)) = false
#guard decide (IsScalar 0x10FFFF) = true
#guard decide (Scalars [0xE9, 0x20AC, 0x1D538, 120]) = true     -- admissibility: a real string is in-domain
-- every emitted byte is a byte (< 0x100) on the boundary scalars
#guard (utf8Encode [0, 0x7F, 0x80, 0x7FF, 0x800, 0xFFFF, 0x10000, 0x10FFFF]).all (· < 0x100)

-- ASCII: find == byte find == 2  (CPython: 'abx'.find('x') == 2 == b'abx'.find(b'x'))
#guard smFindSub [97, 98, 120] [120] = some 2
#guard bytesFindSub (utf8Encode [97, 98, 120]) (utf8Encode [120]) = some 2
#guard u8FindSub [97, 98, 120] [120] = some 2
#guard utf8FindKernel [97, 98, 120] [120] = some 2
#guard (utf8Encode [97, 98, 120]).all (· < 0x80) = true          -- the fast path is taken
-- absent / empty needle / empty hay (CPython: -1 / 0 / -1)
#guard smFindSub [97, 98, 99] [100] = none
#guard utf8FindKernel [97, 98, 99] [100] = none
#guard smFindSub [97, 98, 99] [] = some 0
#guard utf8FindKernel [97, 98, 99] [] = some 0
#guard utf8FindConv [] [] = some 0
#guard utf8FindKernel [] [97] = none
-- 2-byte: 'éx'.find('x') == 1; b'\xc3\xa9x'.find(b'x') == 2; excess 1
#guard smFindSub [0xE9, 120] [120] = some 1
#guard bytesFindSub (utf8Encode [0xE9, 120]) (utf8Encode [120]) = some 2
#guard u8FindSub [0xE9, 120] [120] = some 2
#guard utf8Excess (([0xE9, 120] : List Int).take 1) = 1
#guard utf8FindConv [0xE9, 120] [120] = some 1
#guard utf8FindKernel [0xE9, 120] [120] = some 1
#guard (utf8Encode [0xE9, 120]).all (· < 0x80) = false            -- the general path is taken
-- 2-byte, needle of LENGTH 2 (M12): 'éxy'.find('xy') == 1; b'\xc3\xa9xy'.find(b'xy') == 2
#guard smFindSub [0xE9, 120, 121] [120, 121] = some 1
#guard bytesFindSub (utf8Encode [0xE9, 120, 121]) (utf8Encode [120, 121]) = some 2
#guard utf8FindKernel [0xE9, 120, 121] [120, 121] = some 1
-- 3-byte: 'ࠀx'.find('x') == 1; bytes E0 A0 80 78 → byte offset 3; excess 2
#guard smFindSub [0x800, 120] [120] = some 1
#guard bytesFindSub (utf8Encode [0x800, 120]) (utf8Encode [120]) = some 3
#guard u8FindSub [0x800, 120] [120] = some 3
#guard utf8FindKernel [0x800, 120] [120] = some 1
-- 4-byte (astral): '𝔸x'.find('x') == 1; bytes F0 9D 94 B8 78 → byte offset 4; excess 3;
-- the UTF-16 law gives 2 (one astral) — three laws, three different offsets, one reference.
#guard smFindSub [0x1D538, 120] [120] = some 1
#guard bytesFindSub (utf8Encode [0x1D538, 120]) (utf8Encode [120]) = some 4
#guard u8FindSub [0x1D538, 120] [120] = some 4
#guard js16FindSub [0x1D538, 120] [120] = some 2
#guard utf8FindKernel [0x1D538, 120] [120] = some 1
-- mixed 2+3+4 prefix: 'é€𝔸x'.find('x') == 3; byte offset 9 = 3 + 6
#guard smFindSub [0xE9, 0x20AC, 0x1D538, 120] [120] = some 3
#guard bytesFindSub (utf8Encode [0xE9, 0x20AC, 0x1D538, 120]) (utf8Encode [120]) = some 9
#guard utf8FindKernel [0xE9, 0x20AC, 0x1D538, 120] [120] = some 3
-- non-ASCII needle, first occurrence, astral needle (CPython 1 / 0 / 1)
#guard utf8FindKernel [97, 0xE9, 98] [0xE9, 98] = some 1
#guard utf8FindKernel [0xE9, 0xE9] [0xE9] = some 0
#guard utf8FindKernel [120, 0x1F4A9, 121, 0x1F4A9] [0x1F4A9] = some 1
-- self-synchronisation witness: 'é' (C3 A9) does not contain '©' (C2 A9) although
-- they share the continuation byte A9 (CPython: 'é'.find('©') == -1)
#guard bytesFindSub (utf8Encode [0xE9]) (utf8Encode [0xA9]) = none
#guard smFindSub [0xE9] [0xA9] = none
-- conversion exactness at every boundary of 'é€𝔸x'
#guard (List.range 5).map (fun i => cpOffset (utf8Encode [0xE9, 0x20AC, 0x1D538, 120])
          (utf8Len (([0xE9, 0x20AC, 0x1D538, 120] : List Int).take i))) = [0, 1, 2, 3, 4]

-- MUTANT DISCRIMINATION (each mutant ≠ reference at its witness):
#guard bytesFindSub (utf8Encode [0xE9, 120]) (utf8Encode [120]) ≠ smFindSub [0xE9, 120] [120]   -- M1 byte index: 2 ≠ 1
#guard bytesFindSub (utf8Encode [0xE9, 120, 121]) (utf8Encode [120, 121]) ≠ smFindSub [0xE9, 120, 121] [120, 121]   -- M12 (|needle| = 2): 2 ≠ 1
#guard utf8FindFast true [0xE9, 120] [120] ≠ smFindSub [0xE9, 120] [120]                        -- M2 lying flag: 2 ≠ 1
#guard js16FindSub [0x1D538, 120] [120] ≠ smFindSub [0x1D538, 120] [120]                        -- M3 UTF-16 offset: 2 ≠ 1
#guard js16FindSub [0xE9, 120] [120] = smFindSub [0xE9, 120] [120]                              -- (M3 NOT discriminated by a BMP witness)
#guard (bytesFindSub (utf8Encode [97, 98, 120]) (utf8Encode [120])).map
         (fun j => ((utf8Encode [97, 98, 120]).take j).countP isCont) = some 0                   -- M4 cont count: 0 ≠ 2
#guard sumWidth utf16Units (([0xE9, 120] : List Int).take 1) = 1                                -- M5 UTF-16 widths: 1 ≠ 2
#guard sumWidth (fun _ => 1) (([0xE9, 120] : List Int).take 1) = 1                              -- M6 unit widths: 1 ≠ 2
#guard sumWidth utf8UnitsBad3 (([0x800, 120] : List Int).take 1) = 2                            -- M7: 2 ≠ 3 at U+0800
#guard sumWidth utf8UnitsBad3 (([0x20AC, 120] : List Int).take 1) = 3                           -- (M7 NOT discriminated by €)
#guard sumWidth utf8UnitsNo4 (([0x10000, 120] : List Int).take 1) = 3                           -- M8: 3 ≠ 4 at U+10000
#guard sumWidth utf8UnitsNo4 (([0x1D538, 120] : List Int).take 1) = 4                           -- (M8 NOT discriminated by 𝔸)
-- and the REAL table predicts the byte search at every witness
#guard sumWidth utf8Units (([0xE9, 120] : List Int).take 1) = 2
#guard sumWidth utf8Units (([0x800, 120] : List Int).take 1) = 3
#guard sumWidth utf8Units (([0x10000, 120] : List Int).take 1) = 4
#guard sumWidth utf8Units (([0xE9, 0x20AC, 0x1D538, 120] : List Int).take 3) = 9

-- DECODER (§1b): ACCEPT witnesses — CPython `bytes(..).decode('utf-8')` at every Table 3-6 boundary
#guard utf8Decode [] = some []
#guard utf8Decode [0x00] = some [0]
#guard utf8Decode [0x7F] = some [0x7F]
#guard utf8Decode [0xC2, 0x80] = some [0x80]
#guard utf8Decode [0xC3, 0xA9, 0x78] = some [0xE9, 0x78]                       -- 'éx'
#guard utf8Decode [0xDF, 0xBF] = some [0x7FF]
#guard utf8Decode [0xE0, 0xA0, 0x80] = some [0x800]
#guard utf8Decode [0xE1, 0x88, 0xB4] = some [0x1234]                            -- the L5 scalar
#guard utf8Decode [0xE1, 0x88, 0xB5] = some [0x1235]
#guard utf8Decode [0xE2, 0x82, 0xAC] = some [0x20AC]
#guard utf8Decode [0xED, 0x9F, 0xBF] = some [0xD7FF]                            -- last before surrogates
#guard utf8Decode [0xEE, 0x80, 0x80] = some [0xE000]                            -- first after surrogates
#guard utf8Decode [0xEF, 0xBF, 0xBF] = some [0xFFFF]
#guard utf8Decode [0xF0, 0x90, 0x80, 0x80] = some [0x10000]
#guard utf8Decode [0xF0, 0x9D, 0x94, 0xB8] = some [0x1D538]
#guard utf8Decode [0xF4, 0x8F, 0xBF, 0xBF] = some [0x10FFFF]
#guard utf8Decode [0xC3, 0xA9, 0xE2, 0x82, 0xAC, 0xF0, 0x9D, 0x94, 0xB8, 0x78] = some [0xE9, 0x20AC, 0x1D538, 120]
-- DECODER: REJECT witnesses (CPython raises UnicodeDecodeError on each)
#guard utf8Decode [0xC0, 0x80] = none                 -- overlong NUL (2-byte lead C0)
#guard utf8Decode [0xC1, 0xBF] = none                 -- overlong U+007F (lead C1)
#guard utf8Decode [0xE0, 0x80, 0x80] = none           -- overlong 3-byte (E0 needs A0..BF)
#guard utf8Decode [0xE0, 0x9F, 0xBF] = none           -- overlong U+07FF as 3 bytes
#guard utf8Decode [0xF0, 0x80, 0x80, 0x80] = none     -- overlong 4-byte (F0 needs 90..BF)
#guard utf8Decode [0xF0, 0x8F, 0xBF, 0xBF] = none     -- overlong U+FFFF as 4 bytes
#guard utf8Decode [0xED, 0xA0, 0x80] = none           -- U+D800 (surrogate; ED needs 80..9F)
#guard utf8Decode [0xED, 0xBF, 0xBF] = none           -- U+DFFF (surrogate)
#guard utf8Decode [0xF4, 0x90, 0x80, 0x80] = none     -- U+110000 (> U+10FFFF; F4 needs 80..8F)
#guard utf8Decode [0xF5, 0x80, 0x80, 0x80] = none     -- lead F5 (never well-formed)
#guard utf8Decode [0xF8, 0x88, 0x80, 0x80, 0x80] = none -- obsolete 5-byte form
#guard utf8Decode [0xFF] = none
#guard utf8Decode [0xC3] = none                       -- truncated 2-byte
#guard utf8Decode [0xE2, 0x82] = none                 -- truncated 3-byte
#guard utf8Decode [0xF0, 0x9D, 0x94] = none           -- truncated 4-byte
#guard utf8Decode [0x80] = none                       -- stray continuation byte
#guard utf8Decode [0x61, 0xA9] = none                 -- stray continuation after ASCII
#guard utf8Decode [0xC3, 0x29] = none                 -- continuation out of range (29 < 80)
#guard utf8Decode [0xC3, 0xC3, 0xA9] = none           -- lead where a continuation is due
#guard utf8Decode [0x100] = none                      -- not a byte (the carrier is Nat)
#guard utf8Decode [0xC3, 0xA9, 0xC0, 0x80] = none     -- a bad sequence anywhere rejects the whole list
-- the decoder's accept set IS the encoder's image (utf8Decode_eq_some_iff), on the boundary scalars
#guard utf8Decode (utf8Encode [0, 0x7F, 0x80, 0x7FF, 0x800, 0x1234, 0xD7FF, 0xE000, 0xFFFF, 0x10000, 0x10FFFF])
       = some [0, 0x7F, 0x80, 0x7FF, 0x800, 0x1234, 0xD7FF, 0xE000, 0xFFFF, 0x10000, 0x10FFFF]
-- the UInt8 bridge (Q3): same decoder, byte-typed buffer
#guard utf8DecodeU8 [0xC3, 0xA9, 0x78] = some [0xE9, 0x78]
#guard utf8DecodeU8 [0xC0, 0x80] = none
-- the two continuation-byte notions agree on EVERY byte (isCont_eq_inByteRange), and both equal
-- the kernel's mask test (isCont_eq_mask)
#guard (List.range 0x100).all (fun b => isCont b == inByteRange b 0x80 0xBF)
#guard (List.range 0x100).all (fun b => isCont b == ((b &&& 0xC0) == 0x80))
-- MUTANTS 10/11 (Q8): the wrong decoders ACCEPT what the reference REJECTS …
#guard utf8DecodeOverlong [0xE0, 0x80, 0x80] = some [0]                           -- M10 accepts overlong NUL
#guard utf8DecodeSurrogate [0xED, 0xA0, 0x80] = some [0xD800]                     -- M11 accepts U+D800
#guard utf8DecodeOverlong [0xC3, 0xA9, 0x78] = utf8Decode [0xC3, 0xA9, 0x78]      -- (M10 agrees on valid input)
#guard utf8DecodeSurrogate [0xE2, 0x82, 0xAC] = utf8Decode [0xE2, 0x82, 0xAC]     -- (M11 agrees on valid input)
-- … and the canonicity predicate kills them: the accepted value is not a scalar / not the bytes' encoding
#guard utf8Encode [0] ≠ [0xE0, 0x80, 0x80]                                        -- M10 KILLED (not canonical)
#guard decide (Scalars [0xD800]) = false                                          -- M11 KILLED (not a scalar)
#guard utf8Decode [0xE0, 0x80, 0x80] = none                                       -- the reference rejects both
#guard utf8Decode [0xED, 0xA0, 0x80] = none

-- MUTANT 9 (permuted encoder): WRONG bytes at U+1234 …
#guard permutedEncode [0x1234] = [0xE1, 0x88, 0xB5]                               -- CPython: E1 88 B4
#guard utf8Encode [0x1234] = [0xE1, 0x88, 0xB4]
-- … which the width / offset / find predicates do NOT see (NON-discrimination, pinned):
#guard bytesFindSub (permutedEncode [0x1234, 120]) (permutedEncode [120]) = some 3    -- = i + excess, as the headline predicts
#guard bytesFindSub (permutedEncode [0x1234, 120]) (permutedEncode [120]) = u8FindSub [0x1234, 120] [120]
#guard (bytesFindSub (permutedEncode [0x1234, 120]) (permutedEncode [120])).map
         (cpOffset (permutedEncode [0x1234, 120])) = smFindSub [0x1234, 120] [120]  -- FindFaithful-shaped: 1 = 1
#guard (permutedEncode [0x1235, 0x1234]).length = utf8Len [0x1235, 0x1234]
-- … and which the ROUND TRIP kills (M9: decoded ≠ encoded input):
#guard utf8Decode (permutedEncode [0x1234]) = some [0x1235]
#guard utf8Decode (permutedEncode [0x1234]) ≠ some [0x1234]                      -- M9 KILLED
#guard utf8Decode (permutedEncode [0x61, 0x1235, 0x78]) ≠ some [0x61, 0x1235, 0x78]
#guard utf8Decode (permutedEncode [0xE9, 0x20AC, 0x1D538, 120]) = some [0xE9, 0x20AC, 0x1D538, 120]  -- (M9 NOT discriminated by any witness of §2)

/-! ## 7. Axiom pins (phase 2, Q6) — per-declaration `#print axioms`, build-checked by `#guard_msgs`,
for EVERY theorem of this module (the approved statements AND the §3b infrastructure, so a change in
any proof's trust base is visible). Laws: `[propext, Quot.sound]` at most; stubs M1–M8 and M12:
axiom-free; stubs M9–M11: `[propext]` (deciding the `Scalars` / `DecodeCanonical` witness goes
through `decide` on a `Prop`-valued definition, which uses `propext`); NO
`Classical.choice` anywhere (every `omega` call is on a single atom/equality — a conjunction or iff
GOAL handed to `omega` pulls in `Classical.choice`, so those are split by hand), no native evaluation, no
proof-hole axiom. The whole-tree gate (`comparator/whole_tree_axiom_gate.py`) replays every declaration in the
kernel as the second, independent check. -/

/-- info: 'Utf8Deviation.land_3F' depends on axioms: [propext] -/
#guard_msgs in #print axioms land_3F

/-- info: 'Utf8Deviation.land_1F' depends on axioms: [propext] -/
#guard_msgs in #print axioms land_1F

/-- info: 'Utf8Deviation.land_0F' depends on axioms: [propext] -/
#guard_msgs in #print axioms land_0F

/-- info: 'Utf8Deviation.land_07' depends on axioms: [propext] -/
#guard_msgs in #print axioms land_07

/-- info: 'Utf8Deviation.or_eq_add' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms or_eq_add

/-- info: 'Utf8Deviation.assemble2' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms assemble2

/-- info: 'Utf8Deviation.assemble3' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms assemble3

/-- info: 'Utf8Deviation.assemble4' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms assemble4

/-- info: 'Utf8Deviation.inByteRange_eq_true' depends on axioms: [propext] -/
#guard_msgs in #print axioms inByteRange_eq_true

/-- info: 'Utf8Deviation.inByteRange_eq_false' depends on axioms: [propext] -/
#guard_msgs in #print axioms inByteRange_eq_false

/-- info: 'Utf8Deviation.isScalar_natCast' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms isScalar_natCast

/-- info: 'Utf8Deviation.isScalar_of_bounds' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms isScalar_of_bounds

/-- info: 'Utf8Deviation.scalars_cons' depends on axioms: [propext] -/
#guard_msgs in #print axioms scalars_cons

/-- info: 'Utf8Deviation.scalars_of_cons' does not depend on any axioms -/
#guard_msgs in #print axioms scalars_of_cons

/-- info: 'Utf8Deviation.scalars_take' does not depend on any axioms -/
#guard_msgs in #print axioms scalars_take

/-- info: 'Utf8Deviation.utf8Units_pos' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Units_pos

/-- info: 'Utf8Deviation.utf8Units_ge_two' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Units_ge_two

/-- info: 'Utf8Deviation.utf8Bytes_length' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Bytes_length

/-- info: 'Utf8Deviation.utf8Encode_append' depends on axioms: [propext] -/
#guard_msgs in #print axioms utf8Encode_append

/-- info: 'Utf8Deviation.utf8Bytes_natCast_2' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Bytes_natCast_2

/-- info: 'Utf8Deviation.utf8Bytes_natCast_3' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Bytes_natCast_3

/-- info: 'Utf8Deviation.utf8Bytes_natCast_4' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Bytes_natCast_4

/-- info: 'Utf8Deviation.utf8Bytes_shape' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Bytes_shape

/-- info: 'Utf8Deviation.countP_notCont_cont' depends on axioms: [propext] -/
#guard_msgs in #print axioms countP_notCont_cont

/-- info: 'Utf8Deviation.countP_notCont_utf8Bytes' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms countP_notCont_utf8Bytes

/-- info: 'Utf8Deviation.countP_notCont_utf8Encode' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms countP_notCont_utf8Encode

/-- info: 'Utf8Deviation.ascii_of_encode_ascii' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms ascii_of_encode_ascii

/-- info: 'Utf8Deviation.utf8Excess_pos' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Excess_pos

/-- info: 'Utf8Deviation.sumWidth_utf8Units' depends on axioms: [propext] -/
#guard_msgs in #print axioms sumWidth_utf8Units

/-- info: 'Utf8Deviation.leadStart_utf8Encode' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms leadStart_utf8Encode

/-- info: 'Utf8Deviation.bytesFindSub_nil_needle' depends on axioms: [propext] -/
#guard_msgs in #print axioms bytesFindSub_nil_needle

/-- info: 'Utf8Deviation.bytesFindSub_cons_cont' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms bytesFindSub_cons_cont

/-- info: 'Utf8Deviation.bytesFindSub_cont_prefix' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms bytesFindSub_cont_prefix

/-- info: 'Utf8Deviation.bytesFindSub_bytes_append' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms bytesFindSub_bytes_append

/-- info: 'Utf8Deviation.utf8Decode_bytes_append' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Decode_bytes_append

/-- info: 'Utf8Deviation.utf8Decode_encode_append' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Decode_encode_append

/-- info: 'Utf8Deviation.bytes3_of_cols' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms bytes3_of_cols

/-- info: 'Utf8Deviation.bytes4_of_cols' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms bytes4_of_cols

/-- info: 'Utf8Deviation.utf8Decode_canonical' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Decode_canonical

/-- info: 'Utf8Deviation.isPrefixOf_encode' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms isPrefixOf_encode

/-- info: 'Utf8Deviation.u8FindSub_eq_smFindSub_map_aux' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms u8FindSub_eq_smFindSub_map_aux

/-- info: 'Utf8Deviation.utf8Len_eq_length_add_excess' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Len_eq_length_add_excess

/-- info: 'Utf8Deviation.utf8Encode_length' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Encode_length

/-- info: 'Utf8Deviation.utf8Encode_prefix_determinism' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Encode_prefix_determinism

/-- info: 'Utf8Deviation.cpOffset_utf8Len_take' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms cpOffset_utf8Len_take

/-- info: 'Utf8Deviation.u8FindSub_eq_smFindSub_add_excess' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms u8FindSub_eq_smFindSub_add_excess

/-- info: 'Utf8Deviation.u8FindSub_eq_smFindSub_map' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms u8FindSub_eq_smFindSub_map

/-- info: 'Utf8Deviation.bytesFindSub_utf8Encode' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms bytesFindSub_utf8Encode

/-- info: 'Utf8Deviation.utf8ByteOffset_eq_smFindSub_add_excess' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8ByteOffset_eq_smFindSub_add_excess

/-- info: 'Utf8Deviation.widthLaw_utf8Units' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms widthLaw_utf8Units

/-- info: 'Utf8Deviation.smFindSub_ne_utf8Byte_nonascii' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms smFindSub_ne_utf8Byte_nonascii

/-- info: 'Utf8Deviation.utf8ByteOffset_gt_of_nonascii' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8ByteOffset_gt_of_nonascii

/-- info: 'Utf8Deviation.utf8FindConv_faithful' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8FindConv_faithful

/-- info: 'Utf8Deviation.u8FindSub_eq_smFindSub_ascii' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms u8FindSub_eq_smFindSub_ascii

/-- info: 'Utf8Deviation.cpOffset_ascii' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms cpOffset_ascii

/-- info: 'Utf8Deviation.utf8Find_ascii_fast_path' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Find_ascii_fast_path

/-- info: 'Utf8Deviation.utf8FindKernel_faithful' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8FindKernel_faithful

/-- info: 'Utf8Deviation.utf8Decode_utf8Encode' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Decode_utf8Encode

/-- info: 'Utf8Deviation.roundTrip_utf8Encode' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms roundTrip_utf8Encode

/-- info: 'Utf8Deviation.utf8Decode_eq_some_iff' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Decode_eq_some_iff

/-- info: 'Utf8Deviation.utf8Encode_injective' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Encode_injective

/-- info: 'Utf8Deviation.utf8Decode_nonneg' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms utf8Decode_nonneg

/-- info: 'Utf8Deviation.decodeCanonical_utf8Decode' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms decodeCanonical_utf8Decode

/-- info: 'Utf8Deviation.isCont_eq_inByteRange' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms isCont_eq_inByteRange

/-- info: 'Utf8Deviation.isCont_eq_mask' depends on axioms: [propext] -/
#guard_msgs in #print axioms isCont_eq_mask

/-- info: 'Utf8Deviation.utf8ByteIndex_stub_fails' does not depend on any axioms -/
#guard_msgs in #print axioms utf8ByteIndex_stub_fails

/-- info: 'Utf8Deviation.lyingFlag_stub_fails' does not depend on any axioms -/
#guard_msgs in #print axioms lyingFlag_stub_fails

/-- info: 'Utf8Deviation.utf16Offset_stub_fails' does not depend on any axioms -/
#guard_msgs in #print axioms utf16Offset_stub_fails

/-- info: 'Utf8Deviation.contCount_stub_fails' does not depend on any axioms -/
#guard_msgs in #print axioms contCount_stub_fails

/-- info: 'Utf8Deviation.utf8ByteIndex_longNeedle_stub_fails' does not depend on any axioms -/
#guard_msgs in #print axioms utf8ByteIndex_longNeedle_stub_fails

/-- info: 'Utf8Deviation.utf16Width_stub_fails' does not depend on any axioms -/
#guard_msgs in #print axioms utf16Width_stub_fails

/-- info: 'Utf8Deviation.unitWidth_stub_fails' does not depend on any axioms -/
#guard_msgs in #print axioms unitWidth_stub_fails

/-- info: 'Utf8Deviation.width3Boundary_stub_fails' does not depend on any axioms -/
#guard_msgs in #print axioms width3Boundary_stub_fails

/-- info: 'Utf8Deviation.width4Boundary_stub_fails' does not depend on any axioms -/
#guard_msgs in #print axioms width4Boundary_stub_fails

/-- info: 'Utf8Deviation.permutedEncoder_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms permutedEncoder_stub_fails

/-- info: 'Utf8Deviation.overlongAccepting_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms overlongAccepting_stub_fails

/-- info: 'Utf8Deviation.surrogateAccepting_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms surrogateAccepting_stub_fails

end Utf8Deviation
