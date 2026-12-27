/-! # C2TypeRepr — full type-representation preservation (C2), post-#462 minimal Option B

**The claim.** The compiler preserves Python type-REPRESENTATION across the
lowering: a Python `int` lowers to a target value that reprs as an int, and a
Python `float` lowers to one that reprs as a float — **including the hard case
that motivated #451/#462: an integer-valued float (`8.0`) inside a container
still reprs as `8.0`, never `8`** — for scalars AND container elements
(list / tuple / dict), the untyped channel where the pre-fix model leaked.

**What shipped (the target model's referent).** MINIMAL OPTION B (#462),
merged to dev-main `6e990502` ("int/float fidelity via minimal Option B —
box only integer-valued floats"). The value model, `runtime/src/operators.js`
@ `6e990502`:
  * **int is UNTOUCHED** — the hybrid Number/bigint carrier: small ints
    (|n| ≤ `Number.MAX_SAFE_INTEGER`) are plain JS `number`
    (`ExprKind::IntLiteral` / `__norm()`, L456–457), large ints are `bigint`;
  * **a non-integer float stays a native `number`** — already
    `Number.isInteger`-distinguishable from every int;
  * **ONLY the ambiguous class is boxed**: an integer-valued float becomes
    `new PyFloat(v)` — `class PyFloat extends Number` with the `__pyfloat__`
    brand (L470–478); THE single box authority is
    `__pyF = (v) => (Number.isInteger(v) ? new PyFloat(v) : v)` (L481);
    `__pyJs` (L485) unboxes at native-JS sinks (C8's business, not C2's).
  * dispatch, `typeName`/`__opTypeName` (L13–27): `__pyfloat__ === true →
    "float"` FIRST, then `typeof`: `"number" → Number.isInteger ? "int" :
    "float"`, `"bigint" → "int"`;
  * `pyRepr`: the `__pyfloat__` branch (L1150) → `pyFormatFloat(valueOf)`
    (float display, whole values get `".0"`); the `number` branch
    (L1199–1202) → `Number.isInteger && |obj| ≤ MAX_SAFE → String(obj)` (int
    display), else `pyFormatFloat`; `bigint` → `String(obj)`; containers repr
    by mapping `pyRepr` over elements, so each element's own carrier travels.
The model's two knobs (`NumModel` = how int / integer-valued-float land in
JS; `ReprModel` = the repr native-integer-number arm) are exactly the
falsifiable parameters: B changed ONLY the value model (`lowFloat` boxes);
the repr `number` arm is byte-identical pre/post-fix. That the fix lives
entirely in the CARRIER is machine-checked below
(`preFixCarrier_cannot_repr` + `preservationC2` sharing the SAME `ReprModel`).

**The false world this file refutes (the discriminating witness).** The
pre-fix shipped model — this very branch's `runtime/src/operators.js` (no
`PyFloat`, no `__pyF`): integer-valued floats land as plain `number`,
carrier-identical to demoted small ints, and `pyRepr`'s number branch
(`Number.isInteger` heuristic — "a documented, accepted residual gap of the
A4 fix") gives them the int display. In that world an integer-valued float
in a container collapses: `[8.0]` → `[8]` — the exact shipped bug. This file
(a) refutes `C2Preserves` for that world at the exact witness `[8.0]`, and
(b) proves the information-loss fact: NO repr function on the pre-fix
carrier can be C2-faithful, because the pre-fix lowering CONFLATES `8` and
`8.0` before repr ever runs (`preFixCarrier_cannot_repr`) — the
machine-checked reason the fix had to change the VALUE MODEL (box the
ambiguous class) rather than patch `pyRepr`. Option B is the MINIMAL such
change: it boxes exactly the conflated class and nothing else
(`optionB_boxes_only_floats`, `lowerB_numI_inv`).

**Honesty tier — what is bound vs model-level.**
  * MODEL TIER, transliteration-bound: the target lowering + repr + tag
    dispatch are transliterations of the SHIPPED post-fix code,
    provenance-pinned to `6e990502` (files/lines above); the broken world is
    a transliteration of the pre-fix code literally in THIS branch's
    `runtime/src/`.
  * EMPIRICALLY EXECUTED on both real runtimes (node, 2026-08-21, recorded
    here):
      pre-fix  (this branch):  pyRepr([8.0]) = "[8]",  pyRepr(8.0) = "8",
                               pyRepr(Map{1:8.0}) = "{1: 8}";
      post-fix (`6e990502`):   pyRepr([__pyF(8)]) = "[8.0]",
                               pyRepr([8]) = "[8]",  pyRepr(8) = "8",
                               pyRepr(__pyF(8)) = "8.0",
                               pyRepr(9007199254740993n) = "9007199254740993",
                               pyRepr(Map{1:__pyF(8)}) = "{1: 8.0}",
                               pyRepr((__pyF(8),)) = "(8.0,)",
                               pyRepr([1, __pyF(2), 'a', true]) = "[1, 2.0, 'a', True]",
                               typeof __pyF(8) = "object" (boxed),
                               __pyF(3.14) NOT boxed (native number).
    CPython 3.12.7 pins for the reference (`reprRef`) are the `#guard`s
    below, each checked against a live `repr(...)` run (2026-08-21).
  * NOT independently shipping-bound FROM THIS FILE: the wave-14/15-style
    differential (real post-fix `pyths` vs CPython over a corpus) lives with
    the #462 fix branch itself — `behavioral_differential` green + the
    optB float-repr/int-repr suites at `6e990502`. The post-fix binary is
    NOT on this proof branch's ancestry, so this file states the
    correspondence and pins it by provenance + the recorded runs; re-running
    the differential against this model is the reviewer's cross-check, not a
    claim made here.

**Fragment scope (honest domain).**
  * Integer-valued floats are `pfloat (n : Int)` — the `Number.isInteger`
    hazard class, THE discriminating channel. Their display law
    `toString n ++ ".0"` models CPython's fixed-notation whole-float repr,
    i.e. |value| < 10^16; the scientific-notation switchover (`1e+16`,
    `1e+308`), `-0.0`, `inf`, `nan` are owned by `pyFormatFloat` — unchanged
    by the fix, out of model.
  * Non-integer floats are `pfloatX (d : String)` where `d` is CPython's
    shortest-repr digit string (e.g. "3.14"): they stay native `number`s
    under EVERY world (`__pyF` boxes iff integer-valued) and display via
    `pyFormatFloat`, which reproduces CPython's shortest-repr digits (V8
    `toExponential` — same dtoa class; empirically pinned, not proved).
    Modeling the digit string as data makes the `number + !isInteger →
    float` arm of the shipped classification explicit while keeping the
    formatter itself outside the trusted surface. This channel is
    fix-invariant — identical in all three worlds — and participates in no
    refutation.
  * **The #462 residual — injected integer-valued floats — is a stated
    domain boundary, not a hidden gap.** The model's domain is
    PYTHS-ORIGINATED values: everything `__pyF` had the chance to box. An
    integer-valued float INJECTED from the host as a raw native `number`
    (FFI/JSON/DOM, never through `__pyF`) is carrier-identical to a small
    int; the shipped dispatch necessarily reports int. In the model that
    value is `.numI 8` — which is NOT in the image of the lowering for any
    float (`lowerB_numI_inv`: a lowered `.numI` can only come from `pint`);
    `injected_float_residual` states what the dispatch does to it. The C2
    claim is exactly: on the lowering's image the representation is
    preserved; the injected channel is outside that image (#462 scope).
  * Strings are modeled escape-free (`repr = 's'`); CPython string-repr
    escaping (#329) is a separate obligation.
  * `pdict` keys range over all `PyVal` — wider than Python's hashable
    domain. Harmless for a repr-preservation EQUATION: it also holds at the
    unreachable points and no theorem below is load-bearing on them.
  * `set` / `bytes` / `None` are out of fragment (bytes carry their own
    #451 follow-ups #455–#458).

**Relation to the previous (Option-A-based) revision of this file.** The
prior revision transliterated Option A (`c63d0dd7`: int = bigint
UNCONDITIONALLY, float = number, repr dispatch purely on `typeof`). Option A
was REVERTED for host-interop breakage (the `slice(0n)` class + the `.d.ts`
type-lie) and replaced by minimal B at `6e990502` — A is now the C8 axis's
discriminating witness (`C8HostInterop.lean`), where its C2-side fidelity is
still PROVED (`preservationC2_optionA` there) so that "A satisfied the
source-fidelity axes and violated host interop" is a theorem, not prose.
The `NumModel`/`ReprModel` knobs here are shared with that file.

**Relation to the frozen lattice-v2 C2 (PythExpandVerify) and JsWasmMirror.**
Unchanged from the prior revision: the frozen fragment's `d1CollapseAL`
theorems remain true as statements about that model; `JsWasmMirror`'s
`i64RetMarshal` follow-up stands (post-B the safe-range demotion at the WASM
return crossing again matches the shipped hybrid int — the Option-A-era
staleness note no longer applies, but the `.num`-arm marshalling row review
is still open upstream). Flagged for review, deliberately not edited here. -/

namespace C2TypeRepr

/-! ## Source side — Python values of the fragment + CPython-faithful repr -/

/-- Python values of the fragment. `pfloat n` is the integer-VALUED float
    `n.0` (the `Number.isInteger` hazard class); `pfloatX d` is a
    non-integer float carrying its CPython shortest-repr digit string —
    see the header's fragment-scope notes. -/
inductive PyVal where
  | pint    (n : Int)
  | pfloat  (n : Int)
  | pfloatX (d : String)
  | pstr    (s : String)
  | pbool   (b : Bool)
  | plist   (xs : List PyVal)
  | ptuple  (xs : List PyVal)
  | pdict   (kvs : List (PyVal × PyVal))

/-- Python type tags of the fragment (the C2 tag axis). -/
inductive PTag where
  | tint | tfloat | tstr | tbool | tlist | ttuple | tdict
  deriving DecidableEq, Repr

/-- The Python type of a value. -/
def pyTag : PyVal → PTag
  | .pint _ => .tint | .pfloat _ => .tfloat | .pfloatX _ => .tfloat
  | .pstr _ => .tstr | .pbool _ => .tbool | .plist _ => .tlist
  | .ptuple _ => .ttuple | .pdict _ => .tdict

mutual
/-- CPython `repr` on the fragment (the REFERENCE): ints bare, whole floats
    with `.0`, non-integer floats by their shortest-repr digits,
    `True`/`False`, `'s'`, `[..]` / `(..)` (singleton trailing comma) /
    `{k: v}` with recursive element repr. Faithfulness is pinned by the
    CPython 3.12 `#guard`s below (F9 discipline). -/
def reprRef : PyVal → String
  | .pint n    => toString n
  | .pfloat n  => toString n ++ ".0"
  | .pfloatX d => d
  | .pstr s    => "'" ++ s ++ "'"
  | .pbool b   => if b then "True" else "False"
  | .plist xs  => "[" ++ reprRefList xs ++ "]"
  | .ptuple xs => "(" ++ reprRefList xs ++ (if xs.length == 1 then ",)" else ")")
  | .pdict kvs => "{" ++ reprRefPairs kvs ++ "}"

/-- Comma-joined element reprs (head). -/
def reprRefList : List PyVal → String
  | [] => ""
  | v :: vs => reprRef v ++ reprRefListTail vs

/-- Comma-joined element reprs (tail — each element prefixed by `", "`). -/
def reprRefListTail : List PyVal → String
  | [] => ""
  | v :: vs => ", " ++ reprRef v ++ reprRefListTail vs

/-- Comma-joined `k: v` pair reprs (dict body, insertion order; head). -/
def reprRefPairs : List (PyVal × PyVal) → String
  | [] => ""
  | (k, v) :: ps => reprRef k ++ ": " ++ reprRef v ++ reprRefPairsTail ps

/-- Dict body, tail. -/
def reprRefPairsTail : List (PyVal × PyVal) → String
  | [] => ""
  | (k, v) :: ps => ", " ++ reprRef k ++ ": " ++ reprRef v ++ reprRefPairsTail ps
end

/-! ## Target side — the JS value carrier under minimal Option B

The carriers are runtime-tag-level:
  * `numI n`  ↔ a plain JS `number` that is integer-valued (`typeof
    "number"`, `Number.isInteger` true). Safe-range by construction of the
    shipped lowering (`__norm` demotes only within ±MAX_SAFE; the repr
    number-branch's `|obj| ≤ MAX_SAFE` conjunct is therefore satisfied
    whenever a `numI` is pyths-originated).
  * `big n`   ↔ `typeof "bigint"` (large int).
  * `boxF n`  ↔ a `PyFloat` box (`__pyfloat__` brand; `typeof "object"`) —
    the integer-valued float, THE carrier Option B added.
  * `numX d`  ↔ a plain non-integer `number` carrying its shortest-repr
    digits (fix-invariant channel).
  * `arr`/`tup`/`map` the Array / `__pytuple__`-marked Array / `Map`.
The int/float distinction for the hazard class is a CARRIER brand
(`__pyfloat__`), not a `Number.isInteger` heuristic on a shared carrier —
that is minimal Option B's whole content. -/

inductive JsVal where
  | numI (n : Int)              -- typeof "number", integer-valued (safe range)
  | big  (n : Int)              -- typeof "bigint"
  | boxF (n : Int)              -- PyFloat box (__pyfloat__, typeof "object")
  | numX (d : String)           -- typeof "number", NOT integer-valued
  | str  (s : String)
  | bool (b : Bool)
  | arr  (xs : List JsVal)
  | tup  (xs : List JsVal)
  | map  (kvs : List (JsVal × JsVal))

/-- `Number.MAX_SAFE_INTEGER` — the shipped small-int/bigint split
    (`__norm`, operators.js L456–457). -/
def maxSafe : Nat := 2 ^ 53 - 1

#guard maxSafe = 9007199254740991

/-! ## The two knobs (the falsifiable parameters, F10) -/

/-- HOW the two hazard-class number types land in JS — the VALUE-MODEL knob
    (`lowInt` = the int carrier; `lowFloat` = the integer-valued-float
    carrier). Non-integer floats are not a knob: native `number` in every
    world (`__pyF` boxes iff integer-valued). -/
structure NumModel where
  lowInt   : Int → JsVal
  lowFloat : Int → JsVal

/-- The SHIPPED hybrid int carrier — small → plain number, large → bigint
    (`__norm` / `ExprKind::IntLiteral`). UNCHANGED by the fix; shared by the
    pre-fix world and Option B. -/
def hybridInt (n : Int) : JsVal :=
  if n.natAbs ≤ maxSafe then .numI n else .big n

/-- SHIPPED post-#462 (minimal Option B): int untouched (hybrid), an
    integer-valued float is BOXED (`__pyF` → `new PyFloat(v)`,
    merged `6e990502`). -/
def optionB : NumModel := ⟨hybridInt, .boxF⟩

/-- PRE-FIX: int identical (hybrid — the fix did not touch ints); an
    integer-valued float lands as a plain `number`, carrier-identical to a
    demoted small int. The conflation lives in exactly this channel. -/
def preFix : NumModel := ⟨hybridInt, .numI⟩

/-- HOW `pyRepr` renders a plain integer-valued `number` — the REPR knob.
    (`bigint` always renders `String(v)`; a `boxF` always renders via
    `pyFormatFloat`; `numX` always renders its digits — all
    knob-independent, both worlds.) -/
structure ReprModel where
  numArm : Int → String

/-- SHIPPED (pre-fix AND post-fix — byte-identical branch, operators.js
    L1199–1202): `Number.isInteger(obj) && |obj| ≤ MAX_SAFE → String(obj)` —
    the INT display. Minimal B deliberately KEPT this branch; the fix is
    that a pyths-originated float never reaches it (it is boxed). -/
def intDisplay : ReprModel := ⟨fun n => toString n⟩

/-- Option A's repr arm (operators.js @ `c63d0dd7`): EVERY plain number is a
    float — whole values get `".0"`. Not shipped anymore; used by
    `C8HostInterop.lean` to express the reverted world. -/
def floatDisplay : ReprModel := ⟨fun n => toString n ++ ".0"⟩

/-! ## The lowering and the target repr, parameterized by the knobs -/

mutual
/-- The compiler's value lowering under number-model `M`; containers are
    structural (Array / marked Array / Map, element order kept). -/
def lowerM (M : NumModel) : PyVal → JsVal
  | .pint n    => M.lowInt n
  | .pfloat n  => M.lowFloat n
  | .pfloatX d => .numX d
  | .pstr s    => .str s
  | .pbool b   => .bool b
  | .plist xs  => .arr (lowerMList M xs)
  | .ptuple xs => .tup (lowerMList M xs)
  | .pdict kvs => .map (lowerMPairs M kvs)

def lowerMList (M : NumModel) : List PyVal → List JsVal
  | [] => []
  | v :: vs => lowerM M v :: lowerMList M vs

def lowerMPairs (M : NumModel) : List (PyVal × PyVal) → List (JsVal × JsVal)
  | [] => []
  | (k, v) :: ps => (lowerM M k, lowerM M v) :: lowerMPairs M ps
end

mutual
/-- The runtime's `pyRepr` under repr-model `R`: dispatch on the CARRIER
    (the `__pyfloat__` brand first — L1150 — then `typeof`); containers map
    the element repr in order (`obj.map(pyRepr)`, `Map.entries()`), exactly
    the shipped container branches. -/
def jsReprM (R : ReprModel) : JsVal → String
  | .numI n  => R.numArm n            -- THE knob (the shipped isInteger arm)
  | .big n   => toString n            -- String(bigint)
  | .boxF n  => toString n ++ ".0"    -- __pyfloat__ → pyFormatFloat(valueOf)
  | .numX d  => d                     -- !isInteger → pyFormatFloat
  | .str s   => "'" ++ s ++ "'"
  | .bool b  => if b then "True" else "False"
  | .arr xs  => "[" ++ jsReprMList R xs ++ "]"
  | .tup xs  => "(" ++ jsReprMList R xs ++ (if xs.length == 1 then ",)" else ")")
  | .map kvs => "{" ++ jsReprMPairs R kvs ++ "}"

def jsReprMList (R : ReprModel) : List JsVal → String
  | [] => ""
  | w :: ws => jsReprM R w ++ jsReprMListTail R ws

def jsReprMListTail (R : ReprModel) : List JsVal → String
  | [] => ""
  | w :: ws => ", " ++ jsReprM R w ++ jsReprMListTail R ws

def jsReprMPairs (R : ReprModel) : List (JsVal × JsVal) → String
  | [] => ""
  | (k, v) :: ps => jsReprM R k ++ ": " ++ jsReprM R v ++ jsReprMPairsTail R ps

def jsReprMPairsTail (R : ReprModel) : List (JsVal × JsVal) → String
  | [] => ""
  | (k, v) :: ps => ", " ++ jsReprM R k ++ ": " ++ jsReprM R v ++ jsReprMPairsTail R ps
end

/-- The SHIPPED world (post-#462): minimal Option-B lowering. -/
abbrev lowerB : PyVal → JsVal := lowerM optionB
/-- The SHIPPED world: the shipped repr (int display on plain whole numbers
    — the SAME arm the pre-fix world had; the fix is the carrier). -/
abbrev jsReprB : JsVal → String := jsReprM intDisplay

/-- The PRE-FIX world: unboxed-float lowering. -/
abbrev lowerPre : PyVal → JsVal := lowerM preFix
/-- The PRE-FIX world's repr — the SAME `intDisplay` knob as shipped B.
    The two worlds differ ONLY in the value model; that the repr knob alone
    cannot repair the pre-fix world is `preFixCarrier_cannot_repr`. -/
abbrev jsReprPre : JsVal → String := jsReprM intDisplay

/-! ## The C2 predicate (ONE predicate; all worlds instantiate it) -/

/-- **C2 full type-representation preservation**: the lowered value reprs
    EXACTLY as CPython reprs the source value — scalars and every container
    element. The predicate ranges over BOTH knobs, so a wrong value model or
    a wrong repr dispatch each falsify it (F10: the falsifiable parameter
    reaches the claimed operations). -/
def C2Preserves (lower : PyVal → JsVal) (reprT : JsVal → String) : Prop :=
  ∀ v : PyVal, reprT (lower v) = reprRef v

/-- The tag projection of C2: the target's `typeName` dispatch reports the
    Python type of the source value. -/
def C2PreservesTag (lower : PyVal → JsVal) (tagT : JsVal → PTag) : Prop :=
  ∀ v : PyVal, tagT (lower v) = pyTag v

/-! ## Plumbing lemmas -/

/-- The lowering preserves list length (tuples keep their singleton-comma). -/
theorem lowerMList_length (M : NumModel) (xs : List PyVal) :
    (lowerMList M xs).length = xs.length := by
  induction xs with
  | nil => rfl
  | cons v vs ih => simp only [lowerMList, List.length_cons, ih]

/-- Both arms of the hybrid int carrier repr as the bare int under the
    shipped repr (small → `String(number)`, large → `String(bigint)`) — at the
    UNLIMITED digit-limit cell (`sys.set_int_max_str_digits(0)`); the
    limit-carrying statement is `jsRepr_hybridInt` (the I6 section below). -/
theorem jsRepr_hybridInt_unlimited (n : Int) :
    jsReprM intDisplay (hybridInt n) = toString n := by
  unfold hybridInt
  split <;> rfl

/-! ## THE THEOREM — shipped C2 preservation (scalars + container elements) -/

mutual
/-- **`preservationC2`, pointwise**: under the SHIPPED minimal-B lowering
    and the SHIPPED repr, every fragment value — scalar or arbitrarily
    nested container — reprs exactly as CPython reprs the source. The
    `[8.0]`-in-a-container case is the `plist`/`ptuple`/`pdict` arms with a
    `pfloat` element (lowered to a `boxF`, whose brand travels with it). -/
theorem preservationC2_val (v : PyVal) :
    jsReprM intDisplay (lowerM optionB v) = reprRef v := by
  cases v with
  | pint n => exact jsRepr_hybridInt_unlimited n
  | pfloat n => rfl
  | pfloatX d => rfl
  | pstr s => rfl
  | pbool b => rfl
  | plist xs =>
    simp only [lowerM, jsReprM, reprRef]
    rw [preservationC2_list xs]
  | ptuple xs =>
    simp only [lowerM, jsReprM, reprRef]
    rw [preservationC2_list xs, lowerMList_length]
  | pdict kvs =>
    simp only [lowerM, jsReprM, reprRef]
    rw [preservationC2_pairs kvs]

theorem preservationC2_list (xs : List PyVal) :
    jsReprMList intDisplay (lowerMList optionB xs) = reprRefList xs := by
  cases xs with
  | nil => rfl
  | cons v vs =>
    simp only [lowerMList, jsReprMList, reprRefList]
    rw [preservationC2_val v, preservationC2_listTail vs]

theorem preservationC2_listTail (xs : List PyVal) :
    jsReprMListTail intDisplay (lowerMList optionB xs) = reprRefListTail xs := by
  cases xs with
  | nil => rfl
  | cons v vs =>
    simp only [lowerMList, jsReprMListTail, reprRefListTail]
    rw [preservationC2_val v, preservationC2_listTail vs]

theorem preservationC2_pairs (kvs : List (PyVal × PyVal)) :
    jsReprMPairs intDisplay (lowerMPairs optionB kvs) = reprRefPairs kvs := by
  cases kvs with
  | nil => rfl
  | cons kv ps =>
    obtain ⟨k, v⟩ := kv
    simp only [lowerMPairs, jsReprMPairs, reprRefPairs]
    rw [preservationC2_val k, preservationC2_val v, preservationC2_pairsTail ps]

theorem preservationC2_pairsTail (kvs : List (PyVal × PyVal)) :
    jsReprMPairsTail intDisplay (lowerMPairs optionB kvs) = reprRefPairsTail kvs := by
  cases kvs with
  | nil => rfl
  | cons kv ps =>
    obtain ⟨k, v⟩ := kv
    simp only [lowerMPairs, jsReprMPairsTail, reprRefPairsTail]
    rw [preservationC2_val k, preservationC2_val v, preservationC2_pairsTail ps]
end

/-- **THE HEADLINE — C2 full preservation for the shipped world (minimal
    Option B, `6e990502`).** -/
theorem preservationC2 : C2Preserves lowerB jsReprB :=
  fun v => preservationC2_val v

/-! ## The tag projection (shipped `typeName`/`__opTypeName` dispatch) -/

/-- Shipped post-#462 dispatch (operators.js `6e990502` L13–27):
    `__pyfloat__ → "float"` FIRST, then `typeof`: number →
    `isInteger ? "int" : "float"`, bigint → `"int"`, containers by
    instance. NOTE: this is byte-identical in effect to the pre-fix
    dispatch on the pre-fix carrier — the `boxF` arm is simply unreachable
    there. ONE function, two worlds; the carrier is the fix. -/
def jsTagShipped : JsVal → PTag
  | .numI _ => .tint                  -- isInteger → int
  | .big _  => .tint
  | .boxF _ => .tfloat                -- __pyfloat__ brand
  | .numX _ => .tfloat                -- !isInteger → float
  | .str _  => .tstr | .bool _ => .tbool
  | .arr _  => .tlist | .tup _ => .ttuple | .map _ => .tdict

/-- Both arms of the hybrid int carrier report `int` under the shipped
    dispatch. -/
theorem jsTag_hybridInt (n : Int) : jsTagShipped (hybridInt n) = .tint := by
  unfold hybridInt
  split <;> rfl

/-- **C2 tag preservation (shipped B).** `type(x)` reports the Python type
    — including `type(8.0) is float` through the box brand. -/
theorem preservationC2_tag : C2PreservesTag lowerB jsTagShipped := by
  intro v
  cases v with
  | pint n => exact jsTag_hybridInt n
  | pfloat n => rfl
  | pfloatX d => rfl
  | pstr s => rfl
  | pbool b => rfl
  | plist xs => rfl
  | ptuple xs => rfl
  | pdict kvs => rfl

/-- **Container elements carry the tag (shipped B)**: the lowered list's
    elementwise tags are the source's elementwise Python types. -/
theorem preservationC2_tag_elements (xs : List PyVal) :
    (lowerMList optionB xs).map jsTagShipped = xs.map pyTag := by
  induction xs with
  | nil => rfl
  | cons v vs ih =>
    simp only [lowerMList, List.map_cons, ih, preservationC2_tag v]

/-! ## Minimality + the #462 residual scope (stated, machine-checked) -/

/-- **Minimal-B minimality**: the ONLY boxed carrier the lowering ever
    produces is an integer-valued float — ints (small or large) and
    non-integer floats stay native. -/
theorem optionB_boxes_only_floats :
    ∀ v n, lowerB v = .boxF n → v = .pfloat n := by
  intro v n h
  cases v with
  | pint m =>
    simp only [lowerB, lowerM, optionB, hybridInt] at h
    split at h <;> exact JsVal.noConfusion h
  | pfloat m =>
    simp only [lowerB, lowerM, optionB] at h
    injection h with h'
    rw [h']
  | pfloatX d => exact JsVal.noConfusion h
  | pstr s => exact JsVal.noConfusion h
  | pbool b => exact JsVal.noConfusion h
  | plist xs => exact JsVal.noConfusion h
  | ptuple xs => exact JsVal.noConfusion h
  | pdict kvs => exact JsVal.noConfusion h

/-- **The #462 scope inverse**: a pyths-originated plain integer-valued
    `number` can ONLY be an int — no float in the fragment lowers to a bare
    `numI`. This is the machine-checked statement that the injected-float
    residual lies OUTSIDE the lowering's image (the model's domain). -/
theorem lowerB_numI_inv : ∀ v n, lowerB v = .numI n → v = .pint n := by
  intro v n h
  cases v with
  | pint m =>
    simp only [lowerB, lowerM, optionB, hybridInt] at h
    split at h
    · injection h with h'
      rw [h']
    · exact JsVal.noConfusion h
  | pfloat m => exact JsVal.noConfusion h
  | pfloatX d => exact JsVal.noConfusion h
  | pstr s => exact JsVal.noConfusion h
  | pbool b => exact JsVal.noConfusion h
  | plist xs => exact JsVal.noConfusion h
  | ptuple xs => exact JsVal.noConfusion h
  | pdict kvs => exact JsVal.noConfusion h

/-- **The #462 residual, stated**: a raw native integer-valued `number`
    INJECTED from the host (never through `__pyF`) is dispatched as an int
    — display `"8"`, tag `int` — even if the host meant `8.0`. By
    `lowerB_numI_inv` this value is not in the lowering's image as a float;
    the preservation theorems above are silent about it BY SCOPE, and this
    lemma records exactly what the shipped dispatch does to it. -/
theorem injected_float_residual :
    jsReprB (.numI 8) = "8" ∧ jsTagShipped (.numI 8) = .tint :=
  ⟨rfl, rfl⟩

/-! ## NON-VACUITY — the pre-fix false world is REFUTED (same predicates)

The false world is not a strawman: it is the code in THIS branch's
`runtime/src/operators.js`, empirically re-run 2026-08-21
(`[8.0]` → `"[8]"`). It shares the SHIPPED repr knob (`intDisplay`) —
only the value model differs — so these refutations isolate the fix to
the carrier. -/

/-- The pre-fix carrier CONFLATES int and whole float BEFORE repr runs:
    `8` and `8.0` land as the same untagged plain number — scalar… -/
theorem lowerPre_conflates_scalar :
    lowerPre (.pint 8) = lowerPre (.pfloat 8) := rfl

/-- …and inside a container: the lowered `[8]` and `[8.0]` are the SAME
    JS value in the pre-fix world. -/
theorem lowerPre_conflates_container :
    lowerPre (.plist [.pint 8]) = lowerPre (.plist [.pfloat 8]) := rfl

/-- The SHIPPED carrier does NOT conflate: int and float are
    brand-distinguishable at every value (minimal B's core content) —
    unconditionally, both the small-int and the large-int arm. -/
theorem lowerB_separates (n m : Int) :
    lowerB (.pint n) ≠ lowerB (.pfloat m) := by
  intro h
  simp only [lowerB, lowerM, optionB, hybridInt] at h
  split at h <;> exact JsVal.noConfusion h

/-- **INFORMATION LOSS — no repr on the pre-fix carrier can be C2-faithful.**
    Because the pre-fix lowering conflates `8` and `8.0`, ANY repr function
    over that carrier returns one string for both, while CPython requires
    `"8"` vs `"8.0"`. This is the machine-checked reason the fix had to
    change the VALUE MODEL (box the ambiguous class) rather than patch
    `pyRepr` — and since shipped B kept the repr arm BYTE-IDENTICAL, this
    theorem is exactly the statement that the entire fix content is the
    carrier. (Proof is representation-independent: length arithmetic, no
    string evaluation.) -/
theorem preFixCarrier_cannot_repr :
    ¬ ∃ r : JsVal → String, C2Preserves lowerPre r := by
  rintro ⟨r, h⟩
  have h1 := h (.pint 8)
  have h2 := h (.pfloat 8)
  rw [lowerPre_conflates_scalar] at h1
  simp only [reprRef] at h1 h2
  rw [h1] at h2
  have hlen := congrArg String.length h2
  have hd : (".0" : String).length = 2 := by decide
  rw [String.length_append, hd] at hlen
  omega

/-- **The pre-fix world violates C2** — the SAME predicate the shipped world
    satisfies, refuted. Follows from the information-loss theorem (the
    pre-fix `pyRepr` is one of the reprs that cannot work). -/
theorem brokenContainerRepr_fails : ¬ C2Preserves lowerPre jsReprPre :=
  fun h => preFixCarrier_cannot_repr ⟨jsReprPre, h⟩

/-- **The refutation AT THE EXACT SHIPPED-BUG WITNESS `[8.0]`**: in the
    pre-fix world the lowered container's repr DIFFERS from CPython's
    `"[8.0]"` — it is `"[8]"` (see the `#guard` pins: both strings are
    computed and pinned literally). Same length-arithmetic proof shape. -/
theorem brokenContainerRepr_fails_at_witness :
    jsReprPre (lowerPre (.plist [.pfloat 8])) ≠ reprRef (.plist [.pfloat 8]) := by
  intro h
  simp only [lowerPre, lowerM, lowerMList, preFix, jsReprPre, jsReprM, jsReprMList,
    jsReprMListTail, intDisplay, reprRef, reprRefList, reprRefListTail] at h
  have hlen := congrArg String.length h
  have hd : (".0" : String).length = 2 := by decide
  simp only [String.length_append, hd] at hlen
  omega

/-- **The tag collapse is refuted too**: pre-fix `type(8.0)` reports int
    (`tint`) under the SAME shipped dispatch function — because the carrier
    is a bare `numI` — where CPython says float (`tfloat`). Closed by the
    shipped world (`preservationC2_tag`). -/
theorem brokenTag_fails : ¬ C2PreservesTag lowerPre jsTagShipped := by
  intro h
  have hbad := h (.pfloat 8)
  have hstep : jsTagShipped (lowerPre (.pfloat 8)) = PTag.tint := rfl
  rw [hstep] at hbad
  exact PTag.noConfusion hbad

/-! ## Reference-faithfulness pins (F9) — CPython 3.12.7, live-run 2026-08-21 -/

#guard reprRef (.pfloat 8) = "8.0"                     -- repr(8.0)
#guard reprRef (.pint 8) = "8"                         -- repr(8)
#guard reprRef (.pfloat (-3)) = "-3.0"                 -- repr(-3.0)
#guard reprRef (.pfloatX "3.14") = "3.14"              -- repr(3.14)
#guard reprRef (.pint 9007199254740993) = "9007199254740993"  -- repr(2**53+1)
#guard reprRef (.plist [.pfloat 8]) = "[8.0]"          -- repr([8.0])
#guard reprRef (.ptuple [.pfloat 8]) = "(8.0,)"        -- repr((8.0,))
#guard reprRef (.pdict [(.pint 1, .pfloat 8)]) = "{1: 8.0}"  -- repr({1: 8.0})
#guard reprRef (.plist []) = "[]"                      -- repr([])
#guard reprRef (.ptuple []) = "()"                     -- repr(())
#guard reprRef (.pdict []) = "{}"                      -- repr({})
#guard reprRef (.plist [.pint 1, .pfloat 2, .pstr "a", .pbool true])
    = "[1, 2.0, 'a', True]"                            -- repr([1, 2.0, 'a', True])
#guard reprRef (.plist [.plist [.pfloat 2], .ptuple [.pint 1], .pdict [(.pint 0, .pfloat 0)]])
    = "[[2.0], (1,), {0: 0.0}]"                        -- repr([[2.0], (1,), {0: 0.0}])

/-! ## Shipped-behavior pins — the FIXED world at the bug witnesses
    (match the recorded post-fix node runs @ `6e990502`, header) -/

#guard jsReprB (lowerB (.plist [.pfloat 8])) = "[8.0]"        -- THE fixed bug
#guard jsReprB (lowerB (.plist [.pint 8])) = "[8]"
#guard jsReprB (lowerB (.pfloat 8)) = "8.0"                   -- pyRepr(__pyF(8))
#guard jsReprB (lowerB (.pint 8)) = "8"
#guard jsReprB (lowerB (.pint 9007199254740993)) = "9007199254740993"  -- bigint arm
#guard jsReprB (lowerB (.pfloatX "3.14")) = "3.14"
#guard jsReprB (lowerB (.pdict [(.pint 1, .pfloat 8)])) = "{1: 8.0}"
#guard jsReprB (lowerB (.ptuple [.pfloat 8])) = "(8.0,)"
#guard jsReprB (lowerB (.plist [.pint 1, .pfloat 2, .pstr "a", .pbool true]))
    = "[1, 2.0, 'a', True]"
#guard jsTagShipped (lowerB (.pfloat 8)) = .tfloat            -- type(8.0) is float
#guard jsTagShipped (lowerB (.pint 8)) = .tint
#guard jsTagShipped (lowerB (.pint 9007199254740993)) = .tint -- large int stays int
#guard jsTagShipped (lowerB (.pfloatX "3.14")) = .tfloat
-- the carrier split itself (typeof pins: number / bigint / object) —
-- kernel-checked by rfl (JsVal carries no DecidableEq; these are pins, not
-- theorems):
example : lowerB (.pint 8) = .numI 8 := rfl
example : lowerB (.pint 9007199254740993) = .big 9007199254740993 := rfl
example : lowerB (.pfloat 8) = .boxF 8 := rfl

/-! ## Broken-world pins — the pre-fix world REPRODUCES the recorded bug
    (match the recorded pre-fix node runs 2026-08-21: "[8]", "8", "{1: 8}") -/

#guard jsReprPre (lowerPre (.plist [.pfloat 8])) = "[8]"      -- [8.0] → [8]  ← the bug
#guard jsReprPre (lowerPre (.pfloat 8)) = "8"                 -- 8.0 → 8
#guard jsReprPre (lowerPre (.pdict [(.pint 1, .pfloat 8)])) = "{1: 8}"  -- {1: 8.0} → {1: 8}
#guard jsTagShipped (lowerPre (.pfloat 8)) = .tint            -- type(8.0) is int (D1)
-- The broken world is NOT garbage — it is correct on pure-int values AND on
-- non-integer floats (which is why it shipped for so long); the defect is
-- exactly the integer-valued-float class:
#guard jsReprPre (lowerPre (.plist [.pint 8])) = "[8]"
#guard jsReprPre (lowerPre (.pint 8)) = "8"
#guard jsReprPre (lowerPre (.pfloatX "3.14")) = "3.14"

/-! ## SPOTs — client facts proved THROUGH the theorem, not by evaluation -/

/-- SPOT: the compiled `[8.0]` reprs as `"[8.0]"` — obtained from
    `preservationC2` + the reference computation, NOT by evaluating the
    target side. -/
example : jsReprB (lowerB (.plist [.pfloat 8])) = "[8.0]" := by
  rw [preservationC2 (.plist [.pfloat 8])]
  rfl

/-- SPOT: a nested mixed container — small int, boxed float, large int —
    round-trips its representation through the theorem. -/
example :
    jsReprB (lowerB (.pdict [(.pstr "k", .plist [.pfloat 1, .pint 2, .pint 9007199254740993])]))
      = reprRef (.pdict [(.pstr "k", .plist [.pfloat 1, .pint 2, .pint 9007199254740993])]) :=
  preservationC2 _

/-- SPOT (tag): the compiled float keeps the float tag under the shipped
    dispatch — through `preservationC2_tag`. -/
example : jsTagShipped (lowerB (.pfloat 8)) = .tfloat :=
  preservationC2_tag (.pfloat 8)

/-! ## The int↔str digit limit (I6; spec 15-10-26-lib-bigint-completion, H1 statement revision)

**What changed in the shipped world.** CPython raises `ValueError` ("Exceeds the limit (L digits) for
integer string conversion; ...") when an int with MORE than `L = sys.get_int_max_str_digits()`
decimal digits is converted to text — `repr`/`str` of the int, and of every container holding it;
`L = 0` means unlimited, and `sys.set_int_max_str_digits` only ever stores `0` or a value `≥ 640`
(`LimitOk`). The shipped `pyRepr` does the same through THE int→text authority (I6): the check runs on
the `bigint` arm; a plain `number` int is a safe integer (≤ 16 digits) by construction of the hybrid
lowering, so its arm has none (the magnitude-first fast path). Floats are never limited.

**The revision.** `jsRepr_hybridInt` and the headline now carry the limit as an error OUTCOME
(`none` = CPython's `ValueError`, C3 error-occurrence): `jsRepr_hybridInt` / `preservationC2_at` hold at
EVERY admissible cell value, the default `L = 4300` included. The String-valued statements above
(`jsRepr_hybridInt_unlimited`, `preservationC2`) are exactly the `L = 0` (unlimited cell) instance
(`jsReprAt_zero`, `preservationC2_at_zero`); read as claims about the default cell they would certify
a string where BOTH sides raise — `unlimited_model_wrong_at_default` is that false world, refuted at the
4301-digit witness. Bound to the shipped runtime by `verification/c2_digit_limit_binding.py`
(the `#guard` outcomes below vs real `pyths run` vs CPython 3.14). -/

/-- The digit-limit cell's invariant (`sys.set_int_max_str_digits`): `0` (unlimited) or `≥ 640`. -/
def LimitOk (L : Nat) : Prop := L = 0 ∨ 640 ≤ L

/-- An int has MORE than `L` decimal digits (`L ≠ 0`): exactly `10 ^ L ≤ |n|`. -/
def overLimit (L : Nat) (n : Int) : Bool := L != 0 && decide (10 ^ L ≤ n.natAbs)

mutual
/-- Does a Python value hold an int over the limit (anywhere: element, key or value)? -/
def pyOverLimit (L : Nat) : PyVal → Bool
  | .pint n    => overLimit L n
  | .pfloat _  => false
  | .pfloatX _ => false
  | .pstr _    => false
  | .pbool _   => false
  | .plist xs  => pyOverLimitList L xs
  | .ptuple xs => pyOverLimitList L xs
  | .pdict kvs => pyOverLimitPairs L kvs

def pyOverLimitList (L : Nat) : List PyVal → Bool
  | [] => false
  | v :: vs => pyOverLimit L v || pyOverLimitList L vs

def pyOverLimitPairs (L : Nat) : List (PyVal × PyVal) → Bool
  | [] => false
  | (k, v) :: ps => pyOverLimit L k || pyOverLimit L v || pyOverLimitPairs L ps
end

mutual
/-- The shipped repr's limit check: THE int→text authority on the `bigint` arm only. -/
def jsOverLimit (L : Nat) : JsVal → Bool
  | .numI _  => false             -- a safe-integer `number`: the magnitude-first path, no check
  | .big n   => overLimit L n     -- `bigint` → the I6 authority's digit check
  | .boxF _  => false
  | .numX _  => false
  | .str _   => false
  | .bool _  => false
  | .arr xs  => jsOverLimitList L xs
  | .tup xs  => jsOverLimitList L xs
  | .map kvs => jsOverLimitPairs L kvs

def jsOverLimitList (L : Nat) : List JsVal → Bool
  | [] => false
  | w :: ws => jsOverLimit L w || jsOverLimitList L ws

def jsOverLimitPairs (L : Nat) : List (JsVal × JsVal) → Bool
  | [] => false
  | (k, w) :: ps => jsOverLimit L k || jsOverLimit L w || jsOverLimitPairs L ps
end

/-- CPython `repr` at digit-limit cell `L`: the string, or `none` = the `ValueError`. -/
def reprRefAt (L : Nat) (v : PyVal) : Option String :=
  if pyOverLimit L v then none else some (reprRef v)

/-- The SHIPPED `pyRepr` at digit-limit cell `L`: the string, or `none` = the `ValueError`. -/
def jsReprAt (L : Nat) (w : JsVal) : Option String :=
  if jsOverLimit L w then none else some (jsReprB w)

/-- A safe-integer int is never over an admissible limit (|n| ≤ 2^53 - 1 < 10^640 ≤ 10^L). -/
theorem overLimit_safe {L : Nat} (hL : LimitOk L) {n : Int} (h : n.natAbs ≤ maxSafe) :
    overLimit L n = false := by
  unfold overLimit
  rcases hL with h0 | h640
  · subst h0; rfl
  · have hsafe : maxSafe < 10 ^ 16 := by decide
    have hpow : 10 ^ 16 ≤ 10 ^ L := Nat.pow_le_pow_right (by decide) (by omega)
    have hlt : n.natAbs < 10 ^ L := Nat.lt_of_le_of_lt h (Nat.lt_of_lt_of_le hsafe hpow)
    simp [Nat.not_le.mpr hlt]

/-- `10 ^ L` is the smallest int with more than `L` digits: it is over the limit `L` (≠ 0). -/
theorem overLimit_tenPow {L : Nat} (h : L ≠ 0) : overLimit L ((10 : Int) ^ L) = true := by
  simp [overLimit, Int.natAbs_pow, h]

/-- The hybrid carrier's limit check agrees with CPython's on every int, at every admissible cell. -/
theorem jsOverLimit_hybridInt {L : Nat} (hL : LimitOk L) (n : Int) :
    jsOverLimit L (hybridInt n) = overLimit L n := by
  unfold hybridInt
  split
  · next h => simp only [jsOverLimit]; exact (overLimit_safe hL h).symm
  · rfl

/-- **`jsRepr_hybridInt` (revised, H1)**: both arms of the hybrid int carrier repr as CPython at
    cell `L` — the bare int, or the `ValueError` when it has more than `L` digits. -/
theorem jsRepr_hybridInt {L : Nat} (hL : LimitOk L) (n : Int) :
    jsReprAt L (hybridInt n) = if overLimit L n then none else some (toString n) := by
  unfold jsReprAt
  rw [jsOverLimit_hybridInt hL n, show jsReprB (hybridInt n) = toString n from jsRepr_hybridInt_unlimited n]

mutual
/-- The limit check is preserved by the shipped lowering, for scalars and every container. -/
theorem overLimit_preserved {L : Nat} (hL : LimitOk L) (v : PyVal) :
    jsOverLimit L (lowerM optionB v) = pyOverLimit L v := by
  cases v with
  | pint n => exact jsOverLimit_hybridInt hL n
  | pfloat n => rfl
  | pfloatX d => rfl
  | pstr s => rfl
  | pbool b => rfl
  | plist xs =>
    simp only [lowerM, jsOverLimit, pyOverLimit]
    exact overLimit_preserved_list hL xs
  | ptuple xs =>
    simp only [lowerM, jsOverLimit, pyOverLimit]
    exact overLimit_preserved_list hL xs
  | pdict kvs =>
    simp only [lowerM, jsOverLimit, pyOverLimit]
    exact overLimit_preserved_pairs hL kvs

theorem overLimit_preserved_list {L : Nat} (hL : LimitOk L) (xs : List PyVal) :
    jsOverLimitList L (lowerMList optionB xs) = pyOverLimitList L xs := by
  cases xs with
  | nil => rfl
  | cons v vs =>
    simp only [lowerMList, jsOverLimitList, pyOverLimitList]
    rw [overLimit_preserved hL v, overLimit_preserved_list hL vs]

theorem overLimit_preserved_pairs {L : Nat} (hL : LimitOk L) (kvs : List (PyVal × PyVal)) :
    jsOverLimitPairs L (lowerMPairs optionB kvs) = pyOverLimitPairs L kvs := by
  cases kvs with
  | nil => rfl
  | cons kv ps =>
    obtain ⟨k, v⟩ := kv
    simp only [lowerMPairs, jsOverLimitPairs, pyOverLimitPairs]
    rw [overLimit_preserved hL k, overLimit_preserved hL v, overLimit_preserved_pairs hL ps]
end

/-- **THE HEADLINE at the digit-limit cell (H1)**: under the shipped minimal-B lowering and the shipped
    repr, at EVERY admissible cell value (the default 4300 included), every fragment value — scalar or
    arbitrarily nested container — has CPython's repr OUTCOME: the same string, or the `ValueError`
    exactly when CPython raises it. -/
theorem preservationC2_at {L : Nat} (hL : LimitOk L) (v : PyVal) :
    jsReprAt L (lowerB v) = reprRefAt L v := by
  unfold jsReprAt reprRefAt
  rw [overLimit_preserved hL v, show jsReprB (lowerB v) = reprRef v from preservationC2_val v]

mutual
/-- At the unlimited cell (`L = 0`) nothing is over the limit. -/
theorem jsOverLimit_zero (w : JsVal) : jsOverLimit 0 w = false := by
  cases w with
  | numI _ => rfl
  | big _ => rfl
  | boxF _ => rfl
  | numX _ => rfl
  | str _ => rfl
  | bool _ => rfl
  | arr xs => simp only [jsOverLimit]; exact jsOverLimitList_zero xs
  | tup xs => simp only [jsOverLimit]; exact jsOverLimitList_zero xs
  | map kvs => simp only [jsOverLimit]; exact jsOverLimitPairs_zero kvs

theorem jsOverLimitList_zero (ws : List JsVal) : jsOverLimitList 0 ws = false := by
  cases ws with
  | nil => rfl
  | cons w ws => simp only [jsOverLimitList, jsOverLimit_zero w, jsOverLimitList_zero ws, Bool.or_false]

theorem jsOverLimitPairs_zero (ps : List (JsVal × JsVal)) : jsOverLimitPairs 0 ps = false := by
  cases ps with
  | nil => rfl
  | cons kw ps =>
    obtain ⟨k, w⟩ := kw
    simp only [jsOverLimitPairs, jsOverLimit_zero k, jsOverLimit_zero w, jsOverLimitPairs_zero ps,
      Bool.or_false]
end

/-- The unlimited cell (`L = 0`) is exactly the String-valued model: `preservationC2` is that instance. -/
theorem jsReprAt_zero (w : JsVal) : jsReprAt 0 w = some (jsReprB w) := by
  simp [jsReprAt, jsOverLimit_zero w]

theorem preservationC2_at_zero (v : PyVal) : jsReprAt 0 (lowerB v) = some (reprRef v) := by
  rw [jsReprAt_zero, preservationC2 v]

/-- **The false world (R9)**: the UNREVISED statement read as a claim about the DEFAULT cell (the repr
    model with no limit) certifies a string at a 4301-digit int, where the shipped default — like
    CPython — raises. -/
theorem unlimited_model_wrong_at_default :
    jsReprAt 4300 (lowerB (.pint (10 ^ 4300))) = none ∧
      reprRefAt 4300 (.pint (10 ^ 4300)) = none ∧
      some (jsReprB (lowerB (.pint (10 ^ 4300)))) ≠ jsReprAt 4300 (lowerB (.pint (10 ^ 4300))) := by
  have hov : overLimit 4300 (10 ^ 4300) = true := overLimit_tenPow (by decide)
  have hpy : reprRefAt 4300 (.pint (10 ^ 4300)) = none := by
    unfold reprRefAt
    rw [show pyOverLimit 4300 (.pint (10 ^ 4300)) = true from hov]
    rfl
  have hjs : jsReprAt 4300 (lowerB (.pint (10 ^ 4300))) = none := by
    rw [preservationC2_at (Or.inr (by decide)) _]; exact hpy
  exact ⟨hjs, hpy, by rw [hjs]; exact Option.some_ne_none _⟩

/-- Non-vacuity of `LimitOk`: the default, the floor and the unlimited cell are all admissible, and a
    value the setter refuses (639) is not. -/
theorem limitOk_witnesses : LimitOk 4300 ∧ LimitOk 640 ∧ LimitOk 0 ∧ ¬ LimitOk 639 := by
  refine ⟨Or.inr (by decide), Or.inr (by decide), Or.inl rfl, ?_⟩
  intro h; rcases h with h | h <;> simp at h

/-! ### Shipped-behaviour pins at the limit (the binding script reads THESE literals) -/

#guard jsReprAt 4300 (lowerB (.pint (10 ^ 4300))) == none                       -- repr(10**4300): ValueError
#guard jsReprAt 4300 (lowerB (.pint (-(10 ^ 4300)))) == none                    -- repr(-10**4300): ValueError
#guard jsReprAt 4300 (lowerB (.plist [.pint 1, .pint (10 ^ 4300)])) == none     -- repr([1, 10**4300])
#guard jsReprAt 4300 (lowerB (.pdict [(.pint 1, .pint (10 ^ 4300))])) == none   -- repr({1: 10**4300})
#guard jsReprAt 4300 (lowerB (.pint (10 ^ 4299))) == some (toString ((10 : Int) ^ 4299))  -- 4300 digits
#guard jsReprAt 5000 (lowerB (.pint (10 ^ 4300))) == some (toString ((10 : Int) ^ 4300)) -- after set(5000)
#guard jsReprAt 0 (lowerB (.plist [.pint (10 ^ 4300)])) == some ("[" ++ toString ((10 : Int) ^ 4300) ++ "]")
#guard jsReprAt 4300 (lowerB (.plist [.pfloat 8, .pint 9007199254740993])) == some "[8.0, 9007199254740993]"
#guard reprRefAt 4300 (.ptuple [.pint (10 ^ 4300)]) == none

/-- SPOT through the theorem: a list holding a 4301-digit int raises at the default cell. -/
example : jsReprAt 4300 (lowerB (.plist [.pint 1, .pint (10 ^ 4300)])) = none := by
  rw [preservationC2_at (Or.inr (by decide)) _]
  have hov : overLimit 4300 (10 ^ 4300) = true := overLimit_tenPow (by decide)
  unfold reprRefAt
  rw [show pyOverLimit 4300 (.plist [.pint 1, .pint (10 ^ 4300)]) = true by
    simp only [pyOverLimit, pyOverLimitList, hov, Bool.true_or, Bool.or_true]]
  rfl

/-! ## Axiom pins (per-declaration; ⊆ the three standard, no native-decide escape) -/

/-- info: 'C2TypeRepr.preservationC2' depends on axioms: [propext] -/
#guard_msgs in
#print axioms preservationC2

/-- info: 'C2TypeRepr.preservationC2_tag' does not depend on any axioms -/
#guard_msgs in
#print axioms preservationC2_tag

/-- info: 'C2TypeRepr.preservationC2_tag_elements' depends on axioms: [propext] -/
#guard_msgs in
#print axioms preservationC2_tag_elements

/-- info: 'C2TypeRepr.preFixCarrier_cannot_repr' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in
#print axioms preFixCarrier_cannot_repr

/-- info: 'C2TypeRepr.brokenContainerRepr_fails' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in
#print axioms brokenContainerRepr_fails

/-- info: 'C2TypeRepr.brokenContainerRepr_fails_at_witness' depends on axioms: [propext, Classical.choice, Quot.sound] -/
#guard_msgs in
#print axioms brokenContainerRepr_fails_at_witness

/-- info: 'C2TypeRepr.brokenTag_fails' does not depend on any axioms -/
#guard_msgs in
#print axioms brokenTag_fails

/-- info: 'C2TypeRepr.lowerB_separates' does not depend on any axioms -/
#guard_msgs in
#print axioms lowerB_separates

/-- info: 'C2TypeRepr.lowerPre_conflates_container' does not depend on any axioms -/
#guard_msgs in
#print axioms lowerPre_conflates_container

/-- info: 'C2TypeRepr.optionB_boxes_only_floats' does not depend on any axioms -/
#guard_msgs in
#print axioms optionB_boxes_only_floats

/-- info: 'C2TypeRepr.lowerB_numI_inv' does not depend on any axioms -/
#guard_msgs in
#print axioms lowerB_numI_inv

/-- info: 'C2TypeRepr.injected_float_residual' depends on axioms: [propext] -/
#guard_msgs in
#print axioms injected_float_residual

-- I6 digit-limit revision (spec 15-10-26-lib-bigint-completion, H1)
/-- info: 'C2TypeRepr.preservationC2_at' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms preservationC2_at

/-- info: 'C2TypeRepr.jsRepr_hybridInt' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms jsRepr_hybridInt

/-- info: 'C2TypeRepr.jsRepr_hybridInt_unlimited' depends on axioms: [propext] -/
#guard_msgs in
#print axioms jsRepr_hybridInt_unlimited

/-- info: 'C2TypeRepr.overLimit_preserved' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms overLimit_preserved

/-- info: 'C2TypeRepr.overLimit_safe' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms overLimit_safe

/-- info: 'C2TypeRepr.preservationC2_at_zero' depends on axioms: [propext] -/
#guard_msgs in
#print axioms preservationC2_at_zero

/-- info: 'C2TypeRepr.jsReprAt_zero' depends on axioms: [propext] -/
#guard_msgs in
#print axioms jsReprAt_zero

/-- info: 'C2TypeRepr.unlimited_model_wrong_at_default' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms unlimited_model_wrong_at_default

/-- info: 'C2TypeRepr.limitOk_witnesses' depends on axioms: [propext] -/
#guard_msgs in
#print axioms limitOk_witnesses

/-- info: 'C2TypeRepr.overLimit_tenPow' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms overLimit_tenPow

/-! ## B2 — NaN / None / pd.NA observed per source dtype exactly as `engine="python"` (spine ML L.2)

Spec: `specs/23-09-26-lib-data-engine-spine/LEAN_B1_B2.md` §2 (the statements below are its text,
completed where it said "defined in wave 2"); `validation.md` V-L2/V-L3/V-L4.

**What is modelled.** `observeRef` (the REFERENCE) is a transliteration of the A0 observation table;
it mentions no target symbol (F1). The target is a PAIR of knobs (F10): `shippedWriter` transliterates
the pip reader `pythscribe/data/_pandas_reader.py` (`_missing_kind`, `_read_admitted`, `_read_object`),
the K2 `engine.py::field_lane` masked-row rule and `_batch.run_batch`/`slice_column`'s chunking;
`shippedLoader` transliterates the emitted batch-entry row loop
(`crates/pyths_codegen_wasm/src/engine.rs` L3265–3480). Both are pinned to `origin/main` d720d0b.

**Honest scope (§2.4, verbatim in TRUST.md).**
  * `observeRef` is a transliteration of the A0 table, not pandas. Its faithfulness is a binding
    obligation (F9): `verification/engine_b2_shipped_binding.py` checks every `#guard observeRef …` pin
    below against live pandas 3.0.x `engine="python"` and the shipped `engine=wasm`.
  * `category` under `Series.map` is refused (R-A2-3) and is outside `Src`. Strings (A.4), `boolean`
    masked (refused as a common dtype by D-1) and D-3's partial NA *operations* are out of the theorem;
    `int64`/`float64` common rows are IN as `applyNumpy` (reachable only through `npFloat64`); the
    numpy-under-masked cell is excluded by `cellAdmitted` (witnessed and refused).
  * Floats are exact bit patterns because B2 involves no arithmetic: a load is a bit move. The float slot
    is the spec's raw `Nat`, copied. The INT64 slot is the 64-bit two's-complement word on every value an
    `Int64` column can hold (`encI64_inRange`, `decI64_word`); `Src.maskedInt64` carries an unbounded `Int`
    that pandas cannot construct past `[-2^63, 2^63)`, and there the model extends the slot injectively
    above `2^64` so that the statement stays over the spec's `Src`, unnarrowed.
  * The writer's out-of-memory halving retry (`run_batch` re-runs a chunk at half size) is not modelled;
    the theorem holds at EVERY fixed `k ≥ 1`, and every chunk carries the whole column's classification.
  * The loader's INTERNAL arms (a 0 validity bit under NONE_POSSIBLE in K2; AS_NAN_FLOAT on an int lane)
    are total in the model only because `Loader.load` is; `shippedRows_missing_kind` proves the shipped
    writer never writes them. Polars (D-9 `skip_nulls`) and `na_action="ignore"` skipped rows are out. -/

/-- What a UDF observes for one cell. This is domain-complete over the admitted numeric cells
    (F9): an int, a float given as its exact 64-bit pattern (NaN INCLUDED, sign and payload
    kept, since a load is a bit move, IC-5), `None`, or `pd.NA`. -/
inductive Obs where
  | oint (n : Int) | ofloat (bits : Nat) | onone | ona
  deriving DecidableEq, Repr

/-- The pandas source column kinds in the B2 scope, taken from the A0 observation table
    (A0-P §3). Every constructor is one row of that table. -/
inductive Src where
  | npFloat64 (cells : List Nat)                 -- raw f64 bits; NaN is a value
  | maskedFloat64 (cells : List (Option Nat))    -- Float64; none = NA
  | maskedInt64 (cells : List (Option Int))      -- Int64;   none = NA
  | objFloatNone (cells : List (Option Nat))     -- object column: float or None (D-8)
  deriving Repr

/-- The entry point, with `apply(axis=1)` split by the common row dtype `C` (D-1's ONE rule;
    fable r2 B2): `applyObject` = `C` is `object` (each column's own `to_numpy(object)`);
    `applyMasked` = `C` is the column's masked dtype (`Float64` row / `Int64` row), where the
    row is `C._from_sequence(...)` and NA **and** a real NaN become `pd.NA`. A numpy column under
    a masked `C` is refused by D-1, so it is not a cell of `Src × Entry` (see `cellAdmitted`).
    `applyNumpy`: C ∈ {int64, float64} (numpy common row dtype; fable r3 SF8). The most common
    apply frame. -/
inductive Entry where | seriesMap | applyObject | applyMasked | applyNumpy
  deriving DecidableEq, Repr

def nanBits : Nat := 0x7ff8000000000000              -- the canonical quiet NaN pandas yields
def isNaNBits (b : Nat) : Bool :=                    -- exponent all ones, mantissa nonzero
  (b / 2 ^ 52) % 2 ^ 11 = 2 ^ 11 - 1 && b % 2 ^ 52 ≠ 0

/-- `m / 2^s` rounded to nearest, ties to even (`s ≥ 1`). -/
def rneShift (m s : Nat) : Nat :=
  if m % 2 ^ s > 2 ^ (s - 1) ∨ (m % 2 ^ s = 2 ^ (s - 1) ∧ (m / 2 ^ s) % 2 = 1)
  then m / 2 ^ s + 1 else m / 2 ^ s

/-- The unsigned part (exponent and mantissa) of the binary64 nearest to a positive `m`. A
    magnitude past the largest finite double is `inf` (numpy's `astype(float64)`; unreachable
    from an `Int64` column, whose magnitudes are ≤ 2^63). -/
def natToF64Mag (m : Nat) : Nat :=
  let e := Nat.log2 m
  if e ≤ 52 then (e + 1023) * 2 ^ 52 + (m * 2 ^ (52 - e) - 2 ^ 52)
  else
    let q := rneShift m (e - 52)
    let e' := if q = 2 ^ 53 then e + 1 else e
    let q' := if q = 2 ^ 53 then 2 ^ 52 else q
    if e' > 1023 then 2047 * 2 ^ 52 else (e' + 1023) * 2 ^ 52 + (q' - 2 ^ 52)

/-- The IEEE-754 binary64 bit pattern of the double nearest to `n`, ties-to-even (what
    `numpy.astype(float64)` produces). Its faithfulness is F9-pinned by the `#guard`s below at
    3, 2^53, 2^53+1, 2^63−1 (and more) against CPython 3.14.7 `struct.pack('<d', float(n))`. -/
def intToF64Bits (n : Int) : Nat :=
  if n = 0 then 0 else (if n < 0 then 2 ^ 63 else 0) + natToF64Mag n.natAbs

/-- **REFERENCE: the A0 observation table, as a function of the WHOLE column.** This is the
    `engine="python"` oracle. It is F9-pinned to live pandas by the binding harness
    (`verification/engine_b2_shipped_binding.py`), and it contains no target symbols. -/
def observeRef : Src → Entry → Nat → Option Obs
  | .npFloat64 cs, _, i          => cs[i]?.map .ofloat                       -- NaN stays a float (all entries incl. applyNumpy)
  | .maskedFloat64 cs, .seriesMap, i => cs[i]?.map (fun c => .ofloat (c.getD nanBits))  -- NA -> nan
  | .maskedFloat64 cs, .applyObject, i => cs[i]?.map (fun c => c.elim .ona .ofloat)   -- real NaN stays a float
  | .maskedFloat64 cs, .applyMasked, i =>                                    -- NA AND a real NaN -> pd.NA
      cs[i]?.map (fun c => c.elim .ona (fun b => if isNaNBits b then .ona else .ofloat b))
  | .maskedFloat64 cs, .applyNumpy, i => cs[i]?.map (fun c => c.elim .ona .ofloat)    -- not admitted (cellAdmitted)
  | .maskedInt64 cs, .seriesMap, i =>
      if cs.any Option.isNone                                                 -- WHOLE-column rule
      then cs[i]?.map (fun c => .ofloat (c.elim nanBits intToF64Bits))        -- every row a float
      else cs[i]?.map (fun c => .oint (c.getD 0))
  | .maskedInt64 cs, .applyObject, i => cs[i]?.map (fun c => c.elim .ona .oint)
  | .maskedInt64 cs, .applyMasked, i => cs[i]?.map (fun c => c.elim .ona .oint)   -- value: np.int64 (D-1 semantics)
  | .maskedInt64 cs, .applyNumpy, i => cs[i]?.map (fun c => c.elim .ona .oint)    -- not admitted (cellAdmitted)
  | .objFloatNone cs, _, i       => cs[i]?.map (fun c => c.elim .onone .ofloat)

/-- D-8's object admission (`admission._admit_object`, both entry points): pandas'
    `infer_dtype(skipna=True)` must be `floating`, i.e. the object column holds at least one cell that is
    a float and not a NaN (`skipna` drops `None` AND every NaN). A column of only `None`s and NaNs is
    `empty` and the pip reader REFUSES it, `WasmEngineRefusal(reason="object-dtype")` (Codex D2b r1 B1:
    the round-1 `cellAdmitted` admitted `.objFloatNone [none]`, where the model observed `onone` for a
    source the shipped engine never reads). Such a column is outside the theorem's domain; the binding
    replays the refusal on the shipped engine (`#guard cellAdmitted … = false  -- refused: <reason>`). -/
def objHasFloat (cs : List (Option Nat)) : Bool := cs.any (fun c => c.any (fun b => !isNaNBits b))

/-- D-1's admission on the B2 domain: the one refused cell is a numpy column under a masked
    `C`. The refusal is WITNESSED (`{a: float64 nan, b: Float64}` → `<NA>`,
    `evidence/observe_engine_python_5_row_mechanism.py`), STATED here, and NOT claimed
    elsewhere: the legitimate honest boundary of the skill, not F3. An `object` column is admitted
    only when D-8 admits it (`objHasFloat`). -/
def cellAdmitted : Src → Entry → Bool
  | .npFloat64 _, .applyMasked => false           -- numpy under a masked C: refused (witnessed)
  | .objFloatNone _, .applyMasked => false
  | .maskedFloat64 _, .applyNumpy => false        -- unreachable: a masked column forces a masked/object C
  | .maskedInt64 _, .applyNumpy => false
  | .objFloatNone _, .applyNumpy => false         -- unreachable: an object column forces C = object
  | .objFloatNone cs, _ => objHasFloat cs         -- D-8: an object column of only None/NaN is refused
  | _, _ => true

/-- The wire slot (the R-A2-6 ColumnDesc projected to one cell). -/
structure Slot where
  valid : Bool
  bits  : Nat       -- FLOAT64 bits or INT64 two's-complement value, per `tag`
  deriving DecidableEq, Repr
inductive WTag where | f64 | i64 deriving DecidableEq, Repr
inductive MKind where | none_possible | asNone | asNanFloat | asPdNA deriving DecidableEq, Repr

/-- The HOST side (a knob): the writer turns a source column, the entry point and a chunk
    size into (tag, kind, slots) per chunk. -/
structure Writer where
  write : Src → Entry → Nat → List (WTag × MKind × List Slot)

/-- The KERNEL side (a knob): the emitted loader turns (tag, kind, slot) into an observation. -/
structure Loader where
  load : WTag → MKind → Slot → Obs

/-- The rows of a chunk list, in order, each with its chunk's (tag, kind): row `i` of the batch
    is entry `i` (the host's `row_base` is the running sum of the chunk sizes, `_batch.run_batch`). -/
def flatRows (cs : List (WTag × MKind × List Slot)) : List (WTag × MKind × Slot) :=
  cs.flatMap (fun c => c.2.2.map (fun sl => (c.1, c.2.1, sl)))

/-- Row `i`'s observation: locate it in `W.write s e k` and apply `L.load` to its chunk's tag,
    kind and its slot. `none` past the last row. -/
def observeAt (W : Writer) (L : Loader) (s : Src) (e : Entry) (k i : Nat) : Option Obs :=
  (flatRows (W.write s e k))[i]?.map (fun r => L.load r.1 r.2.1 r.2.2)

/-- **The B2 predicate: ONE predicate, and every world instantiates it.** For every source
    column, entry point, CHUNK SIZE k ≥ 1 and row i, the observation the kernel makes equals
    the reference. It ranges over BOTH knobs (F10), and over the chunk size, so a writer that
    classifies per chunk is falsifiable. -/
def B2Preserves (W : Writer) (L : Loader) : Prop :=
  ∀ (s : Src) (e : Entry) (k : Nat), cellAdmitted s e = true → 0 < k → ∀ i,
    (observeAt W L s e k i) = observeRef s e i

/-! ### The shipped pair (transliterations, pinned to `origin/main` d720d0b) -/

/-- The INT64 slot. On every value an `Int64` column holds (`[-2^63, 2^63)`) this IS the 64-bit
    two's-complement value the reader writes (`encI64_inRange`). `Src.maskedInt64` carries an
    unbounded `Int` that pandas cannot construct past that range; there the model's slot extends
    the encoding injectively above `2^64` (never a shipped bit pattern) so that the statement can
    stay over the spec's `Src` unnarrowed. -/
def encI64 : Int → Nat
  | .ofNat m => if m < 2 ^ 63 then m else 2 ^ 64 + 2 * m
  | .negSucc m => if m < 2 ^ 63 then 2 ^ 64 - (m + 1) else 2 ^ 64 + 2 * m + 1

/-- The emitted int lane's load of an INT64 slot: `i64.load`, i.e. the signed reading of the
    64-bit word (`decI64_word`), extended to the model-only slots above `2^64`. -/
def decI64 (b : Nat) : Int :=
  if b < 2 ^ 63 then .ofNat b
  else if b < 2 ^ 64 then .negSucc (2 ^ 64 - b - 1)
  else if (b - 2 ^ 64) % 2 = 0 then .ofNat ((b - 2 ^ 64) / 2)
  else .negSucc ((b - 2 ^ 64 - 1) / 2)

/-- The spine's WRITER on one whole column (classification BEFORE chunking, R-A2-2/R-A2-5):
    `pythscribe/data/_pandas_reader.py` `_missing_kind` + `_read_admitted` (np-float: tag FLOAT64,
    NONE_POSSIBLE, no bitmap; masked: `to_numpy(dtype, na_value=nan|0)` + `isna()`, kind AS_NAN_FLOAT
    under `Series.map`, AS_PD_NA under `apply`; masked-int with a missing row under `Series.map`:
    EVERY row `to_numpy(float64)`, `int_as_float`), `_read_object` (object float/None: FLOAT64,
    AS_NONE, `None` → validity 0), and, under `applyMasked`, `engine.py::field_lane`'s
    `C._from_sequence` rule (`valid & ~isnan`, AS_PD_NA). -/
def shippedRows : Src → Entry → WTag × MKind × List Slot
  | .npFloat64 cs, _ => (.f64, .none_possible, cs.map (fun b => ⟨true, b⟩))
  | .maskedFloat64 cs, .seriesMap => (.f64, .asNanFloat, cs.map (fun c => ⟨c.isSome, c.getD nanBits⟩))
  | .maskedFloat64 cs, .applyMasked =>
      (.f64, .asPdNA, cs.map (fun c => ⟨c.isSome && !isNaNBits (c.getD nanBits), c.getD nanBits⟩))
  | .maskedFloat64 cs, _ => (.f64, .asPdNA, cs.map (fun c => ⟨c.isSome, c.getD nanBits⟩))
  | .maskedInt64 cs, .seriesMap =>
      if cs.any Option.isNone
      then (.f64, .asNanFloat, cs.map (fun c => ⟨c.isSome, c.elim nanBits intToF64Bits⟩))
      else (.i64, .asNanFloat, cs.map (fun c => ⟨true, encI64 (c.getD 0)⟩))
  | .maskedInt64 cs, _ => (.i64, .asPdNA, cs.map (fun c => ⟨c.isSome, encI64 (c.getD 0)⟩))
  | .objFloatNone cs, _ => (.f64, .asNone, cs.map (fun c => ⟨c.isSome, c.getD nanBits⟩))

/-- Groups of `k` (the last one shorter), by structural recursion on a fuel bound. -/
def chunksAux {α : Type} (k : Nat) : Nat → List α → List (List α)
  | 0, _ => []
  | _ + 1, [] => []
  | n + 1, x :: xs => (x :: xs).take k :: chunksAux k n ((x :: xs).drop k)

def chunksOf {α : Type} (k : Nat) (xs : List α) : List (List α) := chunksAux k xs.length xs

/-- `_batch.run_batch` + `slice_column`: every chunk carries the WHOLE column's tag and kind. -/
def chunked (r : WTag × MKind × List Slot) (k : Nat) : List (WTag × MKind × List Slot) :=
  (chunksOf k r.2.2).map (fun c => (r.1, r.2.1, c))

/-- The SHIPPED writer: the whole-column classification, then chunks of `k` rows. -/
def shippedWriter : Writer := ⟨fun s e k => chunked (shippedRows s e) k⟩

/-- The emitted batch-entry loader (`crates/pyths_codegen_wasm/src/engine.rs`, the row loop at
    L3265–3480 @ d720d0b): a 1 validity bit loads the value (`f64.load` = the bits; `i64.load`);
    a 0 bit observes the slot's missing object by the desc's MISSING kind (AS_NONE → `None`,
    AS_PD_NA → `pd.NA`, AS_NAN_FLOAT on a float lane → the canonical quiet NaN, whatever the slot
    holds). The remaining arms (a 0 bit under NONE_POSSIBLE: a SKIPPED row in K1 / INTERNAL in K2;
    AS_NAN_FLOAT on an int lane: INTERNAL `want_mk`) are never written by `shippedWriter`
    (`shippedRows_missing_kind`); the model gives them a value only because `Loader.load` is total. -/
def shippedLoad : WTag → MKind → Slot → Obs
  | .f64, _, ⟨true, b⟩ => .ofloat b
  | .i64, _, ⟨true, b⟩ => .oint (decI64 b)
  | _, .asNone, ⟨false, _⟩ => .onone
  | _, .asPdNA, ⟨false, _⟩ => .ona
  | _, .asNanFloat, ⟨false, _⟩ => .ofloat nanBits
  | _, .none_possible, ⟨false, _⟩ => .onone

def shippedLoader : Loader := ⟨shippedLoad⟩

/-! ### Lemmas -/

theorem decI64_encI64 (n : Int) : decI64 (encI64 n) = n := by
  cases n with
  | ofNat m =>
    simp only [encI64]
    by_cases h : m < 2 ^ 63
    · rw [if_pos h]; unfold decI64; rw [if_pos h]
    · rw [if_neg h]; unfold decI64
      rw [if_neg (by omega), if_neg (by omega), if_pos (by omega)]
      exact congrArg Int.ofNat (by omega)
  | negSucc m =>
    simp only [encI64]
    by_cases h : m < 2 ^ 63
    · rw [if_pos h]; unfold decI64
      rw [if_neg (by omega), if_pos (by omega)]
      exact congrArg Int.negSucc (by omega)
    · rw [if_neg h]; unfold decI64
      rw [if_neg (by omega), if_neg (by omega), if_neg (by omega)]
      exact congrArg Int.negSucc (by omega)
/-- On every value an `Int64` column holds, the model's slot IS the shipped 64-bit
    two's-complement word (`n mod 2^64`). -/
theorem encI64_inRange (n : Int) (h1 : -2 ^ 63 ≤ n) (h2 : n < 2 ^ 63) :
    (encI64 n : Int) = n % 2 ^ 64 := by
  cases n with
  | ofNat m =>
    simp only [Int.ofNat_eq_natCast] at *
    have : m < 2 ^ 63 := by omega
    simp only [encI64, this, if_true]; omega
  | negSucc m =>
    have : m < 2 ^ 63 := by omega
    simp only [encI64, this, if_true]; omega
/-- On a 64-bit word, the loader's `decI64` is exactly `i64.load`'s signed reading. -/
theorem decI64_word (b : Nat) (h : b < 2 ^ 64) :
    decI64 b = if b < 2 ^ 63 then (b : Int) else (b : Int) - 2 ^ 64 := by
  unfold decI64
  by_cases h1 : b < 2 ^ 63
  · rw [if_pos h1, if_pos h1]; rfl
  · rw [if_neg h1, if_neg h1, if_pos h]; omega

theorem chunksAux_flatten {α : Type} (k : Nat) (hk : 0 < k) :
    ∀ (n : Nat) (xs : List α), xs.length ≤ n → (chunksAux k n xs).flatten = xs
  | 0, xs, h => by
    have : xs = [] := List.eq_nil_of_length_eq_zero (by omega)
    subst this; rfl
  | _ + 1, [], _ => rfl
  | n + 1, x :: xs, h => by
    simp only [chunksAux, List.flatten_cons]
    rw [chunksAux_flatten k hk n _ (by simp only [List.length_drop, List.length_cons] at h ⊢; omega)]
    exact List.take_append_drop k (x :: xs)

theorem chunksOf_flatten {α : Type} (k : Nat) (hk : 0 < k) (xs : List α) :
    (chunksOf k xs).flatten = xs :=
  chunksAux_flatten k hk _ xs (Nat.le_refl _)

theorem flatRows_tagged (t : WTag) (m : MKind) (cs : List (List Slot)) :
    flatRows (cs.map (fun c => (t, m, c))) = cs.flatten.map (fun sl => (t, m, sl)) := by
  induction cs with
  | nil => rfl
  | cons c cs ih =>
    simp only [List.map_cons, flatRows, List.flatMap_cons, List.flatten_cons, List.map_append] at ih ⊢
    rw [ih]

/-- Chunk-size invariance of any writer that classifies before chunking: row `i` is the
    whole-column row `i`, at every `k ≥ 1`. -/
theorem observeAt_chunked (rows : Src → Entry → WTag × MKind × List Slot) (L : Loader)
    (s : Src) (e : Entry) (k i : Nat) (hk : 0 < k) :
    observeAt ⟨fun s e k => chunked (rows s e) k⟩ L s e k i
      = (rows s e).2.2[i]?.map (L.load (rows s e).1 (rows s e).2.1) := by
  simp only [observeAt, chunked, flatRows_tagged, chunksOf_flatten k hk, List.getElem?_map,
    Option.map_map]
  rfl

/-- The loader's INTERNAL / skipped-row arms are unreachable from the shipped writer: every
    missing slot it writes is AS_NONE, AS_PD_NA, or AS_NAN_FLOAT on a FLOAT64 column. -/
theorem shippedRows_missing_kind (s : Src) (e : Entry) (sl : Slot)
    (h : sl ∈ (shippedRows s e).2.2) (hv : sl.valid = false) :
    (shippedRows s e).2.1 = .asNone ∨ (shippedRows s e).2.1 = .asPdNA
      ∨ ((shippedRows s e).2.1 = .asNanFloat ∧ (shippedRows s e).1 = .f64) := by
  cases s with
  | npFloat64 cs =>
    simp only [shippedRows, List.mem_map] at h
    obtain ⟨_, _, rfl⟩ := h; simp at hv
  | maskedFloat64 cs => cases e <;> simp [shippedRows]
  | maskedInt64 cs =>
    cases e with
    | seriesMap =>
      by_cases ha : cs.any Option.isNone = true
      · simp [shippedRows, ha]
      · simp only [Bool.not_eq_true] at ha
        simp only [shippedRows, ha, Bool.false_eq_true, if_false, List.mem_map] at h ⊢
        obtain ⟨_, _, rfl⟩ := h; simp at hv
    | _ => simp [shippedRows]
  | objFloatNone cs => cases e <;> simp [shippedRows]

/-! ### The theorem -/

/-- **B2.** The shipped writer and the emitted loader observe every admitted cell, at every chunk
    size, exactly as `engine="python"` (the A0 table). -/
theorem preservationB2 : B2Preserves shippedWriter shippedLoader := by
  intro s e k hadm hk i
  rw [shippedWriter, observeAt_chunked _ _ _ _ _ _ hk]
  cases s with
  | npFloat64 cs =>
    simp only [shippedRows, List.getElem?_map, Option.map_map]
    cases e <;> simp only [observeRef] <;> rfl
  | maskedFloat64 cs =>
    cases e <;> simp only [cellAdmitted] at hadm <;>
      simp only [shippedRows, observeRef, List.getElem?_map, Option.map_map] <;>
      cases cs[i]? with
      | none => rfl
      | some c =>
        cases c with
        | none => rfl
        | some b =>
          simp only [Option.map_some, Function.comp, shippedLoader, shippedLoad, Option.isSome_some,
            Option.getD_some, Option.elim, Bool.true_and]
          try (cases isNaNBits b <;> rfl)
  | maskedInt64 cs =>
    cases e <;> simp only [cellAdmitted] at hadm
    · by_cases ha : cs.any Option.isNone = true
      · simp only [shippedRows, observeRef, ha, if_true, List.getElem?_map, Option.map_map]
        cases cs[i]? with
        | none => rfl
        | some c => cases c <;> rfl
      · simp only [Bool.not_eq_true] at ha
        simp only [shippedRows, observeRef, ha, Bool.false_eq_true, if_false, List.getElem?_map,
          Option.map_map]
        cases cs[i]? with
        | none => rfl
        | some c =>
          cases c with
          | none => rfl
          | some n =>
            simp only [Option.map_some, Function.comp, shippedLoader, shippedLoad, Option.getD_some,
              decI64_encI64]
    all_goals
      simp only [shippedRows, observeRef, List.getElem?_map, Option.map_map]
      cases cs[i]? with
      | none => rfl
      | some c =>
        cases c with
        | none => rfl
        | some n =>
          simp only [Option.map_some, Function.comp, shippedLoader, shippedLoad, Option.isSome_some,
            Option.getD_some, Option.elim, decI64_encI64]
  | objFloatNone cs =>
    cases e <;> simp only [cellAdmitted] at hadm <;>
      simp only [shippedRows, observeRef, List.getElem?_map, Option.map_map] <;>
      cases cs[i]? with
      | none => rfl
      | some c => cases c <;> rfl


/-! ### The refutations: each wrong world fails the SAME `B2Preserves` (§2.2) -/

/-- STUB: pandas' own Arrow export (C-1/C-2, #511). Every NaN cell of a FLOAT64 column with no
    missing row becomes a validity-0 slot of kind `asNone` (the runtime twin is
    `PYTHSCRIBE_TEST_FAULT=nan_to_null`, `engine.py::map_series` L1174 / the K2 twin L1551: a
    FLOAT64 column with `null_count == 0` gets validity `~isnan` and AS_NONE). A numpy-float64 NaN
    is therefore turned into a null. -/
def nanToNullRows : WTag × MKind × List Slot → WTag × MKind × List Slot
  | (.f64, m, sl) =>
      if sl.all (·.valid) then (.f64, .asNone, sl.map (fun x => ⟨!isNaNBits x.bits, x.bits⟩))
      else (.f64, m, sl)
  | r => r

def nanToNullWriter : Writer := ⟨fun s e k => chunked (nanToNullRows (shippedRows s e)) k⟩

/-- **REQUIRED.** Witness: `npFloat64 [bits 1.5, nanBits]`, `seriesMap`, k = 1, i = 1. The
    reference is `ofloat nanBits` (the UDF sees nan; `x is None` is False). The stub observes
    `onone`. It is refuted on the SAME `B2Preserves`, with the shipped loader unchanged, so the
    failure is attributable to the writer. -/
theorem nanToNull_stub_fails : ¬ B2Preserves nanToNullWriter shippedLoader := by
  intro h
  have := h (.npFloat64 [0x3ff8000000000000, nanBits]) .seriesMap 1 rfl (by decide) 1
  revert this; decide

/-- The same collapse on the numpy-row path (`applyNumpy`, fable r3 SF8). -/
theorem nanToNullApplyNumpy_stub_fails : ¬ B2Preserves nanToNullWriter shippedLoader := by
  intro h
  have := h (.npFloat64 [0x3ff8000000000000, nanBits]) .applyNumpy 1 rfl (by decide) 1
  revert this; decide

/-- STUB: pd.NA observed as None (an AS_PD_NA column written as AS_NONE). -/
def naAsNoneWriter : Writer :=
  ⟨fun s e k =>
    let r := shippedRows s e
    chunked (r.1, (if r.2.1 = .asPdNA then .asNone else r.2.1), r.2.2) k⟩

theorem naAsNone_stub_fails : ¬ B2Preserves naAsNoneWriter shippedLoader := by
  intro h
  have := h (.maskedFloat64 [some 0x3ff8000000000000, none]) .applyObject 1 rfl (by decide) 1
  revert this; decide

/-- STUB: `apply` treated like `map` (the masked column's NA observed as nan under apply). -/
def naAsNanUnderApplyWriter : Writer :=
  ⟨fun s e k => chunked (shippedRows s (match e with
    | .applyObject | .applyMasked => .seriesMap | e => e)) k⟩

theorem naAsNanUnderApply_stub_fails : ¬ B2Preserves naAsNanUnderApplyWriter shippedLoader := by
  intro h
  have := h (.maskedFloat64 [some 0x3ff8000000000000, none]) .applyObject 1 rfl (by decide) 1
  revert this; decide

/-- STUB: the Int64 NA rule decided PER CHUNK (each chunk classified alone; the runtime twin is
    `PYTHSCRIBE_TEST_FAULT=per_chunk_null_count`). -/
def perChunkInt64Writer : Writer :=
  ⟨fun s e k => match s, e with
    | .maskedInt64 cs, .seriesMap => (chunksOf k cs).map (fun c => shippedRows (.maskedInt64 c) .seriesMap)
    | s, e => chunked (shippedRows s e) k⟩

/-- The per-chunk witness needs k = 1: the only size at which row 0's chunk has no NA. -/
theorem perChunkInt64_stub_fails : ¬ B2Preserves perChunkInt64Writer shippedLoader := by
  intro h
  have := h (.maskedInt64 [some 3, none]) .seriesMap 1 rfl (by decide) 0
  revert this; decide

/-- STUB (the LOADER knob, F10): an AS_NONE missing slot read as nan. -/
def noneAsNanLoader : Loader :=
  ⟨fun t m sl => if m = .asNone ∧ sl.valid = false then .ofloat nanBits else shippedLoad t m sl⟩

theorem noneAsNan_stub_fails : ¬ B2Preserves shippedWriter noneAsNanLoader := by
  intro h
  have := h (.objFloatNone [some 0x3ff8000000000000, none]) .seriesMap 1 rfl (by decide) 1
  revert this; decide

/-- STUB: `Float64` missingness under a masked row decided by the mask only (the real NaN, mask
    False, stays a value; the runtime twin is `PYTHSCRIBE_TEST_FAULT=k2_mask_only`). -/
def maskOnlyWriter : Writer :=
  ⟨fun s e k => match s, e with
    | .maskedFloat64 cs, .applyMasked =>
        chunked (.f64, .asPdNA, cs.map (fun c => ⟨c.isSome, c.getD nanBits⟩)) k
    | s, e => chunked (shippedRows s e) k⟩

theorem maskOnly_stub_fails : ¬ B2Preserves maskOnlyWriter shippedLoader := by
  intro h
  have := h (.maskedFloat64 [some nanBits]) .applyMasked 1 rfl (by decide) 0
  revert this; decide

/-- STUB: the masked-row NaN→NA rule applied to `object` rows (fable r2 B2: the r2-draft
    `observeRef` had exactly this bug). -/
def isnaOnObjectRowsWriter : Writer :=
  ⟨fun s e k => match s, e with
    | .maskedFloat64 cs, .applyObject => chunked (shippedRows (.maskedFloat64 cs) .applyMasked) k
    | s, e => chunked (shippedRows s e) k⟩

theorem isnaOnObjectRows_stub_fails : ¬ B2Preserves isnaOnObjectRowsWriter shippedLoader := by
  intro h
  have := h (.maskedFloat64 [some nanBits]) .applyObject 1 rfl (by decide) 0
  revert this; decide

/-! ### SPOTs (client facts proved THROUGH `preservationB2`, §2.3) -/

/-- "`x is None` is False on a numpy-float64 NaN row". -/
theorem spotB2_npNaN_not_none :
    observeAt shippedWriter shippedLoader (.npFloat64 [0x3ff8000000000000, nanBits]) .seriesMap 1 1
      ≠ some .onone := by
  rw [preservationB2 _ _ _ rfl (by decide)]
  simp [observeRef]

/-- The Int64-with-NA whole-column rule, at row 0 of chunk 1 (k = 1). -/
theorem spotB2_int64NA_float :
    observeAt shippedWriter shippedLoader (.maskedInt64 [some 3, none]) .seriesMap 1 0
      = some (.ofloat (intToF64Bits 3)) := by
  rw [preservationB2 _ _ _ rfl (by decide)]
  simp [observeRef]

/-! ### F9 pins

`intToF64Bits` against CPython 3.14.7 `struct.unpack('<Q', struct.pack('<d', float(n)))` (2026-11-03). -/
#guard intToF64Bits 0 = 0x0
#guard intToF64Bits 1 = 0x3ff0000000000000
#guard intToF64Bits 3 = 0x4008000000000000
#guard intToF64Bits (-3) = 0xc008000000000000
#guard intToF64Bits (2 ^ 52) = 0x4330000000000000
#guard intToF64Bits (2 ^ 53) = 0x4340000000000000
#guard intToF64Bits (2 ^ 53 + 1) = 0x4340000000000000   -- a tie: to even
#guard intToF64Bits (2 ^ 53 + 3) = 0x4340000000000002   -- a tie: to even (up)
#guard intToF64Bits (2 ^ 63 - 1) = 0x43e0000000000000   -- rounds up to 2^63
#guard intToF64Bits (-(2 ^ 63)) = 0xc3e0000000000000
#guard isNaNBits nanBits && !isNaNBits 0x7ff0000000000000 && !isNaNBits 0x3ff8000000000000

/-! `observeRef` pins: one per admitted `Src × Entry` cell, plus every stub witness. Each is
replayed against LIVE pandas 3.0.x `engine="python"` and the shipped `engine=wasm` by
`verification/engine_b2_shipped_binding.py` (it parses exactly the lines below: keep the shape
`#guard observeRef (<Src>) .<entry> <row> = some (<Obs>)`). -/
#guard observeRef (.npFloat64 [0x3ff8000000000000, 0x7ff8000000000000]) .seriesMap 1 = some (.ofloat 0x7ff8000000000000)
#guard observeRef (.npFloat64 [0x3ff8000000000000, 0x7ff8000000000000]) .seriesMap 0 = some (.ofloat 0x3ff8000000000000)
#guard observeRef (.npFloat64 [0x3ff8000000000000, 0x7ff8000000000000]) .applyObject 1 = some (.ofloat 0x7ff8000000000000)
#guard observeRef (.npFloat64 [0x3ff8000000000000, 0x7ff8000000000000]) .applyNumpy 1 = some (.ofloat 0x7ff8000000000000)
#guard observeRef (.maskedFloat64 [some 0x3ff8000000000000, none]) .seriesMap 1 = some (.ofloat 0x7ff8000000000000)
#guard observeRef (.maskedFloat64 [some 0x3ff8000000000000, none]) .applyObject 1 = some .ona
#guard observeRef (.maskedFloat64 [some 0x3ff8000000000000, none]) .applyMasked 1 = some .ona
#guard observeRef (.maskedFloat64 [some 0x3ff8000000000000, none]) .applyMasked 0 = some (.ofloat 0x3ff8000000000000)
#guard observeRef (.maskedFloat64 [some 0x7ff8000000000000]) .applyMasked 0 = some .ona
#guard observeRef (.maskedFloat64 [some 0x7ff8000000000000]) .applyObject 0 = some (.ofloat 0x7ff8000000000000)
#guard observeRef (.maskedFloat64 [some 0x7ff8000000000000]) .seriesMap 0 = some (.ofloat 0x7ff8000000000000)
#guard observeRef (.maskedInt64 [some 3, none]) .seriesMap 0 = some (.ofloat 0x4008000000000000)
#guard observeRef (.maskedInt64 [some 3, none]) .seriesMap 1 = some (.ofloat 0x7ff8000000000000)
#guard observeRef (.maskedInt64 [some 3, some 4]) .seriesMap 0 = some (.oint 3)
#guard observeRef (.maskedInt64 [some 3, none]) .applyObject 0 = some (.oint 3)
#guard observeRef (.maskedInt64 [some 3, none]) .applyObject 1 = some .ona
#guard observeRef (.maskedInt64 [some 3, none]) .applyMasked 0 = some (.oint 3)
#guard observeRef (.maskedInt64 [some 3, none]) .applyMasked 1 = some .ona
#guard observeRef (.objFloatNone [some 0x3ff8000000000000, none]) .seriesMap 1 = some .onone
#guard observeRef (.objFloatNone [some 0x3ff8000000000000, none]) .seriesMap 0 = some (.ofloat 0x3ff8000000000000)
#guard observeRef (.objFloatNone [some 0x3ff8000000000000, none]) .applyObject 1 = some .onone

/-! Refusal pins: the cells `cellAdmitted` EXCLUDES that a real pandas object can reach, each with the
reason the shipped engine refuses it (replayed by the binding: `WasmEngineRefusal.reason`, no crossing, no
fallback; keep the shape `#guard cellAdmitted (<Src>) .<entry> = false  -- refused: <reason>`). -/
#guard cellAdmitted (.objFloatNone [none]) .seriesMap = false  -- refused: object-dtype
#guard cellAdmitted (.objFloatNone [none, none]) .applyObject = false  -- refused: object-dtype
#guard cellAdmitted (.objFloatNone [some 0x7ff8000000000000]) .seriesMap = false  -- refused: object-dtype
#guard cellAdmitted (.objFloatNone [some 0x7ff8000000000000, none]) .applyObject = false  -- refused: object-dtype
#guard cellAdmitted (.npFloat64 [0x3ff8000000000000, 0x7ff8000000000000]) .applyMasked = false  -- refused: row-conversion-not-exact
#guard cellAdmitted (.objFloatNone [some 0x7ff8000000000000, some 0x3ff8000000000000]) .seriesMap = true
#guard cellAdmitted (.objFloatNone [none, some 0x8000000000000000]) .applyObject = true

/-- The (tag, missing kind) the shipped writer stamps on EVERY chunk's ColumnDesc for a column
    (the writer knob's classification, read back by the binding from the WRITTEN desc as
    `last_batch_meta`, R-A2-7). -/
def shippedMeta (s : Src) (e : Entry) : WTag × MKind := ((shippedRows s e).1, (shippedRows s e).2.1)

/-- Every chunk carries `shippedMeta`, at every chunk size. -/
theorem shippedWriter_meta (s : Src) (e : Entry) (k : Nat) :
    ∀ c ∈ shippedWriter.write s e k, (c.1, c.2.1) = shippedMeta s e := by
  intro c hc
  simp only [shippedWriter, chunked, List.mem_map] at hc
  obtain ⟨_, _, rfl⟩ := hc
  rfl

/-! `shippedMeta` pins: the `Series.map` columns of the pins above (the binding reads every chunk's
`last_batch_meta` back from the written desc and compares, at k = 1 and at the default chunk size;
keep the shape `#guard shippedMeta (<Src>) .<entry> = (.<tag>, .<kind>)`). -/
#guard shippedMeta (.npFloat64 [0x3ff8000000000000, 0x7ff8000000000000]) .seriesMap = (.f64, .none_possible)
#guard shippedMeta (.maskedFloat64 [some 0x3ff8000000000000, none]) .seriesMap = (.f64, .asNanFloat)
#guard shippedMeta (.maskedFloat64 [some 0x7ff8000000000000]) .seriesMap = (.f64, .asNanFloat)
#guard shippedMeta (.maskedInt64 [some 3, none]) .seriesMap = (.f64, .asNanFloat)
#guard shippedMeta (.maskedInt64 [some 3, some 4]) .seriesMap = (.i64, .asNanFloat)
#guard shippedMeta (.objFloatNone [some 0x3ff8000000000000, none]) .seriesMap = (.f64, .asNone)

/-! The shipped pair agrees with each pin by evaluation too (a cheap cross-check of the
transliteration; the THEOREM is `preservationB2`). -/
#guard observeAt shippedWriter shippedLoader (.maskedInt64 [some 3, none]) .seriesMap 1 0 = some (.ofloat 0x4008000000000000)
#guard observeAt shippedWriter shippedLoader (.maskedFloat64 [some 0x7ff8000000000000]) .applyMasked 7 0 = some .ona
#guard observeAt perChunkInt64Writer shippedLoader (.maskedInt64 [some 3, none]) .seriesMap 1 0 = some (.oint 3)
#guard observeAt nanToNullWriter shippedLoader (.npFloat64 [0x3ff8000000000000, 0x7ff8000000000000]) .seriesMap 1 1 = some .onone


/-! ### Per-declaration axiom pins (V-L3: each ⊆ {propext, Classical.choice, Quot.sound}) -/

/-- info: 'C2TypeRepr.Obs' does not depend on any axioms -/
#guard_msgs in
#print axioms Obs

/-- info: 'C2TypeRepr.Src' does not depend on any axioms -/
#guard_msgs in
#print axioms Src

/-- info: 'C2TypeRepr.Entry' does not depend on any axioms -/
#guard_msgs in
#print axioms Entry

/-- info: 'C2TypeRepr.nanBits' does not depend on any axioms -/
#guard_msgs in
#print axioms nanBits

/-- info: 'C2TypeRepr.isNaNBits' does not depend on any axioms -/
#guard_msgs in
#print axioms isNaNBits

/-- info: 'C2TypeRepr.rneShift' does not depend on any axioms -/
#guard_msgs in
#print axioms rneShift

/-- info: 'C2TypeRepr.natToF64Mag' does not depend on any axioms -/
#guard_msgs in
#print axioms natToF64Mag

/-- info: 'C2TypeRepr.intToF64Bits' does not depend on any axioms -/
#guard_msgs in
#print axioms intToF64Bits

/-- info: 'C2TypeRepr.observeRef' depends on axioms: [propext] -/
#guard_msgs in
#print axioms observeRef

/-- info: 'C2TypeRepr.objHasFloat' does not depend on any axioms -/
#guard_msgs in
#print axioms objHasFloat

/-- info: 'C2TypeRepr.cellAdmitted' depends on axioms: [propext] -/
#guard_msgs in
#print axioms cellAdmitted

/-- info: 'C2TypeRepr.Slot' does not depend on any axioms -/
#guard_msgs in
#print axioms Slot

/-- info: 'C2TypeRepr.WTag' does not depend on any axioms -/
#guard_msgs in
#print axioms WTag

/-- info: 'C2TypeRepr.MKind' does not depend on any axioms -/
#guard_msgs in
#print axioms MKind

/-- info: 'C2TypeRepr.Writer' does not depend on any axioms -/
#guard_msgs in
#print axioms Writer

/-- info: 'C2TypeRepr.Loader' does not depend on any axioms -/
#guard_msgs in
#print axioms Loader

/-- info: 'C2TypeRepr.flatRows' does not depend on any axioms -/
#guard_msgs in
#print axioms flatRows

/-- info: 'C2TypeRepr.observeAt' depends on axioms: [propext] -/
#guard_msgs in
#print axioms observeAt

/-- info: 'C2TypeRepr.B2Preserves' depends on axioms: [propext] -/
#guard_msgs in
#print axioms B2Preserves

/-- info: 'C2TypeRepr.encI64' does not depend on any axioms -/
#guard_msgs in
#print axioms encI64

/-- info: 'C2TypeRepr.decI64' does not depend on any axioms -/
#guard_msgs in
#print axioms decI64

/-- info: 'C2TypeRepr.shippedRows' depends on axioms: [propext] -/
#guard_msgs in
#print axioms shippedRows

/-- info: 'C2TypeRepr.chunksAux' does not depend on any axioms -/
#guard_msgs in
#print axioms chunksAux

/-- info: 'C2TypeRepr.chunksOf' does not depend on any axioms -/
#guard_msgs in
#print axioms chunksOf

/-- info: 'C2TypeRepr.chunked' does not depend on any axioms -/
#guard_msgs in
#print axioms chunked

/-- info: 'C2TypeRepr.shippedWriter' depends on axioms: [propext] -/
#guard_msgs in
#print axioms shippedWriter

/-- info: 'C2TypeRepr.shippedLoad' does not depend on any axioms -/
#guard_msgs in
#print axioms shippedLoad

/-- info: 'C2TypeRepr.shippedLoader' does not depend on any axioms -/
#guard_msgs in
#print axioms shippedLoader

/-- info: 'C2TypeRepr.decI64_encI64' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms decI64_encI64

/-- info: 'C2TypeRepr.encI64_inRange' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms encI64_inRange

/-- info: 'C2TypeRepr.decI64_word' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms decI64_word

/-- info: 'C2TypeRepr.chunksAux_flatten' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms chunksAux_flatten

/-- info: 'C2TypeRepr.chunksOf_flatten' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms chunksOf_flatten

/-- info: 'C2TypeRepr.flatRows_tagged' depends on axioms: [propext] -/
#guard_msgs in
#print axioms flatRows_tagged

/-- info: 'C2TypeRepr.observeAt_chunked' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms observeAt_chunked

/-- info: 'C2TypeRepr.shippedRows_missing_kind' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms shippedRows_missing_kind

/-- info: 'C2TypeRepr.preservationB2' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms preservationB2

/-- info: 'C2TypeRepr.nanToNullRows' depends on axioms: [propext] -/
#guard_msgs in
#print axioms nanToNullRows

/-- info: 'C2TypeRepr.nanToNullWriter' depends on axioms: [propext] -/
#guard_msgs in
#print axioms nanToNullWriter

/-- info: 'C2TypeRepr.nanToNull_stub_fails' depends on axioms: [propext] -/
#guard_msgs in
#print axioms nanToNull_stub_fails

/-- info: 'C2TypeRepr.nanToNullApplyNumpy_stub_fails' depends on axioms: [propext] -/
#guard_msgs in
#print axioms nanToNullApplyNumpy_stub_fails

/-- info: 'C2TypeRepr.naAsNoneWriter' depends on axioms: [propext] -/
#guard_msgs in
#print axioms naAsNoneWriter

/-- info: 'C2TypeRepr.naAsNone_stub_fails' depends on axioms: [propext] -/
#guard_msgs in
#print axioms naAsNone_stub_fails

/-- info: 'C2TypeRepr.naAsNanUnderApplyWriter' depends on axioms: [propext] -/
#guard_msgs in
#print axioms naAsNanUnderApplyWriter

/-- info: 'C2TypeRepr.naAsNanUnderApply_stub_fails' depends on axioms: [propext] -/
#guard_msgs in
#print axioms naAsNanUnderApply_stub_fails

/-- info: 'C2TypeRepr.perChunkInt64Writer' depends on axioms: [propext] -/
#guard_msgs in
#print axioms perChunkInt64Writer

/-- info: 'C2TypeRepr.perChunkInt64_stub_fails' depends on axioms: [propext] -/
#guard_msgs in
#print axioms perChunkInt64_stub_fails

/-- info: 'C2TypeRepr.noneAsNanLoader' does not depend on any axioms -/
#guard_msgs in
#print axioms noneAsNanLoader

/-- info: 'C2TypeRepr.noneAsNan_stub_fails' depends on axioms: [propext] -/
#guard_msgs in
#print axioms noneAsNan_stub_fails

/-- info: 'C2TypeRepr.maskOnlyWriter' depends on axioms: [propext] -/
#guard_msgs in
#print axioms maskOnlyWriter

/-- info: 'C2TypeRepr.maskOnly_stub_fails' depends on axioms: [propext] -/
#guard_msgs in
#print axioms maskOnly_stub_fails

/-- info: 'C2TypeRepr.isnaOnObjectRowsWriter' depends on axioms: [propext] -/
#guard_msgs in
#print axioms isnaOnObjectRowsWriter

/-- info: 'C2TypeRepr.isnaOnObjectRows_stub_fails' depends on axioms: [propext] -/
#guard_msgs in
#print axioms isnaOnObjectRows_stub_fails

/-- info: 'C2TypeRepr.spotB2_npNaN_not_none' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms spotB2_npNaN_not_none

/-- info: 'C2TypeRepr.spotB2_int64NA_float' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms spotB2_int64NA_float

/-- info: 'C2TypeRepr.shippedMeta' depends on axioms: [propext] -/
#guard_msgs in
#print axioms shippedMeta

/-- info: 'C2TypeRepr.shippedWriter_meta' depends on axioms: [propext, Quot.sound] -/
#guard_msgs in
#print axioms shippedWriter_meta

end C2TypeRepr
