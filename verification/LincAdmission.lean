/- LINC M6: ADMISSION BY AN INCLUSION TABLE, with the router as a DEFINITION (plans/PLAN_LINC.md §4).

   What a reviewer needs, without reading a proof (the plain-word version is verification/LINC_STATEMENTS.md):
   * `admits T ℓ n k` is THE inclusion test: the name `n` has a table entry that lists the observation kind `k` on
     the lane `ℓ`. (The plan calls it `admit`; that word is a Lean escape hatch the axiom gate scans for.) The unit
     of admission is (name, lane, observation kind), not the name alone: an entry may list CALL while the `object`
     observation of the function object is refused with the entry's key.
   * `route T C ℓ n k` is a Lean FUNCTION of the table `T` and CPython's names `C`. In the generated modules `T` and
     `C` are `Linc.table` and `Linc.cnames`, GENERATED (scripts/gen_linc_lean.py) from `admission/inclusion.json`
     and `admission/cpython_names.json`, the files the shipped Rust and JS deciders are generated from. There is no
     free router and no hypothesis about one.
   * There is NO recorded decision field. What a head observation shows of the shipped decision is COMPUTED,
     `shipped p.head` (a compile refusal with its key, a run-time refusal with its key, a run, ...), and the binding
     L4 is `shipped p.head = shows ℓ (route T C ℓ n k)`. Whether the head observed CPython's outcome is COMPUTED,
     `faithful p`, from the two recorded digests (the head run's and the CPython run's).
   * L1 / L2 are properties of the DEFINITION `route`. They say nothing about what ships without L4.
   * L3 (faithful on the table), L4 (the shipping binding) and L7 (CPython's observation or the refusal with route's
     key, no third outcome) are stated over an observation list `O`; the generated `LincObserved*.lean` decide them
     over the recorded run, block by block. L3 follows from L4 and L7 (`faithful_of_binds_exact`).
   * L5 (`ObsComplete`): the observation list IS the independent manifest, row for row, with the same cell counts
     and cell-id fingerprints; and the manifest OWES a cell to every admitted (name, lane, kind), a CALL cell to
     every callable entry, and a `js` cell to every CPython name.
   * The generated modules do not decide these statements by searching the table for every cell. They hold the data
     as ONE co-located WORLD (`Chunk` / `Row`: each name with its table entry, whether it is CPython's, its manifest
     rows and its observed cells) and decide `chunkOK` per chunk plus the chunk order (`linkedTo`). `world_sound`
     PROVES that a checked world satisfies L4, L7, L5, sampling and table ⊆ CPython, the statements below unchanged,
     at the world's projections `tableOf` / `cnamesOf` / `manifestOf` / `observedOf`. The order check is what makes
     a row's own facts equal to what `route`'s lookups return (`F_world_dup_name`, `F_world_unlinked`).
   * Every false world is a proved theorem below (`F_*`), over the in-file fixture `tFix` / `cFix` / `gFix`.

   NOT covered: the abstraction of a program cell to (name, lane, kind) and the canonical observation string (the
   sweep's manifest and DIFFKIT's observer); the folding of cells into parts and the digests (the generator,
   bound by its `--check` and paired control); fragment preservation (PLAN_LINC L6: `C1C3C4Outcome.outcome_eq`,
   unchanged, not re-stated here); names the manifest has no cell for beyond what L5 owes. -/

namespace Linc

/-! ## Vocabulary -/

/-- The lanes a program can be compiled for. -/
inductive Lane where
  | js
  | wasm
  | py
  deriving DecidableEq, Repr

/-- The table's axes (PLAN_LINC §2.1). -/
inductive Axis where
  | M
  | A
  | B
  | T
  | K
  | D
  | X
  deriving DecidableEq, Repr

/-- The observation kinds. A table entry is admitted per kind. -/
inductive Kind where
  | read
  | call
  | object
  | presence
  | base
  | define
  | construct
  deriving DecidableEq, Repr

/-- A name: axis, owner, name and refused-domain sub-key, all interned by the generator (0 = none). -/
structure Name where
  axis : Axis
  owner : Nat
  name : Nat
  dom : Nat
  deriving DecidableEq, Repr

/-- A refusal key. The shipped key string is `LINC:<axis>:<owner>.<name>[#<domain>]`. -/
structure Key where
  axis : Axis
  owner : Nat
  name : Nat
  dom : Nat
  deriving DecidableEq, Repr

/-- THE key of a name. -/
def keyOf (n : Name) : Key := ⟨n.axis, n.owner, n.name, n.dom⟩

/-- Two names never share a key. -/
theorem keyOf_injective (a b : Name) (h : keyOf a = keyOf b) : a = b := by
  cases a; cases b; simp [keyOf] at h; simp [h]

/-- The router's decision. `absent` = not a CPython name: CPython's own error or answer applies. -/
inductive Decision where
  | lowered
  | refused (k : Key)
  | routed (k : Key)
  | absent
  deriving DecidableEq, Repr

/-! ## The table and CPython's names -/

/-- One table entry: the kinds it admits on each lane, and whether CPython's object is callable. -/
structure Entry where
  name : Nat
  dom : Nat
  callable : Bool
  js : List Kind
  wasm : List Kind
  py : List Kind
  deriving Repr

def Entry.kindsOn (e : Entry) : Lane → List Kind
  | .js => e.js
  | .wasm => e.wasm
  | .py => e.py

/-- The entries of one (axis, owner). An owner may be split over several blocks. -/
structure TBlock where
  axis : Axis
  owner : Nat
  entries : List Entry
  deriving Repr

abbrev Table := List TBlock

/-- CPython's names of one (axis, owner): (name, domain) pairs. -/
structure CBlock where
  axis : Axis
  owner : Nat
  names : List (Nat × Nat)
  deriving Repr

abbrev CpyNames := List CBlock

/-- The table entry of a name: the first one, over every block of its owner. -/
def entryOf (T : Table) (n : Name) : Option Entry :=
  T.findSome? (fun b =>
    if decide (b.axis = n.axis) && b.owner == n.owner then
      b.entries.find? (fun e => e.name == n.name && e.dom == n.dom)
    else none)

/-- THE inclusion test, per (name, lane, observation kind). -/
def admits (T : Table) (ℓ : Lane) (n : Name) (k : Kind) : Bool :=
  match entryOf T n with
  | some e => (e.kindsOn ℓ).contains k
  | none => false

/-- Is `n` one of CPython's names? -/
def isCpy (C : CpyNames) (n : Name) : Bool :=
  C.any (fun b => decide (b.axis = n.axis) && b.owner == n.owner &&
    b.names.any (fun p => p.1 == n.name && p.2 == n.dom))

/-- THE router (a definition, read from the table and CPython's names). -/
def route (T : Table) (C : CpyNames) (ℓ : Lane) (n : Name) (k : Kind) : Decision :=
  if admits T ℓ n k then .lowered
  else if isCpy C n then
    match ℓ with
    | .py => .routed (keyOf n)
    | _ => .refused (keyOf n)
  else .absent

/-! ## L1, L2: properties of the definition (they bind nothing that ships; L4 does) -/

/-- **L1** soundness: whatever is lowered is on the table, for that lane and that observation kind. -/
theorem L1 (T : Table) (C : CpyNames) (ℓ : Lane) (n : Name) (k : Kind)
    (h : route T C ℓ n k = .lowered) : admits T ℓ n k = true := by
  unfold route at h
  split at h
  · assumption
  · split at h
    · split at h <;> cases h
    · cases h

/-- **L2** no silent lowering: a CPython name off the table is refused or routed, with ITS key. -/
theorem L2 (T : Table) (C : CpyNames) (ℓ : Lane) (n : Name) (k : Kind)
    (ha : admits T ℓ n k = false) (hc : isCpy C n = true) :
    route T C ℓ n k = .refused (keyOf n) ∨ route T C ℓ n k = .routed (keyOf n) := by
  unfold route
  simp only [ha, hc, if_true]
  cases ℓ <;> simp

/-- L2, sharpened per lane: refused on `js` and `wasm`, routed to CPython on `py`. -/
theorem L2_lane (T : Table) (C : CpyNames) (ℓ : Lane) (n : Name) (k : Kind)
    (ha : admits T ℓ n k = false) (hc : isCpy C n = true) :
    route T C ℓ n k = (if ℓ = .py then .routed (keyOf n) else .refused (keyOf n)) := by
  unfold route
  simp only [ha, hc, if_true]
  cases ℓ <;> simp

/-- A name that is neither admitted nor CPython's is `absent`, and only such a name is. -/
theorem route_absent_iff (T : Table) (C : CpyNames) (ℓ : Lane) (n : Name) (k : Kind) :
    route T C ℓ n k = .absent ↔ admits T ℓ n k = false ∧ isCpy C n = false := by
  unfold route
  cases ha : admits T ℓ n k <;> cases hc : isCpy C n <;> cases ℓ <;> simp

/-- The key of a refusal or a route is always the key of the name itself. -/
theorem route_key (T : Table) (C : CpyNames) (ℓ : Lane) (n : Name) (k : Kind) (key : Key)
    (h : route T C ℓ n k = .refused key ∨ route T C ℓ n k = .routed key) : key = keyOf n := by
  unfold route at h
  cases ha : admits T ℓ n k <;> cases hc : isCpy C n <;> cases ℓ <;> simp [ha, hc] at h <;> exact h.symm

/-! ## Observations: what the shipped binary and CPython were recorded doing -/

/-- Where a run that completed was executed. -/
inductive Via where
  | compiled
  | cpython
  deriving DecidableEq, Repr

/-- The head (shipped) observation of the cells of one part. `ran via d`: the program ran (`via` says where) and
    `d` is the digest of what the observer recorded, a raised Python exception included. `other`: anything else
    (a host error, a compile error that is not a refusal, a crash). -/
inductive Head where
  | compileRefused (k : Key)
  | runRefused (k : Key)
  | notCompiled
  | ran (via : Via) (obs : Nat)
  | other
  deriving DecidableEq, Repr

/-- What an observer can see of a decision. -/
inductive Shown where
  | ran
  | refused (k : Key)
  | notCompiled
  | cpython
  | other
  deriving DecidableEq, Repr

/-- THE shipped decision, as a FUNCTION of the recorded head observation (never a recorded field). -/
def shipped : Head → Shown
  | .compileRefused k => .refused k
  | .runRefused k => .refused k
  | .notCompiled => .notCompiled
  | .ran .compiled _ => .ran
  | .ran .cpython _ => .cpython
  | .other => .other

/-- What a lane shows of the router's decision. `js`: a lowered and an absent name both RUN (what they compute is
    L7's subject); a refusal shows its key. `wasm`: the strict lane shows only compiled / not compiled (its own
    whitelist names no key). `py`: whatever is not lowered runs in CPython. No decision shows `other`. -/
def shows : Lane → Decision → Shown
  | .js, .lowered => .ran
  | .js, .absent => .ran
  | .js, .refused k => .refused k
  | .js, .routed _ => .cpython
  | .wasm, .lowered => .ran
  | .wasm, _ => .notCompiled
  | .py, .lowered => .ran
  | .py, .refused k => .refused k
  | .py, _ => .cpython

/-- One part of a cell: `cells` sweep cells with the same head shape, the fingerprint `ids` of their ids, the head
    observation, and the digest `cpy` of CPython's observations of the same cells. -/
structure Part where
  cells : Nat
  ids : Nat
  head : Head
  cpy : Nat
  deriving Repr

/-- The cells of one (lane, name, observation kind), as parts. -/
structure Cell where
  lane : Lane
  name : Nat
  dom : Nat
  kind : Kind
  parts : List Part
  deriving Repr

