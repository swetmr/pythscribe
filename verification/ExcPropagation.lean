/-!
# ExcPropagation — A.5 exceptions fold: `try`/`except` propagation (C1∧C3∧C4) + C5 under the SHIPPED
# err_code lowering (PHASE 2: statements locked at round 2, every theorem PROVED)

**Obligation.** `plan/v0.2.10_plan.md` §4 "Lean preservation folds", Exceptions (A.5): extend the
`C1C3C4Outcome` outcome axes (value ∧ error-occurrence ∧ error-KIND) to `try`/`except`
propagation, and the `EffectOrder` C5 axis to "no observable effect after a raise", with the #445
err_code-continuation witnesses as the paired refutations.

**What shipped (the target model's referent) — and the delta vs the plan wording.** The plan says
"throw-at-raise (native Wasm EH) lowering". That is NOT what is on `main`. Merged #515
(`0dbe79a2`, PLAN_445 §2.1–§2.4, requirements D5c option (ii)) keeps **err_code threading**, made
structured:
  * `emit_raise_code` (emit.rs): `global.set __err_code; emit_propagate` — `br` to the innermost
    active try's `$dispatch`, or `sentinel; return` outside every try. A `br` discards the operand
    stack, so nothing after the site runs (no placeholder value, no rest-of-statement).
  * `emit_user_call`: after EVERY user call of a module with the error channel,
    `global.get __err_code; if; emit_propagate; end`. The callee boundary transmits an error ONLY
    as (sentinel value, `__err_code ≠ 0`); this check turns it back into control.
  * `emit_try`: `block $end (block $h_n … block $h_1 (block $dispatch body; br $end) dispatch)`;
    the dispatch is a `br_if` chain on `__err_code ∈ codes_caught_by(name)` (a bare `except` and
    `Exception`/`BaseException` are catch-alls); no match → `emit_propagate` from the PARENT frame
    (an enclosing try's dispatch, never a `return` past it). Handler bodies clear `__err_code`
    first and run with the parent frame.
  * Glue / host settle (`settle_call.js`, spine R-A3-7 / #521 D9): stop → write back → raise. A
    list param is copied back INCLUDING the mutations made before the raise (CPython mutates in
    place), then the status is raised.
  * Frozen (array) kernels keep the BASE (v0.2.9) lowering (`err_propagates = false`), guarded by
    the D5c(iii) refusal + the #445-interim admission guard. This file's headline is about
    `err_propagates = true` functions; the BASE lowering is the refuted `legacyW` world.
Native Wasm EH (`try_table`/`throw`) is spine decision D-10, NOT shipped. PLAN_445 §5: if it
lands it must share ONE raise primitive with this lowering, and these statements (about the
observable host outcome) are lowering-agnostic at the HOST level, so they re-bind unchanged.

**Model.** A WASM-kernel statement fragment: int locals, list params (by reference, written back),
subscript read/store with Python index normalisation (OOB → IndexError), a division cell (÷0 →
ZeroDivisionError; its VALUE is `Int.fdiv` in BOTH evaluators, so every quotient-dependent claim -- control flow and
the ÷0 raise of a quotient-valued divisor included -- is modulo that abstraction: `BOp.div`, §11.3), user calls, `raise`, `if`, `while`, `try`/`except` with tuple and bare
handlers, user exception classes (single inheritance, a program class table). Two INDEPENDENT
evaluators over the same syntax, both fuel-indexed in lock-step:
  * `refS` — CPython: exceptions as a result constructor, `isinstance` over the MRO.
  * `tgtS w` — the shipped lowering transliterated: a global `err`, raise sites that set it and
    branch (`brk`), sentinel-returning calls + the post-call check, the `$dispatch` code match,
    parameterised by a world `w : W` whose knobs are EXACTLY the shipped `cfg(test)` / test-fault
    switches and historical defects (F10: not hard-coded).
Observable effects: the stores into list params (the only effect class a WASM kernel has; no
I/O), traced in program order; the host sees the written-back lists.

Overflow channel (out of scope): `settle_call.js` raises `__ovf` (OverflowError) BEFORE write-back,
unlike the `__err_code` path; it is a loud value-domain refusal, not modelled here.

ROUND 2 (Fable L5 B1+B2): the host decode is now an INDEPENDENT knob (`W.decode`), with the codegen
table and the two host tables as separate literals (§1b); H1/H2/H5'/H6 quantify over both hosts
(`HostArm`); the server arm is the #585 CONTRACT. `serverTodayW` (M16) is the PRE-#585 server (HISTORICAL:
main 226784b48 / `status.py` @ 285e0155; the identifier is SET and kept by the lock), which refutes it; the
server shipped since #585 decodes per the contract (bound by `exc_propagation_shipped_binding.py` rows
`esc-user` / `esc-two`, GREEN on the direct arm; sweep5b). The #445
witnesses behind M4–M7 and `wReraise` are REFUSED on the direct arm today (model-bound only).

STATUS (phase 2, 2026-10-09): the statements were SET at round 2 (Fable L5 review, 0 blockers) and are
LOCKED (text + definition + kernel-term layers, `verification/spec_lock_exc.py`, mirrored in
`EXC_PROPAGATION_STATEMENTS.md` §9); every theorem is PROVED (§6b infrastructure + the lock-step
simulation `sim`; no `sorry`, no `native_decide`); every declaration's axiom footprint is pinned by
`#guard_msgs` (§11) and the whole-tree axiom gate is GREEN on this module. Footprint: NO declaration depends on
`Classical.choice` -- every law is `[propext, Quot.sound]` or `[propext]`; the refutations are `[propext]` or
`[propext, Quot.sound]` (kernel `decide` at the witnesses). Phase 1 pinned 27 laws at `[propext, Classical.choice,
Quot.sound]`; it entered by two routes, both proof plumbing: Lean core's `ReflBEq Nat` resolution (`BEq.rfl` /
`beq_self_eq_true` on `Nat`), purged by the computable high-priority `natReflBEq` instance below, and the core simp
lemmas `Nat.left_eq_add` / `Nat.right_eq_add` (classical in core), reached by `simp` in `posIn_inj` / `enumFrom_find`
/ `builtinNames_find_none`, replaced by explicit `if_pos`/`if_neg` rewrites + `omega`. No statement changed.
Audit / witness table / binding / open questions / lock: `EXC_PROPAGATION_STATEMENTS.md`.

