//! Private name mangling: inside a class body, an identifier `__x` means `_Class__x`.
//!
//! This is the ONE place the rule lives. [`mangle_module`] decides every identifier position of a
//! parsed module once, before any later stage (name resolution, type checking, the JS and WASM
//! back ends, `.d.ts` output) sees the tree, and stores the decision on the node (the name
//! itself; a definition's `source_name`; an import's `source_module`). No stage observes an
//! unmangled private name and none carries a rule of its own. It is CPython's shape: the symbol
//! table and the code generator ask `_Py_MaybeMangle` / `_Py_Mangle` (`Python/symtable.c`) with
//! the private name of the class in force, and everything downstream uses the result.
//!
//! Identifiers reach this pass as CPython's parser makes them: a non-ASCII identifier is already
//! NFKC-normalised (the lexer's port of `_PyPegen_new_identifier`), so the rule below reads code
//! points of normalised names, as `_Py_Mangle` does.
//!
//! [`mangle`] is a transcription of `_Py_Mangle`, branch for branch (the type-parameter arm of
//! `_Py_MaybeMangle` has no syntax here):
//!
//! | `_Py_Mangle` branch                                               | here                    |
//! |-------------------------------------------------------------------|-------------------------|
//! | no private name (not inside a class): unchanged                   | `private?`              |
//! | `ident[0] != '_'` or `ident[1] != '_'`: unchanged                 | the first two chars     |
//! | the last two code points are `__` (`__id__`, `__`, `___`): same   | the last two chars      |
//! | it contains a dot (a dotted import name): unchanged               | `contains('.')`         |
//! | leading underscores of the class name are stripped (`ipriv`)      | `trim_start_matches`    |
//! | the class name is only underscores (`ipriv == plen`): unchanged   | `is_empty()`            |
//! | otherwise `"_" + priv[ipriv:] + ident`                            | `format!`               |
//!
//! Which positions are identifiers follows CPython's symbol table and code generator
//! (`symtable_add_def` / `symtable_lookup`; `codegen_nameop`, `codegen_addop_name`,
//! `codegen_import`, `codegen_from_import`): every name that is loaded, stored or deleted;
//! attribute names; the binding names of `def` and `class`; parameters; `global` / `nonlocal`;
//! `except ... as` names; match captures; import names and aliases. Positions CPython leaves
//! alone stay alone: keyword names at a call, string literals (so `getattr(o, "__x")` and the
//! entries of `__slots__`, whose value keeps its source spelling), and everything outside a
//! class. The private name is the innermost enclosing class's SOURCE name (`st_private`, saved
//! and restored around a class body by `symtable_visit_stmt`), in force for everything lexically
//! inside its body (nested functions, lambdas and comprehensions included); a class statement's
//! own name, bases and decorators belong to the enclosing scope.

use crate::ast::*;

/// CPython's `_Py_Mangle`: the name `ident` denotes when it appears inside class `private`.
/// `None` means "unchanged". Both strings are normalised identifiers; every test is on code
/// points.
pub fn mangle(private: Option<&str>, ident: &str) -> Option<String> {
    let private = private?;
    let mut head = ident.chars();
    if head.next() != Some('_') || head.next() != Some('_') {
        return None;
    }
    // `__id__` and names with a dot are never mangled. `__` and `___` end with two underscores
    // too (CPython reads the last two code points, which overlap the first two).
    let mut tail = ident.chars().rev();
    if (tail.next() == Some('_') && tail.next() == Some('_')) || ident.contains('.') {
        return None;
    }
    let stripped = private.trim_start_matches('_');
    if stripped.is_empty() {
        return None;
    }
    Some(format!("_{stripped}{ident}"))
}

