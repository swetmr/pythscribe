//! Exhaustive AST traversal — the ONE authority for "visit every statement /
//! every expression" (#497).
//!
//! Every match in this module is EXHAUSTIVE over `StmtKind`, `ExprKind` and
//! `Pattern` (no `_ =>` arm), so adding a new AST kind is a compile error here
//! instead of a silently-skipped position in some downstream walker. That
//! silent skip is the #497 class: the WASM backend's pre-pass collectors
//! (`collect_math_imports`, the local scanners, the string pool, …) each
//! hand-enumerated a SUBSET of statement / expression kinds with a `_ => {}`
//! fallback, so a `math.sqrt` / `**` inside a `try` body, an `assert` test or
//! a list literal was never collected and codegen panicked (or a local
//! assigned inside a `try` was never declared and the module failed
//! validation). Collectors built on these functions cannot miss a position.
//!
//! Scope rule: the "same-scope" statement walk descends into every compound
//! statement body that executes in the enclosing scope (`if`/`elif`/`else`,
//! loop bodies AND loop `else`, `try` body / handlers / `else` / `finally`,
//! `with`, `match` cases) but NOT into a nested `def` / `class` body (a
//! separate scope). The expressions of a nested `def` / `class` that ARE
//! evaluated in the enclosing scope (decorators, parameter defaults, bases)
//! are visited. Annotations are not evaluated at run time and are not
//! visited.

use crate::ast::*;

/// Apply `f` to every DIRECT child expression of `e`, in source order.
pub fn for_each_child_expr<'a>(e: &'a Expr, f: &mut dyn FnMut(&'a Expr)) {
    match &e.kind {
        ExprKind::BinOp { left, right, .. } => {
            f(left);
            f(right);
        }
        ExprKind::UnaryOp { operand, .. } => f(operand),
        ExprKind::Compare { left, comparisons } => {
            f(left);
            for (_, c) in comparisons {
                f(c);
            }
        }
        ExprKind::Call {
            func, args, kwargs, ..
        } => {
            f(func);
            for a in args {
                f(a);
            }
            for k in kwargs {
                f(&k.value);
            }
        }
        ExprKind::Attribute { value, .. } => f(value),
        ExprKind::Subscript { value, index, .. } => {
            f(value);
            f(index);
        }
        ExprKind::List(elts) | ExprKind::Tuple(elts) | ExprKind::Set(elts) => {
            for x in elts {
                f(x);
            }
        }
        ExprKind::Dict { items } => {
            for item in items {
                match item {
                    DictItem::KeyValue { key, value } => {
                        f(key);
                        f(value);
                    }
                    DictItem::Spread(x) => f(x),
                }
            }
        }
        ExprKind::FString { parts } => {
            for p in parts {
                match p {
                    FStringPart::Expr(x) => f(x),
                    FStringPart::Literal(_) => {}
                }
            }
        }
        ExprKind::ListComp { elt, generators }
        | ExprKind::SetComp { elt, generators }
        | ExprKind::GeneratorExp { elt, generators } => {
            // Element first, then each generator (the order `Visitor` and the
            // pre-#497 `wasm_analysis` copy used; every child exactly once).
            f(elt);
            for g in generators {
                f(&g.target);
                f(&g.iter);
                for c in &g.ifs {
                    f(c);
                }
            }
        }
        ExprKind::DictComp {
            key,
            value,
            generators,
        } => {
            f(key);
            f(value);
            for g in generators {
                f(&g.target);
                f(&g.iter);
                for c in &g.ifs {
                    f(c);
                }
            }
        }
        ExprKind::Lambda { params, body } => {
            for p in params {
                if let Some(d) = &p.default {
                    f(d);
                }
            }
            f(body);
        }
        ExprKind::IfExpr {
            test,
            body,
            else_body,
        } => {
            f(test);
            f(body);
            f(else_body);
        }
        ExprKind::Starred(x) | ExprKind::Await(x) | ExprKind::YieldFrom(x) => f(x),
        ExprKind::Yield(x) => {
            if let Some(x) = x {
                f(x);
            }
        }
        ExprKind::NamedExpr { target, value } => {
            f(target);
            f(value);
        }
        ExprKind::Slice { lower, upper, step } => {
            for x in [lower, upper, step].into_iter().flatten() {
                f(x);
            }
        }
        ExprKind::IntLiteral(_)
        | ExprKind::BigIntLiteral(_)
        | ExprKind::FloatLiteral(_)
        | ExprKind::ImagLiteral(_)
        | ExprKind::StringLiteral(_)
        | ExprKind::BytesLiteral(_)
        | ExprKind::BoolLiteral(_)
        | ExprKind::NoneLiteral
        | ExprKind::Name(_) => {}
    }
}