LOCK REVISION 1 (2026-10-31; owner approval `plan/v0.2.10_plan.md` §9 "A4-E decisions", OQ-E1 "Extend the model").
A4-E (commits 70cc7d35, 39d83453) added glue code 10 = `AttributeError`: `exception_code` maps it, `status.py` and the
browser shims carry row 10 unconditionally, and `bridge.rs` emits the `__ERROR_NAMES` row 10 ONLY for a module with a
`str` in an export signature (`has_str_signature`, R-A4-55; every other glue is byte-identical to v0.2.9). The code is
RAISED only by the engine's missing-slot str cells (the typed str checker refuses a user `raise AttributeError`,
`str_subset.rs`), and the raise / handler name is admitted ONLY in a str kernel (`STR_KERNEL_EXCEPTIONS`); no user class
may derive from it (`class_registry` accepts `WASM_BUILTIN_EXCEPTIONS` bases only). The model carries this as ONE
per-module flag `Prog.strMod` (the module kind both shipped predicates key on): `clsOK` admits `.attributeError` iff
`strMod`; the glue table is `glueBuiltinNames strMod` (rows 1..9, plus row 10 iff `strMod`); the server table is
rows 1..10. H1-H6 and H5' now quantify over the module kind, so code 10 is INSIDE the proof on both hosts; the new
refuted world M17 (`glueNoStrRowW`: the pre-A4-E glue on a str module) reports the escaping `AttributeError` as the
`|| 'Exception'` fallback. Outside the proof (stated, not assumed away): (i) that the admission-side predicate
(`str_kernel`) and the glue-side predicate (`has_str_signature`) agree on a module -- in the shipped code the only
code-10 raise site is the engine helper `__pyths_str_attr(v: str, ...)`, whose str parameter makes both true; the
model has one flag, so a module where they disagree is not representable; (ii) the BYTE identity of a scalar module's
glue (R-A4-55) -- the model pins only its TABLE (`glueBuiltinNames false` = rows 1..9); the always-row world
`glueStrRowAlwaysW` is outcome-blind (S5), since no scalar-module kernel raises code 10. The Lean tables are bound to
the shipped sources (`exception_code`, the `bridge.rs` literal incl. its `if str_glue` row, `status.py ERROR_NAMES`)
by the transliteration leg of `exc_propagation_shipped_binding.py` (RED controls: a changed Lean row 10, a bridge row 10
made unconditional); the code-10 host observable on the shipped path is `tests/pythscribe/data_engine/test_a4e_try.py`
/ `test_a4e_cells.py` (the engine's missing-slot cells, pip wasmtime).
-/

namespace ExcPropagation

/-- Axiom hygiene (phase-2 review S1): Lean core resolves `ReflBEq Nat` through the `LawfulBEq`/`DecidableEq`
chain, whose `beq_self_eq_true`/`BEq.rfl` witnesses carry `Classical.choice`. A direct, computable witness (`Nat.beq
n n` reduces to `true` by `decide`) takes priority, so every `==` on a `Nat` code / class id in this module is
axiom-free. It is NOT a SET statement: it changes no theorem type (the kernel lock pins every type) -- only the
trust base of the proofs. The lock's grammar admits exactly this one `instance` line. -/
instance (priority := high) natReflBEq : ReflBEq Nat := ⟨fun {_} => decide_eq_true rfl⟩

/-! ## 1. Exception classes: CPython hierarchy (reference) and the shipped code table (target) -/

inductive Cls where
  | valueError | typeError | indexError | keyError | zeroDivisionError
  | assertionError | runtimeError | overflowError | exception
  | lookupError | arithmeticError
  /-- A4-E code 10 (lock revision 1): raised by the engine's missing-slot str cells; a str-kernel-only name. -/
  | attributeError
  | user (n : Nat)
  deriving DecidableEq, Repr, Inhabited

/-- The program's `class E(B)` table: user class id ↦ declared base. -/
abbrev ClassTable := List (Nat × Cls)

def tblBase (t : ClassTable) (n : Nat) : Option Cls := (t.find? (·.1 == n)).map (·.2)

/-- CPython 3.14 `__bases__` of the builtins the fragment names (`AttributeError.__bases__ == (Exception,)`). -/
def builtinParent : Cls → Option Cls
  | .indexError | .keyError => some .lookupError
  | .zeroDivisionError | .overflowError => some .arithmeticError
  | .exception => none
  | .user _ => none
  | _ => some .exception

def parent (t : ClassTable) : Cls → Option Cls
  | .user n => tblBase t n
  | k => builtinParent k

/-- REFERENCE: `issubclass(k, h)` by walking the (single-inheritance) MRO. -/
def isSubF (t : ClassTable) : Nat → Cls → Cls → Bool
  | 0, k, h => k == h
  | n+1, k, h => k == h || (match parent t k with
      | some p => isSubF t n p h
      | none => false)

def isSub (t : ClassTable) (k h : Cls) : Bool := isSubF t (t.length + 3) k h

/-- REFERENCE handler match: a bare `except` (empty name list) catches every class in the fragment
    (all derive from `Exception`); `except (A, B)` catches if `k` is a subclass of ANY listed name. -/
def refMatches (t : ClassTable) (names : List Cls) (k : Cls) : Bool :=
  names.isEmpty || names.any (isSub t k ·)

/-- The handler / raise names WASM admits (`WASM_BUILTIN_EXCEPTIONS`) — user classes are added
    per program. `LookupError`/`ArithmeticError`/`OverflowError` handlers are refused. -/
def admittedBuiltins : List Cls :=
  [.valueError, .typeError, .indexError, .keyError, .zeroDivisionError, .assertionError,
   .runtimeError, .exception]

/-- A4-E: the raise / handler names a STR kernel admits beyond `admittedBuiltins`
    (`STR_KERNEL_EXCEPTIONS`); every other kernel keeps the builtin set. -/
def strKernelBuiltins : List Cls := [.attributeError]

/-! ### 1b. THREE INDEPENDENT TABLES (round-2 root fix B2)

The raise site and the host decode are DIFFERENT shipped artifacts, so they are DIFFERENT Lean
definitions, each a literal transliteration of its own source — never one derived from the other
(round 1 defined decode as the inverse of the very code the raise used: model-internal, vacuous;
any injective permutation of the code table satisfied H1–H6). The cross-table agreement is then a
THEOREM (`decode_shippedCode`, H5'), refutable by a permuted host table (M15).
  * CODEGEN: `builtinCode` = `pyths_hir::wasm_analysis::exception_code` (it lives in
    crates/pyths_hir/src/wasm_analysis.rs, not pyths_codegen_wasm) + `userCode` = emit.rs Step 5
    (`next_code` = 100, +1 per `class_registry` entry, in registration order).
  * HOST glue: `glueBuiltinNames` = the `__ERROR_NAMES` literal `bridge.rs` emits (1..9) +
    `customNames` = its `for (name, code) in custom_exceptions` rows.
  * HOST server: `serverBuiltinNames` = `pythscribe/runtime/status.py` `ERROR_NAMES` (+ the
    `ERROR_TYPES` name → type map, the identity here) + `customNames` per the #585 CONTRACT.
    The PRE-#585 server (`serverTodayDecode`; historical, main 226784b48) mapped every code ≥ 100 to
    a generic `Exception` — the #585 defect, carried as the refuted world M16 (the identifier keeps
    its SET name; it no longer names the shipped server).
  * 4th copy, NOT modelled (no fragment path reaches it): the browser shim `pythscribe/ffi/
    list_buffer.mjs ERROR_NAMES` + its `exceptionsTable` (codes ≥ 100 → an `Error` named for the
    module's `exceptions` row, with `.pyMro`; fixed with the server by #585). The host copies are pinned value-for-value by
    `tests/pythscribe/test_server_err_code_508.py` (the cross-copy pin); the Lean twin of that pin
    is the `glueBuiltinNames == serverBuiltinNames` guard in §9.
  The ONE place the codegen and the glue genuinely share data is the custom-class map: emit.rs
  builds `custom_exceptions` and hands that SAME map to the bridge (one authority). `customNames`
  transliterates the bridge's enumeration (count up from 100 over registration order), not
  `userCode`, so a numbering drift between the two is still representable.
  * LOCK REVISION 1 (A4-E code 10): `builtinCode` gains `AttributeError => 10`; the glue literal is
    `glueFixedNames` (rows 1..9, unconditional `push_str`) followed by `glueStrRow` (row 10) ONLY under
    the bridge's `if str_glue` (R-A4-55) -- so the glue table is a function of the module kind,
    `glueBuiltinNames strGlue`; the server literal `status.py ERROR_NAMES` carries row 10 for every
    module. The two host tables therefore differ on a scalar module (the 508 pin compares the
    bridge's SOURCE, which carries the row): the Lean twin is `glueBuiltinNames true ==
    serverBuiltinNames` plus `glueBuiltinNames false == serverBuiltinNames.take 9`. -/

/-- CODEGEN: transliteration of `pyths_hir::wasm_analysis::exception_code`. -/
def builtinCode : Cls → Option Nat
  | .valueError => some 1 | .typeError => some 2 | .indexError => some 3 | .keyError => some 4
  | .zeroDivisionError => some 5 | .assertionError => some 6 | .runtimeError => some 7
  | .exception => some 8 | .overflowError => some 9 | .attributeError => some 10 | _ => none

/-- Registration order = source order. The table is stored NEWEST-first (`tblOK` checks a base
    against the REST), so registration order is its reverse. -/
def regOrder (t : ClassTable) : List Nat := (t.map (·.1)).reverse

/-- Position of `n` in a list (the length when absent; admission makes it present). -/
def posIn : List Nat → Nat → Nat
  | [], _ => 0
  | m :: ms, n => if m == n then 0 else posIn ms n + 1

/-- CODEGEN: emit.rs Step 5 — `next_code` starts at 100 and steps once per registered class. -/
def userCode (t : ClassTable) (n : Nat) : Nat := 100 + posIn (regOrder t) n

/-- Shipped code assignment (the raise site's `i32.const`): builtins per `exception_code`, user
    classes per Step 5. -/
def shippedCode (t : ClassTable) : Cls → Nat
  | .user n => userCode t n
  | k => (builtinCode k).getD 0

/-- HOST glue: the unconditional rows of the `__ERROR_NAMES` literal `bridge.rs` emits, pair by pair. -/
def glueFixedNames : List (Nat × Cls) :=
  [(1, .valueError), (2, .typeError), (3, .indexError), (4, .keyError), (5, .zeroDivisionError),
   (6, .assertionError), (7, .runtimeError), (8, .exception), (9, .overflowError)]

/-- HOST glue: the row `bridge.rs` emits under `if str_glue` (A4-E, R-A4-55). -/
def glueStrRow : List (Nat × Cls) := [(10, .attributeError)]

/-- HOST glue: the `__ERROR_NAMES` literal of a module of kind `strGlue` (`has_str_signature`):
    the fixed rows, then row 10 only for a str module. -/
def glueBuiltinNames (strGlue : Bool) : List (Nat × Cls) :=
  glueFixedNames ++ (if strGlue then glueStrRow else [])

/-- HOST server: `status.py` `ERROR_NAMES` (written out again from that file, not copied from the
    glue definitions above — the 508 pin is what says they agree); row 10 for every module. -/
def serverBuiltinNames : List (Nat × Cls) :=
  [(1, .valueError), (2, .typeError), (3, .indexError), (4, .keyError), (5, .zeroDivisionError),
   (6, .assertionError), (7, .runtimeError), (8, .exception), (9, .overflowError),
   (10, .attributeError)]

/-- HOST custom rows: the bridge's `for (name, code) in custom_exceptions` (codes from 100 in
    registration order). -/
def enumFrom : Nat → List Nat → List (Nat × Cls)
  | _, [] => []
  | c, n :: ns => (c, .user n) :: enumFrom (c + 1) ns

def customNames (t : ClassTable) : List (Nat × Cls) := enumFrom 100 (regOrder t)

/-! ### 1c. GENERATED RAISES (#565, lock revision 5)

A raise the COMPILER generates (an out-of-range list index, a zero divisor, ...) no longer sets its class's code: it
sets its site kind's OWN code from THE generated-raise table (`verification/message-table.json` `generated_raises`),
so every host can name CPython's class AND message from the code alone. A user `raise X` keeps X's class code.
  * THE TABLE: `genRaiseRows` (code ↦ CPython class) is GENERATED into the region below by
    `scripts/gen_generated_raises.py` from the same rows that generate the codegen `GenRaise` enum
    (`crates/pyths_hir/src/generated_raises.rs`), the glue / shim `__PY_GENERATED_RAISES` and `status.py`
    `GENERATED_RAISES`; its `--check` fails on a drifted region.
  * CODEGEN sites (`siteCode`, a transliteration of emit.rs): the list-subscript load raises `GenRaise::ListIndex`
    (`emit_index_oob(GenRaise::ListIndex)`, CPython `list_item`), the list store `GenRaise::ListAssignIndex`
    (`list_ass_item`), the division cell `GenRaise::IntTrueDivZero` (`emit_div_cell`'s `DivCell::IntTrueDiv` arm, the
    cell for the model's int operands, CPython `long_true_divide`; the float cells raise `FloatDivZero`, the same
    class).
  * CODEGEN handler match (`codes_caught_by`): a handler for class K also catches every generated code of class K
    (`for site in GenRaise::ALL { if site.class() == name { out.push(site.code()) } }`; CPython matches by class
    only, `PyErr_GivenExceptionMatches`): `genCaughtBy`.
  * HOSTS: the glue `__check_err` and `status.py code_class` look the generated table up FIRST, then the class
    table, then the fallback: `hostTable` = `genRaiseRows ++ (builtin rows ++ custom rows)`. -/

-- <pyths-generated-raises:begin>
-- GENERATED -- do not edit by hand. Source: verification/message-table.json `generated_raises`; generator:
-- scripts/gen_generated_raises.py (`--check` is the drift gate). code -> CPython class of every raise the WASM
-- compiler GENERATES (the codegen `GenRaise` table, the glue / shim `__PY_GENERATED_RAISES` and `status.py`
-- `GENERATED_RAISES` are generated from the same rows).
def genRaiseRows : List (Nat × Cls) :=
  [(32, .zeroDivisionError),
   (33, .zeroDivisionError),
   (34, .zeroDivisionError),
   (35, .indexError),
   (36, .indexError),
   (37, .valueError),
   (38, .overflowError),
   (39, .valueError),
   (40, .zeroDivisionError),
   (41, .valueError),
   (42, .overflowError),
   (43, .overflowError),
   (44, .overflowError),
   (45, .valueError),
   (46, .typeError),
   (47, .valueError),
   (48, .indexError),
   (49, .valueError),
   (50, .valueError),
   (51, .valueError),
   (52, .typeError),
   (53, .typeError),
   (60, .valueError),
   (61, .overflowError),
   (62, .overflowError),
   (63, .indexError),
   (64, .typeError),
   (65, .valueError),
   (66, .typeError),
   (67, .attributeError)]
def genIntDivmodZero : Nat := 32
def genIntTrueDivZero : Nat := 33
def genFloatDivZero : Nat := 34
def genListIndex : Nat := 35
def genListAssignIndex : Nat := 36
def genFloatNanToInt : Nat := 37
def genFloatInfToInt : Nat := 38
def genNegativeShift : Nat := 39
def genZeroNegPow : Nat := 40
def genMathDomain : Nat := 41
def genMathRange : Nat := 42
def genFloatPowOverflow : Nat := 43
def genComplexPowOverflow : Nat := 44
def genRangeStepZero : Nat := 45
def genRangeFloatArg : Nat := 46
def genNpNegIntPow : Nat := 47
def genStrIndex : Nat := 48
def genSubstringNotFound : Nat := 49
def genEmptySeparator : Nat := 50
def genSliceStepZero : Nat := 51
def genFillChar : Nat := 52
def genLenNone : Nat := 53
def genMathValueDomain : Nat := 60
def genNpIntRange : Nat := 61
def genNpFloatStoreRange : Nat := 62
def genArrayIndex : Nat := 63
def genOrdLength : Nat := 64
def genEngineIntParse : Nat := 65
def genEngineMissingType : Nat := 66
def genEngineMissingAttr : Nat := 67
-- <pyths-generated-raises:end>

/-- The model's generated-raise SITES (the fragment's three compiler-generated raises). -/
inductive Site where | listLoad | listStore | div
  deriving DecidableEq, Repr

/-- REFERENCE: the class CPython raises at each site (`list_item` / `list_ass_item`: IndexError; ÷0: ZeroDivisionError). -/
def siteCls : Site → Cls
  | .listLoad => .indexError
  | .listStore => .indexError
  | .div => .zeroDivisionError

/-- CODEGEN: the generated-raise entry each emitter site names (emit.rs; see the section header). -/
def siteCode : Site → Nat
  | .listLoad => genListIndex
  | .listStore => genListAssignIndex
  | .div => genIntTrueDivZero

/-- CODEGEN `codes_caught_by`'s generated leg: the codes of the table rows whose class is the handler's name. -/
def genCaughtBy (g : List (Nat × Cls)) (h : Cls) : List Nat := (g.filter (·.2 == h)).map (·.1)

/-- A host lookup: the first row carrying the code, else the `|| 'Exception'` fallback. -/
def lookupName (tbl : List (Nat × Cls)) (c : Nat) : Cls :=
  ((tbl.find? (·.1 == c)).map (·.2)).getD .exception

/-- The two shipped hosts of a WASM kernel's status. -/
inductive HostArm where | glue | server
  deriving DecidableEq, Repr

/-- The builtin rows of host `a` for a module of kind `s` (str module or not): the glue's depend
    on the kind (R-A4-55), the server's do not. -/
def hostBuiltinNames : HostArm → Bool → List (Nat × Cls)
  | .glue, s => glueBuiltinNames s
  | .server, _ => serverBuiltinNames

/-- The host's code → class table. The server arm is the #585 CONTRACT (user classes named as
    CPython names them, from the module's custom-class map); `serverTodayDecode` is the PRE-#585
    (historical) server's. -/
def hostTable (a : HostArm) (s : Bool) (t : ClassTable) : List (Nat × Cls) :=
  genRaiseRows ++ (hostBuiltinNames a s ++ customNames t)

def hostDecode (a : HostArm) (s : Bool) (t : ClassTable) (c : Nat) : Cls := lookupName (hostTable a s t) c

/-- The PRE-#585 server (HISTORICAL: `status.py raise_status` @ 285e0155, main 226784b48):
    `ERROR_NAMES.get(code)` is `None` for every code ≥ 100 → a generic `Exception`. The #585 defect
    (world M16); the name is SET by the lock and kept, it is not today's shipped server. -/
def serverTodayDecode (_s : Bool) (_t : ClassTable) (c : Nat) : Cls :=
  lookupName (genRaiseRows ++ serverBuiltinNames) c

/-- M15 table: the glue literal with codes 1 and 2 swapped (a transliteration typo). -/
def glueSwappedNames : List (Nat × Cls) :=
  [(1, .typeError), (2, .valueError), (3, .indexError), (4, .keyError), (5, .zeroDivisionError),
   (6, .assertionError), (7, .runtimeError), (8, .exception), (9, .overflowError)]

def glueSwappedDecode (s : Bool) (t : ClassTable) (c : Nat) : Cls :=
  lookupName (genRaiseRows ++ (glueSwappedNames ++ (if s then glueStrRow else []) ++ customNames t)) c

/-- M17 table (A4-E): the PRE-A4-E glue literal (rows 1..9, no row 10) emitted for a STR module --
    the drift where the engine raises code 10 and the host falls back to `|| 'Exception'`. -/
def glueNoStrRowDecode (_s : Bool) (t : ClassTable) (c : Nat) : Cls := hostDecode .glue false t c

/-- S5 table (A4-E): row 10 emitted for EVERY module (R-A4-55 broken on the scalar side). The
    outcome axis cannot see it (no scalar-module kernel raises code 10): `glueStrRowAlways_outcome_blind`;
    the TABLE differs from the shipped scalar glue (`#guard` below) and the glue BYTES are a text gate
    (A4-E), not a claim of this file. -/
def glueStrRowAlwaysDecode (_s : Bool) (t : ClassTable) (c : Nat) : Cls := hostDecode .glue true t c

/-- F-EXC-2 world: `Exception` shared code 7 with `RuntimeError` (the pre-fix table). -/
def sharedCode (t : ClassTable) : Cls → Nat
  | .exception => 7
  | k => shippedCode t k

/-- The shipped `custom_exception_bases` walk: does user class `c`'s chain of USER bases reach `h`
    (the walk stops at the first non-user base, after testing it against `h`). -/
def userChainReachesF (t : ClassTable) : Nat → Cls → Cls → Bool
  | 0, _, _ => false
  | n+1, c, h => match c with
    | .user m => match tblBase t m with
      | some b => b == h || userChainReachesF t n b h
      | none => false
    | _ => false

/-- The code set a handler NAME catches, three ways. `chain` = shipped `codes_caught_by` (own code
    + every user class whose chain reaches the name); `exactOnly` = no subclass walk; `swapped` =
    the `issubclass` argument swap (the name's own code + its ANCESTORS' codes). -/
inductive CaughtMode where | chain | exactOnly | swapped
  deriving DecidableEq, Repr

def ancestorsF (t : ClassTable) : Nat → Cls → List Cls
  | 0, _ => []
  | n+1, k => match parent t k with
    | some p => p :: ancestorsF t n p
    | none => []

def caughtBy (code : ClassTable → Cls → Nat) (mode : CaughtMode) (t : ClassTable) (h : Cls) :
    List Nat :=
  match mode with
  | .chain => code t h ::
      (t.filter (fun e => userChainReachesF t (t.length + 1) (.user e.1) h)).map
        (fun e => code t (.user e.1))
  | .exactOnly => [code t h]
  | .swapped => code t h :: (ancestorsF t (t.length + 3) h).map (code t)

/-! ## 2. Syntax -/

/-- `div` abstracts a #493a division-family RAISE cell (e.g. float `/`, DivCell::is_493_new): ÷0 raises
    ZeroDivisionError through `emit_raise_code` -- THAT is what the cell models. Its VALUE is `Int.fdiv`
    in BOTH evaluators (`binVal` is shared), which is NOT CPython's `/` (`1 / 2` is `0.5`): EVERY component
    of H1/H2/H6 is preserved MODULO this abstraction -- the values returned, stored and written back, and also the
    control flow a quotient decides (exception occurrence and class, whether a store happens, the trace shape:
    `if 1 / 2: raise ValueError` raises in CPython, returns in both evaluators), and the cell's own ÷0 raise when its divisor
    (or reaching it) depends on a quotient (`return 1 / (1 / 2)` raises ZeroDivisionError in both evaluators, CPython
    returns 2.0) (pinned by the `#guard binVal .div 1 2` block in
    §9; EXC_PROPAGATION_STATEMENTS.md §11.3). NOT modelled: an int `//` ÷0 (on the server path a loud
    `WasmTrap` until spine M3 `bbce8ad7`, a `ZeroDivisionError` since; the binding's GATED `ord-int` row). -/
inductive BOp where | add | sub | lt | ne | div
  deriving DecidableEq, Repr

inductive Ex where
  | lit (v : Int)
  | var (x : Nat)
  /-- `xs[i]` on list param `l` -/
  | get (l : Nat) (i : Ex)
  | bin (op : BOp) (a b : Ex)
  /-- call user function `f` (int args; list params are shared by reference via the heap) -/
  | call (f : Nat) (args : List Ex)
  deriving Repr, Inhabited

inductive St where
  | skip
  | assign (x : Nat) (e : Ex)
  /-- `xs[i] = v` on list param `l` -/
  | store (l : Nat) (i v : Ex)
  | raise (k : Cls)
  | seq (s t : St)
  | ite (c : Ex) (s t : St)
  | while (c : Ex) (b : St)
  /-- `try: body` + handlers `except (names): h` (empty names = bare `except`) -/
  | tryE (body : List St) (hs : List (List Cls × St))
  | ret (e : Ex)
  deriving Repr, Inhabited

/-- A kernel module: function bodies (entry = function 0; locals start as the int args) + the
    exception-class table + its KIND: `strMod` = the module has a `str` in an export signature
    (`has_str_signature`, the glue's row-10 switch) and its kernels are str kernels (`str_kernel`,
    the `AttributeError` admission) -- ONE flag for both shipped predicates (header, lock revision 1). -/
structure Prog where
  funs : List St
  tbl : ClassTable
  strMod : Bool
  deriving Repr

def Prog.entry (P : Prog) : St := P.funs.getD 0 .skip

/-! ## 3. Shared value-level helpers -/

/-- Python index normalisation (`-len ≤ i < len`). -/
def pyIdx (len : Nat) (i : Int) : Option Nat :=
  if 0 ≤ i ∧ i < len then some i.toNat
  else if i < 0 ∧ -(len : Int) ≤ i then some (len + i).toNat
  else none

def setLoc (loc : List Int) (x : Nat) (v : Int) : List Int :=
  if x < loc.length then loc.set x v else loc ++ List.replicate (x - loc.length) 0 ++ [v]

def setL (heap : List (List Int)) (l j : Nat) (v : Int) : List (List Int) :=
  heap.set l ((heap.getD l []).set j v)

/-- An observable store event `xs_l[j] := v`. -/
structure Store where
  l : Nat
  j : Nat
  v : Int
  deriving DecidableEq, Repr

/-- `Some v` = value, `none` = ZeroDivisionError. -/
def binVal : BOp → Int → Int → Option Int
  | .add, x, y => some (x + y)
  | .sub, x, y => some (x - y)
  | .lt, x, y => some (if x < y then 1 else 0)
  | .ne, x, y => some (if x ≠ y then 1 else 0)
  | .div, x, y => if y = 0 then none else some (Int.fdiv x y)

/-! ## 4. REFERENCE (CPython) evaluator -/

structure REnv where
  loc : List Int
  heap : List (List Int)
  tr : List Store

inductive RE where | val (v : Int) | exc (k : Cls) | oof
inductive RA where | ok (vs : List Int) | exc (k : Cls) | oof
inductive RS where | norm | ret (v : Int) | exc (k : Cls) | oof

mutual
def refE (P : Prog) : Nat → REnv → Ex → RE × REnv
  | 0, env, _ => (.oof, env)
  | _+1, env, .lit v => (.val v, env)
  | _+1, env, .var x => (.val (env.loc.getD x 0), env)
  | n+1, env, .get l i =>
    match refE P n env i with
    | (.val iv, env) =>
      let xs := env.heap.getD l []
      match pyIdx xs.length iv with
      | some j => (.val (xs.getD j 0), env)
      | none => (.exc .indexError, env)
    | r => r
  | n+1, env, .bin op a b =>
    match refE P n env a with
    | (.val x, env) =>
      match refE P n env b with
      | (.val y, env) =>
        match binVal op x y with
        | some z => (.val z, env)
        | none => (.exc .zeroDivisionError, env)
      | r => r
    | r => r
  | n+1, env, .call f args =>
    match refArgs P n env args with
    | (.ok vs, env) =>
      match refS P n { env with loc := vs } (P.funs.getD f .skip) with
      | (.norm, e) => (.val 0, { e with loc := env.loc })
      | (.ret v, e) => (.val v, { e with loc := env.loc })
      | (.exc k, e) => (.exc k, { e with loc := env.loc })
      | (.oof, e) => (.oof, { e with loc := env.loc })
    | (.exc k, env) => (.exc k, env)
    | (.oof, env) => (.oof, env)

def refArgs (P : Prog) : Nat → REnv → List Ex → RA × REnv
  | 0, env, _ => (.oof, env)
  | _+1, env, [] => (.ok [], env)
  | n+1, env, a :: as =>
    match refE P n env a with
    | (.val v, env) =>
      match refArgs P n env as with
      | (.ok vs, env) => (.ok (v :: vs), env)
      | r => r
    | (.exc k, env) => (.exc k, env)
    | (.oof, env) => (.oof, env)

def refS (P : Prog) : Nat → REnv → St → RS × REnv
  | 0, env, _ => (.oof, env)
  | _+1, env, .skip => (.norm, env)
  | n+1, env, .assign x e =>
    match refE P n env e with
    | (.val v, env) => (.norm, { env with loc := setLoc env.loc x v })
    | (.exc k, env) => (.exc k, env)
    | (.oof, env) => (.oof, env)
  | n+1, env, .store l i v =>
    -- CPython `xs[i] = v`: the value first, then the container (a name), then the index, then
    -- `__setitem__` (bounds check + store).
    match refE P n env v with
    | (.val vv, env) =>
      match refE P n env i with
      | (.val iv, env) =>
        match pyIdx (env.heap.getD l []).length iv with
        | some j => (.norm, { env with heap := setL env.heap l j vv, tr := env.tr ++ [⟨l, j, vv⟩] })
        | none => (.exc .indexError, env)
      | (.exc k, env) => (.exc k, env)
      | (.oof, env) => (.oof, env)
    | (.exc k, env) => (.exc k, env)
    | (.oof, env) => (.oof, env)
  | _+1, env, .raise k => (.exc k, env)
  | n+1, env, .seq s t =>
    match refS P n env s with
    | (.norm, env) => refS P n env t
    | r => r
  | n+1, env, .ite c s t =>
    match refE P n env c with
    | (.val v, env) => if v ≠ 0 then refS P n env s else refS P n env t
    | (.exc k, env) => (.exc k, env)
    | (.oof, env) => (.oof, env)
  | n+1, env, .while c b =>
    match refE P n env c with
    | (.val v, env) =>
      if v = 0 then (.norm, env) else
      match refS P n env b with
      | (.norm, env) => refS P n env (.while c b)
      | r => r
    | (.exc k, env) => (.exc k, env)
    | (.oof, env) => (.oof, env)
  | n+1, env, .tryE body hs =>
    match refBody P n env body with
    | (.exc k, env) => refHandlers P n env hs k
    | r => r
  | n+1, env, .ret e =>
    match refE P n env e with
    | (.val v, env) => (.ret v, env)
    | (.exc k, env) => (.exc k, env)
    | (.oof, env) => (.oof, env)

def refBody (P : Prog) : Nat → REnv → List St → RS × REnv
  | 0, env, _ => (.oof, env)
  | _+1, env, [] => (.norm, env)
  | n+1, env, s :: ss =>
    match refS P n env s with
    | (.norm, env) => refBody P n env ss
    | r => r

/-- First handler whose names catch `k` runs; none → the exception propagates. -/
def refHandlers (P : Prog) : Nat → REnv → List (List Cls × St) → Cls → RS × REnv
  | 0, env, _, _ => (.oof, env)
  | _+1, env, [], k => (.exc k, env)
  | n+1, env, (names, h) :: hs, k =>
    if refMatches P.tbl names k then refS P n env h else refHandlers P n env hs k
end

/-! ## 5. TARGET: the shipped err_code lowering, parameterised by a world `W` -/

inductive StoreOrder where | rhsFirst | targetFirst
  deriving DecidableEq, Repr
inductive Settle where | writeBackThenRaise | raiseBeforeWriteBack
  deriving DecidableEq, Repr

/-- Lowering knobs. Each non-shipped value is a shipped `cfg(test)` mutant, a `--test-fault`, or a
    historical defect (see §7). -/
structure W where
  /-- `emit_user_call`'s post-call `if __err_code { emit_propagate }` (off = POST_CALL_CHECK_OFF /
      test-fault `no_post_call_check`, the v0.2.9 #515 world). -/
  postCallCheck : Bool
  /-- raise site inside a try branches to `$dispatch` (off = RAISE_FALLTHROUGH_IN_TRY: set the code,
      push a placeholder, keep running). Outside every try a raise always returns the sentinel. -/
  stopAtSite : Bool
  /-- a dispatch after each TOP-LEVEL try-body statement (the BASE / frozen `emit_try_legacy`). -/
  perStmtDispatch : Bool
  /-- an unmatched error propagates to the PARENT frame (off = NESTED_TRY_RETURN: `return` past it). -/
  nestedPropagates : Bool
  /-- a matched handler clears `__err_code` before its body. -/
  handlerClears : Bool
  /-- review finding 6: a TUPLE handler treated as a catch-all. -/
  tupleCatchAll : Bool
  /-- the raise site's code (the CODEGEN table). -/
  code : ClassTable → Cls → Nat
  /-- a GENERATED raise site's code (#565: the site kind's own generated-raise entry). -/
  gen : Site → Nat
  /-- the generated-raise rows `codes_caught_by` adds to a handler of their class (#565). -/
  genCaught : List (Nat × Cls)
  /-- the host's code → class decode (a HOST table) for a module of the given kind (`Prog.strMod`):
      an INDEPENDENT knob, never derived from `code` (B2). -/
  decode : Bool → ClassTable → Nat → Cls
  caught : CaughtMode
  /-- `xs[i] = v` evaluation order (`targetFirst` = test-fault `assign_target_before_rhs`, #515 r1). -/
  storeOrder : StoreOrder
  /-- host settle (`raiseBeforeWriteBack` = test-fault `glue_raise_before_write_back` /
      runtime `raise_before_write_back`). -/
  settle : Settle

/-- THE shipped world (`main` @ 285e0155, `err_propagates = true`), glue host. `shippedOn a`
    re-targets the host decode; every other knob is host-independent. -/
def shippedW : W where
  postCallCheck := true
  stopAtSite := true
  perStmtDispatch := false
  nestedPropagates := true
  handlerClears := true
  tupleCatchAll := false
  code := shippedCode
  gen := siteCode
  genCaught := genRaiseRows
  decode := hostDecode .glue
  caught := .chain
  storeOrder := .rhsFirst
  settle := .writeBackThenRaise

/-- The shipped lowering seen through host `a` (the server arm = the #585 contract). -/
def shippedOn (a : HostArm) : W := { shippedW with decode := hostDecode a }

def tgtMatches (w : W) (t : ClassTable) (names : List Cls) (err : Nat) : Bool :=
  names.isEmpty || names.contains .exception ||
  (w.tupleCatchAll && decide (names.length > 1)) ||
  names.any (fun h => (caughtBy w.code w.caught t h).contains err) ||
  names.any (fun h => (genCaughtBy w.genCaught h).contains err)


/-- Target state: the `__err_code` global + the kernel heap + the store trace, each event
    tagged with the value of `__err_code` at the moment of the store (for C5). -/
structure TEnv where
  loc : List Int
  heap : List (List Int)
  tr : List (Store × Nat)
  err : Nat

/-- `brk` = control left the current point by a branch: to the innermost `$dispatch` when a try
    frame is active, else `sentinel; return`. -/
inductive TE where | val (v : Int) | brk | oof
inductive TA where | ok (vs : List Int) | brk | oof
/-- `retS` = a hard `sentinel; return` that bypasses enclosing handlers (NESTED_TRY_RETURN). -/
inductive TS where | norm | ret (v : Int) | brk | retS | oof

/-- `emit_raise_code` as an expression site: set the code, then branch — or, in a try under the
    fallthrough world, push the placeholder `0` and continue. -/
def raiseE (w : W) (inTry : Bool) (env : TEnv) (c : Nat) : TE × TEnv :=
  if w.stopAtSite || !inTry then (.brk, { env with err := c }) else (.val 0, { env with err := c })

def raiseS (w : W) (inTry : Bool) (env : TEnv) (c : Nat) : TS × TEnv :=
  if w.stopAtSite || !inTry then (.brk, { env with err := c }) else (.norm, { env with err := c })

mutual
def tgtE (w : W) (P : Prog) : Nat → Bool → TEnv → Ex → TE × TEnv
  | 0, _, env, _ => (.oof, env)
  | _+1, _, env, .lit v => (.val v, env)
  | _+1, _, env, .var x => (.val (env.loc.getD x 0), env)
  | n+1, inTry, env, .get l i =>
    match tgtE w P n inTry env i with
    | (.val iv, env) =>
      let xs := env.heap.getD l []
      match pyIdx xs.length iv with
      | some j => (.val (xs.getD j 0), env)
      | none => raiseE w inTry env (w.gen .listLoad)
    | r => r
  | n+1, inTry, env, .bin op a b =>
    match tgtE w P n inTry env a with
    | (.val x, env) =>
      match tgtE w P n inTry env b with
      | (.val y, env) =>
        match binVal op x y with
        | some z => (.val z, env)
        | none => raiseE w inTry env (w.gen .div)
      | r => r
    | r => r
  | n+1, inTry, env, .call f args =>
    match tgtArgs w P n inTry env args with
    | (.ok vs, env) =>
      -- the callee runs in its own frame (no try active); it hands back (value | sentinel, err)
      let (r, e) := tgtS w P n false { env with loc := vs } (P.funs.getD f .skip)
      let e := { e with loc := env.loc }
      match r with
      | .oof => (.oof, e)
      | r =>
        let v := match r with
          | .ret v => v
          | _ => 0
        -- `emit_user_call`: the post-call pending-error check
        if w.postCallCheck && e.err != 0 then (.brk, e) else (.val v, e)
    | (.brk, env) => (.brk, env)
    | (.oof, env) => (.oof, env)

def tgtArgs (w : W) (P : Prog) : Nat → Bool → TEnv → List Ex → TA × TEnv
  | 0, _, env, _ => (.oof, env)
  | _+1, _, env, [] => (.ok [], env)
  | n+1, inTry, env, a :: as =>
    match tgtE w P n inTry env a with
    | (.val v, env) =>
      match tgtArgs w P n inTry env as with
      | (.ok vs, env) => (.ok (v :: vs), env)
      | r => r
    | (.brk, env) => (.brk, env)
    | (.oof, env) => (.oof, env)

def tgtS (w : W) (P : Prog) : Nat → Bool → TEnv → St → TS × TEnv
  | 0, _, env, _ => (.oof, env)
  | _+1, _, env, .skip => (.norm, env)
  | n+1, inTry, env, .assign x e =>
    match tgtE w P n inTry env e with
    | (.val v, env) => (.norm, { env with loc := setLoc env.loc x v })
    | (.brk, env) => (.brk, env)
    | (.oof, env) => (.oof, env)
  | n+1, inTry, env, .store l i v =>
    let doStore (env : TEnv) (j : Nat) (vv : Int) : TS × TEnv :=
      (.norm, { env with heap := setL env.heap l j vv, tr := env.tr ++ [(⟨l, j, vv⟩, env.err)] })
    match w.storeOrder with
    | .rhsFirst =>
      match tgtE w P n inTry env v with
      | (.val vv, env) =>
        match tgtE w P n inTry env i with
        | (.val iv, env) =>
          match pyIdx (env.heap.getD l []).length iv with
          | some j => doStore env j vv
          | none => raiseS w inTry env (w.gen .listStore)
        | (.brk, env) => (.brk, env)
        | (.oof, env) => (.oof, env)
      | (.brk, env) => (.brk, env)
      | (.oof, env) => (.oof, env)
    | .targetFirst =>
      match tgtE w P n inTry env i with
      | (.val iv, env) =>
        match pyIdx (env.heap.getD l []).length iv with
        | some j =>
          match tgtE w P n inTry env v with
          | (.val vv, env) => doStore env j vv
          | (.brk, env) => (.brk, env)
          | (.oof, env) => (.oof, env)
        | none => raiseS w inTry env (w.gen .listStore)
      | (.brk, env) => (.brk, env)
      | (.oof, env) => (.oof, env)
  | _+1, inTry, env, .raise k => raiseS w inTry env (w.code P.tbl k)
  | n+1, inTry, env, .seq s t =>
    match tgtS w P n inTry env s with
    | (.norm, env) => tgtS w P n inTry env t
    | r => r
  | n+1, inTry, env, .ite c s t =>
    match tgtE w P n inTry env c with
    | (.val v, env) => if v ≠ 0 then tgtS w P n inTry env s else tgtS w P n inTry env t
    | (.brk, env) => (.brk, env)
    | (.oof, env) => (.oof, env)
  | n+1, inTry, env, .while c b =>
    match tgtE w P n inTry env c with
    | (.val v, env) =>
      if v = 0 then (.norm, env) else
      match tgtS w P n inTry env b with
      | (.norm, env) => tgtS w P n inTry env (.while c b)
      | r => r
    | (.brk, env) => (.brk, env)
    | (.oof, env) => (.oof, env)
  | n+1, inTry, env, .tryE body hs =>
    -- the body runs with THIS try's frame active; `brk` out of it lands on `$dispatch`
    match tgtBody w P n env body with
    | (.brk, env) => tgtDispatch w P n inTry env hs
    | r => r   -- normal exit `br $end` (handlers skipped), `return`, hard return, out of fuel
  | n+1, inTry, env, .ret e =>
    match tgtE w P n inTry env e with
    | (.val v, env) => (.ret v, env)
    | (.brk, env) => (.brk, env)
    | (.oof, env) => (.oof, env)

/-- A try body: its top-level statements in order, each with the try frame active. -/
def tgtBody (w : W) (P : Prog) : Nat → TEnv → List St → TS × TEnv
  | 0, env, _ => (.oof, env)
  | _+1, env, [] => (.norm, env)
  | n+1, env, s :: ss =>
    match tgtS w P n true env s with
    | (.norm, env) =>
      if w.perStmtDispatch && env.err != 0 then (.brk, env) else tgtBody w P n env ss
    | r => r

/-- `$dispatch`: the `br_if` chain on `__err_code`, then the handler body (parent frame), else
    propagate (`brk` from the parent frame) — or, NESTED_TRY_RETURN, a hard return. -/
def tgtDispatch (w : W) (P : Prog) : Nat → Bool → TEnv → List (List Cls × St) → TS × TEnv
  | 0, _, env, _ => (.oof, env)
  | _+1, _, env, [] => if w.nestedPropagates then (.brk, env) else (.retS, env)
  | n+1, inTry, env, (names, h) :: hs =>
    if tgtMatches w P.tbl names env.err then
      tgtS w P n inTry (if w.handlerClears then { env with err := 0 } else env) h
    else tgtDispatch w P n inTry env hs
end

/-! ## 6. Host outcome (the observable result of one exported call) and the predicates -/

inductive Out where | ok (v : Int) | exc (k : Cls) | timeout
  deriving DecidableEq, Repr

/-- What the host observes: the outcome (value / raised class / did-not-finish), the list params
    as the caller sees them after the call, and the kernel's store trace (program order). -/
structure Host where
  out : Out
  heap : List (List Int)
  tr : List Store
  deriving DecidableEq, Repr

def hostRef (P : Prog) (fuel : Nat) (args : List Int) (heap0 : List (List Int)) : Host :=
  match refS P fuel ⟨args, heap0, []⟩ P.entry with
  | (.norm, e) => ⟨.ok 0, e.heap, e.tr⟩
  | (.ret v, e) => ⟨.ok v, e.heap, e.tr⟩
  | (.exc k, e) => ⟨.exc k, e.heap, e.tr⟩
  | (.oof, _) => ⟨.timeout, heap0, []⟩

/-- The kernel run (stale `__err_code` cleared at entry: settle step (entry)). -/
def runTgt (w : W) (P : Prog) (fuel : Nat) (args : List Int) (heap0 : List (List Int)) :
    TS × TEnv :=
  tgtS w P fuel false ⟨args, heap0, [], 0⟩ P.entry

/-- settle: (1) call, (4) write back, THEN raise the status (or, `raiseBeforeWriteBack`, raise
    with the caller's lists untouched). -/
def hostTgt (w : W) (P : Prog) (fuel : Nat) (args : List Int) (heap0 : List (List Int)) : Host :=
  match runTgt w P fuel args heap0 with
  | (.oof, _) => ⟨.timeout, heap0, []⟩
  | (r, e) =>
    let v := match r with
      | .ret v => v
      | _ => 0
    let tr := e.tr.map Prod.fst
    if e.err = 0 then ⟨.ok v, e.heap, tr⟩
    else match w.settle with
      | .writeBackThenRaise => ⟨.exc (w.decode P.strMod P.tbl e.err), e.heap, tr⟩
      | .raiseBeforeWriteBack => ⟨.exc (w.decode P.strMod P.tbl e.err), heap0, tr⟩

/-! ### Admission (the WASM-admitted domain the headline quantifies over) -/

/-- A raise / handler name admitted in a module of kind `s`: the builtin set, the str-kernel-only
    names when `s` (A4-E), or a registered user class. -/
def clsOK (s : Bool) (t : ClassTable) (k : Cls) : Bool :=
  admittedBuiltins.contains k || (s && strKernelBuiltins.contains k) || (match k with
    | .user n => t.any (·.1 == n)
    | _ => false)

/-- `class_registry`: each base is an admitted builtin or an EARLIER user class; ids distinct. -/
def tblOK : ClassTable → Bool
  | [] => true
  | (n, b) :: rest =>
    !(rest.any (·.1 == n)) && tblOK rest &&
    (admittedBuiltins.contains b || (match b with
      | .user m => rest.any (·.1 == m)
      | _ => false))

mutual
def stOK (s : Bool) (t : ClassTable) : St → Bool
  | .skip | .assign _ _ | .store _ _ _ | .ret _ => true
  | .raise k => clsOK s t k
  | .seq a b => stOK s t a && stOK s t b
  | .ite _ a b => stOK s t a && stOK s t b
  | .while _ b => stOK s t b
  | .tryE body hs => stsOK s t body && hsOK s t hs
def stsOK (s : Bool) (t : ClassTable) : List St → Bool
  | [] => true
  | a :: as => stOK s t a && stsOK s t as
def hsOK (s : Bool) (t : ClassTable) : List (List Cls × St) → Bool
  | [] => true
  | (names, h) :: hs => names.all (clsOK s t) && stOK s t h && hsOK s t hs
end

def funsOK (s : Bool) (t : ClassTable) : List St → Bool
  | [] => true
  | f :: fs => stOK s t f && funsOK s t fs

/-- Note: the table is stored newest-first (`tblOK` checks a base against the REST); the
    exception names are admitted against the module's kind (`strMod`). -/
def admitted (P : Prog) : Bool := tblOK P.tbl && funsOK P.strMod P.tbl P.funs

/-- C1∧C3∧C4 at the host: value, error occurrence and error KIND (class) all equal CPython's (`hostRef`),
    MODULO the division abstraction (`BOp.div`, EXC_PROPAGATION_STATEMENTS.md §11.3): the `/` cell's value is
    `Int.fdiv` on both sides, so every component that depends on a quotient -- the value, a branch or loop test, an
    index, a store, a call argument, a divisor (hence whether ÷0 raises) -- is the model's, not CPython's
    (`if 1 / 2: raise ValueError` returns `.ok 0` in both evaluators; `return 1 / (1 / 2)` raises ZeroDivisionError). -/
def OutcomePreserves (w : W) : Prop :=
  ∀ P, admitted P = true → ∀ fuel args heap0,
    (hostTgt w P fuel args heap0).out = (hostRef P fuel args heap0).out

/-- C5 at the host: the store trace (order of observable effects) and the caller-visible lists, MODULO the
    division abstraction (`BOp.div`, §11.3): stored quotients, and whether a store happens or a raise cuts the
    trace when that depends on a quotient, are the model's. -/
def EffectsPreserves (w : W) : Prop :=
  ∀ P, admitted P = true → ∀ fuel args heap0,
    (hostTgt w P fuel args heap0).tr = (hostRef P fuel args heap0).tr ∧
    (hostTgt w P fuel args heap0).heap = (hostRef P fuel args heap0).heap

/-- C5, stated on the lowering ALONE (no reference): no store executes while an error is
    pending (`__err_code ≠ 0`) — "no observable effect after a raise". -/
def NoEffectAfterRaise (w : W) : Prop :=
  ∀ P, admitted P = true → ∀ fuel args heap0,
    ∀ ev ∈ (runTgt w P fuel args heap0).2.tr, ev.2 = 0

/-- The handler-match law: the code dispatch decides exactly CPython's `isinstance`. -/
def MatchFaithful (w : W) : Prop :=
  ∀ s t names k, tblOK t = true → names.all (clsOK s t) = true → clsOK s t k = true →
    tgtMatches w t names (w.code t k) = refMatches t names k

/-- The CROSS-TABLE law (B2): the host's decode of the CODEGEN code is the class that was raised,
    for every class admitted in a module of kind `s` (so code 10 on a str module). `w.code` and
    `w.decode` are independent transliterations, so this is a claim about two shipped tables, not an
    inverse taken by construction. -/
def DecodeFaithful (w : W) : Prop :=
  ∀ s t k, tblOK t = true → clsOK s t k = true → w.decode s t (w.code t k) = k

/-- #565 (lock revision 5), the CODEGEN site law: every generated raise site sets a code of THE generated-raise
    table whose class is the class CPython raises there. -/
def SiteCodes (w : W) : Prop :=
  ∀ site, (w.gen site, siteCls site) ∈ genRaiseRows

/-- #565, the handler-match law for GENERATED codes: for every table row `(c, k)` with `k` admitted, the code
    dispatch on `c` decides exactly CPython's `isinstance` for class `k`. -/
def GenMatchFaithful (w : W) : Prop :=
  ∀ s t names c k, tblOK t = true → names.all (clsOK s t) = true → clsOK s t k = true →
    (c, k) ∈ genRaiseRows → tgtMatches w t names c = refMatches t names k

/-- #565, the CROSS-TABLE law for GENERATED codes: the host's decode of every table row's code is its class, in a
    module of either kind, under every class table (so a user class numbering cannot shadow a generated code). -/
def GenDecodeFaithful (w : W) : Prop :=
  ∀ s t c k, tblOK t = true → (c, k) ∈ genRaiseRows → w.decode s t c = k

/-! ## 6b. Proof infrastructure (phase 2) -- NOT part of the approved statement set

Three layers, each a plain Lean definition or lemma over the §1-§6 vocabulary:
  * `builtinAnc` / `ancOf`: the ancestor chain of a class, by STRUCTURAL recursion on the class table (so
    it is total with no acyclicity argument); `parent_eq_head` / `ancOf_parent` tie it to `parent`, and
    `isSubF_spec` / `userChain_spec` show that the two fuel-indexed walks (`isSub` with `t.length + 3`,
    `codes_caught_by`'s `userChainReachesF` with `t.length + 1`) compute `ancOf` membership because the
    chain's length / user-class count is bounded by the table (`ancOf_length`, `ancOf_countP`).
  * The table lemmas: `shippedCode_injective_aux` (H5), `hostDecode_faithful` (H5', both arms, through
    `enumFrom_find` on the custom rows) and `tgtMatches_shipped` (H4: the `$dispatch` match of the codegen
    code decides `isinstance`).
  * The SIMULATION `sim`: for every fuel, the five mutual target evaluators track the five reference
    evaluators under `RelE`/`RelA`/`RelS` -- a value is a value with no pending code, an exception `k` is a
    `brk` with `shippedCode k` pending, out-of-fuel is out-of-fuel at the same fuel, and the target trace
    is the reference trace tagged 0 after an arbitrary base `tr0`. `hostTgt_out_eq` is its host face. -/

/-! ### Ancestry spec: the ancestor chain of a class, structurally recursive on the table -/

def builtinAnc : Cls → List Cls
  | .indexError | .keyError => [.lookupError, .exception]
  | .zeroDivisionError | .overflowError => [.arithmeticError, .exception]
  | .exception => []
  | .user _ => []
  | _ => [.exception]

def ancOf : ClassTable → Cls → List Cls
  | t, k => match k with
    | .user m => match t with
      | [] => []
      | (n, b) :: rest => if n == m then b :: ancOf rest b else ancOf rest (.user m)
    | k => builtinAnc k

def inDom (t : ClassTable) : Cls → Bool
  | .user m => t.any (·.1 == m)
  | _ => true

def isUserB : Cls → Bool
  | .user _ => true
  | _ => false

theorem beq_comm_cls (a b : Cls) : (a == b) = (b == a) := by
  by_cases h : a = b
  · subst h; rfl
  · rw [beq_eq_false_iff_ne.mpr h, beq_eq_false_iff_ne.mpr (Ne.symm h)]

theorem ancOf_nil_user (m : Nat) : ancOf [] (.user m) = [] := by rw [ancOf]
theorem ancOf_cons_user (n : Nat) (b : Cls) (rest : ClassTable) (m : Nat) :
    ancOf ((n, b) :: rest) (.user m) = if n == m then b :: ancOf rest b else ancOf rest (.user m) := by
  rw [ancOf]
theorem ancOf_builtin (t : ClassTable) (k : Cls) (hk : isUserB k = false) : ancOf t k = builtinAnc k := by
  cases k <;> simp [isUserB] at hk ⊢ <;> simp [ancOf]

theorem builtinAnc_length (k : Cls) : (builtinAnc k).length ≤ 2 := by cases k <;> simp [builtinAnc]

theorem ancOf_length (t : ClassTable) : ∀ k, (ancOf t k).length ≤ t.length + 2 := by
  induction t with
  | nil =>
    intro k
    cases k <;> simp [ancOf, builtinAnc]
  | cons e rest ih =>
    intro k
    obtain ⟨n, b⟩ := e
    cases k
    case user m =>
      rw [ancOf_cons_user]
      split
      · have := ih b; simp; omega
      · have := ih (.user m); simp; omega
    all_goals simp [ancOf, builtinAnc]

theorem builtinAnc_countP (k : Cls) : (builtinAnc k).countP isUserB = 0 := by
  cases k <;> simp [builtinAnc, isUserB]

theorem ancOf_countP (t : ClassTable) : ∀ k, (ancOf t k).countP isUserB ≤ t.length := by
  induction t with
  | nil => intro k; cases k <;> simp [ancOf, builtinAnc, isUserB]
  | cons e rest ih =>
    intro k
    obtain ⟨n, b⟩ := e
    cases k
    case user m =>
      rw [ancOf_cons_user]
      split
      · have := ih b; simp [List.countP_cons]; split <;> omega
      · have := ih (.user m); simp; omega
    all_goals simp [ancOf, builtinAnc_countP]

/-! ### parent ↔ ancOf -/

theorem tblBase_cons (n : Nat) (b : Cls) (rest : ClassTable) (m : Nat) :
    tblBase ((n, b) :: rest) m = if n == m then some b else tblBase rest m := by
  simp only [tblBase, List.find?_cons]
  cases hnm : (n == m) <;> simp

theorem tblOK_cons (n : Nat) (b : Cls) (rest : ClassTable) (ht : tblOK ((n, b) :: rest) = true) :
    rest.any (·.1 == n) = false ∧ tblOK rest = true ∧
    (admittedBuiltins.contains b = true ∨ ∃ m', b = .user m' ∧ ∃ x, (m', x) ∈ rest) := by
  simp only [tblOK, Bool.and_eq_true, Bool.not_eq_eq_eq_not, Bool.not_true, Bool.or_eq_true] at ht
  refine ⟨ht.1.1, ht.1.2, ?_⟩
  rcases ht.2 with h | h
  · exact Or.inl h
  · right
    cases b <;> simp at h
    exact ⟨_, rfl, h⟩

theorem tblBase_user_mem (t : ClassTable) (ht : tblOK t = true) (m m' : Nat)
    (h : tblBase t m = some (.user m')) : t.any (·.1 == m') = true := by
  induction t with
  | nil => simp [tblBase] at h
  | cons e rest ih =>
    obtain ⟨n, b⟩ := e
    obtain ⟨_, hrest, hb⟩ := tblOK_cons n b rest ht
    rw [tblBase_cons] at h
    split at h
    · cases h
      rcases hb with hb | ⟨m'', hm, hb⟩
      · simp [admittedBuiltins] at hb
      · cases hm; simp [List.any_cons, hb]
    · have := ih hrest h
      simp [List.any_cons, this]

theorem parent_eq_head (t : ClassTable) (k : Cls) : parent t k = (ancOf t k).head? := by
  cases k
  case user m =>
    induction t with
    | nil => simp [parent, tblBase, ancOf]
    | cons e rest ih =>
      obtain ⟨n, b⟩ := e
      rw [ancOf_cons_user]
      simp only [parent, tblBase_cons] at ih ⊢
      split <;> simp_all
  all_goals simp [parent, builtinParent, ancOf, builtinAnc]

theorem builtinAnc_cons (k p : Cls) (hk : isUserB k = false) (h : builtinParent k = some p) :
    builtinAnc k = p :: builtinAnc p := by
  cases k <;> simp [builtinParent, isUserB] at h hk <;> subst h <;> simp [builtinAnc]

theorem builtinParent_notUser (k p : Cls) (h : builtinParent k = some p) : isUserB p = false := by
  cases k <;> simp [builtinParent] at h <;> subst h <;> rfl

theorem ancOf_parent (t : ClassTable) (ht : tblOK t = true) (k p : Cls) (h : parent t k = some p) :
    ancOf t k = p :: ancOf t p := by
  cases k
  case user m =>
    simp only [parent] at h
    induction t with
    | nil => simp [tblBase] at h
    | cons e rest ih =>
      obtain ⟨n, b⟩ := e
      obtain ⟨hn, hrest, hb⟩ := tblOK_cons n b rest ht
      rw [ancOf_cons_user]
      rw [tblBase_cons] at h
      by_cases hnm : n = m
      · subst hnm
        simp only [beq_self_eq_true, if_true, Option.some.injEq] at h ⊢
        subst h
        congr 1
        cases b
        case user m' =>
          rw [ancOf_cons_user]
          rcases hb with hb | ⟨m'', hm, hb⟩
          · simp [admittedBuiltins] at hb
          · injection hm with hm
            subst hm
            have : n ≠ m' := by
              intro hc; subst hc
              obtain ⟨x, hx⟩ := hb
              have hn' : ∀ a b, (a, b) ∈ rest → ¬ a = n := by simpa using hn
              exact hn' _ _ hx rfl
            simp [this]
        all_goals simp [ancOf]
      · have hb' : (n == m) = false := beq_eq_false_iff_ne.mpr hnm
        simp only [hb', Bool.false_eq_true, if_false] at h ⊢
        rw [ih hrest h]
        congr 1
        cases p
        case user m' =>
          rw [ancOf_cons_user]
          have hmem := tblBase_user_mem rest hrest m m' h
          have : n ≠ m' := by intro hc; subst hc; simp_all
          simp [this]
        all_goals simp [ancOf]
  all_goals
    simp only [parent] at h
    rw [ancOf_builtin t _ rfl, ancOf_builtin t p (builtinParent_notUser _ _ h), builtinAnc_cons _ _ rfl h]

theorem inDom_parent (t : ClassTable) (ht : tblOK t = true) (k p : Cls) (hk : inDom t k = true)
    (h : parent t k = some p) : inDom t p = true := by
  cases k
  case user m =>
    simp only [parent] at h
    cases p
    case user m' => exact tblBase_user_mem t ht m m' h
    all_goals rfl
  all_goals simp [parent, builtinParent] at h <;> subst h <;> rfl

theorem clsOK_inDom (s : Bool) (t : ClassTable) (k : Cls) (hk : clsOK s t k = true) : inDom t k = true := by
  cases k <;> simp [clsOK, admittedBuiltins, strKernelBuiltins, inDom] at hk ⊢ <;> exact hk

/-- Admission is monotone in the module kind: a scalar module's names are a str module's names. -/
theorem clsOK_mono (s : Bool) (t : ClassTable) (k : Cls) (hk : clsOK s t k = true) : clsOK true t k = true := by
  cases s <;> cases k <;> simp_all [clsOK, admittedBuiltins, strKernelBuiltins]

/-! ### The two fuel-indexed walks compute `ancOf` membership -/

theorem isSubF_spec (t : ClassTable) (ht : tblOK t = true) (h : Cls) :
    ∀ n k, inDom t k = true → (ancOf t k).length ≤ n →
      isSubF t n k h = (k == h || (ancOf t k).contains h) := by
  intro n
  induction n with
  | zero =>
    intro k _ hl
    have : ancOf t k = [] := List.eq_nil_of_length_eq_zero (Nat.le_zero.mp hl)
    simp [isSubF, this]
  | succ n ih =>
    intro k hk hl
    simp only [isSubF]
    rw [parent_eq_head]
    rcases hA : ancOf t k with _ | ⟨p, tl⟩
    · simp
    · have hp : parent t k = some p := by rw [parent_eq_head, hA]; rfl
      have htl : ancOf t p = tl := by
        have := ancOf_parent t ht k p hp
        rw [hA] at this
        exact (List.cons.inj this).2.symm
      have hlen : (ancOf t p).length ≤ n := by rw [htl]; rw [hA] at hl; simp at hl; omega
      simp only [List.head?_cons]
      rw [ih p (inDom_parent t ht k p hk hp) hlen, htl, List.contains_cons, beq_comm_cls p h]

theorem userChain_builtin (t : ClassTable) (c h : Cls) (hc : isUserB c = false) :
    ∀ n, userChainReachesF t n c h = false := by
  intro n
  cases n with
  | zero => rfl
  | succ n => cases c <;> simp [isUserB] at hc ⊢ <;> rfl

theorem builtinAnc_not_contains (s : Bool) (t : ClassTable) (k h : Cls) (hh : clsOK s t h = true)
    (hne : h ≠ .exception) : (builtinAnc k).contains h = false := by
  cases k <;> cases h <;> simp [builtinAnc, clsOK, admittedBuiltins, strKernelBuiltins] at hh hne ⊢

theorem userChain_spec (s : Bool) (t : ClassTable) (ht : tblOK t = true) (h : Cls) (hh : clsOK s t h = true)
    (hne : h ≠ .exception) :
    ∀ n k, inDom t k = true → (ancOf t k).countP isUserB < n →
      userChainReachesF t n k h = (ancOf t k).contains h := by
  intro n
  induction n with
  | zero => intro k _ hl; omega
  | succ n ih =>
    intro k hk hl
    cases k
    case user m =>
      simp only [userChainReachesF]
      have hpar : tblBase t m = (ancOf t (.user m)).head? := parent_eq_head t (.user m)
      rcases hA : ancOf t (.user m) with _ | ⟨b, tl⟩
      · rw [hA] at hpar; simp [hpar]
      · rw [hA] at hpar
        simp only [List.head?_cons] at hpar
        have hp : parent t (.user m) = some b := hpar
        have htl : ancOf t b = tl := by
          have := ancOf_parent t ht _ b hp
          rw [hA] at this
          exact (List.cons.inj this).2.symm
        rw [hpar]
        simp only [List.contains_cons]
        cases b
        case user m' =>
          have hcnt : (ancOf t (.user m')).countP isUserB < n := by
            rw [htl]; rw [hA] at hl; simp [isUserB] at hl; omega
          rw [ih (.user m') (inDom_parent t ht _ _ hk hp) hcnt, htl, beq_comm_cls]
        all_goals
          rw [userChain_builtin t _ h rfl, ← htl, ancOf_builtin t _ rfl, builtinAnc_not_contains s t _ h hh hne,
            Bool.or_false, Bool.or_false, beq_comm_cls]
    all_goals
      rw [userChain_builtin t _ h rfl, ancOf_builtin t _ rfl, builtinAnc_not_contains s t _ h hh hne]

/-! ### H5: the code table is injective on admitted classes -/

theorem posIn_inj (l : List Nat) : ∀ m m', m ∈ l → m' ∈ l → posIn l m = posIn l m' → m = m' := by
  induction l with
  | nil => intro m m' h; simp at h
  | cons x xs ih =>
    intro m m' hm hm' heq
    simp only [posIn] at heq
    by_cases hx : x = m
    · subst hx
      by_cases hx' : x = m'
      · exact hx'
      · rw [if_pos (beq_self_eq_true x), if_neg (by simpa using hx')] at heq; omega
    · by_cases hx' : x = m'
      · subst hx'; rw [if_neg (by simpa using hx), if_pos (beq_self_eq_true x)] at heq; omega
      · rw [if_neg (by simpa using hx), if_neg (by simpa using hx')] at heq
        have hm2 : m ∈ xs := by simp at hm; rcases hm with h | h; exact absurd h.symm hx; exact h
        have hm2' : m' ∈ xs := by simp at hm'; rcases hm' with h | h; exact absurd h.symm hx'; exact h
        exact ih m m' hm2 hm2' (by omega)

theorem clsOK_user_mem (s : Bool) (t : ClassTable) (m : Nat) (h : clsOK s t (.user m) = true) : m ∈ regOrder t := by
  simp [clsOK, admittedBuiltins, strKernelBuiltins] at h
  obtain ⟨x, hx⟩ := h
  simp [regOrder, List.mem_reverse, List.mem_map]
  exact ⟨x, hx⟩

theorem shippedCode_user (t : ClassTable) (m : Nat) : shippedCode t (.user m) = 100 + posIn (regOrder t) m := rfl

theorem shippedCode_builtin_lt (t : ClassTable) (k : Cls) (hk : isUserB k = false) : shippedCode t k < 11 := by
  cases k <;> simp [isUserB] at hk ⊢ <;> simp [shippedCode, builtinCode]

theorem shippedCode_injective_aux (s : Bool) (t : ClassTable) (j k : Cls) (hj : clsOK s t j = true)
    (hk : clsOK s t k = true) (h : shippedCode t j = shippedCode t k) : j = k := by
  cases j <;> cases k
  case user.user m m' =>
    rw [shippedCode_user, shippedCode_user] at h
    have := posIn_inj (regOrder t) m m' (clsOK_user_mem s t m hj) (clsOK_user_mem s t m' hk) (by omega)
    rw [this]
  all_goals first
    | rfl
    | (simp [shippedCode, builtinCode, userCode] at h; done)
    | (simp [shippedCode, builtinCode, userCode] at h; omega)
    | (simp [clsOK, admittedBuiltins, strKernelBuiltins] at hj hk; done)

/-! ### H5': the host decode of the codegen code is the raised class -/

theorem enumFrom_find (l : List Nat) : ∀ c m, m ∈ l →
    (enumFrom c l).find? (·.1 == c + posIn l m) = some (c + posIn l m, .user m) := by
  induction l with
  | nil => intro c m h; simp at h
  | cons x xs ih =>
    intro c m hm
    simp only [enumFrom, posIn]
    by_cases hx : x = m
    · subst hx
      rw [if_pos (beq_self_eq_true x), Nat.add_zero, List.find?_cons_of_pos (by simp)]
    · have hm2 : m ∈ xs := by simp at hm; rcases hm with h | h; exact absurd h.symm hx; exact h
      rw [if_neg (by simpa using hx)]
      rw [List.find?_cons_of_neg (by show ¬ (c == c + (posIn xs m + 1)) = true; simp only [beq_iff_eq]; omega)]
      have := ih (c + 1) m hm2
      rw [show c + (posIn xs m + 1) = c + 1 + posIn xs m by omega]
      exact this

/-- Every builtin row of every host table, on either module kind, carries a code below the user range. -/
theorem hostBuiltinNames_lt (a : HostArm) (s : Bool) : ∀ x ∈ hostBuiltinNames a s, x.1 < 100 := by
  cases a <;> cases s <;> decide

theorem builtinNames_find_none (a : HostArm) (s : Bool) (c : Nat) (hc : 100 ≤ c) :
    (hostBuiltinNames a s).find? (·.1 == c) = none := by
  rw [List.find?_eq_none]
  intro x hx
  have := hostBuiltinNames_lt a s x hx
  intro h
  rw [beq_iff_eq] at h
  omega

theorem hostTable_eq (a : HostArm) (s : Bool) (t : ClassTable) :
    hostTable a s t = genRaiseRows ++ (hostBuiltinNames a s ++ customNames t) := rfl

/-! ### #565 (lock revision 5): the generated-raise table lemmas -/

/-- Every generated code lies in the reserved range 32..99: below the custom-class range, above every class code. -/
theorem genRows_range : ∀ x ∈ genRaiseRows, 32 ≤ x.1 ∧ x.1 < 100 := by decide

/-- The generated codes are distinct (one row per code). -/
theorem genRows_unique : ∀ x ∈ genRaiseRows, ∀ y ∈ genRaiseRows, x.1 = y.1 → x = y := by decide

theorem genRows_find_none (c : Nat) (hc : c < 32 ∨ 100 ≤ c) : genRaiseRows.find? (·.1 == c) = none := by
  rw [List.find?_eq_none]
  intro x hx h
  rw [beq_iff_eq] at h
  have := genRows_range x hx
  omega

theorem genRows_find (c : Nat) (k : Cls) (h : (c, k) ∈ genRaiseRows) :
    genRaiseRows.find? (·.1 == c) = some (c, k) := by
  cases hf : genRaiseRows.find? (·.1 == c) with
  | none =>
    rw [List.find?_eq_none] at hf
    exact absurd (by simp) (hf _ h)
  | some x =>
    have hmem := List.mem_of_find?_eq_some hf
    have hp := List.find?_some hf
    rw [beq_iff_eq] at hp
    rw [genRows_unique x hmem (c, k) h hp]

/-- A class code (builtin 1..10 or user 100+) is never a generated code. -/
theorem shippedCode_out_gen (t : ClassTable) (k : Cls) : shippedCode t k < 32 ∨ 100 ≤ shippedCode t k := by
  cases hu : isUserB k
  · left; have := shippedCode_builtin_lt t k hu; omega
  · right
    obtain ⟨m, rfl⟩ : ∃ m, k = .user m := by
      cases k <;> first | exact ⟨_, rfl⟩ | simp [isUserB] at hu
    rw [shippedCode_user]; omega

theorem siteCode_row : ∀ site, (siteCode site, siteCls site) ∈ genRaiseRows := by
  intro site; cases site <;> decide

theorem clsOK_siteCls (s : Bool) (t : ClassTable) (site : Site) : clsOK s t (siteCls site) = true := by
  cases site <;> rfl

theorem genRow_notUser (c : Nat) (k : Cls) (h : (c, k) ∈ genRaiseRows) : isUserB k = false := by
  cases k <;> first | rfl | (simp [genRaiseRows] at h)

/-- The builtin leg of H5': on either host and either module kind, the row of an admitted builtin's
    codegen code names that builtin (for `.attributeError` the admission forces `s = true`, and the
    glue row 10 is there exactly then). -/
theorem hostBuiltin_lookup (a : HostArm) (s : Bool) (t : ClassTable) (k : Cls) (hk : clsOK s t k = true)
    (hu : isUserB k = false) :
    (hostBuiltinNames a s).find? (·.1 == shippedCode t k) = some (shippedCode t k, k) := by
  cases a <;> cases s <;> cases k <;> first
    | (simp [shippedCode, builtinCode, hostBuiltinNames, glueBuiltinNames, glueFixedNames, glueStrRow,
        serverBuiltinNames]; done)
    | (simp [clsOK, admittedBuiltins, strKernelBuiltins] at hk; done)
    | (simp [isUserB] at hu; done)

theorem hostDecode_faithful : ∀ a : HostArm, DecodeFaithful (shippedOn a) := by
  intro a s t k ht hk
  show hostDecode a s t (shippedCode t k) = k
  rw [hostDecode, hostTable_eq, lookupName, List.find?_append,
    genRows_find_none _ (shippedCode_out_gen t k), Option.none_or, List.find?_append]
  cases hu : isUserB k
  · rw [hostBuiltin_lookup a s t k hk hu]
    rfl
  · obtain ⟨m, rfl⟩ : ∃ m, k = .user m := by
      cases k <;> first | exact ⟨_, rfl⟩ | simp [isUserB] at hu
    rw [shippedCode_user, builtinNames_find_none a s _ (by omega), Option.none_or, customNames,
      enumFrom_find (regOrder t) 100 m (clsOK_user_mem s t m hk)]
    rfl

/-- #565 H5'': on both hosts the decode of every generated row's code is its class (the generated rows come
    first in both host lookups). -/
theorem hostDecode_gen : ∀ a : HostArm, GenDecodeFaithful (shippedOn a) := by
  intro a s t c k _ hck
  show hostDecode a s t c = k
  rw [hostDecode, hostTable_eq, lookupName, List.find?_append, genRows_find c k hck]
  rfl

/-! ### H4: the per-handler law and `MatchFaithful` -/

theorem clsOK_user_cons (s : Bool) (n : Nat) (b : Cls) (rest : ClassTable) (m : Nat) (hnm : n ≠ m)
    (h : clsOK s ((n, b) :: rest) (.user m) = true) : clsOK s rest (.user m) = true := by
  simpa [clsOK, admittedBuiltins, strKernelBuiltins, List.any_cons, beq_eq_false_iff_ne.mpr hnm] using h

theorem isSub_spec (s : Bool) (t : ClassTable) (ht : tblOK t = true) (k h : Cls) (hk : clsOK s t k = true) :
    isSub t k h = (k == h || (ancOf t k).contains h) := by
  unfold isSub
  exact isSubF_spec t ht h _ k (clsOK_inDom s t k hk) (by have := ancOf_length t k; omega)

theorem exception_mem_ancOf (s : Bool) (t : ClassTable) (ht : tblOK t = true) :
    ∀ k, clsOK s t k = true → k = .exception ∨ Cls.exception ∈ ancOf t k := by
  induction t with
  | nil =>
    intro k hk
    cases k <;> simp [clsOK, admittedBuiltins, strKernelBuiltins] at hk <;> simp [ancOf, builtinAnc]
  | cons e rest ih =>
    intro k hk
    obtain ⟨n, b⟩ := e
    obtain ⟨hn, hrest, hb⟩ := tblOK_cons n b rest ht
    cases k
    case user m =>
      right
      rw [ancOf_cons_user]
      by_cases hnm : n = m
      · subst hnm
        simp only [beq_self_eq_true, if_true]
        rcases hb with hb | ⟨m', hm, hb⟩
        · cases b <;> simp [admittedBuiltins] at hb <;> simp [ancOf, builtinAnc]
        · subst hm
          have hok : clsOK s rest (.user m') = true := by
            simp [clsOK, admittedBuiltins, strKernelBuiltins]; exact hb
          rcases ih hrest (.user m') hok with h | h
          · cases h
          · simp [h]
      · simp only [beq_eq_false_iff_ne.mpr hnm, Bool.false_eq_true, if_false]
        have hok : clsOK s rest (.user m) = true := clsOK_user_cons s n b rest m hnm hk
        rcases ih hrest (.user m) hok with h | h
        · cases h
        · exact h
    all_goals (simp [clsOK, admittedBuiltins, strKernelBuiltins] at hk <;> simp [ancOf, builtinAnc])

theorem isSub_exception (s : Bool) (t : ClassTable) (ht : tblOK t = true) (k : Cls) (hk : clsOK s t k = true) :
    isSub t k .exception = true := by
  rw [isSub_spec s t ht k _ hk]
  rcases exception_mem_ancOf s t ht k hk with h | h
  · subst h; simp
  · simp [h]

theorem caughtBy_chain_spec (s : Bool) (t : ClassTable) (ht : tblOK t = true) (h k : Cls) (hh : clsOK s t h = true)
    (hk : clsOK s t k = true) (hne : h ≠ .exception) :
    (caughtBy shippedCode .chain t h).contains (shippedCode t k) = isSub t k h := by
  rw [isSub_spec s t ht k h hk, Bool.eq_iff_iff]
  simp only [caughtBy, List.contains_cons, Bool.or_eq_true, beq_iff_eq, List.contains_iff_mem, List.mem_map,
    List.mem_filter]
  constructor
  · rintro (hc | ⟨e, ⟨he, hreach⟩, hc⟩)
    · left; exact shippedCode_injective_aux s t k h hk hh hc
    · right
      have hok : clsOK s t (.user e.1) = true := by
        simp [clsOK, admittedBuiltins, strKernelBuiltins]; exact ⟨e.2, he⟩
      have hke := shippedCode_injective_aux s t k (.user e.1) hk hok hc.symm
      subst hke
      have := userChain_spec s t ht h hh hne (t.length + 1) (.user e.1) (clsOK_inDom s t _ hok)
        (by have := ancOf_countP t (.user e.1); omega)
      rw [this] at hreach
      exact List.contains_iff_mem.mp hreach
  · rintro (hkh | hmem)
    · left; rw [hkh]
    · right
      cases k
      case user m =>
        have hm : ∃ x, (m, x) ∈ t := by simpa [clsOK, admittedBuiltins, strKernelBuiltins] using hk
        obtain ⟨x, hx⟩ := hm
        refine ⟨(m, x), ⟨hx, ?_⟩, rfl⟩
        rw [userChain_spec s t ht h hh hne (t.length + 1) (.user m) (clsOK_inDom s t _ hk)
          (by have := ancOf_countP t (.user m); omega)]
        exact List.contains_iff_mem.mpr hmem
      all_goals
        exfalso
        rw [ancOf_builtin t _ rfl, ← List.contains_iff_mem, builtinAnc_not_contains s t _ h hh hne] at hmem
        exact Bool.false_ne_true hmem

theorem genCaughtBy_mem (g : List (Nat × Cls)) (h : Cls) (c : Nat) :
    c ∈ genCaughtBy g h ↔ (c, h) ∈ g := by
  simp only [genCaughtBy, List.mem_map, List.mem_filter, beq_iff_eq]
  constructor
  · rintro ⟨⟨a, b⟩, ⟨hx, hxh⟩, rfl⟩
    simp only at hxh
    subst hxh
    exact hx
  · intro hm
    exact ⟨(c, h), ⟨hm, rfl⟩, rfl⟩

theorem genAny_false (names : List Cls) (c : Nat) (hc : c < 32 ∨ 100 ≤ c) :
    names.any (fun h => (genCaughtBy genRaiseRows h).contains c) = false := by
  rw [List.any_eq_false]
  intro h _ hh
  rw [List.contains_iff_mem, genCaughtBy_mem] at hh
  have := genRows_range _ hh
  simp only at this
  omega

theorem caughtBy_chain_not_gen (t : ClassTable) (h : Cls) (c : Nat) (hc : 32 ≤ c ∧ c < 100) :
    (caughtBy shippedCode .chain t h).contains c = false := by
  rw [Bool.eq_false_iff]
  intro hm
  simp only [caughtBy, List.contains_cons, Bool.or_eq_true, beq_iff_eq, List.contains_iff_mem, List.mem_map,
    List.mem_filter] at hm
  rcases hm with hm | ⟨e, _, he⟩
  · have := shippedCode_out_gen t h; omega
  · have := shippedCode_out_gen t (.user e.1); omega

theorem tgtMatches_shipped (w : W) (hc : w.code = shippedCode) (hm : w.caught = .chain)
    (htup : w.tupleCatchAll = false) (hg : w.genCaught = genRaiseRows) (s : Bool) (t : ClassTable) (names : List Cls) (k : Cls) (ht : tblOK t = true)
    (hn : names.all (clsOK s t) = true) (hk : clsOK s t k = true) :
    tgtMatches w t names (shippedCode t k) = refMatches t names k := by
  unfold tgtMatches refMatches
  rw [hc, hm, htup, hg, genAny_false names _ (shippedCode_out_gen t k)]
  simp only [Bool.false_and, Bool.or_false]
  rw [Bool.eq_iff_iff]
  simp only [Bool.or_eq_true, List.any_eq_true, List.contains_iff_mem, List.all_eq_true] at hn ⊢
  constructor
  · rintro ((he | hex) | ⟨h, hmem, hcaught⟩)
    · exact Or.inl he
    · right; exact ⟨.exception, hex, isSub_exception s t ht k hk⟩
    · right
      refine ⟨h, hmem, ?_⟩
      by_cases hhe : h = .exception
      · subst hhe; exact isSub_exception s t ht k hk
      · rw [← caughtBy_chain_spec s t ht h k (hn h hmem) hk hhe]
        exact List.contains_iff_mem.mpr hcaught
  · rintro (he | ⟨h, hmem, hsub⟩)
    · exact Or.inl (Or.inl he)
    · by_cases hhe : h = .exception
      · subst hhe; exact Or.inl (Or.inr hmem)
      · right
        refine ⟨h, hmem, ?_⟩
        rw [← List.contains_iff_mem, caughtBy_chain_spec s t ht h k (hn h hmem) hk hhe]
        exact hsub

/-- #565: the handler match on a GENERATED code of class `k` decides `isinstance` for `k`. -/
theorem tgtMatches_gen (w : W) (hc : w.code = shippedCode) (hm : w.caught = .chain)
    (htup : w.tupleCatchAll = false) (hg : w.genCaught = genRaiseRows) (s : Bool) (t : ClassTable)
    (names : List Cls) (c : Nat) (k : Cls) (ht : tblOK t = true)
    (hn : names.all (clsOK s t) = true) (hk : clsOK s t k = true) (hck : (c, k) ∈ genRaiseRows) :
    tgtMatches w t names c = refMatches t names k := by
  have hr := genRows_range _ hck
  simp only at hr
  have hku := genRow_notUser c k hck
  have hcb : names.any (fun h => (caughtBy shippedCode .chain t h).contains c) = false := by
    rw [List.any_eq_false]
    intro h _ hh
    rw [caughtBy_chain_not_gen t h c hr] at hh
    exact Bool.false_ne_true hh
  unfold tgtMatches refMatches
  rw [hc, hm, htup, hg, hcb]
  simp only [Bool.false_and, Bool.or_false]
  rw [Bool.eq_iff_iff]
  simp only [Bool.or_eq_true, List.any_eq_true, List.contains_iff_mem, genCaughtBy_mem, List.all_eq_true] at hn ⊢
  constructor
  · rintro ((he | hex) | ⟨h, hmem, hch⟩)
    · exact Or.inl he
    · right; exact ⟨.exception, hex, isSub_exception s t ht k hk⟩
    · right
      have hhk : (c, h) = (c, k) := genRows_unique _ hch _ hck rfl
      have hk' : h = k := (Prod.mk.inj hhk).2
      refine ⟨h, hmem, ?_⟩
      rw [hk', isSub_spec s t ht k k hk]
      simp
  · rintro (he | ⟨h, hmem, hsub⟩)
    · exact Or.inl (Or.inl he)
    · by_cases hhe : h = .exception
      · subst hhe; exact Or.inl (Or.inr hmem)
      · right
        rw [isSub_spec s t ht k h hk, ancOf_builtin t k hku, builtinAnc_not_contains s t k h (hn h hmem) hhe,
          Bool.or_false, beq_iff_eq] at hsub
        subst hsub
        exact ⟨k, hmem, hck⟩

/-! ### The simulation: the shipped lowering tracks the CPython evaluator in lock-step

`toT tr0 re c` is the target state that the reference state `re` denotes: the same locals and heap, the
trace = a base `tr0` (whatever was there when the fragment started) followed by the reference stores,
each tagged with `__err_code = 0`, and the pending code `c`. The relations `RelE`/`RelA`/`RelS` say how
each reference result is encoded by the target: a value is a value with no pending code; an exception
`k` is a branch (`brk`) with the CODEGEN code of `k` pending (and `k` admitted); out-of-fuel is
out-of-fuel at the same fuel. -/

def toT (tr0 : List (Store × Nat)) (re : REnv) (c : Nat) : TEnv :=
  ⟨re.loc, re.heap, tr0 ++ re.tr.map (·, 0), c⟩

@[simp] theorem toT_loc (tr0 : List (Store × Nat)) (re : REnv) (c : Nat) : (toT tr0 re c).loc = re.loc := rfl
@[simp] theorem toT_heap (tr0 : List (Store × Nat)) (re : REnv) (c : Nat) : (toT tr0 re c).heap = re.heap := rfl
@[simp] theorem toT_err (tr0 : List (Store × Nat)) (re : REnv) (c : Nat) : (toT tr0 re c).err = c := rfl
@[simp] theorem toT_tr (tr0 : List (Store × Nat)) (re : REnv) (c : Nat) :
    (toT tr0 re c).tr = tr0 ++ re.tr.map (·, 0) := rfl
theorem toT_setLoc (tr0 : List (Store × Nat)) (re : REnv) (c : Nat) (l : List Int) :
    { toT tr0 re c with loc := l } = toT tr0 { re with loc := l } c := rfl
theorem toT_setErr (tr0 : List (Store × Nat)) (re : REnv) (c c' : Nat) :
    { toT tr0 re c with err := c' } = toT tr0 re c' := rfl

/-- The shipped knobs (every knob but the host-only `decode` / `settle`). -/
def Shipped (w : W) : Prop :=
  w.postCallCheck = true ∧ w.stopAtSite = true ∧ w.perStmtDispatch = false ∧ w.nestedPropagates = true ∧
  w.handlerClears = true ∧ w.tupleCatchAll = false ∧ w.code = shippedCode ∧ w.caught = .chain ∧
  w.storeOrder = .rhsFirst ∧ w.gen = siteCode ∧ w.genCaught = genRaiseRows

theorem shippedOn_shipped (a : HostArm) : Shipped (shippedOn a) :=
  ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl⟩
theorem shippedW_shipped : Shipped shippedW := ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl⟩
/-- #565: the codes that carry a raised class `k` through the lowering: its CLASS code (a user `raise k`) or a
    GENERATED row of class `k` (a compiler-generated site). -/
def Rep (t : ClassTable) (k : Cls) (c : Nat) : Prop := c = shippedCode t k ∨ (c, k) ∈ genRaiseRows

def RelE (s : Bool) (t : ClassTable) (tr0 : List (Store × Nat)) (r : RE × REnv) (u : TE × TEnv) : Prop :=
  (∃ v re, r = (.val v, re) ∧ u = (.val v, toT tr0 re 0)) ∨
  (∃ k re c, r = (.exc k, re) ∧ u = (.brk, toT tr0 re c) ∧ clsOK s t k = true ∧ Rep t k c) ∨
  (∃ re c, r = (.oof, re) ∧ u = (.oof, toT tr0 re c))

def RelA (s : Bool) (t : ClassTable) (tr0 : List (Store × Nat)) (r : RA × REnv) (u : TA × TEnv) : Prop :=
  (∃ vs re, r = (.ok vs, re) ∧ u = (.ok vs, toT tr0 re 0)) ∨
  (∃ k re c, r = (.exc k, re) ∧ u = (.brk, toT tr0 re c) ∧ clsOK s t k = true ∧ Rep t k c) ∨
  (∃ re c, r = (.oof, re) ∧ u = (.oof, toT tr0 re c))

def RelS (s : Bool) (t : ClassTable) (tr0 : List (Store × Nat)) (r : RS × REnv) (u : TS × TEnv) : Prop :=
  (∃ re, r = (.norm, re) ∧ u = (.norm, toT tr0 re 0)) ∨
  (∃ v re, r = (.ret v, re) ∧ u = (.ret v, toT tr0 re 0)) ∨
  (∃ k re c, r = (.exc k, re) ∧ u = (.brk, toT tr0 re c) ∧ clsOK s t k = true ∧ Rep t k c) ∨
  (∃ re c, r = (.oof, re) ∧ u = (.oof, toT tr0 re c))

theorem shippedCode_ne_zero (s : Bool) (t : ClassTable) (k : Cls) (hk : clsOK s t k = true) : shippedCode t k ≠ 0 := by
  cases k <;> simp [clsOK, admittedBuiltins, strKernelBuiltins] at hk <;> simp [shippedCode, builtinCode, userCode]

theorem Rep_ne_zero (s : Bool) (t : ClassTable) (k : Cls) (c : Nat) (hk : clsOK s t k = true) (hc : Rep t k c) :
    c ≠ 0 := by
  rcases hc with rfl | h
  · exact shippedCode_ne_zero s t k hk
  · have := genRows_range _ h
    simp only at this
    omega

theorem tgtMatches_rep (w : W) (hc : w.code = shippedCode) (hm : w.caught = .chain)
    (htup : w.tupleCatchAll = false) (hg : w.genCaught = genRaiseRows) (s : Bool) (t : ClassTable)
    (names : List Cls) (k : Cls) (c : Nat) (ht : tblOK t = true)
    (hn : names.all (clsOK s t) = true) (hk : clsOK s t k = true) (hr : Rep t k c) :
    tgtMatches w t names c = refMatches t names k := by
  rcases hr with rfl | hck
  · exact tgtMatches_shipped w hc hm htup hg s t names k ht hn hk
  · exact tgtMatches_gen w hc hm htup hg s t names c k ht hn hk hck

theorem funsOK_getD (s : Bool) (t : ClassTable) (fs : List St) (hf : funsOK s t fs = true) :
    ∀ f, stOK s t (fs.getD f .skip) = true := by
  induction fs with
  | nil => intro f; cases f <;> rfl
  | cons g gs ih =>
    intro f
    simp only [funsOK, Bool.and_eq_true] at hf
    cases f with
    | zero => exact hf.1
    | succ f => exact ih hf.2 f

/-- Close a relation goal whose two sides already line up. -/
macro "rel_done" : tactic => `(tactic| first
  | exact Or.inl ⟨_, rfl, rfl⟩
  | exact Or.inl ⟨_, _, rfl, rfl⟩
  | exact Or.inr (Or.inl ⟨_, _, rfl, rfl⟩)
  | exact Or.inr (Or.inl ⟨_, _, rfl, rfl, rfl⟩)
  | exact Or.inr (Or.inl ⟨_, _, _, rfl, rfl, by assumption, by assumption⟩)
  | exact Or.inr (Or.inl ⟨_, _, _, rfl, rfl, by assumption, Or.inl rfl⟩)
  | exact Or.inr (Or.inr ⟨_, _, rfl, rfl⟩)
  | exact Or.inr (Or.inr (Or.inl ⟨_, _, _, rfl, rfl, by assumption, by assumption⟩))
  | exact Or.inr (Or.inr (Or.inl ⟨_, _, _, rfl, rfl, by assumption, Or.inl rfl⟩))
  | exact Or.inr (Or.inr (Or.inr ⟨_, _, rfl, rfl⟩)))

theorem sim (w : W) (hw : Shipped w) (P : Prog) (ht : tblOK P.tbl = true) (hf : funsOK P.strMod P.tbl P.funs = true) :
    ∀ n,
      (∀ inTry tr0 re e, RelE P.strMod P.tbl tr0 (refE P n re e) (tgtE w P n inTry (toT tr0 re 0) e)) ∧
      (∀ inTry tr0 re as, RelA P.strMod P.tbl tr0 (refArgs P n re as) (tgtArgs w P n inTry (toT tr0 re 0) as)) ∧
      (∀ inTry tr0 re s, stOK P.strMod P.tbl s = true →
        RelS P.strMod P.tbl tr0 (refS P n re s) (tgtS w P n inTry (toT tr0 re 0) s)) ∧
      (∀ tr0 re ss, stsOK P.strMod P.tbl ss = true →
        RelS P.strMod P.tbl tr0 (refBody P n re ss) (tgtBody w P n (toT tr0 re 0) ss)) ∧
      (∀ inTry tr0 re hs k c, hsOK P.strMod P.tbl hs = true → clsOK P.strMod P.tbl k = true →
        Rep P.tbl k c → RelS P.strMod P.tbl tr0 (refHandlers P n re hs k)
          (tgtDispatch w P n inTry (toT tr0 re c) hs)) := by
  obtain ⟨hpc, hstop, hper, hnest, hclr, htup, hcode, hcaught, hord, hgen, hgc⟩ := hw
  intro n
  induction n with
  | zero =>
    refine ⟨?_, ?_, ?_, ?_, ?_⟩
    · intro inTry tr0 re e; simp only [refE, tgtE]; rel_done
    · intro inTry tr0 re as; simp only [refArgs, tgtArgs]; rel_done
    · intro inTry tr0 re s _; simp only [refS, tgtS]; rel_done
    · intro tr0 re ss _; simp only [refBody, tgtBody]; rel_done
    · intro inTry tr0 re hs k c _ _ _; simp only [refHandlers, tgtDispatch]; rel_done
  | succ n ih =>
    obtain ⟨ihE, ihA, ihS, ihB, ihH⟩ := ih
    refine ⟨?_, ?_, ?_, ?_, ?_⟩
    -- expressions
    · intro inTry tr0 re e
      cases e with
      | lit v => simp only [refE, tgtE]; rel_done
      | var x => simp only [refE, tgtE]; rel_done
      | get l i =>
        simp only [refE, tgtE]
        rcases ihE inTry tr0 re i with ⟨v, re', h1, h2⟩ | ⟨k, re', kc, h1, h2, hk, hkc⟩ | ⟨re', c, h1, h2⟩ <;>
          simp only [h1, h2, toT_heap]
        · split
          · rel_done
          · simp only [raiseE, hstop, Bool.true_or, if_true, toT_setErr, hgen]
            exact Or.inr (Or.inl ⟨_, _, _, rfl, rfl, clsOK_siteCls _ _ .listLoad, Or.inr (siteCode_row .listLoad)⟩)
        · rel_done
        · rel_done
      | bin op a b =>
        simp only [refE, tgtE]
        rcases ihE inTry tr0 re a with ⟨x, re', h1, h2⟩ | ⟨k, re', kc, h1, h2, hk, hkc⟩ | ⟨re', c, h1, h2⟩ <;>
          simp only [h1, h2]
        · rcases ihE inTry tr0 re' b with ⟨y, re'', h3, h4⟩ | ⟨k, re'', kc, h3, h4, hk, hkc⟩ | ⟨re'', c, h3, h4⟩ <;>
            simp only [h3, h4]
          · split
            · rel_done
            · simp only [raiseE, hstop, Bool.true_or, if_true, toT_setErr, hgen]
              exact Or.inr (Or.inl ⟨_, _, _, rfl, rfl, clsOK_siteCls _ _ .div, Or.inr (siteCode_row .div)⟩)
          · rel_done
          · rel_done
        · rel_done
        · rel_done
      | call f args =>
        simp only [refE, tgtE]
        rcases ihA inTry tr0 re args with ⟨vs, re', h1, h2⟩ | ⟨k, re', kc, h1, h2, hk, hkc⟩ | ⟨re', c, h1, h2⟩ <;>
          simp only [h1, h2]
        · rw [toT_setLoc]
          rcases ihS false tr0 { re' with loc := vs } (P.funs.getD f .skip) (funsOK_getD _ _ _ hf f) with
            ⟨re'', h3, h4⟩ | ⟨v, re'', h3, h4⟩ | ⟨k, re'', kc, h3, h4, hk, hkc⟩ | ⟨re'', c, h3, h4⟩ <;>
            simp only [h3, h4, toT_loc, toT_err, hpc, Bool.true_and, bne_self_eq_false,
              Bool.false_eq_true, if_false]
          · rel_done
          · rel_done
          · have hne := Rep_ne_zero P.strMod P.tbl k kc hk hkc
            simp only [bne_iff_ne, ne_eq, hne, not_false_eq_true, if_true]
            rel_done
          · rel_done
        · rel_done
        · rel_done
    -- argument lists
    · intro inTry tr0 re as
      cases as with
      | nil => simp only [refArgs, tgtArgs]; rel_done
      | cons a as =>
        simp only [refArgs, tgtArgs]
        rcases ihE inTry tr0 re a with ⟨v, re', h1, h2⟩ | ⟨k, re', kc, h1, h2, hk, hkc⟩ | ⟨re', c, h1, h2⟩ <;>
          simp only [h1, h2]
        · rcases ihA inTry tr0 re' as with ⟨vs, re'', h3, h4⟩ | ⟨k, re'', kc, h3, h4, hk, hkc⟩ | ⟨re'', c, h3, h4⟩ <;>
            simp only [h3, h4]
          · rel_done
          · rel_done
          · rel_done
        · rel_done
        · rel_done
    -- statements
    · intro inTry tr0 re s hs
      cases s with
      | skip => simp only [refS, tgtS]; rel_done
      | assign x e =>
        simp only [refS, tgtS]
        rcases ihE inTry tr0 re e with ⟨v, re', h1, h2⟩ | ⟨k, re', kc, h1, h2, hk, hkc⟩ | ⟨re', c, h1, h2⟩ <;>
          simp only [h1, h2, toT_loc, toT_setLoc]
        · rel_done
        · rel_done
        · rel_done
      | store l i v =>
        simp only [refS, tgtS, hord]
        rcases ihE inTry tr0 re v with ⟨vv, re', h1, h2⟩ | ⟨k, re', kc, h1, h2, hk, hkc⟩ | ⟨re', c, h1, h2⟩ <;>
          simp only [h1, h2]
        · rcases ihE inTry tr0 re' i with ⟨iv, re'', h3, h4⟩ | ⟨k, re'', kc, h3, h4, hk, hkc⟩ | ⟨re'', c, h3, h4⟩ <;>
            simp only [h3, h4, toT_heap]
          · split
            · left
              refine ⟨_, rfl, ?_⟩
              simp [toT, List.map_append]
            · simp only [raiseS, hstop, Bool.true_or, if_true, toT_setErr, hgen]
              exact Or.inr (Or.inr (Or.inl
                ⟨_, _, _, rfl, rfl, clsOK_siteCls _ _ .listStore, Or.inr (siteCode_row .listStore)⟩))
          · rel_done
          · rel_done
        · rel_done
        · rel_done
      | raise k =>
        simp only [stOK] at hs
        simp only [refS, tgtS, raiseS, hstop, Bool.true_or, if_true, toT_setErr, hcode]
        rel_done
      | seq s u =>
        simp only [stOK, Bool.and_eq_true] at hs
        simp only [refS, tgtS]
        rcases ihS inTry tr0 re s hs.1 with ⟨re', h1, h2⟩ | ⟨v, re', h1, h2⟩ | ⟨k, re', kc, h1, h2, hk, hkc⟩ | ⟨re', c, h1, h2⟩ <;>
          simp only [h1, h2]
        · exact ihS inTry tr0 re' u hs.2
        · rel_done
        · rel_done
        · rel_done
      | ite c s u =>
        simp only [stOK, Bool.and_eq_true] at hs
        simp only [refS, tgtS]
        rcases ihE inTry tr0 re c with ⟨v, re', h1, h2⟩ | ⟨k, re', kc, h1, h2, hk, hkc⟩ | ⟨re', c', h1, h2⟩ <;>
          simp only [h1, h2]
        · by_cases hv : v = 0
          · simp only [hv, ne_eq, not_true_eq_false, if_false]; exact ihS inTry tr0 re' u hs.2
          · simp only [ne_eq, hv, not_false_eq_true, if_true]; exact ihS inTry tr0 re' s hs.1
        · rel_done
        · rel_done
      | «while» c b =>
        simp only [stOK] at hs
        simp only [refS, tgtS]
        rcases ihE inTry tr0 re c with ⟨v, re', h1, h2⟩ | ⟨k, re', kc, h1, h2, hk, hkc⟩ | ⟨re', c', h1, h2⟩ <;>
          simp only [h1, h2]
        · by_cases hv : v = 0
          · simp only [hv, if_true]; rel_done
          · simp only [hv, if_false]
            rcases ihS inTry tr0 re' b hs with ⟨re'', h3, h4⟩ | ⟨v', re'', h3, h4⟩ | ⟨k, re'', kc, h3, h4, hk, hkc⟩ | ⟨re'', c, h3, h4⟩ <;>
              simp only [h3, h4]
            · exact ihS inTry tr0 re'' (.while c b) hs
            · rel_done
            · rel_done
            · rel_done
        · rel_done
        · rel_done
      | tryE body hs' =>
        simp only [stOK, Bool.and_eq_true] at hs
        simp only [refS, tgtS]
        rcases ihB tr0 re body hs.1 with ⟨re', h1, h2⟩ | ⟨v, re', h1, h2⟩ | ⟨k, re', kc, h1, h2, hk, hkc⟩ | ⟨re', c, h1, h2⟩ <;>
          simp only [h1, h2]
        · rel_done
        · rel_done
        · exact ihH inTry tr0 re' hs' k kc hs.2 hk hkc
        · rel_done
      | ret e =>
        simp only [refS, tgtS]
        rcases ihE inTry tr0 re e with ⟨v, re', h1, h2⟩ | ⟨k, re', kc, h1, h2, hk, hkc⟩ | ⟨re', c, h1, h2⟩ <;>
          simp only [h1, h2]
        · rel_done
        · rel_done
        · rel_done
    -- try bodies
    · intro tr0 re ss hss
      cases ss with
      | nil => simp only [refBody, tgtBody]; rel_done
      | cons s ss =>
        simp only [stsOK, Bool.and_eq_true] at hss
        simp only [refBody, tgtBody, hper, Bool.false_and, Bool.false_eq_true, if_false]
        rcases ihS true tr0 re s hss.1 with ⟨re', h1, h2⟩ | ⟨v, re', h1, h2⟩ | ⟨k, re', kc, h1, h2, hk, hkc⟩ | ⟨re', c, h1, h2⟩ <;>
          simp only [h1, h2]
        · exact ihB tr0 re' ss hss.2
        · rel_done
        · rel_done
        · rel_done
    -- handler dispatch
    · intro inTry tr0 re hs k c hhs hk hc
      cases hs with
      | nil => simp only [refHandlers, tgtDispatch, hnest, if_true]; rel_done
      | cons h hs =>
        obtain ⟨names, hb⟩ := h
        simp only [hsOK, Bool.and_eq_true] at hhs
        simp only [refHandlers, tgtDispatch, toT_err, hclr, if_true, toT_setErr]
        rw [tgtMatches_rep w hcode hcaught htup hgc P.strMod P.tbl names k c ht hhs.1.1 hk hc]
        by_cases hm : refMatches P.tbl names k = true
        · simp only [hm, if_true]; exact ihS inTry tr0 re hb hhs.1.2
        · simp only [hm, Bool.false_eq_true, if_false]; exact ihH inTry tr0 re hs k c hhs.2 hk hc

/-! ### The headline consequences -/

theorem stOK_entry (P : Prog) (hf : funsOK P.strMod P.tbl P.funs = true) : stOK P.strMod P.tbl P.entry = true :=
  funsOK_getD _ _ _ hf 0

theorem admitted_parts (P : Prog) (hP : admitted P = true) :
    tblOK P.tbl = true ∧ funsOK P.strMod P.tbl P.funs = true := by
  simpa [admitted, Bool.and_eq_true] using hP

theorem map_fst_tag (l : List Store) : (l.map (·, 0)).map Prod.fst = l := by
  induction l with
  | nil => rfl
  | cons x xs ih => simp only [List.map_cons, ih]

theorem map_fst_toT (re : REnv) (c : Nat) : List.map Prod.fst (toT [] re c).tr = re.tr := by
  rw [toT_tr, List.nil_append, map_fst_tag]

/-- The host face of the simulation, for any shipped-knob world whose host decode is faithful. -/
theorem hostTgt_out_eq (w : W) (hw : Shipped w) (hd : DecodeFaithful w) (hg : GenDecodeFaithful w) (P : Prog) (hP : admitted P = true)
    (fuel : Nat) (args : List Int) (heap0 : List (List Int)) :
    (hostTgt w P fuel args heap0).out = (hostRef P fuel args heap0).out ∧
    (hostTgt w P fuel args heap0).tr = (hostRef P fuel args heap0).tr ∧
    (w.settle = .writeBackThenRaise → (hostTgt w P fuel args heap0).heap = (hostRef P fuel args heap0).heap) := by
  obtain ⟨ht, hf⟩ := admitted_parts P hP
  have hsim := (sim w hw P ht hf fuel).2.2.1 false [] ⟨args, heap0, []⟩ P.entry (stOK_entry P hf)
  have hcode : w.code = shippedCode := hw.2.2.2.2.2.2.1
  unfold hostTgt runTgt hostRef
  have hstart : (⟨args, heap0, [], 0⟩ : TEnv) = toT [] ⟨args, heap0, []⟩ 0 := rfl
  rw [hstart]
  rcases hsim with ⟨re, h1, h2⟩ | ⟨v, re, h1, h2⟩ | ⟨k, re, kc, h1, h2, hk, hkc⟩ | ⟨re, c, h1, h2⟩ <;> rw [h1, h2]
  · simp only [map_fst_toT]; simp
  · simp only [map_fst_toT]; simp
  · have hne := Rep_ne_zero P.strMod P.tbl k kc hk hkc
    have hdec : w.decode P.strMod P.tbl kc = k := by
      rcases hkc with rfl | hgr
      · have := hd P.strMod P.tbl k ht hk
        rwa [hcode] at this
      · exact hg P.strMod P.tbl kc k ht hgr
    simp only [toT_err, hne, if_false, map_fst_toT, hdec]
    refine ⟨?_, ?_, ?_⟩
    · split <;> rfl
    · split <;> rfl
    · intro hs; rw [hs]; rfl
  · simp

theorem joint_preserved_aux (a : HostArm) (P : Prog) (hP : admitted P = true) (fuel : Nat)
    (args : List Int) (heap0 : List (List Int)) :
    hostTgt (shippedOn a) P fuel args heap0 = hostRef P fuel args heap0 := by
  obtain ⟨h1, h2, h3⟩ := hostTgt_out_eq (shippedOn a) (shippedOn_shipped a) (hostDecode_faithful a)
    (hostDecode_gen a) P hP fuel args heap0
  cases hT : hostTgt (shippedOn a) P fuel args heap0
  cases hR : hostRef P fuel args heap0
  rw [hT, hR] at h1 h2 h3
  simp only at h1 h2 h3
  rw [h1, h2, h3 rfl]

theorem noEffect_aux : NoEffectAfterRaise shippedW := by
  intro P hP fuel args heap0 ev hev
  obtain ⟨ht, hf⟩ := admitted_parts P hP
  have hsim := (sim shippedW shippedW_shipped P ht hf fuel).2.2.1 false [] ⟨args, heap0, []⟩ P.entry (stOK_entry P hf)
  unfold runTgt at hev
  have hstart : (⟨args, heap0, [], 0⟩ : TEnv) = toT [] ⟨args, heap0, []⟩ 0 := rfl
  rw [hstart] at hev
  rcases hsim with ⟨re, h1, h2⟩ | ⟨v, re, h1, h2⟩ | ⟨k, re, kc, h1, h2, hk, hkc⟩ | ⟨re, c, h1, h2⟩ <;>
    rw [h2] at hev <;> simp only [toT_tr, List.nil_append, List.mem_map] at hev <;>
    obtain ⟨s, _, hs⟩ := hev <;> rw [← hs]

theorem err_zero_aux (P : Prog) (hP : admitted P = true) (fuel : Nat) (inTry : Bool)
    (env : TEnv) (s : St) (hs : stOK P.strMod P.tbl s = true) (h0 : env.err = 0) :
    match tgtS shippedW P fuel inTry env s with
    | (.norm, e) => e.err = 0
    | (.ret _, e) => e.err = 0
    | (.brk, e) => e.err ≠ 0
    | (.retS, _) => False
    | (.oof, _) => True := by
  obtain ⟨ht, hf⟩ := admitted_parts P hP
  have henv : env = toT env.tr ⟨env.loc, env.heap, []⟩ 0 := by
    cases env; simp only at h0; subst h0; simp [toT]
  have hsim := (sim shippedW shippedW_shipped P ht hf fuel).2.2.1 inTry env.tr ⟨env.loc, env.heap, []⟩ s hs
  rw [henv]
  rcases hsim with ⟨re, h1, h2⟩ | ⟨v, re, h1, h2⟩ | ⟨k, re, kc, h1, h2, hk, hkc⟩ | ⟨re, c, h1, h2⟩ <;> rw [h2]
  · rfl
  · rfl
  · exact Rep_ne_zero P.strMod P.tbl k kc hk hkc
  · trivial

/-! ## 7. HEADLINE STATEMENTS (SET at round 2; proved in phase 2 from §6b; lock revision 1 adds the
       module kind to H4 / H5 / H5' through `MatchFaithful` / `clsOK` / `DecodeFaithful`) -/

/-- H1 (C1∧C3∧C4 under `try`/`except`): on every admitted kernel, at every fuel, and on BOTH
    shipped hosts, the host outcome (value / raised class, user classes named as CPython names
    them / timeout) equals CPython's, MODULO the division abstraction (`OutcomePreserves`, `BOp.div`,
    EXC_PROPAGATION_STATEMENTS.md §11.3): on a kernel whose behaviour depends on a `/` quotient (a branch, loop
    test, index, store, return, call argument or divisor reached by one, so also whether ÷0 raises) the value,
    the occurrence and the class are the model's (`Int.fdiv`), not CPython's. The server arm states the #585 CONTRACT: the
    PRE-#585 server decode refutes it (M16, witness `wEsc`; historical, main 226784b48), so H1 is true of
    the shipped server only with #585 — the shipped server's decode is bound to the contract by
    `exc_propagation_shipped_binding.py` (`esc-user` / `esc-two` GREEN on the direct arm). -/
theorem excOutcome_preserved : ∀ a : HostArm, OutcomePreserves (shippedOn a) := by
  intro a P hP fuel args heap0
  rw [joint_preserved_aux a P hP]

/-- H2 (C5, comparative): the shipped store trace and the caller-visible lists equal CPython's —
    every pre-raise mutation written back, no post-raise mutation made (both hosts: trace and
    lists do not read the decode), MODULO the division abstraction (`EffectsPreserves`, §11.3): stored
    quotients, and whether a store happens or a raise cuts the trace when a quotient decides it, are the model's. -/
theorem excEffects_preserved : ∀ a : HostArm, EffectsPreserves (shippedOn a) := by
  intro a P hP fuel args heap0
  rw [joint_preserved_aux a P hP]
  exact ⟨rfl, rfl⟩

/-- H3 (C5, lowering-only): no store runs while an error is pending. -/
theorem exc_noEffectAfterRaise : NoEffectAfterRaise shippedW := by
  exact noEffect_aux

/-- H4 (C4 kind, the dispatch bridge): `codes_caught_by` + the catch-alls decide `isinstance`. -/
theorem shippedMatch_iff_isinstance : MatchFaithful shippedW := by
  intro s t names k ht hn hk
  exact tgtMatches_shipped shippedW rfl rfl rfl rfl s t names k ht hn hk

/-- H5: the shipped code table is injective on the classes admitted in a module of either kind
    (F-EXC-2's lesson; code 10 included). -/
theorem shippedCode_injective (s : Bool) (t : ClassTable) (j k : Cls) (hj : clsOK s t j = true)
    (hk : clsOK s t k = true) (h : shippedCode t j = shippedCode t k) : j = k := by
  exact shippedCode_injective_aux s t j k hj hk h

/-- H5' (CROSS-TABLE, B2): on both hosts, the host table's decode of the codegen code is the raised
    class, for every class admitted in a module of either kind (the 8 admitted builtins, `AttributeError`
    on a str module, and every registered user class). Refuted by a permuted host literal (M15), by
    the pre-#585 server (M16, historical) and by the pre-A4-E glue on a str module (M17). -/
theorem decode_shippedCode : ∀ a : HostArm, DecodeFaithful (shippedOn a) := by
  exact hostDecode_faithful

/-- H7 (#565, lock revision 5), the CODEGEN site law: each generated raise site of the shipped lowering sets a row
    of THE generated-raise table, and that row's class is the class CPython raises there (list load / store:
    IndexError; ÷0: ZeroDivisionError). Refuted by main's site codes (M20: the class code, not a table row). -/
theorem shippedSites_generated : SiteCodes shippedW := by
  intro site
  exact siteCode_row site

/-- H4g (#565): the dispatch on every GENERATED code decides `isinstance` for its row's class (`codes_caught_by`'s
    generated leg + the catch-alls). Refuted by a `codes_caught_by` without the generated leg (M18). -/
theorem shippedMatch_generated : GenMatchFaithful shippedW := by
  intro s t names c k ht hn hk hck
  exact tgtMatches_gen shippedW rfl rfl rfl rfl s t names c k ht hn hk hck

/-- H5'' (#565, CROSS-TABLE): on both hosts, the decode of every generated row's code is its class, for every
    class table and module kind. Refuted by the pre-#565 host tables (M19). -/
theorem decode_generated : ∀ a : HostArm, GenDecodeFaithful (shippedOn a) := by
  exact hostDecode_gen

/-- Supporting invariant (the mechanism of H1–H3): in the shipped world a statement that
    finishes normally or returns leaves no pending error. -/
theorem shipped_err_zero_of_norm (P : Prog) (hP : admitted P = true) (fuel : Nat) (inTry : Bool)
    (env : TEnv) (s : St) (hs : stOK P.strMod P.tbl s = true) (h0 : env.err = 0) :
    match tgtS shippedW P fuel inTry env s with
    | (.norm, e) => e.err = 0
    | (.ret _, e) => e.err = 0
    | (.brk, e) => e.err ≠ 0
    | (.retS, _) => False
    | (.oof, _) => True := by
  exact err_zero_aux P hP fuel inTry env s hs h0

/-- H6 (joint): full host equality (outcome ∧ trace ∧ lists) with the reference `hostRef`, on both hosts;
    CPython's on every component only MODULO the division abstraction (`BOp.div`, §11.3). -/
theorem exc_joint_preserved (a : HostArm) (P : Prog) (hP : admitted P = true) (fuel : Nat)
    (args : List Int) (heap0 : List (List Int)) :
    hostTgt (shippedOn a) P fuel args heap0 = hostRef P fuel args heap0 := by
  exact joint_preserved_aux a P hP fuel args heap0

/-- The faces are jointly equivalent to full equality (so H6 ⟺ H1 ∧ H2 pointwise). -/
theorem host_faces_iff_eq (a b : Host) : a = b ↔ (a.out = b.out ∧ a.tr = b.tr ∧ a.heap = b.heap) := by
  constructor
  · intro h; subst h; exact ⟨rfl, rfl, rfl⟩
  · rintro ⟨h1, h2, h3⟩
    cases a; cases b
    simp only at h1 h2 h3
    rw [h1, h2, h3]

/-! ## 8. The mutant worlds (each = a shipped `cfg(test)` switch, a `--test-fault`, or a defect
       that shipped) -/

/-- POST_CALL_CHECK_OFF / test-fault `no_post_call_check` — the v0.2.9 #515 world. -/
def postCallOffW : W := { shippedW with postCallCheck := false }
/-- RAISE_FALLTHROUGH_IN_TRY. -/
def fallthroughW : W := { shippedW with stopAtSite := false }
/-- The BASE (v0.2.9) lowering still emitted for FROZEN array kernels (`emit_try_legacy`). -/
def legacyW : W :=
  { shippedW with postCallCheck := false, stopAtSite := false, perStmtDispatch := true,
                  nestedPropagates := false }
/-- NESTED_TRY_RETURN. -/
def nestedReturnW : W := { shippedW with nestedPropagates := false }
/-- Review finding 6 (pre-fix): `except (A, B)` lowered as a catch-all. -/
def tupleCatchAllW : W := { shippedW with tupleCatchAll := true }
/-- F-EXC-2 (pre-fix): `Exception` shared code 7 with `RuntimeError`. -/
def sharedCodeW : W := { shippedW with code := sharedCode }
/-- No subclass walk: `except IndexError` misses a user `class E(IndexError)`. -/
def exactOnlyW : W := { shippedW with caught := .exactOnly }
/-- The `issubclass` argument swap: `except E` catches E's BASE. -/
def swappedW : W := { shippedW with caught := .swapped }
/-- A handler that does not clear `__err_code`. -/
def handlerNoClearW : W := { shippedW with handlerClears := false }
/-- test-fault `assign_target_before_rhs` (#515 r1): `xs[i] = v` checks the target first. -/
def targetFirstW : W := { shippedW with storeOrder := .targetFirst }
/-- test-fault `glue_raise_before_write_back` / runtime `raise_before_write_back`. -/
def raiseBeforeWBW : W := { shippedW with settle := .raiseBeforeWriteBack }
/-- M15: a permuted HOST literal (glue `__ERROR_NAMES` with 1/2 swapped) — table drift. -/
def glueSwappedW : W := { shippedW with decode := glueSwappedDecode }
/-- M16: the PRE-#585 server decode (HISTORICAL, main 226784b48: codes ≥ 100 → generic `Exception`;
    the #585 defect) — the refutation shows the server arm of H1/H5' is not vacuous. The SET name
    `serverTodayW` is kept by the lock; it does not name the shipped server. -/
def serverTodayW : W := { shippedW with decode := serverTodayDecode }
/-- M17 (A4-E, lock revision 1): the PRE-A4-E glue literal (no row 10) on a str module -- the host
    decodes the engine's code 10 with the `|| 'Exception'` fallback. -/
def glueNoStrRowW : W := { shippedW with decode := glueNoStrRowDecode }
/-- S5 (A4-E): row 10 emitted for every module. Outcome-blind (`glueStrRowAlways_outcome_blind`):
    the scalar side of R-A4-55 is a TABLE pin (§9) and a glue-bytes gate (A4-E), not an outcome claim. -/
def glueStrRowAlwaysW : W := { shippedW with decode := glueStrRowAlwaysDecode }
/-- M18 (#565): `codes_caught_by` WITHOUT its generated leg -- a site raises its generated code and the handler of
    that class does not list it, so `except IndexError` misses `xs[3]`. -/
def genUncaughtW : W := { shippedW with genCaught := [] }
/-- M19 (#565): the PRE-#565 host table (class rows + custom rows, no generated rows) under the #565 codegen: an
    uncaught generated code reaches the `|| 'Exception'` fallback. -/
def preGenHostDecode (s : Bool) (t : ClassTable) (c : Nat) : Cls := lookupName (glueBuiltinNames s ++ customNames t) c
def preGenHostW : W := { shippedW with decode := preGenHostDecode }
/-- M20 (#565): MAIN's codegen -- a generated site sets its CLASS code (`xs[3]` sets 3, not 35). Class-level outcomes
    agree with CPython (the class axis cannot see it); the site law H7 refutes it, and the message is lost on every
    host (MessageData / the generated rows' binding legs). -/
def mainSitesW : W := { shippedW with gen := fun site => shippedCode [] (siteCls site) }

/-! ## 9. Witness programs (each mirrors a SPOT in `exc_propagation_shipped_binding.py`) -/

/-- list params: `xs` = heap 0 = `[1, 2, 3]`, `out` = heap 1 = `[7, 7, 7]`. -/
def H0 : List (List Int) := [[1, 2, 3], [7, 7, 7]]

/-- `def pick(xs, i): if i > 100: raise ValueError; return xs[i]` (function 1, local 0 = i). -/
def pickBody : St :=
  .seq (.ite (.bin .lt (.lit 100) (.var 0)) (.raise .valueError) .skip) (.ret (.get 0 (.var 0)))

def mk (f : St) (tbl : ClassTable := []) : Prog := ⟨[f, pickBody], tbl, false⟩

/-- A STR module (`has_str_signature` / str kernels, A4-E): may raise and handle `AttributeError`. -/
def mkS (f : St) (tbl : ClassTable := []) : Prog := ⟨[f, pickBody], tbl, true⟩

/-- 515-issue: `v = pick(xs, 10); out[0] = 99; return v`. -/
def w515 : Prog := mk (.seq (.assign 0 (.call 1 [.lit 10])) (.seq (.store 1 (.lit 0) (.lit 99)) (.ret (.var 0))))
/-- 515-partial: `out[1] = 5` first. -/
def w515p : Prog :=
  mk (.seq (.store 1 (.lit 1) (.lit 5))
    (.seq (.assign 0 (.call 1 [.lit 10])) (.seq (.store 1 (.lit 0) (.lit 99)) (.ret (.var 0)))))
/-- 515-hang: `i = 0; while pick(xs, i) != 5: i += 1; out[0] = i; return i`. -/
def wHang : Prog :=
  mk (.seq (.assign 0 (.lit 0))
    (.seq (.while (.bin .ne (.call 1 [.var 0]) (.lit 5)) (.assign 0 (.bin .add (.var 0) (.lit 1))))
      (.seq (.store 1 (.lit 0) (.var 0)) (.ret (.var 0)))))
/-- 445-try-call: `x = 0; try: x = pick(xs, 10) except IndexError: x = -1; out[0] = x; return x`. -/
def wTryCall : Prog :=
  mk (.seq (.assign 0 (.lit 0))
    (.seq (.tryE [.assign 0 (.call 1 [.lit 10])] [([.indexError], .assign 0 (.lit (-1)))])
      (.seq (.store 1 (.lit 0) (.var 0)) (.ret (.var 0)))))
/-- 445 store-with-dummy (PLAN_445 §1.1): `x = 5; try: x = xs[10] except IndexError: pass; return x`. -/
def w445 : Prog :=
  mk (.seq (.assign 0 (.lit 5))
    (.seq (.tryE [.assign 0 (.get 0 (.lit 10))] [([.indexError], .skip)]) (.ret (.var 0))))
/-- 445 out-buffer (PLAN_445 §1.3): `try: out[0] = xs[10] except IndexError: pass; return 0`. -/
def wTryStore : Prog :=
  mk (.seq (.tryE [.store 1 (.lit 0) (.get 0 (.lit 10))] [([.indexError], .skip)]) (.ret (.lit 0)))
/-- nested-try (PLAN_445 §1.4): the inner `except ValueError` misses; the outer `except IndexError`
    must run. -/
def wNested : Prog :=
  mk (.seq (.tryE [.tryE [.assign 0 (.get 0 (.lit 10))] [([.valueError], .skip)]]
              [([.indexError], .ret (.lit (-1)))]) (.ret (.lit 0)))
/-- tuple handler: `try: xs[10] except (ValueError, KeyError): return -1`. -/
def wTuple : Prog :=
  mk (.seq (.tryE [.assign 0 (.get 0 (.lit 10))] [([.valueError, .keyError], .ret (.lit (-1)))])
    (.ret (.lit 0)))
/-- `try: raise Exception except RuntimeError: return -1`. -/
def wExc : Prog :=
  mk (.seq (.tryE [.raise .exception] [([.runtimeError], .ret (.lit (-1)))]) (.ret (.lit 0)))
/-- `class E(IndexError)`; `try: raise E except IndexError: return -1`. -/
def wSub : Prog :=
  mk (.seq (.tryE [.raise (.user 0)] [([.indexError], .ret (.lit (-1)))]) (.ret (.lit 0)))
    [(0, .indexError)]
/-- `class E(IndexError)`; `try: raise IndexError except E: return -1` (the base is NOT caught) -- the CLASS-code twin
    of `wSubRev` (#565: `xs[10]` now sets a generated code, which the custom-class walk never lists). -/
def wSubRevR : Prog :=
  mk (.seq (.tryE [.raise .indexError] [([.user 0], .ret (.lit (-1)))]) (.ret (.lit 0)))
    [(0, .indexError)]
/-- `class E(IndexError)`; `try: xs[10] except E: return -1` (the base is NOT caught). -/
def wSubRev : Prog :=
  mk (.seq (.tryE [.assign 0 (.get 0 (.lit 10))] [([.user 0], .ret (.lit (-1)))]) (.ret (.lit 0)))
    [(0, .indexError)]
/-- handler then store: `try: x = xs[10] except IndexError: x = -1; out[0] = x; return x`. -/
def wHClear : Prog :=
  mk (.seq (.tryE [.assign 0 (.get 0 (.lit 10))] [([.indexError], .assign 0 (.lit (-1)))])
    (.seq (.store 1 (.lit 0) (.var 0)) (.ret (.var 0))))
/-- ord-b1: `def inv(a): return 1.0 / a`; `xs[10] = inv(a)` with `a = 0` —
    the RHS raises ZeroDivisionError BEFORE the target's IndexError. -/
def wOrd : Prog := ⟨[.store 0 (.lit 10) (.call 1 [.var 0]), .ret (.bin .div (.lit 1) (.var 0))], [], false⟩
/-- raise inside a handler goes to the OUTER try: `try: (try: xs[10] except IndexError: raise
    KeyError) except KeyError: return -2`. -/
def wReraise : Prog :=
  mk (.seq (.tryE [.tryE [.assign 0 (.get 0 (.lit 10))] [([.indexError], .raise .keyError)]]
              [([.keyError], .ret (.lit (-2)))]) (.ret (.lit 0)))

/-- esc-user (B1): `class E(IndexError)`; `out[1] = 5; raise E` UNCAUGHT — the user class reaches
    the host, which must name it `E` and keep the pre-raise write. -/
def wEsc : Prog := mk (.seq (.store 1 (.lit 1) (.lit 5)) (.raise (.user 0))) [(0, .indexError)]
/-- esc-two: two registered classes, the SECOND escapes (`class E(IndexError)`, `class G(E)`;
    `raise G`) — code 101, so a registration-order / numbering drift is visible. -/
def wEsc2 : Prog := mk (.seq (.raise (.user 1)) (.ret (.lit 0))) [(1, .user 0), (0, .indexError)]
/-- raise-K: `raise K; return 0`, uncaught — one per admitted builtin (the 8-row table leg). -/
def wRaise (k : Cls) : Prog := mk (.seq (.raise k) (.ret (.lit 0)))

/-! ### A4-E code 10 witnesses (lock revision 1): a STR module's kernel raising `AttributeError` -- the
    engine's missing-slot str cell (`test_a4e_cells.py` Q3 / `test_a4e_try.py` on the shipped path). -/

/-- attr-esc: `out[1] = 5; raise AttributeError` UNCAUGHT in a str module -- the host must name it
    `AttributeError` (glue row 10 / server row 10) and keep the pre-raise write. -/
def wAttrEsc : Prog := mkS (.seq (.store 1 (.lit 1) (.lit 5)) (.raise .attributeError))
/-- attr-caught: `try: raise AttributeError except AttributeError: return -1` (the str-kernel-only handler name). -/
def wAttrCaught : Prog :=
  mkS (.seq (.tryE [.raise .attributeError] [([.attributeError], .ret (.lit (-1)))]) (.ret (.lit 0)))
/-- attr-exc: the `Exception` catch-all catches it (CPython: `AttributeError` ⊂ `Exception`). -/
def wAttrExc : Prog :=
  mkS (.seq (.tryE [.raise .attributeError] [([.exception], .ret (.lit (-2)))]) (.ret (.lit 0)))
/-- attr-miss: `except (ValueError, IndexError)` does not catch it; it escapes. -/
def wAttrMiss : Prog :=
  mkS (.seq (.tryE [.raise .attributeError] [([.valueError, .indexError], .ret (.lit (-1)))]) (.ret (.lit 0)))

/-! ### #565 generated-site witnesses (lock revision 5): the reviewer's `xs[i]` with `i = 3` and its siblings -/

/-- gen-esc: `return xs[3]` (xs = [1, 2, 3]) UNCAUGHT: the site sets code `genListIndex` (35); the host names IndexError. -/
def wGenEsc : Prog := mk (.ret (.get 0 (.lit 3)))
/-- gen-caught: `try: x = xs[3] except IndexError: return -1; return 0`. -/
def wGenCaught : Prog :=
  mk (.seq (.tryE [.assign 0 (.get 0 (.lit 3))] [([.indexError], .ret (.lit (-1)))]) (.ret (.lit 0)))
/-- gen-store: `out[3] = 9` UNCAUGHT: code `genListAssignIndex` (36). -/
def wGenStore : Prog := mk (.seq (.store 1 (.lit 3) (.lit 9)) (.ret (.lit 0)))
/-- gen-div: `try: return 1 / a except ZeroDivisionError: return -3` with `a = 0` (code `genIntTrueDivZero`, 33). -/
def wGenDiv : Prog :=
  ⟨[.seq (.tryE [.ret (.bin .div (.lit 1) (.var 0))] [([.zeroDivisionError], .ret (.lit (-3)))]) (.ret (.lit 0))],
   [], false⟩
/-- gen-miss: `except (ValueError, KeyError)` does not catch the generated IndexError. -/
def wGenMiss : Prog :=
  mk (.seq (.tryE [.assign 0 (.get 0 (.lit 3))] [([.valueError, .keyError], .ret (.lit (-1)))]) (.ret (.lit 0)))
/-- gen-user: `class E(IndexError)`; `try: xs[3] except E: return -1` -- a user subclass never catches the generated
    code of its base (CPython: IndexError is not an E). -/
def wGenUser : Prog :=
  mk (.seq (.tryE [.assign 0 (.get 0 (.lit 3))] [([.user 0], .ret (.lit (-1)))]) (.ret (.lit 0))) [(0, .indexError)]

def F : Nat := 200

-- every witness is in the admitted domain
#guard [w515, w515p, wHang, wTryCall, w445, wTryStore, wNested, wTuple, wExc, wSub, wSubRev,
        wHClear, wOrd, wReraise, wEsc, wEsc2].all admitted
#guard admittedBuiltins.all (fun k => admitted (wRaise k))
#guard [wAttrEsc, wAttrCaught, wAttrExc, wAttrMiss].all admitted
#guard [wGenEsc, wGenCaught, wGenStore, wGenDiv, wGenMiss, wGenUser].all admitted
-- the domain is not everything: a `LookupError` handler / an unknown user class are refused
#guard !admitted (mk (.tryE [.skip] [([.lookupError], .skip)]))
#guard !admitted (mk (.raise (.user 5)))
-- code 10 is a STR-module name only (`STR_KERNEL_EXCEPTIONS`): the same raise / handler in a scalar module is refused
#guard !admitted (mk (.raise .attributeError))
#guard !admitted (mk (.tryE [.skip] [([.attributeError], .skip)]))
#guard !admitted (mkS (.tryE [.skip] [([.lookupError], .skip)]))
-- no user class derives from AttributeError on either kind (`class_registry`: `WASM_BUILTIN_EXCEPTIONS` bases only)
#guard !tblOK [(0, .attributeError)]
#guard !admitted (mkS (.raise (.user 0)) [(0, .attributeError)])

/-! ### CPython reference outcomes (the SAME values the binding script pins against live CPython) -/
#guard hostRef w515 F [] H0 == ⟨.exc .indexError, [[1,2,3],[7,7,7]], []⟩
#guard hostRef w515p F [] H0 == ⟨.exc .indexError, [[1,2,3],[7,5,7]], [⟨1,1,5⟩]⟩
#guard (hostRef wHang F [] H0).out == .exc .indexError
#guard hostRef wTryCall F [] H0 == ⟨.ok (-1), [[1,2,3],[-1,7,7]], [⟨1,0,-1⟩]⟩
#guard (hostRef w445 F [] H0).out == .ok 5
#guard hostRef wTryStore F [] H0 == ⟨.ok 0, H0, []⟩
#guard (hostRef wNested F [] H0).out == .ok (-1)
#guard (hostRef wTuple F [] H0).out == .exc .indexError
#guard (hostRef wExc F [] H0).out == .exc .exception
#guard (hostRef wSub F [] H0).out == .ok (-1)
#guard (hostRef wSubRev F [] H0).out == .exc .indexError
#guard hostRef wHClear F [] H0 == ⟨.ok (-1), [[1,2,3],[-1,7,7]], [⟨1,0,-1⟩]⟩
#guard (hostRef wOrd F [0] [[1,2,3]]).out == .exc .zeroDivisionError
-- THE DIVISION ABSTRACTION (C4 round 2; Codex C4 r1 SHOULD-FIX at `binVal`): the `div` cell's VALUE is `Int.fdiv` in
-- BOTH evaluators, not CPython's `/` (`1 / 2` is `0.5` in CPython). An admitted kernel that returns the cell's value
-- (or stores it, or branches on it) observes it, and H1/H2 then equate the MODEL behaviour on both sides: every component of
-- H1/H2/H6 (values, exception occurrence and class, the trace) is "preservation MODULO the division abstraction" (EXC_PROPAGATION_STATEMENTS.md §11.3, TRUST.md). The raise channel (÷0 ->
-- ZeroDivisionError) is CPython's only when the cell's divisor, and reaching the cell, do not depend on a quotient
-- (lock revision 4: `return 1 / (1 / 2)` raises in both evaluators, CPython returns 2.0; pinned below). Pinned so the gap is a checked fact, not prose:
#guard binVal .div 1 2 == some 0
#guard admitted (mk (.ret (.bin .div (.lit 1) (.lit 2)))) && (hostRef (mk (.ret (.bin .div (.lit 1) (.lit 2)))) F [] H0).out == .ok 0
#guard hostTgt shippedW (mk (.ret (.bin .div (.lit 1) (.lit 2)))) F [] H0 == hostRef (mk (.ret (.bin .div (.lit 1) (.lit 2)))) F [] H0
#guard hostRef (mk (.store 1 (.lit 0) (.bin .div (.lit 1) (.lit 2)))) F [] H0 == ⟨.ok 0, [[1,2,3],[0,7,7]], [⟨1,0,0⟩]⟩
-- ... and CONTROL FLOW on a quotient is the model's too (Codex C4 r2 SHOULD-FIX; lock revision 3): `if 1 / 2: raise
-- ValueError` RAISES in CPython (0.5 is truthy) but both evaluators take the false branch and return normally; `if 1 / 2:
-- out[0] = 9` stores in CPython and makes NO store (empty trace) in both evaluators. So exception occurrence, the trace
-- shape and the caller-visible lists are bounded by the abstraction as well, not only the values.
#guard admitted (mk (.seq (.ite (.bin .div (.lit 1) (.lit 2)) (.raise .valueError) .skip) (.ret (.lit 0))))
#guard (hostRef (mk (.seq (.ite (.bin .div (.lit 1) (.lit 2)) (.raise .valueError) .skip) (.ret (.lit 0)))) F [] H0).out == .ok 0
#guard hostTgt shippedW (mk (.seq (.ite (.bin .div (.lit 1) (.lit 2)) (.raise .valueError) .skip) (.ret (.lit 0)))) F [] H0 == hostRef (mk (.seq (.ite (.bin .div (.lit 1) (.lit 2)) (.raise .valueError) .skip) (.ret (.lit 0)))) F [] H0
#guard admitted (mk (.seq (.ite (.bin .div (.lit 1) (.lit 2)) (.store 1 (.lit 0) (.lit 9)) .skip) (.ret (.lit 0))))
#guard hostRef (mk (.seq (.ite (.bin .div (.lit 1) (.lit 2)) (.store 1 (.lit 0) (.lit 9)) .skip) (.ret (.lit 0)))) F [] H0 == ⟨.ok 0, [[1,2,3],[7,7,7]], []⟩
#guard hostTgt shippedW (mk (.seq (.ite (.bin .div (.lit 1) (.lit 2)) (.store 1 (.lit 0) (.lit 9)) .skip) (.ret (.lit 0)))) F [] H0 == hostRef (mk (.seq (.ite (.bin .div (.lit 1) (.lit 2)) (.store 1 (.lit 0) (.lit 9)) .skip) (.ret (.lit 0)))) F [] H0
-- ... and the RAISE channel itself when a quotient reaches it (Fable C4 r3 BLOCKER; lock revision 4): a quotient-valued
-- DIVISOR, `return 1 / (1 / 2)`, is `1 / 0` in the model (`.exc .zeroDivisionError` in BOTH evaluators) where CPython
-- returns 2.0; a quotient-guarded ÷0, `if 1 / 2: return 1 / 0` then `return 0`, returns 0 in both where CPython raises.
#guard admitted (mk (.ret (.bin .div (.lit 1) (.bin .div (.lit 1) (.lit 2)))))
#guard (hostRef (mk (.ret (.bin .div (.lit 1) (.bin .div (.lit 1) (.lit 2))))) F [] H0).out == .exc .zeroDivisionError
#guard hostTgt shippedW (mk (.ret (.bin .div (.lit 1) (.bin .div (.lit 1) (.lit 2))))) F [] H0 == hostRef (mk (.ret (.bin .div (.lit 1) (.bin .div (.lit 1) (.lit 2))))) F [] H0
#guard admitted (mk (.seq (.ite (.bin .div (.lit 1) (.lit 2)) (.ret (.bin .div (.lit 1) (.lit 0))) .skip) (.ret (.lit 0))))
#guard (hostRef (mk (.seq (.ite (.bin .div (.lit 1) (.lit 2)) (.ret (.bin .div (.lit 1) (.lit 0))) .skip) (.ret (.lit 0)))) F [] H0).out == .ok 0
#guard hostTgt shippedW (mk (.seq (.ite (.bin .div (.lit 1) (.lit 2)) (.ret (.bin .div (.lit 1) (.lit 0))) .skip) (.ret (.lit 0)))) F [] H0 == hostRef (mk (.seq (.ite (.bin .div (.lit 1) (.lit 2)) (.ret (.bin .div (.lit 1) (.lit 0))) .skip) (.ret (.lit 0)))) F [] H0
#guard (hostRef wReraise F [] H0).out == .ok (-2)
#guard hostRef wEsc F [] H0 == ⟨.exc (.user 0), [[1,2,3],[7,5,7]], [⟨1,1,5⟩]⟩
#guard (hostRef wEsc2 F [] H0).out == .exc (.user 1)
#guard admittedBuiltins.all (fun k => hostRef (wRaise k) F [] H0 == ⟨.exc k, H0, []⟩)
-- the code-10 witnesses (CPython: `AttributeError.__mro__` = AttributeError, Exception, BaseException, object)
#guard hostRef wAttrEsc F [] H0 == ⟨.exc .attributeError, [[1,2,3],[7,5,7]], [⟨1,1,5⟩]⟩
#guard (hostRef wAttrCaught F [] H0).out == .ok (-1)
#guard (hostRef wAttrExc F [] H0).out == .ok (-2)
#guard (hostRef wAttrMiss F [] H0).out == .exc .attributeError
#guard isSub [] .attributeError .exception && !isSub [] .attributeError .lookupError
-- the #565 generated-site witnesses (CPython 3.14.7: `[1,2,3][3]` IndexError; `1 / 0` ZeroDivisionError)
#guard hostRef wGenEsc F [] H0 == ⟨.exc .indexError, H0, []⟩
#guard (hostRef wGenCaught F [] H0).out == .ok (-1)
#guard hostRef wGenStore F [] H0 == ⟨.exc .indexError, H0, []⟩
#guard (hostRef wGenDiv F [0] H0).out == .ok (-3)
#guard (hostRef wGenMiss F [] H0).out == .exc .indexError
#guard (hostRef wGenUser F [] H0).out == .exc .indexError

/-! ### The tables, pinned literal by literal (B2) -/
-- the SCALAR glue literal carries exactly the codes 1..9, the STR glue and the server exactly 1..10, in order
#guard (glueBuiltinNames false).map (·.1) == [1, 2, 3, 4, 5, 6, 7, 8, 9]
#guard (glueBuiltinNames true).map (·.1) == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
#guard serverBuiltinNames.map (·.1) == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
-- codegen ↔ glue, pairwise at every code 1..10 (incl. OverflowError 9, not WASM-raisable; AttributeError 10, A4-E)
#guard (glueBuiltinNames true).all (fun (c, k) => builtinCode k == some c)
#guard serverBuiltinNames.all (fun (c, k) => builtinCode k == some c)
#guard (List.range 10).all (fun i => builtinCode (lookupName (glueBuiltinNames true) (i + 1)) == some (i + 1))
#guard builtinCode .attributeError == some 10
-- the cross-copy pin (Lean twin of tests/pythscribe/test_server_err_code_508.py, which parses the bridge's
-- SOURCE -- row 10 included); R-A4-55 on the table: a scalar module's glue is the server table minus row 10
#guard glueBuiltinNames true == serverBuiltinNames
#guard glueBuiltinNames false == serverBuiltinNames.take 9
-- the `|| 'Exception'` fallback a scalar glue takes at code 10 (never reached: no scalar kernel raises it)
#guard lookupName (glueBuiltinNames false) 10 == .exception
#guard hostDecode .glue true [] 10 == .attributeError && hostDecode .server false [] 10 == .attributeError
-- user codes: registration order from 100, codegen side == host side
#guard shippedCode [(1, .user 0), (0, .indexError)] (.user 0) == 100
#guard shippedCode [(1, .user 0), (0, .indexError)] (.user 1) == 101
#guard customNames [(1, .user 0), (0, .indexError)] == [(100, .user 0), (101, .user 1)]
-- the anti-vacuity of the separation: the permuted literal really is a different table
#guard glueSwappedNames != glueFixedNames
-- H4 at code 10: the str-kernel handler name catches exactly its own code; another name does not
#guard tgtMatches shippedW [] [.attributeError] 10 && !tgtMatches shippedW [] [.valueError, .indexError] 10
#guard tgtMatches shippedW [] [.exception] 10 && !tgtMatches shippedW [] [.attributeError] 1
-- #565: the generated codes the shipped sites set (the reviewer's witness: `xs[3]` sets 35, main set 3)
#guard siteCode .listLoad == 35 && siteCode .listStore == 36 && siteCode .div == 33
#guard (runTgt shippedW wGenEsc F [] H0).2.err == 35 && (runTgt mainSitesW wGenEsc F [] H0).2.err == 3
#guard (runTgt shippedW wGenStore F [] H0).2.err == 36
-- every division-cell entry (int `//` `%`, int `/`, float cells) carries the one class the model's `div` stands for
#guard [genIntDivmodZero, genIntTrueDivZero, genFloatDivZero].all (fun c => genRaiseRows.contains (c, .zeroDivisionError))
-- the generated rows: 30 distinct codes in 32..99 (sweep5r: + 66 / 67, the engine helpers' missing-value raises),
-- none a class code or a user code; each host decodes each one
#guard genRaiseRows.length == 30
#guard genRaiseRows.all (fun (c, _) => 32 ≤ c && c < 100)
#guard [HostArm.glue, .server].all (fun a => [false, true].all (fun s =>
  genRaiseRows.all (fun (c, k) => hostDecode a s [(0, .indexError)] c == k)))
-- H4g at the witness codes: `except IndexError` / `except Exception` / bare catch 35; `except ValueError` and a user
-- subclass of IndexError do not; `except ZeroDivisionError` catches 33 and not 35
#guard tgtMatches shippedW [] [.indexError] 35 && tgtMatches shippedW [] [.indexError] 36
#guard tgtMatches shippedW [] [.exception] 35 && tgtMatches shippedW [] [] 35
#guard !tgtMatches shippedW [] [.valueError] 35 && !tgtMatches shippedW [(0, .indexError)] [.user 0] 35
#guard tgtMatches shippedW [] [.zeroDivisionError] 33 && !tgtMatches shippedW [] [.zeroDivisionError] 35

/-! ### The shipped world agrees with CPython on every witness (H6 at the witnesses) -/
#guard [w515, w515p, wHang, wTryCall, w445, wTryStore, wNested, wTuple, wExc, wSub, wSubRev,
        wHClear, wReraise, wEsc, wEsc2].all (fun P => hostTgt shippedW P F [] H0 == hostRef P F [] H0)
-- both hosts (server arm = the #585 contract) on the escape witnesses, every builtin raise and the code-10 witnesses
#guard [HostArm.glue, .server].all (fun a =>
  ([wEsc, wEsc2, wAttrEsc, wAttrCaught, wAttrExc, wAttrMiss] ++ admittedBuiltins.map wRaise).all
    (fun P => hostTgt (shippedOn a) P F [] H0 == hostRef P F [] H0))
#guard hostTgt shippedW wOrd F [0] [[1,2,3]] == hostRef wOrd F [0] [[1,2,3]]
-- the #565 generated-site witnesses on both hosts
#guard [HostArm.glue, .server].all (fun a =>
  [wGenEsc, wGenCaught, wGenStore, wGenMiss, wGenUser].all (fun P => hostTgt (shippedOn a) P F [] H0 == hostRef P F [] H0)
  && hostTgt (shippedOn a) wGenDiv F [0] H0 == hostRef wGenDiv F [0] H0)
-- and at EVERY fuel up to F on the loop witness (lock-step fuel, incl. the timeout arm)
#guard (List.range 60).all (fun f => hostTgt shippedW wHang f [] H0 == hostRef wHang f [] H0)
-- no store with a pending error on any witness (H3 at the witnesses)
#guard [w515, w515p, wHang, wTryCall, w445, wTryStore, wNested, wTuple, wExc, wSub, wSubRev,
        wHClear, wReraise].all (fun P => (runTgt shippedW P F [] H0).2.tr.all (·.2 == 0))

/-! ### The mutant panel: discriminating witness RED, near-miss GREEN -/

-- M1 POST_CALL_CHECK_OFF (outcome): CPython ok -1 (the handler runs); the mutant takes the try
-- body's normal exit with the code still set → the host raises IndexError.
#guard (hostTgt postCallOffW wTryCall F [] H0).out == .exc .indexError
#guard hostTgt postCallOffW w445 F [] H0 == hostRef w445 F [] H0          -- near-miss: no call
-- M2 POST_CALL_CHECK_OFF (the hang): CPython IndexError; the mutant loops on the sentinel 0.
#guard (hostTgt postCallOffW wHang F [] H0).out == .timeout
-- M3 POST_CALL_CHECK_OFF (C5): `out[0] = 99` lands AFTER the raise (the exact v0.2.9 NC_RED row).
#guard hostTgt postCallOffW w515 F [] H0 == ⟨.exc .indexError, [[1,2,3],[99,7,7]], [⟨1,0,99⟩]⟩
#guard (runTgt postCallOffW w515 F [] H0).2.tr.map (·.2) == [35]
-- M4 RAISE_FALLTHROUGH_IN_TRY (outcome): x = placeholder 0, the try exits normally with the code
-- set → IndexError where CPython returns 5. (Placeholder-push INFIDELITY: the model continues
-- with value 0 at the expression site; the shipped mutant pushes a typed placeholder and keeps
-- running the rest of the STATEMENT. Same observable on these witnesses; M4/M5 are refuted
-- worlds, so the gap cannot make a shipped claim pass.)
#guard (hostTgt fallthroughW w445 F [] H0).out == .exc .indexError
#guard hostTgt fallthroughW w515 F [] H0 == hostRef w515 F [] H0        -- near-miss: no try
-- M5 RAISE_FALLTHROUGH_IN_TRY (C5): the placeholder is STORED into `out` with the code pending.
#guard (runTgt fallthroughW wTryStore F [] H0).2.tr.map (·.2) == [35]
-- M6 the BASE / frozen lowering: the #445 value 0 (CPython 5) — silent wrong value.
#guard (hostTgt legacyW w445 F [] H0).out == .ok 0
-- M7 NESTED_TRY_RETURN: the outer handler is bypassed → IndexError where CPython returns -1.
#guard (hostTgt nestedReturnW wNested F [] H0).out == .exc .indexError
#guard hostTgt nestedReturnW wTryCall F [] H0 == hostRef wTryCall F [] H0  -- near-miss: one try
-- M8 tuple catch-all: `except (ValueError, KeyError)` swallows IndexError.
#guard (hostTgt tupleCatchAllW wTuple F [] H0).out == .ok (-1)
#guard hostTgt tupleCatchAllW wTryCall F [] H0 == hostRef wTryCall F [] H0 -- near-miss: 1 name
-- M9 F-EXC-2 shared code: `except RuntimeError` catches `raise Exception`.
#guard (hostTgt sharedCodeW wExc F [] H0).out == .ok (-1)
#guard sharedCode [] .exception == sharedCode [] .runtimeError
#guard hostTgt sharedCodeW wTuple F [] H0 == hostRef wTuple F [] H0       -- near-miss
-- M10 exact-code-only: `except IndexError` misses `raise E` (E ⊂ IndexError).
#guard (hostTgt exactOnlyW wSub F [] H0).out == .exc (.user 0)
#guard hostTgt exactOnlyW wSubRev F [] H0 == hostRef wSubRev F [] H0      -- near-miss
-- M11 swapped issubclass: `except E` catches the base IndexError. (An APPROXIMATE one-line-slip
-- model: `.swapped` walks h's ANCESTORS instead of k's chain — it stands for the shipped
-- `codes_caught_by` argument swap, not a transliteration of a specific shipped mutant.)
#guard (hostTgt swappedW wSubRevR F [] H0).out == .ok (-1)
#guard (hostRef wSubRevR F [] H0).out == .exc .indexError && admitted wSubRevR
#guard hostTgt swappedW wTryCall F [] H0 == hostRef wTryCall F [] H0      -- near-miss: exact name
-- M12 handler that does not clear the code: the handled error is re-raised at the host, and the
-- handler's store runs with the code pending.
#guard (hostTgt handlerNoClearW wHClear F [] H0).out == .exc .indexError
#guard (runTgt handlerNoClearW wHClear F [] H0).2.tr.map (·.2) == [35]
-- M13 assign_target_before_rhs: IndexError where CPython raises ZeroDivisionError (kind).
#guard (hostTgt targetFirstW wOrd F [0] [[1,2,3]]).out == .exc .indexError
#guard hostTgt targetFirstW w515 F [] H0 == hostRef w515 F [] H0          -- near-miss
-- M14 raise before write-back: CPython keeps `out[1] = 5` (made before the raise); dropped.
#guard (hostTgt raiseBeforeWBW w515p F [] H0).heap == H0
#guard (hostRef w515p F [] H0).heap == [[1,2,3],[7,5,7]]
#guard hostTgt raiseBeforeWBW wTryCall F [] H0 == hostRef wTryCall F [] H0 -- near-miss: no raise
-- M15 permuted host literal (1/2 swapped): `raise ValueError` is reported as TypeError.
#guard (hostTgt glueSwappedW (wRaise .valueError) F [] H0).out == .exc .typeError
#guard (hostRef (wRaise .valueError) F [] H0).out == .exc .valueError
#guard hostTgt glueSwappedW (wRaise .indexError) F [] H0 == hostRef (wRaise .indexError) F [] H0
                                                                     -- near-miss: code 3 untouched
#guard glueSwappedW.decode false [] (glueSwappedW.code [] .valueError) == .typeError  -- H5' RED
-- M16 the PRE-#585 server (historical, #585): the escaping user class is reported as a generic Exception
-- (the pre-raise write IS kept — only the kind axis is wrong).
#guard (hostTgt serverTodayW wEsc F [] H0).out == .exc .exception
#guard (hostTgt serverTodayW wEsc F [] H0).heap == (hostRef wEsc F [] H0).heap
#guard hostTgt serverTodayW (wRaise .keyError) F [] H0 == hostRef (wRaise .keyError) F [] H0
                                                                     -- near-miss: builtins fine
-- M17 the PRE-A4-E glue (no row 10) on a str module: the escaping AttributeError is reported as a generic
-- Exception (the `|| 'Exception'` fallback; the pre-raise write IS kept -- only the kind axis is wrong).
#guard (hostTgt glueNoStrRowW wAttrEsc F [] H0).out == .exc .exception
#guard (hostTgt glueNoStrRowW wAttrEsc F [] H0).heap == (hostRef wAttrEsc F [] H0).heap
#guard (hostTgt glueNoStrRowW wAttrMiss F [] H0).out == .exc .exception
#guard hostTgt glueNoStrRowW wAttrCaught F [] H0 == hostRef wAttrCaught F [] H0  -- near-miss: caught in-kernel
#guard hostTgt glueNoStrRowW (wRaise .valueError) F [] H0 == hostRef (wRaise .valueError) F [] H0
                                                                     -- near-miss: a scalar module
#guard glueNoStrRowW.decode true [] (glueNoStrRowW.code [] .attributeError) == .exception  -- H5' RED
-- S5 the always-row glue: outcome-identical on every witness (no scalar kernel raises code 10) -- the
-- scalar side of R-A4-55 is NOT an outcome claim; its TABLE differs from the shipped scalar glue.
#guard glueStrRowAlwaysDecode false [] 10 == .attributeError && hostDecode .glue false [] 10 == .exception
#guard [wAttrEsc, wAttrMiss, wRaise .valueError, wEsc].all
  (fun P => hostTgt glueStrRowAlwaysW P F [] H0 == hostRef P F [] H0)

-- S4: a `customNames` in REVERSED registration order is a different host table (refuted by wEsc2).
/-- S4 (round-2 should-fix): the host custom rows enumerated in REVERSED registration order -- the
    numbering drift between emit.rs Step 5 and the bridge's enumeration that `wEsc2` (code 101) sees. -/
def customNamesRev (t : ClassTable) : List (Nat × Cls) := enumFrom 100 (t.map (·.1))
def glueRevDecode (s : Bool) (t : ClassTable) (c : Nat) : Cls :=
  lookupName (genRaiseRows ++ (glueBuiltinNames s ++ customNamesRev t)) c
def glueRevW : W := { shippedW with decode := glueRevDecode }
#guard (hostTgt glueRevW wEsc2 F [] H0).out == .exc (.user 0)
#guard (hostRef wEsc2 F [] H0).out == .exc (.user 1)
#guard hostTgt glueRevW wEsc F [] H0 == hostRef wEsc F [] H0      -- near-miss: one class, no order
-- M18 (#565) `codes_caught_by` without the generated leg: `except IndexError` misses `xs[3]` (CPython: -1)
#guard (hostTgt genUncaughtW wGenCaught F [] H0).out == .exc .indexError
#guard (hostTgt genUncaughtW wGenDiv F [0] H0).out == .exc .zeroDivisionError
#guard hostTgt genUncaughtW wSub F [] H0 == hostRef wSub F [] H0   -- near-miss: a user raise (class code)
-- M19 (#565) the pre-#565 host table: the uncaught generated IndexError is reported as a generic Exception
#guard (hostTgt preGenHostW wGenEsc F [] H0).out == .exc .exception
#guard (hostTgt preGenHostW wGenStore F [] H0).out == .exc .exception
#guard hostTgt preGenHostW wGenCaught F [] H0 == hostRef wGenCaught F [] H0   -- near-miss: caught in-kernel
#guard hostTgt preGenHostW (wRaise .indexError) F [] H0 == hostRef (wRaise .indexError) F [] H0
                                                                     -- near-miss: a user raise keeps code 3
-- M20 (#565) main's site codes: class-level outcome-identical on the witnesses (the class axis cannot see it), the
-- code differs (3 vs 35) and the site law refutes it
#guard [wGenEsc, wGenCaught, wGenStore, wGenMiss, w445, wNested].all (fun P => hostTgt mainSitesW P F [] H0 == hostRef P F [] H0)

/-! ## 10. The refutations (each closed by its §9 witness: kernel `decide`, no native evaluation) -/

theorem postCallOff_stub_fails : ¬ OutcomePreserves postCallOffW := by
  intro h
  have := h wTryCall (by decide) 30 [] H0
  revert this; decide +kernel
/-- M2, POINTWISE (S1): on the loop witness the mutant does not terminate where CPython raises —
    a different refutation from M1's (the outcome is `.timeout`, not a wrong value). -/
theorem postCallOff_hang_stub_fails :
    (hostTgt postCallOffW wHang F [] H0).out = .timeout ∧
    (hostRef wHang F [] H0).out = .exc .indexError := by
  decide +kernel
theorem postCallOff_effect_stub_fails : ¬ NoEffectAfterRaise postCallOffW := by
  intro h
  have := h w515 (by decide) 30 [] H0 (⟨1, 0, 99⟩, 35) (by decide +kernel)
  revert this; decide
theorem fallthroughInTry_stub_fails : ¬ OutcomePreserves fallthroughW := by
  intro h
  have := h w445 (by decide) 30 [] H0
  revert this; decide +kernel
theorem fallthroughInTry_effect_stub_fails : ¬ NoEffectAfterRaise fallthroughW := by
  intro h
  have := h wTryStore (by decide) 30 [] H0 (⟨1, 0, 0⟩, 35) (by decide +kernel)
  revert this; decide
theorem legacyLowering_stub_fails : ¬ OutcomePreserves legacyW := by
  intro h
  have := h w445 (by decide) 30 [] H0
  revert this; decide +kernel
theorem nestedTryReturn_stub_fails : ¬ OutcomePreserves nestedReturnW := by
  intro h
  have := h wNested (by decide) 30 [] H0
  revert this; decide +kernel
theorem tupleCatchAll_stub_fails : ¬ MatchFaithful tupleCatchAllW ∧ ¬ OutcomePreserves tupleCatchAllW := by
  constructor
  · intro h
    have := h false [] [.valueError, .keyError] .indexError (by decide) (by decide) (by decide)
    revert this; decide +kernel
  · intro h
    have := h wTuple (by decide) 30 [] H0
    revert this; decide +kernel
theorem sharedCode_stub_fails : ¬ MatchFaithful sharedCodeW ∧ ¬ OutcomePreserves sharedCodeW := by
  constructor
  · intro h
    have := h false [] [.runtimeError] .exception (by decide) (by decide) (by decide)
    revert this; decide +kernel
  · intro h
    have := h wExc (by decide) 30 [] H0
    revert this; decide +kernel
theorem exactCodeOnly_stub_fails : ¬ MatchFaithful exactOnlyW ∧ ¬ OutcomePreserves exactOnlyW := by
  constructor
  · intro h
    have := h false [(0, .indexError)] [.indexError] (.user 0) (by decide) (by decide) (by decide)
    revert this; decide +kernel
  · intro h
    have := h wSub (by decide) 30 [] H0
    revert this; decide +kernel
theorem swappedSubclass_stub_fails : ¬ MatchFaithful swappedW ∧ ¬ OutcomePreserves swappedW := by
  constructor
  · intro h
    have := h false [(0, .indexError)] [.user 0] .indexError (by decide) (by decide) (by decide)
    revert this; decide +kernel
  · intro h
    have := h wSubRevR (by decide) 30 [] H0
    revert this; decide +kernel
theorem handlerNoClear_stub_fails :
    ¬ OutcomePreserves handlerNoClearW ∧ ¬ NoEffectAfterRaise handlerNoClearW := by
  constructor
  · intro h
    have := h wHClear (by decide) 30 [] H0
    revert this; decide +kernel
  · intro h
    have := h wHClear (by decide) 30 [] H0 (⟨1, 0, -1⟩, 35) (by decide +kernel)
    revert this; decide
theorem targetBeforeRhs_stub_fails : ¬ OutcomePreserves targetFirstW := by
  intro h
  have := h wOrd (by decide) 30 [0] [[1, 2, 3]]
  revert this; decide +kernel
theorem raiseBeforeWriteBack_stub_fails : ¬ EffectsPreserves raiseBeforeWBW := by
  intro h
  have := (h w515p (by decide) 30 [] H0).2
  revert this; decide +kernel
/-- M15: a permuted host literal breaks the cross-table law AND the outcome. -/
theorem glueTableSwap_stub_fails : ¬ DecodeFaithful glueSwappedW ∧ ¬ OutcomePreserves glueSwappedW := by
  constructor
  · intro h
    have := h false [] .valueError (by decide) (by decide)
    revert this; decide +kernel
  · intro h
    have := h (wRaise .valueError) (by decide) 30 [] H0
    revert this; decide +kernel
/-- M16 (the #585 defect, HISTORICAL pre-#585 server): its decode breaks the cross-table law AND the
    outcome. -/
theorem serverToday_stub_fails : ¬ DecodeFaithful serverTodayW ∧ ¬ OutcomePreserves serverTodayW := by
  constructor
  · intro h
    have := h false [(0, .indexError)] (.user 0) (by decide) (by decide)
    revert this; decide +kernel
  · intro h
    have := h wEsc (by decide) 30 [] H0
    revert this; decide +kernel
/-- M17 (A4-E, lock revision 1): the pre-A4-E glue (no row 10) on a str module breaks the cross-table law
    AND the outcome -- the escaping `AttributeError` is reported as a generic `Exception`. -/
theorem glueNoStrRow_stub_fails : ¬ DecodeFaithful glueNoStrRowW ∧ ¬ OutcomePreserves glueNoStrRowW := by
  constructor
  · intro h
    have := h true [] .attributeError (by decide) (by decide)
    revert this; decide +kernel
  · intro h
    have := h wAttrEsc (by decide) 30 [] H0
    revert this; decide +kernel
/-- Separation: M14 keeps the OUTCOME (so C1∧C3∧C4 alone cannot see it; C5 is load-bearing). -/
theorem raiseBeforeWriteBack_outcome_blind : OutcomePreserves raiseBeforeWBW := by
  intro P hP fuel args heap0
  exact (hostTgt_out_eq raiseBeforeWBW ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl⟩
    (hostDecode_faithful .glue) (hostDecode_gen .glue) P hP fuel args heap0).1
/-- Separation: M3's world is outcome-correct on `w515` — only the effect axis refutes it there. -/
theorem postCallOff_w515_outcome_blind :
    (hostTgt postCallOffW w515 F [] H0).out = (hostRef w515 F [] H0).out := by
  decide +kernel
/-- S5 (A4-E): the always-row glue decodes every admitted class (a str module's table serves a scalar
    module's names too: admission is monotone in the kind). -/
theorem glueStrRowAlways_decodeFaithful : DecodeFaithful glueStrRowAlwaysW := by
  intro s t k ht hk
  exact hostDecode_faithful .glue true t k ht (clsOK_mono s t k hk)
/-- Separation S5 (A4-E): emitting row 10 for EVERY module keeps the OUTCOME on every admitted kernel --
    no scalar-module kernel raises code 10 -- so the scalar side of R-A4-55 ("every other glue is
    byte-identical") is outside this file's outcome claims: it is a TABLE pin here (§9) and the A4-E
    glue-bytes gate in the shipped tests. -/
theorem glueStrRowAlways_outcome_blind : OutcomePreserves glueStrRowAlwaysW := by
  intro P hP fuel args heap0
  exact (hostTgt_out_eq glueStrRowAlwaysW ⟨rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl⟩
    glueStrRowAlways_decodeFaithful (fun _ t c k ht h => hostDecode_gen .glue true t c k ht h) P hP fuel args heap0).1

/-- M18 (#565): `codes_caught_by` without its generated leg breaks the generated-match law AND the outcome. -/
theorem genUncaught_stub_fails : ¬ GenMatchFaithful genUncaughtW ∧ ¬ OutcomePreserves genUncaughtW := by
  constructor
  · intro h
    have := h false [] [.indexError] genListIndex .indexError (by decide) (by decide) (by decide) (by decide)
    revert this; decide +kernel
  · intro h
    have := h wGenCaught (by decide) 30 [] H0
    revert this; decide +kernel
/-- M19 (#565): the pre-#565 host table breaks the generated cross-table law AND the outcome. -/
theorem preGenHost_stub_fails : ¬ GenDecodeFaithful preGenHostW ∧ ¬ OutcomePreserves preGenHostW := by
  constructor
  · intro h
    have := h false [] genListIndex .indexError (by decide) (by decide)
    revert this; decide +kernel
  · intro h
    have := h wGenEsc (by decide) 30 [] H0
    revert this; decide +kernel
/-- M20 (#565): main's site codes (the class code at a generated site) break the site law. -/
theorem mainSites_stub_fails : ¬ SiteCodes mainSitesW := by
  intro h
  have := h .listLoad
  revert this; decide

/-! ## 11. Axiom pins (phase 2) -- per-declaration `#print axioms`, build-checked by `#guard_msgs`, for EVERY
declared theorem of this module (the SET statements, the refutations AND the §6b infrastructure, so a change in any
proof's trust base is visible). Laws: `[propext, Quot.sound]` or `[propext]` -- `Classical.choice` appears NOWHERE
(see the header: the `natReflBEq` instance + the three `simp`-free proofs); refutations: `[propext]` /
`[propext, Quot.sound]` (kernel `decide`); no `native_decide` (`Lean.ofReduceBool` would be RED here and at the
whole-tree gate). -/

/-- info: 'ExcPropagation.beq_comm_cls' depends on axioms: [propext] -/
#guard_msgs in #print axioms beq_comm_cls

/-- info: 'ExcPropagation.ancOf_nil_user' depends on axioms: [propext] -/
#guard_msgs in #print axioms ancOf_nil_user

/-- info: 'ExcPropagation.ancOf_cons_user' depends on axioms: [propext] -/
#guard_msgs in #print axioms ancOf_cons_user

/-- info: 'ExcPropagation.ancOf_builtin' depends on axioms: [propext] -/
#guard_msgs in #print axioms ancOf_builtin

/-- info: 'ExcPropagation.builtinAnc_length' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms builtinAnc_length

/-- info: 'ExcPropagation.ancOf_length' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms ancOf_length

/-- info: 'ExcPropagation.builtinAnc_countP' depends on axioms: [propext] -/
#guard_msgs in #print axioms builtinAnc_countP

/-- info: 'ExcPropagation.ancOf_countP' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms ancOf_countP

/-- info: 'ExcPropagation.tblBase_cons' depends on axioms: [propext] -/
#guard_msgs in #print axioms tblBase_cons

/-- info: 'ExcPropagation.tblOK_cons' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms tblOK_cons

/-- info: 'ExcPropagation.tblBase_user_mem' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms tblBase_user_mem

/-- info: 'ExcPropagation.parent_eq_head' depends on axioms: [propext] -/
#guard_msgs in #print axioms parent_eq_head

/-- info: 'ExcPropagation.builtinAnc_cons' depends on axioms: [propext] -/
#guard_msgs in #print axioms builtinAnc_cons

/-- info: 'ExcPropagation.builtinParent_notUser' depends on axioms: [propext] -/
#guard_msgs in #print axioms builtinParent_notUser

/-- info: 'ExcPropagation.ancOf_parent' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms ancOf_parent

/-- info: 'ExcPropagation.inDom_parent' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms inDom_parent

/-- info: 'ExcPropagation.clsOK_inDom' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms clsOK_inDom

/-- info: 'ExcPropagation.clsOK_mono' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms clsOK_mono

/-- info: 'ExcPropagation.isSubF_spec' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms isSubF_spec

/-- info: 'ExcPropagation.userChain_builtin' depends on axioms: [propext] -/
#guard_msgs in #print axioms userChain_builtin

/-- info: 'ExcPropagation.builtinAnc_not_contains' depends on axioms: [propext] -/
#guard_msgs in #print axioms builtinAnc_not_contains

/-- info: 'ExcPropagation.userChain_spec' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms userChain_spec

/-- info: 'ExcPropagation.posIn_inj' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms posIn_inj

/-- info: 'ExcPropagation.clsOK_user_mem' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms clsOK_user_mem

/-- info: 'ExcPropagation.shippedCode_user' depends on axioms: [propext] -/
#guard_msgs in #print axioms shippedCode_user

/-- info: 'ExcPropagation.shippedCode_builtin_lt' depends on axioms: [propext] -/
#guard_msgs in #print axioms shippedCode_builtin_lt

/-- info: 'ExcPropagation.shippedCode_injective_aux' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms shippedCode_injective_aux

/-- info: 'ExcPropagation.enumFrom_find' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms enumFrom_find

/-- info: 'ExcPropagation.hostBuiltinNames_lt' does not depend on any axioms -/
#guard_msgs in #print axioms hostBuiltinNames_lt

/-- info: 'ExcPropagation.builtinNames_find_none' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms builtinNames_find_none

/-- info: 'ExcPropagation.hostTable_eq' does not depend on any axioms -/
#guard_msgs in #print axioms hostTable_eq

/-- info: 'ExcPropagation.hostBuiltin_lookup' depends on axioms: [propext] -/
#guard_msgs in #print axioms hostBuiltin_lookup

/-- info: 'ExcPropagation.hostDecode_faithful' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms hostDecode_faithful

/-- info: 'ExcPropagation.clsOK_user_cons' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms clsOK_user_cons

/-- info: 'ExcPropagation.isSub_spec' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms isSub_spec

/-- info: 'ExcPropagation.exception_mem_ancOf' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms exception_mem_ancOf

/-- info: 'ExcPropagation.isSub_exception' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms isSub_exception

/-- info: 'ExcPropagation.caughtBy_chain_spec' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms caughtBy_chain_spec

/-- info: 'ExcPropagation.tgtMatches_shipped' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms tgtMatches_shipped

/-- info: 'ExcPropagation.toT_loc' does not depend on any axioms -/
#guard_msgs in #print axioms toT_loc

/-- info: 'ExcPropagation.toT_heap' does not depend on any axioms -/
#guard_msgs in #print axioms toT_heap

/-- info: 'ExcPropagation.toT_err' does not depend on any axioms -/
#guard_msgs in #print axioms toT_err

/-- info: 'ExcPropagation.toT_tr' does not depend on any axioms -/
#guard_msgs in #print axioms toT_tr

/-- info: 'ExcPropagation.toT_setLoc' does not depend on any axioms -/
#guard_msgs in #print axioms toT_setLoc

/-- info: 'ExcPropagation.toT_setErr' does not depend on any axioms -/
#guard_msgs in #print axioms toT_setErr

/-- info: 'ExcPropagation.shippedOn_shipped' depends on axioms: [propext] -/
#guard_msgs in #print axioms shippedOn_shipped

/-- info: 'ExcPropagation.shippedW_shipped' depends on axioms: [propext] -/
#guard_msgs in #print axioms shippedW_shipped

/-- info: 'ExcPropagation.shippedCode_ne_zero' depends on axioms: [propext] -/
#guard_msgs in #print axioms shippedCode_ne_zero

/-- info: 'ExcPropagation.funsOK_getD' depends on axioms: [propext] -/
#guard_msgs in #print axioms funsOK_getD

/-- info: 'ExcPropagation.sim' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms sim

/-- info: 'ExcPropagation.stOK_entry' depends on axioms: [propext] -/
#guard_msgs in #print axioms stOK_entry

/-- info: 'ExcPropagation.admitted_parts' depends on axioms: [propext] -/
#guard_msgs in #print axioms admitted_parts

/-- info: 'ExcPropagation.map_fst_tag' depends on axioms: [propext] -/
#guard_msgs in #print axioms map_fst_tag

/-- info: 'ExcPropagation.map_fst_toT' depends on axioms: [propext] -/
#guard_msgs in #print axioms map_fst_toT

/-- info: 'ExcPropagation.hostTgt_out_eq' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms hostTgt_out_eq

/-- info: 'ExcPropagation.joint_preserved_aux' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms joint_preserved_aux

/-- info: 'ExcPropagation.noEffect_aux' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms noEffect_aux

/-- info: 'ExcPropagation.err_zero_aux' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms err_zero_aux

/-- info: 'ExcPropagation.excOutcome_preserved' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms excOutcome_preserved

/-- info: 'ExcPropagation.excEffects_preserved' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms excEffects_preserved

/-- info: 'ExcPropagation.exc_noEffectAfterRaise' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms exc_noEffectAfterRaise

/-- info: 'ExcPropagation.shippedMatch_iff_isinstance' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms shippedMatch_iff_isinstance

/-- info: 'ExcPropagation.shippedCode_injective' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms shippedCode_injective

/-- info: 'ExcPropagation.decode_shippedCode' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms decode_shippedCode

/-- info: 'ExcPropagation.shipped_err_zero_of_norm' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms shipped_err_zero_of_norm

/-- info: 'ExcPropagation.exc_joint_preserved' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms exc_joint_preserved

/-- info: 'ExcPropagation.host_faces_iff_eq' does not depend on any axioms -/
#guard_msgs in #print axioms host_faces_iff_eq

/-- info: 'ExcPropagation.postCallOff_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms postCallOff_stub_fails

/-- info: 'ExcPropagation.postCallOff_hang_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms postCallOff_hang_stub_fails

/-- info: 'ExcPropagation.postCallOff_effect_stub_fails' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms postCallOff_effect_stub_fails

/-- info: 'ExcPropagation.fallthroughInTry_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms fallthroughInTry_stub_fails

/-- info: 'ExcPropagation.fallthroughInTry_effect_stub_fails' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms fallthroughInTry_effect_stub_fails

/-- info: 'ExcPropagation.legacyLowering_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms legacyLowering_stub_fails

/-- info: 'ExcPropagation.nestedTryReturn_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms nestedTryReturn_stub_fails

/-- info: 'ExcPropagation.tupleCatchAll_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms tupleCatchAll_stub_fails

/-- info: 'ExcPropagation.sharedCode_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms sharedCode_stub_fails

/-- info: 'ExcPropagation.exactCodeOnly_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms exactCodeOnly_stub_fails

/-- info: 'ExcPropagation.swappedSubclass_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms swappedSubclass_stub_fails

/-- info: 'ExcPropagation.handlerNoClear_stub_fails' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms handlerNoClear_stub_fails

/-- info: 'ExcPropagation.targetBeforeRhs_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms targetBeforeRhs_stub_fails

/-- info: 'ExcPropagation.raiseBeforeWriteBack_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms raiseBeforeWriteBack_stub_fails

/-- info: 'ExcPropagation.glueTableSwap_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms glueTableSwap_stub_fails

/-- info: 'ExcPropagation.serverToday_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms serverToday_stub_fails

/-- info: 'ExcPropagation.raiseBeforeWriteBack_outcome_blind' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms raiseBeforeWriteBack_outcome_blind

/-- info: 'ExcPropagation.postCallOff_w515_outcome_blind' depends on axioms: [propext] -/
#guard_msgs in #print axioms postCallOff_w515_outcome_blind

/-- info: 'ExcPropagation.glueNoStrRow_stub_fails' depends on axioms: [propext] -/
#guard_msgs in #print axioms glueNoStrRow_stub_fails

/-- info: 'ExcPropagation.glueStrRowAlways_decodeFaithful' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms glueStrRowAlways_decodeFaithful

/-- info: 'ExcPropagation.glueStrRowAlways_outcome_blind' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms glueStrRowAlways_outcome_blind

-- #565 (lock revision 5): the generated-raise lemmas, laws and refutations

/-- info: 'ExcPropagation.genRows_range' does not depend on any axioms -/
#guard_msgs in #print axioms genRows_range

/-- info: 'ExcPropagation.genRows_unique' does not depend on any axioms -/
#guard_msgs in #print axioms genRows_unique

/-- info: 'ExcPropagation.genRows_find_none' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms genRows_find_none

/-- info: 'ExcPropagation.genRows_find' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms genRows_find

/-- info: 'ExcPropagation.shippedCode_out_gen' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms shippedCode_out_gen

/-- info: 'ExcPropagation.siteCode_row' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms siteCode_row

/-- info: 'ExcPropagation.clsOK_siteCls' depends on axioms: [propext] -/
#guard_msgs in #print axioms clsOK_siteCls

/-- info: 'ExcPropagation.genRow_notUser' depends on axioms: [propext] -/
#guard_msgs in #print axioms genRow_notUser

/-- info: 'ExcPropagation.hostDecode_gen' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms hostDecode_gen

/-- info: 'ExcPropagation.genCaughtBy_mem' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms genCaughtBy_mem

/-- info: 'ExcPropagation.genAny_false' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms genAny_false

/-- info: 'ExcPropagation.caughtBy_chain_not_gen' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms caughtBy_chain_not_gen

/-- info: 'ExcPropagation.tgtMatches_gen' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms tgtMatches_gen

/-- info: 'ExcPropagation.Rep_ne_zero' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms Rep_ne_zero

/-- info: 'ExcPropagation.tgtMatches_rep' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms tgtMatches_rep

/-- info: 'ExcPropagation.shippedSites_generated' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms shippedSites_generated

/-- info: 'ExcPropagation.shippedMatch_generated' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms shippedMatch_generated

/-- info: 'ExcPropagation.decode_generated' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms decode_generated

/-- info: 'ExcPropagation.genUncaught_stub_fails' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms genUncaught_stub_fails

/-- info: 'ExcPropagation.preGenHost_stub_fails' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms preGenHost_stub_fails

/-- info: 'ExcPropagation.mainSites_stub_fails' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in #print axioms mainSites_stub_fails

end ExcPropagation
