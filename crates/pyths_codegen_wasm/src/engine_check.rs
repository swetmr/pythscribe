//! Spine M3 (R-A3-12): the engine operation table's admission walk. A child module of the emitter (it
//! needs `expr_type`, the lowering's own operand types). Every operation of every user function of an
//! engine module must be a row of `engine_ops::ENGINE_OPS`; anything else is refused with a reason carrying
//! `engine::OP_TAG` (the drain demotes the function; `codegen_engine` reports `engine-op-not-admitted`).
//! The engine helpers (`$pyths_*`, `engine::ENGINE_NS`) are generated scalar code and are not walked.
//!
//! The second half of this file is the ENGINE-ONLY calls -- `min` / `max` / `round` and `math.trunc` /
//! `math.isfinite` / `math.isinf` / `math.copysign` -- which have no scalar lowering: their
//! recognition ([`EngineCall`]), their result representation and their lowering. They are calls the HIR admission
//! passes only for an engine kernel (`pyths_hir`'s engine mode), which the table walk above then admits per operand
//! class. Each lowering follows the CPython function that decides the result and is built from shipped cells:
//!
//! * `math.trunc(x)` is `float.__trunc__`, the `int(float)` cell; an int is itself, a bool its int.
//! * `round(x)` is `float.__round__` with no `ndigits`: round half to even (`f64.nearest`), then the same cell.
//! * `math.isfinite` / `math.isinf` test the magnitude against infinity (a NaN is neither).
//! * `math.copysign(x, y)` moves the sign BIT of `y` onto `x` with integer operations on the bit patterns, like
//!   unary minus and `abs` (`emit_f64_neg`): the sign of a NaN or a zero operand counts, and a float sign
//!   instruction may be rewritten by an optimiser.
//! * `math.fmod(x, y)` is recognised and REFUSED (`engine_call_row`): `math_fmod_impl` returns the host C
//!   library's `fmod` for a NaN operand, which differs between C libraries, so it runs on CPython.
//! * `min(a, b, ...)` / `max(a, b, ...)` is `min_max`'s loop: keep the first argument and replace it when a later
//!   one compares strictly less (greater). Every argument is evaluated once, in order; a NaN never wins a
//!   comparison, and of two equal arguments (`0.0` and `-0.0`) the first stays.

use pyths_syntax::ast::{Expr, ExprKind, Stmt, StmtKind};
use pyths_syntax::operators::{BinOp, UnaryOp};
use pyths_syntax::walk;
use wasm_encoder::Instruction;

use super::numrepr::{NumRepr, ReprEnv};
use super::{aug_to_binop, emit_f64_abs, math_constant_value, FuncContext, Function, WasmEmitter};
use crate::engine::OP_TAG;
use crate::engine_inclusion;
use crate::engine_ops;
use crate::opcells::Opnd;
use crate::types::WasmType;

/// Test-faults builds only (spine M5, V-A3-1): the planted import SOURCE on the engine path (`math.<f>` admitted,
/// then lowered to a host `math` import by the NC39 lowering), so the import rule's compile-time authority
/// (`engine::check_engine_module`) is what must refuse the module.
#[cfg(feature = "test-faults")]
fn math_import_source_fault() -> bool {
    matches!(
        crate::test_faults::active().as_deref(),
        Some("engine_math_host_import") | Some("engine_math_host_import+engine_import_rule_off")
    )
}
#[cfg(not(feature = "test-faults"))]
#[inline]
fn math_import_source_fault() -> bool {
    false
}

fn no(what: impl std::fmt::Display) -> String {
    format!("{OP_TAG} {what} has no row in the engine operation table; refused on the engine path")
}

/// An int literal below zero, written `-n` (the parser's unary minus over a literal) or folded.
fn negative_int_literal(e: &Expr) -> bool {
    match &e.kind {
        ExprKind::IntLiteral(n) => *n < 0,
        ExprKind::UnaryOp {
            op: UnaryOp::Neg,
            operand,
        } => matches!(operand.kind, ExprKind::IntLiteral(n) if n > 0),
        _ => false,
    }
}

/// The row of an engine-only call or a `math` function (the paired control `engine_math_rows_dropped` removes
/// them all: every such call is then refused, so the rows are consulted).
fn math_row(op: &str, operands: &str) -> Option<&'static engine_ops::Row> {
    #[cfg(feature = "test-faults")]
    if crate::test_faults::active().as_deref() == Some("engine_math_rows_dropped") {
        return None;
    }
    engine_ops::row(op, operands)
}

fn sym(op: BinOp) -> Option<&'static str> {
    Some(match op {
        BinOp::Add => "+",
        BinOp::Sub => "-",
        BinOp::Mul => "*",
        BinOp::Div => "/",
        BinOp::FloorDiv => "//",
        BinOp::Mod => "%",
        BinOp::Pow => "**",
        BinOp::ShiftLeft => "<<",
        BinOp::ShiftRight => ">>",
        BinOp::BitAnd => "&",
        BinOp::BitOr => "|",
        BinOp::BitXor => "^",
        BinOp::Eq => "==",
        BinOp::NotEq => "!=",
        BinOp::Lt => "<",
        BinOp::LtEq => "<=",
        BinOp::Gt => ">",
        BinOp::GtEq => ">=",
        _ => return None,
    })
}

impl WasmEmitter {
    /// The closed-world check of one user function body of an engine module.
    pub(super) fn engine_ops_check(
        &self,
        body: &[Stmt],
        ctx: &FuncContext,
        func: &str,
    ) -> Result<(), String> {
        #[cfg(feature = "test-faults")]
        if crate::test_faults::active().as_deref() == Some("engine_table_bypass") {
            return Ok(()); // the paired control of the closed world (V-A3-7 table-bypass)
        }
        // E2: the module's TEXT scope -- the kernels E2 newly admits: the module formats a number (the codec is
        // collected) or a numeric signature builds text. Only there is the INCLUSION list (`included`) read, so every
        // module the merge base compiles keeps its admission and its bytes.
        // e2build3 M-I: the scope covers K1 (`Series.map`) as well as K2: a K1 text kernel is newly admitted too.
        let text = self
            .engine
            .as_ref()
            .is_some_and(|p| self.num_imports.contains("format") || (p.str_body && !p.str_lane()));
        // e2build4 M-M: the names of this function that may hold a NumPy scalar of the row are THE module-level
        // provenance pass's (`RowProvenance`, computed once in `emit_module` over the whole call graph): never a
        // per-function guess from the signature
        NP_LOCALS.with(|c| {
            *c.borrow_mut() = self.engine_prov.as_ref().map(|p| NpScope {
                names: p.locals.get(func).cloned().unwrap_or_default(),
                rets: std::rc::Rc::clone(&p.rets),
            })
        });
        NP_TEXT.with(|c| c.set(text && !fault("engine_inclusion_open")));
        // e5rows2 N3: a helper (a K2 module's user function other than the entry) names itself in a NumPy refusal
        let helper = self
            .engine
            .as_ref()
            .is_some_and(|p| p.kernel == crate::engine::Kernel::K2 && func != p.target);
        NP_HELPER.with(|c| *c.borrow_mut() = helper.then(|| func.to_string()));
        let mut err: Option<String> = None;
        walk::walk_stmts(body, &mut |s| {
            if err.is_none() {
                if let Err(e) = self.engine_stmt(s, ctx) {
                    err = Some(e);
                }
            }
        });
        NP_LOCALS.with(|c| *c.borrow_mut() = None);
        NP_TEXT.with(|c| c.set(false));
        NP_HELPER.with(|c| *c.borrow_mut() = None);
        err.map_or(Ok(()), Err)
    }

