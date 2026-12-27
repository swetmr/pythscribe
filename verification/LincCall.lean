/- LINC: the CALL contract of an admitted callable (L8).

   L3 / L7 (LincAdmission.lean) say "an observed cell is CPython's observation or the refusal with the name's key".
   For the CALL cells of an admitted callable that is the contract only on the calls CPython accepts. This module
   states what an admitted call guarantees on EVERY generated call cell, the invalid calls included, and what it
   only reports:

   guaranteed (a cell outside this is REJECTED by `callOK`)
     * CPython returns  -> the head returns the SAME value, or raises, or refuses with the entry's own key.
                           It never returns another value and never hangs.
     * CPython raises   -> the head raises, or refuses with the entry's own key. It never returns.
     * an ARITY refusal (the key's domain is the arity domain) occurs only where CPython raises TypeError.
     * every refusal carries the entry's own key (any domain of that entry, or the owner's refused domain).
   reported, accepted (`classOf`; counted by `tally`, so the accepted amount is a kernel-checked number)
     * `valLoud`    CPython returns and the head raises (a loud over-rejection);
     * `errDiffers` CPython raises and the head raises: the SAME exception or ANOTHER type / message. The digest
                    of a raise is recorded but not compared: the error path is not claimed equal.

   The statement is a decision over recorded outcomes: nothing is assumed about the runtime. The generated module
   `LincCallObserved.lean` (scripts/gen_linc_call_lean.py) instantiates it. Every arm `callOK` rejects has a false
   world below (`F_call_*`); every arm it accepts WITHOUT equality has a witness that names its class (`A_call_*`),
   so an acceptance can not hide in the definition. -/
import LincAdmission

namespace Linc

/-- What CPython did with one call cell. `raise te d`: it raised; `te` = the exception is a `TypeError`. -/
inductive Cpy where
  | ret (d : Nat)
  | raise (te : Bool) (d : Nat)
  deriving DecidableEq, Repr

/-- What the head did with the same cell. `refused k`: a compile-time or run-time refusal with key `k`; `hang`:
    the program's time limit; `other`: anything else (a crash, a compile error that is not a refusal). -/
inductive Out where
  | ret (d : Nat)
  | raise (d : Nat)
  | refused (k : Key)
  | hang
  | other
  deriving DecidableEq, Repr

