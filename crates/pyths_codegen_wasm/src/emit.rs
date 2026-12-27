use std::cell::{Cell, RefCell};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use pyths_hir::{exception_code, GenRaise, WasmAnalysis, WasmFuncInfo};
use pyths_syntax::ast::{ExceptHandler, Expr, ExprKind, FStringPart, Module, Stmt, StmtKind};
use pyths_syntax::operators::{AugAssignOp, BinOp, UnaryOp};
use pyths_syntax::span::Span;
use pyths_syntax::walk;
use pyths_types::types::{resolve_type, ArrayDtype, Type};
use wasm_encoder::{
    CodeSection, ConstExpr, CustomSection, DataCountSection, DataSection, ElementSection, Elements,
    ExportKind, ExportSection, FunctionSection, GlobalSection, GlobalType, ImportSection,
    Instruction, MemArg, MemorySection, MemoryType, Module as WasmModule, RefType, TableSection,
    TableType, TypeSection, ValType,
};

use crate::abi;
use crate::numrepr_table::Sc;
use crate::opcells::{op_cell, OpSite, Opnd};
use crate::types::{to_wasm_type, WasmType};

/// #515 / #445 (PLAN_445 §2.1): THE instruction sink of the emitter, a thin wrapper over
/// `wasm_encoder::Function` that counts the structured labels (`block` / `loop` / `if`) open at
/// the current emission point, BY CONSTRUCTION: every instruction the emitter writes passes
/// through `instruction`, so an expression-internal block (an `if (result i64)` of a bounds
/// check, an `and`/`or` / `x if c else y` value block, a comprehension loop) is counted without
/// any emitter having to remember to `push_label` it. The raise/propagate primitive
/// (`emit_propagate`) resolves its `br` to the active try's dispatch label from this count, so a
/// raise site at ANY expression / statement nesting depth branches to the right label. (B1's
/// `block_depth` label stack stays the authority for `break` / `continue`, which are
/// statement-level only.)
pub(crate) struct Function {
    inner: wasm_encoder::Function,
    depth: u32,
    /// `prod-exec` (spec 29-09-26 G1): structured reachability at the emission point, so
    /// no probe is written into dead code. One entry per open label.
    #[cfg(feature = "prod-exec")]
    labels: Vec<crate::prod_exec::Label>,
    #[cfg(feature = "prod-exec")]
    dead: bool,
}

impl Function {
    pub(crate) fn new<L>(locals: L) -> Self
    where
        L: IntoIterator<Item = (u32, ValType)>,
        L::IntoIter: ExactSizeIterator,
    {
        Function {
            inner: wasm_encoder::Function::new(locals),
            depth: 0,
            #[cfg(feature = "prod-exec")]
            labels: Vec::new(),
            #[cfg(feature = "prod-exec")]
            dead: false,
        }
    }

    /// Append `i`, tracking the open-label count. `#[track_caller]`: under `prod-exec`
    /// the caller's source location keys the zero-width counter probe written right
    /// before `i` (and the arm probes written right after a structured instruction);
    /// see `prod_exec.rs`. In the shipped build the attribute costs nothing.
    #[track_caller]
    pub(crate) fn instruction(&mut self, i: &Instruction) -> &mut Self {
        #[cfg(feature = "prod-exec")]
        let loc = std::panic::Location::caller();
        #[cfg(feature = "prod-exec")]
        self.probe_before(loc);
        match i {
            Instruction::Block(_) | Instruction::Loop(_) | Instruction::If(_) => self.depth += 1,
            // The function body's own final `end` closes no counted label.
            Instruction::End => self.depth = self.depth.saturating_sub(1),
            _ => {}
        }
        self.inner.instruction(i);
        #[cfg(feature = "prod-exec")]
        self.probe_after(loc, i);
        self
    }

    /// `prod-exec`: write the counter bump for probe global `g` (stack-neutral).
    #[cfg(feature = "prod-exec")]
    fn bump(&mut self, g: u32) {
        self.inner.instruction(&Instruction::GlobalGet(g));
        self.inner.instruction(&Instruction::I32Const(1));
        self.inner.instruction(&Instruction::I32Add);
        self.inner.instruction(&Instruction::GlobalSet(g));
    }

    /// `prod-exec`: the SITE probe of the pushing region, unless the position is dead
    /// (an `else` / `end` that closes a dead arm gets its live probe in `probe_after`).
    #[cfg(feature = "prod-exec")]
    fn probe_before(&mut self, loc: &std::panic::Location<'_>) {
        use crate::prod_exec::{probe_index, probe_open, Arm};
        if self.dead {
            return;
        }
        if probe_open() {
            self.bump(probe_index(loc, Arm::Site));
        }
    }

    /// `prod-exec`: maintain reachability across structured instructions and write
    /// the ARM probes (then / else / body / br_if fall-through).
    #[cfg(feature = "prod-exec")]
    fn probe_after(&mut self, loc: &std::panic::Location<'_>, i: &Instruction) {
        use crate::prod_exec::{probe_index, probe_open, Arm, Label, LabelKind};
        let mut arm = None;
        match i {
            Instruction::Block(_) => {
                self.labels.push(Label::new(LabelKind::Block, self.dead));
                arm = Some(Arm::Body);
            }
            Instruction::Loop(_) => {
                self.labels.push(Label::new(LabelKind::Loop, self.dead));
                arm = Some(Arm::Body);
            }
            Instruction::If(_) => {
                self.labels.push(Label::new(LabelKind::If, self.dead));
                arm = Some(Arm::Then);
            }
            Instruction::Else => {
                if let Some(l) = self.labels.last_mut() {
                    l.then_fell_through = !self.dead;
                    // The else-arm is reachable iff the `if` itself was.
                    self.dead = l.dead_at_open;
                } else {
                    self.dead = false;
                }
                arm = Some(Arm::Else);
            }
            Instruction::End => {
                if let Some(l) = self.labels.pop() {
                    let fell_through = !self.dead;
                    let live_after = match l.kind {
                        // `br` to a loop label re-enters the loop; only falling out of the
                        // body reaches the code after `end` (an outer branch is the outer
                        // label's business).
                        LabelKind::Loop => fell_through,
                        LabelKind::Block => fell_through || l.targeted,
                        LabelKind::If => fell_through || l.then_fell_through || l.targeted,
                    };
                    self.dead = l.dead_at_open || !live_after;
                }
                // The function body's own final `end`: nothing follows.
            }
            Instruction::Br(n) | Instruction::BrIf(n) => {
                if let Some(idx) = self.labels.len().checked_sub(1 + *n as usize) {
                    self.labels[idx].targeted = true;
                }
                if matches!(i, Instruction::Br(_)) {
                    self.dead = true;
                } else {
                    arm = Some(Arm::Fallthrough);
                }
            }
            Instruction::BrTable(targets, default) => {
                for n in targets.iter().chain(std::iter::once(default)) {
                    if let Some(idx) = self.labels.len().checked_sub(1 + *n as usize) {
                        self.labels[idx].targeted = true;
                    }
                }
                self.dead = true;
            }
            Instruction::Return | Instruction::Unreachable => self.dead = true,
            _ => {}
        }
        if self.dead {
            return;
        }
        if let Some(arm) = arm {
            if probe_open() {
                self.bump(probe_index(loc, arm));
            }
        }
    }

    /// The number of structured labels open at the current emission point (0 = directly in the
    /// function body).
    pub(crate) fn depth(&self) -> u32 {
        self.depth
    }

    /// The encoded function, for the code section.
    pub(crate) fn encoder(&self) -> &wasm_encoder::Function {
        &self.inner
    }
}

// #493a: A1 (`NumRepr` + `repr_of`) is a CHILD module of the emitter (`#[path]`), so it sees
// its private fields; the files live where the spec names them. #493b Mb1a deleted the A5
// quarantined (frozen) typers: every function, array kernel or not, is typed by A1 and
// lowered by A2/A3; the element (`Np`) cells live in `numrepr_np.rs`.
#[path = "numrepr.rs"]
pub mod numrepr;
// #493a M3 (C.6/C.7): the in-WASM `fmod` + CPython float `//` / `%` internal functions.
#[path = "fdivmod.rs"]
mod fdivmod;
// Spine M3: the engine operation table's admission walk (`engine_ops_check`), and the engine-only calls (`min` /
// `max` / `round`, `math.trunc` / `isfinite` / `isinf` / `copysign` / `fmod`): recognition, typing, lowering.
#[path = "engine_check.rs"]
mod engine_check;
pub(crate) use engine_check::E2RulesLifted;
use numrepr::{
    bind, compute_type, literal_repr, Bind, BindSite, CtxEnv, DivCell, LocalsEnv, NumRepr,
};
// #493a A-M3b (plan 4.1): the emitter side of THE scalar op table (`crate::numrepr_table`): the
// cell dispatch of every scalar entry point and the #534-independent guards (D5p, D5b, C.19).
#[path = "numrepr_cells.rs"]
pub(crate) mod numrepr_cells;
// #493b Mb1a (requirements §2/§3 D6): the NumPy ELEMENT cells (`Np(d)` / `NpAgree(k)` reprs, the
// NEP 50 promotion table, the per-op wrap / f32 rounding / OD5 channel-R guards, the store cells).
#[path = "numrepr_np.rs"]
pub(crate) mod numrepr_np;
// A.4 A4-R (spec 22-10-26-lib-a4-string-subset): the str VIEW lowerings (R.2-R.4, R.7).
#[path = "str_lower.rs"]
pub(crate) mod str_lower;
// A.4 A4-O: the structural string operations, the binder's lowering, in-kernel lists (plan A4-O).
#[path = "str_ops.rs"]
pub(crate) mod str_ops;
// A.4 A4-F: the formatting lowerings (F.2: str() / repr() / f-strings / format() / str.format) over the codec.
#[path = "str_format.rs"]
pub(crate) mod str_format;

/// THE namespace of compiler temporaries (A.4 A4-R codex r1 B1). Every local the emitter allocates
/// for its own use (scratch pools, hoisted literals, loop state, builtin accumulators) is keyed in
/// `FuncContext::locals` by `tmp_name(family, suffix)` = `$` + family + suffix. `$` is not an
/// identifier character in Python or in PythScribe (PEP 3131 `XID_Start XID_Continue*`, the lexer's
/// identifier regex), so NO parameter or user local can ever spell a temporary's key: a user binding
/// never rebinds to a scratch slot, and a temporary never shares a user binding's slot. Before this
/// authority the families below were spelled `__<family><suffix>`, so `def f(__lit0: str)` read the
/// hoisted literal and `def g(__subl0: int)` read a zero-initialised scratch slot (silent wrong
/// values). Names never reach the binary (no `name` section): only the local INDEX order does, and
/// that is unchanged for every NON-colliding program, so numeric emission is byte-identical there
/// (V-A4-15). A program whose parameter or local spelled an old `__<family>` name now emits
/// different bytes (it reads its own slot instead of the scratch slot), which is the intended
/// correction (codex r2).
///
/// Every family, in allocation order (the controls in `str_view_controls.rs` iterate this list):
pub(crate) const TEMP_FAMILIES: &[&str] = &[
    // A.4 A4-R: the hoisted literal views, the view lowerings' per-depth scratch (i32 / i64)
    "lit",
    "st",
    "sl",
    // the list-subscript scratch pairs + their i64 bounds-check pairs (per depth)
    "subl",
    "subi",
    "subn",
    "subL",
    // M2b: the 2-D array element-access scratch (per depth; 2-D array kernels only)
    "a2arr",
    "a2i",
    "a2j",
    "a2oob",
    "a2n0",
    "a2l0",
    "a2n1",
    "a2l1",
    // #358: the overflow-check scratch (i64 / int-pow / f64)
    "ck",
    "pw",
    "ckf",
    // the string temps and the per-depth save slots (modules with strings)
    "t",
    "sv",
    // Cluster-A value-semantics pools, the chain capture slots, #515 store pool
    "lg_",
    "chl_",
    "chr_",
    "lca_",
    "lcb_",
    "lc_",
    "asv_",
    "augc_",
    "augi_",
    "augj_",
    // Tier 6 HoF scratch (sorted / reduce)
    "sort_key",
    "sort_key_f64",
    "sort_key_i32",
    "reduce_i64",
    "reduce_f64",
    // the per-loop hidden iteration state, keyed by the loop target's name
    "stop_",
    "step_",
    "for_i_",
    "for_n_",
    "for_p_",
    "for_c_",
    "for_tc_",
];

/// The key of a compiler temporary in `FuncContext::locals` (see `TEMP_FAMILIES`): the ONE
/// constructor; nothing else spells a temporary's name.
/// nanprop (owner Q-nanprop-1 = B, 2026-11-06; spine I-13 / IC-5 as amended): THE lowering of the two Python
/// float sign-bit operations whose result a user sees: negation (`-x`) and `abs(x)` / `math.fabs(x)` (the scalar
/// operator and builtin, the #493a numrepr cells, the #493b NumPy-element lanes and the math-call authority all
/// route here). Each is an INTEGER op on the bits -- negation `i64.xor` 1 << 63, abs `i64.and` !(1 << 63) --
/// never `f64.neg` / `f64.abs`: the WASM spec leaves an arithmetic NaN's sign nondeterministic, so both optimizers
/// in the shipped path legally rewrite around those opcodes (binaryen `-Os`: `(-a) + b` -> `b - a`, `a - (-b)` ->
/// `a + b`, `abs(x / y)` -> `abs(x) / abs(y)`; Cranelift's egraph: `(-a) * (-b)` -> `a * b`), and a NaN then
/// comes out with the WRONG sign (CPython `-nan + 1.5` is `-nan`, `abs(inf / inf)` is `+nan`). Neither optimizer
/// pattern-matches the integer forms back (binaryen 123, wasmtime-py 50; pinned by the composite and fold rows of
/// `tests/pythscribe/data_engine/test_nanprop_sweep.py`), and the values are bit-identical to the IEEE `neg` /
/// `abs` (both ARE sign-bit operations, NaN included). The `f64_sign_opcodes` test fault restores the bare opcodes
/// (the paired control: the composite PROPAGATION rows go RED).
pub(crate) fn emit_f64_neg(func: &mut Function) {
    if f64_sign_opcodes_fault() {
        func.instruction(&Instruction::F64Neg);
        return;
    }
    func.instruction(&Instruction::I64ReinterpretF64);
    func.instruction(&Instruction::I64Const(i64::MIN));
    func.instruction(&Instruction::I64Xor);
    func.instruction(&Instruction::F64ReinterpretI64);
}
/// The `abs` half of `emit_f64_neg`'s authority (see there): the sign bit cleared as an integer op.
pub(crate) fn emit_f64_abs(func: &mut Function) {
    if f64_sign_opcodes_fault() {
        func.instruction(&Instruction::F64Abs);
        return;
    }
    func.instruction(&Instruction::I64ReinterpretF64);
    func.instruction(&Instruction::I64Const(i64::MAX));
    func.instruction(&Instruction::I64And);
    func.instruction(&Instruction::F64ReinterpretI64);
}
/// The math-call authority's emission point: a native `f64.abs` (`math.fabs`) goes through `emit_f64_abs`.
pub(crate) fn emit_math_value_instruction(func: &mut Function, ins: &Instruction<'static>) {
    if matches!(ins, Instruction::F64Abs) {
        emit_f64_abs(func);
    } else {
        func.instruction(ins);
    }
}
#[cfg(feature = "test-faults")]
fn f64_sign_opcodes_fault() -> bool {
    crate::test_faults::active().as_deref() == Some("f64_sign_opcodes")
}
#[cfg(not(feature = "test-faults"))]
#[inline]
fn f64_sign_opcodes_fault() -> bool {
    false
}

/// The family is checked against `TEMP_FAMILIES` here, in release builds too (an internal compiler
/// error naming it): the binary users run never allocates an unregistered family.
fn tmp_name(family: &'static str, suffix: impl std::fmt::Display) -> String {
    assert!(
        TEMP_FAMILIES.contains(&family),
        "internal compiler error: unregistered WASM temporary family `{family}` (add it to emit::TEMP_FAMILIES)"
    );
    #[cfg(test)]
    if TEMP_IN_USER_NS.with(|c| c.get()) == Some(family) {
        return format!("__{family}{suffix}");
    }
    format!("${family}{suffix}")
}

// B1 paired control: the `cfg(test)` mutant that spells ONE temporary family back in the user
// namespace (`__<family><suffix>`, the pre-fix spelling), flipped only in `str_view_controls`.
#[cfg(test)]
thread_local! {
    pub(crate) static TEMP_IN_USER_NS: Cell<Option<&'static str>> = const { Cell::new(None) };
}

// #668 paired controls of `tmp_name`'s own check (plain `assert!`: `cargo test --release` runs the
// check the shipped binary runs): an off-list family is refused, naming it; every family is accepted.
#[cfg(test)]
mod tmp_name_family_tests {
    #[test]
    #[should_panic(expected = "unregistered WASM temporary family `offlist_`")]
    fn tmp_name_refuses_an_off_list_family() {
        super::tmp_name(["lit", "offlist_"][1], 0);
    }

    #[test]
    fn tmp_name_accepts_every_registered_family() {
        for f in super::TEMP_FAMILIES {
            assert!(super::tmp_name(f, 0).starts_with('$'));
        }
    }
}

// NC24 (validation; M3): the `cfg(test)` mutant that switches the D5c(iii) propagation gate
// OFF (`d5c_propagation_check` refuses nothing), and NC-C5, the mutant that drops the
// division-family cells' zero-divisor raise; both flipped only in `numrepr_controls`.
#[cfg(test)]
thread_local! {
    pub(crate) static D5C_GATE_OFF: Cell<bool> = const { Cell::new(false) };
    pub(crate) static DIV_ZERO_RAISE_OFF: Cell<bool> = const { Cell::new(false) };
    // NC6: float `//` lowered as `f64.floor(a / b)` (the v0.2.9 algorithm) instead of CPython's.
    pub(crate) static FLOORDIV_NAIVE: Cell<bool> = const { Cell::new(false) };
    // NC5: the mixed Int/Float compare lowered as `f64.convert_i64_s` + the f64 compare (v0.2.9).
    pub(crate) static MIXED_CMP_NAIVE: Cell<bool> = const { Cell::new(false) };
}
// #493a M3 review mutants (validation d′; flipped only in `numrepr_controls_m3`):
//  - `CALL_BACKSTOP_OFF` (B1): `emit_call` of an unresolved user name emits nothing again.
//  - `FLOOR_CEIL_F64_ROUTE` (B2): `math.floor/ceil` of an Int/Bool keeps the f64 route.
//  - `NEEDS_ERRORS_SCAN_DRIFT` (S1): the `needs_errors` scan misses the C.8/C.9 cells.
//  - `FLOAT_TO_INT_TRUNC_SAT` (S2): `int(float)` as a bare `i64.trunc_sat_f64_s`.
//  - `NEG_SHIFT_OVF` (S2): a negative shift sets `__ovf` instead of raising ValueError.
//  - `IDIV_EXACT_WEAK` (S3): the Int/Int `/` exactness test drops the round-trip.
macro_rules! review_mutant {
    ($($cell:ident => $fname:ident),* $(,)?) => {
        #[cfg(test)]
        thread_local! {
            $(pub(crate) static $cell: Cell<bool> = const { Cell::new(false) };)*
        }
        $(
            #[cfg(test)]
            fn $fname() -> bool {
                $cell.with(|c| c.get())
            }
            // spine M3: the same mutant on the SHIPPED path of a `test-faults` build (the V-A3-7 engine grid's
            // guard-removed controls), under the mutant's own name; never compiled into a release `pyths`
            #[cfg(all(not(test), feature = "test-faults"))]
            fn $fname() -> bool {
                crate::test_faults::active().as_deref() == Some(stringify!($fname))
            }
            #[cfg(all(not(test), not(feature = "test-faults")))]
            #[inline]
            fn $fname() -> bool {
                false
            }
        )*
    };
}
review_mutant!(
    CALL_BACKSTOP_OFF => call_backstop_off,
    FLOOR_CEIL_F64_ROUTE => floor_ceil_f64_route,
    NEEDS_ERRORS_SCAN_DRIFT => needs_errors_scan_drift,
    FLOAT_TO_INT_TRUNC_SAT => float_to_int_trunc_sat,
    NEG_SHIFT_OVF => neg_shift_ovf,
    IDIV_EXACT_WEAK => idiv_exact_weak,
);

// #515 / #445 (PLAN_445 §4) paired negative controls, flipped only in `err_propagation_controls`:
//  - `POST_CALL_CHECK_OFF`: no pending-error check after a user call (the v0.2.9 #515 world);
//    also reachable on the SHIPPED path as the `test-faults` codegen fault `no_post_call_check`.
//  - `RAISE_FALLTHROUGH_IN_TRY`: a raise site inside a try only sets the code (v0.2.9).
//  - `NESTED_TRY_RETURN`: an unmatched error in a nested try `return`s past the outer handler.
//  - `ERR_PROPAGATION_OFF`: every function takes the BASE err lowering (`err_propagates` false),
//    so the D5c(iii) gate re-engages as the fallback.
// #515 r3: the typed stand-in check (`len` of a non-container, a `for` over a non-iterable, a
// subscript of a non-container) switched off, so the layer-2 control can prove the EMITTER
// refuses each stand-in on its own (flipped only in `err_propagation_controls`).
// #515 r4: EVERY emit-time refusal of the current thread, in order (`typed_rejections` keeps one
// reason per function, so an earlier, orthogonal refusal would mask an operator arm's): the
// op-table agreement control reads the arm that fired.
#[cfg(test)]
thread_local! {
    pub(crate) static EMIT_REFUSAL_LOG: RefCell<Vec<(String, String)>> = const { RefCell::new(Vec::new()) };
}
review_mutant!(
    STANDIN_TYPED_CHECK_OFF => standin_typed_check_off,
    // #515 r4: a refusal recorded against `cur_func` (the pre-r3 owner: `<lambda N>` inside a
    // lambda body), so the drain's fail-closed invariant can be shown to hold.
    REFUSAL_OWNER_CUR_FUNC => refusal_owner_cur_func,
);
// G3 M1 paired negative controls (PLAN_wasm_gate_g3 §2 C7/C8; flipped only in `g3_m1_controls`):
//  - `RANGE_TRIPCOUNT_OFF` (C7): a non-`±1` step keeps the v0.2.9 bound-test loop (`i += step`
//    then `i < stop`), which wraps past `i64::MAX` and hangs on step 0.
//  - `RANGE_ZERO_CHECK_OFF` (C7): the trip-count form without the step-0 ValueError.
//  - `LIST_REPEAT_WRAP` (C8): the repeat count narrowed with `i32.wrap_i64` (v0.2.9).
//  - `LIST_REPEAT_MUL_BOUND` (C8): the size bound tested on a WRAPPING `len * n` product.
// W1 (#509/#504, plans/PLAN_W1.md C-A1): the heap base emitted 4 bytes past its 8-aligned value (the
// v0.2.9 scalar-arm start after a 4-byte sentinel + an odd-length pool), so the boundary test's
// alignment assertion goes RED.
review_mutant!(
    HEAP_BASE_UNALIGNED => heap_base_unaligned,
);
// #625 paired negative controls (plans/RCA_625.md; the shipped-path sweep
// tests/differential/heap_exhaustion/ and the in-crate `heap_alloc_controls`):
//  - `ALLOC_WRAP`: the pre-#625 `__alloc` (i32 sum that wraps, `memory.grow` result dropped).
//  - `ALLOC_GROW_IGNORED`: the checked sum kept, a refused `memory.grow` trusted again.
//  - `ALLOC_NO_LIMIT`: the grow honoured, the `HEAP_LIMIT` test on the i64 end dropped.
//  - `ALLOC_SIZE_UNGUARDED`: the call sites' `count * elem + extra` size products unguarded (i32 wrap).
review_mutant!(
    ALLOC_WRAP => alloc_wrap,
    ALLOC_GROW_IGNORED => alloc_grow_ignored,
    ALLOC_NO_LIMIT => alloc_no_limit,
    ALLOC_SIZE_UNGUARDED => alloc_size_unguarded,
);
review_mutant!(
    RANGE_TRIPCOUNT_OFF => range_tripcount_off,
    RANGE_ZERO_CHECK_OFF => range_zero_check_off,
    LIST_REPEAT_WRAP => list_repeat_wrap,
    LIST_REPEAT_MUL_BOUND => list_repeat_mul_bound,
);
// The emitted-module pending check's paired controls (`pending_check_controls`): a direct `call` /
// a `call_indirect` of a user function emitted without the check, while the sink check stays ON.
review_mutant!(
    UNCHECKED_DIRECT_CALL => unchecked_direct_call,
    UNCHECKED_INDIRECT_CALL => unchecked_indirect_call,
);
// The emitted-module check's list control: the committed exemption list replaced for one emission.
#[cfg(test)]
thread_local! {
    pub(crate) static PENDING_ALLOWED_OVERRIDE: RefCell<Option<Vec<(&'static str, &'static str)>>> =
        const { RefCell::new(None) };
}
review_mutant!(
    RAISE_FALLTHROUGH_IN_TRY => raise_fallthrough_in_try,
    NESTED_TRY_RETURN => nested_try_return,
);
// #493a A-M3b (TO-A4 / NC50): the typed-phase authority of a raise site's continuation is the
// PLAN_445 propagation (`err_propagates`) with the D5c(iii) gate as its fallback. On the SHIPPED
// path (`test-faults` build) `err_propagation_off` turns the fallback on (still CPython-exact: the
// gate refuses), and `nc50_backstop_off` disables BOTH (a raise site's continuation is emitted).
#[cfg(test)]
thread_local! {
    pub(crate) static ERR_PROPAGATION_OFF: Cell<bool> = const { Cell::new(false) };
}
#[cfg(test)]
fn err_propagation_off() -> bool {
    ERR_PROPAGATION_OFF.with(|c| c.get())
}
#[cfg(all(not(test), feature = "test-faults"))]
fn err_propagation_off() -> bool {
    matches!(
        crate::test_faults::active().as_deref(),
        Some("err_propagation_off" | "nc50_backstop_off")
    )
}
#[cfg(all(not(test), not(feature = "test-faults")))]
#[inline]
fn err_propagation_off() -> bool {
    false
}
/// #717's paired control (`test-faults` builds only): the handler entry leaves the caught raise's message pending.
#[cfg(feature = "test-faults")]
fn handler_keeps_msg() -> bool {
    crate::test_faults::active().as_deref() == Some("handler_keeps_msg")
}
#[cfg(not(feature = "test-faults"))]
#[inline]
fn handler_keeps_msg() -> bool {
    false
}
#[cfg(test)]
thread_local! {
    pub(crate) static POST_CALL_CHECK_OFF: Cell<bool> = const { Cell::new(false) };
}
#[cfg(test)]
fn post_call_check_off() -> bool {
    POST_CALL_CHECK_OFF.with(|c| c.get())
}
#[cfg(all(not(test), feature = "test-faults"))]
fn post_call_check_off() -> bool {
    crate::test_faults::active().as_deref() == Some("no_post_call_check")
}
#[cfg(all(not(test), not(feature = "test-faults")))]
#[inline]
fn post_call_check_off() -> bool {
    false
}

// #515 r1 (B1/B2) paired negative controls of the ordered assignment lowering (`emit_assign`,
// `emit_aug_subscript`), each restoring ONE pre-fix defect; flipped in `err_propagation_controls`
// and reachable on the SHIPPED path as the same-named `test-faults` codegen faults:
//  - `ASSIGN_TARGET_BEFORE_RHS` (`assign_target_before_rhs`): the target's container / index are
//    evaluated and bounds-checked BEFORE the RHS, and the RHS is re-evaluated per target;
//  - `AUG_DOUBLE_EVAL` (`aug_double_eval`): `t[i] op= v` desugars to `t[i] = t[i] op v`, so the
//    container and index are evaluated TWICE;
//  - `ANN_SUBSCRIPT_DROP` (`ann_subscript_drop`): `t[i]: T = v` is silently dropped.
macro_rules! assign_order_mutant {
    ($($flag:ident => $fn:ident, $fault:literal;)*) => {
        #[cfg(test)]
        thread_local! {
            $(pub(crate) static $flag: Cell<bool> = const { Cell::new(false) };)*
        }
        $(
            #[cfg(test)]
            fn $fn() -> bool {
                $flag.with(|c| c.get())
            }
            #[cfg(all(not(test), feature = "test-faults"))]
            fn $fn() -> bool {
                crate::test_faults::active().as_deref() == Some($fault)
            }
            #[cfg(all(not(test), not(feature = "test-faults")))]
            #[inline]
            fn $fn() -> bool {
                false
            }
        )*
    };
}
assign_order_mutant!(
    ASSIGN_TARGET_BEFORE_RHS => assign_target_before_rhs, "assign_target_before_rhs";
    AUG_DOUBLE_EVAL => aug_double_eval, "aug_double_eval";
    ANN_SUBSCRIPT_DROP => ann_subscript_drop, "ann_subscript_drop";
    // #515 r4 paired controls: `OP_TABLE_ADMISSION_OFF` skips the operator table at admission
    // (`op_table_check`), `OP_TABLE_EMIT_OFF` at the emitter's operator entry points (the
    // primitives' own refuse arms then answer), `ABS_TRIPLE_EVAL` restores `abs`'s i32 fallback
    // that evaluated its argument three times.
    OP_TABLE_ADMISSION_OFF => op_table_admission_off, "op_table_admission_off";
    OP_TABLE_EMIT_OFF => op_table_emit_off, "op_table_emit_off";
    ABS_TRIPLE_EVAL => abs_triple_eval, "abs_triple_eval";
    // #611 paired control: the nested 2-D form `a[i][j]` evaluates BOTH axes before the one
    // combined bounds check again (the pre-fix tuple-form order), so `j`'s side effect lands
    // before `a[i]`'s IndexError (`emit_array_2d_check` / `emit_aug_subscript`).
    NESTED_2D_EAGER_AXES => nested_2d_eager_axes, "nested_2d_eager_axes";
);

#[cfg(test)]
fn mixed_cmp_naive() -> bool {
    MIXED_CMP_NAIVE.with(|c| c.get())
}
#[cfg(all(not(test), feature = "test-faults"))]
fn mixed_cmp_naive() -> bool {
    crate::test_faults::active().as_deref() == Some("mixed_cmp_naive")
}
#[cfg(all(not(test), not(feature = "test-faults")))]
#[inline]
fn mixed_cmp_naive() -> bool {
    false
}
#[cfg(test)]
fn floordiv_naive() -> bool {
    FLOORDIV_NAIVE.with(|c| c.get())
}
#[cfg(all(not(test), feature = "test-faults"))]
fn floordiv_naive() -> bool {
    crate::test_faults::active().as_deref() == Some("floordiv_naive")
}
#[cfg(all(not(test), not(feature = "test-faults")))]
#[inline]
fn floordiv_naive() -> bool {
    false
}
#[cfg(test)]
fn d5c_gate_off() -> bool {
    D5C_GATE_OFF.with(|c| c.get())
}
#[cfg(all(not(test), feature = "test-faults"))]
fn d5c_gate_off() -> bool {
    crate::test_faults::active().as_deref() == Some("nc50_backstop_off")
}
#[cfg(all(not(test), not(feature = "test-faults")))]
#[inline]
fn d5c_gate_off() -> bool {
    false
}
#[cfg(test)]
fn div_zero_raise_off() -> bool {
    DIV_ZERO_RAISE_OFF.with(|c| c.get())
}
#[cfg(all(not(test), feature = "test-faults"))]
fn div_zero_raise_off() -> bool {
    crate::test_faults::active().as_deref() == Some("div_zero_raise_off")
}
#[cfg(all(not(test), not(feature = "test-faults")))]
#[inline]
fn div_zero_raise_off() -> bool {
    false
}

/// #493a M3 (C.9; review B2): the `math.floor` / `math.ceil` cell of a non-frozen call.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum FloorCeilCell {
    /// Int argument: `int.__floor__` / `int.__ceil__` is the identity.
    Identity,
    /// Bool argument: its int (`i64.extend_i32_u`).
    BoolExtend,
    /// Float argument: the host floor/ceil, then the `int(float)` cell.
    FloatHost,
    /// Any other argument: no exact lowering (the typed check refuses the function).
    Refuse,
}

/// Math.* functions that map to JS imports.
/// Tuple: (python_name, arity). All take and return f64.
pub const MATH_FUNCTIONS: &[(&str, u32)] = &[
    ("sqrt", 1),
    ("sin", 1),
    ("cos", 1),
    ("tan", 1),
    ("asin", 1),
    ("acos", 1),
    ("atan", 1),
    ("log", 1),
    ("log2", 1),
    ("log10", 1),
    ("exp", 1),
    ("ceil", 1),
    ("floor", 1),
    ("fabs", 1),
    ("atan2", 2),
    ("pow", 2),
];

/// #534 (requirements §4.2): how each `MATH_FUNCTIONS` name is lowered in a NON-frozen function.
/// There is NO import variant: a host arm cannot come back without a code change here. The frozen
/// (#493b array-kernel) arms keep their quarantined `math` host import until #493b exits (#493a A5(h)).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MathLowering {
    /// An exact native WASM instruction (`f64.sqrt`, `f64.abs`, `f64.floor`, `f64.ceil`).
    Native(NativeMath),
    /// The correctly rounded CORE-MATH routine spliced into the module (`crm::finalize`), reached
    /// through the pipeline-internal placeholder import `pythscribe:crm.cr_<f>`.
    Crm,
}

/// The exact native lowerings.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum NativeMath {
    Sqrt,
    Abs,
    Floor,
    Ceil,
}

impl NativeMath {
    pub fn instruction(self) -> Instruction<'static> {
        match self {
            NativeMath::Sqrt => Instruction::F64Sqrt,
            NativeMath::Abs => Instruction::F64Abs,
            NativeMath::Floor => Instruction::F64Floor,
            NativeMath::Ceil => Instruction::F64Ceil,
        }
    }
}

/// The ONE lowering table of `MATH_FUNCTIONS` (crm_test.rs pins that it covers exactly that list).
pub fn math_lowering(name: &str) -> Option<MathLowering> {
    Some(match name {
        "sqrt" => MathLowering::Native(NativeMath::Sqrt),
        "fabs" => MathLowering::Native(NativeMath::Abs),
        "floor" => MathLowering::Native(NativeMath::Floor),
        "ceil" => MathLowering::Native(NativeMath::Ceil),
        "exp" | "log" | "log2" | "log10" | "sin" | "cos" | "tan" | "asin" | "acos" | "atan"
        | "atan2" | "pow" => MathLowering::Crm,
        _ => return None,
    })
}

/// The placeholder-import key of routine `f` in `import_indices`.
fn crm_key(f: &str) -> String {
    format!("crm:{f}")
}

/// NC39 (a) (#534 C4; validation): the test-only codegen fault that lowers every non-frozen CRM call to a
/// `math` HOST import again, so W-C6's empty-import instantiation fails on it on every lane.
#[cfg(feature = "test-faults")]
fn crm_host_import_fault() -> bool {
    matches!(
        crate::test_faults::active().as_deref(),
        // V-A3-1's engine-path import source (and with the import rule's authority off) lowers the same way
        Some("crm_host_import")
            | Some("engine_math_host_import")
            | Some("engine_math_host_import+engine_import_rule_off")
    )
}
#[cfg(not(feature = "test-faults"))]
#[inline]
fn crm_host_import_fault() -> bool {
    false
}

/// Math.* constants that compile to inline f64.const.
pub const MATH_CONSTANTS: &[(&str, f64)] = &[
    ("pi", std::f64::consts::PI),
    ("e", std::f64::consts::E),
    ("tau", std::f64::consts::TAU),
    ("inf", f64::INFINITY),
];

/// Look up arity of a math function. Returns None if not supported.
pub fn math_function_arity(name: &str) -> Option<u32> {
    MATH_FUNCTIONS
        .iter()
        .find(|(n, _)| *n == name)
        .map(|(_, a)| *a)
}

/// Look up value of a math constant. Returns None if not supported.
pub fn math_constant_value(name: &str) -> Option<f64> {
    MATH_CONSTANTS
        .iter()
        .find(|(n, _)| *n == name)
        .map(|(_, v)| *v)
}

/// Emits WASM binary from PythScribe AST.
pub struct WasmEmitter {
    /// Map function name â†’ WASM function index (accounting for imports)
    func_indices: HashMap<String, u32>,
    /// Info about each eligible function. #474: a `BTreeMap` mirroring
    /// `WasmAnalysis.eligible` (set from `analysis.eligible.clone()`), so any
    /// iteration of it is name-ordered and deterministic.
    func_info: BTreeMap<String, WasmFuncInfo>,
    /// #491 name-binding soundness — the ONE authority (mirrors the same-named set
    /// in `wasm_analysis`). ALL user `def` names in the module, REGARDLESS of
    /// WASM-eligibility. A name here is a user binding that SHADOWS any builtin /
    /// math-import of the same name, so it must never be lowered as the builtin in
    /// ANY call-classification path (`emit_call`, the math-alias lookup, the for-loop
    /// range dispatch, and both return-type inference paths). Admission guarantees an
    /// EMITTED call to such a name resolves to an eligible user function; using the
    /// full set (not just `func_indices`) keeps emit sound even if that ever slips
    /// (a missing index emits no builtin — an invalid module caught at build, never a
    /// silent wrong value). Populated in `emit_module`.
    user_def_names: HashSet<String>,
    /// Sorted set of math.* functions to import (e.g. "pow", "sqrt", "atan2").
    /// Replaces the old needs_pow boolean â€” pow is just one entry here.
    math_imports: BTreeSet<String>,
    /// #534: the CORE-MATH routines the NON-frozen bodies call (each a `pythscribe:crm.cr_<f>`
    /// placeholder import, removed by `crm::finalize`, which splices the routine in its place).
    crm_imports: BTreeSet<String>,
    /// A.4 A4-F: the codec entries the str kernels call (each a `pythscribe:crm.num_<entry>` placeholder import,
    /// spliced by `crm::finalize` from the NUM unit); empty for every module that formats nothing.
    num_imports: BTreeSet<String>,
    /// MU3: the `ucd_<entry>` placeholders of the module: the entries the admission recorded for its str kernels
    /// (`FunctionInfo::str_ucd`); empty for every module that reads no UCD, so its emission is unchanged.
    ucd_imports: BTreeSet<String>,
    /// #534 (requirements §2 XS-3 (c)): the string pool's base address -- `SPLICE_END` of the ONE layout
    /// map when any placeholder is emitted (the region `[0, SPLICE_END)` is the spliced stack and data),
    /// else 0 (a module that splices nothing keeps today's layout: the +0 contract).
    pool_base: u32,
    /// Names bound by `from math import X [as Y]` → canonical math function
    /// name (only entries for which `math_function_arity` is Some). Lets a bare
    /// `sqrt(x)` call dispatch to the `math.sqrt` import the same way the
    /// `math.sqrt(x)` attribute form does. Populated during emit_module.
    math_aliases: HashMap<String, String>,
    /// Map import name â†’ WASM function index. Populated during emit_module.
    import_indices: HashMap<String, u32>,
    // === String support ===
    /// Pooled string literals: (value, offset_in_data_section)
    string_pool: Vec<(String, u32)>,
    /// Deduplication map: string value â†’ data section offset
    string_dedup: HashMap<String, u32>,
    /// Total size of the data section (bytes)
    data_section_size: u32,
    /// Whether any eligible function uses string types
    needs_strings: bool,
    /// Function index of the internal __alloc function
    alloc_func_idx: u32,
    /// Whether any eligible function uses raise/assert/try (Tier 7).
    /// When true, emit `__err_code: i32` global and check it in the bridge.
    needs_errors: bool,
    /// Index of the `__err_code` global. Only meaningful when needs_errors=true.
    /// Globals are: 0 = __heap_ptr (if needs_strings), then __err_code (if needs_errors).
    err_code_global_idx: u32,
    /// Index of the `__err_msg` global — i32 pointer to a string in linear
    /// memory holding the exception message. 0 = no message. Only emitted
    /// when both needs_errors and needs_strings are true (messages need the
    /// string allocator).
    err_msg_global_idx: u32,
    /// #358: index of the `__ovf` global — i32 exactness flag, set to 1 by
    /// any checked integer operation whose exact result cannot be
    /// represented in i64 (or whose WASM lowering would be inexact, e.g. a
    /// negative shift count). Always emitted and exported; the JS glue
    /// checks it after every call and transparently re-runs the call on the
    /// exact JS (BigInt) twin — or throws where no twin is available.
    ovf_global_idx: u32,
    /// M2a-3: when >0, `emit_set_ovf` is a no-op — i64 arithmetic still leaves
    /// its WRAPPING result but does NOT flag `__ovf`. Set while emitting the
    /// value expression stored into a NumPy-dtyped **array element slot**, whose
    /// dtype dictates fixed-width WRAP semantics (int64 wraps mod-2⁶⁴ at ±2⁶³,
    /// not refuse — the settled array-wrap decision). Python `int` slots keep
    /// the refuse-on-overflow guard (this counter stays 0 there). A counter (not
    /// a bool) so nested array stores restore correctly.
    /// #493b Mb1a (OD5(a)): while non-zero, every `__ovf` a checked i64 primitive would set is
    /// emitted as a channel-R refusal with this reason id instead (`np64Wrap`, `np64PowOverflow`,
    /// `agreeRefuse`): an int64 ELEMENT cell never takes channel O (the glue would reroute to a
    /// non-NumPy twin). Set only around an element cell's primitive (`with_ovf_as_refuse`).
    ovf_as_refuse: Cell<i32>,
    /// #493b (fable r4 B2): the BODY return repr of every admitted ARRAY KERNEL (the module
    /// fixpoint `compute_np_body_reprs`), read by `repr_of` at an internal call (`g(a) + 250` on
    /// uint8 is `Np(uint8) + Int`, never the annotation's `Int`).
    np_body_reprs: RefCell<HashMap<String, NumRepr>>,
    /// #493b r2 (codex B3): the array kernels whose body return repr the worklist has NOT decided yet
    /// (the analysis's ⊥). A `return K(...)` of a pending `K` contributes nothing to a join; a pending
    /// `K` read anywhere else (`call_repr`) sets `np_saw_pending`, so the reading function's own
    /// answer is not final and it stays pending until `K` resolves. Empty once the analysis is done,
    /// except for the kernels it could not resolve (`np_body_unresolved`).
    np_body_pending: RefCell<HashSet<String>>,
    np_saw_pending: Cell<bool>,
    /// #493b r2 (codex B3): the kernels whose return repr the worklist could not decide (a recursive
    /// or mutually recursive call used INSIDE a return expression: `return f(a, n - 1) + 1`), each
    /// with its refusal reason; `cluster_a_typed_check` refuses them (loud, never the annotation).
    np_body_unresolved: RefCell<BTreeMap<String, String>>,
    /// #493b r2 (codex B3): the worklist ran past its lattice bound (never expected): EVERY array
    /// kernel of the module is refused, naming the analysis.
    np_body_diverged: Cell<bool>,
    /// User-defined exception classes → assigned error codes (Step 5: custom
    /// exceptions). Codes start at 100; built-ins occupy 1-9 (`exception_code`, injective since F-EXC-2). The bridge
    /// surfaces these as `Error.name` exactly matching the class name.
    custom_exceptions: BTreeMap<String, i32>,
    /// User exception class -> its immediate base (from `class_registry`), so a
    /// handler for a base catches every registered subclass (the dispatch arm
    /// of F-EXC-2: `except ValueError` must catch `class E(ValueError)`).
    custom_exception_bases: BTreeMap<String, String>,
    /// #585 round 2: the registered classes whose base is an EARLIER USER class (`ExceptionClass::base_is_user`);
    /// every other base is the builtin of that name. Identity, never a name lookup: `class Exception(Exception)`.
    custom_exception_user_based: std::collections::BTreeSet<String>,
    /// #585 round 5: the registered classes whose row is `live` (`pyths_hir::exc_closed_rows`: the module text does
    /// not fix the class at a raise; a host without the module's namespace refuses an escaping raise of it)
    custom_exception_live: std::collections::BTreeSet<String>,
    /// #585 round 7 (R7-1): per export, the user exception codes its code (and its callees') names in a raise or a
    /// handler: the exports whose run can note a class read (`emit_exc_note`). The section's `exception_uses` field;
    /// the bound pip host reads the note log after a call of exactly these exports.
    exception_uses: BTreeMap<String, Vec<i32>>,
    /// #585 round 7 (R7-1): the exported immutable `__exc_notes` global (the note region's address), in a module with
    /// `exception_uses` (None: no such module; every other module's bytes are unchanged).
    exc_notes_global_idx: Option<u32>,
    /// Whether any compiled function uses dict operations. When true, the
    /// bridge generates a `__dict` import namespace with `new`, `get_*`,
    /// `set_*`, `has_*`, `del_*`, `len`, etc.
    needs_dicts: bool,
    /// Lambdas synthesized during emit_module. Each lambda becomes a
    /// top-level WASM function added to a `funcref` table for `call_indirect`.
    lambdas: Vec<LambdaInfo>,
    /// Map from closure signature to its type-section index. Used by
    /// `call_indirect` to declare the expected signature.
    closure_type_indices: HashMap<ClosureSig, u32>,
    /// Counter incremented each time we emit a `Lambda` expression. Walks
    /// the AST in the same order as the lambda-collection pass, so the
    /// counter values match `self.lambdas` indices.
    next_lambda_emit_idx: Cell<u32>,
    /// v0.2.5 Cluster A (opus r2/NEW-1, NEW-2, NEW-7): functions the TYPED
    /// pre-check (`cluster_a_typed_check`, run at the top of `emit_function`
    /// with every local's type known) refuses, with the reason. `codegen_wasm`
    /// moves them from `eligible` to `rejected` (they stay on the correct JS
    /// path) BEFORE the validity pass — the same #364 compile-time-fallback
    /// channel, but with a reason instead of an invalid module. Decided at the
    /// type layer (`logic_join` / `expr_type`), never by syntax.
    typed_rejections: RefCell<Vec<(String, String)>>,
    /// #493a A3 (M3, C.4–C.7): every division-family cell site emitted, as (function, whether
    /// the site is inside a `try` body). The D5c(iii) propagation gate
    /// (`d5c_propagation_check`) reads it after the code section.
    raise_cell_sites: RefCell<Vec<(String, bool)>>,
    /// #493a A3 (A-M3b, plan 4.1b): the `--emit-numrepr-trace` record of the LAST emit — one
    /// `(top-level function, span start, span end, cell id)` row per scalar cell dispatched
    /// through `crate::numrepr_table` (the harness keys every loud licence on it, V2.4).
    numrepr_trace: RefCell<Vec<(String, usize, usize, String)>>,
    /// #493a A3 (A-M3b, C.19): the module has a channel-R site (a float `**` / builtin `pow` of a
    /// non-frozen function may refuse `complex-result`), so it carries the exported `__refuse`
    /// i32 global (`refuse_global_idx`).
    needs_refuse: bool,
    /// The exported channel-R `__refuse` i32 global: present when `needs_refuse` (A-M3b) or in an
    /// engine module (spine M3), ONE global for both.
    refuse_global_idx: u32,
    /// #493a A3 (M3, C.6/C.7): the internal functions (`fmod`, CPython `float_floor_div`,
    /// CPython `float_rem`) by index, present when a non-frozen function has a `//` / `%` site
    /// (in-WASM `fmod`: no host import, the §5.1 host-neutral ABI).
    fdivmod_funcs: Option<(u32, u32, u32)>,
    /// G3 C8: the index RESERVED for the one out-of-line list-repeat bound helper
    /// (`rep_bound_function`), after every other function, so no existing index moves.
    rep_bound_func: u32,
    /// G3 C8: set when a non-frozen list-repeat site called the helper; only then are its
    /// type and body materialized (a module without such a site is byte-unchanged).
    rep_bound_used: Cell<bool>,
    /// #493b Mb1a: the ARRAY KERNELS (`WasmAnalysis.array_kernels`, the ONE signature authority
    /// `is_array_kernel`). An array kernel is typed and lowered exactly like every other function
    /// (A1–A4); the set only decides the element-cell module scans (`needs_refuse`: an `Np` cell
    /// may refuse through channel R) and the glue's no-reroute flag (requirements §2 "Channel O
    /// and array kernels").
    array_kernels: HashSet<String>,
    /// #493a A1: the function being emitted (the census / agreement records name it).
    cur_func: RefCell<String>,
    /// #585 round 11: the raises (by address) of the function being checked whose exception provably stays in it
    /// with its payload unread ([`WasmEmitter::payload_unread_raises`]); `[raise-args]` takes main's path for them.
    raise_payload_unread: RefCell<HashSet<usize>>,
    /// #565 round 2 (sweep5b B1): the module's error-channel ledger -- one `(code, provenance)` per write the raise
    /// primitive emits, in emission (= code) order; `err_ledger::check` judges the emitted bytes against it.
    err_ledger: RefCell<Vec<crate::err_ledger::Entry>>,
    /// #515 r3: the top-level function whose code is being emitted (`cur_func` inside a
    /// top-level body, the enclosing function inside a lambda body): every emit-time refusal is
    /// recorded against it, since only a top-level function is in `eligible` for `demote`.
    cur_owner: RefCell<String>,
    /// #493a A1 (M0): the `Mixed` census — every site where two distinct reprs meet and
    /// the BASE compute type is kept (the M1 refusal list); sorted, deduplicated.
    numrepr_census: RefCell<BTreeSet<String>>,
    /// #493a A1 (M0 exit): when on, every `expr_type` also runs the BASE typer and
    /// records a disagreement (`numrepr_agreement` test: must stay empty).
    numrepr_check: Cell<bool>,
    /// #493a M0 (review B1): pre-scan sites where the A1 answer differs from the live BASE
    /// answer — the M1 pre-scan census (recorded, never live at M0).
    numrepr_prescan_census: RefCell<BTreeSet<String>>,
    numrepr_disagreements: RefCell<Vec<String>>,
    /// Spine M3: the ENGINE plan (`engine.rs`) when this emitter lowers an engine module, else None (every
    /// engine arm below is keyed on it, so a scalar module is emitted byte-identically).
    pub(crate) engine: Option<crate::engine::EnginePlan>,
    /// Engine modules only: this emitter is the PROBE pass of [`WasmEmitter::engine_needs_pow`]. A float `**` /
    /// `math.pow` site records itself in `engine_pow_seen` (its bytes are discarded) instead of calling `pow`.
    engine_pow_probe: bool,
    /// e2build4 M-M: a row (K2) engine module's scalar-class provenance (`engine_check::RowProvenance`), computed
    /// once per module in `emit_module` before any function is checked; None for every other module.
    engine_prov: Option<engine_check::RowProvenance>,
    /// Engine modules only: a float `**` or `math.pow` is lowered somewhere in the module, so the module keeps
    /// the correctly rounded `pow` placeholder (decided by the probe pass, from the lowering's own operand types).
    engine_pow: bool,
    engine_pow_seen: std::cell::Cell<bool>,
    /// Spine M3 (engine modules only): the Optional-return `None` mark (`refuse_global_idx`, above, is
    /// shared: present in an engine module or a module with an A-M3b channel-R site).
    none_global_idx: u32,
    /// A.4 A4-R: the module has a str kernel (`WasmFuncInfo::str_kernel`), so it carries
    /// `__strFinish`, the error channel, the str messages, and an export wrapper per str signature.
    /// False for every other module, which is emitted byte-identically (R-A4-55).
    has_str: bool,
    /// A.4 A4-R: the function index of `__strFinish` (right after `__alloc`, string modules only).
    str_finish_idx: u32,
    /// A.4 A4-R: function name -> the index of its EXPORTED wrapper (requirements §4.2).
    str_wrappers: HashMap<String, u32>,
    /// A.4 A4-R reachability rule (validation preamble): the `__a4_arm_ascii` / `__a4_arm_walk`
    /// counter globals, present only under the test-only `a4_arm_counters` fault.
    str_arm_globals: Option<(u32, u32)>,
    /// A.4 V-A4-3's `str_literal_in_global` mutant: pool offset -> the global caching its view.
    str_literal_globals: HashMap<u32, u32>,
    /// A.4 A4-O (R-A4-57): the string helpers used by this module, in first-use order; helper `k` has the
    /// function index `str_helper_base + k` (after the reserved `rep_bound` slot, which a module using a
    /// helper always materialises, so no other index moves).
    str_helpers: RefCell<Vec<str_ops::H>>,
    str_helper_base: Cell<u32>,
    /// A.4 A4-O reachability rule: lowering -> its (ascii, walk) counter globals (test-faults only).
    str_arm_map: RefCell<HashMap<&'static str, (u32, u32)>>,
}

/// Compile-time info about a synthesized lambda function.
#[derive(Debug, Clone)]
struct LambdaInfo {
    /// Parameter (name, type) pairs (user-visible — env_ptr is implicit).
    params: Vec<(String, WasmType)>,
    /// Return type. None = void.
    return_type: Option<WasmType>,
    /// Body — a single expression.
    body: Expr,
    /// WASM function index assigned to this lambda (set during emit_module).
    func_idx: u32,
    /// User-visible closure signature for `call_indirect` type lookup.
    sig: ClosureSig,
    /// Free-variable captures: (name, type, offset-in-env-bytes). Populated
    /// by `collect_captures_for_lambda` during emit_module.
    captures: Vec<CaptureInfo>,
    /// #515 r3: the enclosing top-level function (the one `demote` can move to the fallback).
    /// An emit-time refusal inside this lambda's body is recorded against it.
    owner: String,
}

/// One captured free-variable in a lambda. The lambda body loads `name`
/// from `env_ptr + offset` with a load instruction matching `ty`.
#[derive(Debug, Clone)]
struct CaptureInfo {
    name: String,
    ty: WasmType,
    offset: u32,
}

/// Closure signature: (params, return). Used as a HashMap key to dedup
/// type-section entries for `call_indirect`.
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
struct ClosureSig {
    params: Vec<WasmType>,
    ret: Option<WasmType>,
}

/// B1: the branch targets of ONE enclosing loop, recorded as ABSOLUTE label
/// indices (the value of `FuncContext::block_depth` at the instant the label
/// was opened). `break`/`continue` compute their `br` RELATIVE depth from the
/// current `block_depth` at the branch site, so they are correct under any
/// number of intervening structured blocks (`if`, `try`, nested loops) — the
/// old hardcoded `Br(1)`/`Br(0)` were only correct directly in the loop body.
#[derive(Debug, Clone, Copy)]
struct LoopLabels {
    /// The `block` wrapping the loop — `break` branches to its end.
    break_abs: u32,
    /// The label `continue` branches to: the `loop` header for `while`
    /// (re-tests the condition), or the body-wrapping `block` for `for`
    /// (falls through to the increment, then back to the header).
    continue_abs: u32,
}

/// Per-function compilation context.
struct FuncContext {
    /// Local variables: name â†’ (local index, WASM type)
    locals: HashMap<String, (u32, WasmType)>,
    /// Next available local index
    next_local: u32,
    /// Return type (None for void functions)
    return_type: Option<WasmType>,
    /// B1: number of currently-open structured labels (block/loop/if) that
    /// enclose the current emission point INSIDE the function body. Every
    /// statement-level structured-block emitter must bracket its labels with
    /// `push_label`/`pop_label` so branch depths computed against this are
    /// correct by construction. (Expression-internal blocks that open and
    /// close without emitting statements inside need not be tracked.)
    block_depth: u32,
    /// B1: enclosing-loop label stack (innermost last) for break/continue.
    loop_labels: Vec<LoopLabels>,
    /// Pre-allocated i32 temp locals for string operation internals (8 locals)
    str_temps: Vec<u32>,
    /// Pre-allocated i32 save locals for nested string expression results (4 locals)
    str_saves: Vec<u32>,
    /// Current nesting depth for string save slots
    str_depth: usize,
    /// Pre-allocated i32 scratch PAIRS (list ptr, index) for list
    /// subscript reads, indexed by `sub_depth` — nested reads
    /// (`rh[ir[k]]`) each take their own pair. A single fixed pair
    /// was the Livermore k14 silent-miscompile (clobbered container).
    sub_scratch: Vec<(u32, u32)>,
    /// CVE-2026-15903 fix (F3/F4): pre-allocated i64 scratch PAIRS
    /// (normalized-index, length) for the UNCONDITIONAL list-subscript bounds
    /// check, indexed by `sub_depth` in lockstep with `sub_scratch`. The check
    /// must test the FULL i64 index BEFORE the `i32.wrap_i64` narrowing, so it
    /// needs an i64 home for the (negative-normalized) index and the length;
    /// nested reads each take their own pair for the same reason `sub_scratch`
    /// is per-depth.
    sub_scratch_i64: Vec<(u32, u32)>,
    /// M2b: pre-allocated scratch for a 2-D array element access `a[i, j]` /
    /// `a[i][j]`, indexed by `sub_depth` in lockstep with `sub_scratch`. Each
    /// slot is `[arr:i32, iidx:i32, jidx:i32, oob:i32, n0:i64, l0:i64, n1:i64,
    /// l1:i64]` — the pointer, the two narrowed axis indices, the combined
    /// out-of-bounds flag, and the two `emit_index_check_at` i64 (index,length)
    /// pairs (rows @+8, cols @+12). A 2-D access at depth D emits its
    /// sub-expressions at depth D+1, so nested 2-D reads never collide.
    sub_scratch_2d: Vec<[u32; 8]>,
    /// Current list-subscript-read nesting depth.
    sub_depth: usize,
    /// #515 / #445 (PLAN_445 §2.1): the active `try` frames, innermost last. Each entry is the
    /// ABSOLUTE index (`Function::depth` just inside it, minus one) of that try's `$dispatch`
    /// label: a raise site / a pending error after a call inside the try body branches there
    /// (`emit_propagate`). Empty = no enclosing try: the site returns the sentinel. Handler
    /// bodies run with the PARENT frame active.
    try_frames: Vec<u32>,
    /// the frozen arm deleted by #493b Mb1a: the BASE (v0.2.9) err lowering for a frozen (array-kernel) function
    /// (requirements A5: a frozen function keeps its BASE lowering until #493b): a raise inside
    /// a try only sets the code, the try dispatches after each top-level statement, and no call
    /// is followed by a pending-error check. Set from `err_propagates` (the ONE authority).
    err_legacy: bool,
    /// Tier 6: when emitting a lambda function body, holds the captures so
    /// `emit_expr` for a Name pointing to a captured variable knows to load
    /// it from `env_ptr` (implicit local 0) at the recorded offset.
    /// Empty for non-lambda functions.
    captures: Vec<CaptureInfo>,
    /// #358: pre-allocated i64 scratch locals (4) for overflow-checked
    /// integer arithmetic (add/sub/mul/shl/shr/floordiv/mod). Only used
    /// AFTER both operands are fully on the stack, so nesting is safe.
    ck_i64: Vec<u32>,
    /// #358: pre-allocated i64 scratch locals (3: base/exp/acc) for the
    /// exact integer-pow loop. Separate from `ck_i64` because the pow loop
    /// invokes the checked-mul sequence (which uses `ck_i64`) internally.
    pw_i64: Vec<u32>,
    /// #358: pre-allocated f64 scratch locals (2) for on-stack float
    /// mod/floordiv (removes the old re-emit-the-operand double-eval).
    ck_f64: Vec<u32>,
    /// Cluster-A value-semantics pools (v0.2.5 #485/#487: `emit_logic`,
    /// `emit_compare`, `emit_list_compare`), ONE slot per value KIND
    /// (index = `val_kind`: 0 = i32, 1 = i64, 2 = f64). One slot per kind is
    /// non-interfering BY CONSTRUCTION: `and`/`or` read the slot back only in
    /// the `else` arm, mutually exclusive with any nested re-use in the `then`
    /// arm; the chain / list-compare emitters evaluate BOTH operands before
    /// storing either, so an operand that itself contains a chain or a list
    /// comparison has finished with the slots before they are written.
    lg_tmp: [u32; 3],
    ch_l: [u32; 3],
    ch_r: [u32; 3],
    /// Element-wise list comparison: [ptr a, ptr b, len a, len b, index] (i32)
    /// plus one element pair per kind.
    lc_i32: [u32; 5],
    lc_elem: [(u32, u32); 3],
    /// #515 r1 (B1/B2): the ordered-store slots of `emit_assign` / `emit_aug_subscript`,
    /// allocated only for a body with a non-plain-name store (`store_pool_needed`). `None`
    /// otherwise, so every other function's local section is unchanged.
    store_pool: Option<StorePool>,
    /// A.4 A4-R: the function is a str kernel (its str operands take the view lowerings).
    str_kernel: bool,
    /// A.4 A4-R: the number of parameters (a `str` name below it is a body parameter).
    n_params: u32,
    /// A.4 A4-R §4.3: literal text -> the local its entry finish stored the view in.
    str_lits: HashMap<String, u32>,
    /// A.4 A4-R / A4-O: the str scratch, 12 i32 + 4 i64 locals per `str_depth` level (str kernels only).
    sv: Vec<[u32; 12]>,
    sv64: Vec<[u32; 4]>,
    /// #493b (requirements §2): the ELEMENT repr of every local bound to an element value — `Np(d)`
    /// for `x = a[i]`, the agreement join `NpAgree(k)` for the accumulator idiom — from the pre-scan
    /// fixpoint `collect_np_reprs`. Empty outside an array kernel (no other function can see an
    /// element value), so no other function's typing changes.
    np_reprs: HashMap<String, NumRepr>,
}

/// #515 r1: the locals that make an assignment follow CPython's evaluation order. One slot per
/// value KIND (index = `val_kind`: 0 = i32, 1 = i64, 2 = f64). Non-interfering BY CONSTRUCTION:
/// a slot is live only from its write to the end of ONE assignment statement, and a statement
/// never nests inside an expression (every `emit_stmt` caller is statement-level), so no second
/// assignment can run while a slot is live.
///   * `asv`: the RHS value, evaluated FIRST and held while the target is evaluated and stored;
///   * `augc` / `augi` / `augj`: the container and the index (2-D: both axes) of `t[i] op= v`,
///     evaluated ONCE and reused by the load and the store. `augi`/`augj` are `[i32, i64]`.
#[derive(Clone, Copy, Debug)]
struct StorePool {
    asv: [u32; 3],
    augc: u32,
    augi: [u32; 2],
    augj: [u32; 2],
}

/// #515 r1: where a store's value comes from.
enum StoreSrc<'a> {
    /// Already evaluated (CPython order) and held in a local of this raw type; the third field is
    /// the value's REPR (#493b: an element store cell is keyed on it, `emit_np_store`).
    Local(u32, WasmType, NumRepr),
    /// Element `offset` of the tuple whose pointer is held in local `ptr` (tuple unpacking).
    TupleElem { ptr: u32, offset: u32, ty: WasmType },
    /// Evaluated at the store, after the target: ONLY the `ASSIGN_TARGET_BEFORE_RHS` mutant
    /// (the pre-fix lowering), never the shipped path.
    Inline(&'a Expr),
}

/// The function's local declarations: every `ctx.locals` entry at or past
/// `param_count`, sorted by index and run-length grouped by value type (the
/// one place both the function and the lambda emitter declare locals).
fn local_declarations_from(ctx: &FuncContext, param_count: u32) -> Vec<(u32, ValType)> {
    let mut extra: Vec<(u32, WasmType)> = ctx
        .locals
        .values()
        .filter(|(idx, _)| *idx >= param_count)
        .cloned()
        .collect();
    extra.sort_by_key(|(idx, _)| *idx);
    let mut decls: Vec<(u32, ValType)> = Vec::new();
    for (_, wt) in extra {
        let vt = wt.to_val_type();
        if let Some(last) = decls.last_mut() {
            if last.1 == vt {
                last.0 += 1;
                continue;
            }
        }
        decls.push((1, vt));
    }
    decls
}

/// Index into the Cluster-A per-kind pools.
/// W1 (M2a-0 review, re-confirmed M2a-3b): `WasmType::F32` falls to the `_ => 0`
/// wildcard here — and stays UNREACHABLE for a bare F32. F32 is only an array
/// ELEMENT load/store width; `array_elem_compute_type(Float32) = F64` promotes
/// every f32 element to f64 on load (option (b)), so no bare F32 ever sits on the
/// compute stack this `val_kind` / `logic_join` classify, and a bare F32 is not a
/// boundary type (`bridge.rs` gives it a defensive throw). The js+wasm array glue
/// (M2a-3b) does NOT introduce an F32 compute path. If a future chunk emits true
/// f32 arithmetic, add explicit `WasmType::F32` arms here + in `logic_join`.
fn val_kind(ty: &WasmType) -> usize {
    match ty {
        WasmType::I64 => 1,
        WasmType::F64 => 2,
        _ => 0,
    }
}

/// Python `and` / `or` return the DECIDING OPERAND (`pyAnd` / `pyOr` in the JS
/// runtime — the reference contract, #273). The WASM result type is the
/// operands' join when one exists: EQUAL types only (#493a M1, A2: every join of
/// distinct reprs is `Mixed`; the BASE numeric widening `False and 2.5` → `0.0`
/// lives on only in the frozen copy). `None` = no single WASM type carries both
/// operands (a list and a scalar, or two distinct number types): the expression
/// then lowers to its TRUTH value (i32), which is exact in every condition context
/// (`if` / `while` / `assert` / `not` / `IfExp` test); the typed check refuses it in
/// value position.
fn logic_join(lt: &WasmType, rt: &WasmType) -> Option<WasmType> {
    if lt == rt {
        Some(lt.clone())
    } else {
        None
    }
}

/// #493a A1: the expression form's name for the census / agreement records.
/// #515 r1: does a body need the ordered-store `StorePool`? Every statement `emit_assign` /
/// `emit_aug_subscript` lowers through a held value: an assignment with more than one target or
/// a non-name target, an annotated assignment with a value to a non-name target, and an
/// augmented assignment to a subscript. (The exhaustive `walk` authority, so a store inside a
/// `try` / handler / loop `else` is seen.)
fn store_pool_needed(body: &[Stmt]) -> bool {
    let mut need = false;
    walk::walk_stmts(body, &mut |s| {
        need |= match &s.kind {
            StmtKind::Assign { targets, .. } => {
                targets.len() > 1 || targets.iter().any(|t| !matches!(t.kind, ExprKind::Name(_)))
            }
            StmtKind::AnnAssign {
                target,
                value: Some(_),
                ..
            } => !matches!(target.kind, ExprKind::Name(_)),
            StmtKind::AugAssign { target, .. } => matches!(target.kind, ExprKind::Subscript { .. }),
            _ => false,
        };
    });
    need
}

fn expr_kind_name(e: &Expr) -> &'static str {
    match &e.kind {
        ExprKind::BinOp { op, .. } => match op {
            BinOp::And | BinOp::Or => "and/or",
            _ => "binop",
        },
        ExprKind::IfExpr { .. } => "ifexpr",
        ExprKind::UnaryOp { .. } => "unaryop",
        ExprKind::Call { .. } => "call",
        ExprKind::Name(_) => "name",
        ExprKind::Subscript { .. } => "subscript",
        ExprKind::Compare { .. } => "compare",
        _ => "other",
    }
}

/// The static type of `a and b` / `a or b` (see `logic_join`).
fn logic_result_type(lt: &WasmType, rt: &WasmType) -> WasmType {
    logic_join(lt, rt).unwrap_or(WasmType::I32)
}

/// M2a-3 array element ABI. Header offset 16 is the element region (see
/// `pythscribe/runtime/array_buffer.py`); the length (`shape0`) is at offset 8.
const ARRAY_ELEM_OFFSET: u32 = 16;
const ARRAY_LEN_OFFSET: u32 = 8;
/// M2b: the header `ndim` slot @4, checked at kernel entry against the
/// compiled-for ndim of every array param (the kernel-side shape guard).
const ARRAY_NDIM_OFFSET: u32 = 4;
/// M2b: shape1 (columns) of a 2-D array header — the M2a `pad` slot @12
/// repurposed for the second dimension. shape0 (rows) stays @8
/// (`ARRAY_LEN_OFFSET`); the row-major element offset is `i*shape1 + j`.
const ARRAY_COLS_OFFSET: u32 = 12;

/// #611: the source form of a 2-D element access, kept by `array_2d_index` because CPython
/// evaluates the two forms in different orders:
///   * `Tuple` -- `a[i, j]` is ONE subscription: the tuple `(i, j)` is built (both axis
///     expressions evaluated) before either axis is checked;
///   * `Nested` -- `a[i][j]` is TWO subscriptions: `a[i]` is evaluated and raises
///     IndexError BEFORE the expression `j` is evaluated (in a load, a store -- whose RHS
///     is evaluated first of all -- and an augmented store alike).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Index2dForm {
    Tuple,
    Nested,
}

/// The SCALAR compute type an `Array[dtype]` element participates in once
/// loaded: floats promote to the f64 stack, integers sign/zero-extend to the
/// i64 stack. This keeps the ordinary i64/f64 arithmetic machinery untouched —
/// the dtype width only matters at the load (extend) and store (WRAP/narrow).
fn array_elem_compute_type(dtype: ArrayDtype) -> WasmType {
    if dtype.is_float() {
        WasmType::F64
    } else {
        WasmType::I64
    }
}

/// Emit the width-correct LOAD of one array element. The element BYTE address
/// must already be on the stack; leaves the element on the i64 (int) or f64
/// (float) compute stack. `int32` sign-extends, `uint8` zero-extends, `float32`
/// promotes to f64 (option (b): compute in f64, narrow on store).
fn emit_array_elem_load(dtype: ArrayDtype, func: &mut Function) {
    match dtype {
        ArrayDtype::Int32 => {
            func.instruction(&Instruction::I32Load(MemArg {
                offset: 0,
                align: 2,
                memory_index: 0,
            }));
            func.instruction(&Instruction::I64ExtendI32S);
        }
        ArrayDtype::Int64 => {
            func.instruction(&Instruction::I64Load(MemArg {
                offset: 0,
                align: 3,
                memory_index: 0,
            }));
        }
        ArrayDtype::Uint8 => {
            func.instruction(&Instruction::I32Load8U(MemArg {
                offset: 0,
                align: 0,
                memory_index: 0,
            }));
            func.instruction(&Instruction::I64ExtendI32U);
        }
        ArrayDtype::Float32 => {
            func.instruction(&Instruction::F32Load(MemArg {
                offset: 0,
                align: 2,
                memory_index: 0,
            }));
            func.instruction(&Instruction::F64PromoteF32);
        }
        ArrayDtype::Float64 => {
            func.instruction(&Instruction::F64Load(MemArg {
                offset: 0,
                align: 3,
                memory_index: 0,
            }));
        }
    }
}

/// Emit the width-correct STORE of one array element. The element BYTE address
/// and then the value (on the i64/f64 compute stack, per `array_elem_compute_
/// type`) must already be on the stack. This is where NumPy fixed-width **wrap**
/// falls out: a narrowing integer store (`i32.wrap_i64` → `i32.store`/
/// `i32.store8`) truncates mod-2³²/mod-256 exactly as NumPy's dtype does, with
/// NO `__ovf` overflow check (arrays wrap; Python `int` refuses). `float32`
/// demotes f64→f32 on store (narrow-on-store, option (b)).
fn emit_array_elem_store(dtype: ArrayDtype, func: &mut Function) {
    match dtype {
        ArrayDtype::Int32 => {
            func.instruction(&Instruction::I32WrapI64);
            func.instruction(&Instruction::I32Store(MemArg {
                offset: 0,
                align: 2,
                memory_index: 0,
            }));
        }
        ArrayDtype::Int64 => {
            func.instruction(&Instruction::I64Store(MemArg {
                offset: 0,
                align: 3,
                memory_index: 0,
            }));
        }
        ArrayDtype::Uint8 => {
            func.instruction(&Instruction::I32WrapI64);
            func.instruction(&Instruction::I32Store8(MemArg {
                offset: 0,
                align: 0,
                memory_index: 0,
            }));
        }
        ArrayDtype::Float32 => {
            func.instruction(&Instruction::F32DemoteF64);
            func.instruction(&Instruction::F32Store(MemArg {
                offset: 0,
                align: 2,
                memory_index: 0,
            }));
        }
        ArrayDtype::Float64 => {
            func.instruction(&Instruction::F64Store(MemArg {
                offset: 0,
                align: 3,
                memory_index: 0,
            }));
        }
    }
}

/// A chained-comparison operand that may be re-emitted without observable
/// effect (the JS backend's `comparison_operand_trivial`): everything else is
/// captured into a scratch slot so it is evaluated exactly once.
fn chain_operand_trivial(e: &Expr) -> bool {
    matches!(
        &e.kind,
        ExprKind::Name(_)
            | ExprKind::IntLiteral(_)
            | ExprKind::FloatLiteral(_)
            | ExprKind::BoolLiteral(_)
    )
}

/// #493b r2 (codex B1): the refusal of a local whose pre-scan join is `Mixed` (an element and a
/// Python scalar both reach it); the ONE text, at the binding site and at the first read.
fn join_refusal(n: &str) -> String {
    format!(
        "[#493b join] local `{n}` is bound to a NumPy element value on one path and to a Python \
         scalar on another (a parameter's entry value, a `for` target, or another assignment). Under \
         NEP 50 the Python scalar is weak, so the NumPy view wraps / rounds where the Python \
         view does not, and no single lowering is exact for both. Fix: convert the element where it \
         is read, e.g. `s = s + int(a[i])` for a Python int accumulator over an array (`float(a[i])` \
         for a float one), or keep one number kind per name; function stays on the CPython/JS path"
    )
}

/// #493b r2 (codex B2): a value's WASM type TOGETHER with its repr. The only form a compiler
/// temporary that carries a value between statements of one expression (a chain capture slot) is
/// tagged with: a temp cannot be re-tagged from a bare type, so it cannot forget the NumPy tag.
#[derive(Clone, Debug)]
struct Tagged {
    ty: WasmType,
    repr: NumRepr,
}

/// #493b r2 (codex B1): a value bound to a LOCAL name by one binding form of a function body.
/// `WasmEmitter::for_each_local_binding` is THE binding authority that enumerates them;
/// `collect_np_reprs` joins the repr of every `Bound` of a name (the ONE place a local's
/// representation is decided), the typed check binds the same forms at their sites
/// (`typed_check_store`, `typed_check_for_target`), and `scan_locals_in_stmt` declares their slots.
enum Bound<'a> {
    /// the parameter's ENTRY value: a Python scalar of the annotation's kind (`n: int` enters as an
    /// `Int`, even when a later `n = a[0]` never executes), or a container (`NonNum`)
    Param(WasmType),
    /// `x = e` / `x: T = e` (each name target of a chained assignment)
    Value(&'a Expr),
    /// `x op= e`: the synthesised `x op e` (A3 computes its repr, A2 binds it)
    Aug(Expr),
    /// `for x in it`: the iterated element (`range(...)` → `Int`; a list → its element type's repr)
    ForElem(&'a Expr),
    /// `x, y = e`: the i-th element of the tuple value (a tuple literal: that element's repr)
    TupleElem(&'a Expr, usize),
    /// a binding the element analysis does not type (a `with ... as`, an `except ... as`, a walrus
    /// target, a comprehension target, a nested def / class name, a nested unpacking target, a
    /// tuple `for` target): joins as a non-numeric value, so an element binding of the SAME name is
    /// `Mixed` (refused at its site) rather than tagged. Every such form is refused at admission /
    /// by `typed_check_stmt` today; the arm is defence in depth, never a lowering.
    Opaque,
}

impl FuncContext {
    /// A.4 A4-R: the context of a function with NO body locals (the export wrapper): its
    /// `emit_user_call` needs only the return type (the propagate sentinel) and no try frame.
    fn bare(return_type: Option<WasmType>) -> FuncContext {
        FuncContext {
            locals: HashMap::new(),
            next_local: 0,
            return_type,
            block_depth: 0,
            loop_labels: Vec::new(),
            str_temps: Vec::new(),
            sub_scratch: Vec::new(),
            sub_scratch_i64: Vec::new(),
            sub_scratch_2d: Vec::new(),
            sub_depth: 0,
            str_saves: Vec::new(),
            str_depth: 0,
            try_frames: Vec::new(),
            err_legacy: false,
            captures: Vec::new(),
            ck_i64: Vec::new(),
            pw_i64: Vec::new(),
            ck_f64: Vec::new(),
            lg_tmp: [0; 3],
            ch_l: [0; 3],
            ch_r: [0; 3],
            lc_i32: [0; 5],
            lc_elem: [(0, 0); 3],
            store_pool: None,
            str_kernel: false,
            n_params: 0,
            str_lits: HashMap::new(),
            sv: Vec::new(),
            sv64: Vec::new(),
            np_reprs: HashMap::new(),
        }
    }
    /// Allocate the Cluster-A scratch pools under names (so the injectivity
    /// check sees them). The names carry a `$` — NOT a Python identifier
    /// character — so no user local can ever collide with (and silently
    /// rebind to) a slot; the chain slots are re-tagged with an operand's
    /// precise `WasmType` at emit time under the SAME name — never aliased.
    fn alloc_cluster_a_pools(&mut self) {
        let kinds = [
            ("i32", WasmType::I32),
            ("i64", WasmType::I64),
            ("f64", WasmType::F64),
        ];
        for (k, (n, ty)) in kinds.iter().enumerate() {
            self.lg_tmp[k] = self.alloc_named(&tmp_name("lg_", n), ty.clone());
            self.ch_l[k] = self.alloc_named(&tmp_name("chl_", n), ty.clone());
            self.ch_r[k] = self.alloc_named(&tmp_name("chr_", n), ty.clone());
            let a = self.alloc_named(&tmp_name("lca_", n), ty.clone());
            let b = self.alloc_named(&tmp_name("lcb_", n), ty.clone());
            self.lc_elem[k] = (a, b);
        }
        for (k, n) in ["pa", "pb", "la", "lb", "ix"].iter().enumerate() {
            self.lc_i32[k] = self.alloc_named(&tmp_name("lc_", n), WasmType::I32);
        }
    }

    /// #515 r1: allocate the `StorePool` under `$`-names (so the injectivity check sees them and
    /// no user local can collide). The slots are re-tagged with the held value's precise
    /// `WasmType` at emit time under the SAME name (`store_slot`) — never aliased.
    fn alloc_store_pool(&mut self) {
        let mut asv = [0u32; 3];
        for (k, (n, ty)) in [
            ("i32", WasmType::I32),
            ("i64", WasmType::I64),
            ("f64", WasmType::F64),
        ]
        .into_iter()
        .enumerate()
        {
            asv[k] = self.alloc_named(&tmp_name("asv_", n), ty);
        }
        let augc = self.alloc_named(&tmp_name("augc_", "i32"), WasmType::I32);
        let augi = [
            self.alloc_named(&tmp_name("augi_", "i32"), WasmType::I32),
            self.alloc_named(&tmp_name("augi_", "i64"), WasmType::I64),
        ];
        let augj = [
            self.alloc_named(&tmp_name("augj_", "i32"), WasmType::I32),
            self.alloc_named(&tmp_name("augj_", "i64"), WasmType::I64),
        ];
        self.store_pool = Some(StorePool {
            asv,
            augc,
            augi,
            augj,
        });
    }

    /// #515 r1: re-tag store slot `base` (`asv` / `augc` / `augi` / `augj`) of `ty`'s kind with
    /// `ty` and return its (name, local index). `None` = no pool, or no slot of that kind (an f64
    /// index): the caller refuses the function.
    fn store_slot(&mut self, base: &str, ty: &WasmType) -> Option<(String, u32)> {
        let p = self.store_pool?;
        let k = val_kind(ty);
        let n = ["i32", "i64", "f64"][k];
        let idx = match base {
            "asv" => p.asv[k],
            "augc" if k == 0 => p.augc,
            "augi" if k < 2 => p.augi[k],
            "augj" if k < 2 => p.augj[k],
            _ => return None,
        };
        let fam = match base {
            "asv" => "asv_",
            "augc" => "augc_",
            "augi" => "augi_",
            _ => "augj_",
        };
        let name = tmp_name(fam, n);
        self.locals.insert(name.clone(), (idx, ty.clone()));
        Some((name, idx))
    }

    fn alloc_named(&mut self, name: &str, ty: WasmType) -> u32 {
        let idx = self.next_local;
        self.next_local += 1;
        self.locals.insert(name.to_string(), (idx, ty));
        idx
    }

    /// The name of a chain capture slot (`side` = "l" | "r"); its `ctx.locals`
    /// entry is re-tagged to the captured operand's precise type AND its `np_reprs` entry to the
    /// operand's repr (#493b r2, codex B2: a slot that carried the type without the repr read back
    /// as a Python `Float`, so `0 < a[0] == 0.1` on float32 compared in binary64). A slot is only
    /// ever tagged from a `Tagged` value, which cannot be built without its repr.
    fn chain_slot(&mut self, side: &str, v: &Tagged) -> String {
        let k = val_kind(&v.ty);
        let n = ["i32", "i64", "f64"][k];
        let name = tmp_name(if side == "l" { "chl_" } else { "chr_" }, n);
        let idx = if side == "l" {
            self.ch_l[k]
        } else {
            self.ch_r[k]
        };
        self.locals.insert(name.clone(), (idx, v.ty.clone()));
        if v.repr.is_element() && !numrepr_np::mutant_chain_slot_untagged() {
            self.np_reprs.insert(name.clone(), v.repr);
        } else {
            // a scalar / container capture: never a stale element tag from an earlier link
            self.np_reprs.remove(&name);
        }
        name
    }

    /// B1: record that a structured label (block/loop/if) is being opened.
    /// Returns the label's ABSOLUTE index, to be stored and later resolved
    /// against the current depth via `br_depth_to`.
    fn push_label(&mut self) -> u32 {
        let abs = self.block_depth;
        self.block_depth += 1;
        abs
    }

    /// Is the current emission point inside a `try` body (of this function)?
    fn in_try(&self) -> bool {
        !self.try_frames.is_empty()
    }

    /// B1: record that the most recently opened structured label is closed
    /// (its `end` was emitted).
    fn pop_label(&mut self) {
        debug_assert!(self.block_depth > 0, "pop_label underflow");
        self.block_depth -= 1;
    }

    /// B1: relative `br` depth from the current emission point to the label
    /// with absolute index `abs` (which must still be open).
    fn br_depth_to(&self, abs: u32) -> u32 {
        debug_assert!(
            abs < self.block_depth,
            "br target label {} is not open (depth {})",
            abs,
            self.block_depth
        );
        self.block_depth - 1 - abs
    }

    fn get_or_alloc_local(&mut self, name: &str, ty: WasmType) -> u32 {
        if let Some(&(idx, _)) = self.locals.get(name) {
            return idx;
        }
        let idx = self.next_local;
        self.next_local += 1;
        self.locals.insert(name.to_string(), (idx, ty));
        idx
    }

    fn get_local(&self, name: &str) -> Option<(u32, WasmType)> {
        self.locals.get(name).cloned()
    }

    /// Every scratch-pool local index (str temps/saves, subscript pairs,
    /// overflow-check i64/f64), flattened.
    fn scratch_pool_indices(&self) -> Vec<u32> {
        let mut s: Vec<u32> = Vec::new();
        s.extend(self.str_temps.iter().copied());
        s.extend(self.str_saves.iter().copied());
        for (l, r) in &self.sub_scratch {
            s.push(*l);
            s.push(*r);
        }
        for (n, l) in &self.sub_scratch_i64 {
            s.push(*n);
            s.push(*l);
        }
        s.extend(self.ck_i64.iter().copied());
        s.extend(self.pw_i64.iter().copied());
        s.extend(self.ck_f64.iter().copied());
        s.extend(self.lg_tmp.iter().copied());
        s.extend(self.ch_l.iter().copied());
        s.extend(self.ch_r.iter().copied());
        s.extend(self.lc_i32.iter().copied());
        for (a, b) in &self.lc_elem {
            s.push(*a);
            s.push(*b);
        }
        if let Some(p) = &self.store_pool {
            s.extend(p.asv.iter().copied());
            s.push(p.augc);
            s.extend(p.augi.iter().copied());
            s.extend(p.augj.iter().copied());
        }
        s
    }

    /// **Scratch non-interference check** (validate-a-posteriori, CompCert
    /// CACM §4.3 applied to scratch allocation). The name→index map must be
    /// INJECTIVE: two names sharing a local index means one write clobbers a
    /// value the other is still live on — the Livermore k14 silent-miscompile
    /// class (nested `rh[ir[k]]` reads sharing a scratch pair) and its
    /// `env_ptr`-clobber variant (a lambda's scratch falling back to local 0,
    /// the old `unwrap_or(0)` default). Depth-indexed pools already make this
    /// hold by construction; this VALIDATES it so a future refactor cannot
    /// silently reintroduce aliasing. Returns human-readable violations
    /// (empty = non-interfering).
    fn scratch_non_interference_violations(&self, is_lambda: bool) -> Vec<String> {
        scratch_interference_violations(&self.locals, &self.scratch_pool_indices(), is_lambda)
    }
}

/// Free core of the non-interference check (extracted for direct unit testing
/// without building a whole `FuncContext`). See
/// [`FuncContext::scratch_non_interference_violations`].
fn scratch_interference_violations(
    locals: &HashMap<String, (u32, WasmType)>,
    scratch: &[u32],
    is_lambda: bool,
) -> Vec<String> {
    let mut violations = Vec::new();
    // Injectivity: no local index may be bound to two names.
    let mut seen: HashMap<u32, &str> = HashMap::new();
    for (name, (idx, _)) in locals {
        if let Some(prev) = seen.insert(*idx, name.as_str()) {
            violations.push(format!(
                "local index {idx} aliased by `{prev}` and `{name}` — scratch interference"
            ));
        }
    }
    // The env_ptr variant: in a lambda body local 0 is the implicit env
    // pointer; no scratch slot may land on it.
    if is_lambda && scratch.contains(&0) {
        violations.push("a scratch local aliases env_ptr (local 0) in a lambda body".to_string());
    }
    violations
}

impl Default for WasmEmitter {
    fn default() -> Self {
        Self::new()
    }
}

impl WasmEmitter {
    pub fn new() -> Self {
        Self {
            func_indices: HashMap::new(),
            func_info: BTreeMap::new(),
            user_def_names: HashSet::new(),
            math_imports: BTreeSet::new(),
            crm_imports: BTreeSet::new(),
            num_imports: BTreeSet::new(),
            ucd_imports: BTreeSet::new(),
            pool_base: 0,
            math_aliases: HashMap::new(),
            import_indices: HashMap::new(),
            string_pool: Vec::new(),
            string_dedup: HashMap::new(),
            data_section_size: 0,
            needs_strings: false,
            alloc_func_idx: 0,
            needs_errors: false,
            err_code_global_idx: 0,
            err_msg_global_idx: 0,
            ovf_global_idx: 0,
            ovf_as_refuse: Cell::new(0),
            np_body_reprs: RefCell::new(HashMap::new()),
            np_body_pending: RefCell::new(HashSet::new()),
            np_saw_pending: Cell::new(false),
            np_body_unresolved: RefCell::new(BTreeMap::new()),
            np_body_diverged: Cell::new(false),
            custom_exceptions: BTreeMap::new(),
            custom_exception_bases: BTreeMap::new(),
            custom_exception_user_based: std::collections::BTreeSet::new(),
            custom_exception_live: std::collections::BTreeSet::new(),
            exception_uses: BTreeMap::new(),
            exc_notes_global_idx: None,
            needs_dicts: false,
            lambdas: Vec::new(),
            closure_type_indices: HashMap::new(),
            next_lambda_emit_idx: Cell::new(0),
            typed_rejections: RefCell::new(Vec::new()),
            raise_cell_sites: RefCell::new(Vec::new()),
            numrepr_trace: RefCell::new(Vec::new()),
            needs_refuse: false,
            refuse_global_idx: 0,
            fdivmod_funcs: None,
            rep_bound_func: 0,
            rep_bound_used: Cell::new(false),
            array_kernels: HashSet::new(),
            cur_func: RefCell::new(String::new()),
            raise_payload_unread: RefCell::new(HashSet::new()),
            err_ledger: RefCell::new(Vec::new()),
            cur_owner: RefCell::new(String::new()),
            numrepr_census: RefCell::new(BTreeSet::new()),
            numrepr_check: Cell::new(false),
            numrepr_prescan_census: RefCell::new(BTreeSet::new()),
            numrepr_disagreements: RefCell::new(Vec::new()),
            engine: None,
            engine_pow_probe: false,
            engine_prov: None,
            engine_pow: false,
            engine_pow_seen: std::cell::Cell::new(false),
            none_global_idx: 0,
            has_str: false,
            str_finish_idx: 0,
            str_wrappers: HashMap::new(),
            str_arm_globals: None,
            str_literal_globals: HashMap::new(),
            str_helpers: RefCell::new(Vec::new()),
            str_helper_base: Cell::new(0),
            str_arm_map: RefCell::new(HashMap::new()),
        }
    }

    /// Spine M3: an emitter in ENGINE mode (`None` = the shipped scalar emitter, `new()`).
    pub fn with_engine(engine: Option<crate::engine::EnginePlan>) -> Self {
        let mut e = Self::new();
        e.engine = engine;
        e
    }

    /// True if any lambda was collected during emit_module (used by lib.rs).
    pub fn has_lambdas(&self) -> bool {
        !self.lambdas.is_empty()
    }

    /// Whether the module uses dict operations.
    pub fn needs_dicts(&self) -> bool {
        self.needs_dicts
    }

    /// Whether the module emitted the heap (bump allocator + `__heap_ptr`
    /// global + `__alloc`/`memory` exports). True for string OR collection
    /// params/returns/bodies. The bridge uses this to know the heap exists
    /// (for the arena reset around each call — B-034) and to emit marshallers.
    pub fn needs_strings(&self) -> bool {
        self.needs_strings
    }

    /// #585 round 7 (R7-1): the note region's address: right after the data section (8-aligned), in a module whose
    /// exports can note a user class (`exception_uses`); None otherwise (no region, every byte unchanged).
    /// Layout (`abi::EXC_NOTES_*`): `[pending: u8, 3 pad][n: i32][log: i32 x R][seen: u8 x R]`, R = the user rows.
    fn exc_notes_base(&self) -> Option<u32> {
        (!self.exception_uses.is_empty())
            .then(|| (self.pool_base + self.data_section_size).div_ceil(8) * 8)
    }

    /// The end of the module's static memory (8-aligned): the data section, then the note region if any.
    fn static_end(&self) -> u32 {
        let data_end = (self.pool_base + self.data_section_size).div_ceil(8) * 8;
        match self.exc_notes_base() {
            Some(base) => {
                base + abi::exc_notes_size(self.custom_exceptions.len() as u32).div_ceil(8) * 8
            }
            None => data_end,
        }
    }

    /// W1 (#509/#504, plans/PLAN_W1.md Root A): THE initial `__heap_ptr`, 8-aligned on EVERY arm by
    /// construction. A host lays typed buffers (list / array headers + elements) at the pointer `__alloc`
    /// returns, and a JS `Float64Array` / `BigInt64Array` view throws on a non-8-aligned offset, so the
    /// bump pointer must start aligned after the data section (the 4-byte sentinel + the pooled strings,
    /// whose length varies with the module's `raise X("...")` texts). The arms differ only in what the
    /// heap follows: the CORE-MATH splice region (#534: `pool_base` = SPLICE_END) or the data section at
    /// 0; an engine module's heap also never starts at 0 (spine M3: a wire ptr 0 means absent).
    /// Every host also aligns the bump pointer itself before each typed allocation (`__pyAlloc8` /
    /// `_alloc8`), so a module built before this rule still marshals.
    fn heap_base(&self) -> u32 {
        let end = self.static_end();
        let base = if self.engine.is_some() {
            end.max(8)
        } else {
            end
        };
        if heap_base_unaligned() {
            return base + 4; // MUTANT (C-A1): the v0.2.9 unaligned scalar-arm start
        }
        base
    }

    /// Custom exception classes detected during emit_module, sorted by name.
    pub fn custom_exceptions(&self) -> &BTreeMap<String, i32> {
        &self.custom_exceptions
    }

    /// #585 round 5: the custom classes whose rows are `live` (see `custom_exception_live`).
    pub fn exception_live(&self) -> &std::collections::BTreeSet<String> {
        &self.custom_exception_live
    }

    /// #585: the rows the module's `pyths.abi` section carries for its user exception classes (the section site's
    /// own derivation, including the `abi_exceptions_dropped` control).
    pub fn exception_rows(&self) -> Vec<abi::ExceptionRow> {
        #[cfg(feature = "test-faults")]
        if crate::test_faults::active().as_deref() == Some("abi_exceptions_dropped") {
            return Vec::new();
        }
        let mut rows = abi::exception_rows(
            &self.custom_exceptions,
            &self.custom_exception_bases,
            &self.custom_exception_user_based,
        );
        for r in &mut rows {
            r.live = self.custom_exception_live.contains(&r.name);
        }
        rows
    }

    /// Recursively walk a function body collecting `name → type` for any
    /// statically-typeable local. We pick up:
    ///   - AnnAssign with annotation
    ///   - Simple Assign where the RHS is a literal we can type
    fn collect_typed_locals(body: &[Stmt], scope: &mut HashMap<String, WasmType>) {
        // #497: every same-scope statement (try bodies/handlers, loop-`else`,
        // … — the exhaustive `walk` authority), in source order.
        walk::walk_stmts(body, &mut |s| Self::collect_typed_locals_in_stmt(s, scope));
    }

    fn collect_typed_locals_in_stmt(stmt: &Stmt, scope: &mut HashMap<String, WasmType>) {
        match &stmt.kind {
            StmtKind::AnnAssign {
                target, annotation, ..
            } => {
                if let ExprKind::Name(name) = &target.kind {
                    let ty = resolve_type(annotation);
                    if let Some(wt) = to_wasm_type(&ty) {
                        scope.insert(name.clone(), wt);
                    }
                }
            }
            StmtKind::Assign { targets, value } => {
                for t in targets {
                    if let ExprKind::Name(name) = &t.kind {
                        // Infer literal RHS. List/Tuple/Dict literals
                        // give the HoF-arg-from-context inference enough
                        // information to type lambda parameters at
                        // call sites like `reduce(lambda a, b: ..., nums, 0.0)`.
                        // #493a A1.4 (M1): the scalar literal arms are the ONE engine's
                        // literal cells (`numrepr::literal_repr`), not a second typer.
                        let inferred = match &value.kind {
                            ExprKind::IntLiteral(_)
                            | ExprKind::FloatLiteral(_)
                            | ExprKind::BoolLiteral(_) => {
                                literal_repr(value).and_then(compute_type)
                            }
                            ExprKind::StringLiteral(_) | ExprKind::FString { .. } => {
                                Some(WasmType::Ptr)
                            }
                            ExprKind::List(elts) => {
                                // Element type from the first literal element.
                                let inner = elts
                                    .first()
                                    .and_then(|e| match &e.kind {
                                        ExprKind::StringLiteral(_) => Some(WasmType::Ptr),
                                        _ => literal_repr(e).and_then(compute_type),
                                    })
                                    .unwrap_or(WasmType::I64);
                                Some(WasmType::PtrList(Box::new(inner)))
                            }
                            // `[0.0] * n` / `n * [0.0]` — preallocated
                            // list: element type from the literal side, so
                            // container names are in scope for the
                            // subscript-read inference below.
                            ExprKind::BinOp {
                                left,
                                op: BinOp::Mul,
                                right,
                            } => {
                                let lit = match (&left.kind, &right.kind) {
                                    (ExprKind::List(elts), _) => Some(elts),
                                    (_, ExprKind::List(elts)) => Some(elts),
                                    _ => None,
                                };
                                lit.and_then(|elts| {
                                    elts.first()
                                        .and_then(|e| literal_repr(e).and_then(compute_type))
                                })
                                .map(|inner| WasmType::PtrList(Box::new(inner)))
                            }
                            // Livermore finding (2026-07-10): a local whose
                            // first assignment is a list-subscript READ
                            // (`a = x[k]`) must take the ELEMENT type —
                            // previously untyped, it defaulted to i64 and
                            // produced invalid WASM ("local.set expected
                            // i64, found f64.load") in 8/24 LFK kernels.
                            ExprKind::Subscript {
                                value: container,
                                index,
                                ..
                            } if !matches!(index.kind, ExprKind::Slice { .. }) => {
                                match Self::infer_type_in_scope(container, scope) {
                                    WasmType::PtrList(inner) => Some((*inner).clone()),
                                    _ => None,
                                }
                            }
                            _ => None,
                        };
                        if let Some(wt) = inferred {
                            scope.insert(name.clone(), wt);
                        }
                    }
                }
            }
            // Nested bodies are reached by `walk::walk_stmts` (the caller);
            // only this statement's own binding is recorded here.
            _ => {}
        }
    }

    /// Top-level lambda collection driver that knows the enclosing scope.
    /// For each Lambda found, walks its body for free variables and resolves
    /// their types from `scope`.
    fn collect_lambdas_with_scope(
        body: &[Stmt],
        scope: &HashMap<String, WasmType>,
        out: &mut Vec<LambdaInfo>,
    ) {
        // #497: every expression of every same-scope statement (the
        // exhaustive `walk` authority) — a lambda in a `try` body, an
        // `assert`, a handler, … can no longer be skipped.
        walk::walk_stmts(body, &mut |s| {
            walk::for_each_stmt_expr(s, &mut |e| {
                Self::collect_lambdas_in_expr_scoped(e, scope, out)
            })
        });
    }

    /// Static type-of-expr helper for use inside `collect_lambdas_*`,
    /// which doesn't have access to `&self`. Handles literals and
    /// Names (looking up the enclosing scope). Falls back to `I64` for
    /// anything else — the caller uses this only to seed unannotated
    /// lambda parameters with a context-derived type, so a loose
    /// fallback is acceptable: the worst case is the existing default.
    fn infer_type_in_scope(expr: &Expr, scope: &HashMap<String, WasmType>) -> WasmType {
        match &expr.kind {
            ExprKind::IntLiteral(_) => WasmType::I64,
            ExprKind::FloatLiteral(_) => WasmType::F64,
            ExprKind::BoolLiteral(_) => WasmType::I32,
            ExprKind::StringLiteral(_) | ExprKind::FString { .. } => WasmType::Ptr,
            ExprKind::Name(n) => scope.get(n).cloned().unwrap_or(WasmType::I64),
            ExprKind::List(elts) => {
                let inner = elts
                    .first()
                    .map(|e| Self::infer_type_in_scope(e, scope))
                    .unwrap_or(WasmType::I64);
                WasmType::PtrList(Box::new(inner))
            }
            _ => WasmType::I64,
        }
    }

    /// Given an outer expression that may be a HoF call (`reduce`,
    /// `map`, `filter`, `sorted`), return per-position overrides for
    /// an inner Lambda's parameter types. The returned vector matches
    /// the lambda's parameter count; positions whose type can't be
    /// inferred map to `None` and fall back to the lambda's annotation
    /// (or `I64`).
    ///
    /// Examples:
    /// * `reduce(lambda a, b: ..., lst, init)` → `[Some(init_ty), Some(lst_elem_ty)]`
    /// * `map(lambda x: ..., lst)` → `[Some(lst_elem_ty)]`
    /// * `sorted(lst, key=lambda x: ...)` — `key=` is a kwarg, not yet
    ///   threaded through this path.
    fn hof_lambda_param_overrides(
        hof_call: &Expr,
        scope: &HashMap<String, WasmType>,
    ) -> Option<(usize, Vec<Option<WasmType>>)> {
        let ExprKind::Call { func, args, .. } = &hof_call.kind else {
            return None;
        };
        let ExprKind::Name(name) = &func.kind else {
            return None;
        };
        match name.as_str() {
            "reduce" if args.len() >= 3 => {
                // reduce(fn, lst, init): fn(acc, elem)
                // acc type = init type; elem type = lst element type.
                let init_ty = Self::infer_type_in_scope(&args[2], scope);
                let elem_ty = match Self::infer_type_in_scope(&args[1], scope) {
                    WasmType::PtrList(inner) => (*inner).clone(),
                    _ => return None,
                };
                Some((0, vec![Some(init_ty), Some(elem_ty)]))
            }
            "map" | "filter" if args.len() >= 2 => {
                let elem_ty = match Self::infer_type_in_scope(&args[1], scope) {
                    WasmType::PtrList(inner) => (*inner).clone(),
                    _ => return None,
                };
                Some((0, vec![Some(elem_ty)]))
            }
            _ => None,
        }
    }

    fn collect_lambdas_in_expr_scoped(
        expr: &Expr,
        scope: &HashMap<String, WasmType>,
        out: &mut Vec<LambdaInfo>,
    ) {
        Self::collect_lambdas_in_expr_scoped_with_overrides(expr, scope, out, &[]);
    }

    fn collect_lambdas_in_expr_scoped_with_overrides(
        expr: &Expr,
        scope: &HashMap<String, WasmType>,
        out: &mut Vec<LambdaInfo>,
        param_overrides: &[Option<WasmType>],
    ) {
        match &expr.kind {
            ExprKind::Lambda { params, body } => {
                let wparams: Vec<(String, WasmType)> = params
                    .iter()
                    .enumerate()
                    .map(|(i, p)| {
                        // Precedence: explicit annotation > HoF override > I64 fallback.
                        let annotated = p.annotation.as_ref().map(|a| resolve_type(a));
                        let ty = match (annotated, param_overrides.get(i).and_then(|o| o.clone())) {
                            (Some(ty), _) => to_wasm_type(&ty).unwrap_or(WasmType::I64),
                            (None, Some(override_ty)) => override_ty,
                            (None, None) => WasmType::I64,
                        };
                        (p.name.clone(), ty)
                    })
                    .collect();
                let ret_wty = Self::infer_lambda_return_type(body, &wparams);
                let sig = ClosureSig {
                    params: wparams.iter().map(|(_, t)| t.clone()).collect(),
                    ret: ret_wty.clone(),
                };
                // Find free variables: Names in body that aren't lambda params
                // and aren't top-level user functions (we approximate that
                // here by checking against the enclosing scope).
                let mut free_names: Vec<String> = Vec::new();
                let param_names: Vec<&str> = wparams.iter().map(|(n, _)| n.as_str()).collect();
                Self::collect_free_names(body, &param_names, &mut free_names);
                // Resolve captures by looking up types in the enclosing scope.
                let mut captures: Vec<CaptureInfo> = Vec::new();
                let mut offset: u32 = 0;
                for n in &free_names {
                    if let Some(ty) = scope.get(n) {
                        captures.push(CaptureInfo {
                            name: n.clone(),
                            ty: ty.clone(),
                            offset,
                        });
                        offset += ty.size_bytes();
                    }
                }
                out.push(LambdaInfo {
                    params: wparams,
                    return_type: ret_wty,
                    body: (**body).clone(),
                    func_idx: 0,
                    sig,
                    captures,
                    owner: String::new(),
                });
                // The lambda body may itself contain HoF calls.
                Self::collect_lambdas_in_expr_scoped(body, scope, out);
            }
            ExprKind::Call {
                func, args, kwargs, ..
            } => {
                Self::collect_lambdas_in_expr_scoped(func, scope, out);
                // HoF arg-position override: when this call is a
                // recognized higher-order function (`reduce`/`map`/
                // `filter`), propagate inferred lambda-param types to
                // the lambda at the documented arg position.
                let hof_override = Self::hof_lambda_param_overrides(expr, scope);
                for (i, a) in args.iter().enumerate() {
                    let overrides = match &hof_override {
                        Some((pos, ovs)) if *pos == i => ovs.as_slice(),
                        _ => &[][..],
                    };
                    Self::collect_lambdas_in_expr_scoped_with_overrides(a, scope, out, overrides);
                }
                for k in kwargs {
                    Self::collect_lambdas_in_expr_scoped(&k.value, scope, out);
                }
            }
            // #497: every other kind recurses through the exhaustive child
            // enumeration (no `_ => {}` silent skip).
            _ => walk::for_each_child_expr(expr, &mut |c| {
                Self::collect_lambdas_in_expr_scoped(c, scope, out)
            }),
        }
    }

    /// Walk an expression tree collecting Names that are NOT in `params` and
    /// that aren't well-known builtins. The result is best-effort: callers
    /// filter further based on enclosing-scope types.
    fn collect_free_names(expr: &Expr, params: &[&str], out: &mut Vec<String>) {
        match &expr.kind {
            ExprKind::Name(n) => {
                if !params.contains(&n.as_str()) && !out.contains(n) {
                    out.push(n.clone());
                }
            }
            ExprKind::Lambda {
                params: inner_params,
                body,
            } => {
                // Inner lambda — its params shadow ours.
                let mut combined: Vec<&str> = params.to_vec();
                for p in inner_params {
                    combined.push(p.name.as_str());
                }
                Self::collect_free_names(body, &combined, out);
            }
            // #497: every other kind through the exhaustive child enumeration.
            _ => walk::for_each_child_expr(expr, &mut |c| Self::collect_free_names(c, params, out)),
        }
    }

    /// Best-effort return-type inference for a lambda body.
    /// Knows about param references (looked up in `params`) and basic
    /// arithmetic. Falls back to `I64` for the unknown.
    fn infer_lambda_return_type(body: &Expr, params: &[(String, WasmType)]) -> Option<WasmType> {
        Some(match &body.kind {
            ExprKind::IntLiteral(_) => WasmType::I64,
            ExprKind::FloatLiteral(_) => WasmType::F64,
            ExprKind::BoolLiteral(_) => WasmType::I32,
            ExprKind::StringLiteral(_) | ExprKind::FString { .. } => WasmType::Ptr,
            ExprKind::Name(n) => params
                .iter()
                .find(|(p, _)| p == n)
                .map(|(_, t)| t.clone())
                .unwrap_or(WasmType::I64),
            ExprKind::BinOp { left, op, right } => {
                let lt = Self::infer_lambda_return_type(left, params).unwrap_or(WasmType::I64);
                let rt = Self::infer_lambda_return_type(right, params).unwrap_or(WasmType::I64);
                if matches!(op, BinOp::And | BinOp::Or) {
                    return Some(logic_result_type(&lt, &rt));
                }
                match op {
                    BinOp::Div => WasmType::F64,
                    // #358: int ** int is exact i64; float operands → f64.
                    BinOp::Pow => {
                        if lt == WasmType::F64 || rt == WasmType::F64 {
                            WasmType::F64
                        } else {
                            WasmType::I64
                        }
                    }
                    BinOp::Eq
                    | BinOp::NotEq
                    | BinOp::Lt
                    | BinOp::LtEq
                    | BinOp::Gt
                    | BinOp::GtEq => WasmType::I32,
                    // (And/Or handled above: the deciding operand's join type.)
                    _ => {
                        if lt == WasmType::F64 || rt == WasmType::F64 {
                            WasmType::F64
                        } else {
                            lt
                        }
                    }
                }
            }
            ExprKind::Compare { .. } => WasmType::I32,
            ExprKind::IfExpr { body, .. } => {
                Self::infer_lambda_return_type(body, params).unwrap_or(WasmType::I64)
            }
            _ => WasmType::I64,
        })
    }

    /// Math imports detected during emit_module, sorted for deterministic output.
    pub fn math_imports(&self) -> &BTreeSet<String> {
        &self.math_imports
    }

    /// #534: the CORE-MATH routines this module calls through placeholders.
    pub fn crm_imports(&self) -> &BTreeSet<String> {
        &self.crm_imports
    }

    /// Whether any eligible function uses raise/assert/try.
    pub fn needs_errors(&self) -> bool {
        self.needs_errors
    }

    /// Emit a complete WASM module from eligible functions.
    /// Emit on a fresh emitter and hand back the typed rejections with the
    /// bytes (the `codegen_wasm` typed-admission drain).
    pub fn emit_module_collecting(
        module: &Module,
        analysis: &WasmAnalysis,
    ) -> (Vec<u8>, Vec<(String, String)>) {
        let mut e = WasmEmitter::new();
        let bytes = e.emit_module(module, analysis);
        let rejections = e.take_typed_rejections();
        (bytes, rejections)
    }

    /// `emit_module_collecting` in ENGINE mode (spine M3).
    pub fn emit_module_collecting_with(
        module: &Module,
        analysis: &WasmAnalysis,
        engine: Option<crate::engine::EnginePlan>,
    ) -> (Vec<u8>, Vec<(String, String)>) {
        let mut e = WasmEmitter::with_engine(engine);
        let bytes = e.emit_module(module, analysis);
        let rejections = e.take_typed_rejections();
        (bytes, rejections)
    }

    /// #565 round 2: the last module's error-channel ledger (the sink check's paired controls).
    #[cfg(test)]
    pub(crate) fn ledger_for_test(&self) -> Vec<crate::err_ledger::Entry> {
        self.err_ledger.borrow().clone()
    }

    pub fn emit_module(&mut self, module: &Module, analysis: &WasmAnalysis) -> Vec<u8> {
        // A.4 S-1: the emitter lowers THE explicit-request view the admission read (a docstring of
        // an explicit request is never pooled, hoisted, typed or emitted; `Cow::Borrowed` whenever
        // the module holds none, so every other module's bytes are unchanged by construction).
        let view = if crate::str_view::str_fault("noop_str_stmt_emitted") {
            std::borrow::Cow::Borrowed(module)
        } else {
            pyths_hir::explicit_noop_view(module)
        };
        let module: &Module = &view;
        self.err_ledger.borrow_mut().clear();
        self.func_info = analysis.eligible.clone();
        // #493b Mb1a: the array-kernel set is an INPUT (the ONE signature authority computed by
        // the analysis, `is_array_kernel`).
        self.array_kernels = analysis.array_kernels.iter().cloned().collect();

        // #491 name-binding soundness (ORDER-AWARE, SHADOW_BINDING_DESIGN.md): derive the
        // shadow authority from the analysis's FINAL module bindings. WASM compiles only
        // function bodies, which see the final binding at call time, so a name is a user
        // shadow iff its FINAL module binding is a user def (a later `from math import` or
        // a later def wins). `user_def_names` therefore holds exactly the names whose
        // final binding is a `UserDef`; every existing consult site (`user_shadow` guards,
        // the three inference paths, `is_range`) becomes order-aware unchanged.
        // `Other(_)` binders (assignment / class / non-math import / for-target /
        // `global` write / `del`) are shadows too: admission demotes every caller
        // of such a name, so emit never lowers one — keeping them here is defense
        // in depth (a shadowed name skips every builtin arm; a missing index then
        // emits no call — an invalid module caught at build, never a silent value).
        use pyths_hir::wasm_analysis::ShadowBinding;
        self.user_def_names = analysis
            .shadow_bindings
            .iter()
            .filter(|(_, (_, b))| matches!(b, ShadowBinding::UserDef | ShadowBinding::Other(_)))
            .map(|(name, _)| name.clone())
            .collect();

        // Math-import aliases for bare-call dispatch (`sqrt(x)` == `math.sqrt(x)`), also
        // order-aware: only names whose FINAL binding is a `MathAlias` (a later user def
        // removes the entry, so an import-then-def resolves to the user def, not the
        // alias — the #491 blocker-4 twin on the emit side). A def-then-import caller is
        // demoted at admission and never reaches emit, so this map only carries live
        // canonical/aliased math imports.
        self.math_aliases.clear();
        for (bound, (_, binding)) in &analysis.shadow_bindings {
            if let ShadowBinding::MathAlias(canonical) = binding {
                if math_function_arity(canonical).is_some() {
                    self.math_aliases.insert(bound.clone(), canonical.clone());
                }
            }
        }

        // #493b (fable r4 B2; r2): the body return reprs of the array kernels (an internal call's
        // repr), computed AFTER the shadow authority and the math aliases above are set, so the
        // analysis reads the same name environment (`user_shadow`, `is_range`, a bare `floor`) as
        // the emission it decides for.
        self.compute_np_body_reprs(module, analysis);
        // e2build4 M-M: the row module's provenance over its whole call graph (read by `engine_ops_check`)
        self.engine_prov = self.row_provenance(module, analysis);
        self.cur_func.borrow_mut().clear();
        self.cur_owner.borrow_mut().clear();

        // Collect math imports across all eligible bodies.
        // ** (pow) operator is treated as a math.pow call here.
        // #534 / #493b Mb1a: every function lowers the natives inline and the CORE-MATH routines
        // to placeholders (no host `math` import remains in any function: the frozen arm that kept
        // it is gone). `math_imports` is populated only by the NC39 `crm_host_import_fault` control.
        self.math_imports.clear();
        self.crm_imports.clear();
        self.import_indices.clear();
        let host_fault = crm_host_import_fault() || numrepr_np::mutant_element_math_host_import();
        for info in analysis.eligible.values() {
            if let StmtKind::FuncDef { body, .. } = &module.body[info.stmt_index].kind {
                let mut names = BTreeSet::new();
                collect_math_imports(body, &mut names, &self.math_aliases);
                let mut lam = BTreeSet::new();
                collect_lambda_math(body, &mut lam, &self.math_aliases);
                lam.extend(names);
                for n in lam {
                    match math_lowering(&n) {
                        Some(MathLowering::Crm) if host_fault => {
                            self.math_imports.insert(n);
                        }
                        Some(MathLowering::Crm) => {
                            self.crm_imports.insert(n);
                        }
                        _ => {}
                    }
                }
            }
        }
        // Spine M3: an engine module imports NOTHING from its host (R-A3-1); its CORE-MATH placeholders are
        // replaced by the in-module routines before the module is published (`codegen_engine`). `**` collects
        // `pow` syntactically, but int ** int never calls it (the exact square-and-multiply), and a module that
        // does not call it must not reserve the routines' memory region: the placeholder stays only when a
        // float `**` or `math.pow` is really lowered, which the operand TYPES decide (`engine_needs_pow`).
        if self.engine.is_some() {
            self.math_imports.remove("pow");
            if self.crm_imports.contains("pow") && !self.engine_pow_probe {
                self.engine_pow = self.engine_needs_pow(module, analysis);
            }
            if !self.engine_pow {
                self.crm_imports.remove("pow");
            }
        }
        // A.4 A4-F: a str kernel that formats a non-str value calls the codec (R-A4-57: only then). E2.2: engine
        // modules too (the codec is linked into the module by `crm::publish`, so it still imports nothing)
        self.num_imports.clear();
        if self.engine.is_none() || !engine_codec_unlinked() {
            for info in analysis.eligible.values().filter(|i| i.str_kernel) {
                if let StmtKind::FuncDef { body, .. } = &module.body[info.stmt_index].kind {
                    let sp: Vec<&str> = info
                        .params
                        .iter()
                        .filter(|(_, t)| *t == Type::Str)
                        .map(|(n, _)| n.as_str())
                        .collect();
                    // E2.2: an engine module reads the TYPED fact (the strict str checker typed every formatted
                    // field), so a str kernel that formats only str values keeps main's bytes; the scalar driver
                    // keeps its syntactic rule byte for byte
                    let needs = if self.engine.is_some() {
                        info.str_needs_codec
                    } else {
                        str_format::body_needs_codec(body, &sp)
                    };
                    if needs {
                        self.num_imports.insert("format".to_string());
                    }
                    // E9: the parse entries the typed str checker recorded (engine modules only: the scalar str
                    // subset never admits `int(s)` / `float(s)`, so `str_parse` is empty there)
                    if self.engine.is_some() && !str_ops::ucd::parse_unlinked() {
                        self.num_imports
                            .extend(info.str_parse.iter().map(|e| e.to_string()));
                    }
                }
            }
        }
        // MU3: the UCD entries the admission recorded (the ONE authority, `str_binder::ucd_entries`)
        self.ucd_imports.clear();
        if self.engine.is_none() {
            for info in analysis.eligible.values().filter(|i| i.str_kernel) {
                self.ucd_imports
                    .extend(info.str_ucd.iter().map(|e| e.to_string()));
            }
        }
        // #534 / A4-F: the pool starts at the reservation of the spliced consumers (`Layout::reserve_end`): a
        // CORE-MATH-only module keeps SRE_END (its pre-A4-F SPLICE_END), a module with the codec the whole map
        let mut consumers: Vec<&str> = vec![];
        if !self.crm_imports.is_empty() {
            consumers.push("CRM");
        }
        if !self.num_imports.is_empty() {
            consumers.push("NUM");
        }
        if !self.ucd_imports.is_empty() {
            consumers.push("UCD");
        }
        self.pool_base = crate::crm::Blob::embedded().layout.reserve_end(consumers);
        if numrepr_np::mutant_heap_no_crm_region() {
            self.pool_base = 0; // NC-B43 (b)
        }

        // Collect string literals and detect string usage
        self.string_pool.clear();
        self.string_dedup.clear();
        self.data_section_size = 0;
        self.collect_string_literals(module, analysis);
        // A.4 A4-F: the literal runs of every `'template'.format(..)` of a str kernel
        for info in analysis.eligible.values().filter(|i| i.str_kernel) {
            if let StmtKind::FuncDef { body, .. } = &module.body[info.stmt_index].kind {
                for run in str_format::template_runs(body) {
                    self.add_string_to_pool(&run);
                }
                // MU3: the constant `translate` tables
                for table in str_ops::ucd::translate_tables(body) {
                    self.add_string_to_pool(&table);
                }
            }
        }
        // A.4 A4-R: a module with a str kernel (an EXPLICIT request the typed str checker admitted)
        // carries `__strFinish` and the str machinery; `always_emit_str` (V-A4-15's mutant) forces it.
        // A.4 A4-E (E-2): an ENGINE module carries it only for a str plan (`EnginePlan::has_str`); a numeric
        // engine module keeps its bytes.
        // E2.2a: or a plan whose body builds text (`EnginePlan::str_machinery`)
        self.has_str = self.engine.as_ref().is_none_or(|p| p.str_machinery())
            && (analysis.eligible.values().any(|i| i.str_kernel)
                || crate::str_view::str_fault("always_emit_str"));
        self.str_wrappers.clear();
        self.str_literal_globals.clear();
        self.str_arm_globals = None;
        self.str_helpers.borrow_mut().clear();
        self.str_arm_map.borrow_mut().clear();
        if self.has_str {
            // the two raise texts of A4-R's str cells (identical on CPython 3.10-3.14, U-1.5)
            self.add_string_to_pool(str_lower::MSG_STR_INDEX);
            self.add_string_to_pool(str_lower::MSG_LEN_NONE);
            // A4-O's raise texts (measured identical on the provisioned minors, U-1.5)
            for m in str_ops::A4O_MESSAGES {
                self.add_string_to_pool(m);
            }
        }

        // Detect needs_strings: any eligible function has str params/return or
        // body uses strings. The flag is really "needs the bump-allocator +
        // scratch temps" — collection params/returns (list/dict/tuple/closure)
        // need both, even when the body never constructs a collection literal:
        //   * the heap (`__alloc` + memory) so the JS glue can marshal a JS
        //     array/dict into linear memory (B-031), and
        //   * the per-function scratch temps used by list subscript (B-032 —
        //     without them `lst[i]` falls back to local 0, clobbering the list
        //     pointer and reading address 8 → wrong result / 0).
        // `to_wasm_type(..).is_any_ptr()` captures every heap/pointer boundary
        // type (string, list, set, dict, tuple, closure) in one predicate.
        let is_heap_boundary = |ty: &Type| to_wasm_type(ty).is_some_and(|w| w.is_any_ptr());
        self.needs_strings = !self.string_pool.is_empty()
            || analysis.eligible.values().any(|info| {
                info.params.iter().any(|(_, ty)| is_heap_boundary(ty))
                    || is_heap_boundary(&info.return_type)
                    || if let StmtKind::FuncDef { body, .. } = &module.body[info.stmt_index].kind {
                        body_uses_strings(body)
                    } else {
                        false
                    }
            });

        // Spine M3: an engine module always has the heap (`__alloc` + `__heap_ptr`): the host writes the
        // InBatch into it and the batch entry allocates the result buffers.
        if self.engine.is_some() {
            self.needs_strings = true;
        }
        // A.4 A4-R: every view lives on the heap
        if self.has_str {
            self.needs_strings = true;
        }

        // Detect needs_errors: any eligible function uses raise/assert/try, or (#493a M3,
        // C.4–C.7) a function has a division-family op, whose zero divisor raises
        // ZeroDivisionError through channel E; #493b Mb1a: an ARRAY KERNEL's element cells raise
        // through channel E too (the NEP 50 weak-int range check, the raising store rows, the
        // negative `**` exponent), so every array kernel needs the error channel.
        self.raise_cell_sites.borrow_mut().clear();
        let array_kernels = &self.array_kernels;
        let has_div = |info: &&WasmFuncInfo, ops: &[BinOp]| {
            matches!(&module.body[info.stmt_index].kind,
                    StmtKind::FuncDef { body, .. } if body_has_binop(body, ops))
        };
        self.needs_errors = analysis.eligible.values().any(|info| {
            if let StmtKind::FuncDef { body, .. } = &module.body[info.stmt_index].kind {
                body_uses_errors(body)
            } else {
                false
            }
        }) || analysis
            .eligible
            .values()
            .any(|i| {
                has_div(&i, &[BinOp::Div, BinOp::FloorDiv, BinOp::Mod, BinOp::ShiftLeft, BinOp::ShiftRight, BinOp::Pow])
                    // A-M3b (C.10/C.23/C.25): a guarded `math.*` call or the builtin `pow` raises
                    // ValueError / OverflowError / ZeroDivisionError through channel E
                    || matches!(&module.body[i.stmt_index].kind,
                            StmtKind::FuncDef { body, .. } if body_has_a3_raise_call(body, &self.math_aliases))
                    // C.8/C.9: `int(float)`, `math.floor/ceil` raise ValueError / OverflowError
                    || (!needs_errors_scan_drift()
                        && matches!(&module.body[i.stmt_index].kind,
                            StmtKind::FuncDef { body, .. } if body_has_int_conversion_call(body)))
                    // G3 C7: a `range` with a variable / zero step raises ValueError on step 0
                    || matches!(&module.body[i.stmt_index].kind,
                            StmtKind::FuncDef { body, .. } if body_has_range_step_raise(body))
                    // e5rows M4: an engine module's float `range` bound raises TypeError (any `for` over
                    // `range` may have one: the operand types are the lowering's, so the scan is syntactic)
                    || (self.engine.is_some()
                        && matches!(&module.body[i.stmt_index].kind,
                            StmtKind::FuncDef { body, .. } if body_has_for_range(body)))
                    // #493b Mb1a: the element cells' channel-E rows (D.2, D.7, D.19, `Np(int) ** -k`)
                    || array_kernels.contains(&i.name)
            });
        // A.4 A4-R: a str cell raises (`s[i]` IndexError, `len(None)` TypeError) through channel E
        if self.has_str {
            self.needs_errors = true;
        }
        let needs_fdivmod = analysis
            .eligible
            .values()
            .any(|i| has_div(&i, &[BinOp::FloorDiv, BinOp::Mod]));
        // A-M3b (C.19): a `**` / builtin `pow` may refuse `complex-result` (channel R), so the
        // module carries the exported `__refuse` global. #493b Mb1a: every array kernel may refuse
        // through channel R (OD5(a): `np64Wrap`, `npF64ZeroDiv`, `npIntZeroDiv`, `npUnsafeStore`,
        // `agreeRefuse`, ...), so an array kernel always carries it.
        self.needs_refuse = analysis.eligible.values().any(|i| {
            // NC28's runtime override sends `add(Int,Int)` to channel R in every function.
            numrepr_cells::nc28_table_override()
                || has_div(&i, &[BinOp::Pow])
                || matches!(&module.body[i.stmt_index].kind,
                        StmtKind::FuncDef { body, .. } if body_has_builtin_pow_call(body, &self.math_aliases))
                || array_kernels.contains(&i.name)
        });
        self.numrepr_trace.borrow_mut().clear();

        // Step 5: collect custom exception classes and assign codes 100+.
        // Built-ins occupy 1-9 (`exception_code`); we leave a gap for future built-ins.
        self.custom_exceptions.clear();
        self.custom_exception_bases.clear();
        self.custom_exception_user_based.clear();
        self.custom_exception_live.clear();
        if self.needs_errors {
            // the admission's registry (#585 round 3: a test build's `exc_class_shape_admitted` registers the
            // classes it admits, so their raises have a code; a shipped build is exactly `class_registry`)
            let registry =
                pyths_hir::class_registry_with_faults(module, crate::engine_admission_faults());
            let mut next_code: i32 = 100;
            for cls in &registry {
                if !self.custom_exceptions.contains_key(&cls.name) {
                    self.custom_exceptions.insert(cls.name.clone(), next_code);
                    self.custom_exception_bases
                        .insert(cls.name.clone(), cls.base.clone());
                    if cls.base_is_user {
                        self.custom_exception_user_based.insert(cls.name.clone());
                    }
                    next_code += 1;
                }
            }
            // #585 round 5: the rows the module text alone fixes; every other row is `live`
            let closed = pyths_hir::exc_closed_rows(module, &registry);
            #[cfg(feature = "test-faults")]
            let closed = if crate::test_faults::active().as_deref() == Some("exc_rows_all_closed") {
                // control: the round-1..4 readers' view (every row decoded as the compile-time class)
                registry.iter().map(|c| c.name.clone()).collect()
            } else {
                closed
            };
            for name in self.custom_exceptions.keys() {
                if !closed.contains(name) {
                    self.custom_exception_live.insert(name.clone());
                }
            }
        }
        // #585 round 7 (R7-1): the classes each export's run can read in a raise or a handler (an engine module
        // carries no user class: round 1 finding 1)
        self.exception_uses.clear();
        self.exc_notes_global_idx = None;
        if !self.custom_exceptions.is_empty() && self.engine.is_none() {
            let fns: HashMap<String, &[Stmt]> = analysis
                .eligible
                .values()
                .filter_map(|i| match &module.body[i.stmt_index].kind {
                    StmtKind::FuncDef { body, .. } => Some((i.name.clone(), body.as_slice())),
                    _ => None,
                })
                .collect();
            self.exception_uses = exception_uses_of(&fns, &self.custom_exceptions);
            #[cfg(feature = "test-faults")]
            if crate::test_faults::active().as_deref() == Some("exc_uses_dropped") {
                self.exception_uses.clear(); // control: no export reports the classes its run read
            }
        }

        // Detect dict usage -> bring up __dict.* import namespace.
        self.needs_dicts = analysis.eligible.values().any(|info| {
            if let StmtKind::FuncDef { body, .. } = &module.body[info.stmt_index].kind {
                body_uses_dicts(body)
            } else {
                false
            }
        });

        // Tier 6: collect lambdas across all eligible bodies and resolve
        // their free-variable captures. Each lambda becomes a synthetic
        // top-level function entered into a `funcref` table for
        // `call_indirect`. Captures are typed by walking the enclosing
        // FuncDef's params and AnnAssign locals.
        self.lambdas.clear();
        self.closure_type_indices.clear();
        for info in analysis.eligible.values() {
            if let StmtKind::FuncDef { body, params, .. } = &module.body[info.stmt_index].kind {
                // Build the enclosing scope's name → type map.
                let mut scope: HashMap<String, WasmType> = HashMap::new();
                for p in params {
                    let ty = p
                        .annotation
                        .as_ref()
                        .map(|a| resolve_type(a))
                        .unwrap_or(Type::Int);
                    if let Some(wt) = to_wasm_type(&ty) {
                        scope.insert(p.name.clone(), wt);
                    }
                }
                // Walk the function body to also pick up annotated locals.
                Self::collect_typed_locals(body, &mut scope);
                let first = self.lambdas.len();
                Self::collect_lambdas_with_scope(body, &scope, &mut self.lambdas);
                for lam in &mut self.lambdas[first..] {
                    lam.owner = info.name.clone();
                }
            }
        }
        self.next_lambda_emit_idx.set(0);

        // Dict imports — fixed set, alphabetical for determinism.
        let dict_imports: Vec<(&str, Vec<ValType>, Vec<ValType>)> = if self.needs_dicts {
            vec![
                ("__dict_del_str", vec![ValType::I32, ValType::I32], vec![]),
                (
                    "__dict_get_str",
                    vec![ValType::I32, ValType::I32],
                    vec![ValType::I64],
                ),
                (
                    "__dict_has_str",
                    vec![ValType::I32, ValType::I32],
                    vec![ValType::I32],
                ),
                ("__dict_len", vec![ValType::I32], vec![ValType::I32]),
                ("__dict_new", vec![], vec![ValType::I32]),
                (
                    "__dict_set_str",
                    vec![ValType::I32, ValType::I32, ValType::I64],
                    vec![],
                ),
            ]
        } else {
            vec![]
        };

        // Assign function indices: math imports -> dict imports -> __alloc -> user funcs
        let math_count = self.math_imports.len() as u32;
        let crm_count = self.crm_imports.len() as u32;
        let num_count = self.num_imports.len() as u32;
        let ucd_count = self.ucd_imports.len() as u32;
        let dict_count = dict_imports.len() as u32;
        let import_count: u32 = math_count + crm_count + num_count + ucd_count + dict_count;
        let alloc_offset: u32 = if self.needs_strings { 1 } else { 0 };
        self.alloc_func_idx = import_count;

        for (i, name) in self.math_imports.iter().enumerate() {
            self.import_indices.insert(name.clone(), i as u32);
        }
        for (i, name) in self.crm_imports.iter().enumerate() {
            self.import_indices
                .insert(crm_key(name), math_count + i as u32);
        }
        for (i, name) in self.num_imports.iter().enumerate() {
            self.import_indices
                .insert(str_format::num_key(name), math_count + crm_count + i as u32);
        }
        for (i, name) in self.ucd_imports.iter().enumerate() {
            self.import_indices.insert(
                str_ops::ucd_key(name),
                math_count + crm_count + num_count + i as u32,
            );
        }
        for (i, (n, _, _)) in dict_imports.iter().enumerate() {
            self.import_indices.insert(
                (*n).to_string(),
                math_count + crm_count + num_count + ucd_count + i as u32,
            );
        }

        let mut sorted_funcs: Vec<&WasmFuncInfo> = analysis.eligible.values().collect();
        sorted_funcs.sort_by_key(|f| f.stmt_index);

        // A.4 A4-R (B-4): in a string module `__strFinish` follows `__alloc`, every user function
        // keeps its name's index as its `$body`, and the export WRAPPERS of the str-signature
        // functions follow the user functions; a module with no str value keeps today's indices.
        let finish_offset: u32 = u32::from(self.has_str);
        self.str_finish_idx = import_count + alloc_offset;
        let wrapped: Vec<&WasmFuncInfo> = sorted_funcs
            .iter()
            .copied()
            // A.4 A4-E: an engine module exports no str-signature function (the batch entry calls `$body`)
            .filter(|i| self.has_str && self.engine.is_none() && str_signature(i))
            .collect();
        let wrapper_count = wrapped.len() as u32;
        let user_func_count = sorted_funcs.len() as u32;
        for (i, info) in sorted_funcs.iter().enumerate() {
            self.func_indices.insert(
                info.name.clone(),
                import_count + alloc_offset + finish_offset + i as u32,
            );
        }
        for (k, info) in wrapped.iter().enumerate() {
            self.str_wrappers.insert(
                info.name.clone(),
                import_count + alloc_offset + finish_offset + user_func_count + k as u32,
            );
        }

        // Tier 6: assign function indices to lambdas after user functions.
        for (i, lam) in self.lambdas.iter_mut().enumerate() {
            lam.func_idx = import_count
                + alloc_offset
                + finish_offset
                + user_func_count
                + wrapper_count
                + i as u32;
        }
        // #493a M3 (C.6/C.7): the internal float `//` / `%` functions follow the lambdas.
        let internal_base = import_count
            + alloc_offset
            + finish_offset
            + user_func_count
            + wrapper_count
            + self.lambdas.len() as u32;
        self.fdivmod_funcs = if needs_fdivmod {
            Some((internal_base, internal_base + 1, internal_base + 2))
        } else {
            None
        };
        // G3 C8: the list-repeat bound helper is the LAST function (reserved, materialized
        // only if a non-frozen repeat site used it).
        self.rep_bound_func = internal_base + if needs_fdivmod { 3 } else { 0 };
        self.rep_bound_used.set(false);
        // A.4 A4-O: the string helpers follow the reserved `rep_bound` slot
        self.str_helper_base.set(self.rep_bound_func + 1);
        if self.has_str && crate::str_view::str_fault("str_emit_all_helpers") {
            // MUTANT (V-A4-20): every helper emitted in every string module
            for h in str_ops::ALL_HELPERS {
                self.str_helper(h);
            }
        }

        let mut wasm_module = WasmModule::new();

        // === Type Section ===
        let mut types = TypeSection::new();
        let mut type_offset = 0u32;

        // Math import types
        let mut math_type_indices: HashMap<String, u32> = HashMap::new();
        for name in &self.math_imports {
            let arity = math_function_arity(name).unwrap_or(1);
            let params = vec![ValType::F64; arity as usize];
            types.ty().function(params, vec![ValType::F64]);
            math_type_indices.insert(name.clone(), type_offset);
            type_offset += 1;
        }

        // #534: the CORE-MATH placeholder types (f64^arity -> f64), one per placeholder.
        let mut crm_type_indices: HashMap<String, u32> = HashMap::new();
        for name in &self.crm_imports {
            let arity = math_function_arity(name).unwrap_or(1);
            types
                .ty()
                .function(vec![ValType::F64; arity as usize], vec![ValType::F64]);
            crm_type_indices.insert(name.clone(), type_offset);
            type_offset += 1;
        }

        // A.4 A4-F: the NUM placeholder types (i32^arity -> i32, the recipe arity), one per placeholder.
        let mut num_type_indices: HashMap<String, u32> = HashMap::new();
        for name in &self.num_imports {
            let arity = crate::crm::Blob::embedded()
                .entry_in("NUM", name)
                .map_or(0, |(_, e)| e.arity);
            types
                .ty()
                .function(vec![ValType::I32; arity as usize], vec![ValType::I32]);
            num_type_indices.insert(name.clone(), type_offset);
            type_offset += 1;
        }

        // MU3: the UCD placeholder types (i32^arity -> i32, the recipe arity), one per placeholder.
        let mut ucd_type_indices: HashMap<String, u32> = HashMap::new();
        for name in &self.ucd_imports {
            let arity = crate::crm::Blob::embedded()
                .entry_in("UCD", name)
                .map_or(0, |(_, e)| e.arity);
            types
                .ty()
                .function(vec![ValType::I32; arity as usize], vec![ValType::I32]);
            ucd_type_indices.insert(name.clone(), type_offset);
            type_offset += 1;
        }

        // Dict import types — one per import.
        let mut dict_type_indices: Vec<u32> = Vec::new();
        for (_, params, results) in &dict_imports {
            types.ty().function(params.clone(), results.clone());
            dict_type_indices.push(type_offset);
            type_offset += 1;
        }

        let alloc_type_idx = type_offset;
        if self.needs_strings {
            types.ty().function(vec![ValType::I32], vec![ValType::I32]);
            type_offset += 1;
        }
        // A.4 A4-R: `__strFinish(ptr: i32, len: i32) -> i32` (string modules only)
        let finish_type_idx = type_offset;
        if self.has_str {
            types
                .ty()
                .function(vec![ValType::I32, ValType::I32], vec![ValType::I32]);
            type_offset += 1;
        }

        let mut type_indices: Vec<u32> = Vec::new();
        for (i, info) in sorted_funcs.iter().enumerate() {
            let params: Vec<ValType> = info
                .params
                .iter()
                .map(|(_, ty)| to_wasm_type(ty).unwrap().to_val_type())
                .collect();
            let results = return_to_val_types(&info.return_type);
            types.ty().function(params, results);
            type_indices.push(type_offset + i as u32);
        }
        type_offset += sorted_funcs.len() as u32;

        // Tier 6: lambda function types. All lambdas use the uniform calling
        // convention `(env_ptr: i32, ...user_params) -> ret`. The user-visible
        // signature (without env_ptr) is what `closure_type_indices` keys on,
        // since callers want to look up by their declared closure type.
        let mut lambda_type_indices: Vec<u32> = Vec::new();
        for lam in &self.lambdas {
            // Prepend env_ptr (i32) to the params.
            let mut params: Vec<ValType> = vec![ValType::I32];
            params.extend(lam.params.iter().map(|(_, t)| t.to_val_type()));
            let results: Vec<ValType> = match &lam.return_type {
                Some(t) => vec![t.to_val_type()],
                None => vec![],
            };
            types.ty().function(params, results);
            lambda_type_indices.push(type_offset);
            self.closure_type_indices
                .insert(lam.sig.clone(), type_offset);
            type_offset += 1;
        }
        // #493a M3 (C.6/C.7): `(f64, f64) -> f64` for the three internal functions.
        let fdivmod_type_idx = type_offset;
        if self.fdivmod_funcs.is_some() {
            types
                .ty()
                .function(vec![ValType::F64, ValType::F64], vec![ValType::F64]);
            type_offset += 1;
        }
        // G3 C8: the list-repeat bound helper's type, reserved last (added below only if used).
        let rep_bound_type_idx = type_offset;
        // The type / import / function / table / memory sections are APPENDED after the code
        // section is built (section order in the binary is unchanged), so the helper is
        // declared only when a site used it.

        // === Import Section ===
        let mut import_section: Option<ImportSection> = None;
        if !self.math_imports.is_empty()
            || !self.crm_imports.is_empty()
            || !self.num_imports.is_empty()
            || !self.ucd_imports.is_empty()
            || !dict_imports.is_empty()
        {
            let mut imports = ImportSection::new();
            for name in &self.math_imports {
                let type_idx = math_type_indices[name];
                imports.import(
                    "math",
                    name.as_str(),
                    wasm_encoder::EntityType::Function(type_idx),
                );
            }
            for name in &self.crm_imports {
                imports.import(
                    crate::crm::PLACEHOLDER_MODULE,
                    &format!("cr_{name}"),
                    wasm_encoder::EntityType::Function(crm_type_indices[name]),
                );
            }
            for name in &self.num_imports {
                imports.import(
                    crate::crm::PLACEHOLDER_MODULE,
                    &format!("num_{name}"),
                    wasm_encoder::EntityType::Function(num_type_indices[name]),
                );
            }
            for name in &self.ucd_imports {
                imports.import(
                    crate::crm::PLACEHOLDER_MODULE,
                    &format!("ucd_{name}"),
                    wasm_encoder::EntityType::Function(ucd_type_indices[name]),
                );
            }
            for (i, (n, _, _)) in dict_imports.iter().enumerate() {
                imports.import(
                    "__dict",
                    n,
                    wasm_encoder::EntityType::Function(dict_type_indices[i]),
                );
            }
            import_section = Some(imports);
        }

        // === Function Section ===
        let mut functions = FunctionSection::new();
        if self.needs_strings {
            functions.function(alloc_type_idx);
        }
        if self.has_str {
            functions.function(finish_type_idx);
        }
        for &type_idx in &type_indices {
            functions.function(type_idx);
        }
        // A.4 A4-R: each wrapper has its `$body`'s signature (a str crosses as an i32 record pointer)
        for info in &wrapped {
            let k = sorted_funcs
                .iter()
                .position(|f| f.name == info.name)
                .expect("a wrapped function is admitted");
            functions.function(type_indices[k]);
        }
        // Tier 6: lambda functions follow user funcs.
        for &type_idx in &lambda_type_indices {
            functions.function(type_idx);
        }
        // #493a M3 (C.6/C.7): the internal fmod / float_floor_div / float_rem functions.
        if self.fdivmod_funcs.is_some() {
            for _ in 0..3 {
                functions.function(fdivmod_type_idx);
            }
        }
        // === Table Section (Tier 6: closures) ===
        let mut table_section: Option<TableSection> = None;
        if !self.lambdas.is_empty() {
            let n = self.lambdas.len() as u64;
            let mut tables = TableSection::new();
            tables.table(TableType {
                element_type: RefType::FUNCREF,
                table64: false,
                minimum: n,
                maximum: Some(n),
                shared: false,
            });
            table_section = Some(tables);
        }

        // === Memory Section ===
        let mut memory = MemorySection::new();
        // #534: a module that reserves the spliced region needs its pages up front (the spliced data
        // segments are ACTIVE at their layout addresses, the pool and the heap start at SPLICE_END).
        let static_end = self.static_end() as u64;
        let min_pages = if self.pool_base == 0 && self.exc_notes_base().is_none() {
            1
        } else {
            static_end.div_ceil(65536).max(1)
        };
        memory.memory(MemoryType {
            minimum: min_pages,
            maximum: None,
            memory64: false,
            shared: false,
            page_size_log2: None,
        });

        // `prod-exec`: the regions executed by the module-level scans above are attributed
        // to the module as a whole.
        #[cfg(feature = "prod-exec")]
        crate::prod_exec::profile_checkpoint("__module_pre__");

        // === Global Section ===
        // Globals: 0 = __heap_ptr (if needs_strings), then __err_code (if
        // needs_errors), then __err_msg (if also strings), then __ovf
        // (always — #358 i64-exactness flag; see field doc).
        let abi_global_idx: u32;
        let mut globals = GlobalSection::new();
        for (index, role) in
            crate::status_globals::status_globals(self.needs_strings, self.needs_errors)
        {
            use crate::status_globals::StatusGlobal;
            let initial = match role {
                StatusGlobal::Heap => self.heap_base() as i32,
                StatusGlobal::ErrorCode => {
                    self.err_code_global_idx = index;
                    0
                }
                StatusGlobal::ErrorMessage => {
                    self.err_msg_global_idx = index;
                    0
                }
            };
            globals.global(
                GlobalType {
                    val_type: ValType::I32,
                    mutable: true,
                    shared: false,
                },
                &ConstExpr::i32_const(initial),
            );
        }
        let mut next_global_idx = globals.len();
        {
            self.ovf_global_idx = next_global_idx;
            globals.global(
                GlobalType {
                    val_type: ValType::I32,
                    mutable: true,
                    shared: false,
                },
                &ConstExpr::i32_const(0),
            );
            next_global_idx += 1;
            // #493a A-M3b (C.19, channel R) + spine M3: the `__refuse` reason global, in a module with a
            // channel-R site (`needs_refuse`) or an engine module; the Optional-return `None` mark, engine
            // modules only. Both mutable i32, before the ABI global; every other module's bytes are
            // unchanged (an engine module keeps the spine's order: `__refuse`, then the `None` mark).
            if self.needs_refuse || self.engine.is_some() {
                self.refuse_global_idx = next_global_idx;
                globals.global(
                    GlobalType {
                        val_type: ValType::I32,
                        mutable: true,
                        shared: false,
                    },
                    &ConstExpr::i32_const(0),
                );
                next_global_idx += 1;
            }
            if self.engine.is_some() {
                self.none_global_idx = next_global_idx;
                globals.global(
                    GlobalType {
                        val_type: ValType::I32,
                        mutable: true,
                        shared: false,
                    },
                    &ConstExpr::i32_const(0),
                );
                next_global_idx += 1;
            }
            // M2.1 (spec 13-09-26 §5.6): the IMMUTABLE ABI-major global, exported as
            // `__pyths_abi` below. Always last, so every existing global index above
            // is untouched. The full contract travels in the `pyths.abi` custom
            // section after the export section.
            abi_global_idx = next_global_idx;
            globals.global(
                GlobalType {
                    val_type: ValType::I32,
                    mutable: false,
                    shared: false,
                },
                &ConstExpr::i32_const(abi::PYTHS_ABI_MAJOR as i32),
            );
            next_global_idx += 1;
            // #585 round 7 (R7-1): the note region's address, after the ABI global (no shipped index moves), only in
            // a module whose section carries `exception_uses`
            if let Some(base) = self.exc_notes_base() {
                self.exc_notes_global_idx = Some(next_global_idx);
                globals.global(
                    GlobalType {
                        val_type: ValType::I32,
                        mutable: false,
                        shared: false,
                    },
                    &ConstExpr::i32_const(base as i32),
                );
                next_global_idx += 1;
            }
        }
        // A.4 A4-R (test-faults only): the reachability rule's arm counters and V-A4-3's
        // literal-in-global cache, after the ABI global (no shipped index moves; a release build
        // never takes either branch).
        if self.has_str && crate::str_view::str_fault("a4_arm_counters") {
            // A4-O: one (ascii, walk) pair per flag-dispatched lowering; `getitem`'s is A4-R's pair
            for low in str_ops::ARM_LOWERINGS {
                for _ in 0..2 {
                    globals.global(
                        GlobalType {
                            val_type: ValType::I32,
                            mutable: true,
                            shared: false,
                        },
                        &ConstExpr::i32_const(0),
                    );
                }
                self.str_arm_map
                    .borrow_mut()
                    .insert(low, (next_global_idx, next_global_idx + 1));
                next_global_idx += 2;
            }
            self.str_arm_globals = self.str_arm_map.borrow().get("getitem").copied();
        }
        if self.has_str && crate::str_view::str_fault("str_literal_in_global") {
            let offs: Vec<u32> = self.string_pool.iter().map(|(_, o)| *o).collect();
            for off in offs {
                globals.global(
                    GlobalType {
                        val_type: ValType::I32,
                        mutable: true,
                        shared: false,
                    },
                    &ConstExpr::i32_const(0),
                );
                self.str_literal_globals.insert(off, next_global_idx);
                next_global_idx += 1;
            }
        }
        let _ = &mut globals;
        // `prod-exec` (G1): the probe globals follow every EMITTER global, so no emitter
        // index moves; the table is open while the code section is emitted. A global a
        // later pass appends (#534 `crm::finalize`'s `__crm_sp`) lands after the probes:
        // `prod_exec::strip` closes the probe range at every global-index site.
        #[cfg(feature = "prod-exec")]
        crate::prod_exec::begin_module(next_global_idx);
        #[cfg(not(feature = "prod-exec"))]
        let _ = next_global_idx;

        // === Code Section === (BUILT here, before the global/export sections are
        // appended to the module, so an instrumented build can declare what the code
        // needed; the section ORDER in the binary is unchanged — the appends below fix it.)
        let mut code = CodeSection::new();
        if self.needs_strings {
            code.function(self.emit_alloc_function().encoder());
            #[cfg(feature = "prod-exec")]
            crate::prod_exec::profile_checkpoint("__alloc__");
        }
        if self.has_str {
            code.function(crate::str_view::str_finish_function(self.alloc_func_idx).encoder());
            #[cfg(feature = "prod-exec")]
            crate::prod_exec::profile_checkpoint("__strFinish__");
        }
        for info in &sorted_funcs {
            // Spine M3: an engine intrinsic stub's body is the intrinsic (`engine::stub_body`)
            if let Some(stub) = self.engine.as_ref().and(crate::engine::stub_of(&info.name)) {
                // V-A2-5d's paired control (test-faults only): the refusal stub on channel E instead of R
                #[cfg(feature = "test-faults")]
                if self.needs_errors {
                    let type_error = exception_code("TypeError").expect("a builtin exception code");
                    if let Some(f) = crate::engine::refuse_as_exc_body(
                        stub,
                        self.err_code_global_idx,
                        type_error,
                    ) {
                        self.err_ledger.borrow_mut().push(crate::err_ledger::Entry {
                            code: type_error,
                            prov: crate::err_ledger::RaiseProv::FaultStub,
                            func: info.name.clone(),
                        });
                        code.function(f.encoder());
                        continue;
                    }
                }
                code.function(
                    crate::engine::stub_body(stub, self.refuse_global_idx, self.none_global_idx)
                        .encoder(),
                );
                continue;
            }
            let stmt = &module.body[info.stmt_index];
            let func = self.emit_function(stmt, info);
            code.function(func.encoder());
            #[cfg(feature = "prod-exec")]
            crate::prod_exec::profile_checkpoint(&info.name);
        }
        // A.4 A4-R: the export wrappers, in the same order as their function-section entries
        for info in &wrapped {
            let func = self.emit_str_wrapper(info, self.func_indices[&info.name]);
            code.function(func.encoder());
            #[cfg(feature = "prod-exec")]
            crate::prod_exec::profile_checkpoint(&info.name);
        }
        // Tier 6: lambda function bodies.
        // Reset the per-emit lambda counter so emit_expr's Lambda case picks
        // the same indices as the collection pass.
        let lambdas_snapshot = self.lambdas.clone();
        for lam in &lambdas_snapshot {
            let func = self.emit_lambda_function(lam);
            code.function(func.encoder());
            #[cfg(feature = "prod-exec")]
            crate::prod_exec::profile_checkpoint(&lam.owner);
        }
        if let Some((fmod_idx, _, _)) = self.fdivmod_funcs {
            code.function(fdivmod::fmod_function().encoder());
            code.function(fdivmod::float_floor_div_function(fmod_idx).encoder());
            code.function(fdivmod::float_rem_function(fmod_idx).encoder());
        }
        // A.4 A4-O: a module that uses a string helper materialises the reserved `rep_bound` slot (its helper
        // indices follow it)
        if !self.str_helpers.borrow().is_empty() {
            assert!(
                self.engine.as_ref().is_none_or(|p| p.str_machinery()),
                "internal compiler error: a numeric engine module has no string helper"
            );
            self.rep_bound_used.set(true);
        }
        // G3 C8: the list-repeat bound helper, materialized only when a site called it.
        if self.rep_bound_used.get() {
            types.ty().function(
                vec![ValType::I64, ValType::I32, ValType::I32],
                vec![ValType::I64],
            );
            functions.function(rep_bound_type_idx);
            code.function(rep_bound_function(self.ovf_global_idx).encoder());
        }
        // A.4 A4-O: the string helpers, in first-use order (building one may register the helpers it calls)
        let mut next_type = rep_bound_type_idx + u32::from(self.rep_bound_used.get());
        {
            let mut k = 0;
            while k < self.str_helpers.borrow().len() {
                let h = self.str_helpers.borrow()[k];
                let body = self.str_helper_body(h);
                let (params, results) = h.sig();
                types.ty().function(params, results);
                functions.function(next_type);
                next_type += 1;
                code.function(body.encoder());
                k += 1;
            }
        }
        // Spine M3: the batch entry `__pyths_batch_<fn>`, the LAST function (no shipped index moves). A.4 A4-E: a
        // str plan's string helpers precede it (a numeric plan has none, so its index is M3's).
        let mut batch_idx: Option<u32> = None;
        if let Some(plan) = &self.engine {
            if let Some(&target_idx) = self.func_indices.get(&plan.target) {
                let used = u32::from(self.rep_bound_used.get());
                let n_helpers = self.str_helpers.borrow().len() as u32;
                types
                    .ty()
                    .function(vec![ValType::I32, ValType::I32], vec![ValType::I32]);
                functions.function(next_type);
                let layout = crate::engine::BatchLayout {
                    target_idx,
                    alloc_idx: self.alloc_func_idx,
                    heap_global: crate::status_globals::HEAP_GLOBAL,
                    err_code: self.err_code_global_idx,
                    has_err_code: self.needs_errors,
                    err_msg: self.err_msg_global_idx,
                    has_err_msg: self.needs_errors && self.needs_strings,
                    ovf: self.ovf_global_idx,
                    refuse: self.refuse_global_idx,
                    none_ret: self.none_global_idx,
                    str_finish: self.has_str.then_some(self.str_finish_idx),
                };
                // the batch entry is built through the emitter's ONE instruction sink (prod-exec probes reach it)
                code.function(crate::engine::batch_entry(plan, &layout).encoder());
                batch_idx = Some(self.rep_bound_func + used + n_helpers);
            }
        }
        // Section order: type, import, function, table, memory (then global, export, ...).
        wasm_module.section(&types);
        if let Some(imports) = &import_section {
            wasm_module.section(imports);
        }
        wasm_module.section(&functions);
        if let Some(tables) = &table_section {
            wasm_module.section(tables);
        }
        wasm_module.section(&memory);
        #[cfg(feature = "prod-exec")]
        crate::prod_exec::profile_checkpoint("__internal__");
        #[cfg(feature = "prod-exec")]
        let probe_table = crate::prod_exec::end_module();
        #[cfg(feature = "prod-exec")]
        if let Some(t) = &probe_table {
            for _ in 0..t.len() {
                globals.global(
                    GlobalType {
                        val_type: ValType::I32,
                        mutable: true,
                        shared: false,
                    },
                    &ConstExpr::i32_const(0),
                );
            }
        }
        wasm_module.section(&globals);

        // === Export Section ===
        let mut exports = ExportSection::new();
        for info in &sorted_funcs {
            // Spine M3: an engine module exports the target only when the plan says so (every lane plain);
            // the engine helpers and any other def of the kernel source are internal.
            if let Some(plan) = &self.engine {
                if !(plan.export_scalar && info.name == plan.target) {
                    continue;
                }
            }
            // A.4 A4-R: a str-signature function exports its WRAPPER (the name set is unchanged)
            let idx = self
                .str_wrappers
                .get(&info.name)
                .copied()
                .unwrap_or(self.func_indices[&info.name]);
            exports.export(&info.name, ExportKind::Func, idx);
        }
        if let (Some(plan), Some(idx)) = (&self.engine, batch_idx) {
            exports.export(&plan.batch_name, ExportKind::Func, idx);
        }
        exports.export("memory", ExportKind::Memory, 0);
        if self.needs_strings {
            exports.export("__alloc", ExportKind::Func, self.alloc_func_idx);
            // Export the bump pointer (global 0) so the JS glue can save it
            // before a call and restore it after — an arena/scope reset that
            // reclaims transient argument memory across repeated calls (B-034).
            exports.export("__heap_ptr", ExportKind::Global, 0);
        }
        if self.needs_errors {
            exports.export("__err_code", ExportKind::Global, self.err_code_global_idx);
            if self.needs_strings {
                exports.export("__err_msg", ExportKind::Global, self.err_msg_global_idx);
            }
        }
        // #358: exactness flag — the glue checks this after every call.
        exports.export("__ovf", ExportKind::Global, self.ovf_global_idx);
        if self.needs_refuse || self.engine.is_some() {
            exports.export(
                abi::REFUSE_GLOBAL_EXPORT,
                ExportKind::Global,
                self.refuse_global_idx,
            );
        }
        // M2.1: the ABI major, readable without parsing sections (`__wasm.__pyths_abi.value`).
        exports.export(abi::ABI_GLOBAL_EXPORT, ExportKind::Global, abi_global_idx);
        if let Some(g) = self.exc_notes_global_idx {
            exports.export(abi::EXC_NOTES_GLOBAL_EXPORT, ExportKind::Global, g);
        }
        // A.4 A4-R (test-faults only): the arm counters read by the reachability rule
        if let Some((a, w)) = self.str_arm_globals {
            exports.export("__a4_arm_ascii", ExportKind::Global, a);
            exports.export("__a4_arm_walk", ExportKind::Global, w);
            for low in str_ops::ARM_LOWERINGS {
                if let Some((a, w)) = self.str_arm_map.borrow().get(low).copied() {
                    exports.export(&format!("__a4_arm_ascii_{low}"), ExportKind::Global, a);
                    exports.export(&format!("__a4_arm_walk_{low}"), ExportKind::Global, w);
                }
            }
        }
        #[cfg(feature = "prod-exec")]
        if let Some(t) = &probe_table {
            for n in 0..t.len() {
                exports.export(
                    &crate::prod_exec::export_name(n),
                    ExportKind::Global,
                    t.base() + n as u32,
                );
            }
        }
        wasm_module.section(&exports);

        // === `pyths.abi` custom section (M2.1) — the runtime contract, from the ONE
        // source `abi.rs`: `{abi, list_layout, array_layout, compiler, history, exports}`
        // (spine 2.7a: one `exports` row per export above, from THIS analysis).
        // Placed right after the export section (custom sections are legal anywhere).
        // The pip runtime / browser shim / generated glue compare it at load.
        // #585: + the module's custom exception classes (code, name, CPython MRO), the ONE table every host
        // (pip server, the shims, the glue's `pyMro`) reads; absent for a module without one (byte-unchanged).
        let exc_rows = self.exception_rows();
        let no_uses = BTreeMap::new();
        let abi_json = match &self.engine {
            Some(plan) => abi::engine_section_json_with_exceptions(
                &abi::engine_rows(module, analysis, plan),
                &exc_rows,
            ),
            // (no rows -- the `abi_exceptions_dropped` control -- no uses: the field names only codes the rows carry)
            None => abi::with_exception_uses(
                abi::module_section_json(module, analysis, &exc_rows),
                if exc_rows.is_empty() {
                    &no_uses
                } else {
                    &self.exception_uses
                },
            ),
        };
        wasm_module.section(&CustomSection {
            name: abi::ABI_SECTION_NAME.into(),
            data: abi_json.as_bytes().into(),
        });
        // `prod-exec`: the probe map `N -> (file, line, col, arm)` travels in the module.
        #[cfg(feature = "prod-exec")]
        if let Some(t) = &probe_table {
            let json = t.section_json();
            wasm_module.section(&CustomSection {
                name: crate::prod_exec::SECTION_NAME.into(),
                data: json.as_bytes().into(),
            });
        }

        // === DataCount Section (required before Code when Data section exists) ===
        let has_data = !self.string_pool.is_empty();
        if has_data {
            wasm_module.section(&DataCountSection { count: 1 });
        }

        // === Element Section (Tier 6: closures) ===
        // Populate the funcref table with lambda function indices in order.
        if !self.lambdas.is_empty() {
            let mut elements = ElementSection::new();
            let func_indices: Vec<u32> = self.lambdas.iter().map(|l| l.func_idx).collect();
            elements.active(
                Some(0),
                &ConstExpr::i32_const(0),
                Elements::Functions(func_indices.into()),
            );
            wasm_module.section(&elements);
        }

        // === Code Section === (built above; appended here, in section order)
        wasm_module.section(&code);
        // #493a M3 (D5c(iii), C.18/C.22): the propagation gate over the cells just emitted.
        self.d5c_propagation_check(module, &sorted_funcs);

        // === Data Section ===
        if has_data {
            let mut data = DataSection::new();
            let offset = ConstExpr::i32_const(self.pool_base as i32);
            let data_bytes = self.build_data_section_bytes();
            data.active(0, &offset, data_bytes);
            wasm_module.section(&data);
        }

        #[cfg(feature = "prod-exec")]
        crate::prod_exec::profile_checkpoint("__module_post__");
        let bytes = wasm_module.finish();
        self.pending_check_at_sink(&bytes, batch_idx);
        // #565 round 2 (sweep5b B1): every `__err_code` write of the module, authorized by its OWN provenance, at the
        // codegen's module output (every build): a violation is a loud internal compiler error naming the site.
        #[cfg(not(feature = "prod-exec"))]
        if let Err(e) = crate::err_ledger::check(&bytes, &self.err_ledger.borrow(), module) {
            panic!("internal compiler error: [err-channel] {e}");
        }
        bytes
    }

    /// The pending-error check on the FINISHED module (`pending_check`), in every build: every user call is
    /// followed by the `__err_code` check, or its caller's role is in `UNCHECKED_CALLERS`. A violation is an
    /// internal compiler error naming the call, never an emitted module. Skipped only while a test-only switch
    /// that removes the check on purpose is on (`post_call_check_off` / `err_propagation_off`: both `false`
    /// constants in a release build), and in the test-only `prod-exec` build, whose probes sit between
    /// instructions (its strip-equality check proves its bytes equal the shipped module's).
    fn pending_check_at_sink(&self, bytes: &[u8], batch_idx: Option<u32>) {
        if !self.needs_errors || post_call_check_off() || err_propagation_off() {
            return;
        }
        if cfg!(feature = "prod-exec") {
            return;
        }
        let spec = self.pending_spec(batch_idx);
        #[cfg(test)]
        let override_list = PENDING_ALLOWED_OVERRIDE.with(|o| o.borrow().clone());
        #[cfg(not(test))]
        let override_list: Option<Vec<(&str, &str)>> = None;
        let allowed: &[(&str, &str)] = match &override_list {
            Some(l) => l,
            None => crate::pending_check::UNCHECKED_CALLERS,
        };
        if let Err(bad) = crate::pending_check::check_module(bytes, &spec, allowed) {
            panic!(
                "internal compiler error: a user call in the emitted WASM module is not followed by the \
                 pending-error check: {}",
                bad.join("; ")
            );
        }
    }

    /// The emitter's own index tables, as the sink check reads them.
    pub(crate) fn pending_spec(&self, batch_idx: Option<u32>) -> crate::pending_check::PendingSpec {
        let mut user_funcs: HashSet<u32> = self.func_indices.values().copied().collect();
        user_funcs.extend(self.str_wrappers.values().copied());
        user_funcs.extend(self.lambdas.iter().map(|l| l.func_idx));
        let mut roles = HashMap::new();
        if let Some(b) = batch_idx {
            roles.insert(b, "batch_entry");
        }
        crate::pending_check::PendingSpec {
            err_global: self.err_code_global_idx,
            user_funcs,
            roles,
        }
    }

    /// Emit the allocation of a closure struct `[i32 func_idx][i32 env_ptr]`
    /// for the lambda at `lambda_idx` (matching its position in `self.lambdas`).
    /// If the lambda has captures, also allocates the env tuple and stores
    /// captured values from the enclosing context.
    fn emit_closure_alloc(&self, lambda_idx: u32, ctx: &mut FuncContext, func: &mut Function) {
        let lam = &self.lambdas[lambda_idx as usize];
        let saved_temp = ctx.str_temps.first().copied().unwrap_or(0);

        // 1. If captures, allocate env tuple and fill it.
        let env_temp = ctx.str_temps.get(1).copied().unwrap_or(0);
        if lam.captures.is_empty() {
            func.instruction(&Instruction::I32Const(0));
            func.instruction(&Instruction::LocalSet(env_temp));
        } else {
            let env_size: u32 = lam.captures.iter().map(|c| c.ty.size_bytes()).sum();
            // Allocate env_size bytes
            func.instruction(&Instruction::I32Const(env_size as i32));
            func.instruction(&Instruction::Call(self.alloc_func_idx));
            func.instruction(&Instruction::LocalSet(env_temp));
            // Store each capture from enclosing ctx into env at its offset.
            for cap in &lam.captures {
                let (local_idx, _) = match ctx.get_local(&cap.name) {
                    Some(p) => p,
                    None => continue, // unresolved — leaves zero
                };
                func.instruction(&Instruction::LocalGet(env_temp));
                func.instruction(&Instruction::LocalGet(local_idx));
                match &cap.ty {
                    WasmType::I64 => {
                        func.instruction(&Instruction::I64Store(MemArg {
                            offset: cap.offset as u64,
                            align: 3,
                            memory_index: 0,
                        }));
                    }
                    WasmType::F64 => {
                        func.instruction(&Instruction::F64Store(MemArg {
                            offset: cap.offset as u64,
                            align: 3,
                            memory_index: 0,
                        }));
                    }
                    _ => {
                        func.instruction(&Instruction::I32Store(MemArg {
                            offset: cap.offset as u64,
                            align: 2,
                            memory_index: 0,
                        }));
                    }
                }
            }
        }

        // 2. Allocate 8-byte closure struct.
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::Call(self.alloc_func_idx));
        func.instruction(&Instruction::LocalSet(saved_temp));
        // Store func_idx at offset 0 (the table index — same as lambda_idx).
        func.instruction(&Instruction::LocalGet(saved_temp));
        func.instruction(&Instruction::I32Const(lambda_idx as i32));
        func.instruction(&Instruction::I32Store(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));
        // Store env_ptr at offset 4.
        func.instruction(&Instruction::LocalGet(saved_temp));
        func.instruction(&Instruction::LocalGet(env_temp));
        func.instruction(&Instruction::I32Store(MemArg {
            offset: 4,
            align: 2,
            memory_index: 0,
        }));
        // Push closure ptr.
        func.instruction(&Instruction::LocalGet(saved_temp));
    }

    /// Emit the WASM body for a synthesized lambda function.
    ///
    /// Calling convention: `(env_ptr: i32, ...user_params) -> ret`. `env_ptr`
    /// is local 0; user params start at local 1. If the lambda has captured
    /// variables, the body loads them from `env_ptr` at the recorded
    /// offsets. No-capture lambdas ignore env_ptr.
    fn emit_lambda_function(&self, lam: &LambdaInfo) -> Function {
        *self.cur_func.borrow_mut() = format!("<lambda {}>", lam.func_idx);
        *self.cur_owner.borrow_mut() = lam.owner.clone();
        let mut ctx = FuncContext {
            locals: HashMap::new(),
            next_local: 1, // local 0 reserved for env_ptr
            return_type: lam.return_type.clone(),
            block_depth: 0,
            loop_labels: Vec::new(),
            str_temps: Vec::new(),
            sub_scratch: Vec::new(),
            sub_scratch_i64: Vec::new(),
            sub_scratch_2d: Vec::new(),
            sub_depth: 0,
            str_saves: Vec::new(),
            str_depth: 0,
            try_frames: Vec::new(),
            err_legacy: false,
            captures: Vec::new(),
            ck_i64: Vec::new(),
            pw_i64: Vec::new(),
            ck_f64: Vec::new(),
            lg_tmp: [0; 3],
            ch_l: [0; 3],
            ch_r: [0; 3],
            lc_i32: [0; 5],
            lc_elem: [(0, 0); 3],
            store_pool: None,
            str_kernel: false,
            n_params: 0,
            str_lits: HashMap::new(),
            sv: Vec::new(),
            sv64: Vec::new(),
            np_reprs: HashMap::new(),
        };
        // env_ptr is implicit local 0. We don't add it to ctx.locals (so user
        // code can't accidentally reference it by name), but we do record
        // captures here so emit_expr Name(c) can find them.
        ctx.captures = lam.captures.clone();
        // User params become locals 1..n
        for (name, ty) in &lam.params {
            let idx = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(name.clone(), (idx, ty.clone()));
        }
        // Pre-allocate list-subscript scratch pairs (see
        // FuncContext::sub_scratch) — lambdas index lists too;
        // previously this path fell back to clobbering local 0
        // (env_ptr) via the unwrap_or(0) default. Sized from a static
        // pre-scan of the lambda body's subscript nesting (floor 4), so
        // nested reads always have their own pair. Depth is bounded by the
        // WASM_MAX_SUBSCRIPT_NESTING eligibility check.
        let sub_pairs = pyths_hir::max_subscript_depth(&lam.body).max(4);
        // Lambdas never take a 2-D array param, so no 2-D element-access scratch.
        let want_2d_scratch = false;
        for i in 0..sub_pairs {
            let l = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(tmp_name("subl", i), (l, WasmType::I32));
            let r = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(tmp_name("subi", i), (r, WasmType::I32));
            ctx.sub_scratch.push((l, r));
            // CVE-2026-15903 (F3/F4): i64 bounds-check pair for this depth.
            let bi = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(tmp_name("subn", i), (bi, WasmType::I64));
            let bl = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(tmp_name("subL", i), (bl, WasmType::I64));
            ctx.sub_scratch_i64.push((bi, bl));
            // M2b: 2-D array element-access scratch for this depth —
            // [arr, iidx, jidx, oob : i32] + [n0, l0, n1, l1 : i64]. Allocated
            // ONLY when the function has a 2-D array param (`want_2d_scratch`);
            // otherwise a zero dummy keeps the pool index in lockstep with
            // `sub_scratch` WITHOUT allocating any locals — so every non-2-D
            // function's local section is byte-identical to pre-M2b (the
            // forced-rebuild byte-identity gate). A non-2-D function never calls
            // `emit_array_2d_check`, so the dummy is never read.
            let mut slot2d = [0u32; 8];
            if want_2d_scratch {
                for (k, name, wt) in [
                    (0usize, "a2arr", WasmType::I32),
                    (1, "a2i", WasmType::I32),
                    (2, "a2j", WasmType::I32),
                    (3, "a2oob", WasmType::I32),
                    (4, "a2n0", WasmType::I64),
                    (5, "a2l0", WasmType::I64),
                    (6, "a2n1", WasmType::I64),
                    (7, "a2l1", WasmType::I64),
                ] {
                    let idx = ctx.next_local;
                    ctx.next_local += 1;
                    ctx.locals.insert(tmp_name(name, i), (idx, wt));
                    slot2d[k] = idx;
                }
            }
            ctx.sub_scratch_2d.push(slot2d);
        }
        // #358: overflow-check scratch (4 + 3 i64, 2 f64) — lambda bodies are
        // expressions and can contain checked int arithmetic too.
        for i in 0..4 {
            let idx = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(tmp_name("ck", i), (idx, WasmType::I64));
            ctx.ck_i64.push(idx);
        }
        for i in 0..3 {
            let idx = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(tmp_name("pw", i), (idx, WasmType::I64));
            ctx.pw_i64.push(idx);
        }
        for i in 0..2 {
            let idx = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(tmp_name("ckf", i), (idx, WasmType::F64));
            ctx.ck_f64.push(idx);
        }
        // Cluster-A value-semantics pools (and/or, chains, list comparison).
        ctx.alloc_cluster_a_pools();
        // Scratch non-interference — LAMBDA variant: local 0 is env_ptr, so no
        // scratch slot may alias it (the old `unwrap_or(0)` clobber bug class).
        debug_assert!(
            ctx.scratch_non_interference_violations(true).is_empty(),
            "WASM scratch interference in a lambda body: {:?}",
            ctx.scratch_non_interference_violations(true)
        );
        // Declare EXACTLY the locals allocated in `ctx` (params 1..n after
        // env_ptr), the way the function path does — the old hard-coded
        // `(8 i32, 7 i64, 2 f64)` layout under-declared the scratch pools
        // (opus r1/SF8: a Cluster-A slot beyond the declared count would be an
        // invalid module the moment a lambda body used `and`/`or`).
        let lambda_param_count = 1 + lam.params.len() as u32;
        debug_assert_eq!(
            ctx.next_local,
            lambda_param_count
                + ctx
                    .locals
                    .values()
                    .filter(|(i, _)| *i >= lambda_param_count)
                    .count() as u32,
            "every allocated lambda local must be declared"
        );
        let mut func = Function::new(local_declarations_from(&ctx, lambda_param_count));
        self.emit_expr(&lam.body, &mut ctx, &mut func);
        let body_ty = self.expr_type(&lam.body, &ctx);
        if let Some(ret_ty) = &lam.return_type {
            // #493a A2 (B.12): a lambda return is a binding site (Identity-or-Refuse).
            self.emit_bind(BindSite::LambdaReturn, &body_ty, ret_ty, &mut func);
        }
        func.instruction(&Instruction::End);
        func
    }

    /// Emit the __alloc bump-allocator function: THE heap allocator of every emitted module
    /// (see [`alloc_function`]).
    fn emit_alloc_function(&self) -> Function {
        alloc_function(self.ovf_global_idx)
    }
}

/// MUTANT `alloc_wrap` (#625 paired negative control): the pre-#625 allocator, byte for byte. An
/// i32 `__heap_ptr += size` that wraps past 2**32, a signed deficit test, the `memory.grow` result
/// dropped. Reachable only from a test build or a `test-faults` build.
fn alloc_function_wrapping() -> Function {
    {
        // __alloc(size: i32) -> i32
        // Local 0: size (param)
        // Local 1: result (saved old heap_ptr)
        // Local 2: deficit / pages scratch
        let mut func = Function::new(vec![(2, ValType::I32)]);

        // result = global.get __heap_ptr
        func.instruction(&Instruction::GlobalGet(0));
        func.instruction(&Instruction::LocalTee(1));

        // __heap_ptr = result + size
        func.instruction(&Instruction::LocalGet(0));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::GlobalSet(crate::status_globals::HEAP_GLOBAL));

        // deficit = __heap_ptr - memory.size * 65536  (bytes past the end)
        func.instruction(&Instruction::GlobalGet(0));
        func.instruction(&Instruction::MemorySize(0));
        func.instruction(&Instruction::I32Const(65536));
        func.instruction(&Instruction::I32Mul);
        func.instruction(&Instruction::I32Sub);
        func.instruction(&Instruction::LocalTee(2));
        // if deficit > 0: grow by ceil(deficit / 65536) pages (NOT just 1 — a
        // single alloc larger than 64 KiB, e.g. a 10k-element f64 list = 80 KiB,
        // needs ≥2 pages, otherwise the returned ptr is out of bounds: B-034).
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::I32GtS);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        func.instruction(&Instruction::LocalGet(2));
        func.instruction(&Instruction::I32Const(65535));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::I32Const(65536));
        func.instruction(&Instruction::I32DivU);
        func.instruction(&Instruction::MemoryGrow(0));
        func.instruction(&Instruction::Drop);
        func.instruction(&Instruction::End);

        // return result
        func.instruction(&Instruction::LocalGet(1));
        func.instruction(&Instruction::End);
        func
    }
}

impl WasmEmitter {
    /// Collect all string literals from eligible function bodies into the string pool.
    fn collect_string_literals(&mut self, module: &Module, analysis: &WasmAnalysis) {
        for info in analysis.eligible.values() {
            if let StmtKind::FuncDef { body, .. } = &module.body[info.stmt_index].kind {
                self.collect_strings_from_stmts(body);
            }
        }
    }

    fn collect_strings_from_stmts(&mut self, stmts: &[Stmt]) {
        // #497: every string / f-string literal part in every expression of
        // every same-scope statement (the exhaustive `walk` authority), in
        // source order (pool offsets are assigned in first-seen order).
        let mut lits: Vec<&str> = Vec::new();
        walk::walk_body_exprs(stmts, &mut |e| match &e.kind {
            ExprKind::StringLiteral(s) => lits.push(s),
            ExprKind::FString { parts } => {
                for part in parts {
                    if let FStringPart::Literal(s) = part {
                        lits.push(s);
                    }
                }
            }
            _ => {}
        });
        for l in lits {
            self.add_string_to_pool(l);
        }
    }

    fn add_string_to_pool(&mut self, s: &str) {
        if !self.string_dedup.contains_key(s) {
            // Reserve offset 0 in the data section as a sentinel meaning
            // "no string" — the first real string starts at offset 4.
            // This is necessary so __err_msg = 0 unambiguously means "no
            // message" (without this, the very first pooled string would
            // alias offset 0 and look identical to "unset").
            if self.data_section_size == 0 {
                self.data_section_size = 4;
            }
            let offset = self.pool_base + self.data_section_size;
            self.string_dedup.insert(s.to_string(), offset);
            self.string_pool.push((s.to_string(), offset));
            self.data_section_size += 4 + s.len() as u32;
        }
    }

    fn build_data_section_bytes(&self) -> Vec<u8> {
        let mut data = Vec::with_capacity(self.data_section_size as usize);
        // Reserve 4 leading zero bytes (offset 0) — the sentinel for "no string".
        if self.data_section_size > 0 {
            data.extend_from_slice(&[0u8; 4]);
        }
        for (s, _) in &self.string_pool {
            let bytes = s.as_bytes();
            data.extend_from_slice(&(bytes.len() as i32).to_le_bytes());
            data.extend_from_slice(bytes);
        }
        data
    }

    /// Emit a single WASM function.
    fn emit_function(&self, stmt: &Stmt, info: &WasmFuncInfo) -> Function {
        let body = match &stmt.kind {
            StmtKind::FuncDef { body, .. } => body,
            _ => unreachable!("Expected FuncDef"),
        };
        *self.cur_func.borrow_mut() = info.name.clone();
        *self.cur_owner.borrow_mut() = info.name.clone();

        // Set up context: params become locals 0..n-1
        let mut ctx = FuncContext {
            locals: HashMap::new(),
            next_local: 0,
            return_type: to_wasm_type(&info.return_type),
            block_depth: 0,
            loop_labels: Vec::new(),
            str_temps: Vec::new(),
            sub_scratch: Vec::new(),
            sub_scratch_i64: Vec::new(),
            sub_scratch_2d: Vec::new(),
            sub_depth: 0,
            str_saves: Vec::new(),
            str_depth: 0,
            try_frames: Vec::new(),
            err_legacy: false,
            captures: Vec::new(),
            ck_i64: Vec::new(),
            pw_i64: Vec::new(),
            ck_f64: Vec::new(),
            lg_tmp: [0; 3],
            ch_l: [0; 3],
            ch_r: [0; 3],
            lc_i32: [0; 5],
            lc_elem: [(0, 0); 3],
            store_pool: None,
            str_kernel: false,
            n_params: 0,
            str_lits: HashMap::new(),
            sv: Vec::new(),
            sv64: Vec::new(),
            np_reprs: HashMap::new(),
        };

        // #515 / #445: the err lowering of this function (the frozen arm deleted by #493b Mb1a: BASE for a frozen one).
        ctx.err_legacy = !self.err_propagates(&info.name);
        for (name, ty) in &info.params {
            let wt = to_wasm_type(ty).unwrap();
            let idx = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(name.clone(), (idx, wt));
        }
        // A.4 A4-R: a str kernel's hoisted literals (one local per distinct value literal, §4.3)
        ctx.str_kernel = info.str_kernel && self.has_str;
        ctx.n_params = info.params.len() as u32;
        if ctx.str_kernel {
            for (k, lit) in str_lower::value_literals(body).into_iter().enumerate() {
                let idx = ctx.next_local;
                ctx.next_local += 1;
                ctx.locals.insert(tmp_name("lit", k), (idx, WasmType::Ptr));
                ctx.str_lits.insert(lit, idx);
            }
        }

        // A.4 A4-O (build plan O-3): a str kernel's locals take the typed str checker's kinds
        if ctx.str_kernel {
            for (name, ty) in &info.str_locals {
                if !ctx.locals.contains_key(name) {
                    if let Some(wt) = to_wasm_type(ty) {
                        let idx = ctx.next_local;
                        ctx.next_local += 1;
                        ctx.locals.insert(name.clone(), (idx, wt));
                    }
                }
            }
        }

        // Pre-scan body for local variables
        let extra_locals = self.collect_locals(body, &ctx);
        for (name, wt) in &extra_locals {
            if !ctx.locals.contains_key(name) {
                let idx = ctx.next_local;
                ctx.next_local += 1;
                ctx.locals.insert(name.clone(), (idx, wt.clone()));
            }
        }
        // #493b: the element reprs of the locals (the fixpoint over the assignments; only an
        // array kernel can bind an element value)
        if self.array_kernels.contains(&info.name) {
            ctx.np_reprs = self.collect_np_reprs(info, body, &ctx);
        }

        // Pre-allocate list-subscript scratch pairs (depth-indexed; see
        // FuncContext::sub_scratch). WASM locals are declared in the function
        // header before the body is walked, so the pool must be sized up front
        // from a static pre-scan of the maximum subscript nesting. A floor of 8
        // preserves the historical allocation for shallow functions; deeper
        // nesting grows the pool exactly. Functions nesting past
        // WASM_MAX_SUBSCRIPT_NESTING were already rejected in
        // `pyths_hir::wasm_analysis::check_body`, so this count is bounded.
        let sub_pairs = pyths_hir::max_subscript_depth_in_stmts(body).max(8);
        // M2b: allocate the 2-D element-access scratch ONLY for a function that
        // takes a 2-D array param (the only way a 2-D access can occur). Every
        // other function allocates NO extra locals, so its emitted code is
        // byte-identical to pre-M2b (forced-rebuild byte-identity gate).
        let want_2d_scratch = info
            .params
            .iter()
            .any(|(_, t)| matches!(t, Type::Array(_, 2)));
        for i in 0..sub_pairs {
            let l = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(tmp_name("subl", i), (l, WasmType::I32));
            let r = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(tmp_name("subi", i), (r, WasmType::I32));
            ctx.sub_scratch.push((l, r));
            // CVE-2026-15903 (F3/F4): i64 bounds-check pair for this depth.
            let bi = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(tmp_name("subn", i), (bi, WasmType::I64));
            let bl = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(tmp_name("subL", i), (bl, WasmType::I64));
            ctx.sub_scratch_i64.push((bi, bl));
            // M2b: 2-D array element-access scratch for this depth —
            // [arr, iidx, jidx, oob : i32] + [n0, l0, n1, l1 : i64]. Allocated
            // ONLY when the function has a 2-D array param (`want_2d_scratch`);
            // otherwise a zero dummy keeps the pool index in lockstep with
            // `sub_scratch` WITHOUT allocating any locals — so every non-2-D
            // function's local section is byte-identical to pre-M2b (the
            // forced-rebuild byte-identity gate). A non-2-D function never calls
            // `emit_array_2d_check`, so the dummy is never read.
            let mut slot2d = [0u32; 8];
            if want_2d_scratch {
                for (k, name, wt) in [
                    (0usize, "a2arr", WasmType::I32),
                    (1, "a2i", WasmType::I32),
                    (2, "a2j", WasmType::I32),
                    (3, "a2oob", WasmType::I32),
                    (4, "a2n0", WasmType::I64),
                    (5, "a2l0", WasmType::I64),
                    (6, "a2n1", WasmType::I64),
                    (7, "a2l1", WasmType::I64),
                ] {
                    let idx = ctx.next_local;
                    ctx.next_local += 1;
                    ctx.locals.insert(tmp_name(name, i), (idx, wt));
                    slot2d[k] = idx;
                }
            }
            ctx.sub_scratch_2d.push(slot2d);
        }

        // #358: pre-allocate overflow-check scratch locals. Binary checked
        // ops use $ck0..3; the exact integer-pow loop uses $pw0..2 (it
        // calls the checked-mul sequence, which uses $ck, internally);
        // on-stack float mod/floordiv use $ckf0..1 (`tmp_name` keys).
        for i in 0..4 {
            let idx = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(tmp_name("ck", i), (idx, WasmType::I64));
            ctx.ck_i64.push(idx);
        }
        for i in 0..3 {
            let idx = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(tmp_name("pw", i), (idx, WasmType::I64));
            ctx.pw_i64.push(idx);
        }
        for i in 0..2 {
            let idx = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(tmp_name("ckf", i), (idx, WasmType::F64));
            ctx.ck_f64.push(idx);
        }
        // Cluster-A value-semantics pools (and/or, chains, list comparison).
        ctx.alloc_cluster_a_pools();
        // #515 r1: the ordered-store slots, only for a body that needs them.
        if store_pool_needed(body) {
            ctx.alloc_store_pool();
        }

        // Pre-allocate string temp locals if this module uses strings
        if self.needs_strings {
            // 8 operation temps
            for i in 0..8 {
                let name = tmp_name("t", i);
                let idx = ctx.next_local;
                ctx.next_local += 1;
                ctx.locals.insert(name, (idx, WasmType::I32));
                ctx.str_temps.push(idx);
            }
            // Save slots for nesting: one per `str_depth` level an emitter can
            // reach. Every emitter that bumps `str_depth` does so once per
            // expression level, so the body's maximum expression depth bounds it
            // (never fewer than the historical 4). Sized statically because
            // WASM locals are declared up front (fable r3: a per-depth slot must
            // always exist, or codegen would index past the pool).
            let mut max_depth = 0usize;
            walk::walk_stmts(body, &mut |s| {
                walk::for_each_stmt_expr(s, &mut |e| max_depth = max_depth.max(expr_depth(e)));
            });
            for i in 0..(max_depth + 1).max(4) {
                let name = tmp_name("sv", i);
                let idx = ctx.next_local;
                ctx.next_local += 1;
                ctx.locals.insert(name, (idx, WasmType::I32));
                ctx.str_saves.push(idx);
            }
            // A.4 A4-R: the view lowerings' per-depth scratch (str kernels only)
            if ctx.str_kernel {
                for d in 0..(2 * (max_depth + 1)).max(4) {
                    let mut a = [0u32; 12];
                    for (k, slot) in a.iter_mut().enumerate() {
                        let idx = ctx.next_local;
                        ctx.next_local += 1;
                        ctx.locals.insert(
                            tmp_name("st", format_args!("{d}_{k}")),
                            (idx, WasmType::I32),
                        );
                        *slot = idx;
                    }
                    let mut b = [0u32; 4];
                    for (k, slot) in b.iter_mut().enumerate() {
                        let idx = ctx.next_local;
                        ctx.next_local += 1;
                        ctx.locals.insert(
                            tmp_name("sl", format_args!("{d}_{k}")),
                            (idx, WasmType::I64),
                        );
                        *slot = idx;
                    }
                    ctx.sv.push(a);
                    ctx.sv64.push(b);
                }
                // the invocation's one-character view cache of the str iterations (`str_ops::emit_cp_view`): the
                // cache list, and its 128-bit "finished" set (zero at every call, as every WASM local)
                for (key, ty) in [
                    ("cpc", WasmType::I32),
                    ("cpl", WasmType::I64),
                    ("cph", WasmType::I64),
                ] {
                    let idx = ctx.next_local;
                    ctx.next_local += 1;
                    ctx.locals.insert(tmp_name("t", key), (idx, ty));
                }
            }
        }

        // Build function: declare extra locals (params are implicit)
        // Cluster-A TYPED admission (opus r2): refuse, with a reason, what the
        // lowering cannot represent — decided here because only here is every
        // operand's WASM type known (`expr_type` over params + pre-scanned locals).
        if let Err(reason) = self.cluster_a_typed_check(body, &ctx) {
            self.typed_rejections
                .borrow_mut()
                .push((info.name.clone(), reason));
        } else if self.engine.is_some() && !crate::engine::is_engine_helper(&info.name) {
            // Spine M3 (R-A3-12): the engine operation table's closed world over every user function
            if let Err(reason) = self.engine_ops_check(body, &ctx, &info.name) {
                self.typed_rejections
                    .borrow_mut()
                    .push((info.name.clone(), reason));
            }
        }

        let param_count = info.params.len() as u32;
        let local_declarations = local_declarations_from(&ctx, param_count);

        // Validate scratch non-interference now that every local (params,
        // pre-scanned body vars, and all scratch pools) is allocated — the
        // k14/env_ptr aliasing class cannot survive this. Holds by
        // construction; checked so a refactor cannot silently break it.
        debug_assert!(
            ctx.scratch_non_interference_violations(false).is_empty(),
            "WASM scratch interference in a function body: {:?}",
            ctx.scratch_non_interference_violations(false)
        );

        let mut func = Function::new(local_declarations);

        // M2b: KERNEL-SIDE array header guard — the ONE authority that closes the
        // mis-declared-shape class on EVERY path. A marshaller (the server
        // `ServerKernel.call`, whose caller DECLARES the param types) can lay a
        // buffer with a header `ndim` that differs from the ndim this kernel was
        // compiled for (e.g. a 1-D buffer + `Array[int32]` spelling handed to a
        // 2-D kernel): the kernel would then read shape1@12 = 0 / the wrong
        // shape0 and SILENTLY compute a no-op or a partial result. So each array
        // param's header ndim@4 is checked against the compiled-for ndim at
        // function entry and a mismatch TRAPS (`unreachable`): loud on the
        // server (WasmTrap) and rerouted to the exact JS twin on js+wasm —
        // never a silent wrong value. (The js+wasm glue derives ndim from the
        // compiled signature, so it can never mis-declare; this guard is the
        // belt-and-braces for every OTHER marshaller, present and future.)
        for (i, (_, ty)) in info.params.iter().enumerate() {
            if let Type::Array(_, ndim) = ty {
                func.instruction(&Instruction::LocalGet(i as u32));
                func.instruction(&Instruction::I32Load(MemArg {
                    offset: ARRAY_NDIM_OFFSET as u64,
                    align: 2,
                    memory_index: 0,
                }));
                func.instruction(&Instruction::I32Const(*ndim as i32));
                func.instruction(&Instruction::I32Ne);
                func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
                func.instruction(&Instruction::Unreachable);
                func.instruction(&Instruction::End);
            }
        }

        // A.4 A4-R §4.3: the literal finishes, once per invocation, at the function's entry
        if ctx.str_kernel {
            self.emit_literal_finishes(&mut ctx, &mut func);
        }

        // Emit body
        for s in body {
            self.emit_stmt(s, &mut ctx, &mut func);
        }

        // WASM requires functions to end with a value matching the return type.
        // If all code paths return explicitly, this is unreachable but still needed
        // for WASM validation. Emit a default value for typed functions.
        self.emit_sentinel_for(&ctx.return_type, &mut func);

        func.instruction(&Instruction::End);
        func
    }

    /// The typed rejections recorded by the last `emit_module` (drained by
    /// `codegen_wasm`).
    pub fn take_typed_rejections(&self) -> Vec<(String, String)> {
        std::mem::take(&mut *self.typed_rejections.borrow_mut())
    }

    /// v0.2.5 Cluster A — the TYPED admission pre-check (opus r2/NEW-1, NEW-2,
    /// NEW-7; replaces the syntactic pass that a list-valued subscript or a
    /// `for` target bypassed). Walks the body with `expr_type` and refuses:
    ///   * `and` / `or` whose operands have NO common WASM type
    ///     (`logic_join` = None: a list and a scalar) anywhere but a truth-
    ///     consuming position (if/while/assert/IfExp TEST, `not`, a nested
    ///     and/or in such a position) — Python yields the list or the scalar,
    ///     which no single WASM type carries; two lists of one element type
    ///     ARE representable (`xs or ys`) and stay admitted;
    ///   * a `return` whose value is a container while the declared return is
    ///     a scalar (`-> int: return xs` would surface the heap pointer);
    ///   * a store of an int/float value into a `list[bool]` element (the i32
    ///     slot would wrap `2**32` to 0).
    ///
    /// v0.2.5 Cluster A — the TYPED admission pre-check, rebuilt on #493a A2/D2 (M1). Walks the
    /// body and refuses, with a reason, every binding the lowering cannot make exact:
    ///   * every BINDING SITE (local / annotated / augmented store, list element, list-literal
    ///     element, tuple-unpack slot, `for` target, call argument, return) asks A2's `bind`:
    ///     Identity iff the value's repr IS the slot's repr, else Refuse (no Convert outcome);
    ///   * a `Mixed` value (a join of distinct number types) anywhere but a truth test (D1);
    ///   * the container rules BASE had (a container into a scalar slot and vice versa, `and`/`or`
    ///     of a list and a scalar in value position, a list-valued conditional).
    fn cluster_a_typed_check(&self, body: &[Stmt], ctx: &FuncContext) -> Result<(), String> {
        // #493b r2 (codex B3): an array kernel whose body return repr the module worklist could not
        // decide is refused first, by name (its callers read a repr that is not final otherwise).
        self.np_body_analysis_check()?;
        // #515 r4: the operator table, on BOTH lanes, after the lane's own check (so every
        // earlier, more specific refusal keeps its reason).
        self.cluster_a_typed_check_lane(body, ctx)?;
        self.op_table_check(body, ctx)
    }

    /// #493b r2 (codex B3): the function being checked (`cur_func`) is refused when the return-repr
    /// worklist (`compute_np_body_reprs`) left it unresolved, or ran past its bound (every kernel).
    fn np_body_analysis_check(&self) -> Result<(), String> {
        let name = self.cur_func.borrow().clone();
        if !self.array_kernels.contains(&name) {
            return Ok(());
        }
        if self.np_body_diverged.get() {
            return Err(format!(
                "[#493b return repr] the interprocedural return-representation analysis of this \
                 module's array kernels did not converge within its bound, so the repr of an \
                 internal call cannot be trusted; `{name}` (every array kernel of the module) stays \
                 on the CPython/JS path"
            ));
        }
        if let Some(why) = self.np_body_unresolved.borrow().get(&name) {
            return Err(why.clone());
        }
        Ok(())
    }

    fn cluster_a_typed_check_lane(&self, body: &[Stmt], ctx: &FuncContext) -> Result<(), String> {
        *self.raise_payload_unread.borrow_mut() = self.payload_unread_raises(body);
        for s in body {
            self.typed_check_stmt(s, ctx)?;
        }
        Ok(())
    }

    /// #515 r4: the operator-table gate of an operand pair, read by admission and by every
    /// emitter operator entry point (the ONE authority, `crate::opcells`).
    fn op_row(&self, site: OpSite, l: &WasmType, r: Option<&WasmType>) -> Result<(), String> {
        op_cell(site, Opnd::of(l), r.map(Opnd::of)).map(|_| ())
    }

    /// #515 r4 (emission): the same row at an emitter operator entry point. `Err` refuses the
    /// function (`refuse_at_emit`) BEFORE any operand is emitted. `OP_TABLE_EMIT_OFF` (control)
    /// skips it, so the primitives' own refuse arms answer instead.
    fn op_row_at_emit(
        &self,
        site: OpSite,
        l: &WasmType,
        r: Option<&WasmType>,
        func: &mut Function,
    ) -> bool {
        if op_table_emit_off() {
            return true;
        }
        match self.op_row(site, l, r) {
            Ok(()) => true,
            Err(reason) => {
                self.refuse_at_emit(reason, func);
                false
            }
        }
    }

    /// #515 r4: an operator PRIMITIVE (`emit_num_op_on_stack`, `emit_cmp_instr`, a unary arm)
    /// reached with an operator / type it has no instruction for. The table refuses every such pair
    /// at the entry point first; this arm exists so that no primitive has a fallback that emits
    /// nothing (which left the right operand as the result) or the operand unchanged.
    fn refuse_prim(&self, site: OpSite, l: &WasmType, r: Option<&WasmType>, func: &mut Function) {
        let row = crate::opcells::no_lowering_reason(site, Opnd::of(l), r.map(Opnd::of));
        self.refuse_at_emit(
            row.replacen("[515 op-table]", "[515 op-primitive]", 1),
            func,
        );
    }

    /// #515 r4 (admission): every operator expression of the function — each `BinOp`, `UnaryOp`,
    /// chained-compare link and `AugAssign`, at any depth of any same-scope statement — must have a
    /// row in the operator table for its operands' lowering types. A pair with no row (`~` of a
    /// float, `&` with a float operand, `@` of anything) is refused with the row's reason.
    fn op_table_check(&self, body: &[Stmt], ctx: &FuncContext) -> Result<(), String> {
        if op_table_admission_off() {
            return Ok(());
        }
        let mut err: Option<String> = None;
        walk::walk_stmts(body, &mut |s| {
            if err.is_some() {
                return;
            }
            if let StmtKind::AugAssign { target, op, value } = &s.kind {
                let (tt, vt) = (self.expr_type(target, ctx), self.expr_type(value, ctx));
                if let Err(r) = self.op_row(OpSite::Binary(aug_to_binop(*op)), &tt, Some(&vt)) {
                    err = Some(r);
                    return;
                }
            }
            walk::for_each_stmt_expr(s, &mut |e| {
                walk::walk_expr(e, &mut |x| {
                    if err.is_none() {
                        if let Err(r) = self.op_row_of_expr(x, ctx) {
                            err = Some(r);
                        }
                    }
                })
            });
        });
        err.map_or(Ok(()), Err)
    }

    /// The operator-table row of one expression node (no recursion: the walk visits every node).
    fn op_row_of_expr(&self, e: &Expr, ctx: &FuncContext) -> Result<(), String> {
        // A.4 A4-O plan O-9: `x is None` / `x is not None` on a str kind of a str kernel is the typed str
        // checker's form (`str_ops::str_is_none_form`), not a table row (the table cannot spell the `None` literal)
        if self.str_is_none_form(e, ctx) {
            return Ok(());
        }
        match &e.kind {
            ExprKind::BinOp { left, op, right } => self.op_row(
                OpSite::Binary(*op),
                &self.expr_type(left, ctx),
                Some(&self.expr_type(right, ctx)),
            ),
            ExprKind::UnaryOp { op, operand } => {
                self.op_row(OpSite::Unary(*op), &self.expr_type(operand, ctx), None)
            }
            ExprKind::Compare { left, comparisons } => {
                let mut prev = self.expr_type(left, ctx);
                for (op, e) in comparisons {
                    let next = self.expr_type(e, ctx);
                    self.op_row(OpSite::Binary(*op), &prev, Some(&next))?;
                    prev = next;
                }
                Ok(())
            }
            _ => Ok(()),
        }
    }

    /// The CONTAINER-PRESERVING static type of an expression (opus r3/NEW-r3-1):
    /// `expr_type` — the lowering's view — funnels `IfExpr` and `+` through
    /// `arithmetic_op_type`, which erases a list to `I64`. The typed check
    /// must see the container: a conditional expression whose arm is a list
    /// IS a list, `xs + ys` IS a list, `xs and ys` is the deciding list.
    /// Wherever this disagrees with `expr_type` the lowering has no
    /// representation for the value, and `typed_check_expr` refuses the
    /// function (the universal rule). #493a A1.4 (M1): only the CONTAINER arms live here;
    /// every numeric answer is the ONE engine's (`expr_type` → `repr_of`).
    fn static_value_type(&self, e: &Expr, ctx: &FuncContext) -> WasmType {
        match &e.kind {
            ExprKind::IfExpr {
                body, else_body, ..
            } => {
                let (b, o) = (
                    self.static_value_type(body, ctx),
                    self.static_value_type(else_body, ctx),
                );
                if b.is_any_ptr() {
                    b
                } else if o.is_any_ptr() {
                    o
                } else {
                    self.expr_type(e, ctx)
                }
            }
            ExprKind::BinOp {
                left,
                op: BinOp::And | BinOp::Or,
                right,
            } => {
                let (l, r) = (
                    self.static_value_type(left, ctx),
                    self.static_value_type(right, ctx),
                );
                if l.is_any_ptr() || r.is_any_ptr() {
                    logic_result_type(&l, &r)
                } else {
                    self.expr_type(e, ctx)
                }
            }
            ExprKind::BinOp { left, right, .. } => {
                let (l, r) = (
                    self.static_value_type(left, ctx),
                    self.static_value_type(right, ctx),
                );
                if l.is_any_ptr() {
                    l
                } else if r.is_any_ptr() {
                    r
                } else {
                    self.expr_type(e, ctx)
                }
            }
            _ => self.expr_type(e, ctx),
        }
    }

    /// #493a A2: bind the value of `v` into a slot of WASM type `slot` at `site`.
    fn bind_value(
        &self,
        site: BindSite,
        v: &Expr,
        slot: &WasmType,
        ctx: &FuncContext,
    ) -> Result<(), String> {
        self.bind_value_repr(site, v, NumRepr::of_wasm_type(slot), slot, ctx)
    }

    /// `bind_value` with the slot's REPR given (#493b: a local slot holding an element repr).
    fn bind_value_repr(
        &self,
        site: BindSite,
        v: &Expr,
        slot_repr: NumRepr,
        slot: &WasmType,
        ctx: &FuncContext,
    ) -> Result<(), String> {
        // A.4 A4-O: a str-owned value binds by its str-lowering type (the numeric engine does not type it)
        if ctx.str_kernel {
            // a `str | None` slot takes a view, a `str | None` value or the `None` literal (R-A4-7)
            if *slot == WasmType::OptStr {
                let ok = matches!(v.kind, ExprKind::NoneLiteral)
                    || matches!(
                        self.str_type_of(v, ctx),
                        Some(WasmType::Ptr | WasmType::OptStr)
                    );
                if ok {
                    return Ok(());
                }
            }
            if let Some(t) = self.str_type_of(v, ctx) {
                return self.bind_types(site, NumRepr::of_wasm_type(&t), &t, slot);
            }
        }
        let from = self.repr_of(v, &CtxEnv { ctx });
        let from_ty = self.static_value_type(v, ctx);
        self.bind_types_repr(site, from, &from_ty, slot_repr, slot)
    }

    /// #493a A2 over a (repr, static type) pair. Two containers bind iff their static types
    /// are EQUAL (the BASE container rule: a `list[int]` is not a `list[float]`); a container
    /// and a number never bind; numbers ask `bind`.
    fn bind_types(
        &self,
        site: BindSite,
        from: NumRepr,
        from_ty: &WasmType,
        slot: &WasmType,
    ) -> Result<(), String> {
        self.bind_types_repr(site, from, from_ty, NumRepr::of_wasm_type(slot), slot)
    }

    fn bind_types_repr(
        &self,
        site: BindSite,
        from: NumRepr,
        from_ty: &WasmType,
        slot_repr: NumRepr,
        slot: &WasmType,
    ) -> Result<(), String> {
        if from_ty.is_any_ptr() || slot.is_any_ptr() {
            // A.4 R-A4-7: a finished view IS a `str | None` value (`OptStrView::some`)
            if from_ty == slot || (*from_ty == WasmType::Ptr && *slot == WasmType::OptStr) {
                return Ok(());
            }
            if numrepr_np::mutant_xfer_any_array()
                && matches!(from_ty, WasmType::PtrArray { .. })
                && matches!(slot, WasmType::PtrArray { .. })
            {
                return Ok(()); // NC-B54
            }
            return Err(format!(
                "[A2 bind:{site:?}] storing a {:?} value into {} of type {:?} is not supported on \
                 the WASM fast path (the slot cannot represent the value: a raw pointer, or a \
                 container of another element type); function stays on the CPython/JS path",
                from_ty,
                site.what(),
                slot
            ));
        }
        match bind(site, from, slot_repr) {
            Bind::Refuse(reason) => Err(reason),
            Bind::Identity | Bind::MutantConvert | Bind::MutantTruthiness => Ok(()),
        }
    }

    /// The store rule at an assignment TARGET (A2): a list element slot, a local variable slot
    /// (the type `collect_locals` gave the name), or each name of a tuple-unpack target.
    /// #515 r1: THE admission authority for store-target SHAPES — exactly the arms of
    /// `emit_store` / `emit_subscript_store` / `emit_aug_subscript` (which refuse at emit time
    /// what this misses; a frozen function's own typed check is the BASE copy). A shape with no
    /// lowering was a silent no-op store (`_ => {}`); it now keeps the function off the WASM path.
    fn store_target_lowered(
        &self,
        t: &Expr,
        allow_tuple: bool,
        ctx: &FuncContext,
    ) -> Result<(), String> {
        let refuse = |what: String| -> Result<(), String> {
            Err(format!(
                "assignment to {what} is not lowered on the WASM fast path (function stays on the CPython/JS path)"
            ))
        };
        match &t.kind {
            ExprKind::Name(_) => Ok(()),
            ExprKind::Subscript {
                value,
                index,
                optional,
            } => {
                if *optional {
                    return refuse("an optional subscript".into());
                }
                if self.array_2d_index(value, index, ctx).is_some() {
                    return Ok(());
                }
                match self.expr_type(value, ctx) {
                    WasmType::PtrList(_) | WasmType::PtrArray { .. } => Ok(()),
                    WasmType::PtrDict(_, _) if self.needs_dicts => Ok(()),
                    other => refuse(format!("a subscript of a {other:?} value")),
                }
            }
            ExprKind::Tuple(elts) if allow_tuple => {
                for e in elts {
                    match &e.kind {
                        ExprKind::Name(_) | ExprKind::Subscript { .. } => {
                            self.store_target_lowered(e, false, ctx)?
                        }
                        _ => {
                            return refuse(format!(
                                "a {} inside an unpacking target",
                                expr_kind_name(e)
                            ))
                        }
                    }
                }
                Ok(())
            }
            _ => refuse(format!("a {} target", expr_kind_name(t))),
        }
    }

    fn typed_check_store(
        &self,
        target: &Expr,
        value: &Expr,
        site: BindSite,
        ctx: &FuncContext,
    ) -> Result<(), String> {
        match &target.kind {
            ExprKind::Subscript { value: base, .. } => {
                match self.static_value_type(base, ctx) {
                    // B.6 (also `xs[i] op= v`, whose result binds into the same element slot)
                    WasmType::PtrList(elem) => {
                        self.bind_value(BindSite::ListElem, value, &elem, ctx)
                    }
                    // #493b Mb1a (requirements §3 D6 "Stores"): the element store cell of the
                    // value's repr into the dtype (`np_store`); a container is refused.
                    WasmType::PtrArray { dtype, .. } => {
                        if self.static_value_type(value, ctx).is_any_ptr() {
                            return Err("storing a container into an array element slot is not \
                                        supported on the WASM fast path (function stays JS)"
                                .into());
                        }
                        let from = self.repr_of(value, &CtxEnv { ctx });
                        if from == NumRepr::Mixed {
                            return Err(
                                "[A2 Mixed] a mixed-type value into an array element slot is not \
                                        supported on the WASM fast path; function stays on the \
                                        CPython/JS path"
                                    .into(),
                            );
                        }
                        numrepr_np::np_store(numrepr::Dt::of_array_dtype(dtype), from)
                    }
                    _ => Ok(()),
                }
            }
            ExprKind::Name(n) => match ctx.get_local(n) {
                Some((_, slot)) => {
                    // #493b: the slot's repr is the pre-scan JOIN (an element repr for a local
                    // bound to an element value), not its compute type's
                    let slot_repr = self.local_slot_repr(n, &slot, ctx)?;
                    self.bind_value_repr(site, value, slot_repr, &slot, ctx)
                        .map_err(|e| format!("{e} [local `{n}`]"))
                }
                None => Ok(()),
            },
            ExprKind::Tuple(elts) => {
                // B.8: each name binds the tuple's element of the same position.
                let vt = self.static_value_type(value, ctx);
                let elt_types = match &vt {
                    WasmType::PtrTuple(ts) if ts.len() == elts.len() => ts.clone(),
                    _ => {
                        return Err(format!(
                            "[A2 bind:TupleElem] unpacking a {:?} value into {} names is not \
                             supported on the WASM fast path (no per-element representation); \
                             function stays on the CPython/JS path",
                            vt,
                            elts.len()
                        ))
                    }
                };
                for (e, ety) in elts.iter().zip(elt_types.iter()) {
                    if let ExprKind::Name(n) = &e.kind {
                        if let Some((_, slot)) = ctx.get_local(n) {
                            self.bind_types(
                                BindSite::TupleElem,
                                NumRepr::of_wasm_type(ety),
                                ety,
                                &slot,
                            )
                            .map_err(|er| format!("{er} [local `{n}`]"))?;
                        }
                    }
                }
                Ok(())
            }
            _ => Ok(()),
        }
    }

    /// A2 at a `for` target: the loop variable's slot must hold the iterated element's repr
    /// exactly (`x = 0.0; for x in range(n)` would store an int into a float slot).
    fn typed_check_for_target(
        &self,
        target: &Expr,
        iter: &Expr,
        ctx: &FuncContext,
    ) -> Result<(), String> {
        let ExprKind::Name(n) = &target.kind else {
            return Ok(());
        };
        let Some((_, slot)) = ctx.get_local(n) else {
            return Ok(());
        };
        let is_range = matches!(&iter.kind, ExprKind::Call { func, .. }
            if matches!(&func.kind, ExprKind::Name(r) if r == "range")
                && !self.user_def_names.contains("range")
                && ctx.get_local("range").is_none());
        let elem = if is_range {
            WasmType::I64
        } else {
            match self.static_value_type(iter, ctx) {
                WasmType::PtrList(inner) => (*inner).clone(),
                _ => return Ok(()),
            }
        };
        // #493b r2 (codex B1): the target's slot holds the pre-scan JOIN, the `for` binding included
        // (`i = a[0]; for i in range(..)` is `Np(uint8) ⊔ Int`, refused here, never the element tag
        // kept past a Python-int rebinding)
        let slot_repr = if numrepr_np::mutant_join_omits_entry_and_loop() {
            // the pre-r2 check: physical types only (the paired control restores both halves)
            NumRepr::of_wasm_type(&slot)
        } else {
            self.local_slot_repr(n, &slot, ctx)?
        };
        self.bind_types_repr(
            BindSite::Local,
            NumRepr::of_wasm_type(&elem),
            &elem,
            slot_repr,
            &slot,
        )
        .map_err(|e| format!("{e} [`for` target `{n}`]"))
    }

    /// #493b r2 (codex B1): the repr of local `n`'s slot at a binding site: the pre-scan JOIN of
    /// every binding of the name (`collect_np_reprs`, over THE binding authority), else its compute
    /// type's. A `Mixed` join that holds an element repr is refused HERE, at the first binding site
    /// the typed check reaches: a NumPy element and a Python scalar (the parameter's entry value, a
    /// `for` target, another assignment, a `with`/`except`/walrus binding) meet in one name, so no
    /// single set of cells is exact for every path through the function.
    fn local_slot_repr(
        &self,
        n: &str,
        slot: &WasmType,
        ctx: &FuncContext,
    ) -> Result<NumRepr, String> {
        match ctx.np_reprs.get(n).copied() {
            Some(NumRepr::Mixed) => Err(join_refusal(n)),
            Some(r) => Ok(r),
            None => Ok(NumRepr::of_wasm_type(slot)),
        }
    }

    /// #493b r2 (codex B1): the first `Name` in `expr` whose pre-scan join is `Mixed` -- a local a
    /// NumPy element and a Python scalar both reach. Checked at every typed-check site BEFORE the
    /// cell / Mixed rules, so the refusal names the local and the join (the cause), not the cell
    /// that happened to read it (`n += a[0]` reads `n` before it stores it).
    fn mixed_join_local(&self, expr: &Expr, ctx: &FuncContext) -> Option<String> {
        let mut hit: Option<String> = None;
        walk::walk_expr(expr, &mut |e| {
            if hit.is_none() {
                if let ExprKind::Name(n) = &e.kind {
                    if ctx.np_reprs.get(n) == Some(&NumRepr::Mixed) {
                        hit = Some(n.clone());
                    }
                }
            }
        });
        hit
    }

    /// #493a M3: the D5c(iii) propagation gate (plan 4.4; requirements D5c, C.18, C.22). Neither
    /// spine A.5 (native Wasm EH) nor the PLAN_445 root fix is on `main`, so a #493-NEW raise
    /// site (every division-family cell, `DivCell::is_493_new`) must never let an observable
    /// continuation run past it. `emit_raise_code` returns the sentinel at try-depth 0, but
    /// nothing checks `__err_code` after a call outside a `try`, and inside a `try` body the
    /// site only sets the code until the statement's dispatch. So, for every NON-frozen
    /// function (a frozen one has no #493-NEW cell and cannot call into one: Z.2):
    ///
    /// * (R1) a division-family cell inside a `try` body refuses the function;
    /// * (R2) a call to a function whose TRANSITIVE tag set holds a #493-NEW cell (the module
    ///   fixpoint: the functions with a cell site, closed over "calls a tagged function") is
    ///   admitted only as the WHOLE value of a `return` outside every `try` body
    ///   (`return g(...)`): nothing of the caller runs after `g` returned its sentinel with the
    ///   code set, so `f → g → h` with the float `/` in `h` is caught at `f`.
    ///
    /// Refused functions run on the exact fallback (CPython / the JS twin). The
    /// pre-existing subscript-OOB callee hole stays #515's (D5c decision (a)).
    fn d5c_propagation_check(&self, module: &Module, funcs: &[&WasmFuncInfo]) {
        // #515 / #445 (requirements D5c option (ii)): a function lowered with the PLAN_445 root
        // fix stops at every raise site and propagates after every user call, so its raising
        // cells and its calls into raising callees need no refusal. The gate stays the fallback
        // for any function that does NOT propagate (`err_propagates` false: the BASE lowering).
        let propagates: HashSet<&str> = funcs
            .iter()
            .filter(|i| self.err_propagates(&i.name))
            .map(|i| i.name.as_str())
            .collect();
        let sites = self.raise_cell_sites.borrow();
        let site_in_try: HashSet<&str> = sites
            .iter()
            .filter(|(_, in_try)| *in_try)
            .map(|(f, _)| f.as_str())
            .collect();
        let mut tagged: HashSet<String> = sites.iter().map(|(f, _)| f.clone()).collect();
        let calls: Vec<(&WasmFuncInfo, Vec<(String, bool)>)> = funcs
            .iter()
            .map(|i| {
                let body: &[Stmt] = match &module.body[i.stmt_index].kind {
                    StmtKind::FuncDef { body, .. } => body,
                    _ => &[],
                };
                (*i, d5c_user_calls(body, &self.func_info))
            })
            .collect();
        loop {
            let mut changed = false;
            for (info, cs) in &calls {
                if !tagged.contains(&info.name) && cs.iter().any(|(c, _)| tagged.contains(c)) {
                    tagged.insert(info.name.clone());
                    changed = true;
                }
            }
            if !changed {
                break;
            }
        }
        for (info, cs) in &calls {
            if propagates.contains(info.name.as_str()) {
                continue;
            }
            let reason = if site_in_try.contains(info.name.as_str()) {
                Some(
                    "[D5c(iii) → #445] a raising cell (a division, `int(float)`, `math.floor`/`ceil` or a \
                     shift) inside a try body is not supported on the WASM fast path until native \
                     exception propagation lands (its error would only be dispatched after the rest of \
                     the statement ran); function stays on the CPython/JS path"
                        .to_string(),
                )
            } else {
                cs.iter()
                    .find(|(c, tail)| tagged.contains(c) && !tail)
                    .map(|(c, _)| {
                        format!(
                            "[D5c(iii) → #445] calls `{c}`, which may raise through a raising cell (a \
                             division, `int(float)`, `math.floor`/`ceil` or a shift reached through it), \
                             where the caller would keep running after the raise (only `return {c}(...)` \
                             outside a try is admitted until native exception propagation lands); function \
                             stays on the CPython/JS path"
                        )
                    })
            };
            if let Some(r) = reason {
                if !d5c_gate_off() {
                    self.typed_rejections
                        .borrow_mut()
                        .push((info.name.clone(), r));
                }
            }
        }
    }

    /// #515 / #445: THE authority for a function's err lowering. `true` = the PLAN_445 root fix
    /// (stop at the raise site, propagate after every user call); `false` = the BASE lowering,
    /// forced only by the `ERR_PROPAGATION_OFF` control (#493b Mb1a: an array kernel propagates
    /// like every other function). Read by the emitter (`FuncContext::err_legacy`) and by the
    /// D5c(iii) gate, so the two cannot disagree.
    fn err_propagates(&self, _name: &str) -> bool {
        !err_propagation_off()
    }

    /// #493a A3 (M3, C.3; W15): a list comparison whose element types are Int and Float has no
    /// exact lowering in the list-compare loop (it compares the pair in f64, so `[2**53+1] ==
    /// [2.0**53]` would be True); it is Refuse. Every other element pairing is exact.
    fn a3_list_compare_cell(&self, l: &Expr, r: &Expr, ctx: &FuncContext) -> Result<(), String> {
        if let (WasmType::PtrList(a), WasmType::PtrList(b)) = (
            self.static_value_type(l, ctx),
            self.static_value_type(r, ctx),
        ) {
            if matches!(
                (a.as_ref(), b.as_ref()),
                (WasmType::I64, WasmType::F64) | (WasmType::F64, WasmType::I64)
            ) {
                return Err(
                    "[A3 C.3] comparing a list of ints with a list of floats is not supported on the WASM \
                     fast path (the element compare would round the int to a float; CPython compares \
                     exactly); function stays on the CPython/JS path"
                        .into(),
                );
            }
        }
        Ok(())
    }

    fn typed_check_stmt(&self, stmt: &Stmt, ctx: &FuncContext) -> Result<(), String> {
        let body_of = |b: &[Stmt], ctx: &FuncContext| -> Result<(), String> {
            for s in b {
                self.typed_check_stmt(s, ctx)?;
            }
            Ok(())
        };
        match &stmt.kind {
            StmtKind::Assign { targets, value }
                if ctx.str_kernel
                    && targets.len() == 1
                    && (matches!(targets[0].kind, ExprKind::Tuple(_))
                        || str_ops::is_str_kind(&self.expr_type(&targets[0], ctx))) =>
            {
                self.typed_check_expr(value, false, ctx)
            }
            StmtKind::Assign { targets, value } => {
                // the value first: a `Mixed` value is refused as such (D1), not as a slot mismatch
                self.typed_check_expr(value, false, ctx)?;
                for t in targets {
                    self.store_target_lowered(t, true, ctx)?; // #515 r1
                    self.typed_check_expr(t, false, ctx)?;
                    self.typed_check_store(t, value, BindSite::Local, ctx)?;
                }
                Ok(())
            }
            // A.4 A4-O: `name += str` of a str local (the typed str checker admitted exactly this form)
            StmtKind::AugAssign {
                target,
                op: AugAssignOp::Add,
                value,
            } if ctx.str_kernel
                && matches!(&target.kind, ExprKind::Name(n)
                    if matches!(ctx.get_local(n), Some((_, WasmType::Ptr)))) =>
            {
                self.typed_check_expr(value, false, ctx)
            }
            StmtKind::AugAssign { target, op, value } => {
                self.store_target_lowered(target, false, ctx)?; // #515 r1
                self.typed_check_expr(target, false, ctx)?;
                // `t op= v` stores the op's result type into the target slot (a list
                // element or a local): the same rule, same authority. `/` is a float.
                let tt = self.static_value_type(target, ctx);
                let vt = self.static_value_type(value, ctx);
                // #488: an augmented assignment whose target OR operand is a
                // container (list / array / tuple / str / dict / closure) has NO
                // lowering: `emit_aug_op` runs the scalar numeric op on the two i32
                // POINTERS. CPython's `xs += ys` extends the list IN PLACE (visible
                // through every alias, incl. the caller's argument), `xs *= n`
                // repeats it in place, and every other op raises TypeError — the
                // WASM path instead produced a silent wrong value (`len(xs)` after
                // `xs += ys` read a bogus header) or a trap. Refuse EVERY op on
                // EVERY target kind (Name, Subscript) with a container on either
                // side, so the function stays on the faithful JS/CPython path.
                if tt.is_any_ptr() || vt.is_any_ptr() {
                    return Err(format!(
                        "augmented assignment ({:?}) on a container value (target {:?}, operand {:?}) is \
                         not supported on the WASM fast path (Python mutates the list in place or raises \
                         TypeError; the WASM lowering is numeric-only); function stays JS",
                        op, tt, vt
                    ));
                }
                // #488 sibling: an augmented assignment to a Name that is NOT a
                // declared local/param has no slot — `emit_stmt` silently DROPPED the
                // statement (CPython raises UnboundLocalError / NameError there).
                if let ExprKind::Name(n) = &target.kind {
                    if ctx.get_local(n).is_none() {
                        return Err(format!(
                            "augmented assignment to `{n}`, which is never assigned in this function, is not \
                             supported on the WASM fast path (CPython raises UnboundLocalError; the WASM \
                             lowering would drop the statement); function stays JS"
                        ));
                    }
                }
                // #493a A2 (B.5): A1/A3 compute the result repr of `t op v`; A2 binds it
                // into the target's slot (Identity-or-Refuse; `s = 0; s += 1.5` refuses).
                let result = Expr::new(
                    ExprKind::BinOp {
                        left: Box::new(target.clone()),
                        op: aug_to_binop(*op),
                        right: Box::new(value.clone()),
                    },
                    stmt.span,
                );
                self.typed_check_expr(&result, false, ctx)?;
                self.typed_check_store(target, &result, BindSite::AugLocal, ctx)?;
                self.typed_check_expr(value, false, ctx)
            }
            StmtKind::AnnAssign { target, value, .. } => {
                if value.is_none() && !matches!(target.kind, ExprKind::Name(_)) {
                    // #515 r1: CPython evaluates the container / index of a bare `t[i]: T`.
                    return Err("an annotation-only statement on a non-name target is not lowered on the WASM fast path (function stays on the CPython/JS path)"
                        .into());
                }
                self.store_target_lowered(target, false, ctx)?; // #515 r1
                self.typed_check_expr(target, false, ctx)?;
                match value {
                    Some(v) => {
                        // A1: the annotation is not the value's repr; A2 refuses a mismatch
                        // with the local's slot (W9 `x: float = a`).
                        self.typed_check_expr(v, false, ctx)?;
                        self.typed_check_store(target, v, BindSite::AnnLocal, ctx)
                    }
                    None => Ok(()),
                }
            }
            StmtKind::Return(Some(v)) => {
                self.typed_check_expr(v, false, ctx)?;
                if ctx.return_type.is_none() {
                    return Err("a `-> None` function returning a value is not supported on the WASM fast \
                                path (the value would be dropped where CPython returns it; function stays JS)"
                        .into());
                }
                let vt = self.static_value_type(v, ctx);
                if vt.is_any_ptr()
                    && matches!(
                        ctx.return_type,
                        Some(WasmType::I64 | WasmType::F64 | WasmType::I32)
                    )
                {
                    return Err(
                        "returns a list/container value under a scalar return type (the heap \
                                pointer would surface as the value); function stays JS"
                            .into(),
                    );
                }
                // #493a D2 (B.1): the RETURN slot is Identity-or-Refuse — `return v` with
                // `repr_of(v) != annotated` is refused, never coerced (W3, W4, W22–W24, W33).
                if let Some(rt) = &ctx.return_type {
                    self.bind_value(BindSite::HostReturn, v, rt, ctx)?;
                }
                Ok(())
            }
            StmtKind::Expr(v) => self.typed_check_expr(v, false, ctx),
            StmtKind::Raise(Some(v), _) => {
                // #585 round 2: the admitted forms ARE the error channel's exact set. The channel carries the
                // class code and at most one pooled str literal (`emit_raise` -> `__err_msg`), and every host
                // builds `X()` / `X(msg)` from them (`Objects/exceptions.c:BaseException_new` keeps the whole
                // positional tuple as `args`; `BaseException_str` prints it by arity). Any other argument form
                // would surface as the class with different `args`, so it is refused, keyed, and the function
                // stays on CPython / JS (which raise CPython's own exception). A user class's `raise E()` is
                // admitted (round 6): `Python/ceval.c:do_raise` makes the same fresh `E` instance with `args == ()`
                // for `raise E` and `raise E()` whenever constructing `E` is `BaseException`'s own (metaclass
                // `type`, `tp_new` / `tp_init` resolved in a builtin by `_PyType_Lookup`), and that is decided at
                // the sink: the bound host checks the raised row's model before it decodes (a failed check runs
                // CPython's own function), a host without the namespace decodes only a row the module text fixes.
                if let ExprKind::Call {
                    func: callee,
                    args,
                    kwargs,
                    ..
                } = &v.kind
                {
                    let class = match &callee.kind {
                        ExprKind::Name(n) => n.as_str(),
                        _ => "<expression>",
                    };
                    let form = if !kwargs.is_empty() {
                        Some("a keyword argument")
                    } else if args.iter().any(|a| matches!(a.kind, ExprKind::Starred(_))) {
                        Some("a starred argument")
                    } else if args.len() > 1 {
                        Some("more than one argument")
                    } else if args.len() == 1 && !matches!(args[0].kind, ExprKind::StringLiteral(_))
                    {
                        Some("an argument that is not a str literal")
                    } else {
                        None
                    };
                    // #585 round 11: main's path where the payload cannot be observed: main's argument forms (a literal
                    // or a name: `LOAD_CONST` / `LOAD_FAST` cannot raise) on a raise caught in this function with the
                    // caught object never read ([`WasmEmitter::payload_unread_raises`]). `emit_handler_match`
                    // dispatches on the class code alone, so the `args` the channel does not carry are dead there.
                    let mains_args = kwargs.is_empty()
                        && args.iter().all(|a| {
                            matches!(
                                &a.kind,
                                ExprKind::StringLiteral(_)
                                    | ExprKind::IntLiteral(_)
                                    | ExprKind::FloatLiteral(_)
                                    | ExprKind::BoolLiteral(_)
                                    | ExprKind::Name(_)
                            )
                        });
                    let form = form.filter(|_| {
                        !(mains_args
                            && self
                                .raise_payload_unread
                                .borrow()
                                .contains(&(stmt as *const Stmt as usize)))
                    });
                    #[cfg(feature = "test-faults")]
                    let form = form.filter(|_| {
                        crate::test_faults::active().as_deref() != Some("raise_args_admitted")
                    });
                    if let Some(form) = form {
                        return Err(format!(
                            "[raise-args] `raise {class}(...)` with {form} is not supported on the WASM fast path \
                             (the error channel carries the class and at most one str literal, so the exception \
                             would reach the host with different `args`); function stays on the CPython/JS path"
                        ));
                    }
                }
                self.typed_check_expr(v, false, ctx)
            }
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                self.typed_check_expr(test, true, ctx)?;
                body_of(body, ctx)?;
                for (t, b) in elif_clauses {
                    self.typed_check_expr(t, true, ctx)?;
                    body_of(b, ctx)?;
                }
                if let Some(b) = else_body {
                    body_of(b, ctx)?;
                }
                Ok(())
            }
            StmtKind::While {
                test,
                body,
                else_body,
            } => {
                self.typed_check_expr(test, true, ctx)?;
                body_of(body, ctx)?;
                if let Some(b) = else_body {
                    body_of(b, ctx)?;
                }
                Ok(())
            }
            // A.4 A4-O: a `for` over a str / list[str] / tuple[str] (the str lowering's loop)
            StmtKind::For {
                iter,
                body,
                else_body,
                ..
            } if ctx.str_kernel && str_ops::is_str_kind(&self.expr_type(iter, ctx)) => {
                self.typed_check_expr(iter, false, ctx)?;
                body_of(body, ctx)?;
                if let Some(b) = else_body {
                    body_of(b, ctx)?;
                }
                Ok(())
            }
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                ..
            } => {
                self.typed_check_expr(target, false, ctx)?;
                self.typed_check_expr(iter, false, ctx)?;
                self.standin_check_for_iter(iter, ctx)?;
                self.typed_check_for_target(target, iter, ctx)?;
                body_of(body, ctx)?;
                if let Some(b) = else_body {
                    body_of(b, ctx)?;
                }
                Ok(())
            }
            StmtKind::Assert { test, msg } => {
                if msg.is_some() {
                    return Err("an `assert` with a message expression is not supported on the WASM fast \
                                path (the message is not lowered, so a raising message would change the \
                                error kind; function stays JS)"
                        .into());
                }
                self.typed_check_expr(test, true, ctx)
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                body_of(body, ctx)?;
                for h in handlers {
                    body_of(&h.body, ctx)?;
                }
                if let Some(b) = else_body {
                    body_of(b, ctx)?;
                }
                if let Some(b) = finally_body {
                    body_of(b, ctx)?;
                }
                Ok(())
            }
            // #497: EXHAUSTIVE (no `_ =>`): a new statement kind must be decided
            // here, never silently admitted.
            StmtKind::Return(None)
            | StmtKind::Raise(None, _)
            | StmtKind::Break
            | StmtKind::Continue
            | StmtKind::Pass => Ok(()),
            StmtKind::FuncDef { .. }
            | StmtKind::ClassDef { .. }
            | StmtKind::Import { .. }
            | StmtKind::ImportSideEffect(_)
            | StmtKind::ImportFrom { .. }
            | StmtKind::Global(_)
            | StmtKind::Nonlocal(_)
            | StmtKind::Del(_)
            | StmtKind::With { .. }
            | StmtKind::Match { .. } => Err(
                "this statement kind is not supported on the WASM fast path (function stays JS)"
                    .into(),
            ),
        }
    }

    /// `in_test` = only the truth value of `expr` is consumed.
    /// #515 r3 (admission twin of the emitter's `refuse_at_emit` arms): a `for` iterable must be
    /// what `emit_stmt` lowers — the builtin `range(...)` (same predicate as the emitter) or a
    /// list. Anything else (`for i in n`, `for i in abs(n)`) was a skipped loop or a call's
    /// arguments misread as range bounds.
    fn standin_check_for_iter(&self, iter: &Expr, ctx: &FuncContext) -> Result<(), String> {
        if standin_typed_check_off() {
            return Ok(());
        }
        let is_range = matches!(&iter.kind, ExprKind::Call { func, .. }
            if matches!(&func.kind, ExprKind::Name(r) if r == "range")
                && !self.user_def_names.contains("range")
                && ctx.get_local("range").is_none());
        if is_range || matches!(self.expr_type(iter, ctx), WasmType::PtrList(_)) {
            return Ok(());
        }
        Err(format!(
            "[515 stand-in] a `for` over a value that is neither a builtin `range(...)` call nor a list ({}) has \
             no WASM lowering (CPython iterates it or raises TypeError); the function stays on the \
             CPython/JS path",
            expr_kind_name(iter)
        ))
    }

    /// #515 r3: a scalar-only operation (unary `-`/`+`/`~`, `abs`/`int`/`float`/a math function,
    /// a compare against a scalar) applied to a CONTAINER has no lowering: it operated on the
    /// value's heap pointer (`-xs`, `math.sqrt(xs)`, `xs < 3`; CPython: TypeError).
    fn standin_check_ptr_as_number(&self, e: &Expr, ctx: &FuncContext) -> Result<(), String> {
        if standin_typed_check_off() || !self.expr_type(e, ctx).is_any_ptr() {
            return Ok(());
        }
        Err(format!(
            "[515 stand-in] a container value used as a number ({}: {:?}) has no WASM lowering \
             (CPython raises TypeError); the function stays on the CPython/JS path",
            expr_kind_name(e),
            self.expr_type(e, ctx)
        ))
    }

    /// #515 r3: the builtin `len` (same shadow predicate as `emit_call`) has a lowering only for
    /// a container operand (str / list / array / tuple / dict); `len(n)` of a scalar is
    /// CPython's TypeError and was a placeholder 0.
    fn standin_check_len(
        &self,
        callee: &Expr,
        args: &[Expr],
        ctx: &FuncContext,
    ) -> Result<(), String> {
        if standin_typed_check_off() {
            return Ok(());
        }
        let ExprKind::Name(n) = &callee.kind else {
            return Ok(());
        };
        if n != "len" || self.user_def_names.contains(n.as_str()) || ctx.get_local(n).is_some() {
            return Ok(());
        }
        match args.first().map(|a| self.expr_type(a, ctx)) {
            Some(
                WasmType::Ptr
                | WasmType::PtrList(_)
                | WasmType::PtrArray { .. }
                | WasmType::PtrTuple(_)
                | WasmType::PtrDict(_, _),
            ) => Ok(()),
            // A.4 R-A4-7: `len` of a `str | None` lowers CPython's None cell (the TypeError)
            Some(WasmType::OptStr) if ctx.str_kernel => Ok(()),
            other => Err(format!(
                "[515 stand-in] `len` of a non-container ({other:?}) has no WASM lowering (CPython raises \
                 TypeError); the function stays on the CPython/JS path"
            )),
        }
    }

    /// #515 r3: a subscript has a lowering only on a container (the `.shape[k]` read and the 2-D
    /// element access are matched first, exactly as `emit_expr` does); `n[0]` of a scalar is
    /// CPython's TypeError and was a placeholder 0.
    fn standin_check_subscript(
        &self,
        value: &Expr,
        index: &Expr,
        ctx: &FuncContext,
    ) -> Result<(), String> {
        if standin_typed_check_off() {
            return Ok(());
        }
        let shape_read = matches!(&value.kind, ExprKind::Attribute { attr, .. } if attr == "shape");
        if shape_read || self.array_2d_index(value, index, ctx).is_some() {
            return Ok(());
        }
        match self.expr_type(value, ctx) {
            WasmType::Ptr
            | WasmType::PtrList(_)
            | WasmType::PtrArray { .. }
            | WasmType::PtrTuple(_)
            | WasmType::PtrDict(_, _) => Ok(()),
            other => Err(format!(
                "[515 stand-in] a subscript of a non-container ({other:?}) has no WASM lowering (CPython raises \
                 TypeError); the function stays on the CPython/JS path"
            )),
        }
    }

    fn typed_check_expr(
        &self,
        expr: &Expr,
        in_test: bool,
        ctx: &FuncContext,
    ) -> Result<(), String> {
        // A.4 A4-O (build plan O-1): a str-owned form of a str kernel is the typed str checker's and the str
        // lowering's; every sub-expression is still checked here (a numeric operand keeps every rule)
        if self.str_owned(expr, ctx) {
            let mut r = Ok(());
            walk::for_each_child_expr(expr, &mut |c| {
                if r.is_ok() {
                    r = self.typed_check_expr(c, false, ctx);
                }
            });
            return r;
        }
        // The universal rule: a value the container-preserving static type sees
        // as a container but the lowering types as a scalar (a list-valued
        // `IfExpr`, `xs + ys`, …) has NO representation — refuse it wherever it
        // appears (return, operand, argument, subscript, test, …). Deliberately
        // also in pure truth position (`not (xs if c else ys)`): the arms push
        // pointers while the expression is typed I64, so even the truth test
        // would read a mis-typed value — a conservative refusal, not a gap.
        let (st, et) = (self.static_value_type(expr, ctx), self.expr_type(expr, ctx));
        if st.is_any_ptr() != et.is_any_ptr() {
            return Err(format!(
                "a container-valued expression ({:?}) the WASM lowering types as {:?} (a list-valued \
                 conditional expression or `+`) is not supported on the WASM fast path (function stays JS)",
                st, et
            ));
        }
        // #493a A2 (D1): a `Mixed` value (a join of distinct number types: `a if c else 2.5`,
        // `a or b`, …) has no single exact representation. It is admitted ONLY in a pure
        // truth-test position, where only `bool()` of it is observed (it lowers to its truth
        // value there); anywhere else (an operand, an argument, a binding site) it is refused.
        let env = CtxEnv { ctx };
        // A.4 A4-R: a str-kernel str / `str | None` conditional is not a number join (its arms
        // are str kinds, lowered by `emit_str_operand` / `emit_optstr_operand`)
        let str_cond = ctx.str_kernel && self.str_conditional_type(expr, ctx).is_some();
        // #493b r2 (codex B1): a local whose join mixes a NumPy element with a Python scalar is
        // refused at its first read or binding, naming the local and the join (the cause).
        if let Some(n) = self.mixed_join_local(expr, ctx) {
            return Err(join_refusal(&n));
        }
        // #493b Mb1a (requirements §3 D6): an element cell the table refuses (outside the lattice,
        // outside agreement, op-shaped, `cpython-typeerror`, `crm-pending`), the index lane and
        // the agreement-bool positions -- BEFORE the Mixed test (a Refuse row answers `Mixed` to
        // `repr_of`, so the row's own reason must win).
        if let Some(why) = self.np_cell_refusal(expr, ctx) {
            return Err(why);
        }
        if !in_test && !str_cond && self.repr_of(expr, &env) == NumRepr::Mixed {
            return Err(format!(
                "[A2 Mixed] a value whose type is a join of distinct number types ({}: CPython keeps \
                 whichever operand it yields, int or float or bool) is not supported on the WASM fast \
                 path outside a truth test; function stays on the CPython/JS path",
                expr_kind_name(expr)
            ));
        }
        // #493a M1: the A3 cells whose A1 result repr is now CPython's but whose exact lowering
        // lands with the A3 table (M3). Until then the cell is Refuse (sound by construction).
        if let Some(why) = self.m1_refused_cell(expr, &env) {
            return Err(why);
        }
        match &expr.kind {
            ExprKind::BinOp {
                left,
                op: BinOp::And | BinOp::Or,
                right,
            } => {
                if !in_test {
                    let (lt, rt) = (
                        self.static_value_type(left, ctx),
                        self.static_value_type(right, ctx),
                    );
                    if logic_join(&lt, &rt).is_none() {
                        return Err(format!(
                            "`and`/`or` whose operands have no common WASM type ({:?} and {:?}: a list \
                             and a scalar) used as a VALUE (not as an if/while/assert/`not`/conditional \
                             test) is not supported on the WASM fast path: Python yields the list or the \
                             scalar, which no single WASM type carries (function stays JS)",
                            lt, rt
                        ));
                    }
                }
                self.typed_check_expr(left, in_test, ctx)?;
                self.typed_check_expr(right, in_test, ctx)
            }
            ExprKind::UnaryOp {
                op: UnaryOp::Not,
                operand,
            } => self.typed_check_expr(operand, true, ctx),
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                self.typed_check_expr(test, true, ctx)?;
                self.typed_check_expr(body, in_test, ctx)?;
                self.typed_check_expr(else_body, in_test, ctx)
            }
            ExprKind::BinOp { left, op, right } => {
                self.typed_check_expr(left, false, ctx)?;
                self.typed_check_expr(right, false, ctx)?;
                if matches!(
                    op,
                    BinOp::Eq | BinOp::NotEq | BinOp::Lt | BinOp::LtEq | BinOp::Gt | BinOp::GtEq
                ) {
                    self.a3_list_compare_cell(left, right, ctx)?;
                }
                Ok(())
            }
            ExprKind::UnaryOp { op, operand } => {
                self.typed_check_expr(operand, false, ctx)?;
                if matches!(op, UnaryOp::Neg | UnaryOp::Pos | UnaryOp::BitNot) {
                    self.standin_check_ptr_as_number(operand, ctx)?;
                }
                Ok(())
            }
            ExprKind::Compare { left, comparisons } => {
                self.typed_check_expr(left, false, ctx)?;
                let mut prev = &**left;
                for (_, e) in comparisons {
                    self.typed_check_expr(e, false, ctx)?;
                    self.a3_list_compare_cell(prev, e, ctx)?;
                    // #515 r3: a container compared with a scalar (`xs < 3`, `xs == 3`)
                    if self.expr_type(prev, ctx).is_any_ptr() != self.expr_type(e, ctx).is_any_ptr()
                    {
                        self.standin_check_ptr_as_number(prev, ctx)?;
                        self.standin_check_ptr_as_number(e, ctx)?;
                    }
                    prev = e;
                }
                Ok(())
            }
            ExprKind::Call {
                func, args, kwargs, ..
            } => {
                self.typed_check_expr(func, false, ctx)?;
                // A user-function call passes each argument into the callee's PARAMETER
                // slot with no conversion: the static type must match (opus r5/NEW-r5-1 d).
                if let ExprKind::Name(callee) = &func.kind {
                    if let Some(info) = self.func_info.get(callee.as_str()) {
                        for (a, (pname, pty)) in args.iter().zip(info.params.iter()) {
                            if let Some(slot) = to_wasm_type(pty) {
                                // #493a A2 (B.9): the argument binds into the callee's annotated
                                // parameter slot, Identity-or-Refuse (exact today; kept).
                                self.bind_value(BindSite::Arg, a, &slot, ctx).map_err(|e| {
                                    format!("{e} [parameter `{pname}` of `{callee}`]")
                                })?;
                            }
                        }
                    }
                }
                for a in args {
                    self.typed_check_expr(a, false, ctx)?;
                }
                for k in kwargs {
                    self.typed_check_expr(&k.value, false, ctx)?;
                }
                // #493a M3 (C.9; review B2): a `math.floor/ceil` whose argument is not an
                // Int / Bool / Float has no exact cell: Refuse.
                if let Some(c) = self.math_callee(func, ctx) {
                    // #493b Mb1a (D.10): an ELEMENT argument (`math.floor(a[0])`) is the element
                    // table's cell (`np_math`, answered by `np_cell_refusal` above), never C.9's.
                    if matches!(c.as_str(), "floor" | "ceil")
                        && args.first().is_some_and(|a| {
                            !self.repr_of(a, &numrepr::CtxEnv { ctx }).is_element()
                                && self.floor_ceil_cell(a, ctx) == FloorCeilCell::Refuse
                        })
                    {
                        return Err(format!(
                            "[A3 C.9] `math.{c}` of a non-number argument has no exact lowering \
                             on the WASM fast path; function stays on the CPython/JS path"
                        ));
                    }
                }
                // #515 r3: `len` has a lowering only for a container operand; the numeric
                // builtins (`abs` / `int` / `float` / a math function) only for a number.
                self.standin_check_len(func, args, ctx)?;
                let numeric_builtin = matches!(&func.kind, ExprKind::Name(n)
                    if matches!(n.as_str(), "abs" | "int" | "float")
                        && !self.user_def_names.contains(n.as_str())
                        && ctx.get_local(n).is_none());
                if numeric_builtin || self.math_callee(func, ctx).is_some() {
                    for a in args {
                        self.standin_check_ptr_as_number(a, ctx)?;
                    }
                }
                // #493a A3 (M3, C.14; W25): `range(<float>)` is CPython's TypeError, never a
                // truncated bound.
                // e5rows M4: an ENGINE module lowers it to CPython's TypeError (`emit_for_range_float_raise`;
                // the engine table admits it only as a `for` iterable), every other module refuses it
                if let ExprKind::Name(n) = &func.kind {
                    if n == "range"
                        && self.engine.is_none()
                        && !self.user_def_names.contains(n.as_str())
                        && ctx.get_local(n).is_none()
                        && args
                            .iter()
                            .any(|a| self.static_value_type(a, ctx) == WasmType::F64)
                    {
                        return Err(
                            "[A3 C.14] `range` with a float argument is not supported on the WASM fast \
                             path (CPython raises TypeError); function stays on the CPython/JS path"
                                .into(),
                        );
                    }
                }
                Ok(())
            }
            ExprKind::Subscript { value, index, .. } => {
                self.typed_check_expr(value, false, ctx)?;
                self.typed_check_expr(index, false, ctx)?;
                self.standin_check_subscript(value, index, ctx)?;
                // #493a A3 (M3, C.14; W25): a Float index is CPython's TypeError, never a
                // truncated i64 index (a Slice's bounds are checked as their own expressions).
                if !matches!(index.kind, ExprKind::Slice { .. })
                    && self.static_value_type(index, ctx) == WasmType::F64
                {
                    return Err(
                        "[A3 C.14] a float index is not supported on the WASM fast path (CPython raises \
                         TypeError: list indices must be integers); function stays on the CPython/JS path"
                            .into(),
                    );
                }
                Ok(())
            }
            ExprKind::Attribute { value, .. } => self.typed_check_expr(value, false, ctx),
            ExprKind::List(elts) => {
                // The literal's element slot is its FIRST element's type; every other
                // element is stored into that slot (`[True, v]` would wrap v).
                if let Some(first) = elts.first() {
                    let slot = self.static_value_type(first, ctx);
                    // #493b r2 (codex B1 sibling): the FIRST element binds into the slot too -- the
                    // slot's repr is its TYPE's (a list holds Python scalars), so `[a[0]]` is
                    // `Np(uint8)` into an `Int` slot: Refuse (B.15), never a list element that reads
                    // back as a Python int (`xs[0] + 100` gave 300 where NumPy wraps to 44).
                    let from = if numrepr_np::mutant_list_lit_first_unbound() {
                        1
                    } else {
                        0
                    };
                    for e in &elts[from..] {
                        // #493a A2 (B.7): `[2.5, a]` refuses (W8), never widens `a`.
                        self.bind_value(BindSite::ListLit, e, &slot, ctx)?;
                    }
                }
                for e in elts {
                    self.typed_check_expr(e, false, ctx)?;
                }
                Ok(())
            }
            ExprKind::Tuple(elts) | ExprKind::Set(elts) => {
                for e in elts {
                    self.typed_check_expr(e, false, ctx)?;
                }
                Ok(())
            }
            ExprKind::Lambda { body, .. } => self.typed_check_expr(body, false, ctx),
            _ => Ok(()),
        }
    }

    /// Pre-scan a function body to find all local variable declarations.
    fn collect_locals(&self, body: &[Stmt], ctx: &FuncContext) -> Vec<(String, WasmType)> {
        let mut locals: Vec<(String, WasmType)> = Vec::new();
        let mut seen: std::collections::HashSet<String> = ctx.locals.keys().cloned().collect();

        self.scan_locals_in_stmts(body, &mut locals, &mut seen, ctx);

        // Tier 6 HoF: pre-allocate scratch locals when builtins need them.
        // Avoids the chicken-and-egg of adding locals during emit (which
        // would not be declared in the function header).
        // sorted(): pre-allocate one key local per supported element
        // type. Picking the right one at emit time is a runtime cost
        // of zero (only one is actually written/read per call); pre-
        // allocating all three lets us avoid late-allocation against
        // the function header.
        if Self::body_calls_named(body, "sorted") {
            for (fam, wt) in [
                ("sort_key", WasmType::I64),
                ("sort_key_f64", WasmType::F64),
                ("sort_key_i32", WasmType::I32),
            ] {
                let n = tmp_name(fam, "");
                if seen.insert(n.clone()) {
                    locals.push((n, wt));
                }
            }
        }
        // reduce() accumulator: i64 (most common) and f64 (for float folds).
        if Self::body_calls_named(body, "reduce") {
            for (fam, wt) in [("reduce_i64", WasmType::I64), ("reduce_f64", WasmType::F64)] {
                let n = tmp_name(fam, "");
                if seen.insert(n.clone()) {
                    locals.push((n, wt));
                }
            }
        }

        locals
    }

    /// THE binding authority (#493b r2, codex B1): every form of this emitter that binds a LOCAL
    /// name of `info`'s body, with the value it binds -- the parameters' entry values first, then
    /// every statement form in source order (the exhaustive `walk`, same-scope nested bodies
    /// included), then the expression-level binders. `collect_np_reprs` joins exactly these. A form
    /// missing here would carry a value past the representation decision, which is the silent-wrong
    /// class the r2 review found (a parameter's entry value, a `for` target). Statement kinds that
    /// bind nothing local (`Expr`, `Return`, `Raise`, `Assert`, `If`/`While` tests, `Pass`,
    /// `Break`/`Continue`, imports, `Global`/`Nonlocal`, `Del`) are not listed; `match` capture
    /// names are not enumerated because `typed_check_stmt` refuses the statement kind outright, so
    /// no body holding one is ever lowered.
    fn for_each_local_binding<'a>(
        &self,
        info: &WasmFuncInfo,
        body: &'a [Stmt],
        f: &mut dyn FnMut(&str, Bound<'a>),
    ) {
        fn names_in(t: &Expr, out: &mut Vec<String>) {
            match &t.kind {
                ExprKind::Name(n) => out.push(n.clone()),
                ExprKind::Tuple(elts) | ExprKind::List(elts) => {
                    for e in elts {
                        names_in(e, out);
                    }
                }
                _ => {}
            }
        }
        let omit = numrepr_np::mutant_join_omits_entry_and_loop();
        if !omit {
            for (name, ty) in &info.params {
                f(
                    name,
                    Bound::Param(to_wasm_type(ty).unwrap_or(WasmType::I64)),
                );
            }
        }
        walk::walk_stmts(body, &mut |stmt| match &stmt.kind {
            StmtKind::Assign { targets, value } => {
                for t in targets {
                    match &t.kind {
                        ExprKind::Name(n) => f(n, Bound::Value(value)),
                        ExprKind::Tuple(elts) | ExprKind::List(elts) => {
                            for (i, e) in elts.iter().enumerate() {
                                if let ExprKind::Name(n) = &e.kind {
                                    f(n, Bound::TupleElem(value, i));
                                } else {
                                    let mut ns = Vec::new();
                                    names_in(e, &mut ns);
                                    for n in ns {
                                        f(&n, Bound::Opaque);
                                    }
                                }
                            }
                        }
                        // a subscript / attribute store binds no local
                        _ => {}
                    }
                }
            }
            StmtKind::AnnAssign {
                target,
                value: Some(value),
                ..
            } => {
                if let ExprKind::Name(n) = &target.kind {
                    f(n, Bound::Value(value));
                }
            }
            StmtKind::AnnAssign { .. } => {}
            StmtKind::AugAssign { target, op, value } => {
                if let ExprKind::Name(n) = &target.kind {
                    f(
                        n,
                        Bound::Aug(Expr::new(
                            ExprKind::BinOp {
                                left: Box::new(target.clone()),
                                op: aug_to_binop(*op),
                                right: Box::new(value.clone()),
                            },
                            stmt.span,
                        )),
                    );
                }
            }
            StmtKind::For { target, iter, .. } => match &target.kind {
                ExprKind::Name(n) => {
                    if !omit {
                        f(n, Bound::ForElem(iter));
                    }
                }
                _ => {
                    let mut ns = Vec::new();
                    names_in(target, &mut ns);
                    for n in ns {
                        f(&n, Bound::Opaque);
                    }
                }
            },
            StmtKind::With { items, .. } => {
                for it in items {
                    if let Some(v) = &it.optional_var {
                        let mut ns = Vec::new();
                        names_in(v, &mut ns);
                        for n in ns {
                            f(&n, Bound::Opaque);
                        }
                    }
                }
            }
            StmtKind::Try { handlers, .. } => {
                for h in handlers {
                    if let Some(n) = &h.name {
                        f(n, Bound::Opaque);
                    }
                }
            }
            StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } => {
                f(name, Bound::Opaque);
            }
            _ => {}
        });
        // the expression-level binders: a walrus target, a comprehension target
        walk::walk_body_exprs(body, &mut |e| match &e.kind {
            ExprKind::NamedExpr { target, .. } => {
                let mut ns = Vec::new();
                names_in(target, &mut ns);
                for n in ns {
                    f(&n, Bound::Opaque);
                }
            }
            ExprKind::ListComp { generators, .. }
            | ExprKind::DictComp { generators, .. }
            | ExprKind::SetComp { generators, .. } => {
                for g in generators {
                    let mut ns = Vec::new();
                    names_in(&g.target, &mut ns);
                    for n in ns {
                        f(&n, Bound::Opaque);
                    }
                }
            }
            _ => {}
        });
    }

    /// The repr a `Bound` value carries into its name (one rule per binding form; the same typers
    /// the typed check uses at the site: `repr_of` for a value, `static_value_type` for an
    /// iterable / tuple value).
    fn bound_repr(&self, b: &Bound<'_>, env: &dyn numrepr::ReprEnv, ctx: &FuncContext) -> NumRepr {
        match b {
            Bound::Param(wt) => NumRepr::of_wasm_type(wt),
            Bound::Value(e) => self.repr_of(e, env),
            Bound::Aug(e) => self.repr_of(e, env),
            Bound::ForElem(iter) => {
                let is_range = matches!(&iter.kind, ExprKind::Call { func, .. }
                    if matches!(&func.kind, ExprKind::Name(r) if r == "range")
                        && !self.user_def_names.contains("range")
                        && ctx.get_local("range").is_none());
                if is_range {
                    NumRepr::Int
                } else {
                    match self.static_value_type(iter, ctx) {
                        WasmType::PtrList(inner) => NumRepr::of_wasm_type(&inner),
                        _ => NumRepr::NonNum,
                    }
                }
            }
            Bound::TupleElem(value, i) => match &value.kind {
                ExprKind::Tuple(elts) | ExprKind::List(elts) if *i < elts.len() => {
                    self.repr_of(&elts[*i], env)
                }
                _ => match self.static_value_type(value, ctx) {
                    WasmType::PtrTuple(ts) if *i < ts.len() => NumRepr::of_wasm_type(&ts[*i]),
                    _ => NumRepr::NonNum,
                },
            },
            Bound::Opaque => NumRepr::NonNum,
        }
    }

    /// #493b (requirements §2 "Joins", "Agreement joins"; r2 codex B1): the ELEMENT repr of every
    /// local of an array kernel, as the JOIN of the reprs of EVERY binding of the name
    /// (`for_each_local_binding`: the parameter's entry value, plain / annotated / augmented
    /// assignments, `for` targets, tuple-unpack targets, and the opaque binders), iterated to a
    /// fixpoint (a later binding may read an earlier local: `s = 0; for ...: s = s + a[i]` gives
    /// `s` the agreement point `NpAgree(int64)`). A name no element value ever reaches is NOT
    /// recorded (its repr stays its WASM type's), so the scalar typing of the function is
    /// untouched. A name an element value reaches is recorded with its join, `Mixed` included: a
    /// NumPy element meeting a Python scalar (`n: int` entering as an int and `n = a[0]` on one
    /// path) is refused by the typed check at the name's binding sites (`local_slot_repr`, D1),
    /// never tagged with one view. Each local's iterate climbs a finite lattice (unrecorded, a
    /// point, an agreement point, `Mixed`), so the loop is bounded by 3 steps per declared local;
    /// past the bound (never expected) every recorded local is refused (`Mixed`).
    fn collect_np_reprs(
        &self,
        info: &WasmFuncInfo,
        body: &[Stmt],
        ctx: &FuncContext,
    ) -> HashMap<String, NumRepr> {
        let mut np: HashMap<String, NumRepr> = HashMap::new();
        let bound = 3 * ctx.locals.len() + 2;
        for _ in 0..bound {
            let next = self.np_reprs_round(info, body, ctx, &np);
            if next == np {
                return np;
            }
            np = next;
        }
        for r in np.values_mut() {
            *r = NumRepr::Mixed;
        }
        np
    }

    /// One iterate of `collect_np_reprs`: the join over THE binding authority, read in the
    /// environment of the previous iterate.
    fn np_reprs_round(
        &self,
        info: &WasmFuncInfo,
        body: &[Stmt],
        ctx: &FuncContext,
        np: &HashMap<String, NumRepr>,
    ) -> HashMap<String, NumRepr> {
        let env = LocalsEnv {
            locals: &[],
            ctx,
            np,
        };
        // name -> (the join so far, an element repr reached the name)
        let mut joined: HashMap<String, (NumRepr, bool)> = HashMap::new();
        self.for_each_local_binding(info, body, &mut |name, bound| {
            if !ctx.locals.contains_key(name) {
                return;
            }
            let r = self.bound_repr(&bound, &env, ctx);
            match joined.get_mut(name) {
                Some((j, saw)) => {
                    *j = j.join(r);
                    *saw |= r.is_element();
                }
                None => {
                    joined.insert(name.to_string(), (r, r.is_element()));
                }
            }
        });
        // recorded iff an element reached the name in THIS iterate or in an earlier one (sticky: once a
        // name is `Mixed`, the cells reading it answer `Mixed` -- not an element -- in the next iterate,
        // and the name must stay recorded, never oscillate out of the map)
        joined
            .into_iter()
            .filter(|(n, (_, saw))| *saw || np.contains_key(n))
            .map(|(n, (r, _))| (n, r))
            .collect()
    }

    /// A function context holding only the parameters (the pre-scan of a callee's body for its
    /// element reprs, `compute_np_body_reprs`).
    fn param_ctx(&self, info: &WasmFuncInfo) -> FuncContext {
        let mut ctx = FuncContext::bare(to_wasm_type(&info.return_type));
        for (name, ty) in &info.params {
            let wt = to_wasm_type(ty).unwrap_or(WasmType::I64);
            let idx = ctx.next_local;
            ctx.next_local += 1;
            ctx.locals.insert(name.clone(), (idx, wt));
        }
        ctx
    }

    /// #493b (fable r4 B2; r2 codex B3): the BODY return repr of every admitted array kernel -- the
    /// join of the reprs of its `return` values -- as the module's LEAST fixpoint, computed by a
    /// worklist over the kernels' call graph from ⊥ (`np_body_pending`): a kernel is re-analysed
    /// when a callee's answer changes or first resolves, so a chain of any depth, a recursion and a
    /// mutual recursion converge (the pre-r2 form ran six ascending-name sweeps and stopped). The
    /// ⊥ rules: `return K(...)` of a pending `K` contributes nothing to the join; a pending `K`
    /// read inside any other expression (`call_repr`) leaves the reading kernel pending too (its
    /// answer is not final) until `K` resolves. A kernel still pending when the worklist drains
    /// (a recursion through an expression, `return f(a, n - 1) + 1`) is UNRESOLVED and refused by
    /// name; past the bound (the lattice height times the call-graph size, never expected) every
    /// kernel is refused (`np_body_diverged`).
    ///
    /// Recorded: an element repr (the callers' `call_repr` answer), or `Mixed` when an element
    /// value is returned on one path and a Python scalar on another (`if n == 0: return a[0]` /
    /// `return n`): the host decodes both to the same Python kind (OD4), but an INTERNAL caller
    /// cannot decide the representation, so its value uses of the call are refused (D1). A
    /// non-element join is the annotation repr (D2) and is not recorded.
    fn compute_np_body_reprs(&self, module: &Module, analysis: &WasmAnalysis) {
        self.np_body_reprs.borrow_mut().clear();
        self.np_body_pending.borrow_mut().clear();
        self.np_body_unresolved.borrow_mut().clear();
        self.np_body_diverged.set(false);
        let mut kernels: Vec<&WasmFuncInfo> = analysis
            .eligible
            .values()
            .filter(|i| self.array_kernels.contains(&i.name))
            .collect();
        kernels.sort_by_key(|i| i.stmt_index);
        if kernels.is_empty() {
            return;
        }
        #[cfg(test)]
        if numrepr_np::mutant_return_tags_six_sweeps() {
            return self.compute_np_body_reprs_six_sweeps(module, &kernels);
        }
        let names: HashSet<&str> = kernels.iter().map(|i| i.name.as_str()).collect();
        let by_name: HashMap<&str, &WasmFuncInfo> =
            kernels.iter().map(|i| (i.name.as_str(), *i)).collect();
        // the reverse call graph over the kernels: a callee's event re-analyses its callers
        let mut callers: HashMap<&str, Vec<&str>> = HashMap::new();
        for info in &kernels {
            let StmtKind::FuncDef { body, .. } = &module.body[info.stmt_index].kind else {
                continue;
            };
            let mut seen: HashSet<&str> = HashSet::new();
            walk::walk_body_exprs(body, &mut |e| {
                if let ExprKind::Call { func, .. } = &e.kind {
                    if let ExprKind::Name(n) = &func.kind {
                        if names.contains(n.as_str()) && seen.insert(n.as_str()) {
                            callers
                                .entry(n.as_str())
                                .or_default()
                                .push(info.name.as_str());
                        }
                    }
                }
            });
        }
        *self.np_body_pending.borrow_mut() = names.iter().map(|n| n.to_string()).collect();
        let mut worklist: std::collections::VecDeque<&str> =
            kernels.iter().map(|i| i.name.as_str()).collect();
        let mut queued: HashSet<&str> = worklist.iter().copied().collect();
        // every kernel resolves once and its entry changes at most 3 times (a point, an agreement
        // point, `Mixed` / none); each event re-queues at most every kernel
        let n = kernels.len();
        let bound = n * (4 * n + 1) + 1;
        let mut steps = 0usize;
        while let Some(name) = worklist.pop_front() {
            queued.remove(name);
            steps += 1;
            if steps > bound {
                self.np_body_diverged.set(true);
                return;
            }
            let info = by_name[name];
            let StmtKind::FuncDef { body, .. } = &module.body[info.stmt_index].kind else {
                continue;
            };
            let (ret, saw_element, reliable, skipped_pending) =
                self.np_body_return_repr(info, body);
            if !reliable {
                // a pending callee inside an expression of this body: no final answer yet; the
                // callee's event re-queues this kernel through its caller edge
                self.np_body_unresolved.borrow_mut().insert(
                    name.to_string(),
                    format!(
                        "[#493b return repr] the return representation of `{name}` depends on the \
                         result of an array kernel that is itself undecided (a recursive or mutually \
                         recursive call used inside an expression, e.g. `return f(a, n - 1) + 1`): \
                         whether that value is a NumPy element or a Python scalar cannot be decided \
                         statically. Fix: convert the element where it is read (`int(a[i])` / \
                         `float(a[i])`), or return the call directly; function stays on the \
                         CPython/JS path"
                    ),
                );
                continue;
            }
            if ret.is_none() && skipped_pending && !numrepr_np::mutant_empty_join_resolves() {
                // r3 (codex S2): the join is EMPTY because every `return` of this kernel is a call of
                // a pending kernel (⊥ ⊔ ⊥ = ⊥). No answer yet, so the kernel STAYS pending: its callers
                // keep reading ⊥ (the skip rule above / `np_saw_pending`), and a callee's event
                // re-queues it. Resolving it here to "no element repr" would hand its callers the
                // annotation, a fictitious Python-scalar path, and make the module's answer depend
                // on definition order (`f: return g(a, n)` / `g: ... return f(a, n - 1)`). A kernel
                // still pending when the worklist drains (a base-case-free cycle) is refused by name.
                self.np_body_unresolved.borrow_mut().insert(
                    name.to_string(),
                    format!(
                        "[#493b return repr] the return representation of `{name}` is never \
                         decided: every `return` of it is a call of an array kernel whose own return \
                         representation depends on `{name}` (a recursion or mutual recursion with no \
                         base case returning a value in this module). Fix: give the cycle a \
                         `return` of a value (an element or a scalar); function stays on the \
                         CPython/JS path"
                    ),
                );
                continue;
            }
            self.np_body_unresolved.borrow_mut().remove(name);
            let was_pending = self.np_body_pending.borrow_mut().remove(name);
            let new = match ret {
                Some(r) if r.is_element() => Some(r),
                Some(NumRepr::Mixed) if saw_element => Some(NumRepr::Mixed),
                _ => None,
            };
            let changed = {
                let mut map = self.np_body_reprs.borrow_mut();
                let old = map.get(name).copied();
                match new {
                    Some(r) => {
                        map.insert(name.to_string(), r);
                    }
                    None => {
                        map.remove(name);
                    }
                }
                old != new
            };
            if changed || was_pending {
                for c in callers.get(name).into_iter().flatten() {
                    if queued.insert(*c) {
                        worklist.push_back(*c);
                    }
                }
            }
        }
    }

    /// One analysis of a kernel's body for `compute_np_body_reprs`: (the join of its `return`
    /// reprs, an element repr was returned on some path, the answer is final -- no pending callee
    /// was read inside an expression of the body, some `return K(...)` of a pending kernel `K` was
    /// skipped). `return K(...)` of a pending kernel `K` contributes nothing (⊥); when EVERY return
    /// was skipped the join is ⊥ itself and the kernel stays pending (r3 codex S2).
    fn np_body_return_repr(
        &self,
        info: &WasmFuncInfo,
        body: &[Stmt],
    ) -> (Option<NumRepr>, bool, bool, bool) {
        let mut ctx = self.param_ctx(info);
        for (name, wt) in self.collect_locals(body, &ctx) {
            if !ctx.locals.contains_key(&name) {
                let idx = ctx.next_local;
                ctx.next_local += 1;
                ctx.locals.insert(name, (idx, wt));
            }
        }
        self.np_saw_pending.set(false);
        ctx.np_reprs = self.collect_np_reprs(info, body, &ctx);
        let env = CtxEnv { ctx: &ctx };
        let mut ret: Option<NumRepr> = None;
        let mut saw_element = false;
        let mut skipped_pending = false;
        walk::walk_stmts(body, &mut |stmt| {
            if let StmtKind::Return(Some(e)) = &stmt.kind {
                if let ExprKind::Call { func, .. } = &e.kind {
                    if let ExprKind::Name(k) = &func.kind {
                        if ctx.get_local(k).is_none()
                            && self.np_body_pending.borrow().contains(k.as_str())
                            && !self.np_body_reprs.borrow().contains_key(k.as_str())
                        {
                            skipped_pending = true;
                            return;
                        }
                    }
                }
                let r = self.repr_of(e, &env);
                saw_element |= r.is_element();
                ret = Some(match ret {
                    None => r,
                    Some(o) => o.join(r),
                });
            }
        });
        let reliable = !self.np_saw_pending.replace(false);
        (ret, saw_element, reliable, skipped_pending)
    }

    /// The pre-r2 analysis (six ascending-name sweeps, no ⊥, nothing refused): the paired control
    /// `RETURN_TAGS_SIX_SWEEPS` restores it, so `r2_b3_*` can show the 8-deep chain and the
    /// recursions reading the annotation.
    #[cfg(test)]
    fn compute_np_body_reprs_six_sweeps(&self, module: &Module, kernels: &[&WasmFuncInfo]) {
        let mut sorted: Vec<&WasmFuncInfo> = kernels.to_vec();
        sorted.sort_by(|a, b| a.name.cmp(&b.name));
        for _ in 0..6 {
            let mut changed = false;
            for info in &sorted {
                let StmtKind::FuncDef { body, .. } = &module.body[info.stmt_index].kind else {
                    continue;
                };
                let (ret, _, _, _) = self.np_body_return_repr(info, body);
                let mut map = self.np_body_reprs.borrow_mut();
                match ret {
                    Some(r) if r.is_element() => {
                        if map.get(&info.name) != Some(&r) {
                            map.insert(info.name.clone(), r);
                            changed = true;
                        }
                    }
                    _ => {
                        if map.remove(&info.name).is_some() {
                            changed = true;
                        }
                    }
                }
            }
            if !changed {
                break;
            }
        }
    }

    fn body_calls_named(body: &[Stmt], target: &str) -> bool {
        // #497: any call `target(...)` in any expression of any same-scope
        // statement (the exhaustive `walk` authority).
        let mut found = false;
        walk::walk_body_exprs(body, &mut |e| {
            if let ExprKind::Call { func, .. } = &e.kind {
                if matches!(&func.kind, ExprKind::Name(n) if n == target) {
                    found = true;
                }
            }
        });
        found
    }

    fn scan_locals_in_stmts(
        &self,
        stmts: &[Stmt],
        locals: &mut Vec<(String, WasmType)>,
        seen: &mut std::collections::HashSet<String>,
        ctx: &FuncContext,
    ) {
        // #497: every same-scope statement, in source order (the exhaustive
        // `walk` authority) — a local first bound inside a `try` body or a
        // handler was previously never declared (invalid WASM → JS fallback).
        walk::walk_stmts(stmts, &mut |stmt| {
            self.scan_locals_in_stmt(stmt, locals, seen, ctx)
        });
    }

    fn scan_locals_in_stmt(
        &self,
        stmt: &Stmt,
        locals: &mut Vec<(String, WasmType)>,
        seen: &mut std::collections::HashSet<String>,
        ctx: &FuncContext,
    ) {
        match &stmt.kind {
            StmtKind::Assign { targets, value } => {
                for t in targets {
                    match &t.kind {
                        ExprKind::Name(name) => {
                            if !seen.contains(name) {
                                let wt = self.infer_wasm_type_with_locals(value, locals, ctx);
                                locals.push((name.clone(), wt));
                                seen.insert(name.clone());
                            }
                        }
                        // Tuple-unpack target: pre-allocate each name local.
                        ExprKind::Tuple(elts) => {
                            // Try to type each binding from the value's tuple shape.
                            let val_ty = self.infer_wasm_type_with_locals(value, locals, ctx);
                            let elt_types: Vec<WasmType> = match val_ty {
                                WasmType::PtrTuple(ts) => ts,
                                _ => vec![WasmType::I64; elts.len()],
                            };
                            for (i, e) in elts.iter().enumerate() {
                                if let ExprKind::Name(name) = &e.kind {
                                    if !seen.contains(name) {
                                        let ty = if i < elt_types.len() {
                                            elt_types[i].clone()
                                        } else {
                                            WasmType::I64
                                        };
                                        locals.push((name.clone(), ty));
                                        seen.insert(name.clone());
                                    }
                                }
                            }
                        }
                        _ => {}
                    }
                }
            }
            StmtKind::AnnAssign {
                target, annotation, ..
            } => {
                if let ExprKind::Name(name) = &target.kind {
                    if !seen.contains(name) {
                        let ty = resolve_type(annotation);
                        let wt = to_wasm_type(&ty).unwrap_or(WasmType::I64);
                        locals.push((name.clone(), wt));
                        seen.insert(name.clone());
                    }
                }
            }
            StmtKind::For { target, iter, .. } => {
                if let ExprKind::Name(name) = &target.kind {
                    if !seen.contains(name) {
                        // For range() the loop var is i64; for list iteration
                        // we infer the element type from the iterable's literal
                        // shape (best-effort).
                        // #493a A1.7 (M1): the `for` target through the ONE engine,
                        // locals-aware. M0 keeps BASE's params-only typer LIVE (review B1)
                        // and records the A1 answer where it differs.
                        let var_ty = match self.prescan_for_iter_type(iter, locals, ctx) {
                            WasmType::PtrList(inner) => (*inner).clone(),
                            _ => WasmType::I64,
                        };
                        locals.push((name.clone(), var_ty));
                        seen.insert(name.clone());
                    }
                    // for-range temps
                    let stop_name = tmp_name("stop_", name);
                    if !seen.contains(&stop_name) {
                        locals.push((stop_name.clone(), WasmType::I64));
                        seen.insert(stop_name);
                    }
                    let step_name = tmp_name("step_", name);
                    if !seen.contains(&step_name) {
                        locals.push((step_name.clone(), WasmType::I64));
                        seen.insert(step_name);
                    }
                    // for-list temps
                    let i_name = tmp_name("for_i_", name);
                    if !seen.contains(&i_name) {
                        locals.push((i_name.clone(), WasmType::I32));
                        seen.insert(i_name);
                    }
                    let n_name = tmp_name("for_n_", name);
                    if !seen.contains(&n_name) {
                        locals.push((n_name.clone(), WasmType::I32));
                        seen.insert(n_name);
                    }
                    // fable r2: the iterated list's base pointer gets its OWN
                    // per-loop local (it used to live in the shared
                    // `str_temps[1]`, so a nested `for y in ys:` overwrote the
                    // outer loop's base and the outer loop then read `ys`).
                    let p_name = tmp_name("for_p_", name);
                    if !seen.contains(&p_name) {
                        locals.push((p_name.clone(), WasmType::I32));
                        seen.insert(p_name);
                    }
                    // for-range hidden counter: the user-visible loop variable
                    // is ASSIGNED from it each iteration, never used as the
                    // counter itself (see `emit_for_range`). Both `$for_p_` and
                    // `$for_c_` are declared for every `for` target regardless of
                    // loop kind (fable r3 NIT-1): one dead zero-initialised local
                    // per loop, never read; kept uniform so the declaration can
                    // never disagree with the emitter's range/list dispatch.
                    let c_name = tmp_name("for_c_", name);
                    if !seen.contains(&c_name) {
                        locals.push((c_name.clone(), WasmType::I64));
                        seen.insert(c_name);
                    }
                    // G3 C7: the trip-count form's counter, only for a `range` whose step is not
                    // a literal `±1` (a `±1` loop keeps its function's exact local layout), and
                    // only in a NON-frozen function (the frozen arm deleted by #493b Mb1a: a frozen function keeps the
                    // v0.2.9 lowering, so its local layout stays byte-identical too)
                    let tc_name = tmp_name("for_tc_", name);
                    if range_needs_tripcount(iter) && !seen.contains(&tc_name) {
                        locals.push((tc_name.clone(), WasmType::I64));
                        seen.insert(tc_name);
                    }
                }
            }
            // Nested bodies (for/while/if/try/…) are reached by
            // `walk::walk_stmts` in `scan_locals_in_stmts`.
            _ => {}
        }
    }

    /// Locals-aware type inference used by `scan_locals_in_stmt`. When
    /// resolving a `Name`, consult the partially-built `locals` slice
    /// (assignments earlier in source order) before falling back to
    /// the param-table / I64 path. Without this, an assignment like
    /// `s = sorted(nums)` would register `s` with element type `I64`
    /// regardless of what `nums` actually held — which is correct for
    /// integer lists but produces a type-mismatched WASM module for
    /// `[3.5, 1.25, ...]` (the load/store ops pick the wrong width).
    /// #493a A1: the locals pre-scan typer (`collect_locals`). A frozen function takes the
    /// quarantined BASE copy. M0 (plan §1 "no compiler behaviour change"; review B1 of
    /// traces/codex_runs/m0_opus_review.md): the LIVE answer is the BASE answer. The ONE
    /// engine's answer (A1.2/A1.3/A1.7) is computed alongside and, where it differs, recorded
    /// as an M1 pre-scan census row — it declares a local's WASM type, so it changes the
    /// admitted set (BASE's #364 fallbacks become WASM, with W2/W3 wrong values: `bs`, `bl`)
    /// and lands only with M1's A2/D2. With `numrepr_check` on, a LIVE answer that differs from
    /// BASE is a disagreement (the pre-scan lane of `numrepr_agreement`; its paired control is
    /// the `PRESCAN_A1_LIVE` mutant in `numrepr_controls`).
    fn infer_wasm_type_with_locals(
        &self,
        expr: &Expr,
        locals: &[(String, WasmType)],
        ctx: &FuncContext,
    ) -> WasmType {
        let base = self.infer_wasm_type_with_locals_legacy(expr, locals);
        self.prescan_answer(expr, base, || {
            self.infer_wasm_type_with_locals_a1(expr, locals, ctx)
        })
    }

    /// #493a M0 (review B1): the `for` target's iterable type in the locals pre-scan. BASE
    /// typed it with the params-only typer; that stays LIVE at M0 (a frozen function takes
    /// its quarantined copy), and the A1.7 locals-aware answer is recorded where it differs.
    fn prescan_for_iter_type(
        &self,
        iter: &Expr,
        locals: &[(String, WasmType)],
        ctx: &FuncContext,
    ) -> WasmType {
        let base = self.infer_wasm_type_from_expr_legacy(iter);
        self.prescan_answer(iter, base, || {
            self.infer_wasm_type_with_locals_a1(iter, locals, ctx)
        })
    }

    /// #493a M0: the pre-scan's live answer is `base`; `a1` (the M1 answer) is recorded when it
    /// differs. The `PRESCAN_A1_LIVE` test mutant installs the A1 answer instead.
    fn prescan_answer(
        &self,
        expr: &Expr,
        base: WasmType,
        a1: impl FnOnce() -> WasmType,
    ) -> WasmType {
        let a1 = a1();
        if a1 != base {
            self.numrepr_prescan_census.borrow_mut().insert(format!(
                "{}: prescan {} A1={:?} BASE={:?} @{:?}",
                self.cur_func.borrow(),
                expr_kind_name(expr),
                a1,
                base,
                expr.span
            ));
        }
        // M1: the A1 answer is LIVE (A1.2/A1.3/A1.7 land together with A2/D2, which refuse
        // every binding that would observe a changed type). The `PRESCAN_BASE_LIVE` test mutant
        // restores BASE (the M0 behaviour) for the paired admission control.
        if numrepr::mutant_prescan_base_live() {
            base
        } else {
            a1
        }
    }

    /// #493a A1 (the M1 pre-scan answer): the ONE engine with the partially built locals
    /// slice and the function's params as the environment (A1.3: BASE typed a `Name` here by
    /// scanning EVERY function's params). Recorded, not live, at M0.
    fn infer_wasm_type_with_locals_a1(
        &self,
        expr: &Expr,
        locals: &[(String, WasmType)],
        ctx: &FuncContext,
    ) -> WasmType {
        let repr = self.repr_of(
            expr,
            &LocalsEnv {
                locals,
                ctx,
                np: &ctx.np_reprs,
            },
        );
        match compute_type(repr) {
            Some(t) => t,
            None => {
                if repr == NumRepr::Mixed {
                    self.record_mixed(expr);
                }
                self.infer_wasm_type_with_locals_legacy(expr, locals)
            }
        }
    }

    /// The BASE locals-aware typer (pre-#493a): the `NonNum` / `Mixed` fallback of the
    /// live pre-scan typer. Pure BASE recursion.
    fn infer_wasm_type_with_locals_legacy(
        &self,
        expr: &Expr,
        locals: &[(String, WasmType)],
    ) -> WasmType {
        // Name → look in locals first.
        if let ExprKind::Name(name) = &expr.kind {
            if let Some((_, ty)) = locals.iter().find(|(n, _)| n == name) {
                return ty.clone();
            }
            // Fall through to the default Name path (params / I64
            // fallback). The default function handles all other expr
            // kinds, so recurse into it for non-Name expressions.
        }
        // Livermore finding (2026-07-10): a subscript READ takes the
        // container's ELEMENT type. Previously this fell through to the
        // I64 default, so `a = x[k]` on a float list declared an i64
        // local receiving an f64.load — invalid WASM (hit by 8/24 LFK
        // kernels: k02/k04/k10/k13/k14/k15/k17/k23).
        if let ExprKind::Subscript { value, index, .. } = &expr.kind {
            if !matches!(index.kind, ExprKind::Slice { .. }) {
                if let WasmType::PtrList(inner) =
                    self.infer_wasm_type_with_locals_legacy(value, locals)
                {
                    return (*inner).clone();
                }
            }
        }
        // Livermore finding (2026-07-10, part 2): BinOp/UnaryOp inference
        // must recurse through the LOCALS-AWARE path — `br = ar - px[k]`
        // where `ar` is an f64 local previously fell into the
        // params-or-I64 default and declared `br` as i64 receiving an
        // f64.sub (k10/k17/k23).
        if let ExprKind::BinOp { left, op, right } = &expr.kind {
            let lt = self.infer_wasm_type_with_locals_legacy(left, locals);
            let rt = self.infer_wasm_type_with_locals_legacy(right, locals);
            return match op {
                BinOp::Div => WasmType::F64,
                BinOp::Eq | BinOp::NotEq | BinOp::Lt | BinOp::LtEq | BinOp::Gt | BinOp::GtEq => {
                    WasmType::I32
                }
                BinOp::And | BinOp::Or => logic_result_type(&lt, &rt),
                _ => {
                    if lt == WasmType::F64 || rt == WasmType::F64 {
                        WasmType::F64
                    } else {
                        lt
                    }
                }
            };
        }
        if let ExprKind::UnaryOp { op, operand } = &expr.kind {
            return match op {
                UnaryOp::Not => WasmType::I32,
                _ => self.infer_wasm_type_with_locals_legacy(operand, locals),
            };
        }
        // For Call expressions, recurse for the argument types via the
        // locals-aware path so chained inference (`s = sorted(nums)`
        // then `t = sorted(s)`) propagates element types correctly.
        if let ExprKind::Call { func, args, .. } = &expr.kind {
            if let ExprKind::Name(name) = &func.kind {
                // #491 name-binding soundness: a user `def` shadows the builtin, so this
                // list-return inference must NOT fire for a user-shadowed `sorted`/
                // `filter` (else `v = sorted(xs)` with an eligible user `def sorted` gets
                // typed as the builtin's list-return and NEWLY demotes the caller into the
                // JS path). Keyed on the same `user_def_names` authority as the other two
                // inference paths.
                if matches!(name.as_str(), "sorted" | "filter")
                    && !self.user_def_names.contains(name.as_str())
                {
                    let lst_arg_idx = if name == "filter" { 1 } else { 0 };
                    if let Some(lst_arg) = args.get(lst_arg_idx) {
                        if let WasmType::PtrList(inner) =
                            self.infer_wasm_type_with_locals_legacy(lst_arg, locals)
                        {
                            return WasmType::PtrList(inner);
                        }
                    }
                }
            }
        }
        self.infer_wasm_type_from_expr_legacy(expr)
    }

    /// The BASE params-only typer (pre-#493a): reached only from
    /// `infer_wasm_type_with_locals_legacy`. A1.3: its `Name` arm scans EVERY function's
    /// params; the live engine never does.
    fn infer_wasm_type_from_expr_legacy(&self, expr: &Expr) -> WasmType {
        match &expr.kind {
            ExprKind::IntLiteral(_) => WasmType::I64,
            ExprKind::FloatLiteral(_) => WasmType::F64,
            ExprKind::BoolLiteral(_) => WasmType::I32,
            ExprKind::StringLiteral(_) => WasmType::Ptr,
            ExprKind::FString { .. } => WasmType::Ptr,
            // Step 2/3/4: collection literals — return full structural type so
            // locals carry element shape (needed for offset / size computation).
            ExprKind::Tuple(elts) => {
                let elt_types: Vec<WasmType> = elts
                    .iter()
                    .map(|e| self.infer_wasm_type_from_expr_legacy(e))
                    .collect();
                WasmType::PtrTuple(elt_types)
            }
            ExprKind::List(elts) => {
                let inner = if let Some(e) = elts.first() {
                    self.infer_wasm_type_from_expr_legacy(e)
                } else {
                    WasmType::I64
                };
                WasmType::PtrList(Box::new(inner))
            }
            ExprKind::Dict { .. } => {
                WasmType::PtrDict(Box::new(WasmType::Ptr), Box::new(WasmType::I64))
            }
            ExprKind::Lambda { params, body } => {
                // Derive closure signature exactly as collect_lambdas does.
                let wparams: Vec<(String, WasmType)> = params
                    .iter()
                    .map(|p| {
                        let ty = p
                            .annotation
                            .as_ref()
                            .map(|a| resolve_type(a))
                            .unwrap_or(Type::Int);
                        (p.name.clone(), to_wasm_type(&ty).unwrap_or(WasmType::I64))
                    })
                    .collect();
                let ret = Self::infer_lambda_return_type(body, &wparams);
                WasmType::PtrClosure {
                    params: wparams.into_iter().map(|(_, t)| t).collect(),
                    ret: ret.map(Box::new),
                }
            }
            ExprKind::ListComp { .. } => WasmType::PtrList(Box::new(WasmType::I64)),
            ExprKind::DictComp { .. } => {
                WasmType::PtrDict(Box::new(WasmType::Ptr), Box::new(WasmType::I64))
            }
            ExprKind::SetComp { .. } => WasmType::PtrList(Box::new(WasmType::I64)),
            ExprKind::BinOp { left, op, right } => {
                let lt = self.infer_wasm_type_from_expr_legacy(left);
                let rt = self.infer_wasm_type_from_expr_legacy(right);
                match op {
                    BinOp::Div => WasmType::F64, // Python true division always returns float
                    BinOp::Eq
                    | BinOp::NotEq
                    | BinOp::Lt
                    | BinOp::LtEq
                    | BinOp::Gt
                    | BinOp::GtEq => WasmType::I32,
                    // #485: `and`/`or` yield the deciding OPERAND (the JS
                    // `pyAnd`/`pyOr` contract), so the type is the join.
                    BinOp::And | BinOp::Or => logic_result_type(&lt, &rt),
                    _ => {
                        if lt == WasmType::F64 || rt == WasmType::F64 {
                            WasmType::F64
                        } else {
                            lt
                        }
                    }
                }
            }
            ExprKind::UnaryOp { op, operand } => match op {
                UnaryOp::Not => WasmType::I32,
                _ => self.infer_wasm_type_from_expr_legacy(operand),
            },
            ExprKind::Compare { .. } => WasmType::I32,
            ExprKind::Name(name) => {
                // Look up in func_info params
                for info in self.func_info.values() {
                    for (pname, ty) in &info.params {
                        if pname == name {
                            return to_wasm_type(ty).unwrap_or(WasmType::I64);
                        }
                    }
                }
                WasmType::I64
            }
            ExprKind::Call { func, args, .. } => {
                if let ExprKind::Name(name) = &func.kind {
                    // #491 name-binding soundness: a user `def` shadows the builtin (and
                    // any math-import alias), so a shadowed name's return type comes from
                    // the user function (the `_` arm), not the builtin's assumed type.
                    // Keyed on the FULL user-def set (mirrors emit_call).
                    let user_shadow = self.user_def_names.contains(name.as_str());
                    match name.as_str() {
                        "int" if !user_shadow => WasmType::I64,
                        "float" if !user_shadow => WasmType::F64,
                        "abs" | "min" | "max" if !user_shadow => WasmType::F64,
                        // Tier 6 HoF: map/filter/sorted return a list; reduce
                        // returns the accumulator type (≈ init's type).
                        "map" if !user_shadow => {
                            // Element type = lambda's ret type, if available.
                            let elem = if let Some(fn_arg) = args.first() {
                                if let WasmType::PtrClosure { ret, .. } =
                                    self.infer_wasm_type_from_expr_legacy(fn_arg)
                                {
                                    ret.map(|b| (*b).clone()).unwrap_or(WasmType::I64)
                                } else {
                                    WasmType::I64
                                }
                            } else {
                                WasmType::I64
                            };
                            WasmType::PtrList(Box::new(elem))
                        }
                        "filter" | "sorted" if !user_shadow => {
                            // Element type = input list's element type.
                            let elem = if let Some(lst_arg) =
                                args.get(if name == "filter" { 1 } else { 0 })
                            {
                                if let WasmType::PtrList(inner) =
                                    self.infer_wasm_type_from_expr_legacy(lst_arg)
                                {
                                    (*inner).clone()
                                } else {
                                    WasmType::I64
                                }
                            } else {
                                WasmType::I64
                            };
                            WasmType::PtrList(Box::new(elem))
                        }
                        "reduce" if !user_shadow => {
                            // Result is the accumulator type — same as init.
                            if let Some(init) = args.get(2) {
                                self.infer_wasm_type_from_expr_legacy(init)
                            } else {
                                WasmType::I64
                            }
                        }
                        _ => {
                            // #491: a user `def` shadows a math alias — consult the
                            // user function's return type FIRST when the name is a
                            // user shadow, before the math-alias f64 assumption.
                            if !user_shadow && self.math_aliases.contains_key(name) {
                                WasmType::F64
                            } else if let Some(info) = self.func_info.get(name.as_str()) {
                                to_wasm_type(&info.return_type).unwrap_or(WasmType::I64)
                            } else {
                                WasmType::I64
                            }
                        }
                    }
                } else {
                    WasmType::I64
                }
            }
            ExprKind::IfExpr { body, .. } => self.infer_wasm_type_from_expr_legacy(body),
            _ => WasmType::I64,
        }
    }

    // === Assignment (#515 r1: CPython evaluation order, ONE lowering) ===

    /// #515 r3: the function an emit-time refusal is recorded against — the enclosing
    /// TOP-LEVEL function (inside a lambda body `cur_func` is `<lambda N>`, which is never in
    /// `eligible`, so `demote` would no-op and a module holding the `unreachable` could ship).
    fn rejection_owner(&self) -> String {
        if refusal_owner_cur_func() {
            return self.cur_func.borrow().clone();
        }
        self.cur_owner.borrow().clone()
    }

    /// THE emit-time refusal authority (#515 r2/r3): a construct with no lowering (a store
    /// shape, an expression, a loop iterable, a builtin applied to a value it has no lowering
    /// for) refuses the enclosing function — record ONE reason and emit `unreachable`, never a
    /// placeholder value, a silent no-op store, or a skipped loop. The drain demotes the
    /// function to the CPython/JS path, so the `unreachable` never ships.
    fn refuse_at_emit(&self, reason: String, func: &mut Function) {
        let name = self.rejection_owner();
        #[cfg(test)]
        EMIT_REFUSAL_LOG.with(|l| l.borrow_mut().push((name.clone(), reason.clone())));
        if !self
            .typed_rejections
            .borrow()
            .iter()
            .any(|(n, _)| *n == name)
        {
            self.typed_rejections.borrow_mut().push((name, reason));
        }
        func.instruction(&Instruction::Unreachable);
    }

    /// Is `t` an array-element store target (1-D `a[i]` or 2-D `a[i, j]` / `a[i][j]`)? Its RHS
    /// is evaluated with the i64 overflow guard suppressed (the array slot WRAPS).
    fn is_array_elem_target(&self, t: &Expr, ctx: &FuncContext) -> bool {
        match &t.kind {
            ExprKind::Subscript { value, index, .. } => {
                self.array_2d_index(value, index, ctx).is_some()
                    || matches!(self.expr_type(value, ctx), WasmType::PtrArray { .. })
            }
            _ => false,
        }
    }

    /// #515 r1 (B1): THE assignment lowering, `t1 = t2 = … = value` in CPython's order:
    ///   1. the RHS `value` is evaluated ONCE, FIRST (a raise there stops the statement before
    ///      any target sub-expression runs: no premature IndexError, no premature side effect of
    ///      an index call);
    ///   2. then each target, LEFT TO RIGHT: its container, then its index (left to right), then
    ///      the bounds / type check, then the store of the held value (`emit_store`).
    ///
    /// A single plain-name target has no target sub-expression, so value → bind → set is
    /// already that order and keeps its direct lowering. Every other shape (subscript of a
    /// list / array / 2-D array / dict, nested `a[i][j]`, a call result `g()[i]`, tuple
    /// unpacking, chained targets) holds the value in the `StorePool` `asv` slot of its kind.
    /// `Assign`, `AnnAssign` with a value, and `AugAssign` on a subscript (via
    /// `emit_aug_subscript`) all route here.
    fn emit_assign(
        &self,
        targets: &[Expr],
        value: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        if let [t] = targets {
            if let ExprKind::Name(name) = &t.kind {
                let ty = self.expr_type(value, ctx);
                // A.4 A4-R: a str value into a str local takes the sealed lowering
                if ctx.str_kernel && ty == WasmType::Ptr {
                    return self.emit_str_assign(name, value, ctx, func);
                }
                let idx = ctx.get_or_alloc_local(name, ty.clone());
                self.emit_expr(value, ctx, func);
                // #493a A2 (B.4): Identity-or-Refuse into the local's slot.
                if let Some((_, slot)) = ctx.get_local(name) {
                    self.emit_bind(BindSite::Local, &ty, &slot, func);
                }
                func.instruction(&Instruction::LocalSet(idx));
                return;
            }
        }
        if assign_target_before_rhs() {
            // MUTANT (the pre-fix lowering): each target first, the RHS re-evaluated per target.
            for t in targets {
                self.emit_store(t, &StoreSrc::Inline(value), ctx, func);
            }
            return;
        }
        let array_target = targets.iter().any(|t| self.is_array_elem_target(t, ctx));
        if array_target && targets.len() > 1 {
            // One RHS cannot be both a wrapping array value and an exact Python value.
            return self.refuse_at_emit(
                "a chained assignment with an array-element target is not lowered on the WASM fast \
                 path (function stays on the CPython/JS path)"
                    .into(),
                func,
            );
        }
        let val_ty = self.expr_type(value, ctx);
        let Some((_, slot)) = ctx.store_slot("asv", &val_ty) else {
            debug_assert!(
                false,
                "store_pool_needed missed a store in `{}`",
                self.cur_func.borrow()
            );
            return self.refuse_at_emit(
                "internal: the ordered-store slot pool was not allocated for this assignment"
                    .into(),
                func,
            );
        };
        // #493b Mb1a: the RHS of an array-element store is evaluated like any value (the v0.2.9
        // `suppress_ovf` wrap mode is deleted: a weak Python int is range-checked at the store cell,
        // D6; an overflowing Int intermediate is channel O as anywhere else).
        let _ = array_target;
        self.emit_expr(value, ctx, func);
        func.instruction(&Instruction::LocalSet(slot));
        let src = StoreSrc::Local(slot, val_ty, self.repr_of(value, &CtxEnv { ctx: &*ctx }));
        for t in targets {
            self.emit_store(t, &src, ctx, func);
        }
    }

    /// The raw type of a store source.
    fn store_src_type(&self, src: &StoreSrc, ctx: &FuncContext) -> WasmType {
        match src {
            StoreSrc::Local(_, ty, _) | StoreSrc::TupleElem { ty, .. } => ty.clone(),
            StoreSrc::Inline(e) => self.expr_type(e, ctx),
        }
    }

    /// #493b: the REPR of a store source (the element store cell's key). A tuple element never
    /// holds an element value (the `TupleElem` bind refuses it), so its repr is its type's.
    fn store_src_repr(&self, src: &StoreSrc, ctx: &FuncContext) -> NumRepr {
        match src {
            StoreSrc::Local(_, _, r) => *r,
            StoreSrc::TupleElem { ty, .. } => NumRepr::of_wasm_type(ty),
            StoreSrc::Inline(e) => self.repr_of(e, &CtxEnv { ctx }),
        }
    }

    /// Push a store source's value (at the store).
    fn push_store_src(
        &self,
        src: &StoreSrc,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> WasmType {
        match src {
            StoreSrc::Local(l, ty, _) => {
                func.instruction(&Instruction::LocalGet(*l));
                ty.clone()
            }
            StoreSrc::TupleElem { ptr, offset, ty } => {
                func.instruction(&Instruction::LocalGet(*ptr));
                self.emit_load_at_offset(ty, *offset, func);
                ty.clone()
            }
            StoreSrc::Inline(e) => {
                ctx.sub_depth += 1;
                self.emit_expr(e, ctx, func);
                ctx.sub_depth -= 1;
                self.expr_type(e, ctx)
            }
        }
    }

    /// #515 r1: store an already-evaluated value into ONE target, evaluating the target's own
    /// sub-expressions (container, then index) now, left to right, then checking, then storing.
    /// Every target shape the WASM backend lowers is an arm here; any other shape REFUSES the
    /// function (never a silent no-op, the old `_ => {}`).
    fn emit_store(
        &self,
        target: &Expr,
        src: &StoreSrc,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        match &target.kind {
            ExprKind::Name(name) => {
                let ty = self.store_src_type(src, ctx);
                let idx = ctx.get_or_alloc_local(name, ty.clone());
                let site = if matches!(src, StoreSrc::TupleElem { .. }) {
                    BindSite::TupleElem // #493a A2 (B.8)
                } else {
                    BindSite::Local // #493a A2 (B.4)
                };
                self.push_store_src(src, ctx, func);
                if let Some((_, slot)) = ctx.get_local(name) {
                    self.emit_bind(site, &ty, &slot, func);
                }
                func.instruction(&Instruction::LocalSet(idx));
            }
            // Tier 5: tuple-target unpacking `a, b = t` (the value is a tuple pointer).
            ExprKind::Tuple(elts) => {
                let (ptr, val_ty) = match src {
                    StoreSrc::Local(l, t, _) => (*l, t.clone()),
                    _ => {
                        return self.refuse_at_emit(
                            "nested tuple unpacking is not lowered on the WASM fast path (function \
                             stays on the CPython/JS path)"
                                .into(),
                            func,
                        )
                    }
                };
                // Element types from the value (fall back: all i64 elements).
                let elt_types: Vec<WasmType> = match &val_ty {
                    WasmType::PtrTuple(ts) => ts.clone(),
                    _ => vec![WasmType::I64; elts.len()],
                };
                let mut offset: u32 = 0;
                for (i, t) in elts.iter().enumerate() {
                    let ty = elt_types.get(i).cloned().unwrap_or(WasmType::I64);
                    if !matches!(t.kind, ExprKind::Name(_) | ExprKind::Subscript { .. }) {
                        return self.refuse_at_emit(
                            format!(
                                "unpacking into a {} target is not lowered on the WASM fast path \
                                 (function stays on the CPython/JS path)",
                                expr_kind_name(t)
                            ),
                            func,
                        );
                    }
                    let esrc = StoreSrc::TupleElem {
                        ptr,
                        offset,
                        ty: ty.clone(),
                    };
                    self.emit_store(t, &esrc, ctx, func);
                    offset += ty.size_bytes();
                }
            }
            ExprKind::Subscript {
                value: container,
                index,
                optional: false,
            } => self.emit_subscript_store(container, index, src, ctx, func),
            _ => self.refuse_at_emit(
                format!(
                    "assignment to a {} target is not lowered on the WASM fast path (function stays \
                     on the CPython/JS path)",
                    expr_kind_name(target)
                ),
                func,
            ),
        }
    }

    /// `container[index] = <src>`: container, then index, then the bounds check, then the
    /// store (CPython's STORE_SUBSCR order, the RHS already evaluated by `emit_assign`).
    fn emit_subscript_store(
        &self,
        container: &Expr,
        index: &Expr,
        src: &StoreSrc,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        // M2b: 2-D element store `a[i, j] = v` / `a[i][j] = v`.
        if let Some((arr, i, j, dtype, form)) = self.array_2d_index(container, index, ctx) {
            let slot = self.emit_array_2d_check(arr, i, j, form, ctx, func);
            func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
            self.emit_index_oob(GenRaise::ArrayIndex, ctx, func);
            func.instruction(&Instruction::Else);
            self.emit_array_2d_addr(slot, dtype, func);
            // #493b Mb1a (D6 store cells): the value's REPR picks the store row (its guards and
            // conversions), never a compute-type coercion.
            let from = self.store_src_repr(src, ctx);
            let val_ty = self.push_store_src(src, ctx, func);
            self.emit_np_store(dtype, from, &val_ty, ctx, func);
            func.instruction(&Instruction::End);
            return;
        }
        let cont_ty = self.expr_type(container, ctx);
        match &cont_ty {
            WasmType::PtrList(elem_ty) => {
                // CVE-2026-15903 fix (F1): the store's UNCONDITIONAL, full-i64,
                // negative-normalizing bounds check; the store only on the in-bounds branch.
                let elem_size = elem_ty.size_bytes();
                let elem = (**elem_ty).clone();
                let (list_temp, idx_temp) = match ctx.sub_scratch.get(ctx.sub_depth) {
                    Some(&p) => p,
                    None => {
                        debug_assert!(false, "sub_scratch pool undersized (store)");
                        func.instruction(&Instruction::Unreachable);
                        return;
                    }
                };
                let (idx64_temp, len64_temp) = match ctx.sub_scratch_i64.get(ctx.sub_depth) {
                    Some(&p) => p,
                    None => {
                        debug_assert!(false, "sub_scratch_i64 pool undersized (store)");
                        func.instruction(&Instruction::Unreachable);
                        return;
                    }
                };
                // The list pointer (bump depth so nested reads in the container take their
                // own scratch), then the raw index -> shared normalize + bounds check.
                ctx.sub_depth += 1;
                self.emit_expr(container, ctx, func);
                ctx.sub_depth -= 1;
                func.instruction(&Instruction::LocalSet(list_temp));
                ctx.sub_depth += 1;
                self.emit_expr(index, ctx, func);
                ctx.sub_depth -= 1;
                let idx_ty = self.expr_type(index, ctx);
                self.emit_list_index_check(
                    list_temp, idx_temp, idx64_temp, len64_temp, &idx_ty, func,
                );
                // if oob { raise; skip store } else { store }
                func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
                self.emit_index_oob(GenRaise::ListAssignIndex, ctx, func);
                func.instruction(&Instruction::Else);
                // In-bounds address: ptr + 8 + i*elem_size.
                func.instruction(&Instruction::LocalGet(list_temp));
                func.instruction(&Instruction::I32Const(8));
                func.instruction(&Instruction::I32Add);
                func.instruction(&Instruction::LocalGet(idx_temp));
                if elem_size > 1 {
                    func.instruction(&Instruction::I32Const(elem_size as i32));
                    func.instruction(&Instruction::I32Mul);
                }
                func.instruction(&Instruction::I32Add);
                let val_ty = self.push_store_src(src, ctx, func);
                // #493a A2 (B.6): Identity-or-Refuse (no convert).
                self.emit_bind(BindSite::ListElem, &val_ty, &elem, func);
                match &elem {
                    WasmType::I64 => {
                        func.instruction(&Instruction::I64Store(MemArg {
                            offset: 0,
                            align: 3,
                            memory_index: 0,
                        }));
                    }
                    WasmType::F64 => {
                        func.instruction(&Instruction::F64Store(MemArg {
                            offset: 0,
                            align: 3,
                            memory_index: 0,
                        }));
                    }
                    _ => {
                        func.instruction(&Instruction::I32Store(MemArg {
                            offset: 0,
                            align: 2,
                            memory_index: 0,
                        }));
                    }
                }
                func.instruction(&Instruction::End);
            }
            WasmType::PtrArray { dtype, .. } => {
                // M2a-3 array store `out[i] = v`: address ptr + 16 + i*esize, the value
                // narrowed to the element width (the NumPy fixed-width WRAP; float32 demotes).
                let dtype = *dtype;
                let esize = dtype.size_bytes();
                let compute = array_elem_compute_type(dtype);
                let (arr_temp, idx_temp) = match ctx.sub_scratch.get(ctx.sub_depth) {
                    Some(&p) => p,
                    None => {
                        debug_assert!(false, "sub_scratch pool undersized (array store)");
                        func.instruction(&Instruction::Unreachable);
                        return;
                    }
                };
                let (idx64_temp, len64_temp) = match ctx.sub_scratch_i64.get(ctx.sub_depth) {
                    Some(&p) => p,
                    None => {
                        debug_assert!(false, "sub_scratch_i64 pool undersized (array store)");
                        func.instruction(&Instruction::Unreachable);
                        return;
                    }
                };
                ctx.sub_depth += 1;
                self.emit_expr(container, ctx, func);
                ctx.sub_depth -= 1;
                func.instruction(&Instruction::LocalSet(arr_temp));
                ctx.sub_depth += 1;
                self.emit_expr(index, ctx, func);
                ctx.sub_depth -= 1;
                let idx_ty = self.expr_type(index, ctx);
                self.emit_index_check_at(
                    arr_temp,
                    idx_temp,
                    idx64_temp,
                    len64_temp,
                    &idx_ty,
                    ARRAY_LEN_OFFSET,
                    func,
                );
                func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
                self.emit_index_oob(GenRaise::ArrayIndex, ctx, func);
                func.instruction(&Instruction::Else);
                // Address: ptr + 16 + i*esize.
                func.instruction(&Instruction::LocalGet(arr_temp));
                func.instruction(&Instruction::I32Const(ARRAY_ELEM_OFFSET as i32));
                func.instruction(&Instruction::I32Add);
                func.instruction(&Instruction::LocalGet(idx_temp));
                if esize > 1 {
                    func.instruction(&Instruction::I32Const(esize as i32));
                    func.instruction(&Instruction::I32Mul);
                }
                func.instruction(&Instruction::I32Add);
                // #493b Mb1a (D6 store cells): the value's REPR picks the store row (its guards
                // and conversions), never a compute-type coercion.
                let _ = compute;
                let from = self.store_src_repr(src, ctx);
                let val_ty = self.push_store_src(src, ctx, func);
                self.emit_np_store(dtype, from, &val_ty, ctx, func);
                func.instruction(&Instruction::End);
            }
            WasmType::PtrDict(_, _) => {
                // Dict subscript-set via the __dict.set_str import: handle, key, value.
                let Some(&idx) = self.import_indices.get("__dict_set_str") else {
                    return self.refuse_at_emit(
                        "a dict store without the dict runtime is not lowered on the WASM fast path \
                         (function stays on the CPython/JS path)"
                            .into(),
                        func,
                    );
                };
                self.emit_expr(container, ctx, func);
                self.emit_expr(index, ctx, func);
                let val_ty = self.push_store_src(src, ctx, func);
                if val_ty != WasmType::I64 {
                    self.emit_convert(&val_ty, &WasmType::I64, func);
                }
                func.instruction(&Instruction::Call(idx));
            }
            other => self.refuse_at_emit(
                format!(
                    "a subscript store into a {:?} value is not lowered on the WASM fast path \
                     (function stays on the CPython/JS path)",
                    other
                ),
                func,
            ),
        }
    }

    /// #515 r1 (B2): `t[i] op= v` in CPython's order — evaluate the container `t` and the index
    /// `i` ONCE (2-D: both axes) into the `StorePool` `augc` / `augi` / `augj` slots, then lower
    /// `$t[$i] = $t[$i] op v` through `emit_assign` over those slots: the load (with its
    /// IndexError) runs before `v`, `v` before the op, the store last — and no target
    /// sub-expression is evaluated twice (the old desugar re-ran `t` and `i` for the store).
    fn emit_aug_subscript(
        &self,
        target: &Expr,
        op: AugAssignOp,
        value: &Expr,
        span: Span,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let ExprKind::Subscript {
            value: container,
            index,
            optional,
        } = &target.kind
        else {
            return;
        };
        let bin_of = |t: &Expr| {
            Expr::new(
                ExprKind::BinOp {
                    left: Box::new(t.clone()),
                    op: aug_to_binop(op),
                    right: Box::new(value.clone()),
                },
                span,
            )
        };
        if aug_double_eval() {
            // MUTANT (the pre-fix #364 desugar): `t[i] = t[i] op v`, `t` and `i` evaluated twice.
            let bin = bin_of(target);
            return self.emit_assign(std::slice::from_ref(target), &bin, ctx, func);
        }
        if *optional {
            return self.refuse_at_emit(
                "an augmented assignment to an optional subscript is not lowered on the WASM fast \
                 path (function stays on the CPython/JS path)"
                    .into(),
                func,
            );
        }
        let (base, axes, form): (&Expr, Vec<&Expr>, Option<Index2dForm>) =
            match self.array_2d_index(container, index, ctx) {
                Some((arr, i, j, _, form)) => (arr, vec![i, j], Some(form)),
                None => (container.as_ref(), vec![index.as_ref()], None),
            };
        let name_expr = |n: String| Expr::new(ExprKind::Name(n), span);
        // The container, once.
        let base_ty = self.expr_type(base, ctx);
        self.emit_expr(base, ctx, func);
        let Some((c_name, c_idx)) = ctx.store_slot("augc", &base_ty) else {
            return self.refuse_at_emit(
                format!(
                    "internal: no ordered-store container slot for a {:?} augmented-assignment \
                     target",
                    base_ty
                ),
                func,
            );
        };
        func.instruction(&Instruction::LocalSet(c_idx));
        // Each index, once, left to right.
        let mut idx_names = Vec::new();
        for (k, ax) in axes.iter().enumerate() {
            let ax_ty = self.expr_type(ax, ctx);
            self.emit_expr(ax, ctx, func);
            let slot_base = if k == 0 { "augi" } else { "augj" };
            let Some((i_name, i_idx)) = ctx.store_slot(slot_base, &ax_ty) else {
                return self.refuse_at_emit(
                    format!(
                        "a {:?} subscript index in an augmented assignment is not lowered on the \
                         WASM fast path (function stays on the CPython/JS path)",
                        ax_ty
                    ),
                    func,
                );
            };
            func.instruction(&Instruction::LocalSet(i_idx));
            idx_names.push(name_expr(i_name));
            if k == 0 && form == Some(Index2dForm::Nested) && !nested_2d_eager_axes() {
                // #611: `a[i][j] op= v` loads `a[i]` (and raises) before `j` is evaluated. The
                // held store below is the tuple form over the held slots (no side effects left),
                // so the row check happens here, between the two axis expressions.
                self.emit_aug_axis0_check(c_idx, i_idx, &ax_ty, ctx, func);
            }
        }
        let index_expr = if idx_names.len() == 1 {
            idx_names.pop().unwrap()
        } else {
            Expr::new(ExprKind::Tuple(idx_names), span)
        };
        let held = Expr::new(
            ExprKind::Subscript {
                value: Box::new(name_expr(c_name)),
                index: Box::new(index_expr),
                optional: false,
            },
            span,
        );
        let bin = bin_of(&held);
        self.emit_assign(std::slice::from_ref(&held), &bin, ctx, func);
    }

    // === Statement emission ===

    fn emit_stmt(&self, stmt: &Stmt, ctx: &mut FuncContext, func: &mut Function) {
        // A.4 A4-O: str-kind stores, `x += t`, the str `for`, `xs.append(v)` (`str_ops::str_emit_stmt`)
        if ctx.str_kernel && self.str_emit_stmt(stmt, ctx, func) {
            return;
        }
        match &stmt.kind {
            // #515 r1 (B1/B2): every assignment form routes through the ONE ordered lowering.
            StmtKind::Assign { targets, value } => self.emit_assign(targets, value, ctx, func),

            StmtKind::AugAssign { target, op, value } => {
                if let ExprKind::Name(name) = &target.kind {
                    let rhs_ty = self.expr_type(value, ctx);
                    let bop = aug_to_binop(*op);
                    let slot = ctx.get_local(name);
                    if slot.is_none() {
                        // #515 r4: the statement was silently DROPPED (the typed check refuses it
                        // first: CPython raises UnboundLocalError / NameError).
                        self.refuse_at_emit(
                            format!(
                                "augmented assignment to `{name}`, which is not a local, has no WASM lowering; the function stays on the CPython/JS path"
                            ),
                            func,
                        );
                    } else if slot.as_ref().is_some_and(|(_, wt)| {
                        !self.op_row_at_emit(OpSite::Binary(bop), wt, Some(&rhs_ty), func)
                    }) {
                        // #515 r4: refused by the operator table (`k <<= n` of a float, `n @= 2`).
                    } else if let Some((idx, wt)) = slot.clone() {
                        // #515 r4: `a op= v` of an immutable number IS `a = a op v` (a Name target
                        // has no sub-expression to double-evaluate): ONE operator lowering
                        // (`emit_binop`), then the A2 bind into the local's slot. The separate
                        // aug lowering diverged (`a: int; a += True` emitted an i64 op on an i32).
                        let bin = Expr::new(
                            ExprKind::BinOp {
                                left: Box::new(target.clone()),
                                op: bop,
                                right: Box::new(value.clone()),
                            },
                            stmt.span,
                        );
                        let ty = self.expr_type(&bin, ctx);
                        self.emit_binop(target, bop, value, ctx, func);
                        self.emit_bind(BindSite::AugLocal, &ty, &wt, func);
                        func.instruction(&Instruction::LocalSet(idx));
                    }
                } else if matches!(&target.kind, ExprKind::Subscript { .. }) {
                    // #364 (a subscript `t[i] op= v` was once silently DROPPED) + #515 r1 B2
                    // (its desugar evaluated the container and index TWICE).
                    self.emit_aug_subscript(target, *op, value, stmt.span, ctx, func);
                } else {
                    self.refuse_at_emit(
                        format!(
                            "augmented assignment to a {} target is not lowered on the WASM fast path \
                             (function stays on the CPython/JS path)",
                            expr_kind_name(target)
                        ),
                        func,
                    );
                }
            }

            StmtKind::AnnAssign {
                target,
                annotation,
                value,
            } => {
                if let ExprKind::Name(name) = &target.kind {
                    let ty = resolve_type(annotation);
                    let wt = to_wasm_type(&ty).unwrap_or(WasmType::I64);
                    let idx = ctx.get_or_alloc_local(name, wt.clone());
                    if let Some(val) = value {
                        self.emit_expr(val, ctx, func);
                        let val_type = self.expr_type(val, ctx);
                        // #493a A2 (B.4): the value binds into the LOCAL's slot.
                        let slot = ctx.get_local(name).map(|(_, t)| t).unwrap_or(wt);
                        self.emit_bind(BindSite::AnnLocal, &val_type, &slot, func);
                        func.instruction(&Instruction::LocalSet(idx));
                    }
                } else if let Some(val) = value {
                    // #515 r1: `t[i]: T = v` IS the store `t[i] = v` (the annotation of a
                    // non-name target is never evaluated in a function body). It was silently
                    // DROPPED (CPython performs the store).
                    if !ann_subscript_drop() {
                        self.emit_assign(std::slice::from_ref(target), val, ctx, func);
                    }
                } else {
                    // CPython evaluates the container / index of a bare `t[i]: T`; not lowered.
                    self.refuse_at_emit(
                        "an annotation-only statement on a non-name target is not lowered on the WASM \
                         fast path (function stays on the CPython/JS path)"
                            .into(),
                        func,
                    );
                }
            }

            StmtKind::Return(val)
                if ctx.str_kernel
                    && matches!(ctx.return_type, Some(WasmType::Ptr | WasmType::OptStr)) =>
            {
                self.emit_str_return(val.as_ref(), ctx, func);
            }
            StmtKind::Return(val) => {
                if let Some(v) = val {
                    self.emit_expr(v, ctx, func);
                    // Coerce to return type if needed
                    let expr_ty = self.expr_type(v, ctx);
                    if let Some(ret_ty) = ctx.return_type.clone() {
                        // #493a D2 (B.1): Identity-or-Refuse; `emit_return_coerce` is gone.
                        self.emit_bind(BindSite::HostReturn, &expr_ty, &ret_ty, func);
                    }
                }
                func.instruction(&Instruction::Return);
            }

            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                self.emit_if(test, body, elif_clauses, else_body, ctx, func);
            }

            StmtKind::While {
                test,
                body,
                else_body,
            } => {
                // block $break              ; `break` targets this (skips else)
                //   [block $normal]         ; only with an `else` clause
                //     loop $continue
                //       <test>; i32.eqz; br_if $normal (or $break w/o else)
                //       <body>
                //       br $continue
                //     end
                //   [end]
                //   [<else body>]           ; runs on NORMAL exit only —
                // end                       ; a `break` branches PAST it
                // B1: label depths are computed via the label stack, not
                // hardcoded, so break/continue in the body are correct at
                // any nesting depth (under if/try/nested loops).
                // Loop-`else` (B1 family): the else body runs when the loop
                // exits because the test became false, and is SKIPPED by
                // `break` — standard Python semantics. The normal-exit test
                // branches to the inner $normal block (falling into the else
                // body), while `break` targets the outer $break block.
                let has_else = else_body.is_some();
                let break_abs = ctx.push_label();
                func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty));
                let normal_abs = if has_else {
                    let n = ctx.push_label();
                    func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty));
                    n
                } else {
                    break_abs
                };
                let continue_abs = ctx.push_label();
                func.instruction(&Instruction::Loop(wasm_encoder::BlockType::Empty));
                ctx.loop_labels.push(LoopLabels {
                    break_abs,
                    continue_abs, // while: continue re-tests at the loop header
                });

                self.emit_condition(test, ctx, func);
                func.instruction(&Instruction::I32Eqz);
                func.instruction(&Instruction::BrIf(ctx.br_depth_to(normal_abs)));

                for s in body {
                    self.emit_stmt(s, ctx, func);
                }

                func.instruction(&Instruction::Br(ctx.br_depth_to(continue_abs)));
                ctx.loop_labels.pop();
                func.instruction(&Instruction::End); // end loop
                ctx.pop_label();
                if let Some(else_b) = else_body {
                    func.instruction(&Instruction::End); // end $normal block
                    ctx.pop_label();
                    // loop_labels was popped above, so a `break` inside the
                    // else body correctly binds to an OUTER loop (CPython).
                    for s in else_b {
                        self.emit_stmt(s, ctx, func);
                    }
                }
                func.instruction(&Instruction::End); // end block
                ctx.pop_label();
            }

            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                ..
            } => {
                // range() vs collection iteration. #491: a user `def range` SHADOWS
                // the builtin — it is NOT the builtin range loop (admission already
                // refuses a for-loop over a user-shadowed iterator, so this is
                // defense-in-depth to never lower a user shadow as builtin range).
                let is_range = matches!(
                    &iter.kind,
                    ExprKind::Call { func: callee, .. }
                        if matches!(&callee.kind, ExprKind::Name(n)
                            if n == "range"
                                && !self.user_def_names.contains(n.as_str())
                                && ctx.get_local(n).is_none())
                );
                if is_range && self.engine.is_some() && self.range_has_float_bound(iter, ctx) {
                    self.emit_for_range_float_raise(iter, ctx, func);
                } else if is_range {
                    self.emit_for_range(target, iter, body, else_body, ctx, func);
                } else if matches!(self.expr_type(iter, ctx), WasmType::PtrList(_)) {
                    self.emit_for_list(target, iter, body, else_body, ctx, func);
                } else {
                    // #515 r3: neither the builtin `range(...)` nor a list. This used to fall
                    // back to the range lowering, which read ANY call's arguments as range bounds
                    // (`for i in abs(n)` looped n times; CPython: TypeError) and silently skipped
                    // the loop for every other iterable (`for i in n`, a name bound to `range`).
                    self.refuse_at_emit(
                        "a `for` over a value that is neither a builtin `range(...)` call nor a list has no WASM lowering; the function stays on the CPython/JS path".into(),
                        func,
                    );
                }
            }

            StmtKind::Break => {
                // B1: branch to the nearest enclosing loop's break block,
                // with the relative depth computed from the label stack —
                // correct under any intervening if/try/nested blocks (the
                // old hardcoded Br(1) assumed break sat DIRECTLY in the
                // loop body and miscompiled otherwise).
                if let Some(labels) = ctx.loop_labels.last().copied() {
                    func.instruction(&Instruction::Br(ctx.br_depth_to(labels.break_abs)));
                } else {
                    // `break` outside a loop is a Python SyntaxError; the
                    // parser rejects it upstream. Trap defensively rather
                    // than emit a wild branch.
                    func.instruction(&Instruction::Unreachable);
                }
            }

            StmtKind::Continue => {
                // B1: branch to the nearest enclosing loop's continue label
                // (loop header for while; body-end block for for-loops so
                // the increment still runs), depth from the label stack.
                if let Some(labels) = ctx.loop_labels.last().copied() {
                    func.instruction(&Instruction::Br(ctx.br_depth_to(labels.continue_abs)));
                } else {
                    func.instruction(&Instruction::Unreachable);
                }
            }

            StmtKind::Pass => {
                func.instruction(&Instruction::Nop);
            }

            StmtKind::Expr(expr) => {
                // Expression statement: emit and drop result if any
                self.emit_expr(expr, ctx, func);
                let ty = self.expr_type(expr, ctx);
                // Drop the result (it's on the stack but unused)
                if ty != WasmType::I32 || !matches!(expr.kind, ExprKind::Call { .. }) {
                    // For calls that return void, nothing to drop
                    // Otherwise drop the value
                    func.instruction(&Instruction::Drop);
                }
            }

            // Tier 7: error handling
            StmtKind::Raise(Some(exc), _) => {
                self.emit_raise(exc, ctx, func);
            }
            StmtKind::Assert { test, .. } => {
                // assert cond  â†’  if not cond: raise AssertionError
                self.emit_condition(test, ctx, func);
                func.instruction(&Instruction::I32Eqz);
                func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
                self.emit_class_raise(
                    exception_code("AssertionError").unwrap(),
                    crate::err_ledger::RaiseProv::Assert(stmt.span),
                    ctx,
                    func,
                );
                func.instruction(&Instruction::End);
            }
            StmtKind::Try { body, handlers, .. } => {
                self.emit_try(body, handlers, ctx, func);
            }

            // #497: EXHAUSTIVE — every kind below is refused at admission
            // (`pyths_hir::wasm_analysis::check_stmt`: nested def/class,
            // import, global/nonlocal, del, with, match, bare `raise`) and so
            // never reaches codegen. Listing them (no `_ =>`) makes a newly
            // admitted statement kind a compile error here instead of a
            // silently dropped statement.
            StmtKind::Raise(None, _)
            | StmtKind::FuncDef { .. }
            | StmtKind::ClassDef { .. }
            | StmtKind::Import { .. }
            | StmtKind::ImportSideEffect(_)
            | StmtKind::ImportFrom { .. }
            | StmtKind::Global(_)
            | StmtKind::Nonlocal(_)
            | StmtKind::Del(_)
            | StmtKind::With { .. }
            | StmtKind::Match { .. } => {}
        }
    }

    /// e5rows M4 (engine modules): does the `range(...)` call `iter` have a statically float argument?
    fn range_has_float_bound(&self, iter: &Expr, ctx: &FuncContext) -> bool {
        matches!(&iter.kind, ExprKind::Call { args, .. }
            if args.iter().any(|a| self.static_value_type(a, ctx) == WasmType::F64))
    }

    /// e5rows M4 (engine modules): `for t in range(a, ...)` with a float argument. CPython evaluates the
    /// arguments left to right, then `Objects/rangeobject.c::range_from_array` converts start / stop with
    /// `PyNumber_Index` (and the step in `validate_step`, before its zero test): a float argument raises
    /// TypeError there, whatever the other arguments are. So: evaluate each argument (its own raises first),
    /// drop it, raise TypeError (channel E). The loop never runs; the engine's rerun of the row gives CPython's
    /// own exception and message.
    fn emit_for_range_float_raise(&self, iter: &Expr, ctx: &mut FuncContext, func: &mut Function) {
        if let ExprKind::Call { args, .. } = &iter.kind {
            for a in args {
                self.emit_expr(a, ctx, func);
                func.instruction(&Instruction::Drop);
            }
        }
        #[cfg(feature = "test-faults")]
        if crate::test_faults::active().as_deref() == Some("engine_range_float_no_raise") {
            return; // the paired control: the loop is skipped and the function computes on (a value, no raise)
        }
        self.emit_generated_raise(GenRaise::RangeFloatArg, ctx, func);
    }

    /// Emit a `raise X` statement: set __err_code (and optionally __err_msg),
    /// emit a sentinel value of the function's return type, then return.
    fn emit_raise(&self, exc: &Expr, ctx: &mut FuncContext, func: &mut Function) {
        // Extract exception name and optional message argument.
        let (name, msg_arg): (&str, Option<&Expr>) = match &exc.kind {
            ExprKind::Name(n) => (n.as_str(), None),
            ExprKind::Call {
                func: callee, args, ..
            } => {
                let n = if let ExprKind::Name(n) = &callee.kind {
                    n.as_str()
                } else {
                    "Exception"
                };
                let m = args.first();
                (n, m)
            }
            _ => ("Exception", None),
        };
        // (Unreachable fallback: admission only lets built-in / registered user
        // classes reach a raise. It is the generic `Exception`, never another type.)
        let code = exception_code(name)
            .or_else(|| self.custom_exceptions.get(name).copied())
            .or_else(|| exception_code("Exception"))
            .expect("Exception has a code");
        // #565: a raise in an ENGINE helper (`engine::helper_source`, moved into `ENGINE_NS`, a namespace no user
        // name can spell) is the compiler's stand-in for CPython's own raise on a missing value, not a user raise:
        // it sets its generated code (CPython's class, a value-dependent message), never the class code. The test
        // is `engine::is_engine_helper` (the ONE helper predicate, spelling-aware), so the K2NS pre-fix-spelling
        // control still emits the same bytes as the fixed spelling.
        let (code, prov) =
            if self.engine.is_some() && crate::engine::is_engine_helper(&self.cur_func.borrow()) {
                match name {
                    "TypeError" => (
                        GenRaise::EngineMissingType.code(),
                        crate::err_ledger::RaiseProv::Generated(GenRaise::EngineMissingType),
                    ),
                    "AttributeError" => (
                        GenRaise::EngineMissingAttr.code(),
                        crate::err_ledger::RaiseProv::Generated(GenRaise::EngineMissingAttr),
                    ),
                    _ => (code, crate::err_ledger::RaiseProv::User(exc.span)),
                }
            } else {
                (code, crate::err_ledger::RaiseProv::User(exc.span))
            };

        // If a message argument is present and the module has string
        // infrastructure, evaluate it and stash the ptr in __err_msg.
        if let Some(m) = msg_arg {
            if self.needs_strings && self.needs_errors {
                let mt = self.expr_type(m, ctx);
                if let ExprKind::StringLiteral(text) = &m.kind {
                    // the message channel reads the pooled `[len][bytes]` record (never a view)
                    if let Some(&offset) = self.string_dedup.get(text.as_str()) {
                        func.instruction(&Instruction::I32Const(offset as i32));
                        func.instruction(&Instruction::GlobalSet(self.err_msg_global_idx));
                    }
                } else if matches!(mt, WasmType::Ptr) && !ctx.str_kernel {
                    self.emit_expr(m, ctx, func);
                    func.instruction(&Instruction::GlobalSet(self.err_msg_global_idx));
                }
            }
        }

        // #585 round 7 (R7-1): the raise reads its class now (`LOAD_GLOBAL` then `do_raise`)
        self.emit_exc_note(code, func);
        self.emit_class_raise(code, prov, ctx, func);
    }

    /// CVE-2026-15903 fix — the shared, UNCONDITIONAL list-subscript bounds
    /// check + Python negative-index normalization.
    ///
    /// On entry the raw index value (of `idx_ty`) is on top of the stack and
    /// `list_temp` (i32) holds the list base pointer. On exit:
    ///   * `idx_temp` (i32) holds the validated element index (only meaningful
    ///     on the in-bounds path), and
    ///   * a single i32 `cond` is left on the stack, nonzero exactly when the
    ///     (normalized) index is out of range.
    ///
    /// The index is kept at full i64 width through the whole check, so an index
    /// that would `i32.wrap_i64` back in-range (`a[2**32]`) can no longer slip
    /// past it (F3). Negative indices are normalized from the end the way
    /// CPython does (`a[-1]` → `a[len-1]`) rather than being rejected or landing
    /// on the list header (F5). Because the surviving index satisfies
    /// `0 <= i < len` against the *true* stored length, the later
    /// `i * elem_size` address math cannot i32-wrap into another object (F4).
    /// `(idx64_temp, len64_temp)` are the caller's per-`sub_depth` i64 scratch
    /// pair, so nested reads never clobber this level's index/length.
    fn emit_list_index_check(
        &self,
        list_temp: u32,
        idx_temp: u32,
        idx64_temp: u32,
        len64_temp: u32,
        idx_ty: &WasmType,
        func: &mut Function,
    ) {
        self.emit_index_check_at(list_temp, idx_temp, idx64_temp, len64_temp, idx_ty, 0, func);
    }

    /// The shared normalize+bounds check, parameterized by the byte offset of
    /// the length header: **0** for a list (`[len:i32][cap:i32][elems…]`) and
    /// **8** for an M2a-3 array (`[dtype][ndim][shape0:i32]…`, shape0 @ +8).
    #[allow(clippy::too_many_arguments)]
    fn emit_index_check_at(
        &self,
        list_temp: u32,
        idx_temp: u32,
        idx64_temp: u32,
        len64_temp: u32,
        idx_ty: &WasmType,
        len_offset: u32,
        func: &mut Function,
    ) {
        // Raw index -> i64 (no narrowing yet).
        if *idx_ty != WasmType::I64 {
            self.emit_convert(idx_ty, &WasmType::I64, func);
        }
        func.instruction(&Instruction::LocalSet(idx64_temp));
        // len -> i64 (the length header is a non-negative i32).
        func.instruction(&Instruction::LocalGet(list_temp));
        func.instruction(&Instruction::I32Load(MemArg {
            offset: len_offset as u64,
            align: 2,
            memory_index: 0,
        }));
        func.instruction(&Instruction::I64ExtendI32U);
        func.instruction(&Instruction::LocalSet(len64_temp));
        // Python negative normalization: if idx < 0 { idx += len }.
        func.instruction(&Instruction::LocalGet(idx64_temp));
        func.instruction(&Instruction::I64Const(0));
        func.instruction(&Instruction::I64LtS);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        func.instruction(&Instruction::LocalGet(idx64_temp));
        func.instruction(&Instruction::LocalGet(len64_temp));
        func.instruction(&Instruction::I64Add);
        func.instruction(&Instruction::LocalSet(idx64_temp));
        func.instruction(&Instruction::End);
        // Narrowed element index for the in-bounds path (exact once 0<=i<len).
        func.instruction(&Instruction::LocalGet(idx64_temp));
        func.instruction(&Instruction::I32WrapI64);
        func.instruction(&Instruction::LocalSet(idx_temp));
        // cond = (idx64 < 0) | (idx64 >= len64), all at full i64 width.
        func.instruction(&Instruction::LocalGet(idx64_temp));
        func.instruction(&Instruction::I64Const(0));
        func.instruction(&Instruction::I64LtS);
        func.instruction(&Instruction::LocalGet(idx64_temp));
        func.instruction(&Instruction::LocalGet(len64_temp));
        func.instruction(&Instruction::I64GeS);
        func.instruction(&Instruction::I32Or);
    }

    /// Emit the out-of-bounds arm of a list-subscript bounds check. Either
    /// raises a catchable `IndexError` (when the module carries error infra) or
    /// traps (`unreachable`) — both are memory-safe and never touch the OOB
    /// address. A trap is caught by the glue's `WebAssembly.RuntimeError`
    /// fallback net and re-run on the exact JS twin, so the observable result is
    /// still Python's `IndexError`.
    /// `site` is the generated-raise entry of the container's own CPython message (#565): a list load
    /// (`list_item`), a list store (`list_ass_item`) or an array subscript (NumPy's value-dependent text).
    fn emit_index_oob(&self, site: GenRaise, ctx: &FuncContext, func: &mut Function) {
        if self.needs_errors {
            self.emit_generated_raise(site, ctx, func);
        } else {
            func.instruction(&Instruction::Unreachable);
        }
    }

    /// M2b: recognize a 2-D array element access from a subscript's `value` and
    /// `index` parts, in EITHER admitted form, and return the normalized
    /// `(array_expr, row_index_expr, col_index_expr, dtype)`:
    ///   * `a[i, j]` — `value` is a 2-D `PtrArray`, `index` is a 2-tuple; or
    ///   * `a[i][j]` — `value` is itself a subscript `a[i]` over a 2-D
    ///     `PtrArray` with a single (non-tuple) inner index, `index` is `j`.
    ///
    /// Returns `None` for any 1-D access, a non-2-D container, or a shape read.
    /// A bare 2-D row (`a[i]` as a value) is refused at admission (G3), so it
    /// never reaches codegen as a standalone value.
    ///
    /// #611: the returned [`Index2dForm`] keeps the SOURCE form, because the two
    /// forms have different CPython evaluation orders (see the enum); every
    /// lowering that evaluates the axes reads it.
    fn array_2d_index<'a>(
        &self,
        value: &'a Expr,
        index: &'a Expr,
        ctx: &FuncContext,
    ) -> Option<(&'a Expr, &'a Expr, &'a Expr, ArrayDtype, Index2dForm)> {
        // `a[i, j]` — tuple index on a 2-D array.
        if let ExprKind::Tuple(elts) = &index.kind {
            if elts.len() == 2 {
                if let WasmType::PtrArray { dtype, ndim: 2 } = self.expr_type(value, ctx) {
                    return Some((value, &elts[0], &elts[1], dtype, Index2dForm::Tuple));
                }
            }
            return None;
        }
        // `a[i][j]` — nested single-index subscript on a 2-D array.
        if let ExprKind::Subscript {
            value: inner_arr,
            index: i,
            ..
        } = &value.kind
        {
            if !matches!(i.kind, ExprKind::Tuple(_)) {
                if let WasmType::PtrArray { dtype, ndim: 2 } = self.expr_type(inner_arr, ctx) {
                    return Some((inner_arr, i, index, dtype, Index2dForm::Nested));
                }
            }
        }
        None
    }

    /// #611: raise `IndexError` NOW when the axis-0 (row) check failed -- the nested form's
    /// `a[i]` subscription, which CPython completes (and raises in) before it evaluates `j`.
    /// Consumes the out-of-bounds boolean `emit_index_check_at` left on the stack. A raise
    /// leaves the current point (`br` to the try's dispatch, or `return`), so nothing of `j`
    /// runs; the caller's combined `i_oob | j_oob` check stays as the memory-safety backstop.
    fn emit_axis0_raise_now(&self, ctx: &FuncContext, func: &mut Function) {
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        self.emit_index_oob(GenRaise::ArrayIndex, ctx, func);
        func.instruction(&Instruction::End);
    }

    /// #611: the augmented nested form's row check -- the array pointer and the axis-0 index
    /// are already held in the ordered-store slots `arr_local` / `idx_local`; normalize and
    /// bounds-check the index against shape0 (the same `emit_index_check_at` authority as every
    /// subscript) and raise now when it is out of range. The scratch is this depth's 2-D slot:
    /// the check completes before `j` (which may itself use that slot) is emitted.
    fn emit_aug_axis0_check(
        &self,
        arr_local: u32,
        idx_local: u32,
        idx_ty: &WasmType,
        ctx: &FuncContext,
        func: &mut Function,
    ) {
        let Some(&[_, iidx_t, _, _, n0, l0, _, _]) = ctx.sub_scratch_2d.get(ctx.sub_depth) else {
            debug_assert!(
                false,
                "sub_scratch_2d pool undersized (2-D augmented store)"
            );
            func.instruction(&Instruction::Unreachable);
            return;
        };
        func.instruction(&Instruction::LocalGet(idx_local));
        self.emit_index_check_at(arr_local, iidx_t, n0, l0, idx_ty, ARRAY_LEN_OFFSET, func);
        self.emit_axis0_raise_now(ctx, func);
    }

    /// Emit the two-axis bounds check for a 2-D access: evaluate `arr` → the
    /// slot's `arr` local; evaluate `i`, negative-normalize + bounds-check
    /// against shape0 (rows, @+8) → `iidx`; evaluate `j`, likewise against
    /// shape1 (cols, @+12) → `jidx`; leave the COMBINED out-of-bounds boolean
    /// (`i_oob | j_oob`) on the stack. Sub-expressions are emitted at
    /// `sub_depth + 1` so a nested 2-D access takes a different scratch slot.
    ///
    /// #611: in the NESTED form `a[i][j]` the axis-0 check raises before `j` is
    /// evaluated (CPython's `a[i]` subscription); the TUPLE form `a[i, j]`
    /// evaluates both axes first (CPython builds the tuple), then the one check.
    fn emit_array_2d_check(
        &self,
        arr: &Expr,
        i: &Expr,
        j: &Expr,
        form: Index2dForm,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> [u32; 8] {
        let slot = match ctx.sub_scratch_2d.get(ctx.sub_depth) {
            Some(&s) => s,
            None => {
                debug_assert!(false, "sub_scratch_2d pool undersized (2-D array access)");
                func.instruction(&Instruction::Unreachable);
                [0u32; 8]
            }
        };
        let [arr_t, iidx_t, jidx_t, oob_t, n0, l0, n1, l1] = slot;
        // arr pointer.
        ctx.sub_depth += 1;
        self.emit_expr(arr, ctx, func);
        ctx.sub_depth -= 1;
        func.instruction(&Instruction::LocalSet(arr_t));
        // i axis (rows, shape0 @+8).
        ctx.sub_depth += 1;
        self.emit_expr(i, ctx, func);
        ctx.sub_depth -= 1;
        let i_ty = self.expr_type(i, ctx);
        self.emit_index_check_at(arr_t, iidx_t, n0, l0, &i_ty, ARRAY_LEN_OFFSET, func);
        if form == Index2dForm::Nested && !nested_2d_eager_axes() {
            func.instruction(&Instruction::LocalTee(oob_t));
            self.emit_axis0_raise_now(ctx, func);
        } else {
            func.instruction(&Instruction::LocalSet(oob_t));
        }
        // j axis (cols, shape1 @+12).
        ctx.sub_depth += 1;
        self.emit_expr(j, ctx, func);
        ctx.sub_depth -= 1;
        let j_ty = self.expr_type(j, ctx);
        self.emit_index_check_at(arr_t, jidx_t, n1, l1, &j_ty, ARRAY_COLS_OFFSET, func);
        // combined OOB = i_oob | j_oob.
        func.instruction(&Instruction::LocalGet(oob_t));
        func.instruction(&Instruction::I32Or);
        slot
    }

    /// Push the in-bounds byte address of a 2-D element onto the stack:
    /// `arr + 16 + (iidx*ncols + jidx)*esize`, with `ncols = shape1 @+12`
    /// (row-major, C-contiguous). `iidx`/`jidx` are the narrowed, already
    /// bounds-checked axis indices from `emit_array_2d_check`.
    fn emit_array_2d_addr(&self, slot: [u32; 8], dtype: ArrayDtype, func: &mut Function) {
        let [arr_t, iidx_t, jidx_t, ..] = slot;
        let esize = dtype.size_bytes();
        // linear index = iidx*ncols + jidx
        func.instruction(&Instruction::LocalGet(iidx_t));
        func.instruction(&Instruction::LocalGet(arr_t));
        func.instruction(&Instruction::I32Load(MemArg {
            offset: ARRAY_COLS_OFFSET as u64,
            align: 2,
            memory_index: 0,
        }));
        func.instruction(&Instruction::I32Mul);
        func.instruction(&Instruction::LocalGet(jidx_t));
        func.instruction(&Instruction::I32Add);
        // byte address = arr + 16 + linear*esize
        if esize > 1 {
            func.instruction(&Instruction::I32Const(esize as i32));
            func.instruction(&Instruction::I32Mul);
        }
        func.instruction(&Instruction::LocalGet(arr_t));
        func.instruction(&Instruction::I32Const(ARRAY_ELEM_OFFSET as i32));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::I32Add);
    }

    /// Emit a 2-D element LOAD `a[i, j]` / `a[i][j]` onto the i64/f64 compute
    /// stack (row-major, width-correct, both axes bounds-checked).
    #[allow(clippy::too_many_arguments)]
    fn emit_array_2d_load(
        &self,
        arr: &Expr,
        i: &Expr,
        j: &Expr,
        dtype: ArrayDtype,
        form: Index2dForm,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let compute = array_elem_compute_type(dtype);
        let slot = self.emit_array_2d_check(arr, i, j, form, ctx, func);
        let result_vt = compute.to_val_type();
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Result(result_vt)));
        self.emit_index_oob(GenRaise::ArrayIndex, ctx, func);
        if self.needs_errors && ctx.in_try() {
            self.emit_sentinel_for(&Some(compute.clone()), func);
        }
        func.instruction(&Instruction::Else);
        self.emit_array_2d_addr(slot, dtype, func);
        emit_array_elem_load(dtype, func);
        func.instruction(&Instruction::End);
    }

    /// M2b: emit `a.shape[k]` — the 2-D shape read. `k == 0` → shape0 (rows,
    /// @+8), `k == 1` → shape1 (cols, @+12). Pushed as an i64 (the compute type
    /// of a Python int), matching `len(a)`'s `I64ExtendI32S`.
    fn emit_array_shape(&self, arr: &Expr, k: u32, ctx: &mut FuncContext, func: &mut Function) {
        let offset = if k == 0 {
            ARRAY_LEN_OFFSET
        } else {
            ARRAY_COLS_OFFSET
        };
        self.emit_expr(arr, ctx, func);
        func.instruction(&Instruction::I32Load(MemArg {
            offset: offset as u64,
            align: 2,
            memory_index: 0,
        }));
        func.instruction(&Instruction::I64ExtendI32S);
    }

    /// #565: a raise the COMPILER generates (a zero divisor, an out-of-range index, NaN / inf -> int, ...). It
    /// sets the site kind's OWN code from the generated-raise table (`pyths_hir::GenRaise`), so every lane
    /// decodes CPython's class AND message from the code alone (a numeric kernel has no string pool). The ONLY
    /// raise entry for a generated site (`scripts/err_channel_gate.py` holds every emitted write to the table).
    fn emit_generated_raise(&self, site: GenRaise, ctx: &FuncContext, func: &mut Function) {
        self.emit_raise_code(
            site.code(),
            crate::err_ledger::RaiseProv::Generated(site),
            ctx,
            func,
        );
    }

    /// The user's own `raise X` / `raise X(msg)` and `assert`: the CLASS code (`exception_code` or a custom
    /// class's), whose message is the user's (empty when they gave none, as in CPython). Callers: `emit_raise`
    /// and the `Assert` arm only.
    fn emit_class_raise(
        &self,
        code: i32,
        prov: crate::err_ledger::RaiseProv,
        ctx: &FuncContext,
        func: &mut Function,
    ) {
        self.emit_raise_code(code, prov, ctx, func);
    }

    /// THE raise primitive (PLAN_445 §2.2): set `__err_code` to `code`, then ACT on it at the
    /// site through `emit_propagate` (a `br` to the active try's `$dispatch`, or the sentinel +
    /// `return` outside every try). Nothing after the site runs: a `br` out of the enclosing
    /// structured blocks discards the operand stack, so a raise in the middle of an expression
    /// stops its evaluation. `raise`, `assert`, every subscript OOB arm and every #493a raising
    /// cell emit through here.
    ///
    /// the frozen arm deleted by #493b Mb1a: a frozen function (`ctx.err_legacy`) keeps the BASE lowering: inside a try
    /// the site only sets the code and the try dispatches after each top-level statement.
    fn emit_raise_code(
        &self,
        code: i32,
        prov: crate::err_ledger::RaiseProv,
        ctx: &FuncContext,
        func: &mut Function,
    ) {
        // #493a M3 (review S1): every EMITTED raise site must be covered by the module's
        // `needs_errors` (else `err_code_global_idx` is 0, i.e. `__heap_ptr` / `__ovf`, and the
        // raise silently corrupts that global). The syntactic `needs_errors` scan is thereby
        // checked against the raise sites actually emitted: a drift is a loud compile error.
        assert!(
            self.needs_errors,
            "internal compiler error: a raise site was emitted in `{}` but the module's `needs_errors` scan              did not cover it (the scan drifted from the emitted raise cells)",
            self.cur_func.borrow()
        );
        // #565 round 2: the write's provenance enters the module's ledger with it (the sink check's input)
        #[cfg(feature = "test-faults")]
        let code = crate::test_faults::err_ledger_plant(code, &prov);
        self.err_ledger.borrow_mut().push(crate::err_ledger::Entry {
            code: ledger_code(code, &prov),
            prov,
            func: self.cur_func.borrow().clone(),
        });
        func.instruction(&Instruction::I32Const(code));
        func.instruction(&Instruction::GlobalSet(self.err_code_global_idx));
        if ctx.err_legacy || raise_fallthrough_in_try() {
            // the frozen arm deleted by #493b Mb1a: the BASE lowering (and the RAISE_FALLTHROUGH_IN_TRY mutant).
            if !ctx.in_try() {
                self.emit_sentinel_for(&ctx.return_type, func);
                func.instruction(&Instruction::Return);
            }
            return;
        }
        self.emit_propagate(ctx, func);
    }

    /// PLAN_445 §2.2/§2.4: with `__err_code` already set, leave the current point: `br` to the
    /// innermost active try's `$dispatch` label (its relative depth from the tracked label count
    /// of `Function`), or, outside every try, push the sentinel and `return` to the caller.
    fn emit_propagate(&self, ctx: &FuncContext, func: &mut Function) {
        match ctx.try_frames.last() {
            Some(&dispatch_abs) => {
                debug_assert!(
                    func.depth() > dispatch_abs,
                    "propagate outside its try frame"
                );
                func.instruction(&Instruction::Br(func.depth() - 1 - dispatch_abs));
            }
            None => {
                self.emit_sentinel_for(&ctx.return_type, func);
                func.instruction(&Instruction::Return);
            }
        }
    }

    /// #515 / PLAN_445 §2.3: THE user-call emission helper. Emits the call instruction (a direct
    /// `call` of a module function or a closure `call_indirect`), then acts on a pending error the
    /// callee left: `if __err_code { emit_propagate }`. Every user-function call site routes
    /// through here (the direct call in `emit_call`, the closure call, `map` / `filter` /
    /// `reduce`), so a raising callee can never let its caller keep running on the sentinel
    /// (the #515 store-after-error and hang-on-sentinel). The check is emitted after EVERY user
    /// call of a module with the error channel (a sound superset of the transitive
    /// may-set-err set, with no second site list to drift): a callee that cannot raise leaves
    /// the code 0. the frozen arm deleted by #493b Mb1a: a frozen function keeps the BASE lowering (no check).
    fn emit_user_call(&self, call: &Instruction, ctx: &FuncContext, func: &mut Function) {
        func.instruction(call);
        if !self.needs_errors || ctx.err_legacy || post_call_check_off() {
            return;
        }
        // the emitted-module check's planted bypasses (`pending_check_controls`): ONE call kind loses its check
        // while the sink check stays on
        let planted = match call {
            Instruction::Call(_) => unchecked_direct_call(),
            Instruction::CallIndirect { .. } => unchecked_indirect_call(),
            _ => false,
        };
        if planted {
            return;
        }
        func.instruction(&Instruction::GlobalGet(self.err_code_global_idx));
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        self.emit_propagate(ctx, func);
        func.instruction(&Instruction::End);
    }

    /// Push a zero/null sentinel matching the function's return type.
    /// Used by raise/assert and uncaught try-except propagation.
    fn emit_sentinel_for(&self, ret: &Option<WasmType>, func: &mut Function) {
        match ret {
            None => {}
            Some(WasmType::I64) => {
                func.instruction(&Instruction::I64Const(0));
            }
            Some(WasmType::F64) => {
                func.instruction(&Instruction::F64Const(0.0));
            }
            // Bool, string ptr, list ptr, dict handle, tuple ptr, closure ptr â€” all i32 sentinels
            Some(_) => {
                func.instruction(&Instruction::I32Const(0));
            }
        }
    }

    /// Emit a try/except (PLAN_445 §2.1, the root-fix layout). n handlers:
    /// ```text
    ///   block $end
    ///     block $h_n … block $h_1
    ///       block $dispatch        ;; every raise site / pending-error check in the body
    ///         <body statements>    ;; branches HERE (`emit_propagate`), at any depth
    ///         br $end              ;; normal exit
    ///       end $dispatch
    ///       <dispatch>             ;; br_if $h_k on a code match, else PROPAGATE: br to the
    ///     end $h_1                 ;; enclosing try's $dispatch, or sentinel + return
    ///     <handler 1 body>; br $end …
    ///   end $end
    /// ```
    /// Handler bodies run with the PARENT frame active (a raise in a handler goes to the outer
    /// try). The dispatch is reached only by a branch from a raise site, so `__err_code` is
    /// always set there; an unmatched error never `return`s past an enclosing handler (§1.4).
    fn emit_try(
        &self,
        body: &[Stmt],
        handlers: &[ExceptHandler],
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        if ctx.err_legacy {
            // the frozen arm deleted by #493b Mb1a: a frozen function keeps its BASE try lowering.
            return self.emit_try_legacy(body, handlers, ctx, func);
        }
        // B1: each is a structured label the body statements sit inside — track them so
        // break/continue in the try body (or handler bodies) branch to the right loop label.
        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty)); // $end
        ctx.push_label();
        for _ in 0..handlers.len() {
            func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty)); // $h_k
            ctx.push_label();
        }
        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty)); // $dispatch
        ctx.push_label();
        ctx.try_frames.push(func.depth() - 1);
        for s in body {
            self.emit_stmt(s, ctx, func);
        }
        ctx.try_frames.pop();
        // Normal exit: $dispatch(0), $h_1(1) … $h_n(n), $end(n + 1).
        func.instruction(&Instruction::Br(handlers.len() as u32 + 1));
        func.instruction(&Instruction::End); // close $dispatch
        ctx.pop_label();
        // The dispatch: here we sit directly inside $h_1, so handler i's block is depth i.
        self.emit_handler_match(handlers, 0, func);
        if nested_try_return() {
            // NESTED_TRY_RETURN mutant: the v0.2.9 epilogue (return past an enclosing handler).
            self.emit_sentinel_for(&ctx.return_type, func);
            func.instruction(&Instruction::Return);
        } else {
            self.emit_propagate(ctx, func);
        }
        self.emit_handler_bodies(handlers, ctx, func);
    }

    /// #585 round 7 (R7-1): note that this run read user class `code` (a raise executing `raise E`, or a handler
    /// evaluating its type `E`): CPython reads exactly these classes per raised exception (`Python/ceval.c:do_raise` on
    /// the raised object's own type; `Python/codegen.c:codegen_try_except`, each handler's type until one matches).
    /// O(1): `if !seen[slot] { seen[slot] = 1; log[n] = slot; n += 1; pending = 1 }`, slot = code - 100, every address
    /// a constant of the module's note region (`exc_notes_base`). The bound pip host reads `pending` after a call of a
    /// listed export and checks the logged rows only. No-op for a builtin / generated code or a module with no region.
    fn emit_exc_note(&self, code: i32, func: &mut Function) {
        let Some(base) = self.exc_notes_base() else {
            return;
        };
        if code < 100 {
            return;
        }
        #[cfg(feature = "test-faults")]
        if crate::test_faults::active().as_deref() == Some("exc_note_dropped") {
            return; // control: a class read the host never hears of
        }
        let rows = self.custom_exceptions.len() as u32;
        let slot = (code - 100) as u32;
        let seen = base + abi::exc_notes_seen_offset(rows) + slot;
        let n_at = base + abi::EXC_NOTES_N_OFFSET;
        let b0 = |o: u32| MemArg {
            offset: o as u64,
            align: 0,
            memory_index: 0,
        };
        let w = |o: u32| MemArg {
            offset: o as u64,
            align: 2,
            memory_index: 0,
        };
        // if seen[slot] == 0
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::I32Load8U(b0(seen)));
        func.instruction(&Instruction::I32Eqz);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        // seen[slot] = 1
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Store8(b0(seen)));
        // log[n] = slot  (address: n * 4, offset: the log's start)
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::I32Load(w(n_at)));
        func.instruction(&Instruction::I32Const(2));
        func.instruction(&Instruction::I32Shl);
        func.instruction(&Instruction::I32Const(slot as i32));
        func.instruction(&Instruction::I32Store(w(base + abi::EXC_NOTES_LOG_OFFSET)));
        // n += 1
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::I32Load(w(n_at)));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::I32Store(w(n_at)));
        // pending = 1
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Store8(b0(
            base + abi::EXC_NOTES_PENDING_OFFSET
        )));
        func.instruction(&Instruction::End);
    }

    /// The `br_if` chain of a try's dispatch: branch to handler i's block (relative depth
    /// `base + i`) when `__err_code` is a code it catches. Falls through when none matches.
    fn emit_handler_match(&self, handlers: &[ExceptHandler], base: u32, func: &mut Function) {
        // Extract the exception name from a single `Name`/`Call(...)` form.
        fn one_name(e: &Expr) -> String {
            match &e.kind {
                ExprKind::Name(n) => n.clone(),
                ExprKind::Call { func: callee, .. } => match &callee.kind {
                    ExprKind::Name(n) => n.clone(),
                    _ => "Exception".to_string(),
                },
                _ => "Exception".to_string(),
            }
        }
        for (i, h) in handlers.iter().enumerate() {
            // Review finding 6: the set of exceptions this handler catches. A
            // TUPLE handler `except (A, B):` catches EACH listed type — it is
            // NOT a catch-all (the old `_ => "Exception"` treated it as one,
            // so `except (ValueError, KeyError)` wrongly swallowed IndexError).
            let names: Vec<String> = match &h.exc_type {
                None => vec!["Exception".to_string()],
                Some(e) => match &e.kind {
                    ExprKind::Tuple(elts) => elts.iter().map(one_name).collect(),
                    _ => vec![one_name(e)],
                },
            };
            let depth = base + i as u32;
            // #585 round 7 (R7-1): this handler's type is evaluated now (CPython: in order, only until a match), so the
            // user classes it names are read
            #[cfg(feature = "test-faults")]
            let note_handlers =
                crate::test_faults::active().as_deref() != Some("exc_handler_note_dropped");
            #[cfg(not(feature = "test-faults"))]
            let note_handlers = true;
            if note_handlers {
                for name in &names {
                    if let Some(&c) = self.custom_exceptions.get(name.as_str()) {
                        self.emit_exc_note(c, func);
                    }
                }
            }
            if names
                .iter()
                .any(|n| n == "Exception" || n == "BaseException")
            {
                // Catch-all.
                func.instruction(&Instruction::Br(depth));
            } else {
                // Branch to this handler if err_code matches ANY listed type OR
                // any registered user subclass of one (CPython `isinstance`).
                for name in &names {
                    for code in self.codes_caught_by(name) {
                        func.instruction(&Instruction::GlobalGet(self.err_code_global_idx));
                        func.instruction(&Instruction::I32Const(code));
                        func.instruction(&Instruction::I32Eq);
                        func.instruction(&Instruction::BrIf(depth));
                    }
                }
            }
        }
    }

    /// Close each handler block and emit its body (clearing `__err_code` first), each ending in
    /// a branch to `$end`; closes `$end`. Shared by both try lowerings.
    fn emit_handler_bodies(
        &self,
        handlers: &[ExceptHandler],
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        for (i, h) in handlers.iter().enumerate() {
            func.instruction(&Instruction::End); // close $h_<i+1>
            ctx.pop_label(); // B1: handler bodies sit one label shallower
                             // Clear err_code (handler caught it)
            func.instruction(&Instruction::I32Const(0));
            func.instruction(&Instruction::GlobalSet(self.err_code_global_idx));
            if self.needs_strings && self.needs_errors && !handler_keeps_msg() {
                // ... and its message: the handler takes the ONE pending exception out (CPython's `exception_unwind`,
                // `_PyErr_GetRaisedException`), so a later raise without a message never reports this one's
                func.instruction(&Instruction::I32Const(0));
                func.instruction(&Instruction::GlobalSet(self.err_msg_global_idx));
            }
            for s in &h.body {
                self.emit_stmt(s, ctx, func);
            }
            // After handler, branch to $end (skipping any outer handler blocks).
            let depth_to_end = handlers.len() as u32 - i as u32 - 1;
            if depth_to_end > 0 {
                func.instruction(&Instruction::Br(depth_to_end));
            }
        }
        func.instruction(&Instruction::End); // close $end
        ctx.pop_label();
    }

    /// the frozen arm deleted by #493b Mb1a: the BASE (v0.2.9) try lowering a frozen function keeps (requirements A5):
    /// the body runs with a per-top-level-statement dispatch, a raise inside only sets the code,
    /// and an unmatched error `return`s after `$end`. Deleted by #493b with the frozen arm.
    fn emit_try_legacy(
        &self,
        body: &[Stmt],
        handlers: &[ExceptHandler],
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty)); // $end
        ctx.push_label();
        for _ in 0..handlers.len() {
            func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty));
            ctx.push_label();
        }
        ctx.try_frames.push(u32::MAX); // legacy: the frame only marks "inside a try body"
        for s in body {
            self.emit_stmt(s, ctx, func);
            // if err_code != 0: dispatch (inside the `if`, handler i's block is depth i + 1)
            func.instruction(&Instruction::GlobalGet(self.err_code_global_idx));
            func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
            self.emit_handler_match(handlers, 1, func);
            // Unhandled error: br to $end (depth = handlers.len() + 1); the post-$end check
            // propagates.
            func.instruction(&Instruction::Br((handlers.len() as u32) + 1));
            func.instruction(&Instruction::End); // end if
        }
        ctx.try_frames.pop();
        // Normal exit from try body — branch to $end (skipping handlers).
        func.instruction(&Instruction::Br(handlers.len() as u32));
        self.emit_handler_bodies(handlers, ctx, func);
        // Post-try uncaught-error propagation: push a sentinel and return.
        func.instruction(&Instruction::GlobalGet(self.err_code_global_idx));
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        self.emit_sentinel_for(&ctx.return_type, func);
        func.instruction(&Instruction::Return);
        func.instruction(&Instruction::End);
    }

    /// Every error code an `except <name>` handler catches: the type's own code
    /// plus the code of every registered user class that (transitively) derives
    /// from it. Codes are injective (`exception_code`), so a handler for one
    /// built-in never catches another (F-EXC-2).
    /// #585 round 11: the raises of `body` (by address) whose exception provably stays in the function with its
    /// payload unread. CPython builds the instance with its `args` (`Python/ceval.c:do_raise`,
    /// `Objects/exceptions.c:BaseException_new`); user code reaches it only through a handler's `as` name, a raise in
    /// the handler that takes it (`RERAISE`, or `__context__` of a new raise), or the frame's exit
    /// (`Python/codegen.c:codegen_try_except`). So a raise qualifies when, walking its enclosing `try` bodies inward
    /// out, it meets a `try` with a handler that takes it (this lowering's own dispatch, `emit_handler_match`: the
    /// class or a registered subclass, `codes_caught_by`, or the catch-all; CPython's `PyErr_GivenExceptionMatches`
    /// agrees on each) before any `try` with a handler that binds a name or raises. Anything else is not admitted here.
    fn payload_unread_raises(&self, body: &[Stmt]) -> HashSet<usize> {
        fn walk<'a>(
            em: &WasmEmitter,
            stmts: &'a [Stmt],
            tries: &mut Vec<&'a [ExceptHandler]>,
            out: &mut HashSet<usize>,
        ) {
            for s in stmts {
                match &s.kind {
                    StmtKind::Raise(Some(e), _) => {
                        if em.raise_stays_unread(e, tries) {
                            out.insert(s as *const Stmt as usize);
                        }
                    }
                    StmtKind::If {
                        body,
                        elif_clauses,
                        else_body,
                        ..
                    } => {
                        walk(em, body, tries, out);
                        for (_, b) in elif_clauses {
                            walk(em, b, tries, out);
                        }
                        if let Some(b) = else_body {
                            walk(em, b, tries, out);
                        }
                    }
                    StmtKind::While {
                        body, else_body, ..
                    }
                    | StmtKind::For {
                        body, else_body, ..
                    } => {
                        walk(em, body, tries, out);
                        if let Some(b) = else_body {
                            walk(em, b, tries, out);
                        }
                    }
                    StmtKind::Try {
                        body,
                        handlers,
                        else_body,
                        finally_body,
                    } => {
                        tries.push(handlers);
                        walk(em, body, tries, out);
                        tries.pop();
                        for h in handlers {
                            walk(em, &h.body, tries, out);
                        }
                        for b in [else_body, finally_body].into_iter().flatten() {
                            walk(em, b, tries, out);
                        }
                    }
                    _ => {}
                }
            }
        }
        let mut out = HashSet::new();
        walk(self, body, &mut Vec::new(), &mut out);
        out
    }

    /// #585 round 11: does raise `e`'s exception stop at a handler of `tries` (innermost last) that takes it, with no
    /// handler on the way that could expose it ([`WasmEmitter::payload_unread_raises`])?
    fn raise_stays_unread(&self, e: &Expr, tries: &[&[ExceptHandler]]) -> bool {
        let cls = match &e.kind {
            ExprKind::Call { func: callee, .. } => match &callee.kind {
                ExprKind::Name(n) => n.as_str(),
                _ => return false,
            },
            _ => return false,
        };
        let Some(code) = exception_code(cls).or_else(|| self.custom_exceptions.get(cls).copied())
        else {
            return false;
        };
        let takes = |h: &ExceptHandler| -> bool {
            let Some(t) = &h.exc_type else { return true };
            let names: Vec<&Expr> = match &t.kind {
                ExprKind::Tuple(xs) => xs.iter().collect(),
                _ => vec![t],
            };
            names.iter().any(|x| match &x.kind {
                // the lowering's catch-all; every class admission lets reach a raise derives from `Exception` (a
                // `BaseException`-only class is routed: `custom exception ... is not supported in WASM`)
                ExprKind::Name(n) if n == "Exception" || n == "BaseException" => true,
                ExprKind::Name(n) => self.codes_caught_by(n).contains(&code),
                _ => false,
            })
        };
        let exposes = |h: &ExceptHandler| -> bool {
            let mut raises = false;
            walk::walk_stmts(&h.body, &mut |s| {
                raises |= matches!(s.kind, StmtKind::Raise(..));
            });
            h.name.is_some() || raises
        };
        for hs in tries.iter().rev() {
            if hs.iter().any(exposes) {
                return false;
            }
            if hs.iter().any(takes) {
                return true;
            }
        }
        false
    }

    fn codes_caught_by(&self, name: &str) -> Vec<i32> {
        let mut out: Vec<i32> = exception_code(name)
            .or_else(|| self.custom_exceptions.get(name).copied())
            .into_iter()
            .collect();
        // #565: a handler for class K catches every GENERATED raise of class K (CPython matches by class only:
        // `PyErr_GivenExceptionMatches`); a user class never derives from a generated code.
        for site in GenRaise::ALL {
            if site.class() == name {
                out.push(site.code());
            }
        }
        // #585 round 2: the base chain is walked by IDENTITY: a user-based class continues from its user base, a
        // builtin-based class stops at its builtin (never re-entering a user class that shares the builtin's name).
        // A handler naming a builtin the module rebinds is refused at admission (`[exc-shadow]`).
        for (cls, code) in &self.custom_exceptions {
            let mut cur = cls;
            let mut hops = 0;
            while let Some(base) = self.custom_exception_bases.get(cur) {
                if base == name {
                    if !out.contains(code) {
                        out.push(*code);
                    }
                    break;
                }
                hops += 1;
                if !self.custom_exception_user_based.contains(cur)
                    || hops > self.custom_exceptions.len()
                {
                    break; // a builtin base ends the chain (a cyclic registry cannot hang codegen)
                }
                cur = base;
            }
        }
        out
    }

    fn emit_if(
        &self,
        test: &Expr,
        body: &[Stmt],
        elif_clauses: &[(Expr, Vec<Stmt>)],
        else_body: &Option<Vec<Stmt>>,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        self.emit_condition(test, ctx, func);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        // B1: an `if` is a structured label — track it so break/continue
        // emitted inside the arms compute the right relative depth.
        ctx.push_label();

        for s in body {
            self.emit_stmt(s, ctx, func);
        }

        if !elif_clauses.is_empty() || else_body.is_some() {
            func.instruction(&Instruction::Else);

            if !elif_clauses.is_empty() {
                let (elif_test, elif_body) = &elif_clauses[0];
                let remaining = &elif_clauses[1..];
                self.emit_if(elif_test, elif_body, remaining, else_body, ctx, func);
            } else if let Some(else_b) = else_body {
                for s in else_b {
                    self.emit_stmt(s, ctx, func);
                }
            }
        }

        func.instruction(&Instruction::End);
        ctx.pop_label();
    }

    /// Emit a for-range loop.
    /// Emit `for x in lst:` — index-based loop from 0 to len-1.
    fn emit_for_list(
        &self,
        target: &Expr,
        iter: &Expr,
        body: &[Stmt],
        else_body: &Option<Vec<Stmt>>,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        // #515 r3: a target / iterable this lowering cannot represent refuses the function
        // (never a silently SKIPPED loop).
        let loop_var = match &target.kind {
            ExprKind::Name(n) => n.clone(),
            _ => {
                return self.refuse_at_emit(
                    "a `for` target that is not a plain name has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                )
            }
        };
        let iter_ty = self.expr_type(iter, ctx);
        let elem_ty = match &iter_ty {
            WasmType::PtrList(inner) => (**inner).clone(),
            _ => {
                return self.refuse_at_emit(
                    "a `for` over a non-list value has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                )
            }
        };
        let elem_size = elem_ty.size_bytes();
        let var_idx = ctx.get_or_alloc_local(&loop_var, elem_ty.clone());
        // The list pointer lives in a DEDICATED per-loop local (`$for_p_<var>`,
        // pre-declared by `scan_locals_in_stmt`), never in a shared scratch: a
        // nested list loop (or any list-producing expression in the body) used
        // to clobber the shared `str_temps[1]`, so the outer loop silently
        // iterated the inner list (fable r2: `for x in xs: for y in ys:` gave
        // 822 where CPython gives 342).
        let ptr_temp = ctx.get_or_alloc_local(&tmp_name("for_p_", &loop_var), WasmType::I32);
        let i_temp_name = tmp_name("for_i_", &loop_var);
        let i_idx = ctx.get_or_alloc_local(&i_temp_name, WasmType::I32);
        let n_temp_name = tmp_name("for_n_", &loop_var);
        let n_idx = ctx.get_or_alloc_local(&n_temp_name, WasmType::I32);

        // Save list ptr
        self.emit_expr(iter, ctx, func);
        func.instruction(&Instruction::LocalSet(ptr_temp));
        // Save length
        func.instruction(&Instruction::LocalGet(ptr_temp));
        func.instruction(&Instruction::I32Load(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));
        func.instruction(&Instruction::LocalSet(n_idx));
        // i = 0
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::LocalSet(i_idx));

        // B1 layout: block $break / loop $top / block $continue <body> end /
        // i++ / br $top. `continue` targets $continue's end so the increment
        // STILL RUNS (a br to $top would skip it → infinite loop); `break`
        // targets $break. Depths come from the label stack, correct at any
        // nesting.
        // Loop-`else` (B1 family): with an `else` clause an extra $normal
        // block sits between $break and $top; the exhausted-iterator exit
        // branches to $normal and falls into the else body, while `break`
        // targets $break and skips it (standard Python semantics).
        let has_else = else_body.is_some();
        let break_abs = ctx.push_label();
        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty)); // $break
        let normal_abs = if has_else {
            let n = ctx.push_label();
            func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty)); // $normal
            n
        } else {
            break_abs
        };
        let top_abs = ctx.push_label();
        func.instruction(&Instruction::Loop(wasm_encoder::BlockType::Empty)); // $top
                                                                              // if i >= n: normal exit (runs the else body when present)
        func.instruction(&Instruction::LocalGet(i_idx));
        func.instruction(&Instruction::LocalGet(n_idx));
        func.instruction(&Instruction::I32GeS);
        func.instruction(&Instruction::BrIf(ctx.br_depth_to(normal_abs)));
        // var = list[i]: load element at ptr + 8 + i * elem_size
        func.instruction(&Instruction::LocalGet(ptr_temp));
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalGet(i_idx));
        if elem_size > 1 {
            func.instruction(&Instruction::I32Const(elem_size as i32));
            func.instruction(&Instruction::I32Mul);
        }
        func.instruction(&Instruction::I32Add);
        self.emit_load_at_offset(&elem_ty, 0, func);
        func.instruction(&Instruction::LocalSet(var_idx));
        // body, wrapped in the $continue block
        let continue_abs = ctx.push_label();
        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty)); // $continue
        ctx.loop_labels.push(LoopLabels {
            break_abs,
            continue_abs,
        });
        for s in body {
            self.emit_stmt(s, ctx, func);
        }
        ctx.loop_labels.pop();
        func.instruction(&Instruction::End); // end $continue
        ctx.pop_label();
        // i++
        func.instruction(&Instruction::LocalGet(i_idx));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalSet(i_idx));
        func.instruction(&Instruction::Br(ctx.br_depth_to(top_abs)));
        func.instruction(&Instruction::End); // loop
        ctx.pop_label();
        if let Some(else_b) = else_body {
            func.instruction(&Instruction::End); // end $normal block
            ctx.pop_label();
            // loop_labels was popped above, so a `break` in the else body
            // correctly binds to an OUTER loop (CPython semantics).
            for s in else_b {
                self.emit_stmt(s, ctx, func);
            }
        }
        func.instruction(&Instruction::End); // block
        ctx.pop_label();
    }

    fn emit_for_range(
        &self,
        target: &Expr,
        iter: &Expr,
        body: &[Stmt],
        else_body: &Option<Vec<Stmt>>,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        // #515 r3: a target / argument shape this lowering cannot represent refuses the
        // function (never a silently SKIPPED loop).
        let loop_var = match &target.kind {
            ExprKind::Name(n) => n.clone(),
            _ => {
                return self.refuse_at_emit(
                    "a `for` target that is not a plain name has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                )
            }
        };

        // #493a A3 (A-M3b): the `range` cell of the bounds' reprs (C.14: a Float bound is
        // Refuse, by the table; the typed check refused it first). Traced for the V2 ledger.
        // #493b Mb1a: an `Np(int d)` / `NpAgree(int64)` bound is the exact i64 index lane
        // (requirements D6 "index lane"), so its compute type keys the same `range` cell.
        if let ExprKind::Call {
            args, func: callee, ..
        } = &iter.kind
        {
            let reprs: Option<Vec<Sc>> = args
                .iter()
                .map(|a| Sc::of_wasm(&self.expr_type(a, ctx)))
                .collect();
            match reprs.and_then(|r| crate::numrepr_table::entry("range", &r)) {
                Some(crate::numrepr_table::Entry::Cell(c)) => {
                    let span = args
                        .last()
                        .map_or(callee.span, |a| callee.span.merge(a.span));
                    self.trace_cell(c, span);
                }
                Some(crate::numrepr_table::Entry::Refuse { reason, .. }) => {
                    return self.refuse_at_emit(reason.clone(), func);
                }
                None => {}
            }
        }
        // Extract range arguments
        let (start, stop, step) = match &iter.kind {
            ExprKind::Call { args, .. } if (1..=3).contains(&args.len()) => match args.len() {
                1 => (None, Some(&args[0]), None),
                2 => (Some(&args[0]), Some(&args[1]), None),
                _ => (Some(&args[0]), Some(&args[1]), Some(&args[2])),
            },
            _ => {
                return self.refuse_at_emit(
                    "a `for` over `range(...)` without 1-3 arguments has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                )
            }
        };

        let var_idx = ctx.get_or_alloc_local(&loop_var, WasmType::I64);
        // The ITERATION COUNTER is a hidden local, not the user-visible loop
        // variable. Using the variable itself as the counter made Python-visible
        // state wrong: after a normal exit the variable held `stop` (CPython: the
        // last yielded value), a zero-trip loop overwrote it with `start`
        // (CPython: unchanged), and a rebind in the body (`i = 100`) corrupted
        // the iteration. Now the variable is assigned from the counter at the
        // top of each iteration, exactly as CPython binds the next item.
        let loop_idx = ctx.get_or_alloc_local(&tmp_name("for_c_", &loop_var), WasmType::I64);

        // Allocate temp for stop value
        let stop_name = tmp_name("stop_", &loop_var);
        let stop_idx = ctx.get_or_alloc_local(&stop_name, WasmType::I64);

        let step_name = tmp_name("step_", &loop_var);
        let step_idx = ctx.get_or_alloc_local(&step_name, WasmType::I64);

        // Initialize loop var
        if let Some(start_expr) = start {
            self.emit_expr(start_expr, ctx, func);
            let st = self.expr_type(start_expr, ctx);
            if st != WasmType::I64 {
                self.emit_convert(&st, &WasmType::I64, func);
            }
        } else {
            func.instruction(&Instruction::I64Const(0));
        }
        func.instruction(&Instruction::LocalSet(loop_idx));

        // Initialize stop
        self.emit_expr(stop.unwrap(), ctx, func);
        let st = self.expr_type(stop.unwrap(), ctx);
        if st != WasmType::I64 {
            self.emit_convert(&st, &WasmType::I64, func);
        }
        func.instruction(&Instruction::LocalSet(stop_idx));

        // Initialize step
        if let Some(step_expr) = step {
            self.emit_expr(step_expr, ctx, func);
            let st = self.expr_type(step_expr, ctx);
            if st != WasmType::I64 {
                self.emit_convert(&st, &WasmType::I64, func);
            }
        } else {
            func.instruction(&Instruction::I64Const(1));
        }
        func.instruction(&Instruction::LocalSet(step_idx));

        // G3 C7 (PLAN_wasm_gate_g3 §2 C7): ONE loop form per loop. An implicit step or a
        // literal `±1` keeps the bound-test loop below byte-for-byte (the Livermore hot form:
        // `i ± 1` cannot pass `i64::MAX`/`MIN` while `i < stop` / `i > stop`). Every other step
        // of a NON-frozen function takes the trip-count form (CPython `compute_range_length`):
        // a literal or variable step 0 raises ValueError, nothing wraps, nothing passes `stop`.
        // the frozen arm deleted by #493b Mb1a: a frozen function keeps the v0.2.9 lowering for every step.
        let step_lit: Option<i128> = match step {
            None => Some(1),
            Some(e) => range_step_literal(e),
        };
        if !matches!(step_lit, Some(1) | Some(-1)) && !range_tripcount_off() {
            self.emit_for_range_tripcount(
                &loop_var,
                [var_idx, loop_idx, stop_idx, step_idx],
                step_lit,
                body,
                else_body,
                ctx,
                func,
            );
            return;
        }

        // B1 layout:
        // block $break              ; `break` targets this (skips else)
        //   [block $normal]         ; only with an `else` clause
        //     loop $top
        //       i < stop ? (i64.lt_s)
        //       i32.eqz → br_if $normal (or $break w/o else)
        //       block $continue
        //         <body>          ; continue → br $continue (increment RUNS)
        //       end
        //       i += step
        //       br $top
        //     end
        //   [end]
        //   [<else body>]           ; runs on NORMAL (exhausted) exit only
        // end
        // Depths come from the label stack, correct at any nesting.
        // Loop-`else` (B1 family): the exhausted-range exit branches to
        // $normal and falls into the else body; `break` targets $break and
        // skips it (standard Python semantics).
        let has_else = else_body.is_some();
        let break_abs = ctx.push_label();
        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty)); // $break
        let normal_abs = if has_else {
            let n = ctx.push_label();
            func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty)); // $normal
            n
        } else {
            break_abs
        };
        let top_abs = ctx.push_label();
        func.instruction(&Instruction::Loop(wasm_encoder::BlockType::Empty)); // $top

        // Loop condition. #364: a hardcoded `loop_var < stop` skipped the entire
        // loop for a NEGATIVE step — reverse `range(n-1, -1, -1)` produced zero
        // iterations (the real-code silent miscompile in `minOperations`,
        // sample_421). Specialize on the STATIC sign of the step so the common
        // ascending-constant case (incl. implicit step=1, the Livermore hot
        // path) keeps the original single `i64.lt_s` at ZERO extra cost; a
        // constant-negative step uses `i64.gt_s`; only a variable step (unknown
        // sign) pays the runtime select.
        let static_step_sign: Option<bool> = match step {
            // None (implicit) => +1.
            None => Some(true),
            Some(e) => match &e.kind {
                ExprKind::IntLiteral(v) if *v > 0 => Some(true),
                ExprKind::IntLiteral(v) if *v < 0 => Some(false),
                ExprKind::UnaryOp {
                    op: UnaryOp::Neg,
                    operand,
                } if matches!(&operand.kind, ExprKind::IntLiteral(v) if *v > 0) => Some(false),
                _ => None,
            },
        };
        match static_step_sign {
            Some(true) => {
                // Ascending: loop_var < stop (original fast path, unchanged).
                func.instruction(&Instruction::LocalGet(loop_idx));
                func.instruction(&Instruction::LocalGet(stop_idx));
                func.instruction(&Instruction::I64LtS);
            }
            Some(false) => {
                // Descending: loop_var > stop.
                func.instruction(&Instruction::LocalGet(loop_idx));
                func.instruction(&Instruction::LocalGet(stop_idx));
                func.instruction(&Instruction::I64GtS);
            }
            None => {
                // Variable step: (step < 0) ? (loop_var > stop) : (loop_var < stop).
                func.instruction(&Instruction::LocalGet(loop_idx));
                func.instruction(&Instruction::LocalGet(stop_idx));
                func.instruction(&Instruction::I64GtS); // descending test
                func.instruction(&Instruction::LocalGet(loop_idx));
                func.instruction(&Instruction::LocalGet(stop_idx));
                func.instruction(&Instruction::I64LtS); // ascending test
                func.instruction(&Instruction::LocalGet(step_idx));
                func.instruction(&Instruction::I64Const(0));
                func.instruction(&Instruction::I64LtS); // selector: step < 0
                func.instruction(&Instruction::Select); // step<0 ? gt_s : lt_s
            }
        }
        func.instruction(&Instruction::I32Eqz);
        // Normal (exhausted-range) exit — falls into the else body if present.
        func.instruction(&Instruction::BrIf(ctx.br_depth_to(normal_abs)));

        // Bind the loop variable to this iteration's value (CPython semantics).
        func.instruction(&Instruction::LocalGet(loop_idx));
        func.instruction(&Instruction::LocalSet(var_idx));

        // Body, wrapped in the $continue block
        let continue_abs = ctx.push_label();
        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty)); // $continue
        ctx.loop_labels.push(LoopLabels {
            break_abs,
            continue_abs,
        });
        for s in body {
            self.emit_stmt(s, ctx, func);
        }
        ctx.loop_labels.pop();
        func.instruction(&Instruction::End); // end $continue
        ctx.pop_label();

        // Increment: counter += step
        func.instruction(&Instruction::LocalGet(loop_idx));
        func.instruction(&Instruction::LocalGet(step_idx));
        func.instruction(&Instruction::I64Add);
        func.instruction(&Instruction::LocalSet(loop_idx));

        func.instruction(&Instruction::Br(ctx.br_depth_to(top_abs))); // back to header
        func.instruction(&Instruction::End); // end loop
        ctx.pop_label();
        if let Some(else_b) = else_body {
            func.instruction(&Instruction::End); // end $normal block
            ctx.pop_label();
            // loop_labels was popped above, so a `break` in the else body
            // correctly binds to an OUTER loop (CPython semantics).
            for s in else_b {
                self.emit_stmt(s, ctx, func);
            }
        }
        func.instruction(&Instruction::End); // end block
        ctx.pop_label();
    }

    /// G3 C7: the trip-count form of `for v in range(start, stop, step)` for a step that is not
    /// a literal `±1` (the three operands are already in `start`/`stop`/`step`, evaluated left to
    /// right). CPython `range()`: step 0 raises ValueError AFTER the operands are evaluated and
    /// BEFORE any iteration; the trip count is `compute_range_length` over the exact integers
    /// (u64, from the wrapping difference, which is exact because `start < stop` resp.
    /// `start > stop`); the loop runs `n` times and advances `i += step` only when another
    /// iteration follows, so the counter never leaves the range (no wrap past `i64::MAX`/`MIN`)
    /// and the target holds the last element after a non-empty loop.
    ///
    /// block $break
    ///   [block $normal]
    ///     n == 0 -> br $normal
    ///     loop $top
    ///       v = i
    ///       block $continue <body> end
    ///       n -= 1; n == 0 -> br $normal
    ///       i += step
    ///       br $top
    ///     end
    ///   [end <else>]
    /// end
    #[allow(clippy::too_many_arguments)]
    fn emit_for_range_tripcount(
        &self,
        loop_var: &str,
        [var_idx, loop_idx, stop_idx, step_idx]: [u32; 4],
        step_lit: Option<i128>,
        body: &[Stmt],
        else_body: &Option<Vec<Stmt>>,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        use wasm_encoder::BlockType;
        let n_idx = ctx.get_or_alloc_local(&tmp_name("for_tc_", loop_var), WasmType::I64);
        // (1) step 0 -> ValueError (channel E), once, before any iteration
        if step_lit.is_none_or(|k| k == 0) && !range_zero_check_off() {
            self.raise_cell_sites
                .borrow_mut()
                .push((self.rejection_owner(), ctx.in_try()));
            func.instruction(&Instruction::LocalGet(step_idx));
            func.instruction(&Instruction::I64Eqz);
            func.instruction(&Instruction::If(BlockType::Empty));
            self.emit_generated_raise(GenRaise::RangeStepZero, ctx, func);
            func.instruction(&Instruction::End);
        }
        // (2) n = compute_range_length(start, stop, step), unsigned
        let emit_len = |func: &mut Function, ascending: bool| {
            let (hi, lo) = if ascending {
                (stop_idx, loop_idx)
            } else {
                (loop_idx, stop_idx)
            };
            func.instruction(&Instruction::LocalGet(lo));
            func.instruction(&Instruction::LocalGet(hi));
            func.instruction(&Instruction::I64LtS); // lo < hi: non-empty
            func.instruction(&Instruction::If(BlockType::Result(ValType::I64)));
            // ((hi - lo) - 1) /u |step| + 1  (hi - lo wraps to the exact u64 difference)
            func.instruction(&Instruction::LocalGet(hi));
            func.instruction(&Instruction::LocalGet(lo));
            func.instruction(&Instruction::I64Sub);
            func.instruction(&Instruction::I64Const(1));
            func.instruction(&Instruction::I64Sub);
            if ascending {
                func.instruction(&Instruction::LocalGet(step_idx));
            } else {
                // |step| as u64: 0 - step wraps `i64::MIN` to 2^63, its exact magnitude
                func.instruction(&Instruction::I64Const(0));
                func.instruction(&Instruction::LocalGet(step_idx));
                func.instruction(&Instruction::I64Sub);
            }
            func.instruction(&Instruction::I64DivU);
            func.instruction(&Instruction::I64Const(1));
            func.instruction(&Instruction::I64Add);
            func.instruction(&Instruction::Else);
            func.instruction(&Instruction::I64Const(0));
            func.instruction(&Instruction::End);
        };
        match step_lit {
            Some(k) if k > 0 => emit_len(func, true),
            Some(k) if k < 0 => emit_len(func, false),
            _ => {
                // variable step (0 already raised): select the direction at run time
                func.instruction(&Instruction::LocalGet(step_idx));
                func.instruction(&Instruction::I64Const(0));
                func.instruction(&Instruction::I64GtS);
                func.instruction(&Instruction::If(BlockType::Result(ValType::I64)));
                emit_len(func, true);
                func.instruction(&Instruction::Else);
                emit_len(func, false);
                func.instruction(&Instruction::End);
            }
        }
        func.instruction(&Instruction::LocalSet(n_idx));

        // (3) the loop
        let has_else = else_body.is_some();
        let break_abs = ctx.push_label();
        func.instruction(&Instruction::Block(BlockType::Empty)); // $break
        let normal_abs = if has_else {
            let n = ctx.push_label();
            func.instruction(&Instruction::Block(BlockType::Empty)); // $normal
            n
        } else {
            break_abs
        };
        func.instruction(&Instruction::LocalGet(n_idx));
        func.instruction(&Instruction::I64Eqz);
        func.instruction(&Instruction::BrIf(ctx.br_depth_to(normal_abs)));
        let top_abs = ctx.push_label();
        func.instruction(&Instruction::Loop(BlockType::Empty)); // $top
        func.instruction(&Instruction::LocalGet(loop_idx));
        func.instruction(&Instruction::LocalSet(var_idx));
        let continue_abs = ctx.push_label();
        func.instruction(&Instruction::Block(BlockType::Empty)); // $continue
        ctx.loop_labels.push(LoopLabels {
            break_abs,
            continue_abs,
        });
        for s in body {
            self.emit_stmt(s, ctx, func);
        }
        ctx.loop_labels.pop();
        func.instruction(&Instruction::End); // end $continue
        ctx.pop_label();
        // n -= 1; the last iteration exits BEFORE the increment
        func.instruction(&Instruction::LocalGet(n_idx));
        func.instruction(&Instruction::I64Const(1));
        func.instruction(&Instruction::I64Sub);
        func.instruction(&Instruction::LocalTee(n_idx));
        func.instruction(&Instruction::I64Eqz);
        func.instruction(&Instruction::BrIf(ctx.br_depth_to(normal_abs)));
        func.instruction(&Instruction::LocalGet(loop_idx));
        func.instruction(&Instruction::LocalGet(step_idx));
        func.instruction(&Instruction::I64Add);
        func.instruction(&Instruction::LocalSet(loop_idx));
        func.instruction(&Instruction::Br(ctx.br_depth_to(top_abs)));
        func.instruction(&Instruction::End); // end loop
        ctx.pop_label();
        if let Some(else_b) = else_body {
            func.instruction(&Instruction::End); // end $normal
            ctx.pop_label();
            for s in else_b {
                self.emit_stmt(s, ctx, func);
            }
        }
        func.instruction(&Instruction::End); // end $break
        ctx.pop_label();
    }

    // === Expression emission ===

    fn emit_expr(&self, expr: &Expr, ctx: &mut FuncContext, func: &mut Function) {
        // A.4 A4-O: the str-owned forms of a str kernel (`str_ops::str_type_of`)
        if ctx.str_kernel && self.str_emit_expr(expr, ctx, func) {
            return;
        }
        match &expr.kind {
            ExprKind::IntLiteral(n) => {
                func.instruction(&Instruction::I64Const(*n as i64));
            }

            ExprKind::FloatLiteral(n) => {
                func.instruction(&Instruction::F64Const(*n));
            }

            ExprKind::BoolLiteral(b) => {
                func.instruction(&Instruction::I32Const(if *b { 1 } else { 0 }));
            }

            ExprKind::StringLiteral(_) if ctx.str_kernel => {
                let env = self.str_env();
                if let Some(v) = self.emit_str_operand(expr, ctx, func) {
                    v.consume(&env, "value");
                }
            }
            ExprKind::StringLiteral(s) => {
                if let Some(&offset) = self.string_dedup.get(s.as_str()) {
                    func.instruction(&Instruction::I32Const(offset as i32));
                } else {
                    // #515 r3: a literal the data-section pre-scan missed has no address (was a
                    // null-pointer placeholder).
                    self.refuse_at_emit(
                        "a string literal missing from the data section has no WASM lowering; the function stays on the CPython/JS path".into(),
                        func,
                    );
                }
            }

            // A.4 A4-F: an f-string in a generic position, through the formatting lowering
            ExprKind::FString { .. } if ctx.str_kernel => {
                let env = self.str_env();
                if let Some(v) = self.emit_str_operand(expr, ctx, func) {
                    v.consume(&env, "value");
                }
            }
            ExprKind::FString { .. } => {
                self.ice_str("an f-string", func);
            }

            ExprKind::Name(name) => {
                // Tier 6: inside a lambda body, captures are loaded from
                // env_ptr (implicit local 0) at compile-time-known offsets.
                if let Some(cap) = ctx.captures.iter().find(|c| c.name == *name) {
                    func.instruction(&Instruction::LocalGet(0)); // env_ptr
                    self.emit_load_at_offset(&cap.ty, cap.offset, func);
                    return;
                }
                if ctx.str_kernel && matches!(ctx.get_local(name), Some((_, WasmType::Ptr))) {
                    // A.4 A4-R: a str name in a generic position, through the seal
                    let env = self.str_env();
                    if let Some(v) = self.emit_str_operand(expr, ctx, func) {
                        v.consume(&env, "value");
                    }
                    return;
                }
                if let Some((idx, _)) = ctx.get_local(name) {
                    func.instruction(&Instruction::LocalGet(idx));
                }
            }

            ExprKind::BinOp { left, op, right } => {
                self.emit_binop(left, *op, right, ctx, func);
            }

            ExprKind::UnaryOp { op, operand } => {
                self.emit_unaryop(*op, operand, expr.span, ctx, func);
            }

            ExprKind::Compare { left, comparisons } => {
                self.emit_compare(left, comparisons, ctx, func);
            }

            ExprKind::Call {
                func: callee,
                args,
                kwargs,
                optional,
            } => {
                // #515 r3: `emit_call` lowers positional arguments only; a keyword argument or
                // an optional call (`f?.()`) would be silently DROPPED. Refused.
                if !kwargs.is_empty() || *optional {
                    return self.refuse_at_emit(
                        "a call with keyword arguments or `?.` has no WASM lowering; the function stays on the CPython/JS path".into(),
                        func,
                    );
                }
                // A.4 A4-F: `str(x)` / `repr(x)` / `format(..)` / `'..'.format(..)` of a str kernel
                if ctx.str_kernel && self.is_format_expr(expr, ctx) {
                    let env = self.str_env();
                    if let Some(v) = self.emit_str_operand(expr, ctx, func) {
                        v.consume(&env, "value");
                    }
                    return;
                }
                self.emit_call(callee, args, ctx, func);
            }

            // A.4 A4-R: a str / `str | None` conditional
            ExprKind::IfExpr { .. }
                if ctx.str_kernel
                    && matches!(self.expr_type(expr, ctx), WasmType::Ptr | WasmType::OptStr) =>
            {
                let env = self.str_env();
                if self.expr_type(expr, ctx) == WasmType::Ptr {
                    if let Some(v) = self.emit_str_operand(expr, ctx, func) {
                        v.consume(&env, "value");
                    }
                } else if let Some(o) = self.emit_optstr_operand(expr, ctx, func) {
                    o.consume(&env, "value");
                }
            }
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                self.emit_if_expr(test, body, else_body, ctx, func);
            }

            ExprKind::Subscript { value, index, .. } => {
                // M2b: `<arr>.shape[0|1]` — the 2-D shape read (rows @+8 /
                // cols @+12). Recognized before the container-type dispatch;
                // admission (`check_shape_uses`) guarantees a 2-D array base
                // and a literal 0/1 index.
                if let ExprKind::Attribute {
                    value: base, attr, ..
                } = &value.kind
                {
                    if attr == "shape" {
                        if let (WasmType::PtrArray { .. }, ExprKind::IntLiteral(k)) =
                            (self.expr_type(base, ctx), &index.kind)
                        {
                            self.emit_array_shape(base, *k as u32, ctx, func);
                            return;
                        }
                    }
                }
                // M2b: 2-D element load `a[i, j]` / `a[i][j]`.
                if let Some((arr, i, j, dtype, form)) = self.array_2d_index(value, index, ctx) {
                    self.emit_array_2d_load(arr, i, j, dtype, form, ctx, func);
                    return;
                }
                let val_type = self.expr_type(value, ctx);
                match &val_type {
                    WasmType::Ptr if ctx.str_kernel => {
                        let env = self.str_env();
                        if let Some(v) = self.emit_str_getitem(value, index, ctx, func) {
                            v.consume(&env, "value");
                        }
                    }
                    WasmType::Ptr => {
                        self.ice_str("a str subscript", func);
                    }
                    WasmType::PtrTuple(elt_types) => {
                        // Static-offset tuple indexing — only constant integer
                        // indices are supported (Python tuples are statically
                        // shaped at compile time).
                        if let ExprKind::IntLiteral(i) = &index.kind {
                            let idx = *i as usize;
                            if idx < elt_types.len() {
                                let mut offset: u32 = 0;
                                for elt in elt_types.iter().take(idx) {
                                    offset += elt.size_bytes();
                                }
                                let ty = &elt_types[idx];
                                self.emit_expr(value, ctx, func);
                                self.emit_load_at_offset(ty, offset, func);
                                return;
                            }
                        }
                        // #515 r3: a non-literal or out-of-range tuple index (`t[i]`, `t[-1]`,
                        // `t[9]`) was a placeholder 0. Refused.
                        self.refuse_at_emit(
                            "a tuple subscript whose index is not an in-range literal has no WASM lowering; the function stays on the CPython/JS path".into(),
                            func,
                        );
                    }
                    WasmType::PtrList(elem_ty) => {
                        // List indexing: `lst[i]` — load element at
                        // ptr + 8 + i * elem_size. CVE-2026-15903 fix: the
                        // bounds check is now UNCONDITIONAL (no `needs_errors`
                        // gate — F2), tests the FULL i64 index before the
                        // i32 narrowing (F3/F4), and normalizes Python negative
                        // indices from the end (F5). Out of range never reaches
                        // the load; it raises `IndexError` or traps.
                        let elem_size = elem_ty.size_bytes();
                        let (list_temp, idx_temp) = match ctx.sub_scratch.get(ctx.sub_depth) {
                            Some(&pair) => pair,
                            None => {
                                // Unreachable by construction: the scratch pool
                                // is pre-sized to the body's measured subscript
                                // nesting (see `emit_function` / `emit_lambda_
                                // function`) and functions deeper than
                                // WASM_MAX_SUBSCRIPT_NESTING are rejected from
                                // WASM in `pyths_hir::wasm_analysis`. Guard
                                // defensively anyway: emit a runtime trap rather
                                // than panicking (crash) or clobbering another
                                // pair (silent miscompile — the k14 bug class).
                                debug_assert!(
                                    false,
                                    "list-subscript sub_depth {} exceeds pre-sized pool of {} — \
                                     eligibility pre-scan and emit disagree",
                                    ctx.sub_depth,
                                    ctx.sub_scratch.len()
                                );
                                func.instruction(&Instruction::Unreachable);
                                return;
                            }
                        };
                        // The parallel i64 bounds-check pair for this depth
                        // (normalized-index, length). Same pre-sizing guarantee.
                        let (idx64_temp, len64_temp) = match ctx.sub_scratch_i64.get(ctx.sub_depth)
                        {
                            Some(&pair) => pair,
                            None => {
                                debug_assert!(false, "sub_scratch_i64 pool undersized");
                                func.instruction(&Instruction::Unreachable);
                                return;
                            }
                        };

                        // Save lst ptr to temp. Emitting the container and
                        // index sub-expressions may itself contain nested
                        // list reads — bump sub_depth so they take their
                        // OWN scratch pair instead of clobbering this one
                        // (the Livermore k14 silent miscompile).
                        ctx.sub_depth += 1;
                        self.emit_expr(value, ctx, func);
                        ctx.sub_depth -= 1;
                        func.instruction(&Instruction::LocalSet(list_temp));
                        // Push the raw index (i64-width preserved) then run the
                        // shared normalize+bounds check. Leaves `cond` on stack.
                        ctx.sub_depth += 1;
                        self.emit_expr(index, ctx, func);
                        ctx.sub_depth -= 1;
                        let idx_ty = self.expr_type(index, ctx);
                        self.emit_list_index_check(
                            list_temp, idx_temp, idx64_temp, len64_temp, &idx_ty, func,
                        );

                        // `if cond { OOB } else { load }`, result-typed so the
                        // in-try case (where raise does not return) still leaves
                        // exactly one value and never falls through to the load.
                        let result_vt = elem_ty.to_val_type();
                        func.instruction(&Instruction::If(wasm_encoder::BlockType::Result(
                            result_vt,
                        )));
                        // OOB arm: raise/trap. If raise stays in-function (inside
                        // a try), leave a sentinel of the element type so the
                        // block result type is satisfied; the surrounding try
                        // dispatch discards it.
                        self.emit_index_oob(GenRaise::ListIndex, ctx, func);
                        if self.needs_errors && ctx.in_try() {
                            self.emit_sentinel_for(&Some((**elem_ty).clone()), func);
                        }
                        func.instruction(&Instruction::Else);
                        // In-bounds load: ptr + 8 + i * elem_size (i now exact).
                        func.instruction(&Instruction::LocalGet(list_temp));
                        func.instruction(&Instruction::I32Const(8));
                        func.instruction(&Instruction::I32Add);
                        func.instruction(&Instruction::LocalGet(idx_temp));
                        if elem_size > 1 {
                            func.instruction(&Instruction::I32Const(elem_size as i32));
                            func.instruction(&Instruction::I32Mul);
                        }
                        func.instruction(&Instruction::I32Add);
                        self.emit_load_at_offset(elem_ty, 0, func);
                        func.instruction(&Instruction::End);
                    }
                    WasmType::PtrArray { dtype, .. } => {
                        // M2a-3 array indexing: `a[i]` — load the element at
                        // ptr + 16 + i*esize (header offset 16; shape0 @ +8),
                        // width-correct + extended to the i64/f64 compute stack
                        // (`emit_array_elem_load`). Mirrors the list read path's
                        // UNCONDITIONAL full-i64 bounds check + Python negative
                        // normalization, but against shape0 @ +8, not len @ 0.
                        let dtype = *dtype;
                        let esize = dtype.size_bytes();
                        let compute = array_elem_compute_type(dtype);
                        let (arr_temp, idx_temp) = match ctx.sub_scratch.get(ctx.sub_depth) {
                            Some(&pair) => pair,
                            None => {
                                debug_assert!(false, "array-subscript sub_scratch pool undersized");
                                func.instruction(&Instruction::Unreachable);
                                return;
                            }
                        };
                        let (idx64_temp, len64_temp) = match ctx.sub_scratch_i64.get(ctx.sub_depth)
                        {
                            Some(&pair) => pair,
                            None => {
                                debug_assert!(
                                    false,
                                    "array-subscript sub_scratch_i64 pool undersized"
                                );
                                func.instruction(&Instruction::Unreachable);
                                return;
                            }
                        };
                        ctx.sub_depth += 1;
                        self.emit_expr(value, ctx, func);
                        ctx.sub_depth -= 1;
                        func.instruction(&Instruction::LocalSet(arr_temp));
                        ctx.sub_depth += 1;
                        self.emit_expr(index, ctx, func);
                        ctx.sub_depth -= 1;
                        let idx_ty = self.expr_type(index, ctx);
                        self.emit_index_check_at(
                            arr_temp,
                            idx_temp,
                            idx64_temp,
                            len64_temp,
                            &idx_ty,
                            ARRAY_LEN_OFFSET,
                            func,
                        );
                        let result_vt = compute.to_val_type();
                        func.instruction(&Instruction::If(wasm_encoder::BlockType::Result(
                            result_vt,
                        )));
                        self.emit_index_oob(GenRaise::ArrayIndex, ctx, func);
                        if self.needs_errors && ctx.in_try() {
                            self.emit_sentinel_for(&Some(compute.clone()), func);
                        }
                        func.instruction(&Instruction::Else);
                        // In-bounds address: ptr + 16 + i*esize.
                        func.instruction(&Instruction::LocalGet(arr_temp));
                        func.instruction(&Instruction::I32Const(ARRAY_ELEM_OFFSET as i32));
                        func.instruction(&Instruction::I32Add);
                        func.instruction(&Instruction::LocalGet(idx_temp));
                        if esize > 1 {
                            func.instruction(&Instruction::I32Const(esize as i32));
                            func.instruction(&Instruction::I32Mul);
                        }
                        func.instruction(&Instruction::I32Add);
                        emit_array_elem_load(dtype, func);
                        func.instruction(&Instruction::End);
                    }
                    WasmType::PtrDict(_, _) => {
                        // Dict indexing: __dict_get_str(handle, key_ptr)
                        if let Some(&idx) = self.import_indices.get("__dict_get_str") {
                            self.emit_expr(value, ctx, func);
                            self.emit_expr(index, ctx, func);
                            func.instruction(&Instruction::Call(idx));
                        } else {
                            self.refuse_at_emit(
                                "a dict subscript without the dict bridge import has no WASM lowering; the function stays on the CPython/JS path".into(),
                                func,
                            );
                        }
                    }
                    // #515 r3: a subscript of a scalar (`n[0]`, CPython TypeError) was a
                    // placeholder 0.
                    _ => {
                        self.refuse_at_emit(
                            "a subscript of a non-container value has no WASM lowering; the function stays on the CPython/JS path".into(),
                            func,
                        );
                    }
                }
            }

            ExprKind::Attribute { value, attr, .. } => {
                // Math constants like math.pi -> inline f64.const
                if let ExprKind::Name(mod_name) = &value.kind {
                    if mod_name == "math" {
                        if let Some(v) = math_constant_value(attr.as_str()) {
                            func.instruction(&Instruction::F64Const(v));
                            return;
                        }
                    }
                }
                // #515 r3: any other attribute read was a placeholder 0 ("fall through to
                // dummy"). Refused.
                self.refuse_at_emit(
                    format!("the attribute read `.{attr}` has no WASM lowering; the function stays on the CPython/JS path"),
                    func,
                );
            }

            // Step 2 -- Tier 5: Tuple literal `(a, b, c)`.
            // Layout: elements packed inline at natural alignment.
            ExprKind::Tuple(elts) => {
                self.emit_tuple_literal(elts, ctx, func);
            }

            // Step 3 -- Tier 2: List literal `[a, b, c]`.
            // Layout: [i32 length][i32 capacity][elements...]
            ExprKind::List(elts) => {
                self.emit_list_literal(elts, ctx, func);
            }

            // Step 4 -- Tier 4: Dict literal. Calls __dict.new() then
            // __dict.set_str(handle, k, v) per item. Returns the handle.
            ExprKind::Dict { items } => {
                self.emit_dict_literal(items, ctx, func);
            }

            // Step 6 -- Tier 6: Lambda. Each lambda was collected during
            // emit_module and assigned a table slot. The closure value is
            // a heap-allocated 8-byte struct `[i32 func_idx][i32 env_ptr]`.
            // For lambdas with captures, env_ptr points to a packed env
            // tuple holding the captured values. For no-capture lambdas,
            // env_ptr is 0.
            ExprKind::Lambda { .. } => {
                let idx = self.next_lambda_emit_idx.get();
                self.next_lambda_emit_idx.set(idx + 1);
                self.emit_closure_alloc(idx, ctx, func);
            }

            // An expression with no WASM lowering (a comprehension, a walrus, …)
            // must never become a placeholder value: that was a silent wrong
            // value whenever admission missed a sub-expression (#515 r2, a
            // walrus in a store index). Refuse the function; the drain demotes
            // it to the CPython/JS path.
            _ => {
                self.refuse_at_emit(
                    "an expression with no WASM lowering (comprehension, walrus, ...) reached the emitter; the function stays on the CPython/JS path".into(),
                    func,
                );
            }
        }
    }

    /// A.4 D-A8 (requirements §3, R.6): a string lowering that is not built (or not admitted) reached
    /// the emitter. The dormant `[len][bytes]` helpers that used to answer here byte-indexed
    /// non-ASCII text and are deleted; this is an INTERNAL COMPILER ERROR, recorded as the typed
    /// rejection of the function (sound by refusal: the function never emits a body, and an
    /// explicit `@wasm` request fails loudly naming the form).
    fn ice_str(&self, what: &str, func: &mut Function) {
        self.refuse_at_emit(
            format!(
                "internal compiler error: {what} reached the WASM emitter without a string \
                 lowering; the function stays on the CPython/JS path"
            ),
            func,
        );
    }

    /// Emit a load instruction matching `ty`'s WASM representation, reading
    /// from `[ptr + offset]` where `ptr` is on top of the stack.
    fn emit_load_at_offset(&self, ty: &WasmType, offset: u32, func: &mut Function) {
        match ty {
            WasmType::I64 => {
                func.instruction(&Instruction::I64Load(MemArg {
                    offset: offset as u64,
                    align: 3,
                    memory_index: 0,
                }));
            }
            WasmType::F64 => {
                func.instruction(&Instruction::F64Load(MemArg {
                    offset: offset as u64,
                    align: 3,
                    memory_index: 0,
                }));
            }
            _ => {
                // i32 representation (bool, ptr, list, dict, tuple, closure)
                func.instruction(&Instruction::I32Load(MemArg {
                    offset: offset as u64,
                    align: 2,
                    memory_index: 0,
                }));
            }
        }
    }

    /// Emit a dict literal: __dict.new() then __dict.set_str() per item.
    fn emit_dict_literal(
        &self,
        items: &[pyths_syntax::ast::DictItem],
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        // #515 r3: without the bridge imports a dict literal was a null handle / an EMPTY dict
        // (its items silently dropped). Refused.
        let set_idx = self.import_indices.get("__dict_set_str").copied();
        let new_idx = match self.import_indices.get("__dict_new") {
            Some(&i) if set_idx.is_some() || items.is_empty() => i,
            _ => {
                return self.refuse_at_emit(
                    "a dict literal without the dict bridge imports has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                )
            }
        };

        // handle = __dict.new()
        func.instruction(&Instruction::Call(new_idx));
        // Save handle to a temp.
        let ptr_temp = ctx.str_temps.first().copied().unwrap_or(0);
        func.instruction(&Instruction::LocalSet(ptr_temp));

        // For each KeyValue, set_str(handle, key_ptr, value_i64).
        if let Some(set_idx) = set_idx {
            for item in items {
                if let pyths_syntax::ast::DictItem::KeyValue { key, value } = item {
                    func.instruction(&Instruction::LocalGet(ptr_temp));
                    self.emit_expr(key, ctx, func);
                    self.emit_expr(value, ctx, func);
                    let val_ty = self.expr_type(value, ctx);
                    // #493a A2 (B.10): Identity-or-Refuse (a float value is never truncated).
                    self.emit_bind(BindSite::DictValue, &val_ty, &WasmType::I64, func);
                    func.instruction(&Instruction::Call(set_idx));
                }
            }
        }
        // Push handle as the result.
        func.instruction(&Instruction::LocalGet(ptr_temp));
    }

    /// Tier 6 HoF: `map(fn, lst)` → new list of `fn(x) for x in lst`.
    /// Requires `fn` to be a closure-typed local and `lst` to be a list.
    fn emit_map(&self, args: &[Expr], ctx: &mut FuncContext, func: &mut Function) {
        if args.len() != 2 {
            return self.refuse_at_emit(
                "`map(...)` with this argument shape has no WASM lowering; the function stays on the CPython/JS path".into(),
                func,
            );
        }
        let fn_ty = self.expr_type(&args[0], ctx);
        let lst_ty = self.expr_type(&args[1], ctx);
        let (sig, _params, ret) = match &fn_ty {
            WasmType::PtrClosure { params, ret } => (
                ClosureSig {
                    params: params.clone(),
                    ret: ret.as_ref().map(|b| (**b).clone()),
                },
                params.clone(),
                ret.as_ref().map(|b| (**b).clone()),
            ),
            _ => {
                return self.refuse_at_emit(
                    "`map(...)` with this argument shape has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                );
            }
        };
        let in_elem = match &lst_ty {
            WasmType::PtrList(t) => (**t).clone(),
            _ => {
                return self.refuse_at_emit(
                    "`map(...)` with this argument shape has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                );
            }
        };
        let out_elem = ret.unwrap_or(in_elem.clone());
        let in_size = in_elem.size_bytes();
        let out_size = out_elem.size_bytes();
        let type_idx = match self.closure_type_indices.get(&sig) {
            Some(&i) => i,
            None => {
                return self.refuse_at_emit(
                    "`map(...)` with this argument shape has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                );
            }
        };
        let fn_t = ctx.str_temps.get(3).copied().unwrap_or(0);
        let lst_t = ctx.str_temps.get(4).copied().unwrap_or(0);
        let res_t = ctx.str_temps.get(5).copied().unwrap_or(0);
        let i_t = ctx.str_temps.get(6).copied().unwrap_or(0);
        let n_t = ctx.str_temps.get(7).copied().unwrap_or(0);

        // Save fn closure ptr, lst ptr.
        self.emit_expr(&args[0], ctx, func);
        func.instruction(&Instruction::LocalSet(fn_t));
        self.emit_expr(&args[1], ctx, func);
        func.instruction(&Instruction::LocalSet(lst_t));
        // n = lst.length
        func.instruction(&Instruction::LocalGet(lst_t));
        func.instruction(&Instruction::I32Load(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));
        func.instruction(&Instruction::LocalSet(n_t));
        // Allocate result list: 8 + n * out_size (#625: guarded, `out_size` may exceed the source's
        // element size, so the i32 product can wrap)
        emit_sized_bytes(self.ovf_global_idx, n_t, out_size, 8, func);
        func.instruction(&Instruction::Call(self.alloc_func_idx));
        func.instruction(&Instruction::LocalSet(res_t));
        // Store length, capacity.
        func.instruction(&Instruction::LocalGet(res_t));
        func.instruction(&Instruction::LocalGet(n_t));
        func.instruction(&Instruction::I32Store(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));
        func.instruction(&Instruction::LocalGet(res_t));
        func.instruction(&Instruction::LocalGet(n_t));
        func.instruction(&Instruction::I32Store(MemArg {
            offset: 4,
            align: 2,
            memory_index: 0,
        }));
        // i = 0
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::LocalSet(i_t));
        // block + loop
        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty));
        func.instruction(&Instruction::Loop(wasm_encoder::BlockType::Empty));
        // if i >= n: break
        func.instruction(&Instruction::LocalGet(i_t));
        func.instruction(&Instruction::LocalGet(n_t));
        func.instruction(&Instruction::I32GeS);
        func.instruction(&Instruction::BrIf(1));
        // Compute write address: res + 8 + i * out_size
        func.instruction(&Instruction::LocalGet(res_t));
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalGet(i_t));
        if out_size > 1 {
            func.instruction(&Instruction::I32Const(out_size as i32));
            func.instruction(&Instruction::I32Mul);
        }
        func.instruction(&Instruction::I32Add);
        // Push env_ptr (closure[4]).
        func.instruction(&Instruction::LocalGet(fn_t));
        func.instruction(&Instruction::I32Load(MemArg {
            offset: 4,
            align: 2,
            memory_index: 0,
        }));
        // Push lst[i]
        func.instruction(&Instruction::LocalGet(lst_t));
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalGet(i_t));
        if in_size > 1 {
            func.instruction(&Instruction::I32Const(in_size as i32));
            func.instruction(&Instruction::I32Mul);
        }
        func.instruction(&Instruction::I32Add);
        self.emit_load_at_offset(&in_elem, 0, func);
        // Push func_idx (closure[0]) then call_indirect
        func.instruction(&Instruction::LocalGet(fn_t));
        func.instruction(&Instruction::I32Load(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));
        self.emit_user_call(
            &Instruction::CallIndirect {
                type_index: type_idx,
                table_index: 0,
            },
            ctx,
            func,
        );
        // Stack: write_addr, output_value → store
        match &out_elem {
            WasmType::I64 => func.instruction(&Instruction::I64Store(MemArg {
                offset: 0,
                align: 3,
                memory_index: 0,
            })),
            WasmType::F64 => func.instruction(&Instruction::F64Store(MemArg {
                offset: 0,
                align: 3,
                memory_index: 0,
            })),
            _ => func.instruction(&Instruction::I32Store(MemArg {
                offset: 0,
                align: 2,
                memory_index: 0,
            })),
        };
        // i++
        func.instruction(&Instruction::LocalGet(i_t));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalSet(i_t));
        func.instruction(&Instruction::Br(0));
        func.instruction(&Instruction::End); // loop
        func.instruction(&Instruction::End); // block
        func.instruction(&Instruction::LocalGet(res_t));
    }

    /// Tier 6 HoF: `filter(fn, lst)` → new list of `x for x in lst if fn(x)`.
    /// Allocates worst-case (full length) and trims length at the end.
    fn emit_filter(&self, args: &[Expr], ctx: &mut FuncContext, func: &mut Function) {
        if args.len() != 2 {
            return self.refuse_at_emit(
                "`filter(...)` with this argument shape has no WASM lowering; the function stays on the CPython/JS path".into(),
                func,
            );
        }
        let fn_ty = self.expr_type(&args[0], ctx);
        let lst_ty = self.expr_type(&args[1], ctx);
        let (sig, _params) = match &fn_ty {
            WasmType::PtrClosure { params, ret } => (
                ClosureSig {
                    params: params.clone(),
                    ret: ret.as_ref().map(|b| (**b).clone()),
                },
                params.clone(),
            ),
            _ => {
                return self.refuse_at_emit(
                    "`filter(...)` with this argument shape has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                );
            }
        };
        let elem = match &lst_ty {
            WasmType::PtrList(t) => (**t).clone(),
            _ => {
                return self.refuse_at_emit(
                    "`filter(...)` with this argument shape has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                );
            }
        };
        let elem_size = elem.size_bytes();
        let type_idx = match self.closure_type_indices.get(&sig) {
            Some(&i) => i,
            None => {
                return self.refuse_at_emit(
                    "`filter(...)` with this argument shape has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                );
            }
        };
        let fn_t = ctx.str_temps.get(3).copied().unwrap_or(0);
        let lst_t = ctx.str_temps.get(4).copied().unwrap_or(0);
        let res_t = ctx.str_temps.get(5).copied().unwrap_or(0);
        let i_t = ctx.str_temps.get(6).copied().unwrap_or(0);
        let n_t = ctx.str_temps.get(7).copied().unwrap_or(0);
        // out_count uses save slot
        let cnt_t = ctx.str_saves.first().copied().unwrap_or(0);

        self.emit_expr(&args[0], ctx, func);
        func.instruction(&Instruction::LocalSet(fn_t));
        self.emit_expr(&args[1], ctx, func);
        func.instruction(&Instruction::LocalSet(lst_t));
        // n = lst.length
        func.instruction(&Instruction::LocalGet(lst_t));
        func.instruction(&Instruction::I32Load(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));
        func.instruction(&Instruction::LocalSet(n_t));
        // Allocate worst-case result: 8 + n * elem_size (#625: through the size guard)
        emit_sized_bytes(self.ovf_global_idx, n_t, elem_size, 8, func);
        func.instruction(&Instruction::Call(self.alloc_func_idx));
        func.instruction(&Instruction::LocalSet(res_t));
        // capacity = n
        func.instruction(&Instruction::LocalGet(res_t));
        func.instruction(&Instruction::LocalGet(n_t));
        func.instruction(&Instruction::I32Store(MemArg {
            offset: 4,
            align: 2,
            memory_index: 0,
        }));
        // out_count = 0
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::LocalSet(cnt_t));
        // i = 0
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::LocalSet(i_t));
        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty));
        func.instruction(&Instruction::Loop(wasm_encoder::BlockType::Empty));
        func.instruction(&Instruction::LocalGet(i_t));
        func.instruction(&Instruction::LocalGet(n_t));
        func.instruction(&Instruction::I32GeS);
        func.instruction(&Instruction::BrIf(1));
        // Push env_ptr, then x, then func_idx, call_indirect → returns bool (i32)
        func.instruction(&Instruction::LocalGet(fn_t));
        func.instruction(&Instruction::I32Load(MemArg {
            offset: 4,
            align: 2,
            memory_index: 0,
        }));
        // x = lst[i]
        func.instruction(&Instruction::LocalGet(lst_t));
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalGet(i_t));
        if elem_size > 1 {
            func.instruction(&Instruction::I32Const(elem_size as i32));
            func.instruction(&Instruction::I32Mul);
        }
        func.instruction(&Instruction::I32Add);
        self.emit_load_at_offset(&elem, 0, func);
        // func_idx
        func.instruction(&Instruction::LocalGet(fn_t));
        func.instruction(&Instruction::I32Load(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));
        self.emit_user_call(
            &Instruction::CallIndirect {
                type_index: type_idx,
                table_index: 0,
            },
            ctx,
            func,
        );
        // Result is i32 (bool). If non-zero, append x to result.
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        // Compute write addr: res + 8 + cnt * elem_size
        func.instruction(&Instruction::LocalGet(res_t));
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalGet(cnt_t));
        if elem_size > 1 {
            func.instruction(&Instruction::I32Const(elem_size as i32));
            func.instruction(&Instruction::I32Mul);
        }
        func.instruction(&Instruction::I32Add);
        // Push x = lst[i] again
        func.instruction(&Instruction::LocalGet(lst_t));
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalGet(i_t));
        if elem_size > 1 {
            func.instruction(&Instruction::I32Const(elem_size as i32));
            func.instruction(&Instruction::I32Mul);
        }
        func.instruction(&Instruction::I32Add);
        self.emit_load_at_offset(&elem, 0, func);
        // Store
        match &elem {
            WasmType::I64 => func.instruction(&Instruction::I64Store(MemArg {
                offset: 0,
                align: 3,
                memory_index: 0,
            })),
            WasmType::F64 => func.instruction(&Instruction::F64Store(MemArg {
                offset: 0,
                align: 3,
                memory_index: 0,
            })),
            _ => func.instruction(&Instruction::I32Store(MemArg {
                offset: 0,
                align: 2,
                memory_index: 0,
            })),
        };
        // cnt++
        func.instruction(&Instruction::LocalGet(cnt_t));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalSet(cnt_t));
        func.instruction(&Instruction::End); // if
                                             // i++
        func.instruction(&Instruction::LocalGet(i_t));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalSet(i_t));
        func.instruction(&Instruction::Br(0));
        func.instruction(&Instruction::End); // loop
        func.instruction(&Instruction::End); // block
                                             // Set length = cnt
        func.instruction(&Instruction::LocalGet(res_t));
        func.instruction(&Instruction::LocalGet(cnt_t));
        func.instruction(&Instruction::I32Store(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));
        func.instruction(&Instruction::LocalGet(res_t));
    }

    /// Tier 6 HoF: `reduce(fn, iter, init)` → fold.
    /// `result = init; for x in iter: result = fn(result, x); return result`.
    fn emit_reduce(&self, args: &[Expr], ctx: &mut FuncContext, func: &mut Function) {
        if args.len() != 3 {
            return self.refuse_at_emit(
                "`reduce(...)` with this argument shape has no WASM lowering; the function stays on the CPython/JS path".into(),
                func,
            );
        }
        let fn_ty = self.expr_type(&args[0], ctx);
        let lst_ty = self.expr_type(&args[1], ctx);
        let init_ty = self.expr_type(&args[2], ctx);
        let lst_elem = match &lst_ty {
            WasmType::PtrList(t) => (**t).clone(),
            _ => {
                return self.refuse_at_emit(
                    "`reduce(...)` with this argument shape has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                );
            }
        };
        let (sig, _params, ret) = match &fn_ty {
            WasmType::PtrClosure { params, ret } => {
                // Unannotated lambdas default their params to I64 in
                // `expr_type`, but the lambda's actual emitted body —
                // collected via `collect_lambdas_in_expr_scoped_with_overrides`
                // — uses the inferred `(init_ty, elem_ty)` types when
                // this call is a HoF. Reconstruct the sig from that
                // context so `closure_type_indices.get` matches the
                // registered key.
                let want_override = params.len() == 2
                    && params.iter().all(|p| matches!(p, WasmType::I64))
                    && (lst_elem != WasmType::I64 || init_ty != WasmType::I64);
                let new_params: Vec<WasmType> = if want_override {
                    vec![init_ty.clone(), lst_elem.clone()]
                } else {
                    params.clone()
                };
                let new_ret = if want_override {
                    Some(init_ty.clone())
                } else {
                    ret.as_ref().map(|b| (**b).clone())
                };
                (
                    ClosureSig {
                        params: new_params.clone(),
                        ret: new_ret.clone(),
                    },
                    new_params,
                    new_ret,
                )
            }
            _ => {
                return self.refuse_at_emit(
                    "`reduce(...)` with this argument shape has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                );
            }
        };
        let elem = lst_elem;
        let elem_size = elem.size_bytes();
        let acc_ty = ret.unwrap_or(elem.clone());
        let type_idx = match self.closure_type_indices.get(&sig) {
            Some(&i) => i,
            None => {
                return self.refuse_at_emit(
                    "`reduce(...)` with this argument shape has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                );
            }
        };
        let fn_t = ctx.str_temps.get(3).copied().unwrap_or(0);
        let lst_t = ctx.str_temps.get(4).copied().unwrap_or(0);
        let i_t = ctx.str_temps.get(6).copied().unwrap_or(0);
        let n_t = ctx.str_temps.get(7).copied().unwrap_or(0);
        // The accumulator uses a typed local pre-allocated by collect_locals
        // when reduce() is detected: $reduce_i64 (most common) or $reduce_f64.
        // i32 / Ptr accumulators reuse str_temps[5].
        let i32_acc = ctx.str_temps.get(5).copied().unwrap_or(0);
        let i64_acc = ctx.get_local(&tmp_name("reduce_i64", "")).map(|(i, _)| i);
        let f64_acc = ctx.get_local(&tmp_name("reduce_f64", "")).map(|(i, _)| i);

        self.emit_expr(&args[0], ctx, func);
        func.instruction(&Instruction::LocalSet(fn_t));
        self.emit_expr(&args[1], ctx, func);
        func.instruction(&Instruction::LocalSet(lst_t));
        func.instruction(&Instruction::LocalGet(lst_t));
        func.instruction(&Instruction::I32Load(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));
        func.instruction(&Instruction::LocalSet(n_t));

        // Pick the right accumulator local for acc_ty. Returns the local idx
        // and a setter/getter pair via match in subsequent code.
        let acc_idx = match &acc_ty {
            WasmType::I64 => i64_acc.unwrap_or(i32_acc),
            WasmType::F64 => f64_acc.unwrap_or(i32_acc),
            _ => i32_acc,
        };

        // init → acc
        self.emit_expr(&args[2], ctx, func);
        let init_ty = self.expr_type(&args[2], ctx);
        // #493a A2 (B.11): Identity-or-Refuse.
        self.emit_bind(BindSite::ReduceAcc, &init_ty, &acc_ty, func);
        func.instruction(&Instruction::LocalSet(acc_idx));
        // i = 0
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::LocalSet(i_t));
        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty));
        func.instruction(&Instruction::Loop(wasm_encoder::BlockType::Empty));
        func.instruction(&Instruction::LocalGet(i_t));
        func.instruction(&Instruction::LocalGet(n_t));
        func.instruction(&Instruction::I32GeS);
        func.instruction(&Instruction::BrIf(1));
        // call: env_ptr, acc, x, func_idx
        func.instruction(&Instruction::LocalGet(fn_t));
        func.instruction(&Instruction::I32Load(MemArg {
            offset: 4,
            align: 2,
            memory_index: 0,
        }));
        func.instruction(&Instruction::LocalGet(acc_idx));
        // x = lst[i]
        func.instruction(&Instruction::LocalGet(lst_t));
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalGet(i_t));
        if elem_size > 1 {
            func.instruction(&Instruction::I32Const(elem_size as i32));
            func.instruction(&Instruction::I32Mul);
        }
        func.instruction(&Instruction::I32Add);
        self.emit_load_at_offset(&elem, 0, func);
        // func_idx
        func.instruction(&Instruction::LocalGet(fn_t));
        func.instruction(&Instruction::I32Load(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));
        self.emit_user_call(
            &Instruction::CallIndirect {
                type_index: type_idx,
                table_index: 0,
            },
            ctx,
            func,
        );
        func.instruction(&Instruction::LocalSet(acc_idx));
        func.instruction(&Instruction::LocalGet(i_t));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalSet(i_t));
        func.instruction(&Instruction::Br(0));
        func.instruction(&Instruction::End); // loop
        func.instruction(&Instruction::End); // block
        func.instruction(&Instruction::LocalGet(acc_idx));
    }

    /// Tier 6 HoF: `sorted(lst)` (no key for v1) → ascending insertion
    /// sort. Returns a new list with sorted elements.
    ///
    /// Supported element types:
    /// * `I64` — 8B signed integer, `I64Le` compare.
    /// * `F64` — 8B IEEE-754, `F64Le` compare.
    /// * `I32` (and `Bool`, since booleans are stored as i32) — 4B
    ///   signed integer, `I32Le` compare.
    ///
    /// `Ptr` (string and other pointer lists) is not yet supported —
    /// pointer-equality is the only available i32 compare, which would
    /// only sort by allocation order rather than content. Those lists
    /// pass through unchanged. Implementing lexicographic string
    /// compare in WASM is queued.
    fn emit_sorted(&self, args: &[Expr], ctx: &mut FuncContext, func: &mut Function) {
        if args.is_empty() {
            return self.refuse_at_emit(
                "`sorted(...)` with this argument shape has no WASM lowering; the function stays on the CPython/JS path".into(),
                func,
            );
        }
        let lst_ty = self.expr_type(&args[0], ctx);
        let elem = match &lst_ty {
            WasmType::PtrList(t) => (**t).clone(),
            _ => {
                return self.refuse_at_emit(
                    "`sorted(...)` with this argument shape has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                );
            }
        };
        // Per-type instruction selection. The list-bulk-copy and
        // pointer-arithmetic instructions are i32-typed regardless of
        // element type; only the slot-level access + compare changes.
        // Note: I32 uses align: 2 (4-byte alignment); I64/F64 use
        // align: 3 (8-byte alignment) — these match the slot widths.
        let (key_local_ty, load_instr, store_instr, le_instr) = match elem {
            WasmType::I64 => (
                WasmType::I64,
                Instruction::I64Load(MemArg {
                    offset: 0,
                    align: 3,
                    memory_index: 0,
                }),
                Instruction::I64Store(MemArg {
                    offset: 0,
                    align: 3,
                    memory_index: 0,
                }),
                Instruction::I64LeS,
            ),
            WasmType::F64 => (
                WasmType::F64,
                Instruction::F64Load(MemArg {
                    offset: 0,
                    align: 3,
                    memory_index: 0,
                }),
                Instruction::F64Store(MemArg {
                    offset: 0,
                    align: 3,
                    memory_index: 0,
                }),
                Instruction::F64Le,
            ),
            WasmType::I32 => (
                WasmType::I32,
                Instruction::I32Load(MemArg {
                    offset: 0,
                    align: 2,
                    memory_index: 0,
                }),
                Instruction::I32Store(MemArg {
                    offset: 0,
                    align: 2,
                    memory_index: 0,
                }),
                Instruction::I32LeS,
            ),
            _ => {
                // Ptr / string lists: lexicographic compare not yet implemented. #515 r3: the
                // UNSORTED list used to stand in for the sorted one. Refused.
                return self.refuse_at_emit(
                    "`sorted(...)` of a list of pointers (e.g. strings) has no WASM lowering; the function stays on the CPython/JS path".into(),
                    func,
                );
            }
        };
        let elem_size = elem.size_bytes();
        let lst_t = ctx.str_temps.get(4).copied().unwrap_or(0);
        let res_t = ctx.str_temps.get(5).copied().unwrap_or(0);
        let i_t = ctx.str_temps.get(6).copied().unwrap_or(0);
        let n_t = ctx.str_temps.get(7).copied().unwrap_or(0);
        let j_t = ctx.str_temps.get(3).copied().unwrap_or(0);

        self.emit_expr(&args[0], ctx, func);
        func.instruction(&Instruction::LocalSet(lst_t));
        // n = length
        func.instruction(&Instruction::LocalGet(lst_t));
        func.instruction(&Instruction::I32Load(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));
        func.instruction(&Instruction::LocalSet(n_t));
        // Allocate result and copy contents (#625: through the size guard).
        emit_sized_bytes(self.ovf_global_idx, n_t, elem_size, 8, func);
        func.instruction(&Instruction::Call(self.alloc_func_idx));
        func.instruction(&Instruction::LocalSet(res_t));
        // Copy header + bytes.
        func.instruction(&Instruction::LocalGet(res_t));
        func.instruction(&Instruction::LocalGet(n_t));
        func.instruction(&Instruction::I32Store(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));
        func.instruction(&Instruction::LocalGet(res_t));
        func.instruction(&Instruction::LocalGet(n_t));
        func.instruction(&Instruction::I32Store(MemArg {
            offset: 4,
            align: 2,
            memory_index: 0,
        }));
        // memory.copy elements
        // dest: res + 8
        func.instruction(&Instruction::LocalGet(res_t));
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        // src: lst + 8
        func.instruction(&Instruction::LocalGet(lst_t));
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        // size: n * elem_size
        func.instruction(&Instruction::LocalGet(n_t));
        func.instruction(&Instruction::I32Const(elem_size as i32));
        func.instruction(&Instruction::I32Mul);
        func.instruction(&Instruction::MemoryCopy {
            src_mem: 0,
            dst_mem: 0,
        });

        // Insertion sort on res[8..].
        // for i in 1..n:
        //   key = res[i]
        //   j = i - 1
        //   while j >= 0 and res[j] > key:
        //     res[j+1] = res[j]
        //     j -= 1
        //   res[j+1] = key
        // We use:
        //   i_t = i (i32), n_t = n, res_t = result ptr
        //   j_t = j (i32)
        //   key in str_saves[0] (we need an i64 — but saves are i32). Use a
        //   global temp via memory? Actually we need an i64 local. The
        //   simplest is to re-load key from res[i] each iteration of the
        //   inner while loop by tracking i (i_t) — once we displace res[i]
        //   the original value is gone. We need a dedicated i64 local.
        // Workaround: the lambda body's str_saves are i32. The function we're
        // emitting sort INTO does have access to all ctx.locals. Let me allocate
        // a fresh i64 local via get_or_alloc_local with a synthetic name.
        // The key local must match the element type so the load → set →
        // compare → store chain typechecks under wasm-validate.
        let (key_fam, key_ty_clone) = match key_local_ty {
            WasmType::I64 => ("sort_key", WasmType::I64),
            WasmType::F64 => ("sort_key_f64", WasmType::F64),
            WasmType::I32 => ("sort_key_i32", WasmType::I32),
            _ => ("sort_key", WasmType::I64),
        };
        let key_idx = ctx.get_or_alloc_local(&tmp_name(key_fam, ""), key_ty_clone);

        // i = 1
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::LocalSet(i_t));
        // outer block + loop
        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty));
        func.instruction(&Instruction::Loop(wasm_encoder::BlockType::Empty));
        // if i >= n: break
        func.instruction(&Instruction::LocalGet(i_t));
        func.instruction(&Instruction::LocalGet(n_t));
        func.instruction(&Instruction::I32GeS);
        func.instruction(&Instruction::BrIf(1));
        // key = res[i]
        func.instruction(&Instruction::LocalGet(res_t));
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalGet(i_t));
        func.instruction(&Instruction::I32Const(elem_size as i32));
        func.instruction(&Instruction::I32Mul);
        func.instruction(&Instruction::I32Add);
        func.instruction(&load_instr);
        func.instruction(&Instruction::LocalSet(key_idx));
        // j = i - 1
        func.instruction(&Instruction::LocalGet(i_t));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Sub);
        func.instruction(&Instruction::LocalSet(j_t));
        // inner loop
        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty));
        func.instruction(&Instruction::Loop(wasm_encoder::BlockType::Empty));
        // if j < 0: break
        func.instruction(&Instruction::LocalGet(j_t));
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::I32LtS);
        func.instruction(&Instruction::BrIf(1));
        // load res[j]
        func.instruction(&Instruction::LocalGet(res_t));
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalGet(j_t));
        func.instruction(&Instruction::I32Const(elem_size as i32));
        func.instruction(&Instruction::I32Mul);
        func.instruction(&Instruction::I32Add);
        func.instruction(&load_instr);
        // compare with key: if res[j] <= key, break
        func.instruction(&Instruction::LocalGet(key_idx));
        func.instruction(&le_instr);
        func.instruction(&Instruction::BrIf(1));
        // res[j+1] = res[j]
        // dest = res + 8 + (j+1) * 8
        func.instruction(&Instruction::LocalGet(res_t));
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalGet(j_t));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::I32Const(elem_size as i32));
        func.instruction(&Instruction::I32Mul);
        func.instruction(&Instruction::I32Add);
        // value = res[j]
        func.instruction(&Instruction::LocalGet(res_t));
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalGet(j_t));
        func.instruction(&Instruction::I32Const(elem_size as i32));
        func.instruction(&Instruction::I32Mul);
        func.instruction(&Instruction::I32Add);
        func.instruction(&load_instr);
        func.instruction(&store_instr);
        // j -= 1
        func.instruction(&Instruction::LocalGet(j_t));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Sub);
        func.instruction(&Instruction::LocalSet(j_t));
        func.instruction(&Instruction::Br(0));
        func.instruction(&Instruction::End); // inner loop
        func.instruction(&Instruction::End); // inner block
                                             // res[j+1] = key
        func.instruction(&Instruction::LocalGet(res_t));
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalGet(j_t));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::I32Const(elem_size as i32));
        func.instruction(&Instruction::I32Mul);
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalGet(key_idx));
        func.instruction(&store_instr);
        // i++
        func.instruction(&Instruction::LocalGet(i_t));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalSet(i_t));
        func.instruction(&Instruction::Br(0));
        func.instruction(&Instruction::End); // outer loop
        func.instruction(&Instruction::End); // outer block
        func.instruction(&Instruction::LocalGet(res_t));
    }

    /// Emit a tuple literal: alloc, store each element by offset, return ptr.
    fn emit_tuple_literal(&self, elts: &[Expr], ctx: &mut FuncContext, func: &mut Function) {
        let elt_types: Vec<WasmType> = elts.iter().map(|e| self.expr_type(e, ctx)).collect();
        let mut offsets: Vec<u32> = Vec::with_capacity(elts.len());
        let mut total: u32 = 0;
        for ty in &elt_types {
            offsets.push(total);
            total += ty.size_bytes();
        }
        if total == 0 {
            func.instruction(&Instruction::I32Const(0));
            return;
        }
        // Allocate
        func.instruction(&Instruction::I32Const(total as i32));
        func.instruction(&Instruction::Call(self.alloc_func_idx));
        let ptr_temp = ctx.str_temps.first().copied().unwrap_or(0);
        func.instruction(&Instruction::LocalSet(ptr_temp));
        // Store each element
        for (i, e) in elts.iter().enumerate() {
            let ty = &elt_types[i];
            let offset = offsets[i];
            func.instruction(&Instruction::LocalGet(ptr_temp));
            self.emit_expr(e, ctx, func);
            match ty {
                WasmType::I64 => {
                    func.instruction(&Instruction::I64Store(MemArg {
                        offset: offset as u64,
                        align: 3,
                        memory_index: 0,
                    }));
                }
                WasmType::F64 => {
                    func.instruction(&Instruction::F64Store(MemArg {
                        offset: offset as u64,
                        align: 3,
                        memory_index: 0,
                    }));
                }
                _ => {
                    func.instruction(&Instruction::I32Store(MemArg {
                        offset: offset as u64,
                        align: 2,
                        memory_index: 0,
                    }));
                }
            }
        }
        // Return ptr
        func.instruction(&Instruction::LocalGet(ptr_temp));
    }

    /// Emit a list literal: alloc `[len][cap][elements...]`, store, return ptr.
    fn emit_list_literal(&self, elts: &[Expr], ctx: &mut FuncContext, func: &mut Function) {
        let n = elts.len();
        let elem_ty = if n == 0 {
            WasmType::I64 // arbitrary; empty list has no element store
        } else {
            self.expr_type(&elts[0], ctx)
        };
        let elem_size = elem_ty.size_bytes();
        let total = 8u32 + (n as u32) * elem_size;
        // fable r3 BLOCKER-1 (ROOT fix): the literal's base pointer lives in a
        // PER-DEPTH save slot (`str_saves[str_depth]`), and every element is
        // emitted at `str_depth + 1`, the same discipline `emit_list_repeat` /
        // the string ops use. It used to live in the shared `str_temps[0]`,
        // which ANY list-producing element (a nested literal, `xs * 2`, …)
        // overwrote: `[n, len(xs * 2)]` evaluated to `xs` itself, and
        // `[len(xs * 2), n]` stored `n` into the caller's `xs[1]`. The save
        // pool is sized from the body's expression depth (`emit_function`),
        // so the slot always exists.
        let depth = ctx.str_depth;
        let Some(ptr_temp) = ctx.str_saves.get(depth).copied() else {
            // No save pool (a lambda body: lambdas are refused at admission, so
            // unreachable today). Trap LOUDLY rather than reuse a shared scratch.
            func.instruction(&Instruction::Unreachable);
            return;
        };
        ctx.str_depth = depth + 1;

        func.instruction(&Instruction::I32Const(total as i32));
        func.instruction(&Instruction::Call(self.alloc_func_idx));
        func.instruction(&Instruction::LocalSet(ptr_temp));
        // length
        func.instruction(&Instruction::LocalGet(ptr_temp));
        func.instruction(&Instruction::I32Const(n as i32));
        func.instruction(&Instruction::I32Store(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));
        // capacity
        func.instruction(&Instruction::LocalGet(ptr_temp));
        func.instruction(&Instruction::I32Const(n as i32));
        func.instruction(&Instruction::I32Store(MemArg {
            offset: 4,
            align: 2,
            memory_index: 0,
        }));
        // elements
        for (i, e) in elts.iter().enumerate() {
            let offset = 8u32 + (i as u32) * elem_size;
            func.instruction(&Instruction::LocalGet(ptr_temp));
            self.emit_expr(e, ctx, func);
            let actual = self.expr_type(e, ctx);
            // #493a A2 (B.7): Identity-or-Refuse (`[2.5, a]` never widens `a`).
            self.emit_bind(BindSite::ListLit, &actual, &elem_ty, func);
            match elem_ty {
                WasmType::I64 => {
                    func.instruction(&Instruction::I64Store(MemArg {
                        offset: offset as u64,
                        align: 3,
                        memory_index: 0,
                    }));
                }
                WasmType::F64 => {
                    func.instruction(&Instruction::F64Store(MemArg {
                        offset: offset as u64,
                        align: 3,
                        memory_index: 0,
                    }));
                }
                _ => {
                    func.instruction(&Instruction::I32Store(MemArg {
                        offset: offset as u64,
                        align: 2,
                        memory_index: 0,
                    }));
                }
            }
        }
        ctx.str_depth = depth;
        func.instruction(&Instruction::LocalGet(ptr_temp));
    }

    /// Emit `list_expr * count_expr` where list_expr is a PtrList and count_expr
    /// is an integer (I64 or I32). Allocates a new list with `new_len = src_len * n`
    /// elements, copies the source `n` times via `memory.copy`, and leaves the new
    /// list pointer on the WASM value stack.
    ///
    /// Memory layout (matches emit_list_literal exactly):
    ///   [i32 length][i32 capacity][elem0][elem1]...
    ///   Header = 8 bytes; element size from WasmType::size_bytes().
    fn emit_list_repeat(
        &self,
        list_expr: &Expr,
        count_expr: &Expr,
        list_ty: &WasmType,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let elem_ty = match list_ty {
            WasmType::PtrList(inner) => (**inner).clone(),
            _ => return,
        };
        let elem_size = elem_ty.size_bytes() as i32;

        // Save/restore str_depth so nested string operations stay correct.
        let save_depth = ctx.str_depth;
        ctx.str_depth = save_depth + 1;

        // ── Step 1: evaluate list_expr ── save to str_saves[save_depth]
        // Using a save slot protects the pointer if count_expr evaluation
        // re-uses str_temps internally (e.g. list subscript uses str_temps[0]).
        self.emit_expr(list_expr, ctx, func);
        func.instruction(&Instruction::LocalSet(ctx.str_saves[save_depth]));

        // ── Step 2: evaluate count_expr ── convert to i32, save to str_temps[1]
        // G3 C8 (PLAN_wasm_gate_g3 §2 C8): a NON-frozen function bounds the i64 count BEFORE it
        // is narrowed, in the ONE out-of-line helper `__rep_bound(count, src_len, max) -> i64`
        // (`rep_bound_function`): the count goes from the value stack straight into the call and
        // comes back exact (0 or <= i32::MAX), then takes the v0.2.9 prologue VERBATIM (wrap,
        // clamp, load src_len). The kernel gains no local and no inline control flow: an inline
        // i64 bound (or an i64 count carried in a local) perturbed V8's codegen of the hot loops,
        // up to 1.09x. the frozen arm deleted by #493b Mb1a (and the LIST_REPEAT_WRAP mutant) keep the bare v0.2.9 narrowing.
        let legacy = list_repeat_wrap();
        let ct = self.expr_type(count_expr, ctx);
        self.emit_expr(count_expr, ctx, func);
        if legacy {
            if ct == WasmType::I64 {
                func.instruction(&Instruction::I32WrapI64);
            }
        } else {
            if ct != WasmType::I64 {
                func.instruction(&Instruction::I64ExtendI32S);
            }
            // stack: [count:i64] -> __rep_bound(count, src_len, max) -> [n:i64], 0 <= n <= i32::MAX
            func.instruction(&Instruction::LocalGet(ctx.str_saves[save_depth])); // src_ptr
            func.instruction(&Instruction::I32Load(MemArg {
                offset: 0,
                align: 2,
                memory_index: 0,
            })); // src_len
                 // the largest element count whose allocation `count * elem_size + 8` fits an i32
            func.instruction(&Instruction::I32Const((i32::MAX - 8) / elem_size));
            func.instruction(&Instruction::Call(self.rep_bound_func));
            self.rep_bound_used.set(true);
            func.instruction(&Instruction::I32WrapI64); // exact: the helper bounded it
        }
        func.instruction(&Instruction::LocalSet(ctx.str_temps[1])); // n (raw)

        ctx.str_depth = save_depth;

        // Move src_ptr from save slot into str_temps[0] for the computation.
        func.instruction(&Instruction::LocalGet(ctx.str_saves[save_depth]));
        func.instruction(&Instruction::LocalSet(ctx.str_temps[0])); // src_ptr

        // Copy indices into plain locals — no mutable borrow of ctx after this.
        let t0 = ctx.str_temps[0]; // src_ptr
        let t1 = ctx.str_temps[1]; // n
        let t2 = ctx.str_temps[2]; // src_len
        let t3 = ctx.str_temps[3]; // new_len  (src_len * n)
        let t4 = ctx.str_temps[4]; // dst_ptr
        let t5 = ctx.str_temps[5]; // copy_byte_count  (src_len * elem_size)
        let t6 = ctx.str_temps[6]; // loop counter i

        // ── Step 3: clamp n = max(0, n) ──
        // WASM select(val_true, val_false, cond): pops cond then val_false then val_true.
        func.instruction(&Instruction::LocalGet(t1)); // val_true  = n
        func.instruction(&Instruction::I32Const(0)); // val_false = 0
        func.instruction(&Instruction::LocalGet(t1)); // n (for comparison)
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::I32GtS); // cond = n > 0
        func.instruction(&Instruction::Select); // result = n > 0 ? n : 0
        func.instruction(&Instruction::LocalSet(t1)); // n = max(0, n)

        // ── Step 4: load src_len from list header ──
        func.instruction(&Instruction::LocalGet(t0));
        func.instruction(&Instruction::I32Load(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));
        func.instruction(&Instruction::LocalSet(t2)); // src_len

        // ── Step 5: new_len = src_len * n ──
        func.instruction(&Instruction::LocalGet(t2));
        func.instruction(&Instruction::LocalGet(t1));
        func.instruction(&Instruction::I32Mul);
        func.instruction(&Instruction::LocalSet(t3)); // new_len

        // ── Step 6: copy_byte_count = src_len * elem_size ──
        func.instruction(&Instruction::LocalGet(t2));
        func.instruction(&Instruction::I32Const(elem_size));
        func.instruction(&Instruction::I32Mul);
        func.instruction(&Instruction::LocalSet(t5)); // copy_byte_count

        // ── Step 7: allocate  new_len * elem_size + 8  bytes ──
        func.instruction(&Instruction::LocalGet(t3));
        func.instruction(&Instruction::I32Const(elem_size));
        func.instruction(&Instruction::I32Mul);
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::Call(self.alloc_func_idx));
        func.instruction(&Instruction::LocalSet(t4)); // dst_ptr

        // ── Step 8: write length and capacity headers ──
        func.instruction(&Instruction::LocalGet(t4));
        func.instruction(&Instruction::LocalGet(t3));
        func.instruction(&Instruction::I32Store(MemArg {
            offset: 0,
            align: 2,
            memory_index: 0,
        }));

        func.instruction(&Instruction::LocalGet(t4));
        func.instruction(&Instruction::LocalGet(t3));
        func.instruction(&Instruction::I32Store(MemArg {
            offset: 4,
            align: 2,
            memory_index: 0,
        }));

        // ── Step 9: copy loop — repeat src_len elements n times ──
        // i = 0
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::LocalSet(t6));

        // block $break
        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty));
        // loop $continue
        func.instruction(&Instruction::Loop(wasm_encoder::BlockType::Empty));

        // if i >= n: br $break (depth 1)
        func.instruction(&Instruction::LocalGet(t6));
        func.instruction(&Instruction::LocalGet(t1));
        func.instruction(&Instruction::I32GeS);
        func.instruction(&Instruction::BrIf(1));

        // memory.copy(dst_ptr + 8 + i * copy_byte_count, src_ptr + 8, copy_byte_count)
        // WASM memory.copy operand order on stack: dst, src, size
        func.instruction(&Instruction::LocalGet(t4)); // dst_ptr
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalGet(t6)); // i
        func.instruction(&Instruction::LocalGet(t5)); // copy_byte_count
        func.instruction(&Instruction::I32Mul);
        func.instruction(&Instruction::I32Add); // dst_ptr + 8 + i*cbc

        func.instruction(&Instruction::LocalGet(t0)); // src_ptr
        func.instruction(&Instruction::I32Const(8));
        func.instruction(&Instruction::I32Add); // src_ptr + 8

        func.instruction(&Instruction::LocalGet(t5)); // copy_byte_count

        func.instruction(&Instruction::MemoryCopy {
            src_mem: 0,
            dst_mem: 0,
        });

        // i++
        func.instruction(&Instruction::LocalGet(t6));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalSet(t6));

        func.instruction(&Instruction::Br(0)); // br $continue
        func.instruction(&Instruction::End); // end loop
        func.instruction(&Instruction::End); // end block

        // ── Result: dst_ptr on stack ──
        func.instruction(&Instruction::LocalGet(t4));
    }

    fn emit_binop(
        &self,
        left: &Expr,
        op: BinOp,
        right: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let lt = self.expr_type(left, ctx);
        let rt = self.expr_type(right, ctx);
        // #515 r4: the operator table (a pair with no row is refused, never emitted).
        if !self.op_row_at_emit(OpSite::Binary(op), &lt, Some(&rt), func) {
            return;
        }

        // String concatenation: Ptr + Ptr
        if op == BinOp::Add && lt == WasmType::Ptr && rt == WasmType::Ptr {
            if ctx.str_kernel {
                let env = self.str_env();
                if let Some(v) = self.emit_str_concat(left, right, ctx, func) {
                    v.consume(&env, "value");
                }
                return;
            }
            return self.ice_str("str concatenation", func);
        }

        // List repetition: PtrList * Int  or  Int * PtrList  (B-033)
        // Must be checked before the generic Mul fallthrough which would emit
        // a wrong I32Mul on two i32-shaped values.
        if op == BinOp::Mul {
            if matches!(lt, WasmType::PtrList(_)) && (rt == WasmType::I64 || rt == WasmType::I32) {
                self.emit_list_repeat(left, right, &lt, ctx, func);
                return;
            }
            if matches!(rt, WasmType::PtrList(_)) && (lt == WasmType::I64 || lt == WasmType::I32) {
                self.emit_list_repeat(right, left, &rt, ctx, func);
                return;
            }
        }

        // #493b Mb1a (requirements §3 D6): an operand of an element repr (`Np(d)` / `NpAgree(k)`)
        // is an ELEMENT cell (`numrepr_np`), decided on the operand REPRS, never on the compute
        // types (the compute type of `Np(uint8)` is i64, which would mis-key the scalar table).
        let span = left.span.merge(right.span);
        if self.emit_np_binop(op, left, right, span, ctx, func) {
            return;
        }
        // #493a A3 (A-M3b, plan 4.1): a function's scalar operator is ONE table cell
        // (`crate::numrepr_table`): the result repr, the exact lowering, its guards and channels
        // (C.1–C.17, C.19, C.23). `and`/`or` with a container operand keep the truthiness arm;
        // container comparisons keep their arms (`emit_comparison_op`). Nothing else reaches a
        // v0.2.9 lowering: the frozen arm that did is deleted (#493b Mb1a).
        if self.emit_a3_binop(op, left, right, &lt, &rt, span, ctx, func) {
            return;
        }
        // #515 r4 control (`OP_TABLE_EMIT_OFF`): the operator primitives below answer.
        if op_table_emit_off() && !matches!(op, BinOp::And | BinOp::Or) {
            return self.emit_binop_primitive_control(left, op, right, &lt, &rt, ctx, func);
        }
        match op {
            BinOp::And | BinOp::Or => self.emit_logic(op, left, right, &lt, &rt, ctx, func),
            BinOp::Eq | BinOp::NotEq | BinOp::Lt | BinOp::LtEq | BinOp::Gt | BinOp::GtEq => {
                self.emit_comparison_op(left, op, right, ctx, func)
            }
            _ => self.refuse_at_emit(
                format!(
                    "[A3] the operator `{}` over ({lt:?}, {rt:?}) has no table cell; function \
                     stays on the CPython/JS path",
                    crate::opcells::op_symbol(OpSite::Binary(op))
                ),
                func,
            ),
        }
    }

    /// #515 r4 control path (`OP_TABLE_EMIT_OFF` only): a non-frozen operator with no table cell
    /// reaches the v0.2.9 operator PRIMITIVES (their refuse arms), exactly as before the table.
    #[allow(clippy::too_many_arguments)]
    fn emit_binop_primitive_control(
        &self,
        left: &Expr,
        op: BinOp,
        right: &Expr,
        lt: &WasmType,
        rt: &WasmType,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        if matches!(
            op,
            BinOp::Eq | BinOp::NotEq | BinOp::Lt | BinOp::LtEq | BinOp::Gt | BinOp::GtEq
        ) {
            return self.emit_comparison_op(left, op, right, ctx, func);
        }
        let op_type = base_promote_legacy(lt, rt);
        self.emit_expr(left, ctx, func);
        if *lt != op_type {
            self.emit_convert(lt, &op_type, func);
        }
        self.emit_expr(right, ctx, func);
        if *rt != op_type {
            self.emit_convert(rt, &op_type, func);
        }
        self.emit_num_op_on_stack(op, &op_type, ctx, func);
    }

    fn emit_comparison_op(
        &self,
        left: &Expr,
        op: BinOp,
        right: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let lt = self.expr_type(left, ctx);
        let rt = self.expr_type(right, ctx);
        // #515 r4: the operator table (every chained-compare link comes through here).
        if !self.op_row_at_emit(OpSite::Binary(op), &lt, Some(&rt), func) {
            return;
        }

        // String equality: Ptr == Ptr or Ptr != Ptr
        if lt == WasmType::Ptr && rt == WasmType::Ptr && (op == BinOp::Eq || op == BinOp::NotEq) {
            if ctx.str_kernel {
                return self.emit_str_eq(left, right, op == BinOp::NotEq, ctx, func);
            }
            return self.ice_str("str equality", func);
        }

        // #487: list vs list compares CONTENTS (element-wise, then length),
        // never the linear-memory handles.
        if let (WasmType::PtrList(ea), WasmType::PtrList(eb)) = (&lt, &rt) {
            self.emit_list_compare(left, right, op, ea, eb, ctx, func);
            return;
        }

        // #493b Mb1a (requirements §3 D4 / D6 "Comparison cells"): an element operand is a NumPy
        // comparison cell (`numrepr_np`), decided on the operand reprs.
        let span = left.span.merge(right.span);
        if self.emit_np_binop(op, left, right, span, ctx, func) {
            return;
        }
        // #493a A3 (A-M3b; M3 C.1/C.2, #520 W14): a scalar compare is ONE table cell:
        // Int/Float is EXACT (CPython's `float_richcompare`), never `f64(int)` then the f64
        // compare (`2**53+1 == 2.0**53` is False); a Bool operand converts exactly.
        if self.emit_a3_binop(op, left, right, &lt, &rt, span, ctx, func) {
            return;
        }
        if !op_table_emit_off() {
            return self.refuse_at_emit(
                format!(
                    "[A3] the comparison of ({lt:?}, {rt:?}) has no table cell; function stays \
                     on the CPython/JS path"
                ),
                func,
            );
        }

        // #515 r4 control path (`OP_TABLE_EMIT_OFF` only): the v0.2.9 compare primitive.
        let cmp_type = base_promote_legacy(&lt, &rt);

        self.emit_expr(left, ctx, func);
        if lt != cmp_type {
            self.emit_convert(&lt, &cmp_type, func);
        }
        self.emit_expr(right, ctx, func);
        if rt != cmp_type {
            self.emit_convert(&rt, &cmp_type, func);
        }
        self.emit_cmp_instr(op, &cmp_type, func);
    }

    /// #493a A3 (M3, C.1): the exact comparison of an i64 `a` with an f64 `x` (both on the stack,
    /// `[a, x]` when `int_left`, else `[x, a]`), leaving the i32 result of `op` in source order.
    /// It computes CPython's order of `a` vs `x`: NaN is unordered; `x >= 2^63` is above every
    /// i64 and `x < -2^63` below; otherwise `t = trunc(x)` is an exact i64 and `a` vs `x` is
    /// `a` vs `t`, then the sign of the exact fraction `x - t` breaks a tie.
    fn emit_mixed_int_float_cmp(
        &self,
        op: BinOp,
        int_left: bool,
        ctx: &FuncContext,
        func: &mut Function,
    ) {
        use wasm_encoder::BlockType::Result;
        let (a, t) = (ctx.ck_i64[0], ctx.ck_i64[1]);
        let (x, fr) = (ctx.ck_f64[0], ctx.ck_f64[1]);
        if int_left {
            func.instruction(&Instruction::LocalSet(x));
            func.instruction(&Instruction::LocalSet(a));
        } else {
            func.instruction(&Instruction::LocalSet(a));
            func.instruction(&Instruction::LocalSet(x));
        }
        let i32r = Result(ValType::I32);
        // ord = -1 (a < x), 0, 1 (a > x), 2 (unordered)
        for ins in [
            Instruction::LocalGet(x),
            Instruction::LocalGet(x),
            Instruction::F64Ne,
            Instruction::If(i32r),
            Instruction::I32Const(2),
            Instruction::Else,
            Instruction::LocalGet(x),
            Instruction::F64Const(9_223_372_036_854_775_808.0),
            Instruction::F64Ge,
            Instruction::If(i32r),
            Instruction::I32Const(-1),
            Instruction::Else,
            Instruction::LocalGet(x),
            Instruction::F64Const(-9_223_372_036_854_775_808.0),
            Instruction::F64Lt,
            Instruction::If(i32r),
            Instruction::I32Const(1),
            Instruction::Else,
            Instruction::LocalGet(x),
            Instruction::I64TruncF64S,
            Instruction::LocalSet(t),
            Instruction::LocalGet(a),
            Instruction::LocalGet(t),
            Instruction::I64LtS,
            Instruction::If(i32r),
            Instruction::I32Const(-1),
            Instruction::Else,
            Instruction::LocalGet(a),
            Instruction::LocalGet(t),
            Instruction::I64GtS,
            Instruction::If(i32r),
            Instruction::I32Const(1),
            Instruction::Else,
            Instruction::LocalGet(x),
            Instruction::LocalGet(t),
            Instruction::F64ConvertI64S,
            Instruction::F64Sub,
            Instruction::LocalTee(fr),
            Instruction::F64Const(0.0),
            Instruction::F64Gt,
            Instruction::If(i32r),
            Instruction::I32Const(-1),
            Instruction::Else,
            Instruction::LocalGet(fr),
            Instruction::F64Const(0.0),
            Instruction::F64Lt,
            Instruction::End,
            Instruction::End,
            Instruction::End,
            Instruction::End,
            Instruction::End,
            Instruction::End,
        ] {
            func.instruction(&ins);
        }
        // `a op x` in source order; with the float on the left the order is mirrored.
        let op = if int_left {
            op
        } else {
            match op {
                BinOp::Lt => BinOp::Gt,
                BinOp::LtEq => BinOp::GtEq,
                BinOp::Gt => BinOp::Lt,
                BinOp::GtEq => BinOp::LtEq,
                o => o,
            }
        };
        // ord -> bool (unordered = 2 is false for every op but `!=`)
        let tail: &[Instruction] = match op {
            BinOp::Eq => &[Instruction::I32Eqz],
            BinOp::NotEq => &[Instruction::I32Const(0), Instruction::I32Ne],
            BinOp::Lt => &[Instruction::I32Const(-1), Instruction::I32Eq],
            BinOp::LtEq => &[
                Instruction::I32Const(1),
                Instruction::I32Add,
                Instruction::I32Const(1),
                Instruction::I32LeU,
            ],
            BinOp::Gt => &[Instruction::I32Const(1), Instruction::I32Eq],
            _ => &[Instruction::I32Const(1), Instruction::I32LeU],
        };
        for ins in tail {
            func.instruction(ins);
        }
    }

    /// #493a M3 (C.9; review B2): the cell of a NON-frozen `math.floor` / `math.ceil` call,
    /// keyed on the argument's repr. CPython's `math.floor(int)` is `int.__floor__`, the
    /// identity (an f64 route double-rounds past 2^53); a bool is its int; a float goes
    /// through the host floor/ceil and then the `int(float)` cell; anything else is Refuse.
    fn floor_ceil_cell(&self, arg: &Expr, ctx: &FuncContext) -> FloorCeilCell {
        let repr = self.repr_of(arg, &numrepr::CtxEnv { ctx });
        let cell = match (repr, self.expr_type(arg, ctx)) {
            (NumRepr::Int, WasmType::I64) => FloorCeilCell::Identity,
            (NumRepr::Bool, WasmType::I32) => FloorCeilCell::BoolExtend,
            (NumRepr::Float, WasmType::F64) => FloorCeilCell::FloatHost,
            _ => FloorCeilCell::Refuse,
        };
        match cell {
            // B2 mutant: the pre-fix f64 route for an Int / Bool argument.
            FloorCeilCell::Identity | FloorCeilCell::BoolExtend if floor_ceil_f64_route() => {
                FloorCeilCell::FloatHost
            }
            c => c,
        }
    }

    /// The canonical `math` function a call's callee names, for both spellings (`math.f`
    /// and a `from math import f [as g]` name that no user def / local shadows).
    fn math_callee(&self, callee: &Expr, ctx: &FuncContext) -> Option<String> {
        match &callee.kind {
            ExprKind::Name(name) => {
                let user_shadow =
                    self.user_def_names.contains(name.as_str()) || ctx.get_local(name).is_some();
                (!user_shadow)
                    .then(|| self.math_aliases.get(name).cloned())
                    .flatten()
            }
            ExprKind::Attribute { value, attr, .. } => {
                matches!(&value.kind, ExprKind::Name(m) if m == "math").then(|| attr.clone())
            }
            _ => None,
        }
        .filter(|c| math_function_arity(c).is_some())
    }

    /// #534: the instruction a math call lowers to: the frozen host import (the frozen arm deleted by #493b Mb1a), a native
    /// instruction, or the CORE-MATH placeholder (the ONE index authority later remaps it).
    fn math_call_instruction(&self, canonical: &str) -> Instruction<'static> {
        self.try_math_call_instruction(canonical).unwrap_or_else(|| {
            panic!("math callee not registered (crm placeholder or frozen host import): {canonical}")
        })
    }

    /// #534 / #493a A-M3b: the ONE lowering authority of a math call, `None` when its callee index
    /// is not registered (an engine module registers none: R-A3-1). `math_call_instruction` is the
    /// panicking form; the A3 cells (`numrepr_cells::emit_math_host`) use this one so an engine
    /// kernel REFUSES instead (spine M3), and no A3 cell has an import lookup of its own.
    pub(crate) fn try_math_call_instruction(
        &self,
        canonical: &str,
    ) -> Option<Instruction<'static>> {
        Some(match math_lowering(canonical) {
            Some(MathLowering::Native(n)) => n.instruction(),
            Some(MathLowering::Crm)
                if !crm_host_import_fault() && !numrepr_np::mutant_element_math_host_import() =>
            {
                Instruction::Call(*self.import_indices.get(&crm_key(canonical))?)
            }
            _ => Instruction::Call(*self.import_indices.get(canonical)?),
        })
    }

    /// Engine modules: does the module lower a float `**` or a `math.pow`? Asked of a PROBE emission (the same
    /// emitter configuration without the `pow` placeholder): every site that would call `pow` records itself.
    /// The probe's bytes and refusals are discarded.
    fn engine_needs_pow(&self, module: &Module, analysis: &WasmAnalysis) -> bool {
        #[cfg(feature = "test-faults")]
        if crate::test_faults::active().as_deref() == Some("engine_pow_probe_off") {
            return false; // the paired control: no float `**` site is ever seen
        }
        let mut probe = WasmEmitter::with_engine(self.engine.clone());
        probe.engine_pow_probe = true;
        let _ = probe.emit_module(module, analysis);
        probe.engine_pow_seen.get()
    }

    /// A `pow` call site in a module without the `pow` placeholder (an engine module: the two operands are on
    /// the stack). In the probe pass it records the need and leaves a float on the stack; anywhere else the
    /// function is refused (the probe decided the module has no such site, so this is a backstop).
    pub(super) fn engine_pow_missing(&self, func: &mut Function) {
        if self.engine_pow_probe {
            self.engine_pow_seen.set(true);
            func.instruction(&Instruction::F64Mul);
            return;
        }
        assert!(
            self.engine.is_some(),
            "math callee not registered (crm placeholder): pow"
        );
        self.refuse_at_emit(
            format!(
                "{} a float `**` / `math.pow` reached the lowering without the in-module `pow` routine; \
                 refused on the engine path",
                crate::engine::OP_TAG
            ),
            func,
        );
    }

    /// #493a M3 (review B2): the ONE lowering of a `math` function call, for BOTH spellings
    /// (`math.f(x)` and a bare `from math import f` name). Every argument is coerced to f64
    /// for the host import, EXCEPT a non-frozen `floor` / `ceil`, whose cell is chosen by
    /// the argument repr (`floor_ceil_cell`): Int is the identity, Bool zero-extends, Float
    /// is the host call then the `int(float)` cell (channel O / E), anything else was
    /// refused by the typed check (`unreachable` here is the backstop). A frozen function
    /// keeps the v0.2.9 f64 lowering (the frozen arm deleted by #493b Mb1a).
    fn emit_math_call(
        &self,
        canonical: &str,
        arity: u32,
        args: &[Expr],
        span: Span,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        // #493b Mb1a (D7 / D.10): `math.f(Np(d))` is an element cell on the widened value (the
        // transcendentals are `crm-pending` refusals until #534 C4).
        if self.emit_np_math_call(canonical, args, span, ctx, func) {
            return;
        }
        let int_cell = matches!(canonical, "floor" | "ceil");
        // #493a A3 (A-M3b, C.10 / C.23): a `math.*` call is its table cell (the D5b guards, the
        // D5p sequence of `math.pow`), around the current host value source. A non-scalar
        // argument (the typed check refused the function) falls through: the conversion below
        // refuses it by its own arm (never a host call on a pointer).
        if !int_cell && self.emit_a3_math_call(canonical, args, span, ctx, func) {
            return;
        }
        if int_cell {
            if let Some(tok) = crate::numrepr_table::math_token(canonical) {
                let reprs: Option<Vec<Sc>> = args
                    .iter()
                    .map(|a| Sc::of_wasm(&self.expr_type(a, ctx)))
                    .collect();
                if let Some(c) = reprs.and_then(|r| crate::numrepr_table::lookup(tok, &r)) {
                    self.trace_cell(c, span);
                }
            }
            if let Some(arg) = args.first() {
                match self.floor_ceil_cell(arg, ctx) {
                    FloorCeilCell::Identity => {
                        self.emit_expr(arg, ctx, func);
                        return;
                    }
                    FloorCeilCell::BoolExtend => {
                        self.emit_expr(arg, ctx, func);
                        func.instruction(&Instruction::I64ExtendI32U);
                        return;
                    }
                    FloorCeilCell::FloatHost => {}
                    FloorCeilCell::Refuse => {
                        func.instruction(&Instruction::Unreachable);
                        return;
                    }
                }
            }
        }
        for i in 0..arity as usize {
            if i < args.len() {
                let at = self.expr_type(&args[i], ctx);
                self.emit_expr(&args[i], ctx, func);
                if at != WasmType::F64 {
                    self.emit_convert(&at, &WasmType::F64, func);
                }
            }
        }
        emit_math_value_instruction(func, &self.math_call_instruction(canonical));
        // #493a A3 (M3, C.9; #516): CPython's floor/ceil of a float return an int.
        if int_cell {
            self.emit_float_to_int_cell(ctx, func);
        }
    }

    /// #493a A3 (M3, C.8/C.9): `int(x)` of an f64 on the stack (also `math.floor/ceil`, whose
    /// CPython result is an `int`), leaving the i64. NaN raises `ValueError`, ±inf raises
    /// `OverflowError` (channel E, D5); a finite value outside i64 takes channel O (`oI64`: CPython
    /// returns a big int, the twin is exact); otherwise truncation toward zero is exact.
    fn emit_float_to_int_cell(&self, ctx: &FuncContext, func: &mut Function) {
        if float_to_int_trunc_sat() {
            // S2 mutant: the v0.2.9 saturating truncation (no NaN / inf / range cells; the
            // test-only arm is the one non-frozen spelling of the instruction left).
            func.instruction(&Instruction::I64TruncSatF64S);
            return;
        }
        // #515 r4: the TOP-LEVEL owner (a lambda body's `cur_func` is `<lambda N>`, which the
        // D5c gate's function set never contains).
        self.raise_cell_sites
            .borrow_mut()
            .push((self.rejection_owner(), ctx.in_try()));
        let x = ctx.ck_f64[0];
        func.instruction(&Instruction::LocalSet(x));
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::F64Ne);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        self.emit_generated_raise(GenRaise::FloatNanToInt, ctx, func);
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::F64Abs);
        func.instruction(&Instruction::F64Const(f64::INFINITY));
        func.instruction(&Instruction::F64Eq);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        self.emit_generated_raise(GenRaise::FloatInfToInt, ctx, func);
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::F64Const(9_223_372_036_854_775_808.0));
        func.instruction(&Instruction::F64Ge);
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::F64Const(-9_223_372_036_854_775_808.0));
        func.instruction(&Instruction::F64Lt);
        func.instruction(&Instruction::I32Or);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::GlobalSet(self.ovf_global_idx));
        func.instruction(&Instruction::End);
        // In range (and not NaN): the exact truncation; otherwise a placeholder the raise / the
        // channel-O flag makes unobservable (never a saturated value, A-M3b deletes trunc_sat).
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::F64Const(-9_223_372_036_854_775_808.0));
        func.instruction(&Instruction::F64Ge);
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::F64Const(9_223_372_036_854_775_808.0));
        func.instruction(&Instruction::F64Lt);
        func.instruction(&Instruction::I32And);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Result(
            ValType::I64,
        )));
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::I64TruncF64S);
        func.instruction(&Instruction::Else);
        func.instruction(&Instruction::I64Const(0));
        func.instruction(&Instruction::End);
    }

    /// The comparison instruction for two values of `ty` on the stack.
    fn emit_cmp_instr(&self, op: BinOp, ty: &WasmType, func: &mut Function) {
        let ins = match ty {
            WasmType::I64 => match op {
                BinOp::Eq => Instruction::I64Eq,
                BinOp::NotEq => Instruction::I64Ne,
                BinOp::Lt => Instruction::I64LtS,
                BinOp::LtEq => Instruction::I64LeS,
                BinOp::Gt => Instruction::I64GtS,
                BinOp::GtEq => Instruction::I64GeS,
                _ => return self.refuse_prim(OpSite::Binary(op), ty, Some(ty), func),
            },
            WasmType::F64 => match op {
                BinOp::Eq => Instruction::F64Eq,
                BinOp::NotEq => Instruction::F64Ne,
                BinOp::Lt => Instruction::F64Lt,
                BinOp::LtEq => Instruction::F64Le,
                BinOp::Gt => Instruction::F64Gt,
                BinOp::GtEq => Instruction::F64Ge,
                _ => return self.refuse_prim(OpSite::Binary(op), ty, Some(ty), func),
            },
            // I32 (bool), Ptr (string), or any collection/closure ptr — all i32 at the
            // WASM level, so use signed i32 comparisons.
            _ => match op {
                BinOp::Eq => Instruction::I32Eq,
                BinOp::NotEq => Instruction::I32Ne,
                BinOp::Lt => Instruction::I32LtS,
                BinOp::LtEq => Instruction::I32LeS,
                BinOp::Gt => Instruction::I32GtS,
                BinOp::GtEq => Instruction::I32GeS,
                _ => return self.refuse_prim(OpSite::Binary(op), ty, Some(ty), func),
            },
        };
        func.instruction(&ins);
    }

    /// #487 (Cluster A): Python list comparison — CPython's sequence ordering
    /// (the language reference; the JS `pyEq` is the porting source for `==`,
    /// while the JS ordering arm is itself wrong on NaN, net finding J3): walk
    /// the common prefix and decide at the FIRST pair of elements that are not
    /// equal (`==` → false, `!=` → true, an order op → that op on the pair);
    /// if every common element is equal, the op is decided by the LENGTHS.
    /// Elements are compared numerically in the pair's join type (bool ⊂ int
    /// ⊂ float; `[True] == [1]`), so mixed element kinds work; NaN is unequal
    /// to everything, as for two distinct NaN objects in CPython. Both list
    /// operands are evaluated BEFORE any scratch is written (nesting-safe).
    ///
    ///   block $done (i32)
    ///     block $exit
    ///       loop
    ///         i >= len_a || i >= len_b  → br_if $exit
    ///         ea = a[i]; eb = b[i];  if ea != eb { <op ea eb>; br $done }
    ///         i += 1; br loop
    ///       end
    ///     end
    ///     <op len_a len_b>
    ///   end
    #[allow(clippy::too_many_arguments)] // codegen helper: each arg is a distinct lowering input
    fn emit_list_compare(
        &self,
        left: &Expr,
        right: &Expr,
        op: BinOp,
        ea_ty: &WasmType,
        eb_ty: &WasmType,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        // #493a A3 (A-M3b): the element compare is the `eq` cell of the element reprs (C.3: an
        // Int/Float pairing has no exact element lowering and was refused by the typed check;
        // it never reaches here).
        let cmp_ty = {
            match (Sc::of_wasm(ea_ty), Sc::of_wasm(eb_ty)) {
                (Some(a), Some(b)) => match crate::numrepr_table::lookup("eq", &[a, b]) {
                    Some(c) if c.lowering != crate::numrepr_table::Lowering::CmpMixed => {
                        self.trace_cell(c, left.span.merge(right.span));
                        c.operand_repr.map(Sc::wasm).unwrap_or(WasmType::I64)
                    }
                    _ => {
                        return self.refuse_at_emit(
                            "[A3 C.3] comparing a list of ints with a list of floats is not supported on \
                             the WASM fast path; function stays on the CPython/JS path"
                                .into(),
                            func,
                        )
                    }
                },
                _ => base_promote_legacy(ea_ty, eb_ty),
            }
        };
        let [pa, pb, la, lb, ix] = ctx.lc_i32;
        let (ta, tb) = ctx.lc_elem[val_kind(&cmp_ty)];
        let (esa, esb) = (ea_ty.size_bytes(), eb_ty.size_bytes());

        // Evaluate both operands first, then store (nesting-safe by construction).
        self.emit_expr(left, ctx, func);
        self.emit_expr(right, ctx, func);
        func.instruction(&Instruction::LocalSet(pb));
        func.instruction(&Instruction::LocalSet(pa));
        // CPython's per-element identity shortcut (`x is y or x == y`) lifted to
        // the whole list: the SAME list compares reflexively even through NaN
        // (`fs == fs` is True for `[nan]`; `fs < fs` is False). Opus r1/SF6.
        let reflexive = matches!(op, BinOp::Eq | BinOp::LtEq | BinOp::GtEq);
        func.instruction(&Instruction::LocalGet(pa));
        func.instruction(&Instruction::LocalGet(pb));
        func.instruction(&Instruction::I32Eq);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Result(
            ValType::I32,
        )));
        func.instruction(&Instruction::I32Const(if reflexive { 1 } else { 0 }));
        func.instruction(&Instruction::Else);
        for (p, l) in [(pa, la), (pb, lb)] {
            func.instruction(&Instruction::LocalGet(p));
            func.instruction(&Instruction::I32Load(MemArg {
                offset: 0,
                align: 2,
                memory_index: 0,
            }));
            func.instruction(&Instruction::LocalSet(l));
        }
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::LocalSet(ix));

        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Result(
            ValType::I32,
        ))); // $done
        func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty)); // $exit
        func.instruction(&Instruction::Loop(wasm_encoder::BlockType::Empty));
        // Exhausted either list → decide by lengths.
        func.instruction(&Instruction::LocalGet(ix));
        func.instruction(&Instruction::LocalGet(la));
        func.instruction(&Instruction::I32GeS);
        func.instruction(&Instruction::LocalGet(ix));
        func.instruction(&Instruction::LocalGet(lb));
        func.instruction(&Instruction::I32GeS);
        func.instruction(&Instruction::I32Or);
        func.instruction(&Instruction::BrIf(1)); // → $exit
                                                 // Load the pair into the join type.
        for (p, es, ety, t) in [(pa, esa, ea_ty, ta), (pb, esb, eb_ty, tb)] {
            func.instruction(&Instruction::LocalGet(p));
            func.instruction(&Instruction::I32Const(8));
            func.instruction(&Instruction::I32Add);
            func.instruction(&Instruction::LocalGet(ix));
            if es > 1 {
                func.instruction(&Instruction::I32Const(es as i32));
                func.instruction(&Instruction::I32Mul);
            }
            func.instruction(&Instruction::I32Add);
            self.emit_load_at_offset(ety, 0, func);
            self.emit_convert(ety, &cmp_ty, func);
            func.instruction(&Instruction::LocalSet(t));
        }
        // First unequal pair decides.
        func.instruction(&Instruction::LocalGet(ta));
        func.instruction(&Instruction::LocalGet(tb));
        self.emit_cmp_instr(BinOp::Eq, &cmp_ty, func);
        func.instruction(&Instruction::I32Eqz);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        match op {
            BinOp::Eq => {
                func.instruction(&Instruction::I32Const(0));
            }
            BinOp::NotEq => {
                func.instruction(&Instruction::I32Const(1));
            }
            _ => {
                func.instruction(&Instruction::LocalGet(ta));
                func.instruction(&Instruction::LocalGet(tb));
                self.emit_cmp_instr(op, &cmp_ty, func);
            }
        }
        func.instruction(&Instruction::Br(3)); // → $done (if=0, loop=1, $exit=2, $done=3)
        func.instruction(&Instruction::End); // if
        func.instruction(&Instruction::LocalGet(ix));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalSet(ix));
        func.instruction(&Instruction::Br(0)); // loop
        func.instruction(&Instruction::End); // loop
        func.instruction(&Instruction::End); // $exit
                                             // Common prefix equal: the lengths decide.
        func.instruction(&Instruction::LocalGet(la));
        func.instruction(&Instruction::LocalGet(lb));
        self.emit_cmp_instr(op, &WasmType::I32, func);
        func.instruction(&Instruction::End); // $done
        func.instruction(&Instruction::End); // identity if/else
    }

    fn emit_unaryop(
        &self,
        op: UnaryOp,
        operand: &Expr,
        span: Span,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let ot = self.expr_type(operand, ctx);
        // #515 r3/r4: the operator table. `-xs` / `+xs` / `~xs` of a container (integer arithmetic
        // on its heap POINTER) and `~x` of a float (the operand came back unchanged) have no row;
        // `not xs` (truthiness) has one for every operand class.
        if !self.op_row_at_emit(OpSite::Unary(op), &ot, None, func) {
            return;
        }

        // #493a A3 (A-M3b): a NON-frozen scalar unary operator is ONE table cell (C.12: `-b`,
        // `+b`, `~b` of a Bool are CPython ints). A container operand (`not xs`) keeps the
        // truthiness arm below.
        // #493b Mb1a (D.8): an element operand is an element cell (`-u8(5)` is 251).
        if self.emit_np_unaryop(op, operand, span, ctx, func) {
            return;
        }
        if self.emit_a3_unaryop(op, operand, &ot, span, ctx, func) {
            return;
        }

        match op {
            UnaryOp::Neg => {
                match ot {
                    WasmType::I64 => {
                        // Constant-fold negated literals (also the only way
                        // to represent -2^63 = i64::MIN exactly — the
                        // positive literal 2^63 itself is out of range).
                        if let ExprKind::IntLiteral(n) = &operand.kind {
                            func.instruction(&Instruction::I64Const((-*n) as i64));
                            return;
                        }
                        // #358: -i64::MIN overflows; flag it for the exact
                        // JS twin.
                        let a = ctx.ck_i64[0];
                        self.emit_expr(operand, ctx, func);
                        func.instruction(&Instruction::LocalTee(a));
                        func.instruction(&Instruction::I64Const(i64::MIN));
                        func.instruction(&Instruction::I64Eq);
                        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
                        self.emit_set_ovf(func);
                        func.instruction(&Instruction::End);
                        func.instruction(&Instruction::I64Const(0));
                        func.instruction(&Instruction::LocalGet(a));
                        func.instruction(&Instruction::I64Sub);
                    }
                    WasmType::F64 => {
                        self.emit_expr(operand, ctx, func);
                        emit_f64_neg(func);
                    }
                    // Any i32-shaped value (bool, ptr, list, tuple, dict, closure)
                    _ => {
                        func.instruction(&Instruction::I32Const(0));
                        self.emit_expr(operand, ctx, func);
                        func.instruction(&Instruction::I32Sub);
                    }
                }
            }
            UnaryOp::Pos => {
                // Positive is identity
                self.emit_expr(operand, ctx, func);
            }
            UnaryOp::Not => {
                // `not x` = `not bool(x)` — through the one truthiness
                // authority (a list operand is a length test, #487).
                self.emit_expr(operand, ctx, func);
                self.emit_truthiness(&ot, func);
                func.instruction(&Instruction::I32Eqz);
            }
            UnaryOp::BitNot => {
                match ot {
                    WasmType::I64 => {
                        self.emit_expr(operand, ctx, func);
                        func.instruction(&Instruction::I64Const(-1));
                        func.instruction(&Instruction::I64Xor);
                    }
                    // #515 r4: no lowering (CPython TypeError); the table refuses first.
                    WasmType::F64 => {
                        self.refuse_prim(OpSite::Unary(op), &ot, None, func);
                    }
                    _ => {
                        self.emit_expr(operand, ctx, func);
                        func.instruction(&Instruction::I32Const(-1));
                        func.instruction(&Instruction::I32Xor);
                    }
                }
            }
        }
    }

    /// #485 (Cluster A): `a and b` / `a or b` with Python semantics — the
    /// RIGHT operand is evaluated only when the left does not decide (short-
    /// circuit: `while j < n and xs[j] > 0` must not read `xs[n]`), and the
    /// expression yields the DECIDING OPERAND, not its truth value (`3 and 5`
    /// is `5`). This is the port of the JS backend's `pyAnd(a, () => b)`
    /// contract (#273): `a` is evaluated once into a scratch slot, its Python
    /// truthiness selects the arm, the untaken arm is never emitted-into.
    ///
    ///   and:  tee tmp; truth; if (T) { b } else { tmp }
    ///   or:   tee tmp; truth; if (T) { tmp } else { b }
    ///
    /// `T` = `logic_join(lt, rt)` (value mode). With no join (list vs scalar)
    /// the expression lowers to its truth value (i32) — still short-circuited.
    #[allow(clippy::too_many_arguments)] // codegen helper: each arg is a distinct lowering input
    fn emit_logic(
        &self,
        op: BinOp,
        left: &Expr,
        right: &Expr,
        lt: &WasmType,
        rt: &WasmType,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let is_and = op == BinOp::And;
        // #493a A2 (B.3): value mode only for EQUAL operand types (the operands pass through
        // unchanged); distinct types are `Mixed`, admitted only as a truth test (below).
        match logic_join(lt, rt) {
            Some(t) => {
                let tmp = ctx.lg_tmp[val_kind(&t)];
                self.emit_expr(left, ctx, func);
                func.instruction(&Instruction::LocalTee(tmp));
                self.emit_truthiness(&t, func);
                func.instruction(&Instruction::If(wasm_encoder::BlockType::Result(
                    t.to_val_type(),
                )));
                if is_and {
                    self.emit_expr(right, ctx, func);
                    func.instruction(&Instruction::Else);
                    func.instruction(&Instruction::LocalGet(tmp));
                } else {
                    func.instruction(&Instruction::LocalGet(tmp));
                    func.instruction(&Instruction::Else);
                    self.emit_expr(right, ctx, func);
                }
                func.instruction(&Instruction::End);
            }
            None => {
                // Truth mode (no representable join): i32 result, lazy right.
                let tmp = ctx.lg_tmp[0];
                self.emit_condition(left, ctx, func);
                func.instruction(&Instruction::LocalTee(tmp));
                func.instruction(&Instruction::If(wasm_encoder::BlockType::Result(
                    ValType::I32,
                )));
                if is_and {
                    self.emit_condition(right, ctx, func);
                    func.instruction(&Instruction::Else);
                    func.instruction(&Instruction::LocalGet(tmp));
                } else {
                    func.instruction(&Instruction::LocalGet(tmp));
                    func.instruction(&Instruction::Else);
                    self.emit_condition(right, ctx, func);
                }
                func.instruction(&Instruction::End);
            }
        }
    }

    /// #493b r2 (codex B2): a value's type with its repr, the only input a chain slot takes.
    fn expr_tagged(&self, e: &Expr, ctx: &FuncContext) -> Tagged {
        Tagged {
            ty: self.expr_type(e, ctx),
            repr: self.repr_of(e, &CtxEnv { ctx }),
        }
    }

    /// Chained comparison `a < b < c …` with Python semantics (the JS
    /// backend's `emit_comparison_chain` contract): every operand is evaluated
    /// AT MOST ONCE, left to right, and the chain short-circuits — `c` is not
    /// evaluated when `a < b` is false (`i < n < xs[i]` must not read `xs[i]`
    /// once `i < n` fails). A link whose right operand is non-trivial captures
    /// BOTH operands into the chain slots (both are evaluated before either is
    /// stored, so an operand containing a chain cannot clobber them), then
    /// compares the captures; the captured right operand is the next link's
    /// left. Trivial operands (names / literals) are re-emitted, as in JS.
    fn emit_compare(
        &self,
        left: &Expr,
        comparisons: &[(BinOp, Expr)],
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let (op, right) = &comparisons[0];
        if comparisons.len() == 1 {
            self.emit_comparison_op(left, *op, right, ctx, func);
            return;
        }
        let (l_expr, r_expr) = if chain_operand_trivial(right) {
            (left.clone(), right.clone())
        } else {
            // #493b r2 (codex B2): the captures carry type AND repr (`Tagged`), so the next link
            // reads the captured `a[0]` as the element it is
            let lt = self.expr_tagged(left, ctx);
            let rt = self.expr_tagged(right, ctx);
            self.emit_expr(left, ctx, func);
            self.emit_expr(right, ctx, func);
            let r_name = ctx.chain_slot("r", &rt);
            let l_name = ctx.chain_slot("l", &lt);
            let (r_idx, _) = ctx.get_local(&r_name).expect("chain slot");
            let (l_idx, _) = ctx.get_local(&l_name).expect("chain slot");
            func.instruction(&Instruction::LocalSet(r_idx));
            func.instruction(&Instruction::LocalSet(l_idx));
            (
                Expr::new(ExprKind::Name(l_name), left.span),
                Expr::new(ExprKind::Name(r_name), right.span),
            )
        };
        self.emit_comparison_op(&l_expr, *op, &r_expr, ctx, func);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Result(
            ValType::I32,
        )));
        self.emit_compare(&r_expr, &comparisons[1..], ctx, func);
        func.instruction(&Instruction::Else);
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::End);
    }

    fn emit_call(&self, callee: &Expr, args: &[Expr], ctx: &mut FuncContext, func: &mut Function) {
        // #493a A-M3b: the call node's span (the `--emit-numrepr-trace` key: its start is the
        // callee's, as CPython's `ast.Call`).
        let call_span = args
            .last()
            .map_or(callee.span, |a| callee.span.merge(a.span));
        // An engine-only call (`engine_check.rs`): the engine operation table admitted it.
        if let Some(call) = self.engine_call_of(callee, &|n| ctx.get_local(n).is_some()) {
            return self.emit_engine_call(call, args, ctx, func);
        }
        if let ExprKind::Name(name) = &callee.kind {
            // #491 / #420 name-binding soundness: a user `def` SHADOWS the builtin of
            // the same name (CPython semantics), so a user-defined binding
            // (`func_indices`) MUST be resolved BEFORE the builtin lowering. Without
            // this guard, `def abs(x, y): ...` followed by `abs(a, b)` silently lowered
            // to the builtin `abs` — dropping the second arg and returning a SILENT
            // WRONG VALUE. Guarding every builtin arm with `!user_shadow` routes a
            // shadowed name to the `_` arm below, which is the single authority that
            // emits the direct user-function call. (A local closure that shadows a
            // builtin cannot reach here on the WASM backend: a lambda-binding function
            // is refused admission, so `func_indices` is the whole class here.)
            // Keyed on the FULL user-def set (not just eligible `func_indices`): a
            // user shadow must skip EVERY builtin arm AND the math-alias lookup below,
            // routing to the direct user-function call (the single authority).
            // #491 (S1): a function-LOCAL binding of the name (param / local) wins
            // over every builtin arm too — admission refuses the special-name case
            // (`local_shadow_call`), so this is defense in depth: a local closure
            // reaches the `call_indirect` arm below, a scalar local emits nothing
            // (invalid module, caught at build), never the builtin's value.
            let user_shadow =
                self.user_def_names.contains(name.as_str()) || ctx.get_local(name).is_some();
            match name.as_str() {
                // Livermore finding (2026-07-10): int()/float() numeric
                // conversions. int(f64) truncates toward zero (Python
                // semantics) via saturating trunc; float(i64) converts.
                // Already-target-typed args are a no-op.
                "int" if !user_shadow => {
                    assert!(!args.is_empty());
                    let arg = &args[0];
                    let at = self.expr_type(arg, ctx);
                    // #493b Mb1a (D.10): `int(Np(d))` is an element cell, decided on the repr.
                    if self.emit_np_builtin1("int", arg, call_span, ctx, func) {
                        return;
                    }
                    // #493a A3 (A-M3b): `int(x)` is the table cell (C.8).
                    if self.emit_a3_builtin1("int", arg, &at, call_span, ctx, func) {
                        return;
                    }
                    self.emit_expr(arg, ctx, func);
                    match at {
                        // #493a A3 (M3, C.8; #516): the exact `int(float)` cell.
                        WasmType::F64 => {
                            self.emit_float_to_int_cell(ctx, func);
                        }
                        WasmType::I32 => {
                            func.instruction(&Instruction::I64ExtendI32S);
                        }
                        _ => {}
                    }
                }
                "float" if !user_shadow => {
                    assert!(!args.is_empty());
                    let arg = &args[0];
                    let at = self.expr_type(arg, ctx);
                    // #493b Mb1a (D.10): `float(Np(d))` is an element cell, decided on the repr.
                    if self.emit_np_builtin1("float", arg, call_span, ctx, func) {
                        return;
                    }
                    // #493a A3 (A-M3b): `float(x)` is the table cell (C.9b).
                    if self.emit_a3_builtin1("float", arg, &at, call_span, ctx, func) {
                        return;
                    }
                    self.emit_expr(arg, ctx, func);
                    match at {
                        WasmType::I64 => {
                            func.instruction(&Instruction::F64ConvertI64S);
                        }
                        WasmType::I32 => {
                            func.instruction(&Instruction::F64ConvertI32S);
                        }
                        _ => {}
                    }
                }
                "abs" if !user_shadow => {
                    assert!(!args.is_empty());
                    let arg = &args[0];
                    let at = self.expr_type(arg, ctx);
                    // #515 r3: `abs(xs)` was a select on the heap POINTER (CPython: TypeError).
                    if at.is_any_ptr() {
                        return self.refuse_at_emit("`abs` of a container value (a heap pointer) has no WASM lowering; the function stays on the CPython/JS path".into(), func);
                    }
                    // #493b Mb1a (D.8): `abs(Np(d))` is an element cell (wraps at the dtype).
                    if self.emit_np_builtin1("abs", arg, call_span, ctx, func) {
                        return;
                    }
                    // MUTANT (the pre-#515-r4 arm; #493b Mb1a re-pointed it ahead of the A3 cell,
                    // which owns `abs(Bool)` now that the frozen arm's i32 fallback is gone): the
                    // argument evaluated THREE times for the select (an effectful argument runs
                    // thrice). The shipped A3 / i64 / i32 arms below evaluate it exactly once.
                    if at == WasmType::I32 && abs_triple_eval() {
                        self.emit_expr(arg, ctx, func);
                        func.instruction(&Instruction::I64ExtendI32U);
                        func.instruction(&Instruction::I64Const(0));
                        self.emit_expr(arg, ctx, func);
                        func.instruction(&Instruction::I64ExtendI32U);
                        func.instruction(&Instruction::I64Sub);
                        self.emit_expr(arg, ctx, func);
                        func.instruction(&Instruction::I64ExtendI32U);
                        func.instruction(&Instruction::I64Const(0));
                        func.instruction(&Instruction::I64GeS);
                        func.instruction(&Instruction::Select);
                        return;
                    }
                    // #493a A3 (A-M3b): `abs(x)` is the table cell (C.13 / C.15).
                    if self.emit_a3_builtin1("abs", arg, &at, call_span, ctx, func) {
                        return;
                    }
                    self.emit_expr(arg, ctx, func);
                    match at {
                        WasmType::F64 => {
                            emit_f64_abs(func);
                        }
                        WasmType::I64 => {
                            // abs for i64 via a scratch local (single eval).
                            // #358: abs(i64::MIN) is not representable — flag
                            // it for the exact JS twin.
                            let a = ctx.ck_i64[0];
                            func.instruction(&Instruction::LocalTee(a));
                            func.instruction(&Instruction::I64Const(i64::MIN));
                            func.instruction(&Instruction::I64Eq);
                            func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
                            self.emit_set_ovf(func);
                            func.instruction(&Instruction::End);
                            // select(x, -x, x >= 0): stack val1=x, val2=-x, c
                            func.instruction(&Instruction::LocalGet(a));
                            func.instruction(&Instruction::I64Const(0));
                            func.instruction(&Instruction::LocalGet(a));
                            func.instruction(&Instruction::I64Sub);
                            func.instruction(&Instruction::LocalGet(a));
                            func.instruction(&Instruction::I64Const(0));
                            func.instruction(&Instruction::I64GeS);
                            func.instruction(&Instruction::Select);
                        }
                        // #493a A3 (M3, C.13; W23): abs(Bool) is the CPython int 0/1 (the argument
                        // is on the stack ONCE, #515 r4 B2; the A3 cell above owns the shipped path).
                        WasmType::I32
                            if self.repr_of(arg, &CtxEnv { ctx: &*ctx }) == NumRepr::Bool =>
                        {
                            func.instruction(&Instruction::I64ExtendI32U);
                        }
                        // #515 r4 (B2): any other i32 (a pointer was refused above). The argument
                        // is on the stack ONCE; select(x, 0 - x, x >= 0) reads it back from a
                        // scratch slot (nothing is evaluated between set and get).
                        _ => {
                            let t = ctx.lg_tmp[0];
                            func.instruction(&Instruction::LocalTee(t));
                            func.instruction(&Instruction::I32Const(0));
                            func.instruction(&Instruction::LocalGet(t));
                            func.instruction(&Instruction::I32Sub);
                            func.instruction(&Instruction::LocalGet(t));
                            func.instruction(&Instruction::I32Const(0));
                            func.instruction(&Instruction::I32GeS);
                            func.instruction(&Instruction::Select);
                        }
                    }
                }
                // #515 r4 (B2 sibling): `min` / `max` evaluate each argument ONCE (the integer
                // arms re-emitted both for the select), and pick CPython's operand: `min(a, b)` is
                // `b if b < a else a`, `max(a, b)` is `b if b > a else a` (the first of equals;
                // a NaN operand never wins a comparison). `f64.min` / `f64.max` differed on NaN
                // and on the sign of a zero. Both operands convert to the pair's join type.
                // (HIR does not admit `min`/`max` today; this arm is reached with HIR bypassed.)
                "min" | "max" if !user_shadow && args.len() == 2 => {
                    let a_type = self.expr_type(&args[0], ctx);
                    let b_type = self.expr_type(&args[1], ctx);
                    let t = if a_type == WasmType::F64 || b_type == WasmType::F64 {
                        WasmType::F64
                    } else {
                        WasmType::I64
                    };
                    for (arg, at) in [(&args[0], &a_type), (&args[1], &b_type)] {
                        if at.is_any_ptr() {
                            return self.refuse_at_emit(
                                format!(
                                    "`{name}` of a container value has no WASM lowering; the function stays on the CPython/JS path"
                                ),
                                func,
                            );
                        }
                        self.emit_expr(arg, ctx, func);
                        if *at != t {
                            self.emit_convert(at, &t, func);
                        }
                    }
                    let (a, b) = if t == WasmType::F64 {
                        (ctx.ck_f64[0], ctx.ck_f64[1])
                    } else {
                        (ctx.ck_i64[0], ctx.ck_i64[1])
                    };
                    func.instruction(&Instruction::LocalSet(b));
                    func.instruction(&Instruction::LocalSet(a));
                    // select(b, a, b OP a)
                    func.instruction(&Instruction::LocalGet(b));
                    func.instruction(&Instruction::LocalGet(a));
                    func.instruction(&Instruction::LocalGet(b));
                    func.instruction(&Instruction::LocalGet(a));
                    func.instruction(&match (name.as_str(), t == WasmType::F64) {
                        ("min", true) => Instruction::F64Lt,
                        ("min", false) => Instruction::I64LtS,
                        (_, true) => Instruction::F64Gt,
                        (_, false) => Instruction::I64GtS,
                    });
                    func.instruction(&Instruction::Select);
                }
                // #493a A3 (A-M3b, D10; C.25): the BUILTIN `pow(a, b)` (a bare `pow` no
                // `from math import` binds) IS the `**` cell, in every repr form, with the `**`
                // error classes (ZeroDivisionError, not `math.pow`'s ValueError). #493b Mb1a
                // (D7 "Forms", D.27): with an `Np` operand it is the SAME element `**` cell as
                // `x ** y` (never `math.pow`); the 3-argument form is Refuse (`cpython-typeerror`).
                "pow" if !user_shadow && !self.math_aliases.contains_key("pow") => {
                    if args.len() != 2 {
                        return self.refuse_at_emit(
                            "[A3 C.25] the builtin `pow` is lowered only as the 2-argument `**` cell; \
                             the function stays on the CPython/JS path"
                                .into(),
                            func,
                        );
                    }
                    if self.emit_np_binop(BinOp::Pow, &args[0], &args[1], call_span, ctx, func) {
                        return;
                    }
                    let (lt, rt) = (self.expr_type(&args[0], ctx), self.expr_type(&args[1], ctx));
                    if !self.op_row_at_emit(OpSite::Binary(BinOp::Pow), &lt, Some(&rt), func) {
                        return;
                    }
                    if !self.emit_a3_binop(
                        BinOp::Pow,
                        &args[0],
                        &args[1],
                        &lt,
                        &rt,
                        call_span,
                        ctx,
                        func,
                    ) {
                        self.refuse_at_emit(
                            "[A3 C.25] the builtin `pow` of non-scalar arguments has no table cell; the function stays on the CPython/JS path"
                                .into(),
                            func,
                        );
                    }
                }
                "len" if !user_shadow => {
                    if !args.is_empty() {
                        let arg = &args[0];
                        let at = self.expr_type(arg, ctx);
                        match &at {
                            WasmType::Ptr | WasmType::OptStr if ctx.str_kernel => {
                                self.emit_str_len(arg, ctx, func);
                            }
                            WasmType::Ptr => {
                                self.ice_str("`len` of a str", func);
                            }
                            WasmType::PtrList(_) => {
                                // List len: i32.load at ptr (length prefix)
                                self.emit_expr(arg, ctx, func);
                                func.instruction(&Instruction::I32Load(MemArg {
                                    offset: 0,
                                    align: 2,
                                    memory_index: 0,
                                }));
                                func.instruction(&Instruction::I64ExtendI32S);
                            }
                            WasmType::PtrArray { .. } => {
                                // M2a-3 array len: shape0 is at header offset 8
                                // (dtype @0, ndim @4, shape0 @8), not offset 0.
                                self.emit_expr(arg, ctx, func);
                                func.instruction(&Instruction::I32Load(MemArg {
                                    offset: ARRAY_LEN_OFFSET as u64,
                                    align: 2,
                                    memory_index: 0,
                                }));
                                func.instruction(&Instruction::I64ExtendI32S);
                            }
                            WasmType::PtrTuple(elt_types) => {
                                // Tuple len: compile-time constant. #515 r3: the operand is
                                // still EVALUATED (CPython evaluates it; a raise in it must
                                // propagate), then its pointer dropped.
                                self.emit_expr(arg, ctx, func);
                                func.instruction(&Instruction::Drop);
                                func.instruction(&Instruction::I64Const(elt_types.len() as i64));
                            }
                            WasmType::PtrDict(_, _)
                                if self.import_indices.contains_key("__dict_len") =>
                            {
                                // Dict len via bridge import (Step 4 wiring).
                                self.emit_expr(arg, ctx, func);
                                func.instruction(&Instruction::Call(
                                    self.import_indices["__dict_len"],
                                ));
                                func.instruction(&Instruction::I64ExtendI32S);
                            }
                            // #515 r3: `len` of a scalar (`len(n)`, CPython TypeError) or of a
                            // dict without the bridge import was a placeholder 0.
                            other => {
                                self.refuse_at_emit(
                                    format!("`len` of a {other:?} value has no WASM lowering; the function stays on the CPython/JS path"),
                                    func,
                                );
                            }
                        }
                    } else {
                        self.refuse_at_emit(
                            "`len()` without an argument has no WASM lowering; the function stays on the CPython/JS path".into(),
                            func,
                        );
                    }
                }
                "range" if !user_shadow => {
                    // #515 r3: `range(...)` is lowered ONLY as a `for` iterable (`emit_for_range`,
                    // which never reaches here). As a value (`x = range(n)`, `len(range(n))`, a
                    // test, an operand) it pushed a placeholder 0 (`len(range(4))` gave 0).
                    self.refuse_at_emit(
                        "`range(...)` used as a value has no WASM lowering (only a `for` iterable does); the function stays on the CPython/JS path".into(),
                        func,
                    );
                }
                // Tier 6 HoF builtins. Each iterates a list and calls a
                // closure via `call_indirect`.
                "map" if !user_shadow => self.emit_map(args, ctx, func),
                "filter" if !user_shadow => self.emit_filter(args, ctx, func),
                "reduce" if !user_shadow => self.emit_reduce(args, ctx, func),
                "sorted" if !user_shadow => self.emit_sorted(args, ctx, func),
                _ => {
                    // Bare math call: `sqrt(x)` bound via `from math import sqrt`.
                    // Dispatch identically to the `math.sqrt(x)` attribute form —
                    // coerce each arg to f64 and call the registered import.
                    // #491: a user `def` of the same name SHADOWS the math alias
                    // (`from math import sqrt as abs` then `def abs(x, y): ...` must
                    // call the user fn, not sqrt) — so the alias lookup is guarded by
                    // `!user_shadow`, letting a shadowed name fall to the direct
                    // user-function call below (CPython precedence: later def wins).
                    if let Some(canonical) = (!user_shadow)
                        .then(|| self.math_aliases.get(name).cloned())
                        .flatten()
                    {
                        if let Some(arity) = math_function_arity(&canonical) {
                            self.emit_math_call(&canonical, arity, args, call_span, ctx, func);
                            return;
                        }
                    }
                    // Tier 6: if `name` is a local of closure type, indirect-call.
                    // Closure value is an i32 pointer to `[i32 func_idx][i32 env_ptr]`.
                    // Calling convention: push env_ptr, args..., func_idx; call_indirect.
                    if let Some((local_idx, WasmType::PtrClosure { params, ret })) =
                        ctx.get_local(name)
                    {
                        let sig = ClosureSig {
                            params: params.clone(),
                            ret: ret.as_ref().map(|b| (**b).clone()),
                        };
                        if let Some(&type_idx) = self.closure_type_indices.get(&sig) {
                            // Push env_ptr (closure[4]).
                            func.instruction(&Instruction::LocalGet(local_idx));
                            func.instruction(&Instruction::I32Load(MemArg {
                                offset: 4,
                                align: 2,
                                memory_index: 0,
                            }));
                            // Push args.
                            for arg in args {
                                self.emit_expr(arg, ctx, func);
                            }
                            // Push func_idx (closure[0]).
                            func.instruction(&Instruction::LocalGet(local_idx));
                            func.instruction(&Instruction::I32Load(MemArg {
                                offset: 0,
                                align: 2,
                                memory_index: 0,
                            }));
                            self.emit_user_call(
                                &Instruction::CallIndirect {
                                    type_index: type_idx,
                                    table_index: 0,
                                },
                                ctx,
                                func,
                            );
                            return;
                        }
                    }
                    // Call to user function (regular direct call).
                    if let Some(&idx) = self.func_indices.get(name.as_str()) {
                        // A.4 A4-R: a str argument takes the sealed lowering (`emit_user_args`)
                        let idx = self.str_call_target(name).unwrap_or(idx);
                        if self.emit_user_args(name, args, ctx, func).is_some() {
                            self.emit_user_call(&Instruction::Call(idx), ctx, func);
                        }
                    } else if !call_backstop_off() {
                        // #493a M3 (review B1, the ONE backstop): a name that resolves to NO
                        // function in this module (a user def that was refused, a bare math
                        // name with no `from math import` binding, any other unresolved
                        // callee) is never an empty call: an empty call in a void position is
                        // a VALID module that silently drops the callee's effects and raises.
                        // The function is REFUSED (the typed-admission drain moves it to the
                        // JS/CPython path) and the discarded emission traps (`unreachable`).
                        // The caller-demotion fixpoint (`codegen_wasm`'s `demote`) keeps
                        // admitted code from reaching here for a refused user def.
                        self.typed_rejections.borrow_mut().push((
                            self.rejection_owner(),
                            format!(
                                "[B1 backstop] calls `{name}`, which resolves to no function in \
                                 the WASM module; function stays on the CPython/JS path"
                            ),
                        ));
                        func.instruction(&Instruction::Unreachable);
                    }
                }
            }
        } else if let ExprKind::Attribute { value, attr, .. } = &callee.kind {
            // Handle math.X(...) calls
            if let ExprKind::Name(mod_name) = &value.kind {
                if mod_name == "math" {
                    if let Some(arity) = math_function_arity(attr.as_str()) {
                        self.emit_math_call(attr.as_str(), arity, args, call_span, ctx, func);
                        return;
                    }
                }
            }

            let val_type = self.expr_type(value, ctx);
            match &val_type {
                // A.4 D-A8: no str method is lowered at A4-R; one that reaches here was admitted without
                // a lowering: an internal compiler error naming the method (never a placeholder value).
                WasmType::Ptr if crate::str_view::str_fault("str_method_arm_restored") => {
                    // MUTANT (V-A4-17): the pre-#515 placeholder arm, a silent 0
                    func.instruction(&Instruction::I32Const(0));
                }
                WasmType::Ptr => self.ice_str(&format!("the str method `.{attr}()`"), func),
                // Tier 2: list methods.
                WasmType::PtrList(elem_ty) => {
                    let elem_size = elem_ty.size_bytes();
                    let elem = (**elem_ty).clone();
                    match attr.as_str() {
                        "append" => {
                            if args.len() != 1 {
                                return self.refuse_at_emit(
                                    "`list.append` without exactly one argument has no WASM lowering; the function stays on the CPython/JS path".into(),
                                    func,
                                );
                            }
                            // append(x): assumes capacity > length (no resize for v1).
                            //   addr = ptr + 8 + length * elem_size
                            //   *addr = x
                            //   length += 1
                            // We need ptr in a temp.
                            let ptr_temp = ctx.str_temps.first().copied().unwrap_or(0);
                            self.emit_expr(value, ctx, func);
                            func.instruction(&Instruction::LocalSet(ptr_temp));
                            // Compute address: ptr + 8 + length * elem_size
                            func.instruction(&Instruction::LocalGet(ptr_temp));
                            func.instruction(&Instruction::I32Const(8));
                            func.instruction(&Instruction::I32Add);
                            func.instruction(&Instruction::LocalGet(ptr_temp));
                            func.instruction(&Instruction::I32Load(MemArg {
                                offset: 0,
                                align: 2,
                                memory_index: 0,
                            }));
                            if elem_size > 1 {
                                func.instruction(&Instruction::I32Const(elem_size as i32));
                                func.instruction(&Instruction::I32Mul);
                            }
                            func.instruction(&Instruction::I32Add);
                            // Push value
                            self.emit_expr(&args[0], ctx, func);
                            let val_ty = self.expr_type(&args[0], ctx);
                            // #493a A2 (B.14): Identity-or-Refuse.
                            self.emit_bind(BindSite::AppendSlot, &val_ty, &elem, func);
                            // Store
                            match &elem {
                                WasmType::I64 => {
                                    func.instruction(&Instruction::I64Store(MemArg {
                                        offset: 0,
                                        align: 3,
                                        memory_index: 0,
                                    }));
                                }
                                WasmType::F64 => {
                                    func.instruction(&Instruction::F64Store(MemArg {
                                        offset: 0,
                                        align: 3,
                                        memory_index: 0,
                                    }));
                                }
                                _ => {
                                    func.instruction(&Instruction::I32Store(MemArg {
                                        offset: 0,
                                        align: 2,
                                        memory_index: 0,
                                    }));
                                }
                            }
                            // length += 1
                            func.instruction(&Instruction::LocalGet(ptr_temp));
                            func.instruction(&Instruction::LocalGet(ptr_temp));
                            func.instruction(&Instruction::I32Load(MemArg {
                                offset: 0,
                                align: 2,
                                memory_index: 0,
                            }));
                            func.instruction(&Instruction::I32Const(1));
                            func.instruction(&Instruction::I32Add);
                            func.instruction(&Instruction::I32Store(MemArg {
                                offset: 0,
                                align: 2,
                                memory_index: 0,
                            }));
                            // append returns None — push a sentinel (0) for stack
                            // balance even though Python's `lst.append(x)` is
                            // typically a stmt expression.
                            func.instruction(&Instruction::I32Const(0));
                        }
                        "pop" => {
                            // pop(): decrement length, return element at new end
                            let ptr_temp = ctx.str_temps.first().copied().unwrap_or(0);
                            self.emit_expr(value, ctx, func);
                            func.instruction(&Instruction::LocalSet(ptr_temp));
                            // new_len = length - 1
                            // Store new length back
                            func.instruction(&Instruction::LocalGet(ptr_temp));
                            func.instruction(&Instruction::LocalGet(ptr_temp));
                            func.instruction(&Instruction::I32Load(MemArg {
                                offset: 0,
                                align: 2,
                                memory_index: 0,
                            }));
                            func.instruction(&Instruction::I32Const(1));
                            func.instruction(&Instruction::I32Sub);
                            func.instruction(&Instruction::I32Store(MemArg {
                                offset: 0,
                                align: 2,
                                memory_index: 0,
                            }));
                            // Read element at new_len position
                            func.instruction(&Instruction::LocalGet(ptr_temp));
                            func.instruction(&Instruction::I32Const(8));
                            func.instruction(&Instruction::I32Add);
                            func.instruction(&Instruction::LocalGet(ptr_temp));
                            func.instruction(&Instruction::I32Load(MemArg {
                                offset: 0,
                                align: 2,
                                memory_index: 0,
                            }));
                            if elem_size > 1 {
                                func.instruction(&Instruction::I32Const(elem_size as i32));
                                func.instruction(&Instruction::I32Mul);
                            }
                            func.instruction(&Instruction::I32Add);
                            self.emit_load_at_offset(&elem, 0, func);
                        }
                        _ => self.refuse_at_emit(
                            format!("the list method `.{attr}()` has no WASM lowering; the function stays on the CPython/JS path"),
                            func,
                        ),
                    }
                }
                // Tier 4: dict methods (via bridge imports).
                WasmType::PtrDict(_, _) => {
                    let import_name = match attr.as_str() {
                        "get" => "__dict_get_str",
                        _ => "",
                    };
                    if !import_name.is_empty() {
                        if let Some(&idx) = self.import_indices.get(import_name) {
                            self.emit_expr(value, ctx, func);
                            for arg in args {
                                self.emit_expr(arg, ctx, func);
                            }
                            func.instruction(&Instruction::Call(idx));
                            return;
                        }
                    }
                    self.refuse_at_emit(
                        format!("the dict method `.{attr}()` has no WASM lowering; the function stays on the CPython/JS path"),
                        func,
                    );
                }
                // #515 r3: a method call on any other receiver was a placeholder 0.
                _ => self.refuse_at_emit(
                    format!("the method call `.{attr}()` on a {val_type:?} value has no WASM lowering; the function stays on the CPython/JS path"),
                    func,
                ),
            }
        } else {
            // #515 r3: a callee that is neither a name nor an attribute (`fs[0](x)`, `(f)(x)`)
            // emitted NOTHING (an empty call). Refused.
            self.refuse_at_emit(
                "a call whose callee is neither a name nor an attribute has no WASM lowering; the function stays on the CPython/JS path".into(),
                func,
            );
        }
    }

    fn emit_if_expr(
        &self,
        test: &Expr,
        body: &Expr,
        else_body: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let body_type = self.expr_type(body, ctx);
        let else_type = self.expr_type(else_body, ctx);
        // #493a A2 (B.2): the arms pass through unchanged, so a value-mode conditional has
        // EQUAL arm types (`Bool`/`Bool` is an i32 block from M1). Distinct numeric arms are
        // `Mixed`, admitted only in a truth test: each arm then lowers to its truth value (i32),
        // which is exact there. (Container arms are refused by the typed check.)
        let env = CtxEnv { ctx };
        let mixed = self.repr_of(body, &env).join(self.repr_of(else_body, &env)) == NumRepr::Mixed;
        let result_type = if mixed {
            WasmType::I32
        } else if body_type == else_type {
            body_type.clone()
        } else {
            // Distinct non-numeric arm types have no representation (the typed check refuses a
            // container-valued conditional first): never a numeric join (A-M3b).
            return self.refuse_at_emit(
                format!(
                    "[A2 bind:IfArm] a conditional expression with arms of type {body_type:?} and \
                     {else_type:?} has no WASM representation; function stays on the CPython/JS path"
                ),
                func,
            );
        };
        let block_type = wasm_encoder::BlockType::Result(result_type.to_val_type());

        self.emit_condition(test, ctx, func);
        func.instruction(&Instruction::If(block_type));
        if mixed {
            self.emit_condition(body, ctx, func);
            func.instruction(&Instruction::Else);
            self.emit_condition(else_body, ctx, func);
        } else {
            self.emit_expr(body, ctx, func);
            self.emit_bind(BindSite::IfArm, &body_type, &result_type, func);
            func.instruction(&Instruction::Else);
            self.emit_expr(else_body, ctx, func);
            self.emit_bind(BindSite::IfArm, &else_type, &result_type, func);
        }
        func.instruction(&Instruction::End);
    }

    // === Helpers ===

    /// Emit an expression and ensure the result is i32 (for use as a WASM condition).
    fn emit_condition(&self, expr: &Expr, ctx: &mut FuncContext, func: &mut Function) {
        let ty = self.expr_type(expr, ctx);
        // A.4 A4-O: the truth of a str kind, through the seal (a `str | None` is never a pointer test)
        if ctx.str_kernel && str_ops::is_str_kind(&ty) {
            let _ = self.emit_str_truth(expr, ctx, func);
            return;
        }
        self.emit_expr(expr, ctx, func);
        self.emit_truthiness(&ty, func);
    }

    /// THE truthiness authority (#487, Cluster A): turn the value of type `ty`
    /// on top of the stack into its Python `bool()` as an i32 — the one place
    /// every condition (`if` / `while` / `assert` / `IfExp` test / `not` /
    /// `and` / `or` / `-> bool` coercion) lowers through. Mirrors the shipped
    /// `pyBool` (Lean `pyBoolM`): numeric zero is false (NaN is TRUE: `NaN !=
    /// 0`), a list / str is true iff its length is non-zero (the `[len:i32]`
    /// header at offset 0 — previously a list handle was tested as a raw
    /// non-null pointer, i.e. always true, and a list param in `if` was
    /// constant). Other pointer kinds keep the non-null convention (they are
    /// not admitted to WASM).
    fn emit_truthiness(&self, ty: &WasmType, func: &mut Function) {
        match ty {
            WasmType::I64 => {
                func.instruction(&Instruction::I64Const(0));
                func.instruction(&Instruction::I64Ne);
            }
            WasmType::F64 => {
                func.instruction(&Instruction::F64Const(0.0));
                func.instruction(&Instruction::F64Ne);
            }
            WasmType::PtrList(_) => {
                func.instruction(&Instruction::I32Load(MemArg {
                    offset: 0,
                    align: 2,
                    memory_index: 0,
                }));
                func.instruction(&Instruction::I32Const(0));
                func.instruction(&Instruction::I32Ne);
            }
            // A.4: a str VIEW is truthy iff its byte length (`len @4`) is non-zero. (Truth of a
            // str is A4-O's admission; the layout read is correct by construction here.)
            WasmType::Ptr => {
                func.instruction(&Instruction::I32Load(MemArg {
                    offset: crate::str_view::VIEW_LEN,
                    align: 2,
                    memory_index: 0,
                }));
                func.instruction(&Instruction::I32Const(0));
                func.instruction(&Instruction::I32Ne);
            }
            // A.4 R-A4-7: the truth of a `str | None` needs the None cell (A4-O); never a pointer test.
            WasmType::OptStr => self.ice_str("the truth value of a `str | None`", func),
            // Statically shaped: a tuple is truthy iff it has elements.
            WasmType::PtrTuple(elts) => {
                func.instruction(&Instruction::Drop);
                func.instruction(&Instruction::I32Const(if elts.is_empty() { 0 } else { 1 }));
            }
            // A function object is always truthy.
            WasmType::PtrClosure { .. } => {
                func.instruction(&Instruction::Drop);
                func.instruction(&Instruction::I32Const(1));
            }
            // A dict handle: its JS-side size when the import is registered
            // (it is whenever a dict is built in the module); otherwise the
            // handle can only be tested non-null (dicts are not admitted).
            WasmType::PtrDict(_, _) => {
                if let Some(&idx) = self.import_indices.get("__dict_len") {
                    func.instruction(&Instruction::Call(idx));
                    func.instruction(&Instruction::I32Const(0));
                    func.instruction(&Instruction::I32Ne);
                } else {
                    // #515 r3: a non-null handle test is not `bool(d)` (an empty dict is
                    // falsy). Refused.
                    self.refuse_at_emit(
                        "the truth value of a dict without the dict bridge import has no WASM lowering; the function stays on the CPython/JS path".into(),
                        func,
                    );
                }
            }
            WasmType::I32 => {}
            // M2a-3: an array value is an i32 pointer into linear memory — its
            // truthiness is a non-null test, exactly like the other pointer
            // reps (`if arr:` is true for any admitted buffer, which always has
            // a non-zero base). `bool(len(arr))` is the Pythonic emptiness
            // check and lowers through the `len` path above. F32 never reaches
            // truthiness under option (b) (an f32 element promotes to f64 on
            // load, so a value on the compute stack is F64, never F32); handle
            // it as `f32 != 0` for totality rather than panicking.
            WasmType::PtrArray { .. } => {
                func.instruction(&Instruction::I32Const(0));
                func.instruction(&Instruction::I32Ne);
            }
            WasmType::F32 => {
                func.instruction(&Instruction::F32Const(0.0));
                func.instruction(&Instruction::F32Ne);
            }
        }
    }

    /// Infer the WASM type of an expression given the current function context.
    /// #493a A1: THE expression typer. A frozen function (A5) takes the quarantined BASE
    /// copy. Otherwise the ONE engine answers: `compute_type(repr_of(e))` for a numeric
    /// repr; at `NonNum` the BASE container arms answer; at `Mixed` (M0) the BASE compute
    /// type is kept and the site is recorded in the census (the M1 refusal list). With
    /// `numrepr_check` on, every answer is compared with the BASE typer (the M0 exit).
    fn expr_type(&self, expr: &Expr, ctx: &FuncContext) -> WasmType {
        // A.4 A4-R: the str / `str | None` conditional of a str kernel (the typed str checker's
        // kinds: two str arms are a str, a None arm makes it a `str | None`)
        // (A4-O: every str-owned form, the A4-R conditional included)
        if ctx.str_kernel {
            if let Some(t) = self.str_type_of(expr, ctx) {
                return t;
            }
            // A.4 A4-F: a formatting form is a str
            if self.is_format_expr(expr, ctx) {
                return WasmType::Ptr;
            }
        }
        let repr = self.repr_of(expr, &CtxEnv { ctx });
        let out = match compute_type(repr) {
            Some(t) => t,
            // M1 (A2/D1): a `Mixed` value is admitted only in a truth-test position, where it
            // lowers to its TRUTH value (i32); the typed check refuses it everywhere else.
            None if repr == NumRepr::Mixed => {
                self.record_mixed(expr);
                WasmType::I32
            }
            None => self.expr_type_legacy(expr, ctx),
        };
        if self.numrepr_check.get() && repr != NumRepr::Mixed && !self.m1_delta_subtree(expr, ctx) {
            let base = self.expr_type_legacy(expr, ctx);
            if base != out {
                self.numrepr_disagreements.borrow_mut().push(format!(
                    "{}: {} A1={:?} BASE={:?} @{:?}",
                    self.cur_func.borrow(),
                    expr_kind_name(expr),
                    out,
                    base,
                    expr.span
                ));
            }
        }
        out
    }

    /// #493a A1 (M0): record a `Mixed` site — the BASE compute type is kept here until
    /// M1's A2 refuses the binding. Keyed (function, form, span), deduplicated.
    fn record_mixed(&self, expr: &Expr) {
        self.numrepr_census.borrow_mut().insert(format!(
            "{}: {} @{:?}",
            self.cur_func.borrow(),
            expr_kind_name(expr),
            expr.span
        ));
    }

    /// #493a M0 (review B1): the pre-scan census (A1 != live BASE), the M1 pre-scan list.
    pub fn numrepr_prescan_census(&self) -> Vec<String> {
        self.numrepr_prescan_census
            .borrow()
            .iter()
            .cloned()
            .collect()
    }

    /// #493a A-M3b (plan 4.1b): the `--emit-numrepr-trace` rows of the last emit — `(top-level
    /// function, node span start, node span end, cell id)`, in emission order.
    pub fn numrepr_trace(&self) -> Vec<(String, usize, usize, String)> {
        self.numrepr_trace.borrow().clone()
    }

    /// #493a A1 (M0 exit): turn on the BASE-agreement check (`numrepr_agreement`).
    pub fn enable_numrepr_check(&mut self) {
        self.numrepr_check.set(true);
    }

    /// #493a A1 (M0 exit): (disagreements, census) recorded since the last emit.
    pub fn numrepr_report(&self) -> (Vec<String>, Vec<String>) {
        (
            self.numrepr_disagreements.borrow().clone(),
            self.numrepr_census.borrow().iter().cloned().collect(),
        )
    }

    /// The BASE `expr_type` (pre-#493a), kept as the `NonNum` / `Mixed` fallback of the
    /// live typer and as the reference of the M0 agreement check. Its recursion is pure
    /// BASE (`*_legacy`), so it is the BASE answer for the whole subtree. M1–M3 shrink it.
    fn expr_type_legacy(&self, expr: &Expr, ctx: &FuncContext) -> WasmType {
        // A.4 A4-F: a formatting form of a str kernel is a str (also as an operand of the BASE recursion)
        if ctx.str_kernel && self.is_format_expr(expr, ctx) {
            return WasmType::Ptr;
        }
        match &expr.kind {
            ExprKind::IntLiteral(_) => WasmType::I64,
            ExprKind::FloatLiteral(_) => WasmType::F64,
            ExprKind::BoolLiteral(_) => WasmType::I32,
            ExprKind::StringLiteral(_) => WasmType::Ptr,
            ExprKind::FString { .. } => WasmType::Ptr,
            // Step 2/3/4: collection literals are i32 pointers/handles.
            // The element types live in the WasmType variants for downstream
            // consumers; here we just return the structural type.
            ExprKind::Tuple(elts) => {
                let elt_types: Vec<WasmType> =
                    elts.iter().map(|e| self.expr_type_legacy(e, ctx)).collect();
                WasmType::PtrTuple(elt_types)
            }
            ExprKind::List(elts) => {
                let inner = if let Some(e) = elts.first() {
                    self.expr_type_legacy(e, ctx)
                } else {
                    WasmType::I64
                };
                WasmType::PtrList(Box::new(inner))
            }
            ExprKind::Dict { .. } => {
                WasmType::PtrDict(Box::new(WasmType::Ptr), Box::new(WasmType::I64))
            }
            ExprKind::Lambda { params, body } => {
                let wparams: Vec<(String, WasmType)> = params
                    .iter()
                    .map(|p| {
                        let ty = p
                            .annotation
                            .as_ref()
                            .map(|a| resolve_type(a))
                            .unwrap_or(Type::Int);
                        (p.name.clone(), to_wasm_type(&ty).unwrap_or(WasmType::I64))
                    })
                    .collect();
                let ret = Self::infer_lambda_return_type(body, &wparams);
                WasmType::PtrClosure {
                    params: wparams.into_iter().map(|(_, t)| t).collect(),
                    ret: ret.map(Box::new),
                }
            }
            ExprKind::ListComp { .. } => WasmType::PtrList(Box::new(WasmType::I64)),
            ExprKind::DictComp { .. } => {
                WasmType::PtrDict(Box::new(WasmType::Ptr), Box::new(WasmType::I64))
            }
            ExprKind::SetComp { .. } => WasmType::PtrList(Box::new(WasmType::I64)),
            ExprKind::Name(name) => {
                if let Some(cap) = ctx.captures.iter().find(|c| c.name == *name) {
                    return cap.ty.clone();
                }
                ctx.get_local(name)
                    .map(|(_, wt)| wt)
                    .unwrap_or(WasmType::I64)
            }
            ExprKind::BinOp { left, op, right } => {
                match op {
                    BinOp::Div => WasmType::F64,
                    // #358: int ** int is exact i64 (checked pow loop);
                    // any float operand keeps the f64 math.pow path.
                    BinOp::Pow => {
                        let lt = self.expr_type_legacy(left, ctx);
                        let rt = self.expr_type_legacy(right, ctx);
                        if lt == WasmType::F64 || rt == WasmType::F64 {
                            WasmType::F64
                        } else {
                            WasmType::I64
                        }
                    }
                    BinOp::Eq
                    | BinOp::NotEq
                    | BinOp::Lt
                    | BinOp::LtEq
                    | BinOp::Gt
                    | BinOp::GtEq => WasmType::I32,
                    // #485: the deciding operand's type (join), not a bool.
                    BinOp::And | BinOp::Or => {
                        let lt = self.expr_type_legacy(left, ctx);
                        let rt = self.expr_type_legacy(right, ctx);
                        logic_result_type(&lt, &rt)
                    }
                    BinOp::FloorDiv => {
                        let lt = self.expr_type_legacy(left, ctx);
                        let rt = self.expr_type_legacy(right, ctx);
                        if lt == WasmType::F64 || rt == WasmType::F64 {
                            WasmType::F64
                        } else {
                            WasmType::I64
                        }
                    }
                    BinOp::Mod => {
                        let lt = self.expr_type_legacy(left, ctx);
                        let rt = self.expr_type_legacy(right, ctx);
                        if lt == WasmType::F64 || rt == WasmType::F64 {
                            WasmType::F64
                        } else {
                            WasmType::I64
                        }
                    }
                    BinOp::Add => {
                        let lt = self.expr_type_legacy(left, ctx);
                        let rt = self.expr_type_legacy(right, ctx);
                        if lt == WasmType::Ptr || rt == WasmType::Ptr {
                            WasmType::Ptr
                        } else {
                            base_promote_legacy(&lt, &rt)
                        }
                    }
                    // List repetition: PtrList * Int or Int * PtrList → PtrList (B-033)
                    BinOp::Mul => {
                        let lt = self.expr_type_legacy(left, ctx);
                        let rt = self.expr_type_legacy(right, ctx);
                        if matches!(lt, WasmType::PtrList(_))
                            && (rt == WasmType::I64 || rt == WasmType::I32)
                        {
                            lt
                        } else if matches!(rt, WasmType::PtrList(_))
                            && (lt == WasmType::I64 || lt == WasmType::I32)
                        {
                            rt
                        } else {
                            base_promote_legacy(&lt, &rt)
                        }
                    }
                    _ => {
                        let lt = self.expr_type_legacy(left, ctx);
                        let rt = self.expr_type_legacy(right, ctx);
                        base_promote_legacy(&lt, &rt)
                    }
                }
            }
            ExprKind::UnaryOp { op, operand } => match op {
                UnaryOp::Not => WasmType::I32,
                UnaryOp::Neg | UnaryOp::Pos => self.expr_type_legacy(operand, ctx),
                UnaryOp::BitNot => {
                    let ot = self.expr_type_legacy(operand, ctx);
                    if ot == WasmType::F64 {
                        WasmType::F64
                    } else {
                        ot
                    }
                }
            },
            ExprKind::Compare { .. } => WasmType::I32,
            ExprKind::Call {
                func: callee, args, ..
            } => {
                if let ExprKind::Name(name) = &callee.kind {
                    // #491 name-binding soundness: a user `def` shadows the builtin (and
                    // any math-import alias), so a shadowed name's return type comes from
                    // the user function (the `_` arm), not the builtin's assumed type.
                    // Keyed on the FULL user-def set + a ctx local (mirrors emit_call).
                    let user_shadow = self.user_def_names.contains(name.as_str())
                        || ctx.get_local(name).is_some();
                    match name.as_str() {
                        // Livermore finding (2026-07-10): int()/float()
                        // numeric conversions (previously unhandled — the
                        // call emitted NOTHING, underflowing the operand
                        // stack; k13/k14 int-from-float indexing).
                        "int" if !user_shadow => WasmType::I64,
                        "float" if !user_shadow => WasmType::F64,
                        "abs" if !user_shadow => {
                            if !args.is_empty() {
                                self.expr_type_legacy(&args[0], ctx)
                            } else {
                                WasmType::I64
                            }
                        }
                        "len" if !user_shadow => WasmType::I64,
                        "min" | "max" if !user_shadow => {
                            if args.len() == 2 {
                                let a = self.expr_type_legacy(&args[0], ctx);
                                let b = self.expr_type_legacy(&args[1], ctx);
                                base_promote_legacy(&a, &b)
                            } else {
                                WasmType::I64
                            }
                        }
                        // Tier 6 HoF return-type inference.
                        "map" if !user_shadow => {
                            let elem = if let Some(fn_arg) = args.first() {
                                if let WasmType::PtrClosure { ret, .. } =
                                    self.expr_type_legacy(fn_arg, ctx)
                                {
                                    ret.map(|b| (*b).clone()).unwrap_or(WasmType::I64)
                                } else {
                                    WasmType::I64
                                }
                            } else {
                                WasmType::I64
                            };
                            WasmType::PtrList(Box::new(elem))
                        }
                        "filter" | "sorted" if !user_shadow => {
                            let lst_arg_idx = if name == "filter" { 1 } else { 0 };
                            let elem = if let Some(lst_arg) = args.get(lst_arg_idx) {
                                if let WasmType::PtrList(inner) =
                                    self.expr_type_legacy(lst_arg, ctx)
                                {
                                    (*inner).clone()
                                } else {
                                    WasmType::I64
                                }
                            } else {
                                WasmType::I64
                            };
                            WasmType::PtrList(Box::new(elem))
                        }
                        "reduce" if !user_shadow => {
                            if let Some(init) = args.get(2) {
                                self.expr_type_legacy(init, ctx)
                            } else {
                                WasmType::I64
                            }
                        }
                        _ => {
                            // Bare math call (`sqrt(...)` via `from math import`)
                            // always returns f64. #491: a user `def` shadows the math
                            // alias — consult the user function's return type FIRST for
                            // a user shadow, before the math-alias f64 assumption.
                            if !user_shadow && self.math_aliases.contains_key(name) {
                                WasmType::F64
                            } else if let Some(info) = self.func_info.get(name.as_str()) {
                                to_wasm_type(&info.return_type).unwrap_or(WasmType::I64)
                            } else {
                                WasmType::I64
                            }
                        }
                    }
                } else if let ExprKind::Attribute { value, attr, .. } = &callee.kind {
                    // math.X(...) calls always return f64
                    if let ExprKind::Name(mod_name) = &value.kind {
                        if mod_name == "math" && math_function_arity(attr.as_str()).is_some() {
                            return WasmType::F64;
                        }
                    }
                    let val_type = self.expr_type_legacy(value, ctx);
                    if val_type == WasmType::Ptr {
                        // A.4: CPython's result type of a str method (no str method is admitted
                        // at A4-R; the type keeps a planted admission on its way to the str
                        // method arm, which is the D-A8 internal compiler error)
                        match attr.as_str() {
                            "find" | "rfind" | "index" | "rindex" | "count" => WasmType::I64,
                            "startswith" | "endswith" | "isascii" | "isalpha" | "isdigit"
                            | "isdecimal" | "isnumeric" | "isalnum" | "isspace" | "isupper"
                            | "islower" | "istitle" | "isprintable" | "isidentifier" => {
                                WasmType::I32
                            }
                            _ => WasmType::Ptr,
                        }
                    } else {
                        WasmType::I64
                    }
                } else {
                    WasmType::I64
                }
            }
            ExprKind::IfExpr {
                body, else_body, ..
            } => {
                let bt = self.expr_type_legacy(body, ctx);
                let et = self.expr_type_legacy(else_body, ctx);
                base_promote_legacy(&bt, &et)
            }
            ExprKind::Subscript { value, index, .. } => {
                let vt = self.expr_type_legacy(value, ctx);
                match &vt {
                    // String indexing returns a 1-char string.
                    WasmType::Ptr => WasmType::Ptr,
                    // Tuple: element type at constant index.
                    WasmType::PtrTuple(elt_types) => {
                        if let ExprKind::IntLiteral(i) = &index.kind {
                            let idx = *i as usize;
                            if idx < elt_types.len() {
                                return elt_types[idx].clone();
                            }
                        }
                        WasmType::I64
                    }
                    // List: element type from list signature.
                    WasmType::PtrList(elem_ty) => (**elem_ty).clone(),
                    // Dict: value type from dict signature.
                    WasmType::PtrDict(_, v_ty) => (**v_ty).clone(),
                    // M2a-3/M2b array indexing. For a 1-D array, or a 2-D array
                    // indexed by a 2-tuple (`a[i, j]`), a subscript yields the
                    // SCALAR element compute type (f64 for float dtypes, i64 for
                    // int dtypes — sign/zero extended). For a 2-D array indexed
                    // by a SINGLE index (`a[i]`), the result is a conceptual
                    // 1-D ROW (`PtrArray{ndim:1}`) — the inner half of `a[i][j]`
                    // (a bare row bound to a value is refused at admission, G3),
                    // so the OUTER `[j]` on that row yields the element. The
                    // dtype width and WRAP-on-store are handled by the dedicated
                    // `PtrArray` load/store branches.
                    WasmType::PtrArray { dtype, ndim } => {
                        if *ndim == 2 && !matches!(index.kind, ExprKind::Tuple(_)) {
                            WasmType::PtrArray {
                                dtype: *dtype,
                                ndim: 1,
                            }
                        } else {
                            array_elem_compute_type(*dtype)
                        }
                    }
                    _ => WasmType::I64,
                }
            }
            ExprKind::Attribute { value, attr, .. } => {
                // math.pi, math.e etc. â†’ f64
                if let ExprKind::Name(mod_name) = &value.kind {
                    if mod_name == "math" && math_constant_value(attr.as_str()).is_some() {
                        return WasmType::F64;
                    }
                }
                WasmType::I64
            }
            _ => WasmType::I64,
        }
    }

    /// Emit a type conversion instruction. Takes by reference so callers
    /// can re-use the `WasmType` afterwards (matters for collection variants
    /// that aren't `Copy`).
    fn emit_convert(&self, from: &WasmType, to: &WasmType, func: &mut Function) {
        if from == to {
            return;
        }
        // All "any-pointer" types (string ptr, list ptr, dict handle, tuple ptr,
        // closure ptr) are i32 in WASM. Conversions among them are no-ops.
        if from.is_any_ptr() && to.is_any_ptr() {
            return;
        }
        // #515 r3: a pointer <-> number conversion has no Python meaning: it made a heap POINTER
        // stand in for a number (`math.sqrt(xs)`, `xs < 3`, `int(xs)`; CPython: TypeError). It
        // refuses the function instead (no caller converts between the two legitimately).
        if from.is_any_ptr() != to.is_any_ptr() {
            return self.refuse_at_emit("a conversion between a container value (a heap pointer) and a number has no WASM lowering; the function stays on the CPython/JS path".into(), func);
        }
        let (from_simple, to_simple) = (from, to);
        match (from_simple, to_simple) {
            (WasmType::I64, WasmType::F64) => {
                func.instruction(&Instruction::F64ConvertI64S);
            }
            (WasmType::I32, WasmType::F64) => {
                func.instruction(&Instruction::F64ConvertI32S);
            }
            (WasmType::I32, WasmType::I64) => {
                func.instruction(&Instruction::I64ExtendI32S);
            }
            (WasmType::F64, WasmType::I64) => {
                func.instruction(&Instruction::I64TruncF64S);
            }
            // NOT a bool coercion: a `list[bool]` element store, a `x: bool =
            // v` annotated assign and a list-literal element keep the
            // representation CPython keeps (the int itself: `buf = [True, 7];
            // buf[1] == 7`); only the `-> bool` RETURN boundary coerces
            // (`emit_return_coerce`, opus r1/B1).
            (WasmType::F64, WasmType::I32) => {
                func.instruction(&Instruction::I32TruncF64S);
            }
            (WasmType::I64, WasmType::I32) => {
                func.instruction(&Instruction::I32WrapI64);
            }
            _ => {}
        }
    }

    /// #493a A2 at an EMISSION binding site (B.1–B.14): the ONE place a bound value meets its
    /// slot. The typed check has already refused every non-Identity binding of an admitted
    /// function, so a live site emits NOTHING (CPython never converts at a binding site;
    /// `emit_return_coerce` and every binding-site `emit_convert` are gone; #493b Mb1a deleted the
    /// frozen arm and its per-site conversion with it, so every function takes this rule). Two
    /// pointer types never convert, and a dict VALUE slot keeps its pointer encoding (a pointer
    /// widened to the i64 value word is a container encoding, not a number conversion).
    fn emit_bind(&self, site: BindSite, from: &WasmType, to: &WasmType, func: &mut Function) {
        if from == to || (from.is_any_ptr() && to.is_any_ptr()) {
            return;
        }
        if site == BindSite::DictValue && from.is_any_ptr() && *to == WasmType::I64 {
            self.emit_convert(from, to, func);
            return;
        }
        let (fr, tr) = (NumRepr::of_wasm_type(from), NumRepr::of_wasm_type(to));
        match bind(site, fr, tr) {
            Bind::Identity => {}
            // The NC1 / NC2 test mutants only (never in a shipped build).
            Bind::MutantConvert => self.emit_convert(from, to, func),
            Bind::MutantTruthiness => self.emit_truthiness(from, func),
            Bind::Refuse(reason) => {
                // The typed check missed this site (or already refused the function, which is
                // then still emitted once): refuse the function, never convert. One reason each.
                let name = self.rejection_owner(); // #515 r3: the top-level owner
                if self
                    .typed_rejections
                    .borrow()
                    .iter()
                    .any(|(n, _)| *n == name)
                {
                    return;
                }
                self.typed_rejections.borrow_mut().push((
                    name,
                    format!(
                        "{reason} [emit-time invariant: the typed check did not see this site]"
                    ),
                ));
            }
        }
    }

    /// #358: set the `__ovf` exactness flag. **M2a-3:** a no-op while
    /// `suppress_ovf` is active — the value is destined for a fixed-width array
    /// element slot whose dtype dictates WRAP (the checked op still left its
    /// wrapping i64 result on the stack; only the refuse-flag is skipped).
    fn emit_set_ovf(&self, func: &mut Function) {
        // #493b Mb1a (OD5(a)): inside an int64 element cell the overflow is channel R, never O.
        let code = self.ovf_as_refuse.get();
        if code != 0 {
            self.emit_refuse(code, func);
            return;
        }
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::GlobalSet(self.ovf_global_idx));
    }

    /// #358: overflow-checked i64 add/sub. Consumes `[a, b]` from the stack,
    /// leaves the (wrapping) result, and sets `__ovf` when the exact result
    /// does not fit i64. Standard sign-bit checks:
    ///   add: overflow iff `((a^c) & (b^c)) < 0` where c = a+b
    ///   sub: overflow iff `((a^b) & (a^c)) < 0` where c = a-b
    fn emit_checked_i64_addsub(&self, is_add: bool, ctx: &FuncContext, func: &mut Function) {
        let (a, b, c) = (ctx.ck_i64[0], ctx.ck_i64[1], ctx.ck_i64[2]);
        func.instruction(&Instruction::LocalSet(b));
        func.instruction(&Instruction::LocalSet(a));
        func.instruction(&Instruction::LocalGet(a));
        func.instruction(&Instruction::LocalGet(b));
        if is_add {
            func.instruction(&Instruction::I64Add);
        } else {
            func.instruction(&Instruction::I64Sub);
        }
        func.instruction(&Instruction::LocalSet(c));
        func.instruction(&Instruction::LocalGet(a));
        func.instruction(&Instruction::LocalGet(if is_add { c } else { b }));
        func.instruction(&Instruction::I64Xor);
        func.instruction(&Instruction::LocalGet(if is_add { b } else { a }));
        func.instruction(&Instruction::LocalGet(c));
        func.instruction(&Instruction::I64Xor);
        func.instruction(&Instruction::I64And);
        func.instruction(&Instruction::I64Const(0));
        func.instruction(&Instruction::I64LtS);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        self.emit_set_ovf(func);
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(c));
    }

    /// #358: overflow-checked i64 mul. Consumes `[a, b]`, leaves the
    /// (wrapping) product, sets `__ovf` on overflow. Division-based check:
    ///   a == 0            → never overflows
    ///   a == -1           → overflows iff b == i64::MIN
    ///   otherwise         → overflows iff (a*b)/a != b   (div_s is safe:
    ///                        a ∉ {0, -1} excludes both trap conditions)
    fn emit_checked_i64_mul(&self, ctx: &FuncContext, func: &mut Function) {
        let (a, b, _c) = (ctx.ck_i64[0], ctx.ck_i64[1], ctx.ck_i64[2]);
        func.instruction(&Instruction::LocalSet(b));
        func.instruction(&Instruction::LocalSet(a));
        // Fast path (perf: Livermore k21 was 5.8x slower with an
        // unconditional div-based check): if both operands fit in i32
        // (|x| < 2^31), the product magnitude is < 2^62 — overflow is
        // impossible, so multiply and skip the check. Index arithmetic,
        // loop counters and most real operands take this branch; the
        // division check only runs for genuinely large operands.
        // Combined in-range test: ((a + 2^31) | (b + 2^31)) >> 32 == 0
        // (unsigned) — true iff both operands are in [-2^31, 2^31).
        func.instruction(&Instruction::LocalGet(a));
        func.instruction(&Instruction::I64Const(0x8000_0000));
        func.instruction(&Instruction::I64Add);
        func.instruction(&Instruction::LocalGet(b));
        func.instruction(&Instruction::I64Const(0x8000_0000));
        func.instruction(&Instruction::I64Add);
        func.instruction(&Instruction::I64Or);
        func.instruction(&Instruction::I64Const(32));
        func.instruction(&Instruction::I64ShrU);
        func.instruction(&Instruction::I64Eqz);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Result(
            ValType::I64,
        )));
        {
            func.instruction(&Instruction::LocalGet(a));
            func.instruction(&Instruction::LocalGet(b));
            func.instruction(&Instruction::I64Mul);
        }
        func.instruction(&Instruction::Else);
        {
            self.emit_checked_i64_mul_slow(ctx, func);
        }
        func.instruction(&Instruction::End);
    }

    /// Slow path of the checked mul: full division-based overflow
    /// detection. Expects operands already in `ck[0]`/`ck[1]`; leaves the
    /// (wrapping) product on the stack.
    fn emit_checked_i64_mul_slow(&self, ctx: &FuncContext, func: &mut Function) {
        let (a, b, c) = (ctx.ck_i64[0], ctx.ck_i64[1], ctx.ck_i64[2]);
        func.instruction(&Instruction::LocalGet(a));
        func.instruction(&Instruction::LocalGet(b));
        func.instruction(&Instruction::I64Mul);
        func.instruction(&Instruction::LocalSet(c));
        // if a != 0
        func.instruction(&Instruction::LocalGet(a));
        func.instruction(&Instruction::I64Eqz);
        func.instruction(&Instruction::I32Eqz);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        {
            // if a == -1: ovf iff b == i64::MIN
            func.instruction(&Instruction::LocalGet(a));
            func.instruction(&Instruction::I64Const(-1));
            func.instruction(&Instruction::I64Eq);
            func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
            {
                func.instruction(&Instruction::LocalGet(b));
                func.instruction(&Instruction::I64Const(i64::MIN));
                func.instruction(&Instruction::I64Eq);
                func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
                self.emit_set_ovf(func);
                func.instruction(&Instruction::End);
            }
            func.instruction(&Instruction::Else);
            {
                func.instruction(&Instruction::LocalGet(c));
                func.instruction(&Instruction::LocalGet(a));
                func.instruction(&Instruction::I64DivS);
                func.instruction(&Instruction::LocalGet(b));
                func.instruction(&Instruction::I64Ne);
                func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
                self.emit_set_ovf(func);
                func.instruction(&Instruction::End);
            }
            func.instruction(&Instruction::End);
        }
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(c));
    }

    /// #358: exact i64 shift-left. Consumes `[a, b]`, leaves the result.
    /// Python `<<` grows without bound and rejects negative counts, while
    /// WASM `i64.shl` masks the count mod 64 — so:
    ///   b < 0                → flag (ValueError on the exact JS path)
    ///   b >= 64 with a != 0  → flag (result exceeds i64)
    ///   b >= 64 with a == 0  → 0
    ///   else                 → c = a << b, flag iff (c >> b) != a
    fn emit_checked_i64_shl(&self, ctx: &FuncContext, func: &mut Function) {
        let (a, b, c) = (ctx.ck_i64[0], ctx.ck_i64[1], ctx.ck_i64[2]);
        func.instruction(&Instruction::LocalSet(b));
        func.instruction(&Instruction::LocalSet(a));
        func.instruction(&Instruction::LocalGet(b));
        func.instruction(&Instruction::I64Const(0));
        func.instruction(&Instruction::I64LtS);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        {
            self.emit_negative_shift(ctx, func);
            func.instruction(&Instruction::I64Const(0));
            func.instruction(&Instruction::LocalSet(c));
        }
        func.instruction(&Instruction::Else);
        {
            func.instruction(&Instruction::LocalGet(b));
            func.instruction(&Instruction::I64Const(64));
            func.instruction(&Instruction::I64GeS);
            func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
            {
                func.instruction(&Instruction::LocalGet(a));
                func.instruction(&Instruction::I64Eqz);
                func.instruction(&Instruction::I32Eqz);
                func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
                self.emit_set_ovf(func);
                func.instruction(&Instruction::End);
                func.instruction(&Instruction::I64Const(0));
                func.instruction(&Instruction::LocalSet(c));
            }
            func.instruction(&Instruction::Else);
            {
                func.instruction(&Instruction::LocalGet(a));
                func.instruction(&Instruction::LocalGet(b));
                func.instruction(&Instruction::I64Shl);
                func.instruction(&Instruction::LocalSet(c));
                func.instruction(&Instruction::LocalGet(c));
                func.instruction(&Instruction::LocalGet(b));
                func.instruction(&Instruction::I64ShrS);
                func.instruction(&Instruction::LocalGet(a));
                func.instruction(&Instruction::I64Ne);
                func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
                self.emit_set_ovf(func);
                func.instruction(&Instruction::End);
            }
            func.instruction(&Instruction::End);
        }
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(c));
    }

    /// #358: exact i64 shift-right. Python `>>` saturates (b >= 64 gives
    /// 0 / -1) and rejects negative counts; WASM masks the count mod 64.
    /// Clamping the count to 63 makes the arithmetic shift exact for every
    /// non-negative count; negative counts flag for the exact JS path.
    fn emit_checked_i64_shr(&self, ctx: &FuncContext, func: &mut Function) {
        let (a, b, c) = (ctx.ck_i64[0], ctx.ck_i64[1], ctx.ck_i64[2]);
        func.instruction(&Instruction::LocalSet(b));
        func.instruction(&Instruction::LocalSet(a));
        func.instruction(&Instruction::LocalGet(b));
        func.instruction(&Instruction::I64Const(0));
        func.instruction(&Instruction::I64LtS);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        {
            self.emit_negative_shift(ctx, func);
            func.instruction(&Instruction::I64Const(0));
            func.instruction(&Instruction::LocalSet(c));
        }
        func.instruction(&Instruction::Else);
        {
            func.instruction(&Instruction::LocalGet(b));
            func.instruction(&Instruction::I64Const(63));
            func.instruction(&Instruction::I64GtS);
            func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
            func.instruction(&Instruction::I64Const(63));
            func.instruction(&Instruction::LocalSet(b));
            func.instruction(&Instruction::End);
            func.instruction(&Instruction::LocalGet(a));
            func.instruction(&Instruction::LocalGet(b));
            func.instruction(&Instruction::I64ShrS);
            func.instruction(&Instruction::LocalSet(c));
        }
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(c));
    }

    /// #358: exact i64 floor division (Python semantics — floor toward
    /// -inf). Replaces the old f64 round-trip, which silently lost
    /// precision past 2^53 even for in-range values. Only i64::MIN // -1
    /// overflows (flags); division by zero traps exactly as before.
    fn emit_checked_i64_floordiv(&self, ctx: &FuncContext, func: &mut Function) {
        let (a, b, c, d) = (ctx.ck_i64[0], ctx.ck_i64[1], ctx.ck_i64[2], ctx.ck_i64[3]);
        func.instruction(&Instruction::LocalSet(b));
        func.instruction(&Instruction::LocalSet(a));
        self.emit_int_zero_divisor_guard(b, ctx, func);
        func.instruction(&Instruction::LocalGet(a));
        func.instruction(&Instruction::I64Const(i64::MIN));
        func.instruction(&Instruction::I64Eq);
        func.instruction(&Instruction::LocalGet(b));
        func.instruction(&Instruction::I64Const(-1));
        func.instruction(&Instruction::I64Eq);
        func.instruction(&Instruction::I32And);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        {
            self.emit_set_ovf(func);
            func.instruction(&Instruction::I64Const(0));
            func.instruction(&Instruction::LocalSet(c));
        }
        func.instruction(&Instruction::Else);
        {
            func.instruction(&Instruction::LocalGet(a));
            func.instruction(&Instruction::LocalGet(b));
            func.instruction(&Instruction::I64DivS);
            func.instruction(&Instruction::LocalSet(c));
            func.instruction(&Instruction::LocalGet(a));
            func.instruction(&Instruction::LocalGet(b));
            func.instruction(&Instruction::I64RemS);
            func.instruction(&Instruction::LocalSet(d));
            // if r != 0 and sign(a) != sign(b): q -= 1
            func.instruction(&Instruction::LocalGet(d));
            func.instruction(&Instruction::I64Eqz);
            func.instruction(&Instruction::I32Eqz);
            func.instruction(&Instruction::LocalGet(a));
            func.instruction(&Instruction::LocalGet(b));
            func.instruction(&Instruction::I64Xor);
            func.instruction(&Instruction::I64Const(0));
            func.instruction(&Instruction::I64LtS);
            func.instruction(&Instruction::I32And);
            func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
            func.instruction(&Instruction::LocalGet(c));
            func.instruction(&Instruction::I64Const(1));
            func.instruction(&Instruction::I64Sub);
            func.instruction(&Instruction::LocalSet(c));
            func.instruction(&Instruction::End);
        }
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(c));
    }

    /// #358: exact i64 mod (Python semantics — result takes the divisor's
    /// sign). `r = a rem b; if r != 0 and sign(r) != sign(b): r += b`.
    /// Replaces the old `((a % b) + b) % b`, whose intermediate `+ b`
    /// could itself wrap. `r += b` cannot overflow (|r| < |b|, opposite
    /// signs). i64::MIN rem -1 is defined (0) in WASM, matching Python.
    /// Spine M3 (R-A3-12 row `//` / `%` int,int; V-A3-7 found it): an int `//` / `%` by zero raises
    /// `ZeroDivisionError` like CPython, through the ONE raise primitive -- never the `i64.div_s` / `i64.rem_s`
    /// trap (a `WasmTrap` / RuntimeError a user `except ZeroDivisionError` could not catch). Non-frozen only: a
    /// frozen function keeps its BASE lowering byte-identical (the frozen arm deleted by #493b Mb1a).
    fn emit_int_zero_divisor_guard(&self, b: u32, ctx: &FuncContext, func: &mut Function) {
        if div_zero_raise_off() {
            return; // the NC-C5 zero-divisor mutant
        }
        self.raise_cell_sites
            .borrow_mut()
            .push((self.rejection_owner(), ctx.in_try()));
        func.instruction(&Instruction::LocalGet(b));
        func.instruction(&Instruction::I64Eqz);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        self.emit_generated_raise(GenRaise::IntDivmodZero, ctx, func);
        func.instruction(&Instruction::End);
    }

    fn emit_checked_i64_mod(&self, ctx: &FuncContext, func: &mut Function) {
        let (a, b, c) = (ctx.ck_i64[0], ctx.ck_i64[1], ctx.ck_i64[2]);
        func.instruction(&Instruction::LocalSet(b));
        func.instruction(&Instruction::LocalSet(a));
        self.emit_int_zero_divisor_guard(b, ctx, func);
        func.instruction(&Instruction::LocalGet(a));
        func.instruction(&Instruction::LocalGet(b));
        func.instruction(&Instruction::I64RemS);
        func.instruction(&Instruction::LocalSet(c));
        func.instruction(&Instruction::LocalGet(c));
        func.instruction(&Instruction::I64Eqz);
        func.instruction(&Instruction::I32Eqz);
        func.instruction(&Instruction::LocalGet(c));
        func.instruction(&Instruction::LocalGet(b));
        func.instruction(&Instruction::I64Xor);
        func.instruction(&Instruction::I64Const(0));
        func.instruction(&Instruction::I64LtS);
        func.instruction(&Instruction::I32And);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        func.instruction(&Instruction::LocalGet(c));
        func.instruction(&Instruction::LocalGet(b));
        func.instruction(&Instruction::I64Add);
        func.instruction(&Instruction::LocalSet(c));
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(c));
    }

    /// #358: exact integer pow (square-and-multiply over checked i64 muls).
    /// Consumes `[base, exp]`, leaves the result. Negative exponents flag
    /// (the exact result is a float — the JS twin handles it); any i64
    /// overflow inside the loop flags via the checked mul.
    ///
    /// Spurious-flag argument: `acc * base` runs only when the current
    /// exponent bit is set, so its product is a factor of the final result;
    /// `base * base` runs only while remaining-exponent > 0, in which case
    /// the final |result| >= |base^2| (|acc| >= 1 whenever base != 0, and
    /// base == 0 never overflows). So every flag is a genuine overflow.
    /// #493a A3 (A-M3b, C.11): `zero_base_raises` (a non-frozen cell) makes `0 ** -k` raise
    /// ZeroDivisionError through channel E (CPython); a frozen function keeps v0.2.9's `__ovf`.
    fn emit_checked_i64_pow(&self, zero_base_raises: bool, ctx: &FuncContext, func: &mut Function) {
        let (base, exp, acc) = (ctx.pw_i64[0], ctx.pw_i64[1], ctx.pw_i64[2]);
        func.instruction(&Instruction::LocalSet(exp));
        func.instruction(&Instruction::LocalSet(base));
        func.instruction(&Instruction::I64Const(1));
        func.instruction(&Instruction::LocalSet(acc));
        func.instruction(&Instruction::LocalGet(exp));
        func.instruction(&Instruction::I64Const(0));
        func.instruction(&Instruction::I64LtS);
        func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
        if self.int_pow_zero_base_raises(zero_base_raises) {
            self.emit_int_pow_zero_base(base, ctx, func);
        } else {
            self.emit_set_ovf(func);
        }
        func.instruction(&Instruction::Else);
        {
            func.instruction(&Instruction::Block(wasm_encoder::BlockType::Empty));
            func.instruction(&Instruction::Loop(wasm_encoder::BlockType::Empty));
            func.instruction(&Instruction::LocalGet(exp));
            func.instruction(&Instruction::I64Eqz);
            func.instruction(&Instruction::BrIf(1));
            // if exp & 1: acc = checked_mul(acc, base)
            func.instruction(&Instruction::LocalGet(exp));
            func.instruction(&Instruction::I64Const(1));
            func.instruction(&Instruction::I64And);
            func.instruction(&Instruction::I64Const(0));
            func.instruction(&Instruction::I64Ne);
            func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
            func.instruction(&Instruction::LocalGet(acc));
            func.instruction(&Instruction::LocalGet(base));
            self.emit_checked_i64_mul(ctx, func);
            func.instruction(&Instruction::LocalSet(acc));
            func.instruction(&Instruction::End);
            // exp >>= 1
            func.instruction(&Instruction::LocalGet(exp));
            func.instruction(&Instruction::I64Const(1));
            func.instruction(&Instruction::I64ShrU);
            func.instruction(&Instruction::LocalSet(exp));
            // if exp != 0: base = checked_mul(base, base)
            func.instruction(&Instruction::LocalGet(exp));
            func.instruction(&Instruction::I64Eqz);
            func.instruction(&Instruction::I32Eqz);
            func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
            func.instruction(&Instruction::LocalGet(base));
            func.instruction(&Instruction::LocalGet(base));
            self.emit_checked_i64_mul(ctx, func);
            func.instruction(&Instruction::LocalSet(base));
            func.instruction(&Instruction::End);
            func.instruction(&Instruction::Br(0));
            func.instruction(&Instruction::End);
            func.instruction(&Instruction::End);
        }
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(acc));
    }

    /// #493a A3 (M3, D5 fable r3 S5): a negative shift count raises `ValueError` ("negative
    /// shift count", channel E) in a NON-frozen function (a #493-NEW `may_raise` cell); a frozen
    /// one keeps the v0.2.9 `__ovf` flag.
    fn emit_negative_shift(&self, ctx: &FuncContext, func: &mut Function) {
        if neg_shift_ovf() {
            self.emit_set_ovf(func);
            return;
        }
        // #515 r4: the TOP-LEVEL owner (a lambda body's `cur_func` is `<lambda N>`, which the
        // D5c gate's function set never contains).
        self.raise_cell_sites
            .borrow_mut()
            .push((self.rejection_owner(), ctx.in_try()));
        self.emit_generated_raise(GenRaise::NegativeShift, ctx, func);
    }

    /// #493a A3 (M3, C.4–C.7; #519): one division-family cell over `[a, b]` on the stack (both
    /// of `cell.operand_type()`), leaving the f64 result. A zero divisor raises
    /// `ZeroDivisionError` (channel E) through the ONE raise-site authority `emit_raise_code`:
    /// at try-depth 0 it returns the sentinel; inside a `try` body it only sets the code and
    /// the cell computes a placeholder, which the D5c(iii) gate (`d5c_propagation_check`)
    /// guarantees is never observed (a function with a cell inside a `try` body is refused).
    fn emit_div_cell(&self, cell: DivCell, ctx: &FuncContext, func: &mut Function) {
        debug_assert!(cell.is_493_new());
        // #515 r4: the TOP-LEVEL owner (a lambda body's `cur_func` is `<lambda N>`, which the
        // D5c gate's function set never contains).
        self.raise_cell_sites
            .borrow_mut()
            .push((self.rejection_owner(), ctx.in_try()));
        // #565: CPython decides the message per operand type: `long_true_divide` (Int/Int `/`) and
        // `float_div` / `float_rem` / `_float_div_mod` (a Float operand); both say "division by zero".
        let site = match cell {
            DivCell::IntTrueDiv => GenRaise::IntTrueDivZero,
            DivCell::FloatTrueDiv | DivCell::FloatFloorDiv | DivCell::FloatMod => {
                GenRaise::FloatDivZero
            }
        };
        // NC-C5 mutant: the zero-divisor raise is dropped (the v0.2.9 `inf`/`nan` outcome).
        let raise = |func: &mut Function| {
            if !div_zero_raise_off() {
                self.emit_generated_raise(site, ctx, func);
            }
        };
        match cell {
            DivCell::IntTrueDiv => {
                let (a, b) = (ctx.ck_i64[0], ctx.ck_i64[1]);
                func.instruction(&Instruction::LocalSet(b));
                func.instruction(&Instruction::LocalSet(a));
                func.instruction(&Instruction::LocalGet(b));
                func.instruction(&Instruction::I64Eqz);
                func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
                raise(func);
                func.instruction(&Instruction::End);
                // Exact iff both operands convert to f64 EXACTLY: then `f64.div` is one
                // correctly rounded division of the exact quotient, which is CPython's
                // `long_true_divide` result (every |x| <= 2^53 converts exactly, the D5 fast
                // path, and so does any larger power-of-two multiple). Otherwise channel O
                // (`oDiv2p53`; an inexact operand implies |x| > 2^53, so every O outcome is
                // licensed by that predicate): the exact twin / CPython fallback computes it.
                // `v` is exact iff `f64(v) < 2^63` and it truncates back to `v` (2^63 itself is
                // `f64(i64::MAX)`, which saturates back, hence the bound). The flag is set
                // directly (never `suppress_ovf`-suppressed: the value is an f64).
                let fv = ctx.ck_f64[0];
                // NC48 (TO-A2) mutant: every operand down the exact path (no exactness test).
                if !self.idiv_exact_test_skipped() {
                    for v in [a, b] {
                        // `f64(v) >= 2^63` (only 2^63 itself: `f64(i64::MAX)`), else the exact
                        // round-trip `trunc(f64(v)) != v`; `i64.trunc_f64_s` is in range there.
                        func.instruction(&Instruction::LocalGet(v));
                        func.instruction(&Instruction::F64ConvertI64S);
                        func.instruction(&Instruction::LocalTee(fv));
                        func.instruction(&Instruction::F64Const(9_223_372_036_854_775_808.0));
                        func.instruction(&Instruction::F64Ge);
                        if idiv_exact_weak() {
                            // S3 mutant: `|v| < 2^63` only (the round-trip dropped).
                            continue;
                        }
                        func.instruction(&Instruction::If(wasm_encoder::BlockType::Result(
                            ValType::I32,
                        )));
                        func.instruction(&Instruction::I32Const(1));
                        func.instruction(&Instruction::Else);
                        func.instruction(&Instruction::LocalGet(fv));
                        func.instruction(&Instruction::I64TruncF64S);
                        func.instruction(&Instruction::LocalGet(v));
                        func.instruction(&Instruction::I64Ne);
                        func.instruction(&Instruction::End);
                    }
                    func.instruction(&Instruction::I32Or);
                    func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
                    // I4: the channel-O VALUE names the operation (`abi::OVF_INT_TRUEDIV`); every
                    // host reads `__ovf` by truthiness, so the npm twin re-run is unchanged.
                    func.instruction(&Instruction::I32Const(abi::OVF_INT_TRUEDIV));
                    func.instruction(&Instruction::GlobalSet(self.ovf_global_idx));
                    func.instruction(&Instruction::End);
                }
                func.instruction(&Instruction::LocalGet(a));
                func.instruction(&Instruction::F64ConvertI64S);
                func.instruction(&Instruction::LocalGet(b));
                func.instruction(&Instruction::F64ConvertI64S);
                func.instruction(&Instruction::F64Div);
            }
            DivCell::FloatTrueDiv | DivCell::FloatFloorDiv | DivCell::FloatMod => {
                let (x, y) = (ctx.ck_f64[0], ctx.ck_f64[1]);
                func.instruction(&Instruction::LocalSet(y));
                func.instruction(&Instruction::LocalSet(x));
                // `y == 0.0` holds for -0.0 too; a NaN divisor is not zero (CPython: nan).
                func.instruction(&Instruction::LocalGet(y));
                func.instruction(&Instruction::F64Const(0.0));
                func.instruction(&Instruction::F64Eq);
                func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
                raise(func);
                func.instruction(&Instruction::End);
                func.instruction(&Instruction::LocalGet(x));
                func.instruction(&Instruction::LocalGet(y));
                match cell {
                    DivCell::FloatTrueDiv => {
                        func.instruction(&Instruction::F64Div);
                    }
                    DivCell::FloatFloorDiv if floordiv_naive() => {
                        func.instruction(&Instruction::F64Div);
                        func.instruction(&Instruction::F64Floor);
                    }
                    _ => {
                        let (_, floordiv_idx, rem_idx) = self.fdivmod_funcs.expect(
                            "the internal float `//`/`%` functions are registered (needs_fdivmod)",
                        );
                        let idx = if cell == DivCell::FloatFloorDiv {
                            floordiv_idx
                        } else {
                            rem_idx
                        };
                        func.instruction(&Instruction::Call(idx));
                    }
                }
            }
        }
    }

    /// Emit a numeric binary operation on two values already on the stack
    /// (both of type `ty`), leaving the result. i64 arithmetic is
    /// overflow-checked (#358): the result is either exact or the `__ovf`
    /// flag is set so the glue re-runs the call on the exact JS twin.
    fn emit_num_op_on_stack(
        &self,
        op: BinOp,
        ty: &WasmType,
        ctx: &FuncContext,
        func: &mut Function,
    ) {
        match ty {
            WasmType::I64 => match op {
                BinOp::Add => self.emit_checked_i64_addsub(true, ctx, func),
                BinOp::Sub => self.emit_checked_i64_addsub(false, ctx, func),
                BinOp::Mul => self.emit_checked_i64_mul(ctx, func),
                BinOp::BitAnd => {
                    func.instruction(&Instruction::I64And);
                }
                BinOp::BitOr => {
                    func.instruction(&Instruction::I64Or);
                }
                BinOp::BitXor => {
                    func.instruction(&Instruction::I64Xor);
                }
                BinOp::ShiftLeft => self.emit_checked_i64_shl(ctx, func),
                BinOp::ShiftRight => self.emit_checked_i64_shr(ctx, func),
                BinOp::FloorDiv => self.emit_checked_i64_floordiv(ctx, func),
                BinOp::Mod => self.emit_checked_i64_mod(ctx, func),
                BinOp::Pow => self.emit_checked_i64_pow(true, ctx, func),
                // True division on int operands (aug-assign `x /= y` on an
                // i64 local): f64 round-trip, truncated back into the local.
                BinOp::Div => {
                    let (a, b) = (ctx.ck_i64[0], ctx.ck_i64[1]);
                    func.instruction(&Instruction::LocalSet(b));
                    func.instruction(&Instruction::LocalSet(a));
                    func.instruction(&Instruction::LocalGet(a));
                    func.instruction(&Instruction::F64ConvertI64S);
                    func.instruction(&Instruction::LocalGet(b));
                    func.instruction(&Instruction::F64ConvertI64S);
                    func.instruction(&Instruction::F64Div);
                    func.instruction(&Instruction::I64TruncF64S);
                }
                // #515 r4: `@` (and any operator with no i64 instruction) has no lowering.
                _ => self.refuse_prim(OpSite::Binary(op), ty, Some(ty), func),
            },
            WasmType::F64 => match op {
                BinOp::Add => {
                    func.instruction(&Instruction::F64Add);
                }
                BinOp::Sub => {
                    func.instruction(&Instruction::F64Sub);
                }
                BinOp::Mul => {
                    func.instruction(&Instruction::F64Mul);
                }
                BinOp::Div => {
                    func.instruction(&Instruction::F64Div);
                }
                BinOp::FloorDiv => {
                    func.instruction(&Instruction::F64Div);
                    func.instruction(&Instruction::F64Floor);
                }
                BinOp::Mod => {
                    // Python float mod: a - floor(a/b) * b, via scratch
                    // locals (no operand re-emission).
                    let (x, y) = (ctx.ck_f64[0], ctx.ck_f64[1]);
                    func.instruction(&Instruction::LocalSet(y));
                    func.instruction(&Instruction::LocalSet(x));
                    func.instruction(&Instruction::LocalGet(x));
                    func.instruction(&Instruction::LocalGet(x));
                    func.instruction(&Instruction::LocalGet(y));
                    func.instruction(&Instruction::F64Div);
                    func.instruction(&Instruction::F64Floor);
                    func.instruction(&Instruction::LocalGet(y));
                    func.instruction(&Instruction::F64Mul);
                    func.instruction(&Instruction::F64Sub);
                }
                BinOp::Pow => match self.try_math_call_instruction("pow") {
                    Some(ins) => {
                        func.instruction(&ins);
                    }
                    None => self.engine_pow_missing(func),
                },
                // #515 r4: `& | ^ << >> @` of floats pushed both operands and emitted NOTHING
                // (the right operand came back as the result). No lowering: refuse.
                _ => self.refuse_prim(OpSite::Binary(op), ty, Some(ty), func),
            },
            // #515 r4: an i32 value that is not a bool (a pointer) has no numeric operator.
            _ if *ty != WasmType::I32 => self.refuse_prim(OpSite::Binary(op), ty, Some(ty), func),
            // I32 (bool): the i32 ops (reached only by a frozen function's BASE aug lowering).
            _ => match op {
                BinOp::Add => {
                    func.instruction(&Instruction::I32Add);
                }
                BinOp::Sub => {
                    func.instruction(&Instruction::I32Sub);
                }
                BinOp::Mul => {
                    func.instruction(&Instruction::I32Mul);
                }
                BinOp::BitAnd => {
                    func.instruction(&Instruction::I32And);
                }
                BinOp::BitOr => {
                    func.instruction(&Instruction::I32Or);
                }
                BinOp::BitXor => {
                    func.instruction(&Instruction::I32Xor);
                }
                BinOp::ShiftLeft => {
                    func.instruction(&Instruction::I32Shl);
                }
                BinOp::ShiftRight => {
                    func.instruction(&Instruction::I32ShrS);
                }
                _ => self.refuse_prim(OpSite::Binary(op), ty, Some(ty), func),
            },
        }
    }

    // === String operation emission ===
}

/// A.4 A4-R: a str kernel with a `str` param or a `str` / `str | None` return gets an export wrapper.
fn str_signature(info: &WasmFuncInfo) -> bool {
    info.str_kernel
        && (info
            .params
            .iter()
            .any(|(_, t)| to_wasm_type(t) == Some(WasmType::Ptr))
            || matches!(
                to_wasm_type(&info.return_type),
                Some(WasmType::Ptr | WasmType::OptStr)
            ))
}

/// Height of an expression tree (a leaf is 1). Bounds the `str_depth` any
/// emitter can reach while lowering it (each nesting emitter bumps it once).
fn expr_depth(e: &Expr) -> usize {
    let mut m = 0;
    walk::for_each_child_expr(e, &mut |c| m = m.max(expr_depth(c)));
    m + 1
}

/// Collect all math.* function names referenced in a body, plus implicit "pow"
/// when the ** operator or **= aug-assign is used.
///
/// #497: this pre-pass MUST see every position `emit_stmt`/`emit_expr` can
/// lower a `math.X(...)` / `**` from — a missed position is a codegen panic
/// (`expect("pow import not registered")` / `"math import index not
/// registered"`). It therefore walks through `pyths_syntax::walk` (exhaustive
/// over every statement and expression kind: a `try` body or handler, an
/// `assert` test, a list-literal element, a subscript-store index, …) instead
/// of a hand-enumerated subset with a `_ => {}` fallback.
pub fn collect_math_imports(
    body: &[Stmt],
    imports: &mut BTreeSet<String>,
    aliases: &HashMap<String, String>,
) {
    walk::walk_stmts(body, &mut |stmt| {
        if let StmtKind::AugAssign {
            op: AugAssignOp::Pow,
            ..
        } = &stmt.kind
        {
            imports.insert("pow".to_string());
        }
        walk::for_each_stmt_expr(stmt, &mut |e| {
            walk::walk_expr(e, &mut |x| collect_math_imports_node(x, imports, aliases))
        });
    });
}

/// #534: the math names referenced inside every lambda body of `body` (a lambda is emitted with the
/// non-frozen typers even inside a frozen function, so its CRM calls need their placeholders).
pub fn collect_lambda_math(
    body: &[Stmt],
    imports: &mut BTreeSet<String>,
    aliases: &HashMap<String, String>,
) {
    walk::walk_stmts(body, &mut |stmt| {
        walk::for_each_stmt_expr(stmt, &mut |e| {
            walk::walk_expr(e, &mut |x| {
                if let ExprKind::Lambda { body: lb, .. } = &x.kind {
                    walk::walk_expr(lb, &mut |y| collect_math_imports_node(y, imports, aliases));
                }
            })
        });
    });
}

/// The per-node rule of `collect_math_imports` (the traversal is `walk`'s).
fn collect_math_imports_node(
    expr: &Expr,
    imports: &mut BTreeSet<String>,
    aliases: &HashMap<String, String>,
) {
    match &expr.kind {
        ExprKind::BinOp { op: BinOp::Pow, .. } => {
            imports.insert("pow".to_string());
        }
        ExprKind::Call { func, .. } => {
            // Detect math.X(...) calls
            if let ExprKind::Attribute { value, attr, .. } = &func.kind {
                if let ExprKind::Name(mod_name) = &value.kind {
                    if mod_name == "math" && math_function_arity(attr.as_str()).is_some() {
                        imports.insert(attr.clone());
                    }
                }
            }
            // Detect bare `sqrt(...)` calls bound via `from math import sqrt`.
            if let ExprKind::Name(n) = &func.kind {
                if let Some(canonical) = aliases.get(n) {
                    imports.insert(canonical.clone());
                } else if n == "pow" {
                    // #493a A-M3b (D10): the builtin `pow` is the `**` cell (its float forms
                    // take their value from the CORE-MATH `pow`, #534; a frozen body's host set).
                    imports.insert("pow".to_string());
                }
            }
        }
        _ => {}
    }
}

/// Check if any statement in a body uses string operations — really "needs
/// the bump allocator": a string / f-string, or a collection / closure value
/// that is allocated on the heap. #497: every same-scope statement and every
/// expression position (the exhaustive `walk` authority).
pub fn body_uses_strings(body: &[Stmt]) -> bool {
    let mut found = false;
    walk::walk_stmts(body, &mut |s| {
        walk::for_each_stmt_expr(s, &mut |e| found |= expr_uses_strings(e));
    });
    found
}

/// #364: map an augmented-assignment operator to its plain binary operator, so
/// `t[i] op= v` can be desugared to `t[i] = t[i] op v` (subscript aug-assign).
fn aug_to_binop(op: AugAssignOp) -> BinOp {
    match op {
        AugAssignOp::Add => BinOp::Add,
        AugAssignOp::Sub => BinOp::Sub,
        AugAssignOp::Mul => BinOp::Mul,
        AugAssignOp::Div => BinOp::Div,
        AugAssignOp::FloorDiv => BinOp::FloorDiv,
        AugAssignOp::Mod => BinOp::Mod,
        AugAssignOp::Pow => BinOp::Pow,
        AugAssignOp::BitAnd => BinOp::BitAnd,
        AugAssignOp::BitOr => BinOp::BitOr,
        AugAssignOp::BitXor => BinOp::BitXor,
        AugAssignOp::ShiftLeft => BinOp::ShiftLeft,
        AugAssignOp::ShiftRight => BinOp::ShiftRight,
        AugAssignOp::MatMul => BinOp::MatMul,
    }
}

/// Does `expr` (at any depth) allocate — a string / f-string / collection /
/// closure literal, a comprehension, or `str(...)`? A tuple used as a SUBSCRIPT
/// index is the 2-D element access `a[i, j]`, not a tuple value, so it does not
/// by itself allocate (its elements are still inspected). Only the 2-element
/// form is admitted (`check_expr` refuses any other tuple index), so the
/// any-length match here is equivalent.
fn expr_uses_strings(expr: &Expr) -> bool {
    let own = match &expr.kind {
        ExprKind::StringLiteral(_)
        | ExprKind::FString { .. }
        // Tier 2/4/5: collection literals also need __alloc, so they trigger
        // the same string-infrastructure flags. (Sharing the allocator with
        // strings is intentional — both rely on the bump-allocator + memory
        // global emitted when needs_strings is set.)
        | ExprKind::Tuple(_)
        | ExprKind::List(_)
        | ExprKind::Set(_)
        | ExprKind::Dict { .. }
        | ExprKind::ListComp { .. }
        | ExprKind::SetComp { .. }
        | ExprKind::DictComp { .. }
        | ExprKind::GeneratorExp { .. }
        // Closures need the allocator for the (func_idx, env_ptr) struct + env tuple.
        | ExprKind::Lambda { .. } => true,
        ExprKind::Call { func, .. } => matches!(&func.kind, ExprKind::Name(n) if n == "str"),
        _ => false,
    };
    if own {
        return true;
    }
    if let ExprKind::Subscript { value, index, .. } = &expr.kind {
        if let ExprKind::Tuple(elts) = &index.kind {
            return expr_uses_strings(value) || elts.iter().any(expr_uses_strings);
        }
    }
    let mut found = false;
    walk::for_each_child_expr(expr, &mut |c| found |= expr_uses_strings(c));
    found
}

/// Detect if any statement in a body uses dict operations. #497: exhaustive
/// `walk` traversal (every statement / expression position).
pub fn body_uses_dicts(body: &[Stmt]) -> bool {
    // A.4 A4-F: the options dict of the parser's f-string helper `$rt:pyFormatSpec(e, {..})` is compile-time
    // data of the formatting lowering (the spec text rides in it), never a dict value
    let mut spec_opts: Vec<*const Expr> = vec![];
    walk::walk_body_exprs(body, &mut |e| {
        if let ExprKind::Call { func, args, .. } = &e.kind {
            if matches!(&func.kind, ExprKind::Name(n)
                if pyths_syntax::ast::runtime_ref_helper(n) == Some("pyFormatSpec"))
            {
                if let Some(o) = args.get(1) {
                    spec_opts.push(o as *const Expr);
                }
            }
            // MU3: so is the dict display of a constant `s.translate(str.maketrans({..}))` (a pooled table, U-4's limit)
            if let (ExprKind::Attribute { attr, .. }, [table]) = (&func.kind, args.as_slice()) {
                if attr == "translate" {
                    if let ExprKind::Call { args: inner, .. } = &table.kind {
                        spec_opts.extend(inner.iter().map(|o| o as *const Expr));
                    }
                }
            }
        }
    });
    let mut found = false;
    walk::walk_body_exprs(body, &mut |e| {
        found |= match &e.kind {
            ExprKind::Dict { .. } => !spec_opts.contains(&(e as *const Expr)),
            ExprKind::DictComp { .. } => true,
            // Method calls on dict values (.get / .keys / etc.)
            ExprKind::Call { func, .. } => matches!(
                &func.kind,
                ExprKind::Attribute { attr, .. }
                    if matches!(attr.as_str(), "get" | "keys" | "values" | "items")
            ),
            _ => false,
        };
    });
    found
}

/// Detect if any statement in a body uses raise/assert/try. #497: exhaustive
/// `walk` traversal (a `raise` in a handler / `try` body / loop-`else`, …).
/// #493a M3: does `body` hold a `BinOp` (or the matching augmented assignment) in `ops`?
/// (Syntactic: a superset of the typed division-family cells, used only to bring up the error
/// channel and the internal `//`/`%` functions; an unused one is harmless.)
/// #493a M3 (C.8/C.9): does `body` call `int(...)`, `floor(...)`/`ceil(...)` (bare or `math.`)?
/// (Syntactic superset, used only to bring up the error channel.)
pub fn body_has_int_conversion_call(body: &[Stmt]) -> bool {
    let mut found = false;
    walk::walk_body_exprs(body, &mut |e| {
        if let ExprKind::Call { func, .. } = &e.kind {
            found |= match &func.kind {
                ExprKind::Name(n) => matches!(n.as_str(), "int" | "floor" | "ceil"),
                ExprKind::Attribute { attr, .. } => matches!(attr.as_str(), "floor" | "ceil"),
                _ => false,
            };
        }
    });
    found
}

/// #493a A-M3b (plan 4.1): the v0.2.9 numeric JOIN (`arithmetic_op_type`, DELETED from the
/// main path). Its only readers are the frozen lowering (the frozen arm deleted by #493b Mb1a, deleted by #493b Mb1a) and
/// the BASE reference typer `expr_type_legacy` (the M0 agreement check). Every non-frozen scalar
/// operation reads its operand type from its `crate::numrepr_table` cell instead.
fn base_promote_legacy(lt: &WasmType, rt: &WasmType) -> WasmType {
    if *lt == WasmType::F64 || *rt == WasmType::F64 {
        WasmType::F64
    } else {
        WasmType::I64
    }
}

/// #493a A-M3b: the `math.*` names whose D5b / D5p guards raise through channel E.
const A3_RAISING_MATH: &[&str] = &[
    "sqrt", "log", "log2", "log10", "exp", "sin", "cos", "tan", "asin", "acos", "pow", "floor",
    "ceil",
];

/// #493a A-M3b (C.10/C.23/C.25): does `body` call a guarded `math.*` function (either spelling,
/// through the module's `from math import` aliases) or the builtin `pow` (whose `**` cell raises)?
/// Read by the `needs_errors` scan, so every emitted raise site has its `__err_code` global.
pub fn body_has_a3_raise_call(body: &[Stmt], aliases: &HashMap<String, String>) -> bool {
    let mut found = false;
    walk::walk_body_exprs(body, &mut |e| {
        if let ExprKind::Call { func, .. } = &e.kind {
            found |= match &func.kind {
                ExprKind::Name(n) => {
                    n == "pow"
                        || aliases
                            .get(n)
                            .is_some_and(|c| A3_RAISING_MATH.contains(&c.as_str()))
                }
                ExprKind::Attribute { value, attr, .. } => {
                    matches!(&value.kind, ExprKind::Name(m) if m == "math")
                        && A3_RAISING_MATH.contains(&attr.as_str())
                }
                _ => false,
            };
        }
    });
    found
}

/// #493a A-M3b (D10): does `body` call the BUILTIN `pow` (a bare `pow` that no `from math import`
/// binds)? It lowers as the `**` cell (which may refuse through channel R).
pub fn body_has_builtin_pow_call(body: &[Stmt], aliases: &HashMap<String, String>) -> bool {
    let mut found = false;
    walk::walk_body_exprs(body, &mut |e| {
        if let ExprKind::Call { func, .. } = &e.kind {
            found |=
                matches!(&func.kind, ExprKind::Name(n) if n == "pow" && !aliases.contains_key(n));
        }
    });
    found
}

/// G3 C7: the value of a `range` step that is an integer literal (`k` or `-k`), else `None`
/// (a variable step: its sign and zero-ness are only known at run time).
/// G3 C7: does this `for` iterable take the trip-count form (a 3-argument `range` whose step is
/// not a literal `±1`)? The locals pre-pass and `emit_for_range` agree through this one predicate
/// and `range_step_literal`.
pub fn range_needs_tripcount(iter: &Expr) -> bool {
    match &iter.kind {
        ExprKind::Call { func, args, .. } if args.len() == 3 => {
            matches!(&func.kind, ExprKind::Name(n) if n == "range")
                && !matches!(range_step_literal(&args[2]), Some(1) | Some(-1))
        }
        _ => false,
    }
}

pub fn range_step_literal(e: &Expr) -> Option<i128> {
    match &e.kind {
        ExprKind::IntLiteral(v) => Some(*v),
        ExprKind::UnaryOp {
            op: UnaryOp::Neg,
            operand,
        } => match &operand.kind {
            ExprKind::IntLiteral(v) => Some(-*v),
            _ => None,
        },
        _ => None,
    }
}

/// G3 C7: the `needs_errors` scan arm of the trip-count `range` lowering: a `for` over a
/// 3-argument `range(...)` whose step is not a NON-ZERO integer literal carries the step-0
/// `ValueError` raise site (`emit_for_range_tripcount`). Conservative on a user-shadowed `range`
/// (an unused `__err_code` global is harmless; a missed raise site is the S1 assert).
pub fn body_has_range_step_raise(body: &[Stmt]) -> bool {
    let mut found = false;
    walk::walk_stmts(body, &mut |s| {
        if let StmtKind::For { iter, .. } = &s.kind {
            if let ExprKind::Call { func, args, .. } = &iter.kind {
                if matches!(&func.kind, ExprKind::Name(n) if n == "range") && args.len() == 3 {
                    found |= range_step_literal(&args[2]).is_none_or(|k| k == 0);
                }
            }
        }
    });
    found
}

/// e5rows M4: does the body hold a `for ... in range(...)` loop?
pub fn body_has_for_range(body: &[Stmt]) -> bool {
    let mut found = false;
    walk::walk_stmts(body, &mut |s| {
        if let StmtKind::For { iter, .. } = &s.kind {
            if let ExprKind::Call { func, .. } = &iter.kind {
                found |= matches!(&func.kind, ExprKind::Name(n) if n == "range");
            }
        }
    });
    found
}

pub fn body_has_binop(body: &[Stmt], ops: &[BinOp]) -> bool {
    let mut found = false;
    walk::walk_stmts(body, &mut |s| {
        if let StmtKind::AugAssign { op, .. } = &s.kind {
            found |= ops.contains(&aug_to_binop(*op));
        }
        walk::for_each_stmt_expr(s, &mut |e| {
            walk::walk_expr(e, &mut |x| {
                if let ExprKind::BinOp { op, .. } = &x.kind {
                    found |= ops.contains(op);
                }
            });
        });
    });
    found
}

/// #493a M3 (D5c(iii)): every call to a module function in `body`, with whether it is
/// TAIL-SAFE: the whole value of a `return` statement outside every `try` body (its arguments
/// are evaluated before it and are not tail-safe themselves).
fn d5c_user_calls(body: &[Stmt], fns: &BTreeMap<String, WasmFuncInfo>) -> Vec<(String, bool)> {
    fn exprs(e: &Expr, fns: &BTreeMap<String, WasmFuncInfo>, out: &mut Vec<(String, bool)>) {
        walk::walk_expr(e, &mut |x| {
            if let ExprKind::Call { func, .. } = &x.kind {
                if let ExprKind::Name(n) = &func.kind {
                    if fns.contains_key(n) {
                        out.push((n.clone(), false));
                    }
                }
            }
        });
    }
    fn stmts(
        body: &[Stmt],
        in_try: bool,
        fns: &BTreeMap<String, WasmFuncInfo>,
        out: &mut Vec<(String, bool)>,
    ) {
        for s in body {
            match &s.kind {
                StmtKind::Return(Some(e)) => {
                    if let ExprKind::Call {
                        func, args, kwargs, ..
                    } = &e.kind
                    {
                        if let ExprKind::Name(n) = &func.kind {
                            if fns.contains_key(n) {
                                out.push((n.clone(), !in_try));
                                for a in args {
                                    exprs(a, fns, out);
                                }
                                for k in kwargs {
                                    exprs(&k.value, fns, out);
                                }
                                continue;
                            }
                        }
                    }
                    exprs(e, fns, out);
                }
                StmtKind::Try {
                    body,
                    handlers,
                    else_body,
                    finally_body,
                } => {
                    walk::for_each_stmt_expr(s, &mut |e| exprs(e, fns, out));
                    stmts(body, true, fns, out);
                    for h in handlers {
                        stmts(&h.body, in_try, fns, out);
                    }
                    for b in [else_body, finally_body].into_iter().flatten() {
                        stmts(b, in_try, fns, out);
                    }
                }
                _ => {
                    walk::for_each_stmt_expr(s, &mut |e| exprs(e, fns, out));
                    walk::for_each_child_body(s, &mut |b| stmts(b, in_try, fns, out));
                }
            }
        }
    }
    let mut out = Vec::new();
    stmts(body, false, fns, &mut out);
    out
}

/// #585 round 7 (R7-1): per function, the user exception codes a run of it can read: the classes named by a `raise`
/// operand (`raise E`, `raise E(...)`) or a handler type (`except E`, `except (E, F)`) in the function and every module
/// function it names (a call, or a function value: the transitive set). A function with a non-empty set is one whose
/// run can note a class (`emit_exc_note`: a raise notes its class, a handler evaluation the classes it names).
pub(crate) fn exception_uses_of(
    fns: &HashMap<String, &[Stmt]>,
    codes: &BTreeMap<String, i32>,
) -> BTreeMap<String, Vec<i32>> {
    fn name_of(e: &Expr) -> Option<&str> {
        match &e.kind {
            ExprKind::Name(n) => Some(n.as_str()),
            ExprKind::Call { func, .. } => match &func.kind {
                ExprKind::Name(n) => Some(n.as_str()),
                _ => None,
            },
            _ => None,
        }
    }
    // per function: (named codes, the module functions it names)
    let mut local: HashMap<&str, (BTreeSet<i32>, BTreeSet<&str>)> = HashMap::new();
    for (fname, body) in fns {
        let mut named = BTreeSet::new();
        walk::walk_stmts(body, &mut |s| match &s.kind {
            StmtKind::Raise(Some(e), _) => {
                if let Some(c) = name_of(e).and_then(|n| codes.get(n)) {
                    named.insert(*c);
                }
            }
            StmtKind::Try { handlers, .. } => {
                for h in handlers {
                    let Some(t) = &h.exc_type else { continue };
                    let elts: Vec<&Expr> = match &t.kind {
                        ExprKind::Tuple(xs) => xs.iter().collect(),
                        _ => vec![t],
                    };
                    for x in elts {
                        if let Some(c) = name_of(x).and_then(|n| codes.get(n)) {
                            named.insert(*c);
                        }
                    }
                }
            }
            _ => {}
        });
        let mut callees = BTreeSet::new();
        walk::walk_body_exprs(body, &mut |e| {
            if let ExprKind::Name(n) = &e.kind {
                if let Some((k, _)) = fns.get_key_value(n.as_str()) {
                    callees.insert(k.as_str());
                }
            }
        });
        local.insert(fname.as_str(), (named, callees));
    }
    let mut out = BTreeMap::new();
    for fname in fns.keys() {
        let mut seen: BTreeSet<&str> = BTreeSet::new();
        let mut stack = vec![fname.as_str()];
        let mut named = BTreeSet::new();
        while let Some(f) = stack.pop() {
            if !seen.insert(f) {
                continue;
            }
            let (n, cs) = &local[f];
            named.extend(n.iter().copied());
            stack.extend(cs.iter().copied());
        }
        if !named.is_empty() {
            out.insert(fname.clone(), named.into_iter().collect());
        }
    }
    out
}

pub fn body_uses_errors(body: &[Stmt]) -> bool {
    let mut found = false;
    walk::walk_stmts(body, &mut |s| {
        found |= matches!(
            s.kind,
            StmtKind::Raise(..) | StmtKind::Assert { .. } | StmtKind::Try { .. }
        );
    });
    found
}

fn return_to_val_types(ty: &Type) -> Vec<ValType> {
    match ty {
        Type::NoneType | Type::Void => vec![],
        other => to_wasm_type(other)
            .map(|w| vec![w.to_val_type()])
            .unwrap_or_default(),
    }
}

#[cfg(test)]
// C0 lint: the module sits beside the scratch-interference code it tests; moving it to the file end is a pure
// reorder that would collide with in-flight branches, so the placement lint is allowed here.
#[allow(clippy::items_after_test_module)]
mod scratch_noninterference_tests {
    use super::{scratch_interference_violations, WasmType};
    use std::collections::HashMap;

    fn locals(pairs: &[(&str, u32, WasmType)]) -> HashMap<String, (u32, WasmType)> {
        pairs
            .iter()
            .map(|(n, i, t)| (n.to_string(), (*i, t.clone())))
            .collect()
    }

    #[test]
    fn distinct_allocation_is_non_interfering() {
        // The by-construction case: every name a distinct index.
        let l = locals(&[
            ("x", 0, WasmType::I64),
            ("$ck0", 1, WasmType::I64),
            ("$subl0", 2, WasmType::I32),
            ("$subi0", 3, WasmType::I32),
        ]);
        assert!(scratch_interference_violations(&l, &[1, 2, 3], false).is_empty());
    }

    #[test]
    fn aliased_index_is_rejected() {
        // Two names on the SAME local index — the k14 clobber class.
        let l = locals(&[("$ck0", 5, WasmType::I64), ("x", 5, WasmType::I64)]);
        let v = scratch_interference_violations(&l, &[5], false);
        assert!(v.iter().any(|m| m.contains("aliased")), "{v:?}");
    }

    #[test]
    fn scratch_on_env_ptr_rejected_in_lambda() {
        // A scratch slot landing on local 0 (env_ptr) in a lambda body.
        let l = locals(&[("$subl0", 0, WasmType::I32)]);
        let v = scratch_interference_violations(&l, &[0], true);
        assert!(v.iter().any(|m| m.contains("env_ptr")), "{v:?}");
        // …but local 0 is fine in a NON-lambda (it is a normal param there).
        assert!(scratch_interference_violations(&l, &[0], false).is_empty());
    }
}

/// #625: THE failure tail of every heap allocation in an emitted module: `__ovf =
/// abi::OVF_HEAP_EXHAUSTED`, then trap. The allocating code never receives a pointer, so nothing is
/// written over live memory; each host's trap arm reads the cause right after channel R and raises
/// CPython's `MemoryError()` (or re-runs the exact twin where the host has one, the channel-O rule).
/// CPython's counterpart is `PyErr_NoMemory()` after a failed `PyMem_Malloc` (`Python/errors.c`).
pub(crate) fn emit_heap_exhausted(ovf_global_idx: u32, func: &mut Function) {
    func.instruction(&Instruction::I32Const(abi::OVF_HEAP_EXHAUSTED));
    func.instruction(&Instruction::GlobalSet(ovf_global_idx));
    func.instruction(&Instruction::Unreachable);
}

/// #625: the size guard of a heap request computed from a run-time count: fails through
/// [`emit_heap_exhausted`] unless `count * elem + extra <= abi::HEAP_LIMIT`, so the i32 size product
/// the caller then computes cannot wrap (`__alloc` itself only sees the already-computed size and
/// cannot tell a wrapped one). `count` is read from `count_local` as UNSIGNED. CPython's counterpart is
/// `list_new_prealloc`'s `size > PY_SSIZE_T_MAX / sizeof(PyObject *)` -> `PyErr_NoMemory()`.
pub(crate) fn emit_size_guard(
    ovf_global_idx: u32,
    count_local: u32,
    elem: u32,
    extra: u32,
    func: &mut Function,
) {
    if alloc_size_unguarded() {
        return;
    }
    debug_assert!(elem >= 1 && u64::from(extra) < abi::HEAP_LIMIT);
    let bound = (abi::HEAP_LIMIT - u64::from(extra)) / u64::from(elem);
    func.instruction(&Instruction::LocalGet(count_local));
    func.instruction(&Instruction::I32Const(bound as u32 as i32));
    func.instruction(&Instruction::I32GtU);
    func.instruction(&Instruction::If(wasm_encoder::BlockType::Empty));
    emit_heap_exhausted(ovf_global_idx, func);
    func.instruction(&Instruction::End);
}

/// #625: push `count * elem + extra` (an i32 that is exact: [`emit_size_guard`] ran first).
pub(crate) fn emit_sized_bytes(
    ovf_global_idx: u32,
    count_local: u32,
    elem: u32,
    extra: u32,
    func: &mut Function,
) {
    emit_size_guard(ovf_global_idx, count_local, elem, extra, func);
    func.instruction(&Instruction::LocalGet(count_local));
    if elem != 1 {
        func.instruction(&Instruction::I32Const(elem as i32));
        func.instruction(&Instruction::I32Mul);
    }
    if extra != 0 {
        func.instruction(&Instruction::I32Const(extra as i32));
        func.instruction(&Instruction::I32Add);
    }
}

/// #625: THE heap allocator, `__alloc(size: i32) -> i32` (exported: the hosts call it too). `size` is
/// UNSIGNED. The request's end is computed in i64, so it cannot wrap:
///   (1) `end = old + size > HEAP_LIMIT` -> fail (a 32-bit pointer cannot reach it);
///   (2) `end` past the current memory -> `memory.grow` by `ceil((end - mem) / 65536)` pages; a refused
///       grow (`-1`: the host's cap, the 4 GiB maximum, host OOM) -> fail;
///   (3) only then `__heap_ptr = end`, and the old pointer is returned.
/// Fail = [`emit_heap_exhausted`] (`__heap_ptr` unchanged). The fast path (no growth) is one i64 add
/// and two compares; the grow arm runs as rarely as before.
pub(crate) fn alloc_function(ovf_global_idx: u32) -> Function {
    use wasm_encoder::BlockType;
    if alloc_wrap() {
        return alloc_function_wrapping();
    }
    // params: 0 = size; locals: 1 = old (i32), 2 = end (i64), 3 = memory bytes (i64)
    let (size, old, end, mem) = (0u32, 1u32, 2u32, 3u32);
    let mut func = Function::new(vec![(1, ValType::I32), (2, ValType::I64)]);
    func.instruction(&Instruction::GlobalGet(0));
    func.instruction(&Instruction::LocalTee(old));
    func.instruction(&Instruction::I64ExtendI32U);
    func.instruction(&Instruction::LocalGet(size));
    func.instruction(&Instruction::I64ExtendI32U);
    func.instruction(&Instruction::I64Add);
    func.instruction(&Instruction::LocalTee(end));
    if !alloc_no_limit() {
        // (1)
        func.instruction(&Instruction::I64Const(abi::HEAP_LIMIT as i64));
        func.instruction(&Instruction::I64GtU);
        func.instruction(&Instruction::If(BlockType::Empty));
        emit_heap_exhausted(ovf_global_idx, &mut func);
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(end));
    }
    // (2) end > memory.size * 65536 (in i64: 65536 pages is 2**32 bytes)
    func.instruction(&Instruction::MemorySize(0));
    func.instruction(&Instruction::I64ExtendI32U);
    func.instruction(&Instruction::I64Const(16));
    func.instruction(&Instruction::I64Shl);
    func.instruction(&Instruction::LocalTee(mem));
    func.instruction(&Instruction::I64GtU);
    func.instruction(&Instruction::If(BlockType::Empty));
    func.instruction(&Instruction::LocalGet(end));
    func.instruction(&Instruction::LocalGet(mem));
    func.instruction(&Instruction::I64Sub);
    func.instruction(&Instruction::I64Const(65535));
    func.instruction(&Instruction::I64Add);
    func.instruction(&Instruction::I64Const(16));
    func.instruction(&Instruction::I64ShrU);
    func.instruction(&Instruction::I32WrapI64);
    func.instruction(&Instruction::MemoryGrow(0));
    if alloc_grow_ignored() {
        func.instruction(&Instruction::Drop);
    } else {
        func.instruction(&Instruction::I32Const(-1));
        func.instruction(&Instruction::I32Eq);
        func.instruction(&Instruction::If(BlockType::Empty));
        emit_heap_exhausted(ovf_global_idx, &mut func);
        func.instruction(&Instruction::End);
    }
    func.instruction(&Instruction::End);
    // (3)
    func.instruction(&Instruction::LocalGet(end));
    func.instruction(&Instruction::I32WrapI64);
    func.instruction(&Instruction::GlobalSet(crate::status_globals::HEAP_GLOBAL));
    func.instruction(&Instruction::LocalGet(old));
    func.instruction(&Instruction::End);
    func
}

/// #625 test module (`heap_alloc_controls`): [`alloc_function`] at function 0 (`__alloc`), plus one
/// `sized_<i>(count) -> i32` per `(elem, extra)` pair ([`emit_sized_bytes`], then `__alloc`). Globals:
/// 0 = `__heap_ptr` (1024), 1 = `__ovf`; one memory page, no maximum.
#[cfg(test)]
pub(crate) fn heap_control_module(pairs: &[(u32, u32)]) -> Vec<u8> {
    let mut types = TypeSection::new();
    types.ty().function([ValType::I32], [ValType::I32]);
    let mut funcs = FunctionSection::new();
    let mut code = CodeSection::new();
    funcs.function(0);
    code.function(alloc_function(1).encoder());
    for &(elem, extra) in pairs {
        funcs.function(0);
        let mut f = Function::new(vec![]);
        emit_sized_bytes(1, 0, elem, extra, &mut f);
        f.instruction(&Instruction::Call(0));
        f.instruction(&Instruction::End);
        code.function(f.encoder());
    }
    let mut mems = MemorySection::new();
    mems.memory(MemoryType {
        minimum: 1,
        maximum: None,
        memory64: false,
        shared: false,
        page_size_log2: None,
    });
    let mut globals = GlobalSection::new();
    for init in [1024, 0] {
        globals.global(
            GlobalType {
                val_type: ValType::I32,
                mutable: true,
                shared: false,
            },
            &ConstExpr::i32_const(init),
        );
    }
    let mut ex = ExportSection::new();
    ex.export("__alloc", ExportKind::Func, 0);
    for i in 0..pairs.len() {
        ex.export(&format!("sized_{i}"), ExportKind::Func, 1 + i as u32);
    }
    ex.export("memory", ExportKind::Memory, 0);
    ex.export("__heap_ptr", ExportKind::Global, 0);
    ex.export("__ovf", ExportKind::Global, 1);
    let mut m = WasmModule::new();
    m.section(&types)
        .section(&funcs)
        .section(&mems)
        .section(&globals)
        .section(&ex)
        .section(&code);
    let bytes = m.finish();
    wasmparser::Validator::new()
        .validate_all(&bytes)
        .expect("the control module validates");
    bytes
}

/// G3 C8 (PLAN_wasm_gate_g3 §2 C8): CPython `list_repeat`'s count bound, the ONE out-of-line
/// helper every non-frozen list-repeat site calls: `__rep_bound(n: i64, len: i32, max: i32) -> i64`,
/// `max` the largest element count whose allocation fits an i32. Evaluated BEFORE anything is
/// allocated or narrowed:
///   (1) `n <= 0 or len == 0` -> 0 (the empty list);
///   (2) `n > i64::MAX / len` (the DIVISION form: it cannot wrap) -> out of range;
///   (3) the now-exact `len * n` above `max` -> out of range.
/// Out of range sets `__ovf = abi::OVF_LIST_REPEAT` and returns 0 (the discarded result is an
/// empty list). Channel O: the npm glue's JS twin answers; pip does NOT rerun the CPython body for
/// `__ovf` -- it raises a loud list-repeat OverflowError (CPython raises MemoryError: the documented
/// LOUD kind row, #565 owns the MemoryError kind).
/// Otherwise it returns `n`, which (3) holds `<= i32::MAX`, so the caller's v0.2.9 `i32.wrap_i64` +
/// `max(0, n)` clamp are exact.
pub(crate) fn rep_bound_function(ovf_global_idx: u32) -> Function {
    use wasm_encoder::BlockType;
    let mut func = Function::new(vec![]);
    let (n, len, max) = (0u32, 1u32, 2u32);
    func.instruction(&Instruction::LocalGet(n));
    func.instruction(&Instruction::I64Const(0));
    func.instruction(&Instruction::I64LeS);
    func.instruction(&Instruction::LocalGet(len));
    func.instruction(&Instruction::I32Eqz);
    func.instruction(&Instruction::I32Or);
    func.instruction(&Instruction::If(BlockType::Empty));
    func.instruction(&Instruction::I64Const(0));
    func.instruction(&Instruction::Return);
    func.instruction(&Instruction::End);
    if list_repeat_mul_bound() {
        // MUTANT: the bound tested on a WRAPPING product (the B4 defect)
        func.instruction(&Instruction::LocalGet(n));
        func.instruction(&Instruction::LocalGet(len));
        func.instruction(&Instruction::I64ExtendI32U);
        func.instruction(&Instruction::I64Mul);
        func.instruction(&Instruction::LocalGet(max));
        func.instruction(&Instruction::I64ExtendI32U);
        func.instruction(&Instruction::I64GtS);
    } else {
        // (2) n > i64::MAX / len  (len >= 1 here)
        func.instruction(&Instruction::LocalGet(n));
        func.instruction(&Instruction::I64Const(i64::MAX));
        func.instruction(&Instruction::LocalGet(len));
        func.instruction(&Instruction::I64ExtendI32U);
        func.instruction(&Instruction::I64DivU);
        func.instruction(&Instruction::I64GtS);
        // (3) len * n (exact after (2); the `or` evaluates it anyway, its value is then
        // irrelevant) > max
        func.instruction(&Instruction::LocalGet(n));
        func.instruction(&Instruction::LocalGet(len));
        func.instruction(&Instruction::I64ExtendI32U);
        func.instruction(&Instruction::I64Mul);
        func.instruction(&Instruction::LocalGet(max));
        func.instruction(&Instruction::I64ExtendI32U);
        func.instruction(&Instruction::I64GtS);
        func.instruction(&Instruction::I32Or);
    }
    func.instruction(&Instruction::If(BlockType::Empty));
    // channel O, set directly (never `suppress_ovf`-suppressed: this is not an array slot), with
    // the list-repeat cause value (truthy like every `__ovf`; a twinless host names the cause)
    func.instruction(&Instruction::I32Const(abi::OVF_LIST_REPEAT));
    func.instruction(&Instruction::GlobalSet(ovf_global_idx));
    func.instruction(&Instruction::I64Const(0));
    func.instruction(&Instruction::Return);
    func.instruction(&Instruction::End);
    func.instruction(&Instruction::LocalGet(n));
    func.instruction(&Instruction::End);
    func
}

/// E2.2 control (a): the codec is not collected for engine modules (the pre-E2 rule), so a formatting engine kernel
/// meets the ICE arm of the codec piece instead of a linked `num_format`.
#[cfg(feature = "test-faults")]
fn engine_codec_unlinked() -> bool {
    crate::test_faults::active().as_deref() == Some("engine_codec_unlinked")
}
#[cfg(not(feature = "test-faults"))]
#[inline]
fn engine_codec_unlinked() -> bool {
    false
}

/// The code the ledger records for a write: the written code, except under the test fault
/// `err_ledger_mislabel` (a control: the ledger claims a code the bytes do not carry).
fn ledger_code(code: i32, _prov: &crate::err_ledger::RaiseProv) -> i32 {
    #[cfg(feature = "test-faults")]
    if crate::test_faults::active().as_deref() == Some("err_ledger_mislabel") {
        return code + 1;
    }
    code
}