    fn engine_class(&self, e: &Expr, ctx: &FuncContext) -> Result<&'static str, String> {
        match Opnd::of(&self.expr_type(e, ctx)) {
            Opnd::Bool => Ok("bool"),
            Opnd::Int => Ok("int"),
            Opnd::Float => Ok("float"),
            o => Err(no(format!("a `{}` value", o.name()))),
        }
    }

    /// A.4 A4-E: in a STR kernel (an engine str plan's target), a value that is not an int / float / bool is a str
    /// form, whose admission authority is the typed str checker (A4-O O-1, the scalar lowering IS the engine's:
    /// no second lowering); the engine table keeps governing every NUMERIC operation inside the kernel.
    fn str_form(&self, e: &Expr, ctx: &FuncContext) -> bool {
        ctx.str_kernel
            && !matches!(
                Opnd::of(&self.expr_type(e, ctx)),
                Opnd::Bool | Opnd::Int | Opnd::Float
            )
    }

    /// A str kernel's non-numeric expression: no table row of its own (the typed str checker admitted it); every
    /// numeric sub-expression is still checked against the table.
    fn engine_str_children(&self, e: &Expr, ctx: &FuncContext) -> Result<(), String> {
        let mut r = Ok(());
        walk::for_each_child_expr(e, &mut |c| {
            if r.is_ok() {
                r = self.engine_expr(c, ctx);
            }
        });
        r
    }

    fn engine_truth(&self, e: &Expr, ctx: &FuncContext) -> Result<(), String> {
        if self.str_form(e, ctx) {
            return self.engine_expr(e, ctx);
        }
        let c = self.engine_class(e, ctx)?;
        engine_ops::row("truth", c).ok_or_else(|| no(format!("the truth value of a `{c}`")))?;
        included("truth", &[(c, possible_numpy(e))])?;
        self.engine_expr(e, ctx)
    }

    fn engine_binrow(
        &self,
        op: BinOp,
        l: &str,
        r: &str,
        left: &Expr,
        right: &Expr,
    ) -> Result<(), String> {
        let s = sym(op).ok_or_else(|| no(format!("the operator {op:?}")))?;
        included(s, &[(l, possible_numpy(left)), (r, possible_numpy(right))])?;
        if op == BinOp::Pow {
            if let Some(why) = numpy_pow_problem(l, r, left, right) {
                return Err(why);
            }
            if l == "int" && r == "int" && negative_int_literal(right) {
                // `long_pow` hands a negative exponent to `float_pow`: the result is a float for every base
                return Err(no(
                    "`int ** <negative int literal>` (CPython returns a float: it computes \
                     `float(x) ** float(n)`; write the base as `float(x)`)",
                ));
            }
            // the libm-valued rows (`**` with a float operand) go through the control's row lookup
            return math_row(s, &format!("{l},{r}"))
                .map(|_| ())
                .ok_or_else(|| no(format!("`{l} {s} {r}`")));
        }
        engine_ops::row(s, &format!("{l},{r}")).ok_or_else(|| no(format!("`{l} {s} {r}`")))?;
        Ok(())
    }

    /// `and` / `or` consult the table like every other operator (review r1 S4): equal-type operands are the
    /// value-mode rows (`and int,int` ...); mixed operands are truth mode, so each operand's `truth` row.
    fn engine_boolop_row(&self, op: BinOp, l: &str, r: &str) -> Result<(), String> {
        let name = if op == BinOp::And { "and" } else { "or" };
        #[cfg(feature = "test-faults")]
        if crate::test_faults::active().as_deref() == Some("engine_and_or_rows_dropped") {
            // the paired control: with the six rows gone, every `and` / `or` is refused (proves they are consulted)
            return Err(no(format!("`{l} {name} {r}`")));
        }
        if l == r {
            engine_ops::row(name, &format!("{l},{r}"))
                .ok_or_else(|| no(format!("`{l} {name} {r}`")))?;
        } else {
            for c in [l, r] {
                engine_ops::row("truth", c)
                    .ok_or_else(|| no(format!("the truth value of a `{c}` (`{l} {name} {r}`)")))?;
            }
        }
        Ok(())
    }

    /// A `math.<f>` call of the shipped scalar lowering (`f` is the canonical name: the `math.f(x)` spelling or a
    /// `from math import f` alias): its row, or the reason it has none.
    fn engine_math_row(&self, f: &str, args: &[Expr], ctx: &FuncContext) -> Result<(), String> {
        let classes = self.engine_classes(args, ctx)?;
        if matches!(f, "floor" | "ceil") && args.len() == 1 {
            numpy_protocol_problem(&format!("math.{f}"), &classes, &args[0])?;
        }
        self.included_call(&format!("math.{f}"), args, ctx)?;
        math_row(&format!("math.{f}"), &classes)
            .map(|_| ())
            .ok_or_else(|| no(format!("`math.{f}({classes})`")))
    }

    /// An engine-only call (the second half of this file): its row, or the reason it has none.
    fn engine_call_row(
        &self,
        call: EngineCall,
        args: &[Expr],
        ctx: &FuncContext,
    ) -> Result<(), String> {
        let op = call.op();
        match call {
            EngineCall::Hypot => Err(format!(
                "{OP_TAG} `math.hypot` is refused on the engine path: CPython's algorithm needs a fused \
                 multiply-add, which is not linked into an engine kernel"
            )),
            // `math_fmod_impl` returns the host C library's `fmod` for a NaN operand: which NaN, and whether a
            // signalling NaN is quietened, differ between C libraries, so no one kernel is CPython's on every host
            EngineCall::Fmod => Err(format!(
                "{OP_TAG} `math.fmod` is refused on the engine path: CPython returns the host C library's `fmod` \
                 for a NaN operand (which NaN, and whether it is quietened, differ between C libraries), so one \
                 kernel cannot be exact on every host; the function runs on CPython"
            )),
            EngineCall::Round if args.len() == 2 => Err(format!(
                "{OP_TAG} `round(x, ndigits)` is refused on the engine path: its correctly rounded decimal result \
                 needs the number-to-text codec, which is not linked into an engine kernel (`round(x)` is admitted)"
            )),
            EngineCall::Min | EngineCall::Max => {
                if args.len() < 2 {
                    return Err(no(format!(
                        "`{op}` of one argument (it iterates its argument: containers)"
                    )));
                }
                // CPython's loop: the running result is one of the arguments, compared with the next one
                let mut acc = self.engine_class(&args[0], ctx)?;
                // the running result is one of the arguments so far: a possible NumPy scalar if any of them is
                let mut acc_np = possible_numpy(&args[0]);
                for a in &args[1..] {
                    let c = self.engine_class(a, ctx)?;
                    included(op, &[(acc, acc_np), (c, possible_numpy(a))])?;
                    acc_np |= possible_numpy(a);
                    if acc != c {
                        return Err(no(format!(
                            "`{op}` of `{acc}` and `{c}` operands (the result is one of the arguments, so its \
                             type would follow the values; convert the operands to one type, e.g. `float(i)`)"
                        )));
                    }
                    let r = math_row(op, &format!("{acc},{c}"))
                        .ok_or_else(|| no(format!("`{op}({acc}, {c})`")))?;
                    acc = r.5;
                }
                Ok(())
            }
            _ => {
                let classes = self.engine_classes(args, ctx)?;
                if matches!(call, EngineCall::Trunc | EngineCall::Round) && args.len() == 1 {
                    numpy_protocol_problem(op, &classes, &args[0])?;
                }
                self.included_call(op, args, ctx)?;
                math_row(op, &classes)
                    .map(|_| ())
                    .ok_or_else(|| no(format!("`{op}({classes})`")))
            }
        }
    }

    /// The operand classes of a call's arguments, comma-joined (the table's operand key).
    fn engine_classes(&self, args: &[Expr], ctx: &FuncContext) -> Result<String, String> {
        let mut out = Vec::with_capacity(args.len());
        for a in args {
            out.push(self.engine_class(a, ctx)?);
        }
        Ok(out.join(","))
    }

    /// `included` over a call's arguments (each one's class and whether it may be a NumPy scalar).
    fn included_call(&self, op: &str, args: &[Expr], ctx: &FuncContext) -> Result<(), String> {
        let mut ops = Vec::with_capacity(args.len());
        for a in args {
            ops.push((self.engine_class(a, ctx)?, possible_numpy(a)));
        }
        included(op, &ops)
    }

    /// e2build3 M-I: a number-to-text form of `x` (`format`: `str` / an f-string field / a spec; `repr`: `repr` /
    /// `!r` / `ascii` / `!a`) is a composition of the list too; a non-numeric `x` (a str) is the typed str checker's.
    fn included_text(&self, form: &str, x: &Expr, ctx: &FuncContext) -> Result<(), String> {
        match Opnd::of(&self.expr_type(x, ctx)) {
            Opnd::Bool | Opnd::Int | Opnd::Float => {
                included(form, &[(self.engine_class(x, ctx)?, possible_numpy(x))])
            }
            _ => Ok(()),
        }
    }

    fn engine_target(&self, t: &Expr) -> Result<(), String> {
        match &t.kind {
            ExprKind::Name(_) => Ok(()),
            _ => Err(no(
                "a store into a subscript / attribute / unpacking target (containers)",
            )),
        }
    }

    fn engine_stmt(&self, s: &Stmt, ctx: &FuncContext) -> Result<(), String> {
        match &s.kind {
            StmtKind::Expr(e) => self.engine_expr(e, ctx),
            StmtKind::Assign { targets, value } => {
                for t in targets {
                    // A.4 A4-E: a str kernel's tuple unpacking (`a, _, b = s.partition(':')`, A4-O)
                    let unpack = ctx.str_kernel
                        && matches!(&t.kind, ExprKind::Tuple(ts)
                            if ts.iter().all(|x| matches!(x.kind, ExprKind::Name(_))));
                    if !unpack {
                        self.engine_target(t)?;
                    }
                }
                self.engine_expr(value, ctx)
            }
            StmtKind::AugAssign { target, value, .. }
                if self.str_form(target, ctx) || self.str_form(value, ctx) =>
            {
                // A.4 A4-E: `s += t` (the typed str checker's form)
                self.engine_target(target)?;
                self.engine_expr(value, ctx)
            }
            StmtKind::AugAssign { target, op, value } => {
                self.engine_target(target)?;
                let (l, r) = (
                    self.engine_class(target, ctx)?,
                    self.engine_class(value, ctx)?,
                );
                self.engine_binrow(aug_to_binop(*op), l, r, target, value)?;
                self.engine_expr(value, ctx)
            }
            StmtKind::AnnAssign { target, value, .. } => {
                self.engine_target(target)?;
                value.as_ref().map_or(Ok(()), |v| self.engine_expr(v, ctx))
            }
            StmtKind::Return(Some(e)) => self.engine_expr(e, ctx),
            StmtKind::If {
                test, elif_clauses, ..
            } => {
                self.engine_truth(test, ctx)?;
                for (t, _) in elif_clauses {
                    self.engine_truth(t, ctx)?;
                }
                Ok(())
            }
            StmtKind::While { test, .. } => self.engine_truth(test, ctx),
            StmtKind::For { target, iter, .. } => {
                self.engine_target(target)?;
                match &iter.kind {
                    ExprKind::Call {
                        func, args, kwargs, ..
                    } if kwargs.is_empty()
                        && matches!(&func.kind, ExprKind::Name(n) if n == "range"
                                && !self.func_info.contains_key(n.as_str())) =>
                    {
                        // e5rows M4: a FLOAT bound is admitted -- CPython's `range_from_array` converts every
                        // argument with `PyNumber_Index` (`Objects/abstract.c::_PyNumber_Index`), which raises
                        // TypeError for a float (a Python or a NumPy float alike), so the loop header lowers to
                        // "evaluate the arguments, raise TypeError" (`emit_for_range_float_raise`) and the
                        // engine's rerun hands CPython's own exception for the row
                        for a in args {
                            let class = self.engine_class(a, ctx)?;
                            if class != "int" && (class != "float" || range_float_refused()) {
                                return Err(no("a `range` bound that is not an int"));
                            }
                            self.engine_expr(a, ctx)?;
                        }
                        Ok(())
                    }
                    // A.4 A4-E: a str kernel iterates a str / list[str] / tuple[str] (the typed str checker's forms)
                    _ if self.str_form(iter, ctx) => self.engine_expr(iter, ctx),
                    _ => Err(no(
                        "a `for` loop over anything but `range(...)` (iteration over containers)",
                    )),
                }
            }
            StmtKind::Raise(Some(e), _) => match &e.kind {
                ExprKind::Name(_) => Ok(()),
                ExprKind::Call { func, args, .. } if matches!(func.kind, ExprKind::Name(_)) => {
                    for a in args {
                        if !matches!(a.kind, ExprKind::StringLiteral(_)) {
                            self.engine_expr(a, ctx)?;
                        }
                    }
                    Ok(())
                }
                _ => Err(no("this `raise` form")),
            },
            StmtKind::Assert { test, msg } => {
                self.engine_truth(test, ctx)?;
                match msg {
                    Some(m) if !matches!(m.kind, ExprKind::StringLiteral(_)) => {
                        self.engine_expr(m, ctx)
                    }
                    _ => Ok(()),
                }
            }
            // control flow / the rest (the analysis refuses every other statement kind)
            _ => Ok(()),
        }
    }

    fn engine_expr(&self, e: &Expr, ctx: &FuncContext) -> Result<(), String> {
        if ctx.str_kernel {
            if let Some(r) = self.engine_str_expr(e, ctx) {
                return r;
            }
        }
        match &e.kind {
            ExprKind::IntLiteral(_)
            | ExprKind::FloatLiteral(_)
            | ExprKind::BoolLiteral(_)
            | ExprKind::NoneLiteral
            | ExprKind::Name(_) => Ok(()),
            ExprKind::Attribute { value, attr, .. }
                if matches!(&value.kind, ExprKind::Name(m) if m == "math")
                    && math_constant_value(attr).is_some() =>
            {
                Ok(()) // an inline f64 constant (math.pi / e / tau / inf): no import
            }
            ExprKind::BinOp { left, op, right } => {
                let (l, r) = (
                    self.engine_class(left, ctx)?,
                    self.engine_class(right, ctx)?,
                );
                if matches!(op, BinOp::And | BinOp::Or) {
                    self.engine_boolop_row(*op, l, r)?;
                    let name = if *op == BinOp::And { "and" } else { "or" };
                    included(
                        name,
                        &[(l, possible_numpy(left)), (r, possible_numpy(right))],
                    )?;
                } else {
                    self.engine_binrow(*op, l, r, left, right)?;
                }
                self.engine_expr(left, ctx)?;
                self.engine_expr(right, ctx)
            }
            ExprKind::UnaryOp { op, operand } => {
                let c = self.engine_class(operand, ctx)?;
                let name = match op {
                    UnaryOp::Not => "not",
                    UnaryOp::Neg => "neg",
                    UnaryOp::Pos => "pos",
                    UnaryOp::BitNot => "invert",
                };
                engine_ops::row(name, c).ok_or_else(|| no(format!("`{name}` of a `{c}`")))?;
                // a sign on a numeric LITERAL (`-1`, `-0.5`) is a constant, which CPython folds at compile time
                // (`Python/ast_opt.c:fold_unaryop`), not a composition evaluated per row
                let literal = matches!(
                    operand.kind,
                    ExprKind::IntLiteral(_) | ExprKind::FloatLiteral(_)
                ) && matches!(op, UnaryOp::Neg | UnaryOp::Pos);
                if !literal {
                    included(name, &[(c, possible_numpy(operand))])?;
                }
                self.engine_expr(operand, ctx)
            }
            ExprKind::Compare { left, comparisons } => {
                let mut prev: &Expr = left;
                for (op, x) in comparisons {
                    let (l, r) = (self.engine_class(prev, ctx)?, self.engine_class(x, ctx)?);
                    self.engine_binrow(*op, l, r, prev, x)?;
                    prev = x;
                }
                self.engine_expr(left, ctx)?;
                for (_, x) in comparisons {
                    self.engine_expr(x, ctx)?;
                }
                Ok(())
            }
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                self.engine_truth(test, ctx)?;
                self.engine_expr(body, ctx)?;
                self.engine_expr(else_body, ctx)
            }
            ExprKind::Call {
                func, args, kwargs, ..
            } => {
                if !kwargs.is_empty() {
                    return Err(no("a keyword argument"));
                }
                if let Some(call) = self.engine_call_of(func, &|n| ctx.get_local(n).is_some()) {
                    self.engine_call_row(call, args, ctx)?;
                } else if let Some(f) = self.math_callee(func, ctx) {
                    // V-A3-1's planted import SOURCE (`math_import_source_fault`, test-faults builds only) admits
                    // every `math.<f>` the lowering knows, so the import rule's authority is the one barrier left
                    if !math_import_source_fault() {
                        self.engine_math_row(&f, args, ctx)?;
                    }
                } else {
                    match &func.kind {
                        ExprKind::Name(n) if self.func_info.contains_key(n.as_str()) => {}
                        ExprKind::Name(n)
                            if matches!(n.as_str(), "abs" | "int" | "float") && args.len() == 1 =>
                        {
                            let c = self.engine_class(&args[0], ctx)?;
                            engine_ops::row(n, c).ok_or_else(|| no(format!("`{n}({c})`")))?;
                            included(n, &[(c, possible_numpy(&args[0]))])?;
                        }
                        // the two-argument builtin `pow(x, y)` is `x ** y` (CPython: both are `nb_power`)
                        ExprKind::Name(n) if n == "pow" && args.len() == 2 => {
                            let (l, r) = (
                                self.engine_class(&args[0], ctx)?,
                                self.engine_class(&args[1], ctx)?,
                            );
                            self.engine_binrow(BinOp::Pow, l, r, &args[0], &args[1])?;
                        }
                        ExprKind::Name(n) => return Err(no(format!("the builtin `{n}`"))),
                        ExprKind::Attribute { value, attr, .. } if matches!(&value.kind, ExprKind::Name(m) if m == "math") =>
                        {
                            return Err(no(format!("`math.{attr}`")));
                        }
                        _ => return Err(no("this call")),
                    }
                }
                for a in args {
                    self.engine_expr(a, ctx)?;
                }
                Ok(())
            }
            other => Err(no(format!(
                "this expression ({}: containers, strings, subscripts and lambdas are not compiled on the engine path yet)",
                super::expr_kind_name(&Expr::new(other.clone(), e.span))
            ))),
        }
    }

    /// A.4 A4-E: the str forms of a str kernel (None = a numeric form: the table decides). A str-valued
    /// expression, a comparison / boolean / conditional with a str operand, and the str builtins / methods / user
    /// calls the typed str checker admitted take no table row of their own; their numeric sub-expressions do.
    fn engine_str_expr(&self, e: &Expr, ctx: &FuncContext) -> Option<Result<(), String>> {
        // E2.2: number to text. A formatting form is recognised by THE recogniser of the typed str checker
        // (`fmt_admit::form_of`) or is one of the spec / conversion helpers an f-string field lowers to; it takes no
        // table row of its own (the typed str checker admitted it, the codec is linked by `crm::publish`), and its
        // operands are checked as any other sub-expression.
        if let Some(r) = self.engine_format_form(e, ctx) {
            return Some(r);
        }
        let any_str = |xs: &[&Expr]| xs.iter().any(|x| self.str_form(x, ctx));
        let str_form = match &e.kind {
            ExprKind::StringLiteral(_)
            | ExprKind::FString { .. }
            | ExprKind::List(_)
            | ExprKind::Tuple(_)
            | ExprKind::ListComp { .. }
            | ExprKind::GeneratorExp { .. }
            | ExprKind::Slice { .. }
            | ExprKind::Subscript { .. }
            | ExprKind::Attribute { .. } => true,
            ExprKind::BinOp { left, right, .. } => any_str(&[&**left, &**right]),
            ExprKind::Compare { left, comparisons } => {
                self.str_form(left, ctx) || comparisons.iter().any(|(_, x)| self.str_form(x, ctx))
            }
            ExprKind::UnaryOp { operand, .. } => self.str_form(operand, ctx),
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => any_str(&[&**test, &**body, &**else_body]),
            // `isinstance(x, T)`: the typed str checker admitted the class argument (a name / `type(None)` / a tuple
            // of them, R-A4-23); only the operand is an expression
            ExprKind::Call { func, args, .. }
                if matches!(&func.kind, ExprKind::Name(n) if n == "isinstance")
                    && args.len() == 2 =>
            {
                return Some(self.engine_expr(&args[0], ctx));
            }
            ExprKind::Call { func, args, .. } => {
                // e2build3 M-I: in the text scope a `math.<f>(..)` / engine call is a NUMERIC composition (the table
                // and the inclusion list decide it), not a str method call
                let numeric_call = NP_TEXT.with(|c| c.get())
                    && (self.math_callee(func, ctx).is_some()
                        || self
                            .engine_call_of(func, &|n| ctx.get_local(n).is_some())
                            .is_some());
                (matches!(func.kind, ExprKind::Attribute { .. }) && !numeric_call)
                    || self.str_form(e, ctx)
                    || args.iter().any(|a| self.str_form(a, ctx))
                    || matches!(&func.kind, ExprKind::Name(n) if self.func_info.contains_key(n.as_str()))
            }
            _ => false,
        };
        str_form.then(|| self.engine_str_children(e, ctx))
    }
}