/-- Cells of one entry with the same outcome shape: their number, the fingerprint of their ids, and the two
    outcomes (a digest stands for the list of the cells' recorded observations, in id order). -/
structure CallPart where
  cells : Nat
  ids : Nat
  cpy : Cpy
  head : Out
  deriving Repr

/-- The call cells of one callable entry on one lane. -/
structure CallCell where
  lane : Lane
  name : Nat
  parts : List CallPart
  deriving Repr

/-- The call cells of one (axis, owner). -/
structure CallBlock where
  axis : Axis
  owner : Nat
  cells : List CallCell
  deriving Repr

/-- The interned codes the generator fixes: the ARITY refusal domain, and the name `*` of an owner-wide refused
    domain (`LINC:A:re.*#bytes`). -/
structure CallCodes where
  arity : Nat
  star : Nat
  deriving Repr

/-- `k` is a key of the entry `(axis, owner, name)` itself (any refused domain of it), or of its owner's refused
    domain. -/
def ownKey (cs : CallCodes) (a : Axis) (o n : Nat) (k : Key) : Bool :=
  decide (k.axis = a) && k.owner == o && (k.name == n || (k.name == cs.star && k.dom != 0))

/-- THE call contract on one part. -/
def callOK (cs : CallCodes) (a : Axis) (o n : Nat) (p : CallPart) : Bool :=
  match p.head, p.cpy with
  | .ret d, .ret d' => d == d'
  | .ret _, .raise _ _ => false
  | .raise _, _ => true
  | .refused k, .ret _ => ownKey cs a o n k && k.dom != cs.arity
  | .refused k, .raise te _ => ownKey cs a o n k && (k.dom != cs.arity || te)
  | .hang, _ => false
  | .other, _ => false

/-- **L8** the call contract over an observation list. -/
def CallContract (cs : CallCodes) (O : List CallBlock) : Prop :=
  ∀ b ∈ O, ∀ c ∈ b.cells, ∀ p ∈ c.parts, callOK cs b.axis b.owner c.name p = true

instance (cs : CallCodes) (O : List CallBlock) : Decidable (CallContract cs O) := by
  unfold CallContract; exact inferInstance

/-- The contract on one block, as a Boolean (what the generated module decides, block by block). -/
def blockCallOK (cs : CallCodes) (b : CallBlock) : Bool :=
  b.cells.all fun c => c.parts.all (callOK cs b.axis b.owner c.name)

/-- Checked blocks give the contract. -/
theorem callContract_of_blocks {cs : CallCodes} {O : List CallBlock}
    (h : ∀ b ∈ O, blockCallOK cs b = true) : CallContract cs O := by
  intro b hb c hc p hp
  have hbk := h b hb
  simp only [blockCallOK, List.all_eq_true] at hbk
  exact hbk c hc p hp

/-- Every call cell is the cell of a callable the table ADMITS for `call` on its lane. -/
def CallsAdmitted (T : Table) (O : List CallBlock) : Prop :=
  ∀ b ∈ O, ∀ c ∈ b.cells, admits T c.lane ⟨b.axis, b.owner, c.name, 0⟩ .call = true

instance (T : Table) (O : List CallBlock) : Decidable (CallsAdmitted T O) := by
  unfold CallsAdmitted; exact inferInstance

/-- Every callable the table admits for `call` on `js` HAS a call cell (nothing admitted goes unobserved). -/
def CallsCover (T : Table) (O : List CallBlock) : Prop :=
  ∀ tb ∈ T, ∀ e ∈ tb.entries, e.js.contains .call = true →
    ∃ b ∈ O, b.axis = tb.axis ∧ b.owner = tb.owner ∧ ∃ c ∈ b.cells, c.lane = .js ∧ c.name = e.name ∧ c.parts ≠ []

instance (T : Table) (O : List CallBlock) : Decidable (CallsCover T O) := by
  unfold CallsCover; exact inferInstance

/-! ## What the contract guarantees, for any observation list -/

/-- Where CPython returns and the head returns, the values are the same. -/
theorem call_no_wrong_value {cs : CallCodes} {O : List CallBlock} (h : CallContract cs O)
    {b : CallBlock} (hb : b ∈ O) {c : CallCell} (hc : c ∈ b.cells) {p : CallPart} (hp : p ∈ c.parts)
    {d d' : Nat} (hh : p.head = .ret d) (hc' : p.cpy = .ret d') : d = d' := by
  have := h b hb c hc p hp
  simp [callOK, hh, hc'] at this
  exact this

/-- No call cell hangs, and none ends in an unclassified failure. -/
theorem call_no_hang {cs : CallCodes} {O : List CallBlock} (h : CallContract cs O)
    {b : CallBlock} (hb : b ∈ O) {c : CallCell} (hc : c ∈ b.cells) {p : CallPart} (hp : p ∈ c.parts) :
    p.head ≠ .hang ∧ p.head ≠ .other := by
  have := h b hb c hc p hp
  constructor <;> intro hh <;> simp [callOK, hh] at this

/-- Where CPython raises, the head does not return (no invalid call is silently accepted). -/
theorem call_no_silent_accept {cs : CallCodes} {O : List CallBlock} (h : CallContract cs O)
    {b : CallBlock} (hb : b ∈ O) {c : CallCell} (hc : c ∈ b.cells) {p : CallPart} (hp : p ∈ c.parts)
    {te : Bool} {d : Nat} (hc' : p.cpy = .raise te d) : ∀ d', p.head ≠ .ret d' := by
  intro d' hh
  have := h b hb c hc p hp
  simp [callOK, hh, hc'] at this

/-- A refusal carries the entry's own key. -/
theorem call_refusal_own_key {cs : CallCodes} {O : List CallBlock} (h : CallContract cs O)
    {b : CallBlock} (hb : b ∈ O) {c : CallCell} (hc : c ∈ b.cells) {p : CallPart} (hp : p ∈ c.parts)
    {k : Key} (hh : p.head = .refused k) : ownKey cs b.axis b.owner c.name k = true := by
  have := h b hb c hc p hp
  cases hcp : p.cpy <;> simp [callOK, hh, hcp] at this <;> exact this.1

/-- An ARITY refusal occurs only where CPython raises TypeError. -/
theorem call_arity_refusal_sound {cs : CallCodes} {O : List CallBlock} (h : CallContract cs O)
    {b : CallBlock} (hb : b ∈ O) {c : CallCell} (hc : c ∈ b.cells) {p : CallPart} (hp : p ∈ c.parts)
    {k : Key} (hh : p.head = .refused k) (ha : k.dom = cs.arity) : ∃ d, p.cpy = .raise true d := by
  have := h b hb c hc p hp
  cases hcp : p.cpy with
  | ret d => simp [callOK, hh, hcp, ha] at this
  | raise te d =>
    simp [callOK, hh, hcp, ha] at this
    exact ⟨d, by rw [this.2]⟩

/-! ## What is reported -/

/-- The class of an accepted part. -/
inductive CallClass where
  | equal
  | refused
  | refusedArity
  | valLoud
  | errDiffers
  | rejected
  deriving DecidableEq, Repr

def classOf (cs : CallCodes) (a : Axis) (o n : Nat) (p : CallPart) : CallClass :=
  if callOK cs a o n p = false then .rejected else
  match p.head, p.cpy with
  | .ret _, _ => .equal
  | .raise _, .ret _ => .valLoud
  | .raise _, .raise _ _ => .errDiffers
  | .refused k, _ => if k.dom == cs.arity then .refusedArity else .refused
  | _, _ => .rejected

/-- The number of cells per class: (equal, refused, refusedArity, valLoud, errDiffers, rejected). -/
structure Tally where
  equal : Nat
  refused : Nat
  refusedArity : Nat
  valLoud : Nat
  errDiffers : Nat
  rejected : Nat
  deriving DecidableEq, Repr

def Tally.add (t : Tally) (c : CallClass) (n : Nat) : Tally :=
  match c with
  | .equal => { t with equal := t.equal + n }
  | .refused => { t with refused := t.refused + n }
  | .refusedArity => { t with refusedArity := t.refusedArity + n }
  | .valLoud => { t with valLoud := t.valLoud + n }
  | .errDiffers => { t with errDiffers := t.errDiffers + n }
  | .rejected => { t with rejected := t.rejected + n }

def tallyCell (cs : CallCodes) (a : Axis) (o : Nat) (t : Tally) (c : CallCell) : Tally :=
  c.parts.foldl (fun t p => t.add (classOf cs a o c.name p) p.cells) t

def tallyBlock (cs : CallCodes) (t : Tally) (b : CallBlock) : Tally :=
  b.cells.foldl (tallyCell cs b.axis b.owner) t

/-- THE report: how many cells are equal, refused, refused for their arity, loud where CPython returns, and
    raising where CPython raises. -/
def tally (cs : CallCodes) (O : List CallBlock) : Tally :=
  O.foldl (tallyBlock cs) ⟨0, 0, 0, 0, 0, 0⟩

/-! ## The fixture and the false worlds -/

def csFix : CallCodes := ⟨7, 9⟩
/-- The entry's own key, its arity key, its owner's refused domain, another entry's key. -/
def kOwn : Key := ⟨.A, 1, 2, 0⟩
def kOwnType : Key := ⟨.A, 1, 2, 3⟩
def kArity : Key := ⟨.A, 1, 2, 7⟩
def kOwnerDom : Key := ⟨.A, 1, 9, 4⟩
def kOther : Key := ⟨.A, 1, 5, 0⟩
def kOtherOwner : Key := ⟨.A, 6, 2, 0⟩
def kOtherAxis : Key := ⟨.B, 1, 2, 0⟩
def kStarNoDom : Key := ⟨.A, 1, 9, 0⟩

def cWith (ps : List CallPart) : List CallBlock := [⟨.A, 1, [⟨.js, 2, ps⟩]⟩]

/-- A world with every accepted shape. -/
def cFixCalls : List CallBlock :=
  cWith [⟨5, 11, .ret 100, .ret 100⟩, ⟨2, 12, .raise true 200, .raise 200⟩, ⟨1, 13, .raise true 200, .raise 201⟩,
         ⟨1, 14, .ret 100, .raise 300⟩, ⟨3, 15, .raise true 200, .refused kArity⟩, ⟨1, 16, .ret 100, .refused kOwnType⟩,
         ⟨1, 17, .raise false 400, .refused kOwn⟩, ⟨1, 18, .ret 100, .refused kOwnerDom⟩]

set_option maxHeartbeats 10000 in
theorem fix_call_contract : CallContract csFix cFixCalls := by decide +kernel
set_option maxHeartbeats 10000 in
theorem fix_call_tally : tally csFix cFixCalls = ⟨5, 3, 3, 1, 3, 0⟩ := by decide +kernel

set_option maxHeartbeats 10000 in
/-- Accepted and REPORTED: the head raises where CPython returns (`valLoud`). -/
theorem A_call_val_loud :
    CallContract csFix (cWith [⟨1, 1, .ret 100, .raise 300⟩])
      ∧ classOf csFix .A 1 2 ⟨1, 1, .ret 100, .raise 300⟩ = .valLoud := by decide +kernel
set_option maxHeartbeats 10000 in
/-- Accepted and REPORTED: both raise, another exception (`errDiffers`; the digests differ and are not compared). -/
theorem A_call_err_differs :
    CallContract csFix (cWith [⟨1, 1, .raise false 200, .raise 201⟩])
      ∧ classOf csFix .A 1 2 ⟨1, 1, .raise false 200, .raise 201⟩ = .errDiffers := by decide +kernel
set_option maxHeartbeats 10000 in
/-- Accepted: the arity refusal where CPython raises TypeError (`refusedArity`). -/
theorem A_call_refused_arity :
    CallContract csFix (cWith [⟨1, 1, .raise true 200, .refused kArity⟩])
      ∧ classOf csFix .A 1 2 ⟨1, 1, .raise true 200, .refused kArity⟩ = .refusedArity := by decide +kernel

set_option maxHeartbeats 10000 in
/-- A silent wrong value. -/
theorem F_call_wrong_value : ¬ CallContract csFix (cWith [⟨1, 1, .ret 100, .ret 101⟩]) := by decide +kernel
set_option maxHeartbeats 10000 in
/-- A hang. -/
theorem F_call_hang : ¬ CallContract csFix (cWith [⟨1, 1, .ret 100, .hang⟩]) := by decide +kernel
set_option maxHeartbeats 10000 in
/-- A hang where CPython raises. -/
theorem F_call_hang_raise : ¬ CallContract csFix (cWith [⟨1, 1, .raise true 200, .hang⟩]) := by decide +kernel
set_option maxHeartbeats 10000 in
/-- An unclassified failure (a crash). -/
theorem F_call_other : ¬ CallContract csFix (cWith [⟨1, 1, .ret 100, .other⟩]) := by decide +kernel
set_option maxHeartbeats 10000 in
/-- ERR-SILENT: CPython rejects the call and the head returns (the arity class before the arity record). -/
theorem F_call_silent_accept : ¬ CallContract csFix (cWith [⟨1, 1, .raise true 200, .ret 100⟩]) := by
  decide +kernel
set_option maxHeartbeats 10000 in
/-- An arity refusal of a call CPython ACCEPTS (a wrong arity record). -/
theorem F_call_arity_on_return : ¬ CallContract csFix (cWith [⟨1, 1, .ret 100, .refused kArity⟩]) := by
  decide +kernel
set_option maxHeartbeats 10000 in
/-- An arity refusal of a call CPython rejects for ANOTHER reason (not a TypeError). -/
theorem F_call_arity_not_typeerror :
    ¬ CallContract csFix (cWith [⟨1, 1, .raise false 200, .refused kArity⟩]) := by decide +kernel
set_option maxHeartbeats 10000 in
/-- A refusal with another entry's key, another owner's, another axis's. -/
theorem F_call_other_key : ¬ CallContract csFix (cWith [⟨1, 1, .ret 100, .refused kOther⟩]) := by decide +kernel
set_option maxHeartbeats 10000 in
theorem F_call_other_owner : ¬ CallContract csFix (cWith [⟨1, 1, .ret 100, .refused kOtherOwner⟩]) := by
  decide +kernel
set_option maxHeartbeats 10000 in
theorem F_call_other_axis : ¬ CallContract csFix (cWith [⟨1, 1, .ret 100, .refused kOtherAxis⟩]) := by
  decide +kernel
set_option maxHeartbeats 10000 in
/-- The owner-wide key needs a domain (`LINC:A:re.*` alone is no key of an entry). -/
theorem F_call_star_no_domain : ¬ CallContract csFix (cWith [⟨1, 1, .ret 100, .refused kStarNoDom⟩]) := by
  decide +kernel
set_option maxHeartbeats 10000 in
/-- One bad part among good ones is not outvoted. -/
theorem F_call_one_bad_part :
    ¬ CallContract csFix (cWith [⟨5, 11, .ret 100, .ret 100⟩, ⟨1, 1, .raise true 200, .ret 100⟩]) := by
  decide +kernel
set_option maxHeartbeats 10000 in
/-- A rejected part is counted as rejected (the report can not show a rejected world as clean). -/
theorem F_call_tally_counts_rejected :
    (tally csFix (cWith [⟨5, 11, .ret 100, .ret 100⟩, ⟨4, 1, .raise true 200, .ret 100⟩])).rejected = 4 := by
  decide +kernel

/-! ## Coverage against the canonical manifest

`CallsCover` asks that every callable of a table has SOME call cell. The real sweep owes more: every cell KEY of the
canonical manifest (tests/linc/call_manifest.json: written from an unfiltered enumeration of the generator and
committed apart from any run). The manifest reaches this module as one `Owed` per callable: the number of cells owed
and the sum of their ids' fingerprints. Coverage is decided against it, so an observation that is missing, or a
sweep narrowed by a filter, leaves the obligation standing. -/

/-- One entry of the canonical manifest: the call cells owed for a callable on a lane (how many, and the sum of their
    ids' fingerprints modulo `2^128`). -/
structure Owed where
  axis : Axis
  owner : Nat
  lane : Lane
  name : Nat
  cells : Nat
  ids : Nat
  deriving Repr

/-- The modulus of the id-fingerprint sums (a part's `ids` is the sum over its cells). -/
def idMod : Nat := 2 ^ 128

/-- What was observed for one manifest entry: the number of its cells and the sum of their id fingerprints. -/
def observedFor (O : List CallBlock) (w : Owed) : Nat × Nat :=
  O.foldl (fun acc b =>
    if b.axis = w.axis ∧ b.owner = w.owner then
      b.cells.foldl (fun acc c =>
        if c.lane = w.lane ∧ c.name = w.name then
          c.parts.foldl (fun acc p => (acc.1 + p.cells, (acc.2 + p.ids) % idMod)) acc
        else acc) acc
    else acc) (0, 0)

/-- Every cell the manifest owes was observed: entry by entry, the same number of cells with the same ids. -/
def ManifestCovered (M : List Owed) (O : List CallBlock) : Prop :=
  ∀ w ∈ M, observedFor O w = (w.cells, w.ids)

instance (M : List Owed) (O : List CallBlock) : Decidable (ManifestCovered M O) := by
  unfold ManifestCovered; exact inferInstance

/-- Nothing was observed that the manifest does not list. -/
def ManifestOnly (M : List Owed) (O : List CallBlock) : Prop :=
  ∀ b ∈ O, ∀ c ∈ b.cells,
    ∃ w ∈ M, w.axis = b.axis ∧ w.owner = b.owner ∧ w.lane = c.lane ∧ w.name = c.name

instance (M : List Owed) (O : List CallBlock) : Decidable (ManifestOnly M O) := by
  unfold ManifestOnly; exact inferInstance

/-- An entry the manifest owes: two cells whose id fingerprints sum to 7. -/
def owedFix : Owed := ⟨.A, 1, .js, 1, 2, 7⟩

set_option maxHeartbeats 10000 in
/-- The witness: both cells observed (in two parts, with different outcomes) cover the entry. -/
theorem A_manifest_covered :
    ManifestCovered [owedFix] [⟨.A, 1, [⟨.js, 1, [⟨1, 3, .ret 0, .ret 0⟩, ⟨1, 4, .ret 0, .raise 0⟩]⟩]⟩] := by
  decide +kernel
set_option maxHeartbeats 10000 in
/-- No observation at all (a filtered sweep, a deleted entry): the entry stays owed. -/
theorem F_manifest_entry_missing : ¬ ManifestCovered [owedFix] [] := by decide +kernel
set_option maxHeartbeats 10000 in
/-- One of the two cells was not observed. -/
theorem F_manifest_cell_missing :
    ¬ ManifestCovered [owedFix] [⟨.A, 1, [⟨.js, 1, [⟨1, 3, .ret 0, .ret 0⟩]⟩]⟩] := by decide +kernel
set_option maxHeartbeats 10000 in
/-- The right NUMBER of cells, one of them another cell (another id). -/
theorem F_manifest_other_cell :
    ¬ ManifestCovered [owedFix] [⟨.A, 1, [⟨.js, 1, [⟨1, 3, .ret 0, .ret 0⟩, ⟨1, 5, .ret 0, .ret 0⟩]⟩]⟩] := by
  decide +kernel
set_option maxHeartbeats 10000 in
/-- The cells of ANOTHER callable do not cover the entry. -/
theorem F_manifest_other_entry :
    ¬ ManifestCovered [owedFix] [⟨.A, 1, [⟨.js, 2, [⟨2, 7, .ret 0, .ret 0⟩]⟩]⟩] := by decide +kernel
set_option maxHeartbeats 10000 in
/-- An observed callable the manifest does not list. -/
theorem F_manifest_unlisted :
    ¬ ManifestOnly [owedFix] [⟨.A, 1, [⟨.js, 2, [⟨1, 3, .ret 0, .ret 0⟩]⟩]⟩] := by decide +kernel

end Linc