/// Apply `f` to every DIRECT child expression of `e` that is evaluated in the SAME scope block
/// as `e` (CPython `symtable.c:symtable_visit_expr`): every child, except that a `lambda`
/// contributes only its parameter defaults (visited in the enclosing block before
/// `symtable_enter_block`); its body is the lambda's own block. A comprehension's children are
/// all yielded: a walrus inside it binds the enclosing block (`symtable_extend_namedexpr_scope`),
/// so a binder census recursing through this function sees it; the comprehension's own `for`
/// targets are plain stores, never walrus targets. The ONE walker for "which store targets of an
/// expression belong to the block that evaluates it".
pub fn for_each_same_block_child<'a>(e: &'a Expr, f: &mut dyn FnMut(&'a Expr)) {
    match &e.kind {
        ExprKind::Lambda { params, .. } => {
            for p in params {
                if let Some(d) = &p.default {
                    f(d);
                }
            }
        }
        _ => for_each_child_expr(e, f),
    }
}

/// Pre-order walk of `e` and every sub-expression (at any depth).
pub fn walk_expr<'a>(e: &'a Expr, f: &mut dyn FnMut(&'a Expr)) {
    f(e);
    for_each_child_expr(e, &mut |c| walk_expr(c, f));
}

/// Apply `f` to every expression embedded in a match `pattern` (literal /
/// value patterns and mapping keys), exhaustively over `Pattern`.
pub fn for_each_pattern_expr<'a>(p: &'a Pattern, f: &mut dyn FnMut(&'a Expr)) {
    match p {
        Pattern::Literal(e) | Pattern::Value(e) => f(e),
        Pattern::Mapping(items) => {
            for (k, sub) in items {
                f(k);
                for_each_pattern_expr(sub, f);
            }
        }
        Pattern::Class { args, .. } | Pattern::Sequence(args) | Pattern::Or(args) => {
            for a in args {
                for_each_pattern_expr(a, f);
            }
        }
        Pattern::As { pattern, .. } | Pattern::Keyword { pattern, .. } => {
            for_each_pattern_expr(pattern, f)
        }
        Pattern::Wildcard | Pattern::Capture(_) | Pattern::Star(_) => {}
    }
}

/// Apply `f` to every expression that belongs DIRECTLY to `s` — i.e. not
/// through a nested statement — including assignment TARGETS, in source order.
/// For a compound statement that means its header expressions (an `if`/`elif`
/// test, a loop's target and iterable, a handler's exception type, a `with`
/// item, a `match` subject / patterns / guards). For a nested `def` / `class`
/// it means the expressions evaluated in the ENCLOSING scope (decorators,
/// parameter defaults, bases).
pub fn for_each_stmt_expr<'a>(s: &'a Stmt, f: &mut dyn FnMut(&'a Expr)) {
    match &s.kind {
        StmtKind::Expr(e) => f(e),
        StmtKind::Assign { targets, value } => {
            f(value);
            for t in targets {
                f(t);
            }
        }
        StmtKind::AugAssign { target, value, .. } => {
            f(target);
            f(value);
        }
        StmtKind::AnnAssign { target, value, .. } => {
            if let Some(v) = value {
                f(v);
            }
            f(target);
        }
        StmtKind::FuncDef {
            params,
            decorator_list,
            ..
        } => {
            for d in decorator_list {
                f(d);
            }
            for p in params {
                if let Some(d) = &p.default {
                    f(d);
                }
            }
        }
        StmtKind::ClassDef {
            bases,
            decorator_list,
            ..
        } => {
            for d in decorator_list {
                f(d);
            }
            for b in bases {
                f(b);
            }
        }
        StmtKind::Return(v) => {
            if let Some(v) = v {
                f(v);
            }
        }
        StmtKind::If {
            test, elif_clauses, ..
        } => {
            f(test);
            for (t, _) in elif_clauses {
                f(t);
            }
        }
        StmtKind::While { test, .. } => f(test),
        StmtKind::For { target, iter, .. } => {
            f(iter);
            f(target);
        }
        StmtKind::Try { handlers, .. } => {
            for h in handlers {
                if let Some(t) = &h.exc_type {
                    f(t);
                }
            }
        }
        StmtKind::Raise(exc, cause) => {
            if let Some(e) = exc {
                f(e);
            }
            if let Some(c) = cause {
                f(c);
            }
        }
        StmtKind::Assert { test, msg } => {
            f(test);
            if let Some(m) = msg {
                f(m);
            }
        }
        StmtKind::Del(targets) => {
            for t in targets {
                f(t);
            }
        }
        StmtKind::With { items, .. } => {
            for it in items {
                f(&it.context_expr);
                if let Some(v) = &it.optional_var {
                    f(v);
                }
            }
        }
        StmtKind::Match { subject, cases } => {
            f(subject);
            for c in cases {
                for_each_pattern_expr(&c.pattern, f);
                if let Some(g) = &c.guard {
                    f(g);
                }
            }
        }
        StmtKind::Break
        | StmtKind::Continue
        | StmtKind::Pass
        | StmtKind::Import { .. }
        | StmtKind::ImportSideEffect(_)
        | StmtKind::ImportFrom { .. }
        | StmtKind::Global(_)
        | StmtKind::Nonlocal(_) => {}
    }
}