impl WasmEmitter {
    /// E2.2: `Some(verdict)` when `e` is a number-to-text form (`None`: not one). The one engine-specific rule is the
    /// row kernel's NumPy scalar (plan section 1): `repr` / `!r` / `ascii` / `!a` of a value that can derive from a
    /// row field differs from CPython's text of the Python scalar (`np.float64(0.5)`), so it is refused, keyed.
    fn engine_format_form(&self, e: &Expr, ctx: &FuncContext) -> Option<Result<(), String>> {
        use pyths_hir::wasm_analysis::str_subset::fmt_admit::{form_of, Form, TPart};
        let reprs: Vec<&Expr> = match (form_of(e), format_helper(e)) {
            (Some(Form::Builtin("repr", x, _)), _) => vec![x],
            (Some(Form::Builtin(..)) | Some(Form::FString(_)), _) => Vec::new(),
            (Some(Form::Template(Ok(parts), args)), _) => parts
                .iter()
                .filter_map(|p| match p {
                    TPart::Field {
                        index,
                        conv: Some('r' | 'a'),
                        ..
                    } => args.get(*index),
                    _ => None,
                })
                .collect(),
            (Some(Form::Template(Err(_), _)), _) => Vec::new(),
            (None, Some(("pyRepr" | "pyAscii", [inner]))) => vec![inner],
            (None, Some(_)) => Vec::new(),
            (None, None) => return None,
        };
        // e2build3 M-I: every value the form converts to text is a composition of the inclusion list: the `repr`
        // forms under `repr`, the others (`str`, a field with or without a spec) under `format`
        let texts: Vec<&Expr> = match (form_of(e), format_helper(e)) {
            (Some(Form::Builtin(_, x, _)), _) => vec![x],
            (Some(Form::Template(Ok(parts), args)), _) => parts
                .iter()
                .filter_map(|p| match p {
                    TPart::Field { index, .. } => args.get(*index),
                    _ => None,
                })
                .collect(),
            (None, Some((_, [v, ..]))) => vec![v],
            _ => Vec::new(),
        };
        for x in texts {
            let form = if reprs.iter().any(|r| std::ptr::eq(*r, x)) {
                "repr"
            } else {
                "format"
            };
            if let Err(why) = self.included_text(form, x, ctx) {
                // a NumPy `repr` keeps its own keyed message below (the same verdict; its control admits it)
                if !(form == "repr" && possible_numpy(x)) {
                    return Some(Err(why));
                }
            }
        }
        if !fault("engine_np_repr_admitted") && !E2RulesLifted::active() {
            if let Some(x) = reprs.iter().find(|x| possible_numpy(x)) {
                return Some(Err(format!(
                    "`repr` / `!r` of `{}`, which can be a NumPy scalar of the row (`DataFrame.apply(axis=1)` hands \
                     the kernel `np.float64` / `np.int64` / `np.bool_`, whose repr is not the Python scalar's), is not \
                     modelled on the engine path; use `str(..)` or a format spec",
                    super::expr_kind_name(x)
                )));
            }
        }
        match format_helper(e) {
            // a spec helper's operands: the value (and a dynamic spec); the literal spec record is not an expression
            // the kernel evaluates per row (the `.ps` parser's spec reader built it)
            Some(("pyFormatDynamic", [v, spec])) => Some(
                self.engine_expr(v, ctx)
                    .and_then(|_| self.engine_expr(spec, ctx)),
            ),
            Some((_, [v, ..])) => Some(self.engine_expr(v, ctx)),
            _ => Some(self.engine_str_children(e, ctx)),
        }
    }
}

