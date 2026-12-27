//! A.4 A4-E (plan `plans/PLAN_a4e.md` E-3 / E-4; requirements R-A4-22, decision Q3): THE str cells of the slot
//! desugarer. A `str` lane whose column holds a missing row is a SLOT: its value variable (a finished view, or
//! address 0 on a missing row -- never finished, D-A7) plus a hidden kind (0 value, 1 `None`, 2 `pd.NA`,
//! 3 `nan`). Every use of a str slot is rewritten here into a str-lane helper call over the (value, kind) pair
//! (`str_helper_source`) that behaves exactly as CPython on the observed object -- raising (`AttributeError` /
//! `TypeError`, the `pd.NA` raising cells included, Q3) or returning (`'nan'` / `'None'` / `'<NA>'`, the selected
//! operand of `and` / `or`, `isinstance`) -- or refused at the row (`na-operation`: the NA-propagating cells, D-3).
//! Any other use is refused `binding-not-modelled` naming the slot (closed world: a cell is never a default).
//!
//! **A cell models the OPERATOR, after every operand it has was evaluated** (review a4e r1 B1 + B2): the helper of `+`
//! and of an ordering runs over `(a, ka, b, kb)`, so an exception of the other operand wins as in CPython and two
//! missing operands take their own table row (`nan + nan` is `nan`, `nan < nan` is False). A subscript's kind check
//! rides the LAST bound CPython evaluates ([`StrRw::subscript`]). Only an attribute load raises at the read: CPython's
//! `LOAD_ATTR` precedes the argument evaluation. A `+` of two slot values is itself slot-valued: its result may be `nan`.
//!
//! A local bound to a slot-valued expression (`v = raw or 'x'`) is itself a slot with its own kind local (E-4:
//! the selected operand keeps its observed object through locals and reassignment, T7 / T-22 / T-23). This pass
//! runs BEFORE the numeric desugarer (`Rw`): afterwards no str slot name stands in a slot position, only as an
//! argument of a helper call.

use std::cell::Cell;
use std::collections::BTreeSet;

use pyths_syntax::ast::{Comprehension, Expr, ExprKind, FStringPart, Stmt, StmtKind};
use pyths_syntax::operators::{BinOp, UnaryOp};
use pyths_syntax::span::Span;
use pyths_syntax::walk;

use super::{
    binding_sites, engine_name, fault, refuse, EngineRefusal, Lane, NameClass, Scalar, Slot,
    R_BINDING,
};

#[derive(Clone, Copy, PartialEq, Eq)]
enum Pos {
    Value,
    Cond,
}

/// One str slot: a lane parameter / field, or a slot-carrying local (E-4).
pub(super) struct StrSlot {
    name: String,
    kind: String,
    display: String,
}

impl StrSlot {
    pub(super) fn param(name: String, kind: String, display: String) -> StrSlot {
        StrSlot {
            name,
            kind,
            display,
        }
    }
}

pub(super) struct StrRw<'a> {
    slots: Vec<StrSlot>,
    user_defs: &'a BTreeSet<String>,
    ret: Lane,
    span: Span,
    tmp: Cell<usize>,
}

