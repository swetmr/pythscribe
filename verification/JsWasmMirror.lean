import PythExpandVerify

/-! # JsWasmMirror — JS↔WASM mirror equivalence at the marshalling boundary

The MIRROR property: a routed numeric kernel has TWO shipped lowerings — the pure-JS
(arbitrary-precision) path and the WASM i64 fast path behind the value-marshalling
boundary (`crates/pyths_codegen_wasm/src/bridge.rs`: `convert_js_to_wasm` /
`__list_to_wasm` i64 element guard / `__i64Oob` / the sticky `__ovf` flag /
`__i64ToJs`). Mirror equivalence = every value the WASM side SURFACES to JS equals
the value the JS lowering computes; everything else diverts loudly (twin re-run /
RangeError / OverflowError) — never a silently wrapped value.

This file states and proves that mirror at the model level, quantified over the
WHOLE boundary of a call: argument crossing (per-element, whole-list), in-WASM
compute (`evalW`, the emitted i64 lowering — consumed via `preservationWasm_inRange`
so a drift in the emitted-lowering model falsifies the mirror), and return crossing
(`__i64ToJs` normalization).

**Bugs these theorems verify (each with its discriminating witness as a
`*_stub_fails` refutation of the SAME predicate):**
  * the `__list_to_wasm` i64 ELEMENT wrap (fixed `1734f82e`, table row
    `list-elem-i64-oob`; PoC 2026-08-16: `pick([2**63+7])` returned
    `-9223372036854775801`) — `listI64Cross_prefixStub_fails` and
    `mirror_unguardedArgs_fails` refute the guard-deleted world at the EXACT
    recorded PoC value `wrapI64 (2^63+7) = -(2^63)+7 = -9223372036854775801`;
  * the i64 arithmetic silent wrap (#358, fixed by overflow-checked ops + the
    `__ovf` twin fallback / `f429d308`) — `mirror_unguardedOvf_fails` refutes the
    guard-deleted world at `2^62 * 4`: surfaced `0` vs JS `2^64`;
  * the partial-crossing class: a mixed list with one out-of-range element must
    divert the WHOLE call, never compute on a half-wrapped list —
    `listI64Cross_divertsOnOob` (+ the mixed-list `#guard` pins).

**Provenance.** The scalar-crossing model (`JsInt`/`wf`/`i64ArgMarshal`/
`i64RetMarshal`/`BridgeMode`/`ArgOutcome`) is restated VERBATIM from the
MarshalTable section landed on `main` (`feat/0.2.2-marshalling-table`, commit
`548280b0`; element-loop lemma `887c8064`) — that section is not an ancestor of
this proof branch, and the restatement lives in the separate `JsWasmMirror`
namespace so the eventual merge is conflict- and clash-free. The reviewer should
reconcile (keep both: main's section owns the table binding; this file owns the
mirror composition).

**Shipping binding (stated, not re-run here).** The scalar/element crossings and
fault dispositions are shipping-bound on main by
`verification/marshalling_shipped_binding.py` (real `pyths` js+wasm vs CPython,
22 boundary observations incl. the PoC list) and the two-sided table gate
(`cargo test marshalling_table_matches_committed_fixture` ↔
`lake exe expanddiff --check-marshalling-table`); the compute leg is bound by the
B-WASM differential (`wasm_shipped_binding.py`). This file composes those bound
pieces into the whole-call mirror statement; it introduces no new unbound claims.

**Trust boundary (explicit premises).** `JsInt.wf` is the runtime's documented int
representation invariant (ints beyond 2^53 are ALWAYS BigInt), an explicit
hypothesis exercised by the differential. The JS engine's `BigInt`/`Number`
exactness inside stated ranges is host-owned. The linear-memory write loop and
`call_indirect` host mechanics stay the trusted sink — this is the COMPILER's
value boundary, not the WASM host.

**B1 (WASM `break`/`continue` under nesting) — OUT OF MODEL.** The WASM lowering
model on this branch (`WExp`/`evalW`) is the scalar EXPRESSION fragment: no loops,
no `br`/`br_if` depth, so a control-flow-preservation statement is not stateable
here without building a structured-control model first. Noted, not forced. -/

namespace JsWasmMirror

open PythExpandVerify

/-! ## The scalar crossing model (restated from main's MarshalTable — provenance
    in the header). `wrapI64` itself is imported from `PythExpandVerify`. -/

/-- The runtime's JS int representation: a Number inside the safe range, a BigInt
    outside it. `wf` is the documented representation invariant — an explicit
    trust-boundary premise, exercised by the shipped-binding differential. -/
inductive JsInt where
  | num (n : Int) | big (n : Int)
  deriving DecidableEq, Repr

def JsInt.val : JsInt → Int
  | .num n => n
  | .big n => n

def jsSafeMax : Int := 2 ^ 53 - 1

def JsInt.wf : JsInt → Bool
  | .num n => decide (-jsSafeMax ≤ n ∧ n ≤ jsSafeMax)
  | .big _ => true

def i64Max : Int := 2 ^ 63 - 1
def i64Min : Int := -(2 ^ 63)

/-- Whether the bridge embeds exact JS twins (`--target js+wasm`) or not
    (edge targets). Both ship. -/
inductive BridgeMode where
  | twins | notwins
  deriving DecidableEq, Repr

/-- Outcome of marshalling one JS int across the boundary. -/
inductive ArgOutcome where
  | pass (w : Int)  -- crossed into WASM as the i64 value w
  | rerouteTwin     -- diverted to the exact JS twin (js+wasm)
  | throwRange      -- loud RangeError (edge targets)
  deriving DecidableEq, Repr

/-- The SHIPPED i64 argument/element crossing: `__i64Oob` guards BigInts beyond
    i64 (Numbers are inside i64 whenever `wf` holds — 2^53 < 2^63); an in-range
    value crosses EXACTLY. Models BOTH the scalar and the post-fix
    `__list_to_wasm` element path (rows `i64-arg-oob` / `list-elem-i64-oob`). -/
def i64ArgMarshal (m : BridgeMode) : JsInt → ArgOutcome
  | .num n => .pass n
  | .big n =>
    if n > i64Max ∨ n < i64Min then
      match m with
      | .twins => .rerouteTwin
      | .notwins => .throwRange
    else .pass n

/-- The SHIPPED i64 return crossing (`__i64ToJs`): Number inside the safe range,
    BigInt outside — always the same mathematical integer, always `wf`. -/
def i64RetMarshal (w : Int) : JsInt :=
  if -jsSafeMax ≤ w ∧ w ≤ jsSafeMax then .num w else .big w

/-- Scalar crossing exactness (restated): a `pass` is ALWAYS the exact value AND
    inside i64 — the conversion never wraps what it lets through. -/
theorem i64ArgMarshal_exact (m : BridgeMode) (v : JsInt) (w : Int)
    (hwf : v.wf = true) (h : i64ArgMarshal m v = .pass w) :
    w = v.val ∧ i64Min ≤ w ∧ w ≤ i64Max := by
  cases v with
  | num n =>
    simp only [i64ArgMarshal, ArgOutcome.pass.injEq] at h
    simp only [JsInt.wf, decide_eq_true_eq, jsSafeMax] at hwf
    subst h
    refine ⟨rfl, ?_, ?_⟩ <;> simp only [i64Min, i64Max] <;> omega
  | big n =>
    simp only [i64ArgMarshal] at h
    split at h
    · cases m <;> simp at h
    · rename_i hin
      simp only [ArgOutcome.pass.injEq] at h
      subst h
      simp only [not_or] at hin
      exact ⟨rfl, by omega, by omega⟩

/-- The return normalization is value-preserving and re-establishes `wf`. -/
theorem i64RetMarshal_exact (w : Int) :
    (i64RetMarshal w).val = w ∧ (i64RetMarshal w).wf = true := by
  unfold i64RetMarshal
  split
  · rename_i hin
    refine ⟨rfl, ?_⟩
    simp only [JsInt.wf, decide_eq_true_eq]
    exact hin
  · exact ⟨rfl, rfl⟩

/-- Projection of `i64RetMarshal_exact` (used as a rewrite). -/
theorem i64RetMarshal_val (w : Int) : (i64RetMarshal w).val = w :=
  (i64RetMarshal_exact w).1