/// The f-string field helpers (`$rt:pyFixed` / `pyFormatSpec` / `pyFormatDynamic`, the conversions `pyRepr` /
/// `pyStr` / `pyAscii`): format forms, never builtins of the operation table.
fn format_helper(e: &Expr) -> Option<(&str, &[Expr])> {
    match &e.kind {
        ExprKind::Call { func, args, .. } => match &func.kind {
            ExprKind::Name(n) => match pyths_syntax::ast::runtime_ref_helper(n) {
                Some(
                    h @ ("pyFixed" | "pyFormatSpec" | "pyFormatDynamic" | "pyRepr" | "pyStr"
                    | "pyAscii"),
                ) => Some((h, args.as_slice())),
                _ => None,
            },
            _ => None,
        },
        _ => None,
    }
}

// ------------------------------------------------------------------- the row kernel's possible NumPy scalars
// A row kernel (K2) reads its fields from the row pandas hands `DataFrame.apply(axis=1)`. Under a numeric common
// row dtype (`int64`, `Int64`, `float64`, `Float64`) a field is a NumPy scalar (`np.int64` / `np.float64`), under
// `object` the Python object; the compile does not know which, so a value that can derive from a field is a
// POSSIBLE NumPy scalar. Such a value reads the same as the Python scalar of its class in every operation whose
// CPython result is decided by the VALUE (arithmetic, comparisons, `math.<f>` through `PyFloat_AsDouble`, `abs`,
// `min` / `max`), but not where it is decided by the operand's TYPE PROTOCOL:
//   * `math.floor` / `math.ceil` of an int: `np.int64` has no `__floor__` / `__ceil__`, so CPython converts it to
//     a double first (lossy above 2**53; `np.bool_`'s double is its int, the same result);
//   * `math.trunc` of an int / bool, `round` of a bool: `np.int64` has no `__trunc__`, `np.bool_` neither
//     `__trunc__` nor `__round__` (CPython raises `TypeError`); `np.float64` is a `float` subclass (same results);
//   * `**` / `pow(x, y)`: NumPy's `power` (`inf` / `nan` with a warning, a wrapped int, `ValueError` for a negative
//     int exponent) where `float_pow` / `long_pow` raise. An int base to a non-negative int LITERAL keeps main's
//     row: NumPy's int power has the same value until it wraps, where the kernel refuses loudly.
// These are refused with the reason, never lowered with the Python protocol.

