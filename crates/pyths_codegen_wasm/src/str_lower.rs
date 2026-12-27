//! A.4 A4-R (spec `specs/22-10-26-lib-a4-string-subset`, plan R.2-R.4, R.7): the VIEW lowerings
//! of the emitter (a `#[path]` child of `emit.rs`, so it reads the emitter's private state).
//!
//! Every `str` operand is lowered through ONE entry, [`WasmEmitter::emit_str_operand`], which
//! returns a sealed [`StrView`] built by one of the seven constructors of `str_view.rs`; every
//! `str | None` operand through [`WasmEmitter::emit_optstr_operand`]. A form that is not lowered
//! here is the D-A8 internal compiler error (`ice_str`), never a placeholder value. The lowerings
//! of A4-R: `len` (`cplen @12`, O(1), D-A2), `==` / `!=` (byte equality = code-point equality),
//! `+` (one OutBuf, measure then write, finished from its own bytes, R-A4-51), `s[i]` (the ASCII
//! arm when `flag == 1`, else the code-point walk; the result copied into its own OutBuf), user
//! calls (`$body`), the str / `str | None` conditional, `return`, locals and the hoisted literals.

use pyths_syntax::ast::{Expr, ExprKind};
use pyths_syntax::operators::BinOp;
use wasm_encoder::{BlockType, Instruction, ValType};

use super::{FuncContext, Function, WasmEmitter};
use crate::str_view::{
    emit_body_param, emit_call_body, emit_flag_is_ascii, emit_narrow, emit_str_finish,
    emit_str_local_get, mem, str_fault, FinishSrc, OptStrView, OutBuf, StrEnv, StrLocal, StrParam,
    StrView, VIEW_CPLEN, VIEW_LEN, VIEW_PTR,
};
use crate::types::{to_wasm_type, WasmType};

/// The IndexError text of `s[i]` (identical on CPython 3.10-3.14: a literal is admitted, U-1.5).
pub(crate) const MSG_STR_INDEX: &str = "string index out of range";
/// The TypeError text of `len(None)` (identical on CPython 3.10-3.14).
pub(crate) const MSG_LEN_NONE: &str = "object of type 'NoneType' has no len()";

impl WasmEmitter {
    /// The type of a str-kernel conditional whose arms are str kinds: `Ptr` for two `str` arms,
    /// `OptStr` when an arm is `None` / `str | None` (and not both `None`); `None` otherwise.
    pub(super) fn str_conditional_type(&self, e: &Expr, ctx: &FuncContext) -> Option<WasmType> {
        let ExprKind::IfExpr {
            body, else_body, ..
        } = &e.kind
        else {
            return None;
        };
        let kind = |x: &Expr| -> Option<u8> {
            if matches!(x.kind, ExprKind::NoneLiteral) {
                return Some(0);
            }
            match self.expr_type(x, ctx) {
                WasmType::Ptr => Some(1),
                WasmType::OptStr => Some(2),
                _ => None,
            }
        };
        match (kind(body)?, kind(else_body)?) {
            (1, 1) => Some(WasmType::Ptr),
            (0, 0) => None,
            _ => Some(WasmType::OptStr),
        }
    }

    pub(super) fn str_env(&self) -> StrEnv {
        StrEnv {
            finish_idx: self.str_finish_idx,
            alloc_idx: self.alloc_func_idx,
            owner: self.cur_owner.borrow().clone(),
        }
    }

    /// The str scratch of depth `d` (8 i32 + 2 i64 locals), pre-sized from the body's expression
    /// depth in `emit_function`.
    pub(super) fn sv_at(
        &self,
        ctx: &FuncContext,
        d: usize,
        func: &mut Function,
    ) -> Option<([u32; 12], [u32; 4])> {
        match (ctx.sv.get(d), ctx.sv64.get(d)) {
            (Some(a), Some(b)) => Some((*a, *b)),
            _ => {
                self.ice_str(
                    "a str expression nested past the pre-sized str scratch",
                    func,
                );
                None
            }
        }
    }

    /// The callee index of a user call: its `$body` (the wrapper is export-only, R.3). The
    /// `str_call_the_wrapper` mutant (V-A4-3) targets the export wrapper instead.
    pub(super) fn str_call_target(&self, name: &str) -> Option<u32> {
        if str_fault("str_call_the_wrapper") {
            if let Some(&w) = self.str_wrappers.get(name) {
                return Some(w);
            }
        }
        self.func_indices.get(name).copied()
    }