/// Apply `f` to every nested statement body of `s` that executes in the SAME
/// scope, in source order (see the module docs). A nested `def` / `class`
/// body is a separate scope and is NOT visited.
pub fn for_each_child_body<'a>(s: &'a Stmt, f: &mut dyn FnMut(&'a [Stmt])) {
    match &s.kind {
        StmtKind::If {
            body,
            elif_clauses,
            else_body,
            ..
        } => {
            f(body);
            for (_, b) in elif_clauses {
                f(b);
            }
            if let Some(b) = else_body {
                f(b);
            }
        }
        StmtKind::While {
            body, else_body, ..
        }
        | StmtKind::For {
            body, else_body, ..
        } => {
            f(body);
            if let Some(b) = else_body {
                f(b);
            }
        }
        StmtKind::Try {
            body,
            handlers,
            else_body,
            finally_body,
        } => {
            f(body);
            for h in handlers {
                f(&h.body);
            }
            if let Some(b) = else_body {
                f(b);
            }
            if let Some(b) = finally_body {
                f(b);
            }
        }
        StmtKind::With { body, .. } => f(body),
        StmtKind::Match { cases, .. } => {
            for c in cases {
                f(&c.body);
            }
        }
        StmtKind::FuncDef { .. }
        | StmtKind::ClassDef { .. }
        | StmtKind::Expr(_)
        | StmtKind::Assign { .. }
        | StmtKind::AugAssign { .. }
        | StmtKind::AnnAssign { .. }
        | StmtKind::Return(_)
        | StmtKind::Break
        | StmtKind::Continue
        | StmtKind::Pass
        | StmtKind::Import { .. }
        | StmtKind::ImportSideEffect(_)
        | StmtKind::ImportFrom { .. }
        | StmtKind::Raise(..)
        | StmtKind::Assert { .. }
        | StmtKind::Global(_)
        | StmtKind::Nonlocal(_)
        | StmtKind::Del(_) => {}
    }
}

/// Pre-order, source-order walk of every statement in `body` and in every
/// same-scope nested body (at any depth).
pub fn walk_stmts<'a>(body: &'a [Stmt], f: &mut dyn FnMut(&'a Stmt)) {
    for s in body {
        f(s);
        for_each_child_body(s, &mut |b| walk_stmts(b, f));
    }
}