thread_local! {
    /// The locals of the row kernel being checked that may hold a NumPy scalar (`None`: not a row kernel).
    static NP_LOCALS: std::cell::RefCell<Option<NpScope>> = const { std::cell::RefCell::new(None) };
    /// The helper (a K2 module's user function other than the entry) being checked, for the refusal's wording.
    static NP_HELPER: std::cell::RefCell<Option<String>> = const { std::cell::RefCell::new(None) };
}

/// The refusal's note when the possible NumPy scalar reached a helper through a call.
fn via_helper() -> String {
    NP_HELPER.with(|c| {
        c.borrow().as_ref().map_or(String::new(), |h| {
            format!(
                " [numpy-through-call] (the value reaches the helper `{h}` through a call: CPython passes the \
                 argument object unchanged, so a row field's NumPy scalar is one inside `{h}` too)"
            )
        })
    })
}

/// The provenance in force while one function of a row module is checked: the names that may hold a NumPy scalar
/// (its parameters and locals), and per user function of the module whether its RESULT may be one.
pub(super) struct NpScope {
    names: std::collections::BTreeSet<String>,
    rets: std::rc::Rc<std::collections::BTreeMap<String, bool>>,
}

/// e2build4 M-M: THE scalar-class provenance of a row (K2) engine module -- which values may be a NumPy scalar pandas
/// handed the kernel (`np.int64` / `np.float64` under a numeric common row dtype, and every value derived from one: a
/// comparison's `np.bool_`, an operator's result, a helper's parameter or result). CPython passes an argument and
/// returns a value as the SAME object (`Python/ceval.c:initialize_locals`, `RETURN_VALUE`; an annotation converts
/// nothing), so the class crosses every call: a parameter may hold one iff some call site passes it one, a function's
/// result iff one of its `return` values may be one, a local iff one of its assignments may be one. Computed once per
/// module, to a fixpoint over every user function (`WasmEmitter::row_provenance`); `possible_numpy` -- the one
/// reader of the class (the inclusion key, the protocol and power guards, the `repr` refusal) -- consults it.
pub(super) struct RowProvenance {
    /// per user function: its parameters and locals that may hold a NumPy scalar
    pub(super) locals: std::collections::BTreeMap<String, std::collections::BTreeSet<String>>,
    /// per user function: may its result be a NumPy scalar
    pub(super) rets: std::rc::Rc<std::collections::BTreeMap<String, bool>>,
}

impl WasmEmitter {
    /// The [`RowProvenance`] of a K2 engine module (None for every other module: K1 hands Python objects,
    /// `pandas/core/algorithms.py:map_array` over `astype(object)`). Seeds: the target's int / float field variables
    /// (a bool field never is NumPy: a bool column makes the common row dtype `object`). Then, to a fixpoint over every
    /// user function: each call site's positional arguments flow into the callee's parameters (a keyword argument or a
    /// spread is refused in every engine function; a parameter left to its default receives a Python constant), each
    /// function's `return` values into its result, each assignment into its target.
    pub(super) fn row_provenance(
        &self,
        module: &pyths_syntax::ast::Module,
        analysis: &pyths_hir::wasm_analysis::WasmAnalysis,
    ) -> Option<RowProvenance> {
        use std::collections::{BTreeMap, BTreeSet};
        let plan = self.engine.as_ref()?;
        if plan.kernel != crate::engine::Kernel::K2 {
            return None;
        }
        // every user function of the module (the generated `$pyths_*` helpers are scalar code of the engine)
        let mut fns: BTreeMap<String, (&[Stmt], Vec<String>)> = BTreeMap::new();
        for info in analysis.eligible.values() {
            if crate::engine::is_engine_helper(&info.name) {
                continue;
            }
            if let StmtKind::FuncDef { body, params, .. } = &module.body[info.stmt_index].kind {
                fns.insert(
                    info.name.clone(),
                    (
                        body.as_slice(),
                        params.iter().map(|p| p.name.clone()).collect(),
                    ),
                );
            }
        }
        let mut seeds: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
        seeds.entry(plan.target.clone()).or_default().extend(
            plan.columns
                .iter()
                .enumerate()
                .filter(|(_, l)| {
                    matches!(
                        l.scalar,
                        crate::engine::Scalar::Int | crate::engine::Scalar::Float
                    )
                })
                .map(|(i, _)| crate::engine::field_var(i)),
        );
        let mut rets: BTreeMap<String, bool> = fns.keys().map(|f| (f.clone(), false)).collect();
        // (e5rows2 N3's paired control, `engine_np_call_provenance_dropped`, is the same cut: provenance stopped at a
        // call, each function seeded alone)
        let boundary_dropped =
            fault("engine_provenance_call_boundary_dropped") || helper_provenance_dropped();
        loop {
            let mut changed = false;
            let mut locals: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
            for (f, (body, _)) in &fns {
                let np = numpy_locals(body, seeds.get(f).cloned().unwrap_or_default(), &rets);
                // the result: any `return` value
                let mut ret = false;
                walk::walk_stmts(body, &mut |s| {
                    if let StmtKind::Return(Some(e)) = &s.kind {
                        ret |= may_be_numpy(e, &np, &rets);
                    }
                });
                if ret && !rets[f] && !boundary_dropped {
                    rets.insert(f.clone(), true);
                    changed = true;
                }
                // the call sites: each argument into the callee's parameter
                let mut flows: Vec<(String, String)> = Vec::new();
                walk::walk_body_exprs(body, &mut |e| {
                    // (a call with a keyword argument is refused in every function of an engine module --
                    // `engine_expr`: "a keyword argument" -- and a `*xs` spread is a container, refused there too:
                    // only positional arguments reach a lowering; a parameter left to its default receives a
                    // Python constant)
                    let ExprKind::Call { func, args, .. } = &e.kind else {
                        return;
                    };
                    let ExprKind::Name(g) = &func.kind else {
                        return;
                    };
                    let Some((_, gparams)) = fns.get(g.as_str()) else {
                        return;
                    };
                    for (a, p) in args.iter().zip(gparams) {
                        if may_be_numpy(a, &np, &rets) {
                            flows.push((g.clone(), p.clone()));
                        }
                    }
                });
                if !boundary_dropped {
                    for (g, p) in flows {
                        changed |= seeds.entry(g).or_default().insert(p);
                    }
                }
                locals.insert(f.clone(), np);
            }
            if !changed {
                return Some(RowProvenance {
                    locals,
                    rets: std::rc::Rc::new(rets),
                });
            }
        }
    }
}