    /// The arguments of a user call: a `str` parameter takes a sealed view (provenance: the
    /// callee's body parameter), every other one the generic lowering.
    pub(super) fn emit_user_args(
        &self,
        name: &str,
        args: &[Expr],
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<()> {
        let ptys: Vec<Option<WasmType>> = self
            .func_info
            .get(name)
            .map(|i| i.params.iter().map(|(_, t)| to_wasm_type(t)).collect())
            .unwrap_or_default();
        for (i, a) in args.iter().enumerate() {
            if ctx.str_kernel && ptys.get(i).cloned().flatten() == Some(WasmType::Ptr) {
                let v = self.emit_str_operand(a, ctx, func)?;
                v.pass_arg(name, i as u32);
            } else {
                self.emit_expr(a, ctx, func);
            }
        }
        Some(())
    }

    /// THE `str` operand (R-A4-3): `e` lowered to a finished view on the stack.
    pub(super) fn emit_str_operand(
        &self,
        e: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<StrView> {
        // A.4 A4-F: the formatting forms (str_format.rs)
        if let Some(v) = self.try_emit_format(e, ctx, func) {
            return v;
        }
        let env = self.str_env();
        // A.4 A4-O: the structural producers (methods, slices, `*`, `and` / `or`, list / tuple elements)
        if let Some(r) = self.emit_str_operand_a4o(e, ctx, func) {
            return r;
        }
        match &e.kind {
            ExprKind::StringLiteral(s) => match ctx.str_lits.get(s.as_str()) {
                Some(&idx) => Some(emit_str_local_get(&env, &StrLocal { idx }, func)),
                None => {
                    self.ice_str("a str literal with no hoisted finish", func);
                    None
                }
            },
            ExprKind::Name(n) => match ctx.get_local(n) {
                Some((idx, WasmType::Ptr)) if idx < ctx.n_params => {
                    Some(emit_body_param(&env, &StrParam { idx }, func))
                }
                Some((idx, WasmType::Ptr)) => {
                    Some(emit_str_local_get(&env, &StrLocal { idx }, func))
                }
                _ => {
                    self.ice_str(&format!("the name `{n}` in a str position"), func);
                    None
                }
            },
            ExprKind::BinOp {
                left,
                op: BinOp::Add,
                right,
            } => self.emit_str_concat(left, right, ctx, func),
            ExprKind::Subscript { value, index, .. }
                if !matches!(index.kind, ExprKind::Slice { .. }) =>
            {
                self.emit_str_getitem(value, index, ctx, func)
            }
            ExprKind::Call {
                func: callee,
                args,
                kwargs,
                optional,
            } if kwargs.is_empty() && !*optional => {
                if let ExprKind::Attribute { attr, .. } = &callee.kind {
                    // THE str method arm (D-A8): no str method is lowered at A4-R, so one that
                    // reaches here was admitted without a lowering: an internal compiler error
                    // naming it. MUTANT `str_method_arm_restored` (V-A4-17): the pre-#515
                    // placeholder 0 (a NULL "view", a silent value).
                    if str_fault("str_method_arm_restored") {
                        let (t, _) = self.sv_at(ctx, ctx.str_depth, func)?;
                        func.instruction(&Instruction::I32Const(0));
                        func.instruction(&Instruction::LocalSet(t[0]));
                        return Some(emit_str_local_get(&env, &StrLocal { idx: t[0] }, func));
                    }
                    self.ice_str(&format!("the str method `.{attr}()`"), func);
                    return None;
                }
                let ExprKind::Name(n) = &callee.kind else {
                    self.ice_str("a str-valued call of a non-name callee", func);
                    return None;
                };
                let returns_str = self
                    .func_info
                    .get(n.as_str())
                    .is_some_and(|i| to_wasm_type(&i.return_type) == Some(WasmType::Ptr));
                if !returns_str || ctx.get_local(n).is_some() {
                    self.ice_str(&format!("the call `{n}(...)` in a str position"), func);
                    return None;
                }
                let idx = self.str_call_target(n)?;
                self.emit_user_args(n, args, ctx, func)?;
                Some(emit_call_body(n, || {
                    self.emit_user_call(&Instruction::Call(idx), ctx, func);
                }))
            }
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                self.emit_condition(test, ctx, func);
                func.instruction(&Instruction::If(BlockType::Result(ValType::I32)));
                let a = self.emit_str_operand(body, ctx, func)?;
                func.instruction(&Instruction::Else);
                let b = self.emit_str_operand(else_body, ctx, func)?;
                func.instruction(&Instruction::End);
                Some(StrView::merge(a, b))
            }
            _ => {
                self.ice_str("a str expression of this form", func);
                None
            }
        }
    }

    /// THE `str | None` operand (R-A4-7): `None` (address 0), a callee's `str | None` result, a
    /// conditional of them, or a `str` value.
    pub(super) fn emit_optstr_operand(
        &self,
        e: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<OptStrView> {
        let env = self.str_env();
        match &e.kind {
            ExprKind::NoneLiteral => Some(OptStrView::none(func)),
            // A.4 A4-O: a `str | None` local
            ExprKind::Name(n) if matches!(ctx.get_local(n), Some((_, WasmType::OptStr))) => {
                let (idx, _) = ctx.get_local(n)?;
                Some(OptStrView::local_get(&env, idx, func))
            }
            // A.4 A4-O: `x or y` / `x and y` with a `str | None` result
            ExprKind::BinOp {
                left,
                op: op @ (BinOp::And | BinOp::Or),
                right,
            } if self.expr_type(e, ctx) == WasmType::OptStr => {
                self.emit_optstr_logic(*op, left, right, ctx, func)
            }
            ExprKind::Call {
                func: callee,
                args,
                kwargs,
                optional,
            } if kwargs.is_empty() && !*optional => {
                if let ExprKind::Name(n) = &callee.kind {
                    let ret = self
                        .func_info
                        .get(n.as_str())
                        .and_then(|i| to_wasm_type(&i.return_type));
                    if ret == Some(WasmType::OptStr) && ctx.get_local(n).is_none() {
                        let idx = self.str_call_target(n)?;
                        self.emit_user_args(n, args, ctx, func)?;
                        return Some(OptStrView::call_body(n, || {
                            self.emit_user_call(&Instruction::Call(idx), ctx, func);
                        }));
                    }
                }
                self.emit_str_operand(e, ctx, func).map(OptStrView::some)
            }
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                self.emit_condition(test, ctx, func);
                func.instruction(&Instruction::If(BlockType::Result(ValType::I32)));
                let a = self.emit_optstr_operand(body, ctx, func)?;
                func.instruction(&Instruction::Else);
                let b = self.emit_optstr_operand(else_body, ctx, func)?;
                func.instruction(&Instruction::End);
                Some(OptStrView::merge(a, b))
            }
            _ => self.emit_str_operand(e, ctx, func).map(OptStrView::some),
        }
    }

    /// `l + r` (R.2, R-A4-51): ONE OutBuf of `len(l) + len(r)` bytes (measure, then write), both
    /// byte runs copied in, THEN finished from its own bytes. Plants (V-A4-1): `str_missing_finish`
    /// (a forged header: valid ptr/len/cplen, NO flag write), `str_finish_before_fill`,
    /// `str_propagated_flag` (the LEFT operand's flag copied), `str_and_flag` (the exact AND).
    pub(super) fn emit_str_concat(
        &self,
        l: &Expr,
        r: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<StrView> {
        let env = self.str_env();
        let d = ctx.str_depth;
        let (t, _) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let lv = self.emit_str_operand(l, ctx, func);
        let lv = match lv {
            Some(v) => v,
            None => {
                ctx.str_depth = d;
                return None;
            }
        };
        lv.consume(&env, "concat");
        func.instruction(&Instruction::LocalSet(t[0]));
        let rv = self.emit_str_operand(r, ctx, func);
        ctx.str_depth = d;
        let rv = rv?;
        rv.consume(&env, "concat");
        func.instruction(&Instruction::LocalSet(t[1]));
        // len1 -> t2, len2 -> t3, n -> t4, src1 -> t6, src2 -> t7
        for (view, slot, off) in [
            (t[0], t[2], VIEW_LEN),
            (t[1], t[3], VIEW_LEN),
            (t[0], t[6], VIEW_PTR),
            (t[1], t[7], VIEW_PTR),
        ] {
            func.instruction(&Instruction::LocalGet(view));
            func.instruction(&Instruction::I32Load(mem(off, 2)));
            func.instruction(&Instruction::LocalSet(slot));
        }
        func.instruction(&Instruction::LocalGet(t[2]));
        func.instruction(&Instruction::LocalGet(t[3]));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalSet(t[4]));
        let buf = OutBuf::alloc(&env, t[4], t[5], func);
        if str_fault("str_finish_before_fill") {
            // MUTANT: the finish scans the bytes BEFORE they are written (stale / poison bytes)
            let p = buf.ptr_local();
            let v = emit_str_finish(&env, FinishSrc::OutBuf(buf), "concat", func);
            func.instruction(&Instruction::LocalSet(t[1]));
            for (dst, src, n) in [(None, t[6], t[2]), (Some(t[2]), t[7], t[3])] {
                func.instruction(&Instruction::LocalGet(p));
                if let Some(o) = dst {
                    func.instruction(&Instruction::LocalGet(o));
                    func.instruction(&Instruction::I32Add);
                }
                func.instruction(&Instruction::LocalGet(src));
                func.instruction(&Instruction::LocalGet(n));
                func.instruction(&Instruction::MemoryCopy {
                    dst_mem: 0,
                    src_mem: 0,
                });
            }
            func.instruction(&Instruction::LocalGet(t[1]));
            return Some(v);
        }
        // the two operands' bytes through the string helpers' ONE copy (`__s_copy`)
        let cp = self.str_helper(super::str_ops::H::Copy);
        buf.write_with(func, |func, q| {
            for (off, src, n) in [(None, t[6], t[2]), (Some(t[2]), t[7], t[3])] {
                func.instruction(&Instruction::LocalGet(q));
                if let Some(o) = off {
                    func.instruction(&Instruction::LocalGet(o));
                    func.instruction(&Instruction::I32Add);
                }
                func.instruction(&Instruction::LocalGet(src));
                func.instruction(&Instruction::LocalGet(n));
                func.instruction(&Instruction::Call(cp));
            }
        });
        if str_fault("str_missing_finish") {
            // MUTANT (S4): a forged header, valid ptr / len / cplen, the flag NEVER written; the
            // token comes from a local whose store is not logged (the converse test sees it too)
            let p = buf.ptr_local();
            // 8-aligned like the real finish's header (global 0 = __heap_ptr)
            func.instruction(&Instruction::GlobalGet(0));
            func.instruction(&Instruction::I32Const(7));
            func.instruction(&Instruction::I32Add);
            func.instruction(&Instruction::I32Const(-8));
            func.instruction(&Instruction::I32And);
            func.instruction(&Instruction::GlobalSet(crate::status_globals::HEAP_GLOBAL));
            func.instruction(&Instruction::I32Const(16));
            func.instruction(&Instruction::Call(self.alloc_func_idx));
            func.instruction(&Instruction::LocalSet(t[2]));
            func.instruction(&Instruction::LocalGet(t[2]));
            func.instruction(&Instruction::LocalGet(p));
            func.instruction(&Instruction::I32Store(mem(VIEW_PTR, 2)));
            func.instruction(&Instruction::LocalGet(t[2]));
            func.instruction(&Instruction::LocalGet(t[4]));
            func.instruction(&Instruction::I32Store(mem(VIEW_LEN, 2)));
            func.instruction(&Instruction::LocalGet(t[2]));
            func.instruction(&Instruction::LocalGet(t[0]));
            func.instruction(&Instruction::I32Load(mem(VIEW_CPLEN, 2)));
            func.instruction(&Instruction::LocalGet(t[1]));
            func.instruction(&Instruction::I32Load(mem(VIEW_CPLEN, 2)));
            func.instruction(&Instruction::I32Add);
            func.instruction(&Instruction::I32Store(mem(VIEW_CPLEN, 2)));
            return Some(emit_str_local_get(&env, &StrLocal { idx: t[2] }, func));
        }
        let v = emit_str_finish(&env, FinishSrc::OutBuf(buf), "concat", func);
        if str_fault("str_propagated_flag") || str_fault("str_and_flag") {
            // MUTANT: the output's flag overwritten from the INPUTS (`propagated`: the left
            // operand's; `and`: the exact AND of both, GREEN on a correct writer)
            func.instruction(&Instruction::LocalTee(t[5]));
            func.instruction(&Instruction::LocalGet(t[5]));
            func.instruction(&Instruction::LocalGet(t[0]));
            func.instruction(&Instruction::I32Load(mem(crate::str_view::VIEW_FLAG, 2)));
            if str_fault("str_and_flag") {
                func.instruction(&Instruction::LocalGet(t[1]));
                func.instruction(&Instruction::I32Load(mem(crate::str_view::VIEW_FLAG, 2)));
                func.instruction(&Instruction::I32And);
            }
            func.instruction(&Instruction::I32Store(mem(crate::str_view::VIEW_FLAG, 2)));
        }
        Some(v)
    }

    /// Push the UTF-8 width of the lead byte in `b`: `b < 0x80 ? 1 : b < 0xE0 ? 2 : b < 0xF0 ? 3 : 4`.
    fn emit_utf8_width(b: u32, func: &mut Function) {
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Const(2));
        func.instruction(&Instruction::I32Const(3));
        func.instruction(&Instruction::I32Const(4));
        func.instruction(&Instruction::LocalGet(b));
        func.instruction(&Instruction::I32Const(0xF0));
        func.instruction(&Instruction::I32LtU);
        func.instruction(&Instruction::Select);
        func.instruction(&Instruction::LocalGet(b));
        func.instruction(&Instruction::I32Const(0xE0));
        func.instruction(&Instruction::I32LtU);
        func.instruction(&Instruction::Select);
        func.instruction(&Instruction::LocalGet(b));
        func.instruction(&Instruction::I32Const(0x80));
        func.instruction(&Instruction::I32LtU);
        func.instruction(&Instruction::Select);
    }

