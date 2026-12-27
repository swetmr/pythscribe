//! fmtproto1 r2 (M1 widened): which f-string replacement fields hold a value whose type is CERTAIN.
//!
//! CPython's `FORMAT_SIMPLE` (`Python/bytecodes.c`) is `PyObject_Format(value, NULL)`: `format(x, '')`, which
//! is `str(x)` for every builtin type (`Python/formatter_unicode.c` zero-length spec; `Objects/typeobject.c:
//! object___format___impl` empty spec) and the type's own `__format__` otherwise. The field lowering may keep
//! `pyStr(x)` (or `pyFormatFloat(x)`) only when the type of `x` is a builtin for every operand the program can
//! supply. This pass proves that, flow-insensitively, over the whole module:
//!
//! * the scope tree follows `Python/symtable.c` (function / lambda / class / comprehension / module scopes,
//!   `global` / `nonlocal` declarations, class scopes skipped by nested reads, a comprehension's first iterable
//!   evaluated outside it, a walrus binding the enclosing function);
//! * EVERY binding of a name, wherever it stands in its owning scope or in a nested scope that declares it
//!   `nonlocal` / `global`, is a source of its kind; the kind is the least fixpoint of the union of its sources;
//! * an expression is certain only by the rules of `plans/fmtproto1/rca.md` section 9.5; anything else is not.
//!
//! The result is the set of field expressions (by node address: a field's span is relative to its field text)
//! the lowering may treat as known. A node the emitter reaches by a clone is not in the set: it goes through the
//! format authority, the answer that is right for every type.

use pyths_syntax::ast::{
    Comprehension, Expr, ExprKind, FStringPart, Module, Param, Pattern, Stmt, StmtKind,
};
use pyths_syntax::operators::{BinOp, UnaryOp};
use std::collections::{HashMap, HashSet};

/// The kind lattice: `Bottom` (no value yet) < `Scalar` (int / float / complex / bool / str / bytes / None /
/// range: compares between two of them answer a bool) , `Container` (list / tuple / set / dict / generator /
/// iterator: a builtin whose `format(x, '')` is `str(x)`, but whose comparison can answer an element's result)
/// < `Mixed` (one of those, either) < `Unknown`.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum K {
    Bottom,
    Scalar,
    Container,
    Mixed,
    Unknown,
}

fn join(a: K, b: K) -> K {
    use K::*;
    match (a, b) {
        (Bottom, x) | (x, Bottom) => x,
        (Unknown, _) | (_, Unknown) => Unknown,
        (Scalar, Scalar) => Scalar,
        (Container, Container) => Container,
        _ => Mixed,
    }
}

/// An operator's result over two operands of these kinds (a builtin's own slot answers: a builtin or an
/// exception). Bottom propagates (no value yet).
fn combine(a: K, b: K) -> K {
    use K::*;
    match (a, b) {
        (Unknown, _) | (_, Unknown) => Unknown,
        (Bottom, _) | (_, Bottom) => Bottom,
        (Scalar, Scalar) => Scalar,
        _ => Mixed,
    }
}

