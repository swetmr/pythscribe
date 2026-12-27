//! #493a A3 (A-M3b, plan 4.1 / 4.2): the emitter side of THE scalar op table
//! (`crate::numrepr_table`). Every scalar entry point of a NON-frozen function — `emit_binop`
//! (and so every augmented assignment), `emit_comparison_op` (every chained-compare link),
//! `emit_list_compare`'s element compare, `emit_unaryop`, the `int`/`float`/`abs`/`pow` builtin
//! arms of `emit_call` and `emit_math_call` — looks its cell up HERE and lowers it by the cell's
//! `lowering`; a `Refuse` entry refuses the function (`refuse_at_emit`, the drain moves it to the
//! CPython/JS path). #493b Mb1a: every function reaches this module (the #493a A5 frozen arm and
//! its v0.2.9 lowering are deleted); an operand of an ELEMENT repr is dispatched first, to the
//! element cells of `numrepr_np`.
//!
//! The #534-INDEPENDENT guards of A-M3b live here, each wrapping the CURRENT value source (the
//! host import, which #534 C4 / A-M3c replaces with the in-WASM CR routine):
//!   * D5p — the ordered special-value guard sequence of float `**`, the builtin `pow` (D10) and
//!     `math.pow` (C.23), with C.19's channel R `complex-result` (the first emitter of
//!     `__refuse`) and the `**` overflow sub-row;
//!   * D5b — the `math.*` domain / overflow raises (C.10);
//!   * `0 ** -k` → ZeroDivisionError for the exact Int `**` cell (C.11).
//!
//! This module is a CHILD of `emit` (`#[path]`), so it sees the emitter's private fields.

use pyths_hir::GenRaise;
use pyths_syntax::ast::Expr;
use pyths_syntax::operators::{BinOp, UnaryOp};
use pyths_syntax::span::Span;
use wasm_encoder::{BlockType, Instruction, ValType};

use super::numrepr::DivCell;
use super::{FuncContext, Function, WasmEmitter};
use crate::numrepr_table::{self as table, Cell, Entry, Lowering, Sc};
use crate::types::WasmType;

// ------------------------------------------------------------------------------------------------
// Paired-control mutants (validation d′): each restores ONE pre-fix defect. `cfg(test)`:
// thread-local, flipped only by `numrepr_controls_m3b`; a `test-faults` build: the same-named
// codegen fault (`pyths --test-fault NAME`, `crate::test_faults::CODEGEN_FAULTS`), so the
// shipped-path controls run through the real `pyths`. A shipped binary has neither.
// ------------------------------------------------------------------------------------------------
macro_rules! a3_mutant {
    ($($flag:ident => $fname:ident, $fault:literal;)*) => {
        #[cfg(test)]
        thread_local! {
            $(pub(crate) static $flag: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };)*
        }
        $(
            #[cfg(test)]
            pub(crate) fn $fname() -> bool {
                $flag.with(|c| c.get())
            }
            #[cfg(all(not(test), feature = "test-faults"))]
            pub(crate) fn $fname() -> bool {
                crate::test_faults::active().as_deref() == Some($fault)
            }
            #[cfg(all(not(test), not(feature = "test-faults")))]
            #[inline]
            pub(crate) fn $fname() -> bool {
                false
            }
        )*
    };
}
a3_mutant!(
    // NC36 (a): D5p step 2's `y is nan` test dropped (`1.0 ** nan` reaches the host: nan).
    POW_NAN_STEP_DROPPED => pow_nan_step_dropped, "nc36a_pow_nan_step_dropped";
    // NC36 (b): step 5's zero-base test moved before step 3 (`0.0 ** -inf` raises).
    POW_ZERO_BASE_EARLY => pow_zero_base_early, "nc36b_pow_zero_base_early";
    // NC36 (c): the overflow test dropped from the negative-base branch (`(-1e308) ** 1.5` refuses).
    POW_NEG_OVF_DROPPED => pow_neg_ovf_dropped, "nc36c_pow_neg_overflow_dropped";
    // NC48 (TO-A2): C.4 sends every operand down the exact path (no exact-conversion test).
    IDIV_NO_EXACT_TEST => idiv_no_exact_test, "nc48_idiv_no_exact_test";
    // NC28: the RUNTIME table override — `add(Int,Int)` lowered to channel R and
    // `truediv(Int,Int)` to channel O, on every operand.
    NC28_TABLE_OVERRIDE => nc28_table_override, "nc28_table_override";
    // C.10 control: the D5b `math.*` guards dropped (the v0.2.9 host NaN / inf values).
    MATH_GUARDS_OFF => math_guards_off, "math_guards_off";
    // C.11 control: `0 ** -k` takes channel O again (the v0.2.9 `__ovf`, wrong kind on pip).
    INT_POW_ZERO_BASE_OVF => int_pow_zero_base_ovf, "int_pow_zero_base_ovf";
    // the engine's NaN arms dropped: a NaN operand of a correctly rounded routine / of `**` gives the routines'
    // canonical NaN again (the scalar path's contract), not CPython's operand
    ENGINE_LIBM_NAN_DROPPED => engine_libm_nan_dropped, "engine_libm_nan_dropped";
);