/-- Decidable out-of-i64-range test on the JS side (`__i64Oob`'s predicate). -/
def JsInt.oob : JsInt → Bool
  | .num _ => false
  | .big n => decide (n > i64Max ∨ n < i64Min)

/-- An in-range value crosses as EXACTLY itself, in every mode. -/
theorem i64ArgMarshal_pass_of_notOob (m : BridgeMode) (v : JsInt)
    (h : v.oob = false) : i64ArgMarshal m v = .pass v.val := by
  cases v with
  | num n => rfl
  | big n =>
    have h' := of_decide_eq_false h
    simp only [i64ArgMarshal, if_neg h']
    rfl

/-- An out-of-range value ALWAYS diverts — twin in `twins`, loud in `notwins`. -/
theorem i64ArgMarshal_divert_of_oob (v : JsInt) (h : v.oob = true) :
    i64ArgMarshal .twins v = .rerouteTwin ∧
    i64ArgMarshal .notwins v = .throwRange := by
  cases v with
  | num n => simp [JsInt.oob] at h
  | big n =>
    have h' := of_decide_eq_true h
    refine ⟨?_, ?_⟩ <;> simp only [i64ArgMarshal, if_pos h']

/-- The twins-mode scalar crossing never throws (the fault ladder reroutes). -/
theorem i64ArgMarshal_twins_ne_throwRange (v : JsInt) :
    i64ArgMarshal .twins v ≠ .throwRange := by
  cases v with
  | num n => simp [i64ArgMarshal]
  | big n =>
    simp only [i64ArgMarshal]
    split
    · simp
    · simp

/-! ## The WHOLE-LIST i64 crossing (`__list_to_wasm(x, "i64")`, post-fix)

The shipped element loop marshals elements in order; the FIRST out-of-range
element raises `RangeError`, which aborts the WHOLE crossing (twins: the
`__isWasmFault` ladder re-runs the call on the JS twin; notwins: the RangeError
propagates). The loop therefore never delivers a partially-wrapped list to WASM —
the all-or-nothing discipline the pre-fix code violated. -/

/-- Outcome of crossing a whole `list[int]`. -/
inductive ListOutcome where
  | pass (ws : List Int)  -- every element crossed; ws are the i64 values, in order
  | rerouteTwin
  | throwRange
  deriving DecidableEq, Repr

/-- The whole-list crossing: element-ordered, first fault aborts the call. -/
def listI64Cross (m : BridgeMode) : List JsInt → ListOutcome
  | [] => .pass []
  | v :: vs =>
    match i64ArgMarshal m v with
    | .pass w =>
      match listI64Cross m vs with
      | .pass ws => .pass (w :: ws)
      | .rerouteTwin => .rerouteTwin
      | .throwRange => .throwRange
    | .rerouteTwin => .rerouteTwin
    | .throwRange => .throwRange

/-- **∀-over-elements exactness, crisply: a passed list IS the source list.**
    When the whole crossing passes, the crossed list EQUALS `xs.map JsInt.val` —
    same length, same order, every element the exact source integer — and every
    element is inside i64. (List equality subsumes the pointwise `Forall₂`
    reading of main's `listI64Marshal_exact`: length + order + per-element value
    in one equation.) -/
theorem listI64Cross_exact (m : BridgeMode) (xs : List JsInt) (ws : List Int)
    (hwf : ∀ v ∈ xs, v.wf = true)
    (h : listI64Cross m xs = .pass ws) :
    ws = xs.map JsInt.val ∧ ∀ w ∈ ws, i64Min ≤ w ∧ w ≤ i64Max := by
  induction xs generalizing ws with
  | nil =>
    simp only [listI64Cross, ListOutcome.pass.injEq] at h
    subst h
    exact ⟨rfl, by intro w hw; cases hw⟩
  | cons a as ih =>
    cases ha : i64ArgMarshal m a with
    | pass w =>
      cases hs : listI64Cross m as with
      | pass ws' =>
        simp only [listI64Cross, ha, hs, ListOutcome.pass.injEq] at h
        subst h
        obtain ⟨hw, hw1, hw2⟩ := i64ArgMarshal_exact m a w (hwf a (.head _)) ha
        obtain ⟨hws', hbnd⟩ := ih ws' (fun v hv => hwf v (.tail _ hv)) hs
        subst hws'
        refine ⟨by rw [hw]; rfl, ?_⟩
        intro x hx
        cases hx with
        | head => exact ⟨hw1, hw2⟩
        | tail _ hx' => exact hbnd x hx'
      | rerouteTwin => simp [listI64Cross, ha, hs] at h
      | throwRange => simp [listI64Cross, ha, hs] at h
    | rerouteTwin => simp [listI64Cross, ha] at h
    | throwRange => simp [listI64Cross, ha] at h

/-- Return-marshalling every element of a crossed list is the identity on the
    carried integers (helper for the round-trip). -/
theorem retVal_map_id (l : List Int) :
    l.map (fun w => (i64RetMarshal w).val) = l := by
  induction l with
  | nil => rfl
  | cons a as ih => rw [List.map_cons, i64RetMarshal_val, ih]

/-- **List boundary round-trip (the mirror on values).** A `list[int]` that
    crosses in and comes back element-by-element is the SAME list of integers —
    and every element returns in a `wf` representation. This is the JS↔WASM
    round-trip whose per-element violation was the `pick([2**63+7])` bug. -/
theorem listI64_boundary_roundtrip (m : BridgeMode) (xs : List JsInt)
    (ws : List Int) (hwf : ∀ v ∈ xs, v.wf = true)
    (h : listI64Cross m xs = .pass ws) :
    ws.map (fun w => (i64RetMarshal w).val) = xs.map JsInt.val
      ∧ ∀ r ∈ ws.map i64RetMarshal, r.wf = true := by
  obtain ⟨hws, _⟩ := listI64Cross_exact m xs ws hwf h
  subst hws
  refine ⟨retVal_map_id _, ?_⟩
  intro r hr
  rw [List.mem_map] at hr
  obtain ⟨w, _, hw⟩ := hr
  rw [← hw]
  exact (i64RetMarshal_exact w).2

/-- **All-or-nothing: ONE out-of-range element diverts the WHOLE call.** The
    crossing never computes on a half-wrapped list — a mixed list with any oob
    element re-runs entirely on the twin (twins) or throws (notwins). This is the
    partial-crossing class the pre-fix element loop violated. -/
theorem listI64Cross_divertsOnOob (xs : List JsInt) (v : JsInt)
    (hv : v ∈ xs) (hoob : v.oob = true) :
    listI64Cross .twins xs = .rerouteTwin ∧
    listI64Cross .notwins xs = .throwRange := by
  induction xs with
  | nil => cases hv
  | cons a as ih =>
    cases hv with
    | head =>
      obtain ⟨h1, h2⟩ := i64ArgMarshal_divert_of_oob v hoob
      exact ⟨by simp only [listI64Cross, h1], by simp only [listI64Cross, h2]⟩
    | tail _ hv' =>
      obtain ⟨ih1, ih2⟩ := ih hv'
      constructor
      · cases ha : i64ArgMarshal .twins a with
        | pass w => simp only [listI64Cross, ha, ih1]
        | rerouteTwin => simp only [listI64Cross, ha]
        | throwRange => exact absurd ha (i64ArgMarshal_twins_ne_throwRange a)
      · cases ha : i64ArgMarshal .notwins a with
        | pass w => simp only [listI64Cross, ha, ih2]
        | rerouteTwin =>
          -- notwins never reroutes: contradiction from the definition
          exfalso
          cases a with
          | num n => simp [i64ArgMarshal] at ha
          | big n =>
            simp only [i64ArgMarshal] at ha
            split at ha
            · simp at ha
            · simp at ha
        | throwRange => simp only [listI64Cross, ha]

/-- The twins-mode whole-list crossing never throws (fault ladder → twin). -/
theorem listI64Cross_twins_ne_throwRange (xs : List JsInt) :
    listI64Cross .twins xs ≠ .throwRange := by
  induction xs with
  | nil => simp [listI64Cross]
  | cons a as ih =>
    cases ha : i64ArgMarshal .twins a with
    | pass w =>
      cases hs : listI64Cross .twins as with
      | pass ws => simp [listI64Cross, ha, hs]
      | rerouteTwin => simp [listI64Cross, ha, hs]
      | throwRange => exact absurd hs ih
    | rerouteTwin => simp [listI64Cross, ha]
    | throwRange => exact absurd ha (i64ArgMarshal_twins_ne_throwRange a)

/-- **STUB — the PRE-FIX element loop (raw per-element `ToBigInt64`, no guard):
    wraps every element mod 2^64 and always "passes".** This is the shipped
    behavior `1734f82e` fixed (PoC: `pick([2**63+7])`). -/
def listI64Cross_prefixStub (xs : List JsInt) : ListOutcome :=
  .pass (xs.map (fun v => wrapI64 v.val))

/-- **The element guard is load-bearing (the `pick([2**63+7])` bug).** The
    pre-fix loop VIOLATES whole-list exactness at the recorded PoC witness: it
    passes `[wrapI64 (2^63+7)] = [-(2^63)+7] = [-9223372036854775801]` — the
    EXACT value the PoC observed — where the source list is `[2^63+7]`. The
    fixed crossing diverts this witness (see the `#guard` pins below). -/
theorem listI64Cross_prefixStub_fails :
    ¬ (∀ (xs : List JsInt) (ws : List Int),
        (∀ v ∈ xs, v.wf = true) →
        listI64Cross_prefixStub xs = .pass ws →
        ws = xs.map JsInt.val ∧ ∀ w ∈ ws, i64Min ≤ w ∧ w ≤ i64Max) := by
  intro h
  have hbad := h [.big (2 ^ 63 + 7)] [wrapI64 (2 ^ 63 + 7)]
      (by intro v hv
          cases hv with
          | head => rfl
          | tail _ hv' => cases hv')
      rfl
  have h1 : wrapI64 (2 ^ 63 + 7) = -(2 ^ 63) + 7 := by decide
  have h2 := hbad.1
  rw [h1] at h2
  simp only [List.map_cons, List.map_nil, List.cons.injEq] at h2
  exact absurd h2.1 (by decide)

/-! ## The END-TO-END routed-call mirror

A routed unary/n-ary numeric kernel `f(params) = e` called from JS with `args`:

  * **JS lowering** (`jsMirrorCall`): arbitrary-precision compute — `evalPyW`
    over the args' integer values (the JS twin IS this path).
  * **WASM lowering** (`wasmMirrorCall`): the whole boundary — cross the args
    (`listI64Cross`), compute on the EMITTED i64 lowering (`evalW`, consumed
    directly: an emitted-lowering drift falsifies the mirror), `__ovf`-guard the
    result (out-of-range true value → twin/OverflowError, mirroring
    `wasmRunEdge`/`wasmRunJsWasm` §7b), and return-marshal (`__i64ToJs`).

MIRROR EQUIVALENCE (`jsWasmMirror_agree`): every value the WASM lowering
SURFACES equals the JS lowering's value, in a `wf` representation. For the
primary `js+wasm` target the mirror is TOTAL (`jsWasm_mirror_total`): counting
the twin re-run, the routed call is observationally EQUAL to the JS lowering. -/

/-- Outcome of a routed call's WASM attempt, as observed at the JS boundary. -/
inductive CallOutcome where
  | ret (r : JsInt)  -- a value surfaced to JS
  | rerouteTwin      -- diverted: re-run on the exact JS twin (js+wasm)
  | throwRange       -- loud RangeError (edge targets, arg out of i64)
  | throwOverflow    -- loud OverflowError (edge targets, result out of i64)
  deriving DecidableEq, Repr

/-- The WASM lowering of a routed call, whole boundary included. `none` = the
    kernel itself is stuck (unbound variable) — not a boundary outcome. -/
def wasmMirrorCall (m : BridgeMode) (ps : List String) (e : WExp)
    (args : List JsInt) : Option CallOutcome :=
  match listI64Cross m args with
  | .rerouteTwin => some .rerouteTwin
  | .throwRange => some .throwRange
  | .pass ws =>
    match evalPyW e (ps.zip ws) with
    | none => none
    | some v =>
      if -(2 ^ 63) ≤ v ∧ v < 2 ^ 63 then
        (evalW e (ps.zip ws)).map (fun w => CallOutcome.ret (i64RetMarshal w))
      else
        some (match m with | .twins => .rerouteTwin | .notwins => .throwOverflow)

/-- The pure-JS lowering of the same routed call (arbitrary precision). -/
def jsMirrorCall (ps : List String) (e : WExp) (args : List JsInt) : Option Int :=
  evalPyW e (ps.zip (args.map JsInt.val))

/-- **THE MIRROR-EQUIVALENCE THEOREM.** Under the runtime representation
    invariant, EVERY value the WASM lowering surfaces to JS equals the JS
    lowering's value — same mathematical integer, `wf` representation. The proof
    composes the three exactness legs: argument-crossing exactness
    (`listI64Cross_exact`), emitted-compute correctness in range
    (`preservationWasm_inRange`, consumed directly on `evalW`), and return
    exactness (`i64RetMarshal_exact`). A silently wrapped surfaced value —
    either bug class below — is forbidden by this statement. -/
theorem jsWasmMirror_agree (m : BridgeMode) (ps : List String) (e : WExp)
    (args : List JsInt) (r : JsInt)
    (hwf : ∀ v ∈ args, v.wf = true)
    (h : wasmMirrorCall m ps e args = some (.ret r)) :
    jsMirrorCall ps e args = some r.val ∧ r.wf = true := by
  cases hc : listI64Cross m args with
  | rerouteTwin => simp [wasmMirrorCall, hc] at h
  | throwRange => simp [wasmMirrorCall, hc] at h
  | pass ws =>
    obtain ⟨hws, _⟩ := listI64Cross_exact m args ws hwf hc
    subst hws
    simp only [wasmMirrorCall, hc] at h
    cases hv : evalPyW e (ps.zip (args.map JsInt.val)) with
    | none => simp [hv] at h
    | some v =>
      simp only [hv] at h
      split at h
      · rename_i hr
        rw [preservationWasm_inRange e (ps.zip (args.map JsInt.val)) v hv hr.1 hr.2,
            hv] at h
        simp only [Option.map_some, Option.some.injEq, CallOutcome.ret.injEq] at h
        subst h
        exact ⟨by simp only [jsMirrorCall, hv, i64RetMarshal_val],
               (i64RetMarshal_exact v).2⟩
      · cases m <;> simp at h

/-- The twins-mode WASM attempt never throws: args out of range and result
    overflow both reroute to the twin (the `__isWasmFault` ladder). -/
theorem wasmMirrorCall_twins_neverThrows (ps : List String) (e : WExp)
    (args : List JsInt) :
    wasmMirrorCall .twins ps e args ≠ some .throwRange ∧
    wasmMirrorCall .twins ps e args ≠ some .throwOverflow := by
  constructor <;>
  · intro h
    cases hc : listI64Cross .twins args with
    | rerouteTwin => simp [wasmMirrorCall, hc] at h
    | throwRange => exact absurd hc (listI64Cross_twins_ne_throwRange args)
    | pass ws =>
      simp only [wasmMirrorCall, hc] at h
      cases hv : evalPyW e (ps.zip ws) with
      | none => simp [hv] at h
      | some v =>
        simp only [hv] at h
        split at h
        · cases hw : evalW e (ps.zip ws) with
          | none => simp [hw] at h
          | some w => simp [hw] at h
        · simp at h

/-- The primary `js+wasm` routed call, twin re-run included: surface the WASM
    value if the attempt passed, else the twin's (= the JS lowering's) value.
    The throw arms are unreachable in twins mode
    (`wasmMirrorCall_twins_neverThrows`). -/
def jsWasmTwinsRun (ps : List String) (e : WExp) (args : List JsInt) :
    Option Int :=
  match wasmMirrorCall .twins ps e args with
  | some (.ret r) => some r.val
  | some .rerouteTwin => jsMirrorCall ps e args  -- twin re-run = the JS lowering
  | some .throwRange => none
  | some .throwOverflow => none
  | none => none

/-- **TOTAL mirror for the shipped primary target: `js+wasm` ≡ the JS lowering,
    observationally, on EVERY routed call.** Fast path or twin, the surfaced
    integer is exactly the JS lowering's. (The reroute arm is the twin by
    construction — same modeling as §7b `wasmRunJsWasm`; the CONTENT is the
    `.ret` arm via `jsWasmMirror_agree` + the never-throws lemma + the stuck
    case, where crossing exactness forces both sides to agree on `none`.) -/
theorem jsWasm_mirror_total (ps : List String) (e : WExp) (args : List JsInt)
    (hwf : ∀ v ∈ args, v.wf = true) :
    jsWasmTwinsRun ps e args = jsMirrorCall ps e args := by
  unfold jsWasmTwinsRun
  cases ho : wasmMirrorCall .twins ps e args with
  | none =>
    cases hc : listI64Cross .twins args with
    | rerouteTwin => simp [wasmMirrorCall, hc] at ho
    | throwRange => exact absurd hc (listI64Cross_twins_ne_throwRange args)
    | pass ws =>
      obtain ⟨hws, _⟩ := listI64Cross_exact _ args ws hwf hc
      subst hws
      simp only [wasmMirrorCall, hc] at ho
      cases hv : evalPyW e (ps.zip (args.map JsInt.val)) with
      | none => simp only [jsMirrorCall, hv]
      | some v =>
        simp only [hv] at ho
        split at ho
        · cases hw : evalW e (ps.zip (args.map JsInt.val)) with
          | none =>
            rw [preservationWasm, hv] at hw
            simp at hw
          | some w => simp [hw] at ho
        · simp at ho
  | some c =>
    cases c with
    | ret r =>
      have hjs := (jsWasmMirror_agree .twins ps e args r hwf ho).1
      rw [hjs]
    | rerouteTwin => rfl
    | throwRange => exact absurd ho (wasmMirrorCall_twins_neverThrows ps e args).1
    | throwOverflow => exact absurd ho (wasmMirrorCall_twins_neverThrows ps e args).2

/-! ## The bug-verifying stub refutations (guard-deleted worlds) -/

/-- **STUB — the mirror with the PRE-FIX (unguarded) argument crossing**: same
    body as `wasmMirrorCall`, only `listI64Cross` replaced by the wrap-everything
    pre-fix loop. This is the shipped world before `1734f82e`. -/
def wasmMirrorCall_unguardedArgs (ps : List String) (e : WExp)
    (args : List JsInt) : Option CallOutcome :=
  match listI64Cross_prefixStub args with
  | .rerouteTwin => some .rerouteTwin
  | .throwRange => some .throwRange
  | .pass ws =>
    match evalPyW e (ps.zip ws) with
    | none => none
    | some v =>
      if -(2 ^ 63) ≤ v ∧ v < 2 ^ 63 then
        (evalW e (ps.zip ws)).map (fun w => CallOutcome.ret (i64RetMarshal w))
      else some .rerouteTwin

/-- **The argument guard is load-bearing end-to-end (the `pick([2**63+7])`
    bug).** In the guard-deleted world, the identity kernel over
    `[2^63+7]` SURFACES `-(2^63)+7 = -9223372036854775801` — the exact recorded
    PoC value — while the JS lowering gives `2^63+7`. The mirror predicate
    (same as `jsWasmMirror_agree`) is refuted at that witness; the FIXED
    mirror diverts it to the twin (see the `#guard` pins). -/
theorem mirror_unguardedArgs_fails :
    ¬ (∀ (ps : List String) (e : WExp) (args : List JsInt) (r : JsInt),
        (∀ v ∈ args, v.wf = true) →
        wasmMirrorCall_unguardedArgs ps e args = some (.ret r) →
        jsMirrorCall ps e args = some r.val ∧ r.wf = true) := by
  intro h
  have hbad := h ["x"] (.var "x") [.big (2 ^ 63 + 7)] (.big (-(2 ^ 63) + 7))
      (by intro v hv
          cases hv with
          | head => rfl
          | tail _ hv' => cases hv')
      (by decide)
  exact absurd hbad.1 (by decide)

/-- **STUB — the mirror with the `__ovf` guard DELETED** (#358's world): the
    compute leg surfaces the raw i64 result unconditionally. -/
def wasmMirrorCall_unguardedOvf (ps : List String) (e : WExp)
    (args : List JsInt) : Option CallOutcome :=
  match listI64Cross .twins args with
  | .rerouteTwin => some .rerouteTwin
  | .throwRange => some .throwRange
  | .pass ws => (evalW e (ps.zip ws)).map (fun w => CallOutcome.ret (i64RetMarshal w))

/-- **The `__ovf` guard is load-bearing end-to-end (#358).** With the guard
    deleted, `2^62 * 4` SURFACES `0` (the wrapped i64) while the JS lowering
    gives `2^64` — the silent-wrap divergence #358 fixed (overflow-checked ops +
    twin fallback). Refuted on the SAME mirror predicate. -/
theorem mirror_unguardedOvf_fails :
    ¬ (∀ (ps : List String) (e : WExp) (args : List JsInt) (r : JsInt),
        (∀ v ∈ args, v.wf = true) →
        wasmMirrorCall_unguardedOvf ps e args = some (.ret r) →
        jsMirrorCall ps e args = some r.val ∧ r.wf = true) := by
  intro h
  have hbad := h [] (.mul (.lit (2 ^ 62)) (.lit 4)) [] (.num 0)
      (by intro v hv; cases hv) (by decide)
  exact absurd hbad.1 (by decide)

/-! ## Non-vacuity + fixed-behavior pins (executable) -/

-- The mirror hypothesis is satisfiable: a genuine full pass, small and at the
-- i64 edge (a BigInt near the boundary survives the round-trip EXACTLY).
#guard wasmMirrorCall .twins ["x"] (.add (.var "x") (.lit 1)) [.num 41]
    = some (.ret (.num 42))
#guard wasmMirrorCall .twins ["x"] (.var "x") [.big (2 ^ 63 - 2)]
    = some (.ret (.big (2 ^ 63 - 2)))

-- FIXED behavior at the PoC witness: the oob list element diverts the WHOLE
-- call (twin / loud), never a wrapped pass.
#guard wasmMirrorCall .twins ["x"] (.var "x") [.big (2 ^ 63 + 7)] = some .rerouteTwin
#guard wasmMirrorCall .notwins ["x"] (.var "x") [.big (2 ^ 63 + 7)] = some .throwRange
#guard listI64Cross .twins [.num 5, .big (2 ^ 63 + 7)] = .rerouteTwin   -- mixed list: all-or-nothing
#guard listI64Cross .notwins [.num 5, .big (2 ^ 63 + 7)] = .throwRange

-- FIXED behavior at the #358 witness: result overflow reroutes (twins) /
-- fails loud (notwins), never a silent 0.
#guard wasmMirrorCall .twins [] (.mul (.lit (2 ^ 62)) (.lit 4)) [] = some .rerouteTwin
#guard wasmMirrorCall .notwins [] (.mul (.lit (2 ^ 62)) (.lit 4)) [] = some .throwOverflow

-- The guard-deleted worlds reproduce the RECORDED bug values (the PoC's
-- -9223372036854775801 and #358's silent 0) — the discriminating witnesses.
#guard wasmMirrorCall_unguardedArgs ["x"] (.var "x") [.big (2 ^ 63 + 7)]
    = some (.ret (.big (-(2 ^ 63) + 7)))
#guard (-(2 ^ 63) + 7 : Int) = -9223372036854775801
#guard wasmMirrorCall_unguardedOvf [] (.mul (.lit (2 ^ 62)) (.lit 4)) []
    = some (.ret (.num 0))
#guard listI64Cross_prefixStub [.num 5, .big (2 ^ 63 + 7)]
    = .pass [5, -(2 ^ 63) + 7]                       -- the half-wrapped list (pre-fix)

-- The total js+wasm mirror at an overflow witness: fast path diverts, twin
-- surfaces the exact bigint — observationally the JS lowering.
#guard jsWasmTwinsRun [] (.mul (.lit (2 ^ 62)) (.lit 4)) [] = some (2 ^ 64)
#guard jsMirrorCall [] (.mul (.lit (2 ^ 62)) (.lit 4)) [] = some (2 ^ 64)

/-! ## SPOTs — client facts proved THROUGH the mirror theorems (not by eval) -/

/-- SPOT (through `jsWasmMirror_agree`): a surfaced value at the in-range witness
    is pinned to EXACTLY the JS lowering's integer — fails if the mirror is
    weakened to not determine the value. -/
example (r : JsInt)
    (h : wasmMirrorCall .twins ["x"] (.add (.var "x") (.lit 1)) [.num 41]
        = some (.ret r)) :
    jsMirrorCall ["x"] (.add (.var "x") (.lit 1)) [.num 41] = some r.val :=
  (jsWasmMirror_agree .twins _ _ _ r
    (by intro v hv
        cases hv with
        | head => rfl
        | tail _ hv' => cases hv') h).1

/-- SPOT (through `jsWasm_mirror_total`): the squaring kernel on `2^40` (whose
    square `2^80` overflows i64, so the fast path MUST divert) is still
    observationally the JS lowering — the twin absorbs the overflow. -/
example : jsWasmTwinsRun ["x"] (.mul (.var "x") (.var "x")) [.big (2 ^ 40)]
    = jsMirrorCall ["x"] (.mul (.var "x") (.var "x")) [.big (2 ^ 40)] :=
  jsWasm_mirror_total _ _ _
    (by intro v hv
        cases hv with
        | head => rfl
        | tail _ hv' => cases hv')

/-- SPOT (through `listI64_boundary_roundtrip`): a crossed list comes back as
    the same integers — pinned through the theorem, not evaluation. -/
example (ws : List Int)
    (h : listI64Cross .twins [.num 5, .num (-3)] = .pass ws) :
    ws.map (fun w => (i64RetMarshal w).val) = [5, -3] :=
  (listI64_boundary_roundtrip .twins _ ws
    (by intro v hv
        cases hv with
        | head => rfl
        | tail _ hv' =>
          cases hv' with
          | head => rfl
          | tail _ hv'' => cases hv'') h).1

/-! ## B1: an output-column int overflow is surfaced loudly, never wrapped (spine ML L.1)

Statements VERBATIM from `specs/23-09-26-lib-data-engine-spine/LEAN_B1_B2.md` §1.1–§1.3 (the Stage-2-approved
text the wave-2 statement review diffs against); only the wave-2 proof placeholders are replaced by proofs.

**What is modelled.** The data-engine batch entry (requirements R-A2-6/R-A2-8;
`crates/pyths_codegen_wasm/src/engine.rs::batch_entry`) runs the UDF once per row with the emitted
overflow-checked i64 ops (#358: every `add`/`sub`/`mul`/`neg` sets the sticky `__ovf` when its OWN result
leaves i64), reads `__ovf` at the row boundary BEFORE writing the INT64 output slot, and stops at the first
flagged row (status REFUSED_OUTPUT, code 1). `ovfW` carries that per-intermediate flag explicitly: a
final-value-only model would claim `(x*x) - (x*x) + 1 = 1` at `x = 2^40`, which the shipped kernel refuses
(W3; refuted below as `batchIntOut_finalOnly_fails`).

**Provenance (F5).** `ovfW` transliterates the checked ops of `crates/pyths_codegen_wasm/src/emit.rs` and the
row-boundary read of `engine.rs::batch_entry` (`if !fault("engine_ovf_ignore") { … __ovf … }`, engine.rs:3540-3553;
the checked ops: `emit_checked_i64_addsub` / `emit_checked_i64_mul` emit.rs:11566-11640, the `neg` arm emit.rs:10109-10131) at `origin/main`
`d720d0b5`; the folded literal `-9223372036854775808` is ONE `i64.const i64::MIN` (emit.rs:10112-10117; admitted by
`crates/pyths_hir/src/wasm_analysis.rs:5127-5136`), modelled as `.lit (-(2^63))` (W6).

**Shipping binding.** `verification/engine_b1_shipped_binding.py`: every `#guard batchIntOut … = …` pin below
(count pinned) == the real `pyths` engine kernel run through `Series.map(engine=wasm)` == CPython
`engine="python"`; false world: the `engine_ovf_ignore` compiler fault (the row-boundary `__ovf` read skipped,
test-faults `pyths` only) must turn W2/W3/W5 RED with the wrapped values.

**Honest scope (LEAN_B1_B2.md §1.4, verbatim into TRUST.md).** B1 covers the INT64 output column of a `WExp`
kernel (int `lit`/`var`/`neg`/`add`/`sub`/`mul`) only. `//`, `%`, `**`, comparisons and floats are outside the
theorem (covered by the V-A2-8 differential PBT). The int-producing float conversions (`int(<float>)`,
`round(<float>)`, `math.floor/ceil/trunc(<float>)`) are admitted on the engine path (#617) and are outside
`WExp` and outside this theorem: their guarded cell raises CPython's `ValueError` / `OverflowError` for a NaN /
an infinity, and a finite result outside i64 sets the same row-boundary `__ovf` read `batchIntOut` models
(refused `output-int64-overflow`, never wrapped or saturated); that disposition is bound by the shipping
binding's reach rows and the maths sweep, not by this proof (the `.toInt` extension of `WExp` is open). In a
row kernel, `math.floor/ceil/trunc` of an int field is refused (pandas hands a NumPy scalar). An unbound
variable is excluded by `rowsAdmissible` (V-A1-9). Refusing an intermediate excursion whose final value fits
(W3) is the documented value-domain contract of F-SCOPE-1 / #512. -/

def inI64 (v : Int) : Bool := decide (-(2 ^ 63) ≤ v ∧ v < 2 ^ 63)

/-- TARGET: the emitted sticky `__ovf` flag of evaluating `e`, computed on the i64 VALUES the
    emitted code actually holds. Each checked op fires iff its own mathematically exact
    result, from its i64 operands, leaves i64. This transliterates the #358 overflow-checked
    ops in `emit.rs`; the provenance commit + lines are pinned in the wave-2 file header. -/
def ovfW : WExp → Env → Bool
  | .lit n, _ => !inI64 n                       -- an out-of-range literal is refused at emit
  | .var s, env => match env.get s with | some x => !inI64 x | none => false   -- no emitted counterpart (an i64 load is in range); dead under rowsAdmissible (fable r3 NIT14)
  | .neg a, env => ovfW a env || (match evalW a env with | some x => !inI64 (-x) | none => false)
  | .add a b, env => ovfW a env || ovfW b env ||
      (match evalW a env, evalW b env with | some x, some y => !inI64 (x + y) | _, _ => false)
  | .sub a b, env => ovfW a env || ovfW b env ||
      (match evalW a env, evalW b env with | some x, some y => !inI64 (x - y) | _, _ => false)
  | .mul a b, env => ovfW a env || ovfW b env ||
      (match evalW a env, evalW b env with | some x, some y => !inI64 (x * y) | _, _ => false)

/-- REFERENCE: CPython's evaluation of `e` has SOME intermediate (or final) value outside
    i64. This is a property of the Python trace alone, with no target symbols. -/
def ovfPy : WExp → Env → Bool
  | .lit n, _ => !inI64 n
  | .var s, env => match env.get s with | some x => !inI64 x | none => false
  | .neg a, env => ovfPy a env || (match evalPyW a env with | some x => !inI64 (-x) | none => false)
  | .add a b, env => ovfPy a env || ovfPy b env ||
      (match evalPyW a env, evalPyW b env with | some x, some y => !inI64 (x + y) | _, _ => false)
  | .sub a b, env => ovfPy a env || ovfPy b env ||
      (match evalPyW a env, evalPyW b env with | some x, some y => !inI64 (x - y) | _, _ => false)
  | .mul a b, env => ovfPy a env || ovfPy b env ||
      (match evalPyW a env, evalPyW b env with | some x, some y => !inI64 (x * y) | _, _ => false)

/-- A batch output as the host observes it (the OutRecord of R-A2-6, restricted to B1). -/
inductive IntColOut where
  | ok (col : List Int)          -- status OK, INT64 result column
  | refused (row : Nat)          -- status REFUSED_OUTPUT, code 1, the first failing row
  deriving DecidableEq, Repr

/-- TARGET: the emitted batch driver over `rows` (one env per row, UDF body `e`).
    Row order and stop-at-first are the emitted loop's. -/
def batchIntOut (e : WExp) : List Env → Nat → IntColOut
  | [], _ => .ok []
  | env :: rest, i =>
    if ovfW e env then .refused i
    else match evalW e env, batchIntOut e rest (i + 1) with
      | some w, .ok col => .ok (w :: col)
      | _, .refused j => .refused j
      | none, .ok _ => .refused i            -- unbound var: unreachable for admitted kernels (§1.4)

/-- **THE B1 SPEC (reference side only: `evalPyW`, `ovfPy`).** The outcome is EITHER an OK
    column that is EXACTLY CPython's per-row value (the right length; each value in i64,
    which it must be because no overflow happened), OR a refusal at row `i` where (a) every
    earlier row evaluates without any i64 excursion, and (b) row `i`'s CPython trace does
    leave i64. Two-sided: no wrapped value is ever in `ok`, and no spurious refusal and no
    misattributed row are allowed. -/
def B1Spec (e : WExp) (rows : List Env) : IntColOut → Prop
  | .ok col => col.length = rows.length ∧
      ∀ i, i < rows.length → evalPyW e rows[i]! = some col[i]! ∧ ovfPy e rows[i]! = false
  | .refused i => i < rows.length ∧ ovfPy e rows[i]! = true ∧
      ∀ j, j < i → ovfPy e rows[j]! = false

/-- Literal admissibility (fable r2 SF4): every `.lit n` in `e` is in i64. The compiler folds
    the source literal `-9223372036854775808` into ONE constant `i64.const i64::MIN` with no
    `__ovf` (`wasm_analysis.rs:3623`, `emit.rs:6762-6768`), so the model represents it as the
    post-fold `.lit (-(2^63))`, never as `.neg (.lit (2^63))`. Out-of-range literals are refused at
    admission (`wasm_analysis.rs:3574`), so this is exactly the admitted literal domain. -/
def litsInRange : WExp → Bool
  | .lit n => inI64 n | .var _ => true | .neg a => litsInRange a
  | .add a b | .sub a b | .mul a b => litsInRange a && litsInRange b

/-- Admissibility (the precondition): every row binds every free variable of `e` to an
    in-range int. The boundary guarantees this (INT columns are i64, UINT64 ≥ 2^63 refused at
    the load, R-A2-3), and it is exercised by the binding harness. -/
def rowsAdmissible (e : WExp) (rows : List Env) : Prop :=
  ∀ env ∈ rows, (evalPyW e env).isSome ∧ ∀ s x, env.get s = some x → inI64 x = true

/-! ### B1 proofs -/

theorem inI64_iff (v : Int) : inI64 v = true ↔ -(2 ^ 63) ≤ v ∧ v < 2 ^ 63 := by
  simp only [inI64, decide_eq_true_eq]

/-- An in-range value is its own i64 image. -/
theorem wrapI64_of_inI64 {v : Int} (h : inI64 v = true) : wrapI64 v = v :=
  wrapI64_eq_self ((inI64_iff v).1 h).1 ((inI64_iff v).1 h).2

/-- Key lemma (the target flag = the reference excursion): under admissible env, the
    emitted flag fires exactly when the Python trace leaves i64, and when it does not,
    `evalW = evalPyW`. Proved by structural induction on `e`, NOT by `rfl`: the two sides
    are defined over different evaluators (`evalW` vs `evalPyW`). -/
theorem ovfW_iff_ovfPy (e : WExp) (env : Env) (hl : litsInRange e = true)
    (h : ∀ s x, env.get s = some x → inI64 x = true) :
    ovfW e env = ovfPy e env ∧ (ovfPy e env = false → evalW e env = evalPyW e env) := by
  induction e with
  | lit n =>
    simp only [litsInRange] at hl
    exact ⟨rfl, fun _ => by simp only [evalW, evalPyW, wrapI64_of_inI64 hl]⟩
  | var s =>
    refine ⟨rfl, fun _ => ?_⟩
    simp only [evalW, evalPyW]
    cases hg : env.get s with
    | none => rfl
    | some x => simp only [Option.map_some, wrapI64_of_inI64 (h s x hg)]
  | neg a ih =>
    simp only [litsInRange] at hl
    obtain ⟨ih1, ih2⟩ := ih hl
    cases hpa : ovfPy a env with
    | true => simp only [ovfW, ovfPy, ih1, hpa, Bool.true_or, Bool.true_eq_false,
        false_implies, and_self]
    | false =>
      have hev := ih2 hpa
      refine ⟨by simp only [ovfW, ovfPy, ih1, hev], fun hp => ?_⟩
      simp only [ovfPy, hpa, Bool.false_or] at hp
      simp only [evalW, evalPyW, hev]
      cases hx : evalPyW a env with
      | none => rfl
      | some x =>
        rw [hx] at hp
        simp only [Bool.not_eq_false'] at hp
        simp only [Option.map_some, wrapI64_of_inI64 hp]
  | add a b iha ihb =>
    simp only [litsInRange, Bool.and_eq_true] at hl
    obtain ⟨iha1, iha2⟩ := iha hl.1
    obtain ⟨ihb1, ihb2⟩ := ihb hl.2
    cases hpa : ovfPy a env with
    | true => simp only [ovfW, ovfPy, iha1, hpa, Bool.true_or, Bool.true_eq_false,
        false_implies, and_self]
    | false =>
      cases hpb : ovfPy b env with
      | true => simp only [ovfW, ovfPy, iha1, ihb1, hpb, Bool.true_or, Bool.or_true,
          Bool.true_eq_false, false_implies, and_self]
      | false =>
        have hea := iha2 hpa
        have heb := ihb2 hpb
        refine ⟨by simp only [ovfW, ovfPy, iha1, ihb1, hea, heb], fun hp => ?_⟩
        simp only [ovfPy, hpa, hpb, Bool.false_or] at hp
        simp only [evalW, evalPyW, hea, heb]
        cases hx : evalPyW a env with
        | none => rfl
        | some x =>
          cases hy : evalPyW b env with
          | none => rfl
          | some y =>
            rw [hx, hy] at hp
            simp only [Bool.not_eq_false'] at hp
            simp only [wrapI64_of_inI64 hp]
  | sub a b iha ihb =>
    simp only [litsInRange, Bool.and_eq_true] at hl
    obtain ⟨iha1, iha2⟩ := iha hl.1
    obtain ⟨ihb1, ihb2⟩ := ihb hl.2
    cases hpa : ovfPy a env with
    | true => simp only [ovfW, ovfPy, iha1, hpa, Bool.true_or, Bool.true_eq_false,
        false_implies, and_self]
    | false =>
      cases hpb : ovfPy b env with
      | true => simp only [ovfW, ovfPy, iha1, ihb1, hpb, Bool.true_or, Bool.or_true,
          Bool.true_eq_false, false_implies, and_self]
      | false =>
        have hea := iha2 hpa
        have heb := ihb2 hpb
        refine ⟨by simp only [ovfW, ovfPy, iha1, ihb1, hea, heb], fun hp => ?_⟩
        simp only [ovfPy, hpa, hpb, Bool.false_or] at hp
        simp only [evalW, evalPyW, hea, heb]
        cases hx : evalPyW a env with
        | none => rfl
        | some x =>
          cases hy : evalPyW b env with
          | none => rfl
          | some y =>
            rw [hx, hy] at hp
            simp only [Bool.not_eq_false'] at hp
            simp only [wrapI64_of_inI64 hp]
  | mul a b iha ihb =>
    simp only [litsInRange, Bool.and_eq_true] at hl
    obtain ⟨iha1, iha2⟩ := iha hl.1
    obtain ⟨ihb1, ihb2⟩ := ihb hl.2
    cases hpa : ovfPy a env with
    | true => simp only [ovfW, ovfPy, iha1, hpa, Bool.true_or, Bool.true_eq_false,
        false_implies, and_self]
    | false =>
      cases hpb : ovfPy b env with
      | true => simp only [ovfW, ovfPy, iha1, ihb1, hpb, Bool.true_or, Bool.or_true,
          Bool.true_eq_false, false_implies, and_self]
      | false =>
        have hea := iha2 hpa
        have heb := ihb2 hpb
        refine ⟨by simp only [ovfW, ovfPy, iha1, ihb1, hea, heb], fun hp => ?_⟩
        simp only [ovfPy, hpa, hpb, Bool.false_or] at hp
        simp only [evalW, evalPyW, hea, heb]
        cases hx : evalPyW a env with
        | none => rfl
        | some x =>
          cases hy : evalPyW b env with
          | none => rfl
          | some y =>
            rw [hx, hy] at hp
            simp only [Bool.not_eq_false'] at hp
            simp only [wrapI64_of_inI64 hp]

/-- The row index a refusal carries, shifted by one (the driver's `i + 1` recursion). -/
def IntColOut.shift : IntColOut → IntColOut
  | .ok col => .ok col
  | .refused j => .refused (j + 1)

/-- The driver started at `i + 1` is the driver started at `i` with the refusal row shifted. -/
theorem batchIntOut_succ (e : WExp) :
    ∀ (rows : List Env) (i : Nat), batchIntOut e rows (i + 1) = (batchIntOut e rows i).shift
  | [], _ => rfl
  | env :: rest, i => by
    simp only [batchIntOut]
    rw [batchIntOut_succ e rest (i + 1)]
    cases ovfW e env with
    | true => rfl
    | false =>
      simp only [Bool.false_eq_true, if_false]
      cases evalW e env with
      | none => cases batchIntOut e rest (i + 1) <;> rfl
      | some w => cases batchIntOut e rest (i + 1) <;> rfl

/-- **B1 (to prove in wave 2).** -/
-- Proved (spine ML L.1): for every admitted `WExp` kernel and every batch of admissible rows, the emitted
-- batch driver's outcome satisfies the reference-only `B1Spec`: an OK column equal to CPython's values, or a
-- refusal at exactly the first row whose CPython trace leaves i64. ("wave-2 file header" = this section's header.)
theorem batchIntOut_B1 (e : WExp) (rows : List Env) (hl : litsInRange e = true)
    (h : rowsAdmissible e rows) :
    B1Spec e rows (batchIntOut e rows 0) := by
  induction rows with
  | nil => exact ⟨rfl, fun i hi => absurd hi (Nat.not_lt_zero i)⟩
  | cons env rest ih =>
    have hrest : rowsAdmissible e rest := fun env' hm => h env' (List.mem_cons_of_mem _ hm)
    obtain ⟨hsome, hin⟩ := h env (List.mem_cons_self ..)
    obtain ⟨k1, k2⟩ := ovfW_iff_ovfPy e env hl hin
    have ihr := ih hrest
    simp only [batchIntOut]
    rw [batchIntOut_succ, k1]
    cases hov : ovfPy e env with
    | true =>
      exact ⟨by simp, by simpa using hov, fun j hj => absurd hj (Nat.not_lt_zero j)⟩
    | false =>
      simp only [Bool.false_eq_true, if_false]
      obtain ⟨v, hv⟩ := Option.isSome_iff_exists.1 hsome
      rw [k2 hov, hv]
      cases hb : batchIntOut e rest 0 with
      | ok col =>
        rw [hb] at ihr
        obtain ⟨hlen, hall⟩ := ihr
        refine ⟨by simp [hlen], fun i hi => ?_⟩
        cases i with
        | zero => simpa using ⟨hv, hov⟩
        | succ i =>
          simp only [List.length_cons] at hi
          simpa using hall i (by omega)
      | refused j =>
        rw [hb] at ihr
        obtain ⟨hj, hovj, hpre⟩ := ihr
        refine ⟨by simp; omega, by simpa using hovj, fun k hk => ?_⟩
        cases k with
        | zero => simpa using hov
        | succ k => simpa using hpre k (by omega)

/-- UNIQUENESS (anti-vacuity, obligation 3): `B1Spec` pins exactly ONE outcome. -/
theorem B1Spec_unique (e : WExp) (rows : List Env) (o₁ o₂ : IntColOut)
    (h₁ : B1Spec e rows o₁) (h₂ : B1Spec e rows o₂) : o₁ = o₂ := by
  cases o₁ with
  | ok c1 =>
    cases o₂ with
    | ok c2 =>
      obtain ⟨l1, a1⟩ := h₁
      obtain ⟨l2, a2⟩ := h₂
      congr 1
      apply List.ext_getElem (by omega)
      intro i hi1 hi2
      have e1 := (a1 i (by omega)).1
      have e2 := (a2 i (by omega)).1
      rw [e1, Option.some.injEq] at e2
      rwa [getElem!_pos c1 i hi1, getElem!_pos c2 i hi2] at e2
    | refused j =>
      obtain ⟨hj, hovj, _⟩ := h₂
      have := (h₁.2 j hj).2
      rw [hovj] at this
      exact absurd this (by decide)
  | refused i =>
    cases o₂ with
    | ok c2 =>
      obtain ⟨hi, hovi, _⟩ := h₁
      have := (h₂.2 i hi).2
      rw [hovi] at this
      exact absurd this (by decide)
    | refused j =>
      obtain ⟨_, hovi, prei⟩ := h₁
      obtain ⟨_, hovj, prej⟩ := h₂
      congr 1
      rcases Nat.lt_trichotomy i j with hlt | heq | hgt
      · have := prej i hlt
        rw [hovi] at this
        exact absurd this (by decide)
      · exact heq
      · have := prei j hgt
        rw [hovj] at this
        exact absurd this (by decide)

/-! ### Stubs: the SAME predicate refuted for wrong lowerings (stage-5 litmus) -/

/-- Admissibility of a one-row batch binding only `x` (the stub witnesses' shape). -/
theorem rowsAdmissible_x (e : WExp) (n : Int) (hn : inI64 n = true)
    (he : (evalPyW e [("x", n)]).isSome = true) : rowsAdmissible e [[("x", n)]] := by
  intro env hm
  simp only [List.mem_singleton] at hm
  subst hm
  refine ⟨he, fun s x hx => ?_⟩
  simp only [Env.get, List.find?] at hx
  split at hx
  · simp only [Option.map_some, Option.some.injEq] at hx
    exact hx ▸ hn
  · simp at hx

/-- Admissibility of a batch of `x`-only rows. -/
theorem rowsAdmissible_xs (e : WExp) :
    ∀ (ns : List Int), (∀ n ∈ ns, inI64 n = true ∧ (evalPyW e [("x", n)]).isSome = true) →
      rowsAdmissible e (ns.map (fun n => [("x", n)]))
  | [], _ => fun _ hm => absurd hm (List.not_mem_nil)
  | n :: ns, hns => by
    intro env hm
    simp only [List.map_cons, List.mem_cons] at hm
    rcases hm with hm | hm
    · have ⟨h1, h2⟩ := hns n (List.mem_cons_self ..)
      exact rowsAdmissible_x e n h1 h2 env (by simp [hm])
    · exact rowsAdmissible_xs e ns (fun m hm' => hns m (List.mem_cons_of_mem _ hm')) env hm

/-- STUB (the Numba failure at our own boundary): write `evalW` unconditionally and ignore
    `__ovf`, i.e. wrap-on-store (also the M2 `Array[int64]` store path, plan I-1). -/
def batchIntOut_wrapStore (e : WExp) : List Env → Nat → IntColOut
  | [], _ => .ok []
  | env :: rest, i => match evalW e env, batchIntOut_wrapStore e rest (i + 1) with
      | some w, .ok col => .ok (w :: col) | _, o => o

/-- The discriminating witness is `x*x` at `x = 3037000500`: CPython gives
    9223372037000250000 > 2^63−1; the wrapped value is negative. It is refuted on the SAME
    `B1Spec`. -/
theorem batchIntOut_wrapStore_fails :
    ¬ (∀ e rows, litsInRange e = true → rowsAdmissible e rows →
        B1Spec e rows (batchIntOut_wrapStore e rows 0)) := by
  intro h
  have hb := h (.mul (.var "x") (.var "x")) [[("x", 3037000500)]] (by decide)
    (rowsAdmissible_x _ _ (by decide) (by decide))
  have hc : batchIntOut_wrapStore (.mul (.var "x") (.var "x")) [[("x", 3037000500)]] 0
      = .ok [wrapI64 (3037000500 * 3037000500)] := by decide
  rw [hc] at hb
  have := (hb.2 0 (by decide)).2
  exact absurd this (by decide)

/-- STUB (a false-refusal world): refuse whenever the FINAL value is out of range, and
    otherwise write it. This is the idealisation of §1.1, and it is WRONG against the shipped
    flag on `(x*x) - (x*x) + 1` at `x = 2^40`: the final value 1 is in range, CPython's
    trace leaves i64, the shipped kernel refuses, and this stub returns `ok [1]`. The spec
    requires refusal (`ovfPy = true` makes `ok` unsatisfiable), so this stub is refuted too.
    That proves the statement is sensitive to intermediates, not only to the final value. -/
def batchIntOut_finalOnly (e : WExp) : List Env → Nat → IntColOut
  | [], _ => .ok []
  | env :: rest, i => match evalPyW e env with
      | some v => if inI64 v then
          (match batchIntOut_finalOnly e rest (i + 1) with
           | .ok col => .ok (v :: col) | o => o)
        else .refused i
      | none => .refused i
theorem batchIntOut_finalOnly_fails :
    ¬ (∀ e rows, litsInRange e = true → rowsAdmissible e rows →
        B1Spec e rows (batchIntOut_finalOnly e rows 0)) := by
  intro h
  have hb := h (.add (.sub (.mul (.var "x") (.var "x")) (.mul (.var "x") (.var "x"))) (.lit 1))
    [[("x", 2 ^ 40)]] (by decide) (rowsAdmissible_x _ _ (by decide) (by decide))
  have hc : batchIntOut_finalOnly
      (.add (.sub (.mul (.var "x") (.var "x")) (.mul (.var "x") (.var "x"))) (.lit 1))
      [[("x", 2 ^ 40)]] 0 = .ok [1] := by decide
  rw [hc] at hb
  have := (hb.2 0 (by decide)).2
  exact absurd this (by decide)

/-- STUB (misattribution): run the whole batch, then refuse at the LAST flagged row. -/
def batchIntOut_lastRow (e : WExp) (rows : List Env) : IntColOut :=
  match (List.range rows.length).reverse.find? (fun i => ovfW e rows[i]!) with
  | some i => .refused i
  | none => batchIntOut e rows 0

/-- Witness W4: rows [x=2^32, x=2^33] under `x*x`. Both overflow; the spec requires
    `refused 0`, and the stub gives `refused 1`. Refuted on the SAME `B1Spec`. -/
theorem batchIntOut_lastRow_fails :
    ¬ (∀ e rows, litsInRange e = true → rowsAdmissible e rows →
        B1Spec e rows (batchIntOut_lastRow e rows)) := by
  intro h
  have hb := h (.mul (.var "x") (.var "x")) ([2 ^ 32, 2 ^ 33].map (fun n => [("x", n)]))
    (by decide) (rowsAdmissible_xs _ _ (by decide))
  have hc : batchIntOut_lastRow (.mul (.var "x") (.var "x"))
      ([2 ^ 32, 2 ^ 33].map (fun n => [("x", n)])) = .refused 1 := by decide
  rw [hc] at hb
  have := hb.2.2 0 (by decide)
  exact absurd this (by decide)

/-! ### Witness pins (`#guard`; each discriminates the correct driver from a stub). Parsed by
`verification/engine_b1_shipped_binding.py` (one pin per line, `EXPECTED_PINS` pinned there), which replays
every `batchIntOut` pin through the real shipped engine and CPython. Keep the one-line form. -/

#guard batchIntOut (.mul (.var "x") (.var "x")) [[("x", 3)], [("x", 3037000499)]] 0 = .ok [9, 9223372030926249001]
#guard batchIntOut (.mul (.var "x") (.var "x")) [[("x", 3)], [("x", 3037000500)]] 0 = .refused 1
#guard batchIntOut (.add (.sub (.mul (.var "x") (.var "x")) (.mul (.var "x") (.var "x"))) (.lit 1)) [[("x", 1099511627776)]] 0 = .refused 0
#guard batchIntOut (.mul (.var "x") (.var "x")) [[("x", 4294967296)], [("x", 8589934592)]] 0 = .refused 0
#guard batchIntOut (.neg (.var "x")) [[("x", -9223372036854775808)]] 0 = .refused 0
#guard batchIntOut (.mul (.var "x") (.var "y")) [[("x", -1), ("y", -9223372036854775808)]] 0 = .refused 0
#guard batchIntOut (.mul (.var "x") (.var "y")) [[("x", -9223372036854775808), ("y", -1)]] 0 = .refused 0
#guard batchIntOut (.mul (.var "x") (.var "y")) [[("x", 2147483648), ("y", 4294967296)]] 0 = .refused 0
#guard batchIntOut (.lit (-9223372036854775808)) [[("x", 0)]] 0 = .ok [-9223372036854775808]
#guard batchIntOut (.add (.var "x") (.lit (-9223372036854775808))) [[("x", 0)]] 0 = .ok [-9223372036854775808]
-- LITERAL-only intermediate excursions (Codex D2a r1 B1 and its siblings, one per op): the final value fits,
-- an intermediate of the literal arithmetic does not, so B1Spec requires `refused 0`; the last pin is the
-- in-range control (row 0 ok at i64 max, row 1's FINAL value overflows)
#guard batchIntOut (.add (.sub (.add (.lit 9223372036854775807) (.lit 1)) (.lit 9223372036854775807)) (.var "x")) [[("x", 0)]] 0 = .refused 0
#guard batchIntOut (.add (.add (.sub (.lit (-9223372036854775808)) (.lit 1)) (.lit 1)) (.var "x")) [[("x", 0)]] 0 = .refused 0
#guard batchIntOut (.add (.sub (.mul (.lit 4611686018427387904) (.lit 2)) (.lit 4611686018427387904)) (.var "x")) [[("x", 0)]] 0 = .refused 0
#guard batchIntOut (.add (.add (.neg (.lit (-9223372036854775808))) (.lit (-1))) (.var "x")) [[("x", 0)]] 0 = .refused 0
#guard batchIntOut (.add (.add (.sub (.lit 9223372036854775807) (.lit 1)) (.lit 1)) (.var "x")) [[("x", 0)], [("x", 1)]] 0 = .refused 1

-- the stubs at the same witnesses (the discriminating columns of the LEAN_B1_B2.md §1.2 table)
#guard batchIntOut_wrapStore (.mul (.var "x") (.var "x")) [[("x", 3)], [("x", 3037000500)]] 0 = .ok [9, wrapI64 (3037000500 * 3037000500)]
#guard wrapI64 (3037000500 * 3037000500) < 0
#guard batchIntOut_wrapStore (.add (.sub (.mul (.var "x") (.var "x")) (.mul (.var "x") (.var "x"))) (.lit 1)) [[("x", 2 ^ 40)]] 0 = .ok [1]
#guard batchIntOut_finalOnly (.add (.sub (.mul (.var "x") (.var "x")) (.mul (.var "x") (.var "x"))) (.lit 1)) [[("x", 2 ^ 40)]] 0 = .ok [1]
#guard batchIntOut_wrapStore (.neg (.var "x")) [[("x", -(2 ^ 63))]] 0 = .ok [-(2 ^ 63)]
#guard batchIntOut_wrapStore (.mul (.var "x") (.var "y")) [[("x", -1), ("y", -(2 ^ 63))]] 0 = .ok [-(2 ^ 63)]
#guard batchIntOut_lastRow (.mul (.var "x") (.var "x")) [[("x", 2 ^ 32)], [("x", 2 ^ 33)]] = .refused 1
#guard batchIntOut_finalOnly (.mul (.var "x") (.var "x")) [[("x", 2 ^ 32)], [("x", 2 ^ 33)]] 0 = .refused 0

/-! ### SPOTs (client facts proved THROUGH `batchIntOut_B1`, never by `decide` on the model) -/

-- the 3a fact: the batch over [3, 3037000500] is refused at row 1, and NOT an ok column.
example : batchIntOut (.mul (.var "x") (.var "x")) [[("x",3)],[("x",3037000500)]] 0 = .refused 1 := by
  -- via B1Spec_unique + batchIntOut_B1 + the ovfPy facts of the two rows
  refine B1Spec_unique _ _ _ _
    (batchIntOut_B1 _ _ (by decide) (rowsAdmissible_xs _ [3, 3037000500] (by decide))) ?_
  refine ⟨by decide, by decide, fun j hj => ?_⟩
  have : j = 0 := by omega
  subst this
  decide
-- the in-range twin: an OK column whose values are CPython's (derived from B1Spec.ok)
example : ∃ col, batchIntOut (.mul (.var "x") (.var "x")) [[("x",3)],[("x",3037000499)]] 0 = .ok col ∧
    col = [9, 9223372030926249001] := by
  refine ⟨_, B1Spec_unique _ _ _ _
    (batchIntOut_B1 _ _ (by decide) (rowsAdmissible_xs _ [3, 3037000499] (by decide))) ?_, rfl⟩
  refine ⟨rfl, fun i hi => ?_⟩
  rcases i with _ | _ | i
  · decide
  · decide
  · simp only [List.length_cons, List.length_nil] at hi; omega

/-! ## Axiom pins (per-declaration) -/

/-- info: 'JsWasmMirror.i64ArgMarshal_exact' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms i64ArgMarshal_exact

/-- info: 'JsWasmMirror.listI64Cross_exact' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms listI64Cross_exact

/-- info: 'JsWasmMirror.listI64_boundary_roundtrip' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms listI64_boundary_roundtrip

/-- info: 'JsWasmMirror.listI64Cross_divertsOnOob' depends on axioms: [propext] -/
#guard_msgs in
#print axioms listI64Cross_divertsOnOob

/-- info: 'JsWasmMirror.listI64Cross_prefixStub_fails' depends on axioms: [propext] -/
#guard_msgs in
#print axioms listI64Cross_prefixStub_fails

/-- info: 'JsWasmMirror.jsWasmMirror_agree' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in
#print axioms jsWasmMirror_agree

/-- info: 'JsWasmMirror.jsWasm_mirror_total' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in
#print axioms jsWasm_mirror_total

/-- info: 'JsWasmMirror.mirror_unguardedArgs_fails' depends on axioms: [propext] -/
#guard_msgs in
#print axioms mirror_unguardedArgs_fails

/-- info: 'JsWasmMirror.mirror_unguardedOvf_fails' depends on axioms: [propext] -/
#guard_msgs in
#print axioms mirror_unguardedOvf_fails

-- B1 (spine ML L.1): every new declaration carries its own pin
/-- info: 'JsWasmMirror.ovfW_iff_ovfPy' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms ovfW_iff_ovfPy

/-- info: 'JsWasmMirror.batchIntOut_succ' depends on axioms: [propext] -/
#guard_msgs in
#print axioms batchIntOut_succ

/-- info: 'JsWasmMirror.batchIntOut_B1' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms batchIntOut_B1

/-- info: 'JsWasmMirror.B1Spec_unique' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms B1Spec_unique

/-- info: 'JsWasmMirror.batchIntOut_wrapStore_fails' depends on axioms: [propext] -/
#guard_msgs in
#print axioms batchIntOut_wrapStore_fails

/-- info: 'JsWasmMirror.batchIntOut_finalOnly_fails' depends on axioms: [propext] -/
#guard_msgs in
#print axioms batchIntOut_finalOnly_fails

/-- info: 'JsWasmMirror.batchIntOut_lastRow_fails' depends on axioms: [propext] -/
#guard_msgs in
#print axioms batchIntOut_lastRow_fails

/-- info: 'JsWasmMirror.rowsAdmissible_x' depends on axioms: [propext] -/
#guard_msgs in
#print axioms rowsAdmissible_x

/-- info: 'JsWasmMirror.rowsAdmissible_xs' depends on axioms: [propext] -/
#guard_msgs in
#print axioms rowsAdmissible_xs

/-- info: 'JsWasmMirror.wrapI64_of_inI64' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms wrapI64_of_inI64

/-- info: 'JsWasmMirror.inI64_iff' depends on axioms: [propext] -/
#guard_msgs in
#print axioms inI64_iff

end JsWasmMirror