/-- The observed cells of one (axis, owner). -/
structure Block where
  axis : Axis
  owner : Nat
  cells : List Cell
  deriving Repr

def Block.nameOf (b : Block) (c : Cell) : Name := ⟨b.axis, b.owner, c.name, c.dom⟩

/-- The head RAN and observed exactly CPython's outcome: COMPUTED from the two recorded digests. -/
def faithful (p : Part) : Bool :=
  match p.head with
  | .ran _ d => d == p.cpy
  | _ => false

/-- The head is THE refusal of the name with key `k` on lane `ℓ`. The `py` lane has none. -/
def isRefusal (ℓ : Lane) (k : Key) (h : Head) : Bool :=
  match ℓ, h with
  | .js, .compileRefused k' => decide (k' = k)
  | .js, .runRefused k' => decide (k' = k)
  | .wasm, .notCompiled => true
  | _, _ => false

/-! ## L3, L4, L7 over an observation list -/

/-- **L4** the shipping binding, for any router `R`: what every observed part shows IS what the lane shows of
    `R`'s decision. -/
def BindsR (R : Lane → Name → Kind → Decision) (O : List Block) : Prop :=
  ∀ b ∈ O, ∀ c ∈ b.cells, ∀ p ∈ c.parts, shipped p.head = shows c.lane (R c.lane (b.nameOf c) c.kind)

/-- **L4** at THE router. -/
def Binds (T : Table) (C : CpyNames) (O : List Block) : Prop := BindsR (route T C) O

/-- **L3** faithful on the table: every observed part of an admitted (name, lane, kind) observes CPython's
    outcome. -/
def Faithful (T : Table) (O : List Block) : Prop :=
  ∀ b ∈ O, ∀ c ∈ b.cells, ∀ p ∈ c.parts, admits T c.lane (b.nameOf c) c.kind = true → faithful p = true

/-- **L7** exact or refused: every observed part is CPython's observation or the refusal with the name's key. -/
def ExactOrRefused (O : List Block) : Prop :=
  ∀ b ∈ O, ∀ c ∈ b.cells, ∀ p ∈ c.parts,
    faithful p = true ∨ isRefusal c.lane (keyOf (b.nameOf c)) p.head = true

instance (R : Lane → Name → Kind → Decision) (O : List Block) : Decidable (BindsR R O) := by
  unfold BindsR; exact inferInstance
instance (T : Table) (C : CpyNames) (O : List Block) : Decidable (Binds T C O) := by
  unfold Binds; exact inferInstance
instance (T : Table) (O : List Block) : Decidable (Faithful T O) := by
  unfold Faithful; exact inferInstance
instance (O : List Block) : Decidable (ExactOrRefused O) := by
  unfold ExactOrRefused; exact inferInstance

/-- A lowered decision shows `ran` on every lane. -/
theorem shows_lowered (ℓ : Lane) : shows ℓ .lowered = .ran := by cases ℓ <;> rfl

/-- **L3 from L4 and L7.** An admitted (name, lane, kind) is routed `lowered`; L4 makes its head a compiled run;
    a compiled run is no refusal, so L7 leaves only "CPython's outcome". Both hypotheses are load-bearing
    (`F_obs_nan_flip`: L4 without L7; `F_overrefuse_passes_L7`: L7 without L4). -/
theorem faithful_of_binds_exact (T : Table) (C : CpyNames) (O : List Block)
    (h4 : Binds T C O) (h7 : ExactOrRefused O) : Faithful T O := by
  intro b hb c hc p hp ha
  have e4 := h4 b hb c hc p hp
  have hr : route T C c.lane (b.nameOf c) c.kind = .lowered := by simp [route, ha]
  rw [hr, shows_lowered] at e4
  rcases h7 b hb c hc p hp with h | h
  · exact h
  · cases hh : p.head with
    | ran v d =>
      rw [hh] at h
      cases hl : c.lane <;> simp [isRefusal, hl] at h
    | compileRefused k' => rw [hh] at e4; simp [shipped] at e4
    | runRefused k' => rw [hh] at e4; simp [shipped] at e4
    | notCompiled => rw [hh] at e4; simp [shipped] at e4
    | other => rw [hh] at e4; simp [shipped] at e4

/-- An `absent` name on the `js` lane, under L4 and L7, RAN compiled and observed exactly CPython's own error or
    answer: it is neither refused nor answered by the host. -/
theorem absent_exact (T : Table) (C : CpyNames) (O : List Block) (h4 : Binds T C O) (h7 : ExactOrRefused O) :
    ∀ b ∈ O, ∀ c ∈ b.cells, ∀ p ∈ c.parts, c.lane = .js →
      route T C .js (b.nameOf c) c.kind = .absent → faithful p = true := by
  intro b hb c hc p hp hl hr
  have e4 := h4 b hb c hc p hp
  rw [hl, hr] at e4
  rcases h7 b hb c hc p hp with h | h
  · exact h
  · rw [hl] at h
    cases hh : p.head with
    | ran v d => rw [hh] at h; simp [isRefusal] at h
    | compileRefused k' => rw [hh] at e4; simp [shipped, shows] at e4
    | runRefused k' => rw [hh] at e4; simp [shipped, shows] at e4
    | notCompiled => rw [hh] at e4; simp [shipped, shows] at e4
    | other => rw [hh] at e4; simp [shipped, shows] at e4

/-- A refused name on the `js` lane, under L4, shows a refusal carrying exactly the name's key. -/
theorem refused_shows_key (T : Table) (C : CpyNames) (O : List Block) (h4 : Binds T C O) :
    ∀ b ∈ O, ∀ c ∈ b.cells, ∀ p ∈ c.parts, c.lane = .js → ∀ key,
      route T C .js (b.nameOf c) c.kind = .refused key →
        key = keyOf (b.nameOf c) ∧ (p.head = .compileRefused key ∨ p.head = .runRefused key) := by
  intro b hb c hc p hp hl key hr
  have e4 := h4 b hb c hc p hp
  rw [hl, hr] at e4
  refine ⟨route_key T C .js _ _ key (Or.inl hr), ?_⟩
  cases hh : p.head with
  | compileRefused k' => rw [hh] at e4; simp [shipped, shows] at e4; exact Or.inl (by rw [e4])
  | runRefused k' => rw [hh] at e4; simp [shipped, shows] at e4; exact Or.inr (by rw [e4])
  | ran v d => rw [hh] at e4; cases v <;> simp [shipped, shows] at e4
  | notCompiled => rw [hh] at e4; simp [shipped, shows] at e4
  | other => rw [hh] at e4; simp [shipped, shows] at e4

/-! ### The executable form the generated modules decide, block by block -/

/-- One part satisfies L4 and L7. -/
def partOK (T : Table) (C : CpyNames) (ℓ : Lane) (n : Name) (k : Kind) (p : Part) : Bool :=
  decide (shipped p.head = shows ℓ (route T C ℓ n k)) && (faithful p || isRefusal ℓ (keyOf n) p.head)

def blockOK (T : Table) (C : CpyNames) (b : Block) : Bool :=
  b.cells.all (fun c => c.parts.all (partOK T C c.lane (b.nameOf c) c.kind))

theorem binds_of_blocks (T : Table) (C : CpyNames) (O : List Block)
    (h : ∀ b ∈ O, blockOK T C b = true) : Binds T C O := by
  intro b hb c hc p hp
  have := h b hb
  simp only [blockOK, List.all_eq_true] at this
  have := this c hc p hp
  simp only [partOK, Bool.and_eq_true, decide_eq_true_eq] at this
  exact this.1

theorem exact_of_blocks (T : Table) (C : CpyNames) (O : List Block)
    (h : ∀ b ∈ O, blockOK T C b = true) : ExactOrRefused O := by
  intro b hb c hc p hp
  have := h b hb
  simp only [blockOK, List.all_eq_true] at this
  have := this c hc p hp
  simp only [partOK, Bool.and_eq_true, Bool.or_eq_true] at this
  exact this.2

/-! ## L5: completeness against an INDEPENDENT manifest -/

/-- A manifest row: the cells the sweep generator owes for one (lane, name, kind), counted and fingerprinted. -/
structure MRow where
  lane : Lane
  name : Nat
  dom : Nat
  kind : Kind
  cells : Nat
  ids : Nat
  deriving DecidableEq, Repr

structure MBlock where
  axis : Axis
  owner : Nat
  rows : List MRow
  deriving DecidableEq, Repr

/-- What an observed cell amounts to as a manifest row: its parts' cell counts and id fingerprints, added up. -/
def Cell.summary (c : Cell) : MRow :=
  ⟨c.lane, c.name, c.dom, c.kind, c.parts.foldl (fun s p => s + p.cells) 0, c.parts.foldl (fun s p => s + p.ids) 0⟩

def Block.summary (b : Block) : MBlock := ⟨b.axis, b.owner, b.cells.map Cell.summary⟩

/-- The manifest has a row for (lane, name, kind) with at least one cell. -/
def hasRow (M : List MBlock) (ℓ : Lane) (n : Name) (k : Kind) : Bool :=
  M.any (fun mb => decide (mb.axis = n.axis) && mb.owner == n.owner &&
    mb.rows.any (fun r => decide (r.lane = ℓ) && r.name == n.name && r.dom == n.dom && decide (r.kind = k) &&
      Nat.ble 1 r.cells))

/-- The manifest has a row of some kind for (lane, name) with at least one cell. -/
def hasAnyRow (M : List MBlock) (ℓ : Lane) (n : Name) : Bool :=
  M.any (fun mb => decide (mb.axis = n.axis) && mb.owner == n.owner &&
    mb.rows.any (fun r => decide (r.lane = ℓ) && r.name == n.name && r.dom == n.dom && Nat.ble 1 r.cells))

/-- What the manifest owes one table entry on the swept lanes `L`: a cell for every kind the entry admits on the
    lane; and, when CPython's object is callable and the lane lists the entry at all, a CALL cell, admitted or
    not (an entry with no CALL cell makes L5 false). -/
def entryOwed (L : List Lane) (M : List MBlock) (a : Axis) (o : Nat) (e : Entry) : Bool :=
  L.all (fun ℓ =>
    (e.kindsOn ℓ).all (fun k => hasRow M ℓ ⟨a, o, e.name, e.dom⟩ k) &&
    (!e.callable || (e.kindsOn ℓ).isEmpty || hasRow M ℓ ⟨a, o, e.name, e.dom⟩ .call))

def entriesOwed (L : List Lane) (M : List MBlock) (a : Axis) (o : Nat) (es : List Entry) : Bool :=
  es.all (entryOwed L M a o)

def tblockOwed (L : List Lane) (M : List MBlock) (tb : TBlock) : Bool :=
  entriesOwed L M tb.axis tb.owner tb.entries

/-- What the manifest owes CPython's names: EVERY CPython name has a `js` cell, on the table or not (a name off
    the table, or an entry that admits nothing on `js`, must be SEEN refusing). -/
def namesOwed (M : List MBlock) (a : Axis) (o : Nat) (ns : List (Nat × Nat)) : Bool :=
  ns.all (fun p => hasAnyRow M .js ⟨a, o, p.1, p.2⟩)

def cblockOwed (M : List MBlock) (cb : CBlock) : Bool :=
  namesOwed M cb.axis cb.owner cb.names

/-- **L5** `ObsComplete`. `M` is computed from the sweep GENERATOR alone, never from `O`.
    (1) `M` is not empty and the `js` lane is swept;
    (2) the observed cells ARE the manifest, row for row: nothing dropped, added or duplicated, and every row has
        the manifest's cell count and cell-id fingerprint;
    (3) the manifest owes cells to every table entry (`tblockOwed`) and to every CPython name (`cblockOwed`). -/