    /// Raise `exc` with the pooled literal `msg` (CPython's text, identical on every supported
    /// minor), through the ONE raise primitive.
    /// #565: `site` is the generated-raise entry; its code carries the message to every lane, and the pooled
    /// literal (the same text, `MSG_*`; pinned equal by `test_565_str_messages_are_the_table_messages`) keeps the
    /// `__err_msg` channel set as before.
    pub(super) fn emit_str_raise(
        &self,
        site: pyths_hir::GenRaise,
        ctx: &FuncContext,
        func: &mut Function,
    ) {
        let msg = site
            .message()
            .expect("a str raise site has a fixed CPython message");
        if let Some(&off) = self.string_dedup.get(msg) {
            func.instruction(&Instruction::I32Const(off as i32));
            func.instruction(&Instruction::GlobalSet(self.err_msg_global_idx));
        }
        self.emit_generated_raise(site, ctx, func);
    }

    /// `s[i]` (R-A4-50): the index normalised and bounds-checked against `cplen` at full i64 width
    /// (`IndexError`); then the ASCII byte arm when `flag == 1`, else the code-point walk; the one
    /// code point copied into its own OutBuf and finished.
    pub(super) fn emit_str_getitem(
        &self,
        value: &Expr,
        index: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) -> Option<StrView> {
        let env = self.str_env();
        let d = ctx.str_depth;
        let (t, l) = self.sv_at(ctx, d, func)?;
        ctx.str_depth = d + 1;
        let sv = self.emit_str_operand(value, ctx, func);
        let sv = match sv {
            Some(v) => v,
            None => {
                ctx.str_depth = d;
                return None;
            }
        };
        sv.consume(&env, "getitem");
        func.instruction(&Instruction::LocalSet(t[0]));
        let ity = self.expr_type(index, ctx);
        self.emit_expr(index, ctx, func);
        ctx.str_depth = d;
        match ity {
            WasmType::I64 => {}
            WasmType::I32 => {
                func.instruction(&Instruction::I64ExtendI32U);
            }
            other => {
                self.ice_str(&format!("a str index of type {other:?}"), func);
                return None;
            }
        }
        func.instruction(&Instruction::LocalSet(l[0]));
        func.instruction(&Instruction::LocalGet(t[0]));
        func.instruction(&Instruction::I32Load(mem(VIEW_CPLEN, 2)));
        func.instruction(&Instruction::I64ExtendI32U);
        func.instruction(&Instruction::LocalSet(l[1]));
        // if i < 0: i += n
        func.instruction(&Instruction::LocalGet(l[0]));
        func.instruction(&Instruction::I64Const(0));
        func.instruction(&Instruction::I64LtS);
        func.instruction(&Instruction::If(BlockType::Empty));
        func.instruction(&Instruction::LocalGet(l[0]));
        func.instruction(&Instruction::LocalGet(l[1]));
        func.instruction(&Instruction::I64Add);
        func.instruction(&Instruction::LocalSet(l[0]));
        func.instruction(&Instruction::End);
        // if i < 0 or i >= n: IndexError
        func.instruction(&Instruction::LocalGet(l[0]));
        func.instruction(&Instruction::I64Const(0));
        func.instruction(&Instruction::I64LtS);
        func.instruction(&Instruction::LocalGet(l[0]));
        func.instruction(&Instruction::LocalGet(l[1]));
        func.instruction(&Instruction::I64GeS);
        func.instruction(&Instruction::I32Or);
        func.instruction(&Instruction::If(BlockType::Empty));
        self.emit_str_raise(pyths_hir::GenRaise::StrIndex, ctx, func);
        func.instruction(&Instruction::End);
        // t1 = i (exact: 0 <= i < n), t6 = the byte pointer
        func.instruction(&Instruction::LocalGet(l[0]));
        func.instruction(&Instruction::I32WrapI64);
        func.instruction(&Instruction::LocalSet(t[1]));
        func.instruction(&Instruction::LocalGet(t[0]));
        func.instruction(&Instruction::I32Load(mem(VIEW_PTR, 2)));
        func.instruction(&Instruction::LocalSet(t[6]));
        emit_flag_is_ascii(t[0], func);
        if str_fault("str_byte_index") {
            // V-A4-6 byte-index: `s[i]` reads byte i (the ASCII arm taken for every view)
            func.instruction(&Instruction::Drop);
            func.instruction(&Instruction::I32Const(1));
        }
        func.instruction(&Instruction::If(BlockType::Empty));
        // the ASCII byte arm: offset = i, width = 1
        if self.str_arm_globals.is_some() {
            Self::bump_global(self.str_arm_global("getitem", true), func);
        }
        func.instruction(&Instruction::LocalGet(t[1]));
        func.instruction(&Instruction::LocalSet(t[2]));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::LocalSet(t[3]));
        func.instruction(&Instruction::Else);
        // the code-point walk: skip i code points, then the width of the lead byte there
        if self.str_arm_globals.is_some() {
            Self::bump_global(self.str_arm_global("getitem", false), func);
        }
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::LocalSet(t[2]));
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::LocalSet(t[4]));
        func.instruction(&Instruction::Block(BlockType::Empty));
        func.instruction(&Instruction::Loop(BlockType::Empty));
        func.instruction(&Instruction::LocalGet(t[4]));
        func.instruction(&Instruction::LocalGet(t[1]));
        func.instruction(&Instruction::I32GeU);
        func.instruction(&Instruction::BrIf(1));
        func.instruction(&Instruction::LocalGet(t[6]));
        func.instruction(&Instruction::LocalGet(t[2]));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::I32Load8U(mem(0, 0)));
        func.instruction(&Instruction::LocalSet(t[5]));
        Self::emit_utf8_width(t[5], func);
        func.instruction(&Instruction::LocalGet(t[2]));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalSet(t[2]));
        func.instruction(&Instruction::LocalGet(t[4]));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalSet(t[4]));
        func.instruction(&Instruction::Br(0));
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(t[6]));
        func.instruction(&Instruction::LocalGet(t[2]));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::I32Load8U(mem(0, 0)));
        func.instruction(&Instruction::LocalSet(t[5]));
        Self::emit_utf8_width(t[5], func);
        func.instruction(&Instruction::LocalSet(t[3]));
        func.instruction(&Instruction::End);
        // src = p + offset -> t7; one OutBuf of `width` bytes
        func.instruction(&Instruction::LocalGet(t[6]));
        func.instruction(&Instruction::LocalGet(t[2]));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalSet(t[7]));
        let cp = self.str_helper(super::str_ops::H::Copy);
        let buf = OutBuf::alloc(&env, t[3], t[5], func);
        buf.write_with(func, |func, q| {
            func.instruction(&Instruction::LocalGet(q));
            func.instruction(&Instruction::LocalGet(t[7]));
            func.instruction(&Instruction::LocalGet(t[3]));
            func.instruction(&Instruction::Call(cp));
        });
        Some(emit_str_finish(
            &env,
            FinishSrc::OutBuf(buf),
            "getitem",
            func,
        ))
    }

    /// The test-faults arm counter `emit_module` allocated for lowering `low`: its ASCII arm when
    /// `ascii`, else its code-point walk arm. Called only when the counters exist.
    pub(super) fn str_arm_global(&self, low: &str, ascii: bool) -> u32 {
        let (a, w) = self
            .str_arm_map
            .borrow()
            .get(low)
            .copied()
            .expect("arm counters allocated for this lowering");
        if ascii {
            a
        } else {
            w
        }
    }

    /// The global `emit_module` allocated to cache the view of the literal at pool offset `off`
    /// (V-A4-3's `str_literal_in_global` mutant). Called only for an allocated offset.
    fn str_literal_global(&self, off: u32) -> u32 {
        self.str_literal_globals[&off]
    }

    pub(super) fn bump_global(g: u32, func: &mut Function) {
        func.instruction(&Instruction::GlobalGet(g));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::GlobalSet(g));
    }

    /// `len(x)` of a `str` (`cplen`, O(1)) or of a `str | None` (CPython's `TypeError` on None,
    /// R-A4-7; the `str_unnarrowed_len` mutant reads the header of address 0 instead).
    pub(super) fn emit_str_len(&self, arg: &Expr, ctx: &mut FuncContext, func: &mut Function) {
        let env = self.str_env();
        if self.expr_type(arg, ctx) == WasmType::OptStr {
            let d = ctx.str_depth;
            let Some((t, _)) = self.sv_at(ctx, d, func) else {
                return;
            };
            ctx.str_depth = d + 1;
            let o = self.emit_optstr_operand(arg, ctx, func);
            ctx.str_depth = d;
            let Some(o) = o else { return };
            o.store_local(&env, t[0], func);
            if !str_fault("str_unnarrowed_len") {
                func.instruction(&Instruction::LocalGet(t[0]));
                func.instruction(&Instruction::I32Eqz);
                func.instruction(&Instruction::If(BlockType::Empty));
                self.emit_str_raise(pyths_hir::GenRaise::LenNone, ctx, func);
                func.instruction(&Instruction::End);
            }
            let v = emit_narrow(OptStrView::local_get(&env, t[0], func));
            v.consume(&env, "len");
        } else {
            let Some(v) = self.emit_str_operand(arg, ctx, func) else {
                return;
            };
            v.consume(&env, "len");
        }
        func.instruction(&Instruction::I32Load(mem(VIEW_CPLEN, 2)));
        func.instruction(&Instruction::I64ExtendI32U);
    }

    /// `l == r` / `l != r` of two `str` (code-point equality is byte equality of valid UTF-8).
    pub(super) fn emit_str_eq(
        &self,
        l: &Expr,
        r: &Expr,
        ne: bool,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let env = self.str_env();
        let d = ctx.str_depth;
        let Some((t, _)) = self.sv_at(ctx, d, func) else {
            return;
        };
        ctx.str_depth = d + 1;
        let lv = self.emit_str_operand(l, ctx, func);
        let Some(lv) = lv else {
            ctx.str_depth = d;
            return;
        };
        lv.consume(&env, "eq");
        func.instruction(&Instruction::LocalSet(t[0]));
        let rv = self.emit_str_operand(r, ctx, func);
        ctx.str_depth = d;
        let Some(rv) = rv else { return };
        rv.consume(&env, "eq");
        func.instruction(&Instruction::LocalSet(t[1]));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::LocalSet(t[2]));
        func.instruction(&Instruction::LocalGet(t[0]));
        func.instruction(&Instruction::I32Load(mem(VIEW_LEN, 2)));
        func.instruction(&Instruction::LocalTee(t[3]));
        func.instruction(&Instruction::LocalGet(t[1]));
        func.instruction(&Instruction::I32Load(mem(VIEW_LEN, 2)));
        func.instruction(&Instruction::I32Ne);
        func.instruction(&Instruction::If(BlockType::Empty));
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::LocalSet(t[2]));
        func.instruction(&Instruction::Else);
        func.instruction(&Instruction::LocalGet(t[0]));
        func.instruction(&Instruction::I32Load(mem(VIEW_PTR, 2)));
        func.instruction(&Instruction::LocalSet(t[4]));
        func.instruction(&Instruction::LocalGet(t[1]));
        func.instruction(&Instruction::I32Load(mem(VIEW_PTR, 2)));
        func.instruction(&Instruction::LocalSet(t[5]));
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::LocalSet(t[6]));
        func.instruction(&Instruction::Block(BlockType::Empty));
        func.instruction(&Instruction::Loop(BlockType::Empty));
        func.instruction(&Instruction::LocalGet(t[6]));
        func.instruction(&Instruction::LocalGet(t[3]));
        func.instruction(&Instruction::I32GeU);
        func.instruction(&Instruction::BrIf(1));
        func.instruction(&Instruction::LocalGet(t[4]));
        func.instruction(&Instruction::LocalGet(t[6]));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::I32Load8U(mem(0, 0)));
        func.instruction(&Instruction::LocalGet(t[5]));
        func.instruction(&Instruction::LocalGet(t[6]));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::I32Load8U(mem(0, 0)));
        func.instruction(&Instruction::I32Ne);
        func.instruction(&Instruction::If(BlockType::Empty));
        func.instruction(&Instruction::I32Const(0));
        func.instruction(&Instruction::LocalSet(t[2]));
        func.instruction(&Instruction::Br(2));
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(t[6]));
        func.instruction(&Instruction::I32Const(1));
        func.instruction(&Instruction::I32Add);
        func.instruction(&Instruction::LocalSet(t[6]));
        func.instruction(&Instruction::Br(0));
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::End);
        func.instruction(&Instruction::LocalGet(t[2]));
        if ne {
            func.instruction(&Instruction::I32Eqz);
        }
    }

    /// `return e` of a function returning `str` / `str | None` (provenance: the callee's return).
    pub(super) fn emit_str_return(
        &self,
        v: Option<&Expr>,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let env = self.str_env();
        match (&ctx.return_type, v) {
            (Some(WasmType::Ptr), Some(e)) => {
                if let Some(s) = self.emit_str_operand(e, ctx, func) {
                    s.ret(&env);
                }
            }
            (Some(WasmType::OptStr), Some(e)) => {
                if let Some(o) = self.emit_optstr_operand(e, ctx, func) {
                    o.ret(&env);
                }
            }
            (Some(WasmType::OptStr), None) => {
                OptStrView::none(func).ret(&env);
            }
            _ => {
                self.ice_str("a return whose str kind differs from the annotation", func);
            }
        }
        func.instruction(&Instruction::Return);
    }

    /// `name = <str>` into a `str` local (provenance: the local's stores).
    pub(super) fn emit_str_assign(
        &self,
        name: &str,
        value: &Expr,
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let env = self.str_env();
        let idx = ctx.get_or_alloc_local(name, WasmType::Ptr);
        if let Some(v) = self.emit_str_operand(value, ctx, func) {
            v.store_local(&env, idx, func);
        }
    }

    /// The hoisted literal finishes of a function (requirements §4.3, R-A4-4): every literal its
    /// body uses is finished at ITS entry, once per invocation, from the data segment's bytes.
    /// The `str_literal_in_global` mutant (V-A4-3) finishes once per MODULE into a global instead.
    pub(super) fn emit_literal_finishes(&self, ctx: &mut FuncContext, func: &mut Function) {
        let env = self.str_env();
        let mut lits: Vec<(String, u32)> =
            ctx.str_lits.iter().map(|(k, v)| (k.clone(), *v)).collect();
        lits.sort_by_key(|(_, l)| *l);
        for (text, local) in lits {
            let Some(&off) = self.string_dedup.get(text.as_str()) else {
                self.ice_str("a str literal missing from the data section", func);
                return;
            };
            let src = FinishSrc::DataBytes {
                ptr: off + 4,
                len: text.len() as u32,
            };
            if self.str_literal_globals.contains_key(&off) {
                // MUTANT: one finish per module, cached in a global across calls
                func.instruction(&Instruction::GlobalGet(self.str_literal_global(off)));
                func.instruction(&Instruction::I32Eqz);
                func.instruction(&Instruction::If(BlockType::Empty));
                let v = emit_str_finish(&env, src, "literal", func);
                v.consume(&env, "literal-global");
                func.instruction(&Instruction::GlobalSet(self.str_literal_global(off)));
                func.instruction(&Instruction::End);
                func.instruction(&Instruction::GlobalGet(self.str_literal_global(off)));
                func.instruction(&Instruction::LocalSet(local));
                continue;
            }
            emit_str_finish(&env, src, "literal", func).store_local(&env, local, func);
            if str_fault("str_literal_flag") {
                // V-U12 literal-flag: "literals are ASCII" (the flag hard-coded after the finish)
                func.instruction(&Instruction::LocalGet(local));
                func.instruction(&Instruction::I32Const(1));
                func.instruction(&Instruction::I32Store(crate::str_view::mem(
                    crate::str_view::VIEW_FLAG,
                    2,
                )));
            }
        }
    }

    /// The exported WRAPPER of a function with a `str` in its signature (requirements §4.2,
    /// R.3): each host `str` argument (a `[u32 len][bytes]` record) is finished (`HostBytes`), the
    /// `$body` is called through the ONE user-call helper, and a returned view is copied into a
    /// fresh host record (D-A3; `0` for `None`, and for the sentinel of a raised call).
    pub(super) fn emit_str_wrapper(
        &self,
        info: &pyths_hir::WasmFuncInfo,
        body_idx: u32,
    ) -> Function {
        // A4-O: the wrapper's provenance OWNER is its own key (its locals are not the `$body`'s: a shared key let
        // a wrapper store resolve a body local of the same index, masking a forged body view)
        *self.cur_owner.borrow_mut() = format!("{}$wrapper", info.name);
        *self.cur_func.borrow_mut() = info.name.clone();
        let env = self.str_env();
        let nparams = info.params.len() as u32;
        let ret = to_wasm_type(&info.return_type);
        // locals after the params: 2 per str param (len, ptr) + 3 for the return (view, n, rec)
        let n_str = info
            .params
            .iter()
            .filter(|(_, t)| to_wasm_type(t) == Some(WasmType::Ptr))
            .count() as u32;
        let mut f = Function::new(vec![(2 * n_str + 3, ValType::I32)]);
        let ctx = FuncContext::bare(ret.clone());
        let mut next = nparams;
        for (i, (_, t)) in info.params.iter().enumerate() {
            if to_wasm_type(t) == Some(WasmType::Ptr) {
                let (len_l, ptr_l) = (next, next + 1);
                next += 2;
                f.instruction(&Instruction::LocalGet(i as u32));
                f.instruction(&Instruction::I32Load(mem(0, 2)));
                f.instruction(&Instruction::LocalSet(len_l));
                f.instruction(&Instruction::LocalGet(i as u32));
                f.instruction(&Instruction::I32Const(4));
                f.instruction(&Instruction::I32Add);
                f.instruction(&Instruction::LocalSet(ptr_l));
                let v = emit_str_finish(
                    &env,
                    FinishSrc::HostBytes {
                        ptr_local: ptr_l,
                        len_local: len_l,
                    },
                    "host-param",
                    &mut f,
                );
                v.pass_arg(&info.name, i as u32);
            } else {
                f.instruction(&Instruction::LocalGet(i as u32));
            }
        }
        let (view_l, n_l, rec_l) = (next, next + 1, next + 2);
        match ret {
            Some(WasmType::Ptr) => {
                let v = emit_call_body(&info.name, || {
                    self.emit_user_call(&Instruction::Call(body_idx), &ctx, &mut f);
                });
                v.store_local(&env, view_l, &mut f);
                Self::emit_zero_return(view_l, &mut f);
                let v = emit_str_local_get(&env, &StrLocal { idx: view_l }, &mut f);
                v.consume(&env, "host-return");
                f.instruction(&Instruction::Drop);
                Self::emit_copy_out(&env, view_l, n_l, rec_l, &mut f);
            }
            Some(WasmType::OptStr) => {
                let o = OptStrView::call_body(&info.name, || {
                    self.emit_user_call(&Instruction::Call(body_idx), &ctx, &mut f);
                });
                o.store_local(&env, view_l, &mut f);
                Self::emit_zero_return(view_l, &mut f);
                let v = emit_narrow(OptStrView::local_get(&env, view_l, &mut f));
                v.consume(&env, "host-return");
                f.instruction(&Instruction::Drop);
                Self::emit_copy_out(&env, view_l, n_l, rec_l, &mut f);
            }
            _ => {
                self.emit_user_call(&Instruction::Call(body_idx), &ctx, &mut f);
            }
        }
        f.instruction(&Instruction::End);
        f
    }

    /// `if view == 0 { return 0 }`: None, or the sentinel of a call that raised (the host reads the
    /// error status first).
    fn emit_zero_return(view_l: u32, f: &mut Function) {
        f.instruction(&Instruction::LocalGet(view_l));
        f.instruction(&Instruction::I32Eqz);
        f.instruction(&Instruction::If(BlockType::Empty));
        f.instruction(&Instruction::I32Const(0));
        f.instruction(&Instruction::Return);
        f.instruction(&Instruction::End);
    }

    /// Copy the view in `view_l` into a fresh `[u32 len][bytes]` host record (D-A3).
    fn emit_copy_out(env: &StrEnv, view_l: u32, n_l: u32, rec_l: u32, f: &mut Function) {
        f.instruction(&Instruction::LocalGet(view_l));
        f.instruction(&Instruction::I32Load(mem(VIEW_LEN, 2)));
        f.instruction(&Instruction::LocalTee(n_l));
        f.instruction(&Instruction::I32Const(4));
        f.instruction(&Instruction::I32Add);
        f.instruction(&Instruction::Call(env.alloc_idx));
        f.instruction(&Instruction::LocalTee(rec_l));
        f.instruction(&Instruction::LocalGet(n_l));
        f.instruction(&Instruction::I32Store(mem(0, 2)));
        f.instruction(&Instruction::LocalGet(rec_l));
        f.instruction(&Instruction::I32Const(4));
        f.instruction(&Instruction::I32Add);
        f.instruction(&Instruction::LocalGet(view_l));
        f.instruction(&Instruction::I32Load(mem(VIEW_PTR, 2)));
        f.instruction(&Instruction::LocalGet(n_l));
        f.instruction(&Instruction::MemoryCopy {
            dst_mem: 0,
            src_mem: 0,
        });
        f.instruction(&Instruction::LocalGet(rec_l));
    }
}