/// Can `e` be a NumPy scalar, given the possible-NumPy names `np` of its function and the possible-NumPy results
/// `rets` of the module's user functions? `int()`, `float()`, `round()`, `len()`, `bool()`, `not` and every `math`
/// function return Python objects; an operator, `abs`, `min` / `max` / `pow` and a conditional pass a NumPy operand
/// through; a user function's call is its result's provenance (`RowProvenance`), whatever its arguments.
fn may_be_numpy(
    e: &Expr,
    np: &std::collections::BTreeSet<String>,
    rets: &std::collections::BTreeMap<String, bool>,
) -> bool {
    let any = |xs: &mut dyn Iterator<Item = &Expr>| {
        for x in xs {
            if may_be_numpy(x, np, rets) {
                return true;
            }
        }
        false
    };
    match &e.kind {
        ExprKind::Name(n) => np.contains(n.as_str()),
        ExprKind::IntLiteral(_)
        | ExprKind::FloatLiteral(_)
        | ExprKind::BoolLiteral(_)
        | ExprKind::NoneLiteral
        | ExprKind::StringLiteral(_)
        | ExprKind::Attribute { .. } => false,
        ExprKind::UnaryOp { op, operand } => *op != UnaryOp::Not && may_be_numpy(operand, np, rets),
        ExprKind::BinOp { left, right, .. } => any(&mut [&**left, &**right].into_iter()),
        ExprKind::Compare { left, comparisons } => {
            may_be_numpy(left, np, rets) || any(&mut comparisons.iter().map(|(_, x)| x))
        }
        ExprKind::IfExpr {
            body, else_body, ..
        } => any(&mut [&**body, &**else_body].into_iter()),
        ExprKind::Call { func, args, .. } => match &func.kind {
            // a user function (it shadows a builtin of the same name): its result's provenance
            ExprKind::Name(n) if rets.contains_key(n.as_str()) => rets[n.as_str()],
            ExprKind::Name(n)
                if matches!(n.as_str(), "int" | "float" | "round" | "len" | "bool") =>
            {
                false
            }
            ExprKind::Name(n) if crate::engine::is_engine_helper(n) => {
                // the slot helpers return their first argument (`val`, `conv`, `ret`); the others a Python bool
                let h = crate::engine::engine_name(crate::engine::NameClass::Helper, "");
                let base = n.strip_prefix(h.as_str()).unwrap_or("");
                ["val_", "conv_", "ret_", "retplain_"]
                    .iter()
                    .any(|p| base.starts_with(p))
                    && args.first().is_some_and(|a| may_be_numpy(a, np, rets))
            }
            ExprKind::Attribute { value, .. } if matches!(&value.kind, ExprKind::Name(m) if m == "math") => {
                false
            }
            _ => any(&mut args.iter()),
        },
        _ => {
            let mut hit = false;
            walk::for_each_child_expr(e, &mut |c| hit |= may_be_numpy(c, np, rets));
            hit
        }
    }
}

/// The names of a function of a row module that may hold a NumPy scalar: `seeds` (its fields / parameters, from
/// `RowProvenance`), then every target of an assignment (plain, augmented, annotated) whose value may be one, to a
/// fixed point (flow-insensitive: a local is possible if ANY of its assignments is). A `for` target over `range` is a
/// Python int.
fn numpy_locals(
    body: &[Stmt],
    seeds: std::collections::BTreeSet<String>,
    rets: &std::collections::BTreeMap<String, bool>,
) -> std::collections::BTreeSet<String> {
    let mut np = seeds;
    loop {
        let before = np.len();
        let mut found: Vec<String> = Vec::new();
        walk::walk_stmts(body, &mut |s| {
            let (targets, v): (Vec<&Expr>, bool) = match &s.kind {
                StmtKind::Assign { targets, value } => {
                    (targets.iter().collect(), may_be_numpy(value, &np, rets))
                }
                StmtKind::AugAssign { target, value, .. } => (
                    vec![target],
                    may_be_numpy(value, &np, rets) || may_be_numpy(target, &np, rets),
                ),
                StmtKind::AnnAssign {
                    target,
                    value: Some(value),
                    ..
                } => (vec![target], may_be_numpy(value, &np, rets)),
                _ => (Vec::new(), false),
            };
            if v {
                for t in targets {
                    if let ExprKind::Name(n) = &t.kind {
                        found.push(n.clone());
                    }
                }
            }
        });
        np.extend(found);
        if np.len() == before {
            return np;
        }
    }
}

/// The current row kernel's verdict on `e` (false outside a row kernel).
fn possible_numpy(e: &Expr) -> bool {
    NP_LOCALS.with(|c| {
        c.borrow()
            .as_ref()
            .is_some_and(|s| may_be_numpy(e, &s.names, &s.rets))
    }) && !np_protocol_unchecked()
}

/// `math.floor` / `math.ceil` / `math.trunc` / `round` of a possible NumPy scalar whose class has no such method.
fn numpy_protocol_problem(op: &str, class: &str, arg: &Expr) -> Result<(), String> {
    // (`np.bool_` has no `__floor__` either, but its float is its int: `floor` / `ceil` give the same int)
    let missing = matches!(
        (op, class),
        ("math.floor" | "math.ceil", "int") | ("math.trunc", "int" | "bool") | ("round", "bool")
    );
    if missing && possible_numpy(arg) {
        return Err(format!(
            "{OP_TAG} `{op}` of a row field's `{class}` value is refused on the engine path: pandas hands a row \
             kernel a NumPy scalar under a numeric row dtype, which has no `__{m}__`, so CPython {how} \
             (convert it first: `{op}(float(...))` or `int(...)`)",
            m = op.trim_start_matches("math."),
            how = if matches!(op, "math.floor" | "math.ceil") {
                "converts it to a float first (inexact above 2**53)"
            } else {
                "raises TypeError"
            }
        ) + &via_helper());
    }
    Ok(())
}