def ObsComplete (T : Table) (C : CpyNames) (L : List Lane) (M : List MBlock) (O : List Block) : Prop :=
  M ≠ [] ∧ L.contains .js = true ∧ O.map Block.summary = M ∧
    (∀ tb ∈ T, tblockOwed L M tb = true) ∧ (∀ cb ∈ C, cblockOwed M cb = true)

instance (T : Table) (C : CpyNames) (L : List Lane) (M : List MBlock) (O : List Block) :
    Decidable (ObsComplete T C L M O) := by
  unfold ObsComplete; exact inferInstance

/-! ## Sampling: the binding is not decided over one kind of cell only -/

inductive DKind where
  | lowered
  | refused
  | routed
  | absent
  deriving DecidableEq, Repr

def Decision.kind : Decision → DKind
  | .lowered => .lowered
  | .refused _ => .refused
  | .routed _ => .routed
  | .absent => .absent

/-- The decision kinds a lane can show. -/
def laneKinds : Lane → List DKind
  | .js => [.lowered, .refused, .absent]
  | .wasm => [.lowered, .refused, .absent]
  | .py => [.lowered, .routed, .absent]

/-- The block has an observed cell (with at least one part) on lane `ℓ` whose route has kind `dk`. -/
def blockShows (T : Table) (C : CpyNames) (ℓ : Lane) (dk : DKind) (b : Block) : Bool :=
  b.cells.any (fun c => decide (c.lane = ℓ) && !c.parts.isEmpty &&
    decide ((route T C ℓ (b.nameOf c) c.kind).kind = dk))

/-- On every swept lane, every decision kind the lane can show is observed. -/
def SamplesEvery (T : Table) (C : CpyNames) (L : List Lane) (O : List Block) : Prop :=
  ∀ ℓ ∈ L, ∀ dk ∈ laneKinds ℓ, ∃ b ∈ O, blockShows T C ℓ dk b = true

instance (T : Table) (C : CpyNames) (L : List Lane) (O : List Block) : Decidable (SamplesEvery T C L O) := by
  unfold SamplesEvery; exact inferInstance

/-! ## The table holds only CPython's names (G4, decided again here) -/

def entriesSub (C : CpyNames) (a : Axis) (o : Nat) (es : List Entry) : Bool :=
  es.all (fun e => decide (a = .X) || isCpy C ⟨a, o, e.name, e.dom⟩)

def tblockSub (C : CpyNames) (tb : TBlock) : Bool := entriesSub C tb.axis tb.owner tb.entries

/-- Every table entry outside axis X (constructs) is a CPython name: no host name is admitted. -/
def TableSubCpy (T : Table) (C : CpyNames) : Prop := ∀ tb ∈ T, tblockSub C tb = true

instance (T : Table) (C : CpyNames) : Decidable (TableSubCpy T C) := by
  unfold TableSubCpy; exact inferInstance

/-! ## The whole claim, as one structure the generated root module proves -/

/-- L4 ∧ L7 ∧ L5 ∧ sampling ∧ the table is CPython's (L3 follows: `LincSound.l3`). -/
structure LincSound (T : Table) (C : CpyNames) (L : List Lane) (M : List MBlock) (O : List Block) : Prop where
  l4 : Binds T C O
  l7 : ExactOrRefused O
  l5 : ObsComplete T C L M O
  samples : SamplesEvery T C L O
  sub : TableSubCpy T C

theorem LincSound.l3 {T : Table} {C : CpyNames} {L : List Lane} {M : List MBlock} {O : List Block}
    (h : LincSound T C L M O) : Faithful T O :=
  faithful_of_binds_exact T C O h.l4 h.l7

/-! ## Glue for the generated proofs (no evaluation: only list structure) -/

theorem all_nil {α : Type} {P : α → Bool} : ∀ x ∈ ([] : List α), P x = true := by
  intro x h; cases h

theorem all_cons {α : Type} {P : α → Bool} {a : α} {l : List α} (h : P a = true) (t : ∀ x ∈ l, P x = true) :
    ∀ x ∈ a :: l, P x = true := by
  intro x hx
  cases hx with
  | head => exact h
  | tail _ hm => exact t x hm

theorem all_append {α : Type} {P : α → Bool} {l₁ l₂ : List α} (h₁ : ∀ x ∈ l₁, P x = true)
    (h₂ : ∀ x ∈ l₂, P x = true) : ∀ x ∈ l₁ ++ l₂, P x = true := by
  intro x hx
  rcases List.mem_append.mp hx with h | h
  · exact h₁ x h
  · exact h₂ x h

theorem mem_nil_sub {α : Type} {O : List α} : ∀ b ∈ ([] : List α), b ∈ O := by
  intro b h; cases h

theorem mem_cons_sub {α : Type} {O : List α} {a : α} {l : List α} (h : a ∈ O) (t : ∀ b ∈ l, b ∈ O) :
    ∀ b ∈ a :: l, b ∈ O := by
  intro b hb
  cases hb with
  | head => exact h
  | tail _ hm => exact t b hm

/-! ## The co-located world: a checker that needs no lookup, PROVED to imply the statements above -/

/-- One name of the join of the table and CPython's names, with ITS manifest rows and ITS observed cells. -/
structure Row where
  name : Nat
  dom : Nat
  cpy : Bool
  entry : Option Entry
  rows : List MRow
  cells : List Cell
  deriving Repr

/-- Some names of one (axis, owner). `lo` / `hi` bound the codes of its names (`Name.code`). -/
structure Chunk where
  axis : Axis
  owner : Nat
  lo : Nat
  hi : Nat
  rows : List Row
  deriving Repr

def Chunk.nameOf (ch : Chunk) (r : Row) : Name := ⟨ch.axis, ch.owner, r.name, r.dom⟩
def Chunk.tblock (ch : Chunk) : TBlock := ⟨ch.axis, ch.owner, ch.rows.filterMap Row.entry⟩
def Chunk.cblock (ch : Chunk) : CBlock :=
  ⟨ch.axis, ch.owner, (ch.rows.filter Row.cpy).map (fun r => (r.name, r.dom))⟩
def Chunk.block (ch : Chunk) : Block := ⟨ch.axis, ch.owner, ch.rows.flatMap Row.cells⟩
def Chunk.mblock (ch : Chunk) : MBlock := ⟨ch.axis, ch.owner, ch.rows.flatMap Row.rows⟩

/-- THE table, CPython's names, the observations and the manifest of a world: projections, nothing else. -/
def tableOf (W : List Chunk) : Table := W.map Chunk.tblock
def cnamesOf (W : List Chunk) : CpyNames := W.map Chunk.cblock
def observedOf (W : List Chunk) : List Block := W.map Chunk.block
def manifestOf (W : List Chunk) : List MBlock := W.map Chunk.mblock

def Axis.code : Axis → Nat
  | .M => 0
  | .A => 1
  | .B => 2
  | .T => 3
  | .K => 4
  | .D => 5
  | .X => 6

/-- A number computed from a name. Only "equal names have equal codes" is used: a world whose codes are strictly
    increasing has no name twice. -/
def Name.code (n : Name) : Nat :=
  ((n.axis.code * 1048576 + n.owner) * 1048576 + n.name) * 1048576 + n.dom

/-- `some last` when the list is strictly increasing and above `lo` (`last` = `lo` for the empty list). -/
def sortedFrom : Nat → List Nat → Option Nat
  | lo, [] => some lo
  | lo, x :: xs => if Nat.blt lo x then sortedFrom x xs else none

def Chunk.codes (ch : Chunk) : List Nat := ch.rows.map (fun r => (ch.nameOf r).code)

/-- `some end` when the chunks are in increasing code order from `b`: each starts at or above the end of the one
    before it. -/
def linkedTo : Nat → List Chunk → Option Nat
  | b, [] => some b
  | b, c :: W => if Nat.ble b c.lo then linkedTo c.hi W else none

theorem linkedTo_append : ∀ (W₁ W₂ : List Chunk) (b m e : Nat), linkedTo b W₁ = some m → linkedTo m W₂ = some e →
    linkedTo b (W₁ ++ W₂) = some e := by
  intro W₁
  induction W₁ with
  | nil =>
    intro W₂ b m e h1 h2
    simp only [linkedTo, Option.some.injEq] at h1
    subst h1
    exact h2
  | cons c W ih =>
    intro W₂ b m e h1 h2
    simp only [linkedTo, List.cons_append] at h1 ⊢
    cases hb : Nat.ble b c.lo with
    | false => simp [hb] at h1
    | true =>
      simp only [hb, if_true] at h1 ⊢
      exact ih W₂ c.hi m e h1 h2

/-- `route`, from the two facts it reads. -/
def routeOf (adm cpy : Bool) (ℓ : Lane) (n : Name) : Decision :=
  if adm then .lowered
  else if cpy then
    match ℓ with
    | .py => .routed (keyOf n)
    | _ => .refused (keyOf n)
  else .absent

theorem route_eq_routeOf (T : Table) (C : CpyNames) (ℓ : Lane) (n : Name) (k : Kind) :
    route T C ℓ n k = routeOf (admits T ℓ n k) (isCpy C n) ℓ n := rfl

/-- `partOK` at a given decision. -/
def partOKd (d : Decision) (ℓ : Lane) (n : Name) (p : Part) : Bool :=
  decide (shipped p.head = shows ℓ d) && (faithful p || isRefusal ℓ (keyOf n) p.head)

theorem partOK_eq (T : Table) (C : CpyNames) (ℓ : Lane) (n : Name) (k : Kind) (p : Part) :
    partOK T C ℓ n k p = partOKd (route T C ℓ n k) ℓ n p := rfl

/-- The row's own admission test: what `admits` is when the row is the name's row. -/
def Row.admits (r : Row) (ℓ : Lane) (k : Kind) : Bool :=
  match r.entry with
  | some e => (e.kindsOn ℓ).contains k
  | none => false

def rowHas (ms : List MRow) (ℓ : Lane) (k : Kind) : Bool :=
  ms.any (fun m => decide (m.lane = ℓ) && decide (m.kind = k) && Nat.ble 1 m.cells)

def rowHasAny (ms : List MRow) (ℓ : Lane) : Bool :=
  ms.any (fun m => decide (m.lane = ℓ) && Nat.ble 1 m.cells)

/-- What one entry owes, read in the row's own manifest rows (`entryOwed`, without the search). -/
def entryOwedRow (L : List Lane) (ms : List MRow) (e : Entry) : Bool :=
  L.all (fun ℓ =>
    (e.kindsOn ℓ).all (fun k => rowHas ms ℓ k) &&
    (!e.callable || (e.kindsOn ℓ).isEmpty || rowHas ms ℓ .call))

/-- Everything the statements ask of one row. -/
def rowOK (L : List Lane) (a : Axis) (o : Nat) (r : Row) : Bool :=
  (match r.entry with
   | some e => Nat.beq e.name r.name && Nat.beq e.dom r.dom && (decide (a = .X) || r.cpy) && entryOwedRow L r.rows e
   | none => true) &&
  (!r.cpy || rowHasAny r.rows .js) &&
  r.rows.all (fun m => Nat.beq m.name r.name && Nat.beq m.dom r.dom) &&
  r.cells.all (fun c => Nat.beq c.name r.name && Nat.beq c.dom r.dom &&
    c.parts.all (partOKd (routeOf (r.admits c.lane c.kind) r.cpy c.lane ⟨a, o, r.name, r.dom⟩) c.lane
      ⟨a, o, r.name, r.dom⟩)) &&
  decide (r.cells.map Cell.summary = r.rows)