impl<'a> StrRw<'a> {
    pub(super) fn new(
        slots: Vec<StrSlot>,
        user_defs: &'a BTreeSet<String>,
        ret: Lane,
        span: Span,
    ) -> StrRw<'a> {
        StrRw {
            slots,
            user_defs,
            ret,
            span,
            tmp: Cell::new(0),
        }
    }

    /// The rewritten body: the slot-carrying locals found first (to a fixpoint), then every statement.
    pub(super) fn body(mut self, body: &[Stmt]) -> Result<Vec<Stmt>, EngineRefusal> {
        let params: Vec<String> = self.slots.iter().map(|s| s.name.clone()).collect();
        loop {
            let mut found: Vec<String> = Vec::new();
            walk::walk_stmts(body, &mut |s| {
                if let StmtKind::Assign { targets, value } = &s.kind {
                    if let [Expr {
                        kind: ExprKind::Name(n),
                        ..
                    }] = targets.as_slice()
                    {
                        if !self.is_slot(n) && !found.contains(n) && self.slot_valued(value) {
                            found.push(n.clone());
                        }
                    }
                }
            });
            if found.is_empty() {
                break;
            }
            for n in found {
                let kind = engine_name(NameClass::Kind, format_args!("k_{n}"));
                self.slots.push(StrSlot {
                    display: n.clone(),
                    name: n,
                    kind,
                });
            }
        }
        // every binding of a slot-carrying local is a plain `name = e` (each sets its value AND its kind)
        for s in self.slots.iter().filter(|s| !params.contains(&s.name)) {
            let simple = count_simple_assigns(body, &s.name);
            if binding_sites(&s.name, &[], body) != simple {
                return Err(self.not_modelled_on(
                    &s.name,
                    "binding it other than by a plain `name = ...` (a loop / unpacking / augmented / annotated / \
                     multiple-target / `except ... as` / comprehension / `:=` target)",
                ));
            }
        }
        self.stmts(body)
    }

    // ------------------------------------------------------------------------------------- helpers
    fn is_slot(&self, n: &str) -> bool {
        self.slots.iter().any(|s| s.name == n)
    }

    fn slot(&self, n: &str) -> &StrSlot {
        self.slots.iter().find(|s| s.name == n).expect("a str slot")
    }

    fn mentions(&self, e: &Expr) -> bool {
        let mut hit = false;
        walk::walk_expr(e, &mut |x| {
            if matches!(&x.kind, ExprKind::Name(n) if self.is_slot(n)) {
                hit = true;
            }
            if let ExprKind::Lambda { params, .. } = &x.kind {
                if params.iter().any(|p| self.is_slot(&p.name)) {
                    hit = true;
                }
            }
        });
        hit
    }

    fn stmt_mentions(&self, st: &Stmt) -> bool {
        let mut hit = false;
        walk::walk_stmts(std::slice::from_ref(st), &mut |x| {
            walk::for_each_stmt_expr(x, &mut |e| hit |= self.mentions(e));
            match &x.kind {
                StmtKind::Try { handlers, .. } => {
                    hit |= handlers
                        .iter()
                        .any(|h| h.name.as_deref().is_some_and(|n| self.is_slot(n)));
                }
                StmtKind::FuncDef { name, .. } | StmtKind::ClassDef { name, .. } => {
                    hit |= self.is_slot(name)
                }
                StmtKind::Global(ns) | StmtKind::Nonlocal(ns) => {
                    hit |= ns.iter().any(|n| self.is_slot(n))
                }
                _ => {}
            }
        });
        hit
    }

    fn not_modelled_on(&self, n: &str, what: &str) -> EngineRefusal {
        refuse(
            R_BINDING,
            format!(
                "the str value `{n}` is observed as a `str` or a missing value (`nan`, `None` or `pd.NA`, typed \
                 from the column, never the annotation); {what} is not modelled for a missing value on the engine \
                 path (supported are a truth test, `and` / `or`, `==` / `!=`, `is None`, `isinstance`, \
                 `str()` / an f-string field, a str method, `len` / `ord` / indexing / slicing / iteration / `in`, \
                 `+` and ordering, `return`, and `name = ...`)"
            ),
        )
    }

    fn not_modelled(&self, e: &Expr, what: &str) -> EngineRefusal {
        let mut n = String::new();
        walk::walk_expr(e, &mut |x| {
            if let ExprKind::Name(m) = &x.kind {
                if n.is_empty() && self.is_slot(m) {
                    n = self.slot(m).display.clone();
                }
            }
        });
        if n.is_empty() {
            n = self
                .slots
                .first()
                .map(|s| s.display.clone())
                .unwrap_or_default();
        }
        self.not_modelled_on(&n, what)
    }

    fn call(&self, base: &str, args: Vec<Expr>) -> Expr {
        Expr::new(
            ExprKind::Call {
                func: Box::new(Expr::name(engine_name(NameClass::Helper, base), self.span)),
                args,
                kwargs: Vec::new(),
                optional: false,
            },
            self.span,
        )
    }

    fn builtin_call(&self, name: &str, args: Vec<Expr>) -> Expr {
        Expr::new(
            ExprKind::Call {
                func: Box::new(Expr::name(name, self.span)),
                args,
                kwargs: Vec::new(),
                optional: false,
            },
            self.span,
        )
    }

    fn cmp(&self, left: Expr, op: BinOp, right: Expr) -> Expr {
        Expr::new(
            ExprKind::Compare {
                left: Box::new(left),
                comparisons: vec![(op, right)],
            },
            self.span,
        )
    }

    fn logic(&self, left: Expr, op: BinOp, right: Expr) -> Expr {
        Expr::new(
            ExprKind::BinOp {
                left: Box::new(left),
                op,
                right: Box::new(right),
            },
            self.span,
        )
    }

    fn not(&self, e: Expr) -> Expr {
        Expr::new(
            ExprKind::UnaryOp {
                op: UnaryOp::Not,
                operand: Box::new(e),
            },
            self.span,
        )
    }

    fn is_builtin(&self, func: &Expr, name: &str) -> bool {
        matches!(&func.kind, ExprKind::Name(n) if n == name && !self.user_defs.contains(n))
    }

    /// An expression whose VALUE is (or may be) a str slot's observed object: a slot name, an `and` / `or` with a
    /// slot operand, a conditional with a slot arm (the operand an `and` / `or` / conditional selects is that
    /// operand's object, R-A4-22), a `+` of two such (`nan + nan` is `nan`, not a str: its kind is the table's).
    fn slot_valued(&self, e: &Expr) -> bool {
        match &e.kind {
            ExprKind::Name(n) => self.is_slot(n),
            ExprKind::BinOp {
                left,
                op: BinOp::Or | BinOp::And,
                right,
            } => self.slot_valued(left) || self.slot_valued(right),
            ExprKind::BinOp {
                left,
                op: BinOp::Add,
                right,
            } => {
                !fault("engine_str_cell_at_read")
                    && self.slot_valued(left)
                    && self.slot_valued(right)
            }
            ExprKind::IfExpr {
                body, else_body, ..
            } => self.slot_valued(body) || self.slot_valued(else_body),
            _ => false,
        }
    }

    /// May `e` be evaluated eagerly where CPython evaluates it only on demand (the right operand of `and` / `or`)?
    /// A literal, a name, or an `and` / `or` of such: no effect and no raise of their own.
    fn eager_safe(&self, e: &Expr) -> bool {
        match &e.kind {
            ExprKind::StringLiteral(_) | ExprKind::NoneLiteral | ExprKind::Name(_) => true,
            ExprKind::BinOp {
                left,
                op: BinOp::Or | BinOp::And,
                right,
            } => self.eager_safe(left) && self.eager_safe(right),
            _ => false,
        }
    }

    /// The (value, kind) pair of `e`: a slot's own pair; `None` -> ('', 1); `a or b` / `a and b` -> the helper
    /// pair of the SELECTED operand; a conditional -> the selected arm's pair; any other expression -> (it, 0).
    fn pair(&self, e: &Expr) -> Result<(Expr, Expr), EngineRefusal> {
        let sp = e.span;
        match &e.kind {
            ExprKind::Name(n) if self.is_slot(n) => {
                Ok((e.clone(), Expr::name(&self.slot(n).kind, sp)))
            }
            ExprKind::NoneLiteral => Ok((Expr::string("", sp), Expr::int(1, sp))),
            ExprKind::BinOp {
                left,
                op: op @ (BinOp::Or | BinOp::And),
                right,
            } if self.slot_valued(e) => {
                if !self.eager_safe(right) {
                    return Err(self.not_modelled(
                        e,
                        "an `and` / `or` whose right operand is not a literal, a name or another `and` / `or` of \
                         those (it would be evaluated where CPython short-circuits)",
                    ));
                }
                let (lv, lk) = self.pair(left)?;
                let (rv, rk) = self.pair(right)?;
                let (vb, kb) = if *op == BinOp::Or {
                    ("str_or", "str_or_kind")
                } else {
                    ("str_and", "str_and_kind")
                };
                Ok((
                    self.call(vb, vec![lv.clone(), lk.clone(), rv]),
                    self.call(kb, vec![lv, lk, rk]),
                ))
            }
            // a `+` of two slot values: the concatenation, or the table's kind (the kind helper raises and refuses
            // as the value helper does, for a consumer that reads the kind alone: `(raw + raw) is None`)
            ExprKind::BinOp {
                left,
                op: BinOp::Add,
                right,
            } if self.slot_valued(e) => {
                let (lv, lk) = self.pair(left)?;
                let (rv, rk) = self.pair(right)?;
                Ok((
                    self.call("str_add", vec![lv, lk.clone(), rv, rk.clone()]),
                    self.call("str_binop", vec![lk, rk]),
                ))
            }
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } if self.slot_valued(e) => {
                let t = self.rw(test, Pos::Cond)?;
                let (bv, bk) = self.pair(body)?;
                let (ev, ek) = self.pair(else_body)?;
                let ife = |t: Expr, a: Expr, b: Expr| {
                    Expr::new(
                        ExprKind::IfExpr {
                            test: Box::new(t),
                            body: Box::new(a),
                            else_body: Box::new(b),
                        },
                        sp,
                    )
                };
                Ok((ife(t.clone(), bv, ev), ife(t, bk, ek)))
            }
            _ => Ok((self.rw(e, Pos::Value)?, Expr::int(0, sp))),
        }
    }

    fn cell(&self, base: &str, e: &Expr) -> Result<Expr, EngineRefusal> {
        let (v, k) = self.pair(e)?;
        Ok(self.call(base, vec![v, k]))
    }

    /// The kind of `e`, for a consumer that reads nothing else (`is None`, `isinstance`, `in ()`). A slot name's kind
    /// is its local; any other form still evaluates its VALUE, or a raise of a selected arm is dropped:
    /// `(raw + "x" if c else raw) is None` raises `TypeError` on a `nan` row, and its kind alone says 0.
    fn kind_of(&self, e: &Expr) -> Result<Expr, EngineRefusal> {
        let (v, k) = self.pair(e)?;
        if matches!(e.kind, ExprKind::Name(_)) || fault("engine_str_cell_at_read") {
            return Ok(k);
        }
        Ok(self.call("str_kind", vec![v, k]))
    }

    /// THE binary-operator cell: both operands evaluated (the helper's arguments), then the operator modelled over
    /// `(a, ka, b, kb)`, in the `str_eq` shape. A non-slot operand is `(it, 0)`, a `None` literal `('', 1)`.
    fn operator(&self, base: &str, left: &Expr, right: &Expr) -> Result<Expr, EngineRefusal> {
        let (lv, lk) = self.pair(left)?;
        let (rv, rk) = self.pair(right)?;
        Ok(self.call(base, vec![lv, lk, rv, rk]))
    }

    /// `x[i]` / `x[a:b:c]` of a slot value. CPython reads `x`, evaluates every bound, then raises `TypeError` at the
    /// subscript, so the kind check rides the LAST bound the emitter evaluates (value, lower, upper, step, in that
    /// order: `emit_str_getitem`, `emit_str_slice`); until then a missing value is read as `''`, its view never touched
    /// (D-A7). With no bound (`x[:]`) nothing can raise first and the check is the read.
    fn subscript(
        &self,
        value: &Expr,
        index: &Expr,
        optional: bool,
    ) -> Result<ExprKind, EngineRefusal> {
        let wrapped = |value: Expr, index: Expr| ExprKind::Subscript {
            value: Box::new(value),
            index: Box::new(index),
            optional,
        };
        let mut idx = self.rw(index, Pos::Value)?;
        let (v, k) = self.pair(value)?;
        if fault("engine_str_cell_at_read") {
            return Ok(wrapped(self.call("str_tyerr", vec![v, k]), idx));
        }
        let last: Option<&mut Expr> = match &mut idx.kind {
            ExprKind::Slice { lower, upper, step } => [step, upper, lower]
                .into_iter()
                .filter_map(|b| b.as_deref_mut())
                .find(|b| !matches!(b.kind, ExprKind::NoneLiteral)),
            _ => Some(&mut idx),
        };
        let Some(last) = last else {
            return Ok(wrapped(self.call("str_tyerr", vec![v, k]), idx));
        };
        *last = self.call("str_seqchk", vec![k.clone(), last.clone()]);
        Ok(wrapped(self.call("str_blank", vec![v, k]), idx))
    }

    /// `isinstance(<slot-valued>, T)`: the observed type per kind (0 `str`, 3 `float`, 1 `NoneType`, 2 `NAType`).
    fn isinstance(&self, x: &Expr, t: &Expr) -> Result<Expr, EngineRefusal> {
        let mut types = BTreeSet::new();
        self.isinstance_types(t, &mut types).ok_or_else(|| {
            self.not_modelled(
                x,
                "`isinstance` against a class other than str / int / float / bool / type(None)",
            )
        })?;
        let k = self.kind_of(x)?;
        let mut kinds = Vec::new();
        if types.contains("str") {
            kinds.push(0);
        }
        if types.contains("float") {
            kinds.push(3);
        }
        if types.contains("NoneType") {
            kinds.push(1);
        }
        let sp = self.span;
        if kinds.is_empty() {
            // the operand is still evaluated (its kind may raise, as CPython evaluates it): never true
            return Ok(self.cmp(k, BinOp::Eq, Expr::int(-1, sp)));
        }
        let mut out: Option<Expr> = None;
        for kv in kinds {
            let c = self.cmp(k.clone(), BinOp::Eq, Expr::int(kv, sp));
            out = Some(match out {
                None => c,
                Some(o) => self.logic(o, BinOp::Or, c),
            });
        }
        Ok(out.expect("a kind"))
    }

    fn isinstance_types(&self, t: &Expr, out: &mut BTreeSet<&'static str>) -> Option<()> {
        match &t.kind {
            ExprKind::Name(n) if !self.user_defs.contains(n) => {
                out.insert(match n.as_str() {
                    "str" => "str",
                    "int" => "int",
                    "float" => "float",
                    "bool" => "bool",
                    _ => return None,
                });
                Some(())
            }
            ExprKind::Call {
                func, args, kwargs, ..
            } if self.is_builtin(func, "type")
                && kwargs.is_empty()
                && matches!(args.as_slice(), [a] if matches!(a.kind, ExprKind::NoneLiteral)) =>
            {
                out.insert("NoneType");
                Some(())
            }
            ExprKind::Tuple(elts) => {
                for e in elts {
                    self.isinstance_types(e, out)?;
                }
                Some(())
            }
            _ => None,
        }
    }

    // ----------------------------------------------------------------------------------- expressions
    fn rw(&self, e: &Expr, pos: Pos) -> Result<Expr, EngineRefusal> {
        if !self.mentions(e) {
            return Ok(e.clone());
        }
        let sp = e.span;
        let bx = |x: Expr| Box::new(x);
        let kind = match &e.kind {
            ExprKind::Name(n) if self.is_slot(n) => {
                return if pos == Pos::Cond {
                    self.cell("str_truth", e)
                } else {
                    Err(self.not_modelled(e, "a use as a plain value (an argument, a container element, a binding other than `name = ...`)"))
                };
            }
            ExprKind::BinOp {
                left,
                op: op @ (BinOp::And | BinOp::Or),
                right,
            } => {
                if pos == Pos::Cond {
                    // the truth of the selected operand is the truth of `a or b` (short circuit kept)
                    ExprKind::BinOp {
                        left: bx(self.rw(left, Pos::Cond)?),
                        op: *op,
                        right: bx(self.rw(right, Pos::Cond)?),
                    }
                } else if self.slot_valued(e) {
                    return Err(self.not_modelled(
                        e,
                        "this `and` / `or` value (consumed other than by a truth test, `==`, `is None`, \
                         `isinstance`, `str()`, an f-string field, a str method, `len`, `return` or `name = ...`)",
                    ));
                } else {
                    ExprKind::BinOp {
                        left: bx(self.rw(left, Pos::Value)?),
                        op: *op,
                        right: bx(self.rw(right, Pos::Value)?),
                    }
                }
            }
            ExprKind::IfExpr {
                test,
                body,
                else_body,
            } => {
                if pos == Pos::Value && self.slot_valued(e) {
                    return Err(self.not_modelled(e, "this conditional value (consumed other than by a cell)"));
                }
                ExprKind::IfExpr {
                    test: bx(self.rw(test, Pos::Cond)?),
                    body: bx(self.rw(body, pos)?),
                    else_body: bx(self.rw(else_body, pos)?),
                }
            }
            ExprKind::UnaryOp {
                op: UnaryOp::Not,
                operand,
            } => ExprKind::UnaryOp {
                op: UnaryOp::Not,
                operand: bx(self.rw(operand, Pos::Cond)?),
            },
            ExprKind::UnaryOp { .. } => {
                return Err(self.not_modelled(e, "a unary `-` / `+` / `~` operand"));
            }
            ExprKind::Compare { left, comparisons } => return self.compare(e, left, comparisons),
            // a `+` of two slot values is slot-valued: a consumer is a cell (through `pair`), or a truth test here
            ExprKind::BinOp { op: BinOp::Add, .. } if self.slot_valued(e) => {
                return if pos == Pos::Cond {
                    self.cell("str_truth", e)
                } else {
                    Err(self.not_modelled(e, "this `+` of two missing-aware values (its result may be `nan`), consumed other than by a truth test, `==`, `is None`, `isinstance`, `str()`, an f-string field, a str method, `len`, indexing, `return` or `name = ...`"))
                };
            }
            ExprKind::BinOp { left, op, right } => {
                let (ls, rs) = (self.slot_valued(left), self.slot_valued(right));
                if ls || rs {
                    if *op != BinOp::Add {
                        return Err(self.not_modelled(e, "this operator (`*`, `%`, ... on a missing value)"));
                    }
                    if !fault("engine_str_cell_at_read") {
                        return self.operator("str_add", left, right);
                    }
                    // mutant (a4e r1 B2): the pre-fold cell, raising when the operand is read
                    let side = |x: &Expr, s: bool| -> Result<Expr, EngineRefusal> {
                        if s {
                            self.cell("str_val", x)
                        } else {
                            self.rw(x, Pos::Value)
                        }
                    };
                    return Ok(Expr::new(
                        ExprKind::BinOp {
                            left: bx(side(left, ls)?),
                            op: *op,
                            right: bx(side(right, rs)?),
                        },
                        sp,
                    ));
                }
                ExprKind::BinOp {
                    left: bx(self.rw(left, Pos::Value)?),
                    op: *op,
                    right: bx(self.rw(right, Pos::Value)?),
                }
            }
            ExprKind::Call {
                func,
                args,
                kwargs,
                optional,
            } => {
                if let [x] = args.as_slice() {
                    if kwargs.is_empty() && self.slot_valued(x) {
                        if self.is_builtin(func, "str") {
                            return self.cell("str_text", x);
                        }
                        if self.is_builtin(func, "bool") {
                            return self.cell("str_truth", x);
                        }
                        for b in ["len", "ord"] {
                            if self.is_builtin(func, b) {
                                return Ok(self.builtin_call(b, vec![self.cell("str_tyerr", x)?]));
                            }
                        }
                    }
                }
                if let [x, t] = args.as_slice() {
                    if kwargs.is_empty() && self.is_builtin(func, "isinstance") && self.slot_valued(x) {
                        return self.isinstance(x, t);
                    }
                }
                let func2 = match &func.kind {
                    // a str method of a missing value raises AttributeError ('float' / 'NoneType' / 'NAType', Q3)
                    ExprKind::Attribute {
                        value,
                        attr,
                        optional,
                    } if self.slot_valued(value) => Expr::new(
                        ExprKind::Attribute {
                            value: bx(self.cell("str_attr", value)?),
                            attr: attr.clone(),
                            optional: *optional,
                        },
                        func.span,
                    ),
                    _ => self.rw(func, Pos::Value)?,
                };
                let mut out = Vec::new();
                for a in args {
                    if self.slot_valued(a) {
                        return Err(self.not_modelled(e, "passing it as a call / method argument"));
                    }
                    out.push(self.rw(a, Pos::Value)?);
                }
                if kwargs.iter().any(|k| self.mentions(&k.value)) {
                    return Err(self.not_modelled(e, "passing it as a keyword argument"));
                }
                ExprKind::Call {
                    func: bx(func2),
                    args: out,
                    kwargs: kwargs.clone(),
                    optional: *optional,
                }
            }
            ExprKind::Attribute {
                value,
                attr,
                optional,
            } if self.slot_valued(value) => ExprKind::Attribute {
                value: bx(self.cell("str_attr", value)?),
                attr: attr.clone(),
                optional: *optional,
            },
            // a method chain: the inner value already went through its cells (`raw.strip(" ").replace("a", "b")`)
            ExprKind::Attribute {
                value,
                attr,
                optional,
            } => ExprKind::Attribute {
                value: bx(self.rw(value, Pos::Value)?),
                attr: attr.clone(),
                optional: *optional,
            },
            ExprKind::Subscript {
                value,
                index,
                optional,
            } => {
                if self.slot_valued(index) {
                    return Err(self.not_modelled(e, "an index or a key"));
                }
                if self.slot_valued(value) {
                    self.subscript(value, index, *optional)?
                } else {
                    ExprKind::Subscript {
                        value: bx(self.rw(value, Pos::Value)?),
                        index: bx(self.rw(index, Pos::Value)?),
                        optional: *optional,
                    }
                }
            }
            ExprKind::Slice { lower, upper, step } => {
                let o = |x: &Option<Box<Expr>>| -> Result<Option<Box<Expr>>, EngineRefusal> {
                    match x {
                        Some(b) if self.slot_valued(b) => {
                            Err(self.not_modelled(e, "a slice bound"))
                        }
                        Some(b) => Ok(Some(bx(self.rw(b, Pos::Value)?))),
                        None => Ok(None),
                    }
                };
                ExprKind::Slice {
                    lower: o(lower)?,
                    upper: o(upper)?,
                    step: o(step)?,
                }
            }
            ExprKind::FString { parts } => {
                let mut out = Vec::new();
                for p in parts {
                    out.push(match p {
                        FStringPart::Literal(_) => p.clone(),
                        FStringPart::Expr(x) => FStringPart::Expr(self.fstring_field(x)?),
                    });
                }
                ExprKind::FString { parts: out }
            }
            ExprKind::ListComp { elt, generators } => ExprKind::ListComp {
                elt: bx(self.rw(elt, Pos::Value)?),
                generators: self.generators(e, generators)?,
            },
            ExprKind::GeneratorExp { elt, generators } => ExprKind::GeneratorExp {
                elt: bx(self.rw(elt, Pos::Value)?),
                generators: self.generators(e, generators)?,
            },
            ExprKind::List(elts) | ExprKind::Tuple(elts) => {
                let mut out = Vec::new();
                for x in elts {
                    if self.slot_valued(x) {
                        return Err(self.not_modelled(e, "a container element"));
                    }
                    out.push(self.rw(x, Pos::Value)?);
                }
                if matches!(e.kind, ExprKind::List(_)) {
                    ExprKind::List(out)
                } else {
                    ExprKind::Tuple(out)
                }
            }
            _ => {
                return Err(self.not_modelled(
                    e,
                    "this expression form (a lambda, a dict / set, a comprehension other than a list / generator, \
                     `:=`, a starred form)",
                ))
            }
        };
        Ok(Expr::new(kind, sp))
    }

    /// An f-string field `{x}` / `{x!s}` of a slot-valued `x`: `format(x, '')` is `str(x)` for every observed
    /// object (`'nan'`, `'None'`, `'<NA>'`); a spec or another conversion is refused.
    fn fstring_field(&self, x: &Expr) -> Result<Expr, EngineRefusal> {
        if self.slot_valued(x) {
            return self.cell("str_text", x);
        }
        if let ExprKind::Call {
            func, args, kwargs, ..
        } = &x.kind
        {
            if let (ExprKind::Name(h), [a]) = (&func.kind, args.as_slice()) {
                if pyths_syntax::ast::runtime_ref_helper(h) == Some("pyStr")
                    && kwargs.is_empty()
                    && self.slot_valued(a)
                {
                    return self.cell("str_text", a);
                }
            }
        }
        if self.mentions(x) && self.slot_valued_inside_spec(x) {
            return Err(self.not_modelled(
                x,
                "an f-string field with a format spec or a `!r` / `!a` conversion",
            ));
        }
        self.rw(x, Pos::Value)
    }

    fn slot_valued_inside_spec(&self, x: &Expr) -> bool {
        matches!(&x.kind, ExprKind::Call { func, args, .. }
            if matches!(&func.kind, ExprKind::Name(h) if pyths_syntax::ast::runtime_ref_helper(h).is_some())
                && args.iter().any(|a| self.slot_valued(a)))
    }

    fn generators(
        &self,
        e: &Expr,
        gens: &[Comprehension],
    ) -> Result<Vec<Comprehension>, EngineRefusal> {
        let mut out = Vec::new();
        for g in gens {
            if self.mentions(&g.target) {
                return Err(self.not_modelled(e, "rebinding it as a comprehension variable"));
            }
            let iter = if self.slot_valued(&g.iter) {
                // iterating a missing value raises TypeError ('float' / 'NoneType' / 'NAType' is not iterable)
                self.cell("str_tyerr", &g.iter)?
            } else {
                self.rw(&g.iter, Pos::Value)?
            };
            let ifs = g
                .ifs
                .iter()
                .map(|c| self.rw(c, Pos::Cond))
                .collect::<Result<_, _>>()?;
            out.push(Comprehension {
                target: g.target.clone(),
                iter,
                ifs,
                is_async: g.is_async,
            });
        }
        Ok(out)
    }

    fn compare(
        &self,
        e: &Expr,
        left: &Expr,
        comparisons: &[(BinOp, Expr)],
    ) -> Result<Expr, EngineRefusal> {
        let sp = e.span;
        let [(op, right)] = comparisons else {
            if std::iter::once(left)
                .chain(comparisons.iter().map(|(_, x)| x))
                .any(|x| self.slot_valued(x))
            {
                return Err(self.not_modelled(e, "a link of a comparison chain"));
            }
            return Ok(Expr::new(
                ExprKind::Compare {
                    left: Box::new(self.rw(left, Pos::Value)?),
                    comparisons: comparisons
                        .iter()
                        .map(|(o, x)| Ok((*o, self.rw(x, Pos::Value)?)))
                        .collect::<Result<_, EngineRefusal>>()?,
                },
                sp,
            ));
        };
        let (ls, rs) = (self.slot_valued(left), self.slot_valued(right));
        let none = |x: &Expr| matches!(x.kind, ExprKind::NoneLiteral);
        match op {
            BinOp::Is | BinOp::IsNot => {
                let other = if none(right) && ls {
                    left
                } else if none(left) && rs {
                    right
                } else if ls || rs {
                    return Err(self.not_modelled(e, "`is` / `is not` against anything but `None`"));
                } else {
                    return self.plain_compare(left, *op, right, sp);
                };
                let k = self.kind_of(other)?;
                let o = if *op == BinOp::Is {
                    BinOp::Eq
                } else {
                    BinOp::NotEq
                };
                Ok(self.cmp(k, o, Expr::int(1, sp)))
            }
            BinOp::Eq | BinOp::NotEq if ls || rs => {
                let (lv, lk) = self.pair(left)?;
                let (rv, rk) = self.pair(right)?;
                let eq = self.call("str_eq", vec![lv, lk, rv, rk]);
                Ok(if *op == BinOp::Eq { eq } else { self.not(eq) })
            }
            BinOp::In | BinOp::NotIn if ls => {
                if rs {
                    return Err(self.not_modelled(e, "`in` between two missing-aware values"));
                }
                let (v, k) = self.pair(left)?;
                match &right.kind {
                    ExprKind::Tuple(elts) | ExprKind::List(elts) => {
                        if elts.is_empty() {
                            // `x in ()` compares nothing: False (True for `not in`), the operand still evaluated
                            let o = if *op == BinOp::In {
                                BinOp::Eq
                            } else {
                                BinOp::NotEq
                            };
                            return Ok(self.cmp(self.kind_of(left)?, o, Expr::int(-1, sp)));
                        }
                        // the guard below answers (or raises) a missing value WITHOUT building the container, and
                        // CPython builds it first: only elements that cannot raise leave that unobservable
                        if !fault("engine_str_cell_at_read")
                            && !elts.iter().all(|x| {
                                matches!(
                                    x.kind,
                                    ExprKind::StringLiteral(_) | ExprKind::NoneLiteral | ExprKind::Name(_)
                                )
                            })
                        {
                            return Err(self.not_modelled(
                                e,
                                "`in` against a display with an element other than a literal or a name (the element \
                                 is evaluated first in CPython, and it may raise)",
                            ));
                        }
                        let container = self.rw(right, Pos::Value)?;
                        // a missing value is equal to no str element (False / True); `pd.NA == x` is NA, whose
                        // truth raises TypeError (the R-A2-5a container cell)
                        let guard = self.call("str_naraise", vec![k]);
                        Ok(if *op == BinOp::In {
                            self.logic(
                                self.cmp(guard, BinOp::Eq, Expr::int(0, sp)),
                                BinOp::And,
                                self.cmp(v, BinOp::In, container),
                            )
                        } else {
                            self.logic(
                                self.cmp(guard, BinOp::NotEq, Expr::int(0, sp)),
                                BinOp::Or,
                                self.cmp(v, BinOp::NotIn, container),
                            )
                        })
                    }
                    ExprKind::StringLiteral(_) => {
                        // `'in <string>' requires string as left operand, not float / NoneType / NAType`
                        Ok(self.cmp(self.call("str_tyerr", vec![v, k]), *op, right.clone()))
                    }
                    _ => Err(self.not_modelled(
                        e,
                        "`in` against anything but a tuple / list display or a str literal (a name's container \
                         kind is not read here)",
                    )),
                }
            }
            BinOp::In | BinOp::NotIn if rs => {
                // `'-' in nan` raises TypeError ('argument of type ... is not iterable')
                Ok(self.cmp(
                    self.rw(left, Pos::Value)?,
                    *op,
                    self.cell("str_tyerr", right)?,
                ))
            }
            BinOp::Lt | BinOp::LtEq | BinOp::Gt | BinOp::GtEq if ls || rs => {
                if fault("engine_str_cell_at_read") {
                    // mutant (a4e r1 B2): the pre-fold cell, raising when the operand is read
                    let side = |x: &Expr, s: bool| -> Result<Expr, EngineRefusal> {
                        if s {
                            self.cell("str_val", x)
                        } else {
                            self.rw(x, Pos::Value)
                        }
                    };
                    return Ok(self.cmp(side(left, ls)?, *op, side(right, rs)?));
                }
                let base = match op {
                    BinOp::Lt => "str_lt",
                    BinOp::LtEq => "str_le",
                    BinOp::Gt => "str_gt",
                    _ => "str_ge",
                };
                self.operator(base, left, right)
            }
            _ if ls || rs => Err(self.not_modelled(e, "this comparison")),
            _ => self.plain_compare(left, *op, right, sp),
        }
    }

    fn plain_compare(
        &self,
        left: &Expr,
        op: BinOp,
        right: &Expr,
        sp: Span,
    ) -> Result<Expr, EngineRefusal> {
        Ok(Expr::new(
            ExprKind::Compare {
                left: Box::new(self.rw(left, Pos::Value)?),
                comparisons: vec![(op, self.rw(right, Pos::Value)?)],
            },
            sp,
        ))
    }

    // ------------------------------------------------------------------------------------- statements
    fn stmts(&self, b: &[Stmt]) -> Result<Vec<Stmt>, EngineRefusal> {
        let mut out = Vec::new();
        for s in b {
            out.extend(self.stmt(s)?);
        }
        Ok(out)
    }

    fn opt_stmts(&self, b: &Option<Vec<Stmt>>) -> Result<Option<Vec<Stmt>>, EngineRefusal> {
        b.as_ref().map(|b| self.stmts(b)).transpose()
    }

    fn assign(&self, name: &str, value: Expr, sp: Span) -> Stmt {
        Stmt::new(
            StmtKind::Assign {
                targets: vec![Expr::name(name, sp)],
                value,
            },
            sp,
        )
    }

    fn stmt(&self, s: &Stmt) -> Result<Vec<Stmt>, EngineRefusal> {
        let sp = s.span;
        if !self.stmt_mentions(s) {
            return Ok(vec![s.clone()]);
        }
        let k = match &s.kind {
            StmtKind::Assign { targets, value } => {
                if let [Expr {
                    kind: ExprKind::Name(n),
                    ..
                }] = targets.as_slice()
                {
                    if self.is_slot(n) {
                        // E-4: a slot-carrying local takes the value AND the kind of the selected object
                        let (v, k) = self.pair(value)?;
                        let kn = self.slot(n).kind.clone();
                        let mut hit = false;
                        walk::walk_expr(value, &mut |x| {
                            hit |= matches!(&x.kind, ExprKind::Name(m) if m == n)
                        });
                        if hit {
                            let i = self.tmp.get();
                            self.tmp.set(i + 1);
                            let t = engine_name(NameClass::Kind, format_args!("t{i}"));
                            return Ok(vec![
                                self.assign(&t, k, sp),
                                self.assign(n, v, sp),
                                self.assign(&kn, Expr::name(&t, sp), sp),
                            ]);
                        }
                        return Ok(vec![self.assign(n, v, sp), self.assign(&kn, k, sp)]);
                    }
                }
                if targets.iter().any(|t| self.mentions(t)) {
                    return Err(self.not_modelled(&targets[0], "rebinding it"));
                }
                if self.slot_valued(value) {
                    return Err(
                        self.not_modelled(value, "binding it to an unpacking / subscript target")
                    );
                }
                StmtKind::Assign {
                    targets: targets.clone(),
                    value: self.rw(value, Pos::Value)?,
                }
            }
            StmtKind::AugAssign { target, op, value } => {
                if self.mentions(target) {
                    return Err(self.not_modelled(target, "an augmented assignment to it"));
                }
                if self.slot_valued(value) {
                    return Err(self.not_modelled(value, "an augmented assignment operand"));
                }
                StmtKind::AugAssign {
                    target: target.clone(),
                    op: *op,
                    value: self.rw(value, Pos::Value)?,
                }
            }
            StmtKind::Return(Some(e)) => {
                if let ExprKind::IfExpr {
                    test,
                    body,
                    else_body,
                } = &e.kind
                {
                    // one `return` per arm (only one arm is evaluated in CPython too)
                    let arm = |x: &Expr| Stmt::new(StmtKind::Return(Some(x.clone())), sp);
                    let as_if = Stmt::new(
                        StmtKind::If {
                            test: (**test).clone(),
                            body: vec![arm(body)],
                            elif_clauses: Vec::new(),
                            else_body: Some(vec![arm(else_body)]),
                        },
                        sp,
                    );
                    return self.stmt(&as_if);
                }
                if self.slot_valued(e) {
                    if self.ret.scalar != Scalar::Str {
                        return Err(self.not_modelled(
                            e,
                            "returning it from a kernel whose return lane is not `str`",
                        ));
                    }
                    let base = if self.ret.slot == Slot::None {
                        "str_ret"
                    } else {
                        "str_retplain"
                    };
                    StmtKind::Return(Some(self.cell(base, e)?))
                } else {
                    StmtKind::Return(Some(self.rw(e, Pos::Value)?))
                }
            }
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => StmtKind::If {
                test: self.rw(test, Pos::Cond)?,
                body: self.stmts(body)?,
                elif_clauses: elif_clauses
                    .iter()
                    .map(|(t, b)| Ok((self.rw(t, Pos::Cond)?, self.stmts(b)?)))
                    .collect::<Result<_, EngineRefusal>>()?,
                else_body: self.opt_stmts(else_body)?,
            },
            StmtKind::While {
                test,
                body,
                else_body,
            } => StmtKind::While {
                test: self.rw(test, Pos::Cond)?,
                body: self.stmts(body)?,
                else_body: self.opt_stmts(else_body)?,
            },
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                is_async,
            } => {
                if self.mentions(target) {
                    return Err(self.not_modelled(target, "rebinding it as a loop target"));
                }
                if self.slot_valued(iter) {
                    // iterating a missing value raises TypeError ('... is not iterable'); the checked value is bound
                    // to a str temporary first (a `for` over a call is the #491 shadowed-iterator refusal's form)
                    let i = self.tmp.get();
                    self.tmp.set(i + 1);
                    let t = engine_name(NameClass::Kind, format_args!("s{i}"));
                    let checked = self.cell("str_tyerr", iter)?;
                    return Ok(vec![
                        self.assign(&t, checked, sp),
                        Stmt::new(
                            StmtKind::For {
                                target: target.clone(),
                                iter: Expr::name(&t, sp),
                                body: self.stmts(body)?,
                                else_body: self.opt_stmts(else_body)?,
                                is_async: *is_async,
                            },
                            sp,
                        ),
                    ]);
                }
                StmtKind::For {
                    target: target.clone(),
                    iter: self.rw(iter, Pos::Value)?,
                    body: self.stmts(body)?,
                    else_body: self.opt_stmts(else_body)?,
                    is_async: *is_async,
                }
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                let mut hs = Vec::new();
                for h in handlers {
                    if h.name.as_deref().is_some_and(|n| self.is_slot(n)) {
                        return Err(self.not_modelled_on(
                            h.name.as_deref().unwrap_or("?"),
                            "rebinding it in `except ... as`",
                        ));
                    }
                    if h.exc_type.as_ref().is_some_and(|t| self.mentions(t)) {
                        return Err(self.not_modelled(
                            h.exc_type.as_ref().unwrap(),
                            "an `except` clause naming it",
                        ));
                    }
                    let mut h2 = h.clone();
                    h2.body = self.stmts(&h.body)?;
                    hs.push(h2);
                }
                StmtKind::Try {
                    body: self.stmts(body)?,
                    handlers: hs,
                    else_body: self.opt_stmts(else_body)?,
                    finally_body: self.opt_stmts(finally_body)?,
                }
            }
            StmtKind::Raise(e, c) => StmtKind::Raise(
                e.as_ref().map(|e| self.rw(e, Pos::Value)).transpose()?,
                c.as_ref().map(|c| self.rw(c, Pos::Value)).transpose()?,
            ),
            StmtKind::Assert { test, msg } => StmtKind::Assert {
                test: self.rw(test, Pos::Cond)?,
                msg: msg.as_ref().map(|m| self.rw(m, Pos::Value)).transpose()?,
            },
            StmtKind::Expr(e) => StmtKind::Expr(self.rw(e, Pos::Value)?),
            _ => {
                let mut what = Expr::name("?", sp);
                walk::for_each_stmt_expr(s, &mut |e| {
                    if self.mentions(e) {
                        what = e.clone();
                    }
                });
                return Err(self.not_modelled(&what, "this statement"));
            }
        };
        Ok(vec![Stmt::new(k, sp)])
    }
}

/// How many plain `name = e` statements (a single Name target) bind `n`.
fn count_simple_assigns(body: &[Stmt], n: &str) -> usize {
    let mut c = 0;
    walk::walk_stmts(body, &mut |s| {
        if let StmtKind::Assign { targets, .. } = &s.kind {
            if matches!(targets.as_slice(), [Expr { kind: ExprKind::Name(m), .. }] if m == n) {
                c += 1;
            }
        }
    });
    c
}