/// The quiet bit of a binary64 NaN (a C library returns a signalling NaN operand quietened).
pub(crate) const QUIET_NAN_BIT: i64 = 0x0008_0000_0000_0000;

/// Push `local` with its quiet bit set (a NaN operand as the C library returns it).
pub(crate) fn emit_quietened(local: u32, func: &mut Function) {
    func.instruction(&Instruction::LocalGet(local));
    func.instruction(&Instruction::I64ReinterpretF64);
    func.instruction(&Instruction::I64Const(QUIET_NAN_BIT));
    func.instruction(&Instruction::I64Or);
    func.instruction(&Instruction::F64ReinterpretI64);
}

/// The flavour of the D5p sequence: the `**` operator / builtin `pow`, or `math.pow`.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(crate) enum PowFlavor {
    Operator,
    Math,
}

impl WasmEmitter {
    /// The `--emit-numrepr-trace` row of a dispatched cell (the top-level owner, the node span).
    pub(super) fn trace_cell(&self, c: &Cell, span: Span) {
        self.numrepr_trace.borrow_mut().push((
            self.rejection_owner(),
            span.start,
            span.end,
            c.id.clone(),
        ));
    }

    /// The scalar entry of `op` over two operand WASM types, if both are scalar reprs.
    pub(super) fn a3_binary_entry(
        &self,
        op: BinOp,
        lt: &WasmType,
        rt: &WasmType,
    ) -> Option<&'static Entry> {
        let (l, r) = (Sc::of_wasm(lt)?, Sc::of_wasm(rt)?);
        table::entry(table::binop_token(op)?, &[l, r])
    }

    /// A3 dispatch of a binary operator (also every comparison link and `**`/builtin `pow`):
    /// `true` when the table answered (the cell is emitted, or the function refused).
    #[allow(clippy::too_many_arguments)]
    pub(super) fn emit_a3_binop(
        &self,
        op: BinOp,
        left: &Expr,
        right: &Expr,
        lt: &WasmType,
        rt: &WasmType,
        span: Span,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> bool {
        let Some(entry) = self.a3_binary_entry(op, lt, rt) else {
            return false;
        };
        let c = match entry {
            // #515 r4 control (`OP_TABLE_EMIT_OFF`): the emitter's table gate reverted — a Refuse
            // row falls to the operator PRIMITIVES, whose own refuse arms must answer.
            Entry::Refuse { .. } if super::op_table_emit_off() => return false,
            Entry::Refuse { reason, .. } => {
                self.refuse_at_emit(reason.clone(), func);
                return true;
            }
            Entry::Cell(c) => c,
        };
        self.trace_cell(c, span);
        match c.lowering {
            Lowering::Logic | Lowering::LogicTruth => {
                self.emit_logic(op, left, right, lt, rt, ctx, func);
                return true;
            }
            Lowering::CmpMixed if !super::mixed_cmp_naive() => {
                self.emit_expr(left, ctx, func);
                self.emit_expr(right, ctx, func);
                self.emit_mixed_int_float_cmp(op, *lt == WasmType::I64, ctx, func);
                return true;
            }
            _ => {}
        }
        // NC5 mutant (`MIXED_CMP_NAIVE`): the mixed compare through f64 (the v0.2.9 lowering).
        let ot = match c.lowering {
            Lowering::CmpMixed => Some(WasmType::F64),
            _ => c.operand_repr.map(Sc::wasm),
        };
        self.emit_expr(left, ctx, func);
        if let Some(t) = &ot {
            if lt != t {
                self.emit_convert(lt, t, func);
            }
        }
        self.emit_expr(right, ctx, func);
        if let Some(t) = &ot {
            if rt != t {
                self.emit_convert(rt, t, func);
            }
        }
        self.emit_a3_binary_on_stack(c, op, ctx, func);
        true
    }

    /// The lowering of a binary cell over its two (already converted) operands on the stack.
    pub(super) fn emit_a3_binary_on_stack(
        &self,
        c: &Cell,
        op: BinOp,
        ctx: &FuncContext,
        func: &mut Function,
    ) {
        match c.lowering {
            Lowering::IntChecked if nc28_table_override() && op == BinOp::Add => {
                // NC28: an in-domain cell sent to channel R.
                func.instruction(&Instruction::Drop);
                func.instruction(&Instruction::Drop);
                self.emit_refuse(1, func);
                func.instruction(&Instruction::I64Const(0));
            }
            Lowering::IntChecked
            | Lowering::IntBits
            | Lowering::IntShift
            | Lowering::IntFloorDiv
            | Lowering::IntMod => self.emit_num_op_on_stack(op, &WasmType::I64, ctx, func),
            Lowering::FloatArith => self.emit_num_op_on_stack(op, &WasmType::F64, ctx, func),
            Lowering::IntPow => self.emit_checked_i64_pow(true, ctx, func),
            Lowering::IntTrueDiv if nc28_table_override() => {
                // NC28: an in-domain cell sent to channel O.
                self.emit_div_cell(DivCell::IntTrueDiv, ctx, func);
                func.instruction(&Instruction::I32Const(1));
                func.instruction(&Instruction::GlobalSet(self.ovf_global_idx));
            }
            Lowering::IntTrueDiv => self.emit_div_cell(DivCell::IntTrueDiv, ctx, func),
            Lowering::FloatTrueDiv => self.emit_div_cell(DivCell::FloatTrueDiv, ctx, func),
            Lowering::FloatFloorDiv => self.emit_div_cell(DivCell::FloatFloorDiv, ctx, func),
            Lowering::FloatMod => self.emit_div_cell(DivCell::FloatMod, ctx, func),
            Lowering::FloatPow => self.emit_pow_d5p(PowFlavor::Operator, ctx, func),
            Lowering::BoolBits => {
                func.instruction(&match op {
                    BinOp::BitAnd => Instruction::I32And,
                    BinOp::BitOr => Instruction::I32Or,
                    _ => Instruction::I32Xor,
                });
            }
            Lowering::CmpInt => self.emit_cmp_instr(op, &WasmType::I64, func),
            Lowering::CmpFloat | Lowering::CmpMixed => {
                self.emit_cmp_instr(op, &WasmType::F64, func)
            }
            other => self.refuse_at_emit(
                format!(
                    "[A3 {}] the lowering `{}` is not a binary lowering; function stays on the \
                     CPython/JS path",
                    c.id,
                    other.name()
                ),
                func,
            ),
        }
    }

    /// A3 dispatch of a unary operator over a scalar operand: `true` when the table answered.
    pub(super) fn emit_a3_unaryop(
        &self,
        op: UnaryOp,
        operand: &Expr,
        ot: &WasmType,
        span: Span,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> bool {
        let Some(s) = Sc::of_wasm(ot) else {
            return false;
        };
        let Some(entry) = table::entry(table::unop_token(op), &[s]) else {
            return false;
        };
        let c = match entry {
            Entry::Refuse { .. } if super::op_table_emit_off() => return false,
            Entry::Refuse { reason, .. } => {
                self.refuse_at_emit(reason.clone(), func);
                return true;
            }
            Entry::Cell(c) => c,
        };
        self.trace_cell(c, span);
        match c.lowering {
            Lowering::BoolUnary => {
                if op == UnaryOp::Neg {
                    func.instruction(&Instruction::I64Const(0));
                }
                self.emit_expr(operand, ctx, func);
                func.instruction(&Instruction::I64ExtendI32U);
                match op {
                    UnaryOp::Neg => {
                        func.instruction(&Instruction::I64Sub);
                    }
                    UnaryOp::BitNot => {
                        func.instruction(&Instruction::I64Const(-1));
                        func.instruction(&Instruction::I64Xor);
                    }
                    _ => {}
                }
            }
            Lowering::NegInt => {
                // Constant-fold a negated literal (the only spelling of -2^63).
                if let pyths_syntax::ast::ExprKind::IntLiteral(n) = &operand.kind {
                    func.instruction(&Instruction::I64Const((-*n) as i64));
                    return true;
                }
                // #358: -i64::MIN overflows: channel O (the exact twin).
                let a = ctx.ck_i64[0];
                self.emit_expr(operand, ctx, func);
                func.instruction(&Instruction::LocalTee(a));
                func.instruction(&Instruction::I64Const(i64::MIN));
                func.instruction(&Instruction::I64Eq);
                func.instruction(&Instruction::If(BlockType::Empty));
                self.emit_set_ovf(func);
                func.instruction(&Instruction::End);
                func.instruction(&Instruction::I64Const(0));
                func.instruction(&Instruction::LocalGet(a));
                func.instruction(&Instruction::I64Sub);
            }
            Lowering::NegFloat => {
                self.emit_expr(operand, ctx, func);
                super::emit_f64_neg(func);
            }
            Lowering::Identity => self.emit_expr(operand, ctx, func),
            Lowering::InvertInt => {
                self.emit_expr(operand, ctx, func);
                func.instruction(&Instruction::I64Const(-1));
                func.instruction(&Instruction::I64Xor);
            }
            Lowering::Not => {
                self.emit_expr(operand, ctx, func);
                self.emit_truthiness(ot, func);
                func.instruction(&Instruction::I32Eqz);
            }
            other => self.refuse_at_emit(
                format!(
                    "[A3 {}] the lowering `{}` is not a unary lowering; function stays on the \
                     CPython/JS path",
                    c.id,
                    other.name()
                ),
                func,
            ),
        }
        true
    }

    /// A3 dispatch of a one-argument numeric builtin (`int`, `float`, `abs`) over a scalar
    /// argument: `true` when the table answered.
    pub(super) fn emit_a3_builtin1(
        &self,
        name: &'static str,
        arg: &Expr,
        at: &WasmType,
        span: Span,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> bool {
        let Some(s) = Sc::of_wasm(at) else {
            return false;
        };
        let Some(entry) = table::entry(name, &[s]) else {
            return false;
        };
        let c = match entry {
            Entry::Refuse { reason, .. } => {
                self.refuse_at_emit(reason.clone(), func);
                return true;
            }
            Entry::Cell(c) => c,
        };
        self.trace_cell(c, span);
        self.emit_expr(arg, ctx, func);
        match c.lowering {
            Lowering::Identity => {}
            Lowering::IntOfBool => {
                func.instruction(&Instruction::I64ExtendI32S);
            }
            Lowering::IntOfFloat => self.emit_float_to_int_cell(ctx, func),
            Lowering::FloatOfInt => {
                func.instruction(&Instruction::F64ConvertI64S);
            }
            Lowering::FloatOfBool => {
                func.instruction(&Instruction::F64ConvertI32S);
            }
            Lowering::AbsFloat => {
                super::emit_f64_abs(func);
            }
            Lowering::AbsBool => {
                func.instruction(&Instruction::I64ExtendI32U);
            }
            Lowering::AbsInt => {
                // #358: abs(i64::MIN) is not representable: channel O.
                let a = ctx.ck_i64[0];
                func.instruction(&Instruction::LocalTee(a));
                func.instruction(&Instruction::I64Const(i64::MIN));
                func.instruction(&Instruction::I64Eq);
                func.instruction(&Instruction::If(BlockType::Empty));
                self.emit_set_ovf(func);
                func.instruction(&Instruction::End);
                func.instruction(&Instruction::LocalGet(a));
                func.instruction(&Instruction::I64Const(0));
                func.instruction(&Instruction::LocalGet(a));
                func.instruction(&Instruction::I64Sub);
                func.instruction(&Instruction::LocalGet(a));
                func.instruction(&Instruction::I64Const(0));
                func.instruction(&Instruction::I64GeS);
                func.instruction(&Instruction::Select);
            }
            other => self.refuse_at_emit(
                format!(
                    "[A3 {}] the lowering `{}` is not a builtin lowering; function stays on the \
                     CPython/JS path",
                    c.id,
                    other.name()
                ),
                func,
            ),
        }
        true
    }

    /// A3 (C.10 / C.23): a NON-frozen `math.*` call over scalar arguments, by its cell. `false`
    /// when an argument is not a scalar (the typed check refused the function; the caller's
    /// backstop answers).
    pub(super) fn emit_a3_math_call(
        &self,
        canonical: &str,
        args: &[Expr],
        span: Span,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> bool {
        let Some(tok) = table::math_token(canonical) else {
            return false;
        };
        let reprs: Option<Vec<Sc>> = args
            .iter()
            .map(|a| Sc::of_wasm(&self.expr_type(a, ctx)))
            .collect();
        let Some(reprs) = reprs else {
            return false;
        };
        let Some(entry) = table::entry(tok, &reprs) else {
            return false;
        };
        let c = match entry {
            Entry::Refuse { reason, .. } => {
                self.refuse_at_emit(reason.clone(), func);
                return true;
            }
            Entry::Cell(c) => c,
        };
        self.trace_cell(c, span);
        if c.lowering == Lowering::MathFloorCeil {
            // C.9 keeps its own cell emitter (`emit_math_call`'s int arm).
            return false;
        }
        // C.9b: every argument converts exactly to f64 (CPython's own `float(int)`).
        for a in args {
            let at = self.expr_type(a, ctx);
            self.emit_expr(a, ctx, func);
            if at != WasmType::F64 {
                self.emit_convert(&at, &WasmType::F64, func);
            }
        }
        match c.lowering {
            Lowering::MathPow => self.emit_pow_d5p(PowFlavor::Math, ctx, func),
            Lowering::MathHost => self.emit_math_host_guarded(canonical, args.len(), ctx, func),
            other => self.refuse_at_emit(
                format!(
                    "[A3 {}] the lowering `{}` is not a math lowering; function stays on the \
                     CPython/JS path",
                    c.id,
                    other.name()
                ),
                func,
            ),
        }
        true
    }

    /// The value source of a math function in an A3 cell (D5p's `pow`, the D5b `math.*`). Since
    /// #534 C1-C3 it is NOT a host import: every callee comes from the ONE lowering authority
    /// `try_math_call_instruction` (non-frozen: the spliced correctly rounded `crm:<f>` placeholder
    /// or a native instruction; an A3 cell is never emitted in a frozen function). The name keeps
    /// the table's `Lowering::MathHost` (the cell's lowering class, not its value source).
    fn emit_math_host(&self, canonical: &str, func: &mut Function) {
        match self.try_math_call_instruction(canonical) {
            Some(ins) => {
                super::emit_math_value_instruction(func, &ins);
            }
            // An engine module keeps the `pow` placeholder only when a float `**` / `math.pow` is lowered
            // (`engine_needs_pow`): this is the ONE value-source point of every A3 cell, so the probe pass
            // records the need here.
            None if canonical == "pow" && self.engine.is_some() => self.engine_pow_missing(func),
            // any other routine an engine module did not register: refuse the kernel, never panic
            None if self.engine.is_some() => self.refuse_at_emit(
                format!(
                    "{} `{canonical}` reached the lowering without its in-module routine; refused on the \
                     engine path",
                    crate::engine::OP_TAG
                ),
                func,
            ),
            None => panic!("math callee not registered (crm placeholder): {canonical}"),
        }
    }

    /// One channel-E raise of a cell (recorded for the D5c(iii) gate, like every raise cell).
    /// #565: `site` names the generated-raise entry (CPython's class and message for this cell).
    fn emit_cell_raise(&self, site: GenRaise, ctx: &FuncContext, func: &mut Function) {
        self.raise_cell_sites
            .borrow_mut()
            .push((self.rejection_owner(), ctx.in_try()));
        self.emit_generated_raise(site, ctx, func);
    }

    /// Channel R (C.19): set the exported `__refuse` reason, then trap. Never an `__err_code`
    /// value, so no handler (not even `except Exception`) can swallow it (C.21).
    pub(super) fn emit_refuse(&self, reason_code: i32, func: &mut Function) {
        assert!(
            self.needs_refuse,
            "internal compiler error: a channel-R site was emitted in `{}` but the module's `needs_refuse` scan \
             did not cover it",
            self.cur_func.borrow()
        );
        func.instruction(&Instruction::I32Const(reason_code));
        func.instruction(&Instruction::GlobalSet(self.refuse_global_idx));
        func.instruction(&Instruction::Unreachable);
    }

    /// C.10 / D5b: the guarded host `math.*` call, the f64 argument(s) on the stack.
    fn emit_math_host_guarded(
        &self,
        canonical: &str,
        arity: usize,
        ctx: &FuncContext,
        func: &mut Function,
    ) {
        // The engine's NaN arm (an engine kernel only; the scalar path keeps the routines' canonical NaN, its TRUST
        // contract): CPython's `math_1` / `math_2` hand a NaN operand to the C library, which returns that operand
        // (glibc: quietened, except `log` / `log2` / `log10`, which return it as it is; `atan2` of two NaNs the
        // second). The correctly rounded routines return the canonical NaN, so the operand is selected here.
        let nan_arm = self.engine.is_some() && !engine_libm_nan_dropped();
        if arity == 2 && canonical == "atan2" && nan_arm && !math_guards_off() {
            let (y, x) = (ctx.ck_f64[0], ctx.ck_f64[1]);
            func.instruction(&Instruction::LocalSet(x));
            func.instruction(&Instruction::LocalSet(y));
            let f64r = BlockType::Result(ValType::F64);
            func.instruction(&Instruction::LocalGet(x));
            func.instruction(&Instruction::LocalGet(x));
            func.instruction(&Instruction::F64Ne);
            func.instruction(&Instruction::If(f64r));
            emit_quietened(x, func);
            func.instruction(&Instruction::Else);
            func.instruction(&Instruction::LocalGet(y));
            func.instruction(&Instruction::LocalGet(y));
            func.instruction(&Instruction::F64Ne);
            func.instruction(&Instruction::If(f64r));
            emit_quietened(y, func);
            func.instruction(&Instruction::Else);
            func.instruction(&Instruction::LocalGet(y));
            func.instruction(&Instruction::LocalGet(x));
            self.emit_math_host(canonical, func);
            func.instruction(&Instruction::End);
            func.instruction(&Instruction::End);
            return;
        }
        if arity != 1 || math_guards_off() {
            self.emit_math_host(canonical, func);
            return;
        }
        let (x, v) = (ctx.ck_f64[0], ctx.ck_f64[1]);
        func.instruction(&Instruction::LocalSet(x));
        // only the correctly rounded routines decide a NaN result themselves (`fabs` clears the sign, `sqrt` is the
        // IEEE instruction: both are CPython's already)
        let nan_arm = nan_arm
            && matches!(
                canonical,
                "exp" | "log" | "log2" | "log10" | "sin" | "cos" | "tan" | "asin" | "acos" | "atan"
            );
        if nan_arm {
            func.instruction(&Instruction::LocalGet(x));
            func.instruction(&Instruction::LocalGet(x));
            func.instruction(&Instruction::F64Ne);
            func.instruction(&Instruction::If(BlockType::Result(ValType::F64)));
            if matches!(canonical, "log" | "log2" | "log10") {
                func.instruction(&Instruction::LocalGet(x));
            } else {
                emit_quietened(x, func);
            }
            func.instruction(&Instruction::Else);
        }
        let pre: Option<&[Instruction]> = match canonical {
            "sqrt" => Some(&[
                Instruction::LocalGet(x),
                Instruction::F64Const(0.0),
                Instruction::F64Lt,
            ]),
            "log" | "log2" | "log10" => Some(&[
                Instruction::LocalGet(x),
                Instruction::F64Const(0.0),
                Instruction::F64Le,
            ]),
            "sin" | "cos" | "tan" => Some(&[
                Instruction::LocalGet(x),
                Instruction::F64Abs,
                Instruction::F64Const(f64::INFINITY),
                Instruction::F64Eq,
            ]),
            "asin" | "acos" => Some(&[
                Instruction::LocalGet(x),
                Instruction::F64Abs,
                Instruction::F64Const(1.0),
                Instruction::F64Gt,
            ]),
            _ => None,
        };
        if let Some(test) = pre {
            for ins in test {
                func.instruction(ins);
            }
            func.instruction(&Instruction::If(BlockType::Empty));
            // 3.14's `math_1` formats the operand into the text (`expected a nonnegative input, got -1.0`)
            self.emit_cell_raise(GenRaise::MathValueDomain, ctx, func);
            func.instruction(&Instruction::End);
        }
        func.instruction(&Instruction::LocalGet(x));
        self.emit_math_host(canonical, func);
        if canonical == "exp" {
            // a FINITE argument with an infinite result overflows (exp(inf) = inf does not).
            func.instruction(&Instruction::LocalTee(v));
            func.instruction(&Instruction::F64Abs);
            func.instruction(&Instruction::F64Const(f64::INFINITY));
            func.instruction(&Instruction::F64Eq);
            func.instruction(&Instruction::LocalGet(x));
            func.instruction(&Instruction::F64Abs);
            func.instruction(&Instruction::F64Const(f64::INFINITY));
            func.instruction(&Instruction::F64Lt);
            func.instruction(&Instruction::I32And);
            func.instruction(&Instruction::If(BlockType::Empty));
            self.emit_cell_raise(GenRaise::MathRange, ctx, func);
            func.instruction(&Instruction::End);
            func.instruction(&Instruction::LocalGet(v));
        }
        if nan_arm {
            func.instruction(&Instruction::End);
        }
    }

    /// `fin := y != 0 && x, y not nan && |x|, |y| finite` (the D5p step-5 domain).
    fn emit_pow_fin(&self, x: u32, y: u32, func: &mut Function) {
        for ins in [
            Instruction::LocalGet(y),
            Instruction::F64Const(0.0),
            Instruction::F64Ne,
            Instruction::LocalGet(x),
            Instruction::LocalGet(x),
            Instruction::F64Eq,
            Instruction::I32And,
            Instruction::LocalGet(y),
            Instruction::LocalGet(y),
            Instruction::F64Eq,
            Instruction::I32And,
            Instruction::LocalGet(x),
            Instruction::F64Abs,
            Instruction::F64Const(f64::INFINITY),
            Instruction::F64Ne,
            Instruction::I32And,
            Instruction::LocalGet(y),
            Instruction::F64Abs,
            Instruction::F64Const(f64::INFINITY),
            Instruction::F64Ne,
            Instruction::I32And,
        ] {
            func.instruction(&ins);
        }
    }

    /// C.23 / C.19 / C.11 (requirements D5p): THE ordered special-value guard sequence of float
    /// `**` (every Float/Int/Bool × Float and Float × Int/Bool form), the builtin `pow` (D10) and
    /// `math.pow` (`flavor`), over `[x, y]` (f64) on the stack, leaving the f64 result. Steps 1–4
    /// are total and never raise (`0.0 ** -inf` = inf, `(-inf) ** 0.5` = inf); step 5 decides the
    /// finite × finite errors in CPython's order, then the value source: the correctly rounded
    /// CORE-MATH `pow` (#534, through `emit_math_host` -> `try_math_call_instruction`).
    pub(super) fn emit_pow_d5p(&self, flavor: PowFlavor, ctx: &FuncContext, func: &mut Function) {
        let (x, y, v) = (ctx.ck_f64[0], ctx.ck_f64[1], ctx.lg_tmp[2]);
        let f64r = BlockType::Result(ValType::F64);
        let i32r = BlockType::Result(ValType::I32);
        func.instruction(&Instruction::LocalSet(y));
        func.instruction(&Instruction::LocalSet(x));
        // `float_pow`'s "zero to a negative power" vs `math_pow_impl`'s EDOM "math domain error"
        let zero_class = match flavor {
            PowFlavor::Operator => GenRaise::ZeroNegPow,
            PowFlavor::Math => GenRaise::MathDomain,
        };
        // 5a: x == 0 and y < 0 (finite y; `0.0 ** -inf` is step 3's inf, never a raise).
        if pow_zero_base_early() {
            // NC36 (b): the zero-base test before step 3 (no step-5 domain restriction).
            func.instruction(&Instruction::I32Const(1));
        } else {
            self.emit_pow_fin(x, y, func);
        }
        for ins in [
            Instruction::LocalGet(x),
            Instruction::F64Const(0.0),
            Instruction::F64Eq,
            Instruction::I32And,
            Instruction::LocalGet(y),
            Instruction::F64Const(0.0),
            Instruction::F64Lt,
            Instruction::I32And,
            Instruction::If(BlockType::Empty),
        ] {
            func.instruction(&ins);
        }
        self.emit_cell_raise(zero_class, ctx, func);
        func.instruction(&Instruction::End);
        // 5b: a negative finite base with a non-integral finite exponent.
        self.emit_pow_fin(x, y, func);
        for ins in [
            Instruction::LocalGet(x),
            Instruction::F64Const(0.0),
            Instruction::F64Lt,
            Instruction::I32And,
            Instruction::LocalGet(y),
            Instruction::F64Trunc,
            Instruction::LocalGet(y),
            Instruction::F64Ne,
            Instruction::I32And,
            Instruction::If(BlockType::Empty),
        ] {
            func.instruction(&ins);
        }
        match flavor {
            PowFlavor::Math => self.emit_cell_raise(GenRaise::MathDomain, ctx, func),
            PowFlavor::Operator if pow_neg_ovf_dropped() => self.emit_refuse(1, func),
            PowFlavor::Operator => {
                // `_Py_c_pow`'s modulus `pow(-x, y)` infinite → OverflowError (E); else the result
                // is complex: channel R `complex-result` (no catchable class, no twin).
                func.instruction(&Instruction::LocalGet(x));
                func.instruction(&Instruction::F64Neg);
                func.instruction(&Instruction::LocalGet(y));
                self.emit_math_host("pow", func);
                func.instruction(&Instruction::F64Const(f64::INFINITY));
                func.instruction(&Instruction::F64Eq);
                func.instruction(&Instruction::If(BlockType::Empty));
                self.emit_cell_raise(GenRaise::ComplexPowOverflow, ctx, func);
                func.instruction(&Instruction::Else);
                self.emit_refuse(1, func);
                func.instruction(&Instruction::End);
            }
        }
        func.instruction(&Instruction::End);
        // The value: steps 1–4 in order, then the host value (5c).
        // 1: y == ±0.0 → 1.0
        func.instruction(&Instruction::LocalGet(y));
        func.instruction(&Instruction::F64Const(0.0));
        func.instruction(&Instruction::F64Eq);
        func.instruction(&Instruction::If(f64r));
        func.instruction(&Instruction::F64Const(1.0));
        func.instruction(&Instruction::Else);
        // 2a: x nan → nan. #534 R4 (requirements §4.4): a NaN RESULT of `**` / `math.pow` is the
        // canonical `+0x7ff8000000000000`, never the operand's sign / payload (the CRM routines'
        // one canonicalizer; a D5p step that decides the NaN itself must give the same bits).
        // An ENGINE kernel follows CPython's own rule instead (`float_pow`: `return iv` / `return iw`;
        // `math_pow_impl`: `r = x` / `r = y`): the NaN operand itself, every bit kept.
        let canonical_nan = f64::from_bits(crate::crm::splice::CANONICAL_NAN_F64);
        let operand_nan = self.engine.is_some() && !engine_libm_nan_dropped();
        let nan_of = |local: u32| {
            if operand_nan {
                Instruction::LocalGet(local)
            } else {
                Instruction::F64Const(canonical_nan)
            }
        };
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::F64Ne);
        func.instruction(&Instruction::If(f64r));
        func.instruction(&nan_of(x));
        func.instruction(&Instruction::Else);
        // 2b: y nan → (x == 1.0 ? 1.0 : nan)
        if pow_nan_step_dropped() {
            // NC36 (a): no y-nan step (the host decides `1.0 ** nan`).
            func.instruction(&Instruction::I32Const(0));
        } else {
            func.instruction(&Instruction::LocalGet(y));
            func.instruction(&Instruction::LocalGet(y));
            func.instruction(&Instruction::F64Ne);
        }
        func.instruction(&Instruction::If(f64r));
        for ins in [
            Instruction::F64Const(1.0),
            nan_of(y),
            Instruction::LocalGet(x),
            Instruction::F64Const(1.0),
            Instruction::F64Eq,
            Instruction::Select,
        ] {
            func.instruction(&ins);
        }
        func.instruction(&Instruction::Else);
        // 3: y == ±inf → |x| == 1 ? 1.0 : ((y > 0) == (|x| > 1) ? inf : 0.0)
        func.instruction(&Instruction::LocalGet(y));
        func.instruction(&Instruction::F64Abs);
        func.instruction(&Instruction::F64Const(f64::INFINITY));
        func.instruction(&Instruction::F64Eq);
        func.instruction(&Instruction::If(f64r));
        for ins in [
            Instruction::F64Const(1.0),
            Instruction::F64Const(f64::INFINITY),
            Instruction::F64Const(0.0),
            Instruction::LocalGet(y),
            Instruction::F64Const(0.0),
            Instruction::F64Gt,
            Instruction::LocalGet(x),
            Instruction::F64Abs,
            Instruction::F64Const(1.0),
            Instruction::F64Gt,
            Instruction::I32Eq,
            Instruction::Select,
            Instruction::LocalGet(x),
            Instruction::F64Abs,
            Instruction::F64Const(1.0),
            Instruction::F64Eq,
            Instruction::Select,
        ] {
            func.instruction(&ins);
        }
        func.instruction(&Instruction::Else);
        // 4: x == ±inf (y finite, non-zero)
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::F64Abs);
        func.instruction(&Instruction::F64Const(f64::INFINITY));
        func.instruction(&Instruction::F64Eq);
        func.instruction(&Instruction::If(f64r));
        //   mag = y > 0 ? inf : 0.0 ; negative base and odd-integer y → -mag
        for ins in [
            Instruction::F64Const(f64::INFINITY),
            Instruction::F64Const(0.0),
            Instruction::LocalGet(y),
            Instruction::F64Const(0.0),
            Instruction::F64Gt,
            Instruction::Select,
            Instruction::LocalTee(v),
            Instruction::F64Neg,
            Instruction::LocalGet(v),
            // odd(y): |y| < 2^53 && trunc(y) == y && (i64(y) & 1) != 0
            Instruction::LocalGet(x),
            Instruction::F64Const(0.0),
            Instruction::F64Lt,
            Instruction::LocalGet(y),
            Instruction::F64Abs,
            Instruction::F64Const(9_007_199_254_740_992.0),
            Instruction::F64Lt,
            Instruction::If(i32r),
            Instruction::LocalGet(y),
            Instruction::F64Trunc,
            Instruction::LocalGet(y),
            Instruction::F64Eq,
            Instruction::LocalGet(y),
            Instruction::I64TruncF64S,
            Instruction::I64Const(1),
            Instruction::I64And,
            Instruction::I64Const(0),
            Instruction::I64Ne,
            Instruction::I32And,
            Instruction::Else,
            Instruction::I32Const(0),
            Instruction::End,
            Instruction::I32And,
            Instruction::Select,
        ] {
            func.instruction(&ins);
        }
        func.instruction(&Instruction::Else);
        // 5c: the finite value (the CORE-MATH `pow`, #534).
        func.instruction(&Instruction::LocalGet(x));
        func.instruction(&Instruction::LocalGet(y));
        self.emit_math_host("pow", func);
        for _ in 0..5 {
            func.instruction(&Instruction::End);
        }
        // 5c: a finite × finite operation with an infinite result overflows.
        func.instruction(&Instruction::LocalSet(v));
        self.emit_pow_fin(x, y, func);
        for ins in [
            Instruction::LocalGet(v),
            Instruction::F64Abs,
            Instruction::F64Const(f64::INFINITY),
            Instruction::F64Eq,
            Instruction::I32And,
            Instruction::If(BlockType::Empty),
        ] {
            func.instruction(&ins);
        }
        // `float_pow`'s ERANGE (`PyErr_SetFromErrno`: args `(34, 'Numerical result out of range')`) vs
        // `math_pow_impl`'s `is_error` ("math range error")
        let overflow = match flavor {
            PowFlavor::Operator => GenRaise::FloatPowOverflow,
            PowFlavor::Math => GenRaise::MathRange,
        };
        self.emit_cell_raise(overflow, ctx, func);
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(v));
    }

    /// C.11: whether `0 ** -k` raises ZeroDivisionError (a non-frozen Int `**` cell) or takes the
    /// v0.2.9 channel O (a frozen function; the `INT_POW_ZERO_BASE_OVF` control).
    pub(super) fn int_pow_zero_base_raises(&self, nonfrozen: bool) -> bool {
        nonfrozen && !int_pow_zero_base_ovf()
    }

    /// C.11: the `0 ** negative` raise of the exact Int `**` cell (`base` in its local).
    pub(super) fn emit_int_pow_zero_base(&self, base: u32, ctx: &FuncContext, func: &mut Function) {
        func.instruction(&Instruction::LocalGet(base));
        func.instruction(&Instruction::I64Eqz);
        func.instruction(&Instruction::If(BlockType::Empty));
        self.emit_cell_raise(GenRaise::ZeroNegPow, ctx, func);
        func.instruction(&Instruction::Else);
        self.emit_set_ovf(func);
        func.instruction(&Instruction::End);
    }

    /// NC48 (TO-A2): the C.4 exact-conversion test is skipped under the mutant.
    pub(super) fn idiv_exact_test_skipped(&self) -> bool {
        idiv_no_exact_test()
    }
}