fn certain(k: K) -> bool {
    matches!(k, K::Scalar | K::Container | K::Mixed)
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum ScopeKind {
    Module,
    Function,
    Class,
    Comprehension,
}

struct Scope {
    kind: ScopeKind,
    /// a generator expression's scope runs when it is consumed, possibly after a later rebinding or from another
    /// module, as a function body does
    lazy: bool,
    parent: Option<usize>,
    bound: HashSet<String>,
    globals: HashSet<String>,
    nonlocals: HashSet<String>,
}

/// The source of one binding of a name (evaluated in the scope where the binding statement stands).
enum Src<'a> {
    Expr(&'a Expr),
    /// `n OP= v`: `n OP v` over the name itself (a builtin's in-place slot answers a builtin)
    Aug(&'a Expr),
    /// an element of the iterable (evaluated in the scope given: a comprehension's first one outside it)
    IterElem(&'a Expr, usize),
    /// the index of `for i, x in enumerate(xs)` (the call, checked to reach the builtin when evaluated)
    EnumIndex(&'a Expr, usize),
    Unknown,
}

struct Binding<'a> {
    scope: usize,
    name: String,
    src: Src<'a>,
}

/// The fields the lowering may treat as known (`emit.rs` FString arm).
#[derive(Default)]
pub struct FieldCertainty {
    certain: HashSet<usize>,
}

impl FieldCertainty {
    /// Is this field expression (the node the module holds) of a certain builtin type?
    pub fn is_certain(&self, e: &Expr) -> bool {
        self.certain.contains(&(e as *const Expr as usize))
    }
}

struct Pass<'a> {
    scopes: Vec<Scope>,
    bindings: Vec<Binding<'a>>,
    fields: Vec<(usize, &'a Expr)>,
    /// the module star-imports, or names a namespace-writing builtin: module-owned names are not certain
    module_tainted: bool,
}

const NS_WRITERS: &[&str] = &[
    "globals",
    "vars",
    "locals",
    "exec",
    "eval",
    "setattr",
    "__import__",
];

pub fn analyze(module: &Module) -> FieldCertainty {
    let mut p = Pass {
        scopes: vec![Scope {
            kind: ScopeKind::Module,
            lazy: false,
            parent: None,
            bound: HashSet::new(),
            globals: HashSet::new(),
            nonlocals: HashSet::new(),
        }],
        bindings: Vec::new(),
        fields: Vec::new(),
        module_tainted: false,
    };
    p.declare_body(&module.body, 0);
    p.body(&module.body, 0);
    p.solve()
}

impl<'a> Pass<'a> {
    fn new_scope(&mut self, kind: ScopeKind, parent: usize) -> usize {
        self.scopes.push(Scope {
            kind,
            lazy: false,
            parent: Some(parent),
            bound: HashSet::new(),
            globals: HashSet::new(),
            nonlocals: HashSet::new(),
        });
        self.scopes.len() - 1
    }

    /// `global` / `nonlocal` hold for the whole scope wherever they stand (symtable.c): collected first.
    fn declare_body(&mut self, body: &'a [Stmt], s: usize) {
        for st in body {
            match &st.kind {
                StmtKind::Global(ns) => self.scopes[s].globals.extend(ns.iter().cloned()),
                StmtKind::Nonlocal(ns) => self.scopes[s].nonlocals.extend(ns.iter().cloned()),
                StmtKind::FuncDef { .. } | StmtKind::ClassDef { .. } => {}
                _ => pyths_syntax::walk::for_each_child_body(st, &mut |b| self.declare_body(b, s)),
            }
        }
    }

    fn bind(&mut self, s: usize, name: &str, src: Src<'a>) {
        self.scopes[s].bound.insert(name.to_string());
        self.bindings.push(Binding {
            scope: s,
            name: name.to_string(),
            src,
        });
    }

    /// Every name a target expression binds, each with an unknown source.
    fn bind_target_unknown(&mut self, t: &'a Expr, s: usize) {
        match &t.kind {
            ExprKind::Name(n) => self.bind(s, n, Src::Unknown),
            ExprKind::Tuple(xs) | ExprKind::List(xs) => {
                for x in xs {
                    self.bind_target_unknown(x, s);
                }
            }
            ExprKind::Starred(x) => self.bind_target_unknown(x, s),
            _ => self.expr(t, s),
        }
    }

    /// `target = value`: a name takes the value; an unpacking of a display of the same length, element-wise.
    fn bind_assign(&mut self, t: &'a Expr, v: &'a Expr, s: usize) {
        match (&t.kind, &v.kind) {
            (ExprKind::Name(n), _) => self.bind(s, n, Src::Expr(v)),
            (
                ExprKind::Tuple(ts) | ExprKind::List(ts),
                ExprKind::Tuple(vs) | ExprKind::List(vs),
            ) if ts.len() == vs.len()
                && !ts.iter().any(|x| matches!(x.kind, ExprKind::Starred(_)))
                && !vs.iter().any(|x| matches!(x.kind, ExprKind::Starred(_))) =>
            {
                for (a, b) in ts.iter().zip(vs) {
                    self.bind_assign(a, b, s);
                }
            }
            _ => self.bind_target_unknown(t, s),
        }
    }

    /// A `for` / comprehension target over `iter`.
    fn bind_for(&mut self, t: &'a Expr, iter: &'a Expr, s: usize, iter_scope: usize) {
        match &t.kind {
            ExprKind::Name(n) => self.bind(s, n, Src::IterElem(iter, iter_scope)),
            ExprKind::Tuple(ts) | ExprKind::List(ts) if ts.len() == 2 => {
                // `for i, x in enumerate(xs)`: `i` is an int (enumerate's count starts at the int 0)
                let one_arg_enumerate = matches!(&iter.kind, ExprKind::Call { func, args, kwargs, .. }
                    if matches!(&func.kind, ExprKind::Name(f) if f == "enumerate")
                        && args.len() == 1 && kwargs.is_empty()
                        && !matches!(args[0].kind, ExprKind::Starred(_)));
                match (&ts[0].kind, one_arg_enumerate) {
                    (ExprKind::Name(i), true) => {
                        // (the builtin is checked when the source is evaluated: a shadowed `enumerate` is unknown)
                        self.bind(s, i, Src::EnumIndex(iter, iter_scope));
                        self.bind_target_unknown(&ts[1], s);
                    }
                    _ => self.bind_target_unknown(t, s),
                }
            }
            _ => self.bind_target_unknown(t, s),
        }
    }

    fn params(&mut self, params: &'a [Param], outer: usize, inner: usize) {
        for p in params {
            if let Some(d) = &p.default {
                self.expr(d, outer);
            }
            if let Some(a) = &p.annotation {
                self.expr(a, outer);
            }
            self.bind(inner, &p.name, Src::Unknown);
        }
    }

    fn body(&mut self, body: &'a [Stmt], s: usize) {
        for st in body {
            self.stmt(st, s);
        }
    }

    fn stmt(&mut self, st: &'a Stmt, s: usize) {
        match &st.kind {
            StmtKind::Expr(e) => self.expr(e, s),
            StmtKind::Assign { targets, value } => {
                self.expr(value, s);
                for t in targets {
                    self.target_subexprs(t, s);
                    self.bind_assign(t, value, s);
                }
            }
            StmtKind::AugAssign { target, value, .. } => {
                self.expr(value, s);
                match &target.kind {
                    ExprKind::Name(n) => self.bind(s, n, Src::Aug(value)),
                    _ => self.expr(target, s),
                }
            }
            StmtKind::AnnAssign {
                target,
                annotation,
                value,
            } => {
                self.expr(annotation, s);
                if let Some(v) = value {
                    self.expr(v, s);
                    self.target_subexprs(target, s);
                    self.bind_assign(target, v, s);
                } else {
                    self.target_subexprs(target, s);
                }
            }
            StmtKind::FuncDef {
                name,
                params,
                body,
                decorator_list,
                return_type,
                ..
            } => {
                for d in decorator_list {
                    self.expr(d, s);
                }
                if let Some(r) = return_type {
                    self.expr(r, s);
                }
                let f = self.new_scope(ScopeKind::Function, s);
                self.params(params, s, f);
                self.declare_body(body, f);
                self.body(body, f);
                self.bind(s, name, Src::Unknown);
            }
            StmtKind::ClassDef {
                name,
                bases,
                body,
                decorator_list,
                ..
            } => {
                for d in decorator_list {
                    self.expr(d, s);
                }
                for b in bases {
                    self.expr(b, s);
                }
                let c = self.new_scope(ScopeKind::Class, s);
                self.declare_body(body, c);
                self.body(body, c);
                self.bind(s, name, Src::Unknown);
            }
            StmtKind::Return(e) => {
                if let Some(e) = e {
                    self.expr(e, s);
                }
            }
            StmtKind::If {
                test,
                body,
                elif_clauses,
                else_body,
            } => {
                self.expr(test, s);
                self.body(body, s);
                for (t, b) in elif_clauses {
                    self.expr(t, s);
                    self.body(b, s);
                }
                if let Some(b) = else_body {
                    self.body(b, s);
                }
            }
            StmtKind::While {
                test,
                body,
                else_body,
            } => {
                self.expr(test, s);
                self.body(body, s);
                if let Some(b) = else_body {
                    self.body(b, s);
                }
            }
            StmtKind::For {
                target,
                iter,
                body,
                else_body,
                is_async,
            } => {
                self.expr(iter, s);
                self.target_subexprs(target, s);
                if *is_async {
                    self.bind_target_unknown(target, s);
                } else {
                    self.bind_for(target, iter, s, s);
                }
                self.body(body, s);
                if let Some(b) = else_body {
                    self.body(b, s);
                }
            }
            StmtKind::Break
            | StmtKind::Continue
            | StmtKind::Pass
            | StmtKind::ImportSideEffect(_) => {}
            StmtKind::Import { names } => {
                for a in names {
                    let bound = a
                        .alias
                        .clone()
                        .unwrap_or_else(|| a.name.split('.').next().unwrap_or("").to_string());
                    self.bind(s, &bound, Src::Unknown);
                }
            }
            StmtKind::ImportFrom { names, .. } => {
                for a in names {
                    if a.name == "*" {
                        self.module_tainted = true;
                    } else {
                        let bound = a.alias.clone().unwrap_or_else(|| a.name.clone());
                        self.bind(s, &bound, Src::Unknown);
                    }
                }
            }
            StmtKind::Try {
                body,
                handlers,
                else_body,
                finally_body,
            } => {
                self.body(body, s);
                for h in handlers {
                    if let Some(t) = &h.exc_type {
                        self.expr(t, s);
                    }
                    if let Some(n) = &h.name {
                        self.bind(s, n, Src::Unknown);
                    }
                    self.body(&h.body, s);
                }
                if let Some(b) = else_body {
                    self.body(b, s);
                }
                if let Some(b) = finally_body {
                    self.body(b, s);
                }
            }
            StmtKind::Raise(a, b) => {
                if let Some(a) = a {
                    self.expr(a, s);
                }
                if let Some(b) = b {
                    self.expr(b, s);
                }
            }
            StmtKind::Assert { test, msg } => {
                self.expr(test, s);
                if let Some(m) = msg {
                    self.expr(m, s);
                }
            }
            StmtKind::Global(_) | StmtKind::Nonlocal(_) => {}
            StmtKind::Del(ts) => {
                for t in ts {
                    self.target_subexprs(t, s);
                }
            }
            StmtKind::With { items, body, .. } => {
                for it in items {
                    self.expr(&it.context_expr, s);
                    if let Some(v) = &it.optional_var {
                        self.target_subexprs(v, s);
                        self.bind_target_unknown(v, s);
                    }
                }
                self.body(body, s);
            }
            StmtKind::Match { subject, cases } => {
                self.expr(subject, s);
                for c in cases {
                    self.pattern(&c.pattern, s);
                    if let Some(g) = &c.guard {
                        self.expr(g, s);
                    }
                    self.body(&c.body, s);
                }
            }
        }
    }

    fn pattern(&mut self, p: &'a Pattern, s: usize) {
        match p {
            Pattern::Wildcard => {}
            Pattern::Capture(n) => self.bind(s, n, Src::Unknown),
            Pattern::Literal(e) | Pattern::Value(e) => self.expr(e, s),
            Pattern::Class { args, .. } => {
                for a in args {
                    self.pattern(a, s);
                }
            }
            Pattern::Keyword { pattern, .. } => self.pattern(pattern, s),
            Pattern::Sequence(ps) | Pattern::Or(ps) => {
                for a in ps {
                    self.pattern(a, s);
                }
            }
            Pattern::Mapping(kvs) => {
                for (k, v) in kvs {
                    self.expr(k, s);
                    self.pattern(v, s);
                }
            }
            Pattern::As { pattern, name } => {
                self.pattern(pattern, s);
                self.bind(s, name, Src::Unknown);
            }
            Pattern::Star(n) => {
                if let Some(n) = n {
                    self.bind(s, n, Src::Unknown);
                }
            }
        }
    }

    /// The expressions a target evaluates (an attribute's object, a subscript's object and index).
    fn target_subexprs(&mut self, t: &'a Expr, s: usize) {
        match &t.kind {
            ExprKind::Name(_) => {}
            ExprKind::Tuple(xs) | ExprKind::List(xs) => {
                for x in xs {
                    self.target_subexprs(x, s);
                }
            }
            ExprKind::Starred(x) => self.target_subexprs(x, s),
            ExprKind::Attribute { value, .. } => self.expr(value, s),
            ExprKind::Subscript { value, index, .. } => {
                self.expr(value, s);
                self.expr(index, s);
            }
            _ => self.expr(t, s),
        }
    }

    /// The nearest enclosing function (or the module) scope: a walrus in a comprehension binds there.
    fn walrus_owner(&self, mut s: usize) -> usize {
        while self.scopes[s].kind == ScopeKind::Comprehension {
            s = self.scopes[s].parent.unwrap_or(0);
        }
        s
    }

    fn comprehension(
        &mut self,
        gens: &'a [Comprehension],
        elts: &[&'a Expr],
        s: usize,
        lazy: bool,
    ) {
        // the first iterable is evaluated in the enclosing scope (symtable.c `symtable_handle_comprehension`)
        if let Some(g) = gens.first() {
            self.expr(&g.iter, s);
        }
        let c = self.new_scope(ScopeKind::Comprehension, s);
        self.scopes[c].lazy = lazy;
        for (i, g) in gens.iter().enumerate() {
            if i > 0 {
                self.expr(&g.iter, c);
            }
            self.target_subexprs(&g.target, c);
            if g.is_async {
                self.bind_target_unknown(&g.target, c);
            } else {
                self.bind_for(&g.target, &g.iter, c, if i == 0 { s } else { c });
            }
            for f in &g.ifs {
                self.expr(f, c);
            }
        }
        for e in elts {
            self.expr(e, c);
        }
    }

    fn expr(&mut self, e: &'a Expr, s: usize) {
        match &e.kind {
            ExprKind::FString { parts } => {
                for p in parts {
                    if let FStringPart::Expr(x) = p {
                        self.fields.push((s, x));
                        self.expr(x, s);
                    }
                }
            }
            ExprKind::Name(n) => {
                if NS_WRITERS.contains(&n.as_str()) {
                    self.module_tainted = true;
                }
            }
            ExprKind::NamedExpr { target, value } => {
                self.expr(value, s);
                if let ExprKind::Name(n) = &target.kind {
                    let o = self.walrus_owner(s);
                    self.bind(o, n, Src::Expr(value));
                }
            }
            ExprKind::Lambda { params, body } => {
                let f = self.new_scope(ScopeKind::Function, s);
                self.params(params, s, f);
                self.expr(body, f);
            }
            ExprKind::ListComp { elt, generators } | ExprKind::SetComp { elt, generators } => {
                self.comprehension(generators, &[elt], s, false)
            }
            ExprKind::GeneratorExp { elt, generators } => {
                self.comprehension(generators, &[elt], s, true)
            }
            ExprKind::DictComp {
                key,
                value,
                generators,
            } => self.comprehension(generators, &[key, value], s, false),
            _ => pyths_syntax::walk::for_each_child_expr(e, &mut |c| self.expr(c, s)),
        }
    }
}

/// The builtins whose result type CPython fixes for every argument (rca.md 9.5 rule 10).
fn builtin_result(n: &str) -> Option<K> {
    match n {
        "len" | "ord" | "chr" | "str" | "repr" | "ascii" | "format" | "hex" | "oct" | "bin"
        | "input" | "bool" | "int" | "float" | "hash" | "id" | "isinstance" | "issubclass"
        | "callable" | "hasattr" | "range" => Some(K::Scalar),
        "list" | "tuple" | "set" | "frozenset" | "dict" | "sorted" => Some(K::Container),
        _ => None,
    }
}

impl<'a> Pass<'a> {
    /// The scope owning `name` read in scope `s` (symtable.c `analyze_name`), `None` for a builtin / unbound.
    fn resolve(&self, s: usize, name: &str) -> Option<usize> {
        let sc = &self.scopes[s];
        if sc.globals.contains(name) {
            return if self.scopes[0].bound.contains(name) {
                Some(0)
            } else {
                None
            };
        }
        if sc.nonlocals.contains(name) {
            return self.resolve_enclosing(sc.parent?, name);
        }
        if sc.bound.contains(name) {
            return Some(s);
        }
        self.resolve_enclosing(sc.parent?, name)
    }

    /// A free name: the nearest enclosing function / comprehension scope that binds it (class scopes are
    /// skipped), else the module.
    fn resolve_enclosing(&self, mut p: usize, name: &str) -> Option<usize> {
        loop {
            let sc = &self.scopes[p];
            match sc.kind {
                ScopeKind::Module => {
                    return if sc.bound.contains(name) {
                        Some(0)
                    } else {
                        None
                    }
                }
                ScopeKind::Class => {}
                ScopeKind::Function | ScopeKind::Comprehension => {
                    if sc.globals.contains(name) {
                        return if self.scopes[0].bound.contains(name) {
                            Some(0)
                        } else {
                            None
                        };
                    }
                    if sc.nonlocals.contains(name) || sc.bound.contains(name) {
                        return self.resolve(p, name);
                    }
                }
            }
            p = sc.parent?;
        }
    }

    /// Is a read in scope `s` inside a function (a module-owned name read there may have been rebound by
    /// another module or a later call)?
    fn in_function(&self, mut s: usize) -> bool {
        loop {
            if self.scopes[s].lazy {
                return true;
            }
            match self.scopes[s].kind {
                ScopeKind::Function => return true,
                ScopeKind::Module => return false,
                _ => s = self.scopes[s].parent.unwrap_or(0),
            }
        }
    }

    fn is_builtin(&self, s: usize, n: &str) -> bool {
        !self.module_tainted && self.resolve(s, n).is_none()
    }

    fn name_kind(&self, s: usize, n: &str, vars: &HashMap<(usize, String), K>) -> K {
        match self.resolve(s, n) {
            None => K::Unknown,
            Some(0) if self.module_tainted || self.in_function(s) => K::Unknown,
            Some(o) => vars.get(&(o, n.to_string())).copied().unwrap_or(K::Bottom),
        }
    }

    fn eval(&self, e: &Expr, s: usize, vars: &HashMap<(usize, String), K>) -> K {
        use K::*;
        match &e.kind {
            ExprKind::IntLiteral(_)
            | ExprKind::BigIntLiteral(_)
            | ExprKind::FloatLiteral(_)
            | ExprKind::ImagLiteral(_)
            | ExprKind::StringLiteral(_)
            | ExprKind::BytesLiteral(_)
            | ExprKind::FString { .. }
            | ExprKind::BoolLiteral(_)
            | ExprKind::NoneLiteral => Scalar,
            ExprKind::List(_)
            | ExprKind::Tuple(_)
            | ExprKind::Set(_)
            | ExprKind::Dict { .. }
            | ExprKind::ListComp { .. }
            | ExprKind::SetComp { .. }
            | ExprKind::DictComp { .. }
            | ExprKind::GeneratorExp { .. } => Container,
            ExprKind::Name(n) => self.name_kind(s, n, vars),
            ExprKind::UnaryOp { op, operand } => match op {
                UnaryOp::Not => Scalar,
                UnaryOp::Neg | UnaryOp::Pos | UnaryOp::BitNot => self.eval(operand, s, vars),
            },
            ExprKind::BinOp { left, op, right } => {
                let (a, b) = (self.eval(left, s, vars), self.eval(right, s, vars));
                match op {
                    BinOp::And | BinOp::Or | BinOp::NullishCoalesce => {
                        if a == Unknown || b == Unknown {
                            Unknown
                        } else {
                            join(a, b)
                        }
                    }
                    BinOp::Pipeline => Unknown,
                    BinOp::Eq
                    | BinOp::NotEq
                    | BinOp::Lt
                    | BinOp::LtEq
                    | BinOp::Gt
                    | BinOp::GtEq => cmp_link(*op, a, b),
                    BinOp::In | BinOp::NotIn | BinOp::Is | BinOp::IsNot => Scalar,
                    _ => combine(a, b),
                }
            }
            ExprKind::Compare { left, comparisons } => {
                let mut out = Scalar;
                let mut prev = self.eval(left, s, vars);
                for (op, rhs) in comparisons {
                    let r = self.eval(rhs, s, vars);
                    let link = cmp_link(*op, prev, r);
                    out = if link == Unknown || out == Unknown {
                        Unknown
                    } else {
                        combine(out, link)
                    };
                    prev = r;
                }
                out
            }
            ExprKind::IfExpr {
                body, else_body, ..
            } => {
                let (a, b) = (self.eval(body, s, vars), self.eval(else_body, s, vars));
                if a == Unknown || b == Unknown {
                    Unknown
                } else {
                    join(a, b)
                }
            }
            ExprKind::NamedExpr { value, .. } => self.eval(value, s, vars),
            ExprKind::Call {
                func,
                args,
                kwargs,
                optional,
            } => {
                if *optional {
                    return Unknown;
                }
                let _ = (args, kwargs);
                match &func.kind {
                    ExprKind::Name(n) if self.is_builtin(s, n) => {
                        builtin_result(n).unwrap_or(Unknown)
                    }
                    _ => Unknown,
                }
            }
            ExprKind::Subscript {
                value, optional, ..
            } => {
                if !*optional && self.eval(value, s, vars) == Scalar {
                    Scalar
                } else {
                    Unknown
                }
            }
            _ => Unknown,
        }
    }

    fn src_kind(&self, b: &Binding<'a>, vars: &HashMap<(usize, String), K>) -> K {
        use K::*;
        match &b.src {
            Src::Unknown => Unknown,
            Src::Expr(v) => self.eval(v, b.scope, vars),
            Src::Aug(v) => combine(
                self.name_kind(b.scope, &b.name, vars),
                self.eval(v, b.scope, vars),
            ),
            Src::IterElem(it, is) => {
                let is = *is;
                // `for n in range(...)`: an int; over a certain scalar (a str): its items are str / int
                if let ExprKind::Call {
                    func,
                    optional: false,
                    ..
                } = &it.kind
                {
                    if matches!(&func.kind, ExprKind::Name(f) if f == "range" && self.is_builtin(is, f))
                    {
                        return Scalar;
                    }
                }
                match self.eval(it, is, vars) {
                    Scalar => Scalar,
                    Bottom => Bottom,
                    _ => Unknown,
                }
            }
            Src::EnumIndex(it, is) => match &it.kind {
                ExprKind::Call {
                    func,
                    optional: false,
                    ..
                } if matches!(&func.kind, ExprKind::Name(f) if self.is_builtin(*is, f)) => Scalar,
                _ => Unknown,
            },
        }
    }

    fn solve(self) -> FieldCertainty {
        let mut vars: HashMap<(usize, String), K> = HashMap::new();
        // the owner of each binding (a `global` / `nonlocal` store binds another scope's name)
        let owners: Vec<Option<usize>> = self
            .bindings
            .iter()
            .map(|b| {
                let sc = &self.scopes[b.scope];
                if sc.globals.contains(&b.name) {
                    Some(0)
                } else if sc.nonlocals.contains(&b.name) {
                    sc.parent.and_then(|p| self.resolve_enclosing(p, &b.name))
                } else {
                    Some(b.scope)
                }
            })
            .collect();
        // (a `global` store binds the module's name even when no module statement does)
        let mut scopes_bound_globals: Vec<String> = Vec::new();
        for (b, o) in self.bindings.iter().zip(&owners) {
            if *o == Some(0) && b.scope != 0 {
                scopes_bound_globals.push(b.name.clone());
            }
        }
        let mut this = self;
        for n in scopes_bound_globals {
            this.scopes[0].bound.insert(n);
        }
        // least fixpoint of the union over every binding (the lattice has height 4: it terminates)
        loop {
            let mut changed = false;
            for (b, o) in this.bindings.iter().zip(&owners) {
                let k = match o {
                    Some(o) => (o, this.src_kind(b, &vars)),
                    None => continue,
                };
                let key = (*k.0, b.name.clone());
                let old = vars.get(&key).copied().unwrap_or(K::Bottom);
                let new = join(old, k.1);
                if new != old {
                    vars.insert(key, new);
                    changed = true;
                }
            }
            if !changed {
                break;
            }
        }
        let mut out = FieldCertainty::default();
        for (s, e) in &this.fields {
            if certain(this.eval(e, *s, &vars)) {
                out.certain.insert(*e as *const Expr as usize);
            }
        }
        out
    }
}

/// One comparison link: `in` / `is` always answer a bool; an ordering / equality between two certain scalars
/// is a builtin's `tp_richcompare` (a bool); any other pair may answer an element's or a user's result.
fn cmp_link(op: BinOp, a: K, b: K) -> K {
    match op {
        BinOp::In | BinOp::NotIn | BinOp::Is | BinOp::IsNot => K::Scalar,
        _ => match (a, b) {
            (K::Scalar, K::Scalar) => K::Scalar,
            (K::Bottom, x) | (x, K::Bottom) if x == K::Scalar || x == K::Bottom => K::Bottom,
            _ => K::Unknown,
        },
    }
}