/// The literals a function body uses in VALUE positions (the hoisting set, §4.3): every str
/// literal of every expression of every same-scope statement, `raise` arguments and `assert`
/// messages excluded (the message channel keeps its pooled `[len][bytes]` record).
pub(crate) fn value_literals(body: &[pyths_syntax::ast::Stmt]) -> Vec<String> {
    use pyths_syntax::ast::StmtKind;
    fn stmt(s: &pyths_syntax::ast::Stmt, out: &mut Vec<String>) {
        match &s.kind {
            StmtKind::Raise(..) | StmtKind::FuncDef { .. } | StmtKind::ClassDef { .. } => {}
            StmtKind::Assert { test, .. } => expr(test, out),
            _ => {
                pyths_syntax::walk::for_each_stmt_expr(s, &mut |e| expr(e, out));
                pyths_syntax::walk::for_each_child_body(s, &mut |b| {
                    for t in b {
                        stmt(t, out);
                    }
                });
            }
        }
    }
    fn expr(e: &Expr, out: &mut Vec<String>) {
        // A4-F: a format helper's spec operand / a `'..'.format` receiver is not a value (str_format.rs)
        super::str_format::walk_value_literals(e, &mut |s| {
            if !out.iter().any(|o| o == s) {
                out.push(s.to_string());
            }
        });
    }
    let mut out = Vec::new();
    for s in body {
        stmt(s, &mut out);
    }
    out
}

#[cfg(test)]
mod generated_raise_message_tests {
    use super::*;
    use crate::emit::str_ops::{
        MSG_EMPTY_SEP, MSG_FILLCHAR, MSG_LIST_INDEX, MSG_STEP_ZERO, MSG_SUBSTRING,
    };
    use pyths_hir::GenRaise;

    /// #565: the pooled `MSG_*` literal a str site sets in `__err_msg` is the SAME text its generated-raise entry
    /// carries (a lane may read either; they must never disagree).
    #[test]
    fn test_565_str_messages_are_the_table_messages() {
        for (site, msg) in [
            (GenRaise::StrIndex, MSG_STR_INDEX),
            (GenRaise::LenNone, MSG_LEN_NONE),
            (GenRaise::SubstringNotFound, MSG_SUBSTRING),
            (GenRaise::EmptySeparator, MSG_EMPTY_SEP),
            (GenRaise::SliceStepZero, MSG_STEP_ZERO),
            (GenRaise::FillChar, MSG_FILLCHAR),
            (GenRaise::ListIndex, MSG_LIST_INDEX),
        ] {
            assert_eq!(site.message(), Some(msg), "{site:?}");
        }
    }
}