/// Whether `name` is a dunder as `_Py_Mangle` reads one: it starts with two underscores and its
/// last two code points are underscores (`__init__`, `__name__`, and `__` / `___` themselves).
/// Such a name is never mangled, in or out of a class. A name that only STARTS with two
/// underscores (`__x` outside a class, or in a class named only with underscores) is an ordinary
/// attribute name; the back ends ask this predicate, never the prefix alone.
pub fn is_dunder_name(name: &str) -> bool {
    let mut head = name.chars();
    let mut tail = name.chars().rev();
    head.next() == Some('_')
        && head.next() == Some('_')
        && tail.next() == Some('_')
        && tail.next() == Some('_')
}

/// Whether `name` has the spelling [`mangle`] produces: `_` + a class name that does not start
/// with an underscore + an identifier that starts with two underscores and does not end with
/// two. It is the name of a class-private attribute, whether the pass made it from `__x` or the
/// program spelled `_A__x` itself (CPython knows no difference between the two). The back ends
/// ask this one predicate when they choose the lowering of an attribute read; they have no
/// shape rule of their own.
pub fn is_private_name(name: &str) -> bool {
    let mut cs = name.chars();
    if cs.next() != Some('_') || matches!(cs.next(), None | Some('_')) {
        return false;
    }
    // (from the third code point on: the class name's rest, then the `__` of the identifier)
    let rest = cs.as_str();
    let mut tail = rest.chars().rev();
    rest.contains("__") && !(tail.next() == Some('_') && tail.next() == Some('_'))
}

/// Rewrite every private name in `module` (see the module docs). Idempotent: a mangled name
/// starts with one underscore followed by a non-underscore, so it is never mangled again.
///
/// A `def __f` in class `A` binds `_A__f` while its `__name__` and `__qualname__` keep `__f`
/// (CPython names the function or class after the source identifier and mangles only the
/// store). The source spelling is kept ON the rewritten `FuncDef` / `ClassDef` node
/// (`source_name`), so it belongs to that one definition: a later pass that renames the binding
/// carries it along, and two definitions that bind the same name (in different classes, or a
/// private and a hand-mangled spelling) each keep their own.
///
/// `import __p.q` inside class `A` imports the module `__p.q` and binds `_A__p`: the alias's
/// `name` becomes the binding path `_A__p.q` and `source_module` keeps `__p.q`
/// ([`ImportAlias::module_path`]).
pub fn mangle_module(module: &mut Module) {
    stmts(&mut module.body, None);
}

/// The name a definition binds when it appears in class `private`: rewrites `name` and records
/// the source spelling in `source_name` when the name is mangled.
fn define(private: Option<&str>, name: &mut String, source_name: &mut Option<String>) {
    if let Some(m) = mangle(private, name) {
        *source_name = Some(std::mem::replace(name, m));
    }
}

fn ident(private: Option<&str>, name: &mut String) {
    if let Some(m) = mangle(private, name) {
        *name = m;
    }
}

fn stmts(body: &mut [Stmt], private: Option<&str>) {
    for s in body {
        stmt(s, private);
    }
}

fn opt_stmts(body: &mut Option<Vec<Stmt>>, private: Option<&str>) {
    if let Some(b) = body {
        stmts(b, private);
    }
}

fn params(ps: &mut [Param], private: Option<&str>) {
    for p in ps {
        ident(private, &mut p.name);
        if let Some(a) = &mut p.annotation {
            expr(a, private);
        }
        if let Some(d) = &mut p.default {
            expr(d, private);
        }
    }
}

fn aliases(names: &mut [ImportAlias], private: Option<&str>) {
    for a in names {
        // `import __m` imports AND binds `_C__m`. A dotted name is not mangled (CPython imports
        // `__p.q` as written), but without an alias the statement BINDS its first component,
        // and that binding is mangled: `import __p.q` stores `_C__p`.
        match a.name.split_once('.') {
            Some((head, rest)) if a.alias.is_none() => {
                if let Some(m) = mangle(private, head) {
                    let bound = format!("{m}.{rest}");
                    a.source_module = Some(std::mem::replace(&mut a.name, bound));
                }
            }
            _ => ident(private, &mut a.name),
        }
        if let Some(alias) = &mut a.alias {
            ident(private, alias);
        }
    }
}