/// Every expression, at any depth, of every same-scope statement in `body`
/// (pre-order within each expression tree; statements in source order).
pub fn walk_body_exprs<'a>(body: &'a [Stmt], f: &mut dyn FnMut(&'a Expr)) {
    walk_stmts(body, &mut |s| {
        for_each_stmt_expr(s, &mut |e| walk_expr(e, f))
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::span::Span;

    fn sp() -> Span {
        Span::dummy()
    }
    fn name(n: &str) -> Expr {
        Expr::name(n, sp())
    }
    fn stmt(k: StmtKind) -> Stmt {
        Stmt::new(k, sp())
    }

    /// Every compound statement's nested body is reached by `walk_stmts`
    /// (the #497 class: a `try` body, handler, loop-`else`, `with`, `match`).
    #[test]
    fn walk_stmts_reaches_every_same_scope_body() {
        let leaf = |n: &str| stmt(StmtKind::Expr(name(n)));
        let body = vec![
            stmt(StmtKind::Try {
                body: vec![leaf("try_body")],
                handlers: vec![ExceptHandler {
                    line: 0,
                    exc_type: Some(name("ValueError")),
                    name: None,
                    body: vec![leaf("handler")],
                    span: sp(),
                }],
                else_body: Some(vec![leaf("try_else")]),
                finally_body: Some(vec![leaf("finally")]),
            }),
            stmt(StmtKind::While {
                test: name("c"),
                body: vec![leaf("while_body")],
                else_body: Some(vec![leaf("while_else")]),
            }),
            stmt(StmtKind::With {
                items: vec![],
                body: vec![leaf("with_body")],
                is_async: false,
            }),
            stmt(StmtKind::Match {
                subject: name("s"),
                cases: vec![MatchCase {
                    pattern: Pattern::Wildcard,
                    guard: None,
                    body: vec![leaf("case_body")],
                }],
            }),
            stmt(StmtKind::FuncDef {
                source_name: None,
                name: "inner".into(),
                params: vec![],
                body: vec![leaf("nested_def_body")],
                decorator_list: vec![],
                return_type: None,
                is_async: false,
            }),
        ];
        let mut seen = Vec::new();
        walk_body_exprs(&body, &mut |e| {
            if let ExprKind::Name(n) = &e.kind {
                seen.push(n.clone());
            }
        });
        for want in [
            "try_body",
            "ValueError",
            "handler",
            "try_else",
            "finally",
            "c",
            "while_body",
            "while_else",
            "with_body",
            "s",
            "case_body",
        ] {
            assert!(seen.iter().any(|n| n == want), "missed `{want}`: {seen:?}");
        }
        // A nested def body is a separate scope.
        assert!(!seen.iter().any(|n| n == "nested_def_body"), "{seen:?}");
    }

    /// `for_each_same_block_child`: a lambda yields its defaults (the enclosing block's), never
    /// its body (its own block); every other node yields all its children.
    #[test]
    fn same_block_child_yields_lambda_defaults_not_body() {
        let lam = Expr::new(
            ExprKind::Lambda {
                params: vec![Param {
                    name: "x".into(),
                    annotation: None,
                    default: Some(name("in_default")),
                    is_args: false,
                    is_kwargs: false,
                    kw_only: false,
                    pos_only: false,
                    span: sp(),
                }],
                body: Box::new(name("in_body")),
            },
            sp(),
        );
        let mut seen = Vec::new();
        for_each_same_block_child(&lam, &mut |c| {
            if let ExprKind::Name(n) = &c.kind {
                seen.push(n.clone());
            }
        });
        assert_eq!(seen, vec!["in_default".to_string()]);
        let call = Expr::new(
            ExprKind::Call {
                func: Box::new(name("f")),
                args: vec![name("a")],
                kwargs: vec![],
                optional: false,
            },
            sp(),
        );
        let mut seen = Vec::new();
        for_each_same_block_child(&call, &mut |c| {
            if let ExprKind::Name(n) = &c.kind {
                seen.push(n.clone());
            }
        });
        assert_eq!(seen, vec!["f".to_string(), "a".to_string()]);
    }

    /// Assignment targets, assert tests, list elements and subscript indices
    /// are expression positions too (the #497 siblings).
    #[test]
    fn walk_body_exprs_reaches_targets_and_nested_exprs() {
        let body = vec![
            stmt(StmtKind::Assign {
                targets: vec![Expr::new(
                    ExprKind::Subscript {
                        value: Box::new(name("xs")),
                        index: Box::new(name("in_target")),
                        optional: false,
                    },
                    sp(),
                )],
                value: Expr::new(ExprKind::List(vec![name("in_list")]), sp()),
            }),
            stmt(StmtKind::Assert {
                test: name("in_assert"),
                msg: None,
            }),
        ];
        let mut seen = Vec::new();
        walk_body_exprs(&body, &mut |e| {
            if let ExprKind::Name(n) = &e.kind {
                seen.push(n.clone());
            }
        });
        for want in ["xs", "in_target", "in_list", "in_assert"] {
            assert!(seen.iter().any(|n| n == want), "missed `{want}`: {seen:?}");
        }
    }
}