def chunkOK (L : List Lane) (ch : Chunk) : Bool :=
  (match sortedFrom ch.lo ch.codes with
   | some h => Nat.beq h ch.hi
   | none => false) &&
  ch.rows.all (rowOK L ch.axis ch.owner)

/-- What the generated modules decide: one `chunkOK` per chunk, and the chunk order. -/
def WorldOK (L : List Lane) (W : List Chunk) : Prop :=
  (∃ e, linkedTo 0 W = some e) ∧ ∀ ch ∈ W, chunkOK L ch = true

theorem nat_beq_true (a b : Nat) : (Nat.beq a b = true) = (a = b) :=
  propext ⟨Nat.eq_of_beq_eq_true, fun h => h ▸ Nat.beq_refl a⟩

/-! ### No name twice -/

theorem sortedFrom_spec : ∀ (l : List Nat) (lo hi : Nat), sortedFrom lo l = some hi →
    lo ≤ hi ∧ (∀ x ∈ l, lo < x ∧ x ≤ hi) ∧ l.Pairwise (· < ·) := by
  intro l
  induction l with
  | nil =>
    intro lo hi h
    simp [sortedFrom] at h
    subst h
    simp
  | cons x xs ih =>
    intro lo hi h
    simp only [sortedFrom] at h
    cases hb : Nat.blt lo x with
    | false => simp [hb] at h
    | true =>
      simp only [hb, if_true] at h
      have hlt : lo < x := by simpa [Nat.blt_eq] using hb
      obtain ⟨h1, h2, h3⟩ := ih x hi h
      refine ⟨by omega, ?_, ?_⟩
      · intro y hy
        cases hy with
        | head => exact ⟨hlt, h1⟩
        | tail _ hm => have := h2 y hm; exact ⟨by omega, this.2⟩
      · exact List.pairwise_cons.mpr ⟨fun y hy => (h2 y hy).1, h3⟩

theorem chunk_sorted {L : List Lane} {ch : Chunk} (h : chunkOK L ch = true) :
    sortedFrom ch.lo ch.codes = some ch.hi := by
  simp only [chunkOK, Bool.and_eq_true] at h
  have h1 := h.1
  cases hs : sortedFrom ch.lo ch.codes with
  | none => simp [hs] at h1
  | some v =>
    simp only [hs, nat_beq_true] at h1
    rw [h1]