/// `**` / `pow(x, y)` with a possible NumPy operand: NumPy's `power`, unless it is an int base to a non-negative int
/// literal (main's row, the same value until NumPy wraps, where the kernel refuses loudly).
fn numpy_pow_problem(l: &str, r: &str, left: &Expr, right: &Expr) -> Option<String> {
    if !(possible_numpy(left) || possible_numpy(right)) {
        return None;
    }
    let literal = match &right.kind {
        ExprKind::IntLiteral(n) => *n >= 0,
        // `-0` is the literal 0 (the parser's unary minus over it)
        ExprKind::UnaryOp {
            op: UnaryOp::Neg,
            operand,
        } => matches!(operand.kind, ExprKind::IntLiteral(0)),
        _ => false,
    };
    if l == "int" && r == "int" && literal {
        return None;
    }
    Some(format!(
        "{OP_TAG} `{l} ** {r}` over a row field is refused on the engine path: pandas hands a row kernel a NumPy \
         scalar under a numeric row dtype, and NumPy's power gives `inf` / `nan` / a wrapped int where CPython's \
         `float` / `int` power raises (convert the operands first: `float(...) ** ...`)"
    ) + &via_helper())
}

/// The paired control of e5rows M4: a float `range` bound refused again (the pre-E5 admission).
fn range_float_refused() -> bool {
    fault("engine_range_float_refused")
}

/// The paired control of e5rows2 N3: NumPy provenance stops at a call (each function seeded alone, as round 1).
fn helper_provenance_dropped() -> bool {
    fault("engine_np_call_provenance_dropped")
}

thread_local! {
    /// E2: the function being checked is in an engine module's TEXT scope (see `engine_ops_check`).
    static NP_TEXT: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

thread_local! {
    /// e2build8: E2's own text-kernel rules are LIFTED for this compile (see [`E2RulesLifted`]).
    static E2_LIFTED: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

/// While alive, the rules E2 added for a kernel that builds text do not refuse: the text scope's inclusion list
/// ([`included`]) and the row kernel's NumPy-`repr` rule here, and the Unicode-database refusal in
/// `codegen_engine_with`. Every other check (the HIR admission, the typed str checker, the operation table) runs
/// unchanged. Held only by `codegen_engine_with`'s probing compile, whose module is discarded: it answers "is an E2
/// rule the ONLY thing that refuses this kernel?", never what ships.
pub(crate) struct E2RulesLifted(());

impl E2RulesLifted {
    pub(crate) fn on() -> Self {
        E2_LIFTED.with(|c| c.set(true));
        E2RulesLifted(())
    }

    pub(crate) fn active() -> bool {
        E2_LIFTED.with(|c| c.get())
    }
}

impl Drop for E2RulesLifted {
    fn drop(&mut self) {
        E2_LIFTED.with(|c| c.set(false));
    }
}

/// The NumPy class of a Python operand class (the scalar pandas hands a row kernel under a numeric row dtype, and every
/// value derived from one).
fn np_class(c: &str) -> &'static str {
    match c {
        "int" => "np.int64",
        "float" => "np.float64",
        "bool" => "np.bool_",
        _ => "?",
    }
}

/// e2build3 M-I: THE admission of a composition in the text scope. `operands` are each operand's Python class (the
/// lowering's representation) and whether it may be a NumPy scalar of the row (`possible_numpy`); every combination
/// of the classes the operands can take (the Python class, and the NumPy one when possible) must be an entry of the
/// INCLUSION list. Outside the text scope the list is not read (every module the merge base compiles keeps its
/// admission). An entry is on the list only where its result is established equal to pandas' (`engine="python"`)
/// for every edge value: the shipped engine on the Python scalars against CPython (value, type and exception; a
/// refusal where CPython returns a value fails), and CPython on the NumPy scalars against CPython on the Python
/// scalars (value, result class, exception class). Everything else is refused, so the kernel is routed (CPython's
/// result by default; `fallback="raise"` raises).
fn included(op: &str, operands: &[(&str, bool)]) -> Result<(), String> {
    if !NP_TEXT.with(|c| c.get()) || E2RulesLifted::active() {
        return Ok(());
    }
    let mut keys: Vec<String> = vec![String::new()];
    for (c, np) in operands {
        let mut next = Vec::with_capacity(keys.len() * 2);
        for k in &keys {
            let sep = if k.is_empty() { "" } else { "," };
            next.push(format!("{k}{sep}{c}"));
            if *np {
                next.push(format!("{k}{sep}{}", np_class(c)));
            }
        }
        keys = next;
    }
    for k in keys {
        let planted =
            (op == "+" && k.contains("np.bool_") && fault("engine_inclusion_unchecked_entry"))
                || ((op == "%" || op == "math.atan2")
                    && k.contains("float")
                    && fault("engine_inclusion_restored_entry"));
        if !planted && !engine_inclusion::INCLUSION.contains(&(op, k.as_str())) {
            return Err(format!(
                "{OP_TAG} `{op}` of `{k}` in a kernel that builds text is not on the engine's inclusion list: a \
                 composition is admitted there only where its result is established equal to pandas' on every edge \
                 value (`np.*` is the NumPy scalar pandas hands a row kernel under a numeric row dtype, including a \
                 comparison's `np.bool_`); the function runs on CPython"
            ));
        }
    }
    Ok(())
}

/// The paired control: the possible-NumPy check off (a row field passes as the Python scalar of its class).
fn np_protocol_unchecked() -> bool {
    fault("engine_np_protocol_unchecked")
}

// ------------------------------------------------------------------------------------ the engine-only calls
/// One engine-only call.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum EngineCall {
    Min,
    Max,
    Round,
    Trunc,
    IsFinite,
    IsInf,
    CopySign,
    Fmod,
    /// `math.hypot`: passes the HIR so that the operation table refuses it with its reason; never lowered.
    Hypot,
}

impl EngineCall {
    /// The call's operation name in `engine_ops::ENGINE_OPS`.
    pub(crate) fn op(self) -> &'static str {
        match self {
            EngineCall::Min => "min",
            EngineCall::Max => "max",
            EngineCall::Round => "round",
            EngineCall::Trunc => "math.trunc",
            EngineCall::IsFinite => "math.isfinite",
            EngineCall::IsInf => "math.isinf",
            EngineCall::CopySign => "math.copysign",
            EngineCall::Fmod => "math.fmod",
            EngineCall::Hypot => "math.hypot",
        }
    }

    /// The engine-only call a callee expression names, by spelling alone (`None` for every other callee).
    fn of_callee(callee: &Expr) -> Option<EngineCall> {
        match &callee.kind {
            ExprKind::Name(n) => match n.as_str() {
                "min" => Some(EngineCall::Min),
                "max" => Some(EngineCall::Max),
                "round" => Some(EngineCall::Round),
                _ => None,
            },
            ExprKind::Attribute { value, attr, .. } if matches!(&value.kind, ExprKind::Name(m) if m == "math") => {
                match attr.as_str() {
                    "trunc" => Some(EngineCall::Trunc),
                    "isfinite" => Some(EngineCall::IsFinite),
                    "isinf" => Some(EngineCall::IsInf),
                    "copysign" => Some(EngineCall::CopySign),
                    "fmod" => Some(EngineCall::Fmod),
                    "hypot" => Some(EngineCall::Hypot),
                    _ => None,
                }
            }
            _ => None,
        }
    }
}

impl WasmEmitter {
    /// The engine-only call `callee` resolves to: only in an engine module, and only when the name is the
    /// builtin (a user `def` or a local binding of `min` / `max` / `round` shadows it, as in CPython).
    pub(crate) fn engine_call_of(
        &self,
        callee: &Expr,
        binds_locally: &dyn Fn(&str) -> bool,
    ) -> Option<EngineCall> {
        self.engine.as_ref()?;
        if let ExprKind::Name(n) = &callee.kind {
            if self.user_def_names.contains(n.as_str()) || binds_locally(n) {
                return None;
            }
        }
        EngineCall::of_callee(callee)
    }