fn stmt(s: &mut Stmt, private: Option<&str>) {
    match &mut s.kind {
        StmtKind::Expr(e) => expr(e, private),
        StmtKind::Assign { targets, value } => {
            for t in targets {
                expr(t, private);
            }
            expr(value, private);
        }
        StmtKind::AugAssign { target, value, .. } => {
            expr(target, private);
            expr(value, private);
        }
        StmtKind::FuncDef {
            name,
            params: ps,
            body,
            decorator_list,
            return_type,
            source_name,
            ..
        } => {
            define(private, name, source_name);
            for d in decorator_list {
                expr(d, private);
            }
            params(ps, private);
            if let Some(r) = return_type {
                expr(r, private);
            }
            stmts(body, private);
        }
        StmtKind::ClassDef {
            name,
            bases,
            body,
            decorator_list,
            source_name,
        } => {
            // The class's own name, bases and decorators belong to the ENCLOSING scope; the
            // body's private name is this class's source name.
            let own = name.clone();
            define(private, name, source_name);
            for b in bases {
                expr(b, private);
            }
            for d in decorator_list {
                expr(d, private);
            }
            stmts(body, Some(&own));
        }
        StmtKind::Return(v) => {
            if let Some(e) = v {
                expr(e, private);
            }
        }
        StmtKind::If {
            test,
            body,
            elif_clauses,
            else_body,
        } => {
            expr(test, private);
            stmts(body, private);
            for (t, b) in elif_clauses {
                expr(t, private);
                stmts(b, private);
            }
            opt_stmts(else_body, private);
        }
        StmtKind::While {
            test,
            body,
            else_body,
        } => {
            expr(test, private);
            stmts(body, private);
            opt_stmts(else_body, private);
        }
        StmtKind::For {
            target,
            iter,
            body,
            else_body,
            ..
        } => {
            expr(target, private);
            expr(iter, private);
            stmts(body, private);
            opt_stmts(else_body, private);
        }
        StmtKind::Break | StmtKind::Continue | StmtKind::Pass => {}
        StmtKind::Import { names } => aliases(names, private),
        // A string path, not an identifier.
        StmtKind::ImportSideEffect(_) => {}
        StmtKind::ImportFrom { module, names, .. } => {
            // CPython mangles the module name of a `from` import too (a dotted one is left alone).
            ident(private, module);
            aliases(names, private);
        }
        StmtKind::Try {
            body,
            handlers,
            else_body,
            finally_body,
        } => {
            stmts(body, private);
            for h in handlers {
                if let Some(t) = &mut h.exc_type {
                    expr(t, private);
                }
                if let Some(n) = &mut h.name {
                    ident(private, n);
                }
                stmts(&mut h.body, private);
            }
            opt_stmts(else_body, private);
            opt_stmts(finally_body, private);
        }
        StmtKind::Raise(exc, cause) => {
            if let Some(e) = exc {
                expr(e, private);
            }
            if let Some(c) = cause {
                expr(c, private);
            }
        }
        StmtKind::Assert { test, msg } => {
            expr(test, private);
            if let Some(m) = msg {
                expr(m, private);
            }
        }
        StmtKind::Global(names) | StmtKind::Nonlocal(names) => {
            for n in names {
                ident(private, n);
            }
        }
        StmtKind::Del(targets) => {
            for t in targets {
                expr(t, private);
            }
        }
        StmtKind::With { items, body, .. } => {
            for i in items {
                expr(&mut i.context_expr, private);
                if let Some(v) = &mut i.optional_var {
                    expr(v, private);
                }
            }
            stmts(body, private);
        }
        StmtKind::AnnAssign {
            target,
            annotation,
            value,
        } => {
            expr(target, private);
            expr(annotation, private);
            if let Some(v) = value {
                expr(v, private);
            }
        }
        StmtKind::Match { subject, cases } => {
            expr(subject, private);
            for c in cases {
                pattern(&mut c.pattern, private);
                if let Some(g) = &mut c.guard {
                    expr(g, private);
                }
                stmts(&mut c.body, private);
            }
        }
    }
}