theorem linked_spec : ∀ (W : List Chunk) (b e : Nat), linkedTo b W = some e →
    (∀ ch ∈ W, sortedFrom ch.lo ch.codes = some ch.hi) →
    (∀ ch ∈ W, ∀ x ∈ ch.codes, b < x) ∧ (W.flatMap Chunk.codes).Pairwise (· < ·) := by
  intro W
  induction W with
  | nil => intro b e _ _; simp
  | cons c W ih =>
    intro b e hl hs
    simp only [linkedTo] at hl
    cases hb' : Nat.ble b c.lo with
    | false => simp [hb'] at hl
    | true =>
      simp only [hb', if_true] at hl
      have hb : b ≤ c.lo := Nat.le_of_ble_eq_true hb'
      obtain ⟨c1, c2, c3⟩ := sortedFrom_spec _ _ _ (hs c (List.mem_cons_self ..))
      obtain ⟨i1, i2⟩ := ih c.hi e hl (fun ch hch => hs ch (List.mem_cons_of_mem _ hch))
      refine ⟨?_, ?_⟩
      · intro ch hch x hx
        cases hch with
        | head => have := c2 x hx; omega
        | tail _ hm => have := i1 ch hm x hx; omega
      · rw [List.flatMap_cons, List.pairwise_append]
        refine ⟨c3, i2, ?_⟩
        intro x hx y hy
        obtain ⟨ch, hch, hy'⟩ := List.mem_flatMap.mp hy
        have := c2 x hx
        have := i1 ch hch y hy'
        omega

/-- In a checked world, two rows with the same name are the same row. -/
theorem world_unique {L : List Lane} {W : List Chunk} (hw : WorldOK L W) :
    ∀ ch ∈ W, ∀ r ∈ ch.rows, ∀ ch' ∈ W, ∀ r' ∈ ch'.rows, ch.nameOf r = ch'.nameOf r' → r = r' := by
  obtain ⟨e, he⟩ := hw.1
  have hp := (linked_spec W 0 e he (fun ch hch => chunk_sorted (hw.2 ch hch))).2
  clear hw he
  induction W with
  | nil => intro ch hch; cases hch
  | cons c W ih =>
    rw [List.flatMap_cons, List.pairwise_append] at hp
    obtain ⟨p1, p2, p3⟩ := hp
    have inner : ∀ r ∈ c.rows, ∀ r' ∈ c.rows, c.nameOf r = c.nameOf r' → r = r' := by
      have : ∀ (rs : List Row), (rs.map (fun r => (c.nameOf r).code)).Pairwise (· < ·) →
          ∀ r ∈ rs, ∀ r' ∈ rs, c.nameOf r = c.nameOf r' → r = r' := by
        intro rs
        induction rs with
        | nil => intro _ r hr; cases hr
        | cons a rs ihr =>
          intro hpw r hr r' hr' he
          rw [List.map_cons, List.pairwise_cons] at hpw
          cases hr with
          | head =>
            cases hr' with
            | head => rfl
            | tail _ hm' =>
              have := hpw.1 _ (List.mem_map.mpr ⟨r', hm', rfl⟩)
              rw [he] at this; omega
          | tail _ hm =>
            cases hr' with
            | head =>
              have := hpw.1 _ (List.mem_map.mpr ⟨r, hm, rfl⟩)
              rw [he] at this; omega
            | tail _ hm' => exact ihr hpw.2 r hm r' hm' he
      exact this c.rows p1
    have cross : ∀ r ∈ c.rows, ∀ ch' ∈ W, ∀ r' ∈ ch'.rows, c.nameOf r ≠ ch'.nameOf r' := by
      intro r hr ch' hch' r' hr' he
      have := p3 _ (List.mem_map.mpr ⟨r, hr, rfl⟩) _
        (List.mem_flatMap.mpr ⟨ch', hch', List.mem_map.mpr ⟨r', hr', rfl⟩⟩)
      rw [he] at this; omega
    intro ch hch r hr ch' hch' r' hr' he
    cases hch with
    | head =>
      cases hch' with
      | head => exact inner r hr r' hr' he
      | tail _ hm' => exact absurd he (cross r hr ch' hm' r' hr')
    | tail _ hm =>
      cases hch' with
      | head => exact absurd he.symm (cross r' hr' ch hm r hr)
      | tail _ hm' => exact ih p2 ch hm r hr ch' hm' r' hr' he

/-! ### The lookups of `route` return the row's own facts -/

theorem rowOK_entry {L : List Lane} {a : Axis} {o : Nat} {r : Row} (h : rowOK L a o r = true) {e : Entry}
    (he : r.entry = some e) :
    e.name = r.name ∧ e.dom = r.dom ∧ (a = .X ∨ r.cpy = true) ∧ entryOwedRow L r.rows e = true := by
  simp only [rowOK, he, Bool.and_eq_true, Bool.or_eq_true, nat_beq_true, decide_eq_true_eq] at h
  exact ⟨h.1.1.1.1.1.1.1, h.1.1.1.1.1.1.2, h.1.1.1.1.1.2, h.1.1.1.1.2⟩

theorem chunk_row {L : List Lane} {ch : Chunk} (h : chunkOK L ch = true) {r : Row} (hr : r ∈ ch.rows) :
    rowOK L ch.axis ch.owner r = true := by
  simp only [chunkOK, Bool.and_eq_true, List.all_eq_true] at h
  exact h.2 r hr

/-- CPython's names of a world are its rows marked `cpy`. -/
theorem isCpy_world (W : List Chunk) (n : Name) :
    isCpy (cnamesOf W) n = true ↔ ∃ ch ∈ W, ∃ r ∈ ch.rows, ch.nameOf r = n ∧ r.cpy = true := by
  obtain ⟨na, no, nn, nd⟩ := n
  constructor
  · intro h
    simp only [isCpy, cnamesOf, List.any_eq_true, List.mem_map] at h
    obtain ⟨b, ⟨ch, hch, rfl⟩, hb⟩ := h
    dsimp only [Chunk.cblock] at hb
    simp only [Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq, List.any_eq_true, List.mem_map,
      List.mem_filter] at hb
    obtain ⟨⟨ha, ho⟩, p, ⟨r, ⟨hr, hc⟩, rfl⟩, hn, hd⟩ := hb
    exact ⟨ch, hch, r, hr, by simp only [Chunk.nameOf, Name.mk.injEq]; exact ⟨ha, ho, hn, hd⟩, hc⟩
  · rintro ⟨ch, hch, r, hr, hn, hc⟩
    simp only [Chunk.nameOf, Name.mk.injEq] at hn
    simp only [isCpy, cnamesOf, List.any_eq_true, List.mem_map]
    refine ⟨ch.cblock, ⟨ch, hch, rfl⟩, ?_⟩
    dsimp only [Chunk.cblock]
    simp only [Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq, List.any_eq_true, List.mem_map,
      List.mem_filter]
    exact ⟨⟨hn.1, hn.2.1⟩, (r.name, r.dom), ⟨r, ⟨hr, hc⟩, rfl⟩, hn.2.2.1, hn.2.2.2⟩

/-- An entry the table lookup returns is the entry of a row with that name. -/
theorem entryOf_world_some {L : List Lane} {W : List Chunk} (hw : WorldOK L W) {n : Name} {e : Entry}
    (h : entryOf (tableOf W) n = some e) : ∃ ch ∈ W, ∃ r ∈ ch.rows, ch.nameOf r = n ∧ r.entry = some e := by
  obtain ⟨na, no, nn, nd⟩ := n
  simp only [entryOf, tableOf] at h
  obtain ⟨b, hb, hf⟩ := List.exists_of_findSome?_eq_some h
  obtain ⟨ch, hch, rfl⟩ := List.mem_map.mp hb
  by_cases hm : (decide (ch.tblock.axis = na) && ch.tblock.owner == no) = true
  · simp only [hm, if_true] at hf
    have hp := List.find?_some hf
    have hmem := List.mem_of_find?_eq_some hf
    simp only [Chunk.tblock, List.mem_filterMap] at hmem
    obtain ⟨r, hr, hre⟩ := hmem
    obtain ⟨e1, e2, _, _⟩ := rowOK_entry (chunk_row (hw.2 ch hch) hr) hre
    simp only [Chunk.tblock, Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq] at hm hp
    refine ⟨ch, hch, r, hr, ?_, hre⟩
    simp [Chunk.nameOf, hm.1, hm.2, ← e1, ← e2, hp.1, hp.2]
  · simp [hm] at hf

/-- A row's entry is found by the table lookup under the row's name. -/
theorem entryOf_world_isSome {L : List Lane} {W : List Chunk} (hw : WorldOK L W) {ch : Chunk} (hch : ch ∈ W)
    {r : Row} (hr : r ∈ ch.rows) {e : Entry} (he : r.entry = some e) :
    entryOf (tableOf W) (ch.nameOf r) ≠ none := by
  intro hn
  simp only [entryOf, tableOf, List.findSome?_eq_none_iff, List.mem_map] at hn
  have := hn ch.tblock ⟨ch, hch, rfl⟩
  obtain ⟨e1, e2, _, _⟩ := rowOK_entry (chunk_row (hw.2 ch hch) hr) he
  simp only [Chunk.tblock, Chunk.nameOf, decide_true, beq_self_eq_true, Bool.and_self, if_true,
    List.find?_eq_none, List.mem_filterMap] at this
  exact this e ⟨r, hr, he⟩ (by simp [e1, e2])

/-- THE link: in a checked world, `admits` at a row's name is the row's own test. -/
theorem admits_world {L : List Lane} {W : List Chunk} (hw : WorldOK L W) {ch : Chunk} (hch : ch ∈ W)
    {r : Row} (hr : r ∈ ch.rows) (ℓ : Lane) (k : Kind) :
    admits (tableOf W) ℓ (ch.nameOf r) k = r.admits ℓ k := by
  unfold admits Row.admits
  cases hl : entryOf (tableOf W) (ch.nameOf r) with
  | none =>
    cases he : r.entry with
    | none => rfl
    | some e => exact absurd hl (entryOf_world_isSome hw hch hr he)
  | some e =>
    obtain ⟨ch', hch', r', hr', hn, he'⟩ := entryOf_world_some hw hl
    have := world_unique hw ch' hch' r' hr' ch hch r hr hn
    subst this
    simp [he']

/-- ... and `isCpy` at a row's name is the row's own mark. -/
theorem isCpy_world_row {L : List Lane} {W : List Chunk} (hw : WorldOK L W) {ch : Chunk} (hch : ch ∈ W)
    {r : Row} (hr : r ∈ ch.rows) : isCpy (cnamesOf W) (ch.nameOf r) = r.cpy := by
  cases hc : r.cpy with
  | true => exact (isCpy_world W _).mpr ⟨ch, hch, r, hr, rfl, hc⟩
  | false =>
    cases hi : isCpy (cnamesOf W) (ch.nameOf r) with
    | false => rfl
    | true =>
      obtain ⟨ch', hch', r', hr', hn, hc'⟩ := (isCpy_world W _).mp hi
      have := world_unique hw ch' hch' r' hr' ch hch r hr hn
      subst this
      rw [hc] at hc'; cases hc'

theorem route_world {L : List Lane} {W : List Chunk} (hw : WorldOK L W) {ch : Chunk} (hch : ch ∈ W)
    {r : Row} (hr : r ∈ ch.rows) (ℓ : Lane) (k : Kind) :
    route (tableOf W) (cnamesOf W) ℓ (ch.nameOf r) k = routeOf (r.admits ℓ k) r.cpy ℓ (ch.nameOf r) := by
  rw [route_eq_routeOf, admits_world hw hch hr, isCpy_world_row hw hch hr]

/-! ### The statements, from the checked world -/

theorem rowOK_cell {L : List Lane} {a : Axis} {o : Nat} {r : Row} (h : rowOK L a o r = true) {c : Cell}
    (hc : c ∈ r.cells) :
    c.name = r.name ∧ c.dom = r.dom ∧ ∀ p ∈ c.parts,
      partOKd (routeOf (r.admits c.lane c.kind) r.cpy c.lane ⟨a, o, r.name, r.dom⟩) c.lane ⟨a, o, r.name, r.dom⟩ p
        = true := by
  simp only [rowOK, Bool.and_eq_true, List.all_eq_true, nat_beq_true] at h
  have := h.1.2 c hc
  exact ⟨this.1.1, this.1.2, this.2⟩

theorem world_blocks {L : List Lane} {W : List Chunk} (hw : WorldOK L W) :
    ∀ b ∈ observedOf W, blockOK (tableOf W) (cnamesOf W) b = true := by
  intro b hb
  obtain ⟨ch, hch, rfl⟩ := List.mem_map.mp hb
  simp only [blockOK, List.all_eq_true, Chunk.block, List.mem_flatMap]
  rintro c ⟨r, hr, hc⟩ p hp
  obtain ⟨h1, h2, h3⟩ := rowOK_cell (chunk_row (hw.2 ch hch) hr) hc
  have hn : Block.nameOf ⟨ch.axis, ch.owner, ch.rows.flatMap Row.cells⟩ c = ch.nameOf r := by
    simp [Block.nameOf, Chunk.nameOf, h1, h2]
  rw [partOK_eq, hn, route_world hw hch hr]
  exact h3 p hp

/-- **L4** from a checked world. -/
theorem world_binds {L : List Lane} {W : List Chunk} (hw : WorldOK L W) :
    Binds (tableOf W) (cnamesOf W) (observedOf W) := binds_of_blocks _ _ _ (world_blocks hw)

/-- **L7** from a checked world. -/
theorem world_exact {L : List Lane} {W : List Chunk} (hw : WorldOK L W) :
    ExactOrRefused (observedOf W) := exact_of_blocks _ _ _ (world_blocks hw)

theorem rowOK_rows {L : List Lane} {a : Axis} {o : Nat} {r : Row} (h : rowOK L a o r = true) :
    (∀ m ∈ r.rows, m.name = r.name ∧ m.dom = r.dom) ∧ r.cells.map Cell.summary = r.rows ∧
      (r.cpy = true → rowHasAny r.rows .js = true) := by
  simp only [rowOK, Bool.and_eq_true, List.all_eq_true, nat_beq_true, decide_eq_true_eq,
    Bool.or_eq_true, Bool.not_eq_true'] at h
  refine ⟨h.1.1.2, h.2, ?_⟩
  intro hc
  rcases h.1.1.1.2 with h' | h'
  · rw [hc] at h'; cases h'
  · exact h'

theorem hasRow_world {L : List Lane} {W : List Chunk} (hw : WorldOK L W) {ch : Chunk} (hch : ch ∈ W)
    {r : Row} (hr : r ∈ ch.rows) {ℓ : Lane} {k : Kind} (h : rowHas r.rows ℓ k = true) :
    hasRow (manifestOf W) ℓ (ch.nameOf r) k = true := by
  simp only [rowHas, List.any_eq_true, Bool.and_eq_true, decide_eq_true_eq] at h
  obtain ⟨m, hm, ⟨h1, h2⟩, h3⟩ := h
  obtain ⟨hn, _, _⟩ := rowOK_rows (chunk_row (hw.2 ch hch) hr)
  simp only [hasRow, manifestOf, List.any_eq_true, List.mem_map, Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq]
  exact ⟨ch.mblock, ⟨ch, hch, rfl⟩, ⟨rfl, rfl⟩, m, List.mem_flatMap.mpr ⟨r, hr, hm⟩,
    ⟨⟨⟨h1, (hn m hm).1⟩, (hn m hm).2⟩, h2⟩, h3⟩

theorem hasAnyRow_world {L : List Lane} {W : List Chunk} (hw : WorldOK L W) {ch : Chunk} (hch : ch ∈ W)
    {r : Row} (hr : r ∈ ch.rows) {ℓ : Lane} (h : rowHasAny r.rows ℓ = true) :
    hasAnyRow (manifestOf W) ℓ (ch.nameOf r) = true := by
  simp only [rowHasAny, List.any_eq_true, Bool.and_eq_true, decide_eq_true_eq] at h
  obtain ⟨m, hm, h1, h3⟩ := h
  obtain ⟨hn, _, _⟩ := rowOK_rows (chunk_row (hw.2 ch hch) hr)
  simp only [hasAnyRow, manifestOf, List.any_eq_true, List.mem_map, Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq]
  exact ⟨ch.mblock, ⟨ch, hch, rfl⟩, ⟨rfl, rfl⟩, m, List.mem_flatMap.mpr ⟨r, hr, hm⟩,
    ⟨⟨h1, (hn m hm).1⟩, (hn m hm).2⟩, h3⟩

theorem map_flatMap_summary : ∀ (rs : List Row), (∀ r ∈ rs, r.cells.map Cell.summary = r.rows) →
    (rs.flatMap Row.cells).map Cell.summary = rs.flatMap Row.rows := by
  intro rs
  induction rs with
  | nil => intro _; rfl
  | cons r rs ih =>
    intro h
    rw [List.flatMap_cons, List.flatMap_cons, List.map_append, h r (List.mem_cons_self ..),
      ih (fun r' hr' => h r' (List.mem_cons_of_mem _ hr'))]

/-- **L5** from a checked, non-empty world whose swept lanes contain `js`. -/
theorem world_complete {L : List Lane} {W : List Chunk} (hw : WorldOK L W) (hne : W ≠ [])
    (hjs : L.contains .js = true) :
    ObsComplete (tableOf W) (cnamesOf W) L (manifestOf W) (observedOf W) := by
  refine ⟨?_, hjs, ?_, ?_, ?_⟩
  · cases W with
    | nil => exact absurd rfl hne
    | cons c W => simp [manifestOf]
  · simp only [observedOf, manifestOf, List.map_map]
    apply List.map_congr_left
    intro ch hch
    simp only [Function.comp, Block.summary, Chunk.block, Chunk.mblock]
    rw [map_flatMap_summary]
    intro r hr
    exact (rowOK_rows (chunk_row (hw.2 ch hch) hr)).2.1
  · intro tb htb
    obtain ⟨ch, hch, rfl⟩ := List.mem_map.mp htb
    simp only [tblockOwed, entriesOwed, Chunk.tblock, List.all_eq_true, List.mem_filterMap]
    rintro e ⟨r, hr, he⟩
    obtain ⟨e1, e2, _, ho⟩ := rowOK_entry (chunk_row (hw.2 ch hch) hr) he
    have hn : (⟨ch.axis, ch.owner, e.name, e.dom⟩ : Name) = ch.nameOf r := by simp [Chunk.nameOf, e1, e2]
    simp only [entryOwed, entryOwedRow, List.all_eq_true, Bool.and_eq_true, Bool.or_eq_true] at ho ⊢
    intro ℓ hℓ
    obtain ⟨o1, o2⟩ := ho ℓ hℓ
    rw [hn]
    refine ⟨fun k hk => hasRow_world hw hch hr (o1 k hk), ?_⟩
    rcases o2 with o2 | o2
    · exact Or.inl o2
    · exact Or.inr (hasRow_world hw hch hr o2)
  · intro cb hcb
    obtain ⟨ch, hch, rfl⟩ := List.mem_map.mp hcb
    simp only [cblockOwed, namesOwed, Chunk.cblock, List.all_eq_true, List.mem_map, List.mem_filter]
    rintro p ⟨r, ⟨hr, hc⟩, rfl⟩
    exact hasAnyRow_world hw hch hr ((rowOK_rows (chunk_row (hw.2 ch hch) hr)).2.2 hc)

/-- The table of a checked world holds only CPython's names (outside axis X). -/
theorem world_sub {L : List Lane} {W : List Chunk} (hw : WorldOK L W) : TableSubCpy (tableOf W) (cnamesOf W) := by
  intro tb htb
  obtain ⟨ch, hch, rfl⟩ := List.mem_map.mp htb
  simp only [tblockSub, entriesSub, Chunk.tblock, List.all_eq_true, List.mem_filterMap, Bool.or_eq_true,
    decide_eq_true_eq]
  rintro e ⟨r, hr, he⟩
  obtain ⟨e1, e2, hx, _⟩ := rowOK_entry (chunk_row (hw.2 ch hch) hr) he
  rcases hx with hx | hx
  · exact Or.inl hx
  · refine Or.inr ((isCpy_world W _).mpr ⟨ch, hch, r, hr, ?_, hx⟩)
    simp [Chunk.nameOf, e1, e2]

/-- The chunk has an observed cell (with at least one part) on lane `ℓ` whose decision has kind `dk`. -/
def chunkShows (ℓ : Lane) (dk : DKind) (ch : Chunk) : Bool :=
  ch.rows.any (fun r => r.cells.any (fun c => decide (c.lane = ℓ) && !c.parts.isEmpty &&
    decide ((routeOf (r.admits ℓ c.kind) r.cpy ℓ (ch.nameOf r)).kind = dk)))

def sampleCoverW (L : List Lane) (S : List Chunk) : Bool :=
  L.all (fun ℓ => (laneKinds ℓ).all (fun dk => S.any (chunkShows ℓ dk)))

/-- Sampling from a checked world and a few of its chunks. -/
theorem world_samples {L : List Lane} {W S : List Chunk} (hw : WorldOK L W) (h : sampleCoverW L S = true)
    (hs : ∀ ch ∈ S, ch ∈ W) : SamplesEvery (tableOf W) (cnamesOf W) L (observedOf W) := by
  intro ℓ hℓ dk hdk
  simp only [sampleCoverW, List.all_eq_true, List.any_eq_true] at h
  obtain ⟨ch, hch, hsb⟩ := h ℓ hℓ dk hdk
  have hchW := hs ch hch
  refine ⟨ch.block, List.mem_map.mpr ⟨ch, hchW, rfl⟩, ?_⟩
  simp only [chunkShows, List.any_eq_true, Bool.and_eq_true, decide_eq_true_eq] at hsb
  obtain ⟨r, hr, c, hc, ⟨hl, hp⟩, hk⟩ := hsb
  obtain ⟨h1, h2, _⟩ := rowOK_cell (chunk_row (hw.2 ch hchW) hr) hc
  simp only [blockShows, List.any_eq_true, Bool.and_eq_true, decide_eq_true_eq, Chunk.block, List.mem_flatMap]
  refine ⟨c, ⟨r, hr, hc⟩, ⟨hl, hp⟩, ?_⟩
  have hn : Block.nameOf ⟨ch.axis, ch.owner, ch.rows.flatMap Row.cells⟩ c = ch.nameOf r := by
    simp [Block.nameOf, Chunk.nameOf, h1, h2]
  rw [hn, route_world hw hchW hr]
  exact hk

/-- **The bundle from a checked world.** Everything the generated modules decide is `WorldOK` (one `chunkOK` per
    chunk and the chunk order) and `sampleCoverW`; the statements are the SAME statements as above, at the world's
    table, CPython names, manifest and observations. -/
theorem world_sound {L : List Lane} {W S : List Chunk} (hw : WorldOK L W) (hne : W ≠ [])
    (hjs : L.contains .js = true) (hc : sampleCoverW L S = true) (hs : ∀ ch ∈ S, ch ∈ W) :
    LincSound (tableOf W) (cnamesOf W) L (manifestOf W) (observedOf W) :=
  ⟨world_binds hw, world_exact hw, world_complete hw hne hjs, world_samples hw hc hs, world_sub hw⟩

/-! ## The fixture: a table, CPython's names, a manifest and an observation list that satisfy every statement

Owner 1 = `math` (axis A). Names: 1 `sqrt` (callable; READ and CALL admitted, the `object` observation of the
function object NOT admitted), 2 `fsum` (a CPython name off the table), 3 `entries` (not a CPython name: a host
name), 4 `pi` (READ and `object` admitted, not callable), 5 `floor` (callable; READ admitted, CALL not). -/

def nSqrt : Name := ⟨.A, 1, 1, 0⟩
def nFsum : Name := ⟨.A, 1, 2, 0⟩
def nEntries : Name := ⟨.A, 1, 3, 0⟩
def nPi : Name := ⟨.A, 1, 4, 0⟩
def nFloor : Name := ⟨.A, 1, 5, 0⟩
def kSqrt : Key := keyOf nSqrt
def kFsum : Key := keyOf nFsum
def kFloor : Key := keyOf nFloor

def tFix : Table := [⟨.A, 1, [
  ⟨1, 0, true, [.read, .call], [.call], [.read, .call]⟩,
  ⟨4, 0, false, [.read, .object], [], [.read]⟩,
  ⟨5, 0, true, [.read], [], []⟩]⟩]

def cFix : CpyNames := [⟨.A, 1, [(1, 0), (2, 0), (4, 0), (5, 0)]⟩]

def lFix : List Lane := [.js, .wasm, .py]

/-- The observed cells. Digests: a part whose head digest equals its `cpy` observed CPython's outcome. -/
def gFix : List Block := [⟨.A, 1, [
  ⟨.js, 1, 0, .read, [⟨1, 11, .ran .compiled 100, 100⟩]⟩,
  ⟨.js, 1, 0, .call, [⟨2, 22, .ran .compiled 101, 101⟩]⟩,
  ⟨.js, 1, 0, .object, [⟨1, 33, .runRefused kSqrt, 102⟩]⟩,
  ⟨.js, 2, 0, .read, [⟨1, 44, .compileRefused kFsum, 103⟩, ⟨1, 45, .runRefused kFsum, 103⟩]⟩,
  ⟨.js, 3, 0, .presence, [⟨1, 55, .ran .compiled 104, 104⟩]⟩,
  ⟨.js, 4, 0, .read, [⟨1, 66, .ran .compiled 105, 105⟩]⟩,
  ⟨.js, 4, 0, .object, [⟨1, 67, .ran .compiled 106, 106⟩]⟩,
  ⟨.js, 5, 0, .read, [⟨1, 68, .ran .compiled 107, 107⟩]⟩,
  ⟨.js, 5, 0, .call, [⟨1, 69, .runRefused kFloor, 108⟩]⟩,
  ⟨.wasm, 1, 0, .call, [⟨1, 77, .ran .compiled 109, 109⟩]⟩,
  ⟨.wasm, 2, 0, .call, [⟨1, 78, .notCompiled, 110⟩]⟩,
  ⟨.wasm, 3, 0, .call, [⟨1, 79, .notCompiled, 111⟩]⟩,
  ⟨.py, 1, 0, .read, [⟨1, 88, .ran .compiled 112, 112⟩]⟩,
  ⟨.py, 1, 0, .call, [⟨1, 89, .ran .compiled 113, 113⟩]⟩,
  ⟨.py, 2, 0, .read, [⟨1, 90, .ran .cpython 114, 114⟩]⟩,
  ⟨.py, 3, 0, .read, [⟨1, 91, .ran .cpython 115, 115⟩]⟩,
  ⟨.py, 4, 0, .read, [⟨1, 92, .ran .compiled 116, 116⟩]⟩]⟩]

/-- The manifest, written out independently of `gFix` (row for row what the sweep generator owes). -/
def mFix : List MBlock := [⟨.A, 1, [
  ⟨.js, 1, 0, .read, 1, 11⟩,
  ⟨.js, 1, 0, .call, 2, 22⟩,
  ⟨.js, 1, 0, .object, 1, 33⟩,
  ⟨.js, 2, 0, .read, 2, 89⟩,
  ⟨.js, 3, 0, .presence, 1, 55⟩,
  ⟨.js, 4, 0, .read, 1, 66⟩,
  ⟨.js, 4, 0, .object, 1, 67⟩,
  ⟨.js, 5, 0, .read, 1, 68⟩,
  ⟨.js, 5, 0, .call, 1, 69⟩,
  ⟨.wasm, 1, 0, .call, 1, 77⟩,
  ⟨.wasm, 2, 0, .call, 1, 78⟩,
  ⟨.wasm, 3, 0, .call, 1, 79⟩,
  ⟨.py, 1, 0, .read, 1, 88⟩,
  ⟨.py, 1, 0, .call, 1, 89⟩,
  ⟨.py, 2, 0, .read, 1, 90⟩,
  ⟨.py, 3, 0, .read, 1, 91⟩,
  ⟨.py, 4, 0, .read, 1, 92⟩]⟩]

/-! ### The fixture satisfies every statement (non-vacuity) -/

set_option maxHeartbeats 10000 in
theorem fix_blocks : ∀ b ∈ gFix, blockOK tFix cFix b = true := by decide +kernel
theorem fix_L4 : Binds tFix cFix gFix := binds_of_blocks _ _ _ fix_blocks
theorem fix_L7 : ExactOrRefused gFix := exact_of_blocks _ _ _ fix_blocks
theorem fix_L3 : Faithful tFix gFix := faithful_of_binds_exact _ _ _ fix_L4 fix_L7
set_option maxHeartbeats 10000 in
theorem fix_L5 : ObsComplete tFix cFix lFix mFix gFix := by decide +kernel
set_option maxHeartbeats 10000 in
theorem fix_samples : SamplesEvery tFix cFix lFix gFix := by decide +kernel
set_option maxHeartbeats 10000 in
theorem fix_sub : TableSubCpy tFix cFix := by decide +kernel
theorem fix_sound : LincSound tFix cFix lFix mFix gFix := ⟨fix_L4, fix_L7, fix_L5, fix_samples, fix_sub⟩

/-- Units of admission are (name, lane, kind): on `js`, CALLING `math.sqrt` is lowered while the `object`
    observation of the same entry is refused with the entry's own key; on `py` a CPython name off the table is
    routed; a host name is absent. -/
theorem fix_units :
    route tFix cFix .js nSqrt .call = .lowered ∧ route tFix cFix .js nSqrt .object = .refused kSqrt ∧
    route tFix cFix .js nFloor .call = .refused kFloor ∧ route tFix cFix .py nFsum .read = .routed kFsum ∧
    route tFix cFix .js nEntries .presence = .absent := by decide

/-! ## False worlds: each statement FAILS in the world it must fail in (proved negations)

`gWith c` is the fixture's observation list with one more cell on owner 1; `mWith r` the manifest with its row. -/

def gWith (c : Cell) : List Block := gFix ++ [⟨.A, 1, [c]⟩]
def mWith (r : MRow) : List MBlock := mFix ++ [⟨.A, 1, [r]⟩]

/-! ### The router (L1, L2 and the binding at a wrong router or table) -/

/-- A WRONG router: it lowers everything. -/
def route_lowers_all (_ℓ : Lane) (_n : Name) (_k : Kind) : Decision := .lowered

/-- `route_lowers_off_table`: a router that lowers a non-table name REFUTES L1's statement. -/
theorem F_route_lowers_off_table :
    ¬ (∀ (T : Table) (ℓ : Lane) (n : Name) (k : Kind), route_lowers_all ℓ n k = .lowered → admits T ℓ n k = true) := by
  intro h
  exact absurd (h [] .js nFsum .read rfl) (by decide)

set_option maxHeartbeats 10000 in
/-- ... and the shipping binding is FALSE at that router: the fixture's refusals contradict it. -/
theorem F_route_lowers_all_unbound : ¬ BindsR route_lowers_all gFix := by decide +kernel

/-- The table with one complement name (`math.fsum`) ADDED. -/
def tExtra : Table := tFix ++ [⟨.A, 1, [⟨2, 0, true, [.read], [], []⟩]⟩]

set_option maxHeartbeats 10000 in
/-- `route_extra`: at a table with one complement name added, L4 is FALSE (the table would lower `math.fsum`,
    the shipped binary refused it). -/
theorem F_route_extra : ¬ Binds tExtra cFix gFix := by decide +kernel

/-- A WRONG router: it refuses every CPython name, admitted or not. -/
def route_overrefuses (C : CpyNames) (_ℓ : Lane) (n : Name) (_k : Kind) : Decision :=
  if isCpy C n then .refused (keyOf n) else .absent

set_option maxHeartbeats 10000 in
/-- `route_overrefuses` (the router form): a router that refuses a table name is not the shipped one. -/
theorem F_route_overrefuses : ¬ BindsR (route_overrefuses cFix) gFix := by decide +kernel

/-- The shipped binary refusing an ADMITTED call (`math.sqrt(...)` refused with its own key). -/
def gOverrefuse : List Block := gWith ⟨.js, 1, 0, .call, [⟨1, 201, .runRefused kSqrt, 300⟩]⟩

set_option maxHeartbeats 10000 in
/-- `route_overrefuses` (the observation form): a shipped refusal of a table name makes L4 FALSE. -/
theorem F_obs_overrefuse : ¬ Binds tFix cFix gOverrefuse := by decide +kernel

set_option maxHeartbeats 10000 in
/-- ... and L7 alone does NOT see it (a refusal with the name's key is one of L7's two outcomes): L4 is the
    over-refusal detector, and it is load-bearing in `faithful_of_binds_exact`. -/
theorem F_overrefuse_passes_L7 : ExactOrRefused gOverrefuse ∧ ¬ Faithful tFix gOverrefuse := by decide +kernel

set_option maxHeartbeats 10000 in
/-- The shipped binary LOWERING a complement name, even with CPython's exact outcome: L4 is FALSE (L7 holds). -/
theorem F_obs_lowers_off_table :
    ¬ Binds tFix cFix (gWith ⟨.js, 2, 0, .call, [⟨1, 202, .ran .compiled 301, 301⟩]⟩) ∧
    ExactOrRefused (gWith ⟨.js, 2, 0, .call, [⟨1, 202, .ran .compiled 301, 301⟩]⟩) := by decide +kernel

set_option maxHeartbeats 10000 in
/-- A refusal carrying ANOTHER name's key: L4 and L7 are both FALSE. -/
theorem F_obs_wrong_key :
    ¬ Binds tFix cFix (gWith ⟨.js, 2, 0, .call, [⟨1, 203, .runRefused kSqrt, 302⟩]⟩) ∧
    ¬ ExactOrRefused (gWith ⟨.js, 2, 0, .call, [⟨1, 203, .runRefused kSqrt, 302⟩]⟩) := by decide +kernel

set_option maxHeartbeats 10000 in
/-- Any THIRD outcome (a host error, a crash): L4 and L7 are both FALSE. -/
theorem F_obs_other :
    ¬ Binds tFix cFix (gWith ⟨.js, 1, 0, .call, [⟨1, 204, .other, 303⟩]⟩) ∧
    ¬ ExactOrRefused (gWith ⟨.js, 1, 0, .call, [⟨1, 204, .other, 303⟩]⟩) := by decide +kernel

set_option maxHeartbeats 10000 in
/-- The `py` lane REFUSING a complement name instead of reaching CPython: L4 is FALSE. -/
theorem F_py_refuses :
    ¬ Binds tFix cFix (gWith ⟨.py, 2, 0, .call, [⟨1, 205, .runRefused kFsum, 304⟩]⟩) := by decide +kernel

set_option maxHeartbeats 10000 in
/-- The `wasm` lane COMPILING a kernel that calls a complement name: L4 is FALSE. -/
theorem F_wasm_compiles_off_table :
    ¬ Binds tFix cFix (gWith ⟨.wasm, 2, 0, .read, [⟨1, 206, .ran .compiled 305, 305⟩]⟩) := by decide +kernel

/-! ### A recorded decision is not what L4 trusts (plan review, finding 1) -/

/-- The statement L4 would be with a RECORDED decision field: the field equals the router's decision. -/
abbrev claimedBinds (R : Lane → Name → Kind → Decision) (ℓ : Lane) (n : Name) (k : Kind) (claimed : Decision) : Prop :=
  claimed = R ℓ n k

/-- `decision_disagrees`: a recorded decision `lowered` that EQUALS route's, next to a head observation that
    shows a refusal. The free-field statement holds; L4, computed from the head, is FALSE. -/
theorem F_decision_disagrees :
    claimedBinds (route tFix cFix) .js nSqrt .call .lowered ∧
    ¬ (shipped (.runRefused kSqrt) = shows .js (route tFix cFix .js nSqrt .call)) := by decide

/-- The other direction: a recorded `refused` with the right key, next to a head that RAN. -/
theorem F_decision_disagrees_ran :
    claimedBinds (route tFix cFix) .js nFsum .read (.refused kFsum) ∧
    ¬ (shipped (.ran .compiled 7) = shows .js (route tFix cFix .js nFsum .read)) := by decide

/-! ### Observations (L3, L7) -/

/-- One admitted call whose head digest differs from CPython's (a flipped NaN sign changes the digest). -/
def gNanFlip : List Block := gWith ⟨.js, 1, 0, .call, [⟨1, 207, .ran .compiled 999, 306⟩]⟩

set_option maxHeartbeats 10000 in
/-- `obs_nan_flip`: L3 is FALSE (and L7 with it), while L4 HOLDS: the binding of the decision alone does not see a
    wrong value, so L7 is load-bearing in `faithful_of_binds_exact`. -/
theorem F_obs_nan_flip :
    ¬ Faithful tFix gNanFlip ∧ ¬ ExactOrRefused gNanFlip ∧ Binds tFix cFix gNanFlip := by decide +kernel

/-- A presence observation on a name that is NOT admitted for presence, answered with the table's view (digest
    400) instead of CPython's (401). -/
def gAdmittedOnly : List Block := gWith ⟨.js, 2, 0, .presence, [⟨1, 208, .ran .compiled 400, 401⟩]⟩

set_option maxHeartbeats 10000 in
/-- `obs_admitted_only`: L7 is FALSE. L3 does NOT see it (the name is not admitted, so L3 owes nothing). -/
theorem F_obs_admitted_only : ¬ ExactOrRefused gAdmittedOnly ∧ Faithful tFix gAdmittedOnly := by decide +kernel

/-- A HOST answer on a name CPython does not have (`hasattr(math, "entries")` answering from the JS object). -/
def gHostLeak : List Block := gWith ⟨.js, 3, 0, .read, [⟨1, 209, .ran .compiled 500, 501⟩]⟩

set_option maxHeartbeats 10000 in
/-- `obs_host_leak`: L7 is FALSE while L3 AND L4 both hold. L7 is not implied by the other two. -/
theorem F_obs_host_leak :
    ¬ ExactOrRefused gHostLeak ∧ Faithful tFix gHostLeak ∧ Binds tFix cFix gHostLeak := by decide +kernel

/-! ### Units of admission (plan review, finding 4) -/

/-- A table that forgets the observation kind: a name is admitted when it has an entry on the lane at all. -/
def route_kindblind (T : Table) (C : CpyNames) (ℓ : Lane) (n : Name) (_k : Kind) : Decision :=
  if (match entryOf T n with | some e => !(e.kindsOn ℓ).isEmpty | none => false) then .lowered
  else if isCpy C n then (match ℓ with | .py => .routed (keyOf n) | _ => .refused (keyOf n))
  else .absent

set_option maxHeartbeats 10000 in
/-- With name-level admission the refused `object` observation of `math.sqrt` is a third outcome: the binding is
    FALSE. The kind is part of the unit. -/
theorem F_kindblind_unbound : ¬ BindsR (route_kindblind tFix cFix) gFix := by decide +kernel

/-! ### Deleting a hypothesis -/

/-- L2 without `isCpy C n`: a non-CPython name off the table is neither refused nor routed. -/
theorem F_L2_needs_cpython_name :
    admits tFix .js nEntries .read = false ∧
    ¬ (route tFix cFix .js nEntries .read = .refused (keyOf nEntries) ∨
       route tFix cFix .js nEntries .read = .routed (keyOf nEntries)) := by decide

/-- L2 without `admits = false`: an admitted CPython name is neither refused nor routed. -/
theorem F_L2_needs_off_table :
    isCpy cFix nSqrt = true ∧
    ¬ (route tFix cFix .js nSqrt .call = .refused (keyOf nSqrt) ∨
       route tFix cFix .js nSqrt .call = .routed (keyOf nSqrt)) := by decide

set_option maxHeartbeats 10000 in
/-- L3 without its `admits` premise is FALSE on the fixture itself (a refused cell is not a CPython outcome). -/
theorem F_L3_needs_admit :
    ¬ (∀ b ∈ gFix, ∀ c ∈ b.cells, ∀ p ∈ c.parts, faithful p = true) := by decide +kernel

/-! ### Completeness (L5) -/

/-- Remove the cells of one (lane, name, kind) from an observation list / a manifest. -/
def dropCell (ℓ : Lane) (name : Nat) (k : Kind) (O : List Block) : List Block :=
  O.map (fun b => { b with cells := b.cells.filter (fun c => !(decide (c.lane = ℓ) && c.name == name && decide (c.kind = k))) })
def dropRow (ℓ : Lane) (name : Nat) (k : Kind) (M : List MBlock) : List MBlock :=
  M.map (fun b => { b with rows := b.rows.filter (fun r => !(decide (r.lane = ℓ) && r.name == name && decide (r.kind = k))) })

set_option maxHeartbeats 10000 in
/-- `obs_dropped`: one observed cell missing. -/
theorem F_obs_dropped : ¬ ObsComplete tFix cFix lFix mFix (dropCell .js 3 .presence gFix) := by decide +kernel

set_option maxHeartbeats 10000 in
/-- `obs_empty`: nothing observed. -/
theorem F_obs_empty : ¬ ObsComplete tFix cFix lFix mFix [] := by decide +kernel

set_option maxHeartbeats 10000 in
/-- `obs_extra`: a cell the manifest does not have. -/
theorem F_obs_extra :
    ¬ ObsComplete tFix cFix lFix mFix (gWith ⟨.js, 4, 0, .presence, [⟨1, 210, .ran .compiled 1, 1⟩]⟩) := by
  decide +kernel

set_option maxHeartbeats 10000 in
/-- `obs_dup`: a cell observed twice. -/
theorem F_obs_dup :
    ¬ ObsComplete tFix cFix lFix mFix (gWith ⟨.js, 3, 0, .presence, [⟨1, 55, .ran .compiled 104, 104⟩]⟩) := by
  decide +kernel

/-- The fixture with one of the two `math.sqrt` call cells not run (count 1, not 2). -/
def gShort : List Block := (dropCell .js 1 .call gFix) ++ [⟨.A, 1, [⟨.js, 1, 0, .call, [⟨1, 22, .ran .compiled 101, 101⟩]⟩]⟩]

set_option maxHeartbeats 10000 in
/-- A cell dropped INSIDE a part (the count differs from the manifest's). -/
theorem F_obs_short_count : ¬ ObsComplete tFix cFix lFix mFix gShort := by decide +kernel

set_option maxHeartbeats 10000 in
/-- The right number of cells but a DIFFERENT cell (the id fingerprint differs from the manifest's). -/
theorem F_obs_swapped_cell :
    ¬ ObsComplete tFix cFix lFix (dropRow .js 3 .presence mFix ++ [⟨.A, 1, [⟨.js, 3, 0, .presence, 1, 55⟩]⟩])
        (dropCell .js 3 .presence gFix ++ [⟨.A, 1, [⟨.js, 3, 0, .presence, [⟨1, 56, .ran .compiled 104, 104⟩]⟩]⟩]) := by
  decide +kernel

set_option maxHeartbeats 10000 in
/-- An empty manifest proves nothing. -/
theorem F_empty_manifest : ¬ ObsComplete tFix cFix lFix [] [] := by decide +kernel

set_option maxHeartbeats 10000 in
/-- A sweep that does not cover the `js` lane. -/
theorem F_no_js_lane : ¬ ObsComplete tFix cFix [.wasm, .py] mFix gFix := by decide +kernel

/-- The fixture with every `py` cell removed from BOTH the manifest and the observations. -/
def mNoPy : List MBlock := mFix.map (fun b => { b with rows := b.rows.filter (fun r => decide (r.lane ≠ .py)) })
def gNoPy : List Block := gFix.map (fun b => { b with cells := b.cells.filter (fun c => decide (c.lane ≠ .py)) })

set_option maxHeartbeats 10000 in
/-- A dropped LANE: the observations still equal the (shrunk) manifest, but the manifest no longer owes what the
    table admits on `py`. Completeness is not taken from the evidence it judges. -/
theorem F_dropped_lane :
    gNoPy.map Block.summary = mNoPy ∧ ¬ ObsComplete tFix cFix lFix mNoPy gNoPy := by decide +kernel

/-- The fixture with the CALL cells of `math.sqrt` on `js` removed from BOTH the manifest and the observations. -/
def mNoCall : List MBlock := dropRow .js 1 .call mFix
def gNoCall : List Block := dropCell .js 1 .call gFix

set_option maxHeartbeats 10000 in
/-- `zero_call_cells` (plan review, finding 2): a callable table entry with NO call cell. Every remaining cell
    still satisfies L3, L4 and L7 and the observations still equal the manifest, so without the owed cells the
    claim about calling `math.sqrt` would be vacuous. L5 is FALSE. -/
theorem F_zero_call_cells :
    Binds tFix cFix gNoCall ∧ ExactOrRefused gNoCall ∧ gNoCall.map Block.summary = mNoCall ∧
    ¬ ObsComplete tFix cFix lFix mNoCall gNoCall := by decide +kernel

set_option maxHeartbeats 10000 in
/-- A callable entry whose CALL is NOT admitted (`math.floor`: READ only) still owes a call cell: without one,
    nothing shows that calling it refuses. L5 is FALSE. -/
theorem F_callable_never_called :
    ¬ ObsComplete tFix cFix lFix (dropRow .js 5 .call mFix) (dropCell .js 5 .call gFix) := by decide +kernel

set_option maxHeartbeats 10000 in
/-- A CPython name off the table (`math.fsum`) with no `js` cell: nothing shows it refuses. L5 is FALSE. -/
theorem F_complement_unobserved :
    ¬ ObsComplete tFix cFix lFix (dropRow .js 2 .read mFix) (dropCell .js 2 .read gFix) := by decide +kernel

set_option maxHeartbeats 10000 in
/-- An admitted (name, lane, kind) with no cell (`math.pi`, `object`, `js`). L5 is FALSE. -/
theorem F_admitted_kind_unobserved :
    ¬ ObsComplete tFix cFix lFix (dropRow .js 4 .object mFix) (dropCell .js 4 .object gFix) := by decide +kernel

/-! ### Sampling and the table -/

set_option maxHeartbeats 10000 in
/-- No `absent` cell on `js`: the sampling statement is FALSE. -/
theorem F_samples_missing_kind : ¬ SamplesEvery tFix cFix lFix (dropCell .js 3 .presence gFix) := by decide +kernel

set_option maxHeartbeats 10000 in
/-- A host name on the table (`math.entries`): the table is not CPython's. -/
theorem F_table_host_name : ¬ TableSubCpy (tFix ++ [⟨.A, 1, [⟨3, 0, true, [.read], [], []⟩]⟩]) cFix := by
  decide +kernel

/-! ### The co-located checker: the fixture as a world, and the worlds its two order checks exclude -/

/-- The fixture as ONE chunk: each name with its row of the join, its manifest rows and its observed cells. -/
def wFix : List Chunk := [⟨.A, 1, nSqrt.code - 1, nFloor.code, [
  ⟨1, 0, true, some ⟨1, 0, true, [.read, .call], [.call], [.read, .call]⟩,
    [⟨.js, 1, 0, .read, 1, 11⟩, ⟨.js, 1, 0, .call, 2, 22⟩, ⟨.js, 1, 0, .object, 1, 33⟩,
     ⟨.wasm, 1, 0, .call, 1, 77⟩, ⟨.py, 1, 0, .read, 1, 88⟩, ⟨.py, 1, 0, .call, 1, 89⟩],
    [⟨.js, 1, 0, .read, [⟨1, 11, .ran .compiled 100, 100⟩]⟩,
     ⟨.js, 1, 0, .call, [⟨2, 22, .ran .compiled 101, 101⟩]⟩,
     ⟨.js, 1, 0, .object, [⟨1, 33, .runRefused kSqrt, 102⟩]⟩,
     ⟨.wasm, 1, 0, .call, [⟨1, 77, .ran .compiled 109, 109⟩]⟩,
     ⟨.py, 1, 0, .read, [⟨1, 88, .ran .compiled 112, 112⟩]⟩,
     ⟨.py, 1, 0, .call, [⟨1, 89, .ran .compiled 113, 113⟩]⟩]⟩,
  ⟨2, 0, true, none,
    [⟨.js, 2, 0, .read, 2, 89⟩, ⟨.wasm, 2, 0, .call, 1, 78⟩, ⟨.py, 2, 0, .read, 1, 90⟩],
    [⟨.js, 2, 0, .read, [⟨1, 44, .compileRefused kFsum, 103⟩, ⟨1, 45, .runRefused kFsum, 103⟩]⟩,
     ⟨.wasm, 2, 0, .call, [⟨1, 78, .notCompiled, 110⟩]⟩,
     ⟨.py, 2, 0, .read, [⟨1, 90, .ran .cpython 114, 114⟩]⟩]⟩,
  ⟨3, 0, false, none,
    [⟨.js, 3, 0, .presence, 1, 55⟩, ⟨.wasm, 3, 0, .call, 1, 79⟩, ⟨.py, 3, 0, .read, 1, 91⟩],
    [⟨.js, 3, 0, .presence, [⟨1, 55, .ran .compiled 104, 104⟩]⟩,
     ⟨.wasm, 3, 0, .call, [⟨1, 79, .notCompiled, 111⟩]⟩,
     ⟨.py, 3, 0, .read, [⟨1, 91, .ran .cpython 115, 115⟩]⟩]⟩,
  ⟨4, 0, true, some ⟨4, 0, false, [.read, .object], [], [.read]⟩,
    [⟨.js, 4, 0, .read, 1, 66⟩, ⟨.js, 4, 0, .object, 1, 67⟩, ⟨.py, 4, 0, .read, 1, 92⟩],
    [⟨.js, 4, 0, .read, [⟨1, 66, .ran .compiled 105, 105⟩]⟩,
     ⟨.js, 4, 0, .object, [⟨1, 67, .ran .compiled 106, 106⟩]⟩,
     ⟨.py, 4, 0, .read, [⟨1, 92, .ran .compiled 116, 116⟩]⟩]⟩,
  ⟨5, 0, true, some ⟨5, 0, true, [.read], [], []⟩,
    [⟨.js, 5, 0, .read, 1, 68⟩, ⟨.js, 5, 0, .call, 1, 69⟩],
    [⟨.js, 5, 0, .read, [⟨1, 68, .ran .compiled 107, 107⟩]⟩,
     ⟨.js, 5, 0, .call, [⟨1, 69, .runRefused kFloor, 108⟩]⟩]⟩]⟩]

set_option maxHeartbeats 10000 in
theorem fix_world_chunks : ∀ ch ∈ wFix, chunkOK lFix ch = true := by decide +kernel
set_option maxHeartbeats 10000 in
theorem fix_world_linked : linkedTo 0 wFix = some nFloor.code := by decide +kernel
theorem fix_world : WorldOK lFix wFix := ⟨⟨_, fix_world_linked⟩, fix_world_chunks⟩
set_option maxHeartbeats 10000 in
theorem fix_world_cover : sampleCoverW lFix wFix = true := by decide +kernel

/-- The world's table and CPython names ARE the fixture's; its cells are the fixture's cells, grouped by name. -/
theorem fix_world_table : tableOf wFix = tFix ∧ cnamesOf wFix = cFix := ⟨rfl, rfl⟩

/-- Non-vacuity of `world_sound`: the checked fixture world gives the whole bundle. -/
theorem fix_world_sound : LincSound (tableOf wFix) (cnamesOf wFix) lFix (manifestOf wFix) (observedOf wFix) :=
  world_sound fix_world (by decide) (by decide) fix_world_cover (fun _ h => h)

/-- A world with the name `math.fsum` TWICE: once as CPython's name with its refused cell, once as a name CPython
    does not have, with a cell that ran. -/
def wDup : List Chunk := [⟨.A, 1, nFsum.code - 1, nFsum.code, [
  ⟨2, 0, true, none, [⟨.js, 2, 0, .read, 1, 44⟩], [⟨.js, 2, 0, .read, [⟨1, 44, .compileRefused kFsum, 103⟩]⟩]⟩,
  ⟨2, 0, false, none, [⟨.js, 2, 0, .presence, 1, 55⟩], [⟨.js, 2, 0, .presence, [⟨1, 55, .ran .compiled 104, 104⟩]⟩]⟩]⟩]

set_option maxHeartbeats 10000 in
/-- `world_dup_name`: every ROW passes its own check, but the second row's facts are not what the lookup returns:
    L4 is FALSE at the world's table. The order check is what excludes it: the world is NOT `WorldOK`. -/
theorem F_world_dup_name :
    (∀ ch ∈ wDup, ch.rows.all (rowOK lFix ch.axis ch.owner) = true) ∧
    ¬ Binds (tableOf wDup) (cnamesOf wDup) (observedOf wDup) ∧ ¬ WorldOK lFix wDup := by
  refine ⟨by decide +kernel, by decide +kernel, ?_⟩
  intro h
  exact absurd (h.2 _ (List.Mem.head _)) (by decide +kernel)

/-- The same two rows in two chunks, each chunk in order on its own. -/
def wDupChunks : List Chunk := [
  ⟨.A, 1, nFsum.code - 1, nFsum.code,
    [⟨2, 0, true, none, [⟨.js, 2, 0, .read, 1, 44⟩], [⟨.js, 2, 0, .read, [⟨1, 44, .compileRefused kFsum, 103⟩]⟩]⟩]⟩,
  ⟨.A, 1, nFsum.code - 1, nFsum.code,
    [⟨2, 0, false, none, [⟨.js, 2, 0, .presence, 1, 55⟩],
      [⟨.js, 2, 0, .presence, [⟨1, 55, .ran .compiled 104, 104⟩]⟩]⟩]⟩]

set_option maxHeartbeats 10000 in
/-- `world_unlinked`: every CHUNK passes `chunkOK`, L4 is FALSE, and the chunk-order check is what excludes it. -/
theorem F_world_unlinked :
    (∀ ch ∈ wDupChunks, chunkOK lFix ch = true) ∧
    ¬ Binds (tableOf wDupChunks) (cnamesOf wDupChunks) (observedOf wDupChunks) ∧ ¬ WorldOK lFix wDupChunks := by
  refine ⟨by decide +kernel, by decide +kernel, ?_⟩
  intro h
  obtain ⟨e, he⟩ := h.1
  have hn : linkedTo 0 wDupChunks = none := by decide +kernel
  rw [hn] at he
  cases he

set_option maxHeartbeats 10000 in
/-- A row whose entry is ANOTHER name's (`math.sqrt`'s entry under `math.fsum`) fails the row check. -/
theorem F_world_foreign_entry :
    rowOK lFix .A 1 ⟨2, 0, true, some ⟨1, 0, true, [.read, .call], [.call], [.read, .call]⟩, [], []⟩ = false := by
  decide +kernel

set_option maxHeartbeats 10000 in
/-- A cell filed under another name's row (a `math.sqrt` cell in `math.fsum`'s row) fails the row check. -/
theorem F_world_foreign_cell :
    rowOK lFix .A 1 ⟨2, 0, true, none, [⟨.js, 1, 0, .read, 1, 11⟩],
      [⟨.js, 1, 0, .read, [⟨1, 11, .compileRefused kFsum, 100⟩]⟩]⟩ = false := by
  decide +kernel

end Linc