    /// The result representation of an engine-only call (`None`: not one). `min` / `max` of equal operand classes
    /// keep that class (the result IS one of the arguments); a mixed call has no row, and its join is only the
    /// type the typed checks see before the table refuses it.
    pub(crate) fn engine_call_repr(
        &self,
        callee: &Expr,
        args: &[Expr],
        env: &dyn ReprEnv,
    ) -> Option<NumRepr> {
        let call = self.engine_call_of(callee, &|n| env.binds_locally(n))?;
        Some(match call {
            // `round(x, ndigits)` keeps the type of `x` (it has no row: the table refuses it with its reason)
            EngineCall::Round if args.len() == 2 => match self.repr_of(&args[0], env) {
                NumRepr::Float => NumRepr::Float,
                _ => NumRepr::Int,
            },
            EngineCall::Round | EngineCall::Trunc => NumRepr::Int,
            EngineCall::IsFinite | EngineCall::IsInf => NumRepr::Bool,
            EngineCall::CopySign | EngineCall::Fmod | EngineCall::Hypot => NumRepr::Float,
            EngineCall::Min | EngineCall::Max => {
                let reprs: Vec<NumRepr> = args.iter().map(|a| self.repr_of(a, env)).collect();
                match reprs.first() {
                    Some(first) if reprs.iter().all(|r| r == first) => *first,
                    Some(_) if reprs.contains(&NumRepr::Float) => NumRepr::Float,
                    _ => NumRepr::Int,
                }
            }
        })
    }

    /// Push `arg` as an f64: a float as it is, an int through the exact conversion (CPython's `PyFloat_AsDouble`).
    fn emit_engine_f64(&self, arg: &Expr, ctx: &mut FuncContext, func: &mut Function) {
        let at = self.expr_type(arg, ctx);
        self.emit_expr(arg, ctx, func);
        match at {
            WasmType::F64 => {}
            WasmType::I64 => {
                func.instruction(&Instruction::F64ConvertI64S);
            }
            // a bool operand of `math.copysign` has no table row
            _ => self.refuse_engine_call("an argument that is not a float or an int", func),
        }
    }

    fn refuse_engine_call(&self, what: &str, func: &mut Function) {
        self.refuse_at_emit(
            format!(
                "{} {what} of an engine-only call has no lowering; refused on the engine path",
                crate::engine::OP_TAG
            ),
            func,
        );
    }

    /// Lower one engine-only call (the operation table admitted its operand classes).
    pub(super) fn emit_engine_call(
        &self,
        call: EngineCall,
        args: &[Expr],
        ctx: &mut FuncContext,
        func: &mut Function,
    ) {
        let arity_ok = match call {
            EngineCall::Min | EngineCall::Max => args.len() >= 2,
            EngineCall::CopySign => args.len() == 2,
            EngineCall::Round | EngineCall::Trunc | EngineCall::IsFinite | EngineCall::IsInf => {
                args.len() == 1
            }
            EngineCall::Hypot | EngineCall::Fmod => false,
        };
        if !arity_ok {
            return self.refuse_engine_call("this argument count", func);
        }
        match call {
            EngineCall::Round | EngineCall::Trunc => {
                let at = self.expr_type(&args[0], ctx);
                self.emit_expr(&args[0], ctx, func);
                match at {
                    WasmType::F64 => {
                        if call == EngineCall::Round && !round_nearest_dropped() {
                            func.instruction(&Instruction::F64Nearest);
                        }
                        self.emit_float_to_int_cell(ctx, func);
                    }
                    WasmType::I64 => {}
                    WasmType::I32 => {
                        func.instruction(&Instruction::I64ExtendI32U);
                    }
                    _ => self.refuse_engine_call("a non-number argument", func),
                }
            }
            EngineCall::IsFinite | EngineCall::IsInf => {
                let at = self.expr_type(&args[0], ctx);
                self.emit_expr(&args[0], ctx, func);
                match at {
                    WasmType::F64 => {
                        emit_f64_abs(func);
                        func.instruction(&Instruction::F64Const(f64::INFINITY));
                        func.instruction(&if call == EngineCall::IsFinite {
                            Instruction::F64Lt
                        } else {
                            Instruction::F64Eq
                        });
                    }
                    // an int64 (or a bool) converts to a finite float
                    WasmType::I64 | WasmType::I32 => {
                        func.instruction(&Instruction::Drop);
                        func.instruction(&Instruction::I32Const(
                            (call == EngineCall::IsFinite) as i32,
                        ));
                    }
                    _ => self.refuse_engine_call("a non-number argument", func),
                }
            }
            EngineCall::CopySign => {
                self.emit_engine_f64(&args[0], ctx, func);
                self.emit_engine_f64(&args[1], ctx, func);
                let y = ctx.ck_f64[1];
                func.instruction(&Instruction::LocalSet(y));
                func.instruction(&Instruction::I64ReinterpretF64);
                func.instruction(&Instruction::I64Const(i64::MAX));
                func.instruction(&Instruction::I64And);
                if !copysign_sign_dropped() {
                    func.instruction(&Instruction::LocalGet(y));
                    func.instruction(&Instruction::I64ReinterpretF64);
                    func.instruction(&Instruction::I64Const(i64::MIN));
                    func.instruction(&Instruction::I64And);
                    func.instruction(&Instruction::I64Or);
                }
                func.instruction(&Instruction::F64ReinterpretI64);
            }
            EngineCall::Min | EngineCall::Max => {
                let t = self.expr_type(&args[0], ctx);
                if !matches!(t, WasmType::F64 | WasmType::I64 | WasmType::I32)
                    || args.iter().any(|a| self.expr_type(a, ctx) != t)
                {
                    return self.refuse_engine_call("operands of different types", func);
                }
                let float = t == WasmType::F64;
                let (a, b) = if float {
                    (ctx.ck_f64[0], ctx.ck_f64[1])
                } else {
                    (ctx.ck_i64[0], ctx.ck_i64[1])
                };
                // a bool is compared as its int (0 / 1) and narrowed back: the result is one of the operands
                let widen = |func: &mut Function| {
                    if t == WasmType::I32 {
                        func.instruction(&Instruction::I64ExtendI32U);
                    }
                };
                let less = (call == EngineCall::Min) != min_max_swapped();
                self.emit_expr(&args[0], ctx, func);
                widen(func);
                for arg in &args[1..] {
                    // both operands are on the stack before the scratch locals are written, so a nested
                    // `min` / `max` in either operand cannot clobber them
                    self.emit_expr(arg, ctx, func);
                    widen(func);
                    func.instruction(&Instruction::LocalSet(b));
                    func.instruction(&Instruction::LocalSet(a));
                    // select(b, a, b OP a): the later argument wins only on a strict comparison
                    func.instruction(&Instruction::LocalGet(b));
                    func.instruction(&Instruction::LocalGet(a));
                    func.instruction(&Instruction::LocalGet(b));
                    func.instruction(&Instruction::LocalGet(a));
                    func.instruction(&match (less, float) {
                        (true, true) => Instruction::F64Lt,
                        (true, false) => Instruction::I64LtS,
                        (false, true) => Instruction::F64Gt,
                        (false, false) => Instruction::I64GtS,
                    });
                    func.instruction(&Instruction::Select);
                }
                if t == WasmType::I32 {
                    func.instruction(&Instruction::I32WrapI64);
                }
            }
            EngineCall::Hypot | EngineCall::Fmod => {
                unreachable!("refused by the argument-count check above")
            }
        }
    }
}

// The paired controls of the lowerings above (test-faults compiler mutants; `false` in a shipped build).
#[cfg(feature = "test-faults")]
fn fault(name: &str) -> bool {
    crate::test_faults::active().as_deref() == Some(name)
}
#[cfg(not(feature = "test-faults"))]
#[inline]
fn fault(_name: &str) -> bool {
    false
}
/// `round(x)` without the round-half-to-even step (it truncates: `round(2.5)` stays 2 but `round(1.5)` is 1).
fn round_nearest_dropped() -> bool {
    fault("engine_round_nearest_dropped")
}
/// `math.copysign(x, y)` without the sign of `y` (it returns `abs(x)`).
fn copysign_sign_dropped() -> bool {
    fault("engine_copysign_sign_dropped")
}
/// `min` computed as `max` and `max` as `min`.
fn min_max_swapped() -> bool {
    fault("engine_min_max_swapped")
}