fn pattern(p: &mut Pattern, private: Option<&str>) {
    match p {
        Pattern::Wildcard => {}
        Pattern::Capture(n) => ident(private, n),
        Pattern::Literal(e) | Pattern::Value(e) => expr(e, private),
        Pattern::Class { cls, args } => {
            ident(private, cls);
            for a in args {
                pattern(a, private);
            }
        }
        // the attribute name is not mangled (Python/codegen.c `codegen_pattern_class` stores `kwd_attrs` as written)
        Pattern::Keyword { pattern: inner, .. } => pattern(inner, private),
        Pattern::Sequence(ps) | Pattern::Or(ps) => {
            for q in ps {
                pattern(q, private);
            }
        }
        Pattern::Mapping(pairs) => {
            for (k, v) in pairs {
                expr(k, private);
                pattern(v, private);
            }
        }
        Pattern::As {
            pattern: inner,
            name,
        } => {
            pattern(inner, private);
            ident(private, name);
        }
        Pattern::Star(n) => {
            if let Some(n) = n {
                ident(private, n);
            }
        }
    }
}

fn comprehensions(gens: &mut [Comprehension], private: Option<&str>) {
    for g in gens {
        expr(&mut g.target, private);
        expr(&mut g.iter, private);
        for c in &mut g.ifs {
            expr(c, private);
        }
    }
}

fn expr(e: &mut Expr, private: Option<&str>) {
    match &mut e.kind {
        ExprKind::IntLiteral(_)
        | ExprKind::BigIntLiteral(_)
        | ExprKind::FloatLiteral(_)
        | ExprKind::ImagLiteral(_)
        | ExprKind::StringLiteral(_)
        | ExprKind::BytesLiteral(_)
        | ExprKind::BoolLiteral(_)
        | ExprKind::NoneLiteral => {}
        ExprKind::FString { parts } => {
            for p in parts {
                match p {
                    FStringPart::Literal(_) => {}
                    FStringPart::Expr(x) => expr(x, private),
                }
            }
        }
        ExprKind::Name(n) => ident(private, n),
        ExprKind::BinOp { left, right, .. } => {
            expr(left, private);
            expr(right, private);
        }
        ExprKind::UnaryOp { operand, .. } => expr(operand, private),
        ExprKind::Compare { left, comparisons } => {
            expr(left, private);
            for (_, c) in comparisons {
                expr(c, private);
            }
        }
        ExprKind::Call {
            func, args, kwargs, ..
        } => {
            expr(func, private);
            for a in args {
                expr(a, private);
            }
            // A keyword NAME at a call is not mangled (CPython passes it as written).
            for k in kwargs {
                expr(&mut k.value, private);
            }
        }
        ExprKind::Attribute { value, attr, .. } => {
            expr(value, private);
            ident(private, attr);
        }
        ExprKind::Subscript { value, index, .. } => {
            expr(value, private);
            expr(index, private);
        }
        ExprKind::Slice { lower, upper, step } => {
            for part in [lower, upper, step].into_iter().flatten() {
                expr(part, private);
            }
        }
        ExprKind::List(elts) | ExprKind::Tuple(elts) | ExprKind::Set(elts) => {
            for x in elts {
                expr(x, private);
            }
        }
        ExprKind::Dict { items } => {
            for i in items {
                match i {
                    DictItem::KeyValue { key, value } => {
                        expr(key, private);
                        expr(value, private);
                    }
                    DictItem::Spread(x) => expr(x, private),
                }
            }
        }
        ExprKind::ListComp { elt, generators }
        | ExprKind::SetComp { elt, generators }
        | ExprKind::GeneratorExp { elt, generators } => {
            expr(elt, private);
            comprehensions(generators, private);
        }
        ExprKind::DictComp {
            key,
            value,
            generators,
        } => {
            expr(key, private);
            expr(value, private);
            comprehensions(generators, private);
        }
        ExprKind::Lambda { params: ps, body } => {
            params(ps, private);
            expr(body, private);
        }
        ExprKind::IfExpr {
            test,
            body,
            else_body,
        } => {
            expr(test, private);
            expr(body, private);
            expr(else_body, private);
        }
        ExprKind::Starred(x) | ExprKind::Await(x) | ExprKind::YieldFrom(x) => expr(x, private),
        ExprKind::Yield(x) => {
            if let Some(x) = x {
                expr(x, private);
            }
        }
        ExprKind::NamedExpr { target, value } => {
            expr(target, private);
            expr(value, private);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{is_dunder_name, is_private_name, mangle};

    #[test]
    fn test_mangle_follows_cpython_branches() {
        // (class, identifier, CPython 3.14.7 result); `None` = unchanged.
        let rows: &[(Option<&str>, &str, Option<&str>)] = &[
            (None, "__x", None),
            (Some("A"), "__x", Some("_A__x")),
            (Some("A"), "__x_", Some("_A__x_")),
            (Some("A"), "__x__", None),
            (Some("A"), "_x", None),
            (Some("A"), "x", None),
            (Some("A"), "__", None),
            (Some("A"), "___", None),
            (Some("A"), "____", None),
            (Some("A"), "___x", Some("_A___x")),
            (Some("A"), "__p.q", None),
            (Some("_A"), "__x", Some("_A__x")),
            (Some("__A"), "__x", Some("_A__x")),
            (Some("__A__"), "__x", Some("_A____x")),
            (Some("_"), "__x", None),
            (Some("__"), "__x", None),
            (Some("A"), "", None),
            (Some("A"), "_", None),
            // non-ASCII names (already normalised): code points, never bytes
            (Some("é"), "__x", Some("_é__x")),
            (Some("_é"), "__é", Some("_é__é")),
            (Some("A"), "_é", None),
            (Some("A"), "__é__", None),
            (Some("A"), "__é_é", Some("_A__é_é")),
        ];
        for (cls, ident, want) in rows {
            assert_eq!(mangle(*cls, ident).as_deref(), *want, "{cls:?} {ident}");
        }
    }

    #[test]
    fn test_is_dunder_name_is_the_unmangled_branch() {
        for (name, want) in [
            ("__x__", true),
            ("__init__", true),
            ("__", true),
            ("___", true),
            ("__é__", true),
            ("__x", false),
            ("__x_", false),
            ("_x__", false),
            ("x", false),
            ("_", false),
            ("", false),
        ] {
            assert_eq!(is_dunder_name(name), want, "{name}");
            // a name with two leading underscores is mangled in a class exactly when it is no dunder
            if name.starts_with("__") {
                assert_eq!(mangle(Some("A"), name).is_none(), want, "{name}");
            }
        }
    }

    #[test]
    fn test_is_private_name_is_the_shape_mangle_produces() {
        for (name, want) in [
            ("_A__x", true),
            ("_A__x_", true),
            ("_Lead___x", true),
            ("_é__x", true),
            ("_A__é", true),
            ("_A_x", false),
            ("__x", false),
            ("_A__x__", false),
            ("_x", false),
            ("x", false),
            ("_", false),
            ("", false),
            ("_éx", false),
            ("_a__", false),
            ("__A__x", false),
        ] {
            assert_eq!(is_private_name(name), want, "{name}");
        }
        // every name `mangle` produces has the shape
        for cls in ["A", "_A", "__A__", "é", "A_"] {
            for ident in ["__x", "__x_", "___x", "__é", "__a_b"] {
                let m = mangle(Some(cls), ident).unwrap();
                assert!(is_private_name(&m), "{m}");
            }
        }
    }
}
